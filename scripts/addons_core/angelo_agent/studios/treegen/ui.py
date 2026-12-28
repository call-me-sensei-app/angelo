# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Botany tab drawer embedded inside Angelo Foliage Studio (2,137 native species, turf/soil & ocean PBR)."""

from ...ui_text import iface_
from . import native as tg_native
from . import spec as tg_spec


def draw_botany_tab(layout, context, settings):
    """Draw the native TreeGen Botany generator inside Foliage Studio's docked sidebar."""
    status = tg_native.native_status()
    box = layout.box()
    if not status.get("available"):
        box.label(text=iface_("TreeGen Native library not loaded"), icon="ERROR", translate=False)
        if status.get("error"):
            box.label(text=str(status["error"])[:96], translate=False)
        return

    count = int(status.get("species_count", 0))
    box.label(
        text=iface_("Botany Library ({count:,} species · C++ Native)", count=count),
        icon="OUTLINER_OB_CURVES",
        translate=False,
    )
    col = box.column(align=True)
    col.prop(settings, "tg_search", text="", icon="VIEWZOOM")
    col.prop(settings, "tg_kind", text=iface_("Category"), translate=False)

    matches = tg_native.search_species(query=settings.tg_search, kind=settings.tg_kind, limit=12)
    if matches:
        list_box = box.box()
        for item in matches[:8]:
            row = list_box.row(align=True)
            is_cur = item["name"].lower() == str(settings.tg_species).strip().lower()
            lbl = f"{item['name']} ({item['kind']})"
            op = row.operator("angelo.treegen_pick_species", text=lbl, depress=is_cur, translate=False)
            op.species = item["name"]
    else:
        box.label(text=iface_("No matching species"), translate=False)

    pbox = layout.box()
    pbox.label(text=iface_("Recipe: {name}", name=settings.tg_species or "English Oak"), icon="MODIFIER", translate=False)
    pcol = pbox.column(align=True)
    pcol.use_property_split = True
    pcol.prop(settings, "tg_species")
    pcol.prop(settings, "tg_seed")
    pcol.prop(settings, "tg_height")
    pcol.prop(settings, "tg_habit")
    pcol.prop(settings, "tg_detail")
    pcol.prop(settings, "tg_resolution")
    pcol.prop(settings, "tg_shader_mode")
    pcol.prop(settings, "tg_autumn", slider=True)
    pcol.prop(settings, "tg_density")
    pcol.prop(settings, "tg_leaf_size")
    pcol.prop(settings, "tg_droop")
    pcol.prop(settings, "tg_add_lods")
    if settings.tg_add_lods:
        pcol.prop(settings, "tg_add_impostor")
    pcol.prop(settings, "tg_wind_flutter")
    pcol.prop(settings, "tg_add_to_palette")

    arow = pbox.row(align=True)
    arow.scale_y = 1.35
    op_grow = arow.operator("angelo.treegen_grow", text=iface_("Grow New"), icon="PLAY", translate=False)
    op_grow.update_active = False

    active = getattr(context, "active_object", None)
    has_recipe = active is not None and active.type == "MESH" and bool(active.get(tg_spec.TREEGEN_RECIPE_KEY))
    if has_recipe:
        op_upd = arow.operator("angelo.treegen_grow", text=iface_("Update Active"), icon="FILE_REFRESH", translate=False)
        op_upd.update_active = True
        arow.operator("angelo.treegen_sync_active", text="", icon="EYEDROPPER", translate=False)

    srow = pbox.row(align=True)
    op_lib = srow.operator("angelo.treegen_grow", text=iface_("Grow & Save to Library"), icon="ASSET_MANAGER", translate=False)
    op_lib.save_asset = True
    if has_recipe:
        srow.operator("angelo.treegen_bake_lods", text=iface_("Bake LODs"), icon="MOD_DECIM", translate=False)

    gbox = layout.box()
    head = gbox.row(align=True)
    head.prop(
        settings, "tg_show_ground",
        icon="TRIA_DOWN" if settings.tg_show_ground else "TRIA_RIGHT",
        text=iface_("Ground Turf, Soil & Ocean PBR"),
        emboss=False,
        translate=False,
    )
    if settings.tg_show_ground:
        gcol = gbox.column(align=True)
        gcol.use_property_split = True
        gcol.prop(settings, "tg_ground_preset")
        gcol.prop(settings, "tg_turf_quality")
        gcol.prop(settings, "tg_ground_metres")
        gcol.prop(settings, "tg_soil_wetness", slider=True)
        gbox.operator("angelo.treegen_ground", text=iface_("Generate Turf & Soil"), icon="MESH_GRID", translate=False)
        gbox.separator()
        wcol = gbox.column(align=True)
        wcol.use_property_split = True
        wcol.prop(settings, "tg_water_metres")
        wcol.prop(settings, "tg_water_wind")
        wcol.prop(settings, "tg_water_choppiness", slider=True)
        gbox.operator("angelo.treegen_water", text=iface_("Generate Ocean Water PBR"), icon="MOD_OCEAN", translate=False)
