# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Typed v3.0.0 native agent actions for Angelo Foliage Studio & Photo-to-Foliage (NO_NUMPY_OK).

Imports ``numpy`` and ``bpy`` lazily inside execution functions so ``test_native_registry_bare_python``
imports this module cleanly without Blender or NumPy installed.
"""

from .action_schema_types import (
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

FOLIAGE_OPS = (
    "DESCRIBE",
    "CREATE_SYSTEM",
    "ADD_SPECIES",
    "REMOVE_SPECIES",
    "SET_SPECIES",
    "PAINT_STROKE",
    "ERASE_STROKE",
    "STAMP_SINGLE",
    "FILL_SURFACE",
    "REAPPLY_STROKE",
    "SET_WIND",
    "APPLY_BIOME",
    "LIST_LIBRARY",
    "IMPORT_LIBRARY",
    "SAVE_LIBRARY",
)
WIND_PRESETS = ("OFF", "GENTLE", "MODERATE", "STRONG")
SURFACE_FILTERS = ("ALL_VISIBLE", "ACTIVE_ONLY")
PLANT_SHAPES = ("AUTO", "FLOWER", "GRASS", "FERN", "SHRUB")
POLY_BUDGETS = ("LOW", "MEDIUM", "HERO")

FOLIAGE_STUDIO_SCHEMA = obj({
    "operation": enum(FOLIAGE_OPS, "DESCRIBE"),
    "system_object": nullable(text(64)),
    "surface_object": nullable(text(64)),
    "plant_objects": array(text(64), 0, 16, []),
    "species_name": nullable(text(48)),
    "species_index": nullable(integer(0, 15)),
    "enabled": nullable(boolean(True)),
    "mix_weight": nullable(number(0.1, 100.0)),
    "density": nullable(number(0.01, 200.0)),
    "spacing": nullable(number(0.0, 5.0)),
    "scale_min": nullable(number(0.05, 20.0)),
    "scale_max": nullable(number(0.05, 20.0)),
    "z_offset": nullable(number(-2.0, 2.0)),
    "align": nullable(number(0.0, 1.0)),
    "tilt": nullable(number(0.0, 60.0)),
    "yaw": nullable(boolean(True)),
    "slope_min": nullable(number(0.0, 90.0)),
    "slope_max": nullable(number(0.0, 90.0)),
    "use_height": nullable(boolean(False)),
    "height_min": nullable(number(-10000.0, 10000.0)),
    "height_max": nullable(number(-10000.0, 10000.0)),
    "wind_sway": nullable(number(0.0, 2.0)),
    "group": nullable(text(32)),
    "path_points": array(array(number(-10000.0, 10000.0), 3, 3), 0, 256, []),
    "direction": array(number(-10.0, 10.0), 3, 3, [0.0, 0.0, -1.0]),
    "radius_m": number(0.05, 100.0, 1.5),
    "use_brush_density": boolean(False),
    "strength": number(0.0, 1.0, 0.75),
    "hardness": number(0.0, 1.0, 0.5),
    "relax": number(1.0, 10.0, 1.5),
    "every_layer": boolean(False),
    "erase_target_density": number(0.0, 200.0, 0.0),
    "keep_apart": boolean(True),
    "spacing_pct": number(0.0, 500.0, 100.0),
    "surface_filter": enum(SURFACE_FILTERS, "ALL_VISIBLE"),
    "scale_override": nullable(number(0.05, 50.0)),
    "yaw_deg": nullable(number(-360.0, 360.0)),
    "do_scale": boolean(True),
    "do_rotation": boolean(True),
    "do_z_offset": boolean(False),
    "do_smooth": boolean(False),
    "mask_attr": nullable(text(64)),
    "wind_preset": enum(WIND_PRESETS, "GENTLE"),
    "wind_direction_deg": nullable(number(0.0, 360.0)),
    "wind_speed": nullable(number(0.1, 5.0)),
    "biome_preset": nullable(text(48)),
    "library_id": nullable(text(64)),
    "seed": integer(0, 1000000, 0),
}, required=("operation",))

FOLIAGE_GENERATE_SCHEMA = obj({
    "photo_path": text(512),
    "plant_name": nullable(text(48)),
    "shape": enum(PLANT_SHAPES, "AUTO"),
    "budget": enum(POLY_BUDGETS, "MEDIUM"),
    "add_to_palette": boolean(True),
    "add_lods": boolean(False),
    "save_asset": boolean(True),
    "surface_object": nullable(text(64)),
    "system_object": nullable(text(64)),
    "seed": integer(0, 1000000, 0),
}, required=("photo_path",))

FOLIAGE_SCHEMAS = {
    "foliage_studio": FOLIAGE_STUDIO_SCHEMA,
    "foliage_generate": FOLIAGE_GENERATE_SCHEMA,
}
FOLIAGE_SCENE_KINDS = frozenset(FOLIAGE_SCHEMAS.keys())
FOLIAGE_MUTATIONS = {
    "foliage_studio": ("scene", "object", "mesh", "modifiers"),
    "foliage_generate": ("scene", "object", "mesh", "materials", "images"),
}
FOLIAGE_GEOMETRY_KEEPS = frozenset(FOLIAGE_SCHEMAS.keys())
FOLIAGE_NOTES = {
    "foliage_studio": (
        "foliage_studio: multi-species Foliage Studio manager and stroke engine (DESCRIBE, CREATE_SYSTEM, "
        "ADD_SPECIES, REMOVE_SPECIES, SET_SPECIES, PAINT_STROKE, ERASE_STROKE, STAMP_SINGLE, FILL_SURFACE, "
        "REAPPLY_STROKE, SET_WIND, APPLY_BIOME, LIST_LIBRARY, IMPORT_LIBRARY, SAVE_LIBRARY) returning JSON receipts."
    ),
    "foliage_generate": (
        "foliage_generate: Photo-to-Foliage local pipeline converting one plant photo into a curved quad botanical "
        "mesh with border-flood cutout alpha, PBR + translucent backlit shader, wind_mask, optional LODs, and library save."
    ),
}


def foliage_spec_rules():
    def _canon_studio(result, _raw):
        p = result["parameters"]
        op = p["operation"]
        if op in {"PAINT_STROKE", "ERASE_STROKE", "STAMP_SINGLE", "REAPPLY_STROKE"} and not p.get("path_points"):
            raise ValueError(f"foliage_studio {op} requires non-empty path_points")
        if op == "CREATE_SYSTEM" and (not p.get("surface_object") or not p.get("plant_objects")):
            raise ValueError("foliage_studio CREATE_SYSTEM requires surface_object and plant_objects")
        if op == "IMPORT_LIBRARY" and not p.get("library_id"):
            raise ValueError("foliage_studio IMPORT_LIBRARY requires library_id")
    return {"foliage_studio": _canon_studio}


def foliage_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    if kind not in FOLIAGE_SCHEMAS:
        return []
    refs = []
    for k in ("system_object", "surface_object"):
        v = p.get(k)
        if isinstance(v, str) and v.strip():
            refs.append(v)
    for item in p.get("plant_objects") or ():
        if isinstance(item, str) and item.strip():
            refs.append(item)
    return refs


def _resolve_live(scene, originals, aliases, ref):
    import bpy
    if not ref:
        return None
    return originals.get(ref) or aliases.get(ref) or scene.objects.get(ref) or bpy.data.objects.get(ref)


def execute_foliage_live_item(live_scene, item, originals, aliases):
    """Execute a foliage_studio or foliage_generate payload against the live Blender scene."""
    import bpy
    from . import foliage_gen_ops, foliage_library, foliage_spec, foliage_stroke, foliage_system
    from . import scatter_card, scatter_spec, scatter_wind
    from .refusal_codes import RefusalError

    ctx = bpy.context
    kind, p = item["kind"], item["params"]
    if kind == "foliage_generate":
        try:
            receipt = foliage_gen_ops.start_generation(
                ctx, p["photo_path"], name=p.get("plant_name") or "", shape_hint=p.get("shape", "AUTO"),
                budget=p.get("budget", "MEDIUM"), use_ai=False, use_volumetric=False,
                add_to_palette=bool(p.get("add_to_palette", True)), add_lods=bool(p.get("add_lods", False)),
                save_asset=bool(p.get("save_asset", True)), seed=int(p.get("seed", 0)), sync=True)
            return receipt
        except scatter_spec.ScatterError as err:
            raise RefusalError(str(err), code=err.code) from None

    op = p["operation"]
    sys_obj = (_resolve_live(live_scene, originals, aliases, p.get("system_object"))
               or foliage_system.find_target_system(ctx))
    surf_obj = _resolve_live(live_scene, originals, aliases, p.get("surface_object"))

    if op == "LIST_LIBRARY":
        return {"operation": op, "plants": foliage_library.list_library_plants()}
    if op == "DESCRIBE":
        if sys_obj is None:
            return {"operation": op, "systems": [o.name for o in foliage_system.list_systems(live_scene)]}
        return {"operation": op, **foliage_system.describe_system(sys_obj)}
    if op == "IMPORT_LIBRARY":
        plant = foliage_library.import_library_plant(ctx, p["library_id"])
        if sys_obj is not None or surf_obj is not None:
            sys_obj, idx = foliage_system.add_species(ctx, sys_obj, [plant], name=plant.name, surface=surf_obj)
            return {"operation": op, "object": plant.name, "system": sys_obj.name, "species_index": idx}
        return {"operation": op, "object": plant.name}
    if op == "SAVE_LIBRARY":
        plants = [_resolve_live(live_scene, originals, aliases, nm) for nm in p.get("plant_objects") or ()]
        target = next((o for o in plants if o is not None and o.type == "MESH"), None)
        if target is None and sys_obj is not None:
            pal = foliage_system.read_palette(sys_obj)
            idx = foliage_spec.resolve_species_index(pal, p.get("species_name") or p.get("species_index") or 0)
            if idx >= 0 and pal[idx].get("objects"):
                target = bpy.data.objects.get(pal[idx]["objects"][0])
        if target is None:
            raise RefusalError("SAVE_LIBRARY requires a mesh in plant_objects or system species", code="VALIDATION")
        return {"operation": op, "object": target.name, **foliage_library.save_plant_asset(target)}
    if op in {"CREATE_SYSTEM", "ADD_SPECIES"}:
        plants = [o for nm in p.get("plant_objects") or ()
                  if (o := _resolve_live(live_scene, originals, aliases, nm)) is not None]
        if not plants:
            raise RefusalError(f"{op} requires valid plant_objects", code="VALIDATION")
        target_sys = None if op == "CREATE_SYSTEM" else sys_obj
        sys_obj, idx = foliage_system.add_species(
            ctx, target_sys, plants, name=p.get("species_name") or plants[0].name, surface=surf_obj)
        return {"operation": op, "system": sys_obj.name, "species_index": idx, **foliage_system.describe_system(sys_obj)}
    if sys_obj is None:
        raise RefusalError("No foliage system found; pass system_object or run CREATE_SYSTEM first", code="STALE_CONTEXT")
    if op == "REMOVE_SPECIES":
        pal = foliage_system.read_palette(sys_obj)
        idx = foliage_spec.resolve_species_index(pal, p.get("species_name") if p.get("species_name") else p.get("species_index"))
        if idx < 0:
            raise RefusalError("Species not found in foliage palette", code="VALIDATION")
        foliage_system.remove_species(ctx, sys_obj, idx)
        return {"operation": op, **foliage_system.describe_system(sys_obj)}
    if op == "SET_SPECIES":
        pal = foliage_system.read_palette(sys_obj)
        idx = foliage_spec.resolve_species_index(pal, p.get("species_name") if p.get("species_name") else p.get("species_index"))
        if idx < 0:
            raise RefusalError("Species not found in foliage palette", code="VALIDATION")
        key_map = {"enabled": "enabled", "mix_weight": "mix_weight", "density": "density", "spacing": "spacing",
                   "scale_min": "scale_min", "scale_max": "scale_max", "z_offset": "z_offset", "align": "align",
                   "tilt": "tilt", "yaw": "yaw", "slope_min": "slope_min", "slope_max": "slope_max",
                   "use_height": "use_height", "height_min": "height_min", "height_max": "height_max",
                   "wind_sway": "wind", "group": "group"}
        updates = {dst: p[src] for src, dst in key_map.items() if p.get(src) is not None}
        pal[idx] = foliage_spec.normalize_species({**pal[idx], **updates}, idx)
        foliage_system.sync_palette(ctx, sys_obj, pal, old_to_new={i: i for i in range(len(pal))})
        return {"operation": op, **foliage_system.describe_system(sys_obj)}
    if op in {"PAINT_STROKE", "ERASE_STROKE", "STAMP_SINGLE", "FILL_SURFACE", "REAPPLY_STROKE"}:
        mode = {"PAINT_STROKE": "PAINT", "ERASE_STROKE": "ERASE", "STAMP_SINGLE": "SINGLE",
                "FILL_SURFACE": "FILL", "REAPPLY_STROKE": "REAPPLY"}[op]
        return foliage_stroke.run_stroke(
            ctx, sys_obj, mode, p.get("path_points") or None, radius=float(p.get("radius_m", 1.5)),
            direction=tuple(p.get("direction", [0.0, 0.0, -1.0])), density=p.get("density"),
            use_brush_density=bool(p.get("use_brush_density", False)), strength=float(p.get("strength", 0.75)),
            hardness=float(p.get("hardness", 0.5)), relax=float(p.get("relax", 1.5)),
            every_layer=bool(p.get("every_layer", False)),
            erase_target_density=float(p.get("erase_target_density", 0.0)),
            keep_apart=bool(p.get("keep_apart", True)), spacing_pct=float(p.get("spacing_pct", 100.0)),
            surface_filter=p.get("surface_filter", "ALL_VISIBLE"), species=p.get("species_name") or "",
            scale=p.get("scale_override"), yaw_deg=p.get("yaw_deg"),
            do_scale=bool(p.get("do_scale", True)), do_rotation=bool(p.get("do_rotation", True)),
            do_z_offset=bool(p.get("do_z_offset", False)), do_smooth=bool(p.get("do_smooth", False)),
            mask_attr=p.get("mask_attr") or "", seed=int(p.get("seed", 0)))
    if op == "SET_WIND":
        deg = {"OFF": 0.0, "GENTLE": 3.0, "MODERATE": 7.0, "STRONG": 14.0}[p.get("wind_preset", "GENTLE")]
        kw = {"strength": deg}
        if p.get("wind_direction_deg") is not None:
            kw["direction"] = float(p["wind_direction_deg"])
        if p.get("wind_speed") is not None:
            kw["frequency"] = float(p["wind_speed"])
        scatter_wind.apply(ctx, sys_obj, **kw)
        return {"operation": op, **foliage_system.describe_system(sys_obj)}
    if op == "APPLY_BIOME":
        preset = p.get("biome_preset") or ""
        biomes = scatter_card.presets()
        if preset not in biomes:
            raise RefusalError(f"Unknown biome preset: {preset}", code="VALIDATION")
        pal = foliage_system.read_palette(sys_obj)
        b_layers = biomes[preset].get("layers", [])
        for i, sp in enumerate(pal):
            if b_layers:
                bl = b_layers[i % len(b_layers)]
                tf = bl.get("transform", {})
                sc = tf.get("scale", [sp["scale_min"], sp["scale_max"]])
                sp.update(density=float(bl.get("density", sp["density"])), spacing=float(bl.get("spacing", sp["spacing"])),
                          scale_min=float(sc[0]), scale_max=float(sc[1]), align=float(tf.get("align", sp["align"])),
                          tilt=float(tf.get("tilt", sp["tilt"])), yaw=bool(tf.get("yaw", sp["yaw"])))
        foliage_system.sync_palette(ctx, sys_obj, pal, old_to_new={i: i for i in range(len(pal))})
        return {"operation": op, "biome_preset": preset, **foliage_system.describe_system(sys_obj)}
    raise RefusalError(f"Unsupported foliage_studio operation: {op}", code="VALIDATION")


def apply_foliage_studio(context, operation):
    """Apply or stage ``foliage_studio`` native action."""
    p = dict(operation["parameters"])
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        if p["operation"] in {"DESCRIBE", "LIST_LIBRARY"}:
            return execute_foliage_live_item(context.scene, {"kind": "foliage_studio", "params": p}, {}, {})
        context.extras.setdefault("v300_foliage_live", []).append({"kind": "foliage_studio", "params": p})
        return {"queued": True, "operation": p["operation"]}
    return execute_foliage_live_item(context.scene, {"kind": "foliage_studio", "params": p}, {}, {})


def apply_foliage_generate(context, operation):
    """Apply or stage ``foliage_generate`` native action."""
    p = dict(operation["parameters"])
    if hasattr(context, "track_id") and hasattr(context, "extras"):
        context.extras.setdefault("v300_foliage_live", []).append({"kind": "foliage_generate", "params": p})
        return {"queued": True, "photo_path": p["photo_path"]}
    return execute_foliage_live_item(context.scene, {"kind": "foliage_generate", "params": p}, {}, {})
