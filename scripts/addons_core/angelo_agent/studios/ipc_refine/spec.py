# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, budgets & UI choices for Multi-Pass Adaptive IPC Refinement (NO_NUMPY_OK)."""

import math

from ...ui_text import n_

COARSE_BACKUP_PROP = "angelo_ipc_coarse_backup_v1"
REFINE_META_PROP = "angelo_ipc_refine_v1"

MIN_REFINE_PASSES = 1
MAX_REFINE_PASSES = 4
MIN_MAX_INCREASE = 1.2
MAX_MAX_INCREASE = 4.0
DEFAULT_MAX_INCREASE = 2.5
DEFAULT_MIN_EDGE_FACTOR = 2.3  # L_min = 2.3 * (thickness_m + contact_gap_m)

REFINE_PASS_CHOICES = (
    ("1", n_("1 Pass (Standard)")),
    ("2", n_("2 Passes (Adaptive)")),
    ("3", n_("3 Passes (Fine Folds)")),
    ("4", n_("4 Passes (Hero Folds)")),
)

REFINE_BUDGET_CHOICES = (
    ("1.5", n_("1.5x Triangles")),
    ("2.0", n_("2.0x Triangles")),
    ("3.0", n_("3.0x Triangles")),
    ("4.0", n_("4.0x Triangles")),
)

UNSUPPORTED_REFINE_MODIFIERS = frozenset({
    "SUBSURF",
    "MULTIRES",
    "MIRROR",
    "SOLIDIFY",
    "REMESH",
    "ARRAY",
    "SKIN",
    "HOOK",
    "SURFACE_DEFORM",
    "MESH_DEFORM",
    "LAPLACIANDEFORM",
    "CORRECTIVE_SMOOTH",
    "MESH_CACHE",
    "MESH_SEQUENCE_CACHE",
})


def compute_pass_tri_budget(initial_tris, max_increase, pass_index, total_passes):
    """Geometric per-pass triangle cap: T_k <= floor(T_0 * M^(k / (P - 1)))."""
    t0 = max(1, int(initial_tris))
    p = max(1, int(total_passes))
    if p <= 1 or pass_index <= 0:
        return t0
    m = max(MIN_MAX_INCREASE, min(MAX_MAX_INCREASE, float(max_increase)))
    frac = min(1.0, float(pass_index) / float(p - 1))
    return max(t0, int(math.floor(t0 * (m ** frac))))


def compute_ipc_min_edge_length_m(thickness_mm=0.5, contact_gap_mm=1.0):
    """Minimum safe post-split edge length so Exact IPC contact barriers never jam."""
    t_m = max(0.0001, float(thickness_mm) * 0.001)
    g_m = max(0.0002, float(contact_gap_mm) * 0.001)
    return DEFAULT_MIN_EDGE_FACTOR * (t_m + g_m)
