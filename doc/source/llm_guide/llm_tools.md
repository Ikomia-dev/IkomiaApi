# Giving tools to an LLM

A tool is a Python function the model can ask to call. {py:class}`~ikomia.dataprocess.llm.LlmToolkit` keeps the functions, describes them to the model as JSON schemas, runs the calls the model makes and sends the results back.

## Declaring tools

Decorate functions with `@toolkit.tool`. The function name, its docstring and its type annotations make the schema, so write them for the model:

```python
from ikomia.dataprocess.llm import LlmToolkit

toolkit = LlmToolkit()


@toolkit.tool
def count_people(url: str, min_confidence: float = 0.5) -> dict:
    """Count the people in an image.

    Args:
        url: URL of the image.
        min_confidence: minimum detection confidence, from 0 to 1.
    """
    ...
```

- **Description**: the docstring up to its first section (`Args:`, `Returns:`…).
- **Parameters**: one per argument, with the description from `Args:` (Google style) or `:param name:` (reST style).
- **Types**: `str`, `int`, `float`, `bool`, `list[...]`, `tuple`, `set`, `dict[str, ...]`, `None` and unions (`int | None`). Other annotations give a parameter without type.
- **Required**: arguments without default value. A default value is written to the schema.

`toolkit.get_schemas()` returns the schemas, `toolkit.get_schemas_json()` the same as a JSON string. Choose the format of your provider:

| `format` | For |
|---|---|
| `"responses"` (default) | OpenAI Responses API and compatible servers |
| `"openai_chat_completions"` | OpenAI Chat Completions API and compatible servers |
| `"anthropic_messages"` | Anthropic Messages API |

For the function above, `get_schemas_json()` gives:

```json
[
  {
    "type": "function",
    "name": "count_people",
    "description": "Count the people in an image.",
    "parameters": {
      "type": "object",
      "properties": {
        "url": {"type": "string", "description": "URL of the image."},
        "min_confidence": {"type": "number", "description": "minimum detection confidence, from 0 to 1.", "default": 0.5}
      },
      "required": ["url"]
    }
  }
]
```

The LLM algorithm must send these schemas to the model, usually through one of its parameters.

## Workflows as tools

A tool can run any Ikomia workflow and return its outputs directly: the toolkit formats them for the model.

```python
from ikomia.dataprocess.io.llm import with_overlay
from ikomia.dataprocess.workflow import Workflow
from ikomia.utils import ik

detection_wf = Workflow()
detector = detection_wf.add_task(ik.infer_yolo_v8(), auto_connect=True)


@toolkit.tool
def detect_objects(url: str):
    """Detect objects in an image (80 everyday categories: person, car, dog, laptop...).

    Args:
        url: URL of the image.
    """
    detection_wf.run_on(url=url)
    return with_overlay(detector.get_input(0), detector.get_results())
```

Return values are formatted by {py:func}`~ikomia.dataprocess.io.llm.to_llm_content`:

- workflow outputs (images, detections, segmentation, keypoints, OCR) use their compact formats, with numbered objects;
- `with_overlay(image, results)` sends the image with the numbered results drawn on it, then their text;
- lists are formatted item by item, so a tool can return `["3 people found", image_io, det_io]`;
- strings are sent as is, other values as compact JSON.

See [Sending workflow outputs to an LLM](llm_content) for the formats and options.

A tool runs in the thread that runs the agent loop, one call at a time. A workflow used by a tool is not run concurrently.

## Formatting options

Options and formatters can be set for one toolkit, without changing the others. Formatter overrides are stored in `toolkit.format_options.formatters`:

```python
from ikomia.dataprocess import CObjectDetectionIO
from ikomia.dataprocess.io.llm import LlmFormatOptions, LlmInputTextContent

toolkit = LlmToolkit(format_options=LlmFormatOptions(image_max_side=1024, max_objects=20))


@toolkit.formatter(CObjectDetectionIO)
def labels_only(io, options):
    labels = sorted({o.label for o in io.get_objects()})
    return [LlmInputTextContent(text="Objects: " + ", ".join(labels))]
```

`toolkit.format_output(value)` shows what a return value becomes.

## Errors

When a tool raises an exception, the model receives its message as the tool's result, and can try again or explain the problem. A call to a tool that doesn't exist gets an error listing the available tools.

To change these outputs, pass your own functions to `execute_tools`:

```python
toolkit.execute_tools(context, format_error=lambda error: [LlmInputTextContent(text=f"Error: {error}")])
```

## Running tools yourself

{py:class}`~ikomia.dataprocess.llm.LlmAgentLoop` calls the toolkit for you. Without it, call `execute_tools` on a context that holds tool calls: every pending call receives a `function_call_output` item.

```python
context = toolkit.execute_tools(context)
```
