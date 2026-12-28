# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy VFX Color Science: Macbeth ColorChecker 24 linear calibration, ASC CDL, .cube LUT evaluation, and texture audit rules.

Zero ``bpy`` imports; zero literal color-space names (all OCIO names/checks delegate to ``color_spaces.py``).
"""

import math
from pathlib import Path
import re
import numpy as np

MAX_LUT_FILE_BYTES = 32 * 1024 * 1024  # 32 MB DoS safety cap

# Canonical ColorChecker Classic 24 patch linear sRGB (D65) reflectances (BabelColor measured average, 0..1 linear).
MACBETH_24_LINEAR_SRGB = np.array([
    # Row 1: Natural tones
    [0.1695, 0.0825, 0.0568],  # 01 Dark Skin
    [0.5457, 0.3050, 0.2195],  # 02 Light Skin
    [0.1208, 0.1975, 0.3419],  # 03 Blue Sky
    [0.1070, 0.1529, 0.0561],  # 04 Foliage
    [0.2307, 0.2195, 0.4452],  # 05 Blue Flower
    [0.1384, 0.5089, 0.4019],  # 06 Bluish Green
    # Row 2: Chromatic
    [0.6939, 0.2016, 0.0296],  # 07 Orange
    [0.0802, 0.1046, 0.3916],  # 08 Purplish Blue
    [0.5333, 0.0908, 0.1195],  # 09 Moderate Red
    [0.1119, 0.0437, 0.1413],  # 10 Purple
    [0.3467, 0.5029, 0.0545],  # 11 Yellow Green
    [0.7529, 0.3712, 0.0284],  # 12 Orange Yellow
    # Row 3: Primaries
    [0.0369, 0.0513, 0.3231],  # 13 Blue
    [0.0685, 0.2961, 0.0704],  # 14 Green
    [0.4342, 0.0395, 0.0437],  # 15 Red
    [0.8469, 0.5711, 0.0130],  # 16 Yellow
    [0.4969, 0.0953, 0.3140],  # 17 Magenta
    [0.0080, 0.2462, 0.3916],  # 18 Cyan
    # Row 4: Neutral ramp (White -> Neutral 8 -> Neutral 6.5 -> Neutral 5 [~18% mid-grey] -> Neutral 3.5 -> Black)
    [0.9047, 0.8963, 0.8714],  # 19 White 9.5
    [0.5906, 0.5906, 0.5906],  # 20 Neutral 8
    [0.3564, 0.3564, 0.3564],  # 21 Neutral 6.5
    [0.1845, 0.1845, 0.1845],  # 22 Neutral 5 (~18% grey)
    [0.0887, 0.0887, 0.0887],  # 23 Neutral 3.5
    [0.0319, 0.0319, 0.0319],  # 24 Black 2
], dtype=np.float64)

MACBETH_24_NAMES = (
    "Dark Skin", "Light Skin", "Blue Sky", "Foliage", "Blue Flower", "Bluish Green",
    "Orange", "Purplish Blue", "Moderate Red", "Purple", "Yellow Green", "Orange Yellow",
    "Blue", "Green", "Red", "Yellow", "Magenta", "Cyan",
    "White 9.5", "Neutral 8", "Neutral 6.5", "Neutral 5 (18%)", "Neutral 3.5", "Black 2",
)

# Color sockets that ALWAYS override filename heuristics when fed by an image's Color output.
COLOR_SOCKET_NAMES = frozenset({
    "base color", "color", "emission color", "subsurface color", "sheen tint",
    "coat tint", "specular tint", "tint", "background", "surface",
})

# Shader input sockets (connected from an image's Color output — NOT Alpha!) that indicate linear non-color data.
DATA_SOCKET_NAMES = frozenset({
    "roughness", "metallic", "normal", "bump", "height", "displacement",
    "specular ior level", "anisotropic", "anisotropic rotation",
    "coat weight", "coat roughness", "coat normal", "transmission weight",
    "subsurface weight", "ior", "ao", "ambient occlusion", "cavity", "thickness",
    "mask", "vector", "depth", "z",
})

# Whole-word filename tokens (matched after splitting on non-alphanumeric delimiters) for data maps.
DATA_WORD_TOKENS = frozenset({
    "rough", "roughness", "rgh", "metallic", "metalness", "mtl", "norm", "normal", "nrm",
    "disp", "displace", "displacement", "height", "bump", "bmp", "ao", "occlusion",
    "orm", "arm", "rma", "mask", "opacity", "specular", "spec", "gloss", "glossiness",
    "curvature", "thickness", "stmap", "vector", "depth", "cavity",
})
COLOR_WORD_TOKENS = frozenset({
    "albedo", "basecolor", "base", "diff", "diffuse", "col", "color", "colour", "bc", "emit", "emission",
})

# Legacy export kept for callers importing DATA_FILENAME_TOKENS.
DATA_FILENAME_TOKENS = tuple(f"_{t}" for t in sorted(DATA_WORD_TOKENS))


def srgb_to_linear(rgb):
    """IEC 61966-2-1 exact sRGB EOTF converting encoded ``[0, 1]`` RGB to scene-linear."""
    arr = np.asarray(rgb, dtype=np.float64)
    sign = np.sign(arr)
    mag = np.abs(arr)
    lin = np.where(mag <= 0.04045, mag / 12.92, np.power((mag + 0.055) / 1.055, 2.4))
    return sign * lin


def classify_texture_role(image_name, connected_sockets=()):
    """Infer whether a texture should be ``'data'`` (non-color) or ``'color'`` from Color-output sockets and naming.

    Rules (eliminating albedo false-positives):
    1. If the image's Color output drives any ``COLOR_SOCKET_NAMES`` socket -> ``'color'`` ALWAYS wins.
    2. If the image's Color output drives any ``DATA_SOCKET_NAMES`` socket -> ``'data'``.
    3. Otherwise inspect whole-word filename tokens (split on ``[^a-z0-9]+``). Any explicit color token
       (``diff``, ``albedo``, ``basecolor``, ``col``, ``color``) prevents data misclassification.
    """
    norm_socks = [str(s or "").strip().lower() for s in (connected_sockets or ()) if str(s or "").strip()]
    color_hits = [s for s in norm_socks if s in COLOR_SOCKET_NAMES]
    if color_hits:
        return "color", f"connected to color socket(s): {', '.join(sorted(set(color_hits)))}"
    data_hits = [s for s in norm_socks if s in DATA_SOCKET_NAMES]
    if data_hits:
        return "data", f"connected to data socket(s): {', '.join(sorted(set(data_hits)))}"

    low = str(image_name or "").strip().lower()
    stem = Path(low).stem if "." in low else low
    words = [w for w in re.split(r"[^a-z0-9]+", stem) if w]
    word_set = set(words)
    if word_set & COLOR_WORD_TOKENS:
        return "color", "filename explicitly indicates color/albedo map"
    hit_tokens = sorted(word_set & DATA_WORD_TOKENS)
    if hit_tokens:
        return "data", f"filename token {hit_tokens[0]!r} indicates non-color data map"
    return "color", "color/albedo role"


def solve_macbeth_calibration(observed_rgb, *, reference_rgb=None, ridge=1e-4):
    """Solve exposure EV offset, white-balance gains, and regularized 3x3 linear color matrix.

    Accepts:
    - 24 patches (full ColorChecker Classic 24),
    - 6 patches when ``reference_rgb is None`` (neutral ramp patches 19..24, White -> Black), or
    - Any ``N >= 4`` patches with explicit ``reference_rgb`` of matching shape.
    """
    obs = np.asarray(observed_rgb, dtype=np.float64).reshape(-1, 3)
    n = obs.shape[0]
    if n < 4:
        raise ValueError(f"Macbeth calibration requires at least 4 sampled patches (got {n})")
    if not np.all(np.isfinite(obs)):
        raise ValueError("Macbeth calibration samples contain NaN or Inf values")

    if reference_rgb is not None:
        ref = np.asarray(reference_rgb, dtype=np.float64).reshape(-1, 3)
        if ref.shape != obs.shape:
            raise ValueError(f"Reference shape {ref.shape} does not match observed shape {obs.shape}")
        neutral_obs, neutral_ref = obs, ref
    elif n == 24:
        ref = MACBETH_24_LINEAR_SRGB
        neutral_obs = obs[18:23]  # White -> Neutral 3.5 (exclude black noise floor)
        neutral_ref = ref[18:23]
    elif n == 6:
        ref = MACBETH_24_LINEAR_SRGB[18:24]
        neutral_obs = obs[:5]
        neutral_ref = ref[:5]
    else:
        raise ValueError(
            f"Macbeth calibration without explicit reference_rgb requires 24 (full chart) or 6 (neutral row) patches (got {n})"
        )

    # Step 1: Per-channel neutral gains, factored cleanly into green-anchored exposure_gain * wb_gains (wb[1] == 1.0).
    denom = float(np.sum(neutral_obs * neutral_obs))
    if denom < 1e-12:
        raise ValueError("Observed Macbeth patches are near-zero / black; cannot calibrate exposure")
    ch_gains = np.ones(3, dtype=np.float64)
    fallback_gain = max(1e-4, min(1e4, float(np.sum(neutral_obs * neutral_ref) / denom)))
    for c in range(3):
        cd = float(np.sum(neutral_obs[:, c] ** 2))
        if cd > 1e-12:
            ch_gains[c] = max(1e-4, min(1e4, float(np.sum(neutral_obs[:, c] * neutral_ref[:, c]) / cd)))
        else:
            ch_gains[c] = fallback_gain
    # Green-anchored cinema WB convention: exp_gain = ch_gains[1], wb = ch_gains / exp_gain => exp_gain * wb == ch_gains!
    exp_gain = float(ch_gains[1])
    exp_ev = math.log2(max(exp_gain, 1e-8))
    wb = np.clip(ch_gains / max(exp_gain, 1e-8), 0.1, 10.0)

    # Step 2: Regularized 3x3 linear matrix M such that obs @ M^T ≈ ref (with shrinkage toward diag(ch_gains)).
    if n == 6 and reference_rgb is None:
        # Neutral-only chart cannot identify cross-channel chromatic crosstalk; use exact diagonal WB*exposure matrix.
        mat = np.diag(ch_gains)
    else:
        target_prior = np.diag(ch_gains)
        lam = float(max(0.0, ridge)) * max(1.0, float(np.trace(obs.T @ obs)) / 3.0)
        lhs = obs.T @ obs + lam * np.eye(3, dtype=np.float64)
        rhs = obs.T @ ref + lam * target_prior
        mat = np.linalg.solve(lhs, rhs).T  # row-major 3x3: rgb_out = M @ rgb_in

    pred_after = obs @ mat.T
    rms_before = float(np.sqrt(np.mean((obs - ref) ** 2)))
    rms_after = float(np.sqrt(np.mean((pred_after - ref) ** 2)))

    return {
        "patch_count": int(n),
        "exposure_ev": round(float(exp_ev), 4),
        "exposure_gain": round(float(exp_gain), 6),
        "wb_gains": [round(float(v), 5) for v in wb],
        "channel_gains": [round(float(v), 6) for v in ch_gains],
        "matrix_3x3": [[round(float(v), 6) for v in row] for row in mat],
        "rms_before": round(rms_before, 6),
        "rms_after": round(rms_after, 6),
    }


def _solve_homography_unit_to_quad(corners_uv):
    """Exact 3x3 projective homography mapping unit square ``[(0,0),(1,0),(1,1),(0,1)]`` -> ``corners_uv``."""
    src = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float64)
    dst = np.asarray(corners_uv, dtype=np.float64).reshape(4, 2)
    A = []
    b = []
    for (u, v), (x, y) in zip(src, dst):
        A.append([u, v, 1.0, 0.0, 0.0, 0.0, -x * u, -x * v])
        b.append(x)
        A.append([0.0, 0.0, 0.0, u, v, 1.0, -y * u, -y * v])
        b.append(y)
    h = np.linalg.solve(np.asarray(A, dtype=np.float64), np.asarray(b, dtype=np.float64))
    return np.array([[h[0], h[1], h[2]], [h[3], h[4], h[5]], [h[6], h[7], 1.0]], dtype=np.float64)


def sample_macbeth_grid_from_image(pixels_rgb, corners_uv):
    """Sample 24 ColorChecker patch linear medians from ``(H, W, 3+)`` image via exact 3x3 projective homography.

    ``corners_uv`` order: ``[top_left, top_right, bottom_right, bottom_left]`` in normalized ``[0, 1]`` coords.
    """
    img = np.asarray(pixels_rgb, dtype=np.float64)
    if img.ndim != 3 or img.shape[2] < 3:
        raise ValueError("Expected image array with shape (H, W, 3+)")
    h, w = img.shape[:2]
    H = _solve_homography_unit_to_quad(corners_uv)

    samples = np.zeros((24, 3), dtype=np.float64)
    idx = 0
    for row in range(4):
        for col in range(6):
            u_vals = np.linspace((col + 0.30) / 6.0, (col + 0.70) / 6.0, 5)
            v_vals = np.linspace((row + 0.30) / 4.0, (row + 0.70) / 4.0, 5)
            patch_px = []
            for sv in v_vals:
                for su in u_vals:
                    p = H @ np.array([su, sv, 1.0], dtype=np.float64)
                    pw = p[2] if abs(p[2]) > 1e-12 else 1.0
                    u, v = p[0] / pw, p[1] / pw
                    px = int(np.clip(round(u * (w - 1)), 0, w - 1))
                    py = int(np.clip(round(v * (h - 1)), 0, h - 1))
                    patch_px.append(img[py, px, :3])
            samples[idx] = np.median(np.asarray(patch_px, dtype=np.float64), axis=0)
            idx += 1
    return samples


def apply_asc_cdl(rgb, slope=(1.0, 1.0, 1.0), offset=(0.0, 0.0, 0.0), power=(1.0, 1.0, 1.0), saturation=1.0):
    """Exact ASC CDL v1.2 transform: ``out = clamp(in * slope + offset, 0)^power``, followed by Rec.709 luma sat."""
    arr = np.asarray(rgb, dtype=np.float64)
    sl = np.asarray(slope, dtype=np.float64).reshape(1, 3)
    of = np.asarray(offset, dtype=np.float64).reshape(1, 3)
    pw = np.asarray(power, dtype=np.float64).reshape(1, 3)
    sat = float(saturation)
    orig_shape = arr.shape
    flat = arr.reshape(-1, 3)
    sop = np.power(np.maximum(flat * sl + of, 0.0), pw)
    luma = (0.2126 * sop[:, 0] + 0.7152 * sop[:, 1] + 0.0722 * sop[:, 2])[:, None]
    out = luma + sat * (sop - luma)
    return out.reshape(orig_shape)


def _read_cube_lut(lut_path, *, load_table=False):
    p = Path(lut_path)
    if p.stat().st_size > MAX_LUT_FILE_BYTES:
        raise ValueError(f".cube LUT exceeds maximum allowed size ({MAX_LUT_FILE_BYTES // (1024 * 1024)} MB)")
    title = p.stem
    size_3d = None
    size_1d = None
    domain_min = [0.0, 0.0, 0.0]
    domain_max = [1.0, 1.0, 1.0]
    rows = [] if load_table else None
    data_rows = 0
    with p.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            key = parts[0].upper()
            if key == "TITLE":
                title = line[5:].strip().strip('"')
            elif key == "LUT_3D_SIZE" and len(parts) >= 2:
                size_3d = int(parts[1])
            elif key == "LUT_1D_SIZE" and len(parts) >= 2:
                size_1d = int(parts[1])
            elif key == "DOMAIN_MIN" and len(parts) >= 4:
                domain_min = [float(parts[1]), float(parts[2]), float(parts[3])]
            elif key == "DOMAIN_MAX" and len(parts) >= 4:
                domain_max = [float(parts[1]), float(parts[2]), float(parts[3])]
            elif len(parts) >= 3:
                try:
                    vals = (float(parts[0]), float(parts[1]), float(parts[2]))
                    data_rows += 1
                    if rows is not None:
                        rows.append(vals)
                except ValueError:
                    pass
    if size_3d is not None:
        expected = size_3d ** 3
        if size_3d < 2 or size_3d > 129:
            raise ValueError(f"Unsupported LUT_3D_SIZE: {size_3d}")
        if data_rows < expected:
            raise ValueError(f".cube 3D LUT truncated: expected {expected} entries, found {data_rows}")
        kind, size, needed = "3D", size_3d, expected
    elif size_1d is not None:
        if size_1d < 2 or size_1d > 65536:
            raise ValueError(f"Unsupported LUT_1D_SIZE: {size_1d}")
        if data_rows < size_1d:
            raise ValueError(f".cube 1D LUT truncated: expected {size_1d} entries, found {data_rows}")
        kind, size, needed = "1D", size_1d, size_1d
    else:
        raise ValueError("Not a valid .cube LUT file (missing LUT_3D_SIZE or LUT_1D_SIZE)")
    meta = {
        "title": title,
        "kind": kind,
        "size": int(size),
        "domain_min": domain_min,
        "domain_max": domain_max,
        "entries": int(data_rows),
    }
    if not load_table:
        return meta
    return meta, np.asarray(rows[:needed], dtype=np.float64)


def parse_cube_lut_header(lut_path):
    """Parse an Adobe/Resolve ``.cube`` 1D or 3D LUT file header safely (validates size, cap & domain)."""
    return _read_cube_lut(lut_path, load_table=False)


def apply_cube_lut(rgb, lut_path):
    """Evaluate a genuine 1D or 3D ``.cube`` LUT (trilinear interpolation in R-fastest Adobe order)."""
    meta, table = _read_cube_lut(lut_path, load_table=True)
    arr = np.asarray(rgb, dtype=np.float64)
    orig_shape = arr.shape
    flat = arr.reshape(-1, 3)
    dmin = np.asarray(meta["domain_min"], dtype=np.float64).reshape(1, 3)
    dmax = np.asarray(meta["domain_max"], dtype=np.float64).reshape(1, 3)
    span = np.where(np.abs(dmax - dmin) > 1e-12, dmax - dmin, 1.0)
    t = np.clip((flat - dmin) / span, 0.0, 1.0)
    n = int(meta["size"])

    if meta["kind"] == "1D":
        pos = t * (n - 1)
        i0 = np.floor(pos).astype(np.int32)
        i1 = np.minimum(i0 + 1, n - 1)
        f = pos - i0
        out = np.empty_like(flat)
        for c in range(3):
            out[:, c] = (1.0 - f[:, c]) * table[i0[:, c], c] + f[:, c] * table[i1[:, c], c]
        return out.reshape(orig_shape), meta

    # Adobe .cube 3D order: R varies fastest, then G, then B -> shape (B, G, R, 3).
    cube = table.reshape((n, n, n, 3))
    pos = t * (n - 1)
    r0 = np.floor(pos[:, 0]).astype(np.int32)
    g0 = np.floor(pos[:, 1]).astype(np.int32)
    b0 = np.floor(pos[:, 2]).astype(np.int32)
    r1 = np.minimum(r0 + 1, n - 1)
    g1 = np.minimum(g0 + 1, n - 1)
    b1 = np.minimum(b0 + 1, n - 1)
    fr = (pos[:, 0] - r0)[:, None]
    fg = (pos[:, 1] - g0)[:, None]
    fb = (pos[:, 2] - b0)[:, None]

    c000 = cube[b0, g0, r0]
    c001 = cube[b0, g0, r1]
    c010 = cube[b0, g1, r0]
    c011 = cube[b0, g1, r1]
    c100 = cube[b1, g0, r0]
    c101 = cube[b1, g0, r1]
    c110 = cube[b1, g1, r0]
    c111 = cube[b1, g1, r1]

    c00 = c000 * (1.0 - fr) + c001 * fr
    c01 = c010 * (1.0 - fr) + c011 * fr
    c10 = c100 * (1.0 - fr) + c101 * fr
    c11 = c110 * (1.0 - fr) + c111 * fr
    c0 = c00 * (1.0 - fg) + c01 * fg
    c1 = c10 * (1.0 - fg) + c11 * fg
    out = c0 * (1.0 - fb) + c1 * fb
    return out.reshape(orig_shape), meta
