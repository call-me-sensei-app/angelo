# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Starter multi-panel 2D Pattern Graph templates, graph validation & inspection (NO_NUMPY_OK)."""

import copy
import math

from .cloth_fabric_kes import resolve_directional_fabric
from .garment_pattern_graph_spec import PATTERN_TEMPLATES  # noqa: F401


def edge_length_mm(p0, p1):
    return math.hypot(float(p1[0]) - float(p0[0]), float(p1[1]) - float(p0[1]))


def polygon_edge_lengths_mm(outline_mm):
    """Return millimeter length of each closed boundary edge ``i -> (i+1)%N``."""
    n = len(outline_mm)
    return [round(edge_length_mm(outline_mm[i], outline_mm[(i + 1) % n]), 1) for i in range(n)]


def polygon_area_cm2(outline_mm):
    """Return positive 2D pattern panel area in square centimeters."""
    n = len(outline_mm)
    if n < 3:
        return 0.0
    acc = sum(
        float(outline_mm[i][0]) * float(outline_mm[(i + 1) % n][1])
        - float(outline_mm[(i + 1) % n][0]) * float(outline_mm[i][1])
        for i in range(n)
    )
    return round(abs(0.5 * acc) * 0.01, 2)


def _chain_arc_len_mm(outline_mm, edge_range):
    n = len(outline_mm)
    i0, i1 = int(edge_range[0]), int(edge_range[1])
    if i0 < 0 or i0 >= n or i1 < 0 or i1 >= n:
        return -1.0
    if i0 == i1:
        return edge_length_mm(outline_mm[i0], outline_mm[(i0 + 1) % n])
    total, cur = 0.0, i0
    for _ in range(n):
        nxt = (cur + 1) % n
        total += edge_length_mm(outline_mm[cur], outline_mm[nxt])
        cur = nxt
        if cur == i1:
            break
    return total


def _signed_area_mm2(outline_mm):
    n = len(outline_mm)
    if n < 3:
        return 0.0
    return 0.5 * sum(
        float(outline_mm[i][0]) * float(outline_mm[(i + 1) % n][1])
        - float(outline_mm[(i + 1) % n][0]) * float(outline_mm[i][1])
        for i in range(n)
    )


def _extract_edge_points_mm(outline_mm, er):
    n = len(outline_mm)
    i0, i1 = int(er[0]) % n, int(er[1]) % n
    if i0 == i1:
        return [tuple(float(c) for c in outline_mm[i0]), tuple(float(c) for c in outline_mm[(i0 + 1) % n])]
    pts = [tuple(float(c) for c in outline_mm[i0])]
    cur = i0
    for _ in range(n):
        cur = (cur + 1) % n
        pts.append(tuple(float(c) for c in outline_mm[cur]))
        if cur == i1:
            break
    return pts


def validate_pattern_graph_structure(graph, *, strict_winding=False, max_seam_residual_mm=None, max_notch_drift_mm=None,
                                     seam_warn_mm=5.0):
    """Pure-Python structural validation returning errors, warnings, structured issues, seam/notch audits & components."""
    from .cloth_pattern_checks import compare_stitch_lines, walk_stitch_line
    panels = list(graph.get("panels") or ())
    seams = list(graph.get("seams") or ())
    errors, warnings, issues, seam_audits = [], [], [], []
    by_id = {}
    for p in panels:
        pid = str(p.get("id") or "")
        if not pid:
            errors.append("Panel missing id")
            issues.append({"code": "MISSING_PANEL_ID", "severity": "error", "panel": "", "message": "Panel missing id", "fix": "Assign a unique id string to every panel"})
            continue
        if pid in by_id:
            errors.append("Duplicate panel id %r" % (pid,))
            issues.append({"code": "DUPLICATE_PANEL_ID", "severity": "error", "panel": pid, "message": f"Duplicate panel id {pid!r}", "fix": "Rename duplicate panels so every panel id is unique"})
        by_id[pid] = p
        out = p.get("outline_mm") or ()
        if len(out) < 3:
            errors.append("Panel %r outline requires at least 3 vertices" % (pid,))
            issues.append({"code": "DEGENERATE_PANEL", "severity": "error", "panel": pid, "message": f"Panel {pid!r} outline requires at least 3 vertices", "fix": "Add vertices to form a closed 2D outline"})
        elif polygon_area_cm2(out) < 1e-4:
            errors.append("Panel %r outline has zero area" % (pid,))
            issues.append({"code": "ZERO_AREA_PANEL", "severity": "error", "panel": pid, "message": f"Panel {pid!r} outline has zero area", "fix": "Separate collinear outline vertices to create positive panel area"})
        elif _signed_area_mm2(out) < 0.0:
            msg = "Panel %r outline is inverted (clockwise / negative signed area)" % (pid,)
            if strict_winding:
                errors.append(msg)
            else:
                warnings.append(msg)
            issues.append({
                "code": "INVERTED_PANEL_WINDING", "severity": "error" if strict_winding else "warn",
                "panel": pid, "message": msg, "fix": f"Reverse outline_mm vertex order on panel {pid!r} to counter-clockwise",
            })

    adj = {pid: set() for pid in by_id}
    seen_sids = set()
    for si, s in enumerate(seams):
        sid = str(s.get("id") or f"seam_{si}")
        if sid in seen_sids:
            warnings.append("Duplicate seam id %r" % (sid,))
        seen_sids.add(sid)
        pa, pb = str(s.get("panel_a") or ""), str(s.get("panel_b") or "")
        if pa not in by_id:
            errors.append("Seam %r references unknown panel_a %r (valid: %s)" % (sid, pa, sorted(by_id)))
            continue
        if pb not in by_id:
            errors.append("Seam %r references unknown panel_b %r (valid: %s)" % (sid, pb, sorted(by_id)))
            continue
        adj[pa].add(pb)
        adj[pb].add(pa)
        la = lb = None
        for side, pid, ekey, ikey in (("a", pa, "edge_a", "internal_line_a"), ("b", pb, "edge_b", "internal_line_b")):
            il_name = s.get(ikey)
            p_obj = by_id[pid]
            if il_name:
                lines = {str(il.get("name")): il.get("points_mm") or () for il in (p_obj.get("internal_lines") or ())}
                if il_name not in lines:
                    errors.append("Seam %r %s %r not found on panel %r (valid: %s)" % (sid, ikey, il_name, pid, sorted(lines)))
                else:
                    lpts = lines[il_name]
                    ln = sum(edge_length_mm(lpts[k], lpts[k + 1]) for k in range(len(lpts) - 1))
                    if side == "a":
                        la = ln
                    else:
                        lb = ln
            else:
                er = s.get(ekey)
                n_v = len(p_obj.get("outline_mm") or ())
                if not er or len(er) != 2:
                    errors.append("Seam %r missing %s or %s on panel %r" % (sid, ekey, ikey, pid))
                elif int(er[0]) < 0 or int(er[0]) >= n_v or int(er[1]) < 0 or int(er[1]) >= n_v:
                    errors.append("Seam %r %s=%r out of range [0, %d] on panel %r" % (sid, ekey, list(er), n_v - 1, pid))
                else:
                    ln = _chain_arc_len_mm(p_obj["outline_mm"], er)
                    if side == "a":
                        la = ln
                    else:
                        lb = ln
        if la is not None and lb is not None and min(la, lb) > 1.0:
            planned = float(s.get("planned_ba_ratio", 1.0))
            ratio = max(la, lb) / min(la, lb)
            diff_mm = abs(lb - la * planned)
            is_fold = str(s.get("seam_kind") or "STITCH").upper() == "FOLD"
            if not is_fold and ((abs(planned - 1.0) < 1e-4 and (ratio > 1.25 or diff_mm > float(seam_warn_mm))) or (abs(planned - 1.0) >= 1e-4 and diff_mm > float(seam_warn_mm))):
                msg = "Seam %r (%s->%s) length mismatch %.1f mm vs %.1f mm (delta %.1f mm, %.0f%%)" % (
                    sid, pa, pb, la, lb, diff_mm, (ratio - 1.0) * 100.0
                )
                warnings.append(msg)
                issues.append({
                    "code": "SEAM_LENGTH_MISMATCH", "severity": "warn", "seam": sid,
                    "panel_a": pa, "panel_b": pb, "length_a_mm": round(la, 3), "length_b_mm": round(lb, 3),
                    "delta_mm": round(diff_mm, 3), "message": msg,
                    "fix": f"Adjust edge_a/edge_b vertex lengths on seam {sid!r} or set planned_ba_ratio for intentional easing/gathering",
                })
            pts_a = _extract_edge_points_mm(by_id[pa]["outline_mm"], s["edge_a"]) if (not s.get("internal_line_a") and s.get("edge_a")) else None
            pts_b = _extract_edge_points_mm(by_id[pb]["outline_mm"], s["edge_b"]) if (not s.get("internal_line_b") and s.get("edge_b")) else None
            if pts_a and pts_b:
                try:
                    notches_a = tuple(s.get("notches_a") or ())
                    notches_b = tuple(s.get("notches_b") or ())
                    if s.get("reversed") is True:
                        n_eb = len(pts_b) - 1
                        pts_b = list(reversed(pts_b))
                        notches_b = tuple(sorted(n_eb - int(ni) for ni in notches_b))
                    wa = walk_stitch_line(pts_a, notches_a)
                    wb = walk_stitch_line(pts_b, notches_b)
                    cmp = compare_stitch_lines(wa, wb, ratio=planned)
                    cmp["seam_id"] = sid
                    seam_audits.append(cmp)
                    if max_seam_residual_mm is not None and abs(cmp["residual_mm"]) > float(max_seam_residual_mm):
                        msg = "Seam %r residual %.3f mm exceeds %.3f mm" % (sid, cmp["residual_mm"], float(max_seam_residual_mm))
                        errors.append(msg)
                        issues.append({"code": "SEAM_RESIDUAL_EXCEEDED", "severity": "error", "seam": sid, "message": msg, "fix": "Equalize stitch-line lengths before sewing"})
                    if max_notch_drift_mm is not None and cmp["max_abs_drift_mm"] > float(max_notch_drift_mm):
                        msg = "Seam %r notch drift %.3f mm exceeds %.3f mm" % (sid, cmp["max_abs_drift_mm"], float(max_notch_drift_mm))
                        errors.append(msg)
                        issues.append({"code": "NOTCH_DRIFT_EXCEEDED", "severity": "error", "seam": sid, "message": msg, "fix": "Re-space seam notches so intermediate intervals match"})
                except ValueError as exc:
                    errors.append("Seam %r notch/length audit failed: %s" % (sid, exc))

    visited, comps = set(), 0
    for pid in by_id:
        if pid not in visited:
            comps += 1
            stack = [pid]
            while stack:
                cur = stack.pop()
                if cur in visited:
                    continue
                visited.add(cur)
                stack.extend(adj[cur] - visited)
    unsewn = [pid for pid, nbrs in adj.items() if not nbrs and len(by_id) > 1]
    if unsewn:
        warnings.append("Unsewn panels with zero seams: %s" % ", ".join(unsewn))
    if comps > 1:
        warnings.append("Garment graph has %d disconnected panel assemblies" % comps)
    return {
        "valid": len(errors) == 0, "errors": errors, "warnings": warnings,
        "issues": issues, "connected_components": comps, "unsewn_panels": unsewn,
        "seam_audits": seam_audits,
    }


def build_template_graph(template="PULLOVER_HOODIE"):
    """Return a complete, topologically verified declarative 2D Pattern Graph for a starter template."""
    key = str(template or "PULLOVER_HOODIE").strip().upper()
    if key == "PULLOVER_HOODIE":
        sage, rib = [0.43, 0.58, 0.49, 1.0], [0.27, 0.39, 0.33, 1.0]
        return {
            "name": "Pullover_Hoodie", "mesh_resolution_mm": 18.0,
            "panels": [
                {"id": "Front", "outline_mm": [[0, 0], [470, 0], [470, 335], [420, 495], [325, 560], [235, 520], [145, 560], [50, 495], [0, 335]],
                 "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
                 "placement": "TORSO_FRONT", "clearance_mm": 8.0, "layer_order": 2,
                 "internal_lines": [{"name": "pocket_top", "points_mm": [[130, 195], [340, 195]]},
                                    {"name": "pocket_bottom", "points_mm": [[65, 22], [405, 22]]}]},
                {"id": "Back", "outline_mm": [[0, 0], [470, 0], [470, 335], [420, 495], [325, 565], [235, 558], [145, 565], [50, 495], [0, 335]],
                 "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
                 "placement": "TORSO_BACK", "clearance_mm": 8.0, "layer_order": 2},
                {"id": "Hood_A", "outline_mm": [[0, 0], [112, 0], [214, 0], [242, 205], [182, 355], [42, 350], [0, 205]],
                 "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
                 "placement": "HOOD_L", "clearance_mm": 9.0, "layer_order": 2},
                {"id": "Hood_B", "outline_mm": [[0, 0], [112, 0], [214, 0], [242, 205], [182, 355], [42, 350], [0, 205]],
                 "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
                 "placement": "HOOD_R", "clearance_mm": 9.0, "layer_order": 2},
                {"id": "Sleeve_A", "outline_mm": [[0, 0], [210, 0], [270, 350], [105, 435], [-60, 350]],
                 "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
                 "placement": "ARM_L", "clearance_mm": 8.0, "layer_order": 2},
                {"id": "Sleeve_B", "outline_mm": [[0, 0], [210, 0], [270, 350], [105, 435], [-60, 350]],
                 "curve_smooth": 1, "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
                 "placement": "ARM_R", "clearance_mm": 8.0, "layer_order": 2},
                {"id": "Front_Band", "outline_mm": [[0, 0], [470, 0], [470, 70], [0, 70]],
                 "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
                 "elastic_shrink": 0.88, "placement": "WAIST_FRONT", "height_frac": 0.49, "clearance_mm": 7.0, "layer_order": 2},
                {"id": "Back_Band", "outline_mm": [[0, 0], [470, 0], [470, 70], [0, 70]],
                 "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
                 "elastic_shrink": 0.88, "placement": "WAIST_BACK", "height_frac": 0.49, "clearance_mm": 7.0, "layer_order": 2},
                {"id": "Cuff_A", "outline_mm": [[0, 0], [210, 0], [210, 62], [0, 62]],
                 "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
                 "elastic_shrink": 0.84, "placement": "CUFF_L", "clearance_mm": 6.0, "layer_order": 2},
                {"id": "Cuff_B", "outline_mm": [[0, 0], [210, 0], [210, 62], [0, 62]],
                 "grain_angle_deg": 0.0, "fabric_preset": "RIB_KNIT", "behavior": "LINEAR", "color": rib,
                 "elastic_shrink": 0.84, "placement": "CUFF_R", "clearance_mm": 6.0, "layer_order": 2},
                {"id": "Kangaroo_Pocket", "outline_mm": [[0, 0], [340, 0], [340, 68], [275, 175], [65, 175], [0, 68]],
                 "grain_angle_deg": 0.0, "fabric_preset": "COTTON_FLEECE", "behavior": "NON_LINEAR", "color": sage,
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
    if key == "TAILORED_JACKET":
        wool, lapel = [0.24, 0.26, 0.32, 1.0], [0.18, 0.20, 0.25, 1.0]
        return {
            "name": "Tailored_Jacket", "mesh_resolution_mm": 20.0,
            "panels": [
                {"id": "Back", "outline_mm": [[0, 0], [450, 0], [450, 340], [400, 500], [315, 560], [135, 560], [50, 500], [0, 340]],
                 "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool, "placement": "TORSO_BACK", "layer_order": 3},
                {"id": "Front_L", "outline_mm": [[0, 0], [225, 0], [225, 340], [175, 500], [90, 560], [0, 480]],
                 "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool, "placement": "TORSO_FRONT", "around_deg": 32.0, "layer_order": 3},
                {"id": "Front_R", "outline_mm": [[0, 0], [225, 0], [225, 480], [135, 560], [50, 500], [0, 340]],
                 "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool, "placement": "TORSO_FRONT", "around_deg": -32.0, "layer_order": 3},
                {"id": "Sleeve_L", "outline_mm": [[0, 0], [195, 0], [265, 360], [97, 445], [-70, 360]],
                 "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool, "placement": "ARM_L", "layer_order": 3},
                {"id": "Sleeve_R", "outline_mm": [[0, 0], [195, 0], [265, 360], [97, 445], [-70, 360]],
                 "fabric_preset": "WOOL_GABARDINE", "behavior": "LINEAR", "color": wool, "placement": "ARM_R", "layer_order": 3},
                {"id": "Collar", "outline_mm": [[0, 0], [180, 0], [195, 75], [-15, 75]],
                 "fabric_preset": "SATIN_WEAVE", "behavior": "LINEAR", "color": lapel, "placement": "TORSO_BACK", "height_frac": 0.84, "layer_order": 3},
            ],
            "seams": [
                {"id": "front_buttons", "panel_a": "Front_L", "edge_a": [5, 0], "panel_b": "Front_R", "edge_b": [1, 2], "reversed": True, "seam_kind": "BUTTONS", "button_count": 4},
                {"id": "side_l", "panel_a": "Front_L", "edge_a": [1, 2], "panel_b": "Back", "edge_b": [7, 0], "reversed": True},
                {"id": "side_r", "panel_a": "Front_R", "edge_a": [5, 0], "panel_b": "Back", "edge_b": [1, 2], "reversed": True},
                {"id": "shoulder_l", "panel_a": "Front_L", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [5, 6], "reversed": True},
                {"id": "shoulder_r", "panel_a": "Front_R", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [3, 4], "reversed": True},
                {"id": "collar_back", "panel_a": "Collar", "edge_a": [0, 1], "panel_b": "Back", "edge_b": [4, 5], "reversed": True},
                {"id": "sleeve_l_tube", "panel_a": "Sleeve_L", "edge_a": [1, 2], "panel_b": "Sleeve_L", "edge_b": [4, 0], "reversed": True},
                {"id": "sleeve_r_tube", "panel_a": "Sleeve_R", "edge_a": [1, 2], "panel_b": "Sleeve_R", "edge_b": [4, 0], "reversed": True},
                {"id": "armhole_l_f", "panel_a": "Sleeve_L", "edge_a": [2, 3], "panel_b": "Front_L", "edge_b": [2, 3], "reversed": False},
                {"id": "armhole_l_b", "panel_a": "Sleeve_L", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [6, 7], "reversed": False},
                {"id": "armhole_r_f", "panel_a": "Sleeve_R", "edge_a": [2, 3], "panel_b": "Front_R", "edge_b": [4, 5], "reversed": True},
                {"id": "armhole_r_b", "panel_a": "Sleeve_R", "edge_a": [3, 4], "panel_b": "Back", "edge_b": [2, 3], "reversed": True},
            ],
        }
    if key == "PLEATED_DRESS":
        col = [0.76, 0.70, 0.80, 1.0]
        return {
            "name": "Pleated_Dress", "mesh_resolution_mm": 20.0,
            "panels": [
                {"id": "Bodice_Front", "outline_mm": [[0, 0], [390, 0], [410, 290], [350, 440], [290, 465], [195, 420], [100, 465], [40, 440], [-20, 290]],
                 "fabric_preset": "COTTON_POPLIN", "behavior": "LINEAR", "color": col, "placement": "TORSO_FRONT", "height_frac": 0.56, "layer_order": 2},
                {"id": "Bodice_Back", "outline_mm": [[0, 0], [390, 0], [410, 290], [350, 440], [290, 465], [100, 465], [40, 440], [-20, 290]],
                 "fabric_preset": "COTTON_POPLIN", "behavior": "LINEAR", "color": col, "placement": "TORSO_BACK", "height_frac": 0.56, "layer_order": 2},
                {"id": "Skirt_Front", "outline_mm": [[-90, 0], [480, 0], [390, 460], [0, 460]],
                 "fabric_preset": "PLEATED_POLY_TWILL", "behavior": "NON_LINEAR", "color": col, "placement": "WAIST_FRONT", "height_frac": 0.29, "layer_order": 2,
                 "internal_lines": [{"name": "pleat_f1", "points_mm": [[95, 445], [55, 20]]},
                                    {"name": "pleat_f2", "points_mm": [[195, 445], [195, 20]]},
                                    {"name": "pleat_f3", "points_mm": [[295, 445], [335, 20]]}]},
                {"id": "Skirt_Back", "outline_mm": [[-90, 0], [480, 0], [390, 460], [0, 460]],
                 "fabric_preset": "PLEATED_POLY_TWILL", "behavior": "NON_LINEAR", "color": col, "placement": "WAIST_BACK", "height_frac": 0.29, "layer_order": 2,
                 "internal_lines": [{"name": "pleat_b1", "points_mm": [[95, 445], [55, 20]]},
                                    {"name": "pleat_b2", "points_mm": [[195, 445], [195, 20]]},
                                    {"name": "pleat_b3", "points_mm": [[295, 445], [335, 20]]}]},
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
                {"id": "fold_f1", "panel_a": "Skirt_Front", "internal_line_a": "pleat_f1", "panel_b": "Skirt_Front", "internal_line_b": "pleat_f1", "seam_kind": "FOLD", "fold_angle_deg": 115.0},
                {"id": "fold_f2", "panel_a": "Skirt_Front", "internal_line_a": "pleat_f2", "panel_b": "Skirt_Front", "internal_line_b": "pleat_f2", "seam_kind": "FOLD", "fold_angle_deg": 115.0},
                {"id": "fold_f3", "panel_a": "Skirt_Front", "internal_line_a": "pleat_f3", "panel_b": "Skirt_Front", "internal_line_b": "pleat_f3", "seam_kind": "FOLD", "fold_angle_deg": 115.0},
                {"id": "fold_b1", "panel_a": "Skirt_Back", "internal_line_a": "pleat_b1", "panel_b": "Skirt_Back", "internal_line_b": "pleat_b1", "seam_kind": "FOLD", "fold_angle_deg": 115.0},
                {"id": "fold_b2", "panel_a": "Skirt_Back", "internal_line_a": "pleat_b2", "panel_b": "Skirt_Back", "internal_line_b": "pleat_b2", "seam_kind": "FOLD", "fold_angle_deg": 115.0},
                {"id": "fold_b3", "panel_a": "Skirt_Back", "internal_line_a": "pleat_b3", "panel_b": "Skirt_Back", "internal_line_b": "pleat_b3", "seam_kind": "FOLD", "fold_angle_deg": 115.0},
            ],
        }
    if key == "CARGO_PANTS":
        olive, pkt = [0.28, 0.33, 0.24, 1.0], [0.24, 0.29, 0.20, 1.0]
        leg_out = [[80, 0], [440, 0], [520, 600], [490, 820], [260, 820], [30, 820], [0, 600]]
        leg_il = [{"name": "pkt_bot", "points_mm": [[190, 410], [330, 410]]},
                  {"name": "pkt_l", "points_mm": [[190, 410], [190, 565]]},
                  {"name": "pkt_r", "points_mm": [[330, 410], [330, 565]]}]
        return {
            "name": "Cargo_Trousers", "mesh_resolution_mm": 22.0,
            "panels": [
                {"id": "Leg_L", "outline_mm": copy.deepcopy(leg_out), "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "LEG_L", "layer_order": 2, "internal_lines": copy.deepcopy(leg_il)},
                {"id": "Leg_R", "outline_mm": copy.deepcopy(leg_out), "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "LEG_R", "layer_order": 2, "internal_lines": copy.deepcopy(leg_il)},
                {"id": "Waist_Front", "outline_mm": [[0, 0], [230, 0], [460, 0], [460, 65], [0, 65]], "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "WAIST_FRONT", "height_frac": 0.55, "layer_order": 2},
                {"id": "Waist_Back", "outline_mm": [[0, 0], [230, 0], [460, 0], [460, 65], [0, 65]], "fabric_preset": "HEAVY_DENIM", "behavior": "NON_LINEAR", "color": olive, "placement": "WAIST_BACK", "height_frac": 0.55, "layer_order": 2},
                {"id": "Pocket_L", "outline_mm": [[0, 0], [140, 0], [140, 155], [0, 155]], "fabric_preset": "TECHNICAL_NYLON", "behavior": "LINEAR", "color": pkt, "placement": "POCKET_LEG_L", "height_frac": 0.31, "clearance_mm": 12.0, "layer_order": 3},
                {"id": "Pocket_R", "outline_mm": [[0, 0], [140, 0], [140, 155], [0, 155]], "fabric_preset": "TECHNICAL_NYLON", "behavior": "LINEAR", "color": pkt, "placement": "POCKET_LEG_R", "height_frac": 0.31, "clearance_mm": 12.0, "layer_order": 3},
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
    raise ValueError("Unknown pattern template %r (valid: %s)" % (template, ", ".join(PATTERN_TEMPLATES)))


def inspect_pattern_graph_summary(graph, *, detail="STANDARD"):
    """Return structured, round-trippable pattern-graph summary (panels, outlines, deduped fabrics, seams & warnings)."""
    detail_u = str(detail or "STANDARD").upper()
    panels_out = []
    fab_palette = {}
    for p in graph.get("panels") or ():
        out = p.get("outline_mm") or ()
        fp = str(p.get("fabric_preset") or "COTTON_JERSEY")
        beh = str(p.get("behavior") or "LINEAR")
        fkey = f"{fp}:{beh}"
        if fkey not in fab_palette:
            fab_palette[fkey] = resolve_directional_fabric(fp, behavior=beh)
        entry = {
            "id": p["id"], "placement": p.get("placement", "TORSO_FRONT"),
            "vertex_count": len(out), "area_cm2": polygon_area_cm2(out),
            "edge_lengths_mm": polygon_edge_lengths_mm(out),
            "grain_angle_deg": float(p.get("grain_angle_deg", 0.0)),
            "fabric_preset": fp, "behavior": beh, "layer_order": int(p.get("layer_order", 1)),
            "elastic_shrink": float(p.get("elastic_shrink", 1.0)),
        }
        for opt in ("around_deg", "height_frac", "clearance_mm", "puckering", "curve_smooth", "offset_mm"):
            if p.get(opt) is not None:
                entry[opt] = p[opt]
        if detail_u != "COMPACT":
            entry["outline_mm"] = [[round(float(q[0]), 2), round(float(q[1]), 2)] for q in out]
            if p.get("internal_lines"):
                entry["internal_lines"] = [
                    {"name": il["name"], "points_mm": [[round(float(q[0]), 2), round(float(q[1]), 2)] for q in (il.get("points_mm") or ())]}
                    for il in p["internal_lines"]
                ]
        else:
            entry["internal_lines"] = [il["name"] for il in (p.get("internal_lines") or ())]
        panels_out.append(entry)

    seams_out = []
    for si, s in enumerate(graph.get("seams") or ()):
        se = {"id": s.get("id") or f"seam_{si}", "panel_a": s["panel_a"], "panel_b": s["panel_b"]}
        for k in ("edge_a", "internal_line_a", "edge_b", "internal_line_b"):
            if s.get(k) is not None:
                se[k] = s[k]
        if s.get("reversed"):
            se["reversed"] = s["reversed"]
        if str(s.get("seam_kind") or "STITCH").upper() != "STITCH":
            se["seam_kind"] = str(s["seam_kind"]).upper()
        for k, dflt in (("puckering", 0.0), ("zipper_open", 0.0), ("elastic_ratio", 1.0)):
            if abs(float(s.get(k, dflt)) - dflt) > 1e-4:
                se[k] = float(s[k])
        seams_out.append(se)

    val = validate_pattern_graph_structure(graph)
    return {
        "name": graph.get("name", "Custom Garment"),
        "mesh_resolution_mm": float(graph.get("mesh_resolution_mm", 18.0)),
        "panel_count": len(panels_out), "seam_count": len(seams_out),
        "total_area_cm2": round(sum(p["area_cm2"] for p in panels_out), 2),
        "panels": panels_out, "seams": seams_out, "fabrics": fab_palette,
        "connected_components": val["connected_components"],
        "valid": val["valid"],
        "errors": val["errors"],
        "warnings": val["warnings"],
        "issues": val["issues"],
        "seam_audits": val["seam_audits"],
    }
