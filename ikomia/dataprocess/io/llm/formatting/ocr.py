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

"""OCR formatter."""

import json

from ikomia.dataprocess import CTextIO  # pylint: disable=E0611
from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry
from ikomia.dataprocess.io.llm.formatting.text import (
    format_box,
    format_conf,
    format_count,
    format_number,
    select_objects,
)


def format_text_io(obj: CTextIO, options: LlmFormatOptions) -> list[LlmContent]:
    """
    OCR: the full text first, then one numbered line per text field with its bounding box.

    Fields are numbered and truncated like detected objects (see ``select_objects``). The full text holds all
    fields. Field text is quoted as JSON strings, so quotes and line breaks stay unambiguous.
    """
    fields = obj.get_text_fields()
    if not fields:
        return [LlmInputTextContent(text="OCR: no text found.")]

    lines = [f"OCR: {format_count(len(fields), 'text field')}. Boxes are [x, y, width, height] in pixels."]
    lines.append("Full text:")
    lines.extend(field.text for field in fields)

    selected = select_objects(fields, options.max_objects)
    for number, field in selected:
        lines.append(
            f"{format_number(number, options)} {json.dumps(field.text, ensure_ascii=False)} "
            f"{format_conf(field.confidence, options.decimals)} {format_box(_bounding_box(field.polygon))}"
        )

    hidden = len(fields) - len(selected)
    if hidden:
        lines.append(f"… {format_count(hidden, 'more text field')} not listed (lowest confidence).")
    return [LlmInputTextContent(text="\n".join(lines))]


def register_ocr(registry: LlmFormatterRegistry) -> None:
    """
    Register the OCR formatter (``CTextIO``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CTextIO, format_text_io)


def _bounding_box(polygon) -> list[float]:
    if not polygon:
        return [0.0, 0.0, 0.0, 0.0]
    xs = [p.x for p in polygon]
    ys = [p.y for p in polygon]
    return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
