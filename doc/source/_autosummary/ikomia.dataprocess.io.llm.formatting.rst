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
    :mod:`ikomia.dataprocess.io.llm`. This module adds helpers for writing custom formatters.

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

        image_to_content
        format_number
        select_objects
        summarize_array
        to_uint8
        render_overlay
        register_basic
        register_images
        register_objects
        register_other
        register_overlay

    .. rubric:: Details

    .. autodata:: LlmContent
    .. autodata:: LlmFormatter
    .. autofunction:: format_number
    .. autofunction:: image_to_content
    .. autofunction:: register_basic
    .. autofunction:: register_images
    .. autofunction:: register_objects
    .. autofunction:: register_other
    .. autofunction:: register_overlay
    .. autofunction:: render_overlay
    .. autofunction:: select_objects
    .. autofunction:: summarize_array
    .. autofunction:: to_uint8
