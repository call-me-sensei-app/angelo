# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The hidden-window session's warden: a small process of its own that ends a hidden session its launcher left
behind, when the session can't end itself (doc/angelo/mcp_headless_window.rst, "Ending"). No bpy.

The session's own orphan watch (``headless_window_pipe.watch``) runs on a thread of the app: it needs the app's
Python lock. A native call that blocks while holding it (a library read from a share that stopped answering, say)
starves that thread, and nothing ended the hidden process once its launcher was gone (Codex b54b5e18e7b MUST 5). The
launcher therefore starts this warden beside the app (``HiddenWindow._open``), out of the client's job as the app is.
It shares nothing with the app but the lock record:

* while the launcher runs, it only waits (the launcher's ``close`` ends the session);
* once the launcher is gone, it gives the session what a living launcher would to end itself (the app's own
  deadline, ``headless_window_pipe.ORPHAN_SECONDS``, plus ``GRACE``, so the app's watch, which says why, goes first);
* then, if the lock record still names the session held by that very process (``headless_window_lock.live_session``),
  it ends it through the session's checked ``KILL`` (``headless_window_signal``: on Windows the start identity is
  checked on the handle it terminates). A session that became the person's window has no session in its record, and
  one whose show the app accepted has its hand-over decision written (``headless_window_handover``): the warden lets
  either go and exits, as it does once the app has ended.

The launcher's own identity is its start time (``process_identity.started``), so a reused pid never reads as the
launcher still running; an unreadable one counts as gone, and the record check still decides.
"""

import json
import sys
import time

POLL = 1.0
GRACE = 10.0   # After the app's own deadline: the app's watch ends it first, with its reason in its log.
# How the launcher runs it: its own bundled Python, isolated, the add-on folder on the path (as angelo_mcp.py does).
COMMAND = ("import sys; sys.path.insert(0, sys.argv[1]); from angelo_agent.headless_window_warden import main; "
           "sys.exit(main(sys.argv[2]))")


def run(facts, started, live, end, clock=time.monotonic, sleep=time.sleep, orphan_seconds=None, handed=None):
    """Watch one session (``facts``: launcher and app pids and starts, state folder, session, binary). Returns what
    happened: ``ended`` (the app ended), ``let_go`` (the person's window, or not this session), ``killed``."""
    if orphan_seconds is None:
        from .headless_window_pipe import ORPHAN_SECONDS as orphan_seconds
    launcher, child = (facts["launcher_pid"], facts["launcher_start"]), (facts["pid"], facts["start"])

    def running(process):
        return process[1] is not None and started(process[0]) == process[1]

    def ours():   # Still that hidden session, and not handed to the person (its show accepted: never ended here).
        if handed is not None and handed():
            return False
        return live(facts["state"], facts["session"], facts["pid"], facts["binary"])
    seen = False
    while running(launcher):
        if not running(child):
            return "ended"
        now_ours = ours()
        if seen and not now_ours:
            return "let_go"   # Shown: the person's window, never ended from here.
        seen = seen or now_ours
        sleep(POLL)
    deadline = clock() + orphan_seconds + GRACE
    while clock() < deadline:
        if not running(child):
            return "ended"
        if handed is not None and handed():
            return "let_go"
        sleep(min(POLL, max(0.0, deadline - clock())))
    if not running(child):
        return "ended"
    if not ours():
        return "let_go"
    print("Angelo warden: the hidden-window session's launcher is gone and the session did not end within %d s; "
          "ending it (only its edits up to its last save are beside the source)." % (orphan_seconds + GRACE),
          flush=True)
    end(facts["pid"], facts["session"], facts["start"])
    return "killed"


def main(argument):
    """Entry point (``COMMAND``): ``argument`` is the facts as JSON. Exit 0 whatever happened, 2 on bad facts."""
    try:
        facts = json.loads(argument)
        int(facts["pid"]), int(facts["launcher_pid"]), str(facts["session"])
    except (ValueError, KeyError, TypeError):
        print("Angelo warden: unreadable facts; nothing to watch.", file=sys.stderr)
        return 2
    from . import headless_window_handover, headless_window_lock, headless_window_signal, process_identity

    def end(pid, session, start):   # Only if this end holds over a show the app may accept now (claim_end).
        if headless_window_handover.claim_end(facts["state"], session):
            headless_window_signal.send(pid, headless_window_signal.KILL, session, start=start)
    def handed():
        return headless_window_handover.read(facts["state"], facts["session"]) == headless_window_handover.ACCEPTED
    print("Angelo warden:", run(facts, process_identity.started, headless_window_lock.live_session, end,
                                handed=handed), flush=True)
    return 0


def command(python, addons, facts):
    """The warden's command line: ``python`` (the launcher's own), the add-on folder's parent, the facts."""
    return [str(python), "-I", "-c", COMMAND, str(addons), json.dumps(facts, sort_keys=True)]
