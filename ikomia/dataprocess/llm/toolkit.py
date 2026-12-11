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
import json
import logging
from typing import Any, Callable, Literal

from ikomia.dataprocess.io.llm import (
    LlmContextIO,
    LlmFormatOptions,
    LlmFunctionCallOutput,
    LlmInputTextContent,
    to_llm_content,
)
from ikomia.dataprocess.io.llm.formatting import LlmContent, LlmFormatter
from ikomia.dataprocess.llm.exceptions import LlmToolCancelledError, LlmUnknownToolError
from ikomia.dataprocess.llm.tools import LlmFunctionTool, LlmTool, LlmToolCancellation

logger = logging.getLogger(__name__)


class LlmToolkit:
    """
    Set of tools a LLM can use.

    Tools are :py:class:`~ikomia.dataprocess.llm.LlmTool` objects, kept in :py:attr:`tools` by name. Python
    functions are registered with :py:meth:`tool`; the function of a function tool is reachable as
    ``toolkit.tools[name].fn``.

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
        self.tools: dict[str, LlmTool] = {}
        self.format_options = format_options if format_options is not None else LlmFormatOptions()

    @staticmethod
    def _get_tool_schema(
        tool: LlmTool,
        format: Literal[  # pylint: disable=redefined-builtin
            "responses",
            "openai_chat_completions",
            "anthropic_messages",
        ],
    ) -> dict:
        """
        Convert a registered tool to a tool schema for the target LLM API.

        Args:
            tool (LlmTool): The tool to describe.
            format (Literal["responses", "openai_chat_completions", "anthropic_messages"]):
                The target API format.

        Returns:
            dict: The formatted tool schema.
        """
        parameters = tool.parameters_schema()

        match format:
            case "responses":
                return {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": parameters,
                }
            case "openai_chat_completions":
                return {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": parameters,
                    },
                }
            case "anthropic_messages":
                return {
                    "name": tool.name,
                    "description": tool.description,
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
        Decorator to register a function as a tool (an :py:class:`~ikomia.dataprocess.llm.LlmFunctionTool`
        named after the function). A tool already registered under that name is replaced.

        Returns:
            Callable: the function, unchanged.
        """
        function_tool = LlmFunctionTool(fn)
        self.tools[function_tool.name] = function_tool
        return fn

    def get_schemas(
        self,
        format: Literal[  # pylint: disable=redefined-builtin
            "responses",
            "openai_chat_completions",
            "anthropic_messages",
        ] = "responses",
    ) -> list[dict]:
        """
        Get the tool schemas for the registered tools.

        Args:
            format (Literal["responses", "openai_chat_completions", "anthropic_messages"]):
                The target API format (default: "responses").

        Returns:
            list[dict]: The tool schemas.
        """
        return [self._get_tool_schema(tool, format) for tool in self.tools.values()]

    def get_schemas_json(
        self,
        format: Literal[  # pylint: disable=redefined-builtin
            "responses",
            "openai_chat_completions",
            "anthropic_messages",
        ] = "responses",
    ) -> str:
        """
        Get the tool schemas for the registered tools as a JSON string.

        Args:
            format (Literal["responses", "openai_chat_completions", "anthropic_messages"]):
                The target API format (default: "responses").

        Returns:
            str: The tool schemas as a JSON string.
        """
        return json.dumps(
            self.get_schemas(format),
            ensure_ascii=False,
            indent=2,
        )

    def execute_tools(
        self,
        context: LlmContextIO,
        format_output: Callable[[Any], list[LlmContent]] | None = None,
        format_error: Callable[[Exception], list[LlmContent]] | None = None,
        cancellation: LlmToolCancellation | None = None,
    ) -> LlmContextIO:
        """
        Execute the tools for the pending function calls.

        Every pending function call receives an output item, so that the context stays valid for the next LLM
        request. If a call targets an unknown tool, its output is the formatted
        :py:class:`LlmUnknownToolError` (listing the available tools) so that the LLM can recover.

        Calls run one after the other. Once ``cancellation`` is cancelled, the remaining calls don't run: their output
        is the formatted :py:class:`LlmToolCancelledError`. A running tool that can be interrupted (e.g. a workflow) is
        stopped; a function tool runs to completion.

        Args:
            context (LlmContextIO): The context to execute the tools in.
            format_output (Callable[[Any], list[LlmContent]] | None):
                Custom formatter for tool output (optional). Replaces :py:meth:`format_output` entirely.
            format_error (Callable[[Exception], list[LlmContent]] | None):
                Custom formatter in case of tool error (optional).
            cancellation (LlmToolCancellation | None): cancellation scope of this execution (optional). Pass one to
                be able to cancel it from another thread; it applies to this call only, so a toolkit shared by several
                agent loops is never stopped as a whole.

        Returns:
            LlmContextIO: The context with the executed tools.
        """
        output_formatter = format_output or self.format_output
        error_formatter = format_error or self._default_format_error
        if cancellation is None:
            cancellation = LlmToolCancellation()

        pending_function_calls = context.get_pending_function_calls()
        for function_call in pending_function_calls:
            try:
                if cancellation.cancelled:
                    raise LlmToolCancelledError("Tool call cancelled before it ran: the turn was stopped by the user.")

                tool = self.tools.get(function_call.name)
                if tool is None:
                    raise LlmUnknownToolError(function_call.name, sorted(self.tools))

                output = tool.invoke(json.loads(function_call.arguments), output_formatter, cancellation)
                context.add_item(
                    LlmFunctionCallOutput(
                        call_id=function_call.call_id,
                        output=output,
                    )
                )
            except Exception as error:  # pylint: disable=broad-exception-caught
                context.add_item(
                    LlmFunctionCallOutput(
                        call_id=function_call.call_id,
                        output=error_formatter(error),
                    )
                )

        return context
