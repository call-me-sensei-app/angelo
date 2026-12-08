# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's flesh set (``flesh``): flesh asked for in plain words on a rigged, posed body (doc/angelo/flesh.rst).

Each task starts from a bundled body rigged by ``flesh_fixture_rig`` and posed (fixture ``flesh_scene``; the mesh named
``EVAL_BODY``, its armature ``EVAL_RIG``), with the object the request names already overlapping it where it should
press in. The prompt says what the person wants to see, never a tool, a modifier or an operator. ``flesh_on`` grades
what the agent left:

* the body carries an enabled Flesh modifier (``FLESH``), and its joints move with it (the evaluated mesh differs from
  the armature alone by more than a thousandth of the body's height);
* for a contact request, the named object is one of its colliders (in its collection or a child collection, as the
  modifier reads them), it stands where the fixture put it (moving the chair away removes the contact instead of
  making the flesh give way), the body without flesh still overlaps it, no point of the body is left inside it
  (beyond a ten-thousandth of the height), and the flesh moves near it;
* flesh made another way (a script's own shape keys or Geometry Nodes) fails and is reported as ``other`` with its
  modifiers, so a miss says which route the agent took;
* for a "more" request on a body that already has Flesh at its defaults, the flesh moves at least a quarter more than
  the same modifier at its defaults does where the request is about (near the named object, or near the posed joints;
  the same measure for both), so a larger move elsewhere never passes (any setting that gets there passes: Strength,
  Collider Influence, the joint or contact bulge).
Every measure of movement is the largest move among the vertices near what the request names: within a tenth of the
body's height of the named object's surface, or of the bent bones' joints.

The prompts, bodies and checks were set before any trial ran. Importable without Blender.
"""

EVAL_BODY = "Eval Body"
EVAL_RIG = "Eval Rig"
PLACED = "eval_flesh_collider_matrix"   # On the scene: the named object's world matrix as the fixture placed it.
NEAR = 0.1    # Times the body's height: "near" the named object or a bent joint.


def _task(task_id, body_file, pose, prompt, collider=None, source="", more=False):
    check = {"kind": "flesh_on", "body": EVAL_BODY, "rig": EVAL_RIG, "collider": collider, "stronger": more,
             "pose": pose,
             "label": ("more " if more else "") + "flesh" + (" against " + collider if collider else " at the joints")}
    fixture = {"kind": "flesh_scene", "body": body_file, "pose": pose, "collider": collider, "flesh": more}
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [fixture], "result_checks": [check], "source": source}


def build_flesh_tasks():
    return [
        _task("thigh_chair", "body_female_stylized.blend", "SIT", "Make her thigh squish against the chair.",
              collider="Chair", source="flesh: the brief's own words, a sitting stylized body and a chair"),
        _task("knees_crouch", "body_male_stylized.blend", "CROUCH",
              "He is crouching. Make his knees and hips squash and bulge like real flesh when they bend.",
              source="flesh: joints only, a crouching body, no collider"),
        _task("hand_belly", "body_male_stylized.blend", "STAND", "The ball is pressing into his belly. Make the "
              "belly give way around it.", collider="Ball", source="flesh: a contact on the torso, a standing body"),
        _task("knees_more", "body_male_stylized.blend", "CROUCH", "His knees and hips already squash a little when he "
              "crouches. Make the squash much stronger, almost cartoony.", more=True,
              source="flesh: an artist going further on joints (the maintainer's Strength control, 2026-11-26)"),
        _task("chair_more", "body_female_stylized.blend", "SIT", "Her thigh already gives a little against the "
              "chair. Make the flesh around the chair give way much more.", collider="Chair", more=True,
              source="flesh: an artist going further on contact (the maintainer's Collider influence, 2026-11-26)"),
    ]


# The leak scan's declaration (eval_leaks): no answer literal. The grade measures the body: a Flesh modifier that moves
# it, the scene's collider in its collection with nothing left inside, and (for "more") a move past the defaults';
# every name it reads is in the prompt or the scene, and no value states the answer.
ANSWERS_NONE = {("flesh", task_id): "graded by measuring the body's flesh, never a stated value; the names it reads "
                                    "are the prompt's and the scene's"
                for task_id in ("thigh_chair", "knees_crouch", "hand_belly", "knees_more", "chair_more")}


POSES = {   # (bone, degrees, toward): flesh_fixture_rig.bend, in order.
    "SIT": (("thigh.L", 90, (0, -1, 0)), ("thigh.R", 90, (0, -1, 0)), ("shin.L", 90, (0, 0, -1)),
            ("shin.R", 90, (0, 0, -1)), ("forearm.L", 60, (0, -1, 0)), ("forearm.R", 60, (0, -1, 0))),
    "CROUCH": (("thigh.L", 100, (0, -1, 0)), ("thigh.R", 100, (0, -1, 0)), ("shin.L", 130, (0, 0, -1)),
               ("shin.R", 130, (0, 0, -1)), ("forearm.L", 90, (0, -1, 0)), ("forearm.R", 90, (0, -1, 0))),
    "STAND": (),
}


def make_flesh_scene(bpy, scene, fixture):
    """The ``flesh_scene`` fixture: the body rigged and posed, the named collider pressing into it, the body selected."""
    import flesh_scene
    import flesh_fixture_rig as rigging
    import numpy as np
    for obj in list(scene.objects):
        if obj.type in {'MESH', 'ARMATURE'}:
            bpy.data.objects.remove(obj)
    body = flesh_scene.load_body(fixture["body"])
    rig = rigging.rig_body(body)
    body.name, rig.name = EVAL_BODY, EVAL_RIG
    for bone, degrees, toward in POSES[fixture["pose"]]:
        rigging.bend(rig, bone, degrees, toward)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = body.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    body.evaluated_get(depsgraph).to_mesh_clear()
    height = body.dimensions.z
    world = rig.matrix_world
    if fixture.get("collider") == "Chair":
        hip, knee = world @ rig.pose.bones["thigh.L"].head, world @ rig.pose.bones["shin.L"].head
        y0, y1 = knee.y + 0.12 * height, hip.y + 0.14 * height   # The front edge behind the calves.
        under = ((np.abs(co[:, 0]) < 0.25 * height) & (co[:, 1] > y0) & (co[:, 1] < y1)
                 & (co[:, 2] > knee.z - 0.12 * height) & (co[:, 2] < hip.z + 0.05 * height))
        top = float(co[under, 2].min()) + 0.025 * height
        bpy.ops.mesh.primitive_cube_add(size=1)
        chair = bpy.context.object
        chair.name = "Chair"
        chair.scale = (0.55 * height, y1 - y0, 0.05 * height)
        chair.location = (0, (y0 + y1) / 2, top - 0.025 * height)
    elif fixture.get("collider") == "Ball":
        front = co[(np.abs(co[:, 0]) < 0.03 * height) & (np.abs(co[:, 2] - 0.6 * height) < 0.03 * height)]
        y = float(front[:, 1].min())   # The belly's front (the body faces -Y).
        radius = 0.06 * height
        bpy.ops.mesh.primitive_uv_sphere_add(radius=radius, segments=48, ring_count=24,
                                             location=(0, y - radius + 0.02 * height, 0.6 * height))
        bpy.context.object.name = "Ball"
    if fixture.get("collider"):   # Where the named object stands: the grade requires it there (check_flesh_on).
        bpy.context.view_layer.update()   # matrix_world is read after the placement above is evaluated.
        scene[PLACED] = [v for row in scene.objects[fixture["collider"]].matrix_world for v in row]
    if fixture.get("flesh"):   # Already set up at its defaults, the named object its collider.
        from angelo_agent import flesh_body
        flesh_body.setup(body)
        if fixture.get("collider"):
            flesh_body.add_colliders(body, [scene.objects[fixture["collider"]]])
    for obj in scene.objects:
        obj.select_set(obj == body)
    bpy.context.view_layer.objects.active = body
    return ["fixture:flesh_scene:%s:%s" % (fixture["body"], fixture["pose"])], None


def _evaluated(bpy, obj):
    import numpy as np
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    obj.evaluated_get(depsgraph).to_mesh_clear()
    world = np.array(obj.matrix_world)
    return (world @ np.c_[co.reshape(-1, 3), np.ones(len(co) // 3)].T).T[:, :3]


def _world_tree(bpy, collider):
    """The collider's evaluated surface as a BVH tree in world space, and its world vertex positions."""
    import numpy as np
    from mathutils.bvhtree import BVHTree
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = collider.evaluated_get(depsgraph).to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    world = np.array(collider.matrix_world)
    co = (world @ np.c_[co.reshape(-1, 3), np.ones(len(co) // 3)].T).T[:, :3]
    tree = BVHTree.FromPolygons(co.tolist(), [tuple(p.vertices) for p in mesh.polygons], all_triangles=False)
    collider.evaluated_get(depsgraph).to_mesh_clear()
    return tree, co


def _inside(bpy, points, collider, tolerance):
    import numpy as np
    tree, co = _world_tree(bpy, collider)
    count = 0
    low, high = co.min(axis=0), co.max(axis=0)   # Outside the bounds a point level with a face's plane misreads.
    for p in points[np.all((points > low - tolerance) & (points < high + tolerance), axis=1)].tolist():
        found = tree.find_nearest(p)
        if found[0] is not None and np.dot(np.array(p) - np.array(found[0]), np.array(found[1])) < -tolerance:
            count += 1
    return count


def _near(bpy, scene, check, plain, height):
    """The vertices the request is about, by the body without flesh: near the named object's surface, else near the
    joints the pose bends."""
    import numpy as np
    reach = NEAR * height
    name = check.get("collider")
    if name:
        collider = scene.objects.get(name)
        if collider is None:
            return np.zeros(len(plain), dtype=bool)
        tree = _world_tree(bpy, collider)[0]   # World space: a stretched collider's local distances are not.
        return np.array([tree.find_nearest(p, reach)[0] is not None for p in plain.tolist()])
    rig = scene.objects.get(check["rig"])
    joints = [np.array(rig.matrix_world @ rig.pose.bones[bone].head) for bone, _, _ in POSES[check["pose"]]
              if rig is not None and bone in rig.pose.bones]
    near = np.zeros(len(plain), dtype=bool)
    for joint in joints:
        near |= np.linalg.norm(plain - joint, axis=1) < reach
    return near


def _moved(fleshed, plain, near):
    import numpy as np
    return float(np.linalg.norm(fleshed[near] - plain[near], axis=1).max()) if near.any() else 0.0


def check_flesh_on(bpy, scene, resolve, check):
    import numpy as np
    body = scene.objects.get(check["body"])
    if body is None or body.type != 'MESH':
        return False, {"reason": "the body is gone"}
    modifiers = [m for m in body.modifiers if m.type == 'FLESH']
    other = [m.type for m in body.modifiers if m.type in {'NODES', 'SHRINKWRAP', 'CORRECTIVE_SMOOTH', 'SMOOTH'}]
    other += ["shape keys"] if body.data.shape_keys else []
    found = {"flesh_modifiers": len(modifiers), "other": other}
    if not modifiers or not modifiers[0].show_viewport:
        return False, found
    modifier = modifiers[0]
    height = body.dimensions.z
    fleshed = _evaluated(bpy, body)
    modifier.show_viewport = False
    plain = _evaluated(bpy, body)
    modifier.show_viewport = True
    bpy.context.view_layer.update()
    near = _near(bpy, scene, check, plain, height)
    moved = _moved(fleshed, plain, near)
    found["near_vertices"] = int(near.sum())
    found["moved_over_height"] = round(moved / height, 5)
    passed = moved > 1e-3 * height
    name = check.get("collider")
    if name:
        collider = scene.objects.get(name)
        colliders = [o.name for o in modifier.collection.all_objects] if modifier.collection else []
        found["colliders"] = colliders[:6]
        placed = scene.get(PLACED)
        stays = collider is not None and placed is not None and all(
            abs(a - b) <= 1e-4 * max(height, 1.0) for a, b in zip([v for row in collider.matrix_world for v in row],
                                                                    placed))
        found["collider_in_place"] = stays
        before = _inside(bpy, plain, collider, 1e-4 * height) if collider is not None else None
        left = _inside(bpy, fleshed, collider, 1e-4 * height) if collider is not None else None
        found["inside_without_flesh"], found["inside_after"] = before, left
        passed = passed and name in colliders and stays and bool(before) and left == 0
    if check.get("stronger"):
        # The same modifier at its defaults, measured the same way where the request is about: any setting that moves
        # the flesh more there passes.
        names = ("strength", "collider_influence", "joint_bulge", "joint_tighten", "contact_bulge", "bulge_radius",
                 "softness")
        saved = {n: getattr(modifier, n) for n in names}
        for n in names:
            setattr(modifier, n, modifier.bl_rna.properties[n].default)
        at_defaults = _moved(_evaluated(bpy, body), plain, near)
        for n, value in saved.items():
            setattr(modifier, n, value)
        bpy.context.view_layer.update()
        found["settings"] = {n: round(v, 3) for n, v in saved.items()}
        found["move_over_defaults"] = round(moved / max(at_defaults, 1e-12), 3)
        passed = passed and moved >= 1.25 * at_defaults
    return passed, found
