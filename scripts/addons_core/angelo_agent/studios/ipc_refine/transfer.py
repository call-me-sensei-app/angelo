# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preflight refusal checks & lossless attribute/edge/seam/trim transfer for Adaptive IPC Refinement."""

import json

import bmesh
import numpy as np

from .anim_backup import (
    apply_sk_props as _apply_sk_props,
    is_sim_shape_key_name as _is_sim_sk_name,
    is_sim_shape_key_path as _is_sim_shape_key_path,
    read_uv_pin_per_tri as _read_uv_pin_per_tri,
    transfer_uv_pins as _transfer_uv_pins,
)
from .backup import (  # noqa: F401
    _attr_field_spec,
    _is_custom_attr,
    _mesh_digest,
    _read_attr_array,
    capture_coarse_backup,
    is_unsupported_authored_attr,
    iter_action_fcurves as _iter_action_fcurves,
    restore_coarse_mesh,
    snapshot_coarse_backup_blob,
)
from .spec import REFINE_META_PROP, UNSUPPORTED_REFINE_MODIFIERS

_DEFAULT_PIN_GROUPS = frozenset({"Pin", "pin", "angelo_pin", "angelo_waist_hold"})


def _is_verified_owned_fv_modifier(obj, mod):
    """Return True strictly when ``mod`` is an Angelo-owned Finished View modifier (never artist-authored)."""
    from ..tailor.finished_view_seams import preflight_finished_view_ownership, read_fv_meta
    from ..tailor.spec import FINISHED_VIEW_SOLIDIFY_NAME
    if mod.name != FINISHED_VIEW_SOLIDIFY_NAME or mod.type != "SOLIDIFY":
        return False
    meta = read_fv_meta(obj.data)
    if meta.get("owned_solidify_mod") != FINISHED_VIEW_SOLIDIFY_NAME:
        return False
    try:
        preflight_finished_view_ownership(obj, check_attrs=False)
        return True
    except ValueError:
        return False


def _canonical_loop_tris(mesh):
    """Extract canonical Blender loop-triangle triangulation `(tris, tri_loops, tri_src_poly)` matching Blender 5.3."""
    if hasattr(mesh, "calc_loop_triangles"):
        mesh.calc_loop_triangles()
        lts = mesh.loop_triangles
        tris = [[int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])] for lt in lts]
        t_loops = [(int(lt.loops[0]), int(lt.loops[1]), int(lt.loops[2])) for lt in lts]
        t_polys = [int(lt.polygon_index) for lt in lts]
        return tris, t_loops, t_polys
    tris, t_loops, t_polys = [], [], []
    for pi, p in enumerate(mesh.polygons):
        vs = [int(v) for v in p.vertices]
        ls = [int(li) for li in p.loop_indices]
        for k in range(1, len(vs) - 1):
            tris.append([vs[0], vs[k], vs[k + 1]])
            t_loops.append((ls[0], ls[k], ls[k + 1]))
            t_polys.append(pi)
    return tris, t_loops, t_polys


def preflight_refine_target(obj):
    """Validate refinement eligibility BEFORE pass 1 (refuses unsafe stacks, singular transforms, shared/linked, animated keys, non-manifold)."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Adaptive IPC refinement requires a valid MESH object")
    mesh = obj.data
    if obj.library is not None or mesh.library is not None:
        raise ValueError(f"Refinement refused: {obj.name!r} is linked from an external library")
    if mesh.users > 1:
        raise ValueError(f"Refinement refused: mesh {mesh.name!r} is shared by {mesh.users} objects")
    if len(mesh.vertices) < 3 or len(mesh.polygons) < 1:
        raise ValueError(f"Refinement refused: {obj.name!r} has insufficient geometry")
    mw3 = np.array(obj.matrix_world, dtype=np.float64)[:3, :3]
    if not np.all(np.isfinite(mw3)) or abs(float(np.linalg.det(mw3))) < 1e-12:
        raise ValueError(f"Refinement refused: {obj.name!r} has a singular or non-finite world transform")

    for mod in obj.modifiers:
        if mod.type in UNSUPPORTED_REFINE_MODIFIERS and not _is_verified_owned_fv_modifier(obj, mod):
            raise ValueError(f"Refinement refused: unsupported modifier {mod.name!r} ({mod.type}) on {obj.name!r}; apply or disable geometry-changing/bound modifiers first")
    for attr in mesh.attributes:
        if is_unsupported_authored_attr(mesh, attr):
            raise ValueError(
                f"Refinement refused: unsupported authored {attr.domain}/{attr.data_type} "
                f"attribute {attr.name!r} on {obj.name!r}"
            )
    m_ad = getattr(mesh, "animation_data", None)
    if m_ad is not None and (getattr(m_ad, "action", None) is not None or len(getattr(m_ad, "drivers", ()) or ()) > 0 or len(getattr(m_ad, "nla_tracks", ()) or ()) > 0):
        raise ValueError(f"Refinement refused: {obj.name!r} mesh has animation_data (action/drivers/NLA) that cannot be remapped")
    if mesh.shape_keys is not None:
        if not bool(getattr(mesh.shape_keys, "use_relative", True)):
            raise ValueError(f"Refinement refused: {obj.name!r} uses absolute (non-relative) shape keys")
        ad = getattr(mesh.shape_keys, "animation_data", None)
        if ad is not None:
            if len(getattr(ad, "nla_tracks", ()) or ()) > 0:
                raise ValueError(f"Refinement refused: {obj.name!r} has shape-key NLA tracks that cannot be remapped")
            for drv in (getattr(ad, "drivers", None) or ()):
                raise ValueError(f"Refinement refused: {obj.name!r} has driven shape key ({drv.data_path!r}) that cannot be remapped")
            slot_h = getattr(getattr(ad, "action_slot", None), "handle", None)
            for fc in _iter_action_fcurves(getattr(ad, "action", None), slot_handle=slot_h):
                if not _is_sim_shape_key_path(getattr(fc, "data_path", "")):
                    raise ValueError(f"Refinement refused: {obj.name!r} has animated shape key ({fc.data_path!r}) that would be lost")

    # Check non-manifold edges directly on polygons & degenerate areas on canonical loop_triangles.
    edge_face_cnt = {}
    for p in mesh.polygons:
        vs, m = p.vertices, len(p.vertices)
        for i in range(m):
            a, b = int(vs[i]), int(vs[(i + 1) % m])
            ek = (a, b) if a < b else (b, a)
            edge_face_cnt[ek] = edge_face_cnt.get(ek, 0) + 1
    non_man = sum(1 for c in edge_face_cnt.values() if c > 2)
    if non_man > 0:
        raise ValueError(f"Refinement refused: {obj.name!r} has {non_man} non-manifold edges (>2 faces)")
    tris, _t_loops, _t_polys = _canonical_loop_tris(mesh)
    n_v = len(mesh.vertices)
    co = np.empty(n_v * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    pts = co.reshape(n_v, 3).astype(np.float64)
    if tris:
        t_np = np.asarray(tris, dtype=np.int32)
        a2 = np.linalg.norm(np.cross(pts[t_np[:, 1]] - pts[t_np[:, 0]], pts[t_np[:, 2]] - pts[t_np[:, 0]]), axis=1)
        degen = int(np.sum(a2 < 2e-12))
    else:
        degen = 0
    if degen > 0:
        raise ValueError(f"Refinement refused: {obj.name!r} has {degen} degenerate zero-area triangles")
    return {"ok": True, "verts": n_v, "tris": len(tris)}


from .seam_transfer import (  # noqa: E402, F401
    remap_barycentric_to_child_tri as _remap_barycentric_to_child_tri,
    update_garment_metadata as _update_garment_metadata,
)


def apply_refined_mesh_with_transfer(
    obj, sub_res, *, local_from_world=None, pin_groups=None, rebuild_finished_view=True, pre_suspended_fv=None,
):
    """Replace ``obj.data`` triangulation with conforming refined mesh, transferring ALL geometry attributes & metadata."""
    from ..tailor.finished_view import rebuild_finished_view_after_refine, suspend_finished_view_for_refine
    fv_saved = pre_suspended_fv if pre_suspended_fv is not None else suspend_finished_view_for_refine(obj)
    mesh = obj.data
    n_v0 = len(mesh.vertices)
    new_verts_w = np.asarray(sub_res["verts"], dtype=np.float64)
    new_tris = np.asarray(sub_res["tris"], dtype=np.int32)
    midpoints = list(sub_res["midpoints"])
    parent_tri = np.asarray(sub_res["parent_tri"], dtype=np.int32)
    new_seam_pairs = list(sub_res.get("new_seam_pairs") or ())
    n_v_new = len(new_verts_w)

    if local_from_world is not None:
        r_inv_t, t_inv = local_from_world
        new_verts_l = new_verts_w @ r_inv_t + t_inv
    else:
        inv_mw = np.array(obj.matrix_world.inverted(), dtype=np.float64)
        new_verts_l = new_verts_w @ inv_mw[:3, :3].T + inv_mw[:3, 3]

    # Collect loose sewing edges, seam/sharp flags, and FACE/POINT custom attributes (skipping angelo_fv_*).
    poly_edge_set = set()
    for p in mesh.polygons:
        vs, m = p.vertices, len(p.vertices)
        for i in range(m):
            a, b = int(vs[i]), int(vs[(i + 1) % m])
            poly_edge_set.add((a, b) if a < b else (b, a))
    orig_loose, orig_edge_flags = [], {}
    sharp_flags = None
    se_attr = mesh.attributes.get("sharp_edge")
    if se_attr is not None and se_attr.domain == "EDGE" and len(se_attr.data) == len(mesh.edges):
        sharp_flags = np.empty(len(mesh.edges), dtype=np.bool_)
        se_attr.data.foreach_get("value", sharp_flags)
    for ei, e in enumerate(mesh.edges):
        a, b = int(e.vertices[0]), int(e.vertices[1])
        ek = (a, b) if a < b else (b, a)
        if ek not in poly_edge_set:
            orig_loose.append([a, b])
        is_sh = bool(sharp_flags[ei]) if sharp_flags is not None else False
        if e.use_seam or is_sh:
            orig_edge_flags[ek] = (bool(e.use_seam), is_sh)

    from ..tailor.finished_view_seams import read_fv_meta
    fv_owned_attrs = set(read_fv_meta(mesh).get("owned_attrs") or ())
    orig_face_attrs, orig_point_attrs = {}, {}
    for attr in mesh.attributes:
        # Skip ONLY strictly verified Angelo-owned Finished View attributes (NEVER artist-authored angelo_fv_* attrs!).
        if not _is_custom_attr(mesh, attr) or str(attr.name) in fv_owned_attrs:
            continue
        arr = _read_attr_array(attr)
        if arr is None:
            continue
        if attr.domain == "FACE":
            orig_face_attrs[attr.name] = (str(attr.data_type), arr)
        elif attr.domain == "POINT":
            orig_point_attrs[attr.name] = (str(attr.data_type), arr)

    # Canonical loop_triangles provenance (exact match with preflight & _extract_world_tris_and_verts!).
    old_tris, old_tri_loops, orig_tri_src_poly = _canonical_loop_tris(mesh)
    orig_mat_idx = [int(mesh.polygons[pi].material_index) for pi in orig_tri_src_poly]
    orig_smooth = [bool(mesh.polygons[pi].use_smooth) for pi in orig_tri_src_poly]
    uv_names = [(uv.name, bool(uv.active), bool(uv.active_render)) for uv in mesh.uv_layers]
    orig_uv_per_tri, orig_uv_pin_per_tri = {}, {}
    n_l0 = len(mesh.loops)
    for uvn, _act, _act_r in uv_names:
        uv_lay = mesh.uv_layers.get(uvn)
        if uv_lay is not None and n_l0 > 0:
            ubuf = np.empty(n_l0 * 2, dtype=np.float32)
            uv_lay.data.foreach_get("uv", ubuf)
            u2 = ubuf.reshape(n_l0, 2)
            orig_uv_per_tri[uvn] = [
                {int(old_tris[ti][k]): (float(u2[old_tri_loops[ti][k], 0]), float(u2[old_tri_loops[ti][k], 1])) for k in range(3)}
                for ti in range(len(old_tris))
            ]
        pn_a = mesh.attributes.get(f".pn.{uvn}")
        if pn_a is not None and str(pn_a.domain) == "CORNER" and str(pn_a.data_type) == "BOOLEAN" and len(pn_a.data) == n_l0 and n_l0 > 0:
            pbuf = np.empty(n_l0, dtype=np.bool_)
            pn_a.data.foreach_get("value", pbuf)
            orig_uv_pin_per_tri[uvn] = [
                {int(old_tris[ti][k]): bool(pbuf[old_tri_loops[ti][k]]) for k in range(3)}
                for ti in range(len(old_tris))
            ]

    # O(V * k) vertex group extraction instead of O(G * V) exception probes.
    vg_data = []
    if obj.vertex_groups:
        vg_by_idx = {vg.index: i for i, vg in enumerate(obj.vertex_groups)}
        vg_arrays = [np.zeros(n_v0, dtype=np.float64) for _ in obj.vertex_groups]
        if n_v0 > 0 and hasattr(mesh.vertices[0], "groups"):
            for vi, v in enumerate(mesh.vertices):
                for g in v.groups:
                    slot = vg_by_idx.get(g.group)
                    if slot is not None:
                        vg_arrays[slot][vi] = float(g.weight)
        else:
            for i, vg in enumerate(obj.vertex_groups):
                for vi in range(n_v0):
                    try: vg_arrays[i][vi] = float(vg.weight(vi))
                    except RuntimeError: pass
        vg_data = [(vg.name, bool(vg.lock_weight), vg_arrays[i]) for i, vg in enumerate(obj.vertex_groups)]

    preserved_keys, sk_use_rel, ref_key_name = [], True, "Basis"
    if mesh.shape_keys is not None:
        sk_use_rel = bool(mesh.shape_keys.use_relative)
        for ki, kb in enumerate(mesh.shape_keys.key_blocks):
            if ki == 0:
                ref_key_name = str(kb.name)
            if not _is_sim_sk_name(kb.name):
                kbuf = np.empty(n_v0 * 3, dtype=np.float32)
                kb.data.foreach_get("co", kbuf)
                preserved_keys.append({
                    "is_ref": (ki == 0), "name": kb.name, "value": float(kb.value),
                    "slider_min": float(kb.slider_min), "slider_max": float(kb.slider_max),
                    "mute": bool(kb.mute), "interpolation": str(kb.interpolation),
                    "vertex_group": str(kb.vertex_group),
                    "relative_key": (kb.relative_key.name if kb.relative_key is not None else ""),
                    "coords": kbuf.reshape(n_v0, 3).astype(np.float64),
                })
        for kb in list(mesh.shape_keys.key_blocks)[::-1]:
            obj.shape_key_remove(kb)

    mesh.clear_geometry()
    mesh.from_pydata(new_verts_l.tolist(), [], new_tris.tolist())
    # Re-add original loose sewing edges + newly generated midpoint loose sewing edges when original had loose seams.
    extra_loose = list(orig_loose)
    if orig_loose and new_seam_pairs:
        extra_loose.extend([int(a), int(b)] for a, b in new_seam_pairs)
    if extra_loose:
        bm_l = bmesh.new()
        bm_l.from_mesh(mesh)
        bm_l.verts.ensure_lookup_table()
        for a, b in extra_loose:
            if 0 <= a < len(bm_l.verts) and 0 <= b < len(bm_l.verts) and a != b:
                if bm_l.edges.get((bm_l.verts[a], bm_l.verts[b])) is None:
                    bm_l.edges.new((bm_l.verts[a], bm_l.verts[b]))
        bm_l.to_mesh(mesh)
        bm_l.free()
    mesh.update()

    # Restore seam/sharp flags on original edges & inherited half-edges of split edges.
    mid_parents = {int(new_vi): (int(a), int(b)) for new_vi, a, b in midpoints}
    sharp_new = np.zeros(len(mesh.edges), dtype=np.bool_)
    any_sharp = False
    for ei, e in enumerate(mesh.edges):
        a, b = int(e.vertices[0]), int(e.vertices[1])
        ek = (a, b) if a < b else (b, a)
        flags = orig_edge_flags.get(ek)
        if flags is None:
            for end_orig, end_mid in ((a, b), (b, a)):
                if end_mid in mid_parents:
                    pa, pb = mid_parents[end_mid]
                    if end_orig in (pa, pb):
                        flags = orig_edge_flags.get((min(pa, pb), max(pa, pb)))
                        break
        if flags is not None:
            e.use_seam = flags[0]
            if flags[1]:
                sharp_new[ei] = True
                any_sharp = True
    if any_sharp:
        se_a = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
        se_a.data.foreach_set("value", sharp_new)

    for new_ti, pti in enumerate(parent_tri):
        ipti = int(pti)
        if 0 <= ipti < len(orig_mat_idx) and new_ti < len(mesh.polygons):
            mesh.polygons[new_ti].material_index = orig_mat_idx[ipti]
            mesh.polygons[new_ti].use_smooth = orig_smooth[ipti]

    for uvn, u_act, u_act_r in uv_names:
        tri_uvs = orig_uv_per_tri.get(uvn)
        if tri_uvs is None:
            continue
        uv_layer = mesh.uv_layers.new(name=uvn)
        uv_layer.active = u_act
        uv_layer.active_render = u_act_r
        for new_ti, poly in enumerate(mesh.polygons):
            pti = int(parent_tri[new_ti]) if new_ti < len(parent_tri) else 0
            pmap = tri_uvs[pti] if 0 <= pti < len(tri_uvs) else {}
            for li in poly.loop_indices:
                vi = int(mesh.loops[li].vertex_index)
                if vi in pmap:
                    uv_layer.data[li].uv = pmap[vi]
                elif vi in mid_parents:
                    pa, pb = mid_parents[vi]
                    ua, ub = pmap.get(pa, (0.0, 0.0)), pmap.get(pb, (0.0, 0.0))
                    uv_layer.data[li].uv = (0.5 * (ua[0] + ub[0]), 0.5 * (ua[1] + ub[1]))
    _transfer_uv_pins(mesh, orig_uv_pin_per_tri, parent_tri, mid_parents)

    # Transfer FACE custom attributes (including angelo_panel_id!) and POINT custom attributes.
    n_t_new = len(mesh.polygons)
    for aname, (dtype_s, arr) in orig_face_attrs.items():
        field, width, np_dt = _attr_field_spec(dtype_s)
        if field is None:
            continue
        old_a = mesh.attributes.get(aname)
        if old_a is not None:
            mesh.attributes.remove(old_a)
        a_new = mesh.attributes.new(name=aname, type=dtype_s, domain="FACE")
        src2d = arr.reshape(-1, width)
        dst2d = np.zeros((n_t_new, width), dtype=np_dt)
        for new_ti in range(n_t_new):
            pti = int(parent_tri[new_ti]) if new_ti < len(parent_tri) else 0
            sp = orig_tri_src_poly[pti] if 0 <= pti < len(orig_tri_src_poly) else 0
            if 0 <= sp < len(src2d):
                dst2d[new_ti] = src2d[sp]
        a_new.data.foreach_set(field, dst2d.ravel())

    for aname, (dtype_s, arr) in orig_point_attrs.items():
        field, width, np_dt = _attr_field_spec(dtype_s)
        if field is None:
            continue
        old_a = mesh.attributes.get(aname)
        if old_a is not None:
            mesh.attributes.remove(old_a)
        a_new = mesh.attributes.new(name=aname, type=dtype_s, domain="POINT")
        src2d = arr.reshape(-1, width)
        dst2d = np.zeros((n_v_new, width), dtype=np_dt)
        if len(src2d) >= n_v0:
            dst2d[:n_v0] = src2d[:n_v0]
            for new_vi, pa, pb in midpoints:
                if np.issubdtype(np_dt, np.floating):
                    dst2d[new_vi] = 0.5 * (src2d[pa] + src2d[pb])
                elif np_dt == np.bool_:
                    dst2d[new_vi] = src2d[pa] & src2d[pb]
                else:
                    dst2d[new_vi] = src2d[pa]
        a_new.data.foreach_set(field, dst2d.ravel())

    # Transfer vertex groups preserving exact > 0.0 float weights & lock_weight (explicit pin_groups only!).
    pin_set = frozenset(pin_groups) if pin_groups is not None else _DEFAULT_PIN_GROUPS
    for vg_name, vg_lock, old_w in vg_data:
        vg = obj.vertex_groups.get(vg_name) or obj.vertex_groups.new(name=vg_name)
        vg.lock_weight = vg_lock
        is_pin = (vg_name in pin_set)
        new_w = np.zeros(n_v_new, dtype=np.float64)
        new_w[:n_v0] = old_w
        for new_vi, a, b in midpoints:
            if is_pin:
                new_w[new_vi] = min(old_w[a], old_w[b]) if (old_w[a] > 0.5 and old_w[b] > 0.5) else 0.0
            else:
                new_w[new_vi] = 0.5 * (old_w[a] + old_w[b])
        for vi in range(n_v_new):
            if new_w[vi] > 0.0:
                vg.add([vi], float(new_w[vi]), "REPLACE")

    if preserved_keys:
        ref_kb = obj.shape_key_add(name=ref_key_name, from_mix=False)
        created_kbs = {}
        for krec in preserved_keys:
            if krec.get("is_ref"):
                _apply_sk_props(ref_kb, krec)
                continue
            kcoords = krec["coords"]
            ext = np.zeros((n_v_new, 3), dtype=np.float64)
            ext[:n_v0] = kcoords
            for new_vi, a, b in midpoints:
                ext[new_vi] = 0.5 * (kcoords[a] + kcoords[b])
            kb = obj.shape_key_add(name=krec["name"], from_mix=False)
            _apply_sk_props(kb, krec)
            kb.data.foreach_set("co", ext.astype(np.float32).ravel())
            created_kbs[kb.name] = (kb, krec["relative_key"])
        if mesh.shape_keys is not None:
            mesh.shape_keys.use_relative = sk_use_rel
            for _kn, (kb, rname) in created_kbs.items():
                if rname and rname in mesh.shape_keys.key_blocks:
                    kb.relative_key = mesh.shape_keys.key_blocks[rname]

    _update_garment_metadata(mesh, midpoints, new_seam_pairs, old_tris, new_tris, parent_tri)
    mesh.update()
    if rebuild_finished_view and fv_saved:
        rebuild_finished_view_after_refine(obj, fv_saved)
        mesh.update()
    ref_meta = {
        "refined": True, "orig_verts": n_v0, "new_verts": n_v_new, "new_tris": len(new_tris),
        "edges_split": len(midpoints), "new_seam_pairs": len(new_seam_pairs),
        "finished_view_rebuilt": bool(rebuild_finished_view and fv_saved),
        "post_refine_digest": _mesh_digest(obj),
    }
    mesh[REFINE_META_PROP] = json.dumps(ref_meta, sort_keys=True)
    return ref_meta
