# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Body keeps 2.3.0 release R1's result on every case its reviews raised, unless the change is deliberate and stated.

Each case of ``qa_pose_cases`` (mixed FK/IK scale, an inactive FK chain switched in (its stretch or width), Range of
Motion through the IK snap, untargeted limbs (a hips lift a Copy Location holds back included), Euler windings across
keys, an Inherit Scale None roll, an Aligned-inherit forearm, a Fix Shear forearm under a separate head control (both
large and sub-tolerance width, multi-goal floor, and stretched untargeted arm), an unmapped elbow helper with Inherit
Rotation off, an unrelated Head Inherit Scale None (unit or scaled Neck, stay-put and nonzero reach), a Root or a
Spine a Copy Scale sizes (from an Empty or a bone), a Root held to a world orientation, unpinned IK feet under lowered
hips, sheared hips, Local-space and control-driven pelvises (a torso control above a pelvis offset one, also above a
Super Copy deform spine), a mirrored wrist) is built and posed here, and what a person sees (every listed bone's
evaluated world matrix and own channels) must equal R1's to 2e-4, as recorded by running this same suite on the signed
R1 build (7cb3a85ccff) with ``ANGELO_POSE_R1_RECORD=<file>`` (or a file ``RECORD`` in ``ANGELO_QA_DIR`` naming it):
``body_pose_r1_baseline.json``. A case where Pose Body
deliberately differs from R1 is listed in ``DELIBERATE`` with the reason and the property it must hold instead, and in
doc/angelo/rigging.rst ("Where Pose Body differs from 2.3.0's release R1"). The orchestrator's rule (12-04): every
later round keeps this suite green.

Run through ``run_native_suites.py --include test_blender_body_pose_r1``; check ``body-pose-r1.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-body-pose-r1-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
import qa_pose_cases  # noqa: E402

REPORT = OUT / "body-pose-r1.json"
BASELINE = Path(__file__).resolve().parent / "body_pose_r1_baseline.json"
TOLERANCE = 2e-4
LIFT = (0.0, 0.0, 0.01)   # qa_pose_cases.lift, in world space.


def _close(a, b):
    return all(abs(x - y) <= TOLERANCE for x, y in zip(a, b))


def _bones(got):
    return {name: seen for name, seen in got.items() if isinstance(seen, dict)}


def kept_axes(got, *bones):
    """Each of ``bones`` (every listed bone when none are named) looks turned and sized as before the pose: its
    evaluated world 3x3 is the one it had."""
    found = _bones(got)
    return all(_close([w for k, w in enumerate(found[n]["world"]) if k % 4 != 3],
                      [w for k, w in enumerate(found[n]["world_before"]) if k % 4 != 3]) for n in bones or found)


def moved_by(got, by, *bones):
    """Each of ``bones`` (every listed bone when none are named) moved by exactly ``by`` in the world."""
    found = _bones(got)
    return all(_close([found[n]["world"][k] - found[n]["world_before"][k] for k in (3, 7, 11)], by)
               for n in bones or found)


def nearer(got, bone, by):
    """``bone`` ended nearer the spot ``by`` from where it was than it started."""
    seen = _bones(got)[bone]
    moved = [seen["world"][k] - seen["world_before"][k] for k in (3, 7, 11)]
    return sum((m - b) ** 2 for m, b in zip(moved, by)) < sum(b * b for b in by)


def moved_within(got, bone, distance):
    """``bone`` moved no farther than ``distance`` in the world (it was asked to stay)."""
    seen = _bones(got)[bone]
    return sum((seen["world"][k] - seen["world_before"][k]) ** 2 for k in (3, 7, 11)) <= distance ** 2


def named(got, role):
    return next(name for name in _bones(got) if name.endswith("_" + role))


# case -> (why Pose Body differs from R1 here on purpose, the property it must hold instead). Each is listed in
# doc/angelo/rigging.rst, "Where Pose Body differs from 2.2.0's release R1".
DELIBERATE = {
    "control_scaled_parent": (
        "R1 placed a pelvis control by its rest offset, so a 1 cm lift under a parent scaled (2, 1, 1) changed the "
        "hips' size and turn (Codex r12); Pose Body moves the control by the hips' own change",
        lambda got, _r1: kept_axes(got) and moved_by(got, LIFT, named(got, "Hips"), named(got, "C"))
        and (moved_by(got, LIFT, named(got, "P")) or moved_by(got, (0.0, 0.0, 0.0), named(got, "P")))),
    "local_parent_frames": (
        "R1 maps a Local-space control by its rest offset alone, so a control under a parent scaled 2 moved the hips "
        "half the asked distance (Codex r16 SHOULD); Pose Body converts through both bones' evaluated frames",
        lambda got, _r1: kept_axes(got) and got.get("reach", 1.0) < 1e-4),
    "remove_shear_and_mirror": (
        "a stated limit, as in R1: R1's control discovery (kept) takes the pelvis control's scaled parent for the "
        "Spine's control, so a hips-only lift turns that parent and the pelvis loses the size Remove Target Shear "
        "gives it, in R1 too; Pose Body's result is R1's to 1e-3 (it writes the hips whole, R1 turned them)",
        lambda got, r1: not differences(r1, got, tolerance=1e-3)),
    "local_copy_torso_turn": (
        "R1 placed a Local-to-Local pelvis control by its rest offset before the torso above it turned, so the hips "
        "asked to stay moved 4.8 mm (Codex r22); Pose Body converts it when it is written, against the torso as "
        "written, and the hips stay within the solve's tolerance while the torso turns the head toward its target",
        lambda got, _r1: got.get("hips_off", 1.0) < 1e-3 * qa_pose_cases.HEIGHT
        and got.get("torso_degrees", 0.0) > 0.5 and got.get("head_closer", 0.0) > 0.5 * 0.0894 * qa_pose_cases.HEIGHT),
    "shear_turn": (
        "R1 wrote the hips' turn normalized against a sheared frame, so their own scale drifted 0.2% and the foot slid "
        "13 mm sideways and turned (Codex r11); Pose Body turns the hips in their own channel frame, keeps their own "
        "scale and the foot's look. The foot still stops short of a 1 cm lift here: the solver works in world space, so "
        "a link turned across the stretched axis changes length (the stated limit, rigging.rst; the miss is reported, "
        "test_blender_body_pose's audit_inherited_shear_kept_under_a_turn)",
        lambda got, _r1: _close(_bones(got)[named(got, "Hips")]["scale"], (1.0, 1.0, 1.0))
        and moved_within(got, named(got, "Hips"), 1e-3 * qa_pose_cases.HEIGHT)   # Its own target: where it was.
        and kept_axes(got, named(got, "LeftFoot")) and nearer(got, named(got, "LeftFoot"), LIFT)),
    "shear_uniform": (
        "R1 re-wrote the spine as a unit-size turn, so hips asked to stay where they are under a Root scaled (2, 1, 1) "
        "changed the spine's look (Codex r9/r10); Pose Body leaves every bone as it was",
        lambda got, _r1: kept_axes(got) and moved_by(got, (0.0, 0.0, 0.0))),
    "head_inherit_none": (
        "R1 wrote unit-size turns on Spine, shrinking the 1.25 torso to 1.0 and dropping the Head 9 cm on a 1 cm hips "
        "lift; scoping inheritance checks to the targeted chain keeps every bone's size and lifts all three by 1 cm",
        lambda got, _r1: kept_axes(got) and moved_by(got, LIFT)),
    "unrelated_head_inherit_none": (
        "R1 clears the right upper arm's (1, 1.25, 1) stretch and pulls an already-on-target wrist 14 cm off; an "
        "unrelated Head set to Inherit Scale None under a unit-scale Neck is outside the wrist's chain, so Pose Body "
        "keeps the stretched arm and holds the wrist (Codex r25 MUST)",
        lambda got, _r1: kept_axes(got) and moved_by(got, (0.0, 0.0, 0.0)) and got.get("reach", 1.0) < 1e-4),
    "unrelated_scaled_neck": (
        "R1 clears both the right upper arm's (1, 1.25, 1) stretch (pulling the wrist 14 cm off) and the unrelated "
        "Neck's (1.25, 1, 1) scale; scoping current and planned inheritance checks to the reached limb and its "
        "ancestors holds the wrist and preserves every channel on both branches (Codex r26 MUST 1)",
        lambda got, _r1: got.get("done") == ["FINISHED"] and kept_axes(got) and moved_by(got, (0.0, 0.0, 0.0))
        and got.get("reach", 1.0) < 1e-4
        and _close(_bones(got)[named(got, "Neck")]["scale"], (1.25, 1.0, 1.0))
        and _close(_bones(got)[named(got, "RightUpperArm")]["scale"], (1.0, 1.25, 1.0))),
    "unrelated_scaled_neck_reach": (
        "R1 clears the stretched right arm and misses the nonzero wrist target by 13.5 cm while also clearing the "
        "unrelated Neck's (1.25, 1, 1) scale; Pose Body finishes, reaches the moved endpoint, and preserves the "
        "independent Neck/Head branch's local channels (Codex r26 MUST 1 + NIT 1)",
        lambda got, _r1: got.get("done") == ["FINISHED"] and got.get("moved", 0.0) > 0.2
        and got.get("reach", 1.0) < 1e-4
        and _close(_bones(got)[named(got, "RightUpperArm")]["scale"], (1.25, 1.25, 1.25))
        and _close(_bones(got)[named(got, "Neck")]["scale"], (1.25, 1.0, 1.0))
        and _close(_bones(got)[named(got, "Head")]["scale"], (1.0, 1.0, 1.0))
        and _close(_bones(got)[named(got, "Head")]["rotation"], (0.96593, 0.0, 0.25882, 0.0))),
    "fix_shear_stretched_other_arm": (
        "R1 clears stretch on the untargeted left arm (-14 cm span) when resolving the right wrist's Fix Shear reach; "
        "chain-scoped R1 reaches the right wrist to 0.0 while preserving the left arm's (1, 1.25, 1) stretch and "
        "0.70 m span (Codex r26 MUST 3)",
        lambda got, _r1: got.get("done") == ["FINISHED"] and got.get("right_reach", 1.0) < 1e-4
        and _close(_bones(got)[named(got, "LeftUpperArm")]["scale"], (1.0, 1.25, 1.0))
        and abs(got.get("left_span_after", 0.0) - got.get("left_span_before", 1.0)) < 2e-4),
    "untargeted_ik_leg_fk_wrist": (
        "R1 clears the stretched FK right upper arm's (1, 1.25, 1) scale and pulls the wrist 14 cm off when an "
        "untargeted IK leg is bent; per-chain fallback handles the IK leg independently, keeping the FK wrist on "
        "target, its stretch intact, and the bent IK leg in place (Codex r27 MUST 1)",
        lambda got, _r1: got.get("done") == ["FINISHED"] and got.get("reach", 1.0) < 1e-4
        and got.get("leg_drift", 1.0) < 1e-4
        and _close(_bones(got)[named(got, "RightUpperArm")]["scale"], (1.0, 1.25, 1.0))),
    "untargeted_ik_leg_fk_wrist_reach": (
        "R1 clears the stretched FK right upper arm's (1.25, 1.25, 1.25) scale and misses the moved wrist by ~14 cm "
        "with pinned bent IK legs; per-chain fallback reaches the moved wrist, keeps the arm's stretch, and holds "
        "the pinned IK leg (Codex r27 MUST 1)",
        lambda got, _r1: got.get("done") == ["FINISHED"] and got.get("moved", 0.0) > 0.2
        and got.get("reach", 1.0) < 1e-3 * qa_pose_cases.HEIGHT and got.get("leg_drift", 1.0) < 1e-4
        and _close(_bones(got)[named(got, "RightUpperArm")]["scale"], (1.25, 1.25, 1.25))),
    "fix_shear_small_euler_winding": (
        "R1 writes through Blender's matrix setter without Euler compatibility, dropping +360 deg winding on "
        "RightUpperArm and spinning the arm ~355 deg between frames; live Pose Body preserves the nearest Euler "
        "winding on winning R1 retries while keeping R1's exact evaluated reach (Codex r27 MUST 2)",
        lambda got, _r1: got.get("reach", 1.0) < 1e-4
        and abs(got.get("keyed_f1_x_deg", 0.0) - 360.0) < 1e-2
        and abs(got.get("keyed_f10_x_deg", 0.0) - 360.0) < 45.0
        and abs(got.get("keyed_f5_x_deg", 0.0) - 360.0) < 45.0
        and _close(_bones(got)[named(got, "RightUpperArm")]["scale"], (1.0, 1.0, 1.0))),
    "conflicting_shared_ancestor": (
        "R1 clears the shared Chest's (1, 1, 1.08) scale to reach RightHand and regresses LeftHand by 4.5 cm; when "
        "two reaches conflict over a shared ancestor and no hybrid meets the per-goal floor jointly, Pose Body keeps "
        "the live pose (preserving LeftHand and Chest's scale, with RightHand within an error ceiling; stated known "
        "limit, Codex r27 SHOULD 1)",
        lambda got, _r1: got.get("done") == ["FINISHED"] and got.get("left_reach", 1.0) < 1e-3
        and got.get("right_reach", 1.0) < 0.03
        and _close(_bones(got)[named(got, "Chest")]["scale"], (1.0, 1.0, 1.08))),
}


def differences(want, got, path="", tolerance=TOLERANCE):
    """Where ``got`` differs from ``want`` beyond ``tolerance``: a list of ``path: want != got``."""
    if isinstance(want, dict) and isinstance(got, dict):
        out = ["%s/%s: missing" % (path, key) for key in want if key not in got]
        for key in want:
            if key in got:
                out += differences(want[key], got[key], path + "/" + str(key), tolerance)
        return out
    if path.endswith("/rotation") and isinstance(want, list) and isinstance(got, list) and len(want) == len(got) == 4 \
            and differences([-v for v in want], got, path + "(-q)", tolerance) == []:
        return []   # A quaternion and its negation are one rotation (an unkeyed pose; keyed windings: euler_winding).
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [d for i, (a, b) in enumerate(zip(want, got))
                for d in differences(a, b, "%s[%d]" % (path, i), tolerance)]
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return [] if abs(want - got) <= tolerance else ["%s: %r != %r" % (path, want, got)]
    return [] if want == got else ["%s: %r != %r" % (path, want, got)]


def run_case(name):
    for obj in list(bpy.data.objects):   # Each case on its own scene contents.
        bpy.data.objects.remove(obj)
    bpy.context.scene.frame_set(1)
    try:
        return qa_pose_cases.CASES[name]("r1" + name.replace("_", "")[:10])
    except Exception:
        return {"error": traceback.format_exc()[-800:]}


def main():
    record = os.environ.get("ANGELO_POSE_R1_RECORD") or (   # Or a RECORD file in the QA folder naming the output
        (OUT / "RECORD").read_text().strip() if (OUT / "RECORD").exists() else None)   # (survives the isolation).
    state = {"success": False, "checks": {}, "details": {}, "recorded": bool(record)}
    try:
        results = {name: run_case(name) for name in qa_pose_cases.CASES}
        if record:
            Path(record).write_text(json.dumps(results, indent=1, sort_keys=True))
            state["success"] = True
        else:
            baseline = json.loads(BASELINE.read_text())
            state["checks"]["every_case_has_a_baseline"] = sorted(baseline) == sorted(results)
            for name, got in results.items():
                if name in DELIBERATE:
                    ok = "error" not in got and DELIBERATE[name][1](got, baseline.get(name, {}))
                    state["details"][name] = {"deliberate": DELIBERATE[name][0], "got": got}
                else:
                    diff = differences(baseline.get(name, {}), got)
                    ok = "error" not in got and "error" not in baseline.get(name, {}) and not diff
                    if not ok:
                        state["details"][name] = {"differs_from_r1": diff[:12], "error": got.get("error")}
                state["checks"]["keeps_r1_" + name if name not in DELIBERATE else "deliberate_" + name] = ok
            state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BODY_POSE_R1", json.dumps({"success": state["success"],
                                              "failed": sorted(k for k, v in state["checks"].items() if not v)}))
    sys.exit(0 if state["success"] else 1)


main()
