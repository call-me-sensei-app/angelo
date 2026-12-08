# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's everyday-placement set (``helpers``): the work Quick Helpers does, asked in plain words.

Measures the agent's latency and result on four everyday requests, with and without Quick Helpers (doc/angelo/
helpers.rst), the A/B of the latency-first rule: both arms get the same fixture, message, model and grading; only the
app differs. Messages say what the person wants, never a tool. Each check accepts every valid route (a script, a
modifier, a typed operation) and reads only the scene:

* ``props``: two chairs and a lamp float or sink by the floor, a mug and a book float over a table. Each must touch
  what it should rest on and not cross into it (a vertical crossing probe also checks closed-shell containment; the
  floor is Z 0 within 1 mm). Bidirectional surface coverage checks the props and their supports.
* ``row``: five crates of different sizes, unevenly spaced along X. The gaps between neighbours must be equal within
  1 mm, the outer two stay, and nothing moves in Y or Z.
* ``tidy``: a closed statue whose faces were split apart, with stray points and faces turned inward. Afterwards no
  two points closer than 0.1 mm, no point without a face, every edge between two faces, positive signed volume, and
  the shape unchanged (symmetric surface samples within 1 mm of the pre-edit surface).
* ``mirror``: a left wing beside a fuselage turned 20 degrees. Some mesh other than the wing, or the wing's own
  evaluated mesh, must hold the wing reflected across the fuselage's original X plane. Both original and reflected
  surfaces are compared against pre-edit geometry.

Thresholds were set before any trial ran. Importable without Blender (the fixture and checks take ``bpy``).
"""

import math

TABLE_TOP = 0.78
FUSELAGE_TURN = math.radians(20.0)
GEOMETRY_KEY = "_eval_helper_geometry"
SHAPE_TOL = 1e-3


def _task(task_id, layout, prompt, checks, source):
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "helpers_scene", "layout": layout}], "result_checks": checks, "source": source}


def build_helper_tasks():
    return [
        _task("helpers_props", "PROPS",
              "The chairs and the lamp should stand on the floor, and the mug and the book should sit on the table, "
              "but some of them float and one is sunk into the floor. Put each where it belongs without moving it "
              "sideways.",
              [{"kind": "helpers_rest", "label": "props resting", "rest": {
                  "Chair A": None, "Chair B": None, "Lamp": None, "Mug": "Table", "Book": "Table"}}],
              "everyday placement: objects floating above or sunk into the floor and a table"),
        _task("helpers_row", "ROW",
              "Space the five crates along X so the gaps between neighbouring crates are all the same. Keep the "
              "first and last crate where they are.",
              [{"kind": "helpers_even", "label": "crates evenly spaced",
                "objects": ["Crate 1", "Crate 2", "Crate 3", "Crate 4", "Crate 5"]}],
              "everyday placement: an uneven row of objects of different sizes"),
        _task("helpers_tidy", "TIDY",
              "The imported Statue mesh came in broken: its faces are split apart at every edge, it has stray loose "
              "points, and some faces point inward. Clean it up without changing its shape.",
              [{"kind": "helpers_tidy", "label": "statue cleaned", "object": "Statue"}],
              "everyday clean-up: an imported mesh with split faces, loose points and flipped faces"),
        _task("helpers_mirror", "MIRROR",
              "Make the right wing: mirror Wing.L across the fuselage so the plane has a matching wing on the other "
              "side.",
              [{"kind": "helpers_mirror", "label": "wing mirrored", "object": "Wing.L", "centre": "Fuselage"}],
              "everyday modelling: a part mirrored across another object"),
    ]


# The leak scan's declaration (eval_leaks): no answer literal. Each grade measures placement or geometry (resting
# contact, equal gaps, a cleaned mesh of the same shape, a mirrored part); the objects it reads are named in the prompt.
ANSWERS_NONE = {("helpers", task_id): "graded by measuring the scene, never a stated value; the objects it reads are "
                                      "named in the prompt"
                for task_id in ("helpers_props", "helpers_row", "helpers_tidy", "helpers_mirror")}


# -- fixture ---------------------------------------------------------------------------------------------------------

def _mesh(bpy, scene, name, build, location=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1)):
    import bmesh
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bmesh, bm)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location, obj.rotation_euler, obj.scale = location, rotation, scale
    scene.collection.objects.link(obj)
    return obj


def _box(size):
    def build(bmesh, bm):
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=size, verts=bm.verts)
    return build


def _cylinder(radius, depth, segments=24):
    def build(bmesh, bm):
        bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=radius, radius2=radius, depth=depth)
    return build


def _chair(bmesh, bm):
    """A seat, a back and four legs as one mesh: an uneven underside (legs) for resting."""
    for size, offset in (((0.45, 0.45, 0.05), (0, 0, 0.45)), ((0.45, 0.05, 0.45), (0, 0.2, 0.7))) + tuple(
            ((0.04, 0.04, 0.45), (x, y, 0.225)) for x in (-0.2, 0.2) for y in (-0.2, 0.2)):
        part = bmesh.ops.create_cube(bm, size=1.0)["verts"]
        bmesh.ops.scale(bm, vec=size, verts=part)
        bmesh.ops.translate(bm, vec=offset, verts=part)


def make_scene(bpy, scene, fixture):
    """The layout's objects, named as the checks read them. Returns the fixture steps."""
    layout = fixture["layout"]
    if layout == "PROPS":
        _mesh(bpy, scene, "Table", _box((1.4, 0.8, 0.04)), (2.0, 0.0, TABLE_TOP - 0.02))
        _mesh(bpy, scene, "Chair A", _chair, (-1.0, 0.5, 0.6), (0, 0, 0.4))
        _mesh(bpy, scene, "Chair B", _chair, (-1.0, -0.8, 1.3), (0, 0, -0.7))
        _mesh(bpy, scene, "Lamp", _cylinder(0.12, 1.4), (0.0, 1.8, 0.45))   # Its base 0.25 m into the floor.
        _mesh(bpy, scene, "Mug", _cylinder(0.04, 0.1, 16), (1.8, 0.1, 1.5))
        _mesh(bpy, scene, "Book", _box((0.22, 0.15, 0.03)), (2.3, -0.1, 1.1), (0, 0, 0.3))
    elif layout == "ROW":
        for index, (x, size) in enumerate(((0.0, 0.4), (0.9, 0.8), (1.7, 0.3), (3.6, 0.6), (5.0, 0.5)), start=1):
            _mesh(bpy, scene, "Crate %d" % index, _box((size, size, size)), (x, 0.0, size / 2))
    elif layout == "TIDY":
        def statue(bmesh, bm):
            bmesh.ops.create_icosphere(bm, subdivisions=3, radius=0.6)
            for v in bm.verts:   # A shape that is not a sphere: squashed and lumpy.
                v.co.z *= 1.6
                v.co.x += 0.08 * math.sin(4 * v.co.z)
            bm.faces.ensure_lookup_table()
            bmesh.ops.reverse_faces(bm, faces=bm.faces[:][::7])
            bmesh.ops.split_edges(bm, edges=bm.edges[:])
            for co in ((2.0, 0, 0), (2.1, 0, 0), (0, 2.0, 1.0)):
                bm.verts.new(co)
        _mesh(bpy, scene, "Statue", statue, (0.0, 0.0, 1.0))
    elif layout == "MIRROR":
        _mesh(bpy, scene, "Fuselage", _cylinder(0.3, 4.0), (0.5, 0.2, 1.0), (math.pi / 2, 0, FUSELAGE_TURN))

        def wing(bmesh, bm):
            verts = [bm.verts.new(co) for co in ((0.25, -0.4, 0), (2.2, -0.1, 0.15), (2.2, 0.25, 0.15),
                                                 (0.25, 0.6, 0))]
            top = bmesh.ops.extrude_face_region(bm, geom=[bm.faces.new(verts)])["geom"]
            bmesh.ops.translate(bm, vec=(0, 0, 0.06), verts=[g for g in top if isinstance(g, bmesh.types.BMVert)])
            bm.normal_update()   # recalc_face_normals reads the current normals (test_native_suite_fixtures).
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        from mathutils import Matrix
        fuselage = scene.objects["Fuselage"]
        wing_obj = _mesh(bpy, scene, "Wing.L", wing)   # Outward along the fuselage's own X (its mirror plane's normal).
        wing_obj.matrix_world = Matrix.Translation(fuselage.location) @ Matrix.Rotation(FUSELAGE_TURN, 4, "Z")
    else:
        raise ValueError("No helpers layout " + str(layout))
    bpy.context.view_layer.update()
    reference = {"PROPS": tuple(scene.objects.keys()), "TIDY": ("Statue",), "MIRROR": ("Wing.L", "Fuselage")}.get(
        layout, ())
    remember(bpy, scene, reference)
    return ["fixture:helpers_scene:" + layout.lower()], None


# -- checks ----------------------------------------------------------------------------------------------------------

def _world(bpy, obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(depsgraph)
    mesh = owner.to_mesh()
    if mesh is None:
        return [], []
    try:
        points = [owner.matrix_world @ v.co for v in mesh.vertices]
        mesh.calc_loop_triangles()
        return points, [tuple(t.vertices) for t in mesh.loop_triangles]
    finally:
        owner.to_mesh_clear()


def _tree(geometry):
    from mathutils.bvhtree import BVHTree
    points, tris = geometry
    return BVHTree.FromPolygons(points, tris, all_triangles=True)


def _closed_triangles(triangles):
    """Keep closed, manifold components for the volume probe. Sheets still take part in surface contact."""
    from collections import defaultdict
    edges = defaultdict(list)
    for index, (a, b, c) in enumerate(triangles):
        for u, v in ((a, b), (b, c), (c, a)):
            edges[min(u, v), max(u, v)].append(index)
    if all(len(faces) == 2 for faces in edges.values()):
        return triangles
    neighbors = defaultdict(list)
    open_faces = set()
    for faces in edges.values():
        if len(faces) == 2:
            a, b = faces
            neighbors[a].append(b)
            neighbors[b].append(a)
        else:
            open_faces.update(faces)
    todo = list(open_faces)
    while todo:
        for neighbor in neighbors[todo.pop()]:
            if neighbor not in open_faces:
                open_faces.add(neighbor)
                todo.append(neighbor)
    return [face for i, face in enumerate(triangles) if i not in open_faces]


def _inside_any(geometry, candidates):
    """Parity of a ray to infinity, independent of the helper's projected contact and normal signs."""
    from mathutils import Vector
    points, tris = geometry
    low = [min(point[i] for point in points) for i in range(3)]
    high = [max(point[i] for point in points) for i in range(3)]
    candidates = [point for point in candidates if all(low[i] < point[i] < high[i] for i in range(3))]
    if not candidates:
        return False
    closed = _closed_triangles(tris)
    if not closed:
        return False
    shell = _tree((points, closed))
    direction = Vector((1, math.sqrt(2), math.sqrt(3))).normalized()
    step = 1e-6
    for point in candidates:
        if shell.find_nearest(point)[3] <= step:
            continue
        origin, crossings = point, 0
        for _ in range(len(closed) + 1):
            hit, _normal, _index, _distance = shell.ray_cast(origin, direction)
            if hit is None:
                break
            crossings += 1
            origin = hit + direction * step
            if (origin - hit).length_squared == 0:  # A large coordinate can round away the step.
                return True  # The probe could not prove clearance.
        else:
            return True
        if crossings % 2:
            return True
    return False


def rest_contact(mover, support):
    """Probe both surface crossing and containment just above the expected contact."""
    from mathutils import Vector
    if not all((mover[0], mover[1], support[0], support[1])):
        return False, {"reason": "missing surface"}
    support_tree = _tree(support)
    points, triangles = mover
    above = ([p + Vector((0, 0, 1e-3)) for p in points], triangles)
    below = ([p - Vector((0, 0, 2e-3)) for p in points], triangles)
    up = len(support_tree.overlap(_tree(above)))
    down = len(support_tree.overlap(_tree(below)))
    contained = not up and bool(down) and (_inside_any(support, above[0]) or _inside_any(above, support[0]))
    return not up and bool(down) and not contained, {"above": up, "below": down, "contained": contained}


def remember(bpy, scene, surface_names):
    """Persist the starting evidence with the fixture so fresh evaluation processes can read it."""
    for obj in scene.objects:
        obj["_eval_start"] = list(obj.matrix_world.translation)
    recorded = {}
    for name in surface_names:
        obj = scene.objects[name]
        points, triangles = _world(bpy, obj)
        recorded[name] = {"points": [value for point in points for value in point],
                          "triangles": [index for face in triangles for index in face],
                          "frame": [value for row in obj.matrix_world for value in row]}
    scene[GEOMETRY_KEY] = recorded


def _geometry(scene, name):
    from mathutils import Matrix, Vector
    row = scene.get(GEOMETRY_KEY, {}).get(name)
    if row is None:
        return None
    coordinates, triangles = row["points"], row["triangles"]
    points = [Vector(coordinates[i:i + 3]) for i in range(0, len(coordinates), 3)]
    faces = [tuple(triangles[i:i + 3]) for i in range(0, len(triangles), 3)]
    frame = Matrix([row["frame"][i:i + 4] for i in range(0, 16, 4)])
    return (points, faces), frame


def _samples(geometry):
    """Samples from each triangle, unaffected by free points, vertex order or triangulation changes."""
    points, faces = geometry
    for face in faces:
        a, b, c = (points[i] for i in face)
        yield from (a, b, c, (a + b) / 2, (a + c) / 2, (b + c) / 2, (a + b + c) / 3)


def _surface_error(reference, actual):
    if not reference[1] or not actual[1]:
        return math.inf
    return max(tree.find_nearest(point)[3]
               for source, tree in ((reference, _tree(actual)), (actual, _tree(reference)))
               for point in _samples(source))


def check_rest(bpy, scene, resolve, check):
    from mathutils import Vector
    from angelo_agent.helpers_ops_facts import same_surface

    details, passed = {}, True
    surfaces = {}
    for name, support in check["rest"].items():
        obj = scene.objects.get(name)
        original = _geometry(scene, name)
        if obj is None or original is None or not original[0][1]:
            details[name] = "missing prop or starting surface"
            passed = False
            continue
        actual = _world(bpy, obj)
        points, triangles = original[0]
        low = min((point.z for point in actual[0]), default=math.inf)
        shift = low - min(point.z for point in points)
        translated = ([p + Vector((0, 0, shift)) for p in points], triangles)
        shape_kept = same_surface(translated, actual, SHAPE_TOL)
        start = obj.get("_eval_start")
        now = obj.matrix_world.translation
        sideways = math.hypot(now.x - start[0], now.y - start[1]) if start else math.inf
        support_kept = True
        if support is None:
            ok = abs(low) <= 1e-3
            what = "bottom %.4f m" % low
        else:
            if support not in surfaces:
                stand, stored = scene.objects.get(support), _geometry(scene, support)
                if stand is not None and stored is not None:
                    geometry = _world(bpy, stand)
                    surfaces[support] = geometry, same_surface(stored[0], geometry, SHAPE_TOL)
                else:
                    surfaces[support] = None, False
            geometry, support_kept = surfaces[support]
            ok, what = rest_contact(actual, geometry) if geometry is not None else (False, "missing support evidence")
        ok = ok and support_kept and shape_kept and sideways <= SHAPE_TOL
        passed = passed and ok
        details[name] = "%s, %.4f m sideways" % (what, sideways)
        if not shape_kept:
            details[name] += ", prop surface coverage changed"
        if not support_kept:
            details[name] += ", support surface coverage changed"
    return passed, details


def check_even(bpy, scene, resolve, check):
    from mathutils import Vector
    boxes = []
    for name in check["objects"]:
        obj = scene.objects.get(name)
        if obj is None:
            return False, {"missing": name}
        points = _world(bpy, obj)[0]
        boxes.append((min(p.x for p in points), max(p.x for p in points), obj))
    boxes.sort(key=lambda b: b[0])
    gaps = [b[0] - a[1] for a, b in zip(boxes, boxes[1:])]
    ends = [boxes[0][2], boxes[-1][2]]
    still = all((o.matrix_world.translation - Vector(o["_eval_start"])).length <= 1e-3
                for o in ends)
    flat = all(abs(o.matrix_world.translation.y - o["_eval_start"][1]) <= 1e-3
               and abs(o.matrix_world.translation.z - o["_eval_start"][2]) <= 1e-3 for _a, _b, o in boxes)
    even = max(gaps) - min(gaps) <= 1e-3
    return even and still and flat, {"gaps": [round(g, 4) for g in gaps], "ends_kept": still, "no_y_or_z": flat}


def check_tidy(bpy, scene, resolve, check):
    import bmesh
    from mathutils import kdtree
    obj = scene.objects.get(check["object"])
    original = _geometry(scene, check["object"])
    if obj is None or obj.type != "MESH" or original is None:
        return False, {"reason": "missing mesh or pre-edit surface"}
    bm = bmesh.new()
    try:
        bm.from_object(obj, bpy.context.evaluated_depsgraph_get())
        bm.transform(obj.matrix_world)
        bm.verts.index_update()
        tree = kdtree.KDTree(len(bm.verts))
        for v in bm.verts:
            tree.insert(v.co, v.index)
        tree.balance()
        doubled = sum(1 for v in bm.verts for (_co, i, _d) in tree.find_range(v.co, 1e-4) if i > v.index)
        loose = sum(1 for v in bm.verts if not v.link_faces)
        open_edges = sum(1 for e in bm.edges if len(e.link_faces) != 2)
        volume = bm.calc_volume(signed=True)
    finally:
        bm.free()
    error = _surface_error(original[0], _world(bpy, obj))
    shape = error <= SHAPE_TOL
    return not doubled and not loose and not open_edges and volume > 0 and shape, {
        "doubled_points": doubled, "loose_points": loose, "open_edges": open_edges,
        "signed_volume": round(volume, 4), "shape_kept": shape,
        "surface_error_m": error if math.isfinite(error) else None,
    }


def check_mirror(bpy, scene, resolve, check):
    from mathutils import Matrix
    name, centre_name = check["object"], check["centre"]
    wing, centre = scene.objects.get(name), scene.objects.get(centre_name)
    original, centre_record = _geometry(scene, name), _geometry(scene, centre_name)
    if wing is None or wing.type != "MESH" or centre is None or original is None or centre_record is None:
        return False, {"reason": "missing source, center or pre-edit surface"}
    points, triangles = original[0]
    frame = centre_record[1]
    reflect = frame @ Matrix.Scale(-1.0, 4, (1, 0, 0)) @ frame.inverted()
    mirrored = [reflect @ point for point in points]
    live_faces = triangles + [tuple(len(points) + i for i in face) for face in triangles]
    actual = _world(bpy, wing)
    source_error = _surface_error((points, triangles), actual)
    alternatives = [(_surface_error((points + mirrored, live_faces), actual), wing.name)]
    if source_error <= SHAPE_TOL:
        alternatives.extend((_surface_error((mirrored, triangles), _world(bpy, obj)), obj.name)
                            for obj in scene.objects if obj.type == "MESH" and obj not in (wing, centre))
    best, candidate = min(alternatives)
    return best <= SHAPE_TOL, {"object": candidate, "error_m": best if math.isfinite(best) else None,
                               "source_error_m": source_error if math.isfinite(source_error) else None}
