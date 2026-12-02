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

from collections.abc import Sequence
from typing import Any

from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.basic import dumps_json
from ikomia.dataprocess.io.llm.formatting.defaults import default_registry
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry


def to_llm_content(
    obj: Any,
    options: LlmFormatOptions | None = None,
    registry: LlmFormatterRegistry | None = None,
) -> list[LlmContent]:
    """
    Turn an object into content parts an LLM accepts.

    The formatter is chosen by the object's class, following its MRO (see :class:`LlmFormatterRegistry`).
    Lists and tuples: if none of their items is "rich" (only strings and plain values), the whole sequence
    becomes one JSON text part. Otherwise each item is formatted and the parts are concatenated.

    ``TextStreamIO`` is not read, since reading may block until the producer closes the stream: read the stream
    and pass the text instead.

    Args:
        obj (Any): object to format: workflow I/O, image, content part, string or any plain value.
        options (LlmFormatOptions | None): formatting options. Defaults to ``LlmFormatOptions()``.
        registry (LlmFormatterRegistry | None): formatters to use. Defaults to the global ``default_registry``.

    Returns:
        list[LlmContent]: text and image content parts.
    """
    if options is None:
        options = LlmFormatOptions()
    if registry is None:
        registry = default_registry
    return _format(obj, options, registry)


def _format(obj: Any, options: LlmFormatOptions, registry: LlmFormatterRegistry) -> list[LlmContent]:
    if isinstance(obj, (list, tuple)):
        return _format_sequence(obj, options, registry)
    return registry.format(obj, options)


def _format_sequence(
    items: Sequence, options: LlmFormatOptions, registry: LlmFormatterRegistry
) -> list[LlmContent]:
    if not any(_is_rich(item, registry) for item in items):
        return [LlmInputTextContent(text=dumps_json(items, options))]

    content: list[LlmContent] = []
    for item in items:
        content.extend(_format(item, options, registry))
    return content


def _is_rich(item: Any, registry: LlmFormatterRegistry) -> bool:
    """An item with its own formatter (strings excepted), so it can't be merged into one JSON block."""
    return not isinstance(item, str) and registry.has_specific_formatter(item)
