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

"""Image formatters."""

from base64 import b64encode
from io import BytesIO

import cv2
import numpy as np
from PIL import Image

from ikomia.core import IODataType  # pylint: disable=E0611
from ikomia.dataprocess import CImageIO  # pylint: disable=E0611
from ikomia.dataprocess.io.llm.content import LlmInputImageContent, LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.other import summarize_array
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry

# Modes kept as they are: anything else is converted to RGB, or RGBA if it has transparency
_KEPT_MODES = {"RGB", "RGBA", "L", "1"}
# Modes encoded losslessly under image_format="auto" (checked on the original mode)
_LOSSLESS_MODES = {"1", "P"}
# Modes resized with OpenCV (uint8 arrays), others with Pillow
_CV_MODES = {"L", "RGB", "RGBA"}


def image_to_content(
    image: Image.Image,
    options: LlmFormatOptions,
    *,
    lossless: bool = False,
    original_size: tuple[int, int] | None = None,
) -> list[LlmContent]:
    """
    Encode an image as a data URL content part, downscaled and compressed according to the options.

    Args:
        image (PIL.Image.Image): image to encode. It is not modified.
        options (LlmFormatOptions): formatting options (``image_format``, ``image_max_side``, ``jpeg_quality``,
            ``image_size_note``).
        lossless (bool): content whose pixel values must be kept (masks, label images): PNG is used under
            ``image_format="auto"`` and downscaling doesn't interpolate.
        original_size (tuple[int, int] | None): size of the source image when ``image`` was already downscaled by
            the caller (e.g. to draw on it), so that the size note gives the true original size.

    Returns:
        list[LlmContent]: the image part, followed by a text part giving the original and sent sizes if the image
        was downscaled and ``options.image_size_note`` is set.
    """
    original_mode = image.mode
    if original_size is None:
        original_size = image.size

    if image.mode not in _KEPT_MODES:
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")

    image = downscale_image(image, options.image_max_side, lossless=lossless)

    image_format = options.image_format
    if image_format == "auto":
        if lossless or image.mode == "RGBA" or original_mode in _LOSSLESS_MODES:
            image_format = "png"
        else:
            image_format = "jpeg"

    buffer = BytesIO()
    if image_format == "jpeg":
        _to_jpeg_mode(image).save(buffer, format="JPEG", quality=options.jpeg_quality, optimize=True)
    else:
        image.save(buffer, format="PNG")

    parts: list[LlmContent] = [
        LlmInputImageContent(
            image_url=f"data:image/{image_format};base64," + b64encode(buffer.getvalue()).decode("ascii")
        )
    ]
    if options.image_size_note and image.size != original_size:
        (w0, h0), (w1, h1) = original_size, image.size
        parts.append(LlmInputTextContent(text=f"Image {w0}×{h0}, sent at {w1}×{h1}."))
    return parts


def downscaled_size(size: tuple[int, int], max_side: int | None) -> tuple[int, int]:
    """
    Size of an image downscaled so that its longest side is at most ``max_side``, keeping the aspect ratio.

    Args:
        size (tuple[int, int]): ``(width, height)``.
        max_side (int | None): maximum side, ``None`` for no limit. Images are never upscaled.

    Returns:
        tuple[int, int]: the new ``(width, height)``, ``size`` itself if no downscaling is needed.
    """
    width, height = size
    if max_side is None or max(width, height) <= max_side:
        return size
    scale = max_side / max(width, height)
    return (max(1, round(width * scale)), max(1, round(height * scale)))


def downscale_array(array: np.ndarray, max_side: int | None, *, lossless: bool = False) -> np.ndarray:
    """
    Downscale an image array (``uint8``, 2-D or 3-D) with OpenCV so that its longest side is at most ``max_side``.

    ``INTER_AREA`` is used: the usual choice for shrinking, fast and without aliasing. Lossless content (masks,
    label images) uses ``INTER_NEAREST``, since interpolation would create values that don't exist in the source.

    Args:
        array (numpy.ndarray): image array. It is not modified.
        max_side (int | None): maximum side, ``None`` for no limit. Images are never upscaled.
        lossless (bool): keep pixel values (nearest neighbour).

    Returns:
        numpy.ndarray: the downscaled array, ``array`` itself if no downscaling is needed.
    """
    size = (array.shape[1], array.shape[0])
    new_size = downscaled_size(size, max_side)
    if new_size == size:
        return array
    # pylint cannot introspect the cv2 extension module
    # pylint: disable=no-member
    interpolation = cv2.INTER_NEAREST if lossless else cv2.INTER_AREA
    resized = cv2.resize(np.ascontiguousarray(array), new_size, interpolation=interpolation)
    # pylint: enable=no-member
    if array.ndim == 3 and resized.ndim == 2:
        resized = resized[:, :, np.newaxis]  # OpenCV drops a single channel axis
    return resized


def downscale_image(image: Image.Image, max_side: int | None, *, lossless: bool = False) -> Image.Image:
    """
    Downscale a PIL image with OpenCV (see :func:`downscale_array`), keeping its mode.

    Modes OpenCV can't process as ``uint8`` arrays (1-bit, palette, 16-bit, float…) are resized by Pillow, with
    nearest neighbour for 1-bit and palette images.

    Args:
        image (PIL.Image.Image): image. It is not modified.
        max_side (int | None): maximum side, ``None`` for no limit. Images are never upscaled.
        lossless (bool): keep pixel values (nearest neighbour).

    Returns:
        PIL.Image.Image: the downscaled image, ``image`` itself if no downscaling is needed.
    """
    new_size = downscaled_size(image.size, max_side)
    if new_size == image.size:
        return image
    if image.mode in _CV_MODES:
        return Image.fromarray(downscale_array(np.asarray(image), max_side, lossless=lossless))
    nearest = lossless or image.mode in _LOSSLESS_MODES
    return image.resize(new_size, Image.Resampling.NEAREST if nearest else Image.Resampling.LANCZOS)


def _to_jpeg_mode(image: Image.Image) -> Image.Image:
    """Convert to a mode JPEG supports: RGBA is flattened on white, 1-bit becomes grayscale."""
    if image.mode == "RGBA":
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.getchannel("A"))
        return background
    if image.mode == "1":
        return image.convert("L")
    return image


def is_image_array(array: np.ndarray) -> bool:
    """
    Tell whether an array can be encoded as an image: ``uint8``, non-empty, 2-D, or 3-D with 1, 3 or 4 channels.

    Args:
        array (numpy.ndarray): array to check.

    Returns:
        bool: True if the array is image-like.
    """
    return (
        array.dtype == np.uint8
        and array.size > 0
        and (array.ndim == 2 or (array.ndim == 3 and array.shape[2] in (1, 3, 4)))
    )


def to_uint8(array: np.ndarray) -> np.ndarray:
    """
    Convert an image array of any real type to ``uint8``, so that it can be encoded.

    - ``uint8``: unchanged.
    - ``bool``: ``False`` -> 0, ``True`` -> 255.
    - Integers already within 0–255 (e.g. label or binary images stored as ``int32``): values kept as they are.
    - Other integers and floats (depth maps, 16-bit or HDR images): min-max normalized to 0–255 over all channels
      together, so that colors keep their balance. Non-finite values are left out of the range: NaN becomes 0,
      ``+inf`` 255 and ``-inf`` 0. A constant image becomes black.

    Other types (complex, object…) are returned unchanged.

    Args:
        array (numpy.ndarray): image array. It is not modified.

    Returns:
        numpy.ndarray: the ``uint8`` array, ``array`` itself if it is already ``uint8`` or can't be converted.
    """
    if array.dtype == np.uint8:
        return array
    if array.dtype == np.bool_:
        return array.astype(np.uint8) * 255

    is_integer = np.issubdtype(array.dtype, np.integer)
    if not (is_integer or np.issubdtype(array.dtype, np.floating)) or array.size == 0:
        return array

    if is_integer:
        values = array
    else:
        finite = np.isfinite(array)
        values = array if finite.all() else array[finite]
        if values.size == 0:
            return np.where(np.isposinf(array), 255, 0).astype(np.uint8)

    low, high = values.min(), values.max()
    if is_integer and low >= 0 and high <= 255:
        return array.astype(np.uint8)

    low, high = float(low), float(high)
    if high > low:
        scaled = (array.astype(np.float32) - low) * np.float32(255.0 / (high - low))
    else:
        scaled = np.zeros(array.shape, dtype=np.float32)
    if not is_integer:
        scaled = np.nan_to_num(scaled, nan=0.0, posinf=255.0, neginf=0.0)
    return np.rint(np.clip(scaled, 0, 255)).astype(np.uint8)


def _array_to_content(array: np.ndarray, options: LlmFormatOptions, *, lossless: bool = False) -> list[LlmContent]:
    """Downscale the array first, so that no full-size PIL copy is made."""
    original_size = (array.shape[1], array.shape[0])
    small = downscale_array(array, options.image_max_side, lossless=lossless)
    return image_to_content(_array_to_image(small), options, lossless=lossless, original_size=original_size)


def _array_to_image(array: np.ndarray) -> Image.Image:
    if array.ndim == 3 and array.shape[2] == 1:
        array = array[:, :, 0]
    return Image.fromarray(np.ascontiguousarray(array))


def format_image_io(obj: CImageIO, options: LlmFormatOptions) -> list[LlmContent]:
    """
    Image I/O: the image itself, PNG for binary and label images under ``image_format="auto"``.

    Images that aren't ``uint8`` (depth maps, 16-bit or float images) are converted with :func:`to_uint8`. Images
    that still can't be encoded (e.g. 2 channels) are summarized as text.
    """
    if not obj.is_data_available():
        return [LlmInputTextContent(text="Empty image.")]
    image = to_uint8(obj.get_image())
    if not is_image_array(image):
        return [LlmInputTextContent(text=summarize_array(obj.get_image(), options))]
    lossless = obj.data_type in (IODataType.IMAGE_BINARY, IODataType.IMAGE_LABEL)
    return _array_to_content(image, options, lossless=lossless)


def format_pil_image(obj: Image.Image, options: LlmFormatOptions) -> list[LlmContent]:
    """PIL image: the image itself."""
    return image_to_content(obj, options)


def format_array(obj: np.ndarray, options: LlmFormatOptions) -> list[LlmContent]:
    """Image-like array (see :func:`is_image_array`): the image. Other arrays: a short text summary."""
    if not is_image_array(obj):
        return [LlmInputTextContent(text=summarize_array(obj, options))]
    return _array_to_content(obj, options)


def register_images(registry: LlmFormatterRegistry) -> None:
    """
    Register the image formatters (``CImageIO``, ``PIL.Image.Image``, image-like ``numpy.ndarray``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CImageIO, format_image_io)
    registry.register(Image.Image, format_pil_image)
    registry.register(np.ndarray, format_array)
