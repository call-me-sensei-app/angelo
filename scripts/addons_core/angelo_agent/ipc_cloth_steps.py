# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Step the IPC session and collect deformation samples, contact and airflow results."""

import numpy as np
from dataclasses import dataclass
from .ipc_physics_bridge import IpcPhysicsError, ipc_count_crossings
from .ipc_geometry import _eval_obj_world_verts, _measure_stretch_ratios, _safe_inv_xform


@dataclass(slots=True)
class FrameResults:
    active_dev: str
    air_cache_written: dict | None
    baked_local: list
    baked_local_split: list
    baked_local_vel: list
    baked_local_vel_split: list
    baked_world_pos: list
    baked_world_pos_split: list
    baked_world_vel: list
    baked_world_vel_split: list
    coupled_air_summary: dict | None
    cur_pos_split: np.ndarray
    fallback_reason: str
    final_crossed: int
    final_through: int
    frames_with_crossings: int
    last_max_stretch: float
    last_p95_stretch: float
    max_crossed: int
    max_through: int
    min_gap: float
    peak_p95_stretch: float
    peak_stretch: float
    peak_stretch_frame: int
    peak_substeps: int
    solid_vol_ratio: float
    total_parted: int
    total_steps: int
    total_unsolved: int


def simulate_frames(
    *,
    _make_session, _sample_colliders, airflow, any_col_anim, bake_req, body_f0, body_l0, body_t0, body_v0,
    can_step, colliders, dt, exact_crossing_check, fps, fps_base, grav_tuple, has_press, hold, inputs, n_frames,
    obj, pin_bind_local_offsets, pin_bind_vert_ids, pin_target, press_dict, progress_cb, resolver, role_u,
    scene, sim_start_f, sim_targets, slices, track_id, view_layer, waist_hold_bindings, wind_vec,
):
    sess = air_driver = air_cloth_mass = None
    try:
        retain_history = bake_req in ("SHAPE_KEYS", "POINT_CACHE_PC2", "MODIFIER_CACHE")
        need_world_frames = (bake_req == "MODIFIER_CACHE" and track_id is None)
        baked_local = [[] for _ in slices]
        baked_world_pos = [[] for _ in slices]
        baked_world_vel = [[] for _ in slices]
        baked_local_vel = [[] for _ in slices]
        baked_local_split = []
        baked_world_pos_split = []
        baked_world_vel_split = []
        baked_local_vel_split = []

        total_steps = 0
        peak_substeps = 0
        total_unsolved = 0
        max_crossed = 0
        max_through = 0
        final_crossed = 0 if exact_crossing_check else -1
        final_through = 0
        frames_with_crossings = 0
        total_parted = 0
        min_gap = -1.0
        solid_vol_ratio = -1.0
        peak_stretch = 1.0
        peak_stretch_frame = int(sim_start_f)
        peak_p95_stretch = 1.0
        last_max_stretch = 1.0
        last_p95_stretch = 1.0
        active_dev = "cpu"
        fallback_reason = ""
        body_num = 0
        cur_pos_split = inputs.verts.copy()
        cur_vel_split = np.zeros_like(inputs.verts)

        def _record_sample(f_idx, pw_split, vw_split):
            nonlocal baked_local, baked_world_pos, baked_world_vel, baked_local_vel
            nonlocal baked_local_split, baked_world_pos_split, baked_world_vel_split, baked_local_vel_split
            if inputs.orig_vert_map is not None:
                r_inv_t0, t_inv0 = _safe_inv_xform(slices[0][0])
                loc_s = (pw_split @ r_inv_t0 + t_inv0).astype(np.float32)
                lvel_s = (vw_split @ r_inv_t0).astype(np.float32)
                if retain_history:
                    baked_local_split.append(loc_s)
                    if need_world_frames:
                        baked_world_pos_split.append(pw_split.copy())
                        baked_world_vel_split.append(vw_split.copy())
                        baked_local_vel_split.append(lvel_s)
                else:
                    baked_local_split = [loc_s]
                n_orig = slices[0][2] - slices[0][1]
                agg_p = np.zeros((n_orig, 3), dtype=np.float64)
                agg_v = np.zeros((n_orig, 3), dtype=np.float64)
                cnt = np.zeros(n_orig, dtype=np.float64)
                np.add.at(agg_p, inputs.orig_vert_map, pw_split)
                np.add.at(agg_v, inputs.orig_vert_map, vw_split)
                np.add.at(cnt, inputs.orig_vert_map, 1.0)
                pw_unsplit = agg_p / np.maximum(cnt[:, None], 1.0)
                vw_unsplit = agg_v / np.maximum(cnt[:, None], 1.0)
            else:
                pw_unsplit = pw_split
                vw_unsplit = vw_split

            for idx, (t_obj, v0, v1, _t0, _t1) in enumerate(slices):
                r_inv_t, t_inv = _safe_inv_xform(t_obj)
                pw = pw_unsplit[v0:v1]
                vw = vw_unsplit[v0:v1]
                loc_p = (pw @ r_inv_t + t_inv).astype(np.float32)
                if retain_history:
                    baked_local[idx].append(loc_p)
                    if need_world_frames:
                        baked_world_pos[idx].append(pw.copy())
                        baked_world_vel[idx].append(vw.copy())
                        baked_local_vel[idx].append((vw @ r_inv_t).astype(np.float32))
                else:
                    baked_local[idx] = [loc_p]

        # Optional native two-way coupled Eulerian airflow session (Metal/CUDA/HIP/oneAPI/CPU).
        if isinstance(airflow, dict) and bool(airflow.get("enabled", True)):
            from .studios.airflow.coupling import CoupledAirflowDriver
            from .studios.airflow.ops import _resolve_cache_path, record_scene_cache_path
            air_cpath = _resolve_cache_path(
                scene, airflow.get("cache_path"), staged=(track_id is not None), staged_tmp=(track_id is not None),
            )
            part_key = "soft_body" if role_u == "SOFT_BODY" else "cloth"
            air_driver = CoupledAirflowDriver(
                airflow, scene=scene, points_list=[inputs.verts], colliders=colliders,
                fps=fps / max(1e-5, fps_base), start_frame=sim_start_f, frames=n_frames, cache_path=air_cpath,
                participants={part_key: [o.name for o in sim_targets]}, resolver=resolver,
            )
            dg_air0 = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
            air_driver.prime_history(frame=sim_start_f, depsgraph=dg_air0)

        # Compute physical rest-lumped vertex masses whenever airflow OR cross-seam signed folds are active
        # (ensures exact 0.0 N net-force conservation even on unequal-mass cloth when airflow is disabled!).
        if air_driver is not None or (role_u == "CLOTH" and inputs.cross_seam_hinges_all and inputs.orig_vert_map is None):
            from .studios.airflow.coupling import compute_solid_or_cloth_vertex_masses
            rest_for_mass = (
                inputs.rest_verts[inputs.orig_vert_map]
                if (inputs.orig_vert_map is not None and len(inputs.rest_verts) > 0)
                else inputs.rest_verts
            )
            if len(rest_for_mass) != len(inputs.verts):
                rest_for_mass = inputs.verts
            hard_pin_mask = (hold < 0.0)
            air_cloth_mass = compute_solid_or_cloth_vertex_masses(
                rest_for_mass, inputs.tris, fabrics_list=inputs.fabrics_list, fabric_of=inputs.fabric_of,
                solids_list=inputs.solids_list, solid_of=inputs.solid_of, pinned_mask=hard_pin_mask,
            )
            if inputs.mass_arr is not None and len(inputs.mass_arr) == len(air_cloth_mass):
                air_cloth_mass = np.where(hard_pin_mask, 0.0, air_cloth_mass.astype(np.float64) + inputs.mass_arr).astype(np.float32)

        sess = _make_session(body_v0, body_t0, body_f0, body_l0, body_num=body_num)
        active_dev = sess.active_device
        fallback_reason = sess.fallback_reason
        cur_body_n = 0 if body_v0 is None else len(body_v0)
        cur_body_t = 0 if body_t0 is None else len(body_t0)
        cur_body_sig = int(np.sum(body_t0)) if (body_t0 is not None and len(body_t0) > 0) else 0

        # For multi-frame animation caches (MODIFIER_CACHE / SHAPE_KEYS / POINT_CACHE_PC2), frame 0
        # stores the initial rest pose at start_frame (matching Blender clothModifier_do / sbObjectStep
        # skipping framenr == startframe) and steps n_frames - 1 times for start_frame + 1 .. end_frame.
        record_rest_at_zero = bool(retain_history and n_frames > 1)
        if record_rest_at_zero:
            _record_sample(0, cur_pos_split, cur_vel_split)
            if air_driver is not None:
                air_driver.record_initial_frame(sim_start_f)

        step_indices = range(1, n_frames) if record_rest_at_zero else range(n_frames)
        for f_idx in step_indices:
            if progress_cb is not None:
                progress_cb(f_idx, n_frames, active_dev)
            if f_idx == 0 or not any_col_anim:
                bv, bt, bf, bl = body_v0, body_t0, body_f0, body_l0
                if can_step and f_idx > 0:
                    scene.frame_set(sim_start_f + f_idx)
                    frame_changed = True
                    if view_layer is not None:
                        view_layer.update()
            else:
                bv, bt, bf, bl = _sample_colliders(f_idx)
            new_bn = 0 if bv is None else len(bv)
            new_bt = 0 if bt is None else len(bt)
            new_sig = int(np.sum(bt)) if (bt is not None and len(bt) > 0) else 0
            if new_bn != cur_body_n or new_bt != cur_body_t or new_sig != cur_body_sig:
                state_blob = sess.save_state()
                sess.close()
                body_num += 1
                sess = _make_session(bv, bt, bf, bl, body_num=body_num)
                sess.load_state(state_blob)
                cur_body_n, cur_body_t, cur_body_sig = new_bn, new_bt, new_sig

            # Track animated pin targets accurately per frame.
            step_target = None
            if np.any(hold != 0.0) and f_idx > 0 and can_step:
                dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
                if pin_target is not None:
                    step_target = inputs.pin_targets.copy()
                    if pin_bind_vert_ids is not None:
                        pt_w = _eval_obj_world_verts(pin_target, depsgraph=dg, mute_physics=False)
                        for pid, (vi, off_v) in pin_bind_vert_ids.items():
                            if vi < len(pt_w):
                                step_target[pid] = pt_w[vi] + off_v
                    elif pin_bind_local_offsets is not None:
                        pt_mw = np.asarray(pin_target.matrix_world, dtype=np.float64)
                        pt_r_t, pt_t = pt_mw[:3, :3].T, pt_mw[:3, 3]
                        for pid, loc_off in pin_bind_local_offsets.items():
                            step_target[pid] = loc_off @ pt_r_t + pt_t
                elif inputs.orig_vert_map is None and len(slices) == 1:
                    ev = _eval_obj_world_verts(obj, depsgraph=dg, mute_physics=True)
                    if len(ev) == len(inputs.verts):
                        step_target = ev
                # Drive HOLD_WAIST surface-following anchors using barycentric Darboux frames (or legacy vertex fallback).
                if waist_hold_bindings:
                    if step_target is None:
                        step_target = inputs.pin_targets.copy()
                    for t_idx, wb_obj, w_anchors, _w_stiff, _w_damp in waist_hold_bindings:
                        if t_idx >= len(slices):
                            continue
                        _so, v0_s, v1_s, _t0_s, _t1_s = slices[t_idx]
                        wb_w = _eval_obj_world_verts(wb_obj, depsgraph=dg, mute_physics=False)
                        def _eval_darboux(anc_d):
                            btri = anc_d.get("body_tri")
                            bary = anc_d.get("bary")
                            loc_off = anc_d.get("local_offset")
                            if btri is not None and bary is not None and loc_off is not None and len(btri) == 3 and max(int(i) for i in btri) < len(wb_w):
                                p0, p1, p2 = wb_w[int(btri[0])], wb_w[int(btri[1])], wb_w[int(btri[2])]
                                base_p = float(bary[0]) * p0 + float(bary[1]) * p1 + float(bary[2]) * p2
                                e1 = p1 - p0
                                e1_n = float(np.linalg.norm(e1))
                                t_hat = e1 / e1_n if e1_n > 1e-9 else np.array([1.0, 0.0, 0.0])
                                n_raw = np.cross(e1, p2 - p0)
                                n_n = float(np.linalg.norm(n_raw))
                                n_hat = n_raw / n_n if n_n > 1e-9 else np.array([0.0, 0.0, 1.0])
                                b_hat = np.cross(n_hat, t_hat)
                                return base_p + float(loc_off[0]) * t_hat + float(loc_off[1]) * b_hat + float(loc_off[2]) * n_hat
                            bv_i = int(anc_d.get("body_v", -1))
                            off_m = anc_d.get("offset_m") or (0.0, 0.0, 0.0)
                            if 0 <= bv_i < len(wb_w):
                                return wb_w[bv_i] + np.asarray(off_m, dtype=np.float64)
                            return None
                        for anc in w_anchors:
                            lv = int(anc.get("v", -1))
                            gv = v0_s + lv
                            if not (0 <= lv < (v1_s - v0_s) and gv < len(step_target)):
                                continue
                            sub_ancs = anc.get("sub_anchors")
                            if isinstance(sub_ancs, list) and sub_ancs:
                                acc = np.zeros(3, dtype=np.float64)
                                wsum = 0.0
                                for sa in sub_ancs:
                                    if isinstance(sa, dict):
                                        pt_s = _eval_darboux(sa)
                                        ws = max(0.0, float(sa.get("weight", 1.0)))
                                        if pt_s is not None and ws > 1e-12:
                                            acc += ws * pt_s
                                            wsum += ws
                                if wsum > 1e-12:
                                    step_target[gv] = acc / wsum
                                    continue
                            pt_a = _eval_darboux(anc)
                            if pt_a is None:
                                continue
                            anc_b = anc.get("anchor_b")
                            if isinstance(anc_b, dict):
                                pt_b = _eval_darboux(anc_b)
                                if pt_b is not None:
                                    w_b = float(anc.get("interp_weight", 0.5))
                                    step_target[gv] = (1.0 - w_b) * pt_a + w_b * pt_b
                                    continue
                            step_target[gv] = pt_a

            step_pull = None
            step_air_density = 1.225
            step_wind = (float(wind_vec[0]), float(wind_vec[1]), float(wind_vec[2]))
            air_res = None
            if air_driver is not None:
                dg_air = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
                air_driver.snapshot()
                air_res = air_driver.step_frame(
                    frame=sim_start_f + f_idx,
                    dt=dt,
                    sim_time=float(f_idx) * dt,
                    depsgraph=dg_air,
                    cloth_pos=cur_pos_split,
                    cloth_vel=cur_vel_split,
                    cloth_tris=inputs.tris,
                    cloth_vert_mass=air_cloth_mass,
                    auto_commit=False,
                )
                step_pull = air_res["cloth_pull"].astype(np.float64)
                # Disable Physika's uniform one-way air drag when two-way Eulerian drag is active (no double-drag).
                step_air_density = 0.0
                step_wind = (0.0, 0.0, 0.0)

            if role_u == "CLOTH" and inputs.cross_seam_hinges_all and inputs.orig_vert_map is None:
                from .studios.tailor.fold_geometry import eval_cross_seam_fold_pull
                fold_pull = eval_cross_seam_fold_pull(
                    cur_pos_split, cur_vel_split, inputs.cross_seam_hinges_all,
                    vert_mass=(air_cloth_mass if air_cloth_mass is not None else None),
                )
                if fold_pull is not None:
                    step_pull = fold_pull if step_pull is None else (step_pull + fold_pull)

            saved_ipc_blob = sess.save_state() if air_driver is not None else None
            try:
                rep = sess.step(
                    seconds=dt,
                    target=step_target,
                    body=bv,
                    gravity=grav_tuple,
                    wind=step_wind,
                    air=step_air_density,
                    press=press_dict if has_press else None,
                    pull=step_pull,
                )
            except Exception:
                if air_driver is not None:
                    try:
                        air_driver.rollback_step()
                    except Exception:
                        pass
                raise
            if air_driver is not None:
                if rep.get("unsolved", 0) > 0 or (air_res is not None and not air_res["stats"].get("converged", True)):
                    air_driver.rollback_step()
                    if saved_ipc_blob is not None:
                        sess.load_state(saved_ipc_blob)
                    raise IpcPhysicsError(
                        f"Coupled airflow/IPC cloth step rejected at frame {sim_start_f + f_idx} "
                        f"(unsolved={rep.get('unsolved', 0)}, air_converged={air_res['stats'].get('converged') if air_res else None})"
                    )
                air_driver.commit_step()
            active_dev = sess.active_device
            if sess.fallback_reason:
                fallback_reason = sess.fallback_reason
            total_steps += rep["steps"]
            peak_substeps = max(peak_substeps, int(rep["steps"]))
            total_unsolved += rep["unsolved"]
            if rep["crossed"] >= 0:
                final_crossed = rep["crossed"]
                max_crossed = max(max_crossed, rep["crossed"])
                if rep["crossed"] > 0:
                    frames_with_crossings += 1
            if rep["through"] >= 0:
                final_through = rep["through"]
                max_through = max(max_through, rep["through"])
            total_parted = max(total_parted, rep["parted"])
            if rep["gap"] >= 0.0:
                min_gap = rep["gap"] if min_gap < 0.0 else min(min_gap, rep["gap"])

            cur_pos_split, cur_vel_split = sess.read()
            m_str, p95_str = _measure_stretch_ratios(inputs.verts, cur_pos_split, inputs.edge_arr, inputs.rest_edge_lens)
            last_max_stretch, last_p95_stretch = m_str, p95_str
            if m_str > peak_stretch:
                peak_stretch = m_str
                peak_stretch_frame = int(sim_start_f + f_idx)
            peak_p95_stretch = max(peak_p95_stretch, p95_str)
            _record_sample(f_idx, cur_pos_split, cur_vel_split)

        if inputs.solids_list:
            solid_vol_ratio = sess.volume_ratio(0)
        # Always verify exact self-crossings on the matching split topology (cur_pos_split, tris).
        if exact_crossing_check and len(cur_pos_split) > 0:
            checked_final = int(ipc_count_crossings(cur_pos_split, inputs.tris))
            final_crossed = checked_final
            max_crossed = max(max_crossed, checked_final)
            if checked_final > 0 and frames_with_crossings == 0:
                frames_with_crossings = 1
        air_cache_written = None
        coupled_air_summary = None
        if air_driver is not None:
            coupled_air_summary = air_driver.summary()
            if exact_crossing_check and final_crossed > 0:
                coupled_air_summary["cache_published"] = False
                coupled_air_summary["cache_skipped_reason"] = f"crossings_detected ({final_crossed})"
            else:
                # Stage AGAF to temp file WITHOUT replacing live cache until structural mesh baking succeeds!
                air_cache_written = air_driver.finalize_cache(publish=False)
                if air_cache_written is not None:
                    coupled_air_summary["cache_path"] = air_cache_written["path"]
                    coupled_air_summary["cache_bytes"] = air_cache_written["bytes"]
        return FrameResults(
            active_dev=active_dev, air_cache_written=air_cache_written, baked_local=baked_local,
            baked_local_split=baked_local_split, baked_local_vel=baked_local_vel,
            baked_local_vel_split=baked_local_vel_split, baked_world_pos=baked_world_pos,
            baked_world_pos_split=baked_world_pos_split, baked_world_vel=baked_world_vel,
            baked_world_vel_split=baked_world_vel_split, coupled_air_summary=coupled_air_summary,
            cur_pos_split=cur_pos_split, fallback_reason=fallback_reason, final_crossed=final_crossed,
            final_through=final_through, frames_with_crossings=frames_with_crossings,
            last_max_stretch=last_max_stretch, last_p95_stretch=last_p95_stretch, max_crossed=max_crossed,
            max_through=max_through, min_gap=min_gap, peak_p95_stretch=peak_p95_stretch,
            peak_stretch=peak_stretch, peak_stretch_frame=peak_stretch_frame, peak_substeps=peak_substeps,
            solid_vol_ratio=solid_vol_ratio, total_parted=total_parted, total_steps=total_steps,
            total_unsolved=total_unsolved,
        )
    finally:
        if air_driver is not None:
            try:
                air_driver.close()
            except Exception:
                pass
        if sess is not None:
            sess.close()
