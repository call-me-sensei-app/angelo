# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared mesh-extraction, seam-reading, pose-restoration, and pre-validation helpers for IPC refinement."""

import json

import bmesh
import numpy as np

from .anim_backup import is_sim_shape_key_name as _is_sim_sk_name, restore_sim_shape_keys
from .backup import _mesh_digest
from .spec import COARSE_BACKUP_PROP, REFINE_META_PROP


def _extract_world_tris_and_verts(obj, *, override_local_verts=None):
    from .transfer import _canonical_loop_tris
    me = obj.data
    n = len(me.vertices)
    if override_local_verts is not None and len(override_local_verts) == n:
        co_l = np.asarray(override_local_verts, dtype=np.float64).reshape(n, 3)
    else:
        co = np.empty(n * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        co_l = co.reshape(n, 3).astype(np.float64)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    vw = co_l @ mw[:3, :3].T + mw[:3, 3]
    tris_l, _t_loops, _t_polys = _canonical_loop_tris(me)
    tris = np.asarray(tris_l, dtype=np.int32).reshape(-1, 3) if tris_l else np.zeros((0, 3), dtype=np.int32)
    return vw, tris


def _triangulated_face_count(mesh):
    from .transfer import _canonical_loop_tris
    tris_l, _t_loops, _t_polys = _canonical_loop_tris(mesh)
    return len(tris_l)


def _local_from_world(obj):
    inv_mw = np.array(obj.matrix_world.inverted(), dtype=np.float64)
    return inv_mw[:3, :3].T, inv_mw[:3, 3]


def _extract_collider_world_tris(colliders, depsgraph=None):
    """Extract concatenated world-space `(verts, tris)` across all valid MESH collider objects for IPC clearance checks."""
    if not colliders:
        return None
    from .transfer import _canonical_loop_tris
    all_v, all_t, offset = [], [], 0
    for c_obj in colliders:
        if c_obj is None or getattr(c_obj, "type", "") != "MESH" or getattr(c_obj, "data", None) is None:
            continue
        ev = c_obj.evaluated_get(depsgraph) if depsgraph is not None else c_obj
        me = ev.to_mesh() if hasattr(ev, "to_mesh") else c_obj.data
        try:
            nv = len(me.vertices)
            if nv < 3 or len(me.polygons) < 1:
                continue
            co = np.empty(nv * 3, dtype=np.float32)
            me.vertices.foreach_get("co", co)
            mw = np.array(ev.matrix_world, dtype=np.float64)
            vw = co.reshape(nv, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
            tris_l, _tl, _tp = _canonical_loop_tris(me)
            if not tris_l:
                continue
            t_arr = np.asarray(tris_l, dtype=np.int32).reshape(-1, 3) + offset
            all_v.append(vw)
            all_t.append(t_arr)
            offset += nv
        finally:
            if hasattr(ev, "to_mesh_clear") and me is not c_obj.data:
                ev.to_mesh_clear()
    if not all_t:
        return None
    return np.vstack(all_v), np.vstack(all_t)


def _extract_evaluated_collider_tris(colliders, scene=None, start_frame=None):
    """Extract evaluated world-space collider triangles using Blender's active depsgraph at ``start_frame``."""
    if not colliders:
        return None
    import bpy
    orig_f = int(getattr(scene, "frame_current", 1)) if scene is not None else None
    orig_sub = float(getattr(scene, "frame_subframe", 0.0)) if scene is not None else 0.0
    changed = False
    try:
        if scene is not None and start_frame is not None and hasattr(scene, "frame_set") and int(start_frame) != orig_f:
            scene.frame_set(int(start_frame))
            changed = True
        dg = bpy.context.evaluated_depsgraph_get() if (bpy is not None and hasattr(bpy.context, "evaluated_depsgraph_get")) else None
        return _extract_collider_world_tris(colliders, depsgraph=dg)
    finally:
        if changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_f, subframe=orig_sub)


def _extract_solved_frames_local(obj):
    me = obj.data
    n = len(me.vertices)
    frames = []
    if me.shape_keys is not None:
        for kb in me.shape_keys.key_blocks[1:]:
            if _is_sim_sk_name(kb.name):
                buf = np.empty(n * 3, dtype=np.float32)
                kb.data.foreach_get("co", buf)
                frames.append(buf.reshape(n, 3).astype(np.float32))
    if not frames:
        co = np.empty(n * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        frames.append(co.reshape(n, 3).astype(np.float32))
    return frames


def _extract_solved_frames_world(obj):
    """Collect solved frame positions from existing simulation Shape Keys (or current mesh pose)."""
    mw = np.array(obj.matrix_world, dtype=np.float64)
    r_t, tr = mw[:3, :3].T, mw[:3, 3]
    return [f.astype(np.float64) @ r_t + tr for f in _extract_solved_frames_local(obj)]


_DISCRETE_FASTENER_KINDS = frozenset({"BUTTON", "BUTTONS", "SNAP", "TACK", "PLACKET", "CLOSURE"})


def _read_seam_pairs(obj):
    """Read continuous sewing/zipper seam vertex pairs, excluding discrete point fasteners (buttons/closures) so they never multiply."""
    if obj is None or obj.data is None:
        return ()
    seen, out = set(), []
    if "angelo_garment_pattern" in obj.data:
        from .seam_transfer import pair_ab, pair_kind
        try:
            meta = json.loads(str(obj.data["angelo_garment_pattern"]))
            excl_pairs = set()
            for ex_k in ("button_pairs", "closure_pairs"):
                for item in (meta.get(ex_k) or ()):
                    ab = pair_ab(item)
                    if ab is not None:
                        excl_pairs.add((min(ab[0], ab[1]), max(ab[0], ab[1])))
            sk_list = meta.get("stitch_kinds") if isinstance(meta.get("stitch_kinds"), list) else ()
            for key in ("seam_pairs", "sim_stitches"):
                for idx, item in enumerate(meta.get(key) or ()):
                    ab = pair_ab(item)
                    if ab is None:
                        continue
                    a, b = ab
                    ek = (a, b) if a < b else (b, a)
                    if a == b or ek in excl_pairs:
                        continue
                    k_in = pair_kind(item)
                    if key == "sim_stitches" and not k_in and idx < len(sk_list):
                        k_in = str(sk_list[idx]).upper()
                    if k_in in _DISCRETE_FASTENER_KINDS:
                        continue
                    if ek not in seen:
                        seen.add(ek)
                        out.append((a, b))
        except (ValueError, TypeError):
            pass
    # Also capture native Blender loose sewing edges (0 incident faces) so non-pattern garments refine symmetrically.
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        for e in bm.edges:
            if len(e.link_faces) == 0:
                a, b = int(e.verts[0].index), int(e.verts[1].index)
                ek = (a, b) if a < b else (b, a)
                if a != b and ek not in seen:
                    seen.add(ek)
                    out.append((a, b))
    finally:
        bm.free()
    return tuple(out)


def _get_sk_action_ref(obj):
    sks = getattr(obj.data, "shape_keys", None) if (obj is not None and obj.data is not None) else None
    ad = getattr(sks, "animation_data", None) if sks is not None else None
    act = getattr(ad, "action", None) if ad is not None else None
    return (act, getattr(ad, "action_slot", None)) if act is not None else (None, None)


def _restore_local_start_pose(
    obj, start_local, *, remove_all_sk_if_new=False, orig_sim_rest_co=None, orig_sim_snap=None, orig_action_ref=None,
):
    """Restore mesh vertices, Basis, pre-existing Angelo_SimRest & pre-existing AngeloSim_F* keys losslessly."""
    from ...deformable_solver_spec import DEFORMABLE_REST_SK
    from ... import mesh_buffers
    flat = np.asarray(start_local, dtype=np.float32).ravel()
    mesh_buffers.write_positions(obj.data, flat)
    sks = obj.data.shape_keys
    if sks is not None:
        if remove_all_sk_if_new:
            for kb in list(sks.key_blocks)[::-1]:
                obj.shape_key_remove(kb)
        else:
            if len(sks.key_blocks) > 0:
                sks.key_blocks[0].data.foreach_set("co", flat)
            if DEFORMABLE_REST_SK in sks.key_blocks:
                if orig_sim_rest_co is not None and len(orig_sim_rest_co) == len(flat):
                    sks.key_blocks[DEFORMABLE_REST_SK].data.foreach_set("co", orig_sim_rest_co)
                elif orig_sim_rest_co is None:
                    obj.shape_key_remove(sks.key_blocks[DEFORMABLE_REST_SK])
            if orig_sim_snap is not None:
                restore_sim_shape_keys(obj, orig_sim_snap, orig_action_ref=orig_action_ref)
            else:
                for kb in [k for k in list(sks.key_blocks) if _is_sim_sk_name(k.name)]:
                    obj.shape_key_remove(kb)
    obj.data.update()


def _validate_existing_refine_state(obj):
    """If ``obj`` already carries a coarse backup, verify the refined mesh has not been manually altered."""
    mesh = obj.data
    if COARSE_BACKUP_PROP not in mesh:
        return
    if REFINE_META_PROP not in mesh:
        raise ValueError(
            f"Refinement refused: {obj.name!r} has an existing coarse backup without matching refinement metadata; "
            "restore coarse mesh first"
        )
    try:
        rm = json.loads(str(mesh[REFINE_META_PROP]))
        exp = rm.get("post_refine_digest") if isinstance(rm, dict) else None
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Refinement refused: malformed refinement metadata on {obj.name!r}") from exc
    if not exp or _mesh_digest(obj) != exp:
        raise ValueError(
            f"Refinement refused: {obj.name!r} was modified since prior refinement; "
            "restore coarse mesh before re-refining to keep backup consistent"
        )


def _extract_sim_crossings(sim_res):
    if not isinstance(sim_res, dict):
        return None
    for key in ("ipc_crossing_pairs_final", "crossing_edges_final", "crossings"):
        if key in sim_res and sim_res[key] is not None:
            val = int(sim_res[key])
            if val >= 0:
                return val
    return None


def _snapshot_loose_edges(obj):
    """Snapshot 0-face loose sewing edges, seam flags & EDGE attributes for lossless in-place rollback (preserving drivers/NLA)."""
    if obj is None or obj.data is None:
        return {"loose_edges": (), "edge_seams": {}, "edge_attrs": {}}
    from .anim_backup import attr_field_spec
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        loose = tuple((int(e.verts[0].index), int(e.verts[1].index)) for e in bm.edges if len(e.link_faces) == 0)
    finally:
        bm.free()
    edge_keys = [(min(int(e.vertices[0]), int(e.vertices[1])), max(int(e.vertices[0]), int(e.vertices[1]))) for e in mesh.edges]
    edge_seams = {ek: bool(getattr(e, "use_seam", False)) for ek, e in zip(edge_keys, mesh.edges) if getattr(e, "use_seam", False)}
    edge_attrs = {}
    n_e = len(edge_keys)
    for attr in getattr(mesh, "attributes", ()):
        if str(getattr(attr, "domain", "")) != "EDGE":
            continue
        aname = str(attr.name)
        if aname in (".edge_verts",):
            continue
        dtype_s = str(attr.data_type)
        if len(attr.data) != n_e:
            continue
        field, width, np_dt = attr_field_spec(dtype_s)
        if field is not None:
            buf = np.empty(n_e * width, dtype=np_dt)
            attr.data.foreach_get(field, buf)
            arr2d = buf.reshape(n_e, width)
            edge_attrs[aname] = ("vec", dtype_s, width, np_dt, field, {ek: arr2d[i].copy() for i, ek in enumerate(edge_keys)})
        else:
            def _detach(val):
                if isinstance(val, (bytes, bytearray)):
                    return bytes(val)
                if isinstance(val, (str, int, float, bool)) or val is None:
                    return val
                try:
                    it = iter(val)
                except TypeError:
                    return val
                return tuple(_detach(x) for x in it)
            raw_map = {ek: _detach(getattr(attr.data[i], "value", None)) for i, ek in enumerate(edge_keys)}
            edge_attrs[aname] = ("raw", dtype_s, 0, None, None, raw_map)
    return {"loose_edges": loose, "edge_seams": edge_seams, "edge_attrs": edge_attrs}


def _restore_loose_edges_in_place(obj, orig_snap):
    """Re-add deleted loose sewing edges & restore ALL EDGE attributes/flags in-place WITHOUT touching shape keys, drivers, or NLA."""
    if obj is None or obj.data is None or not orig_snap:
        return
    mesh = obj.data
    orig_loose = orig_snap.get("loose_edges") if isinstance(orig_snap, dict) else orig_snap
    edge_seams = orig_snap.get("edge_seams") if isinstance(orig_snap, dict) else {}
    edge_attrs = orig_snap.get("edge_attrs") if isinstance(orig_snap, dict) else {}
    if orig_loose:
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            nv = len(bm.verts)
            changed = False
            for a, b in orig_loose:
                if 0 <= a < nv and 0 <= b < nv and a != b:
                    if bm.edges.get((bm.verts[a], bm.verts[b])) is None:
                        bm.edges.new((bm.verts[a], bm.verts[b]))
                        changed = True
            if changed:
                bm.to_mesh(mesh)
        finally:
            bm.free()
    cur_keys = [(min(int(e.vertices[0]), int(e.vertices[1])), max(int(e.vertices[0]), int(e.vertices[1]))) for e in mesh.edges]
    if edge_seams:
        for ek, e in zip(cur_keys, mesh.edges):
            if hasattr(e, "use_seam"):
                e.use_seam = bool(edge_seams.get(ek, False))
    n_e = len(cur_keys)
    for aname, rec in (edge_attrs or {}).items():
        mode_k, dtype_s, width, np_dt, field, val_map = rec
        attr = mesh.attributes.get(aname)
        if attr is None:
            attr = mesh.attributes.new(name=aname, type=dtype_s, domain="EDGE")
        if len(attr.data) != n_e:
            continue
        if mode_k == "vec":
            dst = np.zeros((n_e, width), dtype=np_dt)
            for i, ek in enumerate(cur_keys):
                v = val_map.get(ek)
                if v is not None:
                    dst[i] = v
            attr.data.foreach_set(field, dst.ravel())
        else:
            mat_cls = None
            if dtype_s == "FLOAT4X4":
                try:
                    from mathutils import Matrix as _Mat
                    mat_cls = _Mat
                except ImportError:
                    mat_cls = None
            for i, ek in enumerate(cur_keys):
                if ek in val_map and val_map[ek] is not None:
                    v_out = mat_cls(val_map[ek]) if (mat_cls is not None and isinstance(val_map[ek], tuple)) else val_map[ek]
                    attr.data[i].value = v_out
    mesh.update()


def _abort_deferred_air_commits(commits):
    for rec, _sc in list(commits or ()):
        if isinstance(rec, dict) and callable(rec.get("abort")):
            try: rec["abort"]()
            except Exception: pass
    if isinstance(commits, list):
        commits.clear()


def _commit_deferred_air_commits(commits):
    for rec, sc in list(commits or ()):
        if not isinstance(rec, dict):
            continue
        c_fn = rec.get("commit")
        def _record_meta(_sc=sc, _path=rec.get("path")):
            if _sc is not None and _path:
                from ..airflow.ops import record_scene_cache_path
                record_scene_cache_path(_sc, _path)
        if callable(c_fn):
            if _supports_kwarg(c_fn, "after_replace"):
                c_fn(after_replace=_record_meta)
            else:
                c_fn()
                _record_meta()
        else:
            _record_meta()
    if isinstance(commits, list):
        commits.clear()


def _update_target_sim_meta(t_obj, *, bake_u=None, cpath_out=None, sk_written=None, loose_removed=None):
    """Keep persisted DEFORMABLE_META_PROP fields (bake mode, cache path, shape keys, loose_edges_removed) in sync."""
    from ...deformable_solver_spec import DEFORMABLE_META_PROP
    if t_obj is None or t_obj.data is None or DEFORMABLE_META_PROP not in t_obj.data:
        return
    try:
        tmeta = json.loads(str(t_obj.data[DEFORMABLE_META_PROP]))
        if not isinstance(tmeta, dict):
            return
        if bake_u is not None:
            tmeta["bake_mode"], tmeta["bake_mode_effective"] = bake_u, bake_u
        if sk_written is not None:
            tmeta["shape_keys_written"] = int(sk_written)
        if cpath_out:
            tmeta["cache_path"] = cpath_out
        if loose_removed is not None:
            tmeta["loose_edges_removed"] = int(tmeta.get("loose_edges_removed", 0)) + int(loose_removed)
        t_obj.data[DEFORMABLE_META_PROP] = json.dumps(tmeta)
    except (ValueError, TypeError):
        pass


def _supports_kwarg(fn, name):
    import inspect
    try:
        sig = inspect.signature(fn)
        return name in sig.parameters or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    except (TypeError, ValueError):
        return False
