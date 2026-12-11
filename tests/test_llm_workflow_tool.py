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

# Workflows are built in memory: outputs and parameters are exposed with the private helpers save() uses.
# pylint: disable=protected-access

import argparse
import contextlib
import http.server
import json
import logging
import os
import shutil
import socket
import tempfile
import threading
import time
import types
import warnings
from unittest import mock

import pytest

from ikomia.core import (  # pylint: disable=E0611
    CWorkflowTask,
    CWorkflowTaskIO,
    CWorkflowTaskParam,
    IODataType,
    IODataTypeEx,
)
from ikomia.dataprocess import (  # pylint: disable=E0611
    C2dImageTask,
    CImageIO,
    CObjectDetectionIO,
    CPathIO,
    CVideoIO,
)
from ikomia.dataprocess.io.llm import (
    LlmAssistantMessage,
    LlmContextIO,
    LlmFunctionCall,
    LlmFunctionCallOutput,
    LlmInputImageContent,
    LlmInputTextContent,
)
from ikomia.dataprocess.llm import (
    LlmAgentLoop,
    LlmInputPolicy,
    LlmToolArgumentError,
    LlmToolCancellation,
    LlmToolkit,
    LlmWorkflowTool,
    workflowtool,
)
from ikomia.dataprocess.workflow import Workflow, load
from test_llm_agent_loop import FakeLlmWorkflow  # pylint: disable=wrong-import-order

logger = logging.getLogger(__name__)

# Fail fast instead of hanging forever if cancellation regresses
_TIMEOUT = 10.0

_IMAGES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "images")
_LENA = os.path.join(_IMAGES_DIR, "Lena.png")
_POLICY = LlmInputPolicy(allowed_dirs=(_IMAGES_DIR,))


class _RecorderParam(CWorkflowTaskParam):
    """Parameters of _RecorderTask, one per inferred schema type."""

    def __init__(self):
        CWorkflowTaskParam.__init__(self)
        self.values = {"flag": "True", "enabled": "1", "count": "3", "ratio": "0.5", "mode": "fast"}

    def get_values(self):
        return dict(self.values)

    def set_values(self, values):
        self.values.update(values)


class _RecorderTask(CWorkflowTask):
    """
    Python task with one image input and one image output (forwarded when the input holds data). Each run records
    the input it received and the parameter values; it fails when `fail` is set.
    """

    def __init__(self, name: str, data_type: IODataType = IODataType.IMAGE):
        CWorkflowTask.__init__(self, name)
        self.add_input(CImageIO(data_type))
        output = CImageIO(data_type)
        output.description = ""  # so that the tool description falls back to the data type name
        self.add_output(output)
        self.set_param_object(_RecorderParam())
        self.runs = []
        self.fail = False

    def run(self):
        self.begin_task_run()
        image = self.get_input(0)
        self.runs.append({
            "has_data": image.is_data_available(),
            "data_type": image.data_type,
            "params": self.get_param_object().get_values(),
        })
        if self.fail:
            raise RuntimeError("recorder task failed")
        if image.is_data_available():
            self.get_output(0).set_image(image.get_image())
        self.end_task_run()


class _InputOnlyTask(CWorkflowTask):
    """Python task with one input of the given I/O class and one image output, for slot type tests."""

    def __init__(self, name: str, input_io: CWorkflowTaskIO):
        CWorkflowTask.__init__(self, name)
        self.add_input(input_io)
        self.add_output(CImageIO())
        self.inputs_seen = []

    def run(self):
        self.begin_task_run()
        self.inputs_seen.append(self.get_input(0))
        self.end_task_run()


class _DetectionTask(CWorkflowTask):
    """Python task with one image input and one object detection output holding a single person."""

    def __init__(self, name: str):
        CWorkflowTask.__init__(self, name)
        self.add_input(CImageIO())
        self.add_output(CObjectDetectionIO())

    def run(self):
        self.begin_task_run()
        self.get_output(0).add_object(0, "person", 0.9, 10, 10, 50, 80, [255, 0, 0])
        self.end_task_run()


class _ConcurrencyTask(C2dImageTask):
    """Python task recording how many runs overlap."""

    lock = threading.Lock()
    active = 0
    max_active = 0

    def __init__(self, name: str):
        C2dImageTask.__init__(self, name, False)

    def run(self):
        self.begin_task_run()
        with _ConcurrencyTask.lock:
            _ConcurrencyTask.active += 1
            _ConcurrencyTask.max_active = max(_ConcurrencyTask.max_active, _ConcurrencyTask.active)
        time.sleep(0.02)
        with _ConcurrencyTask.lock:
            _ConcurrencyTask.active -= 1
        self.forward_input_image(0, 0)
        self.end_task_run()


def _make_recorder_workflow(slots=(0,), types_=None, name="recorder", exposed_params=None):
    """
    Workflow with one _RecorderTask per root output index in `slots`, all outputs exposed. The parameters of the
    first task are exposed (all of them by default).
    """
    wf = Workflow(name)
    tasks = []
    for i, index in enumerate(slots):
        data_type = types_[i] if types_ else IODataType.IMAGE
        task = _RecorderTask(f"{name}_{index}", data_type)
        wf.add_task(task=task)
        wf.connect_tasks(wf.root(), task, [(index, 0)])
        tasks.append(task)
    wf._expose_parameters({tasks[0]: exposed_params if exposed_params is not None else {}})
    wf._expose_outputs({task: [] for task in tasks})
    return wf, tasks


def _make_box_workflow(name="box") -> Workflow:
    """Workflow root -> ocv_box_filter, kernel size exposed as "k", output exposed."""
    wf = Workflow(name)
    box = wf.add_task(name="ocv_box_filter")
    wf.connect_tasks(wf.root(), box, [(0, 0)])
    wf._expose_parameters({box: {"kSizeHeight": {"name": "k", "description": "kernel size"}}})
    wf._expose_outputs({box: [{"index": 0, "description": "blurred image"}]})
    return wf


def _invoke(toolkit: LlmToolkit, tool: LlmWorkflowTool, **arguments):
    return tool.invoke(arguments, toolkit.format_output, LlmToolCancellation())


def _text(content) -> str:
    return " ".join(part.text for part in content if isinstance(part, LlmInputTextContent))


def _execute(toolkit: LlmToolkit, call: LlmFunctionCall) -> LlmFunctionCallOutput:
    context = LlmContextIO()
    context.add_item(call)
    toolkit.execute_tools(context)
    return _outputs(context)[call.call_id]


class _Handler(http.server.BaseHTTPRequestHandler):
    """Local test server: /lena.png, /nolength.png (no Content-Length), /garbage.png, /redirect, /loop, /slow."""

    redirect_to = "/lena.png"

    def log_message(self, *args):  # pylint: disable=arguments-differ
        pass

    def _send(self, body: bytes, length: bool = True):
        self.send_response(200)
        if length:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # pylint: disable=invalid-name
        with open(_LENA, "rb") as file:
            lena = file.read()
        if self.path == "/lena.png":
            self._send(lena)
        elif self.path == "/nolength.png":
            self._send(lena, length=False)
        elif self.path == "/garbage.png":
            self._send(b"not an image")
        elif self.path in ("/redirect", "/loop"):
            self.send_response(302)
            self.send_header("Location", self.redirect_to if self.path == "/redirect" else "/loop")
            self.end_headers()
        elif self.path == "/slow":
            self.send_response(200)
            self.end_headers()
            for _ in range(30):
                try:
                    self.wfile.write(b"x" * 10)
                    self.wfile.flush()
                    time.sleep(0.1)
                except OSError:
                    return
        else:
            self.send_response(404)
            self.end_headers()


@contextlib.contextmanager
def _http_server(redirect_to: str = "/lena.png"):
    handler = type("Handler", (_Handler,), {"redirect_to": redirect_to})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


@contextlib.contextmanager
def _temp_dir_for_downloads():
    """Make tempfile use a new empty folder, to check that downloads leave no file behind."""
    folder = tempfile.mkdtemp()
    previous = tempfile.tempdir
    tempfile.tempdir = folder
    try:
        yield folder
    finally:
        tempfile.tempdir = previous
        shutil.rmtree(folder, ignore_errors=True)


class _SlowTask(C2dImageTask):
    """
    Python task forwarding its input image. Its run waits until it is released or stopped (polling is_stopped()), or
    fails when `fail` is set.
    """

    def __init__(self, name: str):
        C2dImageTask.__init__(self, name, False)
        self.started = threading.Event()
        self.release = threading.Event()
        self.fail = False
        self.stopped_early = False
        self.run_count = 0

    def run(self):
        self.begin_task_run()
        self.run_count += 1
        self.started.set()
        if self.fail:
            raise RuntimeError("slow task failed")

        deadline = time.perf_counter() + _TIMEOUT
        while not self.release.is_set():
            if self.is_stopped():
                self.stopped_early = True
                break
            if time.perf_counter() > deadline:
                raise RuntimeError("slow task was never released nor stopped")
            time.sleep(0.01)

        self.forward_input_image(0, 0)
        self.end_task_run()

    def reset(self):
        """Prepare the next run."""
        self.started.clear()
        self.release.clear()
        self.fail = False
        self.stopped_early = False


def _make_slow_workflow(name: str = "slow") -> tuple[Workflow, _SlowTask]:
    """
    Workflow root -> ocv_box_filter (exposed parameter "k") -> slow task (exposed output).
    """
    wf = Workflow(name)
    box = wf.add_task(name="ocv_box_filter")
    wf.connect_tasks(wf.root(), box, [(0, 0)])
    slow = _SlowTask(f"{name}_task")
    wf.add_task(task=slow)
    wf.connect_tasks(box, slow, [(0, 0)])
    wf._expose_parameters({box: {"kSizeHeight": {"name": "k", "description": "kernel size"}}})
    wf._expose_outputs({slow: [{"index": 0, "description": "processed image"}]})
    return wf, slow


def _add_slow_tool(toolkit: LlmToolkit, name: str = "slow"):
    wf, slow = _make_slow_workflow(name)
    tool = toolkit.add_workflow(wf, name=name, description="Process an image slowly", input_policy=_POLICY)
    return wf, slow, tool


def _call(call_id: str, name: str = "slow", **arguments) -> LlmFunctionCall:
    arguments.setdefault("image", _LENA)
    return LlmFunctionCall(call_id=call_id, name=name, arguments=json.dumps(arguments))


def _outputs(context: LlmContextIO) -> dict[str, LlmFunctionCallOutput]:
    return {item.call_id: item for item in context.get_items() if isinstance(item, LlmFunctionCallOutput)}


def _is_cancelled(output: LlmFunctionCallOutput) -> bool:
    return any(isinstance(part, LlmInputTextContent) and "cancelled" in part.text for part in output.output)


def _has_image(output: LlmFunctionCallOutput) -> bool:
    return any(isinstance(part, LlmInputImageContent) for part in output.output)


def _calls_then_answer(*calls: LlmFunctionCall):
    """Fake LLM responder: the given tool calls on the first run, then an answer."""

    def responder(wf, context, index):
        if index == 0:
            for call in calls:
                context.add_item(call)
        else:
            context.add_message("assistant", "Done.")

    return responder


def _start(target, *args) -> threading.Thread:
    thread = threading.Thread(target=target, args=args, daemon=True)
    thread.start()
    return thread


def _join(thread: threading.Thread):
    thread.join(_TIMEOUT)
    assert not thread.is_alive(), "thread did not end"


# -------------------- schema
def test_schema_inputs_from_root_edges():
    logger.info("===== Test::one argument per root input slot =====")
    toolkit = LlmToolkit()
    wf, _ = _make_recorder_workflow(slots=(0,), exposed_params={"mode": {}})
    schema = toolkit.add_workflow(wf, name="one", description="d").parameters_schema()
    assert schema["properties"]["image"]["type"] == "string"
    assert schema["required"] == ["image"]

    wf, _ = _make_recorder_workflow(slots=(0, 1), exposed_params={"mode": {}})
    schema = toolkit.add_workflow(wf, name="two", description="d").parameters_schema()
    assert list(schema["properties"]) == ["image_0", "image_1", "mode"]
    assert schema["required"] == ["image_0", "image_1"]

    # A local path is mentioned only when the policy allows folders
    assert "local path" not in schema["properties"]["image_0"]["description"]
    wf, _ = _make_recorder_workflow(slots=(0,), exposed_params={"mode": {}})
    schema = toolkit.add_workflow(wf, name="local", description="d", input_policy=_POLICY).parameters_schema()
    assert "local path" in schema["properties"]["image"]["description"]


def test_placeholder_inputs():
    logger.info("===== Test::a loaded workflow gets one placeholder input per slot =====")
    wf = Workflow("saved")
    box_0 = wf.add_task(name="ocv_box_filter")
    box_1 = wf.add_task(name="ocv_box_filter")
    wf.connect_tasks(wf.root(), box_0, [(0, 0)])
    wf.connect_tasks(wf.root(), box_1, [(1, 0)])
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "wf.json")
        wf.save(path, exposed_outputs={box_0: [], box_1: []})
        loaded = load(path)

    assert loaded.get_input_count() == 0
    LlmToolkit().add_workflow(loaded, name="loaded", description="d")  # IO analysis accepts the placeholders
    assert loaded.get_input_count() == 2
    for index in range(2):
        assert loaded.get_input(index).data_type == IODataTypeEx(IODataType.IMAGE)
        assert not loaded.get_input(index).is_data_available()


def test_input_lands_at_its_index():
    logger.info("===== Test::an input set for slot 1 reaches the task connected to root output 1 =====")
    toolkit = LlmToolkit()
    wf, (task_0, task_1) = _make_recorder_workflow(slots=(0, 1))
    tool = toolkit.add_workflow(wf, name="two", description="d", inputs={0: {"required": False}},
                                input_policy=_POLICY)
    _invoke(toolkit, tool, image_1=_LENA)
    assert not task_0.runs[-1]["has_data"]
    assert task_1.runs[-1]["has_data"]

    # Index gap: only root output 1 is connected
    wf, (task,) = _make_recorder_workflow(slots=(1,))
    tool = toolkit.add_workflow(wf, name="gap", description="d", input_policy=_POLICY)
    assert wf.get_input_count() == 2
    assert wf.get_input(0).data_type == IODataTypeEx(IODataType.NONE)
    assert list(tool.parameters_schema()["properties"])[0] == "image"
    _invoke(toolkit, tool, image=_LENA)
    assert task.runs[-1]["has_data"]


def test_converter_must_not_append():
    logger.info("===== Test::a converter calling add_input is detected =====")
    toolkit = LlmToolkit()
    wf, _ = _make_recorder_workflow()

    def appending_converter(wf, _index, _value, _policy):
        wf.add_input(CImageIO(IODataType.IMAGE, "", _LENA))

    tool = toolkit.add_workflow(wf, name="append", description="d", inputs={0: {"converter": appending_converter}})
    with pytest.raises(RuntimeError, match="never add_input"):
        _invoke(toolkit, tool, image="anything")


def test_schema_parameters_inferred():
    logger.info("===== Test::parameter types inferred from the current values =====")
    wf, _ = _make_recorder_workflow(exposed_params={
        "flag": {"description": "Enable the thing"},
        "count": {},
        "ratio": {},
        "mode": {"name": "processing_mode", "description": "Processing mode"},
    })
    properties = LlmToolkit().add_workflow(wf, name="params", description="d").parameters_schema()["properties"]
    assert properties["flag"] == {"type": "boolean", "default": True, "description": "Enable the thing"}
    assert properties["count"] == {"type": "number", "default": 3}
    assert properties["ratio"] == {"type": "number", "default": 0.5}
    assert properties["processing_mode"] == {"type": "string", "default": "fast", "description": "Processing mode"}


def test_schema_param_overrides_and_hidden():
    logger.info("===== Test::parameter schema overrides and hidden parameters =====")
    wf, tasks = _make_recorder_workflow(exposed_params={"count": {}, "mode": {}})
    toolkit = LlmToolkit()
    tool = toolkit.add_workflow(wf, name="params", description="d", params={
        "count": {"type": "integer", "minimum": 1},
        "mode": False,
    }, input_policy=_POLICY)
    properties = tool.parameters_schema()["properties"]
    assert properties["count"] == {"type": "integer", "default": 3, "minimum": 1}
    assert "mode" not in properties

    # A hidden parameter is an unknown argument, and keeps its value
    with pytest.raises(LlmToolArgumentError, match="Unknown argument"):
        _invoke(toolkit, tool, image=_LENA, mode="slow")
    _invoke(toolkit, tool, image=_LENA)
    assert tasks[0].runs[-1]["params"]["mode"] == "fast"


def test_schema_unknown_param_key_raises():
    logger.info("===== Test::unknown parameter in params =====")
    wf, _ = _make_recorder_workflow(exposed_params={"count": {}})
    with pytest.raises(ValueError, match="Exposed parameters: count"):
        LlmToolkit().add_workflow(wf, name="x", description="d", params={"nope": False})


def test_name_validation():
    logger.info("===== Test::tool name validation and default name =====")
    toolkit = LlmToolkit()
    for name in ("bad name", "", "a" * 65, "é"):
        with pytest.raises(ValueError, match="Invalid tool name"):
            toolkit.add_workflow(_make_box_workflow(), name=name, description="d")

    assert toolkit.add_workflow(_make_box_workflow("Count people!"), description="d").name == "Count_people_"
    assert len(toolkit.add_workflow(_make_box_workflow("w" * 80), description="d").name) == 64

    # Argument names
    wf, _ = _make_recorder_workflow(exposed_params={"mode": {}})
    with pytest.raises(ValueError, match="also an exposed parameter"):
        toolkit.add_workflow(wf, name="clash", description="d", inputs={0: {"name": "mode"}})
    with pytest.raises(ValueError, match="Invalid argument name"):
        toolkit.add_workflow(wf, name="bad_arg", description="d", inputs={0: {"name": "my image"}})


def test_duplicate_name_raises_unless_replace():
    logger.info("===== Test::a name already used raises unless replace=True =====")
    toolkit = LlmToolkit()
    first = toolkit.add_workflow(_make_box_workflow(), name="blur", description="d")
    with pytest.raises(ValueError, match="already registered"):
        toolkit.add_workflow(_make_box_workflow(), name="blur", description="d")
    assert toolkit.tools["blur"] is first

    second = toolkit.add_workflow(_make_box_workflow(), name="blur", description="d", replace=True)
    assert toolkit.tools["blur"] is second


def test_add_workflow_argument_errors():
    logger.info("===== Test::invalid inputs, format_options and input_policy =====")
    toolkit = LlmToolkit()
    with pytest.raises(ValueError, match="Unknown input index"):
        toolkit.add_workflow(_make_box_workflow(), name="x", description="d", inputs={3: {}})
    with pytest.raises(ValueError, match="Unknown key"):
        toolkit.add_workflow(_make_box_workflow(), name="x", description="d", inputs={0: {"nme": "a"}})
    with pytest.raises(ValueError, match="Invalid format_options"):
        toolkit.add_workflow(_make_box_workflow(), name="x", description="d", format_options={"overlayy": True})
    with pytest.raises(ValueError, match="Allowed folder not found"):
        toolkit.add_workflow(_make_box_workflow(), name="x", description="d",
                             input_policy=LlmInputPolicy(allowed_dirs=("/no/such/folder",)))
    with pytest.raises(TypeError):
        toolkit.add_workflow(object(), name="x", description="d")


def test_unsupported_input_type_raises():
    logger.info("===== Test::an input type without converter raises =====")
    wf = Workflow("path")
    task = _InputOnlyTask("path_task", CPathIO())
    wf.add_task(task=task)
    wf.connect_tasks(wf.root(), task, [(0, 0)])
    wf._expose_outputs({task: []})
    with pytest.raises(ValueError, match="can't convert"):
        LlmToolkit().add_workflow(wf, name="x", description="d")


def test_custom_input_converter():
    logger.info("===== Test::custom converter and schema for an input =====")
    wf = Workflow("path")
    task = _InputOnlyTask("path_task", CPathIO())
    wf.add_task(task=task)
    wf.connect_tasks(wf.root(), task, [(0, 0)])
    wf._expose_outputs({task: []})

    def path_converter(wf, index, value, _policy):
        wf.set_input(CPathIO(wf.get_input(index).data_type, value), index, True)

    toolkit = LlmToolkit()
    tool = toolkit.add_workflow(wf, name="path", description="d", inputs={0: {
        "name": "folder",
        "description": "folder to process",
        "converter": path_converter,
    }})
    properties = tool.parameters_schema()["properties"]
    assert properties == {"folder": {"type": "string", "description": "folder to process"}}
    _invoke(toolkit, tool, folder="/data/images")
    assert task.inputs_seen[-1].get_path() == "/data/images"


def test_video_slot_rejected():
    logger.info("===== Test::video inputs are refused, also with a custom converter =====")
    wf = Workflow("video")
    task = _InputOnlyTask("video_task", CVideoIO())
    wf.add_task(task=task)
    wf.connect_tasks(wf.root(), task, [(0, 0)])
    wf._expose_outputs({task: []})
    toolkit = LlmToolkit()
    with pytest.raises(ValueError, match="video inputs are not supported"):
        toolkit.add_workflow(wf, name="x", description="d")
    with pytest.raises(ValueError, match="video inputs are not supported"):
        toolkit.add_workflow(wf, name="x", description="d", inputs={0: {"converter": lambda *args: None}})


def test_slots_use_original_types():
    logger.info("===== Test::slot types come from get_root_input_slots(), gap kept =====")
    toolkit = LlmToolkit()
    wf, (task_0, task_2) = _make_recorder_workflow(slots=(0, 2), types_=(IODataType.IMAGE, IODataType.IMAGE_BINARY))
    tool = toolkit.add_workflow(wf, name="types", description="d", input_policy=_POLICY)
    assert [str(wf.get_input(i).data_type) for i in range(3)] == [
        str(IODataTypeEx(t)) for t in (IODataType.IMAGE, IODataType.NONE, IODataType.IMAGE_BINARY)
    ]
    assert list(tool.parameters_schema()["properties"])[:2] == ["image_0", "image_2"]

    _invoke(toolkit, tool, image_0=_LENA, image_2=_LENA)
    assert task_0.runs[-1]["data_type"] == IODataTypeEx(IODataType.IMAGE)
    assert task_2.runs[-1]["data_type"] == IODataTypeEx(IODataType.IMAGE_BINARY)


def test_no_exposed_outputs_raises():
    logger.info("===== Test::a workflow without exposed output is refused =====")
    wf = Workflow("no_output")
    box = wf.add_task(name="ocv_box_filter")
    wf.connect_tasks(wf.root(), box, [(0, 0)])
    with pytest.raises(ValueError, match="exposed_outputs"):
        LlmToolkit().add_workflow(wf, name="x", description="d")


def test_description_lists_outputs():
    logger.info("===== Test::description and its Returns: suffix =====")
    toolkit = LlmToolkit()
    assert toolkit.add_workflow(_make_box_workflow(), name="a", description="Blur an image.").description == (
        "Blur an image.\nReturns: blurred image"
    )

    # Outputs without description: their data type
    wf, _ = _make_recorder_workflow(slots=(0, 1), types_=(IODataType.IMAGE, IODataType.IMAGE_BINARY))
    description = toolkit.add_workflow(wf, name="b", description="Two images.").description
    assert description == "Two images.\nReturns: image; binary image"

    # Workflow description as fallback
    wf = _make_box_workflow()
    wf.description = "From the workflow."
    assert toolkit.add_workflow(wf, name="c").description.startswith("From the workflow.\n")

    # No description at all: a generic one and a warning
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        description = toolkit.add_workflow(_make_box_workflow(), name="d").description
    assert description.startswith("Run the Ikomia workflow 'd'.")
    assert any(issubclass(w.category, UserWarning) and "no description" in str(w.message) for w in caught)


def test_get_schemas_three_formats():
    logger.info("===== Test::workflow tool schemas in the three API formats =====")
    toolkit = LlmToolkit()
    tool = toolkit.add_workflow(_make_box_workflow(), name="blur", description="Blur an image.")
    parameters = tool.parameters_schema()
    assert toolkit.get_schemas("responses") == [
        {"type": "function", "name": "blur", "description": tool.description, "parameters": parameters}
    ]
    assert toolkit.get_schemas("openai_chat_completions") == [
        {"type": "function", "function": {"name": "blur", "description": tool.description, "parameters": parameters}}
    ]
    assert toolkit.get_schemas("anthropic_messages") == [
        {"name": "blur", "description": tool.description, "input_schema": parameters}
    ]
    json.loads(toolkit.get_schemas_json())  # serializable


# -------------------- calls
def test_execute_workflow_tool():
    logger.info("===== Test::execute_tools runs a workflow tool =====")
    toolkit = LlmToolkit()
    toolkit.add_workflow(_make_box_workflow(), name="blur", description="d", input_policy=_POLICY)
    output = _execute(toolkit, _call("call_1", name="blur", k=9))
    assert _has_image(output)


def test_whole_video_forced_and_restored():
    logger.info("===== Test::WholeVideo is '0' during the run and restored after it =====")
    toolkit = LlmToolkit()
    wf, (task,) = _make_recorder_workflow()
    tool = toolkit.add_workflow(wf, name="video_mode", description="d", input_policy=_POLICY)
    wf.set_cfg_entry("WholeVideo", "1")
    seen = []
    run = wf.run

    def recording_run():
        seen.append(wf.get_config()["WholeVideo"])
        run()

    wf.run = recording_run
    _invoke(toolkit, tool, image=_LENA)
    assert seen == ["0"]
    assert wf.get_config()["WholeVideo"] == "1"

    task.fail = True
    with pytest.raises(RuntimeError):
        _invoke(toolkit, tool, image=_LENA)
    assert wf.get_config()["WholeVideo"] == "1"


def test_param_values_restored_after_call():
    logger.info("===== Test::parameters are restored after a call, also after an error =====")
    toolkit = LlmToolkit()
    wf, (task,) = _make_recorder_workflow(exposed_params={"count": {}, "mode": {}})
    tool = toolkit.add_workflow(wf, name="params", description="d", input_policy=_POLICY)

    _invoke(toolkit, tool, image=_LENA, count=7, mode="slow")
    assert task.runs[-1]["params"]["count"] == "7" and task.runs[-1]["params"]["mode"] == "slow"
    assert wf.get_workflow_parameters()["count"]["value"] == "3"
    assert wf.get_workflow_parameters()["mode"]["value"] == "fast"

    task.fail = True
    with pytest.raises(RuntimeError, match="recorder task failed"):
        _invoke(toolkit, tool, image=_LENA, count=8)
    assert wf.get_workflow_parameters()["count"]["value"] == "3"


def test_inputs_restored_after_call():
    logger.info("===== Test::inputs are restored after a call, also after an error =====")
    toolkit = LlmToolkit()
    wf, (task_0, task_1) = _make_recorder_workflow(slots=(0, 1))
    tool = toolkit.add_workflow(wf, name="inputs", description="d", inputs={1: {"required": False}},
                                input_policy=_POLICY)

    # An input set by the user on the workflow is back after the call
    user_input = CImageIO(IODataType.IMAGE, "", _LENA)
    wf.set_input(user_input, 0, True)
    _invoke(toolkit, tool, image_0=_LENA, image_1=_LENA)
    assert wf.get_input(0) is user_input
    assert not wf.get_input(1).is_data_available()

    task_0.fail = True
    with pytest.raises(RuntimeError):
        _invoke(toolkit, tool, image_0=_LENA)
    assert wf.get_input(0) is user_input
    task_0.fail = False

    # An optional slot not given doesn't receive the previous call's image
    _invoke(toolkit, tool, image_0=_LENA, image_1=_LENA)
    assert task_1.runs[-1]["has_data"]
    _invoke(toolkit, tool, image_0=_LENA)
    assert not task_1.runs[-1]["has_data"]


def test_param_encoding():
    logger.info("===== Test::parameter values are encoded in the style of the current value =====")
    encode = workflowtool._encode_param  # pylint: disable=protected-access
    assert encode(True, "1") == "1" and encode(False, "0") == "0"
    assert encode(True, "False") == "True" and encode(False, "true") == "False"
    assert encode(3.0, "5") == "3"
    assert encode(3.0, "0.5") == "3.0"
    assert encode(2.5, "5") == "2.5"
    assert encode([1, 2], "") == "[1, 2]" and encode({"a": 1}, "") == '{"a": 1}'
    assert encode("text", "x") == "text"

    # End to end: what the task receives
    toolkit = LlmToolkit()
    wf, (task,) = _make_recorder_workflow(exposed_params={"enabled": {}, "count": {}, "flag": {}})
    tool = toolkit.add_workflow(wf, name="encoding", description="d", params={"enabled": {"type": "boolean"}},
                                input_policy=_POLICY)
    _invoke(toolkit, tool, image=_LENA, enabled=False, count=4.0, flag=False)
    assert {k: task.runs[-1]["params"][k] for k in ("enabled", "count", "flag")} == {
        "enabled": "0", "count": "4", "flag": "False"
    }


def test_argument_errors():
    logger.info("===== Test::unknown and missing arguments =====")
    toolkit = LlmToolkit()
    tool = toolkit.add_workflow(_make_box_workflow(), name="blur", description="d", input_policy=_POLICY)
    with pytest.raises(LlmToolArgumentError, match="Valid arguments: image, k"):
        _invoke(toolkit, tool, image=_LENA, size=3)
    with pytest.raises(LlmToolArgumentError, match="Missing required argument"):
        _invoke(toolkit, tool, k=3)


def test_path_not_found_and_bad_scheme():
    logger.info("===== Test::file not found and refused schemes give an error output, workflow untouched =====")
    toolkit = LlmToolkit()
    wf, (task,) = _make_recorder_workflow(exposed_params={"count": {}})
    toolkit.add_workflow(wf, name="rec", description="d", input_policy=_POLICY)

    for value, message in [
        (os.path.join(_IMAGES_DIR, "missing.png"), "File not found"),
        ("file:///etc/passwd", "Unsupported scheme"),
        ("ftp://example.com/image.png", "Unsupported scheme"),
        ("data:image/png;base64,AAAA", "Unsupported scheme"),
    ]:
        output = _execute(toolkit, _call("call", name="rec", image=value, count=9))
        assert message in _text(output.output), (value, _text(output.output))

    assert not task.runs
    assert wf.get_workflow_parameters()["count"]["value"] == "3"
    assert not wf.get_input(0).is_data_available()


def test_local_path_policy():
    logger.info("===== Test::local paths are refused unless inside allowed_dirs =====")
    toolkit = LlmToolkit()
    with tempfile.TemporaryDirectory() as root:
        allowed = os.path.join(root, "allowed")
        outside = os.path.join(root, "outside")
        os.makedirs(allowed)
        os.makedirs(outside)
        inside_image = os.path.join(allowed, "lena.png")
        outside_image = os.path.join(outside, "lena.png")
        shutil.copy(_LENA, inside_image)
        shutil.copy(_LENA, outside_image)
        os.symlink(outside_image, os.path.join(allowed, "link.png"))

        # Default policy: no local path at all
        wf, _ = _make_recorder_workflow()
        tool = toolkit.add_workflow(wf, name="default", description="d")
        with pytest.raises(LlmToolArgumentError, match="Local paths are not allowed"):
            _invoke(toolkit, tool, image=inside_image)

        wf, (task,) = _make_recorder_workflow()
        tool = toolkit.add_workflow(wf, name="allowed", description="d",
                                    input_policy=LlmInputPolicy(allowed_dirs=(allowed,)))
        _invoke(toolkit, tool, image=inside_image)
        assert task.runs[-1]["has_data"]

        for value in (outside_image, os.path.join(allowed, "..", "outside", "lena.png"),
                      os.path.join(allowed, "link.png")):
            with pytest.raises(LlmToolArgumentError, match="outside the folders"):
                _invoke(toolkit, tool, image=value)

        # Same refusal whether the outside file exists or not: the model can't probe for files
        messages = []
        for value in (outside_image, os.path.join(outside, "missing.png")):
            with pytest.raises(LlmToolArgumentError) as error:
                _invoke(toolkit, tool, image=value)
            messages.append(str(error.value).replace(value, "<path>"))
        assert messages[0] == messages[1]
        assert len(task.runs) == 1


def test_unreadable_image():
    logger.info("===== Test::a file that is not an image gives an argument error =====")
    toolkit = LlmToolkit()
    with tempfile.TemporaryDirectory() as folder:
        for name, content in (("garbage.png", b"not an image"), ("notes.txt", b"hello")):
            with open(os.path.join(folder, name), "wb") as file:
                file.write(content)
        wf, (task,) = _make_recorder_workflow()
        tool = toolkit.add_workflow(wf, name="rec", description="d",
                                    input_policy=LlmInputPolicy(allowed_dirs=(folder,)))
        for name in ("garbage.png", "notes.txt"):
            with pytest.raises(LlmToolArgumentError, match="Could not read an image"):
                _invoke(toolkit, tool, image=os.path.join(folder, name))
        assert not task.runs


def test_url_policy():
    logger.info("===== Test::URL downloads: private hosts, redirects, size, timeout, temporary files =====")
    toolkit = LlmToolkit()
    private_ok = LlmInputPolicy(allow_private_urls=True)

    def tool_with(policy):
        wf, (task,) = _make_recorder_workflow()
        return toolkit.add_workflow(wf, name="url", description="d", input_policy=policy, replace=True), task

    with _http_server() as base, _temp_dir_for_downloads() as downloads:
        # Success through the local server, directly and after a redirect
        tool, task = tool_with(private_ok)
        _invoke(toolkit, tool, image=f"{base}/lena.png")
        _invoke(toolkit, tool, image=f"{base}/redirect")
        _invoke(toolkit, tool, image=f"{base}/nolength.png")
        assert [run["has_data"] for run in task.runs] == [True, True, True]

        # Private and local hosts refused by default
        tool, _ = tool_with(LlmInputPolicy())
        for url in (f"{base}/lena.png", "http://localhost/x.png", "http://169.254.169.254/latest/meta-data",
                    "http://10.0.0.1/x.png", "http://[::1]/x.png", "http://[::ffff:127.0.0.1]/x.png"):
            with pytest.raises(LlmToolArgumentError, match="private or local address"):
                _invoke(toolkit, tool, image=url)

        # URLs refused
        tool, _ = tool_with(LlmInputPolicy(allow_urls=False, allow_private_urls=True))
        with pytest.raises(LlmToolArgumentError, match="URLs are not allowed"):
            _invoke(toolkit, tool, image=f"{base}/lena.png")

        # Errors of the download itself
        cases = [
            (private_ok, "/missing.png", "HTTP status 404"),
            (private_ok, "/loop", "Too many redirects"),
            (LlmInputPolicy(allow_private_urls=True, max_download_bytes=1000), "/lena.png", "too large"),
            (LlmInputPolicy(allow_private_urls=True, max_download_bytes=1000), "/nolength.png", "too large"),
            (private_ok, "/garbage.png", "Could not read an image"),
        ]
        for policy, path, message in cases:
            tool, _ = tool_with(policy)
            with pytest.raises(LlmToolArgumentError, match=message):
                _invoke(toolkit, tool, image=base + path)

        # The timeout covers the whole download, even when the server sends bytes slowly
        tool, _ = tool_with(LlmInputPolicy(allow_private_urls=True, url_timeout=0.5))
        start = time.perf_counter()
        with pytest.raises(LlmToolArgumentError, match="timed out"):
            _invoke(toolkit, tool, image=f"{base}/slow")
        assert time.perf_counter() - start < 2.0

        # Every downloaded file was deleted, after successes and errors alike
        assert not os.listdir(downloads)

    # A redirect to a private host is refused, even from a public one. The address check is patched so that the
    # test server looks public; the redirect target (localhost) is resolved for real.
    real_getaddrinfo = socket.getaddrinfo

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "127.0.0.1":
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port))]
        return real_getaddrinfo(host, port, *args, **kwargs)

    fake_socket = types.SimpleNamespace(getaddrinfo=fake_getaddrinfo, gaierror=socket.gaierror,
                                        IPPROTO_TCP=socket.IPPROTO_TCP)
    with _http_server() as base:
        port = base.rsplit(":", 1)[1]
        with _http_server(redirect_to=f"http://localhost:{port}/lena.png") as redirecting:
            tool, task = tool_with(LlmInputPolicy())
            with mock.patch.object(workflowtool, "socket", fake_socket):
                _invoke(toolkit, tool, image=f"{base}/lena.png")  # the patched check lets it through
                with pytest.raises(LlmToolArgumentError, match="'localhost' is a private or local address"):
                    _invoke(toolkit, tool, image=f"{redirecting}/redirect")
            assert len(task.runs) == 1


def test_overlay_prepends_input_image():
    logger.info("===== Test::with overlay and no image output, results are drawn on the input image =====")

    def detection_workflow():
        wf = Workflow("detection")
        task = _DetectionTask("detection_task")
        wf.add_task(task=task)
        wf.connect_tasks(wf.root(), task, [(0, 0)])
        wf._expose_outputs({task: []})
        return wf

    def kinds(content):
        return [type(part).__name__ for part in content]

    toolkit = LlmToolkit()
    toolkit.add_workflow(detection_workflow(), name="plain", description="d", input_policy=_POLICY)
    toolkit.add_workflow(detection_workflow(), name="overlay", description="d", input_policy=_POLICY,
                         format_options={"overlay": True})

    plain = _execute(toolkit, _call("call_plain", name="plain"))
    assert kinds(plain.output) == ["LlmInputTextContent"]
    assert "person" in _text(plain.output)

    overlay = _execute(toolkit, _call("call_overlay", name="overlay"))
    assert kinds(overlay.output) == ["LlmInputImageContent", "LlmInputTextContent"]
    assert "person" in _text(overlay.output)

    # Overlay set on the toolkit applies too; a custom format_output wins over the tool's options
    from ikomia.dataprocess.io.llm import LlmFormatOptions  # pylint: disable=import-outside-toplevel
    overlay_toolkit = LlmToolkit(LlmFormatOptions(overlay=True))
    overlay_toolkit.add_workflow(detection_workflow(), name="plain", description="d", input_policy=_POLICY)
    assert kinds(_execute(overlay_toolkit, _call("c", name="plain")).output) == [
        "LlmInputImageContent", "LlmInputTextContent"
    ]
    context = LlmContextIO()
    context.add_item(_call("custom", name="overlay"))
    toolkit.execute_tools(context, format_output=lambda outputs: [LlmInputTextContent(text=f"{len(outputs)} outputs")])
    assert _text(_outputs(context)["custom"].output) == "2 outputs"  # input image added, own formatter used


def test_calls_are_serialized():
    logger.info("===== Test::calls on the same workflow never overlap =====")
    wf = Workflow("serialized")
    task = _ConcurrencyTask("concurrency_task")
    wf.add_task(task=task)
    wf.connect_tasks(wf.root(), task, [(0, 0)])
    wf._expose_outputs({task: []})
    toolkit = LlmToolkit()
    tool_a = toolkit.add_workflow(wf, name="tool_a", description="d", input_policy=_POLICY)
    tool_b = toolkit.add_workflow(wf, name="tool_b", description="d", input_policy=_POLICY)
    _ConcurrencyTask.max_active = 0
    errors = []

    def call_many(tool):
        try:
            for _ in range(4):
                _invoke(toolkit, tool, image=_LENA)
        except Exception as error:  # pylint: disable=broad-exception-caught
            errors.append(error)

    threads = [_start(call_many, tool) for tool in (tool_a, tool_a, tool_b, tool_b)]
    for thread in threads:
        _join(thread)

    assert not errors, errors
    assert _ConcurrencyTask.max_active == 1


def test_agent_loop_with_workflow_tool():
    logger.info("===== Test::agent loop calling a workflow tool end to end =====")
    toolkit = LlmToolkit()
    toolkit.add_workflow(_make_box_workflow(), name="blur", description="Blur an image.", input_policy=_POLICY)
    llm = FakeLlmWorkflow(_calls_then_answer(_call("call_1", name="blur", k=9)))
    loop = LlmAgentLoop(llm, toolkit=toolkit)

    for _ in loop.turn():
        pass
    context = loop.get_final_context()

    assert llm.run_count == 2
    assert _has_image(_outputs(context)["call_1"])
    answer = [item for item in context.get_items() if isinstance(item, LlmAssistantMessage)][-1]
    assert answer.content[0].text == "Done."


# -------------------- stop
def test_stop_agent_loop_during_workflow_tool():
    logger.info("===== Test::stop() stops a running workflow tool and cancels the next calls =====")
    toolkit = LlmToolkit()
    wf, slow, tool = _add_slow_tool(toolkit)
    llm = FakeLlmWorkflow(_calls_then_answer(_call("call_a", k=7), _call("call_b", k=9)))
    loop = LlmAgentLoop(llm, toolkit=toolkit)

    def stop_when_started():
        assert slow.started.wait(_TIMEOUT), "workflow tool did not start"
        loop.stop()

    stopper = _start(stop_when_started)
    start = time.perf_counter()
    for _ in loop.turn():
        pass
    context = loop.get_final_context()
    _join(stopper)

    assert time.perf_counter() - start < _TIMEOUT / 2, "the workflow tool run was not interrupted"
    assert slow.stopped_early, "the task never saw the stop request"
    assert slow.run_count == 1, "the call after the stop ran"
    assert llm.run_count == 1, "the LLM was called again after the stop"

    # Every call has an output, so that the context stays valid for the next turn
    outputs = _outputs(context)
    assert set(outputs) == {"call_a", "call_b"}
    assert _is_cancelled(outputs["call_a"]) and _is_cancelled(outputs["call_b"])

    # State restored, and the next call on the same tool runs normally
    assert wf.get_workflow_parameters()["k"]["value"] == "5"
    slow.reset()
    slow.release.set()
    content = tool.invoke({"image": _LENA}, toolkit.format_output, LlmToolCancellation())
    assert any(isinstance(part, LlmInputImageContent) for part in content)


def test_stop_while_waiting_for_run_lock():
    logger.info("===== Test::a call cancelled while waiting for run_lock doesn't stop the running call =====")
    toolkit = LlmToolkit()
    _, slow, tool = _add_slow_tool(toolkit)
    results = {}

    def run_first():
        results["first"] = tool.invoke({"image": _LENA}, toolkit.format_output, LlmToolCancellation())

    first = _start(run_first)
    assert slow.started.wait(_TIMEOUT), "first call did not start"

    # Second call on the same workflow: waits for run_lock, and is cancelled meanwhile
    cancellation = LlmToolCancellation()
    context = LlmContextIO()
    context.add_item(_call("call_waiting"))
    second = _start(toolkit.execute_tools, context, None, None, cancellation)
    time.sleep(0.2)  # let the second call block on run_lock
    cancellation.cancel()

    slow.release.set()
    _join(first)
    _join(second)

    assert not slow.stopped_early, "the running call was stopped by another call's cancellation"
    assert slow.run_count == 1, "the cancelled call ran"
    assert any(isinstance(part, LlmInputImageContent) for part in results["first"])
    assert _is_cancelled(_outputs(context)["call_waiting"])


def test_two_agent_loops_sharing_a_toolkit():
    logger.info("===== Test::stopping one agent loop doesn't stop the other one's workflow tool =====")
    toolkit = LlmToolkit()
    _, slow_a, _ = _add_slow_tool(toolkit, "slow_a")
    _, slow_b, _ = _add_slow_tool(toolkit, "slow_b")
    loop_a = LlmAgentLoop(FakeLlmWorkflow(_calls_then_answer(_call("call_a", name="slow_a"))), toolkit=toolkit)
    loop_b = LlmAgentLoop(FakeLlmWorkflow(_calls_then_answer(_call("call_b", name="slow_b"))), toolkit=toolkit)
    contexts = {}

    def run(key, loop):
        for _ in loop.turn():
            pass
        contexts[key] = loop.get_final_context()

    thread_a = _start(run, "a", loop_a)
    thread_b = _start(run, "b", loop_b)
    assert slow_a.started.wait(_TIMEOUT) and slow_b.started.wait(_TIMEOUT), "workflow tools did not start"

    loop_a.stop()
    _join(thread_a)
    assert thread_b.is_alive(), "loop B ended when loop A was stopped"
    slow_b.release.set()
    _join(thread_b)

    assert slow_a.stopped_early
    assert not slow_b.stopped_early, "loop B's workflow tool was stopped by loop A"
    assert _is_cancelled(_outputs(contexts["a"])["call_a"])
    output_b = _outputs(contexts["b"])["call_b"]
    assert _has_image(output_b) and not _is_cancelled(output_b)


def test_failing_run_is_not_cancelled():
    logger.info("===== Test::a failing run without cancellation gives an error output, not 'cancelled' =====")
    toolkit = LlmToolkit()
    wf, slow, _ = _add_slow_tool(toolkit)
    slow.fail = True
    context = LlmContextIO()
    context.add_item(_call("call_fail", k=7))

    toolkit.execute_tools(context)

    output = _outputs(context)["call_fail"]
    assert not _is_cancelled(output), "a failing run was reported as cancelled"
    assert any("slow task failed" in part.text for part in output.output if isinstance(part, LlmInputTextContent))
    assert wf.get_workflow_parameters()["k"]["value"] == "5"


def test_llm_workflow_tool():
    test_schema_inputs_from_root_edges()
    test_placeholder_inputs()
    test_input_lands_at_its_index()
    test_converter_must_not_append()
    test_schema_parameters_inferred()
    test_schema_param_overrides_and_hidden()
    test_schema_unknown_param_key_raises()
    test_name_validation()
    test_duplicate_name_raises_unless_replace()
    test_add_workflow_argument_errors()
    test_unsupported_input_type_raises()
    test_custom_input_converter()
    test_video_slot_rejected()
    test_slots_use_original_types()
    test_no_exposed_outputs_raises()
    test_description_lists_outputs()
    test_get_schemas_three_formats()
    test_execute_workflow_tool()
    test_whole_video_forced_and_restored()
    test_param_values_restored_after_call()
    test_inputs_restored_after_call()
    test_param_encoding()
    test_argument_errors()
    test_path_not_found_and_bad_scheme()
    test_local_path_policy()
    test_unreadable_image()
    test_url_policy()
    test_overlay_prepends_input_image()
    test_calls_are_serialized()
    test_agent_loop_with_workflow_tool()
    test_stop_agent_loop_during_workflow_tool()
    test_stop_while_waiting_for_run_lock()
    test_two_agent_loops_sharing_a_toolkit()
    test_failing_run_is_not_cancelled()
    logger.info("\n✅ All LlmWorkflowTool tests passed!")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--tests",
        type=str,
        default="all",
        help="List of tests to execute (comma-separated string, default=all)",
    )

    opt = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )

    test_llm_workflow_tool()
