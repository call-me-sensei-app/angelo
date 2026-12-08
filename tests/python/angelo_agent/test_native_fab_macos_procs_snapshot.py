# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""macOS process snapshot: this user's processes by EFFECTIVE user, so a setuid process the person started (Terminal's
``login``, one per window) is not listed, and a listed process of another real user (``loginwindow``) is not a
candidate. 2.2.0 QA 12-01: listed by real user, Terminal's login was refused by the kernel (EPERM) and refused every Fab
profile check, so with Terminal open every Fab connect on macOS failed. A listed process the kernel refuses still
refuses the snapshot (a policy can deny a same-user browser helper too: review 794fd07f7f8 MUST). Stand-in kernel and
stand-in user ids (Windows has no os.getuid / os.geteuid), so it runs on every host CI platform."""
import suite_isolation  # noqa: F401
import ctypes
import errno
import os
from pathlib import Path
import posixpath
import struct
import sys
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402,F401
from angelo_agent import fab_browser_macos_procs as procs  # noqa: E402


EFFECTIVE_UID, REAL_UID = 501, 502   # distinct, so listing by the wrong one is caught


def users(effective=EFFECTIVE_UID, real=REAL_UID):
    """This user's ids on any host: Windows has no os.getuid / os.geteuid."""
    return patch.object(os, 'geteuid', create=True, return_value=effective), \
        patch.object(os, 'getuid', create=True, return_value=real)


def bsd_record(pid, real_uid, start=1000):
    """A full struct proc_bsdinfo as the kernel returns it (offsets as fab_browser_macos_procs reads them)."""
    raw = bytearray(procs.BSDINFO_SIZE)
    struct.pack_into('I', raw, 4, 2)                 # pbi_status: running
    struct.pack_into('2I', raw, 12, pid, 1)          # pbi_pid, pbi_ppid
    struct.pack_into('I', raw, 28, real_uid)         # pbi_ruid
    struct.pack_into('I', raw, 100, pid)             # pbi_pgid
    struct.pack_into('2Q', raw, 120, start, 0)       # pbi_start_tvsec, pbi_start_tvusec
    return bytes(raw)


class Kernel:
    """proc_listpids answering ``listed``; proc_pidinfo returning ``records[pid]`` or failing with ``failures[pid]``."""
    def __init__(self, listed, failures=None, records=None):
        self.listed, self.failures, self.records, self.asked = listed, failures or {}, records or {}, []

    def proc_listpids(self, selector, uid, buffer, size):
        self.asked.append((selector, uid.value))
        slot = ctypes.sizeof(ctypes.c_int)
        if buffer is None:
            return len(self.listed) * slot
        for index, pid in enumerate(self.listed):
            buffer[index] = pid
        return len(self.listed) * slot

    def proc_pidinfo(self, pid, flavor, arg, buffer, size):
        if pid in self.records:
            ctypes.memmove(buffer, self.records[pid], procs.BSDINFO_SIZE)
            return procs.BSDINFO_SIZE
        ctypes.set_errno(self.failures.get(pid, 0))
        return 0

    def proc_pidpath(self, pid, buffer, size):
        path = b'/Applications/Example.app/Contents/MacOS/Example'
        ctypes.memmove(buffer, path + b'\0', len(path) + 1)
        return len(path)


class SnapshotTests(unittest.TestCase):
    def test_processes_are_listed_by_the_effective_user(self):
        kernel = Kernel([11, 12])
        effective, real = users()
        with patch.object(procs, '_libproc', return_value=kernel), effective, real:
            self.assertEqual(procs.pids(), [11, 12])
        self.assertEqual(set(kernel.asked), {(procs.PROC_UID_ONLY, EFFECTIVE_UID)})
        self.assertEqual(procs.PROC_UID_ONLY, 4)   # sys/proc_info.h: by effective user (5 is by real user).

    def test_a_listed_process_the_kernel_refuses_still_refuses_the_snapshot(self):
        """EPERM or any other failure on a listed process refuses; one that ended (ESRCH) is simply gone."""
        for code in (errno.EPERM, errno.EIO):
            with self.subTest(errno=errno.errorcode[code]):
                kernel = Kernel([7, 8], {7: errno.ESRCH, 8: code})
                effective, real = users()
                with patch.object(procs, '_libproc', return_value=kernel), effective, real, \
                        self.assertRaises(LookupError):
                    procs.snapshot(time.monotonic() + 5, time.monotonic)
        kernel = Kernel([7], {7: errno.ESRCH})
        effective, real = users()
        with patch.object(procs, '_libproc', return_value=kernel), effective, real:
            self.assertEqual(procs.snapshot(time.monotonic() + 5, time.monotonic), {})

    def test_a_readable_process_of_another_real_user_is_not_a_candidate(self):
        """loginwindow: effective user the person, real user root. Its full kernel record goes through the real
        process() and snapshot(): skipped in the snapshot, refused by a targeted read."""
        kernel = Kernel([400, 401], records={400: bsd_record(400, REAL_UID), 401: bsd_record(401, 0)})
        effective, real = users()
        # A macOS program path is absolute only by POSIX rules (Windows' ntpath reads a drive-less one as relative).
        with patch.object(procs, '_libproc', return_value=kernel), effective, real, \
                patch.object(os.path, 'isabs', posixpath.isabs):
            rows = procs.snapshot(time.monotonic() + 5, time.monotonic)
            self.assertEqual(sorted(rows), [400])
            self.assertEqual(rows[400]['program'], '/Applications/Example.app/Contents/MacOS/Example')
            with self.assertRaises(procs.OtherRealUser):
                procs.process(401)

    def test_a_targeted_read_of_one_process_still_refuses_eperm(self):
        effective, real = users()
        with patch.object(procs, '_libproc', return_value=Kernel([], {7: errno.EPERM})), effective, real, \
                self.assertRaises(LookupError) as refused:
            procs.process(7)
        self.assertNotIsInstance(refused.exception, procs.OtherRealUser)


if __name__ == '__main__':
    unittest.main()
