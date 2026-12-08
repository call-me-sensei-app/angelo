# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each enabled wrapped kind's ``cost`` and ``input_bound`` from the time grid (wrapped_op_cost; rigging_wrapped_ops.COSTS).

Input: the grid result files of the fit machines (``PLATFORMS``; ``benchmark_blender_wrapped_op_bounds.py``), kept in
``wrapped_cost_runs/``. Every valid trial counts. A trial is slowed when its machine probe took past ``QUIET`` times
the median of the run's per-trial probes; a burst is ``STREAK`` or more slowed trials in a row (in time order). Each
burst's trials are dropped with the trial on either side of it (a burst starts and ends between two probes), the one
exclusion, set on 2026-11-28 before the run it was first applied to finished and applied to every run of every
machine (``screen``; the orchestrator's rule (b): refusing a whole run for one short burst threw away its other 95%).
A run is still refused, never fitted (``contended``), when its bursts drop more than ``1 - KEEP`` of its trials or
more than ``1 - CELL_KEEP`` of one cell's, or when what is kept has more than ``SHARE`` slowed trials, more than
``SHARE`` of its operations past ``QUIET`` times their cell's median, a cell that creeps (its last quarter's median
past ``QUIET`` times its first's, rising with trial order) or VM steal time past ``SHARE`` of the operations' time
(break-it S2-R5). ``whole_run`` is the earlier rule (any burst refuses the run), kept for comparisons. An isolated
slow probe or operation is the system's own background work, which people's machines have too: it stays in the data,
so the fit covers it. Validation runs (``wrapped_cost_runs/validation/``: machines the fit never sees, Mac 1) are
checked trial by trial against the declared costs, never fitted (``validate``; break-it M1-R5).

* ``reference_s``: the slowest machine's workload time (``wrapped_op_cost.workload_seconds``, the median of every
  trial's probe in its run); each machine's factor is its own over it, and each trial's (as the runner's at the call,
  never under 0.25) its own probe over it.
* For each cell and machine, the operator's own time is what each trial took beyond the live terms the runner measured
  for it (two snapshots, two ID scans, the timing evaluations, one evaluation after the call and one more when it
  stepped frames, the poll's residency, one evaluation per stepped frame); its nearest-rank p95 over the cell's
  trials is what the calibrated terms must cover.
* The terms (``fixed``, ``per_bone``, ``per_frame``, ``per_bone_frame``, all non-negative) are the smallest that cover
  every cell on every machine: the linear program minimizing their total prediction over the cells, solved exactly by
  its vertices (as many tight cells or zero terms as terms). A kind that steps no frame has ``fixed`` and
  ``per_bone`` only. Each is rounded up to four significant figures, and the reference down.
* ``margin``: the fit's own cells are covered by construction, so the margin is set by what it never saw (break-it
  S2-R4, M1-R5, N1-N2): each cell left out on every machine in turn, the kind refitted without it and the cell
  predicted; each machine left out in turn, the kind refitted on the others and every trial of that machine predicted
  from its own probe; and every cell's warm-up (the first call on its scene) under the full fit. The margin is the
  worst held-out trial of actual over predicted (each at its own probe's factor), rounded up to 0.05 and never under
  ``wrapped_op_cost.MIN_MARGIN``.
* ``input_bound``: the largest summed bones, stepped frames and constraints any cell measured, past which the runner
  refuses.

``python3 wrapped_cost_fit.py`` prints the table to paste into ``rigging_wrapped_ops.COSTS``;
``test_native_wrapped_op_cost`` recomputes it and fails on any difference.
"""

import itertools
import json
import math
import statistics
import sys
from pathlib import Path

RUNS = Path(__file__).resolve().parent / "wrapped_cost_runs"
PLATFORMS = ("linux", "windows")
MIN_MARGIN = 1.5   # wrapped_op_cost.MIN_MARGIN (this script runs without the add-on on its path).
QUIET = 1.25       # A trial whose workload took this many times the run's median ran on a slowed machine.
STREAK = 3         # This many slowed trials in a row: the machine was busy, not blipping.
SHARE = 0.05       # More slowed trials than this share (one in twenty, what each cell's p95 sets aside): busy.
KEEP = 0.95        # A run keeps at least this share of its trials once its bursts are dropped (screen), or is busy.
CELL_KEEP = 0.75   # And every cell at least this share of its own.


def p95(samples):
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


VALIDATION = ("mac1",)   # Machines the fit never sees, each checked trial by trial (validate).


def load_validation(folder=RUNS / "validation"):
    return {name: json.loads((folder / ("wrapped-op-grid-%s.json" % name)).read_text()) for name in VALIDATION
            if (folder / ("wrapped-op-grid-%s.json" % name)).exists()}


def load(folder=RUNS):
    return {name: json.loads((folder / ("wrapped-op-grid-%s.json" % name)).read_text()) for name in PLATFORMS
            if (folder / ("wrapped-op-grid-%s.json" % name)).exists()}


def _trials(run):
    return [row for cells in run["cells"].values() for cell in cells for row in cell["trials"]]


def probe_median(run):
    """The median of every trial's machine probe (break-it S2-R5: never the run's two endpoint probes alone); for a
    screened run, the whole run's, so dropping a burst changes no factor and no reference."""
    if "probe_median_s" in run:
        return run["probe_median_s"]
    return statistics.median([row["workload_s"] for row in _trials(run) if "workload_s" in row] or run["workload_s"])


def _slowed(run):
    """The run's trials in time order, each with whether its probe ran on a slowed machine."""
    median = probe_median(run)
    return [(row, row.get("workload_s", median) > QUIET * median)
            for row in sorted(_trials(run), key=lambda row: row["at"])]


def bursts(run):
    """[(first, last)]: time-order index ranges of the run's bursts (``STREAK`` or more slowed trials in a row), each
    widened by one trial on either side."""
    flags = [slow for _row, slow in _slowed(run)]
    found, start = [], None
    for index, slow in enumerate(flags + [False]):
        if slow and start is None:
            start = index
        elif not slow and start is not None:
            if index - start >= STREAK:
                found.append((max(0, start - 1), min(len(flags) - 1, index)))
            start = None
    return found


def screen(run):
    """(``run`` without its bursts' trials, {"trials", "kept", "dropped", "bursts"}): rule (b), the one exclusion."""
    order = [row for row, _slow in _slowed(run)]
    dropped = {id(order[index]) for first, last in bursts(run) for index in range(first, last + 1)}
    kept = dict(run, probe_median_s=probe_median(run), cells={
        kind: [dict(cell, trials=[row for row in cell["trials"] if id(row) not in dropped]) for cell in cells]
        for kind, cells in run["cells"].items()})
    return kept, {"trials": len(order), "kept": len(order) - len(dropped), "dropped": len(dropped),
                  "bursts": len(bursts(run))}


def screened(runs):
    return {name: screen(run)[0] for name, run in runs.items()}


def trial_factor(row, reference):
    """A trial's machine factor as the runner computes it at the call (wrapped_op_cost.machine_factor)."""
    return max(0.25, row["workload_s"] / reference)


def busy(run):
    """[(kind, cell, trial index, workload ratio)] of slowed trials: past ``QUIET`` times the run's probe median."""
    median = probe_median(run)
    return [(kind, cell["cell"], index, round(row["workload_s"] / median, 2))
            for kind, cells in run["cells"].items() for cell in cells
            for index, row in enumerate(cell["trials"]) if row.get("workload_s", median) > QUIET * median]


def _live_s(row):
    live, frames = row["live"], row["work"].get("frames", 0)
    after = 2 if frames else 1
    return (2 * live["snapshot"] + 2 * live["ids"] + live.get("walk", 0.0) + live.get("timing", 0.0) + live.get("residency", 0.0)
            + live["evaluation"] * (after + frames))


def _coefficients(work, factor):
    bones, frames = work["bones"], work.get("frames", 0)
    return [factor, factor * bones, factor * frames, factor * bones * frames]


def rows(runs, kind):
    """[(coefficients, own p95 seconds, cell, machine, trials, factor)] and the reference workload."""
    reference = max(probe_median(run) for run in runs.values())
    found = []
    for name, run in sorted(runs.items()):
        factor = probe_median(run) / reference
        for cell in run["cells"].get(kind, ()):
            trials = cell["trials"]
            own = p95([row["operation_s"] - _live_s(row) for row in trials])
            found.append((_coefficients(trials[0]["work"], factor), own, cell, name, factor))
    return found, reference


def _solve(a, b):
    """x with a x = b (Gaussian elimination with partial pivoting), or None when singular: a pivot under 1e-12 of the
    matrix's largest entry is rounding residue, not a solution."""
    n = len(b)
    m = [list(row) + [value] for row, value in zip(a, b)]
    tiny = 1e-12 * max((abs(value) for row in a for value in row), default=0.0)
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) <= tiny:
            return None
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(n):
            if r != col and m[r][col]:
                f = m[r][col] / m[col][col]
                m[r] = [x - f * y for x, y in zip(m[r], m[col])]
    return [m[r][n] / m[r][r] for r in range(n)]


def _vertices(data, active, spare=1):
    """Every vertex of the cover polytope over ``active`` terms: (x, violated row indexes, defining rows) with at most
    ``spare`` violated rows (a vertex feasible once they are left out)."""
    k = len(active)
    planes = [([c[i] for i in active], own, index) for index, (c, own, *_rest) in enumerate(data)] + [
        ([1.0 if i == j else 0.0 for i in range(k)], 0.0, None) for j in range(k)]
    found = []
    for chosen in itertools.combinations(planes, k):
        x = _solve([plane[0] for plane in chosen], [plane[1] for plane in chosen])
        if x is None or any(value < -1e-12 for value in x):
            continue
        x = [max(0.0, value) for value in x]
        violated = []
        for index, (c, own, *_rest) in enumerate(data):
            if sum(c[i] * xi for i, xi in zip(active, x)) < own - 1e-9:
                violated.append(index)
                if len(violated) > spare:
                    break
        if len(violated) <= spare:
            found.append((x, violated, {plane[2] for plane in chosen}))
    return found


def _best(data, active, vertices, without=frozenset()):
    """The cheapest vertex covering every row (but the ``without`` rows), its objective summed over the covered rows."""
    best = None
    for x, violated, defined in vertices:
        if not set(violated) <= without:
            continue
        if without & defined:
            continue   # Defined by a row left out: not a vertex of the smaller program.
        total = sum(sum(data[r][0][i] * xi for i, xi in zip(active, x)) for r in range(len(data)) if r not in without)
        if best is None or total < best[0]:
            best = (total, x)
    if best is None:
        raise ValueError("no non-negative terms cover every cell")
    full = [0.0] * 4
    for i, xi in zip(active, best[1]):
        full[i] = xi
    return full


def _predicted(terms, row, factor):
    """One trial's whole prediction under ``terms`` (fixed, per_bone, per_frame, per_bone_frame)."""
    return _live_s(row) + sum(c * t for c, t in zip(_coefficients(row["work"], factor), terms))


def held_out(data, active, vertices, terms, reference):
    """{"cell": worst, "machine": worst, "warmup": worst}: the held-out trials' worst actual over predicted, each at its
    own probe's factor. A cell is left out on every machine at once; a machine is left out whole (refitted on the
    others from their own rows); every warm-up is predicted by the full fit."""
    worst = {"cell": 0.0, "machine": 0.0, "warmup": 0.0}
    by_cell = {}
    for index, row in enumerate(data):
        by_cell.setdefault(row[2]["cell"], set()).add(index)
    for indexes in by_cell.values():
        held = (_best(data, active, vertices, without=frozenset(indexes)) if len(data) - len(indexes) >= len(active)
                else terms)
        for index in indexes:
            for row in data[index][2]["trials"]:
                worst["cell"] = max(worst["cell"], row["operation_s"] / _predicted(held, row,
                                                                                  trial_factor(row, reference)))
    machines = sorted({row[3] for row in data})
    for machine in machines if len(machines) > 1 else ():
        others = [row for row in data if row[3] != machine]
        held = _best(others, active, _vertices(others, active, spare=0))
        for row in data:
            if row[3] == machine:
                for trial in row[2]["trials"]:
                    worst["machine"] = max(worst["machine"], trial["operation_s"] / _predicted(
                        held, trial, trial_factor(trial, reference)))
    for row in data:
        warm = row[2].get("warmup")
        if warm is not None:
            worst["warmup"] = max(worst["warmup"], warm["operation_s"] / _predicted(terms, warm,
                                                                                   trial_factor(warm, reference)))
    return worst


def margin(data, active, vertices, terms, reference):
    """The worst held-out trial (``held_out``), rounded up to 0.05, never under ``MIN_MARGIN``."""
    worst = max(held_out(data, active, vertices, terms, reference).values())
    return max(MIN_MARGIN, math.ceil(worst * 20 - 1e-9) / 20)


def validate(run, table):
    """[(kind, cell, trial index, actual over predicted)] of ``run``'s trials (a machine the fit never saw) past their
    kind's declared margin under its declared costs, each at its own probe's factor (break-it M1-R5)."""
    found = []
    for kind, entry in table.items():
        cost = entry["cost"]
        terms = [cost["fixed"], cost["per_bone"], cost["per_frame"], cost["per_bone_frame"]]
        for cell in run["cells"].get(kind, ()):
            for index, row in enumerate(cell["trials"]):
                ratio = row["operation_s"] / _predicted(terms, row, trial_factor(row, cost["reference_s"]))
                if ratio > cost["margin"]:
                    found.append((kind, cell["cell"], index, round(ratio, 3)))
    return found


def down(value):
    """Rounded down to four significant figures: a smaller reference makes every machine factor larger (safe)."""
    scale = 10 ** (3 - math.floor(math.log10(value)))
    return math.floor(value * scale) / scale


def up(value):
    """Rounded up to four significant figures (never below what the cells need)."""
    if value <= 0:
        return 0.0
    scale = 10 ** (3 - math.floor(math.log10(value)))
    return math.ceil(value * scale) / scale


def contended(run):
    """Why ``run`` cannot be fitted under rule (b) (``screen``): its bursts drop too much of it, or what it keeps is
    busy by ``whole_run``; else None."""
    kept, report = screen(run)
    if report["kept"] < KEEP * report["trials"]:
        return "bursts drop %d of %d trials" % (report["dropped"], report["trials"])
    for kind, cells in run["cells"].items():
        for cell, left in zip(cells, kept["cells"][kind]):
            if len(left["trials"]) < CELL_KEEP * len(cell["trials"]):
                return "bursts drop %d of %d trials of %s %s" % (len(cell["trials"]) - len(left["trials"]),
                                                                 len(cell["trials"]), kind, cell["cell"])
    return whole_run(kept)


def whole_run(run):
    """Why ``run``'s machine was busy by the earlier whole-run rule (a streak of ``STREAK`` slowed trials in time order,
    or more than ``SHARE`` of its trials slowed, or its operations), or None."""
    slowed = [slow for _row, slow in _slowed(run)]
    longest = current = 0
    for slow in slowed:
        current = current + 1 if slow else 0
        longest = max(longest, current)
    if longest >= STREAK:
        return "%d slowed trials in a row" % longest
    if sum(slowed) > SHARE * len(slowed):
        return "%d of %d trials slowed" % (sum(slowed), len(slowed))
    outliers = total = 0
    for kind, cells in run["cells"].items():
        for cell in cells:
            seconds = [row["operation_s"] for row in cell["trials"] if "operation_s" in row]
            if len(seconds) < 8:
                continue
            middle = statistics.median(seconds)
            outliers, total = outliers + sum(value > QUIET * middle for value in seconds), total + len(seconds)
            quarter = len(seconds) // 4
            if (statistics.median(seconds[-quarter:]) > QUIET * statistics.median(seconds[:quarter])
                    and _rank_correlation(seconds) > 0.5):
                return "%s %s creeps over its trials" % (kind, cell["cell"])
    if outliers > SHARE * max(1, total):
        return "%d of %d operations past %g times their cell's median" % (outliers, total, QUIET)
    stolen = [row["steal_s"] for row in _trials(run) if row.get("steal_s") is not None]
    spent = sum(row.get("operation_s", 0.0) for row in _trials(run))
    if stolen and sum(stolen) > SHARE * spent:
        return "VM steal time %.1f s of %.1f s" % (sum(stolen), spent)
    return None


def _rank_correlation(values):
    """Spearman's rho of ``values`` against their order (ties broken by order)."""
    n = len(values)
    rank = [0] * n
    for position, index in enumerate(sorted(range(n), key=lambda i: (values[i], i))):
        rank[index] = position
    return 1 - 6 * sum((rank[i] - i) ** 2 for i in range(n)) / (n * (n * n - 1))


def fit(runs, kinds):
    """{kind: {"cost": {...}, "bound": {...}}} from ``runs`` ({platform: grid report}); ``kinds``: {kind: steps frames}."""
    for name, run in runs.items():
        if contended(run):
            raise ValueError("%s ran on a busy machine (%s): %s" % (name, contended(run), busy(run)[:5]))
    runs = screened(runs)
    table = {}
    for kind, steps in kinds.items():
        data, reference = rows(runs, kind)
        if not data:
            raise ValueError("%s: no cell measured" % kind)
        active = (0, 1, 2, 3) if steps else (0, 1)
        vertices = _vertices(data, active, spare=len(runs))
        terms = [up(value) if value > 1e-12 else 0.0 for value in _best(data, active, vertices)]   # No solver dust.
        cells = [cell["trials"][0]["work"] for run in runs.values() for cell in run["cells"].get(kind, ())]
        bound = {"bones": max(work["bones"] for work in cells),
                 "constraints": max(work.get("constraints", 0) for work in cells)}
        if steps:
            bound["frames"] = max(work.get("frames", 0) for work in cells)
        table[kind] = {"cost": {"fixed": terms[0], "per_bone": terms[1], "per_frame": terms[2],
                                "per_bone_frame": terms[3], "reference_s": down(reference),
                                "margin": margin(data, active, vertices, terms, down(reference))},
                       "bound": bound}
    return table


KINDS = {"rig_retarget": True, "root_motion_extract": True, "body_pose": False}

if __name__ == "__main__":
    found = load(Path(sys.argv[1]) if len(sys.argv) > 1 else RUNS)
    for name, run in sorted(found.items()):
        print("%s %s: %s" % (name, run.get("commit", "?")[:11], screen(run)[1]), file=sys.stderr)
    print(json.dumps(fit(found, KINDS), indent=4))
