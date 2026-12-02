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

from ikomia.core import IODataType
from ikomia.dataprocess import CImageIO, CObjectDetectionIO
from ikomia.dataprocess.io import DataDictIO
from ikomia.dataprocess.io.llm import (
    LlmFormatOptions,
    LlmFormatterRegistry,
    LlmInputImageContent,
    LlmInputTextContent,
    default_registry,
    llm_formatter,
    to_llm_content,
)
from ikomia.dataprocess.io.llm.formatting import register_basic, register_images
from ikomia.utils.llm import LlmToolkit

logger = logging.getLogger(__name__)


def _image_array(width: int = 8, height: int = 6) -> np.ndarray:
    rng = np.random.default_rng(0)
    return rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)


def _data_dict_io(data: dict) -> DataDictIO:
    io = DataDictIO()
    io.data = data
    return io


def _detection_io() -> CObjectDetectionIO:
    det = CObjectDetectionIO()
    det.add_object(0, "person", 0.92, 10.0, 21.0, 100.0, 201.0, [255, 0, 0])
    det.add_object(1, "dog", 0.5, 300.0, 200.0, 50.0, 40.0, [0, 255, 0])
    return det


class _MyDetectionIO(CObjectDetectionIO):
    """Python subclass of a bound I/O class."""


def _text(parts) -> list[str]:
    return [p.text for p in parts]


# --- Parity with LlmToolkit._default_format_output (temporary: removed in Step 3) ---


def _parity_cases():
    img_io = CImageIO(IODataType.IMAGE, _image_array())
    return {
        "str": "text",
        "text_part": LlmInputTextContent(text="hello"),
        "image_part": LlmInputImageContent(image_url="data:image/png;base64,AAAA"),
        "pil_image": Image.fromarray(_image_array()),
        "pil_image_gray": Image.fromarray(_image_array()[:, :, 0]),
        "image_io": img_io,
        "detection_io": _detection_io(),
        "data_dict_io": _data_dict_io({"a": [1, 2], "b": "é"}),
        "dict": {"a": 1},
        "plain_list": [1, "a"],
        "plain_tuple": (1, None, 2.5),
        "string_list": ["a", "b"],
        "empty_list": [],
        "rich_list": [img_io, "caption"],
        "mixed_list": [_detection_io(), {"x": 1}, "end"],
        "non_serializable": {"arr": np.arange(3)},
        "number": 42,
        "none": None,
    }


@pytest.mark.parametrize("case", list(_parity_cases()))
def test_parity_with_default_format_output(case):
    obj = _parity_cases()[case]
    assert to_llm_content(obj) == LlmToolkit._default_format_output(obj)


# --- Registry behaviour ---


def test_returns_content_parts():
    parts = to_llm_content(CImageIO(IODataType.IMAGE, _image_array()))
    assert len(parts) == 1
    assert isinstance(parts[0], LlmInputImageContent)
    assert parts[0].image_url.startswith("data:image/png;base64,")


def test_mro_fallback_for_python_subclass():
    det = _MyDetectionIO()
    det.add_object(0, "cat", 0.7, 1.0, 2.0, 3.0, 4.0, [0, 0, 255])
    assert to_llm_content(det) == [LlmInputTextContent(text=det.to_json(["json_format", "indented"]))]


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
    assert to_llm_content(det, registry=registry) == [
        LlmInputTextContent(text=det.to_json(["json_format", "indented"]))
    ]
    assert calls == [det]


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
    assert parts[3].text == "[\n  1,\n  2\n]"


def test_options_reach_formatters():
    compact = LlmFormatOptions(json_indent=None)
    assert _text(to_llm_content({"a": [1, 2]}, compact)) == ['{"a": [1, 2]}']
    det = _detection_io()
    assert _text(to_llm_content(det, compact)) == [det.to_json(["json_format", "compact"])]


def test_options_are_frozen():
    options = LlmFormatOptions()
    with pytest.raises(dataclasses.FrozenInstanceError):
        options.json_indent = None
    assert dataclasses.replace(options, json_indent=None).json_indent is None
    assert options.json_indent == 2
