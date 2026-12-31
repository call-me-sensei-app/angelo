# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Garment seam, topstitch, allowance, waist-hold, fold-line & trim-tack remapping for Adaptive IPC Refinement."""

import json
import numpy as np


def _flatten_waist_anchor(rec):
    """Flatten a waist anchor (single, anchor_b, or multi-pass sub_anchors) into normalized weighted terms."""
    subs = rec.get("sub_anchors")
    if isinstance(subs, list) and subs:
        raw = [(max(0.0, float(s.get("weight", 1.0))), s) for s in subs if isinstance(s, dict)]
        tot = sum(w for w, _ in raw)
        if tot > 1e-12:
            return [(w / tot, s) for w, s in raw if w > 1e-12]
    anc_b = rec.get("anchor_b")
    if isinstance(anc_b, dict):
        w_b = max(0.0, min(1.0, float(rec.get("interp_weight", 0.5))))
        base = {k: v for k, v in rec.items() if k not in ("v", "anchor_b", "interp_weight", "sub_anchors")}
        return [(1.0 - w_b, base), (w_b, anc_b)]
    base = {k: v for k, v in rec.items() if k not in ("v", "anchor_b", "interp_weight", "sub_anchors")}
    return [(1.0, base)]


def _merge_waist_anchors(aa, ab_rec, m_idx):
    """Combine two parent waist anchors (preserving arbitrary multi-pass weighted Darboux frames)."""
    terms = [(0.5 * w, s) for w, s in _flatten_waist_anchor(aa)] + [(0.5 * w, s) for w, s in _flatten_waist_anchor(ab_rec)]
    by_tri = {}
    for w, s in terms:
        bt = tuple(int(x) for x in s["body_tri"]) if isinstance(s.get("body_tri"), list) and len(s["body_tri"]) == 3 else None
        key = ("tri", bt) if bt is not None else ("bv", int(s.get("body_v", 0)))
        by_tri.setdefault(key, []).append((w, s))
    merged = []
    for _k, grp in by_tri.items():
        wsum = sum(w for w, _ in grp)
        if wsum <= 1e-12:
            continue
        rep = grp[0][1]
        entry = {"body_v": int(rep.get("body_v", 0)), "weight": round(float(wsum), 6)}
        if isinstance(rep.get("body_tri"), list) and len(rep["body_tri"]) == 3:
            entry["body_tri"] = [int(x) for x in rep["body_tri"]]
            bary = [0.0, 0.0, 0.0]
            for w, s in grp:
                sb = s.get("bary") if (isinstance(s.get("bary"), list) and len(s["bary"]) == 3) else [1.0 / 3.0] * 3
                for i in range(3):
                    bary[i] += (w / wsum) * float(sb[i])
            entry["bary"] = [round(x, 6) for x in bary]
        for fk in ("local_offset", "offset_m"):
            vals = [(w, s.get(fk)) for w, s in grp if isinstance(s.get(fk), list) and len(s[fk]) == 3]
            if vals:
                vw = sum(w for w, _ in vals)
                if vw > 1e-12:
                    entry[fk] = [round(sum((w / vw) * float(v[i]) for w, v in vals), 6) for i in range(3)]
        merged.append(entry)
    merged.sort(key=lambda e: -float(e.get("weight", 0.0)))
    if not merged:
        return {"v": int(m_idx), "body_v": int(aa.get("body_v", 0))}
    top = merged[0]
    ma = {"v": int(m_idx), "body_v": int(top.get("body_v", 0))}
    if "body_tri" in top:
        ma["body_tri"] = list(top["body_tri"])
        ma["bary"] = list(top.get("bary") or [1.0 / 3.0] * 3)
    for fk in ("local_offset", "offset_m"):
        if fk in top:
            ma[fk] = list(top[fk])
    if len(merged) > 1:
        ma["sub_anchors"] = merged
        if len(merged) == 2:
            ma["anchor_b"] = {k: v for k, v in merged[1].items() if k != "weight"}
            ma["interp_weight"] = float(merged[1]["weight"])
    return ma


def remap_barycentric_to_child_tri(old_tri_verts, bary, child_tris_info, mid_parents):
    """Map parent-triangle barycentric coords (w0, w1, w2) onto the exact containing child triangle."""
    pa, pb, pc = int(old_tri_verts[0]), int(old_tri_verts[1]), int(old_tri_verts[2])
    v_to_bary = {pa: np.array([1.0, 0.0, 0.0]), pb: np.array([0.0, 1.0, 0.0]), pc: np.array([0.0, 0.0, 1.0])}
    target = np.asarray(bary[:3], dtype=np.float64)
    tsum = float(np.sum(target))
    target = (target / tsum) if tsum > 1e-12 else np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0])

    def _vb(vi):
        if vi in v_to_bary:
            return v_to_bary[vi]
        if vi in mid_parents:
            u, w = mid_parents[vi]
            if u in v_to_bary and w in v_to_bary:
                return 0.5 * (v_to_bary[u] + v_to_bary[w])
        return np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0])

    best_ti, best_lam, best_min = child_tris_info[0][0], np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0]), -1e9
    for new_ti, (c0, c1, c2) in child_tris_info:
        mat = np.column_stack((_vb(c0), _vb(c1), _vb(c2)))
        try:
            lam = np.linalg.solve(mat, target)
        except np.linalg.LinAlgError:
            continue
        mval = float(np.min(lam))
        if mval > best_min:
            best_min, best_ti, best_lam = mval, new_ti, lam
    best_lam = np.maximum(0.0, best_lam)
    lsum = float(np.sum(best_lam))
    best_lam = (best_lam / lsum) if lsum > 1e-12 else np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0])
    return int(best_ti), [round(float(x), 6) for x in best_lam]


def _insert_midpoints_ordered(vlist, split_lookup):
    """Preserve polyline vertex order by inserting midpoint ``m`` strictly between adjacent endpoints ``(a, b)``."""
    raw = [int(x) for x in (vlist or ())]
    if len(raw) < 2 or not split_lookup:
        return raw
    out = [raw[0]]
    seen = {raw[0]}
    for i in range(len(raw) - 1):
        a, b = raw[i], raw[i + 1]
        ek = (a, b) if a < b else (b, a)
        m = split_lookup.get(ek)
        if m is not None and m not in seen:
            out.append(int(m))
            seen.add(int(m))
        if b not in seen:
            out.append(b)
            seen.add(b)
    # Also handle closed-loop wrap edge (last -> first) if present in split_lookup.
    if len(raw) >= 3:
        a, b = raw[-1], raw[0]
        m = split_lookup.get((a, b) if a < b else (b, a))
        if m is not None and m not in seen:
            out.append(int(m))
            seen.add(int(m))
    return out


def _extend_unordered_vert_set(vlist, split_lookup):
    vs = set(int(x) for x in (vlist or ()))
    if not vs or not split_lookup:
        return sorted(vs)
    for (a, b), m in split_lookup.items():
        if a in vs and b in vs:
            vs.add(int(m))
    return sorted(vs)


def _update_topstitch_meta(mesh, split_lookup):
    """Split topstitch edges into half-edges & scale per-edge stiffness 2x to conserve series stiffness."""
    if "angelo_topstitch_v1" not in mesh:
        return
    try:
        st_lines = json.loads(str(mesh["angelo_topstitch_v1"]))
        for ln in st_lines:
            orig_edges = ln.get("edges") or ()
            orig_k = ln.get("edge_stretch_nm")
            has_k = isinstance(orig_k, list) and len(orig_k) == len(orig_edges)
            base_k = float(ln.get("stretch_nm", 0.0) or 0.0)
            new_edges, new_k = [], []
            for idx, (a, b) in enumerate(orig_edges):
                ia, ib = int(a), int(b)
                ek = (ia, ib) if ia < ib else (ib, ia)
                k_e = float(orig_k[idx]) if has_k else base_k
                if ek in split_lookup:
                    m = split_lookup[ek]
                    new_edges.extend(([ia, m], [m, ib]))
                    # Two half-length springs in series require 2x stiffness each to match parent compliance!
                    new_k.extend((round(k_e * 2.0, 4), round(k_e * 2.0, 4)))
                else:
                    new_edges.append([ia, ib])
                    new_k.append(round(k_e, 4))
            ln["edges"] = new_edges
            if new_edges and (has_k or any(abs(x - base_k) > 1e-4 for x in new_k)):
                ln["edge_stretch_nm"] = new_k
        mesh["angelo_topstitch_v1"] = json.dumps(st_lines, sort_keys=True)
    except (ValueError, TypeError):
        pass


def _update_tailor_and_waist_meta(mesh, split_lookup, mid_parents):
    """Remap angelo_tailor_v1 allowances, angelo_waist_hold_v1 anchors & angelo_fold_lines after subdivision."""
    if "angelo_tailor_v1" in mesh:
        try:
            tmeta = json.loads(str(mesh["angelo_tailor_v1"]))
            if isinstance(tmeta, dict):
                allowances = tmeta.get("seam_allowances")
                if isinstance(allowances, dict):
                    for rec in allowances.values():
                        if not isinstance(rec, dict):
                            continue
                        if isinstance(rec.get("seam_verts"), list):
                            rec["seam_verts"] = _insert_midpoints_ordered(rec["seam_verts"], split_lookup)
                        for pkey in ("panel_a_verts", "panel_b_verts"):
                            if isinstance(rec.get(pkey), list):
                                rec[pkey] = _extend_unordered_vert_set(rec[pkey], split_lookup)
                mesh["angelo_tailor_v1"] = json.dumps(tmeta, sort_keys=True)
        except (ValueError, TypeError):
            pass

    if "angelo_waist_hold_v1" in mesh:
        try:
            wrec = json.loads(str(mesh["angelo_waist_hold_v1"]))
            if isinstance(wrec, dict):
                v_ids = [int(v) for v in (wrec.get("vertex_indices") or ())]
                v_set = set(v_ids)
                anchors = list(wrec.get("anchors") or ())
                anc_by_v = {int(a["v"]): a for a in anchors if isinstance(a, dict) and "v" in a}
                prev_pw = wrec.get("prev_pin_weights") if isinstance(wrec.get("prev_pin_weights"), dict) else {}
                prev_ww = wrec.get("prev_waist_weights") if isinstance(wrec.get("prev_waist_weights"), dict) else {}
                added_mids = []
                for (a, b), m in sorted(split_lookup.items()):
                    if a in v_set and b in v_set and m not in v_set:
                        v_set.add(m)
                        added_mids.append((m, a, b))
                        prev_pw.setdefault(str(m), None)
                        prev_ww.setdefault(str(m), None)
                        aa, ab_rec = anc_by_v.get(a), anc_by_v.get(b)
                        if aa is not None and ab_rec is not None:
                            ma = _merge_waist_anchors(aa, ab_rec, m)
                            anchors.append(ma)
                            anc_by_v[int(m)] = ma
                if added_mids:
                    wrec["vertex_indices"] = _insert_midpoints_ordered(v_ids, split_lookup)
                    for m, _a, _b in added_mids:
                        if m not in wrec["vertex_indices"]:
                            wrec["vertex_indices"].append(m)
                    wrec["anchors"] = anchors
                    wrec["prev_pin_weights"] = prev_pw
                    wrec["prev_waist_weights"] = prev_ww
                    mesh["angelo_waist_hold_v1"] = json.dumps(wrec, sort_keys=True)
        except (ValueError, TypeError):
            pass

    if "angelo_fold_lines" in mesh:
        try:
            flines = json.loads(str(mesh["angelo_fold_lines"]))
            if isinstance(flines, list):
                for fl in flines:
                    if isinstance(fl, dict) and isinstance(fl.get("edges"), list):
                        ne = []
                        for e in fl["edges"]:
                            if isinstance(e, (list, tuple)) and len(e) >= 2:
                                ia, ib = int(e[0]), int(e[1])
                                ek = (ia, ib) if ia < ib else (ib, ia)
                                if ek in split_lookup:
                                    m = split_lookup[ek]
                                    ne.extend(([ia, m], [m, ib]))
                                else:
                                    ne.append([ia, ib])
                        fl["edges"] = ne
                    if isinstance(fl, dict) and isinstance(fl.get("verts"), list):
                        fl["verts"] = _insert_midpoints_ordered(fl["verts"], split_lookup)
                mesh["angelo_fold_lines"] = json.dumps(flines, sort_keys=True)
        except (ValueError, TypeError):
            pass


def update_garment_metadata(mesh, midpoints, new_seam_pairs, old_tris, new_tris, parent_tri):
    """Update topstitch lines, pattern seam_pairs/closures/folds/tailor_seams, allowances, waist-hold & trim tacks."""
    from .seam_transfer import pair_ab, pair_kind
    split_lookup = {(min(a, b), max(a, b)): int(new_vi) for new_vi, a, b in midpoints}
    mid_parents = {int(new_vi): (int(a), int(b)) for new_vi, a, b in midpoints}

    _update_topstitch_meta(mesh, split_lookup)
    _update_tailor_and_waist_meta(mesh, split_lookup, mid_parents)

    if "angelo_garment_pattern" in mesh:
        try:
            gmeta = json.loads(str(mesh["angelo_garment_pattern"]))
            if isinstance(gmeta, dict):
                if new_seam_pairs:
                    non_weld = frozenset({"BUTTON", "BUTTONS", "ZIPPER", "PLACKET", "CLOSURE", "GATHER"})
                    def _idx_multi(lst):
                        out = {}
                        if isinstance(lst, list):
                            for i, p in enumerate(lst):
                                ab = pair_ab(p)
                                if ab is not None:
                                    out.setdefault((min(ab[0], ab[1]), max(ab[0], ab[1])), []).append(i)
                        return out
                    sim_list = gmeta.get("sim_stitches") if isinstance(gmeta.get("sim_stitches"), list) else None
                    sim_kinds = gmeta.get("stitch_kinds") if isinstance(gmeta.get("stitch_kinds"), list) else None
                    weld_list = gmeta.get("weldable_stitches") if isinstance(gmeta.get("weldable_stitches"), list) else None
                    sp_list = gmeta.get("seam_pairs") if isinstance(gmeta.get("seam_pairs"), list) else None
                    sim_idx, weld_idx, sp_idx = _idx_multi(sim_list), _idx_multi(weld_list), _idx_multi(sp_list)
                    excl_maps = {
                        ek: (ekind, gmeta[ek], _idx_multi(gmeta[ek]))
                        for ek, ekind in (("button_pairs", "BUTTON"), ("zipper_pairs", "ZIPPER"), ("closure_pairs", "CLOSURE"))
                        if isinstance(gmeta.get(ek), list)
                    }
                    def _sim_k(idx_i):
                        k_in = pair_kind(sim_list[idx_i]) if (sim_list is not None and idx_i < len(sim_list)) else ""
                        if k_in in non_weld: return k_in
                        return str(sim_kinds[idx_i]).upper() if (sim_kinds is not None and idx_i < len(sim_kinds)) else k_in
                    for ma, mb in new_seam_pairs:
                        pk = (min(int(ma), int(mb)), max(int(ma), int(mb)))
                        cand_keys = list(dict.fromkeys((min(u, v), max(u, v)) for u in mid_parents.get(int(ma), (int(ma),)) for v in mid_parents.get(int(mb), (int(mb),))))
                        sim_hits = [i for ck in cand_keys for i in sim_idx.get(ck, ())]
                        nw_hit = next((i for i in sim_hits if _sim_k(i) in non_weld), None)
                        sp_hits = [i for ck in cand_keys for i in sp_idx.get(ck, ())]
                        sp_nw = next((pair_kind(sp_list[i]) for i in sp_hits if pair_kind(sp_list[i]) in non_weld), None)
                        excl_hit = next(((ekind, elst, eidx, eidx[ck][0]) for ekind, elst, eidx in excl_maps.values() for ck in cand_keys if ck in eidx), None)
                        if excl_hit is not None and pk not in excl_hit[2]:
                            _ek_h, elst_h, eidx_h, epar_i = excl_hit
                            par_e = elst_h[epar_i]; eidx_h[pk] = [len(elst_h)]
                            if isinstance(par_e, dict):
                                new_e = dict(par_e)
                                if "button_vert" in new_e and "hole_vert" in new_e: new_e["button_vert"], new_e["hole_vert"] = int(ma), int(mb)
                                else: new_e["a"], new_e["b"] = int(ma), int(mb)
                                elst_h.append(new_e)
                            else: elst_h.append([int(ma), int(mb)])
                        c_si = nw_hit if nw_hit is not None else (sim_hits[0] if sim_hits else None)
                        sp_hit = sp_hits[0] if sp_hits else None
                        w_hits = [i for ck in cand_keys for i in weld_idx.get(ck, ())]
                        n_sim_k, n_weld_k = sum(1 for ck in cand_keys if ck in sim_idx), sum(1 for ck in cand_keys if ck in weld_idx)
                        excl_kind = (excl_hit[0] if excl_hit is not None else (sp_nw or (_sim_k(nw_hit) if nw_hit is not None else None)))
                        if excl_hit is not None and isinstance(excl_hit[1][excl_hit[3]], dict) and excl_hit[1][excl_hit[3]].get("kind"):
                            excl_kind = str(excl_hit[1][excl_hit[3]]["kind"]).upper()
                        if sp_list is not None and pk not in sp_idx:
                            sp_idx[pk] = [len(sp_list)]
                            sp_par = sp_list[sp_hit] if (sp_hit is not None and sp_hit < len(sp_list)) else None
                            if isinstance(sp_par, dict):
                                new_sp = dict(sp_par)
                                if "button_vert" in new_sp and "hole_vert" in new_sp: new_sp["button_vert"], new_sp["hole_vert"] = int(ma), int(mb)
                                else: new_sp["a"], new_sp["b"] = int(ma), int(mb)
                                if sp_nw is not None: new_sp["kind"] = sp_nw
                                sp_list.append(new_sp)
                            elif sp_nw is not None: sp_list.append([int(ma), int(mb), sp_nw])
                            else: sp_list.append([int(ma), int(mb)])
                            if isinstance(gmeta.get("seam_pair_ids"), list):
                                while len(gmeta["seam_pair_ids"]) < len(sp_list) - 1: gmeta["seam_pair_ids"].append("seam")
                                gmeta["seam_pair_ids"].append(gmeta["seam_pair_ids"][sp_hit] if (sp_hit is not None and sp_hit < len(gmeta["seam_pair_ids"])) else "refined_seam")
                        if sim_list is not None and c_si is not None and pk not in sim_idx:
                            sim_idx[pk] = [len(sim_list)]
                            sim_par = sim_list[c_si]
                            sk_v = _sim_k(c_si) if nw_hit is not None else (excl_kind or "")
                            if isinstance(sim_par, dict):
                                new_s = dict(sim_par)
                                if "button_vert" in new_s and "hole_vert" in new_s: new_s["button_vert"], new_s["hole_vert"] = int(ma), int(mb)
                                else: new_s["a"], new_s["b"] = int(ma), int(mb)
                                if sk_v in non_weld: new_s["kind"] = sk_v
                                sim_list.append(new_s)
                            elif sk_v in non_weld and (sim_kinds is None or (isinstance(sim_par, (list, tuple)) and len(sim_par) >= 3)):
                                sim_list.append([int(ma), int(mb), sk_v])
                            else: sim_list.append([int(ma), int(mb)])
                            for p_k, dflt in (("stitch_kinds", "STITCH"), ("stitch_rest", 0.0), ("stitch_scale", 1.0), ("stitch_seam_ids", "refined_seam")):
                                lst = gmeta.get(p_k)
                                if isinstance(lst, list):
                                    while len(lst) < len(sim_list) - 1: lst.append(dflt)
                                    lst.append((sk_v if sk_v in non_weld else excl_kind) if (p_k == "stitch_kinds" and (sk_v in non_weld or excl_kind is not None)) else (lst[c_si] if c_si < len(lst) else dflt))
                        if weld_list is not None and w_hits and nw_hit is None and excl_kind is None and n_weld_k >= max(1, n_sim_k) and pk not in weld_idx:
                            weld_idx[pk] = [len(weld_list)]
                            weld_list.append([int(ma), int(mb)])
                            if isinstance(gmeta.get("weldable_seam_ids"), list):
                                while len(gmeta["weldable_seam_ids"]) < len(weld_list) - 1: gmeta["weldable_seam_ids"].append("seam")
                                gmeta["weldable_seam_ids"].append(gmeta["weldable_seam_ids"][w_hits[0]] if w_hits[0] < len(gmeta["weldable_seam_ids"]) else "refined_seam")
                for fkey in ("fold_edge_angles", "fold_edge_weights"):
                    fmap = gmeta.get(fkey)
                    if isinstance(fmap, dict) and fmap:
                        updated = {}
                        for ks, val in fmap.items():
                            parts = str(ks).split(",")
                            if len(parts) == 2:
                                a, b = int(parts[0]), int(parts[1])
                                ek = (min(a, b), max(a, b))
                                if ek in split_lookup:
                                    m = split_lookup[ek]
                                    updated[f"{min(a, m)},{max(a, m)}"] = val
                                    updated[f"{min(m, b)},{max(m, b)}"] = val
                                    continue
                            updated[ks] = val
                        gmeta[fkey] = updated
                for tsm in (gmeta.get("tailor_seams") or ()):
                    if not isinstance(tsm, dict):
                        continue
                    if isinstance(tsm.get("seam_verts"), list):
                        tsm["seam_verts"] = _insert_midpoints_ordered(tsm["seam_verts"], split_lookup)
                    for vkey in ("panel_a_verts", "panel_b_verts"):
                        if isinstance(tsm.get(vkey), list):
                            tsm[vkey] = _extend_unordered_vert_set(tsm[vkey], split_lookup)
                t_recs = gmeta.get("tailor_seam_records")
                if isinstance(t_recs, dict):
                    for rec in t_recs.values():
                        if not isinstance(rec, dict):
                            continue
                        if isinstance(rec.get("verts_a"), list):
                            rec["verts_a"] = _insert_midpoints_ordered(rec["verts_a"], split_lookup)
                        if isinstance(rec.get("verts_b"), list):
                            rec["verts_b"] = _insert_midpoints_ordered(rec["verts_b"], split_lookup)
                        if new_seam_pairs and isinstance(rec.get("pairs"), list):
                            rec_keys = {
                                (min(ab[0], ab[1]), max(ab[0], ab[1]))
                                for p in rec["pairs"] for ab in (pair_ab(p),) if ab is not None
                            }
                            for ma, mb in new_seam_pairs:
                                pk = (min(int(ma), int(mb)), max(int(ma), int(mb)))
                                if pk in rec_keys:
                                    continue
                                par_u = mid_parents.get(int(ma), (int(ma),))
                                par_v = mid_parents.get(int(mb), (int(mb),))
                                if any((min(u, v), max(u, v)) in rec_keys for u in par_u for v in par_v):
                                    rec["pairs"].append([int(ma), int(mb)])
                                    rec_keys.add(pk)
                    if "angelo_pattern_graph" in mesh:
                        try:
                            pg = json.loads(str(mesh["angelo_pattern_graph"]))
                            if isinstance(pg, dict) and isinstance(pg.get("tailor_mesh_seams"), list):
                                pg["tailor_mesh_seams"] = [
                                    t_recs.get(str(x.get("id")), x) if isinstance(x, dict) else x
                                    for x in pg["tailor_mesh_seams"]
                                ]
                                mesh["angelo_pattern_graph"] = json.dumps(pg)
                        except (ValueError, TypeError):
                            pass
                mesh["angelo_garment_pattern"] = json.dumps(gmeta, sort_keys=True)
        except (ValueError, TypeError):
            pass

    if "angelo_fastener_pairs" in mesh and new_seam_pairs:
        try:
            fp_list = json.loads(str(mesh["angelo_fastener_pairs"]))
            if isinstance(fp_list, list):
                fp_keys = {
                    (min(ab[0], ab[1]), max(ab[0], ab[1])): item
                    for item in fp_list for ab in (pair_ab(item),) if ab is not None
                }
                changed_fp = False
                for ma, mb in new_seam_pairs:
                    pk = (min(int(ma), int(mb)), max(int(ma), int(mb)))
                    if pk in fp_keys:
                        continue
                    par_u = mid_parents.get(int(ma), (int(ma),))
                    par_v = mid_parents.get(int(mb), (int(mb),))
                    hit = next((fp_keys[ck] for u in par_u for v in par_v for ck in ((min(u, v), max(u, v)),) if ck in fp_keys), None)
                    if hit is not None and pair_kind(hit) == "ZIPPER":
                        if isinstance(hit, dict):
                            nh = dict(hit)
                            if "button_vert" in nh and "hole_vert" in nh: nh["button_vert"], nh["hole_vert"] = int(ma), int(mb)
                            else: nh["a"], nh["b"] = int(ma), int(mb)
                            fp_list.append(nh)
                        else:
                            fp_list.append([int(ma), int(mb), "ZIPPER"])
                        fp_keys[pk] = fp_list[-1]
                        changed_fp = True
                if changed_fp:
                    mesh["angelo_fastener_pairs"] = json.dumps(fp_list, sort_keys=True)
        except (ValueError, TypeError):
            pass

    if "angelo_trim_tacks_v1" in mesh:
        try:
            tacks = json.loads(str(mesh["angelo_trim_tacks_v1"]))
            children_by_parent = {}
            for new_ti, pti in enumerate(parent_tri):
                children_by_parent.setdefault(int(pti), []).append((int(new_ti), tuple(int(x) for x in new_tris[new_ti])))
            for tk in (tacks or ()):
                old_ti = int(tk.get("anchor_tri", -1))
                if 0 <= old_ti < len(old_tris) and old_ti in children_by_parent:
                    new_ti, new_bary = remap_barycentric_to_child_tri(
                        old_tris[old_ti], tk.get("barycentric") or (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
                        children_by_parent[old_ti], mid_parents,
                    )
                    tk["anchor_tri"], tk["barycentric"] = new_ti, new_bary
                    if 0 <= new_ti < len(new_tris):
                        tk["anchor_verts"] = [int(x) for x in new_tris[new_ti]]
            mesh["angelo_trim_tacks_v1"] = json.dumps(tacks, sort_keys=True)
        except (ValueError, TypeError):
            pass
