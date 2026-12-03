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
import io

import numpy as np
import pytest
from PIL import Image

from ikomia.core import IODataType
from ikomia.dataprocess import CImageIO
from ikomia.dataprocess.io.llm import (
    LlmFormatOptions,
    LlmInputImageContent,
    LlmInputTextContent,
    to_llm_content,
)
from ikomia.dataprocess.io.llm.formatting import image_to_content
from ikomia.dataprocess.io.llm.formatting.images import downscale_array, downscale_image, downscaled_size, to_uint8

PNG = LlmFormatOptions(image_format="png")


def _noise(height: int, width: int, channels: int = 3) -> np.ndarray:
    rng = np.random.default_rng(0)
    shape = (height, width) if channels == 0 else (height, width, channels)
    return rng.integers(0, 256, size=shape, dtype=np.uint8)


def _decode(part: LlmInputImageContent) -> tuple[str, Image.Image]:
    """(format, decoded image) from a data URL."""
    header, data = part.image_url.split(",", 1)
    image_format = header.removeprefix("data:image/").removesuffix(";base64")
    return image_format, Image.open(io.BytesIO(base64.b64decode(data)))


def _url_size(parts) -> int:
    return len(parts[0].image_url)


def test_large_image_downscaled_to_jpeg_with_size_note():
    parts = to_llm_content(_noise(3000, 4000))
    assert len(parts) == 2
    image_format, image = _decode(parts[0])
    assert image_format == "jpeg"
    assert image.format == "JPEG"
    assert image.size == (1568, 1176)
    assert parts[1] == LlmInputTextContent(text="Image 4000×3000, sent at 1568×1176.")


def test_portrait_image_downscaled_on_longest_side():
    parts = to_llm_content(_noise(2000, 500), LlmFormatOptions(image_max_side=1000))
    assert _decode(parts[0])[1].size == (250, 1000)
    assert parts[1].text == "Image 500×2000, sent at 250×1000."


def test_small_image_not_resized():
    parts = to_llm_content(_noise(600, 800))
    assert len(parts) == 1
    assert _decode(parts[0])[1].size == (800, 600)


def test_image_at_max_side_not_resized():
    parts = to_llm_content(_noise(10, 64), LlmFormatOptions(image_max_side=64))
    assert len(parts) == 1


def test_no_max_side_keeps_full_resolution():
    parts = to_llm_content(_noise(1200, 2000), LlmFormatOptions(image_max_side=None))
    assert len(parts) == 1
    assert _decode(parts[0])[1].size == (2000, 1200)


def test_size_note_can_be_disabled():
    parts = to_llm_content(_noise(100, 200), LlmFormatOptions(image_max_side=50, image_size_note=False))
    assert len(parts) == 1
    assert _decode(parts[0])[1].size == (50, 25)


def test_png_format():
    image_format, image = _decode(to_llm_content(_noise(20, 30), PNG)[0])
    assert image_format == "png"
    assert image.format == "PNG"
    assert np.array_equal(np.asarray(image), _noise(20, 30))  # lossless


def test_rgba_auto_is_png_and_keeps_alpha():
    image_format, image = _decode(to_llm_content(_noise(20, 30, 4))[0])
    assert image_format == "png"
    assert image.mode == "RGBA"


def test_rgba_as_jpeg_is_flattened_on_white():
    array = np.zeros((10, 10, 4), dtype=np.uint8)  # fully transparent black
    image_format, image = _decode(to_llm_content(array, LlmFormatOptions(image_format="jpeg"))[0])
    assert image_format == "jpeg"
    assert image.mode == "RGB"
    assert np.asarray(image).min() >= 250


def test_one_bit_and_palette_images():
    one_bit = Image.fromarray(_noise(10, 10, 0) > 127)
    assert one_bit.mode == "1"
    assert _decode(to_llm_content(one_bit)[0])[0] == "png"
    assert _decode(to_llm_content(one_bit, LlmFormatOptions(image_format="jpeg"))[0])[0] == "jpeg"

    palette = Image.fromarray(_noise(10, 10)).convert("P")
    assert _decode(to_llm_content(palette)[0])[0] == "png"

    transparent = Image.new("P", (10, 10))
    transparent.info["transparency"] = 0
    assert _decode(to_llm_content(transparent)[0])[1].mode == "RGBA"


def test_other_modes_are_converted():
    for image in (Image.new("I;16", (10, 10)), Image.new("LA", (10, 10)), Image.new("CMYK", (10, 10))):
        image_format, decoded = _decode(to_llm_content(image)[0])
        assert decoded.mode in ("RGB", "RGBA")


def test_jpeg_quality():
    low = to_llm_content(_noise(200, 200), LlmFormatOptions(jpeg_quality=10))
    high = to_llm_content(_noise(200, 200), LlmFormatOptions(jpeg_quality=95))
    assert _url_size(low) < _url_size(high)


def test_source_image_not_modified():
    image = Image.fromarray(_noise(300, 400))
    image_to_content(image, LlmFormatOptions(image_max_side=100))
    assert image.size == (400, 300)


@pytest.mark.parametrize("data_type", [IODataType.IMAGE_BINARY, IODataType.IMAGE_LABEL])
def test_binary_and_label_image_io_are_png(data_type):
    mask = (_noise(20, 30, 0) > 127).astype(np.uint8) * 255
    parts = to_llm_content(CImageIO(data_type, mask))
    image_format, image = _decode(parts[0])
    assert image_format == "png"
    assert np.array_equal(np.asarray(image), mask)


def test_downscaled_label_image_keeps_its_values():
    labels = np.zeros((100, 100), dtype=np.uint8)
    labels[:, 50:] = 7
    parts = to_llm_content(CImageIO(IODataType.IMAGE_LABEL, labels), LlmFormatOptions(image_max_side=30))
    image = np.asarray(_decode(parts[0])[1])
    assert image.shape == (30, 30)
    assert set(np.unique(image)) == {0, 7}


def test_color_image_io_is_jpeg():
    assert _decode(to_llm_content(CImageIO(IODataType.IMAGE, _noise(20, 30)))[0])[0] == "jpeg"


def test_empty_image_io():
    assert to_llm_content(CImageIO(IODataType.IMAGE)) == [LlmInputTextContent(text="Empty image.")]


@pytest.mark.parametrize("channels", [0, 1, 3, 4])
def test_image_like_arrays_are_images(channels):
    parts = to_llm_content(_noise(10, 12, channels))
    assert isinstance(parts[0], LlmInputImageContent)
    assert _decode(parts[0])[1].size == (12, 10)


def test_non_contiguous_array():
    array = _noise(20, 30)[::2, ::3]
    assert _decode(to_llm_content(array, PNG)[0])[1].size == (10, 10)
    assert np.array_equal(np.asarray(_decode(to_llm_content(array, PNG)[0])[1]), array)


@pytest.mark.parametrize(
    "array",
    [
        np.zeros((10, 10), dtype=np.float32),
        np.zeros((10, 10, 2), dtype=np.uint8),
        np.zeros((10,), dtype=np.uint8),
        np.zeros((0, 10), dtype=np.uint8),
    ],
)
def test_other_arrays_are_not_images(array):
    parts = to_llm_content(array)
    assert len(parts) == 1
    assert isinstance(parts[0], LlmInputTextContent)
    assert parts[0].text.startswith("Array ")


# --- Images that aren't uint8 ---


def test_to_uint8_keeps_uint8():
    array = _noise(4, 5)
    assert to_uint8(array) is array


def test_to_uint8_bool():
    assert np.array_equal(to_uint8(np.array([[True, False]])), np.array([[255, 0]], dtype=np.uint8))


def test_to_uint8_integers_in_range_keep_their_values():
    labels = np.array([[0, 3], [7, 255]], dtype=np.int32)
    result = to_uint8(labels)
    assert result.dtype == np.uint8
    assert np.array_equal(result, labels)


@pytest.mark.parametrize("dtype", [np.uint16, np.int32, np.int64, np.float16, np.float32, np.float64])
def test_to_uint8_min_max_normalization(dtype):
    array = np.array([[-1000, 0], [500, 1000]] if np.issubdtype(dtype, np.signedinteger) or
                     np.issubdtype(dtype, np.floating) else [[1000, 1500], [2000, 3000]], dtype=dtype)
    result = to_uint8(array)
    assert result.dtype == np.uint8
    assert result.min() == 0 and result.max() == 255
    assert np.all(np.diff(result.ravel().astype(int)) >= 0)  # order kept


def test_to_uint8_float_unit_range():
    result = to_uint8(np.array([[0.0, 0.5, 1.0]], dtype=np.float32))
    assert np.array_equal(result, np.array([[0, 128, 255]], dtype=np.uint8))


def test_to_uint8_channels_share_one_range():
    array = np.zeros((1, 1, 3), dtype=np.float32)
    array[0, 0] = (0.0, 2.0, 4.0)
    assert np.array_equal(to_uint8(array)[0, 0], [0, 128, 255])


def test_to_uint8_non_finite_values():
    array = np.array([[np.nan, np.inf, -np.inf, 0.0, 10.0]], dtype=np.float32)
    assert np.array_equal(to_uint8(array), np.array([[0, 255, 0, 0, 255]], dtype=np.uint8))
    only_non_finite = np.array([[np.nan, np.inf, -np.inf]])
    assert np.array_equal(to_uint8(only_non_finite), np.array([[0, 255, 0]], dtype=np.uint8))


def test_to_uint8_constant_image_is_black():
    assert not to_uint8(np.full((3, 3), 42.5, dtype=np.float32)).any()


def test_to_uint8_unsupported_types_unchanged():
    array = np.zeros((2, 2), dtype=np.complex64)
    assert to_uint8(array) is array


def test_to_uint8_source_not_modified():
    array = np.array([[0.0, 2.0]], dtype=np.float32)
    to_uint8(array)
    assert np.array_equal(array, [[0.0, 2.0]])


@pytest.mark.parametrize("dtype", [np.uint16, np.float32])
@pytest.mark.parametrize("channels", [0, 1, 3])
def test_non_uint8_image_io_is_normalized(dtype, channels):
    shape = (30, 40) if channels == 0 else (30, 40, channels)
    array = np.zeros(shape, dtype=dtype)
    array[:, 20:] = 1000
    parts = to_llm_content(CImageIO(IODataType.IMAGE, array), PNG)
    assert len(parts) == 1
    image = np.asarray(_decode(parts[0])[1])
    assert image.shape[:2] == (30, 40)
    assert image[:, :20].max() == 0 and image[:, 20:].min() == 255


def test_large_float_image_io_downscaled():
    array = np.random.default_rng(0).random((2000, 3000, 3), dtype=np.float32)
    parts = to_llm_content(CImageIO(IODataType.IMAGE, array))
    assert _decode(parts[0])[1].size == (1568, 1045)
    assert parts[1] == LlmInputTextContent(text="Image 3000×2000, sent at 1568×1045.")


def test_int32_label_image_io_keeps_its_values():
    labels = np.zeros((20, 20), dtype=np.int32)
    labels[:, 10:] = 7
    image = np.asarray(_decode(to_llm_content(CImageIO(IODataType.IMAGE_LABEL, labels))[0])[1])
    assert set(np.unique(image)) == {0, 7}


def test_two_channel_image_io_is_summarized():
    parts = to_llm_content(CImageIO(IODataType.IMAGE, np.zeros((10, 10, 2), dtype=np.float32)))
    assert len(parts) == 1
    assert parts[0].text.startswith("Array shape=(10, 10, 2)")


def test_jpeg_much_smaller_than_png():
    noise = _noise(3000, 4000)
    jpeg = to_llm_content(noise)
    png = to_llm_content(noise, LlmFormatOptions(image_format="png", image_max_side=None))
    assert _url_size(png) >= 5 * _url_size(jpeg)


@pytest.mark.parametrize(
    "kwargs",
    [{"image_format": "gif"}, {"image_max_side": 0}, {"jpeg_quality": 0}, {"jpeg_quality": 96}],
)
def test_invalid_options(kwargs):
    with pytest.raises(ValueError):
        LlmFormatOptions(**kwargs)


# --- OpenCV downscaling ---


@pytest.mark.parametrize(
    "size, max_side, expected",
    [
        ((4000, 3000), 1568, (1568, 1176)),
        ((3840, 2160), 1568, (1568, 882)),
        ((100, 5000), 1000, (20, 1000)),
        ((5000, 1), 1000, (1000, 1)),  # never below 1 pixel
        ((800, 600), 1568, (800, 600)),
        ((4000, 3000), None, (4000, 3000)),
    ],
)
def test_downscaled_size(size, max_side, expected):
    assert downscaled_size(size, max_side) == expected


@pytest.mark.parametrize("shape", [(400, 600), (400, 600, 1), (400, 600, 3), (400, 600, 4)])
def test_downscale_array_keeps_channels(shape):
    array = np.zeros(shape, dtype=np.uint8)
    small = downscale_array(array, 300)
    assert small.shape == (200, 300) + shape[2:]
    assert downscale_array(array, 600) is array  # no copy when nothing to do


def test_downscale_array_lossless_keeps_values():
    labels = np.zeros((1000, 1000), dtype=np.uint8)
    labels[::2, :] = 7  # thin stripes: INTER_AREA would average them to 3 or 4
    assert set(np.unique(downscale_array(labels, 500, lossless=True))) <= {0, 7}
    assert not set(np.unique(downscale_array(labels, 500))) <= {0, 7}


@pytest.mark.parametrize("mode", ["L", "RGB", "RGBA", "1", "P", "I;16"])
def test_downscale_image_keeps_mode(mode):
    image = Image.new(mode, (800, 400))
    small = downscale_image(image, 200)
    assert small.mode == mode and small.size == (200, 100)
