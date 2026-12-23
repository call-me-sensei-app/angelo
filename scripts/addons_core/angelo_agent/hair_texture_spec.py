# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed edits to a strand-local texture. The same validator reads saved marks and new strokes."""

from .action_schema_types import _validate, array, boolean, enum, integer, nullable, number, obj, stated, text

MAX_LAYERS = 16
MAX_MARKS = 128
MAX_POINTS = 256
MAX_STRANDS = 256
MAX_STATE = 1024 * 1024
STACK = "angelo_hair_texture_v1"
TEXTURE = "angelo_hair_texture_atlas"
HM_TEXTURE = "angelo_hair_hm_overlay_atlas"

LAYER_TYPES = ("MARKS", "GRADIENT", "FILL", "ADJUSTMENT", "IMAGE")
BLEND_MODES = ("NORMAL", "MULTIPLY", "SCREEN", "OVERLAY", "ADD")
CHANNELS = ("COLOR", "HM")
OUTPUT_MODES = ("EMISSION_OVERLAY", "ALBEDO_FEED")
HM_ROLES = ("SHADOW", "HIGHLIGHT", "NEUTRAL")

_UNIT = number(0, 1)
_NAME = text(48)
_SETTINGS = obj({
    "layer_type": enum(LAYER_TYPES, "MARKS"),
    "channel": enum(CHANNELS, "COLOR"),
    "blend_mode": enum(BLEND_MODES, "NORMAL"),
    "color": array(_UNIT, 4, 4, [0.04, 0.02, 0.12, 1.0]),
    "end_color": array(_UNIT, 4, 4, [0.42, 0.16, 0.68, 1.0]),
    "axis": enum(("STRAND", "ACROSS", "HEIGHT"), "STRAND"),
    "start": number(0, 1, 0.0),
    "end": number(0, 1, 1.0),
    "variation": number(0, 1, 0.0),
    "hue": number(0, 1, 1.0),
    "saturation": number(0, 1, 0.2),
    "value": number(0, 1, 0.5),
    "hue_shift": number(-0.5, 0.5, 0.0),
    "sat_scale": number(0.0, 2.5, 1.0),
    "val_scale": number(0.0, 2.5, 1.0),
    "image_name": nullable(text(63)),
    "seed": integer(0, 65535, 0),
    "opacity": number(0, 1, 1.0),
    "visible": boolean(True),
    "mask": enum(("WHITE", "BLACK"), "WHITE"),
    "anchor": nullable(_NAME),
})
_STROKE = obj({
    "strand": integer(0, MAX_STRANDS - 1, 0),
    "points": array(array(_UNIT, 2, 2), 1, MAX_POINTS),
    "mode": enum(("TIP", "ROOT", "LOOP", "LINE"), "TIP"),
    "target": enum(("COLOR", "ERASE", "REVEAL", "HIDE"), "COLOR"),
    "color": array(_UNIT, 4, 4, [1.0, 1.0, 1.0, 1.0]),
    "radius": number(0.002, 0.25, 0.04),
    "softness": number(0, 1, 0.15),
    "fade_start": number(0, 1, 0.0),
    "fade_end": number(0, 1, 0.0),
    "hm_role": enum(HM_ROLES, "SHADOW"),
    "tilt": number(-1.0, 1.0, 0.0),
    "jagged": number(0.0, 1.0, 0.0),
}, required=("points",))

TEXTURE_SCHEMA = obj({
    "operation": enum(("ADD", "UPDATE", "MOVE", "REMOVE", "STROKE", "FLIP_LAST", "UNDO_LAST", "SET_OUTPUT")),
    "layer": text(48, default="Marks"),
    "slot_index": integer(0, 31, 0),
    "resolution": integer(256, 2048),
    "output_mode": enum(OUTPUT_MODES),
    "settings": stated(_SETTINGS),
    "stroke": _STROKE,
    "to_index": integer(0, MAX_LAYERS - 1),
}, required=("operation",))
_LAYER = obj({"name": _NAME, "settings": _SETTINGS, "marks": array(_STROKE, 0, MAX_MARKS)},
             required=("name", "settings", "marks"))
STACK_SCHEMA = obj({
    "source_uv": text(63), "atlas_uv": text(63), "signature": text(64),
    "resolution": integer(256, 2048), "output_mode": enum(OUTPUT_MODES, "EMISSION_OVERLAY"),
    "layers": array(_LAYER, 0, MAX_LAYERS),
}, required=("source_uv", "atlas_uv", "signature", "resolution", "layers"))
SUMMARY_SCHEMA = array(obj({
    "name": _NAME, "settings": _SETTINGS, "marks": integer(0, MAX_MARKS), "flippable": boolean(False),
}, required=("name", "settings", "marks")), 0, MAX_LAYERS)


def _validate_stroke(stroke):
    points, mode = stroke["points"], stroke["mode"]
    minimum = {"LINE": 1, "LOOP": 3, "TIP": 2, "ROOT": 2}[mode]
    if len(set(map(tuple, points))) < minimum:
        raise ValueError(f"{mode} requires at least {minimum} distinct UV points")
    if mode in {"TIP", "ROOT"} and abs(points[0][0] - points[-1][0]) < 1e-6:
        raise ValueError("Draw across the strand or use Loop for a closed shape")


def validate_edit(params):
    op = params["operation"]
    for field, operations in (("stroke", ("STROKE",)), ("settings", ("ADD", "UPDATE")), ("to_index", ("MOVE",))):
        if field in params and op not in operations:
            raise ValueError(f"{op} does not take {field}")
        if field not in params and op in operations and op != "ADD":
            raise ValueError(f"{op} requires {field}")
    if op == "STROKE":
        _validate_stroke(params["stroke"])
    if op == "ADD":
        check_settings(_validate(params.get("settings", {}), _SETTINGS, "settings"))


def check_settings(settings):
    if settings["layer_type"] == "GRADIENT" and settings["start"] >= settings["end"]:
        raise ValueError("Gradient end must be past its start")


def check_stack(layers, count):
    channels_by_name = {}
    if len(layers) > MAX_LAYERS or sum(len(layer["marks"]) for layer in layers) > MAX_MARKS:
        raise ValueError(f"At most {MAX_LAYERS} layers and {MAX_MARKS} marks per hair texture")
    for layer in layers:
        settings = layer["settings"]
        check_settings(settings)
        if layer["name"] in channels_by_name:
            raise ValueError("Choose a unique layer name")
        channel = settings.get("channel", "COLOR")
        anchor = settings["anchor"]
        if anchor is not None:
            if anchor not in channels_by_name:
                raise ValueError("An anchor must stay below every layer that uses it")
            if channels_by_name[anchor] != channel:
                raise ValueError("An anchor must stay in the same channel as its clipped layer")
        channels_by_name[layer["name"]] = channel
        for mark in layer["marks"]:
            _validate_stroke(mark)
            if mark["strand"] >= count:
                raise ValueError(f"Strand is out of range for this slot (0 to {count - 1})")
            if mark["target"] in {"COLOR", "ERASE"} and settings["layer_type"] != "MARKS":
                raise ValueError("Paint color on a Marks layer or paint this layer's mask")


def edit(stack, params, count):
    """Edit a private stack and return the affected strand, or None if all tiles need rebuilding."""
    import copy
    validate_edit(params)
    dirty = None
    layers = copy.deepcopy(stack["layers"])
    next_output = params["output_mode"] if "output_mode" in params else stack.get("output_mode", "EMISSION_OVERLAY")
    next_res = params.get("resolution", stack["resolution"])
    op, name = params["operation"], params["layer"]
    if op == "SET_OUTPUT":
        if "output_mode" not in params:
            raise ValueError("SET_OUTPUT requires output_mode")
        check_stack(layers, count)
        stack["output_mode"] = next_output
        stack["resolution"] = next_res
        return None
    layer = next((item for item in layers if item["name"] == name), None)
    if op == "ADD" or (layer is None and op == "STROKE" and params["stroke"]["target"] == "COLOR"):
        if layer is not None:
            raise ValueError("Choose a unique layer name")
        settings = _validate(params.get("settings", {}), _SETTINGS, "settings")
        layer = {"name": name, "settings": settings, "marks": []}
        layers.append(layer)
    if layer is None:
        raise ValueError("Select an existing layer first")
    if op == "UPDATE":
        layer["settings"].update(params["settings"])
    elif op == "STROKE":
        layer["marks"].append(params["stroke"])
        dirty = params["stroke"]["strand"]
    elif op in {"FLIP_LAST", "UNDO_LAST"}:
        if not layer["marks"]:
            raise ValueError("This layer has no marks")
        dirty = layer["marks"][-1]["strand"]
        if op == "UNDO_LAST":
            layer["marks"].pop()
        else:
            mark = layer["marks"][-1]
            if mark["mode"] not in {"TIP", "ROOT"}:
                raise ValueError("Only open fills can flip sides")
            mark["mode"] = "ROOT" if mark["mode"] == "TIP" else "TIP"
    elif op in {"REMOVE", "MOVE"}:
        layers.remove(layer)
        if op == "MOVE":
            if params["to_index"] > len(layers):
                raise ValueError("Layer destination is out of range")
            layers.insert(params["to_index"], layer)
    if next_res != stack["resolution"]:
        dirty = None
    check_stack(layers, count)
    stack["layers"] = layers
    stack["resolution"] = next_res
    if "output_mode" in params or "output_mode" in stack:
        stack["output_mode"] = next_output
    return dirty
