# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ensure ``bpy.ops.angelo.bake_maps`` is registered in headless ``--background`` runs even when
``angelo_agent`` has not been explicitly enabled in user preferences."""

import os
import sys

import bpy


def _register_bake_operator():
    if hasattr(bpy.types, "ANGELO_OT_bake_maps"):
        return
    addons_core = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "addons_core")
    if addons_core not in sys.path:
        sys.path.append(addons_core)
    from angelo_agent.bake_maps_operator import ANGELO_OT_bake_maps
    if not ANGELO_OT_bake_maps.is_registered:
        bpy.utils.register_class(ANGELO_OT_bake_maps)


def register():
    if bpy.app.background:
        _register_bake_operator()


def unregister():
    if bpy.app.background and hasattr(bpy.types, "ANGELO_OT_bake_maps"):
        from angelo_agent.bake_maps_operator import ANGELO_OT_bake_maps
        if ANGELO_OT_bake_maps.is_registered:
            bpy.utils.unregister_class(ANGELO_OT_bake_maps)
