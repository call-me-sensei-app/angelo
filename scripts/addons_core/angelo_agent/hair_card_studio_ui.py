# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hair Card Studio Blender 5.3 operators, live card bridge & menu registration."""

import json
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    hair_card_studio_card as card_mod,
    hair_card_studio_ops as hc_ops,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .hair_card_studio_presets import build_preset_recipe
from .hair_card_studio_spec import (
    CARD_STYLES,
    COLOR_PRESETS,
    DISPLAY_MODES,
    HAIR_CARD_MODE_PROP,
    HAIR_CARD_STUDIO_PROP,
    SHADER_PROFILES,
    SOURCE_MODES,
    STYLE_PRESETS,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_
from .v300_path_guard import require_write_path

TITLE = n_("Hair Card Studio")
WHY = n_("Real-time procedural hair cards with baked multi-strip strand atlas, dome normals & glTF 2.0 export")
GLYPH = "stylized_hair"
_MSG_NO_SCENE = n_("No active scene available.")
_MSG_LAYER_MISSING = n_("Layer '{layer_id}' not found.")
_MSG_NO_HAIR = n_("Generate or select a Hair Card Studio object first.")
_MSG_CREATED = n_("Created {name} ({tris} tris, {cards} cards, {cov}% cov).")
_MSG_CREATED_CONV = n_("Created {name} ({tris} tris, {cards} cards).")
_MSG_EDITED = n_("Updated {name} rev {rev} ({tris} tris, {pen} clip).")
_MSG_VIEW = n_("Switched {name} to {mode} view.")
_MSG_TRIP = n_("Saved Curves | Solid | Textured triptych to {path}.")
_MSG_EXPORT = n_("Exported glTF 2.0 hair cards to {path}.")


def _is_hair_card_obj(obj):
    return obj is not None and obj.type == "MESH" and bool(obj.get(HAIR_CARD_STUDIO_PROP))


def _is_guide_cage_obj(obj):
    return obj is not None and obj.type == "EMPTY" and bool(obj.get("angelo_hair_guide_cage_v1"))


def _cage_head_in_scene(scene, cage_obj):
    if scene is None or not _is_guide_cage_obj(cage_obj):
        return None
    try:
        hn = str(json.loads(str(cage_obj.get("angelo_hair_guide_cage_v1") or "{}")).get("head_object") or "").strip()
    except Exception:
        return None
    cand = scene.objects.get(hn) if hn else None
    return cand if (cand is not None and cand.type == "MESH") else None


def _ordered_selection(active, selected):
    """Prefer the selected active object. A deselected active object is only an empty-selection fallback."""
    objects = list(selected or ())
    if active is not None and (not objects or active in objects):
        return [active, *(obj for obj in objects if obj != active)]
    return objects


def _resolve_hair_parent(obj):
    if _is_hair_card_obj(obj):
        return obj
    if obj is not None and (obj.get("angelo_hc_guides_preview") or obj.get("angelo_hc_accessory")):
        if _is_hair_card_obj(obj.parent):
            return obj.parent
    return None


def _safe_filename(name):
    cleaned = "".join(ch if (ch.isalnum() or ch in ("_", "-", ".")) else "_" for ch in str(name or "hair_cards"))
    return cleaned.strip("._") or "hair_cards"


def _resolve_hair_card_selection(scene, active, selected, source_mode="PRESET"):
    """Shared selection resolver for both HairCardStudioCard and F3 Generate Hair Cards."""
    sel = _ordered_selection(active, selected)
    mode = str(source_mode or "PRESET").upper()
    hair_obj = next((_resolve_hair_parent(o) for o in sel if _resolve_hair_parent(o) is not None), None)
    head_obj = src_obj = None
    non_hc = [o for o in sel if _resolve_hair_parent(o) is None]
    if mode == "FROM_MESH":
        meshes = [o for o in non_hc if o.type == "MESH"]
        if len(meshes) >= 2:
            src_obj, head_obj = meshes[0], meshes[1]
        elif len(meshes) == 1:
            src_obj, head_obj = meshes[0], None
        return head_obj, hair_obj, src_obj
    if mode == "FROM_CURVES":
        src_obj = next((o for o in non_hc if _is_guide_cage_obj(o) or o.type in ("CURVES", "CURVE")), None)
        head_obj = next((o for o in non_hc if o != src_obj and o.type == "MESH"), None)
        if head_obj is None and _is_guide_cage_obj(src_obj):
            head_obj = _cage_head_in_scene(scene, src_obj)
        elif head_obj is None and src_obj is not None and getattr(src_obj, "parent", None) and src_obj.parent.type == "MESH":
            head_obj = src_obj.parent
        return head_obj, hair_obj, src_obj
    if hair_obj is not None:
        try:
            hn = json.loads(str(hair_obj.get(HAIR_CARD_STUDIO_PROP) or "{}")).get("head_object")
            if hn and scene is not None:
                head_obj = scene.objects.get(str(hn))
        except Exception:
            pass
    if head_obj is None:
        head_obj = next((o for o in non_hc if o.type == "MESH"), None)
    src_obj = next((o for o in non_hc if o != head_obj and (_is_guide_cage_obj(o) or o.type in ("MESH", "CURVE", "CURVES"))), None)
    if head_obj is None and _is_guide_cage_obj(src_obj):
        head_obj = _cage_head_in_scene(scene, src_obj)
    return head_obj, hair_obj, src_obj


def _format_created_msg(hc):
    aud = hc.get("audit") or {}
    cov_d = aud.get("coverage") or {}
    if cov_d.get("measured") is False or cov_d.get("with_cap") is None:
        return rpt_(_MSG_CREATED_CONV, name=hc.get("object", ""), tris=aud.get("tris", 0), cards=aud.get("cards", 0))
    cov = int(round(float(cov_d.get("with_cap") or 0.0) * 100.0))
    return rpt_(_MSG_CREATED, name=hc.get("object", ""), tris=aud.get("tris", 0), cards=aud.get("cards", 0), cov=cov)


class _HairCardSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _resolve_selection(self, source_mode=None):
        active = self.scope.active() if self.scope else bpy.context.active_object
        scene = self.scope.scene if self.scope else bpy.context.scene
        mode = str(source_mode or (getattr(self.card, "source_mode", "PRESET") if self.card else "PRESET")).upper()
        return _resolve_hair_card_selection(scene, active, card_ctx.scope_selected(self.scope), mode)

    def snapshot(self):
        src_mode = getattr(self.card, "source_mode", "PRESET") if self.card else "PRESET"
        head_obj, hair_obj, src_obj = self._resolve_selection(src_mode)
        tris = budget = cards = rev = pens = 0
        cov_pct = 0.0
        mode = "TEXTURED"
        layers_tup = ()
        r_preset = r_color = ""
        r_atlas, r_shader, r_seed = 1024, "PORTABLE", 19
        r_macros = (1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
        r_cvals = (0.30, 0.18, 0.0)
        if hair_obj is not None:
            mode = str(hair_obj.get(HAIR_CARD_MODE_PROP) or "TEXTURED")
            try:
                m = json.loads(str(hair_obj.get(HAIR_CARD_STUDIO_PROP) or "{}"))
                rev = int(m.get("revision", 1))
                aud = m.get("audit") or {}
                rec = m.get("recipe") or {}
                tris = int(aud.get("tris", 0))
                budget = int(aud.get("budget", rec.get("tri_budget", 25000)))
                cards = int(aud.get("cards", 0))
                cov_d = aud.get("coverage") or {}
                cov_pct = -1.0 if (cov_d.get("measured") is False or cov_d.get("with_cap") is None) else float(cov_d.get("with_cap", 0.0)) * 100.0
                pen_d = aud.get("penetration") or {}
                pens = -1 if (pen_d.get("measured") is False or pen_d.get("verts") is None) else int(pen_d.get("verts", 0))
                l_tris = {ls["id"]: int(ls.get("tris", 0)) for ls in (aud.get("layers") or ())}
                layers_tup = tuple(
                    (l["id"], l.get("name", l["id"]), l.get("color_hex", "#F7D982"),
                     bool(l.get("visible", True)), bool(l.get("locked", False)), l_tris.get(l["id"], 0))
                    for l in (rec.get("layers") or ())
                )
                r_preset = str(rec.get("preset") or "")
                col = rec.get("color") or {}
                r_color = str(col.get("preset") or "")
                r_atlas = int(rec.get("atlas_resolution", 1024))
                r_shader = str(rec.get("shader_profile") or "PORTABLE")
                r_seed = int(rec.get("seed", 19))
                mac = rec.get("macros") or {}
                r_macros = tuple(float(mac.get(k, 1.0)) for k in ("length", "volume", "clump", "wave", "frizz", "hairline_softness"))
                r_cvals = (float(col.get("root_darkness", 0.30)), float(col.get("tip_lightening", 0.18)), float(col.get("grey_pct", 0.0)))
            except Exception:
                pass
        targets = [o for o in (hair_obj, head_obj) if o is not None]
        kc = card_keep_clear.view_screen(targets)
        return card_mod.Snapshot(
            head_name=head_obj.name if head_obj else "",
            hair_name=hair_obj.name if hair_obj else "",
            source_name=src_obj.name if src_obj else "",
            display_mode=mode, revision=rev, tris=tris, budget=budget,
            cards=cards, coverage_pct=cov_pct, penetrations=pens, layers=layers_tup, keep_clear=kc,
            recipe_preset=r_preset, recipe_color=r_color, recipe_atlas=r_atlas,
            recipe_shader=r_shader, recipe_seed=r_seed, recipe_macros=r_macros, recipe_color_vals=r_cvals,
        )

    def apply(self, action, params, host=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "needs_you", rpt_(_MSG_NO_SCENE), "")
        req_mode = str(params.get("source_mode") or "PRESET").upper() if action == "create" else None
        head_obj, hair_obj, src_obj = self._resolve_selection(req_mode)
        try:
            if action == "create":
                src_mode = req_mode or "PRESET"
                rec_json = None
                if src_mode == "PRESET":
                    rec = build_preset_recipe(
                        params.get("preset", "LAYERED_BOB"),
                        color_preset=params.get("color_preset", "CHESTNUT"),
                        seed=int(params.get("seed", 19)),
                        tri_budget=int(params.get("tri_budget", 28000)),
                        atlas_resolution=int(params.get("atlas_resolution", 1024)),
                        shader_profile=params.get("shader_profile", "PORTABLE"),
                        include_accessories=bool(params.get("include_accessories", True)),
                    )
                    for mk, mv in (params.get("macros") or {}).items():
                        rec["macros"][mk] = float(mv)
                    for ck, cv in (params.get("color_overrides") or {}).items():
                        rec["color"][ck] = float(cv)
                    rec_json = json.dumps(rec, separators=(",", ":"))
                base_name = f"{src_obj.name[:32]}_Cards" if (src_mode != "PRESET" and src_obj is not None) else f"HairCards_{params.get('preset', 'Style')}"
                op_params = {
                    "head_object": head_obj.name if head_obj else None,
                    "source_object": None if src_mode == "PRESET" else (src_obj.name if src_obj else None),
                    "source_mode": src_mode,
                    "card_style": str(params.get("card_style") or "STANDARD").upper(),
                    "preset": params.get("preset", "LAYERED_BOB"),
                    "recipe_json": rec_json,
                    "color_preset": params.get("color_preset", "CHESTNUT"),
                    "seed": int(params.get("seed", 19)),
                    "tri_budget": int(params.get("tri_budget", 28000)),
                    "atlas_resolution": int(params.get("atlas_resolution", 1024)),
                    "shader_profile": params.get("shader_profile", "PORTABLE"),
                    "include_accessories": bool(params.get("include_accessories", True)),
                    "facing_axis": "AUTO", "hide_source": True, "name": base_name,
                }
                res = hc_ops.apply_create_hair_cards(ctx, head_obj, {"kind": "create_hair_cards", "target": None, "parameters": op_params})
                hc = res.get("hair_cards") or {}
                new_obj = ctx.scene.objects.get(hc.get("object", ""))
                if new_obj is not None and ctx.view_layer is not None:
                    new_obj.select_set(True)
                    ctx.view_layer.objects.active = new_obj
                card_ctx.push_undo(iface_(TITLE))
                return (True, "done", _format_created_msg(hc), "")

            if hair_obj is None:
                return (False, "needs_you", rpt_(_MSG_NO_HAIR), "")

            if action in ("apply", "reseed"):
                ops = list(params.get("ops") or ())
                is_reseed = action == "reseed" or bool(params.get("reseed", False))
                if not ops and not is_reseed:
                    return (True, "done", rpt_(_MSG_EDITED, name=hair_obj.name, rev=json.loads(str(hair_obj.get(HAIR_CARD_STUDIO_PROP) or "{}")).get("revision", 1), tris=0, pen=0), "")
                res = hc_ops.apply_edit_hair_cards(ctx, hair_obj, {
                    "kind": "edit_hair_cards", "target": hair_obj.name,
                    "parameters": {"ops": [], "ops_json": json.dumps(ops), "preserve_locked": True, "quality": "HERO", "reseed": is_reseed},
                })
                card_ctx.push_undo(iface_(TITLE))
                hc = res.get("hair_cards") or {}
                aud = hc.get("audit") or {}
                return (True, "done", rpt_(_MSG_EDITED, name=hair_obj.name, rev=hc.get("revision", 1), tris=aud.get("tris", 0), pen=(aud.get("penetration") or {}).get("verts", 0)), "")

            if action == "view_mode":
                res = hc_ops.apply_view_hair_cards(ctx, hair_obj, {
                    "kind": "view_hair_cards", "target": hair_obj.name,
                    "parameters": {"mode": params.get("mode", "TEXTURED")},
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "done", rpt_(_MSG_VIEW, name=hair_obj.name, mode=(res.get("hair_cards_view") or {}).get("mode", "TEXTURED")), "")

            if action == "triptych":
                out_dir = pal.resolve_project_output_dir("Exports/HairCards")
                os.makedirs(out_dir, exist_ok=True)
                out_p = str(require_write_path(os.path.join(out_dir, f"{_safe_filename(hair_obj.name)}_triptych.png"), forbid_symlinks=True))
                res = hc_ops.apply_view_hair_cards(ctx, hair_obj, {
                    "kind": "view_hair_cards", "target": hair_obj.name,
                    "parameters": {"mode": "TRIPTYCH", "cameras": ["front34", "back"], "focus": "FULL", "lighting": "STUDIO", "output_path": out_p, "width": 960, "height": 480},
                })
                return (True, "done", rpt_(_MSG_TRIP, path=(res.get("hair_cards_view") or {}).get("output_path", out_p)), "")

            if action == "export_glb":
                out_dir = pal.resolve_project_output_dir("Exports/HairCards")
                os.makedirs(out_dir, exist_ok=True)
                out_p = str(require_write_path(os.path.join(out_dir, f"{_safe_filename(hair_obj.name)}.glb"), forbid_symlinks=True))
                prev_mode = str(hair_obj.get(HAIR_CARD_MODE_PROP) or "TEXTURED")
                vl_objs = list(ctx.view_layer.objects) if ctx.view_layer else list(ctx.scene.objects)
                prev_sel = [o for o in vl_objs if o.select_get()]
                prev_act = ctx.view_layer.objects.active if ctx.view_layer else None
                try:
                    hc_ops.set_hair_card_display_mode(hair_obj, "TEXTURED")
                    for o in vl_objs:
                        o.select_set(o == hair_obj or (o.parent == hair_obj and bool(o.get("angelo_hc_accessory"))))
                    if ctx.view_layer:
                        ctx.view_layer.objects.active = hair_obj
                    exp_res = bpy.ops.export_scene.gltf(
                        filepath=out_p, export_format="GLB", use_selection=True,
                        export_normals=True, export_attributes=True,
                    )
                finally:
                    hc_ops.set_hair_card_display_mode(hair_obj, prev_mode)
                    for o in vl_objs:
                        o.select_set(o in prev_sel)
                    if ctx.view_layer:
                        ctx.view_layer.objects.active = prev_act
                if "FINISHED" not in exp_res:
                    return (False, "error", rpt_(n_("glTF 2.0 export did not finish cleanly.")), "")
                return (True, "done", rpt_(_MSG_EXPORT, path=out_p), "")

            if action in ("toggle_layer_vis", "toggle_layer_lock", "move_layer_up", "move_layer_down", "remove_layer"):
                lid = str(params.get("layer_id") or "")
                m = json.loads(str(hair_obj.get(HAIR_CARD_STUDIO_PROP) or "{}"))
                lays = list((m.get("recipe") or {}).get("layers") or ())
                l_idx = next((i for i, l in enumerate(lays) if l["id"] == lid), None)
                if l_idx is None:
                    return (False, "needs_you", rpt_(_MSG_LAYER_MISSING, layer_id=lid), "")
                lay = lays[l_idx]
                if action == "toggle_layer_vis":
                    ops = [{"op": "set", "path": f"{lid}.visible", "value": not bool(lay.get("visible", True))}]
                elif action == "toggle_layer_lock":
                    ops = [{"op": "set", "path": f"{lid}.locked", "value": not bool(lay.get("locked", False))}]
                elif action == "move_layer_up":
                    ops = [{"op": "move_layer", "layer_id": lid, "index": max(0, l_idx - 1)}]
                elif action == "move_layer_down":
                    ops = [{"op": "move_layer", "layer_id": lid, "index": min(len(lays) - 1, l_idx + 1)}]
                else:
                    ops = [{"op": "remove_layer", "layer_id": lid}]
                res = hc_ops.apply_edit_hair_cards(ctx, hair_obj, {
                    "kind": "edit_hair_cards", "target": hair_obj.name,
                    "parameters": {"ops": [], "ops_json": json.dumps(ops), "preserve_locked": action != "toggle_layer_lock", "quality": "HERO"},
                })
                card_ctx.push_undo(iface_(TITLE))
                hc = res.get("hair_cards") or {}
                aud = hc.get("audit") or {}
                return (True, "done", rpt_(_MSG_EDITED, name=hair_obj.name, rev=hc.get("revision", 1), tris=aud.get("tris", 0), pen=(aud.get("penetration") or {}).get("verts", 0)), "")
        except RefusalError as exc:
            return (False, "needs_you", str(exc), "")
        except Exception as exc:
            return (False, "error", str(exc), "")
        return (False, "needs_you", "", "")


class ANGELO_OT_hair_card_studio_card(bpy.types.Operator):
    bl_idname = "angelo.hair_card_studio_card"
    bl_label = "Hair Card Studio"
    bl_description = "Open the Hair Card Studio corner card for real-time game hair cards"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _HairCardSource(scope)
        card = card_mod.HairCardStudioCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_hair_card_create(bpy.types.Operator):
    bl_idname = "angelo.hair_card_create"
    bl_label = "Generate Hair Cards"
    bl_description = "Generate procedural hair cards on the active head mesh, or convert the active hair mesh/curves (with optional secondary head mesh)"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Preset", items=[(k, k.replace("_", " ").title(), "") for k in STYLE_PRESETS], default="LAYERED_BOB")
    color_preset: EnumProperty(name="Color", items=[(k, k.title(), "") for k in COLOR_PRESETS], default="CHESTNUT")
    source_mode: EnumProperty(name="Source", items=[(k, k.replace("_", " ").title(), "") for k in SOURCE_MODES], default="PRESET")
    card_style: EnumProperty(name="Card Style", items=[(k, k.replace("_", " ").title(), "") for k in CARD_STYLES], default="STANDARD")
    tri_budget: IntProperty(name="Triangle Budget", default=26000, min=2000, max=100000)
    atlas_resolution: IntProperty(name="Atlas Resolution", default=1024, min=256, max=4096)
    shader_profile: EnumProperty(name="Shader", items=[(k, k.title(), "") for k in SHADER_PROFILES], default="PORTABLE")
    seed: IntProperty(name="Seed", default=19, min=0, max=1000000)
    include_accessories: BoolProperty(name="Accessories", default=True)

    def execute(self, context):
        head_obj, _hair_obj, src_obj = _resolve_hair_card_selection(
            context.scene, context.active_object, getattr(context, "selected_objects", ()), self.source_mode,
        )
        base_name = f"{src_obj.name[:32]}_Cards" if (self.source_mode != "PRESET" and src_obj is not None) else f"HairCards_{self.preset}"
        try:
            ctx = card_ctx.LiveCardContext(context.scene, context.view_layer)
            res = hc_ops.apply_create_hair_cards(ctx, head_obj, {
                "kind": "create_hair_cards", "target": None,
                "parameters": {
                    "head_object": head_obj.name if head_obj else None,
                    "source_object": None if self.source_mode == "PRESET" else (src_obj.name if src_obj else None),
                    "source_mode": self.source_mode, "card_style": self.card_style, "preset": self.preset,
                    "color_preset": self.color_preset, "tri_budget": self.tri_budget,
                    "atlas_resolution": self.atlas_resolution, "shader_profile": self.shader_profile,
                    "seed": self.seed, "include_accessories": self.include_accessories,
                    "facing_axis": "AUTO", "hide_source": True, "name": base_name,
                },
            })
        except RefusalError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        hc = res.get("hair_cards") or {}
        self.report({"INFO"}, _format_created_msg(hc))
        return {"FINISHED"}


class ANGELO_OT_hair_card_view_mode(bpy.types.Operator):
    bl_idname = "angelo.hair_card_view_mode"
    bl_label = "Hair Cards View Mode"
    bl_description = "Switch active Hair Card Studio asset between Curves, Solid, Textured, or Triptych PNG"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(name="Mode", items=[(k, k.title(), "") for k in DISPLAY_MODES], default="TEXTURED")
    output_path: StringProperty(name="Triptych Path", default="")

    def execute(self, context):
        obj = context.active_object
        if not _is_hair_card_obj(obj):
            self.report({"WARNING"}, rpt_(_MSG_NO_HAIR))
            return {"CANCELLED"}
        try:
            ctx = card_ctx.LiveCardContext(context.scene, context.view_layer)
            hc_ops.apply_view_hair_cards(ctx, obj, {
                "kind": "view_hair_cards", "target": obj.name,
                "parameters": {"mode": self.mode, "output_path": self.output_path or None},
            })
        except RefusalError as exc:
            self.report({"WARNING"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


_CLASSES = (
    ANGELO_OT_hair_card_studio_card,
    ANGELO_OT_hair_card_create,
    ANGELO_OT_hair_card_view_mode,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "hair_card_studio", TITLE, WHY, glyph=GLYPH, order=64,
        operator="angelo.hair_card_studio_card", owner="hair_card_studio_ui", opens="card",
        keywords=("hair", "hair cards", "game hair", "ponytail", "fade", "bob", "atlas", "gltf", "threejs"),  # i18n: English search keywords
    ))


def unregister():
    from .hair_card_shader import _RAW_ATLAS_CACHE
    _RAW_ATLAS_CACHE.clear()
    chat_destinations.unregister("hair_card_studio")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
