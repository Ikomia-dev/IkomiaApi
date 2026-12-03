# Conversation context

A conversation with a model is a list of **items**: messages, tool calls, tool results and reasoning. {py:class}`~ikomia.dataprocess.io.llm.LlmContextIO` stores this list as a workflow I/O, so a conversation can flow between tasks like an image or a detection result.

Items follow the format of the OpenAI Responses API.

| Item | `type` | Created by |
|---|---|---|
| {py:class}`~ikomia.dataprocess.io.llm.LlmSystemMessage` | `message`, role `system` | you: instructions for the model |
| {py:class}`~ikomia.dataprocess.io.llm.LlmUserMessage` | `message`, role `user` | you: text and images |
| {py:class}`~ikomia.dataprocess.io.llm.LlmAssistantMessage` | `message`, role `assistant` | the model's answer |
| {py:class}`~ikomia.dataprocess.io.llm.LlmFunctionCall` | `function_call` | the model, to call a tool |
| {py:class}`~ikomia.dataprocess.io.llm.LlmFunctionCallOutput` | `function_call_output` | the toolkit: the tool's result |
| {py:class}`~ikomia.dataprocess.io.llm.LlmReasoningItem` | `reasoning` | reasoning models |

Fields a provider adds that these classes don't know are kept in `extras` and written back unchanged, so a context can go back to the provider without losing anything.

## Adding messages

```python
from ikomia.dataprocess.io.llm import LlmContextIO

context = LlmContextIO()
context.add_message("system", "You are a vision assistant.")
context.add_message("user", "Describe the image.")
```

In an LLM workflow, the context is the workflow's input: add messages to `wf.get_input(0)` before running it.

### Messages with images

A user message holds a list of content parts. {py:func}`~ikomia.dataprocess.io.llm.to_llm_content` builds them from text, images and workflow outputs. Images are downscaled and encoded as JPEG data URLs (see [Sending workflow outputs to an LLM](llm_content)).

```python
from ikomia.dataprocess.io.llm import LlmUserMessage, to_llm_content

context.add_item(LlmUserMessage(content=to_llm_content(["What is in this image?", img_io])))
```

The same works with detection results, OCR results or an image with numbered results drawn on it:

```python
context.add_item(LlmUserMessage(content=to_llm_content(
    ["Which of these objects is the closest to the camera?", with_overlay(img_io, det_io)]
)))
```

## Reading the context

```python
for item in context.get_items():
    print(item.type, item.to_dict())
```

- `get_items()` returns every item, as the classes above (unknown item types as `LlmBaseItem`).
- `get_response_items()` returns only the items the last run added: the LLM algorithm marks where its answer starts with `start_response()`.
- `get_pending_function_calls()` returns the tool calls that have no result yet.

The text of an assistant message is in its content parts:

```python
last = context.get_items()[-1]
if last.type == "message" and last.role == "assistant":
    print("".join(part.text for part in last.content))
```

## Saving and restoring a conversation

```python
context.save("conversation.json")

restored = LlmContextIO()
restored.load("conversation.json")
```

`to_json()` and `from_json()` do the same with strings. The JSON is the list of items in the Responses API format.

To copy a context, use `reset`: `copy.reset(context)` replaces the items of `copy` with a deep copy of those of `context`. `reset()` without argument empties it.

## Streaming the answer

LLM algorithms can also write the answer as it is generated to an {py:class}`~ikomia.dataprocess.io.llm.LlmStreamingResponseIO` output. It carries events in the Responses API streaming format, as newline-delimited JSON.

The workflow runs in a background thread during a turn of the agent loop, so you can read the stream while the model writes:

```python
agent = LlmAgentLoop(wf, toolkit)
for context, stream in agent.turn():  # one iteration per LLM call: the workflow outputs
    for text in stream.stream_text():
        print(text, end="", flush=True)
```

- `stream_text()` yields the answer's text pieces.
- `stream_events()` yields every event: text, reasoning, tool call arguments, new output items.
- Both stop when the algorithm closes the stream, or silently when no piece arrives for `timeout` seconds (60 by default).

Runs where the model only calls tools produce no text.
