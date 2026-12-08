# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FBX import and agent exports after a confined script in one Director window.

The replacement case executes the engine export operator with a one-call vouch for the chosen path.

Replay with ``run_native_suites.py --gui --include test_blender_fbx_e2e_gui`` and inspect ``fbx-e2e-gui.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import re
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock

import addon_utils
import bpy

import fake_provider_cli
import qa_boot
import qa_input
import qa_waits
from angelo_agent import (activity_text, approval_arming, approvals, card_host, chat_view, console, director,
                          engine_export, engine_export_card, engine_link_import, export_snapshot, fbx_import,
                          live_windows, owned_paths, product_env, quick_connect, script_confinement, ui, view_warm)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or tempfile.mkdtemp(prefix="angelo-fbx-e2e-")).resolve()
ROUNDS = OUT / "rounds"
PROJECT = OUT / "project"
UNITY_OUTPUT = "engine/panels.fbx"
WEB_OUTPUT = "web/panels.glb"
SCRIPT = "angelo_execute_python"
ENGINE = "angelo_engine_export"
WEB = "angelo_web_export"
SAMPLES = (
    ("binary", 7400, "PYTHON", ((0.8, 0.06, 0.03, 1), (0.9, 0.62, 0.05, 1))),
    ("ascii", 7400, "NATIVE", ((0.06, 0.46, 0.12, 1), (0.54, 0.84, 0.06, 1))),
    ("ascii", 6100, "NATIVE", ((0.06, 0.24, 0.73, 1), (0.02, 0.76, 0.82, 1))),
)
ABSOLUTE_PATH = re.compile(r"""(?<![\w./\\-])(?:/+[^\s/\\'"<>]|[A-Za-z]:[\\/]|\\{2,}[^\s\\])""")
state = {"success": False, "phase": "boot", "checks": {}, "screenshots": []}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    assert condition, f"{name}: {detail}" if detail is not None else name


def until(name, probe):
    deadline = time.monotonic() + 60 * qa_waits.timeout_scale()
    while not (value := probe()):
        if time.monotonic() >= deadline:
            check(name, False, "Timed out waiting for " + name)
        yield .2
    check(name, True)
    return value


def window():
    return live_windows.first(bpy.context.window_manager, temporary=False)


def editor(matches):
    area = next(area for area in live_windows.areas(window()) if matches(area))
    return area, next(region for region in area.regions if region.type == 'WINDOW')


def chat_state():
    area = next((area for area in live_windows.areas(window()) if console.is_chat(area)), None)
    return chat_view._views.get(area.session_uid, {}) if area is not None else {}


def hit(action, value):
    return next((row for row in chat_state().get("hits", ()) if row[1:] == (action, value)), None)


def click(action, value):
    def box():
        return qa_input.chat_rect(editor(console.is_chat)[1], hit(action, value)[0])
    if action in qa_input.AIMED:
        def ready():
            return approval_arming.view(chat_state()).key_armed((action, value))
        qa_input.aim(window(), box, ready=ready if action in approval_arming.GRANTS else None)
    else:
        qa_input.press(window(), lambda: qa_input.chat_point(editor(console.is_chat)[1], hit(action, value)[0]))


def capture(what):
    path = OUT / f"fbx-e2e-{len(state['screenshots']) + 1}-{what}.png"
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        outcome = bpy.ops.screen.screenshot(filepath=str(path))
    check("screenshot_" + what, outcome == {'FINISHED'} and path.is_file() and path.stat().st_size > 0)
    state["screenshots"].append(path.name)


def write_picture(path, colors):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = bpy.data.images.new(path.name, 8, 8, alpha=False)
    image.pixels.foreach_set([channel for y in range(8) for x in range(8)
                              for channel in colors[(x // 4 + y // 4) % 2]])
    image.filepath_raw = str(path)
    image.file_format = 'PNG'
    image.save()
    bpy.data.images.remove(image)


def write_binary(path, local, outside):
    addon_utils.enable("io_scene_fbx", default_set=False, persistent=False)
    area, region = editor(lambda area: area.type == 'VIEW_3D')
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.mesh.primitive_plane_add(size=2)
        panel = bpy.context.object
        panel.name = path.stem
        mesh = panel.data
        material = bpy.data.materials.new(path.stem)
        mesh.materials.append(material)
        tree = material.node_tree
        shader = next(node for node in tree.nodes if node.type == 'BSDF_PRINCIPLED')
        images = [bpy.data.images.load(str(picture), check_existing=False) for picture in (local, outside)]
        for image, socket in zip(images, ("Base Color", "Metallic")):
            node = tree.nodes.new("ShaderNodeTexImage")
            node.image = image
            tree.links.new(node.outputs["Color"], shader.inputs[socket])
        result = bpy.ops.export_scene.fbx(filepath=str(path), use_selection=True, bake_anim=False,
                                          path_mode='RELATIVE', embed_textures=False)
        check("binary_fixture_written", result == {'FINISHED'})
        bpy.data.objects.remove(panel, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.materials.remove(material)
        for image in images:
            bpy.data.images.remove(image)


def write_ascii(path, version, local, outside):
    """A UV quad and a Phong material. 6.1 stores its geometry on the model and connects objects by name."""
    legacy = version == 6100
    version_text = "6.1.0" if legacy else "7.4.0"
    connect, root = ("Connect", '"Model::Scene"') if legacy else ("C", 0)

    def object_id(kind, name, number):
        qualified = f'"{kind}::{name}"'
        return (qualified, qualified) if legacy else (number, f"{number}, {qualified}")

    def array(values):
        joined = ",".join(map(str, values))
        return joined if legacy else f"*{len(values)} {{ a: {joined} }}"

    model, model_header = object_id("Model", path.stem, 1)
    material, material_header = object_id("Material", path.stem, 2)
    geometry = f"""
        Vertices: {array((-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0))}
        PolygonVertexIndex: {array((0, 1, 2, -4))}
        LayerElementMaterial: 0 {{
            Version: 101
            MappingInformationType: "AllSame"
            ReferenceInformationType: "IndexToDirect"
            Materials: {array((0,))}
        }}
        LayerElementUV: 0 {{
            Version: 101
            Name: "UVMap"
            MappingInformationType: "ByPolygonVertex"
            ReferenceInformationType: "Direct"
            UV: {array((0, 0, 1, 0, 1, 1, 0, 1))}
        }}
        Layer: 0 {{
            LayerElement: {{ Type: "LayerElementMaterial" TypedIndex: 0 }}
            LayerElement: {{ Type: "LayerElementUV" TypedIndex: 0 }}
        }}"""
    objects = [f'Model: {model_header}, "Mesh" {{ Version: 232 {geometry if legacy else ""} }}',
               f'Material: {material_header}, "" {{ ShadingModel: "phong" }}']
    links = [f'{connect}: "OO",{model},{root}', f'{connect}: "OO",{material},{model}']
    if not legacy:
        objects.append(f'Geometry: 3, "Geometry::{path.stem}", "Mesh" {{ {geometry} }}')
        links.append(f'C: "OO",3,{model}')
    for number, (picture, slot) in enumerate(((local, "DiffuseColor"), (outside, "ReflectionFactor")), 4):
        texture, texture_header = object_id("Texture", picture.stem, number * 2)
        video, video_header = object_id("Video", picture.stem, number * 2 + 1)
        relative = Path(os.path.relpath(picture, path.parent)).as_posix()
        objects += [
            f'Texture: {texture_header}, "" {{ Type: "TextureVideoClip"\n'
            f'    FileName: "{relative}"\n    RelativeFilename: "{relative}"\n}}',
            f'Video: {video_header}, "Clip" {{ Type: "Clip"\n'
            f'    Filename: "{relative}"\n    RelativeFilename: "{relative}"\n}}',
        ]
        links += [f'{connect}: "OP",{texture},{material},"{slot}"', f'{connect}: "OO",{video},{texture}']
    path.write_text(f"; FBX {version_text} project file\n"
                    f"FBXHeaderExtension: {{\n    FBXHeaderVersion: 1003\n    FBXVersion: {version}\n}}\n"
                    "Objects: {\n" + "\n".join(objects) + "\n}\nConnections: {\n" + "\n".join(links) + "\n}\n",
                    encoding="utf-8")


def import_panel(kind, version, importer, colors, index, outside):
    label = f"{kind}-{version}"
    state["phase"] = "import_" + label
    folder = OUT / "inputs"
    local, path = folder / (label + ".png"), folder / (label + ".fbx")
    write_picture(local, colors)
    if kind == "binary":
        write_binary(path, local, outside)
    else:
        write_ascii(path, version, local, outside)
    check(label + "_header", fbx_import.header_version(path) == (kind, version))
    check(label + "_importer", fbx_import.importer_for(path) == importer)

    win = window()
    area, region = editor(lambda area: area.type == 'VIEW_3D')
    with bpy.context.temp_override(window=win, area=area, region=region):
        objects = set(win.scene.objects)
        images = {image.session_uid for image in bpy.data.images}
        result = engine_link_import.import_file(str(path), ".fbx")
        added = {image.session_uid for image in bpy.data.images} - images
        meshes = [obj for obj in win.scene.objects if obj not in objects and obj.type == 'MESH']
        check(label + "_uv_mesh_arrived", result == {'FINISHED'} and len(meshes) == 1
              and meshes[0].data.polygons and meshes[0].data.uv_layers)
        panel = meshes[0]
        panel.location.x += index * 3.5
        layer = win.view_layer
        for obj in layer.objects:
            obj.hide_set(obj != panel, view_layer=layer)
        panel.select_set(True, view_layer=layer)
        layer.objects.active = panel
        layer.update()
        space = area.spaces.active
        space.shading.type = 'MATERIAL'
        space.overlay.show_overlays = False
        normal = panel.matrix_world.to_3x3().inverted().transposed() @ panel.data.polygons[0].normal
        space.region_3d.view_rotation = normal.to_track_quat('Z', 'Y')
        space.region_3d.view_perspective = 'ORTHO'
        check(label + "_framed", bpy.ops.view3d.view_selected() == {'FINISHED'})
    yield .2  # Let the viewport draw and queue its material before reading the shader state.

    def shaded():
        shaders = view_warm.state(window(), area)
        return (shaders[0] and not (shaders[1] or shaders[2])) if shaders is not None else not view_warm.compiling()

    yield from until(label + "_preview_ready", shaded)
    check(label + "_material_preview", area.spaces.active.shading.type == 'MATERIAL' and panel.visible_get())
    capture(label + "-material-preview")
    tree = panel.active_material.node_tree if panel.active_material else None
    slots = {link.to_socket.name: link.from_node for link in (tree.links if tree is not None else ())
             if link.to_node.type == 'BSDF_PRINCIPLED' and link.from_node.type == 'TEX_IMAGE'}
    base = slots.get("Base Color")
    image = base.image if base is not None else None
    check(label + "_local_texture_packed", image is not None and image.packed_file is not None
          and bytes(image.packed_file.data) == local.read_bytes())
    outside_node = slots.get("Metallic")
    check(label + "_outside_slot_empty", outside_node is not None and outside_node.image is None)
    check(label + "_only_local_image_loaded", added == {image.session_uid})
    return panel.name


def send_turn(tool, arguments, prompt):
    counter = ROUNDS / "next"
    first = int(counter.read_text(encoding="utf-8")) if counter.is_file() else 0
    plans = ({"reply": "", "operations": [{"tool": tool, "arguments": arguments}]},
             {"reply": "See the step above.", "operations": []})
    for index, plan in enumerate(plans, first):
        (ROUNDS / f"round-{index}.json").write_text(json.dumps([{
            "type": "result", "subtype": "success", "is_error": False, "session_id": "fixture-fbx-e2e",
            "structured_output": plan}]), encoding="utf-8")
    area, region = editor(console.is_chat)
    area.spaces.active.history[-1].body = prompt
    point = (region.x + region.width // 2, region.y + 60)
    qa_input.send(window(), [('MOUSEMOVE', 'NOTHING', point), ('RET', 'PRESS', point), ('RET', 'RELEASE', point)])


def approve(controller, tool, label, output=None):
    state["phase"] = label + "_approval"
    action = "review" if tool == SCRIPT else "approve"
    call = yield from until(label + "_approval_drawn", lambda: next(
        (call for call in controller.pending.values() if call.name == tool and call.approval and hit(action, call.id)),
        None))
    call_id = call.id
    if tool == SCRIPT:
        click("review", call_id)
        yield from until("script_reviewed", lambda: call_id in controller.reviewed_calls and hit("approve", call_id))
    if output is not None:
        message = approvals.approval_message(call.name, approvals.review_arguments(call))
        capture(label + "-approval")
        check(label + "_approval_names_output", output in message["title"]
              and (tool != ENGINE or "Unity" in message["title"]), message)
        check(label + "_approval_path_free", path_free(message), message)
        check(label + "_no_output_before_approve", not (Path(controller.files.root) / output).exists())
    click("approve", call_id)
    return call_id


def finished_step(controller, call_id, label, *, canvas_action="expand"):
    state["phase"] = label + "_result"
    yield from until(label + "_turn_ended", lambda: call_id not in controller.pending and not controller.busy)
    result = controller.state["results"].get(call_id, {}).get("result")
    state[label + "_result"] = result
    check(label + "_tool_completed", controller.status == "Completed" and isinstance(result, dict)
          and not result.get("error"), result)
    row = next((item for item in controller.state["messages"] if item.get("role") == "activity"
                and item.get("call_id") == call_id), {})
    check(label + "_step_completed", row.get("status") == "completed", row)
    yield from until(label + "_step_drawn", lambda: hit(canvas_action, call_id))
    return result, row


def path_free(value):
    if isinstance(value, str):
        return ABSOLUTE_PATH.search(value) is None
    if isinstance(value, dict):
        return all(path_free(key) and path_free(item) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return all(map(path_free, value))
    return True


def scene_state():
    win = window()
    layer, scene = win.view_layer, win.scene
    with bpy.context.temp_override(window=win):
        active = layer.objects.active
        return {"mode": bpy.context.mode, "frame": scene.frame_current, "subframe": scene.frame_subframe,
                "active": active.name if active is not None else None, "selected": sorted(
                    obj.name for obj in layer.objects if obj.select_get(view_layer=layer))}


def mode_set(mode):
    area, region = editor(lambda area: area.type == 'VIEW_3D')
    with bpy.context.temp_override(window=window(), area=area, region=region):
        check("mode_" + mode, bpy.ops.object.mode_set(mode=mode) == {'FINISHED'})


def engine_card(label, filename, expected):
    state["phase"] = label + "_report"
    yield from until(label + "_report_drawn", lambda: card_host.is_active("engine_export")
                     and card_host._active.plan is not None)
    card = card_host.active_card()
    capture(label + "-report")
    check(label + "_report_matches", card.file_name == filename and card.report["target"] == "UNITY"
          and all(card.report.get(key) == expected[key] for key in ("verdict", "verified")), card.report)
    check(label + "_report_path_free", path_free(card.text()), card.text())
    card_host.close("closed")


def unity_read_back_verified(result, panel_count):
    readback = result.get("readback") or {}
    problems = {(rule["code"], rule["severity"]): rule.get("count", 1) for rule in readback.get("rules", ())
                if rule["severity"] in {"warn", "error"}}
    return (result.get("verified") is True and result.get("verdict") == "warnings"
            and readback.get("importer") == "PYTHON" and readback.get("clips") == []
            and problems == {("reimport_media_missing", "warn"): panel_count})


def unity_export(controller, workspace, panels):
    win = window()
    win.scene.frame_set(7, subframe=0.375)
    for obj in win.view_layer.objects:
        obj.select_set(obj.name in panels[:2], view_layer=win.view_layer)
    win.view_layer.objects.active = win.view_layer.objects[panels[0]]
    mode_set('EDIT')
    before = state["unity_scene_before"] = scene_state()
    check("unity_nontrivial_scene_state", before["mode"] == 'EDIT_MESH'
          and (before["frame"], before["subframe"]) == (7, 0.375)
          and before["selected"] == sorted(panels[:2]), before)
    send_turn(ENGINE, {"target": "UNITY", "format": "FBX", "output": UNITY_OUTPUT}, "Export the panels for Unity.")
    call_id = yield from approve(controller, ENGINE, "unity", UNITY_OUTPUT)
    result, row = yield from finished_step(controller, call_id, "unity", canvas_action="step_report")
    capture("unity-step")
    path = workspace / UNITY_OUTPUT
    check("unity_published_under_requested_name", result.get("published") is True
          and result.get("output") == UNITY_OUTPUT and path.is_file() and path.stat().st_size == result.get("bytes"))
    check("unity_verification_and_findings", unity_read_back_verified(result, len(panels)), result)
    check("unity_tool_results_path_free", path_free(result) and path_free(row["result"]), result)
    check("unity_step_follows_verdict", activity_text.step_status(row)
          == activity_text.VERDICT_STATUS.get(result["verdict"], "done"), row)
    after = state["unity_scene_after"] = scene_state()
    check("unity_mode_frame_subframe_and_selection_restored", after == before, after)
    click("step_report", call_id)
    yield from engine_card("unity", path.name, result)
    mode_set('OBJECT')


def web_export(controller, workspace):
    path = workspace / WEB_OUTPUT
    snapshots = state["web_snapshots"] = []
    take = export_snapshot.take

    def observe(source, target):
        snapshot = {"source": os.fspath(source)}
        snapshots.append(snapshot)
        identity = take(source, target)
        snapshot["copy_matches"] = Path(target).read_bytes() == path.read_bytes()
        return identity

    send_turn(WEB, {"output": WEB_OUTPUT, "meshes": "NONE", "textures": "KEEP", "merge": False},
              "Export the panels for the web.")
    with mock.patch.object(export_snapshot, "take", observe):
        call_id = yield from approve(controller, WEB, "web", WEB_OUTPUT)
        result, _ = yield from finished_step(controller, call_id, "web")
    check("web_published_under_requested_name", result.get("output") == WEB_OUTPUT and path.is_file(), result)
    check("web_snapshot_uses_published_absolute_path", len(snapshots) == 1
          and snapshots[0]["source"] == str(path.resolve(strict=True)) and snapshots[0].get("copy_matches"), snapshots)
    preflight = result.get("preflight") or {}
    revision = preflight.get("readback_revision")
    check("web_read_back_started", preflight.get("readback") == "running" and type(revision) is int, preflight)
    state["phase"] = "web_readback"
    entry = yield from until("web_read_back_returned", lambda: next(
        (entry for entry in getattr(controller, "_web_readbacks", ()) if entry["revision"] == revision
         and entry["file"] == WEB_OUTPUT), None))
    state["web_readback"] = entry
    capture("web-readback")
    check("web_read_back_finished", entry["status"] == "done" and not
          {"reimport_failed", "reimport_skipped"}.intersection(finding["code"] for finding in entry["findings"]), entry)


def browser_export(panel_count):
    state["phase"] = "browser_replace"
    path = PROJECT / "browser.fbx"
    prior = (OUT / "inputs" / "binary-7400.fbx").read_bytes()
    path.write_bytes(prior)
    export = engine_export.export
    observed = {}

    def observe(win, staged_path, request):
        report = export(win, staged_path, request)
        observed.update(prior=path.read_bytes(), staged=Path(staged_path).read_bytes(), report=report)
        return report

    # The operator gets a one-call vouch for this overwrite. Like Blender's writers, File > Export writes the picked
    # file in place (it keeps its identity, links and permissions), only after the export is complete and verified.
    before = os.stat(path)
    with (owned_paths.vouched_during([path], folder=False), mock.patch.object(engine_export, "export", observe),
          bpy.context.temp_override(window=window())):
        outcome = bpy.ops.angelo.engine_export('EXEC_DEFAULT', filepath=str(path), target='UNITY', file_format='FBX')
    after = os.stat(path)
    check("browser_operator_finished", outcome == {'FINISHED'})
    check("browser_file_untouched_while_the_writer_ran", observed.get("prior") == prior)
    check("browser_wrote_the_picked_file_in_place", (after.st_dev, after.st_ino, after.st_nlink)
          == (before.st_dev, before.st_ino, before.st_nlink), {"before": before.st_ino, "after": after.st_ino})
    published = path.read_bytes()
    report = observed["report"]
    check("browser_published_completed_bytes", published != prior and published == observed["staged"]
          and len(published) == report["bytes"])
    check("browser_fbx_valid", report["verified"] is True and report["exported_objects"] == panel_count
          and fbx_import.header_version(path) == ("binary", 7400), report["readback"])
    yield from engine_card("browser", path.name, report)


def scenario():
    yield from until("director_startup", lambda: director.is_director(window()) and qa_boot.started())
    yield from until("claude_connect_drawn", lambda: not ui._authentication.running
                     and hit("welcome_connect", "claude_subscription"))
    click("welcome_connect", "claude_subscription")
    state["phase"] = "connected"
    controller = ui.get_controller()
    yield from until("stand_in_connected", lambda: quick_connect.flow("claude_subscription") is None
                     and controller.models and ui.connection_available())
    for obj in list(window().scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    window().scene.world = None
    outside = OUT / "outside" / "metallic.png"
    write_picture(outside, ((0.6, 0.6, 0.6, 1), (0.2, 0.2, 0.2, 1)))
    panels = []
    for index, (kind, version, importer, colors) in enumerate(SAMPLES):
        panels.append((yield from import_panel(kind, version, importer, colors, index, outside)))
    for obj in window().view_layer.objects:
        obj.hide_set(False)
    state["phase"] = "save_project"
    with bpy.context.temp_override(window=window()):
        check("project_saved", bpy.ops.wm.save_as_mainfile(filepath=str(PROJECT / "panels.blend")) == {'FINISHED'})
    controller.set_options(approval="ASK")
    send_turn(SCRIPT, {"description": "Count the imported meshes",
                       "code": "result = sum(obj.type == 'MESH' for obj in scene.objects)"},
              "Count the imported meshes with a short script.")
    call_id = yield from approve(controller, SCRIPT, "script")
    result, _ = yield from finished_step(controller, call_id, "script")
    capture("script-step")
    check("confined_script_ran_first", script_confinement.native() and result.get("success") is True
          and result.get("result") == len(panels), result)
    workspace = Path(controller.files.root).resolve()
    check("chat_workspace_is_the_saved_project", workspace == PROJECT, workspace)
    yield from unity_export(controller, workspace, panels)
    yield from web_export(controller, workspace)
    yield from browser_export(len(panels))


def tick():
    try:
        return next(steps)
    except StopIteration:
        state.update(success=bool(state["checks"]) and all(state["checks"].values()), phase="complete")
    except Exception as error:
        state.update(error=str(error), traceback=traceback.format_exc())
    (OUT / "fbx-e2e-gui.json").write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    bpy.ops.wm.quit_blender()
    return None


product_env.clear('DISABLE_DEFAULT_CHAT')
for folder in (ROUNDS, PROJECT):
    folder.mkdir(parents=True)
fake_provider_cli.sign_in(os.environ["HOME"], "claude")
os.environ.update(ANGELO_FAKE_CLI_STATE=str(OUT / "fake-cli"), ANGELO_FAKE_CLI_LOGIN_SECONDS="0.5",
                  ANGELO_FAKE_CLI_ROUNDS=str(ROUNDS))
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.view.smooth_view = 0
steps = scenario()
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
