# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D PBR Layer Painter Blender operators, card adapter, and menu registration."""

import json
from pathlib import Path

import bpy
from bpy.app.handlers import persistent

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    pbr_brush_tool,
    pbr_paint_card as card_mod,
    pbr_paint_ops as eng,
    pbr_udim_stream,
    v260_card_ctx as card_ctx,
    v300_path_guard,
)
from .refusal_codes import RefusalError
from .studios.pbr_paint_v2 import abr_parser, brush_library
from .ui_text import iface_, n_, rpt_

TITLE = n_("Materials & Paint")
WHY = n_("Non-destructive multi-channel PBR paint, painterly .abr brushes, smart materials & Visual Material Manager")
GLYPH = "pbr_paint"
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NO_MAT = n_("Active mesh has no assigned material.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated PBR layer stack on '{name}'.")
_MSG_ERR = n_("Could not update PBR stack: {reason}")
_MSG_FIND_FIRST = n_("Click Find .001 Duplicates first to review merge pairs before consolidating.")


class _PbrPaintSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None
        self._cached_dup_hash = None
        self._cached_dup_count = 0

    def scene_brush_presets(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        return brush_library.load_scene_brush_library(scene).get("presets") or {}

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mat_view = str(scene.get("angelo_mat_view_active", "DEFAULT")) if scene is not None else "DEFAULT"
        scene_mats = tuple(
            (m.name, int(m.users))
            for m in sorted(bpy.data.materials, key=lambda x: x.name.lower())
            if not m.name.startswith("Angelo_Inspect_") and not m.name.startswith("Angelo_PrintOverhang")
        )[:24]
        blib = brush_library.load_scene_brush_library(scene)
        # Do NOT truncate at [:24] so large imported .abr packs stay fully accessible via pagination!
        b_presets = tuple((pid, str(pv.get("label") or pid)) for pid, pv in sorted(blib["presets"].items()))
        b_tips = tuple((tid, str(tv.get("label") or tv.get("name") or tid)) for tid, tv in sorted(blib["tips"].items()))
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return card_mod.Snapshot(mat_view_active=mat_view, scene_materials=scene_mats,
                                     brush_presets=b_presets, brush_tips=b_tips)
        st = eng.load_pbr_stack(obj)
        layers = st["layers"]
        top = layers[-1] if layers else {}
        from .studios.weathering import panel as weathering_panel
        w_kwargs = weathering_panel.snapshot_weathering_kwargs(obj)
        lay_rows = tuple(
            (str(l.get("name", "")), str(l.get("blend_mode", "MIX")), bool(l.get("visible", True)),
             float(l.get("opacity", 1.0)), str(l.get("layer_type", "FILL")))
            for l in layers
        )
        return card_mod.Snapshot(
            object_name=obj.name, layer_count=len(layers), keep_clear=card_keep_clear.view_screen([obj]),
            top_layer_name=str(top.get("name", "")), top_layer_blend=str(top.get("blend_mode", "MIX")),
            top_layer_visible=bool(top.get("visible", True)), top_layer_opacity=float(top.get("opacity", 1.0)),
            mat_view_active=mat_view, scene_materials=scene_mats,
            brush_presets=b_presets, brush_tips=b_tips, layers=lay_rows,
            **w_kwargs,
        )

    def _apply_material_action(self, ctx, action, p):
        from .studios.material_manager.ops import apply_material_manager_ops
        if action == "mat_find_dups":
            rec = apply_material_manager_ops(ctx, {
                "kind": "material_manager_ops", "target": None,
                "parameters": {"operation": "FIND_DUPLICATES", "only_numbered_suffix": True},
            })
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            m = rec.get("measured") or {}
            cnt = int(m.get("duplicate_count", 0))
            self._cached_dup_hash = m.get("plan_hash") if cnt > 0 else None
            self._cached_dup_count = cnt
            preview = ", ".join(f"{g['merge'][0]} -> {g['keep']}" for g in (m.get("groups") or [])[:3])
            return (True, "info", iface_("Found {count} numbered duplicate materials.", count=cnt), preview)
        if action == "mat_consolidate":
            if not self._cached_dup_hash:
                return (False, "warn", iface_(_MSG_FIND_FIRST), "")
            rec = apply_material_manager_ops(ctx, {
                "kind": "material_manager_ops", "target": None,
                "parameters": {"operation": "CONSOLIDATE", "plan_hash": self._cached_dup_hash, "only_numbered_suffix": True},
            })
            self._cached_dup_hash = None
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            merged = int((rec.get("measured") or {}).get("merged_count", 0))
            if merged > 0:
                card_ctx.push_undo(iface_(TITLE))
            return (True, "success", iface_("Consolidated {count} numbered duplicate materials.", count=merged), "")
        if action == "mat_purge_slots":
            sel = [o.name for o in card_ctx.scope_selected(self.scope) if o.type == "MESH"]
            if not sel:
                act_m = card_ctx.scope_active_mesh(self.scope)
                if act_m is not None:
                    sel = [act_m.name]
            rec = apply_material_manager_ops(ctx, {
                "kind": "material_manager_ops", "target": None,
                "parameters": {"operation": "PURGE_SLOTS", "target_objects": sel},
            })
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            purged = int((rec.get("measured") or {}).get("purged_slots", 0))
            if purged > 0:
                card_ctx.push_undo(iface_(TITLE))
            return (True, "success", iface_("Purged {count} unused material slots.", count=purged), "")
        if action == "mat_assign":
            mname = str(p.get("material_name") or "").strip()
            obj = card_ctx.scope_active_mesh(self.scope)
            sel = [o.name for o in card_ctx.scope_selected(self.scope) if o.type == "MESH"] or ([obj.name] if obj else [])
            if not sel:
                return (False, "warn", rpt_(_MSG_NO_MESH), "")
            rec = apply_material_manager_ops(ctx, {
                "kind": "material_manager_ops", "target": None,
                "parameters": {"operation": "ASSIGN", "material_name": mname, "target_objects": sel},
            })
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            card_ctx.push_undo(iface_(TITLE))
            return (True, "success", iface_("Assigned '{name}' to {count} meshes.", name=mname, count=len(sel)), "")
        if action == "mat_select_users":
            mname = str(p.get("material_name") or "").strip()
            if not mname:
                obj = card_ctx.scope_active_mesh(self.scope)
                if obj is None:
                    return (False, "warn", rpt_(_MSG_NO_MESH), "")
                mname = obj.active_material.name if obj.active_material else ""
                if not mname:
                    return (False, "warn", rpt_(_MSG_NO_MAT), "")
            rec = apply_material_manager_ops(ctx, {
                "kind": "material_manager_ops", "target": None,
                "parameters": {"operation": "SELECT_USERS", "material_name": mname},
            })
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            return (True, "success", iface_("Selected {count} objects using {name}.", count=int((rec.get("measured") or {}).get("count", 0)), name=mname), "")
        vm = str(p.get("mat_view_mode") or "DEFAULT").upper()
        rec = apply_material_manager_ops(ctx, {
            "kind": "material_manager_ops", "target": None,
            "parameters": {"operation": ("CLEAR_VIEW" if vm == "DEFAULT" else "SET_VIEW"), "view_mode": vm},
        })
        if not rec.get("ok"):
            return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
        vm_lbl = iface_(dict(card_mod.MAT_VIEW_CHOICES).get(vm, n_("Default")))
        return (True, "success", iface_("Viewport material mode: {mode}.", mode=vm_lbl), "")

    def apply(self, action, preset, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        if action in card_mod.weather_ui.WEATHERING_SCENE_ACTIONS:
            from .studios.weathering import panel as weathering_panel
            return weathering_panel.apply_weathering_card_action(
                ctx, self.scope, action, p, title_msg=TITLE, no_mesh_msg=_MSG_NO_MESH,
            )
        if action in {"mat_find_dups", "mat_consolidate", "mat_purge_slots", "mat_select_users", "mat_assign", "mat_set_view"}:
            return self._apply_material_action(ctx, action, p)
        if action == "import_brushes":
            if hasattr(bpy.ops, "angelo") and hasattr(bpy.ops.angelo, "pbr_import_brushes"):
                bpy.ops.angelo.pbr_import_brushes("INVOKE_DEFAULT")
            return (True, "info", iface_("Choose Photoshop .abr, alpha image, or .zip brush packs."), "")
        if action == "save_brush_preset":
            _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
            pid = brush_library.save_user_preset(
                scene, f"{p.get('brush_preset') or 'Custom'} Copy", p.get("brush_config") or {},
                hardness=float(p.get("brush_hardness", 0.55)), flow=float(p.get("brush_flow", 0.85)),
                opacity=float(p.get("stroke_opacity", 1.0)), locks=p.get("dyn_locks") or (),
                smoothing=float(p.get("smoothing_px", 0.0)),
            )
            card_ctx.push_undo(iface_("Save Brush Preset"))
            return (True, "success", iface_("Saved brush preset '{name}'.", name=pid), "")
        if action == "delete_brush_preset":
            _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
            pid = str(p.get("brush_preset") or "")
            try:
                brush_library.delete_user_preset(scene, pid)
            except (ValueError, KeyError) as exc:
                return (False, "warn", str(exc), "")
            card_ctx.push_undo(iface_("Delete Brush Preset"))
            return (True, "success", iface_("Deleted brush preset '{name}'.", name=pid), "")

        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_MESH), "")
        opacity = float(p.get("opacity", 1.0))
        stroke_opacity = float(p.get("stroke_opacity", opacity))
        brush_flow = float(p.get("brush_flow", 0.85))
        brush_hardness = float(p.get("brush_hardness", 0.55))
        brush_radius = max(0.005, float(p.get("brush_radius", 0.15)))
        mirror_x = bool(p.get("mirror_x", False))
        resolution = max(64, min(8192, int(p.get("resolution", 512))))
        mask_source = str(p.get("mask_source") or "NONE")
        blend_mode = str(p.get("blend_mode") or "MIX")
        stencil = str(p.get("stencil") or "ROUND_SOFT")
        triplanar = bool(p.get("triplanar", False))
        obj["angelo_pbr_brush_radius"] = brush_radius
        obj["angelo_pbr_mirror_x"] = mirror_x
        try:
            if action == "paint_brush":
                if hasattr(bpy.ops, "angelo") and hasattr(bpy.ops.angelo, "pbr_brush_paint"):
                    st = eng.load_pbr_stack(obj)
                    sel_ln = str(p.get("layer_name") or "").strip()
                    if not sel_ln:
                        paint_lays = [l["name"] for l in st["layers"] if str(l.get("layer_type", "")).upper() == "PAINT"]
                        sel_ln = paint_lays[-1] if paint_lays else "Paint_01"
                    bcfg = p.get("brush_config")
                    fg = tuple(float(v) for v in (p.get("fg_color") or (0.85, 0.35, 0.25, 1.0)))
                    bg = tuple(float(v) for v in (p.get("bg_color") or (1.0, 1.0, 1.0, 1.0)))
                    bpy.ops.angelo.pbr_brush_paint(
                        "INVOKE_DEFAULT",
                        layer_name=sel_ln,
                        paint_target=str(p.get("paint_target") or "CHANNELS"),
                        channels=str(p.get("channels") or "ALL"),
                        radius_space=str(p.get("radius_space") or "UV"),
                        brush_radius=brush_radius, brush_hardness=brush_hardness,
                        brush_flow=brush_flow, brush_opacity=stroke_opacity,
                        roughness=float(p.get("roughness", 0.35)),
                        metallic=float(p.get("metallic", 0.0)),
                        height_offset=float(p.get("height_offset", 0.15)),
                        mirror_x=mirror_x, stencil=stencil,
                        brush_preset=str(p.get("brush_preset") or ""),
                        brush_json=json.dumps(bcfg, separators=(",", ":")) if isinstance(bcfg, dict) else "",
                        smoothing_px=float(p.get("smoothing_px", 0.0)),
                        fg_color=fg, bg_color=bg,
                    )
                return (True, "success", rpt_(_MSG_OK, name=obj.name), "")
            if action == "bake_maps":
                eng.bake_support_maps(obj, resolution=resolution)
            elif action in ("add_fill", "add_paint"):
                st = eng.load_pbr_stack(obj)
                if "resolution" not in st:
                    st["resolution"] = resolution
                ltype = "PAINT" if action == "add_paint" else ("PROCEDURAL" if triplanar else "FILL")
                pref = "Paint" if action == "add_paint" else "Fill"
                st["layers"].append({
                    "name": f"{pref}_{len(st['layers']) + 1:02d}", "layer_type": ltype,
                    "triplanar": triplanar, "procedural_pattern": "PERLIN_FBM",
                    "blend_mode": blend_mode, "opacity": opacity, "visible": True, "mask_source": mask_source,
                    "base_color": list(p.get("fg_color") or [0.65, 0.25, 0.25, 1.0]),
                    "roughness": float(p.get("roughness", 0.45)), "metallic": float(p.get("metallic", 0.0)),
                    "height_offset": float(p.get("height_offset", 0.0)),
                })
                eng.save_pbr_stack(obj, st)
                eng.compile_pbr_stack(obj)
            elif action == "apply_smart":
                eng.apply_pbr_paint_layer(ctx, obj, {
                    "kind": "pbr_paint_layer", "target": None,
                    "parameters": {"operation": "APPLY_SMART_MATERIAL", "smart_preset": preset, "resolution": resolution,
                                   "blend_mode": blend_mode, "opacity": opacity, "visible": True, "mask_source": mask_source,
                                   "mask_threshold": 0.52, "mask_invert": False, "base_color": [0.5, 0.5, 0.5, 1.0],
                                   "roughness": 0.5, "metallic": 0.0, "height_offset": 0.0},
                })
            elif action == "compile":
                eng.compile_pbr_stack(obj)
            elif action in {"layer_vis", "layer_up", "layer_down", "layer_remove"}:
                st = eng.load_pbr_stack(obj)
                lays = st["layers"]
                if lays:
                    sel_ln = str(p.get("layer_name") or "").strip()
                    idx = next((i for i, l in enumerate(lays) if l.get("name") == sel_ln), len(lays) - 1)
                    if action == "layer_vis":
                        lays[idx]["visible"] = not bool(lays[idx].get("visible", True))
                    elif action == "layer_remove":
                        lays.pop(idx)
                    elif action == "layer_down" and idx > 0:
                        lays[idx], lays[idx - 1] = lays[idx - 1], lays[idx]
                    elif action == "layer_up" and idx + 1 < len(lays):
                        lays[idx], lays[idx + 1] = lays[idx + 1], lays[idx]
                    eng.save_pbr_stack(obj, st)
                    eng.compile_pbr_stack(obj)
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK, name=obj.name), "")


class ANGELO_OT_pbr_paint_card(bpy.types.Operator):
    """Open the Materials & Paint Studio card"""

    bl_idname = "angelo.pbr_paint_card"
    bl_label = "Materials & Paint"
    bl_description = "Open the Layered 3D PBR Texture Painter and Visual Material Manager card"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _PbrPaintSource(scope)
        card = card_mod.PbrPaintCard(src)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("pbr_paint")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_pbr_import_brushes(bpy.types.Operator):
    """Import Photoshop .abr brush packs, alpha images (.png/.tif/.exr), or .zip packs into Angelo"""

    bl_idname = "angelo.pbr_import_brushes"
    bl_label = "Import Brushes (.abr / Alpha)"
    bl_description = "Import Photoshop .abr brushes or alpha textures into Materials & Paint (and optionally Blender Brush Assets)"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="")
    directory: bpy.props.StringProperty(subtype="DIR_PATH", default="", options={"HIDDEN"})
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    filter_glob: bpy.props.StringProperty(default="*.abr;*.png;*.tif;*.tiff;*.exr;*.zip", options={"HIDDEN"})
    sync_blender_brushes: bpy.props.BoolProperty(
        name="Also create Blender Texture Paint brushes",
        description="Register imported brushes as local Blender Texture Paint brush assets (off by default)",
        default=False,
    )
    sync_sculpt_brushes: bpy.props.BoolProperty(
        name="Also create Blender Sculpt brushes",
        description="Register imported tips as local Blender Sculpt brush assets",
        default=False,
    )

    def invoke(self, context, event):
        # Always open Blender's file browser so the user explicitly chooses files (never auto-executes script filepath).
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        paths = []
        if getattr(self, "files", None) and self.directory:
            for item in self.files:
                if item.name:
                    paths.append(Path(self.directory) / item.name)
        if not paths and self.filepath:
            paths.append(Path(self.filepath))
        if not paths:
            self.report({"WARNING"}, rpt_("Select an .abr, alpha image, .zip pack, or folder first."))
            return {"CANCELLED"}
        modes = []
        if self.sync_blender_brushes:
            modes.append("TEXTURE_PAINT")
        if self.sync_sculpt_brushes:
            modes.append("SCULPT")
        total_tips = total_presets = total_bl = total_warn = 0
        unsup = []
        try:
            for raw_p in paths:
                safe_p = v300_path_guard.require_read_path(str(raw_p), forbid_symlinks=True)
                rep = brush_library.import_brushes_from_path(
                    safe_p, getattr(context, "scene", None),
                    sync_blender_brushes=bool(modes), sync_modes=tuple(modes) or ("TEXTURE_PAINT",),
                )
                total_tips += len(rep["imported_tips"])
                total_presets += len(rep["imported_presets"])
                total_bl += len(rep["blender_brushes"])
                total_warn += len(rep["warnings"])
                for u in rep["unsupported_features"]:
                    if u not in unsup:
                        unsup.append(u)
        except (abr_parser.BrushImportError, RefusalError, OSError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, rpt_("Brush import failed: {reason}", reason=str(exc)))
            return {"CANCELLED"}
        parts = [rpt_("Imported {tips} brush tips and {presets} presets.", tips=total_tips, presets=total_presets)]
        if total_bl:
            parts.append(rpt_("Created {count} Blender brush assets.", count=total_bl))
        if unsup:
            parts.append(rpt_("Unsupported features skipped: {items}.", items=", ".join(unsup[:4])))
        if total_warn:
            parts.append(rpt_("({count} warnings)", count=total_warn))
        self.report({"INFO"}, " ".join(parts))
        card_host.refresh(card_mod.KIND)
        return {"FINISHED"}


@persistent
def _on_pbr_undo_redo(*_args):
    pbr_udim_stream.clear_pbr_stream_caches(keep_geometry=True)


@persistent
def _on_pbr_load_post(*_args):
    pbr_udim_stream.clear_pbr_stream_caches(keep_geometry=False)


CLASSES = (ANGELO_OT_pbr_paint_card, ANGELO_OT_pbr_import_brushes, pbr_brush_tool.ANGELO_OT_pbr_brush_paint)


def _install_cache_handlers():
    for hlist in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if _on_pbr_undo_redo not in hlist:
            hlist.append(_on_pbr_undo_redo)
    if _on_pbr_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_pbr_load_post)


def _remove_cache_handlers():
    for hlist in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        while _on_pbr_undo_redo in hlist:
            hlist.remove(_on_pbr_undo_redo)
    while _on_pbr_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_pbr_load_post)


def register():
    from .studios.weathering import panel as weathering_panel, props as weathering_props
    weathering_props.register()
    weathering_panel.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _install_cache_handlers()
    chat_destinations.register(chat_destinations.Feature(
        "pbr_paint", TITLE, WHY, glyph=GLYPH, order=66,
        operator="angelo.pbr_paint_card", owner="pbr_paint_ui", opens="card",
    ))


def unregister():
    from .studios.weathering import panel as weathering_panel, props as weathering_props
    chat_destinations.unregister("pbr_paint")
    _remove_cache_handlers()
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    weathering_panel.unregister()
    weathering_props.unregister()
