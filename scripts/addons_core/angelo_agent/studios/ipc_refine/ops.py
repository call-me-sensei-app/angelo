# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-pass adaptive Exact IPC cloth refinement orchestrator, standalone REFINE_SHELLS & RESTORE_COARSE_MESH."""

import json
import time

import numpy as np

from .anim_backup import restore_sim_shape_keys, rollback_failed_transfer, snapshot_sim_shape_keys
from .backup import (
    _mesh_digest, capture_coarse_backup, restore_angelo_props, restore_coarse_mesh,
    snapshot_angelo_props, snapshot_coarse_backup_blob,
)
from .ops_helpers import (
    _abort_deferred_air_commits, _commit_deferred_air_commits, _extract_evaluated_collider_tris,
    _extract_sim_crossings, _extract_solved_frames_local, _extract_solved_frames_world,
    _extract_world_tris_and_verts, _get_sk_action_ref, _local_from_world, _read_seam_pairs,
    _restore_local_start_pose, _restore_loose_edges_in_place, _snapshot_loose_edges,
    _supports_kwarg, _triangulated_face_count, _update_target_sim_meta, _validate_existing_refine_state,
)
from .spec import (
    COARSE_BACKUP_PROP, DEFAULT_MAX_INCREASE, MAX_MAX_INCREASE, MAX_REFINE_PASSES, MIN_MAX_INCREASE,
    REFINE_META_PROP, compute_ipc_min_edge_length_m, compute_pass_tri_budget,
)
from .subdivision import compute_fold_indicators, subdivide_conforming_red_green
from .transfer import apply_refined_mesh_with_transfer, preflight_refine_target


def resolve_refine_thickness_mm(obj, *, fabric_preset=None, explicit_thickness_mm=None):
    """Resolve actual IPC fabric thickness in mm from material config (never blind 0.5 mm)."""
    if explicit_thickness_mm is not None:
        return max(0.05, float(explicit_thickness_mm))
    from ...cloth_fabric_settings import resolve_garment_fabric
    from ...ipc_physics_materials import MEASURED_IPC_FABRICS, resolve_ipc_fabric
    req_u = str(fabric_preset or "").strip().upper()
    if req_u in MEASURED_IPC_FABRICS:
        fab = resolve_ipc_fabric(req_u)
    else:
        fkey, tuning = resolve_garment_fabric(obj, fabric_preset, fallback="COTTON_POPLIN")
        fab = resolve_ipc_fabric(fkey, overrides=tuning)
    t_m = float(fab.get("thickness", 0.0005))
    return round(t_m * 1000.0, 4) if t_m > 1e-6 else 0.5


def _finalize_early_termination_bake(
    obj, scene, req_bake, sim_runner, run_start_local, coupled_start_locals, kw, final_res,
    *, orig_had_sk=None, orig_sim_rest=None, orig_sim_snaps=None, orig_action_refs=None,
    deferred_air_commits=None,
):
    """Honor the caller's requested bake_mode, remove_loose_edges, artist Actions & deferred airflow commits across ALL targets."""
    from ...deformable_solver_helpers import bake_sim_frames_to_object
    from ...garment_sewing_helpers import remove_loose_edges_from_object
    from ...deformable_solver_spec import DEFORMABLE_REST_SK
    from .seam_transfer import merge_non_sim_fcurves
    req_u = str(req_bake or "APPLY_FRAME").upper()
    coupled = [
        o for o in (kw.get("coupled_targets") or ())
        if o is not None and o != obj and getattr(o, "type", "") == "MESH" and o.data is not None
    ]
    all_targets = [obj] + coupled
    n_f = int(kw.get("frames", 12) or 12)
    had_sk_map, rest_map, snap_map, act_map = orig_had_sk or {}, orig_sim_rest or {}, orig_sim_snaps or {}, orig_action_refs or {}
    want_rm_loose = bool(kw.get("remove_loose_edges", False)) and str(kw.get("role") or "CLOTH").upper() == "CLOTH"
    if req_u == "SHAPE_KEYS":
        out = dict(final_res) if isinstance(final_res, dict) else {}
        loose_rm = 0
        for t_obj in all_targets:
            merge_non_sim_fcurves(getattr(t_obj.data, "shape_keys", None), act_map.get(t_obj.name))
            if want_rm_loose:
                loose_rm += remove_loose_edges_from_object(t_obj, loose_edge_filter=kw.get("loose_edge_filter", "TAGGED_FIRST"))
        if want_rm_loose:
            out["loose_edges_removed"] = int(out.get("loose_edges_removed", 0)) + int(loose_rm)
            for t_obj in all_targets:
                _update_target_sim_meta(t_obj, loose_removed=loose_rm)
        return out
    if req_u == "MODIFIER_CACHE" or (req_u == "APPLY_FRAME" and n_f > 1):
        _abort_deferred_air_commits(deferred_air_commits)
        _restore_local_start_pose(
            obj, run_start_local, remove_all_sk_if_new=not had_sk_map.get(obj.name, True),
            orig_sim_rest_co=rest_map.get(obj.name), orig_sim_snap=snap_map.get(obj.name), orig_action_ref=act_map.get(obj.name),
        )
        for co in coupled:
            if co.name in coupled_start_locals:
                _restore_local_start_pose(
                    co, coupled_start_locals[co.name], remove_all_sk_if_new=not had_sk_map.get(co.name, True),
                    orig_sim_rest_co=rest_map.get(co.name), orig_sim_snap=snap_map.get(co.name), orig_action_ref=act_map.get(co.name),
                )
        mk = dict(kw)
        mk["bake_mode"] = req_u
        if deferred_air_commits is not None:
            if _supports_kwarg(sim_runner, "publish_airflow_cache"):
                mk["publish_airflow_cache"] = False
            if _supports_kwarg(sim_runner, "_deferred_airflow_commits"):
                mk["_deferred_airflow_commits"] = deferred_air_commits
        res_re = sim_runner(obj, scene, **mk)
        _certify_pass(res_re, "adaptive_refine early_finalize")
        return res_re

    out = dict(final_res) if isinstance(final_res, dict) else {}
    loose_rm = 0
    for idx, t_obj in enumerate(all_targets):
        solved_local = _extract_solved_frames_local(t_obj)
        if t_obj.data.shape_keys is not None:
            if not had_sk_map.get(t_obj.name, True):
                for kb in list(t_obj.data.shape_keys.key_blocks)[::-1]:
                    t_obj.shape_key_remove(kb)
            else:
                if DEFORMABLE_REST_SK in t_obj.data.shape_keys.key_blocks and rest_map.get(t_obj.name) is not None:
                    t_obj.data.shape_keys.key_blocks[DEFORMABLE_REST_SK].data.foreach_set("co", rest_map[t_obj.name])
                restore_sim_shape_keys(t_obj, snap_map.get(t_obj.name) or {"keys": [], "sk_anim": None}, orig_action_ref=act_map.get(t_obj.name))
        bake_u, cpath_out, sk_written = bake_sim_frames_to_object(
            t_obj, scene, solved_local, bake_mode=req_u,
            cache_dir=kw.get("cache_dir"), track_id=kw.get("track_id"), start_frame=kw.get("start_frame"),
        )
        if want_rm_loose and bake_u in ("APPLY_FRAME", "SHAPE_KEYS"):
            loose_rm += remove_loose_edges_from_object(t_obj, loose_edge_filter=kw.get("loose_edge_filter", "TAGGED_FIRST"))
        _update_target_sim_meta(t_obj, bake_u=bake_u, cpath_out=cpath_out, sk_written=sk_written)
        if idx == 0:
            out["bake_mode"], out["bake_mode_effective"], out["shape_keys_written"] = bake_u, bake_u, int(sk_written)
            if cpath_out: out["cache_path"] = cpath_out
    if want_rm_loose:
        out["loose_edges_removed"] = int(out.get("loose_edges_removed", 0)) + int(loose_rm)
        for t_obj in all_targets:
            _update_target_sim_meta(t_obj, loose_removed=loose_rm)
    return out


def _certify_pass(sim_res, context_label):
    """Enforce mandatory Exact IPC pass certification before subdivision, baking, or cache publish."""
    from ...ipc_physics_ops import IpcPhysicsError, require_certified_ipc_pass
    if not isinstance(sim_res, dict):
        raise IpcPhysicsError(f"{context_label}: missing IPC simulation receipt")
    if str(sim_res.get("solver_mode") or "").upper() not in ("", "IPC_EXACT"):
        raise IpcPhysicsError(f"{context_label}: non-IPC fallback solver {sim_res.get('solver_mode')!r} refused")
    require_certified_ipc_pass(sim_res, strict_crossings=True, context_label=context_label)


def refine_shells_from_animation(
    obj, *, max_increase=DEFAULT_MAX_INCREASE, thickness_mm=None, fabric_preset=None,
    contact_gap_mm=1.0, frames_pos=None, capture_backup=True, colliders=None, pin_groups=None,
):
    """Refine ``obj`` once along high-fold regions from solved animation frames without re-running."""
    pre = preflight_refine_target(obj)
    _validate_existing_refine_state(obj)
    eff_thick = resolve_refine_thickness_mm(obj, fabric_preset=fabric_preset, explicit_thickness_mm=thickness_mm)

    vw, tris = _extract_world_tris_and_verts(obj)
    from ..tailor.dressing import resolve_flat_rest_world
    flat_rest = resolve_flat_rest_world(obj)
    rest_w = flat_rest if (flat_rest is not None and len(flat_rest) == len(vw)) else vw
    f_pos = list(frames_pos) if frames_pos else _extract_solved_frames_world(obj)
    sp = _read_seam_pairs(obj)
    indicators = compute_fold_indicators(f_pos, tris, rest_verts=rest_w, seam_pairs=sp)

    cap = compute_pass_tri_budget(pre["tris"], max_increase, 1, 2)
    l_min = compute_ipc_min_edge_length_m(thickness_mm=eff_thick, contact_gap_mm=contact_gap_mm)
    eff_clear = max(0.0005, (eff_thick + float(contact_gap_mm)) * 0.001)
    lfw = _local_from_world(obj)
    col_tris = _extract_evaluated_collider_tris(colliders)
    sub = subdivide_conforming_red_green(
        vw, tris, indicators, rest_verts=rest_w, max_tris=cap, min_edge_len_m=l_min,
        seam_pairs=sp, clearance_m=eff_clear, collider_tris_world=col_tris, local_from_world=lfw,
    )
    if not sub["refined"]:
        return {
            "object": obj.name, "refined": False, "reason": sub["reason"], "orig_tris": pre["tris"],
            "new_tris": pre["tris"], "edges_split": 0, "skipped_min_edge": sub["skipped_min_edge"],
            "skipped_clearance": sub.get("skipped_clearance", 0), "min_edge_len_mm": round(l_min * 1000.0, 3),
        }
    from ..tailor.finished_view import rebuild_finished_view_after_refine, suspend_finished_view_for_refine
    had_backup = (COARSE_BACKUP_PROP in obj.data)
    orig_backup = obj.data[COARSE_BACKUP_PROP] if had_backup else None
    orig_rmeta = obj.data[REFINE_META_PROP] if (REFINE_META_PROP in obj.data) else None
    orig_act_ref, orig_props, pre_blob = _get_sk_action_ref(obj), snapshot_angelo_props(obj.data), snapshot_coarse_backup_blob(obj)
    fv_saved = suspend_finished_view_for_refine(obj)
    try:
        if capture_backup and not had_backup: capture_coarse_backup(obj, precomputed_blob=pre_blob)
        tr_meta = apply_refined_mesh_with_transfer(obj, sub, local_from_world=lfw, pin_groups=pin_groups, pre_suspended_fv=fv_saved)
    except Exception:
        rollback_failed_transfer(
            obj, pre_blob, orig_backup, orig_rmeta, restore_fn=restore_coarse_mesh,
            orig_action_ref=orig_act_ref, orig_angelo_props=orig_props,
        )
        if fv_saved: rebuild_finished_view_after_refine(obj, fv_saved)
        raise
    return {
        "object": obj.name, "refined": True, "orig_verts": sub["orig_verts"], "new_verts": sub["new_verts"],
        "orig_tris": sub["orig_tris"], "new_tris": sub["new_tris"], "edges_split": sub["edges_split"],
        "skipped_min_edge": sub["skipped_min_edge"], "skipped_clearance": sub.get("skipped_clearance", 0),
        "min_edge_len_mm": round(l_min * 1000.0, 3), "post_refine_digest": tr_meta["post_refine_digest"],
    }


def run_multipass_ipc_refinement(
    obj, scene, *, passes=2, max_increase=DEFAULT_MAX_INCREASE, thickness_mm=None,
    fabric_preset=None, contact_gap_mm=1.0, sim_runner=None, sim_kwargs=None, external_deferred_air_commits=None,
):
    """Execute P-pass adaptive Exact IPC refinement with reversible coarse backup & per-pass receipts."""
    t0 = time.perf_counter()
    p_cnt = max(1, min(MAX_REFINE_PASSES, int(passes)))
    m_inc = max(MIN_MAX_INCREASE, min(MAX_MAX_INCREASE, float(max_increase)))
    pre = preflight_refine_target(obj)
    _validate_existing_refine_state(obj)
    t_initial = int(pre["tris"])
    kw = dict(sim_kwargs or {})
    req_bake = str(kw.get("bake_mode") or "APPLY_FRAME").upper()
    if kw.get("start_frame") is None:
        orig_f = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
        n_f = int(kw.get("frames", 12) or 12)
        kw["start_frame"] = int(getattr(scene, "frame_start", orig_f)) if (scene is not None and req_bake in ("SHAPE_KEYS", "POINT_CACHE_PC2", "MODIFIER_CACHE") and n_f > 1) else orig_f
    eff_thick = resolve_refine_thickness_mm(obj, fabric_preset=fabric_preset or kw.get("fabric_preset"), explicit_thickness_mm=thickness_mm)
    l_min = compute_ipc_min_edge_length_m(thickness_mm=eff_thick, contact_gap_mm=contact_gap_mm)
    eff_clear = max(0.0005, (eff_thick + float(contact_gap_mm)) * 0.001)
    if _supports_kwarg(sim_runner, "contact_gap_mm") and "contact_gap_mm" not in kw:
        kw["contact_gap_mm"] = float(contact_gap_mm)
    explicit_pins = kw.get("pin_groups") or ([kw["pin_group"]] if kw.get("pin_group") else None)
    n_v_init = len(obj.data.vertices)
    init_buf = np.empty(n_v_init * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", init_buf)
    from ...deformable_solver_spec import DEFORMABLE_REST_SK
    from ..tailor.finished_view import rebuild_finished_view_after_refine, suspend_finished_view_for_refine

    def _snap_sk_state(t_o):
        sks_o = t_o.data.shape_keys
        if sks_o is None:
            return False, None, {"had_sk": False, "keys": [], "sk_anim": None}
        rest_co = None
        if DEFORMABLE_REST_SK in sks_o.key_blocks:
            rb = np.empty(len(t_o.data.vertices) * 3, dtype=np.float32)
            sks_o.key_blocks[DEFORMABLE_REST_SK].data.foreach_get("co", rb)
            rest_co = rb
        return True, rest_co, snapshot_sim_shape_keys(t_o)

    # Immutable pre-operation entry snapshot (NEVER mutated across passes so failure on Pass 2..P rolls back atomically!).
    entry_start_local = init_buf.reshape(n_v_init, 3).astype(np.float64)
    h0, r0, s0 = _snap_sk_state(obj)
    entry_had_sk, entry_sim_rest, entry_sim_snaps = {obj.name: h0}, {obj.name: r0}, {obj.name: s0}
    entry_action_refs = {obj.name: _get_sk_action_ref(obj)}
    entry_angelo_props = {obj.name: snapshot_angelo_props(obj.data)}
    coupled_objs, coupled_start_locals = [], {}
    coupled_valid_rmeta, coupled_blobs = set(), {}
    entry_topo = {obj.name: (len(obj.data.vertices), len(obj.data.edges), len(obj.data.polygons))}
    entry_loose = {obj.name: _snapshot_loose_edges(obj)}
    for co in (kw.get("coupled_targets") or ()):
        if co is not None and co != obj and getattr(co, "type", "") == "MESH" and co.data is not None and co.data.vertices:
            coupled_objs.append(co)
            cbuf = np.empty(len(co.data.vertices) * 3, dtype=np.float32)
            co.data.vertices.foreach_get("co", cbuf)
            coupled_start_locals[co.name] = cbuf.reshape(-1, 3).astype(np.float64)
            hc, rc, sc = _snap_sk_state(co)
            entry_had_sk[co.name], entry_sim_rest[co.name], entry_sim_snaps[co.name] = hc, rc, sc
            entry_action_refs[co.name] = _get_sk_action_ref(co)
            entry_angelo_props[co.name] = snapshot_angelo_props(co.data)
            entry_topo[co.name] = (len(co.data.vertices), len(co.data.edges), len(co.data.polygons))
            entry_loose[co.name] = _snapshot_loose_edges(co)
            coupled_blobs[co.name] = (snapshot_coarse_backup_blob(co), co.data.get(COARSE_BACKUP_PROP), co.data.get(REFINE_META_PROP))
            if REFINE_META_PROP in co.data:
                try:
                    _rm_c = json.loads(str(co.data[REFINE_META_PROP]))
                    if isinstance(_rm_c, dict) and _rm_c.get("post_refine_digest") == _mesh_digest(co):
                        coupled_valid_rmeta.add(co.name)
                except (ValueError, TypeError):
                    pass
    had_initial_backup = (COARSE_BACKUP_PROP in obj.data)
    entry_backup = obj.data[COARSE_BACKUP_PROP] if had_initial_backup else None
    entry_rmeta = obj.data[REFINE_META_PROP] if (REFINE_META_PROP in obj.data) else None
    entry_action_ref = entry_action_refs[obj.name]
    entry_blob = snapshot_coarse_backup_blob(obj)
    pending_backup_blob = None if had_initial_backup else entry_blob
    backup_info = {"already_captured": bool(had_initial_backup)}
    entry_fv_cfg = suspend_finished_view_for_refine(obj)

    def _rollback_to_entry(force_blob_restore=False):
        from .seam_transfer import _remove_orphan_action
        scratch_acts = [a for t_o in [obj] + coupled_objs for a in (_get_sk_action_ref(t_o)[0],) if a is not None and a != entry_action_refs.get(t_o.name, (None, None))[0]]
        rb_errors = []
        v0_o, e0_o, p0_o = entry_topo[obj.name]
        try:
            if force_blob_restore or (len(obj.data.vertices), len(obj.data.polygons)) != (v0_o, p0_o):
                rollback_failed_transfer(
                    obj, entry_blob, entry_backup, entry_rmeta, restore_fn=restore_coarse_mesh,
                    orig_action_ref=entry_action_ref, orig_angelo_props=entry_angelo_props.get(obj.name),
                )
            else:
                if len(obj.data.edges) != e0_o:
                    _restore_loose_edges_in_place(obj, entry_loose.get(obj.name))
                try:
                    _restore_local_start_pose(obj, entry_start_local, remove_all_sk_if_new=not entry_had_sk.get(obj.name, True), orig_sim_rest_co=entry_sim_rest.get(obj.name), orig_sim_snap=entry_sim_snaps.get(obj.name), orig_action_ref=entry_action_refs.get(obj.name))
                finally:
                    restore_angelo_props(obj.data, entry_angelo_props.get(obj.name))
            if entry_fv_cfg: rebuild_finished_view_after_refine(obj, entry_fv_cfg)
        except Exception as exc_o:
            rb_errors.append(exc_o)
        for co in coupled_objs:
            v0_c, e0_c, p0_c = entry_topo[co.name]
            try:
                if (len(co.data.vertices), len(co.data.polygons)) != (v0_c, p0_c):
                    cb, cb_orig, cr_orig = coupled_blobs[co.name]
                    rollback_failed_transfer(
                        co, cb, cb_orig, cr_orig, restore_fn=restore_coarse_mesh,
                        orig_action_ref=entry_action_refs.get(co.name), orig_angelo_props=entry_angelo_props.get(co.name),
                    )
                else:
                    if len(co.data.edges) != e0_c:
                        _restore_loose_edges_in_place(co, entry_loose.get(co.name))
                    try:
                        _restore_local_start_pose(co, coupled_start_locals[co.name], remove_all_sk_if_new=not entry_had_sk.get(co.name, True), orig_sim_rest_co=entry_sim_rest.get(co.name), orig_sim_snap=entry_sim_snaps.get(co.name), orig_action_ref=entry_action_refs.get(co.name))
                    finally:
                        restore_angelo_props(co.data, entry_angelo_props.get(co.name))
            except Exception as exc_c:
                rb_errors.append(exc_c)
        for sa in scratch_acts:
            _remove_orphan_action(sa)
        if rb_errors:
            raise rb_errors[0]

    # Mutable per-pass working state (distinct from immutable entry_*!).
    cur_start_local = entry_start_local
    cur_had_sk, cur_sim_rest = dict(entry_had_sk), dict(entry_sim_rest)
    cur_sim_snaps, cur_action_refs = dict(entry_sim_snaps), dict(entry_action_refs)
    cur_green_tris = set()
    pass_receipts, final_res, any_refined, final_air_commits = [], None, False, []

    for pass_idx in range(p_cnt):
        is_last = (pass_idx == p_cnt - 1)
        run_kw = dict(kw)
        if is_last:
            from .seam_transfer import merge_non_sim_fcurves
            final_air_commits = []
            try:
                if _supports_kwarg(sim_runner, "publish_airflow_cache"):
                    run_kw["publish_airflow_cache"] = False
                if _supports_kwarg(sim_runner, "_deferred_airflow_commits"):
                    run_kw["_deferred_airflow_commits"] = final_air_commits
                if pass_idx > 0 and req_bake == "SHAPE_KEYS":
                    for co in coupled_objs:
                        sks_c = getattr(co.data, "shape_keys", None)
                        ad_c = getattr(sks_c, "animation_data", None) if sks_c is not None else None
                        if ad_c is not None and getattr(ad_c, "action", None) is not None:
                            ad_c.action = None
                sim_res = sim_runner(obj, scene, **run_kw)
                _certify_pass(sim_res, f"adaptive_refine pass {pass_idx + 1}/{p_cnt}")
                if pass_idx > 0 and req_bake == "SHAPE_KEYS":
                    for co in coupled_objs:
                        merge_non_sim_fcurves(getattr(co.data, "shape_keys", None), entry_action_refs.get(co.name))
            except Exception:
                _abort_deferred_air_commits(final_air_commits)
                _rollback_to_entry(force_blob_restore=any_refined)
                raise
            final_res = sim_res
            pass_receipts.append({
                "pass_index": pass_idx + 1, "tris_simulated": _triangulated_face_count(obj.data),
                "verts_simulated": len(obj.data.vertices), "crossings": _extract_sim_crossings(sim_res), "refined_after_pass": False,
            })
            continue
        in_transfer = False
        pass_air_commits = []
        try:
            run_kw["bake_mode"] = "SHAPE_KEYS"
            run_kw["remove_loose_edges"] = False
            if req_bake == "APPLY_FRAME":
                run_kw["frames"] = min(240, max(1, int(kw.get("frames", 12) or 12)) + 1)
            if _supports_kwarg(sim_runner, "publish_airflow_cache"):
                run_kw["publish_airflow_cache"] = False
            if _supports_kwarg(sim_runner, "_deferred_airflow_commits"):
                run_kw["_deferred_airflow_commits"] = pass_air_commits
            for t_o in [obj] + coupled_objs:
                sks_d = getattr(t_o.data, "shape_keys", None)
                ad_d = getattr(sks_d, "animation_data", None) if sks_d is not None else None
                if ad_d is not None and getattr(ad_d, "action", None) is not None:
                    ad_d.action = None
            sim_res = sim_runner(obj, scene, **run_kw)
            _certify_pass(sim_res, f"adaptive_refine pass {pass_idx + 1}/{p_cnt}")
            final_res = sim_res
            rec = {
                "pass_index": pass_idx + 1, "tris_simulated": _triangulated_face_count(obj.data),
                "verts_simulated": len(obj.data.vertices), "crossings": _extract_sim_crossings(sim_res), "refined_after_pass": False,
            }
            f_pos = _extract_solved_frames_world(obj)
            vw_start, tris = _extract_world_tris_and_verts(obj, override_local_verts=cur_start_local)
            from ..tailor.dressing import resolve_flat_rest_world
            flat_rest = resolve_flat_rest_world(obj)
            rest_w = flat_rest if (flat_rest is not None and len(flat_rest) == len(vw_start)) else vw_start
            sp = _read_seam_pairs(obj)
            indicators = compute_fold_indicators(f_pos, tris, rest_verts=rest_w, seam_pairs=sp)
            cap_k = compute_pass_tri_budget(t_initial, m_inc, pass_idx + 1, p_cnt)
            lfw = _local_from_world(obj)
            col_tris_pass = _extract_evaluated_collider_tris(kw.get("colliders"), scene=scene, start_frame=kw.get("start_frame"))
            sub = subdivide_conforming_red_green(
                vw_start, tris, indicators, rest_verts=rest_w, max_tris=cap_k, min_edge_len_m=l_min,
                seam_pairs=sp, clearance_m=eff_clear, collider_tris_world=col_tris_pass,
                local_from_world=lfw, green_parent_tris=cur_green_tris,
            )
            if not sub["refined"]:
                final_res = _finalize_early_termination_bake(
                    obj, scene, req_bake, sim_runner, cur_start_local, coupled_start_locals, kw, final_res,
                    orig_had_sk=cur_had_sk, orig_sim_rest=cur_sim_rest, orig_sim_snaps=cur_sim_snaps,
                    orig_action_refs=cur_action_refs, deferred_air_commits=pass_air_commits,
                )
                final_air_commits = list(pass_air_commits)
                pass_air_commits.clear()
                rec["stop_reason"] = sub["reason"]
                pass_receipts.append(rec)
                break
            _abort_deferred_air_commits(pass_air_commits)
            from .seam_transfer import _remove_orphan_action
            pass_scratch_acts = [a for t_o in [obj] + coupled_objs for a in (_get_sk_action_ref(t_o)[0],) if a is not None and a != entry_action_refs.get(t_o.name, (None, None))[0]]
            in_transfer = True
            if (COARSE_BACKUP_PROP not in obj.data) and pending_backup_blob is not None:
                backup_info = capture_coarse_backup(obj, precomputed_blob=pending_backup_blob)
            _restore_local_start_pose(obj, cur_start_local, orig_sim_rest_co=cur_sim_rest.get(obj.name))
            apply_refined_mesh_with_transfer(obj, sub, local_from_world=lfw, pin_groups=explicit_pins, rebuild_finished_view=False)
            for co in coupled_objs:
                _restore_local_start_pose(
                    co, coupled_start_locals[co.name], remove_all_sk_if_new=not entry_had_sk.get(co.name, True),
                    orig_sim_rest_co=entry_sim_rest.get(co.name), orig_sim_snap=entry_sim_snaps.get(co.name),
                    orig_action_ref=entry_action_refs.get(co.name),
                )
            for sa in pass_scratch_acts: _remove_orphan_action(sa)
        except Exception:
            _abort_deferred_air_commits(pass_air_commits); _rollback_to_entry(force_blob_restore=(in_transfer or any_refined)); raise
        any_refined = True
        cur_green_tris = set(sub.get("green_tris") or ())
        n_v_now = len(obj.data.vertices)
        now_buf = np.empty(n_v_now * 3, dtype=np.float32)
        obj.data.vertices.foreach_get("co", now_buf)
        cur_start_local = now_buf.reshape(n_v_now, 3).astype(np.float64)
        # Preserve already-transferred Angelo_SimRest (NEVER clobber true flat rest with current draped pose!).
        if obj.data.shape_keys is not None and DEFORMABLE_REST_SK in obj.data.shape_keys.key_blocks:
            rb_now = np.empty(n_v_now * 3, dtype=np.float32)
            obj.data.shape_keys.key_blocks[DEFORMABLE_REST_SK].data.foreach_get("co", rb_now)
            cur_sim_rest[obj.name] = rb_now
        else:
            cur_sim_rest[obj.name] = None
        cur_had_sk[obj.name] = bool(obj.data.shape_keys is not None)
        cur_sim_snaps[obj.name] = {"had_sk": cur_had_sk[obj.name], "keys": [], "sk_anim": None}
        cur_action_refs[obj.name] = (None, None)
        rec["refined_after_pass"], rec["edges_split"], rec["tris_after_refine"] = True, int(sub["edges_split"]), int(sub["new_tris"])
        rec["skipped_clearance"], rec["skipped_f32"] = int(sub.get("skipped_clearance", 0)), int(sub.get("skipped_f32", 0))
        pass_receipts.append(rec)

    rmeta_targets = [obj] + [co for co in coupled_objs if co.name in coupled_valid_rmeta]
    prev_rmetas = {ro.name: (ro.data[REFINE_META_PROP] if REFINE_META_PROP in ro.data else None) for ro in rmeta_targets}
    staged_air_handoff = None
    try:
        if entry_fv_cfg:
            rebuild_finished_view_after_refine(obj, entry_fv_cfg)
            obj.data.update()
        for _ro in rmeta_targets:
            if REFINE_META_PROP in _ro.data:
                try:
                    rm = json.loads(str(_ro.data[REFINE_META_PROP]))
                    rm["post_refine_digest"] = _mesh_digest(_ro)
                    _ro.data[REFINE_META_PROP] = json.dumps(rm, sort_keys=True)
                except (ValueError, TypeError): pass
        if isinstance(external_deferred_air_commits, list):
            if len(final_air_commits) > 1: _abort_deferred_air_commits(final_air_commits[:-1])
            if final_air_commits: external_deferred_air_commits.append(final_air_commits[-1])
            final_air_commits.clear()
        elif kw.get("track_id") is not None:
            # Staged preview: NEVER publish .agaf to live disk before commit! Hand final tmp_path to v300_commit_hooks.
            if len(final_air_commits) > 1: _abort_deferred_air_commits(final_air_commits[:-1])
            if final_air_commits:
                rec_f = final_air_commits[-1][0]
                if isinstance(rec_f, dict) and rec_f.get("tmp_path"):
                    from ..airflow.ops import _resolve_cache_path
                    live_dst_r = _resolve_cache_path(scene, (kw.get("airflow") or {}).get("cache_path"), staged=False)
                    staged_air_handoff = {"tmp_path": rec_f["tmp_path"], "dest_path": str(live_dst_r), "orig_cache_path": str(rec_f.get("path") or ""), "explicit_path": str((kw.get("airflow") or {}).get("cache_path") or "")}
            final_air_commits.clear()
        else: _commit_deferred_air_commits(final_air_commits)
    except Exception:
        _abort_deferred_air_commits(final_air_commits)
        try:
            _rollback_to_entry(force_blob_restore=any_refined)
        finally:
            if not any_refined:
                for _ro in rmeta_targets:
                    pr = prev_rmetas.get(_ro.name)
                    if pr is None:
                        if REFINE_META_PROP in _ro.data: del _ro.data[REFINE_META_PROP]
                    else:
                        _ro.data[REFINE_META_PROP] = pr
        raise

    out = dict(final_res) if isinstance(final_res, dict) else {}
    if staged_air_handoff is not None:
        out["_air_cache_stage"] = staged_air_handoff
    out["multipass_refinement"] = {
        "passes_requested": p_cnt, "passes_executed": len(pass_receipts), "max_increase": round(m_inc, 3),
        "initial_tris": t_initial, "final_tris": _triangulated_face_count(obj.data), "final_verts": len(obj.data.vertices),
        "thickness_mm": round(eff_thick, 3), "min_edge_len_mm": round(l_min * 1000.0, 3),
        "coarse_backup_saved": bool(COARSE_BACKUP_PROP in obj.data), "backup_info": backup_info,
        "pass_receipts": pass_receipts, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
    return out


def restore_coarse_mesh_op(obj, *, force=False):
    return restore_coarse_mesh(obj, force=force)
