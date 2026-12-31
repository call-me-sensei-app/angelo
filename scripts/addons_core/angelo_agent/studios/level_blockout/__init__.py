# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Game Level Design & Greybox Blockout Toolkit (v4.1.0, NO_NUMPY_OK clean-room package)."""

from .spec import (
    BLOCKOUT_ACTIONS,
    LD_CATEGORIES,
    LD_SHAPES,
    MARKER_TYPES,
    VOLUME_ROLES,
    validate_blockout_params,
)
from .traversal import (
    PLAYER_METRIC_PROFILES,
    classify_surface_slope,
    evaluate_traversal,
    resolve_player_metrics,
)

__all__ = [
    "BLOCKOUT_ACTIONS",
    "LD_CATEGORIES",
    "LD_SHAPES",
    "MARKER_TYPES",
    "PLAYER_METRIC_PROFILES",
    "VOLUME_ROLES",
    "classify_surface_slope",
    "evaluate_traversal",
    "resolve_player_metrics",
    "validate_blockout_params",
]
