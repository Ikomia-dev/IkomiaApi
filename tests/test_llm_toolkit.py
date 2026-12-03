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

import numpy as np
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
from ikomia.dataprocess.llm import LlmToolkit
from ikomia.dataprocess.llm.exceptions import LlmError, LlmUnknownToolError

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


def test_llm_toolkit():
    test_exceptions_importable_from_llm_package()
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
