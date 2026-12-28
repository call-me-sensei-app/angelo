# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Versioned VRChat PC / Quest / VRM / Unity Avatar Performance Rank evaluator (NO_NUMPY_OK)."""

from __future__ import annotations

RANK_SPEC_VERSION = "2026.1"
RANK_ORDER = ("EXCELLENT", "GOOD", "MEDIUM", "POOR", "VERY_POOR")

# Thresholds represent upper bounds for each rank; exceeding POOR => VERY_POOR.
PLATFORM_LIMITS = {
    "VRCHAT_PC": {
        "tris": (32000, 70000, 70000, 70000),
        "material_slots": (4, 8, 16, 32),
        "skinned_meshes": (1, 2, 8, 16),
        "bones": (75, 150, 256, 400),
        "vram_mb": (40.0, 75.0, 110.0, 150.0),
    },
    "VRCHAT_QUEST": {
        "tris": (7500, 10000, 15000, 20000),
        "material_slots": (1, 1, 2, 4),
        "skinned_meshes": (1, 1, 2, 2),
        "bones": (75, 90, 150, 150),
        "vram_mb": (10.0, 18.0, 25.0, 40.0),
    },
    "VRM_VTUBER": {
        "tris": (25000, 50000, 80000, 120000),
        "material_slots": (4, 8, 16, 24),
        "skinned_meshes": (2, 4, 8, 12),
        "bones": (100, 180, 280, 400),
        "vram_mb": (32.0, 64.0, 128.0, 256.0),
    },
    "UNITY_MOBILE": {
        "tris": (10000, 20000, 35000, 50000),
        "material_slots": (1, 2, 4, 8),
        "skinned_meshes": (1, 2, 4, 6),
        "bones": (60, 90, 128, 180),
        "vram_mb": (16.0, 32.0, 64.0, 96.0),
    },
}

NOT_EVALUATED_UNITY_METRICS = ("physbones", "physbone_colliders", "contacts", "animator_layers", "particle_systems")


def evaluate_avatar_rank(metrics, platform="VRCHAT_PC"):
    """Evaluate avatar mesh/material/VRAM performance rank and identify the worst limiting metric."""
    plat = str(platform or "VRCHAT_PC").upper()
    limits = PLATFORM_LIMITS.get(plat, PLATFORM_LIMITS["VRCHAT_PC"])
    per_metric = {}
    worst_idx = 0
    limiting = "tris"
    for key, bounds in limits.items():
        val = float(metrics.get(key, 0))
        r_idx = 4
        for idx, cap in enumerate(bounds):
            if val <= cap:
                r_idx = idx
                break
        per_metric[key] = {"value": round(val, 2) if key == "vram_mb" else int(val), "rank": RANK_ORDER[r_idx], "good_limit": bounds[1]}
        if r_idx > worst_idx:
            worst_idx = r_idx
            limiting = key
    return {
        "spec_version": RANK_SPEC_VERSION,
        "platform": plat,
        "rank": RANK_ORDER[worst_idx],
        "limiting_metric": limiting,
        "metrics": per_metric,
        "not_evaluated": list(NOT_EVALUATED_UNITY_METRICS),
    }


def estimate_texture_vram_mb(images_dims, *, compressed=True):
    """Estimate GPU texture VRAM footprint (+ mipmap 4/3x) in MB for ``[(w, h), ...]``.

    Uses BC7/ASTC (~1 byte/pixel) when ``compressed=True`` (matching VRChat/Unity runtime budgets)
    and uncompressed RGBA32 (4 bytes/pixel) when ``compressed=False``.
    """
    bpp = 1.0 if compressed else 4.0
    total_bytes = 0.0
    for w, h in images_dims:
        if w > 0 and h > 0:
            total_bytes += float(w) * float(h) * bpp * (4.0 / 3.0)
    return round(total_bytes / (1024.0 * 1024.0), 3)
