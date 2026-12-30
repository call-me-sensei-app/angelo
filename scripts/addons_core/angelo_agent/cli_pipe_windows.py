# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The local CLI's Windows transport: a named pipe that only this user can open, through ``ctypes`` alone.

``external_cli`` listens on the Unix socket elsewhere; on Windows it listens here, with the same handshake, frames,
limits and handler (``doc/angelo/external_cli.rst``, "Transport and authentication"). The objects below behave as
much of a socket as ``external_cli_protocol`` uses (``settimeout``, ``recv``, ``sendall``, ``shutdown``,
``close``), so the protocol code is shared unchanged.

Who can connect, in the order Windows and Angelo check it:

* **The name** is ``\\\\.\\pipe\\angelo-cli-<32 random hex>``, new at every start and written to the owner-only
  endpoint record. Pipe names are listable by any user; the random name only keeps anyone from creating it first.
* **The first instance** is created with ``FILE_FLAG_FIRST_PIPE_INSTANCE``: if anything already holds the name, the
  start fails instead of joining it. Every instance is kept only when Angelo owns it (``pipe_owner``), so one made
  while Angelo held none can never join another user's pipe.
* **Its access list** is protected and has one entry: this user's SID, full access, plus a High mandatory label when
  Angelo runs elevated. Another user's process (an administrator's included) cannot open it or add an instance
  (``FILE_CREATE_PIPE_INSTANCE``), and a non-elevated process can't open an elevated Angelo's.
* **``PIPE_REJECT_REMOTE_CLIENTS``**: a client on another computer (SMB) is refused by the kernel.
* **The client's SID**, before any frame: the client's first byte is a fixed preamble; the server reads it within the
  frame deadline (Windows lets a server impersonate only once it has read from the pipe), impersonates the client at
  identification level, reads the thread token's user and closes on another user's SID or any failure, before it sends
  the challenge. The process ID is read for display and audit only.
* **The server** is checked by the client: the pipe's server process must be the endpoint record's PID and its owner
  this user (or Administrators, for an elevated Angelo) before anything is written, and the server must then prove
  the per-launch token (the shared handshake).

All I/O is overlapped, so each operation has the frame deadline a socket timeout gives on POSIX: a timed-out read or
write is cancelled and waited for before its buffer is released, and ``shutdown`` from another thread cancels what
is waiting. Importable on every platform (host tests stub the API); only Windows calls it.
"""

import ctypes
import secrets
import threading
import time

from .cli_pipe_windows_api import (  # noqa: F401  (re-exported: callers and tests use cli_pipe_windows.<name>)
    process_integrity, pipe_integrity, HIGH_INTEGRITY, TOKEN_INTEGRITY_LEVEL,
    PIPE_PREFIX, GENERIC_READ, GENERIC_WRITE, PIPE_ACCESS_DUPLEX, FILE_FLAG_OVERLAPPED,
    FILE_FLAG_FIRST_PIPE_INSTANCE, PIPE_TYPE_BYTE, PIPE_READMODE_BYTE, PIPE_WAIT, PIPE_REJECT_REMOTE_CLIENTS,
    OPEN_EXISTING, SECURITY_SQOS_PRESENT, SECURITY_IDENTIFICATION, PROCESS_QUERY_LIMITED_INFORMATION, TOKEN_QUERY,
    TOKEN_USER, WAIT_OBJECT_0, WAIT_TIMEOUT, INFINITE, ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED,
    ERROR_BROKEN_PIPE, ERROR_PIPE_BUSY, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED, ERROR_PIPE_CONNECTED,
    ERROR_OPERATION_ABORTED, ERROR_IO_PENDING, SDDL_REVISION_1, PREAMBLE, SE_KERNEL_OBJECT,
    OWNER_SECURITY_INFORMATION, LABEL_SECURITY_INFORMATION, MEDIUM_INTEGRITY, BUFFER, INVALID_HANDLE, _CLOSED_READ,
    OVERLAPPED, SECURITY_ATTRIBUTES, _cached, _api, _error, _valid)


class PipeTaken(OSError):
    """Another owner holds the pipe's name: the listener can't go on under it (break-it review 2, finding 4)."""


class PeerRefused(OSError):
    """The connection's other end is not this user (or could not be confirmed to be)."""


def new_name():
    """A fresh pipe name nobody can guess: the endpoint record is the only place it is written."""
    return PIPE_PREFIX + secrets.token_hex(16)


def _token_user(token):
    """The text SID of the user a token belongs to."""
    kernel32, advapi32, wintypes = _api()
    size = wintypes.DWORD()
    advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))   # Asks the size; fails by design.
    buffer = ctypes.create_string_buffer(max(size.value, 1))
    if not advapi32.GetTokenInformation(token, TOKEN_USER, buffer, size, ctypes.byref(size)):
        raise _error("GetTokenInformation")
    text = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer(buffer).value, ctypes.byref(text)):
        raise _error("ConvertSidToStringSidW")
    try:
        return text.value
    finally:
        kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))


def this_user():
    """This process's user SID (``file_owner`` caches the same answer)."""
    from . import file_owner
    return file_owner._windows_own()[0]


ADMINISTRATORS = "S-1-5-32-544"   # What an elevated process records as the owner of what it creates.


def own_owners():
    """The owners an object of this user's own may carry: this process token's user and its default owner (the
    Administrators group for an elevated administrator)."""
    from . import file_owner
    return set(file_owner._windows_own())


def pipe_owner(handle):
    """The owner SID of the pipe (kernel object) behind ``handle``, as text. Raises ``OSError``."""
    kernel32, advapi32, _wintypes = _api()
    owner, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    status = advapi32.GetSecurityInfo(handle, SE_KERNEL_OBJECT, OWNER_SECURITY_INFORMATION, ctypes.byref(owner), None,
                                      None, None, ctypes.byref(descriptor))
    if status:
        raise _error("GetSecurityInfo", status)
    try:
        from . import file_owner
        return file_owner._sid_text(file_owner._api(), owner.value)   # The SID lives in the descriptor, freed below.
    finally:
        kernel32.LocalFree(descriptor)


def user_only_sddl(sid, integrity=None):
    """A protected DACL with one entry: ``sid``, full access. No inheritance, no other principal. When Angelo runs at
    high integrity or above (elevated), a High mandatory label too, no write-up and no read-up: a process of the same
    user that is not elevated cannot open it, so it cannot drive an elevated Angelo across UAC (break-it review 1,
    finding 6)."""
    if not sid.startswith("S-") or any(ch not in "S-0123456789" for ch in sid):
        raise ValueError("Not a SID")
    label = "S:(ML;;NWNR;;;HI)" if integrity is not None and integrity >= HIGH_INTEGRITY else ""
    return "D:P(A;;GA;;;%s)%s" % (sid, label)


class PipeConnection:
    """One connected end of the pipe (either side), shaped like the parts of a socket the protocol uses."""

    def __init__(self, handle):
        self._handle, self._timeout, self._lock = handle, None, threading.Lock()
        self._shut = self._closing = False
        self._event, self._in_flight = None, 0

    def settimeout(self, value):
        self._timeout = value

    def fileno(self):
        return self._handle

    def _operation(self, start, length):
        """Run one overlapped ReadFile/WriteFile within the timeout; returns the bytes transferred."""
        kernel32, _advapi32, wintypes = _api()
        done = wintypes.DWORD()
        with self._lock:   # Never started after shutdown/close; keep handles alive until wait completes.
            if self._shut or self._closing or self._handle is None:
                raise OSError(ERROR_OPERATION_ABORTED, "The connection was shut down")
            if self._event is None:   # ReadFile and WriteFile reset it as each operation starts.
                self._event = kernel32.CreateEventW(None, True, False, None)
                if not _valid(self._event):
                    self._event = None
                    raise _error("CreateEventW")
            handle, event = self._handle, self._event
            overlapped = OVERLAPPED(hEvent=event)
            self._in_flight += 1
            try:
                started = start(handle, ctypes.byref(overlapped))
                code = 0 if started else ctypes.get_last_error()
            except BaseException:
                self._in_flight -= 1
                raise
        try:
            if code and code != ERROR_IO_PENDING: return -code
            if code == ERROR_IO_PENDING:
                wait = INFINITE if self._timeout is None else max(0, int(self._timeout * 1000))
                if kernel32.WaitForSingleObject(event, wait) == WAIT_TIMEOUT:
                    kernel32.CancelIoEx(handle, ctypes.byref(overlapped))
                    kernel32.GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(done), True)
                    raise TimeoutError("timed out")
            if not kernel32.GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(done), True):
                return -ctypes.get_last_error()
            return done.value
        finally:
            close_h = close_e = None
            with self._lock:
                self._in_flight -= 1
                if self._in_flight == 0 and self._closing:
                    close_h, self._handle = self._handle, None
                    close_e, self._event = self._event, None
            if close_h is not None: kernel32.CloseHandle(close_h)
            if close_e is not None: kernel32.CloseHandle(close_e)

    def recv(self, size):
        kernel32, _advapi32, _wintypes = _api()
        buffer = ctypes.create_string_buffer(max(1, size))
        count = self._operation(lambda h, overlapped: kernel32.ReadFile(h, buffer, size, None, overlapped), size)
        if count < 0:
            if -count in _CLOSED_READ: return b""
            raise _error("ReadFile", -count)
        return buffer.raw[:count]

    def sendall(self, data):
        kernel32, _advapi32, _wintypes = _api()
        view = memoryview(bytes(data))
        while view:
            chunk = ctypes.create_string_buffer(bytes(view[:1 << 20]), len(view[:1 << 20]))
            length = len(chunk)
            count = self._operation(lambda h, overlapped: kernel32.WriteFile(h, chunk, length, None, overlapped), length)
            if count < 0:
                if -count in _CLOSED_READ: raise BrokenPipeError(-count, "The other end closed the pipe")
                raise _error("WriteFile", -count)
            if count == 0: raise BrokenPipeError(ERROR_NO_DATA, "The pipe accepted no data")
            view = view[count:]

    def shutdown(self, _how=None):
        """From any thread: what waits on this connection ends now, and nothing new starts."""
        kernel32, _advapi32, _wintypes = _api()
        with self._lock:
            self._shut = True
            if self._handle is not None: kernel32.CancelIoEx(self._handle, None)

    def close(self):
        kernel32, _advapi32, _wintypes = _api()
        close_h = close_e = None
        with self._lock:
            self._shut = self._closing = True
            if self._in_flight > 0:
                if self._handle is not None: kernel32.CancelIoEx(self._handle, None)
            else:
                close_h, self._handle = self._handle, None
                close_e, self._event = self._event, None
        if close_h is not None:
            kernel32.CancelIoEx(close_h, None)
            kernel32.CloseHandle(close_h)   # Written data stays readable by the client until it reads it.
        if close_e is not None: kernel32.CloseHandle(close_e)

    def __enter__(self): return self
    def __exit__(self, *_exc): self.close()


_descriptors = {}   # SDDL -> its binary security descriptor, built once (this user and level don't change).


def _descriptor():
    """The pipe's security descriptor (``user_only_sddl`` for this process), kept for the process's life."""
    sddl = user_only_sddl(this_user(), process_integrity())
    if sddl not in _descriptors:
        _kernel32, advapi32, _wintypes = _api()
        descriptor = ctypes.c_void_p()
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1,
                                                                             ctypes.byref(descriptor), None):
            raise _error("ConvertStringSecurityDescriptorToSecurityDescriptorW")
        _descriptors[sddl] = descriptor
    return _descriptors[sddl]


class PipeListener:
    """The server's pending instance and the accept loop's ``accept`` (``TimeoutError`` when nobody came)."""

    def __init__(self, name, max_instances):
        self.name, self.max_instances = name, max_instances
        self._timeout = 0.2
        self._pending = None   # (handle, event, OVERLAPPED) waiting in ConnectNamedPipe.
        self._closed = False
        self._first = True
        self._taken = None   # PipeTaken from re-arming after a hand-over: the next accept raises it.
        self._lock = threading.Lock()
        self._wait_cond = threading.Condition(self._lock)
        self._waiting = 0
        self._deferred_events = []

    def settimeout(self, value):
        self._timeout = value

    def open(self):
        """Create the first instance (the name must be free) and start waiting for a client. Raises ``OSError``."""
        self._arm()

    def _create(self):
        kernel32, _advapi32, _wintypes = _api()
        attributes = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), _descriptor(), 0)
        mode = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | (FILE_FLAG_FIRST_PIPE_INSTANCE if self._first else 0)
        handle = kernel32.CreateNamedPipeW(self.name, mode, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT
                                           | PIPE_REJECT_REMOTE_CLIENTS, self.max_instances, BUFFER, BUFFER, 0,
                                           ctypes.byref(attributes))
        if not _valid(handle):
            raise _error("CreateNamedPipeW")
        # An instance joins whatever pipe holds the name: one another user created in a moment when Angelo held no
        # instance would hand over its descriptor. Only an instance Angelo owns is kept (break-it review 1, finding 4).
        try:
            owner = pipe_owner(handle)
        except OSError:
            owner = None
        if owner not in own_owners():
            kernel32.CloseHandle(handle)
            raise PipeTaken(ERROR_ACCESS_DENIED, "The pipe's name is held by another owner (%s)" % owner)
        self._first = False
        return handle

    def _arm(self):
        kernel32, _advapi32, _wintypes = _api()
        handle = self._create()
        event = kernel32.CreateEventW(None, True, False, None)
        if not _valid(event):
            kernel32.CloseHandle(handle)
            raise _error("CreateEventW")
        overlapped = OVERLAPPED(hEvent=event)
        connected = False
        if not kernel32.ConnectNamedPipe(handle, ctypes.byref(overlapped)):
            code = ctypes.get_last_error()
            if code == ERROR_PIPE_CONNECTED:
                connected = True   # A client opened it between creation and the wait; no event will fire.
            elif code != ERROR_IO_PENDING:
                kernel32.CloseHandle(event)
                kernel32.CloseHandle(handle)
                raise _error("ConnectNamedPipe", code)
        self._pending = (handle, event, overlapped, connected)

    def accept(self):
        """``(PipeConnection, None)`` for the next client within the timeout. A fresh instance is waiting before the
        connected one is returned, so the name is never free."""
        kernel32, _advapi32, wintypes = _api()
        with self._lock:
            if self._closed:
                raise OSError(ERROR_OPERATION_ABORTED, "The listener is closed")
            if self._taken is not None:
                raise self._taken
            if self._pending is None:
                try:
                    self._arm()
                except PipeTaken:
                    raise
                except OSError:
                    time.sleep(min(self._timeout or 0.2, 0.2))   # Every instance busy: as a timeout, try again.
                    raise TimeoutError("no instance available") from None
            handle, event, overlapped, connected = self._pending
            if not connected:
                self._waiting += 1
        if not connected:
            wait = INFINITE if self._timeout is None else max(0, int(self._timeout * 1000))
            try:
                waited = kernel32.WaitForSingleObject(event, wait)
            finally:
                with self._lock:
                    self._waiting -= 1
                    self._wait_cond.notify_all()
                    to_close = (list(self._deferred_events), self._deferred_events.clear())[0] if self._waiting == 0 and self._deferred_events else ()
                for deferred in to_close:
                    kernel32.CloseHandle(deferred)
            if waited == WAIT_TIMEOUT:
                raise TimeoutError("timed out")
            done = wintypes.DWORD()
            with self._lock:
                if self._closed or self._pending is None or self._pending[0] != handle:
                    raise OSError(ERROR_OPERATION_ABORTED, "The listener is closed")
                ok = kernel32.GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(done), True)
                code = 0 if ok else ctypes.get_last_error()
        else:
            code = 0
        with self._lock:
            if self._closed or self._pending is None or self._pending[0] != handle:
                raise OSError(ERROR_OPERATION_ABORTED, "The listener is closed")
            self._pending = None
            kernel32.CloseHandle(event)
            if code and code != ERROR_PIPE_CONNECTED:
                kernel32.CloseHandle(handle)   # The client went before it was accepted: wait for the next one.
                raise TimeoutError("the client left before it was accepted")
            try:
                self._arm()
            except PipeTaken as error:
                self._taken = error   # This client is still served; the next accept reports the squat.
            except OSError:
                pass   # The next accept tries again; this client is still served.
        return PipeConnection(handle), None

    def close(self):
        kernel32, _advapi32, wintypes = _api()
        with self._lock:
            self._closed = True
            pending, self._pending = self._pending, None
        if pending is not None:
            handle, event, overlapped, connected = pending
            if not connected:   # A ConnectNamedPipe still waits: cancel it, and wait for the cancel (its OVERLAPPED).
                kernel32.CancelIoEx(handle, ctypes.byref(overlapped))
                kernel32.GetOverlappedResult(handle, ctypes.byref(overlapped), ctypes.byref(wintypes.DWORD()), True)
            # Never close event while accept() is still inside WaitForSingleObject (undefined Win32 behavior).
            with self._lock:
                deadline = time.monotonic() + 2.0
                while self._waiting > 0:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._wait_cond.wait(timeout=rem)
                still_waiting = self._waiting > 0
                if still_waiting:
                    self._deferred_events.append(event)
            # Connected before the wait began (ERROR_PIPE_CONNECTED): no operation is pending and its event never fires,
            # so waiting on it would hang Blender's stop forever (break-it review 1, finding 7).
            if not still_waiting:
                kernel32.CloseHandle(event)
            kernel32.CloseHandle(handle)


def client_pid(connection):
    """The connected client's process ID (display and audit only: PIDs can be reused)."""
    kernel32, _advapi32, wintypes = _api()
    pid = wintypes.ULONG()
    if not kernel32.GetNamedPipeClientProcessId(connection.fileno(), ctypes.byref(pid)):
        raise _error("GetNamedPipeClientProcessId")
    return pid.value


def identify(connection):
    """``(client SID, client pid)`` before any frame: the client's one preamble byte is read (Windows lets a server
    impersonate only once it has read from the pipe), then the kernel's impersonation of this connection names the
    user. Raises ``PeerRefused`` (an ``OSError``) for a wrong or missing preamble or an unreadable user; the caller
    compares the SID (break-it review 1, finding 3: the earlier process-token check was skipped for exactly the
    other users' processes it could not open)."""
    if connection.recv(len(PREAMBLE)) != PREAMBLE:   # Within the connection's timeout: the frame deadline.
        raise PeerRefused(ERROR_ACCESS_DENIED, "The pipe client sent no preamble")
    sid = impersonated_user(connection)
    try:
        pid = client_pid(connection)   # Display and audit only: process IDs can be reused.
    except OSError:
        pid = None
    return sid, pid


def impersonated_user(connection):
    """The SID of the user at the other end, from the kernel's impersonation of this connection (only once a frame
    has been read). Raises ``PeerRefused`` when it cannot be read, so the caller never trusts an unknown peer."""
    kernel32, advapi32, wintypes = _api()
    if not advapi32.ImpersonateNamedPipeClient(connection.fileno()):
        raise PeerRefused(ctypes.get_last_error(), "Cannot impersonate the pipe's client")
    sid = error = None
    try:
        token = wintypes.HANDLE()
        if advapi32.OpenThreadToken(kernel32.GetCurrentThread(), TOKEN_QUERY, True, ctypes.byref(token)):
            try:
                sid = _token_user(token)
            except OSError as failure:
                error = failure
            finally:
                kernel32.CloseHandle(token)
        else:
            error = _error("OpenThreadToken")
    finally:
        if not advapi32.RevertToSelf():   # Never go on as the client: this thread ends with the connection.
            raise PeerRefused(ctypes.get_last_error(), "RevertToSelf failed")
    if sid is None:
        raise PeerRefused(getattr(error, "errno", 0) or 0, "Cannot read the pipe client's user: %s" % error)
    return sid


def connect(name, server_pid, timeout):
    """The client's end: open ``name`` (waiting while every instance is busy) and require that the process serving
    it is ``server_pid``, the endpoint record's. Raises ``OSError``."""
    kernel32, _advapi32, wintypes = _api()
    deadline = time.monotonic() + timeout
    while True:
        handle = kernel32.CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING,
                                      FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, None)
        if _valid(handle):
            break
        code = ctypes.get_last_error()
        left = int((deadline - time.monotonic()) * 1000)
        if code != ERROR_PIPE_BUSY or left <= 0:
            if code == ERROR_FILE_NOT_FOUND:
                raise FileNotFoundError(code, "Nothing is listening on Angelo's pipe")
            raise _error("CreateFileW", code)
        kernel32.WaitNamedPipeW(name, max(1, min(left, 1000)))
    server = wintypes.ULONG()
    if not kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(server)) or server.value != server_pid:
        kernel32.CloseHandle(handle)
        raise PermissionError(ERROR_ACCESS_DENIED, "The pipe is not served by the Angelo in the endpoint record")
    # A process ID can be reused, and pipe names are listable: after a crash another user could re-create the name
    # from a process with Angelo's old PID. Its owner can't be another user's (break-it review 1, finding 1).
    try:
        owner = pipe_owner(handle)
    except OSError:
        owner = None
    if owner not in own_owners() | {ADMINISTRATORS}:
        kernel32.CloseHandle(handle)
        raise PermissionError(ERROR_ACCESS_DENIED, "The pipe belongs to another user, not to this user's Angelo")
    # An elevated client talks only to an elevated Angelo, whose pipe carries a High label: a non-elevated process of
    # this user can rewrite the endpoint record to name its own pipe, but can't label one above its own level
    # (break-it review 2, finding 2; the reverse of review 1's finding 6).
    try:
        elevated = process_integrity() >= HIGH_INTEGRITY
        labelled = pipe_integrity(handle) >= HIGH_INTEGRITY if elevated else True
    except OSError:
        elevated, labelled = True, False
    if elevated and not labelled:
        kernel32.CloseHandle(handle)
        raise PermissionError(ERROR_ACCESS_DENIED, "This client runs elevated and the pipe is not an elevated Angelo's: "
                              "start both elevated, or neither")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        kernel32.CloseHandle(handle)
        raise TimeoutError("Timed out connecting to Angelo's pipe")
    connection = PipeConnection(handle)
    connection.settimeout(remaining)
    try:
        connection.sendall(PREAMBLE)   # The server identifies this client by it before it sends a frame.
    except BrokenPipeError:
        # The server answered at once and closed (a refusal such as busy is sent before any read): what it wrote stays
        # readable, so the caller reads that answer instead of reporting Angelo unreachable (VM CI, 2026-11-26).
        pass
    except OSError:
        connection.close()
        raise
    return connection
