# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers' authored mesh data, file and collection contracts, and named/translated operator calls."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import struct
import tempfile
import traceback
import wave
from pathlib import Path
from unittest.mock import patch

import bmesh
import bpy

import qa_look  # noqa: E402
from angelo_agent import feature_guide, helpers_files, helpers_reports, helpers_tidy, helpers_tidy_data  # noqa: E402
from angelo_agent.helpers_spec import HelperError  # noqa: E402
from test_blender_helpers import add, fresh, select, world  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-helpers-data"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}}


def check(name, passed):
    REPORT["checks"][name] = bool(passed)


def refusal(operator, expected, **props):
    try:
        operator("EXEC_DEFAULT", **props)
    except RuntimeError as error:
        return expected in str(error)
    return False


def mesh_object(name, points, edges=(), faces=()):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, edges, faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def keyed_and_weighted_points():
    fresh()
    # Four coincident pairs: one distinguished by a key, one by skin weights,
    # one by a vertex attribute, and one with redundant vertices in every layer.
    points = [(-3, 2, 0)] * 2 + [(-2, 4, 0)] * 2 + [(2, 3, 0)] * 2 + [(3, -2, 0)] * 2
    obj = mesh_object("Deformation samples", points)
    obj.shape_key_add(name="Basis")
    shape = obj.shape_key_add(name="Twist")
    shape.data[1].co.z = 1.3
    group = obj.vertex_groups.new(name="Skin")
    group.add([2], 0.15, 'REPLACE')
    group.add([3], 0.65, 'REPLACE')
    attr = obj.data.attributes.new("Density", 'FLOAT', 'POINT')
    attr.data[4].value, attr.data[5].value = 3, 5
    select([obj])
    status = bpy.ops.angelo.tidy_mesh()
    result = obj.data.vertices
    key = obj.data.shape_keys.key_blocks["Twist"]
    check("coincident_points_preserve_keys_weights_and_attributes",
          status == {"FINISHED"} and len(result) == 7 and
          sorted(round(point.co.z, 2) for point in key.data) == [0.0] * 6 + [1.3] and
          sorted(round(weight.weight, 2) for point in result for weight in point.groups) == [0.15, 0.65] and
          sorted(item.value for item in obj.data.attributes["Density"].data) == [0] * 5 + [3, 5])


def panel_intent():
    fresh()
    kinds = ("UV turn", "Seam", "Sharp", "Crease", "Deformation", "Weight", "Clean")
    points = [(i * 4 + x, y, 0) for i in range(len(kinds))
              for x, y in ((0, 0), (0.75, 0), (2.4, 0), (2, 1.8), (0, 1.3))]
    faces = [tuple(range(i, i + 5)) for i in range(0, len(points), 5)]
    guides = [(10, -2, 0), (10, -2, 0), (11, -3, 0)]
    n = len(points)
    obj = mesh_object("Folded lamp panels", points + guides, [(n, n + 1), (n + 1, n + 2)], faces)
    mesh = obj.data
    uv = mesh.uv_layers.new(name="Lightmap")
    for face in mesh.polygons:
        for loop in face.loop_indices:
            vertex = mesh.loops[loop].vertex_index
            x, y, _z = points[vertex]
            uv.uv[loop].vector = ((x - face.index * 4) / 3, y / 2)
            if vertex == 1:
                uv.uv[loop].vector.y = 0.4
    edge_indices = {frozenset(edge.vertices): edge.index for edge in mesh.edges}
    mesh.edges[edge_indices[frozenset((5, 6))]].use_seam = True
    mesh.edges[edge_indices[frozenset((10, 11))]].use_edge_sharp = True
    crease = mesh.attributes.new("crease_edge", 'FLOAT', 'EDGE')
    crease.data[edge_indices[frozenset((15, 16))]].value = 0.7
    # Mark one midpoint with a deformation keyed along the edge's normal, and one with a weight.
    obj.shape_key_add(name="Basis")
    obj.shape_key_add(name="Inflate").data[21].co.z = 0.35
    obj.vertex_groups.new(name="Fold").add([26], 0.4, 'REPLACE')

    select([obj])
    bpy.ops.angelo.tidy_mesh()
    sizes = [len(face.vertices) for face in mesh.polygons]
    check("dissolve_preserves_corner_features_and_deformation", sizes == [5] * 6 + [4])
    guides_after = [edge for edge in mesh.edges if all(mesh.vertices[i].co.y < 0 for i in edge.vertices)]
    check("loose_guide_edges_survive_merge_and_degenerate_steps", len(guides_after) == 2)
    uv = mesh.uv_layers["Lightmap"].uv
    check("uv_corner_and_edge_marks_survive", any(abs(uv[loop].vector.y - 0.4) < 1e-6
                                                 for loop in mesh.polygons[0].loop_indices) and
          any(edge.use_seam for edge in mesh.edges) and any(edge.use_edge_sharp for edge in mesh.edges) and
          any(abs(item.value - 0.7) < 1e-6 for item in mesh.attributes["crease_edge"].data))
    bpy.ops.angelo.tidy_mesh(loose=True)
    check("explicit_loose_step_removes_guide_edges",
          not any(vertex.co.y < 0 for vertex in mesh.vertices))


def weld_uv_islands():
    fresh()
    points = [(i + x, y, y * 0.3) for i in range(3) for x, y in ((0, 0), (1, 0), (1, 2), (0, 2))]
    obj = mesh_object("Split conveyor panels", points, faces=[tuple(range(i, i + 4)) for i in (0, 4, 8)])
    uv = obj.data.uv_layers.new(name="Panel atlas")
    for face in obj.data.polygons:
        for index in face.loop_indices:
            vertex = obj.data.loops[index].vertex_index
            x, y, _ = points[vertex]
            uv.uv[index].vector = ((x + (4 if face.index else 0)) / 8, y / 2)

    def corners():
        data = obj.data
        uv = data.uv_layers["Panel atlas"].uv
        return sorted((tuple(data.vertices[loop.vertex_index].co), tuple(uv[loop.index].vector)) for loop in data.loops)

    before = corners()
    select([obj])
    bpy.ops.angelo.tidy_mesh()
    check("weld_connects_split_edges_and_keeps_their_uv_islands",
          len(obj.data.polygons) == 3 and len(obj.data.vertices) == 8 and before == corners())


def split_normals_in_edit_mode():
    fresh()
    obj = mesh_object("Shaded trim", [(0, 0, 0), (1, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0)],
                      faces=[(0, 1, 2, 3, 4)])
    mesh = obj.data
    mesh.polygons[0].use_smooth = True
    mesh.normals_split_custom_set([(0.1, 0.3, 1), (0.7, 0.1, 1), (0, 0, 1), (0, 0, 1), (0, 0, 1)])
    before = [tuple(item.vector) for item in mesh.corner_normals]
    select([obj])
    object_refused = refusal(bpy.ops.angelo.tidy_mesh, "has custom split normals", clear_custom_normals=False)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bm = bmesh.from_edit_mesh(mesh)
    refused = refusal(bpy.ops.angelo.tidy_mesh, "has custom split normals", clear_custom_normals=False)
    check("custom_split_normals_protect_when_opt_out", object_refused and refused and len(bm.verts) == 5)
    bpy.ops.object.mode_set(mode="OBJECT")
    check("custom_split_normals_still_match_after_opt_out", mesh.has_custom_normals and
          all(max(abs(a - b) for a, b in zip(was, now.vector)) < 1e-5 for was, now in zip(before, mesh.corner_normals))
          and len(mesh.corner_normals) == len(before))

    # Default tidy_mesh clears custom split normals and tidies the straight-side point in Edit Mode.
    # Also verify an unselected sibling mesh in multi-object Edit Mode keeps its custom normals untouched.
    untouched = mesh_object("Untouched sibling", [(4, 0, 0), (5, 0, 0), (5, 1, 0), (4, 1, 0)], faces=[(0, 1, 2, 3)])
    untouched.data.polygons[0].use_smooth = True
    untouched.data.normals_split_custom_set([(0.2, 0.4, 1), (0.5, 0.1, 1), (0, 0, 1), (0, 0, 1)])
    untouched_before = [tuple(item.vector) for item in untouched.data.corner_normals]
    select([obj, untouched], obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bm_a = bmesh.from_edit_mesh(mesh)
    for v in bm_a.verts:
        v.select_set(True)
    for e in bm_a.edges:
        e.select_set(True)
    for f in bm_a.faces:
        f.select_set(True)
    bmesh.update_edit_mesh(mesh)
    res_edit = bpy.ops.angelo.tidy_mesh()
    in_edit = bpy.context.mode == "EDIT_MESH"
    bm = bmesh.from_edit_mesh(mesh)
    verts_after_edit = len(bm.verts)
    bpy.ops.object.mode_set(mode="OBJECT")
    check("custom_split_normals_cleared_in_edit_mode",
          "FINISHED" in res_edit and in_edit and not mesh.has_custom_normals and verts_after_edit == 4)
    check("unselected_edit_sibling_keeps_custom_normals", untouched.data.has_custom_normals and
          all(max(abs(a - b) for a, b in zip(was, now.vector)) < 1e-5
              for was, now in zip(untouched_before, untouched.data.corner_normals)))

    # A clean Object Mode mesh with custom normals is left untouched (no silent shading destruction).
    select([untouched], untouched)
    res_clean = bpy.ops.angelo.tidy_mesh()
    check("clean_mesh_keeps_custom_normals",
          "FINISHED" in res_clean and untouched.data.has_custom_normals and
          all(max(abs(a - b) for a, b in zip(was, now.vector)) < 1e-5
              for was, now in zip(untouched_before, untouched.data.corner_normals)))

    # A dirty hard-surface Object Mode mesh with custom split normals clears them AND keeps sharp creases.
    bent = mesh_object(
        "Hard crease panel",
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1, 0, 1), (1, 1, 1), (0.5, 0, 0)],
        faces=[(0, 6, 1, 2, 3), (1, 4, 5, 2)],
    )
    for poly in bent.data.polygons:
        poly.use_smooth = True
    # Face 0 faces +Z, face 1 faces +X; set crisp split normals along the shared (1, 2) crease edge.
    bent.data.normals_split_custom_set([(0, 0, 1)] * 5 + [(1, 0, 0)] * 4)
    select([bent], bent)
    receipt = helpers_tidy.tidy(bpy.context, [bent])
    entry = receipt["meshes"][0]
    sharp_attr = bent.data.attributes.get("sharp_edge")
    sharp_count = sum(1 for item in sharp_attr.data if item.value) if sharp_attr is not None else 0
    summary = helpers_reports.tidy_summary(receipt["meshes"])
    # Also test a CORNER FLOAT_VECTOR custom_normal mesh with NO pre-existing sharp_edge attribute:
    # preserve_hard_edges_from_custom_normals must detect the normal split and mark sharp_edge itself.
    bent_free = mesh_object(
        "Hard crease free",
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1, 0, 1), (1, 1, 1), (0.5, 0, 0)],
        faces=[(0, 6, 1, 2, 3), (1, 4, 5, 2)],
    )
    for poly in bent_free.data.polygons:
        poly.use_smooth = True
    cn_attr = bent_free.data.attributes.new("custom_normal", "FLOAT_VECTOR", "CORNER")
    for item, vec in zip(cn_attr.data, [(0, 0, 1)] * 5 + [(1, 0, 0)] * 4):
        item.vector = vec
    select([bent_free], bent_free)
    receipt_free = helpers_tidy.tidy(bpy.context, [bent_free])
    entry_free = receipt_free["meshes"][0]
    sharp_free = bent_free.data.attributes.get("sharp_edge")
    sharp_free_count = sum(1 for item in sharp_free.data if item.value) if sharp_free is not None else 0
    check("dirty_object_mode_clears_normals_and_preserves_sharp_crease",
          not bent.data.has_custom_normals and len(bent.data.vertices) == 6 and
          entry["custom_normals_before"] and not entry["custom_normals_after"] and
          entry["custom_normals_cleared"] and sharp_count >= 1 and
          "cleared custom normals" in summary.lower() and
          not helpers_tidy_data.has_custom_normals(bent_free.data) and
          entry_free["hard_edges_preserved"] >= 1 and sharp_free_count >= 1)

    # Blender 5.3 free FLOAT_VECTOR custom_normal (POINT domain): clearing on dirty mesh + exact rollback fidelity.
    free_obj = mesh_object(
        "Free normal panel",
        [(0, 0, 0), (0.5, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        faces=[(0, 1, 2, 3, 4)],
    )
    free_attr = free_obj.data.attributes.new("custom_normal", "FLOAT_VECTOR", "POINT")
    orig_vecs = [(0.0, 0.2, 1.0), (0.1, 0.1, 1.0), (0.2, 0.0, 1.0), (0.0, 0.0, 1.0), (-0.1, 0.0, 1.0)]
    for item, vec in zip(free_attr.data, orig_vecs):
        item.vector = vec
    snap = helpers_tidy_data.snapshot_custom_normals(free_obj.data)
    helpers_tidy_data.clear_split_normals(free_obj.data)
    helpers_tidy_data.restore_custom_normals(free_obj.data, snap)
    restored = free_obj.data.attributes.get("custom_normal")
    rollback_ok = (restored is not None and restored.data_type == "FLOAT_VECTOR" and restored.domain == "POINT" and
                   all(max(abs(a - b) for a, b in zip(vec, item.vector)) < 1e-5
                       for vec, item in zip(orig_vecs, restored.data)))
    select([free_obj], free_obj)
    free_receipt = helpers_tidy.tidy(bpy.context, [free_obj])
    check("free_float_vector_custom_normals_clear_and_rollback",
          rollback_ok and not helpers_tidy_data.has_custom_normals(free_obj.data) and
          len(free_obj.data.vertices) == 4 and free_receipt["meshes"][0]["custom_normals_cleared"])


def _media(folder):
    props = folder / "shared assets"
    props.mkdir()
    image = bpy.data.images.new("Backdrop source", 2, 2)
    image.filepath_raw = str(props / "backdrop.png")
    image.save()
    bpy.data.images.remove(image)
    with wave.open(str(props / "room.wav"), "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0" * 160)
    library_obj = add("cone", "Linked bollard")
    bpy.data.libraries.write(str(props / "Street.blend"), {library_obj})
    bpy.data.objects.remove(library_obj, do_unlink=True)
    with bpy.data.libraries.load(str(props / "Street.blend"), link=True) as (_source, target):
        target.objects = ["Linked bollard"]
    linked = target.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    linked.library.filepath = "//shared assets/Street.blend"
    image = bpy.data.images.load(str(props / "backdrop.png"))
    image.filepath, image.use_fake_user = "//shared assets/backdrop.png", True
    sound = bpy.data.sounds.load(str(props / "room.wav"))
    sound.filepath, sound.use_fake_user = "//shared assets/room.wav", True
    return image, sound


def reopen_version():
    scene = fresh()
    with tempfile.TemporaryDirectory(prefix="angelo-version-", dir=OUT) as directory:
        folder = Path(directory).resolve()
        working = folder / "Evening street.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(working))
        image, sound = _media(folder)
        source_names = image.name, sound.name
        cache = mesh_object("Cache reader", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], faces=[(0, 1, 2)])
        coordinates = [coordinate for vertex in cache.data.vertices for coordinate in vertex.co]
        (folder / "shared assets" / "pose.mdd").write_bytes(struct.pack(">iif9f", 1, 3, 0.0, *coordinates))
        modifier = cache.modifiers.new("External take", 'MESH_CACHE')
        modifier.cache_format = 'MDD'
        modifier.filepath = "//shared assets/pose.mdd"
        scene.render.filepath = "//renders/shot-"
        compositor = bpy.data.node_groups.new("Version outputs", "CompositorNodeTree")
        scene.compositing_node_group = compositor
        output = compositor.nodes.new("CompositorNodeOutputFile")
        output.directory = "//renders/passes/"
        paths = [image.filepath, sound.filepath, modifier.filepath, scene.render.filepath, output.directory]
        check("save_version_runs_from_the_operator", bpy.ops.angelo.save_version() == {"FINISHED"})
        second = helpers_files.save_version()
        versions = folder / "Evening street versions"
        expected = ["Evening street v001.blend", "Evening street v002.blend"]
        check("save_version_keeps_working_path_and_relative_values", bpy.data.filepath == str(working) and paths ==
              [image.filepath, sound.filepath, modifier.filepath, scene.render.filepath, output.directory])
        check("save_version_numbering_and_temporary_cleanup",
              sorted(entry.name for entry in versions.iterdir()) == expected and Path(second["version"]).name == expected[1])

        bpy.ops.wm.open_mainfile(filepath=str(versions / expected[0]), load_ui=False)
        image, sound = bpy.data.images[source_names[0]], bpy.data.sounds[source_names[1]]
        linked = bpy.context.scene.objects["Linked bollard"]
        modifier = bpy.context.scene.objects["Cache reader"].modifiers["External take"]
        tree = bpy.context.scene.compositing_node_group
        output = next(node for node in tree.nodes if node.type == 'OUTPUT_FILE')
        checks = {"library": (linked.library.filepath, folder / "shared assets/Street.blend"),
                  "image": (image.filepath, folder / "shared assets/backdrop.png"),
                  "sound": (sound.filepath, folder / "shared assets/room.wav"),
                  "cache": (modifier.filepath, folder / "shared assets/pose.mdd"),
                  "render_output": (bpy.context.scene.render.filepath, folder / "renders/shot-"),
                  "compositor_output": (output.directory, folder / "renders/passes")}
        for key, (value, original) in checks.items():
            check("reopened_copy_resolves_" + key, Path(bpy.path.abspath(value)).resolve() == original)
        check("reopened_copy_reads_link_and_image", len(linked.data.vertices) > 0 and image.size[:] == (2, 2))


def save_failures():
    fresh()
    with tempfile.TemporaryDirectory(prefix="angelo-version-failures-", dir=OUT) as directory:
        folder = Path(directory).resolve()
        project = folder / "project"
        project.mkdir()
        working = project / "Atrium.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(working))
        versions = project / "Atrium versions"
        elsewhere = folder / "elsewhere"
        elsewhere.mkdir()
        scene = bpy.context.scene
        scene.render.filepath = "//output/stills"

        try:
            versions.symlink_to(elsewhere, target_is_directory=True)
        except OSError as error:
            if os.name != "nt":
                raise
            REPORT["symlink_fixture_unavailable"] = str(error)
        else:
            check("versions_symlink_refused_before_saving", refusal(bpy.ops.angelo.save_version,
                  "The versions folder must be a real directory") and not list(elsewhere.iterdir()))
            versions.unlink()

        def partial(*, filepath, **options):
            assert Path(bpy.context.scene.render.filepath).resolve() == project / "output/stills"
            Path(filepath + "@").write_bytes(b"incomplete native write")
            raise OSError("injected write error")

        for label, inputs in (("working_cancel", {"save": lambda **kwargs: {"CANCELLED"}}),
                              ("copy_cancel", {"save_copy": lambda **kwargs: {"CANCELLED"}}),
                              ("partial_copy", {"save_copy": partial})):
            try:
                helpers_files.save_version(**inputs)
            except HelperError as error:
                check(label + "_leaves_no_version_or_partial", str(error) == "save_version_failed"
                      and not list(versions.iterdir()) and scene.render.filepath == "//output/stills")
            else:
                check(label + "_leaves_no_version_or_partial", False)

        real_link = os.link
        raced = []

        def concurrent_link(source, target, **options):
            if not raced:
                path = versions / Path(target).name
                path.write_bytes(b"other writer's complete file")
                raced.append(path)
            return real_link(source, target, **options)

        with patch.object(helpers_files.os, "link", concurrent_link):
            finished = Path(helpers_files.save_version()["version"])
        check("exclusive_publish_retries_and_preserves_winner", finished.name == "Atrium v002.blend" and
              raced[0].read_bytes() == b"other writer's complete file" and len(list(versions.iterdir())) == 2)


def collection(name, parent):
    child = bpy.data.collections.new(name)
    parent.children.link(child)
    return child


def move_to(obj, target):
    old = list(obj.users_collection)
    target.objects.link(obj)
    for owner in old:
        owner.objects.unlink(obj)


def collect_scene_memberships():
    scene = fresh()
    remote = bpy.data.scenes.new("Another file view")
    obj = add("cube", "Tool cart")
    second = add("cylinder", "Canister")
    local = collection("Workshop", scene.collection)
    foreign = collection("Maintenance", remote.collection)
    move_to(obj, local)
    foreign.objects.link(obj)
    select([obj, second], obj)
    result = bpy.ops.angelo.collect(name="Portable equipment")
    dest = bpy.data.collections["Portable equipment"]
    check("collect_moves_only_current_scene_memberships", result == {"FINISHED"} and
          dest in local.children[:] and set(dest.objects) == {obj, second} and
          set(obj.users_collection) == {foreign, dest} and set(second.users_collection) == {dest})

    shared = collection("Shared asset group", scene.collection)
    remote.collection.children.link(shared)
    shared.objects.link(second)
    select([obj, second], obj)
    before = set(bpy.data.collections), set(obj.users_collection), set(second.users_collection)
    denied = refusal(bpy.ops.angelo.collect, "Shared asset group is also used by another scene")
    check("collect_refuses_a_shared_collection_before_writes",
          denied and before == (set(bpy.data.collections), set(obj.users_collection), set(second.users_collection)))


def collect_read_only_memberships():
    scene = fresh()
    local = collection("Local work", scene.collection)
    lead = add("cone", "Editable lead")
    move_to(lead, local)
    reference = collection("Library dressing", scene.collection)
    prop = add("cube", "Imported actor")
    move_to(prop, reference)
    with tempfile.TemporaryDirectory(prefix="angelo-collect-", dir=OUT) as folder:
        path = Path(folder) / "props.blend"
        bpy.data.libraries.write(str(path), {reference})
        bpy.data.collections.remove(reference)
        bpy.data.objects.remove(prop, do_unlink=True)
        with bpy.data.libraries.load(str(path), link=True) as (_source, target):
            target.collections = ["Library dressing"]
        linked = target.collections[0]
        scene.collection.children.link(linked)
        imported = linked.objects[0]
        local.objects.link(imported)
        select([lead, imported], lead)
        before = (set(local.objects), set(linked.objects), set(bpy.data.collections))
        denied = refusal(bpy.ops.angelo.collect, "Library dressing is linked or read-only")
        check("linked_source_rejects_the_whole_move", denied and
              before == (set(local.objects), set(linked.objects), set(bpy.data.collections)))
        override = linked.override_create()
        scene.collection.children.unlink(linked)
        scene.collection.children.link(override)
        bpy.context.view_layer.update()
        select([lead, imported], imported)
        layer = bpy.context.view_layer
        layer.active_layer_collection = layer.layer_collection.children[override.name]
        before = set(bpy.data.collections), set(local.objects), set(override.objects)
        denied = refusal(bpy.ops.angelo.collect, "is a library override")
        check("override_destination_rejects_before_any_move",
              denied and before == (set(bpy.data.collections), set(local.objects), set(override.objects)))


def solo_identity():
    scene = fresh()
    root = scene.collection
    parent = collection("Booth", root)
    other = collection("Annex", root)
    target = collection("Lanterns", parent)
    other.children.link(target)  # Same Collection under a second parent.
    hidden = collection("Already hidden", root)
    lamp = add("cone", "Lamp")
    direct = add("cube", "Support post")
    kept = add("cube", "Shared counter")
    root_prop = add("cube", "Scene level prop")
    move_to(lamp, target)
    move_to(direct, parent)
    move_to(kept, parent)
    target.objects.link(kept)
    layer = bpy.context.view_layer
    layer.layer_collection.children[hidden.name].hide_viewport = True
    select([lamp], lamp)
    layer.active_layer_collection = layer.layer_collection.children[parent.name].children[target.name]
    bpy.ops.angelo.solo_collection()
    check("solo_hides_direct_ancestor_objects_and_other_path",
          direct.hide_get() and root_prop.hide_get() and not kept.hide_get() and
          layer.layer_collection.children[other.name].hide_viewport and lamp.visible_get())
    other.name, direct.name, layer.name = "Renamed annex", "Renamed post", "Renamed view"
    bpy.ops.angelo.solo_collection()
    check("solo_restores_renamed_identities_and_keeps_prior_hiding",
          not direct.hide_get() and not root_prop.hide_get() and not kept.hide_get() and
          not layer.layer_collection.children[other.name].hide_viewport and
          layer.layer_collection.children[hidden.name].hide_viewport)


def guide_example():
    fresh()
    lantern = add("cone", "Lantern", (3, -2, 4), (0.2, 0.4, 0.1), scale=(1.2, 0.8, 0.7))
    decoy = add("ico_sphere", "Selected decoy", (-2, 0, 3))
    select([decoy])
    before, decoy_location = world(lantern)[0], decoy.location.copy()
    expected = [(min(p[i] for p in before) + max(p[i] for p in before)) / 2 for i in (0, 1)]
    expected.append(min(p.z for p in before))
    entries, found = feature_guide.lookup(["helpers"])
    entry = next(item for item in entries["features"] if item["name"] == "helpers")
    code = entry["examples"][0]["arguments"]["code"]
    exec(compile(code, "<Quick Helpers feature guide>", "exec"), {})
    check("guide_calls_named_place_origin_through_the_operator", found == ["helpers"] and
          all(abs(a - b) < 1e-5 for a, b in zip(lantern.location, expected)) and
          decoy.location == decoy_location and max((a - b).length for a, b in zip(before, world(lantern)[0])) < 1e-5)


def japanese_refusal():
    fresh()
    if not bpy.app.build_options.international:
        REPORT["japanese_refusal_skipped"] = "Blender built without internationalization"
        return
    template = "No object named {name} in the current scene"
    japanese = "現在のシーンに「{name}」というオブジェクトはありません"
    locale = bpy.app.translations
    domain = "angelo_helpers_test_reports"
    # Exercise Blender's report translator while the actual locale catalogue is owned by a separate lane.
    locale.register(domain, {"ja_JP": {("Angelo", template): japanese}})
    try:
        with qa_look.look(language='ja_JP'):
            name = "路地の小道具"
            check("operator_reports_a_translated_named_refusal",
                  refusal(bpy.ops.angelo.place_origin, japanese.format(name=name), objects=json.dumps([name])))
    finally:
        locale.unregister(domain)


def main():
    try:
        for phase in (keyed_and_weighted_points, panel_intent, weld_uv_islands, split_normals_in_edit_mode,
                      reopen_version, save_failures, collect_scene_memberships, collect_read_only_memberships,
                      solo_identity, guide_example, japanese_refusal):
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["success"] = all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-data.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
