## sl3_state.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.

from __future__ import annotations

import bpy
import time
from mathutils import Vector
from bpy.types import PropertyGroup, Object
from bpy.props import (
    BoolProperty,
    FloatVectorProperty,
    EnumProperty,
    StringProperty,
    FloatProperty,
    PointerProperty,
    IntProperty,
)

# ------------------------------------------------------------
# Lens Preset Mapping (Guidance Assist)
# ------------------------------------------------------------

SL3_LENS_PRESET_MAP = {
    "SMALL_TOWN_STREET": {"label": "Street Scene (Small Town / Main St)", "start": 30.0, "soft_min": 15.0, "soft_max": 35.0, "has_bounds": True},
    "CITY_STREET":       {"label": "City Street / Urban",                 "start": 40.0, "soft_min": 20.0, "soft_max": 40.0, "has_bounds": True},
    "ROOM_INTERIOR":     {"label": "Room / Interior",                     "start": 20.0, "soft_min": 6.0,  "soft_max": 24.0, "has_bounds": True},
    "CAR_PRODUCT":       {"label": "Car / Product",                       "start": 70.0, "soft_min": 25.0, "soft_max": 85.0, "has_bounds": True},
    "TABLETOP_OBJECT":   {"label": "Tabletop Object / Small Item",        "start": 45.0, "soft_min": 30.0, "soft_max": 65.0, "has_bounds": True},
    "LANDSCAPE":         {"label": "Landscape",                           "start": 30.0, "soft_min": 10.0, "soft_max": 35.0, "has_bounds": True},
    "PORTRAIT":          {"label": "Portrait / Subject Focus",            "start": 100.0, "soft_min": 50.0, "soft_max": 150.0, "has_bounds": True},
    "AERIAL_DRONE":      {"label": "Aerial / Drone",                      "start": 30.0, "soft_min": 16.0, "soft_max": 50.0, "has_bounds": True},
    "UNKNOWN":           {"label": "Default (Auto)",                   "start": 50.0, "soft_min": 1.0,  "soft_max": 0.0,  "has_bounds": False},
}


def _build_sl3_lens_preset_enum_items():
    """
    Build enum items safely at import time.

    Contract:
      - Never throw
      - Always return List[Tuple[str, str, str]]
      - Descriptions should be safe for Blender registration.
    """
    try:
        items = []
        keys = list(SL3_LENS_PRESET_MAP.keys())
        keys.sort()

        for key in keys:
            p = SL3_LENS_PRESET_MAP.get(key, {}) or {}
            ident = str(key)
            label = str(p.get("label", ident))

            if bool(p.get("has_bounds", False)):
                smn = float(p.get("soft_min", 0.0))
                smx = float(p.get("soft_max", 0.0))
                desc = f"Soft range ~{smn:g}-{smx:g} mm."
            else:
                desc = "Neutral starting point (no soft bounds)."

            if not ident:
                continue

            items.append((ident, label, desc))

        if not items:
            items = [("UNKNOWN", "Unknown (Neutral)", "Neutral starting point (no soft bounds).")]

        # Guarantee UNKNOWN exists (so default is always valid)
        if not any(i[0] == "UNKNOWN" for i in items):
            items.append(("UNKNOWN", "Unknown (Neutral)", "Neutral starting point (no soft bounds)."))

        return items

    except Exception:
        return [("UNKNOWN", "Unknown (Neutral)", "Neutral starting point (no soft bounds).")]


SL3_LENS_PRESET_ENUM_ITEMS = _build_sl3_lens_preset_enum_items()


def _on_roll_trim_update(self, context) -> None:
    """Live-update callback for the Roll Trim slider (degrees).

    Contract:
      - Post-solve refinement only: MUST NOT re-run the solver.
      - Applies an absolute roll (about the view axis) relative to the stored match base orientation.
      - Must not move the camera in world space (keeps current translation, e.g. after dollies).
    """
    try:
        cam_data = getattr(self, 'id_data', None)
        cam_obj = _find_camera_object_for_camdata(context, cam_data)
        if not cam_obj or cam_data is None:
            _sl3_request_live_refresh(context)
            return

        s_cam = cam_data.sl3_cam_settings
        if bool(getattr(s_cam, 'solve_locked', False)):
            _sl3_request_live_refresh(context)
            return
        if not bool(getattr(s_cam, 'has_camera_match', False)):
            _sl3_request_live_refresh(context)
            return

        from math import radians
        from mathutils import Vector, Matrix

        ang = radians(float(getattr(s_cam, 'trim_roll_deg', 0.0)))

        # Base orientation snapshot (roll-neutral baseline captured at finalize).
        Mw_base = None
        try:
            if hasattr(s_cam, 'match_base_cam_mw'):
                v = list(getattr(s_cam, 'match_base_cam_mw', (0.0,) * 16))
                if len(v) == 16 and sum(abs(float(x)) for x in v) > 1e-9:
                    Mw_base = _list16_to_mat(v)
        except Exception:
            Mw_base = None

        if Mw_base is None:
            Mw_base = cam_obj.matrix_world.copy()

        R_base = Mw_base.to_3x3()
        axis_world = (R_base @ Vector((0.0, 0.0, -1.0)))
        if axis_world.length < 1e-10:
            axis_world = Vector((0.0, 0.0, -1.0))
        else:
            axis_world.normalize()

        R_roll = Matrix.Rotation(ang, 3, axis_world)
        R_new = R_roll @ R_base

        Mw_new = R_new.to_4x4()
        Mw_new.translation = cam_obj.matrix_world.to_translation()

        with sl3_internal_edit_scope():
            cam_obj.matrix_world = Mw_new

        _sl3_request_live_refresh(context)
    except Exception:
        _sl3_request_live_refresh(context)
        return


def sl3_get_lens_preset(mapping_key: str):
    """Return preset dict for a mapping key (safe)."""
    try:
        return SL3_LENS_PRESET_MAP.get(str(mapping_key), SL3_LENS_PRESET_MAP["UNKNOWN"])
    except Exception:
        return SL3_LENS_PRESET_MAP["UNKNOWN"]


def sl3_lens_preset_is_outlier(mapping_key: str, focal_mm: float) -> bool:
    """True if focal is outside the soft bounds for the preset (if any)."""
    p = sl3_get_lens_preset(mapping_key)
    if not p.get("has_bounds", False):
        return False
    try:
        f = float(focal_mm)
        return (f < float(p["soft_min"])) or (f > float(p["soft_max"]))
    except Exception:
        return False


def _on_lens_preset_mapping_update(self, context) -> None:
    """When preset mapping changes, optionally seed focal length with the preset start value.

    This is a setup assist only. It must not run the solver or lock focal length.
    """
    try:
        cam_data = getattr(self, "id_data", None)  # Camera datablock
        if cam_data is None:
            return

        # Clear any previous outlier warning on change
        try:
            self.lens_preset_outlier = False
            self.lens_preset_outlier_message = ""
        except Exception:
            pass

        # Only seed lens when auto-focal is enabled; manual remains authoritative
        if not bool(getattr(self, "foc_auto", True)):
            return

        p = sl3_get_lens_preset(getattr(self, "lens_preset_mapping", "UNKNOWN"))
        start_mm = float(p.get("start", 35.0))
        # Never hard-limit; just seed a reasonable starting point
        cam_data.lens = start_mm
    except Exception:
        return


# ------------------------------------------------------------
# Access helpers
# ------------------------------------------------------------

def get_sl3_settings(context) -> "SL3_Settings":
    return context.scene.sl3_settings


def get_active_camera(context) -> Object | None:
    cam = context.scene.camera
    if cam and cam.type == 'CAMERA':
        return cam
    return None


# ------------------------------------------------------------
# Live-update callbacks for "Fine Tune" (per-camera)
# ------------------------------------------------------------

def _find_camera_object_for_camdata(context, cam_data) -> Object | None:
    """Find the camera OBJECT in the scene that owns this Camera datablock."""
    if not context or not getattr(context, "scene", None) or cam_data is None:
        return None
    scene = context.scene
    for obj in scene.objects:
        if obj.type == 'CAMERA' and getattr(obj, "data", None) == cam_data:
            return obj
    return None


def _sl3_request_live_refresh(context) -> None:
    """
    Force viewport redraws in a robust way.

    Why this is heavier than normal:
    - Background images + custom GPU draw handlers sometimes won't visually update unless
      we tag VIEW_3D regions and the scene/viewport update path.
    - This is especially noticeable when sliders are adjusted in the UI (N-panel) instead of in the viewport.
    """
    # 1) Redraw current area (cheap)
    try:
        if context and getattr(context, "area", None):
            context.area.tag_redraw()
    except Exception:
        pass

    # 2) Redraw all VIEW_3D areas + their WINDOW regions (important)
    try:
        wm = bpy.context.window_manager
        for win in wm.windows:
            scr = win.screen
            if not scr:
                continue
            for area in scr.areas:
                if area.type != 'VIEW_3D':
                    continue
                area.tag_redraw()
                # Tag all regions (WINDOW is the one that matters for draw handlers)
                try:
                    for region in area.regions:
                        region.tag_redraw()
                except Exception:
                    pass
    except Exception:
        pass

    # 3) Nudge depsgraph/viewport update path (helps some Blender builds)
    try:
        if context and getattr(context, "view_layer", None):
            context.view_layer.update()
    except Exception:
        pass


class _SL3_InternalEditScope:
    """Context manager: suspend Solve Lock enforcement while SL3 writes camera state."""
    def __enter__(self):
        global _SL3_INTERNAL_EDIT_DEPTH
        _SL3_INTERNAL_EDIT_DEPTH += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        global _SL3_INTERNAL_EDIT_DEPTH
        _SL3_INTERNAL_EDIT_DEPTH = max(0, _SL3_INTERNAL_EDIT_DEPTH - 1)
        return False


def sl3_internal_edit_scope():
    return _SL3_InternalEditScope()


def sl3_commit_post_solve_refinement(context, cam_obj, s_cam) -> None:
    """Commit post-solve refinements as the new authoritative base state.

    Contract:
      - Must be safe to call while Solve Lock is OFF.
      - Must NOT re-run the solver or change UI state.
      - Updates the stored 'match base' camera state used by refinement controls.
      - If Solve Lock is currently enabled, refresh the lock snapshot in place.
    """
    try:
        if cam_obj is None or s_cam is None:
            return
        if not bool(getattr(s_cam, "has_camera_match", False)):
            return

        # Authoritative camera location after refinement
        try:
            base_loc = cam_obj.matrix_world.to_translation().copy()
            s_cam.match_base_cam_loc = base_loc
        except Exception:
            pass

        # Authoritative reference distance (camera -> anchor target world, fallback origin)
        try:
            from mathutils import Vector
            try:
                from . import sl3_solve
                fn = getattr(sl3_solve, "_resolve_anchor_target_world", None)
                tgt = fn(s_cam) if callable(fn) else Vector((0.0, 0.0, 0.0))
            except Exception:
                tgt = Vector((0.0, 0.0, 0.0))

            try:
                base_dist = (base_loc - tgt).length
            except Exception:
                base_dist = (cam_obj.matrix_world.to_translation() - tgt).length

            if base_dist > 1e-9:
                s_cam.match_base_cam_dist = float(base_dist)
        except Exception:
            pass

        # If locked, refresh its snapshot so enforcement remains consistent.
        try:
            if bool(getattr(s_cam, "solve_locked", False)):
                _snapshot_locked_state(context, cam_obj, s_cam)
        except Exception:
            pass
    except Exception:
        return


def _mat_to_list16(mw) -> list[float]:
    # Flatten Matrix(4x4) row-major into 16 floats
    return [
        float(mw[0][0]), float(mw[0][1]), float(mw[0][2]), float(mw[0][3]),
        float(mw[1][0]), float(mw[1][1]), float(mw[1][2]), float(mw[1][3]),
        float(mw[2][0]), float(mw[2][1]), float(mw[2][2]), float(mw[2][3]),
        float(mw[3][0]), float(mw[3][1]), float(mw[3][2]), float(mw[3][3]),
    ]


def _list16_to_mat(v16):
    from mathutils import Matrix
    try:
        v = list(v16)
        if len(v) != 16:
            return Matrix.Identity(4)
        return Matrix((
            (v[0], v[1], v[2], v[3]),
            (v[4], v[5], v[6], v[7]),
            (v[8], v[9], v[10], v[11]),
            (v[12], v[13], v[14], v[15]),
        ))
    except Exception:
        from mathutils import Matrix
        return Matrix.Identity(4)


def _apply_object_transform_locks(cam_obj, lock: bool) -> None:
    try:
        cam_obj.lock_location = (lock, lock, lock)
        cam_obj.lock_rotation = (lock, lock, lock)
        cam_obj.lock_rotation_w = bool(lock)
        # Note: leave scale unlocked; it doesn't affect camera projection but can confuse rigs.
        # Users almost never scale cameras intentionally; we still avoid forcing it here.
    except Exception:
        return


def _snapshot_locked_state(context, cam_obj, s_cam) -> None:
    try:
        cam = getattr(cam_obj, "data", None)
        if cam is None:
            return
        s_cam.locked_lens_mm = float(getattr(cam, "lens", 50.0))
        s_cam.locked_shift_x = float(getattr(cam, "shift_x", 0.0))
        s_cam.locked_shift_y = float(getattr(cam, "shift_y", 0.0))
        s_cam.locked_matrix_world = _mat_to_list16(cam_obj.matrix_world)
        s_cam.locked_has_snapshot = True
    except Exception:
        return


def _restore_locked_state(cam_obj, s_cam) -> None:
    """Restore camera transform + lens/shift from stored snapshot."""
    try:
        cam = getattr(cam_obj, "data", None)
        if cam is None:
            return
        # Projection
        cam.lens = float(s_cam.locked_lens_mm)
        cam.shift_x = float(s_cam.locked_shift_x)
        cam.shift_y = float(s_cam.locked_shift_y)

        # Transform
        mw = _list16_to_mat(getattr(s_cam, "locked_matrix_world", []))
        cam_obj.matrix_world = mw
    except Exception:
        return


def _on_solve_locked_update(self, context) -> None:
    """When solve lock toggles, lock/unlock camera transforms and capture snapshot."""
    try:
        cam_data = getattr(self, "id_data", None)
        cam_obj = _find_camera_object_for_camdata(context, cam_data)
        if not cam_obj:
            _sl3_request_live_refresh(context)
            return

        lock = bool(getattr(self, "solve_locked", False))
        _apply_object_transform_locks(cam_obj, lock)

        if lock:
            _snapshot_locked_state(context, cam_obj, self)
        else:
            # Clear snapshot so next lock takes a fresh capture.
            self.locked_has_snapshot = False

        _sl3_request_live_refresh(context)
    except Exception:
        _sl3_request_live_refresh(context)
        return


def _sl3_enforce_solve_locks(_scene, depsgraph) -> None:
    """
    Hard enforcement: if a camera is solve-locked, keep its transform and projection fixed,
    even if the user tries to change them via viewport transforms or the camera data panel.

    Implementation note:
      We intentionally enforce for *all* locked cameras on every depsgraph update.
      Relying only on depsgraph.updates can miss some UI edits in certain Blender builds,
      which is exactly what Solve Lock is meant to protect against.
    """
    global _SL3_LOCK_ENFORCING
    if _SL3_LOCK_ENFORCING:
        return
    _SL3_LOCK_ENFORCING = True
    try:
        # Iterate all camera objects in the file; usually only 1-3 so this is cheap.
        for cam_obj in getattr(bpy.data, "objects", []):
            if getattr(cam_obj, "type", None) != 'CAMERA':
                continue

            cam_data = getattr(cam_obj, "data", None)
            if cam_data is None:
                continue

            s_cam = getattr(cam_data, "sl3_cam_settings", None)
            if s_cam is None:
                continue

            if not bool(getattr(s_cam, "solve_locked", False)):
                continue

            # Ensure object locks are active (viewport safety)
            _apply_object_transform_locks(cam_obj, True)

            # Ensure we have a snapshot; if not, capture current as authoritative.
            if not bool(getattr(s_cam, "locked_has_snapshot", False)):
                _snapshot_locked_state(None, cam_obj, s_cam)

            # Restore to authoritative snapshot (transform + lens + shift)
            _restore_locked_state(cam_obj, s_cam)

    except Exception:
        pass
    finally:
        _SL3_LOCK_ENFORCING = False


_SL3_INTERNAL_EDIT_DEPTH = 0
_SL3_LOCK_ENFORCING = False


def sl3_solve_lock_handlers_register() -> None:
    try:
        h = bpy.app.handlers.depsgraph_update_post
        if _sl3_enforce_solve_locks not in h:
            h.append(_sl3_enforce_solve_locks)
    except Exception:
        return


def sl3_solve_lock_handlers_unregister() -> None:
    try:
        h = bpy.app.handlers.depsgraph_update_post
        if _sl3_enforce_solve_locks in h:
            h.remove(_sl3_enforce_solve_locks)
    except Exception:
        return


def _run_orientation_refresh(context, cam_obj, s_cam) -> None:
    """Refresh camera orientation only.

    Phase A gating:
      - Never run while solve is locked.
      - Never run without an anchor.
      - If not in Live Solve, only refresh when we already have a camera match.
        (Prevents UI sliders from unexpectedly re-orienting a not-yet-finalized solve.)
    """
    try:
        if context is None or cam_obj is None or s_cam is None:
            return
        if bool(getattr(s_cam, 'solve_locked', False)):
            return
        if not bool(getattr(s_cam, 'has_anchor', False)):
            return

        g = get_sl3_settings(context)
        in_live = bool(getattr(g, 'is_live_mode', False)) if g is not None else False
        has_match = bool(getattr(s_cam, 'has_camera_match', False))
        if (not in_live) and (not has_match):
            return

        from . import sl3_solve
        sl3_solve.sl3_live_update(context, cam_obj, s_cam, g)
    except Exception:
        return


def _on_focal_update(self, context) -> None:
    """Live-update callback for focal controls.

    Phase A:
      - If Auto Focal is OFF, manual mm immediately updates camera lens.
      - Orientation refresh is gated + throttled to avoid surprise camera moves.
    """
    try:
        cam_data = getattr(self, 'id_data', None)
        cam_obj = _find_camera_object_for_camdata(context, cam_data)
        if not cam_obj or cam_data is None:
            _sl3_request_live_refresh(context)
            return

        s_cam = cam_data.sl3_cam_settings
        if bool(getattr(s_cam, 'solve_locked', False)):
            _sl3_request_live_refresh(context)
            return
        if not bool(getattr(s_cam, 'has_anchor', False)):
            _sl3_request_live_refresh(context)
            return

        # Manual focal push
        try:
            if not bool(getattr(s_cam, 'foc_auto', True)):
                cam_data.lens = float(getattr(s_cam, 'foc_manual_mm', cam_data.lens))
        except Exception:
            pass

        # Throttle
        try:
            now = float(time.perf_counter())
            last = float(getattr(s_cam, 'sl3_last_focal_t', 0.0))
            if (now - last) < 0.05:
                _sl3_request_live_refresh(context)
                return
            s_cam.sl3_last_focal_t = now
        except Exception:
            pass

        _run_orientation_refresh(context, cam_obj, s_cam)
        _sl3_request_live_refresh(context)
    except Exception:
        _sl3_request_live_refresh(context)
        return


def _on_view_dolly_update(self, context) -> None:
    """Live-update callback for the Camera Normal (View Z) dolly slider.

    Contract:
      - This is a refinement control: it must never re-run the solver.
      - Movement is non-destructive and relative to the last committed match.
      - Always compute from the stored base camera location (no cumulative drift).
    """
    try:
        cam_data = getattr(self, 'id_data', None)
        cam_obj = _find_camera_object_for_camdata(context, cam_data)
        if not cam_obj or cam_data is None:
            _sl3_request_live_refresh(context)
            return

        s_cam = cam_data.sl3_cam_settings
        if bool(getattr(s_cam, 'solve_locked', False)):
            _sl3_request_live_refresh(context)
            return
        if not bool(getattr(s_cam, 'has_camera_match', False)):
            _sl3_request_live_refresh(context)
            return

        # Base camera location (stored at finalize/apply match)
        base_loc = Vector(getattr(s_cam, 'match_base_cam_loc', (0.0, 0.0, 0.0)))
        if base_loc.length < 1e-12:
            base_loc = cam_obj.matrix_world.to_translation().copy()
            try:
                s_cam.match_base_cam_loc = base_loc
            except Exception:
                pass

        # Reference distance scale (stored at finalize/apply match)
        try:
            base_dist = float(getattr(s_cam, 'match_base_cam_dist', 0.0))
        except Exception:
            base_dist = 0.0

        # If missing, derive from anchor target world point (preferred), else from world origin
        if base_dist <= 1e-9:
            try:
                from . import sl3_solve
                fn = getattr(sl3_solve, '_resolve_anchor_target_world', None)
                tgt = fn(s_cam) if callable(fn) else Vector((0.0, 0.0, 0.0))
            except Exception:
                tgt = Vector((0.0, 0.0, 0.0))
            base_dist = (base_loc - tgt).length
            try:
                s_cam.match_base_cam_dist = base_dist
            except Exception:
                pass

        # Dolly percent -> meters (relative to base distance)
        try:
            pct = float(getattr(s_cam, 'view_dolly_pct', 0.0))
        except Exception:
            pct = 0.0
        delta_m = (base_dist * pct) / 100.0

        # Camera forward direction in world (local -Z)
        Rw = cam_obj.matrix_world.to_3x3()
        fwd = -(Rw @ Vector((0.0, 0.0, 1.0)))
        if fwd.length < 1e-12:
            _sl3_request_live_refresh(context)
            return
        fwd.normalize()

        cam_loc_new = base_loc + (fwd * delta_m)

        Mw = cam_obj.matrix_world.copy()
        Mw.translation = cam_loc_new
        with sl3_internal_edit_scope():
            cam_obj.matrix_world = Mw

        _sl3_request_live_refresh(context)
    except Exception:
        _sl3_request_live_refresh(context)
        return



def _sl3_update_pp_mode(self, context):
    """Sync PP mode UI with internal solve behavior.

    CENTER  -> solver uses a centered PP snapshot (pp_solve_uv = 0.5,0.5) and ignores user PP for solve.
    USER    -> solver uses the user-defined principal point for solve (pp_solve_uv follows principal_uv).
    """
    try:
        mode = str(getattr(self, "pp_mode", "CENTER"))
    except Exception:
        mode = "CENTER"

    if mode == "USER":
        try:
            self.pp_solve_lock = False
        except Exception:
            pass
        # Keep solve PP in sync with user PP
        try:
            if hasattr(self, "principal_uv") and hasattr(self, "pp_solve_uv"):
                self.pp_solve_uv = (float(self.principal_uv[0]), float(self.principal_uv[1]))
        except Exception:
            pass
    else:
        # Fixed (Center)
        try:
            self.pp_solve_lock = True
        except Exception:
            pass
        try:
            if hasattr(self, "pp_solve_uv"):
                self.pp_solve_uv = (0.5, 0.5)
        except Exception:
            pass


class SL3_CameraSettings(PropertyGroup):
    """
    Per-camera TwinRay guide state.

    Authoritative rule:
      Image Anchor == Z-bottom handle
    """

    # ------------------------------------------------------------------
    # World Anchor (reference plumbing; NOT solver authority yet)
    # ------------------------------------------------------------------
    anchor_target_obj: PointerProperty(
        name="Anchor Target",
        type=Object,
        description=(
            "Optional world-space target for this camera's image anchor reference. "
            "If unset, the world anchor defaults to the world origin (0,0,0)."
        ),
    )

    # --- Lens Preset Mapping (Setup assist; guidance only) ---
    lens_preset_mapping: EnumProperty(
        name="Lens Preset (Starting Point)",
        items=SL3_LENS_PRESET_ENUM_ITEMS,
        default="UNKNOWN",
        description=(
            "Guidance prior for typical photographic focal-length ranges.\n\n"
            "Selecting a preset provides a reasonable starting lens value and can flag unrealistic escape paths\n"
            "as a signal of poor constraints."
        ),
        update=_on_lens_preset_mapping_update,
    )

    lens_preset_outlier: BoolProperty(
        name="Lens Preset Outlier",
        default=False,
        description="Internal flag: last solved focal length attempted to escape outside the selected preset's soft range.",
    )

    lens_preset_last_solved_mm: FloatProperty(
        name="Last Solved Focal (mm)",
        default=0.0,
        description="Internal: last focal length value computed by the solver (mm).",
    )

    lens_preset_outlier_message: StringProperty(
        name="Lens Preset Warning",
        default="",
        description="Internal: message explaining why the solved focal was rejected by the preset guidance assist.",
    )

    anchor_distance: FloatProperty(
        name="Camera Distance (to Anchor)",
        default=5.0,
        min=0.001,
        soft_max=10000.0,
        description=(
            "Approximate distance from the camera's viewing position to the image anchor point.\n\n"
            "Examples:\n"
            "  • Across a room (~5 m)\n"
            "  • Across a street (~30 m)\n"
            "  • Distant viewpoint or hilltop (hundreds/thousands of meters)\n\n"
            "Use a reasonable estimate—this provides scale context, not exact measurement."
        ),
    )

    unit_height_zbot_ztop: FloatProperty(
        name="Unit Height (ZBot → ZTop)",
        default=2.0,
        min=0.001,
        soft_max=1000.0,
        description=(
            "Approximate real-world height of a known vertical feature between ZBot and ZTop.\n\n"
            "Examples:\n"
            "  • Door height (~2.2 m)\n"
            "  • Building height (~3 m per floor)\n"
            "  • Table height (~0.74 m)\n\n"
            "Use a reasonable estimate—this provides scale context, not exact measurement."
        ),
    )

    # ------------------------------------------------------------------
    # Visibility
    # ------------------------------------------------------------------

    show_guides: BoolProperty(
        name="Show TwinRay Guides",
        default=True,
        description="Show/hide this camera's TwinRay guides and lines",
    )

    show_world_vp_targets: BoolProperty(
        name="World VP Targets",
        default=True,
        description=(
            "Diagnostic overlay: show world-space vanishing point targets as rings, "
            "with minimal dotted rays from ZBot and ZTop."
        ),
    )

    solve_locked: BoolProperty(
        name="Lock Solve",
        default=False,
        description=(
            "Lock this camera's solve state to prevent accidental edits. "
            "When locked, live-solve handle dragging, dollies, and refinement controls are disabled."
        ),
        update=_on_solve_locked_update,
    )

    # --- Hard-lock snapshot (internal) ---
    locked_has_snapshot: BoolProperty(
        name="Solve Lock Snapshot",
        default=False,
        options={'HIDDEN'},
    )
    locked_lens_mm: FloatProperty(
        name="Locked Lens (mm)",
        default=50.0,
        options={'HIDDEN'},
    )
    locked_shift_x: FloatProperty(
        name="Locked Shift X",
        default=0.0,
        options={'HIDDEN'},
    )
    locked_shift_y: FloatProperty(
        name="Locked Shift Y",
        default=0.0,
        options={'HIDDEN'},
    )
    locked_matrix_world: FloatVectorProperty(
        name="Locked Matrix World",
        size=16,
        default=(1.0, 0.0, 0.0, 0.0,
                 0.0, 1.0, 0.0, 0.0,
                 0.0, 0.0, 1.0, 0.0,
                 0.0, 0.0, 0.0, 1.0),
        options={'HIDDEN'},
    )

    # --- UI throttle timestamps (internal) ---
    sl3_last_trim_t: FloatProperty(
        name='(internal) Last Trim Update',
        default=0.0,
        options={'HIDDEN'},
    )
    sl3_last_focal_t: FloatProperty(
        name='(internal) Last Focal Update',
        default=0.0,
        options={'HIDDEN'},
    )

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Fine Tune (Camera) — post-solve trims & optional manual intrinsics
    # ------------------------------------------------------------------
    trim_pitch_deg: FloatProperty(
        name="Pitch Trim (deg)",
        options={'HIDDEN'},
        default=0.0,
        min=-2.0,
        max=2.0,
        soft_min=-0.5,
        soft_max=0.5,
        step=1,
        precision=3,
        description=(
            "Post-solve pitch trim in degrees.\n"
            "Applied AFTER the solver result as a small user adjustment."
        ),
    )

    trim_yaw_deg: FloatProperty(
        name="Yaw Trim (deg)",
        default=0.0,
        min=-2.0,
        max=2.0,
        soft_min=-0.5,
        soft_max=0.5,
        step=1,
        precision=3,
        description=(
            "Post-solve yaw trim in degrees.\n"
            "Applied AFTER the solver result as a small user adjustment."
        ),
    )

    trim_roll_deg: FloatProperty(
        name="Roll Trim (deg)",
        default=0.0,
        min=-45.0,
        max=45.0,
        soft_min=-15.0,
        soft_max=15.0,
        step=1,
        precision=2,
        update=_on_roll_trim_update,
        description=(
            "Post-solve roll trim in degrees.\n"
            "Applied AFTER the solver result as a small user adjustment."
        ),
    )

    foc_auto: BoolProperty(
        name="Auto Focal Length",
        default=True,
        update=_on_focal_update,
        description=(
            "When enabled, SightLine³ may compute/update the camera lens focal length on finalize.\n"
            "Disable to manually override focal length."
        ),
    )

    foc_manual_mm: FloatProperty(
        name="Manual Focal (mm)",
        default=50.0,
        min=1.0,
        max=5000.0,
        soft_min=10.0,
        soft_max=200.0,
        update=_on_focal_update,
        description=(
            "Manual focal length override in mm.\n"
            "Used only when Auto Focal Length is disabled."
        ),
    )

    foc_trim_mm: FloatProperty(
        name="(internal) Focal Trim (mm)",
        default=0.0,
        min=-10.0,
        max=10.0,
        soft_min=-2.0,
        soft_max=2.0,
        precision=3,
        options={'HIDDEN'},
        description="Internal: user micro adjustment applied on top of the current lens value (mm).",
    )

    # ------------------------------------------------------------------
    # Camera Normal Dolly (View Z) — refinement slider
    # ------------------------------------------------------------------
    view_dolly_pct: FloatProperty(
        name="View Dolly (%)",
        default=0.0,
        min=-50.0,
        max=50.0,
        soft_min=-10.0,
        soft_max=10.0,
        step=1,
        precision=3,
        update=_on_view_dolly_update,
        subtype='PERCENTAGE',
        description=(
            "Dolly the camera along its viewing direction (local -Z), as a percentage of the solved camera distance.\n"
            "This is a refinement control applied relative to the last committed match (no cumulative drift)."
        ),
    )

    match_base_cam_loc: FloatVectorProperty(
        name="Match Base Camera Location",
        size=3,
        default=(0.0, 0.0, 0.0),
        subtype='XYZ',
        options={'HIDDEN'},
        description="Internal: camera world location snapshot at the last committed match.",
    )

    match_base_cam_dist: FloatProperty(
        name="Match Base Camera Distance",
        default=0.0,
        min=0.0,
        options={'HIDDEN'},
        description="Internal: camera-to-target distance snapshot at the last committed match.",
    )

    match_base_cam_mw: FloatVectorProperty(
        name="Match Base Camera Matrix",
        size=16,
        default=(0.0,) * 16,
        subtype='NONE',
        options={'HIDDEN'},
        description="Internal: camera world matrix snapshot at the last committed match (roll-neutral baseline).",
    )

    # ------------------------------------------------------------------
    # UV Guides (TwinRay)
    # ------------------------------------------------------------------
    z_bottom_uv: FloatVectorProperty(
        name="Anchor / Z Bottom UV",
        size=2,
        default=(0.45, 0.13),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="Image Anchor (structural) == Z-bottom handle UV",
    )

    z_top_uv: FloatVectorProperty(
        name="Z Top UV",
        size=2,
        default=(0.45, 0.35),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="Primary Z top handle UV (Anchor/ZBOT -> ZTop)",
    )

    x_end_uv: FloatVectorProperty(
        name="X End UV",
        size=2,
        default=(0.75, 0.13),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="X lower ray end (Anchor/ZBOT -> X1)",
    )
    x2_end_uv: FloatVectorProperty(
        name="X2 End UV",
        size=2,
        default=(0.75, 0.35),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="X upper ray end (ZTop -> X2)",
    )

    y_end_uv: FloatVectorProperty(
        name="Y End UV",
        size=2,
        default=(0.25, 0.13),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="Y lower ray end (Anchor/ZBOT -> Y1)",
    )
    y2_end_uv: FloatVectorProperty(
        name="Y2 End UV",
        size=2,
        default=(0.25, 0.35),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="Y upper ray end (ZTop -> Y2)",
    )

    # ------------------------------------------------------------------
    # Additional Vertical Constraints (shared-endpoint Outer Z posts)
    # ------------------------------------------------------------------
    outer_z_enabled: BoolProperty(
        name="Outer Z Constraints",
        default=False,
        description=(
            "Enable two auxiliary vertical constraints to help stabilize tall structures.\n"
            "Z2 shares its TOP with Y2 end; you place Z2 bottom.\n"
            "Z3 shares its TOP with X2 end; you place Z3 bottom."
        ),
    )

    outer_z_use_in_solve_override: BoolProperty(
        name='(internal) Outer Z Use In Solve',
        default=False,
        options={'HIDDEN'},
        description='Internal override to force Outer Z participation before match.',
    )
    outer_z_initialized: BoolProperty(
        name="Outer Z Initialized",
        default=False,
        options={'HIDDEN'},
    )

    z2_bottom_uv: FloatVectorProperty(
        name="Z2 Bottom UV",
        size=2,
        default=(0.25, 0.15),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="Outer Z2 bottom (independent). Z2 top is shared with Y2 end.",
    )

    # NOTE: property name preserved for compatibility; it stores Z3 bottom now.
    z3_top_uv: FloatVectorProperty(
        name="Z3 Bottom UV",
        size=2,
        default=(0.75, 0.33),
        min=0.0, max=1.0,
        subtype='XYZ',
        description="Outer Z3 bottom (independent). Z3 top is shared with X2 end.",
    )

    # ------------------------------------------------------------------
    # Principal Point (PP feel parity with Perspective Plotter)
    # ------------------------------------------------------------------
    principal_uv: FloatVectorProperty(
        name="Principal Point UV",
        size=2,
        default=(0.45, 0.20),
        subtype='XYZ',
        description="Principal Point (user-controlled). Used as projection shift lever.",
    )

    pp_solve_uv: FloatVectorProperty(
        name="Solve Principal UV",
        size=2,
        default=(0.5, 0.5),
        subtype='XYZ',
        options={'HIDDEN'},
        description="Principal point used internally for solving (frozen snapshot for PP feel).",
    )

    pp_solve_lock: BoolProperty(
        name="PP Solve Lock (Internal)",
        default=True,
        options={'HIDDEN'},
        description="Internal: when True, the solver uses pp_solve_uv (a frozen snapshot) instead of principal_uv.",
    )

    pp_mode: EnumProperty(
        name="Principal Point",
        items=[
            ('CENTER', "Fixed (Center)", "Solve assumes the principal point is centered (recommended default). You can still shift projection after solving."),
            ('USER', "User Defined", "Solve uses the principal point you set. Useful for off-center/framed shots, but can be less stable if guides are weak."),
        ],
        default='CENTER',
        update=_sl3_update_pp_mode,
    )

    has_principal_point: BoolProperty(
        name="Use Principal Point",
        default=True,
        description="Enable principal point control",
    )
    principal_initialized: BoolProperty(
        name="Principal Initialized",
        default=False,
        options={'HIDDEN'},
        description="Once PP is initialized or user-moved, never overwrite automatically",
    )

    # Gating flags
    has_anchor: BoolProperty(default=False, options={'HIDDEN'})
    has_primary_fans: BoolProperty(default=False, options={'HIDDEN'})
    has_secondary_fans: BoolProperty(default=False, options={'HIDDEN'})
    has_camera_match: BoolProperty(default=False, options={'HIDDEN'})


class SL3_Settings(PropertyGroup):
    """Scene-level (global) state."""
    is_live_mode: BoolProperty(
        name="Live Solve Mode",
        default=False,
        description="True while TwinRay live-solve modal operator is running",
    )

    active_handle: EnumProperty(
        name="Active Handle",
        items=[
            ('NONE', "None", ""),
            ('PP',   "Principal Point", ""),
            ('ZTOP', "Z Top", ""),
            ('ZBOT', "Anchor / Z Bottom", ""),
            ('X1',   "X End", ""),
            ('X2',   "X2 End", ""),
            ('Y1',   "Y End", ""),
            ('Y2',   "Y2 End", ""),
        ],
        default='NONE',
        description="Which handle is currently being dragged in live mode",
    )

    diagnostics_enabled: BoolProperty(
        name="Diagnostics",
        default=False,
        description="Show developer diagnostics in the UI",
    )

    ui_show_twinray_options: BoolProperty(
        name="TwinRay Options",
        default=True,
        description="Expand/collapse the TwinRay Options section in the Solve Phase UI",
    )

    # ------------------------------------------------------------------
    # Camera Dolly (manual translation helpers)
    # ------------------------------------------------------------------
    dolly_m_per_px: FloatProperty(
        name="Dolly Sensitivity (m/px)",
        default=0.01,
        min=0.000001,
        soft_min=0.0005,
        soft_max=0.10,
        precision=3,
        description=(
            "How far the camera moves (in meters) per pixel of mouse drag when using the Dolly X/Y/Z buttons.\n"
            "Tip: Hold SHIFT while dollying for 10× finer control."
        ),
    )

    # ------------------------------------------------------------------
    # Lens Micro Adjust (UI step size selector)
    # ------------------------------------------------------------------
    foc_micro_step_mm: EnumProperty(
        name="Micro Step (mm)",
        items=[
            ('1.0', "1.0 mm", "Micro nudge step: 1.0 mm"),
            ('0.5', "0.5 mm", "Micro nudge step: 0.5 mm"),
            ('0.1', "0.1 mm", "Micro nudge step: 0.1 mm"),
        ],
        default='0.5',
        description="Step size used by Lens Micro Adjust +/- buttons",
    )

    dolly_speed_pct: FloatProperty(
        name="Dolly Speed (%)",
        default=35.0,
        min=10.0,
        max=100.0,
        subtype='PERCENTAGE',
        description=(
            "User-friendly dolly speed.\n"
            "Intended to scale movement based on the scene reference scale (e.g., camera distance to anchor)."
        ),
    )

    dolly_armed_axis: EnumProperty(
        name="Dolly Armed Axis",
        items=[
            ('NONE', "None", "No dolly axis armed"),
            ('X', "X", "Arm dolly along WORLD X"),
            ('Y', "Y", "Arm dolly along WORLD Y"),
            ('Z', "Z", "Arm dolly along WORLD Z"),
            ('VIEW', "View", "Arm dolly along CAMERA view direction (local -Z)"),
        ],
        default='NONE',
        description=(
            "Armed dolly axis for improved UX (click an axis to arm; click again to disarm). "
            "Not yet wired unless ops implement the arming flow."
        ),
        options={'HIDDEN'},
    )

    # ------------------------------------------------------------------
    # Developer-only tuning (keep out of primary UI)
    # ------------------------------------------------------------------
    live_xy_smoothing: FloatProperty(
        name="XY Live Smoothing",
        default=0.35,
        min=0.0,
        max=1.0,
        description="Smoothing factor for live XY-driven camera rotation (0 = snap, 1 = very slow)",
    )

    # ------------------------------------------------------------------
    # Reporting Controls (global) — used by sl3_report.py
    # ------------------------------------------------------------------
    debug_hud_enabled: BoolProperty(
        name="HUD Report",
        default=False,
        description="Draw a lightweight diagnostic HUD in camera view",
    )
    debug_hud_show_uv: BoolProperty(
        name="HUD: Show UV",
        default=True,
        description="Include UV coordinates in the HUD",
    )

    debug_console_enabled: BoolProperty(
        name="Console Log",
        default=False,
        description="Print diagnostic report lines to the console (throttled)",
    )
    debug_console_interval_s: FloatProperty(
        name="Console Interval (s)",
        default=0.25,
        min=0.05,
        max=5.0,
        description="Minimum time between console logs",
    )

    debug_file_enabled: BoolProperty(
        name="File Log",
        default=False,
        description="Append diagnostic report lines to a log file (throttled)",
    )
    debug_file_interval_s: FloatProperty(
        name="File Interval (s)",
        default=0.50,
        min=0.05,
        max=10.0,
        description="Minimum time between file writes",
    )
    debug_file_path: StringProperty(
        name="Log File Path",
        default="//sl3_debug.log",
        description="File path for logging (supports // relative to .blend)",
    )


def ensure_default_principal_point(s_cam: SL3_CameraSettings) -> None:
    if not s_cam.has_principal_point:
        return
    if s_cam.principal_initialized:
        return

    zt = s_cam.z_top_uv
    zb = s_cam.z_bottom_uv
    s_cam.principal_uv = ((zt[0] + zb[0]) * 0.5, (zt[1] + zb[1]) * 0.5)
    s_cam.principal_initialized = True
    # Initialize solve PP snapshot deterministically
    try:
        if hasattr(s_cam, "pp_mode"):
            if str(getattr(s_cam, "pp_mode", "CENTER")) == "USER":
                s_cam.pp_solve_uv = tuple(s_cam.principal_uv)
                try:
                    s_cam.pp_solve_lock = False
                except Exception:
                    pass
            else:
                s_cam.pp_solve_uv = (0.5, 0.5)
                try:
                    s_cam.pp_solve_lock = True
                except Exception:
                    pass
        else:
            # Legacy behavior
            if getattr(s_cam, 'pp_solve_lock', True):
                s_cam.pp_solve_uv = tuple(s_cam.principal_uv)
    except Exception:
        pass


def apply_principal_point_shift(cam, s_cam: SL3_CameraSettings) -> None:
    """Apply user principal point as camera shift (projection only).

    This matches Perspective Plotter's 'PP feel':
    - PP moves the projection/horizon lever
    - PP does NOT implicitly rotate the camera

    Mapping assumes UV (0.5,0.5) is the camera center (shift=0).
    """
    try:
        if not getattr(s_cam, "has_principal_point", True):
            return
        if cam is None or getattr(cam, "data", None) is None:
            return
        u, v = float(s_cam.principal_uv[0]), float(s_cam.principal_uv[1])
        cam.data.shift_x = (0.5 - u)
        cam.data.shift_y = (0.5 - v)
    except Exception:
        # Never let PP shifting crash modal or draw.
        return


def sl3_snapshot_solve_pp(s_cam) -> None:
    """Freeze the solver principal point snapshot to the current user PP.

    Used to make PP decoupling predictable: solver reads pp_solve_uv when pp_solve_lock is enabled.
    """
    try:
        if s_cam is None:
            return
        if not getattr(s_cam, 'has_principal_point', True):
            return
        if bool(getattr(s_cam, 'pp_solve_lock', True)) and hasattr(s_cam, 'pp_solve_uv'):
            u, v = float(s_cam.principal_uv[0]), float(s_cam.principal_uv[1])
            s_cam.pp_solve_uv = (u, v)
    except Exception:
        return


def ensure_default_outer_z(s_cam: 'SL3_CameraSettings') -> None:
    """Initialize Outer Z defaults once (per camera).

    Updated design (as requested):
      - Z2 TOP is shared with Y2 end (ZTop -> Y2 family endpoint)
      - Z3 TOP is shared with X2 end (ZTop -> X2 family endpoint)
      - Initialize independent endpoints to be parallel to center Z post,
        at half the ZBOT->ZTOP distance in UV space.
    """
    try:
        if not getattr(s_cam, "outer_z_enabled", False):
            return
        if getattr(s_cam, "outer_z_initialized", False):
            return

        zb = Vector((float(s_cam.z_bottom_uv[0]), float(s_cam.z_bottom_uv[1])))
        zt = Vector((float(s_cam.z_top_uv[0]), float(s_cam.z_top_uv[1])))
        dv = (zt - zb)
        L = float(dv.length)
        if L < 1e-6:
            dv = Vector((0.0, 0.25))
            L = float(dv.length)
        v = dv.normalized()
        half = 0.5 * L

        # Shared endpoints
        z2_top = Vector((float(s_cam.y2_end_uv[0]), float(s_cam.y2_end_uv[1])))   # shared TOP
        z3_top = Vector((float(s_cam.x2_end_uv[0]), float(s_cam.x2_end_uv[1])))   # shared TOP

        z2_bot = z2_top - v * half
        z3_bot = z3_top - v * half

        def _cl01(x: float) -> float:
            return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)

        s_cam.z2_bottom_uv = (_cl01(z2_bot.x), _cl01(z2_bot.y))
        s_cam.z3_top_uv = (_cl01(z3_bot.x), _cl01(z3_bot.y))  # property name preserved; stores Z3 bottom
        s_cam.outer_z_initialized = True
    except Exception:
        return