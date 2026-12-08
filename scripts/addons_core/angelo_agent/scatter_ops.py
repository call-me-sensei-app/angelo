# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``scatter``, ``scatter_wind``, ``scatter_paint`` and ``scatter_realize`` operations, declared for
Angelo's shared typed-operation pattern (``wrapped_ops``; the agent-verbs design, Part E, revisions 1-4); registered
declarations that the shared runner will dispatch. Plain data with no import until ``wrapped_ops.WrappedOp`` lands: the
shared code turns ``WRAPPED_OPS`` into its declaration, runs ``angelo.scatter`` with ``EXEC_DEFAULT`` on the
program's stage (the surface is the staged target; asset and camera handles are staged and checked unchanged), and
passes ``checks`` and ``receipt`` its snapshots. Contract: doc/angelo/scatter.rst.

The surface and the assets are only read, and the system is a new object running a new node group, so ``mutates``
names nothing (revision 4: only data that existed before the run).

Snapshot shape these functions read (adapted to the shared code's accessors when it lands): ``{"target": {"digest"},
"created": [{"name", "type", "modifiers": [type, ...]}], "scatter": {"instances", "layers": [{"name", "instances"}],
"min_spacing"}}``; ``scatter`` is ``scatter_system.facts`` of the new object with ``min_spacing`` its
``scatter_system.min_spacing`` (1 or more: no two instances closer than the sum of their radii). Checks are pure.
"""

SPACING_TOLERANCE = 1e-3   # Poisson-disk spacing in float32 positions: a hair under 1 is not an overlap.

_HANDLE = {"type": "string", "minLength": 1, "maxLength": 63}
_BAND = {"type": "object", "additionalProperties": False, "required": ["min", "max"],
         "properties": {"min": {"type": "number"}, "max": {"type": "number"}, "soft": {"type": "number", "minimum": 0},
                        "relative": {"const": True}}}
_LAYER = {
    "type": "object", "additionalProperties": False, "required": ["name", "assets", "density"],
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 64},
        "assets": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"object": dict(_HANDLE, handle={"object_type": None, "role": "read"}),
                           "object_name": _HANDLE, "weight": {"type": "number", "exclusiveMinimum": 0}}}},
        "density": {"type": "number", "exclusiveMinimum": 0, "maximum": 100,
                    "description": "Points per square metre, Poisson-disk spaced"},
        "spacing": {"type": "number", "minimum": 0, "maximum": 10,
                    "description": "Multiplies each asset's footprint radius: 1 lets footprints touch"},
        "rules": {"type": "object", "additionalProperties": False, "properties": {
            "slope": _BAND, "height": _BAND,
            "mask": {"type": "object", "additionalProperties": False, "required": ["name"],
                     "properties": {"name": {"type": "string"}, "invert": {"type": "boolean"}}},
            "distance": {"type": "object", "additionalProperties": False, "required": ["objects"], "properties": {
                "objects": {"type": "array", "minItems": 1, "maxItems": 16,
                            "items": dict(_HANDLE, handle={"object_type": None, "role": "read"})},
                "keep_away": {"type": "number", "minimum": 0}, "near": {"type": "number", "minimum": 0},
                "falloff": {"type": "number", "minimum": 0}}},
            "noise": {"type": "object", "additionalProperties": False, "properties": {
                "scale": {"type": "number", "exclusiveMinimum": 0},
                "amount": {"type": "number", "minimum": 0, "maximum": 1}}}}},
        "transform": {"type": "object", "additionalProperties": False, "properties": {
            "scale": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
            "align": {"type": "number", "minimum": 0, "maximum": 1}, "yaw": {"type": "boolean"},
            "tilt": {"type": "number", "minimum": 0, "maximum": 45}}},
        "seed": {"type": "integer", "minimum": 0},
        "wind": {"type": "number", "minimum": 0, "maximum": 1,
                 "description": "How much the layer sways when the system has wind: 0 still (stones), 1 fully"}}}
BIOMES = ("conifer-slopes", "desert-scrub", "dune-grass", "meadow", "mixed-temperate-forest", "rocky-scree")

PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "layers": {"type": "array", "maxItems": 12, "items": _LAYER, "default": [],
                   "description": "Layers placed in order (empty with biome)"},
        "biome": {"enum": [""] + list(BIOMES), "default": "",
                  "description": "A preset's layers and rules; biome_assets names each layer's objects"},
        "biome_assets": {"type": "object", "default": {}, "additionalProperties": {
            "type": "array", "minItems": 1, "maxItems": 16, "items": dict(_HANDLE, handle={"object_type": None,
                                                                                           "role": "read"})}},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2 ** 31 - 1, "default": 0},
        "density_scale": {"type": "number", "minimum": 0, "maximum": 1, "default": 1.0,
                          "description": "Multiplies every layer's density"},
        "cull_camera": dict(_HANDLE, minLength=0, default="", handle={"object_type": "CAMERA", "role": "read"},
                            description="The camera culling keeps the view of (empty: the scene's)"),
        "cull_viewport": {"type": "boolean", "default": False},
        "cull_render": {"type": "boolean", "default": False},
        "cull_distance": {"type": "number", "minimum": 0, "maximum": 1e6, "default": 0.0,
                          "description": "Drop instances farther from the camera (0: no limit)"},
        "proxy": {"type": "boolean", "default": False,
                  "description": "Draw points in the viewport instead of the assets; renders keep them"},
        "viewport_display": {"type": "number", "minimum": 0, "maximum": 1, "default": 1.0,
                             "description": "The share of instances drawn in the viewport"},
        "system_name": {"type": "string", "minLength": 1, "maxLength": 63, "default": "Scatter"},
    },
}

# Structured values reach the operator as canonical JSON in one StringProperty each (revision 1).
JSON_PARAMETERS = ("layers", "biome_assets")


def scatter_checks(parameters, before, after):
    """What the turn's verifier states after a scatter: one check per fact, each ``{"name", "passed", "detail"}``."""
    created = after.get("created", [])
    facts = after.get("scatter", {})
    empty = [layer["name"] for layer in facts.get("layers", ()) if not layer["instances"]]
    spacing = facts.get("min_spacing")
    return [
        {"name": "surface_unchanged", "passed": before["target"]["digest"] == after["target"]["digest"],
         "detail": "the surface is only read"},
        {"name": "one_system", "passed": len(created) == 1 and created[0]["modifiers"] == ["NODES"],
         "detail": "%d new object(s)" % len(created)},
        {"name": "every_layer_placed", "passed": not empty,
         "detail": ("nothing placed for: %s (loosen its rules or raise its density)" % ", ".join(empty)) if empty
         else "%d instances" % facts.get("instances", 0)},
        {"name": "spacing_kept", "passed": spacing is None or spacing >= 1.0 - SPACING_TOLERANCE,
         "detail": "closest pair at %s of their radii" % ("-" if spacing is None else round(spacing, 3))},
    ]


def scatter_receipt(after):
    """What was placed, for the agent: names and counts only."""
    created = after.get("created", [])
    facts = after.get("scatter", {})
    return {"object": created[0]["name"] if created else None, "instances": facts.get("instances", 0),
            "layers": [{"name": layer["name"], "instances": layer["instances"]} for layer in facts.get("layers", ())]}


WIND_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "strength": {"type": "number", "minimum": 0, "maximum": 45, "default": 6.0,
                     "description": "Degrees of lean at a full gust; 0 removes the wind. Values a call leaves out "
                                    "keep the current wind's (these defaults for new wind)"},
        "direction": {"type": "number", "minimum": -360, "maximum": 360, "default": 0.0,
                      "description": "Where the wind blows to, in degrees around Z from +X"},
        "frequency": {"type": "number", "minimum": 0, "maximum": 5, "default": 0.4,
                      "description": "Gusts a second"},
        "gust_size": {"type": "number", "minimum": 0.1, "maximum": 10000, "default": 8.0,
                      "description": "Scene units between gust fronts"},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2 ** 31 - 1, "default": 0},
        "sway": {"type": "object", "default": {}, "additionalProperties": {"type": "number", "minimum": 0,
                                                                             "maximum": 1},
                 "description": "How much each layer sways, {layer name: 0 to 1}; layers left out keep theirs"},
    },
}
WIND_JSON_PARAMETERS = ("sway",)
REALIZE_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "restore": {"type": "boolean", "default": False,
                    "description": "Delete the objects Make Editable made and show the scatter again"},
        "confirm_large": {"type": "boolean", "default": False,
                          "description": "Above 10,000 objects Make Editable refuses with its measured estimate; "
                                         "true makes them anyway"},
    },
}


PAINT_PARAMETERS = {
    "type": "object", "additionalProperties": False, "required": ["path"],
    "properties": {
        "layer": {"type": "string", "maxLength": 64, "default": "", "description": "The layer (empty: the first)"},
        "mode": {"enum": ["PAINT", "ERASE", "SMOOTH"], "default": "PAINT",
                 "description": "PAINT places instances, ERASE removes painted ones, SMOOTH thins their clumps"},
        "path": {"type": "array", "maxItems": 512, "default": [],
                 "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                 "description": "The stroke's points in world space (at least one), on or above the surface; dabs "
                                "every 0.3 radii"},
        "radius": {"type": "number", "exclusiveMinimum": 0, "maximum": 1e5, "default": 1.0,
                   "description": "The brush's radius in scene units"},
        "strength": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5,
                     "description": "Each sample's chance (PAINT: 1 paints about the layer's density)"},
        "hardness": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5,
                     "description": "The share of the radius at full strength; the rest fades to the rim"},
        "relax": {"type": "number", "minimum": 1, "maximum": 10, "default": 1.5,
                  "description": "SMOOTH thins points closer than this many times their layer's spacing"},
        "every_layer": {"type": "boolean", "default": False,
                        "description": "ERASE and SMOOTH reach every layer's painted points"},
        "slope_min": {"type": "number", "minimum": 0, "maximum": 180, "default": 0.0},
        "slope_max": {"type": "number", "minimum": 0, "maximum": 180, "default": 180.0,
                      "description": "PAINT keeps surfaces this steep or less, in degrees from horizontal"},
        "use_height": {"type": "boolean", "default": False},
        "height_min": {"type": "number", "default": -1e4},
        "height_max": {"type": "number", "default": 1e4,
                       "description": "With use_height, PAINT keeps heights between min and max (system space)"},
        "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                      "default": [0.0, 0.0, -1.0], "description": "The way PAINT's rays are cast onto the surface"},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2 ** 31 - 1, "default": 0},
    },
}
PAINT_JSON_PARAMETERS = ("path", "direction")


def paint_checks(parameters, before, after):
    """After ``scatter_paint``: the snapshots' ``paint`` is ``{"painted": {layer: points}}`` (the system's painted
    points per layer, ``scatter_paint.painted_counts``) and ``after``'s ``scatter`` the system's facts with its
    ``min_spacing``."""
    now, was = _observed(after, "paint", ("painted",)), _observed(before, "paint", ("painted",))
    facts = _observed(after, "scatter", ("min_spacing",))
    if now is None or was is None or facts is None:
        return [{"name": "observed", "passed": False, "detail": "no paint snapshot to check"}]
    total = lambda counts: sum(counts.values())
    grew, shrank = total(now["painted"]) - total(was["painted"]), total(was["painted"]) - total(now["painted"])
    mode = parameters.get("mode", "PAINT")
    changed = grew > 0 if mode == "PAINT" else shrank >= 0
    spacing = facts["min_spacing"]
    return [
        {"name": "painted" if mode == "PAINT" else "removed", "passed": changed,
         "detail": "%+d painted point(s)" % (total(now["painted"]) - total(was["painted"]))},
        {"name": "spacing_kept", "passed": spacing is None or spacing >= 1.0 - SPACING_TOLERANCE,
         "detail": "closest pair at %s of their radii" % ("-" if spacing is None else round(spacing, 3))},
    ]


def paint_receipt(after):
    return {"painted": after.get("paint", {}).get("painted", {}),
            "instances": after.get("scatter", {}).get("instances", 0)}


def _observed(snapshot, key, fields):
    """``snapshot[key]`` when it carries every field, else None: a check never passes on what was not observed."""
    value = snapshot.get(key)
    return value if isinstance(value, dict) and all(field in value for field in fields) else None


def wind_checks(parameters, before, after):
    """After ``scatter_wind``: the snapshot's ``wind`` is ``{"object", "keyframes", "instances", "system_instances",
    "system_digest"}`` (``object`` None once the wind is removed), ``before``'s ``wind`` its ``system_digest``."""
    fields = ("object", "keyframes", "instances", "system_instances", "system_digest")
    wind, was = _observed(after, "wind", fields), _observed(before, "wind", ("system_digest",))
    if wind is None or was is None:
        return [{"name": "observed", "passed": False, "detail": "no wind snapshot to check"}]
    removed = parameters.get("strength") == 0
    return [
        {"name": "wind_object", "passed": (wind["object"] is None) if removed else bool(wind["object"]),
         "detail": "no wind object" if removed else "the wind object %s" % wind["object"]},
        {"name": "keyframe_free", "passed": not wind["keyframes"],
         "detail": "%d keyframed channel(s)" % len(wind["keyframes"])},
        {"name": "placement_unchanged", "passed": was["system_digest"] == wind["system_digest"],
         "detail": "the system's placement is only read"},
        {"name": "every_instance_sways", "passed": removed or (wind["instances"] == wind["system_instances"]
                                                              and wind["instances"] > 0),
         "detail": "%s of %s instances" % (wind["instances"], wind["system_instances"])},
    ]


def wind_receipt(after):
    wind = after.get("wind", {})
    return {key: wind.get(key) for key in ("object", "strength", "direction", "frequency", "gust_size", "seed",
                                           "sway")}


def realize_checks(parameters, before, after):
    """After ``scatter_realize``: the snapshot's ``realize`` is ``{"objects", "system_hidden"}`` (the objects that came
    from the system, and whether it is hidden) and ``before``'s ``scatter`` the system's render instances and its
    ``system_hidden`` then; with ``restore``, none of its objects are left and the system is hidden exactly as it was
    before Make Editable (``before_editable``: wind hides it too)."""
    made = _observed(after, "realize", ("objects", "system_hidden"))
    if made is None:
        return [{"name": "observed", "passed": False, "detail": "no snapshot of what was made"}]
    if parameters.get("restore"):
        was = _observed(after, "before_editable", ("system_hidden",))
        return [{"name": "objects_removed", "passed": made["objects"] == 0, "detail": "%s left" % made["objects"]},
                {"name": "system_as_before", "passed": was is not None
                 and made["system_hidden"] == was["system_hidden"], "detail": "the scatter shows as it did"}]
    wanted = _observed(before, "scatter", ("instances",))
    return [
        {"name": "one_object_per_instance", "passed": wanted is not None and made["objects"] == wanted["instances"]
         and made["objects"] > 0, "detail": "%s object(s) for %s instance(s)" % (
             made["objects"], wanted["instances"] if wanted else "?")},
        {"name": "system_hidden", "passed": bool(made["system_hidden"]),
         "detail": "the scatter system is hidden and kept for Undo"},
    ]


def realize_receipt(after):
    made = after.get("realize", {})
    return {"collection": made.get("collection"), "objects": made.get("objects", 0), "layers": made.get("layers", [])}


WRAPPED_OPS = (
    dict(kind="scatter", operator="angelo.scatter", source="angelo", target="MESH", mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]},
         reads_only=False, creates={"object"}, new_ids={"NODETREE"},
         mutates=(),                       # The surface and assets are read; the system and its group are new.
         # The turn budget is shared (wrapped_op_budget.TURN_BUDGET_S). The bound comes from bound_from_timings on
         # Mac 1 and the Windows VM (20+ trials per size), never guessed; None until those runs.
         input_bound=None,
         job_kind=None,
         levers=("density_scale", "cull_distance", "proxy"),   # Fewer instances, fewer kept, cheaper viewport.
         checks=scatter_checks, receipt=scatter_receipt, guide="scatter"),
    # The target is a scatter system or its wind. A new wind is one object (its own mesh) running one new group, and
    # the system and wind link each other in custom properties; the system is hidden and only read; strength 0
    # deletes the wind object and gives the system back its visibility.
    dict(kind="scatter_wind", operator="angelo.scatter_wind", source="angelo", target="MESH", mode="OBJECT",
         parameters=WIND_PARAMETERS, map={name: name for name in WIND_PARAMETERS["properties"]},
         reads_only=False, creates={"object"}, new_ids={"NODETREE", "MESH"},
         mutates={"object", "modifiers", "visibility", "properties"},
         input_bound=None, job_kind=None,
         levers=("strength",),             # 0: no wind, nothing evaluated per frame.
         checks=wind_checks, receipt=wind_receipt, guide="scatter"),
    # The target is a scatter system or its wind. Painted instances are the system's own mesh points: a stroke adds
    # or removes points of that mesh and changes nothing else (``scatter_paint``).
    dict(kind="scatter_paint", operator="angelo.scatter_paint", source="angelo", target="MESH", mode="OBJECT",
         parameters=PAINT_PARAMETERS, map={name: name for name in PAINT_PARAMETERS["properties"]},
         reads_only=False, creates=None,   # Nothing new: points of the system's own mesh.
         mutates={"mesh", "properties"},
         input_bound=None, job_kind=None,
         levers=("radius", "strength"),    # A smaller or lighter stroke places fewer instances.
         checks=paint_checks, receipt=paint_receipt, guide="scatter"),
    # The target is a scatter system or its wind. One linked duplicate per instance in new collections (a parent empty
    # when the system's scale would skew them; a copy of an action that keys transforms besides other channels); the
    # system and its wind are hidden with their modifiers off and custom properties record it. ``restore`` deletes
    # what it made and shows them again.
    dict(kind="scatter_realize", operator="angelo.scatter_realize", source="angelo", target="MESH", mode="OBJECT",
         parameters=REALIZE_PARAMETERS, map={name: name for name in REALIZE_PARAMETERS["properties"]},
         reads_only=False, creates={"object"}, new_ids={"COLLECTION", "ACTION"},
         mutates={"object", "collections", "visibility", "modifiers", "properties"},
         input_bound=None, job_kind=None,
         levers=(),
         checks=realize_checks, receipt=realize_receipt, guide="scatter"),
)
