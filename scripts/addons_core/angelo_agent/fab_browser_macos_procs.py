# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS process facts from the kernel (libproc), never from text a process controls.

``ps -o comm=`` is the process's argv[0] and ``lstart`` a local, one-second time: a process names itself anything
(``exec -a``), and two processes started within the same second compare equal. Fab's ownership proof judged "a
program of Chrome's bundle" and "started no earlier" from them (break-it review, part 2: MUST-1, SHOULD-1, NIT-3).
Here the program is ``proc_pidpath`` (the kernel's path of the executable the process runs) and the start
``PROC_PIDTBSDINFO``'s ``pbi_start_tvsec``/``pbi_start_tvusec`` (UTC, microseconds), with the parent, process group
and real user from the same record. A reported zombie cannot write and needs no executable lookup.
"""
import ctypes
import errno
import os
import struct

LIBPROC = '/usr/lib/libproc.dylib'
PROC_PIDTBSDINFO, BSDINFO_SIZE = 3, 136   # sizeof(struct proc_bsdinfo)
PROC_UID_ONLY = 4                            # sys/proc_info.h: by effective user
SZOMB = 5                                    # sys/proc.h
PATH_MAX_BYTES = 4096                       # PROC_PIDPATHINFO_MAXSIZE
MAX_PROCESSES = 8192
_lib = None


def _libproc():
    global _lib
    if _lib is None:
        try:
            _lib = ctypes.CDLL(LIBPROC, use_errno=True)
        except OSError:
            raise LookupError('Process inspection unavailable') from None
    return _lib


class OtherRealUser(LookupError):
    """Running as this user but started by another (``loginwindow``: real user root, effective user the person)."""


def _bsdinfo(lib, pid):
    """Kernel facts, None on ESRCH, or a refusal if the kernel did not establish either."""
    buffer = ctypes.create_string_buffer(BSDINFO_SIZE)
    ctypes.set_errno(0)
    if lib.proc_pidinfo(pid, PROC_PIDTBSDINFO, ctypes.c_uint64(0), buffer, BSDINFO_SIZE) != BSDINFO_SIZE:
        if ctypes.get_errno() == errno.ESRCH:
            return None
        raise LookupError('Browser helper inspection unknown')
    raw = buffer.raw
    status = struct.unpack_from('I', raw, 4)[0]           # pbi_status
    found, parent = struct.unpack_from('2I', raw, 12)     # pbi_pid, pbi_ppid
    real_uid = struct.unpack_from('I', raw, 28)[0]        # pbi_ruid
    group = struct.unpack_from('I', raw, 100)[0]          # pbi_pgid
    seconds, micros = struct.unpack_from('2Q', raw, 120)  # pbi_start_tvsec, pbi_start_tvusec
    if found != pid or not status or not seconds or micros >= 1000000:
        raise LookupError('Browser identity changed during inspection')
    return parent, group, real_uid, seconds * 1000000 + micros, status == SZOMB


def _program(lib, pid):
    buffer = ctypes.create_string_buffer(PATH_MAX_BYTES)
    size = lib.proc_pidpath(pid, buffer, PATH_MAX_BYTES)
    if 0 < size < PATH_MAX_BYTES:
        program = os.fsdecode(buffer.value)
        if os.path.isabs(program):
            return program


def process(pid, *, allow_unknown_program=False):
    """Return an observed row (including zombies), None on exit, or raise on uncertainty."""
    lib = _libproc()
    facts = _bsdinfo(lib, pid)
    if facts is None:
        return None
    if facts[2] != os.getuid():
        raise OtherRealUser('Browser identity changed during inspection')
    program = None
    if not facts[4]:
        program = _program(lib, pid)
        fresh = _bsdinfo(lib, pid)
        if fresh is None:
            return None
        if fresh[2:4] != facts[2:4]:
            raise LookupError('Browser identity changed during inspection')
        facts = fresh
    parent, group, _uid, start, zombie = facts
    if not zombie and program is None and not allow_unknown_program:
        raise LookupError('Browser helper inspection unknown')
    return dict(pid=pid, parent=parent, group=group, start=str(start), zombie=zombie,
                program='' if zombie else program)


def pids():
    """This user's processes by EFFECTIVE user (PROC_UID_ONLY): the person's private browser and its helpers run as the
    person. Listed by real user, a setuid process the person started (Terminal's login, one per window; sudo; su)
    came in too, and the kernel refuses its facts (EPERM), which refused every Fab profile check: with Terminal open
    every Fab connect on macOS failed (2.2.0, QA 12-01; 2.1.0 listed through ps). Any listed process the kernel
    refuses still refuses the snapshot: a policy can deny a same-user helper too (review 794fd07f7f8 MUST)."""
    lib = _libproc()
    uid = ctypes.c_uint32(os.geteuid())
    slot = ctypes.sizeof(ctypes.c_int)
    for _ in range(4):
        wanted = lib.proc_listpids(PROC_UID_ONLY, uid, None, 0)
        if wanted <= 0:
            raise LookupError('Process inspection denied')
        array = (ctypes.c_int * min(MAX_PROCESSES + 1, wanted // slot + 256))()
        used = lib.proc_listpids(PROC_UID_ONLY, uid, array, ctypes.sizeof(array))
        if used <= 0 or used % slot:
            raise LookupError('Process inspection denied')
        if used < ctypes.sizeof(array):
            return [pid for pid in array[:used // slot] if pid > 0]
    raise LookupError('Process inspection limit')


def snapshot(deadline, clock):
    """Return stable kernel facts even when the executable of a live process is unknown."""
    rows = {}
    for pid in pids():
        if clock() >= deadline:
            raise LookupError('Process inspection timeout')
        try:
            row = process(pid, allow_unknown_program=True)
        except OtherRealUser:
            # Listed by effective user but its kernel facts, read in full, name another real user (loginwindow on
            # every Mac): the person's private browser and its helpers run as the person in both, so it is never a
            # candidate. A targeted read of one process still refuses it (process()).
            continue
        if row is not None:
            rows[pid] = row
            if len(rows) > MAX_PROCESSES:
                raise LookupError('Process inspection limit')
    return rows
