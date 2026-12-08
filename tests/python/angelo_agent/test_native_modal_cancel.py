# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender ends a modal operator itself through ``cancel``, never ``modal`` (its window closes, a file loads, Blender
quits). A modal that keeps a timer on the operator (assigned in the class, or by a helper the operator hands itself to)
is driving work on it, so it must define ``cancel``: without one the timer leaks and the work stops wherever it was (UV
Layout's run left the meshes half laid out, decals review 2026-11-27; the Accept card stayed queued for a gone
operator, UV-cancel review 2026-12-04). Decals' rule in test_native_edit_tool_inventory.py is the same for draw
handlers. Disabling the add-on frees a modal WITHOUT ``cancel`` (wm.cc WM_operator_handlers_clear): UV Layout's
``unregister`` ends its running layouts itself.

UV Layout's ``cancel`` hands the layout to ``_Drain``, run here from its own source against a fake ``bpy``: it stops
the layout on its first tick, waits while a pack job runs, puts its meshes back using current view-layer membership,
and forgets a layout whose scene is gone without touching anything.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import logging
import sys
import types
import unittest
from unittest import mock
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"


class CancelTouchesNothing(unittest.TestCase):
    def test_uv_layouts_cancel_touches_nothing_itself(self):
        """Blender may be part way through reading a file when it calls ``cancel``: the layout is only handed on."""
        tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        run = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_uv_layout_run")
        cancel = next(n for n in run.body if isinstance(n, ast.FunctionDef) and n.name == "cancel")
        calls = {ast.unparse(c.func) for c in ast.walk(cancel) if isinstance(c, ast.Call)}
        self.assertIn("_Drain(run).start", calls)
        self.assertFalse({c for c in calls if c.split(".")[-1] in {"advance", "stop", "fail", "abandon", "_end"}})


class FakeLayout:
    """A layout mid-pack: ``advance`` reports PACKING while its job runs, then puts the meshes back once stopped."""

    def __init__(self, packs=2, fault=None):
        self.job_ticks, self.fault = packs, fault
        self.calls, self.error, self.restored, self.unrestored = [], None, None, []

    def stop(self, scene):
        self.calls.append("stop")
        self.stopping = True

    def fail(self, scene, reason):
        self.calls.append("fail")
        self.error, self.stopping = reason, True

    def abandon(self, reason, restore=False):
        self.calls.append("abandon")
        self.error, self.restored = self.error or reason, restore

    def forget(self, reason):
        self.calls.append("forget")
        self.error = reason

    def advance(self, scene, locked):
        self.calls.append("advance")
        if self.fault:
            raise self.fault
        if self.job_ticks:
            self.job_ticks -= 1
            return ("PACKING", 0.5)
        if locked:
            return ("PACKING", 0.5)
        assert self.stopping, "a cancelled layout is put back, never packed on"
        self.restored = True
        return ("STOPPED", 0.5)


class _MeshData:
    def __init__(self, uid, is_editmode=False, edit_lifetime=None):
        self.session_uid = uid
        self.is_editmode = is_editmode
        self.edit_lifetime = edit_lifetime


class _Obj:
    def __init__(self, name, mode, uid, data=None):
        self.name, self.mode, self.session_uid = name, mode, uid
        self.type = "MESH"
        self.data = _MeshData(1000 + uid, is_editmode=(mode == "EDIT")) if data is None else data


class _Layer:
    """A view layer with its current membership and active object."""

    def __init__(self, name, scene, objects, active):
        self.name, self.id_data = name, scene
        self.members = set(objects)
        self.objects = types.SimpleNamespace(active=active)


def _drain_namespace(test, alive=True, locked=False, shown=True, layer_alive=None, confined=False):
    """Drive the real drain from a timer in Scene A. Scene B has the layout and a separate edit session."""
    snap_tree = ast.parse((ADDON / "uv_layout_snapshot.py").read_text(encoding="utf-8"))
    snap_names = {"is_confined", "_visible", "edit_mode_meshes", "_owned_stock_exit",
                  "_stock_leave_layer", "leave_edit_sessions"}
    snap_wanted = [n for n in snap_tree.body if isinstance(n, ast.FunctionDef) and n.name in snap_names]
    tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
    names = {"_leave_edit", "_Drain", "_Run", "_end_running"}
    wanted = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
    timers, exits, stock_exits, guards, removed = [], [], [], [], []
    scene_a, scene_b = types.SimpleNamespace(name="A"), types.SimpleNamespace(name="B")
    a_cube = _Obj("A cube", "OBJECT", 1)
    crates = [_Obj("Crate", "EDIT", 2), _Obj("Crate.001", "EDIT", 3)]
    b_cube = _Obj("B cube", "EDIT", 4)
    other = _Layer("A layer", scene_a, [a_cube], a_cube)
    separate = _Layer("Other edit layer", scene_b, [b_cube], b_cube)
    layer = _Layer("B layer", scene_b, crates, crates[0])
    scene_a.view_layers, scene_b.view_layers = [other], [separate, layer]
    workspace = types.SimpleNamespace(text="UV Layout: tile 1", status_text_set=lambda t: setattr(workspace, "text", t))
    windows = [types.SimpleNamespace(name="first", view_layer=other, workspace=workspace),
               types.SimpleNamespace(name="second", view_layer=layer if shown else other, workspace=workspace)]
    wm = types.SimpleNamespace(is_interface_locked=locked, windows=windows,
                               event_timer_remove=lambda timer: removed.append(timer))

    def edit_life(obj):
        own = getattr(obj, "edit_lifetime", None)
        if own is not None:
            return own
        return getattr(getattr(obj, "data", None), "edit_lifetime", None)

    def leave_edit_mode(candidate, obj, expected_lifetime=None):
        if confined:
            raise PermissionError("script confined")
        if obj not in candidate.members:
            return False
        if expected_lifetime is not None and edit_life(obj) != expected_lifetime:
            return False
        exits.append((candidate, obj))
        obj.mode = "OBJECT"
        obj.data.is_editmode = False
        return True

    def edit_mode_meshes_native(candidate, include_hidden=False, viewport=None, include_shared_data=False):
        return [obj for obj in candidate.members
                if obj.mode == "EDIT" or (include_shared_data and obj.data.is_editmode)]

    override_state = {}

    class _TempOverride:
        def __init__(self, **kw):
            self.kw = kw

        def __enter__(self):
            override_state.clear()
            override_state.update(self.kw)

        def __exit__(self, *_exc):
            override_state.clear()

    def mode_set_op(*_args, mode="OBJECT"):
        candidate = override_state["view_layer"]
        assert mode == "OBJECT"
        for obj in list(candidate.members):
            if obj.mode == "EDIT" or obj.data.is_editmode:
                stock_exits.append((candidate, obj))
                obj.mode = "OBJECT"
                obj.data.is_editmode = False
        return {"FINISHED"}

    native = types.SimpleNamespace(leave_edit_mode=leave_edit_mode,
                                   edit_mode_meshes=edit_mode_meshes_native,
                                   edit_mesh_lifetime=edit_life)
    guard = types.SimpleNamespace(confined=lambda: confined)
    patch = mock.patch.dict(sys.modules, {"_bpy": types.SimpleNamespace(_angelo_uv_inspect=native,
                                                                        _angelo_guard=guard)})
    patch.start()
    test.addCleanup(patch.stop)
    context = types.SimpleNamespace(window_manager=wm, scene=scene_a, mode="OBJECT",
                                    temp_override=lambda **kw: _TempOverride(**kw))
    bpy = types.SimpleNamespace(context=context,
                                ops=types.SimpleNamespace(object=types.SimpleNamespace(mode_set=mode_set_op)),
                                data=types.SimpleNamespace(objects=[a_cube, b_cube, *crates] if alive else []),
                                app=types.SimpleNamespace(timers=types.SimpleNamespace(
                                    register=lambda fn, **kw: timers.append((fn, kw)),
                                    is_registered=lambda fn: any(f is fn for f, _ in timers),
                                    unregister=lambda fn: timers.remove(next(t for t in timers if t[0] is fn)))))
    layer_alive = alive if layer_alive is None else layer_alive
    logger = logging.getLogger("test_native_modal_cancel")
    snap_ns = {"bpy": bpy, "LOG": logger}
    exec(compile(ast.Module(body=snap_wanted, type_ignores=[]), "uv_layout_snapshot.py", "exec"), snap_ns)
    snap_mod = types.SimpleNamespace(**{k: snap_ns[k] for k in snap_names})
    ns = {"bpy": bpy, "LOG": logger, "_draining": [], "_running": [],
          "FILE_GONE": "UV Layout ended: its scene was closed or removed",
          "uv_layout_snapshot": snap_mod,
          "live_target": types.SimpleNamespace(scene_ref=lambda scene: (lambda: scene if alive else None),
                                               view_layer_ref=lambda vl: (lambda: vl if layer_alive else None),
                                               window_ref=lambda window: (lambda: window)),
          "edit_tool_hold": types.SimpleNamespace(guarded=lambda fn, **kw: guards.append(kw) or fn)}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), "uv_layout_ui.py", "exec"), ns)
    ns.update(guards=guards, removed=removed, layer=layer, workspace=workspace, stock_exits=stock_exits,
              crates=crates, a_cube=a_cube, b_cube=b_cube, separate=separate, native=native, scene_b=scene_b)

    def run(layout, was_object, window=None, opened_sessions=None):
        layout.objects = crates
        if opened_sessions is None:
            opened_sessions = ({obj.session_uid: getattr(obj, "edit_lifetime", None) for obj in crates}
                               if was_object else {})
        return ns["_Run"](layout, "the run's timer", window or windows[1], layer, opened_sessions)
    ns["run"] = run
    ns["drain"] = lambda layout, was_object: ns["_Drain"](run(layout, was_object))
    return ns, timers, exits, wm


def _run(timers, limit=50):
    """The app timer as Blender runs it: again after each returned interval, until it returns None."""
    fn, _kw = timers[0]
    for ticks in range(1, limit + 1):
        if fn() is None:
            return ticks
    raise AssertionError("the drain never ended")


class CancelMidPack(unittest.TestCase):
    def test_a_cancel_mid_pack_puts_the_meshes_back_once_the_job_ends(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        layout = FakeLayout(packs=3)
        ns["drain"](layout, True).start()
        self.assertEqual(layout.calls, [], "nothing is touched inside cancel")
        self.assertEqual(len(timers), 1)
        self.assertTrue(timers[0][1].get("persistent"), "a file load must not drop the drain")
        self.assertEqual(ns["guards"], [{"waiting": True}], "held, and named, while the person's operation runs")
        self.assertEqual(len(ns["_draining"]), 1)
        _run(timers)
        self.assertEqual(layout.calls[0], "stop")
        self.assertTrue(layout.restored)
        self.assertEqual(exits, [(ns["layer"], obj) for obj in ns["crates"]])
        self.assertEqual(ns["_draining"], [])

    def test_it_waits_while_a_job_locks_the_interface(self):
        ns, timers, exits, wm = _drain_namespace(self, locked=True)
        layout = FakeLayout(packs=0)
        ns["drain"](layout, False).start()
        fn = timers[0][0]
        for _ in range(5):
            self.assertIsNotNone(fn())
        self.assertIsNone(layout.restored)
        wm.is_interface_locked = False
        _run(timers)
        self.assertTrue(layout.restored)
        self.assertEqual(exits, [], "a layout started in Edit Mode stays in it")

    def test_a_file_load_forgets_the_layout_and_touches_nothing(self):
        ns, timers, exits, _wm = _drain_namespace(self, alive=False)
        layout = FakeLayout()
        ns["drain"](layout, True).start()
        _run(timers)
        self.assertEqual(layout.calls, ["forget"])
        self.assertEqual(exits, [])
        self.assertEqual(ns["_draining"], [])

    def test_a_fault_fails_it_then_puts_the_meshes_back(self):
        ns, timers, _exits, _wm = _drain_namespace(self)
        layout = FakeLayout(packs=0, fault=RuntimeError("pack refused"))
        ns["drain"](layout, False).start()
        _run(timers)
        self.assertEqual([c for c in layout.calls if c != "advance"], ["stop", "fail", "abandon"])
        self.assertTrue(layout.restored)
        self.assertEqual(ns["_draining"], [])


class DisableMidDrain(unittest.TestCase):
    """The add-on disabled while a cancelled layout is still being put back (unregister ends each drain)."""

    def test_unregister_ends_every_drain(self):
        tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        unregister = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "unregister")
        line = {ast.unparse(c.func): c.lineno for c in ast.walk(unregister) if isinstance(c, ast.Call)}
        self.assertIn("drain.end_now", line)
        self.assertLess(line["drain.end_now"], line["bpy.utils.unregister_class"], "drains end before the classes go")

    def test_an_idle_drain_ends_at_once_with_its_timer(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        layout = FakeLayout(packs=0)
        drain = ns["drain"](layout, True)
        drain.start()
        self.assertTrue(drain.end_now())
        self.assertEqual(layout.calls[0], "stop")
        self.assertTrue(layout.restored)
        self.assertEqual(exits, [(ns["layer"], obj) for obj in ns["crates"]])
        self.assertEqual(timers, [], "no timer of a disabled add-on is left")
        self.assertEqual(ns["_draining"], [])

    def test_a_running_pack_keeps_its_timer_until_the_job_ends(self):
        """Ending it now would leave the meshes half laid out: the kept timer ends it once the job has."""
        ns, timers, _exits, _wm = _drain_namespace(self)
        layout = FakeLayout(packs=2)
        drain = ns["drain"](layout, False)
        drain.start()
        self.assertFalse(drain.end_now())
        self.assertIsNone(layout.restored)
        self.assertEqual(len(timers), 1)
        _run(timers)
        self.assertTrue(layout.restored)
        self.assertEqual(ns["_draining"], [])

    def test_a_gone_file_ends_at_once_touching_nothing(self):
        ns, timers, exits, _wm = _drain_namespace(self, alive=False)
        layout = FakeLayout()
        drain = ns["drain"](layout, True)
        drain.start()
        self.assertTrue(drain.end_now())
        self.assertEqual((layout.calls, exits, timers, ns["_draining"]), (["forget"], [], [], []))


class LayoutsOwnScene(unittest.TestCase):
    def test_the_layout_leaves_edit_mode_even_with_no_window_showing_its_scene(self):
        ns, timers, exits, _wm = _drain_namespace(self, shown=False)
        ns["drain"](FakeLayout(packs=1), True).start()
        _run(timers)
        self.assertEqual(exits, [(ns["layer"], obj) for obj in ns["crates"]])
        self.assertEqual(ns["a_cube"].mode, "OBJECT")

    def test_a_gone_layer_falls_back_to_the_later_layer_holding_the_layout(self):
        ns, timers, exits, _wm = _drain_namespace(self, layer_alive=False)
        ns["layer"].objects.active = None
        ns["drain"](FakeLayout(packs=0), True).start()
        _run(timers)
        # The first layer has its own edit mesh. The fallback uses membership.
        self.assertEqual(exits, [(ns["layer"], obj) for obj in ns["crates"]])
        self.assertEqual(ns["b_cube"].mode, "EDIT")
        self.assertIsNone(ns["layer"].objects.active)

    def test_the_held_layer_lost_its_meshes_and_the_fallback_has_both_sessions(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        held, fallback, other = ns["layer"], ns["separate"], ns["b_cube"]
        held.members = {other}
        held.objects.active = other
        fallback.members.update(ns["crates"])
        ns["drain"](FakeLayout(packs=0), True).start()
        _run(timers)
        self.assertEqual(exits, [(fallback, obj) for obj in ns["crates"]])
        self.assertEqual(other.mode, "EDIT")
        self.assertIs(held.objects.active, other)
        self.assertIs(fallback.objects.active, other)

    def test_no_layer_holds_the_layout_skips_mode_restore_and_logs(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        ns["layer"].members.clear()
        ns["drain"](FakeLayout(packs=0), True).start()
        with self.assertLogs("test_native_modal_cancel", level="WARNING") as logs:
            _run(timers)
        self.assertIn("no synchronized view layer", logs.output[0])
        self.assertEqual(exits, [])
        self.assertEqual(ns["b_cube"].mode, "EDIT")
        self.assertEqual(ns["_draining"], [])

    def test_a_failure_leaving_edit_mode_still_ends_the_drain(self):
        for ending in ("step", "end_now"):
            with self.subTest(ending):
                ns, timers, _exits, _wm = _drain_namespace(self)
                ns["native"].leave_edit_mode = mock.Mock(side_effect=RuntimeError("mode switch refused"))
                layout = FakeLayout(packs=0)
                drain = ns["drain"](layout, True)
                drain.start()
                with self.assertLogs("test_native_modal_cancel", level="ERROR"):
                    if ending == "step":
                        _run(timers)
                    else:
                        self.assertTrue(drain.end_now())
                self.assertTrue(layout.restored)
                self.assertEqual(ns["_draining"], [])
                if ending == "end_now":
                    self.assertEqual(timers, [], "no timer left registered")

    def test_meshes_already_out_of_edit_mode_are_left_alone(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        for crate in ns["crates"]:
            crate.mode = "OBJECT"
        ns["drain"](FakeLayout(packs=0), True).start()
        _run(timers)
        self.assertEqual(exits, [])

    def test_inherited_edit_session_not_opened_by_layout_stays_open(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        opened_crate, inherited_crate = ns["crates"]
        opened_crate.edit_lifetime = 101
        inherited_crate.edit_lifetime = 55
        layout = FakeLayout(packs=0)
        layout.objects = ns["crates"]
        run = ns["_Run"](layout, "timer", _wm.windows[1], ns["layer"],
                         {opened_crate.session_uid: 101})
        ns["_Drain"](run).start()
        _run(timers)
        self.assertEqual(exits, [(ns["layer"], opened_crate)])
        self.assertEqual(opened_crate.mode, "OBJECT")
        self.assertEqual(inherited_crate.mode, "EDIT")

    def test_replacement_edit_session_with_new_lifetime_is_never_closed(self):
        ns, timers, exits, _wm = _drain_namespace(self)
        crate_a, crate_b = ns["crates"]
        crate_a.edit_lifetime, crate_b.edit_lifetime = 201, 202
        layout = FakeLayout(packs=0)
        layout.objects = ns["crates"]
        run = ns["_Run"](layout, "timer", _wm.windows[1], ns["layer"],
                         {crate_a.session_uid: 201, crate_b.session_uid: 202})
        # Crate A left and re-entered Edit Mode during the drain -> new lifetime!
        crate_a.edit_lifetime = 999
        ns["_Drain"](run).start()
        _run(timers)
        self.assertEqual(exits, [(ns["layer"], crate_b)])
        self.assertEqual(crate_a.mode, "EDIT")
        self.assertEqual(crate_b.mode, "OBJECT")

    def test_confined_stock_fallback_exits_only_when_layer_exit_set_is_owned(self):
        ns, _timers, exits, _wm = _drain_namespace(self, confined=True)
        crate_a, crate_b = ns["crates"]
        crate_a.edit_lifetime, crate_b.edit_lifetime = 301, 302
        crate_a.data.edit_lifetime, crate_b.data.edit_lifetime = 301, 302
        err = ns["_leave_edit"]({crate_a.session_uid: 301, crate_b.session_uid: 302},
                                ns["scene_b"], lambda: ns["layer"], allow_stock=True)
        self.assertIsNone(err)
        self.assertEqual(exits, [])
        self.assertCountEqual(ns["stock_exits"], [(ns["layer"], crate_a), (ns["layer"], crate_b)])
        self.assertEqual((crate_a.mode, crate_b.mode), ("OBJECT", "OBJECT"))

    def test_confined_stock_fallback_allows_owned_linked_duplicate_in_object_mode(self):
        ns, _timers, exits, _wm = _drain_namespace(self, confined=True)
        crate_a, crate_b = ns["crates"]
        crate_a.edit_lifetime, crate_b.edit_lifetime = 311, 312
        crate_a.data.edit_lifetime, crate_b.data.edit_lifetime = 311, 312
        crate_a_dup = _Obj("Crate.dup", "OBJECT", 30, data=crate_a.data)
        ns["layer"].members.add(crate_a_dup)
        err = ns["_leave_edit"]({crate_a.session_uid: 311, crate_b.session_uid: 312},
                                ns["scene_b"], lambda: ns["layer"], allow_stock=True)
        self.assertIsNone(err)
        self.assertEqual(exits, [])
        self.assertEqual((crate_a.mode, crate_b.mode, crate_a_dup.mode), ("OBJECT", "OBJECT", "OBJECT"))

    def test_confined_stock_fallback_refuses_foreign_linked_duplicate_datablock(self):
        ns, _timers, _exits, _wm = _drain_namespace(self, confined=True)
        crate_a, crate_b = ns["crates"]
        crate_a.edit_lifetime, crate_b.edit_lifetime = 411, 412
        crate_a.data.edit_lifetime, crate_b.data.edit_lifetime = 411, 412
        ns["b_cube"].data.edit_lifetime = 777
        b_dup = _Obj("B cube.dup", "OBJECT", 40, data=ns["b_cube"].data)
        ns["layer"].members.add(b_dup)
        with self.assertLogs("test_native_modal_cancel", level="WARNING"):
            err = ns["_leave_edit"]({crate_a.session_uid: 411, crate_b.session_uid: 412},
                                    ns["scene_b"], lambda: ns["layer"], allow_stock=True)
        self.assertIsInstance(err, str)
        self.assertEqual(ns["stock_exits"], [])
        self.assertTrue(ns["b_cube"].data.is_editmode)
        self.assertEqual(ns["b_cube"].mode, "EDIT")
        self.assertEqual(crate_a.mode, "EDIT")

    def test_confined_stock_fallback_refuses_foreign_session_and_returns_error(self):
        ns, _timers, _exits, _wm = _drain_namespace(self, confined=True)
        crate_a, crate_b = ns["crates"]
        crate_a.edit_lifetime, crate_b.edit_lifetime = 401, 402
        ns["layer"].members.add(ns["b_cube"])
        with self.assertLogs("test_native_modal_cancel", level="WARNING"):
            err = ns["_leave_edit"]({crate_a.session_uid: 401, crate_b.session_uid: 402},
                                    ns["scene_b"], lambda: ns["layer"], allow_stock=True)
        self.assertIsInstance(err, str)
        self.assertEqual(ns["stock_exits"], [])
        self.assertEqual(ns["b_cube"].mode, "EDIT")
        self.assertEqual(crate_a.mode, "EDIT")


class DisableMidRun(unittest.TestCase):
    """Disabling the add-on (or Reload Scripts) frees a run still modal without ``cancel``: ``unregister`` ends it
    (UV-cancel review 2026-12-04, S1)."""

    def _running(self, packs):
        ns, timers, exits, _wm = _drain_namespace(self)
        layout = FakeLayout(packs=packs)
        ns["_running"].append(ns["run"](layout, True))
        ns["_end_running"]()
        return ns, timers, exits, layout

    def test_a_running_layout_is_stopped_and_put_back_with_its_timer_and_status_gone(self):
        ns, timers, exits, layout = self._running(packs=0)
        self.assertEqual(layout.calls[0], "stop")
        self.assertTrue(layout.restored)
        self.assertEqual(exits, [(ns["layer"], obj) for obj in ns["crates"]])
        self.assertEqual(ns["removed"], ["the run's timer"])
        self.assertIsNone(ns["workspace"].text, "no 'Esc to stop' left with nothing to stop")
        self.assertEqual((ns["_running"], ns["_draining"], timers), ([], [], []))

    def test_a_pack_still_running_at_disable_is_put_back_once_its_job_ends(self):
        ns, timers, _exits, layout = self._running(packs=2)
        self.assertIsNone(layout.restored, "never half way: the job still writes the UVs")
        self.assertEqual(len(timers), 1)
        _run(timers)
        self.assertTrue(layout.restored)
        self.assertEqual(ns["_draining"], [])

    def test_every_run_is_tracked_from_invoke_to_its_end(self):
        tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        run = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_uv_layout_run")
        method = {n.name: n for n in run.body if isinstance(n, ast.FunctionDef)}
        calls = lambda name: [ast.unparse(c.func) for c in ast.walk(method[name]) if isinstance(c, ast.Call)]
        invoke = calls("invoke")
        # Tracked before Blender holds it (r2 N2): a failure building the record leaves no handler behind.
        self.assertLess(invoke.index("_running.append"), invoke.index("context.window_manager.modal_handler_add"))
        for name in ("_end", "cancel"):
            self.assertIn("_running.remove", calls(name), name)
        unregister = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "unregister")
        line = {ast.unparse(c.func): c.lineno for c in ast.walk(unregister) if isinstance(c, ast.Call)}
        self.assertLess(line["_end_running"], line["bpy.utils.unregister_class"], "runs end before the classes go")


class Quitting(unittest.TestCase):
    """Quitting puts nothing back (UV-cancel review 2026-12-04, S3): quit.blend is written before ``cancel``, and
    operators run after the screens have exited are where crashes at exit live."""

    def _guarded_by_exiting(self, function, call):
        tree = ast.parse((ADDON / "uv_layout_ui.py").read_text(encoding="utf-8"))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function)
        guards = [n for n in ast.walk(node) if isinstance(n, ast.If) and ast.unparse(n.test) == "not _exiting"]
        return any(ast.unparse(c.func) == call for g in guards for c in ast.walk(g) if isinstance(c, ast.Call))

    def test_cancel_and_unregister_put_nothing_back_while_quitting(self):
        self.assertTrue(self._guarded_by_exiting("cancel", "_Drain(run).start"))
        self.assertTrue(self._guarded_by_exiting("unregister", "_end_running"))
        self.assertTrue(self._guarded_by_exiting("unregister", "drain.end_now"))

    def test_blender_runs_exit_pre_before_it_removes_the_window_handlers(self):
        """The order the quit rule relies on, read from the fork's own WM_exit_ex (r2 N5): an upstream merge that moves
        EXIT_PRE after the handler removal (which calls ``cancel``) fails here."""
        source = (ADDON.parents[2] / "source/blender/windowmanager/intern/wm_init_exit.cc").read_text(encoding="utf-8")
        body = source[source.index("void WM_exit_ex("):]
        self.assertLess(body.index("BKE_CB_EVT_EXIT_PRE"), body.index("WM_event_remove_handlers"))

    def test_quitting_is_known_before_cancel_runs(self):
        """``exit_pre`` runs in WM_exit_ex before quit.blend and before the window handlers are removed."""
        source = (ADDON / "uv_layout_ui.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        handler = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_exit_pre")
        self.assertEqual([ast.unparse(d) for d in handler.decorator_list], ["bpy.app.handlers.persistent"])
        self.assertIn("bpy.app.handlers.exit_pre.append(_exit_pre)", source)
        self.assertIn("bpy.app.handlers.exit_pre.remove(_exit_pre)", source)


class ForgetTouchesNothing(unittest.TestCase):
    def test_closing_the_layouts_steps_runs_no_code(self):
        """``Layout.forget`` closes ``uv_layout.steps`` after its file is gone: a generator with no ``try`` or
        ``with`` runs nothing when closed (UV-cancel review 2026-12-04, N5)."""
        tree = ast.parse((ADDON / "uv_layout.py").read_text(encoding="utf-8"))
        steps = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "steps")
        self.assertTrue(any(isinstance(n, ast.Yield) for n in ast.walk(steps)))
        self.assertEqual([n for n in ast.walk(steps) if isinstance(n, (ast.Try, ast.With))], [])


if __name__ == "__main__":
    unittest.main()
