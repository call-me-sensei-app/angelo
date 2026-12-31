# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``Object.angelo_weathering`` PropertyGroup: per-object shader knobs read via Object Attribute nodes.

Keeping all per-object weathering knobs on the Object allows multiple objects to share a single
spliced Principled material with ONE EEVEE/Cycles shader compilation and zero recompiles when
artists adjust sliders. Unweathered objects default to ``strength = 0.0`` and render unchanged.
"""

import math

import bpy
from bpy.props import FloatProperty, StringProperty
from bpy.types import PropertyGroup


def _tag_redraw(self, _context):
    owner = self.id_data
    if isinstance(owner, bpy.types.Object):
        owner.update_tag(refresh={"OBJECT"})


def _sync_scratch_dir_rad(self, context):
    rad = math.radians(float(self.scratch_direction_deg))
    if abs(float(self.scratch_direction_rad) - rad) > 1e-6:
        self.scratch_direction_rad = rad
    _tag_redraw(self, context)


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
    # Per-object zero-recompile Anisotropic Scratches knobs (scratch_amount=0 => exact passthrough).
    scratch_preset: StringProperty(
        name="Scratch Preset", default="", description="Last applied Anisotropic Scratches preset",
    )
    scratch_amount: FloatProperty(
        name="Scratch Amount", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_tag_redraw,
        description="Master anisotropic scratch contribution (0 disables scratches on shared materials)",
    )
    scratch_density: FloatProperty(
        name="Scratch Density", min=0.0, max=1.0, default=0.55, subtype="FACTOR", update=_tag_redraw,
        description="Coverage frequency of directional micro-scratches",
    )
    scratch_width_m: FloatProperty(
        name="Scratch Width (m)", min=0.00001, max=0.05, default=0.00045, precision=5, update=_tag_redraw,
        description="Physical groove width in meters",
    )
    scratch_length_m: FloatProperty(
        name="Scratch Length (m)", min=0.0005, max=2.0, default=0.045, precision=4, update=_tag_redraw,
        description="Physical scratch segment length in meters",
    )
    scratch_direction_deg: FloatProperty(
        name="Scratch Direction (deg)", min=-360.0, max=360.0, default=0.0, update=_sync_scratch_dir_rad,
        description="Primary groove orientation in degrees",
    )
    scratch_direction_rad: FloatProperty(
        name="Scratch Direction (rad)", min=-6.2832, max=6.2832, default=0.0, update=_tag_redraw,
        description="Primary groove orientation in radians (read by shader attribute)",
    )
    scratch_spread: FloatProperty(
        name="Direction Spread", min=0.0, max=1.0, default=0.35, subtype="FACTOR", update=_tag_redraw,
        description="Angular variation across scratches (0 = parallel, 1 = omnidirectional)",
    )
    scratch_curvature: FloatProperty(
        name="Scratch Curvature", min=0.0, max=1.0, default=0.25, subtype="FACTOR", update=_tag_redraw,
        description="Arc bend and circular polish swirl curvature",
    )
    scratch_anisotropy: FloatProperty(
        name="Scratch Anisotropy", min=0.0, max=1.0, default=0.88, subtype="FACTOR", update=_tag_redraw,
        description="Cycles Principled BSDF directional highlight stretch strength",
    )
    scratch_roughness: FloatProperty(
        name="Scratch Roughness", min=0.01, max=1.0, default=0.22, subtype="FACTOR", update=_tag_redraw,
        description="Perceptual roughness along micro-scratch grooves",
    )
    scratch_relief: FloatProperty(
        name="Groove Relief", min=0.0, max=1.0, default=0.15, subtype="FACTOR", update=_tag_redraw,
        description="Subtle groove sidewall micro-normal relief (also drives EEVEE glint preview)",
    )
    scratch_scale: FloatProperty(
        name="Scratch Scale", min=0.001, max=1000.0, default=1.0, update=_tag_redraw,
        description="Coordinate scale multiplier for procedural scratches",
    )
    scratch_seed: FloatProperty(
        name="Scratch Seed", min=0.0, max=100000.0, default=7.0, update=_tag_redraw,
        description="Deterministic scratch pattern seed",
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
