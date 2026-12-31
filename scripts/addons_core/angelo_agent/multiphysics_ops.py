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


def _resolve_obj(context, scene, ref, *, strict=False):
    if not ref:
        return None
    if getattr(context, "is_read_only", False) and hasattr(context, "resolve"):
        try:
            ob = context.resolve(ref)
            if ob is not None:
                return ob
        except RefusalError:
            if strict or (isinstance(ref, str) and ref.startswith(("obj:", "doc:", "$"))):
                raise
        except Exception:
            if strict:
                raise RefusalError(f"Could not resolve object reference {ref!r}", code="VALIDATION")
    objs = getattr(context, "objects", {})
    aliases = getattr(context, "aliases", {})
    found = objs.get(ref) or aliases.get(ref) or scene.objects.get(ref)
    if found is None and strict:
        raise RefusalError(f"Object reference not found: {ref!r}", code="VALIDATION")
    return found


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


def _try_ipc_coupled_step(scene, cloths, softs, rigids, p, t0, *, allow_keyframes=True, arm_obj=None, resolver=None, colliders=()):
    """Run two-way coupled cloth + volumetric Finite-Cell soft bodies via Exact IPC when requested/available.

    Supports both static/pinned soft bodies AND animated rigged character bodies (``armature`` set):
    when ``arm_obj`` is supplied, rigid torso/limb vertices track the evaluated Armature frame-by-frame
    while soft-tissue vertices (from ``soft_region_group`` or auto-detected Body Jiggle regions) deform
    as volumetric ``FLESH_TISSUE`` coupled two-way with multi-zone frictional cloth garments.
    """
    from .deformable_solver_helpers import bake_sim_frames_to_object
    from .ipc_physics_bridge import IpcClothSession, ipc_backend_info, ipc_count_crossings, ipc_detect_solid_interior
    from .ipc_physics_materials import resolve_ipc_fabric, resolve_ipc_pressure, resolve_ipc_solid
    from .ipc_physics_ops import _make_floor_mesh
    from .studios.body_jiggle import coupled_ipc as bj_coupled, regions as bj_regions, sample as bj_sample, weights as bj_weights

    info = ipc_backend_info()
    if not info.get("available"):
        return None
    targets = list(cloths) + [s for s in softs if s not in cloths]
    if not targets:
        return None

    # Rigged animated character two-way Cloth <-> Soft-Tissue path
    from .studios.airflow.ops import resolve_scene_airflow_config
    _rig_air = resolve_scene_airflow_config(scene, p.get("airflow"))
    if arm_obj is not None and arm_obj.type == "ARMATURE" and softs:
        if isinstance(_rig_air, dict) and _rig_air and bool(_rig_air.get("enabled", True)):
            raise ValueError("multiphysics_coupled_sim: two-way coupled airflow is not supported on the rigged armature Cloth<->Soft-Tissue route.")
        body_obj = softs[0]
        frames_n = max(1, int(p.get("frames", 16)))
        fs = int(scene.frame_current)
        fe = fs + frames_n - 1
        verts_w, nrms_w = bj_sample.read_mesh_rest_arrays(body_obj)
        bones_w, deform_flags = bj_sample.read_armature_bones_world(arm_obj)
        soft_vg_name = str(p.get("soft_region_group") or "").strip()
        regions_dict = {}
        if soft_vg_name and body_obj.vertex_groups.get(soft_vg_name) is not None:
            vg = body_obj.vertex_groups[soft_vg_name]
            w_arr = np.zeros(len(body_obj.data.vertices), dtype=np.float64)
            for v in body_obj.data.vertices:
                for gr in v.groups:
                    if gr.group == vg.index:
                        w_arr[v.index] = float(gr.weight)
                        break
            body_rweights = {"CUSTOM_SOFT": w_arr}
        else:
            det = bj_regions.detect_body_regions(
                verts_w, bones_w, enable_breast=True, enable_glute=True,
                force_enable=False, deform_flags=deform_flags,
            )
            regions_dict = det["regions"]
            body_rweights = bj_weights.compute_body_weights(verts_w, nrms_w, regions_dict)

        fab_map_rig = {
            "SILK_CHIFFON": "SILK_CHIFFON",
            "COTTON_DENIM": "HEAVY_DENIM",
            "SILICONE_RUBBER": "MEASURED_RUBBER",
        }
        cloth_fab = fab_map_rig.get(p.get("material_preset"), "COTTON_POPLIN")
        ipc_rig = bj_coupled.run_coupled_body_garment_ipc(
            scene, arm_obj, body_obj, cloths, regions_dict, body_rweights,
            frame_start=fs,
            frame_end=fe,
            preset="NATURAL",
            support="NONE",
            amount=1.0,
            cloth_fabric=cloth_fab,
            fabric_zone_mode=str(p.get("fabric_zone_mode") or "UNIFORM"),
            fabric_zones=p.get("fabric_zones") or (),
            ipc_substeps=max(1, int(p.get("substeps", 4))),
            ipc_device="AUTO",
            gravity_z=float(p.get("gravity_z", -9.81)),
            measure_cushioning=bool(p.get("measure_gap_metrics", True)),
            install_playback=bool(allow_keyframes and p.get("bake_keyframes", True)),
        )
        m = ipc_rig["metrics"]
        pre_tear_arrs = {}
        for obj in [body_obj] + list(cloths):
            arr = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
            mesh_buffers.read_positions(obj.data, arr)
            pre_tear_arrs[obj.name] = arr
        return {
            "backend": m["backend"],
            "solver_mode": "IPC_EXACT",
            "ipc_unsolved_steps": m["ipc_unsolved_steps"],
            "ipc_crossing_pairs_final": m["ipc_crossing_pairs_final"],
            "solid_volume_ratio": m["solid_volume_ratio"],
            "solid_volume_ratios": [m["solid_volume_ratio"]],
            "cloth_tissue_metrics": m,
            "pre_tear_arrs": pre_tear_arrs,
        }

    soft_set = {id(o) for o in softs}
    all_v, all_t, fabric_of, solid_of, slices = [], [], [], [], []
    fabrics, solids = [], []
    fab_map = {
        "SILK_CHIFFON": "SILK_CHIFFON",
        "COTTON_DENIM": "HEAVY_DENIM",
        "SILICONE_RUBBER": "MEASURED_RUBBER",
    }
    base_fab_preset = fab_map.get(p.get("material_preset"), "COTTON_POPLIN")
    mp_zones = p.get("fabric_zones") or ()
    mp_zone_mode = str(p.get("fabric_zone_mode") or "UNIFORM").upper()
    if mp_zones:
        fab_list_z, zone_descs = bj_coupled.build_multi_zone_fabric_specs(
            base_fab_preset, fabric_zones=mp_zones, fabric_zone_mode=mp_zone_mode, preserve_rest_shape=False,
        )
        fab_spec = fab_list_z[0]
    else:
        fab_list_z, zone_descs = None, []
        fab_spec = resolve_ipc_fabric(base_fab_preset)
    sol_spec = resolve_ipc_solid(p.get("soft_body_preset") or "GUMMY_BEAR")
    v_off = 0
    for obj in targets:
        mw = np.asarray(obj.matrix_world, dtype=np.float64)
        det = float(np.linalg.det(mw[:3, :3]))
        if not np.isfinite(det) or abs(det) < 1e-12:
            raise ValueError(f"Object {obj.name!r} has a singular (zero-scale) transform")
        flip_w = bool(det < 0.0)
        w, _edges, _rest = _mesh_world_verts_and_edges(obj)
        mesh = obj.data
        otris = []
        if hasattr(mesh, "calc_loop_triangles"):
            mesh.calc_loop_triangles()
            for lt in mesh.loop_triangles:
                a, b, c = int(lt.vertices[0]) + v_off, int(lt.vertices[1]) + v_off, int(lt.vertices[2]) + v_off
                otris.append((a, c, b) if flip_w else (a, b, c))
        else:
            polys = getattr(mesh, "polygons", None) or ()
            for poly in polys:
                vs = [int(v) for v in poly.vertices]
                for k in range(1, len(vs) - 1):
                    a, b, c = vs[0] + v_off, vs[k] + v_off, vs[k + 1] + v_off
                    otris.append((a, c, b) if flip_w else (a, b, c))
        if not otris:
            return None
        otris_local = np.array([(a - v_off, b - v_off, c - v_off) for a, b, c in otris], dtype=np.int32)
        all_v.append(w.astype(np.float64))
        all_t.extend(otris)
        slices.append((obj, v_off, v_off + len(w)))
        v_off += len(w)
        if id(obj) in soft_set:
            full_mask, _vol, nf = ipc_detect_solid_interior(w, otris_local)
            if nf > 0:
                s_idx = len(solids)
                solids.append(dict(sol_spec))
                if nf < len(otris):
                    if not fabrics:
                        fabrics.append(fab_spec)
                    for fm in full_mask:
                        if fm > 0:
                            solid_of.append(s_idx)
                            fabric_of.append(-1)
                        else:
                            solid_of.append(-1)
                            fabric_of.append(0)
                else:
                    solid_of.extend([s_idx] * len(otris))
                    fabric_of.extend([-1] * len(otris))
            else:
                if not fabrics:
                    fabrics.append(fab_spec)
                solid_of.extend([-1] * len(otris))
                fabric_of.extend([0] * len(otris))
        else:
            if not fabrics:
                if fab_list_z:
                    fabrics.extend(fab_list_z)
                else:
                    fabrics.append(fab_spec)
            solid_of.extend([-1] * len(otris))
            if zone_descs:
                vg_w = {}
                for zd in zone_descs:
                    vgn = zd.get("vertex_group")
                    vg = obj.vertex_groups.get(vgn) if vgn else None
                    if vg is not None:
                        arr_w = np.zeros(len(w), dtype=np.float64)
                        for v in obj.data.vertices:
                            for gr in v.groups:
                                if gr.group == vg.index:
                                    arr_w[v.index] = float(gr.weight)
                                    break
                        vg_w[vgn] = arr_w
                g_fof = bj_coupled.assign_garment_fabric_zones(
                    w, otris_local, {}, zone_descriptors=zone_descs, vg_weights_by_name=vg_w, base_fabric_index=0,
                )
                fabric_of.extend(int(x) for x in g_fof)
            else:
                fabric_of.extend([0] * len(otris))

    verts = np.vstack(all_v)
    tris = np.asarray(all_t, dtype=np.int32).reshape(-1, 3)
    hold = np.zeros(len(verts), dtype=np.float64)
    # Only pin vertices authored in a Pin/pin vertex group (never surprise-pin free horizontal cloths).
    for obj, v0, v1 in slices:
        pin_vg = obj.vertex_groups.get("Pin") or obj.vertex_groups.get("pin")
        if pin_vg is not None:
            for vi, v in enumerate(obj.data.vertices):
                if any(g.group == pin_vg.index and g.weight > 0.5 for g in v.groups):
                    hold[v0 + vi] = -1.0

    ground_z = float(p.get("ground_z", 0.0))
    from .ipc_physics_ops import _extract_colliders_with_props, _merge_body_meshes
    fv, ft = _make_floor_mesh(verts, floor_z=ground_z)
    col_v, col_t, col_f, col_l = _extract_colliders_with_props(colliders) if colliders else (None, None, None, None)
    body_v, body_t, body_f, body_l = _merge_body_meshes(col_v, col_t, (fv, ft), col_f, col_l)
    frames = max(1, int(p["frames"]))
    substeps = max(0, int(p.get("substeps", 0)))
    fps = float(getattr(scene.render, "fps", 24))
    fps_base = float(getattr(scene.render, "fps_base", 1.0))
    dt = max(1e-5, fps_base / max(1.0, fps))
    grav = (0.0, 0.0, float(p.get("gravity_z", -9.81)))
    wind = tuple(float(v) for v in (p.get("wind_vec") or (0.0, 0.0, 0.0)))
    press = resolve_ipc_pressure("NONE", pressure_pa=p.get("pressure_pa"), gas_stiffness_pa=p.get("gas_stiffness_pa"))
    has_press = abs(press["pressure"]) > 1e-9 or abs(press["gas"]) > 1e-9
    want_kf = bool(p.get("bake_keyframes", False) and frames > 1)
    baked_local = [[] for _ in slices]
    inv_xforms = []
    for obj, _v0, _v1 in slices:
        mw_inv = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
        inv_xforms.append((mw_inv[:3, :3].T, mw_inv[:3, 3]))

    total_unsolved = 0
    final_crossed = 0
    solid_vol_ratios = []
    from .studios.airflow.ops import _resolve_cache_path, record_scene_cache_path, resolve_scene_airflow_config
    air_cfg = resolve_scene_airflow_config(scene, p.get("airflow"))
    air_driver = None
    air_cloth_mass = None
    coupled_air_summary = None
    if isinstance(air_cfg, dict) and air_cfg and bool(air_cfg.get("enabled", True)):
        from .studios.airflow.coupling import CoupledAirflowDriver, compute_solid_or_cloth_vertex_masses
        cpath = _resolve_cache_path(scene, air_cfg.get("cache_path"), staged=(not allow_keyframes), staged_tmp=(not allow_keyframes))
        air_driver = CoupledAirflowDriver(
            air_cfg, scene=scene, points_list=[verts], colliders=colliders,
            fps=fps / max(1e-5, fps_base), start_frame=int(getattr(scene, "frame_current", 1)), frames=frames, cache_path=cpath,
            participants={
                "cloth": [o.name for o in cloths], "soft_body": [o.name for o in softs],
                "colliders": [o.name for o in (colliders or ()) if getattr(o, "name", None)],
            },
            resolver=resolver,
        )
        air_cloth_mass = compute_solid_or_cloth_vertex_masses(
            verts, tris, fabrics_list=fabrics, fabric_of=fabric_of,
            solids_list=solids, solid_of=solid_of, pinned_mask=(hold < 0.0),
        )

    orig_frame = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
    orig_sub = float(getattr(scene, "frame_subframe", 0.0)) if scene is not None else 0.0
    frame_changed = False
    try:
        with IpcClothSession(
            rest=verts,
            triangle=tris,
            fabric=fabrics if fabrics else None,
            fabric_of=np.asarray(fabric_of, dtype=np.int32) if fabrics else None,
            solid=solids if solids else None,
            solid_of=np.asarray(solid_of, dtype=np.int32) if solids else None,
            hold=hold if np.any(hold != 0.0) else None,
            body=body_v,
            body_triangle=body_t,
            body_friction=body_f,
            body_layer=body_l,
            body_thickness=0.002,
            steps=substeps,
            device="AUTO",
            count_crossings=True,
        ) as sess:
            active_dev = sess.active_device
            cur_p = verts.copy()
            cur_v = np.zeros_like(verts)
            start_f = int(getattr(scene, "frame_current", 1))
            if want_kf:
                for idx, (_obj, v0, v1) in enumerate(slices):
                    r_inv_t, t_inv = inv_xforms[idx]
                    baked_local[idx].append((verts[v0:v1] @ r_inv_t + t_inv).astype(np.float32))
            n_steps = (frames - 1) if want_kf else frames
            if air_driver is not None:
                air_driver.prime_history(frame=start_f)
                if want_kf:
                    air_driver.record_initial_frame(start_f)
            for f_step in range(n_steps):
                tf = start_f + f_step + (1 if want_kf else 0)
                if (air_driver is not None or colliders) and scene is not None and hasattr(scene, "frame_set") and (want_kf or f_step > 0):
                    scene.frame_set(tf)
                    frame_changed = True
                bv_step = None
                if colliders and frame_changed:
                    cv_s, ct_s, cf_s, cl_s = _extract_colliders_with_props(colliders)
                    bv_cand, _bt_s, _bf_s, _bl_s = _merge_body_meshes(cv_s, ct_s, (fv, ft), cf_s, cl_s)
                    if bv_cand is not None and body_v is not None and len(bv_cand) == len(body_v):
                        bv_step = bv_cand
                step_pull = None
                step_air = 1.225
                step_wind = wind
                ares = None
                if air_driver is not None:
                    dg_mp = bpy.context.evaluated_depsgraph_get() if (bpy is not None and hasattr(bpy.context, "evaluated_depsgraph_get")) else None
                    air_driver.snapshot()
                    ares = air_driver.step_frame(
                        frame=tf, dt=dt, sim_time=float(f_step) * dt, depsgraph=dg_mp,
                        cloth_pos=cur_p, cloth_vel=cur_v, cloth_tris=tris, cloth_vert_mass=air_cloth_mass,
                        auto_commit=False,
                    )
                    step_pull = ares["cloth_pull"].astype(np.float64)
                    step_air = 0.0
                    step_wind = (0.0, 0.0, 0.0)
                saved_ipc_blob = sess.save_state() if air_driver is not None else None
                try:
                    rep = sess.step(
                        seconds=dt,
                        body=bv_step,
                        gravity=grav,
                        wind=step_wind,
                        air=step_air,
                        press=press if has_press else None,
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
                    if rep.get("unsolved", 0) > 0 or rep.get("crossed", 0) > 0 or (ares is not None and not ares["stats"].get("converged", True)):
                        air_driver.rollback_step()
                        if saved_ipc_blob is not None:
                            sess.load_state(saved_ipc_blob)
                        raise RuntimeError(
                            f"Coupled airflow/IPC step rejected at frame {tf} "
                            f"(unsolved={rep.get('unsolved', 0)}, crossed={rep.get('crossed', 0)}, air_converged={ares['stats'].get('converged') if ares else None})"
                        )
                    air_driver.commit_step()
                total_unsolved += rep["unsolved"]
                if rep["crossed"] >= 0:
                    final_crossed = rep["crossed"]
                cur_p, cur_v = sess.read()
                if want_kf:
                    for idx, (_obj, v0, v1) in enumerate(slices):
                        r_inv_t, t_inv = inv_xforms[idx]
                        baked_local[idx].append((cur_p[v0:v1] @ r_inv_t + t_inv).astype(np.float32))
            pos_w, _vel = sess.read()
            final_crossed = int(ipc_count_crossings(pos_w, tris))
            for si in range(len(solids)):
                solid_vol_ratios.append(round(float(sess.volume_ratio(si)), 5))
        air_cache_out = None
        if air_driver is not None:
            if total_unsolved > 0 or final_crossed > 0:
                raise RuntimeError(
                    f"Coupled airflow/IPC certification failed before cache publish "
                    f"(unsolved={total_unsolved}, crossings={final_crossed})"
                )
            air_cache_out = air_driver.finalize_cache(publish=False)
            coupled_air_summary = air_driver.summary()
            if air_cache_out is not None:
                coupled_air_summary["cache_path"] = air_cache_out["path"]
                coupled_air_summary["cache_bytes"] = air_cache_out["bytes"]
    finally:
        if air_driver is not None:
            try:
                air_driver.close()
            except Exception:
                pass
        if frame_changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_frame, subframe=orig_sub)

    pre_tear_arrs = {}
    cloth_baked_frames = {}
    try:
        for idx, (obj, v0, v1) in enumerate(slices):
            if allow_keyframes and want_kf and baked_local[idx]:
                bake_sim_frames_to_object(obj, scene, baked_local[idx], bake_mode="SHAPE_KEYS", start_frame=start_f)
            else:
                _write_world_verts_to_mesh(obj, pos_w[v0:v1])
                if (not allow_keyframes) and want_kf and baked_local[idx]:
                    cloth_baked_frames[obj.name] = (start_f, baked_local[idx])
            arr = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
            mesh_buffers.read_positions(obj.data, arr)
            pre_tear_arrs[obj.name] = arr
    except Exception:
        if air_cache_out is not None and callable(air_cache_out.get("abort")):
            air_cache_out["abort"]()
        raise
    air_cache_stage = None
    if air_cache_out is not None:
        if allow_keyframes:
            try:
                def _rec_mp_air():
                    if scene is not None:
                        record_scene_cache_path(scene, air_cache_out["path"])
                if callable(air_cache_out.get("commit")):
                    air_cache_out["commit"](after_replace=_rec_mp_air)
                else:
                    _rec_mp_air()
            except Exception:
                if callable(air_cache_out.get("abort")):
                    air_cache_out["abort"]()
                raise
        elif air_cache_out.get("tmp_path"):
            live_dst = _resolve_cache_path(scene, (air_cfg or {}).get("cache_path"), staged=False)
            air_cache_stage = {
                "tmp_path": air_cache_out["tmp_path"],
                "dest_path": str(live_dst),
                "orig_cache_path": str(air_cache_out.get("path") or ""),
                "explicit_path": str((air_cfg or {}).get("cache_path") or ""),
            }
    gap_metrics = None
    if bool(p.get("measure_gap_metrics", False)) and cloths and softs:
        b_idx = next((i for i, (o, _a, _b) in enumerate(slices) if id(o) in soft_set), None)
        g_idx = next((i for i, (o, _a, _b) in enumerate(slices) if id(o) not in soft_set), None)
        if b_idx is not None and g_idx is not None:
            _bo, bv0, bv1 = slices[b_idx]
            _go, gv0, gv1 = slices[g_idx]
            gap_metrics = bj_coupled.compute_cloth_tissue_gap_metrics(
                [verts[bv0:bv1], pos_w[bv0:bv1]],
                [verts[gv0:gv1], pos_w[gv0:gv1]],
                {},
            )

    return {
        "backend": f"IPC_{active_dev.upper()}",
        "solver_mode": "IPC_EXACT",
        "ipc_unsolved_steps": int(total_unsolved),
        "ipc_crossing_pairs_final": int(final_crossed),
        "solid_volume_ratio": solid_vol_ratios[0] if solid_vol_ratios else None,
        "solid_volume_ratios": solid_vol_ratios,
        "cloth_tissue_metrics": gap_metrics,
        "pre_tear_arrs": pre_tear_arrs,
        "_cloth_baked_frames": cloth_baked_frames,
        "_air_cache_stage": air_cache_stage,
        **({"coupled_airflow": coupled_air_summary} if coupled_air_summary is not None else {}),
    }


def _run_coupled_sim_live(scene, cloths, strands_objs, rigids_objs, softs, p, allow_keyframes=True, arm_obj=None, resolver=None, colliders=()):
    t0 = time.perf_counter()
    mat_props = MULTIPHYSICS_MATERIALS[p.get("material_preset") or "COTTON_DENIM"]
    frames = int(p["frames"] if p.get("frames") is not None else 16)
    substeps = int(p["substeps"] if p.get("substeps") is not None else 4)
    dt = (1.0 / max(1.0, float(scene.render.fps))) / max(1, substeps)
    grav = np.array([0.0, 0.0, float(p.get("gravity_z", -9.81))], dtype=np.float64)
    wind = np.array([float(v) for v in (p.get("wind_vec") or (0.0, 0.0, 0.0))], dtype=np.float64)
    raw_ground_z = p.get("ground_z")
    ground_z = float(raw_ground_z) if raw_ground_z is not None else 0.0
    tear_strain = float(p["tear_strain_override"] if p.get("tear_strain_override") is not None else mat_props["tear_strain"])

    from .studios.airflow.ops import resolve_scene_airflow_config
    sm_u = str(p.get("solver_mode") or "AUTO").upper()
    has_press = bool(p.get("pressure_pa") is not None or p.get("gas_stiffness_pa") is not None)
    air_cfg = resolve_scene_airflow_config(scene, p.get("airflow"))
    has_airflow = isinstance(air_cfg, dict) and bool(air_cfg) and bool(air_cfg.get("enabled", True))
    want_jolt_only = (
        (sm_u == "JOLT" or (sm_u == "AUTO" and bool(rigids_objs) and not (cloths or softs or strands_objs) and not has_airflow))
        and bool(rigids_objs)
    )
    if sm_u == "JOLT":
        if cloths or softs or strands_objs:
            raise ValueError(
                "multiphysics_coupled_sim: solver_mode='JOLT' is rigid-body only and cannot couple "
                "cloth_objects, soft_body_objects, or strand_objects; use solver_mode='FAST_XPBD' instead."
            )
        if not rigids_objs:
            raise ValueError("multiphysics_coupled_sim: solver_mode='JOLT' requires rigid_objects (or operation='BAKE_WORLD').")
        if has_airflow:
            raise ValueError("multiphysics_coupled_sim: solver_mode='JOLT' does not support two-way coupled airflow.")
    if want_jolt_only and not (cloths or softs or strands_objs):
        from . import jolt_physics_bridge as _jb, jolt_physics_ops as _jo
        if _jb.jolt_backend_info().get("available"):
            bm = str(p.get("bake_mode") or ("KEYFRAMES" if p.get("bake_keyframes", True) else "APPLY_FRAME")).upper()
            has_passive = any(
                getattr(getattr(o, "rigid_body", None), "type", "") == "PASSIVE"
                for o in rigids_objs
            )
            eff_ground = float(raw_ground_z) if raw_ground_z is not None else (None if has_passive else 0.0)
            jres = _jo.simulate_jolt_objects(
                scene,
                rigids_objs,
                frames=frames,
                substeps=substeps,
                gravity=(0.0, 0.0, float(p.get("gravity_z", -9.81))),
                ground_z=eff_ground,
                bonded_destruction=bool(p.get("bonded_destruction", False)),
                glue_strength_mpa=float(p["glue_strength_mpa"] if p.get("glue_strength_mpa") is not None else 3.2),
                impact_point=p.get("impact_point"),
                impact_impulse_ns=float(p.get("impact_impulse_ns", 0.0)),
                field_radius=float(p.get("field_radius", 1.8)),
                use_ccd=bool(p.get("use_ccd", False)),
                decompose_concave=bool(p.get("decompose_concave", True)),
                bake_mode=bm,
                cache_dir=p.get("cache_dir"),
                allow_keyframes=allow_keyframes,
                is_staged=not allow_keyframes,
            )
            pos_tr = jres.pop("_pos_traj", None)
            rot_tr = jres.pop("_rot_traj", None)
            dyn_indices = set(jres.pop("_dyn_indices", ()))
            jres.pop("_dyn_names", None)
            par_worlds = jres.pop("_parent_worlds", {})
            r_trajs = []
            if pos_tr is not None and rot_tr is not None:
                from .jolt_physics_cache import world_traj_to_local as _wtl
                for idx_r, ro in enumerate(rigids_objs):
                    if idx_r not in dyn_indices:
                        continue
                    orig_l, deltas, rots = _wtl(ro, pos_tr[:, idx_r], rot_tr[:, idx_r], parent_worlds=par_worlds.get(idx_r))
                    r_trajs.append((ro.name, orig_l, deltas, rots, int(jres.get("frame_start", 1)), bm == "KEYFRAMES"))
            jres.update({
                "cloth_count": 0, "soft_body_count": 0, "strand_count": 0,
                "rigid_impacts": int(jres.get("contact_events_total", 0)),
                "torn_edges": 0, "sim_ms": jres.get("solve_ms", round((time.perf_counter() - t0) * 1000.0, 2)),
                "solver_routing_reason": "EXPLICIT_JOLT" if sm_u == "JOLT" else "AUTO_RIGID_ONLY -> JOLT_5_6",
                "_rigid_trajs": r_trajs, "_torn_map": {}, "_pre_tear_arrs": {},
            })
            return jres
        if sm_u == "JOLT":
            raise ValueError("multiphysics_coupled_sim: native Jolt 5.6.0 backend is unavailable.")
    if sm_u == "IPC_EXACT":
        if strands_objs:
            raise ValueError(
                "multiphysics_coupled_sim: solver_mode='IPC_EXACT' does not support strand_objects; "
                "simulate hair strands via hair_dynamics_sim(operation='BAKE_COSSERAT') or use solver_mode='FAST_XPBD'."
            )
        if rigids_objs:
            raise ValueError(
                "multiphysics_coupled_sim: solver_mode='IPC_EXACT' does not couple dynamic rigid_objects; "
                "use deformable_physics_sim(solver_mode='IPC_EXACT', colliders=[...]) for kinematic colliders "
                "or solver_mode='FAST_XPBD' for dynamic rigid coupling."
            )
        if not (cloths or softs):
            raise ValueError("multiphysics_coupled_sim: solver_mode='IPC_EXACT' requires cloth_objects or soft_body_objects.")
        if bool(p.get("enable_tearing")):
            raise ValueError(
                "multiphysics_coupled_sim: enable_tearing is not supported on multiphysics IPC_EXACT; "
                "use deformable_physics_sim(solver_mode='IPC_EXACT', enable_tearing=True, airflow=...) instead."
            )
    want_ipc = (
        (sm_u == "IPC_EXACT" or (sm_u == "AUTO" and (bool(softs) or bool(colliders) or has_press or has_airflow or arm_obj is not None or bool(p.get("fabric_zones"))) and not bool(p.get("enable_tearing"))))
        and (bool(cloths) or bool(softs))
        and not bool(rigids_objs)
        and not bool(strands_objs)
    )
    if has_airflow and not want_ipc:
        raise ValueError(
            "multiphysics_coupled_sim: two-way coupled airflow requires Exact IPC cloth/soft-body targets "
            "(not FAST_XPBD, dynamic rigid_objects, enable_tearing, or strand_objects). "
            "Use deformable_physics_sim(solver_mode='IPC_EXACT', airflow=...), hair_dynamics_sim(operation='BAKE_COSSERAT', airflow=...), "
            "or multiphysics_coupled_sim with no structural targets for standalone airflow."
        )
    if want_ipc:
        ipc_res = _try_ipc_coupled_step(scene, cloths, softs, [], p, t0, allow_keyframes=allow_keyframes, arm_obj=arm_obj, resolver=resolver, colliders=colliders)
        if ipc_res is None and (sm_u == "IPC_EXACT" or has_airflow):
            raise ValueError("multiphysics_coupled_sim: Exact IPC native solver is unavailable or targets have no triangles.")
        if ipc_res is not None:
            out_ipc = {
                "backend": ipc_res["backend"],
                "solver_mode": "IPC_EXACT",
                "solver_routing_reason": "EXPLICIT_IPC_EXACT" if sm_u == "IPC_EXACT" else "AUTO_SOFT_BODY_OR_PRESSURE -> IPC_EXACT",
                "frames_simulated": frames,
                "cloth_count": len(cloths),
                "soft_body_count": len(softs),
                "strand_count": 0,
                "rigid_count": 0,
                "rigid_impacts": 0,
                "torn_edges": 0,
                "ipc_unsolved_steps": ipc_res["ipc_unsolved_steps"],
                "ipc_crossing_pairs_final": ipc_res["ipc_crossing_pairs_final"],
                "solid_volume_ratio": ipc_res["solid_volume_ratio"],
                "solid_volume_ratios": ipc_res["solid_volume_ratios"],
                "sim_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "_rigid_trajs": [],
                "_torn_map": {},
                "_pre_tear_arrs": ipc_res["pre_tear_arrs"],
                "_cloth_baked_frames": ipc_res.get("_cloth_baked_frames") or {},
            }
            if ipc_res.get("cloth_tissue_metrics") is not None:
                out_ipc["cloth_tissue_metrics"] = ipc_res["cloth_tissue_metrics"]
            if ipc_res.get("coupled_airflow") is not None:
                out_ipc["coupled_airflow"] = ipc_res["coupled_airflow"]
            if ipc_res.get("_air_cache_stage") is not None:
                out_ipc["_air_cache_stage"] = ipc_res["_air_cache_stage"]
            return out_ipc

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
    op_mode = str(p.get("operation") or "SIMULATE").upper()
    if op_mode not in ("SIMULATE", "INSPECT_JOLT", "BAKE_WORLD"):
        from .studios.airflow.ops import handle_multiphysics_airflow_op
        return handle_multiphysics_airflow_op(context, operation)
    if op_mode == "INSPECT_JOLT":
        from . import jolt_physics_ops as _jo
        req_refs = list(p.get("rigid_objects", ()))
        rigids_ro = [_resolve_obj(context, scene, h, strict=True) for h in req_refs] if req_refs else None
        live_sc = getattr(context, "live_scene", None)
        inspect_sc = live_sc if (live_sc is not None and getattr(scene, "rigidbody_world", None) is None) else scene
        return _jo.inspect_jolt_world(inspect_sc, objects=rigids_ro)

    is_staged = bool(getattr(context, "track_id", None) is not None and hasattr(context, "extras"))
    if op_mode == "BAKE_WORLD":
        from . import jolt_physics_ops as _jo
        live_sc = getattr(context, "live_scene", None) if is_staged else None
        rbw = getattr(scene, "rigidbody_world", None)
        sim_scene = scene
        read_live_rbw = False
        if rbw is None and live_sc is not None:
            rbw = getattr(live_sc, "rigidbody_world", None)
            if rbw is not None:
                sim_scene = live_sc
                read_live_rbw = True
        objs = _jo.collect_rbw_objects(rbw)
        bm = str(p.get("bake_mode") or "POINT_CACHE").upper()
        res = _jo.bake_jolt_rigid_body_world(
            sim_scene,
            bake_mode=bm,
            use_ccd=bool(p.get("use_ccd", False)),
            decompose_concave=bool(p.get("decompose_concave", True)),
            bonded_destruction=bool(p.get("bonded_destruction", False)),
            glue_strength_mpa=float(p["glue_strength_mpa"] if p.get("glue_strength_mpa") is not None else 3.2),
            impact_point=p.get("impact_point"),
            impact_impulse_ns=float(p.get("impact_impulse_ns", 0.0)),
            field_radius=float(p.get("field_radius", 1.8)),
            frames=p.get("frames"),
            substeps=p.get("substeps"),
            cache_dir=p.get("cache_dir"),
            allow_keyframes=not is_staged,
            is_staged=is_staged,
            mutate_objects=not read_live_rbw,
            source_rbw=rbw,
        )
        pos_tr = res.pop("_pos_traj", None)
        rot_tr = res.pop("_rot_traj", None)
        dyn_indices = set(res.pop("_dyn_indices", ()))
        res.pop("_dyn_names", None)
        par_worlds = res.pop("_parent_worlds", {})
        if is_staged and pos_tr is not None and rot_tr is not None:
            meta_clean = {k: v for k, v in res.items() if not str(k).startswith("_")}
            if bm == "POINT_CACHE":
                context.extras.setdefault("v410_jolt_point_cache_commits", []).append({
                    "pos_traj": np.asarray(pos_tr, dtype=np.float32),
                    "rot_traj": np.asarray(rot_tr, dtype=np.float32),
                    "start_frame": int(res["frame_start"]),
                    "n_frames": int(res["frames_simulated"]),
                    "cache_dir": p.get("cache_dir"),
                    "meta": meta_clean,
                })
                res["staged_point_cache_pending"] = True
            else:
                from .jolt_physics_cache import world_traj_to_local as _wtl
                rig_commits = []
                sf_b = int(res["frame_start"])
                want_kf = (bm == "KEYFRAMES")
                for idx_o, ob in enumerate(objs):
                    if idx_o not in dyn_indices:
                        continue
                    orig_l, deltas, rots = _wtl(ob, pos_tr[:, idx_o], rot_tr[:, idx_o], parent_worlds=par_worlds.get(idx_o))
                    fin_l = (orig_l[0] + deltas[-1][0], orig_l[1] + deltas[-1][1], orig_l[2] + deltas[-1][2]) if deltas else orig_l
                    rig_commits.append({
                        "handle": ob.name, "new_loc": fin_l, "traj": deltas, "bake_kf": want_kf,
                        "base_loc": orig_l, "new_rot": rots[-1], "rot_traj": rots,
                        "frame_start": sf_b, "set_kinematic_playback": want_kf, "save_jolt_rest": True,
                    })
                context.extras.setdefault("v300_multiphysics_commits", []).append({
                    "rigids": rig_commits, "cloths": [], "strands": [], "jolt_meta": meta_clean,
                })
        _update_stage(context)
        return res

    rigids = [o for h in p.get("rigid_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None]
    cloths = [o for h in p.get("cloth_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None and o.type == "MESH"]
    strands = [o for h in p.get("strand_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None]
    softs = [o for h in p.get("soft_body_objects", ()) if (o := _resolve_obj(context, scene, h)) is not None and o.type == "MESH"]
    cols = [o for h in p.get("colliders", ()) if (o := _resolve_obj(context, scene, h)) is not None and o.type == "MESH"]
    from .studios.airflow.ops import resolve_scene_airflow_config, run_standalone_airflow_sim
    is_staged = bool(getattr(context, "track_id", None) is not None and hasattr(context, "extras"))
    resolver_fn = lambda h: _resolve_obj(context, scene, h)
    air_cfg = resolve_scene_airflow_config(scene, p.get("airflow"))
    if not (cloths or strands or rigids or softs):
        if isinstance(air_cfg, dict) and air_cfg and bool(air_cfg.get("enabled", True)):
            s_res = run_standalone_airflow_sim(
                scene,
                air_cfg,
                colliders=cols,
                frames=int(p.get("frames", 16)),
                start_frame=int(getattr(scene, "frame_current", 1)),
                resolver=resolver_fn,
                staged=is_staged,
            )
            live_cache_dst = ""
            if is_staged and isinstance(s_res.get("cache"), dict) and s_res["cache"].get("_stage_commit"):
                st_c = s_res["cache"].pop("_stage_commit")
                live_cache_dst = str(st_c.get("dest_path") or "")
                context.extras["v300_staged_airflow_cache"] = st_c
                context.extras.setdefault("v300_multiphysics_commits", []).append({
                    "rigids": [], "cloths": [], "strands": [], "airflow_cache_stage": st_c,
                })
            try:
                from .studios.sim_pipeline.ir import record_simulation_result, sync_ir_from_scene
                from .studios.sim_pipeline.spec import RESULTS_PROP
                rec_s, raw_r = record_simulation_result(scene, sync_ir_from_scene(scene), {
                    "mode": "AIRFLOW_STANDALONE",
                    "frames": s_res.get("frames_simulated"),
                    "backend": (s_res.get("backend_used") or s_res.get("backend") or ""),
                    "cache_path": live_cache_dst or ((s_res.get("cache") or {}).get("path") or ""),
                })
                s_res["solve_id"] = rec_s["solve_id"]
                if is_staged:
                    context.extras.setdefault("v300_scene_prop_syncs", []).append((RESULTS_PROP, raw_r))
            except Exception:
                pass
            return s_res
        raise RefusalError(
            "multiphysics_coupled_sim requires at least one cloth, strand, rigid, soft-body object, or configured/enabled airflow",
            code="VALIDATION",
        )
    arm_ref = p.get("armature")
    arm_obj = _resolve_obj(context, scene, arm_ref) if isinstance(arm_ref, str) and arm_ref.strip() else None
    res = _run_coupled_sim_live(
        scene, cloths, strands, rigids, softs, p,
        allow_keyframes=not is_staged, arm_obj=arm_obj, resolver=resolver_fn, colliders=cols,
    )
    rigid_trajs = res.pop("_rigid_trajs", [])
    torn_map = res.pop("_torn_map", {})
    pre_tear_arrs = res.pop("_pre_tear_arrs", {})
    cloth_baked_frames = res.pop("_cloth_baked_frames", {})
    air_cache_stage = res.pop("_air_cache_stage", None)
    live_coupled_dst = str((air_cache_stage or {}).get("dest_path") or "")
    if live_coupled_dst and isinstance(res.get("coupled_airflow"), dict):
        res["coupled_airflow"]["cache_path"] = live_coupled_dst
    if is_staged:
        traj_by_name = {}
        for rec in rigid_trajs:
            nm, orig_p, tr = rec[0], rec[1], rec[2]
            rots = rec[3] if len(rec) > 3 else None
            sf_r = rec[4] if len(rec) > 4 else 1
            bk_r = rec[5] if len(rec) > 5 else bool(p.get("bake_keyframes"))
            traj_by_name[nm] = (orig_p, tr, rots, sf_r, bk_r)
        rig_commits = []
        is_jolt = (res.get("solver_mode") == "JOLT")
        for h in p.get("rigid_objects", ()):
            ro = _resolve_obj(context, scene, h)
            if ro is not None and ro.name in traj_by_name:
                orig_loc, tr, rots, sf_r, bk_r = traj_by_name[ro.name]
                if rots:
                    rig_commits.append({
                        "handle": h, "new_loc": tuple(ro.location), "traj": tr, "bake_kf": bool(bk_r),
                        "base_loc": orig_loc, "new_rot": rots[-1], "rot_traj": rots,
                        "frame_start": int(sf_r), "set_kinematic_playback": bool(is_jolt and bk_r),
                        "save_jolt_rest": bool(is_jolt),
                    })
                else:
                    rig_commits.append((h, tuple(ro.location), tr, bool(bk_r), orig_loc))
        cloth_commits = []
        for h in list(p.get("cloth_objects", ())) + list(p.get("soft_body_objects", ())):
            co = _resolve_obj(context, scene, h)
            if co is not None and co.type == "MESH":
                arr = pre_tear_arrs.get(co.name)
                if arr is None:
                    arr = np.empty(len(co.data.vertices) * 3, dtype=np.float32)
                    mesh_buffers.read_positions(co.data, arr)
                cloth_commits.append((h, arr, torn_map.get(co.name, ()), cloth_baked_frames.get(co.name)))
        strand_commits = []
        for h in p.get("strand_objects", ()):
            so = _resolve_obj(context, scene, h)
            if so is not None and so.type == "CURVE":
                pts = [(idx_s, [tuple(pt.co) for pt in sp.points])
                       for idx_s, sp in enumerate(so.data.splines) if sp.type == "POLY"]
                strand_commits.append((h, pts))
        if air_cache_stage is not None:
            context.extras["v300_staged_airflow_cache"] = air_cache_stage
        context.extras.setdefault("v300_multiphysics_commits", []).append({
            "rigids": rig_commits, "cloths": cloth_commits, "strands": strand_commits,
            **({"airflow_cache_stage": air_cache_stage} if air_cache_stage is not None else {}),
        })
    try:
        from .studios.sim_pipeline.ir import record_simulation_result, sync_ir_from_scene
        from .studios.sim_pipeline.spec import RESULTS_PROP
        rec_m, raw_rm = record_simulation_result(scene, sync_ir_from_scene(scene), {
            "mode": "COUPLED_MULTIPHYSICS",
            "frames": res.get("frames_simulated", res.get("frames")),
            "backend": (res.get("backend") or res.get("backend_used") or ""),
            "crossings": res.get("ipc_crossing_pairs_final"),
            "unsolved_steps": res.get("ipc_unsolved_steps"),
            "cache_path": live_coupled_dst or ((res.get("coupled_airflow") or {}).get("cache_path") or ""),
        })
        res["solve_id"] = rec_m["solve_id"]
        if is_staged:
            context.extras.setdefault("v300_scene_prop_syncs", []).append((RESULTS_PROP, raw_rm))
    except Exception:
        pass
    _update_stage(context)
    return res
