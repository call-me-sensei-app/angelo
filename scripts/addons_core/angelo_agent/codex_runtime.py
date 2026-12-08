# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared Codex app-servers for eligible OpenAI chats, and warm base threads for stock ChatGPT forks.

Contract (doc/angelo/agent_integration.rst, "Shared Codex app-server and forked openings"):
* ``Runtime``: one app-server per eligible connection (``eligible``, ``pool_key``), leased by each chat
  (``Lease``). Events/requests route to the thread's owner; every connect verifies ``codex_connect.checks``.
* Turns: one ``OpenTurns`` per process tracks open turns; orphaned turns are interrupted, stuck threads abandoned.
* Retirement: login changes (``codex_login.login_stamp``), account mismatch, or failed checks retire a runtime
  (closes when its last lease releases). Unreadable ``auth.json`` refuses at once (``LoginUnreadable``).
* Bases: stock ChatGPT subscription runs may warm/fork bases (``codex_bases``); keyed agent-runtime processes
  use ``cacheAffinityKey`` and ``codex_api`` never warms billable bases.
"""

import hashlib
import json
import re
import threading
import time

from . import cache_affinity, codex_bases
from .codex_login import UNREADABLE, LoginUnreadable, login_file, login_stamp  # noqa: F401 (login_file: callers)
from .codex_turns import OpenTurns
from .protocol import DISCONNECTED, RpcError, TransportClosed, ended, log, lost_runtime

ELIGIBLE_MODES = frozenset({"codex_subscription", "codex_api"})
WARM_BASE_MODES = frozenset({"codex_subscription"})
_APPROVALS = {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}
_UNOWNED_CALL = "This tool request does not belong to an active chat thread; no work was admitted."


class Retired(RpcError):
    """This app-server admits no new chat (retired or its account changed): connect to the pool's next one."""


def allows_warm_base(runtime):
    """Whether ``runtime`` may warm/fork stock-Codex bases (never pay-per-token ``codex_api``)."""
    return runtime is not None and (runtime.mode is None or runtime.mode in WARM_BASE_MODES)


def eligible(controller, mode, external, plan, catalog_only=False):
    """Whether this connect may use a shared runtime (module docstring)."""
    if (mode not in ELIGIBLE_MODES or external or not plan or catalog_only
            or getattr(controller, "voice", None) is not None):
        return False
    if mode == "codex_api":
        from . import runtime_relay
        if not runtime_relay.relayed() and not (getattr(controller, "api_key", "") or ""):
            return False  # Direct keyring-only codex_api (empty api_key after restart): private unkeyed runtime.
    return True


def pool_key(connection_id, mode, command, env, api_key=None):
    """One shared app-server per connection, mode, profile and command (plus keyed HMAC for ``codex_api``)."""
    base = (connection_id, mode, env.get("CODEX_HOME"), tuple(command))
    return base + (cache_affinity.api_key_fingerprint(api_key),) if mode == "codex_api" and api_key else base


def _cc():
    from . import codex_connect
    return codex_connect

def _thread_of(params):
    if not isinstance(params, dict):
        return None
    thread = params.get("threadId")
    return thread if thread is not None else (params.get("thread") or {}).get("id")


def _turn_of(params):
    if not isinstance(params, dict):
        return None
    turn = params.get("turnId")
    return turn if turn is not None else (params.get("turn") or {}).get("id")


class Lease:
    """One chat provider's view of a shared runtime, with the transport methods the provider uses."""

    def __init__(self, runtime, on_event, on_request):
        self.runtime, self.on_event, self.on_request = runtime, on_event, on_request
        self.closed = threading.Event()
        self.threads = set()

    @property
    def stderr_tail(self):
        return self.runtime.rpc.stderr_tail

    def _live(self):
        if self.closed.is_set():
            raise TransportClosed(DISCONNECTED)

    def request(self, method, params=None, timeout=60):
        self._live()
        result = self.runtime.rpc.request(method, params, timeout=timeout)
        if method == "turn/start":
            self.runtime.started(self, params, result)
        return result

    def respond(self, request_id, result):
        self._live()
        self.runtime.rpc.respond(request_id, result)

    def write(self, message):
        self._live()
        self.runtime.rpc.write(message)

    def notify(self, method, params=None):
        self._live()
        self.runtime.rpc.notify(method, params)

    def own(self, thread_id, voice=False):
        self.runtime.own(self, thread_id, voice)

    def note_account(self, account, *, identity=None, kind=None):
        self.runtime.note_account(account, identity=identity, kind=kind)

    def close(self):
        """Release the lease: the process and every thread it loaded stay for the connection's other chats."""
        self.runtime.release(self)
        self.closed.set()


class Runtime:
    """One shared app-server process, its leases, loaded threads, open turns and warm bases."""

    def __init__(self, key, connection_id, spawn, store=None, mode=None, login=None, agent_runtime=False):
        self.key, self.connection_id, self.mode, self.store, self.scope = key, connection_id, mode, store, None
        # Angelo's agent runtime (agent_runtime): checked for cacheAffinityKey once initialized (prepare).
        self.agent_runtime, self.cache_affinity, self.turn_cache_affinity, self.thread_keys = agent_runtime, False, False, {}
        # Taken before the process reads its login: a later change can only be noticed, never missed.
        self.login, self.login_stamp = login, login_stamp(login) if login is not None else None
        if self.login_stamp == UNREADABLE:
            raise LoginUnreadable()   # Before the spawn (``runtime_for`` pools nothing): no process on such a login.
        self.lock = threading.RLock()
        self.leases, self.owners, self.loaded, self.voice, self.abandoned = [], {}, set(), set(), set()
        self.turns = OpenTurns()
        self.turns.shared = True  # Left, never cleared, when a chat's provider leaves (request_fences).
        self.bases, self.warming, self.totals = {}, {}, {}  # variant -> base; warming thread -> record; totals
        self.forks = None  # Prediction forks: None until probed, then True or False.
        self.resumes = {}  # variant -> remembered-base resumes in this process (at most MAX_WARM_UPS)
        self.held = set()  # Variants whose remembered base another app-server holds (codex_bases._resume).
        self.account, self.account_kind, self.checks_generation, self._cached_checks = None, None, 0, None
        self.initialized, self.prepared, self.dead, self.retired = False, threading.Lock(), False, False
        self.opened_by = threading.current_thread().name   # For its log lines: which connect started it.
        self.rpc = spawn(self._event, self._request)

    # Dispatch -------------------------------------------------------------------

    def _event(self, method, params):
        if method == "host/disconnected":
            self._died(own=True)
            self.turns.observe(method, params)
            targets = list(self.leases)
        else:
            thread, orphan = _thread_of(params), None
            with self.lock:
                voice = thread in self.voice
                if not voice:  # codex_turns: realtime voice turns belong to the voice session.
                    self.turns.observe(method, params)
                if thread is not None and method == "thread/tokenUsage/updated" and isinstance(
                        params.get("tokenUsage"), dict):
                    self.totals[thread] = params["tokenUsage"].get("total")
                owner, record = self.owners.get(thread), self.warming.get(thread)
                targets = [owner] if owner else ([] if thread else list(self.leases))
                if method == "turn/started" and thread is not None and not (owner or record or voice):
                    orphan = _turn_of(params)  # Its chat let go before Codex reported the turn.
            if record is not None:
                codex_bases.observe(record, method, params)
            if orphan:
                self.turns.interrupt(self.rpc, thread, orphan)
        for lease in targets:
            lease.on_event(method, params)

    def _request(self, request_id, method, params):
        thread = _thread_of(params)
        with self.lock:
            owner, record, voice = self.owners.get(thread), self.warming.get(thread), thread in self.voice
        if owner is not None:
            owner.on_request(request_id, method, params)
        elif method == "item/tool/call":
            # Refused, then its turn ended (codex_delivery.refuse_stale_call): an unanswered or orphaned turn
            # stays open and takes the next turn/start on its thread. A warm-up that calls a tool is no base.
            self.rpc.respond(request_id, {"success": False, "contentItems": [{"type": "inputText",
                                                                              "text": _UNOWNED_CALL}]})
            if record is not None:
                record["polluted"] = True
            if not voice:
                self.turns.observe(method, params)
                self.turns.interrupt(self.rpc, thread, _turn_of(params))
        elif method in _APPROVALS:
            self.rpc.respond(request_id, {"decision": "decline"})
        else:
            self.rpc.write({"id": request_id, "error": {"code": -32601, "message":
                "This runtime request isn't enabled in the native Blender integration"}})

    def started(self, lease, params, result):
        """A ``turn/start`` answered on ``lease``: its turn is open, and ends at once if its chat let go first."""
        thread = params.get("threadId") if isinstance(params, dict) else None
        turn = (result.get("turn") or {}).get("id") if isinstance(result, dict) else None
        with self.lock:
            if thread in self.voice or not isinstance(turn, str):
                return
            self.turns.opened(thread, turn)
            orphan = self.owners.get(thread) is not lease
        if orphan:
            self.turns.interrupt(self.rpc, thread, turn)

    # Leases ---------------------------------------------------------------------

    def lease(self, on_event, on_request):
        lease = Lease(self, on_event, on_request)
        with self.lock:
            if self.dead or self.retired:  # The same lock as retire(): a retired process admits no new chat.
                raise Retired("This Codex app-server admits no new chat")
            self.leases.append(lease)
        return lease

    def own(self, lease, thread_id, voice=False):
        with self.lock:
            self.owners[thread_id] = lease
            self.loaded.add(thread_id)
            lease.threads.add(thread_id)
            if voice:
                self.voice.add(thread_id)

    def release(self, lease):
        with self.lock:
            if lease in self.leases:
                self.leases.remove(lease)
            owned = [thread for thread in lease.threads if self.owners.get(thread) is lease]
            for thread in owned:
                del self.owners[thread]
                if thread not in self.loaded:
                    self.thread_keys.pop(thread, None)
            last = self.retired and not self.leases
            ending = [] if last or self.dead else [(thread, turn) for thread in owned if thread not in self.voice
                                                   for turn in self.turns.open_on(thread)]
        if last:
            self.close()  # A retired process ends with its last chat, as that chat's own process did.
        for thread, turn in ending:  # As closing its own process ended it (interrupts run off this thread).
            self.turns.interrupt(self.rpc, thread, turn)

    def abandon(self, thread_id):
        """A turn on this thread never ended (codex_turns): no chat continues on it."""
        with self.lock:
            self.loaded.discard(thread_id)
            self.thread_keys.pop(thread_id, None)
            self.abandoned.add(thread_id)

    def is_abandoned(self, thread_id):
        with self.lock:
            return thread_id in self.abandoned

    def has_loaded(self, thread_id):
        with self.lock:
            return not self.dead and thread_id in self.loaded

    def has_base(self):
        """Whether a base is ready or being readied (a fork may follow: ``codex_bases.fork``).

        Never on a process with cache-affinity keys: its new chats start keyed threads instead.
        """
        with self.lock:
            return not self.dead and not self.cache_affinity and self.forks is not False and any(
                base["state"] in ("ready", "warming") for base in self.bases.values())

    def total(self, thread_id):
        with self.lock:
            return self.totals.get(thread_id)

    def check_login(self):
        """Retire on ``auth.json`` change; refuse without retiring on ``UNREADABLE`` (``LoginUnreadable``)."""
        if self.login is None:
            return
        stamp = login_stamp(self.login)
        if stamp == UNREADABLE:
            raise LoginUnreadable()
        if stamp != self.login_stamp:
            self.retire()
            raise Retired("The Codex login changed since this app-server started")

    def note_account(self, account, *, identity=None, kind=None): _cc().runtime_note_account(self, account, identity=identity, kind=kind)
    def cached_checks(self, mode, external, key_fingerprint=None, **kw): return _cc().runtime_cached_checks(self, mode, external, key_fingerprint, **kw)
    def store_checks(self, mode, external, models, key_fingerprint=None, **kw): return _cc().runtime_store_checks(self, mode, external, models, key_fingerprint, **kw)
    def invalidate_checks(self): _cc().runtime_invalidate_checks(self)

    def prepare(self, initialize):
        """``initialize`` once and verify ``cacheAffinityKey`` support on Angelo's agent runtime."""
        with self.prepared:
            if not self.initialized:
                agent = (initialize() or {}).get("userAgent")
                from .runtime_relay import launched
                lead = launched(self.rpc)   # A worker chat's process: whether it is the agent runtime is Angelo's word.
                self.agent_runtime = self.agent_runtime if lead is None else lead["kind"] != "own"
                scope = json.dumps([[str(part) for part in self.key], codex_build(agent)]).encode()
                self.scope = hashlib.sha256(scope).hexdigest()[:24]
                if self.agent_runtime:
                    verdict = cache_affinity.check(self.rpc)
                    if verdict != cache_affinity.SUPPORTED:  # Exited, no answer or the wrong build, each said so.
                        raise cache_affinity.CheckFailed(verdict)
                    self.cache_affinity = True
                self.initialized = True

    def retire(self):
        """Admit no new chat and close once the last one lets go (reauthentication, a sign-in, a failed check)."""
        with _POOL_LOCK:
            if _POOL.get(self.key) is self:
                del _POOL[self.key]
            _RETIRED.add(self)
        with self.lock:
            self.retired = True
            self.checks_generation += 1
            self._cached_checks = None
            idle = not self.leases
        if idle:
            self.close()

    def _died(self, own=False):
        """``own``: its process ended by itself (not Angelo's ``close``), which the worker logs."""
        with self.lock:
            first, self.dead = not self.dead, True
            if hasattr(self, "thread_keys"):
                self.thread_keys.clear()
            leases, warming = list(self.leases), list(self.warming.values())
        if first and own:   # Its pid, which connect started it and how far: the worker's record of its end.
            pid = getattr(getattr(getattr(self, "rpc", None), "process", None), "pid", None)   # Even mid-spawn.
            log("Angelo: a shared Codex app-server ended (pid %s, started by %s, %s, %d leases)" % (
                pid, self.opened_by, "ready" if self.initialized else "new", len(leases)))
        for record in warming:  # Its warm-up ends now, unfinished (no base), not after WARM_UP_SECONDS.
            record["done"].set()
        for lease in leases:
            lease.closed.set()
        _discard(self)

    def close(self):
        self._died()
        self.rpc.close()

    # Bases (codex_bases) --------------------------------------------------------

    def fork(self, variant):
        return codex_bases.fork(self, variant)

    def warm(self, variant, parameters, turn_options, stored_only=False, at_connect=False):
        return codex_bases.warm(self, variant, parameters, turn_options, stored_only, at_connect)


def codex_build(agent):
    """Codex build version from ``initialize`` ``userAgent`` (ignoring OS/terminal suffix)."""
    match = re.match(r"\s*[^\s/]+/(\S+)", agent) if isinstance(agent, str) else None
    return match.group(1) if match else agent


def transport(spawn, on_event, on_request, start, verify, key=None, connection_id=None, store=None, mode=None,
              login=None, agent_runtime=False):
    """``(rpc, models)``: lease of ``key``'s shared runtime, or a private process when ``key`` is None."""
    if key is None:
        rpc = spawn(on_event, on_request)
        try:
            start(rpc)
            return rpc, verify(rpc)
        except Exception as error:
            lost = ended(rpc)   # Read before ``close``, which ends it in any case.
            rpc.close()
            if lost and lost_runtime(error) and not isinstance(error, TransportClosed):
                raise TransportClosed(str(error)) from error   # It ended under the connect: nothing was sent.
            raise
    for _attempt in range(3):
        runtime, lease = runtime_for(key, connection_id, spawn, store, mode, login, agent_runtime), None
        try:
            runtime.prepare(lambda: start(runtime.rpc))  # noqa: B023 (called at once)
            runtime.check_login()
            lease = runtime.lease(on_event, on_request)
            return lease, verify(lease)
        except LoginUnreadable:
            raise   # Never retried, and its process is kept (``Runtime.check_login``); no lease was taken.
        except Exception as error:
            lost = ended(runtime.rpc)
            raced = isinstance(error, Retired) or runtime.retired  # Retired meanwhile, its process maybe closed.
            if not raced:
                runtime.retire()
            if lease is not None:
                lease.close()  # A retired process closes with its last chat.
            if not raced:
                if lost and lost_runtime(error) and not isinstance(error, TransportClosed):
                    raise TransportClosed(str(error)) from error   # It ended under the connect: nothing was sent.
                raise
    raise RpcError("The Codex connection kept changing while connecting; send the message again")


# The process-wide pool ------------------------------------------------------------

_POOL, _RETIRED, _POOL_LOCK = {}, set(), threading.Lock()


def runtime_for(key, connection_id, spawn, store=None, mode=None, login=None, agent_runtime=False):
    """The live runtime for ``key``; an idle runtime of the connection under another key retires and closes."""
    to_close = []
    with _POOL_LOCK:
        runtime = _POOL.get(key)
        if runtime is not None and (runtime.dead or runtime.retired or ended(runtime.rpc)):
            del _POOL[key]
            runtime = None
        stale = []
        for other_key, other in _POOL.items():
            same_conn = (other.connection_id == connection_id if connection_id is not None
                         else other.connection_id is None and other.mode == mode)
            if same_conn and other_key != key:
                with other.lock:
                    if not other.leases:
                        other.retired, other.checks_generation, other._cached_checks = True, other.checks_generation + 1, None
                        stale.append((other_key, other))
        for other_key, other in stale:
            del _POOL[other_key]
            _RETIRED.add(other)
            to_close.append(other)
        if runtime is None:
            runtime = _POOL[key] = Runtime(key, connection_id, spawn, store, mode, login, agent_runtime)
    for other in to_close:
        with other.lock:
            idle = not other.leases
        if idle:
            other.close()
    return runtime


def _discard(runtime):
    with _POOL_LOCK:
        if _POOL.get(runtime.key) is runtime:
            del _POOL[runtime.key]
        _RETIRED.discard(runtime)


def _retire(matches):
    with _POOL_LOCK:
        retiring = [runtime for runtime in _POOL.values() if matches(runtime)]
    for runtime in retiring:
        runtime.retire()


def retire_connection(connection_id):
    """Reauthentication, removal or a replaced key: the connection's next chat starts a new process."""
    _retire(lambda runtime: runtime.connection_id == connection_id)


def retire_mode(mode):
    """A sign-in of the mode's default (reused native) login: every app-server of that mode is retired."""
    _retire(lambda runtime: runtime.mode == mode)


def retire_login(path):
    """A status check found the login file's profile signed out: its app-servers are retired."""
    _retire(lambda runtime: runtime.login == path)


def invalidate_checks(connection_id=None, *, mode=None, codex_home=None, key=None, invalidate_all=False):
    """Invalidate cached connect checks on matching pooled runtimes (never all unless ``invalidate_all=True``)."""
    with _POOL_LOCK:
        if invalidate_all:
            runtimes = list(_POOL.values())
        elif key is not None:
            runtimes = [_POOL[key]] if key in _POOL else []
        elif connection_id is not None:
            runtimes = [r for r in _POOL.values() if r.connection_id == connection_id]
        elif mode is not None:
            runtimes = [r for r in _POOL.values() if r.connection_id is None and r.mode == mode
                        and (codex_home is None or (isinstance(r.key, tuple) and len(r.key) >= 3 and r.key[2] == codex_home))]
        else:
            runtimes = []
    for r in runtimes:
        r.invalidate_checks()


def close_all(timeout=2.0):
    """The add-on unloads: every shared process closes and pending warm-ups flush within ``timeout``."""
    deadline = time.monotonic() + timeout
    with _POOL_LOCK:
        closing = list(_POOL.values()) + list(_RETIRED)
    for runtime in closing:
        runtime.close()
    codex_bases.wait_warm_ups(deadline, [runtime.store for runtime in closing if runtime.store is not None])
