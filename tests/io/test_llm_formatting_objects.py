# Copyright (C) 2021 Ikomia SAS
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import json
from types import SimpleNamespace

import numpy as np
import pytest

from ikomia.core import CPointF
from ikomia.dataprocess import CInstanceSegmentationIO, CKeypointsIO, CObjectDetectionIO
from ikomia.dataprocess.io.llm import LlmFormatOptions, LlmInputTextContent, to_llm_content
from ikomia.dataprocess.io.llm.formatting import select_objects
from ikomia.dataprocess.io.llm.formatting.objects import summarize_labels
from ikomia.dataprocess.io.llm.formatting.text import format_box, format_conf, format_polygon

RED = [255, 0, 0]


def _text(obj, options: LlmFormatOptions | None = None) -> str:
    parts = to_llm_content(obj, options)
    assert len(parts) == 1
    assert isinstance(parts[0], LlmInputTextContent)
    return parts[0].text


def _detection_io() -> CObjectDetectionIO:
    det = CObjectDetectionIO()
    det.add_object(0, "person", 0.92, 10.0, 21.0, 100.0, 201.0, RED)
    det.add_object(1, "dog", 0.5, 300.0, 200.0, 50.0, 40.0, RED)
    det.add_object(2, "person", 0.41, 400.0, 80.0, 60.0, 180.0, RED)
    return det


# --- Helpers ---


def test_select_objects_keeps_all_when_under_limit():
    objects = [SimpleNamespace(confidence=c) for c in (0.1, 0.9, 0.5)]
    assert select_objects(objects, 3) == list(enumerate(objects, start=1))
    assert select_objects(objects, None) == list(enumerate(objects, start=1))


def test_select_objects_keeps_highest_confidence_without_renumbering():
    objects = [SimpleNamespace(confidence=c) for c in (0.1, 0.9, 0.5, 0.9, 0.2)]
    assert [n for n, _ in select_objects(objects, 3)] == [2, 3, 4]
    # Ties: lower index first
    assert [n for n, _ in select_objects(objects, 1)] == [2]
    assert select_objects(objects, 0) == []


def test_summarize_labels():
    objects = [SimpleNamespace(label=label) for label in ("dog", "person", "cat", "person", "")]
    assert summarize_labels(objects) == "person ×2, cat ×1, dog ×1, unlabeled ×1"
    assert summarize_labels([]) == ""


def test_format_box_and_conf():
    assert format_box([10.4, 21.5, 99.6, 201.0]) == "box=[10,22,100,201]"
    assert format_box([50.0, 60.0, 20.0, 10.0, 30.0]) == "obox=[50,60,20,10,30°]"
    assert format_box([50.0, 60.0, 20.0, 10.0, 12.34]) == "obox=[50,60,20,10,12.3°]"
    assert format_conf(0.5, 2) == "0.50"
    assert format_conf(0.926, 1) == "0.9"


# --- Object detection ---


def test_detection_text():
    assert _text(_detection_io()) == (
        "Object detection: 3 objects (person ×2, dog ×1). Boxes are [x, y, width, height] in pixels.\n"
        "#1 person 0.92 box=[10,21,100,201]\n"
        "#2 dog 0.50 box=[300,200,50,40]\n"
        "#3 person 0.41 box=[400,80,60,180]"
    )


def test_detection_single_object():
    det = CObjectDetectionIO()
    det.add_object(0, "cat", 0.7, 1.0, 2.0, 3.0, 4.0, RED)
    assert _text(det) == (
        "Object detection: 1 object (cat ×1). Boxes are [x, y, width, height] in pixels.\n"
        "#1 cat 0.70 box=[1,2,3,4]"
    )


def test_detection_empty():
    assert _text(CObjectDetectionIO()) == "Object detection: no objects."


def test_detection_truncated():
    det = CObjectDetectionIO()
    confidences = [((i * 37) % 60) / 60 for i in range(60)]  # distinct, shuffled
    for i, conf in enumerate(confidences):
        det.add_object(i, "car", conf, float(i), 0.0, 1.0, 1.0, RED)

    lines = _text(det, LlmFormatOptions(max_objects=50)).split("\n")

    assert lines[0].startswith("Object detection: 60 objects (car ×60).")
    listed = [int(line.split()[0][1:]) for line in lines[1:-1]]
    expected = sorted(sorted(range(1, 61), key=lambda n: -confidences[n - 1])[:50])
    assert listed == expected
    assert lines[-1] == "… 10 more objects not listed (lowest confidence)."


def test_detection_truncated_singular():
    lines = _text(_detection_io(), LlmFormatOptions(max_objects=2)).split("\n")
    assert lines[1:] == [
        "#1 person 0.92 box=[10,21,100,201]",
        "#2 dog 0.50 box=[300,200,50,40]",
        "… 1 more object not listed (lowest confidence).",
    ]


def test_detection_max_objects_none_lists_all():
    det = CObjectDetectionIO()
    for i in range(60):
        det.add_object(i, "car", 0.5, float(i), 0.0, 1.0, 1.0, RED)
    assert len(_text(det, LlmFormatOptions(max_objects=None)).split("\n")) == 61


def test_detection_oriented_boxes():
    det = CObjectDetectionIO()
    det.add_object(0, "ship", 0.8, 50.0, 60.0, 20.0, 10.0, 30.0, RED)
    assert _text(det) == (
        "Object detection: 1 object (ship ×1). Boxes are [cx, cy, width, height, angle] in pixels and degrees.\n"
        "#1 ship 0.80 obox=[50,60,20,10,30°]"
    )


def test_detection_mixed_boxes():
    det = CObjectDetectionIO()
    det.add_object(0, "ship", 0.8, 50.0, 60.0, 20.0, 10.0, 30.0, RED)
    det.add_object(1, "buoy", 0.6, 1.0, 2.0, 3.0, 4.0, RED)
    lines = _text(det).split("\n")
    assert "(box) are [x, y, width, height]" in lines[0]
    assert "(obox) are [cx, cy, width, height, angle]" in lines[0]
    assert lines[1:] == ["#1 ship 0.80 obox=[50,60,20,10,30°]", "#2 buoy 0.60 box=[1,2,3,4]"]


def test_detection_much_shorter_than_json():
    det = CObjectDetectionIO()
    for i in range(50):
        det.add_object(i, "person", 0.5 + i / 100, 10.0 * i, 20.0, 30.0, 40.0, RED)
    assert 3 * len(_text(det)) <= len(det.to_json(["json_format", "compact"]))


# --- Instance segmentation ---


def _segmentation_io() -> CInstanceSegmentationIO:
    iseg = CInstanceSegmentationIO()
    iseg.init("test", 0, 40, 30)
    mask = np.zeros((30, 40), dtype=np.uint8)
    mask[5:15, 10:30] = 1
    iseg.add_object(0, 0, 1, "dog", 0.8, 10.0, 5.0, 20.0, 10.0, mask, RED)
    mask = np.zeros((30, 40), dtype=np.uint8)
    mask[20:25, 2:6] = 1
    iseg.add_object(1, 0, 2, "cat", 0.6, 2.0, 20.0, 4.0, 5.0, mask, RED)
    return iseg


def test_instance_segmentation_text():
    assert _text(_segmentation_io()) == (
        "Instance segmentation: 2 objects (cat ×1, dog ×1). Boxes are [x, y, width, height] in pixels.\n"
        "#1 dog 0.80 box=[10,5,20,10] area=200px\n"
        "#2 cat 0.60 box=[2,20,4,5] area=20px"
    )


def test_instance_segmentation_with_masks():
    lines = _text(_segmentation_io(), LlmFormatOptions(include_masks=True)).split("\n")
    assert lines[1] == "#1 dog 0.80 box=[10,5,20,10] area=200px polygon=[[10,5],[10,14],[29,14],[29,5]]"
    assert lines[2] == "#2 cat 0.60 box=[2,20,4,5] area=20px polygon=[[2,20],[2,24],[5,24],[5,20]]"


def test_instance_segmentation_mask_keeps_largest_contour():
    iseg = CInstanceSegmentationIO()
    iseg.init("test", 0, 40, 30)
    mask = np.zeros((30, 40), dtype=np.uint8)
    mask[20:25, 2:6] = 1  # small blob
    mask[5:15, 10:30] = 1  # large blob, with a hole
    mask[8:11, 15:20] = 0
    iseg.add_object(0, 0, 1, "dog", 0.8, 2.0, 5.0, 28.0, 20.0, mask, RED)
    line = _text(iseg, LlmFormatOptions(include_masks=True)).split("\n")[1]
    assert line.endswith("polygon=[[10,5],[10,14],[29,14],[29,5]]")


def _polygon(text: str) -> list[list[int]]:
    return json.loads(text.split(" polygon=")[1].split()[0])


def _ball_io(radius: int) -> CInstanceSegmentationIO:
    size = 2 * radius + 40
    iseg = CInstanceSegmentationIO()
    iseg.init("test", 0, size, size)
    yy, xx = np.mgrid[:size, :size]
    mask = (((xx - size / 2) ** 2 + (yy - size / 2) ** 2) < radius**2).astype(np.uint8)
    iseg.add_object(0, 0, 1, "ball", 0.9, 20.0, 20.0, 2.0 * radius, 2.0 * radius, mask, RED)
    return iseg


def test_instance_segmentation_polygon_points_capped():
    options = LlmFormatOptions(include_masks=True, max_polygon_points=8)
    assert len(_polygon(_text(_ball_io(80), options))) == 8


def test_instance_segmentation_polygon_size_independent():
    # From radius 60 to 500 the contour has 7x more vertices, the polygon barely more points
    options = LlmFormatOptions(include_masks=True)
    small = len(_polygon(_text(_ball_io(60), options)))
    large = len(_polygon(_text(_ball_io(500), options)))
    assert 12 <= small <= large <= 1.5 * small


def test_instance_segmentation_thin_object_keeps_its_width():
    iseg = CInstanceSegmentationIO()
    iseg.init("test", 0, 400, 20)
    mask = np.zeros((20, 400), dtype=np.uint8)
    mask[8:11, 20:380] = 1  # 3 px wide, 360 px long
    iseg.add_object(0, 0, 1, "pole", 0.9, 20.0, 8.0, 360.0, 3.0, mask, RED)
    polygon = _polygon(_text(iseg, LlmFormatOptions(include_masks=True)))
    assert len(polygon) == 4
    assert {y for _, y in polygon} == {8, 10}


def test_instance_segmentation_polygon_tolerance():
    coarse = len(_polygon(_text(_ball_io(80), LlmFormatOptions(include_masks=True, polygon_tolerance=0.05))))
    fine = len(_polygon(_text(_ball_io(80), LlmFormatOptions(include_masks=True, polygon_tolerance=0.002))))
    assert coarse < fine <= 64


def test_instance_segmentation_masks_off_by_default():
    assert "polygon=" not in _text(_segmentation_io())


def test_format_polygon():
    square = [(0.0, 0.0), (0.0, 9.6), (0.2, 10.0), (10.0, 10.0), (10.0, 0.0), (0.0, 0.0)]
    assert format_polygon(square) == "polygon=[[0,0],[0,10],[10,10],[10,0]]"


def test_instance_segmentation_empty():
    iseg = CInstanceSegmentationIO()
    iseg.init("test", 0, 40, 30)
    assert _text(iseg) == "Instance segmentation: no objects."


# --- Keypoints ---


def _keypoints_io(names: list[str] | None = None) -> CKeypointsIO:
    kp = CKeypointsIO()
    if names is not None:
        kp.set_keypoint_names(names)
    kp.add_object(0, "person", 0.9, 0.0, 0.0, 10.0, 10.0, [(0, CPointF(1.0, 2.0)), (1, CPointF(4.4, 5.6))], RED)
    return kp


def test_keypoints_with_names():
    assert _text(_keypoints_io(["nose", "left_eye"])) == (
        "Keypoints: 1 object (person ×1). Boxes are [x, y, width, height] in pixels; points are (x, y).\n"
        "#1 person 0.90 box=[0,0,10,10] nose=(1,2) left_eye=(4,6)"
    )


def test_keypoints_without_names():
    assert _text(_keypoints_io()).split("\n")[1] == "#1 person 0.90 box=[0,0,10,10] p0=(1,2) p1=(4,6)"


def test_keypoints_with_missing_names():
    assert _text(_keypoints_io(["nose"])).split("\n")[1] == "#1 person 0.90 box=[0,0,10,10] nose=(1,2) p1=(4,6)"


def test_keypoints_empty():
    assert _text(CKeypointsIO()) == "Keypoints: no objects."


# --- Options ---


@pytest.mark.parametrize(
    "kwargs",
    [{"max_objects": -1}, {"decimals": -1}, {"max_polygon_points": 2}, {"polygon_tolerance": -0.1}],
)
def test_invalid_object_options(kwargs):
    with pytest.raises(ValueError):
        LlmFormatOptions(**kwargs)


def test_objects_in_a_list_keep_their_own_text():
    parts = to_llm_content([_detection_io(), "caption"])
    assert parts[0].text.startswith("Object detection: 3 objects")
    assert parts[1].text == "caption"
