# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Ported & adapted from Ajian Motion (MIT License, Copyright (c) 2026 Ajian Motion contributors / TY).
"""Pure-NumPy procedural humanoid locomotion, gesture composer, MIT bank & sparse pose solver.

Catalog metadata & search queries are ``NO_NUMPY_OK`` (zero Blender/NumPy imports at module import).
"""

from .bank import catalog_metadata, resolve_clip, search_bank

__all__ = [
    "catalog_metadata",
    "resolve_clip",
    "search_bank",
]
