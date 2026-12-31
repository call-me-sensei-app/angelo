# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Sparse Navier-Stokes Smoke/Fire Combustion Solver & Incompressible PBF/SPH Coupled Liquid Solver (v3.0.0)."""

import math
import time

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .fluid_vdb_coupling import spatial_neighbors as _spatial_neighbors
from .gpu_sim_apic_fluid_bridge import ApicFluidError
from .gpu_sim_native_bridge import run_liquid_native, run_smoke_native
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path
from . import mesh_buffers


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _advect_trilinear(field, u, v, w, dt, n, cell):
    """Vectorized 3D semi-Lagrangian trilinear back-trace advection in cell-normalized units."""
    grid = np.arange(n, dtype=np.float32)
    gz, gy, gx = np.meshgrid(grid, grid, grid, indexing="ij")
    inv_c = np.float32(dt / max(1e-6, cell))
    sx = np.clip(gx - inv_c * u, 0.0, float(n - 1))
    sy = np.clip(gy - inv_c * v, 0.0, float(n - 1))
    sz = np.clip(gz - inv_c * w, 0.0, float(n - 1))
    x0 = np.minimum(sx.astype(np.int32), max(0, n - 2))
    y0 = np.minimum(sy.astype(np.int32), max(0, n - 2))
    z0 = np.minimum(sz.astype(np.int32), max(0, n - 2))
    x1, y1, z1 = np.minimum(x0 + 1, n - 1), np.minimum(y0 + 1, n - 1), np.minimum(z0 + 1, n - 1)
    tx, ty, tz = sx - x0, sy - y0, sz - z0
    c00 = field[z0, y0, x0] * (1 - tx) + field[z0, y0, x1] * tx
    c10 = field[z0, y1, x0] * (1 - tx) + field[z0, y1, x1] * tx
    c01 = field[z1, y0, x0] * (1 - tx) + field[z1, y0, x1] * tx
    c11 = field[z1, y1, x0] * (1 - tx) + field[z1, y1, x1] * tx
    return (c00 * (1 - ty) + c10 * ty) * (1 - tz) + (c01 * (1 - ty) + c11 * ty) * tz


def _project_incompressible(u, v, w, cell, iters=12):
    """Non-periodic interior Jacobi Poisson pressure projection enforcing div(u) = 0 with wall BCs."""
    inv_2c = np.float32(0.5 / max(1e-6, cell))
    div = np.zeros_like(u)
    if u.shape[0] > 2:
        div[1:-1, 1:-1, 1:-1] = -np.float32(0.5 * cell) * (
            (u[1:-1, 1:-1, 2:] - u[1:-1, 1:-1, :-2])
            + (v[1:-1, 2:, 1:-1] - v[1:-1, :-2, 1:-1])
            + (w[2:, 1:-1, 1:-1] - w[:-2, 1:-1, 1:-1])
        )
    p = np.zeros_like(div)
    for _ in range(iters):
        if u.shape[0] > 2:
            p[1:-1, 1:-1, 1:-1] = (
                div[1:-1, 1:-1, 1:-1]
                + p[1:-1, 1:-1, :-2] + p[1:-1, 1:-1, 2:]
                + p[1:-1, :-2, 1:-1] + p[1:-1, 2:, 1:-1]
                + p[:-2, 1:-1, 1:-1] + p[2:, 1:-1, 1:-1]
            ) / 6.0
        p[0, :, :], p[-1, :, :] = p[1, :, :], p[-2, :, :]
        p[:, 0, :], p[:, -1, :] = p[:, 1, :], p[:, -2, :]
        p[:, :, 0], p[:, :, -1] = p[:, :, 1], p[:, :, -2]
    if u.shape[0] > 2:
        u[1:-1, 1:-1, 1:-1] -= inv_2c * (p[1:-1, 1:-1, 2:] - p[1:-1, 1:-1, :-2])
        v[1:-1, 1:-1, 1:-1] -= inv_2c * (p[1:-1, 2:, 1:-1] - p[1:-1, :-2, 1:-1])
        w[1:-1, 1:-1, 1:-1] -= inv_2c * (p[2:, 1:-1, 1:-1] - p[:-2, 1:-1, 1:-1])
    for arr in (u, v, w):
        arr[0, :, :] = arr[-1, :, :] = arr[:, 0, :] = arr[:, -1, :] = arr[:, :, 0] = arr[:, :, -1] = 0.0
    max_div = float(np.abs(inv_2c * (
        (u[1:-1, 1:-1, 2:] - u[1:-1, 1:-1, :-2])
        + (v[1:-1, 2:, 1:-1] - v[1:-1, :-2, 1:-1])
        + (w[2:, 1:-1, 1:-1] - w[:-2, 1:-1, 1:-1])
    )).max()) if u.shape[0] > 2 else 0.0
    return u, v, w, max_div


def _run_smoke_fire_solver(p, fps=24.0, is_staged=False):
    t0 = time.perf_counter()
    n = int(p["grid_res"])
    dom = float(p["domain_size_m"])
    cell = dom / float(n)
    dt = min(0.15, 1.0 / max(1.0, float(fps)))
    inv_2c = np.float32(0.5 / max(1e-6, cell))
    u, v, w = np.zeros((n, n, n), dtype=np.float32), np.zeros((n, n, n), dtype=np.float32), np.zeros((n, n, n), dtype=np.float32)
    dens, temp, fuel = np.zeros((n, n, n), dtype=np.float32), np.zeros((n, n, n), dtype=np.float32), np.zeros((n, n, n), dtype=np.float32)

    lin = np.linspace(-0.5 * dom + 0.5 * cell, 0.5 * dom - 0.5 * cell, n, dtype=np.float32)
    zz, yy, xx = np.meshgrid(np.linspace(0.5 * cell, dom - 0.5 * cell, n, dtype=np.float32), lin, lin, indexing="ij")
    sim_mode = str(p.get("sim_mode") or "FIRE_EXPLOSION").upper()
    native = None
    if sim_mode == "STEAM_PLUME":
        try:
            from .studios.apic_fluid.ops import run_native_bfecc_steam_frames
            ep = p["emitter_pos"]
            er = max(cell * 1.1, float(p["emitter_radius"]))
            bf = run_native_bfecc_steam_frames(
                grid_dims=(n, n, n),
                dx=cell,
                domain_min=(-0.5 * dom, -0.5 * dom, 0.0),
                frames=max(1, int(p["frames"])),
                fps=fps,
                sim_mode="STEAM_PLUME",
                advection_mode="BFECC",
                buoyancy=float(p["buoyancy"]),
                vorticity=float(p["vorticity"]),
                cooling_rate=float(p["cooling_rate"]),
                emitter_kind="SPHERE",
                emitter_pos=(float(ep[0]), float(ep[1]), float(ep[2])),
                emitter_radius_m=er,
            )
            if bf and bf.get("frame_grids"):
                d_last, t_last = bf["frame_grids"][-1]
                native = (d_last, t_last, float(bf.get("max_div", 0.0)), str(bf.get("backend", "CPU")))
        except Exception:
            native = None
    if native is None:
        native = run_smoke_native(p, fps=fps)
    if native is not None:
        dens, temp, max_div, backend_name = native
    else:
        backend_name = "NUMPY"
        ep = p["emitter_pos"]
        er = max(cell * 1.1, float(p["emitter_radius"]))
        em_mask = ((xx - ep[0]) ** 2 + (yy - ep[1]) ** 2 + (zz - ep[2]) ** 2) <= (er * er)
        is_fire = p["sim_mode"] == "FIRE_EXPLOSION"
        buoy, vort, cool = float(p["buoyancy"]), float(p["vorticity"]), float(p["cooling_rate"])
        frate = float(p["fuel_rate"]) if is_fire else 0.0

        max_div = 0.0
        for f in range(int(p["frames"])):
            inj = 1.0 if (not is_fire or f < max(4, int(p["frames"]) // 2)) else 0.25
            dens[em_mask] = np.clip(dens[em_mask] + 0.65 * inj, 0.0, 2.0)
            temp[em_mask] = np.clip(temp[em_mask] + (1.8 if is_fire else 0.9) * inj, 0.0, 4.0)
            if is_fire:
                fuel[em_mask] = np.clip(fuel[em_mask] + frate * 0.4 * inj, 0.0, 2.0)
                burn = np.minimum(fuel, 0.35 * np.where(temp > 0.2, 1.0, 0.0))
                fuel -= burn
                temp += burn * 2.2
                dens += burn * 0.35
                u += (xx - ep[0]) * burn * 1.4
                v += (yy - ep[1]) * burn * 1.4
                w += (zz - ep[2]) * burn * 1.4

            w += dt * (buoy * temp - 0.35 * dens)

            # Non-periodic interior vorticity confinement (zero cross-wall wrap)
            if vort > 1e-4 and n > 2:
                wx = np.zeros_like(u)
                wy = np.zeros_like(u)
                wz = np.zeros_like(u)
                wx[1:-1, 1:-1, 1:-1] = inv_2c * ((w[1:-1, 2:, 1:-1] - w[1:-1, :-2, 1:-1]) - (v[2:, 1:-1, 1:-1] - v[:-2, 1:-1, 1:-1]))
                wy[1:-1, 1:-1, 1:-1] = inv_2c * ((u[2:, 1:-1, 1:-1] - u[:-2, 1:-1, 1:-1]) - (w[1:-1, 1:-1, 2:] - w[1:-1, 1:-1, :-2]))
                wz[1:-1, 1:-1, 1:-1] = inv_2c * ((v[1:-1, 1:-1, 2:] - v[1:-1, 1:-1, :-2]) - (u[1:-1, 2:, 1:-1] - u[1:-1, :-2, 1:-1]))
                omag = np.sqrt(wx * wx + wy * wy + wz * wz) + 1e-5
                nx = inv_2c * (omag[1:-1, 1:-1, 2:] - omag[1:-1, 1:-1, :-2])
                ny = inv_2c * (omag[1:-1, 2:, 1:-1] - omag[1:-1, :-2, 1:-1])
                nz = inv_2c * (omag[2:, 1:-1, 1:-1] - omag[:-2, 1:-1, 1:-1])
                nlen = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-5
                nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
                s_v = np.float32(dt * vort * cell)
                u[1:-1, 1:-1, 1:-1] += s_v * (ny * wz[1:-1, 1:-1, 1:-1] - nz * wy[1:-1, 1:-1, 1:-1])
                v[1:-1, 1:-1, 1:-1] += s_v * (nz * wx[1:-1, 1:-1, 1:-1] - nx * wz[1:-1, 1:-1, 1:-1])
                w[1:-1, 1:-1, 1:-1] += s_v * (nx * wy[1:-1, 1:-1, 1:-1] - ny * wx[1:-1, 1:-1, 1:-1])

            u, v, w, max_div = _project_incompressible(u, v, w, cell, iters=10)
            u_n = _advect_trilinear(u, u, v, w, dt, n, cell)
            v_n = _advect_trilinear(v, u, v, w, dt, n, cell)
            w_n = _advect_trilinear(w, u, v, w, dt, n, cell)
            u, v, w, max_div = _project_incompressible(u_n, v_n, w_n, cell, iters=8)

            dens = _advect_trilinear(dens, u, v, w, dt, n, cell) * math.exp(-0.1 * dt)
            temp = _advect_trilinear(temp, u, v, w, dt, n, cell) * math.exp(-max(0.0, cool) * dt)
            if is_fire:
                fuel = _advect_trilinear(fuel, u, v, w, dt, n, cell) * math.exp(-0.15 * dt)

    # Extract sparse active voxels above density/temperature threshold!
    active = (dens > 0.04) | (temp > 0.12)
    pts = np.stack([xx[active], yy[active], zz[active]], axis=-1)
    d_vals = dens[active]
    t_vals = temp[active]
    vdb_info = None
    vdb_deferred = None
    if p.get("vdb_export_path"):
        out_vdb = require_write_path(p["vdb_export_path"])
        if is_staged:
            vdb_deferred = (dens.copy(), temp.copy(), dom, str(out_vdb))
            vdb_info = {"planned": True, "vdb_path": str(out_vdb)}
        else:
            from .fluid_vdb_coupling import export_sparse_smoke_vdb
            vdb_info = export_sparse_smoke_vdb(dens, temp, dom, str(out_vdb), include_flame=(sim_mode == "FIRE_EXPLOSION"))
    return {
        "pts": pts.tolist(), "density": d_vals.tolist(), "temperature": t_vals.tolist(),
        "voxel_size": cell, "grid_res": n, "domain_size_m": dom, "active_voxels": int(active.sum()),
        "sparse_ratio": round(float(active.mean()), 4), "vdb": vdb_info, "_vdb_deferred": vdb_deferred,
        "max_temp": round(float(temp.max()), 3), "max_div": round(max_div, 5),
        "sim_mode": sim_mode,
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2), "backend": backend_name,
    }


def materialize_smoke_volume(scene, name, res, blackbody=True):
    is_steam = str(res.get("sim_mode") or "").upper() == "STEAM_PLUME"
    if res.get("vdb") and res["vdb"].get("vdb_path"):
        from .fluid_vdb_coupling import materialize_smoke_vdb_volume
        return materialize_smoke_vdb_volume(
            scene, name, res["vdb"]["vdb_path"], res.get("domain_size_m", 4.0),
            blackbody=blackbody, is_steam=is_steam,
        )
    mesh = bpy.data.meshes.new(f"{name}_Voxels")
    pts = res["pts"] or [(0.0, 0.0, 0.2)]
    mesh.from_pydata(pts, [], [])
    mesh.update()
    if res["pts"]:
        ad = mesh.attributes.new("density", "FLOAT", "POINT")
        ad.data.foreach_set("value", np.array(res["density"], dtype=np.float32))
        at = mesh.attributes.new("temperature", "FLOAT", "POINT")
        at.data.foreach_set("value", np.array(res["temperature"], dtype=np.float32))
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)

    # Wire live Geometry Nodes Points -> Volume (+ parented FlameCore volume when blackbody=True)!
    def _build_vol_gn(gname, mat_use, vox_amt, rad, dens_val):
        ng = bpy.data.node_groups.new(gname, "GeometryNodeTree")
        ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
        p2v = ng.nodes.new("GeometryNodePointsToVolume")
        p2v.inputs["Voxel Amount"].default_value = vox_amt
        p2v.inputs["Radius"].default_value = rad
        p2v.inputs["Density"].default_value = dens_val
        sm = ng.nodes.new("GeometryNodeSetMaterial")
        sm.inputs["Material"].default_value = mat_use
        ng.links.new(ni.outputs["Geometry"], p2v.inputs["Points"])
        ng.links.new(p2v.outputs["Volume"], sm.inputs["Geometry"])
        ng.links.new(sm.outputs["Geometry"], no.inputs["Geometry"])
        return ng

    mat = bpy.data.materials.new(f"{name}_VolMat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    mout, pvol = nt.nodes.new("ShaderNodeOutputMaterial"), nt.nodes.new("ShaderNodeVolumePrincipled")
    if is_steam and not blackbody:
        pvol.inputs["Color"].default_value = (0.94, 0.95, 0.97, 1.0)
        pvol.inputs["Density"].default_value = 1.8
        pvol.inputs["Anisotropy"].default_value = 0.55
    else:
        pvol.inputs["Color"].default_value = (0.28, 0.27, 0.30, 1.0)
        pvol.inputs["Density"].default_value = 3.0
        pvol.inputs["Anisotropy"].default_value = 0.35
    pvol.inputs["Blackbody Intensity"].default_value = 0.0
    nt.links.new(pvol.outputs["Volume"], mout.inputs["Volume"])
    if mat.name not in [m.name for m in obj.data.materials if m is not None]:
        obj.data.materials.append(mat)
    vol_res = max(48, min(256, int(res.get("grid_res", 48))))
    mod = obj.modifiers.new("Angelo_SmokeVolume", "NODES")
    mod.node_group = _build_vol_gn(f"{name}_VolGN", mat, vol_res, float(res["voxel_size"]) * 1.25, 2.2)

    if blackbody and res["pts"]:
        hot_pts = [pt for pt, t in zip(res["pts"], res["temperature"]) if t > 0.85]
        if hot_pts:
            fmesh = bpy.data.meshes.new(f"{name}_FlameVoxels")
            fmesh.from_pydata(hot_pts, [], [])
            fmesh.update()
            fobj = bpy.data.objects.new(f"{name}_FlameCore", fmesh)
            fobj.parent = obj
            scene.collection.objects.link(fobj)
            fmat = bpy.data.materials.new(f"{name}_FlameMat")
            if fmat.node_tree is None:
                fmat.use_nodes = True
            fnt = fmat.node_tree
            fnt.nodes.clear()
            fo, fp = fnt.nodes.new("ShaderNodeOutputMaterial"), fnt.nodes.new("ShaderNodeVolumePrincipled")
            vi = fnt.nodes.new("ShaderNodeVolumeInfo")
            em_mul = fnt.nodes.new("ShaderNodeMath")
            em_mul.operation, em_mul.inputs[1].default_value = "MULTIPLY", 7.5
            fnt.links.new(vi.outputs["Density"], em_mul.inputs[0])
            fp.inputs["Color"].default_value = (1.0, 0.45, 0.08, 1.0)
            fp.inputs["Density"].default_value = 1.6
            fp.inputs["Emission Color"].default_value = (1.0, 0.42, 0.06, 1.0)
            fp.inputs["Blackbody Intensity"].default_value = 0.0
            fnt.links.new(em_mul.outputs["Value"], fp.inputs["Emission Strength"])
            fnt.links.new(fp.outputs["Volume"], fo.inputs["Volume"])
            fobj.data.materials.append(fmat)
            fmod = fobj.modifiers.new("Angelo_FlameVolume", "NODES")
            fmod.node_group = _build_vol_gn(f"{name}_FlameGN", fmat, vol_res, float(res["voxel_size"]) * 1.05, 2.0)
    return obj


def apply_fluid_smoke_fire_sim(context, operation):
    """Run sparse 3D Navier-Stokes smoke/fire/explosion or BFECC steam simulation and materialize Principled Volume."""
    p = operation["parameters"]
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    sim_mode = str(p.get("sim_mode") or "FIRE_EXPLOSION").upper()
    raw_bb = p.get("material_blackbody")
    blackbody = bool(raw_bb) if raw_bb is not None else (sim_mode == "FIRE_EXPLOSION")
    res = _run_smoke_fire_solver(p, fps=float(getattr(context.scene.render, "fps", 24)), is_staged=is_staged)
    if is_staged:
        context.extras.setdefault("v300_smoke_builds", []).append({
            "name": p["domain_name"], "res": res, "blackbody": blackbody,
        })
    else:
        materialize_smoke_volume(context.scene, p["domain_name"], res, blackbody)
    _update_stage(context)
    return {
        "domain_name": p["domain_name"], "sim_mode": sim_mode, "material_blackbody": blackbody,
        "active_voxels": res["active_voxels"],
        "sparse_ratio": res["sparse_ratio"], "max_temp": res["max_temp"],
        "max_divergence": res["max_div"], "sim_ms": res["sim_ms"],
        "vdb": res.get("vdb"), "backend": res.get("backend", "NUMPY"),
    }


def _run_pbf_liquid_solver(p, colliders, fps=24.0):
    """Incompressible Position-Based Fluids (PBF/SPH) solver with O(N) spatial hash & BVH coupling."""
    t0 = time.perf_counter()
    n_p = int(p["particle_count"] if p.get("particle_count") is not None else 192)
    b = p.get("domain_bounds") or [-1.2, -1.2, 0.0, 1.2, 1.2, 2.6]
    frames = int(p["frames"] if p.get("frames") is not None else 14)
    mn = np.array(b[:3], dtype=np.float64)
    mx = np.array(b[3:6], dtype=np.float64)
    margin = np.minimum(0.02, 0.25 * np.maximum(1e-4, mx - mn))
    h = float(p["smoothing_radius"])
    h2 = h * h
    rho0 = float(p["rest_density"] if p.get("rest_density") is not None else 1000.0)
    visc = float(p["viscosity"])
    dt = (1.0 / max(1.0, float(fps))) / max(1, int(p["substeps"]))

    side = max(2, int(round(n_p ** (1.0 / 3.0))))
    sp = h * 0.62
    cx, cy = 0.5 * (mn[0] + mx[0]), 0.5 * (mn[1] + mx[1])
    z_top = mn[2] + 0.55 * (mx[2] - mn[2])
    pts = []
    for iz in range(side + 4):
        for iy in range(side):
            for ix in range(side):
                if len(pts) >= n_p:
                    break
                pts.append([cx + (ix - 0.5 * side) * sp, cy + (iy - 0.5 * side) * sp, z_top + iz * sp])
            if len(pts) >= n_p:
                break
    pos = np.array(pts[:n_p], dtype=np.float64)
    vel = np.zeros_like(pos)
    mass = rho0 * (sp ** 3)
    poly6_c = 315.0 / (64.0 * math.pi * (h ** 9))
    spiky_c = -45.0 / (math.pi * (h ** 6))

    col_bvhs = []
    col_tris = []
    for co in colliders:
        bm = bmesh.new()
        bm.from_mesh(co.data)
        bmesh.ops.transform(bm, matrix=co.matrix_world, verts=bm.verts)
        if co.matrix_world.determinant() < 0.0:
            bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        for f in bm.faces:
            if len(f.verts) == 3:
                col_tris.append([c for v in f.verts for c in (v.co.x, v.co.y, v.co.z)])
        col_bvhs.append((co, BVHTree.FromBMesh(bm)))
        bm.free()

    tri_arr = np.array(col_tris, dtype=np.float32) if col_tris else None
    native = run_liquid_native(
        pos, vel, h, rho0, mass, visc, dt, frames, int(p["substeps"]), 2,
        mn, mx, margin, collider_tris=tri_arr,
    )
    if native is not None:
        pos_n, vel_n, col_hits, backend_name = native
        pos, vel = pos_n.astype(np.float64), vel_n.astype(np.float64)
    else:
        backend_name = "NUMPY"
        col_hits = 0
        for _f in range(frames):
            for _s in range(int(p["substeps"])):
                vel[:, 2] -= 9.81 * dt
                pred = pos + vel * dt
                nbrs = _spatial_neighbors(pred, h)
                for _it in range(2):
                    lam = np.zeros(n_p, dtype=np.float64)
                    grads_cache = [None] * n_p
                    for i in range(n_p):
                        js = nbrs[i]
                        if not js:
                            continue
                        j_arr = np.asarray(js, dtype=np.int32)
                        diff = pred[i][None, :] - pred[j_arr]
                        r2 = np.sum(diff * diff, axis=1)
                        in_h = r2 < h2
                        rho_i = mass * float(np.sum(poly6_c * ((h2 - r2[in_h]) ** 3)))
                        c_i = max(0.0, rho_i / rho0 - 1.0)
                        nz = in_h & (r2 > 1e-12)
                        if not np.any(nz):
                            continue
                        r_nz = np.sqrt(r2[nz])
                        gw = (spiky_c * (((h - r_nz) ** 2) / r_nz))[:, None] * diff[nz]
                        grads_cache[i] = (j_arr[nz], gw)
                        if c_i > 0.0:
                            g_i = (mass / rho0) * np.sum(gw, axis=0)
                            s_g2 = float(np.dot(g_i, g_i) + np.sum(((mass / rho0) * gw) ** 2))
                            lam[i] = -c_i / (s_g2 + 1e-3)
                    dp = np.zeros_like(pred)
                    for i in range(n_p):
                        entry = grads_cache[i]
                        if entry is None:
                            continue
                        j_nz, gw = entry
                        dp[i] = (mass / rho0) * np.sum((lam[i] + lam[j_nz])[:, None] * gw, axis=0)
                    pred += np.clip(dp, -0.35 * h, 0.35 * h)
                    # Collider projection inside PBF loop with signed normal check before domain bounds
                    for _co, bvh in col_bvhs:
                        for i in range(n_p):
                            loc, nrm, _fi, dist = bvh.find_nearest(Vector(pred[i]))
                            if loc is not None:
                                loc_np, n_np = np.array(loc, dtype=np.float64), np.array(nrm, dtype=np.float64)
                                signed_d = float(np.dot(pred[i] - loc_np, n_np))
                                if signed_d < h * 0.45 and dist < h * 1.2:
                                    pred[i] = loc_np + n_np * (h * 0.48)
                                    col_hits += 1
                    pred = np.clip(pred, mn + margin, mx - margin)

                vel = (pred - pos) / max(1e-6, dt)
                # Symmetric momentum-conserving XSPH viscosity with dt scaling
                if visc > 1e-5:
                    v_delta = np.zeros_like(vel)
                    v_scale = min(0.5, visc * dt * 12.0) * (mass / rho0)
                    for i in range(n_p):
                        js = nbrs[i]
                        if not js:
                            continue
                        j_arr = np.asarray(js, dtype=np.int32)
                        diff = pred[i][None, :] - pred[j_arr]
                        r2 = np.sum(diff * diff, axis=1)
                        in_h = (r2 > 1e-12) & (r2 < h2)
                        if np.any(in_h):
                            w_ij = poly6_c * ((h2 - r2[in_h]) ** 3)
                            dv = (vel[j_arr[in_h]] - vel[i][None, :]) * w_ij[:, None]
                            v_delta[i] = v_scale * np.sum(dv, axis=0)
                    vel += v_delta
                pos = pred

    return {
        "pts": pos.tolist(), "vel": vel.tolist(), "smoothing_radius": h,
        "collider_hits": col_hits, "min_z": round(float(pos[:, 2].min()), 4),
        "max_z": round(float(pos[:, 2].max()), 4), "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "backend": backend_name,
    }


def materialize_liquid_surface(scene, name, res, build_mesh=True):
    mesh = bpy.data.meshes.new(f"{name}_Particles")
    mesh.from_pydata(res["pts"], [], [])
    mesh.update()
    if res.get("pts") and res.get("vel") and len(res["vel"]) == len(res["pts"]):
        av = mesh.attributes.new("velocity", "FLOAT_VECTOR", "POINT")
        av.data.foreach_set("vector", np.array(res["vel"], dtype=np.float32).ravel())
    obj = bpy.data.objects.new(name, mesh)
    obj["angelo_sim_domain"] = "LIQUID"
    obj["angelo_liquid_h"] = float(res.get("smoothing_radius", 0.24))
    scene.collection.objects.link(obj)
    if build_mesh:
        ng = bpy.data.node_groups.new(f"{name}_SurfGN", "GeometryNodeTree")
        ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
        p2v = ng.nodes.new("GeometryNodePointsToVolume")
        liq_res = max(48, min(192, int(round(32.0 + (max(1, len(res["pts"])) ** (1.0 / 3.0)) * 4.0))))
        p2v.inputs["Voxel Amount"].default_value = liq_res
        p2v.inputs["Radius"].default_value = float(res["smoothing_radius"]) * 0.85
        v2m = ng.nodes.new("GeometryNodeVolumeToMesh")
        v2m.inputs["Threshold"].default_value = 0.22
        smooth = ng.nodes.new("GeometryNodeSetShadeSmooth")
        smooth.inputs["Shade Smooth"].default_value = True
        ng.links.new(ni.outputs["Geometry"], p2v.inputs["Points"])
        ng.links.new(p2v.outputs["Volume"], v2m.inputs["Volume"])
        ng.links.new(v2m.outputs["Mesh"], smooth.inputs["Geometry"])

        mat = bpy.data.materials.new(f"{name}_WaterMat")
        if mat.node_tree is None:
            mat.use_nodes = True
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.78, 0.92, 0.99, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.03
            bsdf.inputs["IOR"].default_value = 1.333
            if "Transmission Weight" in bsdf.inputs:
                bsdf.inputs["Transmission Weight"].default_value = 0.95
        sm = ng.nodes.new("GeometryNodeSetMaterial")
        sm.inputs["Material"].default_value = mat
        ng.links.new(smooth.outputs["Geometry"], sm.inputs["Geometry"])
        ng.links.new(sm.outputs["Geometry"], no.inputs["Geometry"])
        mod = obj.modifiers.new("Angelo_LiquidSurface", "NODES")
        mod.node_group = ng
    return obj


def _should_use_apic_sparse(p):
    mode = str(p.get("solver_mode") or "AUTO").upper()
    if mode == "APIC_SPARSE":
        return True
    if mode == "PBF":
        return False
    # AUTO routes to Sparse-Tiled APIC when >= 4096 particles, any named preset, quality tier, pour stream,
    # container profile, surface tension, explicit cell_size_m, or animated USD cache is requested.
    pc = p.get("particle_count")
    if pc is not None and int(pc) >= 4096:
        return True
    if str(p.get("quality_tier") or "CUSTOM").upper() != "CUSTOM":
        return True
    if str(p.get("emitter_mode") or "BLOCK").upper() == "POUR_STREAM":
        return True
    if str(p.get("preset") or "CUSTOM").upper() != "CUSTOM":
        return True
    if str(p.get("container_profile") or "NONE").upper() != "NONE":
        return True
    if p.get("surface_tension") is not None and float(p["surface_tension"]) > 0.0:
        return True
    if bool(p.get("cache_sequence", False)) or bool(p.get("output_dir")):
        return True
    if p.get("cell_size_m") is not None:
        return True
    return False


def apply_fluid_liquid_sim(context, operation):
    """Run PBF/SPH or Sparse 8x8x8-Tiled GPU APIC liquid simulation (up to 5M particles, capillary tension, pour inflow, animated USD)."""
    p = operation["parameters"]
    op_kind = str(p.get("operation") or "SIMULATE").upper()
    if op_kind == "INSPECT_APIC":
        from .studios.apic_fluid.ops import inspect_apic_fluid_readiness
        from .studios.apic_fluid.presets import CONTAINER_PROFILE_NAMES, LIQUID_PRESET_NAMES, QUALITY_TIERS
        info = inspect_apic_fluid_readiness()
        info["presets"] = list(LIQUID_PRESET_NAMES)
        info["container_profiles"] = list(CONTAINER_PROFILE_NAMES)
        info["quality_tiers"] = {k: {"particle_count": v["particle_count"], "frames": v["frames"], "hint": v["hint"]} for k, v in QUALITY_TIERS.items()}
        info["read_only"] = True
        return info

    cols = [o for h in p.get("collider_objects", ()) if (o := _resolve_obj(context, context.scene, h)) is not None and o.type == "MESH"]
    if _should_use_apic_sparse(p):
        from .studios.apic_fluid.ops import run_apic_liquid_pipeline
        try:
            apic_res = run_apic_liquid_pipeline(context, operation, colliders=cols)
        except ApicFluidError as exc:
            code_map = {
                -3: "TILE_CAPACITY_EXCEEDED",
                -4: "DOMAIN_LIMIT_EXCEEDED",
                -5: "BACKEND_UNAVAILABLE",
            }
            raise RefusalError(str(exc), code=code_map.get(exc.code, "APIC_SIM_ERROR"))
        if apic_res is not None:
            _update_stage(context)
            receipt = {
                "solver_mode": "APIC_SPARSE",
                "preset": apic_res["preset"],
                "quality_tier": apic_res.get("quality_tier", "CUSTOM"),
                "liquid_name": apic_res["liquid_name"],
                "object_handle": apic_res.get("object_handle", apic_res["liquid_name"]),
                "container_object": apic_res.get("container_object"),
                "particle_count": apic_res["particle_count"],
                "active_tiles": apic_res["active_tiles"],
                "tiles_required": apic_res.get("tiles_required", apic_res["active_tiles"]),
                "grid_dims": apic_res["grid_dims"],
                "dx": apic_res["dx"],
                "surface_tension": apic_res["surface_tension"],
                "pressure_solver": apic_res.get("pressure_solver", "MGPCG"),
                "converged": bool(apic_res.get("converged", True)),
                "max_div": apic_res.get("max_div", 0.0),
                "max_speed_m_s": apic_res.get("max_speed_m_s", 0.0),
                "pool_level_z": apic_res["pool_level_z"],
                "pool_valid": bool(apic_res.get("pool_valid", False)),
                "surface_triangles": int(apic_res.get("surface_triangles", 0)),
                "frames": apic_res["frames"],
                "min_z": apic_res["min_z"],
                "max_z": apic_res["max_z"],
                "usdc": apic_res["usdc"],
                "collider_hits": apic_res["collider_hits"],
                "coupled_rigids": [],
                "coupled_cloths": [],
                "warnings": list(apic_res.get("warnings") or ()),
                "sim_ms": apic_res["sim_ms"],
                "backend": apic_res["backend"],
            }
            staged_entry = apic_res.get("_staged_build_entry")
            if isinstance(staged_entry, dict):
                staged_entry["op_result_ref"] = receipt
            return receipt
        if str(p.get("solver_mode") or "AUTO").upper() == "APIC_SPARSE":
            raise RefusalError("Sparse APIC native library unavailable; cannot execute solver_mode='APIC_SPARSE'.", code="BACKEND_UNAVAILABLE")

    rigid_pairs = [(h, o) for h in p.get("coupled_rigid_objects", ()) if (o := _resolve_obj(context, context.scene, h)) is not None and o.type == "MESH"]
    cloth_pairs = [(h, o) for h in p.get("coupled_cloth_objects", ()) if (o := _resolve_obj(context, context.scene, h)) is not None and o.type == "MESH"]
    rigids, r_handle_by_name, r_obj_by_name = [o for _, o in rigid_pairs], {o.name: h for h, o in rigid_pairs}, {o.name: o for _, o in rigid_pairs}
    cloths, c_handle_by_name, c_obj_by_name = [o for _, o in cloth_pairs], {o.name: h for h, o in cloth_pairs}, {o.name: o for _, o in cloth_pairs}
    fps = float(getattr(context.scene.render, "fps", 24))
    res = _run_pbf_liquid_solver(p, cols, fps=fps)
    r_upd, c_upd = [], []
    if rigids or cloths:
        from .fluid_vdb_coupling import apply_two_way_fluid_coupling
        pos_a, vel_a = np.array(res["pts"], dtype=np.float64), np.array(res["vel"], dtype=np.float64)
        sp = float(p["smoothing_radius"]) * 0.62
        rho0_use = float(p["rest_density"] if p.get("rest_density") is not None else 1000.0)
        r_upd, c_upd = apply_two_way_fluid_coupling(pos_a, vel_a, rho0_use * (sp ** 3), float(p["smoothing_radius"]), rigids, cloths, 1.0 / max(1.0, fps))
        res["pts"], res["vel"] = pos_a.tolist(), vel_a.tolist()
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_liquid_builds", []).append({"name": p["liquid_name"], "res": res, "surface_mesh": bool(p["surface_mesh"])})
        if r_upd or c_upd:
            context.extras.setdefault("v300_multiphysics_commits", []).append({
                "rigids": [(r_handle_by_name[u["object"]], u["new_location"], [], False) for u in r_upd if u["object"] in r_handle_by_name],
                "cloths": [(c_handle_by_name[u["object"]], u["new_coords"].ravel()) for u in c_upd if u["object"] in c_handle_by_name],
                "strands": [],
            })
    else:
        materialize_liquid_surface(context.scene, p["liquid_name"], res, bool(p["surface_mesh"]))
        for u in r_upd:
            ro = r_obj_by_name.get(u["object"])
            if ro is not None:
                ro.location = u["new_location"]
        for u in c_upd:
            co = c_obj_by_name.get(u["object"])
            if co is not None:
                mesh_buffers.write_positions(co.data, u["new_coords"].ravel())
                co.data.update()
    _update_stage(context)
    return {
        "liquid_name": p["liquid_name"], "particle_count": len(res["pts"]),
        "collider_hits": res["collider_hits"], "min_z": res["min_z"], "max_z": res["max_z"],
        "coupled_rigids": r_upd, "coupled_cloths": [{k: v for k, v in u.items() if k != "new_coords"} for u in c_upd],
        "sim_ms": res["sim_ms"], "backend": res.get("backend", "NUMPY"),
    }
