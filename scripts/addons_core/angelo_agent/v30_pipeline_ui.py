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
_MSG_NO_SPLAT = n_("Select or import a 3DGS PointCloud first.")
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

    @staticmethod
    def _has_splat_attrs(obj):
        data = getattr(obj, "data", None)
        attrs = getattr(data, "attributes", None)
        return bool(attrs is not None and ("radiance:base" in attrs or "f_dc_0" in attrs))

    def _resolve_splat(self, scene):
        if scene is None:
            return None
        act = self.scope.active() if self.scope else getattr(bpy.context, "active_object", None)
        if act is not None and act.name in scene.objects:
            if act.type == "POINTCLOUD":
                return act
            if act.type == "MESH" and self._has_splat_attrs(act):
                return act
        pcs = [o for o in scene.objects if o.type == "POINTCLOUD"]
        for pc in pcs:
            if self._has_splat_attrs(pc):
                return pc
        return pcs[0] if pcs else None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        splat = self._resolve_splat(scene)
        cnt = sum(1 for o in scene.objects if o.type == "MESH") if scene else 0
        tracked = [o for o in (mesh, splat) if o is not None]
        kc = card_keep_clear.view_screen(tracked)
        out_dir = pal.resolve_project_output_dir("Exports/Pipeline")
        ocio_view = ""
        color_issues = 0
        if scene is not None:
            try:
                from .studios.vfx_shot.ops import _audit_scene_color
                rep = _audit_scene_color(scene)
                ocio_view = str((rep.get("ocio_view") or {}).get("view_transform") or "")
                color_issues = int(rep.get("issue_count", 0))
            except Exception:
                pass
        return card_mod.Snapshot(
            mesh_name=mesh.name if mesh else "",
            scene_meshes=cnt,
            keep_clear=kc,
            default_output_dir=out_dir,
            splat_name=splat.name if splat else "",
            vfx_ocio_view=ocio_view,
            vfx_color_issues=color_issues,
        )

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
        if action in {
            "vfx_audit_color", "vfx_fix_color", "vfx_fix_exr", "vfx_set_ocio",
            "vfx_setup_proj", "vfx_bake_proj", "vfx_gsplat_proxy", "vfx_export_cam",
        }:
            from .studios.vfx_shot.ops import apply_vfx_shot_ops

            op_map = {
                "vfx_audit_color": ("AUDIT_COLOR", {}, iface_("Completed OCIO / ACES color pipeline audit.")),
                "vfx_fix_color": ("FIX_COLOR", {"fix_exr_output": False}, iface_("Fixed non-color data textures.")),
                "vfx_fix_exr": ("FIX_COLOR", {"fix_exr_output": True}, iface_("Configured Multi-Layer OpenEXR output & data textures.")),
                "vfx_set_ocio": ("SET_OCIO_PROFILE", {"ocio_profile": p.get("vfx_ocio_profile", "ACES_2_0")}, iface_("Applied VFX OCIO view transform.")),
                "vfx_setup_proj": ("SETUP_PROJECTION", {"target_object": mesh.name if mesh else None}, iface_("Created 2.5D feathered camera projection setup.")),
                "vfx_bake_proj": ("BAKE_PROJECTION", {"target_object": mesh.name if mesh else None, "output_dir": custom_out or None}, iface_("Baked 2.5D projection texture to float32 EXR.")),
                "vfx_gsplat_proxy": ("SETUP_GSPLAT_SET_EXT", {}, iface_("Created 3DGS shadow-catcher set extension proxy.")),
                "vfx_export_cam": ("EXPORT_VFX_CAMERA", {"exchange_target": p.get("vfx_exchange_target", "NUKE"), "output_dir": custom_out or None}, iface_("Exported verified VFX camera exchange files.")),
            }
            vfx_op, extra, ok_msg = op_map[action]
            try:
                rec = apply_vfx_shot_ops(ctx, {"kind": "vfx_shot_ops", "target": None, "parameters": {"operation": vfx_op, **extra}})
            except (RefusalError, ValueError, OSError, PermissionError) as exc:
                return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            if rec.get("scene_changed"):
                card_ctx.push_undo(iface_(TITLE))
            detail = ""
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            if vfx_op == "AUDIT_COLOR":
                detail = iface_("Issues: {issues} · Audited: {audited}", issues=m.get("issue_count", 0), audited=m.get("audited_images", 0))
            elif vfx_op == "SET_OCIO_PROFILE":
                detail = str(m.get("applied_view_transform") or "")
            elif vfx_op == "EXPORT_VFX_CAMERA":
                wf_dict = m.get("written_files") or {}
                detail = ", ".join(sorted(wf_dict.keys()))
            elif vfx_op == "BAKE_PROJECTION":
                detail = str(m.get("output_path") or "")
            elif warns:
                detail = str(warns[0])
            kind = "warn" if warns else "success"
            return (True, kind, ok_msg, detail)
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
        if action in {"gs_clean", "gs_calibrate", "gs_catcher", "gs_commit"}:
            splat = self._resolve_splat(ctx.scene)
            if splat is None:
                return (False, "warn", rpt_(_MSG_NO_SPLAT), "")
            from .studios.gsplat_studio.ops import apply_gsplat_studio_ops

            op_map = {
                "gs_clean": {"operation": "CLEAN", "target_object": splat.name},
                "gs_calibrate": {"operation": "CALIBRATE_COLOR", "target_object": splat.name, "color_mode": "CAPTURE_FAITHFUL"},
                "gs_catcher": {"operation": "BUILD_SHADOW_CATCHER", "target_object": splat.name},
                "gs_commit": {"operation": "COMMIT", "target_object": splat.name},
            }
            rec = apply_gsplat_studio_ops(ctx, {"kind": "gsplat_studio_ops", "target": None, "parameters": op_map[action]})
            if not rec.get("ok"):
                return (False, "warn", str(rec.get("message") or rec.get("error") or action), "")
            if rec.get("scene_changed"):
                card_ctx.push_undo(iface_(TITLE))
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            warn_txt = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
            if action == "gs_clean":
                title = iface_("3DGS Clean: flagged {removed} / {total} floaters on '{name}'.", removed=int(m.get("masked", 0)), total=int(m.get("splats_before", 0)), name=splat.name)
            elif action == "gs_calibrate":
                title = iface_("3DGS Color: calibrated '{name}' ({mode}).", name=splat.name, mode=str(m.get("color_mode") or "CAPTURE_FAITHFUL"))
            elif action == "gs_catcher":
                title = iface_("3DGS Catcher: built '{catcher}'.", catcher=str(m.get("catcher_name") or "Angelo_GSplat_Catcher"))
            else:
                title = iface_("3DGS Commit: kept {kept} splats (removed {deleted}) on '{name}'.", kept=int(m.get("splats_remaining", 0)), deleted=int(m.get("removed", 0)), name=splat.name)
            return (True, ("warn" if warn_txt else "success"), title, warn_txt)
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
    """Open the Pipeline, USD & VFX card"""

    bl_idname = "angelo.v30_pipeline_card"
    bl_label = "Pipeline, USD & VFX"
    bl_description = "Open the Pipeline, USD, VFX Color/Projection, and Deep EXR card"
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
        src = _V30PipelineSource(scope)
        card = card_mod.V30PipelineCard(src)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("v30_pipeline")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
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
