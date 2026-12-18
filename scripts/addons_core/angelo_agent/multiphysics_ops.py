# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified GPU/CPU Multi-Physics solver coupling cloth (with tearing), XPBD strands/ropes, soft bodies & rigid bodies."""

import math
import time

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .action_budget import _update_stage
from .gpu_sim_ext_bridge import run_xpbd_strands_native
from .multiphysics_strands import (  # noqa: F401
    _init_rigid_state,
    _init_strand_state,
    _step_strand_xpbd,
    _step_strands_native_or_py as _step_strands_native_or_py_impl,
    _write_strand_state,
)
from .refusal_codes import RefusalError
from .v27_physics_spec import MULTIPHYSICS_MATERIALS
from . import mesh_buffers


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    return objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)


def _mesh_world_verts_and_edges(obj):
    n = len(obj.data.vertices)
    local = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(obj.data, local)
    local = local.reshape((n, 3))
    mw = np.array(obj.matrix_world, dtype=np.float32)
    world = local @ mw[:3, :3].T + mw[:3, 3]
    edges = np.array([(e.vertices[0], e.vertices[1]) for e in obj.data.edges], dtype=np.int32)
    if edges.size == 0:
        edges = np.zeros((0, 2), dtype=np.int32)
    rest_len = np.linalg.norm(world[edges[:, 1]] - world[edges[:, 0]], axis=1) if len(edges) else np.zeros(0, dtype=np.float32)
    return world, edges, rest_len


def _write_world_verts_to_mesh(obj, world_xyz):
    if abs(obj.matrix_world.determinant()) < 1e-12:
        raise RefusalError(f"multiphysics_coupled_sim: singular transform on {obj.name}", code="VALIDATION")
    inv = np.array(obj.matrix_world.inverted(), dtype=np.float32)
    local = world_xyz @ inv[:3, :3].T + inv[:3, 3]
    mesh_buffers.write_positions(obj.data, local.astype(np.float32).ravel())
    obj.data.update()


def apply_torn_edges_to_mesh(obj, torn_edge_indices):
    """Split overstrained interior edges cleanly in mesh topology (safe for both stage & live commit)."""
    if not torn_edge_indices:
        return 0
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.edges.ensure_lookup_table()
    to_split = [bm.edges[int(ei)] for ei in torn_edge_indices if 0 <= int(ei) < len(bm.edges) and not bm.edges[int(ei)].is_boundary]
    if not to_split:
        bm.free()
        return 0
    bmesh.ops.split_edges(bm, edges=to_split)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return len(to_split)


def _build_native_cloth_session(cs, dnb):
    """Build and cache a ``NativeDeformableSession`` for cloth state ``cs`` if usable, else return None."""
    if cs.get("_native_disabled"):
        return None
    sess = cs.get("_native_session")
    if sess is not None:
        return sess
    obj = cs.get("obj")
    pos = cs["pos"]
    n_v = len(pos)
    if obj is None or getattr(obj, "data", None) is None or n_v < 3:
        cs["_native_disabled"] = True
        return None
    polys = getattr(obj.data, "polygons", None)
    if not polys:
        cs["_native_disabled"] = True
        return None
    tris_list = []
    for poly in polys:
        vs = tuple(int(v) for v in poly.vertices)
        if len(vs) < 3:
            continue
        for k in range(1, len(vs) - 1):
            tris_list.append((vs[0], vs[k], vs[k + 1]))
    if not tris_list:
        cs["_native_disabled"] = True
        return None

    tris = np.asarray(tris_list, dtype=np.int32)
    n_t = len(tris)
    tri_dm_inv = np.zeros((n_t, 4), dtype=np.float32)
    tri_area = np.zeros(n_t, dtype=np.float32)
    valid_tris = 0
    for ti, (i0, i1, i2) in enumerate(tris):
        e1 = pos[i1] - pos[i0]
        e2 = pos[i2] - pos[i0]
        l1 = float(np.linalg.norm(e1))
        if l1 <= 1e-7:
            continue
        u_hat = e1 / l1
        x2 = float(np.dot(e2, u_hat))
        perp = e2 - x2 * u_hat
        y2 = float(np.linalg.norm(perp))
        area = 0.5 * l1 * y2
        if y2 <= 1e-7 or area <= 1e-10:
            continue
        tri_area[ti] = area
        inv_det = 1.0 / (l1 * y2)
        tri_dm_inv[ti] = (y2 * inv_det, -x2 * inv_det, 0.0, l1 * inv_det)
        valid_tris += 1
    if valid_tris == 0:
        cs["_native_disabled"] = True
        return None

    edges = cs["edges"]
    rest = cs["rest"]
    adj = [set() for _ in range(n_v)]
    for a, b in edges:
        ia, ib = int(a), int(b)
        if 0 <= ia < n_v and 0 <= ib < n_v and ia != ib:
            adj[ia].add(ib)
            adj[ib].add(ia)
    row_ptr = [0]
    nbrs = []
    for vi in range(n_v):
        nb = sorted(adj[vi]) if adj[vi] else [vi]
        nbrs.extend(nb)
        row_ptr.append(len(nbrs))

    mass = np.full(n_v, max(1e-3, float(tri_area.sum()) / max(1, n_v)), dtype=np.float32)
    pinned = cs["pinned"].astype(np.uint8)
    pin_targets = pos.astype(np.float32)
    ones_v = np.ones(n_v, dtype=np.float32)
    try:
        sess = dnb.NativeDeformableSession(
            pos.astype(np.float32), mass, pinned, pin_targets, ones_v, ones_v,
            tris, tri_dm_inv, tri_area,
            np.zeros((0, 4), dtype=np.int32), np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32),
            edges.astype(np.int32), rest.astype(np.float32),
            np.zeros((0, 2), dtype=np.int32),
            np.zeros((0, 4), dtype=np.int32), np.zeros((0, 9), dtype=np.float32), np.zeros(0, dtype=np.float32),
            np.asarray(row_ptr, dtype=np.int32), np.asarray(nbrs, dtype=np.int32),
            weights=None, backend="AUTO",
        )
    except Exception:
        cs["_native_disabled"] = True
        return None

    cs["_native_session"] = sess
    cs["_native_tris"] = tris
    cs["_native_torn_faces"] = np.zeros(n_t, dtype=np.uint8)
    return sess


def _try_native_step_cloth(cloth_states, dt, grav, wind, rigids, ground_z, mat_props, enable_tearing=False, tear_strain=0.35):
    if not cloth_states:
        return "VECTORIZED_XPBD"
    dnb = None
    native_ok = False
    try:
        from . import deformable_native_bridge as _dnb
        info = _dnb.native_backend_info()
        if info.get("available"):
            dnb = _dnb
            native_ok = True
    except Exception:
        native_ok = False

    stiff = float(mat_props["stiffness"])
    fric = float(mat_props["friction"])
    damp = math.exp(-0.6 * dt)
    backends_used = set()

    for cs in cloth_states:
        pos, vel, edges, rest, pin = cs["pos"], cs["vel"], cs["edges"], cs["rest"], cs["pinned"]
        active_mask = cs["active_edges"]
        free = ~pin

        # Dispatch directly to native Metal/CUDA/CPU deformable solver when available and usable
        if native_ok and dnb is not None and not enable_tearing:
            sess = _build_native_cloth_session(cs, dnb)
            if sess is not None:
                try:
                    new_pos, step_info = sess.step_frame(
                        dt=float(dt), substeps=1, iterations=3, init_mode="GRAVITY",
                        use_neural=False, soft_attach=False, self_collision=False,
                        enable_dat=False, has_floor=True, joint_body_dat=False,
                        tri_ke=max(20.0, 200.0 * stiff), tri_ka=max(20.0, 200.0 * stiff),
                        gravity=(float(grav[0]), float(grav[1]), float(grav[2])),
                        wind=(float(wind[0]) * 0.25, float(wind[1]) * 0.25, float(wind[2]) * 0.25),
                        air_damping=0.12, floor_z=float(ground_z),
                    )
                    pos[:] = new_pos
                    vel[:] = sess.get_velocities()
                    touched_rigid = False
                    for rg in rigids:
                        rel = pos - rg["pos"][None, :]
                        dist = np.linalg.norm(rel, axis=1)
                        hit = free & (dist > 1e-6) & (dist < rg["radius"])
                        if np.any(hit):
                            nrm = rel[hit] / dist[hit, None]
                            pen = (rg["radius"] - dist[hit])[:, None]
                            pos[hit] += nrm * pen
                            total_imp = -np.sum(nrm * pen, axis=0) * (0.04 / max(1e-4, dt))
                            rg["vel"] += total_imp * rg["inv_mass"]
                            rg["impacts"] += int(np.sum(hit))
                            touched_rigid = True
                    if touched_rigid:
                        sess.set_positions(pos.astype(np.float32), vel.astype(np.float32))
                    backends_used.add(str(step_info.get("backend") or "CPU"))
                    continue
                except Exception:
                    try:
                        sess.close()
                    except Exception:
                        pass
                    cs["_native_session"] = None
                    cs["_native_disabled"] = True

        # Vectorized NumPy XPBD fallback — ALWAYS reported truthfully as VECTORIZED_XPBD!
        backends_used.add("VECTORIZED_XPBD")
        old = pos.copy()
        vel[free] = vel[free] * damp + (grav + wind * 0.25) * dt
        pos[free] += vel[free] * dt
        act_edges = edges[active_mask] if len(edges) else edges
        act_rest = rest[active_mask] if len(edges) else rest
        if len(act_edges):
            val_deg = np.maximum(1.0, np.bincount(act_edges.ravel(), minlength=len(pos)).astype(np.float64))[:, None]
            for _ in range(3):
                p0, p1 = pos[act_edges[:, 0]], pos[act_edges[:, 1]]
                d = p1 - p0
                ln = np.linalg.norm(d, axis=1, keepdims=True)
                valid = ln[:, 0] > 1e-7
                corr = np.zeros_like(d)
                corr[valid] = ((ln[valid] - act_rest[valid, None]) / ln[valid]) * d[valid] * (0.5 * stiff)
                dp = np.zeros_like(pos)
                np.add.at(dp, act_edges[:, 0], np.where(pin[act_edges[:, 0], None], 0.0, corr))
                np.add.at(dp, act_edges[:, 1], np.where(pin[act_edges[:, 1], None], 0.0, -corr))
                pos += dp / val_deg
            # In-loop strain tearing: overstrained edges snap immediately so cloth separates mid-sim!
            if enable_tearing:
                curr_l = np.linalg.norm(pos[edges[:, 1]] - pos[edges[:, 0]], axis=1)
                strains = (curr_l - rest) / np.maximum(1e-6, rest)
                newly_torn = active_mask & (strains > tear_strain)
                if np.any(newly_torn):
                    active_mask[newly_torn] = False
                    cs["torn_indices"].update(int(i) for i in np.nonzero(newly_torn)[0])
        below = free & (pos[:, 2] < ground_z)
        if np.any(below):
            pos[below, 2] = ground_z
        for rg in rigids:
            rel = pos - rg["pos"][None, :]
            dist = np.linalg.norm(rel, axis=1)
            hit = free & (dist > 1e-6) & (dist < rg["radius"])
            if np.any(hit):
                nrm = rel[hit] / dist[hit, None]
                pen = (rg["radius"] - dist[hit])[:, None]
                pos[hit] += nrm * pen
                total_imp = -np.sum(nrm * pen, axis=0) * (0.04 / max(1e-4, dt))
                rg["vel"] += total_imp * rg["inv_mass"]
                rg["impacts"] += int(np.sum(hit))
        vel[:] = (pos - old) / max(1e-6, dt)
        # Apply tangential ground friction AFTER velocity recomputation so it is not overwritten!
        if np.any(below):
            vel[below, :2] *= max(0.0, 1.0 - fric)

    if "VECTORIZED_XPBD" in backends_used or not backends_used:
        return "VECTORIZED_XPBD"
    return next(iter(backends_used))


def _step_strands_native_or_py(strand_groups, dt, grav, wind, stiff, bend, ground_z, rigids):
    """Dispatch uniform-length strand batches onto Metal/CUDA/C++17 XPBD solver with two-way rigid coupling."""
    return _step_strands_native_or_py_impl(
        strand_groups, dt, grav, wind, stiff, bend, ground_z, rigids,
        run_strands_fn=run_xpbd_strands_native,
    )


def _run_coupled_sim_live(scene, cloths, strands_objs, rigids_objs, softs, p, allow_keyframes=True):
    t0 = time.perf_counter()
    mat_props = MULTIPHYSICS_MATERIALS[p["material_preset"]]
    frames = int(p["frames"])
    substeps = int(p["substeps"])
    dt = (1.0 / max(1.0, float(scene.render.fps))) / max(1, substeps)
    grav = np.array([0.0, 0.0, float(p["gravity_z"])], dtype=np.float64)
    wind = np.array([float(v) for v in p["wind_vec"]], dtype=np.float64)
    ground_z = float(p["ground_z"])
    tear_strain = float(p["tear_strain_override"] if p.get("tear_strain_override") is not None else mat_props["tear_strain"])

    rigids = [_init_rigid_state(o, mat_props) for o in rigids_objs]
    cloth_states = []
    for co in list(cloths) + list(softs):
        w, edges, rest = _mesh_world_verts_and_edges(co)
        z_max = float(w[:, 2].max()) if len(w) else 0.0
        pin_vg = co.vertex_groups.get("Pin") or co.vertex_groups.get("pin")
        if pin_vg is not None:
            pinned = np.array([any(g.group == pin_vg.index and g.weight > 0.5 for g in v.groups) for v in co.data.vertices], dtype=bool)
        else:
            pinned = (w[:, 2] >= z_max - 0.03) if len(w) else np.zeros(0, dtype=bool)
        cloth_states.append({
            "obj": co, "pos": w.astype(np.float64), "vel": np.zeros_like(w, dtype=np.float64),
            "edges": edges, "rest": rest.astype(np.float64), "pinned": pinned,
            "active_edges": np.ones(len(edges), dtype=bool), "torn_indices": set(),
        })

    strand_groups = [(so, _init_strand_state(so)) for so in strands_objs]
    torn_total = 0
    backend = "VECTORIZED_XPBD"

    try:
        for f_idx in range(frames):
            for _ in range(substeps):
                for rg in rigids:
                    rg["vel"] += grav * dt
                    rg["pos"] += rg["vel"] * dt
                    if rg["pos"][2] - rg["half_z"] < ground_z:
                        rg["pos"][2] = ground_z + rg["half_z"]
                        if rg["vel"][2] < 0.0:
                            rg["vel"][2] = -rg["vel"][2] * rg["restitution"]
                            rg["vel"][:2] *= max(0.0, 1.0 - rg["friction"] * 0.25)
                            rg["impacts"] += 1
                backend = _try_native_step_cloth(
                    cloth_states, dt, grav, wind, rigids, ground_z, mat_props,
                    enable_tearing=bool(p.get("enable_tearing")), tear_strain=tear_strain,
                )
                if strand_groups:
                    _step_strands_native_or_py(strand_groups, dt, grav, wind, mat_props["stiffness"], mat_props["bend"], ground_z, rigids)
            for rg in rigids:
                o = rg["obj"]
                w_delta = Vector(rg["pos"] - rg["orig_pos"])
                if o.parent is not None and abs(o.parent.matrix_world.determinant()) > 1e-12:
                    l_delta = o.parent.matrix_world.inverted().to_3x3() @ w_delta
                else:
                    l_delta = w_delta
                rg["traj"].append((float(l_delta.x), float(l_delta.y), float(l_delta.z)))
    finally:
        for cs in cloth_states:
            sess = cs.pop("_native_session", None)
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass

    torn_map = {}
    pre_tear_arrs = {}
    for cs in cloth_states:
        _write_world_verts_to_mesh(cs["obj"], cs["pos"])
        arr = np.empty(len(cs["obj"].data.vertices) * 3, dtype=np.float32)
        mesh_buffers.read_positions(cs["obj"].data, arr)
        pre_tear_arrs[cs["obj"].name] = arr
        if p.get("enable_tearing") and cs["torn_indices"]:
            t_sorted = sorted(cs["torn_indices"])
            torn_total += apply_torn_edges_to_mesh(cs["obj"], t_sorted)
            torn_map[cs["obj"].name] = t_sorted
    for so, st_list in strand_groups:
        _write_strand_state(so, st_list)
    orig_locs = {}
    for rg in rigids:
        o = rg["obj"]
        orig_loc = o.location.copy()
        orig_locs[o.name] = tuple(orig_loc)
        if allow_keyframes and p.get("bake_keyframes") and rg["traj"]:
            for k, delta in enumerate(rg["traj"], start=1):
                o.location = (orig_loc.x + delta[0], orig_loc.y + delta[1], orig_loc.z + delta[2])
                o.keyframe_insert("location", frame=k)
        elif rg["traj"]:
            d = rg["traj"][-1]
            o.location = (orig_loc.x + d[0], orig_loc.y + d[1], orig_loc.z + d[2])

    return {
        "backend": backend,
        "frames_simulated": frames,
        "cloth_count": len(cloths),
        "strand_count": sum(len(s) for _, s in strand_groups),
        "rigid_count": len(rigids),
        "rigid_impacts": sum(rg["impacts"] for rg in rigids),
        "torn_edges": torn_total,
        "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "_rigid_trajs": [(rg["obj"].name, orig_locs[rg["obj"].name], list(rg["traj"])) for rg in rigids],
        "_torn_map": torn_map,
        "_pre_tear_arrs": pre_tear_arrs,
    }


def apply_multiphysics_coupled_sim(context, operation):
    """Run unified multi-physics simulation (staged PREVIEW runs isolated on copies; APPLY updates live objects)."""
    p = operation["parameters"]
    scene = context.scene
    cloths = [o for h in p.get("cloth_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None and o.type == "MESH"]
    strands = [o for h in p.get("strand_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None]
    rigids = [o for h in p.get("rigid_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None]
    softs = [o for h in p.get("soft_body_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None and o.type == "MESH"]
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    res = _run_coupled_sim_live(scene, cloths, strands, rigids, softs, p, allow_keyframes=not is_staged)
    rigid_trajs = res.pop("_rigid_trajs", [])
    torn_map = res.pop("_torn_map", {})
    pre_tear_arrs = res.pop("_pre_tear_arrs", {})
    if is_staged:
        traj_by_name = {nm: (orig_p, tr) for nm, orig_p, tr in rigid_trajs}
        rig_commits = []
        for h in p.get("rigid_objects", ()):
            ro = _resolve_obj(context, scene, h)
            if ro is not None:
                orig_loc, tr = traj_by_name.get(ro.name, (tuple(ro.location), []))
                rig_commits.append((h, tuple(ro.location), tr, bool(p.get("bake_keyframes")), orig_loc))
        cloth_commits = []
        for h in list(p.get("cloth_objects", ())) + list(p.get("soft_body_objects", ())):
            co = _resolve_obj(context, scene, h)
            if co is not None and co.type == "MESH":
                arr = pre_tear_arrs.get(co.name)
                if arr is None:
                    arr = np.empty(len(co.data.vertices) * 3, dtype=np.float32)
                    mesh_buffers.read_positions(co.data, arr)
                cloth_commits.append((h, arr, torn_map.get(co.name, ())))
        strand_commits = []
        for h in p.get("strand_objects", ()):
            so = _resolve_obj(context, scene, h)
            if so is not None and so.type == "CURVE":
                pts = [(idx_s, [tuple(pt.co) for pt in sp.points])
                       for idx_s, sp in enumerate(so.data.splines) if sp.type == "POLY"]
                strand_commits.append((h, pts))
        context.extras.setdefault("v300_multiphysics_commits", []).append({
            "rigids": rig_commits, "cloths": cloth_commits, "strands": strand_commits,
        })
    _update_stage(context)
    return res
