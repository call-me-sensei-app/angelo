# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A test that puts a file's stamp back gets it back exactly, or an error, on every host.

Change-witness tests rewrite a file and restore its old stamp, to prove a check reads content and not only the stamp.
Blender's bundled CPython on macOS sets times at microsecond precision, so a restore through ``os.utime`` alone landed
up to 999 ns off there and the "same stamp" premise was false on that host only (found on the 2.2.0 candidate for a
path restore; 2.3.0 backlog). ``file_times.set_times`` (a descriptor) and ``file_times.set_path_times`` (a path)
restore exactly or raise. A stand-in ``os.utime`` that truncates to microseconds plays that build here on any POSIX
host, and a source scan keeps the restore shapes ``bare_restores`` names on the two helpers. No Blender needed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import errno
import os
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

import file_times
from host_test_policy import environment_skip

HERE = Path(__file__).resolve().parent
# Ordinary dates with sub-microsecond digits a nanosecond (or NTFS 100 ns) volume holds.
STAMP_NS = 1_700_000_000_123_456_700   # 2023-11-14
OTHER_NS = 1_600_000_000_987_654_300   # 2020-09-13, held out
POSIX_ONLY = environment_skip("exercises the POSIX futimens fallback; a Windows descriptor goes through SetFileTime")
STAMP_FIELDS = ("st_atime_ns", "st_mtime_ns")


def _microseconds(ns):
    return tuple(value - value % 1000 for value in ns)


def _utime_in_microseconds(stack):
    """``os.utime`` as a build that sets times through ``utimes``/``futimes`` does it, still taking a descriptor."""
    real_utime = os.utime

    def utime(target, *args, ns=None, **kwargs):
        return real_utime(target, *args, ns=_microseconds(ns), **kwargs)
    stack.enter_context(mock.patch.object(file_times.os, "utime", utime))
    stack.enter_context(mock.patch.object(file_times.os, "supports_fd", os.supports_fd | {utime}))


COARSE = "the temporary folder's volume keeps no sub-microsecond file times"
NO_FUTIMENS = "the temporary folder's volume does not set file times through futimens"


def _precision_gap(path):
    """Why the volume under ``path`` cannot hold a sub-microsecond stamp (an environment), or None when it does; asked
    without the helpers under test. A failed call for any other reason is an error, with its errno."""
    if os.name == "nt":
        os.utime(path, ns=(STAMP_NS, STAMP_NS))   # Windows' os.utime is SetFileTime at 100 ns.
        return None if os.stat(path).st_mtime_ns == STAMP_NS else COARSE
    import ctypes

    class Timespec(ctypes.Structure):
        _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]
    times = (Timespec * 2)(*(Timespec(*divmod(STAMP_NS, 10 ** 9)),) * 2)
    fd = os.open(path, os.O_RDONLY)
    try:
        if ctypes.CDLL(None, use_errno=True).futimens(fd, times) != 0:
            error = ctypes.get_errno()
            if error in {errno.ENOTSUP, errno.EOPNOTSUPP}:   # The volume itself: no way to set a stamp here.
                return NO_FUTIMENS
            raise OSError(error, os.strerror(error), path)   # Anything else is an error, not a volume.
        return None if os.fstat(fd).st_mtime_ns == STAMP_NS else COARSE   # Set, read back coarser: its precision.
    finally:
        os.close(fd)


class SetTimesExact(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(prefix="angelo-file-times-")
        os.write(handle, b"old bytes")
        os.close(handle)
        self.addCleanup(os.unlink, self.path)

    def needs_sub_microseconds(self):
        gap = _precision_gap(self.path)
        if gap is not None:
            self.skipTest(environment_skip(gap))

    def open(self, flags=os.O_RDWR):
        fd = os.open(self.path, flags | getattr(os, "O_BINARY", 0))
        self.addCleanup(os.close, fd)
        return fd

    def test_a_sub_microsecond_stamp_comes_back_exactly(self):
        self.needs_sub_microseconds()
        fd = self.open()
        for stamp in (STAMP_NS, OTHER_NS):
            with self.subTest(route="descriptor", stamp=stamp):
                file_times.set_times(fd, ns=(stamp, stamp))
                self.assertEqual(os.fstat(fd).st_mtime_ns, stamp)
            with self.subTest(route="path", stamp=stamp):
                file_times.set_path_times(self.path, ns=(stamp, stamp + 100))
                self.assertEqual(os.stat(self.path).st_mtime_ns, stamp + 100)

    @unittest.skipIf(os.name == "nt", environment_skip("SetFileTime needs a handle with write-attribute access"))
    def test_a_read_only_descriptor_of_the_owner_is_enough(self):
        self.needs_sub_microseconds()
        fd = self.open(os.O_RDONLY)
        file_times.set_times(fd, ns=(STAMP_NS, STAMP_NS + 100))
        self.assertEqual(os.fstat(fd).st_mtime_ns, STAMP_NS + 100)

    @unittest.skipIf(os.name == "nt", POSIX_ONLY)
    def test_a_python_that_sets_microseconds_still_lands_exactly(self):
        self.needs_sub_microseconds()
        fd = self.open()
        folder = tempfile.mkdtemp(prefix="angelo-file-times-")
        self.addCleanup(os.rmdir, folder)
        with contextlib.ExitStack() as stack:
            _utime_in_microseconds(stack)
            file_times.set_times(fd, ns=(STAMP_NS, STAMP_NS))
            self.assertEqual(os.fstat(fd).st_mtime_ns, STAMP_NS)
            file_times.set_path_times(self.path, ns=(OTHER_NS, OTHER_NS))
            file_times.set_path_times(folder, ns=(STAMP_NS, STAMP_NS))   # A folder: its listing's stamp.
        self.assertEqual(os.stat(self.path).st_mtime_ns, OTHER_NS)
        self.assertEqual(os.stat(folder).st_mtime_ns, STAMP_NS)

    @unittest.skipIf(os.name == "nt", POSIX_ONLY)
    def test_a_stamp_no_route_can_set_is_an_error_not_a_different_stamp(self):
        fd = self.open()

        def futimens_falls_short(target, atime_ns, mtime_ns):
            pass   # Whatever the volume did with utime's value stays.

        for route, wanted in (("descriptor", STAMP_NS + 100), ("path", STAMP_NS + 200)):
            with self.subTest(route), contextlib.ExitStack() as stack:
                _utime_in_microseconds(stack)
                stack.enter_context(mock.patch.object(file_times, "_futimens", futimens_falls_short, create=True))
                with self.assertRaises(OSError) as raised:
                    if route == "descriptor":
                        file_times.set_times(fd, ns=(STAMP_NS, wanted))
                    else:
                        file_times.set_path_times(self.path, ns=(STAMP_NS, wanted))
                self.assertIn("was set to %d ns" % wanted, str(raised.exception))


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PrecisionProbe(unittest.TestCase):
    """The probe tells a volume that cannot hold the stamp (a skip) from a call that failed (an error)."""

    def failing(self, error):
        import ctypes

        class Library:
            def futimens(self, _fd, _times):
                return -1
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(ctypes, "CDLL", lambda *_args, **_kwargs: Library()))
        stack.enter_context(mock.patch.object(ctypes, "get_errno", lambda: error))
        return stack

    def test_a_volume_without_futimens_is_an_environment(self):
        with tempfile.NamedTemporaryFile(prefix="angelo-file-times-") as handle:
            for error in {errno.ENOTSUP, errno.EOPNOTSUPP}:
                with self.subTest(error=errno.errorcode[error]), self.failing(error):
                    self.assertEqual(_precision_gap(handle.name), NO_FUTIMENS)

    def test_any_other_failed_call_is_an_error_with_its_errno(self):
        with tempfile.NamedTemporaryFile(prefix="angelo-file-times-") as handle:
            for error in (errno.EPERM, errno.EBADF):
                with self.subTest(error=errno.errorcode[error]), self.failing(error):
                    with self.assertRaises(OSError) as raised:
                        _precision_gap(handle.name)
                    self.assertEqual(raised.exception.errno, error)


def bare_restores(text):
    """``(line, call)`` for each ``utime`` that puts back a modification time read from a file. Its times are a pair
    ``(a, m)``, a repeated one ``(m,) * 2``, or a name bound to either; ``m`` is a ``st_atime_ns``/``st_mtime_ns`` read
    itself, or a name whose every binding in the function is one (no arithmetic, no ``+=``). A new time made from a
    read one is not a restore. Not followed: stamps kept in other records (indexes, attributes, returned tuples)."""
    found = []
    for function in [node for node in ast.walk(ast.parse(text))
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        bound = {}
        for node in ast.walk(function):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        bound.setdefault(target.id, []).append(node.value)
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and isinstance(node.target, ast.Name):
                bound.setdefault(node.target.id, []).append(None if isinstance(node, ast.AugAssign) else node.value)

        def only(name):
            values = bound.get(name, [])
            return values[0] if len(values) == 1 else None

        def is_read(node):
            if isinstance(node, ast.Name):
                values = bound.get(node.id, [])
                return bool(values) and all(isinstance(v, ast.Attribute) and v.attr in STAMP_FIELDS for v in values)
            return isinstance(node, ast.Attribute) and node.attr in STAMP_FIELDS

        def modified(node, depth=0):
            if isinstance(node, ast.Name) and depth < 3:
                return modified(only(node.id), depth + 1)
            if isinstance(node, ast.Tuple) and len(node.elts) == 2:
                return node.elts[1]
            if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult) and isinstance(node.left, ast.Tuple)
                    and len(node.left.elts) == 1):
                return node.left.elts[0]
            return None

        for call in [node for node in ast.walk(function) if isinstance(node, ast.Call)]:
            if not (isinstance(call.func, ast.Attribute) and call.func.attr == "utime"):
                continue
            times = [keyword.value for keyword in call.keywords if keyword.arg in ("ns", "times")] + call.args[1:2]
            if any(is_read(modified(value)) for value in times):
                found.append((call.lineno, ast.unparse(call)))
    return sorted(set(found))


class RestoresGoThroughTheHelpers(unittest.TestCase):
    def test_the_scan_finds_each_shape_of_bare_restore(self):
        source = '''
import os
def a(path, fd, before, self):
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    stamp = os.stat(path).st_mtime_ns
    os.utime(path, ns=(stamp, stamp))
    self.os.utime(fd, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.utime(path, (stamp, stamp))
def fine(path, before):
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 10 ** 9))   # A new stamp, not a restore.
    os.utime(path, ns=(0, before.st_mtime_ns - 1))
    os.utime(path, ns=(1_700_000_000_000_000_000,) * 2)
    stamp = os.stat(path).st_mtime_ns // 1000 * 1000
    os.utime(path, ns=(stamp, stamp))
def b(path, before):
    times = (before.st_atime_ns, before.st_mtime_ns)
    os.utime(path, ns=times)
    stamp = before.st_mtime_ns
    os.utime(path, ns=(stamp,) * 2)
def later(path, before):
    stamp = before.st_mtime_ns
    stamp += 10 ** 9
    os.utime(path, ns=(stamp, stamp))
'''
        self.assertEqual([line for line, _ in bare_restores(source)], [4, 6, 7, 8, 17, 19])

    def test_no_test_puts_a_read_stamp_back_with_a_bare_utime(self):
        offenders = {}
        for path in sorted(HERE.rglob("*.py")):   # Helper folders too (journal_review's disk-image checks).
            text = path.read_text(encoding="utf-8")
            if path.name != "file_times.py" and "utime" in text:   # Parse only what can call it (~2,000 files).
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)   # Another file's escapes are not this test's.
                    found = bare_restores(text)
                if found:
                    offenders[path.relative_to(HERE).as_posix()] = found
        self.assertEqual(offenders, {}, "put a stamp read from a file back with file_times.set_times (a descriptor) "
                                        "or file_times.set_path_times (a path): exact on every host, or an error")

    def test_there_is_one_exact_helper_per_route(self):
        self.assertFalse(hasattr(file_times, "set_times_exact"))
        users = [path.name for path in sorted(HERE.glob("*.py"))
                 if path.name != Path(__file__).name and "set_times_exact" in path.read_text(encoding="utf-8")]
        self.assertEqual(users, [])


if __name__ == "__main__":
    unittest.main()
