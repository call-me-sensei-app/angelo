# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Body-graded 2D Pattern Graph template builders for all 4 starter templates (NO_NUMPY_OK).

Grades ``PULLOVER_HOODIE``, ``TAILORED_JACKET``, ``PLEATED_DRESS``, and ``CARGO_PANTS`` directly
to an avatar's ``BodyFrame`` measurements (chest, waist, hip, neck, shoulder, arm length/girth,
and leg outseam/inseam) while guaranteeing matched seam arc lengths and tailored construction
(notched lapels with fold roll lines, front button overlap, waist shaping darts, shaped collar,
and tailored interlining).
"""

import copy
import math

from .garment_darts import (  # noqa: F401
    SIZE_GRADING_PRESETS, SIZE_GRADING_TABLE, apply_size_grade_to_measurements,
    build_kimono_jacket_graph, cut_panel_darts,
)
from .garment_pattern_graph_spec import PATTERN_TEMPLATES


def _r1(val): return round(float(val), 1)
def _clamp(val, lo, hi): return lo if val < lo else (hi if val > hi else val)


def _ellipse_circ_mm(rx_m, ry_m):
    a, b = max(float(rx_m), 0.01), max(float(ry_m), 0.01)
    return math.pi * (3.0 * (a + b) - math.sqrt(max(1e-8, (3.0 * a + b) * (a + 3.0 * b)))) * 1000.0


def _interp_1d(z_target, z_arr, y_arr):
    n = len(z_arr)
    if n == 0: return 0.0
    if n == 1 or z_target <= float(z_arr[0]): return float(y_arr[0])
    if z_target >= float(z_arr[-1]): return float(y_arr[-1])
    for i in range(n - 1):
        z0, z1 = float(z_arr[i]), float(z_arr[i + 1])
        if z0 <= z_target <= z1:
            t = (z_target - z0) / max(z1 - z0, 1e-8)
            return float(y_arr[i]) * (1.0 - t) + float(y_arr[i + 1]) * t
    return float(y_arr[-1])


def _dist3(p0, p1):
    return math.sqrt((float(p1[0]) - float(p0[0])) ** 2 + (float(p1[1]) - float(p0[1])) ** 2 + (float(p1[2]) - float(p0[2])) ** 2)


def extract_body_measurements_mm(body_frame=None):
    """Extract garment grading measurements (mm) from ``body_frame`` (or standard Medium defaults)."""
    if body_frame is None:
        return {
            "height_mm": 1720.0, "chest_circ_mm": 940.0, "waist_circ_mm": 780.0, "hip_circ_mm": 950.0,
            "neck_circ_mm": 370.0, "shoulder_w_mm": 410.0, "back_len_mm": 560.0, "torso_waist_len_mm": 430.0,
            "arm_len_mm": 540.0, "bicep_circ_mm": 320.0, "wrist_circ_mm": 195.0, "leg_outseam_mm": 860.0,
            "leg_inseam_mm": 640.0, "thigh_circ_mm": 515.0, "ankle_circ_mm": 340.0,
            "waist_frac": 0.55, "crotch_frac": 0.45, "neck_frac": 0.84,
        }

    h = max(0.50, float(getattr(body_frame, "height", 1.72)))
    z0 = float(getattr(body_frame, "z_min", 0.0))
    sh_rx = max(0.08, float(getattr(body_frame, "shoulder_half_x", 0.19)))
    z_crotch = _clamp(float(getattr(body_frame, "z_crotch", z0 + 0.45 * h)), z0 + 0.36 * h, z0 + 0.52 * h)
    z_hip = _clamp(float(getattr(body_frame, "z_hip", z0 + 0.50 * h)), z_crotch + 0.02 * h, z0 + 0.58 * h)
    z_waist = _clamp(float(getattr(body_frame, "z_waist", z0 + 0.58 * h)), z_hip + 0.03 * h, z0 + 0.68 * h)
    z_chest = _clamp(float(getattr(body_frame, "z_chest", z0 + 0.72 * h)), z_waist + 0.06 * h, z0 + 0.80 * h)
    z_neck = _clamp(float(getattr(body_frame, "z_neck", z0 + 0.84 * h)), z_chest + 0.06 * h, z0 + 0.90 * h)
    sz, srx, sry = getattr(body_frame, "slice_z", None), getattr(body_frame, "slice_rx", None), getattr(body_frame, "slice_ry", None)

    def _rxry(z_t, cap_mult=1.06):
        if sz is None or srx is None or sry is None or len(sz) == 0:
            return sh_rx * 0.85, sh_rx * 0.65
        return max(0.045, min(_interp_1d(z_t, sz, srx), sh_rx * cap_mult)), max(0.045, min(_interp_1d(z_t, sz, sry), sh_rx * 0.90))

    c_rx, c_ry = _rxry(z_chest, 1.05)
    w_rx, w_ry = _rxry(z_waist, 1.00)
    h_rx, h_ry = _rxry(z_hip, 1.12)
    n_rx, n_ry = _rxry(z_neck, 0.54)
    chest_c = _clamp(_ellipse_circ_mm(c_rx, c_ry), 0.36 * h * 1000.0, 0.76 * h * 1000.0)
    waist_c = _clamp(_ellipse_circ_mm(w_rx, w_ry), 0.30 * h * 1000.0, chest_c * 1.05)
    hip_c = _clamp(_ellipse_circ_mm(h_rx, h_ry), waist_c * 0.96, 0.78 * h * 1000.0)
    neck_c = _clamp(_ellipse_circ_mm(min(n_rx, sh_rx * 0.42), min(n_ry, sh_rx * 0.40)), 0.17 * h * 1000.0, 0.29 * h * 1000.0)

    arm_paths = getattr(body_frame, "arm_paths", None) or {}
    arm_lens = [sum(_dist3(p[k], p[k + 1]) for k in range(len(p) - 1)) * 1000.0 for sk in ("l", "r") if (p := arm_paths.get(sk)) is not None and len(p) >= 2]
    arm_lens = [ln for ln in arm_lens if ln > 0.16 * h * 1000.0]
    arm_len = _clamp((sum(arm_lens) / len(arm_lens)) if arm_lens else (0.33 * h * 1000.0), 0.24 * h * 1000.0, 0.42 * h * 1000.0)

    arm_radii = getattr(body_frame, "arm_radii", None) or {}
    bi_list = [math.tau * float(rr[0]) * 1000.0 for sk in ("l", "r") if (rr := arm_radii.get(sk)) is not None and len(rr) >= 3]
    wr_list = [math.tau * float(rr[2]) * 1000.0 for sk in ("l", "r") if (rr := arm_radii.get(sk)) is not None and len(rr) >= 3]
    bicep_c = _clamp((sum(bi_list) / len(bi_list)) if bi_list else (0.34 * chest_c), 0.14 * h * 1000.0, 0.30 * h * 1000.0)
    wrist_c = _clamp((sum(wr_list) / len(wr_list)) if wr_list else (0.62 * bicep_c), 0.08 * h * 1000.0, bicep_c * 0.88)

    back_len = _clamp((z_neck - (z_hip - 0.025 * h)) * 1000.0, 0.28 * h * 1000.0, 0.40 * h * 1000.0)
    waist_len = _clamp((z_neck - z_waist) * 1000.0, 0.20 * h * 1000.0, 0.31 * h * 1000.0)
    outseam = _clamp((z_waist - (z0 + 0.055 * h)) * 1000.0, 0.38 * h * 1000.0, 0.62 * h * 1000.0)
    inseam = max(0.28 * h * 1000.0, outseam - _clamp((z_waist - z_crotch) * 1000.0, 0.10 * h * 1000.0, 0.22 * h * 1000.0))
    thigh_c = _clamp(0.58 * hip_c, 0.24 * h * 1000.0, 0.44 * h * 1000.0)
    ankle_c = _clamp(0.36 * hip_c, 0.14 * h * 1000.0, thigh_c * 0.85)
    return {
        "height_mm": _r1(h * 1000.0), "chest_circ_mm": _r1(chest_c), "waist_circ_mm": _r1(waist_c),
        "hip_circ_mm": _r1(hip_c), "neck_circ_mm": _r1(neck_c), "shoulder_w_mm": _r1(2.0 * sh_rx * 1000.0),
        "back_len_mm": _r1(back_len), "torso_waist_len_mm": _r1(waist_len), "arm_len_mm": _r1(arm_len),
        "bicep_circ_mm": _r1(bicep_c), "wrist_circ_mm": _r1(wrist_c), "leg_outseam_mm": _r1(outseam),
        "leg_inseam_mm": _r1(inseam), "thigh_circ_mm": _r1(thigh_c), "ankle_circ_mm": _r1(ankle_c),
        "waist_frac": round((z_waist - z0) / h, 4), "crotch_frac": round((z_crotch - z0) / h, 4),
        "neck_frac": round((z_neck - z0) / h, 4),
    }


def _build_hoodie(m):
    sage, rib = [0.43, 0.58, 0.49, 1.0], [0.27, 0.39, 0.33, 1.0]
    w = _r1(max(360.0, 0.5 * m["chest_circ_mm"] + 55.0))
    half_w = _r1(0.5 * w)
    tot_h = _r1(max(440.0, m["back_len_mm"]))
    side_h = _r1(tot_h * 0.60)
    arm_y = _r1(tot_h * 0.885)
    arm_in = _r1(w * 0.106)
    neck_half = _r1(max(65.0, min(w * 0.24, m["neck_circ_mm"] * 0.255)))
    neck_l, neck_r = _r1(half_w - neck_half), _r1(half_w + neck_half)
    f_neck_dip = _r1(tot_h - 40.0)
    b_neck_dip = _r1(tot_h - 7.0)
    b_top = _r1(tot_h + 5.0)
    band_h = _r1(max(55.0, tot_h * 0.125))
    cuff_h = _r1(max(50.0, m["arm_len_mm"] * 0.115))
    cuff_w = _r1(max(165.0, m["wrist_circ_mm"] + 25.0))
    slv_len = _r1(max(320.0, m["arm_len_mm"] - cuff_h * 0.65))
    # Match armhole arc length on sleeve cap.
    arm_arc = math.hypot(arm_in, arm_y - side_h)
    cap_h = _r1(max(70.0, min(115.0, arm_arc * 0.48)))
    cap_half = _r1(max(cuff_w * 0.62, math.sqrt(max(100.0, arm_arc * arm_arc - cap_h * cap_h))))
    slv_x0 = _r1(0.5 * cuff_w - cap_half)
    slv_x1 = _r1(0.5 * cuff_w + cap_half)
    slv_y_arm = _r1(slv_len - cap_h)

    # Hood matched to front & back half-necklines.
    hn_f = _r1(math.hypot(neck_half, tot_h - f_neck_dip))
    hn_b = _r1(math.hypot(neck_half, b_top - b_neck_dip))
    h_tot = _r1(hn_f + hn_b)
    hood_h = _r1(max(300.0, m["height_mm"] * 0.205))
    pk_w = _r1(w * 0.72)
    pk_x0, pk_x1 = _r1(0.5 * (w - pk_w)), _r1(0.5 * (w + pk_w))
    pk_h = _r1(side_h * 0.52)
    pk_top_in = _r1(pk_w * 0.19)
    band_hf = round(_clamp(m["neck_frac"] - (tot_h + band_h) / max(m["height_mm"], 500.0), 0.38, 0.56), 3)

    front_out = [[0.0, 0.0], [w, 0.0], [w, side_h], [_r1(w - arm_in), arm_y], [neck_r, tot_h], [half_w, f_neck_dip], [neck_l, tot_h], [arm_in, arm_y], [0.0, side_h]]
    back_out = [[0.0, 0.0], [w, 0.0], [w, side_h], [_r1(w - arm_in), arm_y], [neck_r, b_top], [half_w, b_neck_dip], [neck_l, b_top], [arm_in, arm_y], [0.0, side_h]]
    hood_out = [[0.0, 0.0], [hn_f, 0.0], [h_tot, 0.0], [_r1(h_tot * 1.13), _r1(hood_h * 0.58)], [_r1(h_tot * 0.85), hood_h], [_r1(h_tot * 0.20), _r1(hood_h * 0.985)], [0.0, _r1(hood_h * 0.58)]]
    slv_out = [[0.0, 0.0], [cuff_w, 0.0], [slv_x1, slv_y_arm], [_r1(0.5 * cuff_w), slv_len], [slv_x0, slv_y_arm]]
    band_out = [[0.0, 0.0], [w, 0.0], [w, band_h], [0.0, band_h]]
    cuff_out = [[0.0, 0.0], [cuff_w, 0.0], [cuff_w, cuff_h], [0.0, cuff_h]]
    pkt_out = [[0.0, 0.0], [pk_w, 0.0], [pk_w, _r1(pk_h * 0.39)], [_r1(pk_w - pk_top_in), pk_h], [pk_top_in, pk_h], [0.0, _r1(pk_h * 0.39)]]

    return {
        "name": "Pullover_Hoodie", "mesh_resolution_mm": 18.0,
        "panels": [
            {"id": "Front", "outline_mm": front_out, "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "TORSO_FRONT", "clearance_mm": 8.0, "layer_order": 2,
             "internal_lines": [{"name": "pocket_top", "points_mm": [[_r1(pk_x0 + pk_top_in), _r1(22.0 + pk_h)], [_r1(pk_x1 - pk_top_in), _r1(22.0 + pk_h)]]},
                                {"name": "pocket_bottom", "points_mm": [[pk_x0, 22.0], [pk_x1, 22.0]]}]},
            {"id": "Back", "outline_mm": back_out, "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "TORSO_BACK", "clearance_mm": 8.0, "layer_order": 2},
            {"id": "Hood_A", "outline_mm": copy.deepcopy(hood_out), "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "HOOD_L", "clearance_mm": 9.0, "layer_order": 2},
            {"id": "Hood_B", "outline_mm": copy.deepcopy(hood_out), "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "HOOD_R", "clearance_mm": 9.0, "layer_order": 2},
            {"id": "Sleeve_A", "outline_mm": copy.deepcopy(slv_out), "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "ARM_L", "clearance_mm": 8.0, "layer_order": 2},
            {"id": "Sleeve_B", "outline_mm": copy.deepcopy(slv_out), "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "ARM_R", "clearance_mm": 8.0, "layer_order": 2},
            {"id": "Front_Band", "outline_mm": copy.deepcopy(band_out), "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
             "elastic_shrink": 0.88, "placement": "WAIST_FRONT", "height_frac": band_hf, "clearance_mm": 7.0, "layer_order": 2},
            {"id": "Back_Band", "outline_mm": copy.deepcopy(band_out), "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
             "elastic_shrink": 0.88, "placement": "WAIST_BACK", "height_frac": band_hf, "clearance_mm": 7.0, "layer_order": 2},
            {"id": "Cuff_A", "outline_mm": copy.deepcopy(cuff_out), "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
             "elastic_shrink": 0.84, "placement": "CUFF_L", "clearance_mm": 6.0, "layer_order": 2},
            {"id": "Cuff_B", "outline_mm": copy.deepcopy(cuff_out), "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
             "elastic_shrink": 0.84, "placement": "CUFF_R", "clearance_mm": 6.0, "layer_order": 2},
            {"id": "Kangaroo_Pocket", "outline_mm": pkt_out, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
             "placement": "POCKET_FRONT", "clearance_mm": 12.0, "layer_order": 3, "puckering": 0.25},
        ],
        "seams": [
            {"id": "side_l", "panel_a": "Front", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [8, 0], "reversed": True, "puckering": 0.15},
            {"id": "side_r", "panel_a": "Front", "edge_a": [8, 0], "panel_b": "Back", "edge_b": [1, 2], "reversed": True, "puckering": 0.15},
            {"id": "shoulder_l", "panel_a": "Front", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [6, 7], "reversed": True},
            {"id": "shoulder_r", "panel_a": "Front", "edge_a": [6, 7], "panel_b": "Back", "edge_b": [3, 4], "reversed": True},
            {"id": "hood_center", "panel_a": "Hood_A", "edge_a": [2, 5], "panel_b": "Hood_B", "edge_b": [2, 5], "puckering": 0.12},
            {"id": "hood_neck_bl", "panel_a": "Hood_A", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [5, 6], "reversed": True},
            {"id": "hood_neck_br", "panel_a": "Hood_B", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [4, 5], "reversed": False},
            {"id": "hood_neck_fl", "panel_a": "Hood_A", "edge_a": [0, 1], "panel_b": "Front", "edge_b": [4, 5], "reversed": True},
            {"id": "hood_neck_fr", "panel_a": "Hood_B", "edge_a": [0, 1], "panel_b": "Front", "edge_b": [5, 6], "reversed": False},
            {"id": "sleeve_a_tube", "panel_a": "Sleeve_A", "edge_a": [1, 2], "panel_b": "Sleeve_A", "edge_b": [4, 0], "reversed": True},
            {"id": "sleeve_b_tube", "panel_a": "Sleeve_B", "edge_a": [1, 2], "panel_b": "Sleeve_B", "edge_b": [4, 0], "reversed": True},
            {"id": "armhole_a_f", "panel_a": "Sleeve_A", "edge_a": [2, 3], "panel_b": "Front", "edge_b": [2, 3], "puckering": 0.15},
            {"id": "armhole_a_b", "panel_a": "Sleeve_A", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [7, 8], "puckering": 0.15},
            {"id": "armhole_b_f", "panel_a": "Sleeve_B", "edge_a": [2, 3], "panel_b": "Front", "edge_b": [7, 8], "reversed": True, "puckering": 0.15},
            {"id": "armhole_b_b", "panel_a": "Sleeve_B", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [2, 3], "reversed": True, "puckering": 0.15},
            {"id": "front_band_top", "panel_a": "Front_Band", "edge_a": [2, 3], "panel_b": "Front", "edge_b": [0, 1], "reversed": True, "puckering": 0.35},
            {"id": "back_band_top", "panel_a": "Back_Band", "edge_a": [2, 3], "panel_b": "Back", "edge_b": [0, 1], "reversed": True, "puckering": 0.35},
            {"id": "band_side_l", "panel_a": "Front_Band", "edge_a": [1, 2], "panel_b": "Back_Band", "edge_b": [3, 0], "reversed": True},
            {"id": "band_side_r", "panel_a": "Front_Band", "edge_a": [3, 0], "panel_b": "Back_Band", "edge_b": [1, 2], "reversed": True},
            {"id": "cuff_a_join", "panel_a": "Cuff_A", "edge_a": [2, 3], "panel_b": "Sleeve_A", "edge_b": [0, 1], "reversed": True, "puckering": 0.3},
            {"id": "cuff_b_join", "panel_a": "Cuff_B", "edge_a": [2, 3], "panel_b": "Sleeve_B", "edge_b": [0, 1], "reversed": True, "puckering": 0.3},
            {"id": "cuff_a_tube", "panel_a": "Cuff_A", "edge_a": [1, 2], "panel_b": "Cuff_A", "edge_b": [3, 0], "reversed": True},
            {"id": "cuff_b_tube", "panel_a": "Cuff_B", "edge_a": [1, 2], "panel_b": "Cuff_B", "edge_b": [3, 0], "reversed": True},
            {"id": "pocket_top_seam", "panel_a": "Kangaroo_Pocket", "edge_a": [3, 4], "panel_b": "Front", "internal_line_b": "pocket_top", "reversed": True, "puckering": 0.25},
            {"id": "pocket_bot_seam", "panel_a": "Kangaroo_Pocket", "edge_a": [0, 1], "panel_b": "Front", "internal_line_b": "pocket_bottom", "puckering": 0.2},
        ],
    }


def _build_tailored_jacket(m):
    """Body-graded 6-panel tailored jacket with notched lapels, roll-line folds, front overlap, darts, collar & canvas."""
    wool, lapel = [0.24, 0.26, 0.32, 1.0], [0.18, 0.20, 0.25, 1.0]
    w_back = _r1(max(370.0, 0.5 * m["chest_circ_mm"] + 45.0))
    w_waist = _r1(min(w_back - 12.0, max(320.0, 0.5 * m["waist_circ_mm"] + 42.0)))
    supp = _r1(max(8.0, min(28.0, 0.5 * (w_back - w_waist))))
    tot_h = _r1(max(480.0, m["back_len_mm"] + 35.0))
    waist_y = _r1(tot_h * 0.34)
    side_y = _r1(tot_h * 0.56)
    arm_y = _r1(tot_h * 0.90)
    arm_in = _r1(w_back * 0.115)
    neck_w = _r1(_clamp(m["neck_circ_mm"] * 0.44, 130.0, w_back * 0.44))
    b_nl, b_nr = _r1(0.5 * (w_back - neck_w)), _r1(0.5 * (w_back + neck_w))
    sh_dx = _r1(b_nl - arm_in)
    sh_dy = _r1(tot_h - arm_y)

    # Front_L & Front_R: half-back width + 28 mm center overlap + notched lapel above break_y.
    overlap = 28.0
    w_f_base = _r1(0.5 * w_back)
    w_f = _r1(w_f_base + overlap)
    break_y = _r1(tot_h * 0.54)
    gorge_y = _r1(tot_h * 0.875)
    lapel_w = _r1(_clamp(w_f_base * 0.28, 48.0, 74.0))
    notch_y = _r1(gorge_y - 0.10 * lapel_w)
    # Front neck gorge sits inward from shoulder by sh_dx; collar attaches along gorge -> neck top.
    fl_sh_x = _r1(w_f - arm_in)
    fl_nk_x = _r1(fl_sh_x - sh_dx)
    roll_x0, roll_x1, roll_y1 = _r1(overlap * 0.85), _r1(fl_nk_x - 6.0), _r1(tot_h - 14.0)
    roll_gorge_x = roll_x0 + (roll_x1 - roll_x0) * (gorge_y - break_y) / max(roll_y1 - break_y, 1.0)
    fl_gorge_x = _r1(max(0.0, roll_gorge_x - 0.45 * lapel_w))
    fl_peak_x = _r1(max(-12.0, min(fl_gorge_x - 12.0, roll_gorge_x - lapel_w)))
    front_neck_len = _r1(math.hypot(fl_nk_x - fl_gorge_x, tot_h - gorge_y))

    # Back outline (10 verts CCW), Front_L (9 verts CCW), Front_R (9 verts CCW mirror).
    back_out = [
        [0.0, 0.0], [w_back, 0.0], [_r1(w_back - supp), waist_y], [w_back, side_y],
        [_r1(w_back - arm_in), arm_y], [b_nr, tot_h], [b_nl, tot_h],
        [arm_in, arm_y], [0.0, side_y], [supp, waist_y],
    ]
    fl_out = [
        [0.0, 0.0], [w_f, 0.0], [_r1(w_f - supp), waist_y], [w_f, side_y],
        [fl_sh_x, arm_y], [fl_nk_x, tot_h], [fl_gorge_x, gorge_y], [fl_peak_x, notch_y], [0.0, break_y],
    ]
    fr_out = [
        [0.0, 0.0], [w_f, 0.0], [w_f, break_y], [_r1(w_f - fl_peak_x), notch_y],
        [_r1(w_f - fl_gorge_x), gorge_y], [_r1(w_f - fl_nk_x), tot_h],
        [arm_in, arm_y], [0.0, side_y], [supp, waist_y],
    ]

    # Sleeve graded to full arm length & bicep/wrist, matched to armhole arc!
    arm_arc = math.hypot(arm_in, arm_y - side_y)
    slv_len = _r1(max(440.0, m["arm_len_mm"]))
    cuff_w = _r1(max(200.0, m["wrist_circ_mm"] + 45.0))
    cap_h = _r1(_clamp(arm_arc * 0.54, 85.0, 145.0))
    bicep_half = 0.5 * (m["bicep_circ_mm"] + 45.0)
    cap_half = _r1(min(bicep_half * 1.18, max(bicep_half * 0.92, math.sqrt(max(100.0, arm_arc * arm_arc - cap_h * cap_h)))))
    if math.hypot(cap_half, cap_h) < arm_arc * 0.97 and arm_arc > cap_half:
        cap_h = _r1(min(slv_len * 0.42, math.sqrt(max(85.0 * 85.0, arm_arc * arm_arc - cap_half * cap_half))))
    slv_x0, slv_x1 = _r1(0.5 * cuff_w - cap_half), _r1(0.5 * cuff_w + cap_half)
    slv_y_arm = _r1(slv_len - cap_h)
    slv_out = [[0.0, 0.0], [cuff_w, 0.0], [slv_x1, slv_y_arm], [_r1(0.5 * cuff_w), slv_len], [slv_x0, slv_y_arm]]

    # Shaped wrap-around 2-part collar (stand + folded leaf crease) sewn around Back neck AND both front gorges!
    col_x1 = front_neck_len
    col_x2 = _r1(front_neck_len + neck_w)
    col_tot = _r1(2.0 * front_neck_len + neck_w)
    col_h = _r1(_clamp(m["height_mm"] * 0.048, 68.0, 92.0))
    col_fold_y = _r1(col_h * 0.42)
    collar_out = [
        [0.0, 0.0], [col_x1, 0.0], [col_x2, 0.0], [col_tot, 0.0],
        [_r1(col_tot + 14.0), col_h], [_r1(0.5 * col_tot), _r1(col_h + 6.0)], [-14.0, col_h],
    ]

    # Front panel angular placement: place L/R halves centered near +/-40 deg so side seams sit right next to Back.
    fl_deg, fr_deg = 40.0, -40.0
    dart_w_depth = _r1(max(waist_y, tot_h * 0.30))
    dart_tot_depth = _r1(tot_h * 0.50)

    graph = {
        "name": "Tailored_Jacket", "mesh_resolution_mm": 18.0,
        "panels": [
            {"id": "Back", "outline_mm": back_out, "curve_smooth": 1,
             "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool,
             "placement": "TORSO_BACK", "layer_order": 3, "interlining": "TAILORED_CANVAS", "anchor_weight": 0.22},
            {"id": "Front_L", "outline_mm": fl_out, "curve_smooth": 1,
             "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool,
             "placement": "TORSO_FRONT", "around_deg": fl_deg, "layer_order": 3,
             "interlining": "TAILORED_CANVAS", "anchor_weight": 0.28,
             "internal_lines": [
                 {"name": "lapel_roll_l", "points_mm": [[_r1(overlap * 0.85), break_y], [_r1(fl_nk_x - 6.0), _r1(tot_h - 14.0)]]},
             ]},
            {"id": "Front_R", "outline_mm": fr_out, "curve_smooth": 1,
             "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool,
             "placement": "TORSO_FRONT", "around_deg": fr_deg, "layer_order": 3,
             "interlining": "TAILORED_CANVAS", "anchor_weight": 0.28,
             "internal_lines": [
                 {"name": "lapel_roll_r", "points_mm": [[_r1(w_f - overlap * 0.85), break_y], [_r1(w_f - fl_nk_x + 6.0), _r1(tot_h - 14.0)]]},
                 {"name": "button_placket_r", "points_mm": [[_r1(w_f - overlap), 0.0], [_r1(w_f - overlap), break_y]]},
             ]},
            {"id": "Sleeve_L", "outline_mm": copy.deepcopy(slv_out), "curve_smooth": 1,
             "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool,
             "placement": "ARM_L", "layer_order": 3},
            {"id": "Sleeve_R", "outline_mm": copy.deepcopy(slv_out), "curve_smooth": 1,
             "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool,
             "placement": "ARM_R", "layer_order": 3},
            {"id": "Collar", "outline_mm": collar_out, "curve_smooth": 1,
             "fabric_preset": "SATIN_WEAVE", "behavior": "LINEAR", "color": lapel,
             "placement": "COLLAR", "layer_order": 3, "interlining": "HEAVY_CANVAS_COLLAR", "anchor_weight": 0.45,
             "internal_lines": [
                 {"name": "collar_fold", "points_mm": [[2.0, col_fold_y], [_r1(0.5 * col_tot), col_fold_y], [_r1(col_tot - 2.0), col_fold_y]]},
             ]},
        ],
        "seams": [
            {"id": "front_buttons", "panel_a": "Front_L", "edge_a": [8, 0], "panel_b": "Front_R", "internal_line_b": "button_placket_r", "reversed": True, "seam_kind": "BUTTONS", "button_count": 3},
            {"id": "side_l", "panel_a": "Front_L", "edge_a": [1, 3], "panel_b": "Back", "edge_b": [8, 0], "reversed": True},
            {"id": "side_r", "panel_a": "Front_R", "edge_a": [7, 0], "panel_b": "Back", "edge_b": [1, 3], "reversed": True},
            {"id": "shoulder_l", "panel_a": "Front_L", "edge_a": [4, 5], "panel_b": "Back", "edge_b": [6, 7], "reversed": True},
            {"id": "shoulder_r", "panel_a": "Front_R", "edge_a": [5, 6], "panel_b": "Back", "edge_b": [4, 5], "reversed": True},
            {"id": "collar_back", "panel_a": "Collar", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [5, 6], "reversed": True},
            {"id": "collar_front_l", "panel_a": "Collar", "edge_a": [0, 1], "panel_b": "Front_L", "edge_b": [5, 6], "reversed": True},
            {"id": "collar_front_r", "panel_a": "Collar", "edge_a": [2, 3], "panel_b": "Front_R", "edge_b": [4, 5], "reversed": True},
            {"id": "sleeve_l_tube", "panel_a": "Sleeve_L", "edge_a": [1, 2], "panel_b": "Sleeve_L", "edge_b": [4, 0], "reversed": True},
            {"id": "sleeve_r_tube", "panel_a": "Sleeve_R", "edge_a": [1, 2], "panel_b": "Sleeve_R", "edge_b": [4, 0], "reversed": True},
            {"id": "armhole_l_f", "panel_a": "Sleeve_L", "edge_a": [2, 3], "panel_b": "Front_L", "edge_b": [3, 4], "reversed": False},
            {"id": "armhole_l_b", "panel_a": "Sleeve_L", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [7, 8], "reversed": False},
            {"id": "armhole_r_f", "panel_a": "Sleeve_R", "edge_a": [2, 3], "panel_b": "Front_R", "edge_b": [6, 7], "reversed": True},
            {"id": "armhole_r_b", "panel_a": "Sleeve_R", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [3, 4], "reversed": True},
            {"id": "lapel_fold_l", "panel_a": "Front_L", "internal_line_a": "lapel_roll_l", "panel_b": "Front_L", "internal_line_b": "lapel_roll_l", "seam_kind": "FOLD", "fold_angle_deg": 152.0, "fold_stiffness_mult": 16.0},
            {"id": "lapel_fold_r", "panel_a": "Front_R", "internal_line_a": "lapel_roll_r", "panel_b": "Front_R", "internal_line_b": "lapel_roll_r", "seam_kind": "FOLD", "fold_angle_deg": 152.0, "fold_stiffness_mult": 16.0},
            {"id": "collar_crease", "panel_a": "Collar", "internal_line_a": "collar_fold", "panel_b": "Collar", "internal_line_b": "collar_fold", "seam_kind": "FOLD", "fold_angle_deg": 148.0, "fold_stiffness_mult": 18.0},
        ],
    }
    # Real fabric-removing geometric waist-shaping darts (not passive FOLD creases!).
    dart_specs = (
        {"panel_id": "Front_L", "edge_index": 0, "t_along": 0.58, "dart_type": "CONTOUR", "hem_width_mm": 10.0, "waist_width_mm": 22.0, "waist_depth_mm": dart_w_depth, "total_depth_mm": dart_tot_depth, "seam_id": "dart_front_l"},
        {"panel_id": "Front_R", "edge_index": 0, "t_along": 0.42, "dart_type": "CONTOUR", "hem_width_mm": 10.0, "waist_width_mm": 22.0, "waist_depth_mm": dart_w_depth, "total_depth_mm": dart_tot_depth, "seam_id": "dart_front_r"},
        {"panel_id": "Back", "edge_index": 0, "t_along": 0.30, "dart_type": "CONTOUR", "hem_width_mm": 10.0, "waist_width_mm": 20.0, "waist_depth_mm": dart_w_depth, "total_depth_mm": dart_tot_depth, "seam_id": "dart_back_l"},
        {"panel_id": "Back", "edge_index": 0, "t_along": 0.70, "dart_type": "CONTOUR", "hem_width_mm": 10.0, "waist_width_mm": 20.0, "waist_depth_mm": dart_w_depth, "total_depth_mm": dart_tot_depth, "seam_id": "dart_back_r"},
    )
    return cut_panel_darts(graph, dart_specs)[0]


def _build_pleated_dress(m):
    col = [0.76, 0.70, 0.80, 1.0]
    w_waist = _r1(max(320.0, 0.5 * m["waist_circ_mm"] + 25.0))
    w_chest = _r1(max(w_waist + 10.0, 0.5 * m["chest_circ_mm"] + 25.0))
    ch_over = _r1(0.5 * (w_chest - w_waist))
    bod_h = _r1(max(340.0, m["torso_waist_len_mm"] + 20.0))
    arm_y = _r1(bod_h * 0.62)
    sh_y = _r1(bod_h * 0.945)
    sh_in = _r1(w_waist * 0.105)
    nk_half = _r1(_clamp(m["neck_circ_mm"] * 0.24, 65.0, w_waist * 0.28))
    mid = _r1(0.5 * w_waist)
    sk_h = _r1(max(360.0, m["height_mm"] * 0.27))
    flare = _r1(max(75.0, w_waist * 0.24))
    bod_hf = round(_clamp(m["waist_frac"], 0.48, 0.62), 3)
    sk_hf = round(_clamp(m["waist_frac"] - sk_h / max(m["height_mm"], 500.0), 0.18, 0.38), 3)

    bf_out = [
        [0.0, 0.0], [w_waist, 0.0], [_r1(w_waist + ch_over), arm_y], [_r1(w_waist - sh_in), sh_y],
        [_r1(mid + nk_half), bod_h], [mid, _r1(bod_h - 45.0)], [_r1(mid - nk_half), bod_h],
        [sh_in, sh_y], [-ch_over, arm_y],
    ]
    bb_out = [
        [0.0, 0.0], [w_waist, 0.0], [_r1(w_waist + ch_over), arm_y], [_r1(w_waist - sh_in), sh_y],
        [_r1(mid + nk_half), bod_h], [_r1(mid - nk_half), bod_h],
        [sh_in, sh_y], [-ch_over, arm_y],
    ]
    sk_out = [[-flare, 0.0], [_r1(w_waist + flare), 0.0], [w_waist, sk_h], [0.0, sk_h]]
    p_x1, p_x2, p_x3 = _r1(w_waist * 0.25), mid, _r1(w_waist * 0.75)
    b_x1, b_x3 = _r1(p_x1 - flare * 0.44), _r1(p_x3 + flare * 0.44)
    sk_il_f = [
        {"name": "pleat_f1", "points_mm": [[p_x1, _r1(sk_h - 15.0)], [b_x1, 20.0]]},
        {"name": "pleat_f2", "points_mm": [[p_x2, _r1(sk_h - 15.0)], [p_x2, 20.0]]},
        {"name": "pleat_f3", "points_mm": [[p_x3, _r1(sk_h - 15.0)], [b_x3, 20.0]]},
    ]
    sk_il_b = [
        {"name": "pleat_b1", "points_mm": [[p_x1, _r1(sk_h - 15.0)], [b_x1, 20.0]]},
        {"name": "pleat_b2", "points_mm": [[p_x2, _r1(sk_h - 15.0)], [p_x2, 20.0]]},
        {"name": "pleat_b3", "points_mm": [[p_x3, _r1(sk_h - 15.0)], [b_x3, 20.0]]},
    ]
    return {
        "name": "Pleated_Dress", "mesh_resolution_mm": 20.0,
        "panels": [
            {"id": "Bodice_Front", "outline_mm": bf_out, "fabric_preset": "COTTON_POPLIN", "behavior": "LINEAR", "color": col, "placement": "TORSO_FRONT", "height_frac": bod_hf, "layer_order": 2},
            {"id": "Bodice_Back", "outline_mm": bb_out, "fabric_preset": "COTTON_POPLIN", "behavior": "LINEAR", "color": col, "placement": "TORSO_BACK", "height_frac": bod_hf, "layer_order": 2},
            {"id": "Skirt_Front", "outline_mm": copy.deepcopy(sk_out), "fabric_preset": "PLEATED_POLY_TWILL", "behavior": "NON_LINEAR", "color": col, "placement": "WAIST_FRONT", "height_frac": sk_hf, "layer_order": 2, "internal_lines": sk_il_f},
            {"id": "Skirt_Back", "outline_mm": copy.deepcopy(sk_out), "fabric_preset": "PLEATED_POLY_TWILL", "behavior": "NON_LINEAR", "color": col, "placement": "WAIST_BACK", "height_frac": sk_hf, "layer_order": 2, "internal_lines": sk_il_b},
        ],
        "seams": [
            {"id": "side_zip", "panel_a": "Bodice_Front", "edge_a": [1, 2], "panel_b": "Bodice_Back", "edge_b": [7, 0], "reversed": True, "seam_kind": "ZIPPER", "zipper_open": 0.25},
            {"id": "side_r", "panel_a": "Bodice_Front", "edge_a": [8, 0], "panel_b": "Bodice_Back", "edge_b": [1, 2], "reversed": True},
            {"id": "shoulder_l", "panel_a": "Bodice_Front", "edge_a": [3, 4], "panel_b": "Bodice_Back", "edge_b": [5, 6], "reversed": True},
            {"id": "shoulder_r", "panel_a": "Bodice_Front", "edge_a": [6, 7], "panel_b": "Bodice_Back", "edge_b": [3, 4], "reversed": True},
            {"id": "waist_f", "panel_a": "Skirt_Front", "edge_a": [2, 3], "panel_b": "Bodice_Front", "edge_b": [0, 1], "reversed": True, "puckering": 0.4},
            {"id": "waist_b", "panel_a": "Skirt_Back", "edge_a": [2, 3], "panel_b": "Bodice_Back", "edge_b": [0, 1], "reversed": True, "puckering": 0.4},
            {"id": "skirt_side_l", "panel_a": "Skirt_Front", "edge_a": [1, 2], "panel_b": "Skirt_Back", "edge_b": [3, 0], "reversed": True},
            {"id": "skirt_side_r", "panel_a": "Skirt_Front", "edge_a": [3, 0], "panel_b": "Skirt_Back", "edge_b": [1, 2], "reversed": True},
            {"id": "fold_f1", "panel_a": "Skirt_Front", "internal_line_a": "pleat_f1", "panel_b": "Skirt_Front", "internal_line_b": "pleat_f1", "seam_kind": "FOLD", "fold_angle_deg": 115.0, "fold_stiffness_mult": 10.0},
            {"id": "fold_f2", "panel_a": "Skirt_Front", "internal_line_a": "pleat_f2", "panel_b": "Skirt_Front", "internal_line_b": "pleat_f2", "seam_kind": "FOLD", "fold_angle_deg": 115.0, "fold_stiffness_mult": 10.0},
            {"id": "fold_f3", "panel_a": "Skirt_Front", "internal_line_a": "pleat_f3", "panel_b": "Skirt_Front", "internal_line_b": "pleat_f3", "seam_kind": "FOLD", "fold_angle_deg": 115.0, "fold_stiffness_mult": 10.0},
            {"id": "fold_b1", "panel_a": "Skirt_Back", "internal_line_a": "pleat_b1", "panel_b": "Skirt_Back", "internal_line_b": "pleat_b1", "seam_kind": "FOLD", "fold_angle_deg": 115.0, "fold_stiffness_mult": 10.0},
            {"id": "fold_b2", "panel_a": "Skirt_Back", "internal_line_a": "pleat_b2", "panel_b": "Skirt_Back", "internal_line_b": "pleat_b2", "seam_kind": "FOLD", "fold_angle_deg": 115.0, "fold_stiffness_mult": 10.0},
            {"id": "fold_b3", "panel_a": "Skirt_Back", "internal_line_a": "pleat_b3", "panel_b": "Skirt_Back", "internal_line_b": "pleat_b3", "seam_kind": "FOLD", "fold_angle_deg": 115.0, "fold_stiffness_mult": 10.0},
        ],
    }


def _build_cargo_pants(m):
    olive, pkt = [0.28, 0.33, 0.24, 1.0], [0.24, 0.29, 0.20, 1.0]
    wb_h = _r1(max(50.0, m["height_mm"] * 0.036))
    w_half = _r1(max(340.0, 0.5 * m["waist_circ_mm"] + 38.0))
    w_quarter = _r1(0.5 * w_half)
    # Each leg top edge spans 2 * w_quarter (exact 0 mm mismatch with Waist_Front + Waist_Back!).
    thigh_w = _r1(max(w_half + 40.0, m["thigh_circ_mm"] + 45.0))
    ankle_w = _r1(max(260.0, min(thigh_w - 40.0, m["ankle_circ_mm"] + 50.0)))
    leg_h = _r1(max(620.0, m["leg_outseam_mm"] - wb_h))
    inseam_h = _r1(_clamp(m["leg_inseam_mm"] - 28.0, leg_h * 0.60, leg_h * 0.76))

    mid_x = _r1(0.5 * thigh_w)
    ax0, ax1 = _r1(mid_x - 0.5 * ankle_w), _r1(mid_x + 0.5 * ankle_w)
    tx0, tx1 = _r1(mid_x - w_quarter), _r1(mid_x + w_quarter)
    pk_w = _r1(_clamp(thigh_w * 0.28, 125.0, 175.0))
    pk_h = _r1(_clamp(leg_h * 0.19, 135.0, 185.0))
    pk_x0, pk_x1 = _r1(mid_x - 0.5 * pk_w), _r1(mid_x + 0.5 * pk_w)
    pk_y0, pk_y1 = _r1(leg_h * 0.48), _r1(leg_h * 0.48 + pk_h)

    wb_hf = round(_clamp(m["waist_frac"] - 0.015, 0.48, 0.64), 3)
    leg_hf = round(_clamp(wb_hf - leg_h / max(m["height_mm"], 500.0), 0.02, 0.14), 3)
    pkt_hf = round(_clamp(leg_hf + pk_y0 / max(m["height_mm"], 500.0), 0.22, 0.42), 3)

    leg_out = [[ax0, 0.0], [ax1, 0.0], [thigh_w, inseam_h], [tx1, leg_h], [mid_x, leg_h], [tx0, leg_h], [0.0, inseam_h]]
    leg_il = [
        {"name": "pkt_bot", "points_mm": [[pk_x0, pk_y0], [pk_x1, pk_y0]]},
        {"name": "pkt_l", "points_mm": [[pk_x0, pk_y0], [pk_x0, pk_y1]]},
        {"name": "pkt_r", "points_mm": [[pk_x1, pk_y0], [pk_x1, pk_y1]]},
    ]
    wb_out = [[0.0, 0.0], [w_quarter, 0.0], [w_half, 0.0], [w_half, wb_h], [0.0, wb_h]]
    pkt_out = [[0.0, 0.0], [pk_w, 0.0], [pk_w, pk_h], [0.0, pk_h]]
    return {
        "name": "Cargo_Trousers", "mesh_resolution_mm": 22.0,
        "panels": [
            {"id": "Leg_L", "outline_mm": copy.deepcopy(leg_out), "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "LEG_L", "height_frac": leg_hf, "layer_order": 2, "internal_lines": copy.deepcopy(leg_il)},
            {"id": "Leg_R", "outline_mm": copy.deepcopy(leg_out), "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "LEG_R", "height_frac": leg_hf, "layer_order": 2, "internal_lines": copy.deepcopy(leg_il)},
            {"id": "Waist_Front", "outline_mm": copy.deepcopy(wb_out), "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "WAIST_FRONT", "height_frac": wb_hf, "layer_order": 2, "interlining": "MEDIUM_WOVEN", "anchor_weight": 0.45},
            {"id": "Waist_Back", "outline_mm": copy.deepcopy(wb_out), "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "WAIST_BACK", "height_frac": wb_hf, "layer_order": 2, "interlining": "MEDIUM_WOVEN", "anchor_weight": 0.45},
            {"id": "Pocket_L", "outline_mm": copy.deepcopy(pkt_out), "fabric_preset": "TECHNICAL_NYLON", "behavior": "LINEAR", "color": pkt, "placement": "POCKET_LEG_L", "height_frac": pkt_hf, "clearance_mm": 12.0, "layer_order": 3},
            {"id": "Pocket_R", "outline_mm": copy.deepcopy(pkt_out), "fabric_preset": "TECHNICAL_NYLON", "behavior": "LINEAR", "color": pkt, "placement": "POCKET_LEG_R", "height_frac": pkt_hf, "clearance_mm": 12.0, "layer_order": 3},
        ],
        "seams": [
            {"id": "leg_l_inseam", "panel_a": "Leg_L", "edge_a": [1, 2], "panel_b": "Leg_L", "edge_b": [6, 0], "reversed": True},
            {"id": "leg_r_inseam", "panel_a": "Leg_R", "edge_a": [1, 2], "panel_b": "Leg_R", "edge_b": [6, 0], "reversed": True},
            {"id": "crotch_front", "panel_a": "Leg_L", "edge_a": [5, 6], "panel_b": "Leg_R", "edge_b": [5, 6], "reversed": False},
            {"id": "crotch_back", "panel_a": "Leg_L", "edge_a": [2, 3], "panel_b": "Leg_R", "edge_b": [2, 3], "reversed": False},
            {"id": "waist_side_l", "panel_a": "Waist_Front", "edge_a": [2, 3], "panel_b": "Waist_Back", "edge_b": [4, 0], "reversed": True},
            {"id": "waist_side_r", "panel_a": "Waist_Front", "edge_a": [4, 0], "panel_b": "Waist_Back", "edge_b": [2, 3], "reversed": True},
            {"id": "waist_lf", "panel_a": "Waist_Front", "edge_a": [1, 2], "panel_b": "Leg_L", "edge_b": [4, 5], "reversed": True},
            {"id": "waist_rf", "panel_a": "Waist_Front", "edge_a": [0, 1], "panel_b": "Leg_R", "edge_b": [4, 5], "reversed": False},
            {"id": "waist_lb", "panel_a": "Waist_Back", "edge_a": [0, 1], "panel_b": "Leg_L", "edge_b": [3, 4], "reversed": True},
            {"id": "waist_rb", "panel_a": "Waist_Back", "edge_a": [1, 2], "panel_b": "Leg_R", "edge_b": [3, 4], "reversed": False},
            {"id": "pkt_l_bot", "panel_a": "Pocket_L", "edge_a": [0, 1], "panel_b": "Leg_L", "internal_line_b": "pkt_bot"},
            {"id": "pkt_l_left", "panel_a": "Pocket_L", "edge_a": [3, 0], "panel_b": "Leg_L", "internal_line_b": "pkt_l", "reversed": True},
            {"id": "pkt_l_right", "panel_a": "Pocket_L", "edge_a": [1, 2], "panel_b": "Leg_L", "internal_line_b": "pkt_r"},
            {"id": "pkt_r_bot", "panel_a": "Pocket_R", "edge_a": [0, 1], "panel_b": "Leg_R", "internal_line_b": "pkt_bot"},
            {"id": "pkt_r_left", "panel_a": "Pocket_R", "edge_a": [3, 0], "panel_b": "Leg_R", "internal_line_b": "pkt_l", "reversed": True},
            {"id": "pkt_r_right", "panel_a": "Pocket_R", "edge_a": [1, 2], "panel_b": "Leg_R", "internal_line_b": "pkt_r"},
        ],
    }


def build_graded_template_graph(template="PULLOVER_HOODIE", body_frame=None, *, size_preset="AVATAR_FIT"):
    """Build a Pattern Graph template graded to ``body_frame`` + optional S/M/L ``size_preset``."""
    key = str(template or "PULLOVER_HOODIE").strip().upper()
    m = apply_size_grade_to_measurements(extract_body_measurements_mm(body_frame), size_preset)
    if key == "PULLOVER_HOODIE": return _build_hoodie(m)
    if key == "TAILORED_JACKET": return _build_tailored_jacket(m)
    if key == "PLEATED_DRESS": return _build_pleated_dress(m)
    if key == "CARGO_PANTS": return _build_cargo_pants(m)
    if key in ("KIMONO_JACKET", "KIMONO_SLEEVE"): return build_kimono_jacket_graph(m)
    raise ValueError("Unknown pattern template %r (valid: %s, KIMONO_JACKET)" % (template, ", ".join(PATTERN_TEMPLATES)))
