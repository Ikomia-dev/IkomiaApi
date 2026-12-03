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
Text helpers shared by the formatters: object numbering and selection, boxes, polygons, counts, JSON and array
summaries. Custom formatters should use them, so that their output matches the built-in one.
"""

import json
import math
from collections.abc import Sequence
from typing import Any

import numpy as np

from ikomia.dataprocess.io.llm.formatting.registry import LlmFormatOptions

# Arrays with at most this many elements are listed in full, larger ones are summarized
_MAX_LISTED_ARRAY_SIZE = 20


def select_objects(objects: Sequence, max_objects: int | None) -> list[tuple[int, Any]]:
    """
    Select the objects to describe, with their numbers.

    The number of an object is its 1-based index in ``objects`` and is never reassigned. When there are more than
    ``max_objects``, the highest-confidence objects are kept (ties: lower index first).

    Args:
        objects (Sequence): objects with a ``confidence`` attribute, in their original order.
        max_objects (int | None): maximum number of objects. ``None`` keeps all.

    Returns:
        list[tuple[int, Any]]: ``(number, object)`` pairs, in ascending number order.
    """
    numbered = list(enumerate(objects, start=1))
    if max_objects is None or len(numbered) <= max_objects:
        return numbered
    kept = sorted(numbered, key=lambda item: (-item[1].confidence, item[0]))[:max_objects]
    return sorted(kept, key=lambda item: item[0])


def format_number(number: int, options: LlmFormatOptions) -> str:
    """
    Format an object number: ``"#3"``, or ``"#B3"`` with ``options.number_prefix`` set to ``"B"``.

    Args:
        number (int): 1-based object number (see ``select_objects``).
        options (LlmFormatOptions): formatting options.

    Returns:
        str: the formatted number.
    """
    return f"#{options.number_prefix}{number}"


def format_count(n: int, noun: str) -> str:
    """Count with a plural noun when needed: ``"1 object"``, ``"3 objects"``."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def format_box(box: Sequence[float]) -> str:
    """
    Format a box rounded to whole pixels: ``"box=[10,21,100,201]"``.

    A 5-value box is an oriented box ``[cx, cy, width, height, angle]``: ``"obox=[50,60,20,10,30°]"``.

    Args:
        box (Sequence[float]): box values.

    Returns:
        str: the formatted box.
    """
    if len(box) == 5:
        *values, angle = box
        return f"obox=[{','.join(format_pixels(v) for v in values)},{_compact_number(angle, 1)}°]"
    return f"box=[{','.join(format_pixels(v) for v in box)}]"


def format_conf(confidence: float, decimals: int) -> str:
    """
    Format a confidence score: ``"0.92"``.

    Args:
        confidence (float): score.
        decimals (int): decimals kept.

    Returns:
        str: the formatted score.
    """
    return f"{confidence:.{decimals}f}"


def format_polygon(points: Sequence[tuple[float, float]]) -> str:
    """
    Format a closed polygon rounded to whole pixels: ``"polygon=[[10,5],[10,14],[29,14]]"``.

    Points that become identical after rounding, and the closing point, are dropped.

    Args:
        points (Sequence[tuple[float, float]]): polygon vertices ``(x, y)``.

    Returns:
        str: the formatted polygon.
    """
    rounded: list[tuple[str, str]] = []
    for x, y in points:
        point = (format_pixels(x), format_pixels(y))
        if not rounded or rounded[-1] != point:
            rounded.append(point)
    if len(rounded) > 1 and rounded[0] == rounded[-1]:
        rounded.pop()
    return f"polygon=[{','.join(f'[{x},{y}]' for x, y in rounded)}]"


def format_pixels(value: float) -> str:
    """Coordinate rounded half up to a whole pixel: ``12.5`` -> ``"13"`` (built-in ``round`` rounds half to even)."""
    return str(math.floor(value + 0.5))


def dumps_json(obj: Any, options: LlmFormatOptions) -> str:
    """
    Serialize to JSON with the indentation from the options, ``repr`` for non-serializable values.
    Compact JSON (``json_indent`` ``None`` or ``0``) has no spaces after separators.

    Args:
        obj (Any): value to serialize.
        options (LlmFormatOptions): formatting options.

    Returns:
        str: JSON text.
    """
    if options.json_indent:
        return json.dumps(obj, ensure_ascii=False, indent=options.json_indent, default=repr)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=repr)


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
        text += (f" min={_significant(finite.min())} max={_significant(finite.max())}"
                 f" mean={_significant(finite.mean())}")
    not_finite = values.size - finite.size
    if not_finite:
        text += f" non_finite={not_finite}"
    return text


def _rounded_list(array: np.ndarray):
    """Plain Python values, floats rounded to 6 significant digits (float32 values print as 0.1, not 0.100000001)."""
    if np.issubdtype(array.dtype, np.floating):
        return np.vectorize(lambda v: float(f"{v:.6g}"), otypes=[np.float64])(array).tolist()
    return array.tolist()


def _compact_number(value: float, decimals: int) -> str:
    """Rounded number without trailing zeros: 30.0 -> "30", 12.25 -> "12.2"."""
    return f"{round(value, decimals):g}"


def _significant(value) -> str:
    """Number with 4 significant digits: statistics of arrays."""
    return f"{float(value):.4g}"
