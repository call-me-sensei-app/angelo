# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 2D Paint-to-Lock & Color-Map Contour Tracing math (zero Blender/NumPy dependency).

Converts any 2D painted lock mask or matched multicolor lock map region into exact, smooth,
broad-root / sharp-tip `(left_edge_px, right_edge_px, center_px)` polylines ready for
camera-projected 3D hair lock authoring (`hair_sculpt_camera_trace`).
"""

from collections import deque
import math


def _dist2d(a, b):
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def _lerp2d(a, b, t):
    return (float(a[0]) + (float(b[0]) - float(a[0])) * t, float(a[1]) + (float(b[1]) - float(a[1])) * t)


def segment_color_region(rgb_rows, target_rgb, *, tol=28.0, seed_px=None):
    """Extract a boolean 2D mask matching ``target_rgb`` within Euclidean ``tol`` (0..255 RGB).

    When ``seed_px=(x, y)`` is provided, keeps only the 4-connected component containing
    (or nearest to) ``seed_px``; otherwise keeps the largest connected component.
    """
    h = len(rgb_rows)
    w = len(rgb_rows[0]) if h else 0
    if h == 0 or w == 0:
        raise ValueError("RGB grid is empty")
    tr, tg, tb = float(target_rgb[0]), float(target_rgb[1]), float(target_rgb[2])
    tol_sq = float(tol) * float(tol)
    raw = [[False] * w for _ in range(h)]
    for y in range(h):
        row = rgb_rows[y]
        out_r = raw[y]
        for x in range(w):
            px = row[x]
            dr, dg, db = float(px[0]) - tr, float(px[1]) - tg, float(px[2]) - tb
            if dr * dr + dg * dg + db * db <= tol_sq:
                out_r[x] = True
    return isolate_mask_component(raw, seed_px=seed_px)


def isolate_mask_component(mask_rows, *, seed_px=None):
    """Return a clean boolean 2D mask holding only the seeded or largest 4-connected foreground island."""
    h = len(mask_rows)
    w = len(mask_rows[0]) if h else 0
    if h == 0 or w == 0:
        raise ValueError("Mask grid is empty")
    visited = [[False] * w for _ in range(h)]
    comps = []
    for y in range(h):
        for x in range(w):
            if mask_rows[y][x] and not visited[y][x]:
                q = deque([(x, y)])
                visited[y][x] = True
                pts = []
                while q:
                    cx, cy = q.popleft()
                    pts.append((cx, cy))
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if 0 <= nx < w and 0 <= ny < h and mask_rows[ny][nx] and not visited[ny][nx]:
                            visited[ny][nx] = True
                            q.append((nx, ny))
                comps.append(pts)
    if not comps:
        raise ValueError("Mask has no foreground pixels")
    if seed_px is not None:
        sx, sy = float(seed_px[0]), float(seed_px[1])
        chosen = min(comps, key=lambda c: min((px - sx) ** 2 + (py - sy) ** 2 for px, py in c))
    else:
        chosen = max(comps, key=len)
    out = [[False] * w for _ in range(h)]
    for x, y in chosen:
        out[y][x] = True
    return out


def extract_contour_from_mask(mask_rows, *, seed_px=None, smooth_passes=2):
    """Trace the exact outer boundary loop of a 2D boolean mask via directed pixel-grid edge walking.

    Coordinates are in continuous top-down pixel space where pixel ``(x, y)`` spans
    ``[x, x+1] x [y, y+1]``. Returns an ordered closed polygon ``[(x, y), ...]`` (no duplicate end).
    """
    iso = isolate_mask_component(mask_rows, seed_px=seed_px)
    h, w = len(iso), len(iso[0])
    # Collect all directed boundary unit edges with foreground on the RIGHT (clockwise in top-down Y).
    adj = {}

    def _add_edge(u, v):
        adj.setdefault(u, []).append(v)

    for y in range(h):
        row = iso[y]
        for x in range(w):
            if not row[x]:
                continue
            if y == 0 or not iso[y - 1][x]:
                _add_edge((x, y), (x + 1, y))
            if x == w - 1 or not row[x + 1]:
                _add_edge((x + 1, y), (x + 1, y + 1))
            if y == h - 1 or not iso[y + 1][x]:
                _add_edge((x + 1, y + 1), (x, y + 1))
            if x == 0 or not row[x - 1]:
                _add_edge((x, y + 1), (x, y))

    if not adj:
        raise ValueError("Mask produced no boundary edges")

    # Walk closed loops; pick the longest loop (the true exterior perimeter, ignoring any inner holes).
    used = set()
    loops = []
    for start_v in list(adj.keys()):
        for nxt in adj[start_v]:
            if (start_v, nxt) in used:
                continue
            loop = [start_v]
            prev_v, cur_v = start_v, nxt
            used.add((prev_v, cur_v))
            while cur_v != start_v:
                loop.append(cur_v)
                cands = [v for v in adj.get(cur_v, ()) if (cur_v, v) not in used]
                if not cands:
                    break
                if len(cands) == 1:
                    pick = cands[0]
                else:
                    # Prefer turning right (staying on exterior contour at diagonal corner touch).
                    dx, dy = cur_v[0] - prev_v[0], cur_v[1] - prev_v[1]
                    right_order = ((-dy, dx), (dx, dy), (dy, -dx), (-dx, -dy))
                    pick = min(cands, key=lambda v: right_order.index((v[0] - cur_v[0], v[1] - cur_v[1]))
                               if (v[0] - cur_v[0], v[1] - cur_v[1]) in right_order else 9)
                used.add((cur_v, pick))
                prev_v, cur_v = cur_v, pick
            if len(loop) >= 4:
                loops.append(loop)

    if not loops:
        raise ValueError("Could not extract a closed boundary contour from mask")
    outer = [(float(p[0]), float(p[1])) for p in max(loops, key=len)]
    # Collapse collinear grid runs, then apply light Taubin-like zero-shrink smoothing to remove staircasing.
    cleaned = _remove_collinear_closed(outer)
    for _ in range(max(0, int(smooth_passes))):
        cleaned = _taubin_smooth_closed(cleaned, lam=0.45, mu=-0.46)
    return cleaned


def _remove_collinear_closed(pts, eps=1e-5):
    n = len(pts)
    if n <= 4:
        return list(pts)
    out = []
    for i in range(n):
        a, b, c = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
        cross = abs((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
        if cross > eps:
            out.append(b)
    return out if len(out) >= 4 else list(pts)


def _taubin_smooth_closed(pts, lam=0.45, mu=-0.46):
    """Zero-shrinkage Taubin smoothing on a closed 2D polygon: removes pixel staircasing while holding exact size."""
    n = len(pts)
    if n < 5:
        return list(pts)

    def _step(seq, factor):
        res = []
        for i in range(n):
            a, b, c = seq[(i - 1) % n], seq[i], seq[(i + 1) % n]
            avg_x, avg_y = 0.5 * (a[0] + c[0]), 0.5 * (a[1] + c[1])
            res.append((b[0] + factor * (avg_x - b[0]), b[1] + factor * (avg_y - b[1])))
        return res

    return _step(_step(pts, lam), mu)


def resample_polyline_2d(pts, samples, *, tip_bias=0.0):
    """Arc-length resample of an open 2D polyline to ``samples`` points (``tip_bias > 0`` concentrates rings near tip)."""
    if len(pts) < 2:
        raise ValueError("2D polyline requires at least 2 points")
    n_out = max(2, int(samples))
    bias = max(0.0, min(0.85, float(tip_bias)))
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + _dist2d(pts[i - 1], pts[i]))
    total = cum[-1]
    if total < 1e-8:
        return [tuple(map(float, pts[0])) for _ in range(n_out)]
    out = [tuple(map(float, pts[0]))]
    seg = 0
    for k in range(1, n_out - 1):
        u = k / float(n_out - 1)
        s_frac = (1.0 - ((1.0 - u) ** (1.0 + bias))) if bias > 1e-6 else u
        target = total * s_frac
        while seg + 1 < len(cum) - 1 and cum[seg + 1] < target:
            seg += 1
        span = max(cum[seg + 1] - cum[seg], 1e-9)
        t = (target - cum[seg]) / span
        out.append(_lerp2d(pts[seg], pts[seg + 1], t))
    out.append(tuple(map(float, pts[-1])))
    return out


def _nearest_index(pts, target_xy):
    tx, ty = float(target_xy[0]), float(target_xy[1])
    return min(range(len(pts)), key=lambda i: (pts[i][0] - tx) ** 2 + (pts[i][1] - ty) ** 2)


def _auto_detect_root_and_tip(contour):
    """Find broad crown root index (top-most) and sharp lock tip index (farthest sharp point)."""
    n = len(contour)
    min_y = min(p[1] for p in contour)
    max_y = max(p[1] for p in contour)
    span_y = max(max_y - min_y, 1.0)
    top_band = [i for i, p in enumerate(contour) if p[1] <= min_y + 0.04 * span_y]
    root_x = sum(contour[i][0] for i in top_band) / float(len(top_band))
    root_idx = min(top_band, key=lambda i: abs(contour[i][0] - root_x))

    # Score candidate tips by distance from root + sharpness (small interior angle over a 4-step window).
    root_pt = contour[root_idx]
    step = max(2, n // 28)
    best_i, best_score = (root_idx + n // 2) % n, -1.0
    max_d = max(_dist2d(p, root_pt) for p in contour) or 1.0
    for i in range(n):
        d_norm = _dist2d(contour[i], root_pt) / max_d
        if d_norm < 0.45:
            continue
        a, b, c = contour[(i - step) % n], contour[i], contour[(i + step) % n]
        u = (a[0] - b[0], a[1] - b[1])
        v = (c[0] - b[0], c[1] - b[1])
        lu, lv = math.hypot(*u), math.hypot(*v)
        cos_ang = (u[0] * v[0] + u[1] * v[1]) / max(lu * lv, 1e-8)
        # cos_ang -> +1 means razor-sharp hairpin tip (0 deg interior angle)!
        sharpness = 0.5 * (cos_ang + 1.0)
        score = d_norm * 0.65 + sharpness * 0.35
        if score > best_score:
            best_score, best_i = score, i
    return root_idx, best_i


def _slice_closed_chain(contour, start_idx, end_idx, step_dir):
    n = len(contour)
    chain = [contour[start_idx]]
    cur = start_idx
    for _ in range(n + 1):
        if cur == end_idx:
            break
        cur = (cur + step_dir) % n
        chain.append(contour[cur])
    return chain


def split_contour_into_rails(
    contour_px,
    *,
    root_px=None,
    root_left_px=None,
    root_right_px=None,
    tip_px=None,
    root_width_px=None,
    samples=24,
):
    """Split a closed 2D lock contour cleanly into paired ``(left_px, right_px, center_px)`` rails.

    Preserves broad flat roots automatically (either from explicit ``root_left_px`` / ``root_right_px``,
    explicit ``root_width_px``, or automatic broad-cap corner detection) so locks never pinch into stems.
    """
    pts = [tuple(map(float, p)) for p in contour_px]
    n = len(pts)
    if n < 6:
        raise ValueError("Contour needs at least 6 points to split into rails")

    auto_r, auto_t = _auto_detect_root_and_tip(pts)
    tip_idx = _nearest_index(pts, tip_px) if tip_px is not None else auto_t

    if root_left_px is not None and root_right_px is not None:
        rl_idx = _nearest_index(pts, root_left_px)
        rr_idx = _nearest_index(pts, root_right_px)
        # Walk each rail away from the short root segment toward tip_idx.
        fwd_l = _slice_closed_chain(pts, rl_idx, tip_idx, +1)
        bwd_l = _slice_closed_chain(pts, rl_idx, tip_idx, -1)
        # Choose the branch from rl_idx to tip_idx that does NOT pass through rr_idx!
        chain_a = fwd_l if pts[rr_idx] not in fwd_l[1:-1] else bwd_l
        fwd_r = _slice_closed_chain(pts, rr_idx, tip_idx, +1)
        bwd_r = _slice_closed_chain(pts, rr_idx, tip_idx, -1)
        chain_b = fwd_r if pts[rl_idx] not in fwd_r[1:-1] else bwd_r
    else:
        root_idx = _nearest_index(pts, root_px) if root_px is not None else auto_r
        chain_a = _slice_closed_chain(pts, root_idx, tip_idx, +1)
        chain_b = _slice_closed_chain(pts, root_idx, tip_idx, -1)
        # Trim broad flat root cap off both chains so left/right rails start apart (broad non-pinched takeoff!).
        half_w = 0.5 * float(root_width_px) if root_width_px is not None else None
        if half_w is not None and half_w > 1.0:
            r0 = pts[root_idx]
            chain_a = _trim_root_start(chain_a, r0, half_w)
            chain_b = _trim_root_start(chain_b, r0, half_w)
        else:
            # Auto-detect broad flat root edge: if initial points stay near root_y while spreading horizontally.
            r0 = pts[root_idx]
            lock_h = max(_dist2d(r0, pts[tip_idx]), 1.0)
            chain_a = _trim_flat_top_cap(chain_a, r0, lock_h)
            chain_b = _trim_flat_top_cap(chain_b, r0, lock_h)

    # Order left vs. right consistently by smaller average X (in top-down screen space).
    ra = resample_polyline_2d(chain_a, samples)
    rb = resample_polyline_2d(chain_b, samples)
    mid_a = sum(p[0] for p in ra) / len(ra)
    mid_b = sum(p[0] for p in rb) / len(rb)
    left_px, right_px = (ra, rb) if mid_a <= mid_b else (rb, ra)
    center_px = [_lerp2d(a, b, 0.5) for a, b in zip(left_px, right_px)]
    return {
        "left_px": left_px,
        "right_px": right_px,
        "center_px": center_px,
        "root_left_px": left_px[0],
        "root_right_px": right_px[0],
        "tip_px": pts[tip_idx],
    }


def _trim_root_start(chain, root_pt, half_w):
    for i in range(1, max(2, len(chain) // 3)):
        if _dist2d(chain[i], root_pt) >= half_w:
            return chain[i:]
    return chain


def _trim_flat_top_cap(chain, root_pt, lock_h):
    """If the painted root is a broad flat cap edge, start the side rail at its outer root corner."""
    if len(chain) < 8:
        return chain
    # Walk from root_pt while points move predominantly sideways (angle < 28 deg from horizontal)
    # and stay within top 8% of lock height.
    best_i = 0
    for i in range(1, min(len(chain) // 4, 24)):
        dx = abs(chain[i][0] - root_pt[0])
        dy = abs(chain[i][1] - root_pt[1])
        if dy <= 0.06 * lock_h and dx > 2.0 * max(dy, 0.5) and dx <= 0.25 * lock_h:
            best_i = i
        else:
            break
    return chain[best_i:] if best_i > 0 else chain


def contour_error_px(proj_left, proj_right, ref_left, ref_right):
    """Compute exact 2D pixel deviation metrics between projected 3D rails and reference 2D rails."""
    def _nearest_d(pt, seq):
        return min(_dist2d(pt, q) for q in seq)

    dists = []
    for p in proj_left:
        dists.append(_nearest_d(p, ref_left))
    for p in proj_right:
        dists.append(_nearest_d(p, ref_right))
    if not dists:
        return {"max_px": 0.0, "p95_px": 0.0, "mean_px": 0.0, "tip_err_px": 0.0}
    dists.sort()
    p95 = dists[min(len(dists) - 1, int(round(0.95 * (len(dists) - 1))))]
    tip_p = _lerp2d(proj_left[-1], proj_right[-1], 0.5)
    tip_r = _lerp2d(ref_left[-1], ref_right[-1], 0.5)
    return {
        "max_px": round(dists[-1], 4),
        "p95_px": round(p95, 4),
        "mean_px": round(sum(dists) / len(dists), 4),
        "tip_err_px": round(_dist2d(tip_p, tip_r), 4),
    }


def extract_all_layer_islands(mask_rows, *, min_area_px=40, smooth_passes=2, samples=24):
    """Extract EVERY separate non-overlapping lock island from a single-layer 2D boolean mask.

    Designed for the non-overlapping 6-layer peel workflow (``L1..L6``): sorts detected islands
    left-to-right by centroid X and returns exact sub-pixel boundary + broad-root/sharp-tip rails
    for each lock island with zero occlusion guesswork.
    """
    h = len(mask_rows)
    w = len(mask_rows[0]) if h else 0
    if h == 0 or w == 0:
        raise ValueError("Mask grid is empty")
    visited = [[False] * w for _ in range(h)]
    comps = []
    for y in range(h):
        for x in range(w):
            if mask_rows[y][x] and not visited[y][x]:
                q = deque([(x, y)])
                visited[y][x] = True
                pts = []
                while q:
                    cx, cy = q.popleft()
                    pts.append((cx, cy))
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if 0 <= nx < w and 0 <= ny < h and mask_rows[ny][nx] and not visited[ny][nx]:
                            visited[ny][nx] = True
                            q.append((nx, ny))
                if len(pts) >= int(min_area_px):
                    comps.append(pts)
    comps.sort(key=lambda c: (sum(p[0] for p in c) / len(c), sum(p[1] for p in c) / len(c)))
    islands = []
    for idx, pts in enumerate(comps):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = max(0, min(xs) - 1), min(w - 1, max(xs) + 1)
        y0, y1 = max(0, min(ys) - 1), min(h - 1, max(ys) + 1)
        sub_w, sub_h = x1 - x0 + 1, y1 - y0 + 1
        sub = [[False] * sub_w for _ in range(sub_h)]
        for px, py in pts:
            sub[py - y0][px - x0] = True
        try:
            local_contour = extract_contour_from_mask(sub, smooth_passes=smooth_passes)
            contour = [(p[0] + x0, p[1] + y0) for p in local_contour]
            split = split_contour_into_rails(contour, samples=samples)
        except ValueError:
            continue
        islands.append({
            "index": idx,
            "area_px": len(pts),
            "centroid_px": (round(sum(xs) / len(xs), 2), round(sum(ys) / len(ys), 2)),
            "bbox_px": (min(xs), min(ys), max(xs), max(ys)),
            "contour_px": contour,
            **split,
        })
    return islands
