# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare the same native per-call timings against Angelo R2, with paired R2 self-noise."""

import suite_isolation  # noqa: F401

import argparse
import json
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

from confinement_startup_refresh_probe import DOCUMENT_CASES

R2_REVISION = "8a0afbf2fde"
AGENT_CASES = {
    "entry_cold_empty", "entry_unchanged_empty", "entry_cold_populated", "entry_unchanged_populated",
    "git_config_and_index_churn", "audit_direct", "audit_missing_parent", "native_direct", "native_missing_parent",
}
EQUIVALENT_CASES = {"audit_equivalent", "native_equivalent"}


def measure(binary, output):
    subprocess.run([str(binary.resolve()), "--gtest_filter=ConfinementStartupTiming.*",
                    f"--gtest_output=json:{output}"], check=True, stdout=subprocess.DEVNULL)
    suites = json.loads(output.read_text(encoding="utf-8"))["testsuites"]
    values = {key: int(value) for suite in suites for test in suite["testsuite"]
              for key, value in test.items() if key.endswith(("_median_ns", "_p95_ns"))}
    if not values:
        raise ValueError(f"{binary} did not report the startup write matrix")
    return values


def _timings(stats, receipt):
    samples = stats["samples_ns"]
    if len(samples) < 20 or any(type(sample) is not int or sample <= 0 for sample in samples):
        raise ValueError(f"{receipt} has incomplete or invalid timing samples")
    ordered = sorted(samples)
    expected = {"median_ns": statistics.median(samples), "p95_ns": ordered[(len(samples) * 95 + 99) // 100 - 1]}
    if any(stats[metric] != value for metric, value in expected.items()):
        raise ValueError(f"{receipt} timing statistics do not match the samples")
    return expected


def receipt_values(receipt, *, baseline):
    report = json.loads(receipt.read_text(encoding="utf-8"))
    if report.get("schema") != 1 or report.get("success") is not True or not report.get("run_id"):
        raise ValueError(f"{receipt} is missing a successful complete-operation receipt")
    if not report["build"] or baseline != report["build"].startswith(R2_REVISION):
        raise ValueError(f"{receipt} came from the wrong comparison revision")
    documents = report["document"]
    expected = {name + suffix for name in DOCUMENT_CASES for suffix in ("", "_populated")}
    if documents.keys() != expected:
        raise ValueError(f"{receipt} does not cover all Open and Save As cases")
    measurements = {}
    for name, stats in documents.items():
        if stats.get("handler_calls") != len(stats["samples_ns"]):
            raise ValueError(f"{receipt} lacks a post-handler receipt for every {name} call")
        measurements[f"document_{name}"] = _timings(stats, receipt)
    measurements["app_recursive_copy"] = _timings(report["recursive_copy"], receipt)
    skipped = report["skipped"]
    if set(skipped) not in (set(), EQUIVALENT_CASES) or any(not reason for reason in skipped.values()):
        raise ValueError(f"{receipt} contains unsupported timing skips")
    if report["agent"].keys() != (AGENT_CASES | (EQUIVALENT_CASES - skipped.keys())):
        raise ValueError(f"{receipt} does not cover all agent workloads")
    for name, stats in report["agent"].items():
        if len(stats["verdicts"]) != len(stats["samples_ns"]) or not all(stats["verdicts"]):
            raise ValueError(f"{receipt} lacks an agent verdict for every {name} sample")
        measurements[f"agent_{name}"] = _timings(stats, receipt)
    values = {f"{case}_{metric}": value for case, stats in measurements.items() for metric, value in stats.items()}
    return report["run_id"], report["platform"], values


def compare(baseline, candidate, rounds, handler_rounds):
    if len(handler_rounds) != rounds:
        raise ValueError("Supply one R2, candidate and R2 self-control receipt per round")
    receipts = [tuple(receipt_values(path, baseline=index != 1) for index, path in enumerate(paths))
                for paths in handler_rounds]
    ids = {run_id for pair in receipts for run_id, _platform, _values in pair}
    platforms = {platform for pair in receipts for _run_id, platform, _values in pair}
    if len(ids) != rounds * 3 or len(platforms) != 1:
        raise ValueError("Use independent receipts from one platform for all arms of every round")
    native_recursive_copy = platforms != {"win32"}
    deltas, noise, base_values, new_values = {}, {}, {}, {}
    with tempfile.TemporaryDirectory(prefix="angelo-startup-timing-") as temp:
        for index in range(rounds):
            first, second = (baseline, candidate) if index % 2 == 0 else (candidate, baseline)
            a, b, control = (measure(binary, Path(temp) / f"{index}-{arm}.json")
                             for arm, binary in enumerate((first, second, baseline)))
            base, new = (a, b) if index % 2 == 0 else (b, a)
            if native_recursive_copy and any(
                    not {"recursive_copy_median_ns", "recursive_copy_p95_ns"} <= matrix.keys()
                    for matrix in (base, new, control)):
                raise ValueError("The POSIX native recursive-copy receipt is required for every arm")
            for matrix, (_run_id, _platform, values) in zip((base, new, control), receipts[index]):
                matrix.update(values)
            if base.keys() != new.keys() or base.keys() != control.keys():
                raise ValueError("The binaries did not report the same timing matrix")
            for key, value in base.items():
                deltas.setdefault(key, []).append(new[key] - value)
                noise.setdefault(key, []).append(abs(control[key] - value))
                base_values.setdefault(key, []).append(value)
                new_values.setdefault(key, []).append(new[key])
    failed = False
    print("case | R2 ns | candidate ns | paired delta ns | median R2 noise ns")
    for key in sorted(deltas):
        delta, jitter = statistics.median(deltas[key]), statistics.median(noise[key])
        failed |= delta > jitter
        print(f"{key} | {statistics.median(base_values[key]):.0f} | {statistics.median(new_values[key]):.0f}"
              f" | {delta:+.0f} | {jitter:.0f}")
    return int(failed)


def main():
    if sys.argv[1:2] == ["capture"]:
        from native_suite_manifest import BACKGROUND, Report, Suite
        from run_native_suites import main as run_native

        suite = Suite("benchmark_blender_startup_gate.py", BACKGROUND, "Startup gate timing on R2 or the candidate",
                      Report("startup-timing.json"), timeout=600)
        return run_native(sys.argv[2:], suites=(suite,))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--r2", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=8)
    parser.add_argument("--handler-round", type=Path, action="append", nargs=3, default=[],
                        metavar=("R2", "CANDIDATE", "R2_SELF"),
                        help="Three startup-timing.json receipts for one round; repeat once per round")
    args = parser.parse_args()
    if args.rounds < 2:
        parser.error("Use at least two rounds to alternate measurement order")
    if len(args.handler_round) != args.rounds:
        parser.error("Supply one --handler-round per timing round")
    return compare(args.r2, args.candidate, args.rounds, args.handler_round)


if __name__ == "__main__":
    raise SystemExit(main())
