# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Who is at the other end of a local CLI connection (``external_cli``): the kernel's answer, never the peer's word.

POSIX reads the peer's UID before any frame (Linux ``SO_PEERCRED``; macOS ``LOCAL_PEERCRED`` with ``LOCAL_PEERPID``
for display). Windows reads the client's one preamble byte and impersonates it, so the kernel names the user before
any frame (``cli_pipe_windows.identify``). No bpy.
"""

import os
import socket
import struct
import sys
from dataclasses import dataclass

from . import cli_pipe_windows

SOL_LOCAL = 0          # <sys/un.h> on macOS
LOCAL_PEERPID = 2      # <sys/un.h> on macOS; display-only
XUCRED_SIZE = 76       # struct xucred: version, uid, ngroups, 16 groups
XUCRED_VERSION = 0


@dataclass(frozen=True)
class Peer:
    uid: object = None      # None when the platform has no peer-credential API
    pid: object = None      # display-only; PIDs can be reused
    checked: bool = False


def this_user():
    """Who a peer must be: the effective UID on POSIX, the process token's user SID on Windows."""
    return cli_pipe_windows.this_user() if sys.platform == "win32" else os.geteuid()


def peer_credentials(sock):
    """Kernel-reported peer UID (and PID where available); on Windows the pipe client's user SID by impersonation.

    Raises OSError when an available API fails, so the caller refuses the
    connection instead of trusting it. Platforms without an API return an
    unchecked Peer; the private runtime directory is then the only boundary.
    Windows reads the client's preamble byte within the connection's timeout first (``identify``).
    """
    if isinstance(sock, cli_pipe_windows.PipeConnection):
        sid, pid = cli_pipe_windows.identify(sock)   # PeerRefused (an OSError) when it can't be read.
        return Peer(sid, pid, True)
    if hasattr(socket, "SO_PEERCRED"):  # Linux: struct ucred {pid_t; uid_t; gid_t}
        raw = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII"))
        pid, uid, _gid = struct.unpack("iII", raw)
        return Peer(uid, pid, True)
    if hasattr(socket, "LOCAL_PEERCRED"):  # macOS/BSD: struct xucred
        raw = sock.getsockopt(SOL_LOCAL, socket.LOCAL_PEERCRED, XUCRED_SIZE)
        version, uid = struct.unpack_from("=II", raw)
        if version != XUCRED_VERSION:
            raise OSError("Unknown peer credential structure version")
        pid = None
        if sys.platform == "darwin":
            try:
                pid = struct.unpack("=i", sock.getsockopt(SOL_LOCAL, LOCAL_PEERPID, 4))[0]
            except OSError:
                pid = None
        return Peer(uid, pid, True)
    return Peer()
