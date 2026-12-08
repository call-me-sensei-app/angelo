# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The time grid of the enabled wrapped kinds (doc/angelo/wrapped_ops.rst, "Time"; wrapped_op_cost).

Every axis an operation's time grows with is varied (break-it M1-R3, S1-R3), not one fitted to one rig:

* **bones**: humanoids with Angelo's IK controls, padded with role-less bones (as fingers and twist bones are) to each
  size in ``BONES``; retarget's source and target both that size, so its summed bones double;
* **roles** (retarget): the 22 of the core humanoid, or every role the layout mapper pairs (``FULL_ROLES``: fingers,
  an upper chest, eyes, a jaw: 55, every role but Root, which the mapper never assigns; each cell records its
  ``pairs``), as production rigs pair 52 or more (break-it S3-R5);
* **frames**, dense (every deforming bone keyed on every frame) and sparse (two keys per curve, far apart), for the
  bakes;
* **constraints** (``STACKS``): the rig a kind writes with no constraints, with Angelo's IK controls (the default), or
  heavy (every padding bone copying, limiting and tracking its grandparent, and one IK of unlimited chain length to a
  goal bone): a retarget's target, the root-motion rig, the posed rig (break-it M1-R4);
* **a heavy stage** (Pose Body with a 300-bone rig and three 100 x 100 grids skinned to it in the program's read set) and
  **a large file**
  (``MAIN_IDS`` extra datablocks the runner's ID scans walk), for every kind.

Each cell gets one untimed warm-up and ``--trials`` (default 20, ``wrapped_op_budget.MIN_TRIALS``) timed runs of the
program to ready-to-commit, declined after each so every trial starts from the same scene. For every trial it records
the operation's own seconds (``wrapped_op_runner.run``), the live terms the runner measured before admitting it
(snapshot, ID scan, stage evaluation, timing, residency), the counted work (``measure``: bones, frames,
constraints), this machine's ``wrapped_op_cost.workload_seconds`` at that moment, the VM's steal time (Linux) and the load average where the
system has one; each cell keeps its warm-up (the run's first is the process's cold first call). The report records
the commit (``--commit``), the start and end times, and the workload at both ends: test_native_wrapped_op_cost
refuses a run whose machine was busy (``wrapped_cost_fit.contended``: a streak of slowed trials, or too many). Admission and the grid limits are lifted for the run, so the grid measures past
them. A row of growing frames stops after the first cell whose p95 passes the turn budget; a cell whose warm-up alone
takes twice the turn is that one run (``over_budget_warmup``: refused on any machine); a rig no program can bind is
recorded as ``unbindable``. ``wrapped_cost_fit.py`` turns the result files of the fit machines (``wrapped_cost_fit.PLATFORMS``) into each
kind's ``cost`` and ``input_bound`` (rigging_wrapped_ops.COSTS); test_native_wrapped_op_cost recomputes them.

Run in a quiet slot: ``Angelo --background --factory-startup --disable-autoexec --python
benchmark_blender_wrapped_op_bounds.py -- --platform mac1|windows|linux [--trials N] [--kinds a,b] [--quick]``.
No account, provider or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import json
import math
import platform
import statistics
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-op-bounds"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import (native_programs as native, scene_queries as queries, wrapped_op_cost,  # noqa: E402
                          wrapped_op_runner)
from angelo_agent.action_schema_types import MAX_EVALUATED_BONES  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from angelo_agent.wrapped_op_budget import MIN_TRIALS, TURN_BUDGET_S, p95  # noqa: E402
from qa_humanoid import humanoid  # noqa: E402
from angelo_agent import skeleton_profiles  # noqa: E402
from angelo_agent.game_rig import role_map  # noqa: E402
import wrapped_ops_qa as qa  # noqa: E402

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def _arg(name, default):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


PLATFORM = _arg("--platform", "unnamed")
TRIALS = int(_arg("--trials", MIN_TRIALS))
KINDS = _arg("--kinds", "rig_retarget,root_motion_extract,body_pose").split(",")
QUICK = "--quick" in ARGS   # A smoke of every axis at its smallest sizes (never a fit input).
BONES = (0, 54, 256, "cap") if not QUICK else (0, 54)   # Added to the humanoid with IK controls; "cap": up to the
# armature cap (MAX_EVALUATED_BONES) exactly, so the bound the grid sets is the cap the runner admits.
COMMIT = _arg("--commit", "unrecorded")
STACKS = ("none", "heavy") if not QUICK else ("heavy",)   # Besides the default (IK controls) on every cell.
DENSE = (5, 50, 200) if not QUICK else (5,)            # Frames with every deforming bone keyed on every frame.
SPARSE = (500, 2000) if not QUICK else (500,)          # Frames between a curve's only two keys.
MAIN_IDS = 20000                                       # Extra datablocks in the large-file cell.
HEAVY_MESHES, HEAVY_GRID, HEAVY_BONES = 3, 100, 254  # The heavy stage: three skinned 100 x 100 grids on a 300-bone
# rig beside the posed one, as heavy as the program's bind budget allows (each grid's fingerprint charges about 360,000
# items and its closure the rig's again; more is refused before any operation runs, MAX_FINGERPRINT_ITEMS).
ROLES = ["Root", "Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
FULL_ROLES = [role for role, _parent in skeleton_profiles.ROLES]   # Every role the mapper pairs (the roles axis).
window = bpy.context.window_manager.windows[0]
RECORD = []   # One row per wrapped call: the live terms and work admission saw, and the operation's seconds.


class Unbindable(Exception):
    """The program cannot bind this rig at all: its exact revision is over the observation budget."""


def recording_admit(item, measured, live, spent):
    """Admission lifted for the grid: what the runner measured is recorded, nothing is refused."""
    RECORD.append({"live": dict(live), "work": dict(measured), "spent": spent})
    return {}


def timed_run(*args, **kwargs):
    started = time.perf_counter()
    try:
        return _run(*args, **kwargs)
    finally:
        RECORD[-1]["operation_s"] = time.perf_counter() - started


_run = wrapped_op_runner.run
wrapped_op_cost.admit = recording_admit
wrapped_op_runner.run = timed_run   # The kernel dispatch reads the module attribute at each call.


_BASE = {}


def padding(bones, full=False):
    """``bones`` extra bones, or for "cap" as many as bring the rig (with its controls) to the armature cap."""
    if bones != "cap":
        return bones
    if full not in _BASE:   # The rig's own bone count, measured once on a probe of the same build.
        probe = rig("Probe", 0, -4.0, roles="full" if full else "core")
        _BASE[full] = len(probe.data.bones)
        data = probe.data
        bpy.data.objects.remove(probe)
        bpy.data.armatures.remove(data)
    return MAX_EVALUATED_BONES - _BASE[full]


def rig(name, bones, x, controls=True, stack="controls", roles="core"):
    """A humanoid with Angelo's IK controls (unless ``controls`` is False, or ``stack`` is "none"), padded with
    ``bones`` role-less, non-deforming chain bones (as fingers and twist bones are); "cap" pads it to the armature
    cap. A "heavy" stack adds a goal bone and constrains every padding bone (``constrain``). ``roles`` "full" gives it
    every role the mapper pairs (FULL_ROLES: fingers, an upper chest, eyes, a jaw), "core" the 22 of ROLES."""
    from angelo_agent import ik_controls
    full = roles == "full"
    bones = padding(bones, full) - (1 if stack == "heavy" else 0)
    controls = controls and stack != "none"
    obj = humanoid(name, {role: name + "_" + role for role in (FULL_ROLES if full else ROLES)}, 1.8, 0,
                   clavicles=True, root=True, full=full)
    obj.location.x = x
    window.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    edit = obj.data.edit_bones
    parent = edit[name + "_Chest"]
    for index in range(bones):
        bone = edit.new("%s_extra_%04d" % (name, index))
        bone.head = parent.tail
        bone.tail = parent.tail + (parent.tail - parent.head).normalized() * 0.01
        bone.parent, bone.use_deform = parent, False
        parent = bone if index % 16 else edit[name + "_Chest"]
    if stack == "heavy":
        goal = edit.new("%s_goal" % name)
        goal.head, goal.tail, goal.use_deform = (0.5, -0.5, 1.0), (0.5, -0.5, 1.1), False
    bpy.ops.object.mode_set(mode='OBJECT')
    if controls:
        ik_controls.add_ik_controls(obj)
    if stack == "heavy":
        constrain(obj, name)
    window.view_layer.update()
    return obj


def constrain(obj, name):
    """Every padding bone copies, limits and tracks its grandparent (an ancestor: no dependency cycle), and the last
    one solves an IK of unlimited chain length to the goal bone."""
    padding_bones = [bone for bone in obj.pose.bones if "_extra_" in bone.name]
    for bone in padding_bones:
        anchor = bone.parent.parent if bone.parent is not None and bone.parent.parent is not None else bone.parent
        if anchor is None:
            continue
        copy = bone.constraints.new("COPY_ROTATION")
        copy.target, copy.subtarget, copy.influence, copy.mix_mode = obj, anchor.name, 0.2, "ADD"
        bone.constraints.new("LIMIT_ROTATION").use_limit_x = True
        track = bone.constraints.new("DAMPED_TRACK")
        track.target, track.subtarget, track.influence = obj, anchor.name, 0.1
    if padding_bones:
        ik = padding_bones[-1].constraints.new("IK")
        ik.target, ik.subtarget, ik.chain_count, ik.iterations = obj, name + "_goal", 0, 500


def animate(obj, frames, sparse):
    """Every deforming bone keyed: on every frame (dense), or at its first and last frame only (sparse)."""
    action = bpy.data.actions.new(obj.name + " Keys")
    obj.animation_data_create().action = action
    for bone in obj.pose.bones:
        if bone.bone.use_deform:
            bone.rotation_mode = 'XYZ'
            bone.keyframe_insert("rotation_euler", frame=1)
    times = [1, frames] if sparse else range(1, frames + 1)
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in bag.fcurves:
                    points = curve.keyframe_points
                    points.add(len(times) - len(points))
                    values = []
                    for index, frame in enumerate(times):
                        values += [float(frame), 0.2 * math.sin(index * 0.3 + curve.array_index)]
                    points.foreach_set("co", values)
                    curve.update()
    window.view_layer.update()
    return obj


def heavy(rig_obj):
    """Skinned meshes on ``rig_obj``: what a program's read set may hold beside the posed rig."""
    meshes = []
    for index in range(HEAVY_MESHES):
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=HEAVY_GRID, y_subdivisions=HEAVY_GRID, size=1.0,
                                        location=(index, 2, 1))
        mesh = bpy.context.object
        mesh.modifiers.new("Armature", "ARMATURE").object = rig_obj
        meshes.append(mesh)
    return meshes


def clear():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for collection in (bpy.data.actions, bpy.data.armatures, bpy.data.meshes):
        for block in list(collection):
            if block.users == 0 or block.name.startswith("QA Main "):   # The large-file cell's, kept by fake users.
                collection.remove(block)
    queries.invalidate()


def load():
    return os.getloadavg()[0] if hasattr(os, "getloadavg") else None


def steal():
    """Seconds of CPU time the hypervisor took from this VM so far (Linux /proc/stat), else None (break-it S2-R5)."""
    try:
        fields = Path("/proc/stat").read_text().split("\n", 1)[0].split()
        return int(fields[8]) / os.sysconf("SC_CLK_TCK")
    except (OSError, IndexError, ValueError):
        return None


def pairs(writes, reads):
    """The retarget's paired roles: every role both rigs map (retarget.py pairs by role), else None."""
    if len(writes) != 1 or len(reads) != 1 or reads[0].type != "ARMATURE":
        return None
    target, source = role_map(writes[0])[0], role_map(reads[0])[0]
    return len(set(target) & set(source) & set(skeleton_profiles.ROLE_PARENT))


def trial(operations, writes, reads):
    for obj in writes + reads:
        try:
            queries.object_revision(window, obj)
        except Exception as error:   # noqa: BLE001  A rig no typed program can bind (the observation budget).
            raise Unbindable(str(error)) from None
    entry = lambda obj: {"handle": queries.object_handle(obj), "revision": queries.object_revision(window, obj)}
    arguments = validate_call("angelo_scene_program", {"mode": "APPLY", "operations": operations,
                                                       "read_set": [entry(o) for o in reads],
                                                       "write_set": [entry(o) for o in writes]})
    before, stolen = len(RECORD), steal()
    job = native.begin(window, "angelo_scene_program", arguments)
    for _ in range(4000):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            break
    job.cancel()   # Declined: the next trial starts from the same scene.
    if not result.get("ready_to_commit") and len(RECORD) == before:   # The program refused before the operation.
        raise Unbindable("the program refused it: %s" % result.get("error"))
    if not result.get("ready_to_commit") or len(RECORD) != before + 1:
        raise AssertionError("did not stage: %s" % result.get("error"))
    after = steal()
    RECORD[-1].update(workload_s=wrapped_op_cost.workload_seconds(), load=load(), at=time.time(),
                      steal_s=None if stolen is None or after is None else round(after - stolen, 4))
    return RECORD[-1]


def cell(report, kind, name, build):
    """One grid cell: ``build()`` -> (operations, writes, reads); a warm-up, then the timed trials."""
    clear()
    try:
        operations, writes, reads = build()
        paired = pairs(writes, reads) if kind == "rig_retarget" else None
        warm = trial(operations, writes, reads)   # Untimed warm-up.
        if warm["operation_s"] > 2 * TURN_BUDGET_S:
            # Refused at any machine speed: its one run is the cell (a constraint the fit covers), not 20 more.
            report["cells"].setdefault(kind, []).append({"cell": name, "trials": [warm], "over_budget_warmup": True,
                                                         "warmup": warm, "pairs": paired})
            print("ANGELO_WRAPPED_GRID", kind, name, json.dumps(warm["work"]), "warm-up", round(warm["operation_s"], 3),
                  flush=True)
            return warm["operation_s"]
        rows = [trial(operations, writes, reads) for _ in range(TRIALS)]
    except Unbindable as error:
        report["unbindable"].setdefault(kind, []).append({"cell": name, "why": str(error)[:300]})
        print("ANGELO_WRAPPED_GRID", kind, name, "unbindable", flush=True)
        return None
    report["cells"].setdefault(kind, []).append({"cell": name, "trials": rows, "warmup": warm, "pairs": paired})
    worst = p95([row["operation_s"] for row in rows])
    print("ANGELO_WRAPPED_GRID", kind, name, json.dumps(rows[0]["work"]), round(worst, 3), flush=True)
    return worst


def bake(kind, bones, frames, sparse, extra_ids=0, stack="controls", roles="core"):
    def build():   # The rig the kind writes carries ``stack``: the target, or the root-motion rig.
        source = animate(rig("Src", bones, 0.0, stack=stack if kind != "rig_retarget" else "controls", roles=roles),
                         frames, sparse)
        if extra_ids:
            for index in range(extra_ids):
                bpy.data.meshes.new("QA Main %05d" % index).use_fake_user = True
        if kind == "rig_retarget":
            target = rig("Dst", bones, 3.0, stack=stack, roles=roles)
            operation = {"kind": kind, "target": qa.handle(target), "parameters": {"source": qa.handle(source)}}
            return [operation], [target], [source]
        operation = {"kind": kind, "target": qa.handle(source), "parameters": {"mode": "IN_PLACE"}}
        return [operation], [source], []
    return build


def pose(bones, heavy_stage=False, extra_ids=0, stack="controls"):
    def build():
        obj = rig("Posed", bones, 0.0, stack="controls" if stack == "none" else stack)   # Pose Body needs its controls.
        if len(obj.data.bones) > MAX_EVALUATED_BONES:
            raise Unbindable("over the armature cap")
        reads = []
        if heavy_stage:   # Skinned meshes on another rig beside the posed one (on a constrained rig they cannot bind).
            other = rig("Big", HEAVY_BONES, 4.0, controls=False)
            reads = [other] + heavy(other)
        for index in range(extra_ids):
            bpy.data.meshes.new("QA Main %05d" % index).use_fake_user = True
        hand = obj.matrix_world @ obj.pose.bones["Posed_RightHand"].head
        operation = {"kind": "body_pose", "target": qa.handle(obj), "parameters": {
            "targets": ["RIGHT_HAND"], "right_hand": [hand.x + 0.1, hand.y - 0.3, hand.z - 0.3]}}
        return [operation], [obj], reads
    return build


def measure(report):
    for kind in KINDS:
        if kind == "body_pose":
            for bones in BONES:
                cell(report, kind, "bones=%s" % bones, pose(bones))
            for bones in BONES[1:]:   # From the smallest padded rig: larger heavy rigs may not bind at all.
                cell(report, kind, "bones=%s stack=heavy" % bones, pose(bones, stack="heavy"))
            cell(report, kind, "heavy_stage", pose(54, heavy_stage=True))
            cell(report, kind, "large_main", pose(54, extra_ids=MAIN_IDS))
            continue
        for bones in BONES:
            for sparse, row in ((False, DENSE), (True, SPARSE)):
                for frames in row:
                    worst = cell(report, kind, "bones=%s %s=%d" % (bones, "sparse" if sparse else "dense", frames),
                                 bake(kind, bones, frames, sparse))
                    if worst is None or worst > TURN_BUDGET_S:
                        break   # A larger clip of this rig only takes longer.
        for stack in STACKS:   # The written rig's constraints, from the smallest padded rig up, dense and sparse
            # (a program may not bind the heavier rigs at all: original_state_work_budget, recorded as unbindable).
            for bones in BONES[1:]:
                for sparse, frames in ((False, DENSE[min(1, len(DENSE) - 1)]), (True, SPARSE[0])):
                    cell(report, kind, "bones=%s %s=%d stack=%s" % (bones, "sparse" if sparse else "dense", frames,
                                                                    stack), bake(kind, bones, frames, sparse,
                                                                                 stack=stack))
        if kind == "rig_retarget":   # Every role paired (break-it S3-R5): the per-pair work at its most.
            for bones in (BONES[0], BONES[-1]):
                for sparse, frames in ((False, DENSE[min(1, len(DENSE) - 1)]), (True, SPARSE[0])):
                    cell(report, kind, "bones=%s %s=%d roles=full" % (bones, "sparse" if sparse else "dense",
                                                                       frames),
                         bake(kind, bones, frames, sparse, roles="full"))
        cell(report, kind, "large_main", bake(kind, 54, 50, False, extra_ids=MAIN_IDS))


def main():
    report = {"platform": PLATFORM, "machine": platform.platform(), "processor": platform.processor(),
              "build": bpy.app.version_string, "binary": Path(bpy.app.binary_path).name, "budget_s": TURN_BUDGET_S,
              "commit": COMMIT, "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "load": load(),
              "trials_per_cell": TRIALS, "quick": QUICK, "cells": {}, "unbindable": {},
              "workload_s": [wrapped_op_cost.workload_seconds()]}
    try:
        with contextlib.ExitStack() as lifted:
            for kind in KINDS:   # The grid measures past the limits it is there to set.
                lifted.enter_context(qa.declared(kind, lambda item: item.update(
                    input_bound={key: 10 ** 9 for key in item["input_bound"]})))
            measure(report)
        report["success"] = True
    except Exception:
        report["error"] = traceback.format_exc()
        report["success"] = False
    report["workload_s"].append(wrapped_op_cost.workload_seconds())
    report["ended"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report["workload_median_s"] = statistics.median(report["workload_s"])
    (OUT / ("wrapped-op-grid-%s.json" % PLATFORM)).write_text(json.dumps(report, indent=1))
    sys.exit(0 if report["success"] else 1)


main()
