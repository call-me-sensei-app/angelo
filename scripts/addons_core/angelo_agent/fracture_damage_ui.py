# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender UI operators, cached live card bridge, and + menu registration for Fracture & Edge Damage."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    card_host,
    card_keep_clear as keep,
    card_scene,
    chat_destinations,
    fracture_damage_card as card_mod,
    fracture_damage_ops as fops,
    fracture_damage_spec as fspec,
)
from .ui_text import iface_, n_, rpt_

TITLE = n_("Fracture & Edge Damage")
WHY = n_("Procedural cracks, chipped edges, 3D cut gizmo & shard physics")
GLYPH = "fracture_damage"  # i18n: internal glyph key


def _is_editable_mesh(obj):
    return (
        obj is not None
        and obj.type == "MESH"
        and obj.data is not None
        and obj.library is None
        and obj.data.library is None
        and getattr(obj, "override_library", None) is None
    )


def _selected_editable_meshes(context):
    out = []
    act = getattr(context, "active_object", None)
    if _is_editable_mesh(act) and act.select_get():
        out.append(act)
    for o in getattr(context, "selected_objects", ()) or ():
        if _is_editable_mesh(o) and o not in out:
            out.append(o)
    if not out and _is_editable_mesh(act):
        out.append(act)
    return out


def _active_mesh(context):
    meshes = _selected_editable_meshes(context)
    return meshes[0] if meshes else None


def _active_viewport_overlays_hidden(context):
    area = getattr(context, "area", None)
    if area is not None and area.type == "VIEW_3D" and area.spaces.active:
        return not bool(getattr(area.spaces.active.overlay, "show_overlays", True))
    return False


class _CardLive:
    """Zero-stall cached live Blender bridge for ``FractureDamageCard``."""

    def __init__(self, scope):
        self._scope = scope

    def initial_state(self):
        obj = _active_mesh(bpy.context)
        if obj is not None and fops.find_fracture_modifier(obj) is not None:
            return fops.read_modifier_state(obj)
        return None

    def snapshot(self):
        ctx = bpy.context
        meshes = _selected_editable_meshes(ctx)
        obj = meshes[0] if meshes else None
        kc = keep.for_context(ctx) if hasattr(keep, "for_context") else keep.NOTHING
        if obj is None:
            return card_mod.Snapshot(keep_clear=kc)
        mod = fops.find_fracture_modifier(obj)
        has_mod = mod is not None
        info = fops.inspect_mesh_manifold(obj, use_cache=True, include_upstream_mods=False)
        state = fops.read_modifier_state(obj) if has_mod else None
        method = state["method"] if state is not None else "AUTO"
        islands = int(obj.get(fspec.LAST_ISLANDS_KEY, 0)) if has_mod else 0
        state_items = tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in state.items())) if state else ()
        state_sig = str(hash(state_items)) if state_items else ""
        return card_mod.Snapshot(
            object_name=obj.name, has_modifier=has_mod, is_manifold=bool(info["is_manifold"]),
            boundary_edges=int(info["boundary_edges"]), method=method, island_count=islands,
            selected_mesh_count=len(meshes), overlays_hidden=_active_viewport_overlays_hidden(ctx),
            state_sig=state_sig, state_items=state_items, keep_clear=kc,
        )

    def apply(self, action, params):
        ctx = bpy.context
        meshes = _selected_editable_meshes(ctx)
        obj = meshes[0] if meshes else None
        if obj is None:
            return {"error": iface_(n_("Select an editable mesh object first."))}

        if action in ("apply", "apply_preset"):
            p = dict(params or {})
            if action == "apply_preset":
                p["operation"] = "APPLY"
            res = fops.run_fracture_edge_damage(obj, p, activate_gizmo=True)
            bpy.ops.ed.undo_push(message=iface_(n_("Fracture & Edge Damage")))
            warn = (" " + res["warnings"][0]) if res.get("warnings") else ""
            return {
                "status": iface_(n_("Updated {name}"), name=obj.name),
                "detail": iface_(n_("{islands} pieces · {faces} faces{warn}"),
                                 islands=res["islands"], faces=res["faces"], warn=warn),
            }

        if action == "apply_all":
            p = dict(params or {})
            p["operation"] = "APPLY"
            ok_n, errs = 0, []
            for target in meshes:
                try:
                    fops.run_fracture_edge_damage(target, p, activate_gizmo=(target is obj))
                    ok_n += 1
                except Exception as exc:
                    errs.append(f"{target.name}: {exc}")
            bpy.ops.ed.undo_push(message=iface_(n_("Fracture & Edge Damage (Batch)")))
            if errs and ok_n == 0:
                return {"error": errs[0]}
            return {"status": iface_(n_("Applied to {count} meshes"), count=ok_n), "detail": errs[0] if errs else ""}

        if action == "reseed":
            res = fops.run_fracture_edge_damage(obj, {"operation": "RESEED"}, activate_gizmo=True)
            bpy.ops.ed.undo_push(message=iface_(n_("Fracture Reseed")))
            return {
                "status": iface_(n_("Seed {seed}"), seed=res["seed"]),
                "detail": iface_(n_("{islands} pieces · {faces} faces"), islands=res["islands"], faces=res["faces"]),
            }

        if action == "remove":
            res = fops.run_fracture_edge_damage(obj, {"operation": "REMOVE"})
            bpy.ops.ed.undo_push(message=iface_(n_("Remove Fracture & Edge Damage")))
            return {
                "status": iface_(n_("Removed from {name}"), name=obj.name),
                "detail": iface_(n_("{count} modifiers removed"), count=len(res.get("removed_modifiers", ()))),
            }

        if action in ("cut_center", "cut_horiz", "cut_vert", "cut_diag"):
            orient_map = {"cut_center": None, "cut_horiz": "HORIZONTAL", "cut_vert": "VERTICAL_X", "cut_diag": "DIAGONAL"}
            cut_p = {
                "operation": "UPDATE" if fops.find_fracture_modifier(obj) is not None else "APPLY",
                "preset": "CUSTOM", "enable_fracture": True, "method": "MANUAL", "cut_center": "BBOX",
            }
            if orient_map[action] is not None:
                cut_p["cut_orientation"] = orient_map[action]
            res = fops.run_fracture_edge_damage(obj, cut_p, activate_gizmo=True)
            bpy.ops.ed.undo_push(message=iface_(n_("Manual Fracture Cut")))
            return {
                "status": iface_(n_("Manual cut ready")),
                "detail": iface_(n_("{islands} pieces · drag 3D gizmo to adjust"), islands=res["islands"]),
            }

        if action in ("bake_shards", "bake_rigid_body"):
            res = fops.run_fracture_bake_shards(
                obj,
                {
                    "add_rigid_body": bool(params.get("add_rigid_body", action == "bake_rigid_body")),
                    "collision_shape": "MESH",
                    "explode": float(params.get("explode", 0.0)),
                    "keep_source_hidden": True,
                },
                direct_ui=True,
            )
            bpy.ops.ed.undo_push(message=iface_(n_("Bake Fracture Shards")))
            if res["add_rigid_body"]:
                detail = iface_(n_("Collection '{col}' · {rb} Rigid Bodies (MESH)"),
                                col=res["collection"], rb=res["rigid_body_count"])
            else:
                detail = iface_(n_("Collection '{col}'"), col=res["collection"])
            return {"status": iface_(n_("Baked {count} shards"), count=res["shard_count"]), "detail": detail}

        return {"error": iface_(n_("Unknown action: {action}"), action=action)}


class ANGELO_OT_fracture_damage_card(bpy.types.Operator):
    bl_idname = "angelo.fracture_damage_card"
    bl_label = "Fracture & Edge Damage"
    bl_description = "Open the Fracture & Edge Damage corner studio card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        card = card_mod.FractureDamageCard(_CardLive(scope))
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_fracture_edge_damage(bpy.types.Operator):
    bl_idname = "angelo.fracture_edge_damage"
    bl_label = "Apply Fracture & Edge Damage"
    bl_description = "Apply non-destructive procedural fracture and chipped edge damage to selected meshes"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(
        name="Preset",
        items=[
            ("CONCRETE_BLOCK", "Concrete Block", "Fractured concrete with chipped edges"),
            ("STONE_RUINS", "Stone Ruins", "Heavy stone breakage and bottom mask"),
            ("SHATTERED_PILLAR", "Shattered Pillar", "Multi-piece shattered column with edge wear"),
            ("SUBTLE_EDGE_WEAR", "Subtle Edge Wear", "Chipped corners without splitting"),
            ("MANUAL_SLICE", "Manual Slice (3D Gizmo)", "Interactive 3D cut plane"),
            ("MOLTEN_CRACK", "Molten Cracks", "Glowing emissive magma fissures"),
            ("CUSTOM", "Custom", "Use custom slider parameters"),
        ],
        default="CONCRETE_BLOCK",
    )
    method: EnumProperty(
        name="Method",
        items=[("AUTO", "Auto", "Procedural cuts"), ("MANUAL", "Manual", "3D cut gizmo")],
        default="AUTO",
    )
    iterations: IntProperty(name="Split Depth", default=3, min=1, max=8)
    edge_damage: BoolProperty(name="Edge Chipping", default=True)
    chip_depth: FloatProperty(name="Chip Depth", default=0.025, min=0.0, max=0.25, subtype="DISTANCE")
    voxel_size: FloatProperty(name="Voxel Size", default=0.032, min=0.012, max=0.25)
    seed: IntProperty(name="Seed", default=0, min=-100000, max=100000)
    material_style: EnumProperty(
        name="Material Style",
        items=[
            ("CONCRETE_CHIP", "Concrete Chip", "Light chipped concrete"),
            ("STONE_INTERIOR", "Rough Stone", "Matte rough stone"),
            ("MOLTEN_GLOW", "Molten Glow", "Glowing magma cracks"),
            ("KEEP_EXISTING", "Keep Existing", "Reuse existing material slots"),
        ],
        default="CONCRETE_CHIP",
    )
    auto_solidify: BoolProperty(name="Auto-Solidify Open Meshes", default=False)
    finish_normals: BoolProperty(name="Weighted Normals Finish", default=True)

    @classmethod
    def poll(cls, context):
        return _active_mesh(context) is not None

    def execute(self, context):
        meshes = _selected_editable_meshes(context)
        if not meshes:
            self.report({"ERROR"}, rpt_("Select an editable mesh object first."))
            return {"CANCELLED"}
        params = {"operation": "APPLY", "preset": self.preset, "auto_solidify": self.auto_solidify, "finish_normals": self.finish_normals}
        for prop_name in ("method", "iterations", "edge_damage", "chip_depth", "voxel_size", "seed", "material_style"):
            if self.preset == "CUSTOM" or self.properties.is_property_set(prop_name):
                params[prop_name] = getattr(self, prop_name)
        last = None
        try:
            for idx, obj in enumerate(meshes):
                last = fops.run_fracture_edge_damage(obj, params, activate_gizmo=(idx == 0))
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if len(meshes) == 1 and last is not None:
            self.report({"INFO"}, rpt_("{name}: {islands} shards, {faces} faces ({method})",
                                       name=meshes[0].name, islands=last["islands"], faces=last["faces"], method=last["method"]))
        else:
            self.report({"INFO"}, rpt_("Applied fracture to {count} meshes.", count=len(meshes)))
        return {"FINISHED"}


class ANGELO_OT_fracture_bake_shards(bpy.types.Operator):
    bl_idname = "angelo.fracture_bake_shards"
    bl_label = "Bake Fracture Shards"
    bl_description = "Bake evaluated fracture pieces into watertight shard objects with optional Rigid Body physics"
    bl_options = {"REGISTER", "UNDO"}

    collection_name: StringProperty(name="Collection Name", default="")
    add_rigid_body: BoolProperty(name="Add Rigid Body Physics", default=False)
    collision_shape: EnumProperty(
        name="Collision Shape",
        items=[("MESH", "Mesh (Stable)", "Exact concave mesh collision"),
               ("CONVEX_HULL", "Convex Hull", "Faster convex hull approximation")],
        default="MESH",
    )
    rigid_body_start: EnumProperty(
        name="Start State",
        items=[("ACTIVE", "Active", "Simulate immediately"), ("DEACTIVATED", "Start Deactivated", "Stay intact until hit")],
        default="ACTIVE",
    )
    density_kg_m3: FloatProperty(name="Density (kg/m^3)", default=2400.0, min=100.0, max=20000.0)
    explode: FloatProperty(name="Explode Offset", default=0.0, min=0.0, max=2.0, subtype="DISTANCE")
    keep_source_hidden: BoolProperty(name="Hide Original Object", default=True)
    replace_existing: BoolProperty(name="Replace Previous Shards", default=False)
    max_shards: IntProperty(name="Max Shards", default=64, min=2, max=128)

    @classmethod
    def poll(cls, context):
        obj = _active_mesh(context)
        return obj is not None and fops.find_fracture_modifier(obj) is not None

    def execute(self, context):
        obj = _active_mesh(context)
        if obj is None:
            self.report({"ERROR"}, rpt_("Select a fractured mesh object first."))
            return {"CANCELLED"}
        try:
            res = fops.run_fracture_bake_shards(
                obj,
                {
                    "collection_name": self.collection_name or None,
                    "add_rigid_body": self.add_rigid_body, "collision_shape": self.collision_shape,
                    "rigid_body_start": self.rigid_body_start, "density_kg_m3": self.density_kg_m3,
                    "explode": self.explode, "keep_source_hidden": self.keep_source_hidden,
                    "replace_existing": self.replace_existing, "max_shards": self.max_shards,
                },
                direct_ui=True,
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Baked {count} shards into '{col}'", count=res["shard_count"], col=res["collection"]))
        return {"FINISHED"}


class ANGELO_OT_fracture_damage_remove(bpy.types.Operator):
    bl_idname = "angelo.fracture_damage_remove"
    bl_label = "Remove Fracture & Edge Damage"
    bl_description = "Remove Fracture & Edge Damage modifiers and unused feature-owned material slots"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        obj = _active_mesh(context)
        return obj is not None and fops.find_fracture_modifier(obj) is not None

    def execute(self, context):
        meshes = [o for o in _selected_editable_meshes(context) if fops.find_fracture_modifier(o) is not None]
        if not meshes:
            self.report({"ERROR"}, rpt_("Select a fractured mesh object first."))
            return {"CANCELLED"}
        total_mods = 0
        try:
            for obj in meshes:
                res = fops.run_fracture_edge_damage(obj, {"operation": "REMOVE"})
                total_mods += len(res.get("removed_modifiers", ()))
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Removed {count} fracture modifiers", count=total_mods))
        return {"FINISHED"}


_CLASSES = (
    ANGELO_OT_fracture_damage_card,
    ANGELO_OT_fracture_edge_damage,
    ANGELO_OT_fracture_bake_shards,
    ANGELO_OT_fracture_damage_remove,
)

_KEYWORDS = ("fracture", "edge damage", "chip", "crack", "slice", "shatter", "ruins", "shards", "molten")  # i18n: internal search keywords


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "fracture_damage", TITLE, WHY, glyph=GLYPH, order=66,
        operator="angelo.fracture_damage_card", owner="fracture_damage_ui", opens="card",
        keywords=_KEYWORDS,
    ))


def unregister():
    chat_destinations.unregister("fracture_damage")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
