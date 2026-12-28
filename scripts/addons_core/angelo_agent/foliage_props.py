# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live RNA PropertyGroup sliders and target helpers for Angelo Foliage Studio."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import foliage_gen_spec, foliage_spec, foliage_system, scatter_card, scatter_spec, scatter_system, scatter_wind
from .studios.treegen import spec as treegen_spec
from .ui_text import iface_, n_

TAB_ITEMS = (
    ("PAINT", n_("Paint"), n_("Multi-species palette brush, single stamp, fill, select and reapply")),
    ("BOTANY", n_("Botany"), n_("Grow 2,137 native procedural trees, shrubs, flowers, rocks, turf & ocean PBR")),
    ("GENERATE", n_("Photo"), n_("Turn one plant photo into a game-ready foliage asset")),
    ("BIOMES", n_("Biomes"), n_("Apply biome presets or terrain erosion masks")),
)

TG_KIND_ITEMS = tuple((k, k.title() if k != "ALL" else n_("All Kinds"), k) for k in treegen_spec.SPECIES_KINDS)
TG_HABIT_ITEMS = tuple((h, h.title(), h) for h in treegen_spec.TREE_HABITS)
TG_DETAIL_ITEMS = (
    ("BALANCED", n_("Balanced (Cards)"), n_("Fast leaf cards for forests and game engines")),
    ("CLOSEUP", n_("Close-Up (3D Leaves)"), n_("Detailed 3D outer leaves for hero shots")),
)
TG_RES_ITEMS = (
    ("256", "256", n_("256px fast preview")),
    ("512", "512", n_("512px game-ready default")),
    ("1024", "1024", n_("1K detailed PBR")),
    ("2048", "2048", n_("2K hero PBR")),
)
TG_SHADER_ITEMS = (
    ("PORTABLE", n_("OpenPBR / glTF"), n_("Physically based material ready for Cycles, EEVEE & game engines")),
    ("STYLIZED", n_("Stylized / Anime"), n_("Soft backlit canopy look for stylized scenes")),
)
TG_GROUND_ITEMS = tuple((g, g.title(), g) for g in treegen_spec.GROUND_PRESETS)
TG_TURF_Q_ITEMS = (
    ("LIGHT", n_("Light"), n_("Low-poly turf patch")),
    ("BALANCED", n_("Balanced"), n_("Balanced grass blades")),
    ("FINE", n_("Fine"), n_("Dense hero turf")),
)

MASK_ITEMS = (
    ("", n_("Whole Surface"), n_("Fill the entire active surface mesh")),
    ("angelo_sediment_mask", n_("Erosion: Sediment"), n_("Valleys and flat sediment basins from Terrain Erosion")),
    ("angelo_cliff_mask", n_("Erosion: Cliff"), n_("Steep rocky cliff faces from Terrain Erosion")),
    ("angelo_flow_mask", n_("Erosion: Flow"), n_("Water channels and drainage paths from Terrain Erosion")),
)

SYNC_FIELDS = frozenset({
    "spacing", "scale_min", "scale_max", "align", "tilt", "yaw", "wind",
    "slope_min", "slope_max", "use_height", "height_min", "height_max", "group",
})


def _biome_items(_self, _context):
    items = []
    for stem in sorted(scatter_card.presets()):
        label = scatter_card.BIOME_LABELS.get(stem, (stem, ""))[0]
        items.append((stem, str(iface_(label)), stem))
    return items or [("meadow", "Meadow", "meadow")]


def _active_ctx_palette():
    ctx = bpy.context
    system = foliage_system.find_target_system(ctx)
    if system is None:
        return ctx, None, [], 0
    palette = foliage_system.read_palette(system)
    wm = getattr(ctx, "window_manager", None)
    st = getattr(wm, "angelo_foliage_studio", None) if wm is not None else None
    idx = min(int(getattr(st, "active_species", 0)), max(0, len(palette) - 1)) if palette else 0
    return ctx, system, palette, idx


def _make_mix_prop(slot_idx):
    def _get(_self):
        _c, _s, palette, _i = _active_ctx_palette()
        return float(palette[slot_idx].get("mix_weight", 1.0)) if slot_idx < len(palette) else 1.0

    def _set(_self, value):
        _c, system, palette, _i = _active_ctx_palette()
        if system is None or slot_idx >= len(palette):
            return
        palette[slot_idx]["mix_weight"] = max(0.1, min(100.0, float(value)))
        foliage_system.save_palette(system, palette)
    return FloatProperty(name="Mix", min=0.1, max=100.0, soft_min=0.1, soft_max=10.0,
                         precision=2, get=_get, set=_set)


def _species_prop(field, default, kind="FLOAT", **kw):
    def _get(_self):
        _c, _s, palette, idx = _active_ctx_palette()
        val = palette[idx].get(field, default) if idx < len(palette) else default
        return (bool(val) if kind == "BOOL" else (str(val) if kind == "STRING" else float(val)))

    def _set(_self, value):
        ctx, system, palette, idx = _active_ctx_palette()
        if system is None or idx >= len(palette):
            return
        sp = dict(palette[idx])
        sp[field] = bool(value) if kind == "BOOL" else (str(value) if kind == "STRING" else float(value))
        palette[idx] = foliage_spec.normalize_species(sp, idx)
        if field in SYNC_FIELDS:
            try:
                foliage_system.sync_palette(ctx, system, palette, old_to_new={i: i for i in range(len(palette))})
            except scatter_spec.ScatterError:
                foliage_system.save_palette(system, palette)
        else:
            foliage_system.save_palette(system, palette)

    if kind == "BOOL":
        return BoolProperty(get=_get, set=_set, **kw)
    if kind == "STRING":
        return StringProperty(get=_get, set=_set, **kw)
    return FloatProperty(get=_get, set=_set, **kw)


def _wind_prop(key, default, **kw):
    def _get(_self):
        system = foliage_system.find_target_system(bpy.context)
        wind_obj = scatter_wind.wind_of(system) if system is not None else None
        if wind_obj is None:
            return float(default)
        try:
            return float(scatter_wind.settings(wind_obj, system).get(key, default))
        except scatter_spec.ScatterError:
            return float(default)

    def _set(_self, value):
        ctx = bpy.context
        system = foliage_system.find_target_system(ctx)
        wind_obj = scatter_wind.wind_of(system) if system is not None else None
        if system is None or wind_obj is None:
            return
        try:
            cfg = scatter_wind.settings(wind_obj, system)
            cfg[key] = float(value)
            scatter_wind.apply(ctx, system, **cfg)
        except scatter_spec.ScatterError:
            pass
    return FloatProperty(get=_get, set=_set, **kw)


def _sys_input_prop(socket_name, default, **kw):
    def _get(_self):
        system = foliage_system.find_target_system(bpy.context)
        if system is None:
            return float(default)
        try:
            val = scatter_system.get_input(system, socket_name)
            return float(val) if val is not None else float(default)
        except (KeyError, TypeError, ValueError):
            return float(default)

    def _set(_self, value):
        system = foliage_system.find_target_system(bpy.context)
        if system is None:
            return
        try:
            scatter_system.set_inputs(system, {socket_name: float(value)})
        except (KeyError, TypeError, scatter_spec.ScatterError):
            pass
    return FloatProperty(get=_get, set=_set, **kw)


def auto_ground_surface(context, exclude_objs):
    """Pick active mesh if not in ``exclude_objs``, else the largest visible non-scatter mesh in the scene."""
    excl = set(exclude_objs)
    active = getattr(context, "active_object", None)
    if active is not None and active.type == "MESH" and active not in excl and scatter_wind.system_of(active) is None:
        return active
    candidates = [o for o in context.scene.objects if o.type == "MESH" and o not in excl
                  and not o.hide_viewport and scatter_wind.system_of(o) is None]
    if not candidates:
        return None
    candidates.sort(key=lambda o: float(o.dimensions.x) * float(o.dimensions.y), reverse=True)
    return candidates[0]


def resolve_system(context, name=""):
    if name:
        obj = bpy.data.objects.get(name)
        return obj if (obj is not None and scatter_system.current(obj)) else None
    return foliage_system.find_target_system(context)


class ANGELO_PG_foliage_studio(bpy.types.PropertyGroup):
    tab: EnumProperty(name="Tab", items=TAB_ITEMS, default="PAINT")
    tool: EnumProperty(name="Tool", items=foliage_spec.TOOL_ITEMS, default="PAINT")
    radius_m: FloatProperty(name="Size", description="Brush radius in scene meters",
                            default=1.5, min=0.05, max=50.0, subtype="DISTANCE")
    use_world_radius: BoolProperty(name="World Size", description="Keep brush size in world meters on the surface",
                                   default=True)
    radius_px: IntProperty(name="Screen Radius", description="Brush radius in pixels when World Size is off",
                           default=60, min=6, max=600, subtype="PIXEL")
    density: FloatProperty(name="Density (/m²)", description="Target plants per square meter under the brush",
                           default=4.0, min=0.05, max=100.0)
    use_brush_density: BoolProperty(name="Use Brush Density",
                                    description="Override each species' default density with the brush density slider",
                                    default=True)
    strength: FloatProperty(name="Strength", description="Stroke probability at the brush center",
                            default=0.75, min=0.0, max=1.0, subtype="FACTOR")
    hardness: FloatProperty(name="Hardness", description="Hard core share of the brush radius (1 = hard edge)",
                            default=0.5, min=0.0, max=1.0, subtype="FACTOR")
    keep_apart: BoolProperty(name="Keep Plants Apart", description="Prevent overlaps using collision spacing",
                             default=True)
    spacing_pct: FloatProperty(name="Spacing (%)", description="Collision spacing as percentage of footprint width",
                               default=100.0, min=0.0, max=300.0, subtype="PERCENTAGE")
    erase_target_density: FloatProperty(
        name="Target Density", description="0 removes everything; >0 thins down to this density per m²",
        default=0.0, min=0.0, max=100.0)
    every_layer: BoolProperty(name="All Species", description="Erase or Reapply affects every species in the system",
                              default=False)
    surface_filter: EnumProperty(name="Surface", items=foliage_spec.SURFACE_FILTERS, default="ALL_VISIBLE")
    reapply_scale: BoolProperty(name="Scale", default=True)
    reapply_rotation: BoolProperty(name="Align & Tilt", default=True)
    reapply_z_offset: BoolProperty(name="Z-Offset", default=True)
    reapply_smooth: BoolProperty(name="Smooth Clumps", default=False)
    relax: FloatProperty(name="Relax", default=1.5, min=1.0, max=10.0)
    active_species: IntProperty(name="Active Species", default=0, min=0)
    show_placement: BoolProperty(name="Placement & Filter", default=False)
    show_wind: BoolProperty(name="Wind & Viewport", default=False)
    show_library: BoolProperty(name="My Library", default=False)

    # Live RNA sliders for active species placement & filtering.
    sp_name: _species_prop("name", "Plant", kind="STRING", name=n_("Name"), maxlen=48)
    sp_group: _species_prop("group", "", kind="STRING", name=n_("Group"), maxlen=32)
    sp_density: _species_prop("density", 2.0, name=n_("Species Density"), min=0.01, max=200.0, soft_max=40.0)
    sp_spacing: _species_prop("spacing", 0.75, name=n_("Spacing Factor"), min=0.0, max=5.0)
    sp_scale_min: _species_prop("scale_min", 0.85, name=n_("Scale Min"), min=0.05, max=20.0, soft_max=3.0)
    sp_scale_max: _species_prop("scale_max", 1.15, name=n_("Scale Max"), min=0.05, max=20.0, soft_max=3.0)
    sp_z_offset: _species_prop("z_offset", -0.02, name=n_("Z-Offset (Sink)"), min=-2.0, max=2.0,
                               soft_min=-0.25, soft_max=0.25, subtype="DISTANCE")
    sp_align: _species_prop("align", 0.25, name=n_("Align to Surface"), min=0.0, max=1.0, subtype="FACTOR")
    sp_tilt: _species_prop("tilt", 8.0, name=n_("Random Tilt (°)"), min=0.0, max=60.0)
    sp_yaw: _species_prop("yaw", True, kind="BOOL", name=n_("Random Yaw"))
    sp_slope_min: _species_prop("slope_min", 0.0, name=n_("Min Slope (°)"), min=0.0, max=90.0)
    sp_slope_max: _species_prop("slope_max", 45.0, name=n_("Max Slope (°)"), min=0.0, max=90.0)
    sp_use_height: _species_prop("use_height", False, kind="BOOL", name=n_("Height Filter"))
    sp_height_min: _species_prop("height_min", -100.0, name=n_("Min Height"), min=-10000.0, max=10000.0, subtype="DISTANCE")
    sp_height_max: _species_prop("height_max", 100.0, name=n_("Max Height"), min=-10000.0, max=10000.0, subtype="DISTANCE")
    sp_wind: _species_prop("wind", 0.85, name=n_("Wind Sway"), min=0.0, max=2.0)

    # Live Wind & Viewport controls.
    wind_direction: _wind_prop("direction", 0.0, name=n_("Wind Direction (°)"), min=0.0, max=360.0)
    wind_gust_speed: _wind_prop("frequency", 1.0, name=n_("Gust Speed"), min=0.1, max=5.0)
    proc_density_scale: _sys_input_prop("Density Scale", 1.0, name="Procedural Fill", min=0.0, max=5.0)  # i18n: Scatter Geometry Nodes socket name
    cull_distance: _sys_input_prop("Cull Distance", 0.0, name="Cull Distance", min=0.0, max=5000.0, subtype="DISTANCE")  # i18n: Scatter Geometry Nodes socket name

    # Generate tab (Photo -> Game-Ready Foliage)
    gen_photo_path: StringProperty(name="Plant Photo", description="Photo of one plant or botanical sprite sheet",
                                   subtype="FILE_PATH", default="")
    gen_name: StringProperty(name="Name", description="Name for the generated plant asset", default="", maxlen=48)
    gen_shape: EnumProperty(name="Shape", items=foliage_gen_spec.PLANT_SHAPES, default="AUTO")
    gen_budget: EnumProperty(name="Detail", items=foliage_gen_spec.POLY_BUDGETS, default="MEDIUM")
    gen_use_ai: BoolProperty(name="Use AI Atlas",
                             description="Generate a 2K parts atlas with your connected image provider (off = free local cutout)",
                             default=True)
    gen_use_volumetric: BoolProperty(name="3D Volumetric Buds",
                                     description="Generate clean-quad 3D buds with Meshy T3 / Tripo when available",
                                     default=False)
    gen_add_lods: BoolProperty(name="Auto-LODs", description="Build LOD1/LOD2 chain on the generated plant",
                               default=False)

    # Biomes tab
    biome_preset: EnumProperty(name="Biome", items=_biome_items)
    biome_mask_attr: EnumProperty(name="Mask", items=MASK_ITEMS, default="")
    biome_density: FloatProperty(name="Fill Density", default=2.0, min=0.05, max=100.0)

    # Botany tab (TreeGen Native — 2,137 species + turf/soil/ocean PBR)
    tg_search: StringProperty(name="Search", description="Filter 2,137 botanical species by name", default="", maxlen=64)
    tg_kind: EnumProperty(name="Kind", items=TG_KIND_ITEMS, default="ALL")
    tg_species: StringProperty(name="Species", description="TreeGen botanical species name", default="English Oak", maxlen=64)
    tg_seed: IntProperty(name="Seed", default=1, min=0, max=1000000)
    tg_height: FloatProperty(name="Height (0=Auto)", description="Target height in metres (0 uses species default)",
                             default=0.0, min=0.0, max=120.0, subtype="DISTANCE")
    tg_habit: EnumProperty(name="Habit", items=TG_HABIT_ITEMS, default="natural")
    tg_detail: EnumProperty(name="Detail", items=TG_DETAIL_ITEMS, default="BALANCED")
    tg_resolution: EnumProperty(name="Texture", items=TG_RES_ITEMS, default="512")
    tg_shader_mode: EnumProperty(name="Shader", items=TG_SHADER_ITEMS, default="PORTABLE")
    tg_autumn: FloatProperty(name="Autumn", default=0.0, min=0.0, max=1.0, subtype="FACTOR")
    tg_density: FloatProperty(name="Foliage Density", default=1.0, min=0.0, max=1.8)
    tg_leaf_size: FloatProperty(name="Leaf Size (0=Auto)", description="Physical leaf size in metres (0 uses species default)",
                                default=0.0, min=0.0, max=0.8, subtype="DISTANCE")
    tg_droop: FloatProperty(name="Droop (0=Auto)", description="Branch droop override (0 uses species default)",
                            default=0.0, min=0.0, max=2.0)
    tg_add_lods: BoolProperty(name="Parametric LODs", default=False)
    tg_add_impostor: BoolProperty(name="Octahedral Impostor", default=False)
    tg_wind_flutter: BoolProperty(name="Wind Flutter", default=False)
    tg_add_to_palette: BoolProperty(name="Add to Paint Palette", default=False)
    tg_show_ground: BoolProperty(name="Ground & Ocean PBR", default=False)
    tg_ground_preset: EnumProperty(name="Preset", items=TG_GROUND_ITEMS, default="meadow")
    tg_turf_quality: EnumProperty(name="Quality", items=TG_TURF_Q_ITEMS, default="BALANCED")
    tg_ground_metres: FloatProperty(name="Tile Size", default=2.0, min=0.5, max=32.0, subtype="DISTANCE")
    tg_soil_wetness: FloatProperty(name="Soil Wetness", description="Porosity-based soil darkening and wetness sheen",
                                   default=0.0, min=0.0, max=1.0, subtype="FACTOR")
    tg_water_metres: FloatProperty(name="Ocean Tile", default=32.0, min=4.0, max=256.0, subtype="DISTANCE")
    tg_water_wind: FloatProperty(name="Wind (m/s)", default=10.0, min=1.0, max=30.0)
    tg_water_choppiness: FloatProperty(name="Choppiness", default=1.0, min=0.0, max=2.0, subtype="FACTOR")


for _slot in range(foliage_spec.MAX_SPECIES):
    ANGELO_PG_foliage_studio.__annotations__[f"mix_{_slot}"] = _make_mix_prop(_slot)
