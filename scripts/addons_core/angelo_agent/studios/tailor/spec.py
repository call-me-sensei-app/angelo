# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, calibrated seam-allowance tables & constants for Garment Tailor Craft (NO_NUMPY_OK)."""

from types import MappingProxyType

from ...ui_text import n_

SEAM_ALLOWANCE_MODES = ("NONE", "PRESSED_OPEN", "TO_ONE_SIDE", "FELLED", "FRENCH")
SEAM_ALLOWANCE_SIDES = ("BOTH", "A", "B")
SEAM_FOLD_DIRECTIONS = ("OUTWARD", "INWARD", "FLAT")

SEAM_ALLOWANCE_CHOICES = (
    ("NONE", n_("None (1-Ply)")),
    ("PRESSED_OPEN", n_("Pressed Open (2-Ply)")),
    ("TO_ONE_SIDE", n_("To One Side (3-Ply)")),
    ("FELLED", n_("Felled Seam (4-Ply)")),
    ("FRENCH", n_("French Seam (4-Ply Enclosed)")),
)

# Calibrated multi-ply textile stiffness multipliers for Exact IPC `times[3]` (stretch, shear, bend).
SEAM_ALLOWANCE_PHYSICS = MappingProxyType({
    "NONE": MappingProxyType({
        "plies": 1, "stretch_mult": 1.0, "shear_mult": 1.0, "bend_mult": 1.0, "gsm_mult": 1.0,
    }),
    "PRESSED_OPEN": MappingProxyType({
        "plies": 2, "stretch_mult": 2.0, "shear_mult": 2.0, "bend_mult": 2.3, "gsm_mult": 1.85,
    }),
    "TO_ONE_SIDE": MappingProxyType({
        "plies": 3, "stretch_mult": 3.0, "shear_mult": 3.0, "bend_mult": 3.9, "gsm_mult": 2.6,
    }),
    "FELLED": MappingProxyType({
        "plies": 4, "stretch_mult": 4.0, "shear_mult": 4.0, "bend_mult": 32.0, "gsm_mult": 3.4,
    }),
    "FRENCH": MappingProxyType({
        "plies": 4, "stretch_mult": 3.8, "shear_mult": 3.8, "bend_mult": 26.0, "gsm_mult": 3.3,
    }),
})

# Single source of truth for schema & runtime clamp ranges.
MIN_ALLOWANCE_WIDTH_MM = 2.0
DEFAULT_ALLOWANCE_WIDTH_MM = 12.0
MAX_ALLOWANCE_WIDTH_MM = 45.0
MIN_FOLD_DEG = -180.0
MAX_FOLD_DEG = 180.0
MIN_FOLD_STIFFNESS = 0.5
MAX_FOLD_STIFFNESS = 40.0
MAX_FV_THICKNESS_MM = 15.0
MAX_FV_PLIES = 4
MAX_FV_GROOVE_MM = 4.0
MAX_FV_PIPING_MM = 6.0
MAX_TOPSTITCH_BEND_MULT = 20.0
MAX_TACK_MASS_G = 500.0

# Persistent owned metadata & shape-key identifiers.
TAILOR_META_PROP = "angelo_tailor_v1"
TAILOR_FIRST_START_KEY = "_Angelo_FirstStart"
TAILOR_FLAT_REST_KEY = "Angelo_PatternFlat"
TAILOR_WAIST_HOLD_PROP = "angelo_waist_hold_v1"
TOPSTITCH_META_PROP = "angelo_topstitch_v1"
TRIM_TACK_META_PROP = "angelo_trim_tacks_v1"

FINISHED_VIEW_MOD_NAME = "Angelo_FinishedView"
FINISHED_VIEW_SOLIDIFY_NAME = "Angelo_FinishedView_Thick"
FINISHED_VIEW_MAT_MOD_NAME = "Angelo_FinishedView_Mat"
FINISHED_VIEW_NG_PREFIX = "Angelo_FinishedView_GN"
FINISHED_VIEW_META_PROP = "angelo_finished_view_v1"
PENDING_FINISHED_VIEW_PROP = "_angelo_pending_finished_view"
FV_SHELL_VG = "_angelo_fv_shell"
FV_RIM_VG = "_angelo_fv_rim"

ATTR_FV_MERGE_ID = "angelo_fv_merge_id"
ATTR_FV_MERGE_SEL = "angelo_fv_merge_sel"
ATTR_FV_MERGE_TOL = "angelo_fv_merge_tol"
ATTR_FV_SEAM_GROOVE = "angelo_fv_seam_groove"
ATTR_FV_STITCH_DENT = "angelo_fv_stitch_dent"
ATTR_FV_PLIES = "angelo_fv_plies"

EASE_GREEN_PCT = 5.0
EASE_AMBER_PCT = 10.0

TRIM_TACK_KINDS = ("BUTTON", "BUCKLE", "RIVET", "SNAP", "ORNAMENT")
TRIM_TACK_KIND_CHOICES = (
    ("BUTTON", n_("Button (3 g)")),
    ("BUCKLE", n_("Buckle (28 g)")),
    ("RIVET", n_("Rivet (2 g)")),
    ("SNAP", n_("Snap Fastener (4 g)")),
    ("ORNAMENT", n_("Metal Ornament (15 g)")),
)
DEFAULT_TRIM_MASS_G = MappingProxyType({
    "BUTTON": 3.0,
    "BUCKLE": 28.0,
    "RIVET": 2.0,
    "SNAP": 4.0,
    "ORNAMENT": 15.0,
})
