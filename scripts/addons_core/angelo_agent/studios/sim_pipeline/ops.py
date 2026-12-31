# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Subordinate AI-agent operations & live execution driver for the Unified Simulation Pipeline Graph IR."""

import copy
import json
import time

from ...refusal_codes import RefusalError
from ..airflow.spec import AIRFLOW_RECIPE_PROP, build_curve_recipe_binding, resolve_airflow_settings
from .ir import (
    compare_results,
    compute_pipeline_digest,
    patch_pipeline_ir,
    plan_simulation,
    read_results_store,
    read_scene_pipeline_ir,
    record_simulation_result,
    sync_ir_from_scene,
    validate_pipeline_ir,
    write_scene_pipeline_ir,
)
from .spec import DEFAULT_SIM_TREE_NAME, PIPELINE_PROP, RESULTS_PROP, SCENE_TREE_PROP


def _active_graph_maps(ir):
    """Build active (non-muted) node lookup and filtered forward/reverse link maps."""
    active_nodes = {
        str(n["id"]): n for n in (ir.get("nodes") or ())
        if isinstance(n, dict) and n.get("id") and not n.get("muted")
    }
    in_links = {nid: [] for nid in active_nodes}
    out_links = {nid: [] for nid in active_nodes}
    for lk in (ir.get("links") or ()):
        fn, tn = str(lk.get("from_node") or ""), str(lk.get("to_node") or "")
        if fn in active_nodes and tn in active_nodes:
            in_links[tn].append((fn, str(lk.get("from_socket") or ""), str(lk.get("to_socket") or "")))
            out_links[fn].append((tn, str(lk.get("from_socket") or ""), str(lk.get("to_socket") or "")))
    return active_nodes, in_links, out_links


def _nozzle_node_to_schema(node):
    np_p = dict(node.get("params") or {})
    vel = np_p.get("velocity_mps")
    if not (isinstance(vel, (list, tuple)) and len(vel) == 3):
        vel = [0.0, 0.0, float(np_p.get("speed_mps", 8.0))]
    pos = np_p.get("position") if np_p.get("position") is not None else np_p.get("origin")
    raw_dir = np_p.get("direction")
    eff_nid = str(np_p.get("id") or node.get("id") or "").strip()
    out = {
        **({"id": eff_nid} if eff_nid else {}),
        "shape": str(np_p.get("shape") or np_p.get("kind") or "CONE").upper(),
        "object": str(np_p.get("object") or "") or None,
        **({"position": [float(x) for x in pos]} if isinstance(pos, (list, tuple)) and len(pos) == 3 else {}),
        **({"direction": [float(x) for x in raw_dir]} if isinstance(raw_dir, (list, tuple)) and len(raw_dir) == 3 else {}),
        "velocity_mps": [float(x) for x in vel],
        "velocity_space": str(np_p.get("velocity_space") or "LOCAL").upper(),
        "radius_m": float(np_p.get("radius_m", 0.08)),
        "length_m": float(np_p.get("length_m", 0.45)),
        "slot_height_m": float(np_p.get("slot_height_m", 0.04)),
        "spread_rad": float(np_p.get("spread_rad", 0.2)),
        "strength": float(np_p.get("strength", 0.88)),
        "swirl_rad_s": float(np_p.get("swirl_rad_s", 0.0)),
        "falloff": float(np_p.get("falloff", 0.25)),
        "follow_transform": bool(np_p.get("follow_transform", True)),
        "inherit_motion": bool(np_p.get("inherit_motion", False)),
        "active": bool(np_p.get("active", True)),
        "start_frame": int(np_p.get("start_frame", 1)),
        "end_frame": int(np_p.get("end_frame", 1000000)),
    }
    return out


def _expr_node_to_recipe(node):
    ep = dict(node.get("params") or {})
    param = str(ep.get("parameter") or "wind_speed")
    raw_nodes = ep.get("nodes") if isinstance(ep.get("nodes"), list) and ep.get("nodes") else ep.get("recipe_nodes")
    if isinstance(raw_nodes, list) and raw_nodes:
        out_id = str(ep.get("output_node") or (raw_nodes[-1].get("id") if isinstance(raw_nodes[-1], dict) else "") or "out")
        return {"parameter": param, "output_node": out_id, "nodes": copy.deepcopy(raw_nodes)}
    cp = str(ep.get("curve_preset") or "STEADY").upper()
    if cp != "STEADY":
        return build_curve_recipe_binding(cp, parameter=param)
    return None


def sync_ir_airflow_to_scene(scene, ir, *, context=None, air_domain_node=None, active_nozzles=None, active_exprs=None):
    """Project AIR_DOMAIN / AIR_NOZZLE / FIELD_EXPR nodes back to ``scene['angelo_airflow_recipe_v1']`` using canonical schemas."""
    if scene is None or not isinstance(ir, dict):
        return None
    active_nodes, in_links, _out_links = _active_graph_maps(ir)
    air_nd = air_domain_node
    if air_nd is None:
        air_nd = next((n for n in active_nodes.values() if str(n.get("type", "")).upper() == "AIR_DOMAIN"), None)
    prev_blob = {}
    if AIRFLOW_RECIPE_PROP in scene:
        try:
            pb = json.loads(str(scene[AIRFLOW_RECIPE_PROP]))
            if isinstance(pb, dict):
                prev_blob = pb
        except (ValueError, TypeError):
            prev_blob = {}
    prev_air = prev_blob.get("airflow") if isinstance(prev_blob.get("airflow"), dict) else {}
    cur_doc = ""
    try:
        import bpy
        cur_doc = str(getattr(bpy.data, "filepath", "") or "")
    except Exception:
        pass
    from pathlib import Path as _P
    def _norm_p_set(vals):
        out_s = set()
        for v in vals:
            if not v: continue
            sv = str(v).strip()
            if not sv: continue
            out_s.add(sv)
            try: out_s.add(str(_P(sv).resolve()))
            except OSError: pass
        return out_s
    foreign_cands = list(prev_blob.get("purged_foreign_cache_paths") or ())
    if "angelo_airflow_cache_doc" in scene and str(scene.get("angelo_airflow_cache_doc") or "") != cur_doc:
        if scene.get("angelo_airflow_cache_v1"):
            foreign_cands.append(scene.get("angelo_airflow_cache_v1"))
    if prev_blob.get("doc_path") is not None and str(prev_blob.get("doc_path")) != cur_doc:
        if prev_air.get("cache_path"):
            foreign_cands.append(prev_air.get("cache_path"))
    foreign_paths = _norm_p_set(foreign_cands)
    if air_nd is None:
        # Even when AIR_DOMAIN is muted/missing, still purge foreign cache_path from any FLOW_VIEW_OUTPUT/AIR_DOMAIN nodes!
        if foreign_paths:
            fv_dirty = False
            for nd_fv in (ir.get("nodes") or ()):
                if isinstance(nd_fv, dict) and nd_fv.get("type") in ("FLOW_VIEW_OUTPUT", "AIR_DOMAIN"):
                    fvp_c = nd_fv.get("params")
                    if isinstance(fvp_c, dict) and fvp_c.get("cache_path") and (_norm_p_set([fvp_c["cache_path"]]) & foreign_paths):
                        fvp_c["cache_path"] = ""
                        fv_dirty = True
            if fv_dirty:
                raw_ir_c = write_scene_pipeline_ir(scene, ir)
                if context is not None and getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
                    context.extras.setdefault("v300_scene_prop_syncs", []).append((PIPELINE_PROP, raw_ir_c))
        return None
    aid = str(air_nd["id"])
    if active_nozzles is None:
        # Strictly obey connected nozzle links (never re-attach disconnected nozzles!).
        active_nozzles = [active_nodes[fn] for fn, _fs, ts in in_links.get(aid, ()) if ts == "nozzles" and active_nodes[fn].get("type") == "AIR_NOZZLE"]
    if active_exprs is None:
        active_exprs = [active_nodes[fn] for fn, _fs, ts in in_links.get(aid, ()) if ts == "field_expr" and active_nodes[fn].get("type") == "FIELD_EXPR"]

    nozzles = [_nozzle_node_to_schema(n) for n in active_nozzles]
    recipes = [rb for n in active_exprs for rb in (_expr_node_to_recipe(n),) if rb is not None]
    raw_air = dict(prev_air)
    raw_air.update(air_nd.get("params") or {})
    # Overlay connected FLOW_VIEW_OUTPUT node settings if present.
    fv_nd = next((active_nodes[tn] for tn, _fs, _ts in _out_links.get(aid, ()) if active_nodes[tn].get("type") == "FLOW_VIEW_OUTPUT"), None)
    if fv_nd is not None:
        fvp = fv_nd.get("params") or {}
        if fvp.get("mode"): raw_air["flow_view_mode"] = str(fvp["mode"]).upper()
        if fvp.get("slice_axis"): raw_air["slice_axis"] = str(fvp["slice_axis"]).upper()
        if fvp.get("slice_fraction") is not None: raw_air["slice_fraction"] = float(fvp["slice_fraction"])
        if fvp.get("keep_for_render") is not None: raw_air["keep_for_render"] = bool(fvp["keep_for_render"])
    raw_air["nozzles"] = nozzles
    if not nozzles:
        raw_air["_no_default_nozzle"] = True
    else:
        raw_air.pop("_no_default_nozzle", None)
    raw_air["recipes"] = recipes
    purged_foreign = set(str(x) for x in (prev_blob.get("purged_foreign_cache_paths") or ()) if x)
    if foreign_paths:
        purged_foreign.update(str(x) for x in foreign_cands if x)
    ir_dirty = False
    if raw_air.get("cache_path") and foreign_paths:
        cand_set = _norm_p_set([raw_air["cache_path"]])
        if cand_set & foreign_paths:
            purged_foreign.update(cand_set)
            raw_air["cache_path"] = None
            if isinstance(air_nd.get("params"), dict) and air_nd["params"].get("cache_path"):
                air_nd["params"]["cache_path"] = ""
                ir_dirty = True
    if foreign_paths:
        for nd_fv in (ir.get("nodes") or ()):
            if isinstance(nd_fv, dict) and nd_fv.get("type") in ("FLOW_VIEW_OUTPUT", "AIR_DOMAIN"):
                fvp_c = nd_fv.get("params")
                if isinstance(fvp_c, dict) and fvp_c.get("cache_path") and (_norm_p_set([fvp_c["cache_path"]]) & foreign_paths):
                    fvp_c["cache_path"] = ""
                    ir_dirty = True
    if ir_dirty:
        raw_ir_clean = write_scene_pipeline_ir(scene, ir)
        if context is not None and getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
            context.extras.setdefault("v300_scene_prop_syncs", []).append((PIPELINE_PROP, raw_ir_clean))
    cfg = resolve_airflow_settings(raw_air)
    # Persist explicitly disconnected placed nozzle object names so Physics card never re-inserts them on graph reopen!
    linked_nz_objs = {str(nz.get("object") or "").strip() for nz in nozzles if nz.get("object")}
    prev_disc = {str(x) for x in (prev_blob.get("disconnected_nozzle_objects") or ()) if x}
    disc_objs = (prev_disc - linked_nz_objs)
    linked_nz_ids = {str(n["id"]) for n in active_nozzles}
    for nd_all in (ir.get("nodes") or ()):
        if isinstance(nd_all, dict) and nd_all.get("type") == "AIR_NOZZLE":
            if str(nd_all.get("id") or "") not in linked_nz_ids or nd_all.get("muted"):
                onm_d = str((nd_all.get("params") or {}).get("object") or "").strip()
                if onm_d and onm_d not in linked_nz_objs:
                    disc_objs.add(onm_d)
    payload = {
        **({k: prev_blob[k] for k in ("participants",) if k in prev_blob}),
        "doc_path": cur_doc,
        "airflow": cfg,
        **({"purged_foreign_cache_paths": sorted(purged_foreign)} if purged_foreign else {}),
        **({"disconnected_nozzle_objects": sorted(disc_objs)} if disc_objs else {}),
        "pipeline_revision": int(ir.get("revision", 1)),
    }
    raw_txt = json.dumps(payload, sort_keys=True)
    scene[AIRFLOW_RECIPE_PROP] = raw_txt
    if context is not None and getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
        context.extras.setdefault("v300_scene_prop_syncs", []).append((AIRFLOW_RECIPE_PROP, raw_txt))
    return cfg


def restore_result_by_id(scene, result_id=None, *, sync_node_tree=True, context=None):
    """Restore a recorded SimulationResult's pipeline snapshot onto the scene."""
    store = read_results_store(scene)
    if not store:
        raise ValueError("No recorded simulation results exist on this scene yet")
    target = None
    if result_id:
        for rec in store:
            if str(rec.get("solve_id")) == str(result_id):
                target = rec
                break
        if target is None:
            raise ValueError(f"Simulation result {result_id!r} not found")
    else:
        target = store[-1]
    snap = target.get("pipeline_snapshot")
    if not isinstance(snap, dict):
        raise ValueError(f"Simulation result {target.get('solve_id')!r} has no pipeline_snapshot")
    restored = copy.deepcopy(snap)
    # Never resurrect a foreign document's cache_path when restoring a result recorded before Save As!
    from .scene_sync import _current_doc_path_safe
    cur_doc_r = _current_doc_path_safe()
    rec_doc = target.get("doc_path")
    foreign_res = (
        (rec_doc is not None and str(rec_doc) != cur_doc_r)
        or (scene is not None and "angelo_airflow_cache_doc" in scene and str(scene.get("angelo_airflow_cache_doc") or "") != cur_doc_r)
    )
    if foreign_res:
        for nd_r in (restored.get("nodes") or ()):
            if isinstance(nd_r, dict) and nd_r.get("type") in ("AIR_DOMAIN", "FLOW_VIEW_OUTPUT"):
                if isinstance(nd_r.get("params"), dict) and nd_r["params"].get("cache_path"):
                    nd_r["params"]["cache_path"] = ""
    cur = read_scene_pipeline_ir(scene)
    restored["revision"] = (int(cur.get("revision", 1)) + 1) if isinstance(cur, dict) else int(restored.get("revision", 1)) + 1
    raw_ir = write_scene_pipeline_ir(scene, restored)
    if context is not None and getattr(context, "track_id", None) is not None and hasattr(context, "extras"):
        context.extras.setdefault("v300_scene_prop_syncs", []).append((PIPELINE_PROP, raw_ir))
    sync_ir_airflow_to_scene(scene, restored, context=context)
    if sync_node_tree:
        try:
            import bpy as _bpy
        except ImportError:
            _bpy = None
        if _bpy is not None:
            from .node_tree import sync_ir_to_nodetree
            sync_ir_to_nodetree(scene, ir=restored)
    return {
        "restored": True,
        "restored_solve_id": target.get("solve_id"),
        "pipeline_revision": restored["revision"],
        "pipeline_digest": compute_pipeline_digest(restored)["graph_digest"],
    }


from .executor import execute_pipeline_graph  # noqa: E402, F401


def handle_sim_pipeline_op(context, operation):
    """Dispatch all 7 unified Pipeline Graph IR & Result operations on ``multiphysics_coupled_sim``."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    op = str(p.get("operation") or "").upper()
    scene = getattr(context, "scene", None)
    is_staged = bool(getattr(context, "track_id", None) is not None and hasattr(context, "extras"))

    if op == "INSPECT_PIPELINE":
        ir = read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene)
        val = validate_pipeline_ir(ir, scene=scene)
        dig = compute_pipeline_digest(ir)
        has_tree = False
        try:
            import bpy
            tname = str(scene.get(SCENE_TREE_PROP) or DEFAULT_SIM_TREE_NAME) if scene is not None else DEFAULT_SIM_TREE_NAME
            has_tree = bpy.data.node_groups.get(tname) is not None
        except Exception:
            pass
        return {
            "operation": op,
            "target_read_only": True,
            "pipeline": ir,
            "validation": val,
            "graph_digest": dig["graph_digest"],
            "node_digests": dig["node_digests"],
            "node_tree_present": has_tree,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "VALIDATE_PIPELINE":
        ir = read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene)
        cand_patch = p.get("pipeline_patch")
        if isinstance(cand_patch, dict) and cand_patch:
            try:
                ir = patch_pipeline_ir(ir, cand_patch)
            except ValueError as exc:
                return {
                    "operation": op, "target_read_only": True, "valid": False,
                    "errors": [str(exc)], "warnings": [],
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
        val = validate_pipeline_ir(ir, scene=scene)
        dig = compute_pipeline_digest(ir)
        return {
            "operation": op, "target_read_only": True,
            "graph_digest": dig["graph_digest"], **val,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "PLAN_SIMULATION":
        ir = read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene)
        plan = plan_simulation(ir, scene=scene)
        return {
            "operation": op, "target_read_only": True, **plan,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "PATCH_PIPELINE":
        patch = p.get("pipeline_patch")
        if not isinstance(patch, dict) or not patch:
            raise RefusalError("PATCH_PIPELINE requires a non-empty pipeline_patch object", code="VALIDATION")
        cur_ir = read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene)
        try:
            next_ir = patch_pipeline_ir(cur_ir, patch)
        except ValueError as exc:
            raise RefusalError(f"PATCH_PIPELINE failed: {exc}", code="VALIDATION") from exc
        raw_ir = write_scene_pipeline_ir(scene, next_ir)
        if is_staged:
            context.extras.setdefault("v300_scene_prop_syncs", []).append((PIPELINE_PROP, raw_ir))
        sync_ir_airflow_to_scene(scene, next_ir, context=context)
        tree_synced = False
        if bool(p.get("sync_node_tree", False)) and not is_staged:
            try:
                import bpy as _bpy
            except ImportError:
                _bpy = None
            if _bpy is not None:
                from .node_tree import sync_ir_to_nodetree
                sync_ir_to_nodetree(scene, ir=next_ir)
                tree_synced = True
        elif bool(p.get("sync_node_tree", False)) and is_staged:
            context.extras["v300_sim_pipeline_sync"] = True
            tree_synced = True
        if hasattr(context, "owned_ids") and hasattr(context, "collection"):
            from ...action_budget import _update_stage
            _update_stage(context)
        dig = compute_pipeline_digest(next_ir)
        return {
            "operation": op, "patched": True, "revision": next_ir["revision"],
            "graph_digest": dig["graph_digest"], "node_count": len(next_ir["nodes"]),
            "link_count": len(next_ir["links"]), "node_tree_synced": tree_synced,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "INSPECT_RESULT":
        store = read_results_store(scene)
        rid = p.get("result_id")
        selected = None
        if rid:
            selected = next((r for r in store if str(r.get("solve_id")) == str(rid)), None)
            if selected is None:
                raise RefusalError(f"INSPECT_RESULT: solve_id {rid!r} not found", code="VALIDATION")
        elif store:
            selected = store[-1]
        return {
            "operation": op, "target_read_only": True,
            "result_count": len(store),
            "solve_ids": [r.get("solve_id") for r in store],
            "result": ({k: v for k, v in selected.items() if k != "pipeline_snapshot"} if selected else None),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "COMPARE_RESULTS":
        store = read_results_store(scene)
        if len(store) < 2:
            raise RefusalError("COMPARE_RESULTS requires at least 2 recorded simulation results", code="VALIDATION")
        ra_id, rb_id = p.get("result_id"), p.get("compare_result_id")
        if ra_id:
            res_a = next((r for r in store if str(r.get("solve_id")) == str(ra_id)), None)
            if res_a is None:
                raise RefusalError(f"COMPARE_RESULTS: result_id {ra_id!r} not found", code="VALIDATION")
        else:
            res_a = store[-2]
        if rb_id:
            res_b = next((r for r in store if str(r.get("solve_id")) == str(rb_id)), None)
            if res_b is None:
                raise RefusalError(f"COMPARE_RESULTS: compare_result_id {rb_id!r} not found", code="VALIDATION")
        else:
            res_b = store[-1]
        return {
            "operation": op, "target_read_only": True,
            **compare_results(res_a, res_b),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    if op == "RESTORE_RESULT":
        try:
            res = restore_result_by_id(
                scene, p.get("result_id"), sync_node_tree=(bool(p.get("sync_node_tree", True)) and not is_staged),
                context=context,
            )
        except ValueError as exc:
            raise RefusalError(f"RESTORE_RESULT failed: {exc}", code="VALIDATION") from exc
        if is_staged and bool(p.get("sync_node_tree", True)):
            context.extras["v300_sim_pipeline_sync"] = True
        if hasattr(context, "owned_ids") and hasattr(context, "collection"):
            from ...action_budget import _update_stage
            _update_stage(context)
        return {"operation": op, **res, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2)}

    raise RefusalError(f"Unsupported simulation pipeline operation {op!r}", code="VALIDATION")
