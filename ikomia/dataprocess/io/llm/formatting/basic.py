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

"""Pass-through and generic fallback formatters."""

import json
from typing import Any

from ikomia.core import CWorkflowTaskIO  # pylint: disable=E0611
from ikomia.dataprocess.io.llm.content import LlmInputImageContent, LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry


def format_str(obj: str, _options: LlmFormatOptions) -> list[LlmContent]:
    """Text as is."""
    return [LlmInputTextContent(text=obj)]


def format_content_part(obj: LlmContent, _options: LlmFormatOptions) -> list[LlmContent]:
    """Content parts are passed through."""
    return [obj]


def format_task_io(obj: CWorkflowTaskIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Generic task I/O: its own JSON serialization."""
    json_format = "indented" if options.json_indent else "compact"
    return [LlmInputTextContent(text=obj.to_json(["json_format", json_format]))]


def format_object(obj: Any, options: LlmFormatOptions) -> list[LlmContent]:
    """Anything else: JSON, with ``repr`` for values JSON can't encode."""
    return [LlmInputTextContent(text=dumps_json(obj, options))]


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


def register_basic(registry: LlmFormatterRegistry) -> None:
    """
    Register the pass-through formatters and the generic fallbacks (``CWorkflowTaskIO``, ``object``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(str, format_str)
    registry.register(LlmInputTextContent, format_content_part)
    registry.register(LlmInputImageContent, format_content_part)
    registry.register(CWorkflowTaskIO, format_task_io)
    registry.register(object, format_object)
