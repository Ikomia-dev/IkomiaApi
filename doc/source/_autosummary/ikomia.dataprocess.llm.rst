LLM execution
=============

.. automodule:: ikomia.dataprocess.llm

    .. rubric:: Import
    .. code-block:: python

        from ikomia.dataprocess import llm


    The classes, functions and exceptions are defined in the sub-modules ``toolkit``, ``tools``, ``workflowtool``,
    ``agentloop`` and ``exceptions``, and documented here, where they are re-exported. LLM data and formatting are in :mod:`ikomia.dataprocess.io.llm`.

    .. rubric:: Classes
    .. autosummary::
        :toctree: _autosummary

        LlmToolkit
        LlmAgentLoop
        LlmTool
        LlmFunctionTool
        LlmToolCancellation
        LlmWorkflowTool
        LlmInputPolicy


    .. rubric:: Functions
    .. autosummary::

        open_input_file
        register_input_converter


    .. rubric:: Exceptions
    .. autosummary::

        LlmError
        LlmUnknownToolError
        LlmToolCancelledError
        LlmToolArgumentError
        LlmAgentLoopError
        LlmAgentLoopLimitError
        LlmEmptyResponseError

    .. rubric:: Details

    .. autofunction:: open_input_file
    .. autofunction:: register_input_converter
    .. autoexception:: LlmError
        :show-inheritance:
    .. autoexception:: LlmUnknownToolError
        :show-inheritance:
    .. autoexception:: LlmToolCancelledError
        :show-inheritance:
    .. autoexception:: LlmToolArgumentError
        :show-inheritance:
    .. autoexception:: LlmAgentLoopError
        :show-inheritance:
    .. autoexception:: LlmAgentLoopLimitError
        :show-inheritance:
    .. autoexception:: LlmEmptyResponseError
        :show-inheritance:
