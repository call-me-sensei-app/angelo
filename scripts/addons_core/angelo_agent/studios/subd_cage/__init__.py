# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Low-LoD SubD Control Cage & Bought-Asset Reconstruction Studio (NO_NUMPY_OK package init)."""

from .spec import (
    SUBD_CAGE_CREATE_KINDS,
    SUBD_CAGE_GEOMETRY_KEEPS,
    SUBD_CAGE_MUTATIONS,
    SUBD_CAGE_NOTES,
    SUBD_CAGE_SCENE_KINDS,
    SUBD_CAGE_SCHEMA,
    SUBD_CAGE_SCHEMAS,
    subd_cage_spec_rules,
)


def __getattr__(name):
    if name == "apply_subd_cage_ops":
        from .ops import apply_subd_cage_ops
        return apply_subd_cage_ops
    raise AttributeError(name)


__all__ = (
    "SUBD_CAGE_CREATE_KINDS",
    "SUBD_CAGE_GEOMETRY_KEEPS",
    "SUBD_CAGE_MUTATIONS",
    "SUBD_CAGE_NOTES",
    "SUBD_CAGE_SCENE_KINDS",
    "SUBD_CAGE_SCHEMA",
    "SUBD_CAGE_SCHEMAS",
    "apply_subd_cage_ops",
    "subd_cage_spec_rules",
)
