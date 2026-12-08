# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The X11 relay's socket I/O (fab_browser_x11_relay): bounded exact reads, the setup message, hang-up-aware
liveness, independent closes, forwarding bytes with the descriptors that travel with them, and the kernel facts that
identify a connection's process and the session's listener. Split from the relay by responsibility (module size); the
relay imports every name here as before."""
import array
import os
import socket
import struct
import time

_FDS = 64             # SCM_RIGHTS descriptors per message (X sends a few at most).


def _exact(sock, size, deadline):
    data = b''
    while len(data) < size:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('setup deadline')
        sock.settimeout(left)
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError('closed during setup')
        data += chunk
    return data


def _left(deadline):
    """The time left before ``deadline``; TimeoutError once it has passed (never a fresh minimum)."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError('setup deadline')
    return left


def _pad(size):
    return (4 - size % 4) % 4


def _setup(order, major, minor, cookie):
    name = b'MIT-MAGIC-COOKIE-1' if cookie else b''
    cookie = cookie or b''
    return (struct.pack(order + 'BxHHHHxx', 0x42 if order == '>' else 0x6C, major, minor, len(name), len(cookie))
            + name + b'\0' * _pad(len(name)) + cookie + b'\0' * _pad(len(cookie)))


def _closed(sock):
    try:
        sock.close()
        return True
    except OSError:
        return False


def _open(up):
    """Whether the server still holds this upstream connection open, read without consuming it: a hang-up is seen
    even behind replies the browser hasn't taken yet (POLLRDHUP), so a range is never trusted after its client ended."""
    import select
    try:
        poller = select.poll()
        poller.register(up, select.POLLRDHUP | select.POLLHUP | select.POLLERR | select.POLLNVAL)
        return not poller.poll(0)
    except (OSError, ValueError):
        return False


def _close_all(fds):
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass


def _forward(source, target, gate=None):
    """Bytes and the descriptors sent with them, in order. End of input is passed on as a shutdown of the target's
    writing side, so the other direction still drains; an error ends both."""
    space = socket.CMSG_SPACE(_FDS * array.array('i').itemsize)
    try:
        while True:
            data, ancillary, flags, _address = source.recvmsg(1 << 16, space, getattr(socket, 'MSG_CMSG_CLOEXEC', 0))
            fds = array.array('i')
            for level, kind, payload in ancillary:
                if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                    fds.frombytes(payload[:len(payload) - len(payload) % fds.itemsize])
            try:
                if flags & socket.MSG_CTRUNC:
                    raise ConnectionError('descriptors lost')   # The stream can't stay in step with them.
                if not data:
                    target.shutdown(socket.SHUT_WR)
                    return
                if gate is not None and not gate():   # Revoked or refused since the read: nothing more is sent.
                    raise ConnectionError('revoked')
                sent = target.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, fds)]) if fds else 0
                target.sendall(data[sent:])
            finally:
                _close_all(fds)
    except (OSError, ConnectionError):
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _inode(path):
    try:
        info = os.stat(path)
        return info.st_dev, info.st_ino
    except OSError:
        return None


def _boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, 'CLOCK_BOOTTIME') else None


def _started_by(proof, accepted_at):
    """Whether the proved process (``proof``: PID, start in clock ticks since boot, program) had started by the time
    its connection was accepted; a proof without a start (a test's stand-in) or no boot clock is not judged."""
    if accepted_at is None or not isinstance(proof, tuple) or len(proof) < 2:
        return True
    try:
        return int(proof[1]) / os.sysconf('SC_CLK_TCK') <= accepted_at
    except (TypeError, ValueError, OSError):
        return False


def _peer_pidfd(sock):
    """A pidfd for the process that connected ``sock`` (SO_PEERPIDFD); None only where the kernel has no such option
    (ENOPROTOOPT, or EINVAL from kernels that don't know the option number); -1 when it has one and the lookup failed
    (descriptors exhausted, the peer gone): refused, never a fall-back to the numeric PID (review 44886ba2e2a MUST 2)."""
    import errno
    try:
        return sock.getsockopt(socket.SOL_SOCKET, getattr(socket, 'SO_PEERPIDFD', 77))
    except OSError as error:
        return None if error.errno in (errno.ENOPROTOOPT, errno.EINVAL) else -1


def _connector(pidfd):
    """The PID that pidfd names now, -1 once that process has exited, None without a pidfd (not judged)."""
    if pidfd is None:
        return None
    if pidfd < 0:
        return -1
    try:
        with open('/proc/self/fdinfo/%d' % pidfd, 'rb') as handle:
            for line in handle.read(4096).splitlines():
                if line.startswith(b'Pid:'):
                    return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return -1


def _close_fd(fd):
    if fd is not None and fd >= 0:
        try:
            os.close(fd)
        except OSError:
            pass
