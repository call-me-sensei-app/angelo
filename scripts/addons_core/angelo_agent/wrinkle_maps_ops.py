# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Undoable Blender operators for Dynamic Wrinkle & Tension Maps (baking, live GeoNodes, and pack export)."""

import bpy

from . import card_scene
from .cloth_refit_ops import check_writable_targets
from .ui_text import rpt_, n_
from .display_text import Text, error_message
from .wrinkle_map_baker import export_wrinkle_pack_files, run_wrinkle_pipeline
from .wrinkle_maps_spec import WRINKLE_MAP_OPERATIONS, WRINKLE_TARGET_MODES

_LAST_WRINKLE_RECEIPT = {}


def last_wrinkle_receipt():
    """Return a copy of the most recent Dynamic Wrinkle Maps operator receipt."""
    return dict(_LAST_WRINKLE_RECEIPT)


def _resolve_wrinkle_target(context, target_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(target_name) if target_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a garment or character mesh first")))
    scope.take([obj])
    return scope, scene, layer, obj


class ANGELO_OT_wrinkle_tension_maps(bpy.types.Operator):
    bl_idname = "angelo.wrinkle_tension_maps"
    bl_label = "Build Dynamic Wrinkle & Tension Maps"
    bl_description = "Install live zero-Python edge-strain tension modifier, bake physics/shape-key wrinkle normal maps, and wire live shader blending"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    operation: bpy.props.StringProperty(name="Operation", default="FULL_PIPELINE")
    target_mode: bpy.props.StringProperty(name="Target Mode", default="CLOTHING")
    resolution: bpy.props.IntProperty(name="Map Resolution", default=512, min=128, max=2048)
    tension_sensitivity: bpy.props.FloatProperty(name="Tension Sensitivity", default=3.0, min=0.25, max=10.0)
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="COTTON_POPLIN")
    sim_steps: bpy.props.IntProperty(name="Physics Steps", default=14, min=0, max=40)
    use_anim_frames: bpy.props.BoolProperty(name="Bake From Animation Frames", default=False)
    compress_frame: bpy.props.IntProperty(name="Compress Frame", default=10, min=-10000, max=100000)
    stretch_frame: bpy.props.IntProperty(name="Stretch Frame", default=20, min=-10000, max=100000)

    def execute(self, context):
        try:
            _scope, scene, layer, obj = _resolve_wrinkle_target(context, self.target_name)
            check_writable_targets([obj])
            op_u = self.operation.strip().upper() or "FULL_PIPELINE"
            if op_u not in WRINKLE_MAP_OPERATIONS:
                raise ValueError("Unsupported operation %r" % op_u)
            mode_u = self.target_mode.strip().upper() or "CLOTHING"
            if mode_u not in WRINKLE_TARGET_MODES:
                raise ValueError("Unsupported target_mode %r" % mode_u)
            rec = run_wrinkle_pipeline(
                obj,
                operation=op_u,
                target_mode=mode_u,
                resolution=self.resolution,
                tension_sensitivity=self.tension_sensitivity,
                fabric_preset=self.fabric_preset.strip().upper() or "COTTON_POPLIN",
                sim_steps=self.sim_steps,
                compress_frame=self.compress_frame if self.use_anim_frames else None,
                stretch_frame=self.stretch_frame if self.use_anim_frames else None,
                pack_images=True,
                scene=scene,
                view_layer=layer,
            )
            if layer is not None:
                layer.update()
        except (ValueError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_WRINKLE_RECEIPT.clear()
        _LAST_WRINKLE_RECEIPT.update(rec)
        self.report(
            {"INFO"},
            rpt_(
                "Dynamic wrinkles ready on '{name}': {imgs} maps ({res}px), live tension active",
                name=obj.name, imgs=rec["images_baked"], res=rec["resolution"],
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_wrinkle_export_pack(bpy.types.Operator):
    bl_idname = "angelo.wrinkle_export_pack"
    bl_label = "Export Dynamic Wrinkle Texture Pack"
    bl_description = "Save baked Normal_Rest, Normal_Compress, Normal_Stretch, Wrinkle_AO, RGBA region mask PNGs, and engine JSON manifest"
    bl_options = {"REGISTER"}

    directory: bpy.props.StringProperty(subtype="DIR_PATH")
    target_name: bpy.props.StringProperty(name="Target Mesh", default="")

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.directory:
            self.report({"ERROR"}, rpt_("Choose an export folder for the wrinkle texture pack"))
            return {"CANCELLED"}
        try:
            from . import owned_paths

            _scope, _scene, _layer, obj = _resolve_wrinkle_target(context, self.target_name)
            out_dir = bpy.path.abspath(self.directory)
            with owned_paths.vouched_during([out_dir], folder=True):
                res = export_wrinkle_pack_files(obj, out_dir)
        except (OSError, ValueError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_WRINKLE_RECEIPT.clear()
        _LAST_WRINKLE_RECEIPT.update(res)
        self.report(
            {"INFO"},
            rpt_("Exported {count} wrinkle pack files to {folder}", count=len(res["files"]), folder=res["directory"]),
        )
        return {"FINISHED"}


CLASSES = (ANGELO_OT_wrinkle_tension_maps, ANGELO_OT_wrinkle_export_pack)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
