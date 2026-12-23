# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 5-zone anatomical segmentation, oral/ocular barriers & biometric facial hair solver.

Preserves Angelo's existing scalp ``growth_zone_id`` (0=bangs, 1=left, 2=right, 3=crown, 4=nape)
untouched and introduces a dedicated semantic ``hair_region_id`` aligned 1:1 to UE5 Groom groups:
  0 = head_hair, 1 = mustache, 2 = beard, 3 = stubble, 4 = eyebrows.

Implements:
- Explicit head-local frame ``(right, forward, up)`` so full beards cannot flip facing inference.
- Relaxed under-jaw normal threshold (``n_z > -0.95``) for facial hair while excluding inward
  oral-cavity triangles, mouth slit vermilion lips, and ocular openings.
- Biometric facial hair generators with FUE acute-angle root emergence ``d = cos(theta)*t + sin(theta)*n``
  (``theta in [15 deg, 38 deg]``): row-graded mustache splay from philtrum, mandibular beard volume,
  short cheek/neck stubble, and supra-orbital herringbone eyebrow fans.
"""

import math

import numpy as np

from .mesh_to_hair_field import _ray_hits_hair_shell, _tri_geometry
from .mesh_to_hair_split import SpatialGrid3D

REGION_IDS = {
    "head_hair": 0,
    "mustache": 1,
    "beard": 2,
    "stubble": 3,
    "eyebrows": 4,
}
REGION_NAMES = ("head_hair", "mustache", "beard", "stubble", "eyebrows")


def estimate_head_frame(scalp_verts, scalp_tris, *, facing_axis="AUTO", landmarks=None):
    """Build an orthonormal head-local frame ``{origin, right, forward, up, head_w, head_h, top_z, chin_z}``.

    When ``facing_axis`` is explicit (e.g. ``"-Y"``) or landmarks are provided, never relies on
    uncovered-skin heuristics (which a heavy beard can bias).
    """
    sv = np.asarray(scalp_verts, dtype=np.float64)
    st = np.asarray(scalp_tris, dtype=np.int32)
    s_min, s_max = sv.min(axis=0), sv.max(axis=0)
    s_span = np.maximum(s_max - s_min, 1e-4)
    top_z = float(s_max[2])
    upper = sv[sv[:, 2] >= top_z - 0.35 * s_span[2]]
    if len(upper) < 8:
        upper = sv
    head_w = float(max(upper[:, 0].max() - upper[:, 0].min(), upper[:, 1].max() - upper[:, 1].min(), 1e-4))
    bust_aspect = float(s_span[2] / max(head_w, 1e-4))
    chin_z = (top_z - 1.28 * head_w) if bust_aspect > 1.45 else float(s_min[2])
    head_h = max(top_z - chin_z, 0.8 * head_w)
    head_pts = sv[sv[:, 2] >= chin_z]
    if len(head_pts) < 12:
        head_pts = sv
    origin = np.array([float(np.median(head_pts[:, 0])), float(np.median(head_pts[:, 1])), chin_z + 0.55 * head_h])

    up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    axis_map = {
        "-Y": np.array([0.0, -1.0, 0.0]),
        "+Y": np.array([0.0, 1.0, 0.0]),
        "+X": np.array([1.0, 0.0, 0.0]),
        "-X": np.array([-1.0, 0.0, 0.0]),
    }
    fa = str(facing_axis or "AUTO").upper()
    if fa in axis_map:
        forward = axis_map[fa].copy()
    elif isinstance(landmarks, dict) and "NOSE_TIP" in landmarks and "EYE_L" in landmarks and "EYE_R" in landmarks:
        nose = np.asarray(landmarks["NOSE_TIP"], dtype=np.float64)
        eye_mid = 0.5 * (np.asarray(landmarks["EYE_L"], dtype=np.float64) + np.asarray(landmarks["EYE_R"], dtype=np.float64))
        v = nose - eye_mid
        v[2] = 0.0
        n = float(np.linalg.norm(v))
        forward = (v / n) if n > 1e-6 else np.array([0.0, -1.0, 0.0])
    else:
        # Nose-prominence test along +-Y around eye-to-mouth band (immune to full beard/hair).
        mid_band = head_pts[(head_pts[:, 2] >= chin_z + 0.35 * head_h) & (head_pts[:, 2] <= chin_z + 0.65 * head_h)]
        if len(mid_band) >= 16:
            cx = float(np.median(mid_band[:, 0]))
            core = mid_band[np.abs(mid_band[:, 0] - cx) <= 0.12 * head_w]
            cheek = mid_band[(np.abs(mid_band[:, 0] - cx) > 0.16 * head_w) & (np.abs(mid_band[:, 0] - cx) <= 0.34 * head_w)]
            if len(core) >= 4 and len(cheek) >= 4:
                prom_neg = float(np.percentile(cheek[:, 1], 10) - np.percentile(core[:, 1], 5))
                prom_pos = float(np.percentile(core[:, 1], 95) - np.percentile(cheek[:, 1], 90))
                forward = np.array([0.0, -1.0, 0.0]) if prom_neg >= prom_pos else np.array([0.0, 1.0, 0.0])
            else:
                forward = np.array([0.0, -1.0, 0.0])
        else:
            forward = np.array([0.0, -1.0, 0.0])

    right = np.cross(forward, up)
    rn = float(np.linalg.norm(right))
    right = (right / rn) if rn > 1e-8 else np.array([1.0, 0.0, 0.0])
    forward = np.cross(up, right)
    return {
        "origin": origin,
        "right": right,
        "forward": forward,
        "up": up,
        "head_w": head_w,
        "head_h": head_h,
        "top_z": top_z,
        "chin_z": chin_z,
        "landmarks": dict(landmarks) if isinstance(landmarks, dict) else {},
    }


def _build_exclusion_mask(centroids, normals, frame):
    """Build oral-cavity, vermilion-lip, ocular, and inward-facing triangle exclusion mask."""
    rel = centroids - frame["origin"][None, :]
    x = rel @ frame["right"]
    y = rel @ frame["forward"]
    z_norm = (centroids[:, 2] - frame["chin_z"]) / max(frame["head_h"], 1e-4)
    hw = frame["head_w"]

    # Oral-cavity / mouth slit barrier: centered around z_norm ~ 0.24..0.33, |x| < 0.24*hw, front half.
    lm = frame.get("landmarks") or {}
    if "LIP_UPPER" in lm and "LIP_LOWER" in lm:
        z_mouth = 0.5 * (float(lm["LIP_UPPER"][2]) + float(lm["LIP_LOWER"][2]))
        z_m_norm = (z_mouth - frame["chin_z"]) / max(frame["head_h"], 1e-4)
    else:
        z_m_norm = 0.27
    mouth_half_w = 0.23 * hw
    mouth_band = (np.abs(z_norm - z_m_norm) <= 0.042) & (np.abs(x) <= mouth_half_w) & (y > 0.12 * hw)

    # Inward-facing triangles near mouth/eyes (oral interior / eye sockets).
    rad = centroids - frame["origin"][None, :]
    rad_n = rad / np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-8)
    inward = np.sum(normals * rad_n, axis=1) < -0.15
    oral_interior = inward & (z_norm >= 0.14) & (z_norm <= 0.42) & (y > 0.0)

    # Eye openings (two mirrored ovals around z_norm ~ 0.55, |x| ~ 0.22*hw).
    eye_z = 0.55
    eye_band = (np.abs(z_norm - eye_z) <= 0.055) & (np.abs(np.abs(x) - 0.21 * hw) <= 0.11 * hw) & (y > 0.18 * hw)

    # Nostril openings (narrow band just below nose tip).
    nostril_band = (np.abs(z_norm - 0.39) <= 0.032) & (np.abs(x) <= 0.10 * hw) & (y > 0.24 * hw) & (normals[:, 2] < -0.35)

    return mouth_band | oral_interior | eye_band | nostril_band


def classify_facial_hair_zones(scalp_verts, scalp_tris, hair_verts, hair_tris, frame, *,
                               enabled_regions=REGION_NAMES, stubble_margin=0.045):
    """Classify skin triangles into 5 semantic hair regions (``-1`` = bare skin, ``0..4`` = regions).

    Relaxed under-jaw normals (``n_z > -0.95``) capture chin/mandibular beards while enforcing
    oral-cavity, vermilion lip, eye, and nostril exclusion barriers.
    """
    sv = np.asarray(scalp_verts, dtype=np.float64)
    st = np.asarray(scalp_tris, dtype=np.int32)
    hv = np.asarray(hair_verts, dtype=np.float64)
    ht = np.asarray(hair_tris, dtype=np.int32)
    enabled = {str(r).lower() for r in (enabled_regions or REGION_NAMES)}

    centroids, normals, areas = _tri_geometry(sv, st)
    valid = areas > 1e-10
    rad = centroids - frame["origin"][None, :]
    if np.any(valid) and float(np.mean(np.sum(normals[valid] * rad[valid], axis=1))) < 0.0:
        normals = -normals

    excl = _build_exclusion_mask(centroids, normals, frame)
    rel = centroids - frame["origin"][None, :]
    x = rel @ frame["right"]
    y = rel @ frame["forward"]
    z_norm = (centroids[:, 2] - frame["chin_z"]) / max(frame["head_h"], 1e-4)
    hw = frame["head_w"]

    # Hair-shell coverage (raycast + proximity) on all non-excluded head faces (including under-jaw).
    head_cand = valid & (~excl) & (centroids[:, 2] >= frame["chin_z"] - 0.12 * hw) & (normals[:, 2] > -0.95)
    cand_idx = np.flatnonzero(head_cand)
    covered = np.zeros(len(st), dtype=bool)
    if len(cand_idx) > 0 and len(ht) > 0:
        hits = _ray_hits_hair_shell(centroids[cand_idx], normals[cand_idx], hv, ht, max_dist=0.35 * hw, hit_tol=0.04)
        covered[cand_idx[hits]] = True
        if np.count_nonzero(covered) < max(6, int(0.04 * len(cand_idx))):
            h_grid = SpatialGrid3D(hv)
            _, dists = h_grid.query_batch_nearest(centroids[cand_idx])
            covered[cand_idx[dists <= 0.14 * hw]] = True

    region = np.full(len(st), -1, dtype=np.int32)

    # 4: Eyebrows (supra-orbital arch: z_norm 0.60..0.70, |x| 0.06..0.38*hw, front-facing).
    if "eyebrows" in enabled:
        brow_geo = head_cand & (z_norm >= 0.59) & (z_norm <= 0.71) & (np.abs(x) >= 0.05 * hw) & (np.abs(x) <= 0.40 * hw) & (y > 0.18 * hw)
        region[brow_geo & covered] = REGION_IDS["eyebrows"]

    # 1: Mustache (upper lip philtrum to commissures: z_norm 0.30..0.40, |x| <= 0.32*hw, front).
    if "mustache" in enabled:
        must_geo = head_cand & (z_norm >= 0.295) & (z_norm <= 0.405) & (np.abs(x) <= 0.33 * hw) & (y > 0.14 * hw) & (normals[:, 2] > -0.55)
        region[must_geo & covered] = REGION_IDS["mustache"]

    # 2: Beard (chin, jaw, lower cheeks, under-jaw: z_norm -0.05..0.46, front/side, below cheeks).
    if "beard" in enabled:
        beard_geo = head_cand & (z_norm >= -0.05) & (z_norm <= 0.46) & (y > -0.15 * hw) & (region < 0)
        # Exclude upper nose bridge and mid-cheek above jaw line.
        not_nose = ~((z_norm > 0.34) & (np.abs(x) < 0.26 * hw) & (y > 0.22 * hw))
        region[beard_geo & not_nose & covered] = REGION_IDS["beard"]

    # 3: Stubble (transitional cheek/neck border around beard/mustache, or standalone lower-face band).
    if "stubble" in enabled:
        has_facial = (region == REGION_IDS["beard"]) | (region == REGION_IDS["mustache"])
        if np.any(has_facial):
            f_grid = SpatialGrid3D(centroids[has_facial])
            _, d_fac = f_grid.query_batch_nearest(centroids)
            stub_band = (
                head_cand & (region < 0) & (z_norm >= 0.0) & (z_norm <= 0.50)
                & (y > -0.12 * hw) & (d_fac <= float(stubble_margin) * hw * 2.5)
                & (~((z_norm > 0.36) & (np.abs(x) < 0.20 * hw)))
            )
            region[stub_band] = REGION_IDS["stubble"]
        else:
            # Standalone stubble request (e.g., enabled_regions=['STUBBLE']): seed lower cheeks, jaw & chin.
            stub_solo = (
                head_cand & (region < 0) & (z_norm >= 0.02) & (z_norm <= 0.44)
                & (y > -0.10 * hw) & (~((z_norm > 0.34) & (np.abs(x) < 0.22 * hw) & (y > 0.20 * hw)))
            )
            covered_stub = stub_solo & covered
            region[covered_stub if np.any(covered_stub) else stub_solo] = REGION_IDS["stubble"]

    # 0: Head hair (cranium, crown, temples, back/nape — not already claimed by facial hair).
    if "head_hair" in enabled:
        scalp_geo = head_cand & (region < 0) & (
            (z_norm >= 0.66) | ((z_norm >= 0.32) & (y <= 0.12 * hw)) | ((z_norm >= 0.45) & (np.abs(x) >= 0.34 * hw))
        )
        region[scalp_geo & covered] = REGION_IDS["head_hair"]

    return {
        "region_ids": region,
        "centroids": centroids,
        "normals": normals,
        "areas": areas,
        "excluded_mask": excl,
        "covered_mask": covered,
    }


def _fue_direction(tangent, normal, emergence_deg):
    """FUE acute-angle root emergence ``d = cos(theta)*t + sin(theta)*n`` relative to tangent plane."""
    t_proj = tangent - float(np.dot(tangent, normal)) * normal
    tn = float(np.linalg.norm(t_proj))
    t_unit = (t_proj / tn) if tn > 1e-8 else np.array([0.0, 0.0, -1.0])
    th = math.radians(float(np.clip(emergence_deg, 10.0, 75.0)))
    d = math.cos(th) * t_unit + math.sin(th) * normal
    dn = float(np.linalg.norm(d))
    return (d / dn) if dn > 1e-8 else normal


def generate_facial_region_strands(scalp_verts, scalp_tris, zone_info, frame, *,
                                   region_name, strand_count=96, segments=6,
                                   hair_verts=None, base_color=(0.14, 0.09, 0.06), seed=23):
    """Generate biometric strands for one facial region (``mustache``, ``beard``, ``stubble``, ``eyebrows``)."""
    rid = REGION_IDS[region_name]
    mask = zone_info["region_ids"] == rid
    tri_idx = np.flatnonzero(mask)
    if len(tri_idx) == 0 or strand_count <= 0:
        return {
            "strands": np.zeros((0, segments, 3), dtype=np.float64),
            "region_ids": np.zeros(0, dtype=np.int32),
            "strand_colors": np.zeros((0, 3), dtype=np.float64),
            "strand_radii": np.zeros(0, dtype=np.float64),
            "root_uvs": np.zeros((0, 2), dtype=np.float64),
        }

    sv = np.asarray(scalp_verts, dtype=np.float64)
    st = np.asarray(scalp_tris, dtype=np.int32)
    areas = zone_info["areas"][tri_idx]
    cdf = np.cumsum(areas)
    cdf /= max(float(cdf[-1]), 1e-12)
    rng = np.random.default_rng(int(seed) + rid * 97)
    cnt = int(strand_count)
    picks = tri_idx[np.minimum(np.searchsorted(cdf, (np.arange(cnt) + rng.random(cnt)) / cnt), len(tri_idx) - 1)]

    r1 = np.sqrt(rng.random(cnt))
    r2 = rng.random(cnt)
    roots = (
        sv[st[picks, 0]] * (1.0 - r1)[:, None]
        + sv[st[picks, 1]] * (r1 * (1.0 - r2))[:, None]
        + sv[st[picks, 2]] * (r1 * r2)[:, None]
    )
    rnrms = zone_info["normals"][picks]
    hw = frame["head_w"]
    right, fwd, up = frame["right"], frame["forward"], frame["up"]
    orig = frame["origin"]
    h_grid = SpatialGrid3D(hair_verts) if (hair_verts is not None and len(hair_verts) > 0) else None

    strands = np.zeros((cnt, segments, 3), dtype=np.float64)
    radii = np.zeros(cnt, dtype=np.float64)
    root_uvs = np.zeros((cnt, 2), dtype=np.float64)

    for i in range(cnt):
        root = roots[i]
        nrm = rnrms[i]
        rel = root - orig
        x = float(np.dot(rel, right))
        z_norm = (root[2] - frame["chin_z"]) / max(frame["head_h"], 1e-4)
        sx = 1.0 if x >= 0.0 else -1.0

        # Compute normalized face UV for groom_root_uv.
        root_uvs[i, 0] = float(np.clip(0.5 + x / max(hw * 1.1, 1e-4), 0.0, 1.0))
        root_uvs[i, 1] = float(np.clip(z_norm, 0.0, 1.0))

        # Estimate local shell thickness if sculpted facial hair mesh is supplied.
        shell_thick = 0.0
        if h_grid is not None:
            _, dd = h_grid.query_k(root, k=3)
            shell_thick = float(np.median(dd))

        if region_name == "mustache":
            # Row-graded upper lip: high follicles near nostrils shorter (38-55%), lower fuller, lateral splay 0..36 deg.
            row_t = float(np.clip((0.40 - z_norm) / 0.10, 0.0, 1.0))
            splay = math.radians(36.0 * min(1.0, abs(x) / max(0.28 * hw, 1e-4)))
            tang = -up * math.cos(splay) + (right * sx) * math.sin(splay)
            length = max(0.012, min(0.048, (0.014 + 0.020 * row_t + 0.45 * shell_thick) * rng.uniform(0.85, 1.15)))
            d0 = _fue_direction(tang, nrm, emergence_deg=22.0 + 10.0 * row_t)
            grav_w = 0.35
            rad = 0.00075
        elif region_name == "beard":
            # Mandibular + mentalis downward fullness following jaw contour.
            jaw_t = float(np.clip((0.44 - z_norm) / 0.42, 0.0, 1.0))
            tang = -up * 0.85 - fwd * 0.15 + (right * sx) * 0.18
            length = max(0.018, min(0.11, (0.018 + 0.032 * jaw_t + 0.65 * shell_thick) * rng.uniform(0.82, 1.18)))
            d0 = _fue_direction(tang, nrm, emergence_deg=24.0 + 12.0 * jaw_t)
            grav_w = 0.50
            rad = 0.00085
        elif region_name == "stubble":
            tang = -up * 0.70 + (right * sx) * 0.30
            length = float(rng.uniform(0.0018, 0.0042))
            d0 = _fue_direction(tang, nrm, emergence_deg=48.0)
            grav_w = 0.05
            rad = 0.00055
        else:  # eyebrows
            # Supra-orbital herringbone fan: medial upward tilt -> lateral temporal sweep.
            lat_t = float(np.clip((abs(x) - 0.06 * hw) / max(0.30 * hw, 1e-4), 0.0, 1.0))
            up_mix = 0.75 * (1.0 - lat_t) - 0.25 * lat_t
            tang = (right * sx) * (0.55 + 0.40 * lat_t) + up * up_mix
            length = float((0.009 + 0.005 * (1.0 - abs(lat_t - 0.45))) * rng.uniform(0.85, 1.15))
            d0 = _fue_direction(tang, nrm, emergence_deg=18.0)
            grav_w = 0.04
            rad = 0.00060

        # FUE dermal implantation: submerge root 1.0 mm beneath dermis (0.3 mm for stubble).
        submerge = 0.0003 if region_name == "stubble" else 0.0010
        p = root - nrm * submerge
        ds = length / float(max(1, segments - 1))
        strands[i, 0] = p
        cur_d = d0.copy()
        for k in range(1, segments):
            frac = k / float(segments - 1)
            jitter = rng.normal(0.0, 0.06 * frac, size=3)
            nxt_d = cur_d + (-up * grav_w * frac) + jitter
            nd = float(np.linalg.norm(nxt_d))
            cur_d = (nxt_d / nd) if nd > 1e-8 else cur_d
            p = p + cur_d * ds
            strands[i, k] = p
        radii[i] = rad

    colors = np.tile(np.clip(np.asarray(base_color[:3], dtype=np.float64), 0.0, 1.0), (cnt, 1))
    return {
        "strands": strands,
        "region_ids": np.full(cnt, rid, dtype=np.int32),
        "strand_colors": colors,
        "strand_radii": radii,
        "root_uvs": root_uvs,
    }
