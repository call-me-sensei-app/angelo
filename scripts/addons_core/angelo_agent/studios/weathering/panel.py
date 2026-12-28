# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender Properties > Object > Angelo Weathering panel & quick operators.

Mirrors ``ANGELO_PT_decal``: lets human artists scrub all 8 zero-recompile
``Object.angelo_weathering`` sliders, inspect live Ground/Contact references,
and run Freeze / Bake / Remove directly from the Object Properties editor.
"""

from __future__ import annotations

import json

import bpy
from bpy.props import EnumProperty

from ... import v260_card_ctx as card_ctx
from ...ui_text import iface_, n_, rpt_
from .spec import (
    DECAY_MODIFIER_NAME,
    MASKS_MODIFIER_NAME,
    OBJECT_META_PROP,
    SHADER_SPLICE_PROP,
)

PANEL_TITLE = n_("Angelo Weathering")
GROUND_FMT = n_("Ground: {name}")
CONTACTS_FMT = n_("Contacts: {names}")
NO_REFS_LABEL = n_("Ground / Contacts: none (using geometry masks only)")
OPEN_CARD_BTN = n_("Open Weathering Studio")
FREEZE_BTN = n_("Freeze Masks")
BAKE_ATLAS_BTN = n_("Bake Mask Atlas")
BAKE_PBR_BTN = n_("Bake PBR Maps")
REMOVE_BTN = n_("Remove Weathering")


def _load_meta(obj) -> dict:
    raw = obj.get(OBJECT_META_PROP)
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            pass
    return {}


def _is_weathered(obj) -> bool:
    if obj is None or obj.type != "MESH":
        return False
    if OBJECT_META_PROP in obj:
        return True
    if obj.modifiers.get(MASKS_MODIFIER_NAME) is not None:
        return True
    if obj.modifiers.get(DECAY_MODIFIER_NAME) is not None:
        return True
    w = getattr(obj, "angelo_weathering", None)
    return bool(w is not None and (float(getattr(w, "strength", 0.0)) > 0.0 or getattr(w, "preset", "")))


class ANGELO_OT_weathering_quick(bpy.types.Operator):
    bl_idname = "angelo.weathering_quick"
    bl_label = "Angelo Weathering Action"
    bl_description = "Run a quick Angelo Weathering action on the active mesh"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(
        name="Action",
        items=(
            ("FREEZE", "Freeze Masks", "Bake live mask attributes into base mesh vertices and remove the modifier"),
            ("BAKE_ATLAS", "Bake Mask Atlas", "Export a 4-channel RGBA mask atlas PNG in UV space"),
            ("BAKE_PBR", "Bake PBR Maps", "Bake weathered Base Color, Roughness, Metallic and Normal PNG maps via Cycles"),
            ("REMOVE", "Remove Weathering", "Cleanly remove weathering modifiers, helpers and spliced shader nodes"),
            ("OPEN_CARD", "Open Weathering Studio", "Open the Materials & Paint card on the Weathering tab"),
        ),
        default="OPEN_CARD",
    )

    @classmethod
    def poll(cls, context):
        obj = getattr(context, "object", None) or getattr(context, "active_object", None)
        return obj is not None and obj.type == "MESH"

    def execute(self, context):
        if self.action == "OPEN_CARD":
            if hasattr(bpy.ops, "angelo") and hasattr(bpy.ops.angelo, "pbr_paint_card"):
                bpy.ops.angelo.pbr_paint_card("EXEC_DEFAULT", target_tab="WEATHERING")
            return {"FINISHED"}
        obj = getattr(context, "object", None) or getattr(context, "active_object", None)
        if obj is None or obj.type != "MESH":
            return {"CANCELLED"}
        from .ops import apply_weathering_ops

        params = {"target_objects": [obj.name]}
        if self.action == "FREEZE":
            params["operation"] = "FREEZE"
        elif self.action == "BAKE_ATLAS":
            params.update({"operation": "BAKE", "bake_mode": "MASK_ATLAS", "bake_resolution": "2048"})
        elif self.action == "BAKE_PBR":
            params.update({"operation": "BAKE", "bake_mode": "PBR", "bake_resolution": "2048"})
        elif self.action == "REMOVE":
            params["operation"] = "REMOVE"
        rec = apply_weathering_ops(context, {"kind": "weathering_ops", "target": None, "parameters": params})
        if not rec.get("ok"):
            self.report({"ERROR"}, str(rec.get("message") or rec.get("error") or self.action))
            return {"CANCELLED"}
        if self.action in {"BAKE_ATLAS", "BAKE_PBR"}:
            baked = (rec.get("measured") or {}).get("baked") or []
            if baked:
                self.report({"INFO"}, f"Baked to {baked[0].get('path', '')}")
        else:
            self.report({"INFO"}, f"Weathering {self.action} completed on {obj.name}")
        return {"FINISHED"}


class ANGELO_PT_weathering(bpy.types.Panel):
    bl_label = "Angelo Weathering"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "object"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return _is_weathered(getattr(context, "object", None))

    def draw(self, context):
        layout = self.layout
        obj = context.object
        w = getattr(obj, "angelo_weathering", None)
        if w is None:
            return
        meta = _load_meta(obj)
        layout.use_property_split = True
        layout.use_property_decorate = False

        if w.preset:
            layout.label(text=f"Preset: {w.preset}", icon="MATERIAL", translate=False)
        ground = meta.get("ground_object")
        contacts = list(meta.get("contact_objects") or ())
        if ground:
            layout.label(text=iface_(GROUND_FMT, name=ground), icon="GRID", translate=False)
        if contacts:
            shown = ", ".join(contacts[:3]) + (f" (+{len(contacts) - 3})" if len(contacts) > 3 else "")
            layout.label(text=iface_(CONTACTS_FMT, names=shown), icon="SNAP_FACE", translate=False)
        if not ground and not contacts:
            layout.label(text=iface_(NO_REFS_LABEL), icon="INFO", translate=False)

        col = layout.column(align=True)
        col.prop(w, "strength", slider=True)
        col.separator()
        col.prop(w, "rust", slider=True)
        col.prop(w, "moss", slider=True)
        col.prop(w, "grime", slider=True)
        col.prop(w, "damp", slider=True)
        col.prop(w, "peel", slider=True)
        col.prop(w, "dust", slider=True)
        col.prop(w, "erosion", slider=True)

        decay_mod = obj.modifiers.get(DECAY_MODIFIER_NAME)
        if decay_mod is not None and decay_mod.type == "NODES" and decay_mod.node_group is not None:
            dent_sock = next(
                (item for item in decay_mod.node_group.interface.items_tree
                 if getattr(item, "in_out", "") == "INPUT" and item.name == "Dent Depth"),
                None,
            )
            if dent_sock is not None and dent_sock.identifier in decay_mod:
                layout.separator()
                layout.prop(decay_mod, f'["{dent_sock.identifier}"]', text="Dent Depth (m)")

        layout.separator()
        row = layout.row(align=True)
        op = row.operator(ANGELO_OT_weathering_quick.bl_idname, text=iface_(FREEZE_BTN), icon="FREEZE", translate=False)
        op.action = "FREEZE"
        op = row.operator(ANGELO_OT_weathering_quick.bl_idname, text=iface_(REMOVE_BTN), icon="TRASH", translate=False)
        op.action = "REMOVE"

        row2 = layout.row(align=True)
        op = row2.operator(ANGELO_OT_weathering_quick.bl_idname, text=iface_(BAKE_ATLAS_BTN), icon="IMAGE_DATA", translate=False)
        op.action = "BAKE_ATLAS"
        op = row2.operator(ANGELO_OT_weathering_quick.bl_idname, text=iface_(BAKE_PBR_BTN), icon="RENDER_STILL", translate=False)
        op.action = "BAKE_PBR"

        op = layout.operator(ANGELO_OT_weathering_quick.bl_idname, text=iface_(OPEN_CARD_BTN), icon="BRUSH_DATA", translate=False)
        op.action = "OPEN_CARD"


def snapshot_weathering_kwargs(obj) -> dict:
    """Read live weathering state from ``obj`` for ``pbr_paint_card.Snapshot``."""
    try:
        w_meta = _load_meta(obj)
        w_has_masks = obj.modifiers.get(MASKS_MODIFIER_NAME) is not None
        w_has_decay = obj.modifiers.get(DECAY_MODIFIER_NAME) is not None
        aw = getattr(obj, "angelo_weathering", None)
        w_applied = bool(
            OBJECT_META_PROP in obj or w_has_masks or w_has_decay
            or (aw is not None and float(getattr(aw, "strength", 0.0)) > 0.0)
        )
        if aw is None:
            return {}
        return {
            "w_applied": w_applied, "w_has_masks": w_has_masks, "w_has_decay": w_has_decay,
            "w_preset": str(getattr(aw, "preset", "") or w_meta.get("preset") or ""),
            "w_strength": float(getattr(aw, "strength", 0.0)), "w_rust": float(getattr(aw, "rust", 0.0)),
            "w_moss": float(getattr(aw, "moss", 0.0)), "w_grime": float(getattr(aw, "grime", 0.0)),
            "w_damp": float(getattr(aw, "damp", 0.0)), "w_peel": float(getattr(aw, "peel", 0.0)),
            "w_dust": float(getattr(aw, "dust", 0.0)), "w_erosion": float(getattr(aw, "erosion", 0.0)),
            "w_dent": float(w_meta.get("dent_depth_m", 0.0)),
            "w_ground": str(w_meta.get("ground_object") or ""),
            "w_contacts": tuple(str(c) for c in (w_meta.get("contact_objects") or ())),
        }
    except Exception:
        return {}


def apply_weathering_card_action(ctx, scope, action, p, *, title_msg, no_mesh_msg):
    """Execute Weathering tab live knobs and ops dispatched from ``pbr_paint_ui``."""
    if action == "w_live_knob":
        from .props import ensure_registered as ensure_weathering_props
        ensure_weathering_props()
        sel_objs = [o for o in card_ctx.scope_selected(scope) if o.type == "MESH"]
        if not sel_objs:
            act_m = card_ctx.scope_active_mesh(scope)
            if act_m is not None:
                sel_objs = [act_m]
        knob_map = {
            "w_strength": "strength", "w_rust": "rust", "w_moss": "moss", "w_grime": "grime",
            "w_damp": "damp", "w_peel": "peel", "w_dust": "dust", "w_erosion": "erosion",
        }
        for o in sel_objs:
            aw = getattr(o, "angelo_weathering", None)
            if aw is not None:
                for pk, attr in knob_map.items():
                    if pk in p and hasattr(aw, attr):
                        setattr(aw, attr, float(p[pk]))
                if float(p.get("w_erosion", 0.0)) > 1e-4:
                    for sl in o.material_slots:
                        if sl.material is not None and SHADER_SPLICE_PROP in sl.material and hasattr(sl.material, "surface_render_method"):
                            sl.material.surface_render_method = "DITHERED"
            if "w_dent" in p:
                dmod = o.modifiers.get(DECAY_MODIFIER_NAME)
                if dmod is not None and dmod.type == "NODES" and dmod.node_group is not None:
                    dsock = next(
                        (it for it in dmod.node_group.interface.items_tree
                         if getattr(it, "in_out", "") == "INPUT" and it.name == "Dent Depth"),
                        None,
                    )
                    if dsock is not None and dsock.identifier in dmod:
                        dmod[dsock.identifier] = float(p["w_dent"])
                        o.update_tag(refresh={"DATA"})
        return (True, "info", "", "")

    from .ops import apply_weathering_ops
    sel_meshes = [o.name for o in card_ctx.scope_selected(scope) if o.type == "MESH"]
    if not sel_meshes:
        act_m = card_ctx.scope_active_mesh(scope)
        if act_m is not None:
            sel_meshes = [act_m.name]
    if not sel_meshes:
        return (False, "warn", rpt_(no_mesh_msg), "")
    op_map = {
        "w_apply_recipe": "RECIPE", "w_shell_decay": "SHELL_DECAY", "w_grow_ivy": "GROW_AROUND",
        "w_bake_atlas": "BAKE", "w_freeze": "FREEZE", "w_remove": "REMOVE",
    }
    w_params = {
        "operation": op_map[action], "target_objects": sel_meshes,
        "preset": str(p.get("w_preset") or "RUSTED_CORRUGATED"),
        "mask_detail": str(p.get("w_detail") or "AUTO"),
        "strength": float(p.get("w_strength", 1.0)),
    }
    g_ref = str(p.get("w_ground") or "").strip()
    if g_ref and g_ref not in sel_meshes and bpy.data.objects.get(g_ref) is not None:
        w_params["ground_object"] = g_ref
    c_refs = [str(c) for c in (p.get("w_contacts") or ()) if c and c not in sel_meshes and bpy.data.objects.get(str(c)) is not None]
    if c_refs:
        w_params["contact_objects"] = c_refs
    if action == "w_apply_recipe":
        for pk, attr in (("w_rust", "rust"), ("w_moss", "moss"), ("w_grime", "grime"),
                         ("w_damp", "damp"), ("w_peel", "peel"), ("w_dust", "dust")):
            if pk in p:
                w_params[attr] = float(p[pk])
        if "w_dent" in p:
            w_params["dent_depth_m"] = float(p["w_dent"])
        if "w_erosion" in p:
            w_params["erosion"] = float(p["w_erosion"])
    elif action == "w_shell_decay":
        w_params["dent_depth_m"] = float(p.get("w_dent", 0.008))
        if "w_erosion" in p:
            w_params["erosion"] = float(p["w_erosion"])
    elif action == "w_grow_ivy":
        w_params["growth_mode"] = "IVY"
    elif action == "w_bake_atlas":
        w_params["bake_mode"] = str(p.get("w_bake_mode") or "MASK_ATLAS")
        w_params["bake_resolution"] = str(p.get("w_bake_res") or "2048")
    rec = apply_weathering_ops(ctx, {"kind": "weathering_ops", "target": None, "parameters": w_params})
    if not rec.get("ok"):
        return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
    card_ctx.push_undo(iface_(title_msg))
    body = ""
    if action == "w_bake_atlas":
        baked = (rec.get("measured") or {}).get("baked") or []
        if baked:
            first = baked[0]
            cov = first.get("coverage_ratio")
            cov_txt = f" ({round(cov * 100.0, 1)}% UV)" if isinstance(cov, (int, float)) else ""
            body = f"{first.get('path', '')}{cov_txt}"
    return (True, "success", iface_("Weathering {op} applied to {count} meshes.", op=op_map[action], count=len(sel_meshes)), body)


CLASSES = (ANGELO_OT_weathering_quick, ANGELO_PT_weathering)


def register():
    for cls in CLASSES:
        try:
            bpy.utils.register_class(cls)
        except ValueError:
            pass


def unregister():
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except (RuntimeError, ValueError):
            pass
