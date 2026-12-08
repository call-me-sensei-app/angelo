# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's admission against real Blender jobs in the running app, through the Bake Maps card.

Real default startup (Director with the chat), real input (``Window.event_simulate``), no provider, account or
network. Checked against doc/angelo/long_jobs.rst, "Node maps" (admission waits while a job's thread evaluates the
file's scenes), 2.2.0 reviews r24 to r26:
* a scene thumbnail of another scene no window evaluated (its set-up evaluates it, B10; once done its middle shows
  the scene's orange cube on its black background) refuses the card's admission (``job_host._admit``, the card's
  own) and a runner admitted before it refuses at its start (``Runner.start`` admits again), WRITER_BUSY by name,
  before the cage's reach, planning or the viewport fallback runs, and material discovery through a recording view
  layer makes no native render query (idle, the same query answers with the material a render-only Set Material
  gives); a material preview (a copy in its own Main) never refuses. A second scene nothing evaluated, asked for
  while that thumbnail runs, stays unevaluated with no image (its first evaluation would sync view layers the job's
  thread may write, r32): its job waits, and starts by itself once the thumbnail ends, evaluating the graph and
  drawing the cube (r33: nothing has to ask again). A third one waits the same way while a point-cache bake (a
  writer without WM_JOB_EXCL_RENDER, which already held previews) runs, and is drawn once it ends (r34).
  The worker is started by an RNA call (``ID.asset_generate_preview``): an operator called from Python refreshes
  the view layer after it returns, under a worker that already runs, which no person's import does;
* the card end to end: its Bake admitted while the file is idle and queued (the person's operation in progress),
  then a thumbnail started and the manager's own ``poll`` dequeues it. The job fails WRITER_BUSY; the failed card
  draws the busy sentence in the interface language (its rows read back in reading order, right-to-left languages
  included; the sentence translated here, not by the card's helper) and offers Try Again. Once the thumbnail ends,
  Try Again bakes the same request to done. At every bake's invocation the job's scene holds the runner's own
  reference to that step's scratch images (``hold_scratch``), and none is left once done.

Run through ``run_native_suites.py --gui --include test_blender_bake_writers_gui``; check bake-writers-gui.json for
``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402
import qa_waits  # noqa: E402  (the runner's --timeout-scale and machine factor)
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bake-writers-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "bake-writers-gui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
ctx = {"staged": []}
OTHER = "Writers Other"
COLD = "Writers Cold"   # The same camera, cube and world; never shown either.
LATE = "Writers Late"   # Again, asked for while a point-cache bake runs.


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def press(x, y, delay=None):
    import qa_input
    qa_input.press(window(), x, y, qa_input.DELAY if delay is None else delay)


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    if active is None or active.plan is None:
        return None
    area = next((a for a in window().screen.areas if a.session_uid == active.area), None)
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area is not None else None
    for rect, name, found in reversed(active.plan.hits):
        if region is not None and name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.CARD, region, rect)
    return None


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BAKE_WRITERS_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=60):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def build_scene():
    """The target (a UV cube, a noise base colour: baked, never folded) in the window's scene; another scene with a
    camera and a cube, its render view layer evaluated so its thumbnail draws something."""
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=1.5)
    target = bpy.context.active_object
    target.name = "WritersTarget"
    material = bpy.data.materials.new("WritersPaint")
    material.use_nodes = True
    tree = material.node_tree
    noise = tree.nodes.new("ShaderNodeTexNoise")
    tree.links.new(noise.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    target.data.materials.append(material)
    target.select_set(True)
    bpy.context.view_layer.objects.active = target
    other = bpy.data.scenes.new(OTHER)
    camera = bpy.data.objects.new("WritersCamera", bpy.data.cameras.new("WritersCamera"))
    camera.location, camera.rotation_euler = (0.0, -6.0, 0.0), (1.5708, 0.0, 0.0)
    other.collection.objects.link(camera)
    other.camera = camera
    other.collection.objects.link(bpy.data.objects.new("WritersOtherCube", target.data.copy()))
    # A flat black background and one bright cube colour: the thumbnail's middle tells the cube from the background.
    other.world = bpy.data.worlds.new("WritersBlack")
    other.world.color = (0.0, 0.0, 0.0)
    shading = other.display.shading
    shading.background_type, shading.color_type, shading.single_color = 'WORLD', 'SINGLE', (1.0, 0.6, 0.1)
    for name in (COLD,):
        cold = bpy.data.scenes.new(name)
        for obj in other.collection.objects:
            cold.collection.objects.link(obj)
        cold.camera, cold.world = camera, other.world
        cold.display.shading.background_type, cold.display.shading.color_type = 'WORLD', 'SINGLE'
        cold.display.shading.single_color = (1.0, 0.6, 0.1)
    # Never evaluated (no window shows it, nothing updates it): the thumbnail's set-up evaluates its graph on the main
    # thread before the job starts (render_preview.cc, scene_preview_depsgraph; a null evaluated scene crashed, B10).
    query = bpy.data.objects.new("WritersQuery", target.data.copy())   # Shades another material only at render.
    scene.collection.objects.link(query)
    query.data.materials.clear()
    query.data.materials.append(bpy.data.materials.new("WritersQueryOwn"))
    render_only_material(query, bpy.data.materials.new("WritersQueryRendered"))
    return target


class RecordingLayer:
    """The real view layer, counting the native render-material queries made through it."""

    def __init__(self, layer):
        self.layer, self.queries = layer, 0

    def angelo_render_materials(self, obj):
        self.queries += 1
        return self.layer.angelo_render_materials(obj)

    def __getattr__(self, name):
        return getattr(self.layer, name)


def render_only_material(obj, material):
    """A Geometry Nodes Set Material on every face, enabled for render only: the render evaluation shades
    ``material``, the viewport the object's own slot."""
    group = bpy.data.node_groups.new("WritersRenderOnly", "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    entry, leave = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    setter = group.nodes.new("GeometryNodeSetMaterial")
    setter.inputs["Material"].default_value = material
    group.links.new(entry.outputs[0], setter.inputs["Geometry"])
    group.links.new(setter.outputs["Geometry"], leave.inputs[0])
    modifier = obj.modifiers.new("WritersRenderOnly", "NODES")
    modifier.node_group, modifier.show_viewport, modifier.show_render = group, False, True


def native_query(name):
    """Material discovery through a recording view layer: the materials (or the refusal's code), the count of native
    render queries it made and whether the viewport fallback ran."""
    from angelo_agent import bake_maps_plan
    from angelo_agent.job_spec import JobRequestError
    layer = RecordingLayer(bpy.context.view_layer)
    with mock.patch.object(bake_maps_plan, "_viewport_materials", wraps=bake_maps_plan._viewport_materials) as viewport:
        try:
            found = [material.name for material in bake_maps_plan.materials_of([bpy.data.objects["WritersQuery"]],
                                                                                layer, {})]
        except JobRequestError as error:
            found = error.code
    state["measured"][name] = {"result": found, "queries": layer.queries, "viewport_fallback": viewport.called}
    return found, layer.queries, viewport.called


def request():
    from angelo_agent.scene_queries import object_handle
    return {"kind": "BAKE_MAPS", "output": "bakes/writers", "resolution": [64, 64], "maps": ["BASE_COLOR"],
            "targets": [object_handle(bpy.data.objects["WritersTarget"])]}


def admit():
    from angelo_agent import job_host, ui
    return job_host._admit(ui.get_controller(), window(), json.loads(json.dumps(request())), person=True)


def refused(name, attempt, job_label, job_type):
    """``attempt()`` must raise WRITER_BUSY naming the job, evaluating nothing first."""
    from angelo_agent import bake_maps_facts, bake_maps_plan, bake_maps_writers
    from angelo_agent.job_spec import JobRequestError
    patches = [mock.patch.object(bake_maps_facts, "reach", wraps=bake_maps_facts.reach),
               mock.patch.object(bake_maps_plan, "plan_all", wraps=bake_maps_plan.plan_all),
               mock.patch.object(bake_maps_plan, "_viewport_materials", wraps=bake_maps_plan._viewport_materials)]
    seen = [patch.start() for patch in patches]
    try:
        attempt()
    except JobRequestError as error:
        state["measured"][name] = {"code": error.code, "jobs": list(bake_maps_writers.busy_jobs(error)),
                                   "message": str(error)}
        checks[name + "_refused_busy"] = error.code == "WRITER_BUSY"
        checks[name + "_names_the_job"] = "%s (%s)" % (job_label, job_type) in str(error)
    else:
        state["measured"][name] = "admitted"
        checks[name + "_refused_busy"] = False
    finally:
        for patch in patches:
            patch.stop()
    checks[name + "_evaluated_nothing"] = not any(spy.called for spy in seen)


def staged_invoke(original):
    """The runner's bake invocation, recording what the job's scene holds at that moment."""
    from angelo_agent import bake_maps_steps

    def invoke(self, operator, override=None, **properties):
        refs = self.scene.get(bake_maps_steps.SCRATCH_REFS) if self.scene is not None else None
        notes = self.notes
        ctx["staged"].append({
            "images": len(notes.get("images") or []),
            "held": [record[1] in (notes.get("held") or []) and refs is not None and record[1] in refs
                     and refs[record[1]] is not None and refs[record[1]].session_uid == record[2]
                     for record in notes.get("images") or []]})
        return original(self, operator, override, **properties)
    return invoke


def drawn(name):
    """Whether anything was drawn into the scene's preview (an icon's blank buffer is made before its job)."""
    preview = bpy.data.scenes[name].preview
    return preview is not None and bool(preview.image_size[0]) and any(preview.image_pixels_float[3::4])


def thumbnail_means(name=OTHER):
    """The thumbnail's mean RGB in its middle (where the cube is) and at its corners (the background)."""
    preview = bpy.data.scenes[name].preview
    if preview is None or not preview.image_size[0]:
        return [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    width, height = preview.image_size
    pixels = preview.image_pixels_float

    def mean(points):
        total = [0.0, 0.0, 0.0]
        for x, y in points:
            base = (y * width + x) * 4
            for channel in range(3):
                total[channel] += pixels[base + channel]
        return [round(value / len(points), 4) for value in total]
    middle = mean([(x, y) for x in range(width * 2 // 5, width * 3 // 5)
                   for y in range(height * 2 // 5, height * 3 // 5)])
    corners = mean([(x, y) for x in (0, 1, width - 2, width - 1) for y in (0, 1, height - 2, height - 1)])
    return middle, corners


def card_draws(expected):
    """Whether the active card draws ``expected`` (non-empty, visual or not) as its rows in reading order: each drawn
    row read back to logical order (Arabic rows are shaped and laid out one by one), joined top to bottom, spaces
    aside (a wrap may break at any of them)."""
    from angelo_agent import card_host, rtl_text

    def logical(text):
        return rtl_text.to_logical(text) if rtl_text.has_rtl(text) else text
    rows = [op[1] for op in card_host._active.plan.ops if op[0] == "text" and isinstance(op[1], str)]
    drawn = "".join("".join(logical(row).split()) for row in rows)
    want = "".join(logical(expected).split())
    state["measured"]["card_rows"] = rows
    return bool(want) and want in drawn


def busy_sentence():
    """The busy sentence for a scene thumbnail, translated here from the template and the label (not through
    ``bake_maps_writers.shown``, which the card uses)."""
    from angelo_agent import bake_maps_writers as writers
    from angelo_agent.ui_text import iface_
    label = iface_(writers.PREVIEWING)
    sentence = iface_(writers.BUSY, jobs=label)
    assert label and sentence and label != sentence and "{jobs}" not in sentence, (label, sentence)
    from angelo_agent import rtl_text

    def logical(text):
        return "".join((rtl_text.to_logical(text) if rtl_text.has_rtl(text) else text).split())
    assert logical(label) in logical(sentence), (label, sentence)   # The sentence names the job.
    return sentence


def tick():
    from angelo_agent import card_host, director, job_bake_maps, job_ui
    from _bpy import _angelo_jobs
    phase = state["phase"]
    if state.get("clock_phase") != phase:
        state["since"], state["clock_phase"] = {}, phase
    try:
        assert time.monotonic() - started < 780 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            build_scene()
            job_bake_maps.TextureSetRunner._invoke = staged_invoke(job_bake_maps.TextureSetRunner._invoke)
            checks["idle_no_document_preview"] = _angelo_jobs.document_previews() is False
            idle, queries, viewport = native_query("idle_query")
            checks["idle_the_native_query_answers"] = idle == ["WritersQueryRendered"] and queries == 1 \
                and not viewport
            _request, runner = admit()   # Idle: admitted. Kept for a start while the thumbnail runs.
            ctx["queued"] = runner
            checks["thumbnail_scene_never_evaluated"] = bpy.data.scenes[OTHER].view_layers[0].depsgraph is None
            bpy.data.scenes[OTHER].asset_generate_preview()   # The scene thumbnail, as a job.
            checks["scene_thumbnail_is_a_document_preview"] = _angelo_jobs.document_previews() is True
            checks["scene_thumbnail_runs_as_a_preview_job"] = "RENDER_PREVIEW" in _angelo_jobs.running_scene_jobs()
            # A scene nothing evaluated, asked for while a job evaluates or writes the document (this thumbnail):
            # its first evaluation would sync view layers that job's thread may write, so its job waits (r32, r33).
            cold = bpy.data.scenes[COLD]
            cold.asset_generate_preview()
            checks["cold_scene_waits_while_a_document_job_runs"] = cold.view_layers[0].depsgraph is None \
                and not drawn(COLD)   # Its icon buffer may exist, blank (review r34).
            refused("scene_thumbnail", admit, "Scene or pose preview", "RENDER_PREVIEW")
            busy, queries, viewport = native_query("busy_query")
            checks["busy_no_native_query_or_viewport_fallback_runs"] = busy == "WRITER_BUSY" and queries == 0 \
                and not viewport
            refused("scene_thumbnail_queued_start", ctx.pop("queued").start, "Scene or pose preview", "RENDER_PREVIEW")
            state["phase"] = "thumbnail"
            return .1
        if phase == "thumbnail":
            if not wait(phase, lambda: not bpy.app.is_job_running("RENDER_PREVIEW")):
                return .1
            middle, corners = state["measured"]["thumbnail_means"] = thumbnail_means()
            checks["the_thumbnail_drew_the_scenes_cube"] = max(corners) < 0.05 and middle[0] > 0.2 \
                and middle[0] > middle[2]   # A black background, the cube's orange in the middle.
            checks["thumbnail_ended_no_document_preview"] = _angelo_jobs.document_previews() is False
            # Its job started by itself once the thumbnail ended (nothing asked again): evaluated, its cube drawn.
            cold_graph = bpy.data.scenes[COLD].view_layers[0].depsgraph
            checks["cold_scene_evaluated_once_the_thumbnail_ended"] = cold_graph is not None \
                and cold_graph.scene_eval is not None
            middle, corners = state["measured"]["cold_thumbnail_means"] = thumbnail_means(COLD)
            checks["the_cold_scenes_thumbnail_drew_its_cube"] = max(corners) < 0.05 and middle[0] > 0.2 \
                and middle[0] > middle[2]
            bpy.data.materials["WritersPaint"].asset_generate_preview()   # A material preview: its own Main.
            checks["material_preview_runs"] = bpy.app.is_job_running("RENDER_PREVIEW")
            checks["material_preview_is_no_document_preview"] = _angelo_jobs.document_previews() is False
            try:
                admit()
                checks["material_preview_never_refuses"] = True
            except Exception as error:   # noqa: BLE001  Recorded: the check fails.
                state["measured"]["material_preview_refusal"] = str(error)
                checks["material_preview_never_refuses"] = False
            state["phase"] = "material"
            return .1
        if phase == "material":
            if not wait(phase, lambda: not bpy.app.is_job_running("RENDER_PREVIEW")):
                return .1
            bpy.ops.object.select_all(action='DESELECT')
            target = bpy.data.objects["WritersTarget"]
            target.select_set(True)
            bpy.context.view_layer.objects.active = target
            bpy.ops.angelo.bake_maps()   # The card, on the selected target.
            state["phase"] = "card"
            return .4
        if phase == "card":
            if not wait(phase, lambda: card_host.is_active("bake_maps") and card_hit("bake") is not None):
                return .2
            card = card_host.active_card()
            card.size, card.material = 512, False
            card._version += 1
            card_host.refresh("bake_maps")
            manager = job_ui.manager()
            real_submit = manager.submit

            def submit(*args, **kwargs):   # Queued behind the person's operation; a writer registers; the manager
                from angelo_agent import edit_tool_hold   # dequeues it on its own poll.
                manager.submit = real_submit
                with mock.patch.object(edit_tool_hold, "running", return_value=True):
                    record = real_submit(*args, **kwargs)
                ctx["queued_status"] = record["status"]
                bpy.data.scenes[OTHER].asset_generate_preview()
                ctx["writer_at_dequeue"] = _angelo_jobs.document_previews() is True
                with mock.patch.object(edit_tool_hold, "running", return_value=False):   # The operation is over.
                    manager.poll()
                return record
            manager.submit = submit
            state["phase"] = "card_bake"
            return .4
        if phase == "card_bake":
            if not wait(phase, lambda: card_hit("bake") is not None):
                return .2
            capture("bake-writers-1-compose.png")
            press(*card_hit("bake"))
            state["phase"] = "card_failed"
            return .3
        if phase == "card_failed":
            card = card_host.active_card()
            if not wait(phase, lambda: card is not None and card.phase == "failed" and card_hit("again") is not None):
                return .2
            from angelo_agent import bake_maps_writers
            record = card.record or {}
            receipt = record.get("receipt") or {}
            expected = busy_sentence()   # In the interface language.
            state["measured"]["queued_failure"] = {"status": record.get("status"), "reason": record.get("reason"),
                                                   "error_code": receipt.get("error_code"),
                                                   "refusal_details": receipt.get("refusal_details"),
                                                   "expected_text": expected}
            ctx["failed_request"] = dict(record.get("request") or {})
            checks["the_card_job_was_queued"] = ctx.get("queued_status") == "queued"
            checks["a_writer_was_registered_at_its_dequeue"] = ctx.get("writer_at_dequeue") is True
            checks["the_queued_start_failed_busy"] = (record.get("status") == "failed"
                                                      and receipt.get("error_code") == "WRITER_BUSY")
            checks["its_receipt_names_the_thumbnail"] = "RENDER_PREVIEW" in bake_maps_writers.busy_jobs(receipt)
            checks["the_card_draws_the_busy_sentence"] = card_draws(expected)
            checks["the_card_offers_try_again"] = card_hit("again") is not None
            capture("bake-writers-2-busy.png")
            state["phase"] = "card_again"
            return .1
        if phase == "card_again":
            if not wait(phase, lambda: not bpy.app.is_job_running("RENDER_PREVIEW")):
                return .1
            ctx["staged"].clear()   # This bake's invocations only.
            press(*card_hit("again"))
            state["phase"] = "card_running"
            return .3
        if phase == "card_running":
            card = card_host.active_card()
            if not wait(phase, lambda: card is not None and card.phase in {"done", "failed", "stopped"}, limit=240):
                return .3
            record = card.record or {}
            state["measured"]["record"] = {key: record.get(key) for key in ("status", "reason")}
            state["measured"]["staged"] = list(ctx["staged"])
            state["measured"]["requests"] = {"failed": ctx.get("failed_request"), "again": record.get("request")}
            checks["try_again_bakes_to_done"] = card.phase == "done" and record.get("status") == "done"
            checks["try_again_sends_the_same_request"] = bool(ctx.get("failed_request")) \
                and record.get("request") == ctx["failed_request"] and record["request"].get("material") is False \
                and record["request"].get("resolution") == [512, 512]
            checks["every_bake_was_invoked_with_its_scratch_images_held"] = bool(ctx["staged"]) and all(
                entry["images"] and all(entry["held"]) for entry in ctx["staged"])
            from angelo_agent import bake_maps_steps
            refs = window().scene.get(bake_maps_steps.SCRATCH_REFS)
            checks["no_reference_left_once_done"] = not refs or not len(refs)
            capture("bake-writers-3-done.png")
            state["phase"] = "writer"
            return .1
        if phase == "writer":
            # Review r34: a writer without WM_JOB_EXCL_RENDER (which already holds previews) holds a cold scene's
            # preview job too: a point-cache bake of a cloth, frame by frame on its thread (invoked: no refresh after).
            scene = window().scene
            side = 64
            verts = [(x / 16.0, y / 16.0, 3.0) for y in range(side) for x in range(side)]
            faces = [(y * side + x, y * side + x + 1, (y + 1) * side + x + 1, (y + 1) * side + x)
                     for y in range(side - 1) for x in range(side - 1)]
            mesh = bpy.data.meshes.new("WritersCloth")
            mesh.from_pydata(verts, [], faces)
            cloth = bpy.data.objects.new("WritersCloth", mesh)
            scene.collection.objects.link(cloth)
            modifier = cloth.modifiers.new("Cloth", 'CLOTH')
            scene.frame_start, scene.frame_end = 1, 250
            modifier.point_cache.frame_start, modifier.point_cache.frame_end = 1, 250
            # Enough steps a frame that the bake outlasts the check below on a fast machine (the c1c7555916a Mac run
            # finished the default-quality bake before it).
            modifier.settings.quality = 40
            with bpy.context.temp_override(window=window()):
                bpy.ops.ptcache.bake_all('INVOKE_DEFAULT', bake=True)
            state["phase"] = "writer_running"
            return .1
        if phase == "writer_running":
            # The bake's thread must be baking, not only queued: running_scene_jobs also lists a job that waits to
            # start, and a preview asked meanwhile rightly sets up at once (only a running writer races a set-up;
            # the 2.3.0 f3d50d85cdc Mac run asked while the bake still waited). point_cache.is_baking is set by the
            # bake's own thread.
            cache = bpy.data.objects["WritersCloth"].modifiers["Cloth"].point_cache
            if not wait(phase, lambda: "POINTCACHE" in _angelo_jobs.running_scene_jobs() and cache.is_baking,
                        limit=30):
                return .1
            if "late_asked" not in ctx:
                # Made now, while the bake bakes, as COLD was made at set-up: no earlier phase can have built its
                # graph (the 1b0e78f6b78 Mac run found one: made at set-up, it was in the document for every phase).
                other = bpy.data.scenes[OTHER]
                late = bpy.data.scenes.new(LATE)
                for obj in other.collection.objects:
                    late.collection.objects.link(obj)
                late.camera, late.world = other.camera, other.world
                late.display.shading.background_type, late.display.shading.color_type = 'WORLD', 'SINGLE'
                late.display.shading.single_color = (1.0, 0.6, 0.1)
                ctx["late_graph_before"] = late.view_layers[0].depsgraph is not None
                late.asset_generate_preview()
                ctx["late_asked"] = time.monotonic()
                return .1
            # A job that is not held starts at once or on its first timer step (0.1 s): three steps show it waiting,
            # never scaled toward the bake's own end (review r35 nit). Each condition is recorded.
            if time.monotonic() - ctx["late_asked"] < 0.3:
                return .1
            late = state["measured"]["late_scene"] = {
                "bake_running": "POINTCACHE" in _angelo_jobs.running_scene_jobs()
                and bpy.data.objects["WritersCloth"].modifiers["Cloth"].point_cache.is_baking,
                "graph": bpy.data.scenes[LATE].view_layers[0].depsgraph is not None,
                "drawn": drawn(LATE),
                "graph_before": ctx["late_graph_before"],
                "waited_s": round(time.monotonic() - ctx["late_asked"], 3)}
            checks["late_scene_waits_while_a_point_cache_bake_runs"] = \
                late["bake_running"] and not late["graph_before"] and not late["graph"] and not late["drawn"]
            state["phase"] = "writer_end"
            return .2
        if phase == "writer_end":
            if not wait(phase, lambda: "POINTCACHE" not in _angelo_jobs.running_scene_jobs()
                        and not bpy.app.is_job_running("RENDER_PREVIEW"), limit=240):
                return .2
            checks["late_scene_drawn_once_the_bake_ends"] = \
                bpy.data.scenes[LATE].view_layers[0].depsgraph is not None and drawn(LATE)
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
