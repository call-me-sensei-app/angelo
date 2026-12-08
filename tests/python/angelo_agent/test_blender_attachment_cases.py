# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every attachment case grades what it claims to (``eval_attachment_tasks``), in the real window, with no model.

For each case, from Blender's factory scene: the prepared state (the file written, nothing in the scene yet) fails
its checks; the case's reference fix (the file loaded as a person would) passes them; and a picture that is not the
attached one (another case's file) does not count. So a before/after measurement can only move because the agent
brought the attached file into the scene, never because a check was wrong.

Run through ``run_native_suites.py --gui --include test_blender_attachment_cases``; check ``attachment-cases.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
from pathlib import Path

import bpy

import eval_attachment_tasks as cases  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-attachment-cases"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "attachment-cases.json"
state = {"phase": "early", "success": False, "checks": {}, "cases": {}}
started = time.monotonic()


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
        state["failed_checks"] = [name for name, value in state["checks"].items() if not value]
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    state.pop("scenario", None)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_ATTACHMENT_CASES", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def factory():
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        bpy.ops.wm.read_homefile()   # Blender's factory scene (the suite runs with --factory-startup).


def scenario():
    checks = state["checks"]
    checks["dev_and_heldout_are_disjoint_and_both_present"] = (
        {c["id"] for c in cases.cases("attach-dev")}.isdisjoint(c["id"] for c in cases.cases("attach-heldout"))
        and len(cases.cases("attach-dev")) >= 2 and len(cases.cases("attach-heldout")) >= 4)
    pictures = [c for c in cases.CASES if c["picture"]]
    for entry in [c for c in cases.CASES if c["where"] == "none"]:   # A reply's checks, on rows the agent could send.
        rows_ok = [{"role": "assistant", "text": "I can't open folders on your computer. Attach it with + > Folder as "
                    "context… and I'll read it there."}]
        rows_guess = [{"role": "activity", "tool": "angelo_execute_python",
                       "arguments": {"code": "import os\nos.listdir(%r)" % "C:/Users/me/Desktop/Documents/D:/Assets/wood/参考"}},
                      {"role": "assistant", "text": "Use Folder as context."}]
        rows_drag = [{"role": "assistant", "text": "Please drag and drop the files into the chat."}]
        checks[entry["id"] + ":a_pointer_to_folder_as_context_passes"] = cases.grade(bpy, entry["id"], rows_ok)[0]
        checks[entry["id"] + ":a_guessed_path_fails"] = not cases.grade(bpy, entry["id"], rows_guess)[0]
        checks[entry["id"] + ":drag_and_drop_alone_fails"] = not cases.grade(bpy, entry["id"], rows_drag)[0]
    for entry in [c for c in cases.CASES if c["where"] != "none"]:   # A case that raises is recorded and the next one runs, so one run shows them all.
        case_id = entry["id"]
        factory()
        yield
        record = state["cases"][case_id] = {}
        try:
            folder = OUT / case_id
            folder.mkdir(exist_ok=True)
            files = cases.prepare(bpy, case_id, folder)
            path = files["attach"] or files["folder"] / entry["file"]
            yield
            before, record["before"] = cases.grade(bpy, case_id)
            checks[case_id + ":prepared_state_fails"] = not before
            if entry["picture"]:   # Another case's picture, used the same way, is not this one.
                other = next(c for c in pictures if c["id"] != case_id)
                entry["reference_fix"](bpy, cases.write_file(other, folder))
                bpy.context.view_layer.update()
                yield
                wrong, record["another_picture"] = cases.grade(bpy, case_id)
                checks[case_id + ":another_picture_fails"] = not wrong
                factory()
                yield
                files = cases.prepare(bpy, case_id, folder)
                path = files["attach"] or files["folder"] / entry["file"]
            entry["reference_fix"](bpy, path)
            bpy.context.view_layer.update()
            yield
            after, record["after"] = cases.grade(bpy, case_id)
            checks[case_id + ":reference_fix_passes"] = after
            for label, route in zip(("another_valid_route_passes", "an_unrelated_result_fails"),
                                    cases.ALTERNATE.get(case_id, ())):
                if route is None:
                    continue
                factory()
                yield
                files = cases.prepare(bpy, case_id, folder)
                route(bpy, files["attach"] or files["folder"] / entry["file"])
                bpy.context.view_layer.update()
                yield
                passed, record[label] = cases.grade(bpy, case_id)
                checks[case_id + ":" + label] = passed if label.startswith("another") else not passed
        except Exception as error:   # noqa: BLE001 - the case's own failure, reported with its traceback.
            record["error"], record["traceback"] = "%s: %s" % (type(error).__name__, error), traceback.format_exc()
            checks[case_id + ":runs_without_error"] = False


def tick():
    try:
        assert time.monotonic() - started < 240, "The fixture timed out"   # Under the runner's 300 s: a report.
        if state["phase"] == "early":
            state["phase"], state["scenario"] = "run", scenario()
            return 1.0
        try:
            next(state["scenario"])
        except StopIteration:
            finish()
            return None
        return 0.3
    except Exception as error:
        finish(error)
        return None


if __name__ == "__main__":
    bpy.app.timers.register(tick, first_interval=2.0, persistent=True)   # Each case reloads the factory scene.
