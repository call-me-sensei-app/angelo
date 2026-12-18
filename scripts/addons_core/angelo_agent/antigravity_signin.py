# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The personal Google sign-in of a Gemini subscription connection, and the checks that it is the only one used.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". No bpy; runs on ``authentication``'s threads and the
provider's.

Angelo never reads, copies or stores a Google credential: the official CLI signs in and keeps the sign-in where it
keeps it. What Angelo proves at run time, with nothing but the ACP answers of throwaway sessions:

1. **The sign-in** (``sign_in``) happens in a new generation home (``antigravity_home.new_home``), which must first
   answer "Authentication required" (ACP's own code -32000: nothing else counts as signed out where it is evidence):
   if it is already signed in, a sign-in Angelo didn't make reaches it (a shared credential store) and nothing is
   signed in. Then ``authenticate`` with the personal Google method only
   (``antigravity_session.PERSONAL``), which opens Google's page in the browser; it follows the person's click on
   Connect Gemini, never anything else.
2. **Isolation** (``isolated``): a further home nobody ever signed in must still answer "Authentication required".
   It runs after every sign-in, at every status check and beside every session launch (``antigravity_provider``).
   Where it fails, the sign-in is not the connection's own: Angelo's mark is removed (the connection must sign in
   again) and the route refused. Angelo never logs a shared store out: it holds the person's other sign-ins.
3. **The mark** (``antigravity_home``) names the generation Angelo signed in. It is written only while the attempt is
   current: not cancelled, its connection not removed (``revoke``) and the person still eligible by the machine's
   policy read again then. The attempt stays Angelo's until the sign-in page applies its result (``settle``): a Cancel
   that lands before then still removes the mark it published (``end_attempts``). A launch without the mark is
   refused; a status check that finds the home signed out, or that fails or can't run, removes it.

Every ACP process started here is registered (``_running``) before it starts, under the connection it serves (an
isolation probe included, with its attempt's Cancel), so ``revoke`` (connection removal, sign-out), Cancel
(``end_attempts``) and ``end_all`` (a team sign-in or policy, ``antigravity_provider.end_ineligible``) end it at once.
"""

import threading

from . import antigravity_cli, antigravity_home, antigravity_session, antigravity_workspaces, gemini_subscription
from .antigravity_rpc import AcpConnection, AcpEnded, AcpError
from .antigravity_session import SignInRequired

_running, _revoked, _lock = {}, set(), threading.Lock()
_attempts = {}   # connection id -> (state dir, cancelled callback) of its sign-in now running (``sign_in``).
_published = {}  # connection id -> (state dir, generation, cancelled) of a finished sign-in not yet ``settle``d.
_ended = {}      # connection id -> (attempt token, why ``end_all`` took that attempt away): for that attempt alone (r23).
_attempt = threading.local()   # ``token``: the sign-in attempt this thread runs (``sign_in``).


class Launch:
    """One throwaway ACP process in ``home``: initialized, used for one question, then ended (``with``). A sign-in's
    (``sign_in=True``) keeps the browser it opened: its process alone is ended, never its group."""

    def __init__(self, executable, base_env, home, connection_id, *, sign_in=False, cancelled=None):
        self.home, self.connection_id, self.sign_in, self.cancelled = home, connection_id, sign_in, cancelled
        self.closed = False
        self.server, self.launch = antigravity_cli.SERVER, antigravity_cli.launch_id()   # Its lease's own id.
        self.lease = self.workspace = None   # Its own workspace, from ``__enter__`` to ``__exit__`` (a lease).
        self.env = antigravity_cli.environment(base_env, home, executable)
        self.executable = executable
        self.connection = None
        self.initialized = {}

    def __enter__(self):
        from .cli_runtime import launch
        if self._stopped():   # Never asked under ``_lock``: the callback takes the sign-in page's own lock.
            raise gemini_subscription.failure(gemini_subscription.SIGN_IN_FAILED)
        with _lock:
            if self.connection_id in _revoked:
                raise gemini_subscription.failure(gemini_subscription.SIGN_IN_FAILED)
            _running.setdefault(self.connection_id, set()).add(self)
        try:
            self.lease = antigravity_workspaces.open_launch(self.home, self.launch)
            self.workspace = self.lease.workspace
            process = launch(antigravity_cli.acp_command(self.executable), env=self.env, cwd=str(self.workspace),
                             **antigravity_cli.launch_options(self.sign_in))
            self.connection = AcpConnection(process, on_request=_decline, on_end=lambda _reason: self.lease.release(),
                                            process_group=not self.sign_in).start()
            if self.closed or self._stopped():   # Cancelled while it started: it never reaches initialize.
                raise gemini_subscription.failure(gemini_subscription.SIGN_IN_FAILED)
            self.initialized = antigravity_session.initialize(self.connection)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc):
        if self.connection is not None:
            self.connection.close()
        if self.lease is not None:   # Off any UI thread (a ``with`` in a sign-in or status worker): waited for,
            self.lease.release()     # bounded, so the home is never retired under a release still writing.
            self.lease.done.wait(antigravity_workspaces.LOCK_SECONDS + 1)
        with _lock:
            group = _running.get(self.connection_id)
            if group is not None:
                group.discard(self)
                if not group:   # An ended group leaves no key: ``running`` is false once every process ended.
                    del _running[self.connection_id]

    def _stopped(self):
        return self.cancelled is not None and self.cancelled()

    def close(self):
        self.closed = True   # A launch still starting closes as soon as its process exists (``__enter__``).
        if self.connection is not None:
            self.connection.close()

    def signed_in(self):
        """True when a session starts (signed in), False on "Authentication required"."""
        try:
            antigravity_session.new_session(self.connection, self.workspace, _no_tools(self.server))
        except SignInRequired:
            return False
        return True

    def signed_out_exactly(self):
        """True only when the session is refused with ACP's own "Authentication required" (code -32000): the evidence
        a home is signed out. Signed in, or any other answer, is False; an error that is not an answer raises."""
        try:
            antigravity_session.new_session(self.connection, self.workspace, _no_tools(self.server))
        except SignInRequired as refused:
            return refused.exact
        except AcpError:
            return False
        return False


def _decline(method, _params):
    """A sign-in or status process runs no turn: every request the agent makes of Angelo is refused."""
    if method == "session/request_permission":
        return ("result", {"outcome": {"outcome": "cancelled"}})
    return ("error", -32601, "Method not found")


def _no_tools(server):
    """A session descriptor with no tools: a status probe offers the agent nothing (a closed loopback port)."""
    return {"type": "http", "name": server, "url": "http://127.0.0.1:9/", "headers": []}


def revoke(connection_id):
    """The connection was removed or signed out: its launches end now, and no attempt may mark it again."""
    with _lock:
        _revoked.add(connection_id)
        _published.pop(connection_id, None)
        launches = list(_running.get(connection_id, ()))
    for launch in launches:
        launch.close()


def end_attempts(connection_id):
    """Cancel: end the connection's running sign-in and status processes, and remove a mark its sign-in attempt has
    already published (under the same lock as the publication, so Cancel and publication never both win); a later
    click may start another."""
    with _lock:
        launches = list(_running.get(connection_id, ()))
        _attempts.pop(connection_id, None)   # Its publication, and its browser request, are refused from now on.
        published = _published.pop(connection_id, None)
    for launch in launches:
        launch.close()
    if published is not None:   # A finished attempt's Cancel removes only the generation it published.
        _withdraw(connection_id, published[0], published[1])


def _withdraw(connection_id, state_dir, generation):
    """``generation`` is never used again: refused first (``antigravity_home.refuse``), its mark removed while it still
    names it, then its home retired."""
    try:
        noted = antigravity_home.refuse(state_dir, connection_id, generation)
        gone = antigravity_home.forget_mark(state_dir, connection_id, generation)
    except OSError:   # The fence can't be taken: only this process refuses it (``refuse`` held it at once).
        noted = gone = False
    retried = []
    if antigravity_home.retire(state_dir, connection_id, [generation], recorded=retried):
        antigravity_home.drop_gone(state_dir, connection_id, [generation])   # Gone: nothing left to refuse.
        return True
    # Recorded for every Angelo: the note (written now, by the retry just made, or found naming it), or no mark of it
    # left to use. The retry's own write counts as it happened, never re-read (another reader may hold it, r9).
    return noted or gone or any(retried) or _note_names(state_dir, connection_id, generation)


def _note_names(state_dir, connection_id, generation):
    """Whether the retry note on disk names ``generation`` now: a refusal every Angelo sees."""
    note = antigravity_home._read_note(state_dir, str(connection_id))
    return bool(note) and generation in note.get("generations", ())


def settle(connection_id, keep):
    """The sign-in page applied the current attempt's result (``authentication.NativeAuthentication.pump``, under its
    lock, which Cancel's fence shares): from now on a Cancel no longer touches it. ``keep`` False (cancelled or closed
    before it applied) withdraws the mark it published."""
    with _lock:
        published = _published.pop(connection_id, None)
    if published is not None and not keep:
        _withdraw(connection_id, published[0], published[1])


def running():
    """Whether any sign-in, status check or isolation probe process of this module's is starting or running."""
    with _lock:
        return any(_running.values())


_revocations = 0   # How many times ``end_all`` ended every running process (a revocation; ``revocations``).


def revocations():
    """A count ``end_all`` moves each time it ends every sign-in, status and probe process: a launch that reads it
    before its isolation probe knows afterwards whether a revocation ended that probe (r35 #12)."""
    with _lock:
        return _revocations


def end_all(reason=None):
    """End every sign-in and status process (``antigravity_provider.end_ineligible``); ``reason`` (an eligibility
    reason) is what each attempt it ends reports, whatever the policy says by the time it does (r21)."""
    global _revocations
    with _lock:
        _revocations += 1   # Every probe it ends ended for this: never a sign-in's failure (``revocations``).
        launches = [launch for group in _running.values() for launch in group]
        if reason is not None:
            _ended.update((connection_id, (attempt[2], reason)) for connection_id, attempt in _attempts.items())
        _attempts.clear()   # No attempt running now may publish its mark or queue its browser request.
    for launch in launches:
        launch.close()
    return len(launches)


def inputs(mode=gemini_subscription.MODE):
    """The checked CLI (``antigravity_cli.find``) and the child's base environment."""
    from .runtime_launch import child_environment
    return antigravity_cli.find(), child_environment(mode)


def checked_version(executable, base, home):
    """The version probe, with the launch's own constrained environment (``antigravity_cli.environment``)."""
    return antigravity_cli.version(executable, antigravity_cli.environment(base, home, executable))


def isolated(executable, base, state_dir, owner, cancelled=None):
    """Whether a home nobody ever signed in answers exactly "Authentication required" (module docstring, 2). Its
    process is registered under ``owner``, the connection it checks, with that attempt's ``cancelled``."""
    probe = antigravity_home.probe_home(state_dir)
    try:
        with Launch(executable, base, probe, owner, cancelled=cancelled) as launch:
            return launch.signed_out_exactly()
    finally:
        antigravity_home.retire(state_dir, probe.parent.name, fenced=False)   # Its own fresh id: no one else's.


def invalidate(state_dir, connection_id, generation=None):
    """The connection's sign-in can no longer be trusted (signed out, a shared store, a check that failed or could not
    run): ``generation`` (the one checked; the mark's when None) is refused for good before anything else, whatever
    happens to its mark, the mark goes only while it names that generation, and every session of the connection ends,
    whatever provider holds one."""
    from . import antigravity_provider
    if generation is None:
        mark = antigravity_home.read_mark(state_dir, connection_id)
        generation = mark["generation"] if mark is not None else None
    try:
        if generation is None:
            return antigravity_home.forget_mark(state_dir, connection_id)   # Unreadable: nothing of it may stay.
        return _withdraw(connection_id, state_dir, generation)
    finally:   # Even when the mark can't go: no session of that generation keeps running (all, when unknown).
        antigravity_provider.end_connection(connection_id, generation)


def require_recorded(recorded, reason):
    """``reason``'s refusal, or, when the revocation behind it could not be recorded on disk (``invalidate`` False:
    only this Angelo refuses it now), the refusal that says so and what to do (stated limit E1)."""
    return gemini_subscription.failure(reason if recorded else gemini_subscription.REVOKE_NOT_SAVED, not_sent=True)


def status(settings, state_dir, cancelled=None):
    """``(status, False)`` for ``authentication``: CONNECTED only for a home Angelo signed in that still is, while a
    never-signed-in home stays signed out; the person's eligibility first. Never opens a browser, and never reports a
    new sign-in (``authentication``'s ``logged_in`` is the sign-in's own). A check that fails or can't run invalidates
    the sign-in (``invalidate``)."""
    connection_id = settings.get("connection_id")
    gemini_subscription.require_eligible(fresh_policy=True)
    bound = antigravity_home.binding(state_dir, connection_id) if connection_id else None
    if bound is None:
        return gemini_subscription.NOT_CONNECTED, False
    generation, home = bound   # The checked generation: only it is revoked when the check fails.
    try:   # Every step, finding and checking the CLI included: a check that can't finish refuses the sign-in.
        executable, base = inputs()
        checked_version(executable, base, home)
        with Launch(executable, base, home, connection_id, cancelled=cancelled) as launch:
            signed = launch.signed_in()
        shared = signed and not isolated(executable, base, state_dir, connection_id, cancelled)
    except BaseException:
        if not invalidate(state_dir, connection_id, generation):
            raise require_recorded(False, None) from None
        raise
    if not signed:
        if not invalidate(state_dir, connection_id, generation):
            raise require_recorded(False, None)
        return gemini_subscription.NOT_CONNECTED, False
    if shared:   # Not the connection's own: sign in again.
        raise require_recorded(invalidate(state_dir, connection_id, generation), gemini_subscription.ISOLATION)
    return gemini_subscription.CONNECTED, False


def sign_in(settings, state_dir, cancelled=None, *, on_browser=None):
    """The person's click: module docstring 1-3; ``(status, logged_in)``."""
    connection_id = settings.get("connection_id")
    if not connection_id:
        raise ValueError("A Gemini subscription signs in for one connection")
    gemini_subscription.require_eligible(fresh_policy=True)
    token, _attempt.token = object(), None
    with _lock:
        _revoked.discard(connection_id)   # A new click on this connection (a removed one has no record to click).
        _ended.pop(connection_id, None)
        _attempts[connection_id] = (state_dir, cancelled, token)
        _published.pop(connection_id, None)   # A newer click: the older result is no longer the page's to settle.
    _attempt.token = token
    try:
        return _sign_in(connection_id, state_dir, cancelled, on_browser=on_browser)
    except Exception as error:   # The attempt's boundary: ended by the poll, whatever stopped it says the poll's reason.
        ended = _take_ended(connection_id)
        if ended is not None:
            raise gemini_subscription.failure(ended) from error
        raise
    finally:   # Its reason and its registration go together: a poll after this records nothing for it (r24).
        with _lock:
            entry = _ended.get(connection_id)
            if entry is not None and entry[0] is token:
                del _ended[connection_id]   # Never left for a later attempt (r22), never another attempt's (r23).
            if _attempts.get(connection_id, (None, None, None))[2] is token:
                _attempts.pop(connection_id, None)
        _attempt.token = None


def _sign_in(connection_id, state_dir, cancelled, *, on_browser=None):
    executable, base = inputs()
    antigravity_home.forget_mark(state_dir, connection_id)
    earlier = antigravity_home.generations(state_dir, connection_id)
    generation, home = antigravity_home.new_home(state_dir, connection_id)
    try:
        _signed_in(connection_id, state_dir, cancelled, executable, base, generation, home, on_browser=on_browser)
    except BaseException:   # A sign-in that didn't finish leaves no home behind, signed in or not.
        antigravity_home.retire(state_dir, connection_id, [generation])
        raise
    finally:   # Earlier sign-ins' homes lost their mark at this click: never used again, whatever happens now.
        antigravity_home.retire(state_dir, connection_id, earlier)
    return gemini_subscription.CONNECTED, True


def _signed_in(connection_id, state_dir, cancelled, executable, base, generation, home, *, on_browser=None):
    checked_version(executable, base, home)
    with Launch(executable, base, home, connection_id, sign_in=True, cancelled=cancelled) as launch:
        if not launch.signed_out_exactly():   # A new home must be signed out, by the protocol's own answer.
            raise gemini_subscription.failure(gemini_subscription.ISOLATION)
        _require_current(connection_id, cancelled)
        with _lock:   # Queued only while the attempt is current: Cancel (``end_attempts``) shares the lock.
            refused = _refused_locked(connection_id, cancelled)
            ticket = antigravity_session.send_authenticate(launch.connection) if refused is None else None   # Browser.
        if ticket is None:
            raise gemini_subscription.failure(refused)
        if on_browser is not None:
            on_browser()
        try:   # Its process may end on the way (the eligibility poll): the reason it ended for (r20, r21).
            try:
                launch.connection.wait(ticket, antigravity_session.SIGN_IN_SECONDS)
            except AcpError as error:   # The CLI's answer to the sign-in itself: it didn't finish (its own time limit,
                stopped = _stopped(connection_id, default=None)   # a closed page, a declined consent), never a
                raise (stopped or gemini_subscription.failure(gemini_subscription.SIGN_IN_FAILED)) from error  # protocol.
            signed = launch.signed_in()
        except AcpEnded as error:
            raise _stopped(connection_id) from error
        except AcpError as error:   # An answer the CLI gave: its protocol diagnostic, unless an eligibility reason
            stopped = _stopped(connection_id, default=None)   # stopped it (r22).
            if stopped is None:
                raise
            raise stopped from error
        if not signed:
            raise _stopped(connection_id)
    if not isolated(executable, base, state_dir, connection_id, cancelled):
        raise gemini_subscription.failure(gemini_subscription.ISOLATION)
    _require_current(connection_id, cancelled)
    # Another Angelo's fence is waited for here, never under ``_lock`` (Cancel and the page's pump take it); the
    # policy is read again inside the fence, at the commit itself.
    with antigravity_home.fence(state_dir, connection_id):
        _require_eligible()
        if not antigravity_home.has_generation(state_dir, connection_id, generation):
            raise gemini_subscription.failure(gemini_subscription.SIGN_IN_FAILED)   # Its home was retired: again.
        with _lock:   # Published only while the attempt is current (module docstring, 3; end_attempts shares it).
            refused = _refused_locked(connection_id, cancelled)
            if refused is None:
                antigravity_home.write_mark(state_dir, connection_id, generation)
                _published[connection_id] = (state_dir, generation, cancelled)   # Cancel's until the page settles it.
        if refused is not None:
            raise gemini_subscription.failure(refused)


def _require_current(connection_id, cancelled):
    """Outside ``_lock`` (the callback takes the sign-in page's lock): not cancelled, and eligible by the machine's
    policy read again now (a policy that can't be read refuses)."""
    if cancelled is not None and cancelled():
        raise gemini_subscription.failure(gemini_subscription.SIGN_IN_FAILED)
    _require_eligible()


def _take_ended(connection_id):
    """The reason ``end_all`` recorded for this thread's own attempt on ``connection_id``, removed; None for none (or
    for another attempt's: a stale worker never takes a newer attempt's reason, r23)."""
    token = getattr(_attempt, "token", None)
    with _lock:
        entry = _ended.get(connection_id)
        if token is None or entry is None or entry[0] is not token:
            return None
        del _ended[connection_id]
        return entry[1]


def _stopped(connection_id, default=gemini_subscription.SIGN_IN_FAILED):
    """A sign-in that stopped: why ``end_all`` ended it when it did (the reason of the check that refused, r21), else
    the eligibility reason now (an organization policy installed on this computer, a team account, ...), else
    ``default`` (the generic retry, r20; None: no failure, the caller keeps its own error)."""
    reason = _take_ended(connection_id)
    reason = reason if reason is not None else gemini_subscription.eligibility(fresh_policy=True)
    reason = reason if reason is not None else default
    return gemini_subscription.failure(reason) if reason is not None else None


def _require_eligible():
    """Eligible by the machine's policy read again now, else the reason itself (an organization policy installed on
    this computer, a team account, ...), never a generic retry (r19)."""
    reason = gemini_subscription.eligibility(fresh_policy=True)
    if reason is not None:
        raise gemini_subscription.failure(reason)


def _refused_locked(connection_id, cancelled):
    """Under ``_lock``: None while the attempt still owns the connection (Cancel, a newer click, removal and
    ``end_all`` take it away under this lock) and the policy just read still allows it; else why not, from the check
    that refused it (``end_all``'s recorded reason, the eligibility reason, or the generic retry: r21)."""
    attempt = _attempts.get(connection_id)
    if connection_id in _revoked or attempt is None or attempt[1] is not cancelled:
        entry = _ended.get(connection_id)   # Under ``_lock`` (the caller's): this attempt's own recorded reason.
        if entry is not None and entry[0] is getattr(_attempt, "token", None):
            del _ended[connection_id]
            return entry[1]
        return gemini_subscription.SIGN_IN_FAILED
    return gemini_subscription.eligibility()


def sign_out(settings, state_dir):
    """End the connection's processes and remove its folder (every generation and the mark). The CLI's sign-in in
    that folder goes with it; a shared store is never logged out (module docstring, 2)."""
    connection_id = settings.get("connection_id")
    if not connection_id:
        return
    from . import antigravity_provider
    revoke(connection_id)
    invalidate(state_dir, connection_id)
    antigravity_provider.end_connection(connection_id)   # Every session of the connection, whatever generation.
    antigravity_home.retire(state_dir, connection_id)   # Its mark is gone: what can't go yet is retried (sweep).
    sweep(state_dir)


def sweep(state_dir):
    """Retry the removals ``antigravity_home.retire`` wrote down (each sign-out and Angelo's start), never for a
    connection signing in or checked right now."""
    with _lock:
        busy = frozenset(str(key) for key in _attempts) | frozenset(str(key) for key, group in _running.items()
                                                                     if group)
    antigravity_home.sweep(state_dir, busy)


def sign_out_later(settings):
    """``sign_out`` off the main thread (a removed connection: ``ANGELO_OT_connection_remove``); its processes are
    revoked at once, before the thread starts."""
    from .thread_start import started
    revoke(settings.get("connection_id"))
    started(threading.Thread(target=sign_out, args=(settings, settings["auth_directory"]), daemon=True,
                             name="AngeloAntigravitySignOut"))


def signed_in_here(state_dir, connection_id):
    """Whether Angelo made this connection's personal sign-in (the mark names a usable generation)."""
    return antigravity_home.home(state_dir, connection_id) is not None
