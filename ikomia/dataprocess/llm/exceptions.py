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
The module `dataprocess.llm.exceptions` defines the exceptions raised by the LLM execution code
(see :py:mod:`ikomia.dataprocess.llm`).
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ikomia.dataprocess.io.llm import LlmContextIO


class LlmError(Exception):
    """
    Base class for all exceptions raised by LLM utilities.
    """


class LlmUnknownToolError(LlmError, LookupError):
    """
    Raised (and reported to the LLM) when a function call targets a tool that is not registered in the toolkit.

    :ivar name: name of the requested tool
    :ivar available: names of the registered tools
    """

    def __init__(self, name: str, available: list[str]):
        self.name = name
        self.available = available
        available_str = ", ".join(available) if available else "none"
        super().__init__(f"Unknown tool '{name}'. Available tools: {available_str}.")


class LlmToolCancelledError(LlmError):
    """
    Raised (and reported to the LLM) when a tool call is cancelled through
    :py:class:`~ikomia.dataprocess.llm.LlmToolCancellation`: its run was interrupted, or it did not start.
    """

    def __init__(self, message: str = "Tool call cancelled: the run was stopped by the user."):
        super().__init__(message)


class LlmToolArgumentError(LlmError, ValueError):
    """
    Raised (and reported to the LLM) when the arguments of a tool call are invalid: unknown or missing argument, or an
    input value the tool can't use (file not found, refused path or URL, unreadable image...). The message is written
    for the model, so that it can retry with other values.
    """


class LlmAgentLoopError(LlmError, RuntimeError):
    """
    Base class for errors that end an agent turn.

    :ivar context: snapshot of the conversation context when the error occurred
    """

    def __init__(self, message: str, context: "LlmContextIO"):
        super().__init__(message)
        self.context = context


class LlmAgentLoopLimitError(LlmAgentLoopError):
    """
    Raised when an agent turn reaches the maximum number of workflow runs (LLM calls).
    """


class LlmEmptyResponseError(LlmAgentLoopError):
    """
    Raised when a workflow run produces no response item: running it again would send the same request.
    """


__all__ = [
    "LlmError",
    "LlmUnknownToolError",
    "LlmToolCancelledError",
    "LlmToolArgumentError",
    "LlmAgentLoopError",
    "LlmAgentLoopLimitError",
    "LlmEmptyResponseError",
]
