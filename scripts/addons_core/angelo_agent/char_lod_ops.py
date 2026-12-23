# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Morph-Preserving Character LOD0-LOD3 generator using native meshoptimizer."""

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .char_lod_math import (
    compute_morph_importance,
    simplify_mesh_fallback_numpy,
    transfer_shape_keys_exact_and_bary,
)
from .char_studio_ops import _require_editable_mesh, run_char_skin_reduce
from .cloth_refit_weights import find_body_armature
from .refusal_codes import RefusalError


def _load_native_reduce():
    try:
        import _bpy
        return getattr(_bpy, "_angelo_reduce", None)
    except Exception:
        return None


def _toposort_key_meta(key_meta, ref_name):
    """Topologically sort shape-key metadata by ``relative_key`` dependency, refusing cycles."""
    by_name = {m["name"]: m for m in key_meta}
    state = {}  # 0=unvisited, 1=visiting, 2=done
    ordered = []

    def _visit(name):
        st = state.get(name, 0)
        if st == 2:
            return
        if st == 1:
            raise RefusalError(f"char_lod_chain: cyclic shape-key relative_key dependency involving '{name}'", code="VALIDATION")
        state[name] = 1
        meta = by_name[name]
        rel = meta["relative_key"]
        if rel != ref_name and rel in by_name:
            _visit(rel)
        state[name] = 2
        ordered.append(meta)

    for m in key_meta:
        if state.get(m["name"], 0) == 0:
            _visit(m["name"])
    return ordered


def _extract_local_rest_mesh(obj):
    """Extract local-space rest geometry, corner UVs, material indices, and shape-key deltas."""
    me = obj.data
    nv = len(me.vertices)
    # Read Basis shape key if present, else mesh vertices (always local rest space!).
    sk = getattr(me, "shape_keys", None)
    basis_co = np.empty(nv * 3, dtype=np.float32)
    if sk is not None and len(sk.key_blocks) > 0:
        ref_kb = sk.reference_key or sk.key_blocks[0]
        ref_kb.data.foreach_get("co", basis_co)
    else:
        me.vertices.foreach_get("co", basis_co)
    verts = basis_co.reshape(nv, 3).astype(np.float64)

    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    if nt < 4:
        raise RefusalError(f"char_lod_chain: mesh '{obj.name}' has too few triangles ({nt})", code="VALIDATION")
    v_tris = np.empty(nt * 3, dtype=np.int32)
    l_tris = np.empty(nt * 3, dtype=np.int32)
    mat_idx = np.empty(nt, dtype=np.int32)
    me.loop_triangles.foreach_get("vertices", v_tris)
    me.loop_triangles.foreach_get("loops", l_tris)
    me.loop_triangles.foreach_get("material_index", mat_idx)
    tris = v_tris.reshape(nt, 3)
    lt = l_tris.reshape(nt, 3)

    nrm_l = np.empty(len(me.loops) * 3, dtype=np.float32)
    me.corner_normals.foreach_get("vector", nrm_l)
    corner_nrm = nrm_l.reshape(-1, 3)[lt]

    uv_layer = me.uv_layers.active
    corner_uv = None
    if uv_layer is not None:
        uv_l = np.empty(len(me.loops) * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", uv_l)
        corner_uv = uv_l.reshape(-1, 2)[lt]

    # Collect shape-key metadata & deltas relative to each key's reference key in topological order.
    key_meta = []
    key_deltas = {}
    if sk is not None and len(sk.key_blocks) > 1:
        ref_name = (sk.reference_key or sk.key_blocks[0]).name
        raw_co = {}
        for kb in sk.key_blocks:
            buf = np.empty(nv * 3, dtype=np.float32)
            kb.data.foreach_get("co", buf)
            raw_co[kb.name] = buf.reshape(nv, 3).astype(np.float64)
        for kb in sk.key_blocks:
            if kb.name == ref_name:
                continue
            rel = kb.relative_key.name if getattr(kb, "relative_key", None) is not None else ref_name
            rel_base = raw_co.get(rel, raw_co[ref_name])
            key_deltas[kb.name] = raw_co[kb.name] - rel_base
            key_meta.append({
                "name": kb.name,
                "relative_key": rel,
                "value": float(kb.value),
                "slider_min": float(kb.slider_min),
                "slider_max": float(kb.slider_max),
                "mute": bool(kb.mute),
            })
        key_meta = _toposort_key_meta(key_meta, ref_name)

    return {
        "verts": verts,
        "tris": tris,
        "mat_idx": mat_idx,
        "corner_nrm": corner_nrm,
        "corner_uv": corner_uv,
        "key_meta": key_meta,
        "key_deltas": key_deltas,
        "ref_key_name": (sk.reference_key or sk.key_blocks[0]).name if (sk and len(sk.key_blocks)) else "Basis",
    }


def _reduce_welded_meshopt(reduce_ext, ext, importance, ratio, protect_weight):
    """Run native ``_angelo_reduce`` (meshoptimizer) over welded attributes preserving exact vertex_ids."""
    tris = ext["tris"]
    corners = tris.reshape(-1)
    streams = [
        corners.astype(np.uint32),
        ext["corner_nrm"].reshape(-1, 3).astype(np.float32),
        np.repeat(ext["mat_idx"], 3).astype(np.int32),
    ]
    if ext["corner_uv"] is not None:
        streams.append(ext["corner_uv"].reshape(-1, 2).astype(np.float32))
    remap_bytes, unique = reduce_ext.weld(len(corners), [np.ascontiguousarray(s) for s in streams])
    remap = np.frombuffer(remap_bytes, dtype=np.uint32)
    first = np.empty(unique, dtype=np.int64)
    first[remap[::-1]] = np.arange(len(remap) - 1, -1, -1)

    welded_vids = corners[first].astype(np.int64)
    w_pos = np.ascontiguousarray(ext["verts"][welded_vids], dtype=np.float32)
    w_nrm = np.ascontiguousarray(ext["corner_nrm"].reshape(-1, 3)[first], dtype=np.float32)
    w_uv = None if ext["corner_uv"] is None else np.ascontiguousarray(ext["corner_uv"].reshape(-1, 2)[first], dtype=np.float32)
    w_mat = np.repeat(ext["mat_idx"], 3)[first].astype(np.int32)
    w_imp = np.ascontiguousarray(importance[welded_vids].reshape(-1, 1), dtype=np.float32)

    attr_parts = [w_nrm]
    attr_w = [0.5, 0.5, 0.5]
    if w_uv is not None:
        attr_parts.append(w_uv)
        attr_w.extend([1.0, 1.0])
    if float(protect_weight) > 0.0 and np.any(w_imp > 0.0):
        attr_parts.append(w_imp)
        attr_w.append(float(protect_weight))
    attrs = np.ascontiguousarray(np.concatenate(attr_parts, axis=1), dtype=np.float32)
    weights = np.asarray(attr_w, dtype=np.float32)

    target_indices = max(12, int(round(len(remap) * float(ratio) / 3.0)) * 3)
    out_bytes, _err = reduce_ext.simplify(
        w_pos,
        np.ascontiguousarray(remap, dtype=np.uint32),
        target_indices,
        1.0,
        mode="ATTRIBUTES",
        attributes=attrs,
        weights=weights,
        options=0,
    )
    out_idx = np.frombuffer(out_bytes, dtype=np.uint32).reshape(-1, 3)
    if len(out_idx) < 4:
        return None

    # Compact to active welded vertices while retaining exact mapping to LOD0 vertices!
    used, inv = np.unique(out_idx.ravel(), return_inverse=True)
    lod_tris = inv.reshape(-1, 3).astype(np.int32)
    lod_verts = w_pos[used].astype(np.float64)
    lod_vids = welded_vids[used]
    lod_uv = w_uv[used] if w_uv is not None else None
    lod_nrm = w_nrm[used] if len(w_nrm) else None
    lod_tri_mat = w_mat[out_idx[:, 0]]
    return lod_verts, lod_tris, lod_vids, lod_uv, lod_nrm, lod_tri_mat


def _copy_drivers(src_sk, dst_sk):
    """Clone shape-key drivers from ``src_sk`` onto ``dst_sk`` (preserving expressions, vars, keys & modifiers)."""
    if src_sk is None or dst_sk is None or not src_sk.animation_data or not src_sk.animation_data.drivers:
        return 0, []
    copied = 0
    errors = []
    for src_fc in src_sk.animation_data.drivers:
        dp = src_fc.data_path
        if not dp.startswith('key_blocks["'):
            continue
        try:
            dst_fc = dst_sk.driver_add(dp)
            sd, dd = src_fc.driver, dst_fc.driver
            dd.type = sd.type
            dd.expression = sd.expression
            if hasattr(dd, "use_self"):
                dd.use_self = bool(sd.use_self)
            for sv in sd.variables:
                dv = dd.variables.new()
                dv.name = sv.name
                dv.type = sv.type
                for ti, st in enumerate(sv.targets):
                    if ti < len(dv.targets):
                        dt = dv.targets[ti]
                        if sv.type == "SINGLE_PROP":
                            dt.id_type = st.id_type
                        dt.id = st.id
                        if sv.type != "SINGLE_PROP":
                            dt.bone_target = st.bone_target
                            dt.transform_type = st.transform_type
                            dt.transform_space = st.transform_space
                            if hasattr(dt, "rotation_mode"):
                                dt.rotation_mode = st.rotation_mode
                        dt.data_path = st.data_path
            if len(src_fc.keyframe_points) > 0:
                dst_fc.keyframe_points.clear()
                for kp in src_fc.keyframe_points:
                    nk = dst_fc.keyframe_points.insert(kp.co[0], kp.co[1])
                    nk.interpolation = kp.interpolation
            for sm in src_fc.modifiers:
                dm = dst_fc.modifiers.new(sm.type)
                for prop in sm.bl_rna.properties:
                    pid = prop.identifier
                    if prop.is_readonly or pid in ("rna_type", "type", "active", "is_valid"):
                        continue
                    try:
                        setattr(dm, pid, getattr(sm, pid))
                    except Exception:
                        pass
            copied += 1
        except Exception as exc:
            errors.append(f"{dp}: {exc}")
    return copied, errors


def _build_lod_object(scene, coll, src_obj, lod_name, ext, lod_verts, lod_tris, lod_vids,
                      lod_uv, lod_nrm, lod_tri_mat, *, preserve_shape_keys=True, preserve_drivers=True,
                      armature=None, reduce_skin=True, max_influences=4, view_layer=None, stage=None):
    """Create a complete LOD mesh object with UVs, normals, materials, shape keys, drivers & reduced skin weights."""
    me = bpy.data.meshes.new(f"{lod_name}_Mesh")
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(me)
    me.from_pydata(lod_verts.tolist(), [], lod_tris.tolist())
    me.update()

    for m in src_obj.data.materials:
        me.materials.append(m)
    if lod_tri_mat is not None and len(lod_tri_mat) == len(me.polygons) and len(me.materials) > 0:
        max_m = len(me.materials) - 1
        for pi, poly in enumerate(me.polygons):
            poly.material_index = min(max(0, int(lod_tri_mat[pi])), max_m)
            poly.use_smooth = True
    else:
        for poly in me.polygons:
            poly.use_smooth = True

    loop_v = np.empty(len(me.loops), dtype=np.int32)
    if len(me.loops) > 0:
        me.loops.foreach_get("vertex_index", loop_v)
    if lod_uv is not None and len(me.loops) > 0:
        uv_layer = me.uv_layers.new(name=src_obj.data.uv_layers.active.name if src_obj.data.uv_layers.active else "UVMap")
        uv_layer.data.foreach_set("uv", lod_uv[loop_v].astype(np.float32).ravel())
    if lod_nrm is not None and len(me.loops) > 0:
        ln = lod_nrm[loop_v]
        norms = np.linalg.norm(ln, axis=1, keepdims=True)
        ln = ln / np.maximum(norms, 1e-8)
        try:
            me.normals_split_custom_set(ln.tolist())
        except Exception:
            pass

    lod_obj = bpy.data.objects.new(lod_name, me)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(lod_obj)
    # Set parenting BEFORE matrix_world so parented LODs never suffer double transforms!
    lod_obj.parent = src_obj.parent
    lod_obj.parent_type = src_obj.parent_type
    lod_obj.parent_bone = src_obj.parent_bone
    lod_obj.matrix_parent_inverse = src_obj.matrix_parent_inverse.copy()
    lod_obj.matrix_world = src_obj.matrix_world.copy()
    coll.objects.link(lod_obj)

    # Transfer shape keys in strict topological dependency order.
    sk_stats = {"keys_transferred": 0, "drivers_copied": 0, "driver_errors": []}
    if preserve_shape_keys and ext["key_meta"]:
        rel_order = [m["name"] for m in ext["key_meta"]]
        trans_deltas, t_stats = transfer_shape_keys_exact_and_bary(
            ext["verts"], ext["tris"], lod_verts, lod_tris, lod_vids, ext["key_deltas"],
            relative_order=rel_order,
        )
        basis_kb = lod_obj.shape_key_add(name=ext["ref_key_name"], from_mix=False)
        if stage is not None and hasattr(stage, "track_id") and lod_obj.data.shape_keys is not None:
            stage.track_id(lod_obj.data.shape_keys)
        basis_kb.data.foreach_set("co", np.ascontiguousarray(lod_verts, dtype=np.float32).ravel())
        key_positions = {ext["ref_key_name"]: lod_verts}
        # Pass 1: create all key blocks so relative_key cross-references exist.
        created_kbs = {}
        for meta in ext["key_meta"]:
            created_kbs[meta["name"]] = lod_obj.shape_key_add(name=meta["name"], from_mix=False)
        # Pass 2: populate coordinates in topological order and bind relative_key.
        for meta in ext["key_meta"]:
            kname = meta["name"]
            kb = created_kbs[kname]
            rel_name = meta["relative_key"]
            rel_base = key_positions.get(rel_name, lod_verts)
            pos = rel_base + trans_deltas[kname]
            key_positions[kname] = pos
            kb.data.foreach_set("co", np.ascontiguousarray(pos, dtype=np.float32).ravel())
            if rel_name in lod_obj.data.shape_keys.key_blocks:
                kb.relative_key = lod_obj.data.shape_keys.key_blocks[rel_name]
            kb.slider_min = meta["slider_min"]
            kb.slider_max = meta["slider_max"]
            kb.value = meta["value"]
            kb.mute = meta["mute"]
        drivers_n, driver_errs = _copy_drivers(src_obj.data.shape_keys, lod_obj.data.shape_keys) if preserve_drivers else (0, [])
        sk_stats = {**t_stats, "drivers_copied": drivers_n, "driver_errors": driver_errs}

    # Transfer vertex groups (exact 1:1 from retained LOD0 vertex IDs) + Armature modifier.
    skin_stats = None
    if len(src_obj.vertex_groups) > 0:
        for vg in src_obj.vertex_groups:
            lod_obj.vertex_groups.new(name=vg.name)
        src_verts = src_obj.data.vertices
        per_vg = {vg.index: [] for vg in src_obj.vertex_groups}
        for lvi, src_vi in enumerate(lod_vids.tolist()):
            if 0 <= src_vi < len(src_verts):
                for g in src_verts[src_vi].groups:
                    if g.group in per_vg and g.weight > 1e-6:
                        per_vg[g.group].append((lvi, float(g.weight)))
        for gidx, entries in per_vg.items():
            if entries:
                dst_vg = lod_obj.vertex_groups[gidx]
                for lvi, w in entries:
                    dst_vg.add([lvi], w, "REPLACE")

    if armature is not None:
        mod = lod_obj.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = armature
        if reduce_skin and len(lod_obj.vertex_groups) > 0:
            try:
                skin_stats = run_char_skin_reduce(
                    lod_obj,
                    {"max_influences": int(max_influences), "pose_samples": 6, "only_over_limit": True},
                    armature=armature, scene=scene, view_layer=view_layer, stage=stage,
                )
            except RefusalError:
                skin_stats = None

    lod_obj["angelo_char_lod_source"] = src_obj.name
    return lod_obj, sk_stats, skin_stats


def apply_char_lod_chain(context, obj, operation):
    """Staged / live kernel for ``char_lod_chain``."""
    _mesh(context, obj, readonly=True)
    _require_editable_mesh(obj, "char_lod_chain")
    p = operation["parameters"]
    scene = context.scene
    vlay = getattr(context, "view_layer", None) or bpy.context.view_layer

    arm_ref = p.get("armature")
    arm = (context.resolve(arm_ref) if (arm_ref and hasattr(context, "resolve")) else None) or find_body_armature(obj)
    ext = _extract_local_rest_mesh(obj)
    importance = compute_morph_importance(ext["verts"], ext["key_deltas"])
    reduce_ext = _load_native_reduce()

    is_staged = hasattr(context, "track_id")
    target_coll_name = (p.get("collection_name") or f"{obj.name[:48]}_LODs").strip()
    if is_staged:
        # Strict preview isolation: NEVER look up or mutate a live scene collection during staging!
        coll = bpy.data.collections.new(f"__Angelo_StageLOD_{target_coll_name[:40]}")
        context.track_id(coll)
        scene.collection.children.link(coll)
    else:
        coll = scene.collection.children.get(target_coll_name) or bpy.data.collections.get(target_coll_name)
        if coll is None:
            coll = bpy.data.collections.new(target_coll_name)
        if coll.name not in scene.collection.children:
            scene.collection.children.link(coll)
    prefix = (p.get("lod_prefix") or obj.name[:40]).strip()
    protect_w = float(p.get("protect_morph_weight", 2.0))
    ratios = [float(r) for r in p.get("ratios", [0.55, 0.28, 0.14])]

    # Pre-compute per-vertex UVs & material indices for NumPy fallback preservation.
    v_uv_avg = None
    if ext["corner_uv"] is not None:
        nv = len(ext["verts"])
        v_uv_sum = np.zeros((nv, 2), dtype=np.float64)
        v_uv_cnt = np.zeros(nv, dtype=np.float64)
        np.add.at(v_uv_sum, ext["tris"].ravel(), ext["corner_uv"].reshape(-1, 2))
        np.add.at(v_uv_cnt, ext["tris"].ravel(), 1.0)
        v_uv_avg = (v_uv_sum / np.maximum(v_uv_cnt[:, None], 1.0)).astype(np.float32)
    v_mat_mode = np.zeros(len(ext["verts"]), dtype=np.int32)
    v_mat_mode[ext["tris"].ravel()] = np.repeat(ext["mat_idx"], 3)

    lods_report = []
    created_objs = []
    for idx, ratio in enumerate(ratios, start=1):
        lod_name = f"{prefix}_LOD{idx}"
        res_opt = None
        if reduce_ext is not None:
            res_opt = _reduce_welded_meshopt(reduce_ext, ext, importance, ratio, protect_w)
        if res_opt is not None:
            lv, lt, lvids, luv, lnrm, lmat = res_opt
            backend = "meshoptimizer"
        else:
            lv, lt, lvids = simplify_mesh_fallback_numpy(ext["verts"], ext["tris"], ratio, importance=importance)
            luv = v_uv_avg[lvids] if v_uv_avg is not None else None
            lnrm = None
            lmat = v_mat_mode[lvids[lt[:, 0]]] if len(lt) > 0 else None
            backend = "numpy_cluster_fallback"

        lod_obj, sk_stats, skin_stats = _build_lod_object(
            scene, coll, obj, lod_name, ext, lv, lt, lvids, luv, lnrm, lmat,
            preserve_shape_keys=bool(p.get("preserve_shape_keys", True)),
            preserve_drivers=bool(p.get("preserve_drivers", True)),
            armature=arm,
            reduce_skin=bool(p.get("reduce_skin_weights", True)),
            max_influences=int(p.get("max_bone_influences", 4)),
            view_layer=vlay,
            stage=context if is_staged else None,
        )
        created_objs.append(lod_obj)
        lods_report.append({
            "lod_level": idx,
            "object": lod_obj.name,
            "target_ratio": ratio,
            "triangles": int(len(lt)),
            "vertices": int(len(lv)),
            "actual_ratio": round(len(lt) / max(len(ext["tris"]), 1), 4),
            "backend": backend,
            "shape_keys": sk_stats,
            "skin_max_influences": int(p.get("max_bone_influences", 4)) if skin_stats else None,
        })

    if is_staged and hasattr(context, "extras"):
        context.extras.setdefault("v330_character_commits", []).append({
            "kind": "char_lod_chain",
            "target_collection": target_coll_name,
            "stage_coll_uid": int(coll.session_uid),
            "object_uids": [int(o.session_uid) for o in created_objs],
            "objects": [o.name for o in created_objs],
        })
    _update_stage(context)
    return _readback(obj, operation, char_lod_chain={
        "source_object": obj.name,
        "source_triangles": int(len(ext["tris"])),
        "collection": target_coll_name,
        "lods": lods_report,
    })
