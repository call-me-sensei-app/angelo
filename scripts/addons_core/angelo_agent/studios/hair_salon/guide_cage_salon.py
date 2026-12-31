# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay Salon styling against a solved cage for mesh emission, airflow and read-only inspection."""

import numpy as np

from . import compiler as hsc
from . import guide_cage_math as gcm
from . import guide_cage_overlap as overlap


def _clear_swept_contacts(head, guide, bvh):
    """Lift penetrating rings along the nearest scalp normal without separating intentional strand crossings."""
    # The centreline can already clear the scalp while a wide or twisted edge cuts into it.
    # Recompute the frames after each displacement. Limit total travel to one profile radius
    # so a deeply embedded or badly fitted strand remains a reported contact.
    start = guide.points.copy()
    grid = overlap._sweep_ring_points(head, guide)
    radius = np.linalg.norm(grid - start[:, None, :], axis=2).max(axis=1)
    for _ in range(4):
        moved = False
        for row, ring in enumerate(grid):
            depth, direction = 0.0, None
            for vertex in ring:
                location, normal, _, _ = bvh.find_nearest(vertex.tolist())
                if location is None or normal.length < 1e-6:
                    continue
                normal = np.asarray(normal.normalized())
                penetration = float((np.asarray(location) - vertex) @ normal)
                if penetration > depth:
                    depth, direction = penetration, normal
            if direction is None:
                continue
            remaining = radius[row] - np.linalg.norm(guide.points[row] - start[row])
            if remaining > 0.0:
                guide.points[row] += min(remaining, depth + 0.0002) * direction
                moved = True
        if not moved:
            break
        grid = overlap._sweep_ring_points(head, guide)


def compile_salon(cage, recipe, overrides, bvh):
    head = cage["head_frame"]
    compiled = hsc.compile_salon_recipe(recipe, head=head, precompiled_guides=gcm.guide_cage_to_salon_guides(cage))
    styled = any(step["enabled"] for step in compiled["recipe"]["steps"])
    for guide in compiled["guides"]:
        points = (overrides or {}).get(guide.lock_id)
        if points and len(points) == len(guide.points):
            values = np.asarray(points, dtype=np.float64)
            if values.shape != guide.points.shape or not np.isfinite(values).all():
                raise ValueError(f"Invalid lock override for {guide.lock_id!r}")
            guide.points = values.copy()
        guide.profile = cage["config"]["profile"]
        if bvh is not None and (styled or points):
            _clear_swept_contacts(head, guide, bvh)
    return compiled


def audit_salon(cage, compiled, scalp_eval, source):
    from .guide_cage_overlap import audit_swept_geometry, measure_overlap_violations
    cfg, head, base = cage["config"], cage["head_frame"], cage["telemetry"]
    guides = gcm.reconstruct_post_salon_guides(cage["guides"], compiled, cfg)
    spacing = cfg["globals"]["layer_spacing_mm"] * 0.001
    count, gap, clearance, unresolved = measure_overlap_violations(head, guides, spacing, scalp_eval_fn=scalp_eval)
    return {
        "telemetry_source": source, "audited_strand_count": len(guides),
        "base_surface_intersections": base["surface_intersections"],
        "base_overlap_violations": base["overlap_violations_after"],
        "overlap_violations_after": count, "unresolved_overlaps": unresolved,
        "min_inter_layer_gap_mm": gap, "min_scalp_clearance_mm": clearance,
        **audit_swept_geometry(head, guides, scalp_eval_fn=scalp_eval),
    }
