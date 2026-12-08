# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Blender that drew a view quits cleanly, however its exit runs (background).

The class: GPU objects the add-on keeps between views (``view_capture_pool``) freed after Blender's teardown. Wave 4's
pool freed them from Python's ``atexit``, after ``WM_exit_ex`` freed Blender's data, render engines and draw caches,
so every process that had drawn a view crashed on quit (2.3.0 R1: test_blender_parallel_workers, worker_python; the
worker's GPU probe child read its own crash as "this machine cannot draw").

Each case is a child Blender (the exact binary, ``--factory-startup``) that draws ``angelo_view`` pictures as a worker
does, then quits; it must exit 0 with its pool emptied before teardown where the pool still could:

* ``plain``: draw, quit (the pool frees at ``exit_pre``);
* ``cold_first_capture``: the first capture starts the GPU itself (no ``gpu.init()`` before it): it leaves no context
  bound that the caller did not have (review r6);
* ``cold_refused``: as ``cold_first_capture``, but another thread takes the draw lock right after the start, as a
  renderer may (``ANGELO_QA_CONTEND_DRAW_SCOPE``, a real contended lock): the refused scope leaves nothing bound
  (review r8), and the next capture pools as usual;
* ``exit_pre_cleared``: draw, a script clears ``bpy.app.handlers.exit_pre``, quit (the drain ``WM_exit_ex`` runs after
  it stops every job frees the pool);
* ``late_exit_draw``: an ``exit_pre`` handler added after the pool's own draws again (the closed pool frees it);
* ``sys_exit``: draw, then ``sys.exit(0)`` from the script (Blender's Python exit bridge);
* ``render_between``: draw, render synchronously (EEVEE, on this thread), draw again at the same size, quit; no GPU
  context is bound before or after either capture (a capture restores the binding it found).
* ``render_then_drain``: draw, render, drain the pool at once (no capture between), quit: every offscreen is freed.
* ``drain_in_render``: a ``render_stats`` handler, called while the render holds the draw lock, opens a draw scope and
  drains: both are refused at once (never waiting on, nesting in or unlocking the render's lock), the pool is kept,
  and a drain after the render frees it.
* ``late_load_draw``: a ``load_pre`` handler after the pool's own draws while the outgoing file is still open; the
  pool, which closed for the load, frees that draw at once instead of pooling it.
* ``load_pre_cleared``: draw, clear ``load_pre``, load a new file, draw again, quit. The pool sees its load hook gone
  and frees what it held before any reuse, so the draw after the load gets a fresh offscreen: the child holds the
  offscreens from before the load, and reading one after it raises ReferenceError (freed), and none is in the pool.

Each child must have pooled an offscreen before its case (a background Blender pools), the late and after-load draws
are real GPU draws (the view cache is cleared first), and no child's output carries an assertion, a Python error or
a GPU allocator or memory-check report (no case leaves an unfreed block), and every child exits 0 on every build.

Run only in a disposable instance with the exact Angelo binary:
``--background --factory-startup --disable-autoexec --python-exit-code 1``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-view-pool-exit-qa"))
OUT.mkdir(parents=True, exist_ok=True)
ADDONS = str(Path(bpy.utils.system_resource("SCRIPTS"), "addons_core"))
report = {"checks": {}, "cases": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path,
          "version": bpy.app.version_string}

CHILD = r"""
import os, sys, shutil, uuid
sys.path.insert(0, sys.argv[-2])
CASE = sys.argv[-1]
import gpu, bpy
if CASE not in {"cold_first_capture", "cold_refused"}:
    gpu.init()   # The cold case's first capture starts the GPU itself (review r6: the binding before that start).
from angelo_agent import live_windows, private_roots, view_cache, view_capture_pool
from angelo_agent.blender_tools import BlenderExecutor
from angelo_agent.references import ReferenceStore


def draw(tag):
    print("POOL-EXIT-BOUND-BEFORE", tag, view_capture_pool.gpu_context(), flush=True)
    view_cache.clear()   # A real GPU draw, never a cached picture.
    executor = BlenderExecutor(live_windows.first(bpy.context.window_manager))
    folder = private_roots.mkdtemp("angelo-observations-")
    executor.observation_store = ReferenceStore(folder, str(uuid.uuid4()))
    for shading in ("SOLID", "MATERIAL"):
        result = executor.execute("angelo_view", {"views": ["ISO"], "shading": shading, "resolution": 256})
        if result.get("error"):
            print("POOL-EXIT-DRAW-ERROR", tag, result.get("error"), flush=True)
            os._exit(3)
    shutil.rmtree(folder, ignore_errors=True)
    print("POOL-EXIT-BOUND", tag, view_capture_pool.gpu_context(), flush=True)   # None: the capture restored it.
    print("POOL-EXIT-DREW", tag, len(view_capture_pool._offscreens),
          sorted(id(o) for o in view_capture_pool._offscreens.values()), flush=True)


if CASE == "cold_refused":
    # The scope's own GPU start, then the lock another thread took (ANGELO_QA_CONTEND_DRAW_SCOPE): refused, unbound.
    print("POOL-EXIT-BOUND-BEFORE cold", view_capture_pool.gpu_context(), flush=True)
    with view_capture_pool.draw_context(True) as scoped:
        print("POOL-EXIT-COLD-SCOPE", scoped, flush=True)
    print("POOL-EXIT-BOUND cold", view_capture_pool.gpu_context(), flush=True)
draw("first")
if CASE == "exit_pre_cleared":
    bpy.app.handlers.exit_pre.clear()
elif CASE == "late_exit_draw":
    def late(*_args):
        draw("late")
        print("POOL-EXIT-LATE-POOLED", len(view_capture_pool._offscreens), flush=True)
    bpy.app.handlers.exit_pre.append(late)
elif CASE in {"render_between", "render_then_drain", "drain_in_render"}:
    def in_render(*_args):
        with view_capture_pool.draw_context() as scoped:
            pass
        before = len(view_capture_pool._offscreens) + len(view_capture_pool._retained)
        drained = view_capture_pool.drain()
        print("POOL-EXIT-IN-RENDER", scoped, drained, len(view_capture_pool._offscreens) +
              len(view_capture_pool._retained), before, flush=True)
    if CASE == "drain_in_render":
        bpy.app.handlers.render_stats.append(in_render)
    bpy.context.scene.render.engine = "BLENDER_EEVEE"
    bpy.context.scene.render.resolution_x, bpy.context.scene.render.resolution_y = 64, 64
    rendered = bpy.ops.render.render(write_still=False)
    print("POOL-EXIT-RENDERED", sorted(rendered), view_capture_pool.gpu_context(), flush=True)
    if CASE == "render_between":
        draw("after_render")
    else:
        bpy.app.handlers.render_stats.clear()
        drained = view_capture_pool.drain()
        print("POOL-EXIT-DRAINED", drained, len(view_capture_pool._offscreens), len(view_capture_pool._retained),
              view_capture_pool.gpu_context(), flush=True)
elif CASE == "late_load_draw":
    def late_load(*_args):
        draw("late_load")
        print("POOL-EXIT-LATE-LOAD-POOLED", len(view_capture_pool._offscreens), flush=True)
    bpy.app.handlers.load_pre.append(late_load)
    bpy.ops.wm.read_homefile(use_empty=False, use_factory_startup=True)
elif CASE == "load_pre_cleared":
    before = list(view_capture_pool._offscreens.values())   # Held: no new offscreen can reuse their addresses.
    uid = bpy.context.scene.session_uid
    bpy.app.handlers.load_pre.clear()
    loaded = bpy.ops.wm.read_homefile(use_empty=False, use_factory_startup=True)
    print("POOL-EXIT-LOADED", sorted(loaded), uid, bpy.context.scene.session_uid, flush=True)
    draw("after_load")
    after = list(view_capture_pool._offscreens.values())
    freed = []
    for old in before:
        try:
            old.width
            freed.append(False)
        except ReferenceError:
            freed.append(True)
    print("POOL-EXIT-FRESH-AFTER-LOAD", bool(after) and not any(a is b for a in after for b in before) and all(freed),
          flush=True)
print("POOL-EXIT-SCRIPT-DONE", flush=True)
if CASE == "sys_exit":
    sys.exit(0)
"""

CASES = ("plain", "cold_first_capture", "cold_refused", "exit_pre_cleared", "late_exit_draw", "sys_exit", "render_between",
         "render_then_drain", "drain_in_render", "late_load_draw", "load_pre_cleared")
# Blender's memory check, a guarded-allocator abort and VMA's leak assertions: never expected from any case.
LEAK_MARKS = ("UNFREED ALLOCATION", "Not freed memory blocks", "Unfreed memory", "Allocation to free not found",
              "Some objects have not been freed", "VMA:")
BUILD = getattr(bpy.app, "build_type", b"")
BUILD = BUILD.decode() if isinstance(BUILD, bytes) else str(BUILD)


def run_case(name, script):
    done = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", "--disable-autoexec",
                           "--offline-mode", "--python-exit-code", "1", "--python", str(script), "--", ADDONS, name],
                          capture_output=True, text=True, timeout=240,
                          env=dict(os.environ, **({"ANGELO_QA_CONTEND_DRAW_SCOPE": "1"} if name == "cold_refused"
                                                  else {})))
    lines = [line for line in done.stdout.splitlines() if line.startswith("POOL-EXIT-")]
    output = (done.stdout + "\n" + done.stderr).splitlines()
    leak = [line for line in output if any(mark in line for mark in LEAK_MARKS)]
    noisy = [line for line in output
             if any(mark in line for mark in ("Traceback", "Error:", "assert", "Assert", "VMA:", "Signal "))]
    report["cases"][name] = {"returncode": done.returncode, "lines": lines, "noisy": noisy[:20], "leak": leak[:6],
                             "stderr_tail": done.stderr.splitlines()[-12:]}
    return done.returncode, lines


try:
    script = OUT / "pool_exit_child.py"
    script.write_text(CHILD, encoding="utf-8")
    for name in CASES:
        code, lines = run_case(name, script)
        report["checks"]["%s_drew_and_pooled" % name] = any(
            line.startswith("POOL-EXIT-DREW first") and line.split()[2] != "0" for line in lines)
        report["checks"]["%s_child_output_clean" % name] = not report["cases"][name]["noisy"]
        report["checks"]["%s_script_finished" % name] = "POOL-EXIT-SCRIPT-DONE" in lines
        report["checks"]["%s_leaves_no_unfreed_block" % name] = not report["cases"][name]["leak"]
        report["checks"]["%s_quits_cleanly" % name] = code == 0
        before = {line.split()[1]: line.split()[2] for line in lines if line.startswith("POOL-EXIT-BOUND-BEFORE ")}
        after = {line.split()[1]: line.split()[2] for line in lines if line.startswith("POOL-EXIT-BOUND ")}
        report["checks"]["%s_captures_restore_the_binding_they_found" % name] = bool(after) and before == after
    report["build_type"] = BUILD
    render = report["cases"]["render_between"]["lines"]
    report["checks"]["the_render_finished_and_the_view_after_it_drew"] = any(
        line.startswith("POOL-EXIT-RENDERED ['FINISHED']") for line in render) and any(
        line.startswith("POOL-EXIT-DREW after_render") for line in render)
    then = report["cases"]["render_then_drain"]["lines"]
    report["checks"]["a_drain_right_after_a_render_frees_everything"] = any(line.startswith("POOL-EXIT-DRAINED True 0 0") for line in then)
    inside = report["cases"]["drain_in_render"]["lines"]
    calls = [line.split()[1:5] for line in inside if line.startswith("POOL-EXIT-IN-RENDER")]
    # Where the render held the draw lock the scope is refused and the drain keeps every offscreen it started with
    # (never drops one); a call while it did not may bind and free. At least one call met the held lock with a pool.
    report["checks"]["in_a_render_callback_a_held_lock_refuses_the_scope_and_keeps_the_pool"] = any(
        scoped == "False" and drained == "False" and before != "0" for scoped, drained, _kept, before in calls) and all(
        (scoped == "False" and kept == before and (drained == "False") == (before != "0"))
        or (scoped == "True" and drained == "True" and kept == "0")
        for scoped, drained, kept, before in calls)
    cold = report["cases"]["cold_first_capture"]["lines"]
    report["checks"]["a_cold_first_capture_leaves_no_context_it_did_not_find"] = any(
        line == "POOL-EXIT-BOUND-BEFORE first None" for line in cold) and "POOL-EXIT-BOUND first None" in cold
    refused = report["cases"]["cold_refused"]["lines"]
    report["checks"]["a_cold_start_whose_scope_is_refused_leaves_no_context_bound"] = (
        "POOL-EXIT-BOUND-BEFORE cold None" in refused and "POOL-EXIT-COLD-SCOPE False" in refused
        and "POOL-EXIT-BOUND cold None" in refused)
    report["checks"]["after_the_render_its_kept_pool_is_freed"] = any(line.startswith("POOL-EXIT-DRAINED True 0 0") for line in inside)
    report["checks"]["a_load_pre_handler_draw_is_never_pooled"] = \
        "POOL-EXIT-LATE-LOAD-POOLED 0" in report["cases"]["late_load_draw"]["lines"]
    late = report["cases"]["late_exit_draw"]["lines"]
    report["checks"]["late_exit_draw_is_never_pooled"] = "POOL-EXIT-LATE-POOLED 0" in late
    reload = report["cases"]["load_pre_cleared"]["lines"]
    report["checks"]["the_load_with_load_pre_cleared_finished"] = any(
        line.startswith("POOL-EXIT-LOADED ['FINISHED']") for line in reload)
    report["checks"]["a_fresh_offscreen_after_a_load_with_load_pre_cleared"] = \
        "POOL-EXIT-FRESH-AFTER-LOAD True" in reload
    report["success"] = all(report["checks"].values())
except Exception:   # noqa: BLE001 - recorded, the run fails.
    report["error"] = traceback.format_exc()
    report["success"] = False
(OUT / "view-pool-exit.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
for key, ok in report["checks"].items():
    if not ok:
        print("FAILED %s" % key)
print("VIEW-POOL-EXIT %s: %d checks, %d failed%s" % (
    "PASSED" if report["success"] else "FAILED", len(report["checks"]),
    sum(not ok for ok in report["checks"].values()), "\n" + report["error"] if "error" in report else ""))
sys.stdout.flush()
if not report["success"]:
    os._exit(1)
