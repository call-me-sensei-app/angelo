# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Session identity for Blender IDs seen through either side of the depsgraph."""

from .rna_fields import read_optional


def original_id(block):
    """Resolve an evaluated ID through its RNA declaration during an exact read."""
    if not read_optional(block, "is_evaluated", False):
        return block
    original = read_optional(block, "original")
    return block if original is None else original


def original_uid(block):
    return int(original_id(block).session_uid)
