# Running an agent

An agent is a model that can call tools until it has what it needs to answer. {py:class}`~ikomia.dataprocess.llm.LlmAgentLoop` runs this loop around a workflow:

1. run the workflow: the LLM algorithm reads the context and adds the model's answer;
2. if the answer holds tool calls, execute them with the toolkit and add their results to the context;
3. use the updated context as the workflow input, and run again;
4. stop when the model answers without calling a tool.

All of this is one **turn**: the answer to one user message.

## The LLM workflow

The loop needs a workflow whose input is the conversation context and whose output is the updated context:

```python
from ikomia.dataprocess.io.llm import LlmContextIO
from ikomia.dataprocess.workflow import Workflow

wf = Workflow()
wf.add_input(LlmContextIO())
llm = wf.add_task(name="my_llm_algorithm")
wf.connect_tasks(wf.root(), llm)
wf.add_output("context", wf.get_task_id(llm), 0)
```

`my_llm_algorithm` stands for your LLM algorithm (see [Writing an LLM algorithm](llm_algorithm)). The workflow can hold other tasks, for example to prepare the context or to post-process the answer.

By default the loop reads the context from workflow input 0 and the updated context from workflow output 0:

| Argument | Default | Use |
|---|---|---|
| `context_input_index` | `0` | index of the workflow input holding the context |
| `context_output_index` | `None` | index of the workflow output holding the updated context (`None`: output 0) |
| `context_output_task_id` | `None` | read the context from this task's outputs instead of the workflow outputs |
| `context_output_task_index` | `0` | output index of that task |
| `max_iterations` | `20` | maximum workflow runs (LLM calls) per turn |

## Running a turn

```python
from ikomia.dataprocess.llm import LlmAgentLoop

context = wf.get_input(0)
context.add_message("system", "You are a vision assistant.")
context.add_message("user", "How many people are in https://example.com/street.jpg?")

agent = LlmAgentLoop(wf, toolkit)
for outputs in agent.turn():
    pass  # one iteration per workflow run

final = agent.get_final_context()
```

`turn()` returns an iterator. Each iteration starts a workflow run in a background thread and yields the workflow outputs while it runs, which is the moment to read a streaming output (see [Streaming the answer](llm_context.md#streaming-the-answer)). Tools run between iterations.

`get_final_context()` finishes the turn if needed and returns a copy of the conversation, including the tool calls and their results:

```text
message                 user: How many people are in https://example.com/street.jpg?
function_call           detect_people {"url": "https://example.com/street.jpg"}
function_call_output    [image with numbered boxes] Object detection: 3 objects (person ×3)...
message                 assistant: There are 3 people in the image.
```

Without a toolkit (`LlmAgentLoop(wf)`), a turn is a single run: tool calls are left in the context.

## Multi-turn conversations

After a turn, the workflow input holds the whole conversation. Add the next user message to it and start a new turn:

```python
wf.get_input(0).add_message("user", "And how many of them wear a helmet?")
for _ in agent.turn():
    pass
```

To start over, empty the input context with `wf.get_input(0).reset()`, or replace it with a saved conversation (see [Saving and restoring a conversation](llm_context.md#saving-and-restoring-a-conversation)).

## Limits and errors

Errors are raised while iterating over the turn, or by `get_final_context()`:

| Exception | When |
|---|---|
| {py:class}`~ikomia.dataprocess.llm.LlmAgentLoopLimitError` | `max_iterations` LLM calls were made and the model still calls tools |
| {py:class}`~ikomia.dataprocess.llm.LlmEmptyResponseError` | a run added nothing to the context: running again would send the same request. Check the LLM algorithm (endpoint, connections, `start_response()`) |
| any exception of the workflow | raised by the LLM algorithm or another task |

Both loop errors derive from {py:class}`~ikomia.dataprocess.llm.LlmAgentLoopError` and carry the conversation at the time of the error in their `context` attribute.

```python
from ikomia.dataprocess.llm import LlmAgentLoopError

try:
    final = agent.get_final_context()
except LlmAgentLoopError as error:
    error.context.save("failed_conversation.json")
    raise
```

A tool that raises is not a loop error: the model receives the error message as the tool's result (see [Errors](llm_tools.md#errors)).

## Stopping a turn

`agent.stop()` can be called from another thread, for example from a "Stop" button:

- the running workflow is asked to stop, and no new LLM call is made;
- an answer that was complete is kept;
- a run that was interrupted is dropped, and so is an answer asking for tools that have not started yet, so the context stays valid for the next turn.

If the stop comes while tools run:

- a running workflow tool (see [Workflows as tools](llm_tools.md#workflows-as-tools)) is stopped, and the tool calls of the turn that have not started don't run;
- each of these calls gets a "cancelled" result, and the context is kept: on the next turn, the model knows which tools did not run;
- a function tool can't be interrupted: a running one finishes, and the next calls are cancelled.

The stop only applies to this agent: a toolkit shared by several agents keeps running the other agents' tools.

How fast the model stops depends on the LLM algorithm: it stops at once if the algorithm closes its connection when stopped, otherwise at the end of the current generation.

Leaving the `for` loop early (`break`) also stops the turn.
