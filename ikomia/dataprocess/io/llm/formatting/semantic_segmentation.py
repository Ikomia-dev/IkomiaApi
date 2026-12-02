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

"""Semantic segmentation formatter."""

import numpy as np

from ikomia.dataprocess import CSemanticSegmentationIO  # pylint: disable=E0611
from ikomia.dataprocess.io.llm.content import LlmInputTextContent
from ikomia.dataprocess.io.llm.formatting.registry import LlmContent, LlmFormatOptions, LlmFormatterRegistry


def format_semantic_segmentation_io(obj: CSemanticSegmentationIO, options: LlmFormatOptions) -> list[LlmContent]:
    """Semantic segmentation: image share of each class, largest first, small classes left out."""
    mask = obj.get_mask()
    if mask is None or mask.size == 0:
        return [LlmInputTextContent(text="Semantic segmentation: empty mask.")]

    names = obj.get_class_names()
    labels = mask.ravel()
    if np.issubdtype(labels.dtype, np.unsignedinteger):
        counts = np.bincount(labels)
        values = np.flatnonzero(counts)
        counts = counts[values]
    else:
        # Float masks are accepted by CSemanticSegmentationIO, bincount needs non-negative integers
        values, counts = np.unique(labels, return_counts=True)

    classes = sorted(
        (
            (count / labels.size, _class_name(names, int(value)))
            for value, count in zip(values, counts)
            if count / labels.size >= options.min_coverage
        ),
        key=lambda item: (-item[0], item[1]),
    )
    height, width = mask.shape[:2]
    if not classes:
        summary = f"no class covers {100 * options.min_coverage:g}% or more"
    else:
        summary = ", ".join(f"{name} {100 * share:.1f}%" for share, name in classes)
    return [LlmInputTextContent(text=f"Semantic segmentation ({width}×{height}): {summary}.")]


def register_semantic_segmentation(registry: LlmFormatterRegistry) -> None:
    """
    Register the semantic segmentation formatter (``CSemanticSegmentationIO``).

    Args:
        registry (LlmFormatterRegistry): registry to fill.
    """
    registry.register(CSemanticSegmentationIO, format_semantic_segmentation_io)


def _class_name(names: list[str], value: int) -> str:
    if 0 <= value < len(names) and names[value]:
        return names[value]
    return f"class_{value}"
