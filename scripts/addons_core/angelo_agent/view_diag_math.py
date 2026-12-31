# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy visual diagnostics contract, hotspot detection, and layout sizing for ``angelo_view``.

Zero OpenCV, zero Pillow, zero ``bpy``. Validation helpers, sizing math, and catalog keywords
are ``NO_NUMPY_OK``. Rendering/compositing helpers live in ``view_diag_render`` and are
re-exported here for a single stable import surface.
"""

from collections import deque
import math
import uuid

from .view_diag_render import (  # noqa: F401
    DEFAULT_DIFF_THRESHOLD,
    MAX_PICTURE_PIXELS,
    MAX_PICTURE_SIDE,
    SHEET_BG,
    SHEET_GAP,
    SHEET_HEADER_H,
    SHEET_HEADER_LG,
    SHEET_HEADER_SM,
    _draw_rect,
    _letterbox_rgba,
    _resize_rgba_u8,
    compose_before_after,
    compose_contact_sheet,
    compute_diff_heatmap,
    compute_silhouette_diff,
    crop_hotspot_panel,
    draw_badge,
    draw_turbo_colorbar,
    header_height_for,
    header_scale_for,
    silhouette_picture,
    turbo_rgb,
)
from .view_framing import output_size

AGAINST_MODES = ("STRIP", "HEATMAP", "PAIR")
MAX_SHEET_VIEWS = 12
SHEET_GRID = {
    2: (2, 1), 3: (3, 1), 4: (2, 2), 5: (3, 2), 6: (3, 2),
    7: (4, 2), 8: (4, 2), 9: (3, 3), 10: (4, 3), 11: (4, 3), 12: (4, 3),
}

# Multilingual TOOL-scope discovery phrases that route directly to ``angelo_view``.
TOOL_DIAG_KEYWORDS = {
    "angelo_view": (
        "contact sheet", "turnaround sheet", "multi angle", "turnaround", "visual diagnostics",
        "visual qa", "opencv", "pixel diff", "diff heatmap", "before after", "silhouette",
        "silhouette mask", "part isolation", "isolate", "hotspot", "hotspot crop", "defect zoom",
        "视觉验收", "差异热力图", "黑白轮廓", "多角度对比", "局部放大", "シルエット", "差分ヒートマップ",
    ),
}

# Action-catalog synonyms kept strictly to genuine scene-audit actions (visual diagnostics route via TOOL/FEATURE).
VIEW_DIAG_ALIASES = {
    "visual_diagnostics": ["ref_board_audit", "scene_verify_snapshot", "hair_turnaround_compare"],
    "turnaround_audit": ["hair_turnaround_compare", "ref_board_audit", "scene_verify_snapshot"],
    "visual_qa": ["ref_board_audit", "scene_verify_snapshot", "hair_turnaround_compare"],
    "opencv_qa": ["ref_board_audit", "scene_verify_snapshot", "hair_turnaround_compare"],
    "视觉验收": ["ref_board_audit", "scene_verify_snapshot", "hair_turnaround_compare"],
    "シルエット": ["ref_board_audit", "ref_sandbox_look"],
}


def validate_sheet(raw, views, checked):
    """Validate ``sheet`` boolean flag; requires 2-12 non-RENDERED, non-frame-strip views."""
    if type(raw) is not bool:
        raise ValueError("sheet must be a boolean")
    if not raw:
        return False
    if len(views) < 2 or len(views) > MAX_SHEET_VIEWS:
        raise ValueError(f"sheet packs 2 to {MAX_SHEET_VIEWS} views into one labeled contact sheet")
    if checked.get("shading") == "RENDERED" or "image" in checked:
        raise ValueError("sheet draws viewport/silhouette/depth looks, not RENDERED or existing image sources")
    if "frames" in checked:
        raise ValueError("frames already builds a single motion strip; use sheet or frames, not both")
    return True


def validate_isolate(raw, targets, checked):
    """Validate ``isolate`` boolean flag; requires targets and non-RENDERED/non-image/non-frames look."""
    if type(raw) is not bool:
        raise ValueError("isolate must be a boolean")
    if not raw:
        return False
    if not targets:
        raise ValueError("isolate draws only the targets: pass observed handles in targets")
    if checked.get("shading") == "RENDERED" or "image" in checked:
        raise ValueError("isolate applies to viewport captures, not RENDERED or existing image sources")
    if "frames" in checked:
        raise ValueError("isolate cannot be combined with frames strips")
    return True


def validate_against(raw, checked):
    """Validate ``against`` (prior view_id UUID string or {view_id, mode}) idempotently."""
    if checked.get("shading") == "RENDERED" or "image" in checked:
        raise ValueError("against compares live viewport captures against a prior view_id, not RENDERED/image")
    if "frames" in checked:
        raise ValueError("against cannot be combined with frames strips")
    if any(type(v) is dict and "reference" in v for v in checked.get("views") or ()):
        raise ValueError("Use either views[].reference (compare against reference) or against (compare against prior view_id), not both")
    if isinstance(raw, str):
        try:
            vid = str(uuid.UUID(raw))
        except (ValueError, AttributeError, TypeError):
            raise ValueError("against must be a prior angelo_view view_id UUID or {view_id, mode}") from None
        return vid
    if type(raw) is not dict:
        raise ValueError("against must be a prior angelo_view view_id UUID or {view_id, mode}")
    extra = sorted(set(raw) - {"view_id", "mode"})
    if extra or "view_id" not in raw:
        raise ValueError("against object requires view_id (and optional mode: STRIP, HEATMAP or PAIR)")
    try:
        vid = str(uuid.UUID(raw["view_id"]))
    except (ValueError, AttributeError, TypeError):
        raise ValueError("against.view_id must be a prior angelo_view view_id UUID") from None
    mode = str(raw.get("mode", "STRIP")).strip().upper()
    if mode not in AGAINST_MODES:
        raise ValueError("against.mode must be STRIP, HEATMAP or PAIR")
    return vid if mode == "STRIP" else {"view_id": vid, "mode": mode}


def parse_against(value):
    """Return ``(view_id, mode)`` from a validated ``against`` value."""
    if isinstance(value, dict):
        return value["view_id"], value.get("mode", "STRIP")
    return str(value), "STRIP"


def sheet_grid(count):
    """Return ``(columns, rows)`` for 2..12 contact-sheet tiles."""
    if count not in SHEET_GRID:
        raise ValueError(f"sheet supports 2 to {MAX_SHEET_VIEWS} views (got {count})")
    return SHEET_GRID[count]


def _fit_panel_dims(tile_w, tile_h, cols, rows, gap=SHEET_GAP, header_h=SHEET_HEADER_SM):
    """Scale tile dimensions down uniformly so the full composed sheet (including headers & gaps) fits vision caps."""
    tw, th = max(1, int(tile_w)), max(1, int(tile_h))
    c, r = max(1, int(cols)), max(1, int(rows))
    hh = max(0, int(header_h))
    avail_w = max(c, MAX_PICTURE_SIDE - gap * (c - 1))
    avail_h = max(r, MAX_PICTURE_SIDE - gap * (r - 1) - r * hh)
    scale = min(1.0, avail_w / float(c * tw), avail_h / float(r * th))
    if scale < 1.0:
        tw = max(1, int(math.floor(tw * scale)))
        th = max(1, int(math.floor(th * scale)))
    # Enforce aggregate pixel cap including headers & gaps.
    for _ in range(4):
        total_w = c * tw + gap * (c - 1)
        total_h = r * (th + hh) + gap * (r - 1)
        if total_w <= MAX_PICTURE_SIDE and total_h <= MAX_PICTURE_SIDE and total_w * total_h <= MAX_PICTURE_PIXELS:
            break
        px_scale = min(
            MAX_PICTURE_SIDE / float(max(1, total_w)),
            MAX_PICTURE_SIDE / float(max(1, total_h)),
            math.sqrt(MAX_PICTURE_PIXELS / float(max(1, total_w * total_h))) * 0.995,
        )
        tw = max(1, int(math.floor(tw * px_scale)))
        th = max(1, int(math.floor(th * px_scale)))
    return tw, th


def sheet_tile_size(resolution, aspect, count):
    """Tile ``(width, height)`` so a ``count``-tile sheet (with headers & gaps) fits cleanly within caps."""
    cols, rows = sheet_grid(count)
    clamped_aspect = max(1.0 / 8.0, min(8.0, float(aspect)))
    full_w, full_h = output_size(resolution, (cols * clamped_aspect) / rows)
    hh = SHEET_HEADER_LG if full_w >= 600 else SHEET_HEADER_SM
    max_tw = max(16, (full_w - SHEET_GAP * (cols - 1)) // cols)
    max_th = max(16, (full_h - SHEET_GAP * (rows - 1) - rows * hh) // rows)
    if max_tw / clamped_aspect <= max_th:
        tile_w, tile_h = max_tw, max(16, int(round(max_tw / clamped_aspect)))
    else:
        tile_h, tile_w = max_th, max(16, int(round(max_th * clamped_aspect)))
    return _fit_panel_dims(tile_w, tile_h, cols, rows, gap=SHEET_GAP, header_h=hh)


def _box_iou(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-9, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1e-9, area_a + area_b - inter)


def _make_hotspot(left, top, right, bottom, w, h, diff_max_u8, *, score, mean_s, area_pct, min_region, diffuse=False):
    left = max(0.0, min(1.0, float(left)))
    right = max(0.0, min(1.0, float(right)))
    top = max(0.0, min(1.0, float(top)))
    bottom = max(0.0, min(1.0, float(bottom)))
    if right - left < min_region:
        mid = 0.5 * (left + right)
        left = max(0.0, min(1.0 - min_region, mid - 0.5 * min_region))
        right = min(1.0, left + min_region)
    if bottom - top < min_region:
        mid = 0.5 * (top + bottom)
        top = max(0.0, min(1.0 - min_region, mid - 0.5 * min_region))
        bottom = min(1.0, top + min_region)
    px0 = max(0, min(w - 1, int(math.floor(left * w))))
    py0 = max(0, min(h - 1, int(math.floor(top * h))))
    px1 = max(px0 + 1, min(w, int(math.ceil(right * w))))
    py1 = max(py0 + 1, min(h, int(math.ceil(bottom * h))))
    peak_delta = int(diff_max_u8[py0:py1, px0:px1].max())
    rec = {
        "region": [round(left, 4), round(top, 4), round(right, 4), round(bottom, 4)],
        "bbox_px": [px0, py0, px1, py1],
        "center_px": [int(round(0.5 * (px0 + px1))), int(round(0.5 * (py0 + py1)))],
        "score": round(float(score), 4),
        "mean_score": round(float(mean_s), 4),
        "peak_delta": peak_delta,
        "area_pct": round(float(area_pct), 2),
    }
    if diffuse:
        rec["diffuse"] = True
    return rec


def detect_hotspots(diff_max_u8, *, threshold=DEFAULT_DIFF_THRESHOLD, max_hotspots=3, min_region=1.0 / 16.0):
    """Find up to ``max_hotspots`` deterministic, non-overlapping highest-deviation regions on ``(H, W)`` uint8 diff."""
    import numpy as np
    h, w = int(diff_max_u8.shape[0]), int(diff_max_u8.shape[1])
    if h <= 0 or w <= 0:
        return []
    peak = int(diff_max_u8.max())
    if peak <= int(threshold):
        return []
    gh, gw = min(32, h), min(32, w)
    ys = np.linspace(0, h, gh + 1, dtype=np.int32)
    xs = np.linspace(0, w, gw + 1, dtype=np.int32)
    grid = np.zeros((gh, gw), dtype=np.float32)
    for r in range(gh):
        r0, r1 = int(ys[r]), max(int(ys[r]) + 1, int(ys[r + 1]))
        row_slice = diff_max_u8[r0:r1]
        for c in range(gw):
            c0, c1 = int(xs[c]), max(int(xs[c]) + 1, int(xs[c + 1]))
            cell = row_slice[:, c0:c1]
            # Blend cell mean & 90th-percentile peak so small sharp dents register while 1px AA spikes don't dominate.
            p90 = float(np.percentile(cell, 90))
            grid[r, c] = 0.4 * float(cell.mean()) + 0.6 * p90
    gmax = float(grid.max())
    if gmax <= 0.0:
        return []
    active_thr = min(gmax, max(float(threshold), gmax * 0.35))
    active = grid >= active_thr
    if not np.any(active):
        return []
    visited = np.zeros((gh, gw), dtype=bool)
    raw_clusters = []
    limit = max(1, int(max_hotspots))
    for r in range(gh):
        for c in range(gw):
            if not active[r, c] or visited[r, c]:
                continue
            q = deque([(r, c)])
            visited[r, c] = True
            cells = []
            while q:
                cr, cc = q.popleft()
                cells.append((cr, cc))
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < gh and 0 <= nc < gw and active[nr, nc] and not visited[nr, nc]:
                        visited[nr, nc] = True
                        q.append((nr, nc))
            area_pct = 100.0 * len(cells) / float(gh * gw)
            # Break giant broad clusters (>25% frame, e.g. unaligned ref diffs) into localized peak windows.
            if area_pct > 25.0 and gh >= 6 and gw >= 6:
                is_diffuse = area_pct >= 60.0 and (float(grid[active].max()) - float(grid[active].min())) < 2.0
                if is_diffuse:
                    vals = [float(grid[rr, cc]) for rr, cc in cells]
                    raw_clusters.append(_make_hotspot(
                        0.0, 0.0, 1.0, 1.0, w, h, diff_max_u8,
                        score=max(vals) / 255.0, mean_s=(sum(vals) / len(vals)) / 255.0,
                        area_pct=area_pct, min_region=min_region, diffuse=True,
                    ))
                    continue
                rad_r, rad_c = max(1, gh // 8), max(1, gw // 8)
                ranked_cells = sorted(cells, key=lambda rc: (-float(grid[rc[0], rc[1]]), rc[0], rc[1]))
                picked = []
                for pr, pc in ranked_cells:
                    r0c, r1c = max(0, pr - rad_r), min(gh - 1, pr + rad_r)
                    c0c, c1c = max(0, pc - rad_c), min(gw - 1, pc + rad_c)
                    box = [float(xs[c0c]) / w, float(ys[r0c]) / h, float(xs[c1c + 1]) / w, float(ys[r1c + 1]) / h]
                    if any(_box_iou(box, prev["region"]) > 0.35 for prev in picked):
                        continue
                    sub = grid[r0c:r1c + 1, c0c:c1c + 1]
                    win_pct = 100.0 * float(sub.size) / float(gh * gw)
                    item = _make_hotspot(
                        box[0], box[1], box[2], box[3], w, h, diff_max_u8,
                        score=float(sub.max()) / 255.0, mean_s=float(sub.mean()) / 255.0,
                        area_pct=win_pct, min_region=min_region,
                    )
                    picked.append(item)
                    if len(picked) >= limit:
                        break
                raw_clusters.extend(picked)
                continue
            r_min = min(rr for rr, _ in cells)
            r_max = max(rr for rr, _ in cells)
            c_min = min(cc for _, cc in cells)
            c_max = max(cc for _, cc in cells)
            vals = [float(grid[rr, cc]) for rr, cc in cells]
            raw_clusters.append(_make_hotspot(
                float(xs[c_min]) / w, float(ys[r_min]) / h, float(xs[c_max + 1]) / w, float(ys[r_max + 1]) / h,
                w, h, diff_max_u8, score=max(vals) / 255.0, mean_s=(sum(vals) / len(vals)) / 255.0,
                area_pct=area_pct, min_region=min_region,
            ))
    raw_clusters.sort(key=lambda item: (-item["score"], -item["mean_score"], -item["area_pct"],
                                        item["region"][1], item["region"][0]))
    # Suppress materially overlapping expanded regions so ranked #1..#3 target distinct areas.
    kept = []
    for item in raw_clusters:
        if any(_box_iou(item["region"], prev["region"]) > 0.50 for prev in kept):
            continue
        kept.append(dict(item, rank=len(kept) + 1))
        if len(kept) >= limit:
            break
    return kept


def gaps_to_hotspots(gaps, width, height, *, max_hotspots=3):
    """Convert ``view_outline.gaps`` records into hotspot dicts for ``crop='HOTSPOT'`` on OUTLINE views."""
    out = []
    w, h = max(1, int(width)), max(1, int(height))
    for idx, gap in enumerate((gaps or ())[:max_hotspots], start=1):
        px = gap.get("targets_edge_px") or gap.get("picture_edge_px")
        if not px or len(px) != 2:
            continue
        cx, cy = float(px[0]), float(px[1])
        half = max(24.0, float(gap.get("gap_px", 16.0)) * 2.5)
        l, t = max(0.0, (cx - half) / w), max(0.0, (cy - half) / h)
        r, b = min(1.0, (cx + half) / w), min(1.0, (cy + half) / h)
        out.append({
            "rank": idx,
            "region": [round(l, 4), round(t, 4), round(r, 4), round(b, 4)],
            "bbox_px": [int(round(l * w)), int(round(t * h)), int(round(r * w)), int(round(b * h))],
            "center_px": [int(round(cx)), int(round(cy))],
            "score": round(min(1.0, float(gap.get("gap_px", 0.0)) / max(w, h) * 8.0), 4),
            "gap_px": gap.get("gap_px"),
        })
    return out
