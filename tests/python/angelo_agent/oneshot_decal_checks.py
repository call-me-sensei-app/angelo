# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed checks for the decal one-shot tests: what lies on a surface, however it was made.

``overlays`` finds the **overlays** on a host: separate mesh objects whose every evaluated vertex lies within ``gap``
metres (or a tenth of the overlay's own longer side, if more) outside the host's surface (nearest point, along that face's outward normal), never inside it by more than a
quarter of that. A sticker modelled as a plane just off a face, a projected decal, a shrink-wrapped patch: each counts
the same, so the check names no product's tool. It then keeps the overlays that match:

* ``look``: ``colour`` (an image texture read as colour), ``relief`` (a Normal Map or Bump node with its input
  linked) or ``any``;
* ``elongated``: the overlay's longer side at least this many times its shorter one (a line, not a patch);
* ``facing``: [direction, degrees]: its area-weighted normal within that many degrees of the direction;
* ``height``: [low, high]: its centre's height; ``max_size``: its longer side at most this;
* ``spread_deg``: the matching overlays' bearings round the host's vertical axis cover at least this angle (a ring);

and passes when ``count`` = [low, high] of them are found. The host is ``host``: a ``{"name": ...}`` target, or
``{"near": [x, y, z]}``: the mesh object (not an overlay) whose bounds contain that point, the largest if several.
``host_unchanged`` compares the host's own mesh with stated counts; ``host_size`` measures it. Read-only, like
every check. Importable without Blender.
"""

import math

GAP = 0.02
INSIDE = 0.25   # Of the gap: how far inside the host an overlay vertex may sit (a projected patch over a crease).


def _world_vertices(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix = evaluated.matrix_world
        points = [matrix @ vertex.co for vertex in mesh.vertices]
        normal_matrix = matrix.to_3x3().inverted_safe().transposed()
        facing, area = None, 0.0
        for polygon in mesh.polygons:
            weighted = (normal_matrix @ polygon.normal).normalized() * polygon.area
            facing = weighted if facing is None else facing + weighted
            area += polygon.area
        return points, facing, area
    finally:
        evaluated.to_mesh_clear()


def _bounds(points):
    return ([min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)])


def _host(scene, depsgraph, target):
    import scenario_checks
    if "near" in target:
        point = target["near"]
        best, best_volume = None, -1.0
        for obj in scene.objects:
            if obj.type != "MESH":
                continue
            points, _, _ = _world_vertices(obj, depsgraph)
            if not points:
                continue
            low, high = _bounds(points)
            if all(low[i] - 1e-6 <= point[i] <= high[i] + 1e-6 for i in range(3)):
                volume = (high[0] - low[0]) * (high[1] - low[1]) * (high[2] - low[2])
                if volume > best_volume:
                    best, best_volume = obj, volume
        return best
    found = [obj for obj in scenario_checks.scene_objects(scene, target) if obj.type == "MESH"]
    return found[0] if found else None


def _tree(host, depsgraph):
    from mathutils.bvhtree import BVHTree
    evaluated = host.evaluated_get(depsgraph)
    return BVHTree.FromObject(evaluated, depsgraph)


def _looks(obj):
    """{"colour", "relief"}: what the object's materials draw, read from their node trees."""
    looks = set()
    for slot in obj.material_slots:
        material = slot.material
        tree = material.node_tree if material is not None and material.use_nodes else None
        if tree is None:
            continue
        for node in tree.nodes:
            if node.bl_idname == "ShaderNodeTexImage" and node.image is not None \
                    and node.image.colorspace_settings.name != "Non-Color" and node.outputs["Color"].is_linked:
                looks.add("colour")
            if node.bl_idname in {"ShaderNodeNormalMap", "ShaderNodeBump"} and \
                    any(socket.is_linked for socket in node.inputs if socket.name in {"Color", "Height"}) and \
                    node.outputs[0].is_linked:
                looks.add("relief")
    return looks


def overlays_on(scene, depsgraph, host, gap=GAP):
    """Every overlay on ``host``: {name, centre, size, facing, looks}. An overlay's own allowance is ``gap`` or a
    tenth of its longer side, whichever is more: a flat sign on a curved tank stands off by the curve's sagitta at
    its edges and still lies on the tank to anyone looking."""
    tree = _tree(host, depsgraph)   # In the host's own space (BVHTree.FromObject).
    to_host = host.matrix_world.inverted_safe()
    to_world, normal_to_world = host.matrix_world, host.matrix_world.to_3x3().inverted_safe().transposed()
    found = []
    for obj in scene.objects:
        if obj is host or obj.type != "MESH" or obj.hide_get() or obj.hide_render:
            continue
        points, facing, area = _world_vertices(obj, depsgraph)
        if not points or area <= 0.0:
            continue
        low, high = _bounds(points)
        sides = sorted(high[i] - low[i] for i in range(3))
        allowance = max(gap, 0.1 * sides[2])
        lying = True
        for point in points:
            location, normal, _index, _distance = tree.find_nearest(to_host @ point)
            if location is None:
                lying = False
                break
            location, normal = to_world @ location, (normal_to_world @ normal).normalized()
            if (point - location).dot(normal) < -allowance * INSIDE or (point - location).length > allowance:
                lying = False
                break
        if not lying:
            continue
        found.append({"name": obj.name, "centre": [(low[i] + high[i]) / 2 for i in range(3)],
                      "size": [round(value, 4) for value in sides[1:]], "looks": sorted(_looks(obj)),
                      "facing": list(facing.normalized()) if facing is not None and facing.length > 1e-12 else None})
    return found


def _matches(overlay, check):
    look = check.get("look", "any")
    if look != "any" and look not in overlay["looks"]:
        return False
    shorter, longer = overlay["size"]
    if check.get("elongated") and longer < check["elongated"] * max(shorter, 1e-6):
        return False
    if "facing" in check:
        direction, degrees = check["facing"]
        length = math.sqrt(sum(value * value for value in direction))
        if overlay["facing"] is None:
            return False
        cosine = sum(a * b for a, b in zip(overlay["facing"], direction)) / length
        if cosine < math.cos(math.radians(degrees)):
            return False
    if "height" in check and not check["height"][0] <= overlay["centre"][2] <= check["height"][1]:
        return False
    if "max_size" in check and overlay["size"][1] > check["max_size"]:
        return False
    return True


def _spread(overlays, centre):
    """The smallest angle round the vertical axis through ``centre`` that holds every overlay's bearing."""
    bearings = sorted(math.degrees(math.atan2(o["centre"][1] - centre[1], o["centre"][0] - centre[0])) % 360
                      for o in overlays)
    if len(bearings) < 2:
        return 0.0
    gaps = [b - a for a, b in zip(bearings, bearings[1:])] + [bearings[0] + 360 - bearings[-1]]
    return 360.0 - max(gaps)


def _check_overlays(bpy, scene, depsgraph, check):
    host = _host(scene, depsgraph, check["host"])
    if host is None:
        return False, {"host": None}
    found = overlays_on(scene, depsgraph, host, check.get("gap", GAP))
    matching = [overlay for overlay in found if _matches(overlay, check)]
    low, high = check["count"]
    passed = low <= len(matching) <= high
    details = {"host": host.name, "overlays": len(found), "matching": len(matching),
               "found": [{key: overlay[key] for key in ("name", "looks", "size")} for overlay in found[:12]]}
    if "spread_deg" in check:
        points, _, _ = _world_vertices(host, depsgraph)
        low_b, high_b = _bounds(points)
        spread = _spread(matching, [(low_b[i] + high_b[i]) / 2 for i in range(3)])
        details["spread_deg"] = round(spread, 1)
        passed = passed and spread >= check["spread_deg"]
    return passed, details


def _check_host_unchanged(bpy, scene, depsgraph, check):
    """The host's own mesh: its vertex count, UV maps and modifiers as stated (decals never edit the surface)."""
    host = _host(scene, depsgraph, check["host"])
    if host is None:
        return False, {"host": None}
    facts = {"vertices": len(host.data.vertices), "uv_maps": len(host.data.uv_layers), "modifiers": len(host.modifiers)}
    wanted = {key: check[key] for key in ("vertices", "uv_maps", "modifiers") if key in check}
    return all(facts[key] == value for key, value in wanted.items()), facts


def _check_host_size(bpy, scene, depsgraph, check):
    """The host's evaluated size (sorted horizontally, then its height) and the height of its bottom."""
    host = _host(scene, depsgraph, check["host"])
    if host is None:
        return False, {"host": None}
    points, _, _ = _world_vertices(host, depsgraph)
    low, high = _bounds(points)
    across = sorted([high[0] - low[0], high[1] - low[1]])
    size = across + [high[2] - low[2]]
    tolerance = check.get("tolerance", 0.05)
    wanted = sorted(check["size"][:2]) + [check["size"][2]]
    passed = all(abs(a - b) <= tolerance * max(b, 1.0) for a, b in zip(size, wanted))
    if "bottom" in check:
        passed = passed and abs(low[2] - check["bottom"]) <= tolerance
    return passed, {"host": host.name, "size": [round(value, 3) for value in size], "bottom": round(low[2], 3)}


CHECKS = {"overlays": _check_overlays, "host_unchanged": _check_host_unchanged, "host_size": _check_host_size}
