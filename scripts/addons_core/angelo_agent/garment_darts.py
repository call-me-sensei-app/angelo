# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geometric fabric-removing dart cutouts, S/M/L size grading, and kimono pattern-graph block (NO_NUMPY_OK)."""

import copy
import math

from . import read_only
from .ui_text import n_


def _r1(val): return round(float(val), 1)
def _clamp(val, lo, hi): return lo if val < lo else (hi if val > hi else val)
def _dist2(a, b): return math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))


def _signed_area_mm2(poly):
    n = len(poly)
    return 0.0 if n < 3 else 0.5 * sum(
        float(poly[i][0]) * float(poly[(i + 1) % n][1]) - float(poly[(i + 1) % n][0]) * float(poly[i][1])
        for i in range(n)
    )


def _point_in_poly(px, py, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i][0]), float(poly[i][1])
        xj, yj = float(poly[j][0]), float(poly[j][1])
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _segments_cross(a, b, c, d):
    def _o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return (_o(a, b, c) * _o(a, b, d) < -1e-6) and (_o(c, d, a) * _o(c, d, b) < -1e-6)


def _is_simple_ccw(poly):
    n = len(poly)
    if n < 3 or _signed_area_mm2(poly) <= 1e-3:
        return False
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _segments_cross(a, b, poly[j], poly[(j + 1) % n]):
                return False
    return True


# ---------------------------------------------------------------------------
# S/M/L Size Grading Presets (standard garment grading deltas over avatar fit)
# ---------------------------------------------------------------------------

SIZE_GRADING_PRESETS = ("AVATAR_FIT", "XS", "S", "M", "L", "XL")

SIZE_GRADING_TABLE = read_only.frozen({
    "AVATAR_FIT": read_only.frozen({"label": n_("Avatar Fit"), "circ_delta_mm": 0.0, "shoulder_delta_mm": 0.0, "len_scale": 1.00, "arm_scale": 1.00, "ease_delta_mm": 0.0}),
    "XS": read_only.frozen({"label": n_("XS"), "circ_delta_mm": -60.0, "shoulder_delta_mm": -16.0, "len_scale": 0.94, "arm_scale": 0.94, "ease_delta_mm": -4.0}),
    "S": read_only.frozen({"label": n_("S"), "circ_delta_mm": -30.0, "shoulder_delta_mm": -8.0, "len_scale": 0.97, "arm_scale": 0.97, "ease_delta_mm": -2.0}),
    "M": read_only.frozen({"label": n_("M"), "circ_delta_mm": 0.0, "shoulder_delta_mm": 0.0, "len_scale": 1.00, "arm_scale": 1.00, "ease_delta_mm": 0.0}),
    "L": read_only.frozen({"label": n_("L"), "circ_delta_mm": 40.0, "shoulder_delta_mm": 10.0, "len_scale": 1.03, "arm_scale": 1.03, "ease_delta_mm": 5.0}),
    "XL": read_only.frozen({"label": n_("XL"), "circ_delta_mm": 85.0, "shoulder_delta_mm": 22.0, "len_scale": 1.06, "arm_scale": 1.06, "ease_delta_mm": 11.0}),
})


def resolve_size_grade(size_preset="AVATAR_FIT"):
    """Validate and return ``(canonical_key, grade_spec)`` for a size grading preset."""
    key = str(size_preset or "AVATAR_FIT").strip().upper() or "AVATAR_FIT"
    spec = SIZE_GRADING_TABLE.get(key)
    if spec is None:
        raise ValueError(
            "Unknown size_preset %r (expected one of %s)" % (size_preset, ", ".join(SIZE_GRADING_PRESETS))
        )
    return key, spec


def apply_size_grade_to_measurements(measurements_mm, size_preset="AVATAR_FIT"):
    """Apply standard S/M/L grading deltas on top of extracted avatar body measurements (mm)."""
    key, g = resolve_size_grade(size_preset)
    out = dict(measurements_mm)
    out["size_preset"] = key
    if key in ("AVATAR_FIT", "M"):
        return out
    cd = float(g["circ_delta_mm"])
    sd = float(g["shoulder_delta_mm"])
    ls = float(g["len_scale"])
    as_ = float(g["arm_scale"])
    out["chest_circ_mm"] = _r1(max(520.0, float(out["chest_circ_mm"]) + cd))
    out["waist_circ_mm"] = _r1(max(440.0, float(out["waist_circ_mm"]) + cd * 0.90))
    out["hip_circ_mm"] = _r1(max(540.0, float(out["hip_circ_mm"]) + cd * 0.95))
    out["neck_circ_mm"] = _r1(max(260.0, float(out["neck_circ_mm"]) + cd * 0.22))
    out["shoulder_w_mm"] = _r1(max(260.0, float(out["shoulder_w_mm"]) + sd))
    out["bicep_circ_mm"] = _r1(max(180.0, float(out["bicep_circ_mm"]) + cd * 0.32))
    out["wrist_circ_mm"] = _r1(max(125.0, float(out["wrist_circ_mm"]) + cd * 0.16))
    out["thigh_circ_mm"] = _r1(max(340.0, float(out["thigh_circ_mm"]) + cd * 0.52))
    out["ankle_circ_mm"] = _r1(max(210.0, float(out["ankle_circ_mm"]) + cd * 0.24))
    out["back_len_mm"] = _r1(max(320.0, float(out["back_len_mm"]) * ls))
    out["torso_waist_len_mm"] = _r1(max(240.0, float(out["torso_waist_len_mm"]) * ls))
    out["arm_len_mm"] = _r1(max(300.0, float(out["arm_len_mm"]) * as_))
    out["leg_outseam_mm"] = _r1(max(520.0, float(out["leg_outseam_mm"]) * ls))
    out["leg_inseam_mm"] = _r1(max(380.0, float(out["leg_inseam_mm"]) * ls))
    return out


def apply_size_grade_to_studio_params(block_spec, *, size_preset="AVATAR_FIT", ease_mm=None, hem_offset_mm=0.0, body_height_m=1.70):
    """Resolve Studio ``(size_key, graded_ease_mm, graded_hem_offset_mm)`` from a size preset."""
    key, g = resolve_size_grade(size_preset)
    base_ease = float(block_spec.default_ease_mm) if ease_mm is None else float(ease_mm)
    base_hem = float(hem_offset_mm or 0.0)
    if key in ("AVATAR_FIT", "M"):
        return key, base_ease, base_hem
    graded_ease = round(_clamp(base_ease + float(g["ease_delta_mm"]), 0.0, 60.0), 2)
    span_mm = max(250.0, abs(float(block_spec.top_ratio) - float(block_spec.hem_ratio)) * float(body_height_m) * 1000.0)
    hem_delta = -(float(g["len_scale"]) - 1.0) * span_mm
    graded_hem = round(_clamp(base_hem + hem_delta, -200.0, 200.0), 2)
    return key, graded_ease, graded_hem


# ---------------------------------------------------------------------------
# Real Geometric Fabric-Removing Dart Cutters
# ---------------------------------------------------------------------------

def _remap_edge_idx(idx, edge_index, n_old, n_inserted):
    """Map an outline vertex index from ``[0..n_old-1]`` after inserting ``n_inserted`` verts after ``edge_index``."""
    i = int(idx) % n_old
    return i if i <= edge_index else (i + n_inserted)


def _remap_seams_for_dart(seams, panel_id, edge_index, n_old, n_inserted):
    """Atomically shift seam edge indices on ``panel_id`` after inserting dart vertices into ``edge_index``."""
    out = []
    for s in seams:
        sc = copy.deepcopy(s)
        for pkey, ekey, ikey in (("panel_a", "edge_a", "internal_line_a"), ("panel_b", "edge_b", "internal_line_b")):
            if str(sc.get(pkey) or "") == panel_id and not sc.get(ikey) and sc.get(ekey) is not None:
                i0, i1 = int(sc[ekey][0]), int(sc[ekey][1])
                sc[ekey] = [
                    _remap_edge_idx(i0, edge_index, n_old, n_inserted),
                    _remap_edge_idx(i1, edge_index, n_old, n_inserted),
                ]
        out.append(sc)
    return out


def _unique_seam_name(seams, base_id):
    used = {str(s.get("id") or "") for s in seams}
    if base_id not in used:
        return base_id
    k = 1
    while f"{base_id}_{k}" in used:
        k += 1
    return f"{base_id}_{k}"


def _edge_frame(outline_mm, edge_index):
    n = len(outline_mm)
    ei = int(edge_index)
    if ei < 0 or ei >= n:
        raise ValueError("edge_index %d out of range [0, %d]" % (ei, n - 1))
    p0 = (float(outline_mm[ei][0]), float(outline_mm[ei][1]))
    p1 = (float(outline_mm[(ei + 1) % n][0]), float(outline_mm[(ei + 1) % n][1]))
    elen = _dist2(p0, p1)
    if elen < 10.0:
        raise ValueError("Boundary edge %d is too short (%.1f mm) for a geometric dart" % (ei, elen))
    tx, ty = (p1[0] - p0[0]) / elen, (p1[1] - p0[1]) / elen
    # Outline is CCW -> rotating edge tangent +90 deg points strictly into the panel interior.
    nx, ny = -ty, tx
    return p0, p1, elen, (tx, ty), (nx, ny)


def cut_wedge_dart(
    graph,
    panel_id,
    *,
    edge_index=0,
    t_along=0.5,
    width_mm=22.0,
    depth_mm=130.0,
    tip_offset_mm=0.0,
    seam_id=None,
):
    """Cut a real V-wedge fabric-removing dart into boundary ``edge_index`` and add its matched STITCH seam."""
    g = copy.deepcopy(graph)
    panel = next((p for p in g.get("panels") or () if str(p.get("id")) == str(panel_id)), None)
    if panel is None:
        raise ValueError("Panel %r not found in pattern graph" % (panel_id,))
    outline = [[float(q[0]), float(q[1])] for q in panel["outline_mm"]]
    n_old = len(outline)
    if _signed_area_mm2(outline) <= 1e-3:
        raise ValueError("Panel %r outline must be counter-clockwise with positive area" % (panel_id,))
    p0, _p1, elen, (tx, ty), (nx, ny) = _edge_frame(outline, edge_index)

    w = _clamp(float(width_mm), 4.0, elen * 0.45)
    d = max(12.0, float(depth_mm))
    half_w = 0.5 * w
    margin = max(4.0, half_w + 3.0)
    s_center = _clamp(float(t_along) * elen, margin, elen - margin)
    d_start = [_r1(p0[0] + tx * (s_center - half_w)), _r1(p0[1] + ty * (s_center - half_w))]
    d_end = [_r1(p0[0] + tx * (s_center + half_w)), _r1(p0[1] + ty * (s_center + half_w))]
    d_apex = [
        _r1(p0[0] + tx * (s_center + float(tip_offset_mm)) + nx * d),
        _r1(p0[1] + ty * (s_center + float(tip_offset_mm)) + ny * d),
    ]
    if not _point_in_poly(d_apex[0], d_apex[1], outline):
        raise ValueError("Dart apex (%.1f, %.1f) lies outside panel %r" % (d_apex[0], d_apex[1], panel_id))

    new_outline = outline[: edge_index + 1] + [d_start, d_apex, d_end] + outline[edge_index + 1 :]
    if not _is_simple_ccw(new_outline):
        raise ValueError("Wedge dart cut on panel %r created a self-intersecting or degenerate outline" % (panel_id,))

    area_before = abs(_signed_area_mm2(outline)) * 0.01
    area_after = abs(_signed_area_mm2(new_outline)) * 0.01
    panel["outline_mm"] = new_outline
    g["seams"] = _remap_seams_for_dart(g.get("seams") or (), str(panel_id), int(edge_index), n_old, 3)

    idx_start, idx_apex, idx_end = int(edge_index) + 1, int(edge_index) + 2, int(edge_index) + 3
    sid = _unique_seam_name(g["seams"], str(seam_id or f"dart_{panel_id}"))
    g["seams"].append({
        "id": sid, "panel_a": str(panel_id), "edge_a": [idx_start, idx_apex],
        "panel_b": str(panel_id), "edge_b": [idx_apex, idx_end],
        "reversed": True, "seam_kind": "STITCH", "is_dart": True,
    })
    return g, {
        "seam_id": sid, "panel_id": str(panel_id), "dart_type": "WEDGE",
        "width_mm": round(w, 2), "depth_mm": round(d, 2),
        "leg_a_mm": round(_dist2(d_start, d_apex), 2), "leg_b_mm": round(_dist2(d_apex, d_end), 2),
        "removed_area_cm2": round(max(0.0, area_before - area_after), 2),
        "vertex_indices": [idx_start, idx_apex, idx_end],
    }


def cut_contour_dart(
    graph,
    panel_id,
    *,
    edge_index=0,
    t_along=0.5,
    hem_width_mm=10.0,
    waist_width_mm=24.0,
    waist_depth_mm=120.0,
    total_depth_mm=220.0,
    seam_id=None,
):
    """Cut a real 5-vertex waist-contouring fabric-removing dart and add its matched 2-segment STITCH seam."""
    g = copy.deepcopy(graph)
    panel = next((p for p in g.get("panels") or () if str(p.get("id")) == str(panel_id)), None)
    if panel is None:
        raise ValueError("Panel %r not found in pattern graph" % (panel_id,))
    outline = [[float(q[0]), float(q[1])] for q in panel["outline_mm"]]
    n_old = len(outline)
    if _signed_area_mm2(outline) <= 1e-3:
        raise ValueError("Panel %r outline must be counter-clockwise with positive area" % (panel_id,))
    p0, _p1, elen, (tx, ty), (nx, ny) = _edge_frame(outline, edge_index)

    hw_hem = 0.5 * _clamp(float(hem_width_mm), 4.0, elen * 0.30)
    hw_waist = 0.5 * _clamp(float(waist_width_mm), hw_hem * 2.0, elen * 0.44)
    d_tot = max(30.0, float(total_depth_mm))
    d_w = _clamp(float(waist_depth_mm), 12.0, d_tot - 12.0)
    margin = max(6.0, hw_waist + 4.0)
    s_c = _clamp(float(t_along) * elen, margin, elen - margin)

    def _pt(s_off, n_off):
        return [_r1(p0[0] + tx * (s_c + s_off) + nx * n_off), _r1(p0[1] + ty * (s_c + s_off) + ny * n_off)]

    hem_l = _pt(-hw_hem, 0.0)
    waist_l = _pt(-hw_waist, d_w)
    apex = _pt(0.0, d_tot)
    waist_r = _pt(hw_waist, d_w)
    hem_r = _pt(hw_hem, 0.0)
    for pt in (waist_l, apex, waist_r):
        if not _point_in_poly(pt[0], pt[1], outline):
            raise ValueError("Contour dart point (%.1f, %.1f) lies outside panel %r" % (pt[0], pt[1], panel_id))

    new_outline = outline[: edge_index + 1] + [hem_l, waist_l, apex, waist_r, hem_r] + outline[edge_index + 1 :]
    if not _is_simple_ccw(new_outline):
        raise ValueError("Contour dart cut on panel %r created a self-intersecting or degenerate outline" % (panel_id,))

    area_before = abs(_signed_area_mm2(outline)) * 0.01
    area_after = abs(_signed_area_mm2(new_outline)) * 0.01
    panel["outline_mm"] = new_outline
    g["seams"] = _remap_seams_for_dart(g.get("seams") or (), str(panel_id), int(edge_index), n_old, 5)

    idx_hl, idx_apex, idx_hr = int(edge_index) + 1, int(edge_index) + 3, int(edge_index) + 5
    sid = _unique_seam_name(g["seams"], str(seam_id or f"dart_{panel_id}"))
    g["seams"].append({
        "id": sid, "panel_a": str(panel_id), "edge_a": [idx_hl, idx_apex],
        "panel_b": str(panel_id), "edge_b": [idx_apex, idx_hr],
        "reversed": True, "seam_kind": "STITCH", "is_dart": True,
    })
    leg_a = _dist2(hem_l, waist_l) + _dist2(waist_l, apex)
    leg_b = _dist2(apex, waist_r) + _dist2(waist_r, hem_r)
    return g, {
        "seam_id": sid, "panel_id": str(panel_id), "dart_type": "CONTOUR",
        "hem_width_mm": round(2.0 * hw_hem, 2), "waist_width_mm": round(2.0 * hw_waist, 2),
        "total_depth_mm": round(d_tot, 2), "leg_a_mm": round(leg_a, 2), "leg_b_mm": round(leg_b, 2),
        "removed_area_cm2": round(max(0.0, area_before - area_after), 2),
        "vertex_indices": [idx_hl, idx_hl + 1, idx_apex, idx_hl + 3, idx_hr],
    }


def cut_panel_darts(graph, dart_specs):
    """Cut a batch of darts, resolving every ``t_along`` against the original un-cut edge length."""
    g = copy.deepcopy(graph)
    orig_lens = {
        (str(p.get("id", "")), ei): _dist2(out[ei], out[(ei + 1) % len(out)])
        for p in (g.get("panels") or ()) for out in (p.get("outline_mm") or (),) for ei in range(len(out))
    }
    infos = []
    # Process descending (edge_index, t_along) per panel so lower edge indices & edge prefixes stay anchored at p0!
    indexed = list(enumerate(dart_specs or ()))
    indexed.sort(key=lambda it: (str(it[1].get("panel_id", "")), -int(it[1].get("edge_index", 0)), -float(it[1].get("t_along", 0.5))))
    for _orig_i, spec in indexed:
        kind, pid, ei = str(spec.get("dart_type") or "WEDGE").upper(), str(spec["panel_id"]), int(spec.get("edge_index", 0))
        t_eff = float(spec.get("t_along", 0.5))
        panel = next((p for p in g.get("panels") or () if str(p.get("id")) == pid), None)
        if panel is not None and (pid, ei) in orig_lens and 0 <= ei < len(panel["outline_mm"]):
            out = panel["outline_mm"]
            cur_len = _dist2(out[ei], out[(ei + 1) % len(out)])
            if cur_len > 1e-6 and orig_lens[(pid, ei)] > 1e-6:
                t_eff = (t_eff * orig_lens[(pid, ei)]) / cur_len
        if kind == "CONTOUR":
            g, info = cut_contour_dart(
                g, pid, edge_index=ei, t_along=t_eff,
                hem_width_mm=float(spec.get("hem_width_mm", 10.0)), waist_width_mm=float(spec.get("waist_width_mm", 24.0)),
                waist_depth_mm=float(spec.get("waist_depth_mm", 120.0)), total_depth_mm=float(spec.get("total_depth_mm", 220.0)),
                seam_id=spec.get("seam_id"),
            )
        else:
            g, info = cut_wedge_dart(
                g, pid, edge_index=ei, t_along=t_eff,
                width_mm=float(spec.get("width_mm", 22.0)), depth_mm=float(spec.get("depth_mm", 130.0)),
                tip_offset_mm=float(spec.get("tip_offset_mm", 0.0)), seam_id=spec.get("seam_id"),
            )
        infos.append(info)
    return g, infos


# ---------------------------------------------------------------------------
# Kimono Jacket 2D Pattern Graph Block (flat shoulder cap + open miyatsukuchi)
# ---------------------------------------------------------------------------

def build_kimono_jacket_graph(m):
    """Build a 6-panel kimono haori/jacket pattern graph with flat shoulder cap and open underarm vent."""
    silk = [0.22, 0.25, 0.42, 1.0]
    eri_col = [0.84, 0.78, 0.74, 1.0]
    w_back = _r1(max(420.0, 0.5 * m["chest_circ_mm"] + 80.0))
    tot_h = _r1(max(520.0, m["back_len_mm"] + 90.0))
    # Authentic Japanese kimono construction: flat top shoulder line, open miyatsukuchi underarm vent!
    vent_h = _r1(_clamp(tot_h * 0.16, 85.0, 125.0))
    attach_h = _r1(_clamp(m["bicep_circ_mm"] * 0.72, 195.0, 260.0))
    side_y = _r1(max(120.0, tot_h - attach_h - vent_h))
    vent_top_y = _r1(side_y + vent_h)
    neck_w = _r1(_clamp(m["neck_circ_mm"] * 0.44, 135.0, w_back * 0.42))
    b_nl, b_nr = _r1(0.5 * (w_back - neck_w)), _r1(0.5 * (w_back + neck_w))
    sh_len = _r1(b_nl)
    w_front = _r1(0.5 * w_back + 45.0)
    f_nk_x = _r1(max(30.0, w_front - sh_len))

    # Back (8 verts CCW): flat top shoulder [4->5] & [6->7], open vent [2->3] & [8->9]? Keep clean 10-vert!
    # 0:(0,0) -> 1:(w_back,0) -> 2:(w_back, side_y) -> 3:(w_back, vent_top_y) -> 4:(w_back, tot_h)
    # -> 5:(b_nr, tot_h) -> 6:(b_nl, tot_h) -> 7:(0, tot_h) -> 8:(0, vent_top_y) -> 9:(0, side_y)
    back_out = [
        [0.0, 0.0], [w_back, 0.0], [w_back, side_y], [w_back, vent_top_y], [w_back, tot_h],
        [b_nr, tot_h], [b_nl, tot_h], [0.0, tot_h], [0.0, vent_top_y], [0.0, side_y],
    ]
    # Front_L (7 verts CCW): x=0 center overlap, x=w_front left side seam + vent + flat armhole attach.
    fl_out = [
        [0.0, 0.0], [w_front, 0.0], [w_front, side_y], [w_front, vent_top_y],
        [w_front, tot_h], [f_nk_x, tot_h], [0.0, _r1(tot_h * 0.62)],
    ]
    # Front_R (7 verts CCW): exact mirror of Front_L.
    fr_out = [
        [0.0, 0.0], [w_front, 0.0], [w_front, _r1(tot_h * 0.62)], [_r1(w_front - f_nk_x), tot_h],
        [0.0, tot_h], [0.0, vent_top_y], [0.0, side_y],
    ]

    # Rectangular kimono hanging sleeve (sode): full arm length, wide hanging bag (tamoto), flat cap!
    slv_len = _r1(max(460.0, m["arm_len_mm"] * 1.05))
    # Sleeve top cap splits into front attach [2->3] & back attach [3->4] matching attach_h each!
    slv_w = _r1(2.0 * attach_h)
    slv_out = [
        [0.0, 0.0], [slv_w, 0.0], [slv_w, slv_len], [_r1(attach_h), slv_len], [0.0, slv_len],
    ]
    # Flat kimono collar band (Eri): sewn around Back neck + front diagonal necklines.
    f_nk_len = _r1(_dist2((f_nk_x, tot_h), (0.0, _r1(tot_h * 0.62))))
    eri_tot = _r1(2.0 * f_nk_len + neck_w)
    eri_h = 68.0
    eri_out = [
        [0.0, 0.0], [f_nk_len, 0.0], [_r1(f_nk_len + neck_w), 0.0], [eri_tot, 0.0],
        [eri_tot, eri_h], [0.0, eri_h],
    ]
    return {
        "name": "Kimono_Jacket",
        "mesh_resolution_mm": 20.0,
        "panels": [
            {"id": "Back", "outline_mm": back_out, "fabric_preset": "SILK_SATIN_88", "behavior": "LINEAR",
             "color": silk, "placement": "TORSO_BACK", "clearance_mm": 10.0, "layer_order": 2},
            {"id": "Front_L", "outline_mm": fl_out, "fabric_preset": "SILK_SATIN_88", "behavior": "LINEAR",
             "color": silk, "placement": "TORSO_FRONT", "around_deg": 42.0, "clearance_mm": 10.0, "layer_order": 2},
            {"id": "Front_R", "outline_mm": fr_out, "fabric_preset": "SILK_SATIN_88", "behavior": "LINEAR",
             "color": silk, "placement": "TORSO_FRONT", "around_deg": -42.0, "clearance_mm": 10.0, "layer_order": 2},
            {"id": "Kimono_Sleeve_L", "outline_mm": copy.deepcopy(slv_out), "fabric_preset": "SILK_SATIN_88",
             "behavior": "LINEAR", "color": silk, "placement": "ARM_L", "clearance_mm": 12.0, "layer_order": 2},
            {"id": "Kimono_Sleeve_R", "outline_mm": copy.deepcopy(slv_out), "fabric_preset": "SILK_SATIN_88",
             "behavior": "LINEAR", "color": silk, "placement": "ARM_R", "clearance_mm": 12.0, "layer_order": 2},
            {"id": "Eri_Collar", "outline_mm": eri_out, "fabric_preset": "COTTON_POPLIN", "behavior": "LINEAR",
             "color": eri_col, "placement": "COLLAR", "clearance_mm": 9.0, "layer_order": 2,
             "interlining": "LIGHT_FUSIBLE", "anchor_weight": 0.30,
             "internal_lines": [{"name": "eri_fold", "points_mm": [[2.0, 34.0], [_r1(eri_tot - 2.0), 34.0]]}]},
        ],
        "seams": [
            # Lower side seams ONLY below the open miyatsukuchi underarm vent!
            {"id": "side_l", "panel_a": "Front_L", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [9, 0], "reversed": True},
            {"id": "side_r", "panel_a": "Front_R", "edge_a": [6, 0], "panel_b": "Back", "edge_b": [1, 2], "reversed": True},
            # Flat horizontal shoulder seams
            {"id": "shoulder_l", "panel_a": "Front_L", "edge_a": [4, 5], "panel_b": "Back", "edge_b": [6, 7], "reversed": True},
            {"id": "shoulder_r", "panel_a": "Front_R", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [4, 5], "reversed": True},
            # Flat kimono sleeve cap seams ONLY along upper attach_h (vent [2->3] & [8->9] stay OPEN!)
            {"id": "armhole_l_f", "panel_a": "Kimono_Sleeve_L", "edge_a": [2, 3], "panel_b": "Front_L", "edge_b": [3, 4], "reversed": False},
            {"id": "armhole_l_b", "panel_a": "Kimono_Sleeve_L", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [7, 8], "reversed": False},
            {"id": "armhole_r_f", "panel_a": "Kimono_Sleeve_R", "edge_a": [2, 3], "panel_b": "Front_R", "edge_b": [4, 5], "reversed": True},
            {"id": "armhole_r_b", "panel_a": "Kimono_Sleeve_R", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [3, 4], "reversed": True},
            # Kimono sleeve hanging bottom closed along bag seam (leaving wide sleeve wrist opening!)
            {"id": "sleeve_l_under", "panel_a": "Kimono_Sleeve_L", "edge_a": [1, 2], "panel_b": "Kimono_Sleeve_L", "edge_b": [4, 0], "reversed": True},
            {"id": "sleeve_r_under", "panel_a": "Kimono_Sleeve_R", "edge_a": [1, 2], "panel_b": "Kimono_Sleeve_R", "edge_b": [4, 0], "reversed": True},
            # Eri collar sewn around back neck + front gorges
            {"id": "eri_back", "panel_a": "Eri_Collar", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [5, 6], "reversed": True},
            {"id": "eri_front_l", "panel_a": "Eri_Collar", "edge_a": [0, 1], "panel_b": "Front_L", "edge_b": [5, 6], "reversed": True},
            {"id": "eri_front_r", "panel_a": "Eri_Collar", "edge_a": [2, 3], "panel_b": "Front_R", "edge_b": [2, 3], "reversed": True},
            {"id": "eri_crease", "panel_a": "Eri_Collar", "internal_line_a": "eri_fold", "panel_b": "Eri_Collar", "internal_line_b": "eri_fold", "seam_kind": "FOLD", "fold_angle_deg": 150.0, "fold_stiffness_mult": 12.0},
        ],
    }


_NON_WELDABLE_KINDS = frozenset({"BUTTON", "BUTTONS", "ZIPPER", "PLACKET", "CLOSURE", "GATHER"})


def normalize_seam_pair_entry(item, fallback_kind=""):
    """Normalize list/tuple ``[a, b, ...]`` or dict ``{'a','b'}`` / ``{'button_vert','hole_vert'}`` -> ``(a, b, kind_upper)`` or None."""
    if isinstance(item, dict):
        if "a" in item and "b" in item:
            a, b, dflt_k = int(item["a"]), int(item["b"]), fallback_kind
        elif "button_vert" in item and "hole_vert" in item:
            a, b, dflt_k = int(item["button_vert"]), int(item["hole_vert"]), "BUTTON"
        else:
            return None
        return a, b, str(item.get("kind") or item.get("seam_kind") or dflt_k).upper()
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        k = item[2].upper() if (len(item) >= 3 and isinstance(item[2], str)) else str(fallback_kind).upper()
        return int(item[0]), int(item[1]), k
    return None


def filter_weldable_seam_pairs(meta, *, extra_fasteners=None):
    """Return ``(weldable_pairs, weldable_ids)`` excluding all button, placket, gather & zipper closure pairs."""
    if not isinstance(meta, dict): return [], []
    excluded = set()
    def _excl(a, b):
        ia, ib = int(a), int(b)
        if ia != ib: excluded.add((ia, ib) if ia < ib else (ib, ia))
    for key in ("button_pairs", "zipper_pairs", "closure_pairs"):
        for item in meta.get(key) or ():
            norm = normalize_seam_pair_entry(item)
            if norm is not None: _excl(norm[0], norm[1])
    for item in extra_fasteners or ():
        norm = normalize_seam_pair_entry(item)
        if norm is not None: _excl(norm[0], norm[1])
    for trec in (meta.get("tailor_seam_records") or {}).values():
        if isinstance(trec, dict) and str(trec.get("seam_kind") or "STITCH").upper() in _NON_WELDABLE_KINDS:
            for item in (trec.get("pairs") or ()):
                norm = normalize_seam_pair_entry(item)
                if norm is not None: _excl(norm[0], norm[1])
    sim_st, sim_k = list(meta.get("sim_stitches") or ()), list(meta.get("stitch_kinds") or ())
    for idx, pair in enumerate(sim_st):
        par_k = str(sim_k[idx]).upper() if idx < len(sim_k) else ""
        norm = normalize_seam_pair_entry(pair, fallback_kind=par_k)
        if norm is not None and (norm[2] in _NON_WELDABLE_KINDS or par_k in _NON_WELDABLE_KINDS): _excl(norm[0], norm[1])
    raw_pairs, raw_ids = list(meta.get("seam_pairs") or ()), list(meta.get("seam_pair_ids") or ())
    if not raw_ids and len(meta.get("stitch_seam_ids") or ()) == len(raw_pairs): raw_ids = list(meta.get("stitch_seam_ids") or ())
    for entry in raw_pairs:
        norm = normalize_seam_pair_entry(entry)
        if norm is not None and norm[2] in _NON_WELDABLE_KINDS: _excl(norm[0], norm[1])
    out_pairs, out_ids = [], []
    for idx, entry in enumerate(raw_pairs):
        norm = normalize_seam_pair_entry(entry, fallback_kind="STITCH")
        if norm is None: continue
        a, b, kind = norm
        sid = str(entry.get("seam_id") or entry.get("id") or (raw_ids[idx] if idx < len(raw_ids) else "seam")) if isinstance(entry, dict) else (str(raw_ids[idx]) if idx < len(raw_ids) else "seam")
        k = (a, b) if a < b else (b, a)
        if kind in _NON_WELDABLE_KINDS or k in excluded or a == b: continue
        out_pairs.append([a, b]); out_ids.append(sid)
    return out_pairs, out_ids
