# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared schema atoms and modifier property allowlists for deterministic scene checks."""

import math

LABEL = {"type": "string", "minLength": 1, "maxLength": 64}
TARGET = {"type": "string", "minLength": 1, "maxLength": 128}
OBJECT_TYPES = ("MESH", "CURVE", "SURFACE", "META", "FONT", "ARMATURE", "LATTICE", "EMPTY", "CAMERA", "LIGHT", "LIGHT_PROBE", "SPEAKER", "VOLUME", "POINTCLOUD", "CURVES", "GREASEPENCIL")
NUMBER = {"type": "number", "minimum": -100000, "maximum": 100000}
POSITIVE = {"type": "number", "minimum": 0.000001, "maximum": 10000}
TOLERANCE = {"type": "number", "minimum": 0, "maximum": 100}
VECTOR = {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3}
DIMENSIONS = {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 10000}, "minItems": 3, "maxItems": 3}
BOOL = {"type": "boolean"}


def _integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


def _enum(*values):
    return {"type": "string", "enum": list(values)}


def _check(kind, properties, required=None):
    """A check variant; ``required`` defaults to every property but ``tolerance`` (check_defaults)."""
    values = {"kind": {"const": kind}, **properties}
    required = [name for name in properties if name != "tolerance"] if required is None else required
    return {"type": "object", "properties": values, "required": ["kind", *required], "additionalProperties": False}


# This is intentionally a tiny property allowlist, not arbitrary RNA traversal.
MODIFIER_PROPERTIES = {
    "BEVEL": {"width": {"type": "number", "minimum": 0, "maximum": 100},
              "segments": _integer(1, 8), "limit_method": _enum("NONE", "ANGLE", "WEIGHT", "VGROUP"),
              "angle_limit": {"type": "number", "minimum": 0, "maximum": math.pi},
              "affect": _enum("EDGES", "VERTICES"), "use_clamp_overlap": BOOL},
    "SUBSURF": {"levels": _integer(0, 3), "render_levels": _integer(0, 6),
                "subdivision_type": _enum("CATMULL_CLARK", "SIMPLE")},
    "SOLIDIFY": {"thickness": {"type": "number", "minimum": -100, "maximum": 100},
                 "offset": {"type": "number", "minimum": -1, "maximum": 1}, "use_even_offset": BOOL},
    "ARRAY": {"count": _integer(1, 1024), "use_relative_offset": BOOL, "use_constant_offset": BOOL,
              "relative_offset_displace": VECTOR, "constant_offset_displace": VECTOR, "use_merge_vertices": BOOL,
              "merge_threshold": {"type": "number", "minimum": 0, "maximum": 1}},
    "MIRROR": {"use_axis": {"type": "array", "items": BOOL, "minItems": 3, "maxItems": 3},
               "use_clip": BOOL, "use_mirror_merge": BOOL,
               "merge_threshold": {"type": "number", "minimum": 0, "maximum": 1}},
    "DECIMATE": {"decimate_type": _enum("COLLAPSE", "UNSUBDIV", "DISSOLVE"),
                 "ratio": {"type": "number", "minimum": 0.0001, "maximum": 1}, "iterations": _integer(0, 32),
                 "angle_limit": {"type": "number", "minimum": 0, "maximum": math.pi}, "use_symmetry": BOOL,
                 "symmetry_axis": _enum("X", "Y", "Z")},
    "WEIGHTED_NORMAL": {"keep_sharp": BOOL, "weight": _integer(1, 100),
                        "mode": _enum("FACE_AREA", "CORNER_ANGLE", "FACE_AREA_WITH_ANGLE"),
                        "thresh": {"type": "number", "minimum": 0, "maximum": 10}, "use_face_influence": BOOL},
    "TRIANGULATE": {"quad_method": _enum("BEAUTY", "FIXED", "FIXED_ALTERNATE", "SHORTEST_DIAGONAL", "LONGEST_DIAGONAL"),
                    "ngon_method": _enum("BEAUTY", "CLIP"), "min_vertices": _integer(4, 255), "keep_custom_normals": BOOL},
    "ARMATURE": {"use_deform_preserve_volume": BOOL, "use_vertex_groups": BOOL},
    "SHRINKWRAP": {"wrap_method": _enum("NEAREST_SURFACEPOINT", "PROJECT", "NEAREST_VERTEX", "TARGET_PROJECT"),
                   "wrap_mode": _enum("ON_SURFACE", "INSIDE", "OUTSIDE", "OUTSIDE_SURFACE", "ABOVE_SURFACE"),
                   "offset": {"type": "number", "minimum": -100, "maximum": 100}},
    "DISPLACE": {"strength": {"type": "number", "minimum": -100, "maximum": 100},
                 "mid_level": {"type": "number", "minimum": 0, "maximum": 1},
                 "direction": _enum("X", "Y", "Z", "NORMAL", "CUSTOM_NORMAL", "RGB_TO_XYZ"), "space": _enum("LOCAL", "GLOBAL")},
    "SCREW": {"angle": {"type": "number", "minimum": -4 * math.pi, "maximum": 4 * math.pi}, "steps": _integer(1, 10000),
              "render_steps": _integer(1, 10000), "screw_offset": {"type": "number", "minimum": -100, "maximum": 100},
              "iterations": _integer(1, 10000), "axis": _enum("X", "Y", "Z"), "use_merge_vertices": BOOL,
              "merge_threshold": {"type": "number", "minimum": 0, "maximum": 1}, "use_normal_calculate": BOOL,
              "use_normal_flip": BOOL, "use_smooth_shade": BOOL},
    "CURVE": {"deform_axis": _enum("POS_X", "POS_Y", "POS_Z", "NEG_X", "NEG_Y", "NEG_Z")},
    "SIMPLE_DEFORM": {"deform_method": _enum("TWIST", "BEND", "TAPER", "STRETCH"),
                      "angle": {"type": "number", "minimum": -4 * math.pi, "maximum": 4 * math.pi},
                      "factor": {"type": "number", "minimum": -100, "maximum": 100},
                      "deform_axis": _enum("X", "Y", "Z"),
                      "limits": {"type": "array", "items": {"type": "number", "minimum": 0, "maximum": 1}, "minItems": 2, "maxItems": 2},
                      "lock_x": BOOL, "lock_y": BOOL, "lock_z": BOOL},
    "BOOLEAN": {"operation": _enum("DIFFERENCE", "UNION", "INTERSECT"), "solver": _enum("EXACT", "FLOAT", "MANIFOLD"),
                "use_self": BOOL, "use_hole_tolerant": BOOL},
    "REMESH": {"mode": _enum("VOXEL", "SMOOTH", "SHARP", "BLOCKS"),
               "voxel_size": {"type": "number", "minimum": 0, "maximum": 100}, "octree_depth": _integer(1, 24),
               "scale": {"type": "number", "minimum": 0, "maximum": 1}, "use_remove_disconnected": BOOL,
               "use_smooth_shade": BOOL},
}
for _properties in MODIFIER_PROPERTIES.values():
    _properties.update(show_viewport=BOOL, show_render=BOOL)

