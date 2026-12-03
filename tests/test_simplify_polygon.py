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

"""Tests of the CGraphicsConversion.simplify_polygon binding (Douglas-Peucker, IkomiaCore)."""

import time

import numpy as np
import pytest

from ikomia.core import CGraphicsConversion, CPointF


def _simplify(points, tolerance: float, max_points: int = 0) -> list[tuple[float, float]]:
    result = CGraphicsConversion.simplify_polygon([CPointF(x, y) for x, y in points], tolerance, max_points)
    return [(p.x, p.y) for p in result]


def _max_error(original, simplified) -> float:
    """Largest distance from an original vertex to the simplified closed polygon."""
    pts = np.asarray(original, dtype=float)
    ring = np.asarray(simplified + simplified[:1], dtype=float)
    best = np.full(len(pts), np.inf)
    for a, b in zip(ring[:-1], ring[1:]):
        ab = b - a
        t = np.clip((pts - a) @ ab / max(float(ab @ ab), 1e-12), 0.0, 1.0)
        best = np.minimum(best, np.linalg.norm(pts - (a + t[:, None] * ab), axis=1))
    return float(best.max())


def _square_with_collinear_points(n: int = 10) -> list[tuple[float, float]]:
    side = [float(i) for i in range(n)]
    return (
        [(x, 0.0) for x in side]
        + [(float(n), y) for y in side]
        + [(float(n) - x, float(n)) for x in side]
        + [(0.0, float(n) - y) for y in side]
    )


def _star(points: int = 500) -> list[tuple[float, float]]:
    angles = np.linspace(0, 2 * np.pi, points, endpoint=False)
    radius = 150 + 110 * np.cos(5 * angles)
    # float32 values: CPointF stores floats
    xs, ys = radius * np.cos(angles), radius * np.sin(angles)
    return [(float(np.float32(x)), float(np.float32(y))) for x, y in zip(xs, ys)]


def test_collinear_points_removed():
    corners = {(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)}
    result = _simplify(_square_with_collinear_points(), 0.0)
    assert len(result) == 4
    assert set(result) == corners


def test_duplicates_and_closing_point_removed():
    points = [(0.0, 0.0), (0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0), (0.0, 0.0)]
    assert sorted(_simplify(points, 0.0)) == [(0.0, 0.0), (0.0, 5.0), (5.0, 0.0), (5.0, 5.0)]


@pytest.mark.parametrize("tolerance", [0.5, 2.0, 8.0])
def test_error_within_tolerance(tolerance):
    star = _star()
    simplified = _simplify(star, tolerance)
    assert len(simplified) < len(star)
    assert _max_error(star, simplified) <= tolerance + 1e-3


def test_larger_tolerance_keeps_fewer_points():
    star = _star()
    counts = [len(_simplify(star, t)) for t in (0.5, 2.0, 8.0)]
    assert counts == sorted(counts, reverse=True)
    assert counts[0] > counts[-1]


def test_max_points():
    star = _star()
    simplified = _simplify(star, 0.0, max_points=10)
    assert 8 <= len(simplified) <= 10
    # The outline of a star: its 5 tips (radius 260) are kept
    radii = sorted(np.hypot(*zip(*simplified)), reverse=True)
    assert all(r >= 250 for r in radii[:5])
    # The cap raises the tolerance just enough
    assert _max_error(star, simplified) < 0.5 * _max_error(star, _simplify(star, 0.0, max_points=5))
    # No cap
    assert len(_simplify(star, 0.0, max_points=0)) == len(_simplify(star, 0.0))


def test_max_points_below_three_raised_to_three():
    assert len(_simplify(_star(), 0.0, max_points=1)) <= 3


def test_points_kept_in_cyclic_input_order():
    star = _star()
    indices = [star.index(p) for p in _simplify(star, 2.0)]
    start = indices.index(min(indices))
    assert indices[start:] + indices[:start] == sorted(indices)


def test_small_inputs():
    assert _simplify([], 1.0) == []
    assert sorted(_simplify([(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)], 5.0)) == [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0)]


def test_long_contour_is_fast():
    angles = np.linspace(0, 2 * np.pi, 20000, endpoint=False)
    circle = [CPointF(float(np.cos(a) * 1000), float(np.sin(a) * 1000 + 100 * np.cos(9 * a))) for a in angles]
    start = time.perf_counter()
    result = CGraphicsConversion.simplify_polygon(circle, 1.0, 64)
    elapsed = time.perf_counter() - start
    assert 3 < len(result) <= 64
    assert elapsed < 0.1
