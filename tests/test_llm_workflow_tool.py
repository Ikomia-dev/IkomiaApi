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

import argparse
import json
import logging
import os
import threading
import time

from ikomia.dataprocess import C2dImageTask
from ikomia.dataprocess.io.llm import (
    LlmContextIO,
    LlmFunctionCall,
    LlmFunctionCallOutput,
    LlmInputImageContent,
    LlmInputTextContent,
)
from ikomia.dataprocess.llm import LlmAgentLoop, LlmInputPolicy, LlmToolCancellation, LlmToolkit
from ikomia.dataprocess.workflow import Workflow
from test_llm_agent_loop import FakeLlmWorkflow

logger = logging.getLogger(__name__)

# Fail fast instead of hanging forever if cancellation regresses
_TIMEOUT = 10.0

_IMAGES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "images")
_LENA = os.path.join(_IMAGES_DIR, "Lena.png")
_POLICY = LlmInputPolicy(allowed_dirs=(_IMAGES_DIR,))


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
