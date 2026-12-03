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
The package `dataprocess.llm` runs LLM workflows: the tools a model can call (:py:class:`LlmToolkit`), the agent
loop (:py:class:`LlmAgentLoop`) and their exceptions. LLM data and formatting live in
:py:mod:`ikomia.dataprocess.io.llm`.
"""

from ikomia.dataprocess.llm.agentloop import LlmAgentLoop
from ikomia.dataprocess.llm.exceptions import (
    LlmAgentLoopError,
    LlmAgentLoopLimitError,
    LlmEmptyResponseError,
    LlmError,
    LlmUnknownToolError,
)
from ikomia.dataprocess.llm.toolkit import LlmToolkit

__all__ = [
    "LlmToolkit",
    "LlmAgentLoop",
    "LlmError",
    "LlmUnknownToolError",
    "LlmAgentLoopError",
    "LlmAgentLoopLimitError",
    "LlmEmptyResponseError",
]
