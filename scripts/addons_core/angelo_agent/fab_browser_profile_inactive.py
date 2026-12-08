# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""``ProfileLease``'s "no browser uses this profile" check (macOS and Linux), and its retry of a CPU-starved pass.

Process facts are read through ``fab_browser_profile``'s own names (``snapshot``, ``process``, ``arguments_text``),
so a test that stands in for them there stands in for them here too.
"""
import os
import time

STARVED_RETRIES, STARVED_SHARE = 2, 0.25


def _thread_cpu():
    """This thread's CPU seconds (work_clock.THREAD_CLOCK: ``time.thread_time``, or on macOS, whose bundled Python
    lacks it, the same clock through libSystem; calling ``time.thread_time`` there made every macOS claim fail with
    PROFILE_START_FAILED), or None on a platform with neither."""
    from .work_clock import THREAD_CLOCK
    return THREAD_CLOCK() if THREAD_CLOCK is not None else None


def _starved(error, wall, cpu):
    """A pass that ran out of time while this thread barely ran: it waited for Python's lock (a long frame or script
    on the main thread), so the time limit measured nothing about the processes. Measured on the Fab QA machine:
    3.16 s of wall time, 0.07 s of this thread's CPU. A slow scan that did use the CPU is not retried."""
    now = _thread_cpu()
    if cpu is None or now is None:
        return False   # Without this thread's CPU time no pass reads as starved: it refuses, as before 2.2.0.
    elapsed = time.monotonic() - wall
    return error.code in ('INSPECTION_TIMEOUT', 'INSPECTION_DEADLINE') and now - cpu < STARVED_SHARE * elapsed


SINGLETONS = ('SingletonLock', 'SingletonSocket', 'SingletonCookie')


def stale_singleton(folder):
    """Chrome's profile lock left by a browser that is gone: the ``SingletonLock`` link names ``<host>-<pid>`` with
    this host and a process that no longer runs, AND evidence tying the lock to this machine: either its own
    ``SingletonSocket`` (a socket of this user, paired with the profile's ``SingletonCookie``) refuses connections
    (a crash or force quit here), or its socket folder is gone, the lock is older than this boot and the profile is
    on a local filesystem (a power loss or restart; macOS and Linux). A process number alone proves nothing for a browser in
    another PID namespace or on a same-named machine sharing this home; those, a socket that answers, and anything
    unproved keep the lock in use, with the support message (reviews 39331e99301, 53cf900829f). Chrome takes a stale
    lock over when it starts and a purge removes the folder, so nothing is removed here. Before 2.2.0 any Singleton
    entry refused for good (QA 12-01). The caller's process scan must still find no browser naming the profile.
    Windows never reaches here (its Chrome lock is delete-on-close and its own lease reads it) and answers "in use":
    os.kill(pid, 0) there sends Ctrl+C to a console process group instead of asking about the process."""
    import socket
    if os.name == 'nt':
        return False
    lock = os.path.join(folder, 'SingletonLock')
    try:
        target = os.readlink(lock)
    except OSError:
        return False
    host, _, number = target.rpartition('-')
    if not host or host != socket.gethostname() or not number.isdecimal() or not 1 < int(number) < 1 << 22:
        return False
    try:
        os.kill(int(number), 0)
        return False   # Running (even a reused number): in use.
    except ProcessLookupError:
        pass
    except OSError:
        return False   # It exists under another user (EPERM): in use.
    socket_state = _socket_state(folder)
    if socket_state == 'refused':
        return True
    return socket_state == 'gone' and _older_than_boot(lock) and local_filesystem(folder)


def _socket_state(folder):
    """'refused': the lock's own socket (a socket of this user beside a SingletonCookie that matches the profile's,
    Chrome's pairing) exists and nobody accepts on it; 'gone': its folder no longer exists (cleared at a restart);
    None for anything else, a socket that answers included (review 53cf900829f MUST 1). Windows has neither these
    links nor user ids: None."""
    import socket
    import stat
    if os.name == 'nt':
        return None
    try:
        path = os.readlink(os.path.join(folder, 'SingletonSocket'))
        cookie = os.readlink(os.path.join(folder, 'SingletonCookie'))
    except OSError:
        return None
    if not os.path.isabs(path) or len(os.fsencode(path)) >= 100:
        return None
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return 'gone' if not os.path.lexists(os.path.dirname(path)) else None
    except OSError:
        return None
    try:
        paired = os.readlink(os.path.join(os.path.dirname(path), 'SingletonCookie')) == cookie
    except OSError:
        paired = False
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or not paired:
        return None
    if not local_filesystem(os.path.dirname(path)):
        return None   # A shared temporary folder: the listener may be on another machine (review 90317a40893 MUST 1).
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(0.5)
    try:
        probe.connect(path)
    except ConnectionRefusedError:
        return 'refused'
    except OSError:
        return None
    finally:
        probe.close()
    return None   # Something listens: a live browser.


def _older_than_boot(lock):
    try:
        changed = os.lstat(lock).st_mtime
    except OSError:
        return False
    booted = boot_time()
    return booted is not None and changed < booted - 1


def boot_time():
    """This system's boot time (seconds since the epoch), or None: unreadable, not finite, not in the past, or another
    system (review 53cf900829f MUST 2). Linux: /proc/stat btime; macOS: sysctl kern.boottime (its size checked)."""
    import math
    import sys
    import time
    value = None
    try:
        if sys.platform.startswith('linux'):
            with open('/proc/stat', 'rb') as handle:
                for line in handle.read(1 << 16).splitlines():
                    if line.startswith(b'btime '):
                        fields = line.split()
                        if len(fields) == 2 and fields[1].isdigit():
                            value = float(int(fields[1]))
                        break
        elif sys.platform == 'darwin':
            value = _darwin_boot_time()
    except (OSError, ValueError, AttributeError):
        return None
    return value if value is not None and math.isfinite(value) and 0 < value < time.time() else None


def _darwin_boot_time():
    import ctypes
    libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
    stamp = (ctypes.c_int64 * 2)()   # struct timeval: tv_sec (time_t), tv_usec (int, padded): 16 bytes.
    size = ctypes.c_size_t(ctypes.sizeof(stamp))
    if libc.sysctlbyname(b'kern.boottime', stamp, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
        return None
    return float(stamp[0]) if size.value == 16 else None


LOCAL_FILESYSTEMS = frozenset({'ext2', 'ext3', 'ext4', 'xfs', 'btrfs', 'f2fs', 'zfs', 'tmpfs', 'jfs', 'reiserfs',
                               'bcachefs'})
MNT_LOCAL = 0x00001000


def local_filesystem(folder):
    """Whether ``folder`` is on a local filesystem, so no other machine can have written its lock: Linux mountinfo
    (the mounts of the device backing it, all of a known local type), macOS statfs's MNT_LOCAL. Unknown is not local."""
    import sys
    if sys.platform == 'darwin':
        return _darwin_local(folder)
    try:   # The mount is the one backing the folder itself: its device number, never its path (review 90317a40893).
        device = os.stat(folder).st_dev
        wanted = '%d:%d' % (os.major(device), os.minor(device))
        with open('/proc/self/mountinfo', 'rb') as handle:
            lines = handle.read(1 << 22).decode('utf-8', 'replace').splitlines()
    except (OSError, ValueError):
        return False
    kinds = set()
    for line in lines:
        left, sep, right = line.partition(' - ')
        fields, rest = left.split(), right.split()
        if not sep or len(fields) < 5 or not rest:
            return False
        if fields[2] == wanted:
            kinds.add(rest[0])
    return bool(kinds) and kinds <= LOCAL_FILESYSTEMS


def _darwin_local(folder):
    """statfs(2) with 64-bit inodes (``statfs`` on arm64, ``statfs$INODE64`` on x86_64): f_flags & MNT_LOCAL."""
    import ctypes
    import platform

    class StatFs(ctypes.Structure):
        _fields_ = [('f_bsize', ctypes.c_uint32), ('f_iosize', ctypes.c_int32), ('f_blocks', ctypes.c_uint64),
                    ('f_bfree', ctypes.c_uint64), ('f_bavail', ctypes.c_uint64), ('f_files', ctypes.c_uint64),
                    ('f_ffree', ctypes.c_uint64), ('f_fsid', ctypes.c_int32 * 2), ('f_owner', ctypes.c_uint32),
                    ('f_type', ctypes.c_uint32), ('f_flags', ctypes.c_uint32), ('f_fssubtype', ctypes.c_uint32),
                    ('f_fstypename', ctypes.c_char * 16), ('f_mntonname', ctypes.c_char * 1024),
                    ('f_mntfromname', ctypes.c_char * 1024), ('f_flags_ext', ctypes.c_uint32),
                    ('f_reserved', ctypes.c_uint32 * 7)]
    try:
        libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        info, path = StatFs(), os.fsencode(os.path.realpath(folder))
        if platform.machine() == 'arm64':
            result = libc.statfs(path, ctypes.byref(info))
        else:
            result = getattr(libc, 'statfs$INODE64')(path, ctypes.byref(info))   # Not a Python identifier.
        if result != 0:
            return False
    except (OSError, AttributeError, ValueError):
        return False
    return bool(info.f_flags & MNT_LOCAL) and info.f_fstypename.decode('ascii', 'replace') in ('apfs', 'hfs')


def bundle_processes(rows, bundle):
    """The live processes of the bundle or installation. An unclaimed retained profile has no child start time
    against which to exclude unknown processes, so a process whose program the kernel won't name refuses."""
    from .fab_browser_ownership import OwnershipUnavailable
    if any(row['program'] is None and pid != os.getpid() for pid, row in rows.items()):
        raise OwnershipUnavailable('Browser helper inspection unknown')
    return {pid: row for pid, row in rows.items() if not row['zombie'] and (row['program'] or '').startswith(bundle)}


def inactive(lease, program):
    """``lease._inactive_checked`` with a starved pass retried; any other inspection failure is unproved."""
    from . import fab_browser_profile as profile
    for attempt in range(STARVED_RETRIES + 1):
        wall, cpu = time.monotonic(), _thread_cpu()
        try:
            return lease._inactive_checked(program)
        except profile.ProfileUnavailable:
            raise
        except profile.OwnershipUnavailable as error:
            if attempt < STARVED_RETRIES and _starved(error, wall, cpu):
                continue
            raise profile.ProfileUnavailable('PROFILE_INSPECTION_UNPROVED', lease) from None
        except (OSError, ValueError):
            raise profile.ProfileUnavailable('PROFILE_INSPECTION_UNPROVED', lease) from None


def inactive_checked(lease, program):
    """No process of the installation names this profile in its arguments: arguments only, never an environment, and
    only a process naming the profile matters, so the person's own Chrome is neither read nor counted (break-it review
    round 2, item 2). The process set must be the same after the pass, so one that started meanwhile is not missed."""
    from . import fab_browser_profile as profile
    unavailable, identity = profile.ProfileUnavailable, profile.identity
    if any(os.path.lexists(lease.path / name) for name in SINGLETONS) and not stale_singleton(lease.path):
        raise unavailable('PROFILE_IN_USE', lease)
    bundle = profile.browser_bundle(program)
    deadline = time.monotonic() + 3
    selected = bundle_processes(profile.snapshot(deadline), bundle)
    if len(selected) > 128:
        raise unavailable('PROFILE_INSPECTION_LIMIT', lease)
    texts = profile.arguments_text(set(selected), deadline)   # Arguments only: never another process's environment.
    for pid, row in selected.items():
        fresh = profile.process(pid, deadline)
        if fresh is None or fresh['zombie']:
            continue
        if identity(fresh) != identity(row) or pid not in texts:
            raise unavailable('PROFILE_INSPECTION_UNPROVED', lease)
        if profile.names_profile(texts[pid], str(lease.path)):
            raise unavailable('PROFILE_IN_USE', lease)
    final = bundle_processes(profile.snapshot(deadline), bundle)
    if {identity(row) for row in final.values()} != {identity(row) for row in selected.values()}:
        raise unavailable('PROFILE_INSPECTION_UNPROVED', lease)
