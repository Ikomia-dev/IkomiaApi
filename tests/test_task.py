import os.path
import logging
import argparse
import threading
import time
from ikomia.utils import tests
from ikomia import core, dataio, dataprocess
from ikomia.core import task
import cv2
import numpy as np

logger = logging.getLogger(__name__)


def _create_graphics_list():
    graphics = []
    pt = core.CGraphicsPoint(core.CPointF(150, 80))
    graphics.append(pt)

    ellipse = core.CGraphicsEllipse(0, 0, 100, 50)
    graphics.append(ellipse)

    rect = core.CGraphicsRectangle(0, 60, 100, 50)
    graphics.append(rect)

    polyline = core.CGraphicsPolyline([core.CPointF(0, 0),
                                       core.CPointF(30, 30),
                                       core.CPointF(100, 30),
                                       core.CPointF(130, 100)])
    graphics.append(polyline)

    polygon = core.CGraphicsPolygon([core.CPointF(50, 10),
                                     core.CPointF(100, 100),
                                     core.CPointF(80, 150),
                                     core.CPointF(20, 120),
                                     core.CPointF(20, 60)])
    graphics.append(polygon)

    return graphics


def test_cpp_base_class():
    logger.warning("===== Test: CWorkflowTask =====")
    # Default ctor
    t = core.CWorkflowTask()
    assert t.type == core.TaskType.GENERIC

    # Ctor with name
    name = "MyTask"
    t = core.CWorkflowTask(name)
    assert t.name == name

    t.set_auto_save(True)

    # Inputs
    t.set_input(core.CWorkflowTaskIO(core.IODataType.IMAGE), 0)
    t.set_input_data_type(core.IODataType.IMAGE_BINARY, 0)
    assert t.get_input_data_type(0) == core.IODataType.IMAGE_BINARY
    inputs = [core.CWorkflowTaskIO(core.IODataType.IMAGE), core.CWorkflowTaskIO(core.IODataType.VIDEO)]
    t.set_inputs(inputs)
    assert t.get_input_count() == 2
    inputs = t.get_inputs()
    assert len(inputs) == 2
    task_in = t.get_input(1)
    assert type(task_in) == core.CWorkflowTaskIO
    assert t.get_input_data_type(0) == core.IODataType.IMAGE
    t.add_input(core.CWorkflowTaskIO(core.IODataType.IMAGE))
    assert t.get_input_count() == 3
    t.remove_input(1)
    assert t.get_input_count() == 2

    # Outputs
    t.set_output(core.CWorkflowTaskIO(core.IODataType.IMAGE), 0)
    t.set_output_data_type(core.IODataType.IMAGE_BINARY, 0)
    assert t.get_output_data_type(0) == core.IODataType.IMAGE_BINARY
    outputs = [core.CWorkflowTaskIO(core.IODataType.IMAGE), core.CWorkflowTaskIO(core.IODataType.VIDEO)]
    t.set_outputs(outputs)
    t.output_folder = os.path.curdir
    assert t.get_output_count() == 2
    outputs = t.get_outputs()
    assert len(outputs) == 2
    task_out = t.get_output(1)
    assert type(task_out) == core.CWorkflowTaskIO
    assert t.get_output_data_type(0) == core.IODataType.IMAGE
    t.add_output(core.CWorkflowTaskIO(core.IODataType.IMAGE))
    assert t.get_output_count() == 3
    t.remove_output(1)
    assert t.get_output_count() == 2
    t.update_static_outputs()

    # Run
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.run()
    t.stop()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")

    # Others
    t.set_action_flag(core.ActionFlag.APPLY_VOLUME, True)
    t.set_active(True)
    logger.warning(f"Graphics change listining: {t.is_graphics_changed_listening()}")

    # Print
    logger.warning(t)


def test_cpp_2d_image_task():
    logger.warning("===== Test: C2dImageTask =====")
    image_path = os.path.join(tests.get_test_image_directory(), "Lena.png")
    image_io = dataio.CDataImageIO(image_path)
    image_data = image_io.read()
    h, w, c = image_data.shape

    # Default ctor
    t = dataprocess.C2dImageTask()
    assert t.type == core.TaskType.IMAGE_PROCESS_2D
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Ctor with graphics flag
    t = dataprocess.C2dImageTask(False)
    assert t.type == core.TaskType.IMAGE_PROCESS_2D
    assert t.get_input_count() == 1
    assert t.get_output_count() == 1

    # Ctor with name
    name = "Blur"
    t = dataprocess.C2dImageTask(name)
    assert t.type == core.TaskType.IMAGE_PROCESS_2D
    assert t.name == name
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Ctor with name and graphics flag
    t = dataprocess.C2dImageTask(name, True)
    assert t.type == core.TaskType.IMAGE_PROCESS_2D
    assert t.name == name
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Run
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.begin_task_run()
    t.run()
    t.stop()
    t.end_task_run()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")

    # Graphics mask from graphics input
    items = _create_graphics_list()
    graphics_in = t.get_input(1)
    graphics_in.set_items(items)
    mask = t.create_input_graphics_mask(1, w, h)
    assert mask is not None
    assert mask.shape == (h, w)

    # Graphics mask from graphics items
    t.create_graphics_mask(w, h, graphics_in)
    assert t.is_mask_available(0)
    mask = t.get_graphics_mask(0)
    assert mask is not None
    assert mask.shape == (h, w)

    # Apply graphics mask
    img = image_data.copy()
    processed = cv2.stackBlur(img, (19, 19))
    res = t.apply_graphics_mask(img, processed, 0)
    assert res is not None
    img_mono = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    processed_mono = cv2.cvtColor(processed, cv2.COLOR_RGB2GRAY)
    res = t.apply_graphics_mask_to_binary(img_mono, processed_mono, 0)
    assert res is not None

    # Forward input image
    image_in = t.get_input(0)
    image_in.set_image(image_data)
    t.forward_input_image(0, 0)
    image_out = t.get_output(0)
    assert image_out.get_image() is not None

    # Output colormap
    t.set_output_color_map(0, 0, [], True)

    # Method to override
    t.graphics_changed()
    t.global_input_changed(False)
    t.get_progress_steps()
    t.emit_add_sub_progress_steps(10)
    t.emit_step_progress()
    t.emit_graphics_context_changed()
    t.emit_output_changed()
    t.execute_actions(core.ActionFlag.APPLY_VOLUME)

    # Print
    logger.warning(t)


def test_cpp_2d_image_interactive_task():
    logger.warning("===== Test: C2dImageInteractiveTask =====")

    # Default ctor
    t = dataprocess.C2dImageInteractiveTask()
    assert t.type == core.TaskType.IMAGE_PROCESS_2D
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Ctor with name
    name = "Blur"
    t = dataprocess.C2dImageInteractiveTask(name)
    assert t.type == core.TaskType.IMAGE_PROCESS_2D
    assert t.name == name
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Interaction layer
    t.set_active(True)
    t.create_interaction_mask(512, 512)
    mask = t.get_interaction_mask()
    assert mask is not None
    t.compute_blobs()
    objects = t.get_blobs()
    assert len(objects) == 0
    t.clear_interaction_layer()

    # Run
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.begin_task_run()
    t.run()
    t.stop()
    t.end_task_run()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")

    # Method to override
    t.graphics_changed()
    t.global_input_changed(False)
    t.get_progress_steps()
    t.emit_add_sub_progress_steps(10)
    t.emit_step_progress()
    t.emit_graphics_context_changed()
    t.emit_output_changed()
    t.execute_actions(core.ActionFlag.APPLY_VOLUME)


def test_cpp_video_task():
    logger.warning("===== Test: CVideoTask =====")

    # Default ctor
    t = dataprocess.CVideoTask()
    assert t.type == core.TaskType.VIDEO
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Ctor with name
    name = "Blur"
    t = dataprocess.CVideoTask(name)
    assert t.type == core.TaskType.VIDEO
    assert t.name == name
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Run
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.begin_task_run()
    t.run()
    t.stop()
    t.end_task_run()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")

    # Method to override
    t.notify_video_start(100)
    t.notify_video_end()
    t.graphics_changed()
    t.global_input_changed(False)
    t.get_progress_steps()
    t.emit_add_sub_progress_steps(10)
    t.emit_step_progress()
    t.emit_graphics_context_changed()
    t.emit_output_changed()
    t.execute_actions(core.ActionFlag.APPLY_VOLUME)


def test_cpp_video_of_task():
    logger.warning("===== Test: CVideoOFTask =====")

    # Default ctor
    t = dataprocess.CVideoOFTask()
    assert t.type == core.TaskType.VIDEO
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Ctor with name
    name = "Optical Flow"
    t = dataprocess.CVideoOFTask(name)
    assert t.type == core.TaskType.VIDEO
    assert t.name == name
    assert t.get_input_count() == 2
    assert t.get_output_count() == 1

    # Visualization methods
    flow = np.ones((512, 512, 2), dtype=np.single)
    flow_map = t.flow_to_display(flow)
    assert flow_map is not None
    flow_map_with_vectors = t.draw_opt_flow_map(flow, flow_map, 1)
    assert flow_map_with_vectors is not None

    # Run
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.begin_task_run()
    t.run()
    t.stop()
    t.end_task_run()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")

    # Method to override
    t.notify_video_start(100)
    t.notify_video_end()
    t.graphics_changed()
    t.global_input_changed(False)
    t.get_progress_steps()
    t.emit_add_sub_progress_steps(10)
    t.emit_step_progress()
    t.emit_graphics_context_changed()
    t.emit_output_changed()
    t.execute_actions(core.ActionFlag.APPLY_VOLUME)


def test_cpp_video_tracking_task():
    logger.warning("===== Test: CVideoTrackingTask =====")
    image_path = os.path.join(tests.get_test_image_directory(), "Lena.png")
    image_io = dataio.CDataImageIO(image_path)
    image_data = image_io.read()
    h, w, c = image_data.shape

    # Default ctor
    t = dataprocess.CVideoTrackingTask()
    assert t.type == core.TaskType.VIDEO
    assert t.get_input_count() == 2
    assert t.get_output_count() == 4

    # Ctor with name
    name = "Object tracking"
    t = dataprocess.CVideoTrackingTask(name)
    assert t.type == core.TaskType.VIDEO
    assert t.name == name
    assert t.get_input_count() == 2
    assert t.get_output_count() == 4

    # Run
    image_in = t.get_input(0)
    image_in.set_image(image_data)
    graphics_in = t.get_input(1)
    items = []
    rect = core.CGraphicsRectangle(0, 60, 100, 50)
    items.append(rect)
    graphics_in.set_items(items)
    t.set_roi_to_track()
    t.notify_video_start(100)
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.begin_task_run()
    t.run()
    t.stop()
    t.end_task_run()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")
    t.manage_outputs()

    # Method to override
    t.notify_video_end()
    t.graphics_changed()
    t.global_input_changed(False)
    t.get_progress_steps()
    t.emit_add_sub_progress_steps(10)
    t.emit_step_progress()
    t.emit_graphics_context_changed()
    t.emit_output_changed()
    t.execute_actions(core.ActionFlag.APPLY_VOLUME)


def test_cpp_dnn_train_task():
    logger.warning("===== Test: CDnnTrainTask =====")

    # Default ctor
    t = dataprocess.CDnnTrainTask()
    assert t.type == core.TaskType.DNN_TRAIN
    assert t.get_input_count() == 0
    assert t.get_output_count() == 0

    # Ctor with name
    name = "DNN"
    t = dataprocess.CDnnTrainTask(name)
    assert t.type == core.TaskType.DNN_TRAIN
    assert t.name == name
    assert t.get_input_count() == 0
    assert t.get_output_count() == 0

    # Ctor with name and parameter object
    param = core.CWorkflowTaskParam()
    t = dataprocess.CDnnTrainTask(name, param)
    assert t.type == core.TaskType.DNN_TRAIN
    assert t.name == name
    assert t.get_input_count() == 0
    assert t.get_output_count() == 0

    # Enable DNN logging
    t.enable_mlflow(True)
    t.enable_tensorboard(True)

    # Run
    logger.warning(f"Progress steps: {t.get_progress_steps()}")
    t.begin_task_run()
    t.run()
    t.stop()
    t.end_task_run()
    logger.warning(f"Elapsed time: {t.get_elapsed_time()}")

    # Method to override
    t.get_progress_steps()
    t.emit_add_sub_progress_steps(10)
    t.emit_step_progress()
    t.emit_output_changed()
    t.execute_actions(core.ActionFlag.APPLY_VOLUME)


def test_task_parameters():
    logger.warning("===== Test: set task parameters =====")
    algo = task.create(name="ocv_box_filter")
    params = algo.get_parameters()
    assert len(params) > 0

    logger.warning("----- Manually set some of the parameters from existing values")
    new_params = {
        "kSizeWidth": "31",
        "kSizeHeight": "33",
    }
    algo.set_parameters(new_params)
    logger.warning(algo.get_param_object())
    params = algo.get_parameters()
    assert len(params) > 0
    assert params["kSizeWidth"] == "31"
    assert params["kSizeHeight"] == "33"

    logger.warning("----- Manually set all parameters from dict")
    new_params = {
        "kSizeWidth": "29",
        "kSizeHeight": "29",
        "borderType": "4",
        "anchorX": "-1",
        "anchorY": "-1",
        "bNormalize": "1",
        "ddepth": "-1"
    }
    algo.set_parameters(new_params)
    logger.warning(algo.get_param_object())
    params = algo.get_parameters()
    assert len(params) > 0
    assert params["kSizeWidth"] == "29"
    assert params["kSizeHeight"] == "29"
    assert params["borderType"] == "4"
    assert params["anchorX"] == "-1"
    assert params["anchorY"] == "-1"
    assert params["bNormalize"] == "1"
    assert params["ddepth"] == "-1"


def test_task_is_stopped():
    logger.warning("===== Test: CWorkflowTask.is_stopped() =====")
    t = core.CWorkflowTask("MyTask")
    assert not t.is_stopped()
    t.stop()
    assert t.is_stopped()
    # A new run resets the flag
    t.begin_task_run()
    assert not t.is_stopped()
    t.end_task_run()


class _PollingTask(core.CWorkflowTask):
    """Long-running Python task that exits as soon as a stop is requested."""

    def __init__(self, name: str):
        core.CWorkflowTask.__init__(self, name)
        self.started = threading.Event()
        self.stopped_early = False

    def run(self):
        self.begin_task_run()
        self.started.set()
        deadline = time.perf_counter() + 10.0
        while time.perf_counter() < deadline:
            if self.is_stopped():
                self.stopped_early = True
                break
            time.sleep(0.01)
        self.end_task_run()


def test_task_is_stopped_in_workflow():
    logger.warning("===== Test: CWorkflow.stop() seen by a task polling is_stopped() =====")
    from ikomia.dataprocess import workflow

    wf = workflow.create("StopTest")
    polling_task = _PollingTask("polling_task")
    wf.add_task(task=polling_task)

    start = time.perf_counter()
    try:
        with wf.run_in_thread():
            assert polling_task.started.wait(timeout=5.0), "task did not start"
            wf.stop()
    except RuntimeError:
        pass  # the workflow may report the cancellation
    elapsed = time.perf_counter() - start

    assert polling_task.stopped_early, "the task never saw the stop request"
    assert elapsed < 5.0, f"workflow took {elapsed:.1f}s to stop"


class _CountingTask(core.CWorkflowTask):
    """Instant Python task that counts its runs."""

    def __init__(self, name: str):
        core.CWorkflowTask.__init__(self, name)
        self.run_count = 0

    def run(self):
        self.begin_task_run()
        self.run_count += 1
        self.end_task_run()


def test_workflow_stop_while_idle_does_not_cancel_next_run():
    logger.warning("===== Test: CWorkflow.stop() while idle does not cancel the next run =====")
    from ikomia.dataprocess import workflow

    wf = workflow.create("IdleStopTest")
    counting_task = _CountingTask("counting_task")
    wf.add_task(task=counting_task)

    wf.stop()
    assert wf.is_stopped()
    wf.run()  # used to raise "Workflow stop requested by user"
    assert counting_task.run_count == 1
    assert not wf.is_stopped()


def test_workflow_stop_skips_pending_tasks():
    logger.warning("===== Test: CWorkflow.stop() skips the tasks not started yet =====")
    from ikomia.dataprocess import workflow

    wf = workflow.create("PendingStopTest")
    polling_task = _PollingTask("polling_task")
    counting_task = _CountingTask("counting_task")
    wf.add_task(task=polling_task)
    wf.add_task(task=counting_task)

    try:
        with wf.run_in_thread():
            assert polling_task.started.wait(timeout=5.0), "task did not start"
            wf.stop()
    except RuntimeError:
        pass  # the workflow reports the cancellation

    assert polling_task.stopped_early
    assert counting_task.run_count == 0, "a task started after the stop request"
    # The stopped task's own flag is cleared by its next begin_task_run()
    assert polling_task.is_stopped()
    polling_task.begin_task_run()
    assert not polling_task.is_stopped()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wgisd_dir",
                        type=str,
                        default="/home/ludo/Images/Datasets/wgisd",
                        help="Classification datatset folder")
    parser.add_argument("--tests",
                        type=str,
                        default='all',
                        help="List of tests to execute (comma-separated string, default=all)")

    opt = parser.parse_args()
    running_tests = opt.tests.split(',')

    if 'all' in running_tests or 'cpp_base_class' in running_tests:
        test_cpp_base_class()
    if 'all' in running_tests or 'cpp_2d_image_task' in running_tests:
        test_cpp_2d_image_task()
    if 'all' in running_tests or 'cpp_2d_image_interactive_task' in running_tests:
        test_cpp_2d_image_interactive_task()
    if 'all' in running_tests or 'cpp_video_task' in running_tests:
        test_cpp_video_task()
    if 'all' in running_tests or 'cpp_video_of_task' in running_tests:
        test_cpp_video_of_task()
    if 'all' in running_tests or 'cpp_video_tracking_task' in running_tests:
        test_cpp_video_tracking_task()
    if 'all' in running_tests or 'cpp_dnn_train_task' in running_tests:
        test_cpp_dnn_train_task()
    if 'all' in running_tests or 'parameters' in running_tests:
        test_task_parameters()
    if 'all' in running_tests or 'is_stopped' in running_tests:
        test_task_is_stopped()
        test_task_is_stopped_in_workflow()
        test_workflow_stop_while_idle_does_not_cancel_next_run()
        test_workflow_stop_skips_pending_tasks()
