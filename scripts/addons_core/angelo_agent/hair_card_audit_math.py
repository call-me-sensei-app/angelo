# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Hair-Card Spatial Audit, Coverage Raycaster & Machine-Applicable Hints (zero bpy)."""

import numpy as np

from .hair_card_scalp_math import chart_to_world, hairline_elevation_deg, world_to_local
from .mesh_to_hair_split import SpatialGrid3D


def _classify_zone(loc_pt, hu):
    """Map a head-local 3D point to a human/agent-readable anatomical region label."""
    x, y, z = float(loc_pt[0]), float(loc_pt[1]), float(loc_pt[2])
    if z < -0.35 * hu:
        return "neck" if abs(x) < 0.30 * hu else "shoulders"
    if abs(x) > 0.30 * hu and abs(y) < 0.16 * hu and z < 0.08 * hu:
        return "ear_right" if x > 0.0 else "ear_left"
    if z > 0.24 * hu:
        return "crown"
    if y > 0.12 * hu:
        return "forehead"
    if y < -0.14 * hu:
        return "nape"
    return "temple_R" if x > 0.0 else "temple_L"


def _compute_scalp_coverage(chart, build_res, *, n_samples=512):
    """Measure scalp coverage by cards alone vs cards+cap across stratified upper-scalp test points."""
    verts = build_res["verts"]
    faces = build_res["faces"]
    face_lids = build_res.get("face_layer_ids") or []
    if len(verts) == 0 or not faces:
        return 0.0, 0.0, 100.0, "crown"

    # Separate card centroids (non-cap) from cap centroids so cap never hides sparse cards!
    cap_ids = {ls["id"] for ls in build_res.get("layer_stats", ()) if ls.get("cards") == 1 and "cap" in ls["id"].lower()}
    card_pts = []
    all_pts = []
    for f, lid in zip(faces, face_lids):
        c = verts[list(f)].mean(axis=0)
        all_pts.append(c)
        if lid not in cap_ids:
            card_pts.append(c)

    all_arr = np.asarray(all_pts, dtype=np.float64)
    card_arr = np.asarray(card_pts, dtype=np.float64) if card_pts else np.zeros((0, 3), dtype=np.float64)
    g_all = SpatialGrid3D(all_arr)
    g_cards = SpatialGrid3D(card_arr) if len(card_arr) > 0 else None

    # Sample stratified points strictly inside the authored scalp region (excluding hairline fade band).
    rng = np.random.default_rng(1337)
    az = rng.uniform(0.0, 360.0, size=int(n_samples))
    el_min = hairline_elevation_deg(az, chart["hairline_cfg"]) + 8.0
    el = el_min + rng.random(int(n_samples)) * np.maximum(4.0, 84.0 - el_min)
    s_pts, _s_nrm = chart_to_world(chart, az, el, offset_hu=0.015)

    tol = 0.095 * chart["hu"]
    _, d_all = g_all.query_batch_nearest(s_pts)
    cov_all = float(np.mean(d_all <= tol))
    if g_cards is not None:
        _, d_cards = g_cards.query_batch_nearest(s_pts)
        cov_cards = float(np.mean(d_cards <= tol * 1.15))
        miss = d_cards > tol * 1.15
    else:
        cov_cards = 0.0
        miss = np.ones(len(s_pts), dtype=bool)

    worst_zone = "crown"
    if np.any(miss):
        loc_miss = world_to_local(chart, s_pts[miss])
        zones = [_classify_zone(p, chart["hu"]) for p in loc_miss]
        worst_zone = max(set(zones), key=zones.count)
    bald_pct = round(100.0 * (1.0 - cov_all), 2)
    return round(cov_cards, 3), round(cov_all, 3), bald_pct, worst_zone


def _compute_penetration(chart, solved_layers):
    """Count non-root strand vertices penetrating inside the head collider mesh beyond tolerance."""
    col_grid = chart["col_grid"]
    col_pts = chart["col_pts"]
    col_nrms = chart["col_nrms"]
    hu = chart["hu"]
    pen_count = 0
    max_depth = 0.0
    worst_pt = None
    for item in solved_layers:
        if item["kind"] != "cards" or len(item["strands"]) == 0:
            continue
        # Exclude root ring k=0 (deliberately embedded -0.008 HU below scalp!).
        pts = item["strands"][:, 1:, :].reshape(-1, 3)
        if len(pts) == 0:
            continue
        ni, nd = col_grid.query_batch_nearest(pts)
        signed = np.einsum("ij,ij->i", pts - col_pts[ni], col_nrms[ni])
        bad = (nd < 0.18 * hu) & (signed < -0.004 * hu)
        if np.any(bad):
            depths = -signed[bad] / max(hu, 1e-6)
            pen_count += int(np.count_nonzero(bad))
            loc_max = float(np.max(depths))
            if loc_max > max_depth:
                max_depth = loc_max
                worst_pt = pts[np.flatnonzero(bad)[int(np.argmax(depths))]]
    worst_zone = _classify_zone(world_to_local(chart, worst_pt[None, :])[0], hu) if worst_pt is not None else "none"
    return pen_count, round(max_depth, 4), worst_zone


def _compute_tip_and_symmetry(chart, solved_layers):
    """Measure tip-length stagger coefficient of variation and left/right asymmetry score."""
    lengths = []
    left_tips, right_tips = [], []
    for item in solved_layers:
        if item["kind"] != "cards" or len(item["strands"]) == 0:
            continue
        s = item["strands"]
        seg_l = np.sum(np.linalg.norm(s[:, 1:, :] - s[:, :-1, :], axis=2), axis=1)
        lengths.append(seg_l / max(chart["hu"], 1e-6))
        loc_t = world_to_local(chart, s[:, -1, :])
        left_tips.append(loc_t[loc_t[:, 0] < 0.0, 2])
        right_tips.append(loc_t[loc_t[:, 0] >= 0.0, 2])

    if not lengths:
        return 0.0, 0.5
    all_l = np.concatenate(lengths)
    tip_cv = float(np.std(all_l) / max(float(np.mean(all_l)), 1e-5))
    lt = np.concatenate([a for a in left_tips if len(a) > 0]) if any(len(a) > 0 for a in left_tips) else np.zeros(0)
    rt = np.concatenate([a for a in right_tips if len(a) > 0]) if any(len(a) > 0 for a in right_tips) else np.zeros(0)
    if len(lt) >= 4 and len(rt) >= 4:
        asym_score = float(abs(np.mean(lt) - np.mean(rt)) / max(chart["hu"], 1e-5) + 0.35 * abs(np.std(lt) - np.std(rt)) / max(chart["hu"], 1e-5))
    else:
        asym_score = 0.05
    return round(tip_cv, 3), round(min(1.0, asym_score), 3)


def _count_flipped_faces(verts, faces, loop_normals):
    """Verify outward normal agreement between polygon geometric winding and stored split normals."""
    if len(verts) == 0 or not faces or len(loop_normals) == 0:
        return 0
    flipped = 0
    li = 0
    for f in faces:
        if len(f) >= 3:
            p0, p1, p2 = verts[f[0]], verts[f[1]], verts[f[2]]
            fn = np.cross(p1 - p0, p2 - p0)
            fn_l = float(np.linalg.norm(fn))
            if fn_l > 1e-10:
                if float(np.dot(fn / fn_l, loop_normals[li])) < -0.15:
                    flipped += 1
        li += len(f)
    return flipped


def audit_hair_card_build(chart, solved_layers, build_res, recipe, atlas_meta=None, *, revision=1):
    """Produce structured spatial audit metrics, GLB export preflight & machine-applicable ``edit_hair_cards`` hints."""
    budget = int(recipe.get("tri_budget", 25000))
    tris = int(build_res.get("total_tris", 0))
    cov_cards, cov_all, bald_pct, worst_cov_zone = _compute_scalp_coverage(chart, build_res)
    pen_cnt, pen_depth, worst_pen_zone = _compute_penetration(chart, solved_layers)
    tip_cv, asym_score = _compute_tip_and_symmetry(chart, solved_layers)
    flipped = _count_flipped_faces(build_res["verts"], build_res["faces"], build_res["loop_normals"])
    max_mip_drift = float((atlas_meta or {}).get("mip_stats", {}).get("max_mip_drift_pct", 0.0))

    hints = []
    # Pick first structural/detail card layer for actionable patch paths.
    card_lay_objs = [l for l in (recipe.get("layers") or ()) if (l.get("flow") or {}).get("type") != "cap"]
    prim_lay = card_lay_objs[0] if card_lay_objs else None
    prim_lid = prim_lay["id"] if prim_lay else "scalp_cap"

    if bald_pct > 2.5 or cov_cards < 0.78:
        cov_sugg = []
        if prim_lay is not None:
            cards_d = prim_lay.get("cards") or {}
            if "count" in cards_d:
                cov_sugg.append({"op": "mul", "path": f"{prim_lid}.cards.count", "value": "1.25"})
            elif "density" in cards_d:
                cov_sugg.append({"op": "mul", "path": f"{prim_lid}.cards.density", "value": "1.25"})
            if "width_hu" in cards_d:
                cov_sugg.append({"op": "mul", "path": f"{prim_lid}.cards.width_hu", "value": "1.15"})
        hints.append({
            "code": "SCALP_SHOW",
            "severity": "warn",
            "region": worst_cov_zone,
            "evidence": {"cards_coverage": cov_cards, "with_cap": cov_all, "bald_pct": bald_pct},
            "suggest": cov_sugg,
        })
    if pen_cnt > 12 and pen_depth > 0.008:
        hints.append({
            "code": "CARD_PENETRATION",
            "severity": "warn",
            "region": worst_pen_zone,
            "evidence": {"verts": pen_cnt, "max_depth_hu": pen_depth},
            "suggest": [{"op": "mul", "path": "macros.volume", "value": "1.12"}],
        })
    if tip_cv < 0.07 and prim_lay is not None:
        hints.append({
            "code": "UNIFORM_TIPS",
            "severity": "info",
            "region": "silhouette",
            "evidence": {"tip_cv": tip_cv, "target": ">0.08"},
            "suggest": [{"op": "set", "path": f"{prim_lid}.shape.tip_stagger", "value": "0.34"}],
        })
    if tris > budget:
        hints.append({
            "code": "OVER_BUDGET",
            "severity": "warn",
            "region": "global",
            "evidence": {"tris": tris, "budget": budget},
            "suggest": [{"op": "set", "path": "tri_budget", "value": str(min(120000, max(budget, int(tris * 1.05))))}],
        })
    cur_res = int(recipe.get("atlas_resolution", 1024))
    if max_mip_drift > 8.5 and cur_res < 2048:
        hints.append({
            "code": "LOW_MIP_COVERAGE",
            "severity": "info",
            "region": "atlas",
            "evidence": {"max_mip_drift_pct": max_mip_drift, "target": "<=8.5"},
            "suggest": [{"op": "set", "path": "atlas_resolution", "value": str(min(2048, cur_res * 2))}],
        })
    if flipped > 0:
        hints.append({
            "code": "FLIPPED_NORMALS",
            "severity": "warn",
            "region": "mesh",
            "evidence": {"flipped_faces": flipped},
            "suggest": [],
        })

    preflight = {
        "glb_ready": flipped == 0 and tris > 0 and tris <= budget,
        "alpha_mode": "MASK",
        "alpha_cutoff": float((atlas_meta or {}).get("alpha_cutoff", 0.36)),
        "double_sided": True,
        "has_custom_normals": len(build_res["loop_normals"]) > 0,
        "has_vertex_ao": len(build_res["loop_colors"]) > 0,
        "atlas_resolution": int(recipe.get("atlas_resolution", 1024)),
        "shader_profile": str(recipe.get("shader_profile", "PORTABLE")),
    }
    return {
        "rev": int(revision),
        "tris": tris,
        "budget": budget,
        "cards": int(build_res.get("total_cards", 0)),
        "coverage": {"cards": cov_cards, "with_cap": cov_all, "bald_pct": bald_pct, "worst_zone": worst_cov_zone},
        "penetration": {"verts": pen_cnt, "max_depth_hu": pen_depth, "worst_zone": worst_pen_zone},
        "tip_stagger_cv": tip_cv,
        "asymmetry_score": asym_score,
        "flipped_faces": flipped,
        "head_frame_confidence": float(chart.get("confidence", 0.9)),
        "mip_drift_pct": max_mip_drift,
        "layers": list(build_res.get("layer_stats") or ()),
        "solid_legend": dict(build_res.get("solid_legend") or {}),
        "export_preflight": preflight,
        "hints": hints,
    }
