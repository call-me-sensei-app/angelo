# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Team library and IP tools in the real app, against the in-process fake console (GUI suite).

Blender exports a textured cube as GLB, FBX, OBJ, USDC, USDA and USDZ. The
fake console serves each file to the real path
(Controller -> BlenderExecutor -> team_library_host -> team_library_import),
with its approval, worker download, checks, Undo step and read-back. USDZ
is refused before stage import. Hostile
variants prove the scrub: a non-embedded FBX texture leaves no image behind, a
GLB's scene extras never reach the scene, USD layers that reach outside the
file are refused, the FBX frame rate never changes the scene, and scripted
drivers on imported datablocks are removed. Saves upload a scene object as GLB
with a WebP thumbnail, an angelo_view image and a Media Studio asset, with
provenance. Discovery hides the family while signed out. No real console,
provider or account is used; nothing is billed. The Windows attachment
witness has its own entry point, ``test_blender_team_attachment_windows.py``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import os
import struct
import sys
import tempfile
import time
import traceback
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import addon_utils
import bpy

assert not bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-team-library-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import ui  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
bpy.context.preferences.view.show_splash = False

from angelo_agent import blender_tools, studio, team_library_access, team_library_import  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.team_account import TeamAccount  # noqa: E402
from angelo_agent.team_library_spec import ITEM_PROPERTY, TEAM_NAMES  # noqa: E402
from fake_team_console import FakeConsole  # noqa: E402

REPORT = OUT / "team-library-qa.json"
state = {"phase": "boot", "checks": {}, "fixture": "In-process fake console; no real service or paid call", "success": False}
FIXTURES = OUT / "fixtures"


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = next(a for a in window().screen.areas if a.type == 'VIEW_3D')
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def override():
    area, region = view3d()
    return bpy.context.temp_override(window=window(), area=area, region=region)


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if not value and detail is not None:
        state.setdefault("details", {})[name] = detail


def sign_in(console):
    account = TeamAccount(console.url)
    url = account.begin_sign_in(device="QA computer")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(console.callback(url), timeout=5):  # The allow screen's redirect (code, state, iss).
        pass
    deadline = time.monotonic() + 10
    while not account.view().signed_in and time.monotonic() < deadline:
        time.sleep(0.02)
    assert account.view().signed_in, "fake sign-in failed"
    return account


def export_fixtures():
    """Blender's own exporters write the files the fake console serves."""
    scene = bpy.context.scene
    with override():
        bpy.ops.mesh.primitive_cube_add(size=2)
    cube = bpy.context.view_layer.objects.active
    cube.name = "QA_Box"
    image = bpy.data.images.new("QA_Tex", 8, 8, alpha=False)
    image.filepath_raw, image.file_format = str(FIXTURES / "qa_tex.png"), 'PNG'
    image.save()
    material = bpy.data.materials.new("QA_Material")
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    surface = material.node_tree.nodes["Principled BSDF"]
    material.node_tree.links.new(node.outputs["Color"], surface.inputs["Base Color"])
    cube.data.materials.append(material)
    scene.render.fps = 30  # The FBX records it; importing must not change the scene's own rate.
    files = {}
    with override():
        for obj in bpy.context.view_layer.objects:
            obj.select_set(obj == cube)
        bpy.ops.export_scene.gltf(filepath=str(FIXTURES / "box.glb"), export_format='GLB', use_selection=True)
        cube.keyframe_insert(data_path="location", frame=1)
        cube.location.x = 2
        cube.keyframe_insert(data_path="location", frame=9)
        bpy.ops.export_scene.gltf(filepath=str(FIXTURES / "animated.glb"), export_format='GLB', use_selection=True)
        cube.animation_data_clear()
        cube.location.x = 0
        bpy.ops.export_scene.fbx(filepath=str(FIXTURES / "box.fbx"), use_selection=True, path_mode='COPY',
                                 embed_textures=True)
        bpy.ops.export_scene.fbx(filepath=str(FIXTURES / "stripped.fbx"), use_selection=True, path_mode='STRIP')
        assert bpy.ops.wm.usd_export(filepath=str(FIXTURES / "stock-textured.usda"), selected_objects_only=True,
                                     export_materials=True, export_textures_mode='NEW') == {'FINISHED'}
        assert bpy.ops.wm.usd_export(filepath=str(FIXTURES / "stock-textured.usdz"), selected_objects_only=True,
                                     export_materials=True, export_textures_mode='NEW',
                                     usdz_downscale_size='KEEP') == {'FINISHED'}
        # A texture path naming an existing file outside the model's folder (Codex review of ref-attach -v18, M1).
        outside = FIXTURES.parent / "outside-the-download"
        outside.mkdir(parents=True, exist_ok=True)
        image.filepath_raw = str(outside / "qa_secret.png")
        image.save()
        alpha = bpy.data.images.new("QA_Alpha", 6, 4, alpha=True)
        alpha.filepath_raw, alpha.file_format = str(outside / "qa_alpha.png"), 'PNG'
        alpha.save()
        opacity = material.node_tree.nodes.new("ShaderNodeTexImage")
        opacity.image = alpha
        material.node_tree.links.new(opacity.outputs["Alpha"], surface.inputs["Alpha"])
        bpy.ops.export_scene.fbx(filepath=str(FIXTURES / "absolute.fbx"), use_selection=True, path_mode='ABSOLUTE')
        material.node_tree.nodes.remove(opacity)
        bpy.data.images.remove(alpha)
        # No RelativeFilename (renamed, same length): the importer then opens FileName, the absolute path itself.
        crafted = (FIXTURES / "absolute.fbx").read_bytes().replace(b"\x10RelativeFilename", b"\x10XelativeFilename")
        (FIXTURES / "absolute.fbx").write_bytes(crafted)
        if team_library_import.importer_available("obj"):
            bpy.ops.wm.obj_export(filepath=str(FIXTURES / "box.obj"), export_selected_objects=True)
        if team_library_import.importer_available("usdc"):
            for suffix in ("usdc", "usda"):
                bpy.ops.wm.usd_export(filepath=str(FIXTURES / ("box." + suffix)), selected_objects_only=True,
                                      export_materials=False, convert_world_material=False)
            bpy.ops.wm.usd_export(filepath=str(FIXTURES / "box.usdz"), selected_objects_only=True,
                                  export_materials=True)
    files["two-textures.fbx"] = export_same_filename_fbx(cube, material, node, image)
    scene.render.fps = 24
    for name in ("box.glb", "animated.glb", "box.fbx", "stripped.fbx", "absolute.fbx", "box.obj", "box.usdc", "box.usda", "box.usdz"):
        if (FIXTURES / name).exists():
            files[name] = (FIXTURES / name).read_bytes()
    bpy.data.objects.remove(cube)
    bpy.data.materials.remove(material)
    bpy.data.images.remove(image)
    return files


def export_same_filename_fbx(cube, material, node, image):
    """Embed separate material textures and one second socket on the same material."""
    original = image.filepath_raw
    image.filepath_raw = str(FIXTURES / "warm.png")
    image.save()
    cool = bpy.data.images.new("QA Cool Image", 6, 4, alpha=False)
    cool.file_format, cool.filepath_raw = 'PNG', str(FIXTURES / "cool.png")
    cool.save()
    finish = material.copy()
    finish.name = "QA Cool Material"
    finish.node_tree.nodes[node.name].image = cool
    grain = bpy.data.images.new("QA Grain Image", 4, 6, alpha=False)
    grain.file_format, grain.filepath_raw = 'PNG', str(FIXTURES / "grain.png")
    grain.save()
    roughness = material.node_tree.nodes.new("ShaderNodeTexImage")
    roughness.image = grain
    surface = material.node_tree.nodes["Principled BSDF"]
    material.node_tree.links.new(roughness.outputs["Color"], surface.inputs["Roughness"])
    cube.data.materials.append(finish)
    for face in cube.data.polygons:
        face.material_index = face.index % 2
    path = FIXTURES / "two-textures.fbx"
    with override():
        bpy.ops.export_scene.fbx(filepath=str(path), use_selection=True, path_mode='COPY', embed_textures=True)
    data = path.read_bytes()
    assert data.count(b"warm.png") >= 2 and data.count(b"cool.png") >= 2
    state["expected_fbx_textures"] = sorted(
        (name, socket, hashlib.sha256(Path(texture.filepath_raw).read_bytes()).hexdigest())
        for name, socket, texture in ((material.name, "Base Color", image), (material.name, "Roughness", grain),
                                      (finish.name, "Base Color", cool)))
    path.unlink()
    Path(image.filepath_raw).unlink()
    Path(cool.filepath_raw).unlink()
    Path(grain.filepath_raw).unlink()
    image.filepath_raw = original
    bpy.data.materials.remove(finish)
    bpy.data.images.remove(cool)
    material.node_tree.nodes.remove(roughness)
    bpy.data.images.remove(grain)
    return data.replace(b"warm.png", b"same.png").replace(b"cool.png", b"same.png")


def packed_bindings(item_id):
    """Source-independent packed bytes by material and destination socket."""
    bindings = set()
    materials = {material for obj in window().scene.objects if obj.get(ITEM_PROPERTY) == item_id and obj.type == 'MESH'
                 for material in obj.data.materials if material and material.use_nodes}
    for material in materials:
        for link in material.node_tree.links:
            node = link.from_node
            if node.type == 'TEX_IMAGE' and node.image and node.image.packed_file:
                digest = hashlib.sha256(node.image.packed_file.data).hexdigest()
                bindings.add((material.name, link.to_node.name, link.to_socket.identifier, digest))
    return sorted(bindings)


def check_packed_redo(item_id, case, collection):
    bindings = packed_bindings(item_id)
    with override():
        assert bpy.ops.ed.undo() == {'FINISHED'}
        check("undo_removes_packed_import_" + case, not packed_bindings(item_id) and collection not in bpy.data.collections
              and not any(obj.get(ITEM_PROPERTY) == item_id for obj in window().scene.objects))
        assert bpy.ops.ed.redo() == {'FINISHED'}
    check("redo_restores_packed_bindings_" + case, bool(bindings) and packed_bindings(item_id) == bindings)
    state.setdefault("packed_model_bindings", {})[item_id] = bindings


def edit_glb(glb, edit):
    """Keep the exported binary data and edit its JSON chunk."""
    length = struct.unpack_from("<I", glb, 12)[0]
    document = json.loads(glb[20:20 + length])
    edit(document)
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    rest = glb[20 + length:]
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + rest
    return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body


USDA_TEXTURED = (b'#usda 1.0\n(\n    defaultPrim = "Tri"\n)\n\ndef Mesh "Tri"\n{\n'
                 b'    int[] faceVertexCounts = [3]\n    int[] faceVertexIndices = [0, 1, 2]\n'
                 b'    point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]\n'
                 b'    def Shader "Texture"\n    {\n        uniform token info:id = "UsdUVTexture"\n'
                 b'        asset inputs:file = @textures/wood.png@\n    }\n}\n')
USDA_ESCAPES = (b'#usda 1.0\n(\n    subLayers = [@/private/etc/hosts.usda@]\n)\n', b'#usda 1.0\n\ndef Xform "A" (\n'
                b'    references = @../neighbor.usda@\n)\n{\n}\n', b'#usda 1.0\n\ndef Xform "A" (\n'
                b'    payload = @./other.usda@\n)\n{\n}\n')


class Session:
    def __init__(self, console):
        self.console, self.library = console, console.library
        self.controller = Controller(str(OUT / "chat"))
        self.controller.set_document(ui.document_key())
        self.controller.busy = True
        self.executor = BlenderExecutor(window())
        self.keys = 0

    def run(self, name, arguments, approve=False, timeout=60, label=None):
        """One call through the controller; its wall time (approval clicked at once) goes in the receipt."""
        self.keys += 1
        answers = []
        started = time.perf_counter()
        self.controller.request_tool("qa-%d" % self.keys, name, arguments, answers.append)
        self.controller.pump_tools(self.executor, self.controller.document)
        if approve and not answers:
            call = next(c for c in self.controller.pending.values() if c.name == name and c.approval)
            if name == "angelo_team_library_import":
                from angelo_agent import grant_guard
                chat_id = self.controller.state["id"]
                with mock.patch.dict(ui._controllers, {chat_id: self.controller}), override():
                    assert grant_guard.stand_in().approve(call_id=call.id, session_id=chat_id) == {'FINISHED'}
            else:
                self.controller.execute_tool(call, self.executor, self.controller.document)
        deadline = time.monotonic() + timeout
        while not answers and time.monotonic() < deadline:
            self.controller.pump_events()
            time.sleep(0.02)
        assert answers, "%s never finished" % name
        if label:
            state.setdefault("timings_ms", {})[label] = round((time.perf_counter() - started) * 1000, 1)
        return answers[0]

    def item(self, title, data, mime, file_name=None, **kwargs):
        """A library item as an upload would leave it: its file name ends with the format's extension."""
        identity = self.library.add_item(title, data, mime, file_name=file_name, **kwargs)
        found = self.run("angelo_team_library_get", {"item_id": identity}, label="get")
        assert found["item"]["title"] == title, found
        return identity


def discovery_checks(account):
    team_library_access.account = lambda: None
    hidden = {t["name"] for t in blender_tools.agent_capabilities("TOOLS")["deferred_tools"]}
    looked_up = blender_tools.agent_capabilities("TOOLS", ["angelo_team_library_search"])
    team_library_access.account = lambda: account
    shown = {t["name"] for t in blender_tools.agent_capabilities("TOOLS")["deferred_tools"]}
    check("signed_out_discovery_hides_the_family", not hidden & TEAM_NAMES and looked_up["unknown_names"] == ["angelo_team_library_search"])
    check("signed_in_discovery_lists_the_family", TEAM_NAMES <= shown)


def fbx_guard_checks(session, files):
    from io_scene_fbx import import_fbx

    outside_dir = FIXTURES.parent / "outside-the-download"
    expected = {"qa_secret.png": (8, 8), "qa_alpha.png": (6, 4)}
    outside = {os.path.normcase(os.path.abspath(outside_dir / name)) for name in expected}
    opens, after_import = [], {}
    auditing = False

    def is_outside(path):
        return isinstance(path, (str, bytes)) and os.path.normcase(os.path.abspath(os.fsdecode(path))) in outside

    def audit(event, args):
        if auditing and event == "open" and is_outside(args[0]):
            opens.append(os.fsdecode(args[0]))

    sys.addaudithook(audit)
    run_importer = team_library_import._run_importer

    def observe_before_scrub(fmt, path):
        before = {i.as_pointer() for i in bpy.data.images}
        outcome = run_importer(fmt, path)
        after_import["outside"] = [i.filepath for i in bpy.data.images if is_outside(i.filepath)]
        after_import["loose"] = [i.filepath for i in bpy.data.images
                                 if i.as_pointer() not in before and i.filepath and i.packed_file is None]
        return outcome

    def ordinary_import():
        before = {kind: set(getattr(bpy.data, kind)) for kind in ("objects", "meshes", "materials", "images")}
        with override():
            bpy.ops.import_scene.fbx(filepath=str(FIXTURES / "absolute.fbx"), use_image_search=False)
        connections = {link.to_socket.name: os.path.basename(link.from_node.image.filepath)
                       for material in bpy.data.materials if material not in before["materials"] and material.use_nodes
                       for link in material.node_tree.links
                       if link.to_node.type == 'BSDF_PRINCIPLED' and link.from_node.type == 'TEX_IMAGE'
                       and link.from_node.image is not None}
        opened = {os.path.basename(i.filepath): tuple(i.size) for i in bpy.data.images
                  if i not in before["images"] and is_outside(i.filepath) and i.has_data}
        for kind, old in before.items():
            for made in [block for block in getattr(bpy.data, kind) if block not in old]:
                getattr(bpy.data, kind).remove(made)
        return opened, connections

    identity = session.item("QA absolute-texture FBX", files["absolute.fbx"], "application/octet-stream",
                            file_name="absolute.fbx")
    auditing = True
    try:
        with mock.patch.object(team_library_import, "_run_importer", observe_before_scrub):
            result = session.run("angelo_team_library_import", {"item_id": identity}, approve=True)
    finally:
        auditing = False
    check("guarded_fbx_keeps_paths_off_images_before_scrub", result.get("success") and
          after_import == {"outside": [], "loose": []} and not opens, [result, after_import, opens])
    sockets = {"Base Color": "qa_secret.png", "Alpha": "qa_alpha.png"}
    opened, connected = ordinary_import()
    check("ordinary_fbx_opens_both_outside_pictures_after_guarded_import",
          opened == expected and connected == sockets, [opened, connected])
    find_first = import_fbx.elem_find_first
    settings_found = []

    def without_global_settings(elem, id_search, default=None):
        found = find_first(elem, id_search, default)
        if id_search == b'GlobalSettings':
            settings_found.append(found is not None)
            return None
        return found

    error_text = ""
    before = team_library_import._ids()
    with override(), mock.patch.object(import_fbx, "elem_find_first", without_global_settings):
        try:
            run_importer("fbx", FIXTURES / "box.fbx")
        except RuntimeError as error:
            error_text = str(error)
    created = team_library_import._new_ids(before)
    created_kinds = [kind for kind, blocks in created.items() if blocks]
    if created_kinds:
        team_library_import._rollback(created)
    check("guarded_fbx_reports_missing_global_settings",
          settings_found == [True] and "No 'GlobalSettings' found in file" in error_text and not created_kinds,
          [settings_found, error_text, created_kinds])
    opened, connected = ordinary_import()
    check("ordinary_fbx_opens_both_outside_pictures_after_guarded_error",
          opened == expected and connected == sockets, [opened, connected])


def import_checks(session, files):
    scene = bpy.context.scene
    expected = {"box.glb": "model/gltf-binary", "box.fbx": "application/octet-stream", "box.obj": "application/octet-stream",
                "box.usdc": "application/octet-stream", "box.usda": "application/octet-stream", "box.usdz": "model/vnd.usdz+zip"}
    from angelo_agent.one_file_feedback import USDZ
    imported = {}
    for name, mime in expected.items():
        fmt = name.split(".")[1]
        if fmt == "usdz":
            for known_metadata in (True, False):
                identity = session.item("QA packaged USD", files[name],
                                        mime if known_metadata else "application/octet-stream",
                                        file_name=name if known_metadata else "model")
                with mock.patch.object(team_library_import, "_run_importer", wraps=team_library_import._run_importer) as run:
                    result = session.run("angelo_team_library_import", {"item_id": identity}, approve=True)
                check("usdz_refused_before_native_import_" + str(known_metadata),
                      not run.called and result.get("scene_changed") is False
                      and result.get("refusal_details", {}).get("reason") == USDZ, result)
            continue
        identity = imported[name] = session.item("QA " + name, files[name], mime, file_name=name)
        before = len(scene.objects)
        with mock.patch.object(team_library_import, "_run_importer", wraps=team_library_import._run_importer) as run:
            result = session.run("angelo_team_library_import", {"item_id": identity}, approve=True,
                                 label="import_%s_%dKB" % (name, len(files[name]) // 1024))
        tagged = [o for o in scene.objects if o.get(ITEM_PROPERTY) == identity]
        check("import_%s" % name.replace(".", "_"), result.get("success") and result["object_count"] >= 1
              and len(scene.objects) > before and tagged and result["blender_undoable"], result)
        if fmt in {"usda", "usdc"}:
            assert result.get("success") is True and run.call_count == 1, (
                f"{name}: expected one successful native import, got {run.call_count} importer call(s). "
                f"Result: {result!r}")

            def vertex_count():
                return sum(len(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices)
                           for obj in tagged if obj.type == 'MESH')

            staged = Path(run.call_args.args[1])
            frame, count = scene.frame_current, vertex_count()
            scene.frame_set(frame + 7)
            check("static_%s_evaluates_after_copy_cleanup" % fmt,
                  not staged.exists() and count > 0 and vertex_count() == count)
            scene.frame_set(frame)
            state.setdefault("static_usd", {})[identity] = count
            with override():
                undone = bpy.ops.ed.undo()
            check("one_undo_removes_static_" + fmt, undone == {'FINISHED'}
                  and result["collection"] not in bpy.data.collections)
            with override():
                redone = bpy.ops.ed.redo()
            scene = bpy.context.scene
            check("one_redo_restores_static_" + fmt, redone == {'FINISHED'}
                  and any(obj.get(ITEM_PROPERTY) == identity for obj in scene.objects))
        if name == "box.fbx":
            check("fbx_frame_rate_never_changes_the_scene", scene.render.fps == 24 and "fps" in result.get("scene_settings_kept", []), result)
            textures = [node.image for obj in tagged for material in obj.data.materials
                        if material and material.use_nodes for node in material.node_tree.nodes
                        if node.type == 'TEX_IMAGE' and node.image]
            expected_texture = (FIXTURES / "qa_tex.png").read_bytes()
            check("fbx_embedded_texture_is_packed_on_the_imported_material", result.get("packed_images", 0) >= 1
                  and any(image.packed_file and image.packed_file.data == expected_texture for image in textures), result)
            check("ordinary_fbx_packs_the_authored_base_color",
                  any(socket == 'Base Color' and digest == hashlib.sha256(expected_texture).hexdigest()
                      for _, _, socket, digest in packed_bindings(identity)))
            check_packed_redo(identity, "embedded_fbx", result["collection"])
            scene = bpy.context.scene
        if name == "box.glb":
            check_packed_redo(identity, "glb", result["collection"])
            scene = bpy.context.scene
    stored = [e.filepath for i in bpy.data.images if i.packed_file is not None for e in i.packed_files] + [
        i.filepath_raw for i in bpy.data.images if i.packed_file is not None]   # Every import's packed images (M4).
    check("an_imported_packed_image_stores_only_a_bare_name", bool(stored) and all(
        p.startswith("//") and "/" not in p[2:] and "\\" not in p[2:] for p in stored), stored)
    stripped = session.item("QA stripped FBX", files["stripped.fbx"], "application/octet-stream", file_name="stripped.fbx")
    result = session.run("angelo_team_library_import", {"item_id": stripped}, approve=True)
    check("a_non_embedded_fbx_texture_leaves_no_image", result.get("success") and result.get("packed_images") == 0, result)
    fbx_guard_checks(session, files)
    two_textures = session.item("QA same filenames", files["two-textures.fbx"], "application/octet-stream",
                                file_name="two-textures.fbx")
    result = session.run("angelo_team_library_import", {"item_id": two_textures}, approve=True)
    bindings = packed_bindings(two_textures)
    by_socket = sorted((name.split(".")[0], socket, digest) for name, _, socket, digest in bindings)
    check("fbx_keeps_distinct_videos_on_two_sockets_and_two_materials",
          result.get("success") and len({digest for _, _, digest in by_socket}) == 3
          and by_socket == state["expected_fbx_textures"], by_socket)
    check_packed_redo(two_textures, "same_filename_fbx", result["collection"])
    def scene_extras(document):
        document["scenes"][document.get("scene", 0)]["extras"] = {"angelo_qa_untrusted": 1}

    extras = session.item("QA extras GLB", edit_glb(files["box.glb"], scene_extras), "model/gltf-binary")
    result = session.run("angelo_team_library_import", {"item_id": extras}, approve=True)
    check("glb_scene_extras_never_reach_the_scene", result.get("success") and "angelo_qa_untrusted" not in bpy.context.scene, result)
    from team_library_fixtures import glb as crafted_glb
    empty = session.item("QA empty GLB", crafted_glb(), "model/gltf-binary")
    counts = (len(bpy.context.scene.objects), len(bpy.data.collections))
    result = session.run("angelo_team_library_import", {"item_id": empty}, approve=True)
    # Blender imported nothing; the rollback is verified before the result claims an unchanged scene.
    check("an_empty_file_is_a_verified_closed_refusal", result.get("error_code") == "UNSUPPORTED"
          and result.get("scene_changed") is False and "no scene objects" in result.get("error", "")
          and (len(bpy.context.scene.objects), len(bpy.data.collections)) == counts
          and session.controller.recovery_barrier.pending is None, result)
    glb_scene_isolation(session, files)
    gltf_extension_checks(session, files)
    textured = session.item("QA textured USDA", USDA_TEXTURED, "application/octet-stream", file_name="tri.usda")
    result = session.run("angelo_team_library_import", {"item_id": textured}, approve=True)
    error = result.get("error", "")
    check("single_file_usd_refuses_a_relative_texture", "asset-typed attribute" in error and "wood.png" not in error,
          result)
    for index, data in enumerate(USDA_ESCAPES):
        escaping = session.item("QA escaping USDA %d" % index, data, "application/octet-stream",
                                file_name="escape%d.usda" % index)
        before = len(bpy.context.scene.objects)
        result = session.run("angelo_team_library_import", {"item_id": escaping}, approve=True)
        check("usd_escape_%d_is_refused" % index, "separate composition layer" in result.get("error", "")
              and len(bpy.context.scene.objects) == before, result)
    usd_dependency_checks(session)
    usd_stock_checks(session, files)
    return imported["box.fbx"], studio_import(session)


def gltf_extension_checks(session, files):
    """A benign installed importer hook is refused on the one-file route and used by stock import."""
    from angelo_agent.one_file_feedback import EXTENSIONS
    from types import SimpleNamespace

    calls = []
    module = "qa_gltf_import_extension"
    addons = bpy.context.preferences.addons
    entry = addons.new()
    entry.module = module
    sys.modules[module] = SimpleNamespace(glTF2ImportUserExtension=lambda: calls.append(module) or object())
    try:
        item = session.item("QA GLB extension", files["box.glb"], "model/gltf-binary")
        refused = session.run("angelo_team_library_import", {"item_id": item}, approve=True)
        check("guarded_glb_reports_extension_refusal_before_running_the_hook",
              refused.get("scene_changed") is False and refused.get("refusal_details", {}).get("reason") == EXTENSIONS
              and not calls, refused)
        with override():
            builtin = bpy.ops.import_scene.gltf(filepath=str(FIXTURES / "box.glb"))
        check("ordinary_gltf_still_executes_extension_after_guarded_refusal",
              builtin == {'FINISHED'} and calls == [module], calls)
    finally:
        addons.remove(entry)
        del sys.modules[module]


def glb_scene_isolation(session, files):
    """Keep a first scene's registry and picker while importing animation into another scene."""
    from angelo_agent.one_file_feedback import VARIANTS

    other = bpy.data.scenes.new("AA GLB registry")
    assert bpy.data.scenes[0] == other and window().scene != other
    name = other.name
    prefs = bpy.context.preferences.addons["io_scene_gltf2"].preferences
    saved = (prefs.KHR_materials_variants_ui, prefs.animation_ui)
    if not prefs.KHR_materials_variants_ui:
        prefs.KHR_materials_variants_ui = True
    if not prefs.animation_ui:
        prefs.animation_ui = True
    variant = other.gltf2_KHR_materials_variants_variants.add()
    variant.variant_idx, variant.name = 0, "Artist blue"
    other.gltf2_animation_tracks.add().name = "Artist idle"
    other.gltf2_animation_tracks.add().name = "Artist turn"
    other.gltf2_animation_applied = 1

    def witness():
        scene = bpy.data.scenes[name]  # The checked restore can replace Scene RNA.
        return ([(value.variant_idx, value.name) for value in scene.gltf2_KHR_materials_variants_variants],
                [track.name for track in scene.gltf2_animation_tracks], scene.gltf2_animation_applied,
                prefs.KHR_materials_variants_ui, prefs.animation_ui, bpy.context.preferences.is_dirty)

    expected = witness()
    approved_scene = window().scene
    shared = bpy.data.collections.new("QA shared collection")
    approved_scene.collection.children.link(shared)
    other.collection.children.link(shared)
    layer = window().view_layer
    layer.active_layer_collection = layer.layer_collection.children[shared.name]

    def additional_scene(document):
        first = document["scenes"][document.get("scene", 0)]
        document["scenes"].append({"name": "QA Alternate glTF Scene", "nodes": list(first["nodes"])})

    scenes = {scene.name for scene in bpy.data.scenes}
    multi = session.item("QA multi-scene GLB", edit_glb(files["box.glb"], additional_scene), "model/gltf-binary")
    result = session.run("angelo_team_library_import", {"item_id": multi}, approve=True)
    collection = bpy.data.collections.get(result.get("collection", ""))
    check("guarded_glb_keeps_multi_scene_collections_inside_the_approved_scene",
          result.get("success") and {scene.name for scene in bpy.data.scenes} == scenes
          and collection in list(window().scene.collection.children)
          and not list(shared.children) and not list(other.objects), result)

    animated = session.item("QA animated GLB", files["animated.glb"], "model/gltf-binary")
    result = session.run("angelo_team_library_import", {"item_id": animated}, approve=True)
    animated_objects = [obj for obj in window().scene.objects if obj.get(ITEM_PROPERTY) == animated]
    check("animated_glb_keeps_actions_and_other_scene_settings",
          result.get("success") and any(obj.animation_data and obj.animation_data.nla_tracks
                                        for obj in animated_objects) and witness() == expected, result)
    before = sorted(obj.name for obj in bpy.data.objects)
    with mock.patch.object(team_library_import, "_scene_result", side_effect=RuntimeError("Read-back interrupted")):
        result = session.run("angelo_team_library_import", {"item_id": animated}, approve=True)
    check("glb_failure_restores_document_and_keeps_preferences",
          result.get("scene_changed") is False and "Read-back interrupted" in result.get("error", "")
          and sorted(obj.name for obj in bpy.data.objects) == before and witness() == expected, result)

    def material_variants(document):
        document.setdefault("extensionsUsed", []).append("KHR_materials_variants")
        document.setdefault("extensions", {})["KHR_materials_variants"] = {"variants": [{"name": "Imported red"}]}

    item = session.item("QA variant GLB", edit_glb(files["box.glb"], material_variants), "model/gltf-binary")
    result = session.run("angelo_team_library_import", {"item_id": item}, approve=True)
    check("guarded_glb_refuses_variants_with_the_registry_intact", result.get("scene_changed") is False
          and result.get("refusal_details", {}).get("reason") == VARIANTS and witness() == expected, result)
    prefs.KHR_materials_variants_ui = False
    dirty = bpy.context.preferences.is_dirty
    result = session.run("angelo_team_library_import", {"item_id": item}, approve=True)
    check("guarded_glb_does_not_enable_variant_ui", result.get("scene_changed") is False
          and not prefs.KHR_materials_variants_ui and bpy.context.preferences.is_dirty == dirty, result)

    ordinary = FIXTURES / "ordinary-variants.glb"
    ordinary.write_bytes(edit_glb(files["animated.glb"], material_variants))
    with override():
        result = bpy.ops.import_scene.gltf(filepath=str(ordinary))
    check("stock_glb_still_writes_the_picker_registry_and_preferences", result == {'FINISHED'}
          and prefs.KHR_materials_variants_ui and witness()[0] == [(0, "Imported red")]
          and len(witness()[1]) > len(expected[1]), result)
    if prefs.KHR_materials_variants_ui != saved[0]:
        prefs.KHR_materials_variants_ui = saved[0]
    if prefs.animation_ui != saved[1]:
        prefs.animation_ui = saved[1]
    bpy.data.scenes.remove(bpy.data.scenes[name])


def usd_dependency_checks(session):
    """Ordinary animated and clip-authored layers are refused before a native stage import."""
    from pxr import Sdf, Usd, UsdGeom

    for kind, reason in (("animated", "contains time samples"), ("clip", "value-clip metadata")):
        path = FIXTURES / (kind + ".usda")
        stage = Usd.Stage.CreateNew(str(path))
        cube = UsdGeom.Cube.Define(stage, "/Cube")
        if kind == "animated":
            translate = cube.AddTranslateOp()
            translate.Set((0, 0, 0), 1)
            translate.Set((0, 1, 0), 2)
        else:
            Usd.ClipsAPI(cube.GetPrim()).SetClipSets(Sdf.StringListOp.CreateExplicit(["default"]))
        stage.GetRootLayer().Save()
        caches = len(bpy.data.cache_files)
        identity = session.item("QA " + kind, path.read_bytes(), "application/octet-stream", file_name=path.name)
        with mock.patch.object(team_library_import, "_run_importer", wraps=team_library_import._run_importer) as run:
            result = session.run("angelo_team_library_import", {"item_id": identity}, approve=True)
        check("usd_%s_refused_before_scene_import" % kind, not run.called and result.get("scene_changed") is False
              and reason in result.get("error", "") and len(bpy.data.cache_files) == caches, result)


def usd_stock_checks(session, files):
    calls = []

    @contextmanager
    def ordinary_import(name, texture_mode):
        before = team_library_import._ids()
        try:
            with override():
                status = bpy.ops.wm.usd_import(filepath=str(FIXTURES / name), import_textures_mode=texture_mode)
            meshes = [obj for obj in team_library_import._new_ids(before)["objects"] if obj.type == 'MESH']
            images = {link.from_node.image for obj in meshes
                      for material in obj.data.materials if material and material.use_nodes
                      for link in material.node_tree.links
                      if link.from_node.type == 'TEX_IMAGE' and link.from_node.image is not None
                      and link.to_node.type == 'BSDF_PRINCIPLED' and link.to_socket.identifier == 'Base Color'}
            yield status, images
        finally:
            team_library_import._rollback(team_library_import._new_ids(before))

    class QAOneFileUSDHook(bpy.types.USDHook):
        bl_idname = "qa_one_file_import_hook"
        bl_label = "QA One-File Import Hook"

        @staticmethod
        def on_import(_context):
            calls.append("imported")

    bpy.utils.register_class(QAOneFileUSDHook)
    try:
        identity = session.item("QA standalone USD with hook registered", files["box.usda"],
                                "application/octet-stream", file_name="box.usda")
        result = session.run("angelo_team_library_import", {"item_id": identity}, approve=True)
        check("one_file_usd_skips_registered_import_hook", result.get("success") and not calls, result)
        sidecar = (FIXTURES / "textures" / "qa_tex.png").resolve()
        with ordinary_import("stock-textured.usda", 'IMPORT_NONE') as (status, images):
            decoded = any(Path(bpy.path.abspath(image.filepath)).resolve() == sidecar
                          and tuple(image.size) == (8, 8) and image.has_data for image in images)
            check("ordinary_usd_still_imports_textures_and_runs_the_hook",
                  status == {'FINISHED'} and calls == ["imported"] and decoded,
                  [list(calls), sorted(image.filepath for image in images)])

        calls.clear()
        expected = (FIXTURES / "qa_tex.png").read_bytes()
        with ordinary_import("stock-textured.usdz", 'IMPORT_PACK') as (status, images):
            packed = any(image.packed_file and image.packed_file.data == expected for image in images)
            check("ordinary_usdz_packs_the_authored_texture_and_runs_the_hook",
                  status == {'FINISHED'} and calls == ["imported"] and packed,
                  [list(calls), sorted(image.filepath for image in images)])
    finally:
        bpy.utils.unregister_class(QAOneFileUSDHook)


def obj_material_checks():
    """Two ordinary materials, one explicitly named and one in the same-stem library."""
    if not team_library_import.importer_available("obj"):
        return
    path = FIXTURES / "with-sidecars.obj"
    path.write_text("mtllib paint.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\n"
                    "usemtl Paint\nf 1 2 3\nusemtl Varnish\nf 1 3 4\n", encoding="ascii")
    for library, material in (("paint.mtl", "Paint"), ("with-sidecars.mtl", "Varnish")):
        (FIXTURES / library).write_text("newmtl %s\nKd 0.8 0.5 0.3\nmap_Kd qa_tex.png\n" % material, encoding="ascii")
    with override():
        for one_file in (True, False):
            before = team_library_import._ids()
            try:
                result = (team_library_import._run_importer("obj", path) if one_file
                          else bpy.ops.wm.obj_import(filepath=str(path)))
                created = team_library_import._new_ids(before)
                meshes = [obj for obj in created["objects"] if obj.type == 'MESH']
                bound = {material.name.split(".")[0] for obj in meshes for material in obj.data.materials
                         if material and material.use_nodes and any(node.type == 'TEX_IMAGE' and node.image
                                                                   for node in material.node_tree.nodes)}
                expected = set() if one_file else {"Paint", "Varnish"}
                check("obj_material_bindings_%s" % ("one_file" if one_file else "ordinary"),
                      result == {'FINISHED'} and bool(meshes) and bound == expected, sorted(bound))
            finally:
                team_library_import._rollback(team_library_import._new_ids(before))


def reopened_import_checks():
    for path in FIXTURES.iterdir():
        if path.is_file():
            path.unlink()
    document = OUT / "unpack" / "document.blend"  # Saved by unpack_checks after the Team copies were disposed.
    with override():
        bpy.ops.wm.open_mainfile(filepath=str(document), load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    scene.frame_set(scene.frame_current + 5)
    for identity, count in state["static_usd"].items():
        imported = [obj for obj in scene.objects if obj.get(ITEM_PROPERTY) == identity and obj.type == 'MESH']
        check("static_usd_survives_save_and_reopen_" + identity, sum(len(obj.data.vertices) for obj in imported) == count)
    for identity, expected in state["packed_model_bindings"].items():
        check("packed_material_bindings_survive_source_deletion_and_reopen_" + identity,
              bool(expected) and packed_bindings(identity) == expected)


def studio_import(session):
    image = session.item("QA reference", (FIXTURES / "qa_tex.png").read_bytes(), "image/png")
    result = session.run("angelo_team_library_import", {"item_id": image}, approve=True)
    empty = bpy.context.scene.objects.get(result.get("objects", [{}])[0].get("name", ""))
    check("an_image_becomes_a_packed_reference_image", result.get("success") and empty is not None
          and empty.empty_display_type == 'IMAGE' and empty.data.packed_file is not None, result)
    result = session.run("angelo_team_library_import", {"item_id": image, "into": "STUDIO"}, approve=True)
    asset = studio.library().assets.get(result.get("studio_asset_id"))
    check("an_image_into_studio_becomes_a_studio_asset", asset is not None and asset["kind"] == "IMAGE"
          and asset["prompt"] == "QA reference", result)
    return result.get("studio_asset_id")


def scrub_checks():
    obj = bpy.data.objects.new("QA_Driven", None)
    driver = obj.driver_add("location", 0).driver
    driver.type, driver.expression = 'SCRIPTED', "__import__('os').getcwd() and 0"
    summed = obj.driver_add("location", 1).driver
    summed.type = 'SUM'
    created = {name: [] for name in team_library_import._COLLECTIONS}
    created["objects"] = [obj]
    removed = team_library_import._scrub(created)
    kinds = [f.driver.type for f in obj.animation_data.drivers]
    check("scripted_drivers_are_removed_and_others_kept", removed["scripted_drivers"] == 1 and kinds == ['SUM'], [removed, kinds])
    bpy.data.objects.remove(obj)


def unpack_checks():
    """Read back distinct packed entries from a .blend and exercise both native Unpack destinations."""
    scratch = OUT / "unpack"
    scratch.mkdir(exist_ok=True)
    pictures = [FIXTURES / "qa_tex.png", FIXTURES.parent / "outside-the-download" / "qa_alpha.png"]
    images, expected = [], {}
    for index, picture in enumerate(pictures):
        folder = scratch / str(index)
        folder.mkdir(exist_ok=True)
        source = folder / "item.png"
        source.write_bytes(picture.read_bytes())
        image = bpy.data.images.load(str(source), check_existing=False)
        image.pack()
        team_library_import.beside_document(image)
        expected[image.filepath_raw] = picture.read_bytes()
        images.append(image)
    check("different_packed_pictures_get_different_names", len(expected) == len(images), list(expected))
    library = scratch / "images.blend"
    bpy.data.libraries.write(str(library), set(images), path_remap='NONE')
    with override():
        bpy.ops.wm.save_as_mainfile(filepath=str(scratch / "document.blend"))
    for method in ("USE_ORIGINAL", "USE_LOCAL"):
        with bpy.data.libraries.load(str(library)) as (source, target):
            target.images = list(source.images)
        for index, image in enumerate(target.images):
            stored = image.packed_files[0].filepath
            payload = expected.get(stored)
            image.unpack(method=method)
            folder = scratch if method == "USE_ORIGINAL" else scratch / "textures"
            file = folder / Path(stored).name
            check("unpack_%s_%d" % (method.lower(), index), payload is not None and stored.endswith(".png")
                  and image.packed_file is None and file.is_file() and file.read_bytes() == payload, stored)


def save_checks(session, imported_item, studio_asset):
    library = session.library
    source = next(o for o in bpy.context.scene.objects if o.get(ITEM_PROPERTY) == imported_item and o.type == 'MESH')
    from angelo_agent.scene_queries import object_handle
    # Another scene of the same file, with an object selected in its own view layer: none of it is the save's.
    other = bpy.data.scenes.new("QA other scene")
    bystander = bpy.data.objects.new("QA other scene object", bpy.data.meshes.new("QA other scene mesh"))
    bystander.data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    other.collection.objects.link(bystander)
    bystander.select_set(True, view_layer=other.view_layers[0])
    shown = window().scene
    saved = session.run("angelo_team_library_save", {"source": "OBJECTS", "objects": [object_handle(source)], "space": "team",
                                                     "title": "QA saved box", "tags": ["qa"]}, approve=True,
                        label="save_objects_glb")
    item = library.items.get(saved.get("item_id"), {})
    stored = library.objects.get(item.get("_key"), ("", b""))[1]
    document = json.loads(stored[20:20 + struct.unpack_from("<I", stored, 12)[0]]) if stored.startswith(b"glTF") else {}
    written = sorted(node.get("name", "") for node in document.get("nodes", ()))
    check("a_save_of_objects_holds_the_shown_scene_only", written and bystander.name not in written
          and [scene.get("name") for scene in document.get("scenes", ())] == [shown.name] and window().scene == shown
          and bystander.select_get(view_layer=other.view_layers[0]),
          [written, [scene.get("name") for scene in document.get("scenes", ())]])
    bpy.data.objects.remove(bystander)
    bpy.data.scenes.remove(other)
    thumb = library.objects.get(str(item.get("_key", "")).replace("/original", "/thumb.webp"), ("", b""))
    check("objects_save_as_glb_with_a_webp_thumbnail", stored.startswith(b"glTF") and thumb[0] == "image/webp"
          and thumb[1][:4] == b"RIFF" and thumb[1][8:12] == b"WEBP", [saved, len(stored), thumb[0]])
    provenance = item.get("provenance", {})
    check("saved_objects_record_their_team_parent", provenance.get("source") == "derived"
          and provenance.get("parentItemIds") == [imported_item] and provenance.get("app", {}).get("name") == "Angelo", provenance)
    view = session.run("angelo_view", {"views": ["ISO"], "shading": "SOLID", "resolution": 256})
    saved = session.run("angelo_team_library_save", {"source": "VIEW", "view_id": view["views"][0]["view_id"],
                                                     "space": "personal", "title": "QA view"}, approve=True,
                        label="save_view_png")
    item = library.items.get(saved.get("item_id"), {})
    check("a_view_saves_as_a_png", item.get("mimeType") == "image/png" and item.get("space") == "personal"
          and item.get("width") == 256, saved)
    saved = session.run("angelo_team_library_save", {"source": "STUDIO_ASSET", "asset_id": studio_asset, "space": "team",
                                                     "title": "QA studio image"}, approve=True)
    item = library.items.get(saved.get("item_id"), {})
    check("a_studio_asset_saves_with_generated_provenance", item.get("provenance", {}).get("source") == "generated", saved)


def require_full_feature_importers():
    formats = ("glb", "fbx", "obj", "usda", "usdc")
    available = {fmt: team_library_import.importer_available(fmt) for fmt in formats}
    state.setdefault("binary", {"path": bpy.app.binary_path, "build_hash": bpy.app.build_hash.decode()})
    state["capabilities"] = {"importers": available, "pxr.Sdf": False}
    try:
        from pxr import Sdf
        layer = Sdf.Layer.CreateAnonymous("acceptance.usda")
        state["capabilities"]["pxr.Sdf"] = bool(layer and layer.GetFileFormat().formatId == "usda")
    except ImportError:
        pass
    assert all(available.values()) and state["capabilities"]["pxr.Sdf"], state["capabilities"]


def private_directory_retry_checks():
    from angelo_agent import owned_paths, private_roots

    folder = private_roots.allocate("angelo-team-")
    child = owned_paths.make_dir(folder, "empty-")
    assert child is not None
    try:
        with mock.patch.object(owned_paths.os, "rmdir", side_effect=PermissionError("Fixture sharing violation")):
            refused = not owned_paths.remove_empty_directory(child)
        check("owned_empty_directory_keeps_identity_after_failure", refused and owned_paths.owned(child))
        check("owned_empty_directory_can_retry", owned_paths.remove_empty_directory(child)
              and not Path(child).exists() and not owned_paths.owned(child))
        with mock.patch.object(owned_paths.shutil, "rmtree", side_effect=PermissionError("Fixture sharing violation")):
            refused = not owned_paths.remove_tree(folder)
        check("owned_tree_keeps_identity_after_failure", refused and owned_paths.owned(folder))
        check("owned_tree_can_retry", owned_paths.remove_tree(folder)
              and not folder.exists() and not owned_paths.owned(folder))
    finally:
        owned_paths.remove_tree(folder)


def tick():
    try:
        require_full_feature_importers()
        private_directory_retry_checks()
        console = FakeConsole()
        account = sign_in(console)
        team_library_access.account = lambda: account
        discovery_checks(account)
        files = export_fixtures()
        check("fixtures_exported", all(files.get(name) for name in
              ("box.glb", "animated.glb", "box.fbx", "box.obj", "box.usda", "box.usdc", "box.usdz")))
        obj_material_checks()
        session = Session(console)
        autorun = bpy.context.preferences.filepaths.use_scripts_auto_execute
        imported, studio_asset = import_checks(session, files)
        check("blender_auto_run_is_untouched", bpy.context.preferences.filepaths.use_scripts_auto_execute == autorun)
        scrub_checks()
        save_checks(session, imported, studio_asset)
        unpack_checks()
        reopened_import_checks()
        state["success"] = all(state["checks"].values())
        state["phase"] = "complete"
    except Exception as error:  # noqa: BLE001 - the receipt records the failure.
        state.update(phase="failed", error=str(error), traceback=traceback.format_exc())
        print(state["traceback"], flush=True)
    write_receipt(REPORT, "ANGELO_TEAM_LIBRARY_GUI")
    return None


def write_receipt(report, marker):
    report.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    print(marker, json.dumps({k: v for k, v in state.items() if k not in {"details", "drawn"}}), flush=True)
    bpy.ops.wm.quit_blender()


if __name__ == "__main__":
    FIXTURES.mkdir(exist_ok=True)
    # Held until Angelo's start-up (the first tab build its enable schedules) is over.
    bpy.app.timers.register(qa_boot.gated(tick), first_interval=1)
