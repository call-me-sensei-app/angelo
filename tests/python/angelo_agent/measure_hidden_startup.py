# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How long a hidden-window session takes to start, the same way on macOS and Windows (not billed: no model call).

A plain MCP client calls ``angelo_open_file`` on a fresh default ``.blend`` through the app's own launcher, as an AI
app does, and times the call until it returns the session (the hidden app started, registered and answers as that
session), then ``angelo_close_file`` and waits for the process to end; ``--trials`` times, after one warm-up that
fills the disk cache. Prints the seconds and p50/p75/max as JSON (doc/angelo/mcp_headless_window.rst, "Validation").
Its own state and preferences folders (app access turned on there, as the person does); never a sign-in. Refuses to
start while any Angelo runs::

    <the app's bundled python> -I measure_hidden_startup.py --binary <Angelo executable> --out <folder> [--trials 10]
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import provider_isolation as isolation  # noqa: E402
from check_mcp_hidden_window import ACCESS_ON, CLIENT, Client, fixture, wait_for  # noqa: E402

# A fresh preferences folder has Angelo's add-on not yet enabled when --python-expr runs (the profile copy the macOS
# proof uses had it saved enabled): enable it, saved, first; and end the process whatever the step raised (a raise
# left the app open until the step's timeout, Windows bench 2026-11-26).
ACCESS_ON_FRESH = ("import os, traceback\ntry:\n    import addon_utils; addon_utils.enable('angelo_agent', "
                   "default_set=True)\n    exec(%r)\nexcept BaseException:\n    traceback.print_exc()\n"
                   "os._exit(0)" % ACCESS_ON)


def angelo_pids(binary):
    if os.name == "nt":
        from check_mcp_hidden_window_windows import angelo_pids as windows_pids
        return windows_pids(binary)
    from check_mcp_hidden_window import angelo_pids as posix_pids
    return posix_pids(binary)


def resources_of(binary):
    if sys.platform == "darwin":
        return next((binary.parents[1] / "Resources").glob("[0-9]*.[0-9]*"))
    return next(path for path in binary.parent.glob("[0-9]*.[0-9]*") if (path / "scripts").is_dir())


def file_reads(log):
    """When each hidden session read its file, in seconds since its process started (Blender's own clock on its
    log lines): what comes before it is the app's start, what comes after it the session getting ready."""
    import re
    found = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else ():
        match = re.match(r"\s*(\d+):(\d+\.\d+)\s+blend\s+\|\s+Read blend", line)
        if match:
            found.append(round(int(match.group(1)) * 60 + float(match.group(2)), 3))
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--trials", type=int, default=10)
    args = parser.parse_args()
    binary, out = Path(args.binary).resolve(strict=True), Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    resources = resources_of(binary)
    sys.path.insert(0, str(resources / "scripts/addons_core"))
    if angelo_pids(binary):
        sys.exit("An Angelo runs already: quit it first.")
    state, config = out / "state", out / "config"
    environ = isolation.without_credentials(dict(os.environ))
    environ.update(ANGELO_STATE_DIR=str(state), BLENDER_USER_CONFIG=str(config),
                   ANGELO_CONNECTIONS_DIR=str(out / "connections"),
                   ANGELO_HIDDEN_APP_LOG=str(out / "hidden-app.log"))
    os.environ.update(ANGELO_STATE_DIR=str(state))
    with open(out / "access-on.log", "w") as access_log:
        subprocess.run([str(binary), "--enable-event-simulate", "--python-expr", ACCESS_ON_FRESH], check=True, timeout=180,
                       env=dict(environ, ANGELO_PROOF_ACCESS=str(out / "access.txt")), stdout=access_log,
                       stderr=subprocess.STDOUT)
    wait_for(lambda: not angelo_pids(binary), 60)
    from angelo_agent.external_clients import AppRegistry
    label = AppRegistry(state).connect(CLIENT)
    source = fixture(binary, out, environ)
    client = Client(sys.executable, resources / "scripts/angelo/angelo_mcp.py", environ,
                    open(out / "launcher.log", "w"), label, state)
    seconds, failures = [], []
    for trial in range(args.trials + 1):
        started = time.monotonic()
        opened, _raw = client.call("angelo_open_file", {"file": str(source)})
        took = time.monotonic() - started
        client.call("angelo_close_file")
        gone = wait_for(lambda: not angelo_pids(binary), 90, 0.2)
        if opened.get("hidden") is not True or not gone:
            failures.append({"trial": trial, "opened": opened, "gone": bool(gone)})
        elif trial:   # Trial 0 warms the disk cache.
            seconds.append(round(took, 3))
    client.end()
    ordered = sorted(seconds)
    result = {"platform": sys.platform, "binary": str(binary), "trials": len(seconds), "seconds": seconds,
              "p50": statistics.median(ordered) if ordered else None,
              "p75": ordered[int(0.75 * (len(ordered) - 1))] if ordered else None,
              "max": ordered[-1] if ordered else None, "failures": failures,
              "file_read_seconds": file_reads(out / "hidden-app.log")[1:]}   # Trial 0 warms the cache.
    (out / "startup.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0 if seconds and not failures else 1


if __name__ == "__main__":
    sys.exit(main())
