LLM I/O
=======

.. automodule:: ikomia.dataprocess.io.llm

    .. rubric:: Import
    .. code-block:: python

        from ikomia.dataprocess.io import llm


    .. rubric:: Task I/O
    .. autosummary::
        :toctree: _autosummary

        LlmContextIO
        LlmStreamingResponseIO


    .. rubric:: Formatting for LLM context
    .. autosummary::
        :toctree: _autosummary

        LlmFormatOptions
        LlmFormatterRegistry

    .. autosummary::

        to_llm_content
        with_overlay
        llm_formatter
        default_registry

    See :mod:`ikomia.dataprocess.io.llm.formatting` for helpers used to write custom formatters.


    .. rubric:: Base classes
    .. autosummary::
        :toctree: _autosummary

        LlmObject
        LlmBaseItem
        LlmBaseEvent
        LlmBaseMessage


    .. rubric:: Messages and items
    .. autosummary::
        :toctree: _autosummary

        LlmSystemMessage
        LlmUserMessage
        LlmAssistantMessage
        LlmFunctionCall
        LlmFunctionCallOutput
        LlmReasoningItem


    .. rubric:: Content parts
    .. autosummary::
        :toctree: _autosummary

        LlmInputTextContent
        LlmInputImageContent
        LlmOutputTextContent
        LlmReasoningTextContent
        LlmSummaryTextContent


    .. rubric:: Streaming events
    .. autosummary::
        :toctree: _autosummary

        LlmOutputItemAddedEvent
        LlmOutputTextDeltaEvent
        LlmReasoningTextDeltaEvent
        LlmReasoningSummaryPartAddedEvent
        LlmReasoningSummaryTextDeltaEvent
        LlmFunctionCallArgumentsDeltaEvent

    .. rubric:: Details

    .. autofunction:: to_llm_content
    .. autofunction:: with_overlay
    .. autofunction:: llm_formatter
    .. autodata:: default_registry
        :annotation:
