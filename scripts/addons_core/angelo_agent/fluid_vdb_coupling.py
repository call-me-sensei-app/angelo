# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Sparse OpenVDB (.vdb) Exporter/Loader + Two-Way Liquid <-> Rigid Body & Cloth Coupling."""

import os
from pathlib import Path
import tempfile

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .v300_path_guard import require_write_path
from . import mesh_buffers


def spatial_neighbors(pos, h):
    """O(N) 3D spatial hash neighbor lookup returning list of neighbor index lists within radius h."""
    inv_h = 1.0 / max(1e-6, h)
    cells = np.floor(pos * inv_h).astype(np.int64)
    buckets = {}
    for i, c in enumerate(cells):
        buckets.setdefault((int(c[0]), int(c[1]), int(c[2])), []).append(i)
    nbrs = [[] for _ in range(len(pos))]
    offsets = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)]
    for key, idxs in buckets.items():
        kx, ky, kz = key
        cand = []
        for dx, dy, dz in offsets:
            b = buckets.get((kx + dx, ky + dy, kz + dz))
            if b:
                cand.extend(b)
        for i in idxs:
            nbrs[i] = cand
    return nbrs


def export_sparse_smoke_vdb(dens_3d, temp_3d, domain_size_m, out_path, *, voxel_size_m=None, include_flame=True):
    """Atomically write a sparse OpenVDB (.vdb) with pruned density, temperature, and optional flame FloatGrids."""
    try:
        import openvdb
    except ImportError:
        return None
    out_file = require_write_path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    n = int(max(dens_3d.shape))
    voxel = float(voxel_size_m) if (voxel_size_m is not None and float(voxel_size_m) > 0.0) else (float(domain_size_m) / float(max(1, n)))

    # OpenVDB copyFromArray indexes (x, y, z) whereas our solver arrays are (z, y, x)
    d_xyz = np.ascontiguousarray(np.transpose(dens_3d, (2, 1, 0)), dtype=np.float32)
    t_xyz = np.ascontiguousarray(np.transpose(temp_3d, (2, 1, 0)), dtype=np.float32)
    d_xyz[d_xyz < 0.012] = 0.0
    t_xyz[t_xyz < 0.05] = 0.0

    grid_specs = [("density", d_xyz), ("temperature", t_xyz)]
    if include_flame:
        f_xyz = np.ascontiguousarray(np.maximum(0.0, t_xyz - 0.65), dtype=np.float32)
        f_xyz[f_xyz < 0.05] = 0.0
        grid_specs.append(("flame", f_xyz))

    grids = []
    for gname, arr in grid_specs:
        g = openvdb.FloatGrid()
        g.name = gname
        g.gridClass = openvdb.GridClass.FOG_VOLUME
        g.copyFromArray(arr)
        g.prune(1e-3)
        g.transform = openvdb.createLinearTransform(voxel)
        grids.append(g)

    tmp_file = out_file.with_name(f".{out_file.name}.{os.getpid()}.tmp.vdb")
    try:
        openvdb.write(str(tmp_file), grids=grids)
        os.replace(str(tmp_file), str(out_file))
    except Exception:
        if tmp_file.exists():
            try:
                tmp_file.unlink()
            except OSError:
                pass
        raise
    active_total = sum(int(g.activeVoxelCount()) for g in grids)
    return {
        "vdb_path": str(out_file),
        "bytes": int(out_file.stat().st_size),
        "active_voxels": active_total,
        "voxel_size_m": voxel,
        "grids": [g.name for g in grids],
    }


def export_sparse_smoke_vdb_sequence(
    frame_grids,
    domain_size_m,
    out_dir,
    *,
    prefix="smoke",
    frame_start=1,
    fps=24.0,
    params=None,
    backend="CPU",
    domain_min=None,
    voxel_size_m=None,
    include_flame=True,
):
    """Atomically write an animated sparse OpenVDB sequence (``<prefix>_0001.vdb ..``) + cache manifest."""
    try:
        import openvdb  # noqa: F401
    except ImportError:
        return None
    from .studios.sim_cache.store import SimCacheStore
    from .v300_path_guard import safe_filename

    root_dir = require_write_path(out_dir)
    safe_prefix = safe_filename(prefix, fallback="smoke")
    store = SimCacheStore(root_dir)
    seq_dir = store.domain_dir("SMOKE", safe_prefix)
    require_write_path(seq_dir)
    seq_dir.mkdir(parents=True, exist_ok=True)

    # Write all new frames atomically first; only prune stale trailing frames after success!
    written = []
    written_set = set()
    total_active = 0
    for idx, (dens_3d, temp_3d) in enumerate(frame_grids):
        fnum = int(frame_start) + idx
        fpath = seq_dir / f"{safe_prefix}_{fnum:04d}.vdb"
        info = export_sparse_smoke_vdb(
            dens_3d,
            temp_3d,
            domain_size_m,
            str(fpath),
            voxel_size_m=voxel_size_m,
            include_flame=include_flame,
        )
        if info is not None:
            written.append(fpath)
            written_set.add(fpath.name)
            total_active += int(info.get("active_voxels", 0))

    if written:
        for old_vdb in seq_dir.glob(f"{safe_prefix}_*.vdb"):
            if old_vdb.is_file() and old_vdb.name not in written_set:
                try:
                    old_vdb.unlink()
                except OSError:
                    pass

    manifest_params = dict(params or {"domain_size_m": domain_size_m, "frames": len(written)})
    if domain_min is not None:
        manifest_params["domain_min"] = [float(v) for v in domain_min]
    if voxel_size_m is not None:
        manifest_params["voxel_size_m"] = float(voxel_size_m)
    manifest = store.write_manifest(
        "SMOKE",
        safe_prefix,
        params=manifest_params,
        frame_files=written,
        frame_start=frame_start,
        fps=fps,
        backend=backend,
        extra={
            "is_sequence": True,
            "sample_count": len(written),
            "total_active_voxels": total_active,
        },
    )
    return {
        "vdb_dir": str(seq_dir),
        "first_vdb_path": str(written[0]) if written else "",
        "frame_count": len(written),
        "frame_start": int(frame_start),
        "domain_min": [float(v) for v in domain_min] if domain_min is not None else None,
        "total_bytes": int(manifest["total_bytes"]),
        "total_active_voxels": total_active,
        "manifest": manifest,
    }


def materialize_smoke_vdb_volume(
    scene,
    name,
    vdb_path,
    domain_size_m,
    blackbody=False,
    *,
    is_sequence=False,
    frame_duration=1,
    frame_start=1,
    domain_min=None,
    is_steam=False,
):
    """Create a native Blender Volume object streaming a single or animated OpenVDB .vdb sequence."""
    vol = bpy.data.volumes.new(f"{name}_VDB")
    vol.filepath = str(vdb_path)
    vol.is_sequence = bool(is_sequence)
    if is_sequence:
        vol.frame_duration = max(1, int(frame_duration))
        vol.frame_start = int(frame_start)
        # Blender computes frame = (scene_frame - frame_start + 1) + frame_offset!
        vol.frame_offset = int(frame_start) - 1
        if hasattr(vol, "sequence_mode"):
            vol.sequence_mode = "CLIP"
    obj = bpy.data.objects.new(name, vol)
    obj["angelo_sim_domain"] = "SMOKE"
    obj["angelo_sim_cache_path"] = str(vdb_path)
    obj["angelo_sim_is_sequence"] = bool(is_sequence)
    if domain_min is not None and len(domain_min) == 3:
        obj.location = (float(domain_min[0]), float(domain_min[1]), float(domain_min[2]))
    else:
        half = 0.5 * float(domain_size_m)
        obj.location = (-half, -half, 0.0)
    scene.collection.objects.link(obj)

    mat = bpy.data.materials.new(f"{name}_VDBMat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    mout = nt.nodes.new("ShaderNodeOutputMaterial")
    pvol = nt.nodes.new("ShaderNodeVolumePrincipled")
    if blackbody:
        pvol.inputs["Color"].default_value = (0.32, 0.31, 0.34, 1.0)
        pvol.inputs["Density"].default_value = 3.2
        pvol.inputs["Anisotropy"].default_value = 0.35
        pvol.inputs["Blackbody Intensity"].default_value = 1.6
        pvol.inputs["Blackbody Tint"].default_value = (1.0, 0.65, 0.25, 1.0)
        pvol.inputs["Temperature"].default_value = 1600.0
    elif is_steam:
        pvol.inputs["Color"].default_value = (0.94, 0.95, 0.97, 1.0)
        pvol.inputs["Density"].default_value = 1.8
        pvol.inputs["Anisotropy"].default_value = 0.55
        pvol.inputs["Blackbody Intensity"].default_value = 0.0
    else:
        pvol.inputs["Color"].default_value = (0.72, 0.74, 0.77, 1.0)
        pvol.inputs["Density"].default_value = 2.6
        pvol.inputs["Anisotropy"].default_value = 0.35
        pvol.inputs["Blackbody Intensity"].default_value = 0.0
    nt.links.new(pvol.outputs["Volume"], mout.inputs["Volume"])
    obj.data.materials.append(mat)
    return obj


def apply_two_way_fluid_coupling(pos, vel, mass, h, rigid_objs, cloth_objs, dt):
    """Apply physical two-way liquid <-> dynamic rigid-body buoyancy/drag and liquid <-> cloth hydrodynamic drag."""
    rigid_updates = []
    cloth_updates = []
    h_int = max(0.08, float(h) * 1.6)
    rho_water = 1000.0

    # 1. Dynamic Rigid-Body Two-Way Coupling (Archimedes buoyancy + particle momentum exchange!)
    for ro in (rigid_objs or ()):
        if ro is None or ro.type != "MESH" or not ro.bound_box:
            continue
        corners = [ro.matrix_world @ Vector(c) for c in ro.bound_box]
        bmin = np.array([min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners)], dtype=np.float64)
        bmax = np.array([max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners)], dtype=np.float64)
        ctr = 0.5 * (bmin + bmax)
        half = np.maximum(0.05, 0.5 * (bmax - bmin))
        vol = float(np.prod(2.0 * half))
        # Default buoyant oak/plastic rigid mass (600 kg/m^3 -> positive buoyancy in 1000 kg/m^3 water!)
        rb_density = float(ro.get("angelo_rigid_density", 600.0))
        rb_mass = max(0.5, rb_density * vol)

        # Find particles overlapping expanded rigid AABB
        near = np.all((pos >= bmin - h_int) & (pos <= bmax + h_int), axis=1)
        idx = np.nonzero(near)[0]
        if len(idx) == 0:
            continue

        # Hydrodynamic impulse transferred from fluid to rigid body + Archimedes buoyancy
        rel = pos[idx] - ctr[None, :]
        inside = np.all(np.abs(rel) <= half[None, :], axis=1)
        sub_frac = min(1.0, len(idx) / max(8.0, vol / max(1e-6, (h * 0.65) ** 3)))
        # Upward buoyancy acts on displaced fluid volume (vol * sub_frac); gravity acts on full rigid body mass (rb_density * vol)
        f_buoy = np.array([0.0, 0.0, (rho_water * sub_frac - rb_density) * vol * 9.81], dtype=np.float64)
        mean_v_fluid = vel[idx].mean(axis=0)
        # Quadratic hydrodynamic drag F_d = 0.5 * rho * C_d * A_eff * |v| * v (in Newtons)
        area_eff = (vol ** (2.0 / 3.0)) * max(0.15, sub_frac)
        f_drag = mean_v_fluid * (0.5 * rho_water * 1.05 * area_eff * float(np.linalg.norm(mean_v_fluid)))
        accel = (f_buoy + f_drag) / rb_mass
        delta_loc = np.clip(accel * (dt * dt) * 6.0, -0.35, 0.35)

        # Equal-and-opposite reaction pushes overlapping fluid particles outward from rigid surface
        if np.any(inside):
            in_ids = idx[inside]
            d_rel = pos[in_ids] - ctr[None, :]
            norms = np.linalg.norm(d_rel, axis=1, keepdims=True)
            nrm = np.where(norms[:, 0:1] > 1e-6, d_rel / np.maximum(1e-6, norms), np.array([[0.0, 0.0, 1.0]]))
            pos[in_ids] += nrm * (h * 0.25)
            vel[in_ids] += nrm * 0.35 + delta_loc / max(1e-4, dt) * 0.25

        new_loc = (float(ro.location.x + delta_loc[0]), float(ro.location.y + delta_loc[1]), float(ro.location.z + delta_loc[2]))
        rigid_updates.append({
            "object": ro.name,
            "new_location": new_loc,
            "delta_location": [round(float(x), 5) for x in delta_loc],
            "coupled_particles": int(len(idx)),
            "submerged_fraction": round(float(sub_frac), 3),
        })

    # 2. Liquid <-> Cloth Hydrodynamic Drag & Wet-Weight Sag Coupling
    for co in (cloth_objs or ()):
        if co is None or co.type != "MESH" or len(co.data.vertices) == 0:
            continue
        nv = len(co.data.vertices)
        lco = np.empty(nv * 3, dtype=np.float32)
        mesh_buffers.read_positions(co.data, lco)
        lco = lco.reshape((nv, 3)).astype(np.float64)
        mw = np.array(co.matrix_world, dtype=np.float64)
        wco = lco @ mw[:3, :3].T + mw[:3, 3]
        inv_rot = np.linalg.pinv(mw[:3, :3])
        cmin, cmax = wco.min(axis=0) - h_int, wco.max(axis=0) + h_int
        near = np.all((pos >= cmin) & (pos <= cmax), axis=1)
        p_ids = np.nonzero(near)[0]
        if len(p_ids) == 0:
            continue
        # Pin top edge of cloth if hanging; transfer fluid velocity drag & wet-weight sag to wetted vertices
        z_top = float(wco[:, 2].max())
        free = wco[:, 2] < (z_top - 0.03)
        p_sub = pos[p_ids]
        v_sub = vel[p_ids]
        wetted = 0
        delta_w = np.zeros_like(wco)
        for vi in np.nonzero(free)[0]:
            dists = np.linalg.norm(p_sub - wco[vi][None, :], axis=1)
            hit = dists < h_int
            if np.any(hit):
                wetted += 1
                avg_v = v_sub[hit].mean(axis=0)
                # Hydrodynamic drag + modest wet-fabric gravitational sag
                delta_w[vi] = np.clip(avg_v * (dt * 0.45) + np.array([0.0, 0.0, -0.015]), -0.18, 0.18)
                # Reaction slows particles passing across wet cloth
                v_sub[hit] *= 0.85
        vel[p_ids] = v_sub
        if wetted > 0:
            new_local = (lco + delta_w @ inv_rot.T).astype(np.float32)
            cloth_updates.append({
                "object": co.name,
                "wetted_vertices": int(wetted),
                "max_sag_m": round(float(np.linalg.norm(delta_w, axis=1).max()), 5),
                "new_coords": new_local,
            })

    return rigid_updates, cloth_updates
