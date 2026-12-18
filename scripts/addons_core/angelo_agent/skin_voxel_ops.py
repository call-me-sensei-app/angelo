# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geodesic Voxel Skin Binding, Non-Destructive Skin Weight Layers & Cached Playback."""

import heapq
import json
import math

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .gpu_sim_ext_bridge import run_geodesic_voxel_native
from .refusal_codes import RefusalError
from .skin_voxel_spec import PLAYBACK_CACHE_PROP, SKIN_LAYERS_PROP

PLAYBACK_FRAME_CACHE = {}  # Bounded LRU {(scene_name, frame): {obj_name: np.ndarray}}
_MAX_CACHE_FRAMES = 256


def _dijkstra(adj, dists, pq):
    while pq:
        du, u = heapq.heappop(pq)
        if du > dists[u] + 1e-9:
            continue
        for w, el in adj[u]:
            nd = du + el
            if nd < dists[w]:
                dists[w] = nd
                heapq.heappush(pq, (nd, w))


def _resolve_obj(context, scene, ref):
    if not ref:
        return None
    return getattr(context, "objects", {}).get(ref) or getattr(context, "aliases", {}).get(ref) or scene.objects.get(ref)


def _point_seg_closest(pt, a, b):
    ab = b - a
    l2 = ab.length_squared
    if l2 < 1e-12:
        return a, (pt - a).length
    t = max(0.0, min(1.0, (pt - a).dot(ab) / l2))
    cp = a + ab * t
    return cp, (pt - cp).length


def _ray_unobstructed(bvh, p0, p1, shrink=1e-3):
    diff = p1 - p0
    dist = diff.length
    if dist <= shrink * 2.0:
        return True
    d = diff / dist
    loc, _hn, _hi, _d = bvh.ray_cast(p0 + d * shrink, d, dist - shrink * 2.0)
    return loc is None


def _is_interior_voxel(bvh, p, max_d):
    """3-axis odd-even ray parity interior test (strictly excludes exterior air gaps)."""
    axes = (Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)), Vector((0.0, 0.0, 1.0)))
    odd_votes = 0
    for axis in axes:
        hits, t_off = 0, 0.0
        for _ in range(16):
            loc, _hn, _hi, dist = bvh.ray_cast(p + axis * t_off, axis, max_d - t_off)
            if loc is None:
                break
            hits += 1
            t_off += dist + 1e-4
            if t_off >= max_d:
                break
        if hits % 2 == 1:
            odd_votes += 1
    return odd_votes >= 2


def bind_geodesic_voxel_weights(mesh_obj, arm_obj, voxel_res=24, falloff=4.0, max_influences=4, add_modifier=True):
    """Bind skin weights by interior/mesh geodesic Dijkstra heat diffusion (prevents cross-gap bleed)."""
    deform_bones = [b for b in arm_obj.data.bones if b.use_deform]
    if not deform_bones:
        raise RefusalError("skin_voxel_bind: armature has no deform bones", code="VALIDATION")

    bm = bmesh.new()
    bm.from_mesh(mesh_obj.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    n_verts = len(bm.verts)
    if n_verts == 0:
        bm.free()
        return {"bound_bones": 0, "vertices": 0}
    bvh = BVHTree.FromBMesh(bm)

    if abs(mesh_obj.matrix_world.determinant()) < 1e-12:
        bm.free()
        raise RefusalError("skin_voxel_bind: target mesh has singular (zero-scale) transform", code="VALIDATION")
    arm_to_mesh = mesh_obj.matrix_world.inverted() @ arm_obj.matrix_world
    bone_segs = [(b.name, arm_to_mesh @ b.head_local, arm_to_mesh @ b.tail_local) for b in deform_bones]

    mesh_adj = [[] for _ in range(n_verts)]
    for e in bm.edges:
        i, j = e.verts[0].index, e.verts[1].index
        el = (e.verts[0].co - e.verts[1].co).length
        mesh_adj[i].append((j, el))
        mesh_adj[j].append((i, el))

    pts_v = [v.co for v in bm.verts]
    mn = Vector((min(p.x for p in pts_v), min(p.y for p in pts_v), min(p.z for p in pts_v)))
    mx = Vector((max(p.x for p in pts_v), max(p.y for p in pts_v), max(p.z for p in pts_v)))
    max_s = max(0.02, max((mx - mn).x, (mx - mn).y, (mx - mn).z))
    pad = max_s / max(4, voxel_res)
    mn -= Vector((pad, pad, pad))
    mx += Vector((pad, pad, pad))
    step = (max_s + 2.0 * pad) / max(4, int(voxel_res))
    nx = max(3, min(72, int(math.ceil((mx.x - mn.x) / step))))
    ny = max(3, min(72, int(math.ceil((mx.y - mn.y) / step))))
    nz = max(3, min(72, int(math.ceil((mx.z - mn.z) / step))))

    def _vox_center(ix, iy, iz):
        return Vector((mn.x + (ix + 0.5) * step, mn.y + (iy + 0.5) * step, mn.z + (iz + 0.5) * step))

    solid_idx, vox_coords = {}, []
    ray_cap = max_s * 2.5
    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                p = _vox_center(ix, iy, iz)
                if _is_interior_voxel(bvh, p, ray_cap):
                    solid_idx[(ix, iy, iz)] = len(vox_coords)
                    vox_coords.append((ix, iy, iz, p))

    n_vox = len(vox_coords)
    vox_adj = [[] for _ in range(n_vox)]
    for vid, (ix, iy, iz, cu) in enumerate(vox_coords):
        for dx, dy, dz in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            nb = solid_idx.get((ix + dx, iy + dy, iz + dz))
            if nb is not None:
                cv = vox_coords[nb][3]
                if _ray_unobstructed(bvh, cu, cv, shrink=1e-4) and _ray_unobstructed(bvh, cv, cu, shrink=1e-4):
                    vox_adj[vid].append((nb, step))
                    vox_adj[nb].append((vid, step))

    # Map each bone to its best topological mesh seed(s) and interior voxel seed(s)
    kdt = KDTree(n_verts)
    for idx, v in enumerate(bm.verts):
        kdt.insert(v.co, idx)
    kdt.balance()

    # Map each mesh vertex to closest reachable interior voxel for volumetric heat coupling
    v_to_vox = [-1] * n_verts
    if n_vox:
        vkdt = KDTree(n_vox)
        for vid, (_ix, _iy, _iz, cv) in enumerate(vox_coords):
            vkdt.insert(cv, vid)
        vkdt.balance()
        for i, v in enumerate(bm.verts):
            inward = v.co - v.normal.normalized() * (step * 0.25) if v.normal.length > 1e-6 else v.co
            _co, vox_id, vdist = vkdt.find(inward)
            if vdist <= step * 1.6:
                v_to_vox[i] = vox_id

    n_bones = len(bone_segs)
    raw_w = None
    backend = "PYTHON"
    g_res = max(4, min(72, max(nx, ny, nz)))
    if n_vox > 0:
        solid_mask = np.zeros((g_res, g_res, g_res), dtype=np.uint8)
        for ix, iy, iz, _cv in vox_coords:
            solid_mask[iz, iy, ix] = 1
        vkdt_nat = KDTree(n_vox)
        for vid, (_ix, _iy, _iz, cv) in enumerate(vox_coords):
            vkdt_nat.insert(cv, vid)
        vkdt_nat.balance()
        seeds_l, offs_l = [], [0]
        for _bname, ha, hb in bone_segs:
            b_seeds = [
                iz * g_res * g_res + iy * g_res + ix
                for ix, iy, iz, cv in vox_coords
                if _point_seg_closest(cv, ha, hb)[1] <= step * 1.4 and _ray_unobstructed(bvh, _point_seg_closest(cv, ha, hb)[0], cv, shrink=1e-4)
            ]
            if not b_seeds:
                _co, near_vid, _d = vkdt_nat.find((ha + hb) * 0.5)
                ix, iy, iz, _cv = vox_coords[near_vid]
                b_seeds = [iz * g_res * g_res + iy * g_res + ix]
            seeds_l.extend(b_seeds)
            offs_l.append(len(seeds_l))
        vpos_f32 = np.array(
            [
                tuple(v.co - v.normal.normalized() * (step * 0.25)) if v.normal.length > 1e-6 else tuple(v.co)
                for v in bm.verts
            ],
            dtype=np.float32,
        )
        nat = run_geodesic_voxel_native(solid_mask, seeds_l, offs_l, vpos_f32, (mn.x, mn.y, mn.z), step, falloff=float(falloff))
        if nat is not None and np.all(nat[0].sum(axis=1) > 1e-6):
            raw_w = nat[0].astype(np.float64)
            backend = nat[1]

    dists_vb = np.full((n_verts, n_bones), 1e6, dtype=np.float64)
    if raw_w is None:
        scale_norm = max(0.05, max_s * 0.35)
        for b_idx, (_bname, ha, hb) in enumerate(bone_segs):
            mesh_seed_d, v_dist = [], np.full(n_verts, 1e9, dtype=np.float64)
            for v in bm.verts:
                bp, d0 = _point_seg_closest(v.co, ha, hb)
                if d0 <= step * 1.6 and _ray_unobstructed(bvh, bp, v.co, shrink=1e-3):
                    v_dist[v.index] = d0
                    heapq.heappush(mesh_seed_d, (d0, v.index))
            if not mesh_seed_d:
                mid = (ha + hb) * 0.5
                for _co, near_v, d0 in kdt.find_n(mid, min(16, n_verts)):
                    if _ray_unobstructed(bvh, mid, bm.verts[near_v].co, shrink=1e-3):
                        v_dist[near_v] = d0
                        heapq.heappush(mesh_seed_d, (d0, near_v))
                        break
                if not mesh_seed_d:
                    _co, near_v, d0 = kdt.find(mid)
                    v_dist[near_v] = d0
                    heapq.heappush(mesh_seed_d, (d0, near_v))
            _dijkstra(mesh_adj, v_dist, mesh_seed_d)

            vox_d, pq = np.full(n_vox, 1e9, dtype=np.float64), []
            if n_vox:
                for vid, (_ix, _iy, _iz, cv) in enumerate(vox_coords):
                    bp, d0 = _point_seg_closest(cv, ha, hb)
                    if d0 <= step * 1.4 and _ray_unobstructed(bvh, bp, cv, shrink=1e-4):
                        vox_d[vid] = d0
                        heapq.heappush(pq, (d0, vid))
                _dijkstra(vox_adj, vox_d, pq)

            for i in range(n_verts):
                vid = v_to_vox[i]
                dv = vox_d[vid] if (vid >= 0 and vox_d[vid] < 1e8) else v_dist[i]
                dists_vb[i, b_idx] = max(v_dist[i] * 0.5, min(dv, v_dist[i]))
        raw_w = np.exp(-float(falloff) * (dists_vb / scale_norm))
        raw_w[dists_vb > 1e5] = 0.0
    bm.free()

    k_max, all_vids = max(1, min(n_bones, int(max_influences))), list(range(n_verts))
    vgroups = {}
    for bname, _ha, _hb in bone_segs:
        vg = mesh_obj.vertex_groups.get(bname) or mesh_obj.vertex_groups.new(name=bname)
        vg.remove(all_vids)
        vgroups[bname] = vg
    for vid in range(n_verts):
        row = raw_w[vid]
        top_idx = np.argpartition(row, -k_max)[-k_max:] if k_max < n_bones else np.arange(n_bones)
        vals = row[top_idx]
        s = float(np.sum(vals))
        top_idx, vals = ([int(np.argmin(dists_vb[vid]))], np.array([1.0])) if s <= 1e-12 else (top_idx, vals / s)
        for bi, wv in zip(top_idx, vals):
            if wv > 1e-5:
                vgroups[bone_segs[int(bi)][0]].add([vid], float(wv), "REPLACE")
    if add_modifier:
        mod = next((m for m in mesh_obj.modifiers if m.type == "ARMATURE"), None) or mesh_obj.modifiers.new("Armature", "ARMATURE")
        mod.object = arm_obj
    return {"bound_bones": n_bones, "voxel_count": n_vox, "vertices": n_verts, "backend": backend}


def apply_skin_voxel_bind(context, obj, operation):
    """Execute Geodesic Voxel Skin Binding onto ``obj`` using target Armature."""
    _mesh(context, obj)
    p = operation["parameters"]
    arm = _resolve_obj(context, context.scene, p["armature"])
    if arm is None or arm.type != "ARMATURE":
        raise RefusalError("skin_voxel_bind: armature not found", code="VALIDATION")
    res = bind_geodesic_voxel_weights(
        obj, arm, voxel_res=int(p["voxel_resolution"]), falloff=float(p["falloff"]),
        max_influences=int(p["max_influences"]), add_modifier=bool(p.get("add_armature_modifier", True)),
    )
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_skin_binds", []).append((operation["target"], p["armature"], bool(p.get("add_armature_modifier", True))))
    _update_stage(context)
    return _readback(obj, operation, skin_voxel_bind=res)


def _mirror_bone_name(name):
    for a, b in ((".L", ".R"), (".l", ".r"), ("_L", "_R"), ("_l", "_r")):
        if name.endswith(a):
            return name[:-len(a)] + b
        if name.endswith(b):
            return name[:-len(b)] + a
    return name.replace("Left", "Right") if "Left" in name else name.replace("Right", "Left")


def _load_skin_layers(obj):
    raw = (obj.data.get(SKIN_LAYERS_PROP) if obj.data else None) or obj.get(SKIN_LAYERS_PROP)
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            d = json.loads(raw)
            if isinstance(d.get("layers"), list):
                return d
        except ValueError:
            pass
    return {"version": 1, "base_weights": {}, "layers": []}


def _save_skin_layers(obj, data):
    raw = json.dumps(data)
    obj[SKIN_LAYERS_PROP] = raw
    if obj.data is not None:
        obj.data[SKIN_LAYERS_PROP] = raw


def _snapshot_vg_weights(obj):
    by_bone, idx_to_name = {}, {vg.index: vg.name for vg in obj.vertex_groups}
    for v in obj.data.vertices:
        for g in v.groups:
            if g.weight > 1e-6 and g.group in idx_to_name:
                by_bone.setdefault(idx_to_name[g.group], []).append([v.index, round(float(g.weight), 6)])
    return by_bone


def _bake_skin_layers_to_mesh(obj, data):
    n_v, acc = len(obj.data.vertices), {}
    for bname, pairs in data.get("base_weights", {}).items():
        arr = acc.setdefault(bname, np.zeros(n_v, dtype=np.float32))
        for vid, w in pairs:
            if 0 <= vid < n_v:
                arr[vid] = float(w)
    layers = data.get("layers", [])
    has_solo = any(l.get("solo") and not l.get("muted") for l in layers)
    for lay in layers:
        if lay.get("muted") or (has_solo and not lay.get("solo")):
            continue
        inf, mm = float(lay.get("influence", 1.0)), str(lay.get("mix_mode") or "ADD").upper()
        for bname, pairs in lay.get("bones", {}).items():
            arr = acc.setdefault(bname, np.zeros(n_v, dtype=np.float32))
            for vid, w in pairs:
                if not (0 <= vid < n_v):
                    continue
                wv = float(w) * inf
                if mm == "SUBTRACT":
                    arr[vid] = max(0.0, arr[vid] - wv)
                elif mm == "OVERRIDE":
                    arr[vid] = max(0.0, min(1.0, float(w))) * min(1.0, inf) + arr[vid] * max(0.0, 1.0 - inf)
                elif mm == "MULTIPLY":
                    arr[vid] = max(0.0, min(1.0, arr[vid] * (1.0 - inf + inf * float(w))))
                else:
                    arr[vid] = max(0.0, min(1.0, arr[vid] + wv))
    if not acc:
        return 0
    bones_list = list(acc.keys())
    mat = np.stack([acc[b] for b in bones_list], axis=1)
    row_sums = mat.sum(axis=1)
    valid = row_sums > 1e-6
    mat[valid] /= row_sums[valid, None]
    for b_idx, bname in enumerate(bones_list):
        vg = obj.vertex_groups.get(bname) or obj.vertex_groups.new(name=bname)
        col = mat[:, b_idx]
        for vid in range(n_v):
            w = float(col[vid])
            if w > 1e-5:
                vg.add([vid], w, "REPLACE")
            elif any(g.group == vg.index for g in obj.data.vertices[vid].groups):
                vg.remove([vid])
    return len(bones_list)


def apply_skin_weight_layer(context, obj, operation):
    """Manage non-destructive skin weight layers, L/R symmetry mirror, and mesh weight baking."""
    _mesh(context, obj)
    p = operation["parameters"]
    op = p["operation"]
    data = _load_skin_layers(obj)

    if op == "INIT_BASE":
        data["base_weights"] = _snapshot_vg_weights(obj)
    elif op == "ADD_LAYER":
        lname = p.get("layer_name") or f"WeightLayer_{len(data['layers']) + 1:02d}"
        vids = list(p.get("vertex_indices") or range(len(obj.data.vertices)))
        pairs = [[int(vi), float(p["weight_value"])] for vi in vids if 0 <= int(vi) < len(obj.data.vertices)]
        data["layers"].append({
            "name": lname, "mix_mode": p["mix_mode"], "influence": float(p["influence"]),
            "muted": bool(p["muted"]), "solo": bool(p["solo"]),
            "bones": {p["bone_name"]: pairs},
        })
    elif op == "UPDATE_LAYER":
        for lay in data["layers"]:
            if lay["name"] == p["layer_name"]:
                lay.update({"mix_mode": p["mix_mode"], "influence": float(p["influence"]),
                            "muted": bool(p["muted"]), "solo": bool(p["solo"])})
                if p.get("vertex_indices") is not None:
                    lay["bones"][p["bone_name"]] = [[int(vi), float(p["weight_value"])] for vi in p["vertex_indices"]]
    elif op == "REMOVE_LAYER":
        data["layers"] = [l for l in data["layers"] if l["name"] != p["layer_name"]]
    elif op == "MIRROR_X":
        if not data["base_weights"]:
            data["base_weights"] = _snapshot_vg_weights(obj)
        n_v = len(obj.data.vertices)
        kdt = KDTree(n_v)
        for v in obj.data.vertices:
            kdt.insert(v.co, v.index)
        kdt.balance()
        mir_map = {v.index: kdt.find(Vector((-v.co.x, v.co.y, v.co.z)))[1] for v in obj.data.vertices}
        def _is_left(bn):
            return bn.endswith((".L", ".l", "_L", "_l")) or "Left" in bn
        def _mirror_dict(bone_map):
            snap = dict(bone_map)
            src_keys = [b for b in snap if _is_left(b)] or [b for b in snap if _mirror_bone_name(b) != b]
            for bn in src_keys:
                mb = _mirror_bone_name(bn)
                if mb != bn:
                    bone_map[mb] = [[mir_map[vi], w] for vi, w in snap[bn] if vi in mir_map]
        _mirror_dict(data["base_weights"])
        for lay in data["layers"]:
            _mirror_dict(lay.get("bones", {}))

    _save_skin_layers(obj, data)
    baked_bones = _bake_skin_layers_to_mesh(obj, data)
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_skin_layer_targets", []).append((operation["target"], SKIN_LAYERS_PROP, json.dumps(data)))
    _update_stage(context)
    return _readback(obj, operation, skin_weight_layers={
        "layer_count": len(data["layers"]), "baked_bones": baked_bones,
    })


def apply_playback_cache_manage(context, operation):
    """Pre-warm real evaluated vertex frame cache, clear cache, or benchmark Cached Playback."""
    from .playback_cache_live import execute_playback_cache_op, playback_cache_status
    p = operation["parameters"]
    op = p["operation"]
    scene = context.scene
    if op == "STATUS":
        return playback_cache_status()
    fs = int(p["frame_start"]) if p.get("frame_start") is not None else int(scene.frame_start)
    fe = int(p["frame_end"]) if p.get("frame_end") is not None else int(scene.frame_end)
    step = max(1, int(p.get("step", 1)))
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v260_playback_cache_ops", []).append({
            "op": op, "frame_start": fs, "frame_end": fe, "step": step,
        })
        _update_stage(context)
        return {"planned": True, "operation": op, "frame_start": fs, "frame_end": fe, "step": step}
    res = execute_playback_cache_op(scene, op, fs, fe, step=step)
    _update_stage(context)
    return res


from .playback_cache_live import commit_v260_skin_voxel_effects  # noqa: E402,F401
