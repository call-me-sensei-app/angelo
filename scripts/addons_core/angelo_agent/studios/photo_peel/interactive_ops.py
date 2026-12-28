# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Photo Peel Studio interactive operators: Quad Picker, 3D Surface Painter & AI Providers opener."""

import bpy

from ...ui_text import iface_, n_
from .interactive_paint import ANGELO_OT_image_to_pbr_paint_surface
from .interactive_quad import ANGELO_OT_image_to_pbr_pick_quad


class ANGELO_OT_image_to_pbr_open_ai_providers(bpy.types.Operator):
    """Open Angelo AI Providers so the user can connect/enable an image-generation provider for optional AI Clean."""

    bl_idname = "angelo.image_to_pbr_open_ai_providers"
    bl_label = "Open AI Providers (Enable Image Generation)"
    bl_options = {"REGISTER"}

    def execute(self, context):
        # Never rely on hasattr(bpy.ops.angelo, name) (Blender's BPyOpsSubModProxy returns True for every name!).
        try:
            from ... import providers_sheet
            if hasattr(providers_sheet, "open_over_chat") and providers_sheet.open_over_chat(context):
                return {"FINISHED"}
        except Exception:  # noqa: BLE001
            pass
        try:
            bpy.ops.angelo.settings("INVOKE_DEFAULT")
            return {"FINISHED"}
        except (AttributeError, RuntimeError):
            pass
        try:
            bpy.ops.preferences.addon_show(module="bl_ext.system.angelo_agent")
            return {"FINISHED"}
        except (AttributeError, RuntimeError):
            pass
        self.report({"INFO"}, iface_(n_("Open Angelo Settings -> AI Providers to connect an image generation provider.")))
        return {"FINISHED"}


INTERACTIVE_CLASSES = (
    ANGELO_OT_image_to_pbr_pick_quad,
    ANGELO_OT_image_to_pbr_paint_surface,
    ANGELO_OT_image_to_pbr_open_ai_providers,
)
