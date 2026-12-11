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
The module `dataprocess.llm.agentloop` provides :py:class:`LlmAgentLoop`, which runs an LLM workflow and the tools
the model calls until the model answers.
"""

import logging
import threading
from collections.abc import Generator
from contextlib import AbstractContextManager

from ikomia.core import CWorkflowTaskIO  # pylint: disable=E0611
from ikomia.dataprocess.io.llm import LlmContextIO
from ikomia.dataprocess.llm.exceptions import LlmAgentLoopLimitError, LlmEmptyResponseError
from ikomia.dataprocess.llm.toolkit import LlmToolkit
from ikomia.dataprocess.llm.tools import LlmToolCancellation
from ikomia.dataprocess.workflow import Workflow

logger = logging.getLogger(__name__)


class LlmAgentLoop:  # pylint: disable=too-many-instance-attributes
    """
    Iterable session for agent workflow execution.

    Each turn runs the workflow (one LLM call) as many times as needed to resolve tool calls, up to
    ``max_iterations`` runs. A turn can be interrupted with :py:meth:`stop`, which also stops a running workflow tool
    and cancels the tool calls of the turn that have not run yet.
    """

    DEFAULT_MAX_ITERATIONS = 20

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        workflow: Workflow,
        toolkit: LlmToolkit | None = None,
        context_input_index: int = 0,
        context_output_index: int | None = None,
        context_output_task_id: int | None = None,
        context_output_task_index: int = 0,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
    ):
        """
        Args:
            workflow (Workflow): workflow running the LLM.
            toolkit (LlmToolkit | None): tools available to the LLM (optional).
            context_input_index (int): index of the workflow input holding the conversation context.
            context_output_index (int | None): index of the workflow output holding the updated context.
            context_output_task_id (int | None): id of the task whose output holds the updated context.
            context_output_task_index (int): output index of this task.
            max_iterations (int): maximum number of workflow runs (LLM calls) per turn, default 20.
                When reached, :py:class:`LlmAgentLoopLimitError` is raised.
        """
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1.")

        self.workflow = workflow
        self.toolkit = toolkit
        self.context_input_index = context_input_index
        self.context_output_index = context_output_index
        self.context_output_task_id = context_output_task_id
        self.context_output_task_index = context_output_task_index
        self.max_iterations = max_iterations

        self._input_context: LlmContextIO = workflow.get_input(context_input_index)
        self._final_context: LlmContextIO | None = None
        self._thread_manager: AbstractContextManager | None = None
        self._turn_iterator: (
            Generator[tuple[CWorkflowTaskIO, ...], None, None] | None
        ) = None
        self._stop_event = threading.Event()
        # Cancellation scope of the tool calls of the current turn (a new one per turn)
        self._cancellation = LlmToolCancellation()
        # Protects _is_workflow_running so that stop() only calls CWorkflow.stop() while a run is in progress. The stop
        # flag is cleared at the start of the next run, so a stop between two runs would be lost anyway.
        self._run_lock = threading.Lock()
        self._is_workflow_running = False

    def _start_workflow_thread(self):
        with self._run_lock:
            self._thread_manager = self.workflow.run_in_thread()
            # Entered here and exited in wait_workflow_end(), across the yield of _start_turn()
            self._thread_manager.__enter__()  # pylint: disable=unnecessary-dunder-call
            self._is_workflow_running = True

    def wait_workflow_end(self) -> bool:
        """
        Block until the current workflow execution ends.

        Returns:
            bool: True if the run completed, False if it was interrupted by :py:meth:`stop`.
        """
        if self._thread_manager is None:
            return True

        thread_manager = self._thread_manager
        self._thread_manager = None
        try:
            thread_manager.__exit__(None, None, None)
        except Exception as e:
            if self._stop_event.is_set():
                logger.debug("Workflow run interrupted by stop request: %s", e)
                return False
            raise
        finally:
            with self._run_lock:
                self._is_workflow_running = False

        return True

    def stop(self):
        """
        Request the current turn to stop. Can be called from another thread.

        The running workflow is asked to stop (tasks are interrupted by
        :py:meth:`~ikomia.core.pycore.CWorkflowTask.stop` if they support it, otherwise the workflow stops after
        the running task) and no new LLM call is made. The result of the current run is kept only if it completed
        and has no tool call left to execute, so that the context stays valid for the next turn.

        Tool calls being executed are cancelled: a running workflow tool is stopped, the calls not started yet are not
        run, and each of them gets a "cancelled" output. The context is kept, so that the model knows on the next turn
        which tools did not run. Function tools can't be interrupted: a running one finishes.
        """
        self._stop_event.set()
        self._cancellation.cancel()
        with self._run_lock:
            if self._is_workflow_running:
                self.workflow.stop()

    @staticmethod
    def _copy_context(context: LlmContextIO) -> LlmContextIO:
        snapshot = LlmContextIO()
        snapshot.reset(context)
        return snapshot

    def _get_turn_context(self) -> LlmContextIO:
        match self.context_output_index, self.context_output_task_id:
            # No output index and no task id (default): use the first output
            case None, None:
                return self.workflow.get_output(0)
            # No output index, but task id: use the output of the task (default to 0)
            case None, task_id:
                return self.workflow.get_task(task_id).get_output(
                    self.context_output_task_index
                )
            # Output index: use the output at the given index
            case index, _:
                return self.workflow.get_output(index)

    def _get_turn_outputs(self) -> tuple[CWorkflowTaskIO, ...]:
        if self.context_output_task_id is not None:
            return tuple(
                self.workflow.get_task(self.context_output_task_id).get_outputs()
            )

        return tuple(self.workflow.get_outputs())

    def _start_turn(self) -> Generator[tuple[CWorkflowTaskIO, ...], None, None]:
        has_tools = self.toolkit is not None
        is_agent_turn = True
        iteration = 0

        while is_agent_turn and not self._stop_event.is_set():
            iteration += 1
            try:
                self._start_workflow_thread()
                yield self._get_turn_outputs()
            except GeneratorExit:
                # The caller left the iteration early: don't wait for the full LLM call to finish
                self.stop()
                raise
            finally:
                is_run_completed = self.wait_workflow_end()

            if not is_run_completed:
                # Interrupted run: its outputs are partial, keep the previous context
                break

            turn_context = self._get_turn_context()
            has_generated_response_items = len(turn_context.get_response_items()) > 0
            has_pending_tool_calls = len(turn_context.get_pending_function_calls()) > 0
            needs_tool_execution = has_tools and has_pending_tool_calls

            if self._stop_event.is_set():
                # Keep a completed answer, but not unanswered tool calls
                if has_generated_response_items and not needs_tool_execution:
                    self._input_context.reset(turn_context)
                break

            if not has_generated_response_items:
                # Running again would send exactly the same request
                raise LlmEmptyResponseError(
                    "The workflow run produced no LLM response item: check the LLM task "
                    "(endpoint errors, connections, start_response() call).",
                    self._copy_context(self._input_context),
                )

            if needs_tool_execution:
                turn_context = self.toolkit.execute_tools(turn_context, cancellation=self._cancellation)

            self._input_context.reset(turn_context)
            is_agent_turn = needs_tool_execution

            if is_agent_turn and iteration >= self.max_iterations:
                raise LlmAgentLoopLimitError(
                    f"Agent turn stopped after {self.max_iterations} LLM calls "
                    "with tool calls still pending (max_iterations reached).",
                    self._copy_context(self._input_context),
                )

        self._final_context = self._copy_context(self._input_context)

    def turn(self):
        """
        Start a new agent turn.

        Raises (while iterating):
            LlmAgentLoopLimitError: ``max_iterations`` LLM calls were made and tool calls are still pending.
            LlmEmptyResponseError: a workflow run produced no LLM response item.
        """
        self._input_context = self.workflow.get_input(self.context_input_index)
        self._final_context = None
        self._stop_event.clear()
        self._cancellation = LlmToolCancellation()
        self._turn_iterator = self._start_turn()
        return self._turn_iterator

    def get_final_context(self) -> LlmContextIO:
        """
        Retrieve final context after the last turn.
        """
        if self._turn_iterator is None:
            raise ValueError("No turn iterator started")

        for _ in self._turn_iterator:
            pass

        if self._final_context is None:
            self._final_context = self._copy_context(self._input_context)

        return self._copy_context(self._final_context)
