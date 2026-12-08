# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JSON-RPC 2.0 over the stdio of the official Antigravity CLI's ACP server (``agy acp``). Standard library only, no bpy.

The Agent Client Protocol frames one JSON object per line, UTF-8, in both directions (agentclientprotocol.com,
"Transports"). This module owns the framing and nothing of the protocol's meaning (``antigravity_session``):

* ``send`` writes a request and returns its ``Pending``; ``wait`` waits for the answer, bounded by a deadline that
  starts when the request was queued. ``request`` is both. ``notify`` writes a notification. Every write goes through
  one writer thread in the order it was queued (a caller that queues under its own lock fixes the order on the wire),
  and a write that the child does not take within ``WRITE_SECONDS`` ends the connection: no caller, and never the
  reader, blocks on a child that stopped reading.
* Answers are matched by id (an integer, never a Boolean). Requests the agent sends go to ``on_request``, whose answer
  is queued like any write; notifications go to ``on_notification``.
* The connection fails closed. The pipes are bytes: a line that is not strict UTF-8 JSON-RPC 2.0 (an object; exactly
  one of ``result`` and ``error`` in a response; an integer or string id), a response to an id never sent, a line
  over ``LINE_LIMIT`` bytes, a last line without its newline, or a callback that raises marks the connection
  ``MALFORMED``; the end of output marks it ``DISCONNECTED``. Whichever way the reader stops, every waiting request
  fails at once with that reason and the process is ended: its whole process group where it has one
  (``process_group``: Angelo starts the runtime in a session of its own on macOS and Linux; on Windows
  ``child_process`` ends the job). The leader's own exit ends it too (``_watch_leader``), after its last output is
  read: a descendant that still holds the output open never keeps a turn waiting. Nothing is retried here.
* Nothing the agent writes on stderr is read into Angelo: the CLI may print account details there. It is drained and
  dropped so the pipe never fills.
"""

import json
import os
import queue
import signal
import threading
import time

LINE_LIMIT = 32 * 1024 * 1024   # One message, in bytes: a long tool result with pictures stays far below.
WRITE_SECONDS = 30.0
LEADER_POLL = 1.0    # How often the leader's exit is looked for (``_watch_leader``).
LEADER_GRACE = 5.0   # After the leader exits, how long its last output may take to be read before the end.
DISCONNECTED, MALFORMED, CLOSED, TIMEOUT = "disconnected", "malformed", "closed", "timeout"


class AcpError(RuntimeError):
    """A JSON-RPC error response: ``code`` and the agent's ``message`` (never shown raw: ``antigravity_session``)."""

    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code, self.data = code, data


class AcpEnded(RuntimeError):
    """The connection ended before the answer: ``reason`` is DISCONNECTED, MALFORMED, CLOSED or TIMEOUT. ``written``
    says whether the request had reached the child's input (False: it certainly never did)."""

    def __init__(self, reason, detail="", written=None):
        super().__init__(detail or reason)
        self.reason, self.written = reason, written


class Pending:
    """A request's answer slot. ``written`` is False only while the request certainly never reached the child: it
    turns True the moment its write begins (a child may read a request whose write then fails or is cut short), and
    ``sent`` is set once the whole line is in the pipe."""
    __slots__ = ("method", "done", "result", "error", "queued", "written", "sent", "withdrawn", "settled",
                 "on_answer")

    def __init__(self, method, on_answer=None):
        self.method, self.done, self.result, self.error = method, threading.Event(), None, None
        self.queued, self.written, self.sent = time.monotonic(), False, threading.Event()
        self.withdrawn = False   # Its waiter gave up before the write began: the writer never starts it.
        self.settled = threading.Event()   # Its write is over: whole (``sent``), failed, or never to begin.
        self.on_answer = on_answer   # Called on the reader's thread as the answer (or the end) arrives, before
        # any waiter wakes: a turn's queued work closes with its terminal reply, not when a waiting thread runs.

    def answer(self):
        callback, self.on_answer = self.on_answer, None
        if callback is not None:
            try:
                callback(self)   # Its ``result`` or ``error`` is set: the reader's order, before later messages.
            except Exception:   # noqa: BLE001 - an observer never keeps the answer from its waiter.
                pass
        self.done.set()


def _identity(value):
    return isinstance(value, int) and not isinstance(value, bool)


class AcpConnection:
    """One ACP server process with binary stdin/stdout/stderr pipes."""

    def __init__(self, process, *, on_notification=None, on_request=None, on_end=None, process_group=False):
        # The group is the child's own pid (it was started in a session of its own): kept from here, so a leader that
        # exited and was reaped never loses its surviving descendants.
        self.process = process
        self.process_group = getattr(process, "pid", None) if process_group and os.name != "nt" else None
        self._on_notification, self._on_request, self._on_end = on_notification, on_request, on_end
        self._lock = threading.Lock()
        self._pending, self._next = {}, 1
        self._abandoned = set()   # Ids whose waiter gave up (a deadline): a late answer is dropped, not malformed.
        self._serving = set()     # Ids of the agent's requests whose answers are not yet written: never reused.
        self._writes = queue.Queue()
        self.ended = None         # The reason the connection ended, once it has.
        self._no_writes = False   # Set under ``_lock`` the moment the reader finds it malformed: nothing more begins.
        self.detail = ""
        self.closed = threading.Event()   # Set once it ends: a turn's delivery owner closes with it.
        self._read_done = threading.Event()

    # Lifecycle -------------------------------------------------------------------------------------------------

    def start(self):
        """Start the reader, the writer and the stderr drain; if any cannot start, the process is ended."""
        try:
            for target, name in ((self._read, "AngeloAcpReader"), (self._write_loop, "AngeloAcpWriter"),
                                 (self._drain_stderr, "AngeloAcpStderr"), (self._watch_leader, "AngeloAcpLeader")):
                threading.Thread(target=target, daemon=True, name=name).start()
        except RuntimeError as error:
            self._end(CLOSED, "no thread could start")
            raise AcpEnded(CLOSED, str(error), written=False) from error
        return self

    def close(self):
        """End the process (its whole group or job) and fail every waiting request. Safe to call more than once."""
        self._end(CLOSED, "closed by Angelo")

    def alive(self):
        return self.ended is None and self.process.poll() is None

    def _end(self, reason, detail=""):
        with self._lock:
            first = self.ended is None
            if first:
                self.ended, self.detail = reason, detail
                self.closed.set()
            pending, self._pending = list(self._pending.values()), {}
        for waiter in pending:
            waiter.error = AcpEnded(self.ended, self.detail, written=waiter.written)
            if not waiter.written:
                waiter.settled.set()   # Admission sees the end under the lock: it never begins now.
            waiter.answer()
        if first:
            self._writes.put(None)   # The writer stops.
            try:   # Off the caller's thread: Angelo's UI pump may be the one that closes it (end_ineligible).
                threading.Thread(target=end_process, args=(self.process, self.process_group), daemon=True,
                                 name="AngeloAcpEnd").start()
            except RuntimeError:
                end_process(self.process, self.process_group)
            if self._on_end is not None:
                try:
                    self._on_end(reason)
                except Exception:   # noqa: BLE001 - the end is final whatever an observer does.
                    pass

    # Writing ---------------------------------------------------------------------------------------------------

    def _queue(self, message, waiter=None, recheck=None):
        """Queue ``message`` for the writer. ``recheck`` (an answer that grants something): asked again just before
        its write is admitted; when it says no, a cancellation is written instead (``_serve``)."""
        data = (json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._lock:
            if self.ended is not None:
                raise AcpEnded(self.ended, self.detail, written=False)
            self._writes.put((data, waiter, recheck, message.get("id") if recheck is not False else None))

    def _write_loop(self):
        stream = self.process.stdin
        while True:
            item = self._writes.get()
            if item is None or self.ended is not None:
                return   # Closed: nothing queued behind the close is ever written.
            data, waiter, recheck, served = item
            if callable(recheck):
                try:
                    granted = recheck()
                except Exception:   # noqa: BLE001 - a grant that can't be confirmed is not given.
                    granted = False
                if not granted:   # The grant expired while it waited: a cancellation, never a stale approval.
                    data = (json.dumps({"jsonrpc": "2.0", "id": served, "result": {"outcome": {"outcome": "cancelled"}}},
                                       ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            finished = threading.Event()
            failure = []
            with self._lock:   # Admission and ``_end`` share the lock: a write either begins before the end, marked
                if self.ended is not None or self._no_writes:   # possibly delivered, or never begins.
                    return
                if waiter is not None and waiter.withdrawn:
                    waiter.settled.set()
                    continue
                if waiter is not None:
                    waiter.written = True   # From here the child may have read it (module docstring).
                if recheck is not None:
                    self._serving.discard(served)   # Its answer is written: the id may be used again.

            def write():
                try:
                    view = memoryview(data)
                    while view:   # A raw pipe may take part of a line: the rest follows.
                        count = stream.write(view)
                        if count is None:
                            raise OSError("the pipe took nothing")
                        view = view[count:]
                    stream.flush()
                except (OSError, ValueError) as error:
                    failure.append(error)
                finally:
                    finished.set()
            try:
                threading.Thread(target=write, daemon=True, name="AngeloAcpWrite").start()
            except RuntimeError:   # No thread for the write: it never began, and nothing after it may.
                if waiter is not None:
                    with self._lock:
                        waiter.written = False
                self._end(CLOSED, "no thread could write")
                if waiter is not None:
                    waiter.settled.set()
                return
            if not finished.wait(WRITE_SECONDS):
                self._end(TIMEOUT, "the runtime stopped reading its input")
                if waiter is not None:
                    waiter.settled.set()
                return
            if failure:
                self._end(DISCONNECTED, "its input closed")
                if waiter is not None:
                    waiter.settled.set()
                return
            if waiter is not None:
                waiter.sent.set()
                waiter.settled.set()

    def send(self, method, params, on_answer=None):
        """Queue a request; its ``Pending`` (``wait`` reads the answer). ``on_answer`` (Pending's) is called on the
        reader's thread when its answer or the connection's end arrives."""
        waiter = Pending(method, on_answer)
        with self._lock:
            if self.ended is not None:
                raise AcpEnded(self.ended, self.detail, written=False)
            identity, self._next = self._next, self._next + 1
            self._pending[identity] = waiter
        try:
            self._queue({"jsonrpc": "2.0", "id": identity, "method": method, "params": params}, waiter)
        except AcpEnded:
            with self._lock:
                self._pending.pop(identity, None)
            raise
        return _Ticket(self, identity, waiter)

    def wait(self, ticket, timeout):
        """The result of a sent request; AcpError for an error response, AcpEnded when it ended or ``timeout``
        seconds passed since it was queued."""
        waiter = ticket.waiter
        remaining = max(0.0, timeout - (time.monotonic() - waiter.queued))
        if not waiter.done.wait(remaining):
            with self._lock:   # Under the writer's lock: a write not begun now never begins (``withdrawn``).
                if self._pending.pop(ticket.identity, None) is not None:
                    self._abandoned.add(ticket.identity)
                waiter.withdrawn = not waiter.written
                written = waiter.written
            if not written:
                waiter.settled.set()
            if not waiter.done.is_set():
                raise AcpEnded(TIMEOUT, "%s had no answer within %d seconds" % (waiter.method, timeout),
                               written=written)
        if waiter.error is not None:
            raise waiter.error
        return waiter.result

    def wait_sent(self, ticket, timeout=None):
        """Whether the request's whole line reached the child's input: waits until its write is over (it was sent,
        failed, or will never begin; every write ends within ``WRITE_SECONDS`` of beginning, and the connection's end
        settles every write not begun), or ``timeout`` seconds."""
        ticket.waiter.settled.wait(timeout)
        return ticket.waiter.sent.is_set()

    def request(self, method, params, timeout):
        return self.wait(self.send(method, params), timeout)

    def notify(self, method, params):
        self._queue({"jsonrpc": "2.0", "method": method, "params": params})

    # Reading ---------------------------------------------------------------------------------------------------

    def _read(self):
        reason, detail = DISCONNECTED, "its output ended"
        stream = self.process.stdout
        try:
            while True:
                line = stream.readline(LINE_LIMIT + 1)
                if not line:
                    return
                if len(line) > LINE_LIMIT:
                    reason, detail = MALFORMED, "a message over the size limit"
                    return
                if not line.endswith(b"\n"):
                    reason, detail = MALFORMED, "a message without its line end"
                    return
                if not line.strip():
                    continue
                problem = self._dispatch(line)
                if problem:
                    reason, detail = MALFORMED, problem
                    return
        except (OSError, ValueError):
            reason, detail = DISCONNECTED, "its output closed"
        except Exception as error:   # noqa: BLE001 - whatever stops the reader ends the connection.
            reason, detail = MALFORMED, "a message Angelo could not read (%s)" % type(error).__name__
        finally:
            self._read_done.set()
            self._end(reason, detail)

    def _watch_leader(self):
        """End the connection once its leader has exited and its last output was read (or ``LEADER_GRACE`` passed):
        the output's end alone is not enough, since a descendant may hold the pipe open."""
        try:
            while not self.closed.wait(LEADER_POLL):
                if self.process.poll() is not None:
                    break
            else:
                return
        except (OSError, ValueError):
            return
        if not self._read_done.wait(LEADER_GRACE):
            self._end(DISCONNECTED, "its process exited")

    def _dispatch(self, line):
        """Handle one line; a problem string makes the connection MALFORMED."""
        try:
            message = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_members, parse_constant=_no_constant,
                                 parse_float=_finite)
        except _Duplicate as problem:
            return "a message with %s" % ("a member named twice" if "twice" in str(problem) else "a non-JSON constant")
        except (UnicodeDecodeError, ValueError):
            return "a line that is not UTF-8 JSON"
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return "a message that is not JSON-RPC 2.0"
        if "method" in message and ("result" in message or "error" in message):
            return "a message that is both a request and a response"
        if "method" in message:
            method = message["method"]
            if not isinstance(method, str):
                return "a message whose method is not a string"
            params = message.get("params", {})
            if "id" in message:
                return self._serve(message["id"], method, params)
            if self._on_notification is not None:
                try:
                    self._on_notification(method, params)
                except Exception as error:   # noqa: BLE001 - an observer that cannot read it ends the session.
                    return "a notification Angelo could not read (%s)" % type(error).__name__
            return None
        identity = message.get("id")
        if ("result" in message) == ("error" in message):
            return "a response with neither or both of a result and an error"
        if not _identity(identity):
            return "a response whose id is not an integer"
        with self._lock:   # A request whose write has not begun can't have been read: an answer to it is no answer.
            waiter = self._pending.get(identity)
            if waiter is not None and not waiter.written:
                self._no_writes = True   # No write begins from here; the end settles this one, still pending.
                return "an answer to a request not yet sent"
            self._pending.pop(identity, None)
            abandoned = identity in self._abandoned
            self._abandoned.discard(identity)
        if waiter is None:
            return None if abandoned else "an answer to a request Angelo never sent"
        if "error" in message:
            error = message["error"]
            if not (isinstance(error, dict) and _identity(error.get("code")) and isinstance(error.get("message"), str)):
                waiter.error = AcpEnded(MALFORMED, "an error without its code and message", written=waiter.written)
                waiter.answer()
                return "an error without its code and message"
            waiter.error = AcpError(error["code"], error["message"], error.get("data"))
        else:
            waiter.result = message["result"]
        waiter.answer()
        return None

    def _serve(self, identity, method, params):
        if not (_identity(identity) or isinstance(identity, str)):
            return "a request whose id is neither an integer nor a string"
        with self._lock:
            if identity in self._serving:
                return "a request reusing the id of one not yet answered"   # Its answers could be confused.
            self._serving.add(identity)
        if self._on_request is None:
            outcome = ("error", -32601, "Method not found")
        else:
            try:
                outcome = self._on_request(method, params)
            except Exception as error:   # noqa: BLE001 - an unanswerable request ends the session (fail closed).
                return "a request Angelo could not answer (%s)" % type(error).__name__
        answer = ({"jsonrpc": "2.0", "id": identity, "result": outcome[1]} if outcome[0] == "result" else
                  {"jsonrpc": "2.0", "id": identity, "error": {"code": outcome[1], "message": outcome[2]}})
        recheck = outcome[2] if outcome[0] == "result" and len(outcome) > 2 and callable(outcome[2]) else True
        try:   # The writer thread writes it: the reader never waits on the child's input.
            self._queue(answer, recheck=recheck)
        except AcpEnded:
            return None
        return None

    def _drain_stderr(self):
        stream = getattr(self.process, "stderr", None)
        if stream is None:
            return
        try:
            while stream.read(65536):
                pass
        except (OSError, ValueError):
            pass


class _Ticket:
    __slots__ = ("connection", "identity", "waiter")

    def __init__(self, connection, identity, waiter):
        self.connection, self.identity, self.waiter = connection, identity, waiter


def end_process(process, process_group=None, grace=5.0):
    """Terminate, then kill, and reap: the whole process group ``process_group`` (the child's own, kept from its
    start, POSIX), else the process; on Windows ``child_process`` ends its job (``drain_job`` where it kept one)."""
    group = process_group if isinstance(process_group, int) and process_group > 0 else None
    if group is not None and os.name != "nt" and group == os.getpgrp():
        group = None   # Never Angelo's own group.

    def signal_all(number):
        try:
            if group is not None:
                os.killpg(group, number)
            elif process.poll() is None:
                (process.terminate if number == signal.SIGTERM else process.kill)()
        except (OSError, ValueError):
            pass
    try:
        if process.poll() is None or group is not None:
            signal_all(signal.SIGTERM)
            try:
                process.wait(grace)
            except Exception:   # noqa: BLE001 - subprocess.TimeoutExpired or a relay's own error: kill it.
                pass
            signal_all(signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
            try:
                process.wait(grace)
            except Exception:   # noqa: BLE001
                pass
    except (OSError, ValueError):
        pass
    drain = getattr(process, "drain_job", None)   # A Windows job kept past the leader's exit (child_process).
    if callable(drain):
        try:
            drain(time.monotonic() + grace)
        except Exception:   # noqa: BLE001 - best effort: the job object closes with the process handle.
            pass
    try:
        if getattr(process, "stdin", None) is not None:
            process.stdin.close()
    except (OSError, ValueError):
        pass


class _Duplicate(ValueError):
    pass


def _finite(text):
    """A JSON number with a fraction or exponent, refused when it doesn't fit a float (``1e999``: infinity)."""
    import math
    value = float(text)
    if not math.isfinite(value):
        raise _Duplicate("a non-JSON constant (%s)" % text[:20])
    return value


def _no_constant(name):
    raise _Duplicate("a non-JSON constant (%s)" % name)   # NaN or Infinity: never read as a number.


def _unique_members(pairs):
    """A JSON object whose members are all named once (``json.loads``' ``object_pairs_hook``); else ``_Duplicate``."""
    members = dict(pairs)
    if len(members) != len(pairs):
        raise _Duplicate("a member named twice")
    return members
