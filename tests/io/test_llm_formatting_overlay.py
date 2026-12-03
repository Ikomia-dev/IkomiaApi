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

import base64
import dataclasses
import io

import numpy as np
import pytest
from PIL import Image

from ikomia.core import CPointF, IODataType
from ikomia.dataprocess import CImageIO, CInstanceSegmentationIO, CKeypointsIO, CObjectDetectionIO, CTextIO
from ikomia.dataprocess.io.llm import (
    LlmFormatOptions,
    LlmInputImageContent,
    LlmInputTextContent,
    to_llm_content,
    with_overlay,
)
from ikomia.dataprocess.io.llm.formatting import LlmImageWithResults, format_number, render_overlay
from ikomia.dataprocess.io.llm.formatting.overlay import result_options

GRAY = 128
PNG = LlmFormatOptions(image_format="png")


def _image_io(width: int = 400, height: int = 300) -> CImageIO:
    return CImageIO(IODataType.IMAGE, np.full((height, width, 3), GRAY, dtype=np.uint8))


def _detection_io() -> CObjectDetectionIO:
    det = CObjectDetectionIO()
    det.add_object(0, "person", 0.92, 50.0, 60.0, 100.0, 80.0, [255, 0, 0])
    det.add_object(1, "dog", 0.5, 250.0, 150.0, 80.0, 100.0, [0, 0, 255])
    return det


def _decode(part: LlmInputImageContent) -> np.ndarray:
    data = part.image_url.split(",", 1)[1]
    return np.asarray(Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB"))


def _changed(image: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> bool:
    return bool(np.any(image[y0:y1, x0:x1] != GRAY))


def test_with_overlay_gives_image_then_text():
    det = _detection_io()
    parts = to_llm_content(with_overlay(_image_io(), det), PNG)

    assert isinstance(parts[0], LlmInputImageContent)
    assert parts[1:] == to_llm_content(det, PNG)

    image = _decode(parts[0])
    assert image.shape == (300, 400, 3)
    assert _changed(image, 48, 58, 153, 63)  # top edge of box #1
    assert _changed(image, 248, 148, 333, 153)  # top edge of box #2
    assert not _changed(image, 180, 200, 230, 290)  # far from both boxes
    assert not _changed(image, 70, 80, 130, 130)  # inside box #1: outlines only


def test_overlay_labels_use_box_color():
    image = _decode(to_llm_content(with_overlay(_image_io(), _detection_io()), PNG)[0])
    label_area = image[40:60, 50:80].reshape(-1, 3)
    assert any((pixel == [255, 0, 0]).all() for pixel in label_area)


def test_overlay_respects_max_objects():
    options = LlmFormatOptions(image_format="png", max_objects=1)
    parts = to_llm_content(with_overlay(_image_io(), _detection_io()), options)
    image = _decode(parts[0])
    assert _changed(image, 48, 58, 153, 63)  # #1 (highest confidence) drawn
    assert not _changed(image, 248, 140, 333, 253)  # #2 not drawn
    assert "… 1 more object not listed" in parts[1].text


def test_overlay_downscaled_first_with_original_size_note():
    big = CImageIO(IODataType.IMAGE, np.full((3000, 4000, 3), GRAY, dtype=np.uint8))
    det = CObjectDetectionIO()
    det.add_object(0, "car", 0.9, 1000.0, 1000.0, 1000.0, 1000.0, [255, 0, 0])
    parts = to_llm_content(with_overlay(big, det), PNG)

    image = _decode(parts[0])
    assert image.shape == (1176, 1568, 3)
    assert parts[1] == LlmInputTextContent(text="Image 4000×3000, sent at 1568×1176.")
    assert parts[2].text.endswith("#1 car 0.90 box=[1000,1000,1000,1000]")  # original pixels
    # Box drawn at the scaled position (1000 * 0.392 = 392)
    assert _changed(image, 390, 395, 400, 450)
    assert not _changed(image, 300, 600, 360, 700)


def test_overlay_label_readable_after_downscaling():
    big = CImageIO(IODataType.IMAGE, np.full((2160, 3840, 3), GRAY, dtype=np.uint8))
    det = CObjectDetectionIO()
    det.add_object(0, "car", 0.9, 1000.0, 1000.0, 400.0, 400.0, [255, 0, 0])
    image = np.asarray(render_overlay(big, [det], LlmFormatOptions()))
    assert image.shape == (882, 1568, 3)
    # Box top-left drawn at (408, 408). Label background (red) above it: at least 15 px high at the sent size
    rows = np.flatnonzero(np.all(image[:, 410:425] == [255, 0, 0], axis=2).any(axis=1))
    assert np.count_nonzero(rows < 405) >= 15


def test_instance_segmentation_keypoints_ocr_and_oriented_overlays():
    iseg = CInstanceSegmentationIO()
    iseg.init("test", 0, 400, 300)
    mask = np.zeros((300, 400), dtype=np.uint8)
    mask[100:200, 150:250] = 1
    iseg.add_object(0, 0, 1, "blob", 0.8, 150.0, 100.0, 100.0, 100.0, mask, [0, 0, 255])

    kp = CKeypointsIO()
    kp.add_object(0, "person", 0.9, 20.0, 20.0, 60.0, 120.0, [(0, CPointF(50.0, 40.0))], [255, 0, 255])

    ocr = CTextIO()
    ocr.add_text_field(0, "word", "Hi", 0.9, 300.0, 250.0, 60.0, 30.0, [255, 140, 0])

    det = CObjectDetectionIO()
    det.add_object(0, "ship", 0.8, 330.0, 80.0, 60.0, 20.0, 45.0, [0, 180, 180])

    for result, inside in ((iseg, (190, 140, 210, 160)), (kp, (48, 38, 53, 43)), (ocr, (298, 248, 362, 253))):
        image = _decode(to_llm_content(with_overlay(_image_io(), result), PNG)[0])
        assert _changed(image, *inside), type(result).__name__

    # 45° box centred on (330, 80): edge from (316, 52) to (358, 94), an axis-aligned box would reach (360, 70)
    image = _decode(to_llm_content(with_overlay(_image_io(), det), PNG)[0])
    assert _changed(image, 334, 67, 340, 77)
    assert not _changed(image, 355, 65, 365, 75)


def test_source_ios_unchanged():
    image_io = _image_io()
    det = _detection_io()
    before = image_io.get_image().copy()
    to_llm_content(with_overlay(image_io, det))
    assert np.array_equal(image_io.get_image(), before)
    assert [(o.label, o.box) for o in det.get_objects()] == [(o.label, o.box) for o in _detection_io().get_objects()]


def test_overlay_of_gray_and_rgba_matches_rgb():
    # Downscaled before the RGB conversion: same pixels as the equivalent RGB image
    rng = np.random.default_rng(0)
    gray = rng.integers(0, 256, size=(300, 400), dtype=np.uint8)
    rgb = np.repeat(gray[:, :, np.newaxis], 3, axis=2)
    rgba = np.dstack([rgb, rng.integers(0, 256, size=(300, 400), dtype=np.uint8)])
    options = LlmFormatOptions(image_max_side=150)
    expected = np.asarray(render_overlay(rgb, [_detection_io()], options))
    assert expected.shape == (112, 150, 3)
    for image in (gray, gray[:, :, np.newaxis], rgba, Image.fromarray(gray), Image.fromarray(rgba)):
        assert np.array_equal(np.asarray(render_overlay(image, [_detection_io()], options)), expected)


def test_with_overlay_accepts_pil_and_arrays():
    array = np.full((50, 60, 3), GRAY, dtype=np.uint8)
    for image in (array, Image.fromarray(array)):
        parts = to_llm_content(with_overlay(image, _detection_io()))
        assert isinstance(parts[0], LlmInputImageContent)


def test_with_overlay_rejects_unsupported_types():
    with pytest.raises(TypeError):
        with_overlay("image.png", _detection_io())
    with pytest.raises(TypeError):
        with_overlay(_image_io(), {"not": "a result"})
    with pytest.raises(TypeError):
        with_overlay(np.zeros((10, 10), dtype=np.float32))


def test_empty_image_io():
    parts = to_llm_content(with_overlay(CImageIO(IODataType.IMAGE), _detection_io()))
    assert parts[0] == LlmInputTextContent(text="Empty image.")
    assert parts[1].text.startswith("Object detection: 2 objects")


@pytest.mark.parametrize("dtype", [np.uint16, np.float32])
@pytest.mark.parametrize("channels", [0, 1, 3])
def test_non_uint8_image_io_overlay(dtype, channels):
    shape = (300, 400) if channels == 0 else (300, 400, channels)
    array = np.full(shape, 1000, dtype=dtype)
    array[0, 0] = 0  # gives a range, so the background normalizes to white
    parts = to_llm_content(with_overlay(CImageIO(IODataType.IMAGE, array), _detection_io()), PNG)
    image = _decode(parts[0])
    assert image.shape == (300, 400, 3)
    assert np.all(image[200:290, 180:230] == 255)  # far from both boxes
    assert np.any(image[58:63, 48:153] != 255)  # top edge of box #1
    assert parts[1].text.startswith("Object detection: 2 objects")


def test_two_channel_image_io_overlay_is_summarized():
    image_io = CImageIO(IODataType.IMAGE, np.zeros((10, 10, 2), dtype=np.float32))
    parts = to_llm_content(with_overlay(image_io, _detection_io()))
    assert parts[0].text.startswith("Array shape=(10, 10, 2)")
    assert parts[1].text.startswith("Object detection: 2 objects")

# --- List pairing ---


def test_list_pairing_with_overlay_option():
    det = _detection_io()
    options = LlmFormatOptions(image_format="png", overlay=True)
    parts = to_llm_content(["before", _image_io(), det, "after"], options)
    expected = to_llm_content(["before", with_overlay(_image_io(), det), "after"], options)
    assert parts == expected
    assert [type(p) for p in parts] == [LlmInputTextContent, LlmInputImageContent, LlmInputTextContent,
                                        LlmInputTextContent]


def test_list_pairing_keeps_first_position_and_all_results():
    det = _detection_io()
    ocr = CTextIO()
    ocr.add_text_field(0, "word", "Hi", 0.9, 10.0, 10.0, 20.0, 10.0, [255, 140, 0])
    options = LlmFormatOptions(overlay=True)
    parts = to_llm_content([det, "middle", _image_io(), ocr], options)
    assert isinstance(parts[0], LlmInputImageContent)
    assert parts[1].text.startswith("Object detection")
    assert parts[2].text.startswith("OCR")
    assert parts[3].text == "middle"


def test_list_pairing_off_by_default():
    parts = to_llm_content([_image_io(), _detection_io()], PNG)
    assert np.all(_decode(parts[0]) == GRAY)  # raw image


def test_list_pairing_not_applied_with_two_images():
    options = LlmFormatOptions(image_format="png", overlay=True)
    parts = to_llm_content([_image_io(), _image_io(), _detection_io()], options)
    assert len(parts) == 3
    assert np.all(_decode(parts[0]) == GRAY) and np.all(_decode(parts[1]) == GRAY)


def test_result_text_uses_overrides():
    options = LlmFormatOptions(
        formatters={
            CObjectDetectionIO: lambda obj, options: [LlmInputTextContent(text=f"custom {format_number(1, options)}")]
        }
    )
    parts = to_llm_content(with_overlay(_image_io(), _detection_io()), options)
    assert parts[-1] == LlmInputTextContent(text="custom #1")
    # Several results: the override gets each result's letter
    parts = to_llm_content(with_overlay(_image_io(), _detection_io(), _detection_io()), options)
    assert [p.text for p in parts[1:]] == ["custom #A1", "custom #B1"]
    # Paired in a list
    parts = to_llm_content([_image_io(), _detection_io()], dataclasses.replace(options, overlay=True))
    assert parts[-1] == LlmInputTextContent(text="custom #1")


def test_overlay_formatter_can_be_replaced_entirely():
    mine = [LlmInputTextContent(text="mine")]
    options = LlmFormatOptions(formatters={LlmImageWithResults: lambda obj, options: mine})
    assert to_llm_content(with_overlay(_image_io(), _detection_io()), options) == mine


def test_image_with_results_is_frozen():
    pair = with_overlay(_image_io(), _detection_io())
    assert isinstance(pair, LlmImageWithResults)
    with pytest.raises(AttributeError):
        pair.results = ()


# --- Per-result letters ---


def _ocr_io() -> CTextIO:
    ocr = CTextIO()
    ocr.add_text_field(0, "word", "Hi", 0.9, 300.0, 250.0, 60.0, 30.0, [255, 140, 0])
    return ocr


def test_single_result_has_no_letter():
    parts = to_llm_content(with_overlay(_image_io(), _detection_io()), PNG)
    assert "\n#1 person" in parts[1].text


def test_several_results_get_one_letter_each():
    parts = to_llm_content(with_overlay(_image_io(), _detection_io(), _ocr_io()), PNG)
    det_text, ocr_text = parts[1].text, parts[2].text
    assert "\n#A1 person" in det_text and "\n#A2 dog" in det_text
    assert '\n#B1 "Hi"' in ocr_text
    # Same text as each result formatted alone with its prefix
    assert det_text == to_llm_content(_detection_io(), LlmFormatOptions(number_prefix="A"))[0].text


def test_several_results_labels_are_wider():
    # "#A1" label background is wider than "#1"
    def label_width(*results):
        image = _decode(to_llm_content(with_overlay(_image_io(), *results), PNG)[0])
        row = image[50, :, :]  # through the label above box #1 (top at y=60)
        return int(np.count_nonzero(np.all(row == [255, 0, 0], axis=1)))

    assert label_width(_detection_io(), _ocr_io()) > label_width(_detection_io())


def test_list_pairing_uses_letters():
    options = LlmFormatOptions(overlay=True)
    parts = to_llm_content([_image_io(), _detection_io(), _ocr_io()], options)
    assert "\n#A1 person" in parts[1].text
    assert '\n#B1 "Hi"' in parts[2].text


def test_result_options_letters():
    options = LlmFormatOptions()
    assert result_options(options, 1) == [options]
    prefixes = [o.number_prefix for o in result_options(options, 28)]
    assert prefixes[:3] == ["A", "B", "C"] and prefixes[25:] == ["Z", "AA", "AB"]


def test_number_prefix_tells_apart_results_sent_together():
    options = LlmFormatOptions()
    parts = [
        *to_llm_content(["Camera 1:", _detection_io()], dataclasses.replace(options, number_prefix="A")),
        *to_llm_content(["Camera 2:", _ocr_io()], dataclasses.replace(options, number_prefix="B")),
    ]
    texts = [p.text for p in parts]
    assert texts[0] == "Camera 1:" and "\n#A1 person" in texts[1]
    assert texts[2] == "Camera 2:" and '\n#B1 "Hi"' in texts[3]


def test_number_prefix_validation():
    assert format_number(3, LlmFormatOptions(number_prefix="B")) == "#B3"
    for bad in ("#", "A1", "é", " "):
        with pytest.raises(ValueError):
            LlmFormatOptions(number_prefix=bad)
