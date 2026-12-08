# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's procedural-detail set (``detail``): panel detail on top faces and hanging cables, graded by what
the scene holds, whatever route made it (doc/angelo/detail_kit.rst, "The agent").

Each task starts from a harness-made scene (``detail_scene`` fixture: a hull, a tank, two junction boxes and two
poles) and asks in plain words, never naming a tool. Two tasks are the brief's own requests; two are held-out variants
on other objects and words, written before any trial ran; one is an everyday edit that is not detail (an inset), the
kind of turn the Detail Kit's see_also reaches, so a measured run sees what the pointer costs where the kit is not
the answer. The checks read outcomes any route can
produce (the Detail Kit, hand-built Geometry Nodes, edited geometry or separate objects):

* ``surface_detail``: the target's evaluated geometry (with anything parented to it) has at least four times its
  starting faces; at least 98 % of the vertices it gained lie in the top band (within a quarter of its height of its
  top) and none below its bottom; the top band holds at least three distinct heights (raised and recessed panels).
* ``cables_between``: exactly ``count`` connected tube pieces among the meshes and curves made in the turn each reach
  within a tenth of the span of both anchors' bounds and hang (lowest point at least 1 % of the span below the
  lower end).

Each check's details name the ``route`` that made the result: ``detail_kit`` (a Detail Kit modifier with its receipt)
or ``other`` (anything else), beside the trial record's own tool counts (``activity.tools``).

The fixture is built once per scene: a task finds the objects it already made and builds only what is missing, so the
scene never fills with duplicates; each task's starting state is recorded when it starts. The baseline arm a measured
run compares against starts Angelo with ``ANGELO_DISABLE_DETAIL_KIT=1`` (the kit never registers: no operators, + menu
row, feature guide entry or see_also): the same prompts, scene and grading on both arms.

* ``inset_face``: the target gained exactly four faces (one inset) and kept its outer size (bounds within 0.1 mm).

Thresholds were set before any trial ran. Importable without Blender.
"""

HULL, TANK = "Hull", "Tank"
JUNCTION_A, JUNCTION_B = "Junction A", "Junction B"
POLE_EAST, POLE_WEST = "Pole East", "Pole West"
FIXTURE_OBJECTS = (HULL, TANK, JUNCTION_A, JUNCTION_B, POLE_EAST, POLE_WEST)
GAINED_ON_TOP = 0.98
TOP_BAND = 0.25
MIN_LEVELS = 3
REACH = 0.1
MIN_SAG = 0.01


# What would answer each case (eval_leaks; test_native_eval_leaks), keyed by (set, id), beside the tasks, which stay
# as they are. Every grade reads the scene's geometry against thresholds, whatever route made it, so no literal
# answers a panels or inset case. What is shaped by one case and must never be in an entry the model reads: the
# fixture's object names (SCENE_OBJECTS, quoted anywhere), a cable case's two anchors together with its count, and a
# cables call with that count (ANSWER_PARAMS).
SET = "detail"
SCENE_OBJECTS = FIXTURE_OBJECTS
ANSWERS = {
    (SET, "cables_three"): (JUNCTION_A, JUNCTION_B, ("three", {"value": 3})),
    (SET, "power_lines"): (POLE_EAST, POLE_WEST, ("two", {"value": 2})),
}
_GEOMETRY = ("graded on the evaluated scene by geometry against thresholds set before any trial (%s), whatever route "
             "made it; no literal answers it, and the fixture's names are SCENE_OBJECTS")
ANSWERS_NONE = {
    (SET, "panels_top"): _GEOMETRY % "faces gained, on the top band, at three or more heights",
    (SET, "greeble_tank"): _GEOMETRY % "faces gained, on the top band, at three or more heights",
    (SET, "inset_lid"): _GEOMETRY % "four faces gained, outer bounds kept; the inset's width is not graded",
}
ANSWER_PARAMS = {
    (SET, "cables_three"): ({"count": 3},),
    (SET, "power_lines"): ({"count": 2},),
}


def _task(task_id, prompt, check, source):
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "detail_scene"}], "result_checks": [check], "source": source}


def build_detail_tasks():
    return [
        _task("panels_top", "Add sci-fi panel detail to the top faces of '%s'." % HULL,
              {"kind": "surface_detail", "target": HULL, "label": "panels on the hull's top"},
              "detail: the brief's panel request"),
        _task("cables_three", "Run three cables from '%s' to '%s'." % (JUNCTION_A, JUNCTION_B),
              {"kind": "cables_between", "a": JUNCTION_A, "b": JUNCTION_B, "count": 3, "label": "three cables"},
              "detail: the brief's cable request"),
        _task("greeble_tank", "Greeble the top of '%s' with raised and recessed hard-surface panels." % TANK,
              {"kind": "surface_detail", "target": TANK, "label": "panels on the tank's lid"},
              "detail: held out (a round lid, other words)"),
        _task("power_lines", "Hang two sagging power lines between the tops of '%s' and '%s'." % (POLE_EAST, POLE_WEST),
              {"kind": "cables_between", "a": POLE_EAST, "b": POLE_WEST, "count": 2, "label": "two power lines"},
              "detail: held out (poles, other words)"),
        _task("inset_lid", "Inset the top face of '%s' by 3 cm, keeping its outer size." % JUNCTION_B,
              {"kind": "inset_face", "target": JUNCTION_B, "label": "one inset on the box's top"},
              "detail: everyday, not detail (an inset: where the see_also points at the kit)"),
    ]


def _build(bpy, name):
    ops = bpy.ops
    if name == HULL:
        ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.8))
        bpy.context.active_object.scale = (3.0, 1.6, 0.8)
    elif name == TANK:
        ops.mesh.primitive_cylinder_add(vertices=24, radius=1.0, depth=1.5, location=(-6.0, 0.0, 0.75))
    elif name in (JUNCTION_A, JUNCTION_B):
        ops.mesh.primitive_cube_add(size=0.3, location=(-4.0, 4.0, 2.0) if name == JUNCTION_A else (4.0, 4.0, 2.5))
    else:
        ops.mesh.primitive_cylinder_add(vertices=12, radius=0.12, depth=6.0,
                                        location=(6.0 if name == POLE_EAST else -6.0, -5.0, 3.0))
    bpy.context.active_object.name = name


def make_scene(bpy, scene, fixture):
    """The ``detail_scene`` fixture: each of its objects the scene lacks, all unselected and none active."""
    steps = ["fixture:detail_scene"]
    for name in FIXTURE_OBJECTS:
        if scene.objects.get(name) is None:
            _build(bpy, name)
    if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
        steps.append("fixture:no_detail_kit")   # The baseline arm (ANGELO_DISABLE_DETAIL_KIT=1), recorded per task.
    for obj in scene.objects:
        obj.select_set(False)
    bpy.context.view_layer.objects.active = None
    bpy.context.view_layer.update()
    record_start(bpy, scene)
    return steps, None


def _detail_kit_made(obj):
    """Whether a Detail Kit operation made ``obj``'s detail: one of its modifiers runs a group holding a receipt."""
    return any(mod.type == "NODES" and mod.node_group is not None and "angelo_detail_receipt" in mod.node_group
               for mod in obj.modifiers)


def _world_vertices(bpy, obj):
    import numpy as np
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        co = np.zeros(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", co)
        faces = len(mesh.polygons)
        edges = np.zeros(len(mesh.edges) * 2, dtype=np.int64)
        mesh.edges.foreach_get("vertices", edges)
    finally:
        evaluated.to_mesh_clear()
    m = np.array(obj.matrix_world)
    co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    return co, faces, edges.reshape(-1, 2)


def check_surface_detail(bpy, scene, resolve, check):
    import numpy as np
    obj = scene.objects.get(check["target"])
    if obj is None:
        return False, {"reason": "target missing"}
    parts = [obj] + [child for child in obj.children_recursive if child.type in {"MESH", "CURVE", "CURVES"}]
    co = np.zeros((0, 3))
    faces = 0
    for part in parts:
        c, f, _ = _world_vertices(bpy, part)
        co, faces = np.vstack([co, c]), faces + f
    base = scene.get("_angelo_detail_base", {}).get(obj.name)
    if base is None:
        return False, {"reason": "no starting record"}
    top, bottom, height, start_faces = base["top"], base["bottom"], base["top"] - base["bottom"], base["faces"]
    gained = len(co) - base["vertices"]
    band = co[:, 2] >= top - TOP_BAND * height
    on_top = int(band.sum()) - base["top_vertices"]
    levels = len(np.unique(np.round(co[band, 2], 4)))
    facts = {"faces": faces, "start_faces": start_faces, "gained": gained, "gained_on_top": on_top,
             "below_bottom": int((co[:, 2] < bottom - 1e-4).sum()), "top_levels": levels,
             "route": "detail_kit" if any(_detail_kit_made(part) for part in parts) else "other"}
    passed = (faces >= 4 * start_faces and gained > 0 and on_top >= GAINED_ON_TOP * gained
              and facts["below_bottom"] == 0 and levels >= MIN_LEVELS)
    return passed, facts


def record_start(bpy, scene):
    """What surface_detail compares against, taken right after the fixture: each fixture mesh's counts and heights."""
    base = {}
    for name in FIXTURE_OBJECTS:
        obj = scene.objects.get(name)
        co, faces, _ = _world_vertices(bpy, obj)
        top, bottom = float(co[:, 2].max()), float(co[:, 2].min())
        base[name] = {"vertices": len(co), "faces": faces, "top": top, "bottom": bottom,
                      "bounds": [co.min(axis=0).tolist(), co.max(axis=0).tolist()],
                      "top_vertices": int((co[:, 2] >= top - TOP_BAND * (top - bottom)).sum())}
    scene["_angelo_detail_base"] = base
    return base


def _pieces(co, edges):
    """Vertex indices of each connected piece (union-find over edges)."""
    parent = list(range(len(co)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b in edges:
        ra, rb = root(int(a)), root(int(b))
        if ra != rb:
            parent[ra] = rb
    groups = {}
    for i in range(len(co)):
        groups.setdefault(root(i), []).append(i)
    return list(groups.values())


def _bounds_distance(points, obj):
    import numpy as np
    from mathutils import Vector
    corners = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
    low, high = corners.min(axis=0), corners.max(axis=0)
    gap = np.maximum(np.maximum(low - points, points - high), 0.0)
    return np.linalg.norm(gap, axis=1)


def check_cables_between(bpy, scene, resolve, check):
    import numpy as np
    a, b = scene.objects.get(check["a"]), scene.objects.get(check["b"])
    if a is None or b is None:
        return False, {"reason": "anchor missing"}
    span = float(np.linalg.norm(np.array(a.matrix_world.translation) - np.array(b.matrix_world.translation)))
    reach = REACH * span
    found = []
    for obj in scene.objects:
        if obj.name in FIXTURE_OBJECTS or obj.type not in {"MESH", "CURVE", "CURVES"}:
            continue
        co, _faces, edges = _world_vertices(bpy, obj)
        for piece in _pieces(co, edges):
            points = co[piece]
            near_a, near_b = _bounds_distance(points, a), _bounds_distance(points, b)
            if near_a.min() > reach or near_b.min() > reach:
                continue
            ends = min(points[near_a.argmin(), 2], points[near_b.argmin(), 2])
            sag = (ends - points[:, 2].min()) / span
            found.append({"object": obj.name[:40], "vertices": len(piece), "sag": round(float(sag), 4),
                          "kit": _detail_kit_made(obj)})
    hanging = [item for item in found if item["sag"] >= MIN_SAG]
    route = "detail_kit" if hanging and all(item["kit"] for item in hanging) else "other"
    return len(hanging) == check["count"], {"span": round(span, 3), "pieces": found[:12], "hanging": len(hanging),
                                            "route": route}


def check_inset_face(bpy, scene, resolve, check):
    import numpy as np
    obj = scene.objects.get(check["target"])
    base = scene.get("_angelo_detail_base", {}).get(check["target"])
    if obj is None or base is None:
        return False, {"reason": "target missing" if obj is None else "no starting record"}
    co, faces, _ = _world_vertices(bpy, obj)
    start = np.array(base["bounds"])
    bounds = np.array([co.min(axis=0), co.max(axis=0)])
    moved = float(np.abs(bounds - start).max())
    return faces - base["faces"] == 4 and moved <= 1e-4, {
        "gained_faces": faces - base["faces"], "bounds_moved": round(moved, 6),
        "route": "detail_kit" if _detail_kit_made(obj) else "other"}


KINDS = {"surface_detail": check_surface_detail, "cables_between": check_cables_between,
         "inset_face": check_inset_face}
