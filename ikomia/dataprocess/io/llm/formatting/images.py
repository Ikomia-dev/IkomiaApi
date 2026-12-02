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


def image_to_content(image: Image.Image, options: LlmFormatOptions, *, lossless: bool = False) -> list[LlmContent]:
    """
    Encode an image as a data URL content part, downscaled and compressed according to the options.

    Args:
        image (PIL.Image.Image): image to encode. It is not modified.
        options (LlmFormatOptions): formatting options (``image_format``, ``image_max_side``, ``jpeg_quality``,
            ``image_size_note``).
        lossless (bool): content whose pixel values must be kept (masks, label images): PNG is used under
            ``image_format="auto"`` and downscaling doesn't interpolate.

    Returns:
        list[LlmContent]: the image part, followed by a text part giving the original and sent sizes if the image
        was downscaled and ``options.image_size_note`` is set.
    """
    original_mode = image.mode
    original_size = image.size

    if image.mode not in _KEPT_MODES:
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")

    max_side = options.image_max_side
    if max_side is not None and max(image.size) > max_side:
        image = image.copy()
        # Interpolation would create values that don't exist in masks and label images
        image.thumbnail((max_side, max_side), Image.Resampling.NEAREST if lossless else Image.Resampling.LANCZOS)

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


def _array_to_image(array: np.ndarray) -> Image.Image:
    if array.ndim == 3 and array.shape[2] == 1:
        array = array[:, :, 0]
    return Image.fromarray(np.ascontiguousarray(array))


def format_image_io(obj: CImageIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Image I/O: the image itself, PNG for binary and label images under ``image_format="auto"``."""
    if not obj.is_data_available():
        return [LlmInputTextContent(text="Empty image.")]
    lossless = obj.data_type in (IODataType.IMAGE_BINARY, IODataType.IMAGE_LABEL)
    return image_to_content(_array_to_image(obj.get_image()), options, lossless=lossless)


def format_pil_image(obj: Image.Image, options: LlmFormatOptions) -> list[LlmContent]:
    """PIL image: the image itself."""
    return image_to_content(obj, options)


def format_array(obj: np.ndarray, options: LlmFormatOptions) -> list[LlmContent]:
    """Image-like array (see :func:`is_image_array`): the image. Other arrays: a short text summary."""
    if not is_image_array(obj):
        return [LlmInputTextContent(text=summarize_array(obj, options))]
    return image_to_content(_array_to_image(obj), options)


def register_images(registry: LlmFormatterRegistry) -> None:
    """
    Register the image formatters (``CImageIO``, ``PIL.Image.Image``, image-like ``numpy.ndarray``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CImageIO, format_image_io)
    registry.register(Image.Image, format_pil_image)
    registry.register(np.ndarray, format_array)
