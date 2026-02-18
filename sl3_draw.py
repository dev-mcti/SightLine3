## sl3_draw.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.


from __future__ import annotations

import bpy
import gpu
from math import cos, sin, tau
from mathutils import Vector
from gpu_extras.batch import batch_for_shader
from bpy_extras.view3d_utils import location_3d_to_region_2d

from .sl3_state import get_sl3_settings, get_active_camera, ensure_default_principal_point

try:
    from .sl3_state import ensure_default_outer_z  # optional (newer builds)
except Exception:  # pragma: no cover
    def ensure_default_outer_z(_s_cam) -> None:
        return
from . import sl3_report

_SHADER = gpu.shader.from_builtin('UNIFORM_COLOR')



# ------------------------------------------------------------------
# World VP Target Latch (side-effect free)
# ------------------------------------------------------------------
# Keeps the last valid on-screen target for each camera so VP targets do not
# visually vanish when the true VP goes to infinity (near-parallel lines).
# IMPORTANT: This cache is Python-only and never writes into Blender data.
_WORLD_VP_LATCH = {}  # key -> {'x': Vector2d, 'y': Vector2d}

def _world_vp_latch_key(cam_obj) -> int:
    try:
        return int(cam_obj.as_pointer()) if cam_obj is not None else 0
    except Exception:
        return id(cam_obj)

# ------------------------------------------------------------
# Basic 2D primitives (POST_PIXEL guides)
# ------------------------------------------------------------

def _draw_line(p0: Vector, p1: Vector, color=(1, 1, 1, 0.8), width=1.0):
    gpu.state.line_width_set(width)
    _SHADER.bind()
    _SHADER.uniform_float("color", color)
    batch = batch_for_shader(_SHADER, 'LINES', {"pos": (p0, p1)})
    batch.draw(_SHADER)


def _draw_dotted_line(p0: Vector, p1: Vector, color=(1, 1, 1, 0.6), width=1.0, dash_px=8.0, gap_px=6.0):
    v = p1 - p0
    L = v.length
    if L <= 1e-5:
        return
    d = v / L
    step = dash_px + gap_px
    t = 0.0
    while t < L:
        a = p0 + d * t
        b = p0 + d * min(t + dash_px, L)
        _draw_line(a, b, color=color, width=width)
        t += step


def _draw_square(p: Vector, color=(1, 1, 1, 1), r=4.0):
    x, y = p.x, p.y
    pts = (
        (x - r, y - r),
        (x + r, y - r),
        (x + r, y + r),
        (x - r, y + r),
    )
    _SHADER.bind()
    _SHADER.uniform_float("color", color)
    batch = batch_for_shader(_SHADER, 'TRI_FAN', {"pos": pts})
    batch.draw(_SHADER)


def _draw_circle_filled(p: Vector, radius: float, color=(1, 1, 1, 1), segments: int = 20):
    x0, y0 = p.x, p.y
    pts = [(x0, y0)]
    for i in range(segments + 1):
        a = (i / segments) * tau
        pts.append((x0 + cos(a) * radius, y0 + sin(a) * radius))
    _SHADER.bind()
    _SHADER.uniform_float("color", color)
    batch = batch_for_shader(_SHADER, 'TRI_FAN', {"pos": pts})
    batch.draw(_SHADER)


def _draw_circle_outline(p: Vector, radius: float, color=(1, 1, 1, 1), width: float = 1.6, segments: int = 28):
    x0, y0 = p.x, p.y
    pts = []
    for i in range(segments + 1):
        a = (i / segments) * tau
        pts.append((x0 + cos(a) * radius, y0 + sin(a) * radius))
    gpu.state.line_width_set(width)
    _SHADER.bind()
    _SHADER.uniform_float("color", color)
    batch = batch_for_shader(_SHADER, 'LINE_STRIP', {"pos": pts})
    batch.draw(_SHADER)


def _active_color(settings, handle_id: str, base, active):
    return active if settings.active_handle == handle_id else base


# ------------------------------------------------------------
# Camera frame helpers
# ------------------------------------------------------------

def _camera_frame_rect(context, cam_obj) -> tuple[Vector, Vector] | None:
    region = context.region
    rv3d = context.region_data
    if not region or not rv3d or not cam_obj:
        return None

    corners_cam = cam_obj.data.view_frame(scene=context.scene)
    corners_world = [(cam_obj.matrix_world @ c) for c in corners_cam]

    pts = []
    for w in corners_world:
        p2d = location_3d_to_region_2d(region, rv3d, w)
        if p2d is not None:
            pts.append(Vector((p2d.x, p2d.y)))

    if len(pts) < 4:
        return None

    min_x = min(p.x for p in pts)
    max_x = max(p.x for p in pts)
    min_y = min(p.y for p in pts)
    max_y = max(p.y for p in pts)

    if (max_x - min_x) < 2 or (max_y - min_y) < 2:
        return None

    return Vector((min_x, min_y)), Vector((max_x, max_y))


def _uv_to_frame_xy(frame_min: Vector, frame_max: Vector, uv: Vector) -> Vector:
    w = frame_max.x - frame_min.x
    h = frame_max.y - frame_min.y
    return Vector((frame_min.x + uv.x * w, frame_min.y + uv.y * h))


def _line_intersection_2d(p1: Vector, p2: Vector, p3: Vector, p4: Vector) -> Vector | None:
    x1, y1 = p1.x, p1.y
    x2, y2 = p2.x, p2.y
    x3, y3 = p3.x, p3.y
    x4, y4 = p4.x, p4.y
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-9:
        return None
    px = ((x1*y2 - y1*x2)*(x3 - x4) - (x1 - x2)*(x3*y4 - y3*x4)) / den
    py = ((x1*y2 - y1*x2)*(y3 - y4) - (y1 - y2)*(x3*y4 - y3*x4)) / den
    return Vector((px, py))


def _infinite_line_region_span(p: Vector, q: Vector, w: float, h: float) -> tuple[Vector, Vector] | None:
    d = q - p
    if d.length < 1e-9:
        return None

    edges = [
        (Vector((0.0, 0.0)), Vector((w, 0.0))),
        (Vector((w, 0.0)), Vector((w, h))),
        (Vector((w, h)), Vector((0.0, h))),
        (Vector((0.0, h)), Vector((0.0, 0.0))),
    ]

    hits = []
    for a, b in edges:
        hit = _line_intersection_2d(p, q, a, b)
        if hit is None:
            continue
        if (min(a.x, b.x) - 1e-4) <= hit.x <= (max(a.x, b.x) + 1e-4) and (min(a.y, b.y) - 1e-4) <= hit.y <= (max(a.y, b.y) + 1e-4):
            hits.append(hit)

    uniq = []
    for hpt in hits:
        if all((hpt - u).length > 0.5 for u in uniq):
            uniq.append(hpt)

    if len(uniq) < 2:
        return None

    best_a, best_b = uniq[0], uniq[1]
    best_d2 = (best_a - best_b).length_squared
    for i in range(len(uniq)):
        for j in range(i + 1, len(uniq)):
            d2 = (uniq[i] - uniq[j]).length_squared
            if d2 > best_d2:
                best_d2 = d2
                best_a, best_b = uniq[i], uniq[j]

    return best_a, best_b


def _draw_extension_toward(p_from: Vector, p_to: Vector, extend_px: float, color, width: float):
    d = (p_to - p_from)
    if d.length < 1e-6:
        return
    d.normalize()
    p_ext = p_from + d * float(extend_px)
    _draw_line(p_from, p_ext, color=color, width=width)


# ------------------------------------------------------------------
# ------------------------------------------------------------------

def _image_shader():
    """Return a built-in image shader that supports an RGBA color multiplier when possible."""
    # Blender versions vary; try COLOR variants first so we can control alpha.
    for name in ('2D_IMAGE_COLOR', 'IMAGE_COLOR', '2D_IMAGE', 'IMAGE'):
        try:
            return gpu.shader.from_builtin(name)
        except Exception:
            continue
    return None


def _project_world_point_2d(region, rv3d, p_world: Vector) -> Vector | None:
    p2d = location_3d_to_region_2d(region, rv3d, p_world)
    if p2d is None:
        return None
    return Vector((p2d.x, p2d.y))



def _resolve_anchor_target_world_for_draw(s_cam) -> Vector:
    """Return the active 'anchor' world position for overlays.

    Mirrors the solver's anchor behavior:
    - If an Anchor Target object is set, use its world-space location.
    - Otherwise default to world origin.
    """
    try:
        obj = getattr(s_cam, "anchor_target_obj", None)
    except Exception:
        obj = None

    if obj:
        try:
            return Vector(obj.matrix_world.translation)
        except Exception:
            try:
                return Vector(obj.location)
            except Exception:
                pass

    return Vector((0.0, 0.0, 0.0))

def _world_vp_target_2d(context, dir_world: Vector, perp_world: Vector, d_far: float = 1000.0, origin_world: Vector | None = None) -> Vector | None:
    region = context.region
    rv3d = context.region_data
    if not region or not rv3d:
        return None

    dir_world = Vector(dir_world)
    perp_world = Vector(perp_world)
    if dir_world.length < 1e-9 or perp_world.length < 1e-9:
        return None

    dir_world.normalize()
    perp_world.normalize()

    p0 = Vector(origin_world) if origin_world is not None else Vector((0.0, 0.0, 0.0))
    p1 = p0 + perp_world

    q0 = p0 + dir_world * float(d_far)
    q1 = p1 + dir_world * float(d_far)

    p0_2d = _project_world_point_2d(region, rv3d, p0)
    q0_2d = _project_world_point_2d(region, rv3d, q0)
    p1_2d = _project_world_point_2d(region, rv3d, p1)
    q1_2d = _project_world_point_2d(region, rv3d, q1)

    if None in (p0_2d, q0_2d, p1_2d, q1_2d):
        return None

    return _line_intersection_2d(p0_2d, q0_2d, p1_2d, q1_2d)


def _ray_rect_intersection(origin: Vector, direction: Vector, w: float, h: float) -> Vector | None:
    dx, dy = direction.x, direction.y
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return None

    candidates = []

    if abs(dx) >= 1e-9:
        t = (0.0 - origin.x) / dx
        if t > 0.0:
            y = origin.y + t * dy
            if 0.0 <= y <= h:
                candidates.append((t, Vector((0.0, y))))
        t = (w - origin.x) / dx
        if t > 0.0:
            y = origin.y + t * dy
            if 0.0 <= y <= h:
                candidates.append((t, Vector((w, y))))

    if abs(dy) >= 1e-9:
        t = (0.0 - origin.y) / dy
        if t > 0.0:
            x = origin.x + t * dx
            if 0.0 <= x <= w:
                candidates.append((t, Vector((x, 0.0))))
        t = (h - origin.y) / dy
        if t > 0.0:
            x = origin.x + t * dx
            if 0.0 <= x <= w:
                candidates.append((t, Vector((x, h))))

    if not candidates:
        return None

    candidates.sort(key=lambda it: it[0])
    return candidates[0][1]


def _is_on_screen(p: Vector, w: float, h: float, margin: float = 0.0) -> bool:
    return (-margin <= p.x <= (w + margin)) and (-margin <= p.y <= (h + margin))


def _draw_world_vp_targets_overlay(context, cam_obj, s_cam, p_zbot: Vector, p_ztop: Vector):
    region = context.region
    if not region:
        return

    w = float(region.width)
    h = float(region.height)

    COL_RAY  = (1.0, 1.0, 1.0, 0.55)
    COL_RING = (1.0, 1.0, 1.0, 0.80)

    DASH = 6.0
    GAP  = 6.0
    WIDTH = 1.4

    RING_R = 9.0
    RING_W = 1.8

    anchor_w = _resolve_anchor_target_world_for_draw(s_cam)

    vp_x = _world_vp_target_2d(context, dir_world=(1.0, 0.0, 0.0), perp_world=(0.0, 1.0, 0.0), d_far=2000.0, origin_world=anchor_w)
    vp_y = _world_vp_target_2d(context, dir_world=(0.0, 1.0, 0.0), perp_world=(1.0, 0.0, 0.0), d_far=2000.0, origin_world=anchor_w)

    key = _world_vp_latch_key(cam_obj)
    cache = _WORLD_VP_LATCH.get(key)
    if cache is None:
        cache = {}
        _WORLD_VP_LATCH[key] = cache

    for axis, vp in (("x", vp_x), ("y", vp_y)):
        stale = False
        if vp is None:
            vp = cache.get(axis)
            stale = (vp is not None)
        else:
            cache[axis] = vp

        if vp is None:
            continue

        vp_on = _is_on_screen(vp, w, h, margin=0.0)

        col_ring = (0.65, 0.65, 0.65, 0.75) if stale else COL_RING
        col_ray  = (0.75, 0.75, 0.75, 0.40) if stale else COL_RAY

        def draw_from(origin: Vector):
            d = vp - origin
            if d.length < 1e-6:
                return

            end = vp
            if not vp_on:
                hit = _ray_rect_intersection(origin, d, w, h)
                if hit is None:
                    return
                end = hit

            _draw_dotted_line(origin, end, color=col_ray, width=WIDTH, dash_px=DASH, gap_px=GAP)

        draw_from(p_zbot)
        draw_from(p_ztop)

        if vp_on:
            _draw_circle_outline(vp, RING_R, color=col_ring, width=RING_W, segments=32)
        else:
            for origin in (p_zbot, p_ztop):
                d = vp - origin
                if d.length < 1e-6:
                    continue
                hit = _ray_rect_intersection(origin, d, w, h)
                if hit is None:
                    continue
                _draw_circle_outline(hit, RING_R, color=(col_ring[0], col_ring[1], col_ring[2], 0.65), width=RING_W, segments=32)


# ------------------------------------------------------------------
# World Z Direction Tick (Always-on) — Diagnostic
# ------------------------------------------------------------------

def _draw_world_z_tick(context, cam_obj, s_cam, p_zbot: Vector, p_ztop: Vector):
    region = context.region
    rv3d = context.region_data
    if not region or not rv3d or not cam_obj:
        return

    anchor_w = _resolve_anchor_target_world_for_draw(s_cam)
    p0_w = Vector(anchor_w)
    p1_w = Vector(anchor_w) + Vector((0.0, 0.0, 1.0))

    p0_2d = _project_world_point_2d(region, rv3d, p0_w)
    p1_2d = _project_world_point_2d(region, rv3d, p1_w)
    if p0_2d is None or p1_2d is None:
        return

    d = (p1_2d - p0_2d)
    if d.length < 1e-6:
        return
    d.normalize()

    z_len = (p_ztop - p_zbot).length
    if z_len < 1e-6:
        return

    L = 1.2 * float(z_len)
    end = p_zbot + d * L

    COL = (1.0, 1.0, 1.0, 0.75)
    _draw_dotted_line(p_zbot, end, color=COL, width=1.4, dash_px=6.0, gap_px=6.0)


# ------------------------------------------------------------------
# Guides + HUD (always POST_PIXEL)
# ------------------------------------------------------------------

def _sl3_draw_twinray():
    context = bpy.context

    area = context.area
    space = context.space_data
    rv3d = context.region_data
    if not area or area.type != 'VIEW_3D' or not space or space.type != 'VIEW_3D' or not rv3d:
        return
    if rv3d.view_perspective != 'CAMERA':
        return

    settings = get_sl3_settings(context)
    cam = get_active_camera(context)
    if not cam:
        return

    s_cam = cam.data.sl3_cam_settings
    ensure_default_principal_point(s_cam)
    # Outer Z defaults are optional; keep draw resilient if state doesn't provide them.
    try:
        ensure_default_outer_z(s_cam)
    except Exception:
        pass

    if not bool(getattr(s_cam, "show_guides", True)):
        return

    if not bool(getattr(s_cam, "has_anchor", False)):
        return

    rect = _camera_frame_rect(context, cam)
    if rect is None:
        return
    frame_min, frame_max = rect

    a  = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.z_bottom_uv))
    zt = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.z_top_uv))

    x1 = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.x_end_uv))
    x2 = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.x2_end_uv))
    y1 = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.y_end_uv))
    y2 = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.y2_end_uv))

    pp = _uv_to_frame_xy(frame_min, frame_max, Vector(s_cam.principal_uv))

    # Outer Z helpers (shared endpoints) — adds independent vertical evidence for VPz.
    outer_z_on = bool(getattr(s_cam, 'outer_z_enabled', False))
    z2b = None
    z3b = None
    if outer_z_on:
        try:
            # Z2: shared top == Y2 end, independent bottom stored in z2_bottom_uv
            z2_uv = getattr(s_cam, 'z2_bottom_uv', None)
            z3_uv = getattr(s_cam, 'z3_top_uv', None)
            if (z2_uv is None) or (z3_uv is None):
                outer_z_on = False
            else:
                z2b = _uv_to_frame_xy(frame_min, frame_max, Vector(z2_uv))
                z3b = _uv_to_frame_xy(frame_min, frame_max, Vector(z3_uv))
        except Exception:
            # Never allow a bad outer-Z value to kill all guide drawing.
            outer_z_on = False
            z2b = None
            z3b = None

    # Z colors
    COL_Z      = (0.30, 0.65, 1.00, 1.00)
    COL_Z_DOT  = (0.30, 0.65, 1.00, 0.35)

    # Outer Z (Z2 / Z3 assist guides)
    COL_Z_OUT  = (0.30, 0.65, 1.00, 1.00)

    COL_X      = (1.00, 0.20, 0.20, 0.95)
    COL_X2     = (1.00, 0.20, 0.20, 0.75)
    COL_X_VP   = (1.00, 0.20, 0.20, 0.95)

    COL_Y      = (0.25, 0.90, 0.25, 0.95)
    COL_Y2     = (0.25, 0.90, 0.25, 0.75)
    COL_Y_VP   = (0.25, 0.90, 0.25, 0.95)

    COL_HORIZ  = (1.00, 1.00, 1.00, 0.28)
    ACTIVE = (0.2, 1.0, 0.2, 1.0)

    EXT_MAIN = 90.0
    EXT_SUB  = 70.0

    gpu.state.blend_set('ALPHA')

    if bool(getattr(s_cam, "show_world_vp_targets", False)):
        _draw_world_vp_targets_overlay(context, cam, s_cam, a, zt)

    _draw_world_z_tick(context, cam, s_cam, a, zt)

    _draw_line(a, zt, color=COL_Z, width=2.2)

    if outer_z_on and (z2b is not None) and (z3b is not None):
        # Z2: shared top == Y2 end, independent bottom == Z2BOT
        _draw_line(y2, z2b, color=(COL_Z_OUT[0], COL_Z_OUT[1], COL_Z_OUT[2], 0.85), width=2.0)
        _draw_dotted_line(y2, z2b, color=(COL_Z_OUT[0], COL_Z_OUT[1], COL_Z_OUT[2], 0.55), width=1.4, dash_px=7.0, gap_px=6.0)
        # Z3: shared top == X2 end, independent bottom == Z3BOT
        _draw_line(x2, z3b, color=(COL_Z_OUT[0], COL_Z_OUT[1], COL_Z_OUT[2], 0.85), width=2.0)
        _draw_dotted_line(x2, z3b, color=(COL_Z_OUT[0], COL_Z_OUT[1], COL_Z_OUT[2], 0.55), width=1.4, dash_px=7.0, gap_px=6.0)

    _draw_line(a,  x1, color=COL_X,  width=2.0)
    _draw_line(zt, x2, color=COL_X2, width=2.0)

    _draw_line(a,  y1, color=COL_Y,  width=2.0)
    _draw_line(zt, y2, color=COL_Y2, width=2.0)

    if not outer_z_on:
        _draw_dotted_line(y1, y2, color=COL_Z_DOT, width=1.6, dash_px=6.0, gap_px=5.0)
        
    vp_x = _line_intersection_2d(a, x1, zt, x2)
    vp_y = _line_intersection_2d(a, y1, zt, y2)

    if vp_x is not None:
        _draw_extension_toward(x1, vp_x, EXT_MAIN, color=(COL_X[0], COL_X[1], COL_X[2], 0.55), width=1.4)
        _draw_extension_toward(x2, vp_x, EXT_SUB,  color=(COL_X[0], COL_X[1], COL_X[2], 0.45), width=1.3)
        _draw_line(x1, vp_x, color=(COL_X[0], COL_X[1], COL_X[2], 0.20), width=1.0)
        _draw_line(x2, vp_x, color=(COL_X[0], COL_X[1], COL_X[2], 0.20), width=1.0)
        _draw_circle_filled(vp_x, 5.2, color=COL_X_VP, segments=22)

    if vp_y is not None:
        _draw_extension_toward(y1, vp_y, EXT_MAIN, color=(COL_Y[0], COL_Y[1], COL_Y[2], 0.55), width=1.4)
        _draw_extension_toward(y2, vp_y, EXT_SUB,  color=(COL_Y[0], COL_Y[1], COL_Y[2], 0.45), width=1.3)
        _draw_line(y1, vp_y, color=(COL_Y[0], COL_Y[1], COL_Y[2], 0.20), width=1.0)
        _draw_line(y2, vp_y, color=(COL_Y[0], COL_Y[1], COL_Y[2], 0.20), width=1.0)
        _draw_circle_filled(vp_y, 5.2, color=COL_Y_VP, segments=22)

    if vp_x is not None and vp_y is not None:
        region = context.region
        span = _infinite_line_region_span(vp_x, vp_y, float(region.width), float(region.height))
        if span is not None:
            h0, h1 = span
            _draw_dotted_line(h0, h1, color=COL_HORIZ, width=1.4, dash_px=10.0, gap_px=7.0)

    _draw_square(a,  color=_active_color(settings, 'ZBOT', COL_Z, ACTIVE), r=6.0)
    _draw_square(zt, color=_active_color(settings, 'ZTOP', COL_Z, ACTIVE), r=4.0)

    _draw_square(x1, color=_active_color(settings, 'X1', COL_X, ACTIVE), r=4.0)
    _draw_square(x2, color=_active_color(settings, 'X2', COL_X, ACTIVE), r=4.0)

    _draw_square(y1, color=_active_color(settings, 'Y1', COL_Y, ACTIVE), r=4.0)
    _draw_square(y2, color=_active_color(settings, 'Y2', COL_Y, ACTIVE), r=4.0)


    if outer_z_on and (z2b is not None) and (z3b is not None):
        _draw_square(z2b, color=_active_color(settings, 'Z2BOT', COL_Z_OUT, ACTIVE), r=4.0)
        _draw_square(z3b, color=_active_color(settings, 'Z3BOT', COL_Z_OUT, ACTIVE), r=4.0)
    pp_active = (settings.active_handle == 'PP')
    pp_r = 6.5 if pp_active else 5.5
    _draw_circle_filled(pp, pp_r, color=(1, 1, 1, 1), segments=24)
    _draw_circle_filled(pp, 2.2, color=(0, 0, 0, 1), segments=16)

    if bool(getattr(settings, "debug_hud_enabled", True)):
        rep = sl3_report.compute_report(context, cam, s_cam, settings)
        hud_lines = sl3_report.get_hud_lines(rep, include_uv=bool(getattr(settings, "debug_hud_show_uv", True)))
        sl3_report.draw_hud(hud_lines, x=18, y=40, line_step=16)

    gpu.state.blend_set('NONE')


# ------------------------------------------------------------------
# Handler management
# ------------------------------------------------------------------

def sl3_draw_handler_add():
    """
    Returns a tuple of handles:
      (guides_post_pixel,)

    - Guides draw POST_PIXEL
    """
    h_guides = bpy.types.SpaceView3D.draw_handler_add(_sl3_draw_twinray, (), 'WINDOW', 'POST_PIXEL')
    return (h_guides,)


def sl3_draw_handler_remove(handle):
    """
    Accepts either a single handle or an iterable of handles.
    """
    try:
        if isinstance(handle, (list, tuple)):
            for h in handle:
                try:
                    bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
                except Exception:
                    pass
            return
        bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
    except Exception:
        pass