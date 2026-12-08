# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Linux owners of the Fab browser's process facts: which Chrome may run, and what the kernel says about processes.

The macOS owners read the kernel through libproc (fab_browser_macos_procs); Linux reads ``/proc`` directly (``ps``
truncates a program to its 15-byte name): the real user, parent, process group, start time (clock ticks since boot: a
PID reused within one tick shares it, so the pair identifies a process only together with a pidfd or Angelo's own
unreaped child) and the program's file, plus exact arguments. No other process's environment is read. Nothing returned
carries argument text; the caller gets identities and booleans, as on macOS.

Chrome is only a real program file inside a fixed installation folder that root owns and no one else may write
(Google Chrome's ``/opt/google/chrome``, a distribution's Chromium under ``/usr/lib*``; a root-owned link along the
folder, as an ostree system's /opt, resolves to the real folder): never a launcher script, a program link, a folder
from the environment, or a snap/flatpak (their confinement moves the process and profile out of
reach of these facts). Probed 2026-11-26 on Ubuntu 24.04 and Rocky 9 (Chrome 158) and Debian 12 (Chromium 156).
"""
import os
from pathlib import Path
import stat
import time

# (installation folder, program file inside it). The first that passes every check is used.
INSTALLS = (('/opt/google/chrome', 'chrome'),                   # Google Chrome (.deb and .rpm).
            ('/usr/lib/chromium', 'chromium'),                   # Debian, Ubuntu (non-snap), Arch.
            ('/usr/lib64/chromium-browser', 'chromium-browser'), # Fedora, RHEL/Rocky (EPEL).
            ('/usr/lib64/chromium', 'chromium'),                 # openSUSE.
            ('/usr/lib/chromium-browser', 'chromium-browser'))   # Older Ubuntu and derivatives.
MAX_PROCESSES = 8192
_ELF = b'\x7fELF'


def same_namespace():
    """Whether /proc shows this process's own PID namespace: a /proc mounted from another namespace would name other
    processes by these numbers (break-it review round 1, finding 5). Every fact and signal below requires it."""
    try:
        return int(os.readlink('/proc/self')) == os.getpid()
    except (OSError, ValueError):
        return False


def _root_controlled(path):
    """``path`` and every folder above it are root's and writable by no one else (a world-writable sticky folder
    such as /tmp never qualifies here)."""
    path = Path(path)
    for part in (path, *path.parents):
        info = os.lstat(part)
        if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return False
    return True


def _resolved_folder(folder):
    """``folder`` with its links resolved when every link along it is root's (an ostree system's /opt -> /var/opt):
    no one else can have redirected it. None when a link is not root's, or the folder is missing."""
    parts = Path(folder).parts
    current = Path(parts[0])
    try:
        for part in parts[1:]:
            current = current / part
            if os.path.islink(current) and os.lstat(current).st_uid != 0:
                return None
        return os.path.realpath(folder)
    except OSError:
        return None


def installed_program(folder, name):
    """The program ``folder/name`` (links of the folder resolved, root's only) when it is a real, root-controlled ELF
    program file, else None."""
    resolved = _resolved_folder(folder)
    if resolved is None:
        return None
    program = Path(resolved) / name
    try:
        info = os.lstat(program)
        if (not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o111 or info.st_mode & 0o6000
                or not _root_controlled(program)):
            return None
        fd = os.open(program, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if os.fstat(fd).st_ino != info.st_ino or os.read(fd, 4) != _ELF:
                return None
        finally:
            os.close(fd)
    except OSError:
        return None
    return str(program)


def chrome_program():
    """The first installed Chrome/Chromium by fixed rules; None when none is installed."""
    for folder, name in INSTALLS:
        found = installed_program(folder, name)
        if found is not None:
            return found
    return None


def browser_bundle(program):
    """The installation folder (with a trailing ``/``) of an accepted Chrome program: every helper the browser
    starts (zygote, renderers, GPU, crashpad) runs a program from it."""
    program = os.path.normpath(str(program))
    for folder, name in INSTALLS:
        if installed_program(folder, name) == program:
            return os.path.dirname(program) + '/'
    return None


def _read(pid, name, limit=1 << 20):
    with open('/proc/%d/%s' % (pid, name), 'rb', buffering=0) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError('oversized')
    return data


def _program(pid):
    """The program file a process runs; '' when the kernel does not tell (a non-dumpable process); None when the
    process has released its memory on the way out (exiting: it never runs again, and is then counted as a
    zombie). A program replaced on disk (a package update while it runs) keeps its original path."""
    try:
        link = os.readlink('/proc/%d/exe' % pid)
    except FileNotFoundError:
        return None
    except OSError:
        return ''
    return link[:-len(' (deleted)')] if link.endswith(' (deleted)') else link


def process(pid):
    """One process's row (as ``snapshot`` gives it) when it is live and the current user's real UID owns it; raises
    ``LookupError`` when /proc is not this process's PID namespace."""
    if not same_namespace():
        raise LookupError('Process inspection unavailable')
    try:
        status = _read(pid, 'status', 65536)
        uid = None
        for line in status.split(b'\n'):
            if line.startswith(b'Uid:'):
                uid = int(line.split()[1])
                break
        if uid != os.getuid():
            return None
        raw = _read(pid, 'stat', 65536)
        fields = raw[raw.rindex(b')') + 2:].split()
        state, parent, group, start = fields[0], int(fields[1]), int(fields[2]), int(fields[19])
    except (OSError, ValueError, IndexError):
        return None
    if state in (b'X', b'x'):
        return None
    program = _program(pid)
    if program is None:   # Exiting, or gone since its stat was read (the next read says which; neither runs again).
        return dict(pid=pid, parent=parent, group=group, start=str(start), zombie=True, program='')
    return dict(pid=pid, parent=parent, group=group, start=str(start), zombie=state == b'Z', program=program)


def snapshot(deadline):
    """Every live process of this user, by PID; raises ``LookupError`` codes the caller maps (see ownership)."""
    if time.monotonic() >= deadline:
        raise LookupError('Process inspection deadline')
    if not same_namespace():
        raise LookupError('Process inspection unavailable')
    try:
        names = [name for name in os.listdir('/proc') if name.isdigit()]
    except OSError:
        raise LookupError('Process inspection denied') from None
    rows = {}
    for name in names:   # Every process is read once; only this user's count toward the limit (review r1, F8).
        row = process(int(name))
        if row is not None:
            rows[row['pid']] = row
            if len(rows) > MAX_PROCESSES:
                raise LookupError('Process inspection limit')
        if time.monotonic() >= deadline:
            raise LookupError('Process inspection timeout')
    return rows


def arguments(pid):
    """The process's exact argument list, or None when it is gone or unreadable."""
    try:
        raw = _read(pid, 'cmdline')
    except (OSError, ValueError):
        return None
    if not raw:
        return None
    return [item.decode('utf-8', 'surrogateescape') for item in raw.rstrip(b'\0').split(b'\0')]


def _pidfd_open(pid):
    """``os.pidfd_open`` through the system call itself: Blender's bundled Python is built on an older system whose
    headers lacked it (measured: the 5.3 build has ``signal.pidfd_send_signal`` but no ``os.pidfd_open``). ENOSYS
    where the kernel has none."""
    import ctypes
    import errno
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    fd = libc.syscall(ctypes.c_long(434), ctypes.c_int(pid), ctypes.c_uint(0))   # SYS_pidfd_open (all arches).
    if fd < 0:
        code = ctypes.get_errno()
        if code == errno.ESRCH:
            raise ProcessLookupError(code, 'no such process')
        raise OSError(code or errno.ENOSYS, 'pidfd_open')
    return fd


def signal_exact(pid, start, sig, *, own_child=False):
    """Signal ``pid`` only while it is still the process that started at ``start``, through a pidfd opened before the
    check (the check and the signal then name the same process: no PID-reuse window). Without a pidfd (a kernel
    before 5.3, such as Rocky 8's, or an open that fails, such as under descriptor pressure) nothing is signaled and
    ``PermissionError`` refuses, so the drain keeps the cleanup owner (review MUST 2), except for ``own_child``: Angelo's
    own unreaped child, whose PID the kernel cannot give to another process before Angelo reaps it, is signaled by
    PID after the same check, its parent confirmed as this process. False when it is already gone."""
    import errno
    import signal as signals
    if not same_namespace():
        raise PermissionError('namespace')
    opener, sender = getattr(os, 'pidfd_open', None) or _pidfd_open, getattr(signals, 'pidfd_send_signal', None)
    descriptor = None
    if opener is not None and sender is not None:
        try:
            descriptor = opener(pid)
        except ProcessLookupError:
            return False
        except OSError as error:
            if not own_child or error.errno not in (errno.ENOSYS, errno.EINVAL):
                raise PermissionError('no exact handle') from None
    elif not own_child:
        raise PermissionError('no exact handle')
    try:
        current = process(pid)
        if current is None or current['zombie']:
            return False
        if current['start'] != start or (descriptor is None and current['parent'] != os.getpid()):
            raise PermissionError('reused')
        try:
            if descriptor is not None:
                sender(descriptor, sig)
            else:
                os.kill(pid, sig)   # own_child only: unreaped, so this PID is still that process.
        except ProcessLookupError:
            return False
        return True
    finally:
        if descriptor is not None:
            os.close(descriptor)


def open_exact(pid, row):
    """A pidfd for ``pid`` while it is still the process ``row`` describes (parent, group, start, program, read again
    with the descriptor held), or None: no pidfd here, it is gone, or it changed. A helper's signal authority is this
    descriptor, opened as part of its proof (review d7e47a601cb MUST 2): a later reuse of its PID can't redirect it."""
    import errno
    import signal as signals
    if not same_namespace() or getattr(signals, 'pidfd_send_signal', None) is None:
        return None   # No way to signal through it: the helper stays only waited for.
    opener = getattr(os, 'pidfd_open', None) or _pidfd_open
    try:
        descriptor = opener(pid)
    except OSError as error:
        if error.errno not in (errno.ESRCH, errno.ENOSYS, errno.EINVAL, errno.EMFILE, errno.ENFILE, errno.EPERM):
            raise
        return None
    try:
        current = process(pid)
        keys = ('pid', 'parent', 'group', 'start', 'program')
        exact = current is not None and not current['zombie'] and all(current[key] == row[key] for key in keys)
    except BaseException:
        os.close(descriptor)   # Not handed over yet: a failed recheck leaves nothing open.
        raise
    if exact:
        try:
            signals.pidfd_send_signal(descriptor, 0)   # The kernel lets this process signal it (no ptrace or LSM denial).
        except OSError:
            exact = False
    if not exact:
        os.close(descriptor)
        return None
    return descriptor


def exited(descriptor):
    """Whether the process of a pidfd has exited (the pidfd turns readable then, before it is reaped)."""
    import select
    poller = select.poll()
    poller.register(descriptor, select.POLLIN)
    return bool(poller.poll(0))


def send(descriptor, sig):
    """The signal through a descriptor from ``open_exact``; False when its process is already gone."""
    import signal as signals
    sender = getattr(signals, 'pidfd_send_signal', None)
    if sender is None:
        raise PermissionError('no exact handle')
    try:
        sender(descriptor, sig)
    except ProcessLookupError:
        return False
    return True
