# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Confined script write refusal, one-click grant card, retry success, and cross-chat isolation in Director.

Default Director startup, Angelo enabled as it starts, two chats, no provider/network/inference:

1. Create an outside folder (outside workspace, temp, open document, derived, named and asset libraries).
2. Chat 1 runs a confined script attempting to write ``proof.txt`` inside that folder -> refused, agent sees no
   folder path, ``proof.txt`` is not created, and Chat 1 receives one person-only amber card offering
   ``"Allow writing in <Folder> for this chat"`` (hidden from models).
3. One synthetic window click (``qa_input.window_click``) on that card's pill records the identity-checked write
   grant for Chat 1 and republishes write roots synchronously.
4. Running the exact same confined script again in Chat 1 succeeds and writes ``proof.txt``.
5. Switching to Chat 2 and running the same confined script attempting to write ``other.txt`` in that same folder
   stays refused (``other.txt`` is not created and Chat 2 gets its own refusal card).

Requires compiled native ``_angelo_guard.set_write_roots`` and ``writes_refused``; fails closed if absent.

Run through ``run_native_suites.py --gui --include test_blender_write_roots_card_gui``; check
``write-roots-card-gui.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import gc
import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-write-roots-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_input  # noqa: E402
from angelo_agent import product_env  # noqa: E402

product_env.clear("DISABLE_DEFAULT_CHAT")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "write-roots-card-gui.json"

# Target folder strictly outside temp and Angelo state (inside the test HOME).
OUTSIDE_DIR = Path(os.path.expanduser("~")) / "angelo-qa-write-roots-target"
SCRIPT = """
try:
    with open(TARGET_FILE, "w", encoding="utf-8") as handle:
        handle.write("ok")
    result = "written"
except OSError as error:
    result = "refused: " + str(error)[:300]
"""
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, started = state["checks"], time.monotonic()


def check(name, ok, detail=None):
    checks[name] = bool(ok)
    if detail is not None:
        state["details"][name] = detail


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == "WINDOW")


def view_state():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def hits():
    return view_state().get("popup_hits", []) + view_state().get("hits", [])


def point(action=None, value=None):
    _, region = chat()
    rect = next((r for r, a, v in hits() if (action is None or a == action) and (value is None or v == value)), None)
    return None if rect is None else qa_input.chat_point(region, rect)


def click(action, value=None):
    from angelo_agent import chat_view
    _, region = chat()
    found = next(((r, a) for r, a, v in hits() if a == action and (value is None or v == value)), None)
    assert found is not None, "control not drawn: %s %s" % (action, value)
    qa_input.window_click(window(), region, found[0], found[1], scale=chat_view.ui_scale())


def refusal_cards(ctrl=None):
    from angelo_agent import write_refusal_notice
    c = ctrl or controller()
    with c.lock:
        return [dict(m) for m in c.state["messages"] if m.get("person_only") is True
                and (m.get("i18n") or [None])[0] in write_refusal_notice.TEMPLATES]


def capture(name):
    chat()[0].tag_redraw()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)


def run_write_script(ctrl, call_name, target_file, *, refresh=True):
    """Run ``SCRIPT`` confined under ``ctrl``'s chat id; ``refresh=False`` calls ``_guard.run_confined`` directly."""
    from angelo_agent import activity_rows, script_confinement, script_errors
    from confinement_attacks_admit import admit
    chat_id = ctrl.state["id"]
    call_key = "%s/%s" % (chat_id, call_name)
    admit(call_key, SCRIPT)
    namespace = {"__name__": "__angelo_script__", "bpy": bpy, "TARGET_FILE": str(target_file)}
    outcome = {"refused": None}
    finish_cb = lambda ns: script_errors.read_back(ns.get("result"))
    try:
        if refresh:
            _, read = script_confinement.run_confined(SCRIPT, namespace, None, call_key, finish=finish_cb)
        else:
            _, read = script_confinement._guard.run_confined(
                SCRIPT, script_confinement.MARK, namespace, call_key, None, finish_cb)
        value = read.get("result") if isinstance(read, dict) else read
        outcome["result"] = "" if value is None else str(value)[:300]
    except script_confinement.ScriptConfined as error:
        outcome["refused"] = str(script_confinement.reason_of(error))[:300]
    except Exception as error:   # noqa: BLE001
        outcome["error"] = repr(error)[:300]
    gc.collect()
    said = outcome.get("refused") or outcome.get("result") or outcome.get("error") or ""
    status = "completed" if outcome.get("result") == "written" else "error"
    if refresh:
        activity_rows.store(ctrl, {"id": call_name, "tool": "angelo_execute_python", "status": status,
                                   "result": {"error": said} if status == "error" else {"result": said}})
    return outcome, said


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
        try:
            capture("failure.png")
        except Exception as failure:   # noqa: BLE001
            state["diagnosis_error"] = repr(failure)
    else:
        state["phase"] = "complete"
        state["success"] = bool(checks) and all(checks.values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_WRITE_ROOTS_CARD_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def go(phase, delay=0.3):
    state["phase"] = phase
    save()
    return delay


def tick():
    try:
        assert time.monotonic() - started < 240, "Write roots card QA timed out in " + state["phase"]
        from angelo_agent import director, row_audience, script_confinement, write_refusal_notice
        phase = state["phase"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return 0.2
            if not wait(lambda: controller() is not None and controller().state.get("id")):
                return 0.2
            guard = script_confinement._guard
            native_ready = guard is not None and hasattr(guard, "set_write_roots") and hasattr(guard, "writes_refused")
            state["details"]["native_write_roots"] = native_ready
            OUTSIDE_DIR.mkdir(parents=True, exist_ok=True)
            for name in ("sync_proof.txt", "proof.txt", "other.txt"):
                (OUTSIDE_DIR / name).unlink(missing_ok=True)
            state["chat1_id"] = controller().state["id"]
            check("native_write_roots_available", native_ready,
                  "Requires compiled native _angelo_guard.set_write_roots and writes_refused")
            if not native_ready:
                finish()
                return None
            from angelo_agent import write_roots
            write_roots.publish_shared(bpy=bpy, force=True)
            write_roots.publish_chat(state["chat1_id"], controller=controller(), bpy=bpy, force=True)
            return go("refuse_chat1")
        if phase == "refuse_chat1":
            target = OUTSIDE_DIR / "proof.txt"
            outcome, said = run_write_script(controller(), "write-1", target)
            state["details"]["chat1_first"] = outcome
            check("chat1_initial_write_refused",
                  (outcome.get("refused") is not None or "refused: " in said) and not target.exists(), outcome)
            check("agent_never_sees_refused_folder", OUTSIDE_DIR.name not in said, said)
            return go("card_chat1")
        if phase == "card_chat1":
            chat()[0].tag_redraw()
            if not wait(lambda: refusal_cards() and point(write_refusal_notice.ALLOW_ACTION)):
                return 0.2
            found = refusal_cards()
            check("refusal_card_appears_person_only",
                  len(found) == 1 and all(row_audience.model_hidden(m) for m in found), found)
            offer_id = found[0].get("write_refusal_id")
            state["offer_id"] = offer_id
            capture("write-roots-1-card.png")
            click(write_refusal_notice.ALLOW_ACTION, offer_id)
            return go("after_grant_click", 0.5)
        if phase == "after_grant_click":
            chat()[0].tag_redraw()
            if not wait(lambda: not point(write_refusal_notice.ALLOW_ACTION, state["offer_id"])):
                return 0.2
            check("grant_button_consumed_after_click", True)
            capture("write-roots-2-granted.png")
            # Verify synchronous native publication from the click handler directly (no pre-script refresh).
            sync_target = OUTSIDE_DIR / "sync_proof.txt"
            sync_outcome, _sync_said = run_write_script(controller(), "write-sync", sync_target, refresh=False)
            state["details"]["chat1_sync_after_click"] = sync_outcome
            check("chat1_grant_published_synchronously_by_click",
                  sync_outcome.get("result") == "written" and sync_target.is_file()
                  and sync_target.read_text() == "ok", sync_outcome)
            # Then exercise the ordinary retry path through script_confinement.run_confined.
            target = OUTSIDE_DIR / "proof.txt"
            outcome, _said = run_write_script(controller(), "write-2", target)
            state["details"]["chat1_retry"] = outcome
            check("chat1_retry_succeeds_after_grant",
                  outcome.get("result") == "written" and target.is_file() and target.read_text() == "ok", outcome)
            bpy.ops.angelo.new_chat()
            return go("chat2_check", 0.5)
        if phase == "chat2_check":
            if not wait(lambda: controller().state.get("id") and controller().state["id"] != state["chat1_id"]):
                return 0.2
            from angelo_agent import write_roots
            write_roots.publish_chat(controller().state["id"], controller=controller(), bpy=bpy, force=True)
            other_target = OUTSIDE_DIR / "other.txt"
            outcome, said = run_write_script(controller(), "write-3", other_target)
            state["details"]["chat2_attempt"] = outcome
            check("chat2_stays_refused",
                  (outcome.get("refused") is not None or "refused: " in said) and not other_target.exists(), outcome)
            if not wait(lambda: refusal_cards()):
                return 0.2
            capture("write-roots-3-chat2-refused.png")
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return 0.2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=0.5, persistent=True)
