# Copyright (C) 2021 Ikomia SAS
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
The module `dataprocess.llm.toolkit` provides :py:class:`LlmToolkit`, the set of tools a LLM can call.
"""

import dataclasses
import inspect
import json
import logging
import re
from types import UnionType
from typing import Any, Callable, Literal, Union, get_args, get_origin

from ikomia.dataprocess.io.llm import (
    LlmContextIO,
    LlmFormatOptions,
    LlmFunctionCallOutput,
    LlmInputTextContent,
    to_llm_content,
)
from ikomia.dataprocess.io.llm.formatting import LlmContent, LlmFormatter
from ikomia.dataprocess.llm.exceptions import LlmUnknownToolError

logger = logging.getLogger(__name__)


class LlmToolkit:
    """
    Set of functions a LLM can use as tools.

    Tool return values are turned into LLM content parts with
    :py:func:`~ikomia.dataprocess.io.llm.to_llm_content`, using this toolkit's format options (formatter overrides
    included).
    """

    def __init__(self, format_options: LlmFormatOptions | None = None):
        """
        Args:
            format_options (LlmFormatOptions | None): options used to format tool outputs, with formatter overrides
                for this toolkit in ``format_options.formatters``. Defaults to ``LlmFormatOptions()``.
        """
        self.functions: dict[str, Callable] = {}
        self.format_options = format_options if format_options is not None else LlmFormatOptions()

    @staticmethod
    def _annotation_to_schema(annotation: Any) -> dict:
        """
        Convert a Python type annotation to a JSON schema.
        Only supports compositions of core Python types.

        Args:
            annotation (Any): The type annotation to convert.

        Returns:
            dict: The JSON schema.
        """
        TYPE_MAP = {
            str: "string",
            int: "integer",
            float: "number",
            bool: "boolean",
            list: "array",
            tuple: "array",
            set: "array",
            dict: "object",
        }

        if annotation is inspect._empty or annotation is Any:
            return {}

        if annotation is type(None):
            return {"type": "null"}

        origin = get_origin(annotation)

        if origin in (list, tuple, set):
            args = get_args(annotation)
            schema = {"type": "array"}

            # Define item type if provided
            if args:
                schema["items"] = LlmToolkit._annotation_to_schema(args[0])

            return schema

        if origin is dict:
            args = get_args(annotation)
            schema = {"type": "object"}

            # Define key type if provided
            if len(args) == 2:
                schema["additionalProperties"] = LlmToolkit._annotation_to_schema(
                    args[1]
                )

            return schema

        if origin in (Union, UnionType):
            return {
                "anyOf": [
                    LlmToolkit._annotation_to_schema(arg) or {}
                    for arg in get_args(annotation)
                ]
            }

        json_type = TYPE_MAP.get(annotation)
        return {"type": json_type} if json_type else {}

    @staticmethod
    def _get_function_name_and_description(fn: Callable) -> tuple[str, str]:
        """
        Retrieve a function name and its top-level docstring description.

        Args:
            fn (Callable): The function to inspect.

        Returns:
            tuple[str, str]: The function name and description.
        """
        doc = inspect.getdoc(fn) or ""
        description_lines = []
        section_headers = {
            "Args:",
            "Arguments:",
            "Parameters:",
            "Returns:",
            "Raises:",
            "Yields:",
            "Examples:",
        }

        for line in doc.splitlines():
            stripped = line.strip()
            if stripped in section_headers or stripped.startswith(":param "):
                break
            description_lines.append(stripped)

        return fn.__name__, "\n".join(
            line for line in description_lines if line
        ).strip()

    @staticmethod
    def _get_parameters_schema(fn: Callable) -> tuple[dict[str, dict], list[str]]:
        """
        Retrieve parameter schemas and required fields from a function signature and docstring.

        Args:
            fn (Callable): The function to inspect.

        Returns:
            tuple[dict[str, dict], list[str]]: Schema properties and required parameter names.
        """
        doc = inspect.getdoc(fn) or ""
        signature = inspect.signature(fn)

        param_descriptions = {}
        properties = {}
        required = []

        # Line-by-line parsing of the docstring
        current_param = None
        in_params_section = False

        for line in doc.splitlines():
            stripped = line.strip()

            # Support reST-style docstring format ":param name: description"
            # These are not in a specific section, so we parse them directly.
            if stripped.startswith(":param "):
                match = re.match(r":param\s+(\w+)\s*:\s*(.*)", stripped)
                if match:
                    current_param = match.group(1)
                    param_descriptions[current_param] = match.group(2).strip()
                continue

            # Start of Google-style parameters section
            # Args:
            #     name: description
            if stripped in {"Args:", "Arguments:", "Parameters:"}:
                in_params_section = True
                current_param = None
                continue

            if not in_params_section:
                continue

            # Exit Google-style parameters section
            if stripped in {"Returns:", "Raises:", "Yields:", "Examples:"}:
                in_params_section = False
                current_param = None
                continue

            # Match Google-style docstring format "name (type): description" or "name: description"
            match = re.match(
                r"\s*(\w+)(?:\s*\([^)]*\))?\s*:\s*(.*)", line
            )  # match string like "name: description"
            if match:
                current_param = match.group(1)
                param_descriptions[current_param] = match.group(2).strip()
                continue

            # Concatenate multi-line descriptions
            if current_param and stripped:
                param_descriptions[current_param] = (
                    f"{param_descriptions[current_param]} {stripped}".strip()
                )

        # Convert function signature to JSON schema properties and required fields
        for name, param in signature.parameters.items():
            if param.kind not in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            ):
                continue

            schema = LlmToolkit._annotation_to_schema(param.annotation)
            if name in param_descriptions:
                schema["description"] = param_descriptions[name]
            if param.default is not inspect._empty:
                schema["default"] = param.default
            else:
                required.append(name)

            properties[name] = schema

        return properties, required

    @staticmethod
    def _get_tool_schema(
        fn: Callable,
        format: Literal[
            "responses",
            "openai_chat_completions",
            "anthropic_messages",
        ],
    ) -> dict:
        """
        Convert a registered function to a tool schema for the target LLM API.

        Args:
            fn (Callable): The function to inspect.
            format (Literal["responses", "openai_chat_completions", "anthropic_messages"]):
                The target API format.

        Returns:
            dict: The formatted tool schema.
        """
        fn_name, description = LlmToolkit._get_function_name_and_description(fn)
        properties, required = LlmToolkit._get_parameters_schema(fn)
        parameters = {
            "type": "object",
            "properties": properties,
            "required": required,
        }

        match format:
            case "responses":
                return {
                    "type": "function",
                    "name": fn_name,
                    "description": description,
                    "parameters": parameters,
                }
            case "openai_chat_completions":
                return {
                    "type": "function",
                    "function": {
                        "name": fn_name,
                        "description": description,
                        "parameters": parameters,
                    },
                }
            case "anthropic_messages":
                return {
                    "name": fn_name,
                    "description": description,
                    "input_schema": parameters,
                }

    def format_output(self, output: Any) -> list[LlmContent]:
        """
        Format a tool's return value with this toolkit's options (formatter overrides included).

        Args:
            output (Any): the tool's return value.

        Returns:
            list[LlmContent]: text and image content parts.
        """
        return to_llm_content(output, self.format_options)

    def formatter(self, cls: type) -> Callable[[LlmFormatter], LlmFormatter]:
        """
        Decorator registering a formatter for this toolkit only.

        The formatter is added to ``format_options.formatters`` (see
        :py:class:`~ikomia.dataprocess.io.llm.LlmFormatOptions`): the global formatters and other toolkits are not
        affected, global formatters registered later are still used, and the override also applies to objects
        formatted in turn (e.g. the results' text after an overlay). Return ``None`` from the formatter to hand
        over to the global formatter of the same class.

        Example::

            @toolkit.formatter(CObjectDetectionIO)
            def people_only(io, options):
                n = sum(o.label == "person" for o in io.get_objects())
                return [LlmInputTextContent(text=f"{n} people")]

        Args:
            cls (type): class handled by the formatter (subclasses included, unless they have their own).

        Returns:
            Callable: decorator returning the formatter unchanged.
        """

        def decorator(fn: LlmFormatter) -> LlmFormatter:
            formatters = {**self.format_options.formatters, cls: fn}
            self.format_options = dataclasses.replace(self.format_options, formatters=formatters)
            return fn

        return decorator

    @staticmethod
    def _default_format_error(error: Exception) -> list[LlmInputTextContent]:
        """
        Default formatter for tool error.
        """
        return [LlmInputTextContent(text=str(error))]

    def tool(self, fn: Callable):
        """
        Decorator to register a function as a tool.
        """
        self.functions[fn.__name__] = fn
        return fn

    def get_schemas(
        self,
        format: Literal[
            "responses",
            "openai_chat_completions",
            "anthropic_messages",
        ] = "responses",
    ) -> list[dict]:
        """
        Get the tool schemas for the registered functions.

        Args:
            format (Literal["responses", "openai_chat_completions", "anthropic_messages"]):
                The target API format (default: "responses").

        Returns:
            list[dict]: The tool schemas.
        """
        return [self._get_tool_schema(fn, format) for fn in self.functions.values()]

    def get_schemas_json(
        self,
        format: Literal[
            "responses",
            "openai_chat_completions",
            "anthropic_messages",
        ] = "responses",
    ) -> str:
        """
        Get the tool schemas for the registered functions as a JSON string.

        Args:
            format (Literal["responses", "openai_chat_completions", "anthropic_messages"]):
                The target API format (default: "responses").

        Returns:
            str: The tool schemas as a JSON string.
        """
        return json.dumps(
            [self._get_tool_schema(fn, format) for fn in self.functions.values()],
            ensure_ascii=False,
            indent=2,
        )

    def execute_tools(
        self,
        context: LlmContextIO,
        format_output: Callable[[Any], list[LlmContent]] | None = None,
        format_error: Callable[[Exception], list[LlmContent]] | None = None,
    ) -> LlmContextIO:
        """
        Execute the tools for the pending function calls.

        Every pending function call receives an output item, so that the context stays valid for the next LLM
        request. If a call targets an unknown tool, its output is the formatted
        :py:class:`LlmUnknownToolError` (listing the available tools) so that the LLM can recover.

        Args:
            context (LlmContextIO): The context to execute the tools in.
            format_output (Callable[[Any], list[LlmContent]] | None):
                Custom formatter for tool output (optional). Replaces :py:meth:`format_output` entirely.
            format_error (Callable[[Exception], list[LlmContent]] | None):
                Custom formatter in case of tool error (optional).

        Returns:
            LlmContextIO: The context with the executed tools.
        """
        output_formatter = format_output or self.format_output
        error_formatter = format_error or self._default_format_error

        pending_function_calls = context.get_pending_function_calls()
        for function_call in pending_function_calls:
            try:
                function = self.functions.get(function_call.name)
                if function is None:
                    raise LlmUnknownToolError(
                        function_call.name, sorted(self.functions)
                    )

                output = function(**json.loads(function_call.arguments))
                context.add_item(
                    LlmFunctionCallOutput(
                        call_id=function_call.call_id,
                        output=output_formatter(output),
                    )
                )
            except Exception as error:
                context.add_item(
                    LlmFunctionCallOutput(
                        call_id=function_call.call_id,
                        output=error_formatter(error),
                    )
                )

        return context
