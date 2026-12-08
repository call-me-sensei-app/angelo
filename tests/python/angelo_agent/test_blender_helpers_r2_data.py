# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers transactions, indexed users, versioned disk bakes and collection data users."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bmesh
import bpy
from mathutils import Matrix

from angelo_agent import helpers_ops, helpers_tidy, wrapped_op_snapshots  # noqa: E402
from test_blender_helpers import OUT, add, fresh, select, world  # noqa: E402
from test_blender_helpers_data import collection, mesh_object, move_to, refusal  # noqa: E402
from test_blender_helpers_review import close, names  # noqa: E402

REPORT = {"phase": "start", "success": False, "checks": {}}
LOOSE_ONLY = dict(loose=True, merge=False, degenerate=False, duplicate_faces=False, straight=False, normals=False)


def check(name, passed):
    REPORT["checks"][name] = bool(passed)


def _loose_triangle(name):
    return mesh_object(name, [(3, -2, 1), (0, 0, 0), (2, 0, 0), (0, 1, 0)], faces=[(1, 2, 3)])


def weld_bridges():
    fresh()
    points = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0), (0, -2, 0)]
    for marked in (False, True):
        obj = mesh_object("Coarse edge against a split panel", points, faces=[(0, 1, 2, 3, 4), (0, 5, 2)])
        bridge = next(edge for edge in obj.data.edges if set(edge.vertices) == {0, 2})
        bridge.use_seam = marked
        select([obj])
        result = bpy.ops.angelo.tidy_mesh(merge=False, degenerate=False, normals=False)
        open_faces = sum(len(face.vertices) for face in obj.data.polygons)
        check("straight_point_bridge_" + ("keeps_marked_edge" if marked else "joins_plain_edge"),
              result == {"FINISHED"} and len(obj.data.vertices) == (6 if marked else 5)
              and open_faces == (8 if marked else 7) and any(edge.use_seam for edge in obj.data.edges) == marked)

    # The same remapped ring must keep distinct UV data when it would lose an entire face.
    duplicate = mesh_object("Coincident authored panels", points[2:] + points[2:],
                            faces=[(0, 1, 2), (4, 5, 6)])
    uv = duplicate.data.uv_layers.new(name="Two paint islands")
    for face in duplicate.data.polygons:
        for loop in face.loop_indices:
            uv.uv[loop].vector = (face.index * 0.5, loop % 3 * 0.25)
    select([duplicate])
    assert bpy.ops.angelo.tidy_mesh() == {"FINISHED"}
    check("weld_does_not_discard_a_face_with_different_corner_data", len(duplicate.data.polygons) == 2
          and {item.vector.x for item in duplicate.data.uv_layers.active.uv} == {0.0, 0.5})


def _state(obj):
    mesh = obj.data
    if mesh.is_editmode:
        bm = bmesh.from_edit_mesh(mesh)
        layer = bm.loops.layers.uv.active
        return (mesh.session_uid, [(tuple(v.co), v.select, v.hide) for v in bm.verts],
                [[(tuple(loop.vert.co), tuple(loop[layer].uv)) for loop in face.loops] for face in bm.faces],
                [tuple(item.co) for item in bm.select_history if isinstance(item, bmesh.types.BMVert)])
    return (mesh.session_uid, [tuple(v.co) for v in mesh.vertices], [tuple(face.vertices) for face in mesh.polygons])


def tidy_transaction():
    for edit in (False, True):
        fresh()
        first, second = (_loose_triangle(name) for name in ("Loose first", "Loose second"))
        second.location.x = 5
        for obj in (first, second):
            uv = obj.data.uv_layers.new(name="Authored triangle")
            for i, point in enumerate(uv.uv):
                point.vector = (i * 0.25, (2 - i) * 0.125)
        select([first, second], first)
        mode = "edit" if edit else "object"
        if edit:
            assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
            bpy.ops.mesh.select_all(action="SELECT")
            bm = bmesh.from_edit_mesh(first.data)
            bm.verts.ensure_lookup_table()
            bm.select_history.add(bm.verts[2])
        before = [_state(obj) for obj in (first, second)]
        write = helpers_tidy.write_mesh
        written = []

        def injected(mesh, bm):
            write(mesh, bm)
            written.append(mesh.session_uid)
            if len(written) == 2:
                raise RuntimeError("injected failure after the second write")

        with patch.object(helpers_tidy, "write_mesh", injected):
            denied = refusal(bpy.ops.angelo.tidy_mesh, "injected failure after the second write",
                              objects=names(first, second), **LOOSE_ONLY)
        check("tidy_restores_both_meshes_after_second_write_" + mode, denied and written == [
            first.data.session_uid, second.data.session_uid, second.data.session_uid, first.data.session_uid]
            and [_state(obj) for obj in (first, second)] == before)
        if edit:
            bpy.ops.mesh.select_all(action="DESELECT")
            bm = bmesh.from_edit_mesh(first.data)
            next(v for v in bm.verts if not v.link_edges).select_set(True)
        result = bpy.ops.angelo.tidy_mesh(objects=names(first, second), **LOOSE_ONLY)
        check("tidy_can_retry_and_preserves_mesh_ids_" + mode, result == {"FINISHED"}
              and len(_state(first)[1]) == 3 and len(_state(second)[1]) == (4 if edit else 3)
              and [_state(obj)[0] for obj in (first, second)] == [snapshot[0] for snapshot in before])
        if edit:
            bpy.ops.object.mode_set(mode="OBJECT")

    fresh()
    first, second = (_loose_triangle(name) for name in ("Eligible first", "Unreadable data"))
    second.data.attributes.new("UV-like point data", "FLOAT2", "POINT")
    check("a_late_planning_refusal_never_publishes_an_earlier_cleanup", refusal(bpy.ops.angelo.tidy_mesh,
          "cannot check the UV-like point data attribute", objects=names(first, second), **LOOSE_ONLY)
          and len(first.data.vertices) == 4 and len(second.data.vertices) == 4)


def tidy_scope_and_units():
    scene = fresh()
    local, other = (_loose_triangle(name) for name in ("Local mesh", "Foreign mesh"))
    foreign = bpy.data.scenes.new("Separate membership")
    move_to(other, foreign.collection)
    select([local])
    with bpy.context.temp_override(selected_objects=[local, other]):
        denied = refusal(bpy.ops.angelo.tidy_mesh, "in the current scene", objects="[]", **LOOSE_ONLY)
    check("selection_fallback_checks_scene_before_tidy", denied and len(local.data.vertices) == len(other.data.vertices) == 4)

    excluded = collection("Excluded in this layer", scene.collection)
    local_excluded = _loose_triangle("View layer excluded")
    move_to(local_excluded, excluded)
    bpy.context.view_layer.layer_collection.children[excluded.name].exclude = True
    with bpy.context.temp_override(selected_objects=[local, local_excluded]):
        denied = refusal(bpy.ops.angelo.tidy_mesh, "outside the current view layer", objects="[]", **LOOSE_ONLY)
    check("selection_fallback_checks_the_view_layer", denied and len(local_excluded.data.vertices) == 4)

    outside = _loose_triangle("Not being edited")
    select([local])
    assert bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}
    check("named_edit_mode_call_can_only_tidy_the_edit_set", refusal(bpy.ops.angelo.tidy_mesh,
          "outside the current mesh edit set", objects=names(local, outside), **LOOSE_ONLY)
          and len(outside.data.vertices) == 4 and len(bmesh.from_edit_mesh(local.data).verts) == 4)
    bpy.ops.object.mode_set(mode="OBJECT")

    shared = bpy.data.objects.new("Unselected linked copy", local.data)
    scene.collection.objects.link(shared)
    check("tidy_does_not_modify_an_unselected_mesh_user", refusal(bpy.ops.angelo.tidy_mesh, "shares its mesh",
          objects=names(local), **LOOSE_ONLY) and shared.data == local.data and len(shared.data.vertices) == 4)

    samples = mesh_object("Nonuniform mirrored weld distances", [(0, 0, 0), (0.00005, 0, 0), (0, 2, 0),
                          (0, 2.0003, 0), (0, 4, 0), (0, 4, 0.00004)])
    samples.scale = (10, 0.2, -3)
    assert bpy.ops.angelo.tidy_mesh(objects=names(samples)) == {"FINISHED"}
    check("tidy_measures_separation_on_all_world_axes", len(samples.data.vertices) == 5
          and sum(vertex.co.y < 1 for vertex in samples.data.vertices) == 2
          and sum(1 < vertex.co.y < 3 for vertex in samples.data.vertices) == 1)
    sliver = mesh_object("Thin only in the world metric", [(0, 0, 0), (1, 0, 0), (2, 0.002, 0)],
                         faces=[(0, 1, 2)])
    sliver.scale = (4, 0.02, 1)
    assert bpy.ops.angelo.tidy_mesh(objects=names(sliver), merge=False, straight=False, normals=False) == {"FINISHED"}
    check("tidy_dissolves_a_plain_nonuniform_sliver_with_long_edges", not sliver.data.polygons)
    scene.unit_settings.system, scene.unit_settings.scale_length = "METRIC", 0.01
    units = mesh_object("Centimetre scene weld distance", [(0, 0, 0), (0.005, 0, 0), (0.03, 0, 0)])
    assert bpy.ops.angelo.tidy_mesh(objects=names(units)) == {"FINISHED"}
    check("tidy_distance_is_in_metres_in_a_scaled_scene", len(units.data.vertices) == 2)


def wide_weld_metric():
    fresh()
    merge_only = dict(LOOSE_ONLY, loose=False, merge=True, distance=0.0001)
    vertices = [(1048576, 0, 0), (0, 0, 0), (0.0005, 0, 0)]
    extent = mesh_object("Wide nonuniform wire points", vertices)
    extent.scale = (1, 2, 1)
    before = {tuple(v.co) for v in extent.data.vertices}
    assert bpy.ops.angelo.tidy_mesh(objects=names(extent), **merge_only) == {"FINISHED"}
    check("far_first_point_cannot_erase_nearby_separation", {tuple(v.co) for v in extent.data.vertices} == before)

    parent = bpy.data.objects.new("Nonuniform parent", None)
    bpy.context.scene.collection.objects.link(parent)
    parent.scale = (2, 0.5, 1)
    distant = mesh_object("Million-metre cluster", [(1e6, -1e6, 0), (1e6, 0, 0), (1e6, 0.0005, 0),
                                                    (1e6, 0.00053, 0)])
    distant.parent = parent
    distant.rotation_euler.z = 1.0
    bpy.context.view_layer.update()
    stretch = distant.matrix_world.to_3x3().col[1].length
    assert stretch * 0.0005 > merge_only["distance"] > stretch * 0.00003
    assert bpy.ops.angelo.tidy_mesh(objects=names(distant), **merge_only) == {"FINISHED"}
    remaining = sorted(v.co.y for v in distant.data.vertices)
    check("sheared_cluster_at_a_million_metres_welds_only_the_close_pair",
          len(remaining) == 3 and remaining[:2] == [-1e6, 0] and 0.00049 < remaining[-1] < 0.00054)


def cancellation_in_weld_metric():
    fresh()
    parent = bpy.data.objects.new("Affine frame", None)
    bpy.context.scene.collection.objects.link(parent)
    cases = (
        ("review_shear", 2.0 ** 60, 2.0 ** -80, 2.0 ** -30, 2.0 ** -22, False),
        ("held_out_shear", -(2.0 ** 50), 2.0 ** -71, 2.0 ** -28, 2.0 ** -23, False),
        ("near_threshold_inside", 2.0 ** 55, 7 * 2.0 ** -80, 2.0 ** -26, 2.0 ** -22, True),
    )
    for label, shear, small, stretch, distance, weld in cases:
        obj = mesh_object(label, [(small, 0, 0), (1, 1, 1)])
        obj.parent = parent
        # Parent inverse stores the full affine transform without TRS decomposition.
        matrix = Matrix(((shear, 0, -shear, 0), (0, stretch, 0, 0),
                         (0, 0, stretch, 0), (0, 0, 0, 1)))
        obj.matrix_parent_inverse = matrix
        bpy.context.view_layer.update()
        assert obj.matrix_world == matrix and obj.data.vertices[0].co.x == small
        options = dict(LOOSE_ONLY, loose=False, merge=True, distance=distance)
        assert bpy.ops.angelo.tidy_mesh(objects=names(obj), **options) == {"FINISHED"}
        check(label, len(obj.data.vertices) == (1 if weld else 2))


def tidy_snapshot():
    scene = fresh()
    obj = add("cube", "Closed frame with a loose point", (2, -1, 3))
    uid = obj.data.session_uid
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        bm.verts.new((3, 4, 5))
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()
    select([obj])
    declaration = next(item for item in helpers_ops.WRAPPED_OPS if item["kind"] == "tidy_mesh")
    context = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, owned_ids=())
    facts = declaration["facts"]
    before = wrapped_op_snapshots.take(context, obj, {}, extra=facts)
    assert before["tidy_geometry"][obj.name]["mesh"]["loose_parts"] == 1
    assert bpy.ops.angelo.tidy_mesh(objects="[]", **LOOSE_ONLY) == {"FINISHED"}
    after = wrapped_op_snapshots.take(context, obj, {}, before=before, extra=facts)
    check("wrapped_tidy_accepts_real_cleanup_on_the_original_surface",
          all(item["passed"] for item in declaration["checks"](LOOSE_ONLY, before, after))
          and obj.data.session_uid == uid and len(obj.data.vertices) == 8)

    bm = bmesh.new()
    try:
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.75)
        bm.to_mesh(obj.data)
    finally:
        bm.free()
    obj.data.update()
    replaced = wrapped_op_snapshots.take(context, obj, {}, before=before, extra=facts)
    mesh = replaced["tidy_geometry"][obj.name]["mesh"]
    assert mesh["identity"] == uid and mesh["open_edges"] == mesh["loose_parts"] == 0
    (result,) = declaration["checks"](LOOSE_ONLY, before, replaced)
    check("wrapped_tidy_rejects_an_unrelated_closed_surface_in_the_same_mesh",
          not result["passed"] and "surface coverage" in result["detail"])


def tidy_point_snapshot():
    scene = fresh()
    obj = mesh_object("Loose point weld evidence", [(0, 0, 0), (0.00001, 0, 0), (2, 0, 0)])
    select([obj])
    declaration = next(item for item in helpers_ops.WRAPPED_OPS if item["kind"] == "tidy_mesh")
    context = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, owned_ids=())
    options = dict(LOOSE_ONLY, loose=False, merge=True)

    def snapshot(before=None):
        return wrapped_op_snapshots.take(context, obj, {}, before=before, extra=declaration["facts"])

    before = snapshot()
    assert before["tidy_geometry"][obj.name]["mesh"]["doubled_points"] == 1
    assert bpy.ops.angelo.tidy_mesh(objects=names(obj), **options) == {"FINISHED"}
    after = snapshot(before)
    assert len(obj.data.vertices) == 2 and not len(obj.data.edges) and not len(obj.data.polygons)
    check("wrapped_tidy_accepts_weld_on_points_only",
          all(item["passed"] for item in declaration["checks"](options, before, after)))
    next(vertex for vertex in obj.data.vertices if vertex.co.x > 1).co.x = 3
    obj.data.update()
    check("wrapped_tidy_rejects_unrelated_point_in_same_mesh",
          not all(item["passed"] for item in declaration["checks"](options, before, snapshot(before))))


def tidy_bindings():
    scene = fresh()
    source = _loose_triangle("Bound mesh")
    handle = bpy.data.objects.new("Hook handle", None)
    scene.collection.objects.link(handle)
    hook = source.modifiers.new("Indexed hook", "HOOK")
    hook.object = handle
    hook.vertex_indices_set([1])
    check("tidy_refuses_a_real_hook_index", refusal(bpy.ops.angelo.tidy_mesh, "Indexed hook depends on the topology",
          objects=names(source), **LOOSE_ONLY) and tuple(hook.vertex_indices) == (1,) and len(source.data.vertices) == 4)
    source.modifiers.remove(hook)
    handle.parent = source
    handle.parent_type = "VERTEX_3"
    handle.parent_vertices = (1, 2, 3)
    check("tidy_refuses_a_three_vertex_parent", refusal(bpy.ops.angelo.tidy_mesh, "Hook handle depends on the topology",
          objects=names(source), **LOOSE_ONLY) and tuple(handle.parent_vertices) == (1, 2, 3))
    handle.parent = None

    target = add("plane", "Surface cage", size=12)
    source.location.z = 0.12
    select([source])
    binding = source.modifiers.new("Stored Surface Deform bind", "SURFACE_DEFORM")
    binding.target = target
    assert bpy.ops.object.surfacedeform_bind(modifier=binding.name) == {"FINISHED"} and binding.is_bound
    for obj in (source, target):
        check("tidy_protects_surface_deform_" + obj.name, refusal(bpy.ops.angelo.tidy_mesh,
              "Stored Surface Deform bind depends on the topology", objects=names(obj), **LOOSE_ONLY)
              and binding.is_bound and len(source.data.vertices) == 4)


def _bake(obj, path, *, custom):
    tree = bpy.data.node_groups.new(obj.name + " Bake", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inputs, bake, outputs = (tree.nodes.new(kind) for kind in ("NodeGroupInput", "GeometryNodeBake", "NodeGroupOutput"))
    tree.links.new(inputs.outputs[0], bake.inputs[0])
    tree.links.new(bake.outputs[0], outputs.inputs[0])
    mod = obj.modifiers.new("Disk cache", "NODES")
    mod.node_group = tree
    mod.bake_directory, mod.bake_target = path, "DISK"
    select([obj])
    bpy.context.view_layer.update()
    settings = mod.bakes[0]
    settings.bake_mode, settings.bake_target = "STILL", "DISK"
    settings.use_custom_path = custom
    if custom:
        settings.directory = path
    assert bpy.ops.object.geometry_node_bake_single(session_uid=obj.session_uid, modifier_name=mod.name,
                                                    bake_id=settings.bake_id) == {"FINISHED"}
    return mod, settings.bake_id


def save_disk_bake_versions():
    fresh()
    for execution in ("EXEC_DEFAULT", "INVOKE_DEFAULT"):
        try:
            bpy.ops.angelo.save_version(execution)
        except RuntimeError as error:
            denied = "Save the file first" in str(error)
        else:
            denied = False
        check("unsaved_file_has_one_clear_refusal_" + execution, denied and not bpy.data.filepath)

    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        folder = Path(directory).resolve() / "Shot {draft}"
        folder.mkdir()
        working = folder / "Gantry {day}.blend"
        assert bpy.ops.wm.save_as_mainfile(filepath=str(working)) == {"FINISHED"}
        parent = add("cube", "Modifier directory", location=(0, 0, 0))
        override = add("cone", "Node directory", location=(5, 0, 0))
        default, custom = "//bakes/{blend_name}", "{blend_dir_lib}overrides/{{literal}}/{blend_name_lib}"
        first, bake_id = _bake(parent, default, custom=False)
        second, _ = _bake(override, custom, custom=True)
        first_dir = folder / "bakes" / working.stem
        second_dir = folder / "overrides" / "{literal}" / working.stem
        check("fixtures_write_to_the_original_disk_bake_paths",
              all(list(path.glob("meta/*.json")) for path in (first_dir / str(bake_id), second_dir)))
        prior = {obj.name: world(obj)[0] for obj in (parent, override)}
        for obj in (parent, override):
            # A missing cache would fall through to this deliberately changed base mesh.
            obj.data.vertices[0].co.z += 2.0
            obj.data.update()
        check("save_does_not_change_the_working_templates", bpy.ops.angelo.save_version() == {"FINISHED"}
              and first.bake_directory == default and second.bakes[0].directory == custom)
        version = folder / (working.stem + " versions") / (working.stem + " v001.blend")
        assert bpy.ops.wm.open_mainfile(filepath=str(version), load_ui=False) == {"FINISHED"}
        parent, override = (bpy.context.scene.objects[name] for name in prior)
        first, second = parent.modifiers["Disk cache"], override.modifiers["Disk cache"]
        escape = bpy.path.template_escape
        check("reopened_version_preserves_both_bake_directories",
              Path(first.bake_directory) == Path(escape(str(first_dir))) and
              Path(second.bakes[0].directory) == Path(escape(str(second_dir))))
        check("reopened_version_reads_the_original_disk_bakes",
              all(close(world(obj)[0], prior[obj.name]) for obj in (parent, override)))

        scene = fresh()
        linked_working = folder / "Linked gantry.blend"
        assert bpy.ops.wm.save_as_mainfile(filepath=str(linked_working)) == {"FINISHED"}
        with bpy.data.libraries.load(str(working), link=True) as (_source, target):
            target.objects = ["Modifier directory"]
        scene.collection.objects.link(target.objects[0])
        check("version_refuses_a_linked_bake_whose_global_name_would_change", refusal(bpy.ops.angelo.save_version,
              "The linked bake on Modifier directory uses the working file") and
              not (folder / "Linked gantry versions").exists())


def save_project_bake_versions():
    fresh()
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        folder = Path(directory).resolve()
        working = folder / "Bridge shot.blend"
        project = folder / ".blender_project"
        project.mkdir()
        assert bpy.ops.wm.save_as_mainfile(filepath=str(working)) == {"FINISHED"}
        shared = folder / "Shared bakes"
        (project / "project.toml").write_text(
            'schema_version = 1\nname = "Bakes project"\n'
            '[[variables]]\nname = "blend_name"\ntype = "STRING"\nsubtype = "NONE"\nvalue = "Shared take"\n'
            '[[variables]]\nname = "blend_dir_lib"\ntype = "STRING"\nsubtype = "FILEPATH"\n'
            'value = "//Shared bakes"\n', encoding="utf-8")
        assert bpy.ops.wm.open_mainfile(filepath=str(working), load_ui=False) == {"FINISHED"}
        assert {var.name for var in bpy.data.project.variables} == {"blend_name", "blend_dir_lib"}
        deck = add("cube", "Baked bridge deck")
        arch = add("cone", "Baked bridge arch", location=(4, 0, 0))
        templates = ("//bakes/{blend_name}", "{blend_dir_lib}/overrides/{blend_name_lib}")
        first, bake_id = _bake(deck, templates[0], custom=False)
        second, _node_id = _bake(arch, templates[1], custom=True)
        first_dir, second_dir = folder / "bakes" / "Shared take", shared / "overrides" / working.stem
        # A custom bake path holds the cache itself; the modifier's directory adds the bake id (as above).
        missing = [str(path) for path in (first_dir / str(bake_id), second_dir) if not list(path.glob("meta/*.json"))]
        assert not missing, missing
        objects = (deck, arch)
        originals = {obj.name: world(obj)[0] for obj in objects}
        edited_z = {}
        for obj in objects:
            obj.data.vertices[0].co.z += 2
            edited_z[obj.name] = obj.data.vertices[0].co.z
            obj.data.update()
        assert bpy.ops.angelo.save_version() == {"FINISHED"}
        assert (first.bake_directory, second.bakes[0].directory) == templates
        version = folder / "Bridge shot versions" / "Bridge shot v001.blend"
        assert bpy.ops.wm.open_mainfile(filepath=str(version), load_ui=False) == {"FINISHED"}
        deck, arch = (bpy.context.scene.objects[name] for name in originals)
        check("working_name_and_library_directory_shadows_reopen_the_original_bakes",
              "{blend_name}" in deck.modifiers["Disk cache"].bake_directory
              and "{blend_dir_lib}" in arch.modifiers["Disk cache"].bakes[0].directory
              and all(obj.data.vertices[0].co.z == edited_z[obj.name] and close(world(obj)[0], originals[obj.name])
                      for obj in (deck, arch)))


def collection_consumers():
    scene = fresh()
    props = collection("Prop library", scene.collection)
    occupied = collection("Instance contents", props)
    prop = add("cube", "Instanced prop")
    move_to(prop, occupied)
    other = bpy.data.scenes.new("Stage with an instance")
    instance = bpy.data.objects.new("Nested remote instance", None)
    instance.instance_type, instance.instance_collection = "COLLECTION", props
    other.collection.objects.link(instance)
    select([prop])
    before = set(bpy.data.collections)
    check("collect_keeps_nested_membership_used_by_another_scene_instance", refusal(bpy.ops.angelo.collect,
          "Prop library supplies collection data to Nested remote instance")
          and set(bpy.data.collections) == before and set(prop.users_collection) == {occupied})

    fresh()
    scene = bpy.context.scene
    lead, collider = add("cube", "Lead"), add("cube", "Collider")
    workshop = collection("Workshop", scene.collection)
    inputs = collection("Collider inputs", scene.collection)
    move_to(lead, workshop)
    move_to(collider, inputs)
    workshop.objects.link(collider)
    mod = lead.modifiers.new("Flesh contact", "FLESH")
    mod.collection = inputs
    select([lead, collider], lead)
    before = set(bpy.data.collections), set(collider.users_collection)
    check("collect_keeps_a_modifier_collection_target", refusal(bpy.ops.angelo.collect,
          "Collider inputs supplies collection data to Lead")
          and before == (set(bpy.data.collections), set(collider.users_collection)))

    # A physics collection is owned by the Scene as well as linked in its tree.
    lead.modifiers.remove(mod)
    assert bpy.ops.rigidbody.world_add() == {"FINISHED"}
    scene.rigidbody_world.collection = inputs
    check("collect_distinguishes_physics_use_from_the_scene_link", refusal(bpy.ops.angelo.collect,
          "Collider inputs supplies collection data to " + scene.name)
          and set(collider.users_collection) == before[1])


def main():
    try:
        for phase in (weld_bridges, tidy_transaction, tidy_scope_and_units, wide_weld_metric, cancellation_in_weld_metric,
                      tidy_snapshot, tidy_point_snapshot,
                      tidy_bindings, save_disk_bake_versions, save_project_bake_versions, collection_consumers):
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["success"] = all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-r2-data.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
