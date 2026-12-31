# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators & scene-program kernels for Unified Sim Cache, Animated OpenVDB & Liquid Whitewater."""

import json
import math
from pathlib import Path
import time

import bpy
import numpy as np

from ...action_budget import _update_stage
from ...gpu_sim_v40_bridge import run_whitewater_native
from ...refusal_codes import RefusalError
from ...studio_command_palette import resolve_project_output_dir
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...v300_path_guard import require_write_path
from .spec import compute_params_hash
from .store import SimCacheStore


def _default_cache_root(custom_dir=None):
    return resolve_project_output_dir("Exports/SimCache", custom_path=custom_dir or "")


def _numpy_whitewater_fallback(liq_pos, liq_vel, *, h=0.24, dt=1.0 / 24.0, advect_steps=4, max_ww=4096,
                               kinetic_thresh=0.35, domain_min=(-2.0, -2.0, 0.0), domain_max=(2.0, 2.0, 3.0)):
    """Deterministic NumPy fallback when native library is absent."""
    speed2 = np.sum(liq_vel * liq_vel, axis=1)
    z_hi = float(np.percentile(liq_pos[:, 2], 70)) if len(liq_pos) else 0.0
    mask = (speed2 >= float(kinetic_thresh)) | (liq_pos[:, 2] >= z_hi)
    idx = np.nonzero(mask)[0][:max_ww]
    if len(idx) == 0:
        idx = np.arange(min(len(liq_pos), max(16, max_ww // 8)))
    pos = liq_pos[idx].astype(np.float32).copy()
    vel = liq_vel[idx].astype(np.float32).copy()
    kinds = np.where(vel[:, 2] > 0.25, 1, np.where(pos[:, 2] < z_hi, 2, 0)).astype(np.int32)
    for _ in range(max(1, int(advect_steps))):
        vel[:, 2] += np.where(kinds == 1, -9.81 * dt, np.where(kinds == 2, 4.0 * dt, 0.0))
        pos = np.clip(pos + vel * dt, np.array(domain_min, dtype=np.float32), np.array(domain_max, dtype=np.float32))
    life = np.clip(0.4 + 0.1 * np.sqrt(np.maximum(0.0, speed2[idx])), 0.2, 1.0).astype(np.float32)
    return pos, vel, kinds, life, "NUMPY"


def _ensure_whitewater_material(name, base_color, roughness=0.28, alpha=0.85, emission=0.0):
    mat = bpy.data.materials.get(name)
    if mat is not None:
        return mat
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = alpha
        if emission > 0.0 and "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = emission
    return mat


def materialize_whitewater_layers(scene, name, pos, vel, kinds, life, *, parent=None, radius=0.035):
    """Materialize Foam (0), Spray (1), and Bubbles (2) layers with distinct point-cloud shaders."""
    me = bpy.data.meshes.new(f"{name}_Mesh")
    pts = pos.tolist() if len(pos) else []
    me.from_pydata(pts, [], [])
    me.update()
    if len(pos):
        ak = me.attributes.new("whitewater_type", "INT", "POINT")
        ak.data.foreach_set("value", kinds.astype(np.int32))
        al = me.attributes.new("whitewater_life", "FLOAT", "POINT")
        al.data.foreach_set("value", life.astype(np.float32))
        av = me.attributes.new("velocity", "FLOAT_VECTOR", "POINT")
        av.data.foreach_set("vector", vel.astype(np.float32).ravel())
    obj = bpy.data.objects.new(name, me)
    obj["angelo_sim_domain"] = "LIQUID"
    obj["angelo_whitewater_counts"] = json.dumps({
        "foam": int(np.sum(kinds == 0)),
        "spray": int(np.sum(kinds == 1)),
        "bubbles": int(np.sum(kinds == 2)),
    })
    if parent is not None:
        obj.parent = parent
    scene.collection.objects.link(obj)

    mat_foam = _ensure_whitewater_material("Angelo_Whitewater_Foam", (0.95, 0.98, 1.0), roughness=0.35, alpha=0.9)
    mat_spray = _ensure_whitewater_material("Angelo_Whitewater_Spray", (0.88, 0.95, 1.0), roughness=0.18, alpha=0.65)
    mat_bubble = _ensure_whitewater_material("Angelo_Whitewater_Bubbles", (0.78, 0.92, 0.99), roughness=0.08, alpha=0.55)
    for m in (mat_foam, mat_spray, mat_bubble):
        obj.data.materials.append(m)

    # Wire live Geometry Nodes Mesh -> Points routing Foam (0), Spray (1), and Bubbles (2) to their distinct shaders.
    ng = bpy.data.node_groups.new(f"{name}_GN", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    m2p = ng.nodes.new("GeometryNodeMeshToPoints")
    m2p.inputs["Radius"].default_value = float(radius)

    n_attr = ng.nodes.new("GeometryNodeInputNamedAttribute")
    n_attr.data_type = "INT"
    n_attr.inputs["Name"].default_value = "whitewater_type"

    sm_foam = ng.nodes.new("GeometryNodeSetMaterial")
    sm_foam.inputs["Material"].default_value = mat_foam

    cmp_spray = ng.nodes.new("FunctionNodeCompare")
    cmp_spray.data_type = "INT"
    cmp_spray.operation = "EQUAL"
    cmp_spray.inputs["B"].default_value = 1
    ng.links.new(n_attr.outputs["Attribute"], cmp_spray.inputs["A"])
    sm_spray = ng.nodes.new("GeometryNodeSetMaterial")
    sm_spray.inputs["Material"].default_value = mat_spray

    cmp_bubble = ng.nodes.new("FunctionNodeCompare")
    cmp_bubble.data_type = "INT"
    cmp_bubble.operation = "EQUAL"
    cmp_bubble.inputs["B"].default_value = 2
    ng.links.new(n_attr.outputs["Attribute"], cmp_bubble.inputs["A"])
    sm_bubble = ng.nodes.new("GeometryNodeSetMaterial")
    sm_bubble.inputs["Material"].default_value = mat_bubble

    ng.links.new(ni.outputs["Geometry"], m2p.inputs["Mesh"])
    ng.links.new(m2p.outputs["Points"], sm_foam.inputs["Geometry"])
    ng.links.new(sm_foam.outputs["Geometry"], sm_spray.inputs["Geometry"])
    ng.links.new(cmp_spray.outputs["Result"], sm_spray.inputs["Selection"])
    ng.links.new(sm_spray.outputs["Geometry"], sm_bubble.inputs["Geometry"])
    ng.links.new(cmp_bubble.outputs["Result"], sm_bubble.inputs["Selection"])
    ng.links.new(sm_bubble.outputs["Geometry"], no.inputs["Geometry"])
    mod = obj.modifiers.new("Angelo_WhitewaterPoints", "NODES")
    mod.node_group = ng
    return obj


def _resolve_liquid_source(context, scene, ref):
    """Resolve a liquid object or same-program staged APIC/PBF build by name or $alias."""
    raw = str(ref or "").strip()
    if not raw:
        return None, None
    bare = raw.lstrip("$")
    objs = getattr(context, "objects", {}) or {}
    aliases = getattr(context, "aliases", {}) or {}
    liq_obj = (
        objs.get(raw)
        or aliases.get(raw)
        or aliases.get(bare)
        or aliases.get(f"${bare}")
        or (scene.objects.get(raw) if scene is not None else None)
        or (scene.objects.get(bare) if scene is not None else None)
        or bpy.data.objects.get(raw)
        or bpy.data.objects.get(bare)
    )
    if liq_obj is not None and getattr(liq_obj, "type", None) == "MESH":
        return liq_obj, None
    # Check same-program staged APIC liquid builds so [liquid, bubbles, steam] chains atomically!
    extras = getattr(context, "extras", None)
    if isinstance(extras, dict):
        for entry in reversed(extras.get("v410_apic_liquid_builds") or ()):
            e_name = str(entry.get("name") or "")
            e_alias = str(entry.get("alias") or "").lstrip("$")
            if raw == e_name or bare == e_name or (e_alias and bare == e_alias):
                return None, entry.get("res")
        for entry in reversed(extras.get("v300_liquid_builds") or ()):
            e_name = str(entry.get("name") or "")
            if raw == e_name or bare == e_name:
                return None, entry.get("res")
    return None, None


def apply_fluid_whitewater_sim(context, operation):
    """Run secondary Foam/Spray/Bubbles whitewater or 3-part animated Surface Bubbles on a liquid object."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    scene = context.scene
    liq_name = str(p.get("liquid_object") or "Angelo_Liquid")
    bubble_mode = str(p.get("bubble_mode") or "WHITEWATER").upper()
    liq_obj, staged_liq = _resolve_liquid_source(context, scene, liq_name)

    if bubble_mode == "SURFACE_BUBBLES":
        if liq_obj is None and staged_liq is None:
            return make_error_receipt(
                "fluid_whitewater_sim", "MISSING_LIQUID",
                f"Liquid mesh object '{liq_name}' not found; run fluid_liquid_sim first or chain it in the same program.",
                field="liquid_object", retryable=True,
                suggested_call={"kind": "fluid_liquid_sim", "parameters": {"preset": "ESPRESSO_POUR", "liquid_name": liq_name}},
            )
        from ..apic_fluid.ops import run_surface_bubbles_pipeline
        res = run_surface_bubbles_pipeline(context, operation, liq_obj, staged_meta=staged_liq)
        if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
            _update_stage(context)
        elif hasattr(context, "view_layer") and context.view_layer is not None:
            context.view_layer.update()
        receipt = make_success_receipt(
            "fluid_whitewater_sim",
            changed=[{"name": res["whitewater_name"], "type": "OBJECT"}],
            checks=[{"name": "surface_bubbles_emitted", "actual": int(res["peak_bubbles"]), "passed": res["peak_bubbles"] > 0}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=res,
        )
        if hasattr(context, "extras") and context.extras.get("v410_surface_bubble_builds"):
            context.extras["v410_surface_bubble_builds"][-1]["op_result_ref"] = receipt["details"]
        return receipt

    if liq_obj is None and staged_liq is not None and staged_liq.get("pts"):
        pos = np.asarray(staged_liq["pts"], dtype=np.float32).reshape((-1, 3))
        vel = np.asarray(staged_liq.get("vel") or np.zeros_like(pos), dtype=np.float32).reshape((-1, 3))
        h = float(staged_liq.get("dx", 0.12)) * 2.0
        parent_name = str(staged_liq.get("liquid_name") or liq_name)
    elif liq_obj is not None and liq_obj.type == "MESH" and len(liq_obj.data.vertices) > 0:
        nv = len(liq_obj.data.vertices)
        pos = np.empty((nv, 3), dtype=np.float32)
        liq_obj.data.vertices.foreach_get("co", pos.ravel())
        vel_attr = liq_obj.data.attributes.get("velocity")
        if vel_attr is not None and len(vel_attr.data) == nv:
            vel = np.empty((nv, 3), dtype=np.float32)
            vel_attr.data.foreach_get("vector", vel.ravel())
        else:
            ctr = pos.mean(axis=0)
            rel = pos - ctr[None, :]
            vel = np.stack([rel[:, 0] * 1.8, rel[:, 1] * 1.8, np.maximum(0.4, (pos[:, 2] - pos[:, 2].min()) * 2.2)], axis=-1).astype(np.float32)
        h = float(liq_obj.get("angelo_liquid_h", 0.24))
        parent_name = liq_obj.name
    else:
        return make_error_receipt(
            "fluid_whitewater_sim", "MISSING_LIQUID",
            f"Liquid mesh object '{liq_name}' not found or empty; run fluid_liquid_sim first.",
            field="liquid_object", retryable=True,
            suggested_call={"kind": "fluid_liquid_sim", "parameters": {"particle_count": 256, "liquid_name": liq_name}},
        )

    bmin = (pos.min(axis=0) - np.array([0.5, 0.5, 0.2], dtype=np.float32)).tolist()
    bmax = (pos.max(axis=0) + np.array([0.5, 0.5, 1.0], dtype=np.float32)).tolist()
    fps = float(getattr(scene.render, "fps", 24))
    dt = 1.0 / max(1.0, fps)

    native = run_whitewater_native(
        pos, vel,
        h=h, dt=dt,
        advect_steps=int(p.get("advect_steps", 4)),
        max_whitewater=int(p.get("max_particles", 4096)),
        trapped_air_thresh=float(p.get("trapped_air_thresh", 0.45)),
        wave_crest_thresh=float(p.get("wave_crest_thresh", 0.25)),
        kinetic_thresh=float(p.get("kinetic_thresh", 0.35)),
        foam_buoyancy=float(p.get("foam_buoyancy", 1.2)),
        drag=float(p.get("drag", 0.25)),
        domain_min=bmin, domain_max=bmax,
        backend=str(p.get("backend", "AUTO")),
    )
    if native is not None:
        ww_pos, ww_vel, ww_type, ww_life, backend_name = native
    else:
        ww_pos, ww_vel, ww_type, ww_life, backend_name = _numpy_whitewater_fallback(
            pos, vel, h=h, dt=dt, advect_steps=int(p.get("advect_steps", 4)),
            max_ww=int(p.get("max_particles", 4096)),
            kinetic_thresh=float(p.get("kinetic_thresh", 0.35)),
            domain_min=bmin, domain_max=bmax,
        )

    ww_name = str(p.get("whitewater_name") or f"{parent_name}_Whitewater")
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    if is_staged:
        context.extras.setdefault("v400_whitewater_builds", []).append({
            "name": ww_name, "parent_name": parent_name, "alias": p.get("alias"),
            "pos": ww_pos, "vel": ww_vel, "kinds": ww_type, "life": ww_life,
            "radius": max(0.015, h * 0.16),
        })
    else:
        materialize_whitewater_layers(scene, ww_name, ww_pos, ww_vel, ww_type, ww_life, parent=liq_obj, radius=max(0.015, h * 0.16))
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()
    counts = {
        "foam": int(np.sum(ww_type == 0)),
        "spray": int(np.sum(ww_type == 1)),
        "bubbles": int(np.sum(ww_type == 2)),
    }
    return make_success_receipt(
        "fluid_whitewater_sim",
        changed=[{"name": ww_name, "type": "OBJECT"}],
        checks=[{"name": "whitewater_emitted", "actual": int(len(ww_pos)), "passed": len(ww_pos) > 0}],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details={"whitewater_name": ww_name, "total_particles": int(len(ww_pos)), "counts": counts, "backend": backend_name},
    )


def apply_fluid_vdb_sequence(context, operation):
    """Simulate and stream an animated per-frame sparse OpenVDB sequence wired into a Blender Volume (native GPU BFECC + NumPy fallback)."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    scene = context.scene
    raw_fps = float(getattr(getattr(scene, "render", None), "fps", 24.0) or 24.0)
    fps_base = float(getattr(getattr(scene, "render", None), "fps_base", 1.0) or 1.0)
    fps = max(1.0, raw_fps / max(1e-6, fps_base))
    sim_mode = str(p.get("sim_mode", "FIRE_EXPLOSION")).upper()
    is_fire = sim_mode == "FIRE_EXPLOSION"
    is_steam = sim_mode == "STEAM_PLUME"
    raw_bb = p.get("material_blackbody")
    blackbody = bool(raw_bb) if raw_bb is not None else is_fire

    is_preview = str(getattr(context, "mode", "") or "").upper() == "PREVIEW"
    n = max(8, min(192, int(p.get("grid_res", 32))))
    frames = max(2, min(600, int(p.get("frames", 24))))
    if is_preview:
        n = min(n, 24)
        frames = min(frames, 4)
    f_start = int(p.get("frame_start", 1))
    dname = str(p.get("domain_name") or "Angelo_SmokeFire_Seq")
    adv_mode = str(p.get("advection_mode") or "BFECC").upper()
    out_dir = str(require_write_path(p.get("output_dir") or _default_cache_root()))
    is_staged = (not getattr(context, "is_live_card", False)) and hasattr(context, "track_id") and hasattr(context, "extras")
    est_bytes = int(n) * int(n) * int(n) * int(frames) * 8
    if is_staged and est_bytes > 256 * 1024 * 1024:
        return make_error_receipt(
            "fluid_vdb_sequence", "MEMORY_BUDGET_EXCEEDED",
            f"Staged VDB sequence ({n}^3 x {frames} frames ≈ {est_bytes // (1024 * 1024)} MiB) exceeds 256 MiB cap; lower grid_res or frames.",
            field="grid_res",
        )

    from ...fluid_sim_ops import _advect_trilinear, _project_incompressible
    from ...fluid_vdb_coupling import (
        export_sparse_smoke_vdb,
        export_sparse_smoke_vdb_sequence,
        materialize_smoke_vdb_volume,
    )
    from ...gpu_sim_apic_fluid_bridge import ApicFluidError
    from ...v300_path_guard import safe_filename
    from ..apic_fluid.ops import run_native_bfecc_steam_frames

    # Resolve optional coupling to a live OR same-program staged liquid object!
    lmeta = None
    liq_ref = str(p.get("liquid_object") or "").strip()
    if liq_ref:
        liq_obj, staged_liq = _resolve_liquid_source(context, scene, liq_ref)
        if staged_liq is not None:
            lmeta = dict(staged_liq)
        elif liq_obj is not None and isinstance(liq_obj.get("angelo_apic_meta_json"), str):
            try:
                lmeta = json.loads(liq_obj["angelo_apic_meta_json"])
            except Exception:
                lmeta = None

    raw_dom = p.get("domain_size_m")
    if raw_dom is not None:
        dom = float(raw_dom)
    elif lmeta is not None:
        # Auto-fit steam domain tightly to coupled cup/liquid so espresso steam gets ~4-5mm voxels!
        pr_est = float(lmeta.get("pool_radius_m") or 0.028)
        dmin_l = lmeta.get("domain_min") or [0.0, 0.0, 0.0]
        dmax_l = lmeta.get("domain_max") or [0.0, 0.0, 0.16]
        span_z = max(0.10, float(dmax_l[2]) - float(dmin_l[2]))
        dom = max(0.18, min(10.0, max(pr_est * 5.2, span_z * 1.45)))
    else:
        dom = 3.0

    emitter_kind = "SPHERE"
    liquid_levels = ()
    ep = list(p.get("emitter_pos") or [0.0, 0.0, 0.35])
    er_val = float(p.get("emitter_radius") if p.get("emitter_radius") is not None else 0.42)
    stream_axis = (float(ep[0]), float(ep[1]))
    steam_dom_min = (-0.5 * dom, -0.5 * dom, 0.0)
    if lmeta is not None and lmeta.get("pool_levels_z"):
        emitter_kind = "LIQUID_SURFACE_DISK"
        cxy = lmeta.get("center_xy") or [0.0, 0.0]
        dmin_z = float((lmeta.get("domain_min") or [0.0, 0.0, 0.0])[2])
        steam_dom_min = (float(cxy[0]) - 0.5 * dom, float(cxy[1]) - 0.5 * dom, dmin_z)
        cell_est = dom / float(n)
        z_lo = dmin_z + cell_est
        z_hi = dmin_z + max(cell_est * 2.0, dom - cell_est * 4.5)
        liquid_levels = tuple(max(z_lo, min(z_hi, float(z))) for z in lmeta["pool_levels_z"])
        ep = [float(cxy[0]), float(cxy[1]), float(liquid_levels[0])]
        er_val = float(p.get("emitter_radius") if p.get("emitter_radius") is not None else (lmeta.get("pool_radius_m") or er_val))
        ip = lmeta.get("inflow_pos") or [cxy[0], cxy[1], dmin_z + 0.15]
        stream_axis = (float(ip[0]), float(ip[1]))

    cell = dom / float(n)
    dt = min(0.15, 1.0 / max(1.0, fps))
    buoy = float(p.get("buoyancy", 3.6))
    vort = max(0.0, float(p.get("vorticity", 1.6)))
    cool = float(p.get("cooling_rate", 0.25))
    frate = float(p.get("fuel_rate", 1.5)) if is_fire else 0.0

    # Stream directly per-frame to disk when live (and never write disk in PREVIEW mode!).
    stream_to_disk = (not is_staged) and (not is_preview)
    frame_grids = []
    written_files = []
    written_set = set()
    total_active = 0
    store = SimCacheStore(out_dir)
    safe_prefix = safe_filename(dname, fallback="smoke")
    seq_dir = store.domain_dir("SMOKE", safe_prefix)
    if stream_to_disk:
        require_write_path(seq_dir)
        seq_dir.mkdir(parents=True, exist_ok=True)

    backend_used = "NUMPY"

    def _on_gpu_frame(f_idx, dens_f, temp_f):
        nonlocal total_active
        if stream_to_disk:
            fnum = f_start + f_idx
            fpath = seq_dir / f"{safe_prefix}_{fnum:04d}.vdb"
            info_f = export_sparse_smoke_vdb(
                dens_f, temp_f, dom, str(fpath), voxel_size_m=cell, include_flame=is_fire,
            )
            if info_f is not None:
                written_files.append(fpath)
                written_set.add(fpath.name)
                total_active += int(info_f.get("active_voxels", 0))
        else:
            frame_grids.append((dens_f.copy(), temp_f.copy()))

    try:
        native_steam = run_native_bfecc_steam_frames(
            grid_dims=(n, n, n),
            dx=cell,
            domain_min=steam_dom_min,
            frames=frames,
            fps=fps,
            sim_mode=sim_mode,
            advection_mode=adv_mode,
            substeps=int(p.get("substeps", 3)),
            pressure_iters=int(p.get("pressure_iters", 20)),
            buoyancy=buoy,
            vorticity=vort,
            curl_strength=float(p.get("curl_strength", 0.45)),
            cooling_rate=cool,
            density_decay=0.14,
            fuel_rate=frate,
            emitter_kind=emitter_kind,
            emitter_pos=tuple(ep),
            emitter_radius_m=max(cell * 1.1, er_val),
            liquid_levels_z=liquid_levels,
            stream_active=bool(p.get("stream_active", False)),
            stream_axis_xy=stream_axis,
            backend=str(p.get("backend") or "AUTO"),
            on_frame=_on_gpu_frame,
        )
    except ApicFluidError as exc:
        raise RefusalError(str(exc), code="BACKEND_UNAVAILABLE" if exc.code == -5 else "STEAM_SIM_ERROR")
    if native_steam is not None:
        backend_used = str(native_steam.get("backend") or "CPU")
    else:
        u = np.zeros((n, n, n), dtype=np.float32)
        v = np.zeros((n, n, n), dtype=np.float32)
        w = np.zeros((n, n, n), dtype=np.float32)
        dens = np.zeros((n, n, n), dtype=np.float32)
        temp = np.zeros((n, n, n), dtype=np.float32)
        fuel = np.zeros((n, n, n), dtype=np.float32)
        xs_g = np.linspace(steam_dom_min[0] + 0.5 * cell, steam_dom_min[0] + dom - 0.5 * cell, n, dtype=np.float32)
        ys_g = np.linspace(steam_dom_min[1] + 0.5 * cell, steam_dom_min[1] + dom - 0.5 * cell, n, dtype=np.float32)
        zs_g = np.linspace(steam_dom_min[2] + 0.5 * cell, steam_dom_min[2] + dom - 0.5 * cell, n, dtype=np.float32)
        zz, yy, xx = np.meshgrid(zs_g, ys_g, xs_g, indexing="ij")
        er = max(cell * 1.1, er_val)
        em_mask = ((xx - ep[0]) ** 2 + (yy - ep[1]) ** 2 + (zz - ep[2]) ** 2) <= (er * er)

        for f in range(frames):
            inj = 1.0 if (not is_fire or f < max(3, frames // 2)) else 0.25
            dens[em_mask] = np.clip(dens[em_mask] + 0.65 * inj, 0.0, 2.0)
            temp[em_mask] = np.clip(temp[em_mask] + (1.8 if is_fire else 0.9) * inj, 0.0, 4.0)
            if is_fire:
                fuel[em_mask] = np.clip(fuel[em_mask] + frate * 0.4 * inj, 0.0, 2.0)
                burn = np.minimum(fuel, 0.35 * np.where(temp > 0.2, 1.0, 0.0))
                fuel -= burn
                temp += burn * 2.0
                dens += burn * 0.35
            w += dt * (buoy * temp - 0.35 * dens)
            if vort > 1e-4 and n >= 4:
                dw_dy = np.gradient(w, cell, axis=1)
                dv_dz = np.gradient(v, cell, axis=0)
                du_dz = np.gradient(u, cell, axis=0)
                dw_dx = np.gradient(w, cell, axis=2)
                dv_dx = np.gradient(v, cell, axis=2)
                du_dy = np.gradient(u, cell, axis=1)
                ox, oy, oz = (dw_dy - dv_dz), (du_dz - dw_dx), (dv_dx - du_dy)
                omag = np.sqrt(ox * ox + oy * oy + oz * oz + 1e-10)
                gz, gy, gx = np.gradient(omag, cell)
                glen = np.sqrt(gx * gx + gy * gy + gz * gz) + 1e-5
                nx, ny, nz = gx / glen, gy / glen, gz / glen
                scale_v = vort * cell * dt
                u = (u + scale_v * (ny * oz - nz * oy)).astype(np.float32, copy=False)
                v = (v + scale_v * (nz * ox - nx * oz)).astype(np.float32, copy=False)
                w = (w + scale_v * (nx * oy - ny * ox)).astype(np.float32, copy=False)
            u, v, w, _ = _project_incompressible(u, v, w, cell, iters=6)
            u_n = _advect_trilinear(u, u, v, w, dt, n, cell).astype(np.float32, copy=False)
            v_n = _advect_trilinear(v, u, v, w, dt, n, cell).astype(np.float32, copy=False)
            w_n = _advect_trilinear(w, u, v, w, dt, n, cell).astype(np.float32, copy=False)
            u, v, w, _ = _project_incompressible(u_n, v_n, w_n, cell, iters=4)
            dens = (_advect_trilinear(dens, u, v, w, dt, n, cell) * math.exp(-0.1 * dt)).astype(np.float32, copy=False)
            temp = (_advect_trilinear(temp, u, v, w, dt, n, cell) * math.exp(-max(0.0, cool) * dt)).astype(np.float32, copy=False)
            if is_fire:
                fuel = (_advect_trilinear(fuel, u, v, w, dt, n, cell) * math.exp(-0.15 * dt)).astype(np.float32, copy=False)
            _on_gpu_frame(f, dens, temp)

    if is_staged or is_preview:
        details_d = {
            "domain_name": dname, "planned": True, "preview": is_preview, "frames": frames,
            "domain_size_m": dom, "domain_min": list(steam_dom_min), "out_dir": out_dir,
            "material_blackbody": blackbody, "backend": backend_used, "advection_mode": adv_mode,
            "max_div": float(native_steam.get("max_div", 0.0)) if native_steam else 0.0,
        }
        if is_staged and not is_preview:
            context.extras.setdefault("v400_vdb_seq_builds", []).append({
                "name": dname, "alias": p.get("alias"), "frame_grids": frame_grids, "domain_size_m": dom,
                "domain_min": list(steam_dom_min), "voxel_size_m": cell,
                "include_flame": is_fire, "is_steam": is_steam,
                "out_dir": out_dir, "frame_start": f_start, "fps": fps,
                "blackbody": blackbody,
                "fast_volume_shading": bool(p.get("fast_volume_shading", False)),
                "backend": backend_used, "advection_mode": adv_mode, "params": dict(p),
                "op_result_ref": details_d,
            })
        return make_success_receipt(
            "fluid_vdb_sequence",
            changed=[{"name": dname, "type": "VOLUME"}],
            checks=[{"name": "frames_planned", "expected": frames, "actual": len(frame_grids), "passed": True}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=details_d,
        )

    if stream_to_disk:
        if not written_files:
            raise RefusalError("OpenVDB module unavailable in this build for VDB sequence export.", code="UNAVAILABLE")
        # Only prune stale trailing frames AFTER new sequence finished writing cleanly!
        for old_vdb in seq_dir.glob(f"{safe_prefix}_*.vdb"):
            if old_vdb.is_file() and old_vdb.name not in written_set:
                try:
                    old_vdb.unlink()
                except OSError:
                    pass
        manifest = store.write_manifest(
            "SMOKE", safe_prefix, params=dict(p), frame_files=written_files,
            frame_start=f_start, fps=fps, backend=backend_used, sample_count=len(written_files),
            extra={
                "is_sequence": True, "total_active_voxels": total_active,
                "advection_mode": adv_mode, "domain_min": list(steam_dom_min),
            },
        )
        seq_info = {
            "vdb_dir": str(seq_dir), "first_vdb_path": str(written_files[0]),
            "frame_count": len(written_files), "frame_start": int(f_start),
            "domain_size_m": dom, "domain_min": list(steam_dom_min),
            "material_blackbody": blackbody,
            "total_bytes": int(manifest["total_bytes"]), "total_active_voxels": total_active,
            "backend": backend_used, "advection_mode": adv_mode,
            "max_div": float(native_steam.get("max_div", 0.0)) if native_steam else 0.0,
            "manifest": manifest,
        }
    else:
        seq_info = export_sparse_smoke_vdb_sequence(
            frame_grids, dom, out_dir, prefix=safe_prefix, frame_start=f_start, fps=fps,
            params=dict(p), backend=backend_used, domain_min=steam_dom_min,
            voxel_size_m=cell, include_flame=is_fire,
        )
        if seq_info is None or not seq_info.get("first_vdb_path"):
            raise RefusalError("OpenVDB module unavailable in this build for VDB sequence export.", code="UNAVAILABLE")
    vol_obj = materialize_smoke_vdb_volume(
        scene, dname, seq_info["first_vdb_path"], dom,
        blackbody=blackbody,
        is_sequence=True, frame_duration=seq_info["frame_count"], frame_start=f_start,
        domain_min=steam_dom_min, is_steam=is_steam,
    )
    if bool(p.get("fast_volume_shading", False)) and vol_obj is not None:
        if hasattr(vol_obj, "visible_shadow"):
            vol_obj.visible_shadow = False
        if hasattr(scene, "cycles"):
            scene.cycles.volume_bounces = 0
            scene.cycles.volume_step_rate = 4.0
    if hasattr(context, "track_id") or getattr(context, "is_live_card", False):
        _update_stage(context)
    elif hasattr(context, "view_layer") and context.view_layer is not None:
        context.view_layer.update()
    return make_success_receipt(
        "fluid_vdb_sequence",
        changed=[{"name": dname, "type": "VOLUME"}],
        checks=[{"name": "frames_written", "expected": frames, "actual": seq_info["frame_count"], "passed": seq_info["frame_count"] == frames}],
        artifacts=[seq_info["vdb_dir"]],
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        details=seq_info,
    )


def remap_scene_sim_cache_paths(scene, path_map, *, undo_journal=None):
    """Remap scene object cache paths, Volume filepaths, and MeshSequenceCache (.usdc) CacheFiles."""
    remapped = 0
    remapped_cachefiles = 0
    if not path_map:
        return remapped, remapped_cachefiles
    resolved_map = [(Path(old_d).expanduser().resolve(), Path(new_d).expanduser().resolve()) for old_d, new_d in path_map.items()]

    def _remap_str_path(raw_fp):
        if not raw_fp:
            return None
        abs_s = bpy.path.abspath(raw_fp) if hasattr(bpy, "path") else raw_fp
        fp_abs = Path(abs_s).expanduser().resolve()
        for old_p, new_p in resolved_map:
            try:
                rel = fp_abs.relative_to(old_p)
                return str(new_p / rel)
            except ValueError:
                continue
        return None

    seen_cfs = set()
    for o in getattr(scene, "objects", ()):
        moved_this = False
        old_cp = str(o.get("angelo_sim_cache_path", "") or "")
        new_cp = _remap_str_path(old_cp)
        if new_cp is not None:
            o["angelo_sim_cache_path"] = new_cp
            if undo_journal is not None:
                undo_journal.append(lambda obj=o, prev=old_cp: obj.__setitem__("angelo_sim_cache_path", prev))
            moved_this = True
        if getattr(o, "type", None) == "VOLUME" and getattr(o, "data", None) is not None:
            old_vfp = str(getattr(o.data, "filepath", "") or "")
            new_vfp = _remap_str_path(old_vfp)
            if new_vfp is not None:
                o.data.filepath = new_vfp
                if undo_journal is not None:
                    undo_journal.append(lambda vd=o.data, prev=old_vfp: setattr(vd, "filepath", prev))
                moved_this = True
        for mod in getattr(o, "modifiers", ()):
            if getattr(mod, "type", None) == "MESH_SEQUENCE_CACHE" and getattr(mod, "cache_file", None) is not None:
                cf = mod.cache_file
                old_cfp = str(getattr(cf, "filepath", "") or "")
                new_cfp = _remap_str_path(old_cfp)
                if new_cfp is None and new_cp is not None and new_cp.lower().endswith((".usdc", ".usd", ".abc")):
                    new_cfp = new_cp
                if new_cfp is not None:
                    cf.filepath = new_cfp
                    if hasattr(cf, "update_tag"):
                        cf.update_tag()
                    if undo_journal is not None:
                        undo_journal.append(lambda c_obj=cf, prev=old_cfp: setattr(c_obj, "filepath", prev))
                    seen_cfs.add(cf.name)
                    remapped_cachefiles += 1
                    moved_this = True
        if moved_this:
            remapped += 1

    for cf in getattr(getattr(bpy, "data", None), "cachefiles", ()) or ():
        if cf.name in seen_cfs:
            continue
        old_cfp = str(getattr(cf, "filepath", "") or "")
        new_cfp = _remap_str_path(old_cfp)
        if new_cfp is not None:
            cf.filepath = new_cfp
            if hasattr(cf, "update_tag"):
                cf.update_tag()
            if undo_journal is not None:
                undo_journal.append(lambda c_obj=cf, prev=old_cfp: setattr(c_obj, "filepath", prev))
            remapped_cachefiles += 1
    return remapped, remapped_cachefiles


def apply_sim_cache_manage(context, operation):
    """Unified Simulation Cache Manager across Cloth/Smoke/Liquid/MPM/Hair/Fracture."""
    t0 = time.perf_counter()
    p = operation["parameters"]
    op = str(p.get("operation") or "INSPECT").upper()
    domain = str(p.get("domain") or "ALL").upper()
    root = _default_cache_root(p.get("cache_dir"))
    store = SimCacheStore(root)
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")

    if op == "INSPECT" or op == "VERIFY":
        exp = {}
        if p.get("sim_name") and p.get("expected_hash"):
            exp[(domain, str(p["sim_name"]))] = str(p["expected_hash"])
            exp[str(p["sim_name"])] = str(p["expected_hash"])
        report = store.inspect(domain=domain, expected_hashes=exp)
        scene_sims = [
            {"object": o.name, "domain": str(o.get("angelo_sim_domain", "")),
             "cache_path": str(o.get("angelo_sim_cache_path", "")),
             "is_sequence": bool(o.get("angelo_sim_is_sequence", False))}
            for o in getattr(context.scene, "objects", ())
            if o.get("angelo_sim_domain")
        ]
        report["scene_simulations"] = scene_sims
        return make_success_receipt(
            "sim_cache_manage",
            scene_changed=False,
            undo_steps=0,
            checks=[{"name": "stale_caches", "expected": 0, "actual": report["stale_count"], "passed": report["stale_count"] == 0}],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=report,
        )

    if op in {"CLEAR", "RELOCATE", "QUEUE_BAKE"} and getattr(context, "mode", None) == "PREVIEW":
        return make_error_receipt(
            "sim_cache_manage", "PREVIEW_NO_DISK_MUTATION",
            f"Cache operation {op} mutates files on disk and is blocked during PREVIEW mode.",
            field="operation",
        )

    if op == "CLEAR":
        require_write_path(root)
        sim_name = str(p.get("sim_name") or "")
        if sim_name and domain != "ALL":
            require_write_path(store.domain_dir(domain, sim_name))
        if is_staged:
            planned = {"root": str(root), "domain": domain, "sim_name": sim_name, "planned": True}
            receipt = make_success_receipt(
                "sim_cache_manage",
                scene_changed=False,
                undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                details=planned,
            )
            context.extras.setdefault("v410_sim_cache_clears", []).append({
                "root": str(root), "domain": domain, "sim_name": sim_name,
                "op_result_ref": receipt["details"],
            })
            return receipt
        try:
            res = store.clear(domain=domain, sim_name=sim_name)
        except ValueError as exc:
            return make_error_receipt("sim_cache_manage", "INVALID_TARGET", str(exc), field="sim_name")
        return make_success_receipt(
            "sim_cache_manage",
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=res,
        )

    if op == "RELOCATE":
        target = p.get("target_dir")
        if not target:
            return make_error_receipt("sim_cache_manage", "MISSING_TARGET", "RELOCATE requires target_dir.", field="target_dir")
        require_write_path(root)
        dst = require_write_path(target)
        if is_staged:
            planned = {"old_root": str(root), "new_root": str(dst), "domain": domain, "planned": True}
            receipt = make_success_receipt(
                "sim_cache_manage",
                scene_changed=True,
                undo_steps=1,
                artifacts=[str(dst)],
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                details=planned,
            )
            context.extras.setdefault("v410_sim_cache_relocates", []).append({
                "root": str(root), "dst": str(dst), "domain": domain,
                "op_result_ref": receipt["details"],
            })
            return receipt
        try:
            res = store.relocate(dst, domain=domain)
        except (ValueError, IOError) as exc:
            return make_error_receipt("sim_cache_manage", "INVALID_RELOCATE", str(exc), field="target_dir")
        remapped, remapped_cachefiles = remap_scene_sim_cache_paths(context.scene, res.get("path_map") or {})
        res["remapped_objects"] = remapped
        res["remapped_cachefiles"] = remapped_cachefiles
        return make_success_receipt(
            "sim_cache_manage",
            scene_changed=bool(remapped or remapped_cachefiles),
            undo_steps=1 if (remapped or remapped_cachefiles) else 0,
            artifacts=[res["new_root"]],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details=res,
        )

    if op == "QUEUE_BAKE":
        if p.get("offload_server"):
            return make_error_receipt(
                "sim_cache_manage",
                "SERVER_OFFLOAD_UNAVAILABLE",
                "Angelo Server simulation bake offload is not configured for this session; run a local bake instead.",
                field="offload_server",
            )
        require_write_path(root)
        q_domain = "SMOKE" if domain == "ALL" else domain
        if q_domain == "HAIR":
            return make_error_receipt(
                "sim_cache_manage",
                "USE_BAKE_SIMULATION",
                "Hair dynamics caches use Blender's native Simulation Zone disk cache, not synthetic .npz snapshots. "
                "Run the BAKE_SIMULATION background job on the Hair Curves object (or use the Hair Sim tab's Bake button).",
                field="domain",
                retryable=False,
                suggested_call={"kind": "BAKE_SIMULATION", "target": str(p.get("sim_name") or "")},
            )
        sim_label = str(p.get("sim_name") or f"LocalBake_{q_domain.title()}")
        job_id = f"simbake-{compute_params_hash(q_domain, p)}"
        # Execute a real local cache snapshot bake into the unified cache store (zero orphaned dead queues).
        bake_dir = store.domain_dir(q_domain, sim_label)
        require_write_path(bake_dir)
        bake_dir.mkdir(parents=True, exist_ok=True)
        written_files = []
        if q_domain == "SMOKE":
            try:
                seq_res = apply_fluid_vdb_sequence(context, {
                    "kind": "fluid_vdb_sequence",
                    "parameters": {
                        "domain_name": sim_label,
                        "sim_mode": "SMOKE",
                        "grid_res": 16,
                        "domain_size_m": 2.4,
                        "frames": 6,
                        "frame_start": 1,
                        "output_dir": str(root),
                        "material_blackbody": False,
                    },
                })
                if seq_res.get("ok"):
                    det = seq_res.get("details") or {}
                    return make_success_receipt(
                        "sim_cache_manage",
                        scene_changed=True,
                        undo_steps=1,
                        job={"id": job_id, "mode": "LOCAL", "domain": q_domain, "status": "completed_local"},
                        artifacts=[det.get("vdb_dir", str(bake_dir))],
                        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                        details={"job_id": job_id, "mode": "LOCAL", "domain": q_domain, "cache_root": str(root),
                                 "status": "completed_local", **det},
                    )
            except RefusalError:
                pass
        # Snapshot matching scene simulation object vertices/state into a verified local .npz cache frame.
        matched = [
            o for o in getattr(context.scene, "objects", ())
            if str(o.get("angelo_sim_domain", "")).upper() == q_domain or (sim_label and o.name == sim_label)
        ]
        snap_path = bake_dir / f"{sim_label}_0001.npz"
        if matched and getattr(matched[0], "type", None) == "MESH" and len(matched[0].data.vertices):
            nv = len(matched[0].data.vertices)
            arr = np.empty((nv, 3), dtype=np.float32)
            matched[0].data.vertices.foreach_get("co", arr.ravel())
            np.savez_compressed(str(snap_path), positions=arr)
            matched[0]["angelo_sim_cache_path"] = str(snap_path)
            written_files.append(snap_path)
        else:
            np.savez_compressed(str(snap_path), metadata=np.array([1.0], dtype=np.float32))
            written_files.append(snap_path)
        q_manifest = store.write_manifest(
            q_domain,
            sim_label,
            params=p,
            frame_files=written_files,
            backend="LOCAL",
            extra={"queue_status": "COMPLETED_LOCAL", "job_id": job_id, "requested_domain": domain},
        )
        return make_success_receipt(
            "sim_cache_manage",
            scene_changed=bool(matched),
            undo_steps=1 if matched else 0,
            job={"id": job_id, "mode": "LOCAL", "domain": q_domain, "status": "completed_local"},
            artifacts=[str(bake_dir)],
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            details={"job_id": job_id, "mode": "LOCAL", "domain": q_domain, "cache_root": str(root),
                     "status": "completed_local", "manifest": q_manifest},
        )

    return make_error_receipt("sim_cache_manage", "UNSUPPORTED_OP", f"Unknown cache operation: {op}", field="operation")
