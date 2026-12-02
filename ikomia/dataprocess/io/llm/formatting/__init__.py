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

"""
Turn workflow outputs (task I/O, images, plain values) into LLM content parts.

Use :func:`to_llm_content` to format an object, and :func:`llm_formatter` to add or replace
the formatter of a class globally.
"""

from ikomia.dataprocess.io.llm.formatting.basic import register_basic
from ikomia.dataprocess.io.llm.formatting.core import to_llm_content
from ikomia.dataprocess.io.llm.formatting.defaults import default_registry, llm_formatter
from ikomia.dataprocess.io.llm.formatting.images import image_to_content, register_images, to_uint8
from ikomia.dataprocess.io.llm.formatting.data import register_data
from ikomia.dataprocess.io.llm.formatting.objects import register_objects
from ikomia.dataprocess.io.llm.formatting.ocr import register_ocr
from ikomia.dataprocess.io.llm.formatting.overlay import (
    LlmImageWithResults,
    register_overlay,
    render_overlay,
    with_overlay,
)
from ikomia.dataprocess.io.llm.formatting.registry import (
    LlmContent,
    LlmFormatOptions,
    LlmFormatter,
    LlmFormatterRegistry,
)
from ikomia.dataprocess.io.llm.formatting.semantic_segmentation import register_semantic_segmentation
from ikomia.dataprocess.io.llm.formatting.text import (
    dumps_json,
    format_box,
    format_conf,
    format_count,
    format_number,
    format_pixels,
    format_polygon,
    select_objects,
    summarize_array,
)

__all__ = [
    "LlmContent",
    "LlmFormatOptions",
    "LlmFormatter",
    "LlmFormatterRegistry",
    "LlmImageWithResults",
    "default_registry",
    "dumps_json",
    "format_box",
    "format_conf",
    "format_count",
    "format_number",
    "format_pixels",
    "format_polygon",
    "image_to_content",
    "llm_formatter",
    "register_basic",
    "register_images",
    "register_objects",
    "register_data",
    "register_ocr",
    "register_semantic_segmentation",
    "register_overlay",
    "render_overlay",
    "select_objects",
    "summarize_array",
    "to_llm_content",
    "to_uint8",
    "with_overlay",
]
