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

from PIL import Image

from ikomia.dataprocess import CImageIO  # pylint: disable=E0611
from ikomia.dataprocess.io.llm.content import LlmInputImageContent
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry


def image_to_content(image: Image.Image, _options: LlmFormatOptions) -> LlmInputImageContent:
    """
    Encode an image as a PNG data URL content part.

    Args:
        image (PIL.Image.Image): image to encode.
        _options (LlmFormatOptions): formatting options (not used yet).

    Returns:
        LlmInputImageContent: the image content part.
    """
    if image.mode not in {"RGB", "RGBA"}:
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return LlmInputImageContent(image_url="data:image/png;base64," + b64encode(buffer.getvalue()).decode("ascii"))


def format_image_io(obj: CImageIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Image I/O: the image itself."""
    return [image_to_content(Image.fromarray(obj.get_image()), options)]


def format_pil_image(obj: Image.Image, options: LlmFormatOptions) -> list[LlmContent]:
    """PIL image: the image itself."""
    return [image_to_content(obj, options)]


def register_images(registry: LlmFormatterRegistry) -> None:
    """
    Register the image formatters (``CImageIO``, ``PIL.Image.Image``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CImageIO, format_image_io)
    registry.register(Image.Image, format_pil_image)
