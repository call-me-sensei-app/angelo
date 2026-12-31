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


def bind_geodesic_voxel_weights(mesh_obj, arm_obj, voxel_res=24, falloff=4.0, max_influences=4,
                                add_modifier=True, bind_mode="GEODESIC_VOXEL", compute_backend="AUTO"):
    """Bind skin weights via native C++/GPU voxelization + geodesic diffusion (zero Python ray loops)."""
    deform_bones = [b for b in arm_obj.data.bones if b.use_deform]
    if not deform_bones:
        raise RefusalError("skin_voxel_bind: armature has no deform bones", code="VALIDATION")
    mesh = mesh_obj.data
    n_verts = len(mesh.vertices)
    if n_verts == 0:
        return {"bound_bones": 0, "vertices": 0}
    if abs(mesh_obj.matrix_world.determinant()) < 1e-12:
        raise RefusalError("skin_voxel_bind: target mesh has singular (zero-scale) transform", code="VALIDATION")

    arm_to_mesh = mesh_obj.matrix_world.inverted() @ arm_obj.matrix_world
    bone_segs = [(b.name, arm_to_mesh @ b.head_local, arm_to_mesh @ b.tail_local) for b in deform_bones]
    n_bones = len(bone_segs)

    # Fast native path: zero BMesh/BVHTree/Python-raycast waste!
    v_co = np.empty(n_verts * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", v_co)
    v_co = v_co.reshape(n_verts, 3)
    mesh.calc_loop_triangles()
    n_tris = len(mesh.loop_triangles)
    raw_w, n_vox, backend = None, 0, "PYTHON"
    mn_arr = v_co.min(axis=0)
    mx_arr = v_co.max(axis=0)
    max_s = max(0.02, float(np.max(mx_arr - mn_arr)))
    g_res = max(8, min(96, int(voxel_res)))
    pad = max_s / max(4.0, float(g_res))
    dmin = mn_arr - pad
    step = (max_s + 2.0 * pad) / float(g_res)

    if n_tris > 0:
        tris = np.empty(n_tris * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        b_heads = np.array([[h.x, h.y, h.z] for _, h, _ in bone_segs], dtype=np.float32)
        b_tails = np.array([[t.x, t.y, t.z] for _, _, t in bone_segs], dtype=np.float32)
        from .gpu_sim_v31_bridge import run_voxelize_and_geodesic_native
        nat = run_voxelize_and_geodesic_native(
            v_co, tris.reshape(n_tris, 3), b_heads, b_tails, v_co,
            (float(dmin[0]), float(dmin[1]), float(dmin[2])), step, g_res,
            falloff=float(falloff), bind_mode=bind_mode, backend=compute_backend,
        )
        if nat is not None and np.all(nat[0].sum(axis=1) > 1e-6):
            raw_w, n_vox, backend = nat[0], int(nat[1]), str(nat[2])

    dists_vb = None
    if raw_w is None:
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bvh = BVHTree.FromBMesh(bm)
        mesh_adj = [[] for _ in range(n_verts)]
        for e in bm.edges:
            i, j = e.verts[0].index, e.verts[1].index
            el = (e.verts[0].co - e.verts[1].co).length
            mesh_adj[i].append((j, el))
            mesh_adj[j].append((i, el))
        kdt = KDTree(n_verts)
        for idx, v in enumerate(bm.verts):
            kdt.insert(v.co, idx)
        kdt.balance()
        dists_vb = np.full((n_verts, n_bones), 1e6, dtype=np.float32)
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
                _co, near_v, d0 = kdt.find(mid)
                v_dist[near_v] = d0
                heapq.heappush(mesh_seed_d, (d0, near_v))
            _dijkstra(mesh_adj, v_dist, mesh_seed_d)
            dists_vb[:, b_idx] = v_dist.astype(np.float32)
        bm.free()
        raw_w = np.exp(-float(falloff) * (dists_vb / scale_norm)).astype(np.float32)
        raw_w[dists_vb > 1e5] = 0.0

    k_max, all_vids = max(1, min(n_bones, int(max_influences))), list(range(n_verts))
    vgroups = []
    for bname, _ha, _hb in bone_segs:
        vg = mesh_obj.vertex_groups.get(bname) or mesh_obj.vertex_groups.new(name=bname)
        vg.remove(all_vids)
        vgroups.append(vg)

    # Vectorized top-K pruning + normalization before writing vertex groups.
    if k_max < n_bones:
        part_idx = np.argpartition(raw_w, -k_max, axis=1)[:, -k_max:]
        top_vals = np.take_along_axis(raw_w, part_idx, axis=1)
    else:
        part_idx = np.broadcast_to(np.arange(n_bones, dtype=np.int32), (n_verts, n_bones))
        top_vals = raw_w
    row_sum = top_vals.sum(axis=1)
    for vid in range(n_verts):
        s = float(row_sum[vid])
        if s <= 1e-12:
            bi = int(np.argmin(dists_vb[vid])) if dists_vb is not None else 0
            vgroups[bi].add([vid], 1.0, "REPLACE")
        else:
            inv_s = 1.0 / s
            for bi, wv in zip(part_idx[vid], top_vals[vid]):
                w = float(wv) * inv_s
                if w > 1e-5:
                    vgroups[int(bi)].add([vid], w, "REPLACE")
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
        bind_mode=str(p.get("bind_mode") or "GEODESIC_VOXEL"),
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
    if isinstance(raw, str):
        text = raw
        if raw.startswith("Z1:"):
            try:
                import base64, zlib
                text = zlib.decompress(base64.b64decode(raw[3:].encode("ascii"))).decode("utf-8")
            except Exception:
                text = ""
        if text.startswith("{"):
            try:
                d = json.loads(text)
                if isinstance(d.get("layers"), list):
                    return d
            except ValueError:
                pass
    return {"version": 1, "base_weights": {}, "layers": []}


def _save_skin_layers(obj, data):
    raw_json = json.dumps(data, separators=(",", ":"))
    if len(raw_json) > 1024:
        import base64, zlib
        stored = "Z1:" + base64.b64encode(zlib.compress(raw_json.encode("utf-8"), 6)).decode("ascii")
    else:
        stored = raw_json
    obj[SKIN_LAYERS_PROP] = stored
    if obj.data is not None:
        obj.data[SKIN_LAYERS_PROP] = stored
    return stored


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
        zero_ids = np.flatnonzero(col <= 1e-5)
        if len(zero_ids) > 0:
            vg.remove(zero_ids.tolist())
        nz_ids = np.flatnonzero(col > 1e-5)
        for vid in nz_ids.tolist():
            vg.add([vid], float(col[vid]), "REPLACE")
    return len(bones_list)


def apply_skin_weight_layer(context, obj, operation):
    """Manage non-destructive skin weight layers, L/R symmetry mirror, baking, and Robust Weight Transfer."""
    p = operation["parameters"]
    op = p["operation"]
    if op == "TRANSFER":
        from .cloth_body_eval import find_body_armature
        from .weight_inpaint_blender import run_weight_transfer_blender
        from .weight_inpaint_spec import (
            MAX_INPAINT_SOURCE_VERTS,
            MAX_INPAINT_VERTS,
            normalize_transfer_options,
        )

        _mesh(context, obj, max_vertices=MAX_INPAINT_VERTS)
        src = _resolve_obj(context, context.scene, p.get("source_object"))
        if src is None or src.type != "MESH":
            raise RefusalError("skin_weight_layer TRANSFER: source_object not found or not a mesh", code="VALIDATION")
        if len(src.data.vertices) > MAX_INPAINT_SOURCE_VERTS:
            raise RefusalError(f"skin_weight_layer TRANSFER: source exceeds {MAX_INPAINT_SOURCE_VERTS} vertices", code="LIMIT_EXCEEDED")
        arm = _resolve_obj(context, context.scene, p.get("armature")) if p.get("armature") else find_body_armature(src)
        if p.get("armature") and (arm is None or arm.type != "ARMATURE"):
            raise RefusalError("skin_weight_layer TRANSFER: armature must resolve to an ARMATURE object", code="VALIDATION")
        try:
            opts = normalize_transfer_options(
                inpaint_mode=p.get("inpaint_mode", "POINT"),
                anatomy_guard=p.get("anatomy_guard", "AUTO"),
                max_distance=p.get("max_distance"),
                max_normal_angle=p.get("max_normal_angle", 60.0),
                transfer_mask=p.get("transfer_mask") or "",
                invert_transfer_mask=p.get("invert_transfer_mask", False),
                inpaint_mask=p.get("inpaint_mask") or "",
                invert_inpaint_mask=p.get("invert_inpaint_mask", False),
                inpaint_threshold=p.get("inpaint_threshold", 0.5),
                smooth_strength=p.get("smooth_strength", 0.25),
                max_influences=p.get("max_influences", 4),
                preserve_rigid_islands=p.get("preserve_rigid_islands", True),
                bind_armature=p.get("bind_armature", "AUTO"),
            )
            res = run_weight_transfer_blender(src, [obj], armature_obj=arm, options=opts)
        except OverflowError as err:
            raise RefusalError(f"skin_weight_layer TRANSFER: {err}", code="LIMIT_EXCEEDED") from err
        except (ValueError, RuntimeError) as err:
            raise RefusalError(f"skin_weight_layer TRANSFER: {err}", code="VALIDATION") from err
        # Staged modifier + vertex_groups commit in program_commit.py syncs Armature binding & vertex groups atomically.
        _update_stage(context)
        return _readback(obj, operation, weight_transfer=res)
    _mesh(context, obj)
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

    stored_raw = _save_skin_layers(obj, data)
    baked_bones = _bake_skin_layers_to_mesh(obj, data)
    if hasattr(context, "extras") and operation.get("target"):
        context.extras.setdefault("v260_skin_layer_targets", []).append((operation["target"], SKIN_LAYERS_PROP, stored_raw))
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
