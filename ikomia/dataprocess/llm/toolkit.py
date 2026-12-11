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
from collections.abc import Mapping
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
from ikomia.dataprocess.llm.workflowtool import LlmInputPolicy, LlmWorkflowTool
from ikomia.dataprocess.workflow import Workflow

logger = logging.getLogger(__name__)


class LlmToolkit:
    """
    Set of tools a LLM can use.

    Tools are :py:class:`~ikomia.dataprocess.llm.LlmTool` objects, kept in :py:attr:`tools` by name. Python
    functions are registered with :py:meth:`tool`; the function of a function tool is reachable as
    ``toolkit.tools[name].fn``. Ikomia workflows are registered with :py:meth:`add_workflow`.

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

    def add_workflow(  # pylint: disable=too-many-arguments
        self,
        wf: Workflow,
        *,
        name: str | None = None,
        description: str | None = None,
        inputs: Mapping[int, Mapping[str, Any]] | None = None,
        params: Mapping[str, Mapping[str, Any] | bool] | None = None,
        format_options: Mapping[str, Any] | None = None,
        input_policy: LlmInputPolicy | None = None,
        replace: bool = False,
    ) -> LlmWorkflowTool:
        """
        Register an Ikomia workflow as a tool (an :py:class:`~ikomia.dataprocess.llm.LlmWorkflowTool`), with no
        wrapper function.

        - **Arguments**: one per root input slot of the workflow, i.e. per root output connected to a task, named
          after its data type (``image``, or ``image_0``, ``image_1``... with several image inputs). Images are given
          as http(s) URLs, or local paths inside ``input_policy.allowed_dirs``. Then the workflow's exposed
          parameters: type inferred from the current value (boolean, number or string), current value as default,
          description given when the parameter was exposed. Inputs are required, parameters are optional.
        - **Result**: the workflow's exposed outputs, formatted with this toolkit's format options. Their
          descriptions are appended to the tool description (``Returns: ...``).

        The schema is built now: after changing the workflow, register it again with ``replace=True``. Calls of every
        tool wrapping the same workflow are serialized, and each call restores the parameters and inputs it changed.
        Video inputs are not supported.

        Example::

            toolkit.add_workflow(
                wf,
                name="count_people",
                description="Count people in an image",
                params={"conf_thres": {"minimum": 0, "maximum": 1}, "model_name": False},
                format_options={"overlay": True},
            )

        Args:
            wf (Workflow): the workflow. It must expose at least one output.
            name (str | None): tool name, 1 to 64 letters, digits, ``_`` or ``-``. Default: the workflow name, with
                other characters replaced by ``_``.
            description (str | None): what the tool does (the model chooses tools from their description). Default:
                the workflow description; a generic one, with a ``UserWarning``, if both are empty.
            inputs (Mapping[int, Mapping[str, Any]] | None): overrides per input index, with keys ``name``,
                ``description``, ``required`` (``False`` keeps the input the workflow had before the call),
                ``converter`` (``fn(wf, index, value, policy)``, see
                :py:func:`~ikomia.dataprocess.llm.register_input_converter`) and ``schema`` (JSON Schema of the
                argument).
            params (Mapping[str, Mapping[str, Any] | bool] | None): per exposed parameter, ``False`` to hide it from
                the model (it keeps its current value), or a JSON Schema fragment merged over the inferred one, e.g.
                ``{"type": "integer", "minimum": 1}``. Never expose parameters holding secrets, environment variable
                names or endpoint URLs to the model.
            format_options (Mapping[str, Any] | None): overrides of
                :py:class:`~ikomia.dataprocess.io.llm.LlmFormatOptions` fields for this tool's output, applied over
                the toolkit's options at call time, e.g. ``{"overlay": True, "max_objects": 20}``. With ``overlay``
                and no image among the outputs, the input image is added so that results are drawn on it.
            input_policy (LlmInputPolicy | None): where file inputs may come from. Default: ``LlmInputPolicy()``,
                public http(s) URLs only.
            replace (bool): replace a tool already registered under that name (default: False).

        Returns:
            LlmWorkflowTool: the registered tool.

        Raises:
            ValueError: invalid or already used name (without ``replace``), unknown parameter or input index,
                unsupported input (video, data type without converter), argument name clash, no exposed output, invalid
                format option, allowed folder not found.
        """
        tool = LlmWorkflowTool(
            wf,
            name=name,
            description=description,
            inputs=inputs,
            params=params,
            format_options=format_options,
            input_policy=input_policy,
            base_format_options=lambda: self.format_options,
        )
        if tool.name in self.tools and not replace:
            raise ValueError(f"A tool named '{tool.name}' is already registered: pass replace=True to replace it.")

        self.tools[tool.name] = tool
        return tool

    def _get_output_formatter(self, tool: LlmTool) -> Callable[[Any], list[LlmContent]]:
        """
        Formatter of a tool's output: :py:meth:`format_output`, with the tool's format option overrides if any.
        """
        if not tool.format_options:
            return self.format_output

        options = dataclasses.replace(self.format_options, **tool.format_options)
        return lambda output: to_llm_content(output, options)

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
                Custom formatter for tool output (optional). Replaces :py:meth:`format_output` entirely, tools'
                ``format_options`` included.
            format_error (Callable[[Exception], list[LlmContent]] | None):
                Custom formatter in case of tool error (optional).
            cancellation (LlmToolCancellation | None): cancellation scope of this execution (optional). Pass one to
                be able to cancel it from another thread; it applies to this call only, so a toolkit shared by several
                agent loops is never stopped as a whole.

        Returns:
            LlmContextIO: The context with the executed tools.
        """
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

                output_formatter = format_output or self._get_output_formatter(tool)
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
