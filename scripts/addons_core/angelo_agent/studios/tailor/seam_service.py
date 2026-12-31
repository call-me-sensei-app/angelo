# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single canonical seam authoring & inspection service shared by Tailor UI, Seam Picker, Pattern Graph & AI Agents."""

import hashlib
import json

import numpy as np

from .allowance import set_seam_allowance_spec
from .seam_match import compute_seam_ease_metrics, suggest_matching_seams
from .spec import (
    DEFAULT_ALLOWANCE_WIDTH_MM,
    TAILOR_FIRST_START_KEY,
    TAILOR_FLAT_REST_KEY,
    TAILOR_META_PROP,
    TAILOR_WAIST_HOLD_PROP,
    TOPSTITCH_META_PROP,
    TRIM_TACK_META_PROP,
)


def compute_mesh_topology_revision(obj):
    """Deterministic full-mesh topology revision digest for safe seam-suggestion handle validation."""
    me = obj.data
    h = hashlib.sha256()
    h.update(f"v={len(me.vertices)};e={len(me.edges)};p={len(me.polygons)}|".encode("utf-8"))
    for poly in me.polygons:
        h.update(",".join(str(int(v)) for v in poly.vertices).encode("utf-8"))
        h.update(b";")
    return h.hexdigest()[:16]


def _read_json_list_or_dict(mesh, key, default):
    if mesh is None or key not in mesh:
        return default
    try:
        val = json.loads(str(mesh[key]))
        return val if isinstance(val, type(default)) else default
    except (ValueError, TypeError):
        return default


def _read_pattern_meta(mesh):
    return _read_json_list_or_dict(mesh, "angelo_garment_pattern", {})


def read_occupied_and_sewn_seams(obj):
    """Return ``(occupied_verts_set, sewn_pairs_list)`` for all existing seams and loose sewing edges."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return set(), []
    me = obj.data
    n_v = len(me.vertices)
    occ, pairs, seen_p = set(), [], set()
    meta = _read_pattern_meta(me)
    from ..ipc_refine.seam_transfer import pair_ab
    for key in ("seam_pairs", "sim_stitches"):
        for item in (meta.get(key) or ()):
            ab = pair_ab(item)
            if ab is not None and 0 <= ab[0] < n_v and 0 <= ab[1] < n_v and ab[0] != ab[1]:
                occ.add(ab[0]); occ.add(ab[1])
                ek = (min(ab[0], ab[1]), max(ab[0], ab[1]))
                if ek not in seen_p:
                    seen_p.add(ek); pairs.append(ek)
    poly_edges = set()
    for p in me.polygons:
        for a, b in p.edge_keys:
            poly_edges.add((a, b) if a < b else (b, a))
    for e in me.edges:
        a, b = int(e.vertices[0]), int(e.vertices[1])
        ek = (a, b) if a < b else (b, a)
        if ek not in poly_edges:
            occ.add(a); occ.add(b)
            if ek not in seen_p:
                seen_p.add(ek); pairs.append(ek)
    return occ, pairs


def read_occupied_seam_verts(obj):
    """Return set of vertex indices already bound to existing seams (`seam_pairs`, `sim_stitches`, or loose edges)."""
    return read_occupied_and_sewn_seams(obj)[0]


def _extract_world_verts_and_faces(obj):
    me = obj.data
    n = len(me.vertices)
    co = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    mw = np.array(obj.matrix_world, dtype=np.float64)
    verts_w = co.reshape(n, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
    faces = [list(p.vertices) for p in me.polygons]
    return verts_w, faces


def suggest_seams_canonical(
    obj,
    *,
    max_ease_pct=35.0,
    max_gap_m=0.45,
    max_suggestions=16,
    exclude_occupied=True,
    same_component=False,
):
    """Rank unsewn matching seams with deterministic handles, topology revision, and ease telemetry."""
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("SUGGEST_SEAMS requires a valid MESH garment object")
    verts_w, faces = _extract_world_verts_and_faces(obj)
    topo_rev = compute_mesh_topology_revision(obj)
    occ = read_occupied_seam_verts(obj) if exclude_occupied else set()
    raw_sugs = suggest_matching_seams(
        verts_w, faces, max_ease_pct=max_ease_pct, max_gap_m=max_gap_m,
        max_suggestions=max(int(max_suggestions) * 2, 32), same_component=same_component,
    )
    compact = []
    for s in raw_sugs:
        va, vb = list(s["verts_a"]), list(s["verts_b"])
        if not va or not vb or set(va) == set(vb):
            continue
        if occ:
            occ_a = sum(1 for v in va if v in occ) / max(1, len(va))
            occ_b = sum(1 for v in vb if v in occ) / max(1, len(vb))
            if occ_a >= 0.6 and occ_b >= 0.6:
                continue
        rev_tag = "R" if s["reversed"] else "F"
        handle = f"sug:{topo_rev[:8]}:{s['chain_a_id']}:{s['chain_b_id']}:{rev_tag}"
        compact.append({
            "suggestion_handle": handle,
            "topology_revision": topo_rev,
            "chain_a_id": s["chain_a_id"],
            "chain_b_id": s["chain_b_id"],
            "length_a_mm": s["length_a_mm"],
            "length_b_mm": s["length_b_mm"],
            "residual_mm": s["residual_mm"],
            "ease_pct": s["ease_pct"],
            "ease_band": s["ease_band"],
            "mean_gap_mm": s["mean_gap_mm"],
            "reversed": s["reversed"],
            "mutual_best": s["mutual_best"],
            "ambiguous": s["ambiguous"],
            "pair_count": len(s["seam_pairs"]),
            "verts_a": va,
            "verts_b": vb,
            "seam_pairs": [[int(a), int(b)] for a, b in s["seam_pairs"]],
        })
        if len(compact) >= int(max_suggestions):
            break
    return {
        "object": obj.name, "topology_revision": topo_rev, "occupied_vertex_count": len(occ),
        "suggestion_count": len(compact), "suggestions": compact,
        "green_count": sum(1 for s in compact if s["ease_band"] == "GREEN"),
        "amber_count": sum(1 for s in compact if s["ease_band"] == "AMBER"),
        "red_count": sum(1 for s in compact if s["ease_band"] == "RED"),
    }


def _pair_keys(items):
    from ..ipc_refine.seam_transfer import pair_ab
    out = set()
    for item in (items or ()):
        ab = pair_ab(item)
        if ab is not None:
            out.add((min(ab[0], ab[1]), max(ab[0], ab[1])))
    return out


def _dedupe_pairs(pairs, n_v):
    seen = set()
    out = []
    for p in (pairs or ()):
        if len(p) < 2:
            continue
        ia, ib = int(p[0]), int(p[1])
        if ia == ib or not (0 <= ia < n_v and 0 <= ib < n_v):
            raise ValueError(f"Seam vertex pair ({ia}, {ib}) out of range for mesh with {n_v} vertices")
        ek = (ia, ib) if ia < ib else (ib, ia)
        if ek not in seen:
            seen.add(ek)
            out.append([ia, ib])
    return out


def _collect_other_pair_owners(meta, records, exclude_sid):
    """Return ``{edge_key: owner_seam_id}`` for all remaining Tailor seams AND native Pattern Graph stitches."""
    from ..ipc_refine.seam_transfer import pair_ab
    ex = str(exclude_sid or "")
    owners = {}
    for oid, orec in (records or {}).items():
        if str(oid) != ex:
            for ek in _pair_keys(orec.get("pairs")):
                owners.setdefault(ek, str(oid))
    for p_k, id_k in (("sim_stitches", "stitch_seam_ids"), ("seam_pairs", "seam_pair_ids")):
        p_arr, id_arr = list(meta.get(p_k) or ()), list(meta.get(id_k) or ())
        for idx, p in enumerate(p_arr):
            ab = pair_ab(p)
            if ab is not None and idx < len(id_arr):
                oid = str(id_arr[idx] or "")
                if oid and oid != ex:
                    owners.setdefault((min(ab[0], ab[1]), max(ab[0], ab[1])), oid)
    return owners


def _filter_stitch_arrays(meta, key, id_key, extra_keys, drop_keys, target_sid, other_owners, keep_keys=(), owner_kinds=None):
    """Remove ``drop_keys`` from ``meta[key]`` while keeping parallel ID/kind/param arrays strictly synchronized."""
    from ..ipc_refine.seam_transfer import pair_ab
    arr = list(meta.get(key) or ())
    if not arr:
        return 0
    ids = list(meta.get(id_key) or ())
    has_ids = isinstance(meta.get(id_key), list) and len(ids) == len(arr)
    kinds = list(meta.get("stitch_kinds") or ()) if "stitch_kinds" in extra_keys else []
    has_kinds = bool(kinds) and len(kinds) == len(arr)
    tsid = str(target_sid or "")
    keep = []
    for idx, p in enumerate(arr):
        ab = pair_ab(p)
        ek = None if ab is None else (min(ab[0], ab[1]), max(ab[0], ab[1]))
        if ek is not None and ek in keep_keys: keep.append(True)
        elif ek is not None and ek in drop_keys: keep.append(False)
        elif tsid and has_ids and str(ids[idx]) == tsid:
            if ek is not None and ek in other_owners:
                new_own = other_owners[ek]
                ids[idx] = new_own
                if has_kinds and owner_kinds and new_own in owner_kinds: kinds[idx] = owner_kinds[new_own]
                keep.append(True)
            else: keep.append(False)
        else: keep.append(True)
    if has_ids: meta[id_key] = ids
    if has_kinds: meta["stitch_kinds"] = kinds
    meta[key] = [p for p, k in zip(arr, keep) if k]
    for ak in (id_key, *extra_keys):
        if isinstance(meta.get(ak), list) and len(meta[ak]) == len(keep):
            meta[ak] = [v for v, k in zip(meta[ak], keep) if k]
    return len(arr) - len(meta[key])


def apply_seam_canonical(
    obj,
    *,
    seam_pairs=None,
    verts_a=None,
    verts_b=None,
    reversed_b=False,
    suggestion_handle=None,
    expected_revision=None,
    seam_id=None,
    seam_kind="STITCH",
    allowance_mode=None,
    allowance_width_mm=None,
    allowance_side="BOTH",
    seam_fold_deg=None,
    fold_direction="OUTWARD",
    fold_stiffness_mult=10.0,
):
    """Atomically commit a Tailor seam across seam_pairs, sim_stitches, pattern_graph, and optional allowance."""
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("APPLY_SEAM requires a valid MESH garment object")
    me = obj.data
    n_v = len(me.vertices)
    cur_rev = compute_mesh_topology_revision(obj)
    if expected_revision and str(expected_revision) != cur_rev:
        raise ValueError(
            f"Stale topology revision ({expected_revision!r} != {cur_rev!r}) on {obj.name!r}; re-run SUGGEST_SEAMS"
        )

    eff_va = list(verts_a or ())
    eff_vb = list(verts_b or ())
    resolved_pairs = []
    ease_info = None

    if suggestion_handle:
        parts = str(suggestion_handle).split(":")
        if len(parts) >= 2 and parts[0] == "sug" and parts[1] != cur_rev[:8]:
            raise ValueError(
                f"Stale suggestion_handle {suggestion_handle!r} for topology {cur_rev[:8]!r}; re-run SUGGEST_SEAMS"
            )
        sug_res = suggest_seams_canonical(obj, exclude_occupied=False, max_suggestions=64)
        match = next((s for s in sug_res["suggestions"] if s["suggestion_handle"] == str(suggestion_handle)), None)
        if match is None:
            raise ValueError(f"Seam suggestion handle {suggestion_handle!r} not found on {obj.name!r}")
        eff_va = list(match["verts_a"])
        eff_vb = list(match["verts_b"])
        resolved_pairs = _dedupe_pairs(match["seam_pairs"], n_v)
        ease_info = {k: match[k] for k in ("ease_pct", "ease_band", "mean_gap_mm", "reversed")}
    elif seam_pairs:
        resolved_pairs = _dedupe_pairs(seam_pairs, n_v)
        if not eff_va:
            eff_va = [p[0] for p in resolved_pairs]
        if not eff_vb:
            eff_vb = [p[1] for p in resolved_pairs]
    elif len(eff_va) >= 2 and len(eff_vb) >= 2:
        verts_w, _ = _extract_world_verts_and_faces(obj)
        ease_info = compute_seam_ease_metrics(verts_w, eff_va, eff_vb, reversed_b=bool(reversed_b))
        resolved_pairs = _dedupe_pairs(ease_info["seam_pairs"], n_v)
    else:
        raise ValueError("APPLY_SEAM requires suggestion_handle, seam_pairs, or both verts_a and verts_b (>= 2 verts)")

    if not resolved_pairs:
        raise ValueError("APPLY_SEAM produced 0 valid vertex pairs")

    meta = _read_pattern_meta(me)
    existing_pairs = list(meta.get("seam_pairs") or ())
    records = dict(meta.get("tailor_seam_records") or {})
    sid = str(seam_id or "").strip()
    if not sid:
        idx = len(records) + 1
        while f"tailor_seam_{idx}" in records:
            idx += 1
        sid = f"tailor_seam_{idx}"

    other_owners = _collect_other_pair_owners(meta, records, sid)
    other_owned = set(other_owners.keys())
    # When replacing an existing seam ID, drop ONLY its exclusively owned pairs (protecting native & other Tailor owners!).
    new_key_set = {(min(a, b), max(a, b)) for a, b in resolved_pairs}
    if sid in records:
        obsolete = _pair_keys(records[sid].get("pairs")) - new_key_set - other_owned
        reassigned = (_pair_keys(records[sid].get("pairs")) - new_key_set) & other_owned
        if obsolete or reassigned:
            okinds = {str(oid): str(orec.get("seam_kind") or "STITCH").upper() for oid, orec in records.items() if str(oid) != sid}
            _filter_stitch_arrays(meta, "seam_pairs", "seam_pair_ids", (), obsolete, sid, other_owners, keep_keys=new_key_set)
            _filter_stitch_arrays(meta, "sim_stitches", "stitch_seam_ids", ("stitch_rest", "stitch_scale", "stitch_kinds"), obsolete, sid, other_owners, keep_keys=new_key_set, owner_kinds=okinds)
            existing_pairs = list(meta.get("seam_pairs") or ())

    ex_keys = _pair_keys(existing_pairs)
    has_sp_ids = isinstance(meta.get("seam_pair_ids"), list) and len(meta["seam_pair_ids"]) == len(existing_pairs)

    added = 0
    for a, b in resolved_pairs:
        ek = (a, b) if a < b else (b, a)
        if ek not in ex_keys:
            ex_keys.add(ek)
            existing_pairs.append([a, b])
            if has_sp_ids:
                meta["seam_pair_ids"].append(sid)
            added += 1

    meta["seam_pairs"] = existing_pairs
    meta["seams_welded"] = False

    # Keep Pattern Graph sim_stitches & parallel stitch arrays strictly synchronized!
    from ..ipc_refine.seam_transfer import pair_ab
    sim_st = list(meta.get("sim_stitches") or ())
    sim_ek_idx = {}
    for i_s, p_s in enumerate(sim_st):
        ab_s = pair_ab(p_s)
        if ab_s is not None: sim_ek_idx[(min(ab_s[0], ab_s[1]), max(ab_s[0], ab_s[1]))] = i_s
    has_rest = isinstance(meta.get("stitch_rest"), list) and len(meta["stitch_rest"]) == len(sim_st)
    has_scale = isinstance(meta.get("stitch_scale"), list) and len(meta["stitch_scale"]) == len(sim_st)
    has_ids = isinstance(meta.get("stitch_seam_ids"), list) and len(meta["stitch_seam_ids"]) == len(sim_st)
    eff_kind = str(seam_kind or "STITCH").upper()
    if eff_kind != "STITCH" and not (isinstance(meta.get("stitch_kinds"), list) and len(meta["stitch_kinds"]) == len(sim_st)):
        meta["stitch_kinds"] = ["STITCH"] * len(sim_st)
    has_kinds = isinstance(meta.get("stitch_kinds"), list) and len(meta["stitch_kinds"]) == len(sim_st)
    other_non_st = {}
    for oid, orec in records.items():
        ok = str(orec.get("seam_kind") or "STITCH").upper()
        if str(oid) != sid and ok != "STITCH":
            for pk_o in _pair_keys(orec.get("pairs")): other_non_st.setdefault(pk_o, ok)
    st_added = 0
    for a, b in resolved_pairs:
        ek = (a, b) if a < b else (b, a)
        if ek not in sim_ek_idx:
            sim_ek_idx[ek] = len(sim_st)
            sim_st.append([a, b])
            if has_rest: meta["stitch_rest"].append(0.0)
            if has_scale: meta["stitch_scale"].append(1.0)
            if has_ids: meta["stitch_seam_ids"].append(sid)
            if has_kinds: meta["stitch_kinds"].append(other_non_st.get(ek, eff_kind) if eff_kind == "STITCH" else eff_kind)
            st_added += 1
        elif has_kinds:
            i_ex = sim_ek_idx[ek]
            if eff_kind != "STITCH":
                if (not has_ids) or str(meta["stitch_seam_ids"][i_ex]) == sid or str(meta["stitch_kinds"][i_ex]).upper() == "STITCH":
                    meta["stitch_kinds"][i_ex] = eff_kind
            elif ek in other_non_st:
                meta["stitch_kinds"][i_ex] = other_non_st[ek]
            elif (not has_ids) or str(meta["stitch_seam_ids"][i_ex]) == sid:
                meta["stitch_kinds"][i_ex] = eff_kind
    meta["sim_stitches"] = sim_st

    from .seam_remap import capture_seam_pair_anchors
    records[sid] = {
        "id": sid, "seam_kind": str(seam_kind or "STITCH").upper(), "pairs": resolved_pairs,
        "pair_anchors": capture_seam_pair_anchors(me, resolved_pairs, pattern_meta=meta),
        "topo_vert_count": int(n_v),
        "verts_a": [int(v) for v in eff_va], "verts_b": [int(v) for v in eff_vb], "reversed": bool(reversed_b),
    }
    meta["tailor_seam_records"] = records
    me["angelo_garment_pattern"] = json.dumps(meta)

    # Mirror Tailor seam record onto angelo_pattern_graph if present so panel rebuilds can preserve it.
    synced_graph = False
    if "angelo_pattern_graph" in me:
        try:
            pg = json.loads(str(me["angelo_pattern_graph"]))
            if isinstance(pg, dict):
                pg["tailor_mesh_seams"] = [x for x in (pg.get("tailor_mesh_seams") or ()) if str(x.get("id")) != sid] + [records[sid]]
                me["angelo_pattern_graph"] = json.dumps(pg); synced_graph = True
        except (ValueError, TypeError): pass
    allow_rec = None
    if allowance_mode is not None or seam_fold_deg is not None:
        allow_rec = set_seam_allowance_spec(
            obj, seam_id=sid, allowance_mode=allowance_mode or "NONE",
            allowance_width_mm=allowance_width_mm if allowance_width_mm is not None else DEFAULT_ALLOWANCE_WIDTH_MM,
            allowance_side=allowance_side, seam_fold_deg=seam_fold_deg, fold_direction=fold_direction,
            fold_stiffness_mult=fold_stiffness_mult,
            seam_verts=list(dict.fromkeys([int(v) for v in eff_va] + [int(v) for v in eff_vb])),
            panel_a_verts=[int(v) for v in eff_va], panel_b_verts=[int(v) for v in eff_vb],
        )
    elif TAILOR_META_PROP in me:
        tmeta_u = _read_json_list_or_dict(me, TAILOR_META_PROP, {})
        sa_u = tmeta_u.get("seam_allowances")
        if isinstance(sa_u, dict) and isinstance(sa_u.get(sid), dict):
            va_u, vb_u = [int(v) for v in eff_va], [int(v) for v in eff_vb]
            sa_u[sid]["panel_a_verts"], sa_u[sid]["panel_b_verts"] = va_u, vb_u
            sa_u[sid]["seam_verts"] = list(dict.fromkeys(va_u + vb_u))
            me[TAILOR_META_PROP] = json.dumps(tmeta_u, sort_keys=True)
    return {
        "object": obj.name, "seam_id": sid, "seam_kind": eff_kind,
        "added_pairs": added, "synced_sim_stitches": st_added, "synced_pattern_graph": synced_graph,
        "total_seam_pairs": len(existing_pairs), "topology_revision": cur_rev,
        **({"ease": ease_info} if ease_info else {}), **({"allowance": allow_rec} if allow_rec else {}),
    }


def remove_seam_canonical(obj, *, seam_id=None, seam_pairs=None):
    """Remove a Tailor seam atomically from seam_pairs, sim_stitches, allowances, and pattern_graph."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("REMOVE_SEAM requires a valid MESH garment object")
    me = obj.data
    meta = _read_pattern_meta(me)
    records = dict(meta.get("tailor_seam_records") or {})
    id_keys, orig_removed_keys, removed_kind = set(), set(), "STITCH"
    seam_was_present = bool(seam_id and str(seam_id) in records)
    if seam_was_present:
        removed_kind = str(records[str(seam_id)].get("seam_kind") or "STITCH").upper()
        orig_removed_keys = _pair_keys(records[str(seam_id)].get("pairs"))
        id_keys |= orig_removed_keys; del records[str(seam_id)]
    still_owner_map = _collect_other_pair_owners(meta, records, seam_id)
    id_keys -= set(still_owner_map.keys())
    explicit_keys = _pair_keys(seam_pairs)
    if seam_id: explicit_keys -= set(still_owner_map.keys())
    rm_keys = id_keys | explicit_keys
    okinds_rm = {str(oid): str(orec.get("seam_kind") or "STITCH").upper() for oid, orec in records.items()}
    removed_sp = _filter_stitch_arrays(meta, "seam_pairs", "seam_pair_ids", (), rm_keys, seam_id, still_owner_map)
    _filter_stitch_arrays(meta, "sim_stitches", "stitch_seam_ids", ("stitch_rest", "stitch_scale", "stitch_kinds"), rm_keys, seam_id, still_owner_map, owner_kinds=okinds_rm)
    # Reconcile stitch_kinds on surviving shared pairs whose removed zipper/fastener had previously upgraded kind!
    if orig_removed_keys and removed_kind != "STITCH" and isinstance(meta.get("stitch_kinds"), list) and len(meta["stitch_kinds"]) == len(meta.get("sim_stitches") or ()):
        from ..ipc_refine.seam_transfer import pair_ab
        rem_pair_k = {}
        for oid, orec in records.items():
            ok = okinds_rm[str(oid)]
            for pk_o in _pair_keys(orec.get("pairs")):
                if pk_o not in rem_pair_k or (rem_pair_k[pk_o] == "STITCH" and ok != "STITCH"): rem_pair_k[pk_o] = ok
        for idx_s, ps_s in enumerate(meta["sim_stitches"]):
            ab_s = pair_ab(ps_s)
            if ab_s is not None and (ek_s := (min(ab_s[0], ab_s[1]), max(ab_s[0], ab_s[1]))) in orig_removed_keys:
                meta["stitch_kinds"][idx_s] = rem_pair_k.get(ek_s, "STITCH")
    new_sp = list(meta.get("seam_pairs") or ())

    meta["tailor_seam_records"] = records
    me["angelo_garment_pattern"] = json.dumps(meta)

    if seam_id and TAILOR_META_PROP in me:
        tmeta = _read_json_list_or_dict(me, TAILOR_META_PROP, {})
        sa = dict(tmeta.get("seam_allowances") or {})
        if str(seam_id) in sa:
            del sa[str(seam_id)]; tmeta["seam_allowances"] = sa
            me[TAILOR_META_PROP] = json.dumps(tmeta, sort_keys=True)
    if seam_id and "angelo_pattern_graph" in me:
        try:
            pg = json.loads(str(me["angelo_pattern_graph"]))
            if isinstance(pg, dict) and isinstance(pg.get("tailor_mesh_seams"), list):
                pg["tailor_mesh_seams"] = [x for x in pg["tailor_mesh_seams"] if str(x.get("id")) != str(seam_id)]
                me["angelo_pattern_graph"] = json.dumps(pg)
        except (ValueError, TypeError): pass
    return {"object": obj.name, "seam_id": str(seam_id or ""), "seam_removed": bool(seam_was_present), "removed_pairs": removed_sp, "remaining_seam_pairs": len(new_sp)}


def inspect_tailor_state(obj, *, depsgraph=None):
    """Read-only full inspection of Tailor seams, allowances, topstitches, trim tacks, waist hold & Finished View."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("TAILOR_INSPECT requires a valid MESH garment object")
    from .finished_view import inspect_finished_view
    me = obj.data
    gmeta, tmeta = _read_pattern_meta(me), _read_json_list_or_dict(me, TAILOR_META_PROP, {})
    topstitches, trim_tacks = _read_json_list_or_dict(me, TOPSTITCH_META_PROP, []), _read_json_list_or_dict(me, TRIM_TACK_META_PROP, [])
    waist = _read_json_list_or_dict(me, TAILOR_WAIST_HOLD_PROP, {})
    sk = getattr(me, "shape_keys", None)
    sk_names = set(sk.key_blocks.keys()) if sk is not None else set()
    return {
        "object": obj.name, "target_read_only": True, "topology_revision": compute_mesh_topology_revision(obj),
        "seam_pair_count": len(gmeta.get("seam_pairs") or ()), "sim_stitch_count": len(gmeta.get("sim_stitches") or ()),
        "tailor_seam_ids": sorted((gmeta.get("tailor_seam_records") or {}).keys()), "seam_allowances": tmeta.get("seam_allowances") or {},
        "topstitch_count": len(topstitches), "topstitches": topstitches, "trim_tack_count": len(trim_tacks), "trim_tacks": trim_tacks,
        "waist_hold_active": bool(waist and waist.get("vertex_indices")),
        "waist_hold": ({"body_object": waist.get("body_object", ""), "held_vertices": len(waist.get("vertex_indices") or ()), "hold_stiffness": waist.get("hold_stiffness"), "hold_damping": waist.get("hold_damping")} if waist else None),
        "first_start_preserved": TAILOR_FIRST_START_KEY in sk_names, "flat_rest_preserved": TAILOR_FLAT_REST_KEY in sk_names,
        "finished_view": inspect_finished_view(obj, depsgraph=depsgraph),
    }
