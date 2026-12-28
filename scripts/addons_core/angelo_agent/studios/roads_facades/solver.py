# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy Road Network Intersection Solver & RailClone Modular Facade Layout Engine."""

from __future__ import annotations

import math

from .._shared.curve_frames import (
    check_ribbon_cusp,
    compute_rmf_frames,
    resample_polyline_arc_length,
)


def _compute_zero_roll_road_frames(pts):
    """Compute horizontal zero-roll road frames ``(tangent, up_normal, right_binormal)`` so decks stay level on hills/curves."""
    n = len(pts)
    if n < 2:
        return [((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))] * n
    frames = []
    for i in range(n):
        if i == 0:
            dx, dy, dz = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1], pts[1][2] - pts[0][2]
        elif i == n - 1:
            dx, dy, dz = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1], pts[-1][2] - pts[-2][2]
        else:
            dx, dy, dz = pts[i + 1][0] - pts[i - 1][0], pts[i + 1][1] - pts[i - 1][1], pts[i + 1][2] - pts[i - 1][2]
        tl = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        tx, ty, tz = dx / tl, dy / tl, dz / tl
        # Right-hand horizontal lateral vector b = normalize(t x +Z) -> (ty, -tx, 0)
        bl = math.hypot(ty, tx)
        if bl > 1e-6:
            bx, by, bz = ty / bl, -tx / bl, 0.0
        else:
            bx, by, bz = 1.0, 0.0, 0.0
        # Road-deck normal n = b x t (always points upward +Z)
        nx = by * tz - bz * ty
        ny = bz * tx - bx * tz
        nz = bx * ty - by * tx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        frames.append(((tx, ty, tz), (nx / nl, ny / nl, nz / nl), (bx, by, bz)))
    return frames


def solve_road_network(nodes, edges, *, fillet_radius_m=4.0, spacing_m=2.0):
    """Build arc-length zero-roll road ribbons, detect cusps/grades, and classify T/X/Y/Roundabout junctions."""
    node_map = {n["id"]: dict(n) for n in (nodes or ())}
    incident: dict[str, list[dict]] = {nid: [] for nid in node_map}

    # First pass: resample each road edge by true arc length and check curvature cusps + grade %
    edge_ribbons = []
    warnings = []
    min_radius = float("inf")
    max_grade_pct = 0.0

    for edge in edges or ():
        s_id, e_id = edge["start"], edge["end"]
        if s_id not in node_map or e_id not in node_map:
            warnings.append({
                "code": "RF_UNKNOWN_NODE",
                "severity": "warn",
                "msg": f"Road edge '{edge.get('id', '?')}' references missing node ({s_id!r} -> {e_id!r}); skipped.",
            })
            continue
        p_start = tuple(float(c) for c in node_map[s_id]["position"])
        p_end = tuple(float(c) for c in node_map[e_id]["position"])
        raw_pts = [p_start] + [tuple(float(c) for c in wp) for wp in (edge.get("waypoints") or ())] + [p_end]
        pts, arc_s, total_len = resample_polyline_arc_length(raw_pts, spacing=float(spacing_m))
        if len(pts) < 2 or total_len < 1e-4:
            warnings.append({
                "code": "RF_DEGENERATE_EDGE",
                "severity": "warn",
                "msg": f"Road edge '{edge.get('id', '?')}' has zero length between coincident endpoints; skipped.",
            })
            continue
        width_m = float(edge.get("width_m", 7.0))
        sidewalk_m = float(edge.get("sidewalk_width_m", 1.8))
        hw = 0.5 * width_m + sidewalk_m

        cusp = check_ribbon_cusp(pts, hw)
        if cusp["min_radius_m"] is not None:
            min_radius = min(min_radius, float(cusp["min_radius_m"]))
        if cusp["has_cusp"]:
            warnings.append({
                "code": "RF_RADIUS_TOO_TIGHT",
                "severity": "warn",
                "msg": f"Road '{edge['id']}' curves tighter than half-width ({hw:.2f} m); min safe radius {cusp['min_safe_radius_m']} m.",
            })

        # Compute max grade % along segments
        for i in range(len(pts) - 1):
            dx = pts[i + 1][0] - pts[i][0]
            dy = pts[i + 1][1] - pts[i][1]
            dz = pts[i + 1][2] - pts[i][2]
            horiz = max(math.hypot(dx, dy), 1e-4)
            grade = abs(dz) / horiz * 100.0
            if grade > max_grade_pct:
                max_grade_pct = grade

        # Record incident directions at start and end nodes
        d_s = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        d_e = (pts[-2][0] - pts[-1][0], pts[-2][1] - pts[-1][1])
        incident[s_id].append({"edge_id": edge["id"], "angle": math.atan2(d_s[1], d_s[0]), "width_m": width_m})
        incident[e_id].append({"edge_id": edge["id"], "angle": math.atan2(d_e[1], d_e[0]), "width_m": width_m})

        edge_ribbons.append({
            "id": edge["id"],
            "start": s_id,
            "end": e_id,
            "points": pts,
            "arc_s": arc_s,
            "length_m": round(total_len, 4),
            "width_m": width_m,
            "sidewalk_width_m": sidewalk_m,
            "curb_height_m": float(edge.get("curb_height_m", 0.15)),
            "lanes": int(edge.get("lanes", 2)),
            "frames": _compute_zero_roll_road_frames(pts),
        })
    if max_grade_pct > 15.0:
        warnings.append({"code": "RF_STEEP_GRADE", "severity": "warn", "msg": f"Road network max grade {max_grade_pct:.1f}% exceeds 15% urban limit."})

    # Second pass: classify intersections & compute curb fillet trim distances
    intersections = {"T": 0, "X": 0, "Y": 0, "ROUND": 0}
    junction_hubs = []
    for nid, inc_list in sorted(incident.items()):
        deg = len(inc_list)
        if deg < 3:
            continue
        inc_sorted = sorted(inc_list, key=lambda x: x["angle"])
        node_info = node_map[nid]
        if node_info.get("roundabout_radius_m"):
            jtype = "ROUND"
            hub_r = float(node_info["roundabout_radius_m"])
        else:
            max_w = max(it["width_m"] for it in inc_sorted)
            hub_r = 0.5 * max_w + float(fillet_radius_m)
            if deg == 3:
                # Check if two arms are nearly collinear -> T junction, else Y junction
                angs = [it["angle"] for it in inc_sorted]
                diffs = [
                    abs(math.atan2(math.sin(angs[(i + 1) % 3] - angs[i]), math.cos(angs[(i + 1) % 3] - angs[i])))
                    for i in range(3)
                ]
                jtype = "T" if any(abs(d - math.pi) < math.radians(25.0) for d in diffs) else "Y"
            else:
                jtype = "X"
        intersections[jtype] += 1
        junction_hubs.append({
            "node_id": nid,
            "type": jtype,
            "center": [float(c) for c in node_info["position"]],
            "radius_m": round(hub_r, 4),
            "degree": deg,
            "arm_angles_rad": [round(it["angle"], 5) for it in inc_sorted],
        })

    return {
        "ribbons": edge_ribbons,
        "hubs": junction_hubs,
        "intersections": intersections,
        "min_radius_m": round(min_radius, 4) if math.isfinite(min_radius) else None,
        "max_grade_pct": round(max_grade_pct, 3),
        "warnings": warnings,
    }


def trim_ribbon_outside_hubs(rib, hubs, *, trim_factor=0.92, fallback_original=True):
    """Split a solved road ribbon into contiguous ``(pts, frames)`` segments outside hub aprons.

    Shared by ``roads_facades._build_road_mesh`` and ``crowd_studio`` sidewalk lane extraction so
    pedestrian lanes split cleanly across intersections wherever curb geometry is trimmed.
    """
    raw_pts = rib.get("points") or ()
    raw_frames = rib.get("frames") or ()
    if len(raw_pts) < 2 or len(raw_pts) != len(raw_frames):
        return []
    segments = []
    cur_pts = []
    cur_frames = []
    for pt, frm in zip(raw_pts, raw_frames):
        inside_hub = False
        for hub in hubs or ():
            cx, cy, _cz = hub["center"]
            r_trim = max(float(hub["radius_m"]) * float(trim_factor), 0.1)
            if math.hypot(pt[0] - cx, pt[1] - cy) < r_trim:
                inside_hub = True
                break
        if inside_hub:
            if len(cur_pts) >= 2:
                segments.append((cur_pts, cur_frames))
            cur_pts, cur_frames = [], []
        else:
            cur_pts.append(pt)
            cur_frames.append(frm)
    if len(cur_pts) >= 2:
        segments.append((cur_pts, cur_frames))
    if not segments and fallback_original:
        segments.append((list(raw_pts), list(raw_frames)))
    return segments


def plan_modular_facade_layout(
    footprint_2d,
    *,
    closed: bool = True,
    floors: int = 4,
    floor_height_m: float = 3.2,
    start_len_m: float = 0.8,
    repeat_len_m: float = 2.4,
    end_len_m: float = 0.8,
    stretch_tol_pct: float = 12.0,
):
    """RailClone-style modular facade solver with start/repeat/filler/end bays & bisector corner miter angles."""
    pts = [(float(p[0]), float(p[1])) for p in (footprint_2d or ())]
    # Strip duplicated closing point if caller passed [p0, p1, ..., p0] on a closed footprint
    if closed and len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4:
        pts = pts[:-1]
    if len(pts) < 2:
        pts = [(0.0, 0.0), (12.0, 0.0), (12.0, 8.0), (0.0, 8.0)]
    # Normalize closed footprint to CCW winding so inward normals (-uy, ux) ALWAYS point inside the building!
    if closed and len(pts) >= 3:
        area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
        if area2 < 0.0:
            pts.reverse()
    n_pts = len(pts)
    n_edges = n_pts if closed else (n_pts - 1)

    l_start = max(0.0, float(start_len_m))
    l_rep = max(0.25, float(repeat_len_m))
    l_end = max(0.0, float(end_len_m))
    tol = max(0.01, float(stretch_tol_pct) / 100.0)

    segments = []
    max_stretch = 0.0
    total_fillers = 0
    total_bays = 0

    for i in range(n_edges):
        a = pts[i]
        b = pts[(i + 1) % n_pts]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        if L < 1e-4:
            continue
        ux, uy = dx / L, dy / L
        # Corner bisector angle for clean non-90° mitering
        prev_pt = pts[(i - 1) % n_pts] if (closed or i > 0) else None
        next_pt = pts[(i + 2) % n_pts] if (closed or i + 2 < n_pts) else None
        corner_start_deg = 90.0
        corner_end_deg = 90.0
        if prev_pt is not None:
            px, py = a[0] - prev_pt[0], a[1] - prev_pt[1]
            lp = max(math.hypot(px, py), 1e-6)
            dot = max(-1.0, min(1.0, (-px / lp) * ux + (-py / lp) * uy))
            corner_start_deg = round(math.degrees(math.acos(dot)), 2)
        if next_pt is not None:
            nx, ny = next_pt[0] - b[0], next_pt[1] - b[1]
            ln = max(math.hypot(nx, ny), 1e-6)
            dot = max(-1.0, min(1.0, (-ux) * (nx / ln) + (-uy) * (ny / ln)))
            corner_end_deg = round(math.degrees(math.acos(dot)), 2)

        interior = max(0.0, L - l_start - l_end)
        bays = []
        cursor = 0.0
        if l_start > 1e-4 and L >= l_start:
            bays.append({"kind": "START", "s0": 0.0, "s1": l_start, "scale": 1.0})
            cursor = l_start

        if interior > 1e-4:
            n_rep = max(1, int(round(interior / l_rep)))
            scale = interior / (n_rep * l_rep)
            if abs(scale - 1.0) > tol:
                # Insert an unstretched FILLER bay to keep repeat panels distortion-free
                n_rep = max(0, int(math.floor(interior / l_rep)))
                used_rep = n_rep * l_rep
                rem = interior - used_rep
                for _ in range(n_rep):
                    bays.append({"kind": "REPEAT", "s0": cursor, "s1": cursor + l_rep, "scale": 1.0})
                    cursor += l_rep
                if rem > 1e-4:
                    bays.append({"kind": "FILLER", "s0": cursor, "s1": cursor + rem, "scale": round(rem / l_rep, 4)})
                    cursor += rem
                    total_fillers += 1
            else:
                stretch_pct = abs(scale - 1.0) * 100.0
                max_stretch = max(max_stretch, stretch_pct)
                step = interior / float(n_rep)
                for _ in range(n_rep):
                    bays.append({"kind": "REPEAT", "s0": cursor, "s1": cursor + step, "scale": round(scale, 4)})
                    cursor += step

        if l_end > 1e-4 and cursor < L - 1e-4:
            bays.append({"kind": "END", "s0": cursor, "s1": L, "scale": round((L - cursor) / l_end, 4)})

        total_bays += len(bays) * max(1, int(floors))
        segments.append({
            "edge_index": i,
            "start_xy": a,
            "end_xy": b,
            "dir_xy": (ux, uy),
            "length_m": round(L, 4),
            "corner_start_deg": corner_start_deg,
            "corner_end_deg": corner_end_deg,
            "bays": bays,
        })

    return {
        "segments": segments,
        "floors": max(1, int(floors)),
        "floor_height_m": float(floor_height_m),
        "total_bays": total_bays,
        "fillers": total_fillers * max(1, int(floors)),
        "max_stretch_pct": round(max_stretch, 3),
    }


__all__ = (
    "plan_modular_facade_layout",
    "solve_road_network",
)
