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
The module `dataprocess.llm.workflowtool` turns an Ikomia workflow into a LLM tool: :py:class:`LlmWorkflowTool`,
usually created with :py:meth:`~ikomia.dataprocess.llm.LlmToolkit.add_workflow`.

The tool arguments are the workflow inputs (one per root input slot) and its exposed parameters; the tool result is
the workflow's exposed outputs. Inputs given by the model (image URLs or paths, text, dicts) are turned into workflow
inputs by input converters (see :py:func:`register_input_converter`), and file inputs follow an
:py:class:`LlmInputPolicy` (see :py:func:`open_input_file`).
"""

import copy
import dataclasses
import ipaddress
import json
import logging
import math
import mimetypes
import os
import re
import socket
import tempfile
import time
import warnings
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

import requests

from ikomia.core import CWorkflowTaskIO, IODataType, IODataTypeEx  # pylint: disable=E0611
from ikomia.dataprocess import CImageIO, CTextIO  # pylint: disable=E0611
from ikomia.dataprocess.io.datadictIO import DataDictIO
from ikomia.dataprocess.io.llm import LlmFormatOptions
from ikomia.dataprocess.io.llm.formatting import LlmContent
from ikomia.dataprocess.llm.exceptions import LlmToolArgumentError, LlmToolCancelledError
from ikomia.dataprocess.llm.tools import LlmTool, LlmToolCancellation
from ikomia.dataprocess.workflow import Workflow

logger = logging.getLogger(__name__)

# Strictest provider rule for tool names (OpenAI)
_TOOL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_ARGUMENT_NAME_PATTERN = _TOOL_NAME_PATTERN

_IMAGE_TYPES = (IODataType.IMAGE, IODataType.IMAGE_BINARY, IODataType.IMAGE_LABEL)
_VIDEO_TYPES = (
    IODataType.VIDEO,
    IODataType.VIDEO_BINARY,
    IODataType.VIDEO_LABEL,
    IODataType.LIVE_STREAM,
    IODataType.LIVE_STREAM_BINARY,
    IODataType.LIVE_STREAM_LABEL,
)
_REDIRECT_CODES = (301, 302, 303, 307, 308)
_DOWNLOAD_CHUNK_SIZE = 64 * 1024
_INPUT_OVERRIDE_KEYS = {"name", "description", "required", "converter", "schema"}


# --------------------------------------------------------------------------------------------------------------------
# File inputs
# --------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LlmInputPolicy:
    """
    Where the file inputs of a workflow tool may come from.

    Paths and URLs are chosen by the model, so by anything that can inject a prompt (a web page, a document, a tool
    output...). The defaults refuse local paths, and refuse URLs whose host is a private, loopback or link-local
    address (e.g. internal services, cloud metadata endpoints).

    Attributes:
        allowed_dirs (tuple): folders (strings or path-like objects) local paths may point into (symlinks and ``..``
            resolved). Local paths are refused when empty (default).
        allow_urls (bool): accept http(s) URLs (default: True). Other schemes are always refused.
        allow_private_urls (bool): accept URLs whose host resolves to a loopback, private, link-local, reserved or
            multicast address (default: False). For development only.
        url_timeout (float): maximum duration of a whole download, in seconds (default: 30).
        max_download_bytes (int): maximum size of a download (default: 50 MiB).
        max_redirects (int): maximum number of redirects followed, each one checked like the first URL (default: 5).
    """

    allowed_dirs: tuple[str | os.PathLike, ...] = ()
    allow_urls: bool = True
    allow_private_urls: bool = False
    url_timeout: float = 30.0
    max_download_bytes: int = 50 * 1024 * 1024
    max_redirects: int = 5


def _resolve_allowed_dirs(policy: LlmInputPolicy) -> list[str]:
    return [os.path.realpath(os.fspath(folder)) for folder in policy.allowed_dirs]


def _is_inside(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # different drives (Windows)
        return False


def _check_host(host: str, port: int, policy: LlmInputPolicy):
    """
    Refuse a host that resolves to a non-global address, unless the policy allows private URLs.
    """
    if policy.allow_private_urls:
        return

    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as error:
        raise LlmToolArgumentError(f"Could not resolve the host '{host}'.") from error

    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        if not address.is_global or address.is_multicast:
            raise LlmToolArgumentError(
                f"The host '{host}' is a private or local address: only public http(s) URLs are allowed."
            )


def _check_url(url: str, policy: LlmInputPolicy):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise LlmToolArgumentError(f"Unsupported URL scheme in '{url}': only http(s) URLs are allowed.")
    if not parsed.hostname:
        raise LlmToolArgumentError(f"Invalid URL '{url}': no host.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise LlmToolArgumentError(f"Invalid URL '{url}': bad port.") from error
    _check_host(parsed.hostname, port, policy)


def _iter_available(response: requests.Response) -> Iterator[bytes]:
    """
    Iterate over the body as it arrives, so that the download deadline is checked even when a server sends bytes
    slowly (iter_content waits for a full chunk).
    """
    raw = response.raw
    if hasattr(raw, "read1"):  # urllib3 >= 2
        while True:
            chunk = raw.read1(_DOWNLOAD_CHUNK_SIZE, decode_content=True)
            if not chunk:
                return
            yield chunk
    else:
        yield from response.iter_content(chunk_size=1024)


def _download(url: str, policy: LlmInputPolicy, file) -> tuple[str, str]:
    """
    Download url into the open binary file, following and checking redirects by hand.

    Returns:
        tuple[str, str]: final URL (after redirects) and content type.
    """
    deadline = time.monotonic() + policy.url_timeout
    redirects = 0

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise LlmToolArgumentError(f"Download of '{url}' timed out after {policy.url_timeout:g} s.")
        return left

    with requests.Session() as session:
        session.trust_env = False  # no proxy from the environment: the checked host is the one we connect to
        current_url = url
        while True:
            _check_url(current_url, policy)
            try:
                response = session.get(current_url, stream=True, allow_redirects=False, timeout=remaining())
            except requests.Timeout as error:
                raise LlmToolArgumentError(f"Download of '{url}' timed out after {policy.url_timeout:g} s.") from error
            except requests.RequestException as error:
                raise LlmToolArgumentError(f"Could not download '{url}': {error.__class__.__name__}.") from error

            with response:
                if response.status_code in _REDIRECT_CODES and "Location" in response.headers:
                    redirects += 1
                    if redirects > policy.max_redirects:
                        raise LlmToolArgumentError(f"Too many redirects when downloading '{url}'.")
                    current_url = urljoin(current_url, response.headers["Location"])
                    continue

                if response.status_code != 200:
                    raise LlmToolArgumentError(f"Could not download '{url}': HTTP status {response.status_code}.")

                too_large = LlmToolArgumentError(
                    f"The file at '{url}' is too large (limit: {policy.max_download_bytes} bytes)."
                )
                content_length = response.headers.get("Content-Length")
                if content_length is not None and content_length.isdigit():
                    if int(content_length) > policy.max_download_bytes:
                        raise too_large

                size = 0
                try:
                    for chunk in _iter_available(response):
                        remaining()
                        size += len(chunk)
                        if size > policy.max_download_bytes:
                            raise too_large
                        file.write(chunk)
                except requests.RequestException as error:
                    raise LlmToolArgumentError(f"Could not download '{url}': {error.__class__.__name__}.") from error
                remaining()
                return current_url, response.headers.get("Content-Type", "")


def _get_file_suffix(url: str, content_type: str) -> str:
    suffix = os.path.splitext(urlparse(url).path)[1].lower()
    if re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
        return suffix
    return mimetypes.guess_extension(content_type.split(";", 1)[0].strip()) or ""


@contextmanager
def open_input_file(value: str, policy: LlmInputPolicy) -> Iterator[str]:
    """
    Get a local file for a file input given by the model, following the policy. Use it in custom input converters
    (see :py:func:`register_input_converter`) so that they apply the same rules.

    - http(s) URL (if ``policy.allow_urls``): the host must resolve to public addresses (unless
      ``policy.allow_private_urls``), redirects are checked the same way, and the download is limited in size and
      duration. The file is downloaded to a temporary file, **deleted when the context exits**: read it inside the
      ``with`` block.
    - Local path: refused unless it is inside one of ``policy.allowed_dirs`` (symlinks and ``..`` resolved), then it
      must exist.
    - Other schemes (``file://``, ``data:``, ``ftp://``...) are refused.

    Args:
        value (str): URL or path given by the model.
        policy (LlmInputPolicy): where files may come from.

    Yields:
        str: path of a local file to read.

    Raises:
        LlmToolArgumentError: the value is refused, or the file can't be found or downloaded. The message is written
            for the model.
    """
    if not isinstance(value, str) or not value.strip():
        raise LlmToolArgumentError("Expected a non-empty string: an http(s) URL of the file.")

    value = value.strip()
    scheme = urlparse(value).scheme.lower()

    if scheme in ("http", "https"):
        if not policy.allow_urls:
            raise LlmToolArgumentError("URLs are not allowed for this tool: pass a local path.")

        with tempfile.NamedTemporaryFile(delete=False) as file:
            path = file.name
        try:
            with open(path, "wb") as file:
                final_url, content_type = _download(value, policy, file)

            # Readers choose the format from the extension: from the final URL, else from the content type
            suffix = _get_file_suffix(final_url, content_type)
            if suffix:
                os.replace(path, path + suffix)
                path += suffix
            yield path
        finally:
            try:
                os.remove(path)
            except OSError:
                logger.warning("Could not delete the temporary file %s", path)
        return

    if len(scheme) > 1:  # a single letter is a Windows drive
        raise LlmToolArgumentError(f"Unsupported scheme '{scheme}': pass an http(s) URL.")

    allowed_dirs = _resolve_allowed_dirs(policy)
    if not allowed_dirs:
        raise LlmToolArgumentError("Local paths are not allowed for this tool: pass an http(s) URL.")

    # Checked before looking at the file, so that the model can't probe for files outside the allowed folders
    real_path = os.path.realpath(value)
    if not any(_is_inside(real_path, folder) for folder in allowed_dirs):
        raise LlmToolArgumentError(f"The path '{value}' is outside the folders this tool may read.")

    if not os.path.isfile(real_path):
        raise LlmToolArgumentError(f"File not found: '{value}'.")

    yield real_path


# --------------------------------------------------------------------------------------------------------------------
# Input converters
# --------------------------------------------------------------------------------------------------------------------
LlmInputConvert = Callable[[Workflow, int, Any, LlmInputPolicy], None]


@dataclass(frozen=True)
class _InputConverter:
    schema: Mapping[str, Any] | Callable[[LlmInputPolicy], dict]
    convert: LlmInputConvert
    empty: Callable[[IODataTypeEx], CWorkflowTaskIO] | None
    argument_name: str

    def get_schema(self, policy: LlmInputPolicy) -> dict:
        """JSON Schema of the argument, for this policy."""
        if callable(self.schema):
            return self.schema(policy)
        return copy.deepcopy(dict(self.schema))

    def make_empty(self, data_type: IODataTypeEx) -> CWorkflowTaskIO:
        """Empty I/O used as placeholder input."""
        if self.empty is not None:
            return self.empty(data_type)
        return CWorkflowTaskIO(data_type)


_input_converters: dict[IODataTypeEx, _InputConverter] = {}


def register_input_converter(
    data_types: IODataType | IODataTypeEx | list[IODataType | IODataTypeEx],
    schema: Mapping[str, Any] | Callable[[LlmInputPolicy], dict],
    convert: LlmInputConvert,
    empty: Callable[[IODataTypeEx], CWorkflowTaskIO] | None = None,
    argument_name: str = "input",
):
    """
    Register how workflow tools turn an argument given by the model into a workflow input of the given data types.
    A converter registered for a data type replaces the previous one.

    **Contract:** ``convert(wf, index, value, policy)`` builds the I/O and sets it with
    ``wf.set_input(io, index, True)``. It must never call ``add_input``: input ``index`` always exists when it is
    called, and the tool raises a ``RuntimeError`` if the number of inputs changed. It raises
    :py:class:`~ikomia.dataprocess.llm.LlmToolArgumentError` (message written for the model) for a value it can't use.
    File inputs must be opened with :py:func:`open_input_file`, so that the tool's :py:class:`LlmInputPolicy` applies.

    Args:
        data_types (IODataType | IODataTypeEx | list): data types handled by the converter.
        schema (Mapping | Callable[[LlmInputPolicy], dict]): JSON Schema of the argument, or a function returning it
            for the tool's policy (e.g. to mention local paths when they are allowed).
        convert (Callable[[Workflow, int, Any, LlmInputPolicy], None]): sets input ``index`` of the workflow from the
            argument value.
        empty (Callable[[IODataTypeEx], CWorkflowTaskIO] | None): factory of the empty I/O used as placeholder input
            (default: ``CWorkflowTaskIO(data_type)``).
        argument_name (str): default argument name for inputs of these types (``image_0``, ``image_1``... when a
            workflow has several of them).
    """
    if not isinstance(data_types, (list, tuple)):
        data_types = [data_types]

    converter = _InputConverter(schema=schema, convert=convert, empty=empty, argument_name=argument_name)
    for data_type in data_types:
        _input_converters[IODataTypeEx(data_type)] = converter


def _get_input_converter(data_type: IODataTypeEx) -> _InputConverter | None:
    return _input_converters.get(data_type)


def _image_schema(policy: LlmInputPolicy) -> dict:
    sources = []
    if policy.allow_urls:
        sources.append("http(s) URL")
    if policy.allowed_dirs:
        sources.append("local path")
    return {"type": "string", "description": f"{' or '.join(sources) or 'location'} of the image"}


def _convert_image(wf: Workflow, index: int, value: Any, policy: LlmInputPolicy):
    data_type = wf.get_input(index).data_type
    with open_input_file(value, policy) as path:
        try:
            io = CImageIO(data_type, "", path)
        except RuntimeError as error:
            raise LlmToolArgumentError(f"Could not read an image from '{value}'.") from error
    if not io.is_data_available():
        raise LlmToolArgumentError(f"Could not read an image from '{value}'.")
    wf.set_input(io, index, True)


def _convert_text(wf: Workflow, index: int, value: Any, _policy: LlmInputPolicy):
    if not isinstance(value, str):
        raise LlmToolArgumentError("Expected a string for a text input.")
    io = CTextIO()
    io.add_text_field(0, "", value, 1.0, 0.0, 0.0, 0.0, 0.0, [0, 0, 0])
    io.finalize()
    wf.set_input(io, index, True)


def _convert_data_dict(wf: Workflow, index: int, value: Any, _policy: LlmInputPolicy):
    if not isinstance(value, dict):
        raise LlmToolArgumentError("Expected a JSON object for a data input.")
    io = DataDictIO()
    io.data = copy.deepcopy(value)
    wf.set_input(io, index, True)


register_input_converter(list(_IMAGE_TYPES), _image_schema, _convert_image, argument_name="image")
register_input_converter(IODataType.TEXT, {"type": "string", "description": "text"}, _convert_text,
                         argument_name="text")
register_input_converter(IODataType.DATA_DICT, {"type": "object", "description": "data as a JSON object"},
                         _convert_data_dict, argument_name="data")


# --------------------------------------------------------------------------------------------------------------------
# Parameters
# --------------------------------------------------------------------------------------------------------------------
def _parse_number(value: str) -> int | float | None:
    try:
        return int(value)
    except ValueError:
        pass
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _infer_param_schema(value: str) -> dict:
    """
    Infer a JSON Schema from the current string value of a parameter (conservative: no integer type, since "0" may
    be the value of a float parameter).
    """
    if value.lower() in ("true", "false"):
        return {"type": "boolean", "default": value.lower() == "true"}

    number = _parse_number(value)
    if number is not None:
        return {"type": "number", "default": number}

    return {"type": "string", "default": value}


def _encode_param(value: Any, current: str) -> str:
    """
    Encode a parameter value given by the model as the string the task parses, following the style of the current
    value.
    """
    if isinstance(value, bool):
        if current in ("0", "1"):
            return "1" if value else "0"
        return "True" if value else "False"

    if isinstance(value, float) and value.is_integer():
        try:
            int(current)
            return str(int(value))
        except ValueError:
            pass

    if isinstance(value, (list, dict)):
        return json.dumps(value)

    return str(value)


# --------------------------------------------------------------------------------------------------------------------
# Workflow tool
# --------------------------------------------------------------------------------------------------------------------
@dataclass
class _InputSlot:
    index: int
    data_type: IODataTypeEx
    name: str
    schema: dict
    required: bool
    convert: LlmInputConvert
    converter: _InputConverter | None = field(default=None, repr=False)

    def make_empty(self) -> CWorkflowTaskIO:
        """Empty I/O used as placeholder input."""
        if self.converter is not None:
            return self.converter.make_empty(self.data_type)
        return CWorkflowTaskIO(self.data_type)

    @property
    def kind(self) -> str:
        """Default argument name of the slot."""
        return self.converter.argument_name if self.converter is not None else "input"

    @property
    def is_image(self) -> bool:
        """Whether the slot holds an image."""
        return self.data_type.is_base() and self.data_type.as_base_enum() in _IMAGE_TYPES


@dataclass
class _SavedState:
    """State of the workflow before a call, restored after it."""

    inputs: dict[int, CWorkflowTaskIO]
    params: dict[str, str]
    whole_video: str
    set_inputs: list[int] = field(default_factory=list)


def _default_tool_name(name: str) -> str:
    """
    Turn a workflow name into a valid tool name: characters other than letters, digits, ``_`` and ``-`` become
    ``_``, and the name is cut to 64 characters.

    Args:
        name (str): workflow name.

    Returns:
        str: tool name.
    """
    sanitized = re.sub(r"[^a-zA-Z0-9_-]", "_", name.strip())[:64]
    return sanitized or "workflow"


class LlmWorkflowTool(LlmTool):  # pylint: disable=too-many-instance-attributes
    """
    Tool running an Ikomia workflow. Create it with :py:meth:`~ikomia.dataprocess.llm.LlmToolkit.add_workflow`.

    - Arguments: one per root input slot of the workflow (an image is given as an http(s) URL, or a local path if the
      :py:class:`LlmInputPolicy` allows it), then the workflow's exposed parameters (type inferred from the current
      value, which is also the default).
    - Result: the workflow's exposed outputs, formatted for the model.

    The schema is built once, when the tool is created: after changing the workflow (inputs, exposed parameters or
    outputs), register it again with ``add_workflow(..., replace=True)``. Creating the tool adds empty placeholder
    inputs to the workflow, so that each input slot exists.

    Calls are serialized with the workflow's ``run_lock`` (shared by every tool wrapping the same workflow). Each call
    starts from the same state: the parameters, the inputs it set and the ``WholeVideo`` config entry are restored
    after the run, even if it fails. The outputs are those of the last call.

    :ivar workflow: the wrapped workflow
    :ivar input_policy: where file inputs may come from
    """

    def __init__(  # pylint: disable=too-many-arguments
        self,
        workflow: Workflow,
        *,
        name: str | None = None,
        description: str | None = None,
        inputs: Mapping[int, Mapping[str, Any]] | None = None,
        params: Mapping[str, Mapping[str, Any] | bool] | None = None,
        format_options: Mapping[str, Any] | None = None,
        input_policy: LlmInputPolicy | None = None,
        base_format_options: Callable[[], LlmFormatOptions] | None = None,
    ):
        """
        See :py:meth:`~ikomia.dataprocess.llm.LlmToolkit.add_workflow` for the arguments.

        Args:
            base_format_options (Callable[[], LlmFormatOptions] | None): returns the format options of the toolkit
                the tool belongs to, so that the tool knows whether an overlay is drawn (set by ``add_workflow``).

        Raises:
            ValueError: invalid name, unsupported input, unknown parameter, no exposed output...
            TypeError: ``workflow`` is not a :py:class:`~ikomia.dataprocess.workflow.Workflow`.
        """
        if not isinstance(workflow, Workflow):
            raise TypeError("workflow must be an ikomia.dataprocess.workflow.Workflow instance.")

        self.workflow = workflow
        self.input_policy = input_policy if input_policy is not None else LlmInputPolicy()
        self._base_format_options = base_format_options or LlmFormatOptions

        self.name = self._get_name(name)
        self.format_options = self._check_format_options(format_options)
        self._check_input_policy()

        self._exposed_params = self.workflow.get_workflow_parameters()
        self._param_schemas = self._get_param_schemas(params or {})
        self._slots = self._get_input_slots(inputs or {})
        self._check_names()
        self._ensure_inputs()

        outputs = self.workflow.get_outputs()
        if not outputs:
            raise ValueError(
                "The workflow exposes no output: expose the outputs the model should receive, with "
                "wf.save(..., exposed_outputs=...) or in Ikomia Studio."
            )

        self.description = self._get_description(description, outputs)
        self._schema = self._build_schema()

    # ---------------------------------------------------------------------------------------------------- creation
    def _get_name(self, name: str | None) -> str:
        if name is None:
            return _default_tool_name(self.workflow.name)

        if not _TOOL_NAME_PATTERN.match(name):
            raise ValueError(
                f"Invalid tool name '{name}': use 1 to 64 letters, digits, '_' or '-'."
            )
        return name

    @staticmethod
    def _check_format_options(format_options: Mapping[str, Any] | None) -> Mapping[str, Any]:
        if not format_options:
            return MappingProxyType({})

        try:
            dataclasses.replace(LlmFormatOptions(), **format_options)
        except TypeError as error:
            valid = ", ".join(f.name for f in dataclasses.fields(LlmFormatOptions))
            raise ValueError(f"Invalid format_options: {error}. Valid fields: {valid}.") from error
        return MappingProxyType(dict(format_options))

    def _check_input_policy(self):
        for folder in self.input_policy.allowed_dirs:
            if not os.path.isdir(os.path.realpath(os.fspath(folder))):
                raise ValueError(f"Allowed folder not found: '{os.fspath(folder)}'.")

    def _get_param_schemas(self, overrides: Mapping[str, Mapping[str, Any] | bool]) -> dict[str, dict]:
        unknown = sorted(set(overrides) - set(self._exposed_params))
        if unknown:
            exposed = ", ".join(sorted(self._exposed_params)) or "none"
            raise ValueError(
                f"Unknown workflow parameter(s) in params: {', '.join(unknown)}. Exposed parameters: {exposed}."
            )

        schemas = {}
        for name, info in self._exposed_params.items():
            override = overrides.get(name, {})
            if override is False:
                continue  # hidden from the model: keeps its current value
            if override is True:
                override = {}
            if not isinstance(override, Mapping):
                raise ValueError(f"params['{name}'] must be a JSON Schema dict or False.")

            schema = _infer_param_schema(info["value"])
            if info["description"]:
                schema["description"] = info["description"]
            schema.update(copy.deepcopy(dict(override)))
            schemas[name] = schema

        return schemas

    def _get_input_slots(self, overrides: Mapping[int, Mapping[str, Any]]) -> list[_InputSlot]:
        root_slots = self.workflow.get_root_input_slots()

        unknown = sorted(set(overrides) - set(root_slots))
        if unknown:
            raise ValueError(
                f"Unknown input index(es) in inputs: {unknown}. Workflow input indexes: {sorted(root_slots)}."
            )

        slots = []
        for index in sorted(root_slots):
            override = dict(overrides.get(index, {}))
            unknown_keys = sorted(set(override) - _INPUT_OVERRIDE_KEYS)
            if unknown_keys:
                raise ValueError(
                    f"Unknown key(s) in inputs[{index}]: {', '.join(unknown_keys)}. "
                    f"Valid keys: {', '.join(sorted(_INPUT_OVERRIDE_KEYS))}."
                )
            slots.append(self._get_input_slot(index, root_slots[index], override))

        # Default names: by kind, with the index when several slots share it
        unnamed = [slot for slot in slots if not slot.name]
        kind_counts = Counter(slot.kind for slot in unnamed)
        for slot in unnamed:
            slot.name = f"{slot.kind}_{slot.index}" if kind_counts[slot.kind] > 1 else slot.kind

        return slots

    def _get_input_slot(self, index: int, data_types: list[IODataTypeEx], override: dict) -> _InputSlot:
        data_type = data_types[0]

        if data_type.is_base() and data_type.as_base_enum() in _VIDEO_TYPES:
            raise ValueError(
                f"Input {index} is a video ({data_type.display_name()}): video inputs are not supported by workflow "
                "tools yet."
            )

        converter = _get_input_converter(data_type)
        if len(data_types) > 1 and any(_get_input_converter(t) is not converter for t in data_types[1:]):
            logger.warning(
                "Input %s of workflow '%s' feeds tasks expecting different data types (%s): %s is used.",
                index,
                self.workflow.name,
                ", ".join(t.display_name() for t in data_types),
                data_type.display_name(),
            )

        convert = override.get("converter")
        if convert is None:
            if converter is None:
                raise ValueError(
                    f"Input {index} has a data type workflow tools can't convert ({data_type.display_name()}): pass "
                    f"inputs={{{index}: {{'converter': fn}}}}, or register a converter with register_input_converter."
                )
            convert = converter.convert

        if "schema" in override:
            schema = copy.deepcopy(dict(override["schema"]))
        elif converter is not None:
            schema = converter.get_schema(self.input_policy)
        else:
            schema = {"type": "string"}

        if "description" in override:
            schema["description"] = override["description"]

        name = override.get("name", "")
        if name and not _ARGUMENT_NAME_PATTERN.match(name):
            raise ValueError(f"Invalid argument name '{name}' in inputs[{index}]: use letters, digits, '_' or '-'.")

        return _InputSlot(
            index=index,
            data_type=data_type,
            name=name,
            schema=schema,
            required=bool(override.get("required", True)),
            convert=convert,
            converter=converter,
        )

    def _check_names(self):
        seen = set()
        for slot in self._slots:
            if slot.name in self._param_schemas:
                raise ValueError(
                    f"Input {slot.index} argument name '{slot.name}' is also an exposed parameter name: rename the "
                    f"input with inputs={{{slot.index}: {{'name': ...}}}}."
                )
            if slot.name in seen:
                raise ValueError(f"Several inputs are named '{slot.name}': rename them with inputs={{index: ...}}.")
            seen.add(slot.name)

    def _get_description(self, description: str | None, outputs: list) -> str:
        description = (description or self.workflow.description or "").strip()
        if not description:
            description = f"Run the Ikomia workflow '{self.name}'."
            warnings.warn(
                f"Workflow tool '{self.name}' has no description: the model chooses tools from their description, "
                "pass description=... to add_workflow.",
                UserWarning,
                stacklevel=4,  # _get_description, __init__, add_workflow, caller
            )

        returns = "; ".join(
            " ".join(output.description.split()) or output.data_type.display_name().lower() for output in outputs
        )
        return f"{description}\nReturns: {returns}"

    def _build_schema(self) -> dict:
        properties = {}
        required = []
        for slot in self._slots:
            properties[slot.name] = slot.schema
            if slot.required:
                required.append(slot.name)
        properties.update(self._param_schemas)
        return {"type": "object", "properties": properties, "required": required}

    def _ensure_inputs(self):
        """
        Add empty placeholder inputs until every slot index exists, so that setting an input always replaces it.
        """
        if not self._slots:
            return

        slots = {slot.index: slot for slot in self._slots}
        max_index = max(slots)
        while self.workflow.get_input_count() <= max_index:
            index = self.workflow.get_input_count()
            slot = slots.get(index)
            self.workflow.add_input(slot.make_empty() if slot else CWorkflowTaskIO(IODataType.NONE))

    # ---------------------------------------------------------------------------------------------------- calls
    def parameters_schema(self) -> dict:
        """
        Returns:
            dict: JSON Schema object of the tool arguments (inputs, then exposed parameters).
        """
        return copy.deepcopy(self._schema)

    def _check_arguments(self, arguments: dict) -> tuple[dict[_InputSlot, Any], dict[str, Any]]:
        if not isinstance(arguments, dict):
            raise LlmToolArgumentError("Tool arguments must be a JSON object.")

        valid = [slot.name for slot in self._slots] + list(self._param_schemas)
        unknown = [key for key in arguments if key not in valid]
        if unknown:
            raise LlmToolArgumentError(
                f"Unknown argument(s): {', '.join(unknown)}. Valid arguments: {', '.join(valid) or 'none'}."
            )

        missing = [slot.name for slot in self._slots if slot.required and slot.name not in arguments]
        if missing:
            raise LlmToolArgumentError(f"Missing required argument(s): {', '.join(missing)}.")

        input_values = {slot.index: arguments[slot.name] for slot in self._slots if slot.name in arguments}
        param_values = {name: arguments[name] for name in self._param_schemas if name in arguments}
        return input_values, param_values

    def invoke(
        self,
        arguments: dict,
        format_output: Callable[[Any], list[LlmContent]],
        cancellation: LlmToolCancellation,
    ) -> list[LlmContent]:
        """
        Run the workflow with the given arguments and return its formatted exposed outputs.

        The call waits for the workflow's ``run_lock``. Once ``cancellation`` is cancelled, the call doesn't start, or
        its run is stopped.

        Args:
            arguments (dict): arguments given by the model (inputs and parameters, by name).
            format_output (Callable[[Any], list[LlmContent]]): formats the list of exposed outputs.
            cancellation (LlmToolCancellation): cancellation scope of the current execution.

        Returns:
            list[LlmContent]: content parts sent back to the model.

        Raises:
            LlmToolArgumentError: invalid arguments or input values.
            LlmToolCancelledError: the call was cancelled.
            RuntimeError: the run failed.
        """
        input_values, param_values = self._check_arguments(arguments)

        with self.workflow.run_lock:
            cancellation.raise_if_cancelled()  # cancelled while waiting for the lock
            self._ensure_inputs()
            state = self._save_state(input_values, param_values)
            try:
                self._apply_arguments(input_values, param_values, state)
                self._run(cancellation)
                # Formatted inside the lock: the output I/Os belong to the workflow
                return format_output(self._collect_outputs())
            finally:
                self._restore(state)

    def _save_state(self, input_values: dict[int, Any], param_values: dict[str, Any]) -> _SavedState:
        wf = self.workflow
        current_params = wf.get_workflow_parameters()
        return _SavedState(
            inputs={index: wf.get_input(index) for index in input_values},
            params={name: current_params[name]["value"] for name in param_values},
            whole_video=wf.get_config().get("WholeVideo", "0"),
        )

    def _apply_arguments(self, input_values: dict[int, Any], param_values: dict[str, Any], state: _SavedState):
        wf = self.workflow
        for name, value in param_values.items():
            wf.set_exposed_parameter(name, _encode_param(value, state.params[name]))

        wf.set_cfg_entry("WholeVideo", "0")  # no video in v1

        slots = {slot.index: slot for slot in self._slots}
        for index, value in input_values.items():
            input_count = wf.get_input_count()
            state.set_inputs.append(index)
            slots[index].convert(wf, index, value, self.input_policy)
            if wf.get_input_count() != input_count:
                raise RuntimeError(
                    f"The converter of input {index} changed the number of workflow inputs: converters must set the "
                    "input with wf.set_input(io, index, True), never add_input."
                )

    def _run(self, cancellation: LlmToolCancellation):
        with cancellation.on_cancel(self.workflow.stop):  # registered only around our own run
            cancellation.raise_if_cancelled()  # narrows the window where a stop would be lost
            try:
                self.workflow.run()
            except RuntimeError as error:
                if cancellation.cancelled:  # the exception alone can't tell a stop from a failure
                    raise LlmToolCancelledError() from error
                raise

    def _collect_outputs(self) -> list:
        outputs = list(self.workflow.get_outputs())
        overlay = self.format_options.get("overlay", self._base_format_options().overlay)
        if overlay and not any(isinstance(output, CImageIO) for output in outputs):
            for slot in self._slots:
                if slot.is_image:
                    image = self.workflow.get_input(slot.index)
                    if isinstance(image, CImageIO) and image.is_data_available():
                        outputs.insert(0, image)
                    break
        return outputs

    def _restore(self, state: _SavedState):
        """
        Restore the state from before the call. Each step runs even if another one fails.
        """
        wf = self.workflow
        for index in state.set_inputs:
            try:
                wf.set_input(state.inputs[index], index, True)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Workflow tool '%s': could not restore input %s", self.name, index)

        for name, value in state.params.items():
            try:
                wf.set_exposed_parameter(name, value)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Workflow tool '%s': could not restore parameter %s", self.name, name)

        try:
            wf.set_cfg_entry("WholeVideo", state.whole_video)
        except Exception:  # pylint: disable=broad-exception-caught
            logger.exception("Workflow tool '%s': could not restore the WholeVideo config entry", self.name)
