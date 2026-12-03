LlmStreamingResponseIO
======================

.. currentmodule:: ikomia.dataprocess.io.llm

.. autoclass:: LlmStreamingResponseIO

    .. rubric:: Import
    .. code-block:: python

        from ikomia.dataprocess.io.llm import LlmStreamingResponseIO


    .. rubric:: Methods
    .. autosummary::

        ~LlmStreamingResponseIO.clear_data
        ~LlmStreamingResponseIO.allocate_item
        ~LlmStreamingResponseIO.feed_event
        ~LlmStreamingResponseIO.stream_events
        ~LlmStreamingResponseIO.stream_text


    .. rubric:: Inherited methods
    .. autosummary::

        ~LlmStreamingResponseIO.is_data_available
        ~LlmStreamingResponseIO.is_read_finished
        ~LlmStreamingResponseIO.feed
        ~LlmStreamingResponseIO.close
        ~LlmStreamingResponseIO.read_full
        ~LlmStreamingResponseIO.stream


    .. rubric:: Details

    .. automethod:: __init__
    .. automethod:: allocate_item
    .. automethod:: clear_data
    .. automethod:: close
    .. automethod:: feed
    .. automethod:: feed_event
    .. automethod:: is_data_available
    .. automethod:: is_read_finished
    .. automethod:: read_full
    .. automethod:: stream
    .. automethod:: stream_events
    .. automethod:: stream_text
