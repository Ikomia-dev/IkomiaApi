LLM execution
=============

.. automodule:: ikomia.dataprocess.llm

    .. rubric:: Import
    .. code-block:: python

        from ikomia.dataprocess import llm


    The classes and exceptions are defined in the sub-modules ``toolkit``, ``tools``, ``agentloop`` and
    ``exceptions``, and
    documented here, where they are re-exported. LLM data and formatting are in :mod:`ikomia.dataprocess.io.llm`.

    .. rubric:: Classes
    .. autosummary::
        :toctree: _autosummary

        LlmToolkit
        LlmAgentLoop
        LlmTool
        LlmFunctionTool
        LlmToolCancellation


    .. rubric:: Exceptions
    .. autosummary::

        LlmError
        LlmUnknownToolError
        LlmToolCancelledError
        LlmAgentLoopError
        LlmAgentLoopLimitError
        LlmEmptyResponseError

    .. rubric:: Details

    .. autoexception:: LlmError
        :show-inheritance:
    .. autoexception:: LlmUnknownToolError
        :show-inheritance:
    .. autoexception:: LlmToolCancelledError
        :show-inheritance:
    .. autoexception:: LlmAgentLoopError
        :show-inheritance:
    .. autoexception:: LlmAgentLoopLimitError
        :show-inheritance:
    .. autoexception:: LlmEmptyResponseError
        :show-inheritance:
