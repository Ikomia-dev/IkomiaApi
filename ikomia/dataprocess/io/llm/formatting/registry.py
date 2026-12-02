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

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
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
        number_prefix (str): letters placed before object numbers (``#A1``). Set by overlays with several
            results, one letter per result, so that numbers drawn on the image are unique. Empty by default.
            Custom formatters that number objects should use ``format_number``.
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


LlmFormatter = Callable[[Any, LlmFormatOptions], list[LlmContent] | None]
"""
Formatter signature: ``fn(obj, options) -> list[LlmContent] | None``.
Returning ``None`` means "not handled here": the formatter of the next class in the MRO is tried.
"""


class LlmFormatterRegistry:
    """
    Formatters keyed by Python class, resolved along the MRO of the object to format.

    The most specific class wins. A formatter returning ``None`` hands over to the next class in the MRO.

    A registry can have a parent (see :meth:`child`): formatters missing from the registry are read from the parent
    when an object is formatted, so formatters registered on the parent later are used too. Registering on the
    registry never changes its parent. For one class, the registry's own formatter comes before the parent's, and a
    formatter returning ``None`` hands over to the parent's formatter for the same class.
    """

    def __init__(
        self,
        formatters: Mapping[type, LlmFormatter] | None = None,
        *,
        parent: "LlmFormatterRegistry | None" = None,
    ):
        """
        Args:
            formatters (Mapping[type, LlmFormatter] | None): initial formatters.
            parent (LlmFormatterRegistry | None): registry read for formatters this one doesn't have.
        """
        if parent is not None and not isinstance(parent, LlmFormatterRegistry):
            raise TypeError(f"Parent must be an LlmFormatterRegistry, got {parent!r}")
        self._formatters: dict[type, LlmFormatter] = {}
        self._parent = parent
        for cls, fn in (formatters or {}).items():
            self.register(cls, fn)

    @property
    def parent(self) -> "LlmFormatterRegistry | None":
        """LlmFormatterRegistry | None: registry read for formatters this one doesn't have."""
        return self._parent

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
            if not callable(func):
                raise TypeError(f"Formatter for {cls.__qualname__} must be callable, got {func!r}")
            self._formatters[cls] = func
            return func

        if fn is None:
            return decorator
        return decorator(fn)

    def unregister(self, cls: type) -> None:
        """
        Remove the formatter registered for exactly this class in this registry (parents are not changed). Does
        nothing if there is none.

        Args:
            cls (type): class to unregister.
        """
        self._formatters.pop(cls, None)

    def get(self, cls: type) -> LlmFormatter | None:
        """
        Get the formatter registered for exactly this class in this registry (no MRO or parent lookup).

        Args:
            cls (type): class to look up.

        Returns:
            LlmFormatter | None: the formatter, or ``None`` if there is none.
        """
        return self._formatters.get(cls)

    def resolve(self, cls: type) -> list[LlmFormatter]:
        """
        Get the formatters that apply to a class, following its MRO, most specific first.

        For one class, this registry's formatter comes before its parents' ones.

        Args:
            cls (type): class to look up.

        Returns:
            list[LlmFormatter]: the applicable formatters.
        """
        layers = list(self._layers())
        return [layer[c] for c in cls.__mro__ for layer in layers if c in layer]

    def has_specific_formatter(self, obj: Any) -> bool:
        """
        Tell whether a formatter is registered (here or in a parent) for a class in the MRO of ``obj`` other than
        ``object``.

        Args:
            obj (Any): object to check.

        Returns:
            bool: True if ``obj`` has a formatter more specific than the generic fallback.
        """
        layers = list(self._layers())
        return any(c in layer for c in type(obj).__mro__ if c is not object for layer in layers)

    def format(self, obj: Any, options: LlmFormatOptions) -> list[LlmContent]:
        """
        Format an object with the first applicable formatter that handles it.

        Args:
            obj (Any): object to format.
            options (LlmFormatOptions): formatting options.

        Returns:
            list[LlmContent]: the content parts.

        Raises:
            TypeError: if no registered formatter handles the object.
        """
        for fn in self.resolve(type(obj)):
            result = fn(obj, options)
            if result is not None:
                return result
        raise TypeError(f"No LLM formatter handles objects of type {type(obj).__qualname__}")

    def copy(self) -> "LlmFormatterRegistry":
        """
        Get an independent copy of this registry's own formatters, with the same parent: registering on one doesn't
        change the other.

        Returns:
            LlmFormatterRegistry: the copy.
        """
        return LlmFormatterRegistry(self._formatters, parent=self._parent)

    def child(self) -> "LlmFormatterRegistry":
        """
        Get an empty registry whose parent is this one.

        Formatters registered on the child override this registry's ones for the child only. Formatters registered
        on this registry later are used by the child too.

        Example::

            registry = default_registry.child()
            registry.register(CObjectDetectionIO, people_only)
            to_llm_content(det_io, registry=registry)

        Returns:
            LlmFormatterRegistry: the child registry.
        """
        return LlmFormatterRegistry(parent=self)

    def _layers(self) -> Iterator[dict[type, LlmFormatter]]:
        """Formatters of this registry, then of its parents, nearest first."""
        registry: LlmFormatterRegistry | None = self
        while registry is not None:
            yield registry._formatters  # pylint: disable=protected-access
            registry = registry._parent  # pylint: disable=protected-access
