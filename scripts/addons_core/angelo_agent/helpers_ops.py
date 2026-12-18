# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's Quick Helpers operations, declared for Angelo's shared typed-operation pattern (``wrapped_ops``; the
agent-verbs design, Part E): ``set_down``, ``line_up``, ``distribute``, ``mirror_across`` and ``tidy_mesh``. The
shared runner does not admit scene-level operations, so the agent calls these operators from a reviewed script
(``feature_guide_v230``'s ``helpers`` entry). Contract:
doc/angelo/helpers.rst.

Every operation is scene-level (``target=None``): the objects are write handles in ``objects`` (empty: the
selection), the object they line up with or mirror across a read handle in ``active``. Place Origin has no
declaration: ``origin_set`` is already a typed kind, and ``set_down``'s ``origin_to_bottom`` covers the one place it
lacks.

Snapshot contract for the checks: ``objects`` is keyed by name; each item has a stable ``identity``, captured
before and after, and the world-space facts the operation needs. Omitted object names use the selection captured
before the edit (or all objects in a snapshot already scoped to the selection). ``target`` is the alignment target's
world facts; ``reference`` is the pre-edit active transform for rotation/scale matching to a non-object target.
``support`` maps a source name to a measured surface height, or None for a measured clear path to the floor.
The draft LIVE check expects new modifier IDs, axes and planes. COPY uses the runner's ``created`` rows and
operation-specific facts for selection, mesh identity, faces and base/key positions. Tidy facts cover the mesh ID,
surface and defects eligible for each requested step. Unknown facts fail checks.
"""

from math import dist, isfinite, sqrt

from . import helpers_spec as spec
from .helpers_ops_facts import TIDY_METRICS, mirror_facts, same_surface, same_welded_points, tidy_facts

TOLERANCE = 1e-4   # Metres: a resting object's bottom within this of what it rests on.
_HANDLE = {"type": "string", "minLength": 1, "maxLength": 63}
_OBJECTS = {"type": "array", "maxItems": 256, "default": [],
            "items": dict(_HANDLE, handle={"object_type": None, "role": "write"}),
            "description": "Objects in the current scene, counted once each (omitted or []: the selection)"}
_ACTIVE = dict(_HANDLE, minLength=0, default="", handle={"object_type": None, "role": "read"},
               description="The object to line up with or mirror across (empty: the active object)")
_AXIS = {"enum": ["X", "Y", "Z"], "default": "X"}
_ANCHOR = ["MIN", "CENTER", "MAX", "ORIGIN"]
JSON_PARAMETERS = ("objects",)   # Sent to the operator's string property as JSON.


def _schema(properties):
    return {"type": "object", "additionalProperties": False, "properties": dict(properties, objects=_OBJECTS)}


SET_DOWN = _schema({
    "support": {"enum": ["SURFACE", "FLOOR"], "default": "SURFACE",
                "description": "SURFACE: the first surface straight below, the floor (Z 0) where nothing is"},
    "origin_to_bottom": {"type": "boolean", "default": False,
                         "description": "Put each origin at the middle of its underside first"}})
LINE_UP = _schema({
    "target": {"enum": ["ACTIVE", "CURSOR", "WORLD"], "default": "ACTIVE"}, "active": _ACTIVE,
    "axis_x": {"type": "boolean", "default": True}, "axis_y": {"type": "boolean", "default": True},
    "axis_z": {"type": "boolean", "default": True},
    "anchor": {"enum": _ANCHOR, "default": "CENTER", "description": "Each object's side that lines up"},
    "anchor_to": {"enum": ["SAME"] + _ANCHOR, "default": "SAME",
                  "description": "The target's side: MIN to MAX on Z alone puts each on top"},
    "rotation": {"type": "boolean", "default": False}, "scale": {"type": "boolean", "default": False}})
DISTRIBUTE = _schema({
    "axis": _AXIS, "anchor": {"enum": ["GAPS"] + _ANCHOR, "default": "GAPS",
                              "description": "GAPS: equal empty space, or equal center steps when the span is full"}})
MIRROR_ACROSS = _schema({
    "axis": _AXIS, "active": _ACTIVE,
    "centre": {"enum": ["AUTO", "ACTIVE", "CURSOR", "WORLD"], "default": "AUTO",
               "description": "AUTO: the active object when others are chosen, else the world origin"},
    "method": {"enum": ["LIVE", "COPY"], "default": "LIVE",
               "description": "LIVE: a Mirror modifier; COPY: a reflected mesh with a positive world determinant"}})
TIDY_MESH = _schema(dict({step: {"type": "boolean", "default": step in spec.TIDY_DEFAULTS}
                         for step in spec.TIDY_STEPS},
                         clear_custom_normals={
                             "type": "boolean", "default": True,
                             "description": (
                                 "Clear custom split normals when cleanup modifies a mesh (preserving hard edges as "
                                 "sharp); pass false to refuse meshes with custom normals")},
                         distance={"type": "number", "minimum": 1e-7, "maximum": 1.0, "default": 0.0001,
                                   "description": "Metres: points closer than this can merge"}))


def _requested(parameters, before):
    names = parameters.get("objects") or before.get("selection", sorted(before.get("objects", {})))
    return list(dict.fromkeys(names))


def _same_object(was, now):
    return was is not None and now is not None and was.get("identity") is not None and \
        now.get("identity") == was["identity"]


def _check(name, passed, detail):
    return {"name": name, "passed": bool(passed), "detail": detail}


def _each(effect, parameters, before, after, measure):
    names = _requested(parameters, before)
    checks = []
    for name in names:
        was, now = (snapshot.get("objects", {}).get(name) for snapshot in (before, after))
        if not _same_object(was, now):
            passed, detail = False, "requested object missing or identity changed"
        else:
            try:
                passed, detail = measure(name, was, now)
            except (KeyError, TypeError, ValueError, IndexError, spec.HelperError):
                passed, detail = False, "required measurement missing or invalid"
        checks.append(_check(effect + ":" + name, passed, detail))
    return checks or [_check(effect, False, "no requested objects in the pre-edit snapshot")]


def set_down_checks(parameters, before, after):
    """Each requested object's bottom reaches the measured support without a sideways move."""
    def measure(name, was, now):
        surface = None if parameters.get("support") == "FLOOR" else after["support"][name]
        floor = after.get("floor", 0.0)
        rest = floor if surface is None else surface
        bottom = now["box"][0][2]
        sideways = max(dist(a[:2], b[:2]) for a, b in zip(was["box"], now["box"]))
        if parameters.get("origin_to_bottom"):
            expected = [(now["box"][0][i] + now["box"][1][i]) / 2 for i in (0, 1)] + [bottom]
            origin_ok = dist(now["location"], expected) <= TOLERANCE
        else:
            origin_ok = True
            sideways = max(sideways, dist(was["location"][:2], now["location"][:2]))
        return (abs(bottom - rest) <= TOLERANCE and sideways <= TOLERANCE and origin_ok,
                "bottom %.4f m, expected %.4f m, sideways %.5f m, origin verified: %s" %
                (bottom, rest, sideways, origin_ok))

    return _each("rests", parameters, before, after, measure)


def _rotation_error(a, b):
    # Unit quaternions q and -q represent the same rotation.
    a_norm, b_norm = (sqrt(sum(value * value for value in q)) for q in (a, b))
    if not a_norm or not b_norm or not all(isfinite(length) for length in (a_norm, b_norm)):
        raise ValueError("rotation is not a finite quaternion")
    a, b = [v / a_norm for v in a], [v / b_norm for v in b]
    if len(a) != 4 or len(b) != 4:
        raise ValueError("rotation is not a quaternion")
    return min(dist(a, b), dist(a, [-v for v in b]))


def line_up_checks(parameters, before, after):
    """Check every requested axis and every requested transform match."""
    axes = [i for i, key in enumerate(("axis_x", "axis_y", "axis_z")) if parameters.get(key, True)]
    side = parameters.get("anchor", "CENTER")
    to = parameters.get("anchor_to", "SAME")
    to = side if to == "SAME" else to
    matches = [key for key in ("rotation", "scale") if parameters.get(key)]
    target = before.get("target")
    reference = target if parameters.get("target", "ACTIVE") == "ACTIVE" else before.get("reference")
    active = parameters.get("active") or before.get("active") or (target or {}).get("name")
    fixed = active if parameters.get("target", "ACTIVE") == "ACTIVE" else None
    objects = before.get("objects", {})
    movers = spec.movement_roots(_requested(parameters, before), lambda name: objects.get(name, {}).get("parent"),
                                fixed)
    if not movers:
        return [_check("lined_up", False, "no independently moving objects in the pre-edit snapshot")]

    def measure(name, was, now):
        if parameters.get("target", "ACTIVE") == "ACTIVE":
            actual = after.get("target")
            if not _same_object(target, actual):
                return False, "active target missing or identity changed"
            if dist(target["location"], actual["location"]) > TOLERANCE:
                return False, "active target moved"
            if name == active:
                return (dist(was["location"], now["location"]) <= TOLERANCE,
                        "active target stayed in place")
        if not (axes or matches):
            return False, "no requested alignment effect"
        errors = {"position": max((abs(_side(now, axis, side) - _side(target, axis, to)) for axis in axes),
                                  default=0.0)}
        for key in matches:
            compare = _rotation_error if key == "rotation" else dist
            errors[key] = compare(now[key], reference[key])
        return all(error <= TOLERANCE for error in errors.values()), ", ".join(
            "%s error %.5f" % (key, value) for key, value in errors.items())

    return _each("lined_up", parameters, before, after, measure)


def _side(item, axis, which):
    if which == "ORIGIN":
        return item["location"][axis]
    low, high = item["box"][0][axis], item["box"][1][axis]
    return {"MIN": low, "CENTER": (low + high) / 2, "MAX": high}[which]


def distribute_checks(parameters, before, after):
    """Independently verify the planned spacing and fixed ends from pre-edit bounds."""
    names = _requested(parameters, before)
    initial = before.get("objects", {})
    planned = {}
    axis, requested = parameters.get("axis", "X"), parameters.get("anchor", "GAPS")
    try:
        if len(names) >= 3:
            moves, spacing = spec.distribute_moves([(initial[name]["box"], initial[name]["location"])
                                                    for name in names], axis, requested)
            planned = dict(zip(names, moves))
    except (KeyError, TypeError, ValueError, spec.HelperError):
        pass

    def measure(name, was, now):
        move = planned[name]
        expected = [a + b for a, b in zip(was["location"], move)]
        error = max(dist(now["location"], expected),
                    *(dist(row, [a + b for a, b in zip(old, move)])
                      for row, old in zip(now["box"], was["box"])))
        return error <= TOLERANCE, "%s steps, error %.5f m" % (spacing.lower(), error)

    return _each("even", parameters, before, after, measure)


def _reflect_point(matrix, point):
    return [sum(row[i] * point[i] for i in range(3)) + row[3] for row in matrix[:3]]


def _oriented_faces(faces, reverse=False):
    """Canonicalize the starting corner and face order while keeping oriented connectivity."""
    rings = []
    for face in faces:
        ring = tuple(reversed(face) if reverse else face)
        start = ring.index(min(ring))
        rings.append(ring[start:] + ring[:start])
    return sorted(rings)


def _matching_copy(source, copy, expected):
    determinant = source["determinant"]
    if (not isfinite(determinant) or determinant == 0 or
            not isfinite(copy["determinant"]) or copy["determinant"] <= 0 or
            source["uv_maps"] != copy["uv_maps"] or source["edges"] != copy["edges"] or
            source["keys"].keys() != copy["keys"].keys() or
            _oriented_faces(source["faces"], reverse=determinant > 0) != _oriented_faces(copy["faces"])):
        return False
    arrays = [(source["points"], copy["points"]), *((points, copy["keys"][key])
                                                   for key, points in source["keys"].items())]
    return bool(source["points"]) and all(len(original) == len(reflected) and all(
        dist(_reflect_point(expected, a), b) <= TOLERANCE for a, b in zip(original, reflected))
        for original, reflected in arrays)


def _assign_copy(name, seen, candidates, assigned):
    for copy in candidates[name]:
        if copy not in seen:
            seen.add(copy)
            if copy not in assigned or _assign_copy(assigned[copy], seen, candidates, assigned):
                assigned[copy] = name
                return True
    return False


def _copy_checks(parameters, before, after):
    names = list(dict.fromkeys(parameters.get("objects") or before.get("mirror_selection", ())))
    active = parameters.get("active") or before.get("mirror_active")
    centre = parameters.get("centre", "AUTO")
    if centre == "AUTO":
        centre = "ACTIVE" if active in names and len(names) > 1 else "WORLD"
    sources = [name for name in names if centre != "ACTIVE" or name != active]
    try:
        original, current = before["mirror_geometry"], after["mirror_geometry"]
        if centre == "ACTIVE":
            point, basis = original[active]["location"], original[active]["basis"]
        else:
            point, basis = (before["mirror_cursor"] if centre == "CURSOR" else (0, 0, 0)), None
        expected = spec.reflection(parameters.get("axis", "X"), point, basis)
        created = {row["name"]: row for row in after["created"]}
        old_objects, old_meshes = ({row.get(field) for row in original.values()} for field in ("identity", "mesh"))
        if not sources or len(sources) != len(created) or created.keys() & before["objects"].keys():
            return [_check("mirror", False, "expected one new object per source mesh")]
        for field, old_ids in (("identity", old_objects), ("mesh", old_meshes)):
            ids = [current[name][field] for name in created]
            if None in ids or old_ids.intersection(ids) or len(set(ids)) != len(ids):
                return [_check("mirror", False, "copies must own distinct new objects and mesh data")]

        checked = [*sources, active] if centre == "ACTIVE" else sources
        for name in checked:
            if (not _same_object(original.get(name), current.get(name)) or
                    before["objects"][name]["digest"] != after["objects"][name]["digest"] or
                    original[name].get("mesh") != current[name].get("mesh")):
                return [_check("mirror:" + name, False, "source or mirror center changed")]
        mesh_copies = [copy for copy in created if created[copy]["type"] == "MESH"]
        candidates = {name: [copy for copy in mesh_copies if _matching_copy(original[name], current[copy], expected)]
                      for name in sources}
    except (KeyError, TypeError, ValueError, IndexError, spec.HelperError):
        return [_check("mirror", False, "required snapshot measurements missing or invalid")]

    # Match indistinguishable sources one-to-one without using copy names as evidence of origin.
    assigned = {}
    return [_check("mirror:" + name, _assign_copy(name, set(), candidates, assigned),
                   "expected a distinct reflected mesh with matching winding")
            for name in sources]


def mirror_across_checks(parameters, before, after):
    """Verify the requested plane, and exactly one distinct reflected copy per source for COPY."""
    if parameters.get("method", "LIVE") == "COPY":
        return _copy_checks(parameters, before, after)
    names = _requested(parameters, before)
    active = parameters.get("active") or before.get("active")
    centre = parameters.get("centre", "AUTO")
    if centre == "AUTO":
        centre = "ACTIVE" if active in names and len(names) > 1 else "WORLD"
    axis = parameters.get("axis", "X")
    before_objects = before.get("objects", {})

    def measure(name, was, now):
        if centre == "ACTIVE":
            owner = after.get("objects", {}).get(active)
            if not _same_object(before_objects.get(active), owner):
                return False, "mirror center missing or identity changed"
            if name == active:
                return True, "mirror center is present"
        plane = before["mirror_plane"]
        existing = {mod["identity"] for mod in was["modifiers"]}
        added = [mod for mod in now["modifiers"] if mod["identity"] not in existing]
        return (len(added) == 1 and added[0]["type"] == "MIRROR" and added[0]["axis"] == axis and
                added[0]["plane"] == plane), "expected one new Mirror modifier on the requested plane"

    checks = _each("mirror", parameters, before, after, measure)
    if centre == "ACTIVE" and names == [active]:
        checks.append(_check("mirror", False, "no source mesh besides the mirror center"))
    return checks


def tidy_mesh_checks(parameters, before, after):
    """Require eligible defect counts, mesh identity and the original surface coverage."""
    if "tidy_geometry" in before:
        before = {"objects": before["tidy_geometry"], "selection": before["tidy_selection"]}
        after = {"objects": after.get("tidy_geometry", {})}
    distance = parameters.get("distance", spec.MERGE_DISTANCE)
    measured_distance = any(parameters.get(step, step in spec.TIDY_DEFAULTS) for step in ("merge", "degenerate"))
    tolerance = max(TOLERANCE, distance) if measured_distance else TOLERANCE

    def measure(name, was, now):
        was, now = was.get("mesh"), now.get("mesh")
        if not isinstance(was, dict) or not isinstance(now, dict):   # No mesh evidence (not a mesh, or not read):
            return False, "no mesh measured before and after"   # unproven, never a crash or a pass.
        if not _same_object(was, now):
            return False, "mesh identity missing or changed"
        problems = []
        for step, fact in TIDY_METRICS.items():
            if parameters.get(step, step in spec.TIDY_DEFAULTS):
                count = now.get(fact)
                if type(count) is not int or count != 0:
                    problems.append("%s: %s" % (fact.replace("_", " "), count if type(count) is int else "unknown"))
        if now["open_edges"] > was["open_edges"]:
            problems.append("open edges %d -> %d" % (was["open_edges"], now["open_edges"]))
        if any(was[key] and not now[key] for key in ("points", "faces")):
            problems.append("mesh geometry is missing")
        if measured_distance and now.get("distance", spec.MERGE_DISTANCE) != distance:
            problems.append("eligible defects measured at a different merge distance")
        original, current = was.get("surface"), now.get("surface")
        if original and current:
            if (parameters.get("merge", "merge" in spec.TIDY_DEFAULTS) and
                    not original[1] and not current[1] and was.get("edges") == now.get("edges") == 0):
                preserved = same_welded_points(original[0], current[0], distance)
            else:
                preserved = same_surface(original, current, tolerance)
        else:
            preserved = False
        if not preserved:
            problems.append("original surface coverage could not be verified")
        if not parameters.get("clear_custom_normals", True) and was.get("has_custom_normals") and not now.get("has_custom_normals"):
            problems.append("custom normals were cleared despite clear_custom_normals=False")
        return not problems, ", ".join(problems) or "%d to %d points, %d to %d faces" % (
            was["points"], now["points"], was["faces"], now["faces"])

    return _each("tidy", parameters, before, after, measure)


def moved_receipt(after):
    """The objects and where their boxes are now: names and numbers only."""
    return {"objects": {name: {"box": item["box"], "location": item["location"]}
                        for name, item in after.get("objects", {}).items()}}


def tidy_receipt(after):
    objects = after.get("tidy_geometry", after.get("objects", {}))
    return {"meshes": {name: {key: value for key, value in item["mesh"].items() if key != "surface"}
                       for name, item in objects.items() if item.get("mesh")}}


def mirror_receipt(after):
    return {"created": [item["name"] for item in after["created"]]}


def _op(kind, operator, parameters, mutates, checks, receipt, creates=None, levers=(), **evidence):
    declaration = dict(kind=kind, operator=operator, source="angelo", target=None, mode="OBJECT",
                       parameters=parameters, map={name: name for name in parameters["properties"]},
                       reads_only=False, creates=creates, mutates=mutates,
                       # The shared turn budget (wrapped_op_budget.TURN_BUDGET_S); the bound comes from
                       # bound_from_timings on Mac 1 and the Windows VM. These scene operations are not admitted.
                       input_bound=None, job_kind=None, checks=checks, receipt=receipt, guide="helpers", **evidence)
    if levers:
        declaration["levers"] = levers
    return declaration


WRAPPED_OPS = (
    _op("set_down", "angelo.set_down", SET_DOWN, {"object", "transforms", "mesh"}, set_down_checks, moved_receipt,
        levers=("objects",)),
    _op("line_up", "angelo.line_up", LINE_UP, {"object", "transforms"}, line_up_checks, moved_receipt),
    _op("distribute", "angelo.distribute", DISTRIBUTE, {"object", "transforms"}, distribute_checks, moved_receipt),
    _op("mirror_across", "angelo.mirror_across", MIRROR_ACROSS, {"object", "modifiers"}, mirror_across_checks,
        mirror_receipt, creates={"object"}, new_ids={"MESH"}, facts=mirror_facts),
    _op("tidy_mesh", "angelo.tidy_mesh", TIDY_MESH, {"mesh"}, tidy_mesh_checks, tidy_receipt, levers=("objects",),
        facts=tidy_facts),
)
