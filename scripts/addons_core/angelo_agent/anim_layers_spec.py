# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers: the operation's parameters, their cross-field rules and the facts it reports. No bpy.

An object's animation layers are the layers of its Action (Blender's layered Actions; Angelo lifts upstream's
one-layer limit, doc/angelo/animation_layers.rst). They blend bottom to top; each has a mix mode and an influence,
can be muted or soloed, and the active one is where keys go and what the Dope Sheet and Graph Editor show.

One operation, ``anim_layer``, does everything a person does on the Animation Layers panel:

* ``ADD``: a new layer on top (it becomes active), optionally with ``keys`` written into it in the layer's own values
  and ``cyclic`` (its new curves repeat);
* ``SET``: a layer's mix mode, influence, mute, solo, name or keys;
* ``ACTIVATE``, ``MOVE`` (``to_index``, 0 = bottom), ``REMOVE``;
* ``MERGE_DOWN``: the layer into the one below, sampled over a frame range;
* ``FLATTEN``: every playing layer into one.

Layer values: Offset (the default for a new layer) adds a layer's values to the layers below as offsets from the
property's rest value (location 0, rotation 0 or the unit quaternion, scale 1; scale multiplies, rotations compose),
so a layer keys small offsets around rest. Replace overrides by its influence; Add, Subtract and Multiply
apply the raw values per channel. A channel no layer below animates is first anchored in the bottom layer at its
current value, so a layer never makes an object jump to its rest value.
"""

import re

from . import read_only
from .refusal_codes import RefusalError

OPERATIONS = ("ADD", "SET", "ACTIVATE", "MOVE", "REMOVE", "MERGE_DOWN", "FLATTEN")
MIX_MODES = ("REPLACE", "OFFSET", "ADD", "SUBTRACT", "MULTIPLY")   # Blender's ActionLayer.mix_mode identifiers.
DEFAULT_MIX_MODE = "OFFSET"
FLAGS = ("KEEP", "ON", "OFF")   # mute and solo: unchanged, set, cleared.
MAX_KEYS_CHANNELS = 64
MAX_KEYS_PER_CHANNEL = 512
MAX_LAYERS = 32
NAME_MAX = 63
CHANNEL_PATTERN = (r'^(?:[A-Za-z_][A-Za-z0-9_]*|\["[^"\\]{1,64}"\])'
                   r'(?:\[(?:[0-9]{1,6}|"[^"\\]{1,64}")\]|\.[A-Za-z_][A-Za-z0-9_]*){0,12}$')

_VALUE = {"anyOf": [{"type": "number"}, {"type": "array", "items": {"type": "number"}, "minItems": 1, "maxItems": 4}]}
KEY_CHANNEL = {
    "type": "object", "additionalProperties": False, "required": ["property", "frames"],
    "properties": {
        "property": {"type": "string", "maxLength": 256, "pattern": CHANNEL_PATTERN,
                     "description": "Data path on the object, e.g. location or pose.bones[\"Arm\"].rotation_quaternion"},
        "index": {"type": "integer", "minimum": -1, "maximum": 63, "default": -1,
                  "description": "Array index; -1 keys every element from a list value"},
        "frames": {"type": "array", "minItems": 1, "maxItems": MAX_KEYS_PER_CHANNEL,
                   "items": {"type": "array", "minItems": 2, "maxItems": 2,
                             "prefixItems": [{"type": "number"}, _VALUE]},
                   "description": "[frame, value] pairs in the layer's own values"},
    }}

PARAMETERS = {
    "type": "object", "additionalProperties": False, "required": ["operation"],
    "properties": {
        "operation": {"enum": list(OPERATIONS)},
        "layer": {"type": "string", "maxLength": NAME_MAX, "default": "",
                  "description": "The layer's name (ADD: the new layer's; others: the layer acted on, empty for "
                                 "the active layer)"},
        "name": {"type": "string", "maxLength": NAME_MAX, "default": "", "description": "SET: a new name"},
        "mix_mode": {"enum": ["KEEP"] + list(MIX_MODES), "default": "KEEP",
                     "description": "OFFSET (ADD's default) adds offsets from rest; REPLACE overrides; KEEP leaves it"},
        "influence": {"type": "number", "minimum": -1, "maximum": 1, "default": -1,
                      "description": "0-1; -1 keeps the layer's (a new layer: 1)"},
        "mute": {"enum": list(FLAGS), "default": "KEEP"},
        "solo": {"enum": list(FLAGS), "default": "KEEP"},
        "to_index": {"type": "integer", "minimum": 0, "maximum": MAX_LAYERS - 1, "default": 0},
        "keys": {"type": "array", "maxItems": MAX_KEYS_CHANNELS, "items": KEY_CHANNEL, "default": []},
        "cyclic": {"type": "boolean", "default": False,
                   "description": "ADD/SET with keys: the keyed curves repeat (a Cycles modifier)"},
        "frame_range": {"type": "array", "items": {"type": "number"}, "minItems": 0, "maxItems": 2, "default": [],
                        "description": "MERGE_DOWN/FLATTEN: [first, last] sampled frame (empty: the scene's range)"},
        "step": {"type": "number", "minimum": 0.1, "maximum": 100, "default": 1.0},
    },
}

# The fields each operation takes besides operation and layer; a field another operation owns is refused.
FIELDS = read_only.frozen({
    "ADD": ("mix_mode", "influence", "mute", "solo", "keys", "cyclic"),
    "SET": ("name", "mix_mode", "influence", "mute", "solo", "keys", "cyclic"),
    "ACTIVATE": (),
    "MOVE": ("to_index",),
    "REMOVE": (),
    "MERGE_DOWN": ("frame_range", "step"),
    "FLATTEN": ("frame_range", "step"),
})

# What the validators read (a schema a model is sent stays the plain PARAMETERS): the frozen schema, defaults and
# field names.
_SCHEMA = read_only.frozen(PARAMETERS)
_DEFAULTS = read_only.frozen({key: value.get("default") for key, value in PARAMETERS["properties"].items()
                              if key != "operation"})
_NAMES = frozenset(PARAMETERS["properties"])


def defaults():
    return read_only.thawed(_DEFAULTS)


def canonical(raw):
    """The parameters with every default filled in, after the cross-field rules (raises RefusalError)."""
    params = defaults()
    params.update(raw)
    operation = params.get("operation")
    if operation not in OPERATIONS:
        raise RefusalError("operation is one of " + ", ".join(OPERATIONS), code="VALIDATION")
    unknown = sorted(set(raw) - _NAMES)
    if unknown:
        raise RefusalError("Unknown parameters: " + ", ".join(unknown), code="VALIDATION")
    _shape(_SCHEMA, dict(raw), "parameters")   # Every route (the operator's JSON too) gets the schema's shapes.
    base = defaults()
    given = [key for key in raw if key not in ("operation", "layer") and raw[key] != base.get(key)]
    foreign = [key for key in given if key not in FIELDS[operation]]
    if foreign:
        raise RefusalError("%s takes %s; not %s" % (operation, ", ".join(FIELDS[operation]) or "only layer",
                                                    ", ".join(foreign)), code="VALIDATION")
    if operation == "FLATTEN" and raw.get("layer"):
        raise RefusalError("FLATTEN merges every playing layer; it takes no layer", code="VALIDATION")
    if operation == "ADD" and not params["layer"].strip():
        raise RefusalError("ADD names the new layer", code="VALIDATION")
    if operation == "SET" and not given:
        raise RefusalError("SET changes at least one of " + ", ".join(FIELDS["SET"]), code="VALIDATION")
    if params["cyclic"] and not params["keys"]:
        raise RefusalError("cyclic applies to the keys the operation writes", code="VALIDATION")
    if len(params["frame_range"]) not in (0, 2) or (params["frame_range"] and
                                                     params["frame_range"][1] < params["frame_range"][0]):
        raise RefusalError("frame_range is [first, last] with last at or after first, or empty", code="VALIDATION")
    if params["influence"] != -1 and not 0 <= params["influence"] <= 1:
        raise RefusalError("influence is 0-1, or -1 to keep it", code="VALIDATION")
    for channel in params["keys"]:
        _check_channel(channel)
    if operation == "ADD" and params["mix_mode"] == "KEEP":
        params["mix_mode"] = DEFAULT_MIX_MODE
    return params


_KINDS = read_only.frozen({"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
                           "boolean": bool})


def _shape(schema, value, path):
    """Refuse ``value`` that is not ``schema``'s shape (the subset PARAMETERS uses), naming the path: types, required
    and unknown fields, enums, data paths and exact arities, so a malformed call is a validation refusal, never a
    KeyError or TypeError further on. Bounds (how many channels, keys or elements, a number's range) are left to the
    rules, which refuse them with their own codes (TOO_MANY_CHANNELS, RNA_ARRAY_LENGTH...)."""
    def bad(why):
        raise RefusalError("%s %s" % (path, why), code="VALIDATION")
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            try:
                return _shape(option, value, path)
            except RefusalError:
                continue
        bad("is not one of the forms it takes")
    if "enum" in schema and value not in schema["enum"]:
        bad("is one of " + ", ".join(map(str, schema["enum"])))
    kind = schema.get("type")
    if kind:
        boolean = isinstance(value, bool)
        if (not boolean) if kind == "boolean" else (boolean or not isinstance(value, _KINDS[kind])):
            bad("is a" + ("n " if kind[0] in "aeiou" else " ") + kind)
    if isinstance(value, float) and value - value != 0:
        bad("is a finite number")
    if isinstance(value, str):
        if len(value) > schema.get("maxLength", len(value)):
            bad("is at most %d characters" % schema["maxLength"])
        if "pattern" in schema and not re.match(schema["pattern"], value):
            bad("is not a data path")
    if isinstance(value, list):
        exact = schema.get("minItems") == schema.get("maxItems")   # An arity (a [frame, value] pair), not a bound.
        if len(value) < schema.get("minItems", 0) or exact and len(value) != schema.get("maxItems", len(value)):
            bad("holds %s items" % (schema["minItems"] if exact else "at least %d" % schema.get("minItems", 0)))
        prefix = schema.get("prefixItems", ())
        for i, item in enumerate(value):
            item_schema = prefix[i] if i < len(prefix) else schema.get("items")
            if item_schema is not None:
                _shape(item_schema, item, "%s[%d]" % (path, i))
    if isinstance(value, dict):
        missing = [key for key in schema.get("required", ()) if key not in value]
        extra = sorted(set(value) - set(schema.get("properties", {})))
        if missing or (extra and schema.get("additionalProperties") is False):
            bad("needs " + ", ".join(missing) if missing else "takes no " + ", ".join(extra))
        for key, item in value.items():
            if key in schema.get("properties", {}):
                _shape(schema["properties"][key], item, "%s.%s" % (path, key))
    return value


def _check_channel(channel):
    index = channel.get("index", -1)
    if index < -1:
        raise RefusalError("%s: index is -1 (every element) or an element's index" % channel["property"],
                           code="VALIDATION")
    for pair in channel["frames"]:
        value = pair[1]
        if index == -1 and not isinstance(value, list):
            raise RefusalError("%s: index -1 keys every element, so each value is a list" % channel["property"],
                               code="VALIDATION")
        if index != -1 and isinstance(value, list):
            raise RefusalError("%s: one index takes one number per frame" % channel["property"], code="VALIDATION")
    lengths = {len(pair[1]) for pair in channel["frames"] if isinstance(pair[1], list)}
    if len(lengths) > 1:
        raise RefusalError("%s: every frame gives the same number of elements" % channel["property"],
                           code="VALIDATION")
    frames = [pair[0] for pair in channel["frames"]]
    if len(set(frames)) != len(frames):
        raise RefusalError("%s: each frame is keyed once" % channel["property"], code="VALIDATION")


def typed_to_run(params):
    """The raw ``run`` parameters of a canonical typed ``anim_layer`` operation (anim_structure_spec): nulls are
    "leave it as it is", keys are ``{frame, value}`` rows. Only what the operation states is passed, so the shared
    rules (``canonical``) refuse the same things on both routes."""
    raw = {"operation": params["operation"]}
    for key in ("layer", "name"):
        if params.get(key):
            raw[key] = params[key]
    if params.get("mix_mode"):
        raw["mix_mode"] = params["mix_mode"]
    if params.get("influence") is not None:
        raw["influence"] = params["influence"]
    for flag in ("mute", "solo"):
        if params.get(flag) is not None:
            raw[flag] = "ON" if params[flag] else "OFF"
    if params.get("to_index") is not None:
        raw["to_index"] = params["to_index"]
    if params.get("keys"):
        raw["keys"] = [{"property": channel["property"], "index": channel.get("index", -1),
                        "frames": [[row["frame"], row["value"]] for row in channel["frames"]]}
                       for channel in params["keys"]]
    if params.get("cyclic"):
        raw["cyclic"] = True
    if params.get("frame_range"):
        raw["frame_range"] = list(params["frame_range"])
    if params.get("step", 1.0) != 1.0:
        raw["step"] = params["step"]
    return raw


def expand(channel):
    """``(index, [(frame, value), ...])`` per element of one ``keys`` channel."""
    index = channel.get("index", -1)
    if index != -1:
        return [(index, [(float(f), float(v)) for f, v in channel["frames"]])]
    size = len(channel["frames"][0][1])
    return [(i, [(float(f), float(v[i])) for f, v in channel["frames"]]) for i in range(size)]


def layer_fact(name, mix_mode, influence, mute, solo, active, channels, keys):
    return {"name": name, "mix_mode": mix_mode, "influence": round(float(influence), 4), "mute": bool(mute),
            "solo": bool(solo), "active": bool(active), "channels": int(channels), "keys": int(keys)}


def receipt(params, after, merged_keys=None):
    """What the agent reads back: the object's layers, bottom first, and what the operation wrote."""
    result = {"operation": params["operation"], "layers": after.get("layers", []), "action": after.get("action")}
    if merged_keys is not None:
        result["merged_keys"] = merged_keys
    return result
