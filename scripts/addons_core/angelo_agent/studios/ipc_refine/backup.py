# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Complete tamper-checked coarse mesh backup, serialization & lossless restoration for Adaptive IPC Refinement."""

import base64
import hashlib
import json
import zlib

import bmesh
import numpy as np

from .anim_backup import (  # noqa: F401
    animated_shape_key_value_names as _animated_sk_value_names,
    apply_sk_props as _apply_sk_props,
    attr_field_spec as _attr_field_spec,
    hash_anim_data as _hash_anim_data,
    hash_non_builtin_unsupported_attrs as _hash_unsupported_attrs,
    is_builtin_attr as _is_builtin_attr,
    is_custom_attr as _is_custom_attr,
    is_unsupported_authored_attr,
    iter_action_fcurves,
    restore_sk_anim as _restore_sk_anim,
    serialize_sk_anim as _serialize_sk_anim,
)
from .backup_validate import (
    b64_decode as _b64_decode,
    b64_encode as _b64_encode,
    decode_and_validate_backup as _decode_and_validate_backup,
)
from .spec import COARSE_BACKUP_PROP, REFINE_META_PROP


def _serialize_idprop_val(val):
    if val is None or isinstance(val, (bool, int, float, str)):
        return True, val
    if hasattr(val, "to_list"):
        return _serialize_idprop_val(val.to_list())
    if hasattr(val, "to_dict"):
        return _serialize_idprop_val(val.to_dict())
    if isinstance(val, (list, tuple)):
        out = []
        for x in val:
            ok, xv = _serialize_idprop_val(x)
            if not ok:
                return False, None
            out.append(xv)
        return True, out
    if isinstance(val, dict):
        out = {}
        for k, v in val.items():
            ok, vv = _serialize_idprop_val(v)
            if not ok:
                return False, None
            out[str(k)] = vv
        return True, out
    return False, None


def snapshot_angelo_props(mesh):
    """Snapshot all angelo_* mesh IDProperties (excluding refine backup/meta) for rollback recovery."""
    saved, keep = {}, set()
    if mesh is None:
        return saved, keep
    for pk in sorted(mesh.keys()):
        if pk in (COARSE_BACKUP_PROP, REFINE_META_PROP) or not str(pk).startswith(("angelo_", "_angelo_")):
            continue
        ok_p, pv = _serialize_idprop_val(mesh[pk])
        if ok_p:
            saved[pk] = pv
        else:
            keep.add(pk)
    return saved, keep


def restore_angelo_props(mesh, snap):
    """Restore snapshotted angelo_* mesh IDProperties without clobbering backup/meta or unserializable props."""
    if mesh is None or not snap:
        return
    saved, keep = snap
    for pk in list(mesh.keys()):
        if pk not in (COARSE_BACKUP_PROP, REFINE_META_PROP) and str(pk).startswith(("angelo_", "_angelo_")) and pk not in saved and pk not in keep:
            del mesh[pk]
    for pk, pv in saved.items():
        mesh[pk] = pv


def _read_attr_array(attr):
    field, width, dtype = _attr_field_spec(attr.data_type)
    if field is None:
        return None
    n = len(attr.data)
    buf = np.empty(n * width, dtype=dtype)
    if n > 0:
        attr.data.foreach_get(field, buf)
    return buf


def _mesh_digest(target):
    """Compute SHA-256 digest covering ALL geometry, UVs, groups, shape keys, attrs & metadata restored on rollback."""
    obj = target if hasattr(target, "vertex_groups") else None
    mesh = target.data if obj is not None else target
    n_v, n_e, n_p = len(mesh.vertices), len(mesh.edges), len(mesh.polygons)
    h = hashlib.sha256()
    h.update(f"v={n_v};e={n_e};p={n_p};".encode("utf-8"))

    if n_v > 0:
        co = np.empty(n_v * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        h.update(co.tobytes())
    if n_e > 0:
        ev = np.empty(n_e * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ev)
        h.update(ev.tobytes())
        ef = np.empty(n_e, dtype=np.bool_)
        mesh.edges.foreach_get("use_seam", ef)
        h.update(ef.tobytes())
        se_attr = mesh.attributes.get("sharp_edge")
        if se_attr is not None and se_attr.domain == "EDGE" and len(se_attr.data) == n_e:
            sf = np.empty(n_e, dtype=np.bool_)
            se_attr.data.foreach_get("value", sf)
            h.update(sf.tobytes())
    if n_p > 0:
        h.update(json.dumps([list(p.vertices) for p in mesh.polygons]).encode("utf-8"))
        mi = np.empty(n_p, dtype=np.int32)
        mesh.polygons.foreach_get("material_index", mi)
        h.update(mi.tobytes())
        sm = np.empty(n_p, dtype=np.bool_)
        mesh.polygons.foreach_get("use_smooth", sm)
        h.update(sm.tobytes())
    h.update(json.dumps([m.name if m else "" for m in mesh.materials]).encode("utf-8"))

    for uv in sorted(mesh.uv_layers, key=lambda u: u.name):
        h.update(f"uv:{uv.name}:{int(uv.active)}:{int(uv.active_render)};".encode("utf-8"))
        if len(mesh.loops) > 0:
            ub = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv.data.foreach_get("uv", ub)
            h.update(ub.tobytes())
            pn_a = mesh.attributes.get(f".pn.{uv.name}")
            if pn_a is not None and str(pn_a.domain) == "CORNER" and str(pn_a.data_type) == "BOOLEAN" and len(pn_a.data) == len(mesh.loops):
                pb = np.empty(len(mesh.loops), dtype=np.bool_)
                pn_a.data.foreach_get("value", pb)
                h.update(b"pn:" + pb.tobytes())

    if obj is not None and obj.vertex_groups:
        vg_map = {vg.index: [] for vg in obj.vertex_groups}
        if n_v > 0 and hasattr(mesh.vertices[0], "groups"):
            for vi, v in enumerate(mesh.vertices):
                for g in v.groups:
                    lst = vg_map.get(g.group)
                    if lst is not None and float(g.weight) > 0.0:
                        lst.append((vi, repr(float(g.weight))))
        else:
            for vg in obj.vertex_groups:
                lst = vg_map[vg.index]
                for vi in range(n_v):
                    try:
                        w = float(vg.weight(vi))
                        if w > 0.0: lst.append((vi, repr(w)))
                    except RuntimeError: pass
        for vg in sorted(obj.vertex_groups, key=lambda g: g.name):
            h.update(f"vg:{vg.name}:{int(vg.lock_weight)}:{vg_map[vg.index]};".encode("utf-8"))

    if mesh.shape_keys is not None:
        h.update(f"sk_rel:{int(mesh.shape_keys.use_relative)};".encode("utf-8"))
        anim_sk_names = _animated_sk_value_names(mesh.shape_keys)
        for kb in mesh.shape_keys.key_blocks:
            rk = kb.relative_key.name if kb.relative_key is not None else ""
            val_sig = "<ANIM>" if kb.name in anim_sk_names else repr(float(kb.value))
            h.update(
                f"sk:{kb.name}:{val_sig}:{repr(float(kb.slider_min))}:"
                f"{repr(float(kb.slider_max))}:{kb.interpolation}:{kb.vertex_group}:{rk}:{int(kb.mute)};".encode("utf-8")
            )
            if n_v > 0:
                kb_buf = np.empty(n_v * 3, dtype=np.float32)
                kb.data.foreach_get("co", kb_buf)
                h.update(kb_buf.tobytes())
        _hash_anim_data(h, "sk", getattr(mesh.shape_keys, "animation_data", None))
    _hash_anim_data(h, "mesh", getattr(mesh, "animation_data", None))

    for attr in sorted((a for a in mesh.attributes if _is_custom_attr(mesh, a)), key=lambda a: a.name):
        arr = _read_attr_array(attr)
        if arr is not None:
            h.update(f"attr:{attr.name}:{attr.domain}:{attr.data_type};".encode("utf-8"))
            h.update(arr.tobytes())
    _hash_unsupported_attrs(h, mesh)

    for pk in sorted(mesh.keys()):
        if pk in (COARSE_BACKUP_PROP, REFINE_META_PROP) or not str(pk).startswith(("angelo_", "_angelo_")):
            continue
        ok_p, pv = _serialize_idprop_val(mesh[pk])
        p_txt = json.dumps(pv, sort_keys=True) if ok_p else repr(mesh[pk])
        h.update(f"prop:{pk}={p_txt};".encode("utf-8"))

    return h.hexdigest()[:24]


def snapshot_coarse_backup_blob(obj):
    """Build complete lossless compressed backup blob in memory without mutating ``obj.data``."""
    mesh = obj.data
    n_v = len(mesh.vertices)
    co = np.empty(n_v * 3, dtype=np.float32)
    if n_v > 0:
        mesh.vertices.foreach_get("co", co)
    polys = [list(int(v) for v in p.vertices) for p in mesh.polygons]
    mat_idx = [int(p.material_index) for p in mesh.polygons]
    poly_smooth = [bool(p.use_smooth) for p in mesh.polygons]

    poly_edge_set = set()
    for p in polys:
        m = len(p)
        for i in range(m):
            a, b = p[i], p[(i + 1) % m]
            poly_edge_set.add((a, b) if a < b else (b, a))

    loose_edges = []
    seam_edges = []
    sharp_edges = []
    sharp_flags = None
    se_attr = mesh.attributes.get("sharp_edge")
    if se_attr is not None and se_attr.domain == "EDGE" and len(se_attr.data) == len(mesh.edges):
        sharp_flags = np.empty(len(mesh.edges), dtype=np.bool_)
        se_attr.data.foreach_get("value", sharp_flags)
    for ei, e in enumerate(mesh.edges):
        a, b = int(e.vertices[0]), int(e.vertices[1])
        ek = (a, b) if a < b else (b, a)
        if ek not in poly_edge_set:
            loose_edges.append([a, b])
        if e.use_seam:
            seam_edges.append([ek[0], ek[1]])
        if sharp_flags is not None and bool(sharp_flags[ei]):
            sharp_edges.append([ek[0], ek[1]])

    uv_layers = {}
    for uv in mesh.uv_layers:
        buf = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        if len(mesh.loops) > 0:
            uv.data.foreach_get("uv", buf)
        urec = {
            "b64": _b64_encode(buf),
            "active": bool(uv.active),
            "active_render": bool(uv.active_render),
        }
        pn_a = mesh.attributes.get(f".pn.{uv.name}")
        if pn_a is not None and str(pn_a.domain) == "CORNER" and str(pn_a.data_type) == "BOOLEAN" and len(pn_a.data) == len(mesh.loops):
            pb = np.empty(len(mesh.loops), dtype=np.bool_)
            if len(mesh.loops) > 0:
                pn_a.data.foreach_get("value", pb)
            urec["pin_b64"] = _b64_encode(pb)
        uv_layers[uv.name] = urec

    vgroups = []
    if obj.vertex_groups:
        vg_entries = {vg.index: [] for vg in obj.vertex_groups}
        if n_v > 0 and hasattr(mesh.vertices[0], "groups"):
            for vi, v in enumerate(mesh.vertices):
                for g in v.groups:
                    lst = vg_entries.get(g.group)
                    if lst is not None and float(g.weight) > 0.0:
                        lst.append([vi, float(g.weight)])
        else:
            for vg in obj.vertex_groups:
                lst = vg_entries[vg.index]
                for vi in range(n_v):
                    try:
                        w = float(vg.weight(vi))
                        if w > 0.0: lst.append([vi, w])
                    except RuntimeError: pass
        for vg in obj.vertex_groups:
            vgroups.append({"name": vg.name, "lock_weight": bool(vg.lock_weight), "entries": vg_entries[vg.index]})

    skeys = []
    sk_use_rel = True
    if mesh.shape_keys is not None:
        sk_use_rel = bool(mesh.shape_keys.use_relative)
        for kb in mesh.shape_keys.key_blocks:
            kbuf = np.empty(n_v * 3, dtype=np.float32)
            if n_v > 0:
                kb.data.foreach_get("co", kbuf)
            skeys.append({
                "name": kb.name,
                "value": float(kb.value),
                "slider_min": float(kb.slider_min),
                "slider_max": float(kb.slider_max),
                "mute": bool(kb.mute),
                "interpolation": str(kb.interpolation),
                "vertex_group": str(kb.vertex_group),
                "relative_key": (kb.relative_key.name if kb.relative_key is not None else ""),
                "co_b64": _b64_encode(kbuf),
            })

    custom_attrs = []
    for attr in mesh.attributes:
        if not _is_custom_attr(mesh, attr):
            continue
        arr = _read_attr_array(attr)
        if arr is not None:
            custom_attrs.append({
                "name": attr.name,
                "domain": str(attr.domain),
                "data_type": str(attr.data_type),
                "dtype": str(arr.dtype),
                "b64": _b64_encode(arr),
            })

    saved_props, keep_unsaved_props = {}, []
    for pk in sorted(mesh.keys()):
        if pk in (COARSE_BACKUP_PROP, REFINE_META_PROP) or not str(pk).startswith(("angelo_", "_angelo_")):
            continue
        ok_p, pv = _serialize_idprop_val(mesh[pk])
        if ok_p:
            saved_props[pk] = pv
        else:
            keep_unsaved_props.append(pk)

    payload = {
        "version": 2,
        "object_name": obj.name,
        "n_verts": n_v,
        "verts_b64": _b64_encode(co),
        "polys": polys,
        "mat_idx": mat_idx,
        "poly_smooth": poly_smooth,
        "loose_edges": loose_edges,
        "seam_edges": seam_edges,
        "sharp_edges": sharp_edges,
        "uv_layers": uv_layers,
        "vgroups": vgroups,
        "sk_use_relative": sk_use_rel,
        "shape_keys": skeys,
        "sk_anim": _serialize_sk_anim(mesh.shape_keys),
        "custom_attrs": custom_attrs,
        "props": saved_props,
        "unsaved_prop_keys": keep_unsaved_props,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(zlib.compress(raw, level=4)).decode("ascii")


def capture_coarse_backup(obj, *, precomputed_blob=None):
    """Persist immutable coarse-mesh backup inside ``obj.data`` (never overwrites an existing backup)."""
    mesh = obj.data
    if COARSE_BACKUP_PROP in mesh:
        return {"already_captured": True}
    blob = precomputed_blob if precomputed_blob is not None else snapshot_coarse_backup_blob(obj)
    mesh[COARSE_BACKUP_PROP] = blob
    return {"already_captured": False, "orig_verts": len(mesh.vertices), "orig_polys": len(mesh.polygons), "backup_bytes": len(blob)}


def restore_coarse_mesh(obj, *, force=False, _nested_rb=False):
    """Restore exact original coarse mesh, loose edges, flags, UVs, attributes, groups, shape keys & metadata."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("RESTORE_COARSE_MESH requires a valid MESH object")
    mesh = obj.data
    if mesh.users > 1:
        raise ValueError(f"RESTORE_COARSE_MESH refused: mesh {mesh.name!r} is shared by {mesh.users} objects")
    if COARSE_BACKUP_PROP not in mesh:
        raise ValueError(f"Object {obj.name!r} has no saved coarse refinement backup")

    if not force:
        if REFINE_META_PROP not in mesh:
            raise ValueError(f"Refinement metadata missing on {obj.name!r}; pass refine_force_restore=True (or force=True) to restore anyway")
        try:
            rm = json.loads(str(mesh[REFINE_META_PROP]))
            exp = rm.get("post_refine_digest") if isinstance(rm, dict) else None
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Refinement metadata malformed on {obj.name!r}; pass refine_force_restore=True (or force=True) to restore anyway") from exc
        if not exp or not isinstance(exp, str):
            raise ValueError(f"Refinement digest missing on {obj.name!r}; pass refine_force_restore=True (or force=True) to restore anyway")
        if _mesh_digest(obj) != exp:
            raise ValueError(f"Refined mesh on {obj.name!r} was modified since refinement; pass refine_force_restore=True (or force=True) to discard edits")

    orig_blob_prop = mesh[COARSE_BACKUP_PROP]
    orig_rmeta_prop = mesh[REFINE_META_PROP] if (REFINE_META_PROP in mesh) else None
    payload, verts_arr, polys, decoded_uvs, decoded_sks, decoded_attrs = _decode_and_validate_backup(str(orig_blob_prop))
    rb_blob = None if _nested_rb else snapshot_coarse_backup_blob(obj)
    try:
        if mesh.shape_keys is not None:
            for kb in list(mesh.shape_keys.key_blocks)[::-1]:
                obj.shape_key_remove(kb)

        mesh.clear_geometry()
        mesh.from_pydata(verts_arr, [], polys)
        loose = payload.get("loose_edges") or []
        if loose:
            bm = bmesh.new()
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            for a, b in loose:
                if bm.edges.get((bm.verts[a], bm.verts[b])) is None:
                    bm.edges.new((bm.verts[a], bm.verts[b]))
            bm.to_mesh(mesh)
            bm.free()
        mesh.update()
        exp_e_set = {
            (min(int(p[j]), int(p[(j + 1) % len(p)])), max(int(p[j]), int(p[(j + 1) % len(p)])))
            for p in polys for j in range(len(p))
        } | {(min(int(a), int(b)), max(int(a), int(b))) for a, b in loose}
        if len(mesh.vertices) != len(verts_arr) or len(mesh.polygons) != len(polys) or len(mesh.edges) != len(exp_e_set):
            raise ValueError(
                f"Coarse backup topology reconstruction mismatch on {obj.name!r} "
                f"(got v={len(mesh.vertices)}/e={len(mesh.edges)}/p={len(mesh.polygons)}, "
                f"expected v={len(verts_arr)}/e={len(exp_e_set)}/p={len(polys)})"
            )

        seam_set = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in (payload.get("seam_edges") or ())}
        sharp_set = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in (payload.get("sharp_edges") or ())}
        sharp_arr = np.zeros(len(mesh.edges), dtype=np.bool_) if sharp_set else None
        for ei, e in enumerate(mesh.edges):
            ek = (min(int(e.vertices[0]), int(e.vertices[1])), max(int(e.vertices[0]), int(e.vertices[1])))
            e.use_seam = ek in seam_set
            if sharp_arr is not None:
                sharp_arr[ei] = ek in sharp_set
        if sharp_arr is not None and np.any(sharp_arr):
            se_a = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
            se_a.data.foreach_set("value", sharp_arr)

        for pi, mi in enumerate(payload.get("mat_idx") or ()):
            mesh.polygons[pi].material_index = int(mi)
        for pi, sm in enumerate(payload.get("poly_smooth") or ()):
            mesh.polygons[pi].use_smooth = bool(sm)

        for uvn, (arr, u_act, u_act_r, parr) in decoded_uvs.items():
            uv_layer = mesh.uv_layers.new(name=uvn)
            uv_layer.data.foreach_set("uv", arr)
            uv_layer.active, uv_layer.active_render = u_act, u_act_r
            if parr is not None:
                old_pn = mesh.attributes.get(f".pn.{uvn}")
                if old_pn is not None: mesh.attributes.remove(old_pn)
                mesh.attributes.new(name=f".pn.{uvn}", type="BOOLEAN", domain="CORNER").data.foreach_set("value", parr)

        obj.vertex_groups.clear()
        vg_raw = payload.get("vgroups") or []
        vg_items = vg_raw if isinstance(vg_raw, list) else [{"name": k, "entries": v} for k, v in vg_raw.items()]
        for vg_rec in vg_items:
            vg = obj.vertex_groups.new(name=vg_rec["name"])
            vg.lock_weight = bool(vg_rec.get("lock_weight", False))
            for vi, w in vg_rec.get("entries") or ():
                vg.add([int(vi)], float(w), "REPLACE")

        created_kbs = {}
        for sk_rec, co_arr in decoded_sks:
            kb = obj.shape_key_add(name=sk_rec["name"], from_mix=False)
            _apply_sk_props(kb, sk_rec)
            kb.data.foreach_set("co", co_arr)
            created_kbs[kb.name] = (kb, sk_rec.get("relative_key", ""))
        if mesh.shape_keys is not None:
            mesh.shape_keys.use_relative = bool(payload.get("sk_use_relative", True))
            for _name, (kb, rname) in created_kbs.items():
                if rname and rname in mesh.shape_keys.key_blocks:
                    kb.relative_key = mesh.shape_keys.key_blocks[rname]
            if payload.get("sk_anim"):
                _restore_sk_anim(mesh.shape_keys, payload["sk_anim"])

        for arec, field, _w, arr in decoded_attrs:
            old_a = mesh.attributes.get(arec["name"])
            if old_a is not None: mesh.attributes.remove(old_a)
            a = mesh.attributes.new(name=arec["name"], type=arec["data_type"], domain=arec["domain"])
            a.data.foreach_set(field, arr)

        saved_props = payload.get("props") or {}
        keep_unsaved = set(payload.get("unsaved_prop_keys") or ())
        for pk in list(mesh.keys()):
            if pk not in (COARSE_BACKUP_PROP, REFINE_META_PROP) and str(pk).startswith(("angelo_", "_angelo_")) and pk not in saved_props and pk not in keep_unsaved:
                del mesh[pk]
        for pk, pv in saved_props.items():
            mesh[pk] = pv
    except Exception:
        if rb_blob is not None:
            try:
                mesh[COARSE_BACKUP_PROP] = rb_blob
                restore_coarse_mesh(obj, force=True, _nested_rb=True)
            finally:
                mesh[COARSE_BACKUP_PROP] = orig_blob_prop
                if orig_rmeta_prop is not None:
                    mesh[REFINE_META_PROP] = orig_rmeta_prop
        raise

    del mesh[COARSE_BACKUP_PROP]
    if REFINE_META_PROP in mesh:
        del mesh[REFINE_META_PROP]
    mesh.update()
    return {
        "object": obj.name, "restored_coarse": True,
        "verts": len(mesh.vertices), "polys": len(mesh.polygons), "loose_edges": len(loose),
    }
