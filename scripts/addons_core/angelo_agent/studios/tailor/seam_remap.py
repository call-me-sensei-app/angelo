# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Topology-independent Tailor seam & allowance anchor capture and retessellation remapping for Pattern Graph rebuilds."""

import json

import numpy as np

from .spec import TAILOR_META_PROP


def _resolve_metric_uv_layer(mesh):
    if not hasattr(mesh, "uv_layers") or not mesh.uv_layers:
        return None
    try:
        from ...garment_studio_spec import UV_METRIC_NAME
    except Exception:
        UV_METRIC_NAME = "UVMap"
    for nm in (UV_METRIC_NAME, "Angelo_PatternMetric", "UVMap"):
        lay = mesh.uv_layers.get(nm)
        if lay is not None:
            return lay
    return getattr(mesh.uv_layers, "active", None) or mesh.uv_layers[0]


def capture_seam_pair_anchors(mesh, pairs, *, pattern_meta=None):
    """Capture panel-ID, panel-local metric 2D UV, and 3D local coordinates per stitch pair so seams survive retessellation & panel moves."""
    n_v = len(mesh.vertices)
    if not pairs or n_v == 0:
        return []
    panel_names = [str(x) for x in ((pattern_meta or {}).get("panel_names") or ())]
    pid_attr = mesh.attributes.get("angelo_panel_id") if hasattr(mesh, "attributes") else None
    uv_lay = _resolve_metric_uv_layer(mesh)

    v_panel = {}
    v_pidx = {}
    v_uv_raw = {}
    panel_uv_mins = {}
    if pid_attr is not None or uv_lay is not None:
        p_ids = None
        if pid_attr is not None and len(pid_attr.data) == len(mesh.polygons):
            p_ids = np.empty(len(mesh.polygons), dtype=np.int32)
            pid_attr.data.foreach_get("value", p_ids)
        uv_arr = None
        if uv_lay is not None and len(uv_lay.data) == len(mesh.loops):
            uv_arr = np.empty(len(mesh.loops) * 2, dtype=np.float32)
            uv_lay.data.foreach_get("uv", uv_arr)
            uv_arr = uv_arr.reshape(-1, 2)
        for pi, poly in enumerate(mesh.polygons):
            pv = int(p_ids[pi]) if p_ids is not None else -1
            pname = panel_names[pv] if 0 <= pv < len(panel_names) else ""
            pkey = pname if pname else (f"#{pv}" if pv >= 0 else "")
            for li, vi in zip(poly.loop_indices, poly.vertices):
                ivi = int(vi)
                if pname and ivi not in v_panel:
                    v_panel[ivi] = pname
                if pv >= 0 and ivi not in v_pidx:
                    v_pidx[ivi] = pv
                if uv_arr is not None:
                    u0, v0 = float(uv_arr[li, 0]), float(uv_arr[li, 1])
                    if ivi not in v_uv_raw:
                        v_uv_raw[ivi] = (u0, v0)
                    if pkey:
                        cur_m = panel_uv_mins.get(pkey)
                        if cur_m is None:
                            panel_uv_mins[pkey] = [u0, v0]
                        else:
                            if u0 < cur_m[0]: cur_m[0] = u0
                            if v0 < cur_m[1]: cur_m[1] = v0

    def _local_uv(vi):
        raw = v_uv_raw.get(vi)
        if raw is None:
            return None
        pname = v_panel.get(vi, "")
        pv = v_pidx.get(vi, -1)
        pkey = pname if pname else (f"#{pv}" if pv >= 0 else "")
        mn = panel_uv_mins.get(pkey)
        if mn is None:
            return [round(raw[0], 6), round(raw[1], 6)]
        return [round(raw[0] - mn[0], 6), round(raw[1] - mn[1], 6)]

    anchors = []
    for a, b in pairs:
        ia, ib = int(a), int(b)
        if not (0 <= ia < n_v and 0 <= ib < n_v) or ia == ib:
            continue
        ca, cb = mesh.vertices[ia].co, mesh.vertices[ib].co
        anchors.append({
            "pa": v_panel.get(ia, ""), "pb": v_panel.get(ib, ""),
            **({"pa_idx": int(v_pidx[ia])} if ia in v_pidx else {}),
            **({"pb_idx": int(v_pidx[ib])} if ib in v_pidx else {}),
            "uva_loc": _local_uv(ia), "uvb_loc": _local_uv(ib),
            "uva": ([round(v_uv_raw[ia][0], 6), round(v_uv_raw[ia][1], 6)] if ia in v_uv_raw else None),
            "uvb": ([round(v_uv_raw[ib][0], 6), round(v_uv_raw[ib][1], 6)] if ib in v_uv_raw else None),
            "co_a": [round(float(ca[0]), 6), round(float(ca[1]), 6), round(float(ca[2]), 6)],
            "co_b": [round(float(cb[0]), 6), round(float(cb[1]), 6), round(float(cb[2]), 6)],
        })
    return anchors


def _nearest_vert_in_panel(pm, uv_loc_target, uv_metric_target, co_target, tol_m):
    """Find the closest vertex in ``pm`` using panel-local metric UV first (panel-move & repack invariant!), then metric UV, then 3D."""
    off = int(pm["vert_offset"])
    pts_3d = np.asarray(pm["pts_3d"], dtype=np.float64)
    if len(pts_3d) == 0:
        return None
    if isinstance(uv_loc_target, (list, tuple)) and len(uv_loc_target) == 2 and pm.get("_local_uv") is not None:
        cand_loc = np.asarray(pm["_local_uv"], dtype=np.float64)
        d2 = np.linalg.norm(cand_loc - np.asarray(uv_loc_target, dtype=np.float64)[None, :], axis=1)
        best_i = int(np.argmin(d2))
        if float(d2[best_i]) <= tol_m:
            return off + best_i
    if isinstance(uv_metric_target, (list, tuple)) and len(uv_metric_target) == 2 and pm.get("_metric_uv") is not None:
        cand_2d = np.asarray(pm["_metric_uv"], dtype=np.float64)
        d2 = np.linalg.norm(cand_2d - np.asarray(uv_metric_target, dtype=np.float64)[None, :], axis=1)
        best_i = int(np.argmin(d2))
        if float(d2[best_i]) <= tol_m:
            return off + best_i
    if isinstance(co_target, (list, tuple)) and len(co_target) == 3:
        d3 = np.linalg.norm(pts_3d - np.asarray(co_target, dtype=np.float64)[None, :], axis=1)
        best_i = int(np.argmin(d3))
        if float(d3[best_i]) <= tol_m:
            return off + best_i
    return None


def _vert_matches_anchor(pm, v_idx, uv_loc_target, uv_metric_target, co_target, tol_m=0.002):
    if pm is None:
        return False
    off = int(pm["vert_offset"])
    pts_3d = np.asarray(pm["pts_3d"], dtype=np.float64)
    loc = int(v_idx) - off
    if not (0 <= loc < len(pts_3d)):
        return False
    if isinstance(uv_loc_target, (list, tuple)) and len(uv_loc_target) == 2 and pm.get("_local_uv") is not None:
        if loc < len(pm["_local_uv"]) and float(np.linalg.norm(pm["_local_uv"][loc] - np.asarray(uv_loc_target, dtype=np.float64))) <= tol_m:
            return True
    if isinstance(uv_metric_target, (list, tuple)) and len(uv_metric_target) == 2 and pm.get("_metric_uv") is not None:
        if loc < len(pm["_metric_uv"]) and float(np.linalg.norm(pm["_metric_uv"][loc] - np.asarray(uv_metric_target, dtype=np.float64))) <= tol_m:
            return True
    if isinstance(co_target, (list, tuple)) and len(co_target) == 3:
        return float(np.linalg.norm(pts_3d[loc] - np.asarray(co_target, dtype=np.float64))) <= tol_m
    return False


def _anchor_entry_from_panel(pm_a, va, pm_b, vb, orig_anc):
    """Refresh anchor coordinates from matched panel vertices so multi-step sequential rebuilds remain accurate."""
    def _info(pm, v_idx, fp, fidx, fluv, fuv, fco):
        if pm is None:
            return fp, fidx, fluv, fuv, fco
        off = int(pm["vert_offset"])
        loc = int(v_idx) - off
        pts_3d = np.asarray(pm["pts_3d"], dtype=np.float64)
        co = [round(float(x), 6) for x in pts_3d[loc]] if 0 <= loc < len(pts_3d) else fco
        luv = fluv
        if pm.get("_local_uv") is not None and 0 <= loc < len(pm["_local_uv"]):
            u_pt = pm["_local_uv"][loc]
            luv = [round(float(u_pt[0]), 6), round(float(u_pt[1]), 6)]
        uv = fuv
        if pm.get("_metric_uv") is not None and 0 <= loc < len(pm["_metric_uv"]):
            u_pt = pm["_metric_uv"][loc]
            uv = [round(float(u_pt[0]), 6), round(float(u_pt[1]), 6)]
        return str(pm["id"]), pm.get("pid", fidx), luv, uv, co

    pa, pa_i, luva, uva, coa = _info(pm_a, va, str(orig_anc.get("pa") or ""), orig_anc.get("pa_idx"), orig_anc.get("uva_loc"), orig_anc.get("uva"), orig_anc.get("co_a"))
    pb, pb_i, luvb, uvb, cob = _info(pm_b, vb, str(orig_anc.get("pb") or ""), orig_anc.get("pb_idx"), orig_anc.get("uvb_loc"), orig_anc.get("uvb"), orig_anc.get("co_b"))
    return {
        "pa": pa, "pb": pb,
        **({"pa_idx": int(pa_i)} if pa_i is not None else {}),
        **({"pb_idx": int(pb_i)} if pb_i is not None else {}),
        "uva_loc": luva, "uvb_loc": luvb, "uva": uva, "uvb": uvb, "co_a": coa, "co_b": cob,
    }


def _lookup_panel(by_name, by_idx, name_key, idx_key):
    """Look up panel strictly by string panel ID when named (NEVER fall back to integer index after panel deletion!)."""
    if name_key:
        return by_name.get(name_key)
    if idx_key is not None:
        return by_idx.get(int(idx_key))
    return None


def remap_tailor_mesh_seams(t_seams_in, panel_meshes, uv_offsets, n_v_built, res_mm):
    """Preserve or geometrically remap Tailor-authored mesh seams across Pattern Graph rebuilds (retessellation & move safe!)."""
    if not t_seams_in:
        return []
    by_name, by_idx, unique_pms = {}, {}, []
    for idx_pm, (pm, uvo) in enumerate(zip(panel_meshes, uv_offsets)):
        pm_view = dict(pm)
        if pm.get("pts_2d_m") is not None:
            pts2 = np.asarray(pm["pts_2d_m"], dtype=np.float64)
            if len(pts2) > 0:
                pm_view["_local_uv"] = pts2 - np.min(pts2, axis=0)[None, :]
                pm_view["_metric_uv"] = pts2 + np.asarray(uvo, dtype=np.float64)[None, :]
        by_name[str(pm["id"])] = pm_view
        pidx = pm.get("pid")
        by_idx[int(pidx) if pidx is not None else idx_pm] = pm_view
        unique_pms.append(pm_view)

    tol_m = max(0.025, float(res_mm) * 0.0018)
    remapped_out = []
    for ts in t_seams_in:
        tid = str(ts.get("id") or "")
        if not tid:
            continue
        orig_n, anchors, raw_pairs = ts.get("topo_vert_count"), ts.get("pair_anchors"), ts.get("pairs") or ()
        same_topo = (orig_n is not None and int(orig_n) == int(n_v_built))
        if same_topo and raw_pairs:
            valid_ps = [
                [int(p[0]), int(p[1])] for p in raw_pairs
                if isinstance(p, (list, tuple)) and len(p) >= 2 and 0 <= int(p[0]) < n_v_built and 0 <= int(p[1]) < n_v_built and int(p[0]) != int(p[1])
            ]
            anchors_ok = True
            if isinstance(anchors, list) and anchors and len(anchors) == len(valid_ps):
                for (va, vb), anc in zip(valid_ps, anchors):
                    if not isinstance(anc, dict):
                        continue
                    pm_a = _lookup_panel(by_name, by_idx, str(anc.get("pa") or ""), anc.get("pa_idx"))
                    pm_b = _lookup_panel(by_name, by_idx, str(anc.get("pb") or ""), anc.get("pb_idx"))
                    if (anc.get("pa") or anc.get("pa_idx") is not None) and not _vert_matches_anchor(pm_a, va, anc.get("uva_loc"), anc.get("uva"), anc.get("co_a")):
                        anchors_ok = False; break
                    if (anc.get("pb") or anc.get("pb_idx") is not None) and not _vert_matches_anchor(pm_b, vb, anc.get("uvb_loc"), anc.get("uvb"), anc.get("co_b")):
                        anchors_ok = False; break
            if valid_ps and anchors_ok:
                remapped_out.append(dict(ts, pairs=valid_ps, topo_vert_count=int(n_v_built)))
                continue
        if isinstance(anchors, list) and anchors:
            new_ps, new_ancs, seen_ek = [], [], set()
            for anc in anchors:
                if not isinstance(anc, dict):
                    continue
                pa_id, pb_id = str(anc.get("pa") or ""), str(anc.get("pb") or "")
                pm_a = _lookup_panel(by_name, by_idx, pa_id, anc.get("pa_idx"))
                pm_b = _lookup_panel(by_name, by_idx, pb_id, anc.get("pb_idx"))
                va = _nearest_vert_in_panel(pm_a, anc.get("uva_loc"), anc.get("uva"), anc.get("co_a"), tol_m) if pm_a is not None else None
                vb = _nearest_vert_in_panel(pm_b, anc.get("uvb_loc"), anc.get("uvb"), anc.get("co_b"), tol_m) if pm_b is not None else None
                if va is None and not pa_id and anc.get("pa_idx") is None:
                    for pmv in unique_pms:
                        cand_v = _nearest_vert_in_panel(pmv, None, None, anc.get("co_a"), tol_m)
                        if cand_v is not None: va, pm_a = cand_v, pmv; break
                if vb is None and not pb_id and anc.get("pb_idx") is None:
                    for pmv in unique_pms:
                        cand_v = _nearest_vert_in_panel(pmv, None, None, anc.get("co_b"), tol_m)
                        if cand_v is not None: vb, pm_b = cand_v, pmv; break
                if va is None or vb is None or va == vb:
                    continue
                ek = (min(va, vb), max(va, vb))
                if ek not in seen_ek:
                    seen_ek.add(ek)
                    new_ps.append([int(va), int(vb)])
                    new_ancs.append(_anchor_entry_from_panel(pm_a, va, pm_b, vb, anc))
            if new_ps:
                remapped_out.append(dict(
                    ts, pairs=new_ps, pair_anchors=new_ancs,
                    verts_a=[p[0] for p in new_ps], verts_b=[p[1] for p in new_ps],
                    topo_vert_count=int(n_v_built),
                ))
    return remapped_out


def remap_tailor_allowances(mesh, remapped_tailor_seams, seam_res, n_v_built):
    """Synchronize ``angelo_tailor_v1.seam_allowances`` vertex arrays across Pattern Graph retessellation so allowances never target wrong panels."""
    if mesh is None or TAILOR_META_PROP not in mesh:
        return
    try:
        tmeta = json.loads(str(mesh[TAILOR_META_PROP]))
    except (ValueError, TypeError):
        return
    if not isinstance(tmeta, dict) or not isinstance(tmeta.get("seam_allowances"), dict) or not tmeta["seam_allowances"]:
        return
    # Build fresh {seam_id: (verts_a, verts_b)} from both native Pattern Graph stitches and remapped Tailor seams.
    by_sid = {}
    raw_st = (seam_res or {}).get("stitches")
    raw_sids = (seam_res or {}).get("stitch_seam_ids")
    st_list = list(raw_st) if raw_st is not None else []
    st_ids = list(raw_sids) if raw_sids is not None else []
    for idx_s, pair in enumerate(st_list):
        if idx_s < len(st_ids) and len(pair) >= 2:
            sid_s = str(st_ids[idx_s] or "")
            if sid_s:
                ent = by_sid.setdefault(sid_s, ([], []))
                ent[0].append(int(pair[0])); ent[1].append(int(pair[1]))
    for ts in (remapped_tailor_seams or ()):
        tid = str(ts.get("id") or "")
        ps = ts.get("pairs") or ()
        if tid and ps:
            by_sid[tid] = ([int(p[0]) for p in ps], [int(p[1]) for p in ps])

    sa_out = {}
    changed = False
    for sid, rec in tmeta["seam_allowances"].items():
        if not isinstance(rec, dict):
            continue
        upd = dict(rec)
        if str(sid) in by_sid:
            va_n = list(dict.fromkeys(v for v in by_sid[str(sid)][0] if 0 <= v < n_v_built))
            vb_n = list(dict.fromkeys(v for v in by_sid[str(sid)][1] if 0 <= v < n_v_built))
            upd["panel_a_verts"] = va_n
            upd["panel_b_verts"] = vb_n
            upd["seam_verts"] = list(dict.fromkeys(va_n + vb_n))
            changed = True
        else:
            # Seam disappeared or topology changed without matching seam -> clear stale vertex indices instead of corrupting another panel!
            if upd.get("seam_verts") or upd.get("panel_a_verts") or upd.get("panel_b_verts"):
                upd["seam_verts"], upd["panel_a_verts"], upd["panel_b_verts"] = [], [], []
                changed = True
        sa_out[sid] = upd
    if changed:
        tmeta["seam_allowances"] = sa_out
        mesh[TAILOR_META_PROP] = json.dumps(tmeta, sort_keys=True)
