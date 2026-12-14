# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Work one thread hands another runs only as ``guard_work`` items (doc/angelo/script_confinement.rst; coordinator,
2026-11-15: one class rule for every Angelo pool and cross-thread consumer, with an inventory that fails on a new
one).

A thread that already runs cannot tell who put a callable on its queue: a builtin a confined script put there would
run unconfined. So:

* **Pools**: no Angelo module keeps a ``ThreadPoolExecutor`` or ``ProcessPoolExecutor`` beyond the call that made it
  (only a ``with`` block or a local the function shuts down); a long-lived pool is ``guard_work.Pool``.
* **Consumers**: every place Angelo's code calls something it took off shared state (``.pop``, ``.get``,
  ``.popleft``, ``.get_nowait``) is either ``guard_work.run`` or classified here with why it is safe: a table built
  in the call, or a module-level registry whose entries the confinement's sweep puts back after every script.
  A new one fails until it is either.
* ``guard_work`` itself: a ``WorkItem`` made while confined runs confined, one made outside runs as it is, and
  anything else is refused; the pool's workers take only ``WorkItem``s with real ``Future``s.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import concurrent.futures
import unittest
from pathlib import Path
from unittest import mock

import host_waits  # Waits on the work's own signal, capped only against a hang.
import machine_clock  # Upper time bounds relative to this machine.

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
GETS = {"get", "get_nowait", "pop", "popleft"}
EXECUTORS = {"ThreadPoolExecutor", "ProcessPoolExecutor"}

LOCAL_TABLE = "a table built inside the call: no script reaches it"
REGISTRY = "a module-level registry: the sweep puts back its entries after every script (script_confinement_sweep)"
# file:function:name -> why calling what it took is safe.
CLASSIFIED = {
    "chat_goal.py:act:handler": LOCAL_TABLE,
    "render_region_card.py:_run:operator": LOCAL_TABLE,
    # The motion workers' request loop runs in their own process (Angelo's private runtime), never in Blender.
    "motion_worker/kimodo_worker.py:main:handler": LOCAL_TABLE,
    "motion_worker/motionbricks_worker.py:main:handler": LOCAL_TABLE,
    "job_settings.py:_restore_extras:restorer": REGISTRY,
    "learn_routes.py:hand:build": REGISTRY,
    "view_compare.py:tile:turn": REGISTRY,
    "plus_glyphs.py:draw_tile:drawing": REGISTRY,   # DRAWINGS: the + menu's tile glyphs, a dict of its own functions.
    "ui_text.py:_gettext:function": REGISTRY,
    "engine_link.py:_notify:hook": REGISTRY,
    "worker_chat_lifecycle.py:send_op:late": REGISTRY,
    "worker_journal_owner.py:worker_ended:ended": REGISTRY,
    "script_confinement.py:agent_modal:check": "the confinement's own read-only table (a MappingProxy of the "
                                               "hook's closures, used only by the Python stand-in)",
    "script_confinement.py:confined:check": "the confinement's own read-only table (a MappingProxy of the hook's "
                                            "closures, used only by the Python stand-in)",
    "grant_guard.py:wrap:invoke": "an operator class's own method, read once when the class is decorated",
    "grant_guard.py:grant:invoke": "an operator class's own method, read once when the class is decorated",
    "composer_input.py:_rows:rewrap": "the composer's wrap function its draw stores, called on the main thread while "
                                      "no script runs (residual: an Angelo object's own state, "
                                      "doc/angelo/script_confinement.rst)",
    "ui_kit_field.py:__setattr__:callback": "a WatchedField's own on_text callback its sheet gave it, called on the "
                                            "main thread while no script runs (residual: an Angelo object's own "
                                            "state, doc/angelo/script_confinement.rst)",
    "session_lease.py:owns:current": ("a weak reference the lease keeps in its own module registry (_owners), "
                                      "dereferenced in the same call (it returns the writer, running no code); "
                                      "the registry is journaled, so what a script plants there goes back at its "
                                      "end (residual: an Angelo object's own state)"),
    "live_target.py:__get__:ref": "a weak reference Angelo stores on its own object, called on the main thread "
                                  "(residual: an Angelo object's own state)",
    "marble_draw.py:replay:painter": "a painter the draw itself built from its own table, in the same call",
    # Calls of a taken value with no name between (``x.get(...)(...)``), seen since the re-review of d67b4e25575:
    "script_rename_watch.py:__exit__:<pop>": "restore callables its own __enter__ pushed onto its own list, popped by "
                                              "its own __exit__ on the same thread (residual: an Angelo object's own "
                                              "state)",
    "studio_agent.py:execute:<get>": "the started callback of the binding Angelo's own studio built for this call",
    "view_depth.py:_encoded:<get>": "the encoder in the plan its own caller built for this one picture",
    "worker_values.py:decode_error:<get>": REGISTRY,
    "external_direct_delivery.py:_evict_key:on_evict": "eviction callback placed by external_direct_delivery itself on its private _direct_calls record (no script reaches it)",
    "external_direct_delivery.py:_trim_direct_cache:cb": "eviction callback placed by external_direct_delivery itself on its private _direct_calls record (no script reaches it)",
    "external_direct_delivery.py:_prepare_delivery_response:annotate": "recovery annotator placed by external_direct_dispatch itself on its private _direct_calls record (no script reaches it)",
    "external_direct_delivery.py:_run_record_cleanup:cleanup": "cleanup callback placed by external_direct_dispatch itself on its private _direct_calls record (no script reaches it)",
    "external_service.py:_finish:on_delivered": "delivery callback placed by external_direct_delivery itself on its private work.response dict (no script reaches it)",
}


def _direct_calls_of_taken(tree):
    """``[(function name, called name, line)]``: a name bound from ``x.get(...)``/``.pop``/``.popleft``/
    ``.get_nowait`` (directly or by unpacking) and then called."""
    found = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        taken = set()
        for node in ast.walk(function):
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute) and node.value.func.attr in GETS):
                for target in node.targets:   # Only the names it binds (not ``int`` in ``d[int(k)] = q.get()``).
                    taken |= {name.id for name in ast.walk(target)
                              if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store)}
            if (isinstance(node, (ast.For, ast.AsyncFor)) and isinstance(node.iter, ast.Call)
                    and getattr(node.iter.func, "id", None) == "iter" and node.iter.args
                    and isinstance(node.iter.args[0], ast.Attribute) and node.iter.args[0].attr in GETS):
                taken |= {name.id for name in ast.walk(node.target)   # iter(q.get, x)
                          if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store)}
        for node in ast.walk(function):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in taken:
                found.append((function.name, node.func.id, node.lineno))
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Call)   # q.get()(...): no name between.
                  and isinstance(node.func.func, ast.Attribute) and node.func.func.attr in GETS):
                found.append((function.name, "<%s>" % node.func.func.attr, node.lineno))
    return found


def _long_lived_executors(tree):
    """Executors made anywhere but a ``with`` item or a plain local name."""
    scoped = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            scoped |= {id(item.context_expr) for item in node.items}
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Assign) and all(isinstance(t, ast.Name) for t in inner.targets):
                    scoped.add(id(inner.value))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            if name in EXECUTORS and id(node) not in scoped:
                found.append(node.lineno)
    return found


class ScanTests(unittest.TestCase):
    def test_the_scan_sees_every_shape_of_a_taken_call(self):
        """Re-review of d67b4e25575, SHOULD-5: ``self._jobs.get()(self.bus)`` and ``for f in iter(q.get, None): f()``
        passed the scan."""
        source = ("def a(q):\n    q.get()(1)\n"
                  "def b(q):\n    for f in iter(q.get, None):\n        f()\n"
                  "def c(q):\n    f = q.get()\n    f()\n")
        found = sorted((function, name) for function, name, _line in _direct_calls_of_taken(ast.parse(source)))
        self.assertEqual(found, [("a", "<get>"), ("b", "f"), ("c", "f")])
        bound_only = "def d(q, uses, obj):\n    uses[int(obj.session_uid)] = q.get()\n    return int(obj.x)\n"
        self.assertEqual(_direct_calls_of_taken(ast.parse(bound_only)), [], "a name read in the target is not bound")


class InventoryTests(unittest.TestCase):
    def test_no_long_lived_executor_outside_guard_work(self):
        for path in sorted(ADDON.rglob("*.py")):
            if path.name == "guard_work.py":
                continue
            with self.subTest(module=path.name):
                self.assertEqual(_long_lived_executors(ast.parse(path.read_text(encoding="utf-8"))), [],
                                 "keep it in a with block or a local, or use guard_work.Pool")

    def test_every_consumer_of_taken_callables_is_guarded_or_classified(self):
        seen = set()
        for path in sorted(ADDON.rglob("*.py")):
            for function, name, line in _direct_calls_of_taken(ast.parse(path.read_text(encoding="utf-8"))):
                key = "%s:%s:%s" % (path.relative_to(ADDON).as_posix(), function, name)
                seen.add(key)
                with self.subTest(site=key, line=line):
                    self.assertIn(key, CLASSIFIED, "call it through guard_work.run, or classify it here with why")
        for key in CLASSIFIED:
            with self.subTest(stale=key):
                self.assertIn(key, seen, "no longer a site: remove it")

    def test_the_converted_consumers_use_guard_work(self):
        for name, needles in {"library_host.py": ["class DaemonPool(guard_work.Pool)"],
                              "job_bake_maps.py": ["guard_work.Pool(bake_maps_write.WORKERS"],
                              "worker_dispatch.py": ["guard_work.run(call)", "guard_work.run(action)",
                                                     "guard_work.run(on_error, error)",
                                                     "main_calls.append(guard_work.work(call))"],
                              "controller.py": ["guard_work.work(callback)", "guard_work.run(callback, result)"],
                              "desktop_linux.py": ["item = guard_work.work(work)", "run_work(item, self.bus)",
                                                   "run_work = guard_work.run"]}.items():
            text = (ADDON / name).read_text(encoding="utf-8")
            for needle in needles:
                with self.subTest(module=name, needle=needle):
                    self.assertIn(needle, text)


class WorkTests(unittest.TestCase):
    def test_items_run_as_made_and_nothing_else_runs(self):
        from angelo_agent import guard_work
        item = guard_work.work(lambda a, b=0: a + b, 2, b=3)
        self.assertFalse(item.made_confined)
        self.assertEqual(guard_work.run(item), 5)
        self.assertEqual(guard_work.run(guard_work.work(lambda a, b: a * b, 4), 5), 20)
        with self.assertRaises(PermissionError):
            guard_work.run(lambda: 1)

    def test_the_pool_runs_items_and_drops_anything_else(self):
        from angelo_agent import guard_work
        pool = guard_work.Pool(2, "test-guard-work")
        try:
            self.assertEqual(pool.submit(pow, 2, 10).result(timeout=host_waits.CAP_S), 1024)
            ran = []
            pool._jobs.put((concurrent.futures.Future(), lambda: ran.append(1)))   # Not a WorkItem: dropped.
            pool._jobs.put(("not a future", guard_work.work(ran.append, 2)))       # Not a Future: dropped.
            self.assertEqual(pool.submit(ran.append, 3).result(timeout=host_waits.CAP_S), None)
            self.assertEqual(ran, [3])
        finally:
            pool.shutdown(wait=False)
            for thread in pool._threads:
                thread.join(host_waits.CAP_S)
            self.assertFalse(any(thread.is_alive() for thread in pool._threads))


def _own_nodes(scope):
    """The nodes of one scope, not those of the functions defined inside it."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))


class ExitTests(unittest.TestCase):
    """No Angelo thread holds the interpreter at exit (2026-12-02: a quit during a bake whose writer pool was still
    open waited forever for its idle non-daemon workers, _Py_Finalize -> wait_for_thread_shutdown, Mac 1)."""

    def test_pool_threads_are_daemon_and_a_joined_pool_ends_at_exit(self):
        import threading
        from angelo_agent import guard_work
        pool = guard_work.Pool(3, "test-exit-idle", join_at_exit=True)
        self.assertTrue(all(thread.daemon for thread in pool._threads))
        self.assertIn(pool, list(guard_work._JOINED_AT_EXIT))
        window = machine_clock.start(self)
        guard_work.close_at_exit(host_waits.CAP_S)   # Idle workers end on their markers: it returns at once.
        window.assert_within(2, "idle workers end at once")
        self.assertFalse(any(thread.is_alive() for thread in pool._threads))
        self.assertNotIn(pool, list(guard_work._JOINED_AT_EXIT))
        with self.assertRaises(RuntimeError):
            pool.submit(pow, 2, 2)
        self.assertEqual(guard_work.EXIT_HOOK, "threading" if hasattr(threading, "_register_atexit") else "atexit")

    def _busy_pool(self, name):
        """A one-worker join_at_exit pool whose worker has started a job that ends when the returned event is set."""
        import threading
        from angelo_agent import guard_work
        started, release = threading.Event(), threading.Event()

        def job():
            started.set()
            return release.wait(host_waits.CAP_S)   # Every test sets it: a run-out cap is a hang.
        pool = guard_work.Pool(1, name, join_at_exit=True)
        future = pool.submit(job)
        self.assertTrue(started.wait(host_waits.CAP_S), "the worker started its job")
        return pool, future, release

    def _joins(self, worker):
        """``[(timeout, still alive after)]`` of each join on ``worker`` until the test ends: whether the hook's join
        returned because the worker ended, or ran out. The override goes at clean-up (no cycle left behind)."""
        joins, real = [], worker.join

        def join(timeout=None):
            real(timeout)
            joins.append((timeout, worker.is_alive()))
        worker.join = join
        self.addCleanup(vars(worker).pop, "join", None)
        return joins

    def test_the_hook_waits_for_work_that_ends_within_the_bound(self):
        import threading
        import time
        from angelo_agent import guard_work
        pool, future, release = self._busy_pool("test-exit-short")
        joins = self._joins(pool._threads[0])
        began = time.monotonic()   # Before the timer: the work ends at least 0.3 s after this.
        threading.Timer(0.3, release.set).start()
        guard_work.close_at_exit(host_waits.CAP_S)   # Returns when the work in hand ends.
        self.assertGreaterEqual(time.monotonic() - began, 0.3, "it waited for the work in hand")
        self.assertEqual([alive for _timeout, alive in joins], [False], "its join ended with the work, not the cap")
        self.assertTrue(future.result(timeout=host_waits.CAP_S))

    def test_the_hook_stops_waiting_at_the_bound(self):
        from angelo_agent import guard_work
        pool, future, release = self._busy_pool("test-exit-long")
        joins = self._joins(pool._threads[0])
        clock = type("Clock", (), {"monotonic": staticmethod(lambda: 100.0)})   # The hook's own reading, held still.
        try:
            window = machine_clock.start(self)
            with mock.patch.object(guard_work, "time", clock):
                guard_work.close_at_exit(0.3)   # window: the bound under test; the work outlasts it.
            waited = window.stop()
            self.assertEqual(len(joins), 1)
            self.assertAlmostEqual(joins[0][0], 0.3, msg="the hook gave the worker's join the 0.3 s it was given")
            self.assertTrue(joins[0][1], "the work outlasted the bound")
            self.assertGreaterEqual(waited, 0.25, "it waited for the work in hand")
            machine_clock.assert_within(self, waited, 2, "the bound holds while work still runs")
            self.assertTrue(pool._threads[0].is_alive() and pool._threads[0].daemon)
        finally:
            release.set()
        self.assertTrue(future.result(timeout=host_waits.CAP_S))
        pool._threads[0].join(host_waits.CAP_S)
        self.assertFalse(pool._threads[0].is_alive(), "it ends after its work: its end marker was queued")

    def test_a_pool_its_owner_already_shut_down_still_gets_the_grace(self):
        """A bake job's finish shuts its pool down without waiting; a write still in hand at quit is waited for."""
        import time
        from angelo_agent import guard_work
        import threading
        pool, future, release = self._busy_pool("test-exit-owner")
        pool.shutdown(wait=False, cancel_futures=True)
        joins = self._joins(pool._threads[0])
        began = time.monotonic()
        threading.Timer(0.3, release.set).start()
        guard_work.close_at_exit(host_waits.CAP_S)   # Returns when the work in hand ends.
        self.assertGreaterEqual(time.monotonic() - began, 0.3)
        self.assertEqual([alive for _timeout, alive in joins], [False], "its join ended with the work, not the cap")
        self.assertTrue(future.result(timeout=host_waits.CAP_S), "the job ended on its release, not a run-out wait")

    def test_a_pool_dropped_without_shutdown_ends_its_idle_workers(self):
        """A document closed mid-bake drops its runner and the pool with it, unshut: its workers end once the pool is
        collected, instead of waiting on a queue nobody can reach (review of c3e302c142e)."""
        import gc
        from angelo_agent import guard_work
        pool = guard_work.Pool(2, "test-exit-dropped", join_at_exit=True)
        threads = list(pool._threads)
        del pool
        gc.collect()
        for thread in threads:
            thread.join(host_waits.CAP_S)
        self.assertFalse(any(thread.is_alive() for thread in threads))

    def test_a_second_shutdown_that_drains_the_queue_still_ends_a_busy_worker(self):
        """Review of a66f350c453: shutdown(wait=False), then shutdown(cancel_futures=True) drained the first call's
        end marker; the busy worker then waited on an empty queue forever."""
        pool, future, release = self._busy_pool("test-exit-twice")
        pool.shutdown(wait=False)
        pool.shutdown(wait=False, cancel_futures=True)
        release.set()
        self.assertTrue(future.result(timeout=host_waits.CAP_S))
        pool._threads[0].join(host_waits.CAP_S)
        self.assertFalse(pool._threads[0].is_alive())

    def test_work_a_quit_cuts_short_never_reaches_a_published_path(self):
        """A join_at_exit pool's daemon worker still writing after the bound dies with the process. The bake writers
        write only into the job's hidden staging folder; the set is published on the main thread (in the bake check's
        step, or in finish) only once every write is complete (``_writes_complete``, test_native_bake_maps_halt); the
        next start marks the job interrupted and removes that staging (only an animation render, job_recovery.KIND,
        keeps frames). And the exit hook itself never touches Blender data (it runs after Blender's data is freed):
        it only closes pools and joins threads."""
        import inspect
        from angelo_agent import guard_work
        write = (ADDON / "bake_maps_write.py").read_text(encoding="utf-8")
        self.assertIn('owned_paths.require_writable(prepared["folder"] / filename)', write)
        runner = (ADDON / "job_bake_maps.py").read_text(encoding="utf-8")
        self.assertIn('"folder": str(self.staging.path)', runner)
        self.assertIn("and self._writes_complete()", runner)
        self.assertIn("or not self._writes_complete():", runner)
        self.assertNotIn("open(", (ADDON / "bake_maps_atlas_job.py").read_text(encoding="utf-8"))
        reconcile = (ADDON / "job_ui.py").read_text(encoding="utf-8")
        self.assertIn("interrupted = jobs.store.interrupted(now=time.time())", reconcile)
        recovery = (ADDON / "job_recovery.py").read_text(encoding="utf-8")
        self.assertIn('KIND = "RENDER_ANIMATION"', recovery)
        hook = inspect.getsource(guard_work.close_at_exit)
        self.assertNotIn("bpy", hook)
        calls = {node.func.attr for node in ast.walk(ast.parse(hook.strip()))
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertLessEqual(calls, {"monotonic", "shutdown", "join", "current_thread"})

    def test_every_thread_the_addon_starts_is_a_daemon_thread(self):
        """A non-daemon thread holds the quit until it ends; Angelo's threads are daemon threads, and work that
        should end at quit is joined by its own bounded exit hook (``guard_work.close_at_exit``). Checked: direct
        ``threading.Thread(...)`` (``daemon=True``) and ``threading.Timer(...)`` (``<name>.daemon = True`` in the same
        function, before ``<name>.start()``) calls. Not followed: aliases of those names, and ``concurrent.futures``
        executors, which the add-on uses only as scoped ``with`` blocks whose caller waits for them anyway."""
        never_started = {("flow_split_host.py", "lambda: None")}   # A placeholder, never started.
        found = []
        for path in sorted(ADDON.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            scopes = [tree] + [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for scope in scopes:
                own = list(_own_nodes(scope))
                bound = {id(node.value): ast.unparse(node.targets[0]) for node in own
                         if isinstance(node, ast.Assign) and len(node.targets) == 1
                         and isinstance(node.value, ast.Call)}
                made_at = {ast.unparse(node.targets[0]): node.lineno for node in own
                           if isinstance(node, ast.Assign) and len(node.targets) == 1
                           and isinstance(node.value, ast.Call)}
                daemon_at = {ast.unparse(node.targets[0].value): node.lineno for node in own
                             if isinstance(node, ast.Assign) and len(node.targets) == 1
                             and isinstance(node.targets[0], ast.Attribute) and node.targets[0].attr == "daemon"
                             and isinstance(node.value, ast.Constant) and node.value.value is True}
                started_at = {ast.unparse(node.func.value): node.lineno for node in own
                              if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                              and node.func.attr == "start"}
                for call in own:
                    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                            and getattr(call.func.value, "id", None) == "threading"
                            and call.func.attr in ("Thread", "Timer")):
                        continue
                    daemon = next((k.value for k in call.keywords if k.arg == "daemon"), None)
                    target = next((ast.unparse(k.value) for k in call.keywords if k.arg == "target"), "")
                    name = bound.get(id(call))
                    set_before_start = (name in daemon_at and made_at.get(name, 0) <= daemon_at[name]
                                        < started_at.get(name, 10 ** 9))
                    if (isinstance(daemon, ast.Constant) and daemon.value is True) or set_before_start or (
                            path.name, target) in never_started:
                        continue
                    found.append("%s:%d %s" % (path.name, call.lineno, ast.unparse(call)[:100]))
        self.assertEqual(sorted(set(found)), [])


if __name__ == "__main__":
    unittest.main()
