# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The few X11 window facts the Fab browser needs on Linux, over the X protocol itself (no X library).

Linux's equivalent of macOS's CGWindowList owner PID: the X server's own record of which process opened the
connection that made a window (X-Resource ``QueryClientIds``, PID mask), which a program cannot set for itself, unlike
``_NET_WM_PID``. The window manager's managed windows (``_NET_CLIENT_LIST``) and active window
(``_NET_ACTIVE_WINDOW``), and an activation request (EWMH, from a pager, as a person's click), complete it. Window
titles, contents, pixels and input are never read.

Only a local X server is used: ``DISPLAY`` ``:N`` or ``unix:N`` with its socket in the root-owned, sticky
``/tmp/.X11-unix``, owned by root or this user; never a TCP display. libxcb (Chrome's X library) connects to the
abstract name ``@/tmp/.X11-unix/X<n>`` first, which has no owner or permissions, so before the display is used or
given to the browser both names must answer from the same server process, run by root or this user (the kernel's
SO_PEERCRED); a display without its abstract name is refused, since another user could claim it and receive the
session's cookie (break-it review round 1, finding 2). Authorization is the session's own
MIT-MAGIC-COOKIE-1 (``XAUTHORITY``, else ``~/.Xauthority``), read as libX11 reads it; a server that needs none (local
user access) needs none. Angelo sends it only over a socket whose peer is the server proved a moment before, on its
own connections and on the browser's, which reach the display only through Angelo's relay
(fab_browser_x11_relay): the browser never holds the cookie, and the window owner of its connections is the relay's
record (``Connection.owner``). On Wayland, Chrome draws through XWayland when the session has one, so these facts hold
there too; without XWayland there is no way for one program to see or raise another's window, by Wayland's design.
"""
import os
import re
import socket
import stat
import struct
import time

MAX_WINDOWS = 4096


class X11Unavailable(RuntimeError):
    """A closed reason; no server text, atom or window data."""


def _display_number(display):
    match = re.fullmatch(r'(?:unix)?:(\d{1,4})(?:\.\d{1,3})?', display or '')
    if match is None:
        raise X11Unavailable('DISPLAY_UNSUPPORTED')
    return match.group(1)


def _screen_index(display):
    """The screen ``DISPLAY`` names (``:0.1`` is screen 1), 0 when it names none."""
    match = re.fullmatch(r'(?:unix)?:\d{1,4}\.(\d{1,3})', display or '')
    return int(match.group(1)) if match else 0


def _screen_root(body, index):
    """The root window of SCREEN record ``index`` in a setup reply's body (each record is variable-length: its depths
    and their visuals follow it), or ``X11Unavailable`` when the server has no such screen (audit #293: ``:0.1`` read
    screen 0's root, so the browser's window on screen 1 was never found in front)."""
    vendor, screens, formats = struct.unpack_from('<H', body, 16)[0], body[20], body[21]
    if index >= screens:
        raise X11Unavailable('DISPLAY_UNSUPPORTED')
    offset = 32 + vendor + _pad(vendor) + 8 * formats
    for _ in range(index):
        depths, offset = body[offset + 39], offset + 40
        for _ in range(depths):
            offset += 8 + 24 * struct.unpack_from('<H', body, offset + 2)[0]
    return struct.unpack_from('<I', body, offset)[0]


def _socket_path(number):
    folder = '/tmp/.X11-unix'
    info = os.lstat(folder)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or not info.st_mode & stat.S_ISVTX:
        raise X11Unavailable('DISPLAY_UNSAFE')
    path = folder + '/X' + number
    info = os.lstat(path)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid not in (0, os.getuid()):
        raise X11Unavailable('DISPLAY_UNSAFE')
    return path


def _connected_peer(connection):
    """``(pid, uid)`` of the process at the other end of the connected socket, from the kernel (SO_PEERCRED)."""
    pid, uid, _gid = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                                               struct.calcsize('3i')))
    return pid, uid


def _peer(address, deadline):
    """``(pid, uid)`` of the process listening at ``address``, from the kernel."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.settimeout(max(0.05, min(1.0, deadline - time.monotonic())))
        connection.connect(address)
        return _connected_peer(connection)
    finally:
        connection.close()


def same_server(path, abstract, deadline):
    """``path`` when it and the abstract name ``abstract`` are served by the same process of root or this user."""
    server(path, abstract, deadline)
    return path


def server(path, abstract, deadline):
    """``(pid, uid)`` of the one process of root or this user serving both names (``same_server``)."""
    try:
        named = _peer(path, deadline)
    except OSError:
        raise X11Unavailable('DISPLAY_UNAVAILABLE') from None
    try:
        hidden = _peer(abstract, deadline)
    except OSError:
        raise X11Unavailable('DISPLAY_UNSAFE') from None   # Unclaimed: anyone could serve it to libxcb.
    if named != hidden or named[0] <= 0 or named[1] not in (0, os.getuid()):
        raise X11Unavailable('DISPLAY_UNSAFE')
    return named


def verified(environ=None, *, seconds=1):
    """Whether the named display is local, both of its socket names reach the same X server (module docstring), and
    its authority file is none or this user's own regular file (``authority``): the condition for Angelo's own
    connection and for giving the browser ``DISPLAY`` and ``XAUTHORITY``."""
    environ = os.environ if environ is None else environ
    try:
        number = _display_number(environ.get('DISPLAY'))
        authority(environ)
        same_server(_socket_path(number), '\0/tmp/.X11-unix/X' + number, time.monotonic() + seconds)
        return True
    except (X11Unavailable, OSError, ValueError, struct.error):
        return False


def authority(environ=None):
    """The session's X authority file's bytes (``XAUTHORITY``, else ``~/.Xauthority``), or None when there is none.
    ``X11Unavailable('AUTHORITY_UNSAFE')`` when the name is anything but this user's own regular file of at most
    64 KiB: it is opened without following a link and without blocking (``private_io.open_regular``), so a FIFO or
    device planted at a stale authority path is refused at once instead of holding the Fab worker in ``open``, and is
    never given to the browser (``verified``)."""
    environ = os.environ if environ is None else environ
    path = environ.get('XAUTHORITY') or os.path.join(environ.get('HOME') or os.path.expanduser('~'), '.Xauthority')
    from . import private_io
    try:
        fd = private_io.open_regular(path, os.O_RDONLY | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise X11Unavailable('AUTHORITY_UNSAFE') from None
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_size > 65536 or info.st_mode & 0o044:
            raise X11Unavailable('AUTHORITY_UNSAFE')   # Not the person's alone: another account could read it.
        data = os.read(fd, 65537)
    finally:
        os.close(fd)
    if len(data) > 65536:
        raise X11Unavailable('AUTHORITY_UNSAFE')
    return data


def _entries(data):
    """``(raw entry, family, address, display, name, value)`` for each record of an X authority file's bytes;
    ``struct.error`` when they don't parse."""
    offset = 0
    while offset < len(data):
        start = offset
        family = struct.unpack_from('>H', data, offset)[0]
        offset += 2
        fields = []
        for _ in range(4):
            size = struct.unpack_from('>H', data, offset)[0]
            if offset + 2 + size > len(data):
                raise struct.error('truncated')
            fields.append(data[offset + 2:offset + 2 + size])
            offset += 2 + size
        yield (data[start:offset], family) + tuple(fields)


def _local(family, address, display, number, host):
    return (family == 65535 or (family == 256 and address == host)) and display in (b'', number.encode())


def _cookie(number, environ):
    """The MIT-MAGIC-COOKIE-1 for local display ``number``, or None (the server may admit this user without one)."""
    data = authority(environ)
    if data is None:
        return None
    host = socket.gethostname().encode()
    try:
        for _raw, family, address, display, name, value in _entries(data):
            if _local(family, address, display, number, host) and name == b'MIT-MAGIC-COOKIE-1':
                return value
    except struct.error:
        return None
    return None


def _pad(size):
    return (4 - size % 4) % 4


def _closed_errors(method):
    """Every failure of a request (a short or malformed reply, a timeout, a closed socket) as ``X11Unavailable``."""
    def wrapped(self, *args, **options):
        try:
            return method(self, *args, **options)
        except X11Unavailable:
            raise
        except (OSError, ValueError, IndexError, struct.error):
            raise X11Unavailable('PROTOCOL') from None
    wrapped.__name__, wrapped.__doc__ = method.__name__, method.__doc__
    return wrapped


class Connection:
    """One short-lived, synchronous connection; requests are answered in order (no events are selected)."""

    def __init__(self, environ=None, *, deadline):
        environ = os.environ if environ is None else environ
        self._deadline = deadline
        number = _display_number(environ.get('DISPLAY'))
        path = _socket_path(number)
        proved = server(path, '\0/tmp/.X11-unix/X' + number, deadline)
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.settimeout(max(0.05, deadline - time.monotonic()))
            self._socket.connect(path)
            if _connected_peer(self._socket) != proved:   # The socket that receives the cookie is the server proved a moment ago (MUST 3).
                raise X11Unavailable('DISPLAY_UNSAFE')
            cookie = _cookie(number, environ)
            name = b'MIT-MAGIC-COOKIE-1' if cookie else b''
            cookie = cookie or b''
            self._send(struct.pack('<BxHHHHxx', 0x6C, 11, 0, len(name), len(cookie))
                       + name + b'\0' * _pad(len(name)) + cookie + b'\0' * _pad(len(cookie)))
            head = self._receive(8)
            body = self._receive(struct.unpack_from('<H', head, 6)[0] * 4)
            if head[0] != 1:
                raise X11Unavailable('DISPLAY_REFUSED')
            self._resource_base = struct.unpack_from('<I', body, 4)[0]
            self.root = _screen_root(body, _screen_index(environ.get('DISPLAY')))
            self._sequence = 0
            self._atoms = {}
            present, self._resources = self._extension(b'X-Resource')
            if not present:
                raise X11Unavailable('XRES_UNAVAILABLE')
            reply = self._request(struct.pack('<BBHBBxx', self._resources, 0, 2, 1, 2))
            if (struct.unpack_from('<HH', reply, 8)) < (1, 2):
                raise X11Unavailable('XRES_UNAVAILABLE')
            # The server's PIDs are in its own PID namespace: they name Angelo's processes only when it records
            # Angelo's own connection as this process (break-it review round 1, finding 5).
            if self.owner(self._resource_base) != os.getpid():
                raise X11Unavailable('DISPLAY_PID_NAMESPACE')
        except BaseException:
            self._socket.close()
            raise

    def close(self):
        self._socket.close()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def _send(self, data):
        if time.monotonic() >= self._deadline:
            raise X11Unavailable('TIMEOUT')
        self._socket.settimeout(max(0.05, self._deadline - time.monotonic()))
        self._socket.sendall(data)

    def _receive(self, size):
        data = b''
        while len(data) < size:
            if time.monotonic() >= self._deadline:
                raise X11Unavailable('TIMEOUT')
            self._socket.settimeout(max(0.05, self._deadline - time.monotonic()))
            chunk = self._socket.recv(size - len(data))
            if not chunk:
                raise X11Unavailable('DISPLAY_CLOSED')
            data += chunk
        return data

    def _request(self, data, *, reply=True):
        self._sequence = (self._sequence + 1) & 0xFFFF
        self._send(data)
        if not reply:
            return None
        while True:
            head = self._receive(32)
            kind = head[0] & 0x7F
            if kind == 0:   # An error for this request (or an earlier one sent without a reply).
                failure = X11Unavailable('REQUEST_FAILED')
                failure.x_error = head[1]   # The X error code (3: BadWindow).
                # Which request it answers: sequence, bad resource ID, major opcode (review 9586101ad4b MUST 8).
                failure.x_sequence, failure.x_resource = struct.unpack_from('<HI', head, 2)
                failure.x_major = head[10]
                raise failure
            if kind == 1:
                body = self._receive(struct.unpack_from('<I', head, 4)[0] * 4)
                if struct.unpack_from('<H', head, 2)[0] != self._sequence:
                    raise X11Unavailable('PROTOCOL')
                return head + body
            if kind == 35:   # A generic event carries extra words; nothing here selects events.
                self._receive(struct.unpack_from('<I', head, 4)[0] * 4)

    def _extension(self, name):
        reply = self._request(struct.pack('<BxHHxx', 98, 2 + (len(name) + _pad(len(name))) // 4, len(name))
                              + name + b'\0' * _pad(len(name)))
        return reply[8] == 1, reply[9]

    @_closed_errors
    def atom(self, name):
        if name not in self._atoms:
            reply = self._request(struct.pack('<BBHHxx', 16, 1, 2 + (len(name) + _pad(len(name))) // 4, len(name))
                                  + name + b'\0' * _pad(len(name)))
            self._atoms[name] = struct.unpack_from('<I', reply, 8)[0]
        return self._atoms[name]

    @_closed_errors
    def listed(self, name, kind=33, *, required=False):
        """The root's WINDOW-list property ``name`` (``_NET_CLIENT_LIST``, ``_NET_ACTIVE_WINDOW``); [] when unset, or
        None then when ``required`` (unset is unknown, not empty). ``kind`` 4 reads an ATOM list (``_NET_SUPPORTED``)
        the same way."""
        atom = self.atom(name)
        if atom == 0:
            return None if required else []
        reply = self._request(struct.pack('<BBHIIIII', 20, 0, 6, self.root, atom, kind, 0, MAX_WINDOWS))
        form, count = reply[1], struct.unpack_from('<I', reply, 16)[0]
        if form == 0:
            return None if required else []
        if form != 32 or count > MAX_WINDOWS or struct.unpack_from('<I', reply, 12)[0] != 0:
            raise X11Unavailable('WINDOW_LIST_SHAPE')
        return [window for window in struct.unpack_from('<%dI' % count, reply, 32) if window]

    @_closed_errors
    def managed(self):
        """Whether the window manager publishes its managed windows and the active one (EWMH ``_NET_SUPPORTED``):
        GNOME, KDE, wlroots (sway) and the X11 window managers do; weston's does not."""
        supported = set(self.listed(b'_NET_SUPPORTED', kind=4))
        return all(self.atom(name) in supported for name in (b'_NET_CLIENT_LIST', b'_NET_ACTIVE_WINDOW'))

    @_closed_errors
    def client(self, window):
        """``(client ID, PID)`` the X server recorded for the client that made ``window`` (X-Resource: the client's
        resource base, and its process); ``(None, None)`` when that isn't one answer."""
        reply = self._request(struct.pack('<BBHIII', self._resources, 4, 4, 1, window, 2))
        count, offset, found = struct.unpack_from('<I', reply, 8)[0], 32, set()
        for _ in range(min(count, 16)):
            client, mask, size = struct.unpack_from('<III', reply, offset)
            if mask == 2 and size == 4:
                found.add((client, struct.unpack_from('<I', reply, offset + 12)[0]))
            offset += 12 + size + _pad(size)
        return found.pop() if len(found) == 1 else (None, None)

    def owner(self, window):
        """The PID the X server recorded for the client that made ``window``; None when it has none (remote)."""
        return self.client(window)[1]

    @_closed_errors
    def exists(self, window):
        """Whether ``window`` exists on this server now (GetWindowAttributes answers rather than BadWindow)."""
        try:
            self._request(struct.pack('<BxHI', 3, 2, window))
            return True
        except X11Unavailable as error:
            # BadWindow for exactly this GetWindowAttributes (its sequence, opcode 3 and this window), nothing else,
            # says it is gone; any other error is no answer.
            if (getattr(error, 'x_error', None) == 3 and getattr(error, 'x_sequence', None) == self._sequence
                    and getattr(error, 'x_major', None) == 3 and getattr(error, 'x_resource', None) == window):
                return False
            raise

    @_closed_errors
    def focus(self):
        """The window that has the input focus (GetInputFocus); None for none or PointerRoot."""
        found = struct.unpack_from('<I', self._request(struct.pack('<BxH', 43, 1)), 8)[0]
        return found if found > 1 else None

    @_closed_errors
    def holds_focus(self, window, relay=None, pid=None):
        """Whether the input focus is ``window`` or inside it (QueryTree from the focus up to the root), the focused
        window itself made by ``pid`` (through ``relay``): a foreign child window holding the focus proves nothing."""
        if relay is not None and not relay.proves(self):
            return False   # Another server generation than the relay's: nothing here is the browser's (MUST 7).
        current = self.focus()
        if current is not None and pid is not None:
            client, owner = self.client(current)
            if relay is not None:
                if owner != os.getpid() or client is None or relay.client(client) != pid:
                    return False
            elif owner != pid:
                return False
        for _ in range(32):
            if current is None or current == self.root:
                return False
            if current == window:
                return True
            current = struct.unpack_from('<I', self._request(struct.pack('<BxHI', 15, 2, current)), 12)[0]
        return False

    @_closed_errors
    def owned(self, pid, relay=None, *, required=False):
        """The window manager's windows made by process ``pid``: through ``relay`` (the browser's: X-Resource names
        Angelo's own process, and the client ID is one of that relay's live connections to the browser), else the
        server's own record of ``pid`` (never Angelo's own process: Blender's windows are its). With ``required``,
        None when the list is unset (one read: unknown, never "none of them"; review 5e07d94fc23 MUST 1)."""
        found = []
        if relay is not None and not relay.proves(self):
            return None if required else found   # Another server generation than the relay's (9586101ad4b MUST 7).
        listed = self.listed(b'_NET_CLIENT_LIST', required=required)
        if listed is None:
            return None
        for window in listed:
            client, owner = self.client(window)
            if relay is not None:
                if owner == os.getpid() and client is not None and relay.client(client) == pid:
                    found.append(window)
            elif owner == pid and pid != os.getpid():
                found.append(window)
        return found

    @_closed_errors
    def angelo_windows(self, relay=None):
        """The window manager's windows Angelo itself made (the editor): X-Resource names Angelo's process and the
        client is none of ``relay``'s browser connections, which X-Resource also names as Angelo's."""
        found = []
        if relay is not None and not relay.proves(self):
            return found   # The browser's windows can't be told apart there: none is taken for the editor.
        for window in self.listed(b'_NET_CLIENT_LIST'):
            client, owner = self.client(window)
            if owner == os.getpid() and (relay is None or client is not None and not relay.was_browser(client)):
                found.append(window)   # Positively Angelo's: never a base the browser has (had) on the relay.
        if relay is not None and not relay.proves(self):
            return []   # A latch while reading: None from the relay no longer tells the editor apart (4dcb MUST 8).
        return found

    @_closed_errors
    def still(self, window, relay, pid):
        """Right before an activation: ``window`` still exists and is the browser's (``pid`` through ``relay``) or,
        with ``pid`` None, Angelo's editor (Angelo's own client, none of the relay's), on this relay's generation."""
        if relay is not None and not relay.proves(self):
            return False
        if not self.exists(window):
            return False
        client, owner = self.client(window)
        if owner != os.getpid():
            return relay is None and pid is not None and owner == pid
        if relay is None:
            return pid is None
        if client is None:
            return False   # Unresolved: neither the browser's nor positively the editor's.
        if pid is None:   # The editor: Angelo's own, and never a base the browser has (had) (1e91e333a32 MUST 4).
            editor = not relay.was_browser(client)
            return editor and relay.proves(self)
        browser = relay.client(client)
        return browser == pid and relay.proves(self)

    @_closed_errors
    def active(self):
        found = self.listed(b'_NET_ACTIVE_WINDOW')
        return found[0] if len(found) == 1 else None

    @_closed_errors
    def activate(self, window):
        """Ask the window manager to activate ``window`` as a pager would (EWMH source 2); it decides."""
        event = struct.pack('<BBHII5I', 33, 32, 0, window, self.atom(b'_NET_ACTIVE_WINDOW'), 2, 0, 0, 0, 0)
        mask = (1 << 19) | (1 << 20)   # SubstructureNotify | SubstructureRedirect: the window manager's.
        self._request(struct.pack('<BBHII', 25, 0, 11, self.root, mask) + event, reply=False)
        self._request(struct.pack('<BxH', 43, 1))   # GetInputFocus: a round trip proves the request was taken.


def available(environ=None):
    """Whether a local X display is named (``DISPLAY``); the connection itself still decides."""
    environ = os.environ if environ is None else environ
    try:
        _display_number(environ.get('DISPLAY'))
        return True
    except X11Unavailable:
        return False


def connect(environ=None, *, seconds=2):
    try:
        return Connection(environ, deadline=time.monotonic() + seconds)
    except X11Unavailable:
        raise
    except (OSError, ValueError, IndexError, struct.error):
        raise X11Unavailable('DISPLAY_UNAVAILABLE') from None
