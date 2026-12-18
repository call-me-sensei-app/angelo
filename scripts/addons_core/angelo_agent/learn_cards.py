# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A step's how-to card: how a person does by hand what Angelo's typed operations did (learn mode). No Blender here.

A card is built from the step's saved row (``activity_rows``: its ``tool`` and ``arguments``), so every typed step of
every saved chat has one. It is display data: built when a row is opened, never stored and never sent to a model.
``steps(message, lookup)`` returns one ``Step`` per hand command, in order, using ``learn_routes`` and live ``lookup``
answers. **A card never shows a Blender label, menu or key that was not found.** Text is translated via ``ui_text``.
"""

import math
from dataclasses import dataclass

from . import learn_routes, learn_routes_angelo as _angelo, learn_routes_settings as _set
from .legacy_names import current_tool_name
from .ui_text import iface_, join, list_join, n_, plural_

PROGRAM_TOOLS = frozenset({"angelo_scene_program", "angelo_apply_recipe", "angelo_accept_preview"})
T_OWN = n_("Done by Angelo's own tool")
MAX_STEPS = 64

# Localized labels for extracted settings not mapped through a Blender RNA struct property.
_LABELS = {
    "modifier": n_("Modifier"), "type": n_("Type"), "material": n_("Material"), "slot": n_("Slot"),
    "copy_as": n_("Copy As"), "collection": n_("Collection"), "create_new": n_("New Collection"),
    "location": n_("Location"), "rotation": n_("Rotation"), "scale": n_("Scale"), "mode": n_("Mode"),
    "translation": n_("Offset"), "use_normal_flip": n_("Flip Normals"), "point": n_("Point"),
    "cap_fill_type": n_("Cap Fill Type"), "fill_type": n_("Fill Type"), "display_size": n_("Display Size"),
    "body": n_("Text"), "size": n_("Size"), "size_y": n_("Size Y"), "extrude": n_("Extrude"),
    "align_x": n_("Alignment"), "radius": n_("Radius"), "bevel_depth": n_("Bevel Depth"),
    "energy": n_("Power"), "color": n_("Color"), "use_shadow": n_("Shadow"), "shape": n_("Shape"),
    "angle": n_("Angle"), "spot_size": n_("Spot Size"), "spot_blend": n_("Spot Blend"), "look_at": n_("Aim At"),
    "projection": n_("Projection"), "lens": n_("Focal Length"), "ortho_scale": n_("Orthographic Scale"),
    "sensor_fit": n_("Sensor Fit"), "sensor_width": n_("Sensor Width"), "sensor_height": n_("Sensor Height"),
    "clip_start": n_("Clip Start"), "clip_end": n_("Clip End"), "strength": n_("Strength"),
    "environment": n_("Environment"), "constraint": n_("Constraint"), "target": n_("Target"),
    "influence": n_("Influence"), "head": n_("Head"), "tail": n_("Tail"), "roll": n_("Roll"),
    "parent": n_("Parent"), "connected": n_("Connected"), "unparent": n_("Unparent"),
    "rotation_mode": n_("Rotation Mode"), "shape_key": n_("Shape Key"), "value": n_("Value"),
    "frame": n_("Frame"), "property": n_("Property"), "interpolation": n_("Interpolation"),
    "nodes": n_("Nodes"), "links": n_("Links"), "edits": n_("Edits"), "tree": n_("Tree"), "group": n_("Group"),
    "index": n_("Index"), "uv_map": n_("UV Map"), "margin": n_("Margin"), "thickness": n_("Thickness"),
    "offset": n_("Offset"), "levels": n_("Viewport Levels"), "render_levels": n_("Render Levels"),
    "subdivision_type": n_("Subdivision"), "colliders": n_("Colliders"),
    "collider_influence": n_("Collider Influence"), "joint_bulge": n_("Joint Bulge"),
    "joint_tighten": n_("Joint Tighten"), "softness": n_("Softness"), "preset": n_("Preset"),
    "side": n_("Side"), "clearance_mm": n_("Clearance"), "ease_mm": n_("Ease"), "width": n_("Width"),
    "length": n_("Length"), "arch": n_("Arch"), "profile": n_("Profile"), "extrude_thickness": n_("Wall Thickness"),
    "samples_v": n_("Samples"), "unpose_to_rest": n_("Pose Lock"), "link_count": n_("Links"),
    "strands": n_("Strands"), "twist_deg": n_("Twist"), "hair_color": n_("Hair Color"),
    "highlight_strength": n_("Highlight"), "band_height": n_("Band Height"), "comb_breakup": n_("Comb Breakup"),
    "align_mode": n_("Align"), "transfer_weights": n_("Transfer Weights"), "max_bone_influences": n_("Max Bones"),
    "store_as_shape_key": n_("Save Shape Key"), "fix_mode": n_("Fix Mode"), "pose_profile": n_("Pose Battery"),
    "create_corrective_keys": n_("Corrective Keys"), "mask_covered_body": n_("Mask Covered Body"),
    "export_mode": n_("Export Mode"), "shape_key_name": n_("Shape Key"), "toggle_property": n_("Toggle Property"),
    "style": n_("Style"), "bands": n_("Bands"), "base_color": n_("Base Color"), "shadow_color": n_("Shadow Color"),
    "shadow_threshold": n_("Shadow Threshold"), "rim_strength": n_("Rim Strength"), "vertex_group": n_("Vertex Group"),
    "thickness_factor": n_("Thickness Factor"), "mix_factor": n_("Mix"), "apply": n_("Apply"),
    "source_type": n_("Source"), "crease_threshold": n_("Crease Angle"), "segments": n_("Segments"),
    "key_energy": n_("Key Power"), "fill_energy": n_("Fill Power"), "rim_energy": n_("Rim Power"),
    "view_transform": n_("View Transform"), "body_type": n_("Body"), "part": n_("Part"), "pose": n_("Pose"),
    "height_m": n_("Height"), "subdiv_levels": n_("Subdivision"), "eye_shape": n_("Eye Shape"),
    "highlight_style": n_("Highlights"), "iris_color": n_("Iris Color"), "eye_scale": n_("Eye Scale"),
    "include_mouth_interior": n_("Mouth Interior"), "bangs": n_("Bangs"), "back_style": n_("Back Hair"),
    "side_locks": n_("Side Locks"), "strand_count": n_("Strands"), "ahoge": n_("Ahoge"),
    "skin_color": n_("Skin Color"), "blush_strength": n_("Blush"), "light_azimuth_deg": n_("Light Azimuth"),
    "sdf_resolution": n_("SDF Resolution"), "garment_preset": n_("Garment"), "hem_length": n_("Hem Length"),
    "eyes": n_("Eyes"), "hair": n_("Hair"), "garments": n_("Garments"), "hand": n_("Hand"),
    "grip_style": n_("Grip Style"), "clearance": n_("Clearance"), "keyframe": n_("Keyframe"),
    "action": n_("Action"), "match_mode": n_("Match"), "categories": n_("Categories"),
    "overwrite_drivers": n_("Overwrite Drivers"), "remove_empty": n_("Remove Empty"),
    "remove_duplicates": n_("Remove Duplicates"), "remove_broken_drivers": n_("Remove Broken Drivers"),
    "reset_values": n_("Reset Values"), "values": n_("Values"), "operation": n_("Action"),
    "layer": n_("Layer"), "name": n_("Name"), "mix_mode": n_("Mix Mode"), "mute": n_("Mute"), "solo": n_("Solo"),
    "to_index": n_("Position"), "frame_range": n_("Frames"), "targets": n_("Targets"), "source": n_("Source"),
    "root_motion": n_("Root Motion"), "limbs": n_("Limbs"), "limits": n_("Limits"), "yaw": n_("Yaw"),
    "Base Color": n_("Base Color"), "Metallic": n_("Metallic"), "Roughness": n_("Roughness"), "IOR": n_("IOR"),
    "Alpha": n_("Alpha"), "Emission Color": n_("Emission Color"), "Emission Strength": n_("Emission Strength"),
}
_FACE_PRESETS = {
    "TOP": n_("Top faces"), "BOTTOM": n_("Bottom faces"), "FRONT": n_("Front faces"), "BACK": n_("Back faces"),
    "LEFT": n_("Left faces"), "RIGHT": n_("Right faces"), "SIDES": n_("Side faces"),
    "MAX_Z": n_("Highest faces (+Z)"), "MIN_Z": n_("Lowest faces (-Z)"),
    "MAX_X": n_("Rightmost faces (+X)"), "MIN_X": n_("Leftmost faces (-X)"),
    "MAX_Y": n_("Backmost faces (+Y)"), "MIN_Y": n_("Frontmost faces (-Y)"),
}
_EDGE_PRESETS = {
    "VERTICAL": n_("Vertical edges"), "HORIZONTAL": n_("Horizontal edges"),
    "TOP_RIM": n_("Top rim edges"), "BOTTOM_RIM": n_("Bottom rim edges"), "OUTER_RIM": n_("Outer rim edges"),
}

_ON, _OFF = n_("On", "Angelo"), n_("Off", "Angelo")
_ENUM_NOTHING, _ENUM_NGON = n_("Nothing"), n_("N-Gon")
_T_TARGET, _T_BONE = n_("Object: {name}"), n_("Bone: {name}")
_H_TAB_EDIT = n_("Tab toggles Edit Mode")
_H_SEL_VERT, _H_SEL_EDGE, _H_SEL_FACE = n_("1 selects Vertices"), n_("2 selects Edges"), n_("3 selects Faces")
_H_POSE_MODE, _H_F9 = n_("Ctrl+Tab switches to Pose Mode"), n_("F9 adjusts last operation settings")
_TARGET_PARAM_KEYS = ("object", "name", "mesh", "armature", "garment", "body",
                      "body_object", "scalp", "scalp_object", "head_object", "source")


@dataclass(frozen=True)
class Step:
    """One hand command of a card. Every text is ready to draw; an empty field is left out."""
    kind: str
    index: int
    title: str
    keys: tuple = ()
    path: tuple = ()
    opens: tuple = ()
    settings: tuple = ()
    needs: tuple = ()
    note: str = ""
    command: bool = False


def operations(message):
    """The typed operations of a step's row, or () when the step is not a typed edit."""
    if not isinstance(message, dict) or current_tool_name(message.get("tool", "")) not in PROGRAM_TOOLS:
        return ()
    for container in (message.get("arguments"), message.get("result")):
        if not isinstance(container, dict):
            continue
        program = container.get("program") if isinstance(container.get("program"), dict) else container
        found = program.get("operations")
        if isinstance(found, list):
            return tuple(item for item in found if isinstance(item, dict))
    return ()


def has_card(message):
    """Whether a step's row has a how-to card (cheap: no lookup)."""
    return bool(operations(message))


def _aliases(message, ops):
    found = {}
    for op in ops:
        params = op.get("parameters") if isinstance(op.get("parameters"), dict) else {}
        alias, name = params.get("alias"), params.get("name")
        if isinstance(alias, str) and alias and isinstance(name, str) and name:
            clean = alias.lstrip("$")
            found["$" + clean] = found[clean] = name
    result = message.get("result") if isinstance(message, dict) else None
    changes = result.get("changes") if isinstance(result, dict) else None
    if isinstance(changes, dict):
        for bucket in ("added", "modified"):
            for entry in changes.get(bucket) or ():
                if isinstance(entry, dict) and isinstance(entry.get("handle"), str) and isinstance(entry.get("name"), str):
                    found[entry["handle"]] = entry["name"]
    return found


def steps(message, lookup):
    """The card of one step's row: its hand commands in order, at most ``MAX_STEPS``."""
    ops = operations(message)
    aliases, found = _aliases(message, ops), []
    for index, operation in enumerate(ops):
        hand = learn_routes.hand(operation)
        kind = operation.get("kind") if isinstance(operation.get("kind"), str) else ""
        built = [s for s in (_step(route, operation, kind, index, lookup, aliases) for route in hand.routes) if s is not None]
        if not built:
            reason = hand.reason or learn_routes.OWN_TOOL
            needs = _target_pills(operation, operation.get("parameters") or {}, aliases, lookup) if not hand.routes else ()
            built = [Step(kind, index, iface_(T_OWN), needs=needs, note=iface_(reason))]
        if found and len(found) + len(built) > MAX_STEPS:
            break   # Whole operations only: never a sequence cut before its last command.
        found.extend(built)
        if len(found) >= MAX_STEPS:
            break
    return tuple(found[:MAX_STEPS])


def _step(route, operation, kind, index, lookup, aliases):
    parameters = operation.get("parameters") if isinstance(operation.get("parameters"), dict) else {}
    if route.operator:
        title = lookup.operator_label(route.operator)
        if not title:
            return None
    else:
        title = iface_(route.title)
    item = [(lookup.item_label(route.item) if route.item else "") or title]
    if route.operator and route.choice:
        chosen = lookup.enum_label(route.operator, route.choice, dict(route.properties)[route.choice])
        if chosen:
            item = item + [chosen] if route.submenu else [chosen]
    path, opens = _path(route, item, lookup)
    keys = _keys(route, lookup)
    settings = _settings(route, kind, parameters, lookup, aliases)
    needs = _needs(route, operation, parameters, lookup, aliases)
    note = _note(route, parameters, settings)
    return Step(kind, index, title, keys, path, opens, settings, needs, note, bool(route.operator and not route.angelo_path))


def _keys(route, lookup):
    if route.popup_menu:
        key = lookup.menu_key(route.popup_menu, route.editor, route.mode)
        return (key,) if key else ()
    if not route.operator:
        return ()
    found = tuple(lookup.keys(route.operator, route.properties, route.editor, route.mode, free=route.free))
    if not found and route.tool_id:
        tool_keys = getattr(lookup, "tool_keys", None)
        if callable(tool_keys):
            found = tuple(tool_keys(route.tool_id, route.editor, route.mode))
    return found


def _path(route, item, lookup):
    if route.angelo_path and not route.menus and not route.tab:
        return tuple(part if part == "+" else iface_(part) for part in route.angelo_path), ()
    if not route.menus and not route.tab:
        return (), ()
    labels = [lookup.menu_label(menu) for menu in route.menus]
    if not all(labels):
        return (), ()
    path = [lookup.editor_label(route.editor)]
    if route.tab:
        path.append(lookup.tab_label(route.tab))
    path += labels + (item if route.operator else [])
    opens = ()
    for menu, label in zip(reversed(route.menus), reversed(labels)):
        key = lookup.menu_key(menu, route.editor, route.mode)
        if key:
            opens = (label, key)
            break
    return tuple(text for text in path if text), opens


def _format_fallback(unit, value):
    if isinstance(value, bool):
        return iface_(_ON if value else _OFF)
    if unit == "ENUM_NOTHING":
        return iface_(_ENUM_NOTHING)
    if unit == "ENUM_NGON":
        return iface_(_ENUM_NGON)
    if unit == "COLOR" and isinstance(value, (list, tuple)) and len(value) in (3, 4) and all(_set.is_finite_number(c) for c in value):
        return "#%02X%02X%02X" % tuple(max(0, min(255, round(float(c) * 255))) for c in value[:3])
    if unit == "AXES" and isinstance(value, (list, tuple)) and len(value) == 3:
        chosen = [axis for axis, on in zip(("X", "Y", "Z"), value) if on]
        return list_join(chosen) if chosen else iface_(_OFF)
    if unit == "LIST" and isinstance(value, (list, tuple)):
        return list_join([str(item) for item in value])
    if isinstance(value, (list, tuple)):
        return list_join([_format_fallback(unit, item) for item in value])
    if _set.is_finite_number(value):
        if unit == "ROTATION":
            return "%.4g°" % math.degrees(float(value))
        if unit == "DEG":
            return "%.4g°" % float(value)
        if unit in ("CAMERA", "MM"):
            return "%.4g mm" % float(value)   # i18n: SI millimetre unit suffix
        if unit == "POWER":
            return "%.4g W" % float(value)    # i18n: SI watt unit suffix
        if unit == "LENGTH":
            return "%.4g m" % float(value)    # i18n: SI metre unit suffix
        return "%.4g" % float(value) if isinstance(value, float) else str(value)
    return str(value)


def _settings(route, kind, parameters, lookup, aliases):
    values = parameters.get("properties") if isinstance(parameters.get("properties"), dict) else parameters
    found, seen = [], set()
    if route.operator:
        for parameter, name in route.settings:
            if values.get(parameter) is None:
                continue
            shown = lookup.setting(route.operator, name, values[parameter])
            if shown:
                pair = tuple(shown)
                found.append(pair)
                seen.add(pair[0])
    resolver = getattr(lookup, "object_name", None)
    struct_setting = getattr(lookup, "struct_setting", None)
    format_value = getattr(lookup, "format_value", None)
    extras = _set.extract_extra_settings(kind, route, parameters, aliases, resolver=resolver,
                                         angelo_fields=_angelo.param_fields(kind, parameters))
    for struct_name, prop_name, label_key, value, unit in extras:
        pair = struct_setting(struct_name, prop_name, value, unit) if (struct_name and prop_name and callable(struct_setting)) else None
        if pair is None:
            label = iface_(_LABELS[label_key]) if label_key in _LABELS else label_key
            text = _format_fallback(unit, value) if unit in ("ENUM_NOTHING", "ENUM_NGON") or not callable(format_value) \
                else format_value(unit, value)
            pair = (label, text)
        if pair[0] and pair[1] and pair[0] not in seen:
            found.append((pair[0], pair[1]))
            seen.add(pair[0])
    return tuple(found)


def _count(parameters, field):
    chosen = parameters.get(field)
    return len(chosen) if isinstance(chosen, list) else 0


def _direction_label(vec):
    if not isinstance(vec, (list, tuple)) or len(vec) != 3 or not all(_set.is_finite_number(v) for v in vec):
        return ""
    x, y, z = (float(v) for v in vec)
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-6:
        return ""
    ux, uy, uz = x / length, y / length, z / length
    for axis, val in (("X", ux), ("Y", uy), ("Z", uz)):
        if abs(val) > 0.96:
            return ("+" if val > 0 else "-") + axis
    return list_join(["%.2g" % v for v in (ux, uy, uz)])


def _describe_face_selector(selector):
    if isinstance(selector, str):
        key = selector.strip().upper()
        if key in _FACE_PRESETS:
            return iface_(_FACE_PRESETS[key])
        return iface_("Faces matching {rule}", rule=selector.strip()) if selector.strip() else ""
    if not isinstance(selector, dict) or not selector:
        return ""
    parts = []
    preset = selector.get("preset")
    if isinstance(preset, str) and preset.upper() in _FACE_PRESETS:
        parts.append(iface_(_FACE_PRESETS[preset.upper()]))
    if selector.get("normal") is not None and not parts:
        direction = _direction_label(selector["normal"])
        if direction:
            parts.append(iface_("Faces facing {direction}", direction=direction))
    axis, cmin, cmax = selector.get("coord_axis"), selector.get("coord_min"), selector.get("coord_max")
    if isinstance(axis, str) and (cmin is not None or cmax is not None):
        if cmin is not None and cmax is not None:
            parts.append(iface_("Faces where {axis} is {lo}..{hi}", axis=axis.upper(),
                                lo="%.4g" % float(cmin), hi="%.4g" % float(cmax)))
        elif cmin is not None:
            parts.append(iface_("Faces where {axis} >= {value}", axis=axis.upper(), value="%.4g" % float(cmin)))
        else:
            parts.append(iface_("Faces where {axis} <= {value}", axis=axis.upper(), value="%.4g" % float(cmax)))
    if selector.get("material_index") is not None:
        parts.append(iface_("Faces in material slot {slot}", slot=int(selector["material_index"]) + 1))
    if selector.get("face_set") is not None:
        parts.append(iface_("Face set {index}", index=int(selector["face_set"])))
    return list_join(parts) if parts else iface_("Matching faces")


def _describe_edge_selector(selector):
    if isinstance(selector, str):
        raw, up = selector.strip(), selector.strip().upper()
        if up in _EDGE_PRESETS:
            return iface_(_EDGE_PRESETS[up])
        if raw.lower() == "boundary":
            return iface_("Boundary edges")
        if raw.lower().startswith("sharp"):
            return iface_("Sharp edges")
        return iface_("Edges matching {rule}", rule=raw) if raw else ""
    if not isinstance(selector, dict) or not selector:
        return ""
    parts = []
    preset = selector.get("preset")
    if isinstance(preset, str) and preset.upper() in _EDGE_PRESETS:
        parts.append(iface_(_EDGE_PRESETS[preset.upper()]))
    if selector.get("boundary") == "ONLY":
        parts.append(iface_("Boundary edges"))
    elif selector.get("boundary") == "EXCLUDE":
        parts.append(iface_("Interior edges"))
    if selector.get("sharp") is True:
        parts.append(iface_("Sharp edges"))
    elif selector.get("sharp") is False:
        parts.append(iface_("Smooth edges"))
    sharp_deg, angle_min = selector.get("sharp_angle"), selector.get("angle_min")
    if _set.is_finite_number(sharp_deg) and float(sharp_deg) > 0:
        parts.append(iface_("Edges sharper than {angle}", angle="%.4g°" % float(sharp_deg)))
    elif _set.is_finite_number(angle_min) and float(angle_min) > 1e-6:
        parts.append(iface_("Edges sharper than {angle}", angle="%.4g°" % math.degrees(float(angle_min))))
    if selector.get("between_faces"):
        parts.append(iface_("Edges between selected faces"))
    return list_join(parts) if parts else iface_("Matching edges")


def _target_pills(operation, parameters, aliases, lookup):
    resolver, pills = getattr(lookup, "object_name", None), []
    target_name = _set.resolve_ref(operation.get("target"), aliases, resolver)
    if not target_name and isinstance(parameters, dict):
        for key in _TARGET_PARAM_KEYS:
            if parameters.get(key) is not None:
                cand = _set.resolve_ref(parameters[key], aliases, resolver)
                if cand:
                    target_name = cand
                    break
    if target_name:
        pills.append(iface_(_T_TARGET, name=target_name))
    if isinstance(parameters, dict) and isinstance(parameters.get("bone"), str) and parameters["bone"]:
        pills.append(iface_(_T_BONE, name=parameters["bone"]))
    return tuple(pills)


def _needs(route, operation, parameters, lookup, aliases):
    needs = [lookup.mode_label(route.mode)] if route.mode in learn_routes.MODES else []
    if route.mode == learn_routes.EDIT:
        faces, edges, vertices = (_count(parameters, f) for f in ("face_indices", "edge_indices", "vertex_indices"))
        if faces:
            needs.append(plural_(faces, "{count} face selected", "{count} faces selected"))
        if edges:
            needs.append(plural_(edges, "{count} edge selected", "{count} edges selected"))
        if vertices:
            needs.append(plural_(vertices, "{count} vertex selected", "{count} vertices selected"))
        face_sel, edge_sel = parameters.get("face_selector"), parameters.get("edge_selector")
        legacy = parameters.get("selector") if parameters.get("selector") is not None else parameters.get("select")
        if face_sel is not None:
            needs.append(_describe_face_selector(face_sel))
        if edge_sel is not None:
            needs.append(_describe_edge_selector(edge_sel))
        if legacy is not None and face_sel is None and edge_sel is None:
            is_edge = route.operator == "mesh.bevel" or "edges" in " ".join(route.menus)
            needs.append(_describe_edge_selector(legacy) if is_edge else _describe_face_selector(legacy))
    needs.extend(_target_pills(operation, parameters, aliases, lookup))
    return tuple(text for text in needs if text)


def _note(route, parameters, settings):
    base = iface_(route.differs) if route.differs else ""
    hints = []
    if route.mode == learn_routes.EDIT:
        hints.append(iface_(_H_TAB_EDIT))
        if parameters.get("face_indices") or parameters.get("face_selector") is not None or "VIEW3D_MT_edit_mesh_faces" in route.menus:
            hints.append(iface_(_H_SEL_FACE))
        elif parameters.get("edge_indices") or parameters.get("edge_selector") is not None or "VIEW3D_MT_edit_mesh_edges" in route.menus:
            hints.append(iface_(_H_SEL_EDGE))
        elif parameters.get("vertex_indices"):
            hints.append(iface_(_H_SEL_VERT))
    elif route.mode == learn_routes.POSE:
        hints.append(iface_(_H_POSE_MODE))
    if route.operator and route.settings and settings and "F9" not in base:
        hints.append(iface_(_H_F9))
    hint_text = list_join(hints) if hints else ""
    return join((base, hint_text)) if (base and hint_text) else (base or hint_text)
