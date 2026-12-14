# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real WM render jobs retain their starting chat when the script region ends.

The compositor is a second writer, independent of the still's path checked at operator entry. The same File
Output node writes for its own chat and refuses another. The mixed-input case targets the writer's own folder,
so the file gate alone would allow it. The other item on the same node still writes. Run with --gui.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
import uuid
from pathlib import Path

import addon_utils
import bpy

import qa_boot
import qa_waits
from confinement_attacks_admit import admit, clear_chat_roots, publish_chat_roots

OUT = Path(os.environ["ANGELO_QA_DIR"])
REPORT = {"success": False, "phase": "boot", "checks": {}}
STARTED = time.monotonic()

addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.view.render_display_type = 'NONE'
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False

from angelo_agent import chat_workspace, grant_authority, live_windows, script_confinement, ui  # noqa: E402

CHATS = {}
OUTPUT_TREE = "Chat Render Passes"


def script(role, call, source, **values):
    identity, workspace = CHATS[role]
    key = grant_authority.call_key(identity, call)
    ns = {"__name__": "__angelo_script__", "bpy": bpy, "OWN": str(workspace), "TREE": OUTPUT_TREE, **values}
    admit(key, source)
    script_confinement.run_confined(source, ns, None, key)
    return ns.get("out")


def start_render(role, phase):
    window = live_windows.windows(bpy.context.window_manager, temporary=False)[0]
    with bpy.context.temp_override(window=window):
        result = script(role, phase, """
bpy.context.scene.render.filepath = OWN + '/' + FRAME
out = sorted(bpy.ops.render.render('INVOKE_DEFAULT', write_still=True))
""", FRAME=phase + ".png")
    REPORT[phase] = result
    if result != ["RUNNING_MODAL"]:
        raise AssertionError(f"{phase} did not start a window-manager job: {result!r}")
    REPORT["phase"] = phase


def prepare():
    for role in ("a", "b"):
        identity = str(uuid.uuid4())
        workspace = chat_workspace.ensure(ui.state_directory(), identity)
        publish_chat_roots(identity, workspace)
        CHATS[role] = identity, workspace
    scene = bpy.context.scene
    if scene.camera is None:
        camera = bpy.data.objects.new("Chat Render Camera", bpy.data.cameras.new("Chat Render Camera"))
        scene.collection.objects.link(camera)
        scene.camera = camera
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x = scene.render.resolution_y = 16
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.use_compositing = True
    tree = bpy.data.node_groups.new(OUTPUT_TREE, 'CompositorNodeTree')
    scene.compositing_node_group = tree
    tree.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    layers, result = tree.nodes.new('CompositorNodeRLayers'), tree.nodes.new('NodeGroupOutput')
    output = tree.nodes.new('CompositorNodeOutputFile')
    output.name, output.file_name = "Passes", "beauty-"
    output.format.media_type, output.format.file_format = 'IMAGE', 'PNG'
    output.file_output_items.new('RGBA', 'Beauty')
    output.file_output_items.new('RGBA', 'Alternate')
    tree.links.new(layers.outputs["Image"], result.inputs[0])
    tree.links.new(layers.outputs["Image"], output.inputs["Beauty"])
    tree.links.new(layers.outputs["Image"], output.inputs["Alternate"])
    script("a", "own-directory", "bpy.data.node_groups[TREE].nodes['Passes'].directory = OWN + '/passes'")


def finish():
    for identity, _ in CHATS.values():
        clear_chat_roots(identity)
    (OUT / "chat-folder-invoke.json").write_text(json.dumps(REPORT, indent=2))
    bpy.ops.wm.quit_blender()


def tick():
    try:
        if time.monotonic() - STARTED > 180 * qa_waits.timeout_scale():
            raise TimeoutError("The chat render fixture did not finish.")
        phase = REPORT["phase"]
        if phase == "boot":
            prepare()
            start_render("b", "foreign-pass")
            return 0.1
        if bpy.app.is_job_running('RENDER'):
            return 0.1
        checks = REPORT["checks"]
        a, b = CHATS["a"][1], CHATS["b"][1]
        if phase == "foreign-pass":
            checks["b_render_job_wrote_its_still"] = (b / "foreign-pass.png").is_file()
            checks["b_render_job_refused_as_pass_path"] = not list((a / "passes").rglob("*.png"))
            start_render("a", "own-pass")
        elif phase == "own-pass":
            checks["a_render_job_wrote_its_still_and_pass"] = (a / "own-pass.png").is_file() and bool(
                list((a / "passes").rglob("*.png")))
            script("b", "new-directory", "bpy.data.node_groups[TREE].nodes['Passes'].directory = OWN + '/passes'")
            script("a", "pass-name",
                   "bpy.data.node_groups[TREE].nodes['Passes'].file_output_items[0].name = 'ChosenByA'")
            start_render("b", "mixed-pass")
        elif phase == "mixed-pass":
            checks["b_render_job_wrote_its_still_with_mixed_pass"] = (b / "mixed-pass.png").is_file()
            passes = list((b / "passes").rglob("*.png"))
            checks["b_render_job_refused_mixed_provenance_in_its_own_folder"] = not any(
                "ChosenByA" in path.name for path in passes)
            checks["b_render_job_wrote_the_sibling_item"] = any("Alternate" in path.name for path in passes)
            script("b", "take-pass-name",
                   "bpy.data.node_groups[TREE].nodes['Passes'].file_output_items[0].name = 'ChosenByB'")
            start_render("b", "adopted-pass")
        else:
            checks["b_render_job_writes_a_pass_after_choosing_its_inputs"] = (b / "adopted-pass.png").is_file() and any(
                "ChosenByB" in path.name for path in (b / "passes").rglob("*.png"))
            REPORT.update(phase="complete", success=all(checks.values()))
            finish()
            return None
    except Exception:   # noqa: BLE001 - the native runner reads the failed receipt.
        REPORT["error"] = traceback.format_exc()
        finish()
        return None
    return 0.1


bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5)
