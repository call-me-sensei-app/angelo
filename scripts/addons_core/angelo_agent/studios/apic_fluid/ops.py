# SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""High-level orchestration for Sparse-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam."""

import json
import math
from pathlib import Path
import time

import uuid

import bmesh
import bpy
import numpy as np

from ...gpu_sim_apic_fluid_bridge import (
    ApicFluidSession,
    SteamSimSession,
    apic_backend_summary,
    apic_native_available,
)
from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...v300_path_guard import require_write_path, safe_filename
from ..sim_cache.store import SimCacheStore
from .bubbles import simulate_surface_bubbles_sequence
from .presets import (
    resolve_container_profile,
    resolve_liquid_preset,
    resolve_quality_tier,
)
from .usd_export import (
    build_liquid_preset_material,
    build_surface_bubbles_material,
    build_vessel_material,
    materialize_static_mesh_frame,
    materialize_usdc_animated_mesh,
    write_animated_mesh_usdc,
)


def _scene_fps(scene):
    raw_fps = float(getattr(getattr(scene, "render", None), "fps", 24.0) or 24.0)
    fps_base = float(getattr(getattr(scene, "render", None), "fps_base", 1.0) or 1.0)
    return max(1.0, raw_fps / max(1e-6, fps_base))


def _extract_mesh_triangles(objs, depsgraph=None):
    tris = []
    for co in objs or ():
        if co is None or co.type != "MESH":
            continue
        eval_obj = co.evaluated_get(depsgraph) if depsgraph is not None else co
        tmp_mesh = None
        try:
            me = eval_obj.to_mesh() if depsgraph is not None else co.data
            if depsgraph is not None:
                tmp_mesh = me
            if me is None or len(me.vertices) == 0:
                continue
            bm = bmesh.new()
            bm.from_mesh(me)
            bmesh.ops.transform(bm, matrix=eval_obj.matrix_world, verts=bm.verts)
            if eval_obj.matrix_world.determinant() < 0.0:
                bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
            bmesh.ops.triangulate(bm, faces=list(bm.faces))
            for f in bm.faces:
                if len(f.verts) == 3:
                    tris.append([c for v in f.verts for c in (v.co.x, v.co.y, v.co.z)])
            bm.free()
        finally:
            if tmp_mesh is not None:
                try:
                    eval_obj.to_mesh_clear()
                except Exception:
                    pass
    return np.asarray(tris, dtype=np.float32) if tris else None


def _compute_fresh_attribute(verts, impact_xy, pool_z, pool_radius_m, age=None, pool_valid=True):
    if len(verts) == 0:
        return np.zeros((0,), dtype=np.float32)
    dx = verts[:, 0] - float(impact_xy[0])
    dy = verts[:, 1] - float(impact_xy[1])
    r = np.hypot(dx, dy)
    r_ref = max(0.004, float(pool_radius_m) * 0.65)
    spatial = np.exp(-r / r_ref)
    if age is not None and len(age) == len(verts):
        age_arr = np.maximum(0.0, np.asarray(age, dtype=np.float32))
        temporal = np.exp(-age_arr / 0.85)
        fresh = 0.55 * temporal + 0.45 * spatial
    else:
        fresh = spatial
    if pool_valid:
        above = np.clip((verts[:, 2] - float(pool_z)) / max(0.003, r_ref * 0.25), 0.0, 1.0)
        return np.clip(np.maximum(fresh, above), 0.0, 1.0).astype(np.float32)
    return np.clip(fresh, 0.0, 1.0).astype(np.float32)


def _build_lathe_mesh_object(scene, name, rings, center_xy=(0.0, 0.0), segs=48, profile_name="ESPRESSO_CUP"):
    """Optional helper: create clean Blender vessel mesh matching analytic lathe container profile."""
    if not rings or len(rings) < 2:
        return None
    ang = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    ca, sa = np.cos(ang), np.sin(ang)
    cx, cy = float(center_xy[0]), float(center_xy[1])
    bm = bmesh.new()
    # Profile loop: inner center bottom -> inner wall up -> rim -> outer wall down -> outer base center.
    prof = [(0.0, float(rings[0][2]))]
    for ri, _ro, zm in rings:
        prof.append((float(ri), float(zm)))
    for _ri, ro, zm in reversed(rings):
        prof.append((float(ro), float(zm)))
    prof.append((0.0, max(0.0, float(rings[0][2]) - 0.005)))

    ring_verts = []
    for r_val, z_val in prof:
        if r_val <= 1e-6:
            v = bm.verts.new((cx, cy, z_val))
            ring_verts.append([v] * segs)
        else:
            ring_verts.append([bm.verts.new((cx + r_val * float(ca[i]), cy + r_val * float(sa[i]), z_val)) for i in range(segs)])
    bm.verts.ensure_lookup_table()
    for r_i in range(len(ring_verts) - 1):
        ra, rb = ring_verts[r_i], ring_verts[r_i + 1]
        for i in range(segs):
            j = (i + 1) % segs
            pts = [ra[i], ra[j], rb[j], rb[i]]
            uniq = []
            for p in pts:
                if p not in uniq:
                    uniq.append(p)
            if len(uniq) >= 3:
                try:
                    bm.faces.new(uniq)
                except ValueError:
                    pass
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    obj = bpy.data.objects.new(name, me)
    vmat = build_vessel_material(name, profile_name=profile_name)
    obj.data.materials.append(vmat)
    scene.collection.objects.link(obj)
    return obj


def resolve_apic_config(p):
    """Single source of truth for preset-first & quality-tier APIC configuration (used by ops & UI)."""
    preset_name = str(p.get("preset") or "CUSTOM").upper()
    pspec = resolve_liquid_preset(preset_name)
    tier_name = str(p.get("quality_tier") or "CUSTOM").upper()
    tier = resolve_quality_tier(tier_name)

    raw_em = p.get("emitter_mode")
    emitter_mode = str(raw_em if raw_em is not None else pspec.get("default_emitter_mode", "BLOCK")).upper()

    raw_cp = p.get("container_profile")
    container_prof_name = str(raw_cp if raw_cp is not None else pspec.get("default_container_profile", "NONE")).upper()

    raw_bounds = p.get("domain_bounds")
    if raw_bounds is None:
        bounds = list(pspec.get("default_domain_bounds") or [-1.2, -1.2, 0.0, 1.2, 1.2, 2.6])
    else:
        bounds = [float(v) for v in raw_bounds]
        # Guard legacy untouched room-scale sentinel when caller explicitly chose a centimetre preset.
        if preset_name != "CUSTOM" and bounds in ([-1.2, -1.2, 0.0, 1.2, 1.2, 2.6], [-1.2, -1.2, 0.0, 1.2, 1.2, 2.4]):
            bounds = list(pspec.get("default_domain_bounds") or bounds)
    bmin = tuple(float(v) for v in bounds[:3])
    bmax = tuple(float(v) for v in bounds[3:6])
    span = [max(1e-4, bmax[i] - bmin[i]) for i in range(3)]
    max_span = max(span)

    raw_pc = p.get("particle_count")
    if raw_pc is not None:
        max_particles = int(max(16, min(5000000, int(raw_pc))))
    elif tier is not None:
        max_particles = int(tier["particle_count"])
    else:
        max_particles = int(pspec.get("default_particle_count", 4096))

    raw_frames = p.get("frames")
    if raw_frames is not None:
        frames = int(max(1, min(600, int(raw_frames))))
    elif tier is not None:
        frames = int(tier["frames"])
    else:
        frames = int(pspec.get("default_frames", 24))

    cell_m = p.get("cell_size_m")
    if cell_m is not None and float(cell_m) > 0.0:
        dx = max(0.0002, min(0.25, float(cell_m)))
    elif preset_name != "CUSTOM" and pspec.get("default_cell_size_m"):
        scale = float(tier["cell_size_scale"]) if tier is not None else 1.0
        dx = float(pspec["default_cell_size_m"]) * scale
        dx = max(max_span / 512.0, min(max_span / 12.0, dx))
    else:
        vol_est = span[0] * span[1] * span[2] * 0.25
        target_cells = max(4096.0, float(max_particles) / 8.0)
        dx_est = (vol_est / target_cells) ** (1.0 / 3.0)
        dx = max(max_span / 256.0, min(max_span / 16.0, dx_est))

    raw_mt = p.get("max_tiles")
    max_tiles = int(max(64, min(32768, int(raw_mt if raw_mt is not None else (tier["max_tiles"] if tier else 6500)))))
    raw_mg = p.get("mgpcg_max_iters")
    mgpcg_iters = int(max(4, min(100, int(raw_mg if raw_mg is not None else (tier["mgpcg_iters"] if tier else 20)))))

    surf_tension = float(p["surface_tension"]) if p.get("surface_tension") is not None else float(pspec["surface_tension"])
    kvisc = p.get("kinematic_viscosity")
    if kvisc is None:
        if preset_name == "CUSTOM":
            kvisc = float(p.get("viscosity", 0.04)) * 1.5e-4
        else:
            kvisc = float(pspec["kinematic_viscosity"])
    else:
        kvisc = float(kvisc)

    raw_rd = p.get("rest_density")
    rest_density = float(raw_rd if raw_rd is not None else pspec.get("rest_density", 1000.0))

    inflow_pos = list(p.get("inflow_pos") or pspec.get("default_inflow_pos") or [
        0.5 * (bmin[0] + bmax[0]), 0.5 * (bmin[1] + bmax[1]), bmin[2] + 0.85 * span[2],
    ])
    inflow_r = float(p.get("inflow_radius_m") or pspec.get("default_inflow_radius_m") or max(dx * 2.2, min(span[0], span[1]) * 0.07))
    inflow_vel = list(p.get("inflow_vel") or pspec.get("default_inflow_vel") or [0.0, 0.0, -0.45])
    flow_ml_s = p.get("flow_rate_ml_s")
    if flow_ml_s is None:
        if "default_flow_rate_ml_s" in pspec:
            flow_m3_s = float(pspec["default_flow_rate_ml_s"]) * 1e-6
        else:
            flow_m3_s = math.pi * (inflow_r ** 2) * max(0.2, abs(float(inflow_vel[2])))
    else:
        flow_m3_s = max(0.0, float(flow_ml_s)) * 1e-6

    raw_fl = p.get("flutter")
    flutter_amp = float(raw_fl if raw_fl is not None else pspec.get("default_flutter", 0.05))

    return {
        "preset_name": preset_name,
        "quality_tier": tier_name,
        "preset": pspec,
        "emitter_mode": emitter_mode,
        "bmin": bmin,
        "bmax": bmax,
        "span": span,
        "dx": float(dx),
        "frames": frames,
        "max_particles": max_particles,
        "max_tiles": max_tiles,
        "mgpcg_max_iters": mgpcg_iters,
        "surface_tension": surf_tension,
        "kinematic_viscosity": kvisc,
        "foam_viscosity": float(pspec.get("foam_viscosity", kvisc)),
        "foam_drag_linear": float(pspec.get("foam_drag_linear", 0.0)),
        "foam_drag_quad": float(pspec.get("foam_drag_quad", 0.0)),
        "foam_reach_m": float(pspec.get("foam_reach_m", max(dx * 3.0, 0.003))),
        "rest_density": rest_density,
        "inflow_pos": tuple(float(v) for v in inflow_pos),
        "inflow_radius_m": inflow_r,
        "inflow_vel": tuple(float(v) for v in inflow_vel),
        "flow_rate_m3_s": flow_m3_s,
        "flutter_amp": flutter_amp,
        "container_profile_name": container_prof_name,
        "container_rings": resolve_container_profile(container_prof_name),
        "backend": str(p.get("backend") or "AUTO").upper(),
    }


_resolve_apic_params = resolve_apic_config


def run_apic_liquid_pipeline(context, operation, colliders=()):
    """Execute Sparse 8x8x8-Tiled APIC liquid simulation, animated USD mesh export, and optional container/bubbles."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    scene = context.scene
    fps = _scene_fps(scene)
    frame_dt = 1.0 / max(1.0, fps)
    cfg = resolve_apic_config(p)
    is_preview = str(getattr(context, "mode", "") or "").upper() == "PREVIEW"
    frames = min(cfg["frames"], 4) if is_preview else cfg["frames"]
    max_particles = min(cfg["max_particles"], 4096) if is_preview else cfg["max_particles"]
    frame_start = int(p.get("frame_start", 1))
    liq_name = str(p.get("liquid_name") or "Angelo_Liquid")
    cache_seq = False if is_preview else (bool(p.get("cache_sequence", False)) or bool(p.get("output_dir")))
    build_mesh = bool(p.get("surface_mesh", True))
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")

    if not apic_native_available():
        return None  # Caller decides whether to refuse or fallback.

    out_root = None
    if cache_seq:
        out_root = require_write_path(p.get("output_dir") or resolve_project_output_dir("Exports/SimCache"))

    depsgraph = None
    try:
        depsgraph = bpy.context.evaluated_depsgraph_get() if hasattr(bpy, "context") and bpy.context else None
    except Exception:
        depsgraph = None
    col_tris = _extract_mesh_triangles(colliders, depsgraph=depsgraph)
    center_xy = (0.5 * (cfg["bmin"][0] + cfg["bmax"][0]), 0.5 * (cfg["bmin"][1] + cfg["bmax"][1]))
    pool_radius = (
        max(r[0] for r in cfg["container_rings"])
        if cfg["container_rings"]
        else 0.42 * min(cfg["span"][0], cfg["span"][1])
    )

    frame_meshes = []
    pool_levels = []
    pool_valid_mask = []
    last_stats = {}
    total_collider_hits = 0
    last_pos = np.zeros((0, 3), dtype=np.float32)
    last_vel = np.zeros((0, 3), dtype=np.float32)
    inflow_start = int(p["inflow_start_frame"]) if p.get("inflow_start_frame") is not None else frame_start
    inflow_end = int(p["inflow_end_frame"]) if p.get("inflow_end_frame") is not None else (frame_start + frames - 1)
    max_substeps = int(max(1, min(256, int(p.get("max_substeps", 48)))))

    with ApicFluidSession(
        domain_min=cfg["bmin"],
        domain_max=cfg["bmax"],
        dx=cfg["dx"],
        max_particles=max_particles,
        max_tiles=cfg["max_tiles"],
        particles_per_cell=int(p.get("particles_per_cell", 8)),
        mgpcg_max_iters=cfg["mgpcg_max_iters"],
        emitter_mode=cfg["emitter_mode"],
        rest_density=cfg["rest_density"],
        surface_tension=cfg["surface_tension"],
        kinematic_viscosity=cfg["kinematic_viscosity"],
        foam_viscosity=cfg["foam_viscosity"],
        foam_drag_linear=cfg["foam_drag_linear"],
        foam_drag_quad=cfg["foam_drag_quad"],
        foam_reach_m=cfg["foam_reach_m"],
        backend=cfg["backend"],
    ) as sim:
        # Compose BOTH lathe vessel AND scene mesh colliders (union SDF — never let one drop the other!).
        if cfg["container_rings"]:
            sim.set_lathe_container(cfg["container_rings"], center_xy=center_xy)
        if col_tris is not None and len(col_tris) > 0:
            sim.voxelize_colliders(col_tris)

        if cfg["emitter_mode"] == "BLOCK":
            n_seed = min(max_particles, max(64, max_particles))
            side = max(2, int(round(n_seed ** (1.0 / 3.0))))
            sp = cfg["dx"] * 0.55
            cx, cy = center_xy
            # Place drop block safely inside vessel inner radius & domain height.
            max_r = pool_radius * 0.72
            if side * sp * 0.5 > max_r and max_r > cfg["dx"]:
                sp = max(cfg["dx"] * 0.35, (max_r * 1.8) / max(1, side))
            z0 = cfg["bmin"][2] + 0.32 * cfg["span"][2]
            xs = cx + (np.arange(side, dtype=np.float32) - 0.5 * (side - 1)) * sp
            ys = cy + (np.arange(side, dtype=np.float32) - 0.5 * (side - 1)) * sp
            zs = z0 + np.arange(side + 3, dtype=np.float32) * sp
            zs = np.clip(zs, cfg["bmin"][2] + cfg["dx"] * 2.5, cfg["bmax"][2] - cfg["dx"] * 2.5)
            gz, gy, gx = np.meshgrid(zs, ys, xs, indexing="ij")
            pts = np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=-1)[:n_seed].astype(np.float32)
            sim.seed_particles(pts)

        for fi in range(frames):
            fnum = frame_start + fi
            sim_t = float(fi) * frame_dt
            emit_on = (cfg["emitter_mode"] == "POUR_STREAM") and (inflow_start <= fnum <= inflow_end)
            foam_ramp = min(1.0, max(0.0, (sim_t - 0.25) / 0.5)) if cfg["foam_drag_linear"] > 0.0 else 0.0
            st = sim.step_frame(
                frame_dt=frame_dt,
                sim_time=sim_t,
                max_substeps=max_substeps,
                emit_active=emit_on,
                inflow_pos=cfg["inflow_pos"],
                inflow_radius_m=cfg["inflow_radius_m"],
                inflow_vel=cfg["inflow_vel"],
                flow_rate_m3_s=cfg["flow_rate_m3_s"],
                flutter_amp=cfg["flutter_amp"],
                foam_ramp=foam_ramp,
            )
            last_stats = st
            total_collider_hits += int(st.get("collider_hits", 0))
            pool_levels.append(float(st["pool_level_z"]))
            pool_valid_mask.append(bool(st.get("pool_valid", False)))
            if build_mesh and (cache_seq or fi == frames - 1):
                slim_r = cfg["inflow_radius_m"] * 1.15 if cfg["emitter_mode"] == "POUR_STREAM" else 0.0
                iso_lvl = 0.5
                if cfg["emitter_mode"] == "POUR_STREAM" and cfg["dx"] > cfg["inflow_radius_m"] * 0.75:
                    # Coarse Draft/Preview grids can exceed stretched mid-air jet radius; adapt iso_level
                    # smoothly so the full falling pour stream and rising pool stay continuous from frame 1.
                    iso_lvl = max(0.22, min(0.50, 0.36 * (cfg["inflow_radius_m"] / max(1e-6, cfg["dx"]))))
                mf = sim.extract_surface_mesh(
                    iso_level=iso_lvl,
                    pool_level_z=st["pool_level_z"] if st.get("pool_valid", False) else -1e6,
                    stream_slim_radius_m=slim_r,
                    stream_axis_xy=(cfg["inflow_pos"][0], cfg["inflow_pos"][1]),
                    smooth_pool_iters=2,
                )
                mf["fresh"] = _compute_fresh_attribute(
                    mf["verts"],
                    (cfg["inflow_pos"][0], cfg["inflow_pos"][1]),
                    st["pool_level_z"],
                    pool_radius,
                    age=mf.get("age"),
                    pool_valid=bool(st.get("pool_valid", False)),
                )
                frame_meshes.append(mf)

        last_pos, last_vel, _last_age = sim.read_particles(max_out=min(max_particles, 65536))

    live_particles = int(last_stats.get("particle_count", len(last_pos)))
    total_tris = sum(int(len(m.get("tris", ()))) for m in frame_meshes)
    final_tris = int(len(frame_meshes[-1].get("tris", ()))) if frame_meshes else 0
    if not is_preview:
        if live_particles <= 0:
            raise RefusalError(
                f"APIC liquid simulation produced 0 live particles (preset={cfg['preset_name']}, emitter={cfg['emitter_mode']}, "
                f"inflow_start={inflow_start}, inflow_end={inflow_end}, frame_start={frame_start}). "
                "Verify inflow_start_frame/inflow_end_frame overlap [frame_start..frame_start+frames-1] and flow_rate_ml_s > 0.",
                code="EMPTY_SIMULATION",
            )
        if build_mesh and total_tris <= 0:
            raise RefusalError(
                f"APIC liquid simulation produced 0 surface triangles across {frames} frames "
                f"(particles={live_particles}, dx={cfg['dx']:.5g} m, bounds={cfg['bmin']}..{cfg['bmax']}). "
                "Lower cell_size_m or increase flow_rate_ml_s / particle_count so fluid fills cells cleanly.",
                code="EMPTY_SIMULATION",
            )

    usdc_info = None
    safe_name = safe_filename(liq_name, fallback="liquid")
    if cache_seq and build_mesh and frame_meshes and out_root is not None and not is_staged:
        store = SimCacheStore(out_root)
        ldir = store.domain_dir("LIQUID", safe_name)
        require_write_path(ldir)
        ldir.mkdir(parents=True, exist_ok=True)
        usdc_path = ldir / f"{safe_name}.usdc"
        usdc_info = write_animated_mesh_usdc(
            usdc_path, frame_meshes, prim_path=f"/{safe_name}", fps=fps, frame_start=frame_start,
        )
        if usdc_info is not None:
            store.write_manifest(
                "LIQUID", safe_name, params=dict(p), frame_files=[usdc_path],
                frame_start=frame_start, fps=fps, backend=last_stats.get("backend", "CPU"),
                sample_count=len(frame_meshes),
                extra={
                    "solver_mode": "APIC_SPARSE", "preset": cfg["preset_name"],
                    "pool_levels_z": [round(z, 6) for z in pool_levels],
                    "total_tris": usdc_info["total_tris"],
                },
            )

    warnings = []
    if is_preview:
        warnings.append(f"PREVIEW_BOUNDED: ran {frames} preview frames with <= {max_particles} particles and zero disk writes.")
    if last_stats and not last_stats.get("converged", True):
        warnings.append("PRESSURE_MAX_ITERS_REACHED: consider raising mgpcg_max_iters for lower divergence.")

    gen_id = uuid.uuid4().hex[:12]
    res_payload = {
        "solver_mode": "APIC_SPARSE",
        "preset": cfg["preset_name"],
        "quality_tier": cfg["quality_tier"],
        "liquid_name": liq_name,
        "alias": p.get("alias"),
        "generation_id": gen_id,
        "pts": last_pos.tolist(),
        "vel": last_vel.tolist(),
        "particle_count": live_particles,
        "active_tiles": int(last_stats.get("active_tiles", 0)),
        "tiles_required": int(last_stats.get("tiles_required", last_stats.get("active_tiles", 0))),
        "grid_dims": list(last_stats.get("grid_dims", [0, 0, 0])),
        "substeps_last_frame": int(last_stats.get("substeps_run", 0)),
        "pressure_solver": str(last_stats.get("pressure_solver", "MGPCG")),
        "converged": bool(last_stats.get("converged", True)),
        "max_div": round(float(last_stats.get("max_div", 0.0)), 5),
        "max_speed_m_s": round(float(last_stats.get("max_speed_m_s", 0.0)), 4),
        "dx": cfg["dx"],
        "surface_tension": cfg["surface_tension"],
        "domain_min": list(cfg["bmin"]),
        "domain_max": list(cfg["bmax"]),
        "pool_level_z": float(last_stats.get("pool_level_z", cfg["bmin"][2])),
        "pool_valid": bool(last_stats.get("pool_valid", False)),
        "pool_levels_z": [round(z, 6) for z in pool_levels],
        "pool_valid_mask": list(pool_valid_mask),
        "center_xy": list(center_xy),
        "inflow_pos": list(cfg["inflow_pos"]),
        "inflow_radius_m": float(cfg["inflow_radius_m"]),
        "pool_radius_m": float(pool_radius),
        "container_profile": cfg["container_profile_name"],
        "container_rings": [list(r) for r in cfg["container_rings"]],
        "usdc": usdc_info,
        "last_mesh": frame_meshes[-1] if frame_meshes else None,
        "surface_triangles": final_tris,
        "total_surface_triangles": total_tris,
        "frames": frames,
        "frame_start": frame_start,
        "fps": fps,
        "min_z": round(float(last_pos[:, 2].min()), 5) if len(last_pos) else round(cfg["bmin"][2], 5),
        "max_z": round(float(last_pos[:, 2].max()), 5) if len(last_pos) else round(cfg["bmax"][2], 5),
        "collider_hits": int(total_collider_hits),
        "backend": str(last_stats.get("backend", "CPU")),
        "warnings": warnings,
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }

    if is_staged:
        build_entry = {
            "name": liq_name, "alias": p.get("alias"), "res": res_payload,
            "frame_meshes": frame_meshes, "cache_seq": cache_seq,
            "out_root": str(out_root) if out_root else "",
            "build_mesh": build_mesh, "spawn_container": bool(p.get("spawn_container", False)),
            "params": dict(p), "op_result_ref": None,
        }
        context.extras.setdefault("v410_apic_liquid_builds", []).append(build_entry)
        res_payload["_staged_build_entry"] = build_entry
    else:
        obj, cobj = materialize_apic_liquid_object(
            scene, liq_name, res_payload,
            build_mesh=build_mesh,
            spawn_container=bool(p.get("spawn_container", False)),
            return_container=True,
        )
        res_payload["object_handle"] = obj.name if obj is not None else liq_name
        res_payload["container_object"] = cobj.name if cobj is not None else None

    return res_payload


def materialize_apic_liquid_object(scene, name, res, *, build_mesh=True, spawn_container=False, return_container=False):
    """Materialize Sparse-Tiled APIC liquid mesh (animated USD sequence or single-frame MC) + metadata."""
    mat = build_liquid_preset_material(name, res.get("preset", "WATER_SPLASH"))
    obj = None
    usdc = res.get("usdc")
    if build_mesh and usdc and usdc.get("usdc_path") and Path(usdc["usdc_path"]).is_file():
        expect_seq = int(usdc.get("frames", 1)) > 1
        obj = materialize_usdc_animated_mesh(
            scene, name, usdc["usdc_path"], mat, attach_pool_smooth=True, expect_sequence=expect_seq,
        )
        if obj is None and expect_seq:
            raise RefusalError(
                f"Failed to import animated USD sequence cache '{usdc['usdc_path']}' with MeshSequenceCache modifier.",
                code="USD_IMPORT_FAILED",
            )
    if obj is None and build_mesh and res.get("last_mesh") is not None and len(res["last_mesh"]["verts"]) > 0:
        obj = materialize_static_mesh_frame(
            scene, name, res["last_mesh"], mat, attach_pool_smooth=True,
        )
    if obj is None:
        # Particle cloud fallback when surface_mesh=False or preview-only.
        me = bpy.data.meshes.new(f"{name}_Particles")
        pts = res.get("pts") or []
        me.from_pydata(pts, [], [])
        me.update()
        if pts and res.get("vel") and len(res["vel"]) == len(pts):
            av = me.attributes.new("velocity", "FLOAT_VECTOR", "POINT")
            av.data.foreach_set("vector", np.asarray(res["vel"], dtype=np.float32).ravel())
        obj = bpy.data.objects.new(name, me)
        scene.collection.objects.link(obj)
        obj.data.materials.append(mat)

    obj["angelo_sim_domain"] = "LIQUID"
    obj["angelo_liquid_solver"] = "APIC_SPARSE"
    obj["angelo_liquid_preset"] = str(res.get("preset", "CUSTOM"))
    obj["angelo_liquid_h"] = float(res.get("dx", 0.002)) * 2.0
    obj["angelo_sim_is_sequence"] = bool(usdc and usdc.get("usdc_path") and int(usdc.get("frames", 1)) > 1)
    obj["angelo_apic_meta_json"] = json.dumps({
        "domain_min": res.get("domain_min", [-0.034, -0.034, 0.0]),
        "domain_max": res.get("domain_max", [0.034, 0.034, 0.165]),
        "pool_levels_z": res.get("pool_levels_z", []),
        "pool_valid_mask": res.get("pool_valid_mask", []),
        "center_xy": res.get("center_xy", [0.0, 0.0]),
        "inflow_pos": res.get("inflow_pos", [0.0, 0.0, 0.15]),
        "inflow_radius_m": float(res.get("inflow_radius_m", 0.0023)),
        "pool_radius_m": float(res.get("pool_radius_m", 0.025)),
        "container_profile": str(res.get("container_profile", "NONE")),
        "container_rings": res.get("container_rings", []),
        "preset": str(res.get("preset", "CUSTOM")),
        "frames": int(res.get("frames", 1)),
        "frame_start": int(res.get("frame_start", 1)),
        "fps": float(res.get("fps", 24.0)),
        "generation_id": str(res.get("generation_id", "")),
    })
    if usdc and usdc.get("usdc_path"):
        obj["angelo_sim_cache_path"] = str(usdc["usdc_path"])

    cobj = None
    if spawn_container and res.get("container_rings"):
        cobj = _build_lathe_mesh_object(
            scene,
            f"{name}_Container",
            res["container_rings"],
            center_xy=res.get("center_xy", (0.0, 0.0)),
            profile_name=str(res.get("container_profile", "ESPRESSO_CUP")),
        )
    return (obj, cobj) if return_container else obj


def run_surface_bubbles_pipeline(context, operation, liq_obj, staged_meta=None):
    """Run 3-part procedural surface bubbles & micro-foam specks paired with a live or same-program staged liquid."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    scene = context.scene
    is_preview = str(getattr(context, "mode", "") or "").upper() == "PREVIEW"
    meta = dict(staged_meta) if isinstance(staged_meta, dict) else {}
    if not meta and liq_obj is not None:
        raw_meta = liq_obj.get("angelo_apic_meta_json")
        if isinstance(raw_meta, str) and raw_meta:
            try:
                meta = json.loads(raw_meta)
            except Exception:
                meta = {}

    fps = float(meta.get("fps") or _scene_fps(scene))
    frame_start = int(meta.get("frame_start") or 1)
    levels = list(meta.get("pool_levels_z") or [])
    valid_mask = list(meta.get("pool_valid_mask") or []) or None
    if not levels:
        if liq_obj is not None and liq_obj.type == "MESH" and len(liq_obj.data.vertices) > 0:
            zs = [v.co.z for v in liq_obj.data.vertices]
            z_hi = float(np.percentile(zs, 85)) if zs else 0.02
            levels = [z_hi]
        else:
            levels = [0.02]
    if is_preview and len(levels) > 4:
        levels = levels[:4]
        if valid_mask is not None:
            valid_mask = valid_mask[:4]

    center_xy = tuple(meta.get("center_xy") or [0.0, 0.0])
    inflow_pos = tuple(meta.get("inflow_pos") or [center_xy[0], center_xy[1], 0.15])
    pool_radius_m = float(p.get("pool_radius_m") or meta.get("pool_radius_m") or 0.025)
    rings = [tuple(r) for r in (meta.get("container_rings") or ())]
    large_n = int(max(4, min(400, int(p.get("bubble_count", 95)))))
    speck_n = int(max(0, min(1200, int(p.get("speck_count", 320)))))
    if is_preview:
        large_n = min(large_n, 24)
        speck_n = min(speck_n, 48)
    seed = int(p.get("seed", 41))

    frames_out = simulate_surface_bubbles_sequence(
        levels,
        fps=fps,
        center_xy=center_xy,
        impact_xy=(inflow_pos[0], inflow_pos[1]),
        pool_radius_m=pool_radius_m,
        container_rings=rings,
        large_count=large_n,
        speck_count=speck_n,
        pool_valid_mask=valid_mask,
        seed=seed,
    )

    parent_name = liq_obj.name if liq_obj is not None else str(meta.get("liquid_name") or p.get("liquid_object") or "Angelo_Liquid")
    ww_name = str(p.get("whitewater_name") or f"{parent_name}_Bubbles")
    preset_name = (
        str(liq_obj.get("angelo_liquid_preset") or "ESPRESSO_POUR")
        if liq_obj is not None
        else str(meta.get("preset") or "ESPRESSO_POUR")
    )
    cache_seq = False if is_preview else bool(p.get("cache_sequence", len(frames_out) > 1))
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    usdc_info = None
    out_root = require_write_path(p.get("output_dir") or resolve_project_output_dir("Exports/SimCache")) if cache_seq else None

    if cache_seq and len(frames_out) > 1 and out_root is not None and not is_staged:
        store = SimCacheStore(out_root)
        sname = safe_filename(ww_name, fallback="bubbles")
        bdir = store.domain_dir("LIQUID", sname)
        require_write_path(bdir)
        bdir.mkdir(parents=True, exist_ok=True)
        usdc_path = bdir / f"{sname}.usdc"
        usdc_info = write_animated_mesh_usdc(
            usdc_path, frames_out, prim_path=f"/{sname}", fps=fps, frame_start=frame_start,
        )
        if usdc_info is not None:
            store.write_manifest(
                "LIQUID", sname, params=dict(p), frame_files=[usdc_path],
                frame_start=frame_start, fps=fps, backend="NUMPY",
                sample_count=len(frames_out),
                extra={"bubble_mode": "SURFACE_BUBBLES", "total_tris": usdc_info["total_tris"]},
            )

    last_fr = frames_out[-1] if frames_out else {"verts": np.zeros((0, 3)), "tris": np.zeros((0, 3)), "bubble_count": 0}
    peak_bubbles = max((int(fr.get("bubble_count", 0)) for fr in frames_out), default=0)
    out_res = {
        "whitewater_name": ww_name,
        "bubble_mode": "SURFACE_BUBBLES",
        "frames": len(frames_out),
        "peak_bubbles": peak_bubbles,
        "final_verts": int(len(last_fr.get("verts", ()))),
        "usdc": usdc_info,
        "backend": "NUMPY",
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }

    if is_staged:
        entry = {
            "name": ww_name, "alias": p.get("alias"), "parent_name": parent_name,
            "preset_name": preset_name, "frames_out": frames_out, "fps": fps,
            "frame_start": frame_start, "cache_seq": cache_seq,
            "out_root": str(out_root) if out_root else "", "params": dict(p),
            "op_result_ref": out_res,
        }
        context.extras.setdefault("v410_surface_bubble_builds", []).append(entry)
    else:
        mat = build_surface_bubbles_material(ww_name, preset_name=preset_name)
        obj = None
        if usdc_info and usdc_info.get("usdc_path") and Path(usdc_info["usdc_path"]).is_file():
            obj = materialize_usdc_animated_mesh(
                scene, ww_name, usdc_info["usdc_path"], mat, attach_smooth_shade=True, parent=liq_obj,
            )
        if obj is None:
            obj = materialize_static_mesh_frame(scene, ww_name, last_fr, mat, parent=liq_obj)
        obj["angelo_sim_domain"] = "LIQUID"
        obj["angelo_bubble_mode"] = "SURFACE_BUBBLES"
        obj["angelo_sim_is_sequence"] = bool(usdc_info and usdc_info.get("usdc_path"))
        if usdc_info and usdc_info.get("usdc_path"):
            obj["angelo_sim_cache_path"] = str(usdc_info["usdc_path"])
        out_res["object_handle"] = obj.name

    return out_res


def run_native_bfecc_steam_frames(
    *,
    grid_dims,
    dx,
    domain_min,
    frames,
    fps,
    sim_mode="STEAM_PLUME",
    advection_mode="BFECC",
    substeps=3,
    pressure_iters=20,
    buoyancy=3.6,
    vorticity=1.8,
    curl_strength=0.45,
    cooling_rate=0.25,
    density_decay=0.14,
    fuel_rate=1.5,
    emitter_kind="SPHERE",
    emitter_pos=(0.0, 0.0, 0.35),
    emitter_radius_m=0.42,
    liquid_levels_z=(),
    stream_active=False,
    stream_axis_xy=(0.0, 0.0),
    stream_radius_m=0.0045,
    solid_mask=None,
    backend="AUTO",
    on_frame=None,
):
    """Run native 5-backend GPU/CPU BFECC/MacCormack Steam & Smoke frames (O(1) RAM when ``on_frame`` streams)."""
    if not apic_native_available():
        return None
    is_fire = str(sim_mode).upper() == "FIRE_EXPLOSION"
    dt = 1.0 / max(1.0, float(fps))
    frame_grids = []
    backend_used = "CPU"
    last_div = 0.0
    with SteamSimSession(
        grid_dims=grid_dims,
        dx=dx,
        domain_min=domain_min,
        substeps=substeps,
        pressure_iters=pressure_iters,
        advection_mode=advection_mode,
        is_fire=is_fire,
        buoyancy=buoyancy,
        vorticity=vorticity,
        curl_strength=curl_strength,
        cooling_rate=cooling_rate,
        density_decay=density_decay,
        fuel_rate=fuel_rate,
        backend=backend,
    ) as sim:
        if solid_mask is not None:
            sim.set_solid_mask(solid_mask)
        for fi in range(int(frames)):
            liq_z = float(liquid_levels_z[fi]) if fi < len(liquid_levels_z) else float(emitter_pos[2])
            inj_scale = 1.0 if (not is_fire or fi < max(3, int(frames) // 2)) else 0.25
            dens, temp, mdiv, bname = sim.step_frame(
                frame_dt=dt,
                sim_time=float(fi) * dt,
                emitter_kind=emitter_kind,
                emitter_pos=emitter_pos,
                emitter_radius_m=emitter_radius_m,
                emit_density=1.2 * inj_scale,
                emit_temp=(1.8 if is_fire else 1.1) * inj_scale,
                stream_active=stream_active,
                stream_axis_xy=stream_axis_xy,
                stream_radius_m=stream_radius_m,
                liquid_level_z=liq_z,
            )
            backend_used = bname
            last_div = mdiv
            if on_frame is not None:
                on_frame(fi, dens, temp)
            else:
                frame_grids.append((dens, temp))
    return {
        "frame_grids": frame_grids,
        "backend": backend_used,
        "max_div": last_div,
        "advection_mode": str(advection_mode).upper(),
    }


def inspect_apic_fluid_readiness():
    return apic_backend_summary()
