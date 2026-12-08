# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windows attachment handoff in the live chat, using generated local files."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import traceback
from pathlib import Path

import bpy

assert sys.platform == "win32", "The attachment receipt requires Windows"
from test_blender_team_library import (  # noqa: E402
    OUT, check, override, qa_boot, require_full_feature_importers, state, ui, window, write_receipt,
)
from angelo_agent import console  # noqa: E402
from native_suite_manifest import WINDOWS_ATTACHMENT_FAULT_HOOKS  # noqa: E402
import qa_input  # noqa: E402
from team_library_import_clicks import exercise  # noqa: E402
from team_library_windows_fixture import AttachmentQA, exercise_folder  # noqa: E402

REPORT = OUT / "team-attachment-windows-qa.json"
FAULT_OPTION = "ANGELO_QA_REQUIRE_ONE_FILE_ENCODE_FAILURE"


def steps():
    from _bpy import _angelo_undo as undo

    mode = os.environ.get(FAULT_OPTION, "0")
    hooks = {name: callable(getattr(undo, name, None)) for name in WINDOWS_ATTACHMENT_FAULT_HOOKS}
    faults = state["one_file_fault_injection"] = {"mode": mode, "hooks": hooks, "status": "not_requested"}
    assert mode in {"0", "1"}, "%s must be 0 or 1" % FAULT_OPTION
    run_faults = mode == "1"
    if run_faults:
        missing = [name for name, available in hooks.items() if not available]
        faults["status"] = "missing_hooks" if missing else "pending"
        assert not missing, "Compile WITH_GTESTS for one-file fault acceptance. Missing: " + ", ".join(missing)

    require_full_feature_importers()
    check("windows_full_feature_importers_available", True)
    qa = AttachmentQA(OUT, state, check, window)
    yield from qa.until(lambda: qa_boot.started())
    if not any(console.is_chat(area) for area in window().screen.areas):
        with override():
            assert bpy.ops.angelo.open_chat(side='RIGHT') == {'FINISHED'}
    yield from qa.until(lambda: any(console.is_chat(area) for area in window().screen.areas))
    controller = ui.get_controller()
    check("windows_attachment_has_no_connected_provider", controller.provider is None and not ui.connection_available())
    with qa.record_draws():
        state["phase"] = "team_attachment"
        yield from exercise(qa, controller, windows_attachment=True, run_faults=run_faults)
        if run_faults:
            faults["status"] = "executed"
        state["phase"] = "folder_attachment"
        controller = ui.get_controller()
        yield from exercise_folder(qa, controller)
        controller.busy = False
    state["provider_started"] = any(c.provider is not None for c in ui._controllers.values())
    check("windows_attachment_never_starts_provider", not state["provider_started"])


def tick(progress):
    try:
        next(progress)
        return .2
    except StopIteration:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    except Exception as error:  # Record the failure and the checks reached so far.
        state.update(phase="failed", error=str(error), traceback=traceback.format_exc())
        print(state["traceback"], flush=True)
    write_receipt(REPORT, "ANGELO_TEAM_ATTACHMENT_WINDOWS_GUI")
    return None


state.update(suite=Path(__file__).stem, platform=sys.platform,
             fixture="Windows attachment handoff with in-process Team item and native file sharing",
             binary={"path": bpy.app.binary_path, "build_hash": bpy.app.build_hash.decode(),
                     "version": bpy.app.version_string})
bpy.context.preferences.use_preferences_save = False
progress = steps()
bpy.app.timers.register(qa_boot.gated(qa_input.after_clicks(lambda: tick(progress))),
                        first_interval=1, persistent=True)  # Across checkpoint recovery.
