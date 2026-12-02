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

"""Data dictionary formatter."""

from ikomia.dataprocess.io import DataDictIO
from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry
from ikomia.dataprocess.io.llm.formatting.text import dumps_json


def format_data_dict_io(obj: DataDictIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Data dictionary: the user's dict as JSON, without the I/O's own wrapper."""
    return [LlmInputTextContent(text=dumps_json(obj.data, options))]


def register_data(registry: LlmFormatterRegistry) -> None:
    """
    Register the data dictionary formatter (``DataDictIO``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(DataDictIO, format_data_dict_io)
