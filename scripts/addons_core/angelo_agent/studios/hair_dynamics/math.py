# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python math, anti-tunneling substep sizing, UV overlap checks & cache hashing (NO_NUMPY_OK)."""

import hashlib
import json
import math

from .spec import (
    COLLIDER_ROLES,
    FEEL_PRESET_PARAMS,
    HAIR_FEEL_PRESETS,
    HAIR_QUALITY_PRESETS,
    QUALITY_PRESET_PARAMS,
)


def required_substeps(peak_speed_m_s, min_radius_m, *, fps=24.0, safety=0.5, floor=8, cap=64):
    """Minimum XPBD substeps so no strand crosses a thin collider's midline in one substep.

    Formula: ceil(v / (fps * safety * r)). At v=1.6 m/s, fps=24, r=8 mm, safety=0.5 => 17 substeps.
    """
    v = max(0.0, float(peak_speed_m_s or 0.0))
    r = max(0.002, float(min_radius_m or 0.01))
    rate = max(1.0, float(fps or 24.0))
    sf = max(0.1, min(1.0, float(safety or 0.5)))
    if not (math.isfinite(v) and math.isfinite(r) and math.isfinite(rate)):
        return int(max(1, min(int(cap), int(floor))))
    step_limit = rate * sf * r
    raw = int(math.ceil(v / max(step_limit, 1e-6))) if v > 1e-6 else 1
    return int(max(int(floor), min(int(cap), raw)))


def recommended_max_segment_m(min_radius_m):
    """Upper bound on guide segment length so thin finger edges cannot pass between points without over-subdividing."""
    r = max(0.004, float(min_radius_m or 0.008))
    return min(0.025, max(0.010, r * 1.8))


def collider_role_defaults(role):
    """Return canonical defaults for a collider role (HEAD, BODY, HAND, PROP)."""
    r = str(role or "BODY").upper()
    if r not in COLLIDER_ROLES:
        r = "BODY"
    if r == "HAND":
        return {
            "role": "HAND",
            "margin_mm": 3.5,
            "friction": 0.25,
            "edge_contacts": True,
            "deforming": True,
            "split_digits": True,
            "default_min_radius_m": 0.008,
        }
    if r == "HEAD":
        return {
            "role": "HEAD",
            "margin_mm": 2.5,
            "friction": 0.22,
            "edge_contacts": False,
            "deforming": True,
            "split_digits": False,
            "default_min_radius_m": 0.080,
        }
    if r == "PROP":
        return {
            "role": "PROP",
            "margin_mm": 3.0,
            "friction": 0.25,
            "edge_contacts": True,
            "deforming": False,
            "split_digits": False,
            "default_min_radius_m": 0.015,
        }
    return {
        "role": "BODY",
        "margin_mm": 3.0,
        "friction": 0.25,
        "edge_contacts": False,
        "deforming": True,
        "split_digits": False,
        "default_min_radius_m": 0.045,
    }


def resolve_preset_params(preset="NATURAL", quality="GOOD", overrides=None, *, required_sub=None):
    """Merge feel preset, quality tier, explicit user overrides, and anti-tunneling substep floor."""
    pkey = str(preset or "NATURAL").upper()
    if pkey not in HAIR_FEEL_PRESETS:
        pkey = "NATURAL"
    qkey = str(quality or "GOOD").upper()
    if qkey not in HAIR_QUALITY_PRESETS:
        qkey = "GOOD"
    base = dict(FEEL_PRESET_PARAMS[pkey])
    qcfg = dict(QUALITY_PRESET_PARAMS[qkey])
    ov = dict(overrides or {})

    out = {
        "preset": pkey,
        "quality": qkey,
        "bendiness": float(base["bendiness"]),
        "root_bendiness": float(base["root_bendiness"]),
        "stretchiness": float(base["stretchiness"]),
        "linear_damping": float(base["linear_damping"]),
        "angular_damping": float(base["angular_damping"]),
        "mass": float(base["mass"]),
        "friction": float(base["friction"]),
        "surface_friction": float(base["surface_friction"]),
        "surface_collision": True,
        "edge_contacts": bool(qcfg["edge_contacts"]),
        "margin_mm": 3.0,
        "substeps": int(qcfg["substeps"]),
        "constraint_steps": int(qcfg["constraint_steps"]),
        "wind": [0.0, 0.0, 0.0],
        "child_pushout": True,
    }

    for key in (
        "bendiness", "root_bendiness", "stretchiness", "linear_damping",
        "angular_damping", "mass", "friction", "surface_friction", "margin_mm",
    ):
        val = ov.get(key)
        if val is not None:
            out[key] = float(val)
    for bkey in ("surface_collision", "edge_contacts", "child_pushout"):
        val = ov.get(bkey)
        if val is not None:
            out[bkey] = bool(val)
    if ov.get("constraint_steps") is not None:
        out["constraint_steps"] = max(4, min(64, int(ov["constraint_steps"])))
    if ov.get("wind") is not None:
        w = list(ov["wind"])
        if len(w) == 3:
            out["wind"] = [float(w[0]), float(w[1]), float(w[2])]

    if ov.get("substeps") is not None:
        out["substeps"] = max(1, min(64, int(ov["substeps"])))
        out["substeps_auto"] = False
    else:
        floor_sub = int(qcfg["substeps"])
        req = int(required_sub) if required_sub is not None else floor_sub
        out["substeps"] = max(floor_sub, min(64, req))
        out["substeps_auto"] = True
    return out


def _point_in_tri_2d(px, py, ax, ay, bx, by, cx, cy, eps=1e-7):
    v0x, v0y = cx - ax, cy - ay
    v1x, v1y = bx - ax, by - ay
    v2x, v2y = px - ax, py - ay
    dot00 = v0x * v0x + v0y * v0y
    dot01 = v0x * v1x + v0y * v1y
    dot02 = v0x * v2x + v0y * v2y
    dot11 = v1x * v1x + v1y * v1y
    dot12 = v1x * v2x + v1y * v2y
    denom = dot00 * dot11 - dot01 * dot01
    if abs(denom) < 1e-14:
        return False
    inv = 1.0 / denom
    u = (dot11 * dot02 - dot01 * dot12) * inv
    v = (dot00 * dot12 - dot01 * dot02) * inv
    return (u >= -eps) and (v >= -eps) and (u + v <= 1.0 + eps)


def detect_uv_overlap(tri_uvs, sample_uvs, *, grid_res=32, max_samples=512):
    """Detect whether UV triangles overlap under hair root UV coordinates (pure Python).

    ``tri_uvs`` is a sequence of ``((u0, v0), (u1, v1), (u2, v2))`` tuples.
    ``sample_uvs`` is a sequence of ``(u, v)`` root coordinates.
    Returns ``(has_overlap, overlapped_sample_count, checked_samples)``.
    """
    if not tri_uvs or not sample_uvs:
        return False, 0, 0
    g = max(4, int(grid_res))
    cells = {}
    for ti, tri in enumerate(tri_uvs):
        (u0, v0), (u1, v1), (u2, v2) = tri
        area2 = abs((u1 - u0) * (v2 - v0) - (u2 - u0) * (v1 - v0))
        if area2 < 1e-12:
            continue
        umin = min(u0, u1, u2)
        umax = max(u0, u1, u2)
        vmin = min(v0, v1, v2)
        vmax = max(v0, v1, v2)
        cx0 = max(0, min(g - 1, int(math.floor(umin * g))))
        cx1 = max(0, min(g - 1, int(math.floor(umax * g))))
        cy0 = max(0, min(g - 1, int(math.floor(vmin * g))))
        cy1 = max(0, min(g - 1, int(math.floor(vmax * g))))
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                cells.setdefault((cx, cy), []).append((ti, u0, v0, u1, v1, u2, v2))

    step = max(1, len(sample_uvs) // max(1, int(max_samples)))
    checked = 0
    overlapped = 0
    for idx in range(0, len(sample_uvs), step):
        pu, pv = sample_uvs[idx]
        checked += 1
        cx = max(0, min(g - 1, int(math.floor(pu * g))))
        cy = max(0, min(g - 1, int(math.floor(pv * g))))
        hits = 0
        for _ti, u0, v0, u1, v1, u2, v2 in cells.get((cx, cy), ()):
            if _point_in_tri_2d(pu, pv, u0, v0, u1, v1, u2, v2, eps=-1e-5):
                hits += 1
                if hits >= 2:
                    overlapped += 1
                    break
    return overlapped > 0, overlapped, checked


def is_hair_collider_closed(boundary_edges, non_manifold_edges=0):
    """Blender 5.3 XPBD MeshCollider requires closed surfaces for inside/outside tests."""
    return int(boundary_edges) == 0 and int(non_manifold_edges) == 0


def compute_hair_cache_hash(payload):
    """Deterministic 24-hex staleness fingerprint over settings, topology, animation & asset digests."""
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:24]
