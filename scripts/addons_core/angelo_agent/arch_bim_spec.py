# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for Angelo v3.0.0 Architect & OpenBIM Pack: Parametric BIM, IFC 4.3, NOAA Sun/Lux, 2D Vector/BOM & GIS/IES (NO_NUMPY_OK)."""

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

BIM_ELEMENT_TYPES = (
    "WALL", "OPENING_DOOR", "OPENING_WINDOW", "SLAB",
    "ROOF_GABLE", "ROOF_HIP", "CURTAIN_WALL", "STAIR_STRAIGHT", "STAIR_L_SHAPE",
)
IFC_OPS = ("EXPORT_IFC", "IMPORT_IFC", "INSPECT_IFC")
SUN_OPS = ("SET_SOLAR_SKY", "DAYLIGHT_HEATMAP", "ANNUAL_SOLSTICE_AUDIT")
DRAWING_OPS = ("SECTION_CUT_POCHE", "EXPORT_2D_VECTOR", "BOM_QUANTITY_TAKEOFF")
DRAWING_VIEWS = ("FLOOR_PLAN", "SECTION_X", "SECTION_Y", "ELEVATION_FRONT", "ELEVATION_SIDE")
DRAWING_FORMATS = ("SVG", "DXF", "PDF", "ALL")
SITE_OPS = ("IMPORT_GEOJSON_SITE", "IMPORT_GIS_SITE", "INSPECT_GIS_FILE", "PROCEDURAL_URBAN_BLOCK", "INSTALL_PHOTOMETRIC_LIGHT")
IES_PRESETS = ("DOWNLIGHT_WIDE", "WALL_WASHER", "SPOT_NARROW", "LINEAR_COVE", "PENDANT_DIFFUSE")

ARCH_BIM_BUILD_SCHEMA = obj({
    "element_type": enum(BIM_ELEMENT_TYPES, "WALL"),
    "element_name": text(64, "ArchWall"),
    "host_wall": nullable(text(64)),
    "start_xy": array(number(-10000.0, 10000.0), 2, 2, [0.0, 0.0]),
    "end_xy": array(number(-10000.0, 10000.0), 2, 2, [5.0, 0.0]),
    "base_z_m": number(-1000.0, 1000.0, 0.0),
    "height_m": number(0.2, 200.0, 3.0),
    "thickness_m": number(0.02, 5.0, 0.22),
    "width_m": number(0.3, 100.0, 4.0),
    "depth_m": number(0.3, 100.0, 4.0),
    "sill_height_m": number(0.0, 5.0, 0.9),
    "opening_width_m": number(0.3, 20.0, 1.2),
    "opening_height_m": number(0.3, 10.0, 2.1),
    "opening_offset_m": number(0.0, 100.0, 1.5),
    "roof_pitch_deg": number(5.0, 65.0, 30.0),
    "overhang_m": number(0.0, 5.0, 0.45),
    "mullion_cols": integer(1, 32, 4),
    "mullion_rows": integer(1, 32, 3),
    "stair_riser_m": number(0.10, 0.25, 0.175),
    "stair_tread_m": number(0.20, 0.45, 0.28),
    "storey_name": text(48, "Level_01"),
    "u_value_w_m2k": number(0.05, 10.0, 0.28),
    "fire_rating": text(24, "REI_60"),
}, required=("element_type",))

ARCH_IFC_IO_SCHEMA = obj({
    "operation": enum(IFC_OPS, "EXPORT_IFC"),
    "filepath": text(512),
    "project_name": text(64, "Angelo_BIM_Project"),
    "site_lat_deg": number(-90.0, 90.0, 35.6762),
    "site_lon_deg": number(-180.0, 180.0, 139.6503),
    "site_elev_m": number(-500.0, 9000.0, 40.0),
    "crs_epsg": text(32, "EPSG:4326"),
    "target_objects": array(text(64), 0, 128, []),
}, required=("operation", "filepath"))

ARCH_SUN_STUDY_SCHEMA = obj({
    "operation": enum(SUN_OPS, "SET_SOLAR_SKY"),
    "latitude_deg": number(-90.0, 90.0, 35.6762),
    "longitude_deg": number(-180.0, 180.0, 139.6503),
    "utc_offset_h": number(-12.0, 14.0, 9.0),
    "year": integer(1950, 2100, 2026),
    "month": integer(1, 12, 6),
    "day": integer(1, 31, 21),
    "hour_local": number(0.0, 24.0, 14.0),
    "north_angle_deg": number(-180.0, 180.0, 0.0),
    "probe_object": nullable(text(64)),
    "study_start_h": number(4.0, 20.0, 8.0),
    "study_end_h": number(5.0, 22.0, 17.0),
    "sample_steps": integer(2, 24, 10),
}, required=("operation",))

ARCH_2D_DRAWING_SCHEMA = obj({
    "operation": enum(DRAWING_OPS, "EXPORT_2D_VECTOR"),
    "view_type": enum(DRAWING_VIEWS, "FLOOR_PLAN"),
    "cut_height_m": number(-100.0, 500.0, 1.2),
    "scale_denom": integer(1, 2000, 100),
    "export_format": enum(DRAWING_FORMATS, "ALL"),
    "output_dir": nullable(text(512)),
    "drawing_title": text(64, "A101_FLOOR_PLAN"),
    "target_objects": array(text(64), 0, 128, []),
}, required=("operation",))

ARCH_SITE_CONTEXT_SCHEMA = obj({
    "operation": enum(SITE_OPS, "PROCEDURAL_URBAN_BLOCK"),
    "geojson_path": nullable(text(512)),
    "gis_path": nullable(text(512)),
    "reference": nullable(text(64)),
    "context_folder": nullable(text(200)),
    "context_path": nullable(text(1024)),
    "layer": nullable(text(128)),
    "height_field": nullable(text(64)),
    "default_height_m": number(0.5, 500.0, 12.0),
    "include_roads": boolean(True),
    "road_width_m": number(0.5, 60.0, 6.0),
    "max_features": integer(1, 16384, 2048),
    "offset": integer(0, 10_000_000, 0),
    "bbox": nullable(array(number(-1e9, 1e9), 4, 4)),
    "origin": nullable(array(number(-1e9, 1e9), 2, 2)),
    "site_radius_m": number(10.0, 2000.0, 80.0),
    "building_count": integer(1, 64, 12),
    "seed": integer(0, 100000, 42),
    "light_name": text(64, "ArchLuminaire"),
    "light_pos": array(number(-10000.0, 10000.0), 3, 3, [0.0, 0.0, 2.7]),
    "kelvin": number(1800.0, 12000.0, 3000.0),
    "lumens": number(50.0, 200000.0, 1600.0),
    "beam_deg": number(10.0, 175.0, 65.0),
    "ies_preset": enum(IES_PRESETS, "DOWNLIGHT_WIDE"),
}, required=("operation",))

ARCH_BIM_SCHEMAS = {
    "arch_bim_build": ARCH_BIM_BUILD_SCHEMA,
    "arch_ifc_io": ARCH_IFC_IO_SCHEMA,
    "arch_sun_study": ARCH_SUN_STUDY_SCHEMA,
    "arch_2d_drawing": ARCH_2D_DRAWING_SCHEMA,
    "arch_site_context": ARCH_SITE_CONTEXT_SCHEMA,
}
ARCH_BIM_SCENE_KINDS = frozenset(ARCH_BIM_SCHEMAS.keys())
ARCH_BIM_MUTATIONS = {
    "arch_bim_build": ("scene", "object", "mesh", "materials"),
    "arch_ifc_io": ("scene", "object", "mesh"),
    "arch_sun_study": ("scene", "object", "mesh"),
    "arch_2d_drawing": ("scene", "object", "mesh"),
    "arch_site_context": ("scene", "object", "mesh", "lights"),
}
ARCH_BIM_GEOMETRY_KEEPS = frozenset(ARCH_BIM_SCHEMAS.keys())
ARCH_BIM_NOTES = {
    "arch_bim_build": (
        "arch_bim_build: builds smart parametric BIM architecture (walls, auto-cutout doors/windows with frames "
        "& mullions, slabs, gable/hip roofs, curtain walls, Blondel code-checked stairs) with IFC semantic tags."
    ),
    "arch_ifc_io": (
        "arch_ifc_io: pure-Python ISO 10303-21 STEP-SPF IFC 4.3 exporter, importer & inspector preserving "
        "spatial hierarchy (Project/Site/Building/Storey), IfcPropertySet metadata, and IfcMapConversion CRS."
    ),
    "arch_sun_study": (
        "arch_sun_study: NOAA GPS solar azimuth/altitude + Nishita physical sky/sun orienter, raytraced "
        "Direct-Sun-Hours & Daylight Lux heatmap baker, and winter/summer solstice audit."
    ),
    "arch_2d_drawing": (
        "arch_2d_drawing: live 3D section cut with solid pochè cap, scaled 2D vector SVG/DXF/PDF floor plan, "
        "section & elevation exporter, and CSV Area/Volume/Opening BOM quantity takeoff."
    ),
    "arch_site_context": (
        "arch_site_context: inspects or imports GeoPackage (.gpkg), GeoJSON (.geojson), KML (.kml), and GPX (.gpx) "
        "GIS layers (buildings with courtyard holes, roads, landmarks, CRS metadata) from a chat attachment "
        "(reference), attached context folder (context_path + optional context_folder), or gis_path, with offset/bbox/"
        "origin pagination; builds procedural urban massing (PROCEDURAL_URBAN_BLOCK); and installs Kelvin/Lumen/IES lights."
    ),
}


def arch_bim_spec_rules():
    return {}


def arch_bim_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    refs = []
    if kind == "arch_bim_build" and isinstance(p.get("host_wall"), str) and p["host_wall"].strip():
        refs.append(p["host_wall"])
    elif kind == "arch_sun_study" and isinstance(p.get("probe_object"), str) and p["probe_object"].strip():
        refs.append(p["probe_object"])
    elif kind in {"arch_ifc_io", "arch_2d_drawing"}:
        refs.extend(h for h in p.get("target_objects", ()) if isinstance(h, str) and h.strip())
    return refs
