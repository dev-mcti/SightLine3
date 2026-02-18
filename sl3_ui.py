## sl3_ui.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.

from __future__ import annotations

import bpy
from bpy.types import Panel
from math import degrees
import os

from .sl3_state import get_sl3_settings, get_active_camera, sl3_get_lens_preset


def _has_prop(pg, prop_name: str) -> bool:
    """Safe check for PropertyGroup RNA properties (prevents UI draw crashes)."""
    try:
        return (pg is not None) and (hasattr(pg, prop_name))
    except Exception:
        return False


def _op_exists(op_idname: str) -> bool:
    """Best-effort check that an operator is registered."""
    try:
        mod, op = op_idname.split(".", 1)
        mod_obj = getattr(bpy.ops, mod, None)
        if mod_obj is None:
            return False
        return hasattr(mod_obj, op)
    except Exception:
        return False


def _op_has_prop(op_idname: str, prop_name: str) -> bool:
    """Best-effort check for an operator RNA property (prevents UI draw crashes)."""
    try:
        mod, op = op_idname.split(".", 1)
        mod_obj = getattr(bpy.ops, mod, None)
        if mod_obj is None or not hasattr(mod_obj, op):
            return False
        op_callable = getattr(mod_obj, op)
        rna = op_callable.get_rna_type()
        return (prop_name in rna.properties)
    except Exception:
        return False


# ------------------------------------------------------------------
# Per-camera: Remove Guides (reset this camera's solve + tools)
# ------------------------------------------------------------------

class SL3_OT_remove_guides(bpy.types.Operator):
    """Remove TwinRay guides for the active camera and reset per-camera tools to defaults."""
    bl_idname = "sl3.remove_guides"
    bl_label = "Remove Guides"
    bl_options = {'UNDO'}

    def execute(self, context):
        cam = get_active_camera(context)
        if cam is None or getattr(cam, "data", None) is None:
            self.report({'WARNING'}, "No active camera")
            return {'CANCELLED'}

        s_cam = getattr(cam.data, "sl3_cam_settings", None)

        # Block solve-destructive operations while Solve Lock is enabled
        try:
            if bool(getattr(s_cam, "solve_locked", False)):
                self.report({'WARNING'}, "Remove Guides is disabled while Solve Lock is enabled.")
                return {'CANCELLED'}
        except Exception:
            pass

        if s_cam is None:
            self.report({'WARNING'}, "Camera has no SightLine³ settings")
            return {'CANCELLED'}

        # --- core solve state ---
        for prop, val in (
            ("has_anchor", False),
            ("has_camera_match", False),
            ("show_guides", True),
            ("show_world_vp_targets", False),
            ("anchor_distance", 5.0),
            ("unit_height_zbot_ztop", 2.0),
        ):
            if hasattr(s_cam, prop):
                try:
                    setattr(s_cam, prop, val)
                except Exception:
                    pass

        # --- guide UV defaults ---
        uv_defaults = {
            "z_bottom_uv": (0.45, 0.13),
            "z_top_uv": (0.45, 0.35),
            "x_end_uv": (0.75, 0.13),
            "x2_end_uv": (0.75, 0.35),
            "y_end_uv": (0.25, 0.13),
            "y2_end_uv": (0.25, 0.35),
        }
        for prop, val in uv_defaults.items():
            if hasattr(s_cam, prop):
                try:
                    setattr(s_cam, prop, val)
                except Exception:
                    pass

        # --- optional outer-Z assist defaults (safe if not present) ---
        if hasattr(s_cam, "outer_z_enabled"):
            try:
                s_cam.outer_z_enabled = True
            except Exception:
                pass
        for prop, val in (("z2_bottom_uv", (0.25, 0.33)), ("z3_top_uv", (0.75, 0.33))):
            if hasattr(s_cam, prop):
                try:
                    setattr(s_cam, prop, val)
                except Exception:
                    pass

        # --- principal point state ---
        for prop, val in (
            ("principal_uv", (0.45, 0.24)),
            ("pp_solve_uv", (0.45, 0.24)),
            ("principal_initialized", False),
        ):
            if hasattr(s_cam, prop):
                try:
                    setattr(s_cam, prop, val)
                except Exception:
                    pass

        # --- focal ---
        for prop, val in (
            ("foc_auto", True),
            ("foc_manual_mm", 50.0),
        ):
            if hasattr(s_cam, prop):
                try:
                    setattr(s_cam, prop, val)
                except Exception:
                    pass

        # Clear cached measured VPz (stored on the camera object as a custom prop)
        try:
            if "sl3_vpz_measured_uv" in cam.keys():
                del cam["sl3_vpz_measured_uv"]
        except Exception:
            pass

        return {'FINISHED'}


class SL3_PT_panel(Panel):
    bl_label = "SightLine³"
    bl_idname = "SL3_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "SightLine³"

    def _count_cameras(self, scene):
        return sum(1 for obj in scene.objects if obj.type == 'CAMERA')

    def draw(self, context):
        layout = self.layout
        g = get_sl3_settings(context)

        # --- Instructions Manual (always visible at top) ---
        top = layout.row(align=True)
        top.operator("sl3.show_instructions_manual", text="Instructions Manual", icon='HELP')
        top.operator("sl3.open_preferences", text="Preferences", icon='PREFERENCES')
        layout.separator()

        scene = context.scene
        cam = get_active_camera(context)
        s_cam = cam.data.sl3_cam_settings if cam and getattr(cam, "data", None) else None

        # ------------------------------------------------------------------
        # If editing TwinRay (modal), grey out everything to make focus obvious
        # ------------------------------------------------------------------
        if bool(getattr(g, "is_live_mode", False)):
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Editing TwinRay…", icon='VIEW_PAN')
            if cam:
                col.label(text=f"Camera: {cam.name}", icon='CAMERA_DATA')
            col.separator()
            col.label(text="Exit with ESC or Right Mouse to accept.", icon='MOUSE_RMB')

            layout.separator()
            grey = layout.column()
            grey.enabled = False
            layout = grey

        # ------------------------------------------------------------------
        # Camera selection/context
        # ------------------------------------------------------------------
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Camera", icon='CAMERA_DATA')
        col.separator()

        cam_count = self._count_cameras(scene)
        if cam_count == 0:
            col.label(text="No cameras found in the scene.", icon='ERROR')
            return

        if cam_count > 1:
            row = col.row(align=True)
            row.label(text=("Selected:" if scene.camera else "Select:"))
            row.prop(scene, "camera", text="")

        # ------------------------------------------------------------------
        # Image — keep reference image controls close at hand
        # ------------------------------------------------------------------
        layout.separator()
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Image", icon='IMAGE_DATA')
        col.separator()

        slot = None
        cam_data = getattr(cam, "data", None) if cam else None
        bg_list = getattr(cam_data, "background_images", None) if cam_data else None

        if not cam or not s_cam:
            col.label(text="Select a camera to manage its reference image.", icon='INFO')
        else:
            if bg_list and len(bg_list) > 0:
                idx = int(getattr(bg_list, 'active_index', 0)) if hasattr(bg_list, 'active_index') else 0
                if idx < 0 or idx >= len(bg_list):
                    idx = 0
                try:
                    slot = bg_list[idx]
                except Exception:
                    slot = None

            selected_name = "None"
            try:
                if slot is not None and hasattr(slot, "image") and slot.image is not None:
                    img = slot.image
                    fp = getattr(img, "filepath", "") or ""
                    if fp:
                        selected_name = os.path.basename(bpy.path.abspath(fp))
                    else:
                        selected_name = getattr(img, "name", "None") or "None"
            except Exception:
                selected_name = "None"

            row = col.row(align=True)
            row.label(text=f"Selected: {selected_name}")

            col.separator()

            row = col.row(align=True)
            row.operator("sl3.pick_bg_image", text="Choose Image...", icon='FILE_FOLDER')

            col.separator()

            if slot is not None:
                sub = col.column(align=True)
                if hasattr(slot, "alpha"):
                    sub.prop(slot, "alpha", text="Opacity", slider=True)
                if hasattr(slot, "display_depth"):
                    sub.prop(slot, "display_depth", text="Depth")
                if hasattr(slot, "frame_method"):
                    sub.prop(slot, "frame_method", text="Fit")

                row = col.row(align=True)
                if _op_exists("camera.background_image_remove"):
                    row.operator("camera.background_image_remove", text="Remove Image", icon='REMOVE')
                else:
                    row.enabled = False
                    row.label(text="Remove Image unavailable", icon='DOT')

        # ------------------------------------------------------------------
        # Visibility
        # ------------------------------------------------------------------
        layout.separator()
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Visibility", icon='HIDE_OFF')
        col.separator()

        if not cam:
            col.label(text="Select a camera to access visibility options.", icon='INFO')
        else:
            if cam_data is not None and hasattr(cam_data, "show_name"):
                col.prop(cam_data, "show_name", text="Show Camera Name")
            elif hasattr(cam, "show_name"):
                col.prop(cam, "show_name", text="Show Camera Name")

            if cam_data is not None and hasattr(cam_data, "show_background_images"):
                col.prop(cam_data, "show_background_images", text="Show Image")

            if s_cam and _has_prop(s_cam, "show_guides"):
                col.prop(s_cam, "show_guides", text="Show TwinRay Guides")

        # ------------------------------------------------------------------
        # Target
        # ------------------------------------------------------------------
        layout.separator()
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Target", icon='EMPTY_AXIS')
        col.separator()

        if not s_cam:
            col.label(text="Select a camera to set its target.", icon='INFO')
        else:
            _tgt = getattr(s_cam, "anchor_target_obj", None)

            row = col.row(align=True)
            split = row.split(factor=0.5, align=True)
            split.label(text=("World Origin" if _tgt is None else "Target"))
            split.prop(s_cam, "anchor_target_obj", text="")

        # ------------------------------------------------------------------
        # Setup Phase
        # ------------------------------------------------------------------
        layout.separator()
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Setup Phase (Geometry & Scale)", icon='PIVOT_CURSOR')
        col.separator()

        if s_cam:
            assist_col = col.column(align=True)
            locked = bool(getattr(s_cam, 'solve_locked', False)) if _has_prop(s_cam, 'solve_locked') else False
            assist_col.enabled = not locked

            if _has_prop(s_cam, "outer_z_enabled"):
                assist_col.prop(s_cam, "outer_z_enabled", text="Vertical Assist Guides")

            if _has_prop(s_cam, "show_world_vp_targets"):
                assist_col.prop(s_cam, "show_world_vp_targets", text="World VP Targets")

            col.separator()

        col.operator(
            "sl3.set_anchor",
            text="Set TwinRay Anchor",
            icon='ANCHOR_CENTER',
        )

        if s_cam:
            anchor_set = bool(getattr(s_cam, "has_anchor", False))

            ref_box = col.box()
            ref_col = ref_box.column(align=True)
            ref_col.separator()

            ref_col.label(text="Choose Scene Type", icon='INFO')
            ref_col.separator()

            # --- Scene Type (Guidance Assist; optional) ---
            row = ref_col.row(align=True)
            row.enabled = (not bool(getattr(s_cam, 'solve_locked', False)))
            row.prop(s_cam, "lens_preset_mapping", text="")
            ref_col.separator()

            # --- Principal Point (pre-solve decision) ---
            ref_col.label(text="Principal Point", icon='PIVOT_MEDIAN')
            pp_row = ref_col.row(align=True)
            pp_row.enabled = (not bool(getattr(s_cam, 'solve_locked', False)))
            if hasattr(s_cam, "pp_mode"):
                pp_row.prop(s_cam, "pp_mode", text="User", expand=True)
            elif hasattr(s_cam, "pp_solve_lock"):
                pp_row.prop(s_cam, "pp_solve_lock", text="Fixed", toggle=True)
            ref_col.separator()

            # --------------------------------------------------------------
            # Lens preset outlier (clean split + proper Blender alert styling)
            # --------------------------------------------------------------
            if bool(getattr(s_cam, "lens_preset_outlier", False)):
                msg = str(
                    getattr(s_cam, "lens_preset_outlier_message", "") or
                    "Solved focal length fell outside the preset soft range (6–24mm)."
                ).strip()

                # Line 1: alert/diagnostic (red)
                alert_row = ref_col.row(align=True)
                alert_row.alert = True
                alert_row.label(text=f"⚠ {msg}", icon='ERROR')

                # Line 2: suggestion (neutral)
                ref_col.label(
                    text="Suggested action: Check constraints or switch to Default (Auto).",
                    icon='INFO'
                )

            ref_col.separator()

            row = ref_col.row(align=True)
            row.enabled = anchor_set and (not bool(getattr(s_cam, 'solve_locked', False)))
            row.prop(s_cam, "anchor_distance", text="≈ Camera Distance")

            ref_col.separator()

            row = ref_col.row(align=True)
            row.enabled = anchor_set and (not bool(getattr(s_cam, 'solve_locked', False)))
            row.prop(s_cam, "unit_height_zbot_ztop", text="≈ Reference Height")

        # ------------------------------------------------------------------
        # Solve Phase
        # ------------------------------------------------------------------
        layout.separator()
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Solve Phase (Image → Camera)", icon='GREASEPENCIL')
        col.separator()

        if not s_cam:
            col.label(text="Select a camera to work with TwinRay guides.", icon='INFO')
        else:
            col.label(text="TwinRay", icon='MOD_PARTICLES')
            col.separator()

            locked = bool(getattr(s_cam, 'solve_locked', False)) if _has_prop(s_cam, 'solve_locked') else False
            editing = bool(getattr(g, "is_live_mode", False))

            action_col = col.column(align=True)

            r = action_col.row(align=True)
            r.enabled = True
            r.operator(
                "sl3.live_solve_mode",
                text=("Editing Guides" if editing else "Edit Guides"),
                icon=('CHECKMARK' if editing else 'HANDLE_FREE'),
            )

            action_col.separator()

        # ------------------------------------------------------------------
        # Post-Solve Refinement
        # ------------------------------------------------------------------
        layout.separator()
        box = layout.box()
        col = box.column(align=True)
        col.label(text="Post-Solve Refinement", icon='MODIFIER')
        col.separator()

        if not s_cam:
            col.label(text="Select a camera to use camera dollies.", icon='INFO')
        else:
            col.label(text="Camera Dollies", icon='CON_TRANSLIKE')
            col.separator()

            armed = str(getattr(g, "dolly_armed_axis", "NONE")) if g is not None else "NONE"
            enabled_dollies = (not bool(getattr(s_cam, 'solve_locked', False)))

            if _op_exists("sl3.camera_dolly") and _op_has_prop("sl3.camera_dolly", "axis"):
                stack = col.column(align=False)
                stack.enabled = enabled_dollies

                def _dolly_btn(text: str, axis: str, is_armed: bool):
                    rr = stack.row(align=True)
                    rr.scale_y = 1.15
                    op = rr.operator("sl3.camera_dolly", text=text, depress=is_armed)
                    op.axis = axis

                _dolly_btn("Dolly X", 'X', (armed == 'X'))
                stack.separator(factor=0.9)

                _dolly_btn("Dolly Y", 'Y', (armed == 'Y'))
                stack.separator(factor=0.9)

                _dolly_btn("Dolly Z", 'Z', (armed == 'Z'))
                stack.separator(factor=0.9)
                _dolly_btn("Zoom", 'VIEW', (armed == 'VIEW'))

            else:
                row = col.row(align=True)
                row.label(text="(Camera dolly operator not ready)", icon='ERROR')

            col.separator(factor=0.9)

            if _has_prop(g, "dolly_m_per_px"):
                col.prop(g, "dolly_m_per_px", text="Dolly Sensitivity")
            else:
                col.label(text="(Dolly sensitivity not wired yet)", icon='DOT')

            # ------------------------------------------------------
            # Lens Micro Adjust (Auto-safe)
            # ------------------------------------------------------
            col.separator(factor=0.9)
            micro_box = col.box()
            micro_col = micro_box.column(align=True)
            micro_col.label(text="Lens Micro Adjust", icon='CAMERA_DATA')

            try:
                cur_lens = float(getattr(cam.data, 'lens', 0.0))
            except Exception:
                cur_lens = 0.0
            is_auto = bool(getattr(s_cam, 'foc_auto', True)) if _has_prop(s_cam, 'foc_auto') else True
            if is_auto and _has_prop(s_cam, 'foc_trim_mm'):
                micro_col.label(text=f"Current: {cur_lens:.2f} mm   (Trim: {float(getattr(s_cam,'foc_trim_mm',0.0)):+.2f} mm)")
            else:
                micro_col.label(text=f"Current: {cur_lens:.2f} mm")

            micro_col.separator(factor=0.8)

            if _has_prop(g, 'foc_micro_step_mm'):
                step_row = micro_col.row(align=True)
                step_row.prop(g, 'foc_micro_step_mm', expand=True)
            else:
                micro_col.label(text='(Micro step missing — update sl3_state.py)', icon='ERROR')

            micro_col.separator(factor=0.9)

            if _op_exists('sl3.foc_nudge') and _op_has_prop('sl3.foc_nudge', 'direction'):
                rr = micro_col.row(align=True)
                rr.scale_y = 1.20
                op = rr.operator('sl3.foc_nudge', text='+')
                op.direction = 'PLUS'

                micro_col.separator(factor=0.8)

                rr = micro_col.row(align=True)
                rr.scale_y = 1.20
                op = rr.operator('sl3.foc_nudge', text='−')
                op.direction = 'MINUS'
            else:
                micro_col.label(text='(Lens micro operator missing — update sl3_ops.py)', icon='ERROR')

            if is_auto and _has_prop(s_cam, 'foc_trim_mm') and _op_exists('sl3.foc_trim_reset'):
                micro_col.separator(factor=0.8)
                rr = micro_col.row(align=True)
                rr.operator('sl3.foc_trim_reset', text='Reset Trim', icon='LOOP_BACK')

            col.label(
                text="Tip: click an axis to arm it (button stays lit). Then LMB drag in the viewport. "
                     "RMB/ESC (or another axis) exits. SHIFT = fine.",
                icon='INFO'
            )

            col.separator(factor=1.2)

            # Post-solve Roll Adjust (refinement) — does not affect guides
            if _has_prop(s_cam, 'trim_roll_deg'):
                roll_row = col.row(align=True)
                roll_row.enabled = (not bool(getattr(s_cam, 'solve_locked', False))) and bool(getattr(s_cam, 'has_camera_match', False))
                roll_row.prop(s_cam, 'trim_roll_deg', text='Roll Adjust (deg)')

            # --------------------------------------------------------------
            # Solve Lock
            # --------------------------------------------------------------
            layout.separator()

            lock_box = layout.box()
            lock_col = lock_box.column(align=True)

            lock_col.separator()

            lock_row = lock_col.row(align=True)
            lock_row.scale_y = 1.15

            if s_cam and _has_prop(s_cam, 'solve_locked'):
                _locked = bool(getattr(s_cam, 'solve_locked', False))
                lock_row.prop(
                    s_cam,
                    'solve_locked',
                    text=('Unlock Solve' if _locked else 'Lock Solve'),
                    toggle=True,
                    icon=('LOCKED' if _locked else 'UNLOCKED'),
                )
            else:
                lock_row.enabled = False
                lock_row.label(text='Lock Solve unavailable', icon='DOT')

            # --------------------------------------------------------------
            # TwinRay Guide Removal
            # --------------------------------------------------------------
            layout.separator()

            box = layout.box()
            col = box.column(align=True)

            col.separator()

            _locked = bool(getattr(s_cam, 'solve_locked', False)) if (s_cam and _has_prop(s_cam, 'solve_locked')) else False

            r = col.row(align=True)
            r.enabled = bool(s_cam) and (not _locked)
            r.operator("sl3.remove_guides", text="Remove TwinRay Guides", icon='TRASH')

        # ------------------------------------------------------------------
        # Diagnostics / Reporting (advanced)
        # ------------------------------------------------------------------
        layout.separator()

        box = layout.box()
        col = box.column(align=True)
        col.label(text="Developer Controls", icon='PREFERENCES')
        col.separator()

        col.prop(g, "diagnostics_enabled", text="Enable Developer Diagnostics")

        if not getattr(g, "diagnostics_enabled", False):
            return

        col.separator()
        col.prop(g, "live_xy_smoothing", text="XY Smoothing", slider=True)

        box = layout.box()
        col = box.column(align=True)
        col.label(text="Reporting", icon='TEXT')
        col.separator()

        col.prop(g, "debug_hud_enabled", text="HUD Report")
        if bool(getattr(g, "debug_hud_enabled", False)):
            col.prop(g, "debug_hud_show_uv", text="HUD: Show UV")

        col.separator()
        col.prop(g, "debug_console_enabled", text="Console Log")
        if bool(getattr(g, "debug_console_enabled", False)):
            col.prop(g, "debug_console_interval_s", text="Console Interval (s)")

        col.separator()
        col.prop(g, "debug_file_enabled", text="File Log")
        if bool(getattr(g, "debug_file_enabled", False)):
            col.prop(g, "debug_file_interval_s", text="File Interval (s)")
            col.prop(g, "debug_file_path", text="Log File")

        if cam and cam.type == 'CAMERA':
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Active Camera", icon='CAMERA_DATA')
            col.label(text=f"Camera: {cam.name}")

            cam_data = cam.data
            if hasattr(cam_data, "lens"):
                col.label(text=f"Lens: {cam_data.lens:.2f} mm")
            if hasattr(cam_data, "angle"):
                col.label(text=f"FOV: {degrees(cam_data.angle):.2f}°")
        else:
            layout.label(text="Camera data unavailable.", icon='INFO')


_CLASSES = (
    SL3_OT_remove_guides,
    SL3_PT_panel,
)


def register():
    for c in _CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(_CLASSES):
        bpy.utils.unregister_class(c)
