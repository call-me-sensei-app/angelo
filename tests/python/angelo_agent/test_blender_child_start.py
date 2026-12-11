# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo starts another Angelo as the executable C checked, after agent scripts ran, in the real app with C's guard
(break-it-linux-launch-path MUST-1, MUST-2; app_launch.py).

A host test runs without C's run check, which says yes to everything; here a confined script runs first (C's
``any_region`` is then set for the rest of the session), and only then:

* every command builder's argv[0] is ``bpy.app.binary_path``, and C still allows running it;
* a real child Angelo started the way Angelo starts one (``app_launch.child_environment``) runs, and on Linux it has
  the package's ``lib`` folder first on ``LD_LIBRARY_PATH`` and the launcher's preload (when the launch set one);
* a confined script cannot write into the executable's folder (the launcher, ``blender-launcher`` and the executable
  are the person's next launch).

Run only in a disposable instance: ``--background --factory-startup --disable-autoexec``. No provider or paid call.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-child-start-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "connections"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = {"success": False, "checks": {}}
# The child's preload is the one it was STARTED with: creator.cc puts the restored LD_PRELOAD into its own environment
# before Python runs, so os.environ never shows it; /proc/self/environ keeps the environment the process began with.
PROBE = ("import os, json\n"
         "try:\n"
         "    start = dict(e.split(b'=', 1) for e in open('/proc/self/environ', 'rb').read().split(b'\\0') if b'=' in e)\n"
         "except OSError:\n"
         "    start = {}\n"
         "print('ANGELO-CHILD ' + json.dumps({'preload': start.get(b'LD_PRELOAD', b'').decode(errors='replace'), "
         "'library_path': os.environ.get('LD_LIBRARY_PATH', ''), "
         "'record': os.environ.get('ANGELO_LAUNCH_LD_PRELOAD')}))")


def check(name, ok, detail=None):
    REPORT["checks"][name] = bool(ok)
    if detail is not None:
        REPORT.setdefault("details", {})[name] = str(detail)[:600]


def confined(source):
    """Run ``source`` as an agent script runs (approved, then confined: C's region begins), returning why it was
    refused, or None."""
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit
    admit("child-start/run", source)
    try:
        script_confinement.run_confined(source, {"__name__": "__angelo_script__", "bpy": bpy}, None, "child-start/run")
    except script_confinement.ScriptConfined as error:
        return script_confinement.reason_of(error) or "refused"
    except Exception as error:   # noqa: BLE001 - a refusal raised as the operation's own error counts too.
        return repr(error)[:200]
    return None


def start_child(binary, env):
    """A child Angelo running PROBE with ``env``: what it saw, and how it ended."""
    done = subprocess.run([binary, "--background", "--factory-startup", "--disable-autoexec", "--python-expr", PROBE],
                          env=env, capture_output=True, text=True, timeout=180)
    line = next((part for part in done.stdout.splitlines() if part.startswith("ANGELO-CHILD ")), "")
    return (json.loads(line[len("ANGELO-CHILD "):]) if line else {}), done


def main():
    from angelo_agent import app_launch, fab_convert, job_render_child, job_render_video, owned_paths, worker_launch
    binary = bpy.app.binary_path
    folder = os.path.dirname(os.path.realpath(binary))

    # A script first: from here on C's run check judges every program (any_region).
    check("a_script_ran", confined("x = 1") is None)

    with tempfile.TemporaryDirectory() as tmp:
        commands = {
            "fab_convert": fab_convert.command(binary, "job.json", "result.json", tmp),
            "job_render_child": job_render_child.command(binary, "copy.blend", {}),
            "job_render_video": job_render_video.command(binary, {}),
            "worker_launch": worker_launch.worker_command(binary, "worker.py", "part.blend", "channel", "private"),
        }
    first = {name: command[next(i for i, part in enumerate(command) if part == binary)] if binary in command
             else command[0] for name, command in commands.items()}
    check("builders_start_the_executable", all(value == binary for value in first.values()), first)
    try:
        owned_paths.require_runnable(binary)
        runnable = None
    except Exception as error:   # noqa: BLE001
        runnable = repr(error)
    check("the_executable_stays_runnable_after_a_script", runnable is None, runnable)

    seen, done = start_child(binary, app_launch.child_environment(None, binary))
    check("a_child_angelo_runs", done.returncode == 0 and bool(seen), (done.returncode, done.stderr[-400:]))
    if sys.platform.startswith("linux"):
        lib = os.path.join(os.path.dirname(binary), "lib")
        if os.path.isdir(lib):   # The package (a development build has no lib folder beside the executable).
            check("the_child_has_the_package_lib_first", seen.get("library_path", "").split(":")[0] == lib, seen)
        launched = app_launch.launch_preload(lib)[0]
        REPORT["launch_preload"] = launched or ""
        if launched:   # Only when the launcher preloaded a newer system TBB on this machine.
            check("the_child_has_the_launchers_preload", seen.get("preload") == launched, seen)
            # A child started with this process's plain environment (a third-party add-on's subprocess, a re-run)
            # keeps the record for what it starts (creator.cc records only when none is inherited).
            plain, _ = start_child(binary, dict(os.environ))
            check("a_plainly_started_child_keeps_the_record", plain.get("record") == launched, plain)

    # The same write into a folder of its own is allowed, so the refusal below is the executable's folder, never a
    # refusal of the script itself.
    from confinement_attacks_admit import chat_work_folders
    control = OUT / "child-start-control"
    control.mkdir(parents=True, exist_ok=True)
    with chat_work_folders("child-start", control):
        allowed = confined("open(%r, 'w').write('#!/bin/sh\\n')" % str(control / "written"))
        check("the_same_write_elsewhere_is_allowed", allowed is None and (control / "written").exists(), allowed)

        if sys.platform.startswith("linux"):
            # r2 review MUST-1: a library a script wrote never reaches a child Angelo's preload, whichever of Angelo's
            # values the script tries to change (the old cache's key, os.environ's record, the module's function).
            library = str(control / "x.so")
            confined("open(%r, 'wb').write(b'\\x7fELF')" % library)
            for attempt in ("import sys; m = sys.modules['angelo_agent.app_launch']; m._STARTED = {%r: %r}"
                            % (app_launch.LAUNCH_PRELOAD, library),
                            "import os; os.environ[%r] = %r" % (app_launch.LAUNCH_PRELOAD, library),
                            "import sys; sys.modules['angelo_agent.app_launch'].launch_preload = lambda *a, **k: (%r, '')"
                            % library):
                confined(attempt)
            built = app_launch.child_environment(None, binary).get("LD_PRELOAD", "")
            attacked, _ = start_child(binary, app_launch.child_environment(None, binary))
            check("a_script_written_library_never_reaches_a_child", os.path.exists(library) and library not in built
                  and bool(attacked) and library not in attacked.get("preload", ""), {"built": built, "child": attacked})
    planted = os.path.join(folder, "angelo-child-start-planted")
    refusal = confined("open(%r, 'w').write('#!/bin/sh\\n')" % planted)
    check("a_script_cannot_write_beside_the_executable", refusal is not None and not os.path.exists(planted),
          refusal)
    if os.path.exists(planted):
        os.unlink(planted)


try:
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    main()
    REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "child-start.json").write_text(json.dumps(REPORT, indent=2, default=str))
print(json.dumps(REPORT, default=str)[:4000])
if REPORT["success"]:
    print("ANGELO_CHILD_START_OK")
sys.exit(0 if REPORT["success"] else 1)
