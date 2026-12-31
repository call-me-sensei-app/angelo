# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geodesic Voxel Skinning, Weight Layers & Cached Playback Blender operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    skin_voxel_card as card_mod,
    skin_voxel_ops as sv,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Geodesic Skinning & Playback")
WHY = n_("Solid geodesic voxel skin binding, skin weight layers & cached playback")
GLYPH = "skin_voxel"
_MSG_NO_SEL = n_("Select a mesh object (and armature to bind).")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated geodesic skin weights / playback cache.")
_MSG_ERR = n_("Could not run skinning action: {reason}")
_MSG_TC_FAIL = n_("Twist/corrective action failed.")
_MSG_TC_INSPECT_OK = n_("Inspected {limbs} limbs ({chains} multi-bone chains)")
_MSG_TC_INSPECT_BODY = n_("Twist: {tw}, Correctives: {co}, Over-cap verts: {over}, Recommended N={rec_n}")
_MSG_TC_VAL_PASS = n_("LBS Validation PASS (rest {rest} m)")
_MSG_TC_VAL_WARN = n_("LBS Validation WARN (rest {rest} m)")
_MSG_TC_VAL_BODY = n_("Min radius: {rad}%, Max ring err: {uni}%, Over-cap: {over}")
_MSG_TC_BUILD_OK = n_("Twist chains updated ({count} limbs)")
_MSG_TC_BUILD_WARN = n_("Twist chains updated with warnings ({count} limbs)")
_MSG_TC_BUILD_BODY = n_("Predicted LBS radius retention: {pct}% · {verts} vertices ramped")
_MSG_TC_RAMP_OK = n_("Smoothed twist ramp ({count} limbs)")
_MSG_TC_RAMP_BODY = n_("Updated {verts} vertices across {meshes} meshes")
_MSG_TC_CORR_OK = n_("Built {count} corrective bones")
_MSG_TC_CORR_WARN = n_("Built {count} corrective bones with warnings")
_MSG_TC_CORR_BODY = n_("Carved {verts} vertices from donor bones")
_MSG_TC_BAKE_OK = n_("Baked {frames} frames \u2192 {action}")
_MSG_TC_BAKE_WARN = n_("Baked {frames} frames with fidelity drift")
_MSG_TC_BAKE_BODY = n_("Max drift: {trans} m / {rot}\u00b0")
_MSG_TC_REMOVE_OK = n_("Removed {bones} tagged bones")
_MSG_TC_REMOVE_BODY = n_("Cleaned {meshes} meshes, restored {groups} weight groups")
_MSG_WT_NO_PAIR = n_("Select a weighted source mesh and at least one target mesh.")
_MSG_WT_LOW_COV = n_("Transferred with low direct coverage ({pct}%) — check orientation or Max Distance")
_MSG_WT_EMPTY_MASK = n_("No vertices selected by Transfer Mask; weights left unchanged.")
_MSG_WT_BODY = n_("{direct} direct · {inpainted} inpainted · {ties} lining ties · {bridges} bridges")
_MSG_WT_PAINT = n_("Ready to paint '{group}' in Weight Paint mode.")
_MSG_WT_INSPECT = n_("Inspecting '{group}' in Weight Paint mode.")


def _find_mesh_and_arm(scope):
    sel = card_ctx.scope_selected(scope)
    active = scope.active() if scope else bpy.context.active_object
    if active and active not in sel:
        sel.append(active)
    mesh = next((o for o in sel if o.type == "MESH"), None)
    arm = next((o for o in sel if o.type == "ARMATURE"), None)
    if arm is None and mesh is not None:
        mod = next((m for m in mesh.modifiers if m.type == "ARMATURE" and m.object), None)
        arm = mod.object if mod else None
    return mesh, arm


class _SkinVoxelSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None
        self._wt_swapped = False
        self._wt_pair_key = None

    def swap_transfer(self):
        self._wt_swapped = not self._wt_swapped

    def _resolve_wt_pair(self):
        from .weight_inpaint_transaction import resolve_mode_aware_pair
        sel = [o for o in card_ctx.scope_selected(self.scope) if o.type == "MESH" and o.library is None]
        active = self.scope.active() if self.scope else bpy.context.active_object
        if active is not None and active.type == "MESH" and active.library is None and active not in sel:
            sel.append(active)
        key = frozenset(int(o.session_uid) for o in sel) if sel else None
        if key != self._wt_pair_key:
            self._wt_pair_key = key
            self._wt_swapped = False
        return resolve_mode_aware_pair(self.scope, swapped=self._wt_swapped)

    def snapshot(self):
        _w, scn, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh, arm = _find_mesh_and_arm(self.scope)
        cnt = len(sv._load_skin_layers(mesh)["layers"]) if mesh else 0
        wt_src, wt_tgts = self._resolve_wt_pair()
        tracked = [o for o in (mesh, arm, wt_src, *(wt_tgts[:1])) if o is not None]
        kc = card_keep_clear.view_screen(tracked)
        from .playback_cache_live import playback_cache_status
        st = playback_cache_status()
        span = max(1, int(st["frame_end"]) - int(st["frame_start"]) + 1)
        frac = min(1.0, float(st["cached_count"]) / float(span)) if st["cached_count"] > 0 else 0.0
        t_cnt, c_cnt, chain_cnt, has_act, mesh_cnt = 0, 0, 0, False, 0
        if arm is not None:
            t_cnt = sum(1 for b in arm.data.bones if b.get("angelo_tc_role") == "twist")
            c_cnt = sum(1 for b in arm.data.bones if b.get("angelo_tc_role") == "corrective")
            has_act = bool(arm.animation_data and arm.animation_data.action)
            try:
                from .studios.twist_corrective.hierarchy import discover_limbs, find_skinned_meshes
                limbs_found = discover_limbs(arm, limbs=("ALL",), sides=("BOTH",))
                chain_cnt = sum(1 for e in limbs_found if len(e["existing"].get("bones") or ()) >= 2)
                if scn is not None:
                    mesh_cnt = len(find_skinned_meshes(scn, arm))
            except Exception:
                mesh_cnt = 1 if mesh is not None else 0
        from .weight_inpaint_transaction import has_usable_source_weights, list_eligible_mask_groups
        wt_vgs = list_eligible_mask_groups(wt_tgts, wt_src) if wt_tgts else ()
        wt_src_ok = has_usable_source_weights(wt_src) if wt_src is not None else False
        try:
            from .weight_inpaint_solver import weight_inpaint_native_available
            wt_eigen = bool(weight_inpaint_native_available())
        except Exception:
            wt_eigen = False
        return card_mod.Snapshot(
            mesh.name if mesh else "", arm.name if arm else "", cnt, kc, frac,
            t_cnt, c_cnt, chain_cnt, has_act, mesh_cnt,
            wt_src.name if wt_src else "", wt_tgts[0].name if wt_tgts else "",
            len(wt_tgts), wt_vgs, wt_eigen, wt_src_ok,
        )

    def apply(self, action, voxel_res, host=None, params=None):
        mesh, arm = _find_mesh_and_arm(self.scope)
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        falloff = float(p.get("falloff", 4.0))
        bind_mode = str(p.get("bind_mode") or "GEODESIC_VOXEL")
        max_inf = max(0, min(8, int(p.get("max_influences", 4))))
        cache_step = max(1, min(16, int(p.get("cache_step", 1))))
        bg_cache = bool(p.get("bg_cache", True))
        try:
            if action in ("wt_paint_mask", "wt_inspect_wp"):
                _ws, wt_tgts = self._resolve_wt_pair()
                tgt = wt_tgts[0] if wt_tgts else mesh
                if tgt is None:
                    return (False, "warn", rpt_(_MSG_WT_NO_PAIR), "")
                from .weight_inpaint_transaction import DIAG_INPAINTED_VGROUP
                gname = DIAG_INPAINTED_VGROUP if action == "wt_inspect_wp" else (str(p.get("wt_inpaint_mask") or "").strip() or "InpaintMask")
                vg = tgt.vertex_groups.get(gname) or tgt.vertex_groups.new(name=gname)
                tgt.vertex_groups.active_index = vg.index
                if self.card is not None and action == "wt_paint_mask":
                    self.card.wt_inpaint_mask = gname
                layer = self.scope.view_layer() if self.scope else bpy.context.view_layer
                if layer is not None:
                    layer.objects.active = tgt
                try:
                    bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
                except Exception:
                    pass
                msg = _MSG_WT_INSPECT if action == "wt_inspect_wp" else _MSG_WT_PAINT
                return (True, "info", rpt_(msg, group=gname), "")
            if action == "wt_transfer":
                wt_src, wt_tgts = self._resolve_wt_pair()
                if wt_src is None or not wt_tgts:
                    return (False, "warn", rpt_(_MSG_WT_NO_PAIR), "")
                from .weight_inpaint_blender import run_weight_transfer_blender
                from .weight_inpaint_spec import normalize_transfer_options
                from .weight_inpaint_transaction import record_last_transfer_receipt
                try:
                    use_auto_d = bool(p.get("wt_use_auto_dist", True))
                    md_m = None if use_auto_d else (float(p.get("wt_max_dist_mm", 60.0)) / 1000.0)
                    opts = normalize_transfer_options(
                        inpaint_mode=p.get("wt_inpaint_mode", "POINT"),
                        anatomy_guard=p.get("wt_anatomy_guard", "AUTO"),
                        max_distance=md_m,
                        max_normal_angle=float(p.get("wt_max_angle", 60.0)),
                        transfer_mask=str(p.get("wt_transfer_mask") or ""),
                        invert_transfer_mask=bool(p.get("wt_invert_tmask", False)),
                        inpaint_mask=str(p.get("wt_inpaint_mask") or ""),
                        invert_inpaint_mask=bool(p.get("wt_invert_imask", False)),
                        inpaint_threshold=float(p.get("wt_inpaint_thresh", 0.5)),
                        smooth_strength=float(p.get("wt_smooth", 0.25)),
                        max_influences=max_inf,
                        preserve_rigid_islands=bool(p.get("wt_rigid_islands", True)),
                        bind_armature=str(p.get("wt_bind_armature") or "AUTO"),
                    )
                    res = run_weight_transfer_blender(
                        wt_src, wt_tgts, options=opts,
                        write_diagnostic_vgroup=bool(p.get("wt_write_diag", False)),
                    )
                except (ValueError, OverflowError, RuntimeError) as err:
                    record_last_transfer_receipt({"ok": False, "error": str(err)})
                    return (False, "warn", rpt_(_MSG_ERR, reason=str(err)), "")
                if res.get("all_noop_empty_mask"):
                    return (True, "info", rpt_(_MSG_WT_EMPTY_MASK), "")
                card_ctx.push_undo(iface_("Robust Weight Transfer"))
                tlist = res.get("targets") or ()
                direct = sum(int(t.get("direct_samples", 0)) for t in tlist)
                inpainted = sum(int(t.get("inpainted_verts", 0)) for t in tlist)
                ties = sum(int(t.get("shell_hard_ties", 0)) for t in tlist)
                bridges = sum(int(t.get("shell_soft_bridges", 0)) for t in tlist)
                low_cov = any("low_direct_coverage" in (t.get("warnings") or ()) for t in tlist)
                tot_v = max(1, direct + inpainted)
                if low_cov:
                    return (
                        True, "warn",
                        rpt_(_MSG_WT_LOW_COV, pct=int(round(100.0 * direct / tot_v))),
                        rpt_(_MSG_WT_BODY, direct=direct, inpainted=inpainted, ties=ties, bridges=bridges),
                    )
                return (
                    True, "success",
                    plural_(
                        len(wt_tgts),
                        "Transferred weights from {src} to {count} target",
                        "Transferred weights from {src} to {count} targets",
                        src=wt_src.name, count=len(wt_tgts),
                    ),
                    rpt_(_MSG_WT_BODY, direct=direct, inpainted=inpainted, ties=ties, bridges=bridges),
                )
            if action == "warm_cache":
                sv.apply_playback_cache_manage(ctx, {
                    "kind": "playback_cache_manage", "target": None,
                    "parameters": {"operation": "ENABLE_BACKGROUND" if bg_cache else "ENABLE_AND_WARM",
                                   "step": cache_step, "cache_physics": True},
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            if action.startswith("tc_"):
                if arm is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                from .studios.twist_corrective.hierarchy import find_skinned_meshes
                from .studios.twist_corrective.ops import apply_twist_corrective_ops
                op_map = {
                    "tc_diagnose": "INSPECT",
                    "tc_build_twist": "BUILD_TWIST",
                    "tc_smooth_ramp": "SMOOTH_RAMP",
                    "tc_build_correctives": "BUILD_CORRECTIVES",
                    "tc_validate": "VALIDATE_DEFORM",
                    "tc_bake": "BAKE",
                    "tc_remove": "REMOVE",
                }
                tc_op = op_map[action]
                all_m = find_skinned_meshes(ctx.scene, arm)
                mesh_names = [m.name for m in all_m]
                if mesh is not None and mesh.name not in mesh_names:
                    mesh_names.insert(0, mesh.name)
                tc_params = {
                    "operation": tc_op,
                    "armature": arm.name,
                    "meshes": mesh_names,
                    "limbs": ["ALL"] if tc_op == "INSPECT" else [str(p.get("tc_limb") or "FOREARM")],
                    "twist_mode": str(p.get("tc_mode") or "AUTO"),
                    "basis": str(p.get("tc_basis") or "LINEAR"),
                    "naming": str(p.get("tc_naming") or "AUTO"),
                    "adopt_existing": bool(p.get("tc_adopt_existing", True)),
                    "ring_snap": bool(p.get("tc_ring_snap", False)),
                    "design_twist_deg": float(p.get("tc_design_twist", 80.0)),
                    "twist_count": max(2, min(6, int(p.get("twist_count", 3)))),
                    "presets": [str(p.get("tc_preset") or "FULL_BODY")],
                    "remove_scope": str(p.get("tc_remove_scope") or "ALL"),
                    "strength": float(p.get("corr_strength", 1.0)),
                    "max_influences": max_inf,
                }
                rec = apply_twist_corrective_ops(ctx, {"kind": "twist_corrective_ops", "target": None, "parameters": tc_params})
                # Push an undo step whenever anything changed (success or partial failure)
                if rec.get("scene_changed", False):
                    card_ctx.push_undo(iface_(TITLE))
                if not rec.get("ok"):
                    return (False, "warn", str(rec.get("message") or rec.get("error") or rpt_(_MSG_TC_FAIL)), "")
                meas = rec.get("measured") or {}
                warns = list(rec.get("warnings") or ())
                warn_tail = ("\n" + " · ".join(warns[:2])) if warns else ""
                kind = "warn" if warns else "success"
                summary = f"{tc_op}"
                body = ""
                if tc_op == "INSPECT":
                    limbs_d = meas.get("limbs") or ()
                    chains_n = sum(1 for e in limbs_d if len(e.get("chain_bones") or ()) >= 2)
                    over_n = sum(int(a.get("over_cap_vertices", 0)) for a in (meas.get("influences") or ()))
                    if over_n > 0:
                        kind = "warn"
                    summary = rpt_(_MSG_TC_INSPECT_OK, limbs=len(limbs_d), chains=chains_n)
                    body = rpt_(
                        _MSG_TC_INSPECT_BODY,
                        tw=len(meas.get("tagged_twist_bones") or ()),
                        co=len(meas.get("tagged_corrective_bones") or ()),
                        over=over_n,
                        rec_n=meas.get("recommended_twist_count", 3),
                    ) + warn_tail
                elif tc_op in ("DIAGNOSE", "VALIDATE_DEFORM"):
                    passed = bool(meas.get("ok"))
                    kind = "success" if (passed and not warns) else "warn"
                    tw_r = meas.get("twist_limbs") or ()
                    min_rad = min((float(r.get("min_radius_retention", 1.0)) * 100.0 for r in tw_r), default=100.0)
                    max_uni = max((float(r.get("ring_uniformity", 0.0)) * 100.0 for r in tw_r), default=0.0)
                    over_n = sum(int(a.get("over_cap_vertices", 0)) for a in (meas.get("influences") or ()))
                    summary = rpt_(
                        _MSG_TC_VAL_PASS if passed else _MSG_TC_VAL_WARN,
                        rest=f"{float(meas.get('rest_identity_max_disp_m', 0.0)):.5f}",
                    )
                    body = rpt_(
                        _MSG_TC_VAL_BODY,
                        rad=f"{min_rad:.1f}",
                        uni=f"{max_uni:.2f}",
                        over=over_n,
                    ) + warn_tail
                elif tc_op == "BUILD_TWIST":
                    probes_ok = bool(meas.get("probes_ok", True))
                    if not probes_ok:
                        kind = "warn"
                    limbs_d = meas.get("limbs") or ()
                    verts_n = sum(
                        int(mr.get("vertices_updated", 0))
                        for e in limbs_d for mr in (e.get("meshes") or ())
                    )
                    pct = float(meas.get("predicted_radius_retention", 0.0)) * 100.0
                    summary = rpt_(_MSG_TC_BUILD_OK if kind == "success" else _MSG_TC_BUILD_WARN, count=len(limbs_d))
                    body = rpt_(_MSG_TC_BUILD_BODY, pct=f"{pct:.1f}", verts=verts_n) + warn_tail
                elif tc_op == "SMOOTH_RAMP":
                    limbs_d = meas.get("limbs") or ()
                    verts_n = sum(
                        int(mr.get("vertices_updated", 0))
                        for e in limbs_d for mr in (e.get("meshes") or ())
                    )
                    summary = rpt_(_MSG_TC_RAMP_OK, count=len(limbs_d))
                    body = rpt_(_MSG_TC_RAMP_BODY, verts=verts_n, meshes=len(mesh_names)) + warn_tail
                elif tc_op == "BUILD_CORRECTIVES":
                    probes_ok = bool(meas.get("probes_ok", True))
                    if not probes_ok:
                        kind = "warn"
                    corrs = meas.get("correctives") or ()
                    carved_n = sum(int(c.get("carved_vertices", 0)) for c in corrs)
                    summary = rpt_(_MSG_TC_CORR_OK if kind == "success" else _MSG_TC_CORR_WARN, count=meas.get("count", len(corrs)))
                    body = rpt_(_MSG_TC_CORR_BODY, verts=carved_n) + warn_tail
                elif tc_op == "BAKE":
                    fid_ok = bool(meas.get("fidelity_ok", True))
                    if not fid_ok:
                        kind = "warn"
                    summary = rpt_(
                        _MSG_TC_BAKE_OK if fid_ok else _MSG_TC_BAKE_WARN,
                        frames=meas.get("frames_baked", 0),
                        action=meas.get("action", ""),
                    )
                    body = rpt_(
                        _MSG_TC_BAKE_BODY,
                        trans=f"{float(meas.get('max_fidelity_error_m', 0.0)):.5f}",
                        rot=f"{float(meas.get('max_rotation_error_deg', 0.0)):.2f}",
                    ) + warn_tail
                elif tc_op == "REMOVE":
                    summary = rpt_(_MSG_TC_REMOVE_OK, bones=len(meas.get("removed_bones") or ()))
                    body = rpt_(
                        _MSG_TC_REMOVE_BODY,
                        meshes=len(meas.get("meshes_cleaned") or ()),
                        groups=meas.get("restored_groups", 0),
                    ) + warn_tail
                return (True, kind, summary, body)
            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
            if action == "voxel_bind":
                if arm is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                sv.apply_skin_voxel_bind(ctx, mesh, {
                    "kind": "skin_voxel_bind", "target": None,
                    "parameters": {"armature": arm.name, "voxel_resolution": int(voxel_res),
                                   "falloff": falloff, "max_influences": max_inf, "bind_mode": bind_mode,
                                   "add_armature_modifier": True},
                })
            elif action == "init_bake":
                sv.apply_skin_weight_layer(ctx, mesh, {
                    "kind": "skin_weight_layer", "target": None,
                    "parameters": {"operation": "INIT_BASE", "weight_value": 0.5},
                })
            elif action == "mirror_x":
                sv.apply_skin_weight_layer(ctx, mesh, {
                    "kind": "skin_weight_layer", "target": None,
                    "parameters": {"operation": "MIRROR_X", "weight_value": 0.5},
                })
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_skin_voxel_card(bpy.types.Operator):
    """Open the Geodesic Skinning & Playback card"""

    bl_idname = "angelo.skin_voxel_card"
    bl_label = "Geodesic Skinning & Playback"
    bl_description = "Open the Geodesic Skinning and Playback card"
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
        src = _SkinVoxelSource(scope)
        card = card_mod.SkinVoxelCard(src)
        if self.target_tab:
            card.select_target_tab(self.target_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_skin_voxel_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "skin_voxel", TITLE, WHY, glyph=GLYPH, order=64,
        operator="angelo.skin_voxel_card", owner="skin_voxel_ui", opens="card",
        keywords=("skin", "voxel", "weights", "weight transfer", "copy weights", "inpaint", "harmonic", "twist", "corrective", "cache", "ウェイト転送", "权重传递", "웨이트 전송"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("skin_voxel")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
