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

import argparse
import json
import logging
import threading

import numpy as np
import pytest
from PIL import Image

from ikomia.core import IODataType
from ikomia.dataprocess import CImageIO, CObjectDetectionIO
from ikomia.dataprocess.io.llm import (
    LlmContextIO,
    LlmFormatOptions,
    LlmFunctionCall,
    LlmFunctionCallOutput,
    LlmInputImageContent,
    LlmInputTextContent,
    default_registry,
    llm_formatter,
    to_llm_content,
    with_overlay,
)
from ikomia.dataprocess.llm import LlmFunctionTool, LlmTool, LlmToolCancellation, LlmToolkit
from ikomia.dataprocess.llm.exceptions import LlmError, LlmToolCancelledError, LlmUnknownToolError

logger = logging.getLogger(__name__)


def _make_toolkit() -> LlmToolkit:
    toolkit = LlmToolkit()

    @toolkit.tool
    def add(a: int, b: int) -> int:
        """
        Add two integers.

        Args:
            a: first operand
            b: second operand
        """
        return a + b

    return toolkit


def _make_context(*calls: tuple[str, str, dict]) -> LlmContextIO:
    context = LlmContextIO()
    context.add_message("user", "Do something")
    for call_id, name, arguments in calls:
        context.add_item(
            LlmFunctionCall(call_id=call_id, name=name, arguments=json.dumps(arguments))
        )
    return context


def _get_outputs(context: LlmContextIO) -> dict[str, LlmFunctionCallOutput]:
    return {
        item.call_id: item
        for item in context.get_items()
        if isinstance(item, LlmFunctionCallOutput)
    }


def test_unknown_tool_gets_error_output():
    logger.info("===== Test::unknown tool gets an error output =====")
    toolkit = _make_toolkit()
    context = _make_context(("call_1", "does_not_exist", {}))

    toolkit.execute_tools(context)

    # The call must be resolved, otherwise the agent loop never ends
    # and the next LLM request is rejected (function_call without output).
    assert context.get_pending_function_calls() == []

    outputs = _get_outputs(context)
    assert set(outputs) == {"call_1"}
    content = outputs["call_1"].output
    assert len(content) == 1
    assert isinstance(content[0], LlmInputTextContent)
    assert "Unknown tool 'does_not_exist'" in content[0].text
    assert "add" in content[0].text  # available tools are listed for the LLM


def test_unknown_tool_does_not_block_known_tools():
    logger.info("===== Test::mixed known and unknown tool calls =====")
    toolkit = _make_toolkit()
    context = _make_context(
        ("call_1", "add", {"a": 2, "b": 3}),
        ("call_2", "does_not_exist", {"x": 1}),
    )

    toolkit.execute_tools(context)

    assert context.get_pending_function_calls() == []
    outputs = _get_outputs(context)
    assert outputs["call_1"].output[0].text == "5"
    assert "Unknown tool" in outputs["call_2"].output[0].text


def test_unknown_tool_uses_custom_error_formatter():
    logger.info("===== Test::custom error formatter receives LlmUnknownToolError =====")
    toolkit = _make_toolkit()
    context = _make_context(("call_1", "does_not_exist", {}))
    received = []

    def format_error(error: Exception) -> list[LlmInputTextContent]:
        received.append(error)
        return [LlmInputTextContent(text="custom error")]

    toolkit.execute_tools(context, format_error=format_error)

    assert len(received) == 1
    assert isinstance(received[0], LlmUnknownToolError)
    assert isinstance(received[0], LlmError)
    assert isinstance(received[0], LookupError)
    assert received[0].name == "does_not_exist"
    assert received[0].available == ["add"]
    assert _get_outputs(context)["call_1"].output[0].text == "custom error"


def test_unknown_tool_with_empty_toolkit():
    logger.info("===== Test::unknown tool with empty toolkit =====")
    toolkit = LlmToolkit()
    context = _make_context(("call_1", "anything", {}))

    toolkit.execute_tools(context)

    assert context.get_pending_function_calls() == []
    assert "Available tools: none." in _get_outputs(context)["call_1"].output[0].text


def _detection_io() -> CObjectDetectionIO:
    det = CObjectDetectionIO()
    det.add_object(0, "person", 0.92, 10.0, 21.0, 100.0, 201.0, [255, 0, 0])
    det.add_object(1, "dog", 0.5, 300.0, 200.0, 50.0, 40.0, [0, 255, 0])
    det.add_object(2, "person", 0.41, 400.0, 80.0, 60.0, 180.0, [255, 0, 0])
    return det


def _detection_toolkit(**kwargs) -> LlmToolkit:
    toolkit = LlmToolkit(**kwargs)

    @toolkit.tool
    def detect() -> CObjectDetectionIO:
        """Detect objects."""
        return _detection_io()

    return toolkit


def _people_only(io, options):
    n = sum(o.label == "person" for o in io.get_objects())
    return [LlmInputTextContent(text=f"{n} people")]


def test_tool_output_goes_through_to_llm_content():
    logger.info("===== Test::tool output is formatted with to_llm_content =====")
    toolkit = _detection_toolkit()
    context = _make_context(("call_1", "detect", {}))

    toolkit.execute_tools(context)

    assert _get_outputs(context)["call_1"].output == to_llm_content(_detection_io())


def test_toolkit_formatter_is_local():
    logger.info("===== Test::toolkit formatter overrides only this toolkit =====")
    toolkit = _detection_toolkit()
    other = _detection_toolkit()
    global_formatter = default_registry.get(CObjectDetectionIO)
    registered = toolkit.formatter(CObjectDetectionIO)(_people_only)

    assert registered is _people_only
    assert toolkit.format_options.formatters[CObjectDetectionIO] is _people_only
    assert default_registry.get(CObjectDetectionIO) is global_formatter
    assert CObjectDetectionIO not in other.format_options.formatters

    context = _make_context(("call_1", "detect", {}))
    toolkit.execute_tools(context)
    assert _get_outputs(context)["call_1"].output == [LlmInputTextContent(text="2 people")]

    other_context = _make_context(("call_1", "detect", {}))
    other.execute_tools(other_context)
    assert _get_outputs(other_context)["call_1"].output == to_llm_content(_detection_io())


def test_toolkit_formatter_keeps_options_and_previous_overrides():
    logger.info("===== Test::toolkit overrides are added to its format options =====")
    options = LlmFormatOptions(max_objects=1)
    toolkit = _detection_toolkit(format_options=options)

    @toolkit.formatter(CObjectDetectionIO)
    def first(io, options):
        return [LlmInputTextContent(text="first")]

    @toolkit.formatter(Image.Image)
    def second(obj, options):
        return [LlmInputTextContent(text="second")]

    assert dict(toolkit.format_options.formatters) == {CObjectDetectionIO: first, Image.Image: second}
    assert toolkit.format_options.max_objects == 1
    assert not options.formatters  # options given at creation are not changed


def test_toolkit_override_applies_after_overlay():
    logger.info("===== Test::toolkit override applies to the results' text after an overlay =====")
    toolkit = LlmToolkit()
    toolkit.formatter(CObjectDetectionIO)(_people_only)
    image_io = CImageIO(IODataType.IMAGE, np.zeros((50, 60, 3), dtype=np.uint8))
    parts = toolkit.format_output(with_overlay(image_io, _detection_io()))
    assert isinstance(parts[0], LlmInputImageContent)
    assert parts[-1] == LlmInputTextContent(text="2 people")


class _CountIO(CObjectDetectionIO):
    """I/O type whose formatter is registered globally after the toolkit is created (e.g. a HUB plugin)."""


def test_toolkit_sees_global_formatters_registered_later():
    logger.info("===== Test::toolkit uses global formatters registered after its creation =====")
    toolkit = LlmToolkit()
    toolkit.formatter(Image.Image)(lambda obj, options: [LlmInputTextContent(text="image")])

    @llm_formatter(_CountIO)
    def format_count(io, options):
        return [LlmInputTextContent(text="count")]

    try:
        assert toolkit.format_output(_CountIO()) == [LlmInputTextContent(text="count")]
    finally:
        default_registry.unregister(_CountIO)
    assert toolkit.format_output(_CountIO()) == to_llm_content(CObjectDetectionIO())


def test_toolkit_override_hands_over_with_none():
    logger.info("===== Test::toolkit override returning None falls back to the global formatter =====")
    toolkit = _detection_toolkit()

    @toolkit.formatter(CObjectDetectionIO)
    def people_if_any(io, options):
        n = sum(o.label == "person" for o in io.get_objects())
        return [LlmInputTextContent(text=f"{n} people")] if n else None

    assert toolkit.format_output(_detection_io()) == [LlmInputTextContent(text="2 people")]
    assert toolkit.format_output(CObjectDetectionIO()) == to_llm_content(CObjectDetectionIO())


def test_format_options_reach_formatters():
    logger.info("===== Test::toolkit format options reach formatters =====")
    options = LlmFormatOptions(json_indent=None, max_objects=1)
    toolkit = _detection_toolkit(format_options=options)
    context = _make_context(("call_1", "detect", {}))

    toolkit.execute_tools(context)

    assert _get_outputs(context)["call_1"].output == to_llm_content(_detection_io(), options)
    assert "… 2 more objects not listed" in _get_outputs(context)["call_1"].output[0].text
    assert toolkit.format_output({"a": 1}) == [LlmInputTextContent(text='{"a":1}')]


def test_custom_format_output_wins():
    logger.info("===== Test::execute_tools(format_output=...) overrides everything =====")
    toolkit = _detection_toolkit()
    toolkit.formatter(CObjectDetectionIO)(_people_only)
    context = _make_context(("call_1", "detect", {}))

    toolkit.execute_tools(context, format_output=lambda output: [LlmInputTextContent(text="custom")])

    assert _get_outputs(context)["call_1"].output == [LlmInputTextContent(text="custom")]


def test_exceptions_importable_from_llm_package():
    logger.info("===== Test::exceptions importable from ikomia.dataprocess.llm =====")
    from ikomia.dataprocess import llm
    from ikomia.dataprocess.llm import exceptions

    for name in exceptions.__all__:
        assert getattr(llm, name) is getattr(exceptions, name)
        assert name in llm.__all__
    for name in llm.__all__:
        assert hasattr(llm, name)


def test_tool_registers_function_tool():
    logger.info("===== Test::toolkit.tool registers an LlmFunctionTool =====")
    toolkit = LlmToolkit()

    def multiply(a: int, b: int = 2) -> int:
        """
        Multiply two integers.

        Args:
            a: first operand
            b: second operand
        """
        return a * b

    assert toolkit.tool(multiply) is multiply
    tool = toolkit.tools["multiply"]
    assert isinstance(tool, LlmFunctionTool)
    assert tool.fn is multiply
    assert tool.name == "multiply"
    assert tool.description == "Multiply two integers."
    assert tool.parameters_schema() == {
        "type": "object",
        "properties": {
            "a": {"type": "integer", "description": "first operand"},
            "b": {"type": "integer", "description": "second operand", "default": 2},
        },
        "required": ["a"],
    }

    # Same name: the new function replaces the previous tool
    def multiply(a: int) -> int:  # pylint: disable=E0102
        """Square."""
        return a * a

    toolkit.tool(multiply)
    assert toolkit.tools["multiply"].fn is multiply
    assert len(toolkit.tools) == 1


def test_get_schemas_three_formats():
    logger.info("===== Test::get_schemas() formats =====")
    toolkit = _make_toolkit()
    parameters = toolkit.tools["add"].parameters_schema()

    assert toolkit.get_schemas() == [
        {"type": "function", "name": "add", "description": "Add two integers.", "parameters": parameters}
    ]
    assert toolkit.get_schemas("openai_chat_completions") == [
        {"type": "function", "function": {"name": "add", "description": "Add two integers.", "parameters": parameters}}
    ]
    assert toolkit.get_schemas("anthropic_messages") == [
        {"name": "add", "description": "Add two integers.", "input_schema": parameters}
    ]
    assert json.loads(toolkit.get_schemas_json("anthropic_messages")) == toolkit.get_schemas("anthropic_messages")


class _EchoTool(LlmTool):
    """Custom tool recording the calls it receives."""

    def __init__(self):
        self.name = "echo"
        self.description = "Echo the text."
        self.calls = []

    def parameters_schema(self) -> dict:
        return {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}

    def invoke(self, arguments, format_output, cancellation):
        self.calls.append((arguments, cancellation))
        return format_output(arguments["text"].upper())


def test_custom_tool():
    logger.info("===== Test::custom LlmTool in the toolkit =====")
    toolkit = LlmToolkit()
    echo = _EchoTool()
    toolkit.tools[echo.name] = echo

    assert toolkit.get_schemas() == [
        {"type": "function", "name": "echo", "description": "Echo the text.", "parameters": echo.parameters_schema()}
    ]

    cancellation = LlmToolCancellation()
    context = _make_context(("call_1", "echo", {"text": "hi"}))
    toolkit.execute_tools(context, cancellation=cancellation)

    assert echo.calls == [({"text": "hi"}, cancellation)]
    assert _get_outputs(context)["call_1"].output == [LlmInputTextContent(text="HI")]

    # Without a cancellation argument, the tool still receives a (fresh) scope
    toolkit.execute_tools(_make_context(("call_2", "echo", {"text": "a"})))
    assert isinstance(echo.calls[-1][1], LlmToolCancellation)
    assert echo.calls[-1][1] is not cancellation


def test_cancellation_callbacks():
    logger.info("===== Test::LlmToolCancellation callbacks =====")
    cancellation = LlmToolCancellation()
    calls = []

    # Only inside the with block
    with cancellation.on_cancel(lambda: calls.append("left")):
        pass
    assert not cancellation.cancelled
    cancellation.raise_if_cancelled()

    with cancellation.on_cancel(lambda: calls.append("first")):
        with cancellation.on_cancel(lambda: calls.append("second")):
            cancellation.cancel()
            cancellation.cancel()  # idempotent
    assert calls == ["first", "second"]
    assert cancellation.cancelled
    with pytest.raises(LlmToolCancelledError):
        cancellation.raise_if_cancelled()

    # Not registered once cancelled, and cancel() does nothing more
    with cancellation.on_cancel(lambda: calls.append("late")):
        cancellation.cancel()
    assert calls == ["first", "second"]


def test_cancellation_failing_callback():
    logger.info("===== Test::LlmToolCancellation failing callback =====")
    cancellation = LlmToolCancellation()
    calls = []

    def fail():
        raise RuntimeError("callback failed")

    with cancellation.on_cancel(fail), cancellation.on_cancel(lambda: calls.append("ran")):
        cancellation.cancel()
    assert calls == ["ran"]


def test_cancellation_from_another_thread():
    logger.info("===== Test::LlmToolCancellation.cancel() from another thread =====")
    cancellation = LlmToolCancellation()
    started = threading.Event()
    stopped = threading.Event()

    def cancel_when_started():
        started.wait(5.0)
        cancellation.cancel()

    thread = threading.Thread(target=cancel_when_started)
    thread.start()
    with cancellation.on_cancel(stopped.set):
        started.set()
        assert stopped.wait(5.0)
    thread.join(5.0)
    assert cancellation.cancelled


def test_execute_tools_already_cancelled():
    logger.info("===== Test::execute_tools() with a cancelled scope runs no tool =====")
    toolkit = LlmToolkit()
    echo = _EchoTool()
    toolkit.tools[echo.name] = echo
    cancellation = LlmToolCancellation()
    cancellation.cancel()
    context = _make_context(("call_1", "echo", {"text": "a"}), ("call_2", "does_not_exist", {}))

    toolkit.execute_tools(context, cancellation=cancellation)

    assert echo.calls == []
    assert context.get_pending_function_calls() == []
    outputs = _get_outputs(context)
    assert set(outputs) == {"call_1", "call_2"}
    for output in outputs.values():
        assert "cancelled" in output.output[0].text


def test_execute_tools_cancelled_during_call():
    logger.info("===== Test::execute_tools() cancelled by a call: the next ones don't run =====")
    toolkit = LlmToolkit()
    cancellation = LlmToolCancellation()
    ran = []

    # Each tool cancels the scope: only the first call in context order runs
    def make_tool(name):
        def fn() -> str:
            """Cancel the turn, then finish."""
            ran.append(name)
            cancellation.cancel()
            return name

        fn.__name__ = name
        return fn

    toolkit.tool(make_tool("first"))
    toolkit.tool(make_tool("second"))
    context = _make_context(("call_first", "first", {}), ("call_second", "second", {}))
    toolkit.execute_tools(context, cancellation=cancellation)

    assert ran == ["first"]
    outputs = _get_outputs(context)
    assert set(outputs) == {"call_first", "call_second"}
    assert outputs["call_first"].output == [LlmInputTextContent(text="first")]  # function tools run to completion
    assert "cancelled" in outputs["call_second"].output[0].text


def test_execute_tools_runs_in_context_order():
    logger.info("===== Test::execute_tools() runs calls and writes outputs in context order =====")
    toolkit = LlmToolkit()
    ran = []

    def make_tool(name):
        def fn() -> str:
            """Record the call."""
            ran.append(name)
            return name

        fn.__name__ = name
        return fn

    for name in ("a", "b", "c"):
        toolkit.tool(make_tool(name))

    context = _make_context(("call_a", "a", {}), ("call_b", "b", {}), ("call_c", "c", {}))
    toolkit.execute_tools(context)

    assert ran == ["a", "b", "c"]
    output_ids = [item.call_id for item in context.get_items() if isinstance(item, LlmFunctionCallOutput)]
    assert output_ids == ["call_a", "call_b", "call_c"]


def test_llm_toolkit():
    test_exceptions_importable_from_llm_package()
    test_tool_registers_function_tool()
    test_get_schemas_three_formats()
    test_custom_tool()
    test_cancellation_callbacks()
    test_cancellation_failing_callback()
    test_cancellation_from_another_thread()
    test_execute_tools_already_cancelled()
    test_execute_tools_cancelled_during_call()
    test_execute_tools_runs_in_context_order()
    test_unknown_tool_gets_error_output()
    test_unknown_tool_does_not_block_known_tools()
    test_unknown_tool_uses_custom_error_formatter()
    test_unknown_tool_with_empty_toolkit()
    test_tool_output_goes_through_to_llm_content()
    test_toolkit_formatter_is_local()
    test_toolkit_formatter_keeps_options_and_previous_overrides()
    test_toolkit_override_applies_after_overlay()
    test_format_options_reach_formatters()
    test_custom_format_output_wins()
    logger.info("\n✅ All LlmToolkit tests passed!")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tests",
        type=str,
        default="all",
        help="List of tests to execute (comma-separated string, default=all)",
    )

    opt = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    test_llm_toolkit()
