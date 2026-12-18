# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Jewelry Studio Blender operators, corner card adapter, and + menu registration."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    jewelry_build_ops as jbuild,
    jewelry_card as card_mod,
    jewelry_preflight_ops as jpre,
    jewelry_ui_actions as jact,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .jewelry_spec import ALLOY_NAMES, GEM_CUTS, GEM_SPECIES, RING_SIZE_SYSTEMS, SHANK_PROFILES
from .ui_text import n_, rpt_

TITLE = n_("Jewelry Studio")
WHY = n_("Millimeter rings, calibrated gems & cutters, prongs/bezels/pave, engraving & casting preflight")
GLYPH = "jewelry_studio"
_MSG_NO_SCENE = n_("No active scene available for Jewelry Studio.")


class _JewelrySource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None
        self._saved_shading = {}

    def snapshot(self):
        win, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = self.scope.active() if self.scope else bpy.context.active_object
        sel = card_ctx.scope_selected(self.scope)
        is_mm = bool(scene and scene.unit_settings.system == "METRIC" and scene.unit_settings.length_unit == "MILLIMETERS")
        ring_o, gem_o = jact.detect_ring_gem(scene, obj, sel)
        return card_mod.Snapshot(
            active_name=obj.name if obj else "",
            active_type=obj.type if obj else "",
            is_mm_scene=is_mm,
            selected_count=len(sel),
            keep_clear=card_keep_clear.view_screen(sel or ([obj] if obj else [])),
            detected_ring=ring_o.name if ring_o else "",
            detected_gem=gem_o.name if gem_o else "",
            default_output_dir=pal.resolve_project_output_dir("Exports/Jewelry"),
            heatmap_active=jact.is_heatmap_shading(win, self._saved_shading),
        )

    def apply(self, action, params, host=None):
        win, scene, layer = card_scene.scene_and_layer(self.card, self.scope, host)
        if scene is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        obj = self.scope.active() if self.scope else bpy.context.active_object
        sel = card_ctx.scope_selected(self.scope)
        return jact.apply_action(
            action, params, window=win, scene=scene, view_layer=layer,
            active_obj=obj, selected=sel, saved_shading=self._saved_shading,
        )


class ANGELO_OT_jewelry_studio_card(bpy.types.Operator):
    """Open the Jewelry Studio corner card"""

    bl_idname = "angelo.jewelry_studio_card"
    bl_label = "Jewelry Studio"
    bl_description = "Open Jewelry Studio: millimeter rings, calibrated gems & cutters, prongs/bezels/pave, engraving & casting preflight"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _JewelrySource(scope)
        card = card_mod.JewelryCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_jewelry_mm_scene(bpy.types.Operator):
    """Configure the active scene for millimeter jewelry modeling (1 mm grid, 0.5 mm clip start)"""

    bl_idname = "angelo.jewelry_mm_scene"
    bl_label = "Setup Millimeter Jewelry Scene"
    bl_description = "Set scene units to millimeters with a 1 mm viewport grid and 0.5 mm near clip distance"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        jbuild.setup_millimeter_scene(context.scene)
        self.report({"INFO"}, rpt_(n_("Scene configured for millimeter jewelry modeling.")))
        return {"FINISHED"}


class ANGELO_OT_jewelry_ring_build(bpy.types.Operator):
    """Build a parametric ring shank from global US/EU/UK/JP size charts"""

    bl_idname = "angelo.jewelry_ring_build"
    bl_label = "Build Parametric Ring Shank"
    bl_description = "Generate a watertight parametric ring shank from US, EU, UK, or JP ring sizes"
    bl_options = {"REGISTER", "UNDO"}

    size_system: bpy.props.EnumProperty(name="Size System", items=[(s, s, "") for s in RING_SIZE_SYSTEMS], default="US")
    size_value: bpy.props.StringProperty(name="Size", default="7")
    profile: bpy.props.EnumProperty(name="Profile", items=[(p, p.replace("_", " ").title(), "") for p in SHANK_PROFILES], default="COMFORT_FIT")
    alloy: bpy.props.EnumProperty(name="Alloy", items=[(a, a.replace("_", " ").title(), "") for a in ALLOY_NAMES], default="GOLD_18K_YELLOW")

    def execute(self, context):
        obj, info = jbuild.build_ring_object(context.scene, {
            "size_system": self.size_system, "size_value": self.size_value,
            "profile": self.profile, "alloy": self.alloy, "setup_mm_scene": True,
        })
        self.report({"INFO"}, rpt_(n_("Created {name} ({d:.2f} mm ID)."), name=obj.name, d=info["inner_diameter_mm"]))
        return {"FINISHED"}


class ANGELO_OT_jewelry_gem_build(bpy.types.Operator):
    """Build a calibrated gemstone and optional boolean seat cutter"""

    bl_idname = "angelo.jewelry_gem_build"
    bl_label = "Build Calibrated Gemstone"
    bl_description = "Create a calibrated faceted or cabochon gemstone with spectral dispersion shader and boolean seat cutter"
    bl_options = {"REGISTER", "UNDO"}

    cut: bpy.props.EnumProperty(name="Cut", items=[(c, c.replace("_", " ").title(), "") for c in GEM_CUTS], default="ROUND_BRILLIANT")
    species: bpy.props.EnumProperty(name="Species", items=[(s, s.title(), "") for s in GEM_SPECIES], default="DIAMOND")
    size_mm: bpy.props.FloatProperty(name="Size (mm)", default=6.5, min=0.5, max=40.0)
    create_cutter: bpy.props.BoolProperty(name="Create Seat Cutter", default=True)

    def execute(self, context):
        gem_o, _cut, info = jbuild.build_gem_object(context.scene, {
            "cut": self.cut, "species": self.species, "size_mm": self.size_mm, "create_cutter": self.create_cutter,
        })
        self.report({"INFO"}, rpt_(n_("Created {name} ({ct:.2f} ct)."), name=gem_o.name, ct=info["gem"]["carat"]))
        return {"FINISHED"}


class ANGELO_OT_jewelry_preflight(bpy.types.Operator):
    """Audit selected jewelry meshes for castability, wall thickness, and precious metal weights"""

    bl_idname = "angelo.jewelry_preflight"
    bl_label = "Jewelry Casting Preflight & Weight"
    bl_description = "Check watertightness, self-intersections, overhangs, minimum wall thickness heatmap, and alloy weights"
    bl_options = {"REGISTER", "UNDO"}

    alloy: bpy.props.EnumProperty(name="Alloy", items=[(a, a.replace("_", " ").title(), "") for a in ALLOY_NAMES], default="GOLD_18K_YELLOW")
    min_wall_mm: bpy.props.FloatProperty(name="Min Wall (mm)", default=0.60, min=0.15, max=5.0)
    shrinkage_pct: bpy.props.FloatProperty(name="Shrinkage (%)", default=2.5, min=0.0, max=10.0)

    def execute(self, context):
        targets = [o for o in context.selected_objects if o.type == "MESH"] or None
        res = jpre.run_preflight_or_weight(
            context.scene, targets, alloy=self.alloy, min_wall_mm=self.min_wall_mm,
            shrinkage_pct=self.shrinkage_pct, create_heatmap=True,
        )
        self.report({"INFO"} if res["all_castable"] else {"WARNING"},
                    rpt_(n_("Weight: {wt:.2f} g ({alloy}), volume {vol:.1f} mm³."),
                         wt=res["selected_alloy_weight_g"], alloy=res["alloy_label"], vol=res["total_volume_mm3"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_jewelry_studio_card,
    ANGELO_OT_jewelry_mm_scene,
    ANGELO_OT_jewelry_ring_build,
    ANGELO_OT_jewelry_gem_build,
    ANGELO_OT_jewelry_preflight,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "jewelry_studio", TITLE, WHY, glyph=GLYPH, order=75,
        operator="angelo.jewelry_studio_card", owner="jewelry_ui", opens="card",
        keywords=("jewelry", "ring", "gem", "diamond", "prong", "bezel", "pave", "casting", "carat", "gold"),
    ))


def unregister():
    chat_destinations.unregister("jewelry_studio")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
