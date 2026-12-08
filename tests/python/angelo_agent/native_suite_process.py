# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Running planned native suites (``run_native_suites.plan_suite``): each in its own process group, bounded, killed on
a timeout or Ctrl+C, and classified from its exit, logs, crash files, receipt and marker (stdlib only).

``run_native_suites`` re-exports every name here; its docstring is the contract. One addition, diagnostic only: a
suite still running a minute after it finished (its marker or receipt) has its native stacks sampled once into its
folder and noted at the end of its log; its outcome is classified as before (``native_suite_quit_watch``).

Known limits:
* SIGINT arriving in the narrow window after ``subprocess.Popen`` starts the OS child and before ``_wait`` registers it
  in ``_running`` can escape cleanup.
* If a timed-out suite leader exits between ``wait`` timing out and ``_kill_and_reap``'s ``poll()``, ``_kill_and_reap``
  skips the process-group signal so a surviving same-group descendant can outlive timeout.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

import crash_reports
import native_suite_checks as checks
from native_suite_quit_watch import QuitWatch
import qa_capture_looks

ROOT = Path(__file__).resolve().parents[3]
_running, _running_lock = set(), threading.Lock()
_stopping = 0


def run_plan(plan, launch=subprocess.Popen, reports=None):
    """Run one planned suite to completion and classify the outcome (never raises for suite failures). ``reports``:
    macOS's crash report folder, whose reports for the suite's processes move beside it (``_crash_reports``)."""
    suite, started, clock = plan["suite"], time.time(), time.monotonic()
    status, reasons, code, launched = None, list(plan["preconditions"]), None, False
    if reasons:
        status = "error"
    else:
        with open(plan["log"], "w", encoding="utf-8") as log:
            watch = QuitWatch(plan, started)
            try:
                process = launch(plan["command"], cwd=str(ROOT), env=plan["env"], stdout=log,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **_session_options())
            except OSError as error:
                status = "error"
                reasons.append("launch failed: %s" % error)
            else:
                launched = True
                try:
                    code, timed_out = _wait(process, plan["timeout"], watch)
                except BaseException:
                    _kill_and_reap(process)
                    raise
                if timed_out:
                    status = "timeout"
                    reasons.append("timed out after %.0f s; suite termination attempted" % plan["timeout"])
    duration = time.monotonic() - clock
    if launched:
        watch.write_note()   # Diagnostic only: a sample of a suite that outlived its finish (native_suite_quit_watch).
    leftover = []   # The suite's socket folder (native_suite_paths.suite_cli_runtime), if it outlived the run.
    if plan.get("runtime"):   # Outside the suite's own folder, so removed here and reported if it stays (N4).
        shutil.rmtree(plan["runtime"], ignore_errors=True)
        leftover = [str(plan["runtime"])] if os.path.lexists(plan["runtime"]) else []
    crash_reports_taken = _crash_reports(plan, started, code, status, reports) if launched and reports else []
    if launched:
        if status is None:
            status, exit_reason = checks.describe_exit(code)
            if exit_reason:
                reasons.append(exit_reason)
        reasons += evidence(plan, started, code)
        if status is None and any(reason.startswith("crash") for reason in reasons):
            status = "crashed"
        status = status or ("failed" if reasons else "passed")
    return {"name": suite.name, "class": suite.kind, "mode": "gui" if plan["window"] else "background",
            "serial": bool(suite.serial),
            "status": status, "duration_seconds": round(duration, 3), "exit_code": code, "reasons": reasons,
            "log": str(plan["log"]), "report": str(plan["report"]) if plan["report"] else None,
            "qa_dir": str(plan["qa"]), "command": plan["command"], "crash_logs": plan.get("crash_logs", {}),
            "crash_reports": [item["report"] for item in crash_reports_taken],
            **({"leftover_outside": leftover} if leftover else {})}   # In the run's receipt (summary.json).


def _crash_reports(plan, started, code, status, reports):
    """macOS's reports for the suite's processes, moved beside it and summarised at the end of its log
    (``crash_reports``). A suite that did not pass waits a moment for one still being written."""
    unclean = status is not None or code is None or code != 0
    taken = crash_reports.take(started, Path(plan["directory"]) / "crash-reports", wait=5.0 if unclean else 0.0,
                               reports=reports)
    if taken:
        with open(plan["log"], "a", encoding="utf-8") as log:
            for item in taken:
                log.write("\ncrash report (macOS) %s\n%s\n" % (item["report"], item["summary"]))
    return taken


def _kill_and_reap(process):
    """Kill ``process``'s group (Unix) or tree (Windows) if still running, reap it, and unregister it once exited."""
    try:
        code = process.poll()
        if code is None:
            _kill(process)
            code = process.wait()
        return code
    finally:
        if process.poll() is not None:
            with _running_lock:
                _running.discard(process)


def _wait(process, timeout, watch=None, tick=1.0):
    """The suite's exit code and whether it timed out (then its group is killed). With ``watch`` (a ``QuitWatch``),
    polled about once a ``tick`` while it runs. ``process`` stays in ``_running`` until it has exited and been
    reaped, and any interrupt unwinding ``_wait`` kills and reaps it through ``_kill_and_reap``."""
    with _running_lock:
        _running.add(process)
        stopping = _stopping > 0
    if stopping:
        _kill_and_reap(process)
        raise KeyboardInterrupt
    deadline = time.monotonic() + timeout
    try:
        while True:
            left = deadline - time.monotonic()
            try:
                return process.wait(timeout=max(0.0, min(left, tick) if watch is not None else left)), False
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    return _kill_and_reap(process), True
                if watch is not None:
                    watch.poll(process.pid, deadline - time.monotonic())
    except BaseException:
        _kill_and_reap(process)
        raise
    finally:
        if process.poll() is not None:
            with _running_lock:
                _running.discard(process)


def _session_options(platform=None):
    """Popen options that give a suite its own process group, away from the runner's Ctrl+C."""
    if (sys.platform if platform is None else platform) == "win32":
        # start_new_session is ignored on Windows; a new process group keeps console Ctrl+C from the suite.
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    return {"start_new_session": True}


def _kill(process, platform=None):
    """Terminate the suite group (Unix) or attempt its tree (Windows); detached Unix children need a supervisor."""
    if (sys.platform if platform is None else platform) == "win32":
        # Windows has no process group signal (os.killpg): end the tree under the suite's PID instead.
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            process.kill()  # Only the suite's own process if taskkill was unavailable; harmless after it.
        except OSError:
            pass
        return
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except (ProcessLookupError, PermissionError):
        process.kill()


def evidence(plan, started, code=None):
    """Reasons from logs, crash files (their tails go into the suite's log), the JSON receipt and the marker."""
    suite, reasons = plan["suite"], []
    main_log = ""
    # Its own folder and its profile's (HOME, TMP: a worker's log, a crash file; ``run_native_suites.profile_folder``).
    folders = [plan["directory"]] + [folder for folder in [plan.get("profile")]
                                     if folder is not None and folder != plan["directory"]]
    for path in sorted(path for folder in folders for path in folder.rglob("*.log")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if path == plan["log"]:
            main_log = text
        for finding in checks.scan_log(text):
            reasons.append("%s in %s: %s" % (finding["kind"], path.name, finding["line"]))
    for folder in folders:
        reasons += checks.crash_logs(folder, plan["log"], code, plan.setdefault("crash_logs", {}))
    if suite.report is not None:
        reasons += checks.validate_report(suite.report, plan["report"], started, env=plan["env"])
    if suite.marker and suite.marker not in main_log:
        reasons.append("completion marker %s missing from output" % suite.marker)
    reasons += qa_capture_looks.reasons(plan["qa"], plan.get("expect_language"))
    return reasons


def not_started(plan, why):
    """The result of a suite the run never started (``status`` "refused"), in ``run_plan``'s shape."""
    return {"name": plan["suite"].name, "class": plan["suite"].kind, "mode": "gui" if plan["window"] else "background",
            "serial": bool(plan["suite"].serial),
            "status": "refused", "duration_seconds": 0.0, "exit_code": None, "reasons": [why],
            "log": str(plan["log"]), "report": str(plan["report"]) if plan["report"] else None,
            "qa_dir": str(plan["qa"]), "command": plan["command"], "crash_logs": {}, "crash_reports": []}


def run_all(plans, jobs, launch=subprocess.Popen, progress=print, reports=None, stop=None):
    """Parallel suites first (bounded by ``jobs``), then documented serial suites alone. ``reports``: see
    ``run_plan`` (only the runner's own run passes it; with parallel suites, a report lands beside the suite that
    ended first after it, still kept). ``stop`` (``load_guard.Watch.refusal``) is asked before each suite starts: once
    it gives a refusal, said once on stderr, no further suite starts (each is "refused", not started) and the suites
    already running end as they would."""
    results, total, refusal = {}, len(plans), []
    asking, recording, cancelled = threading.Lock(), threading.Lock(), threading.Event()

    def refused():
        with asking:   # Parallel workers ask one at a time: the watch remembers the owner it last saw.
            if not refusal and stop is not None and (said := stop()):
                refusal.append(said)
                print("\n" + said, end="", file=sys.stderr, flush=True)
            return bool(refusal)

    def run(plan):
        if cancelled.is_set():
            return None
        if refused():
            result = not_started(plan, "not started: another run took this machine's benchmark lock part-way "
                                       "through this run (the refusal above says whose and how to run it in a slot)")
        else:
            result = run_plan(plan, launch, reports)
        if cancelled.is_set():
            return None
        with recording:
            results[plan["suite"].name] = result
            done = len(results)
            progress("[%d/%d] %-7s %8.1fs  %s" % (done, total, result["status"].upper(),
                                                  result["duration_seconds"], result["name"]))
        return result

    parallel = [plan for plan in plans if not plan["suite"].serial]
    serial = [plan for plan in plans if plan["suite"].serial]
    global _stopping
    pool, marked_stopping = None, False
    try:
        if parallel:
            pool = ThreadPoolExecutor(max_workers=max(1, jobs))
            list(pool.map(run, parallel))
            pool.shutdown(wait=True)
            pool = None
        for plan in serial:
            run(plan)
    except BaseException:
        cancelled.set()
        with _running_lock:
            _stopping += 1
            marked_stopping = True
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        kill_running()
        raise
    finally:
        try:
            if pool is not None:
                pool.shutdown(wait=True)
        finally:
            if marked_stopping:
                with _running_lock:
                    _stopping -= 1
    return [results[plan["suite"].name] for plan in plans]


def kill_running():
    """Kill and reap every still-running suite process tracked in ``_running``."""
    with _running_lock:
        processes = list(_running)
    for process in processes:
        _kill_and_reap(process)
