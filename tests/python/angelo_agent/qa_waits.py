# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fixture waits that honour the native runner's ``--timeout-scale``.

``run_native_suites.py`` exports its scale as ``ANGELO_QA_TIMEOUT_SCALE``; a
fixture started by hand gets 1. Each wait keeps the fixture's own base budget
and multiplies it by that scale, so a loaded machine can be given more time
without editing a fixture. Standard library only: it runs in the app and on
the host.
"""

import math
import os
import sys
import time

SCALE_ENV = "ANGELO_QA_TIMEOUT_SCALE"


def timeout_scale(environ=None):
    """The runner's scale, or 1 outside the runner; anything but a positive number is an error."""
    raw = (os.environ if environ is None else environ).get(SCALE_ENV, "1")
    try:
        scale = float(raw)
    except ValueError:
        scale = math.nan
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("%s must be a positive number, not %r" % (SCALE_ENV, raw))
    return scale


class IdleWait:
    """A bounded wait for native jobs to go idle: ``base_seconds`` x the scale, per wait.

    ``ready(probe)`` is True once ``probe()`` reports idle (which rearms the
    budget for the next wait), False while still inside the budget, and raises
    once the budget is spent. Observe in the same tick that saw idle: a job can
    start whenever control returns to the event loop.
    """

    def __init__(self, base_seconds, environ=None, clock=time.monotonic):
        self.base = base_seconds
        self.scale = timeout_scale(environ)
        self.budget = base_seconds * self.scale
        self._clock = clock
        self._since = None

    def ready(self, probe):
        if probe():
            self._since = None
            return True
        now = self._clock()
        if self._since is None:
            self._since = now
        if now - self._since > self.budget:
            raise RuntimeError("Native jobs stayed busy for more than %.1f s (%g s base x timeout scale %g)"
                               % (self.budget, self.base, self.scale))
        return False


FACTOR_ENV = "ANGELO_QA_MACHINE_FACTOR"


def machine_factor(environ=None):
    """The runner's measured machine factor (qa_machine.py), or 1 outside the runner; never below 1."""
    raw = (os.environ if environ is None else environ).get(FACTOR_ENV, "1")
    try:
        factor = float(raw)
    except ValueError:
        factor = math.nan
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("%s must be a positive number, not %r" % (FACTOR_ENV, raw))
    return max(1.0, factor)


def machine_limit(seconds, environ=None):
    """An absolute timing limit calibrated on the reference Mac, scaled to this machine.

    The factor is the reference workload's time here over its time on the reference Mac (qa_machine.py),
    measured by run_native_suites.py in the same app binary before the suites start; a faster machine keeps
    the calibrated limit. Use it for every absolute timing check, so a slower machine is judged against
    what it can do and a regression on it still fails.
    """
    return seconds * machine_factor(environ)


# CLOCK_THREAD_CPUTIME_ID in each platform's <time.h> (Python exposes it only where it was built with clock_gettime).
_THREAD_CLOCK_IDS = {"darwin": 16, "linux": 3}


def thread_cpu_clock(platform=None):
    """A callable returning the calling thread's own CPU time in seconds (None from a read that fails), or None where
    no thread clock can be read here.

    ``time.thread_time`` where this Python has it; otherwise the C library's ``clock_gettime`` with the platform's
    thread CPU clock (Blender's macOS Python is built without ``clock_gettime``, so it has no ``time.thread_time``).
    A perf check records it beside wall time: CPU time near the wall time means the thread was running; far below
    means it was descheduled or waiting (on the GPU, a lock, the disk). It never judges a check by itself, so nothing
    here raises: an unavailable clock is None, a failed read is None.
    """
    reader = getattr(time, "thread_time", None) or _c_thread_clock(platform or sys.platform)
    if reader is None:
        return None
    read = guarded(reader)
    return read if read() is not None else None


def guarded(reader):
    """``reader`` with any failure of a read returned as None (a CPU time is recorded, never relied on)."""
    def read():
        try:
            return reader()
        except Exception:   # Any failure of a clock read: the reading is missing, the check goes on.
            return None
    return read


def _c_thread_clock(platform):
    """The C library's ``clock_gettime(CLOCK_THREAD_CPUTIME_ID)`` as a callable, or None where it cannot be set up."""
    clock_id = _THREAD_CLOCK_IDS.get(platform)
    if clock_id is None:
        return None
    try:
        import ctypes
        import ctypes.util

        class Timespec(ctypes.Structure):
            _fields_ = [("seconds", ctypes.c_long), ("nanoseconds", ctypes.c_long)]
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        gettime = libc.clock_gettime
        gettime.argtypes, gettime.restype = (ctypes.c_int, ctypes.POINTER(Timespec)), ctypes.c_int
    except Exception:   # Any setup failure (an import, a library, a symbol, ctypes' own size check: SystemError).
        return None

    def read():
        spec = Timespec()
        if gettime(clock_id, ctypes.byref(spec)) != 0:
            raise OSError(ctypes.get_errno(), "clock_gettime(CLOCK_THREAD_CPUTIME_ID)")
        return spec.seconds + spec.nanoseconds / 1e9
    return read
