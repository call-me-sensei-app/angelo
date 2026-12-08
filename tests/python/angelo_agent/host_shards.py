# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The host suite's CI shards, balanced by measured time, and how long each shard may take.

``host_test_seconds.json`` holds, per GitHub runner label, every host test file's measured wall time there
(``run_host_tests.py --durations-out``, set-ups and tear-downs included) and the whole suite's measured minutes. ``--shard
K/N`` hands file after file, slowest first, to the shard with the least time so far by the times of the platform it
runs on (``host_runner``; a file not measured yet weighs that runner's median), so N shards finish together instead of
whichever drew the slow files running late (2026-11-25, 2.1.0's public run: round-robin Windows shards took 15, 15, 15
and 23 minutes). Each platform has its own times because they differ: files that skip on Windows take no time there,
and Linux's times balanced Windows shards only to 8.7-13.7 minutes (2026-11-26).

How long a shard should take on a runner: its share of the suite's weight times the runner's whole-suite minutes,
scaled by how many files the suite gained since (``predicted_minutes``). ``test_native_host_ci_shards`` holds every job
of ``.github/workflows/host-tests.yml`` to half its own time limit by that prediction, so a growing suite asks for
another shard, by name, long before a job reaches its limit; 2.1.0's single Linux job ran into its 35-minute cap.

Refresh the record from a green run's shard outputs (its ``host-test-seconds-<platform>-K`` artifacts), per runner::

    python3 tests/python/angelo_agent/host_shards.py update --runner ubuntu-latest --source "..." SECONDS_JSON...
"""

import argparse
import json
import os
from pathlib import Path
import statistics
import sys

HERE = Path(__file__).resolve().parent
RECORD = HERE / "host_test_seconds.json"
HEADROOM = 0.5   # A shard is predicted to take at most this share of its time limit.


def host_runner():
    """The runner label whose times balance this machine's shards: CI runs the shards on these two."""
    return "windows-latest" if os.name == "nt" else "ubuntu-latest"


def suite_files(directory=HERE):
    """Every host test file's module name, sorted."""
    return [path.stem for path in sorted(Path(directory).glob("test_native_*.py"))]


def load(path=RECORD):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"runners": {}}


def weights(names, record, runner):
    """``{name: seconds}`` on ``runner`` (another runner's when it has none): measured, or the median."""
    runners = record.get("runners", {})
    chosen = runners.get(runner) or next((runners[label] for label in sorted(runners)), {})
    measured = chosen.get("seconds", {})
    default = statistics.median(measured.values()) if measured else 1.0
    return {name: float(measured.get(name, default)) for name in names}


def plan(names, count, record, runner):
    """``count`` shards (lists of names, each sorted) covering ``names`` once: longest processing time first."""
    if count < 1:
        raise ValueError("a suite needs at least one shard")
    weight = weights(names, record, runner)
    totals, shards = [0.0] * count, [[] for _ in range(count)]
    for name in sorted(names, key=lambda name: (-weight[name], name)):
        lightest = min(range(count), key=lambda index: (totals[index], index))
        shards[lightest].append(name)
        totals[lightest] += weight[name]
    return [sorted(shard) for shard in shards]


def shard(index, count, names=None, record=None, runner=None):
    """The files of shard ``index`` (1-based) of ``count`` on ``runner`` (this machine's by default)."""
    names = suite_files() if names is None else names
    return plan(names, count, load() if record is None else record, runner or host_runner())[index - 1]


def predicted_minutes(runner, count, names=None, record=None):
    """The slowest of ``count`` shards on ``runner``, in minutes; None when the record has not measured that runner.

    The runner's whole-suite minutes, times the slowest shard's share of the suite's weight, times how many more files
    the suite has than when that runner was measured."""
    record = load() if record is None else record
    names = suite_files() if names is None else names
    measured = record.get("runners", {}).get(runner, {})
    if not measured.get("suite_minutes") or not measured.get("files") or not names:
        return None
    weight = weights(names, record, runner)
    slowest = max(sum(weight[name] for name in part) for part in plan(names, count, record, runner))
    return measured["suite_minutes"] * slowest / sum(weight.values()) * len(names) / measured["files"]


def update(record, outputs, runner, source):
    """``record`` with ``runner`` measured by one run's shard ``outputs`` (``run_host_tests.py --durations-out``'s
    ``{"wall_seconds": s, "files": {name: seconds}}`` each): its whole-suite minutes (the shards' wall times summed,
    imports included) and every file's seconds, files no longer in the suite left out."""
    names = set(suite_files())
    seconds = {}
    for output in outputs:
        seconds.update(output["files"])
    runners = dict(record.get("runners", {}))
    runners[runner] = {"suite_minutes": round(sum(output["wall_seconds"] for output in outputs) / 60, 1),
                       "files": len(seconds), "source": source,
                       "seconds": {name: round(seconds[name], 2) for name in sorted(seconds) if name in names}}
    return {"note": record.get("note", "Per runner: the suite's minutes and every file's seconds; host_shards.py "
                                       "says how they are used and refreshed."),
            "runners": dict(sorted(runners.items()))}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Plan or refresh the host suite's CI shards.")
    commands = parser.add_subparsers(dest="command", required=True)
    show = commands.add_parser("show", help="print each shard's file count and time, and the slowest predicted")
    show.add_argument("--count", type=int, required=True)
    show.add_argument("--runner", default="ubuntu-latest")
    refresh = commands.add_parser("update", help="record one runner from one green run's shard outputs")
    refresh.add_argument("--runner", required=True, help="the runner label they ran on (ubuntu-latest, ...)")
    refresh.add_argument("--source", required=True, help="where they come from (the run and its date)")
    refresh.add_argument("outputs", nargs="+", help="run_host_tests.py --durations-out files, one per shard")
    args = parser.parse_args(argv)
    record = load()
    if args.command == "show":
        names = suite_files()
        weight = weights(names, record, args.runner)
        for index, part in enumerate(plan(names, args.count, record, args.runner), 1):
            print("shard %d/%d: %d files, %.0f s by the record" % (index, args.count, len(part),
                                                                     sum(weight[name] for name in part)))
        predicted = predicted_minutes(args.runner, args.count)
        print("slowest predicted on %s: %s" % (args.runner, "%.1f min" % predicted if predicted else "not measured"))
        return 0
    outputs = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.outputs]
    RECORD.write_text(json.dumps(update(record, outputs, args.runner, args.source), indent=1) + "\n",
                      encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
