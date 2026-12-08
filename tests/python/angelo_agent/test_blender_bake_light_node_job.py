# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lighting and node maps in the running app: the agent's own start and the Bake Maps card's section.

Real default startup (Director Mode with the chat), real input (``Window.event_simulate``), a stand-in conversation
and no provider, account or network. Checked against doc/angelo/long_jobs.rst, "Lighting maps" and "Node maps":

* the agent: ``angelo_job_start`` (precondition, then execute, each with the arguments as the model wrote them) bakes
  a crate's texture set with Combined, Shadow and Diffuse Color lighting maps and a Noise Texture's Fac as a node map;
  the job ends done with every file, the approval facts name the lighting samples, the shadow map holds lit and
  shaded texels, the person's materials are unchanged and the main thread never stalls half a second;
* the card: clicks choose a Shadow map, 64 samples and the active node's second output from its German list. Bake
  writes those files. A custom packed file that also uses the Shadow filename shows a German refusal at Bake;
* Stop: long lighting sets stopped inside their first pass, inside their third and while their passes are written
  (the batch's progress slots say which), each cancelled with nothing published, no scratch image or Cycles tile file
  left and the material as it was; then a plain bake and a render work, and an invoked multi-pass bake refused for a
  Render Result destination leaves its prefilled images' texels.

Run through ``run_native_suites.py --gui --include test_blender_bake_light_node_job``; check
``bake-light-node-job.json`` for ``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402
import qa_look  # noqa: E402  (the one way a suite changes the interface language, and puts it back)
import qa_waits  # noqa: E402  (the runner's --timeout-scale and machine factor)
import bake_maps_fixtures as fx  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bake-light-node-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WS = OUT / "workspace"
WS.mkdir(exist_ok=True)
REPORT = OUT / "bake-light-node-job.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
ticks = {"last": None, "longest": 0.0}
# The agent names the output by its identifier (Fac); the default file name is its resolved display name (Factor),
# the name the card gets for the same socket (long_jobs.rst, "Node maps").
AGENT_MAPS = {"Combined", "Shadow", "DiffusePassColor", "NoiseTextureFactor"}


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    ticks["last"] = None   # The probe's next gap starts after the capture.
    return path


def card_point(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == "light_output":
            found = found.identifier
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.CARD, region, rect)
    return None


def click(action, value=None):
    """A real click on the card's control: True once pressed. Not drawn yet (below the fold of the card's options), the
    wheel turns over the centre of their scroll box (as test_blender_bake_card_states does) and False is returned:
    Blender handles the turns after this tick, so the caller tries again on the next one."""
    import qa_input
    from angelo_agent import card_host
    point = card_point(action, value)
    turns = state.setdefault("turns", {})
    if point is not None:
        turns.pop(action, None)
        qa_input.press(window(), *point)
        return True
    turns[action] = turns.get(action, 0) + 1
    if turns[action] > 30:
        card = card_host.active_card()
        found = card._node_selection()
        state["measured"]["click_miss"] = {
            "hits": sorted({name for _rect, name, _value in card_host._active.plan.hits}),
            "active_node": [found[0].name, found[1].name] if found else None,
            "scroll": {str(k): box.get("offset") for k, box in card_host._active.plan.scroll.items()}}
        capture("bake-light-node-miss.png")
        raise AssertionError("the card shows no %s %s" % (action, value))
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    boxes = [box["rect"] for box in active.plan.scroll.values()]
    x, y = qa_hit.ipoint(qa_hit.CARD, region, tuple(boxes[0] if boxes else active.plan.card))
    for kind in ('PRESS', 'RELEASE'):
        window().event_simulate(type='WHEELDOWNMOUSE', value=kind, x=x, y=y)
    return False


def rename_pack(current, name):
    card_position = card_point("pack_name")
    x, y = map(int, card_position)
    keys = [("END", "")] + [("BACK_SPACE", "")] * len(current)
    keys += [(letter.upper(), letter) for letter in name] + [("RET", "")]
    for key, value in keys:
        chars = {"unicode": value} if value else {}
        window().event_simulate(type=key, value='PRESS', x=x, y=y, shift=value.isupper(), **chars)
        window().event_simulate(type=key, value='RELEASE', x=x, y=y, shift=value.isupper())


def wait(phase, condition, limit=30):
    """True once ``condition`` holds; raises after ``limit`` seconds (times the runner's scale) in this phase: the
    clocks restart whenever the suite enters a phase anew (``restart_clocks``, each tick)."""
    key = "since_" + phase
    state.setdefault(key, time.monotonic())
    if condition():
        state.pop(key)
        return True
    if time.monotonic() - state[key] > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def build_scene():
    """A crate whose material reads a Noise Texture (the node map), a floor slab that shades its lower half from a
    sun at an angle, and the sun."""
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    scene.render.engine, scene.cycles.device = 'CYCLES', 'CPU'
    bpy.ops.mesh.primitive_cube_add(size=1.5)
    crate = bpy.context.active_object
    crate.name = "Crate"
    tree = fx.Tree("Painted")
    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.name = "Noise Texture"
    crate.data.materials.append(tree.surface(fx.principled(tree, **{"Base Color": noise.outputs["Color"],
                                                                   "Roughness": noise.outputs["Fac"]})))
    tree.nodes.active = noise   # The node the Shader Editor shows active: the card's node map.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.9, 0.0, 1.6))   # Over half of the crate's top.
    lid = bpy.context.active_object
    lid.name, lid.scale = "Lid", (1.5, 3.0, 0.1)
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", 'SUN'))
    sun.data.energy, sun.data.angle = 3.0, 0.0
    sun.rotation_euler = (0.0, 0.35, 0.0)   # Tilted, so the crate's sides are lit too.
    scene.collection.objects.link(sun)
    for obj in scene.objects:
        obj.select_set(obj is crate)
    bpy.context.view_layer.objects.active = crate
    return crate


def tree_state():
    return fx.tree_state(bpy.data.materials["Painted"])


def files_of(record):
    from angelo_agent import job_ui
    folder = job_ui.output_path(record)
    outputs = record["receipt"].get("outputs", [])
    return folder, {entry["map"] for entry in outputs}, outputs


def finish(error=None):
    if state.get("look"):   # Restore the run's own look before quitting.
        qa_look.restore(state.pop("look"))
    if error:
        state.update(phase="failed", success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(checks) and all(checks.values()))
    state["failed_checks"] = [name for name, passed in checks.items() if not passed]
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    print("ANGELO_BAKE_LIGHT_NODE_JOB", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def start_agent_job(overrides=None):
    from angelo_agent import job_start_wait
    from angelo_agent.blender_tools import BlenderExecutor
    from angelo_agent.files import FileWorkspace
    from angelo_agent.scene_queries import object_handle
    controller = SimpleNamespace(files=FileWorkspace(WS), state={"id": "suite-chat"},
                                 executing_call=SimpleNamespace(id="call-1"))
    arguments = {"kind": "BAKE_MAPS", "target": object_handle(bpy.data.objects["Crate"]), "output": "bakes/lit",
                 "resolution": [128, 128], "samples": 16, "material": True,
                 "light_maps": [{"map": "COMBINED"}, {"map": "SHADOW"}, {"map": "DIFFUSE", "passes": ["COLOR"]}],
                 "node_maps": [{"material": "Painted", "node": "Noise Texture", "output": "Fac"}]}
    arguments.update(overrides or {})

    def executor():
        value = BlenderExecutor(window())
        value.studio_context = controller
        return value
    executor().precondition("angelo_job_start", json.loads(json.dumps(arguments)))
    return job_start_wait.started(executor().execute("angelo_job_start", json.loads(json.dumps(arguments))))


def step():
    from angelo_agent import card_host, director, job_ui
    phase = state["phase"]
    now = time.monotonic()
    if ticks["last"] is not None and phase in ("agent_running", "card_running"):
        ticks["longest"] = max(ticks["longest"], now - ticks["last"])
    ticks["last"] = now
    assert now - started < 600 * qa_waits.timeout_scale(), "Suite timed out in " + phase
    if phase == "boot":
        if not (qa_boot.started() and director.is_director(window())):
            return .3
        build_scene()
        state["tree_before"] = tree_state()
        result = start_agent_job()
        state["measured"]["agent_start"] = {key: result.get(key) for key in ("job", "status", "error", "error_code")}
        state["agent_job"] = result.get("job")
        checks["the_agents_start_with_light_and_node_maps_is_taken"] = result.get("status") in {
            "queued", "starting", "running", "done"}
        state["phase"] = "agent_running"
        return .05
    if phase == "agent_running":
        record = job_ui.manager().record(state["agent_job"])
        if record["status"] not in {"done", "failed", "cancelled", "interrupted"}:
            return .05
        folder, maps, outputs = files_of(record)
        state["measured"]["agent"] = {key: record.get(key) for key in ("status", "reason", "receipt", "detail")}
        checks["the_agent_job_is_done"] = record["status"] == "done"
        checks["every_lighting_and_node_map_is_written"] = AGENT_MAPS <= maps and folder is not None and all(
            (folder / entry["file"]).is_file() for entry in outputs)
        checks["the_material_maps_are_written_too"] = "BaseColor" in maps
        checks["the_approval_names_the_lighting_samples"] = record["detail"].get("light_samples") == 16
        shadow = next((entry for entry in outputs if entry["map"] == "Shadow"), None)
        if shadow is not None and folder is not None:
            values = fx.read_file(folder / shadow["file"])[..., 0]
            state["measured"]["shadow_share_lit"] = round(float((values > 0.5).mean()), 3)
            checks["the_shadow_map_holds_lit_and_shaded_texels"] = 0.05 < float((values > 0.5).mean()) < 0.95
        checks["the_persons_material_is_unchanged"] = tree_state() == state["tree_before"]
        state["measured"]["longest_main_thread_gap_s"] = round(ticks["longest"], 3)
        checks["the_main_thread_never_stalled_half_a_second"] = ticks["longest"] < 0.5
        with bpy.context.temp_override(window=window()):
            bpy.ops.angelo.bake_maps()
        state["phase"] = "card"
        return .5
    if phase == "card":
        if not wait(phase, lambda: card_host.is_active("bake_maps") and card_host._active.plan is not None):
            return .2
        if not click("light_toggle"):
            return .2
        state["phase"] = "card_open"
        return .5
    if phase == "card_open":   # Each click lands after qa_input's armed delay: wait for the card to change.
        card = card_host.active_card()
        if not wait(phase, lambda: card.light.expanded, limit=10):
            return .2
        checks["the_section_opens_with_a_click"] = True
        if not click("light", "SHADOW"):
            return .2
        state["phase"] = "card_shadow"
        return .4
    if phase == "card_shadow":
        card = card_host.active_card()
        if not wait(phase, lambda: "SHADOW" in card.light.lights, limit=10):
            return .2
        if not click("light_samples", "64"):
            return .2
        state["phase"] = "card_samples"
        return .4
    if phase == "card_samples":
        card = card_host.active_card()
        if not wait(phase, lambda: card.light.samples == 64, limit=10):
            return .2
        if not click("light_node"):
            return .2
        state["phase"] = "card_node_wait"
        return .4
    if phase == "card_node_wait":
        card = card_host.active_card()
        if not wait(phase, lambda: card.light.node, limit=10):
            return .2
        # The node's output list, drawn in German (the card's new text in another language), and its second output
        # chosen with clicks: the request and the file follow the chosen socket, not the node's first.
        state["look"] = qa_look.apply(language="de_DE")
        state["phase"] = "card_output_list"
        return .4
    if phase == "card_output_list":
        if not click("light_output_open"):
            return .2
        state["phase"] = "card_output_open"
        return .4
    if phase == "card_output_open":
        card = card_host.active_card()
        if not wait(phase, lambda: card.light.open, limit=10):
            return .2
        from angelo_agent import bake_maps_card_light
        from angelo_agent.ui_text import iface_
        state["measured"]["output_label_de"] = iface_(bake_maps_card_light.OUTPUT)
        checks["the_output_list_is_drawn_in_german"] = (
            bpy.app.translations.locale == "de_DE" and iface_(bake_maps_card_light.OUTPUT) != "Output")
        capture("bake-light-node-1-output-list-de.png")
        if not click("light_output", "Color"):
            return .2
        state["phase"] = "card_output"
        return .4
    if phase == "card_output":
        card = card_host.active_card()
        if not wait(phase, lambda: card.light.node and card.light.node.identifier == "Color" and not card.light.open,
                    limit=10):
            return .2
        qa_look.restore(state.pop("look"))
        state["phase"] = "card_node"
        return .4
    if phase == "card_node":
        card = card_host.active_card()
        card.size = 1024   # The card's smallest size (its Size control), so a CPU bake ends in time.
        card._version += 1
        card_host.refresh("bake_maps")
        request = card.request()
        state["measured"]["card_request"] = request
        outputs = [socket for socket in bpy.data.materials["Painted"].node_tree.nodes["Noise Texture"].outputs
                   if socket.enabled and socket.type in {"RGBA", "VALUE", "VECTOR"}]
        socket = next(socket for socket in outputs if socket.identifier == "Color")   # Chosen in the list.
        checks["the_chosen_output_is_not_the_nodes_first"] = outputs.index(socket) > 0
        state["node_file"] = "NoiseTexture" + "".join(ch for ch in socket.name if ch.isalnum())   # Its default name.
        checks["the_card_asks_for_exactly_the_chosen_maps"] = (
            request.get("light_maps") == [{"map": "SHADOW"}] and request.get("samples") == 64
            and request.get("node_maps") == [{"material": "Painted", "node": "Noise Texture",
                                              "output": socket.identifier}])   # The chosen one; default name.
        capture("bake-light-node-1-card-section.png")
        if not click("bake"):
            return .2
        state["phase"] = "card_running"
        return .2
    if phase == "card_running":
        card = card_host.active_card()
        if card is None or card.record is None:
            wait(phase, lambda: False, limit=20)
            return .2
        record = job_ui.manager().record(card.job)
        if record["status"] not in {"done", "failed", "cancelled", "interrupted"}:
            wait(phase, lambda: False, limit=400)
            return .2
        folder, maps, outputs = files_of(record)
        state["measured"]["card"] = {key: record.get(key) for key in ("status", "reason", "receipt")}
        checks["the_card_job_is_done"] = record["status"] == "done"
        checks["the_card_writes_its_shadow_and_node_maps"] = {"Shadow", state["node_file"]} <= maps and all(
            (folder / entry["file"]).is_file() for entry in outputs)
        checks["the_persons_material_is_still_unchanged"] = tree_state() == state["tree_before"]
        checks["the_card_job_leaves_no_scratch_reference"] = no_scratch_references()   # Review r13.
        state["phase"] = "card_done"
        return .8
    if phase == "card_done":
        capture("bake-light-node-2-card-done.png")
        card_host.close()
        state["look"] = qa_look.apply(language="de_DE")
        with bpy.context.temp_override(window=window()):
            bpy.ops.angelo.bake_maps()
        state["phase"] = "refusal_card"
        return .5
    if phase == "refusal_card":
        if not wait(phase, lambda: card_host.is_active("bake_maps") and card_host._active.plan is not None):
            return .2
        if not click("pack_toggle"):
            return .2
        state["phase"] = "refusal_pack"
        return .3
    if phase == "refusal_pack":
        if not wait(phase, lambda: card_host.active_card().pack.expanded):
            return .2
        if not click("pack_name"):
            return .2
        state["phase"] = "refusal_name"
        return .3
    if phase == "refusal_name":
        field = card_host.active_card().pack.name
        if not wait(phase, lambda: field.editing):
            return .2
        rename_pack(field.text, "Shadow")
        state["phase"] = "refusal_lighting"
        return .3
    if phase == "refusal_lighting":
        if not wait(phase, lambda: card_host.active_card().pack.name.text == "Shadow"):
            return .2
        if not click("light_toggle"):
            return .2
        state["phase"] = "refusal_shadow"
        return .3
    if phase == "refusal_shadow":
        if not wait(phase, lambda: card_host.active_card().light.expanded):
            return .2
        if not click("light", "SHADOW"):
            return .2
        state["phase"] = "refusal_bake"
        return .3
    if phase == "refusal_bake":
        if not wait(phase, lambda: "SHADOW" in card_host.active_card().light.lights):
            return .2
        if not click("bake"):
            return .2
        state["phase"] = "refusal_notice"
        return .3
    if phase == "refusal_notice":
        card = card_host.active_card()
        if not wait(phase, lambda: card.refused):
            return .2
        notices = [op[3]["title"] for op in card_host._active.plan.ops if op[:2] == ("kit", "notice")]
        if not wait("refusal_drawn", lambda: card.error in notices):
            return .2
        state["measured"]["pack_refusal_de"] = card.error
        checks["the_pack_filename_refusal_is_drawn_in_german"] = (
            bpy.app.translations.locale == "de_DE" and card.error ==
            "Shadow ist bereits ein Map-Dateiname. Geben Sie der benutzerdefinierten gepackten Map einen anderen Namen.")
        checks["the_pack_filename_refusal_does_not_submit_a_job"] = card.job is None and not job_ui.manager().has_work()
        capture("bake-light-node-3-pack-refusal-de.png")
        card_host.close()
        qa_look.restore(state.pop("look"))
        # Long lighting sets stopped while their one-session bake (the runner's LIGHTS step) runs. A multi-pass bake
        # reports one progress over its slots (each pass of n, then the writing, a slot of 1/(n+1)), so the moment is
        # known: inside the first pass, inside the third, and while the passes are written. Each ends cancelled,
        # publishes nothing and leaves nothing of the job (scratch images, nodes, the material, Cycles' tile files).
        state["scratch_before"] = len([i for i in bpy.data.images if i.name.startswith("Angelo Bake")])
        state["tile_files_before"] = tile_files()
        # Tiles of 256 under 1K and 2K bakes: Cycles writes them to disk and reads them back, so a Stop meets that
        # path too (the files must be removed either way). Put back after the stops.
        scene = bpy.context.scene
        state["tiling"] = (scene.cycles.use_auto_tile, scene.cycles.tile_size)
        scene.cycles.use_auto_tile, scene.cycles.tile_size = True, 256
        state["stops"] = ["inside_the_first_pass", "inside_the_third_pass", "while_writing"]
        state["phase"] = "stop_start"
        return .2
    if phase == "stop_start":
        moment = state["stops"][0]
        size = 2048 if moment == "while_writing" else 1024   # Writing lasts long enough to be stopped in.
        result = start_agent_job({"output": "bakes/stopped-" + moment, "resolution": [size, size], "samples": 512,
                                  "light_maps": [{"map": "COMBINED"}, {"map": "GLOSSY"}, {"map": "DIFFUSE"},
                                                 {"map": "SHADOW"}], "material": False})
        state.update(stop_job=result.get("job"), stop_peak=0.0, phase="stop_running")
        return .2
    if phase == "stop_running":
        from angelo_agent.job_runners import native
        record = job_ui.manager().record(state["stop_job"])
        runner = job_ui.manager().runners.get(state["stop_job"])
        run = getattr(runner, "run", None)
        if record["status"] in {"done", "failed", "cancelled", "interrupted"}:
            checks["the_%s_stop_reached_the_one_session_bake" % state["stops"][0]] = False
            finish()
            return None
        progress = native().progress(runner.scene, "OBJECT_BAKE") if run is not None else None
        in_lights = run is not None and run.step.bake_type == "LIGHTS" and progress is not None
        if in_lights:
            moment = state["stops"][0]
            peak = state["stop_peak"]
            state["stop_peak"] = max(peak, progress)
            slots = len(run.step.key) + 1   # Four maps' passes, then writing them.
            images = len(run.step.key) + 1   # Each map's image and the coverage, written in turn.
            window_of = {"inside_the_first_pass": (0.25, 1.0), "inside_the_third_pass": (2.25, 3.0),
                         # After the first image was written: the writing itself is stopped, not its start.
                         "while_writing": (slots - 1.0 + 1.0 / images, slots)}[moment]
            ready = window_of[0] / slots <= progress < window_of[1] / slots
            if ready:
                state["measured"]["stop_at_" + moment] = {"progress": round(progress, 3), "peak": round(peak, 3)}
                job_ui.manager().cancel(state["stop_job"], by="user")
                state["stop_sent"] = time.monotonic()
                state["phase"] = "stop_wait"
                return .05
        wait(phase + state["stops"][0], lambda: False, limit=300)
        return .02
    if phase == "stop_wait":
        record = job_ui.manager().record(state["stop_job"])
        if record["status"] not in {"done", "failed", "cancelled", "interrupted"}:
            wait(phase, lambda: False, limit=120)
            return .1
        moment = state["stops"].pop(0)
        state["measured"]["stop_seconds_" + moment] = round(time.monotonic() - state["stop_sent"], 2)
        checks["stop_%s_ends_the_set_cancelled" % moment] = record["status"] == "cancelled"
        checks["stop_%s_publishes_nothing" % moment] = job_ui.output_path(record) is None
        checks["stop_%s_leaves_no_scratch_image" % moment] = len(
            [i for i in bpy.data.images if i.name.startswith("Angelo Bake")]) == state["scratch_before"]
        checks["stop_%s_leaves_the_material_as_it_was" % moment] = tree_state() == state["tree_before"]
        checks["stop_%s_leaves_no_scratch_reference" % moment] = no_scratch_references()
        checks["stop_%s_leaves_no_cycles_tile_file" % moment] = tile_files() <= state["tile_files_before"]
        if state["stops"]:
            state["phase"] = "stop_start"
            return .2
        state["phase"] = "after_stops"
        return .2
    if phase == "after_stops":
        scene = bpy.context.scene
        scene.cycles.use_auto_tile, scene.cycles.tile_size = state.pop("tiling")
        # After every Stop: a plain bake and a render still work, and an invoked multi-pass bake (the bake job's own
        # path) that is refused leaves its images' texels as they were (review r3 M4, S1).
        checks["a_plain_bake_works_after_the_stops"] = plain_bake_works()
        state["render"] = start_render()
        state["phase"] = "render_wait"
        return .5
    if phase == "render_wait":
        if bpy.app.is_job_running('RENDER') or not (state["render"]["done"] or state["render"]["cancelled"]):
            wait(phase, lambda: False, limit=120)
            return .1
        checks["a_render_works_after_the_stops"] = end_render(state.pop("render"))
        state["refused"] = refusal_target()
        invoke_passes(state["refused"][2], ["EMIT\t\tRefusedFirst", "COVERAGE\t\tRefusedCover"])
        state["phase"] = "good_invoke"
        return .5
    if phase == "good_invoke":
        if bpy.app.is_job_running('OBJECT_BAKE'):
            wait(phase, lambda: False, limit=60)
            return .1
        first, cover, target = state["refused"]
        checks["an_invoked_bake_marks_its_first_image_complete"] = first.get("angelo_bake_complete") == 1
        refill(first, 0.5)
        refill(cover, 0.25)
        # Its second pass image a Render Result, its passes led by blank lines: refused before anything is cleared.
        result = bpy.data.images.get("Render Result")
        invoke_passes(target, ["EMIT\t\tRefusedFirst", "EMIT\t\t%s" % (result.name if result else "No Such Image"),
                               "COVERAGE\t\tRefusedCover"], blank_led=True)
        state["phase"] = "refused_invoke"
        return .5
    if phase == "refused_invoke":
        if bpy.app.is_job_running('OBJECT_BAKE'):
            wait(phase, lambda: False, limit=60)
            return .1
        first, cover, target = state.pop("refused")
        checks["a_refused_invoked_bake_leaves_its_images"] = bool(
            (pixels(first) == 0.5).all() and (pixels(cover) == 0.25).all())
        # The earlier successful run's outcome on the first image does not survive the refused, blank-led run.
        checks["a_refused_invoked_bake_clears_an_earlier_outcome"] = first.get("angelo_bake_complete") == 0
        for image in (first, cover):
            bpy.data.images.remove(image)
        material = target.data.materials[0]
        bpy.data.objects.remove(target)
        bpy.data.materials.remove(material)
        finish()
        return None
    return .2


def tile_files():
    """Cycles' temporary tile buffers in Blender's temporary folder (it writes a tile there and reads it back)."""
    folder = Path(bpy.app.tempdir)
    return {path.name for path in folder.glob("*tile*")} if folder.is_dir() else set()


def pixels(image):
    values = numpy.empty(len(image.pixels), dtype=numpy.float32)
    image.pixels.foreach_get(values)
    return values


def plain_bake_works():
    """Blender's own Emit bake of the crate into a small image, run to its end."""
    crate = bpy.data.objects["Crate"]
    image = bpy.data.images.new("AfterStops", 64, 64, float_buffer=True)
    material = crate.active_material
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image, previous = image, material.node_tree.nodes.active
    material.node_tree.nodes.active = node
    try:
        with bpy.context.temp_override(window=window(), active_object=crate, object=crate, selected_objects=[crate],
                                       selected_editable_objects=[crate]):
            return bpy.ops.object.bake(type='EMIT', margin=0) == {'FINISHED'} and image.is_dirty
    finally:
        material.node_tree.nodes.remove(node)
        material.node_tree.nodes.active = previous
        bpy.data.images.remove(image)


def start_render():
    """A small render of the scene as a person starts one (F12: the render job), its settings held to put back. The
    synchronous ``render.render()`` from a timer is not used: on Metal development builds it trips an assertion in
    Blender's own engine GPU context teardown with no bake involved (reported to the release coordinator)."""
    scene = bpy.context.scene
    held = (scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage,
            scene.cycles.samples, scene.camera, bpy.context.preferences.view.render_display_type)
    camera = None
    if scene.camera is None:
        camera = bpy.data.objects.new("AfterStopsCamera", bpy.data.cameras.new("AfterStopsCamera"))
        camera.location = (0.0, -6.0, 3.0)
        scene.collection.objects.link(camera)
        scene.camera = camera
    scene.render.resolution_x = scene.render.resolution_y = 32
    scene.render.resolution_percentage, scene.cycles.samples = 100, 1
    bpy.context.preferences.view.render_display_type = 'NONE'   # No render window: the suite's window stays put.
    run = {"held": held, "camera": camera, "done": False, "cancelled": False, "handlers": []}

    def complete(*_args):
        run["done"] = True

    def cancel(*_args):
        run["cancelled"] = True

    for handlers, function in ((bpy.app.handlers.render_complete, complete),
                               (bpy.app.handlers.render_cancel, cancel)):
        handlers.append(function)
        run["handlers"].append((handlers, function))
    with bpy.context.temp_override(window=window()):
        run["started"] = bpy.ops.render.render('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
    if not run["started"]:
        run["cancelled"] = True
    return run


def end_render(run):
    """Whether the render ran to completion; the scene's settings put back."""
    scene = bpy.context.scene
    for handlers, function in run["handlers"]:
        handlers.remove(function)
    (scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage,
     scene.cycles.samples, scene.camera, bpy.context.preferences.view.render_display_type) = run["held"]
    camera = run["camera"]
    if camera is not None:
        data = camera.data
        bpy.data.objects.remove(camera)
        bpy.data.cameras.remove(data)
    return run["started"] and run["done"] and not run["cancelled"]


def refusal_target():
    """A plane, its material's active image the first pass image; the first and coverage images prefilled."""
    mesh = bpy.data.meshes.new("Refused")
    mesh.from_pydata([(-1, -1, 3), (1, -1, 3), (1, 1, 3), (-1, 1, 3)], [], [(0, 1, 2, 3)])
    mesh.uv_layers.new(name="UVMap")
    target = bpy.data.objects.new("Refused", mesh)
    bpy.context.scene.collection.objects.link(target)
    material = bpy.data.materials.new("RefusedMat")
    if material.node_tree is None:
        material.use_nodes = True
    target.data.materials.append(material)
    images = []
    for name, value in (("RefusedFirst", 0.5), ("RefusedCover", 0.25)):
        image = bpy.data.images.new(name, 8, 8, alpha=True, float_buffer=True, is_data=True)
        refill(image, value)
        images.append(image)
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = images[0]
    material.node_tree.nodes.active, node.select = node, True
    return images[0], images[1], target


def no_scratch_references():
    """No scene keeps the scratch image references a set holds while it runs (bake_maps_scratch.SCRATCH_REFS)."""
    from angelo_agent import bake_maps_scratch
    return not any(bake_maps_scratch.SCRATCH_REFS in scene for scene in bpy.data.scenes)


def refill(image, value):
    image.pixels.foreach_set(numpy.full(len(image.pixels), value, numpy.float32))
    image.update()


def invoke_passes(target, lines, blank_led=False):
    """An invoked multi-pass bake (the bake job's own path) of ``lines``; a refusal at invoke is reported only."""
    passes = "\n\n".join([""] + lines) if blank_led else "\n".join(lines)
    with bpy.context.temp_override(window=window(), active_object=target, object=target, selected_objects=[target],
                                   selected_editable_objects=[target]):
        try:
            bpy.ops.object.bake('INVOKE_DEFAULT', type='EMIT', margin=0, use_clear=True, target='IMAGE_TEXTURES',
                                save_mode='INTERNAL', angelo_passes=passes)
        except RuntimeError:
            pass   # Refused at invoke: reported, nothing started.


def restart_clocks():
    """A phase entered anew starts its waits' clocks afresh: a stop's wait, entered once per stop, measures that stop
    (2026-12-02, Mac 1: the third stop's wait inherited the first stop's start and timed out at its first poll)."""
    if state.get("clock_phase") != state.get("phase"):
        for key in [key for key in state if key.startswith("since_")]:
            state.pop(key)
        state["clock_phase"] = state.get("phase")


def tick():
    try:
        restart_clocks()
        return step()
    except Exception as error:
        finish(error)
        return None


import qa_input  # noqa: E402  (a phase never reads a click's effect before the click was sent)
bpy.app.timers.register(qa_boot.gated(qa_input.after_clicks(tick)), first_interval=1.0, persistent=True)
