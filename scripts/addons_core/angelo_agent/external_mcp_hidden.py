# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher's tools for Angelo without its window (doc/angelo/mcp_headless_window.rst), mixed into
``external_mcp.Server`` beside ``AgentTools``: ``angelo_open_file`` starts a hidden-window Angelo on a file
(``headless_window.HiddenWindow``), ``angelo_file_status`` / ``angelo_close_file`` / ``angelo_show`` /
``angelo_answer_approval`` (decline only) act on it; every other agent tool then reaches it as it reaches a window.
Pure standard library."""

import json
import os
import threading

HIDDEN_NAMES = frozenset({"angelo_open_file", "angelo_file_status", "angelo_close_file", "angelo_import_file",
                          "angelo_export_file", "angelo_show", "angelo_answer_approval"})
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


def coded(code, text, *, recovery_hint=None):
    payload = {"code": code, "message": text}
    if recovery_hint:
        payload["recovery_hint"] = recovery_hint
    return _result(payload, error=True)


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
        """The launcher is ending: a hidden app, warm pool, or background file session ends with it (it saves first)."""
        with self._hidden_made:   # Read and marked together: a first open after this never makes one.
            self._hidden_ended = True
            hidden = getattr(self, "_hidden", None)
            background = getattr(self, "_background_session", None)
            warm_pool = getattr(self, "_warm_worker_pool", None)
            self._background_session = None
            self._warm_worker_pool = None
        if background is not None:
            try: background.close()
            except Exception: pass  # noqa: BLE001
        if warm_pool is not None:
            try: warm_pool.close()
            except Exception: pass  # noqa: BLE001
        if hidden is not None: getattr(hidden, "shutdown", hidden.close)()
        from . import headless_zero_lifecycle as _hzl
        _hzl.cleanup_default_blank_dir(self)

    def _effective_background_worker_factory(self):
        """Return injected test factory or a lazy cross-platform WarmWorkerPool factory in headless/pooled mode."""
        explicit = getattr(self, "_background_worker_factory", None)
        if explicit is not None:
            return explicit
        env_flag = str(os.environ.get("ANGELO_MCP_WARM_POOL", "")).strip()
        active_mode = getattr(self, "_active_mode", lambda: "compact")()
        use_pool = (env_flag == "1") or (active_mode == "headless" and env_flag != "0")
        if not use_pool:
            return None
        with self._bg_lock():
            if getattr(self, "_hidden_ended", False):
                return None
            pool = getattr(self, "_warm_worker_pool", None)
            if pool is None:
                from .external_background_pool import WarmWorkerPool, _PooledWorkerHandle
                pool = WarmWorkerPool(target_warm=1, max_workers=4, eager_warm=False)
                self._warm_worker_pool = pool
            else:
                from .external_background_pool import _PooledWorkerHandle
        return lambda path, environ=None, _p=pool, _cls=_PooledWorkerHandle: _cls(_p, path, environ=environ)

    def _bg_lock(self):
        return getattr(self, "_hidden_made", HiddenTools._hidden_made)

    def _clear_background(self, session):
        with self._bg_lock():
            if getattr(self, "_background_session", None) is session:
                self._background_session = None
                self._background_expired = True

    def _get_background(self):
        with self._bg_lock():
            return getattr(self, "_background_session", None)

    def background_call(self, name, arguments, *, deliver_out=None):
        """Run a direct tool against the open ``mode='background'`` file session."""
        from . import external_background
        session = self._get_background()
        if session is None:
            return {"code": "no_file", "message": "No background file session is open"}
        call_fn = session.call
        if external_background._accepts_kwarg(call_fn, "deliver_out"):
            return call_fn(name, arguments, deliver_out=deliver_out)
        return call_fn(name, arguments)

    def _cleanup_failed_open(self, session, created, target, source, created_identity, stage_blank=False):
        from . import external_background
        if session is not None:
            try: session.close(save_on_close=False)
            except Exception: pass  # noqa: BLE001
        owned_id = (session.created_identity if session is not None else None) or created_identity
        if (created or stage_blank) and target is not None and (target != source or stage_blank):
            external_background.remove_if_owned(target, owned_id)

    def _open_background(self, arguments):
        from . import external_background
        bg_lock = getattr(self, "_hidden_made", HiddenTools._hidden_made)
        with bg_lock:
            if getattr(self, "_hidden_ended", False):
                return coded("unavailable", "This app's connection to Angelo is ending.")
            existing_hidden = getattr(self, "_hidden", None)
            if getattr(self, "_hidden_opening", False) or (
                    existing_hidden is not None and existing_hidden.ticket(starting=True) is not None):
                return coded("busy", "A hidden-window file session is already open; call angelo_close_file first.")
            existing_bg, stale_bg = getattr(self, "_background_session", None), None
            if existing_bg is not None and (not existing_bg.client.alive()
                    or (getattr(existing_bg, "_auto_default", False) and getattr(existing_bg, "dirty_calls", 0) == 0)):
                self._background_session, stale_bg, existing_bg = None, existing_bg, None
            if existing_bg is not None or getattr(self, "_background_opening", False):
                return coded("busy", "A background file session is already open or starting; call angelo_close_file first.")
            self._background_opening = True
        created, target, source, stage_blank, created_identity, session = False, None, None, False, None, None
        try:
            if stale_bg is not None:
                from . import headless_zero_lifecycle as _hzl
                _hzl.discard_stale_blank_session(stale_bg)
            # Opening a file without Angelo's window requires open_file policy (mirrors mode='hidden').
            denied = external_background.check_policy(self.state, self.client, steering=False, action="open_file")
            if denied is not None:
                return coded(*denied)
            edit_denied = external_background.check_policy(self.state, self.client, steering=True)
            in_place_raw = arguments.get("in_place", False)
            if not isinstance(in_place_raw, bool):
                return coded("invalid", "'in_place' must be a boolean")
            preview_raw = arguments.get("preview", False)
            if not isinstance(preview_raw, bool):
                return coded("invalid", "'preview' must be a boolean")
            from . import studio_profiles
            try:
                requested_studios = studio_profiles.extract_requested_profiles(arguments, default_profiles=getattr(self, "default_profiles", ()))
            except ValueError as err: return coded("invalid", str(err))
            in_place = in_place_raw
            output_raw = arguments.get("output")
            read_only = edit_denied is not None
            if read_only and (in_place or output_raw):
                return coded(*edit_denied)
            try:
                plan = external_background.prepare_target_plan(
                    arguments.get("file"),
                    output_raw=output_raw,
                    in_place=in_place,
                    read_only=read_only,
                    require_absolute=True,
                    state_directory=self.state,
                )
                source = plan["source"]
                target = plan["target"]
                created = plan["created"]
                stage_blank = plan["stage_blank"]
                created_identity = plan["created_identity"]
                session = external_background.BackgroundSession(
                    source, target, in_place=in_place, read_only=read_only,
                    state_directory=self.state, client_label=self.client,
                    worker_factory=self._effective_background_worker_factory(),
                    on_expired=self._clear_background,
                    stage_blank=stage_blank,
                    created_identity=created_identity,
                    preview=preview_raw,
                )
                ready = session.open()
            except external_background._PublishDeniedError as error:
                self._cleanup_failed_open(session, created, target, source, created_identity, stage_blank)
                return coded(error.code, error.message)
            except ValueError as error:
                self._cleanup_failed_open(session, created, target, source, created_identity, stage_blank)
                return coded("invalid", str(error))
            except Exception as error:  # noqa: BLE001
                self._cleanup_failed_open(session, created, target, source, created_identity, stage_blank)
                return coded("unavailable", f"Could not start background worker: {error}")
            with bg_lock:
                if getattr(self, "_hidden_ended", False):
                    install = False
                else:
                    self._background_session = session
                    self._background_expired = False
                    install = True
            if not install:
                self._cleanup_failed_open(session, created, target, source, created_identity, stage_blank)
                return coded("unavailable", "This app's connection to Angelo ended while opening the file.")
            next_text = (external_background.BACKGROUND_READ_ONLY_NEXT if read_only
                         else external_background.BACKGROUND_NEXT)
            payload = dict(ready, next=next_text)
            try:
                _sc, _sm, _sr = session.client.call("angelo_query", {"queries": [{"kind": "SUMMARY"}]})
                if _sc == "ok" and isinstance(_sr, dict) and (_sr.get("results") or []): payload["scene_summary"] = _sr["results"][0].get("data")
            except Exception: pass  # noqa: BLE001 - best-effort initial summary on open.
            if not read_only: studio_profiles.attach_open_file_signatures(payload, arguments, default_profiles=requested_studios)
            return _result(payload)
        finally:
            with bg_lock:
                self._background_opening = False

    def hidden_tool(self, name, arguments):
        from .external_clients import AppRegistry
        from .headless_window import HeadlessUnavailable
        if name == "angelo_open_file":
            if AppRegistry(self.state).key(self.client) is None:
                return coded("not_connected", "This app is not connected to Angelo: connect it in Angelo first.")
            active_mode = getattr(self, "_active_mode", lambda: "compact")()
            if "mode" in arguments and arguments["mode"] is not None:
                mode = arguments["mode"]
            elif active_mode == "headless":
                mode = "background"
            else:
                from . import headless_window
                env_default = str(os.environ.get("ANGELO_OPEN_FILE_MODE", "")).strip().lower()
                if env_default == "background" or not headless_window.supported():
                    mode = "background"
                else:
                    mode = "hidden"
            if mode == "auto":
                mode = "background"
            if mode not in ("hidden", "background"):
                return coded(
                    "invalid",
                    "mode must be 'background', 'hidden', or 'auto'",
                    recovery_hint={
                        "ok": False, "error_code": "INVALID_ENUM", "tool": "angelo_open_file",
                        "field": "mode", "received": mode, "allowed": ["background", "hidden", "auto"],
                    },
                )
            if mode == "hidden" and active_mode == "headless":
                return coded(
                    "not_available",
                    "mode='hidden' requires Angelo's desktop window and is unavailable in --mode headless; use mode='background'.",
                )
            if mode == "background":
                return self._open_background(arguments)
            bg_lock = getattr(self, "_hidden_made", HiddenTools._hidden_made)
            with bg_lock:
                if getattr(self, "_hidden_ended", False):
                    return coded("unavailable", "This app's connection to Angelo is ending.")
                if getattr(self, "_hidden_opening", False):
                    return coded("busy", "A hidden-window file session is already starting; wait for it to finish.")
                if getattr(self, "_background_session", None) is not None or getattr(self, "_background_opening", False):
                    return coded("busy", "A background file session is already open; call angelo_close_file first.")
                self._hidden_opening = True
            try:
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
                with bg_lock:
                    self._background_expired = False
                return _result(dict(ready, next=HIDDEN_NEXT))
            finally:
                with bg_lock:
                    self._hidden_opening = False
        if name == "angelo_close_file" and isinstance(arguments, dict) and arguments.get("discard"): return coded("invalid", "angelo_close_file(discard=true) is only supported on remote angelo-server sessions.")
        bg_lock = getattr(self, "_hidden_made", HiddenTools._hidden_made)
        with bg_lock:
            background = getattr(self, "_background_session", None)
            was_expired = getattr(self, "_background_expired", False)
            if background is not None and name == "angelo_close_file":
                self._background_session = None
                self._background_expired = False
            elif background is None and was_expired and name == "angelo_close_file":
                self._background_expired = False
        if background is not None:
            if name == "angelo_file_status":
                status = background.status()
                if status.get("closed"):
                    return coded("no_file", "No file is open without Angelo's window (the background session ended).")
                return _result(status)
            if name == "angelo_close_file":
                closed = background.close()
                next_msg = (
                    "Call angelo_open_file to open or create another .blend file."
                    if getattr(self, "_active_mode", lambda: "compact")() == "headless"
                    else "Direct tool calls now go to Angelo's open window."
                )
                return _result(dict(closed, next=next_msg))
            if name == "angelo_import_file":
                env = background.import_file(
                    arguments.get("file"),
                    asset_format=arguments.get("format"),
                    scale=arguments.get("scale", 1.0),
                    max_objects=arguments.get("max_objects", 64),
                    max_vertices=arguments.get("max_vertices", 250_000),
                )
                return _result(env["result"]) if env.get("code") == "ok" else coded(env.get("code") or "error", env.get("message") or "Import failed")
            if name == "angelo_export_file":
                sel = arguments.get("selection_only", False)
                if not isinstance(sel, bool):
                    return coded("invalid", "selection_only must be a boolean")
                ov = arguments.get("overwrite", False)
                if not isinstance(ov, bool):
                    return coded("invalid", "overwrite must be a boolean")
                env = background.export_file(
                    target=arguments.get("target"),
                    export_format=arguments.get("format", "AUTO"),
                    output=arguments.get("output"),
                    selection_only=sel,
                    overwrite=ov,
                )
                return _result(env["result"]) if env.get("code") == "ok" else coded(env.get("code") or "error", env.get("message") or "Export failed")
            if name in ("angelo_show", "angelo_answer_approval"):
                return coded("not_available",
                             "This file is open in zero-UI mode='background' (there is no window or approval card). "
                             "Call angelo_close_file when done, or reopen with mode='hidden' for window features.")
        if background is None and name == "angelo_import_file":
            return coded("no_file",
                         "angelo_import_file requires an open mode='background' session (call angelo_open_file with "
                         "mode='background' first — a new .blend path creates a blank file — or use asset_import in angelo_scene_program).")
        if background is None and name == "angelo_export_file":
            return coded("no_file",
                         "angelo_export_file requires an open mode='background' session (call angelo_open_file with "
                         "mode='background' first, or use angelo_engine_export in a windowed/hidden session).")
        if background is None and name == "angelo_close_file" and (was_expired or getattr(self, "_active_mode", lambda: "compact")() == "headless"):
            is_hl = getattr(self, "_active_mode", lambda: "compact")() == "headless"
            prefix = "Expired background session cleared; " if was_expired else "No background file session is open; "
            next_msg = (f"{prefix}call angelo_open_file to open or create another .blend file." if is_hl
                        else "Expired background session cleared; direct tool calls now go to Angelo's open window.")
            return _result({"closed": None, "already_closed": not was_expired, "mode": "background", "next": next_msg})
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
