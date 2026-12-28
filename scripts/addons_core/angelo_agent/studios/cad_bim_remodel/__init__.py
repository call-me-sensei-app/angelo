# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agentic CAD/BIM/Revit Remodeling & 3-Way Revision Sync Studio (NO_NUMPY_OK package init)."""

from .spec import (
    CAD_BIM_REMODEL_CREATE_KINDS,
    CAD_BIM_REMODEL_GEOMETRY_KEEPS,
    CAD_BIM_REMODEL_MUTATIONS,
    CAD_BIM_REMODEL_NOTES,
    CAD_BIM_REMODEL_SCENE_KINDS,
    CAD_BIM_REMODEL_SCHEMA,
    CAD_BIM_REMODEL_SCHEMAS,
    cad_bim_remodel_spec_rules,
)


def __getattr__(name):
    if name == "apply_cad_bim_remodel_ops":
        from .ops import apply_cad_bim_remodel_ops
        return apply_cad_bim_remodel_ops
    raise AttributeError(name)


__all__ = (
    "CAD_BIM_REMODEL_CREATE_KINDS",
    "CAD_BIM_REMODEL_GEOMETRY_KEEPS",
    "CAD_BIM_REMODEL_MUTATIONS",
    "CAD_BIM_REMODEL_NOTES",
    "CAD_BIM_REMODEL_SCENE_KINDS",
    "CAD_BIM_REMODEL_SCHEMA",
    "CAD_BIM_REMODEL_SCHEMAS",
    "apply_cad_bim_remodel_ops",
    "cad_bim_remodel_spec_rules",
)
