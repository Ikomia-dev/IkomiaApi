# Writing an LLM algorithm

An LLM algorithm is a workflow task that sends the conversation to a model and adds the model's answer to it. Any task that follows the contract below works with {py:class}`~ikomia.dataprocess.llm.LlmAgentLoop`, whatever the provider: a cloud API, an OpenAI-compatible server (vLLM, Ollama, Ikomia SCALE…) or a model running in the task itself.

This page covers what is specific to LLM tasks. For the general structure of an algorithm (parameters, factory, widget), see [Create and integrate your algorithm in workflows](../integration/index).

## The contract

**Inputs and outputs**

| | I/O | Content |
|---|---|---|
| input 0 | {py:class}`~ikomia.dataprocess.io.llm.LlmContextIO` | the conversation |
| output 0 | {py:class}`~ikomia.dataprocess.io.llm.LlmContextIO` | the conversation followed by the model's answer |
| output 1 (optional) | {py:class}`~ikomia.dataprocess.io.llm.LlmStreamingResponseIO` | the answer as it is generated |

**In `run()`**

1. Copy the input context to the output: `output.reset(input)`.
2. Call `output.start_response()`: the items added after this call are the answer. The agent loop uses them to tell an answer from an empty run.
3. Send the items to the model, with the tool schemas, and add the items it returns: assistant messages, function calls, reasoning.
4. If there is a streaming output, feed it events while generating, and close it in a `finally` block so that readers never wait for nothing.

The task does not execute tools: the agent loop does, then runs the workflow again with the tool results in the context.

## Skeleton

The task below follows the contract. `call_model` stands for the provider call: it receives the conversation items as dictionaries in the Responses API format and returns the answer items in the same format.

```python
import json

from ikomia import core
from ikomia.dataprocess.io.llm import LlmBaseItem, LlmContextIO, LlmOutputTextDeltaEvent, LlmStreamingResponseIO


class MyLlm(core.CWorkflowTask):

    def __init__(self, name, param):
        core.CWorkflowTask.__init__(self, name)
        self.add_input(LlmContextIO())
        self.add_output(LlmContextIO())
        self.add_output(LlmStreamingResponseIO())
        self.set_param_object(param)  # holds the model name, the tool schemas...

    def run(self):
        self.begin_task_run()
        context_in = self.get_input(0)
        context_out = self.get_output(0)
        stream = self.get_output(1)
        stream.clear_data()

        try:
            context_out.reset(context_in)
            context_out.start_response()

            items = json.loads(context_in.to_json())
            tools = json.loads(self.get_param_object().tools or "[]")

            def on_text(item_id: str, delta: str):
                stream.feed_event(LlmOutputTextDeltaEvent(output_index=0, item_id=item_id, content_index=0, delta=delta))

            for raw_item in call_model(items, tools, on_text):
                context_out.add_item(LlmBaseItem.from_dict(raw_item))
        finally:
            stream.close()

        self.end_task_run()
```

- `LlmBaseItem.from_dict` keeps every field of the provider's items, so they go back unchanged in the next request. Reading the context with `get_items()` turns them into the typed classes (`LlmAssistantMessage`, `LlmFunctionCall`…).
- The tool schemas come from the application, `toolkit.get_schemas_json()`. A string parameter is the simplest way to receive them.

With the OpenAI Python SDK and an OpenAI-compatible server supporting the Responses API, `call_model` could look like this (streaming left out):

```python
from openai import OpenAI

client = OpenAI(base_url="https://my-server/v1", api_key="...")


def call_model(items, tools, on_text):
    response = client.responses.create(model="my-model", input=items, tools=tools)
    return [item.model_dump(exclude_none=True) for item in response.output]
```

For a provider with another format (Chat Completions, Anthropic Messages…), convert the items both ways in `call_model`, and get the schemas in that format: `toolkit.get_schemas_json("openai_chat_completions")` or `"anthropic_messages"`.

## Supporting stop requests

{py:meth}`LlmAgentLoop.stop <ikomia.dataprocess.llm.LlmAgentLoop.stop>` calls the workflow's `stop()`, which calls the running task's `stop()`. By default it only sets a flag, so the generation goes on to the end. Two ways to stop sooner:

- check `self.is_stopped()` between chunks of a streamed response, and leave the loop when it returns `True`;
- override `stop()` to close the open HTTP response, so that the provider stops generating at once:

```python
def stop(self):
    super().stop()
    if self._response is not None:
        self._response.close()
```

Either way, close the streaming output and return normally: the agent loop drops the partial answer.

## Testing without a model

A task that returns scripted answers lets you test tools and agent loops offline, as in the example below: it asks for a tool on the first run, then answers with the tool's result.

```python
from ikomia.dataprocess.io.llm import LlmFunctionCall


class ScriptedLlm(core.CWorkflowTask):

    def __init__(self, name="scripted_llm", param=None):
        core.CWorkflowTask.__init__(self, name)
        self.add_input(LlmContextIO())
        self.add_output(LlmContextIO())

    def run(self):
        self.begin_task_run()
        context = self.get_output(0)
        context.reset(self.get_input(0))
        context.start_response()

        results = [item for item in context.get_items() if item.type == "function_call_output"]
        if not results:
            context.add_item(LlmFunctionCall(call_id="call_1", name="count_people", arguments='{"url": "img.jpg"}'))
        else:
            context.add_message("assistant", f"The tool returned: {results[-1].output[0].text}")
        self.end_task_run()
```

Add it with `wf.add_task(ScriptedLlm())` in place of the real algorithm.
