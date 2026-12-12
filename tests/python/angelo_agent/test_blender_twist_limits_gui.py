# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits in a real window: the chat bar's + > Rig > Twist limits row, the armature's Twist Limits panel, an
edit and its Undo, with screenshots (doc/angelo/rigging.rst, "Twist limits").

A generated Rigify rig (Rigify's human metarig, generated) is the armature. Checks: the operator and panel are
registered; the + menu's Rig group has the row for ``angelo.set_twist_limits``; before any limit is set the panel
says posing keeps a body's ranges; the row clicked through the menu's own dispatch stores a range on each role bone
and the panel lists every one; the forearm's Maximum edited as a field edits it (its own Undo step) is what the panel
shows; one Undo puts the previous range back, another removes the limits. Screenshots: the panel empty, filled, and
after the edit. Run in a window:
``--factory-startup`` without ``--background``; it enables Angelo itself.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and not bpy.app.background, "Run in a window"
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-twist-limits-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
state = {"success": False, "checks": {}, "phase": "setup", "screenshots": [], "details": {}}
bpy.context.preferences.view.show_splash = False


def check(name, passed, detail=None):
    state["checks"][name] = bool(passed)
    if detail is not None:
        state["details"][name] = detail


def write():
    (OUT / "twist-limits-gui.json").write_text(json.dumps(state, indent=2, default=str))


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)


def properties_area():
    """A Properties editor on the armature's Data tab: the window's own, else its largest non-3D area."""
    areas = window().screen.areas
    area = next((item for item in areas if item.type == 'PROPERTIES'), None)
    if area is None:
        area = max((item for item in areas if item.type != 'VIEW_3D'), key=lambda item: item.width * item.height)
        area.type = 'PROPERTIES'
    area.spaces.active.context = 'DATA'
    return area


def open_panel():
    """Draw the panel open and first: Blender has no API to open one panel (a click on its header does), so the test
    re-registers it without DEFAULT_CLOSED, ordered before the armature's own panels."""
    from angelo_agent import rig_twist_ui
    cls = rig_twist_ui.ANGELO_PT_twist_limits
    bpy.utils.unregister_class(cls)
    cls.bl_options = set()
    cls.bl_order = -100
    bpy.utils.register_class(cls)


def rigify_rig():
    bpy.data.batch_remove(tuple(bpy.data.objects))
    bpy.ops.preferences.addon_enable(module="rigify")
    bpy.ops.object.armature_human_metarig_add()
    metarig = bpy.context.view_layer.objects.active
    bpy.ops.pose.rigify_generate()
    rig = next(o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id") and o is not metarig)
    metarig.hide_set(True)
    for item in bpy.context.view_layer.objects:
        item.select_set(item is rig)
    bpy.context.view_layer.objects.active = rig
    return rig


def steps():
    from angelo_agent import chat_destinations, rig_twist, rig_twist_ui
    check("operator_and_panel_registered", hasattr(bpy.ops.angelo, "set_twist_limits")
          and hasattr(bpy.types, "ANGELO_PT_twist_limits"))
    rows = chat_destinations.menu_rows(open_groups={chat_destinations.RIG_GROUP})
    row = next((item for item in rows if item.get("value") == "rig_twist"), None)
    check("plus_menu_rig_row_runs_set_twist_limits", row is not None and row.get("depth") == 1
          and row.get("operator") == "angelo.set_twist_limits")
    state["details"]["row"] = {k: row.get(k) for k in ("value", "label", "depth", "operator")} if row else None
    rig = rigify_rig()
    bpy.ops.ed.undo_push(message="Rig generated")   # Fixture steps push none of their own: the baseline to undo to.
    properties_area()
    open_panel()
    yield 0.8
    check("panel_empty_before", rig_twist_ui.limited(rig) == [])
    capture("panel-before.png")
    # The person's click on the row: the menu's own dispatch, which runs the row's operator as a click does.
    from types import SimpleNamespace
    from angelo_agent import chat_add_nav
    menu = {"popover": {"rows": [row] if row else []}}
    controller = SimpleNamespace(version=0, chosen_tools=[])   # The chat's controller as the menu sees it.
    with bpy.context.temp_override(window=window(), active_object=rig, object=rig):
        chat_add_nav.dispatch(bpy.context, controller, menu, "popup_add_open", "rig_twist")
    listed = rig_twist_ui.limited(rig)
    check("menu_row_sets_twist_limits", len(listed) >= 14
          and all(rig.pose.bones[name].get(rig_twist.ON_KEY) for name, _ in listed),
          {name: role for name, role in listed})
    yield 0.8
    capture("panel-limits.png")
    name = next(n for n, role in listed if role == "LeftLowerArm")
    before = round(math.degrees(rig.pose.bones[name][rig_twist.MAX_KEY]), 3)
    rig_name = rig.name   # Undo reloads the data: the Python references go stale.
    # The person types 30 into the forearm's Maximum: a property edit as the field makes it, with its own Undo step.
    path = 'pose.bones["%s"]["%s"]' % (name, rig_twist.MAX_KEY)
    with bpy.context.temp_override(window=window(), object=rig, active_object=rig):
        edited = bpy.ops.wm.context_set_float('EXEC_DEFAULT', True, data_path="object." + path,
                                              value=math.radians(30.0))
    check("field_edit_finishes", edited == {'FINISHED'})
    yield 0.8
    check("edit_shown", round(math.degrees(bpy.data.objects[rig_name].pose.bones[name][rig_twist.MAX_KEY]), 3) == 30.0)
    capture("panel-edited.png")
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo()
    yield 0.5
    rig = bpy.data.objects[rig_name]
    after = round(math.degrees(rig.pose.bones[name][rig_twist.MAX_KEY]), 3)
    check("undo_restores_the_range", after == before, {"before": before, "after_undo": after})
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo()
    yield 0.5
    rig = bpy.data.objects[rig_name]
    check("undo_again_removes_the_limits", rig_twist_ui.limited(rig) == []
          and not any(key in rig.pose.bones[name].keys() for key in rig_twist.KEYS))
    listed_names = [n for n, _ in listed]
    check("forearm_default_is_a_body_range", 60.0 <= before <= 180.0, {"forearm_max": before})
    state["details"]["forearm_max_before"] = before
    state["details"]["marked"] = listed_names
    # Limit While Posing from the panel's toggle (its operator as the button runs it). On the generated Rigify rig the
    # toggle installs driven Swing Twist (Y) limits onto the aligned FK controls (forearm_fk.L/R, hand_fk.L/R, etc.),
    # driven live from the DEF-* ranges. On a rig posed by its own bones, each direct bone gets the native limit.
    from angelo_agent import rig_twist_pose
    with bpy.context.temp_override(window=window(), object=rig, active_object=rig):
        bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', True, armature=rig_name)
        rigify_posing = bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', True, armature=rig_name, enable=True)
    rig = bpy.data.objects[rig_name]
    rigify_limited = [pb.name for pb, _c in rig_twist_pose.owned(rig)]
    check("posing_toggle_works_on_rigify", rigify_posing == {'FINISHED'} and rig_twist_pose.enabled(rig)
          and "forearm_fk.L" in rigify_limited and "hand_fk.L" in rigify_limited,
          {"result": str(rigify_posing), "limited": sorted(rigify_limited)})
    # Run the auto-rig post-generation step on this fresh human. An ordinary Rigify
    # rig has no Joint Limits panel until the generated defaults are installed.
    from angelo_agent import rig_auto_limits
    cls = rig_twist_ui.ANGELO_PT_joint_limits
    check("ordinary_rig_keeps_its_settings", not cls.poll(bpy.context))
    bpy.utils.unregister_class(cls)
    cls.bl_options = set()
    cls.bl_order = -110
    bpy.utils.register_class(cls)
    rig_twist_pose.remove(rig)
    rig_auto_limits.install(rig, ("L", "R"))
    bpy.ops.ed.undo_push(message="Generated joint limits")
    yield 0.8
    check("joint_panel_on_generated_human", cls.poll(bpy.context) and rig[rig_auto_limits.SWITCH]
          and rig.get("angelo_grip_L") == 0.0 and rig.get("angelo_grip_R") == 0.0)
    capture("panel-joints.png")
    path = 'pose.bones["ORG-f_index.02.L"].constraints["%s"].max_x' % rig_auto_limits.NAME
    with bpy.context.temp_override(window=window(), object=rig, active_object=rig):
        edited = bpy.ops.wm.context_set_float('EXEC_DEFAULT', True, data_path="object." + path, value=math.radians(72))
    yield 0.5
    check("finger_field_edited", edited == {'FINISHED'} and abs(math.degrees(rig.path_resolve(path)) - 72) < 0.001)
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo()
    yield 0.5
    rig = bpy.data.objects[rig_name]
    check("joint_limit_undo", abs(math.degrees(rig.path_resolve(path)) - 110) < 0.001)
    from qa_humanoid import humanoid
    roles = ["Hips", "Spine", "Chest", "Neck", "Head"] + [side + part for side in ("Left", "Right") for part in (
        "Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
    posed = humanoid("PosedByHand", {role: "hand_" + role for role in roles}, 1.6, 0, clavicles=True, root=False)
    posed.location.x = 3.0
    rig_name = posed.name
    with bpy.context.temp_override(window=window(), object=posed, active_object=posed):
        bpy.ops.angelo.set_twist_limits('EXEC_DEFAULT', True, armature=rig_name)
        posing = bpy.ops.angelo.twist_limits_posing('EXEC_DEFAULT', True, armature=rig_name, enable=True)
    yield 0.8
    rig = bpy.data.objects[rig_name]
    limits = [c for pb in rig.pose.bones for c in pb.constraints if c.name == rig_twist_pose.NAME]
    check("posing_toggle_adds_native_limits", posing == {'FINISHED'} and rig_twist_pose.enabled(rig)
          and all(c.use_swing_twist_y and c.use_limit_y and c.owner_space == 'LOCAL' for c in limits),
          {"limits": len(limits)})
    capture("panel-posing.png")

    # The sliders appear only on a character with five distinct toes.
    from rig_motion_fixture import body, skin, update
    from angelo_agent import rig_auto
    with bpy.context.temp_override(window=window()):
        mesh = body("female")
        result = rig_auto.build(bpy.context, mesh)
        rig = bpy.data.objects[result["rig"]]
        rig_name, mesh_name = rig.name, mesh.name
        properties_area()
        bpy.ops.ed.undo_push(message="Fitted foot")
    yield 0.8
    rest = skin(mesh)
    # wm.context_set_float cannot find the Undo owner of an ID property
    # directly on the object. Record the slider edit as its own step.
    with bpy.context.temp_override(window=window()):
        rig["angelo_toe_big_L"] = -0.7
        update(rig)
        bpy.ops.ed.undo_push(message="Lift big toe")
    yield 0.8
    check("toe_slider_moves_skin", rig["angelo_toe_big_L"] == -0.7 and abs(skin(mesh) - rest).max() > .002)
    area = properties_area()
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.view2d.scroll_down(page=True)
    yield 0.5
    capture("panel-toes.png")
    path = 'pose.bones["DEF-toe_big.01.L"].constraints["%s"].max_x' % rig_auto_limits.NAME
    with bpy.context.temp_override(window=window(), object=rig, active_object=rig):
        edit = bpy.ops.wm.context_set_float('EXEC_DEFAULT', True, data_path="object." + path, value=math.radians(9))
    yield 0.5
    check("toe_limit_edited", edit == {'FINISHED'} and abs(math.degrees(rig.path_resolve(path)) - 9) < 0.001)
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo()
    yield 0.5
    rig = bpy.data.objects[rig_name]
    check("toe_limit_undo", abs(math.degrees(rig.path_resolve(path)) - 24) < 0.001 and
          rig["angelo_toe_big_L"] == -0.7)
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo()
    yield 0.8
    check("toe_slider_undo", bpy.data.objects[rig_name].get("angelo_toe_big_L") == 0. and
          (abs(skin(bpy.data.objects[mesh_name]) - rest)).max() < 1e-5)


def run():
    generator = steps()

    def tick():
        try:
            delay = next(generator)
            return delay
        except StopIteration:
            state["phase"] = "complete"
            state["success"] = bool(state["checks"]) and all(state["checks"].values())
        except Exception:
            state["error"] = traceback.format_exc()
        write()
        print("ANGELO_TWIST_LIMITS_GUI", json.dumps({"success": state["success"]}), flush=True)
        bpy.ops.wm.quit_blender()
        return None

    # Held until Angelo's start-up (the first tab build its enable schedules) is over: qa_boot.gated.
    bpy.app.timers.register(qa_boot.gated(tick), first_interval=2)


run()
