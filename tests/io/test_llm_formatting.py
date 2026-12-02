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


def test_subclass_formatter_wins():
    registry = default_registry.copy()
    registry.register(_MyDetectionIO, lambda obj, options: [LlmInputTextContent(text="mine")])
    assert _text(to_llm_content(_MyDetectionIO(), registry=registry)) == ["mine"]
    # The parent class is not affected
    assert _text(to_llm_content(CObjectDetectionIO(), registry=registry)) != ["mine"]


def test_none_hands_over_to_parent_formatter():
    registry = default_registry.copy()
    calls = []

    def declining(obj, options):
        calls.append(obj)
        return None

    registry.register(_MyDetectionIO, declining)
    det = _MyDetectionIO()
    assert to_llm_content(det, registry=registry) == [LlmInputTextContent(text="Object detection: no objects.")]
    assert calls == [det]

    registry.register(_MyBlobIO, declining)
    blob = _MyBlobIO()
    assert to_llm_content(blob, registry=registry) == [
        LlmInputTextContent(text=blob.to_json(["json_format", "compact"]))
    ]


def test_no_formatter_raises_type_error():
    registry = LlmFormatterRegistry()
    with pytest.raises(TypeError):
        to_llm_content(1, registry=registry)


def test_copy_isolation():
    copy = default_registry.copy()
    fn = copy.register(_MyDetectionIO, lambda obj, options: [])
    assert default_registry.get(_MyDetectionIO) is None
    assert copy.get(_MyDetectionIO) is fn

    @llm_formatter(_MyDetectionIO)
    def global_fn(obj, options):
        return [LlmInputTextContent(text="global")]

    try:
        assert default_registry.get(_MyDetectionIO) is global_fn
        assert copy.get(_MyDetectionIO) is fn
    finally:
        default_registry.unregister(_MyDetectionIO)
    assert default_registry.get(_MyDetectionIO) is None


def test_copy_keeps_parent():
    parent = default_registry.child()
    registry = LlmFormatterRegistry({int: lambda obj, options: []}, parent=parent)
    copy = registry.copy()
    assert copy.parent is parent
    assert copy.get(int) is registry.get(int)
    copy.unregister(int)
    assert registry.get(int) is not None


# --- Child registries ---


def test_child_overrides_without_changing_parent():
    child = default_registry.child()
    assert child.parent is default_registry
    assert child.get(CObjectDetectionIO) is None
    fn = child.register(CObjectDetectionIO, lambda obj, options: [LlmInputTextContent(text="child")])

    assert default_registry.get(CObjectDetectionIO) is not fn
    assert _text(to_llm_content(_detection_io(), registry=child)) == ["child"]
    assert _text(to_llm_content(_detection_io())) != ["child"]
    # Anything else comes from the parent
    assert to_llm_content({"a": 1}, registry=child) == to_llm_content({"a": 1})


def test_child_sees_parent_formatters_registered_later():
    child = default_registry.child()

    @llm_formatter(_MyDetectionIO)
    def global_fn(obj, options):
        return [LlmInputTextContent(text="global")]

    try:
        assert _text(to_llm_content(_MyDetectionIO(), registry=child)) == ["global"]
    finally:
        default_registry.unregister(_MyDetectionIO)
    assert _text(to_llm_content(_MyDetectionIO(), registry=child)) == ["Object detection: no objects."]


def test_child_none_hands_over_to_parent_for_same_class():
    child = default_registry.child()
    calls = []

    @child.register(CObjectDetectionIO)
    def declining(obj, options):
        calls.append(obj)
        return None

    det = _detection_io()
    assert to_llm_content(det, registry=child) == to_llm_content(det)
    assert calls == [det]


def test_specific_class_wins_over_nearer_layer():
    child = default_registry.child()
    child.register(CWorkflowTaskIO, lambda obj, options: [LlmInputTextContent(text="child base")])
    # The parent's CObjectDetectionIO formatter is more specific than the child's base-class one
    assert _text(to_llm_content(_detection_io(), registry=child)) != ["child base"]
    assert _text(to_llm_content(_MyBlobIO(), registry=child)) == ["child base"]


def test_resolve_order_across_layers():
    parent = LlmFormatterRegistry()
    child = parent.child()
    grandchild = child.child()
    parent_int, parent_obj = parent.register(int, lambda o, opt: []), parent.register(object, lambda o, opt: [])
    child_int = child.register(int, lambda o, opt: [])
    grandchild_obj = grandchild.register(object, lambda o, opt: [])
    assert grandchild.resolve(int) == [child_int, parent_int, grandchild_obj, parent_obj]


def test_child_specific_formatter_and_unregister():
    parent = LlmFormatterRegistry()
    child = parent.child()
    parent.register(int, lambda obj, options: [LlmInputTextContent(text="parent")])
    assert child.has_specific_formatter(3)
    assert not child.has_specific_formatter({"a": 1})

    child.register(int, lambda obj, options: [LlmInputTextContent(text="child")])
    assert _text(child.format(3, LlmFormatOptions())) == ["child"]
    child.unregister(int)
    assert _text(child.format(3, LlmFormatOptions())) == ["parent"]
    child.unregister(int)  # parent formatter is not removed
    assert parent.get(int) is not None


def test_parent_must_be_registry():
    with pytest.raises(TypeError):
        LlmFormatterRegistry(parent={})


def test_register_as_decorator_returns_function():
    registry = LlmFormatterRegistry()

    @registry.register(int)
    def format_int(obj, options):
        return [LlmInputTextContent(text=f"int {obj}")]

    assert callable(format_int)
    assert registry.get(int) is format_int
    assert _text(registry.format(3, LlmFormatOptions())) == ["int 3"]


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
    registry = default_registry.copy()

    def broken(obj, options):
        raise ValueError("boom")

    registry.register(CObjectDetectionIO, broken)
    with pytest.raises(ValueError, match="boom"):
        to_llm_content(_detection_io(), registry=registry)
    with pytest.raises(ValueError, match="boom"):
        to_llm_content([_detection_io(), "caption"], registry=registry)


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
