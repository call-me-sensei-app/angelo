# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Paired eye evidence, profile registration and eyelid deformation in the upright head frame."""

import numpy as np


def _separate_lids(evidence, center, offsets, chin, height, pixel_size, chin_z):
    """Disambiguate two distinct structures above the cheek.

    A thin arch can have a much stronger peak than the eye underneath it.
    Look for a lower, textured band with matching horizontal support, a
    clear gap and a second, thinner arch above it. Otherwise defer to the
    narrow aperture detector, including when the two structures touch.
    """
    rows = np.arange(max(0, int(chin + 0.27 * height)), min(len(evidence), int(chin + 0.65 * height)))
    if len(rows) < 12:
        return {}
    paired = np.minimum(evidence[np.ix_(rows, center - offsets)], evidence[np.ix_(rows, center + offsets)])
    peak = float(np.percentile(paired, 99))
    if not np.isfinite(peak) or peak < 15.0:
        return {}
    # Saturate strong edges. Both a thin lash and the weaker iris below
    # contribute to the span, even in a high contrast drawing.
    strength = np.clip((paired / peak - 0.05) / 0.30, 0.0, 1.0)
    hits = np.flatnonzero(strength.mean(axis=1) >= 0.10)
    bands = np.split(hits, np.flatnonzero(np.diff(hits) > max(2, 0.015 * height)) + 1)
    bands = [b for b in bands if len(b) >= max(2, 0.012 * height)]
    for eye, brow in zip(bands, bands[1:]):
        span = eye[-1] - eye[0] + 1
        if not (0.035 * height <= span <= 0.22 * height and len(eye) >= 0.65 * span):
            continue
        if brow[-1] - brow[0] + 1 > 0.75 * span or brow[0] - eye[-1] > 0.14 * height:
            continue
        cols = np.convolve(strength[eye].mean(axis=0), np.ones(3) / 3, "same")
        shared = (cols >= 0.25 * cols.max()) & (strength[brow].max(axis=0) > 0.20)
        if np.count_nonzero(shared) < len(offsets) / 3:
            continue
        supported = offsets[cols >= 0.25 * cols.max()]
        if len(supported) < 0.70 * (supported[-1] - supported[0] + 1):
            continue
        lo, hi = np.percentile(rows[eye], (10, 90))
        if hi - lo >= supported[-1] - supported[0]:
            continue
        return {
            "eye_z_m": float(chin_z + (0.5 * (lo + hi) - chin) * pixel_size),
            "eye_spacing_m": float((supported[0] + supported[-1]) * pixel_size),
            "eye_width_m": float((supported[-1] - supported[0] + 1) * pixel_size),
            "eye_h_m": float((hi - lo + 1) * pixel_size),
            "eye_conf": round(peak, 2),
        }
    return {}


def _sharp_pair(front):
    return front and front.get("eye_conf", 0.0) >= 15.0


def has_eye_anchor(front):
    """Accept sharp shared edges or two independently supported openings."""
    return bool(front and (_sharp_pair(front) or front.get("paired_lids")))


def _profile_eye_offset(side, luma, mid, aperture):
    """Find one textured band behind the nose bridge, in units of head height."""
    height, bridge = side["hh_px"], side["ry_nasion"]
    rows = np.arange(round(mid - 0.10 * height), round(mid + 0.10 * height) + 1)
    offsets = np.arange(max(2, round(0.02 * height)), round(0.14 * height))
    col = round(side["ant"][bridge])
    if rows[0] < 0 or rows[-1] >= len(luma) or col < offsets[-1] or col >= luma.shape[1]:
        return None
    if not side["valid"][rows].all() or np.any(col - offsets[-1] <= side["post"][rows]):
        return None
    patch = luma[np.ix_(rows, col - offsets)]
    # Horizontal variation over several columns rejects a plain shadow
    # and the profile contour. Avoid using the strongest edge alone.
    step = max(1, round(0.01 * height))
    texture = np.percentile(np.abs(patch[:, step:] - patch[:, :-step]), 90, axis=1)
    background, peak = np.median(texture), texture.max()
    if not np.isfinite(peak) or peak < max(0.035, 3 * background):
        return None
    hits = np.flatnonzero(texture >= max(2 * background, 0.35 * peak))
    candidates = []
    for run in np.split(hits, np.flatnonzero(np.diff(hits) > 2) + 1):
        if len(run) < max(3, 0.015 * height):
            continue
        first, last = run[0], run[-1]
        span = (last - first + 1) / height
        if first == 0 or last == len(rows) - 1 or not 0.45 * aperture <= span <= 1.8 * aperture:
            continue
        row = np.average(rows[run], weights=texture[run])
        if not (side["ry_nose"] + 0.04 * height < row < bridge):
            continue
        if rows[first] <= side["ry_nose"] or rows[last] >= bridge + 0.02 * height:
            continue
        if abs(row - mid) <= min(0.07, aperture) * height:
            candidates.append((row - mid) / height)
    return candidates[0] if len(candidates) == 1 else None


def _profile_lip_offset(side, luma, level):
    """Follow the profile inward and require a crease darker than both lips."""
    height, chin = side["hh_px"], side["ry_men"]
    mid, half = chin + round(level * height), round(0.045 * height)
    rows = np.arange(mid - half, mid + half + 1)
    if rows[0] < 0 or rows[-1] >= len(luma) or not side["valid"][rows].all():
        return None
    cols = np.rint(side["ant"][rows]).astype(int)
    depths = np.arange(2, max(5, round(0.055 * height)))
    if cols.min() < depths[-1] or cols.max() >= luma.shape[1] or np.any(cols - depths[-1] <= side["post"][rows]):
        return None
    patch = luma[rows[:, None], cols[:, None] - depths]
    light = np.minimum(np.median(patch[:2], axis=0), np.median(patch[-2:], axis=0))
    contrast = np.maximum(light - patch, 0.0).mean(axis=1)
    i = np.argmax(contrast)
    if i < 2 or i >= len(rows) - 2 or rows[i] >= side["ry_subnas"]:
        return None
    if not np.isfinite(contrast[i]) or contrast[i] < max(0.04, 2 * np.median(contrast)):
        return None
    return (rows[i] - chin) / height - level


def register_profile(front, side, luma):
    """Reconcile vertical registration without changing the eye-to-mouth spacing."""
    if not side or luma is None or side["hh_px"] < 80 or not has_eye_anchor(front):
        return {}
    if not front.get("mouth_curve") or not front.get("eye_h_m") or front.get("eye_z_m") is None:
        return {}
    height = side["hh_m"]
    if height <= 0.0 or luma.shape != (side["res"], side["res"]):
        return {}
    aperture = front["eye_h_m"] / height
    mid = side["ry_men"] + (front["eye_z_m"] - side["z_men"]) * side["hh_px"] / height
    eye = _profile_eye_offset(side, luma, mid, aperture)
    if eye is None:
        return {}
    level, rise, radius = front["mouth_curve"]
    lip = _profile_lip_offset(side, luma, level)
    if lip is None or eye * lip <= 0.0 or abs(eye - lip) > 0.5 * aperture:
        return {}
    # Split only the displacement supported by both features between the
    # two views. A disagreement about scale or expression stays local.
    shift = 0.5 * np.copysign(min(abs(eye), abs(lip)), eye)
    return {"eye_z_m": float(front["eye_z_m"] + shift * height),
            "mouth_curve": (float(level + shift), rise, radius)}


def _lid_span(strip, radius, step, height):
    """Find a continuous arch with both light and dark detail inside it."""
    core = strip[step:-step]
    # Test against skin on BOTH sides. A hair edge or a change in
    # illumination can have a strong gradient but no local minimum.
    skin = np.minimum(np.median(strip[:step], axis=0), np.median(strip[-step:], axis=0))
    dip = skin - np.percentile(core, 5, axis=0)
    contrast = float(np.percentile(dip, 90))
    curvature = strip[1:-1] - 0.5 * (strip[:-2] + strip[2:])
    noise = np.median(np.abs(curvature - np.median(curvature)))
    threshold = max(0.035, 4.0 * noise, 0.40 * contrast)
    hits = np.flatnonzero(dip >= threshold)
    if not len(hits):
        return None
    run = max(np.split(hits, np.flatnonzero(np.diff(hits) > max(1, round(0.008 * height))) + 1), key=len)
    width = run[-1] - run[0] + 1
    if width < 2 * radius or len(run) < 0.8 * width:
        return None
    # A solid brow has little horizontal variation. Require a sustained
    # dark core and neighbouring highlights on several of the same rows.
    relief = skin[run] - core[:, run]
    dark = np.mean(relief >= threshold, axis=1)
    light = np.mean(relief < 0.5 * threshold, axis=1)
    if np.count_nonzero((dark >= 0.25) & (light >= 0.15)) < max(2, 0.5 * radius):
        return None
    return 0.5 * (run[0] + run[-1]), width


def _verify_lids(band, luma, center, offsets, chin, height, pixel_size, chin_z):
    """Recover weak paired edges lost to slight roll or a textured background."""
    if luma is None or not band or has_eye_anchor(band) or pixel_size <= 0.0:
        return band
    row = round(chin + (band["eye_z_m"] - chin_z) / pixel_size)
    radius = max(2, round(0.65 * band["eye_h_m"] / pixel_size))
    step = max(2, round(0.018 * height))
    lo, hi = row - radius - step, row + radius + step + 1
    if lo < 0 or hi > len(luma):
        return band
    spans = [_lid_span(luma[lo:hi, center + sign * offsets], radius, step, height) for sign in (-1, 1)]
    if None in spans:
        return band
    centers, widths = np.asarray(spans).T
    width = widths.mean()
    mid = offsets[0] + centers.mean()
    if (np.ptp(widths) > 0.35 * width or np.ptp(centers) > 0.35 * width
            or abs(mid - 0.5 * band["eye_spacing_m"] / pixel_size) > 0.25 * width):
        return band
    return dict(band, paired_lids=True, eye_spacing_m=float(2 * mid * pixel_size),
                eye_width_m=float(width * pixel_size))


def measure_eye_band(evidence, mid_x, chin, height, half_width, pixel_size, chin_z, *, luma=None):
    """Measure the supported *band* on both sides of the nose, in world units.

    A single strongest pixel often lies on a brow, the inner canthus or a
    reflection. Require matching horizontal extent and sustained vertical
    support. Clip the radial window against both borders for off-axis crops.
    """
    if evidence is None or half_width <= 0.0:
        return {}
    center = int(round(mid_x))
    start = max(1, int(0.18 * half_width))
    stop = min(int(0.82 * half_width) + 1, center + 1, evidence.shape[1] - center)
    offsets = np.arange(start, stop)
    rows = np.arange(int(chin + 0.37 * height), min(int(chin + 0.61 * height) + 1, len(evidence)))
    if len(offsets) < 6 or len(rows) < 6:
        return {}
    narrow = _compact_band(evidence, rows, center, offsets, chin, height, half_width, pixel_size, chin_z)
    separate = _separate_lids(evidence, center, offsets, chin, height, pixel_size, chin_z)
    if not separate:
        return _verify_lids(narrow, luma, center, offsets, chin, height, pixel_size, chin_z)
    if not narrow:
        return separate
    # Compact outlines give more precise corners when the responses
    # agree. Only override an isolated arch or partial opening.
    if (abs(narrow["eye_z_m"] - separate["eye_z_m"]) <= 0.25 * separate["eye_h_m"]
            and narrow["eye_h_m"] >= 0.6 * separate["eye_h_m"]):
        return narrow
    return separate


def _compact_band(evidence, rows, center, offsets, chin, height, half_width, pixel_size, chin_z):
    paired = np.minimum(evidence[np.ix_(rows, center - offsets)], evidence[np.ix_(rows, center + offsets)])
    peak = float(np.percentile(paired, 99))
    if not np.isfinite(peak) or peak < 3.0:
        return {}
    strength = np.clip((paired / peak - 0.16) / 0.56, 0.0, 1.0)
    window = min(len(rows), 2 * max(1, round(0.015 * height)) + 1)
    support = np.convolve(strength.mean(axis=1), np.ones(window) / window, "same")
    best = int(np.argmax(support))
    if support[best] <= 0.0:
        return {}
    band = np.abs(rows - rows[best]) <= max(2, int(0.04 * height))
    row_weights = strength[band].sum(axis=1)
    # Start at the best sustained response to avoid a taller isolated brow.
    peak_row = best - np.flatnonzero(band)[0]
    strong = row_weights >= 0.45 * row_weights.max()
    hits = np.flatnonzero(strong)
    if len(hits) < 2:
        return {}
    lo = hi = hits[np.argmin(np.abs(hits - peak_row))]
    while lo > 0 and strong[lo - 1]:
        lo -= 1
    while hi + 1 < len(strong) and strong[hi + 1]:
        hi += 1
    # Flat fills have two outlines with only the eye corners between them.
    outlines = False
    if hi - lo < 2 and hits[0] < peak_row < hits[-1]:
        lower, upper = hits[hits <= peak_row][-1], hits[hits >= peak_row][0]
        if row_weights[lower:upper + 1].min() >= 1.0:
            lo, hi = lower, upper
            outlines = True
    if hi - lo < 2 or (not outlines and support[best] < 0.18):
        return {}
    signal = strength[band][lo:hi + 1]
    # With hollow outlines only the corners span every row. Measure the
    # common width of the two lids independently of their separation.
    cols = np.minimum(signal[0], signal[-1]) if outlines else signal.sum(axis=0)
    span = offsets[cols >= 0.30 * cols.max()]
    # Drop disjoint nose-bridge highlights. Allow one missed sample inside a lid.
    span = max(np.split(span, np.flatnonzero(np.diff(span) > 2) + 1), key=len)
    if len(span) < max(3, 0.20 * half_width) or len(span) < 0.60 * (span[-1] - span[0] + 1):
        return {}
    row = np.average(rows[band][lo:hi + 1], weights=signal.sum(axis=1))
    return {
        "eye_z_m": float(chin_z + (row - chin) * pixel_size),
        "eye_spacing_m": float((span[0] + span[-1]) * pixel_size),
        "eye_width_m": float((span[-1] - span[0] + 1) * pixel_size),
        "eye_h_m": float((hi - lo + 1) * pixel_size),
        "eye_conf": round(peak, 2),
    }


def eye_rims(verts, edges, cavities, ears, side, pivot_x):
    """Return only exterior neighbours of the eye pockets, excluding mouth and ear folds."""
    height = side["z_crown"] - side["z_men"]
    eye = (cavities & ~ears & (verts[:, 1] < side["y_cerv"])
           & (verts[:, 2] > side["z_nose"] + 0.05 * height)
           & (verts[:, 2] < side["z_men"] + 0.68 * height)
           & (np.abs(verts[:, 0] - pivot_x) > 0.05 * height))
    rim = np.zeros(len(verts), dtype=bool)
    u, v = edges.T
    rim[u[eye[v]]] = True
    rim[v[eye[u]]] = True
    return rim & ~cavities & ~ears


def height_anchor(front, side):
    """Prefer a supported opening. Fall back to the profile bridge."""
    height = side["z_crown"] - side["z_men"]
    if front and front.get("eye_z_m") is not None and height > 0:
        z = front["eye_z_m"]
        agrees = abs(z - side.get("z_nasion", np.inf)) < 0.07 * height
        if 0.30 <= (z - side["z_men"]) / height <= 0.60 and (agrees or has_eye_anchor(front)):
            return float(z)
    if "z_nasion" in side:
        return float(side["z_nasion"]) + 0.03 * height
    return None


def supported_rims(verts, fitted, edges, cavities, ears, side, front, pivot_x, lock, pins):
    """Track a sharp pair only if the adapted rims agree to one working pixel."""
    if not side or not _sharp_pair(front) or not front.get("eye_width_m"):
        return None
    pixel = side["w_px"]
    if pixel <= 0.0 or front.get("eye_z_m") is None or not front.get("eye_spacing_m"):
        return None
    # Classify on the original pockets, before their offsets change the mask.
    rim = eye_rims(verts, edges, cavities, ears, side, pivot_x)
    if np.any(lock[rim] > 0.0) or any(rim[i] for i, _, _ in pins):
        return None
    x = fitted[rim, 0] - pivot_x
    if min(np.count_nonzero(x > 0.0), np.count_nonzero(x < 0.0)) < 6:
        return None
    center = np.mean(np.percentile(np.abs(x), (3, 97)))
    height = np.mean(np.percentile(fitted[rim, 2], (5, 95)))
    if abs(center - 0.5 * front["eye_spacing_m"]) > pixel or abs(height - front["eye_z_m"]) > pixel:
        return None
    return np.flatnonzero(rim), pixel


def add_rim_terms(H, rhs, tracking, verts, rest, lam):
    """Resist drift beyond raster uncertainty in the front view. Leave depth free."""
    if tracking is None:
        return
    indices, pixel = tracking
    for axis in (0, 2):
        delta = rest[indices, axis] - verts[indices, axis]
        weight = 0.5 * lam * np.clip(1.0 - pixel / np.maximum(np.abs(delta), pixel), 0.0, 1.0)
        H[indices, axis, axis] += weight
        rhs[indices, axis] += weight * delta


def fit_eye_rims(verts, edges, cavities, ears, side, front, pivot_x, lock):
    """Move lids and the recessed pocket together without changing midline or profile depth."""
    if not has_eye_anchor(front) or not front.get("eye_width_m"):
        return verts
    height = side["z_crown"] - side["z_men"]
    rim = eye_rims(verts, edges, cavities, ears, side, pivot_x)
    x = verts[:, 0] - pivot_x
    if height <= 0.0 or min(np.count_nonzero(rim & (x * s > 0.0)) for s in (-1, 1)) < 6:
        return verts
    inner, outer = np.percentile(np.abs(x[rim]), (3, 97))
    lower, upper = np.percentile(verts[rim, 2], (5, 95))
    width, opening = outer - inner, upper - lower
    if not (0.055 * height < width < 0.32 * height and 0.01 * height < opening < 0.22 * height):
        return verts
    cx, cz = 0.5 * (inner + outer), 0.5 * (lower + upper)
    dx, dz = np.abs(x) - cx, verts[:, 2] - cz
    dy = verts[:, 1] - np.median(verts[rim, 1])
    # Keep a margin for the inner corner beside the nose and the outer
    # corner beside the temple when the new spacing changes substantially.
    shift_x = np.clip(0.5 * front["eye_spacing_m"] - cx, -0.40 * inner, 0.22 * width)
    shift_z = np.clip(front["eye_z_m"] - cz, -0.035 * height, 0.035 * height)
    scale_x = np.clip(front["eye_width_m"] / width, 0.82, 1.18)
    scale_z = np.clip(front["eye_h_m"] / opening, 0.62, min(2.0, 1.0 + 0.085 * height / opening))
    # Fade outside the aperture rather than squeezing just the visible rim.
    rx = np.maximum(np.abs(dx) - 0.50 * width, 0.0) / (0.10 * height)
    rz = np.maximum(np.abs(dz) - 0.55 * opening, 0.0) / (0.105 * height)
    weight = np.exp(-(rx ** 2 + rz ** 2 + (dy / (0.21 * height)) ** 2))
    weight *= np.clip(np.abs(x) / max(inner, 1e-6), 0.0, 1.0) * (1.0 - lock) * ~ears
    out = verts.copy()
    out[:, 0] += weight * np.sign(x) * (shift_x + (scale_x - 1.0) * dx)
    out[:, 2] += weight * (shift_z + (scale_z - 1.0) * dz)
    return out
