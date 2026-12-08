# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No ``bpy.app.timers`` callback of Angelo's can return a bool (Blender re-runs it at once for False, each second for
True) or another non-number (Blender reports a type error and drops the timer).

``lambda: f() and None`` returns ``f()`` itself when it is falsy: None ends the timer, but chrome_guard,
settings_import_ui and headless_window_app busy-looped whenever theirs returned False, the last registering another
retry on every pass (orchestrator 2026-12-04).
``timer_returns.offenders`` reads every timer site of the add-on and of Angelo's other Python from the AST
(``timer_once.once`` is the one-shot form). The held-out shapes below were not among the sites the check was written
from: other operators, a direct function, a method, the wrappers that return what they wrap, a thin helper's caller,
and a chain of calls; the shapes that mean an interval or the end stay allowed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import tempfile
import textwrap
import unittest
from pathlib import Path

import timer_returns
from timer_returns import ADDON

SCRIPTS = ADDON.parents[1]

# Registrations whose callback the scan cannot follow, each reviewed: the function it is, read for what it returns.
# (``restart`` is the update_restart module passed in as a parameter: update_restart_handoff borrows it.)
REVIEWED = {("update_restart_handoff.py", "restart._poll_installer"): ("update_restart.py", "_poll_installer")}


def angelo_python():
    """The add-on (subpackages too) and Angelo's own Python outside it; never upstream Blender's."""
    paths = set(ADDON.rglob("*.py")) | set(SCRIPTS.glob("angelo/**/*.py")) | set(SCRIPTS.glob("startup/angelo*.py"))
    paths |= set(SCRIPTS.glob("modules/angelo*.py")) | set(SCRIPTS.glob("modules/angelo_*/**/*.py"))
    paths |= set(SCRIPTS.glob("modules/_console_angelo*.py"))
    return sorted(paths)


def scan(source):
    """``offenders`` of one module written from ``source``."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "held_out_timers.py"
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return timer_returns.offenders([path])


class AngeloTimers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scan = timer_returns.scan(angelo_python())

    def test_no_timer_callback_can_return_a_bool(self):
        self.assertEqual(sorted(set(self.scan.found)), [],
                         "return None to end (timer_once.once(f) for a one-shot) or the seconds until the next run")

    def test_every_callback_the_scan_cannot_follow_is_reviewed(self):
        unresolved = {(module, callback) for module, _where, callback in self.scan.unresolved}
        self.assertEqual(unresolved, set(REVIEWED), "follow it, or review it here with the function it is")
        for module_name, function in REVIEWED.values():
            module = self.scan.module(module_name)
            target = module.functions[function]
            kinds = self.scan.returns((target, timer_returns.Ctx(module, target, parent=timer_returns.Ctx(
                module, module.tree)), False))
            self.assertFalse(set(kinds) & set(timer_returns.BAD), (function, kinds))

    def test_the_scan_reads_every_registration(self):   # Count from the source text: nothing silently skipped.
        import re
        written = sum(len(re.findall(r"timers\.register\(", p.read_text(encoding="utf-8"))) for p in angelo_python())
        self.assertGreaterEqual(self.scan.registrations, written)

    def test_the_scan_sees_the_timers(self):   # Never vacuous: it reads every registration it is meant to.
        self.assertGreater(len(angelo_python()), 500)
        found = scan("""
            import bpy
            def f():
                return True
            bpy.app.timers.register(f)
        """)
        self.assertEqual(len(found), 1)

    def test_the_one_shot_helper_ends_whatever_the_function_returns(self):
        import sys
        sys.path.insert(0, str(ADDON.parent))
        from angelo_agent import timer_once
        calls = []
        for value in (False, 0, True, "", 0.5):
            run = timer_once.once(lambda value=value: calls.append(value) or value)
            self.assertIsNone(run())
        self.assertEqual(calls, [False, 0, True, "", 0.5])
        self.assertIsNone(timer_once.once(lambda a, b=0: a + b, 1, b=2)())
        seen = []   # Review r7: ``function`` is positional-only, so a keyword of that name is forwarded.
        self.assertIsNone(timer_once.once(lambda function: seen.append(function), function=3)())
        self.assertEqual(seen, [3])


class HeldOutShapes(unittest.TestCase):
    """Shapes that can return a bool: each is found, with where and why."""

    def assert_found(self, source, why, where=None):
        found = scan(source)
        self.assertEqual(len(found), 1, found)
        self.assertIn(why, found[0][3])
        if where is not None:
            self.assertIn(where, found[0][1])

    def test_or_and_not_and_comparisons_in_a_lambda(self):
        self.assert_found("""
            import bpy
            def busy():
                return len(queue) > 0
            bpy.app.timers.register(lambda: busy() or None, first_interval=1.0)
        """, "'busy() or None'")
        self.assert_found("""
            import bpy
            bpy.app.timers.register(lambda: external.tick() and None)
        """, "falsy value")
        self.assert_found("""
            import bpy
            bpy.app.timers.register(lambda: not ready())
        """, "'not'")
        self.assert_found("""
            import bpy
            bpy.app.timers.register(lambda: len(queue) > 0)
        """, "comparison")

    def test_a_function_registered_by_name(self):
        self.assert_found("""
            import bpy
            def poll():
                if pending():
                    return 0.5
                return False
            bpy.app.timers.register(poll)
        """, "returns False")

    def test_a_method_on_self(self):
        self.assert_found("""
            import bpy
            class Ticker:
                def start(self):
                    bpy.app.timers.register(self.step)
                def step(self):
                    return self.busy and 0.1
        """, "'and'")

    def test_through_the_wrappers_that_return_what_they_wrap(self):
        self.assert_found("""
            import bpy
            from . import edit_tool_hold
            bpy.app.timers.register(edit_tool_hold.guarded(lambda: run() and None))
        """, "'and'")
        self.assert_found("""
            import bpy
            from . import live_windows
            def step(window):
                return window is None
            bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, 7, step))
        """, "comparison")
        self.assert_found("""
            import bpy, functools
            def check(limit):
                return limit > 1
            bpy.app.timers.register(functools.partial(check, 2))
        """, "comparison")

    def test_a_thin_helpers_caller(self):
        self.assert_found("""
            import bpy
            def later(function):
                bpy.app.timers.register(function, first_interval=0.1)
            def press():
                later(lambda: apply() and None)
        """, "'and'", where="via later")

    def test_a_chain_of_calls(self):
        self.assert_found("""
            import bpy
            def inner():
                return True
            def outer():
                return inner()
            bpy.app.timers.register(lambda: outer())
        """, "through outer")

    def test_a_keyword_registration(self):   # Review r1 MUST 1: register(function=...) is the same registration.
        self.assert_found("""
            import bpy
            bpy.app.timers.register(function=lambda: False, first_interval=0.5)
        """, "returns False")
        self.assert_found("""
            import bpy
            register = bpy.app.timers.register
            def poll():
                return pending() == 0
            register(first_interval=0.1, function=poll)
        """, "comparison")

    def test_a_positional_only_parameter_takes_no_keyword(self):   # Review r8 SHOULD 2.
        self.assert_found("""
            import bpy
            def later(callback, /, **kwargs):
                bpy.app.timers.register(callback)
            later(lambda: False, callback=lambda: None)
        """, "returns False")
        self.assert_found("""
            import bpy
            def poll():
                return False
            def later(**options):
                bpy.app.timers.register(poll)
            later(poll=lambda: None)
        """, "returns False")   # Review r9: a keyword captured by ``**options`` binds no name of the helper.

    def test_common_bindings(self):   # Review r1 MUST 2: bool(), a local name, a guarded attribute, a forwarder.
        self.assert_found("""
            import bpy
            bpy.app.timers.register(lambda: bool(ready()))
        """, "bool() gives a bool")
        self.assert_found("""
            import bpy
            def poll():
                result = False
                if pending():
                    result = 0.25
                return result
            bpy.app.timers.register(poll)
        """, "result = returns False")
        self.assert_found("""
            import bpy
            from . import edit_tool_hold
            class Slices:
                def start(self):
                    self.guarded_tick = edit_tool_hold.guarded(self.tick)
                    bpy.app.timers.register(self.guarded_tick, first_interval=0.1)
                def tick(self):
                    return self.left > 0
        """, "comparison")
        self.assert_found("""
            import bpy
            class Wheel:
                def __init__(self):
                    self.timer = self.animate
                def animate(self):
                    return self.pending and 0.1
            def invoke():
                session = Wheel()
                bpy.app.timers.register(session.timer, first_interval=0.0)
        """, "'and'")
        self.assert_found("""
            import bpy
            class Host:
                def after(self, seconds, function):
                    def run():
                        if closed():
                            return None
                        return function()
                    bpy.app.timers.register(run, first_interval=seconds)
            def press(host):
                host.after(0.05, lambda: False)
        """, "returns False", where="via after")

    def test_a_wrapper_applied_to_its_actual_arguments(self):   # Review r1 MUST 3: the guard's own retry value.
        self.assert_found("""
            import bpy
            from . import edit_tool_hold
            bpy.app.timers.register(edit_tool_hold.guarded(lambda: None, retry=False))
        """, "retry")

    def test_another_value_drops_the_timer(self):   # Review r1 SHOULD 2: a tuple is a type error in Blender.
        self.assert_found("""
            import bpy
            def later(seconds, function):
                bpy.app.timers.register(function, first_interval=seconds)
            def copy(card):
                later(2.0, lambda: (setattr(card, "copied", False), redraw()))
        """, "another value")


class AllowedShapes(unittest.TestCase):
    """An interval, the end, or a value only known at run time: allowed."""

    def test_intervals_and_the_end(self):
        self.assertEqual(scan("""
            import bpy
            from . import timer_once
            INTERVAL = 0.25
            def poll():
                if pending():
                    return INTERVAL
                return None
            def again():
                return 0.5 if busy() else None
            def done():
                work()
            class Ticker:
                def start(self):
                    bpy.app.timers.register(self.step)
                def step(self):
                    return self.interval
            bpy.app.timers.register(poll)
            bpy.app.timers.register(again)
            bpy.app.timers.register(done, first_interval=1.0)
            bpy.app.timers.register(lambda: None)
            bpy.app.timers.register(timer_once.once(work, 1))
            bpy.app.timers.register(lambda: external.unknown())
        """), [])

    def test_values_and_wrappers_read_for_what_they_return(self):   # Review r1 MUST 3: no blanket shape rules.
        self.assertEqual(scan("""
            import bpy
            from . import timer_once, edit_tool_hold
            bpy.app.timers.register(lambda: (0.25 if ready() else None) or 0.5)
            bpy.app.timers.register(timer_once.once(work, step=lambda: False))
            bpy.app.timers.register(edit_tool_hold.guarded(lambda: None, retry=0.2))
            bpy.app.timers.register(lambda: external.tick() or 0.5)
        """), [])

    def test_a_forwarding_cycle_ends(self):   # Review r1 SHOULD 1: a helper that forwards to itself.
        self.assertEqual(scan("""
            import bpy
            def later(function, again):
                if again:
                    return later(function, False)
                bpy.app.timers.register(function, first_interval=0.1)
            def ping(a, b):
                pong(b, a)
            def pong(a, b):
                if a:
                    ping(a, b)
                    return
                bpy.app.timers.register(b)
            later(lambda: None, True)
            ping(None, lambda: 0.5)
        """), [])

    def test_a_default_that_calls_the_function_it_decides_ends(self):   # Review r4 SHOULD (r2's shape).
        """A second ``tick`` whose default calls ``tick()`` and whose branch tests it against None: Python evaluates the
        default with the first definition, the scan resolves it to the second, and deciding the branch reads the
        default again. The scan ends at its depth bound (once with the redefinition, once nested in a factory)."""
        for source in ("""
            import bpy
            def tick():
                return 0.5
            def tick(value=tick()):
                if value is None:
                    return None
                return value
            bpy.app.timers.register(lambda: tick())   # A call: the scan binds the default and revisits it.
        """, """
            import bpy
            def tick(value=None):
                if value is not None:
                    return tick(tick())
                return 0.5
            def make(value=tick()):
                if value is None:
                    return tick
                return lambda: tick(value)
            bpy.app.timers.register(make())
        """):
            self.assertIsInstance(scan(source), list)

    def test_an_instance_method_alias_resolves_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "held_out_alias.py"
            path.write_text(textwrap.dedent("""
                import bpy
                class Wheel:
                    def __init__(self):
                        self.timer = self.animate
                    def animate(self):
                        if done():
                            return None
                        if appearing():
                            return 0.016
                        return 0.125
                def invoke():
                    session = Wheel()
                    bpy.app.timers.register(session.timer, first_interval=0.0)
            """), encoding="utf-8")
            result = timer_returns.scan([path])
        self.assertEqual(result.found, [])
        self.assertEqual(result.unresolved, [])

    def test_an_instance_alias_that_shadows_a_method_is_checked_too(self):
        """Review ag1-0322 S3: ``timer()`` returns None, but ``self.timer = self.animate`` replaces it on the
        instance, and ``animate()`` returns True. The scan checks both candidates, never the method alone."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "held_out_shadow.py"
            path.write_text(textwrap.dedent("""
                import bpy
                class Wheel:
                    def __init__(self):
                        self.timer = self.animate
                    def timer(self):
                        return None
                    def animate(self):
                        return True
                def invoke():
                    session = Wheel()
                    bpy.app.timers.register(session.timer)
            """), encoding="utf-8")
            result = timer_returns.scan([path])
        self.assertEqual(len(result.found), 1, result.found)
        self.assertIn("True", result.found[0][3])

    def test_a_bool_returned_where_no_timer_reads_it(self):
        """Nested functions and lambdas inside a callback return to their own callers, not to the timer."""
        self.assertEqual(scan("""
            import bpy
            def poll():
                def ready():
                    return True
                items = sorted(rows, key=lambda row: row.done is False)
                return None
            bpy.app.timers.register(poll)
        """), [])


if __name__ == "__main__":
    unittest.main()
