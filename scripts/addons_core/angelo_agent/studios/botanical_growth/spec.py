# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema & contract for ``botanical_growth_ops`` (NO_NUMPY_OK; zero treegen collision)."""

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, text

BOTANICAL_GROWTH_OPS = (
    "INSPECT",
    "DIAGNOSE",
    "GROW",
    "PRUNE",
    "ADD_LEAVES",
    "SET_SEASON",
    "BAKE_WIND",
    "COMMIT",
)
GROWTH_MODES = ("VINE", "IVY", "ROOTS", "TREE")
SEASON_MODES = ("SPRING_BLOSSOM", "SUMMER", "AUTUMN", "WINTER_SNOW")
RECEIPT_MODES = ("SUMMARY", "FULL")

BOTANICAL_GROWTH_SCHEMA = obj(
    {
        "operation": enum(BOTANICAL_GROWTH_OPS, "INSPECT"),
        "target_object": nullable(text(64)),
        "host_object": nullable(text(64)),
        "growth_name": text(64, "Angelo_Botanical_Vine"),
        "mode": enum(GROWTH_MODES, "IVY"),
        "seed_point": nullable(array(number(-1e4, 1e4), 3, 3)),
        "seed_mask": nullable(text(64)),
        "seed_mask_threshold": number(0.0, 1.0, 0.25),
        "strand_count": integer(1, 64, 5),
        "steps": integer(4, 300, 48),
        "step_length_m": number(0.01, 2.0, 0.08),
        "adhesion_m": number(0.005, 1.0, 0.12),
        "phototropism": number(-1.0, 2.0, 0.65),
        "gravity": number(0.0, 2.0, 0.15),
        "branch_prob": number(0.0, 0.5, 0.12),
        "base_radius_m": number(0.002, 0.5, 0.025),
        "prune_center": nullable(array(number(-1e4, 1e4), 3, 3)),
        "prune_radius_m": number(0.05, 100.0, 0.5),
        "leaf_density": number(0.1, 20.0, 4.0),
        "leaf_size_m": number(0.01, 1.0, 0.08),
        "season": enum(SEASON_MODES, "SUMMER"),
        "snow_amount": number(0.0, 1.0, 0.5),
        "output_dir": nullable(text(512)),
        "dry_run": boolean(False),
        "seed": integer(0, 1000000, 7),
        "receipt": enum(RECEIPT_MODES, "SUMMARY"),
    }
)

BOTANICAL_GROWTH_SCHEMAS = {"botanical_growth_ops": BOTANICAL_GROWTH_SCHEMA}
BOTANICAL_GROWTH_SCENE_KINDS = {"botanical_growth_ops"}
BOTANICAL_GROWTH_MUTATIONS = {
    "botanical_growth_ops": ("scene", "object", "mesh", "materials"),
}
BOTANICAL_GROWTH_GEOMETRY_KEEPS = frozenset()
BOTANICAL_GROWTH_NOTES = {
    "botanical_growth_ops": (
        "Use for surface-climbing vines, ivy, surface roots wrapping scene meshes (anti-tunneling world-space BVH "
        "adhesion + convex wrap), procedural custom branch trees, non-destructive pruning volumes, seasonal "
        "SPRING_BLOSSOM/SUMMER/AUTUMN/WINTER_SNOW shifts, and UE5/Unity/Godot GPU Pivot Painter 2.0 wind encoding · "
        "Not for species catalog trees -> treegen_studio or biome scatter brushes -> foliage_studio."
    ),
}

__all__ = (
    "BOTANICAL_GROWTH_GEOMETRY_KEEPS",
    "BOTANICAL_GROWTH_MUTATIONS",
    "BOTANICAL_GROWTH_NOTES",
    "BOTANICAL_GROWTH_OPS",
    "BOTANICAL_GROWTH_SCENE_KINDS",
    "BOTANICAL_GROWTH_SCHEMA",
    "BOTANICAL_GROWTH_SCHEMAS",
    "GROWTH_MODES",
    "SEASON_MODES",
)
