# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Publish solved geometry, playback and coupled airflow after simulation."""

import json
import numpy as np
import time
from .deformable_solver_helpers import bake_sim_frames_to_object, ensure_rest_shape_key
from .deformable_solver_spec import DEFORMABLE_META_PROP
from .ipc_pointcache import _attach_blender_modifier_cache
from .garment_sewing_helpers import remove_loose_edges_from_object
from .ipc_geometry import _commit_split_tear_topology, _measure_seam_gaps_mm


def publish_cloth_bake(
    *,
    _deferred_airflow_commits, airflow, bake_req, cache_dir, colliders, compute_backend, coupled, dt,
    exact_crossing_check, ignored_parameters, inputs, loose_edge_filter, modifier_ref, n_frames, obj,
    preflight_targets, press_dict, publish_airflow_cache, remove_loose_edges, results, role_u, scene,
    sim_start_f, slices, solver_routing_reason, stitch_stiffness, t0, track_id, use_floor,
):
    # Measure real seam gaps & torn face count on final split state.
    max_seam_gap_mm, mean_seam_gap_mm = _measure_seam_gaps_mm(results.cur_pos_split, inputs.seam_edges)
    materialized_tear = False
    torn_faces = 0
    if inputs.orig_vert_map is not None and len(inputs.seam_edges) > 0 and results.total_parted > 0:
        # Count separated tear seam vertices (gap > 0.1 mm) and commit real split topology on obj.data.
        gaps_m = np.linalg.norm(results.cur_pos_split[inputs.seam_edges[:, 0]] - results.cur_pos_split[inputs.seam_edges[:, 1]], axis=1)
        parted_mask = gaps_m > 1e-4
        if np.any(parted_mask):
            parted_verts = set(int(v) for pair in inputs.seam_edges[parted_mask] for v in pair)
            torn_faces = int(sum(1 for a, b, c in inputs.tris if (int(a) in parted_verts or int(b) in parted_verts or int(c) in parted_verts)))
        if inputs.tear_edge_keys:
            new_n = _commit_split_tear_topology(obj, inputs.tear_edge_keys)
            if new_n == len(results.cur_pos_split):
                materialized_tear = True

    # Bake results to Blender target(s); publish staged AGAF cache atomically ONLY after baking succeeds!
    primary_bake = ("APPLY_FRAME", "", 0)
    cache_is_temporary = False
    loose_removed = 0
    try:
        for idx, (t_obj, _v0, _v1, _t0, _t1) in enumerate(slices):
            use_split_frames = (idx == 0 and materialized_tear)
            loc_frames = results.baked_local_split if use_split_frames else results.baked_local[idx]
            wpos_frames = results.baked_world_pos_split if use_split_frames else results.baked_world_pos[idx]
            wvel_frames = results.baked_world_vel_split if use_split_frames else results.baked_world_vel[idx]
            lvel_frames = results.baked_local_vel_split if use_split_frames else results.baked_local_vel[idx]

            if bake_req == "MODIFIER_CACHE" and track_id is None:
                b_mode, b_path, b_cnt, b_temp = _attach_blender_modifier_cache(
                    t_obj,
                    scene,
                    wpos_frames,
                    wvel_frames,
                    frames_pos_local=loc_frames,
                    frames_vel_local=lvel_frames,
                    role=role_u,
                    cache_dir=cache_dir,
                    start_frame=sim_start_f,
                    dt_seconds=dt,
                    preflight_target=preflight_targets.get(idx),
                    mod=modifier_ref if idx == 0 else None,
                )
                b_res = (b_mode, b_path, b_cnt)
                if idx == 0:
                    cache_is_temporary = b_temp
                ensure_rest_shape_key(t_obj)
            else:
                eff_mode = "SHAPE_KEYS" if bake_req == "MODIFIER_CACHE" else bake_req
                b_res = bake_sim_frames_to_object(
                    t_obj,
                    scene,
                    loc_frames,
                    bake_mode=eff_mode,
                    cache_dir=cache_dir,
                    track_id=track_id,
                    start_frame=sim_start_f,
                )
                # In staged SHAPE_KEYS fallback for MODIFIER_CACHE / BAKE_MODIFIER, mute active physics modifier
                # so Blender never double-simulates on top of baked shape keys.
                if bake_req == "MODIFIER_CACHE" and track_id is not None:
                    m_type = "SOFT_BODY" if role_u == "SOFT_BODY" else "CLOTH"
                    for m in t_obj.modifiers:
                        if m.type == m_type:
                            m.show_viewport = False
                            m.show_render = False
            if idx == 0:
                primary_bake = b_res
            if remove_loose_edges and b_res[0] in ("APPLY_FRAME", "SHAPE_KEYS") and role_u == "CLOTH":
                loose_removed += remove_loose_edges_from_object(t_obj, loose_edge_filter=loose_edge_filter)
    except Exception:
        if results.air_cache_written is not None and callable(results.air_cache_written.get("abort")):
            results.air_cache_written["abort"]()
        raise

    bake_u, cache_path, keys_or_files = primary_bake
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    sim_status = (
        "WARNING"
        if (
            results.total_unsolved > 0
            or results.max_through > 0
            or results.final_through > 0
            or (results.final_crossed is not None and results.final_crossed > 0)
            or (results.max_crossed is not None and results.max_crossed > 0)
            or (len(results.cur_pos_split) > 0 and not bool(np.all(np.isfinite(results.cur_pos_split))))
        )
        else "VERIFIED"
    )
    meta = {
        "status": sim_status,
        "solver_mode": "IPC_EXACT",
        "solver_routing_reason": str(solver_routing_reason or "IPC_EXACT"),
        "role": role_u,
        "frames": n_frames,
        "frame_start": int(sim_start_f),
        "frame_end": int(sim_start_f + n_frames - 1),
        "bake_mode": bake_u,
        "bake_mode_effective": bake_u,
        "cache_is_temporary": bool(cache_is_temporary),
        "coupled_targets_count": len(coupled),
        "collider_count": len(colliders),
        "peak_substeps": int(results.peak_substeps),
        "ipc_total_substeps": int(results.total_steps),
        "ipc_unsolved_steps": int(results.total_unsolved),
        "ipc_crossing_pairs_final": int(results.final_crossed) if exact_crossing_check else None,
        "ipc_max_crossing_pairs": int(results.max_crossed) if exact_crossing_check else None,
        "ipc_body_penetrations": int(results.final_through),
        "ipc_max_body_penetrations": int(results.max_through),
        "ipc_parted_seams": int(results.total_parted),
        "tear_topology_materialized": bool(materialized_tear),
        "ipc_min_gap_m": round(float(results.min_gap), 6) if results.min_gap >= 0.0 else None,
        "fold_memory": round(inputs.eff_fold_mem_req, 4),
        "fold_memory_mode": (
            "LOCALIZED_CREASE" if (inputs.eff_fold_mem_req > 0.0 and inputs.crease_triangles_locked > 0)
            else ("GLOBAL_FALLBACK" if inputs.eff_fold_mem_req > 0.0 else "NONE")
        ),
        "stiffness_scale": round(inputs.eff_stiff_scale, 4),
        "crease_triangles_locked": int(inputs.crease_triangles_locked),
        "uv_grain_active": bool(inputs.grain_arr is not None),
        "solid_interior_faces": int(inputs.solid_interior_faces),
        "solid_volume_ratio": round(float(results.solid_vol_ratio), 5) if results.solid_vol_ratio >= 0.0 else None,
        "solid_fallback_to_sheet": bool(inputs.solid_fallback_to_sheet),
        "pneumatic_pressure_pa": float(press_dict.get("pressure", 0.0)),
        "pneumatic_gas_pa": float(press_dict.get("gas", 0.0)),
        "dat_truncations": 0,
        "torn_faces": int(torn_faces),
        "max_stretch_ratio": round(float(results.last_max_stretch), 4),
        "peak_stretch_ratio": round(float(results.peak_stretch), 4),
        "peak_stretch_frame": int(results.peak_stretch_frame),
        "p95_stretch_ratio": round(float(results.last_p95_stretch), 4),
        "peak_p95_stretch_ratio": round(float(results.peak_p95_stretch), 4),
        "crossing_edges_final": int(results.final_crossed) if exact_crossing_check else None,
        "max_crossing_edges": int(results.max_crossed) if exact_crossing_check else None,
        "frames_with_crossings": int(results.frames_with_crossings),
        "tet_count": int(inputs.solid_interior_faces),
        "loose_stitch_edges": int(len(inputs.seam_edges)),
        "loose_edges_removed": int(loose_removed),
        "seams_ramped": False,
        "has_floor_effective": bool(use_floor),
        "effective_stitch_stiffness": float(stitch_stiffness),
        "max_seam_gap_mm": round(float(max_seam_gap_mm), 3),
        "mean_seam_gap_mm": round(float(mean_seam_gap_mm), 3),
        "neural_weights_active": False,
        "requested_backend": str(compute_backend or "AUTO").upper(),
        "effective_backend": f"IPC_{results.active_dev.upper()}",
        "compute_backend": f"IPC_{results.active_dev.upper()}",
        "ipc_device": results.active_dev,
        "device_reason": results.fallback_reason or f"SELECTED_{results.active_dev.upper()}",
        "fallback_reason": results.fallback_reason,
        "ignored_parameters": list(ignored_parameters),
        "device_name": f"Exact IPC ({results.active_dev})",
        "step_ms": round(elapsed_ms / max(1, n_frames), 2),
        "total_ms": elapsed_ms,
        "local_sleep_steps": 0,
        "local_sleep_active": False,
        "local_sleep_note": "",
        "slept_frames": 0,
        "is_sleeping": False,
        "shape_keys_written": int(keys_or_files) if bake_u == "SHAPE_KEYS" else 0,
        "cache_frames_written": int(keys_or_files) if bake_u == "MODIFIER_CACHE" else 0,
        "cache_path": cache_path,
        "separate_flat_rest": bool(inputs.any_separate_start),
        **({"tailor_physics": inputs.tailor_summary} if inputs.tailor_summary else {}),
        **({"coupled_airflow": results.coupled_air_summary} if results.coupled_air_summary is not None else {}),
    }
    try:
        for t_obj, _v0, _v1, _t0, _t1 in slices:
            t_obj.data[DEFORMABLE_META_PROP] = json.dumps(meta)
        # Publish AGAF file & scene airflow cache path atomically ONLY after baking AND metadata persistence succeed!
        if results.air_cache_written is not None:
            if exact_crossing_check and results.final_crossed > 0:
                if callable(results.air_cache_written.get("abort")):
                    results.air_cache_written["abort"]()
            elif not publish_airflow_cache and isinstance(_deferred_airflow_commits, list):
                _deferred_airflow_commits.append((results.air_cache_written, scene))
            elif track_id is None and publish_airflow_cache:
                def _rec_air_scene():
                    if scene is not None:
                        from .studios.airflow.ops import record_scene_cache_path
                        record_scene_cache_path(scene, results.air_cache_written["path"])
                if callable(results.air_cache_written.get("commit")):
                    results.air_cache_written["commit"](after_replace=_rec_air_scene)
                else:
                    _rec_air_scene()
            elif track_id is not None and publish_airflow_cache and results.air_cache_written.get("tmp_path"):
                from .studios.airflow.ops import _resolve_cache_path
                live_dst = _resolve_cache_path(scene, (airflow or {}).get("cache_path"), staged=False)
                meta["_air_cache_stage"] = {
                    "tmp_path": results.air_cache_written["tmp_path"],
                    "dest_path": str(live_dst),
                    "orig_cache_path": str(results.air_cache_written.get("path") or ""),
                    "explicit_path": str((airflow or {}).get("cache_path") or ""),
                }
            elif callable(results.air_cache_written.get("abort")):
                results.air_cache_written["abort"]()
    except Exception:
        if results.air_cache_written is not None and callable(results.air_cache_written.get("abort")):
            results.air_cache_written["abort"]()
        raise
    return meta
