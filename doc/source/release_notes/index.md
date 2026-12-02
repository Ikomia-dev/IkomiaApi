# Release Notes

Version history of the Ikomia API.

<details>
  <summary>0.17.0 (unreleased)</summary>

___
**New features**:
- LLM-friendly formatting of workflow outputs: {py:func}`~ikomia.dataprocess.io.llm.to_llm_content` turns images, detection, instance and semantic segmentation, keypoints, OCR, data dictionaries and arrays into compact text and image content parts (see [Sending workflow outputs to an LLM](../llm_guide/llm_content)).
- Formatter registry: `@llm_formatter(MyIO)` for custom I/O (HUB algorithms), `LlmFormatOptions(formatters={...})` to override formatters for some calls (overrides also apply to objects formatted in turn, e.g. the text after an overlay), and `LlmToolkit.formatter` to override a formatter for one toolkit.
- `LlmFormatOptions`: image format, maximum image size, JPEG quality, number of listed objects, confidence decimals, instance outlines as polygons, JSON indentation.
- Numbered overlays: `with_overlay(image, *results)` and `LlmFormatOptions(overlay=True)` draw results on their image with the same `#n` numbers as the text.
- `LlmToolkit(format_options=...)` and `LlmToolkit.format_output`.
- New documentation section [Using LLMs with workflows](../llm_guide/index): conversation context, tools, agent loop, output formatting and LLM algorithms.
- `CGraphicsConversion.simplify_polygon` (Douglas-Peucker with a maximum number of points).

**Changes**:
- Tool outputs of `LlmToolkit` are sent differently. Images are JPEG, at most 1568 px on their longest side, with a size note when downscaled (binary and label images stay PNG). Detection, segmentation, keypoint and OCR results are one line per object instead of JSON, and other I/Os are compact JSON. `LlmFormatOptions(image_format="png", image_max_side=None, json_indent=2)` restores full-resolution PNG images and indented JSON.
- Minimum Pillow version is now 10.1.
- Removed the private methods `LlmToolkit._default_format_output` and `LlmToolkit._image_to_content`: use `LlmToolkit.format_output`, `to_llm_content` or `ikomia.dataprocess.io.llm.formatting.image_to_content`.

**Bug fixes**:
- `CInstanceSegmentation.polygons` raised an error when read from Python.
___
</details>

<details>
  <summary>0.16.1</summary>

___
**Bug fixes**:
- Ensure retro-compatibility following path change for module datadictIO
- Minimal bundle of library dependencies for GUI-free Linux distributions
___
</details>

<details>
  <summary>0.16.0</summary>

___
**New features**:
- Add C++ I/O for text streaming (TextStreamIO based on C++ CTextStreamIO)
- Update packaging management (single pyproject.toml)

**Improvements**:
- Qt 6
- GDCM 3.2
- Matplotlib backend selection for display module

**Bug fixes**:
- Semantic version comparison to check plugin compatibility
- Avoid GIL release with undefined state
___
</details>

<details>
  <summary>0.15.0</summary>

___
**New features**:
- Add minimum hardware configuration for workflows and algorithms

**Improvements**:
- Numpy >= 2
- VTK 9.5.0
- OpenCV 4.12.0

**Bug fixes**:
- Manage EXIF rotation and alpha channel
- mlflow artifact and store URI scheme
___
</details>

<details>
  <summary>0.14.0</summary>

___
**New features**:
- Output aggregation for video processing workflow
- Handle webm and mkv video format
- Add a save path attribute for all I/O, useful for retrieving aggregated results from video processing
- Add task and workflow method to handle long time initialization separately (model downloading, model compiling)

**Improvements**:
- Performance improvement when retrieving compatible algos from Ikomia HUB
- Update dependencies: numpy >=1.26.4,  mlflow==2.20.1
- Set compact mode for all JSON-based I/O export
- Add JSON export format for all compatible I/O

**Bug fixes**:
- Add missing load/save functions for CJsonIO
- Conversion Numpy <-> cv::mat (preparing Python 3.12 / 3.13)
___
</details>

<details>
  <summary>0.13.0</summary>

___
**New features**:
- Add 3D points for keypoints detection
- Add new factory to instantiate task parameters from name

**Improvements**:
- Enable parameters initialization at task instantiation (not just after)
- infer_mmlab_pose_estimation: integration of RTMW3D algorithm
- check algorithm file modification to update auto-completion module ([#39](https://github.com/Ikomia-dev/IkomiaApi/issues/39))

**Bug fixes**:
- Deep copy of task parameters objects
___
</details>

<details>
  <summary>0.12.0</summary>

___
**New features**:
- Add function to create demo workflow from HUB algorithm
- Save API configuration at runtime (auto-completion ON/OFF, root folder, Tensorboard config, MLFlow config...)
- Feature to enable/disable workflow task for running
- New HUB algorithms:
    - infer_ddcolor_colorisation
    - infer_owl_v2
    - infer_yolo_v9_seg, train_yolo_v9_seg
    - infer_depth_anything_v2
    - infer_florence_2_caption, infer_florence_2_ocr, infer_florence_2_detection, infer_florence_2_segmentation
    - infer_segment_anything_2
    - infer_rembg
    - infer_flux_1 (schnell)
    - infer_finegrain_segmenter
    - infer_donut

**Improvements**:
- Manage EXIF metadata (orientation)

**Bug fixes**:
- Avoid duplicate log messages between _stderr_ and _stdout_
- Color mismatch in semantic segmentation tasks ([#37](https://github.com/Ikomia-dev/IkomiaApi/issues/37))
- Deep copy of CWorkflowTaskParam object
- Class labels overflow in semantic segmentation IO
___
</details>

<details>
  <summary>0.11.1</summary>

___
**Bug fixes**:
- Regression in dataset loaders
___
</details>

<details>
  <summary>0.11.0</summary>

___
**New features**:
- OpenCV 4.8.1
- Add I/O information in JSON export for workflow introspection
- Add feature to expose task parameters at workflow level
- Add feature to expose task outputs at workflow level
- Add RGB <-> RGBA conversion option in *ocv_color_conversion* algorithm
- Add environment variable (IKOMIA_AUTO_COMPLETION) to set auto-completion ON/OFF

**Improvements**:
- Manage log status (info, warning, error) for Python
- Manage RGBA source image
- Indicate Python version in workflow JSON file
- Non string values can be passed to Workflow::set_parameters()
- Forward exception callstack when algorithm failed to load ([#33](https://github.com/Ikomia-dev/IkomiaApi/issues/33))
- Avoid double algorithm instantiation while loading workflow

**Bug fixes**:
- Kernel size limit for StackBlur and BoxFilter algorithms
- Handle empty mask for semantic segmentation output
- Register CDatasetIO in I/O factory
- Handle alpha channel for base 64 image conversion
- Circular imports
- ...
___
</details>

<details>
  <summary>0.10.0</summary>
  
___
This release marks the transition to the new Ikomia Scale platform. This platform includes a new version of Ikomia HUB with more insights on how to use every algorithms with this API. 

**New features**:
- Switch to new Ikomia HUB from Ikomia Scale platform
- Add possibility to manage public and private HUBs
- Token-based authentication for private HUB

**Improvements**:
- Add polygons output for instance and semantic segmentation algorithms
- Add methods in CImageIO class to get visual image from other I/O (graphics, object detection, segmentation...)
- Improve speed of auto-completion system (ik module)

**Bug fixes**:
- Export segmentation masks in PNG format for JSON serialization
- Missing Python binding for CInstanceSegIO::is_data_available()
- Windows: fix download function with correct path separators
- Avoid creating MLFlow experiment in training algorithm constructor
- ...

___
</details>

<details>
  <summary>0.9.2</summary>
  
___
**Improvements**:
- Update documentation
- Manage error if algorithm code package is not found in Ikomia HUB
- Manage mandatory parameter in IkomiaRegistry::create_algorithm()
- Update tests and make them compatible with PyTest


**Bug fixes**:
- Fix upper case extension for image and video files
- Fix I/O retrieval for composite I/O like object detection I/O, instance segmentation I/O, ...
- Fix typo error in Workflow::set_parameters()
- ...
___
</details>

<details>
  <summary>0.9.1</summary>
  
___
This minor version only includes the Ikomia domain change: ikomia.com -> ikomia.ai
___
</details>

<details>
  <summary>0.9.0</summary>

___
This release introduces many break changes as we change the naming convention of the Python bindings from the C++ core. The complete API is now in Snake Case style for all functions, there is no more difference between pure Python and C++ API. These changes may occur during the consolidation period of the API marked by the 0.x.x versions.

**New features**:
- OpenCV 4.7.0
- Python 3.10 support
- MLFlow 1.30
- Remove authentication to install and load algorithms from Ikomia HUB
- Algorithms lazy loading to speed up API initialization
- New base classes for common computer vision tasks:
    - object detection
    - semantic segmentation
    - instance segmentation
    - keypoints detection
- Add workflow text I/O
- Add internal algorithms: OpenCV Blur and StackBlur
- Add automatic conversion from instance segmentation I/O to semantic I/O

**Improvements**:
- New auto-completion system (ik module)
- New documentation
- Algorithm parameters are set from dict structure (not C++ structure anymore)
- Filtering process for object detection, instance segmentation and semantic segmentation outputs
- Handle print() function for many API objects
- System to find best video writer back-end and codec for video export
- displayIO module (now part of ikomia.utils)
- Warn user when an algorithm is not connected to any other algorithm in a workflow

**Bug fixes**:
- Fix object detection graphics export
- Fix elapsed time computation for training workflows
- Fix JSON serialization of image I/O
- Fix wrong output filenames on batch processing
- Fix synchronous download method for workflow tasks
- ...
___
</details>

<details>
  <summary>0.8.1</summary>
  
___
**Improvements**:
- Timeout support while writing videos
- Add Python bindings for executeActions() for classes inheriting ikomia.core.CWorkflowTask
- Add download method in ikomia.core.CWorkflowTask
- Improve logging system
- Update and fix documentation
- Let training task starts if Tensorboard initialization failed

**Bug fixes**:
- Manage invalid ID passed to ikomia.dataprocess.CWorkflow.getTask()
- Fix legend image for semantic segmentation output
- Auto-completion process skip invalid plugins
- ...
___
</details>

<details>
  <summary>0.8.0</summary>
  
___
**New features**:
- New algorithms from the Ikomia HUB: YoloV7,  Open MMlab object detection, SparseInst (training and inference)
- Add filtering tasks for object detection, instance segmentation and semantic segmentation
- Add display for text data (Python data dict output for example)
- Add feature to blacklist Python packages that confict with Ikomia built-in packages
- Manage new workflow I/O: object detection, instance segmentation, semantic segmentation
- Add automatic I/O conversion between different types (ex: object detection output -> graphics input)


**Improvements**:
- Manage compilation architecture for C++ algorithms from Ikomia HUB


**Bug fixes**:
- Disable Tensorboard auto-start to avoid algorithm installation failure
- ...
___
</details>

* 0.7.0
* 0.6.1
* 0.6.0
* 0.5.0
* 0.4.1
* 0.4.0
* 0.3.0
