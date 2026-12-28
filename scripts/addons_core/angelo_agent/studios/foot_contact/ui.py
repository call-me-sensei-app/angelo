# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender F3 / menu operators for Angelo v4.0.0 Dynamic Ground-Contact Foot Deformation."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty

from ... import card_scene, v260_card_ctx
from ...cloth_refit_weights import find_body_armature
from ...ui_text import n_, rpt_
from .ops import apply_char_foot_contact, is_plausible_floor_mesh

_MSG_NO_MESH = n_("Select a local editable foot or character mesh first")
_MSG_NO_FOLDER = n_("Choose an export folder first")
_MSG_FLOOR_NOT_FOUND = n_("Floor object '{name}' not found in scene")
_MSG_FLOOR_IGNORED = n_("Ignored selected non-floor mesh '{name}'")
_MSG_SETUP_FAIL = n_("Foot contact setup failed")
_MSG_BAKE_FAIL = n_("Foot contact bake failed")
_MSG_EXPORT_FAIL = n_("Foot contact export failed")
_MSG_SETUP_OK = n_("Foot contact set up on {name} ({keys} shape keys, {drv} live drivers)")
_MSG_BAKE_OK = n_("Baked {frames} foot contact frames into {act}")
_MSG_EXPORT_OK = n_("Exported {count} foot contact runtime files to {folder}")


def _selected_mesh_and_floor(context, *, explicit_floor_name=""):
    layer = card_scene.launch_layer(context)
    if layer is None:
        return None, None, None, None, None
    act = getattr(layer.objects, "active", None)
    meshes = [o for o in layer.objects if o.type == "MESH" and o.select_get(view_layer=layer)]
    obj = act if (act is not None and act.type == "MESH") else (meshes[0] if meshes else None)
    arm = find_body_armature(obj) if obj is not None else None
    fname = explicit_floor_name.strip()
    ignored_name = None
    if fname:
        floor = context.scene.objects.get(fname)
        if floor is None:
            return obj, None, arm, rpt_(_MSG_FLOOR_NOT_FOUND, name=fname), None
    elif obj is not None:
        other_meshes = [o for o in meshes if o != obj]
        floor = next((o for o in other_meshes if is_plausible_floor_mesh(obj, o, arm_obj=arm)), None)
        if floor is None and other_meshes:
            ignored_name = other_meshes[0].name
    else:
        floor = None
    return obj, floor, arm, None, ignored_name


class ANGELO_OT_char_foot_contact_setup(bpy.types.Operator):
    bl_idname = "angelo.char_foot_contact_setup"
    bl_label = "Character: Setup Live Foot Ground Contact"
    bl_description = "Create heel/ball squash, arch flatten & toe splay Shape Keys with live floor-contact drivers"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Mode",
        items=(
            ("SPLIT_4", "Split 4 Zones (Heel/Ball/Arch/Toes)", "Four orthogonal BlendShapes per foot"),
            ("COMBINED", "Combined (Single Key/Foot)", "Single unified contact BlendShape per foot"),
        ),
        default="SPLIT_4",
    )
    side: EnumProperty(
        name="Side",
        items=(
            ("BOTH", "Both / Auto", "Auto-detect standalone foot side or process both humanoid feet"),
            ("LEFT", "Left Foot", "Process left foot only"),
            ("RIGHT", "Right Foot", "Process right foot only"),
        ),
        default="BOTH",
    )
    floor_object: StringProperty(name="Floor Object", description="Optional explicit floor plane/empty name", default="")
    plantar_load: FloatProperty(name="Plantar Load", default=1.0, min=0.0, max=1.5)
    arch_flatten: FloatProperty(name="Arch Flatten", default=0.75, min=0.0, max=1.5)
    toe_splay: FloatProperty(name="Toe Splay", default=0.85, min=0.0, max=1.5)
    install_drivers: BoolProperty(name="Install Live Floor Drivers", default=True)

    def execute(self, context):
        obj, floor, arm, ferr, ignored = _selected_mesh_and_floor(context, explicit_floor_name=self.floor_object)
        if ferr:
            self.report({"ERROR"}, ferr)
            return {"CANCELLED"}
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        if ignored:
            self.report({"WARNING"}, rpt_(_MSG_FLOOR_IGNORED, name=ignored))
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_char_foot_contact(live_ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "SETUP_SHAPES",
                "target_object": obj.name,
                "armature": arm.name if arm is not None else None,
                "floor_object": floor.name if floor is not None else None,
                "mode": self.mode,
                "side": self.side,
                "plantar_load": float(self.plantar_load),
                "arch_flatten": float(self.arch_flatten),
                "toe_splay": float(self.toe_splay),
                "install_drivers": bool(self.install_drivers),
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or rpt_(_MSG_SETUP_FAIL)))
            return {"CANCELLED"}
        det = rec.get("details") or {}
        self.report({"INFO"}, rpt_(
            _MSG_SETUP_OK, name=obj.name,
            keys=len(det.get("shape_keys") or ()),
            drv=int((det.get("drivers") or {}).get("installed", 0)),
        ))
        return {"FINISHED"}


class ANGELO_OT_char_foot_contact_bake(bpy.types.Operator):
    bl_idname = "angelo.char_foot_contact_bake"
    bl_label = "Character: Bake Foot Ground-Contact Animation"
    bl_description = "Bake per-frame weight-transferred foot ground-contact curves for FBX/GLB export"
    bl_options = {"REGISTER", "UNDO"}

    floor_object: StringProperty(name="Floor Object", description="Optional explicit floor mesh/empty name", default="")
    velocity_gating: BoolProperty(name="Velocity Gating", default=True)
    mute_drivers_on_bake: BoolProperty(name="Mute Live Drivers After Bake", default=True)

    def execute(self, context):
        obj, floor, arm, ferr, ignored = _selected_mesh_and_floor(context, explicit_floor_name=self.floor_object)
        if ferr:
            self.report({"ERROR"}, ferr)
            return {"CANCELLED"}
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        if ignored:
            self.report({"WARNING"}, rpt_(_MSG_FLOOR_IGNORED, name=ignored))
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_char_foot_contact(live_ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "BAKE_ANIMATION",
                "target_object": obj.name,
                "armature": arm.name if arm is not None else None,
                "floor_object": floor.name if floor is not None else None,
                "velocity_gating": bool(self.velocity_gating),
                "mute_drivers_on_bake": bool(self.mute_drivers_on_bake),
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or rpt_(_MSG_BAKE_FAIL)))
            return {"CANCELLED"}
        det = rec.get("details") or {}
        self.report({"INFO"}, rpt_(_MSG_BAKE_OK, frames=det.get("frames_baked", 0), act=det.get("action", "")))
        return {"FINISHED"}


class ANGELO_OT_char_foot_contact_export(bpy.types.Operator):
    bl_idname = "angelo.char_foot_contact_export"
    bl_label = "Character: Export Foot Contact Engine Runtime"
    bl_description = "Export MIT Unity, Godot, Unreal & Three.js runtime foot-contact BlendShape scripts"
    bl_options = {"REGISTER"}

    directory: StringProperty(name="Export Folder", subtype="DIR_PATH", default="", options={"SKIP_SAVE"})
    engine: EnumProperty(
        name="Engine",
        items=(
            ("ALL", "All Engines (Unity, Godot, Unreal, Three.js)", "Export manifest and all runtime scripts"),
            ("UNITY", "Unity (C#)", "Export manifest and AngeloFootContactDeformer.cs"),
            ("GODOT", "Godot 4 (GDScript)", "Export manifest and angelo_foot_contact_deformer.gd"),
            ("UNREAL", "Unreal Engine 5 (C++)", "Export manifest and UAngeloFootContactDeformer"),
            ("THREEJS", "Three.js / WebGPU (JS)", "Export manifest and angelo_foot_contact_threejs.js"),
        ),
        default="ALL",
    )

    def invoke(self, context, _event):
        if not self.directory.strip():
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        out_dir = self.directory.strip()
        if not out_dir:
            self.report({"ERROR"}, rpt_(_MSG_NO_FOLDER))
            return {"CANCELLED"}
        obj, _floor, _arm, _ferr, _ignored = _selected_mesh_and_floor(context)
        if obj is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_char_foot_contact(live_ctx, {
            "kind": "char_foot_contact", "target": None,
            "parameters": {
                "operation": "EXPORT_ENGINE_RUNTIME",
                "target_object": obj.name,
                "engine": self.engine,
                "output_dir": out_dir,
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or rpt_(_MSG_EXPORT_FAIL)))
            return {"CANCELLED"}
        det = rec.get("details") or {}
        self.report({"INFO"}, rpt_(_MSG_EXPORT_OK, count=det.get("count", 0), folder=det.get("output_dir", out_dir)))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_char_foot_contact_setup,
    ANGELO_OT_char_foot_contact_bake,
    ANGELO_OT_char_foot_contact_export,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
