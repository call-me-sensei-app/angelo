# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender F3 / menu operators for Angelo v4.0.0 Strand Hair Dynamics & Collision."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ... import card_scene, v260_card_ctx
from ...refusal_codes import RefusalError
from ...ui_text import n_, rpt_
from .bake import bake_hair_dynamics_to_sim_cache, build_hand_sweep_demo_fixture
from .ops import apply_hair_dynamics_sim

_MSG_NO_GROOM = n_("Select a Hair Curves object, legacy Curve, or Hair Particle mesh first")
_MSG_NO_COL = n_("Select the hair groom and at least one collider mesh or armature")
_MSG_SETUP_OK = n_("Hair Dynamics ready on {name} ({substeps} substeps, {cols} colliders)")
_MSG_COL_OK = n_("Added {count} colliders to {name}")
_MSG_BAKE_OK = n_("Baked {frames} Hair Dynamics frames into Sim Cache")
_MSG_DEMO_OK = n_("Spawned Hand-Sweep Collision Test ({hair})")
_MSG_REM_OK = n_("Removed Hair Dynamics from {name}")
_MSG_COSSERAT_OK = n_("Cosserat Rod Hair baked {frames} frames on {name} ({device})")
_MSG_COSSERAT_RESET_OK = n_("Restored Cosserat hair rest pose on {name}")


def _selected_groom_and_extras(context):
    layer = card_scene.launch_layer(context)
    if layer is None:
        return None, []
    act = getattr(layer.objects, "active", None)
    sel = [o for o in layer.objects if o.select_get(view_layer=layer)]
    if act is not None and act not in sel:
        sel = [act] + sel

    def _is_hair_mesh(o):
        return o.type == "MESH" and any(ps.settings and ps.settings.type == "HAIR" for ps in getattr(o, "particle_systems", ()))

    groom = next((o for o in sel if o == act and o.type == "CURVES"), None)
    if groom is None:
        groom = next((o for o in sel if o.type == "CURVES"), None)
    if groom is None:
        groom = next((o for o in sel if o.type == "CURVE"), None)
    if groom is None:
        groom = next((o for o in sel if _is_hair_mesh(o)), None)
    extras = [o for o in sel if o != groom and o.type in {"MESH", "ARMATURE"}]
    return groom, extras


class ANGELO_OT_hair_dynamics_setup(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_setup"
    bl_label = "Hair Dynamics: Setup Strand Physics & Collisions"
    bl_description = "Configure Blender 5.3 XPBD strand hair dynamics with barycentric scalp attachment and closed colliders"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(
        name="Feel Preset",
        items=(
            ("SILK", "Silk", "Fluid, airy strand motion"),
            ("NATURAL", "Natural", "Everyday layered hair motion"),
            ("COARSE", "Coarse", "Thick locks with higher friction"),
            ("STYLED", "Styled", "Sculpted hairspray hold"),
        ),
        default="NATURAL",
    )
    quality: EnumProperty(
        name="Quality",
        items=(
            ("DRAFT", "Draft", "Fast preview (8 substeps)"),
            ("GOOD", "Good", "Balanced collision quality (14 substeps, edge contacts)"),
            ("FINAL", "Final", "High-precision collision quality (20 substeps)"),
        ),
        default="GOOD",
    )
    collider_role: EnumProperty(
        name="Collider Role",
        items=(
            ("HEAD", "Head / Neck", "2 mm margin"),
            ("BODY", "Body / Clothing", "3 mm margin"),
            ("HAND", "Hand / Fingers", "4 mm margin with per-digit capsule proxies"),
            ("PROP", "Prop / Tool", "3 mm margin with edge contacts"),
        ),
        default="HAND",
    )
    surface_object: StringProperty(name="Scalp Surface", default="")
    edge_contacts: BoolProperty(name="Edge Contacts", default=True)
    margin_mm: FloatProperty(name="Collision Margin (mm)", default=4.0, min=0.5, max=25.0)
    wind_x: FloatProperty(name="Wind X", default=0.0, min=-25.0, max=25.0)

    def execute(self, context):
        groom, extras = _selected_groom_and_extras(context)
        if groom is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GROOM))
            return {"CANCELLED"}
        surf_name = self.surface_object.strip() or None
        col_names = []
        for o in extras:
            if surf_name is None and o.type == "MESH" and any(k in o.name.lower() for k in ("head", "scalp", "bust", "body")):
                surf_name = o.name
            elif o.name != surf_name:
                col_names.append(o.name)
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_hair_dynamics_sim(live_ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "SETUP",
                "groom_object": groom.name,
                "surface_object": surf_name,
                "collider_objects": col_names,
                "collider_role": self.collider_role,
                "preset": self.preset,
                "quality": self.quality,
                "edge_contacts": bool(self.edge_contacts),
                "margin_mm": float(self.margin_mm),
                "wind": [float(self.wind_x), 0.0, 0.0],
                "convert_input": True,
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or "Hair Dynamics setup failed"))
            return {"CANCELLED"}
        det = rec.get("details") or {}
        self.report({"INFO"}, rpt_(
            _MSG_SETUP_OK,
            name=det.get("groom_object", groom.name),
            substeps=det.get("substeps", 14),
            cols=len(det.get("colliders") or ()),
        ))
        return {"FINISHED"}


class ANGELO_OT_hair_dynamics_add_collider(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_add_collider"
    bl_label = "Hair Dynamics: Add Collider to Groom"
    bl_description = "Add selected mesh or rigged hand armature as a closed hair collider"
    bl_options = {"REGISTER", "UNDO"}

    collider_role: EnumProperty(
        name="Collider Role",
        items=(
            ("HEAD", "Head / Neck", "2 mm margin"),
            ("BODY", "Body / Clothing", "3 mm margin"),
            ("HAND", "Hand / Fingers", "4 mm margin with per-digit capsule proxies"),
            ("PROP", "Prop / Tool", "3 mm margin with edge contacts"),
        ),
        default="HAND",
    )
    margin_mm: FloatProperty(name="Collision Margin (mm)", default=4.0, min=0.5, max=25.0)
    edge_contacts: BoolProperty(name="Edge Contacts", default=True)

    def execute(self, context):
        groom, extras = _selected_groom_and_extras(context)
        if groom is None or not extras:
            self.report({"WARNING"}, rpt_(_MSG_NO_COL))
            return {"CANCELLED"}
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_hair_dynamics_sim(live_ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "ADD_COLLIDER",
                "groom_object": groom.name,
                "collider_objects": [o.name for o in extras],
                "collider_role": self.collider_role,
                "margin_mm": float(self.margin_mm),
                "edge_contacts": bool(self.edge_contacts),
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or "Add collider failed"))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_COL_OK, count=len(extras), name=groom.name))
        return {"FINISHED"}


class ANGELO_OT_hair_dynamics_bake(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_bake"
    bl_label = "Hair Dynamics: Bake Simulation Cache"
    bl_description = "Bake strand Hair Dynamics to disk in Angelo Sim Cache with staleness verification"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        groom, _extras = _selected_groom_and_extras(context)
        if groom is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GROOM))
            return {"CANCELLED"}
        try:
            res = bake_hair_dynamics_to_sim_cache(context.scene, groom)
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_BAKE_OK, frames=res.get("blob_frames", 0)))
        return {"FINISHED"}


class ANGELO_OT_hair_dynamics_hand_sweep_test(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_hand_sweep_test"
    bl_label = "Hair Dynamics: Spawn Hand-Sweep Collision Test"
    bl_description = "Create a ready-to-play layered blonde hair + animated 5-digit hand sweep collision demo"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(
        name="Feel Preset",
        items=(("SILK", "Silk", ""), ("NATURAL", "Natural", ""), ("COARSE", "Coarse", ""), ("STYLED", "Styled", "")),
        default="NATURAL",
    )
    quality: EnumProperty(
        name="Quality",
        items=(("DRAFT", "Draft", ""), ("GOOD", "Good", ""), ("FINAL", "Final", "")),
        default="GOOD",
    )

    def execute(self, context):
        try:
            res = build_hand_sweep_demo_fixture(context.scene, preset=self.preset, quality=self.quality)
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if not res.get("ok"):
            self.report({"ERROR"}, str(res))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_DEMO_OK, hair=res.get("hair_object", "")))
        return {"FINISHED"}


class ANGELO_OT_hair_dynamics_remove(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_remove"
    bl_label = "Hair Dynamics: Remove Strand Physics"
    bl_description = "Remove Hair Dynamics modifiers, collider proxies, and wind effectors from the selected groom"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        groom, _extras = _selected_groom_and_extras(context)
        if groom is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GROOM))
            return {"CANCELLED"}
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_hair_dynamics_sim(live_ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "REMOVE", "groom_object": groom.name},
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or "Remove failed"))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_REM_OK, name=groom.name))
        return {"FINISHED"}


class ANGELO_OT_hair_dynamics_cosserat_bake(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_cosserat_bake"
    bl_label = "Hair Dynamics: Bake Exact Cosserat Rod Hair"
    bl_description = "Solve exact banded O(N) Cosserat rod hair with measured keratin fibre physics and collider contacts"
    bl_options = {"REGISTER", "UNDO"}

    fibre_preset: EnumProperty(
        name="Fibre Preset",
        items=(
            ("HUMAN_HAIR", "Human Hair", "Standard human hair keratin rod"),
            ("FINE_HAIR", "Fine Hair", "Thin, light strands"),
            ("COARSE_HAIR", "Coarse Hair", "Thick, stiffer locks"),
            ("FUR", "Fur", "Animal coat fur"),
            ("UNDERFUR", "Underfur", "Dense soft undercoat"),
            ("GUARD_HAIR", "Guard Hair", "Stiffer outer guard hairs"),
            ("MANE_TAIL", "Mane / Tail", "Long heavy horsehair strands"),
            ("BRISTLE", "Bristle", "High-stiffness brush/whisker rod"),
        ),
        default="HUMAN_HAIR",
    )
    hold_groom: FloatProperty(name="Groom Hold", default=0.65, min=0.0, max=1.0)
    frames: IntProperty(name="Frames", default=24, min=2, max=240)
    wind_x: FloatProperty(name="Wind X", default=0.0, min=-25.0, max=25.0)
    bake_animation: BoolProperty(name="Bake Timeline Playback", default=True)

    def execute(self, context):
        groom, extras = _selected_groom_and_extras(context)
        if groom is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GROOM))
            return {"CANCELLED"}
        col_names = [o.name for o in extras if o.type == "MESH"]
        live_ctx = v260_card_ctx.LiveCardContext(context.scene, context.view_layer)
        rec = apply_hair_dynamics_sim(live_ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "BAKE_COSSERAT",
                "groom_object": groom.name,
                "collider_objects": col_names,
                "fibre_preset": self.fibre_preset,
                "hold_groom": float(self.hold_groom),
                "frames": int(self.frames),
                "wind": [float(self.wind_x), 0.0, 0.0],
                "bake_animation": bool(self.bake_animation),
            },
        })
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or "Cosserat hair bake failed"))
            return {"CANCELLED"}
        det = rec.get("details") or {}
        self.report({"INFO"}, rpt_(
            _MSG_COSSERAT_OK,
            frames=det.get("frames", self.frames),
            name=groom.name,
            device=str(det.get("device") or "cpu").upper(),
        ))
        return {"FINISHED"}


class ANGELO_OT_hair_dynamics_cosserat_reset(bpy.types.Operator):
    bl_idname = "angelo.hair_dynamics_cosserat_reset"
    bl_label = "Hair Dynamics: Reset Cosserat Rod Hair"
    bl_description = "Restore the groom's pre-Cosserat rest pose and clear Cosserat playback cache"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        groom, _extras = _selected_groom_and_extras(context)
        if groom is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_GROOM))
            return {"CANCELLED"}
        from ... import ipc_physics_ops
        try:
            ipc_physics_ops.reset_ipc_cosserat_hair(groom)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_COSSERAT_RESET_OK, name=groom.name))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_hair_dynamics_setup,
    ANGELO_OT_hair_dynamics_add_collider,
    ANGELO_OT_hair_dynamics_bake,
    ANGELO_OT_hair_dynamics_hand_sweep_test,
    ANGELO_OT_hair_dynamics_remove,
    ANGELO_OT_hair_dynamics_cosserat_bake,
    ANGELO_OT_hair_dynamics_cosserat_reset,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
