# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lazy post-first-frame feature registration in ``angelo_agent.__init__``.

Verifies:
- GUI registration with ``bpy.app.timers`` keeps startup-critical modules eager while deferring
  heavy feature modules into chunked post-first-frame timer stages.
- Stepping the timer registers every deferred stage cleanly and returns ``None`` once complete.
- ``unregister()`` before all deferred stages run cancels the timer and unregisters only stages
  that actually registered.
- ``ensure_deferred_registered()`` flushes remaining stages synchronously and idempotently.
- ``ANGELO_EAGER_REGISTER=1`` and background mode preserve synchronous registration.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).
import platform_env

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from test_native_own_addon_register import OwnAddonTests, Recorder  # noqa: E402


class FakeTimers:
    def __init__(self):
        self.callbacks = []

    def register(self, fn, first_interval=0.0, persistent=False):
        self.callbacks.append((fn, first_interval, persistent))

    def is_registered(self, fn):
        return any(cb is fn for cb, _, _ in self.callbacks)

    def unregister(self, fn):
        self.callbacks = [item for item in self.callbacks if item[0] is not fn]


class LazyRegistrationTests(unittest.TestCase):
    def _env(self, *, background=False, environ=None, with_handlers=True):
        calls = []
        timers = FakeTimers()
        handlers = SimpleNamespace(load_post=[], persistent=lambda fn: fn) if with_handlers else None
        app = SimpleNamespace(background=background, timers=timers)
        if handlers is not None:
            app.handlers = handlers
        fake = SimpleNamespace(
            app=app,
            utils=SimpleNamespace(user_resource=lambda kind: "/config"),
        )
        stubs = {name: Recorder(calls, name) for name in OwnAddonTests.MODULES}
        stubs["product_env"].deprecated_in_use = lambda: []
        return calls, timers, fake, stubs, environ or {}

    def _run_with_stubs(self, fake, stubs, environ, body, *, argv=None):
        argv_patch = patch.object(sys, "argv", ["angelo"] if argv is None else list(argv))
        with argv_patch, \
                patch.dict(sys.modules, {"bpy": fake, "_console_angelo": None, "_console_angelo_genai": None,
                                         **{"angelo_agent." + name: stub for name, stub in stubs.items()}}), \
                platform_env.cleared(environ):
            missing = object()
            before = {name: getattr(angelo_agent, name, missing) for name in stubs}
            for name, stub in stubs.items():
                setattr(angelo_agent, name, stub)
            try:
                return body()
            finally:
                for name, value in before.items():
                    if value is missing:
                        delattr(angelo_agent, name)
                    else:
                        setattr(angelo_agent, name, value)

    def test_gui_register_defers_feature_stages_and_completes_via_timer(self):
        calls, timers, fake, stubs, environ = self._env(background=False)

        def body():
            angelo_agent.register()
            eager_calls = list(calls)
            # Startup-critical chrome, RNA properties, render_drivers.watch(), load_post, & security guards ran eagerly.
            for expected in ("ui.register", "script_confinement_blender.install_app",
                             "ui.start_native_checks", "wrapped_ops.registry",
                             "job_ui.register", "render_region.register",
                             "export_baked.register", "web_shader_ui.register", "game_physics_ui.register",
                             "library_ui.register", "preview_preparing.register"):
                self.assertIn(expected, eager_calls)
            # Heavy deferred features have NOT registered during startup register().
            for deferred in ("app_notices.register", "about_card.register", "face_rig_ui.register",
                             "decal_ui.register", "bake_maps_card.register", "engine_link_ui.register"):
                self.assertNotIn(deferred, eager_calls)
            self.assertEqual(len(timers.callbacks), 1)
            self.assertEqual(len(fake.app.handlers.load_post), 1)
            fn, first_interval, persistent = timers.callbacks[0]
            self.assertEqual(first_interval, 0.0)
            self.assertTrue(persistent)

            # Step through all 4 deferred stages.
            returns = []
            for _ in range(4):
                returns.append(fn())
            self.assertEqual(returns[:3], [angelo_agent._DEFERRED_INTERVAL_S] * 3)
            self.assertIsNone(returns[3])
            self.assertEqual(fake.app.handlers.load_post, [], "load_post flush handler must remove itself once done")
            for deferred in ("app_notices.register", "about_card.register", "face_rig_ui.register",
                             "decal_ui.register", "bake_maps_card.register", "engine_link_ui.register",
                             "rules_ui.register"):
                self.assertIn(deferred, calls)

            del calls[:]
            angelo_agent.unregister()
            for deferred_unreg in ("rules_ui.unregister", "bake_maps_card.unregister",
                                   "decal_ui.unregister", "app_notices.unregister",
                                   "game_physics_ui.unregister", "web_shader_ui.unregister",
                                   "export_baked.unregister", "render_region.unregister",
                                   "job_ui.unregister", "ui.unregister"):
                self.assertIn(deferred_unreg, calls)

        self._run_with_stubs(fake, stubs, environ, body)

    def test_load_post_flushes_deferred_stages_synchronously(self):
        calls, timers, fake, stubs, environ = self._env(background=False)

        def body():
            angelo_agent.register()
            self.assertEqual(len(fake.app.handlers.load_post), 1)
            handler = fake.app.handlers.load_post[0]
            step = timers.callbacks[0][0]
            handler(None)
            self.assertIn("rules_ui.register", calls)   # Every stage, synchronously, during the load's dispatch.
            # Neither the handler nor the deferral's timer is removed during the dispatch (Blender would skip the next
            # handler); the timer's next tick finds every stage done and retires both (AUD-W4-08 reviews r1-r3).
            self.assertEqual(fake.app.handlers.load_post, [handler])
            self.assertEqual([cb for cb, _, _ in timers.callbacks], [step])
            self.assertIsNone(step())
            self.assertEqual(fake.app.handlers.load_post, [])
            angelo_agent.unregister()

        self._run_with_stubs(fake, stubs, environ, body)

    def test_disable_between_load_post_and_the_timer_tick_leaves_only_the_fresh_pair(self):
        """A disable after the load's flush and before the timer's tick removes the surviving handler and timer; the
        re-enable installs one new pair, which defers and completes as on a first start (AUD-W4-08 review r3)."""
        calls, timers, fake, stubs, environ = self._env(background=False)

        def body():
            angelo_agent.register()
            fake.app.handlers.load_post[0](None)
            angelo_agent.unregister()
            self.assertEqual(timers.callbacks, [])
            self.assertEqual(fake.app.handlers.load_post, [])
            del calls[:]
            angelo_agent.register()
            self.assertNotIn("rules_ui.register", calls)   # Deferred again, not left as done by the earlier flush.
            self.assertEqual(len(timers.callbacks), 1)
            self.assertEqual(len(fake.app.handlers.load_post), 1)
            step = timers.callbacks[0][0]
            returns = [step() for _ in range(4)]
            self.assertIsNone(returns[-1])
            self.assertEqual(calls.count("rules_ui.register"), 1)
            self.assertEqual(fake.app.handlers.load_post, [])
            angelo_agent.unregister()

        self._run_with_stubs(fake, stubs, environ, body)

    def test_cli_blend_or_python_argv_registers_synchronously(self):
        for argv in (["angelo", "/tmp/scene.blend"], ["angelo", "-P", "script.py"],
                     ["angelo", "--python", "script.py"], ["angelo", "--python-expr=print(1)"]):
            calls, timers, fake, stubs, environ = self._env(background=False)

            def body():
                angelo_agent.register()
                self.assertEqual(timers.callbacks, [], f"expected eager register for argv={argv}")
                self.assertEqual(fake.app.handlers.load_post, [])
                self.assertIn("app_notices.register", calls)
                self.assertIn("rules_ui.register", calls)
                angelo_agent.unregister()

            self._run_with_stubs(fake, stubs, environ, body, argv=argv)

    def test_partial_deferred_failure_continues_and_unwinds_only_succeeded_modules(self):
        calls, timers, fake, stubs, environ = self._env(background=False)

        def failing_register():
            calls.append("about_card.register_failed")
            raise RuntimeError("boom")

        def forbidden_unregister():
            calls.append("about_card.unregister_should_not_run")
            raise AssertionError("unregister must not run for a module whose register() raised")

        stubs["about_card"].register = failing_register
        stubs["about_card"].unregister = forbidden_unregister

        def body():
            angelo_agent.register()
            fn = timers.callbacks[0][0]
            # Step all 4 stages; stage 1 fails on about_card but must continue to later items and stages.
            for _ in range(4):
                fn()
            self.assertIn("app_notices.register", calls)
            self.assertIn("about_card.register_failed", calls)
            self.assertIn("settings_import_ui.register", calls)
            self.assertIn("rules_ui.register", calls)

            del calls[:]
            angelo_agent.unregister()
            self.assertIn("app_notices.unregister", calls)
            self.assertIn("settings_import_ui.unregister", calls)
            self.assertIn("rules_ui.unregister", calls)
            self.assertNotIn("about_card.unregister_should_not_run", calls)

        self._run_with_stubs(fake, stubs, environ, body)

    def test_unregister_mid_deferral_cancels_timer_and_unregisters_only_loaded_stages(self):
        calls, timers, fake, stubs, environ = self._env(background=False)

        def body():
            angelo_agent.register()
            fn = timers.callbacks[0][0]
            # Complete only stage 1 (notices & services).
            self.assertIsNotNone(fn())
            self.assertIn("app_notices.register", calls)
            self.assertNotIn("face_rig_ui.register", calls)

            del calls[:]
            angelo_agent.unregister()
            self.assertEqual(timers.callbacks, [], "pending deferred timer must be unregistered")
            self.assertIn("app_notices.unregister", calls)
            self.assertIn("ui.unregister", calls)
            self.assertNotIn("face_rig_ui.unregister", calls)
            self.assertNotIn("bake_maps_card.unregister", calls)
            self.assertNotIn("rules_ui.unregister", calls)

        self._run_with_stubs(fake, stubs, environ, body)

    def test_ensure_deferred_registered_flushes_remaining_stages_synchronously(self):
        calls, timers, fake, stubs, environ = self._env(background=False)

        def body():
            angelo_agent.register()
            self.assertEqual(len(timers.callbacks), 1)
            done = angelo_agent.ensure_deferred_registered()
            self.assertEqual(done, 4)
            self.assertEqual(timers.callbacks, [])
            self.assertIn("rules_ui.register", calls)
            # Idempotent second call does nothing.
            before_count = len(calls)
            self.assertEqual(angelo_agent.ensure_deferred_registered(), 4)
            self.assertEqual(len(calls), before_count)
            angelo_agent.unregister()

        self._run_with_stubs(fake, stubs, environ, body)

    def test_eager_env_override_registers_synchronously(self):
        calls, timers, fake, stubs, environ = self._env(background=False, environ={"ANGELO_EAGER_REGISTER": "1"})

        def body():
            angelo_agent.register()
            self.assertEqual(timers.callbacks, [])
            self.assertIn("app_notices.register", calls)
            self.assertIn("rules_ui.register", calls)
            angelo_agent.unregister()

        self._run_with_stubs(fake, stubs, environ, body)

    def test_deferred_unregister_runs_only_guard_work_items_and_confines_confined_items(self):
        import angelo_agent.guard_work as guard_work
        import angelo_agent.script_confinement as script_confinement

        calls, _timers, fake, stubs, environ = self._env(background=False)
        planted_raw_calls, bad_dunder_calls, confined_trace = [], [], []

        class BadEntry:
            def __len__(self):
                bad_dunder_calls.append("non_tuple_len")
                return 2

            def __iter__(self):
                bad_dunder_calls.append("non_tuple_iter")
                return iter(("bad", lambda: planted_raw_calls.append("iter")))

        class EvilTuple(tuple):
            def __len__(self):
                bad_dunder_calls.append("sub_len")
                return 2

            def __iter__(self):
                bad_dunder_calls.append("sub_iter")
                return super().__iter__()

        def record_defer(fn):
            def wrapped(*args, **kwargs):
                confined_trace.append("deferred")
                return fn(*args, **kwargs)
            return wrapped

        def body():
            angelo_agent.register()
            angelo_agent.ensure_deferred_registered()
            self.assertTrue(angelo_agent._deferred_registered)
            self.assertTrue(
                all(type(item) is guard_work.WorkItem for _name, item in angelo_agent._deferred_registered),
                "deferred unregister callbacks are wrapped as guard_work.WorkItem",
            )
            with patch.object(script_confinement, "confined", return_value=True):
                confined_item = guard_work.work(lambda: confined_trace.append("ran"))
            self.assertTrue(confined_item.made_confined)
            angelo_agent._deferred_registered.extend([
                ("planted_raw", lambda: planted_raw_calls.append("raw")),
                BadEntry(),
                EvilTuple(("planted_sub", lambda: planted_raw_calls.append("sub"))),
                ("too_short",),
                ("planted_confined", confined_item),
            ])
            del calls[:]
            with patch.object(script_confinement, "defer", side_effect=record_defer):
                angelo_agent.unregister()
            self.assertEqual(planted_raw_calls, [], "raw callables planted in _deferred_registered must never run")
            self.assertEqual(bad_dunder_calls, [], "non-tuple and tuple-subclass entries must be skipped untouched")
            self.assertEqual(confined_trace, ["deferred", "ran"], "confined WorkItems must unwind confined")
            self.assertEqual(angelo_agent._deferred_registered, [])
            for expected in ("rules_ui.unregister", "app_notices.unregister", "ui.unregister"):
                self.assertIn(expected, calls)

        self._run_with_stubs(fake, stubs, environ, body)


if __name__ == "__main__":
    unittest.main()
