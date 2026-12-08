# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's Linux window proof over the X protocol, against a stand-in X server on a Unix socket.

The stand-in answers the requests fab_browser_x11 sends (setup, QueryExtension, X-Resource QueryVersion and
QueryClientIds, InternAtom, GetProperty, SendEvent, GetInputFocus) as an X server does, byte for byte, so the
encoding, the server-recorded owner PID, activation and every refusal are checked without a display. Live X11 and
XWayland evidence: fab_linux_live.py (doc/angelo/fab.rst, "Linux").
"""
import suite_isolation  # noqa: F401
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
import host_waits  # noqa: E402
import machine_clock  # noqa: E402
if sys.platform == 'win32':   # Fab's Linux owners (and macOS's stand-ins): POSIX processes, Unix sockets, uids.
    raise unittest.SkipTest(host_test_policy.environment_skip("Fab's POSIX browser owners; Windows has its own"))
from angelo_agent import fab_browser_x11 as x11  # noqa: E402
from angelo_agent import fab_browser_manual_window_linux as manual  # noqa: E402
from angelo_agent.fab_browser_process import BrowserProcess, BrowserUnavailable  # noqa: E402

ROOT, XRES = 0x100, 140
ROOT2 = 0x300   # Screen 1's root on a two-screen display (audit #293).


def window_known(server, window):
    return window in server.owners or window in (ROOT, ROOT2)
ATOMS = {b'_NET_CLIENT_LIST': 301, b'_NET_ACTIVE_WINDOW': 302, b'_NET_SUPPORTED': 303}


def pad(data):
    return data + b'\0' * ((4 - len(data) % 4) % 4)


class FakeServer:
    def __init__(self, folder, *, owners, xres=True, supported=(301, 302), honor=True, cookie=None, garble=False, self_pid=None,
                 focus=None, screens=1):
        self.path = os.path.join(folder, 'X0')
        self.owners, self.xres, self.supported, self.honor, self.cookie = dict(owners), xres, supported, honor, cookie
        self.garble, self.focus, self.screens = garble, focus, screens   # focus: the input focus window, else it follows the active one.
        self.clients, self.active, self.received_auth, self.requests = list(self.owners), 0, None, []
        self.owners.setdefault(0x200000, os.getpid() if self_pid is None else self_pid)   # The client's own base.
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(self.path)
        self.listener.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        self.listener.close()

    def serve(self):
        while True:
            try:
                peer, _ = self.listener.accept()
            except OSError:
                return
            with peer:
                try:
                    self.session(peer)
                except (OSError, struct.error):
                    pass

    def read(self, peer, size):
        data = b''
        while len(data) < size:
            chunk = peer.recv(size - len(data))
            if not chunk:
                raise OSError('closed')
            data += chunk
        return data

    def session(self, peer):
        _order, major, _minor, name_size, data_size = struct.unpack('<BxHHHHxx', self.read(peer, 12))
        name = self.read(peer, len(pad(b'x' * name_size)) if name_size else 0)[:name_size]
        data = self.read(peer, len(pad(b'x' * data_size)) if data_size else 0)[:data_size]
        self.received_auth = (name, data)
        if major != 11 or (self.cookie is not None and data != self.cookie):
            peer.sendall(struct.pack('<BBHHH', 0, 0, 11, 0, 0))
            return
        vendor = b'Stand-in'
        first = struct.pack('<IIIIIHHHHIIBBBB', ROOT, 0x20, 0, 0, 0, 1280, 800, 300, 200, 0, 0, 0, 0, 24, 0)
        if self.screens == 2:   # Screen 0 then has a depth with two visuals, so screen 1 starts past them.
            first = first[:39] + bytes([1]) + struct.pack('<BxHxxxx', 24, 2) + b'\x21' * 48
            first += struct.pack('<IIIIIHHHHIIBBBB', ROOT2, 0x20, 0, 0, 0, 1280, 800, 300, 200, 0, 0, 0, 0, 24, 0)
        body = (struct.pack('<IIIIHHBBBBBBBBxxxx', 1, 0x200000, 0x1FFFFF, 0, len(vendor), 0xFFFF, self.screens, 1, 0,
                            0, 32, 32, 8, 255) + pad(vendor) + struct.pack('<BBBxxxxx', 24, 32, 32) + first)
        peer.sendall(struct.pack('<BxHHH', 1, 11, 0, len(body) // 4) + body)
        sequence = 0
        while True:
            head = self.read(peer, 4)
            opcode, detail, length = struct.unpack('<BBH', head)
            rest = self.read(peer, length * 4 - 4)
            sequence += 1
            self.requests.append((opcode, detail))
            reply = self.answer(opcode, detail, rest)
            if reply is None:
                continue
            if reply == 'error':   # BadWindow for this request: its sequence, the first word (a window), its opcode.
                resource = struct.unpack_from('<I', rest, 0)[0] if len(rest) >= 4 else 0
                peer.sendall(struct.pack('<BBHIHBx', 0, 3, sequence, resource, 0, opcode) + b'\0' * 20)
                continue
            peer.sendall(struct.pack('<BBHI', 1, reply[0], sequence, (len(reply) - 25) // 4) + reply[1:])

    def answer(self, opcode, detail, rest):
        """A reply as its byte 1 then its bytes 8 onwards (24, then any extra words), None for no reply, or 'error'."""
        if opcode == 98:
            size = struct.unpack_from('<H', rest, 0)[0]
            present = rest[4:4 + size] == b'X-Resource' and self.xres
            return bytes([0]) + struct.pack('<BBBB', present, XRES if present else 0, 0, 0) + b'\0' * 20
        if opcode == XRES and detail == 0:
            return bytes([0]) + struct.pack('<HH', 1, 2) + b'\0' * 20
        if opcode == XRES and detail == 4:
            _count, window, mask = struct.unpack_from('<III', rest, 0)
            pid = self.owners.get(window)
            ids = b'' if pid is None or mask != 2 else struct.pack('<IIII', window & ~0xFFFF, 2, 4, pid)
            return bytes([0]) + struct.pack('<I', 1 if ids else 0) + b'\0' * 20 + ids
        if opcode == 16:
            size = struct.unpack_from('<H', rest, 0)[0]
            return bytes([0]) + struct.pack('<I', ATOMS.get(rest[4:4 + size], 0)) + b'\0' * 20
        if opcode == 20:
            window, atom, _kind, _offset, _length = struct.unpack_from('<IIIII', rest, 0)
            values = {301: self.clients, 302: [self.active], 303: list(self.supported)}.get(atom)
            if window not in (ROOT, ROOT2) or values is None:
                return bytes([0]) + b'\0' * 24
            kind = 4 if atom == 303 else 33
            if self.garble:   # Claims more windows than it sends.
                return bytes([32]) + struct.pack('<IIIxxxxxxxxxxxx', kind, 0, len(values) + 5) + struct.pack('<I', 1)
            return (bytes([32]) + struct.pack('<IIIxxxxxxxxxxxx', kind, 0, len(values))
                    + struct.pack('<%dI' % len(values), *values))
        if opcode == 25:
            _destination, _mask = struct.unpack_from('<II', rest, 0)
            code, _form, _sequence, window, kind = struct.unpack_from('<BBHII', rest, 8)
            if code != 33 or kind != 302 or window not in self.owners:
                return 'error'
            if self.honor:
                self.active = window
            return None
        if opcode == 43:
            return bytes([1]) + struct.pack('<I', self.active if self.focus is None else self.focus) + b'\0' * 20
        if opcode == 3:   # GetWindowAttributes: a known window answers; any other is BadWindow.
            if window_known(self, struct.unpack_from('<I', rest, 0)[0]):
                return bytes([0]) + b'\0' * 36
            return 'error'
        if opcode == 15:   # QueryTree: every window here is a child of the root.
            return bytes([0]) + struct.pack('<II', ROOT, ROOT) + b'\0' * 16
        return 'error'


class X11Tests(unittest.TestCase):
    peer = (4242, os.getuid())   # The modeled server's kernel identity, as the socket proof and the connection see it.

    def server(self, **options):
        folder = tempfile.mkdtemp(prefix='x11-', dir='/tmp')
        self.addCleanup(lambda: (os.path.exists(folder + '/X0') and os.unlink(folder + '/X0'), os.rmdir(folder)))
        server = FakeServer(folder, **options)
        self.addCleanup(server.close)
        for patcher in (patch.object(x11, '_socket_path', return_value=server.path),
                        patch.object(x11, 'same_server', side_effect=lambda path, abstract, deadline: path),
                        patch.object(x11, 'server', return_value=(4242, os.getuid())),
                        patch.object(x11, '_connected_peer', side_effect=lambda connection: self.peer)):
            patcher.start()   # Protocol tests: the socket-name check has its own tests (SocketNameTests).
            self.addCleanup(patcher.stop)
        return server

    def connect(self, environ=None):
        return x11.connect(dict(DISPLAY=':0', HOME='/nonexistent') if environ is None else environ, seconds=2)

    def test_owner_pid_is_the_servers_record_and_activation_reaches_the_window_manager(self):
        server = self.server(owners={0x400002: 4242, 0x600001: 77})
        with self.connect() as display:
            self.assertTrue(display.managed())
            self.assertEqual(display.owned(4242), [0x400002])
            self.assertEqual(display.owned(5), [])
            self.assertIsNone(display.active())
            display.activate(0x400002)
            self.assertEqual(display.active(), 0x400002)
        self.assertIn((25, 0), server.requests)

    def test_refusals_are_closed_codes(self):
        cases = [(dict(owners={}, xres=False), 'XRES_UNAVAILABLE'), (dict(owners={}, cookie=b'k' * 16), 'DISPLAY_REFUSED'),
                 (dict(owners={}, self_pid=os.getpid() + 100000), 'DISPLAY_PID_NAMESPACE')]   # Review r1, finding 5.
        for options, code in cases:
            with self.subTest(code=code):
                self.server(**options)
                with self.assertRaises(x11.X11Unavailable) as caught:
                    self.connect()
                self.assertEqual(str(caught.exception), code)
        self.server(owners={0x400002: 1})
        with self.connect() as display, self.assertRaises(x11.X11Unavailable) as caught:
            display.activate(0x999)   # The server's error for the event arrives before the round trip's reply.
        self.assertEqual(str(caught.exception), 'REQUEST_FAILED')

    def test_a_malformed_reply_is_a_closed_refusal(self):
        self.server(owners={0x400002: 1}, garble=True)
        with self.connect() as display, self.assertRaises(x11.X11Unavailable) as caught:
            display.owned(1)
        self.assertEqual(str(caught.exception), 'PROTOCOL')

    def test_a_window_manager_without_published_windows_is_not_managed(self):
        self.server(owners={0x400002: 1}, supported=(302,))
        with self.connect() as display:
            self.assertFalse(display.managed())

    def test_only_a_local_display_is_used(self):
        for display in (':0', ':12.0', 'unix:3'):
            self.assertTrue(x11.available(dict(DISPLAY=display)), display)
        for display in ('', 'host:0', 'localhost:10.0', 'tcp/host:0', ':0;x', None):
            self.assertFalse(x11.available({} if display is None else dict(DISPLAY=display)), display)

    def test_only_badwindow_says_a_window_is_gone(self):
        """Review 91a73cd70ae MUST 3: every X error read as "closed", which could start Check Sign-in over a live
        window. Only BadWindow does; any other error is an unknown observation."""
        self.server(owners={0x400002: 4242})
        with self.connect() as display:
            self.assertTrue(display.exists(0x400002))
            self.assertFalse(display.exists(0x400777))
            failure = x11.X11Unavailable('REQUEST_FAILED')
            failure.x_error = 2   # BadValue
            with patch.object(x11.Connection, '_request', side_effect=failure), self.assertRaises(x11.X11Unavailable):
                display.exists(0x400002)

    def test_a_badwindow_for_another_request_is_no_answer(self):
        """Review 9586101ad4b MUST 8: any BadWindow read as "gone"; only the one for this GetWindowAttributes (its
        sequence, opcode and window) does."""
        self.server(owners={0x400002: 4242})
        with self.connect() as display:
            for field, value in (('x_sequence', None), ('x_major', 15), ('x_resource', 0x400003)):
                with self.subTest(field=field):
                    def answer(data, **_):
                        display._sequence = (display._sequence + 1) & 0xFFFF
                        failure = x11.X11Unavailable('REQUEST_FAILED')
                        failure.x_error, failure.x_sequence, failure.x_major, failure.x_resource = (
                            3, display._sequence, 3, 0x400777)
                        setattr(failure, field, (display._sequence - 1) & 0xFFFF if value is None else value)
                        raise failure
                    with patch.object(x11.Connection, '_request', side_effect=answer), \
                            self.assertRaises(x11.X11Unavailable):
                        display.exists(0x400777)

    def test_the_cookie_goes_only_to_the_server_proved_a_moment_before(self):
        """Review MUST 3: Angelo reconnected after the proof and sent the cookie without checking that peer."""
        self.server(owners={})
        self.peer = (4243, os.getuid())   # Another process answers the connection than the one the proof found.
        with self.assertRaises(x11.X11Unavailable) as caught:
            self.connect()
        self.assertEqual(str(caught.exception), 'DISPLAY_UNSAFE')

    def test_the_sessions_cookie_for_this_display_is_sent(self):
        host = socket.gethostname().encode()

        def entry(family, address, number, value):
            return (struct.pack('>H', family) + b''.join(struct.pack('>H', len(item)) + item
                                                          for item in (address, number, b'MIT-MAGIC-COOKIE-1', value)))
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(entry(256, host, b'1', b'w' * 16) + entry(256, b'otherhost', b'0', b'o' * 16)
                         + entry(256, host, b'0', b'c' * 16))
        self.addCleanup(os.unlink, handle.name)
        os.chmod(handle.name, 0o600)
        server = self.server(owners={}, cookie=b'c' * 16)
        self.connect(dict(DISPLAY=':0', XAUTHORITY=handle.name)).close()
        self.assertEqual(server.received_auth, (b'MIT-MAGIC-COOKIE-1', b'c' * 16))


class WindowPresenceTests(unittest.TestCase):
    """Reviews d7e47a601cb and b44c1731c16 SHOULD: during the sign-in wait only the proved window's existence and owner
    are read. A window manager rebuilding its list (empty, partial or missing) proves nothing: the window is closed
    only when the X server says it no longer exists, and an observation that can't be made is unknown."""

    def present(self, *, exists=True, client=(0x400000, 42), error=None, relay=None):
        from contextlib import contextmanager
        calls = []

        class Display:
            def exists(self, window):
                calls.append(('exists', window))
                return exists
            def client(self, window):
                calls.append(('client', window))
                return client
            def listed(self, *args, **options):
                raise AssertionError('the window manager\'s list is never read here')

        @contextmanager
        def connect(environ=None, seconds=2):
            if error is not None:
                raise error
            yield Display()
        with patch.object(x11, 'connect', connect):
            return manual.window_present(42, 7, relay=relay), calls

    def test_closed_only_when_the_server_says_the_window_is_gone(self):
        self.assertEqual(self.present(), (True, [('exists', 7), ('client', 7)]), 'only that window is asked')
        self.assertEqual(self.present(exists=False)[0], False)
        self.assertIsNone(self.present(client=(0x600000, 99))[0], 'another owner: unknown, never "closed"')
        self.assertIsNone(self.present(error=x11.X11Unavailable('PROTOCOL'))[0])
        relay = SimpleNamespace(client=lambda base: 42 if base == 0x400000 else None, proves=lambda display: True)
        self.assertTrue(self.present(client=(0x400000, os.getpid()), relay=relay)[0])
        self.assertIsNone(self.present(client=(0x600000, os.getpid()), relay=relay)[0])
        elsewhere = SimpleNamespace(client=relay.client, proves=lambda display: False)
        self.assertEqual(self.present(exists=False, relay=elsewhere), (None, []),
                         'another server generation: no answer, and not even asked (review 9586101ad4b MUST 7)')


class AuthorityTests(unittest.TestCase):
    """Review MUST 4: a FIFO planted at a stale authority path held the Fab worker in ``open`` before any check, with
    Disconnect queued behind it. The authority file is opened without following a link and without blocking; anything
    but this user's own regular file of at most 64 KiB refuses (AUTHORITY_UNSAFE) and is never given to the browser."""

    def folder(self):
        folder = tempfile.mkdtemp(prefix='xauth-')
        self.addCleanup(shutil.rmtree, folder)
        return folder

    def refused(self, path):
        found = {}

        def read():   # On a thread: a read that waits on the file shows as a hang, capped (host_waits), never a timing.
            try:
                x11.authority(dict(XAUTHORITY=path))
            except x11.X11Unavailable as error:
                found['code'] = str(error)
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(host_waits.CAP_S)
        self.assertFalse(reader.is_alive(), 'the read waited on the file')
        self.assertEqual(found.get('code'), 'AUTHORITY_UNSAFE')
        with patch.object(x11, 'same_server', side_effect=lambda path, abstract, deadline: path), \
                patch.object(x11, '_socket_path', return_value='/modeled'):
            self.assertFalse(x11.verified(dict(DISPLAY=':0', XAUTHORITY=path)))

    def test_a_fifo_at_the_authority_path_refuses_at_once(self):
        path = os.path.join(self.folder(), 'Xauthority')
        os.mkfifo(path, 0o600)
        self.refused(path)

    def test_a_fifo_refuses_through_the_connection_too(self):
        path = os.path.join(self.folder(), 'Xauthority')
        os.mkfifo(path, 0o600)
        with self.assertRaises(x11.X11Unavailable) as caught:
            x11._cookie('0', dict(XAUTHORITY=path))
        self.assertEqual(str(caught.exception), 'AUTHORITY_UNSAFE')

    def test_a_link_a_device_and_an_oversized_file_refuse(self):
        folder = self.folder()
        own = os.path.join(folder, 'own')
        with open(own, 'wb') as handle:
            handle.write(b'\0' * 8)
        link = os.path.join(folder, 'link')
        os.symlink(own, link)
        big = os.path.join(folder, 'big')
        with open(big, 'wb') as handle:
            handle.write(b'\0' * 65537)
        for path in (link, '/dev/null', big, folder):
            with self.subTest(path=os.path.basename(path)):
                self.refused(path)

    def test_only_this_displays_cookie_is_used(self):
        """Review d7e47a601cb SHOULD: a copy for the browser held every display's and host's cookies; now no copy is
        made (the relay sends the one cookie itself: fab_browser_x11_relay), and that cookie is this display's."""
        host = socket.gethostname().encode()

        def entry(family, address, number, value):
            return (struct.pack('>H', family) + b''.join(struct.pack('>H', len(item)) + item
                                                          for item in (address, number, b'MIT-MAGIC-COOKIE-1', value)))
        mine, wild = entry(256, host, b'0', b'c' * 16), entry(65535, b'', b'', b'w' * 16)
        path = os.path.join(self.folder(), 'Xauthority')
        with open(path, 'wb') as handle:
            handle.write(entry(256, host, b'1', b'o' * 16) + mine + entry(256, b'otherhost', b'0', b'x' * 16) + wild)
        os.chmod(path, 0o600)
        self.assertEqual(x11._cookie('0', dict(DISPLAY=':0', XAUTHORITY=path)), b'c' * 16)
        self.assertEqual(x11._cookie('5', dict(DISPLAY=':5', XAUTHORITY=path)), b'w' * 16)
        self.assertIsNone(x11._cookie('5', dict(DISPLAY=':5', XAUTHORITY=path + '-missing')))
        with open(path, 'ab') as handle:
            handle.write(b'\x01')   # A truncated record after the others: their cookies are still found.
        self.assertEqual(x11._cookie('0', dict(DISPLAY=':0', XAUTHORITY=path)), b'c' * 16)

    def test_this_users_own_file_is_read_and_a_missing_one_is_none(self):
        folder = self.folder()
        path = os.path.join(folder, 'Xauthority')
        with open(path, 'wb') as handle:
            handle.write(b'cookie')
        os.chmod(path, 0o640)
        with self.assertRaises(x11.X11Unavailable, msg='review b44c1731c16: another account can read it') as caught:
            x11.authority(dict(XAUTHORITY=path))
        self.assertEqual(str(caught.exception), 'AUTHORITY_UNSAFE')
        os.chmod(path, 0o600)
        self.assertEqual(x11.authority(dict(XAUTHORITY=path)), b'cookie')
        self.assertIsNone(x11.authority(dict(XAUTHORITY=os.path.join(folder, 'missing'))))
        self.assertIsNone(x11.authority(dict(HOME=folder)), 'no ~/.Xauthority: the server may need none')


@unittest.skipUnless(sys.platform.startswith('linux'), host_test_policy.environment_skip(
    'abstract Unix sockets and SO_PEERCRED are Linux'))
class SocketNameTests(unittest.TestCase):
    """Break-it round 1, finding 2: libxcb tries the abstract name first, so both names must be the same X server."""

    def listen(self, address):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(address)
        server.listen(4)
        self.addCleanup(server.close)
        return server

    def names(self):
        folder = tempfile.mkdtemp(prefix='x11-', dir='/tmp')
        self.addCleanup(lambda: (os.path.exists(folder + '/X0') and os.unlink(folder + '/X0'), os.rmdir(folder)))
        return folder + '/X0', '\0angelo-test-x11-%d-%d' % (os.getpid(), time.monotonic_ns())

    def test_both_names_served_by_the_same_process_pass(self):
        path, abstract = self.names()
        self.listen(path), self.listen(abstract)
        self.assertEqual(x11.same_server(path, abstract, time.monotonic() + 2), path)

    def test_a_missing_or_foreign_abstract_name_refuses(self):
        path, abstract = self.names()
        self.listen(path)
        with self.assertRaises(x11.X11Unavailable) as caught:
            x11.same_server(path, abstract, time.monotonic() + 2)
        self.assertEqual(str(caught.exception), 'DISPLAY_UNSAFE')
        other = subprocess.Popen([sys.executable, '-c', 'import socket,sys,time\ns=socket.socket(socket.AF_UNIX)\n'
                                  's.bind(chr(0)+sys.argv[1]);s.listen(1);print("up",flush=True);time.sleep(30)', abstract[1:]],
                                 stdout=subprocess.PIPE)
        self.addCleanup(lambda: (other.kill(), other.wait()))
        self.assertEqual(other.stdout.readline().strip(), b'up')
        with self.assertRaises(x11.X11Unavailable) as caught:
            x11.same_server(path, abstract, time.monotonic() + 2)
        self.assertEqual(str(caught.exception), 'DISPLAY_UNSAFE', 'another process holds the abstract name')

    def test_an_unverified_display_is_never_given_to_the_browser(self):
        from angelo_agent import fab_browser_process as process_owner
        env = dict(DISPLAY=':7', XAUTHORITY='/x', WAYLAND_DISPLAY='w', XDG_RUNTIME_DIR='/r', HOME='/h')
        kept = process_owner.linux_environment(env, '/opt/google/chrome/chrome', '/p', (False, True))
        self.assertNotIn('DISPLAY', kept)
        self.assertNotIn('XAUTHORITY', kept)
        self.assertEqual(process_owner.linux_arguments('/p', False)[0], '--ozone-platform=wayland')
        self.assertFalse(x11.verified(dict(DISPLAY=':%d' % (4000 + os.getpid() % 1000))), 'no such display')


class ManualWindowTests(X11Tests.__base__):
    """The Linux manual sign-in proof (fab_browser_manual_window_linux) on the stand-in server."""

    def browser(self, server, pid=4242):
        browser = BrowserProcess.__new__(BrowserProcess)
        browser._lock, browser._manual_login, browser._closed = threading.RLock(), True, False
        browser._manual_auth_active, browser._pid = False, pid
        browser._leader_identity = (pid, '100', '/opt/google/chrome/chrome')
        row = dict(pid=pid, parent=1, group=pid, start='100', zombie=False, program='/opt/google/chrome/chrome')
        self.row = row
        for item in (patch.object(x11, '_socket_path', return_value=server.path),
                     patch.object(x11, 'same_server', side_effect=lambda path, abstract, deadline: path),
                     patch.object(x11, 'server', return_value=(4242, os.getuid())),
                     patch.object(x11, '_connected_peer', return_value=(4242, os.getuid())),
                     patch.object(manual, 'process', side_effect=lambda found, deadline: self.row),
                     patch.dict(os.environ, DISPLAY=':0')):
            item.start()
            self.addCleanup(item.stop)
        return browser

    def make(self, **options):
        folder = tempfile.mkdtemp(prefix='x11-', dir='/tmp')
        self.addCleanup(lambda: (os.path.exists(folder + '/X0') and os.unlink(folder + '/X0'), os.rmdir(folder)))
        server = FakeServer(folder, **options)
        self.addCleanup(server.close)
        return server

    def test_the_one_owned_window_is_activated_and_proved_active(self):
        server = self.make(owners={0x400002: 4242, 0x600001: 77})
        result = manual.foreground_manual_window(self.browser(server))
        self.assertEqual(result, {'pid': 4242, 'native_window_id': 0x400002, 'foreground_verified': True})

    def test_unproved_cases_refuse(self):
        cases = [(dict(owners={0x400002: 4242, 0x400003: 4242}), 'MANUAL_FOREGROUND_UNPROVED'),
                 (dict(owners={0x400002: 4242}, honor=False), 'MANUAL_FOREGROUND_UNPROVED'),
                 # Review b44c1731c16 MUST 3: named active, but the input focus is elsewhere (an EWMH property
                 # another client set): not in front.
                 (dict(owners={0x400002: 4242, 0x600001: 77}, focus=0x600001), 'MANUAL_FOREGROUND_UNPROVED'),
                 (dict(owners={0x400002: 4242}, supported=(302,)), 'X11_WINDOW_MANAGER_UNSUPPORTED')]
        for options, code in cases:
            with self.subTest(code=code, options=options):
                browser = self.browser(self.make(**options))
                window = machine_clock.start(self)
                with self.assertRaises(BrowserUnavailable) as caught:
                    manual.foreground_manual_window(browser)
                self.assertEqual(caught.exception.code, code)
                window.assert_within(3, 'the foreground budget is 2 seconds, never refreshed')

    def test_the_screen_display_names_is_the_one_read_and_proved(self):
        """Audit #293: DISPLAY=:0.1 read screen 0's root. Each screen's root, and the foreground proof on both."""
        for display, root in ((':0', ROOT), (':0.0', ROOT), (':0.1', ROOT2)):
            with self.subTest(display=display):
                server = self.make(owners={0x400002: 4242}, screens=2)
                browser = self.browser(server)
                with patch.dict(os.environ, DISPLAY=display):
                    with x11.connect(dict(DISPLAY=display, HOME='/nonexistent'), seconds=2) as connection:
                        self.assertEqual(connection.root, root)
                    result = manual.foreground_manual_window(browser)
                self.assertTrue(result['foreground_verified'])
        server = self.make(owners={0x400002: 4242}, screens=2)
        with self.assertRaises(x11.X11Unavailable):
            x11.connect(dict(DISPLAY=':0.2', HOME='/nonexistent'), seconds=2)

    def test_no_window_within_startup_and_a_changed_leader_refuse(self):
        browser = self.browser(self.make(owners={0x600001: 77}))
        with patch.object(manual, 'INITIAL_STARTUP_SECONDS', .2), self.assertRaises(BrowserUnavailable) as caught:
            manual.foreground_manual_window(browser)
        self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_NOT_READY')
        self.row = dict(self.row, start='101')
        with self.assertRaises(BrowserUnavailable) as caught:
            manual.foreground_manual_window(browser)
        self.assertEqual(caught.exception.code, 'MANUAL_OWNERSHIP_UNPROVED')

    def test_without_an_x_display_manual_sign_in_refuses(self):
        browser = self.browser(self.make(owners={}))
        with patch.dict(os.environ, {'DISPLAY': ''}), self.assertRaises(BrowserUnavailable) as caught:
            manual.foreground_manual_window(browser)
        self.assertEqual(caught.exception.code, 'X11_DISPLAY_REQUIRED')


if __name__ == '__main__':
    unittest.main()
