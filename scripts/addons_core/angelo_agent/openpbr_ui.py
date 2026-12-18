# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenPBR Surface, MaterialX & POM Blender operators, card adapter, and menu registration."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    openpbr_card as card_mod,
    openpbr_ops as eng,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_
from .v300_path_guard import safe_filename

TITLE = n_("OpenPBR, MaterialX & POM")
WHY = n_("Physically-based OpenPBR Surface shaders, MaterialX .mtlx I/O, and ray-marched POM")
GLYPH = "openpbr_fx"
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated OpenPBR / MaterialX on '{name}'.")
_MSG_MTLX_OK = n_("Exported MaterialX shader for '{name}' to {path}.")
_MSG_ERR = n_("Could not update OpenPBR material: {reason}")


class _OpenPbrSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = card_ctx.scope_active_mesh(self.scope)
        out_dir = pal.resolve_project_output_dir("Exports/MaterialX")
        if obj is None:
            return card_mod.Snapshot(default_output_dir=out_dir)
        mat = obj.active_material
        return card_mod.Snapshot(obj.name, mat.name if mat else "", card_keep_clear.view_screen([obj]), out_dir)

    def apply(self, action, preset, host=None, params=None):
        p = params or {}
        if action == "toggle_previews":
            from .shader_node_previews import set_shader_node_previews
            set_shader_node_previews(bool(p.get("node_previews", True)))
            return (True, "success", "", "")
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_MESH), "")
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        try:
            if action == "apply_openpbr":
                op_params = {"operation": "APPLY_PRESET", "preset": preset,
                             "assign_to_target": True, "render_swatch": False}
                if p.get("override_surface"):
                    op_params["specular_roughness"] = float(p.get("roughness", 0.2))
                    op_params["coat_weight"] = float(p.get("coat_weight", 0.0))
                eng.apply_openpbr_material(ctx, obj, {
                    "kind": "openpbr_material", "target": None,
                    "parameters": op_params,
                })
            elif action == "install_pom":
                eng.apply_parallax_occlusion_map(ctx, obj, {
                    "kind": "parallax_occlusion_map", "target": None,
                    "parameters": {"operation": "INSTALL_POM", "depth_scale": float(p.get("pom_depth", 0.04)),
                                   "steps": max(4, min(32, int(p.get("pom_steps", 12)))),
                                   "self_shadow": True, "shadow_softness": 0.35},
                })
            elif action == "export_mtlx":
                out = pal.resolve_project_output_dir(
                    "Exports/MaterialX", custom_path=p.get("output_dir", ""),
                    filename=f"{safe_filename(obj.name)}.mtlx",
                )
                eng.apply_materialx_io(ctx, {
                    "kind": "materialx_io", "target": None,
                    "parameters": {"operation": "EXPORT_MTLX", "filepath": out, "target_object": obj.name, "assign_to_target": True},
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_MTLX_OK, name=obj.name, path=out), "")
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK, name=obj.name), "")


class ANGELO_OT_openpbr_card(bpy.types.Operator):
    """Open the OpenPBR, MaterialX & POM card"""

    bl_idname = "angelo.openpbr_card"
    bl_label = "OpenPBR, MaterialX & POM"
    bl_description = "Open the OpenPBR, MaterialX, and POM card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _OpenPbrSource(scope)
        card = card_mod.OpenPbrCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_openpbr_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "openpbr_fx", TITLE, WHY, glyph=GLYPH, order=68,
        operator="angelo.openpbr_card", owner="openpbr_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("openpbr_fx")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
