LLM formatting
==============

.. automodule:: ikomia.dataprocess.io.llm.formatting

    .. rubric:: Import
    .. code-block:: python

        from ikomia.dataprocess.io.llm import formatting


    The main entry points (:class:`~ikomia.dataprocess.io.llm.LlmFormatOptions`,
    :class:`~ikomia.dataprocess.io.llm.LlmFormatterRegistry`, :func:`~ikomia.dataprocess.io.llm.to_llm_content`,
    :func:`~ikomia.dataprocess.io.llm.with_overlay`, :func:`~ikomia.dataprocess.io.llm.llm_formatter` and
    :data:`~ikomia.dataprocess.io.llm.default_registry`) are also available from, and documented in,
    :mod:`ikomia.dataprocess.io.llm`. This module adds helpers for writing custom formatters: numbering and selecting objects, boxes, polygons,
    counts and arrays as text, with the same layout as the built-in formatters.

    .. rubric:: Classes
    .. autosummary::
        :toctree: _autosummary

        LlmImageWithResults


    .. rubric:: Types
    .. autosummary::

        LlmContent
        LlmFormatter


    .. rubric:: Functions
    .. autosummary::

        select_objects
        format_number
        format_box
        format_conf
        format_count
        format_pixels
        format_polygon
        summarize_array
        dumps_json
        image_to_content
        to_uint8
        render_overlay
        register_basic
        register_images
        register_objects
        register_ocr
        register_semantic_segmentation
        register_data
        register_overlay

    .. rubric:: Details

    .. autodata:: LlmContent
    .. autodata:: LlmFormatter
    .. autofunction:: dumps_json
    .. autofunction:: format_box
    .. autofunction:: format_conf
    .. autofunction:: format_count
    .. autofunction:: format_number
    .. autofunction:: format_pixels
    .. autofunction:: format_polygon
    .. autofunction:: image_to_content
    .. autofunction:: register_basic
    .. autofunction:: register_data
    .. autofunction:: register_images
    .. autofunction:: register_objects
    .. autofunction:: register_ocr
    .. autofunction:: register_overlay
    .. autofunction:: register_semantic_segmentation
    .. autofunction:: render_overlay
    .. autofunction:: select_objects
    .. autofunction:: summarize_array
    .. autofunction:: to_uint8
