# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Orthographic checks for 3D conform and selection between ambiguous socket depths."""

import numpy as np

from . import char_conform_head2d_metrics as raster, char_conform_sil2d_lm as silhouette
from . import ref_board_overlay

_SOCKET_RES = 64


def min_ortho_iou(va, ta, vb, tb, resolution=96):
    """Return the lowest silhouette overlap over the five reference-board views."""
    if not len(ta) or not len(tb):
        return 1.0
    center, half = ref_board_overlay.compute_shared_ortho_bounds(va, vb)
    overlap = 1.0
    for view in ("front", "back", "left", "right", "top"):
        a = silhouette.rasterize_ortho_mask_fast(va, ta, view, center, half, resolution)
        b = silhouette.rasterize_ortho_mask_fast(vb, tb, view, center, half, resolution)
        union = np.count_nonzero(a | b)
        if union:
            overlap = min(overlap, float(np.count_nonzero(a & b)) / union)
    return float(overlap)


def visible_socket_backfaces(verts, tris, apertures):
    """Count visible back-facing pixels per eye in the same head frame for both fits.

    A buried pocket can pass a local orientation test yet protrude through
    the skin above the lid. Measure only the first surface along each ray.
    """
    frame = apertures["head_frame"]
    basis = np.stack([frame["lat"], -frame["fwd"], frame["up"]])
    local = verts @ basis.T
    a, b, c = tris.T
    back = np.cross(local[b] - local[a], local[c] - local[a])[:, 1] > 0.0
    counts = []
    for side in apertures["unmeasured_sides"]:
        eye = apertures[side]
        # Include a quarter of the larger diameter beyond each lid.
        half = 0.75 * max(eye["width"], eye["height"])
        mask, _, tri = raster.rasterize_ortho_zbuf(
            local, tris, "front", basis @ eye["center"], half, _SOCKET_RES,
        )
        if not np.any(mask):
            return ()
        wrong = int(np.count_nonzero(back[tri[mask]]))
        # Inward-wound meshes have the opposite convention.
        counts.append(min(wrong, int(mask.sum()) - wrong))
    return tuple(counts)


def inspect_sockets(arrays, verts, tris, target, fitted, cavities, collar):
    sides = target.get("unmeasured_sides")
    if sides and set(sides).issubset(fitted["matched_sides"]):
        arrays["sides"] = tuple(fitted["matched_sides"])
        arrays["backfaces"] = visible_socket_backfaces(verts, tris, target)
        arrays["exterior"] = ~cavities & (collar < 0.5)


def _better_socket_fit(base, first, candidate, second):
    """Compare identical exterior vertices, including both eyes in a bilateral fit."""
    old, new = first["backfaces"], second.get("backfaces", ())
    if first["sides"] != second.get("sides") or len(old) != len(new):
        return False
    if sum(new) >= sum(old) or any(b > a for a, b in zip(old, new)):
        return False
    shared = first["exterior"] & second["exterior"]
    if not np.any(shared):
        return False
    return (
        0.0 < candidate["eye_loop_mean_mm"] < base["eye_loop_mean_mm"]
        and candidate["local_foldover_pct"] <= base["local_foldover_pct"]
        and candidate["inverted_normal_pct"] <= base["inverted_normal_pct"]
        and candidate["min_iou_after"] >= base["min_iou_after"]
        and candidate["landmark_mean_mm"] <= base["landmark_mean_mm"]
        and second["per_vert_mm"][shared].mean() < first["per_vert_mm"][shared].mean()
    )


def check_socket_fit(solve, out_arrays):
    """Run at most one alternative solve. Publish only the selected fit's distances."""
    arrays = {}
    verts, report = solve(False, arrays)
    # Ignore speckles below one scanline's worth of visible area. Only
    # closed sources fitted to open rims produce this diagnostic.
    if max(arrays.get("backfaces", ()), default=0) >= _SOCKET_RES:
        alternate = {}
        trial, stats = solve(True, alternate)
        if _better_socket_fit(report, arrays, stats, alternate):
            verts, report, arrays = trial, stats, alternate
            report["warnings"].append("Kept source socket depth to reduce visible backfaces. Check eye clearance.")
    if isinstance(out_arrays, dict):
        out_arrays["per_vert_mm"] = arrays["per_vert_mm"]
    return verts, report
