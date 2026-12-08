# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""More cases of ``test_blender_bevel_edit`` (background Blender, doc/angelo/bevel_edit.rst), written after the
break-it review of v6 (de4cec7887e) and never developed on:

* mixed bevels: two boxes in one mesh, beveled at different widths and segment counts. Changing only the shape keeps
  each one's width and segments; Width Scale 2 doubles each one's own width; the agent's checks pass on removing them
  (the silhouette bound is the widest bevel, not the mean);
* shape keys: Edit Mode refuses Remove and Rebuild too (the other shapes could not follow), changing nothing in any
  key; Measure still reads the bevels;
* hidden geometry: in Edit Mode a hidden box keeps its bevels (counted as ``groups_hidden``), the visible one loses
  them;
* a hook on a vertex away from the bevels follows its vertex through Remove in Object Mode;
* two meshes in Edit Mode: both edited;
* vertex groups and custom normals: Remove keeps every vertex weighted by its place and the supports' (flat) custom
  normals; Rebuild weights every new vertex by its place.

``t`` is the suite's namespace: ``check``, ``fresh``, ``as_object``, ``run``, ``bevel_all``, ``prism``,
``bevel_edit_ops``.
"""

import bmesh
import bpy
from mathutils import Matrix, Vector

from bevel_edit_mixed_scene import (MIXED_CORNERS, connected_strips, edit_geometry, kept_apart, mixed_measurement,
                                    triangulated_selection_and_partial_commit, width_only_uniform_bevels)


def _boxes(t, specs):
    """One mesh of boxes side by side, each ``(width, segments)`` beveled on its own."""
    bm = bmesh.new()
    for index, (width, segments) in enumerate(specs):
        part = t.bevel_all(t.prism(4, 1.0, 1.0, 1.0), width, segments)
        bmesh.ops.translate(part, vec=(3.0 * index, 0, 0), verts=part.verts)
        mesh = bpy.data.meshes.new("part")
        part.to_mesh(mesh)
        part.free()
        bm.from_mesh(mesh)
        bpy.data.meshes.remove(mesh)
    return bm


def mixed_bevels(t):
    t.fresh()
    obj = t.as_object("Mixed", _boxes(t, ((0.04, 2), (0.1, 4))))
    t.run(obj, action="REBUILD", profile=0.25)   # Only the shape.
    after = t.run(obj, action="MEASURE")
    t.check("mixed_shape_change_keeps_each_width_and_count",
            abs(after["measured_width_min"] - 0.04) < 2e-3 and abs(after["measured_width_max"] - 0.1) < 2e-3
            and after["measured_segments_min"] == 2 and after["measured_segments_max"] == 4, facts=after)
    t.run(obj, action="REBUILD", width_scale=2.0)
    after = t.run(obj, action="MEASURE")
    t.check("mixed_width_scale_doubles_each_own_width",
            abs(after["measured_width_min"] - 0.08) < 3e-3 and abs(after["measured_width_max"] - 0.2) < 3e-3,
            facts=after)
    t.fresh()
    obj = t.as_object("Mixed", _boxes(t, ((0.03, 3), (0.12, 3))))
    facts = t.run(obj, action="REMOVE")
    failed = [c["name"] for c in t.bevel_edit_ops.bevel_edit_checks(
        {"action": "REMOVE"}, {"target": {}}, {"target": {"bevel_edit": facts}}) if not c["passed"]]
    t.check("mixed_remove_passes_the_agent_checks", not failed, failed=failed, facts=facts)


def shape_keys_in_edit_mode(t):
    t.fresh()
    obj = t.as_object("Keyed", t.bevel_all(t.prism(6, 1, 1, 1), 0.05, 2))
    obj.shape_key_add(name="Basis")
    raised = obj.shape_key_add(name="Raised")
    for point in raised.data:
        point.co.z += 0.3
    keys_before = [[tuple(p.co) for p in key.data] for key in obj.data.shape_keys.key_blocks]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    results = {}
    for action in ("REMOVE", "REBUILD"):
        try:
            bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action=action, segments=4)
            results[action] = "ran"
        except RuntimeError as error:
            results[action] = str(error)
    bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="MEASURE")
    bpy.ops.object.mode_set(mode="OBJECT")
    keys_after = [[tuple(p.co) for p in key.data] for key in obj.data.shape_keys.key_blocks]
    t.check("shape_keys_refused_in_edit_mode_with_every_key_unchanged",
            all("shape keys" in result for result in results.values()) and keys_after == keys_before,
            results=results)
    t.check("shape_keys_still_measured", obj["_angelo_bevel_edit"]["strips"] > 0,
            facts=obj["_angelo_bevel_edit"].to_dict())


def hidden_in_edit_mode(t):
    t.fresh()
    obj = t.as_object("Boxes", _boxes(t, ((0.06, 2), (0.06, 2))))
    faces = len(obj.data.polygons)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    for polygon in obj.data.polygons:
        polygon.select = polygon.center.x < 1.5   # The first box.
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.hide(unselected=False)
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REMOVE")
    bpy.ops.mesh.reveal()
    bpy.ops.object.mode_set(mode="OBJECT")
    facts = obj["_angelo_bevel_edit"].to_dict()
    t.check("hidden_box_keeps_its_bevels",
            len(obj.data.polygons) == faces // 2 + 6 and facts["groups_hidden"] == 1 and facts["groups"] == 1,
            faces=len(obj.data.polygons), expected=faces // 2 + 6, facts=facts)


def hidden_scope_through_card(t):
    from angelo_agent.bevel_edit_live import Live

    t.fresh()
    obj = t.as_object("Card scope", _boxes(t, ((0.06, 3), (0.06, 3))))
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(obj.data)
    for face in bm.faces:
        if face.calc_center_median().x < 1.5:
            face.hide_set(True)
    bpy.ops.mesh.select_all(action="DESELECT")
    live = Live(obj)
    t.check("card_measure_skips_hidden_geometry", live.measured.get("groups_hidden") == 1, facts=live.measured)
    left = sorted(tuple(v.co) for v in obj.data.vertices if v.co.x < 1.5)
    right = sorted(tuple(v.co) for v in obj.data.vertices if v.co.x > 1.5)
    live.set(segments=1)
    preview = [v.co for v in live.preview.vertices] if live.preview is not None else []
    left_same = left == sorted(tuple(co) for co in preview if co[0] < 1.5)
    right_changed = right != sorted(tuple(co) for co in preview if co[0] > 1.5)
    t.check("card_preview_only_changes_visible_bevels", live.changed and left_same and right_changed,
            expected="unchanged hidden half and rebuilt visible half", hidden_same=left_same, visible_changed=right_changed)
    live.cancel()


def hook_follows_its_vertex(t):
    t.fresh()
    bm = t.prism(4, 1.0, 1.0, 1.0)
    bm.edges.ensure_lookup_table()
    edge = next(e for e in bm.edges if e.is_manifold and e.calc_face_angle(0.0) > 1e-3)
    middle = (edge.verts[0].co + edge.verts[1].co) / 2
    bmesh.ops.bevel(bm, geom=[edge], offset=0.1, offset_type="OFFSET", segments=3, profile=0.5, affect="EDGES")
    obj = t.as_object("Hooked", bm)
    far = max(obj.data.vertices, key=lambda v: (v.co - middle).length)   # A corner the bevel never touched.
    target = far.co.copy()
    empty = bpy.data.objects.new("Handle", None)
    bpy.context.scene.collection.objects.link(empty)
    hook = obj.modifiers.new("Hook", "HOOK")
    hook.object = empty
    hook.vertex_indices_set([far.index])
    bpy.context.view_layer.objects.active = obj
    t.run(obj, action="REMOVE")
    index = hook.vertex_indices[0] if len(hook.vertex_indices) else -1
    moved = (obj.data.vertices[index].co - target).length if 0 <= index < len(obj.data.vertices) else None
    t.check("hook_follows_its_vertex_through_remove", moved is not None and moved < 1e-5, index=index, moved=moved)


def two_meshes_in_edit_mode(t):
    t.fresh()
    first = t.as_object("First", t.bevel_all(t.prism(4, 1.0, 1.0, 1.0), 0.06, 2))
    second = t.as_object("Second", t.bevel_all(t.prism(4, 1.0, 1.0, 1.0), 0.06, 2))
    second.location.x = 3.0
    for obj in (first, second):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = first
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REMOVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    t.check("both_meshes_in_edit_mode_edited",
            len(first.data.polygons) == 6 and len(second.data.polygons) == 6,
            faces=[len(first.data.polygons), len(second.data.polygons)])


def multi_object_preflight_and_scope(t):
    for keyed in (False, True):
        t.fresh()
        a, b = (t.as_object(name, t.bevel_all(t.prism(4, 1, 1, 1), 0.06, 2)) for name in ("A", "B"))
        if keyed:
            a.shape_key_add(name="Basis")
            a.shape_key_add(name="Other")
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bpy.ops.mesh.select_all(action="DESELECT")
        # B is active. A carries the selection. Include B in the keyed case to exercise preflight.
        for obj in ((a, b) if keyed else (a,)):
            bm = bmesh.from_edit_mesh(obj.data)
            min(bm.faces, key=lambda f: f.calc_area()).select_set(True)
        before = [edit_geometry(obj.data) for obj in (a, b)]
        try:
            status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REMOVE")
        except RuntimeError as error:
            status = str(error)
        after = [edit_geometry(obj.data) for obj in (a, b)]
        if keyed:
            t.check("keyed_mesh_preflight_refuses_before_editing_either_mesh",
                    "shape keys" in str(status) and after == before and
                    all("_angelo_bevel_edit" not in obj for obj in (a, b)), status=status)
        else:
            t.check("multi_object_selection_excludes_unselected_active_mesh",
                    status == {'FINISHED'} and after[0] != before[0] and after[1] == before[1] and
                    "_angelo_bevel_edit" not in b, status=status)


def select_bevels_preserves_edit_mesh(t):
    t.fresh()
    bm = t.bevel_all(t.prism(4, 1, 1, 1.4), 0.06, 3)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    obj = t.as_object("Triangulated", bm)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bm = bmesh.from_edit_mesh(obj.data)
    original = tuple((face, tuple(face.loops)) for face in bm.faces)
    triangles = tuple(tuple(tri) for tri in bm.calc_loop_triangles())
    status = bpy.ops.mesh.select_bevels()
    t.check("select_bevels_preserves_live_faces_and_loops",
            status == {'FINISHED'} and all(face.is_valid for face, _ in original) and
            tuple((face, tuple(face.loops)) for face in bm.faces) == original and
            tuple(tuple(tri) for tri in bm.calc_loop_triangles()) == triangles and
            0 < sum(face.select for face in bm.faces) < len(original), status=status)

    t.fresh()
    obj = t.as_object("Unbeveled", t.wedge())
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bm = bmesh.from_edit_mesh(obj.data)
    face = next(iter(bm.faces))
    face.select_set(True)
    bm.faces.active = face
    bm.select_history.add(face)

    def selection():
        return (tuple(v.select for v in bm.verts), tuple(e.select for e in bm.edges),
                tuple(f.select for f in bm.faces), tuple(bm.select_history), bm.faces.active)

    before = selection()
    status = bpy.ops.mesh.select_bevels()
    t.check("select_bevels_miss_preserves_flags_history_and_active_face",
            status == {'CANCELLED'} and selection() == before, status=status)


def width_only_connected_strips(t):
    for setting, axes in MIXED_CORNERS:
        t.fresh()
        obj = t.as_object("Mixed corner", connected_strips(setting, axes))
        measured = t.run(obj, action="MEASURE")
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="DESELECT")
        before = edit_geometry(obj.data)
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REBUILD", width_scale=1.5)
        refused = obj["_angelo_bevel_edit"].to_dict()
        # Strips of different settings meeting at a corner cannot be rebuilt as they are: a width-only Rebuild refuses
        # them (the shared setting, or faces that do not come back), explicit settings too, leaving them exactly.
        unreproduced = True
        if status == {'CANCELLED'}:
            kept = (refused["refused_rebuild_settings"] + refused.get("refused_not_reproduced", 0) > 0 and
                    edit_geometry(obj.data) == before)
            after = measured
        else:
            bpy.ops.object.mode_set(mode="OBJECT")
            after = t.run(obj, action="MEASURE")
            bpy.ops.object.mode_set(mode="EDIT")
            kept = status == {'FINISHED'} and kept_apart(measured, after, setting)
        t.check("width_only_keeps_mixed_%s_at_%d_strip_corner" % (setting, axes), measured.get("strips", 0) > 0 and
                kept and (status == {'CANCELLED'} or not unreproduced), measured=measured, refused=refused, after=after,
                status=status)
        if axes == 3:   # Three strips meeting at one corner patch: the bevel kernel needs one setting there.
            t.check("width_only_refuses_mixed_%s_at_%d_strip_corner" % (setting, axes),
                    mixed_measurement(measured, setting) and status == {'CANCELLED'}, status=status)
        status = bpy.ops.mesh.bevel_edit("EXEC_DEFAULT", action="REBUILD", width_scale=1.5,
                                         segments=4, profile=0.5)
        t.check("explicit_settings_rebuild_%s_at_%d_strip_corner" % (setting, axes),
                (status == {'CANCELLED'} and obj["_angelo_bevel_edit"].get("refused_not_reproduced", 0) > 0 and
                 edit_geometry(obj.data) == before) if unreproduced else
                (status == {'FINISHED'} and edit_geometry(obj.data) != before), status=status)


def _height_weights(obj):
    """A vertex group whose weight is each vertex's height over the mesh (0 at the bottom, 1 at the top)."""
    zs = [v.co.z for v in obj.data.vertices]
    low, high = min(zs), max(zs)
    group = obj.vertex_groups.new(name="Height")
    for v in obj.data.vertices:
        group.add([v.index], (v.co.z - low) / (high - low), "REPLACE")
    return group, low, high


def _weight_misses(obj, group, low, high, tolerance):
    """Vertices outside the group, or whose weight is more than ``tolerance`` from their own height."""
    misses = []
    for v in obj.data.vertices:
        weight = next((g.weight for g in v.groups if g.group == group.index), None)
        if weight is None or abs(weight - (v.co.z - low) / (high - low)) > tolerance:
            misses.append((v.index, round(v.co.z, 4), weight))
    return misses


def attributes_carried(t):
    """Vertex groups and custom normals go through Remove and Rebuild with the vertices they belong to."""
    t.fresh()
    width = 0.06
    obj = t.as_object("Weighted", t.bevel_all(t.prism(4, 1.0, 1.0, 1.0), width, 2))
    group, low, high = _height_weights(obj)
    mesh = obj.data
    mesh.normals_split_custom_set([tuple(mesh.polygons[p.index].normal) for p in mesh.polygons
                                   for _ in range(p.loop_total)])   # Flat: every corner its face's normal.
    t.run(obj, action="REMOVE")
    # A welded corner takes one of its cluster's weights: within the bevel's reach of its own height.
    misses = _weight_misses(obj, group, low, high, (width * 1.5) / (high - low))
    t.check("remove_keeps_every_vertex_weighted_by_its_place", len(mesh.polygons) == 6 and not misses,
            faces=len(mesh.polygons), misses=misses[:8])
    bent = []
    for polygon in mesh.polygons:
        for loop in range(polygon.loop_start, polygon.loop_start + polygon.loop_total):
            if mesh.corner_normals[loop].vector.angle(polygon.normal, 0.0) > 0.0175:   # 1 degree
                bent.append(polygon.index)
    t.check("remove_keeps_the_supports_custom_normals", mesh.has_custom_normals and not bent,
            has_custom_normals=mesh.has_custom_normals, bent_faces=sorted(set(bent)))
    # Rebuild changes bevels that are there (a sharp box has none): a fresh beveled box, rebuilt wider and finer.
    t.fresh()
    obj = t.as_object("Weighted", t.bevel_all(t.prism(4, 1.0, 1.0, 1.0), width, 2))
    group, low, high = _height_weights(obj)
    faces = len(obj.data.polygons)
    wider = 0.1
    t.run(obj, action="REBUILD", width=wider, segments=3)
    misses = _weight_misses(obj, group, low, high, (wider * 1.5) / (high - low))
    t.check("rebuild_weights_every_new_vertex_by_its_place", len(obj.data.polygons) > faces and not misses,
            faces=len(obj.data.polygons), faces_before=faces, misses=misses[:8])


def _element_attributes(obj):
    mesh = obj.data
    co = [tuple(round(c, 4) for c in v.co) for v in mesh.vertices]
    weights = sorted((co[v.index], tuple((g.group, round(g.weight, 5)) for g in v.groups)) for v in mesh.vertices)
    crease = mesh.attributes["crease_edge"].data
    edges = sorted((tuple(sorted(co[i] for i in e.vertices)), e.use_seam, e.use_edge_sharp, round(crease[e.index].value, 5))
                   for e in mesh.edges)
    return weights, edges


def asymmetric_attributes(t):
    """One bevel with a split UV island, unequal weights and one marked rail."""
    for action, stretch in (("REMOVE", 1.0), ("REBUILD", 1.6)):
        t.fresh()
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=2.0, matrix=Matrix.Diagonal((stretch, 1, 1, 1)))
        run_edge = next(e for e in bm.edges if all(v.co.y == v.co.z == 1.0 for v in e.verts))
        bmesh.ops.bevel(bm, geom=[run_edge], offset=0.12, offset_type='OFFSET',
                        segments=3, profile=0.5, affect='EDGES')
        obj = t.as_object("One marked rail", bm)
        mesh = obj.data
        rails = [edge for edge in mesh.edges if
                 all(abs(mesh.vertices[i].co.y - 1.0) < 1e-5 and
                     abs(mesh.vertices[i].co.z - 0.88) < 1e-5 for i in edge.vertices)]
        assert len(rails) == 1
        rail = rails[0]
        rail.use_seam = rail.use_edge_sharp = True
        crease = mesh.attributes.new("crease_edge", 'FLOAT', 'EDGE')
        crease.data[rail.index].value = 0.7
        group = obj.vertex_groups.new(name="Asymmetric")
        group.add(list(rail.vertices), 0.85, "REPLACE")
        other_rail = [v.index for v in mesh.vertices if abs(v.co.z - 1.0) < 1e-5 and abs(v.co.y - 0.88) < 1e-5]
        group.add(other_rail, 0.2, "REPLACE")
        protected = Vector((-stretch, -1, -1))
        other = min(mesh.vertices, key=lambda v: (v.co - protected).length)
        marker = mesh.attributes.new("Studio ID", 'INT', 'POINT')
        marker.data[other.index].value = 47

        uv = mesh.uv_layers.new().uv

        def plane(face):
            return 1 if face.normal.y > 0.999 else 2 if face.normal.z > 0.999 else 0

        def mapping(co, face_plane):
            return (co.x + 10 * face_plane, co.z if face_plane == 1 else co.y)

        def tilted(face):
            return (face.normal + Vector((0.3, 0, 0))).normalized()

        normals = [(0.0, 0.0, 0.0)] * len(mesh.loops)
        for face in mesh.polygons:
            if face_plane := plane(face):
                for corner in face.loop_indices:
                    uv[corner].vector = mapping(mesh.vertices[mesh.loops[corner].vertex_index].co, face_plane)
                    normals[corner] = tilted(face)
        mesh.normals_split_custom_set(normals)
        if action == "REBUILD":
            # Rebuild is Blender's own bevel of the restored edge: new rail vertices take the weights it interpolates
            # from the surrounding faces. The reference is that bevel, made directly on the same restored edge.
            reference = obj.copy()
            reference.data = mesh.copy()
            bpy.context.scene.collection.objects.link(reference)
            t.run(reference, action="REMOVE", mark_sharp=False)
            ref_bm = bmesh.new()
            ref_bm.from_mesh(reference.data)
            restored = [e for e in ref_bm.edges if all(abs(v.co.y - 1.0) < 1e-5 and abs(v.co.z - 1.0) < 1e-5
                                                       for v in e.verts)]
            bmesh.ops.bevel(ref_bm, geom=restored, offset=0.16, offset_type='OFFSET', segments=4, profile=0.5,
                            affect='EDGES', clamp_overlap=True, mark_seam=True, mark_sharp=True)
            ref_bm.to_mesh(reference.data)
            ref_bm.free()
            expected_weight = max((g.weight for v in reference.data.vertices for g in v.groups
                                   if g.group == group.index), default=None)
            expected_elements = _element_attributes(reference)
        else:
            expected_weight = 0.85   # Remove welds the rails onto the edge, keeping each group's largest weight.
        facts = t.run(obj, action=action, width=0.16, segments=4, profile=0.5, mark_sharp=False)
        weights = [g.weight for v in mesh.vertices for g in v.groups if g.group == group.index]
        crease = mesh.attributes["crease_edge"].data
        marked = [e for e in mesh.edges if e.use_seam and e.use_edge_sharp and abs(crease[e.index].value - 0.7) < 1e-5]
        named = mesh.attributes["Studio ID"].data
        other = min(mesh.vertices, key=lambda v: (v.co - protected).length)
        t.check("%s_merges_asymmetric_weights_crease_seam_and_sharp" % action.lower(),
                facts["strips"] == 1 and bool(marked) and weights and
                expected_weight is not None and abs(max(weights) - expected_weight) < 1e-4 and
                named[other.index].value == 47, facts=facts, expected_weight=expected_weight,
                marked_edges=len(marked), seams=sum(e.use_seam for e in mesh.edges),
                sharps=sum(e.use_edge_sharp for e in mesh.edges),
                creases=sorted({round(c.value, 3) for c in crease}), max_weight=max(weights, default=None),
                studio_id=named[other.index].value)
        if action == "REBUILD":
            elements = _element_attributes(obj)
            t.check("rebuild_weights_and_marks_match_direct_bevel_by_element",
                    elements == expected_elements, weights_match=elements[0] == expected_elements[0],
                    edges_match=elements[1] == expected_elements[1])
        uv = mesh.uv_layers.active.uv
        differences, angles = [], []
        for face in mesh.polygons:
            if face_plane := plane(face):
                for corner in face.loop_indices:
                    expected = mapping(mesh.vertices[mesh.loops[corner].vertex_index].co, face_plane)
                    differences.append((uv[corner].vector - Vector(expected)).length)
                    angles.append(mesh.corner_normals[corner].vector.angle(tilted(face)))
        t.check("%s_keeps_split_support_uvs_and_tilted_normals" % action.lower(),
                bool(differences) and max(differences) < 2e-3 and max(angles) < 0.03,
                uv=max(differences, default=None), normal_angle=max(angles, default=None))


def merged_normal_fans(t):
    for axis, stretch in ((0, 1.0), (1, 1.6)):
        t.fresh()
        first, second = (axis + 1) % 3, (axis + 2) % 3
        bm = bmesh.new()
        scale = [1.0, 1.0, 1.0, 1.0]
        scale[axis] = stretch
        bmesh.ops.create_cube(bm, size=2.0, matrix=Matrix.Diagonal(scale))
        edge = next(e for e in bm.edges if all(v.co[first] == v.co[second] == 1.0 for v in e.verts))
        bmesh.ops.bevel(bm, geom=[edge], offset=0.12, offset_type='OFFSET', segments=3, profile=0.5, affect='EDGES')
        obj = t.as_object("Smooth support fans", bm)
        mesh = obj.data
        for face in mesh.polygons:
            face.use_smooth = True
        directions = [Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.0))]
        directions[0][first] = directions[1][second] = 1.0
        mesh.normals_split_custom_set_from_vertices(
            [directions[int(v.co[first] < v.co[second])] for v in mesh.vertices])
        smooth_before = not any(e.use_edge_sharp for e in mesh.edges)
        facts = t.run(obj, action="REMOVE", mark_sharp=False)
        angles = [mesh.corner_normals[i].vector.angle(face.normal)
                  for face in mesh.polygons if max(face.normal[first], face.normal[second]) > 0.999
                  for i in face.loop_indices
                  if all(mesh.vertices[mesh.loops[i].vertex_index].co[k] > 0.99999 for k in (first, second))]
        t.check(f"weld_keeps_distinct_authored_directions_in_new_fans_{axis}",
                smooth_before and facts["strips"] == 1 and len(angles) == 4 and max(angles) < 0.03,
                angles=angles, facts=facts)


def receipt_boundaries(t):
    t.fresh()
    bm = t.bevel_all(t.prism(4, 1, 1, 1.4), 0.07, 3)
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bm.verts.new((300, 100, -20))
    obj = t.as_object("Triangulated with loose point", bm)
    faces = len(obj.data.polygons)
    measured = t.run(obj, action="MEASURE")
    facts = t.run(obj, action="REBUILD", width=0.08, segments=4, profile=0.5)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    non_manifold = sum(not edge.is_manifold for edge in bm.edges)
    bm.free()
    checks = t.bevel_edit_ops.bevel_edit_checks(
        {"action": "REBUILD", "width": 0.08}, {}, {"target": {"bevel_edit": facts}})
    t.check("receipts_use_live_triangle_counts_and_exclude_loose_points_from_deviation",
            measured["faces_before"] == measured["faces_after"] == faces and
            facts["faces_before"] == faces and facts["faces_after"] == len(obj.data.polygons) and
            facts["non_manifold_after"] == non_manifold and all(check["passed"] for check in checks),
            facts=facts, checks=checks)



CASES = (mixed_bevels, shape_keys_in_edit_mode, hidden_in_edit_mode, hook_follows_its_vertex, two_meshes_in_edit_mode,
         hidden_scope_through_card, multi_object_preflight_and_scope,
         select_bevels_preserves_edit_mesh, triangulated_selection_and_partial_commit, width_only_connected_strips, width_only_uniform_bevels,
         attributes_carried, asymmetric_attributes, merged_normal_fans,
         receipt_boundaries)
