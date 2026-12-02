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

"""Entry point turning any object into LLM content parts."""

import logging
from collections.abc import Sequence
from typing import Any

from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.basic import dumps_json
from ikomia.dataprocess.io.llm.formatting.defaults import default_registry
from ikomia.dataprocess.io.llm.formatting.overlay import OVERLAY_RESULT_TYPES, is_overlay_image, with_overlay
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions

logger = logging.getLogger(__name__)


def to_llm_content(obj: Any, options: LlmFormatOptions | None = None) -> list[LlmContent]:
    """
    Turn an object into content parts an LLM accepts.

    The formatter is chosen by the object's class, following its MRO: an override from ``options.formatters``
    first, then the global formatter registered in ``default_registry`` (see :class:`LlmFormatterRegistry`).
    Lists and tuples: if none of their items is "rich" (only strings and plain values), the whole sequence
    becomes one JSON text part. Otherwise each item is formatted and the parts are concatenated.

    With ``options.overlay``, a list holding exactly one image (``CImageIO`` or PIL image) and result I/Os is sent
    as one numbered overlay (see :func:`with_overlay`) followed by the results' text. With several results, each
    one gets a letter (``#A1``, ``#B1``). With several images there is no safe pairing and the list is formatted
    normally.

    ``TextStreamIO`` is not read, since reading may block until the producer closes the stream: read the stream
    and pass the text instead.

    Args:
        obj (Any): object to format: workflow I/O, image, content part, string or any plain value.
        options (LlmFormatOptions | None): formatting options, formatter overrides included. Defaults to
            ``LlmFormatOptions()``.

    Returns:
        list[LlmContent]: text and image content parts.
    """
    if options is None:
        options = LlmFormatOptions()
    return _format(obj, options)


def _format(obj: Any, options: LlmFormatOptions) -> list[LlmContent]:
    if isinstance(obj, (list, tuple)):
        return _format_sequence(obj, options)
    return default_registry.format(obj, options)


def _format_sequence(items: Sequence, options: LlmFormatOptions) -> list[LlmContent]:
    if options.overlay:
        items = _pair_overlay(items)
    if not any(_is_rich(item, options) for item in items):
        return [LlmInputTextContent(text=dumps_json(items, options))]

    content: list[LlmContent] = []
    for item in items:
        content.extend(_format(item, options))
    return content


def _is_rich(item: Any, options: LlmFormatOptions) -> bool:
    """An item with its own formatter (strings excepted), so it can't be merged into one JSON block."""
    return not isinstance(item, str) and default_registry.has_specific_formatter(item, options)


def _pair_overlay(items: Sequence) -> list:
    """Replace the image and the result I/Os of a list by one LlmImageWithResults, at the first one's position."""
    images = [i for i, item in enumerate(items) if is_overlay_image(item)]
    results = [i for i, item in enumerate(items) if isinstance(item, OVERLAY_RESULT_TYPES)]
    if not results or not images:
        return list(items)
    if len(images) > 1:
        logger.debug("Overlay not applied: %d images in the list, can't tell which one the results belong to.",
                     len(images))
        return list(items)

    paired = with_overlay(items[images[0]], *(items[i] for i in results))
    first = min(images[0], results[0])
    used = set(images) | set(results)
    return [paired if i == first else item for i, item in enumerate(items) if i == first or i not in used]
