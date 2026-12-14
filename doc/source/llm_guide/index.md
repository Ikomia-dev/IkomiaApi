# Using LLMs with workflows

```{toctree}
:hidden:

llm_context
llm_tools
llm_agents
llm_content
llm_algorithm
```

Ikomia workflows can run Large Language Models (LLMs) and Vision Language Models (VLMs), and computer vision workflows can become tools that an LLM calls. This guide explains the building blocks and how they fit together.

## The building blocks

| Block | Role | Page |
|---|---|---|
| {py:class}`~ikomia.dataprocess.io.llm.LlmContextIO` | the conversation: messages, tool calls and their results, as a workflow input and output | [Conversation context](llm_context) |
| LLM algorithm | a workflow task that sends the context to a model and appends its answer | [Writing an LLM algorithm](llm_algorithm) |
| {py:class}`~ikomia.dataprocess.llm.LlmToolkit` | Python functions and Ikomia workflows the model can call, with their JSON schemas | [Giving tools to an LLM](llm_tools) |
| {py:class}`~ikomia.dataprocess.llm.LlmAgentLoop` | runs the workflow, executes the tools the model asks for, and runs it again until the model answers | [Running an agent](llm_agents) |
| {py:func}`~ikomia.dataprocess.io.llm.to_llm_content` | turns workflow outputs (images, detections, OCR…) into content the model reads well | [Sending workflow outputs to an LLM](llm_content) |

The context follows the item format of the OpenAI Responses API (`message`, `function_call`, `function_call_output`, `reasoning`), so it maps directly to most providers and to OpenAI-compatible servers.

## How a turn works

```{mermaid}
sequenceDiagram
    participant App as Your code
    participant Agent as LlmAgentLoop
    participant WF as Workflow (LLM algorithm)
    participant Tools as LlmToolkit
    App->>WF: add a user message to the input context
    App->>Agent: turn()
    loop until the model answers without tool calls
        Agent->>WF: run
        WF-->>Agent: output context (answer or tool calls)
        Agent->>Tools: execute pending tool calls
        Tools-->>Agent: tool outputs, formatted with to_llm_content
        Agent->>WF: updated context becomes the input
    end
    Agent-->>App: final context
```

## A first agent

The example below gives a model one tool: a person detector built with an Ikomia workflow. The model decides when to call it, and the detections come back as an image with numbered boxes plus one line per person.

```python
from ikomia.dataprocess.io.llm import LlmContextIO, with_overlay
from ikomia.dataprocess.workflow import Workflow
from ikomia.utils import ik
from ikomia.dataprocess.llm import LlmAgentLoop, LlmToolkit

# 1. The tool: a detection workflow wrapped in a Python function
detector_wf = Workflow()
detector = detector_wf.add_task(ik.infer_yolo_v8(), auto_connect=True)

toolkit = LlmToolkit()


@toolkit.tool
def detect_people(url: str):
    """Detect the people in an image.

    Args:
        url: URL of the image.
    """
    detector_wf.run_on(url=url)
    return with_overlay(detector.get_input(0), detector.get_results())


# 2. The LLM workflow: context in, context out
llm_wf = Workflow()
llm_wf.add_input(LlmContextIO())
llm = llm_wf.add_task(name="my_llm_algorithm")  # an algorithm with an LlmContextIO input and output
llm_wf.connect_tasks(llm_wf.root(), llm)
llm_wf.add_output("context", llm_wf.get_task_id(llm), 0)

# 3. The conversation
context = llm_wf.get_input(0)
context.add_message("system", "You are a vision assistant. Use your tools to look at images.")
context.add_message("user", "How many people are in https://example.com/street.jpg?")

agent = LlmAgentLoop(llm_wf, toolkit)
for _ in agent.turn():
    pass

answer = agent.get_final_context().get_items()[-1]
print(answer.content[0].text)
```

`my_llm_algorithm` stands for the LLM algorithm you use: any task with an `LlmContextIO` input and output that follows the contract described in [Writing an LLM algorithm](llm_algorithm). The model also needs the tool schemas, `toolkit.get_schemas_json()`; how they reach it depends on the algorithm, usually through one of its parameters.

A workflow can also become a tool without a wrapper function: `toolkit.add_workflow(wf, description=...)` builds the tool arguments from the workflow inputs and exposed parameters, and returns its exposed outputs (see [Workflows as tools](llm_tools.md#workflows-as-tools)).

## Where to go next

- [Conversation context](llm_context): messages, images, saving a conversation, streaming the answer.
- [Giving tools to an LLM](llm_tools): how functions and workflows become tools, and how their results are sent back.
- [Running an agent](llm_agents): turns, multi-turn conversations, limits and cancellation.
- [Sending workflow outputs to an LLM](llm_content): the text and image formats, and how to customize them.
- [Writing an LLM algorithm](llm_algorithm): the contract an LLM task follows to work with the agent loop.
