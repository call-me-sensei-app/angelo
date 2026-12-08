# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An editor Undo in a running window asks the one document-replacement gate (BKE_angelo_document_replacement.hh)
before it tears anything down (Codex r7 of AUD-PB-01): while an ownership span holds the document, Undo is refused
with the gate's words, its pre handler never runs and the document keeps its state; once the span closes, the same
Undo runs (its handler too) and the document steps back. A refused Undo also keeps the operator history (Codex r8).

Factory-startup GUI, isolated state; no provider, account, network or paid call. Run through
``run_native_suites.py --gui --include test_blender_document_gate_gui``; ``document-gate-gui.json`` has ``success`` and
``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import _bpy
import addon_utils
import bpy

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-document-gate-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "accounts"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = OUT / "document-gate-gui.json"
state = {"phase": "startup", "checks": {}, "details": {}}
pre_calls = []


def finish():
    state["success"] = state["phase"] == "complete" and len(state["checks"]) == 2 and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DOCUMENT_GATE_GUI", json.dumps(state, default=str), flush=True)
    bpy.ops.wm.quit_blender()


def undo_pre(*_args):
    pre_calls.append(True)


def undo(window):
    """The editor's Undo, as a person's Ctrl+Z runs it in the window: its result, or the words it raised."""
    with bpy.context.temp_override(window=window):
        try:
            return sorted(bpy.ops.ed.undo())
        except RuntimeError as error:
            return str(error)


def run():
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    with bpy.context.temp_override(window=window):
        scene["qa_gate"] = 1
        bpy.ops.ed.undo_push(message="QA gate one")
        scene["qa_gate"] = 2
        bpy.ops.ed.undo_push(message="QA gate two")
        # Called with undo (the positional True), as a person's click: its own undo step and an operator-history entry.
        bpy.ops.mesh.primitive_cube_add('EXEC_DEFAULT', True, location=(4, 0, 0))
        added = bpy.context.active_object.name
    history = len(bpy.context.window_manager.operators)
    bpy.app.handlers.undo_pre.append(undo_pre)
    try:
        owner = _bpy._angelo_id_ownership_begin()   # As a wrapped call holds it.
        try:
            refused = undo(window)
            held = window.scene.get("qa_gate")
            ran_pre = len(pre_calls)
            kept = len(bpy.context.window_manager.operators)
        finally:
            _bpy._angelo_id_ownership_end(owner)
        state["details"].update(refused=refused, held=held, pre_while_held=ran_pre, history=history, kept=kept)
        state["checks"]["undo_refused_before_any_teardown"] = (
            isinstance(refused, str) and "replace the open file" in refused and held == 2 and ran_pre == 0
            and history > 0 and kept == history)
        done = undo(window)
        stepped = window.scene.get("qa_gate")   # The cube's own step is undone first: the property is still 2.
        gone = added not in bpy.data.objects
        state["details"].update(after=done, stepped=stepped, gone=gone, pre_after=len(pre_calls))
        state["checks"]["undo_runs_once_the_span_closes"] = (
            done == ["FINISHED"] and stepped == 2 and gone and len(pre_calls) == 1)
    finally:
        bpy.app.handlers.undo_pre.remove(undo_pre)


def tick():
    try:
        run()
        state["phase"] = "complete"
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
    finish()
    return None


addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5)
