## sl3_ops.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.


from __future__ import annotations

import bpy
from bpy.types import Operator
from mathutils import Vector
from bpy.props import EnumProperty, StringProperty, IntProperty
from bpy_extras.view3d_utils import location_3d_to_region_2d

from . import sl3_instructions

from .sl3_state import (
    get_sl3_settings,
    get_active_camera,
    ensure_default_principal_point,
    ensure_default_outer_z,
    apply_principal_point_shift,
    sl3_snapshot_solve_pp,
    sl3_commit_post_solve_refinement,
)
from .sl3_math import clamp_uv
from . import sl3_solve
from . import sl3_report


_HANDLE_RADIUS_PX = 14.0

def _sl3_reset_guides_to_anchor(s_cam, g, uv):
    """Reset all guide handle state to canonical defaults, translated so ZBOT sits at uv.

    This enforces the rule: Set TwinRay Anchor (and Clear/Remove Guides) must not preserve
    any prior handle positions, including outer Z (Z2/Z3).

    uv: Vector in [0..1]x[0..1]
    """
    base_zb = Vector((0.45, 0.13))
    du = float(uv.x - base_zb.x)
    dv = float(uv.y - base_zb.y)

    def _shift_uv(default_uv):
        u = float(default_uv[0]) + du
        v = float(default_uv[1]) + dv
        u, v = clamp_uv(u, v)
        return (u, v)

    # Canonical guide defaults (shifted)
    s_cam.z_bottom_uv = _shift_uv((0.45, 0.13))
    s_cam.z_top_uv    = _shift_uv((0.45, 0.35))

    s_cam.x_end_uv  = _shift_uv((0.75, 0.13))
    s_cam.x2_end_uv = _shift_uv((0.75, 0.35))

    s_cam.y_end_uv  = _shift_uv((0.25, 0.13))
    s_cam.y2_end_uv = _shift_uv((0.25, 0.35))

    # Outer Z defaults (shifted)
    if hasattr(s_cam, 'z2_bottom_uv'):
        s_cam.z2_bottom_uv = _shift_uv((0.25, 0.33))
    if hasattr(s_cam, 'z3_top_uv'):
        # Property name preserved; semantically stores Z3 bottom
        s_cam.z3_top_uv = _shift_uv((0.75, 0.33))

    # Principal point state — always center on anchor set
    if hasattr(s_cam, 'principal_uv'):
        # PP is an intrinsic/framing reference, not a guide handle.
        # When setting a new TwinRay Anchor, default PP should be the image center.
        s_cam.principal_uv = (0.5, 0.5)
    if hasattr(s_cam, 'pp_solve_uv'):
        try:
            s_cam.pp_solve_uv = (0.5, 0.5)
        except Exception:
            pass
    if hasattr(s_cam, 'principal_initialized'):
        # Mark initialized so ensure_default_principal_point() does not overwrite it.
        s_cam.principal_initialized = True

    # Force outer-Z re-init next time (prevents remembered state)
    if hasattr(s_cam, 'outer_z_initialized'):
        try:
            s_cam.outer_z_initialized = False
        except Exception:
            pass

    # Clear live-edit state defensively
    try:
        _safe_set_enum(g, 'active_handle', 'NONE', fallback='NONE')
        g.is_live_mode = False
    except Exception:
        pass

_ACTIVE_DOLLY_OP = None  # active SL3_OT_camera_dolly instance (singleton modal)


class SL3_OT_pick_bg_image(Operator):
    """Pick (or replace) the active Camera Background Image for the active camera."""

    bl_idname = "sl3.pick_bg_image"
    bl_label = "Select"
    bl_options = {'REGISTER', 'UNDO'}

    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(
        default="*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.exr;*.bmp",
        options={'HIDDEN'},
    )

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        cam = get_active_camera(context)
        if cam is None or getattr(cam, "data", None) is None:
            self.report({'WARNING'}, "No active camera found.")
            return {'CANCELLED'}

        cam_data = cam.data
        bg_list = getattr(cam_data, "background_images", None)
        if bg_list is None:
            self.report({'WARNING'}, "Camera Background Images are unavailable in this Blender build.")
            return {'CANCELLED'}

        # Load (or reuse) image datablock
        path = str(self.filepath or "").strip()
        if not path:
            self.report({'WARNING'}, "No image selected.")
            return {'CANCELLED'}

        try:
            img = bpy.data.images.load(path, check_existing=True)
        except Exception as ex:
            self.report({'WARNING'}, f"Failed to load image: {ex}")
            return {'CANCELLED'}

        # Ensure we have a slot to assign
        if len(bg_list) == 0:
            try:
                slot = bg_list.new()
                idx = 0
            except Exception:
                # Fallback to operator if collection.new() isn't available
                try:
                    bpy.ops.camera.background_image_add()
                    idx = int(getattr(bg_list, 'active_index', 0)) if hasattr(bg_list, 'active_index') else 0
                    slot = bg_list[idx] if len(bg_list) else None
                except Exception:
                    slot = None
                    idx = 0
        else:
            idx = int(getattr(bg_list, 'active_index', 0)) if hasattr(bg_list, 'active_index') else 0
            if idx < 0 or idx >= len(bg_list):
                idx = 0
            slot = bg_list[idx]

        if slot is None:
            self.report({'WARNING'}, "Unable to create/select a background image slot.")
            return {'CANCELLED'}

        slot.image = img
        # Helpful defaults
        if hasattr(slot, 'alpha'):
            slot.alpha = float(getattr(slot, 'alpha', 0.6)) or 0.6
        if hasattr(slot, 'display_depth'):
            try:
                slot.display_depth = 'FRONT'
            except Exception:
                pass
        if hasattr(slot, 'frame_method'):
            try:
                slot.frame_method = 'FIT'
            except Exception:
                pass

        if hasattr(bg_list, 'active_index'):
            try:
                bg_list.active_index = idx
            except Exception:
                pass

        if hasattr(cam_data, 'show_background_images'):
            cam_data.show_background_images = True

        return {'FINISHED'}


def _sl3_block_if_locked(op: Operator, context, cam, action: str = "This action") -> bool:
    """Return True if blocked (camera solve is locked)."""
    try:
        if cam and getattr(cam, "data", None) is not None:
            s_cam = getattr(cam.data, "sl3_cam_settings", None)
            if s_cam is not None and bool(getattr(s_cam, "solve_locked", False)):
                try:
                    op.report({'WARNING'}, f"{action} is disabled while Solve Lock is enabled.")
                except Exception:
                    pass
                return True
    except Exception:
        pass
    return False



# -----------------------------
# Solve pipeline hook
# -----------------------------

def _run_solve_pipeline(context, cam, s_cam, g) -> None:
    """
    Centralized solve entrypoint.

    Preferred:
      sl3_solve.sl3_solve_pipeline(...)  # new multi-phase pipeline (orientation + anchor translation + future phases)

    Fallback:
      sl3_solve.sl3_live_update(...)     # legacy orientation-only live solve
    """
    fn = getattr(sl3_solve, "sl3_solve_pipeline", None)
    if callable(fn):
        fn(context, cam, s_cam, g)
    else:
        sl3_solve.sl3_live_update(context, cam, s_cam, g)


def _apply_manual_focal_if_needed(context, cam, s_cam, settings) -> bool:
    """
    If per-camera focal override is present and Auto is OFF, apply manual mm to cam.data.lens.

    Returns True if lens was changed.
    """
    if cam is None or getattr(cam, "data", None) is None or s_cam is None:
        return False

    if not hasattr(s_cam, "foc_auto") or not hasattr(s_cam, "foc_manual_mm"):
        return False

    try:
        if bool(s_cam.foc_auto):
            return False
    except Exception:
        return False

    try:
        f_mm = float(s_cam.foc_manual_mm)
    except Exception:
        return False

    if f_mm <= 0.0:
        return False

    try:
        cur = float(getattr(cam.data, "lens", 0.0))
    except Exception:
        cur = 0.0

    if abs(cur - f_mm) > 1e-6:
        try:
            cam.data.lens = f_mm
            return True
        except Exception:
            return False

    return False


def _try_run_foc_on_mouse_up(context, cam, s_cam, settings) -> None:
    """
    Optional: on handle mouse-up, run a one-shot FOC solve if available.
    """
    if hasattr(s_cam, "foc_auto"):
        try:
            if not bool(s_cam.foc_auto):
                return
        except Exception:
            pass

    fn = getattr(sl3_solve, "sl3_foc_solve_once", None)
    if not callable(fn):
        return

    try:
        did = bool(fn(context, cam, s_cam, settings))
    except Exception:
        did = False

    if did:
        try:
            sl3_solve.sl3_live_update(context, cam, s_cam, settings)
        except Exception:
            pass


# -----------------------------
# Camera frame helpers
# -----------------------------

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


def _frame_xy_to_uv(frame_min: Vector, frame_max: Vector, xy: Vector) -> Vector:
    w = frame_max.x - frame_min.x
    h = frame_max.y - frame_min.y
    if w <= 1 or h <= 1:
        return Vector((0.5, 0.5))

    u = (xy.x - frame_min.x) / w
    v = (xy.y - frame_min.y) / h
    u, v = clamp_uv(u, v)
    return Vector((u, v))


def _frame_xy_to_uv_unclamped(frame_min: Vector, frame_max: Vector, xy: Vector) -> Vector:
    """Same as _frame_xy_to_uv, but does NOT clamp to [0..1]. Used for PP only."""
    w = frame_max.x - frame_min.x
    h = frame_max.y - frame_min.y
    if w <= 1 or h <= 1:
        return Vector((0.5, 0.5))

    u = (xy.x - frame_min.x) / w
    v = (xy.y - frame_min.y) / h
    return Vector((u, v))


def _pick_handle(frame_min: Vector, frame_max: Vector, mouse_xy: Vector, s_cam) -> str:
    candidates = {
        'PP':   Vector(s_cam.principal_uv),
        'ZTOP': Vector(s_cam.z_top_uv),
        'ZBOT': Vector(s_cam.z_bottom_uv),  # Anchor
        'X1':   Vector(s_cam.x_end_uv),
        'X2':   Vector(s_cam.x2_end_uv),
        'Y1':   Vector(s_cam.y_end_uv),
        'Y2':   Vector(s_cam.y2_end_uv),
    }

    if getattr(s_cam, 'outer_z_enabled', False):
        try:
            candidates['Z2BOT'] = Vector(s_cam.z2_bottom_uv)
            candidates['Z3BOT'] = Vector(s_cam.z3_top_uv)  # stored as z3_top_uv (Z3 bottom)
        except Exception:
            pass

    best_id = 'NONE'
    best_d2 = (_HANDLE_RADIUS_PX * _HANDLE_RADIUS_PX)

    for hid, uv in candidates.items():
        p = _uv_to_frame_xy(frame_min, frame_max, uv)

        radius = _HANDLE_RADIUS_PX * (1.35 if hid == 'ZBOT' else 1.0)

        d2 = (p.x - mouse_xy.x) ** 2 + (p.y - mouse_xy.y) ** 2
        if d2 <= (radius * radius) and d2 <= best_d2:
            best_d2 = d2
            best_id = hid

    return best_id


def _set_handle_uv(s_cam, handle_id: str, uv: Vector) -> None:
    if handle_id == 'PP':
        s_cam.principal_uv = (uv.x, uv.y)
        s_cam.principal_initialized = True
    elif handle_id == 'ZTOP':
        s_cam.z_top_uv = (uv.x, uv.y)
    elif handle_id == 'ZBOT':
        s_cam.z_bottom_uv = (uv.x, uv.y)
    elif handle_id == 'X1':
        s_cam.x_end_uv = (uv.x, uv.y)
    elif handle_id == 'X2':
        s_cam.x2_end_uv = (uv.x, uv.y)
    elif handle_id == 'Y1':
        s_cam.y_end_uv = (uv.x, uv.y)
    elif handle_id == 'Y2':
        s_cam.y2_end_uv = (uv.x, uv.y)
    elif handle_id == 'Z2BOT':
        s_cam.z2_bottom_uv = (uv.x, uv.y)
    elif handle_id == 'Z3BOT':
        s_cam.z3_top_uv = (uv.x, uv.y)


def _safe_set_enum(settings, prop_name: str, value: str, fallback: str = 'NONE') -> str:
    try:
        setattr(settings, prop_name, value)
        return value
    except Exception:
        try:
            setattr(settings, prop_name, fallback)
        except Exception:
            pass
        return fallback


# -----------------------------
# Fine Tune operators
# -----------------------------



class SL3_OT_close_instructions_popup(Operator):
    """Close the Instructions popup."""

    bl_idname = "sl3.close_instructions_popup"
    bl_label = "Close"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        return {'FINISHED'}


class SL3_OT_show_instructions_manual(Operator):
    """Show the SightLine³ Instructions Manual."""

    bl_idname = "sl3.show_instructions_manual"
    bl_label = "Instructions Manual"
    bl_options = {'INTERNAL'}

    active_section: IntProperty(
        name="Section",
        default=0,
        min=0,
    )

    # --- UI helper ---------------------------------------------------------
    @staticmethod
    def _draw_wrapped_label(col, text: str, max_chars: int = 85):
        """Draw text as multiple Blender labels with simple word-wrapping."""
        import textwrap

        # Preserve very short strings as-is
        if not text or len(text) <= max_chars:
            col.label(text=text)
            return

        for wrapped in textwrap.wrap(
            text,
            width=max_chars,
            break_long_words=False,
            break_on_hyphens=False,
        ):
            col.label(text=wrapped)

    # ----------------------------------------------------------------------

    def invoke(self, context, event):
        # Wider dialog improves readability, but wrapping is the real fix.
        return context.window_manager.invoke_popup(self, width=520)

    def draw(self, context):
        layout = self.layout
        sections = sl3_instructions.get_instructions_v1()

        if not sections:
            layout.label(text="No instructions content found.", icon='ERROR')
            return

        # Clamp in case content changes
        self.active_section = max(0, min(self.active_section, len(sections) - 1))

        # ---- Usage hint + index map ----
        layout.label(text="Use the Section selector below to switch topics:", icon='INFO')

        hint_box = layout.box()
        hint_col = hint_box.column(align=False)

        # List sections in order, e.g. "0: Overview"
        for i, s in enumerate(sections):
            hint_col.label(text=f"{i}: {s.title}")

        layout.separator(factor=0.8)

        # ---- Section selector (compact + scalable) ----
        row = layout.row(align=True)
        row.label(text="Selection:")
        sub = row.row(align=True)
        try:
            sub.ui_units_x = 6.0
        except Exception:
            pass
        sub.prop(self, "active_section", text="")

        layout.separator(factor=0.8)

        # ---- Selected section ----
        sec = sections[self.active_section]
        layout.label(text=sec.title, icon='HELP')

        box = layout.box()
        col = box.column(align=False)

        # Draw body with reliable multi-line behavior + soft-wrapping
        for line in sec.body.splitlines():
            if line.strip() == "":
                col.separator(factor=0.6)
            else:
                self._draw_wrapped_label(col, line, max_chars=85)

        layout.separator(factor=0.9)
        r = layout.row(align=True)
        r.scale_y = 1.10
        r.operator("sl3.close_instructions_popup", text="Close", icon='PANEL_CLOSE')

    def execute(self, context):
        return {'FINISHED'}

    
class SL3_OT_foc_snap_to_auto(Operator):
    bl_idname = "sl3.foc_snap_to_auto"
    bl_label = "Snap to Auto"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cam = get_active_camera(context)
        if not cam:
            self.report({'ERROR'}, "No active camera in scene.")
            return {'CANCELLED'}

        if _sl3_block_if_locked(self, context, cam, "Snap to Auto Focal"):
            return {'CANCELLED'}

        s_cam = cam.data.sl3_cam_settings
        ensure_default_principal_point(s_cam)
        ensure_default_outer_z(s_cam)

        # Freeze the solve principal point snapshot on entry (PP feel parity).
        try:
            if getattr(s_cam, "pp_solve_lock", True):
                s_cam.pp_solve_uv = tuple(s_cam.principal_uv)
        except Exception:
            pass

        # If properties aren't present yet, just succeed quietly.
        if not hasattr(s_cam, "foc_auto") or not hasattr(s_cam, "foc_manual_mm"):
            context.area.tag_redraw()
            return {'FINISHED'}

        # Switch to auto, and set manual mm to current lens as a sensible fallback value
        try:
            s_cam.foc_auto = True
        except Exception:
            pass

        try:
            s_cam.foc_manual_mm = float(getattr(cam.data, "lens", 50.0))
        except Exception:
            pass

        # Optional: run one-shot auto focal solve immediately if available (safe)
        try:
            _try_run_foc_on_mouse_up(context, cam, s_cam, get_sl3_settings(context))
        except Exception:
            pass

        sl3_report.report_event(context, cam, s_cam, get_sl3_settings(context), event_tag="EVENT: FOC Snap To Auto")
        context.area.tag_redraw()
        return {'FINISHED'}


# -----------------------------
# Camera Dolly helpers
# -----------------------------

def _get_dolly_m_per_px(context, cam_obj, s_cam, g) -> float:
    if hasattr(g, "dolly_speed_pct") and s_cam is not None and hasattr(s_cam, "anchor_distance"):
        try:
            dist = float(max(0.001, float(getattr(s_cam, "anchor_distance", 5.0))))
            pct = float(getattr(g, "dolly_speed_pct", 35.0))
            pct = max(10.0, min(100.0, pct))
            return dist * 0.001 * (pct / 100.0)
        except Exception:
            pass

    try:
        return float(getattr(g, "dolly_m_per_px", 0.01))
    except Exception:
        return 0.01


def _set_header(context, text: str | None) -> None:
    try:
        if context and getattr(context, "area", None):
            context.area.header_text_set(text=text)
    except Exception:
        pass


# -------------------
# ------------------------------------------------------------
# Lens Micro Adjust (Focal Length Nudge)
# ------------------------------------------------------------

class SL3_OT_foc_nudge(bpy.types.Operator):
    """Micro-adjust the camera focal length in mm (non-destructive)."""
    bl_idname = "sl3.foc_nudge"
    bl_label = "Focal Nudge"
    bl_options = {'UNDO'}

    direction: bpy.props.EnumProperty(
        name="Direction",
        items=[
            ('PLUS', "+", "Increase focal length"),
            ('MINUS', "-", "Decrease focal length"),
        ],
        default='PLUS',
    )

    def execute(self, context):
        cam_obj = get_active_camera(context)
        if cam_obj is None or getattr(cam_obj, "data", None) is None:
            self.report({'WARNING'}, "No active camera")
            return {'CANCELLED'}

        cam_data = cam_obj.data
        s_cam = getattr(cam_data, "sl3_cam_settings", None)
        if s_cam is None:
            self.report({'WARNING'}, "Camera has no SightLine³ settings")
            return {'CANCELLED'}

        # Respect Solve Lock
        if bool(getattr(s_cam, "solve_locked", False)):
            self.report({'WARNING'}, "Focal adjust is disabled while Solve Lock is enabled.")
            return {'CANCELLED'}

        g = get_sl3_settings(context)
        try:
            step = float(getattr(g, "foc_micro_step_mm", "0.5"))
        except Exception:
            step = 0.5

        sign = 1.0 if self.direction == 'PLUS' else -1.0
        delta = sign * step

        # Apply directly to the Blender camera lens.
        # IMPORTANT: This is a refinement control and must NOT re-run the solver.
        try:
            cur = float(getattr(cam_data, "lens", 50.0))
        except Exception:
            cur = 50.0

        new_lens = max(1.0, cur + delta)

        from .sl3_state import sl3_internal_edit_scope
        with sl3_internal_edit_scope():
            cam_data.lens = new_lens

        # Track trim (informational only)
        try:
            if hasattr(s_cam, "foc_trim_mm"):
                s_cam.foc_trim_mm = float(getattr(s_cam, "foc_trim_mm", 0.0)) + delta
        except Exception:
            pass

        try:
            context.area.tag_redraw()
        except Exception:
            pass
        return {'FINISHED'}


class SL3_OT_foc_trim_reset(bpy.types.Operator):
    """Reset Lens Micro Adjust trim (does not affect other solve state)."""
    bl_idname = "sl3.foc_trim_reset"
    bl_label = "Reset Trim"
    bl_options = {'UNDO'}

    def execute(self, context):
        cam_obj = get_active_camera(context)
        if cam_obj is None or getattr(cam_obj, "data", None) is None:
            self.report({'WARNING'}, "No active camera")
            return {'CANCELLED'}

        cam_data = cam_obj.data
        s_cam = getattr(cam_data, "sl3_cam_settings", None)
        if s_cam is None:
            self.report({'WARNING'}, "Camera has no SightLine³ settings")
            return {'CANCELLED'}

        if bool(getattr(s_cam, "solve_locked", False)):
            self.report({'WARNING'}, "Reset Trim is disabled while Solve Lock is enabled.")
            return {'CANCELLED'}

        # Best-effort: subtract the stored trim from the current lens, then clear trim.
        try:
            trim = float(getattr(s_cam, "foc_trim_mm", 0.0))
        except Exception:
            trim = 0.0

        try:
            cur = float(getattr(cam_data, "lens", 50.0))
        except Exception:
            cur = 50.0

        from .sl3_state import sl3_internal_edit_scope
        with sl3_internal_edit_scope():
            cam_data.lens = max(1.0, cur - trim)

        try:
            if hasattr(s_cam, "foc_trim_mm"):
                s_cam.foc_trim_mm = 0.0
        except Exception:
            pass

        try:
            context.area.tag_redraw()
        except Exception:
            pass
        return {'FINISHED'}


class SL3_OT_camera_dolly(Operator):
    """
    Camera Dolly modal (WORLD X/Y/Z + CAMERA View -Z).

    UX contract:
      - Click Dolly X/Y/Z to arm that axis (button stays highlighted while armed).
      - Move cursor into the 3D Viewport.
      - LMB press + drag to move the camera along the armed axis.
      - Release LMB to stop; you may press+drag again (still armed).
      - RMB or ESC to cancel and disarm.
      - Clicking another Dolly button switches axis immediately.
      - Clicking the same Dolly button again disarms (and ends the modal).
    """
    bl_idname = "sl3.camera_dolly"
    bl_label = "Camera Dolly"
    bl_options = {'REGISTER', 'UNDO'}

    axis: EnumProperty(
        name="Axis",
        items=[
            ('X', "X", "Dolly along WORLD X"),
            ('Y', "Y", "Dolly along WORLD Y"),
            ('Z', "Z", "Dolly along WORLD Z"),
            ('VIEW', "View", "Dolly along CAMERA view direction (local -Z)"),
        ],
        default='X',
    )

    # --- modal state
    _arm_start_loc: Vector | None = None      # camera loc when armed
    _drag_start_loc: Vector | None = None     # camera loc when current drag began
    _drag_start_mouse: Vector | None = None   # mouse pos when current drag began (region coords)
    _axis_world: Vector | None = None
    _axis_screen_dir: Vector | None = None
    _dragging: bool = False
    _header_prev: str | None = None
    _restore_on_cancel: bool = True

    def _compute_axis_world(self, cam_obj=None) -> Vector:
        # WORLD axes for predictable UX, plus CAMERA View -Z when requested.
        if self.axis == 'X':
            return Vector((1.0, 0.0, 0.0))
        if self.axis == 'Y':
            return Vector((0.0, 1.0, 0.0))
        if self.axis == 'Z':
            return Vector((0.0, 0.0, 1.0))
        # CAMERA view direction (local -Z), normalized in world space.
        try:
            if cam_obj is not None:
                v = cam_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))
                if v.length > 1e-12:
                    v.normalize()
                    return v
        except Exception:
            pass
        # Fallback
        return Vector((0.0, 0.0, -1.0))

    def _compute_axis_screen_dir(self, context, cam_obj, axis_world: Vector) -> Vector | None:
        """
        Approximate screen direction (pixels) of a world axis by projecting two 3D points.
        Used to interpret mouse movement along the dolly axis even in perspective view.
        """
        region = getattr(context, "region", None)
        rv3d = getattr(context, "region_data", None)
        if region is None or rv3d is None:
            return None

        p0 = cam_obj.matrix_world.to_translation()
        p1 = p0 + axis_world

        a = location_3d_to_region_2d(region, rv3d, p0)
        b = location_3d_to_region_2d(region, rv3d, p1)
        if a is None or b is None:
            return None

        d = Vector((float(b.x - a.x), float(b.y - a.y)))
        if d.length < 1e-6:
            return None
        d.normalize()
        return d

    def _push_header(self, context, text: str | None) -> None:
        try:
            if context and getattr(context, "area", None):
                if self._header_prev is None:
                    # stash previous once
                    try:
                        self._header_prev = context.area.header_text_get()
                    except Exception:
                        self._header_prev = None
                context.area.header_text_set(text=text)
        except Exception:
            pass

    def _pop_header(self, context) -> None:
        try:
            if context and getattr(context, "area", None):
                context.area.header_text_set(text=None)
        except Exception:
            pass
        self._header_prev = None

    def _sync_armed_axis(self, context, axis: str) -> None:
        g = get_sl3_settings(context)
        if g is not None and hasattr(g, "dolly_armed_axis"):
            try:
                setattr(g, "dolly_armed_axis", axis)
            except Exception:
                pass

    def _disarm(self, context) -> None:
        self._sync_armed_axis(context, 'NONE')
        self._pop_header(context)
        try:
            if context.area:
                context.area.tag_redraw()
        except Exception:
            pass

    def _cancel_internal(self, context, cam_obj) -> set[str]:
        # Exit the dolly modal and disarm, but DO NOT revert camera position.
        # RMB/ESC is treated as 'stop dolly', not 'undo movement'.
        self._disarm(context)

        try:
            context.window.cursor_modal_restore()
        except Exception:
            pass

        global _ACTIVE_DOLLY_OP
        if _ACTIVE_DOLLY_OP is self:
            _ACTIVE_DOLLY_OP = None

        # Commit refined camera as new authoritative base state (even when Solve Lock is OFF)
        try:
            s_cam = cam_obj.data.sl3_cam_settings if getattr(cam_obj, 'data', None) else None
            sl3_commit_post_solve_refinement(context, cam_obj, s_cam)
        except Exception:
            pass

        return {'FINISHED'}

    def _finish_internal(self, context) -> set[str]:
        # Keep current location, just disarm & exit.
        self._disarm(context)

        try:
            context.window.cursor_modal_restore()
        except Exception:
            pass

        global _ACTIVE_DOLLY_OP
        if _ACTIVE_DOLLY_OP is self:
            _ACTIVE_DOLLY_OP = None

        # Commit refined camera as new authoritative base state (even when Solve Lock is OFF)
        try:
            cam_obj = get_active_camera(context)
            if cam_obj and getattr(cam_obj, 'data', None):
                sl3_commit_post_solve_refinement(context, cam_obj, cam_obj.data.sl3_cam_settings)
        except Exception:
            pass

        return {'FINISHED'}

    def invoke(self, context, event):
        cam = get_active_camera(context)
        if not cam:
            self.report({'ERROR'}, "No active camera in scene.")
            return {'CANCELLED'}

        if _sl3_block_if_locked(self, context, cam, "Camera Dolly"):
            return {'CANCELLED'}

        s_cam = cam.data.sl3_cam_settings
        try:
            if bool(getattr(s_cam, "solve_locked", False)):
                self.report({'WARNING'}, "Solve is locked for this camera. Unlock Solve to use camera dollies.")
                return {'CANCELLED'}
        except Exception:
            pass
        if not bool(getattr(s_cam, "has_camera_match", False)):
            self.report({'WARNING'}, "Apply a camera match first (adjust TwinFan handles, then finalize).")
            return {'CANCELLED'}

        g = get_sl3_settings(context)
        prev_axis = 'NONE'
        if g is not None and hasattr(g, "dolly_armed_axis"):
            prev_axis = str(getattr(g, "dolly_armed_axis", "NONE"))

        global _ACTIVE_DOLLY_OP

        # If another dolly modal is active, switch to this axis (keep current location).
        if _ACTIVE_DOLLY_OP is not None and _ACTIVE_DOLLY_OP != self:
            try:
                _ACTIVE_DOLLY_OP._restore_on_cancel = False
            except Exception:
                pass
            try:
                _ACTIVE_DOLLY_OP._disarm(context)  # clear highlight on UI immediately
            except Exception:
                pass
            try:
                _ACTIVE_DOLLY_OP.cancel(context)
            except Exception:
                # fall back: just drop reference
                _ACTIVE_DOLLY_OP = None

        # Clicking the same axis again DISARMS (and ends the current modal if it's ours).
        if prev_axis == self.axis and _ACTIVE_DOLLY_OP is None:
            # Already armed but no modal? Just disarm.
            self._sync_armed_axis(context, 'NONE')
            self._pop_header(context)
            try:
                if context.area:
                    context.area.tag_redraw()
            except Exception:
                pass
            return {'FINISHED'}

        if prev_axis == self.axis and _ACTIVE_DOLLY_OP is not None:
            # If we're re-invoked while already active on same axis, treat as disarm request.
            try:
                _ACTIVE_DOLLY_OP._restore_on_cancel = False
            except Exception:
                pass
            try:
                return _ACTIVE_DOLLY_OP._finish_internal(context)
            except Exception:
                _ACTIVE_DOLLY_OP = None
                self._sync_armed_axis(context, 'NONE')
                return {'FINISHED'}

        # Arm this axis.
        self._sync_armed_axis(context, self.axis)

        self._arm_start_loc = cam.location.copy()
        self._drag_start_loc = None
        self._drag_start_mouse = None
        self._dragging = False
        self._restore_on_cancel = False

        self._axis_world = self._compute_axis_world(cam)
        self._axis_screen_dir = self._compute_axis_screen_dir(context, cam, self._axis_world)

        # Visual cue
        try:
            context.window.cursor_modal_set('SCROLL_XY')
        except Exception:
            pass

        self._push_header(
            context,
            f"Dolly {('View' if self.axis=='VIEW' else self.axis)}: LMB-drag in viewport to move • SHIFT=Fine • RMB/ESC=Cancel • Click other Dolly to switch",
        )

        _ACTIVE_DOLLY_OP = self
        context.window_manager.modal_handler_add(self)

        try:
            if context.area:
                context.area.tag_redraw()
        except Exception:
            pass

        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        cam = get_active_camera(context)
        if not cam:
            return {'CANCELLED'}

        # Cancel + disarm (restore to arming loc)
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            return self._cancel_internal(context, cam)

        # If user clicks another dolly button, that invoke() will cancel/switch us.
        # We just keep running until then.

        # Start a drag on LMB press
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            self._dragging = True
            self._drag_start_mouse = Vector((event.mouse_region_x, event.mouse_region_y))
            self._drag_start_loc = cam.location.copy()
            return {'RUNNING_MODAL'}

        # Stop a drag on LMB release (remain armed)
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self._dragging = False
            self._drag_start_mouse = None
            self._drag_start_loc = None

            # Interaction ended: commit refinement as authoritative post-solve state.
            try:
                s_cam = cam.data.sl3_cam_settings if getattr(cam, 'data', None) else None
                sl3_commit_post_solve_refinement(context, cam, s_cam)
            except Exception:
                pass
            return {'RUNNING_MODAL'}

        # Apply movement while dragging
        if event.type == 'MOUSEMOVE' and self._dragging and self._drag_start_mouse is not None and self._drag_start_loc is not None:
            g = get_sl3_settings(context)
            s_cam = cam.data.sl3_cam_settings if getattr(cam, "data", None) else None

            meters_per_px = _get_dolly_m_per_px(context, cam, s_cam, g)
            if event.shift:
                meters_per_px *= 0.1

            mouse = Vector((event.mouse_region_x, event.mouse_region_y))
            dm = mouse - self._drag_start_mouse

            if self._axis_screen_dir is not None:
                s_px = float(dm.dot(self._axis_screen_dir))
            else:
                # fallback: horizontal
                s_px = float(dm.x)

            delta_m = s_px * meters_per_px
            axis_world = self._axis_world if self._axis_world is not None else self._compute_axis_world()

            # For View dolly, always track the current camera orientation.
            if self.axis == 'VIEW':
                try:
                    axis_world = cam.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))
                    if axis_world.length > 1e-12:
                        axis_world.normalize()
                except Exception:
                    pass

            try:
                cam.location = self._drag_start_loc + (axis_world * delta_m)
            except Exception:
                pass

            try:
                if context.area:
                    context.area.tag_redraw()
            except Exception:
                pass

            return {'RUNNING_MODAL'}

        return {'RUNNING_MODAL'}

    def cancel(self, context):
        cam = get_active_camera(context)
        if not cam:
            return {'CANCELLED'}
        return self._cancel_internal(context, cam)


# -----------------------------
# Main operators
# -----------------------------

class SL3_OT_set_anchor(Operator):
    bl_idname = "sl3.set_anchor"
    bl_label = "Set Image Anchor"
    bl_options = {'REGISTER', 'UNDO'}

    _frame_min: Vector | None = None
    _frame_max: Vector | None = None

    def invoke(self, context, event):
        cam = get_active_camera(context)
        if not cam:
            self.report({'ERROR'}, "No active camera in scene.")
            return {'CANCELLED'}

        if _sl3_block_if_locked(self, context, cam, "Set TwinRay Anchor"):
            return {'CANCELLED'}

        # Guardrail: entering Set TwinRay Guides can destroy an otherwise good solve.
        # Confirm only when this camera already has guide/solve state.
        try:
            s_cam = cam.data.sl3_cam_settings
            if bool(getattr(s_cam, 'has_anchor', False)) or bool(getattr(s_cam, 'has_camera_match', False)):
                return context.window_manager.invoke_confirm(self, event)
        except Exception:
            pass

        rect = _camera_frame_rect(context, cam)
        if rect is None:
            self.report({'ERROR'}, "Camera view not available in this region.")
            return {'CANCELLED'}

        self._frame_min, self._frame_max = rect
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        cam = get_active_camera(context)
        if not cam:
            return {'CANCELLED'}

        if _sl3_block_if_locked(self, context, cam, "Set TwinRay Anchor"):
            return {'CANCELLED'}

        g = get_sl3_settings(context)
        s_cam = cam.data.sl3_cam_settings
        ensure_default_principal_point(s_cam)
        ensure_default_outer_z(s_cam)

        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            return {'CANCELLED'}

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            mouse = Vector((event.mouse_region_x, event.mouse_region_y))
            uv = _frame_xy_to_uv(self._frame_min, self._frame_max, mouse)

            # Reset ALL handle state (including Z2/Z3) when setting anchor
            _sl3_reset_guides_to_anchor(s_cam, g, uv)

            # Freeze solve-PP snapshot at a deterministic transition (anchor set)
            sl3_snapshot_solve_pp(s_cam)

            s_cam.has_anchor = True
            s_cam.has_primary_fans = True
            s_cam.has_secondary_fans = True
            s_cam.has_camera_match = False

            _run_solve_pipeline(context, cam, s_cam, g)
            sl3_report.report_event(context, cam, s_cam, g, event_tag="EVENT: Anchor Set")

            context.area.tag_redraw()
            return {'FINISHED'}


        return {'RUNNING_MODAL'}


class SL3_OT_live_solve_mode(Operator):
    """Edit TwinRay guide handles in the viewport. Exit with ESC or Right Mouse to finish."""
    bl_idname = "sl3.live_solve_mode"
    bl_label = "TwinRay Live Solve"
    bl_description = "Edit TwinRay guide handles in the viewport. Exit with ESC or Right Mouse to finish."
    bl_options = {'REGISTER', 'UNDO'}

    _active_handle_raw: str = 'NONE'

    def invoke(self, context, event):
        settings = get_sl3_settings(context)
        cam = get_active_camera(context)
        if not cam:
            self.report({'ERROR'}, "No active camera in scene.")
            return {'CANCELLED'}

        s_cam = cam.data.sl3_cam_settings

        # Respect per-camera solve lock
        try:
            if bool(getattr(s_cam, "solve_locked", False)):
                self.report({'WARNING'}, "Solve is locked for this camera. Unlock Solve to edit guides.")
                return {'CANCELLED'}
        except Exception:
            pass

        ensure_default_principal_point(s_cam)
        ensure_default_outer_z(s_cam)

        if not bool(getattr(s_cam, "has_anchor", False)):
            self.report({'WARNING'}, "Set the Image Anchor first.")
            return {'CANCELLED'}

        s_cam.show_guides = True

        settings.is_live_mode = True
        _safe_set_enum(settings, "active_handle", "NONE", fallback="NONE")
        self._active_handle_raw = 'NONE'

        sl3_report.report_event(context, cam, s_cam, settings, event_tag="EVENT: Enter Live Solve")

        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def _force_exit_clean(self, context, cam, s_cam, settings, event_tag: str):
        try:
            sl3_report.report_event(context, cam, s_cam, settings, event_tag=event_tag)
        except Exception:
            pass
        try:
            settings.is_live_mode = False
        except Exception:
            pass
        _safe_set_enum(settings, "active_handle", "NONE", fallback="NONE")
        self._active_handle_raw = 'NONE'
        try:
            context.area.tag_redraw()
        except Exception:
            pass

    def modal(self, context, event):
        settings = get_sl3_settings(context)
        cam = get_active_camera(context)
        if not cam:
            try:
                settings.is_live_mode = False
            except Exception:
                pass
            _safe_set_enum(settings, "active_handle", "NONE", fallback="NONE")
            self._active_handle_raw = 'NONE'
            return {'CANCELLED'}

        s_cam = cam.data.sl3_cam_settings
        ensure_default_principal_point(s_cam)
        ensure_default_outer_z(s_cam)

        try:
            if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
                self._force_exit_clean(context, cam, s_cam, settings, event_tag="EVENT: Exit Live Solve (Accept)")

                # Freeze solve-PP snapshot on accept for predictable finalize solves
                sl3_snapshot_solve_pp(s_cam)

                _run_solve_pipeline(context, cam, s_cam, settings)

                if _apply_manual_focal_if_needed(context, cam, s_cam, settings):
                    try:
                        sl3_solve.sl3_live_update(context, cam, s_cam, settings)
                    except Exception:
                        pass

                return {'FINISHED'}

            rect = _camera_frame_rect(context, cam)
            if rect is None:
                return {'PASS_THROUGH'}

            frame_min, frame_max = rect
            mouse = Vector((event.mouse_region_x, event.mouse_region_y))

            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                hid = _pick_handle(frame_min, frame_max, mouse, s_cam)
                self._active_handle_raw = hid

                _safe_set_enum(settings, "active_handle", hid, fallback="NONE")

                sl3_report.report_event(context, cam, s_cam, settings, event_tag=f"EVENT: Handle Down ({hid})")
                return {'RUNNING_MODAL'}

            if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                sl3_report.report_event(context, cam, s_cam, settings, event_tag=f"EVENT: Handle Up ({self._active_handle_raw})")

                # SAFE POLICY: After PP drag, freeze the solve PP snapshot on mouse-up.
                # This preserves "PP shifts projection only during drag" parity, while ensuring
                # subsequent handle moves solve consistently with the current PP position.
                if self._active_handle_raw == 'PP':
                    try:
                        if hasattr(s_cam, "pp_solve_lock") and bool(getattr(s_cam, "pp_solve_lock", False)):
                            if hasattr(s_cam, "principal_uv") and hasattr(s_cam, "pp_solve_uv"):
                                s_cam.pp_solve_uv = (float(s_cam.principal_uv[0]), float(s_cam.principal_uv[1]))
                    except Exception:
                        pass

                _try_run_foc_on_mouse_up(context, cam, s_cam, settings)

                self._active_handle_raw = 'NONE'
                _safe_set_enum(settings, "active_handle", "NONE", fallback="NONE")
                context.area.tag_redraw()
                return {'RUNNING_MODAL'}

            if event.type == 'MOUSEMOVE' and self._active_handle_raw != 'NONE':
                if self._active_handle_raw == 'PP':
                    # Perspective Plotter parity:
                    # - PP moves projection (camera shift) only
                    # - PP does NOT trigger a re-solve / re-orient the camera
                    uv = _frame_xy_to_uv_unclamped(frame_min, frame_max, mouse)
                    _set_handle_uv(s_cam, self._active_handle_raw, uv)
                    apply_principal_point_shift(cam, s_cam)
                    context.area.tag_redraw()
                    return {'RUNNING_MODAL'}

                # All other handles: clamp UV and run solve
                uv = _frame_xy_to_uv(frame_min, frame_max, mouse)
                _set_handle_uv(s_cam, self._active_handle_raw, uv)

                # Keep shift in sync (harmless for non-PP handles)
                apply_principal_point_shift(cam, s_cam)

                _run_solve_pipeline(context, cam, s_cam, settings)
                context.area.tag_redraw()
                return {'RUNNING_MODAL'}

            if event.type in {'TIMER', 'MOUSEMOVE'}:
                context.area.tag_redraw()

            return {'PASS_THROUGH'}

        except Exception as ex:
            try:
                self._force_exit_clean(
                    context, cam, s_cam, settings,
                    event_tag=f"EVENT: Exit Live Solve (ERROR: {type(ex).__name__})"
                )
            except Exception:
                pass
            return {'CANCELLED'}


class SL3_OT_rebase_solve_pp(Operator):
    bl_idname = "sl3.rebase_solve_pp"
    bl_label = "Rebase Solve PP"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cam = get_active_camera(context)
        if not cam:
            self.report({'ERROR'}, "No active camera in scene.")
            return {'CANCELLED'}
        s_cam = cam.data.sl3_cam_settings

        if _sl3_block_if_locked(self, context, cam, "Rebase Solve PP"):
            return {'CANCELLED'}
        try:
            s_cam.pp_solve_uv = tuple(s_cam.principal_uv)
        except Exception:
            pass
        context.area.tag_redraw()
        return {'FINISHED'}



class SL3_OT_reset_projection_shift(Operator):
    """Reset camera projection shift (Shift X / Shift Y) to neutral (0, 0).

    Projection-only: does NOT re-run the solver and does NOT touch camera transforms or lens.
    """
    bl_idname = 'sl3.reset_projection_shift'
    bl_label = 'Reset Projection Shift'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cam = get_active_camera(context)
        if not cam or getattr(cam, 'data', None) is None:
            self.report({'ERROR'}, 'No active camera in scene.')
            return {'CANCELLED'}

        if _sl3_block_if_locked(self, context, cam, 'Projection Shift'):
            return {'CANCELLED'}

        try:
            cam.data.shift_x = 0.0
            cam.data.shift_y = 0.0
        except Exception:
            pass

        try:
            if context.area:
                context.area.tag_redraw()
        except Exception:
            pass

        return {'FINISHED'}

class SL3_OT_clear_guides(Operator):
    bl_idname = "sl3.clear_guides"
    bl_label = "Clear TwinRay Guides"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        cam = get_active_camera(context)
        if not cam:
            self.report({'ERROR'}, "No active camera in scene.")
            return {'CANCELLED'}

        if _sl3_block_if_locked(self, context, cam, "Clear TwinRay Guides"):
            return {'CANCELLED'}

        s_cam = cam.data.sl3_cam_settings

        # Canonical reset for ALL guide handle state (including outer Z handles)
        _sl3_reset_guides_to_anchor(s_cam, get_sl3_settings(context), Vector((0.45, 0.13)))

        # Clear Guides means the camera has no active anchor/fans.


        s_cam.has_anchor = False
        s_cam.has_primary_fans = False
        s_cam.has_secondary_fans = False

        s_cam.has_camera_match = False
        # --- Full reset additions ---
        # Reference scale
        if hasattr(s_cam, "anchor_distance"):
            try:
                s_cam.anchor_distance = 5.0
            except Exception:
                pass
        if hasattr(s_cam, "unit_height_zbot_ztop"):
            try:
                s_cam.unit_height_zbot_ztop = 2.0
            except Exception:
                pass

        # Solve lock
        if hasattr(s_cam, "solve_locked"):
            try:
                s_cam.solve_locked = False
            except Exception:
                pass

        # Camera-only refinements / intrinsics
        for nm in ("trim_pitch_deg", "trim_yaw_deg", "trim_roll_deg"):
            if hasattr(s_cam, nm):
                try:
                    setattr(s_cam, nm, 0.0)
                except Exception:
                    pass

        if hasattr(s_cam, "foc_auto"):
            try:
                s_cam.foc_auto = True
            except Exception:
                pass
        if hasattr(s_cam, "foc_manual_mm"):
            try:
                s_cam.foc_manual_mm = 50.0
            except Exception:
                pass

        # Reset camera lens + principal-point shift (projection) to neutral
        try:
            if getattr(cam, "data", None) is not None:
                cam.data.lens = 50.0
                cam.data.shift_x = 0.0
                cam.data.shift_y = 0.0
        except Exception:
            pass

        g = get_sl3_settings(context)
        _safe_set_enum(g, "active_handle", "NONE", fallback="NONE")
        _safe_set_enum(g, "dolly_armed_axis", "NONE", fallback="NONE")
        g.is_live_mode = False

        sl3_report.report_event(context, cam, s_cam, g, event_tag="EVENT: Clear Guides")

        context.area.tag_redraw()
        return {'FINISHED'}
# ------------------------------------------------------------------
# Per-camera: Remove Guides (alias / UX button)
# ------------------------------------------------------------------

class SL3_OT_remove_guides(Operator):
    """Remove TwinRay guides for the active camera (alias of Clear Guides)."""
    bl_idname = "sl3.remove_guides"
    bl_label = "Remove Guides (Reset This Camera)"
    bl_options = {'REGISTER', 'UNDO'}

    def invoke(self, context, event):
        cam = get_active_camera(context)
        if not cam or getattr(cam, 'data', None) is None:
            self.report({'ERROR'}, 'No active camera in scene.')
            return {'CANCELLED'}

        # Confirm only when there is something to destroy.
        try:
            s_cam = cam.data.sl3_cam_settings
            if bool(getattr(s_cam, 'has_anchor', False)) or bool(getattr(s_cam, 'has_camera_match', False)):
                return context.window_manager.invoke_confirm(self, event)
        except Exception:
            pass

        return self.execute(context)

    def execute(self, context):
        # Prefer calling the canonical operator so behavior stays centralized.
        try:
            bpy.ops.sl3.clear_guides()
        except Exception:
            cam = get_active_camera(context)
            if not cam:
                self.report({'ERROR'}, 'No active camera in scene.')
                return {'CANCELLED'}
            s_cam = cam.data.sl3_cam_settings
            try:
                s_cam.z_bottom_uv = (0.45, 0.13)
                s_cam.z_top_uv = (0.45, 0.35)
                s_cam.x_end_uv = (0.75, 0.13)
                s_cam.x2_end_uv = (0.75, 0.35)
                s_cam.y_end_uv = (0.15, 0.13)
                s_cam.y2_end_uv = (0.15, 0.35)
            except Exception:
                pass

        # Also restore the "World VP Targets" toggle to default-on.
        cam = get_active_camera(context)
        if cam and getattr(cam, 'data', None) is not None:
            s_cam = cam.data.sl3_cam_settings
            if hasattr(s_cam, 'show_world_vp_targets'):
                try:
                    s_cam.show_world_vp_targets = True
                except Exception:
                    pass

        if context.area:
            context.area.tag_redraw()
        return {'FINISHED'}
