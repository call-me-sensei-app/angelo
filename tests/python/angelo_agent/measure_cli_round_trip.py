# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How long one local CLI request takes through the real transport, on this machine: connect, the token handshake,
one request and its response, close (``external_cli`` + ``cli_client``; the Unix socket on macOS and Linux, the named
pipe on Windows). The handler answers at once, so the number is the transport's own, not Angelo's main thread.

    python3 tests/python/angelo_agent/measure_cli_round_trip.py [--requests N] [--warmup N] [--payload BYTES]

Prints one JSON line: platform, transport, request count, and p50/p75/p95/max in milliseconds for a small status
answer and for one with ``--payload`` bytes. Every request is counted (no outliers dropped). Run it on an idle
machine: on Mac 1 only inside a slot (slot_run.zsh); on Windows on a VM nothing else uses.
"""

import suite_isolation  # noqa: F401  First: never a real provider login (provider_isolation.py).

import argparse
import json
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import cli_client  # noqa: E402
from angelo_agent import external_cli_protocol as protocol  # noqa: E402
from angelo_agent.external_cli import LocalCliServer  # noqa: E402


def _percentile(values, fraction):
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def _series(state, count, warmup):
    for _ in range(warmup):
        cli_client.run({"command": "status", "args": {}}, state, "measure", 10.0)
    times = []
    for _ in range(count):
        started = time.perf_counter()
        value = cli_client.run({"command": "status", "args": {}}, state, "measure", 10.0)
        times.append((time.perf_counter() - started) * 1000.0)
        if value.get("code") != "ok":
            raise SystemExit("request failed: %s" % json.dumps(value))
    return {"p50": round(statistics.median(times), 3), "p75": round(_percentile(times, 0.75), 3),
            "p95": round(_percentile(times, 0.95), 3), "max": round(max(times), 3), "n": len(times)}


def _profile(path, count):
    import cProfile
    import io
    import pstats
    root = Path(tempfile.mkdtemp(prefix="cli-rt-profile-"))
    runtime = Path(tempfile.mkdtemp(prefix="crtp-", dir=None if os.name == "nt" else "/tmp"))
    server = LocalCliServer(root, lambda request, client: protocol.envelope("ok", "measured"),
                            runtime_directory=runtime / "run")
    server.start()
    profiler = cProfile.Profile()
    try:
        profiler.enable()   # The client's side in this thread; the server's connection threads are not profiled.
        _series(root, count, 0)
        profiler.disable()
    finally:
        server.stop()
        shutil.rmtree(root, True)
        shutil.rmtree(runtime, True)
    text = io.StringIO()
    stats = pstats.Stats(profiler, stream=text)
    stats.sort_stats("tottime").print_stats(25)
    stats.sort_stats("cumulative").print_stats(25)
    Path(path).write_text(text.getvalue(), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=500)
    parser.add_argument("--warmup", type=int, default=50)
    parser.add_argument("--payload", type=int, default=256 * 1024)
    parser.add_argument("--profile", help="also write where a status series' time goes (cProfile, top functions) "
                                          "to this text file; the timed series run unprofiled first")
    options = parser.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix="cli-rt-"))
    runtime = Path(tempfile.mkdtemp(prefix="crt-", dir=None if os.name == "nt" else "/tmp"))
    results = {}
    try:
        for label, size in (("status", 0), ("payload", options.payload)):
            body = "x" * size
            server = LocalCliServer(root / label, lambda request, client: protocol.envelope(
                "ok", "measured", result={"body": body}), runtime_directory=runtime / label)
            server.start()
            try:
                results[label] = _series(root / label, options.requests, options.warmup)
            finally:
                server.stop()
    finally:
        shutil.rmtree(root, True)
        shutil.rmtree(runtime, True)
    if options.profile:   # After the timed series, so profiling never slows a measured request.
        _profile(options.profile, options.requests)
    print(json.dumps({"platform": sys.platform, "machine": platform.machine(), "python": platform.python_version(),
                      "transport": "named pipe" if os.name == "nt" else "unix socket",
                      "payload_bytes": options.payload, **results}))


if __name__ == "__main__":
    main()
