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

import dataclasses
import logging

import numpy as np
import pytest
from PIL import Image

from ikomia.core import CWorkflowTaskIO, IODataType
from ikomia.dataprocess import CBlobMeasureIO, CImageIO, CObjectDetectionIO
from ikomia.dataprocess.io.llm import (
    LlmContextIO,
    LlmFormatOptions,
    LlmFormatterRegistry,
    LlmInputImageContent,
    LlmInputTextContent,
    default_registry,
    llm_formatter,
    to_llm_content,
)
from ikomia.dataprocess.io.llm.formatting import register_basic, register_images

logger = logging.getLogger(__name__)


def _image_array(width: int = 8, height: int = 6) -> np.ndarray:
    rng = np.random.default_rng(0)
    return rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)


def _detection_io() -> CObjectDetectionIO:
    det = CObjectDetectionIO()
    det.add_object(0, "person", 0.92, 10.0, 21.0, 100.0, 201.0, [255, 0, 0])
    det.add_object(1, "dog", 0.5, 300.0, 200.0, 50.0, 40.0, [0, 255, 0])
    return det


class _MyDetectionIO(CObjectDetectionIO):
    """Python subclass of a bound I/O class."""


class _MyBlobIO(CBlobMeasureIO):
    """Python subclass of a bound I/O class with no specific formatter."""


def _text(parts) -> list[str]:
    return [p.text for p in parts]


# --- Registry behaviour ---


def test_returns_content_parts():
    parts = to_llm_content(CImageIO(IODataType.IMAGE, _image_array()))
    assert len(parts) == 1
    assert isinstance(parts[0], LlmInputImageContent)
    assert parts[0].image_url.startswith("data:image/jpeg;base64,")


def test_pil_image_becomes_image_part():
    for array in (_image_array(), _image_array()[:, :, 0]):
        parts = to_llm_content(Image.fromarray(array))
        assert len(parts) == 1
        assert parts[0].image_url.startswith("data:image/jpeg;base64,")


def test_python_io_uses_its_own_to_json():
    # LlmContextIO has no specific formatter: its own to_json is used
    context = LlmContextIO()
    context.add_message("user", "hello")
    assert to_llm_content(context) == [LlmInputTextContent(text=context.to_json(["json_format", "compact"]))]


def test_mro_fallback_for_python_subclass():
    det = _MyDetectionIO()
    plain = CObjectDetectionIO()
    for io in (det, plain):
        io.add_object(0, "cat", 0.7, 1.0, 2.0, 3.0, 4.0, [0, 0, 255])
    assert to_llm_content(det) == to_llm_content(plain)  # parent class formatter

    blob = _MyBlobIO()
    assert to_llm_content(blob) == [LlmInputTextContent(text=blob.to_json(["json_format", "compact"]))]


def _with(formatters, **kwargs) -> LlmFormatOptions:
    return LlmFormatOptions(formatters=formatters, **kwargs)


def test_subclass_formatter_wins():
    options = _with({_MyDetectionIO: lambda obj, options: [LlmInputTextContent(text="mine")]})
    assert _text(to_llm_content(_MyDetectionIO(), options)) == ["mine"]
    # The parent class is not affected
    assert _text(to_llm_content(CObjectDetectionIO(), options)) != ["mine"]


def test_none_hands_over_to_parent_formatter():
    calls = []

    def declining(obj, options):
        calls.append(obj)
        return None

    options = _with({_MyDetectionIO: declining, _MyBlobIO: declining})
    det = _MyDetectionIO()
    assert to_llm_content(det, options) == [LlmInputTextContent(text="Object detection: no objects.")]
    assert calls == [det]

    blob = _MyBlobIO()
    assert to_llm_content(blob, options) == [LlmInputTextContent(text=blob.to_json(["json_format", "compact"]))]


def test_no_formatter_raises_type_error():
    registry = LlmFormatterRegistry()
    with pytest.raises(TypeError):
        registry.format(1, LlmFormatOptions())


# --- Overrides in options ---


def test_override_does_not_change_global_formatters():
    global_fn = default_registry.get(CObjectDetectionIO)
    options = _with({CObjectDetectionIO: lambda obj, options: [LlmInputTextContent(text="override")]})
    assert _text(to_llm_content(_detection_io(), options)) == ["override"]
    assert default_registry.get(CObjectDetectionIO) is global_fn
    assert _text(to_llm_content(_detection_io())) != ["override"]
    # Anything else uses the global formatters
    assert to_llm_content({"a": 1}, options) == to_llm_content({"a": 1})


def test_override_none_hands_over_to_global_formatter_of_same_class():
    calls = []

    def declining(obj, options):
        calls.append(obj)
        return None

    det = _detection_io()
    assert to_llm_content(det, _with({CObjectDetectionIO: declining})) == to_llm_content(det)
    assert calls == [det]


def test_specific_global_formatter_wins_over_base_class_override():
    options = _with({CWorkflowTaskIO: lambda obj, options: [LlmInputTextContent(text="base override")]})
    # The global CObjectDetectionIO formatter is more specific than the CWorkflowTaskIO override
    assert _text(to_llm_content(_detection_io(), options)) != ["base override"]
    assert _text(to_llm_content(_MyBlobIO(), options)) == ["base override"]


def test_global_formatters_registered_later_are_used_with_overrides():
    options = _with({int: lambda obj, options: [LlmInputTextContent(text="int")]})

    @llm_formatter(_MyDetectionIO)
    def global_fn(obj, options):
        return [LlmInputTextContent(text="global")]

    try:
        assert _text(to_llm_content(_MyDetectionIO(), options)) == ["global"]
    finally:
        default_registry.unregister(_MyDetectionIO)
    assert default_registry.get(_MyDetectionIO) is None
    assert _text(to_llm_content(_MyDetectionIO(), options)) == ["Object detection: no objects."]


def test_override_makes_items_rich_in_lists():
    plain = [3, "a"]
    assert _text(to_llm_content(plain)) == ['[3,"a"]']
    options = _with({int: lambda obj, options: [LlmInputTextContent(text=f"int {obj}")]})
    assert _text(to_llm_content(plain, options)) == ["int 3", "a"]


def test_overrides_kept_by_replace_and_read_only():
    fn = lambda obj, options: []  # noqa: E731
    source = {int: fn}
    options = _with(source)
    source[str] = fn
    assert dict(options.formatters) == {int: fn}  # copied
    with pytest.raises(TypeError):
        options.formatters[str] = fn  # read-only
    assert dataclasses.replace(options, decimals=4).formatters == options.formatters
    assert options == _with({int: fn})
    hash(options)  # formatters are not part of the hash


@pytest.mark.parametrize("formatters", [{42: lambda obj, options: []}, {int: 42}])
def test_invalid_overrides(formatters):
    with pytest.raises(TypeError):
        LlmFormatOptions(formatters=formatters)


def test_resolve_with_overrides():
    registry = LlmFormatterRegistry()
    global_int = registry.register(int, lambda o, opt: [])
    global_obj = registry.register(object, lambda o, opt: [])
    override_int, override_obj = (lambda o, opt: []), (lambda o, opt: [])
    overrides = {int: override_int, object: override_obj}
    assert registry.resolve(int, overrides) == [override_int, global_int, override_obj, global_obj]
    assert registry.resolve(int) == [global_int, global_obj]
    assert registry.has_specific_formatter(3)
    assert LlmFormatterRegistry().has_specific_formatter(3, _with({int: override_int}))
    assert not LlmFormatterRegistry().has_specific_formatter(3)


# --- Registry ---


def test_register_as_decorator_returns_function():
    registry = LlmFormatterRegistry()

    @registry.register(int)
    def format_int(obj, options):
        return [LlmInputTextContent(text=f"int {obj}")]

    assert callable(format_int)
    assert registry.get(int) is format_int
    assert _text(registry.format(3, LlmFormatOptions())) == ["int 3"]
    registry.unregister(int)
    assert registry.get(int) is None


def test_register_rejects_non_class():
    registry = LlmFormatterRegistry()
    with pytest.raises(TypeError):
        registry.register(42, lambda obj, options: [])
    with pytest.raises(TypeError):
        registry.register(int, 42)
    with pytest.raises(TypeError):
        LlmFormatterRegistry({42: lambda obj, options: []})


def test_resolve_order_and_specific_formatter():
    registry = LlmFormatterRegistry()
    register_basic(registry)
    register_images(registry)
    resolved = registry.resolve(_MyDetectionIO)
    assert resolved == [registry.get(c) for c in (_MyDetectionIO.__mro__) if registry.get(c) is not None]
    assert resolved[-1] is registry.get(object)
    assert registry.has_specific_formatter(CObjectDetectionIO())
    assert registry.has_specific_formatter("text")
    assert not registry.has_specific_formatter({"a": 1})
    assert not registry.has_specific_formatter(3)


def test_formatter_errors_propagate():
    def broken(obj, options):
        raise ValueError("boom")

    options = _with({CObjectDetectionIO: broken})
    with pytest.raises(ValueError, match="boom"):
        to_llm_content(_detection_io(), options)
    with pytest.raises(ValueError, match="boom"):
        to_llm_content([_detection_io(), "caption"], options)


def test_nested_list_in_rich_list_is_formatted_recursively():
    img_io = CImageIO(IODataType.IMAGE, _image_array())
    parts = to_llm_content([img_io, [img_io, "a"], [1, 2]])
    assert [type(p) for p in parts] == [
        LlmInputImageContent,
        LlmInputImageContent,
        LlmInputTextContent,
        LlmInputTextContent,
    ]
    assert parts[2].text == "a"
    assert parts[3].text == "[1,2]"


def test_options_reach_formatters():
    indented = LlmFormatOptions(json_indent=2)
    assert _text(to_llm_content({"a": [1, 2]}, indented)) == ['{\n  "a": [\n    1,\n    2\n  ]\n}']
    blob = CBlobMeasureIO()
    assert _text(to_llm_content(blob, indented)) == [blob.to_json(["json_format", "indented"])]
    assert "#1 person 0.9 " in to_llm_content(_detection_io(), LlmFormatOptions(decimals=1))[0].text


def test_options_are_frozen():
    options = LlmFormatOptions()
    with pytest.raises(dataclasses.FrozenInstanceError):
        options.json_indent = 2
    assert dataclasses.replace(options, json_indent=2).json_indent == 2
    assert options.json_indent is None


def test_compact_json_by_default():
    assert _text(to_llm_content({"a": [1, 2], "b": "é"})) == ['{"a":[1,2],"b":"é"}']
    blob = CBlobMeasureIO()
    assert _text(to_llm_content(blob)) == [blob.to_json(["json_format", "compact"])]
    assert _text(to_llm_content({"a": 1}, LlmFormatOptions(json_indent=0))) == ['{"a":1}']
