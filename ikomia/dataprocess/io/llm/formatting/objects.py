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
Formatters for object results: detection, instance segmentation and keypoints.

Each object is numbered ``#n``, its 1-based index in ``get_objects()``. Text, overlays and crops use the same
numbers, so an LLM answer like "object #3" maps back to the object. When an overlay draws several results, each
result gets a letter (``#A1``, ``#B1``, see ``LlmFormatOptions.number_prefix``). Coordinates are in original image
pixels.
"""

import math
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from ikomia.core import CGraphicsConversion  # pylint: disable=E0611
from ikomia.dataprocess import (  # pylint: disable=E0611
    CInstanceSegmentationIO,
    CKeypointsIO,
    CObjectDetectionIO,
)
from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry

_BOX_NOTE = "Boxes are [x, y, width, height] in pixels"
_ORIENTED_BOX_NOTE = "Boxes are [cx, cy, width, height, angle] in pixels and degrees"
_MIXED_BOX_NOTE = (
    "Boxes (box) are [x, y, width, height] in pixels, oriented boxes (obox) are [cx, cy, width, height, angle] "
    "in pixels and degrees"
)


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


def summarize_labels(objects: Sequence) -> str:
    """
    Count objects per label: ``"person ×2, dog ×1"``, by descending count, then label.

    Args:
        objects (Sequence): objects with a ``label`` attribute.

    Returns:
        str: the summary, empty if there are no objects.
    """
    counts = Counter(_label(obj) for obj in objects)
    return ", ".join(f"{label} ×{count}" for label, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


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
        return f"obox=[{','.join(_pixels(v) for v in values)},{_number(angle, 1)}°]"
    return f"box=[{','.join(_pixels(v) for v in box)}]"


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


def format_detection_io(obj: CObjectDetectionIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Object detection: header with counts, then one line per object."""
    return _format_objects("Object detection", obj.get_objects(), options)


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
        point = (_pixels(x), _pixels(y))
        if not rounded or rounded[-1] != point:
            rounded.append(point)
    if len(rounded) > 1 and rounded[0] == rounded[-1]:
        rounded.pop()
    return f"polygon=[{','.join(f'[{x},{y}]' for x, y in rounded)}]"


def format_instance_segmentation_io(obj: CInstanceSegmentationIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Instance segmentation: as detection, with the mask area (and optionally the outline) of each object."""

    def details(o) -> str:
        area = np.count_nonzero(o.mask)
        text = f" area={area}px"
        if options.include_masks:
            outline = _largest_outline(o.polygons)
            if outline:
                # Tolerance relative to the object size: same accuracy for small and large objects, and thin
                # objects don't collapse (unlike a tolerance based on the box diagonal)
                tolerance = options.polygon_tolerance * math.sqrt(area)
                simplified = CGraphicsConversion.simplify_polygon(outline, tolerance, options.max_polygon_points)
                text += " " + format_polygon([(p.x, p.y) for p in simplified])
        return text

    return _format_objects("Instance segmentation", obj.get_objects(), options, line_suffix=details)


def format_keypoints_io(obj: CKeypointsIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Keypoints: as detection, with the named points of each object."""
    names = obj.get_keypoint_names()

    def points(o) -> str:
        return "".join(f" {_keypoint_name(names, index)}=({_pixels(p.x)},{_pixels(p.y)})" for index, p in o.points)

    return _format_objects(
        "Keypoints",
        obj.get_objects(),
        options,
        header_suffix="; points are (x, y)",
        line_suffix=points,
    )


def register_objects(registry: LlmFormatterRegistry) -> None:
    """
    Register the object formatters (``CObjectDetectionIO``, ``CInstanceSegmentationIO``, ``CKeypointsIO``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CObjectDetectionIO, format_detection_io)
    registry.register(CInstanceSegmentationIO, format_instance_segmentation_io)
    registry.register(CKeypointsIO, format_keypoints_io)


def _format_objects(
    title: str,
    objects: Sequence,
    options: LlmFormatOptions,
    header_suffix: str = "",
    line_suffix: Callable[[Any], str] | None = None,
) -> list[LlmContent]:
    if not objects:
        return [LlmInputTextContent(text=f"{title}: no objects.")]

    selected = select_objects(objects, options.max_objects)
    lines = [f"{title}: {format_count(len(objects), 'object')} ({summarize_labels(objects)}). "
             f"{_box_note(objects)}{header_suffix}."]
    for number, o in selected:
        line = (f"{format_number(number, options)} {_label(o)} {format_conf(o.confidence, options.decimals)} "
                f"{format_box(o.box)}")
        if line_suffix is not None:
            line += line_suffix(o)
        lines.append(line)

    hidden = len(objects) - len(selected)
    if hidden:
        lines.append(f"… {format_count(hidden, 'more object')} not listed (lowest confidence).")
    return [LlmInputTextContent(text="\n".join(lines))]


def _box_note(objects: Sequence) -> str:
    oriented = {len(o.box) == 5 for o in objects}
    if oriented == {True}:
        return _ORIENTED_BOX_NOTE
    if oriented == {False}:
        return _BOX_NOTE
    return _MIXED_BOX_NOTE


def _largest_outline(polygons: Sequence) -> list:
    """Outer contour (list of CPointF) with the largest area, from CGraphicsPolygon / CGraphicsComplexPolygon."""
    outlines = [poly.outer if hasattr(poly, "outer") else poly.points for poly in polygons]
    return max(outlines, key=_polygon_area, default=[])


def _polygon_area(points: Sequence) -> float:
    """Shoelace formula, points with x and y attributes."""
    if len(points) < 3:
        return 0.0
    xs = np.array([p.x for p in points])
    ys = np.array([p.y for p in points])
    return 0.5 * abs(float(np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1))))


def _label(obj: Any) -> str:
    return obj.label or "unlabeled"


def _keypoint_name(names: Sequence[str], index: int) -> str:
    if 0 <= index < len(names) and names[index]:
        return names[index]
    return f"p{index}"


def format_count(n: int, noun: str) -> str:
    """Count with a plural noun when needed: ``"1 object"``, ``"3 objects"``."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _pixels(value: float) -> str:
    # Round half up (built-in round() rounds half to even)
    return str(math.floor(value + 0.5))


def _number(value: float, decimals: int) -> str:
    """Rounded number without trailing zeros: 30.0 -> "30", 12.25 -> "12.2"."""
    return f"{round(value, decimals):g}"
