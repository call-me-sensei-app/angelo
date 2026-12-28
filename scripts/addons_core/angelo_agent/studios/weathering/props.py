# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``Object.angelo_weathering`` PropertyGroup: per-object shader knobs read via Object Attribute nodes.

Keeping all per-object weathering knobs on the Object allows multiple objects to share a single
spliced Principled material with ONE EEVEE/Cycles shader compilation and zero recompiles when
artists adjust sliders. Unweathered objects default to ``strength = 0.0`` and render unchanged.
"""

import bpy
from bpy.props import FloatProperty, StringProperty
from bpy.types import PropertyGroup


def _tag_redraw(self, _context):
    owner = self.id_data
    if isinstance(owner, bpy.types.Object):
        owner.update_tag(refresh={"OBJECT"})


class AngeloWeatheringSettings(PropertyGroup):
    preset: StringProperty(name="Preset", default="", description="Last applied Angelo Weathering preset")
    strength: FloatProperty(
        name="Strength", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Master weathering blend for this object (0 disables weathering on shared materials)",
    )
    rust: FloatProperty(
        name="Rust", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Rust & oxidation intensity along drips, edges and crevices",
    )
    moss: FloatProperty(
        name="Moss", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Moss & organic growth intensity on upward-facing, damp and crevice surfaces",
    )
    grime: FloatProperty(
        name="Grime", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Dirt, soot and splash grime in crevices and contact zones",
    )
    damp: FloatProperty(
        name="Dampness", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Darkening and glossy wetness near ground contact and floodlines",
    )
    peel: FloatProperty(
        name="Peel & Edge Wear", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Exposed substrate along convex edges and chipped rims",
    )
    dust: FloatProperty(
        name="Dust", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Dry settled dust on upward-facing surfaces",
    )
    erosion: FloatProperty(
        name="Rust Erosion", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Alpha-cutout rust holes along high-wear thin-shell edges",
    )


_REGISTERED = False


def ensure_registered():
    """Idempotently register ``Object.angelo_weathering`` in Blender."""
    global _REGISTERED
    if _REGISTERED and hasattr(bpy.types.Object, "angelo_weathering"):
        return
    try:
        bpy.utils.register_class(AngeloWeatheringSettings)
    except ValueError:
        pass
    if not hasattr(bpy.types.Object, "angelo_weathering"):
        bpy.types.Object.angelo_weathering = bpy.props.PointerProperty(type=AngeloWeatheringSettings)
    _REGISTERED = True


def register():
    ensure_registered()


def unregister():
    global _REGISTERED
    if hasattr(bpy.types.Object, "angelo_weathering"):
        del bpy.types.Object.angelo_weathering
    try:
        bpy.utils.unregister_class(AngeloWeatheringSettings)
    except (RuntimeError, ValueError):
        pass
    _REGISTERED = False
