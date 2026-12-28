# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3.1 end-to-end adversarial physics & contract verification for Strand Hair Dynamics (v4.0.0)."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import math
from pathlib import Path
import tempfile
import unittest

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from angelo_agent import (
    action_budget,
    groom_abc_export,
    mesh_to_hair_materials as m2h_mat,
    owned_paths,
    scene_catalog_graphs as cat_graphs,
    v260_card_ctx,
)
from angelo_agent.refusal_codes import RefusalError
from angelo_agent.studios.hair_dynamics import (
    bake as hd_bake,
    graph as hd_graph,
    measure as hd_measure,
    ops as hd_ops,
    spec as hd_spec,
)
from angelo_agent.studios.sim_cache import ops as sc_ops
from angelo_agent.studios.sim_cache.store import SimCacheStore


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.fps = 24
    sc.render.fps_base = 1.0
    sc.frame_start = 1
    sc.frame_end = 60
    sc.frame_set(1)
    return sc


def _make_closed_head(scene, *, name="Head", radius=0.10, overlap_uv=False):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=14, radius=radius)
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    uv_l = me.uv_layers.new(name="UVMap")
    for poly in me.polygons:
        for li in poly.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co
            if overlap_uv:
                # Deliberately mirror +X and -X onto identical UV coordinates!
                u = abs(co.x) / (radius * 1.1) * 0.4 + 0.1
                v = (co.z / (radius * 1.1) + 1.0) * 0.4 + 0.1
                uv_l.data[li].uv = (u, v)
            else:
                az = math.atan2(co.y, co.x) / (2.0 * math.pi) + 0.5
                el = math.asin(max(-1.0, min(1.0, co.z / max(1e-5, co.length)))) / math.pi + 0.5
                uv_l.data[li].uv = (az, el)
    obj = bpy.data.objects.new(name, me)
    scene.collection.objects.link(obj)
    return obj


def _make_skinned_head_and_hair(scene, *, n_strands=64, n_pts=14, horizontal=False, overlap_uv=False):
    arm_d = bpy.data.armatures.new("HeadRig")
    arm = bpy.data.objects.new("HeadRig", arm_d)
    scene.collection.objects.link(arm)
    vl = scene.view_layers[0]
    vl.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_d.edit_bones.new("Head")
    eb.head = (0.0, 0.0, -0.10)
    eb.tail = (0.0, 0.0, 0.10)
    bpy.ops.object.mode_set(mode="OBJECT")

    head = _make_closed_head(scene, name="Head", radius=0.10, overlap_uv=overlap_uv)
    head.vertex_groups.new(name="Head").add(list(range(len(head.data.vertices))), 1.0, "REPLACE")
    am = head.modifiers.new("Armature", "ARMATURE")
    am.object = arm

    cd = bpy.data.hair_curves.new("TestHair")
    cd.add_curves([n_pts] * n_strands)
    pts = np.zeros((n_strands, n_pts, 3), dtype=np.float32)
    seg = 0.18 / float(n_pts - 1)
    side_sign = np.zeros(n_strands, dtype=np.int32)
    for i in range(n_strands):
        # Split cleanly between +X side (touched by hand) and -X side (untouched control)
        sx = 1.0 if (i % 2 == 0) else -1.0
        side_sign[i] = int(sx)
        idx_s = i // 2
        az_off = ((idx_s % 8) / 7.0 - 0.5) * 0.7
        az = (0.0 if sx > 0 else math.pi) + az_off
        el = 0.25 + 0.55 * ((idx_s // 8) / max(1.0, (n_strands // 2 - 1) // 8))
        p = Vector((0.10 * math.cos(el) * math.cos(az), 0.10 * math.cos(el) * math.sin(az), 0.10 * math.sin(el)))
        nrm = p.normalized()
        out_xy = Vector((nrm.x, nrm.y, 0.0)).normalized()
        pts[i, 0] = p
        for k in range(1, n_pts):
            if horizontal:
                d = out_xy
            else:
                t = k / float(n_pts - 1)
                d = (out_xy * (0.42 - 0.15 * t) + Vector((0.0, 0.0, -1.0)) * (0.65 + 0.35 * t)).normalized()
            p = p + d * seg
            if p.length < 0.105:
                p = p.normalized() * 0.105
            pts[i, k] = p
    cd.attributes["position"].data.foreach_set("vector", pts.ravel())
    ra = cd.attributes.get("radius") or cd.attributes.new("radius", "FLOAT", "POINT")
    ra.data.foreach_set("value", np.full(n_strands * n_pts, 0.0018, dtype=np.float32))
    hair = bpy.data.objects.new("TestHair", cd)
    scene.collection.objects.link(hair)
    return arm, head, hair, side_sign


def _make_five_digit_hand(scene):
    h_d = bpy.data.armatures.new("HandRig")
    h_arm = bpy.data.objects.new("HandRig", h_d)
    scene.collection.objects.link(h_arm)
    vl = scene.view_layers[0]
    vl.objects.active = h_arm
    h_arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb_p = h_d.edit_bones.new("Hand.R")
    eb_p.head, eb_p.tail = (0.04, 0.0, -0.02), (0.01, 0.0, 0.01)
    for dname, fy in (("Thumb.R", -0.036), ("Index.R", -0.018), ("Middle.R", 0.0), ("Ring.R", 0.018), ("Pinky.R", 0.036)):
        eb = h_d.edit_bones.new(dname)
        eb.head, eb.tail, eb.parent = (0.015, fy, 0.0), (-0.045, fy, 0.01), eb_p
    bpy.ops.object.mode_set(mode="OBJECT")

    for f, loc, rot in (
        (1, (0.28, 0.0, -0.14), (0.0, 0.0, 0.0)),
        (6, (0.172, 0.0, -0.13), (0.0, 0.12, 0.0)),
        (18, (0.162, 0.0, 0.02), (0.0, -0.18, 0.0)),
        (24, (0.167, 0.0, 0.025), (0.0, -0.18, 0.0)),
        (30, (0.30, 0.0, 0.03), (0.0, 0.0, 0.0)),
    ):
        h_arm.location, h_arm.rotation_euler = loc, rot
        h_arm.keyframe_insert("location", frame=f)
        h_arm.keyframe_insert("rotation_euler", frame=f)
    return h_arm


def _eval_curves_world(scene, hair_obj, n_strands, n_pts):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = hair_obj.evaluated_get(dg)
    buf = np.empty(n_strands * n_pts * 3, dtype=np.float32)
    ev.data.attributes["position"].data.foreach_get("vector", buf)
    mw = np.array(ev.matrix_world, dtype=np.float64)
    return (buf.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]).reshape(n_strands, n_pts, 3)


def _capsule_penetration_mm(pts_xyz, proxy_objs, dg):
    """Exact signed penetration (mm) against bone-parented capsule proxies using evaluated mesh BVHs."""
    from mathutils.bvhtree import BVHTree

    pens = []
    for po in proxy_objs:
        ec = po.evaluated_get(dg)
        cm = ec.to_mesh()
        try:
            mw = ec.matrix_world
            verts = [mw @ v.co for v in cm.vertices]
            polys = [list(p.vertices) for p in cm.polygons]
            bvh = BVHTree.FromPolygons(verts, polys)
            for pt in pts_xyz:
                v = Vector((float(pt[0]), float(pt[1]), float(pt[2])))
                loc, nrm, idx, dist = bvh.find_nearest(v)
                if idx is not None and dist < 0.04:
                    sd = (v - loc).dot(nrm)
                    pens.append(max(0.0, -float(sd)) * 1000.0)
                else:
                    pens.append(0.0)
        finally:
            ec.to_mesh_clear()
    return np.asarray(pens, dtype=np.float64) if pens else np.zeros(1, dtype=np.float64)


def _step_and_record(scene, hair_obj, n_strands, n_pts, frame_end, *, record_frames, proxy_objs=()):
    out = {}
    pens_all = []
    scene.frame_set(1)
    for f in range(1, frame_end + 1):
        scene.frame_set(f)
        if f in record_frames:
            pts = _eval_curves_world(scene, hair_obj, n_strands, n_pts)
            out[f] = pts
            if proxy_objs and 8 <= f <= 26:
                dg = bpy.context.evaluated_depsgraph_get()
                free_pts = pts[:, 1:, :].reshape(-1, 3)
                pens_all.append(_capsule_penetration_mm(free_pts, proxy_objs, dg))
    pen_arr = np.concatenate(pens_all) if pens_all else np.zeros(1, dtype=np.float64)
    return out, pen_arr


class TestBlenderV400HairDynamics(unittest.TestCase):
    def test_01_skinned_head_and_five_digit_hand_sweep_with_negative_controls(self):
        # 1A. Twin baseline (no hand) across 56 frames with skinned head translating 12 cm & rotating 90 deg on f=36..56
        sc = _reset_scene()
        arm, head, hair, side_sign = _make_skinned_head_and_hair(sc, n_strands=48, n_pts=14)
        pb = arm.pose.bones["Head"]
        pb.rotation_mode = "XYZ"
        for f, loc, rot in (
            (1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (36, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (54, (0.12, 0.0, 0.0), (0.0, 0.0, math.radians(90.0))),
        ):
            pb.location, pb.rotation_euler = loc, rot
            pb.keyframe_insert("location", frame=f)
            pb.keyframe_insert("rotation_euler", frame=f)

        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
        rec_twin = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "SETUP", "groom_object": hair.name, "surface_object": head.name,
                "preset": "NATURAL", "quality": "GOOD", "frame_start": 1, "frame_end": 56,
                "resample_for_fingers": True,
            },
        })
        self.assertTrue(rec_twin["ok"], rec_twin)
        n_pts_twin = len(hair.data.curves[0].points)
        twin_frames, _ = _step_and_record(sc, hair, 48, n_pts_twin, 56, record_frames={1, 18, 24, 34, 54})

        # 1B. Full hand-sweep run with 5-digit rigged hand collider
        sc = _reset_scene()
        arm, head, hair, side_sign = _make_skinned_head_and_hair(sc, n_strands=48, n_pts=14)
        pb = arm.pose.bones["Head"]
        pb.rotation_mode = "XYZ"
        for f, loc, rot in (
            (1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (36, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            (54, (0.12, 0.0, 0.0), (0.0, 0.0, math.radians(90.0))),
        ):
            pb.location, pb.rotation_euler = loc, rot
            pb.keyframe_insert("location", frame=f)
            pb.keyframe_insert("rotation_euler", frame=f)
        hand = _make_five_digit_hand(sc)

        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
        rec = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "SETUP", "groom_object": hair.name, "surface_object": head.name,
                "collider_objects": [hand.name], "collider_role": "HAND",
                "preset": "NATURAL", "quality": "GOOD", "frame_start": 1, "frame_end": 56,
            },
        })
        self.assertTrue(rec["ok"], rec)
        det = rec["details"]
        self.assertTrue(det["mode_is_physics"])
        self.assertTrue(det["surface_attached"])
        self.assertEqual(head.modifiers[0].name, hd_spec.HAIR_CAPTURE_REST_MOD_NAME)
        self.assertTrue(head.add_rest_position_attribute)
        self.assertEqual(len(det["colliders"]), 1)
        proxy_names = det["colliders"][0]["proxy_objects"]
        self.assertGreaterEqual(len(proxy_names), 5, "Rigged hand must split into per-digit + palm capsule proxies")
        proxy_objs = [bpy.data.objects[pn] for pn in proxy_names]

        n_pts_hand = len(hair.data.curves[0].points)
        self.assertEqual(n_pts_hand, n_pts_twin)
        rest_pts = _eval_curves_world(sc, hair, 48, n_pts_hand)
        rest_segs = np.linalg.norm(rest_pts[:, 1:, :] - rest_pts[:, :-1, :], axis=2)

        hand_frames, pen_mm = _step_and_record(
            sc, hair, 48, n_pts_hand, 56, record_frames={1, 10, 12, 14, 16, 18, 24, 34, 54}, proxy_objs=proxy_objs,
        )

        # (a) Root drift across 12 cm translation + 90 deg rotation < 1.0 mm!
        sc.frame_set(54)
        dg54 = bpy.context.evaluated_depsgraph_get()
        bone_m = np.array(arm.evaluated_get(dg54).matrix_world @ arm.evaluated_get(dg54).pose.bones["Head"].matrix, dtype=np.float64)
        # Note rest pose bone matrix at frame 1
        sc.frame_set(1)
        dg1 = bpy.context.evaluated_depsgraph_get()
        bone_m1 = np.array(arm.evaluated_get(dg1).matrix_world @ arm.evaluated_get(dg1).pose.bones["Head"].matrix, dtype=np.float64)
        delta_m = bone_m @ np.linalg.inv(bone_m1)
        expected_roots54 = hand_frames[1][:, 0, :] @ delta_m[:3, :3].T + delta_m[:3, 3][None, :]
        root_drift_mm = float(np.max(np.linalg.norm(hand_frames[54][:, 0, :] - expected_roots54, axis=1)) * 1000.0)
        self.assertLess(root_drift_mm, 1.0, f"Skinned head root drift too high: {root_drift_mm:.3f} mm")

        # (b) Spatial specificity: touched (+X) deflects strongly, untouched (-X) stays unperturbed
        disp18_mm = np.max(np.linalg.norm(hand_frames[18] - twin_frames[18], axis=2), axis=1) * 1000.0
        touched_p90 = float(np.percentile(disp18_mm[side_sign > 0], 90.0))
        untouched_max = float(np.max(disp18_mm[side_sign < 0]))
        self.assertGreaterEqual(touched_p90, 16.0, f"Touched +X deflection too small: {touched_p90:.2f} mm")
        self.assertLess(untouched_max, 1.0, f"Untouched -X hair moved spuriously: {untouched_max:.3f} mm")

        # (c) Zero/sub-mm capsule penetration & zero NaNs
        self.assertTrue(np.all(np.isfinite(hand_frames[18])))
        self.assertLessEqual(float(np.percentile(pen_mm, 99.9)), 1.0, f"p99.9 pen={np.percentile(pen_mm, 99.9):.3f} mm")
        self.assertLessEqual(float(pen_mm.max()), 2.5, f"max pen={pen_mm.max():.3f} mm")

        # (d) Post-withdrawal settling: after hand exits, +X strands relax back toward twin
        disp34_mm = float(np.mean(np.linalg.norm(hand_frames[34][side_sign > 0] - twin_frames[34][side_sign > 0], axis=2)) * 1000.0)
        disp18_mean = float(np.mean(np.linalg.norm(hand_frames[18][side_sign > 0] - twin_frames[18][side_sign > 0], axis=2)) * 1000.0)
        self.assertLess(disp34_mm, disp18_mean * 0.65, f"Hair failed to settle back: f18={disp18_mean:.1f} vs f34={disp34_mm:.1f} mm")

        # (e) Segment length stability
        cur_segs18 = np.linalg.norm(hand_frames[18][:, 1:, :] - hand_frames[18][:, :-1, :], axis=2)
        stretch18 = np.abs(cur_segs18 - rest_segs) / np.maximum(rest_segs, 1e-6) * 100.0
        self.assertLessEqual(float(np.percentile(stretch18, 99.0)), 8.0, f"p99 stretch={np.percentile(stretch18, 99.0):.2f}%")
        self.assertLessEqual(float(stretch18.max()), 15.0, f"max stretch={stretch18.max():.2f}%")

        # (g) NEGATIVE CONTROLS: prove our measurements catch broken Mode=Animation and Substeps=1!
        dyn_mod = hair.modifiers[hd_spec.HAIR_DYNAMICS_MOD_NAME]
        smap = hd_graph.socket_id_map(dyn_mod.node_group)
        hd_graph.set_mod_input(dyn_mod, smap["Mode"], 0)  # Animation mode (disabled physics)
        anim_frames, anim_pen = _step_and_record(
            sc, hair, 48, n_pts_hand, 20, record_frames={1, 10, 12, 14, 16, 18}, proxy_objs=proxy_objs,
        )
        anim_move_mm = float(np.max(np.linalg.norm(anim_frames[18] - anim_frames[1], axis=2)) * 1000.0)
        self.assertLess(anim_move_mm, 0.5, "Negative control failed: Animation mode should not simulate")
        self.assertGreater(float(anim_pen.max()), 3.0, f"Negative control failed: hand should pass through static hair (pen={anim_pen.max():.2f} mm)")

        hd_graph.set_mod_input(dyn_mod, smap["Mode"], 1)
        hd_graph.set_mod_input(dyn_mod, smap["Substeps"], 1)
        sub1_frames, sub1_pen = _step_and_record(sc, hair, 48, n_pts_hand, 20, record_frames={18}, proxy_objs=proxy_objs)
        sub1_segs = np.linalg.norm(sub1_frames[18][:, 1:, :] - sub1_frames[18][:, :-1, :], axis=2)
        sub1_stretch = float(np.max(np.abs(sub1_segs - rest_segs) / np.maximum(rest_segs, 1e-6) * 100.0))
        self.assertTrue(
            sub1_stretch > 25.0 or float(sub1_pen.max()) > 2.5,
            f"Negative control failed: Substeps=1 should degrade stretch ({sub1_stretch:.1f}%) or pen ({sub1_pen.max():.2f} mm)",
        )

    def test_02_child_strands_order_non_swimming_and_pushout(self):
        sc = _reset_scene()
        arm, head, hair, _ = _make_skinned_head_and_hair(sc, n_strands=32, n_pts=12)
        hand = _make_five_digit_hand(sc)
        # Attach Angelo child-strand GN modifier BEFORE running Hair Dynamics SETUP
        m2h_mat.attach_hair_curves_children_geonodes(hair, child_multiplier=4, spread_radius=0.008)
        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
        rec = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "SETUP", "groom_object": hair.name, "surface_object": head.name,
                "collider_objects": [hand.name], "collider_role": "HAND",
                "preset": "NATURAL", "quality": "GOOD", "child_pushout": True,
            },
        })
        self.assertTrue(rec["ok"], rec)
        mod_names = [m.name for m in hair.modifiers]
        self.assertIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, mod_names)
        self.assertIn(hd_spec.HAIR_CHILD_PUSHOUT_MOD_NAME, mod_names)
        child_idx = next(i for i, m in enumerate(hair.modifiers) if hd_graph.is_child_strand_modifier(m))
        self.assertLess(mod_names.index(hd_spec.HAIR_DYNAMICS_MOD_NAME), child_idx)
        self.assertGreater(mod_names.index(hd_spec.HAIR_CHILD_PUSHOUT_MOD_NAME), child_idx)

        # Evaluate across contact frames: child count remains finite and constant
        sc.frame_set(1)
        dg1 = bpy.context.evaluated_depsgraph_get()
        n1 = len(hair.evaluated_get(dg1).data.points)
        self.assertGreater(n1, 32 * 12)
        for f in range(2, 19):
            sc.frame_set(f)
        dg18 = bpy.context.evaluated_depsgraph_get()
        ev18 = hair.evaluated_get(dg18)
        self.assertEqual(len(ev18.data.points), n1)
        buf = np.empty(n1 * 3, dtype=np.float32)
        ev18.data.attributes["position"].data.foreach_get("vector", buf)
        self.assertTrue(np.all(np.isfinite(buf)))

    def test_03_presets_wind_uv_repair_conversions_and_refusals(self):
        # 3A. SILK vs STYLED droop separation + wind shift
        droops = {}
        for preset in ("SILK", "STYLED"):
            sc = _reset_scene()
            _arm, head, hair, _ = _make_skinned_head_and_hair(sc, n_strands=16, n_pts=14, horizontal=True)
            ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
            rec = hd_ops.apply_hair_dynamics_sim(ctx, {
                "kind": "hair_dynamics_sim", "target": None,
                "parameters": {"operation": "SETUP", "groom_object": hair.name, "surface_object": head.name, "preset": preset, "quality": "GOOD"},
            })
            self.assertTrue(rec["ok"], rec)
            frames, _ = _step_and_record(sc, hair, 16, 14, 24, record_frames={1, 24})
            droops[preset] = float(np.mean(frames[1][:, -1, 2] - frames[24][:, -1, 2]) * 1000.0)
        self.assertGreater(droops["SILK"], droops["STYLED"] + 20.0, f"Preset droop not separated: {droops}")

        # 3B. Wind shifts hair in +X
        sc = _reset_scene()
        _arm, head, hair, _ = _make_skinned_head_and_hair(sc, n_strands=16, n_pts=14)
        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
        hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "SETUP", "groom_object": hair.name, "surface_object": head.name, "preset": "NATURAL", "quality": "GOOD"},
        })
        f_nowind, _ = _step_and_record(sc, hair, 16, 14, 24, record_frames={24})
        rec_w = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "CONFIGURE", "groom_object": hair.name, "wind": [6.0, 0.0, 0.0]},
        })
        self.assertTrue(rec_w["ok"], rec_w)
        f_wind, _ = _step_and_record(sc, hair, 16, 14, 24, record_frames={24})
        shift_x_mm = float(np.mean(f_wind[24][:, -1, 0] - f_nowind[24][:, -1, 0]) * 1000.0)
        self.assertGreater(shift_x_mm, 15.0, f"Wind effector did not shift hair in +X: {shift_x_mm:.2f} mm")

        # 3C. Mirrored/overlapping scalp UV auto-repaired onto dedicated Angelo_HairAttachUV
        sc = _reset_scene()
        _arm, head, hair, _ = _make_skinned_head_and_hair(sc, n_strands=24, n_pts=10, overlap_uv=True)
        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
        rec_uv = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "SETUP", "groom_object": hair.name, "surface_object": head.name},
        })
        self.assertTrue(rec_uv["ok"], rec_uv)
        self.assertEqual(hair.data.surface_uv_map, hd_spec.HAIR_ATTACH_UV_NAME)
        self.assertIn("UVMap", head.data.uv_layers)  # Original UV untouched

        # 3D. Legacy CURVE -> CURVES, Feather CURVE refused, Particle Hair guides-only, Polygon MESH refused
        sc = _reset_scene()
        head = _make_closed_head(sc, name="Head")
        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])

        # Legacy CURVE
        cd_leg = bpy.data.curves.new("LegacyHair", "CURVE")
        cd_leg.dimensions = "3D"
        for i in range(6):
            sp = cd_leg.splines.new("POLY")
            sp.points.add(5)
            for k in range(6):
                sp.points[k].co = (0.10 + 0.01 * k, 0.01 * i, 0.04 - 0.02 * k, 1.0)
        leg_obj = bpy.data.objects.new("LegacyHair", cd_leg)
        sc.collection.objects.link(leg_obj)
        r_leg = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "SETUP", "groom_object": leg_obj.name, "surface_object": head.name},
        })
        self.assertTrue(r_leg["ok"], r_leg)
        self.assertTrue(leg_obj.hide_viewport)
        self.assertTrue(r_leg["details"]["conversion"]["converted"])

        # Feather CURVE (20 two-point barbules) refused
        cd_f = bpy.data.curves.new("Angelo_Feathers", "CURVE")
        cd_f.dimensions = "3D"
        for i in range(20):
            sp = cd_f.splines.new("POLY")
            sp.points.add(1)
            sp.points[0].co = (0.0, 0.0, 0.01 * i, 1.0)
            sp.points[1].co = (0.02, 0.0, 0.01 * i, 1.0)
        f_obj = bpy.data.objects.new("Angelo_Feathers", cd_f)
        sc.collection.objects.link(f_obj)
        r_f = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "SETUP", "groom_object": f_obj.name, "surface_object": head.name},
        })
        self.assertFalse(r_f["ok"])
        self.assertEqual(r_f["code"], "UNSUPPORTED")

        # Polygon MESH without particle hair refused with hair_physics_rig suggestion
        bpy.ops.mesh.primitive_cube_add(size=0.2)
        poly_hair = bpy.context.active_object
        poly_hair.name = "PolyHairMesh"
        r_poly = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "SETUP", "groom_object": poly_hair.name},
        })
        self.assertFalse(r_poly["ok"])
        self.assertEqual(r_poly["code"], "UNSUPPORTED")
        self.assertEqual((r_poly.get("recovery") or {}).get("kind"), "hair_physics_rig")

        # Particle Hair MESH with children enabled converts GUIDES ONLY
        ps_mod = head.modifiers.new("HairPS", "PARTICLE_SYSTEM")
        ps = ps_mod.particle_system
        ps.settings.type = "HAIR"
        ps.settings.count = 12
        ps.settings.hair_step = 4
        ps.settings.child_type = "SIMPLE"
        ps.settings.child_percent = 10
        ps.settings.rendered_child_count = 10
        sc.view_layers[0].update()
        r_ps = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {"operation": "SETUP", "groom_object": head.name},
        })
        self.assertTrue(r_ps["ok"], r_ps)
        self.assertEqual(r_ps["details"]["guide_count"], 12)
        self.assertEqual(ps.settings.child_type, "SIMPLE")  # Restored cleanly!

    def test_04_sim_cache_disk_bake_staleness_and_abc_guard(self):
        sc = _reset_scene()
        _arm, head, hair, _ = _make_skinned_head_and_hair(sc, n_strands=16, n_pts=10)
        ctx = v260_card_ctx.LiveCardContext(sc, sc.view_layers[0])
        rec = hd_ops.apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "SETUP", "groom_object": hair.name, "surface_object": head.name,
                "preset": "NATURAL", "quality": "DRAFT", "frame_start": 1, "frame_end": 10,
            },
        })
        self.assertTrue(rec["ok"], rec)

        # UE5 rest-pose Alembic extractor must refuse simulated Hair Dynamics by default!
        with self.assertRaises(RefusalError):
            groom_abc_export.extract_curves_for_ue5_abc(hair)
        # Explicit allow_rest_pose=True still works
        rest_extract = groom_abc_export.extract_curves_for_ue5_abc(hair, allow_rest_pose=True)
        self.assertEqual(len(rest_extract["counts"]), 16)

        with tempfile.TemporaryDirectory(prefix="angelo_hd_bake_") as td:
            root = Path(td)
            blend_fp = root / "scene.blend"
            cache_root = root / "SimCache"
            with owned_paths.vouched_during([str(root)], folder=True):
                bpy.ops.wm.save_as_mainfile(filepath=str(blend_fp))

                # QUEUE_BAKE HAIR in sim_cache must refuse honestly (no fake .npz!)
                r_fake = sc_ops.apply_sim_cache_manage(ctx, {
                    "kind": "sim_cache_manage", "target": None,
                    "parameters": {"operation": "QUEUE_BAKE", "domain": "HAIR", "sim_name": hair.name, "cache_dir": str(cache_root)},
                })
                self.assertFalse(r_fake["ok"])
                self.assertEqual(r_fake["code"], "USE_BAKE_SIMULATION")

                # Real native Simulation Zone disk bake -> .blob + .json verified by SimCacheStore!
                baked = hd_bake.bake_hair_dynamics_to_sim_cache(sc, hair, cache_root=cache_root)
                self.assertEqual(baked["blob_frames"], 10)
                store = SimCacheStore(cache_root)
                insp_store = store.inspect("HAIR")
                self.assertEqual(len(insp_store["entries"]), 1)
                self.assertEqual(insp_store["entries"][0]["missing_files"], 0)
                self.assertFalse(insp_store["entries"][0]["stale"])

                insp = hd_measure.inspect_hair_dynamics(hair, sc)
                self.assertTrue(insp["cache"]["has_disk_bake"])
                self.assertFalse(insp["cache"]["is_stale"])
                self.assertIsNotNone(insp["measurements"])
                self.assertEqual(insp["measurements"]["nan_points"], 0)

                # Mutating preset flips staleness to True!
                hd_ops.apply_hair_dynamics_sim(ctx, {
                    "kind": "hair_dynamics_sim", "target": None,
                    "parameters": {"operation": "CONFIGURE", "groom_object": hair.name, "preset": "SILK"},
                })
                insp_stale = hd_measure.inspect_hair_dynamics(hair, sc)
                self.assertTrue(insp_stale["cache"]["is_stale"])

    def test_05_rollback_budget_catalog_and_demo_fixture(self):
        sc = _reset_scene()
        # Unrelated sentinel cube that must remain untouched by Hand-Sweep Demo
        bpy.ops.mesh.primitive_cube_add(size=0.3, location=(2.0, 0.0, 0.0))
        sentinel = bpy.context.active_object
        sentinel.name = "SentinelCube"

        # 5A. Demo fixture spawns cleanly and is idempotent on re-run
        d1 = hd_bake.build_hand_sweep_demo_fixture(sc, preset="NATURAL", quality="DRAFT")
        self.assertTrue(d1["ok"], d1)
        self.assertIn("SentinelCube", sc.objects)
        hair_obj = bpy.data.objects[d1["hair_object"]]
        d2 = hd_bake.build_hand_sweep_demo_fixture(sc, preset="SILK", quality="DRAFT")
        self.assertTrue(d2["ok"], d2)
        self.assertIn("SentinelCube", sc.objects)
        hair_obj = bpy.data.objects[d2["hair_object"]]

        # 5B. action_budget admits verified Angelo Hair Dynamics stack, refuses unknown GN modifier
        bound = hd_bake.verified_curves_modifier_budget(hair_obj, action_budget.MAX_EVALUATED_VERTICES)
        self.assertGreater(bound, 0)
        bogus_ng = bpy.data.node_groups.new("UntrustedCurveMod", "GeometryNodeTree")
        bogus_mod = hair_obj.modifiers.new("Bogus", "NODES")
        bogus_mod.node_group = bogus_ng
        with self.assertRaises(RefusalError) as cm:
            hd_bake.verified_curves_modifier_budget(hair_obj, action_budget.MAX_EVALUATED_VERTICES)
        self.assertEqual(cm.exception.code, "UNSUPPORTED")
        hair_obj.modifiers.remove(bogus_mod)
        bpy.data.node_groups.remove(bogus_ng)

        # 5C. scene_catalog_graphs admits verified Angelo_HairDynamics modifier
        class _MetaStub:
            def resource(self, tree):
                return {"name": tree.name}

            def settings(self, _tree, _fields):
                return {}

            def safe_value(self, v):
                return v

        class _WorkStub:
            def take(self, items=1):
                pass

        dyn_mod = hair_obj.modifiers[hd_spec.HAIR_DYNAMICS_MOD_NAME]
        cat_meta = cat_graphs.read_catalog_geometry(dyn_mod, _MetaStub(), _WorkStub())
        self.assertEqual(cat_meta["scope"], "ANGELO_HAIR_DYNAMICS_V1")
        self.assertEqual(cat_meta["socket_values"]["mode"], "Physics")

        # 5D. Journaled rollback restores scene to zero leaked proxies/collections/modifiers on mid-commit failure
        sc2 = _reset_scene()
        _arm, head, hair, _ = _make_skinned_head_and_hair(sc2, n_strands=16, n_pts=10)
        hand = _make_five_digit_hand(sc2)
        objs_before = set(bpy.data.objects.keys())
        cols_before = set(bpy.data.collections.keys())
        mods_before = list(hair.modifiers.keys())
        journal = []

        class _JournalCtx:
            is_live_card = True

            def __init__(self, scene, uj):
                self.scene = scene
                self.view_layer = scene.view_layers[0]
                self.undo_journal = uj

        orig_build = hd_ops.build_hair_dynamics_stack
        try:
            def _boom(*_a, **_kw):
                raise RuntimeError("injected mid-commit fault")
            hd_ops.build_hair_dynamics_stack = _boom
            with self.assertRaises(RuntimeError):
                hd_ops.apply_hair_dynamics_sim(_JournalCtx(sc2, journal), {
                    "kind": "hair_dynamics_sim", "target": None,
                    "parameters": {
                        "operation": "SETUP", "groom_object": hair.name, "surface_object": head.name,
                        "collider_objects": [hand.name], "collider_role": "HAND",
                    },
                })
        finally:
            hd_ops.build_hair_dynamics_stack = orig_build

        # Execute rollback journal in reverse order!
        for fn in reversed(journal):
            fn()
        self.assertEqual(set(bpy.data.objects.keys()), objs_before)
        self.assertEqual(set(bpy.data.collections.keys()), cols_before)
        self.assertEqual(list(hair.modifiers.keys()), mods_before)
        self.assertNotIn(hd_spec.HAIR_DYNAMICS_PROP, hair)

    def test_06_scene_program_preview_apply_undo_and_f3_operators(self):
        from program_qa_helpers import commit_operator, commit_qa_job
        from angelo_agent import native_programs, scene_queries, scene_settings, tool_specs, v27_char_ui
        from angelo_agent.agent_catalog_examples import execute_read_only_program, is_read_only_operation

        sc = _reset_scene()
        _arm, head, hair, _ = _make_skinned_head_and_hair(sc, n_strands=16, n_pts=10)
        hand = _make_five_digit_hand(sc)
        sc.frame_set(1)
        bpy.context.view_layer.update()
        hair_name, head_name, hand_name = hair.name, head.name, hand.name

        prev_undo = bpy.context.preferences.edit.use_global_undo
        bpy.context.preferences.edit.use_global_undo = True
        report = {}
        commit_cls = commit_operator(report)
        bpy.utils.register_class(commit_cls)
        try:
            def _run_program(window, args):
                bpy.context.view_layer.update()
                canonical = tool_specs.validate_call("angelo_scene_program", args)
                approved = native_programs.precondition(window, "angelo_scene_program", canonical)
                job = native_programs.begin(
                    window, "angelo_scene_program", canonical, approved_obligations=approved.obligations,
                )
                staged = {}
                for _ in range(4096):
                    staged = job.poll()
                    if staged.get("final") or staged.get("ready_to_commit"):
                        break
                if staged.get("ready_to_commit"):
                    commit_qa_job(job)
                    staged = job.result or staged
                bpy.context.view_layer.update()
                return staged

            win = bpy.context.window
            scene_queries.invalidate()
            obs = scene_queries.execute(win, "angelo_scene_search", {"limit": 50})
            by_name = {item["name"]: item["object"] for item in obs["objects"]}
            det_hair = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[hair_name]})
            det_head = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[head_name]})
            det_rig = scene_queries.execute(win, "angelo_scene_object", {"object": by_name["HeadRig"]})
            det_hand = scene_queries.execute(win, "angelo_scene_object", {"object": by_name[hand_name]})
            scn_info = scene_settings.execute(win, {})
            b_scene = {"handle": scn_info["handle"], "revision": scn_info["revision"]}
            b_hair = {"handle": det_hair["object"], "revision": det_hair["object_revision"]}
            b_head = {"handle": det_head["object"], "revision": det_head["object_revision"]}
            b_rig = {"handle": det_rig["object"], "revision": det_rig["object_revision"]}
            b_hand = {"handle": det_hand["object"], "revision": det_hand["object_revision"]}

            # 1. Read-only INSPECT fast-path
            insp_op = {
                "kind": "hair_dynamics_sim", "target": b_scene["handle"],
                "parameters": {"operation": "INSPECT", "groom_object": b_hair["handle"]},
            }
            self.assertTrue(is_read_only_operation(insp_op))
            ro_args = tool_specs.validate_call("angelo_scene_program", {
                "mode": "APPLY", "read_set": [b_scene, b_hair], "write_set": [], "operations": [insp_op],
            })
            ro_res = execute_read_only_program(win, ro_args)
            self.assertIsNotNone(ro_res)
            self.assertTrue(ro_res["success"] and ro_res["read_only"] and not ro_res["scene_changed"])
            self.assertFalse(ro_res["operation_results"][0]["result"]["details"]["configured"])

            # 2. PREVIEW leaves live scene & datablock counts completely untouched!
            objs_before = set(bpy.data.objects.keys())
            cols_before = set(bpy.data.collections.keys())
            ops_setup = [{
                "kind": "hair_dynamics_sim", "target": b_scene["handle"],
                "parameters": {
                    "operation": "SETUP",
                    "groom_object": b_hair["handle"],
                    "surface_object": b_head["handle"],
                    "collider_objects": [b_hand["handle"]],
                    "collider_role": "HAND",
                    "preset": "NATURAL",
                    "quality": "GOOD",
                },
            }]
            prev = _run_program(win, {
                "mode": "PREVIEW", "read_set": [b_hand, b_rig], "write_set": [b_scene, b_hair, b_head], "operations": ops_setup,
            })
            self.assertEqual(prev.get("status"), "preview", prev)
            self.assertEqual(set(bpy.data.objects.keys()), objs_before)
            self.assertEqual(set(bpy.data.collections.keys()), cols_before)
            self.assertNotIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, bpy.data.objects[hair_name].modifiers)

            # 3. APPLY commits cleanly & supports atomic Undo / Redo!
            bpy.ops.ed.undo_push(message="before_hair_dynamics_program")
            app = _run_program(win, {
                "mode": "APPLY", "read_set": [b_hand, b_rig], "write_set": [b_scene, b_hair, b_head], "operations": ops_setup,
            })
            self.assertEqual(app.get("status"), "committed", app)
            self.assertIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, bpy.data.objects[hair_name].modifiers)

            bpy.ops.ed.undo()
            self.assertNotIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, bpy.data.objects[hair_name].modifiers)
            bpy.ops.ed.redo()
            self.assertIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, bpy.data.objects[hair_name].modifiers)

            # 4. Registered F3 operators (registered through v27_char_ui) execute cleanly
            if not hasattr(bpy.types, "ANGELO_OT_v27_char_card"):
                v27_char_ui.register()
            self.assertTrue(hasattr(bpy.types, "ANGELO_OT_hair_dynamics_setup"))
            self.assertTrue(hasattr(bpy.types, "ANGELO_OT_hair_dynamics_remove"))
            bpy.ops.object.select_all(action="DESELECT")
            live_hair = bpy.data.objects[hair_name]
            live_hair.select_set(True)
            bpy.context.view_layer.objects.active = live_hair
            self.assertEqual(bpy.ops.angelo.hair_dynamics_remove(), {"FINISHED"})
            self.assertNotIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, live_hair.modifiers)
            self.assertEqual(bpy.ops.angelo.hair_dynamics_setup(preset="SILK", quality="DRAFT"), {"FINISHED"})
            self.assertIn(hd_spec.HAIR_DYNAMICS_MOD_NAME, live_hair.modifiers)
        finally:
            bpy.utils.unregister_class(commit_cls)
            bpy.context.preferences.edit.use_global_undo = prev_undo


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestBlenderV400HairDynamics)
    runner = unittest.TextTestRunner(verbosity=2)
    res = runner.run(suite)
    if not res.wasSuccessful():
        sys.exit(1)
    print("ANGELO_HAIR_DYNAMICS_V400_TEST_OK")
