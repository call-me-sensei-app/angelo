# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How often a finished scene matches the request: the build-accuracy tests' results, per arm (no Blender, no model).

    python3 oneshot_accuracy_report.py ARM=FOLDER [ARM=FOLDER ...] [--set develop|held_out|all] [--json]

Each FOLDER is searched for ``eval-live-agent.json`` (an ``eval_live_agent`` run or a ``bench_mcp_vs_angelo``
campaign step); every trial of a build-accuracy test found there is counted, by the same rules for every arm:

* a record its launcher never finished (written at a send only) is listed as unfinished, apart from the rates, for
  a person to read: never dropped silently;
* a scripted dry-run record (``plan.dry_run``: a campaign's unbilled stand-in agent, no model) is never an arm's
  trial; the count left out is printed;
* a trial the provider throttled is invalid (``eval_live_agent``'s ``invalid_trials``) and left out of every rate,
  counted beside it; every other trial counts, whatever ended it (an error or a stop is a miss);
* a request is matched when every closed check passed; a fact (``name``, ``count``, ``size``, ``place``, the
  ``fact`` each check carries in ``oneshot_accuracy``) is matched when its check passed;
* spread: the per-request match rate's least and most over the requests, and the trials per request.

Working time and tokens are each trial's request receipt (``total_ms``, the provider's usage); a diagnostic run
(debug thinking, ask why) says so and its times are never a latency claim.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

FACTS = ("name", "count", "size", "place")


def _test_id(task_set):
    text = str(task_set or "")
    return text[len("oneshot-"):] if text.startswith("oneshot-acc-") else None


def _tokens(task):
    usage = task.get("provider_usage") or {}
    found = {}
    for key in ("input_tokens", "cached_input_tokens", "cache_read_input_tokens", "output_tokens", "reasoning_tokens"):
        if isinstance(usage.get(key), (int, float)):
            found[key] = usage[key]
    return found


def trials(folder):
    """Every build-accuracy trial under ``folder``: one record per (test, trial)."""
    import oneshot_accuracy as accuracy
    import eval_send_record as send_record
    found = []
    # Each record with whether its launcher finished it (eval_send_record: the guarded reader).
    for path, done in ((path, send_record.finished(path)) for path in sorted(Path(folder).rglob(send_record.NAME))):
        if not done:   # Written at a send and never ended: counted apart, never dropped.
            found.append({"test": None, "unfinished": str(path)})
            continue
        try:
            data = send_record.read(path)
        except (OSError, ValueError):
            found.append({"test": None, "unfinished": str(path)})
            continue
        plan = data.get("plan") or {}
        if plan.get("dry_run"):   # A scripted stand-in (a campaign's unbilled dry run): no model, never an arm's trial.
            found.append({"test": None, "scripted": str(path)})
            continue
        test = _test_id(plan.get("task_set") or (plan.get("grading") or {}).get("task_set")
                        or next(((t.get("grading") or {}).get("task_set") for t in data.get("trials") or []), None))
        if test is None or test not in accuracy.REQUESTS:
            continue
        checks = accuracy.REQUESTS[test]["checks"]
        invalid = {entry.get("trial") if isinstance(entry, dict) else entry for entry in data.get("invalid_trials") or []}
        diagnostic = bool(plan.get("diagnostics")) or any((t.get("diagnostics") or {}).get("ask_why_on_miss")
                                                           or (t.get("diagnostics") or {}).get("debug_thinking")
                                                           for t in data.get("trials") or [])
        for trial in data.get("trials") or []:
            for task in trial.get("tasks") or []:
                results = (task.get("host_check") or {}).get("results") or []
                facts = {}
                for result in results:
                    index = result.get("index")
                    if isinstance(index, int) and index < len(checks):
                        facts.setdefault(checks[index]["fact"], []).append(bool(result.get("passed")))
                found.append({"test": test, "set": accuracy.REQUESTS[test]["set"], "file": str(path),
                              "trial": trial.get("trial"), "where": path.parent.name, "invalid": trial.get("trial") in invalid,
                              "matched": bool(results) and all(result.get("passed") for result in results),
                              "status": task.get("status"), "facts": facts, "total_ms": task.get("total_ms"),
                              "tokens": _tokens(task), "diagnostic": diagnostic,
                              "failed": [result.get("label") for result in results if not result.get("passed")]})
    return found


def summary(records, which="all"):
    """Rates over the valid trials of one arm (see the module docstring)."""
    unfinished = [r["unfinished"] for r in records if r.get("unfinished")]
    scripted = [r["scripted"] for r in records if r.get("scripted")]
    records = [r for r in records if r.get("test")]
    chosen = [r for r in records if which == "all" or r["set"] == which]
    valid = [r for r in chosen if not r["invalid"]]
    by_test = {}
    for record in valid:
        by_test.setdefault(record["test"], []).append(record)
    rates = [sum(r["matched"] for r in rows) / len(rows) for rows in by_test.values()]
    facts = {}
    for fact in FACTS:
        values = [value for r in valid for value in r["facts"].get(fact, [])]
        facts[fact] = {"matched": sum(values), "checks": len(values)}
    times = [r["total_ms"] / 1000 for r in valid if isinstance(r["total_ms"], (int, float))]
    output = [r["tokens"].get("output_tokens") for r in valid if r["tokens"].get("output_tokens") is not None]
    return {"trials": len(chosen), "valid": len(valid), "invalid": len(chosen) - len(valid), "unfinished": unfinished, "scripted": len(scripted),
            "requests": len(by_test), "matched": sum(r["matched"] for r in valid),
            "match_rate": round(sum(r["matched"] for r in valid) / len(valid), 3) if valid else None,
            "per_request": {"least": round(min(rates), 3) if rates else None, "most": round(max(rates), 3) if rates else None,
                            "trials": sorted({len(rows) for rows in by_test.values()})},
            "facts": facts, "diagnostic": any(r["diagnostic"] for r in valid),
            "seconds": {"median": round(statistics.median(times), 1), "least": round(min(times), 1),
                        "most": round(max(times), 1)} if times else None,
            "output_tokens_median": statistics.median(output) if output else None}


def misses(records):
    return [{"test": r["test"], "trial": r["trial"], "where": r["where"], "status": r["status"], "failed": r["failed"]}
            for r in records if r.get("test") and not r["invalid"] and not r["matched"]]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("arms", nargs="+", metavar="ARM=FOLDER")
    parser.add_argument("--set", choices=("develop", "held_out", "all"), default="all")
    parser.add_argument("--misses", action="store_true", help="list each missed trial's failed checks")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = {}
    for arm in args.arms:
        name, _, folder = arm.partition("=")
        records = [r for folder_part in folder.split(",") for r in trials(folder_part)]
        report[name] = {"summary": summary(records, args.set)}
        if args.misses:
            report[name]["misses"] = misses([r for r in records if r.get("test")
                                             and (args.set == "all" or r["set"] == args.set)])
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    for name, entry in report.items():
        s = entry["summary"]
        facts = ", ".join("%s %d/%d" % (fact, value["matched"], value["checks"]) for fact, value in s["facts"].items())
        print("%s: %s/%s valid trials matched (%s), %d invalid; per request %s-%s over %s trials each; facts: %s%s"
              % (name, s["matched"], s["valid"], s["match_rate"], s["invalid"], s["per_request"]["least"],
                 s["per_request"]["most"], s["per_request"]["trials"], facts,
                 "; DIAGNOSTIC (times not a claim)" if s["diagnostic"] else ""))
        if s["unfinished"]:
            print("   UNFINISHED records (a launcher that never wrote its end; read them): %s" % ", ".join(s["unfinished"]))
        if s["scripted"]:
            print("   %d scripted dry-run records left out (no model ran them)" % s["scripted"])
        if s["seconds"]:
            print("   seconds median %s [%s-%s], output tokens median %s" % (
                s["seconds"]["median"], s["seconds"]["least"], s["seconds"]["most"], s["output_tokens_median"]))
        for miss in entry.get("misses", []):
            print("   miss %s %s trial %s (%s): %s" % (miss["test"], miss["where"], miss["trial"], miss["status"], "; ".join(miss["failed"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
