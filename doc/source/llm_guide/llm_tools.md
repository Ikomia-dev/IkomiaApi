# Giving tools to an LLM

A tool is a Python function or an Ikomia workflow the model can ask to call. {py:class}`~ikomia.dataprocess.llm.LlmToolkit` keeps the tools, describes them to the model as JSON schemas, runs the calls the model makes and sends the results back.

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

`toolkit.add_workflow(wf)` turns an Ikomia workflow into a tool, with no function to write: the workflow inputs and
exposed parameters become the tool arguments, and its exposed outputs become the result.

```python
from ikomia.dataprocess.llm import LlmToolkit
from ikomia.dataprocess.workflow import Workflow
from ikomia.utils import ik

toolkit = LlmToolkit()

wf = Workflow("count_people")
detector = wf.add_task(ik.infer_yolo_v8(), auto_connect=True)
wf.save(
    "count_people.json",
    exposed_params={detector: {
        "conf_thres": {"description": "Minimum detection confidence, from 0 to 1."},
        "model_name": {"description": "YOLO v8 model: yolov8n (fastest) to yolov8x (most accurate)."},
    }},
    exposed_outputs={detector: [{"index": 1, "description": "detected objects"}]},
)

toolkit.add_workflow(wf, description="Detect objects in an image (80 everyday categories: person, car, dog...).")
```

A workflow saved from Ikomia Studio, or with `wf.save()`, can be loaded with
{py:func}`~ikomia.dataprocess.workflow.load` and registered the same way.

### How the tool is described

| Tool | Comes from |
|---|---|
| **name** | the workflow name, with characters other than letters, digits, `_` and `-` replaced by `_` (`name=` to choose it) |
| **description** | `description=`, or the workflow description, followed by the exposed outputs: `Returns: detected objects` |
| **one argument per input** | each root output connected to a task is an input: `image`, or `image_0`, `image_1`... with several image inputs. Inputs are required |
| **one argument per exposed parameter** | type inferred from the current value (`True`/`False`: boolean, a number: number, otherwise string), current value as default, description given when the parameter was exposed. Parameters are optional |
| **result** | the exposed outputs, formatted by {py:func}`~ikomia.dataprocess.io.llm.to_llm_content` |

For the workflow above, the schema is:

```json
{
  "type": "function",
  "name": "count_people",
  "description": "Detect objects in an image (80 everyday categories: person, car, dog...).\nReturns: detected objects",
  "parameters": {
    "type": "object",
    "properties": {
      "image": {"type": "string", "description": "http(s) URL of the image"},
      "conf_thres": {"type": "number", "default": 0.5, "description": "Minimum detection confidence, from 0 to 1."},
      "model_name": {"type": "string", "default": "yolov8m", "description": "YOLO v8 model: yolov8n (fastest) to yolov8x (most accurate)."}
    },
    "required": ["image"]
  }
}
```

The model chooses tools and fills arguments from these descriptions: give the workflow a description, and expose
parameters and outputs **with** a description (in Studio, or with `exposed_params` and `exposed_outputs` in
{py:meth}`~ikomia.dataprocess.workflow.Workflow.save`). `add_workflow` warns when the tool has no description, and
refuses a workflow that exposes no output.

Supported inputs are images (`IMAGE`, `IMAGE_BINARY`, `IMAGE_LABEL`), text (`TEXT`, as a string) and `DATA_DICT`
(as a JSON object). Video inputs are not supported yet: a workflow with a video input is refused.

### Adjusting the schema

```python
toolkit.add_workflow(
    wf,
    name="count_people",
    description="Count the people in an image.",
    inputs={0: {"name": "photo", "description": "URL of the photo to analyze"}},
    params={
        "conf_thres": {"minimum": 0, "maximum": 1},  # merged over the inferred schema
        "model_name": False,                         # hidden from the model, keeps its value
    },
    format_options={"overlay": True, "max_objects": 20},
)
```

- `inputs`: per input index, `name`, `description`, `required` (`False`: the input the workflow had before the call
  is used), `schema` (JSON Schema of the argument) and `converter` (see [Custom inputs](#custom-inputs)).
- `params`: per exposed parameter, a JSON Schema fragment merged over the inferred one (`{"type": "integer"}`,
  `{"enum": [...]}`...), or `False` to hide it. Values given by the model are written back as the strings tasks
  parse: `"1"`/`"0"` or `"True"`/`"False"` like the current value, `3` rather than `3.0` for an integer parameter.
- `format_options`: {py:class}`~ikomia.dataprocess.io.llm.LlmFormatOptions` fields for this tool's output, applied
  over the toolkit's options. With `overlay` and no image among the outputs, the input image is added so that the
  results are drawn on it.

The schema is built by `add_workflow`. After changing the workflow (tasks, exposed parameters or outputs), register
it again with `replace=True`: a name that is already used raises a `ValueError` otherwise.

### Calls

- Calls of every tool wrapping the same workflow run one at a time (`wf.run_lock`), also from several agent loops.
- Each call starts from the same state: the parameters and inputs it set are restored after the run, even if it
  fails. The workflow outputs are those of the last call.
- Errors are sent to the model as the tool's result: unknown or missing arguments and refused inputs are
  {py:class}`~ikomia.dataprocess.llm.LlmToolArgumentError`, with a message the model can act on; a failing run sends
  the task's error.
- `agent.stop()` stops a running workflow tool (see [Stopping a turn](llm_agents.md#stopping-a-turn)).

### Image inputs and their sources

Image arguments are http(s) URLs, or local paths if you allow them. Paths and URLs are chosen by the model, so by
anything that can inject a prompt: a web page, a document, the result of another tool. Without limits, a prompt
injection could make the tool read local images and send them to the model provider, or reach internal services.
Each workflow tool follows an {py:class}`~ikomia.dataprocess.llm.LlmInputPolicy`:

| Field | Default | Meaning |
|---|---|---|
| `allowed_dirs` | `()` | folders local paths may point into (symlinks and `..` resolved). Empty: local paths are refused |
| `allow_urls` | `True` | accept http(s) URLs. Other schemes (`file://`, `data:`, `ftp://`...) are always refused |
| `allow_private_urls` | `False` | accept hosts with a loopback, private or link-local address (internal services, cloud metadata). For development only |
| `url_timeout` | `30.0` | maximum duration of a whole download, in seconds |
| `max_download_bytes` | 50 MiB | maximum size of a download |
| `max_redirects` | `5` | redirects followed, each one checked like the first URL |

```python
from ikomia.dataprocess.llm import LlmToolkit, LlmInputPolicy

toolkit = LlmToolkit()

# Images from a folder, or from public URLs
toolkit.add_workflow(wf, input_policy=LlmInputPolicy(allowed_dirs=("./images",)))

# A local image server, during development
toolkit.add_workflow(wf, input_policy=LlmInputPolicy(allow_private_urls=True))
```

A refused path gets the same message whether the file exists or not, so the model can't probe for files. Downloads
go to a temporary file, deleted as soon as the image is read. Images attached to the conversation can't be passed to
a workflow tool yet.

### Custom inputs

For an input type without built-in support, pass a converter: a function that builds the input from the argument
value and sets it with `wf.set_input(io, index, True)`. It must never call `add_input`. Raise
{py:class}`~ikomia.dataprocess.llm.LlmToolArgumentError` for a value it can't use, and open files with
{py:func}`~ikomia.dataprocess.llm.open_input_file` so that the tool's policy applies:

```python
from ikomia.dataprocess import CImageIO
from ikomia.dataprocess.llm import LlmToolkit, LlmToolArgumentError, open_input_file


toolkit = LlmToolkit()


def thermal_image(wf, index, value, policy):
    with open_input_file(value, policy) as path:  # the file is deleted when the block ends
        io = CImageIO(wf.get_input(index).data_type, "", path)
    if not io.is_data_available():
        raise LlmToolArgumentError(f"Could not read a thermal image from '{value}'.")
    wf.set_input(io, index, True)


toolkit.add_workflow(wf, inputs={0: {"converter": thermal_image, "description": "URL of the thermal image"}})
```

{py:func}`~ikomia.dataprocess.llm.register_input_converter` registers a converter for a data type, for every
workflow tool.

### Security of exposed parameters

Exposed parameters are sent to the model provider with their current value as default, and the model can change them.

- Never expose a parameter holding a secret: parameters should only hold the **name of the environment variable** to
  read.
- Hide from the model (`params={"api_key_env": False}`), or don't expose, parameters that name an environment
  variable, and endpoint URLs. Otherwise a prompt injection can make the task read another variable (e.g.
  `AWS_SECRET_ACCESS_KEY`) and send it as an API key, to an endpoint of its choice if the URL is exposed too.

### Writing the tool yourself

For full control (several workflows, custom pre- or post-processing, results combined), write a function tool that
runs the workflow and returns its outputs: the toolkit formats them for the model.

```python
from ikomia.dataprocess.llm import LlmToolkit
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

A function tool runs in the thread that executes the tools, one call at a time, and can't be interrupted by
`agent.stop()`. `run_on(url=...)` doesn't apply an `LlmInputPolicy`: check URLs chosen by the model yourself.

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

Calls run one after the other. To be able to stop them from another thread, pass an
{py:class}`~ikomia.dataprocess.llm.LlmToolCancellation`: once it is cancelled, a running workflow tool is stopped and
the calls not started yet don't run. Each of them gets a "cancelled" result, so the context stays valid.

```python
from ikomia.dataprocess.llm import LlmToolCancellation

cancellation = LlmToolCancellation()
# cancellation.cancel() from another thread stops the calls of this execute_tools only
context = toolkit.execute_tools(context, cancellation=cancellation)
```

A tool of your own can derive from {py:class}`~ikomia.dataprocess.llm.LlmTool` (name, description, JSON Schema of
its arguments and `invoke`) and be added with `toolkit.tools[tool.name] = tool`.
