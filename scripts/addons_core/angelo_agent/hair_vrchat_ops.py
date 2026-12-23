# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operator for exporting a verified VRChat Hair FBX + Companion Manifest + Unity C# Script."""

from pathlib import Path

import bpy

from . import vrchat_companion as vrc
from .ui_text import n_, rpt_

_LAST_RECEIPT = {}


def last_receipt():
    return dict(_LAST_RECEIPT)


class ANGELO_OT_hair_vrchat_export(bpy.types.Operator):
    bl_idname = "angelo.hair_vrchat_export"
    bl_label = "Export VRChat Hair Bundle"
    bl_description = "Export verified VRChat FBX, angelo_hair_manifest.json, colorway PNG packs, and opt-in Unity C# PhysBone/Modular Avatar setup script"
    bl_options = {"REGISTER"}

    directory: bpy.props.StringProperty(name="Export Folder", subtype="DIR_PATH", default="")
    export_colorways: bpy.props.BoolProperty(name="Export Colorway Texture Pack", default=True)
    write_unity_script: bpy.props.BoolProperty(name="Include Unity C# Companion", default=True)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def invoke(self, context, _event):
        if not self.directory:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        hair = context.active_object
        arm = next((o for o in (context.selected_objects or []) if o.type == "ARMATURE"), None)
        out_dir = bpy.path.abspath(self.directory) if self.directory else str(Path(bpy.app.tempdir) / f"{hair.name}_vrchat")
        try:
            receipt = vrc.export_vrchat_hair_bundle(
                context, hair, out_dir, armature_obj=arm,
                export_colorways=self.export_colorways,
                write_unity_script=self.write_unity_script,
            )
        except (ValueError, RuntimeError, OSError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(receipt)
        self.report(
            {"INFO"},
            rpt_("Exported VRChat hair bundle ({chains} chains, {keys} shape keys) to {path}",
                 chains=receipt["chain_count"], keys=receipt["blendshape_count"], path=out_dir),
        )
        return {"FINISHED"}


CLASSES = (ANGELO_OT_hair_vrchat_export,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
