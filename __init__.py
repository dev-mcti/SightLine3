## __init__.py
#
# SPDX-License-Identifier: GPL-3.0-or-later
# (c) Momentum Creative Technology Inc. <dev@momentumcreativetech.ca>
#
# This file is part of SightLine³, a Blender add-on licensed under the
# GNU General Public License v3.0 or later (GPL-3.0-or-later).
# See the LICENSE file or https://momentumcreativetech.ca/licenses-legal for details.

bl_info = {
    "name": "SightLine³ – TwinRay Camera Solver",
    "author": "Momentum Creative Technology Inc.",
    "version": (1, 0, 0),  # SightLine³ 1.0 Release
    "blender": (4, 4, 0),  # Official support: Blender 4.4+ (tested through Blender 5)
    "location": "View3D > Sidebar > SightLine³",
    "description": "Visual TwinRay™ camera solving from a single image with scale support.",
    "category": "3D View",
}

import bpy

from . import sl3_instructions

from .sl3_state import (
    SL3_Settings,
    SL3_CameraSettings,
    sl3_solve_lock_handlers_register,
    sl3_solve_lock_handlers_unregister,
)
from .sl3_ui import SL3_PT_panel
from .sl3_ops import (
    SL3_OT_show_instructions_manual,
    SL3_OT_set_anchor,
    SL3_OT_live_solve_mode,
    SL3_OT_pick_bg_image,
    SL3_OT_clear_guides,
    SL3_OT_remove_guides,
    SL3_OT_reset_projection_shift,
    SL3_OT_foc_snap_to_auto,
    SL3_OT_foc_nudge,
    SL3_OT_foc_trim_reset,
    SL3_OT_rebase_solve_pp,
    SL3_OT_camera_dolly,
)
from .sl3_draw import (
    sl3_draw_handler_add,
    sl3_draw_handler_remove,
)

# ------------------------------------------------------------------
# Add-on Preferences (Preferences → Add-ons → SightLine³)
# ------------------------------------------------------------------

class SL3_AddonPreferences(bpy.types.AddonPreferences):
    # IMPORTANT: use the add-on package name so Blender displays prefs correctly
    bl_idname = __name__

    def draw(self, context):
        layout = self.layout

        # Website (primary)
        layout.label(text="Website", icon='URL')
        row = layout.row(align=True)
        op = row.operator("wm.url_open", text="momentumcreativetech.ca", icon='URL')
        op.url = "https://momentumcreativetech.ca/"

        layout.separator(factor=1.0)

        # Resources (minimal, no dropdown)
        layout.label(text="Resources", icon='BOOKMARKS')

        row = layout.row(align=True)
        op = row.operator("wm.url_open", text="Product Page", icon='URL')
        op.url = "https://momentumcreativetech.ca/products/sightline3/"

        row = layout.row(align=True)
        op = row.operator("wm.url_open", text="Find us on YouTube", icon='PLAY')
        op.url = "https://www.youtube.com/channel/UCtw20I8BjTwMjGBoOOLLP_A"

class SL3_OT_open_preferences(bpy.types.Operator):
    """Open Blender Preferences (Add-ons tab)."""
    bl_idname = "sl3.open_preferences"
    bl_label = "Open Preferences"

    def execute(self, context):
        # Open Preferences window
        try:
            bpy.ops.screen.userpref_show('INVOKE_DEFAULT')
        except Exception:
            # Fallback (older/newer operator variants)
            try:
                bpy.ops.wm.window_new()
                bpy.ops.screen.userpref_show('INVOKE_DEFAULT')
            except Exception:
                pass

        # Best-effort: jump to this add-on entry
        try:
            bpy.ops.preferences.addon_show(module=__name__)
        except Exception:
            pass

        return {'FINISHED'}


_classes = (
    # Property groups first (so pointers can bind safely)
    SL3_Settings,
    SL3_CameraSettings,

    # Add-on Preferences
        # Add-on Preferences
    SL3_AddonPreferences,
    SL3_OT_open_preferences,


    # Operators
    SL3_OT_show_instructions_manual,
    SL3_OT_set_anchor,
    SL3_OT_live_solve_mode,
    SL3_OT_pick_bg_image,
    SL3_OT_clear_guides,
    SL3_OT_remove_guides,
    SL3_OT_reset_projection_shift,
    SL3_OT_foc_snap_to_auto,
    SL3_OT_foc_nudge,
    SL3_OT_foc_trim_reset,
    SL3_OT_rebase_solve_pp,
    SL3_OT_camera_dolly,

    # UI last
    SL3_PT_panel,
)

_draw_handle = None


def register():
    global _draw_handle

    registered = []
    try:
        for c in _classes:
            bpy.utils.register_class(c)
            registered.append(c)

        # Scene-level settings (global)
        if not hasattr(bpy.types.Scene, "sl3_settings"):
            bpy.types.Scene.sl3_settings = bpy.props.PointerProperty(type=SL3_Settings)

        # Camera-level settings (per camera DATA)
        # Accessed via cam_obj.data.sl3_cam_settings
        if not hasattr(bpy.types.Camera, "sl3_cam_settings"):
            bpy.types.Camera.sl3_cam_settings = bpy.props.PointerProperty(type=SL3_CameraSettings)

        # Always-on overlay (early iteration)
        if _draw_handle is None:
            _draw_handle = sl3_draw_handler_add()

        # Hard-lock enforcement (solve-locked cameras)
        sl3_solve_lock_handlers_register()

    except Exception:
        # If something fails mid-register, unwind cleanly
        try:
            if _draw_handle is not None:
                sl3_draw_handler_remove(_draw_handle)
                _draw_handle = None
        except Exception:
            pass

        try:
            if hasattr(bpy.types.Scene, "sl3_settings"):
                del bpy.types.Scene.sl3_settings
        except Exception:
            pass

        try:
            if hasattr(bpy.types.Camera, "sl3_cam_settings"):
                del bpy.types.Camera.sl3_cam_settings
        except Exception:
            pass

        for c in reversed(registered):
            try:
                bpy.utils.unregister_class(c)
            except Exception:
                pass

        raise


def unregister():
    global _draw_handle

    # Remove hard-lock enforcement
    sl3_solve_lock_handlers_unregister()

    if _draw_handle is not None:
        sl3_draw_handler_remove(_draw_handle)
        _draw_handle = None

    if hasattr(bpy.types.Scene, "sl3_settings"):
        del bpy.types.Scene.sl3_settings

    if hasattr(bpy.types.Camera, "sl3_cam_settings"):
        del bpy.types.Camera.sl3_cam_settings

    for c in reversed(_classes):
        try:
            bpy.utils.unregister_class(c)
        except Exception:
            pass
