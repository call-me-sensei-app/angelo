# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Morph-Preserving Character LOD0-LOD3 generator with expression welding & painted-line protection."""

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .char_lod_math import (
    build_fallback_payload, build_line_vertex_lock, compute_morph_importance,
    compute_painted_line_importance, transfer_shape_keys_exact_and_bary, weld_lod_payload,
)
from .char_lod_spec import toposort_key_meta
from .char_studio_ops import _require_editable_mesh, run_char_skin_reduce
from .cloth_refit_weights import find_body_armature
from .refusal_codes import RefusalError

_OUTLINE_TOKENS = ("outline", "line", "ink", "hull")
_LINE_VG_TOKENS = ("line", "ink", "outline", "crease")


def _load_native_reduce():
    try:
        import _bpy
        return getattr(_bpy, "_angelo_reduce", None)
    except Exception:
        return None


def _extract_base_color_image_rgba(obj, max_side=512):
    """Read downsampled ``(H, W, 4)`` float32 RGBA from the first material's Base Color texture, or None."""
    for mat in obj.data.materials:
        if mat is None or not getattr(mat, "use_nodes", False) or mat.node_tree is None:
            continue
        nodes = mat.node_tree.nodes
        queue = [
            (s.links[0].from_node, 0) for nd in nodes if nd.type in ("BSDF_PRINCIPLED", "BSDF_DIFFUSE", "BSDF_TOON", "EMISSION")
            for sn in ("Base Color", "Color") if (s := nd.inputs.get(sn)) is not None and s.is_linked
        ]
        seen, img = set(), None
        while queue and img is None:
            nd, depth = queue.pop(0)
            if nd in seen or depth > 3:
                continue
            seen.add(nd)
            if nd.type == "TEX_IMAGE" and nd.image and min(nd.image.size) >= 2:
                img = nd.image
            else:
                queue.extend((inp.links[0].from_node, depth + 1) for inp in nd.inputs if inp.is_linked)
        img = img or next((nd.image for nd in nodes if nd.type == "TEX_IMAGE" and nd.image and min(nd.image.size) >= 2), None)
        if img is not None:
            w, h = int(img.size[0]), int(img.size[1])
            buf = np.empty(w * h * 4, dtype=np.float32)
            try:
                img.pixels.foreach_get(buf)
                step = max(1, int(max(w, h) // max_side))
                return np.ascontiguousarray(buf.reshape(h, w, 4)[::step, ::step, :])
            except Exception:
                continue
    return None


def _extract_local_rest_mesh(obj, *, line_weight_group=None, min_tris=4):
    """Extract local rest geometry, ALL UVs, ALL color attributes, weights, creases, textures & shape keys."""
    me, nv = obj.data, len(obj.data.vertices)
    sk = getattr(me, "shape_keys", None)
    basis_co = np.empty(nv * 3, dtype=np.float32)
    (sk.reference_key or sk.key_blocks[0]).data.foreach_get("co", basis_co) if (sk and len(sk.key_blocks)) else me.vertices.foreach_get("co", basis_co)
    verts = basis_co.reshape(nv, 3).astype(np.float64)

    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    if nt < min_tris:
        raise RefusalError(f"char_lod_chain: mesh '{obj.name}' has too few triangles ({nt})", code="VALIDATION")
    v_tris, l_tris, mat_idx = np.empty(nt * 3, np.int32), np.empty(nt * 3, np.int32), np.empty(nt, np.int32)
    me.loop_triangles.foreach_get("vertices", v_tris); me.loop_triangles.foreach_get("loops", l_tris); me.loop_triangles.foreach_get("material_index", mat_idx)
    tris, lt = v_tris.reshape(nt, 3), l_tris.reshape(nt, 3)

    nrm_l = np.empty(len(me.loops) * 3, dtype=np.float32)
    me.corner_normals.foreach_get("vector", nrm_l)
    corner_nrm = nrm_l.reshape(-1, 3)[lt]

    active_uv = me.uv_layers.active.name if me.uv_layers.active is not None else None
    uv_layers = []
    for uvl in me.uv_layers:
        buf = np.empty(len(me.loops) * 2, dtype=np.float32)
        uvl.data.foreach_get("uv", buf)
        uv_layers.append({
            "name": uvl.name, "corner_uv": buf.reshape(-1, 2)[lt], "is_active": (uvl.name == active_uv),
            "is_active_render": bool(getattr(uvl, "active_render", uvl.name == active_uv)),
        })
    active_corner_uv = next((u["corner_uv"] for u in uv_layers if u["is_active"]), uv_layers[0]["corner_uv"] if uv_layers else None)

    point_colors, corner_colors, col_attrs = [], [], getattr(me, "color_attributes", ())
    for ca in col_attrs:
        dom, dtype = str(ca.domain), str(ca.data_type)
        if dom in ("POINT", "CORNER"):
            buf = np.empty((nv if dom == "POINT" else len(me.loops)) * 4, dtype=np.float32)
            ca.data.foreach_get("color", buf)
            if dom == "POINT":
                point_colors.append({"name": ca.name, "data_type": dtype, "point_rgba": buf.reshape(nv, 4)})
            else:
                corner_colors.append({"name": ca.name, "data_type": dtype, "corner_rgba": buf.reshape(-1, 4)[lt]})

    vert_weights = [[] for _ in range(nv)]
    line_vg_idx = obj.vertex_groups[line_weight_group].index if (line_weight_group and line_weight_group in obj.vertex_groups) else next(
        (vg.index for vg in obj.vertex_groups if any(tok in vg.name.lower() for tok in _LINE_VG_TOKENS)), None,
    )
    line_group_w = np.zeros(nv, dtype=np.float32) if line_vg_idx is not None else None
    for vi, v in enumerate(me.vertices) if len(obj.vertex_groups) > 0 else ():
        row = [(int(g.group), float(g.weight)) for g in v.groups if g.weight > 1e-6]
        vert_weights[vi] = row
        if line_vg_idx is not None:
            for gidx, gw in row:
                if gidx == line_vg_idx:
                    line_group_w[vi] = gw

    crease_edges = sharp_edges = None
    if (ne := len(me.edges)) > 0:
        ev = np.empty(ne * 2, dtype=np.int32); me.edges.foreach_get("vertices", ev); ev2 = ev.reshape(ne, 2)
        if (ca_e := me.attributes.get("crease_edge")) is not None and len(ca_e.data) == ne:
            cw = np.empty(ne, dtype=np.float32); ca_e.data.foreach_get("value", cw)
            if np.any(cw > 1e-4):
                crease_edges = np.column_stack([ev2[cw > 1e-4], cw[cw > 1e-4]])
        if (sa_e := me.attributes.get("sharp_edge")) is not None and len(sa_e.data) == ne:
            sb = np.empty(ne, dtype=bool); sa_e.data.foreach_get("value", sb)
            sharp_edges = ev2[sb] if np.any(sb) else None

    key_meta, key_deltas = [], {}
    if sk is not None and len(sk.key_blocks) > 1:
        ref_name = (sk.reference_key or sk.key_blocks[0]).name
        raw_co = {}
        for kb in sk.key_blocks:
            buf = np.empty(nv * 3, dtype=np.float32); kb.data.foreach_get("co", buf)
            raw_co[kb.name] = buf.reshape(nv, 3).astype(np.float64)
        for kb in sk.key_blocks:
            if kb.name != ref_name:
                rel = kb.relative_key.name if getattr(kb, "relative_key", None) is not None else ref_name
                key_deltas[kb.name] = raw_co[kb.name] - raw_co.get(rel, raw_co[ref_name])
                key_meta.append({"name": kb.name, "relative_key": rel, "value": float(kb.value),
                                 "slider_min": float(kb.slider_min), "slider_max": float(kb.slider_max), "mute": bool(kb.mute)})
        try:
            key_meta = toposort_key_meta(key_meta, ref_name)
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc

    return {
        "verts": verts, "tris": tris, "mat_idx": mat_idx, "corner_nrm": corner_nrm, "corner_uv": active_corner_uv,
        "uv_layers": uv_layers, "point_colors": point_colors, "corner_colors": corner_colors,
        "active_color_name": getattr(col_attrs, "active_color_name", ""),
        "default_color_name": getattr(col_attrs, "default_color_name", ""),
        "vert_weights": vert_weights, "line_group_weights": line_group_w, "crease_edges": crease_edges,
        "sharp_edges": sharp_edges, "base_image_rgba": _extract_base_color_image_rgba(obj),
        "key_meta": key_meta, "key_deltas": key_deltas,
        "ref_key_name": (sk.reference_key or sk.key_blocks[0]).name if (sk and len(sk.key_blocks)) else "Basis",
    }


def _reduce_welded_meshopt(reduce_ext, ext, morph_imp, ratio, protect_weight, *, line_imp=None, protect_lines=True):
    """Run native ``_angelo_reduce`` (meshoptimizer) keeping ALL UVs, corner colors & painted-line locks."""
    corners, nv = ext["tris"].reshape(-1), len(ext["verts"])
    flat_nrm, flat_mat = ext["corner_nrm"].reshape(-1, 3).astype(np.float32), np.repeat(ext["mat_idx"], 3).astype(np.int32)
    uv_streams = [u["corner_uv"].reshape(-1, 2).astype(np.float32) for u in ext["uv_layers"]]
    cc_streams = [c["corner_rgba"].reshape(-1, 4).astype(np.float32) for c in ext["corner_colors"]]
    # Try full attribute weld first; if flat normals / unwelded UVs split nearly every corner, relax weld streams.
    tiers = [
        ([corners.astype(np.uint32), flat_nrm, flat_mat] + uv_streams + cc_streams)[:16],
        ([corners.astype(np.uint32), flat_mat] + uv_streams)[:16],
        [corners.astype(np.uint32)],
    ]
    best = None
    target_indices = max(12, int(round(len(corners) * float(ratio) / 3.0)) * 3)
    target_tris = target_indices // 3
    for tier_i, streams in enumerate(tiers):
        remap_bytes, unique = reduce_ext.weld(len(corners), [np.ascontiguousarray(s) for s in streams])
        if tier_i < len(tiers) - 1 and unique > int(1.85 * nv) and float(ratio) < 0.90:
            continue
        remap = np.frombuffer(remap_bytes, dtype=np.uint32)
        first = np.empty(unique, dtype=np.int64)
        first[remap[::-1]] = np.arange(len(remap) - 1, -1, -1)
        welded_vids = corners[first].astype(np.int64)
        w_pos = np.ascontiguousarray(ext["verts"][welded_vids], dtype=np.float32)
        w_nrm = np.ascontiguousarray(flat_nrm[first], dtype=np.float32)
        if tier_i > 0:
            ns = np.zeros((unique, 3), dtype=np.float64); np.add.at(ns, remap, flat_nrm)
            w_nrm = (ns / np.maximum(np.linalg.norm(ns, axis=1, keepdims=True), 1e-8)).astype(np.float32)
        w_mat = flat_mat[first]
        w_uvs = [np.ascontiguousarray(s[first], dtype=np.float32) for s in uv_streams]
        w_cc = [np.ascontiguousarray(s[first], dtype=np.float32) for s in cc_streams]
        active_uv_i = next((i for i, u in enumerate(ext["uv_layers"]) if u["is_active"]), 0 if w_uvs else -1)
        attr_parts, attr_w = [w_nrm], [0.5, 0.5, 0.5]
        if active_uv_i >= 0: attr_parts.append(w_uvs[active_uv_i]); attr_w.extend([1.0, 1.0])
        w_mimp = np.ascontiguousarray(morph_imp[welded_vids].reshape(-1, 1), dtype=np.float32)
        if float(protect_weight) > 0.0 and np.any(w_mimp > 0.0): attr_parts.append(w_mimp); attr_w.append(float(protect_weight))
        w_lock = None
        if protect_lines and line_imp is not None and np.any(line_imp > 0.0):
            w_limp = np.ascontiguousarray(line_imp[welded_vids].reshape(-1, 1), dtype=np.float32)
            if np.any(w_limp > 0.0):
                attr_parts.append(w_limp); attr_w.append(max(3.5, float(protect_weight) * 1.5))
                w_lock = build_line_vertex_lock(w_limp.ravel(), ratio)
        attrs = np.ascontiguousarray(np.concatenate(attr_parts, axis=1), dtype=np.float32)
        kw = {"mode": "ATTRIBUTES", "attributes": attrs, "weights": np.asarray(attr_w, np.float32), "options": 0}
        if w_lock is not None: kw["lock"] = w_lock
        out_bytes, _err = reduce_ext.simplify(w_pos, np.ascontiguousarray(remap, np.uint32), target_indices, 1.0, **kw)
        out_idx = np.frombuffer(out_bytes, dtype=np.uint32).reshape(-1, 3)
        if len(out_idx) < 4: continue
        used, inv = np.unique(out_idx.ravel(), return_inverse=True)
        cand = {
            "verts": w_pos[used].astype(np.float64), "tris": inv.reshape(-1, 3).astype(np.int32), "vids": welded_vids[used],
            "corner_nrm": w_nrm[out_idx], "tri_mat": w_mat[out_idx[:, 0]],
            "uv_layers": [{**u, "corner_uv": w_uvs[i][out_idx]} for i, u in enumerate(ext["uv_layers"])],
            "corner_colors": [{**c, "corner_rgba": w_cc[i][out_idx]} for i, c in enumerate(ext["corner_colors"])],
            "locked_verts": int(np.count_nonzero(w_lock)) if w_lock is not None else 0,
        }
        if best is None or len(cand["tris"]) < len(best["tris"]): best = cand
        if len(out_idx) <= max(target_tris + 12, int(len(ext["tris"]) * min(0.95, float(ratio) * 1.45))): break
    return best


def _copy_rna_props(src, dst, skip):
    for p in src.bl_rna.properties:
        if not p.is_readonly and p.identifier not in skip:
            try:
                setattr(dst, p.identifier, getattr(src, p.identifier))
            except Exception:
                pass


def _copy_drivers(src_sk, dst_sk, id_remap=None):
    """Clone shape-key drivers from ``src_sk`` onto ``dst_sk``, optionally remapping target IDs."""
    if not (src_sk and dst_sk and src_sk.animation_data and src_sk.animation_data.drivers):
        return 0, []
    copied, errors, remap = 0, [], (id_remap or {})
    for src_fc in src_sk.animation_data.drivers:
        if not src_fc.data_path.startswith('key_blocks["'):
            continue
        try:
            dst_fc = dst_sk.driver_add(src_fc.data_path)
            sd, dd = src_fc.driver, dst_fc.driver
            dd.type, dd.expression = sd.type, sd.expression
            if hasattr(dd, "use_self"):
                dd.use_self = bool(sd.use_self)
            for sv in sd.variables:
                dv = dd.variables.new(); dv.name, dv.type = sv.name, sv.type
                for ti, st in enumerate(sv.targets[:len(dv.targets)]):
                    dt = dv.targets[ti]
                    if sv.type == "SINGLE_PROP":
                        dt.id_type = st.id_type
                    dt.id = remap.get(st.id, st.id); dt.data_path = st.data_path
                    if sv.type != "SINGLE_PROP":
                        dt.bone_target, dt.transform_type, dt.transform_space = st.bone_target, st.transform_type, st.transform_space
                        if hasattr(dt, "rotation_mode"):
                            dt.rotation_mode = st.rotation_mode
            if len(src_fc.keyframe_points) > 0:
                dst_fc.keyframe_points.clear()
                for kp in src_fc.keyframe_points:
                    dst_fc.keyframe_points.insert(kp.co[0], kp.co[1]).interpolation = kp.interpolation
            for sm in src_fc.modifiers:
                _copy_rna_props(sm, dst_fc.modifiers.new(sm.type), ("rna_type", "type", "active", "is_valid"))
            copied += 1
        except Exception as exc:
            errors.append(f"{src_fc.data_path}: {exc}")
    return copied, errors


def is_outline_modifier(mod):
    """Return True if ``mod`` is an outline shell modifier (flipped Solidify, Line Art, or outline GN)."""
    low = mod.name.lower()
    if mod.type == "SOLIDIFY":
        return bool(getattr(mod, "use_flip_normals", False)) or int(getattr(mod, "material_offset", 0)) != 0 or any(t in low for t in _OUTLINE_TOKENS)
    return mod.type == "LINEART" or (mod.type == "NODES" and any(t in low for t in _OUTLINE_TOKENS))


def copy_outline_modifiers(src_obj, dst_obj):
    """Copy outline shell modifiers from ``src_obj`` onto ``dst_obj``, preserving writable RNA settings."""
    copied = []
    for sm in src_obj.modifiers:
        if not is_outline_modifier(sm):
            continue
        try:
            dm = dst_obj.modifiers.new(name=sm.name, type=sm.type)
        except Exception:
            continue
        _copy_rna_props(sm, dm, ("rna_type", "type", "name", "is_active", "is_override_data"))
        copied.append(dm.name)
    return copied


def _build_lod_object(
    scene, coll, src_obj, lod_name, ext, payload, *, weld_expressions=True, preserve_outlines=True,
    preserve_shape_keys=True, preserve_drivers=True, reset_shape_key_values=False, driver_id_remap=None,
    armature=None, reduce_skin=True, max_influences=4, view_layer=None, stage=None,
):
    """Create a welded LOD mesh with ALL UVs, ALL color attributes, split normals, outlines, keys & skin."""
    p = weld_lod_payload(ext, payload) if weld_expressions else {**payload, "welded_count": 0}
    lv, lt, lvids, cnrm = p["verts"], p["tris"], p["vids"], p["corner_nrm"]
    uvs, ccols, tmat, welded_count = p["uv_layers"], p["corner_colors"], p["tri_mat"], int(p["welded_count"])

    me = bpy.data.meshes.new(f"{lod_name}_Mesh")
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(me)
    me.from_pydata(lv.tolist(), [], lt.tolist()); me.update()
    for m in src_obj.data.materials:
        me.materials.append(m)
    if len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), dtype=bool))
        if tmat is not None and len(tmat) == len(me.polygons) and len(me.materials) > 0:
            me.polygons.foreach_set("material_index", np.clip(tmat, 0, len(me.materials) - 1).astype(np.int32))

    exact_loops = (len(me.loops) == len(lt) * 3 and len(me.loops) > 0)
    for u in uvs:
        uvl = me.uv_layers.new(name=u["name"])
        if exact_loops:
            uvl.data.foreach_set("uv", np.ascontiguousarray(u["corner_uv"], dtype=np.float32).ravel())
        if u.get("is_active"):
            me.uv_layers.active = uvl
        if u.get("is_active_render") and hasattr(uvl, "active_render"):
            uvl.active_render = True
    if cnrm is not None and exact_loops:
        ln = np.ascontiguousarray(cnrm.reshape(-1, 3), dtype=np.float32)
        ln /= np.maximum(np.linalg.norm(ln, axis=1, keepdims=True), 1e-8)
        try:
            me.normals_split_custom_set(ln.tolist())
        except Exception:
            pass

    color_names = []
    for pc in ext["point_colors"]:
        ca = me.color_attributes.new(name=pc["name"], type=pc["data_type"], domain="POINT")
        vv = (lvids >= 0) & (lvids < len(pc["point_rgba"]))
        vals = np.where(vv[:, None], pc["point_rgba"][np.where(vv, lvids, 0)], 0.0).astype(np.float32)
        ca.data.foreach_set("color", vals.ravel()); color_names.append(ca.name)
    for cc in ccols:
        ca = me.color_attributes.new(name=cc["name"], type=cc["data_type"], domain="CORNER")
        if exact_loops:
            ca.data.foreach_set("color", np.ascontiguousarray(cc["corner_rgba"], dtype=np.float32).ravel())
        color_names.append(ca.name)
    for attr_p in ("active_color_name", "default_color_name"):
        if ext.get(attr_p) and ext[attr_p] in me.color_attributes:
            setattr(me.color_attributes, attr_p, ext[attr_p])

    lod_obj = bpy.data.objects.new(lod_name, me)
    if stage is not None and hasattr(stage, "track_id"):
        stage.track_id(lod_obj)
    lod_obj.parent, lod_obj.parent_type, lod_obj.parent_bone = src_obj.parent, src_obj.parent_type, src_obj.parent_bone
    lod_obj.matrix_parent_inverse, lod_obj.matrix_world = src_obj.matrix_parent_inverse.copy(), src_obj.matrix_world.copy()
    coll.objects.link(lod_obj)

    sk_stats = {"keys_transferred": 0, "drivers_copied": 0, "driver_errors": []}
    if preserve_shape_keys and ext["key_meta"]:
        trans_deltas, t_stats = transfer_shape_keys_exact_and_bary(
            ext["verts"], ext["tris"], lv, lt, lvids, ext["key_deltas"], relative_order=[m["name"] for m in ext["key_meta"]],
        )
        basis_kb = lod_obj.shape_key_add(name=ext["ref_key_name"], from_mix=False); basis_kb.value = 0.0
        if stage is not None and hasattr(stage, "track_id") and lod_obj.data.shape_keys is not None:
            stage.track_id(lod_obj.data.shape_keys)
        basis_kb.data.foreach_set("co", np.ascontiguousarray(lv, dtype=np.float32).ravel())
        key_pos = {ext["ref_key_name"]: lv}
        created_kbs = {m["name"]: lod_obj.shape_key_add(name=m["name"], from_mix=False) for m in ext["key_meta"]}
        for meta in ext["key_meta"]:
            kname, rel_name = meta["name"], meta["relative_key"]
            kb, pos = created_kbs[kname], key_pos.get(rel_name, lv) + trans_deltas[kname]
            key_pos[kname] = pos
            kb.data.foreach_set("co", np.ascontiguousarray(pos, dtype=np.float32).ravel())
            if rel_name in lod_obj.data.shape_keys.key_blocks:
                kb.relative_key = lod_obj.data.shape_keys.key_blocks[rel_name]
            kb.slider_min, kb.slider_max, kb.mute = meta["slider_min"], meta["slider_max"], meta["mute"]
            kb.value = 0.0 if reset_shape_key_values else meta["value"]
        dn, derrs = _copy_drivers(src_obj.data.shape_keys, lod_obj.data.shape_keys, driver_id_remap) if preserve_drivers else (0, [])
        sk_stats = {**t_stats, "drivers_copied": dn, "driver_errors": derrs}

    skin_stats = None
    if len(src_obj.vertex_groups) > 0:
        per_vg = {lod_obj.vertex_groups.new(name=vg.name).index: {} for vg in src_obj.vertex_groups}
        for lvi, svi in enumerate(lvids.tolist()):
            if 0 <= svi < len(ext["vert_weights"]):
                for gidx, w in ext["vert_weights"][svi]:
                    if gidx in per_vg:
                        per_vg[gidx].setdefault(round(w, 5), []).append(lvi)
        for gidx, buckets in per_vg.items():
            for wv, vlist in buckets.items():
                lod_obj.vertex_groups[gidx].add(vlist, wv, "REPLACE")

    if armature is not None:
        lod_obj.modifiers.new(name="Armature", type="ARMATURE").object = armature
        if reduce_skin and len(lod_obj.vertex_groups) > 0:
            try:
                skin_stats = run_char_skin_reduce(
                    lod_obj, {"max_influences": int(max_influences), "pose_samples": 6, "only_over_limit": True},
                    armature=armature, scene=scene, view_layer=view_layer, stage=stage,
                )
            except RefusalError:
                skin_stats = None

    outline_mods = copy_outline_modifiers(src_obj, lod_obj) if preserve_outlines else []
    lod_obj["angelo_char_lod_source"] = src_obj.name
    return lod_obj, {
        "shape_keys": sk_stats, "skin_stats": skin_stats, "welded_count": welded_count,
        "uv_maps": [u["name"] for u in uvs], "color_attributes": color_names,
        "outline_modifiers": outline_mods, "lod_vids": lvids, "triangles": int(len(lt)), "vertices": int(len(lv)),
    }


def build_single_char_lod(
    scene, coll, src_obj, lod_name, ratio, *, armature=None, protect_morph_weight=2.0,
    protect_painted_lines=True, line_weight_group=None, line_threshold=0.22,
    preserve_outlines=True, weld_expressions=True, preserve_shape_keys=True,
    preserve_drivers=True, reset_shape_key_values=False, driver_id_remap=None,
    reduce_skin_weights=True, max_bone_influences=4, view_layer=None, stage=None, ext=None,
):
    """Build one expression-welded, painted-line-protected LOD object from ``src_obj``."""
    ext = ext if ext is not None else _extract_local_rest_mesh(src_obj, line_weight_group=line_weight_group, min_tris=1 if float(ratio) >= 0.995 else 4)
    morph_imp = compute_morph_importance(ext["verts"], ext["key_deltas"])
    vcol = ext["point_colors"][0]["point_rgba"] if ext["point_colors"] else (
        ext["corner_colors"][0]["corner_rgba"] if ext["corner_colors"] else None
    )
    line_imp, line_stats = compute_painted_line_importance(
        len(ext["verts"]), tris=ext["tris"], corner_uv=ext["corner_uv"], base_image_rgba=ext["base_image_rgba"],
        vertex_colors=vcol, line_group_weights=ext["line_group_weights"], crease_edges=ext["crease_edges"],
        sharp_edges=ext["sharp_edges"], line_threshold=line_threshold,
    ) if protect_painted_lines else (np.zeros(len(ext["verts"]), np.float32), {"protected_verts": 0})
    reduce_ext = _load_native_reduce()
    payload, backend = None, "numpy_cluster_fallback"
    if float(ratio) < 0.995 and reduce_ext is not None:
        payload = _reduce_welded_meshopt(
            reduce_ext, ext, morph_imp, ratio, protect_morph_weight, line_imp=line_imp, protect_lines=protect_painted_lines,
        )
        if payload is not None:
            backend = "meshoptimizer"
    if payload is None:
        payload, backend = build_fallback_payload(ext, ratio, morph_imp, line_imp, protect_painted_lines)
    lod_obj, stats = _build_lod_object(
        scene, coll, src_obj, lod_name, ext, payload, weld_expressions=weld_expressions,
        preserve_outlines=preserve_outlines, preserve_shape_keys=preserve_shape_keys, preserve_drivers=preserve_drivers,
        reset_shape_key_values=reset_shape_key_values, driver_id_remap=driver_id_remap, armature=armature,
        reduce_skin=reduce_skin_weights, max_influences=max_bone_influences, view_layer=view_layer, stage=stage,
    )
    return lod_obj, {**stats, "backend": backend, "source_triangles": int(len(ext["tris"])),
                     "painted_lines": line_stats, "locked_verts": int(payload.get("locked_verts", 0))}


def apply_char_lod_chain(context, obj, operation):
    """Staged / live kernel for ``char_lod_chain``."""
    _mesh(context, obj, readonly=True)
    _require_editable_mesh(obj, "char_lod_chain")
    p = operation["parameters"]
    scene, vlay = context.scene, getattr(context, "view_layer", None) or bpy.context.view_layer
    arm_ref = p.get("armature")
    arm = (context.resolve(arm_ref) if (arm_ref and hasattr(context, "resolve")) else None) or find_body_armature(obj)
    ext = _extract_local_rest_mesh(obj, line_weight_group=p.get("line_weight_group"))
    is_staged = hasattr(context, "track_id")
    target_coll_name = (p.get("collection_name") or f"{obj.name[:48]}_LODs").strip()
    if is_staged:
        coll = bpy.data.collections.new(f"__Angelo_StageLOD_{target_coll_name[:40]}")
        context.track_id(coll); scene.collection.children.link(coll)
    else:
        coll = scene.collection.children.get(target_coll_name) or bpy.data.collections.get(target_coll_name) or bpy.data.collections.new(target_coll_name)
        if coll.name not in scene.collection.children:
            scene.collection.children.link(coll)

    prefix, lods_report, created_objs = (p.get("lod_prefix") or obj.name[:40]).strip(), [], []
    lod_kw = dict(
        armature=arm, protect_morph_weight=float(p.get("protect_morph_weight", 2.0)),
        protect_painted_lines=bool(p.get("protect_painted_lines", True)), line_weight_group=p.get("line_weight_group"),
        line_threshold=float(p.get("line_threshold", 0.22)), preserve_outlines=bool(p.get("preserve_outlines", True)),
        weld_expressions=bool(p.get("weld_expressions", True)), preserve_shape_keys=bool(p.get("preserve_shape_keys", True)),
        preserve_drivers=bool(p.get("preserve_drivers", True)), reduce_skin_weights=bool(p.get("reduce_skin_weights", True)),
        max_bone_influences=int(p.get("max_bone_influences", 4)), view_layer=vlay, stage=context if is_staged else None, ext=ext,
    )
    for idx, ratio in enumerate((float(r) for r in p.get("ratios", [0.55, 0.28, 0.14])), start=1):
        lod_obj, st = build_single_char_lod(scene, coll, obj, f"{prefix}_LOD{idx}", ratio, **lod_kw)
        created_objs.append(lod_obj)
        lods_report.append({
            "lod_level": idx, "object": lod_obj.name, "target_ratio": ratio, "triangles": st["triangles"],
            "vertices": st["vertices"], "actual_ratio": round(st["triangles"] / max(len(ext["tris"]), 1), 4),
            "backend": st["backend"], "welded_vertices": st["welded_count"], "uv_maps": st["uv_maps"],
            "color_attributes": st["color_attributes"], "outline_modifiers": st["outline_modifiers"],
            "painted_lines_protected": st["painted_lines"]["protected_verts"], "shape_keys": st["shape_keys"],
            "skin_max_influences": int(p.get("max_bone_influences", 4)) if st["skin_stats"] else None,
        })

    if is_staged and hasattr(context, "extras"):
        context.extras.setdefault("v330_character_commits", []).append({
            "kind": "char_lod_chain", "target_collection": target_coll_name, "stage_coll_uid": int(coll.session_uid),
            "object_uids": [int(o.session_uid) for o in created_objs], "objects": [o.name for o in created_objs],
        })
    _update_stage(context)
    return _readback(obj, operation, char_lod_chain={
        "source_object": obj.name, "source_triangles": int(len(ext["tris"])),
        "collection": target_coll_name, "lods": lods_report,
    })
