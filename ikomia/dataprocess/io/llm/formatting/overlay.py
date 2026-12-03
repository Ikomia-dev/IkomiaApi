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
Numbered overlays: results drawn on their image and labelled ``#n``, with the same numbers as in the text.

A vision model can then answer "object #3 is a forklift", and code maps the answer back to the object. With several
results on one image, each result gets a letter, in the drawing and in its text: ``#A1``, ``#A2`` for the first
result, ``#B1`` for the second, and so on. The number keeps its meaning (index in ``get_objects()``).

The image is downscaled first (``image_max_side``), then shapes and labels are drawn at the sent size, so labels
stay readable on large images. The C++ drawing (``CImageIO.get_image_with_graphics``) is not used: it writes the
object id and the confidence next to the label (``"#1 #0: 0.920000"``) and draws at full resolution.
"""

import dataclasses
import functools
import math
import string
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ikomia.dataprocess import (  # pylint: disable=E0611
    CImageIO,
    CInstanceSegmentationIO,
    CKeypointsIO,
    CObjectDetectionIO,
    CTextIO,
)
from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.images import (
    downscale_array,
    downscale_image,
    image_to_content,
    is_image_array,
    to_uint8,
)
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry
from ikomia.dataprocess.io.llm.formatting.text import format_number, select_objects, summarize_array

OVERLAY_RESULT_TYPES = (CObjectDetectionIO, CInstanceSegmentationIO, CKeypointsIO, CTextIO)
"""Result I/O types that can be drawn on an image."""

_DEFAULT_COLOR = (255, 0, 0)
# PIL modes downscaled before their conversion to RGB (OpenCV works on them directly)
_DOWNSCALE_FIRST_MODES = {"L", "RGB", "RGBA"}
_FILL_ALPHA = 70


@dataclass(frozen=True)
class LlmImageWithResults:
    """
    An image and the results to draw on it. Create it with :func:`with_overlay`.

    Formatted as the overlaid image followed by the text of each result, in order. The raw image is not sent.

    Attributes:
        image (CImageIO | PIL.Image.Image | numpy.ndarray): source image.
        results (tuple): result I/Os (see ``OVERLAY_RESULT_TYPES``), drawn in order.
    """

    image: Any
    results: tuple


def with_overlay(image: Any, *results: Any) -> LlmImageWithResults:
    """
    Pair an image with results so that they are sent as one numbered overlay plus the results' text.

    Example::

        content = to_llm_content(with_overlay(img_io, det_io, ocr_io))

    Args:
        image (CImageIO | PIL.Image.Image | numpy.ndarray): source image (an array must be image-like).
        *results: result I/Os: ``CObjectDetectionIO``, ``CInstanceSegmentationIO``, ``CKeypointsIO``, ``CTextIO``.

    Returns:
        LlmImageWithResults: object to pass to ``to_llm_content``.

    Raises:
        TypeError: if the image or a result has an unsupported type.
    """
    if not is_overlay_image(image) and not (isinstance(image, np.ndarray) and is_image_array(image)):
        raise TypeError(f"Overlay image must be a CImageIO, a PIL image or an image-like array, got {type(image)!r}")
    for result in results:
        if not isinstance(result, OVERLAY_RESULT_TYPES):
            names = ", ".join(t.__name__ for t in OVERLAY_RESULT_TYPES)
            raise TypeError(f"Overlay results must be one of {names}, got {type(result)!r}")
    return LlmImageWithResults(image=image, results=tuple(results))


def render_overlay(image: Any, results: Sequence, options: LlmFormatOptions) -> Image.Image:
    """
    Draw numbered results on an image, downscaled to ``options.image_max_side`` first.

    Each result draws the objects chosen by ``select_objects`` (same numbers and truncation as the text). With
    several results, labels get the result's letter (``#A1``, ``#B1``, see :func:`result_options`). Coordinates are
    scaled from original image pixels to the drawn size.

    Args:
        image (CImageIO | PIL.Image.Image | numpy.ndarray): source image, not modified.
        results (Sequence): result I/Os, drawn in order.
        options (LlmFormatOptions): formatting options (``image_max_side``, ``max_objects``).

    Returns:
        PIL.Image.Image: the RGB overlay image, at most ``image_max_side`` on its longest side.
    """
    base, scale = _downscaled_rgb(image, options.image_max_side)
    style = _Style(base.size)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    labels = _draw_shapes(ImageDraw.Draw(layer), results, options, scale, style)

    # Labels last, on top of shapes and fills
    overlay = Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")
    labels_draw = ImageDraw.Draw(overlay)
    for label in labels:
        _draw_label(labels_draw, label, style, overlay.size)
    return overlay


def result_options(options: LlmFormatOptions, count: int) -> list[LlmFormatOptions]:
    """
    Options for each of ``count`` results drawn on one image.

    With a single result the options are unchanged. With several, each result gets a letter as
    ``number_prefix``: ``A``, ``B``, … ``Z``, ``AA``, ``AB``…, so that the numbers drawn on the image are unique.

    Args:
        options (LlmFormatOptions): formatting options.
        count (int): number of results.

    Returns:
        list[LlmFormatOptions]: one options object per result, in order.
    """
    if count < 2:
        return [options] * count
    return [dataclasses.replace(options, number_prefix=_letters(index)) for index in range(count)]


def format_image_with_results(
    obj: LlmImageWithResults, options: LlmFormatOptions, *, registry: LlmFormatterRegistry
) -> list[LlmContent]:
    """
    Image with results: the overlaid image, then the text of each result.

    The results' text comes from ``registry`` with the same options (letters added when there are several
    results, see :func:`result_options`), so that overrides in ``options.formatters`` for a result type apply here
    too. :func:`register_overlay` binds ``registry`` to the registry it fills.
    """
    content = _overlay_image(obj, options)
    for result, result_opts in zip(obj.results, result_options(options, len(obj.results))):
        content.extend(registry.format(result, result_opts))
    return content


def register_overlay(registry: LlmFormatterRegistry) -> None:
    """
    Register the overlay formatter (``LlmImageWithResults``), formatting the results with ``registry``.

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(LlmImageWithResults, functools.partial(format_image_with_results, registry=registry))


def _overlay_image(obj: LlmImageWithResults, options: LlmFormatOptions) -> list[LlmContent]:
    if isinstance(obj.image, CImageIO):
        if not obj.image.is_data_available():
            return [LlmInputTextContent(text="Empty image.")]
        if not is_image_array(to_uint8(obj.image.get_image())):
            # Can't be drawn on (e.g. 2 channels): summarized like a plain image I/O
            return [LlmInputTextContent(text=summarize_array(obj.image.get_image(), options))]
    original_size = _image_size(obj.image)
    return image_to_content(render_overlay(obj.image, obj.results, options), options, original_size=original_size)


@dataclass
class _Shape:
    color: tuple[int, int, int]
    anchor: tuple[float, float]
    outlines: list[list[tuple[float, float]]]
    fills: list[list[tuple[float, float]]]
    points: list[tuple[float, float]]


@dataclass
class _Label:
    text: str
    anchor: tuple[float, float]
    color: tuple[int, int, int]


class _Style:  # pylint: disable=too-few-public-methods
    """Line width, point radius and font, proportional to the drawn image size."""

    def __init__(self, size: tuple[int, int]):
        short_side = min(size)
        self.line_width = max(2, round(short_side / 300))
        self.point_radius = self.line_width + 1
        self.padding = max(2, round(short_side / 400))
        self.font = ImageFont.load_default(size=max(12, round(short_side / 45)))


def _letters(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA, like spreadsheet columns."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = string.ascii_uppercase[remainder] + letters
    return letters


def _shapes(result: Any, options: LlmFormatOptions) -> list[tuple[int, _Shape]]:
    if isinstance(result, CTextIO):
        return [
            (number, _polygon_shape(field.color, [(p.x, p.y) for p in field.polygon]))
            for number, field in select_objects(result.get_text_fields(), options.max_objects)
        ]

    shapes = []
    for number, obj in select_objects(result.get_objects(), options.max_objects):
        box = _box_polygon(obj.box)
        if isinstance(result, CInstanceSegmentationIO):
            outlines = [
                [(p.x, p.y) for p in (poly.outer if hasattr(poly, "outer") else poly.points)] for poly in obj.polygons
            ]
            outlines = [outline for outline in outlines if len(outline) >= 3] or [box]
            shape = _Shape(_color(obj.color), _anchor(box), outlines, outlines, [])
        elif isinstance(result, CKeypointsIO):
            shape = _Shape(_color(obj.color), _anchor(box), [box], [], [(p.x, p.y) for _, p in obj.points])
        else:
            shape = _Shape(_color(obj.color), _anchor(box), [box], [], [])
        shapes.append((number, shape))
    return shapes


def _polygon_shape(color: Sequence[int], polygon: list[tuple[float, float]]) -> _Shape:
    return _Shape(_color(color), _anchor(polygon), [polygon] if len(polygon) >= 2 else [], [], [])


def _box_polygon(box: Sequence[float]) -> list[tuple[float, float]]:
    """Corners of [x, y, w, h], or of an oriented box [cx, cy, w, h, angle] (degrees, clockwise like OpenCV)."""
    if len(box) == 5:
        cx, cy, w, h, angle = box
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        corners = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
        return [(cx + dx * cos - dy * sin, cy + dx * sin + dy * cos) for dx, dy in corners]
    x, y, w, h = box[:4]
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _anchor(polygon: list[tuple[float, float]]) -> tuple[float, float]:
    """Topmost vertex (leftmost on ties): where the label goes. The top-left corner for an axis-aligned box."""
    if not polygon:
        return (0.0, 0.0)
    return min(polygon, key=lambda p: (p[1], p[0]))


def _draw_shapes(
    draw: ImageDraw.ImageDraw, results: Sequence, options: LlmFormatOptions, scale: tuple[float, float], style: _Style
) -> list[_Label]:
    """Draw the shapes of all results, return their labels (drawn later, on top)."""
    labels = []
    for result, result_opts in zip(results, result_options(options, len(results))):
        for number, shape in _shapes(result, result_opts):
            _draw_shape(draw, shape, scale, style)
            labels.append(_Label(format_number(number, result_opts), _scaled([shape.anchor], scale)[0], shape.color))
    return labels


def _draw_shape(draw: ImageDraw.ImageDraw, shape: _Shape, scale: tuple[float, float], style: _Style) -> None:
    rgba = shape.color + (255,)
    for polygon in shape.fills:
        draw.polygon(_scaled(polygon, scale), fill=shape.color + (_FILL_ALPHA,))
    for polygon in shape.outlines:
        points = _scaled(polygon, scale)
        draw.line(points + points[:1], fill=rgba, width=style.line_width, joint="curve")
    r = style.point_radius
    for x, y in _scaled(shape.points, scale):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=rgba)


def _draw_label(draw: ImageDraw.ImageDraw, label: _Label, style: _Style, size: tuple[int, int]) -> None:
    """Label above its anchor (inside if there is no room), on a background of the shape color."""
    left, top, right, bottom = draw.textbbox((0, 0), label.text, font=style.font)
    width = right - left + 2 * style.padding
    height = bottom - top + 2 * style.padding
    x = min(max(label.anchor[0], 0), max(size[0] - width, 0))
    y = label.anchor[1] - height if label.anchor[1] - height >= 0 else label.anchor[1]
    y = min(max(y, 0), max(size[1] - height, 0))
    draw.rectangle((x, y, x + width, y + height), fill=label.color)
    luminance = 0.299 * label.color[0] + 0.587 * label.color[1] + 0.114 * label.color[2]
    draw.text(
        (x + style.padding - left, y + style.padding - top),
        label.text,
        font=style.font,
        fill=(0, 0, 0) if luminance > 140 else (255, 255, 255),
    )


def _downscaled_rgb(image: Any, max_side: int | None) -> tuple[Image.Image, tuple[float, float]]:
    """
    RGB image downscaled to max_side (never upscaled), and the x/y scale factors from original pixels.

    The image is downscaled first and converted to RGB afterwards, so that the conversion (gray to RGB, alpha
    removal) works on the small image, not at full resolution.
    """
    if isinstance(image, CImageIO):
        image = image.get_image()
    if isinstance(image, Image.Image):
        width, height = image.size
        if image.mode in _DOWNSCALE_FIRST_MODES:
            small = downscale_image(image, max_side).convert("RGB")
        else:
            # Palette, 1-bit, 16-bit…: converted first, so that downscaling interpolates colors
            small = downscale_image(image.convert("RGB"), max_side)
        return small, (small.width / width, small.height / height)

    array = to_uint8(image)  # depth maps, 16-bit or float images
    height, width = array.shape[:2]
    if array.ndim == 3 and array.shape[2] == 1:
        array = array[:, :, 0]
    elif array.ndim == 3 and array.shape[2] not in (3, 4):
        array = array[:, :, :3]
    small = _to_rgb(downscale_array(array, max_side))
    return Image.fromarray(small), (small.shape[1] / width, small.shape[0] / height)


def _scaled(points: Sequence[tuple[float, float]], scale: tuple[float, float]) -> list[tuple[float, float]]:
    return [(x * scale[0], y * scale[1]) for x, y in points]


def _color(color: Sequence[int]) -> tuple[int, int, int]:
    if color is None or len(color) < 3:
        return _DEFAULT_COLOR
    return (int(color[0]), int(color[1]), int(color[2]))


def is_overlay_image(obj: Any) -> bool:
    """Image paired automatically with results when ``options.overlay`` is set: a ``CImageIO`` or a PIL image."""
    return isinstance(obj, (CImageIO, Image.Image))


def _to_rgb(array: np.ndarray) -> np.ndarray:
    """uint8 gray, RGB or RGBA array as a contiguous RGB array (alpha dropped)."""
    if array.ndim == 2:
        return np.repeat(array[:, :, np.newaxis], 3, axis=2)
    return np.ascontiguousarray(array[:, :, :3])


def _image_size(image: Any) -> tuple[int, int]:
    if isinstance(image, CImageIO):
        image = image.get_image()
    if isinstance(image, np.ndarray):
        return (image.shape[1], image.shape[0])
    return image.size
