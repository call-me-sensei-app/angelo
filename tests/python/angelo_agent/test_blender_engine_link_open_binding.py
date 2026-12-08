# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine link's Open reads exactly the file its check passed, in a real background Blender (engine_link.accept,
engine_link_import, engine_link_held, the blend reader's armed identity: doc/angelo/engine_link.rst).

An engine names an asset; it is checked (in its project, by identity) and waits on a card. A link in the project
retargeted to a file outside it, at each moment a race can take:

* while the card waits: Open refuses, and nothing of the other file is in the scene or the working file;
* while the glTF importer runs: the import reads the held copy of the checked bytes, so the scene holds the
  project's model and the stamp names its bytes;
* a glTF with its buffer and image as files beside it opens, and every image (and packed copy) names the project's
  file, never the private folder the import read them from;
* both FBX importers, given a texture folder identity that isn't the folder they hold, import nothing and change
  nothing in the scene (objects, frame rate): the folder is compared before the first change;
* between Open's check and Blender's read of an asset .blend: the read fails before it replaces the open document
  (the document, its file name and its objects stay), and Open refuses.

Unretargeted controls open the project's model and .blend. Judged from the scene and the files, never through the
code under test. Expected to fail on 78aae22ce3f (2.2.0) and on the narrowing alone (02ed5ebc0c7): the outside model
is imported or the outside .blend replaces the document.

Run through ``run_native_suites.py --include test_blender_engine_link_open_binding``; check
``engine-link-open-binding.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock

import addon_utils  # noqa: E402
import bpy  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-engine-link-open-binding-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
addon_utils.enable("io_scene_gltf2", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

from angelo_agent import engine_link, engine_link_assets as assets, engine_link_import, godot_link_assets  # noqa

REPORT = OUT / "engine-link-open-binding.json"
state = {"success": False, "checks": {}, "measured": {}}
EXPECTED = 13


def check(name, value):
    state["checks"][name] = bool(value)


def fresh():
    bpy.ops.wm.read_homefile(use_empty=True)


def export_model(path, name, maker):
    fresh()
    maker()
    bpy.context.active_object.name = name
    path.parent.mkdir(parents=True, exist_ok=True)
    assert "FINISHED" in bpy.ops.export_scene.gltf(filepath=str(path), export_format='GLB', use_selection=False)


def export_separate(path, name):
    """A binary glTF whose buffer and image are files beside it: the exporter's ``GLTF_SEPARATE`` output, its JSON
    put in a ``.glb`` container (no binary chunk), its ``.bin`` and ``.png`` beside it."""
    import struct
    separate = path.with_suffix(".gltf")
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    obj = bpy.context.active_object
    obj.name = name
    path.parent.mkdir(parents=True, exist_ok=True)
    image = bpy.data.images.new("Bark", 4, 4)
    (path.parent / "paint").mkdir(exist_ok=True)   # The picture painted with; the exporter writes its own copy.
    image.filepath_raw, image.file_format = str(path.parent / "paint" / "bark_source.png"), 'PNG'
    image.save()
    material = bpy.data.materials.new("Bark")
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    material.node_tree.links.new(node.outputs["Color"], material.node_tree.nodes["Principled BSDF"].inputs[0])
    obj.data.materials.append(material)
    assert "FINISHED" in bpy.ops.export_scene.gltf(filepath=str(separate), export_format='GLTF_SEPARATE',
                                                   use_selection=False)
    document = json.loads(separate.read_text())
    assert document["buffers"][0].get("uri") and document["images"][0].get("uri"), document
    picture = path.parent / document["images"][0]["uri"]   # The sidecar the model names: what Open must pack.
    state["expected_picture"] = (str(picture.resolve()), picture.read_bytes())
    data = json.dumps(document).encode()
    data += b" " * (-len(data) % 4)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 20 + len(data)) + struct.pack("<I", len(data)) + b"JSON" + data)
    separate.unlink()


def save_blend(path, name):
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.active_object.name = name
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)


def project():
    work = Path(tempfile.mkdtemp(prefix="angelo-open-binding-", dir=OUT)).resolve()
    game, away = work / "game", work / "away"
    (game / "props").mkdir(parents=True)
    (game / "project.godot").write_text("config_version=5\n")
    export_model(game / "props" / "crate.glb", "ProjectCrate", bpy.ops.mesh.primitive_cube_add)
    export_model(away / "crate.glb", "OutsideCrate", bpy.ops.mesh.primitive_ico_sphere_add)
    save_blend(game / "props" / "room.blend", "ProjectRoom")
    export_separate(game / "barrel" / "barrel.glb", "ProjectBarrel")
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.active_object.name = "ProjectChest"
    (game / "chest").mkdir()
    assert "FINISHED" in bpy.ops.export_scene.fbx(filepath=str(game / "chest" / "chest.fbx"), use_selection=False)
    save_blend(away / "room.blend", "OutsideRoom")
    save_blend(game / "props" / "hall.blend", "ProjectHall")
    save_blend(away / "hall.blend", "OutsideHall")
    for name in ("crate.glb", "room.blend", "hall.blend"):
        (game / name).symlink_to(game / "props" / name)   # The alias the engine names.
    return game, away


def retarget(game, away, name):
    link = game / name
    link.unlink()
    link.symlink_to(away / name)


def card(game, name, keep_session=False):
    """The engine's request for res://<name>, checked and waiting on its card, as engine_link._handle leaves it
    (``keep_session``: a live link stays, as when an editor asks again while linked)."""
    asset = godot_link_assets.resolve({"project": str(game), "asset": "res://" + name})
    engine_link._state.update(pending={"asset": asset, "client": 1, "id": name, "at": time.monotonic(),
                                       "project_name": "Game", "node": "", "live": False}, opening=None)
    if not keep_session:
        engine_link._state["session"] = None
    return asset


def open_card(window=None):
    """Open, as the card's button runs it: the asset, or the error it raised."""
    replies = []
    with mock.patch.object(engine_link, "_reply", lambda client, message: replies.append(message)), \
            mock.patch.object(engine_link, "_notify", lambda *args: None), \
            mock.patch.object(engine_link, "_broadcast", lambda *args: None), \
            mock.patch.object(engine_link.facts, "request_ended", lambda *args: None):
        try:
            return engine_link.accept(window), replies
        except (OSError, RuntimeError) as error:
            return error, replies


def names():
    return sorted(obj.name for obj in bpy.data.objects)


def cases():
    game, away = project()
    # Control: the project's model opens.
    fresh()
    asset = card(game, "crate.glb")
    opened, _ = open_card()
    check("control_model_opens", opened == asset and "ProjectCrate" in names() and "OutsideCrate" not in names())
    # While the card waits.
    asset = card(game, "crate.glb")
    Path(asset.editable).unlink(missing_ok=True)   # A refused Open leaves none.
    retarget(game, away, "crate.glb")
    fresh()
    opened, replies = open_card()
    state["measured"]["card_wait"] = {"opened": str(opened), "objects": names(), "replies": replies}
    check("card_wait_refused", isinstance(opened, Exception) and "OutsideCrate" not in names()
          and not os.path.exists(asset.editable) and any(r.get("type") == "refused" for r in replies))
    retarget(game, game / "props", "crate.glb")
    # While the importer runs.
    asset = card(game, "crate.glb")
    real = engine_link_import.import_file

    def import_while_retargeted(*args, **kwargs):   # Any version's signature: each side reaches every case.
        retarget(game, away, "crate.glb")
        return real(*args, **kwargs)
    with mock.patch.object(engine_link_import, "import_file", import_while_retargeted):
        Path(asset.editable).unlink(missing_ok=True)
        fresh()
        opened, _ = open_card()
    project_bytes = (game / "props" / "crate.glb").read_bytes()
    state["measured"]["during_import"] = {"opened": str(opened), "objects": names()}
    check("during_import_reads_the_checked_bytes", opened == asset and "ProjectCrate" in names()
          and "OutsideCrate" not in names()
          and assets.read_stamp(asset) == hashlib.sha256(project_bytes).hexdigest())
    retarget(game, game / "props", "crate.glb")
    # A glTF with its buffer and image beside it: read through the held folder, and nothing in the document names the
    # private folder the import read them from (an image, or its packed copy).
    fresh()
    asset = card(game, "barrel/barrel.glb")
    opened, _ = open_card()
    paths = [bpy.path.abspath(image.filepath_raw) for image in bpy.data.images if image.filepath_raw]
    paths += [bpy.path.abspath(packed.filepath) for image in bpy.data.images for packed in image.packed_files]
    state["measured"]["gltf_separate"] = {"opened": str(opened), "objects": names(), "paths": paths}
    check("gltf_separate_opens_naming_the_project", opened == asset and "ProjectBarrel" in names() and paths
          and all(Path(path).resolve().is_relative_to(game.resolve()) for path in paths))
    # The saved working file, opened again: its image packed with exactly the project file's bytes.
    engine_link._state["session"] = None
    bpy.ops.wm.open_mainfile(filepath=asset.editable)
    pictures = [image for image in bpy.data.images if image.packed_file is not None]
    kept = [(str(Path(bpy.path.abspath(image.filepath_raw)).resolve()), bytes(image.packed_file.data),
             [str(Path(bpy.path.abspath(packed.filepath)).resolve()) for packed in image.packed_files])
            for image in pictures]
    expected_path, expected_bytes = state.pop("expected_picture")
    state["measured"]["gltf_saved"] = [(path, len(data), packed) for path, data, packed in kept]
    check("gltf_saved_working_file_packs_the_projects_image", len(kept) == 1
          and kept[0][0] == expected_path and kept[0][1] == expected_bytes and kept[0][2] == [expected_path])
    # Both FBX importers, told a texture folder identity that isn't the folder they hold: nothing imported and
    # nothing in the scene changed (its frame rate, its objects), the folder compared before the first change.
    from angelo_agent import fbx_import
    for importer in ("NATIVE", "PYTHON"):
        fresh()
        scene = bpy.context.scene
        scene.render.fps, scene.render.fps_base = 7, 1.5
        bpy.ops.mesh.primitive_cube_add()   # A selection an import (or an early deselect) would change.
        bpy.context.active_object.name = "Selected"
        def snapshot():
            return (names(), scene.render.fps, scene.render.fps_base,
                    sorted(obj.name for obj in bpy.context.selected_objects),
                    len(bpy.data.meshes), len(bpy.data.materials), len(bpy.data.images))
        before = snapshot()
        try:
            result = fbx_import.import_fbx(game / "chest" / "chest.fbx", "FOLDER", root=game / "chest",
                                           base=game / "chest", identity="1:2:3", importer=importer)
        except (RuntimeError, TypeError) as error:   # The operator's error report; an add-on without `identity`.
            result = {"ERROR: " + str(error)}
        state["measured"]["fbx_folder_" + importer] = {"result": sorted(result), "after": snapshot()}
        check("fbx_folder_changed_imports_nothing_" + importer.lower(),
              any("texture folder changed since Angelo checked it" in item for item in result)
              and snapshot() == before)
    # An asset .blend: control, then retargeted between Open's check and Blender's read.
    current = OUT / "current.blend"
    save_blend(current, "CurrentDocument")
    bpy.ops.wm.open_mainfile(filepath=str(current))
    card(game, "room.blend")
    opened, _ = open_card()
    check("control_blend_opens", not isinstance(opened, Exception) and "ProjectRoom" in names())
    engine_link._state["session"] = None
    bpy.ops.wm.open_mainfile(filepath=str(current))
    card(game, "room.blend")

    @bpy.app.handlers.persistent
    def retarget_before_the_read(*_args):   # load_pre: after Open's check, before Blender reads the file.
        retarget(game, away, "room.blend")
    bpy.app.handlers.load_pre.append(retarget_before_the_read)
    try:
        opened, replies = open_card()
    finally:
        bpy.app.handlers.load_pre.remove(retarget_before_the_read)
    state["measured"]["blend_race"] = {"opened": str(opened), "objects": names(), "file": bpy.data.filepath}
    check("blend_race_keeps_the_document", isinstance(opened, Exception) and names() == ["CurrentDocument"]
          and Path(bpy.data.filepath) == current)
    check("blend_race_never_reads_the_other_file", "OutsideRoom" not in names())
    check("blend_race_refused", any(r.get("type") == "refused" for r in replies))
    # Linked to the project's room (a live link), then another asset's Open (the hall) retargeted inside the load,
    # with an unrelated .blend read by a handler there first: refused, the room, its file and its live link stay.
    retarget(game, game / "props", "room.blend")
    engine_link._state["session"] = None
    card(game, "room.blend")
    open_card()
    linked = engine_link.session()
    number = (engine_link._state.get("session") or {}).get("number")
    linked_file = bpy.data.filepath
    card(game, "hall.blend", keep_session=True)

    @bpy.app.handlers.persistent
    def read_then_retarget(*_args):
        with bpy.data.libraries.load(str(current)) as (data_from, _data_to):
            list(data_from.objects)   # Another file read by a handler inside the load.
        retarget(game, away, "hall.blend")
    bpy.app.handlers.load_pre.append(read_then_retarget)
    try:
        opened, replies = open_card()
    finally:
        bpy.app.handlers.load_pre.remove(read_then_retarget)
    state["measured"]["blend_race_live"] = {"opened": str(opened), "objects": names(), "linked": str(linked),
                                            "session": str(engine_link.session())}
    check("blend_race_keeps_a_live_link", linked is not None and isinstance(opened, Exception)
          and "ProjectRoom" in names() and not {"OutsideHall", "ProjectHall"} & set(names())
          and bpy.data.filepath == linked_file and engine_link.session() == linked
          and (engine_link._state.get("session") or {}).get("number") == number)
    # An unrelated read during the operator's own pre-call update (a depsgraph handler there reads another .blend and
    # the link is retargeted), before Blender's load starts: the open still carries the identity and refuses.
    retarget(game, game / "props", "hall.blend")
    retarget(game, game / "props", "room.blend")
    card(game, "room.blend", keep_session=True)
    ran = []

    @bpy.app.handlers.persistent
    def read_during_dispatch(*_args):
        if ran:
            return
        ran.append(1)
        with bpy.data.libraries.load(str(current)) as (data_from, _data_to):
            list(data_from.objects)
        retarget(game, away, "room.blend")
    bpy.data.objects["ProjectRoom"].location.x += 1.0   # The view layer needs an update as the operator is called.
    bpy.app.handlers.depsgraph_update_pre.append(read_during_dispatch)
    try:
        opened, replies = open_card()
    finally:
        bpy.app.handlers.depsgraph_update_pre.remove(read_during_dispatch)
    state["measured"]["blend_race_dispatch"] = {"ran": bool(ran), "opened": str(opened), "objects": names()}
    check("blend_race_read_during_dispatch_refused", bool(ran) and isinstance(opened, Exception)
          and "ProjectRoom" in names() and "OutsideRoom" not in names())


def main():
    try:
        cases()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_ENGINE_LINK_OPEN_BINDING", json.dumps(
        {"success": state["success"], "checks": len(state["checks"]), "expected": EXPECTED,
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
