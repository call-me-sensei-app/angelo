# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-process benchmark counters: retired instructions, cycles, CPU and wall time.

Standard library only, so the same module runs in host Python and in Angelo's
bundled Python. Benchmarks import it from this directory.

Retired instructions count the work the process did rather than wall/CPU time,
which vary with cache contention, frequency scaling and P/E-core placement.
Counts still vary slightly (thread-pool spin-waiting, page faults, lazy caches,
hash randomisation, GC); measure spread (``stability``) and compare only on the
same CPU architecture and binary build.

macOS: ``proc_pid_rusage(getpid(), RUSAGE_INFO_V4)`` from libproc reads
``ri_instructions`` and ``ri_cycles`` from ``<sys/resource.h>`` (macOS 10.14+).
CPU time uses ``time.process_time_ns``. Linux uses ``perf_event_open(2)``
hardware counters when permitted. Other platforms report ``None``, never zero.

``read_thread_counts`` reads the calling thread via ``thread_selfcounts(THSC_CPI)``
on macOS (or per-thread ``perf_event_open`` on Linux) so work clocks do not count
other threads (see ``benchmark_fixtures``).

Sample validity (rule set 2026-10-21): ``measure`` records ``ri_pageins`` and
system compressor swap-ins/swap-outs (``host_statistics64``, outside the counted
window). Any non-zero or unknown value rejects the sample (``rejection``);
``summarize`` describes counted metrics over valid samples only while wall and
CPU time keep every sample. ``wait_for_quiet`` waits until 1-min load < 2.0.

Usage::

    python3 tests/python/angelo_agent/perf_counters.py --repeats 15
"""

import argparse
import atexit
import ctypes
import errno
import json
import math
import os
import platform
import statistics
import struct
import sys
import threading
import time

RUSAGE_INFO_V4 = 4
LIBPROC_PATH = "/usr/lib/libproc.dylib"
# struct rusage_info_v4 after its leading uint8_t ri_uuid[16], in header order.
RUSAGE_V4_FIELDS = (
    "ri_user_time", "ri_system_time", "ri_pkg_idle_wkups", "ri_interrupt_wkups", "ri_pageins",
    "ri_wired_size", "ri_resident_size", "ri_phys_footprint", "ri_proc_start_abstime",
    "ri_proc_exit_abstime", "ri_child_user_time", "ri_child_system_time", "ri_child_pkg_idle_wkups",
    "ri_child_interrupt_wkups", "ri_child_pageins", "ri_child_elapsed_abstime", "ri_diskio_bytesread",
    "ri_diskio_byteswritten", "ri_cpu_time_qos_default", "ri_cpu_time_qos_maintenance",
    "ri_cpu_time_qos_background", "ri_cpu_time_qos_utility", "ri_cpu_time_qos_legacy",
    "ri_cpu_time_qos_user_initiated", "ri_cpu_time_qos_user_interactive", "ri_billed_system_time",
    "ri_serviced_system_time", "ri_logical_writes", "ri_lifetime_max_phys_footprint", "ri_instructions",
    "ri_cycles", "ri_billed_energy", "ri_serviced_energy", "ri_interval_max_phys_footprint",
    "ri_runnable_time",
)
METRICS = ("wall_ms", "cpu_ms", "instructions", "cycles", "disk_written_bytes")
COUNTED = ("instructions", "cycles")  # Described over valid samples only.
REJECT_ON = ("pageins", "swapins", "swapouts")
QUIET_LOAD = 2.0
# struct vm_statistics64 (<mach/vm_statistics.h>): natural_t is uint32_t, the rest uint64_t, in header order.
VM_STATISTICS64_FIELDS = (
    ("free_count", 4), ("active_count", 4), ("inactive_count", 4), ("wire_count", 4), ("zero_fill_count", 8),
    ("reactivations", 8), ("pageins", 8), ("pageouts", 8), ("faults", 8), ("cow_faults", 8), ("lookups", 8),
    ("hits", 8), ("purges", 8), ("purgeable_count", 4), ("speculative_count", 4), ("decompressions", 8),
    ("compressions", 8), ("swapins", 8), ("swapouts", 8), ("compressor_page_count", 4), ("throttled_count", 4),
    ("external_page_count", 4), ("internal_page_count", 4), ("total_uncompressed_pages_in_compressor", 8),
    ("swapped_count", 8),
)
HOST_VM_INFO64 = 4
VM_RECORDED = ("swapins", "swapouts", "compressions", "decompressions", "pageouts")


class RusageInfoV4(ctypes.Structure):
    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in RUSAGE_V4_FIELDS]


class VmStatistics64(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32 if size == 4 else ctypes.c_uint64) for name, size in VM_STATISTICS64_FIELDS]


_libproc = None
_libproc_error = ""
_host_statistics = None

# Linux perf_event_open(2) hardware retired-instruction & CPU-cycle counters.
PERF_TYPE_HARDWARE = 0
PERF_COUNT_HW_CPU_CYCLES = 0
PERF_COUNT_HW_INSTRUCTIONS = 1
PERF_FLAG_FD_CLOEXEC = 8
_PERF_SYSCALL_BY_ARCH = {"x86_64": 298, "amd64": 298, "aarch64": 241, "arm64": 241}
_LINUX_PERF_ATTR_SIZE = 128
_linux_proc_fds = None   # (insn_fd, cyc_fd) or False
_linux_proc_error = ""
_linux_thread_fds = {}   # tid -> (insn_fd, cyc_fd) or False
_linux_thread_error = ""


def _linux_perf_syscall_nr(machine=None):
    return _PERF_SYSCALL_BY_ARCH.get((machine or platform.machine()).lower())


def _build_perf_event_attr(config, *, inherit=False):
    """Build a 128-byte ``struct perf_event_attr`` (type=HARDWARE, exclude_kernel=1, exclude_hv=1)."""
    buf = bytearray(_LINUX_PERF_ATTR_SIZE)
    flags = (1 << 5) | (1 << 6)  # exclude_kernel | exclude_hv
    if inherit:
        flags |= (1 << 1)        # inherit across child threads
    struct.pack_into("<IIQQQ", buf, 0, PERF_TYPE_HARDWARE, _LINUX_PERF_ATTR_SIZE, config, 0, 0)
    struct.pack_into("<Q", buf, 40, flags)
    return bytes(buf)


def _close_fd_list(fds):
    for fd in fds:
        try:
            os.close(fd)
        except OSError:
            pass


def _open_linux_perf_pair(*, inherit, syscall_fn=None, machine=None):
    """Open (instructions_fd, cycles_fd) via perf_event_open, or return (None, reason)."""
    nr = _linux_perf_syscall_nr(machine)
    if nr is None:
        return None, "perf_event_open syscall number unknown for architecture " + (machine or platform.machine())
    if syscall_fn is None:
        try:
            syscall_fn = ctypes.CDLL(None, use_errno=True).syscall
            syscall_fn.argtypes = [ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_ulong]
            syscall_fn.restype = ctypes.c_long
        except (OSError, AttributeError) as error:
            return None, "libc.syscall unavailable: " + str(error)
    fds = []
    for cfg in (PERF_COUNT_HW_INSTRUCTIONS, PERF_COUNT_HW_CPU_CYCLES):
        attr = _build_perf_event_attr(cfg, inherit=inherit)
        ctypes.set_errno(0)
        fd = int(syscall_fn(nr, attr, 0, -1, -1, PERF_FLAG_FD_CLOEXEC))
        if fd < 0:
            err = ctypes.get_errno() or errno.EACCES
            _close_fd_list(fds)
            return None, "perf_event_open refused (%s; check perf_event_paranoid/seccomp)" % errno.errorcode.get(err, err)
        fds.append(fd)
    return (fds[0], fds[1]), ""


def _close_linux_fds():
    global _linux_proc_fds
    if isinstance(_linux_proc_fds, tuple):
        _close_fd_list(_linux_proc_fds)
    _linux_proc_fds = None
    for pair in list(_linux_thread_fds.values()):
        if isinstance(pair, tuple):
            _close_fd_list(pair)
    _linux_thread_fds.clear()


atexit.register(_close_linux_fds)


def _read_linux_fd_pair(fds, reader=os.read):
    try:
        raw_i = reader(fds[0], 8)
        raw_c = reader(fds[1], 8)
        if len(raw_i) != 8 or len(raw_c) != 8:
            return None
        return struct.unpack("<Q", raw_i)[0], struct.unpack("<Q", raw_c)[0]
    except OSError:
        return None


def _read_linux_rusage():
    global _linux_proc_fds, _linux_proc_error
    if _linux_proc_fds is None and not _linux_proc_error:
        pair, err = _open_linux_perf_pair(inherit=True)
        if pair is None:
            _linux_proc_fds = False
            _linux_proc_error = err
        else:
            _linux_proc_fds = pair
    if not isinstance(_linux_proc_fds, tuple):
        return None
    counts = _read_linux_fd_pair(_linux_proc_fds)
    if counts is None:
        return None
    pageins = None
    try:
        import resource
        pageins = int(resource.getrusage(resource.RUSAGE_SELF).ru_majflt)
    except (ImportError, OSError, AttributeError):
        pass
    return {"instructions": int(counts[0]), "cycles": int(counts[1]),
            "disk_written_bytes": None, "disk_read_bytes": None, "pageins": pageins}


def _read_linux_thread_counts():
    global _linux_thread_error
    tid = threading.get_ident()
    pair = _linux_thread_fds.get(tid)
    if pair is None:
        opened, err = _open_linux_perf_pair(inherit=False)
        if opened is None:
            _linux_thread_fds[tid] = False
            _linux_thread_error = err
            return None
        _linux_thread_fds[tid] = opened
        pair = opened
    if not isinstance(pair, tuple):
        return None
    counts = _read_linux_fd_pair(pair)
    if counts is None:
        return None
    return {"instructions": int(counts[0]), "cycles": int(counts[1])}


def _load_libproc():
    """The libproc handle, or None with a reason; loaded once per process."""
    global _libproc, _libproc_error
    if _libproc is not None or _libproc_error:
        return _libproc
    if sys.platform != "darwin":
        _libproc_error = "proc_pid_rusage instruction counters are macOS-only"
        return None
    try:
        library = ctypes.CDLL(LIBPROC_PATH)
        function = library.proc_pid_rusage
    except (OSError, AttributeError) as error:
        _libproc_error = "libproc is unavailable: " + str(error)
        return None
    function.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    function.restype = ctypes.c_int
    _libproc = function
    return _libproc


def read_rusage():
    """Raw selected ``rusage_info_v4`` (macOS) or ``perf_event_open`` (Linux) fields, or None."""
    if sys.platform.startswith("linux"):
        return _read_linux_rusage()
    function = _load_libproc()
    if function is None:
        return None
    info = RusageInfoV4()
    if function(os.getpid(), RUSAGE_INFO_V4, ctypes.byref(info)) != 0:
        return None
    return {"instructions": int(info.ri_instructions), "cycles": int(info.ri_cycles),
            "disk_written_bytes": int(info.ri_diskio_byteswritten),
            "disk_read_bytes": int(info.ri_diskio_bytesread), "pageins": int(info.ri_pageins)}


def read_vm():
    """System-wide lifetime VM counters (``VM_RECORDED``), or None off macOS or on failure."""
    global _host_statistics
    if sys.platform != "darwin":
        return None
    if _host_statistics is None:
        try:
            system = ctypes.CDLL(None)
            system.mach_host_self.restype = ctypes.c_uint32
            function = system.host_statistics64
            function.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            function.restype = ctypes.c_int
        except (OSError, AttributeError):
            _host_statistics = False
            return None
        _host_statistics = (function, system.mach_host_self())  # One send right for the process, never released.
    if _host_statistics is False:
        return None
    function, host = _host_statistics
    info = VmStatistics64()
    count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
    if function(host, HOST_VM_INFO64, ctypes.byref(info), ctypes.byref(count)) != 0:
        return None
    return {name: int(getattr(info, name)) for name in VM_RECORDED}


THSC_CPI = 1
_thread_selfcounts = None
_thread_error = ""


def read_thread_counts():
    """``{"instructions", "cycles"}`` retired by the calling thread, or None (unsupported or refused)."""
    if sys.platform.startswith("linux"):
        return _read_linux_thread_counts()
    global _thread_selfcounts, _thread_error
    if _thread_selfcounts is None and not _thread_error:
        if sys.platform != "darwin":
            _thread_error = "thread_selfcounts is macOS-only"
        else:
            try:
                function = ctypes.CDLL(None).thread_selfcounts
                function.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
                function.restype = ctypes.c_int
                _thread_selfcounts = function
            except (OSError, AttributeError) as error:
                _thread_error = "thread_selfcounts is unavailable: " + str(error)
    if _thread_selfcounts is None:
        return None
    counts = (ctypes.c_uint64 * 2)()
    if _thread_selfcounts(THSC_CPI, counts, ctypes.sizeof(counts)) != 0:
        return None
    return {"instructions": int(counts[0]), "cycles": int(counts[1])}


def availability():
    """Whether instruction/cycle counters work here, with the reason if not."""
    if sys.platform.startswith("linux"):
        if read_rusage() is None:
            return {"instructions": "unavailable", "reason": _linux_proc_error or "perf_event_open failed",
                    "platform": sys.platform}
        return {"instructions": "available", "source": "perf_event_open(PERF_TYPE_HARDWARE)", "platform": sys.platform,
                "scope": "this process and child threads"}
    if read_rusage() is None:
        return {"instructions": "unavailable", "reason": _libproc_error or "proc_pid_rusage failed",
                "platform": sys.platform}
    return {"instructions": "available", "source": "proc_pid_rusage(RUSAGE_INFO_V4)", "platform": sys.platform,
            "scope": "all threads of this process"}


def read():
    """One reading. Take wall time last at the start and first at the end."""
    counters = read_rusage()
    return {"cpu_ns": time.process_time_ns(), "wall_ns": time.perf_counter_ns(), "counters": counters}


def difference(start, end):
    """Metric deltas between two readings; unavailable counters stay None."""
    result = {"wall_ms": (end["wall_ns"] - start["wall_ns"]) / 1e6,
              "cpu_ms": (end["cpu_ns"] - start["cpu_ns"]) / 1e6}
    for name in ("instructions", "cycles", "disk_written_bytes", "pageins"):
        if (start["counters"] is None or end["counters"] is None
                or start["counters"].get(name) is None or end["counters"].get(name) is None):
            result[name] = None
        else:
            result[name] = end["counters"][name] - start["counters"][name]
    return result


def vm_difference(start, end):
    """``VM_RECORDED`` deltas between two ``read_vm`` readings; None values when either is missing."""
    return {name: (end[name] - start[name] if start is not None and end is not None else None) for name in VM_RECORDED}


def rejection(sample):
    """Why a sample is invalid for counted metrics (empty when valid); missing evidence rejects."""
    reasons = []
    for name in REJECT_ON:
        value = sample.get(name)
        if value is None:
            reasons.append(name + " unknown")
        elif value > 0:
            reasons.append(name)
    return reasons


def validity(samples):
    """How many samples were valid, and why the others were rejected."""
    reasons = {}
    for sample in samples:
        for reason in rejection(sample):
            reasons[reason] = reasons.get(reason, 0) + 1
    valid = sum(1 for sample in samples if not rejection(sample))
    return {"samples": len(samples), "valid": valid, "rejected": len(samples) - valid, "reasons": reasons}


def describe_valid(samples, name):
    """``describe`` of one metric over the valid samples only."""
    return describe([sample[name] for sample in samples if not rejection(sample)])


def wait_for_quiet(limit=QUIET_LOAD, timeout_s=1200, poll_s=15, sleep=time.sleep, load=None):
    """Wait until the 1-minute load average is below ``limit``; returns ``(quiet, load)``."""
    load = load or (lambda: os.getloadavg()[0])
    deadline = time.monotonic() + timeout_s
    while True:
        current = load()
        if current < limit:
            return True, round(current, 2)
        if time.monotonic() >= deadline:
            return False, round(current, 2)
        sleep(poll_s)


def measure(function):
    """Call ``function()`` once; return ``(result, metrics)``.

    Wall time is read innermost, so counter reads (about 17,000 instructions
    for the pair on Apple M4) are excluded from it but included in the counts.
    """
    vm_start = read_vm()
    start = read()
    result = function()
    end_wall = time.perf_counter_ns()
    end = read()
    vm_end = read_vm()
    end["wall_ns"] = end_wall
    metrics = difference(start, end)
    metrics.update(vm_difference(vm_start, vm_end))
    return result, metrics


def percentile(values, fraction):
    """Linear-interpolated percentile of a non-empty sequence (0 <= fraction <= 1)."""
    if not values:
        raise ValueError("A percentile needs at least one value")
    if not 0 <= fraction <= 1:
        raise ValueError("The percentile fraction must be between 0 and 1")
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower, upper = math.floor(position), math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def describe(values):
    """Spread of one metric's samples, or None when the metric is unavailable."""
    values = [value for value in values if value is not None]
    if not values:
        return None
    median = statistics.median(values)
    mean = statistics.fmean(values)
    deviation = statistics.pstdev(values) if len(values) > 1 else 0.
    return {"samples": len(values), "median": round(median, 3), "p75": round(percentile(values, .75), 3),
            "p95": round(percentile(values, .95), 3), "min": round(min(values), 3), "max": round(max(values), 3),
            # Coefficient of variation and relative range: comparable across metrics.
            "cv": round(deviation / mean, 5) if mean else 0.,
            "relative_range": round((max(values) - min(values)) / median, 5) if median else 0.}


def summarize(samples):
    """Per-metric ``describe`` over ``measure`` samples; counted metrics over valid samples only."""
    result = {name: (describe_valid(samples, name) if name in COUNTED else describe([sample[name] for sample in samples]))
              for name in METRICS}
    result["validity"] = validity(samples)
    return result


def repeat(function, samples=5, warmup=1):
    """Warm up, then measure ``samples`` calls; returns (summary, raw samples, last result)."""
    if samples < 1 or warmup < 0:
        raise ValueError("Use at least one sample and a non-negative warmup")
    result, raw = None, []
    for index in range(warmup + samples):
        result, metrics = measure(function)
        if index >= warmup:
            raw.append(metrics)
    return summarize(raw), raw, result


def fixed_workload(size=60000):
    """Deterministic CPU-bound pure-Python work: build, sort, hash and join."""
    values = [(index * 7919) % 104729 for index in range(size)]
    values.sort()
    table = {value: str(value) for value in values}
    return len(",".join(table[value] for value in values[::3]))


def stability(workload=fixed_workload, repeats=15, warmup=2):
    """Run one fixed workload repeatedly and report each metric's spread."""
    summary, raw, _ = repeat(workload, samples=repeats, warmup=warmup)
    return {"availability": availability(), "repeats": repeats, "warmup": warmup,
            "metrics": {name: summary[name] for name in METRICS}, "validity": summary["validity"], "samples": raw}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure counter stability on a fixed workload.")
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--size", type=int, default=60000)
    parser.add_argument("--json", action="store_true", help="print the full JSON report")
    args = parser.parse_args(argv)
    report = stability(lambda: fixed_workload(args.size), repeats=args.repeats)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print("counters:", json.dumps(report["availability"]))
    for name, value in report["metrics"].items():
        if value is None:
            print("%-19s unavailable" % name)
        else:
            print("%-19s median %-16s cv %.4f  range %.4f" % (name, value["median"], value["cv"], value["relative_range"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
