# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Simulate and publish Cosserat hair and its coupled airflow."""

import json
import numpy as np
import time
from .deformable_solver_colliders import _extract_evaluated_colliders
from .ipc_physics_bridge import IpcHairSession, IpcPhysicsError
from .ipc_physics_materials import resolve_ipc_hair_fibre
from .ipc_geometry import _is_object_animated, _safe_inv_xform
from .ipc_hair_playback import (
    _COSSERAT_CACHE_PROP, _COSSERAT_REST_PROP, _extract_hair_strands, _install_cosserat_playback_handler,
    _quat_mul_xyzw, _quat_xyzw_from_rot3, _write_hair_local_positions,
)


def run_ipc_cosserat_hair(
    groom_obj,
    scene,
    *,
    colliders=(),
    fibre_preset="HUMAN_HAIR",
    hold_groom=0.65,
    frames=24,
    start_frame=None,
    gravity_z=-9.80665,
    wind=(0.0, 0.0, 0.0),
    gap_mm=1.0,
    compute_backend="AUTO",
    bake_animation=True,
    view_layer=None,
    go_on=None,
    progress_cb=None,
    airflow=None,
    track_id=None,
    resolver=None,
):
    """Simulate strand hair/fur using the direct O(N) banded Cosserat-rod solver with scalp tracking & playback."""
    t0 = time.perf_counter()
    if groom_obj is None or groom_obj.data is None:
        raise ValueError("Cosserat hair simulation requires a valid groom object")

    _safe_inv_xform(groom_obj)
    fps = float(getattr(scene.render, "fps", 24)) if scene is not None else 24.0
    fps_base = float(getattr(scene.render, "fps_base", 1.0)) if scene is not None else 1.0
    dt = max(1e-5, fps_base / max(1.0, fps))
    n_frames = max(1, min(240, int(frames)))

    orig_frame = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0)) if scene is not None else 0.0
    sim_start_f = int(start_frame) if start_frame is not None else (
        int(getattr(scene, "frame_start", orig_frame)) if (scene is not None and bake_animation and n_frames > 1) else orig_frame
    )
    any_anim = _is_object_animated(groom_obj) or any(_is_object_animated(c) for c in (colliders or ()))
    if isinstance(airflow, dict) and bool(airflow.get("enabled", True)) and scene is not None:
        from .studios.airflow.emitters import _lookup_scene_obj
        for _nz in (airflow.get("nozzles") or ()):
            if isinstance(_nz, dict) and _nz.get("object"):
                _no = _lookup_scene_obj(scene, _nz.get("object"), resolver=resolver)
                if _no is not None and _is_object_animated(_no):
                    any_anim = True
                    break
        if not any_anim and getattr(scene, "animation_data", None) is not None:
            if any(
                isinstance(n, dict) and str(n.get("op") or "").upper() == "ATTRIBUTE"
                for r in (airflow.get("recipes") or ()) if isinstance(r, dict)
                for n in (r.get("nodes") or ())
            ):
                any_anim = True
    can_step = bool(scene is not None and hasattr(scene, "frame_set") and (any_anim or n_frames > 1))
    frame_changed = False

    def _sample_body(f_idx):
        nonlocal frame_changed
        if can_step and (f_idx > 0 or sim_start_f != orig_frame or orig_subframe != 0.0):
            scene.frame_set(sim_start_f + f_idx)
            frame_changed = True
            if view_layer is not None:
                view_layer.update()
        if not colliders:
            return None, None
        dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        return _extract_evaluated_colliders(colliders, depsgraph=dg)

    hs = None
    air_driver_h = None
    total_steps = 0
    total_unsolved = 0
    final_through = 0
    avg_rounds = 0.0
    active_dev = "cpu"
    fallback_reason = ""
    baked_local_frames = []

    try:
        bv0, bt0 = _sample_body(0)
        dg0 = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        first, points, thick = _extract_hair_strands(groom_obj, depsgraph=dg0)
        n_hairs = int(len(first) - 1)
        fibre = dict(resolve_ipc_hair_fibre(fibre_preset))
        strand_segs = None
        strand_masses = None
        strand_diam_arr = None
        air_two_way_h = False
        if isinstance(airflow, dict) and bool(airflow.get("enabled", True)):
            from .studios.airflow.coupling import CoupledAirflowDriver, compute_strand_segments_and_masses
            from .studios.airflow.ops import _resolve_cache_path, record_scene_cache_path
            air_cpath_h = _resolve_cache_path(
                scene, airflow.get("cache_path"), staged=(track_id is not None), staged_tmp=(track_id is not None),
            )
            air_driver_h = CoupledAirflowDriver(
                airflow, scene=scene, points_list=[points], colliders=colliders,
                fps=fps / max(1e-5, fps_base), start_frame=sim_start_f, frames=n_frames, cache_path=air_cpath_h,
                participants={"strands": [groom_obj.name]}, resolver=resolver,
            )
            air_driver_h.prime_history(frame=sim_start_f, depsgraph=dg0)
            air_two_way_h = bool(air_driver_h.cfg["two_way"])
            # thick is a dimensionless multiplier (median=1.0), NOT diameter in metres: scale by fibre['diameter'].
            base_diam_m = float(fibre.get("diameter", 74e-6))
            strand_diam_arr = (
                (base_diam_m * np.asarray(thick, dtype=np.float64)).astype(np.float32)
                if (thick is not None and len(thick) == len(points))
                else np.full(len(points), base_diam_m, dtype=np.float32)
            )
            strand_segs, strand_masses = compute_strand_segments_and_masses(
                first, points, diameter_m=base_diam_m, diameters_m=strand_diam_arr,
                density_kg_m3=float(fibre.get("density", 1320.0)),
            )
            if air_two_way_h:
                # Avoid double aerodynamic drag: two-way Eulerian airflow applies exact conservative strand_pull.
                fibre["air"] = 0.0

        # Save rest local positions once (before first Cosserat simulation) for 1-click Reset.
        r_inv0_t, t_inv0 = _safe_inv_xform(groom_obj)
        rest_local = points @ r_inv0_t + t_inv0
        if _COSSERAT_REST_PROP not in groom_obj.data:
            try:
                groom_obj.data[_COSSERAT_REST_PROP] = json.dumps({
                    "first": first.tolist(),
                    "local_pos": np.round(rest_local, 6).tolist(),
                })
            except Exception:
                pass

        # Capture frame-0 root local coordinates and base rotation for animated scalp tracking (`root` + `turn`).
        root_local0 = rest_local[first[:-1]]
        mw0 = np.asarray(groom_obj.matrix_world, dtype=np.float64)
        rot0 = mw0[:3, :3].copy()
        for col_i in range(3):
            cn = float(np.linalg.norm(rot0[:, col_i]))
            if cn > 1e-12:
                rot0[:, col_i] /= cn
        q0_inv = _quat_xyzw_from_rot3(rot0.T)

        def _sample_roots_and_turns():
            mw_cur = np.asarray(groom_obj.matrix_world, dtype=np.float64)
            rot_cur = mw_cur[:3, :3].copy()
            for col_i in range(3):
                cn = float(np.linalg.norm(rot_cur[:, col_i]))
                if cn > 1e-12:
                    rot_cur[:, col_i] /= cn
            roots_w = root_local0 @ mw_cur[:3, :3].T + mw_cur[:3, 3]
            q_cur = _quat_xyzw_from_rot3(rot_cur)
            q_rel = _quat_mul_xyzw(q_cur, q0_inv)
            turns = np.tile(np.asarray(q_rel, dtype=np.float64), (n_hairs, 1))
            return roots_w, turns

        def _make_hair_session(b_v, b_t):
            return IpcHairSession(
                first=first,
                point=points,
                fibre=fibre,
                thick=thick,
                body=b_v,
                body_triangle=b_t,
                hold=float(hold_groom),
                gravity=(0.0, 0.0, float(gravity_z)),
                gap=max(0.0002, float(gap_mm) * 0.001),
                device=compute_backend,
                go_on=go_on,
            )

        hs = _make_hair_session(bv0, bt0)
        active_dev = hs.active_device
        fallback_reason = hs.fallback_reason
        cur_bn = 0 if bv0 is None else len(bv0)
        cur_bt = 0 if bt0 is None else len(bt0)
        w_arr = tuple(float(v) for v in (wind or (0.0, 0.0, 0.0)))
        final_pos = points.copy()
        final_vel = np.zeros_like(points)
        final_local = rest_local.copy()
        coupled_hair_air_summary = None

        if bake_animation and n_frames > 1:
            baked_local_frames.append(rest_local.astype(np.float32))
            if air_driver_h is not None:
                air_driver_h.record_initial_frame(sim_start_f)

        step_range = range(1, n_frames) if (bake_animation and n_frames > 1) else range(n_frames)
        for f_idx in step_range:
            if progress_cb is not None:
                progress_cb(f_idx, n_frames, active_dev)
            bv, bt = (bv0, bt0) if (f_idx == 0 or not any_anim) else _sample_body(f_idx)
            new_bn = 0 if bv is None else len(bv)
            new_bt = 0 if bt is None else len(bt)
            if new_bn != cur_bn or new_bt != cur_bt:
                blob = hs.save_state()
                hs.close()
                hs = _make_hair_session(bv, bt)
                hs.load_state(blob)
                cur_bn, cur_bt = new_bn, new_bt
            roots_w, turns_q = _sample_roots_and_turns() if any_anim else (None, None)
            step_h_pull = None
            step_h_breeze = None
            step_h_wind = w_arr
            ares_h = None
            if air_driver_h is not None:
                dg_ah = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
                air_driver_h.snapshot()
                ares_h = air_driver_h.step_frame(
                    frame=sim_start_f + f_idx,
                    dt=dt,
                    sim_time=float(f_idx) * dt,
                    depsgraph=dg_ah,
                    strand_pos=final_pos,
                    strand_vel=final_vel,
                    strand_segs=strand_segs,
                    strand_diam_m=strand_diam_arr,
                    strand_vert_mass=strand_masses,
                    auto_commit=False,
                )
                if air_two_way_h:
                    step_h_pull = ares_h["strand_pull"].astype(np.float64)
                    step_h_wind = (0.0, 0.0, 0.0)
                else:
                    step_h_breeze = ares_h["strand_breeze"].astype(np.float64)
                    step_h_wind = (0.0, 0.0, 0.0)
            saved_hair_blob = hs.save_state() if air_driver_h is not None else None
            try:
                rep = hs.step(
                    seconds=dt,
                    root=roots_w,
                    turn=turns_q,
                    body=bv if (bv is not None and len(bv) == hs.num_body_points) else None,
                    gravity=(0.0, 0.0, float(gravity_z)),
                    wind=step_h_wind,
                    pull=step_h_pull,
                    breeze=step_h_breeze,
                )
            except Exception:
                if air_driver_h is not None:
                    try:
                        air_driver_h.rollback_step()
                    except Exception:
                        pass
                raise
            if air_driver_h is not None:
                if rep.get("unsolved", 0) > 0 or (ares_h is not None and not ares_h["stats"].get("converged", True)):
                    air_driver_h.rollback_step()
                    if saved_hair_blob is not None:
                        hs.load_state(saved_hair_blob)
                    raise IpcPhysicsError(
                        f"Coupled airflow/Cosserat hair step rejected at frame {sim_start_f + f_idx} "
                        f"(unsolved={rep.get('unsolved', 0)}, air_converged={ares_h['stats'].get('converged') if ares_h else None})"
                    )
                air_driver_h.commit_step()
            total_steps += rep["steps"]
            total_unsolved += rep["unsolved"]
            final_through = rep["through"]
            avg_rounds += rep["rounds"]
            final_pos, final_vel = hs.read()
            r_inv_t, t_inv = _safe_inv_xform(groom_obj)
            final_local = final_pos @ r_inv_t + t_inv
            if bake_animation and n_frames > 1:
                baked_local_frames.append(final_local.astype(np.float32))
        ac_h = None
        if air_driver_h is not None:
            ac_h = air_driver_h.finalize_cache(publish=False)
            coupled_hair_air_summary = air_driver_h.summary()
            if ac_h is not None:
                coupled_hair_air_summary["cache_path"] = ac_h["path"]
                coupled_hair_air_summary["cache_bytes"] = ac_h["bytes"]
    finally:
        if air_driver_h is not None:
            try:
                air_driver_h.close()
            except Exception:
                pass
        if hs is not None:
            hs.close()
        if frame_changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_frame, subframe=orig_subframe)
            if view_layer is not None:
                view_layer.update()

    # Write final pose back to groom (works for CURVES, CURVE POLY/NURBS/BEZIER, and Particle Hair MESH).
    # For unedited procedural Particle Hair (len(orig ps.particles) == 0), Blender discards edits on
    # evaluated depsgraph copies on the next view_layer update — materialize/update a companion
    # Blender 5.3 CURVES object parented to the scalp mesh so simulated strands persist & play back!
    dg_end = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
    output_groom = groom_obj
    try:
        if groom_obj.type == "MESH":
            ps = next((p for p in groom_obj.particle_systems if p.settings.type == "HAIR"), None)
            if ps is not None and len(ps.particles) > 0:
                _write_hair_local_positions(groom_obj, first, final_local, depsgraph=dg_end)
            else:
                import bpy
                from mathutils import Matrix

                out_name = f"{groom_obj.name}_CosseratHair"
                out_obj = bpy.data.objects.get(out_name)
                if out_obj is None or out_obj.type != "CURVES":
                    cd = bpy.data.hair_curves.new(out_name + "_Data")
                    out_obj = bpy.data.objects.new(out_name, cd)
                    target_col = groom_obj.users_collection[0] if groom_obj.users_collection else (scene.collection if scene else bpy.context.scene.collection)
                    target_col.objects.link(out_obj)
                cd = out_obj.data
                counts = [int(first[i + 1] - first[i]) for i in range(len(first) - 1)]
                if len(cd.points) != len(final_local) or len(cd.curves) != len(counts):
                    old_cd = cd
                    cd = bpy.data.hair_curves.new(out_name + "_Data")
                    cd.add_curves(counts)
                    out_obj.data = cd
                    if old_cd.users == 0:
                        bpy.data.hair_curves.remove(old_cd)
                cd.points.foreach_set("position", final_local.astype(np.float32).ravel())
                cd.surface = groom_obj
                cd.update_tag()
                out_obj.parent = groom_obj
                out_obj.matrix_parent_inverse = Matrix.Identity(4)
                out_obj.matrix_basis = Matrix.Identity(4)
                if _COSSERAT_REST_PROP not in cd:
                    cd[_COSSERAT_REST_PROP] = json.dumps({
                        "first": first.tolist(),
                        "local_pos": np.round(rest_local, 6).tolist(),
                    })
                pmod = next((m for m in groom_obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == ps), None)
                if pmod is not None:
                    pmod.show_viewport = False
                output_groom = out_obj
        else:
            _write_hair_local_positions(groom_obj, first, final_local, depsgraph=dg_end)
    except Exception:
        if ac_h is not None and callable(ac_h.get("abort")):
            ac_h["abort"]()
        raise

    # Store playable per-frame animation cache when baking > 1 frame; abort staged airflow cache on failure!
    animation_stored = False
    if bake_animation and len(baked_local_frames) > 1:
        try:
            if output_groom.type == "CURVES" and len(output_groom.data.points) == len(final_local) and len(final_local) <= 25000:
                output_groom.data[_COSSERAT_CACHE_PROP] = json.dumps({
                    "start_frame": int(sim_start_f),
                    "frames": [np.round(fr, 5).tolist() for fr in baked_local_frames],
                })
                _install_cosserat_playback_handler()
                animation_stored = True
            elif output_groom.type == "CURVE":
                if output_groom.data.shape_keys is None:
                    output_groom.shape_key_add(name="Basis", from_mix=False)
                sks = output_groom.data.shape_keys
                for old_kb in [k for k in list(sks.key_blocks) if k.name.startswith("AngeloCosserat_F")]:
                    output_groom.shape_key_remove(old_kb)
                sk_idx_map, sk_cursor = [], 0
                for sp in getattr(output_groom.data, "splines", ()):
                    pts_sp = sp.bezier_points if getattr(sp, "type", "") == "BEZIER" else getattr(sp, "points", ())
                    n_sp = len(pts_sp)
                    if n_sp >= 2:
                        sk_idx_map.extend(range(sk_cursor, sk_cursor + n_sp))
                    sk_cursor += n_sp
                kf_inserted = 0
                for fi, fr_loc in enumerate(baked_local_frames):
                    f = sim_start_f + fi
                    sk = output_groom.shape_key_add(name=f"AngeloCosserat_F{f:04d}", from_mix=False)
                    if len(sk.data) == len(fr_loc):
                        for pi in range(len(fr_loc)):
                            xyz = fr_loc[pi]
                            sk.data[pi].co = (float(xyz[0]), float(xyz[1]), float(xyz[2]))
                    elif len(sk_idx_map) == len(fr_loc) and sk_cursor == len(sk.data):
                        for pi, ski in enumerate(sk_idx_map):
                            xyz = fr_loc[pi]
                            sk.data[ski].co = (float(xyz[0]), float(xyz[1]), float(xyz[2]))
                    else:
                        raise RuntimeError(
                            f"Cosserat CURVE shape-key point mismatch on {output_groom.name!r} "
                            f"(shape_key={len(sk.data)}, simulated={len(fr_loc)}, mapped={len(sk_idx_map)})"
                        )
                    for kf, val in ((f - 1, 0.0), (f, 1.0), (f + 1, 0.0)):
                        sk.value = val
                        if not sk.keyframe_insert(data_path="value", frame=kf):
                            raise RuntimeError(f"Failed to insert Cosserat hair keyframe on {output_groom.name!r} at frame {kf}")
                        kf_inserted += 1
                if kf_inserted == 0:
                    raise RuntimeError(f"Cosserat CURVE playback bake inserted 0 keyframes on {output_groom.name!r}")
                if len(sks.key_blocks) > 1:
                    sks.key_blocks[-1].value = 1.0
                animation_stored = True
        except Exception:
            if ac_h is not None and callable(ac_h.get("abort")):
                ac_h["abort"]()
            raise

    hair_air_stage = None
    if ac_h is not None:
        if track_id is None:
            try:
                def _rec_hair_air():
                    if scene is not None:
                        from .studios.airflow.ops import record_scene_cache_path
                        record_scene_cache_path(scene, ac_h["path"])
                if callable(ac_h.get("commit")):
                    ac_h["commit"](after_replace=_rec_hair_air)
                else:
                    _rec_hair_air()
            except Exception:
                if callable(ac_h.get("abort")):
                    ac_h["abort"]()
                raise
        elif ac_h.get("tmp_path"):
            from .studios.airflow.ops import _resolve_cache_path
            live_dst_h = _resolve_cache_path(scene, (airflow or {}).get("cache_path"), staged=False)
            hair_air_stage = {
                "tmp_path": ac_h["tmp_path"],
                "dest_path": str(live_dst_h),
                "orig_cache_path": str(ac_h.get("path") or ""),
                "explicit_path": str((airflow or {}).get("cache_path") or ""),
            }
        elif callable(ac_h.get("abort")):
            ac_h["abort"]()

    return {
        "status": "WARNING" if (total_unsolved > 0 or final_through > 0) else "VERIFIED",
        "solver_mode": "COSSERAT_IPC",
        "groom_object": groom_obj.name,
        "output_groom_object": output_groom.name,
        "groom_type": groom_obj.type,
        "hair_count": int(len(first) - 1),
        "point_count": int(len(points)),
        "frames": n_frames,
        "frame_start": int(sim_start_f),
        "frame_end": int(sim_start_f + n_frames - 1),
        "animation_cached": bool(animation_stored),
        "fibre_preset": str(fibre_preset).upper(),
        "hold_groom": float(hold_groom),
        "device": active_dev,
        "device_reason": fallback_reason or f"SELECTED_{active_dev.upper()}",
        "steps": int(total_steps),
        "unsolved": int(total_unsolved),
        "through": int(final_through),
        "mean_rounds": round(avg_rounds / max(1, len(step_range)), 2),
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        **({"coupled_airflow": coupled_hair_air_summary} if coupled_hair_air_summary is not None else {}),
        **({"_air_cache_stage": hair_air_stage} if hair_air_stage is not None else {}),
    }
