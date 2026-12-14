# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""GPU objects the add-on keeps between calls are freed while Blender is alive, never from Python's exit.

``atexit`` callbacks run in ``BPY_python_end``, late in ``WM_exit_ex``, after Blender's data, render engines and draw
caches are freed: a pooled ``GPUOffScreen`` freed there (with the GPU viewport its draws made) crashed every process
that had drawn a picture on quit (2.3.0 R1: test_blender_parallel_workers, test_blender_worker_python; the worker's
GPU probe child read its own crash as "this machine cannot draw"). The pool drains at ``load_pre``, ``exit_pre`` and
once more after the exit stopped every job (``set_exit_drain``), always inside a draw scope that binds the draw
manager's viewport context without waiting or nesting; what a drain cannot free stays referenced until one can."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import ast
import gc
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
import weakref

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core"
sys.path[:0] = [str(ADDON), str(Path(__file__).resolve().parent)]

from angelo_agent import view_capture_pool  # noqa: E402

# Python types and calls that hold GPU objects whose free needs Blender's GPU and draw state alive.
GPU_HOLDERS = ("GPUOffScreen", "GPUTexture", "GPUFrameBuffer", "GPUBatch", "GPUVertBuf", "GPUIndexBuf",
               "GPUUniformBuf", "GPUStorageBuf", "batch_for_shader")
VIEWPORT = 101   # The draw manager's viewport context (the fake native scope binds it).


class Tracked:
    def __init__(self, width, height):
        self.size, self.freed, self.freed_in = (width, height), False, None

    def free(self):
        self.freed, self.freed_in = True, NATIVE.bound


class FakeScope:
    """``WM_angelo_background_draw_context_enter`` / ``_exit`` as wm_init_exit.cc implements them: refused when not a
    background Blender, already entered, the draw lock held (``locked``), another context bound, or (a drain) the GPU
    never started; on success the viewport context is bound and the entry binding restored at exit."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.bound, self.background, self.locked, self.started = 0, True, False, True
        self.entered, self.previous, self.calls, self.exit_drain = False, None, [], None

    def enter(self, allow_init=True):
        self.calls.append(("enter", bool(allow_init)))
        if not self.background or self.entered or self.locked or self.bound not in (0, VIEWPORT):
            return False
        if not allow_init and not self.started:
            return False
        self.started, self.entered, self.previous, self.bound = True, True, self.bound, VIEWPORT
        return True

    def exit(self):
        self.calls.append(("exit",))
        if self.entered:
            self.entered, self.bound, self.previous = False, self.previous, None

    def set_exit_drain(self, drain):
        self.exit_drain = drain


NATIVE = FakeScope()
LIVE = SimpleNamespace(_angelo_live=SimpleNamespace(
    gpu_context=lambda: NATIVE.bound, draw_context_enter=lambda allow_init=True: NATIVE.enter(allow_init),
    draw_context_exit=lambda: NATIVE.exit(), set_exit_drain=lambda drain: NATIVE.set_exit_drain(drain)))
WINDOW = SimpleNamespace(session_uid=1, as_pointer=lambda: 1, scene=SimpleNamespace(session_uid=10))


def fake_bpy():
    module = ModuleType("bpy")

    def persistent(function):
        function._persistent = True
        return function
    module.app = SimpleNamespace(background=True, handlers=SimpleNamespace(
        load_pre=[], load_post=[], load_post_fail=[], exit_pre=[], persistent=persistent))
    return module


class PoolLifetimeTest(unittest.TestCase):
    def setUp(self):
        self.live = patch.dict(sys.modules, {"_bpy": LIVE})
        self.live.start()
        self.addCleanup(self.live.stop)
        self.reset()
        self.gpu = SimpleNamespace(types=SimpleNamespace(GPUOffScreen=Tracked))

    def tearDown(self):
        self.reset()

    def reset(self):
        NATIVE.reset()
        view_capture_pool.cleanup()
        view_capture_pool._retained.clear()
        view_capture_pool._closed = view_capture_pool._loading = False
        NATIVE.reset()

    def pooled(self, width=64, height=64, window=None):
        """One capture as view_capture._capture runs it: a draw scope around acquire, draw and release."""
        with view_capture_pool.draw_context():
            key = view_capture_pool.pool_key(window or WINDOW, width, height)
            offscreen = view_capture_pool.acquire_offscreen(self.gpu, width, height, key=key)
            view_capture_pool.release_offscreen(offscreen, width, height, key=key)
        return offscreen

    def test_exit_pre_frees_the_pool_and_python_exit_never_does(self):
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            kept = self.pooled()
            handlers = bpy.app.handlers
            self.assertIn(view_capture_pool._on_exit_pre, handlers.exit_pre)
            self.assertIn(view_capture_pool._on_load_pre, handlers.load_pre)
            view_capture_pool._shutdown_png_pool()   # What Python's exit runs.
            self.assertFalse(kept.freed, "a GPU object is never freed from atexit (Blender's draw state is gone)")
            for hook in list(handlers.exit_pre):
                hook(None)
            self.assertEqual((kept.freed, kept.freed_in), (True, VIEWPORT))
            self.assertEqual(len(view_capture_pool._offscreens), 0)

    def test_a_draw_after_the_exit_drain_is_freed_never_pooled(self):
        """Review r1 M-2: an exit handler after the pool's own may still draw; the closed pool frees what it gets."""
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            self.pooled()
            for hook in list(bpy.app.handlers.exit_pre):
                hook(None)
            late = self.pooled(128, 128)
            self.assertTrue(late.freed)
            self.assertEqual(len(view_capture_pool._offscreens), 0)

    def test_hooks_are_persistent_and_come_back_after_a_handler_reset(self):
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            self.pooled()
            handlers = bpy.app.handlers
            # Blender keeps only persistent handlers across a file load.
            for hook in (view_capture_pool._on_load_pre, view_capture_pool._on_exit_pre,
                         view_capture_pool._on_load_post):
                self.assertTrue(getattr(hook, "_persistent", False))
            before = self.pooled(32, 32)
            handlers.exit_pre.clear()
            handlers.load_pre.clear()   # A script cleared them: a load may pass unseen before the next draw.
            kept = self.pooled(32, 32)
            self.assertTrue(before.freed, "nothing pooled before an unseen load is reused (review r2)")
            self.assertIsNot(kept, before)
            self.assertIn(view_capture_pool._on_exit_pre, handlers.exit_pre)
            self.assertIs(self.pooled(32, 32), kept, "with the hook back, reuse resumes")
            handlers.load_pre[0](None)
            self.assertTrue(kept.freed)

    def test_a_held_draw_lock_is_never_waited_on_and_nothing_is_dropped(self):
        """Review r5 MUST 1 and 3: a render or a draw holds the draw lock (its callbacks, a job thread). A capture then
        runs unpooled, a drain neither waits nor frees, and every pooled offscreen stays referenced (never freed by
        its last reference under whatever context is bound) until a drain can bind its context."""
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            ref = weakref.ref(self.pooled())
            NATIVE.locked = True
            during = self.pooled(32, 32)
            self.assertTrue(during.freed)
            self.assertEqual(len(view_capture_pool._offscreens), 1, "an unscoped capture never touches the pool")
            for hook in list(bpy.app.handlers.exit_pre) + list(bpy.app.handlers.load_pre):
                hook(None)
            gc.collect()
            kept = ref()
            self.assertIsNotNone(kept, "retained while no scope can free it")
            self.assertFalse(kept.freed)
            self.assertFalse(NATIVE.entered)
            NATIVE.locked = False   # WM_exit_ex stopped every job, then calls the registered exit drain.
            self.assertIs(NATIVE.exit_drain, view_capture_pool._on_exit_drain)
            NATIVE.exit_drain()
            self.assertEqual((kept.freed, kept.freed_in), (True, VIEWPORT))
            self.assertEqual((view_capture_pool._offscreens, view_capture_pool._retained), ({}, []))

    def test_a_cleared_exit_pre_still_drains_after_the_jobs_stop(self):
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            kept = self.pooled()
            bpy.app.handlers.exit_pre.clear()
            NATIVE.exit_drain()
            self.assertEqual((kept.freed, kept.freed_in), (True, VIEWPORT))
            self.assertTrue(view_capture_pool._closed)

    def test_the_scope_restores_the_binding_it_found(self):
        """Review r5 MUST 2: a capture entered with no context bound returns with none; one entered with the viewport
        context left bound (a release with no window) returns with it; another context bound is never rebound."""
        with patch.dict(sys.modules, {"bpy": fake_bpy()}):
            for found in (0, VIEWPORT):
                NATIVE.bound = found
                self.pooled()
                self.assertEqual(NATIVE.bound, found)
            NATIVE.bound = 202
            refused = self.pooled(48, 48)
            self.assertEqual((NATIVE.bound, refused.freed), (202, True))
            self.assertNotIn(refused, view_capture_pool._offscreens.values())

    def test_nested_scopes_keep_one_binding(self):
        with patch.dict(sys.modules, {"bpy": fake_bpy()}):
            with view_capture_pool.draw_context() as outer:
                with view_capture_pool.draw_context() as inner:
                    self.assertTrue(outer and inner)
                    self.assertEqual(NATIVE.bound, VIEWPORT)
                self.assertEqual(NATIVE.bound, VIEWPORT)
            self.assertEqual(NATIVE.bound, 0)
            self.assertEqual([c[0] for c in NATIVE.calls], ["enter", "enter", "exit"])

    def test_drains_never_start_the_gpu_and_skip_an_empty_pool(self):
        """Review r5 SHOULD 1: unregister or exit with nothing pooled does no GPU work; a drain never starts it."""
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            view_capture_pool.cleanup()
            view_capture_pool.drain()
            self.assertEqual(NATIVE.calls, [])
            self.pooled()
            NATIVE.calls.clear()
            bpy.app.handlers.exit_pre[0](None)
            self.assertEqual(NATIVE.calls, [("enter", False), ("exit",)])

    def test_nothing_is_pooled_while_a_file_loads_and_a_failed_load_reopens_it(self):
        """load_pre drains and opens a load, load_post or load_post_fail (review r5 SHOULD 2) ends it: a later
        load_pre handler's draw is freed, never pooled into the outgoing document's pool (review r3)."""
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            for end in ("load_post", "load_post_fail"):
                kept = self.pooled()
                bpy.app.handlers.load_pre[0](None)
                self.assertTrue(kept.freed)
                during = self.pooled()
                self.assertTrue(during.freed)
                self.assertEqual(len(view_capture_pool._offscreens), 0)
                getattr(bpy.app.handlers, end)[0](None)
                after = self.pooled()
                self.assertFalse(after.freed)
                self.assertIs(self.pooled(), after)

    def test_a_gui_blender_never_pools(self):
        """Each window of a GUI Blender draws in its own GPU context; a pooled viewport drawn into from another one
        draws wrong (review r2): outside a background Blender every view gets a fresh offscreen, freed after it."""
        NATIVE.background = False
        with patch.dict(sys.modules, {"bpy": fake_bpy()}):
            self.assertIsNone(view_capture_pool.pool_key(WINDOW, 64, 64))
            first = self.pooled()
            self.assertTrue(first.freed)
            self.assertIsNot(self.pooled(), first)
            self.assertEqual(len(view_capture_pool._offscreens), 0)

    def test_a_pooled_offscreen_is_reused_only_by_its_window_and_scene(self):
        """An offscreen keeps the draw state of the view it drew (Mac 2 audit AUD-W4-06): another window or another
        scene never reuses it, and what the bounded pool evicts is freed while Blender is alive."""
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            first = self.pooled()
            self.assertIs(self.pooled(), first)
            other_window = SimpleNamespace(session_uid=2, as_pointer=lambda: 2, scene=WINDOW.scene)
            other_scene = SimpleNamespace(session_uid=1, as_pointer=lambda: 1, scene=SimpleNamespace(session_uid=99))
            self.assertIsNot(self.pooled(window=other_window), first)
            third_scene = SimpleNamespace(session_uid=1, as_pointer=lambda: 1, scene=SimpleNamespace(session_uid=11))
            self.assertIsNot(self.pooled(window=third_scene), first)
            self.assertIsNot(self.pooled(window=other_scene), first)
            self.assertEqual((first.freed, first.freed_in), (True, VIEWPORT), "evicted under its own context")
            self.assertLessEqual(len(view_capture_pool._offscreens), view_capture_pool.MAX_OFFSCREEN_POOL)
            with view_capture_pool.draw_context():
                self.assertIsNone(view_capture_pool.pool_key(SimpleNamespace(scene=None), 8, 8))

    def test_the_view_draw_pools_by_its_window(self):
        source = (ADDON / "angelo_agent/view_capture.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("key=view_capture_pool.pool_key(window, width, height)"), 2)
        self.assertLess(source.index("with view_capture_pool.draw_context():"),
                        source.index("futures, capture[\"unavailable\"] = _draw_all("))

    def test_atexit_registers_only_the_thread_pool_shutdown(self):
        tree = ast.parse((ADDON / "angelo_agent/view_capture_pool.py").read_text(encoding="utf-8"))
        registered = {node.args[0].id for node in ast.walk(tree) if isinstance(node, ast.Call)
                      and getattr(node.func, "attr", None) == "register"
                      and getattr(node.func.value, "id", None) == "atexit"}
        self.assertEqual(registered, {"_shutdown_png_pool"})

    def test_add_on_unregister_frees_the_pool(self):
        source = (ADDON / "angelo_agent/ui.py").read_text(encoding="utf-8")
        body = source[source.index("\ndef unregister():"):]
        following = body.find("\ndef ", 1)
        body = body if following < 0 else body[:following]
        self.assertIn("view_capture_pool.cleanup()", body)
        bpy = fake_bpy()
        with patch.dict(sys.modules, {"bpy": bpy}):
            kept = self.pooled()
            NATIVE.locked = True
            view_capture_pool.cleanup()   # Cannot free now: kept, and the exit drain stays registered.
            self.assertFalse(kept.freed)
            self.assertIs(NATIVE.exit_drain, view_capture_pool._on_exit_drain)
            NATIVE.locked = False
            NATIVE.exit_drain()
            self.assertTrue(kept.freed)
            self.pooled()
            view_capture_pool.cleanup()
            self.assertIsNone(NATIVE.exit_drain, "drained: the exit drain is removed with the add-on")

    def test_the_native_scope_never_waits_nests_or_rebinds(self):
        """The C++ side of the scope (review r5 MUST 1, 2): a try-lock on both draw locks, refusing another bound
        context, and an exit that restores the entry binding; the post-jobs exit drain in WM_exit_ex."""
        gpu_context = (ROOT / "source/blender/draw/intern/draw_gpu_context.cc").read_text(encoding="utf-8")
        enable = gpu_context[gpu_context.index("bool try_enable()"):gpu_context.index("void leave(GPUContext")]
        self.assertIn("BLI_ticket_mutex_try_lock(draw_mutex)", enable)
        self.assertIn("BLI_ticket_mutex_try_lock(mutex_)", enable)
        self.assertNotIn("DRW_lock_start", enable)
        enter = gpu_context[gpu_context.index("bool DRW_angelo_gpu_context_try_enter("):]
        self.assertIn("previous != viewport_context->blender_gpu_context_", enter[:enter.index("\n}\n")])
        leave = gpu_context[gpu_context.index("void leave(GPUContext"):]
        leave = leave[:leave.index("\n  }\n")]
        self.assertLess(leave.index("GPU_context_active_set(nullptr)"),
                        leave.index("WM_system_gpu_context_release"))   # Review r6: Blender's binding first.
        wm = (ROOT / "source/blender/windowmanager/intern/wm_init_exit.cc").read_text(encoding="utf-8")
        scope = wm[wm.index("bool WM_angelo_background_draw_context_enter("):]
        self.assertLess(scope.index("GPUContext *previous = GPU_context_active_get();"),
                        scope.index("wm_init_gpu_offscreen_ex(previous == nullptr);"))   # Review r6: before a start.
        # Review r9: the QA contention follows only a start this call made, and its holder never waits for the lock.
        self.assertIn("&&\n                            wm_init_gpu_offscreen_ex(previous == nullptr);", scope)
        contended = wm[wm.index("static bool angelo_try_enter_contended("):]
        contended = contended[:contended.index("\n}\n")]
        self.assertIn("DRW_angelo_lock_try_start()", contended)
        self.assertNotIn("DRW_lock_start()", contended)
        # Review r7/r8: a start whose caller had nothing bound ends unbound inside its own locks, before any other
        # thread can take them (never an unbind after the start released them).
        self.assertLess(scope.index("wm_init_gpu_offscreen_ex(previous == nullptr);"),
                        scope.index("DRW_angelo_gpu_context_try_enter(previous)"))
        self.assertNotIn("unbind_viewport", wm + gpu_context)
        start = wm[wm.index("static bool wm_init_gpu_offscreen_ex(const bool leave_unbound)"):]
        start = start[:start.index("\n}\n")]
        self.assertIn("if (leave_unbound) {\n    DRW_angelo_gpu_context_disable_unbound();", start)
        unbound = gpu_context[gpu_context.index("void disable_unbound()"):]
        unbound = unbound[:unbound.index("\n  }\n")]
        order = [unbound.index(call) for call in ("GPU_context_active_set(nullptr)", "WM_system_gpu_context_release",
                                                  "BLI_ticket_mutex_unlock(mutex_)", "DRW_lock_end()")]
        self.assertEqual(order, sorted(order))   # Unbound (Blender's binding first) before either lock is released.
        exit_scope = wm[wm.index("void WM_angelo_background_draw_context_exit()"):]
        self.assertIn("!BLI_thread_is_main()", exit_scope[:exit_scope.index("\n}\n")])
        exit_ex = wm[wm.index("void WM_exit_ex("):]
        self.assertLess(exit_ex.index("WM_jobs_kill_all(wm);"), exit_ex.index("BPY_angelo_exit_drain();"))
        self.assertLess(exit_ex.index("BPY_angelo_exit_drain();"), exit_ex.index("BKE_blender_free"))
        # Review r8: on every exit path, so outside the `if (C && wm)` block (no context, no window manager too).
        block = exit_ex.index("if (C && wm) {")
        depth, end = 0, block
        for end in range(exit_ex.index("{", block), len(exit_ex)):
            depth += {"{": 1, "}": -1}.get(exit_ex[end], 0)
            if depth == 0:
                break
        self.assertGreater(exit_ex.index("BPY_angelo_exit_drain();"), end)

    def test_python_offscreens_leave_gpu_objects_after_teardown(self):
        """The last resort, should both drains be bypassed: an offscreen reaching Python's exit has its free and its
        deallocator leave its GPU objects (G_MAIN is cleared by BKE_blender_free before BPY_python_end)."""
        source = (ROOT / "source/blender/python/gpu/gpu_py_offscreen.cc").read_text(encoding="utf-8")
        self.assertIn("return G_MAIN == nullptr;", source)
        free = source[source.index("static PyObject *pygpu_offscreen_free("):]
        free = free[:free.index("GPU_viewport_free")]
        self.assertIn("if (pygpu_offscreen_after_teardown()) {", free)
        dealloc = source[source.index("static void BPyGPUOffScreen__tp_dealloc("):]
        dealloc = dealloc[:dealloc.index("tp_free")]
        self.assertIn("if (!pygpu_offscreen_after_teardown()) {", dealloc)
        self.assertLess(dealloc.index("pygpu_offscreen_after_teardown"), dealloc.index("GPU_viewport_free"))


def _atexit_callbacks(tree):
    """Names of this module's functions registered with ``atexit`` (call or decorator)."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "register" \
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "atexit" and node.args:
            first = node.args[0]
            names.add(first.id if isinstance(first, ast.Name) else getattr(first, "attr", ""))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Attribute) and decorator.attr == "register" \
                        and getattr(decorator.value, "id", None) == "atexit":
                    names.add(node.name)
    return names


def _reaches_free(tree, roots):
    """Whether any of ``roots`` calls ``.free()`` directly or through this module's own functions."""
    functions = {node.name: node for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    seen, todo = set(), [name for name in roots if name in functions]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(functions[name]):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr == "free":
                    return name
                callee = node.func.id if isinstance(node.func, ast.Name) else None
                if callee in functions:
                    todo.append(callee)
    return None


class NoGpuFreeAtPythonExitTest(unittest.TestCase):
    def test_no_module_holding_gpu_objects_frees_from_atexit(self):
        """Over every add-on module that names a GPU type, no ``atexit`` callback (registered by name) reaches an
        explicit ``.free()`` through the module's own named functions. Not seen: an aliased registration, a free
        through an imported helper, or a dropped last reference (``GPUOffScreen`` guards that one natively)."""
        checked, offenders = [], []
        for path in sorted((ADDON / "angelo_agent").rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if not any(name in source for name in GPU_HOLDERS):
                continue
            tree = ast.parse(source)
            callbacks = _atexit_callbacks(tree)
            checked.append(path.name)
            found = _reaches_free(tree, callbacks)
            if found:
                offenders.append("%s: %s" % (path.relative_to(ADDON), found))
        self.assertIn("view_capture_pool.py", checked)
        self.assertEqual(offenders, [])

    def test_the_guard_sees_a_free_reached_from_atexit(self):
        bad = ast.parse("import atexit\nPOOL = []\ndef clear():\n    for o in POOL:\n        o.free()\n"
                        "def cleanup():\n    clear()\natexit.register(cleanup)\n")
        self.assertEqual(_reaches_free(bad, _atexit_callbacks(bad)), "clear")
        good = ast.parse("import atexit\n@atexit.register\ndef stop():\n    POOL.shutdown(wait=False)\n")
        self.assertIsNone(_reaches_free(good, _atexit_callbacks(good)))


if __name__ == "__main__":
    unittest.main()
