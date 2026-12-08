# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where an Angelo start's time goes on this machine, measured (not billed, no window): the parts a hidden session's
start-up (``measure_hidden_startup.py``) is made of, so the machine's share can be told from Angelo's own.

Each part ``--trials`` times after one warm-up, as p50/p75/max seconds:

* ``python``: the app's bundled Python starting and exiting (``-I -c pass``): the interpreter and its DLLs.
* ``background_ready``: ``Angelo --background --factory-startup`` until a ``--python-expr`` script runs: the
  executable, Blender's start-up, Python and the add-ons the factory settings enable; ``background_exit`` to its end.
* ``addon_register``: Angelo's add-on disabled and enabled again inside one such process (its registration alone).
* ``stock_ready``: the same as ``background_ready`` for a stock Blender, when ``--stock`` names one: the machine's
  cost of starting Blender at all, which Angelo can't lower.
* ``defender`` (Windows): Windows Defender's real-time protection and its exclusions, read only.

Prints JSON and writes ``breakdown.json`` in ``--out``::

    <the app's bundled python> -I measure_startup_breakdown.py --binary <Angelo executable> --out <folder>
        [--stock <blender executable>] [--trials 5]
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

READY = "import sys; print('BREAKDOWN_READY', flush=True); import os; os._exit(0)"
REGISTER = ("import time, addon_utils\naddon_utils.disable('angelo_agent')\nstarted = time.perf_counter()\n"
            "addon_utils.enable('angelo_agent', default_set=False, persistent=False)\n"
            "print('BREAKDOWN_REGISTER', round(time.perf_counter() - started, 4), flush=True)\n"
            "import os; os._exit(0)")


def summary(values):
    ordered = sorted(values)
    if not ordered:
        return None
    return {"n": len(ordered), "p50": round(statistics.median(ordered), 3),
            "p75": round(ordered[int(0.75 * (len(ordered) - 1))], 3), "max": round(ordered[-1], 3)}


def timed(command, environ, marker=None):
    """``(seconds until the marker line, seconds until exit, the marker line)``."""
    started = time.monotonic()
    process = subprocess.Popen(command, env=environ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               errors="replace")
    ready, line_found = None, None
    for line in process.stdout:
        if marker and ready is None and line.startswith(marker):
            ready, line_found = time.monotonic() - started, line.strip()
    process.wait(timeout=300)
    return ready, time.monotonic() - started, line_found


def repeated(trials, run):
    results = [run() for _ in range(trials + 1)]
    return results[1:]   # The first warms the disk cache, as measure_hidden_startup's does.


def defender():
    if os.name != "nt":
        return None
    command = ("$s = Get-MpComputerStatus; $p = Get-MpPreference; @{realtime = $s.RealTimeProtectionEnabled; "
               "exclusions = @($p.ExclusionPath).Count; processes = @($p.ExclusionProcess).Count} | ConvertTo-Json")
    try:
        said = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True, text=True,
                              timeout=60).stdout
        return json.loads(said)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        return {"unread": str(error)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--stock")
    parser.add_argument("--trials", type=int, default=5)
    args = parser.parse_args()
    binary, out = Path(args.binary).resolve(strict=True), Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    environ = isolation.without_credentials(dict(os.environ))
    environ.update(ANGELO_STATE_DIR=str(out / "state"), BLENDER_USER_CONFIG=str(out / "config"))
    result = {"platform": sys.platform, "binary": str(binary), "trials": args.trials}
    result["python"] = summary([run[1] for run in repeated(args.trials, lambda: timed(
        [sys.executable, "-I", "-c", "pass"], environ))])
    ready = repeated(args.trials, lambda: timed(
        [str(binary), "--background", "--factory-startup", "--python-expr", READY], environ, "BREAKDOWN_READY"))
    result["background_ready"] = summary([run[0] for run in ready if run[0] is not None])
    result["background_exit"] = summary([run[1] for run in ready])
    register = repeated(args.trials, lambda: timed(
        [str(binary), "--background", "--factory-startup", "--python-expr", REGISTER], environ, "BREAKDOWN_REGISTER"))
    result["addon_register"] = summary([float(run[2].split()[1]) for run in register if run[2]])
    if args.stock:
        stock = repeated(args.trials, lambda: timed(
            [args.stock, "--background", "--factory-startup", "--python-expr", READY], environ, "BREAKDOWN_READY"))
        result["stock_ready"] = summary([run[0] for run in stock if run[0] is not None])
    result["defender"] = defender()
    (out / "breakdown.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
