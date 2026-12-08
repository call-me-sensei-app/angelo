# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed checks for the build-accuracy tests (``oneshot_accuracy``): named things, their sizes, counts and places.

A request there names what it asks for ("a desk named 'Desk', 1.6 m long..."), so these kinds find things by the
names the request states and measure them. They test what a request states, no more and no less:

* a **thing** is an object whose name is the stated one or Blender's copy of it ('Chair', 'Chair.001'), with no
  ancestor of that name (a chair parented under another 'Chair' is a part of it, not another chair). With
  ``{"whole": ...}`` as the target, the prefix rule of ``scenario_checks.matches`` applies ('Fence' with its
  'Fence Post' parts);
* a thing's **bounds** are the world bounds of the evaluated geometry of the thing and everything parented under it
  (modifiers and instances included), except the subtrees of objects that match another thing the same request
  names (``others``): a lamp the agent parents under the desk is the lamp, not part of the desk;
* ``things``: how many such things there are;
* ``size``: each thing's extents: ``long`` / ``short`` (its two horizontal sides, larger and smaller, whichever axis
  each runs along), ``across`` (both horizontal sides, a round thing's diameter), ``height`` (along Z), or ``x`` /
  ``y`` / ``z``; with ``union`` the extents of all the things together; ``base_across`` reads the horizontal size
  of the geometry within ``band`` metres of the thing's bottom (a round base under a wider top);
* ``place``: each thing's ``bottom`` / ``top`` (Z), its ``centre`` in plan within ``radius``, or its distance in plan
  from ``from`` within ``distance``; with ``union``, of the things together;
* ``at``: positions in plan (and optionally a bottom height), each taken by its own thing, at its origin or at its
  bounds' centre (an asymmetric thing such as a street lamp stands where its object is);
* ``on``: each thing rests on one of the ``on`` things: its bottom at that thing's top and its plan centre within
  that thing's plan; ``inside`` instead admits a bottom anywhere from that thing's bottom to its top (a shrub in a
  planter);
* ``gap``: the plan distance between each thing's bounds and the nearest ``to`` thing's bounds;
* ``neighbours``: the things in a line (along ``axis`` or their wider spread): the plan gap between each neighbouring
  pair, or their centres' ``spacing``;
* ``rows``: the things stand in ``rows`` rows of ``per_row`` (their plan centres line up along one axis), with
  ``gap`` between neighbours within a row.

Ranges are ``[low, high]`` in metres. Read-only, like every check. Importable without Blender.
"""

import math

GEOMETRY = frozenset({"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME"})
MAX_BASE_VERTICES = 400000
ROW_TOLERANCE = 0.1   # Plan centres within this of each other across a row's axis share the row.


def _matches(name, target):
    import scenario_checks
    return scenario_checks.matches(name, target)


def things(scene, target):
    """The root objects a target names (see the module docstring), sorted by name."""
    found = [obj for obj in scene.objects if _matches(obj.name, target)]
    names = {obj.name for obj in found}

    def under_another(obj):
        parent = obj.parent
        while parent is not None:
            if parent.name in names:
                return True
            parent = parent.parent
        return False
    return sorted((obj for obj in found if not under_another(obj)), key=lambda obj: obj.name)


def _members(root, others):
    """Names of the root and everything parented under it, leaving out subtrees another named thing starts."""
    names, stack = set(), [root]
    while stack:
        obj = stack.pop()
        if obj is not root and any(_matches(obj.name, other) for other in others):
            continue
        names.add(obj.name)
        stack.extend(obj.children)
    return names


def _owner(instance):
    if instance.is_instance and instance.parent is not None:
        return instance.parent.original.name
    return instance.object.original.name


def bounds(depsgraph, roots, others=()):
    """Root name -> world ``(low, high)`` of its evaluated geometry (None when it shows none)."""
    from mathutils import Vector
    member_of = {}
    for root in roots:
        for name in _members(root, others):
            member_of.setdefault(name, root.name)
    result = {root.name: None for root in roots}
    for instance in depsgraph.object_instances:
        obj = instance.object
        root = member_of.get(_owner(instance))
        if root is None or obj.type not in GEOMETRY:
            continue
        low, high = result[root] or ([math.inf] * 3, [-math.inf] * 3)
        for corner in obj.bound_box:
            point = instance.matrix_world @ Vector(corner)
            for axis in range(3):
                low[axis], high[axis] = min(low[axis], point[axis]), max(high[axis], point[axis])
        result[root] = (low, high)
    return result


def _round(values, digits=3):
    return [round(float(value), digits) for value in values]


def _measured(bpy, scene, depsgraph, check, target_key="target"):
    """``(roots, {name: bounds})`` of a check's target; a union check gets one entry, ``"*"``, for all of them."""
    roots = things(scene, check[target_key])
    found = bounds(depsgraph, roots, check.get("others", ()))
    if check.get("union") and target_key == "target":
        boxes = [box for box in found.values() if box is not None]
        if not boxes:
            return roots, {}
        low = [min(box[0][axis] for box in boxes) for axis in range(3)]
        high = [max(box[1][axis] for box in boxes) for axis in range(3)]
        return roots, {"*": (low, high)}
    return roots, found


def extents(box):
    low, high = box
    x, y, z = (high[axis] - low[axis] for axis in range(3))
    return {"x": x, "y": y, "z": z, "height": z, "long": max(x, y), "short": min(x, y)}


def _inside(value, rule):
    return rule[0] <= value <= rule[1]


def _no_things(roots, found):
    if not roots:
        return {"reason": "no object with this name", "found": []}
    return {"reason": "the named object shows no geometry", "found": sorted(found)[:12]}


def _check_things(bpy, scene, depsgraph, check):
    roots = things(scene, check["target"])
    return _inside(len(roots), check["count"]), {"count": len(roots), "names": [obj.name for obj in roots][:16]}


def _base_across(depsgraph, root_names, bottom, band):
    """Horizontal extents of the evaluated vertices within ``band`` of ``bottom``; None when none are readable."""
    low, high, seen = [math.inf] * 2, [-math.inf] * 2, 0
    for instance in depsgraph.object_instances:
        obj = instance.object
        if obj.type != "MESH" or _owner(instance) not in root_names:
            continue
        matrix = instance.matrix_world
        for vertex in obj.data.vertices:
            seen += 1
            if seen > MAX_BASE_VERTICES:
                return None
            point = matrix @ vertex.co
            if point.z <= bottom + band:
                for axis in range(2):
                    low[axis], high[axis] = min(low[axis], point[axis]), max(high[axis], point[axis])
    return None if low[0] == math.inf else [high[0] - low[0], high[1] - low[1]]


def _check_size(bpy, scene, depsgraph, check):
    roots, found = _measured(bpy, scene, depsgraph, check)
    if not found or all(box is None for box in found.values()):
        return False, _no_things(roots, found)
    rules = {key: check[key] for key in ("long", "short", "height", "x", "y", "z") if key in check}
    measured, problems = {}, []
    for name, box in found.items():
        if box is None:
            problems.append("%s: no geometry" % name)
            continue
        sides = extents(box)
        measured[name] = {key: round(sides[key], 3) for key in ("long", "short", "height")}
        for key, rule in rules.items():
            if not _inside(sides[key], rule):
                problems.append("%s: %s %.3f" % (name, key, sides[key]))
        if "across" in check:
            for key in ("long", "short"):
                if not _inside(sides[key], check["across"]):
                    problems.append("%s: across %.3f" % (name, sides[key]))
        if "base_across" in check:
            root = next((obj for obj in roots if obj.name == name), None)
            members = _members(root, check.get("others", ())) if root is not None else {name}
            base = _base_across(depsgraph, members, box[0][2], check.get("band", 0.3))
            measured[name]["base"] = None if base is None else _round(base)
            if base is None or not all(_inside(side, check["base_across"]) for side in base):
                problems.append("%s: base %s" % (name, None if base is None else _round(base)))
    return not problems, {"measured": dict(list(measured.items())[:12]), "off": problems[:12]}


def _centre(box):
    return [(box[0][axis] + box[1][axis]) / 2 for axis in range(3)]


def _check_place(bpy, scene, depsgraph, check):
    roots, found = _measured(bpy, scene, depsgraph, check)
    if not found or all(box is None for box in found.values()):
        return False, _no_things(roots, found)
    measured, problems = {}, []
    for name, box in found.items():
        if box is None:
            problems.append("%s: no geometry" % name)
            continue
        centre = _centre(box)
        row = {"bottom": round(box[0][2], 3), "top": round(box[1][2], 3), "centre": _round(centre[:2])}
        for key, value in (("bottom", box[0][2]), ("top", box[1][2])):
            if key in check and not _inside(value, check[key]):
                problems.append("%s: %s %.3f" % (name, key, value))
        if "centre" in check and math.dist(centre[:2], check["centre"]) > check.get("radius", 0.05):
            problems.append("%s: centre %s" % (name, _round(centre[:2])))
        if "from" in check:
            row["distance"] = round(math.dist(centre[:2], check["from"]), 3)
            if not _inside(row["distance"], check["distance"]):
                problems.append("%s: distance %.3f" % (name, row["distance"]))
        measured[name] = row
    return not problems, {"measured": dict(list(measured.items())[:12]), "off": problems[:12]}


def _check_at(bpy, scene, depsgraph, check):
    """Each stated position is taken by a different thing (greedy, nearest first)."""
    roots, found = _measured(bpy, scene, depsgraph, check)
    radius, tolerance = check.get("radius", 0.1), check.get("tolerance", 0.02)
    candidates = []
    for obj in roots:
        box = found.get(obj.name)
        points = [list(obj.matrix_world.translation)[:2]] + ([_centre(box)[:2]] if box else [])
        for index, wanted in enumerate(check["points"]):
            distance = min(math.dist(point, wanted[:2]) for point in points)
            bottom_ok = len(wanted) < 3 or (box is not None and abs(box[0][2] - wanted[2]) <= tolerance)
            if distance <= radius and bottom_ok:
                candidates.append((distance, index, obj.name))
    taken, used = {}, set()
    for distance, index, name in sorted(candidates):
        if index not in taken and name not in used:
            taken[index] = name
            used.add(name)
    missing = [check["points"][index] for index in range(len(check["points"])) if index not in taken]
    placed = {obj.name: _round(list(obj.matrix_world.translation)) for obj in roots[:12]}
    return not missing, {"missing": missing, "taken": {str(k): v for k, v in sorted(taken.items())}, "objects": placed}


def _plan_gap(a, b):
    dx = max(0.0, b[0][0] - a[1][0], a[0][0] - b[1][0])
    dy = max(0.0, b[0][1] - a[1][1], a[0][1] - b[1][1])
    return math.hypot(dx, dy)


def _footprint_holds(box, point, margin=0.0):
    return all(box[0][axis] - margin <= point[axis] <= box[1][axis] + margin for axis in range(2))


def _check_on(bpy, scene, depsgraph, check):
    roots, found = _measured(bpy, scene, depsgraph, check)
    bases = [box for box in _measured(bpy, scene, depsgraph, dict(check, target=check["on"]), "target")[1].values()
             if box is not None]
    if not found or all(box is None for box in found.values()):
        return False, _no_things(roots, found)
    if not bases:
        return False, {"reason": "nothing to rest on: no object with the supporting name shows geometry"}
    tolerance, problems, measured = check.get("tolerance", 0.02), [], {}
    for name, box in found.items():
        if box is None:
            problems.append("%s: no geometry" % name)
            continue
        centre = _centre(box)
        ok = False
        for base in bases:
            level = (base[0][2] - tolerance <= box[0][2] <= base[1][2] + tolerance if check.get("inside")
                     else abs(box[0][2] - base[1][2]) <= tolerance)
            if level and _footprint_holds(base, centre):
                ok = True
                break
        measured[name] = {"bottom": round(box[0][2], 3), "centre": _round(centre[:2])}
        if not ok:
            problems.append(name)
    tops = [round(base[1][2], 3) for base in bases[:6]]
    return not problems, {"measured": dict(list(measured.items())[:12]), "support_tops": tops, "off": problems[:12]}


def _check_gap(bpy, scene, depsgraph, check):
    roots, found = _measured(bpy, scene, depsgraph, check)
    others = [box for box in _measured(bpy, scene, depsgraph, dict(check, target=check["to"]), "target")[1].values()
              if box is not None]
    if not found or all(box is None for box in found.values()) or not others:
        return False, _no_things(roots, found) if not others else {"reason": "nothing to measure the gap to"}
    gaps, problems = {}, []
    for name, box in found.items():
        if box is None:
            problems.append("%s: no geometry" % name)
            continue
        gaps[name] = round(min(_plan_gap(box, other) for other in others), 3)
        if not _inside(gaps[name], check["gap"]):
            problems.append(name)
    return not problems, {"gaps": dict(list(gaps.items())[:12]), "off": problems[:12]}


def _line_axis(boxes, axis):
    if axis is not None:
        return "xy".index(axis.lower())
    centres = [_centre(box) for box in boxes]
    spread = [max(c[a] for c in centres) - min(c[a] for c in centres) for a in range(2)]
    return 0 if spread[0] >= spread[1] else 1


def _neighbour_problems(boxes, axis, check):
    ordered = sorted(boxes, key=lambda box: _centre(box)[axis])
    values, problems = [], []
    for a, b in zip(ordered, ordered[1:]):
        if "spacing" in check:
            value = math.dist(_centre(a)[:2], _centre(b)[:2])
        else:
            value = _plan_gap(a, b)
        values.append(round(value, 3))
        if not _inside(value, check["spacing"] if "spacing" in check else check["gap"]):
            problems.append(round(value, 3))
    return values, problems


def _check_neighbours(bpy, scene, depsgraph, check):
    roots, found = _measured(bpy, scene, depsgraph, check)
    boxes = [box for box in found.values() if box is not None]
    if len(boxes) < 2:
        return False, dict(_no_things(roots, found), reason="fewer than two things to space")
    axis = _line_axis(boxes, check.get("axis"))
    values, problems = _neighbour_problems(boxes, axis, check)
    return not problems, {"axis": "xy"[axis], "between_neighbours": values, "off": problems}


def _check_rows(bpy, scene, depsgraph, check):
    roots, found = _measured(bpy, scene, depsgraph, check)
    boxes = [box for box in found.values() if box is not None]
    tried = []
    for across in (0, 1):
        groups = []
        for box in sorted(boxes, key=lambda box: _centre(box)[across]):
            if groups and abs(_centre(box)[across] - _centre(groups[-1][-1])[across]) <= ROW_TOLERANCE:
                groups[-1].append(box)
            else:
                groups.append([box])
        sizes = [len(group) for group in groups]
        along = 1 - across
        gaps, problems = [], []
        for group in groups:
            values, off = _neighbour_problems(group, along, check) if "gap" in check else ([], [])
            gaps.append(values)
            problems += off
        ok = len(groups) == check["rows"] and all(size == check["per_row"] for size in sizes) and not problems
        tried.append({"rows_across": "xy"[across], "row_sizes": sizes, "gaps": gaps[:4]})
        if ok:
            return True, tried[-1]
    return False, {"tried": tried, "count": len(boxes)}


CHECKS = {"things": _check_things, "size": _check_size, "place": _check_place, "at": _check_at, "on": _check_on,
          "gap": _check_gap, "neighbours": _check_neighbours, "rows": _check_rows}
