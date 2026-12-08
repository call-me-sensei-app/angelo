# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher's tools for Angelo without its window (doc/angelo/mcp_headless_window.rst), mixed into
``external_mcp.Server`` beside ``AgentTools``: ``angelo_open_file`` starts a hidden-window Angelo on a file
(``headless_window.HiddenWindow``), ``angelo_file_status`` / ``angelo_close_file`` / ``angelo_show`` /
``angelo_answer_approval`` (decline only) act on it; every other agent tool then reaches it as it reaches a window.
Pure standard library."""

import json
import threading

HIDDEN_NAMES = frozenset({"angelo_open_file", "angelo_file_status", "angelo_close_file", "angelo_show",
                          "angelo_answer_approval"})
DECLINE_SECONDS, DECLINE_PAUSE = 10.0, 0.5   # How long a decline is read back for, and the pause between reads.
NEEDS_PERSON = ("needs_person: only the person approves, in Angelo. Tell your human what waits and call angelo_show; "
                "Angelo's window comes up with the card for them to press.")
HIDDEN_NEXT = ("Angelo runs on this file with its window hidden. Use angelo_send and angelo_read with Angelo's agent "
               "as "
               "with the window. A call that needs the person's approval is shown in angelo_read's state.approval: "
               "tell your human and call angelo_show, which brings Angelo's window up so the person answers it there "
               "(you may decline it with angelo_answer_approval). Changes are saved to a new file next to the source "
               "as Angelo works and when the session ends (angelo_close_file, idle, a cap); the source is never "
               "written.")
SHOWN_NEXT = ("Angelo's window is up on the working copy of this file. It is the person's window now: they answer "
              "approvals there, and your calls go to it as to any Angelo window. Its changes save next to the source.")
SHOWN_BEHIND = ("Angelo's window is open on the working copy of this file but behind another window: the system kept "
                "it from coming to the front, so its taskbar button (its Dock icon on macOS) asks for attention. Tell "
                "the person to click it. It is the person's window now: they answer approvals there.")
SHOWN_UNCONFIRMED = ("Angelo was told to show its window, and it comes up as soon as its current step finishes. Tell the "
                     "person to look for Angelo's window or its taskbar button (its Dock icon on macOS) in a moment; "
                     "starting Angelo again meanwhile only waits for it to come up. It is the person's window now: "
                     "they answer approvals there.")


TAKEN_OVER = ("The person took this file's Angelo over (their launch brought its window up, or they opened another "
              "file in it): it is their window now, under their approvals. Calls go to Angelo's window; "
              "angelo_open_file starts no hidden Angelo while it runs.")


CHANGED = ("The file this app had open without Angelo's window closed or changed while this call waited; call "
           "angelo_file_status to see what is open now.")
KEPT = ("Angelo didn't close %s: its window is up for the person instead, with the work in it (a final save that failed "
        "brings it up with the unsaved changes, or the person took it over). It is their window now; calls go to it.")


UNCONFIRMED_CLOSE = ("Angelo was asked to close %s and save next to it, but its process still runs and its state "
                     "folder can't say whether it is hidden or the person's window; call angelo_file_status again.")
EXPIRED_CARD = ("That card was no longer waiting when the decline reached Angelo: its time ran out, or it was answered "
                "first. It did not run as asked; read again for the conversation's current state.")
DECLINE_LOST = ("The decline was sent, but before it was confirmed this file's hidden Angelo was brought up for the "
                "person, closed or replaced, so its read can't confirm it; ask the person or read again.")


def _result(value, error=False):
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, separators=(",", ":"))}],
            "structuredContent": value, "isError": error}


def coded(code, text):
    return _result({"code": code, "message": text}, error=True)


def access_refusal(environ=None):
    """Why no app may start Angelo without its window now, else None: the computer's kill switch. The person's own
    switch and the organization's and computer's policy are Angelo's to apply, in the hidden app itself: with app
    access off it ends at once (``headless_window_app``), and the start says so."""
    from . import product_env
    value, variable = product_env.lookup("DISABLE_LOCAL_CLI", environ)
    if value == "1":
        return "Access for external apps is off on this computer (%s=1)" % variable
    return None


def policy_refusal(state_directory, client, action="open_file"):
    """Why this computer's policy, or the organization's last policy the window kept (``team_org_policy``), doesn't let
    ``client`` start Angelo without its window (``action`` None: use the hidden Angelo it opened at all), else None.
    Both only narrow, so this refuses only what the hidden Angelo would refuse anyway: there every command of the app
    goes through the same check (``ExternalHost.drain``), so a session started before the organization's newer policy
    reached the window gives the agent no work."""
    from . import app_policy, managed_policy, storage
    from .external_clients import AppRegistry
    kind = AppRegistry(state_directory).load().get(client, {}).get("app")   # As ``drain`` reads it (N4).
    # An administrator's change since this launcher started (break-it FR-M3), the organization's kept policy, and the
    # strictest under a required team sign-in with none kept (delta review M2).
    policy = managed_policy.with_kept_organization(managed_policy.reload(), storage.connection_directory())
    why = app_policy.refusal(policy, kind, action)
    return str(why) if why is not None else None


class HiddenTools:
    """``self.request``, ``self.state``, ``self.client`` and ``self.state_override`` (the launcher's ``--state-dir``)
    are ``external_mcp.Server``'s."""

    _hidden_made = threading.Lock()   # Tool calls run on threads of their own: one HiddenWindow per launcher.

    @property
    def hidden(self):
        """This launcher's hidden-window Angelo (one at a time), made at first use; ended here once past its time cap
        whatever the app does."""
        with self._hidden_made:
            if getattr(self, "_hidden", None) is None:
                from .headless_window import HeadlessUnavailable, HiddenWindow
                if getattr(self, "_hidden_ended", False):   # The launcher is ending: no first session now (Codex
                    raise HeadlessUnavailable("This app's connection to Angelo is ending.",   # 87119c412a9 SHOULD).
                                              code="unavailable")
                self._hidden = HiddenWindow(self.client, self.state, status=self._window_status,
                                            state_override=getattr(self, "state_override", None))
        self._hidden.close_if_overdue()
        return self._hidden

    def _window_status(self):
        value = self.request({"command": "status"}, 5.0)
        return value.get("result") if value.get("code") == "ok" and isinstance(value.get("result"), dict) else None

    def end_sessions(self):
        """The launcher is ending: a hidden app ends with it (it stops its turn and saves first)."""
        with self._hidden_made:   # Read and marked together: a first open after this never makes one.
            self._hidden_ended = True
            hidden = getattr(self, "_hidden", None)
        if hidden is not None:   # Outside that lock: its opens and reapers finish their cleanup first.
            getattr(hidden, "shutdown", hidden.close)()

    def hidden_tool(self, name, arguments):
        from .external_clients import AppRegistry
        from .headless_window import HeadlessUnavailable
        if name == "angelo_open_file":
            if AppRegistry(self.state).key(self.client) is None:
                return coded("not_connected", "This app is not connected to Angelo: connect it in Angelo first.")
            refusal = access_refusal()
            if refusal:
                return coded("refused", refusal)
            refusal = policy_refusal(self.state, self.client)
            if refusal:
                return coded("organization_policy", refusal)
            try:
                ready = self.hidden.open(arguments.get("file"), arguments.get("caps"))
            except HeadlessUnavailable as error:
                return coded(error.code, str(error))
            except Exception as error:  # noqa: BLE001 - a file the app named that can't be opened, said plainly.
                return coded("invalid", str(error))
            return _result(dict(ready, next=HIDDEN_NEXT))
        try:
            hidden = self.hidden
        except HeadlessUnavailable as error:   # The launcher is ending and never made one.
            return coded(error.code, str(error))
        # The session this call acts on, and its file: never one that replaced it. A status or close also binds to a
        # start not answering yet (the close cancels it); a show or a decline needs a session that answers.
        ticket = hidden.ticket(starting=name in ("angelo_file_status", "angelo_close_file"))
        if ticket is None:
            if hidden.taken_over is not None:   # The person's window now, while it runs.
                return coded("window_running", TAKEN_OVER)
            return coded("no_file", "No file is open without Angelo's window (angelo_open_file starts one); with the "
                         "window, the person works and answers in Angelo.")
        epoch, source = ticket
        if name != "angelo_close_file":   # Closing only ends work; the rest is using Angelo (break-it N4).
            refusal = policy_refusal(self.state, self.client, None)
            if refusal:
                return coded("organization_policy", refusal)
        if name == "angelo_file_status":
            phase = hidden.phase_of(epoch)   # Read with the ticket's own attempt: gone meanwhile is said so.
            if phase is None:
                return coded("no_file", CHANGED)
            if phase == "starting":
                return _result({"file": str(source), "hidden": True, "starting": True})
            return _result({"file": str(source), "hidden": True})
        if name == "angelo_close_file":
            outcome = hidden.close(epoch)
            if outcome is None:
                return coded("no_file", CHANGED)
            if outcome == "kept":   # A final save that failed brought its window up, or the person took it over.
                return coded("not_closed", KEPT % source)
            if outcome == "unknown":   # Still running, and its state folder's record can't tell whose it is.
                return coded("unknown", UNCONFIRMED_CLOSE % source)
            return _result({"closed": str(source), "next": "Calls go to Angelo's window."})
        if name == "angelo_show":
            try:
                shown = hidden.show(epoch)
            except HeadlessUnavailable as error:
                return coded(error.code, str(error))
            told = SHOWN_NEXT if shown["front"] else SHOWN_BEHIND if shown["shown"] else SHOWN_UNCONFIRMED
            answer = {"shown": shown["shown"], "front": shown["front"], "file": str(shown["file"]), "next": told}
            if shown.get("ends_with_app"):   # Started inside the client's job (break-it NIT-5).
                answer.update(ends_with_app=True, warning=shown["warning"])
            return _result(answer)
        if arguments.get("answer") != "decline":   # angelo_answer_approval: an app's model never approves (review M1).
            return coded("needs_person", NEEDS_PERSON)
        card = arguments.get("card")
        try:
            hidden.decline(card, epoch)
        except (ValueError, HeadlessUnavailable) as error:
            return coded("invalid", str(error))
        import time
        read, budget = False, DECLINE_SECONDS
        # The decline is applied on the app's next tick (about a second): read until the card is gone or the time is up.
        # A long poll returns early whenever the conversation changes (the running turn's rows), so the wait is
        # counted in time, never in reads: four early reads ended it before the tick on a Windows test machine (2026-11-26).
        while budget > 0:
            started = time.monotonic()
            wait = min(3.0, budget)
            value = self.agent_request({"action": "read", "detail": "brief", "wait": wait}, wait)
            if hidden.ticket() != (epoch, source):   # Revealed, closed or replaced meanwhile: the read is another's.
                return coded("unknown", DECLINE_LOST)
            if value.get("code") == "ok":
                read = True
                state = value.get("result") or {}   # The state is the read's top level.
                if (state.get("approval") or {}).get("card") != card:
                    # Gone from the state: confirmed by what the app's decline did, never by its absence alone.
                    from .headless_window_handover import read_decline
                    outcome = read_decline(self.state, hidden.session_of(epoch), card)
                    if outcome == "declined":
                        return _result({"declined": True, "turn": state.get("turn"),
                                        "approval": state.get("approval")})
                    if outcome in ("expired", "gone"):
                        return coded("not_declined", EXPIRED_CARD)
            time.sleep(DECLINE_PAUSE)   # Busy (the app's call rate), unread or not yet applied: read again shortly.
            budget -= max(time.monotonic() - started, DECLINE_PAUSE)
        if not read:   # Sent, but no read got through: never claimed either way (review 5, 5).
            return coded("unknown", "The decline was sent, but Angelo didn't answer a read in time; read again to see "
                         "whether the card is still waiting.")
        return coded("not_declined", "That card is still waiting: it changed or the decline didn't reach it; read "
                     "again for its current card.")
