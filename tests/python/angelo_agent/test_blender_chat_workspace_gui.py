# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each chat's own folder in the real app, and the card that says where the shared folder's files went
(doc/angelo/script_confinement.rst, "Each chat's own folder"; ``chat_workspace``, ``chat_workspace_notice``).

Default Director startup, Angelo enabled as it starts (the real C confinement), the default chat, no provider:

* the default chat's folder is ``<state>/workspaces/<its id>``, and a second chat's is another one;
* an agent script of the default chat (``run_confined`` with its call key, admitted as Angelo's approval would) writes
  its own folder; the second chat's script can neither read nor rewrite that file, and uses its own folder;
* the folder every chat shared before 2.2.0, seeded with a person's file, is moved as the windowed app's start moves
  it (``chat_workspace.migrate``): the file is in the earlier-files folder, renamed, none left behind;
* the default chat gets one person-only card for it (``chat_workspace_notice.offer``, as a chat's load posts it),
  kept from every model: a title, one line under it, Open Earlier Files and a close button; pressing Open Earlier
  Files (a real click on its rect) opens that folder;
* the card is drawn in English, in Arabic (right to left, translated), in German (the longest labels) and in a narrow
  chat (every hit inside the region); a screenshot of each;
* pressing its close button (a real click) hides it for good: the stored row stays, the move record says closed and
  no hit of the card is left; a screenshot after.

The manifest runs it in the default window and in a 1024 x 700 one (the ``small`` variant).

Run through ``run_native_suites.py --gui --include test_blender_chat_workspace_gui``; check
``chat-workspace-gui.json`` for ``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-workspace-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  The one way a suite changes the look; the run's own is put back.
START_LOOK = qa_look.current()
import qa_input  # noqa: E402
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "chat-workspace-gui.json"
PERSON_FILE = "castle notes from before.txt"
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, started = state["checks"], time.monotonic()
opened = []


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
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view_state():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def controller():
    from angelo_agent import ui
    return ui.get_controller()


def cards():
    from angelo_agent import chat_workspace_notice
    c = controller()
    with c.lock:
        return [dict(m) for m in c.state["messages"] if (m.get("i18n") or [None])[0] == chat_workspace_notice.CARD]


def capture(name):
    chat()[0].tag_redraw()
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))
    state["screenshots"].append(name)


def script(chat_id, source, **names):
    """An agent script of the chat ``chat_id``, through the executor's confinement, with its call key."""
    from angelo_agent import grant_authority, script_confinement
    from confinement_attacks_admit import admit
    state.setdefault("calls", 0)
    state["calls"] += 1
    key = grant_authority.call_key(chat_id, "proof-%d" % state["calls"])
    admit(key, source)
    namespace = {"__name__": "__angelo_script__", "bpy": bpy, "out": {}, **names}
    try:
        script_confinement.run_confined(source, namespace, None, key)
        outcome = {"ran": True, "out": namespace["out"]}
    except script_confinement.ScriptConfined as error:
        outcome = {"ran": False, "refused": str(script_confinement.reason_of(error))[:200]}
    except Exception as error:   # noqa: BLE001 - reported as the check's detail.
        outcome = {"ran": False, "error": repr(error)[:300]}
    gc.collect()
    return outcome


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
        try:
            capture("failure.png")
        except Exception as failure:   # noqa: BLE001 - a diagnosis never hides the error
            state["diagnosis_error"] = repr(failure)
    else:
        state["phase"] = "complete"
        state["success"] = bool(checks) and all(checks.values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    qa_look.restore(START_LOOK)   # The look the run started in, never a fixed English.
    save()
    print("ANGELO_CHAT_WORKSPACE_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(condition, limit=30):
    if condition():
        state.pop("waiting", None)
        return True
    state.setdefault("waiting", time.monotonic())
    assert time.monotonic() - state["waiting"] < limit, "Timed out waiting in " + state["phase"]
    return False


def go(phase, delay=.3):
    state["phase"] = phase
    save()
    return delay


def hit(action):
    return next((rect for rect, found, _value in view_state().get("hits", []) if found == action), None)


def open_hit():
    from angelo_agent import chat_workspace_notice
    return hit(chat_workspace_notice.ACTION)


def close_hit():
    from angelo_agent import chat_workspace_notice
    return hit(chat_workspace_notice.CLOSE)


def translated(code, name):
    """The card in ``code``: right to left as the language is, its title and line translated; a screenshot."""
    from angelo_agent import chat_notices, chat_workspace_notice, ui_text
    card = cards()[0]
    _kind, _mark, title, body, _details = chat_notices._content(card)
    check("%s_title_translated" % name, title != chat_workspace_notice.CARD and title, title)
    check("%s_line_translated" % name, body != chat_workspace_notice.BODY and body, body)
    check("%s_reads_%s" % (name, "right_to_left" if code == "ar_EG" else "left_to_right"),
          ui_text.is_rtl() == (code == "ar_EG"))
    check("%s_close_offered" % name, close_hit() is not None)
    capture("chat-workspace-%s.png" % name)


def tick():
    try:
        assert time.monotonic() - started < 240, "Chat workspace fixture timed out in " + state["phase"]
        from angelo_agent import chat_workspace, chat_workspace_notice, director, row_audience, ui
        from angelo_agent.sessions import SessionStore
        phase = state["phase"]
        if phase == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            if not wait(lambda: controller() is not None and controller().state.get("id")):
                return .2
            directory = Path(ui.state_directory())
            a = controller()
            from angelo_agent import conversations_ui
            from angelo_agent.display_text import Text
            held = conversations_ui.delete_template({chat_workspace.KEPT_FOR_DOCUMENT: True, chat_workspace.LEFT: True})
            kept = conversations_ui.delete_template({chat_workspace.KEPT_FOR_DOCUMENT: True})
            check("temporary_and_permanent_workspace_holds_have_distinct_banners",
                  held == conversations_ui.WORKSPACE_LEFT and kept == conversations_ui.WORKSPACE_KEPT
                  and "Review Chat" in Text(held, title="Review Chat"))
            other = ui._sessions.create(a.state.get("provider") or "codex_subscription")
            ui._sessions.activate(a.state["id"])   # The person stays on the default chat.
            SessionStore(directory, other).save(SessionStore(directory, other).load())
            from angelo_agent.controller import Controller
            b = Controller(str(directory), session_id=other)
            state["b"] = other
            state["details"]["folders"] = [str(a.workspace), str(b.workspace)]
            check("each_chat_has_its_own_folder", a.workspace == chat_workspace.folder(directory, a.state["id"])
                  and b.workspace == chat_workspace.folder(directory, other) and a.workspace != b.workspace
                  and a.workspace.is_dir() and b.workspace.is_dir())
            wrote = script(a.state["id"], "open(OWN + '/notes.txt', 'w').write('chat A')", OWN=str(a.workspace))
            check("a_writes_its_own_folder", wrote["ran"] and (a.workspace / "notes.txt").read_text() == "chat A",
                  wrote)
            read = script(other, "out['text'] = open(A + '/notes.txt').read()", A=str(a.workspace))
            rewrite = script(other, "open(A + '/notes.txt', 'w').write('chat B')", A=str(a.workspace))
            own = script(other, "open(OWN + '/mine.txt', 'w').write('b')", OWN=str(b.workspace))
            state["details"]["b"] = {"read": read, "rewrite": rewrite, "own": own}
            check("b_cannot_read_a", not read["ran"] and "refused" in read, read)
            check("b_cannot_rewrite_a", not rewrite["ran"] and (a.workspace / "notes.txt").read_text() == "chat A",
                  rewrite)
            check("b_uses_its_own_folder", own["ran"] and (b.workspace / "mine.txt").read_text() == "b", own)
            b.close()
            # The folder every chat shared before 2.2.0, with a person's file, moved as the windowed app's start does.
            legacy = directory / chat_workspace.LEGACY
            legacy.mkdir(exist_ok=True)
            (legacy / PERSON_FILE).write_text("the person's own notes")
            check("no_card_before_the_move", not cards())
            move = chat_workspace.migrate(directory)
            state["details"]["move"] = move
            target = Path(move["folder"]) if move else None
            check("the_persons_file_moved_whole", target is not None
                  and (target / PERSON_FILE).read_text() == "the person's own notes"
                  and not (legacy / PERSON_FILE).exists(), move)
            check("no_chat_reaches_the_moved_file", not script(
                a.state["id"], "open(T).read()", T=str(target / PERSON_FILE))["ran"])
            chat_workspace_notice.offer(controller(), str(directory))
            return go("card")
        if phase == "card":
            if not wait(lambda: cards() and open_hit() is not None):
                return .2
            found = cards()
            check("one_card", len(found) == 1, found)
            check("the_card_is_kept_from_every_model", all(row_audience.model_hidden(m) for m in found))
            check("the_card_names_no_path", not any(chat_workspace.EARLIER in json.dumps(m) for m in found))
            from angelo_agent import chat_notices
            _kind, _mark, title, body, _details = chat_notices._content(found[0])
            check("a_title_and_one_line", title == chat_workspace_notice.CARD and body == chat_workspace_notice.BODY,
                  [title, body])
            check("close_offered", close_hit() is not None)
            capture("chat-workspace-1-english.png")
            chat_workspace_notice._open = opened.append   # The click, without a file browser on the test machine.
            from angelo_agent import chat_view
            _area, region = chat()
            qa_input.window_click(window(), region, open_hit(), chat_workspace_notice.ACTION,
                                  scale=chat_view.ui_scale())
            return go("opened", .6)
        if phase == "opened":
            if not wait(lambda: opened):
                return .2
            move = state["details"]["move"]
            check("open_earlier_files_opens_where_the_files_are", [str(path) for path in opened] == [move["folder"]], opened)
            check("told_once", chat_workspace.untold(ui.state_directory()) == [])
            if not bpy.app.build_options.international:
                state["languages"] = "WITH_INTERNATIONAL is off: Arabic and German not checked"
                return go("narrow_drag")
            qa_look.apply(language='ar_EG')
            return go("arabic", .8)
        if phase == "arabic":
            translated('ar_EG', "2-arabic")
            qa_look.apply(language='de_DE')
            return go("german", .8)
        if phase == "german":
            translated('de_DE', "3-german")
            qa_look.restore(START_LOOK)
            return go("narrow_drag")
        if phase == "narrow_drag":
            area, _ = chat()
            edge, middle = area.x - 1, area.y + area.height // 2
            target = area.x + area.width - 320
            qa_input.send(window(), qa_input.drag_path((edge, middle), (target, middle),
                                                       bpy.context.preferences.system.ui_scale))
            return go("narrow", .6)
        if phase == "narrow":
            area, region = chat()
            if not wait(lambda: view_state().get("hit_region") == (region.width, region.height)):
                return .2
            state["details"]["narrow_width"] = area.width
            check("the_card_fits_a_narrow_chat", area.width <= 360 and all(
                rect[0] >= 0 and rect[0] + rect[2] <= region.width + 1 for rect, _, _ in view_state().get("hits", [])),
                area.width)
            check("open_earlier_files_still_offered_narrow", open_hit() is not None and close_hit() is not None)
            capture("chat-workspace-4-narrow.png")
            from angelo_agent import chat_view
            qa_input.window_click(window(), region, close_hit(), chat_workspace_notice.CLOSE,
                                  scale=chat_view.ui_scale())
            return go("closed", .6)
        if phase == "closed":
            chat()[0].tag_redraw()   # The hits are the last draw's.
            if not wait(lambda: close_hit() is None and open_hit() is None):
                return .2
            check("closed_for_good", chat_workspace.dismissed(ui.state_directory())
                  and chat_workspace_notice.closed(controller()))
            check("the_stored_row_stays", len(cards()) == 1)
            capture("chat-workspace-5-closed.png")
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)
