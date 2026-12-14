# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure identifier tables and parameter extractors for Learn Mode routes (no bpy, no UI strings).

Split out of ``learn_routes`` so every module stays within the 500-line bound and all translatable labels remain in
``UI_MODULES`` (``learn_routes``, ``learn_cards``, ``learn_resolver``). Each extracted setting is returned as a tuple
``(struct_name, prop_name, label_key, value, unit_hint)``.
"""

import math

# The Add Modifier menu's page for each modifier type (properties_data_modifier.py; verified by test_native_learn_routes).
MODIFIER_PAGES = {
    "edit": ("DATA_TRANSFER", "GREASE_PENCIL_TEXTURE", "GREASE_PENCIL_TIME",
             "GREASE_PENCIL_VERTEX_WEIGHT_ANGLE", "GREASE_PENCIL_VERTEX_WEIGHT_PROXIMITY", "MESH_CACHE",
             "MESH_SEQUENCE_CACHE", "TENSION", "UV_PROJECT", "UV_WARP", "VERTEX_WEIGHT_EDIT",
             "VERTEX_WEIGHT_MIX", "VERTEX_WEIGHT_PROXIMITY"),
    "generate": ("ARRAY", "BEVEL", "BOOLEAN", "BUILD", "DECIMATE", "EDGE_SPLIT", "GREASE_PENCIL_ARRAY",
                 "GREASE_PENCIL_BUILD", "GREASE_PENCIL_DASH", "GREASE_PENCIL_ENVELOPE", "GREASE_PENCIL_LENGTH",
                 "GREASE_PENCIL_MIRROR", "GREASE_PENCIL_MULTIPLY", "GREASE_PENCIL_OUTLINE",
                 "GREASE_PENCIL_SIMPLIFY", "GREASE_PENCIL_SUBDIV", "LINEART", "MASK", "MESH_TO_VOLUME", "MIRROR",
                 "MULTIRES", "REMESH", "SCREW", "SKIN", "SOLIDIFY", "SUBSURF", "TRIANGULATE", "VOLUME_TO_MESH",
                 "WELD", "WIREFRAME"),
    "deform": ("ARMATURE", "CAST", "CORRECTIVE_SMOOTH", "CURVE", "DISPLACE", "FLESH", "GREASE_PENCIL_ARMATURE",
               "GREASE_PENCIL_HOOK", "GREASE_PENCIL_LATTICE", "GREASE_PENCIL_NOISE", "GREASE_PENCIL_OFFSET",
               "GREASE_PENCIL_SHRINKWRAP", "GREASE_PENCIL_SMOOTH", "GREASE_PENCIL_THICKNESS", "HOOK",
               "LAPLACIANDEFORM", "LAPLACIANSMOOTH", "LATTICE", "MESH_DEFORM", "SHRINKWRAP", "SIMPLE_DEFORM",
               "SMOOTH", "SURFACE_DEFORM", "VOLUME_DISPLACE", "WARP", "WAVE"),
    "normals": ("NORMAL_EDIT", "WEIGHTED_NORMAL"),
    "physics": ("CLOTH", "COLLISION", "DYNAMIC_PAINT", "EXPLODE", "FLUID", "OCEAN", "PARTICLE_INSTANCE",
                "PARTICLE_SYSTEM", "SOFT_BODY"),
    "color": ("GREASE_PENCIL_COLOR", "GREASE_PENCIL_OPACITY", "GREASE_PENCIL_TINT"),
}
MODIFIER_MENU = "OBJECT_MT_modifier_add"
MODIFIER_PAGE = {kind: MODIFIER_MENU + "_" + page for page, kinds in MODIFIER_PAGES.items() for kind in kinds}

MODIFIER_RNA_CLASS = {
    "SUBSURF": "SubsurfModifier", "BEVEL": "BevelModifier", "SOLIDIFY": "SolidifyModifier",
    "MIRROR": "MirrorModifier", "BOOLEAN": "BooleanModifier", "REMESH": "RemeshModifier",
    "ARRAY": "ArrayModifier", "DECIMATE": "DecimateModifier", "WEIGHTED_NORMAL": "WeightedNormalModifier",
    "TRIANGULATE": "TriangulateModifier", "SHRINKWRAP": "ShrinkwrapModifier", "DISPLACE": "DisplaceModifier",
    "SCREW": "ScrewModifier", "CURVE": "CurveModifier", "FLESH": "FleshModifier",
    "ARMATURE": "ArmatureModifier", "NODES": "NodesModifier",
}
MODIFIER_FIELD_RNA = {
    "BEVEL": {"clamp_overlap": "use_clamp_overlap"},
    "MIRROR": {"axes": "use_axis", "use_merge_vertices": "use_mirror_merge"},
    "BOOLEAN": {"operand": "object"},
    "FLESH": {"colliders": "collection"},
}
LIGHT_RNA_CLASS = {"POINT": "PointLight", "SUN": "SunLight", "SPOT": "SpotLight", "AREA": "AreaLight"}
LIGHT_FIELD_RNA = {
    "light_type": "type", "energy": "energy", "color": "color", "use_shadow": "use_shadow",
    "radius": "shadow_soft_size", "angle": "angle", "spot_size": "spot_size", "spot_blend": "spot_blend",
    "shape": "shape", "size": "size", "size_y": "size_y",
}
LIGHT_FIELD_UNIT = {"energy": "POWER", "color": "COLOR", "radius": "LENGTH", "angle": "ROTATION",
                    "spot_size": "ROTATION", "size": "LENGTH", "size_y": "LENGTH"}
CAMERA_FIELD_RNA = {
    "projection": "type", "lens": "lens", "ortho_scale": "ortho_scale", "sensor_fit": "sensor_fit",
    "sensor_width": "sensor_width", "sensor_height": "sensor_height", "clip_start": "clip_start", "clip_end": "clip_end",
}
CAMERA_FIELD_UNIT = {"lens": "CAMERA", "sensor_width": "CAMERA", "sensor_height": "CAMERA",
                     "clip_start": "LENGTH", "clip_end": "LENGTH"}
CONSTRAINT_RNA_CLASS = {
    "COPY_LOCATION": "CopyLocationConstraint", "COPY_ROTATION": "CopyRotationConstraint",
    "COPY_SCALE": "CopyScaleConstraint", "COPY_TRANSFORMS": "CopyTransformsConstraint",
    "LIMIT_LOCATION": "LimitLocationConstraint", "LIMIT_ROTATION": "LimitRotationConstraint",
    "LIMIT_SCALE": "LimitScaleConstraint", "DAMPED_TRACK": "DampedTrackConstraint",
    "TRACK_TO": "TrackToConstraint", "CHILD_OF": "ChildOfConstraint",
}
PRINCIPLED_INPUT_UNITS = {"Base Color": "COLOR", "Emission Color": "COLOR", "Subsurface Radius": "VECTOR"}

_AXIS_KEYS = frozenset({"axes", "invert", "use_min", "use_max", "use_limit", "use_location", "use_rotation", "use_scale"})
_COLOR_KEYS = frozenset({"color", "base_color", "shadow_color", "highlight_color", "rim_color", "hair_color",
                         "skin_color", "iris_color", "tip_color", "blush_color", "secondary_color", "key_color",
                         "fill_color"})
_LENGTH_KEYS = frozenset({"width", "thickness", "depth", "offset", "radius", "length", "height_m", "merge_threshold",
                          "voxel_size", "extrude_thickness", "distance", "size", "size_y"})
_ROT_KEYS = frozenset({"angle", "angle_limit", "roll", "rotation"})
MAX_EXTRA_SETTINGS = 8


def is_finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def resolve_ref(value, aliases, resolver=None):
    """Turn a handle, pointer dict, or ``$alias`` into a readable object name when known."""
    if isinstance(value, dict) and isinstance(value.get("object"), str):
        value = value["object"]
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw:
        return ""
    if raw in aliases:
        return aliases[raw]
    if raw.startswith("$") and raw[1:] in aliases:
        return aliases[raw[1:]]
    if callable(resolver):
        found = resolver(raw)
        if found:
            return found
    if raw.startswith(("scn:", "dat:")):
        return ""
    return raw.lstrip("$") if raw.startswith("$") else raw


def _nonzero_vec(value, default=0.0):
    return isinstance(value, (list, tuple)) and bool(value) and any(
        is_finite_number(v) and abs(float(v) - default) > 1e-6 for v in value)


def _clean_val(value, aliases, resolver):
    if isinstance(value, dict) and "object" in value:
        return resolve_ref(value, aliases, resolver) or ""
    if isinstance(value, str) and value.startswith(("$", "scn:", "dat:")):
        return resolve_ref(value, aliases, resolver) or value
    return value


def _add(out, struct_name, prop_name, label_key, value, unit=""):
    if value is not None and value != "" and value != [] and value != {}:
        out.append((struct_name, prop_name, label_key, value, unit))


def _infer_unit(key, val, field_unit):
    unit = field_unit.get(key, "")
    if unit:
        return unit
    if key in _AXIS_KEYS and isinstance(val, (list, tuple)) and len(val) == 3 and all(isinstance(b, bool) for b in val):
        return "AXES"
    if key in _COLOR_KEYS and isinstance(val, (list, tuple)) and len(val) in (3, 4):
        return "COLOR"
    if key.endswith("_mm"):
        return "MM"
    if key.endswith("_deg"):
        return "DEG"
    if key in _ROT_KEYS:
        return "ROTATION"
    if key in _LENGTH_KEYS:
        return "LENGTH"
    return ""


def _dict_items(out, mapping, struct_name, field_rna, field_unit, aliases, resolver, skip=()):
    if not isinstance(mapping, dict):
        return
    for key, val in mapping.items():
        if val is None or key in skip:
            continue
        if isinstance(val, dict):
            if "object" in val:
                val = resolve_ref(val, aliases, resolver)
                if not val:
                    continue
            else:
                for sub_k, sub_v in val.items():
                    if sub_v is not None:
                        _add(out, "", "", f"{key}.{sub_k}", _clean_val(sub_v, aliases, resolver), "")
                continue
        rna_name = field_rna.get(key, key) if struct_name else ""
        cleaned = _clean_val(val, aliases, resolver)
        if cleaned != "":
            _add(out, struct_name if rna_name else "", rna_name, key, cleaned, _infer_unit(key, val, field_unit))


def _node_summary(nodes, links):
    out = []
    if isinstance(nodes, list) and nodes:
        names = list(dict.fromkeys(
            (n.get("type") or n.get("id") or "") for n in nodes if isinstance(n, dict) and (n.get("type") or n.get("id"))))
        if names:
            _add(out, "", "", "nodes", names[:5], "LIST")
        for node in nodes:
            inputs = node.get("inputs") if isinstance(node, dict) else None
            if isinstance(inputs, dict):
                for sock, val in inputs.items():
                    if val is None or len(out) >= MAX_EXTRA_SETTINGS - 1:
                        continue
                    unit = PRINCIPLED_INPUT_UNITS.get(sock, "")
                    if not unit and "Color" in sock and isinstance(val, (list, tuple)) and len(val) in (3, 4):
                        unit = "COLOR"
                    _add(out, "", "", sock, val, unit)
    if isinstance(links, list) and links:
        _add(out, "", "", "links", len(links), "")
    return out


def _node_edit_summary(params):
    out = []
    for key in ("material", "modifier", "group"):
        if params.get(key):
            _add(out, "", "", key, params[key], "")
    if params.get("world"):
        _add(out, "", "", "tree", "World", "")
    edits = params.get("edits")
    if isinstance(edits, list) and edits:
        ops = []
        for edit in edits:
            if not isinstance(edit, dict):
                continue
            op = str(edit.get("op", ""))
            node = edit.get("node") or edit.get("to_node") or edit.get("name") or ""
            label = f"{op} {node}".strip() if node else op
            if label and label not in ops:
                ops.append(label)
            if op == "set":
                for bucket in ("inputs", "settings"):
                    values = edit.get(bucket)
                    if isinstance(values, dict):
                        for k, v in values.items():
                            if v is not None and len(out) < MAX_EXTRA_SETTINGS - 1:
                                u = "COLOR" if "color" in k.lower() and isinstance(v, (list, tuple)) and len(v) in (3, 4) else ""
                                _add(out, "", "", k, v, u)
        if ops:
            _add(out, "", "", "edits", ops[:4], "LIST")
    return out


def _pose_or_transform(out, params, tag, struct_name):
    if tag == "translate" and params.get("location") is not None:
        _add(out, struct_name, "location", "location", params["location"], "LENGTH")
    elif tag == "rotate" and params.get("rotation") is not None:
        _add(out, struct_name, "rotation_euler", "rotation", params["rotation"], "ROTATION")
    elif tag == "scale" and params.get("scale") is not None:
        _add(out, struct_name, "scale", "scale", params["scale"], "")


def _camera_light(out, kind, params, aliases, resolver):
    settings = params.get("settings") if isinstance(params.get("settings"), dict) else {}
    if kind.startswith("light_"):
        struct_name = LIGHT_RNA_CLASS.get(settings.get("light_type", ""), "Light")
        skip = ("light_type",) if kind == "light_create" else ()
        _dict_items(out, settings, struct_name, LIGHT_FIELD_RNA, LIGHT_FIELD_UNIT, aliases, resolver, skip=skip)
    else:
        _dict_items(out, settings, "Camera", CAMERA_FIELD_RNA, CAMERA_FIELD_UNIT, aliases, resolver)
    if _nonzero_vec(params.get("location")):
        _add(out, "Object", "location", "location", params["location"], "LENGTH")
    if params.get("look_at") is not None:
        _add(out, "", "", "look_at", params["look_at"], "LENGTH")


def extract_extra_settings(kind, route, params, aliases, resolver=None, angelo_fields=()):
    """Return concrete setting descriptors ``[(struct, rna_prop, label_key, value, unit), ...]`` for one step."""
    if not isinstance(params, dict):
        return ()
    out, tag = [], getattr(route, "step_tag", "")

    if kind == "create_primitive":
        prim = params.get("primitive")
        if tag == "pipe_solidify":
            outer, inner = params.get("outer_radius"), params.get("inner_radius")
            if is_finite_number(outer) and is_finite_number(inner) and outer > inner:
                _add(out, "SolidifyModifier", "thickness", "thickness", round(float(outer) - float(inner), 6), "LENGTH")
            _add(out, "SolidifyModifier", "offset", "offset", -1.0, "")
        else:
            if prim == "PIPE" or (prim in ("CYLINDER", "CONE") and params.get("cap_ends") is False):
                _add(out, "", "", "cap_fill_type", "NOTHING", "ENUM_NOTHING")
            elif prim == "CIRCLE" and params.get("fill") is True:
                _add(out, "", "", "fill_type", "NGON", "ENUM_NGON")
            if _nonzero_vec(params.get("location")):
                _add(out, "Object", "location", "location", params["location"], "LENGTH")
            if _nonzero_vec(params.get("rotation")):
                _add(out, "Object", "rotation_euler", "rotation", params["rotation"], "ROTATION")
            if _nonzero_vec(params.get("scale"), default=1.0):
                _add(out, "Object", "scale", "scale", params["scale"], "")
    elif kind == "create_object":
        for field, unit in (("display_size", "LENGTH"), ("body", ""), ("size", "LENGTH"), ("extrude", "LENGTH"),
                            ("align_x", ""), ("radius", "LENGTH"), ("bevel_depth", "LENGTH")):
            _add(out, "", "", field, params.get(field), unit)
        if _nonzero_vec(params.get("location")):
            _add(out, "Object", "location", "location", params["location"], "LENGTH")
    elif kind == "transform":
        _pose_or_transform(out, params, tag, "Object")
        if params.get("mode") == "DELTA":
            _add(out, "", "", "mode", "DELTA", "")
    elif kind == "mesh_extrude":
        _add(out, "", "", "translation", params.get("translation"), "LENGTH")
        if params.get("use_normal_flip"):
            _add(out, "", "", "use_normal_flip", True, "")
    elif kind == "origin_set":
        if params.get("mode") == "POINT":
            _add(out, "", "", "point", params.get("point"), "LENGTH")
    elif kind == "object_duplicate":
        if _nonzero_vec(params.get("location")):
            _add(out, "Object", "location", "location", params["location"], "LENGTH")
    elif kind == "collection_link":
        _add(out, "", "", "collection", params.get("collection"), "")
        if params.get("create"):
            _add(out, "", "", "create_new", True, "")
    elif kind in ("modifier_add", "modifier_configure"):
        mod_type, mod_name = params.get("type", ""), params.get("modifier") or params.get("name")
        if mod_name and (kind == "modifier_configure" or not str(mod_name).startswith("Angelo ")):
            _add(out, "", "", "modifier", mod_name, "")
        if kind == "modifier_configure":
            _add(out, "", "", "type", mod_type, "")
        _dict_items(out, params.get("settings"), MODIFIER_RNA_CLASS.get(mod_type, ""),
                    MODIFIER_FIELD_RNA.get(mod_type, {}), {}, aliases, resolver, skip=("clear",))
    elif kind in ("modifier_apply", "modifier_remove", "modifier_move"):
        _add(out, "", "", "modifier", params.get("modifier"), "")
        if kind == "modifier_move":
            _add(out, "", "", "index", params.get("index"), "")
    elif kind == "material_principled":
        if params.get("name") and not str(params["name"]).startswith("Angelo "):
            _add(out, "", "", "material", params["name"], "")
        if isinstance(params.get("slot"), int) and params["slot"] >= 0:
            _add(out, "", "", "slot", params["slot"] + 1, "")
        inputs = params.get("inputs")
        if isinstance(inputs, dict):
            for sock, val in inputs.items():
                u = PRINCIPLED_INPUT_UNITS.get(sock, "")
                if not u and "Color" in sock and isinstance(val, (list, tuple)) and len(val) in (3, 4):
                    u = "COLOR"
                _add(out, "", "", sock, val, u)
    elif kind == "material_assign":
        _add(out, "", "", "material", params.get("material"), "")
        if isinstance(params.get("slot"), int) and params["slot"] >= 0:
            _add(out, "", "", "slot", params["slot"] + 1, "")
        _add(out, "", "", "copy_as", params.get("copy_as"), "")
    elif kind in ("light_create", "light_configure", "camera_create", "camera_configure"):
        _camera_light(out, kind, params, aliases, resolver)
    elif kind == "world_configure":
        for field, unit in (("color", "COLOR"), ("strength", ""), ("environment", ""), ("rotation", "ROTATION")):
            if params.get(field) is not None:
                _add(out, "", "", field, _clean_val(params[field], aliases, resolver), unit)
        _dict_items(out, params.get("sky"), "", {}, {}, aliases, resolver)
    elif kind in ("constraint_add", "constraint_configure"):
        cname = params.get("constraint") or params.get("name")
        if cname and (kind == "constraint_configure" or not str(cname).startswith("Angelo ")):
            _add(out, "", "", "constraint", cname, "")
        _add(out, "", "", "target", resolve_ref(params.get("target"), aliases, resolver), "")
        _add(out, "Constraint", "influence", "influence", params.get("influence"), "")
        _dict_items(out, params.get("settings"), CONSTRAINT_RNA_CLASS.get(params.get("type", ""), ""), {}, {}, aliases, resolver)
    elif kind == "bone_set":
        if tag in ("translate", "rotate", "scale"):
            _pose_or_transform(out, params, tag, "PoseBone")
        elif tag == "rest":
            for field, unit in (("head", "LENGTH"), ("tail", "LENGTH"), ("roll", "ROTATION"),
                                ("parent", ""), ("connected", ""), ("unparent", "")):
                val = params.get(field)
                if val is not None and not (field == "unparent" and val is False):
                    _add(out, "", "", field, val, unit)
            _dict_items(out, params.get("settings"), "Bone", {}, {}, aliases, resolver)
        else:
            _add(out, "PoseBone", "rotation_mode", "rotation_mode", params.get("rotation_mode"), "")
            _dict_items(out, params.get("pose_settings"), "PoseBone", {}, {}, aliases, resolver)
    elif kind in ("shape_key_add", "shape_key_value"):
        _add(out, "", "", "shape_key", params.get("name"), "")
        _add(out, "ShapeKey", "value", "value", params.get("value"), "")
        _add(out, "", "", "frame", params.get("frame"), "")
    elif kind == "particle_set":
        for key in ("modifier", "system", "particle_system", "name"):
            _add(out, "", "", key, params.get(key), "")
        _dict_items(out, params.get("settings") or params.get("values"), "ParticleSettings", {}, {}, aliases, resolver)
    elif kind == "property_set":
        _dict_items(out, params.get("values"), "", {}, {}, aliases, resolver)
    elif kind in ("shader_nodes", "geometry_nodes"):
        if params.get("name") and not str(params["name"]).startswith("Angelo "):
            _add(out, "", "", "material" if kind == "shader_nodes" else "modifier", params["name"], "")
        out.extend(_node_summary(params.get("nodes"), params.get("links")))
    elif kind == "node_edit":
        out.extend(_node_edit_summary(params))
    elif kind in ("keyframe_insert", "keyframe_delete"):
        _add(out, "", "", "property", params.get("property"), "")
        _add(out, "", "", "frame", params.get("frame"), "")
        unit = "ROTATION" if params.get("property") == "rotation_euler" else (
            "LENGTH" if params.get("property") == "location" else "")
        _add(out, "", "", "value", params.get("value"), unit)
        _add(out, "", "", "interpolation", params.get("interpolation"), "")
    elif kind == "property_keyframe":
        _add(out, "", "", "frame", params.get("frame"), "")
        _add(out, "", "", "interpolation", params.get("interpolation"), "")
        _dict_items(out, params.get("values"), "", {}, {}, aliases, resolver)
    elif kind in ("uv_unwrap", "uv_project"):
        _add(out, "", "", "uv_map", params.get("uv_map"), "")
        if kind == "uv_unwrap" and is_finite_number(params.get("margin")) and abs(float(params["margin"]) - 0.001) > 1e-6:
            _add(out, "", "", "margin", params["margin"], "")
        if kind == "uv_project" and is_finite_number(params.get("scale")) and abs(float(params["scale"]) - 1.0) > 1e-6:
            _add(out, "", "", "scale", params["scale"], "")
    elif angelo_fields or getattr(route, "angelo_path", ()):
        selected = {field: params[field] for field in angelo_fields if field in params and params[field] is not None}
        _dict_items(out, selected, "", {}, {}, aliases, resolver)
        if not out:
            scalar = {k: v for k, v in params.items() if v is not None and not isinstance(v, (dict, list))}
            _dict_items(out, scalar, "", {}, {}, aliases, resolver)
    return tuple(out[:MAX_EXTRA_SETTINGS])
