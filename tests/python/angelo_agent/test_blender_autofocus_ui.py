# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera autofocus in the running app as a person reaches it: the + menu row, its dialog and the camera view.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. Checked against doc/angelo/camera_look.rst, "Autofocus": the chat bar's + menu > Create > Render > Camera
Autofocus opens the dialog on the scene's camera; Return applies Surface Under Point at the frame's centre; the focus
is then the depth of the surface under the centre (Blender's own ``Scene.ray_cast``), read on the camera the view's
graph evaluated; one Undo straight after Apply takes autofocus off and Redo puts it back; the camera view (EEVEE,
rendered, f/0.8) changes from a far focus to the subject and matches the same view focused by hand at the ray-cast
depth; stepping frames with the arrow keys while the subject walks towards the camera keeps it in focus without a
keyframe. Then, from the camera's Properties > Depth of Field > Autofocus panel (opened by its header), 0.5 s typed
into its Rack Time field, Bake Autofocus on the camera (no action yet) opens a card whose Key Focus Distance and Bake
keys Focus Distance at the playhead, then bakes every frame of the range at exactly its frame, each key the subject's
ray-cast depth eased by that rack (computed here), and stops following, as one Undo step: one Undo takes the key and
the bake back, Redo brings both. The card's refusals through its real click, each report as Blender shows it: with
Global Undo off and with Undo Steps zero nothing is keyed; refused after the key (a playhead just past the range's
last frame), the key stays where the report says, one Undo takes it back and Redo brings it.

Run through ``run_native_suites.py --gui --include test_blender_autofocus_ui``; check ``autofocus-ui.json`` for
``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-autofocus-ui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "autofocus-ui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
DEPTH_TOLERANCE = 1e-3


def window():
    return bpy.context.window_manager.windows[0]


def largest_view():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


# A visible difference: more than 5 of 255 levels in some channel. The display's own noise between two draws of one
# unchanged view (dithering, the last bits of viewport sample accumulation) stays within 1 to 2 levels; a refocus
# moves edges by tens (measured on Mac 1, 2026-12-01: same view drawn twice vs refocused). The floor is raised to what
# repeated captures of one unchanged view show on the machine at hand, ignoring its 0.5% most changed pixels (a
# transient edge pixel must not set the floor for the whole view).
VISIBLE = 5.0 / 255.0
NOISE_QUANTILE = 0.995


def differences(one, other):
    """Per sampled pixel, the largest channel difference between two captures."""
    return [max(abs(p - q) for p, q in zip(a, b)) for a, b in zip(one, other)]


def visibly_apart(one, other, floor):
    """Share of sampled pixels whose largest channel differs by more than ``floor`` between two captures."""
    return sum(value > floor for value in differences(one, other)) / max(1, min(len(one), len(other)))


def noise_floor(captures):
    """The display's own noise in repeated captures of one unchanged view: the NOISE_QUANTILE of every pair's
    per-pixel differences, at least VISIBLE; and the largest share of pixels any pair shows above that floor."""
    pairs = [(a, b) for i, a in enumerate(captures) for b in captures[i + 1:]]
    values = sorted(value for a, b in pairs for value in differences(a, b))
    floor = max(VISIBLE, values[int(NOISE_QUANTILE * (len(values) - 1))] if values else 0.0)
    return floor, max((visibly_apart(a, b, floor) for a, b in pairs), default=0.0)


def view3d_pixels(path):
    """The largest 3D view's pixels in a window screenshot, every fourth one (vision: did the view change)."""
    area = largest_view()
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    scale_x, scale_y = width / window().width, height / window().height
    x0, y0 = int(area.x * scale_x), int(area.y * scale_y)
    x1, y1 = int((area.x + area.width) * scale_x), int((area.y + area.height) * scale_y)
    return [tuple(pixels[(y * width + x) * 4 + c] for c in range(3))
            for y in range(y0, y1, 4) for x in range(x0, x1, 4)]


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def key(name, **modifiers):
    area = largest_view()
    x, y = area.x + area.width // 2, area.y + area.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=name, value=value, x=x, y=y, **modifiers)


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def at(rect, region=None):
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    return chat_point(region or chat()[1], rect)


def expected_depth(camera):
    """Blender's own ray cast through the frame's centre: independent of the native pass."""
    scene = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()
    matrix = camera.matrix_world.normalized()
    forward = -(matrix.to_3x3() @ Vector((0, 0, 1))).normalized()
    origin = matrix.translation + forward * camera.data.clip_start
    hit, where, *_ = scene.ray_cast(depsgraph, origin, forward)
    return (where - matrix.translation).dot(forward) if hit else None


def build_scene():
    """A bright subject in front of a far wall, the camera on it at f/0.8 focused on the wall, and the largest 3D
    view looking through it, rendered by EEVEE (depth of field shows in the camera view)."""
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type in {'MESH', 'CAMERA'}:
            bpy.data.objects.remove(obj)
    scene.render.engine = 'BLENDER_EEVEE'
    scene.frame_start, scene.frame_end, scene.frame_current = 1, 40, 1

    def glowing(name, colour):
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        nodes, links = material.node_tree.nodes, material.node_tree.links
        checker = nodes.new("ShaderNodeTexChecker")
        checker.inputs["Scale"].default_value = 30.0
        checker.inputs["Color1"].default_value = colour
        bsdf = nodes["Principled BSDF"]
        links.new(checker.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = 2.0
        return material
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 18, 3), rotation=(1.5708, 0, 0))
    bpy.context.active_object.name = "Far Wall"
    bpy.context.active_object.data.materials.append(glowing("Wall", (0.2, 0.4, 1.0, 1.0)))
    bpy.ops.mesh.primitive_cube_add(size=1.5, location=(0.0, 6.0, 1.0))
    subject = bpy.context.active_object
    subject.name = "Subject"
    subject.data.materials.append(glowing("Subject", (1.0, 0.6, 0.2, 1.0)))
    subject.keyframe_insert("location", frame=1)
    subject.location = (0.0, -1.5, 1.0)
    subject.keyframe_insert("location", frame=40)
    camera = bpy.data.objects.new("Shot Camera", bpy.data.cameras.new("Shot Camera"))
    scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0.0, -8.0, 1.0), (1.5708, 0.0, 0.0)
    camera.data.dof.use_dof = True
    camera.data.dof.aperture_fstop = 0.8
    camera.data.dof.focus_distance = 26.0   # On the far wall: the subject starts out blurred.
    scene.camera = camera
    area = largest_view()
    space = area.spaces.active
    space.region_3d.view_perspective = 'CAMERA'
    space.shading.type = 'RENDERED'
    return camera


def properties_area():
    """A Properties editor beside the camera view: an existing one, else the camera view split in two (setup)."""
    found = next((a for a in window().screen.areas if a.type == 'PROPERTIES'), None)
    if found is not None:
        return found
    area = largest_view()
    before = set(a.as_pointer() for a in window().screen.areas)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.screen.area_split(direction='VERTICAL', factor=0.7)
    new = next(a for a in window().screen.areas if a.as_pointer() not in before)
    new.ui_type = 'PROPERTIES'
    bpy.context.view_layer.objects.active = camera()
    return new


def rack_field():
    """``(x, y, w, h)`` of the drawn Rack Time number field in the Properties editor, or None: the field right of its
    "Rack Time" label on the same row (split layouts draw the label as a button of its own)."""
    from _bpy import _angelo_jobs
    drawn = [(text or "", x, y, w, h) for pointer, _block, text, _idname, x, y, w, h in _angelo_jobs.region_buttons()
             if pointer == window().as_pointer() and w > 0 and h > 0]
    label = next((item for item in drawn if item[0].strip() == "Rack Time"), None)
    if label is None:
        return None
    _text, lx, ly, _lw, lh = label
    row = [item for item in drawn if item is not label and abs(item[2] - ly) < lh / 2 and item[1] > lx
           and item[3] > 2 * lh]   # Wider than the decorator dot beside it.
    return min(row, key=lambda item: item[1])[1:] if row else None


def rack_keys(targets, seconds, rack_time):
    """The rack's progression, computed here (not by Angelo): dioptres approach the target's, 95% per rack time."""
    keys, previous = [], None
    for target in targets:
        if target is None:
            return [None]
        if previous is None or rack_time <= 0.0:
            previous = target
        else:
            remaining = math.exp(-3.0 * seconds / rack_time)
            previous = 1.0 / (1.0 / target + (1.0 / previous - 1.0 / target) * remaining)
        keys.append(previous)
    return keys


def panel_header(panel):
    """``(x, y, w, h)`` of a drawn button in ``panel``'s header (its checkbox), or None: a closed panel draws only its
    header, so its first button is there."""
    from _bpy import _angelo_jobs
    return next(((x, y, w, h) for pointer, block, _text, _idname, x, y, w, h in _angelo_jobs.region_buttons()
                 if pointer == window().as_pointer() and block == panel and w > 0 and h > 0), None)


def focus_key_times(data):
    """The times of ``data``'s Focus Distance keys in its assigned slot, or None without a curve."""
    from bpy_extras import anim_utils
    animation = data.animation_data
    bag = anim_utils.animdata_get_channelbag_for_assigned_slot(animation) if animation is not None else None
    curve = bag.fcurves.find("dof.focus_distance") if bag is not None else None
    return [point.co.x for point in curve.keyframe_points] if curve is not None else None


def _text_with(buttons, words):
    return next((text for pointer, _block, text, _idname, _x, _y, w, h in buttons if pointer == window().as_pointer()
                 and w > 0 and h > 0 and text and all(word in text for word in words)), None)


REPORT_POPUP = "popup_menu_reports"   # The block Blender's report popup is made as (interface_region_menu_popup.cc).


def reported(*words):
    """The line of an open report popup (Blender's own, for an interface operator's report: no other popup) that has
    every one of ``words``, or None. A popup closes when the person moves on, so one found after a press that none
    had before was made by it (the banner lingers for seconds: never proof of a fresh report)."""
    from _bpy import _angelo_jobs
    return _text_with([b for b in _angelo_jobs.popup_buttons() if b[1] == REPORT_POPUP], words)


def shown(*words):
    """The report banner's text (the status bar's, or Director Mode's header's) that has every one of ``words``."""
    from _bpy import _angelo_jobs
    return _text_with(_angelo_jobs.region_buttons(), words)


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_AUTOFOCUS_UI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def camera():
    return bpy.data.objects[state["camera"]]


def in_focus():
    """The focus the view's graph evaluated (autofocus's result lives on the evaluated camera only)."""
    return camera().evaluated_get(bpy.context.evaluated_depsgraph_get()).angelo_focus_distance


def tick():
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 300 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            from angelo_agent import director
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            state["camera"] = build_scene().name
            # A baseline Undo step with the finished scene, so one Undo after Apply goes back exactly here.
            bpy.ops.ed.undo_push(message="Autofocus scene")
            dof = camera().data.dof
            state["settings_before"] = (dof.use_autofocus, round(dof.focus_distance, 4), tuple(dof.autofocus_point))
            state["phase"] = "settle"
            return 3.0   # EEVEE's first rendered frames in the camera view.
        if phase == "settle":
            state["before_shot"] = str(capture("autofocus-0-far-focus.png"))
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if rect is not None:
                press(*at(rect))
            state["phase"] = "plus"
            return 1.0
        if phase == "plus":
            if not wait(phase, lambda: qa_plus_menu.is_open(view()), limit=8):
                return .2
            kind, rect = qa_plus_menu.step(view(), "popup_add_open", "camera_autofocus")
            if kind in ("open", "back", "wait"):
                if rect is not None:
                    press(*at(rect))
                wait("plus_row", lambda: False, limit=10)   # Raises once the row has not come in 10 s.
                return .4
            if kind in ("scroll", "scroll_up"):
                wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
                for value in ('PRESS', 'RELEASE'):
                    window().event_simulate(type=wheel, value=value, x=at(rect)[0], y=at(rect)[1])
                return .4
            capture("autofocus-1-plus-menu.png")
            checks["the_plus_menu_offers_camera_autofocus"] = kind == "click"
            press(*at(rect))
            state["phase"] = "dialog"
            return 1.0
        if phase == "dialog":
            capture("autofocus-2-dialog.png")
            checks["autofocus_is_off_before_apply"] = not camera().data.dof.use_autofocus
            key('RET')   # The dialog's Apply.
            state["phase"] = "applied"
            return 1.5
        if phase == "applied":
            if not wait(phase, lambda: camera().data.dof.use_autofocus, limit=10):
                return .2
            want = expected_depth(camera())
            got = in_focus()
            state["measured"]["frame1"] = {"native": got, "ray_cast": want}
            checks["apply_turns_on_autofocus_at_the_centre"] = tuple(camera().data.dof.autofocus_point) == (0.0, 0.0)
            checks["the_focus_is_the_subjects_depth"] = want is not None and \
                abs(got - want) <= DEPTH_TOLERANCE * max(1.0, want)
            key('Z', ctrl=True)   # Undo straight after Apply: one step, autofocus off again.
            state["phase"] = "undone"
            return 1.5
        if phase == "undone":
            dof = camera().data.dof
            checks["one_undo_takes_autofocus_off"] = state["settings_before"] == (
                dof.use_autofocus, round(dof.focus_distance, 4), tuple(dof.autofocus_point))
            key('Z', ctrl=True, shift=True)   # Redo: autofocus back for the view and scrubbing checks.
            state["phase"] = "redone"
            return 1.5
        if phase == "redone":
            dof = camera().data.dof
            checks["redo_puts_autofocus_back"] = dof.use_autofocus and tuple(dof.autofocus_point) == (0.0, 0.0)
            state["phase"] = "look"
            return 3.0
        if phase == "look":
            state["auto_shot"] = str(capture("autofocus-3-subject-in-focus.png"))
            # The same view focused by hand at the ray-cast depth: what autofocus must look like.
            dof = camera().data.dof
            dof.use_autofocus = False
            dof.focus_distance = state["measured"]["frame1"]["ray_cast"]
            state["phase"] = "hand"
            return 3.0
        if phase in ("hand", "hand_2", "hand_3"):
            # The hand-focused view, captured three times: what autofocus must look like, and the display's own
            # noise between draws of one unchanged view.
            shots = state.setdefault("hand_shots", [])
            shots.append(str(capture("autofocus-3b-hand-focus-%d.png" % (len(shots) + 1))))
            state["phase"] = {"hand": "hand_2", "hand_2": "hand_3", "hand_3": "compare"}[phase]
            return 1.0
        if phase == "compare":
            hands = [view3d_pixels(Path(shot)) for shot in state["hand_shots"]]
            auto, before = view3d_pixels(Path(state["auto_shot"])), view3d_pixels(Path(state["before_shot"]))
            floor, noise = noise_floor(hands)
            # The deliberate control: far focus against hand focus at the subject's depth must stand well clear of the
            # noise, so the same metric can tell autofocus from a view that did not refocus at all.
            control, refocused = visibly_apart(before, hands[0], floor), visibly_apart(before, auto, floor)
            apart = visibly_apart(auto, hands[0], floor)
            signal = 4 * max(noise, 0.001)
            state["measured"].update(visible_floor=round(floor, 4), display_noise=round(noise, 4),
                                     far_vs_hand=round(control, 4), far_vs_auto=round(refocused, 4),
                                     auto_vs_hand=round(apart, 4))
            checks["the_camera_view_refocuses"] = control > signal and refocused > signal
            checks["the_camera_view_matches_hand_focus"] = control > signal and apart < control / 4
            camera().data.dof.use_autofocus = True
            state["steps"] = 0
            state["phase"] = "scrub"
            return 1.0
        if phase == "scrub":
            if state["steps"] < 30:
                key('RIGHT_ARROW')   # One frame on, as a person steps through the shot.
                state["steps"] += 1
                return .15
            state["phase"] = "scrubbed"
            return 1.0
        if phase == "scrubbed":
            want = expected_depth(camera())
            got = in_focus()
            state["measured"]["after_scrub"] = {"frame": bpy.context.scene.frame_current, "native": got,
                                                "ray_cast": want}
            checks["stepping_frames_moves_the_frame"] = bpy.context.scene.frame_current > 1
            checks["the_focus_follows_the_subject"] = want is not None and \
                abs(got - want) <= DEPTH_TOLERANCE * max(1.0, want) and got < state["measured"]["frame1"]["native"]
            checks["no_keyframe_on_the_camera"] = camera().data.animation_data is None
            capture("autofocus-4-followed.png")
            state["phase"] = "properties"
            return 1.0
        if phase == "properties":
            # Bake from where people find it: the camera's Properties > Depth of Field > Autofocus panel. Setup only:
            # a Properties editor beside the camera view, on the camera's data (the startup layout has none).
            area = properties_area()
            area.spaces.active.context = 'DATA'
            state["phase"] = "open_dof"
            return 1.5
        if phase == "open_dof":
            header = panel_header("DATA_PT_camera_dof")
            if not wait(phase, lambda: panel_header("DATA_PT_camera_dof") is not None, limit=10):
                return .2
            x, y, w, h = header
            press(x + w + 40, y + h / 2)   # The header's title, right of its checkbox: opens the panel.
            state["phase"] = "rack_field"
            return 1.0
        if phase == "rack_field":
            # The panel's Rack Time field, typed into as a person does: a click to edit it, then the keys one per
            # event-loop pass (select all, the seconds, Return), at the field.
            field = rack_field()
            if not wait(phase, lambda: rack_field() is not None, limit=10):
                return .2
            x, y, w, h = field
            state["rack_at"] = (int(x + w / 2), int(y + h / 2))
            import qa_input
            qa_input.press(window(), *state["rack_at"])
            state["rack_keys"] = [('A', None, True), ('ZERO', "0", False), ('PERIOD', ".", False),
                                  ('FIVE', "5", False), ('RET', None, False)]
            state["phase"] = "rack_typed"
            return .8
        if phase == "rack_typed":
            name, char, ctrl = state["rack_keys"].pop(0)
            x, y = state["rack_at"]
            extra = {"unicode": char} if char else {}
            window().event_simulate(type=name, value='PRESS', x=x, y=y, ctrl=ctrl, **extra)
            window().event_simulate(type=name, value='RELEASE', x=x, y=y, ctrl=ctrl)
            if state["rack_keys"]:
                return .15
            capture("autofocus-5a-rack-time-typed.png")
            state["phase"] = "rack_set"
            return .8
        if phase == "rack_set":
            scene, dof = bpy.context.scene, camera().data.dof
            checks["the_rack_time_field_takes_typed_seconds"] = abs(dof.autofocus_rack_time - 0.5) < 1e-6
            # What the bake must key: the subject's depth at every frame (Blender's own ray cast, the frame set as
            # playback sets it), eased by the rack computed here, at each frame's own time.
            playhead = scene.frame_current
            depths = []
            for frame in range(scene.frame_start, scene.frame_end + 1):
                scene.frame_set(frame)
                depths.append(expected_depth(camera()))
            scene.frame_set(playhead)
            state["expected_keys"] = rack_keys(depths, scene.render.fps_base / scene.render.fps,
                                               dof.autofocus_rack_time)
            bpy.ops.ed.undo_push(message="Before Bake")   # One Undo after Key Focus Distance and Bake comes back here.
            state["phase"] = "bake_button"
            return 1.0
        if phase == "bake_button":
            import qa_input
            rect = qa_input.region_button(window(), "angelo.camera_autofocus_bake")
            if not wait(phase, lambda: qa_input.region_button(window(), "angelo.camera_autofocus_bake") is not None,
                        limit=10):
                return .2
            capture("autofocus-5-bake-button.png")
            checks["the_panel_offers_bake_autofocus"] = True
            x, y, w, h = rect
            press(x + w / 2, y + h / 2)
            state["phase"] = "first_bake_card"
            return 1.0
        if phase == "first_bake_card":
            import qa_input   # The camera has no action yet: the refusal is a card carrying the one-click way on.
            if not wait(phase, lambda: qa_input.popup_button(window(), "angelo.camera_autofocus_key_and_bake")
                        is not None, limit=10):
                return .2
            capture("autofocus-6-first-bake-card.png")
            checks["a_first_bake_offers_key_and_bake"] = camera().data.animation_data is None
            x, y, w, h = qa_input.popup_button(window(), "angelo.camera_autofocus_key_and_bake")
            press(x + w / 2, y + h / 2)
            state["phase"] = "baked"
            return 2.0
        if phase == "baked":
            data = camera().data
            if not wait(phase, lambda: data.animation_data is not None and data.animation_data.action is not None,
                        limit=20):
                return .2
            scene = bpy.context.scene
            from bpy_extras import anim_utils
            bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data)
            curve = bag.fcurves.find("dof.focus_distance") if bag is not None else None
            frame = scene.frame_current
            want = expected_depth(camera())   # Autofocus is off now: the ray cast is independent of the keys.
            got = curve.evaluate(frame) if curve is not None else None   # The playhead's key: the racked depth.
            state["measured"]["baked"] = {"frame": frame, "keys": len(curve.keyframe_points) if curve else 0,
                                          "key_at_playhead": got, "ray_cast": want}
            checks["bake_keys_every_frame_of_the_range"] = curve is not None and \
                [point.co.x for point in curve.keyframe_points] == \
                [float(f) for f in range(scene.frame_start, scene.frame_end + 1)]
            keyed = [point.co.y for point in curve.keyframe_points] if curve is not None else []
            wanted = state["expected_keys"]
            state["measured"]["baked"]["keys_vs_rack"] = list(zip(keyed[:6], wanted[:6]))
            checks["every_key_is_the_racked_depth"] = None not in wanted and len(keyed) == len(wanted) and all(
                abs(got_key - want_key) <= DEPTH_TOLERANCE * max(1.0, want_key)
                for got_key, want_key in zip(keyed, wanted))
            racked = state["expected_keys"][frame - scene.frame_start]
            state["measured"]["baked"]["racked_at_playhead"] = racked
            checks["the_keys_play_the_racked_depth"] = got is not None and racked is not None and \
                abs(got - racked) <= DEPTH_TOLERANCE * max(1.0, racked)
            checks["bake_stops_following"] = not data.dof.use_autofocus
            undo = bpy.context.window_manager.undo_stack
            state["measured"]["undo_steps_after_bake"] = [step.name for step in undo.steps][-4:]
            capture("autofocus-7-baked.png")
            key('Z', ctrl=True)   # One click, one action: one Undo takes the key and the bake back.
            state["phase"] = "bake_undone"
            return 1.5
        if phase == "bake_undone":
            data = camera().data
            from bpy_extras import anim_utils
            bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data) \
                if data.animation_data is not None else None
            curve = bag.fcurves.find("dof.focus_distance") if bag is not None else None
            keys = [point.co.x for point in curve.keyframe_points] if curve is not None else []
            state["measured"]["after_one_undo"] = keys
            undo = bpy.context.window_manager.undo_stack
            state["measured"]["undo_active_after_one_undo"] = undo.active.name if undo.active else None
            checks["one_undo_takes_the_key_and_the_bake_back"] = data.dof.use_autofocus and not keys and \
                state["measured"]["undo_active_after_one_undo"] == "Before Bake"
            key('Z', ctrl=True, shift=True)   # Redo brings both back.
            state["phase"] = "key_undone"
            return 1.5
        if phase == "key_undone":
            data = camera().data
            from bpy_extras import anim_utils
            bag = anim_utils.animdata_get_channelbag_for_assigned_slot(data.animation_data) \
                if data.animation_data is not None else None
            curve = bag.fcurves.find("dof.focus_distance") if bag is not None else None
            checks["redo_brings_the_key_and_the_bake_back"] = not data.dof.use_autofocus and curve is not None and \
                len(curve.keyframe_points) == state["measured"]["baked"]["keys"]
            key('Z', ctrl=True)   # Back to the first bake's state for the card below.
            state["phase"] = "back_to_first"
            return 1.5
        if phase == "back_to_first":
            data = camera().data
            if not wait(phase, lambda: data.animation_data is None or data.animation_data.action is None, limit=10):
                return .2
            # Review r33-r36 SHOULD: the card refused through its real click, its report as Blender shows it. Global
            # Undo off, then Undo Steps zero (Preferences > Editing > Undo: set here as setup), each refused before
            # anything is keyed; then a late refusal (the playhead 0.0004 past the range's last frame: the key, then
            # the bake refused beside it), whose kept key one Undo takes back and Redo brings back.
            state["refusals"] = [("global_undo_off", "use_global_undo", False), ("undo_steps_zero", "undo_steps", 0),
                                 ("late", None, None)]
            state["phase"] = "refusal_setup"
            return .5
        if phase == "refusal_setup":
            name, setting, value = state["refusals"][0]
            scene, edit = bpy.context.scene, bpy.context.preferences.edit
            if setting is not None:
                state["restore"] = (setting, getattr(edit, setting))
                setattr(edit, setting, value)
            else:
                scene.frame_set(scene.frame_end, subframe=0.0004)
                # The playhead as Blender stores it (a float sub-frame), to six places: what the report must give.
                state["late_playhead"] = ("%.6f" % (scene.frame_current + scene.frame_subframe)).rstrip("0")
                state["late_time"] = scene.frame_current_final
                bpy.ops.ed.undo_push(message="Before Refused Bake")
            state["actions_before"] = sorted(action.name for action in bpy.data.actions)
            state["words"] = ("needs Undo", "nothing was keyed") if setting is not None else \
                ("within 0.01", "stays at frame %s:" % state["late_playhead"])
            state["phase"] = "refusal_bake"
            return .5
        if phase == "refusal_bake":
            import qa_input   # Each case waits on its own deadline; its report must be one this click makes.
            case = phase + ":" + state["refusals"][0][0]
            if not wait(case, lambda: qa_input.region_button(window(), "angelo.camera_autofocus_bake") is not None
                        and reported(*state["words"]) is None, limit=10):
                return .2
            x, y, w, h = qa_input.region_button(window(), "angelo.camera_autofocus_bake")
            press(x + w / 2, y + h / 2)
            state["phase"] = "refusal_card"
            return 1.0
        if phase == "refusal_card":
            import qa_input
            # Pressed only while no report popup has the case's words: whatever has them after is this press's.
            if not wait(phase + ":" + state["refusals"][0][0], lambda: qa_input.popup_button(
                    window(), "angelo.camera_autofocus_key_and_bake") is not None
                    and reported(*state["words"]) is None, limit=10):
                return .2
            x, y, w, h = qa_input.popup_button(window(), "angelo.camera_autofocus_key_and_bake")
            press(x + w / 2, y + h / 2)
            state["phase"] = "refusal_said"
            return 1.0
        if phase == "refusal_said":
            name, setting, _value = state["refusals"][0]
            words = state["words"]   # In a report popup: none had them when the card was pressed (refusal_card).
            seen = []   # The text from the very observation that ends the wait.
            if not wait(phase + ":" + name, lambda: seen.append(reported(*words)) or seen[-1] is not None, limit=10):
                return .2
            capture("autofocus-8-card-refused-%s.png" % name)
            data = camera().data
            keys = focus_key_times(data)
            state["measured"]["refused_" + name] = {"said": seen[-1], "banner": shown(*words), "keys": keys,
                                                    "follows": data.dof.use_autofocus}
            if setting is not None:
                checks["the_card_refuses_without_undo_" + name] = keys is None and data.dof.use_autofocus and \
                    sorted(action.name for action in bpy.data.actions) == state["actions_before"]
                setattr(bpy.context.preferences.edit, *state.pop("restore"))
            else:
                checks["a_late_refusal_keeps_the_key_it_names"] = keys is not None and len(keys) == 1 and \
                    abs(keys[0] - state["late_time"]) < 1e-5 and data.dof.use_autofocus
            key('ESC')   # The report's popup closed, as a person moves on.
            state["refusals"].pop(0)
            state["phase"] = "refusal_setup" if state["refusals"] else "late_undo"
            return 1.0
        if phase == "late_undo":
            key('Z', ctrl=True)   # One Undo takes the kept key back.
            state["phase"] = "late_undone"
            return 1.5
        if phase == "late_undone":
            data, undo = camera().data, bpy.context.window_manager.undo_stack
            active = undo.active.name if undo.active else None
            state["measured"]["late_after_undo"] = {"keys": focus_key_times(data), "active": active}
            checks["one_undo_takes_the_kept_key_back"] = focus_key_times(data) is None and \
                active == "Before Refused Bake" and data.dof.use_autofocus
            key('Z', ctrl=True, shift=True)   # Redo brings it back, at the time it was stored.
            state["phase"] = "late_redone"
            return 1.5
        if phase == "late_redone":
            keys = focus_key_times(camera().data)
            state["measured"]["late_after_redo"] = keys
            checks["redo_brings_the_kept_key_back"] = keys is not None and len(keys) == 1 and \
                abs(keys[0] - state["late_time"]) < 1e-5
            key('Z', ctrl=True)   # Back to the first bake's state for the card below.
            state["phase"] = "late_reset"
            return 1.5
        if phase == "late_reset":
            data = camera().data
            if not wait(phase, lambda: focus_key_times(data) is None, limit=10):
                return .2
            bpy.context.scene.frame_set(1)
            state["phase"] = "default_invoke"
            return .5
        if phase == "default_invoke":
            # Review r29 MUST 2: Bake run with the scene's camera as its target (F3, a menu, a script's invoke), then
            # the scene's camera changed while the card is open: its button keys the camera the card names.
            area = largest_view()
            region = next(r for r in area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.angelo.camera_autofocus_bake('INVOKE_DEFAULT')
            state["phase"] = "default_card"
            return 1.0
        if phase == "default_card":
            import qa_input
            if not wait(phase, lambda: qa_input.popup_button(window(), "angelo.camera_autofocus_key_and_bake")
                        is not None, limit=10):
                return .2
            other = bpy.data.objects.new("Other Camera", bpy.data.cameras.new("Other Camera"))
            bpy.context.scene.collection.objects.link(other)
            other.data.dof.use_dof = other.data.dof.use_autofocus = True
            bpy.context.scene.camera = other
            x, y, w, h = qa_input.popup_button(window(), "angelo.camera_autofocus_key_and_bake")
            press(x + w / 2, y + h / 2)
            state["phase"] = "default_keyed"
            return 2.0
        if phase == "default_keyed":
            data, other = camera().data, bpy.data.objects["Other Camera"].data
            if not wait(phase, lambda: any(d.animation_data is not None and d.animation_data.action is not None
                                           for d in (data, other)), limit=20):
                return .2
            checks["the_card_keys_the_camera_it_names"] = data.animation_data is not None and \
                data.animation_data.action is not None and other.animation_data is None and \
                other.dof.use_autofocus
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
