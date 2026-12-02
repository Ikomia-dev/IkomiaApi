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

"""Global formatter registry."""

from ikomia.dataprocess.io.llm.formatting.basic import register_basic
from ikomia.dataprocess.io.llm.formatting.data import register_data
from ikomia.dataprocess.io.llm.formatting.images import register_images
from ikomia.dataprocess.io.llm.formatting.objects import register_objects
from ikomia.dataprocess.io.llm.formatting.ocr import register_ocr
from ikomia.dataprocess.io.llm.formatting.overlay import register_overlay
from ikomia.dataprocess.io.llm.formatting.registry import LlmFormatterRegistry
from ikomia.dataprocess.io.llm.formatting.semantic_segmentation import register_semantic_segmentation

default_registry = LlmFormatterRegistry()
"""Global formatters used by ``to_llm_content`` (overrides go in ``LlmFormatOptions.formatters``)."""

register_basic(default_registry)
register_images(default_registry)
register_objects(default_registry)
register_ocr(default_registry)
register_semantic_segmentation(default_registry)
register_data(default_registry)
register_overlay(default_registry)


def llm_formatter(cls: type):
    """
    Decorator registering a formatter for a class in the global ``default_registry``.

    Example::

        @llm_formatter(MyIO)
        def format_my_io(io, options):
            return [LlmInputTextContent(text=f"{io.count} items")]

    Args:
        cls (type): class handled by the formatter.

    Returns:
        Callable: decorator returning the formatter unchanged.
    """
    return default_registry.register(cls)
