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
The module `dataprocess.llm.tools` defines the tools a LLM can call through
:py:class:`~ikomia.dataprocess.llm.LlmToolkit`: the :py:class:`LlmTool` interface, :py:class:`LlmFunctionTool`
wrapping a Python function, and :py:class:`LlmToolCancellation`, the cancellation scope of one tool execution.
"""

import inspect
import logging
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from types import MappingProxyType, NoneType, UnionType
from typing import Any, Callable, Union, get_args, get_origin

from ikomia.dataprocess.io.llm.formatting import LlmContent
from ikomia.dataprocess.llm.exceptions import LlmToolCancelledError

logger = logging.getLogger(__name__)

# JSON schema type of each supported core Python type
_JSON_TYPES = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    tuple: "array",
    set: "array",
    dict: "object",
}


class LlmToolCancellation:
    """
    Cancellation scope of one :py:meth:`~ikomia.dataprocess.llm.LlmToolkit.execute_tools` call (one agent turn).
    Thread-safe.

    A tool that can be interrupted registers a callback with :py:meth:`on_cancel` only while it runs its own work, so
    that a cancellation never reaches work started by another
    :py:meth:`~ikomia.dataprocess.llm.LlmToolkit.execute_tools` call. Once cancelled, a scope stays cancelled: create
    a new one for the next execution.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._cancelled = False
        self._callbacks: dict[object, Callable[[], None]] = {}

    @property
    def cancelled(self) -> bool:
        """
        bool: whether :py:meth:`cancel` was called.
        """
        with self._lock:
            return self._cancelled

    def cancel(self) -> None:
        """
        Cancel the scope and run the callbacks registered with :py:meth:`on_cancel` whose block is running, each once.
        Calling it again does nothing. Callbacks run outside the lock, in the calling thread; a callback that raises is
        logged and the others still run.
        """
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            callbacks = list(self._callbacks.values())
            self._callbacks.clear()

        for callback in callbacks:
            try:
                callback()
            except Exception:  # pylint: disable=W0718
                logger.exception("Tool cancellation callback failed")

    def raise_if_cancelled(self) -> None:
        """
        Raises:
            LlmToolCancelledError: if the scope is cancelled.
        """
        if self.cancelled:
            raise LlmToolCancelledError()

    @contextmanager
    def on_cancel(self, callback: Callable[[], None]) -> Iterator[None]:
        """
        Register ``callback`` for the ``with`` block only: :py:meth:`cancel` calls it if it happens while the block
        runs. Not registered if the scope is already cancelled: check :py:attr:`cancelled` (or call
        :py:meth:`raise_if_cancelled`) inside the block.

        Example::

            with cancellation.on_cancel(workflow.stop):
                cancellation.raise_if_cancelled()
                workflow.run()

        Args:
            callback (Callable[[], None]): function to call on cancellation, e.g. a ``stop()`` method.
        """
        token = object()
        with self._lock:
            registered = not self._cancelled
            if registered:
                self._callbacks[token] = callback
        try:
            yield
        finally:
            if registered:
                with self._lock:
                    self._callbacks.pop(token, None)


class LlmTool(ABC):
    """
    A tool a LLM can call: a name, a description and a JSON Schema of its arguments, given to the model, and the code
    that runs a call.

    :ivar name: tool name sent to the model
    :ivar description: what the tool does, sent to the model (it chooses tools from their description)
    :ivar format_options: overrides of :py:class:`~ikomia.dataprocess.io.llm.LlmFormatOptions` fields for this tool's
        output (e.g. ``{"overlay": True}``), applied by the toolkit over its own options when it formats the output.
        Not used when :py:meth:`~ikomia.dataprocess.llm.LlmToolkit.execute_tools` is given a custom ``format_output``.
    """

    name: str
    description: str
    format_options: Mapping[str, Any] = MappingProxyType({})

    @abstractmethod
    def parameters_schema(self) -> dict:
        """
        Returns:
            dict: JSON Schema object of the tool arguments, with ``type``, ``properties`` and ``required`` keys.
        """

    @abstractmethod
    def invoke(
        self,
        arguments: dict,
        format_output: Callable[[Any], list[LlmContent]],
        cancellation: LlmToolCancellation,
    ) -> list[LlmContent]:
        """
        Run one call of the tool.

        Args:
            arguments (dict): arguments given by the model, decoded from JSON.
            format_output (Callable[[Any], list[LlmContent]]): turns the tool result into LLM content parts.
            cancellation (LlmToolCancellation): cancellation scope of the current execution. A tool that can be
                interrupted registers its stop function with :py:meth:`LlmToolCancellation.on_cancel` while it runs.

        Returns:
            list[LlmContent]: content parts sent back to the model.

        Raises:
            Exception: any error is turned into a tool output for the model by the toolkit.
        """


class LlmFunctionTool(LlmTool):
    """
    Tool wrapping a Python function. The name is the function name; the description and the argument schemas come
    from the signature (type annotations, defaults) and the docstring (Google-style ``Args:`` section or reST
    ``:param name:`` lines).

    :ivar fn: the wrapped function
    """

    def __init__(self, fn: Callable):
        """
        Args:
            fn (Callable): function to expose as a tool.
        """
        self.fn = fn
        self.name, self.description = LlmFunctionTool._get_function_name_and_description(fn)

    @staticmethod
    def _annotation_to_schema(annotation: Any) -> dict:
        """
        Convert a Python type annotation to a JSON schema.
        Only supports compositions of core Python types.

        Args:
            annotation (Any): The type annotation to convert.

        Returns:
            dict: The JSON schema.
        """
        if annotation is inspect.Parameter.empty or annotation is Any:
            return {}

        if annotation is NoneType:
            return {"type": "null"}

        origin = get_origin(annotation)

        if origin in (list, tuple, set):
            args = get_args(annotation)
            schema = {"type": "array"}

            # Define item type if provided
            if args:
                schema["items"] = LlmFunctionTool._annotation_to_schema(args[0])

            return schema

        if origin is dict:
            args = get_args(annotation)
            schema = {"type": "object"}

            # Define key type if provided
            if len(args) == 2:
                schema["additionalProperties"] = LlmFunctionTool._annotation_to_schema(
                    args[1]
                )

            return schema

        if origin in (Union, UnionType):
            return {
                "anyOf": [
                    LlmFunctionTool._annotation_to_schema(arg) or {}
                    for arg in get_args(annotation)
                ]
            }

        json_type = _JSON_TYPES.get(annotation)
        return {"type": json_type} if json_type else {}

    @staticmethod
    def _get_function_name_and_description(fn: Callable) -> tuple[str, str]:
        """
        Retrieve a function name and its top-level docstring description.

        Args:
            fn (Callable): The function to inspect.

        Returns:
            tuple[str, str]: The function name and description.
        """
        doc = inspect.getdoc(fn) or ""
        description_lines = []
        section_headers = {
            "Args:",
            "Arguments:",
            "Parameters:",
            "Returns:",
            "Raises:",
            "Yields:",
            "Examples:",
        }

        for line in doc.splitlines():
            stripped = line.strip()
            if stripped in section_headers or stripped.startswith(":param "):
                break
            description_lines.append(stripped)

        return fn.__name__, "\n".join(
            line for line in description_lines if line
        ).strip()

    @staticmethod
    def _get_param_descriptions(doc: str) -> dict[str, str]:
        """
        Retrieve parameter descriptions from a reST-style or Google-style docstring.

        Args:
            doc (str): The docstring to parse.

        Returns:
            dict[str, str]: The description of each documented parameter.
        """
        param_descriptions = {}

        # Line-by-line parsing of the docstring
        current_param = None
        in_params_section = False

        for line in doc.splitlines():
            stripped = line.strip()

            # Support reST-style docstring format ":param name: description"
            # These are not in a specific section, so we parse them directly.
            if stripped.startswith(":param "):
                match = re.match(r":param\s+(\w+)\s*:\s*(.*)", stripped)
                if match:
                    current_param = match.group(1)
                    param_descriptions[current_param] = match.group(2).strip()
                continue

            # Start of Google-style parameters section
            # Args:
            #     name: description
            if stripped in {"Args:", "Arguments:", "Parameters:"}:
                in_params_section = True
                current_param = None
                continue

            if not in_params_section:
                continue

            # Exit Google-style parameters section
            if stripped in {"Returns:", "Raises:", "Yields:", "Examples:"}:
                in_params_section = False
                current_param = None
                continue

            # Match Google-style docstring format "name (type): description" or "name: description"
            match = re.match(
                r"\s*(\w+)(?:\s*\([^)]*\))?\s*:\s*(.*)", line
            )  # match string like "name: description"
            if match:
                current_param = match.group(1)
                param_descriptions[current_param] = match.group(2).strip()
                continue

            # Concatenate multi-line descriptions
            if current_param and stripped:
                param_descriptions[current_param] = (
                    f"{param_descriptions[current_param]} {stripped}".strip()
                )

        return param_descriptions

    @staticmethod
    def _get_parameters_schema(fn: Callable) -> tuple[dict[str, dict], list[str]]:
        """
        Retrieve parameter schemas and required fields from a function signature and docstring.

        Args:
            fn (Callable): The function to inspect.

        Returns:
            tuple[dict[str, dict], list[str]]: Schema properties and required parameter names.
        """
        param_descriptions = LlmFunctionTool._get_param_descriptions(inspect.getdoc(fn) or "")
        signature = inspect.signature(fn)
        properties = {}
        required = []

        # Convert function signature to JSON schema properties and required fields
        for name, param in signature.parameters.items():
            if param.kind not in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            ):
                continue

            schema = LlmFunctionTool._annotation_to_schema(param.annotation)
            if name in param_descriptions:
                schema["description"] = param_descriptions[name]
            if param.default is not inspect.Parameter.empty:
                schema["default"] = param.default
            else:
                required.append(name)

            properties[name] = schema

        return properties, required

    def parameters_schema(self) -> dict:
        properties, required = LlmFunctionTool._get_parameters_schema(self.fn)
        return {
            "type": "object",
            "properties": properties,
            "required": required,
        }

    def invoke(
        self,
        arguments: dict,
        format_output: Callable[[Any], list[LlmContent]],
        cancellation: LlmToolCancellation,
    ) -> list[LlmContent]:
        """
        Call the function with the arguments and format its return value. A function can't be interrupted: it runs
        to completion even if ``cancellation`` is cancelled meanwhile.
        """
        return format_output(self.fn(**arguments))
