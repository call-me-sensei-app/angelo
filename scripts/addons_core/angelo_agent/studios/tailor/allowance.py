# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Seam allowance physics compiler (resolution-independent area integration), elastic topstitching & rigid trim tacks."""

import json
import math

from .spec import (
    DEFAULT_ALLOWANCE_WIDTH_MM,
    DEFAULT_TRIM_MASS_G,
    MAX_ALLOWANCE_WIDTH_MM,
    MAX_FOLD_DEG,
    MAX_FOLD_STIFFNESS,
    MAX_TACK_MASS_G,
    MAX_TOPSTITCH_BEND_MULT,
    MIN_ALLOWANCE_WIDTH_MM,
    MIN_FOLD_DEG,
    MIN_FOLD_STIFFNESS,
    SEAM_ALLOWANCE_MODES,
    SEAM_ALLOWANCE_PHYSICS,
    SEAM_ALLOWANCE_SIDES,
    SEAM_FOLD_DIRECTIONS,
    TAILOR_META_PROP,
    TOPSTITCH_META_PROP,
    TRIM_TACK_META_PROP,
)


def _read_json_prop(obj, key, default):
    if obj is None or getattr(obj, "data", None) is None or key not in obj.data:
        return default
    try:
        val = json.loads(str(obj.data[key]))
        return val if isinstance(val, type(default)) else default
    except (ValueError, TypeError):
        return default


def _write_json_prop(obj, key, payload):
    obj.data[key] = json.dumps(payload, sort_keys=True)


def _resolve_signed_fold_deg(seam_fold_deg, fold_direction):
    if seam_fold_deg is None:
        return None
    fdir = str(fold_direction or "OUTWARD").upper()
    if fdir == "FLAT":
        return 0.0
    fdeg = max(MIN_FOLD_DEG, min(MAX_FOLD_DEG, float(seam_fold_deg)))
    if fdir == "INWARD":
        return -abs(fdeg)
    return fdeg


def set_seam_allowance_spec(
    obj,
    *,
    seam_id="default",
    allowance_mode="PRESSED_OPEN",
    allowance_width_mm=DEFAULT_ALLOWANCE_WIDTH_MM,
    allowance_side="BOTH",
    seam_fold_deg=None,
    fold_direction="OUTWARD",
    fold_stiffness_mult=10.0,
    seam_verts=None,
    panel_a_verts=None,
    panel_b_verts=None,
):
    """Persist per-seam allowance & signed seam-fold metadata cleanly on ``obj.data``."""
    mode = str(allowance_mode or "NONE").upper()
    if mode not in SEAM_ALLOWANCE_MODES:
        raise ValueError(f"Unknown allowance_mode {allowance_mode!r}")
    side = str(allowance_side or "BOTH").upper()
    if side not in SEAM_ALLOWANCE_SIDES:
        raise ValueError(f"Unknown allowance_side {allowance_side!r}")
    fdir = str(fold_direction or "OUTWARD").upper()
    if fdir not in SEAM_FOLD_DIRECTIONS:
        raise ValueError(f"Unknown fold_direction {fold_direction!r}")
    width = max(MIN_ALLOWANCE_WIDTH_MM, min(MAX_ALLOWANCE_WIDTH_MM, float(allowance_width_mm)))
    meta = _read_json_prop(obj, TAILOR_META_PROP, {})
    seams = dict(meta.get("seam_allowances") or {})
    entry = {
        "seam_id": str(seam_id or "default"),
        "allowance_mode": mode,
        "allowance_width_mm": round(width, 2),
        "allowance_side": side,
        "seam_fold_deg": (round(max(MIN_FOLD_DEG, min(MAX_FOLD_DEG, float(seam_fold_deg))), 2) if seam_fold_deg is not None else None),
        "fold_direction": fdir,
        "fold_stiffness_mult": round(max(MIN_FOLD_STIFFNESS, min(MAX_FOLD_STIFFNESS, float(fold_stiffness_mult))), 2),
    }
    if seam_verts:
        entry["seam_verts"] = [int(v) for v in seam_verts]
    if panel_a_verts:
        entry["panel_a_verts"] = [int(v) for v in panel_a_verts]
    if panel_b_verts:
        entry["panel_b_verts"] = [int(v) for v in panel_b_verts]
    seams[entry["seam_id"]] = entry
    meta["seam_allowances"] = seams
    _write_json_prop(obj, TAILOR_META_PROP, meta)
    return entry


def add_topstitch_line(
    obj, edge_pairs, *, line_id="topstitch_1", stretch_nm=1800.0,
    shorten=0.0, bend_mult=2.5, damping=0.05, break_force_n=0.0,
):
    """Attach an elastic topstitching line (with optional gathering/puckering shorten) onto ``obj.data``."""
    n_v = len(obj.data.vertices) if (obj is not None and getattr(obj, "data", None) is not None) else 0
    mesh_edges = None
    if obj is not None and getattr(obj, "data", None) is not None and hasattr(obj.data, "edges"):
        mesh_edges = {
            (min(int(e.vertices[0]), int(e.vertices[1])), max(int(e.vertices[0]), int(e.vertices[1])))
            for e in obj.data.edges
        }
    seen, pairs = set(), []
    for a, b in (edge_pairs or ()):
        ia, ib = int(a), int(b)
        if ia == ib:
            continue
        if n_v > 0 and not (0 <= ia < n_v and 0 <= ib < n_v):
            raise ValueError(f"TOPSTITCH_ADD edge ({ia}, {ib}) out of range for mesh with {n_v} vertices")
        ek = (ia, ib) if ia < ib else (ib, ia)
        if mesh_edges is not None and ek not in mesh_edges:
            raise ValueError(f"TOPSTITCH_ADD edge ({ia}, {ib}) is not an edge of mesh {obj.name!r}")
        if ek not in seen:
            seen.add(ek)
            pairs.append([ia, ib])
    if not pairs:
        raise ValueError("TOPSTITCH_ADD requires at least one valid vertex edge pair")
    sh = max(-0.25, min(0.55, float(shorten)))
    lines = [ln for ln in _read_json_prop(obj, TOPSTITCH_META_PROP, []) if str(ln.get("id")) != str(line_id)]
    rec = {
        "id": str(line_id), "edges": pairs,
        "stretch_nm": round(max(10.0, min(20000.0, float(stretch_nm))), 2),
        "shorten": round(sh, 4),
        "bend_mult": round(max(1.0, min(MAX_TOPSTITCH_BEND_MULT, float(bend_mult))), 2),
        "damping": round(max(0.0, min(2.0, float(damping))), 4),
        "break_force_n": round(max(0.0, float(break_force_n)), 2),
    }
    lines.append(rec)
    _write_json_prop(obj, TOPSTITCH_META_PROP, lines)
    return rec


def remove_topstitch_line(obj, line_id=None):
    """Remove a specific topstitch line (or all lines when ``line_id`` is omitted/empty)."""
    if obj is None or getattr(obj, "data", None) is None:
        raise ValueError("TOPSTITCH_REMOVE requires a valid MESH object")
    lines = _read_json_prop(obj, TOPSTITCH_META_PROP, [])
    if line_id:
        kept = [ln for ln in lines if str(ln.get("id")) != str(line_id)]
    else:
        kept = []
    removed = len(lines) - len(kept)
    if kept:
        _write_json_prop(obj, TOPSTITCH_META_PROP, kept)
    elif TOPSTITCH_META_PROP in obj.data:
        del obj.data[TOPSTITCH_META_PROP]
    return {"object": obj.name, "removed_count": removed, "remaining_count": len(kept)}


from .allowance_geom import (
    bind_trim_object_to_tri as _bind_trim_object_to_tri,
    triangle_strip_area_fraction as _triangle_strip_area_fraction,
)


def add_rigid_trim_tack(
    obj, *, tack_id="tack_1", trim_kind="BUTTON", mass_grams=None, anchor_tri=0,
    barycentric=(1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0), trim_object="", trim_obj_ref=None,
):
    """Attach a physically weighted trim tack using canonical ``calc_loop_triangles`` + optional VERTEX_3 binding."""
    if obj is None or getattr(obj, "data", None) is None:
        raise ValueError("TRIM_TACK_ADD requires a valid MESH object")
    mesh = obj.data
    tri_idx = int(anchor_tri)
    if hasattr(mesh, "calc_loop_triangles"):
        mesh.calc_loop_triangles()
        lts = mesh.loop_triangles
        max_tris = len(lts)
        if max_tris <= 0 or tri_idx < 0 or tri_idx >= max_tris:
            raise ValueError(f"TRIM_TACK_ADD anchor_tri={tri_idx} out of range [0, {max_tris - 1}] on {obj.name!r}")
        anchor_verts = [int(lts[tri_idx].vertices[0]), int(lts[tri_idx].vertices[1]), int(lts[tri_idx].vertices[2])]
    else:
        max_tris = sum(max(1, len(p.vertices) - 2) for p in mesh.polygons)
        if max_tris <= 0 or tri_idx < 0 or tri_idx >= max_tris:
            raise ValueError(f"TRIM_TACK_ADD anchor_tri={tri_idx} out of range [0, {max_tris - 1}] on {obj.name!r}")
        anchor_verts = []
    kind = str(trim_kind or "BUTTON").upper()
    mg = float(mass_grams) if mass_grams is not None else float(DEFAULT_TRIM_MASS_G.get(kind, 5.0))
    mg = max(0.1, min(MAX_TACK_MASS_G, mg))
    bw_in = barycentric if (barycentric is not None and len(barycentric) >= 3) else (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    bw = [max(0.0, float(w)) for w in bw_in[:3]]
    bsum = sum(bw)
    bw = [w / bsum for w in bw] if bsum > 1e-9 else [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0]
    bound_3d = _bind_trim_object_to_tri(obj, trim_obj_ref, anchor_verts, bw) if (trim_obj_ref is not None and anchor_verts) else False
    tacks = [tk for tk in _read_json_prop(obj, TRIM_TACK_META_PROP, []) if str(tk.get("id")) != str(tack_id)]
    rec = {
        "id": str(tack_id), "trim_kind": kind, "mass_kg": round(mg * 0.001, 6), "mass_grams": round(mg, 2),
        "anchor_tri": tri_idx, "anchor_verts": anchor_verts, "barycentric": [round(w, 6) for w in bw],
        "trim_object": str(trim_object or (trim_obj_ref.name if trim_obj_ref is not None else "")),
        "trim_bound_3d": bool(bound_3d),
    }
    tacks.append(rec)
    _write_json_prop(obj, TRIM_TACK_META_PROP, tacks)
    return rec


def remove_rigid_trim_tack(obj, tack_id=None, *, scene=None):
    """Remove a specific trim tack (or all tacks) and unparent any bound 3D trim object cleanly."""
    if obj is None or getattr(obj, "data", None) is None:
        raise ValueError("TRIM_TACK_REMOVE requires a valid MESH object")
    tacks = _read_json_prop(obj, TRIM_TACK_META_PROP, [])
    removed_list = [tk for tk in tacks if (not tack_id or str(tk.get("id")) == str(tack_id))]
    kept = [tk for tk in tacks if tk not in removed_list]
    if scene is not None:
        for tk in removed_list:
            tname = str(tk.get("trim_object") or "")
            tobj = scene.objects.get(tname) if tname else None
            if tobj is not None and tobj.parent == obj:
                mw = tobj.matrix_world.copy()
                tobj.parent = None
                tobj.matrix_world = mw
    if kept:
        _write_json_prop(obj, TRIM_TACK_META_PROP, kept)
    elif TRIM_TACK_META_PROP in obj.data:
        del obj.data[TRIM_TACK_META_PROP]
    return {"object": obj.name, "removed_count": len(removed_list), "remaining_count": len(kept)}


def _extract_topological_seam_edges(sv_set, tri_edge_set):
    """Return ONLY actual mesh edges connecting vertices inside ``sv_set`` (never arbitrary integer-sorted jumps)."""
    return sorted(ek for ek in tri_edge_set if ek[0] in sv_set and ek[1] in sv_set)


def compile_tailor_ipc_maps(obj, rest_verts, tris, *, base_areal_density=0.22):
    """Compile resolution-independent seam allowances, signed folds, topstitch struts & trim tacks for Exact IPC."""
    import numpy as np

    n_v, n_t = len(rest_verts), len(tris)
    tri_stretch = np.ones(n_t, dtype=np.float64)
    tri_shear = np.ones(n_t, dtype=np.float64)
    tri_bend = np.ones(n_t, dtype=np.float64)
    extra_mass = np.zeros(n_v, dtype=np.float64)
    crease_mask = np.zeros(n_t, dtype=bool)
    used_times, used_mass = False, False

    v_arr_all = np.asarray(rest_verts, dtype=np.float64).reshape(n_v, 3) if n_v > 0 else np.zeros((0, 3), dtype=np.float64)
    t_arr_all = np.asarray(tris, dtype=np.int32).reshape(n_t, 3) if n_t > 0 else np.zeros((0, 3), dtype=np.int32)
    tri_edge_set = set()
    for ti in range(n_t):
        a, b, c = int(t_arr_all[ti, 0]), int(t_arr_all[ti, 1]), int(t_arr_all[ti, 2])
        tri_edge_set.add((a, b) if a < b else (b, a))
        tri_edge_set.add((b, c) if b < c else (c, b))
        tri_edge_set.add((c, a) if c < a else (a, c))

    meta = _read_json_prop(obj, TAILOR_META_PROP, {})
    allow_entries = list((meta.get("seam_allowances") or {}).values())
    gmeta = _read_json_prop(obj, "angelo_garment_pattern", {})
    for sm in (gmeta.get("tailor_seams") or ()):
        if isinstance(sm, dict) and (str(sm.get("allowance_mode", "NONE")).upper() != "NONE" or sm.get("seam_fold_deg") is not None):
            allow_entries.append(sm)

    pattern_seam_pairs = []
    default_seam_vs = set()
    if gmeta:
        from ..ipc_refine.seam_transfer import pair_ab
        for item in (gmeta.get("seam_pairs") or ()):
            ab = pair_ab(item)
            if ab is not None and 0 <= ab[0] < n_v and 0 <= ab[1] < n_v:
                pattern_seam_pairs.append(ab)
                default_seam_vs.add(ab[0])
                default_seam_vs.add(ab[1])

    if allow_entries and n_t > 0 and n_v > 0:
        from .fold_geometry import restrict_side_panel_triangles
        tri_areas = 0.5 * np.linalg.norm(
            np.cross(v_arr_all[t_arr_all[:, 1]] - v_arr_all[t_arr_all[:, 0]],
                     v_arr_all[t_arr_all[:, 2]] - v_arr_all[t_arr_all[:, 0]]), axis=1,
        )
        tri_min = np.min(v_arr_all[t_arr_all], axis=1)
        tri_max = np.max(v_arr_all[t_arr_all], axis=1)

        for entry in allow_entries:
            mode = str(entry.get("allowance_mode") or "NONE").upper()
            phys = SEAM_ALLOWANCE_PHYSICS.get(mode)
            if phys is None:
                continue
            side = str(entry.get("allowance_side") or "BOTH").upper()
            is_a, is_b = (side in ("A", "SIDE_A")), (side in ("B", "SIDE_B"))
            if is_a and entry.get("panel_a_verts"):
                svs = [int(x) for x in entry["panel_a_verts"] if 0 <= int(x) < n_v]
            elif is_b and entry.get("panel_b_verts"):
                svs = [int(x) for x in entry["panel_b_verts"] if 0 <= int(x) < n_v]
            else:
                svs = [int(x) for x in (entry.get("seam_verts") or ()) if 0 <= int(x) < n_v]
            if not svs and str(entry.get("seam_id") or "").lower() in ("", "default", "all", "*"):
                svs = sorted(default_seam_vs)
            if not svs:
                continue
            w_m = max(0.002, float(entry.get("allowance_width_mm", DEFAULT_ALLOWANCE_WIDTH_MM)) * 0.001)
            opp_vs = [int(x) for x in (entry.get("panel_b_verts" if is_a else "panel_a_verts") or ()) if 0 <= int(x) < n_v] if (is_a or is_b) else []
            # Restrict BOTH sides AND single sides to face-connected seam panel(s) (zero bleed to overlapping layers!).
            allowed_tri_mask = restrict_side_panel_triangles(t_arr_all, svs, opp_vs)

            sv_set = set(svs)
            seam_segs = _extract_topological_seam_edges(sv_set, tri_edge_set)
            frac = np.zeros(n_t, dtype=np.float64)
            if seam_segs:
                for u, v in seam_segs:
                    sa, sb = v_arr_all[u], v_arr_all[v]
                    s_lo = np.minimum(sa, sb) - w_m
                    s_hi = np.maximum(sa, sb) + w_m
                    cand = allowed_tri_mask & np.all(tri_max >= s_lo, axis=1) & np.all(tri_min <= s_hi, axis=1)
                    for ti in np.nonzero(cand)[0]:
                        f_seg = _triangle_strip_area_fraction(
                            v_arr_all[t_arr_all[ti, 0]], v_arr_all[t_arr_all[ti, 1]], v_arr_all[t_arr_all[ti, 2]],
                            sa, sb, w_m,
                        )
                        if f_seg > 0.0:
                            frac[ti] = min(1.0, frac[ti] + f_seg)
            else:
                # Fallback when seam vertices form no mesh edge (isolated point set).
                tri_centers = (v_arr_all[t_arr_all[:, 0]] + v_arr_all[t_arr_all[:, 1]] + v_arr_all[t_arr_all[:, 2]]) / 3.0
                seam_pts = v_arr_all[svs]
                min_d = np.full(n_t, 1e9, dtype=np.float64)
                for s0 in range(0, len(seam_pts), 64):
                    d_mat = np.linalg.norm(tri_centers[:, None, :] - seam_pts[s0:s0 + 64][None, :, :], axis=2)
                    min_d = np.minimum(min_d, np.min(d_mat, axis=1))
                frac = np.where(allowed_tri_mask, np.clip(1.0 - (min_d / w_m), 0.0, 1.0), 0.0)

            hit = (frac > 1e-4) & allowed_tri_mask
            if np.any(hit):
                tri_stretch[hit] *= 1.0 + frac[hit] * (float(phys["stretch_mult"]) - 1.0)
                tri_shear[hit] *= 1.0 + frac[hit] * (float(phys["shear_mult"]) - 1.0)
                tri_bend[hit] *= 1.0 + frac[hit] * (float(phys["bend_mult"]) - 1.0)
                used_times = True
                add_gsm_frac = frac[hit] * max(0.0, float(phys["gsm_mult"]) - 1.0)
                add_m_tri = tri_areas[hit] * float(base_areal_density) * add_gsm_frac / 3.0
                for col in range(3):
                    np.add.at(extra_mass, t_arr_all[hit, col], add_m_tri)
                used_mass = True
            if entry.get("seam_fold_deg") is not None:
                fold_mult = max(1.0, float(entry.get("fold_stiffness_mult", 10.0)))
                for ti in range(n_t):
                    if not allowed_tri_mask[ti]:
                        continue
                    if int(t_arr_all[ti, 0]) in sv_set or int(t_arr_all[ti, 1]) in sv_set or int(t_arr_all[ti, 2]) in sv_set:
                        crease_mask[ti] = True
                        tri_bend[ti] *= fold_mult
                        used_times = True

    hinge_edges_target = {}
    if gmeta:
        f_ang = gmeta.get("fold_edge_angles") or {}
        f_wt = gmeta.get("fold_edge_weights") or {}
        seam_pair_set = {(min(a, b), max(a, b)) for a, b in pattern_seam_pairs}
        for ks, rad_val in f_ang.items():
            parts = str(ks).split(",")
            if len(parts) == 2:
                a, b = int(parts[0]), int(parts[1])
                if 0 <= a < n_v and 0 <= b < n_v and a != b:
                    ek = (a, b) if a < b else (b, a)
                    if ek in tri_edge_set or ek in seam_pair_set:
                        hinge_edges_target[ek] = (float(rad_val), max(MIN_FOLD_STIFFNESS, float(f_wt.get(ks, 10.0))))

    for entry in allow_entries:
        fdeg = _resolve_signed_fold_deg(entry.get("seam_fold_deg"), entry.get("fold_direction"))
        if fdeg is None:
            continue
        frad = math.radians(fdeg)
        fw = max(MIN_FOLD_STIFFNESS, min(MAX_FOLD_STIFFNESS, float(entry.get("fold_stiffness_mult", 10.0))))
        # Use ONLY verified topological mesh edges inside each vertex set (no arbitrary sorted-index jumps!).
        for vkey in ("panel_a_verts", "panel_b_verts", "seam_verts"):
            sv_set = {int(x) for x in (entry.get(vkey) or ()) if 0 <= int(x) < n_v}
            for ek in _extract_topological_seam_edges(sv_set, tri_edge_set):
                hinge_edges_target[ek] = (frad, fw)

    from .fold_geometry import compile_signed_fold_hinges
    st_lines = _read_json_prop(obj, TOPSTITCH_META_PROP, [])
    seen_struts = set()
    f_res = compile_signed_fold_hinges(v_arr_all, t_arr_all, hinge_edges_target, seen_struts, seam_pairs=pattern_seam_pairs)
    struts, strut_len = list(f_res["struts"]), list(f_res["strut_length"])
    strut_pull, strut_push = list(f_res["strut_pull"]), list(f_res["strut_push"])
    strut_damp, strut_brk = list(f_res["strut_damping"]), list(f_res["strut_break"])
    signed_fold_hinges = f_res["signed_fold_hinges"]

    if st_lines and n_v > 0:
        for ln in st_lines:
            shorten = max(-0.25, min(0.55, float(ln.get("shorten", 0.0))))
            base_k = max(10.0, float(ln.get("stretch_nm", 1800.0)))
            edge_ks = ln.get("edge_stretch_nm") if isinstance(ln.get("edge_stretch_nm"), list) else None
            damp = max(0.0, float(ln.get("damping", 0.05)))
            brk = max(0.0, float(ln.get("break_force_n", 0.0)))
            bm = max(1.0, float(ln.get("bend_mult", 2.5)))
            line_edge_set = set()
            for e_i, (a, b) in enumerate(ln.get("edges") or ()):
                ia, ib = int(a), int(b)
                if 0 <= ia < n_v and 0 <= ib < n_v and ia != ib:
                    ek = (ia, ib) if ia < ib else (ib, ia)
                    line_edge_set.add(ek)
                    if ek in seen_struts:
                        continue
                    l_flat = float(np.linalg.norm(v_arr_all[ib] - v_arr_all[ia]))
                    if l_flat < 1e-6:
                        continue
                    seen_struts.add(ek)
                    k_edge = max(10.0, float(edge_ks[e_i])) if (edge_ks is not None and e_i < len(edge_ks)) else base_k
                    struts.append((ia, ib))
                    strut_len.append(max(1e-5, l_flat * (1.0 - shorten)))
                    strut_pull.append(k_edge)
                    strut_push.append(0.0)
                    strut_damp.append(damp)
                    strut_brk.append(brk)
            if bm > 1.001 and n_t > 0 and line_edge_set:
                for ti in range(n_t):
                    a, b, c = int(t_arr_all[ti, 0]), int(t_arr_all[ti, 1]), int(t_arr_all[ti, 2])
                    if (
                        ((a, b) if a < b else (b, a)) in line_edge_set
                        or ((b, c) if b < c else (c, b)) in line_edge_set
                        or ((c, a) if c < a else (a, c)) in line_edge_set
                    ):
                        tri_bend[ti] *= bm
                        used_times = True

    tacks = _read_json_prop(obj, TRIM_TACK_META_PROP, [])
    if tacks and n_t > 0:
        for tk in tacks:
            ti = int(tk.get("anchor_tri", 0))
            m_kg = float(tk.get("mass_kg", 0.0))
            bw = tk.get("barycentric") or (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
            av = tk.get("anchor_verts")
            if m_kg > 0.0:
                if av and len(av) == 3 and all(0 <= int(x) < n_v for x in av):
                    for col in range(3):
                        extra_mass[int(av[col])] += m_kg * float(bw[col])
                    used_mass = True
                elif 0 <= ti < n_t:
                    for col in range(3):
                        extra_mass[int(t_arr_all[ti, col])] += m_kg * float(bw[col])
                    used_mass = True

    return {
        "stretch_mult": tri_stretch if used_times else None,
        "shear_mult": tri_shear if used_times else None,
        "bend_mult": tri_bend if used_times else None,
        "extra_mass_kg": extra_mass if used_mass else None,
        "struts": np.asarray(struts, dtype=np.int32).reshape(-1, 2) if struts else None,
        "strut_length": np.asarray(strut_len, dtype=np.float64) if struts else None,
        "strut_pull": np.asarray(strut_pull, dtype=np.float64) if struts else None,
        "strut_push": np.asarray(strut_push, dtype=np.float64) if struts else None,
        "strut_damping": np.asarray(strut_damp, dtype=np.float64) if struts else None,
        "strut_break": (np.asarray(strut_brk, dtype=np.float64) if any(b > 0.0 for b in strut_brk) else None),
        "crease_tri_mask": crease_mask if np.any(crease_mask) else None,
        "signed_crease_mask": f_res["signed_crease_mask"],
        "signed_rest_verts": f_res["signed_rest_verts"],
        "signed_fold_hinges": signed_fold_hinges,
        "cross_seam_hinges": f_res.get("cross_seam_hinges") or [],
        "summary": {
            "allowance_rules": len(allow_entries),
            "fold_hinge_struts": len(signed_fold_hinges),
            "topstitch_struts": len(struts) - len(signed_fold_hinges),
            "trim_tacks": len(tacks),
            "added_mass_grams": round(float(np.sum(extra_mass)) * 1000.0, 2) if used_mass else 0.0,
        },
    }


def extract_pattern_tailor_seam(sid, seam, raw_seam_pairs, fold_edge_angles, fold_edge_weights):
    """Build optional Tailor seam-allowance / signed-fold record from a Pattern Graph seam dict (preserving order)."""
    allow_mode = str(seam.get("allowance_mode") or "NONE").upper()
    seam_fold_raw = seam.get("seam_fold_deg")
    if allow_mode == "NONE" and seam_fold_raw is None:
        return allow_mode, None
    raw_fw = seam.get("fold_stiffness_mult")
    sf_w = max(MIN_FOLD_STIFFNESS, min(MAX_FOLD_STIFFNESS, 10.0 if raw_fw is None else float(raw_fw)))
    # Preserve topological chain walk order from raw_seam_pairs instead of scrambling via sorted(...)!
    panel_a_verts = list(dict.fromkeys(int(va) for _, va, _ in raw_seam_pairs))
    panel_b_verts = list(dict.fromkeys(int(vb) for _, _, vb in raw_seam_pairs))
    seam_verts = list(dict.fromkeys(panel_a_verts + panel_b_verts))
    fdir = str(seam.get("fold_direction") or "OUTWARD").upper()
    entry = {
        "seam_id": sid, "allowance_mode": allow_mode,
        "allowance_width_mm": float(seam.get("allowance_width_mm") or DEFAULT_ALLOWANCE_WIDTH_MM),
        "allowance_side": str(seam.get("allowance_side") or "BOTH").upper(),
        "seam_fold_deg": (None if seam_fold_raw is None else float(seam_fold_raw)),
        "fold_direction": fdir, "fold_stiffness_mult": sf_w,
        "seam_verts": seam_verts, "panel_a_verts": panel_a_verts, "panel_b_verts": panel_b_verts,
    }
    sf_deg = _resolve_signed_fold_deg(seam_fold_raw, fdir)
    if sf_deg is not None:
        sf_rad = math.radians(sf_deg)
        for _, va, vb in raw_seam_pairs:
            ek = (min(va, vb), max(va, vb))
            fold_edge_angles[ek] = sf_rad
            fold_edge_weights[ek] = max(fold_edge_weights.get(ek, 0.0), sf_w)
    return allow_mode, entry
