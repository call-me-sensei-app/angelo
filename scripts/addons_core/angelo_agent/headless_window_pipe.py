# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The hidden-window session's pipe from its launcher, and what happens when the launcher is gone and the session
doesn't end (doc/angelo/mcp_headless_window.rst, "Ending").

``read`` queues the launcher's messages for the session's tick; its first line must name the session. When the pipe
ends (the launcher closed it, quit or was killed), ``pipe_end`` is queued and the main loop ends the session as the
launcher would have (stop, save beside the source, quit). That needs the main loop running: a hang after the add-on
registered (another add-on blocking at its own register, a library linked from an unreachable share, a load_post
handler) left a hidden process nobody owned once the client killed its launcher, on macOS and Windows alike (break-it
delta3 SHOULD-1; GHOST's claim watchdog covers only a start that never reaches Python). So ``watch``: from the pipe's
thread, once the pipe ends this process gets what a living launcher gives it to stop, save and quit
(``ORPHAN_SECONDS``: ``headless_window.QUIT_SECONDS + TERMINATE_SECONDS``), then it is ended, unless it is the
person's window by then. The deadline holds after the main loop took the end too: an end that hangs (a save to a
share that stopped answering) is what a living launcher would kill (break-it delta4 NIT-A).

Never after a show: the launcher's ``show`` writes its line and closes the pipe at once, since a shown session no
longer ends with the pipe. A pipe that carried a show line hands the session to the person, and no watch starts,
however long the main loop takes to bring the window up (break-it delta4 SHOULD-A). Ended this way, only the edits up
to its last save are beside the source (saves run as it works on the main thread: none while a card waits or during
the hang itself).
"""

import json
import os
import time

ORPHAN_SECONDS = 65.0   # headless_window.QUIT_SECONDS + TERMINATE_SECONDS (test_native_headless_window_pipe).
ORPHAN_EXIT = 5   # The process's exit code when it ends itself this way.


def read(fd, expected, inbox, shown, seconds=ORPHAN_SECONDS, exit=os._exit, clock=time.monotonic, sleep=time.sleep,
         decide=None, claim=None):
    """Queue the launcher's messages on ``inbox`` until the pipe ends, then ``pipe_end``; then ``watch``, unless the
    pipe handed the session over (a show line ``decide`` accepted: ``headless_window_handover``; a show the session
    rejected, its end already begun, is no hand-over and is not queued). ``shown()``: whether the session is the
    person's window now."""
    handed = False
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as pipe:
            first = True
            for line in pipe:
                try:
                    message = json.loads(line)
                except ValueError:
                    message = None
                if first:
                    first = False
                    if not isinstance(message, dict) or message.get("session") != expected:
                        break   # Not the launcher that started this session: the session ends.
                    continue
                if isinstance(message, dict):
                    if message.get("show"):
                        accepted = decide() if decide is not None else True
                        handed = handed or accepted
                        if not accepted:
                            continue   # Its end goes on; the launcher reads the rejection.
                    inbox.put(message)
    except OSError:
        pass
    inbox.put({"pipe_end": True})
    if handed:
        return False   # The person's window: its launcher let go of it, never ended from here.
    return watch(shown, seconds, exit, clock, sleep, claim)


def watch(shown, seconds=ORPHAN_SECONDS, exit=os._exit, clock=time.monotonic, sleep=time.sleep, claim=None):
    """Give the session ``seconds`` to end as a living launcher would; then, still hidden and with its end claimed
    over any hand-over (``claim``: ``headless_window_handover.claim_end``; Codex 87119c412a9 MUST 1), end this process
    (``exit``). True when it ended it."""
    deadline = clock() + seconds
    while clock() < deadline:
        if shown():
            return False   # The person's window: theirs to quit, never ended from here.
        sleep(max(0.0, min(1.0, deadline - clock())))
    if shown() or (claim is not None and not claim()):
        return False   # A reveal decided first: the person's window, never ended from here.
    print("Angelo: the hidden-window session's launcher is gone and the session did not end within %d s; ending it "
          "(only its edits up to its last save are beside the source)." % seconds, flush=True)
    exit(ORPHAN_EXIT)
    return True
