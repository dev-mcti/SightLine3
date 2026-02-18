## sl3_report.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.
#
# Pure reporting module:
# - Reads guide state and derived diagnostics (angles, VPs)
# - Adds world/camera orientation diagnostics (read-only)
# - Reports world anchor target/distance (read-only)
# - Optionally draws a HUD (blf)
# - Optionally prints to console / appends to a log file
# - NEVER mutates guides, camera, or solver state.

from __future__ import annotations

import time
from math import atan2, degrees, acos
from mathutils import Vector

import bpy
import blf


# -----------------------------
# Small math helpers (read-only)
# -----------------------------

def _angle_deg(a: Vector, b: Vector) -> float:
    """Angle of screen/UV direction from a -> b, degrees in [-180, 180]."""
    d = b - a
    if d.length < 1e-12:
        return 0.0
    return degrees(atan2(d.y, d.x))


def _line_intersection_2d(p1: Vector, p2: Vector, p3: Vector, p4: Vector) -> Vector | None:
    x1, y1 = p1.x, p1.y
    x2, y2 = p2.x, p2.y
    x3, y3 = p3.x, p3.y
    x4, y4 = p4.x, p4.y
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return None
    px = ((x1*y2 - y1*x2)*(x3 - x4) - (x1 - x2)*(x3*y4 - y3*x4)) / den
    py = ((x1*y2 - y1*x2)*(y3 - y4) - (y1 - y2)*(x3*y4 - y3*x4)) / den
    return Vector((px, py))


def _safe_uv(v2) -> Vector:
    return Vector((float(v2[0]), float(v2[1])))


def _clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _deg_between_unit(u: Vector, v: Vector) -> float:
    """Angle in degrees between two vectors; safe even if not normalized."""
    if u.length < 1e-12 or v.length < 1e-12:
        return 0.0
    uu = u.normalized()
    vv = v.normalized()
    d = _clamp(float(uu.dot(vv)), -1.0, 1.0)
    return degrees(acos(d))


def _camera_world_basis(cam_obj):
    """
    Returns (forward, up, right) as world-space unit vectors for the camera object.
    Blender camera convention:
      - Forward looks down -Z in local space
      - Up is +Y in local space
      - Right is +X in local space
    """
    mw = cam_obj.matrix_world.to_3x3()
    right = (mw @ Vector((1.0, 0.0, 0.0))).normalized()
    up = (mw @ Vector((0.0, 1.0, 0.0))).normalized()
    fwd = (mw @ Vector((0.0, 0.0, -1.0))).normalized()
    return fwd, up, right


def _resolve_anchor_world(s_cam) -> tuple[Vector, str]:
    """
    Resolve the world anchor reference from the per-camera target.

    Returns:
      (anchor_world, target_name)

    Policy:
      - If anchor_target_obj is set and valid: use its world translation.
      - Else: default to world origin.
    """
    tgt = getattr(s_cam, "anchor_target_obj", None)
    if tgt is not None:
        try:
            w = tgt.matrix_world.to_translation()
            return Vector((float(w.x), float(w.y), float(w.z))), str(getattr(tgt, "name", "(target)"))
        except Exception:
            pass
    return Vector((0.0, 0.0, 0.0)), "(world origin)"


def compute_report(context, cam_obj, s_cam, settings) -> dict:
    """
    Returns a dict of diagnostic values.
    Does not draw, print, or write anything.
    """
    a = _safe_uv(s_cam.z_bottom_uv)  # anchor == ZBOT
    zt = _safe_uv(s_cam.z_top_uv)

    x1 = _safe_uv(s_cam.x_end_uv)
    x2 = _safe_uv(s_cam.x2_end_uv)
    y1 = _safe_uv(s_cam.y_end_uv)
    y2 = _safe_uv(s_cam.y2_end_uv)

    pp = _safe_uv(s_cam.principal_uv)

    # Angles (UV space)
    ang_z  = _angle_deg(a, zt)
    ang_x1 = _angle_deg(a, x1)
    ang_x2 = _angle_deg(zt, x2)
    ang_y1 = _angle_deg(a, y1)
    ang_y2 = _angle_deg(zt, y2)

    # VPs in UV space (for quick reporting)
    vp_x = _line_intersection_2d(a, x1, zt, x2)
    vp_y = _line_intersection_2d(a, y1, zt, y2)

    # World anchor reference (per camera)
    anchor_world, anchor_target_name = _resolve_anchor_world(s_cam)
    anchor_distance = float(getattr(s_cam, "anchor_distance", 5.0))

    # World / camera orientation
    world_euler_deg = (0.0, 0.0, 0.0)
    cam_fwd = Vector((0.0, 0.0, -1.0))
    cam_up = Vector((0.0, 1.0, 0.0))
    cam_right = Vector((1.0, 0.0, 0.0))
    dz_up = 0.0

    # FOC / lens (mm)
    foc_mm = None
    if cam_obj and getattr(cam_obj, "data", None):
        try:
            foc_mm = float(getattr(cam_obj.data, "lens", 0.0))
        except Exception:
            foc_mm = None

    if cam_obj:
        try:
            e = cam_obj.matrix_world.to_euler('XYZ')
            world_euler_deg = (degrees(e.x), degrees(e.y), degrees(e.z))
        except Exception:
            # fallback (rare): use rotation_euler if matrix->euler fails
            try:
                e = cam_obj.rotation_euler
                world_euler_deg = (degrees(e.x), degrees(e.y), degrees(e.z))
            except Exception:
                world_euler_deg = (0.0, 0.0, 0.0)

        cam_fwd, cam_up, cam_right = _camera_world_basis(cam_obj)
        dz_up = _deg_between_unit(cam_up, Vector((0.0, 0.0, 1.0)))  # delta from world Z

    return {
        "cam_name": cam_obj.name if cam_obj else "(none)",
        "active_handle": getattr(settings, "active_handle", "NONE"),

        # Lens / FOC
        "foc_mm": foc_mm,

        # World anchor (new)
        "anchor_world": anchor_world,
        "anchor_target_name": anchor_target_name,
        "anchor_distance": anchor_distance,

        # UV guides
        "uv_anchor": a,
        "uv_ztop": zt,
        "uv_x1": x1,
        "uv_x2": x2,
        "uv_y1": y1,
        "uv_y2": y2,
        "uv_pp": pp,

        # UV angles
        "ang_z": ang_z,
        "ang_x1": ang_x1,
        "ang_x2": ang_x2,
        "ang_y1": ang_y1,
        "ang_y2": ang_y2,

        # UV VPs
        "vp_x": vp_x,
        "vp_y": vp_y,
        "vp_x_valid": vp_x is not None,
        "vp_y_valid": vp_y is not None,

        # World camera diagnostics
        "world_euler_deg": world_euler_deg,
        "cam_fwd": cam_fwd,
        "cam_up": cam_up,
        "cam_right": cam_right,
        "dz_up": dz_up,
    }


# -----------------------------
# HUD formatting + drawing
# -----------------------------

def get_hud_lines(report: dict, include_uv: bool = True) -> list[str]:
    """
    Convert report dict into human-readable HUD lines.
    Keep it short; you can expand later.
    """
    lines: list[str] = []
    lines.append(f"SightLine³ Report — Cam: {report['cam_name']}")
    lines.append(f"Active: {report['active_handle']}")

    # --- FOC / lens (new) ---
    foc = report.get("foc_mm", None)
    if isinstance(foc, (int, float)) and foc and foc > 0.0:
        lines.append(f"FOC (Lens): {float(foc):.2f} mm")
    else:
        lines.append("FOC (Lens): (n/a)")

    # --- World anchor block (new) ---
    aw: Vector = report.get("anchor_world", Vector((0.0, 0.0, 0.0)))
    tgt = str(report.get("anchor_target_name", "(world origin)"))
    dist = float(report.get("anchor_distance", 5.0))
    lines.append(f"Anchor World: ({aw.x:+.2f}, {aw.y:+.2f}, {aw.z:+.2f})  Dist:{dist:.2f}  Target:{tgt}")

    # --- World block (existing) ---
    ex, ey, ez = report.get("world_euler_deg", (0.0, 0.0, 0.0))
    lines.append(f"World Rot°  X:{ex:+7.2f}  Y:{ey:+7.2f}  Z:{ez:+7.2f}")

    fwd = report.get("cam_fwd", Vector((0.0, 0.0, -1.0)))
    up = report.get("cam_up", Vector((0.0, 1.0, 0.0)))
    right = report.get("cam_right", Vector((1.0, 0.0, 0.0)))
    lines.append(f"Basis (world)  Fwd:({fwd.x:+.2f},{fwd.y:+.2f},{fwd.z:+.2f})  Up:({up.x:+.2f},{up.y:+.2f},{up.z:+.2f})")
    lines.append(f"              Right:({right.x:+.2f},{right.y:+.2f},{right.z:+.2f})  ΔUp↔Z:{report.get('dz_up', 0.0):5.2f}°")

    # --- UV block (existing) ---
    if include_uv:
        a = report["uv_anchor"]
        zt = report["uv_ztop"]
        pp = report["uv_pp"]
        lines.append(f"Anchor(ZBOT) UV: ({a.x:.4f}, {a.y:.4f})   ZTOP: ({zt.x:.4f}, {zt.y:.4f})")
        lines.append(f"PP UV: ({pp.x:.4f}, {pp.y:.4f})")

    lines.append(f"Angles°  Z:{report['ang_z']:+7.2f}  X1:{report['ang_x1']:+7.2f}  X2:{report['ang_x2']:+7.2f}")
    lines.append(f"         Y1:{report['ang_y1']:+7.2f}  Y2:{report['ang_y2']:+7.2f}")

    # VP status
    vx = report["vp_x"]
    vy = report["vp_y"]
    if vx is None:
        lines.append("VPx: (parallel / none)")
    else:
        lines.append(f"VPx UV: ({vx.x:+.3f}, {vx.y:+.3f})")

    if vy is None:
        lines.append("VPy: (parallel / none)")
    else:
        lines.append(f"VPy UV: ({vy.x:+.3f}, {vy.y:+.3f})")

    return lines


def draw_hud(lines: list[str], x: int = 18, y: int = 60, line_step: int = 16) -> None:
    """
    Draw a simple text HUD using blf.
    Screen-space coordinates in the current region.
    """
    if not lines:
        return

    font_id = 0
    blf.size(font_id, 12)

    yy = y
    for ln in lines:
        blf.position(font_id, x, yy, 0)
        blf.draw(font_id, ln)
        yy += line_step


# -----------------------------
# Console / file logging
# -----------------------------

_last_console_ts = 0.0
_last_file_ts = 0.0


def _should_emit(now: float, last_ts: float, min_interval: float) -> bool:
    return (now - last_ts) >= min_interval


def _resolve_log_path(path: str) -> str:
    """
    Supports Blender // relative paths.
    """
    try:
        return bpy.path.abspath(path)
    except Exception:
        return path


def emit_console(lines: list[str]) -> None:
    for ln in lines:
        print("[SL3]", ln)


def emit_file(lines: list[str], filepath: str) -> None:
    fp = _resolve_log_path(filepath)
    try:
        with open(fp, "a", encoding="utf-8") as f:
            for ln in lines:
                f.write(ln + "\n")
    except Exception as e:
        print("[SL3][REPORT] File log failed:", e)


def report_event(context, cam_obj, s_cam, settings, event_tag: str) -> None:
    """
    Entry point used by ops/draw: gathers report and emits based on toggles.
    Throttled by settings.
    """
    global _last_console_ts, _last_file_ts

    if not cam_obj or not s_cam:
        return

    g = settings  # scene-level settings
    now = time.time()

    report = compute_report(context, cam_obj, s_cam, g)
    lines = [f"{event_tag}"] + get_hud_lines(report, include_uv=True)

    # Console
    if bool(getattr(g, "debug_console_enabled", False)):
        interval = float(getattr(g, "debug_console_interval_s", 0.25))
        if _should_emit(now, _last_console_ts, interval):
            _last_console_ts = now
            emit_console(lines)

    # File
    if bool(getattr(g, "debug_file_enabled", False)):
        interval = float(getattr(g, "debug_file_interval_s", 0.50))
        if _should_emit(now, _last_file_ts, interval):
            _last_file_ts = now
            path = str(getattr(g, "debug_file_path", "//sl3_debug.log"))
            emit_file(lines, path)
