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

import numpy as np
import pytest

from ikomia.core import CPointF
from ikomia.dataprocess import CSemanticSegmentationIO, CTextIO
from ikomia.dataprocess.io import DataDictIO, TextStreamIO
from ikomia.dataprocess.io.llm import LlmFormatOptions, LlmInputTextContent, to_llm_content

RED = [255, 0, 0]


def _text(obj, options: LlmFormatOptions | None = None) -> str:
    parts = to_llm_content(obj, options)
    assert len(parts) == 1
    assert isinstance(parts[0], LlmInputTextContent)
    return parts[0].text


# --- OCR ---


def _ocr_io() -> CTextIO:
    ocr = CTextIO()
    ocr.add_text_field(0, "word", "Hello", 0.97, 1.0, 2.0, 30.0, 10.0, RED)
    polygon = [CPointF(1.0, 14.0), CPointF(33.0, 14.0), CPointF(33.0, 24.0), CPointF(1.0, 24.0)]
    ocr.add_text_field(1, "word", "world", 0.95, polygon, RED)
    return ocr


def test_ocr_text():
    assert _text(_ocr_io()) == (
        "OCR: 2 text fields. Boxes are [x, y, width, height] in pixels.\n"
        "Full text:\n"
        "Hello\n"
        "world\n"
        '#1 "Hello" 0.97 box=[1,2,30,10]\n'
        '#2 "world" 0.95 box=[1,14,32,10]'
    )


def test_ocr_empty():
    assert _text(CTextIO()) == "OCR: no text found."


def test_ocr_quotes_and_newlines_escaped():
    ocr = CTextIO()
    ocr.add_text_field(0, "line", 'say "hi"\nnow', 0.9, 0.0, 0.0, 10.0, 10.0, RED)
    lines = _text(ocr).split("\n")
    assert lines[0] == "OCR: 1 text field. Boxes are [x, y, width, height] in pixels."
    assert lines[-1] == '#1 "say \\"hi\\"\\nnow" 0.90 box=[0,0,10,10]'


def test_ocr_truncated_keeps_full_text():
    ocr = CTextIO()
    for i, conf in enumerate((0.5, 0.9, 0.7)):
        ocr.add_text_field(i, "word", f"w{i}", conf, float(i * 10), 0.0, 5.0, 5.0, RED)
    lines = _text(ocr, LlmFormatOptions(max_objects=1)).split("\n")
    assert lines[2:5] == ["w0", "w1", "w2"]
    assert lines[5:] == ['#2 "w1" 0.90 box=[10,0,5,5]', "… 2 more text fields not listed (lowest confidence)."]


# --- Semantic segmentation ---


def _semantic_io(mask: np.ndarray, names: list[str]) -> CSemanticSegmentationIO:
    io = CSemanticSegmentationIO()
    io.set_mask(mask)
    io.set_class_names(names)
    return io


def test_semantic_segmentation_sorted_by_share():
    mask = np.zeros((10, 10), dtype=np.uint8)
    mask[:3, :] = 1
    assert _text(_semantic_io(mask, ["bg", "road"])) == "Semantic segmentation (10×10): bg 70.0%, road 30.0%."


def test_semantic_segmentation_min_coverage_and_absent_classes():
    mask = np.zeros((100, 20), dtype=np.uint8)  # 2000 pixels
    mask[0, 0] = 1  # 0.05%
    mask[1, :4] = 2  # 0.2%
    text = _text(_semantic_io(mask, ["bg", "speck", "pole", "never"]))
    assert text == "Semantic segmentation (20×100): bg 99.8%, pole 0.2%."
    text = _text(_semantic_io(mask, ["bg", "speck", "pole"]), LlmFormatOptions(min_coverage=0))
    assert text.endswith("bg 99.8%, pole 0.2%, speck 0.1%.")
    text = _text(_semantic_io(mask, ["bg", "speck", "pole"]), LlmFormatOptions(min_coverage=0.01))
    assert text == "Semantic segmentation (20×100): bg 99.8%."


def test_semantic_segmentation_unnamed_class():
    mask = np.zeros((10, 10), dtype=np.uint8)
    mask[:5, :] = 7
    assert _text(_semantic_io(mask, ["bg"])) == "Semantic segmentation (10×10): bg 50.0%, class_7 50.0%."


def test_semantic_segmentation_float_mask():
    mask = np.zeros((10, 10), dtype=np.float32)
    mask[:2, :] = 3.0
    assert _text(_semantic_io(mask, ["bg", "a", "b", "c"])) == "Semantic segmentation (10×10): bg 80.0%, c 20.0%."
    mask[:2, :] = -1.0
    assert _text(_semantic_io(mask, ["bg", "a"])) == "Semantic segmentation (10×10): bg 80.0%, class_-1 20.0%."


def test_semantic_segmentation_no_class_above_min_coverage():
    mask = np.zeros((10, 10), dtype=np.uint8)
    mask[:5, :] = 1
    text = _text(_semantic_io(mask, ["a", "b"]), LlmFormatOptions(min_coverage=0.6))
    assert text == "Semantic segmentation (10×10): no class covers 60% or more."


def test_semantic_segmentation_empty():
    assert _text(CSemanticSegmentationIO()) == "Semantic segmentation: empty mask."


# --- DataDictIO ---


def test_data_dict_io_is_the_dict():
    io = DataDictIO()
    io.data = {"a": [1, 2], "b": "é"}
    assert _text(io) == '{"a":[1,2],"b":"é"}'
    assert _text(io, LlmFormatOptions(json_indent=2)) == '{\n  "a": [\n    1,\n    2\n  ],\n  "b": "é"\n}'


# --- Arrays ---


def test_small_array_listed():
    assert _text(np.array([0.1, 0.2, 0.3], dtype=np.float32)) == "Array [0.1,0.2,0.3]"
    assert _text(np.arange(6).reshape(2, 3)) == "Array [[0,1,2],[3,4,5]]"
    assert _text(np.array(3.5)) == "Array 3.5"
    assert _text(np.array([True, False])) == "Array [true,false]"


def test_large_array_summarized():
    array = np.linspace(-1.2, 3.4, 3 * 128, dtype=np.float32).reshape(3, 128)
    assert _text(array) == "Array shape=(3, 128) dtype=float32 min=-1.2 max=3.4 mean=1.1"


def test_large_array_with_non_finite_values():
    array = np.arange(30, dtype=np.float64)
    array[0] = np.nan
    array[1] = np.inf
    assert _text(array) == "Array shape=(30,) dtype=float64 min=2 max=29 mean=15.5 non_finite=2"


def test_other_large_arrays():
    assert _text(np.zeros((0, 10), dtype=np.float32)) == "Array shape=(0, 10) dtype=float32"
    assert _text(np.array(["x"] * 30)) == "Array shape=(30,) dtype=<U1"
    assert _text(np.zeros(30, dtype=np.uint16)) == "Array shape=(30,) dtype=uint16 min=0 max=0 mean=0"


def test_arrays_in_a_list():
    parts = to_llm_content([np.zeros(30), "caption"])
    assert [p.text for p in parts] == ["Array shape=(30,) dtype=float64 min=0 max=0 mean=0", "caption"]


# --- Fallbacks ---


def test_text_stream_is_not_read():
    # Reading could block until the producer closes the stream: the I/O's own (empty) JSON is used
    assert to_llm_content(TextStreamIO()) == [LlmInputTextContent(text="")]


@pytest.mark.parametrize("kwargs", [{"min_coverage": -0.1}, {"min_coverage": 1.5}])
def test_invalid_options(kwargs):
    with pytest.raises(ValueError):
        LlmFormatOptions(**kwargs)
