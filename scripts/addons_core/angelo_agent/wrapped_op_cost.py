# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How long a wrapped operation will hold the turn, predicted before it runs (doc/angelo/wrapped_ops.rst, "Time").

A wrapped operator's time has terms of different kinds (break-it M1-R3, S1-R3, M1-R4):

* **What the runner does around every call, measured live.** Two snapshots of every staged object
  (``wrapped_op_snapshots.take``), the two claims of the allocation journal after the call
  (``wrapped_op_guards.claim``: a pass over Main in C when the run made IDs, and for a kind that may add IDs, the
  last claim's one walk of every ID pointer that asks who uses them), the two timing
  evaluations below, one evaluation after the call (two when it stepped frames: the frame goes back too), this poll's
  hydration and the last suspension of the stage (``RESIDENCY_KEY``) and the machine probe. The runner takes the
  first snapshot, the boundary claim and the timing before it admits the call, so their times are known on this
  machine, for this stage and this file, not estimated; the walk is the rate the last walk in this process measured
  times this file's ID count (``walk_estimate``: measured once when none has run yet).
* **Each frame the operator steps, measured live.** Every staged object is tagged and the stage evaluated at the
  first, middle and last frame of the range the call steps (``stepped_frames``; the slowest counts): what the call's
  own writes make every stepped frame evaluate, the rig it writes included (a retarget's target: every constraint, IK
  of any chain length or solver, drivers), not only what is animated, and a constraint whose influence is keyed or
  driven to 0 at one frame is timed at another (break-it S1-R5).
* **The operator's own Python work, calibrated** (the declaration's ``cost``): ``fixed`` (once per call),
  ``per_bone`` (role maps, solves: once per staged bone), ``per_frame`` (once per stepped frame) and
  ``per_bone_frame`` (each bone sampled or written each frame), fitted on the bench grid
  (``benchmark_blender_wrapped_op_bounds``) and scaled by this machine's Python speed against the fit machine's
  (``machine_factor``, measured at every admission).

``predict`` adds them. While the call runs, every stepping loop checks its ``deadline`` (``frame_check``) once per
frame, and the runner checks the call's whole time after it: past its margin times its prediction the stage is
discarded with the same refusal, so an under-prediction costs at most one frame (break-it S1-R5).

The runner admits a call when the declaration's ``margin`` (the fit's worst held-out cell,
never under ``MIN_MARGIN``) times its prediction fits what the program's turn has left after every operation before
it, native ones included (``program_objects`` sums their main-thread seconds into ``SPENT_KEY``). The declaration's
``measure`` counts {"bones", "frames", "constraints"}; inputs past the grid's largest cell (its ``input_bound``) are
refused, never extrapolated.
"""

import contextlib
import sys
import time

MIN_MARGIN = 1.5        # The least margin a declaration may carry, whatever its held-out cells showed.
SLACK_SHARE = 0.02      # The deadline's allowance for scheduling noise: this share of the turn it protects (r6 S3).
SPENT_KEY = "operations_seconds"   # stage.extras: main-thread seconds this program's operations took so far.
RESIDENCY_KEY = "poll_residency_seconds"   # stage.extras: this poll's hydration and the last suspension.
PROBE_LOOPS = 10000     # machine_factor's workload size (its time on the fit machine is each cost's reference_s).
PROBE_SWITCH_S = 0.0002   # The interpreter's thread switch interval while the probe runs: under a quarter of its
# fastest run seen (about 0.9 ms), so a thread another script left running takes its share of the probe as it does of
# the operator's Python work, instead of the probe fitting in one 5 ms slice of its own (break-it S2-R5).


def _workload(loops):
    """Python work shaped like an operator's (attribute, dict and list traffic), for ``machine_factor``."""
    table, total = {}, 0.0
    for index in range(loops):
        key = index & 1023
        table[key] = table.get(key, 0.0) + index * 0.5
        total += table[key] if index % 3 else -table[key]
    return total


def _machine(clock=time.perf_counter, work=_workload, loops=PROBE_LOOPS):
    """``workload_seconds`` and ``machine_factor``, the clock and the workload bound here when the module loads
    (before any script runs), never looked up later and never cached: a script that rebinds the module's names
    reaches neither, and a machine that slows down is measured slow at its next call (break-it S1-R4)."""

    def seconds():
        """The median of three runs of the workload, the thread switch interval short while they run: this machine's
        Python speed now, as the operator's Python work would see it, one scheduling blip aside."""
        interval = sys.getswitchinterval()
        sys.setswitchinterval(min(interval, PROBE_SWITCH_S))
        try:
            runs = []
            for _ in range(3):
                started = clock()
                work(loops)
                runs.append(clock() - started)
        finally:
            sys.setswitchinterval(interval)
        return sorted(runs)[1]

    def factor(reference_seconds):
        """(this machine's Python time relative to the fit machine's, the probe's seconds), measured at this call;
        never under 0.25, so a fast machine is never assumed four times faster than seen."""
        measured = seconds()
        return max(0.25, measured / reference_seconds), 3 * measured
    return seconds, factor


workload_seconds, machine_factor = _machine()


class DeadlinePassed(RuntimeError):
    """A wrapped call ran past its margin times its prediction (``frame_check``): the runner discards the stage."""


def _deadlines(clock=time.perf_counter):
    """``deadline``, ``frame_check`` and ``passed``, their state held in this closure (break-it S1-R5)."""
    state = {"until": None, "allowed": 0.0, "started": 0.0, "passed": None}

    @contextlib.contextmanager
    def deadline(seconds):
        """While the runner's call runs: ``frame_check`` raises once ``seconds`` have passed (None: no deadline, as
        for a call from the operator's menu or the bench grid)."""
        started = clock()
        state.update(until=None if seconds is None else started + seconds, allowed=seconds or 0.0, started=started,
                     passed=None)
        try:
            yield
        finally:
            state["until"] = None

    def frame_check():
        """Each stepping loop calls this once per frame; past the deadline it raises ``DeadlinePassed``."""
        until = state["until"]
        if until is not None:
            now = clock()
            if now > until:
                state["passed"] = now - state["started"]
                raise DeadlinePassed("ran %.2f s, past the %.2f s its prediction allowed"
                                     % (state["passed"], state["allowed"]))

    def passed():
        """Seconds the last call had run when ``frame_check`` stopped it, else None."""
        return state["passed"]
    return deadline, frame_check, passed


deadline, frame_check, passed = _deadlines()


def stepped_frames(context, objects):
    """The first, middle and last frame of the range the call steps: every animation the staged ``objects`` play (their
    actions and NLA strips), the scene's current frame when none plays."""
    starts, ends = [], []
    for obj in objects:
        data = getattr(obj, "animation_data", None)
        if data is None:
            continue
        if data.action is not None:
            start, end = data.action.frame_range
            starts.append(start)
            ends.append(end)
        for track in data.nla_tracks:
            for strip in track.strips:
                starts.append(strip.frame_start)
                ends.append(strip.frame_end)
    if not starts:
        return [context.scene.frame_current]
    first, last = int(round(min(starts))), int(round(max(ends)))
    return sorted({first, (first + last) // 2, last})


def timed(function, *args, **kwargs):
    """(result, seconds) of one call."""
    started = time.perf_counter()
    result = function(*args, **kwargs)
    return result, time.perf_counter() - started


def evaluation_seconds(context, steps_frames, objects=(), frames=None):
    """(the slowest timed evaluation of the stage, every evaluation here together). Every one of ``objects`` (the
    staged ones) is tagged first, as the call's own writes tag what it writes. A kind that steps frames is timed as it
    runs (``frame_set``, frame handlers included) at each of ``frames`` (``stepped_frames``), then set back to the
    current frame; one that does not is timed twice with the depsgraph evaluated, so no frame handler runs that the
    call itself would not run."""
    scene = context.scene
    frame = scene.frame_current
    worst = total = 0.0
    samples = list(frames or [frame]) if steps_frames else [None, None]
    if len(samples) < 2:   # One frame: timed twice, the slower counting (a first evaluation can be the faster).
        samples *= 2
    for sample in samples:
        for obj in objects:
            obj.update_tag()
        started = time.perf_counter()
        if steps_frames:
            scene.frame_set(sample)
        else:
            context.view_layer.depsgraph.update()
        elapsed = time.perf_counter() - started
        worst, total = max(worst, elapsed), total + elapsed
    if steps_frames and scene.frame_current != frame:
        started = time.perf_counter()
        scene.frame_set(frame)
        total += time.perf_counter() - started
    return worst, total


def _terms(cost, work, live, factor):
    """(around, stepped, own) seconds: what the runner does around the call, the stepped frames' evaluations and the
    operator's own Python work."""
    bones, frames = work["bones"], work.get("frames", 0)
    after = 2 if frames else 1   # The evaluation after the call, and the frame set back when it stepped any.
    # The two claims after the boundary (after the call, after the last snapshot), each priced as measured there.
    around = (2 * live["snapshot"] + 2 * live["ids"] + live.get("walk", 0.0) + live.get("timing", 0.0) + after * live["evaluation"]
              + live.get("residency", 0.0) + live.get("probe", 0.0) + live.get("declared", 0.0))
    stepped = live["evaluation"] * frames
    own = factor * (cost["fixed"] + cost["per_bone"] * bones + cost["per_frame"] * frames
                    + cost["per_bone_frame"] * bones * frames)
    return around, stepped, own


def predict(cost, work, live, factor):
    """Seconds: ``cost`` the declaration's calibrated terms, ``work`` {"bones", "frames"} (frames counting every pass),
    ``live`` {"snapshot", "ids", "evaluation"} measured now (and "timing", "residency", "probe" where measured),
    ``factor`` this machine's ``machine_factor``."""
    return sum(_terms(cost, work, live, factor))


def terms(cost, work, live, factor):
    """The prediction's parts, for the refusal and the read-back (what the agent and the bench see)."""
    around, stepped, own = _terms(cost, work, live, factor)
    found = {"around_s": round(around, 4), "frames_s": round(stepped, 4), "operator_s": round(own, 4),
             "machine_factor": round(factor, 3)}
    found.update(("%s_s" % name, round(value, 4)) for name, value in live.items())
    return found


def admit(item, measured, live, spent):
    """The prediction's parts when its margin times it fits what this program's turn has left after the ``spent``
    seconds of every operation before it (native ones included: ``program_objects`` sums them); else a refusal
    naming every term. ``live`` holds this stage's evaluation, ID scan and snapshot times, measured just now."""
    from .wrapped_op_budget import TURN_BUDGET_S
    cost = item.get("cost")
    live = dict(live)
    if cost is None:   # A kind no lane has calibrated (none is enabled): its share of its bound, plus the runner's.
        margin = MIN_MARGIN
        share = max(measured[name] / limit for name, limit in item["input_bound"].items())
        predicted = share * TURN_BUDGET_S / margin + sum(_terms(
            {"fixed": 0.0, "per_bone": 0.0, "per_frame": 0.0, "per_bone_frame": 0.0}, measured, live, 0.0))
        parts = {"share_of_bound": round(share, 4)}
    else:
        margin = max(MIN_MARGIN, cost.get("margin", MIN_MARGIN))
        factor, live["probe"] = machine_factor(cost["reference_s"])
        predicted = predict(cost, measured, live, factor)
        parts = terms(cost, measured, live, factor)
    spent, needed = float(spent), margin * predicted
    parts.update(predicted_s=round(predicted, 4), margin=margin, spent_s=round(spent, 4),
                 predicted_exact_s=predicted)   # Unrounded, for the receipt's ran_ratio (r8 S3).
    if needed > TURN_BUDGET_S:   # Too long alone: no program of its own would take it either (break-it N3-R4).
        levers = list(item.get("levers", ()))
        advice = ("start the same work as a %s job (angelo_job_start)" % item["job_kind"] if item.get("job_kind") else
                  "make the input smaller (%s), or run it from its menu" % ", ".join(levers) if levers else
                  "run it on a smaller rig or a shorter clip, or from its menu")
        _refuse("%s on this stage needs about %.1f s with its margin, more than one turn runs within %g s: %s"
                % (item["kind"], needed, TURN_BUDGET_S, advice), "LIMIT_EXCEEDED", "TURN_BUDGET",
                limit="turn_budget", measured=dict(measured), job_kind=item.get("job_kind"), **parts)
    if spent + needed > TURN_BUDGET_S:
        _refuse("this program's operations together run past one turn (%g s): %.1f s are spent and this %s needs "
                "%.1f s with its margin; it fits in a program of its own" % (TURN_BUDGET_S, spent, item["kind"],
                                                                             needed),
                "LIMIT_EXCEEDED", "PROGRAM_BUDGET", limit="program_budget", **parts)
    return parts


def deadline_seconds(timing, spent):
    """How long a running call may take before it is stopped (break-it r6 S3): its margin times its prediction, or its
    prediction plus a fixed share of the turn budget when that is more (a short call's margin is milliseconds, which a
    garbage collection, a page fault or a busy machine exceeds), never past what the turn has left after ``spent``.
    The same rule for every kind: the deadline protects the turn, and admission still plans on the margin alone.
    None when admission was lifted (the bench grid)."""
    from .wrapped_op_budget import TURN_BUDGET_S
    predicted, margin = timing.get("predicted_s"), timing.get("margin")
    if predicted is None or margin is None:
        return None
    return min(TURN_BUDGET_S - float(spent), max(margin * predicted, predicted + SLACK_SHARE * TURN_BUDGET_S))


def _refuse(message, code, reason, **details):
    from .refusal_codes import RefusalError
    error = RefusalError(message, code=code, details=dict(details, reason=reason))
    error.partial_changes_possible = False   # On the stage only: nothing reaches the scene.
    raise error


COST_TERMS = ("fixed", "per_bone", "per_frame", "per_bone_frame", "reference_s", "margin")
BOUND_TERMS = frozenset({"bones", "frames", "constraints"})


def check_cost(declaration):
    """Refuse a declaration whose cost is not the calibrated shape (registration calls this). A kind with a cost
    counts its work as ``measure`` -> {"bones", "frames", "constraints"} and bounds it by the grid's largest cell
    (``input_bound``)."""
    cost = declaration.get("cost")
    if cost is None:
        return
    kind = declaration.get("kind")
    if not isinstance(cost, dict) or set(cost) != set(COST_TERMS):
        raise ValueError("%s: cost is {%s}" % (kind, ", ".join(COST_TERMS)))
    for name in COST_TERMS:
        if type(cost[name]) is not float or not cost[name] >= 0:
            raise ValueError("%s: cost %s is a measured number of seconds" % (kind, name))
    if not cost["reference_s"] > 0:
        raise ValueError("%s: cost reference_s is the fit machine's workload time" % kind)
    if not cost["margin"] >= MIN_MARGIN:
        raise ValueError("%s: cost margin is the fit's worst held-out ratio, at least %g" % (kind, MIN_MARGIN))
    bound = set(declaration.get("input_bound") or ())
    if not {"bones", "constraints"} <= bound <= BOUND_TERMS or not callable(declaration.get("measure")):
        raise ValueError("%s: a kind with a cost measures {bones, frames, constraints} and bounds them by the grid's "
                         "largest cell (frames only when it steps any)" % kind)
