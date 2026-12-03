# Sending workflow outputs to an LLM

Workflow outputs (images, detections, masks, OCR results…) can't be sent to an LLM as they are. {py:func}`~ikomia.dataprocess.io.llm.to_llm_content` turns any of them into content parts a chat API accepts: short text that a model reads well, and images sized and compressed for vision models.

{py:class}`~ikomia.dataprocess.llm.LlmToolkit` uses it for the return values of tools, so a tool can simply return a workflow output.

```python
from ikomia.dataprocess.io.llm import to_llm_content

parts = to_llm_content(det_io)  # list of LlmInputTextContent / LlmInputImageContent
```

## What happens by default

The formatter is chosen by the object's class. Subclasses use their parent's formatter unless they have their own.

| Object | Sent as |
|---|---|
| `str`, `LlmInputTextContent`, `LlmInputImageContent` | as is |
| `CImageIO`, PIL image, image-like `numpy` array | image, JPEG, longest side at most 1568 px (PNG for binary and label images). 16-bit and float images (depth maps…) are normalized to 8 bits |
| `CObjectDetectionIO`, `CInstanceSegmentationIO`, `CKeypointsIO` | one header line, then one numbered line per object |
| `CTextIO` (OCR) | the full text, then one numbered line per text field |
| `CSemanticSegmentationIO` | share of the image covered by each class |
| `DataDictIO` | its dictionary as compact JSON |
| other `numpy` arrays | the values if small, otherwise shape, type and statistics |
| other task I/Os | their own `to_json()`, compact |
| list or tuple | each item in turn; a list of plain values becomes one JSON text |
| anything else | compact JSON |

Coordinates are always in **original image pixels**, even when the image itself was downscaled.

**Object detection**

```text
Object detection: 3 objects (person ×2, dog ×1). Boxes are [x, y, width, height] in pixels.
#1 person 0.92 box=[412,80,181,410]
#2 person 0.88 box=[120,96,160,395]
#3 dog 0.61 box=[640,330,150,120]
```

Each object gets a number `#n`: its 1-based index in `get_objects()`. When the LLM answers "object #2", your code finds it with `get_objects()[1]`. Instance segmentation adds `area=…px` to each line, and keypoints add the named points: `nose=(50,40) left_eye=(45,35)`.

When there are more than `max_objects` objects (100 by default), the highest-confidence ones are listed, keeping their numbers, and a last line says how many were left out:

```text
… 1 more object not listed (lowest confidence).
```

**OCR**

```text
OCR: 2 text fields. Boxes are [x, y, width, height] in pixels.
Full text:
Total
42.00 €
#1 "Total" 0.98 box=[40,500,90,30]
#2 "42.00 €" 0.95 box=[150,500,110,30]
```

**Semantic segmentation**

```text
Semantic segmentation (640×480): sky 41.7%, road 37.5%, background 20.8%.
```

**Large images** are downscaled, and a text part gives both sizes, so the model knows the coordinates in the other outputs refer to the original image:

```text
Image 3840×2160, sent at 1568×882.
```

`TextStreamIO` is not read, because reading may wait until the producer closes the stream. Read the stream and pass the text instead.

## Options

Pass a {py:class}`~ikomia.dataprocess.io.llm.LlmFormatOptions` to change the output. Options are immutable: use `dataclasses.replace(options, ...)` to derive a variant.

```python
from ikomia.dataprocess.io.llm import LlmFormatOptions, to_llm_content

options = LlmFormatOptions(image_max_side=1024, max_objects=20, include_masks=True)
parts = to_llm_content(seg_io, options)
```

| Option | Default | Effect |
|---|---|---|
| `json_indent` | `None` | indentation of JSON text; `None` gives compact JSON (fewer tokens) |
| `image_format` | `"auto"` | `"jpeg"`, `"png"`, or `"auto"`: PNG for binary and label images, transparency, 1-bit and palette images, JPEG otherwise |
| `image_max_side` | `1568` | longest side of sent images; `None` keeps the full resolution. Images are never upscaled |
| `jpeg_quality` | `85` | JPEG quality, 1 to 95 |
| `image_size_note` | `True` | add the "Image W×H, sent at w×h." note when an image is downscaled |
| `max_objects` | `100` | objects listed per result; `None` lists all |
| `decimals` | `2` | decimals of confidence scores |
| `min_coverage` | `0.001` | semantic segmentation classes covering less of the image are left out |
| `include_masks` | `False` | add each instance's outline as a simplified polygon |
| `polygon_tolerance` | `0.01` | outline accuracy, as a fraction of the object size |
| `max_polygon_points` | `64` | maximum points per polygon |
| `overlay` | `False` | in a list, draw the results on their image (see below) |
| `number_prefix` | `""` | letters before object numbers (`#A1`), to tell apart results sent together (see below) |
| `formatters` | `{}` | formatter overrides for these options only, e.g. `{CObjectDetectionIO: people_only}` (see [Writing a formatter](#writing-a-formatter)) |

**Several results in one message** are numbered from `#1` each, so the model can't tell "#3" of one camera from "#3" of another. Give each result its own `number_prefix`:

```python
import dataclasses

parts = [
    *to_llm_content(["Camera 1:", det_cam1], dataclasses.replace(options, number_prefix="A")),
    *to_llm_content(["Camera 2:", det_cam2], dataclasses.replace(options, number_prefix="B")),
]
# "#A3 forklift 0.88 ..." and "#B3 person 0.91 ..." can't be confused
```

Overlays do this for you when they draw several results on one image (see below).

To get output close to the one used before these formatters existed (full-resolution PNG images, indented JSON):

```python
LlmFormatOptions(image_format="png", image_max_side=None, json_indent=2)
```

Detection and OCR results stay in the line format; register your own formatter (see below) to send them differently.

## Numbered overlays

A vision model understands results better when it sees them on the image. {py:func}`~ikomia.dataprocess.io.llm.with_overlay` draws the results on their image with the same `#n` numbers as the text, so the model can answer "#3 is a laptop" and your code maps the answer back to the object.

```python
from ikomia.dataprocess.io.llm import to_llm_content, with_overlay

parts = to_llm_content(with_overlay(img_io, det_io))
# [overlaid image, detection text]
```

![](../_static/llm_overlay.jpg)

*Boxes placed by hand for this illustration.*

```text
Object detection: 8 objects (laptop ×5, cell phone ×3). Boxes are [x, y, width, height] in pixels.
#1 laptop 0.94 box=[335,495,320,255]
#2 laptop 0.93 box=[852,377,286,235]
…
#8 cell phone 0.71 box=[222,60,56,102]
```

- Detection boxes (oriented boxes too), instance masks, keypoints and OCR fields can be drawn. Other types raise `TypeError`.
- Only the objects listed in the text are drawn (`max_objects`).
- The image is downscaled first, then drawn on, so labels stay readable on large images. The raw image is not sent, and the source I/Os are not modified.
- With several results on one image, each result gets a letter, in the drawing and in its text: `#A1`, `#A2` for the first result, `#B1` for the second. Numbers keep their meaning.
- Labels of objects close together can overlap.

`with_overlay(img_io, det_io, ocr_io)` gives the overlaid image, then the detection text, then the OCR text.

Inside a list, set `overlay=True` to pair an image with the results automatically. It applies when the list holds exactly one image (`CImageIO` or PIL image): with several images, there is no way to tell which results belong to which image, and the list is formatted normally.

```python
options = LlmFormatOptions(overlay=True)
parts = to_llm_content(["Detected objects:", img_io, det_io], options)
```

## Writing a formatter

A formatter is a function `fn(obj, options) -> list[LlmContent] | None`. It returns content parts, or `None` to hand over to the formatter of the parent class.

### For a custom I/O (HUB algorithms)

Register it with {py:func}`~ikomia.dataprocess.io.llm.llm_formatter` at module level, in the file that defines the I/O, so that it is registered as soon as the algorithm is loaded:

```python
from ikomia.dataprocess.io.llm import LlmInputTextContent, llm_formatter


@llm_formatter(MyCountIO)
def format_my_count(io, options):
    return [LlmInputTextContent(text=f"Counted {io.count} vehicles in zone '{io.zone}'.")]
```

### For one toolkit

{py:meth}`LlmToolkit.formatter <ikomia.dataprocess.llm.LlmToolkit.formatter>` overrides a formatter for that toolkit only: it adds the formatter to the toolkit's `format_options.formatters` (see [For some calls](#for-some-calls)). The global formatters and other toolkits are not affected, and formatters registered globally later (e.g. by a HUB algorithm loaded afterwards) are still used by the toolkit.

```python
from ikomia.dataprocess import CObjectDetectionIO
from ikomia.dataprocess.io.llm import LlmFormatOptions, LlmInputTextContent
from ikomia.dataprocess.llm import LlmToolkit

toolkit = LlmToolkit(format_options=LlmFormatOptions(max_objects=20))


@toolkit.formatter(CObjectDetectionIO)
def people_only(io, options):
    n = sum(o.label == "person" for o in io.get_objects())
    return [LlmInputTextContent(text=f"{n} people")]
```

### For some calls

Overrides are part of the options: pass them in `LlmFormatOptions.formatters`.

```python
options = LlmFormatOptions(formatters={CObjectDetectionIO: people_only})
parts = to_llm_content(det_io, options)
```

- For each class of the object (most specific first), the override comes before the global formatter. A global formatter for a subclass still wins over an override for its parent class.
- An override returning `None` hands over to the global formatter of the same class: it can handle some cases and leave the rest to the default format.
- Options are passed to every formatter, so overrides also apply to objects formatted in turn: with `people_only` above, the text after an overlay of `det_io` is "2 people" too.
- The global formatters are not changed, and those registered later are used.

### Handing over to the parent formatter

Return `None` when your formatter doesn't handle a case:

```python
@llm_formatter(MyDetectionIO)  # subclass of CObjectDetectionIO
def format_my_detection(io, options):
    if not io.tracking_enabled:
        return None  # default detection format
    ...
```

### I/O holding other objects

When your I/O holds images, results or other I/Os, format them with `to_llm_content(child, options)`, passing your options on, so that the overrides they hold apply to the held objects too:

```python
@llm_formatter(MyInspectionIO)
def format_inspection(io, options):
    return [
        LlmInputTextContent(text=f"Inspection of part {io.part_id}:"),
        *to_llm_content(with_overlay(io.image, io.defects), options),
        *to_llm_content(io.measures, dataclasses.replace(options, decimals=3)),
    ]
```

### Keeping numbers consistent

If your output lists objects, number them like the built-in formatters, so overlays and other outputs agree:

```python
from ikomia.dataprocess.io.llm.formatting import format_number, select_objects

for number, obj in select_objects(io.get_objects(), options.max_objects):
    lines.append(f"{format_number(number, options)} {obj.label}")
```

`select_objects` keeps each object's original number when some are left out, and `format_number` adds the overlay letter when there is one.

The same module has helpers for the rest of a line, matching the built-in layout: `format_box` (`box=[x,y,w,h]` or `obox=[…]`), `format_conf`, `format_polygon`, `format_pixels` (coordinates rounded half up), `format_count` ("1 object", "3 objects"), `summarize_array` and `dumps_json` (compact JSON by default).

## Rules of thumb for prompts

- Start with one short header line that says what the result is and what the coordinates mean.
- Write one line per item, with the same fields in the same order.
- Give coordinates in original image pixels, rounded to whole pixels.
- Leave out what the model can't use: colours, internal ids, extra decimals.
- Cap long lists, and say how many items were left out.
