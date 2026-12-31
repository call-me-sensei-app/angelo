# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Authorized closed-seam merge-class resolution for Garment Studio Finished View."""

import json
import numpy as np

from .spec import (
    ATTR_FV_MERGE_ID,
    ATTR_FV_MERGE_SEL,
    ATTR_FV_MERGE_TOL,
    ATTR_FV_PLIES,
    ATTR_FV_SEAM_GROOVE,
    ATTR_FV_STITCH_DENT,
    FINISHED_VIEW_MAT_MOD_NAME,
    FINISHED_VIEW_META_PROP,
    FINISHED_VIEW_MOD_NAME,
    FINISHED_VIEW_SOLIDIFY_NAME,
    FV_RIM_VG,
    FV_SHELL_VG,
    SEAM_ALLOWANCE_PHYSICS,
    TAILOR_META_PROP,
    TOPSTITCH_META_PROP,
)

FV_ATTR_SPECS = (
    (ATTR_FV_MERGE_ID, "POINT", "INT"),
    (ATTR_FV_MERGE_SEL, "POINT", "BOOLEAN"),
    (ATTR_FV_MERGE_TOL, "POINT", "FLOAT"),
    (ATTR_FV_SEAM_GROOVE, "POINT", "FLOAT"),
    (ATTR_FV_STITCH_DENT, "POINT", "FLOAT"),
    (ATTR_FV_PLIES, "POINT", "FLOAT"),
)
FV_OWNED_ATTRS = tuple(spec[0] for spec in FV_ATTR_SPECS)


def read_fv_meta(mesh):
    if mesh is None or FINISHED_VIEW_META_PROP not in mesh:
        return {}
    try:
        val = json.loads(str(mesh[FINISHED_VIEW_META_PROP]))
        return val if isinstance(val, dict) else {}
    except (ValueError, TypeError):
        return {}


def solidify_ownership_sig(sol):
    if sol is None or getattr(sol, "type", "") != "SOLIDIFY":
        return None
    return [
        round(float(sol.thickness), 6), round(float(sol.offset), 4),
        bool(sol.use_even_offset), bool(sol.use_rim),
        int(sol.material_offset), int(sol.material_offset_rim),
        str(sol.vertex_group), bool(sol.invert_vertex_group),
        round(float(sol.thickness_vertex_group), 4),
        str(getattr(sol, "shell_vertex_group", "")),
        str(getattr(sol, "rim_vertex_group", "")),
    ]


def preflight_finished_view_ownership(obj, *, check_attrs=True):
    """Refuse to overwrite or claim artist-authored modifiers OR attributes sharing Finished View names."""
    meta = read_fv_meta(obj.data)
    for m_name in (FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_MAT_MOD_NAME):
        m_gn = obj.modifiers.get(m_name)
        if m_gn is not None:
            ng = m_gn.node_group if m_gn.type == "NODES" else None
            if m_gn.type != "NODES" or ng is None or not bool(ng.get("angelo_finished_view_gn")):
                raise ValueError(
                    f"Finished View refused: modifier {m_name!r} on {obj.name!r} "
                    "is artist-authored (not Angelo-owned); rename or remove it first"
                )
    m_sol = obj.modifiers.get(FINISHED_VIEW_SOLIDIFY_NAME)
    if m_sol is not None:
        sol_owned = (meta.get("owned_solidify_mod") == FINISHED_VIEW_SOLIDIFY_NAME)
        sig_exp = meta.get("owned_solidify_sig")
        sig_cur = solidify_ownership_sig(m_sol)
        sig_ok = (sig_exp is not None) and (sig_cur == sig_exp or sig_cur[:9] == sig_exp)
        if m_sol.type != "SOLIDIFY" or not sol_owned or not sig_ok:
            raise ValueError(
                f"Finished View refused: modifier {FINISHED_VIEW_SOLIDIFY_NAME!r} on {obj.name!r} "
                "is artist-authored (not Angelo-owned); rename or remove it first"
            )
    if check_attrs:
        owned_attrs = set(meta.get("owned_attrs") or ())
        for aname, exp_dom, exp_dt in FV_ATTR_SPECS:
            a = obj.data.attributes.get(aname)
            if a is not None:
                if aname not in owned_attrs or str(a.domain) != exp_dom or str(a.data_type) != exp_dt:
                    raise ValueError(
                        f"Finished View refused: attribute {aname!r} ({a.domain}/{a.data_type}) on {obj.name!r} "
                        "is artist-authored (not Angelo-owned); rename or remove it first"
                    )
        owned_vgs = set(meta.get("owned_vgs") or ())
        for vg_n in (FV_SHELL_VG, FV_RIM_VG):
            if vg_n in obj.vertex_groups and vg_n not in owned_vgs:
                raise ValueError(
                    f"Finished View refused: vertex group {vg_n!r} on {obj.name!r} "
                    "is artist-authored (not Angelo-owned); rename or remove it first"
                )


def snapshot_fv_attrs(mesh):
    snap_attrs = {}
    for aname in FV_OWNED_ATTRS:
        a = mesh.attributes.get(aname)
        if a is None:
            continue
        dt, n = str(a.data_type), len(a.data)
        np_dt = np.int32 if dt == "INT" else (np.bool_ if dt == "BOOLEAN" else np.float32)
        buf = np.empty(n, dtype=np_dt)
        if n > 0:
            a.data.foreach_get("value", buf)
        snap_attrs[aname] = (dt, str(a.domain), buf.tolist())
    return {
        "attrs": snap_attrs,
        "meta": mesh[FINISHED_VIEW_META_PROP] if FINISHED_VIEW_META_PROP in mesh else None,
    }


def restore_fv_attrs(mesh, snap):
    for aname in FV_OWNED_ATTRS:
        cur = mesh.attributes.get(aname)
        if aname not in snap["attrs"]:
            if cur is not None:
                mesh.attributes.remove(cur)
        else:
            dt, dom, vals = snap["attrs"][aname]
            if cur is not None and (str(cur.data_type) != dt or str(cur.domain) != dom):
                mesh.attributes.remove(cur)
                cur = None
            if cur is None:
                cur = mesh.attributes.new(name=aname, type=dt, domain=dom)
            if len(cur.data) == len(vals):
                cur.data.foreach_set("value", vals)
    if snap["meta"] is None:
        if FINISHED_VIEW_META_PROP in mesh:
            del mesh[FINISHED_VIEW_META_PROP]
    else:
        mesh[FINISHED_VIEW_META_PROP] = snap["meta"]


def _extract_excluded_seam_pairs(meta):
    from ...garment_darts import _NON_WELDABLE_KINDS, normalize_seam_pair_entry
    excluded = set()

    def _add(a, b):
        ia, ib = int(a), int(b)
        if ia != ib:
            excluded.add((ia, ib) if ia < ib else (ib, ia))

    for key in ("button_pairs", "zipper_pairs", "closure_pairs"):
        for item in (meta.get(key) or ()):
            norm = normalize_seam_pair_entry(item)
            if norm is not None:
                _add(norm[0], norm[1])
    sim_st, sim_k = list(meta.get("sim_stitches") or ()), list(meta.get("stitch_kinds") or ())
    for idx, pair in enumerate(sim_st):
        par_k = str(sim_k[idx]).upper() if idx < len(sim_k) else ""
        norm = normalize_seam_pair_entry(pair, fallback_kind=par_k)
        if norm is not None and (norm[2] in _NON_WELDABLE_KINDS or par_k in _NON_WELDABLE_KINDS):
            _add(norm[0], norm[1])
    for entry in (meta.get("seam_pairs") or ()):
        norm = normalize_seam_pair_entry(entry)
        if norm is not None and norm[2] in _NON_WELDABLE_KINDS:
            _add(norm[0], norm[1])
    for trec in (meta.get("tailor_seam_records") or {}).values():
        if isinstance(trec, dict) and str(trec.get("seam_kind") or "STITCH").upper() in _NON_WELDABLE_KINDS:
            for item in (trec.get("pairs") or ()):
                norm = normalize_seam_pair_entry(item)
                if norm is not None: _add(norm[0], norm[1])
    return excluded


def _evaluated_world_coords_unmodified(obj, depsgraph=None):
    """Read garment vertex world coordinates evaluated prior to Finished View modifiers (updating depsgraph!)."""
    mesh = obj.data
    n_v = len(mesh.vertices)
    muted = []
    for m in obj.modifiers:
        if m.name in (FINISHED_VIEW_MOD_NAME, FINISHED_VIEW_SOLIDIFY_NAME, FINISHED_VIEW_MAT_MOD_NAME) and m.show_viewport:
            m.show_viewport = False
            muted.append(m)
    try:
        if muted and depsgraph is not None and hasattr(depsgraph, "update"):
            depsgraph.update()
        ev = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
        me = ev.to_mesh()
        try:
            if len(me.vertices) == n_v:
                co = np.empty(n_v * 3, dtype=np.float32)
                me.vertices.foreach_get("co", co)
                mw = np.array(ev.matrix_world, dtype=np.float64)
                return co.reshape(n_v, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        finally:
            ev.to_mesh_clear()
    except Exception:
        pass
    finally:
        for m in muted:
            m.show_viewport = True
        if muted and depsgraph is not None and hasattr(depsgraph, "update"):
            depsgraph.update()
    co = np.empty(n_v * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    return co.reshape(n_v, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]


def _pick_medoid(members, coords):
    """Return the member vertex minimizing max distance to all other members (tie-break by lowest index)."""
    if len(members) <= 2:
        return min(members)
    return min(
        members,
        key=lambda r: (max(float(np.linalg.norm(coords[u] - coords[r])) for u in members), r),
    )


def _compute_authorized_seam_merge_classes(obj, *, closure_tol_m=0.015, depsgraph=None, base_plies=1):
    """Build exact per-vertex Merge ID, Selection & Tolerance strictly matching Blender GN evaluation."""
    mesh = obj.data
    n_v = len(mesh.vertices)
    merge_id = np.arange(n_v, dtype=np.int32)
    merge_sel = np.zeros(n_v, dtype=bool)
    groove_w = np.zeros(n_v, dtype=np.float32)
    plies_w = np.full(n_v, float(max(1, int(base_plies))), dtype=np.float32)

    meta = {}
    if "angelo_garment_pattern" in mesh:
        try:
            meta = json.loads(str(mesh["angelo_garment_pattern"]))
        except (ValueError, TypeError):
            meta = {}

    from ...garment_darts import filter_weldable_seam_pairs
    raw_pairs, _skipped = filter_weldable_seam_pairs(meta)
    excluded_pairs = _extract_excluded_seam_pairs(meta)
    coords = _evaluated_world_coords_unmodified(obj, depsgraph=depsgraph)

    parent = list(range(n_v))
    members_map = {vi: {vi} for vi in range(n_v)}

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _would_violate_exclusion(ra, rb):
        if not excluded_pairs:
            return False
        ma, mb = members_map[ra], members_map[rb]
        for va in ma:
            for vb in mb:
                ek = (va, vb) if va < vb else (vb, va)
                if ek in excluded_pairs:
                    return True
        return False

    def _would_exceed_closure_tol(ra, rb):
        tol = float(closure_tol_m)
        combined = members_map[ra] | members_map[rb]
        for va in members_map[ra]:
            for vb in members_map[rb]:
                if float(np.linalg.norm(coords[va] - coords[vb])) > tol:
                    return True
        # For >= 3-vertex clusters, enforce the EXACT SAME per-vertex medoid radius (0.5*tol) that GN evaluates!
        if len(combined) >= 3:
            med = _pick_medoid(combined, coords)
            half_tol = 0.5 * tol
            if any(float(np.linalg.norm(coords[u] - coords[med])) > half_tol for u in combined):
                return True
        return False

    closed_pairs, open_pairs, blocked_transitive = 0, 0, 0
    uniq_pairs = sorted({
        (min(int(p[0]), int(p[1])), max(int(p[0]), int(p[1])))
        for p in (raw_pairs or ())
        if len(p) >= 2 and 0 <= int(p[0]) < n_v and 0 <= int(p[1]) < n_v and int(p[0]) != int(p[1])
    })
    closed_list, open_list = [], []
    for a, b in uniq_pairs:
        dist = float(np.linalg.norm(coords[a] - coords[b]))
        if dist <= float(closure_tol_m):
            closed_list.append((round(dist, 9), a, b))
        else:
            open_list.append((round(dist, 9), a, b))

    for _dist, a, b in sorted(closed_list):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if _would_violate_exclusion(ra, rb) or _would_exceed_closure_tol(ra, rb):
                blocked_transitive += 1
                continue
            keep, drop = (ra, rb) if ra < rb else (rb, ra)
            parent[drop] = keep
            members_map[keep].update(members_map.pop(drop))
        closed_pairs += 1

    for _dist, a, b in sorted(open_list):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if _would_violate_exclusion(ra, rb):
                blocked_transitive += 1
                continue
            if len(members_map[ra]) == 1 and len(members_map[rb]) == 1:
                keep, drop = (ra, rb) if ra < rb else (rb, ra)
                parent[drop] = keep
                members_map[keep].update(members_map.pop(drop))
        open_pairs += 1

    merge_tol = np.full(n_v, float(closure_tol_m), dtype=np.float32)
    merged_classes = 0
    for _root, members in members_map.items():
        if len(members) >= 2:
            med = _pick_medoid(members, coords)
            cls_tol = float(closure_tol_m) if len(members) == 2 else (0.5 * float(closure_tol_m))
            # Exact unified GN predicate: vertex joins merge iff ||p[vi] - p[med]|| <= cls_tol!
            active_cnt = sum(1 for vi in members if float(np.linalg.norm(coords[vi] - coords[med])) <= cls_tol)
            if active_cnt >= 2:
                merged_classes += 1
            for vi in members:
                merge_id[vi] = int(med)
                merge_sel[vi] = True
                merge_tol[vi] = cls_tol
                groove_w[vi] = 1.0

    # Populate per-vertex ply count from Tailor seam allowances so GN ply relief reflects multi-ply seams!
    if TAILOR_META_PROP in mesh:
        try:
            tmeta = json.loads(str(mesh[TAILOR_META_PROP]))
            for entry in (tmeta.get("seam_allowances") or {}).values():
                phys = SEAM_ALLOWANCE_PHYSICS.get(str(entry.get("allowance_mode") or "NONE").upper())
                if phys is None:
                    continue
                ep = float(phys["plies"])
                for vi in (entry.get("seam_verts") or ()):
                    ivi = int(vi)
                    if 0 <= ivi < n_v:
                        plies_w[ivi] = max(plies_w[ivi], ep)
        except (ValueError, TypeError):
            pass

    dent_w = np.zeros(n_v, dtype=np.float32)
    if TOPSTITCH_META_PROP in mesh:
        try:
            st_lines = json.loads(str(mesh[TOPSTITCH_META_PROP]))
        except (ValueError, TypeError):
            st_lines = []
        for ln in (st_lines or ()):
            for idx_e, edge in enumerate(ln.get("edges") or ()):
                if len(edge) >= 2:
                    a, b = int(edge[0]), int(edge[1])
                    if 0 <= a < n_v:
                        dent_w[a] = max(dent_w[a], 1.0 if (idx_e % 2 == 0) else 0.45)
                    if 0 <= b < n_v:
                        dent_w[b] = max(dent_w[b], 0.45 if (idx_e % 2 == 0) else 1.0)
    else:
        dent_w = groove_w * 0.5

    return {
        "merge_id": merge_id,
        "merge_sel": merge_sel,
        "merge_tol": merge_tol,
        "groove_w": groove_w,
        "dent_w": dent_w,
        "plies_w": plies_w,
        "closed_pairs": closed_pairs,
        "open_pairs": open_pairs,
        "merged_classes": merged_classes,
        "blocked_transitive": blocked_transitive,
    }
