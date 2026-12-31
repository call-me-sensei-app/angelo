# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Game Dev Studio card section: Level Design & Greybox Blockout tab (NO_NUMPY_OK, hosted inside game_dev_card.py)."""

from ...ui_text import n_
from .spec import LD_CATEGORIES, LD_SHAPES, MARKER_TYPES, PLAYER_PROFILES

TAB_BLOCKOUT = n_("Blockout")
BLOCKOUT_HINT = n_(
    "Player-metric greybox blockout: parametric stairs/ramps/arches, auto-healing Booleans, "
    "triplanar metric grid shaders, jump-arc traversal checks & glTF LD markers."
)

BLOCKOUT_PROFILE_ITEMS = tuple((p, n_(p.replace("_", " ").title())) for p in PLAYER_PROFILES)
BLOCKOUT_SHAPE_ITEMS = tuple((s, n_(s.replace("_", " ").title())) for s in LD_SHAPES)
BLOCKOUT_CATEGORY_ITEMS = tuple((c, n_(c.title())) for c in LD_CATEGORIES)
BLOCKOUT_MARKER_ITEMS = tuple((m, n_(m.replace("_", " ").title())) for m in MARKER_TYPES)

BLOCKOUT_ACTIONS = frozenset({
    "ld_spawn_dummy",
    "ld_create_shape",
    "ld_check_traversal",
    "ld_sync_booleans",
    "ld_apply_grid",
    "ld_place_marker",
    "ld_toggle_walkability",
})
