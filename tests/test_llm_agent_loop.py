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
import contextlib
import json
import logging
import threading
import time
from typing import Callable

from ikomia.dataprocess.io.llm import (
    LlmAssistantMessage,
    LlmContextIO,
    LlmFunctionCall,
    LlmFunctionCallOutput,
)
from ikomia.dataprocess.llm import LlmAgentLoop, LlmToolkit
from ikomia.dataprocess.llm.exceptions import (
    LlmAgentLoopError,
    LlmAgentLoopLimitError,
    LlmEmptyResponseError,
    LlmError,
)

logger = logging.getLogger(__name__)

# Fail fast instead of hanging forever if the loop regresses
_TIMEOUT = 5.0


class FakeLlmWorkflow:
    """
    Minimal stand-in for Workflow, as used by LlmAgentLoop.
    Each run copies the input context to the output and lets `responder` append the LLM response.
    """

    def __init__(self, responder: Callable[["FakeLlmWorkflow", LlmContextIO, int], None]):
        self.responder = responder
        self.input = LlmContextIO()
        self.input.add_message("user", "Hello")
        self.output = LlmContextIO()
        self.run_count = 0
        self.stop_count = 0
        self.stopped = threading.Event()
        self.run_started = threading.Event()

    def get_input(self, index: int) -> LlmContextIO:
        return self.input

    def get_output(self, index: int) -> LlmContextIO:
        return self.output

    def get_outputs(self) -> list:
        return [self.output]

    def stop(self):
        self.stop_count += 1
        self.stopped.set()

    @contextlib.contextmanager
    def run_in_thread(self):
        # Same contract as Workflow.run_in_thread: join on exit, re-raise the run exception
        thread_exc = None
        index = self.run_count
        self.run_count += 1

        def _run():
            nonlocal thread_exc
            try:
                self.output.reset(self.input)
                self.output.start_response()
                self.run_started.set()
                self.responder(self, self.output, index)
            except BaseException as exc:
                thread_exc = exc

        thread = threading.Thread(target=_run)
        thread.start()
        try:
            yield
        finally:
            thread.join(_TIMEOUT)
            assert not thread.is_alive(), "Fake workflow run did not end"

        if thread_exc is not None:
            raise thread_exc


def _make_toolkit() -> LlmToolkit:
    toolkit = LlmToolkit()

    @toolkit.tool
    def add(a: int, b: int) -> int:
        """Add two integers."""
        return a + b

    return toolkit


def _tool_call(index: int) -> LlmFunctionCall:
    return LlmFunctionCall(
        call_id=f"call_{index}", name="add", arguments=json.dumps({"a": index, "b": 1})
    )


def always_tool_call(wf, context, index):
    context.add_item(_tool_call(index))


def tool_call_then_answer(wf, context, index):
    if index == 0:
        context.add_item(_tool_call(index))
    else:
        context.add_message("assistant", "The answer is 1")


def answer(wf, context, index):
    context.add_message("assistant", "Hi!")


def empty_response(wf, context, index):
    pass


def blocking_until_stopped(wf, context, index):
    # Simulates a long LLM call that aborts when the workflow is stopped
    if not wf.stopped.wait(_TIMEOUT):
        raise AssertionError("Workflow was never stopped")
    context.add_message("assistant", "partial...")
    raise RuntimeError("Stop workflow requested")


def _run_turn(loop: LlmAgentLoop, on_outputs: Callable | None = None) -> LlmContextIO:
    for outputs in loop.turn():
        if on_outputs:
            on_outputs(outputs)
    return loop.get_final_context()


def _items_of(context: LlmContextIO, cls) -> list:
    return [item for item in context.get_items() if isinstance(item, cls)]


def test_tool_call_then_answer():
    logger.info("===== Test::tool call then answer ends the turn =====")
    wf = FakeLlmWorkflow(tool_call_then_answer)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    context = _run_turn(loop)

    assert wf.run_count == 2
    assert len(_items_of(context, LlmFunctionCallOutput)) == 1
    assert _items_of(context, LlmAssistantMessage)[-1].content[0].text == "The answer is 1"


def test_default_limit_is_20():
    logger.info("===== Test::endless tool calls stop at 20 LLM calls =====")
    wf = FakeLlmWorkflow(always_tool_call)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())
    assert loop.max_iterations == 20

    try:
        _run_turn(loop)
        raise AssertionError("LlmAgentLoopLimitError expected")
    except LlmAgentLoopLimitError as e:
        assert isinstance(e, LlmAgentLoopError)
        assert isinstance(e, LlmError)
        assert isinstance(e, RuntimeError)
        assert wf.run_count == 20
        # The error carries the context reached, with every tool call answered
        assert len(_items_of(e.context, LlmFunctionCallOutput)) == 20
        assert e.context.get_pending_function_calls() == []

    # The final context is still available after the error
    assert len(_items_of(loop.get_final_context(), LlmFunctionCall)) == 20


def test_custom_limit():
    logger.info("===== Test::custom max_iterations =====")
    wf = FakeLlmWorkflow(always_tool_call)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit(), max_iterations=3)

    try:
        _run_turn(loop)
        raise AssertionError("LlmAgentLoopLimitError expected")
    except LlmAgentLoopLimitError:
        assert wf.run_count == 3


def test_limit_not_raised_when_last_call_answers():
    logger.info("===== Test::answer on the last allowed call is accepted =====")
    wf = FakeLlmWorkflow(tool_call_then_answer)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit(), max_iterations=2)

    context = _run_turn(loop)

    assert wf.run_count == 2
    assert _items_of(context, LlmAssistantMessage)[-1].content[0].text == "The answer is 1"


def test_invalid_limit():
    logger.info("===== Test::max_iterations must be >= 1 =====")
    try:
        LlmAgentLoop(FakeLlmWorkflow(answer), max_iterations=0)
        raise AssertionError("ValueError expected")
    except ValueError:
        pass


def test_empty_response_raises():
    logger.info("===== Test::empty response is not retried =====")
    wf = FakeLlmWorkflow(empty_response)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    try:
        _run_turn(loop)
        raise AssertionError("LlmEmptyResponseError expected")
    except LlmEmptyResponseError as e:
        assert wf.run_count == 1
        assert len(e.context.get_items()) == 1  # only the user message


def test_without_toolkit_tool_calls_end_turn():
    logger.info("===== Test::without toolkit, tool calls are returned to the caller =====")
    wf = FakeLlmWorkflow(always_tool_call)
    loop = LlmAgentLoop(wf)

    context = _run_turn(loop)

    assert wf.run_count == 1
    assert len(context.get_pending_function_calls()) == 1


def test_stop_from_another_thread():
    logger.info("===== Test::stop() from another thread interrupts the running call =====")
    wf = FakeLlmWorkflow(blocking_until_stopped)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    def _stop_later():
        wf.run_started.wait(_TIMEOUT)
        time.sleep(0.05)
        loop.stop()

    stopper = threading.Thread(target=_stop_later)
    stopper.start()
    start = time.monotonic()
    context = _run_turn(loop)
    stopper.join()

    assert time.monotonic() - start < _TIMEOUT
    assert wf.run_count == 1
    assert wf.stop_count == 1
    # The interrupted run is discarded: no partial assistant message
    assert _items_of(context, LlmAssistantMessage) == []
    assert len(context.get_items()) == 1


def test_close_stops_running_call():
    logger.info("===== Test::closing the turn iterator stops the running call =====")
    wf = FakeLlmWorkflow(blocking_until_stopped)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    # Note: a plain `break` only suspends the turn (LlmAgentLoop keeps a reference to the
    # iterator so that get_final_context() can resume it). Closing it abandons the turn.
    start = time.monotonic()
    turn = loop.turn()
    next(turn)
    turn.close()

    assert time.monotonic() - start < _TIMEOUT
    assert wf.stop_count == 1
    assert _items_of(loop.get_final_context(), LlmAssistantMessage) == []


def test_stop_keeps_completed_answer():
    logger.info("===== Test::stop() after a completed answer keeps it =====")
    wf = FakeLlmWorkflow(answer)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    context = _run_turn(loop, on_outputs=lambda _: loop.stop())

    assert wf.run_count == 1
    assert _items_of(context, LlmAssistantMessage)[-1].content[0].text == "Hi!"


def test_stop_discards_unanswered_tool_calls():
    logger.info("===== Test::stop() does not keep tool calls it won't execute =====")
    wf = FakeLlmWorkflow(always_tool_call)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    context = _run_turn(loop, on_outputs=lambda _: loop.stop())

    assert wf.run_count == 1
    assert context.get_pending_function_calls() == []
    assert _items_of(context, LlmFunctionCall) == []


def test_stop_when_idle_does_not_stop_workflow():
    logger.info("===== Test::stop() between turns doesn't touch the workflow =====")
    wf = FakeLlmWorkflow(answer)
    loop = LlmAgentLoop(wf, toolkit=_make_toolkit())

    # CWorkflow.stop() while idle would cancel the next run (flag not reset by run())
    loop.stop()
    assert wf.stop_count == 0

    # A new turn clears the stop request
    context = _run_turn(loop)
    assert wf.run_count == 1
    assert _items_of(context, LlmAssistantMessage)[-1].content[0].text == "Hi!"


def test_llm_agent_loop():
    test_tool_call_then_answer()
    test_default_limit_is_20()
    test_custom_limit()
    test_limit_not_raised_when_last_call_answers()
    test_invalid_limit()
    test_empty_response_raises()
    test_without_toolkit_tool_calls_end_turn()
    test_stop_from_another_thread()
    test_close_stops_running_call()
    test_stop_keeps_completed_answer()
    test_stop_discards_unanswered_tool_calls()
    test_stop_when_idle_does_not_stop_workflow()
    logger.info("\n✅ All LlmAgentLoop tests passed!")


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

    test_llm_agent_loop()
