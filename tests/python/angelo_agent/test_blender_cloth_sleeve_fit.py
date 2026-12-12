# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure wrist placement and armhole stretch before and after movement repair."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import tempfile
import traceback
from pathlib import Path

import bpy  # noqa: E402
import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    cloth_body_eval,
    cloth_face_contacts,
    cloth_multilayer_ops,
    cloth_pose_eval,
    cloth_refit_clipping,
    cloth_refit_pipeline,
    cloth_refit_poses as poses,
    cloth_refit_query,
    garment_studio_pipeline as studio,
    rig_transfer_studio_donor,
)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-cloth-sleeve-fit"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "cloth-sleeve-fit.json"
state = {"success": False, "measurements": {}, "shoulders": {}}


def make_body(height):
    body, rig, _ = rig_transfer_studio_donor.build_studio_donor(
        bpy.context.scene.collection, target_height=height,
    )
    bpy.context.view_layer.update()
    return body, rig


def draft(body, rig, block, layer):
    garment, _ = studio.create_pattern_garment_obj(
        body, name=block, block=block, armature_obj=rig, layer_order=layer,
        quad_density_cm=2.3,
    )
    return garment


def check_active_morph(body, rig):
    """A new pattern must respond to the artist's active shape before any simulation."""
    if body.data.shape_keys is None:
        body.shape_key_add(name="Basis", from_mix=False)
    morph = body.shape_key_add(name="Narrow waist", from_mix=False)
    for vertex in morph.data:
        if 0.80 < vertex.co.z < 1.08:
            vertex.co.y *= 0.80

    def panel_depth(value):
        morph.value = value
        bpy.context.view_layer.update()
        obj = draft(body, rig, "FITTED_TEE", 1)
        depth = float(np.ptp([v.co.y for v in obj.data.vertices if 0.90 < v.co.z < 1.0]))
        bpy.data.objects.remove(obj, do_unlink=True)
        return depth

    try:
        before, after = panel_depth(0.0), panel_depth(1.0)
        state["draft_depth_m"] = [before, after]
        assert after < before - 0.005, (before, after)
    finally:
        body.shape_key_remove(morph)
        bpy.context.view_layer.update()


def surrounds_wrist(vertices, edges, wrist, axis):
    """Cast a ray in the plane perpendicular to the forearm. An odd crossing count puts the wrist inside."""
    x = np.cross(axis, np.eye(3)[np.argmin(np.abs(axis))])
    y = np.cross(axis, x)
    a, b = (vertices[edges] - wrist).transpose(1, 0, 2)
    ay, by = a @ y, b @ y
    crossing = (ay > 0) != (by > 0)
    t = ay[crossing] / (ay[crossing] - by[crossing])
    hits = (1 - t) * (a[crossing] @ x) + t * (b[crossing] @ x)
    return bool(np.count_nonzero(hits > 0) % 2)


def measure_shoulders(case, edges, rig, frame, rest, raised, skin):
    """Compare the same fabric at rest and with both arms raised, including the underarm seam."""
    for side in ("l", "r"):
        upper = rig.data.bones[frame.bone_roles["upper_arm_" + side]]
        shoulder = np.array(rig.matrix_world @ upper.head_local)
        # One upper-arm length isolates the shoulder joint and adjacent bodice at either body scale.
        length = np.linalg.norm(np.array(rig.matrix_world @ upper.tail_local) - shoulder)
        nearby = np.linalg.norm(rest - shoulder, axis=1) <= length
        i, j = edges[nearby[edges].all(axis=1)].T
        assert len(i), f"Missing {case} armhole geometry on side {side}"
        initial = np.linalg.norm(rest[i] - rest[j], axis=1)
        current = np.linalg.norm(raised[i] - raised[j], axis=1)
        typical = np.median(initial)
        assert typical > 0, f"Collapsed {case} armhole on side {side}"
        # A nearly coincident seam pair can have enormous relative strain with negligible
        # displacement. Still include every edge in the absolute growth check.
        stable = initial >= 0.2 * typical
        ratio = current[stable] / initial[stable]
        peak = np.argmax(current - initial)
        _, _, gap = skin(raised[nearby])
        state["shoulders"][case + "_" + side] = {
            "edge_count": len(i),
            "short_edges": int(np.count_nonzero(~stable)),
            "median_rest_mm": float(typical * 1000),
            "stretch_p99": float(np.quantile(ratio, 0.99, method="higher")),
            "stretch_max": float(ratio.max()),
            "peak_growth_in_edge_lengths": float((current[peak] - initial[peak]) / typical),
            "peak_edge": [int(i[peak]), int(j[peak])],
            "peak_rest_mm": float(initial[peak] * 1000),
            "peak_raised_mm": float(current[peak] * 1000),
            "min_skin_gap_mm": float(gap.min() * 1000),
            "max_skin_gap_mm": float(gap.max() * 1000),
        }


def measure(case, jacket, body, rig, tee=None):
    scene = bpy.context.scene
    view = bpy.context.view_layer
    view.update()
    frame = cloth_refit_pipeline.infer_body_frame(
        cloth_body_eval.eval_body_rest_world(body)[0], poses.armature_bones_world(rig),
    )
    saved = poses.snapshot_pose(rig, scene)
    group = jacket.vertex_groups["angelo_cuff"].index
    # Identify the two cuffs once, before posing can cross the hands over the midline.
    indices = [v.index for v in jacket.data.vertices if any(g.group == group and g.weight > 0.5 for g in v.groups)]
    rest, _ = cloth_pose_eval.eval_garment_world(jacket, view.depsgraph)
    if tee is not None:
        tee_rest, _ = cloth_pose_eval.eval_garment_world(tee, view.depsgraph)
    cuffs = {side: [i for i in indices if rest[i, 0] * sign > 0] for side, sign in (("l", 1), ("r", -1))}
    edges = np.array([tuple(edge.vertices) for edge in jacket.data.edges])
    loops = {side: edges[np.isin(edges, ids).all(axis=1)] for side, ids in cuffs.items()}
    rest_wrists = {}
    try:
        for pose in ("rest", "arms_forward", "arms_raised"):
            if pose != "rest":
                poses.restore_pose(rig, scene, saved, restore_frame=False)
                poses.apply_pose_definition_full(rig, frame.bone_roles, pose, saved[0], orient=frame.orient)
                view.update()
                vertices, _ = cloth_pose_eval.eval_garment_world(jacket, view.depsgraph)
            else:
                vertices = rest
            if pose == "arms_raised":
                skin = cloth_refit_query.make_fast_body_query(*cloth_pose_eval.eval_garment_world(body, view.depsgraph))
                try:
                    measure_shoulders(case + "_jacket", edges, rig, frame, rest, vertices, skin)
                    if tee is not None:
                        tee_posed, _ = cloth_pose_eval.eval_garment_world(tee, view.depsgraph)
                        tee_edges = np.array([tuple(e.vertices) for e in tee.data.edges])
                        measure_shoulders(case + "_tee", tee_edges, rig, frame, tee_rest, tee_posed, skin)
                finally:
                    skin.close()
            for side, ids in cuffs.items():
                assert len(ids) >= 5, f"Missing {side} cuff vertices"
                bone = rig.pose.bones[frame.bone_roles["forearm_" + side]]
                wrist = np.array(rig.matrix_world @ bone.tail)
                axis = wrist - np.array(rig.matrix_world @ bone.head)
                length = np.linalg.norm(axis)
                axis /= length
                rest_wrists.setdefault(side, wrist)
                if pose != "rest":
                    assert np.linalg.norm(wrist - rest_wrists[side]) > length, f"{side} arm did not reach {pose}"
                cuff = vertices[ids]
                center = cuff.mean(axis=0)
                radial = cuff - center
                radial -= (radial @ axis)[:, None] * axis
                radius = np.linalg.norm(radial, axis=1)
                unique, degree = np.unique(loops[side], return_counts=True)
                name = f"{case}_{pose}_{side}"
                state["measurements"][name] = {
                    "closed_rim": len(unique) == len(ids) and bool(np.all(degree == 2)),
                    "wrist_inside": surrounds_wrist(vertices, loops[side], wrist, axis),
                    "center_error_mm": float(np.linalg.norm(center - wrist) * 1000),
                    "axial_error_mm": float((center - wrist) @ axis * 1000),
                    "radius_mm": float(np.median(radius) * 1000),
                    "min_radius_mm": float(radius.min() * 1000),
                }
    finally:
        poses.restore_pose(rig, scene, saved)
        view.update()


def check_edge_crossing():
    """A small patch can pass through a face between the sampled cloth vertices."""
    from mathutils.bvhtree import BVHTree

    fabric = np.array([[-.05, -.05, 0.], [.05, -.05, 0.], [0., .05, 0.]])
    body = np.array([[-.005, .01, -.001], [.005, .01, -.001], [0., .012, .001]])
    tri = np.array([[0, 1, 2]])
    edges = np.array([[0, 1], [1, 2], [2, 0]])
    original = fabric.copy()

    def hits(x):
        return BVHTree.FromPolygons(body.tolist(), tri.tolist(), all_triangles=True).overlap(
            BVHTree.FromPolygons(x.tolist(), tri.tolist(), all_triangles=True))

    def propose(allowed):
        return cloth_face_contacts.resolve_crossings(fabric, tri, body, tri, (), edges, allowed, .003)

    assert hits(fabric)
    assert propose(np.zeros(3, dtype=bool)) is None
    change = propose(np.ones(3, dtype=bool))
    assert change is not None and not hits(fabric + change)
    np.testing.assert_array_equal(fabric, original)


def run():
    check_edge_crossing()
    body, rig = make_body(1.63)
    jacket = draft(body, rig, "TAILORED_BLAZER", 3)
    studio.sew_and_drape_garment(jacket, body, armature_obj=rig, transfer_weights=True)
    studio.finalize_garment_quads(jacket, body)
    tee = draft(body, rig, "FITTED_TEE", 1)
    studio.sew_and_drape_garment(tee, body, armature_obj=rig, transfer_weights=True)
    studio.finalize_garment_quads(tee, body)
    measure("sewn", jacket, body, rig, tee)
    cloth_refit_pipeline.run_avatar_refit(jacket, body, armature_obj=rig, align_mode="AUTO")
    measure("single", jacket, body, rig)

    target, target_rig = make_body(1.87)
    cloth_multilayer_ops.run_multilayer_refit(
        [tee, jacket], target, source_body=body, armature_obj=target_rig, layer_orders=(1, 3),
        fabric_presets=("COTTON_JERSEY", "WOOL_GABARDINE"),
    )
    measure("layered", jacket, target, target_rig, tee)
    # Verify actual animation drivers in addition to the raw skin binding.
    state["repair"] = {}
    for obj, clearance, inner in ((tee, 3.0, ()), (jacket, 9.0, (tee,))):
        receipt = cloth_refit_clipping.detect_and_fix_clipping(
            bpy.context.scene, bpy.context.view_layer, target, obj, target_rig, pose_profile="STANDARD",
            clearance_mm=clearance, fix_mode="HYBRID", inner_garments=inner, max_iterations=4,
        )
        assert receipt["post_clipped_verts"] <= receipt["pre_clipped_verts"]
        state["repair"][obj.name] = receipt
    measure("repaired", jacket, target, target_rig, tee)
    for garment in ("jacket", "tee"):
        for side in ("l", "r"):
            before = state["shoulders"][f"layered_{garment}_{side}"]
            after = state["shoulders"][f"repaired_{garment}_{side}"]
            assert after["max_skin_gap_mm"] < before["max_skin_gap_mm"], (before, after)
            assert after["min_skin_gap_mm"] > 0, after
    check_active_morph(body, rig)
    for name, m in state["measurements"].items():
        # Require a usable circular opening around the wrist, including axial length.
        assert m["closed_rim"], (name, m)
        assert m["wrist_inside"], (name, m)
        assert m["min_radius_mm"] > 0.5 * m["radius_mm"], (name, m)
        assert m["center_error_mm"] < 0.5 * m["radius_mm"], (name, m)
    # The bulk of the fabric must stay within twice its rest length. Separately
    # catch even one visible spike spanning more than two additional rows of cloth.
    assert len(state["shoulders"]) == 14
    for name, m in state["shoulders"].items():
        assert m["stretch_p99"] <= 2.0, (name, m)
        assert m["peak_growth_in_edge_lengths"] <= 2.0, (name, m)
    state["success"] = True


try:
    run()
except Exception:
    state["error"] = traceback.format_exc()
    raise
finally:
    REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")

print("ANGELO_CLOTH_SLEEVE_FIT_OK")
