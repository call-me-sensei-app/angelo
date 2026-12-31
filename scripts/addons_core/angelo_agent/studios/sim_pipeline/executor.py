# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional live execution driver for the Unified Simulation Pipeline Graph IR."""

from pathlib import Path

from .executor_helpers import (
    apply_connected_tailor_nodes,
    check_quality_gates,
    collect_connected_inputs,
    collect_reachable_downstream,
    resolve_base_airflow_cache_path,
    resolve_target_garment,
    restore_garment_snapshot,
    restore_hair_snapshot,
    restore_scene_air_props,
    run_hair_nodes,
    snapshot_garment_state,
    snapshot_hair_state,
    snapshot_scene_air_props,
    split_airflow_cache_cfg,
)
from .ir import (
    read_scene_pipeline_ir,
    record_simulation_result,
    sync_ir_from_scene,
    validate_pipeline_ir,
)


def _apply_flow_view_node(scene, flow_view_nd, cache_path, *, air_cfg=None, participants=None):
    """Apply FLOW_VIEW_OUTPUT honoring persisted frame, count, strict_frame & participant-matched digest verification."""
    if flow_view_nd is None or not cache_path:
        return
    fvp = flow_view_nd.get("params") or {}
    fv_mode = str(fvp.get("mode") or "OFF").upper()
    if fv_mode == "OFF":
        return
    from ..airflow.flow_view import bake_flow_view_objects, enable_flow_view_overlay
    acfg = air_cfg if isinstance(air_cfg, dict) else {}
    frame_q = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
    axis = str(fvp.get("slice_axis") or acfg.get("slice_axis") or "Y").upper()
    frac = float(fvp.get("slice_fraction") if fvp.get("slice_fraction") is not None else acfg.get("slice_fraction", 0.5))
    count = int(acfg.get("tracer_count", 96) if fv_mode == "TRACERS" else acfg.get("streamline_count", 36))
    strict_f = bool(acfg.get("strict_frame", False))
    exp_dig = None
    if bool(acfg.get("verify_recipe_digest", False)):
        from ..airflow.recipe import compile_physics_recipe
        exp_dig = compile_physics_recipe(acfg, participants=participants)["digest"]
    keep_render = bool(fvp.get("keep_for_render", acfg.get("keep_for_render", False)))
    if keep_render:
        bake_flow_view_objects(
            scene, cache_path, frame=frame_q, mode=fv_mode, axis=axis, fraction=frac,
            count=count, expected_recipe_digest=exp_dig, strict_frame=strict_f, keep_for_render=True,
        )
    else:
        enable_flow_view_overlay(
            cache_path, frame=frame_q, mode=fv_mode, axis=axis, fraction=frac,
            count=count, expected_recipe_digest=exp_dig, strict_frame=strict_f, scene=scene,
        )


def _abort_deferred_air_commits(deferred):
    errors = []
    destinations = {Path(r["path"]).resolve() for r, _ in deferred if r.get("path")}
    for record, _scene in deferred:
        path = record.get("tmp_path")
        try:
            if path:
                if Path(path).resolve() in destinations:
                    raise ValueError("The stage is also a live airflow destination")
                Path(path).unlink(missing_ok=True)
            elif callable(record.get("abort")):
                record["abort"]()
        except Exception as exc:
            errors.append(f"{path}: {exc}")
    deferred.clear()
    if errors:
        raise RuntimeError(", ".join(errors))


def _publish_deferred_air(deferred_air, published_air_rb):
    from ..airflow.cache import atomic_publish_staged_file
    # Only staged receipts are reversible. Validate all of them before the first publication.
    destinations = {Path(r["path"]).resolve() for r, _ in deferred_air if r.get("path")}
    stages = set()
    for record, _scene in deferred_air:
        stage = record.get("tmp_path")
        if not stage or not record.get("path") or not Path(stage).is_file():
            raise RuntimeError(f"Staged airflow cache missing before publish: {stage}")
        path = Path(stage).resolve()
        if path in destinations or path in stages:
            raise RuntimeError(f"Airflow stage reused as a source or destination: {stage}")
        stages.add(path)
    for record, scene in deferred_air:
        dest = record["path"]
        existed, token = atomic_publish_staged_file(record["tmp_path"], dest)
        published_air_rb.append((Path(dest), existed, token))
        if scene is not None:
            from ..airflow.ops import record_scene_cache_path
            record_scene_cache_path(scene, dest)
    deferred_air.clear()


def _rollback_published_air(published_air_rb):
    """Roll back every published AGAF cache, isolating per-entry errors and propagating failures (never silent!)."""
    errs = []
    for dp_a, ex_a, tok_a in reversed(published_air_rb):
        try:
            from ..airflow.cache import restore_previous_file
            if ex_a:
                restore_previous_file(dp_a, tok_a)
            else:
                dp_a.unlink(missing_ok=True)
        except FileNotFoundError:
            if ex_a:
                errs.append((str(dp_a), FileNotFoundError(f"Rollback backup missing for {dp_a}: {tok_a}")))
        except Exception as err:
            errs.append((str(dp_a), err))
    if errs:
        raise RuntimeError("; ".join(f"{p}: {e}" for p, e in errs)) from errs[0][1]


def _cleanup_published_tokens(published_air_rb):
    if published_air_rb:
        from ..airflow.cache import cleanup_rollback_token
        for _dp_a, _ex_a, tok_a in published_air_rb:
            cleanup_rollback_token(tok_a)


def _strip_intermediate_sim_mods(obj, pre_snap):
    """Remove intermediate Angelo_SimCache / CLOTH modifiers (and external .bphys!) added by coarse bake before secondary refine."""
    from ...deformable_pc2 import strip_intermediate_pc2
    from .executor_rollback import _discard_generation
    mods = getattr(obj, "modifiers", None)
    if mods is None or not isinstance(pre_snap, dict):
        return
    cmods = pre_snap.get("cache_mods") or {}
    strip_intermediate_pc2(obj, cmods)
    orig_pm = cmods.get("phys_mods") or {}
    for m in list(mods):
        if str(getattr(m, "type", "")) in ("CLOTH", "SOFT_BODY") and m.name not in orig_pm:
            _discard_generation(obj, m, cmods)


def _rollback_transaction(
    exc,
    *,
    scene,
    prev_scene_air,
    deferred_air,
    published_air_rb,
    abort_deferred_fn,
    garments=(),
    mutated_garments=(),
    pre_snaps=None,
    hair_mutated=False,
    hair_snaps=(),
):
    """Isolate and aggregate EVERY rollback step so one failure never skips remaining scene/hair/garment rollbacks."""
    rb_errors = []
    try: abort_deferred_fn(deferred_air)
    except Exception as rbe: rb_errors.append(("deferred_air", rbe))
    try: _rollback_published_air(published_air_rb)
    except Exception as rbe: rb_errors.append(("published_air", rbe))
    try: restore_scene_air_props(scene, prev_scene_air)
    except Exception as rbe: rb_errors.append(("scene_air_props", rbe))
    try:
        if hair_mutated:
            for hs in reversed(hair_snaps):
                try:
                    restore_hair_snapshot(hs)
                except Exception as rbe:
                    rb_errors.append(("hair", rbe))
    finally:
        for g in reversed(garments):
            if g.name in mutated_garments:
                snap = (pre_snaps or {}).get(g.name)
                try:
                    restore_garment_snapshot(snap)
                except Exception as rbe:
                    store = ((snap or {}).get("cache_mods") or {}).get("store")
                    if store:
                        store.retain()
                    rb_errors.append((g.name, rbe))
    if rb_errors:
        detail = "; ".join(f"{nm}: {err}" for nm, err in rb_errors)
        raise RuntimeError(f"{exc} (rollback errors: {detail})") from exc
    raise exc


def execute_pipeline_graph(scene, *, view_layer=None):
    """Transactionally execute active, connected nodes feeding COUPLED_IPC_SOLVE & its downstream stages."""
    from .ops import _active_graph_maps, sync_ir_airflow_to_scene

    ir = read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene)
    val = validate_pipeline_ir(ir, scene=scene)
    if not val["valid"]:
        raise ValueError("Cannot run invalid simulation pipeline: " + "; ".join(val["errors"]))
    active_nodes, in_links, out_links = _active_graph_maps(ir)
    solve_nd = next((n for n in active_nodes.values() if n.get("type") == "COUPLED_IPC_SOLVE"), None)
    if solve_nd is None:
        raise ValueError("Pipeline has no active (unmuted) COUPLED_IPC_SOLVE node")
    sid = str(solve_nd["id"])

    garments, colliders, hairs, air_nd = collect_connected_inputs(sid, scene, active_nodes, in_links)
    start_ds = [sid] + ([str(air_nd["id"])] if air_nd is not None else [])
    refine_nodes, fv_nodes, qa_nodes, flow_nodes = collect_reachable_downstream(start_ds, active_nodes, out_links)
    flow_view_nd = flow_nodes[0] if flow_nodes else None

    # Preflight EVERY targeted ADAPTIVE_REFINE garment BEFORE mutating ANY scene prop or garment (P0-02 + P2-01!).
    primary, coupled = (garments[0], garments[1:]) if garments else (None, [])
    primary_refine = next((rn for rn in refine_nodes if primary is not None and resolve_target_garment(rn, garments, active_nodes, in_links) is primary), None)
    if refine_nodes and garments:
        from ..ipc_refine.transfer import preflight_refine_target
        checked_pref = set()
        for rn in refine_nodes:
            r_tgt = resolve_target_garment(rn, garments, active_nodes, in_links, fallback_primary=(rn is primary_refine))
            if r_tgt is not None and r_tgt.name not in checked_pref and hasattr(getattr(r_tgt, "data", None), "attributes"):
                preflight_refine_target(r_tgt)
                checked_pref.add(r_tgt.name)

    prev_scene_air = snapshot_scene_air_props(scene)
    sp = solve_nd.get("params") or {}
    start_f = int(sp.get("start_frame", 1))
    air_cfg = None
    deferred_air, published_air_rb = [], []
    pre_snaps, hair_snaps = {}, []
    mutated_garments, hair_mutated = set(), False
    try:
        # Acquire snapshots inside the transaction, before recipe/IR projection writes any properties.
        for garment in garments:
            pre_snaps[garment.name] = snapshot_garment_state(garment)
        hair_snaps = [snapshot_hair_state(h) for h in hairs]
        if air_nd is not None and bool((air_nd.get("params") or {}).get("enabled", True)):
            aid = str(air_nd["id"])
            linked_nz = [active_nodes[fn] for fn, _fs, ts in in_links.get(aid, ()) if ts == "nozzles" and active_nodes[fn].get("type") == "AIR_NOZZLE"]
            linked_ex = [active_nodes[fn] for fn, _fs, ts in in_links.get(aid, ()) if ts == "field_expr" and active_nodes[fn].get("type") == "FIELD_EXPR"]
            air_cfg = sync_ir_airflow_to_scene(scene, ir, air_domain_node=air_nd, active_nozzles=linked_nz, active_exprs=linked_ex)

        if not garments and not hairs:
            if air_cfg and air_cfg.get("enabled"):
                from ..airflow.ops import run_standalone_airflow_sim
                res = run_standalone_airflow_sim(
                    scene, air_cfg, colliders=colliders, frames=int(sp.get("frames", 16)), start_frame=start_f, staged=True,
                )
                st_c = (res.get("cache") or {}).pop("_stage_commit", None)
                if isinstance(st_c, dict) and st_c.get("tmp_path"):
                    tp_st, cpath_st = str(st_c["tmp_path"]), str(st_c.get("dest_path") or "")
                    deferred_air.append(({
                        "tmp_path": tp_st, "path": cpath_st,
                        "abort": (lambda tp=tp_st: Path(tp).unlink(missing_ok=True)),
                    }, scene))
                    if isinstance(res.get("cache"), dict):
                        res["cache"]["path"] = cpath_st
                else:
                    cpath_st = (res.get("cache") or {}).get("path") or res.get("cache_path")
                _publish_deferred_air(deferred_air, published_air_rb)
                if isinstance(res.get("cache"), dict):
                    res["cache"]["published"] = True
                    res["cache"]["tmp_path"] = None
                metrics = {
                    "mode": "AIRFLOW_STANDALONE", "frames_simulated": int(res.get("frames_simulated", 0)),
                    "backend_used": res.get("backend_used"), "cache_path": cpath_st,
                    "max_speed_mps": res.get("peak_air_speed_mps", res.get("max_speed_mps")),
                    "divergence_l2": res.get("max_divergence", res.get("divergence_l2")),
                }
                rec, _raw = record_simulation_result(scene, ir, metrics)
                _apply_flow_view_node(
                    scene, flow_view_nd, cpath_st, air_cfg=air_cfg,
                    participants={"colliders": [c.name for c in colliders if getattr(c, "name", None)]},
                )
                _cleanup_published_tokens(published_air_rb)
                return {"solve_id": rec["solve_id"], "metrics": metrics, "result": res}
            raise ValueError("Pipeline COUPLED_IPC_SOLVE has no connected GARMENT_INPUT, HAIR_GROOM, or enabled AIR_DOMAIN")

        if not garments and hairs:
            hair_mutated = True
            hair_results = run_hair_nodes(
                scene, view_layer, hairs, colliders, int(sp.get("frames", 24)), air_cfg,
                start_frame=start_f, deferred_air=deferred_air,
            )
            h_first = hair_results[0] if hair_results else {}
            check_quality_gates(qa_nodes, h_first, None, colliders, scene, extra_results=hair_results[1:])
            _publish_deferred_air(deferred_air, published_air_rb)
            air_on_h = bool(air_cfg and air_cfg.get("enabled"))
            cpath_h = (
                ((scene.get("angelo_airflow_cache_v1") if scene is not None else None)
                 or (h_first.get("coupled_airflow") or {}).get("cache_path"))
                if air_on_h else None
            )
            metrics = {
                "mode": "HAIR_COSSERAT", "frames_simulated": int(sp.get("frames", 24)),
                "hair_grooms": len(hair_results), "cache_path": cpath_h,
            }
            rec, _raw = record_simulation_result(scene, ir, metrics)
            if air_on_h:
                _apply_flow_view_node(
                    scene, flow_view_nd, cpath_h, air_cfg=air_cfg,
                    participants={"strands": [hairs[-1].name]} if hairs else None,
                )
            _cleanup_published_tokens(published_air_rb)
            return {"solve_id": rec["solve_id"], "metrics": metrics, "sim_result": h_first, "hair_results": hair_results}

        from ...deformable_solver_ops import run_deformable_simulation
        from ..ipc_refine.ops_helpers import _supports_kwarg
        apply_connected_tailor_nodes(garments, active_nodes, in_links, sid, mutated_garments)
        base_air_p = resolve_base_airflow_cache_path(scene, air_cfg) if (air_cfg and air_cfg.get("enabled")) else None
        primary_air = (dict(air_cfg, cache_path=str(base_air_p)) if (base_air_p is not None and (hairs or len(refine_nodes) > (1 if primary_refine else 0))) else air_cfg)
        sim_kw = {
            "role": "CLOTH", "colliders": colliders, "coupled_targets": coupled,
            "frames": int(sp.get("frames", 24)), "start_frame": start_f,
            "bake_mode": str(sp.get("bake_mode", "SHAPE_KEYS")),
            "solver_mode": str(sp.get("solver_mode", "IPC_EXACT")),
            "contact_gap_mm": float(sp.get("contact_gap_mm", 1.0)),
            "remove_loose_edges": bool(sp.get("remove_loose_edges", False)),
            "airflow": primary_air, "view_layer": view_layer,
        }
        if _supports_kwarg(run_deformable_simulation, "publish_airflow_cache"):
            sim_kw["publish_airflow_cache"] = False
        if _supports_kwarg(run_deformable_simulation, "_deferred_airflow_commits"):
            sim_kw["_deferred_airflow_commits"] = deferred_air

        mutated_garments.update(g.name for g in garments)
        if primary_refine is not None:
            from ..ipc_refine.ops import run_multipass_ipc_refinement
            rp = primary_refine.get("params") or {}
            sim_res = run_multipass_ipc_refinement(
                primary, scene, passes=int(rp.get("passes", 2)), max_increase=float(rp.get("max_increase", 2.5)),
                thickness_mm=rp.get("thickness_mm"),
                contact_gap_mm=float(rp.get("contact_gap_mm", sp.get("contact_gap_mm", 1.0))),
                sim_runner=run_deformable_simulation, sim_kwargs=sim_kw,
                external_deferred_air_commits=deferred_air,
            )
        else:
            sim_res = run_deformable_simulation(primary, scene, **sim_kw)

        sec_refine_results = []
        last_air_participants = {"cloth": [g.name for g in garments]}
        for sec_i, rn in enumerate(refine_nodes):
            if rn is primary_refine:
                continue
            r_tgt = resolve_target_garment(rn, garments, active_nodes, in_links, fallback_primary=False)
            if r_tgt is not None:
                from ..ipc_refine.ops import run_multipass_ipc_refinement
                _strip_intermediate_sim_mods(r_tgt, pre_snaps.get(r_tgt.name))
                rp = rn.get("params") or {}
                sec_kw = dict(sim_kw, coupled_targets=[], airflow=split_airflow_cache_cfg(scene, air_cfg, f"ref{sec_i}", base_path=base_air_p))
                sec_res = run_multipass_ipc_refinement(
                    r_tgt, scene, passes=int(rp.get("passes", 2)), max_increase=float(rp.get("max_increase", 2.5)),
                    thickness_mm=rp.get("thickness_mm"),
                    contact_gap_mm=float(rp.get("contact_gap_mm", sp.get("contact_gap_mm", 1.0))),
                    sim_runner=run_deformable_simulation, sim_kwargs=sec_kw,
                    external_deferred_air_commits=deferred_air,
                )
                sec_refine_results.append(sec_res)
                last_air_participants = {"cloth": [r_tgt.name]}

        hair_results = []
        if hairs:
            hair_mutated = True
            hair_results = run_hair_nodes(
                scene, view_layer, hairs, colliders, int(sp.get("frames", 24)), air_cfg,
                start_frame=start_f, deferred_air=deferred_air, force_suffix=True, base_cache_path=base_air_p,
            )
            if air_cfg and air_cfg.get("enabled"):
                last_air_participants = {"strands": [hairs[-1].name]}

        crossings, peak_crossings, penetrations, fit_report = check_quality_gates(
            qa_nodes, sim_res, primary, colliders, scene, extra_results=(*sec_refine_results, *hair_results),
        )

        if fv_nodes:
            from ..tailor.finished_view import build_finished_view
            for fv_nd in fv_nodes:
                fv_tgt = resolve_target_garment(fv_nd, garments, active_nodes, in_links)
                if fv_tgt is None:
                    continue
                fp = fv_nd.get("params") or {}
                build_finished_view(
                    fv_tgt, smoothness=int(fp.get("smoothness", 1)), thickness_mm=float(fp.get("thickness_mm", 2.0)),
                    plies=int(fp.get("plies", 1)), seam_lines=bool(fp.get("seam_lines", True)),
                    seam_groove_mm=float(fp.get("seam_groove_mm", 0.8)), piping_mm=float(fp.get("piping_mm", 0.0)),
                    stitch_dents=float(fp.get("stitch_dents", 0.5)), handmade=float(fp.get("handmade", 0.0)),
                    lining_material=str(fp.get("lining_material") or ""), edge_material=str(fp.get("edge_material") or ""),
                )

        _publish_deferred_air(deferred_air, published_air_rb)
        metrics = {
            "frames_simulated": int(sim_res.get("frames_simulated", sp.get("frames", 24))),
            "backend_used": sim_res.get("effective_backend") or sim_res.get("compute_backend"),
            "crossings": crossings, "max_crossings": peak_crossings, "penetrations": penetrations,
            "min_gap_m": sim_res.get("ipc_min_gap_m"),
            "final_tris": (sim_res.get("multipass_refinement") or {}).get("final_tris", len(primary.data.polygons)),
            "bake_mode": sim_res.get("bake_mode"),
            "cache_path": (scene.get("angelo_airflow_cache_v1") if (scene is not None and air_cfg and air_cfg.get("enabled")) else None)
            or (sim_res.get("coupled_airflow") or {}).get("cache_path") or sim_res.get("cache_path"),
            **({"hair_grooms": len(hair_results)} if hair_results else {}),
            **({"fit_report": fit_report} if fit_report is not None else {}),
        }
        rec, _raw = record_simulation_result(scene, ir, metrics)
        if flow_view_nd is not None and air_cfg is not None:
            fvp = flow_view_nd.get("params") or {}
            cpath_fv = str(
                (scene.get("angelo_airflow_cache_v1") if scene is not None else "")
                or (sim_res.get("coupled_airflow") or {}).get("cache_path")
                or fvp.get("cache_path") or ""
            )
            _apply_flow_view_node(scene, flow_view_nd, cpath_fv, air_cfg=air_cfg, participants=last_air_participants)
        _cleanup_published_tokens(published_air_rb)
    except Exception as exc:
        _rollback_transaction(
            exc, scene=scene, prev_scene_air=prev_scene_air, deferred_air=deferred_air,
            published_air_rb=published_air_rb, abort_deferred_fn=_abort_deferred_air_commits,
            garments=garments, mutated_garments=mutated_garments, pre_snaps=pre_snaps,
            hair_mutated=hair_mutated, hair_snaps=hair_snaps,
        )
    finally:
        for snap in pre_snaps.values():
            store = ((snap or {}).get("cache_mods") or {}).get("store")
            if store is not None:
                store.close()
    return {
        "solve_id": rec["solve_id"], "metrics": metrics, "sim_result": sim_res,
        **({"hair_results": hair_results} if hair_results else {}),
    }
