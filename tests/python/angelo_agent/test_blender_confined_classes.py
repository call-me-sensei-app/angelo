# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interface classes a confined agent script registers keep working in the running app after the script ended
(doc/angelo/script_confinement.rst, "Work that outlives the script").

At the end of a confined script's region its classes' methods become ``ConfinedAttr``: read from the class they are
trampolines that run the method confined. Blender's class registration and calls (``bpy_class_call``) check the
callable the trampoline runs and call the trampoline. Found on 2.2.0's freeze head (and in 2.0.0, 2.1.0): every
operator, panel, menu and list an agent script added failed once the script ended.

Kinds, each registered by one confined script and used after it ended, by the real interface:
* an Operator (execute and classmethod poll) run with ``bpy.ops``;
* a Panel in the 3D view's sidebar, drawn by the draw loop, which draws a UIList (``template_list``);
* a Menu opened with ``wm.call_menu``;
* re-registration: the panel unregistered and registered again by Angelo's code; a panel class the script defined
  but did not register, registered after it;
* re-entry, each refused while Blender is inside the read-only call, the panel drawn again, the app running: a
  panel's instance ``__del__`` (run as Blender releases it after the draw) and ``__init__`` (run as Blender makes it)
  unregistering their own class; a UIList's ``__init__`` (a nested call inside the panel's draw) unregistering the
  outer panel; an exception hook (run as Blender reports a raising draw) unregistering the raising panel; an
  ``update=`` callback the panel's draw triggers (writes are allowed again there) unregistering the panel; a child
  panel of an ordinary add-on's panel unregistering that parent the same way; an ordinary add-on panel's draw
  triggering the script's ``update=``, which tries to unregister that panel; a gizmo's writable ``setup`` (made by
  its group's read-only ``setup``) unregistering the group; a ``draw`` held by a descriptor whose ``__get__``
  unregisters the class;
* stock parity: an ordinary add-on's own ``update=`` reached from its panel's draw still registers a class.
Every callback records ``confined()`` and must run confined.

Factory-startup GUI, isolated state; no provider, account, network or paid call. Run through
``run_native_suites.py --gui --include test_blender_confined_classes``; ``confined-classes.json`` has ``success``
and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-confined-classes-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "accounts"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = OUT / "confined-classes.json"
state = {"phase": "startup", "checks": {}, "details": {}}
seen, left = {}, {}

SCRIPT = """
def build(seen, confined):
    def note(name):
        seen[name] = seen.get(name, 0) + 1
        if not confined():
            seen.setdefault('unconfined', []).append(name)

    class ANGELO_OT_confined_probe(bpy.types.Operator):
        bl_idname = 'angelo_probe.confined_classes'
        bl_label = 'Confined classes probe'

        @classmethod
        def poll(cls, context):
            note('operator_poll')
            return True

        def execute(self, context):
            note('operator_execute')
            return {'FINISHED'}

    def try_unregister(cls, name):
        try:
            bpy.utils.unregister_class(cls)
            seen[name + '_unregistered'] = seen.get(name + '_unregistered', 0) + 1
        except Exception as error:
            seen[name + '_refused'] = seen.get(name + '_refused', 0) + 1
            seen[name + '_error'] = str(error)[:200]

    class ANGELO_UL_confined_probe(bpy.types.UIList):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            # Made by Blender inside the panel's draw (a nested call): the outer panel can't go away now.
            if seen.get('outer_panel') is not None:
                try_unregister(seen['outer_panel'], 'nested')

        def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
            note('list_item')
            layout.label(text=item.name)

    class ANGELO_MT_confined_probe(bpy.types.Menu):
        bl_idname = 'ANGELO_MT_confined_probe'
        bl_label = 'Confined probe'

        def draw(self, context):
            note('menu_draw')
            self.layout.label(text='probe')

    class ANGELO_PT_confined_probe(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'Item'
        bl_label = 'Confined probe'

        def draw(self, context):
            note('panel_draw')
            self.layout.template_list('ANGELO_UL_confined_probe', '', bpy.data, 'objects', context.scene,
                                      'frame_current', rows=2)
            self.layout.menu('ANGELO_MT_confined_probe')

    class ANGELO_PT_confined_reentry(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'Item'
        bl_label = 'Confined re-entry'

        def draw(self, context):
            note('reentry_draw')
            self.layout.label(text='re-entry')

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            try_unregister(type(self), 'init')   # Made by Blender for the draw.

        def __del__(self):
            # Released by Blender after the read-only draw returned: unregistering here would free the panel type
            # while the draw loop still holds it.
            try_unregister(type(self), 'reentry')

    class ANGELO_PT_confined_raises(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'Item'
        bl_label = 'Confined raises'

        def draw(self, context):
            note('raises_draw')
            raise ValueError('confined draw probe')

    class ANGELO_PT_confined_later(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'Item'
        bl_label = 'Confined later'

        def draw(self, context):
            note('later_draw')
            self.layout.label(text='later')

    def self_update(self, context):
        try_unregister(seen['targets']['writer'], 'update_self')

    def parent_update(self, context):
        try_unregister(seen['targets']['plain_parent'], 'update_parent')

    def from_plain_update(self, context):
        try_unregister(seen['targets']['plain_parent'], 'from_plain')

    def operator_update(self, context):
        # Writes are allowed again in an update=, but Blender is still inside the draw: no operator.
        try:
            bpy.ops.ed.undo_push(message='probe')
            seen['update_op_ran'] = seen.get('update_op_ran', 0) + 1
        except Exception as error:
            seen['update_op_refused'] = seen.get('update_op_refused', 0) + 1
            seen['update_op_error'] = str(error)[:200]

    def timer_op():
        # A confined timer runs outside any class call: its operator runs.
        note('timer_op_calls')   # Records that it runs, and whether confined (every_callback_ran_confined).
        try:
            seen['timer_op'] = sorted(bpy.ops.angelo_probe.confined_classes())
        except Exception as error:
            seen['timer_op_error'] = str(error)[:200]
        return None

    bpy.types.WindowManager.angelo_probe_op = bpy.props.IntProperty(update=operator_update)
    bpy.types.WindowManager.angelo_probe_self = bpy.props.IntProperty(update=self_update)
    bpy.types.WindowManager.angelo_probe_parent = bpy.props.IntProperty(update=parent_update)
    bpy.types.WindowManager.angelo_probe_from_plain = bpy.props.IntProperty(update=from_plain_update)

    class ANGELO_PT_confined_writer(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'Item'
        bl_label = 'Confined writer'

        def draw(self, context):
            note('writer_draw')
            context.window_manager.angelo_probe_self += 1   # Its update= runs with writes allowed again.
            context.window_manager.angelo_probe_op += 1

    class ANGELO_PT_confined_child(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_parent_id = 'ANGELO_PT_plain_parent'
        bl_label = 'Confined child'

        def draw(self, context):
            note('child_draw')
            context.window_manager.angelo_probe_parent += 1

    class ANGELO_GT_confined_probe(bpy.types.Gizmo):
        bl_idname = 'ANGELO_GT_confined_probe'

        def setup(self):
            # Writable, made inside the group's read-only setup.
            seen['gizmo_setup'] = seen.get('gizmo_setup', 0) + 1
            try_unregister(seen['targets']['gizmo_group'], 'gizmo')

        def draw(self, context):
            pass

    class ANGELO_GGT_confined_probe(bpy.types.GizmoGroup):
        bl_idname = 'ANGELO_GGT_confined_probe'
        bl_label = 'Confined probe gizmos'
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'WINDOW'
        bl_options = {'3D', 'PERSISTENT'}

        @classmethod
        def poll(cls, context):
            return True

        def setup(self, context):
            note('group_setup')
            self.gizmos.new('ANGELO_GT_confined_probe')

    def described_draw(self, context):
        note('descr_draw')

    class Described:
        def __get__(self, instance, owner):
            if seen.get('targets'):
                try_unregister(owner, 'descr')
            return described_draw

    class ANGELO_PT_confined_described(bpy.types.Panel):
        bl_space_type = 'VIEW_3D'
        bl_region_type = 'UI'
        bl_category = 'Item'
        bl_label = 'Confined described'
        draw = Described()

    return (ANGELO_OT_confined_probe, ANGELO_UL_confined_probe, ANGELO_MT_confined_probe, ANGELO_PT_confined_probe,
            ANGELO_PT_confined_reentry, ANGELO_PT_confined_later, ANGELO_PT_confined_raises,
            ANGELO_PT_confined_writer, ANGELO_PT_confined_child, ANGELO_GT_confined_probe, ANGELO_GGT_confined_probe,
            ANGELO_PT_confined_described, timer_op)

(operator, ui_list, menu, panel, reentry, later, raises, writer, child, gizmo, gizmo_group,
 described, timer_op) = build(seen, confined)
for cls in (operator, ui_list, menu, panel, reentry, raises, writer, child, gizmo, gizmo_group, described):
    bpy.utils.register_class(cls)
bpy.app.timers.register(timer_op, first_interval=1.0)   # Fires after the script ended.
left.update(operator=operator, ui_list=ui_list, menu=menu, panel=panel, reentry=reentry, later=later, raises=raises,
            writer=writer, child=child, gizmo=gizmo, gizmo_group=gizmo_group, described=described)
"""


def registered(cls):
    """Whether a class is registered with Blender: registration gives it its own bl_rna (gizmo groups have no
    is_registered)."""
    return "bl_rna" in cls.__dict__


def finish():
    state["details"]["seen"] = dict(seen)
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CONFINED_CLASSES", json.dumps(state, default=str), flush=True)
    sys.excepthook = sys.__excepthook__
    for name in ("described", "gizmo_group", "gizmo", "child", "writer", "raises", "later", "reentry", "panel",
                 "menu", "ui_list", "operator", "plain_parent", "plain_made"):
        cls = left.get(name)
        if cls is not None and registered(cls):
            try:
                bpy.utils.unregister_class(cls)
            except RuntimeError:
                pass
    left.clear()
    bpy.ops.wm.quit_blender()


def view3d():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                return window, area
    return None, None


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def plain_update(self, context):
    # An ordinary add-on's own update= reached from its panel's draw: registering a class works as upstream.
    if "plain_made" not in left:
        made = type("ANGELO_OT_plain_made", (bpy.types.Operator,), {
            "bl_idname": "angelo_probe.plain_made", "bl_label": "Plain made",
            "execute": lambda self, context: {'FINISHED'}})
        try:
            bpy.utils.register_class(made)
            left["plain_made"] = made
            seen["plain_registered"] = True
        except Exception as error:   # noqa: BLE001 - recorded for the check.
            seen["plain_error"] = str(error)[:200]


class ANGELO_PT_plain_parent(bpy.types.Panel):
    """An ordinary add-on's panel (the suite's own code, not an agent script's)."""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Item'
    bl_label = 'Plain parent'

    def draw(self, context):
        seen["plain_draw"] = seen.get("plain_draw", 0) + 1
        wm = context.window_manager
        wm.angelo_plain_toggle += 1           # Its own update= (registers a class).
        if hasattr(wm, "angelo_probe_from_plain"):
            wm.angelo_probe_from_plain += 1   # The script's update=, confined, reached from an ordinary draw.


def start():
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit
    window, area = view3d()
    area.spaces.active.show_region_ui = True
    bpy.types.WindowManager.angelo_plain_toggle = bpy.props.IntProperty(update=plain_update)
    bpy.utils.register_class(ANGELO_PT_plain_parent)
    left["plain_parent"] = ANGELO_PT_plain_parent
    admit("suite", SCRIPT)
    script_confinement.run_confined(SCRIPT, {"__name__": "__angelo_script__", "bpy": bpy, "seen": seen, "left": left,
                                             "confined": script_confinement.confined}, None, "suite", finish=dict)
    state["checks"]["script_registered_its_classes"] = set(left) - {"plain_parent"} == {
        "operator", "ui_list", "menu", "panel", "reentry", "later", "raises", "writer", "child", "gizmo",
        "gizmo_group", "described"}
    import _bpy
    state["checks"]["class_methods_confined_after_the_script"] = _bpy._angelo_guard.is_deferred(left["panel"].draw)
    seen.clear()   # Only what runs after the script counts below.
    seen["outer_panel"] = left["panel"]   # For the nested case: the list's __init__ tries to unregister it.
    seen["targets"] = {"writer": left["writer"], "plain_parent": left["plain_parent"],
                       "gizmo_group": left["gizmo_group"]}

    def hook(kind, value, trace):
        # Angelo's code's hook, run as Blender reports the raising draw: the raising panel can't go away now.
        seen["hook_calls"] = seen.get("hook_calls", 0) + 1
        try:
            bpy.utils.unregister_class(left["raises"])
            seen["hook_unregistered"] = seen.get("hook_unregistered", 0) + 1
        except Exception as error:   # noqa: BLE001 - recorded for the check.
            seen["hook_refused"] = seen.get("hook_refused", 0) + 1
            seen["hook_error"] = str(error)[:200]
    sys.excepthook = hook


started = time.monotonic()
steps = {}


def tick():
    global started
    try:
        phase = state["phase"]
        redraw()
        if phase == "startup":
            start()
            state["phase"], started = "drawing", time.monotonic()
            return 0.2
        waited = time.monotonic() - started
        checks = state["checks"]
        if phase == "drawing":
            if (seen.get("panel_draw", 0) < 2 or seen.get("reentry_draw", 0) < 2
                    or seen.get("raises_draw", 0) < 2 or not seen.get("child_draw") or not seen.get("gizmo_setup")
                    or not seen.get("descr_draw") or not seen.get("writer_draw")
                    or not (seen.get("timer_op") or seen.get("timer_op_error"))) and waited < 20:
                return 0.2
            refused = "cannot run while Blender is calling a class's read-only function"

            def refused_every_time(name, cls):
                return (seen.get(name + "_refused", 0) >= 1 and not seen.get(name + "_unregistered")
                        and refused in seen.get(name + "_error", "") and registered(cls))
            checks["init_unregister_refused"] = refused_every_time("init", left["reentry"])
            checks["nested_list_init_unregister_of_outer_panel_refused"] = refused_every_time("nested", left["panel"])
            checks["excepthook_unregister_refused_while_reporting"] = (
                seen.get("hook_refused", 0) >= 1 and not seen.get("hook_unregistered")
                and refused in seen.get("hook_error", "") and registered(left["raises"]))
            checks["panel_drawn_after_the_script"] = seen.get("panel_draw", 0) >= 2
            checks["list_items_drawn_after_the_script"] = seen.get("list_item", 0) >= 1
            # Re-entry: each release tried to unregister during the draw; every try refused, class still there.
            checks["reentry_unregister_refused_while_drawing"] = (
                refused_every_time("reentry", left["reentry"]) and seen.get("reentry_draw", 0) >= 2)
            checks["update_in_draw_unregistering_its_panel_refused"] = refused_every_time("update_self", left["writer"])
            checks["child_update_unregistering_ordinary_parent_refused"] = refused_every_time(
                "update_parent", left["plain_parent"]) and seen.get("child_draw", 0) >= 1
            checks["script_update_from_ordinary_draw_refused"] = refused_every_time("from_plain", left["plain_parent"])
            checks["gizmo_setup_unregistering_its_group_refused"] = (
                seen.get("gizmo_setup", 0) >= 1 and refused_every_time("gizmo", left["gizmo_group"]))
            checks["draw_descriptor_get_unregistering_refused"] = (
                refused_every_time("descr", left["described"]) and seen.get("descr_draw", 0) >= 1)
            checks["operator_from_update_in_draw_refused"] = (
                seen.get("update_op_refused", 0) >= 1 and not seen.get("update_op_ran")
                and refused in seen.get("update_op_error", ""))
            checks["confined_timer_operator_runs"] = (
                seen.get("timer_op") == ["FINISHED"] and not seen.get("timer_op_error")
                and seen.get("timer_op_calls") == 1 and "timer_op_calls" not in seen.get("unconfined", []))
            checks["ordinary_addon_update_still_registers"] = (
                seen.get("plain_registered") is True and not seen.get("plain_error"), seen.get("plain_error"))[0]
            window, area = view3d()
            executed = seen.get("operator_execute", 0)   # The confined timer above ran it once already.
            with bpy.context.temp_override(window=window, area=area):
                result = bpy.ops.angelo_probe.confined_classes()
            checks["operator_runs_after_the_script"] = (
                sorted(result) == ["FINISHED"] and seen.get("operator_execute") == executed + 1
                and seen.get("operator_poll", 0) >= 1)
            with bpy.context.temp_override(window=window, area=area):
                bpy.ops.wm.call_menu(name="ANGELO_MT_confined_probe")
            state["phase"], started = "menu", time.monotonic()
            return 0.2
        if phase == "menu":
            if not seen.get("menu_draw") and waited < 10:
                return 0.2
            checks["menu_drawn_after_the_script"] = seen.get("menu_draw", 0) >= 1
            # Re-registration by Angelo's code: the script's panel again, and one it only defined.
            bpy.utils.unregister_class(left["panel"])
            bpy.utils.register_class(left["panel"])
            bpy.utils.register_class(left["later"])
            steps["panel_before"] = seen.get("panel_draw", 0)
            state["phase"], started = "reregistered", time.monotonic()
            return 0.2
        if phase == "reregistered":
            if (seen.get("panel_draw", 0) <= steps["panel_before"] or not seen.get("later_draw")) and waited < 20:
                return 0.2
            checks["panel_drawn_after_reregistration"] = seen.get("panel_draw", 0) > steps["panel_before"]
            checks["class_defined_by_the_script_registered_later"] = seen.get("later_draw", 0) >= 1
            checks["every_callback_ran_confined"] = not seen.get("unconfined")
            state["phase"] = "complete"
            finish()
            return None
        return None
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
        finish()
        return None


addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5, persistent=True)
