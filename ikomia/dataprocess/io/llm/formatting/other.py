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

"""Formatters for OCR, semantic segmentation, data dictionaries and non-image arrays."""

import json

import numpy as np

from ikomia.dataprocess import CSemanticSegmentationIO, CTextIO  # pylint: disable=E0611
from ikomia.dataprocess.io import DataDictIO
from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.basic import dumps_json
from ikomia.dataprocess.io.llm.formatting.objects import (
    format_box,
    format_conf,
    format_count,
    format_number,
    select_objects,
)
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry

# Arrays with at most this many elements are listed in full, larger ones are summarized
_MAX_LISTED_ARRAY_SIZE = 20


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


def format_semantic_segmentation_io(obj: CSemanticSegmentationIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Semantic segmentation: image share of each class, largest first, small classes left out."""
    mask = obj.get_mask()
    if mask is None or mask.size == 0:
        return [LlmInputTextContent(text="Semantic segmentation: empty mask.")]

    names = obj.get_class_names()
    labels = mask.ravel()
    if np.issubdtype(labels.dtype, np.unsignedinteger):
        counts = np.bincount(labels)
        values = np.flatnonzero(counts)
        counts = counts[values]
    else:
        # Float masks are accepted by CSemanticSegmentationIO, bincount needs non-negative integers
        values, counts = np.unique(labels, return_counts=True)

    classes = sorted(
        (
            (count / labels.size, _class_name(names, int(value)))
            for value, count in zip(values, counts)
            if count / labels.size >= options.min_coverage
        ),
        key=lambda item: (-item[0], item[1]),
    )
    height, width = mask.shape[:2]
    if not classes:
        summary = f"no class covers {100 * options.min_coverage:g}% or more"
    else:
        summary = ", ".join(f"{name} {100 * share:.1f}%" for share, name in classes)
    return [LlmInputTextContent(text=f"Semantic segmentation ({width}×{height}): {summary}.")]


def format_data_dict_io(obj: DataDictIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Data dictionary: the user's dict as JSON, without the I/O's own wrapper."""
    return [LlmInputTextContent(text=dumps_json(obj.data, options))]


def summarize_array(array: np.ndarray, options: LlmFormatOptions) -> str:
    """
    Describe a non-image array: listed in full when small, otherwise shape, type and statistics.

    ``"Array [0.1,0.2,0.3]"`` or ``"Array shape=(3, 128) dtype=float32 min=-1.2 max=3.4 mean=0.01"``.

    Args:
        array (numpy.ndarray): array to describe.
        options (LlmFormatOptions): formatting options (JSON layout of small arrays).

    Returns:
        str: the description.
    """
    if array.ndim == 0 or 0 < array.size <= _MAX_LISTED_ARRAY_SIZE:
        return f"Array {dumps_json(_rounded_list(array), options)}"

    text = f"Array shape={tuple(array.shape)} dtype={array.dtype}"
    if array.size == 0 or not (np.issubdtype(array.dtype, np.number) or array.dtype == np.bool_):
        return text

    values = array.astype(np.float64) if array.dtype == np.bool_ else array
    if np.issubdtype(values.dtype, np.complexfloating):
        return text
    finite = values[np.isfinite(values)] if np.issubdtype(values.dtype, np.floating) else values
    if finite.size:
        text += f" min={_number(finite.min())} max={_number(finite.max())} mean={_number(finite.mean())}"
    not_finite = values.size - finite.size
    if not_finite:
        text += f" non_finite={not_finite}"
    return text


def register_other(registry: LlmFormatterRegistry) -> None:
    """
    Register the OCR, semantic segmentation and data dictionary formatters.

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CTextIO, format_text_io)
    registry.register(CSemanticSegmentationIO, format_semantic_segmentation_io)
    registry.register(DataDictIO, format_data_dict_io)


def _bounding_box(polygon) -> list[float]:
    if not polygon:
        return [0.0, 0.0, 0.0, 0.0]
    xs = [p.x for p in polygon]
    ys = [p.y for p in polygon]
    return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]


def _class_name(names: list[str], value: int) -> str:
    if 0 <= value < len(names) and names[value]:
        return names[value]
    return f"class_{value}"


def _rounded_list(array: np.ndarray):
    """Plain Python values, floats rounded to 6 significant digits (float32 values print as 0.1, not 0.100000001)."""
    if np.issubdtype(array.dtype, np.floating):
        return np.vectorize(lambda v: float(f"{v:.6g}"), otypes=[np.float64])(array).tolist()
    return array.tolist()


def _number(value) -> str:
    return f"{float(value):.4g}"
