# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers' modal lifecycle, editor boundaries and availability against the real operators."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import bmesh
import bpy

import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_waits  # noqa: E402
from angelo_agent import helper_wheel, helper_wheel_spec, input_policy, live_windows, product_env, ui_tokens  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default view, Director with its chat, as people open it.

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-helper-wheel-context"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "boot", "success": False, "checks": {}}
bpy.context.preferences.use_preferences_save = False


def region_of(area):
    return next(region for region in area.regions if region.type == 'WINDOW')


def view(win):
    area = live_windows.largest_area(win)
    return area, region_of(area)


def other_editor(win):
    def editors():
        return [area for area in live_windows.areas(win) if area.type != 'VIEW_3D' and
                any(region.type == 'WINDOW' for region in area.regions)]

    if not editors():
        area, region = view(win)
        previous = {item.as_pointer() for item in live_windows.areas(win)}
        with bpy.context.temp_override(window=win, area=area, region=region):
            assert bpy.ops.screen.area_split(direction='VERTICAL', factor=0.75) == {'FINISHED'}
        added = next(item for item in live_windows.areas(win) if item.as_pointer() not in previous)
        added.type = 'IMAGE_EDITOR'
    return editors()[0]


def midpoint(region):
    return region.x + region.width // 2, region.y + region.height // 2


def inert_point(area):
    """A point in ``area``'s WINDOW region clear of chat hits and composer, so clicking outside the wheel never opens
    a welcome connection card or focuses the chat composer."""
    from angelo_agent import chat_view, console
    region = region_of(area)
    if not console.is_chat(area):
        return midpoint(region)
    state = chat_view._views.get(area.session_uid, {})
    scale = chat_view.ui_scale()
    blocked = [qa_hit.rect(qa_hit.LAYOUT, region, rect, scale=scale)
               for rect, _action, _value in state.get("hits", ())]
    if state.get("composer"):
        blocked.append(qa_hit.rect(qa_hit.LAYOUT, region, state["composer"], scale=scale))
    for fy in (0.92, 0.85, 0.78, 0.25, 0.5):
        for fx in (0.1, 0.9, 0.5):
            px, py = qa_hit.ipoint(qa_hit.RAW, region, (0, 0, region.width, region.height), fx, fy)
            if not any(bx - 4 <= px <= bx + bw + 4 and by - 4 <= py <= by + bh + 4 for bx, by, bw, bh in blocked):
                return px, py
    return region.x + 8, region.y + region.height - 8


def event(win, kind, value, point, **modifiers):
    win.event_simulate(type=kind, value=value, x=int(point[0]), y=int(point[1]), **modifiers)


def key(win, kind):
    point = midpoint(view(win)[1])
    event(win, kind, 'PRESS', point)
    event(win, kind, 'RELEASE', point)


def invoke(win, wheel):
    # Exercise the centered F3 route independent of the last simulated pointer event.
    with bpy.context.temp_override(window=win, area=None, region=None):
        assert bpy.ops.angelo.helper_wheel('INVOKE_DEFAULT', wheel=wheel) == {'RUNNING_MODAL'}


def wait_for(predicate, label):
    deadline = time.monotonic() + 15 * qa_waits.timeout_scale()
    while not predicate():
        assert time.monotonic() < deadline, label
        yield 0.1


def aim(win, choice_id):
    # The mouse event is delivered later. Aim at the drawn pill after its opening
    # motion so the same window pixels hit at draw and at delivery.
    yield ui_tokens.MOTION_FAST
    state = helper_wheel.state(win)
    assert state is not None and state["pills"], f"Wheel for {choice_id} did not survive layout"
    choices = helper_wheel_spec.WHEELS[state["wheel"]].choices
    index = next(i for i, choice in enumerate(choices) if choice.id == choice_id)
    pill = state["pills"][index]
    area, region = view(win)
    for u, v in ((0.5, 0.5), (0.25, 0.5), (0.75, 0.5), (0.5, 0.25), (0.5, 0.75)):
        point = qa_hit.ipoint(qa_hit.RAW, region, pill, fx=u, fy=v)
        move = SimpleNamespace(type='MOUSEMOVE', mouse_x=point[0], mouse_y=point[1])
        if input_policy.over_region(move, area, region):
            break
    else:
        raise AssertionError(f"Drawn pill for {choice_id} is covered by another region")
    event(win, 'MOUSEMOVE', 'NOTHING', point)
    yield from wait_for(lambda: helper_wheel.state(win) is not None and
                        helper_wheel.state(win)["hover"] == index, f"Could not point at {choice_id}")
    return index, point


def refusal(win, operator, **props):
    area, region = view(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        try:
            operator('EXEC_DEFAULT', **props)
        except RuntimeError as error:
            return str(error)
    return ""


def assert_refusal(win, choice, reason, operator, **props):
    index, _point = yield from aim(win, choice)
    state = helper_wheel.state(win)
    report = refusal(win, operator, **props)
    REPORT["checks"][choice + "_wheel_matches_operator_refusal"] = (
        not state["enabled"][index] and state["reasons"][index] == reason and state["hint_kind"] == "reason" and
        bool(state["hint"]) and
        state["hint"] in report)
    key(win, "ESC")
    yield from wait_for(lambda: helper_wheel.state(win) is None, "Wheel did not close")


def solo_from_local_view(win):
    area, region = view(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        scene, layer = win.scene, win.view_layer
        bpy.ops.mesh.primitive_cube_add(location=(6, 0, 1))
        active = bpy.context.active_object
        parent = bpy.data.collections.new("Room")
        inside = bpy.data.collections.new("Light fixtures")
        scene.collection.children.link(parent)
        parent.children.link(inside)
        inside.objects.link(active)
        for owner in active.users_collection:
            if owner != inside:
                owner.objects.unlink(active)
        lamp = bpy.data.objects.new("Main room marker", None)
        parent.objects.link(lamp)
        layer.update()
        active.select_set(True, view_layer=layer)
        layer.objects.active = active
        assert bpy.ops.view3d.localview(frame_selected=False) == {'FINISHED'}
        assert not lamp.visible_get(view_layer=layer) and not lamp.hide_get(view_layer=layer)
        assert bpy.ops.angelo.solo_collection() == {'FINISHED'}
        assert bpy.ops.view3d.localview(frame_selected=False) == {'FINISHED'}
        hidden = lamp.hide_get(view_layer=layer)
        assert bpy.ops.angelo.solo_collection() == {'FINISHED'}
        REPORT["checks"]["solo_hides_layer_objects_outside_the_initiating_local_view"] = (
            hidden and not lamp.hide_get(view_layer=layer))


def edit_set_across_views(win):
    primary, primary_region = view(win)
    alternate = other_editor(win)
    original_type = alternate.type
    alternate.type = 'VIEW_3D'
    alternate_region = region_of(alternate)
    scene, layer = win.scene, win.view_layer
    separate = bpy.data.collections.new("Hidden only in the alternate view")
    scene.collection.children.link(separate)
    first, second = None, None
    for owner in (scene.collection, separate):
        mesh = bpy.data.meshes.new("Fixture triangle")
        mesh.from_pydata([(0, 0, 0), (2, 0, 0), (0, 1, 0), (3, 1, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new("Multi-edit mesh", mesh)
        owner.objects.link(obj)
        if first is None:
            first = obj
        else:
            second = obj
    first.location.x = 3
    layer.update()

    def state(obj):
        if obj.mode != 'EDIT':
            return None
        return [(tuple(vert.co), vert.select) for vert in bmesh.from_edit_mesh(obj.data).verts]

    with bpy.context.temp_override(window=win, area=primary, region=primary_region):
        primary.spaces.active.use_local_collections = False
        scene.tool_settings.mesh_select_mode = (True, False, False)
        bpy.ops.object.select_all(action='DESELECT')
        for obj in (first, second):
            obj.select_set(True, view_layer=layer)
        layer.objects.active = first
        assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
        assert bpy.ops.mesh.select_all(action='SELECT') == {'FINISHED'}

    untouched = state(second)
    assert untouched and len(state(first)) == len(untouched) == 4 and all(selected for _co, selected in state(first))
    names = json.dumps([first.name])
    cleanup = dict(objects=names, merge=False, degenerate=False, duplicate_faces=False,
                   loose=True, straight=False, normals=False)
    with bpy.context.temp_override(window=win, area=alternate, region=alternate_region):
        alternate.spaces.active.use_local_collections = True
        children = list(layer.layer_collection.children)
        index = 1 + children.index(layer.layer_collection.children[separate.name])
        assert bpy.ops.object.hide_collection(collection_index=index, toggle=True) == {'FINISHED'}
        layer.update()
        assert first.visible_get(view_layer=layer) and not second.visible_get(view_layer=layer)
        assert state(second) == untouched
        assert bpy.ops.angelo.tidy_mesh(**cleanup) == {'FINISHED'}
        REPORT["checks"]["tidy_restores_the_edit_set_across_Local_Collections"] = (
            len(state(first)) == 3 and state(second) == untouched and layer.objects.active == first)
        assert bpy.ops.angelo.place_origin(where='WORLD', objects=names) == {'FINISHED'}
        REPORT["checks"]["origin_restores_the_edit_set_across_Local_Collections"] = (
            first.location.x == 0 and min(co[0] for co, _selected in state(first)) == 3 and state(second) == untouched)

    with bpy.context.temp_override(window=win, area=primary, region=primary_region):
        bm = bmesh.from_edit_mesh(first.data)
        bm.verts.new((7, 0, 0)).select_set(True)
        bmesh.update_edit_mesh(first.data)
        second.hide_set(True, view_layer=layer)
        layer.update()
        assert state(second) == untouched and not second.visible_get(view_layer=layer)
        baseline = state(first)
        live_mesh = bmesh.from_edit_mesh(first.data)
        for operator, props in ((bpy.ops.angelo.tidy_mesh, cleanup),
                                (bpy.ops.angelo.place_origin, dict(objects=names, where='CENTER'))):
            try:
                operator(**props)
            except RuntimeError as error:
                denied = "Show all objects in the current edit set" in str(error)
            else:
                denied = False
            REPORT["checks"]["preflight_refuses_a_hidden_edit_member_" + operator.idname()] = (
                denied and live_mesh.is_valid and state(first) == baseline and state(second) == untouched)
        second.hide_set(False, view_layer=layer)
        assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    alternate.type = original_type


def edit_set_across_windows(win, observer):
    scene = win.scene
    layer = win.view_layer
    alternate = scene.view_layers.new("Other edit view layer")
    observer.view_layer = alternate
    assert observer.scene == scene and observer.view_layer == alternate and layer != alternate

    def triangle(name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (3, 4, 0)], [], [(0, 1, 2)])
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        return obj

    first = triangle("Edit target")
    with tempfile.TemporaryDirectory(dir=OUT) as scratch:
        source = triangle("External edit selection")
        path = str(Path(scratch) / "external.blend")
        bpy.data.libraries.write(path, {source})
        bpy.data.objects.remove(source, do_unlink=True)
        with bpy.data.libraries.load(path, link=True) as (available, linked):
            linked.objects = [available.objects[0]]
        boundary = linked.objects[0]
        scene.collection.objects.link(boundary)
        assert boundary.library is not None and not boundary.data.is_editable
        member = boundary.override_create(remap_local_usages=False)
        assert member is not None and member.override_library is not None and member.is_editable
        member.data = boundary.data.copy()
        assert member.data.is_editable and member.data.library is None and member.data.override_library is None
        scene.collection.objects.link(member)

        def layer_state(view_layer):
            return (view_layer.objects.active,
                    {obj for obj in view_layer.objects if obj.select_get(view_layer=view_layer)},
                    {obj for obj in view_layer.objects if obj.mode == 'EDIT'})

        def state():
            return layer_state(layer), layer_state(alternate)

        area, region = view(win)
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.object.select_all(action='DESELECT')
            for obj in (first, member, boundary):
                obj.select_set(True, view_layer=layer)
            layer.objects.active = first
            for obj in alternate.objects:
                obj.select_set(obj in {member, boundary}, view_layer=alternate)
            alternate.objects.active = member
            assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
            assert bpy.ops.mesh.select_all(action='SELECT') == {'FINISHED'}
            baseline = state()
            assert all(row[2] == {first, member} and boundary in row[1] for row in baseline)
            assert baseline[0][0] == first and baseline[1][0] == member
            cleanup = dict(objects=json.dumps([first.name]), merge=False, degenerate=False,
                           duplicate_faces=False, loose=True, straight=False, normals=False)
            assert len(bmesh.from_edit_mesh(first.data).verts) == 4
            assert bpy.ops.angelo.tidy_mesh(**cleanup) == {'FINISHED'}
            REPORT["checks"]["tidy_preserves_both_view_layers_after_write"] = (
                state() == baseline and len(bmesh.from_edit_mesh(first.data).verts) == 3
                and len(bmesh.from_edit_mesh(member.data).verts) == 4)

            live = bmesh.from_edit_mesh(first.data)
            live.verts.new((8, 0, 0)).select_set(True)
            bmesh.update_edit_mesh(first.data)
            member.hide_set(True, view_layer=layer)
            layer.update()
            assert member.mode == 'EDIT' and not member.visible_get(view_layer=layer)
            baseline = state()
            try:
                bpy.ops.angelo.tidy_mesh(**cleanup)
            except RuntimeError as error:
                refused = "Show all objects in the current edit set" in str(error)
            else:
                refused = False
            REPORT["checks"]["tidy_preserves_both_view_layers_after_refusal"] = (
                refused and state() == baseline and live.is_valid and len(live.verts) == 4)
            member.hide_set(False, view_layer=layer)
            assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
        bpy.data.objects.remove(member, do_unlink=True)
        bpy.data.libraries.remove(boundary.library)


def run():
    yield from wait_for(qa_boot.started, "Application did not start")
    manager = bpy.context.window_manager
    win = live_windows.first(manager)
    other = other_editor(win)
    area, region = view(win)
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 4))
        prop = bpy.context.active_object
        prop.name = "Wheel scope prop"

    REPORT["phase"] = "pointer"
    # A click aimed into another editor would choose a modifier by angle in the old window-wide handler.
    outside = inert_point(other)
    invoke(win, "modifiers")
    event(win, 'LEFTMOUSE', 'PRESS', outside)
    event(win, 'LEFTMOUSE', 'RELEASE', outside)
    yield from wait_for(lambda: helper_wheel.state(win) is None, "Outside click retained the wheel")
    REPORT["checks"]["outside_click_cannot_add_a_modifier"] = not prop.modifiers

    middle = midpoint(region)
    event(win, 'MOUSEMOVE', 'NOTHING', middle)
    event(win, 'Q', 'PRESS', middle, shift=True)
    yield from wait_for(lambda: helper_wheel.state(win) is not None, "Shift+Q did not open")
    yield from aim(win, "set_down")
    # Deliver the release with outside coordinates and without an intervening move event.
    event(win, 'Q', 'RELEASE', outside)
    yield from wait_for(lambda: helper_wheel.state(win) is None, "Outside release retained the wheel")
    REPORT["checks"]["outside_key_release_cannot_run_a_previous_hover"] = abs(prop.location.z - 4) < 1e-6

    invoke(win, "helpers")
    yield from aim(win, "set_down")
    event(win, 'MOUSEMOVE', 'NOTHING', outside)
    yield from wait_for(lambda: helper_wheel.state(win) is None, "Wheel stayed open after leaving its viewport")
    REPORT["checks"]["pointer_leave_clears_the_open_wheel"] = True

    invoke(win, "helpers")
    yield .3
    state = helper_wheel.state(win)
    assert state["layout"] == "radial", "The click fixture needs room for a radial wheel"
    cx, cy = state["centre"]
    gap = (cx, cy - 60 * state["scale"])
    assert not any(x <= gap[0] < x + w and y <= gap[1] < y + h for x, y, w, h in state["pills"])
    point = qa_hit.xy(qa_hit.RAW, region, *gap)
    event(win, 'MOUSEMOVE', 'NOTHING', point)
    event(win, 'LEFTMOUSE', 'PRESS', point)
    event(win, 'LEFTMOUSE', 'RELEASE', point)
    yield .3
    untouched = helper_wheel.state(win)
    REPORT["checks"]["empty_radial_space_neither_hovers_nor_clicks_a_choice"] = (
        untouched is not None and untouched["wheel"] == "helpers" and untouched["hover"] is None)
    key(win, "ESC")
    yield from wait_for(lambda: helper_wheel.state(win) is None, "Gap fixture did not close")

    REPORT["phase"] = "availability"
    assert not bpy.data.filepath
    invoke(win, "organize")
    yield from assert_refusal(win, "save_version", "save_version_unsaved", bpy.ops.angelo.save_version)
    with bpy.context.temp_override(window=win, area=area, region=region):
        assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
        assert bpy.ops.mesh.select_all(action='DESELECT') == {'FINISHED'}
    yield .25  # Let the Edit Mode headers and redo region settle before opening the wheel.
    invoke(win, "origin")
    yield from assert_refusal(win, "origin_selection", "origin_object_no_selection",
                              bpy.ops.angelo.place_origin, where="SELECTION")
    invoke(win, "modifiers")
    yield from assert_refusal(win, "mod_smooth", "smooth_by_angle_unavailable",
                              bpy.ops.angelo.add_modifier, kind="SMOOTH_BY_ANGLE")
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.object.mode_set(mode='OBJECT')
        blank = bpy.data.objects.new("Plain empty mesh", bpy.data.meshes.new("No points or modifiers"))
        win.scene.collection.objects.link(blank)
        bpy.ops.object.select_all(action='DESELECT')
        blank.select_set(True, view_layer=win.view_layer)
        win.view_layer.objects.active = blank
    yield .25  # Back in Object Mode: let the headers and redo region settle before opening the wheel, as above.
    invoke(win, "helpers")
    yield from assert_refusal(win, "set_down", "set_down_no_geometry", bpy.ops.angelo.set_down)
    blank.select_set(False, view_layer=win.view_layer)
    prop.select_set(True, view_layer=win.view_layer)
    win.view_layer.objects.active = prop
    parent = prop
    for name in ("Wheel child", "Wheel grandchild"):
        child = bpy.data.objects.new(name, None)
        win.scene.collection.objects.link(child)
        child.parent = parent
        child.select_set(True, view_layer=win.view_layer)
        parent = child
    win.view_layer.update()
    REPORT["checks"]["distribute_fixture_has_three_selected_objects"] = all(
        obj.select_get(view_layer=win.view_layer) for obj in (prop, parent, parent.parent))
    invoke(win, "line_up")
    yield from assert_refusal(win, "distribute_x", "distribute_no_movers", bpy.ops.angelo.distribute, axis="X")
    parent.select_set(False, view_layer=win.view_layer)
    parent.parent.select_set(False, view_layer=win.view_layer)
    invoke(win, "mirror")
    yield from assert_refusal(win, "copy_x", "mirror_copy_children", bpy.ops.angelo.mirror_across,
                              axis="X", method="COPY")
    solo_from_local_view(win)

    REPORT["phase"] = "edit_set"
    edit_set_across_views(win)
    yield .25

    REPORT["phase"] = "windows"
    previous = {w.as_pointer() for w in live_windows.windows(manager)}
    with bpy.context.temp_override(window=win):
        bpy.ops.wm.window_new_main()
    yield from wait_for(lambda: any(w.as_pointer() not in previous for w in live_windows.windows(manager)),
                        "Second window did not open")
    second = next(w for w in live_windows.windows(manager) if w.as_pointer() not in previous)
    assert second.scene == win.scene
    edit_set_across_windows(win, second)
    with bpy.context.temp_override(window=second):
        second.scene = bpy.data.scenes.new("Independent wheel scene")
    yield .4  # Let window creation/focus notifications run before starting both invocations.
    assert win.scene != second.scene
    targets = []
    for window, x, z in ((win, 11, 5), (second, -8, 7)):
        area, region = view(window)
        with bpy.context.temp_override(window=window, area=area, region=region):
            assert bpy.ops.mesh.primitive_cube_add(location=(x, 4, z)) == {'FINISHED'}
            target = bpy.context.active_object
            target.name = "Own wheel target"
            targets.append(target)
            window.view_layer.update()
    first_prop, second_prop = targets
    assert first_prop != second_prop and first_prop in win.scene.objects[:] and second_prop in second.scene.objects[:]
    invoke(win, "origin")
    invoke(second, "organize")
    yield .3
    first_state, second_state = helper_wheel.state(win), helper_wheel.state(second)
    REPORT["checks"]["two_window_invocations_keep_their_own_choices"] = (
        first_state is not None and first_state["wheel"] == "origin" and
        second_state is not None and second_state["wheel"] == "organize")
    event(win, "WINDOW_DEACTIVATE", "NOTHING", midpoint(view(win)[1]))
    yield from wait_for(lambda: helper_wheel.state(win) is None, "Focus loss did not retire the first wheel")
    remaining = helper_wheel.state(second)
    REPORT["checks"]["focus_loss_in_the_first_window_keeps_the_second_wheel"] = (
        remaining is not None and second_state is not None and
        all(remaining[key] == second_state[key] for key in ("wheel", "enabled", "centre", "pills")))

    for window, target, untouched in ((win, first_prop, second_prop), (second, second_prop, first_prop)):
        assert window.view_layer.objects.active == target and target.location.z > 1
        still = untouched.matrix_world.copy()
        expected = target.location.copy()
        expected.z = 1
        invoke(window, "helpers")
        _index, point = yield from aim(window, "set_down")
        event(window, 'LEFTMOUSE', 'PRESS', point)
        event(window, 'LEFTMOUSE', 'RELEASE', point)
        yield from wait_for(lambda: helper_wheel.state(window) is None, "Choice did not dispatch in its window")
        REPORT["checks"]["dispatch_moves_only_the_owner_at_x_%g" % target.location.x] = (
            (target.location - expected).length < 1e-6 and untouched.matrix_world == still)

    invoke(second, "organize")
    target_area, _region = view(second)
    target_area.type = 'IMAGE_EDITOR'
    yield from wait_for(lambda: helper_wheel.state(second) is None, "Context loss did not retire its draw and timer")
    REPORT["checks"]["a_changed_editor_retires_its_wheel"] = True
    REPORT["phase"] = "complete"


def tick():
    try:
        return next(steps)
    except StopIteration:
        REPORT["success"] = REPORT["phase"] == "complete" and all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helper-wheel-context.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    bpy.ops.wm.quit_blender()
    return None


steps = run()
bpy.app.timers.register(tick, first_interval=0.25)
