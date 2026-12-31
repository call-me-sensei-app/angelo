# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hydraulic + Thermal Terrain Erosion & Walkable NavMesh Pedestrian Crowd Simulation (v2.7.0)."""

import heapq
import math
import random

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from . import mesh_buffers
from .gpu_sim_ext_bridge import run_crowd_rvo_native
from .gpu_sim_native_bridge import run_erosion_native
from .pbr_bake_maps import save_image_data
from .refusal_codes import RefusalError
from .terrain_erosion_math import (  # noqa: F401
    _advect_2d,
    _bilinear_sample_grid,
    _fbm_heightfield,
    _sample_mesh_heightfield,
    run_erosion_numpy,
)
from .studios.snow_env.drifts import evaluate_aeolian_drifts  # noqa: F401


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def run_hydraulic_thermal_erosion(n, height_scale, h_steps, t_steps, rain_rate, evap, talus_deg, seed, cell_m, info_out=None, initial_heightfield=None):
    """Run non-periodic shallow-water flux hydraulic erosion (with sediment advection) + thermal scree erosion."""
    if initial_heightfield is not None:
        h_raw = np.asarray(initial_heightfield, dtype=np.float32).copy()
        n = int(h_raw.shape[0])
        z_offset = float(h_raw.min()) if h_raw.size else 0.0
        h = h_raw - np.float32(z_offset)
    else:
        z_offset = 0.0
        h = _fbm_heightfield(n, seed) * float(height_scale)
    native = run_erosion_native(h, cell_m, h_steps, t_steps, rain_rate, evap, talus_deg)
    if native is not None:
        h, flow_accum, cliff, dep_accum, backend = native
        h = h + np.float32(z_offset)
        if info_out is not None:
            info_out["backend"] = backend
        flow_m = np.clip(flow_accum / max(1e-5, float(np.percentile(flow_accum, 98))), 0.0, 1.0)
        sed_m = np.clip(dep_accum / max(1e-5, float(np.percentile(dep_accum, 98))), 0.0, 1.0)
        return h, flow_m, cliff, sed_m
    if info_out is not None:
        info_out["backend"] = "NUMPY"
    h, flow_m, cliff, sed_m = run_erosion_numpy(h, h_steps, t_steps, rain_rate, evap, talus_deg, cell_m)
    return h + np.float32(z_offset), flow_m, cliff, sed_m


def _validate_and_snapshot_mask_attrs(mesh, names, expected_len):
    """Validate existing terrain mask attributes (domain/type/length) and snapshot values before mutation."""
    attrs = getattr(mesh, "attributes", None)
    if attrs is None:
        return {nm: None for nm in names}
    prev = {}
    for aname in names:
        ex = attrs.get(aname)
        if ex is None:
            prev[aname] = None
            continue
        dom, dtype, adata = getattr(ex, "domain", "POINT"), getattr(ex, "data_type", "FLOAT"), getattr(ex, "data", None)
        alen = len(adata) if adata is not None else -1
        if dom != "POINT" or dtype != "FLOAT" or alen != expected_len:
            raise RefusalError(
                f"terrain_erosion_sim: invalid mask attribute {aname!r} (domain={dom!r}, type={dtype!r}, len={alen}, expected={expected_len})",
                code="VALIDATION",
            )
        old_v = np.empty(expected_len, dtype=np.float32)
        adata.foreach_get("value", old_v)
        prev[aname] = old_v
    return prev


def _snapshot_uv_layers(mesh):
    uv_layers, n_loops, uvs = getattr(mesh, "uv_layers", None), len(getattr(mesh, "loops", ())), {}
    if not uv_layers or not n_loops:
        return uvs
    for lay in uv_layers:
        data = getattr(lay, "data", None)
        if data is not None and len(data) == n_loops and hasattr(data, "foreach_get"):
            buf = np.empty(n_loops * 2, dtype=np.float32)
            data.foreach_get("uv", buf)
            uvs[lay.name] = buf
    return uvs


def _restore_uv_layers(mesh, saved_uvs):
    uv_layers, n_loops = getattr(mesh, "uv_layers", None), len(getattr(mesh, "loops", ()))
    if not saved_uvs or uv_layers is None or not n_loops:
        return
    for name, buf in saved_uvs.items():
        if len(buf) != n_loops * 2:
            continue
        lay = (uv_layers.get(name) if hasattr(uv_layers, "get") else None) or (uv_layers.new(name=name) if hasattr(uv_layers, "new") else None)
        if lay is not None and hasattr(getattr(lay, "data", None), "foreach_set"):
            lay.data.foreach_set("uv", buf)


def apply_terrain_erosion_sim(context, obj, operation, undo_journal=None):
    """Erode an existing terrain mesh in-place (preserving transform/materials/UVs) or synthesize a new eroded grid."""
    _mesh(context, obj)
    p = operation["parameters"]
    n = int(p["grid_size"])
    size_m = float(p["terrain_size_m"])
    has_explicit_create_new = ("create_new" in p and p["create_new"] is not None)
    create_new = bool(p.get("create_new", False))
    n_verts = len(obj.data.vertices)
    if has_explicit_create_new and (not create_new) and n_verts < 4:
        raise RefusalError(
            f"terrain_erosion_sim with create_new=False requires at least 4 vertices (got {n_verts})",
            code="VALIDATION",
        )
    erode_existing = (not create_new) and (n_verts >= 4)
    mask_names = ("angelo_flow_mask", "angelo_cliff_mask", "angelo_sediment_mask")
    ero_info = {}

    if erode_existing:
        # Validate existing mask attributes and snapshot original state BEFORE mutating vertex coordinates!
        prev_attrs = _validate_and_snapshot_mask_attrs(obj.data, mask_names, n_verts)
        prev_uvs = _snapshot_uv_layers(obj.data)
        orig_co = np.empty(n_verts * 3, dtype=np.float32)
        mesh_buffers.read_positions(obj.data, orig_co)
        co = orig_co.reshape((n_verts, 3)).copy()
        h_init, xmin, xmax, ymin, ymax, u_coords, v_coords = _sample_mesh_heightfield(co, n)
        span_xy = max(xmax - xmin, ymax - ymin)
        cell_m = max(1e-3, (span_xy if span_xy > 1e-4 else size_m) / float(max(1, n - 1)))
        h, flow_m, cliff_m, sed_m = run_hydraulic_thermal_erosion(
            n, p["height_scale"], p["hydraulic_steps"], p["thermal_steps"],
            p["rain_rate"], p["evaporation"], p["talus_angle_deg"], p["seed"], cell_m,
            info_out=ero_info, initial_heightfield=h_init,
        )
        delta_h = (h - h_init).astype(np.float32)
        delta_v = _bilinear_sample_grid(delta_h, u_coords, v_coords)
        co[:, 2] += delta_v

        vert_masks = (
            ("angelo_flow_mask", _bilinear_sample_grid(flow_m, u_coords, v_coords)),
            ("angelo_cliff_mask", _bilinear_sample_grid(cliff_m, u_coords, v_coords)),
            ("angelo_sediment_mask", _bilinear_sample_grid(sed_m, u_coords, v_coords)),
        )
        if undo_journal is not None:
            oname = obj.name
            saved_co = orig_co.copy()
            def _rb_erode(nm=oname, oco=saved_co, pa=prev_attrs, puv=prev_uvs):
                o = bpy.data.objects.get(nm)
                if o is None or o.data is None:
                    return
                if len(o.data.vertices) * 3 == len(oco):
                    mesh_buffers.write_positions(o.data, oco)
                    o.data.update()
                _restore_uv_layers(o.data, puv)
                for an, old_vals in pa.items():
                    att = o.data.attributes.get(an)
                    if old_vals is None:
                        if att is not None and hasattr(o.data.attributes, "remove"):
                            o.data.attributes.remove(att)
                    elif att is not None and len(old_vals) == len(o.data.vertices):
                        att.data.foreach_set("value", old_vals)
            undo_journal.append(_rb_erode)

        mesh_buffers.write_positions(obj.data, co.astype(np.float32).ravel())
        obj.data.update()
        for aname, arr in vert_masks:
            attr = obj.data.attributes.get(aname) or obj.data.attributes.new(name=aname, type="FLOAT", domain="POINT")
            attr.data.foreach_set("value", arr.astype(np.float32).ravel())
        min_z, max_z = float(co[:, 2].min()), float(co[:, 2].max())
    else:
        prev_verts = prev_polys = prev_uvs = prev_attrs = None
        if undo_journal is not None:
            prev_verts = [tuple(v.co) for v in obj.data.vertices]
            prev_polys = [tuple(poly.vertices) for poly in obj.data.polygons]
            prev_uvs = _snapshot_uv_layers(obj.data)
            prev_attrs = {}
            for an in mask_names:
                att = obj.data.attributes.get(an) if getattr(obj.data, "attributes", None) is not None else None
                if att is not None and getattr(att, "domain", "POINT") == "POINT" and getattr(att, "data_type", "FLOAT") == "FLOAT" and len(att.data) == n_verts:
                    buf = np.empty(n_verts, dtype=np.float32)
                    att.data.foreach_get("value", buf)
                    prev_attrs[an] = buf
                else:
                    prev_attrs[an] = None
        cell_m = size_m / float(max(1, n - 1))
        h, flow_m, cliff_m, sed_m = run_hydraulic_thermal_erosion(
            n, p["height_scale"], p["hydraulic_steps"], p["thermal_steps"],
            p["rain_rate"], p["evaporation"], p["talus_angle_deg"], p["seed"], cell_m, info_out=ero_info,
        )

        bm = bmesh.new()
        uv_lay = bm.loops.layers.uv.verify()
        grid_v = []
        half = 0.5 * size_m
        for iy in range(n):
            row = []
            for ix in range(n):
                x = -half + ix * cell_m
                y = -half + iy * cell_m
                row.append(bm.verts.new((x, y, float(h[iy, ix]))))
            grid_v.append(row)
        for iy in range(n - 1):
            for ix in range(n - 1):
                f = bm.faces.new((grid_v[iy][ix], grid_v[iy][ix + 1], grid_v[iy + 1][ix + 1], grid_v[iy + 1][ix]))
                f.smooth = True
                u0, u1 = ix / float(n - 1), (ix + 1) / float(n - 1)
                v0, v1 = iy / float(n - 1), (iy + 1) / float(n - 1)
                uvs = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
                for lp, uv in zip(f.loops, uvs):
                    lp[uv_lay].uv = uv
        if undo_journal is not None and prev_verts is not None:
            oname = obj.name
            def _rb_new(nm=oname, pv=prev_verts, pp=prev_polys, puv=prev_uvs, pa=prev_attrs):
                o = bpy.data.objects.get(nm)
                if o is None or o.data is None:
                    return
                o.data.clear_geometry()
                o.data.from_pydata(pv, [], pp)
                _restore_uv_layers(o.data, puv)
                for an, old_vals in (pa or {}).items():
                    att = o.data.attributes.get(an)
                    if old_vals is None:
                        if att is not None and hasattr(o.data.attributes, "remove"):
                            o.data.attributes.remove(att)
                    elif len(old_vals) == len(o.data.vertices):
                        att = att or o.data.attributes.new(name=an, type="FLOAT", domain="POINT")
                        att.data.foreach_set("value", old_vals)
                o.data.update()
            undo_journal.append(_rb_new)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()

        # Store scatter-ready vertex attributes
        for aname, arr in (("angelo_flow_mask", flow_m), ("angelo_cliff_mask", cliff_m), ("angelo_sediment_mask", sed_m)):
            attr = obj.data.attributes.get(aname) or obj.data.attributes.new(name=aname, type="FLOAT", domain="POINT")
            attr.data.foreach_set("value", arr.astype(np.float32).ravel())
        min_z, max_z = float(h.min()), float(h.max())

    mask_imgs = {}
    if p.get("bake_masks"):
        def _gray(m):
            rgba = np.ones((n, n, 4), dtype=np.float32)
            rgba[..., 0] = m
            rgba[..., 1] = m
            rgba[..., 2] = m
            return rgba
        base = obj.name[:20]
        mask_imgs = {
            "FLOW": save_image_data(f"{base}_TerrainFlow", _gray(flow_m), non_color=True, context=context).name,
            "CLIFF": save_image_data(f"{base}_TerrainCliff", _gray(cliff_m), non_color=True, context=context).name,
            "SEDIMENT": save_image_data(f"{base}_TerrainSediment", _gray(sed_m), non_color=True, context=context).name,
        }
    biome_info = None
    if p.get("biome_scatter"):
        if hasattr(context, "track_id") and hasattr(context, "extras"):
            context.extras.setdefault("v300_geonodes_ops", []).append({
                "kind": "BIOME_SCATTER", "target": operation["target"],
                "params": {"density": float(p.get("biome_density", 0.2)), "seed": int(p["seed"])},
            })
            biome_info = {"planned": True, "modifier": "Angelo_Biome_Scatter"}
        else:
            from .terrain_biome_scatter import attach_biome_scatter_geonodes
            biome_info = attach_biome_scatter_geonodes(
                obj, context.scene, density=float(p.get("biome_density", 0.2)), seed=int(p["seed"]), context=context,
            )
    _update_stage(context)
    return _readback(obj, operation, terrain_erosion={
        "grid_size": n, "min_z": round(min_z, 3), "max_z": round(max_z, 3),
        "flow_mean": round(float(flow_m.mean()), 4), "cliff_mean": round(float(cliff_m.mean()), 4),
        "sediment_mean": round(float(sed_m.mean()), 4), "masks": mask_imgs,
        "biome_scatter": biome_info, "backend": ero_info.get("backend", "NUMPY"),
        "eroded_existing": erode_existing,
    })


def _build_navmesh_and_sim(terrain_obj, p):
    bm = bmesh.new()
    bm.from_mesh(terrain_obj.data)
    bmesh.ops.transform(bm, matrix=terrain_obj.matrix_world, verts=bm.verts)
    if terrain_obj.matrix_world.determinant() < 0.0:
        bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm)
    zs = [v.co.z for v in bm.verts]
    ray_z_top = (max(zs) if zs else 0.0) + 10.0
    ray_z_len = max(50.0, (ray_z_top - (min(zs) if zs else 0.0)) + 20.0)

    max_cos = math.cos(math.radians(float(p["max_slope_deg"])))
    walk_faces = [f for f in bm.faces if f.normal.z >= max_cos]
    if len(walk_faces) < 2:
        walk_faces = list(bm.faces)
    f_to_idx = {f: i for i, f in enumerate(walk_faces)}
    centers = [f.calc_center_median() for f in walk_faces]
    adj = [[] for _ in range(len(walk_faces))]
    for i, f in enumerate(walk_faces):
        for e in f.edges:
            for nf in e.link_faces:
                j = f_to_idx.get(nf)
                if j is not None and j != i:
                    adj[i].append((j, (centers[i] - centers[j]).length))
    bm.free()

    # Identify connected walkable NavMesh islands so agents never cut straight across unwalkable cliffs
    comp_id = [-1] * len(walk_faces)
    comp_nodes = {}
    cid = 0
    for start in range(len(walk_faces)):
        if comp_id[start] != -1:
            continue
        q = [start]
        comp_id[start] = cid
        members = [start]
        while q:
            u = q.pop()
            for v, _c in adj[u]:
                if comp_id[v] == -1:
                    comp_id[v] = cid
                    q.append(v)
                    members.append(v)
        comp_nodes[cid] = members
        cid += 1

    def _astar(src, dst):
        pq = [(0.0, src)]
        g_score = {src: 0.0}
        came = {}
        while pq:
            _f, u = heapq.heappop(pq)
            if u == dst:
                path = [centers[u]]
                while u in came:
                    u = came[u]
                    path.append(centers[u])
                path.reverse()
                return path
            for v, cost in adj[u]:
                ng = g_score[u] + cost
                if ng < g_score.get(v, 1e12):
                    g_score[v] = ng
                    came[v] = u
                    heapq.heappush(pq, (ng + (centers[v] - centers[dst]).length, v))
        return [centers[src]]

    rng = random.Random(int(p["seed"]))
    n_agents = int(p["agent_count"])
    n_frames = int(p["frames"])
    speed = float(p["agent_speed_mps"])
    rad = float(p["agent_radius_m"])
    dt = 1.0 / 24.0

    largest_comp = max(comp_nodes.values(), key=len) if comp_nodes else list(range(len(walk_faces)))
    agents = []
    for ai in range(n_agents):
        s_idx = rng.choice(largest_comp)
        g_idx = rng.choice(largest_comp)
        if g_idx == s_idx and len(largest_comp) > 1:
            g_idx = largest_comp[(largest_comp.index(s_idx) + len(largest_comp) // 2) % len(largest_comp)]
        wps = _astar(s_idx, g_idx)
        pos = centers[s_idx].copy() + Vector((rng.uniform(-rad, rad), rng.uniform(-rad, rad), 0.0))
        agents.append({"pos": pos, "vel": Vector((0, 0, 0)), "wps": wps, "wp_i": 1, "traj": []})

    min_sep = 1e9
    rvo_backend = "PYTHON"
    pos_xy = np.array([[ag["pos"].x, ag["pos"].y] for ag in agents], dtype=np.float32)
    vel_xy = np.zeros((n_agents, 2), dtype=np.float32)
    goals_xy = np.zeros((n_agents, 2), dtype=np.float32)
    for _f in range(n_frames):
        for i, ag in enumerate(agents):
            goal = ag["wps"][min(ag["wp_i"], len(ag["wps"]) - 1)]
            to_g = goal - ag["pos"]
            to_g.z = 0.0
            if to_g.length < rad * 1.2 and ag["wp_i"] < len(ag["wps"]) - 1:
                ag["wp_i"] += 1
                goal = ag["wps"][ag["wp_i"]]
            goals_xy[i, 0], goals_xy[i, 1] = float(goal.x), float(goal.y)
            pos_xy[i, 0], pos_xy[i, 1] = float(ag["pos"].x), float(ag["pos"].y)
            vel_xy[i, 0], vel_xy[i, 1] = float(ag["vel"].x), float(ag["vel"].y)

        rvo_res = run_crowd_rvo_native(
            pos_xy, vel_xy, goals_xy, frames=1, dt=dt, radius=rad,
            max_speed=speed * 1.25, neighbor_dist=max(2.0, rad * 6.0),
            time_horizon=2.0, record_traj=False,
        )
        if rvo_res is not None:
            pos_xy, vel_xy, _tr, _viol, rvo_backend = rvo_res
            for i, ag in enumerate(agents):
                ag["pos"].x, ag["pos"].y = float(pos_xy[i, 0]), float(pos_xy[i, 1])
                ag["vel"].x, ag["vel"].y = float(vel_xy[i, 0]), float(vel_xy[i, 1])
        else:
            snap_pos = [ag["pos"].copy() for ag in agents]
            for i, ag in enumerate(agents):
                to_g = Vector((float(goals_xy[i, 0]), float(goals_xy[i, 1]), 0.0)) - Vector((snap_pos[i].x, snap_pos[i].y, 0.0))
                pref_v = to_g.normalized() * speed if to_g.length > 1e-4 else Vector((0, 0, 0))
                rep = Vector((0, 0, 0))
                for j in range(n_agents):
                    if i == j:
                        continue
                    d_vec = snap_pos[i] - snap_pos[j]
                    d_vec.z = 0.0
                    d = d_vec.length
                    min_d = 2.0 * rad
                    if d < min_d * 2.2:
                        push_dir = d_vec.normalized() if d > 1e-5 else Vector((math.cos(i), math.sin(i), 0.0))
                        rep += push_dir * (max(0.0, min_d * 2.2 - d) * 3.5)
                ag["vel"] = pref_v + rep
                if ag["vel"].length > speed * 1.4:
                    ag["vel"] = ag["vel"].normalized() * (speed * 1.4)
                ag["pos"] += ag["vel"] * dt

        # 3-pass hard separation projection + exact terrain-AABB BVH Z snapping
        for _pass in range(3):
            for i in range(n_agents):
                for j in range(i + 1, n_agents):
                    dv = agents[i]["pos"] - agents[j]["pos"]
                    dv.z = 0.0
                    d = dv.length
                    if d < 2.0 * rad:
                        nrm = dv.normalized() if d > 1e-6 else Vector((math.cos(i + j), math.sin(i + j), 0.0))
                        corr = nrm * (0.5 * (2.0 * rad - d) + 1e-3)
                        agents[i]["pos"] += corr
                        agents[j]["pos"] -= corr
        for i, ag in enumerate(agents):
            loc, _hn, _hi, _d = bvh.ray_cast(Vector((ag["pos"].x, ag["pos"].y, ray_z_top)), Vector((0, 0, -1)), ray_z_len)
            if loc is not None:
                ag["pos"].z = loc.z
            ag["traj"].append((float(ag["pos"].x), float(ag["pos"].y), float(ag["pos"].z)))
        for i in range(n_agents):
            for j in range(i + 1, n_agents):
                d = (agents[i]["pos"] - agents[j]["pos"]).xy.length
                min_sep = min(min_sep, d)

    return len(walk_faces), [ag["traj"] for ag in agents], round(float(min_sep if min_sep < 1e8 else 0.0), 4), rvo_backend


def materialize_crowd_agents(scene, prefix, trajs, radius):
    created = []
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=8, radius1=radius * 0.75, radius2=radius * 0.45, depth=1.65)
    for v in bm.verts:
        v.co.z += 0.825
    shared_mesh = bpy.data.meshes.new(f"{prefix}_Mesh")
    bm.to_mesh(shared_mesh)
    bm.free()
    for idx, tr in enumerate(trajs):
        o = bpy.data.objects.new(f"{prefix}_{idx:03d}", shared_mesh)
        scene.collection.objects.link(o)
        for fi, co in enumerate(tr, start=1):
            o.location = co
            o.keyframe_insert("location", frame=fi)
        created.append(o)
    return created


def apply_crowd_navmesh_sim(context, operation):
    """Build NavMesh from ``terrain_object`` and simulate collision-free pedestrian crowd paths."""
    p = operation["parameters"]
    terrain = _resolve_obj(context, context.scene, p["terrain_object"])
    if terrain is None or terrain.type != "MESH":
        raise RefusalError("crowd_navmesh_sim: terrain_object mesh not found", code="VALIDATION")
    walk_cnt, trajs, min_sep, rvo_backend = _build_navmesh_and_sim(terrain, p)
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_crowd_builds", []).append({
            "prefix": p["crowd_prefix"], "trajs": trajs, "radius": float(p["agent_radius_m"]),
        })
    else:
        materialize_crowd_agents(context.scene, p["crowd_prefix"], trajs, float(p["agent_radius_m"]))
    _update_stage(context)
    return {
        "walkable_faces": walk_cnt, "agent_count": len(trajs),
        "frames": int(p["frames"]), "min_agent_separation_m": min_sep, "backend": rvo_backend,
    }
