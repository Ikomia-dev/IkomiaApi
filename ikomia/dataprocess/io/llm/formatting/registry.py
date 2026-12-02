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

"""Formatter registry and options used to turn objects into LLM content parts."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from ikomia.dataprocess.io.llm.content import LlmInputImageContent, LlmInputTextContent

LlmContent = LlmInputTextContent | LlmInputImageContent
"""Content part accepted as LLM input."""


@dataclass(frozen=True, kw_only=True)
class LlmFormatOptions:  # pylint: disable=too-many-instance-attributes
    """
    Options passed to every formatter.

    Instances are immutable: use ``dataclasses.replace(options, ...)`` to derive a variant.

    Attributes:
        json_indent (int | None): indentation of JSON text. ``None`` or ``0`` (default) produces compact JSON,
            which takes fewer tokens.
        image_format (Literal["auto", "jpeg", "png"]): image encoding. ``"auto"`` uses PNG for lossless content
            (binary and label images, images with transparency, 1-bit and palette images) and JPEG otherwise.
        image_max_side (int | None): images whose longest side is larger are downscaled to this size, keeping
            the aspect ratio. ``None`` keeps the full resolution. Images are never upscaled.
        jpeg_quality (int): JPEG quality, from 1 to 95.
        image_size_note (bool): add a text part giving the original and sent sizes when an image is downscaled.
            Coordinates in other outputs stay in original image pixels.
        max_objects (int | None): objects listed per result I/O (detection, segmentation, keypoints, OCR). When
            there are more, the highest-confidence ones are listed, keeping their original numbers. ``None`` lists
            all.
        decimals (int): decimals of confidence scores.
        min_coverage (float): semantic segmentation classes covering a smaller share of the image (0–1) are left
            out. Default 0.001 (0.1%).
        include_masks (bool): add the outline of each instance segmentation object, as a polygon in pixels
            (largest contour only, holes left out), simplified with the Douglas-Peucker algorithm
            (``CGraphicsConversion.simplify_polygon``).
        polygon_tolerance (float): maximum distance between the true outline and the polygon, as a fraction of
            the object size (square root of its mask area). 0.01 keeps the outline within 1% of the object size.
        max_polygon_points (int): maximum points per polygon, at least 3. When the tolerance needs more points,
            it is raised until the polygon fits (the most significant vertices are kept).
        overlay (bool): in a list holding exactly one image and result I/Os (detection, segmentation, keypoints,
            OCR), draw the results' numbers on the image (see ``with_overlay``). Off by default.
        number_prefix (str): ASCII letters placed before object numbers: ``#A1`` instead of ``#1``. Use it to tell
            apart results sent together, e.g. the detections of two cameras in one message, so that the model's
            answer ("#B3") maps back to one result. Overlays with several results on one image set one letter per
            result. Empty by default. Custom formatters that number objects should use ``format_number``.
        formatters (Mapping[type, LlmFormatter]): formatters used instead of the global ones (``default_registry``)
            for these classes, e.g. ``{CObjectDetectionIO: people_only}``. For each class in the MRO of an object,
            the override comes before the global formatter, and an override returning ``None`` hands over to the
            global formatter of the same class. Since options are passed to every formatter, overrides also apply
            to the objects a formatter formats in turn (e.g. the results' text after an overlay). Stored as a
            read-only mapping. Empty by default.
    """

    json_indent: int | None = None
    image_format: Literal["auto", "jpeg", "png"] = "auto"
    image_max_side: int | None = 1568
    jpeg_quality: int = 85
    image_size_note: bool = True
    max_objects: int | None = 100
    decimals: int = 2
    min_coverage: float = 0.001
    include_masks: bool = False
    polygon_tolerance: float = 0.01
    max_polygon_points: int = 64
    overlay: bool = False
    number_prefix: str = ""
    formatters: Mapping[type, "LlmFormatter"] = field(default_factory=lambda: MappingProxyType({}), hash=False)

    def __post_init__(self):
        if self.image_format not in ("auto", "jpeg", "png"):
            raise ValueError(f"image_format must be 'auto', 'jpeg' or 'png', got {self.image_format!r}")
        if self.image_max_side is not None and self.image_max_side < 1:
            raise ValueError(f"image_max_side must be at least 1 or None, got {self.image_max_side}")
        if not 1 <= self.jpeg_quality <= 95:
            raise ValueError(f"jpeg_quality must be between 1 and 95, got {self.jpeg_quality}")
        if self.max_objects is not None and self.max_objects < 0:
            raise ValueError(f"max_objects must be at least 0 or None, got {self.max_objects}")
        if self.decimals < 0:
            raise ValueError(f"decimals must be at least 0, got {self.decimals}")
        if not 0 <= self.min_coverage <= 1:
            raise ValueError(f"min_coverage must be between 0 and 1, got {self.min_coverage}")
        if self.polygon_tolerance < 0:
            raise ValueError(f"polygon_tolerance must be at least 0, got {self.polygon_tolerance}")
        if self.max_polygon_points < 3:
            raise ValueError(f"max_polygon_points must be at least 3, got {self.max_polygon_points}")
        if self.number_prefix and not (self.number_prefix.isascii() and self.number_prefix.isalpha()):
            raise ValueError(f"number_prefix must be ASCII letters or empty, got {self.number_prefix!r}")
        for cls, fn in self.formatters.items():
            _check_formatter(cls, fn)
        if not isinstance(self.formatters, MappingProxyType):
            # Frozen dataclass: the field is set once here, as a read-only copy
            object.__setattr__(self, "formatters", MappingProxyType(dict(self.formatters)))


LlmFormatter = Callable[[Any, LlmFormatOptions], list[LlmContent] | None]
"""
Formatter signature: ``fn(obj, options) -> list[LlmContent] | None``.
Returning ``None`` means "not handled here": the next formatter is tried (see :class:`LlmFormatterRegistry`).
A formatter for objects holding other objects formats them with ``to_llm_content(child, options)``, passing its
options on, so that overrides in ``options.formatters`` apply to them too.
"""


class LlmFormatterRegistry:
    """
    Formatters keyed by Python class, resolved along the MRO of the object to format.

    The most specific class wins. For one class, an override from ``options.formatters`` comes before the
    registry's formatter. A formatter returning ``None`` hands over to the next one.

    The global instance is ``default_registry`` (see ``llm_formatter``). To change formatting for some calls
    only, pass overrides in ``LlmFormatOptions.formatters`` rather than using another registry.
    """

    def __init__(self, formatters: Mapping[type, LlmFormatter] | None = None):
        """
        Args:
            formatters (Mapping[type, LlmFormatter] | None): initial formatters.
        """
        self._formatters: dict[type, LlmFormatter] = {}
        for cls, fn in (formatters or {}).items():
            self.register(cls, fn)

    def register(self, cls: type, fn: LlmFormatter | None = None):
        """
        Register a formatter for a class, replacing any existing one.

        Usable directly (``registry.register(Cls, fn)``) or as a decorator (``@registry.register(Cls)``).
        In both cases the formatter function is returned.

        Args:
            cls (type): class handled by the formatter (subclasses included, unless they have their own).
            fn (LlmFormatter | None): formatter. If omitted, a decorator is returned.

        Raises:
            TypeError: if ``cls`` is not a class or ``fn`` is not callable.
        """
        if not isinstance(cls, type):
            raise TypeError(f"Formatter key must be a class, got {cls!r}")

        def decorator(func: LlmFormatter) -> LlmFormatter:
            _check_formatter(cls, func)
            self._formatters[cls] = func
            return func

        if fn is None:
            return decorator
        return decorator(fn)

    def unregister(self, cls: type) -> None:
        """
        Remove the formatter registered for exactly this class. Does nothing if there is none.

        Args:
            cls (type): class to unregister.
        """
        self._formatters.pop(cls, None)

    def get(self, cls: type) -> LlmFormatter | None:
        """
        Get the formatter registered for exactly this class (no MRO lookup, overrides not included).

        Args:
            cls (type): class to look up.

        Returns:
            LlmFormatter | None: the formatter, or ``None`` if there is none.
        """
        return self._formatters.get(cls)

    def resolve(self, cls: type, overrides: Mapping[type, LlmFormatter] | None = None) -> list[LlmFormatter]:
        """
        Get the formatters that apply to a class, following its MRO, most specific first.

        For one class, the override comes before the registry's formatter.

        Args:
            cls (type): class to look up.
            overrides (Mapping[type, LlmFormatter] | None): formatters used before the registry's ones
                (``options.formatters``).

        Returns:
            list[LlmFormatter]: the applicable formatters.
        """
        layers = (overrides, self._formatters) if overrides else (self._formatters,)
        return [layer[c] for c in cls.__mro__ for layer in layers if c in layer]

    def has_specific_formatter(self, obj: Any, options: LlmFormatOptions | None = None) -> bool:
        """
        Tell whether a formatter (override included) is registered for a class in the MRO of ``obj`` other than
        ``object``.

        Args:
            obj (Any): object to check.
            options (LlmFormatOptions | None): options whose ``formatters`` overrides are taken into account.

        Returns:
            bool: True if ``obj`` has a formatter more specific than the generic fallback.
        """
        overrides = options.formatters if options is not None else {}
        return any(c in self._formatters or c in overrides for c in type(obj).__mro__ if c is not object)

    def format(self, obj: Any, options: LlmFormatOptions) -> list[LlmContent]:
        """
        Format an object with the first applicable formatter that handles it, overrides from
        ``options.formatters`` included.

        Args:
            obj (Any): object to format.
            options (LlmFormatOptions): formatting options.

        Returns:
            list[LlmContent]: the content parts.

        Raises:
            TypeError: if no formatter handles the object.
        """
        for fn in self.resolve(type(obj), options.formatters):
            result = fn(obj, options)
            if result is not None:
                return result
        raise TypeError(f"No LLM formatter handles objects of type {type(obj).__qualname__}")


def _check_formatter(cls: Any, fn: Any) -> None:
    if not isinstance(cls, type):
        raise TypeError(f"Formatter key must be a class, got {cls!r}")
    if not callable(fn):
        raise TypeError(f"Formatter for {cls.__qualname__} must be callable, got {fn!r}")
