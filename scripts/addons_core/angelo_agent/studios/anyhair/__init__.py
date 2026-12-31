# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo native cross-platform C++20 volumetric hair groom, beard, Cards v2 & Maya XGen studio."""

from .ctypes_abi import (
    AnyHairError,
    anyhair_backend_info,
    anyhair_backend_public_info,
    find_anyhair_library,
    load_anyhair_library,
)
from .presets import (
    CARD_STYLES,
    FACIAL_PRESETS,
    FACIAL_TOPOLOGY_MODES,
    FLOW_PRECISION_MODES,
    GROOM_MODES,
    GROOM_PRESETS,
    HAIR_STYLE_PRESETS,
    PARTING_MODES,
    XGEN_PROFILES,
    XGEN_SCALE_MODES,
)

__all__ = [
    "AnyHairError",
    "CARD_STYLES",
    "FACIAL_PRESETS",
    "FACIAL_TOPOLOGY_MODES",
    "FLOW_PRECISION_MODES",
    "GROOM_MODES",
    "GROOM_PRESETS",
    "HAIR_STYLE_PRESETS",
    "PARTING_MODES",
    "XGEN_PROFILES",
    "XGEN_SCALE_MODES",
    "anyhair_backend_info",
    "anyhair_backend_public_info",
    "find_anyhair_library",
    "load_anyhair_library",
]
