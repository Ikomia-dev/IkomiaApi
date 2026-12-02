LlmFormatterRegistry
====================

.. currentmodule:: ikomia.dataprocess.io.llm

.. autoclass:: LlmFormatterRegistry

    .. rubric:: Import
    .. code-block:: python

        from ikomia.dataprocess.io.llm import LlmFormatterRegistry


    .. rubric:: Methods
    .. autosummary::

        ~LlmFormatterRegistry.register
        ~LlmFormatterRegistry.unregister
        ~LlmFormatterRegistry.get
        ~LlmFormatterRegistry.resolve
        ~LlmFormatterRegistry.has_specific_formatter
        ~LlmFormatterRegistry.format
        ~LlmFormatterRegistry.copy
        ~LlmFormatterRegistry.child


    .. rubric:: Attributes
    .. autosummary::

        ~LlmFormatterRegistry.parent


    .. rubric:: Details

    .. automethod:: __init__
    .. automethod:: child
    .. automethod:: copy
    .. automethod:: format
    .. automethod:: get
    .. automethod:: has_specific_formatter
    .. automethod:: register
    .. automethod:: resolve
    .. automethod:: unregister
    .. autoproperty:: parent
