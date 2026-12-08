# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab browser's only way to the X display on Linux: a relay Angelo owns, so the display's credential goes only
to the X server Angelo proved (reviews d15df002ae7 and b44c1731c16, MUST 3).

Chrome connects to a display by name. Before 2.2.0 it was given the session's display and a copy of its
MIT-MAGIC-COOKIE-1, and Angelo could only check, before and after the start, that the name still reached the proved
server: if that server restarted in between, another local account could take its vacant abstract socket and receive
Chrome's cookie, which the restarted server could still honour. Now:

* Angelo binds a free display of its own in the abstract namespace (``@/tmp/.X11-unix/X<n>``, the name libxcb tries
  first; a bound abstract name can't be taken by anyone else, and it goes away with Angelo's process). The browser
  gets ``DISPLAY=:<n>`` (with the session's screen) and an authority file that doesn't exist, so it holds and sends no
  credential at all.
* Only a process of this user may connect (the kernel's SO_PEERCRED on the accepted socket), at most ``CONNECTIONS``
  at once, each finishing its setup within ``SETUP_SECONDS``.
* The relay holds one connection of its own to the proved server for the browser's whole life (the sentinel): the
  server's generation. A server that stops or restarts closes it, even when a compositor keeps the listening socket
  (and so the peer credentials) across an XWayland restart. For each browser connection Angelo connects to the
  session's display, checks that this very socket's peer is the proved server and that the sentinel still stands,
  and only then sends the setup, with the cookie in place of whatever the browser sent. Any other answer, a refused
  connection or setup, or a lost sentinel latches ``refused`` (``DISPLAY_CHANGED``); nothing is sent to another
  server, and the start, the window proof, every DevTools call and Check Sign-in end with that reason.
* After setup it forwards bytes both ways unchanged, with the file descriptors that travel with them (SCM_RIGHTS: the
  MIT-SHM and DRI3 buffers Chrome shares with the server), one thread per direction; a side that stops writing is
  passed on as such while the other direction drains.

The X server now records Angelo as the client of the browser's connections, so the window proof
(fab_browser_manual_window_linux) asks this relay, never a process-wide table: a window counts as the browser's only
when X-Resource names Angelo's own process as its client, the client's ID is the resource base of one of this relay's
live upstream connections (from the setup reply the server sent it), and the kernel named the browser's process at
that connection's other end.
"""
import array
import errno
import os
import random
import re
import socket
import struct
import threading
import time

from . import fab_browser_x11 as x11
from .fab_browser_x11_relay_io import (_FDS, _boottime, _close_all, _close_fd, _closed, _connector,  # noqa: F401
                                      _exact, _forward, _inode, _left, _open, _pad, _peer_pidfd, _setup,
                                      _started_by)

NO_AUTHORITY = '.angelo-fab-no-xauthority'   # Never created: the browser finds no credential to send.
CONNECTIONS = 64      # Chrome opens a handful (browser, GPU, GTK); more is not the browser.
SETUP_SECONDS = 5     # A connection's whole setup, both directions.
VET_SECONDS = .5      # How often each admitted stream's process is read again while it runs.


class Relay:
    """One browser's private display; ``close`` ends it with the browser (BrowserProcess.close)."""

    def __init__(self, environ, *, seconds=1):
        display = environ.get('DISPLAY') or ''
        number = x11._display_number(display)
        screen = re.search(r'(\.\d{1,3})$', display)
        self._path = x11._socket_path(number)
        self._listener_file = _inode(self._path)   # The listening socket's file now: a recreated one is another.
        if self._listener_file is None:   # No provable listener: nothing is relayed (review 106c1f5e566 MUST 3).
            raise x11.X11Unavailable('DISPLAY_UNSAFE')
        self._server = x11.server(self._path, '\0/tmp/.X11-unix/X' + number, time.monotonic() + seconds)
        self._cookie = x11._cookie(number, environ)
        self._ranges = {}   # id(upstream) -> (base, mask, pid, upstream socket)
        self._sockets, self._threads, self._active = set(), [], 0
        self._state = threading.Lock()
        self.refused = None
        self._closed = False
        self._listener = self._sentinel = None
        # Nothing is forwarded until the browser's launch pin is decided (admit), and then only for the processes it
        # names (review 9586101ad4b MUST 6): a refused pin disables the relay at once.
        self._decided, self._admits = threading.Event(), None
        self._streams = {}   # id(down) -> record (pid, proof, down, up, revoked): each admitted stream (_vet).
        self._retired = set()   # Every resource base that was ever the browser's: never Angelo's editor (was_browser).
        self._ended = threading.Event()   # Set by close/disable: the vetting thread stops.
        self._mark = (b"", 0)   # The sentinel's generation mark (_intern), set before anything is relayed.
        try:
            deadline = time.monotonic() + max(seconds, 1)
            self._sentinel = self._upstream(deadline, '<', 11, 0)[0]
            self._mark = self._intern(deadline)
            self._listener, number = self._bind()
            self.display = ':%d%s' % (number, screen.group(1) if screen else '')
            self._start(self._watch, 'Fab X11 relay sentinel')
            self._start(self._accept, 'Fab X11 relay')
        except BaseException:
            self.close()
            raise

    def _start(self, target, name, *args):
        def run():
            try:
                target(*args)
            finally:
                with self._state:
                    if thread in self._threads:
                        self._threads.remove(thread)
        thread = threading.Thread(target=run, name=name, daemon=True)
        with self._state:
            if self._closed:
                raise ConnectionError('relay closed')
            self._threads.append(thread)
        try:
            thread.start()
        except BaseException:
            with self._state:
                self._threads.remove(thread)
            raise

    def _intern(self, deadline):
        """``(name, atom)``: an atom only this relay's server generation knows (InternAtom on the sentinel, before it
        is watched). Atoms last as long as their server, so a connection that finds the same atom reached the same
        generation, and one that doesn't is another server (review 9586101ad4b MUST 7)."""
        name = ('_ANGELO_FAB_%s' % os.urandom(8).hex()).encode('ascii')
        self._sentinel.settimeout(_left(deadline))
        self._sentinel.sendall(struct.pack('<BBHHxx', 16, 0, 2 + (len(name) + _pad(len(name))) // 4, len(name))
                               + name + b'\0' * _pad(len(name)))
        reply = _exact(self._sentinel, 32, deadline)
        atom = struct.unpack_from('<I', reply, 8)[0]
        if reply[0] != 1 or struct.unpack_from('<H', reply, 2)[0] != 1 or not atom:
            raise ConnectionRefusedError('the sentinel could not mark its server')
        return name, atom

    def proves(self, display):
        """Whether Angelo's own connection ``display`` reached this relay's server generation: it finds the
        sentinel's atom (only-if-exists), and no change has latched."""
        name, atom = self._mark
        if self.check() is not None:
            return False
        try:
            found = display.atom(name)
        except Exception:
            return False   # No answer: unproved this time, never a change.
        if found != atom:   # A server that answers without this generation's atom: the display changed (MUST 7).
            self._latch()
            return False
        return self.check() is None   # A latch that raced the lookup still counts (review f9a96a81c71 MUST 6).

    def admit(self, admits):
        """The launch pin is proved: ``admits(pid)`` says whether a connecting process is the browser's, checked when
        a connection arrives, before its setup goes upstream, and every VET_SECONDS while it runs (_vet)."""
        try:   # The vetter runs before anything is admitted (review 1e91e333a32 MUST 3).
            self._start(self._vet, 'Fab X11 relay vetting')
        except (ConnectionError, RuntimeError):
            self.disable()   # No vetter, no forwarding.
            return
        self._admits = admits
        self._decided.set()

    def _vet(self):
        """Every admitted stream's process is read again while it runs; one that no longer passes (another program,
        another parent) loses both directions and its range at once (review f9a96a81c71 MUST 4)."""
        while not self._ended.wait(VET_SECONDS):
            if _inode(self._path) != self._listener_file:
                self._latch()   # The session's listener changed: every stream ends (review 106c1f5e566 MUST 4).
            with self._state:
                streams = list(self._streams.values())
            for record in streams:
                try:   # The same proof as at admission: same process (PID, start, program), same lineage.
                    kept = (self._admits is not None and self._admits(record['pid']) == record['proof']
                            and _connector(record.get('pidfd')) in (None, record['pid']))
                except Exception:
                    kept = False
                if not kept:
                    self._revoke(record)

    def _still_admitted(self, record):
        with self._state:
            if record['revoked']:
                return False
        try:
            return self._admits is not None and self._admits(record['pid']) == record['proof']
        except Exception:
            return False

    def _revoke(self, record):
        """The stream loses its proof: no setup, range or forwarding from here (review 1e91e333a32 MUST 2)."""
        with self._state:
            record['revoked'] = True
            self._retire(record['up'])
            sockets = (record['down'], record['up'])
        for sock in sockets:
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _retire(self, up):
        """Under the lock: ``up``'s range names no one now, and its base is remembered as the browser's."""
        entry = self._ranges.pop(id(up), None) if up is not None else None
        if entry is not None:
            self._retired.add(entry[0])

    def was_browser(self, client_id):
        """Whether ``client_id`` is, or ever was, one of the browser's resource bases on this relay: such a window is
        never taken for Angelo's editor, even while its stream is being ended (review 1e91e333a32 MUST 4)."""
        with self._state:
            return client_id in self._retired or any(base == client_id for base, *_ in self._ranges.values())

    def disable(self):
        """The launch pin was refused: no connection is forwarded, and every one already relayed ends now."""
        with self._state:
            self._admits, self._closed = None, True   # As closed: nothing more is accepted, tracked or latched.
            connections = [self._listener, self._sentinel] + list(self._sockets)
        self._decided.set()
        self._ended.set()
        for sock in connections:   # Shut and closed here, whatever cleanup follows (review f9a96a81c71 MUST 5).
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            if _closed(sock):
                with self._state:
                    self._sockets.discard(sock)

    def _admitted(self, pid, deadline):
        if not self._decided.wait(max(0, deadline - time.monotonic())):
            return False
        admits = self._admits
        try:   # The proof (truthy): the process facts it was admitted on, compared again while it runs (_vet).
            proof = admits(pid) if admits is not None and not self._closed else None
        except Exception:
            return None
        return proof or None

    def check(self):
        """The latched refusal, after a synchronous look at the sentinel: a server that stopped or restarted has
        already closed it (the kernel queues its end before any new server can accept), so a check made right after
        a connection or an observation can't miss a generation change that a background thread hasn't seen yet."""
        sentinel = self._sentinel
        if self.refused is None and sentinel is not None and not self._closed and (
                not _open(sentinel) or _inode(self._path) != self._listener_file):
            self._latch()   # Its server hung up (seen behind queued data), or the session's listener changed
            #                 (reviews 4dcb6bc8026 MUST 6, 44886ba2e2a MUST 4: retention's own check sees it too).
        return self.refused

    def _latch(self, code='DISPLAY_CHANGED'):
        """Records the change and ends every relayed connection at once: nothing is forwarded to a server whose
        generation ended or can't be proved (review 16549a8fe9b MUST 7, a stated limit made to fail closed)."""
        with self._state:
            if self.refused is not None or self._closed:
                return
            self.refused = code
            connections = list(self._sockets)
        for sock in connections:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    @staticmethod
    def _bind():
        from . import addon_servers
        listener = addon_servers.permit(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))   # Angelo's own listener.
        try:
            for _ in range(64):
                number = random.randrange(1000, 10000)
                try:
                    listener.bind('\0/tmp/.X11-unix/X%d' % number)
                except OSError as error:
                    if error.errno == errno.EADDRINUSE:
                        continue
                    raise
                listener.listen(16)
                return listener, number
            raise x11.X11Unavailable('DISPLAY_UNAVAILABLE')
        except BaseException:
            listener.close()
            raise

    def _upstream(self, deadline, order, major, minor, record=None):
        """A connection to the proved server, set up with the session's cookie: ``(socket, reply)``. Refused, and
        latched, when its peer isn't the proved server, the sentinel has gone (checked right after the connect and
        again after the reply), the server refuses the setup, or it doesn't finish within ``deadline``."""
        up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            if self._sentinel is not None:
                self._track(up)   # From its creation: close() shuts it down even mid-setup.
            if record is not None:
                with self._state:
                    if record['revoked']:
                        raise ConnectionError('revoked')
                    record['up'] = up   # Before any setup byte: a revocation now ends it too.
            up.settimeout(_left(deadline))
            up.connect(self._path)
            if x11._connected_peer(up) != self._server or (self._sentinel is not None and self.check() is not None):
                raise ConnectionRefusedError('not the proved server, or not its generation')
            if self._listener_file is not None and _inode(self._path) != self._listener_file:
                raise ConnectionRefusedError('the listening socket was replaced')   # Review 5a95497f1f9 MUST 5.
            if record is not None and (not self._still_admitted(record)   # Fresh proof at the send (MUST 2),
                                       or _connector(record.get('pidfd')) not in (None, record['pid'])):
                raise ConnectionError('revoked')   # the connector itself included (review 44886ba2e2a MUST 2).
            if self.check() is not None or self._closed:   # The setup passes the same gate (review 106c MUST 1).
                raise ConnectionRefusedError('refused')
            up.settimeout(_left(deadline))
            up.sendall(_setup(order, major, minor, self._cookie))
            reply = _exact(up, 8, deadline)
            reply += _exact(up, struct.unpack_from(order + 'H', reply, 6)[0] * 4, deadline)
            if reply[0] != 1 or (self._sentinel is not None and self.check() is not None):
                raise ConnectionRefusedError('setup refused, or the generation ended during it')
            return up, reply
        except BaseException:
            if _closed(up):
                with self._state:
                    self._sockets.discard(up)   # Closed: no longer tracked (review 4dcb6bc8026 MUST 9).
            self._latch()   # Every failure to reach the proved server is a display change, slow ones included.
            raise

    def client(self, client_id):
        """The browser process at the other end of this relay's live upstream connection whose resource base is
        ``client_id`` (X-Resource's client ID for a window that connection made), or None."""
        if self.check() is not None:
            return None   # After a generation change no range names anyone (review 16549a8fe9b MUST 7).
        with self._state:
            if self.refused is not None or self._closed:   # Fenced: a latch between the check and here counts.
                return None
            for base, _mask, pid, up in self._ranges.values():
                if base == client_id:
                    return pid if _open(up) else None   # Its server ended it: the base may be another's (MUST 9).
        return None

    def close(self):
        """Ends the display: every socket shut down, every worker joined. False when a worker is still running after
        its budget (its sockets are already shut, so it can only end): the caller keeps this relay as its owner."""
        with self._state:
            self._closed = True
            sockets = [sock for sock in [self._listener, self._sentinel] + list(self._sockets) if sock is not None]
            threads = list(self._threads)
        self._decided.set()   # Wakes a connection still waiting for the pin: admits nothing once closed.
        self._ended.set()
        failed = set()
        for sock in sockets:   # Every one is tried; one that won't close stays listed for the retry (review MUST 9).
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            if not _closed(sock):
                failed.add(sock)
        with self._state:   # Closed ones leave the list; failed ones stay, even if a worker had let them go.
            self._sockets = (self._sockets - set(sockets)) | (failed - {self._listener, self._sentinel})
        deadline = time.monotonic() + 5
        for thread in threads:
            if thread is not threading.current_thread() and thread.ident is not None:
                thread.join(max(0, deadline - time.monotonic()))
        return not failed and not any(thread.is_alive() for thread in threads if thread is not threading.current_thread())

    def _track(self, *sockets):
        with self._state:
            if self._closed:
                raise ConnectionError('relay closed')
            self._sockets.update(sock for sock in sockets if sock is not None)

    def _watch(self):
        """The sentinel reads nothing (no events selected) until the server closes it: its generation ended."""
        try:
            self._sentinel.settimeout(None)
            while self._sentinel.recv(4096):
                pass
        except OSError:
            pass
        self._latch()

    def _accept(self):
        while True:
            try:
                down, _address = self._listener.accept()
            except OSError:
                return   # Closed.
            try:
                pid, uid = x11._connected_peer(down)
            except OSError:
                pid, uid = 0, -1
            pidfd = _peer_pidfd(down)   # The connector itself, where the kernel names it (SO_PEERPIDFD, Linux 6.5+).
            if pidfd is not None and _connector(pidfd) != pid:
                _close_fd(pidfd)
                pid, uid, pidfd = 0, -1, None   # Gone, or not the process the credentials name: refused.
            with self._state:
                admitted = uid == os.getuid() and pid > 0 and self._active < CONNECTIONS and not self._closed
                if admitted:
                    self._active += 1   # One slot per accepted connection, setup included.
            if not admitted:
                _close_fd(pidfd)
                down.close()   # Another account's process, or more connections than a browser opens.
                continue
            try:
                self._track(down)
                self._start(self._serve, 'Fab X11 relay connection', down, pid, _boottime(), pidfd)
            except (RuntimeError, ConnectionError):
                _close_fd(pidfd)   # The worker never took it (review 44886ba2e2a accepted note).
                with self._state:
                    self._active -= 1
                if _closed(down):   # Untracked only once its own close is proved (review f9a96a81c71 MUST 8).
                    with self._state:
                        self._sockets.discard(down)

    def _serve(self, down, pid, accepted_at=None, pidfd=None):
        up = None
        try:
            deadline = time.monotonic() + SETUP_SECONDS
            proof = self._admitted(pid, deadline)
            if not proof or not _started_by(proof, accepted_at):   # Not the pinned browser's, or not the connector
                return   # (a process started after the accept can't be the one at the socket: 5a95497f1f9 MUST 3).
            if _connector(pidfd) not in (None, pid):   # Exact connector identity, where the kernel gives it.
                return
            record = dict(pid=pid, proof=proof, down=down, up=None, revoked=False, pidfd=pidfd)
            with self._state:
                self._streams[id(down)] = record
            head = _exact(down, 12, deadline)
            order = {0x42: '>', 0x6C: '<'}.get(head[0])
            if order is None:
                return
            major, minor, name_size, data_size = struct.unpack_from(order + 'HHHH', head, 2)
            _exact(down, name_size + _pad(name_size) + data_size + _pad(data_size), deadline)   # Dropped.
            if self._admitted(pid, deadline) != proof:   # The same process, after a setup that may have stalled.
                return
            up, reply = self._upstream(deadline, order, major, minor, record)
            with self._state:
                if record['revoked']:
                    return
                if len(reply) >= 20:
                    base, mask = struct.unpack_from(order + 'II', reply, 12)
                    self._ranges[id(up)] = (base, mask, pid, up)
            if record['revoked'] or self.refused is not None or self._closed:   # The reply passes the same gate.
                return
            down.settimeout(_left(deadline))
            down.sendall(reply)
            down.settimeout(None)
            up.settimeout(None)

            def gate():   # One write gate for revocation, a display refusal and close (review 5a95497f1f9 MUST 2).
                return not record['revoked'] and self.refused is None and not self._closed

            def replies():
                _forward(up, down, gate)
                with self._state:   # The server ended this client: its windows are no one's from here.
                    self._retire(up)
            other = threading.Thread(target=replies, name='Fab X11 relay reply', daemon=True)
            other.start()
            _forward(down, up, gate)
            other.join()
        except (OSError, ConnectionError, TimeoutError, struct.error):
            pass
        finally:
            _close_fd(pidfd)
            with self._state:
                self._retire(up)
                self._streams.pop(id(down), None)
                self._active -= 1
            for sock in (down, up):   # Each closed on its own; one that won't stays tracked for close (MUST 9).
                if sock is not None and _closed(sock):
                    with self._state:
                        self._sockets.discard(sock)
