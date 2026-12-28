# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 Google GNM Parametric Realistic Human Head Studio & OpenXR 68 <-> ARKit 52 Bridge."""

from .openxr_bridge import (
    OPENXR_68_EXPRESSIONS,
    arkit52_to_openxr68,
    openxr68_to_arkit52,
)
from .spec import (
    GNM_HEAD_GEOMETRY_KEEPS,
    GNM_HEAD_MUTATIONS,
    GNM_HEAD_NOTES,
    GNM_HEAD_SCENE_KINDS,
    GNM_HEAD_SCHEMAS,
)

__all__ = [
    "GNM_HEAD_GEOMETRY_KEEPS",
    "GNM_HEAD_MUTATIONS",
    "GNM_HEAD_NOTES",
    "GNM_HEAD_SCENE_KINDS",
    "GNM_HEAD_SCHEMAS",
    "OPENXR_68_EXPRESSIONS",
    "arkit52_to_openxr68",
    "openxr68_to_arkit52",
]
