# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab browser's X11 relay (review d15df002ae7 MUST 3): Chrome reached the display by name, so a server that took
the display's vacant abstract socket during an X restart received the cookie Angelo had copied for it.

Against stand-in X servers on Unix sockets: the browser gets a display only Angelo serves and no credential; the
cookie goes only over a connection whose peer the kernel names as the proved server, never to another one, which gets
no byte at all; descriptors travel with their bytes; another account's process is refused; the window owner is the
relay's record of the browser's connection; and the display ends with the relay. Live X11 with Chrome itself:
fab_linux_live.py and the in-app proof (doc/angelo/fab.rst, "Linux").
"""
import suite_isolation  # noqa: F401
import array
import os
from pathlib import Path
import shutil
import socket
import struct
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
import host_waits  # noqa: E402

LINUX = sys.platform.startswith('linux')
LINUX_ONLY = unittest.skipUnless(LINUX, host_test_policy.environment_skip(   # Abstract names and SO_PEERCRED.
    "the X11 relay serves Linux's abstract socket names"))
from angelo_agent import fab_browser_launch as launch, fab_browser_x11 as x11  # noqa: E402
from angelo_agent import fab_browser_x11_relay as relay_module  # noqa: E402
from angelo_agent.fab_browser_process import BrowserUnavailable  # noqa: E402

COOKIE, BASE, MASK = b'c' * 16, 0x00400000, 0x001FFFFF


def pad(size):
    return (4 - size % 4) % 4


def closed(sock):
    """The other end closed the connection (a reset when it closed with our setup still unread)."""
    try:
        return sock.recv(8) == b''
    except ConnectionResetError:
        return True


def exact(sock, size):
    data = b''
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError('closed')
        data += chunk
    return data


class StandInServer:
    """Accepts X connections: records each setup's bytes, answers success (resource range BASE/MASK, in the client's
    byte order), then echoes every message back with the descriptors that came with it."""

    def __init__(self, folder):
        self.path = os.path.join(folder, 'X0')
        self.setups, self.received, self.peers, self.atoms = [], [], [], {}
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(self.path)
        self.listener.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        """Wakes its accept (a shutdown), joins it, and ends every session it served."""
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()
        self.thread.join(host_waits.CAP_S)
        self.restart()

    def serve(self):
        while True:
            try:
                peer, _address = self.listener.accept()
            except OSError:
                return
            self.peers.append(peer)
            threading.Thread(target=self.session, args=(peer,), daemon=True).start()

    def restart(self):
        """The server's generation ends: every client connection closes (the listener stays, as a compositor's)."""
        for peer in self.peers:
            try:
                peer.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def session(self, peer):
        with peer:
            try:
                head = exact(peer, 12)
                order = '<' if head[0] == 0x6C else '>'
                name_size, data_size = struct.unpack_from(order + 'HH', head, 6)
                rest = exact(peer, name_size + pad(name_size) + data_size + pad(data_size))
                self.setups.append((head + rest, rest[:name_size], rest[name_size + pad(name_size):][:data_size]))
                body = struct.pack(order + 'III', 1, BASE, MASK) + b'\0' * 20
                peer.sendall(struct.pack(order + 'BxHHH', 1, 11, 0, len(body) // 4) + body)
                space = socket.CMSG_SPACE(8 * 4)
                while True:
                    data, ancillary, _flags, _address = peer.recvmsg(4096, space)
                    if not data:
                        return
                    if data[0] == 16:   # InternAtom (the relay's generation mark): this server's atoms.
                        size = struct.unpack_from(order + 'H', data, 4)[0]
                        name = data[8:8 + size]
                        if not data[1]:
                            self.atoms.setdefault(name, 0x100 + len(self.atoms))
                        peer.sendall(struct.pack(order + 'BxHII', 1, 1, 0, self.atoms.get(name, 0)) + b'\0' * 20)
                        continue
                    fds = array.array('i')
                    for _level, _kind, payload in ancillary:
                        fds.frombytes(payload)
                    self.received.append((data, len(fds)))
                    if fds:
                        peer.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, fds)])
                        for fd in fds:
                            os.close(fd)
                    else:
                        peer.sendall(data)
            except (OSError, ConnectionError, struct.error):
                pass


@LINUX_ONLY
class RelayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp(prefix='x11-relay-', dir='/tmp')
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.server = StandInServer(folder)
        self.addCleanup(self.server.close)
        self.proved = (os.getpid(), os.getuid())   # The stand-in runs in this process: the kernel names it so.
        for patcher in (patch.object(x11, '_socket_path', return_value=self.server.path),
                        patch.object(x11, 'server', side_effect=lambda path, abstract, deadline: self.proved),
                        patch.object(x11, '_cookie', return_value=COOKIE)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def relay(self, *, admit=True):
        relay = relay_module.Relay(dict(DISPLAY=':0'))
        self.addCleanup(relay.close)
        if admit:   # The launch pin, proved: this test's own process is the browser's (BrowserProcess's admit).
            relay.admit(lambda pid: pid == os.getpid())
        host_waits.until(lambda: len(self.server.setups) >= 1, what='the sentinel connection')
        self.setups_before = len(self.server.setups)   # The sentinel's own setup.
        return relay

    def client(self, relay, *, order=0x6C, auth=(b'MIT-MAGIC-COOKIE-1', b'the browser!!!!!')):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.settimeout(5)
        sock.connect('\0/tmp/.X11-unix/X' + relay.display[1:])
        e = '<' if order == 0x6C else '>'
        name, data = auth
        try:
            sock.sendall(struct.pack(e + 'BxHHHHxx', order, 11, 0, len(name), len(data))
                         + name + b'\0' * pad(len(name)) + data + b'\0' * pad(len(data)))
        except (BrokenPipeError, ConnectionResetError):
            # A refused client can be closed before its setup is written (the relay refuses at accept, from the
            # peer's credentials alone; VM CI 16549a8fe9b, Linux): the caller's closed()/reply() judges the socket.
            pass
        return sock

    def reply(self, sock, order='<'):
        head = exact(sock, 8)
        return head + exact(sock, struct.unpack_from(order + 'H', head, 6)[0] * 4)

    def test_the_browser_gets_the_relays_display_and_no_credential(self):
        profile = Path(tempfile.mkdtemp(prefix='angelo-fab-browser-'))
        self.addCleanup(shutil.rmtree, profile, ignore_errors=True)
        env, relay = launch.handoff_display(dict(DISPLAY=':0', XAUTHORITY='/run/user/1/gdm/Xauthority'),
                                            dict(DISPLAY=':0'), profile, (True, False))
        self.addCleanup(relay.close)
        self.assertRegex(env['DISPLAY'], r'^:\d{4}$')
        self.assertEqual(env['DISPLAY'], relay.display)
        self.assertEqual(env['XAUTHORITY'], str(profile / relay_module.NO_AUTHORITY))
        self.assertFalse(os.path.lexists(env['XAUTHORITY']), 'the browser finds no credential to send')
        self.assertEqual(launch.handoff_display({'A': '1'}, {}, profile, (False, True)), ({'A': '1'}, None))
        with patch.object(x11, 'server', side_effect=x11.X11Unavailable('DISPLAY_UNSAFE')), \
                self.assertRaises(BrowserUnavailable) as caught:
            launch.handoff_display({}, dict(DISPLAY=':0'), profile, (True, False))
        self.assertEqual(caught.exception.code, 'DISPLAY_UNSAFE')

    def test_the_cookie_replaces_whatever_the_browser_sends_in_either_byte_order(self):
        relay = self.relay()
        for order, e in ((0x6C, '<'), (0x42, '>')):
            with self.subTest(order=e):
                sock = self.client(relay, order=order)
                reply = self.reply(sock, e)
                self.assertEqual(reply[0], 1)
                self.assertEqual(struct.unpack_from(e + 'II', reply, 12), (BASE, MASK))
                _raw, name, data = self.server.setups[-1]
                self.assertEqual((name, data), (b'MIT-MAGIC-COOKIE-1', COOKIE))
                self.assertEqual(relay.client(BASE), os.getpid(), 'the relayed connection\'s client ID names it')
                self.assertIsNone(relay.client(0x00600000))
        with patch.object(x11, '_cookie', return_value=None):   # A server that admits this user without one.
            relay = self.relay()
            self.reply(self.client(relay))
            self.assertEqual(self.server.setups[-1][1:], (b'', b''))

    def test_another_server_gets_no_byte_and_the_browser_is_closed(self):
        """A server that answers at the display after the proved one stopped: nothing is sent to it."""
        relay = self.relay()
        relay._server = (1, 0)   # The proved server; the stand-in now answering is another process.
        sock = self.client(relay)
        self.assertTrue(closed(sock), 'the browser\'s connection is closed')
        host_waits.until(lambda: relay.refused == 'DISPLAY_CHANGED', what='the relay records the change')
        self.assertEqual(len(self.server.setups), self.setups_before, 'the other server got no setup or cookie')
        killed = []
        browser = SimpleNamespace(_pid=41, _relay=relay, _owner=SimpleNamespace(
            signal_leader=lambda row, sig, deadline: killed.append(sig)))
        with patch('angelo_agent.fab_browser_ownership.process', return_value={'pid': 41, 'zombie': False}):
            self.assertEqual(launch.display_changed(browser), 'DISPLAY_CHANGED')
        self.assertEqual(len(killed), 1)
        self.assertIsNone(launch.display_changed(SimpleNamespace(_relay=None)))

    def test_descriptors_travel_with_their_bytes_both_ways(self):
        relay = self.relay()
        sock = self.client(relay)
        self.reply(sock)
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        try:
            sock.sendmsg([b'\x8a\x00\x01\x00'], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [write]))])
        finally:
            os.close(write)
        data, ancillary, _flags, _address = sock.recvmsg(64, socket.CMSG_SPACE(4))
        self.assertEqual(data, b'\x8a\x00\x01\x00')
        (fd,) = array.array('i', ancillary[0][2])
        os.write(fd, b'shared')   # The echoed descriptor is the pipe this test sent.
        os.close(fd)
        self.assertEqual(os.read(read, 6), b'shared')
        self.assertEqual(self.server.received[-1], (b'\x8a\x00\x01\x00', 1))
        sock.sendall(b'\x2b\x00\x01\x00' * 4096)
        self.assertEqual(exact(sock, 4 * 4096), b'\x2b\x00\x01\x00' * 4096)

    def test_another_accounts_process_is_refused(self):
        relay = self.relay()
        with patch.object(x11, '_connected_peer', side_effect=lambda connection: (12345, os.getuid() + 1)):
            sock = self.client(relay)
            self.assertTrue(closed(sock))
        self.assertEqual(len(self.server.setups), self.setups_before)
        self.assertIsNone(relay.refused)

    def test_a_latched_change_ends_every_relayed_connection_and_names_no_owner(self):
        """Review 16549a8fe9b MUST 7 (a stated limit, made to fail closed): connections open at a generation change
        kept forwarding until the next idle check, and a recycled base still named the browser."""
        relay = self.relay()
        sock = self.client(relay)
        self.reply(sock)
        self.assertEqual(relay.client(BASE), os.getpid())
        relay._latch()
        self.assertTrue(closed(sock), 'nothing more reaches a server whose generation changed')
        self.assertIsNone(relay.client(BASE), 'no window is the browser\'s after the change')
        self.assertEqual(relay.refused, 'DISPLAY_CHANGED')

    def test_a_range_whose_client_the_server_ended_names_no_one(self):
        """Review 16549a8fe9b MUST 9 (a stated limit, made to fail closed): the reply forwarder can be blocked on
        the browser while the server ends that client and gives its base to another; the hang-up is seen behind the
        replies the browser hasn't read."""
        up, server = socket.socketpair()
        self.addCleanup(up.close)
        self.addCleanup(server.close)
        self.assertTrue(relay_module._open(up))
        server.sendall(b'unread replies')
        server.shutdown(socket.SHUT_WR)
        self.assertFalse(relay_module._open(up), 'ended, though replies are still queued for the browser')
        up.close()
        self.assertFalse(relay_module._open(up))

    def test_a_socket_that_will_not_close_is_kept_and_every_other_still_ends(self):
        """Review 9586101ad4b MUST 9: close() emptied its list before closing, so one failing close lost the rest."""
        relay = self.relay()
        sock = self.client(relay)
        self.reply(sock)

        class Stuck:
            def shutdown(self, how):
                pass

            def close(self):
                raise OSError('will not close')
        stuck = Stuck()
        relay._sockets.add(stuck)
        self.assertFalse(relay.close(), 'unproved: the relay stays its owner')
        self.assertEqual(relay._sockets, {stuck}, 'kept for the retry')
        self.assertTrue(closed(sock), 'every other connection ended')
        relay._sockets.discard(stuck)
        self.assertTrue(relay.close(), 'the retry ends it')

    def test_nothing_is_forwarded_before_the_launch_pin_and_then_only_for_its_processes(self):
        """Review 9586101ad4b MUST 6: the relay listened before the leader was pinned and admitted any process of the
        person's account; a leader that ran another program could be relayed to."""
        relay = self.relay(admit=False)
        sock = self.client(relay)
        threading.Event().wait(.2)
        self.assertEqual(len(self.server.setups), self.setups_before, 'held until the pin is decided')
        relay.admit(lambda pid: pid == os.getpid())
        self.assertEqual(self.reply(sock)[0], 1, 'forwarded once admitted')
        other = self.relay(admit=False)
        other.admit(lambda pid: False)
        refused = self.client(other)
        self.assertTrue(closed(refused), 'not the pinned browser\'s process: closed, no byte upstream')

    def test_a_refused_pin_disables_the_relay_at_once(self):
        relay = self.relay(admit=False)
        waiting = self.client(relay)
        relay.disable()
        self.assertTrue(closed(waiting), 'the connection waiting for the pin ends')
        self.assertEqual(len(self.server.setups), self.setups_before, 'nothing reached the server')

    def test_a_connection_proves_the_relays_server_generation_by_its_atom(self):
        """Review 9586101ad4b MUST 7: Angelo's own window connections read IDs with the relay's ranges whatever server
        they reached; now only a connection that finds the sentinel's atom counts (atoms end with their server)."""
        relay = self.relay()
        name, atom = relay._mark
        self.assertTrue(name.startswith(b'_ANGELO_FAB_') and atom)
        same = SimpleNamespace(atom=lambda wanted: self.server.atoms.get(wanted, 0))
        other = SimpleNamespace(atom=lambda wanted: 0)   # A new server generation knows no such atom.
        self.assertTrue(relay.proves(same))
        unanswered = SimpleNamespace(atom=lambda wanted: (_ for _ in ()).throw(OSError('no answer')))
        self.assertFalse(relay.proves(unanswered))
        self.assertIsNone(relay.refused, 'no answer is never a change')
        self.assertFalse(relay.proves(other))
        self.assertEqual(relay.refused, 'DISPLAY_CHANGED', 'a server without the atom: changed (4dcb MUST 7)')
        self.assertFalse(relay.proves(same), 'nothing after a latched change')

    def test_a_sentinel_whose_server_hung_up_behind_queued_data_is_a_change(self):
        """Review 4dcb6bc8026 MUST 6: select + MSG_PEEK found a queued byte and missed the hang-up behind it. The
        watcher is off here, so only the synchronous check can see it (review f9a96a81c71 SHOULD)."""
        with patch.object(relay_module.Relay, '_watch', lambda relay: None):
            relay = self.relay()
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        owned, relay._sentinel = relay._sentinel, ours
        self.addCleanup(owned.close)   # The relay's own sentinel, closed with the test.
        self.assertIsNone(relay.check())
        theirs.sendall(b'queued event')
        self.assertIsNone(relay.check(), 'data alone is no change')
        theirs.shutdown(socket.SHUT_WR)
        self.assertEqual(relay.check(), 'DISPLAY_CHANGED')

    def test_disabling_ends_the_sentinel_and_everything_relayed(self):
        relay = self.relay(admit=False)
        waiting = self.client(relay)
        relay.disable()
        self.assertTrue(closed(waiting))
        self.assertIsNone(relay.refused, 'a refused pin is not a display change')
        self.assertEqual((relay._listener.fileno(), relay._sentinel.fileno()), (-1, -1),
                         'closed by disable itself, whatever cleanup follows (review f9a96a81c71 MUST 5)')
        self.assertTrue(relay.close())

    def test_a_stream_whose_process_no_longer_passes_is_ended_while_it_runs(self):
        """Review f9a96a81c71 MUST 4: admission was read at arrival and before setup, never while the stream ran."""
        relay = self.relay(admit=False)
        state = {'ok': True}
        relay.admit(lambda pid: pid == os.getpid() and state['ok'])
        sock = self.client(relay)
        self.reply(sock)
        self.assertEqual(relay.client(BASE), os.getpid())
        state['ok'] = False   # Another program now, or another parent.
        host_waits.until(lambda: relay.client(BASE) is None, what='the stream loses its range')
        self.assertTrue(closed(sock), 'both directions end')

    def test_a_stream_revoked_during_its_setup_publishes_no_range(self):
        """Review 1e91e333a32 MUST 2: the vetter could snapshot a stream before its upstream existed and end only the
        browser's side, leaving the range published and the upstream open."""
        relay = self.relay(admit=False)
        state = {'ok': True}
        relay.admit(lambda pid: pid == os.getpid() and state['ok'])
        real = relay._upstream

        def revoked_mid_setup(deadline, order, major, minor, record=None):
            up, reply = real(deadline, order, major, minor, record)
            relay._revoke(record)   # The vetter's revocation lands while the setup reply is in flight.
            return up, reply
        with patch.object(relay, '_upstream', side_effect=revoked_mid_setup):
            sock = self.client(relay)
            self.assertTrue(closed(sock), 'the browser gets no setup reply')
        self.assertIsNone(relay.client(BASE), 'no range was published')

    def test_a_reused_pid_never_inherits_a_streams_proof(self):
        relay = self.relay(admit=False)
        proof = {'value': (os.getpid(), '1', 'chrome')}
        relay.admit(lambda pid: proof['value'] if pid == os.getpid() else False)
        sock = self.client(relay)
        self.reply(sock)
        proof['value'] = (os.getpid(), '2', 'chrome')   # Another process now has that PID.
        host_waits.until(lambda: relay.client(BASE) is None, what='the stream is ended')
        self.assertTrue(closed(sock))

    def test_a_base_the_browser_ever_had_is_never_the_editors(self):
        """Review 1e91e333a32 MUST 4: while a stream was being ended, its windows read as Angelo's editor."""
        relay = self.relay()
        sock = self.client(relay)
        self.reply(sock)
        self.assertTrue(relay.was_browser(BASE))
        self.assertFalse(relay.was_browser(0x00600000))
        sock.close()
        host_waits.until(lambda: relay.client(BASE) is None, what='the stream ends')
        self.assertTrue(relay.was_browser(BASE), 'retired, still never the editor')

    def test_nothing_read_after_a_revocation_is_sent(self):
        """Review 5a95497f1f9 MUST 2: a chunk already read could still be written after the refusal was published."""
        sent = []

        class Target:
            def sendmsg(self, buffers, ancillary):
                sent.append(buffers)
                return len(buffers[0])

            def sendall(self, data):
                sent.append(data)

            def shutdown(self, how):
                pass
        source, peer = socket.socketpair()
        self.addCleanup(source.close)
        self.addCleanup(peer.close)
        peer.sendall(b'request read before the revocation')
        relay_module._forward(source, Target(), gate=lambda: False)
        self.assertEqual(sent, [], 'refused at the write, after the read')

    def test_a_process_started_after_the_accept_is_not_the_connector(self):
        """Review 5a95497f1f9 MUST 3: a reused PID read after the connector left could pass both proofs."""
        tick = os.sysconf('SC_CLK_TCK')
        self.assertTrue(relay_module._started_by((7, str(10 * tick), 'chrome'), 10.5))
        self.assertFalse(relay_module._started_by((7, str(11 * tick), 'chrome'), 10.5))
        self.assertTrue(relay_module._started_by(True, 10.5), 'a stand-in proof is not judged')

    def test_a_replaced_listening_socket_gets_no_setup(self):
        """Review 5a95497f1f9 MUST 5: a listener recreated with the same credentials while the old server held the
        sentinel; only two live servers on one listener stay the stated exception."""
        relay = self.relay()
        relay._listener_file = (0, 0)   # The file the relay started with is gone; another listens there now.
        sock = self.client(relay)
        self.assertTrue(closed(sock))
        self.assertEqual(len(self.server.setups), self.setups_before, 'nothing sent to the replacement')
        self.assertEqual(relay.refused, 'DISPLAY_CHANGED')

    def test_a_refusal_latched_before_the_close_refuses_the_retention(self):
        """Review 5a95497f1f9 MUST 6: close_relay sampled the refusal before the close; a latch in between was lost."""
        relay = self.relay()
        browser = SimpleNamespace(_relay=relay)
        real_close = relay.close

        def close():
            relay._latch()   # The sentinel watcher latches just before the close takes effect.
            return real_close()
        with patch.object(relay, 'close', side_effect=close), self.assertRaises(BrowserUnavailable) as caught:
            launch.close_relay(browser, retain=True)
        self.assertEqual(caught.exception.code, 'DISPLAY_CHANGED')

    def test_a_listener_that_changes_under_established_streams_ends_them(self):
        """Review 106c1f5e566 MUST 4: a replacement listener was seen only at the next new setup."""
        relay = self.relay()
        sock = self.client(relay)
        self.reply(sock)
        relay._listener_file = (0, 0)   # The session's listener is another now.
        host_waits.until(lambda: relay.refused == 'DISPLAY_CHANGED', what='the vetter latches the change')
        self.assertTrue(closed(sock), 'established streams end')

    def test_no_relay_without_a_provable_listener(self):
        """Review 106c1f5e566 MUST 3: a missed stat left the listener check off for the relay's whole life."""
        with patch.object(relay_module, '_inode', return_value=None), self.assertRaises(x11.X11Unavailable):
            relay_module.Relay(dict(DISPLAY=':0'))

    def test_the_connector_is_the_kernels_own_identity_where_it_has_one(self):
        """Review 106c1f5e566 MUST 2: SO_PEERPIDFD names the process that connected, alive or not."""
        self.assertIsNone(relay_module._connector(None), 'no pidfd: not judged')
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        pidfd = relay_module._peer_pidfd(ours)
        if pidfd is None:
            self.skipTest(host_test_policy.environment_skip('SO_PEERPIDFD needs Linux 6.5+'))
        self.addCleanup(relay_module._close_fd, pidfd)
        self.assertEqual(relay_module._connector(pidfd), os.getpid())
        self.assertEqual(relay_module._connector(10 ** 6), -1, 'unreadable: refused, never "the same process"')

    def test_only_a_kernel_without_the_option_falls_back_to_the_pid(self):
        """Review 44886ba2e2a MUST 2: every lookup error fell back to the numeric PID, exhaustion included."""
        import errno
        for code, expected in ((errno.ENOPROTOOPT, None), (errno.EINVAL, None), (errno.EMFILE, -1)):
            with self.subTest(code=code):
                sock = SimpleNamespace(getsockopt=lambda *args, code=code: (_ for _ in ()).throw(OSError(code, 'x')))
                self.assertEqual(relay_module._peer_pidfd(sock), expected)
        self.assertEqual(relay_module._connector(-1), -1, 'a failed lookup never passes as the connector')

    def test_the_synchronous_check_sees_a_changed_listener(self):
        """Review 44886ba2e2a MUST 4: a sign-in kept between vetter passes skipped the listener check."""
        with patch.object(relay_module.Relay, '_vet', lambda relay: None):
            relay = self.relay()
        self.assertIsNone(relay.check())
        relay._listener_file = (0, 0)
        self.assertEqual(relay.check(), 'DISPLAY_CHANGED')

    def test_the_display_ends_with_the_relay(self):
        relay = self.relay()
        address = '\0/tmp/.X11-unix/X' + relay.display[1:]
        sock = self.client(relay)
        self.reply(sock)
        relay.close()
        self.assertTrue(closed(sock), 'open connections end too')
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(probe.close)
        with self.assertRaises(OSError):
            probe.connect(address)
        self.assertIsNone(relay.client(BASE), 'its records end with it')
        self.assertIsNone(relay.refused, 'its own close is no display change')

    def test_the_window_owner_is_the_browser_only_through_its_own_relay(self):
        """Review b44c1731c16 MUST 3: owners came from a process-wide table and a raw PID. Now a window is the
        browser's only when X-Resource names Angelo's process and the client ID is one of this relay's connections."""
        connection = x11.Connection.__new__(x11.Connection)
        connection._resources = 140

        def answer(client, pid):
            return (struct.pack('<BBHII', 1, 0, 1, 4, 1) + b'\0' * 20) + struct.pack('<IIII', client, 2, 4, pid)
        relay = SimpleNamespace(client=lambda client: 4242 if client == BASE else None, proves=lambda display: True)
        cases = [(answer(BASE, os.getpid()), [7]), (answer(0x00600000, os.getpid()), []),   # Another relay's range.
                 (answer(BASE, 4242), [])]   # A direct connection whose PID matches: not through the relay.
        for reply, owned in cases:
            with self.subTest(owned=owned), patch.object(x11.Connection, '_request', return_value=reply), \
                    patch.object(x11.Connection, 'listed', return_value=[7]):
                self.assertEqual(connection.owned(4242, relay), owned)
        with patch.object(x11.Connection, '_request', return_value=answer(BASE, os.getpid())), \
                patch.object(x11.Connection, 'listed', return_value=[7]):
            self.assertEqual(connection.owned(os.getpid()), [], 'Angelo\'s own windows are never the browser\'s')

    def test_a_lost_server_generation_latches_even_when_the_listener_stays(self):
        """Review b44c1731c16 MUST 3: a compositor keeps its listener (and so the peer credentials) across an XWayland
        restart. The relay's own connection to the server is its generation: when it closes, nothing more is relayed."""
        relay = self.relay()
        self.reply(self.client(relay))
        self.server.restart()
        host_waits.until(lambda: relay.refused == 'DISPLAY_CHANGED', what='the sentinel sees the restart')
        before = len(self.server.setups)
        self.assertTrue(closed(self.client(relay)), 'no new connection is relayed after it')
        self.assertEqual(len(self.server.setups), before)

    def test_a_connection_right_after_a_restart_gets_no_setup_even_before_the_watcher_sees_it(self):
        """Review 91a73cd70ae MUST 3: setup relied on the sentinel thread having published the change. The sentinel is
        now looked at synchronously right after the connect, so a new generation answering at once gets nothing."""
        with patch.object(relay_module.Relay, '_watch', lambda relay: None):   # No watcher: only the synchronous look.
            relay = self.relay()
        self.server.restart()
        before = len(self.server.setups)
        self.assertIsNone(relay.refused, 'nothing has published the change yet')
        sock = self.client(relay)
        self.assertTrue(closed(sock))
        self.assertEqual(len(self.server.setups), before, 'no setup, no cookie, to the new generation')
        self.assertEqual(relay.refused, 'DISPLAY_CHANGED')

    def test_a_clients_windows_are_no_ones_once_the_server_ends_it(self):
        relay = self.relay()
        self.reply(self.client(relay))
        self.assertEqual(relay.client(BASE), os.getpid())
        self.server.restart()
        host_waits.until(lambda: relay.client(BASE) is None, what='the range retires with its upstream')

    def test_a_refused_upstream_connection_latches(self):
        relay = self.relay()
        self.server.close()
        os.unlink(self.server.path)
        self.assertTrue(closed(self.client(relay)))
        host_waits.until(lambda: relay.refused == 'DISPLAY_CHANGED', what='the refused connection is latched')

    def test_setup_has_one_deadline_and_connections_have_a_cap(self):
        with patch.object(relay_module, 'SETUP_SECONDS', 0.5):
            relay = self.relay()
            slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(slow.close)
            slow.connect('\0/tmp/.X11-unix/X' + relay.display[1:].split('.')[0])
            slow.sendall(b'\x6c\x00\x0b')   # A setup that never finishes.
            slow.settimeout(host_waits.CAP_S)
            self.assertTrue(closed(slow), 'its deadline ended it')
        with patch.object(relay_module, 'CONNECTIONS', 1):
            relay = self.relay()
            kept = self.client(relay)
            self.reply(kept)
            try:
                over = self.client(relay)
            except (BrokenPipeError, ConnectionResetError):
                over = None   # Closed before its setup was even written.
            self.assertTrue(over is None or closed(over), 'one more than the cap is refused')

    def test_a_half_closed_side_still_gets_its_replies(self):
        relay = self.relay()
        sock = self.client(relay)
        self.reply(sock)
        payload = b'\x2b\x00\x01\x00' * 8192
        sock.sendall(payload)
        sock.shutdown(socket.SHUT_WR)
        self.assertEqual(exact(sock, len(payload)), payload, 'the echo drains after the browser stopped writing')

    def test_a_latched_display_ends_devtools_calls_and_check_sign_in(self):
        """Review b44c1731c16 MUST 3: a change after the start surfaced as CLOSED or TIMEOUT, and Check Sign-in could
        retain the sign-in. Every DevTools call and the hand-off now check the latch first."""
        from angelo_agent.fab_browser_process import BrowserProcess
        browser = BrowserProcess.__new__(BrowserProcess)
        browser._relay, browser._pid, browser._closed = SimpleNamespace(check=lambda: 'DISPLAY_CHANGED'), None, False
        with self.assertRaises(BrowserUnavailable) as caught:
            browser._check(None, float('inf'))
        self.assertEqual(caught.exception.code, 'DISPLAY_CHANGED')
        source = Path(launch.__file__).with_name('fab_browser_manual_connection.py').read_text(encoding='utf-8')
        start = source.index('def finish_manual_login')
        self.assertLess(source.index('display_changed(self._browser)', start), source.index('old.close(retain_profile=True)', start),
                        'the latch is checked before the sign-in is retained')

    def test_the_sessions_screen_is_kept(self):
        relay = relay_module.Relay(dict(DISPLAY=':0.1'))
        self.addCleanup(relay.close)
        self.assertRegex(relay.display, r'^:\d{4}\.1$')


if __name__ == '__main__':
    unittest.main()
