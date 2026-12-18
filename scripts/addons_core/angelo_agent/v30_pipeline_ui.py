# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OpenUSD Stage, Batch Pipeline, Engine Assets, Heavy Proxy & Deep EXR Blender operators."""

from pathlib import Path

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    engine_asset_ops as eng_ops,
    perf_deep_exr_ops as perf,
    scene_checkpoint_ops as ckpt_ops,
    studio_command_palette as pal,
    usd_stage_ops as usd_ops,
    v260_card_ctx as card_ctx,
    v30_pipeline_card as card_mod,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_
from .v300_path_guard import safe_filename

TITLE = n_("Pipeline, USD & Deep EXR")
WHY = n_("OpenUSD layers, batch flows, engine assets, heavy-scene proxies & Deep EXR exchange")
GLYPH = "v30_pipeline"
_MSG_NO_SEL = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated scene proxy / sparse undo state.")
_MSG_EXR_OK = n_("Exported Deep EXR ({frames} frames) to {folder}.")
_MSG_BRIDGE_OK = n_("Exported {engine} bridge for '{name}' to {folder}.")
_MSG_CKPT_SAVE = n_("Saved scene checkpoint '{name}'.")
_MSG_CKPT_RESTORE = n_("Restored scene checkpoint '{name}'.")
_MSG_NO_CKPT = n_("Save a sparse undo checkpoint first.")
_MSG_ERR = n_("Could not run pipeline action: {reason}")


class _V30PipelineSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        cnt = sum(1 for o in scene.objects if o.type == "MESH") if scene else 0
        kc = card_keep_clear.view_screen([mesh] if mesh is not None else [])
        out_dir = pal.resolve_project_output_dir("Exports/Pipeline")
        return card_mod.Snapshot(mesh.name if mesh else "", cnt, kc, out_dir)

    def apply(self, action, engine, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        poly_thr = max(100, int(p.get("poly_thresh", 1000)))
        deep_slices = max(2, min(16, int(p.get("deep_slices", 4))))
        exr_span = max(1, min(24, int(p.get("exr_frames", 1))))
        usd_inplace = bool(p.get("usd_inplace", False))
        custom_out = str(p.get("output_dir") or "").strip()
        ckpt_name = str(p.get("checkpoint_name") or "Checkpoint_01").strip() or "Checkpoint_01"
        mesh = card_ctx.scope_active_mesh(self.scope)
        if action in {"save_ckpt", "restore_ckpt"}:
            try:
                ckpt_ops.apply_scene_checkpoint(ctx, {
                    "kind": "scene_checkpoint", "target": None,
                    "parameters": {
                        "operation": "SAVE" if action == "save_ckpt" else "RESTORE",
                        "checkpoint_name": ckpt_name, "compare_to": None,
                    },
                })
            except RefusalError as exc:
                return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
            card_ctx.push_undo(iface_(TITLE))
            msg = _MSG_CKPT_SAVE if action == "save_ckpt" else _MSG_CKPT_RESTORE
            return (True, "success", rpt_(msg, name=ckpt_name), "")
        if action == "deep_exr":
            out_dir = pal.resolve_project_output_dir("Exports/Pipeline/DeepEXR", custom_path=custom_out)
            cur_f = int(ctx.scene.frame_current)
            try:
                perf.apply_deep_exr_exchange(ctx, {
                    "kind": "deep_exr_exchange", "target": None,
                    "parameters": {
                        "operation": "EXPORT_DEEP_AND_COMP", "output_dir": out_dir,
                        "frame_start": cur_f, "frame_end": cur_f + exr_span - 1,
                        "width": 128, "height": 72, "depth_slices": deep_slices, "include_null_objects": [],
                    },
                })
            except RefusalError as exc:
                return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
            card_ctx.push_undo(iface_(TITLE))
            return (True, "success", rpt_(_MSG_EXR_OK, frames=exr_span, folder=out_dir), "")
        if action == "export_engine":
            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
            out_dir = pal.resolve_project_output_dir(f"Exports/Pipeline/Engine_{safe_filename(mesh.name)}", custom_path=custom_out)
            try:
                eng_ops.apply_engine_asset_link(ctx, {
                    "kind": "engine_asset_link", "target": None,
                    "parameters": {
                        "operation": "EXPORT_ASSET_BRIDGE", "target_object": mesh.name,
                        "modifier_name": None, "target_engine": engine,
                        "output_dir": out_dir, "stream_glb": True,
                    },
                })
                if usd_inplace:
                    usd_path = Path(out_dir) / f"{safe_filename(mesh.name)}_stage.usda"
                    prim_nm = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in mesh.name) or "Asset"
                    if not prim_nm[0].isalpha():
                        prim_nm = f"A_{prim_nm}"
                    prim_path = f"/World/{prim_nm}"
                    if not usd_path.is_file():
                        usd_ops.apply_usd_stage_edit(ctx, {
                            "kind": "usd_stage_edit", "target": None,
                            "parameters": {"operation": "CREATE_STAGE", "stage_path": str(usd_path), "prim_path": prim_path},
                        })
                    usd_ops.apply_usd_stage_edit(ctx, {
                        "kind": "usd_stage_edit", "target": None,
                        "parameters": {"operation": "SYNC_INPLACE", "stage_path": str(usd_path), "prim_path": prim_path},
                    })
            except RefusalError as exc:
                return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
            return (True, "success", rpt_(_MSG_BRIDGE_OK, engine=engine, name=mesh.name, folder=out_dir), "")
        if action == "proxy_opt":
            perf.apply_heavy_scene_perf(ctx, {
                "kind": "heavy_scene_perf", "target": None,
                "parameters": {
                    "operation": "PROXY_OPTIMIZE", "poly_threshold": poly_thr,
                    "active_object": mesh.name if mesh else None, "target_object": None,
                },
            })
            card_ctx.push_undo(iface_(TITLE))
            return (True, "success", rpt_(_MSG_OK), "")
        if action == "restore_full":
            perf.apply_heavy_scene_perf(ctx, {
                "kind": "heavy_scene_perf", "target": None,
                "parameters": {
                    "operation": "RESTORE_FULL", "poly_threshold": poly_thr,
                    "active_object": None, "target_object": None,
                },
            })
            card_ctx.push_undo(iface_(TITLE))
            return (True, "success", rpt_(_MSG_OK), "")
        if mesh is None:
            return (False, "warn", rpt_(_MSG_NO_SEL), "")
        op = "INCREMENTAL_UNDO_SAVE" if action == "undo_save" else "INCREMENTAL_UNDO_REVERT"
        try:
            perf.apply_heavy_scene_perf(ctx, {
                "kind": "heavy_scene_perf", "target": None,
                "parameters": {
                    "operation": op, "poly_threshold": poly_thr,
                    "active_object": None, "target_object": mesh.name,
                },
            })
        except RefusalError:
            return (False, "warn", rpt_(_MSG_NO_CKPT), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_v30_pipeline_card(bpy.types.Operator):
    """Open the Pipeline, USD & Deep EXR card"""

    bl_idname = "angelo.v30_pipeline_card"
    bl_label = "Pipeline, USD & Deep EXR"
    bl_description = "Open the Pipeline, USD, and Deep EXR card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _V30PipelineSource(scope)
        card = card_mod.V30PipelineCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_v30_pipeline_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "v30_pipeline", TITLE, WHY, glyph=GLYPH, order=66,
        operator="angelo.v30_pipeline_card", owner="v30_pipeline_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("v30_pipeline")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
