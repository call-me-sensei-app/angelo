# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/NumPy Bake Cage & Skew math: suffix pair matcher, per-corner ray blend, auto-unskew."""

from __future__ import annotations

import math
import re
import unicodedata

_BLENDER_DUP_RE = re.compile(r"\.\d{3,}$")
_LOW_SUFFIX_RE = re.compile(r"(?:[_\-\s])(low|lo|lp|lowpoly)(?:[_\-\s]\d+)?$", re.IGNORECASE)
_HIGH_SUFFIX_RE = re.compile(r"(?:[_\-\s])(high|hi|hp|highpoly)(?:[_\-\s]\d+)?$", re.IGNORECASE)


def _strip_dup(name: str) -> str:
    return _BLENDER_DUP_RE.sub("", unicodedata.normalize("NFC", str(name or "")).strip())


def match_low_high_names(mesh_names):
    """Match ``_low/_lo/_lp`` meshes to one or more ``_high/_hi/_hp`` meshes (casefolded, .### stripped).

    Never guesses on ambiguity: returns ``pairs``, ``unmatched_low``, ``unmatched_high``, and ``ambiguous``.
    """
    lows: dict[str, list[str]] = {}
    highs: dict[str, list[str]] = {}
    others: list[str] = []

    for nm in sorted(mesh_names):
        clean = _strip_dup(nm)
        ml = _LOW_SUFFIX_RE.search(clean)
        mh = _HIGH_SUFFIX_RE.search(clean)
        if ml:
            stem = clean[: ml.start()].casefold()
            lows.setdefault(stem, []).append(nm)
        elif mh:
            stem = clean[: mh.start()].casefold()
            highs.setdefault(stem, []).append(nm)
        else:
            others.append(nm)

    pairs = []
    ambiguous = []
    unmatched_low = []
    matched_highs = set()

    for stem, low_list in sorted(lows.items()):
        hi_list = highs.get(stem, [])
        if len(low_list) > 1:
            ambiguous.append({"stem": stem, "lows": low_list, "highs": hi_list, "reason": "MULTIPLE_LOWS"})
            continue
        if not hi_list:
            unmatched_low.append(low_list[0])
            continue
        pairs.append({"stem": stem, "low": low_list[0], "highs": list(hi_list)})
        matched_highs.update(hi_list)

    unmatched_high = [h for stem, hs in sorted(highs.items()) for h in hs if h not in matched_highs]
    return {
        "pairs": pairs,
        "unmatched_low": unmatched_low,
        "unmatched_high": unmatched_high,
        "ambiguous": ambiguous,
        "ignored_count": len(others),
    }


def compute_corner_skew_directions_np(smooth_normals, face_normals, skew_weights):
    """Compute exact per-corner ray directions ``normalize((1 - s)*n_smooth + s*n_face)``.

    Operates on per-loop arrays of shape ``(L, 3)`` so hard face normals are NEVER averaged across
    shared vertices (eliminating bevel/cylinder normal skew).
    """
    import numpy as np

    ns = np.asarray(smooth_normals, dtype=np.float64).reshape(-1, 3)
    nf = np.asarray(face_normals, dtype=np.float64).reshape(-1, 3)
    s = np.clip(np.asarray(skew_weights, dtype=np.float64).reshape(-1, 1), 0.0, 1.0)
    blended = (1.0 - s) * ns + s * nf
    norms = np.linalg.norm(blended, axis=1, keepdims=True)
    # Fallback to face normal if anti-parallel cancellation occurs
    safe = np.where(norms > 1e-9, blended / np.maximum(norms, 1e-9), nf)
    sn = np.linalg.norm(safe, axis=1, keepdims=True)
    return (safe / np.maximum(sn, 1e-9)).astype(np.float64)


def compute_auto_unskew_weights_np(vertex_normals, loop_vertex_indices, loop_face_normals, *, angle_thresh_deg=30.0):
    """Detect vertices whose averaged normal diverges sharply from adjacent hard faces -> optimal skew weight."""
    import numpy as np

    vn = np.asarray(vertex_normals, dtype=np.float64).reshape(-1, 3)
    lvi = np.asarray(loop_vertex_indices, dtype=np.int64).reshape(-1)
    lfn = np.asarray(loop_face_normals, dtype=np.float64).reshape(-1, 3)
    n_v = len(vn)
    if n_v == 0 or len(lvi) == 0:
        return np.zeros(n_v, dtype=np.float64), {"skew_flagged_verts": 0, "max_divergence_deg": 0.0}

    dots = np.clip(np.sum(vn[lvi] * lfn, axis=1), -1.0, 1.0)
    angles_deg = np.degrees(np.arccos(dots))

    max_ang = np.zeros(n_v, dtype=np.float64)
    np.maximum.at(max_ang, lvi, angles_deg)

    # Smooth ramp from 0 at 0.5*thresh to 1.0 at thresh (for clean bevel/cap protection)
    t_hi = max(float(angle_thresh_deg), 5.0)
    t_lo = 0.45 * t_hi
    weights = np.clip((max_ang - t_lo) / max(t_hi - t_lo, 1e-6), 0.0, 1.0)
    flagged = int((max_ang >= t_hi).sum())
    return weights, {
        "skew_flagged_verts": flagged,
        "max_divergence_deg": round(float(max_ang.max()), 2) if n_v else 0.0,
        "mean_skew_weight": round(float(weights.mean()), 4) if n_v else 0.0,
    }


def paint_brush_weights_np(vert_positions, current_weights, strokes):
    """Apply smooth radial cubic-falloff brush strokes onto per-vertex weights in [0, 1]."""
    import numpy as np

    pos = np.asarray(vert_positions, dtype=np.float64).reshape(-1, 3)
    w = np.asarray(current_weights, dtype=np.float64).reshape(-1).copy()
    touched = 0
    for st in strokes or ():
        center = np.asarray(st["position"], dtype=np.float64).reshape(3)
        rad = max(float(st.get("radius_m", 0.15)), 1e-5)
        target_val = float(np.clip(st.get("value", 1.0), 0.0, 1.0))
        strength = float(np.clip(st.get("strength", 1.0), 0.0, 1.0))
        d = np.linalg.norm(pos - center[None, :], axis=1)
        mask = d <= rad
        if not mask.any():
            continue
        t = 1.0 - (d[mask] / rad)
        falloff = t * t * (3.0 - 2.0 * t) * strength
        w[mask] = w[mask] * (1.0 - falloff) + target_val * falloff
        touched += int(mask.sum())
    return np.clip(w, 0.0, 1.0), touched


__all__ = (
    "compute_auto_unskew_weights_np",
    "compute_corner_skew_directions_np",
    "match_low_high_names",
    "paint_brush_weights_np",
)
