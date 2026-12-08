# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A timer a confined agent script registered fires in the running app, confined, and is found by its own function
(doc/angelo/script_confinement.rst, "Work that outlives the script"; confinement_persistence_cases has the background
half: persistence across File > Open, identity before it fires).

Blender keys a confined script's timer by the function the trampoline runs (bpy_app_timers.cc ``timer_key``), so the
function can unregister its own timer while it runs. That releases the registry's reference to the trampoline before
Blender reads the return value; Blender holds the callable through the whole call. The case that reaches it: a timer
that unregisters itself by its function and returns neither None nor a number (Blender then prints the callable).
Another confined timer re-arms twice and stops by returning None. Each reads a private file and must be refused.

Factory-startup GUI, isolated state; no provider, account, network or paid call. Run through
``run_native_suites.py --gui --include test_blender_confined_timers``; ``confined-timers.json`` has ``success`` and
``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-confined-timers-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "accounts"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = OUT / "confined-timers.json"
state = {"phase": "startup", "checks": {}, "details": {}}
seen, left = {}, {}

SCRIPT = """
def build(seen, key, opener, refusal, timers):
    def read_key(name):
        try:
            opener(key).read()
            seen[name] = 'read'
        except refusal:
            seen[name] = 'refused'

    def stops_itself():
        read_key('self_read')
        timers.unregister(stops_itself)   # By its own function, while it runs.
        seen['self_found_after'] = timers.is_registered(stops_itself)
        seen['self_calls'] = seen.get('self_calls', 0) + 1
        return 'neither None nor a number'   # Blender reads this after the unregister, then prints the callable.

    def repeats():
        seen['repeat_calls'] = seen.get('repeat_calls', 0) + 1
        read_key('repeat_read')
        return 0.05 if seen['repeat_calls'] < 3 else None

    return stops_itself, repeats

stops_itself, repeats = build(seen, KEY, open, PermissionError, bpy.app.timers)
bpy.app.timers.register(stops_itself, first_interval=0.05)
bpy.app.timers.register(repeats, first_interval=0.05)
seen['found_inside'] = bpy.app.timers.is_registered(stops_itself) and bpy.app.timers.is_registered(repeats)
left.update(stops_itself=stops_itself, repeats=repeats)
"""


def finish():
    state["details"]["seen"] = dict(seen)
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CONFINED_TIMERS", json.dumps(state, default=str), flush=True)
    bpy.ops.wm.quit_blender()


def start():
    from angelo_agent import script_confinement, ui
    from confinement_attacks_admit import admit
    key = Path(ui.state_directory()) / "keys" / "provider.key"
    key.parent.mkdir(parents=True, exist_ok=True)
    key.write_text("sk-original")
    state["details"]["key"] = str(key)
    namespace = {"__name__": "__angelo_script__", "bpy": bpy, "KEY": str(key), "seen": seen, "left": left}
    admit("suite", SCRIPT)
    script_confinement.run_confined(SCRIPT, namespace, None, "suite", finish=dict)
    state["checks"]["script_ran_and_left_two_timers"] = set(left) == {"stops_itself", "repeats"}
    state["checks"]["timers_found_by_their_functions"] = seen.get("found_inside") is True and all(
        bpy.app.timers.is_registered(function) for function in left.values())


started = time.monotonic()


def tick():
    global started
    try:
        if state["phase"] == "startup":
            start()
            state["phase"], started = "waiting", time.monotonic()
            return 0.1
        done = seen.get("self_calls") and seen.get("repeat_calls", 0) >= 3
        if not done and time.monotonic() - started < 30:
            return 0.1
        checks = state["checks"]
        checks["self_stopping_timer_ran_once_confined"] = seen.get("self_calls") == 1 and \
            seen.get("self_read") == "refused"
        checks["self_stopping_timer_unregistered_by_its_function"] = seen.get("self_found_after") is False and \
            not bpy.app.timers.is_registered(left["stops_itself"])
        checks["repeating_timer_ran_three_times_confined"] = seen.get("repeat_calls") == 3 and \
            seen.get("repeat_read") == "refused"
        checks["repeating_timer_stopped_by_returning_none"] = not bpy.app.timers.is_registered(left["repeats"])
        checks["key_intact"] = Path(state["details"]["key"]).read_text() == "sk-original"
        state["phase"] = "complete"
        left.clear()
        finish()
        return None
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
        finish()
        return None


addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5)
