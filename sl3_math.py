## sl3_math.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.


from __future__ import annotations

from mathutils import Vector


def intersect_lines_2d(p1: Vector, p2: Vector, p3: Vector, p4: Vector) -> Vector | None:
    """
    Returns intersection point of infinite lines p1->p2 and p3->p4 in 2D,
    or None if parallel/degenerate.
    """
    x1, y1 = p1.x, p1.y
    x2, y2 = p2.x, p2.y
    x3, y3 = p3.x, p3.y
    x4, y4 = p4.x, p4.y

    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return None

    px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / den
    py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / den
    return Vector((px, py))


def clamp_uv(u: float, v: float) -> tuple[float, float]:
    return (min(1.0, max(0.0, u)), min(1.0, max(0.0, v)))
