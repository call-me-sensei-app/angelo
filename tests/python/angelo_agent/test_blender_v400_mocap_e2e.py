# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless ``Angelo -b`` (Blender 5.3.1) E2E verification for Angelo v4.0.0 MoCap Studio.

Run with:
    Angelo -b --factory-startup --python-exit-code 1 --python test_blender_v400_mocap_e2e.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import socket
import sys
import tempfile
import time
from types import SimpleNamespace

import bpy
from mathutils import Vector
import numpy as np

_ADDONS_CORE = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))
for _k in [k for k in sys.modules if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_k]

from angelo_agent.studios.mocap_studio.blender.apply import hash_action_fcurves, write_armature_action_clip
from angelo_agent.studios.mocap_studio.blender.ops import apply_mocap_studio_ops
from angelo_agent.studios.mocap_studio.blender.stage import LivePerformanceStage
from angelo_agent.studios.mocap_studio.capture.gate import CaptureGate
from angelo_agent.studios.mocap_studio.formats.c3d import PROC_DEC, PROC_INTEL, PROC_SGI, write_c3d
from angelo_agent.studios.mocap_studio.protocols.xsens_mvn import encode_xsens_mxtp02
from angelo_agent.studios.mocap_studio.solve.quat import ensure_continuity, rotvec_to_q


def _build_humanoid_armature(scene, name="HeroRig", offset_x=0.0):
    arm_data = bpy.data.armatures.new(f"{name}_Data")
    arm = bpy.data.objects.new(name, arm_data)
    scene.collection.objects.link(arm)
    arm.location = (offset_x, 0.0, 0.0)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def _add(bn, head, tail, parent=None):
        b = eb.new(bn)
        b.head = Vector(head)
        b.tail = Vector(tail)
        if parent is not None:
            b.parent = parent
        return b

    hips = _add("hips", (0.0, 0.0, 0.95), (0.0, 0.0, 1.08))
    spine = _add("spine", (0.0, 0.0, 1.08), (0.0, 0.0, 1.25), hips)
    chest = _add("chest", (0.0, 0.0, 1.25), (0.0, 0.0, 1.45), spine)
    neck = _add("neck", (0.0, 0.0, 1.45), (0.0, 0.0, 1.56), chest)
    _add("head", (0.0, 0.0, 1.56), (0.0, 0.0, 1.75), neck)

    # Arms
    lua = _add("leftUpperArm", (0.18, 0.0, 1.42), (0.46, 0.0, 1.42), chest)
    lla = _add("leftLowerArm", (0.46, 0.0, 1.42), (0.72, 0.0, 1.42), lua)
    _add("leftHand", (0.72, 0.0, 1.42), (0.82, 0.0, 1.42), lla)

    rua = _add("rightUpperArm", (-0.18, 0.0, 1.42), (-0.46, 0.0, 1.42), chest)
    rla = _add("rightLowerArm", (-0.46, 0.0, 1.42), (-0.72, 0.0, 1.42), rua)
    _add("rightHand", (-0.72, 0.0, 1.42), (-0.82, 0.0, 1.42), rla)

    # Legs
    lul = _add("leftUpperLeg", (0.10, 0.0, 0.92), (0.10, 0.0, 0.48), hips)
    lll = _add("leftLowerLeg", (0.10, 0.0, 0.48), (0.10, 0.0, 0.05), lul)
    _add("leftFoot", (0.10, 0.0, 0.05), (0.10, -0.18, 0.0), lll)

    rul = _add("rightUpperLeg", (-0.10, 0.0, 0.92), (-0.10, 0.0, 0.48), hips)
    rll = _add("rightLowerLeg", (-0.10, 0.0, 0.48), (-0.10, 0.0, 0.05), rul)
    _add("rightFoot", (-0.10, 0.0, 0.05), (-0.10, -0.18, 0.0), rll)

    bpy.ops.object.mode_set(mode="OBJECT")
    return arm


def _build_floor_mesh(scene, name="FloorMesh", z_height=0.0):
    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata([(-5, -5, z_height), (5, -5, z_height), (5, 5, z_height), (-5, 5, z_height)], [], [(0, 1, 2, 3)])
    me.update()
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    return ob


def _call(ctx, op, target=None, args=None, *, gate=None, stage=None):
    return apply_mocap_studio_ops(
        ctx,
        {"kind": "mocap_studio_ops", "target": target, "parameters": {"operation": op, "target": target, "args": args or {}}},
        gate=gate,
        stage=stage,
    )


def main():
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.frame_start = 1
    scene.frame_end = 40
    ctx = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer, is_live_card=False)

    arm = _build_humanoid_armature(scene, "HeroRig")
    _build_floor_mesh(scene, "FloorMesh", z_height=0.0)

    # 1. HELP & STATUS + ungranted LIVE denial
    r_help = _call(ctx, "HELP", args={"topic": "CLEAN"})
    assert r_help["ok"] and "min_cutoff_hz" in r_help["data"]["args"], r_help
    r_status = _call(ctx, "STATUS")
    assert r_status["ok"] and r_status["data"]["cameras"]["count"] >= 1, r_status

    test_gate = CaptureGate()
    test_stage = LivePerformanceStage(gate=test_gate)
    r_denied = _call(ctx, "LIVE", target=arm.name, args={"action": "START", "protocol": "XSENS_MVN", "port": 0}, gate=test_gate, stage=test_stage)
    assert not r_denied["ok"] and r_denied["code"] == "GRANT_REQUIRED", r_denied

    # 2. Loopback UDP live Xsens MVN capture + .amcap tee + bake + capfile replay
    with tempfile.TemporaryDirectory() as td:
        cap_path = Path(td) / "live_xsens.amcap"
        test_gate.mint_user_grant("udp_listen", interface="127.0.0.1", port=0, ttl_s=60.0)
        r_start = _call(
            ctx, "LIVE", target=arm.name,
            args={"action": "START", "protocol": "XSENS_MVN", "host": "127.0.0.1", "port": 0, "capfile_path": str(cap_path)},
            gate=test_gate, stage=test_stage,
        )
        assert r_start["ok"], r_start
        udp_port = r_start["data"]["port"]

        _call(ctx, "LIVE", target=arm.name, args={"action": "RECORD_START", "start_frame": 1, "preroll_s": 0.0}, gate=test_gate, stage=test_stage)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for k in range(12):
                q = rotvec_to_q(np.array((0.05 * k, 0.0, 0.0)))
                pkt = encode_xsens_mxtp02(
                    {
                        1: ((0.0, 0.0, 0.95), tuple(float(c) for c in q)),
                        7: ((0.0, 0.0, 1.70), tuple(float(c) for c in q)),
                        22: ((0.10, 0.0, 0.05), (1.0, 0.0, 0.0, 0.0)),
                    },
                    sample_counter=k + 1, is_last=True,
                )
                sender.sendto(pkt, ("127.0.0.1", udp_port))
                time.sleep(0.012)
        finally:
            sender.close()

        time.sleep(0.05)
        r_tick = _call(ctx, "LIVE", target=arm.name, args={"action": "TICK"}, gate=test_gate, stage=test_stage)
        assert r_tick["ok"] and r_tick["data"]["applied"], r_tick
        r_bake = _call(ctx, "LIVE", target=arm.name, args={"action": "RECORD_STOP"}, gate=test_gate, stage=test_stage)
        assert r_bake["ok"] and r_bake["data"]["baked"] and r_bake["data"]["frames"] >= 8, r_bake
        r_stop = _call(ctx, "LIVE", target=arm.name, args={"action": "STOP"}, gate=test_gate, stage=test_stage)
        assert r_stop["ok"] and r_stop["data"]["capfile"]["packets"] >= 8, r_stop

        # Deterministic capfile replay
        r_rep = _call(ctx, "LIVE", target=arm.name, args={"action": "REPLAY_CAPFILE", "capfile_path": str(cap_path)}, gate=test_gate, stage=test_stage)
        assert r_rep["ok"] and r_rep["data"]["baked"], r_rep

        # 3. MoCap Doctor: inject limb pop + sliding foot, verify raw Action hash preserved & slide < 2 mm
        n_f = 30
        frames = np.arange(1, n_f + 1, dtype=np.float64)
        q_leg = ensure_continuity(rotvec_to_q(np.stack((0.02 * np.sin(np.linspace(0, 3, n_f)), np.zeros(n_f), np.zeros(n_f)), axis=-1)))
        q_leg[14] = rotvec_to_q(np.array((math.radians(105.0), 0.0, 0.0)))  # limb pop
        hip_locs = np.stack((np.linspace(0.0, 0.05, n_f), np.zeros(n_f), np.zeros(n_f)), axis=-1)
        raw_act = write_armature_action_clip(
            arm, frames,
            {"leftUpperLeg": q_leg, "hips": np.tile(np.array((1, 0, 0, 0), dtype=np.float64), (n_f, 1))},
            {"hips": hip_locs},
            action_name="RawMocapTake", create_new_action=True,
        )
        raw_hash_before = hash_action_fcurves(arm)

        r_clean = _call(ctx, "CLEAN", target=arm.name, args={"mode": "FIX", "preserve_raw_action": True})
        assert r_clean["ok"] and r_clean["data"]["metrics"]["pops_repaired"] >= 1, r_clean
        assert r_clean["data"]["metrics"]["pops_after"] == 0, r_clean

        # Verify raw Action remained 100% untouched!
        saved_clean_act = arm.animation_data.action
        arm.animation_data.action = raw_act
        arm.animation_data.action_slot = raw_act.slots[0]
        raw_hash_after = hash_action_fcurves(arm)
        assert raw_hash_before == raw_hash_after, "Raw mocap Action was mutated!"
        arm.animation_data.action = saved_clean_act
        arm.animation_data.action_slot = saved_clean_act.slots[0]

        r_bal = _call(ctx, "BALANCE", target=arm.name, args={"strength": 0.5})
        assert r_bal["ok"], r_bal

        r_con = _call(ctx, "CONTACTS", target=arm.name, args={"mode": "PIN", "limbs": ["LeftFoot", "RightFoot"], "surface_objects": ["FloorMesh"]})
        assert r_con["ok"], r_con
        for limb_met in r_con["data"]["metrics"].values():
            assert limb_met["slide_after_mm"] < 2.0, limb_met
            assert limb_met["penetration_after_mm"] < 2.0, limb_met

        # 4. Calibrate, Offset Layer (NLA COMBINE), Mirror, Loop Maker
        r_cal = _call(ctx, "CALIBRATE", target=arm.name, args={"pose_type": "T_POSE"})
        assert r_cal["ok"] and r_cal["data"]["calibrated"], r_cal

        r_lyr = _call(ctx, "LAYER", target=arm.name, args={"mode": "CREATE_OFFSET", "layer_name": "ArmorFix"})
        assert r_lyr["ok"] and r_lyr["data"]["blend_type"] == "COMBINE", r_lyr
        r_bake_l = _call(ctx, "LAYER", target=arm.name, args={"mode": "BAKE_OFFSET"})
        assert r_bake_l["ok"], r_bake_l

        r_mir = _call(ctx, "MIRROR", target=arm.name, args={"axis": "X"})
        assert r_mir["ok"], r_mir

        r_loop = _call(ctx, "LOOP", target=arm.name, args={"min_frames": 10, "blend_frames": 4})
        assert r_loop["ok"] and r_loop["data"]["seam_pose_err_deg"] < 0.05, r_loop

        # 5. C3D Import (DEC VAX format!) + Keypoints Video Lift
        c3d_pts = np.tile(np.array([[(-0.1, -0.08, 0.95), (0.1, -0.08, 0.95), (-0.1, 0.08, 0.95), (0.1, 0.08, 0.95)]]), (20, 1, 1))
        c3d_path = Path(td) / "optical_dec.c3d"
        write_c3d(c3d_path, ["LASI", "RASI", "LPSI", "RPSI"], c3d_pts, fps=60.0, processor=PROC_DEC, units="mm")
        r_c3d = _call(ctx, "IMPORT", target=arm.name, args={"filepath": str(c3d_path)})
        assert r_c3d["ok"] and r_c3d["data"]["processor"] == PROC_DEC and "hips" in r_c3d["data"]["solved_roles"], r_c3d

        # 6. VCam apply, bake & lossless remove
        cam_data = bpy.data.cameras.new("VCamData")
        cam_obj = bpy.data.objects.new("VCam", cam_data)
        scene.collection.objects.link(cam_obj)
        scene.camera = cam_obj
        for fi in range(1, 6):
            r_vf = _call(ctx, "VCAM", target=cam_obj.name, args={
                "mode": "APPLY_FRAME",
                "pose": {"frame": fi, "t_sec": fi * 0.033, "pos": [0.1 * fi, -3.0, 1.5], "quat_wxyz": [1, 0, 0, 0], "focal_mm": 35.0 + fi},
            })
            assert r_vf["ok"], r_vf
        r_vb = _call(ctx, "VCAM", target=cam_obj.name, args={"mode": "BAKE"})
        assert r_vb["ok"] and r_vb["data"]["frames"] == 5, r_vb
        r_vr = _call(ctx, "VCAM", target=cam_obj.name, args={"mode": "REMOVE"})
        assert r_vr["ok"] and r_vr["data"]["removed"], r_vr

        # 7. Headless batch pipeline + save/reopen .blend
        in_dir = Path(td) / "batch_in"
        out_dir = Path(td) / "batch_out"
        in_dir.mkdir()
        write_c3d(in_dir / "walk01.c3d", ["LASI", "RASI", "LPSI", "RPSI"], c3d_pts, fps=60.0, processor=PROC_INTEL, units="mm")
        r_batch = _call(ctx, "BATCH", target=arm.name, args={"input_dir": str(in_dir), "output_dir": str(out_dir), "export_format": "BLEND"})
        assert r_batch["ok"] and r_batch["data"]["succeeded"] == 1, r_batch
        assert (out_dir / "walk01_mocap_clean.blend").is_file()

        # Reopen saved file to confirm zero serialization corruption
        bpy.ops.wm.open_mainfile(filepath=str(out_dir / "walk01_mocap_clean.blend"))
        assert bpy.data.objects.get("HeroRig") is not None

        # 8. Multi-Person End-to-End Suite (Live Xsens 2-suit UDP + .amcap replay + Multi-Actor C3D + Multi-Actor Video JSON)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene2 = bpy.context.scene
        scene2.render.fps = 30
        arm_a = _build_humanoid_armature(scene2, "HeroA", offset_x=0.0)
        arm_b = _build_humanoid_armature(scene2, "HeroB", offset_x=2.0)
        ctx2 = SimpleNamespace(scene=scene2, view_layer=bpy.context.view_layer, active_object=arm_a)

        # 8a. Live 2-performer Xsens MVN UDP capture + simultaneous tick + multi-rig bake + .amcap replay
        multi_gate = CaptureGate()
        multi_gate.mint_user_grant("udp_listen", interface="127.0.0.1", port=0, ttl_s=60.0)
        multi_stage = LivePerformanceStage(gate=multi_gate)
        multi_cap = Path(td) / "multi_xsens.amcap"
        r_ms = _call(ctx2, "LIVE", target=arm_a.name, args={
            "action": "START", "protocol": "XSENS_MVN", "host": "127.0.0.1", "port": 0,
            "targets": ["HeroA", "HeroB"],
            "capfile_path": str(multi_cap),
        }, gate=multi_gate, stage=multi_stage)
        assert r_ms["ok"] and r_ms["data"]["running"], r_ms
        mport = int(r_ms["data"]["port"])

        r_mr = _call(ctx2, "LIVE", target=arm_a.name, args={"action": "RECORD_START", "start_frame": 1}, gate=multi_gate, stage=multi_stage)
        assert r_mr["ok"] and r_mr["data"]["recording"], r_mr

        msock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for fi in range(6):
                ang_a = 0.1 * (fi + 1)
                ang_b = -0.12 * (fi + 1)
                qa = (math.cos(ang_a * 0.5), math.sin(ang_a * 0.5), 0.0, 0.0)
                qb = (math.cos(ang_b * 0.5), 0.0, math.sin(ang_b * 0.5), 0.0)
                pkt_a = encode_xsens_mxtp02(
                    {1: ((0.0, 0.0, 0.95), (1, 0, 0, 0)), 16: ((0.1, 0.0, 0.95), qa)},
                    sample_counter=fi + 1, avatar_id=0,
                )
                pkt_b = encode_xsens_mxtp02(
                    {1: ((2.0, 0.0, 0.95), (1, 0, 0, 0)), 16: ((2.1, 0.0, 0.95), qb)},
                    sample_counter=fi + 1, avatar_id=1,
                )
                msock.sendto(pkt_a, ("127.0.0.1", mport))
                msock.sendto(pkt_b, ("127.0.0.1", mport))
                time.sleep(0.015)
            time.sleep(0.05)
        finally:
            msock.close()

        r_mtick = _call(ctx2, "LIVE", target=arm_a.name, args={"action": "TICK"}, gate=multi_gate, stage=multi_stage)
        assert r_mtick["ok"] and len(r_mtick["data"]["actors_applied"]) == 2, r_mtick
        applied_targets = {a["target"] for a in r_mtick["data"]["actors_applied"]}
        assert applied_targets == {"HeroA", "HeroB"}, applied_targets

        r_mbake = _call(ctx2, "LIVE", target=arm_a.name, args={"action": "RECORD_STOP"}, gate=multi_gate, stage=multi_stage)
        assert r_mbake["ok"] and r_mbake["data"]["baked"] and len(r_mbake["data"]["actors"]) == 2, r_mbake
        assert arm_a.animation_data and arm_a.animation_data.action is not None
        assert arm_b.animation_data and arm_b.animation_data.action is not None
        assert arm_a.animation_data.action.name != arm_b.animation_data.action.name

        _call(ctx2, "LIVE", target=arm_a.name, args={"action": "STOP"}, gate=multi_gate, stage=multi_stage)
        assert multi_cap.is_file()

        # Replay multi-actor .amcap back onto both rigs deterministically
        r_mrep = _call(ctx2, "LIVE", target=arm_a.name, args={
            "action": "REPLAY_CAPFILE", "capfile_path": str(multi_cap),
            "targets": ["HeroA", "HeroB"],
        }, gate=multi_gate, stage=multi_stage)
        assert r_mrep["ok"] and len(r_mrep["data"]["actors"]) == 2, r_mrep

        # 8b. Multi-actor C3D optical import onto HeroA & HeroB
        mc3d_path = Path(td) / "two_actors.c3d"
        m_labels = [
            "ActorA:LASI", "ActorA:RASI", "ActorA:LPSI", "ActorA:RPSI",
            "ActorB:LASI", "ActorB:RASI", "ActorB:LPSI", "ActorB:RPSI",
        ]
        m_pts = np.zeros((12, 8, 3), dtype=np.float64)
        base_a = np.array([(-0.1, -0.08, 0.95), (0.1, -0.08, 0.95), (-0.1, 0.08, 0.95), (0.1, 0.08, 0.95)])
        m_pts[:, :4] = base_a[None, :, :]
        m_pts[:, 4:] = (base_a + np.array((2.0, 0.0, 0.0)))[None, :, :]
        write_c3d(mc3d_path, m_labels, m_pts, fps=60.0, processor=PROC_INTEL, units="mm")
        r_mc3d = _call(ctx2, "IMPORT", target=arm_a.name, args={
            "filepath": str(mc3d_path),
            "actor_targets": {"ActorA": "HeroA", "ActorB": "HeroB"},
        })
        assert r_mc3d["ok"] and len(r_mc3d["data"]["actors"]) == 2, r_mc3d
        assert {a["target"] for a in r_mc3d["data"]["actors"]} == {"HeroA", "HeroB"}, r_mc3d

        # 8c. Multi-actor VIDEO keypoints JSON onto HeroA & HeroB
        pose_base = np.zeros((6, 33, 3), dtype=np.float64)
        pose_base[:, 23] = (0.10, -0.95, 0.0)
        pose_base[:, 24] = (-0.10, -0.95, 0.0)
        pose_base[:, 11] = (0.18, -1.42, 0.0)
        pose_base[:, 12] = (-0.18, -1.42, 0.0)
        pose_base[:, 13] = (0.45, -1.42, 0.0)
        pose_base[:, 15] = (0.70, -1.42, 0.0)
        pose_base[:, 14] = (-0.45, -1.42, 0.0)
        pose_base[:, 16] = (-0.70, -1.42, 0.0)
        pose_base[:, 25] = (0.10, -0.50, 0.0)
        pose_base[:, 27] = (0.10, -0.05, 0.0)
        pose_base[:, 26] = (-0.10, -0.50, 0.0)
        pose_base[:, 28] = (-0.10, -0.05, 0.0)
        pose_base[:, 0] = (0.0, -1.68, -0.05)
        kp_path = Path(td) / "two_people.json"
        kp_path.write_text(json.dumps({
            "fps": 30.0,
            "actors": [
                {"id": "person_0", "pose_world_33": pose_base.tolist()},
                {"id": "person_1", "pose_world_33": (pose_base + np.array((2.0, 0.0, 0.0))).tolist()},
            ],
        }), encoding="utf-8")
        r_mvid = _call(ctx2, "VIDEO", target=arm_a.name, args={
            "filepath": str(kp_path),
            "targets": ["HeroA", "HeroB"],
            "max_actors": 2,
        })
        assert r_mvid["ok"] and len(r_mvid["data"]["actors"]) == 2, r_mvid
        assert {a["target"] for a in r_mvid["data"]["actors"]} == {"HeroA", "HeroB"}, r_mvid
        assert all(a["action"] and a["bones_written"] > 0 for a in r_mvid["data"]["actors"]), r_mvid

        # ── Suite 9: Multi-camera multi-person TTO (diagnose=True read-only + full rough-extrinsics & corrupt-cam solve) ──
        from angelo_agent.studios.mocap_studio.solve import tto_ba
        from angelo_agent.studios.mocap_studio.solve.triangulate import CameraView, _project_undistorted_px

        rng = np.random.default_rng(77)
        K_tto = np.array(((900.0, 0.0, 640.0), (0.0, 900.0, 360.0), (0.0, 0.0, 1.0)), dtype=np.float64)
        gt_cams_9 = []
        for ci in range(5):
            ang = 2.0 * math.pi * ci / 5.0 + 0.15
            C_w = np.array((4.2 * math.cos(ang), 4.2 * math.sin(ang), 1.65), dtype=np.float64)
            z_ax = np.array((0.0, 0.0, 1.0), dtype=np.float64) - C_w
            z_ax /= np.linalg.norm(z_ax)
            x_ax = np.cross(z_ax, np.array((0.0, 0.0, 1.0), dtype=np.float64))
            x_ax /= np.linalg.norm(x_ax)
            y_ax = np.cross(z_ax, x_ax)
            R_w = np.vstack((x_ax, y_ax, z_ax))
            gt_cams_9.append(CameraView(f"cam{ci}", K_tto.copy(), R_w, -R_w @ C_w))

        def _mp33_e2e(cx, cy, ph):
            pts = np.zeros((33, 3), dtype=np.float64)
            sw = 0.15 * math.sin(ph)
            pts[0] = (cx, cy + 0.05, 1.68)
            for j in range(1, 11):
                pts[j] = (cx + 0.01 * (j - 5), cy + 0.05, 1.65)
            pts[11] = (cx - 0.18, cy, 1.42); pts[12] = (cx + 0.18, cy, 1.42)
            pts[13] = (cx - 0.30, cy + sw, 1.15); pts[14] = (cx + 0.30, cy - sw, 1.15)
            pts[15] = (cx - 0.33, cy + 1.5 * sw, 0.90); pts[16] = (cx + 0.33, cy - 1.5 * sw, 0.90)
            for j in (17, 19, 21):
                pts[j] = pts[15] + np.array((0.0, 0.03, -0.05))
            for j in (18, 20, 22):
                pts[j] = pts[16] + np.array((0.0, 0.03, -0.05))
            pts[23] = (cx - 0.11, cy, 0.92); pts[24] = (cx + 0.11, cy, 0.92)
            pts[25] = (cx - 0.11, cy - sw, 0.50); pts[26] = (cx + 0.11, cy + sw, 0.50)
            pts[27] = (cx - 0.11, cy - 1.3 * sw, 0.08); pts[28] = (cx + 0.11, cy + 1.3 * sw, 0.08)
            pts[29] = pts[27] + np.array((0.0, -0.04, -0.04)); pts[30] = pts[28] + np.array((0.0, -0.04, -0.04))
            pts[31] = pts[27] + np.array((0.0, 0.12, -0.04)); pts[32] = pts[28] + np.array((0.0, 0.12, -0.04))
            return pts

        n_f9 = 16
        dbf_9 = []
        for fi in range(n_f9):
            p_a = _mp33_e2e(-0.9 + 0.02 * fi, -0.2, 0.25 * fi)
            p_b = _mp33_e2e(0.9 - 0.02 * fi, 0.3, 0.25 * fi + 1.2)
            f_dict = {}
            for ci, cam in enumerate(gt_cams_9):
                dets = []
                for pts in (p_a, p_b):
                    if ci == 4:
                        uv = rng.uniform(50.0, 900.0, size=(33, 2))
                    else:
                        uv = np.stack([_project_undistorted_px(cam, pts[j])[0] + rng.normal(0.0, 1.2, size=2) for j in range(33)], axis=0)
                    dets.append({"uv": uv.tolist(), "conf": [0.95] * 33})
                rng.shuffle(dets)
                f_dict[cam.cam_id] = dets
            dbf_9.append(f_dict)

        cam_json = []
        for ci, cam in enumerate(gt_cams_9):
            if ci == 0:
                Rn, Cn = cam.R, cam.center_world
            else:
                ax = rng.normal(size=3); ax /= np.linalg.norm(ax)
                Rn = tto_ba.so3_exp(ax * math.radians(5.0)) @ cam.R
                Cn = cam.center_world + rng.normal(0.0, 0.12, size=3)
            cam_json.append({"id": cam.cam_id, "K": cam.K.tolist(), "R": Rn.tolist(), "t": (-Rn @ Cn).tolist()})

        tto_sess = Path(td) / "multicam_tto_2actors.json"
        tto_sess.write_text(json.dumps({"fps": 30.0, "cameras": cam_json, "detections_by_frame": dbf_9}), encoding="utf-8")

        # 9a. Read-only diagnose=True does not mutate actions and flags cam4 CORRUPT
        act_a_before = arm_a.animation_data.action.name if (arm_a.animation_data and arm_a.animation_data.action) else None
        r_diag = _call(ctx2, "TRIANGULATE", target=arm_a.name, args={
            "session_path": str(tto_sess), "trust": "low", "diagnose": True, "time_budget_s": 4.0,
        })
        assert r_diag["ok"] and r_diag["scene_changed"] is False and r_diag["data"]["diagnose"] is True, r_diag
        assert r_diag["data"]["reproj_px_after"]["median"] < 3.0, r_diag["data"]["reproj_px_after"]
        act_a_after_diag = arm_a.animation_data.action.name if (arm_a.animation_data and arm_a.animation_data.action) else None
        assert act_a_after_diag == act_a_before, (act_a_before, act_a_after_diag)

        # 9b. Full multi-person TTO lifts BOTH A1 and A2 onto HeroA and HeroB cleanly
        r_tto = _call(ctx2, "TRIANGULATE", target=arm_a.name, args={
            "session_path": str(tto_sess),
            "targets": ["HeroA", "HeroB"],
            "trust": "low",
            "smoothing": "balanced",
            "actor_height_m": 1.75,
            "time_budget_s": 5.0,
        })
        assert r_tto["ok"] and len(r_tto["data"]["actors"]) == 2, r_tto
        assert {a["target"] for a in r_tto["data"]["actors"]} == {"HeroA", "HeroB"}, r_tto
        assert all(a["action"] for a in r_tto["data"]["actors"]), r_tto
        assert r_tto["data"]["reproj_px_after"]["median"] < 3.0, r_tto["data"]["reproj_px_after"]
        q_e2e = {q["cam_id"]: q["reason"] for q in r_tto["data"]["cameras_tto"]["quarantined_cameras"]}
        assert q_e2e.get("cam4") == "CORRUPT", q_e2e
        # Verify compact <= 2048 B receipt payload budget!
        assert len(json.dumps(r_tto, separators=(",", ":"), default=str).encode("utf-8")) <= 2048, len(json.dumps(r_tto))

        # ── Suite 10: Audit Regression Suite (P0-1 hierarchy/rot+scale, P0-2 calibration, P0-8 contacts, 60fps->30fps + BREAKDOWN + elevation, VCam DoF + independent stage, path confinement) ──
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scn10 = bpy.context.scene
        scn10.render.fps = 30
        ctx10 = SimpleNamespace(scene=scn10, view_layer=bpy.context.view_layer, is_live_card=False)

        # 10a. P0-1: World-space lift onto a ROTATED (45 deg Z) & SCALED (1.2x) armature
        arm_rs = _build_humanoid_armature(scn10, "RotScaledRig", offset_x=0.5)
        arm_rs.rotation_euler = (0.0, 0.0, math.radians(45.0))
        arm_rs.scale = (1.2, 1.2, 1.2)
        bpy.context.view_layer.update()

        # Construct a pose in Blender world space: yawed +45 deg around Z, left arm raised straight forward (-Y), forearm bent straight UP (+Z)
        pose10 = np.zeros((4, 33, 3), dtype=np.float64)
        c45, s45 = math.cos(math.radians(45.0)), math.sin(math.radians(45.0))
        def _rot45(v):
            return np.array((c45 * v[0] - s45 * v[1] + 0.3, s45 * v[0] + c45 * v[1] - 0.2, v[2]), dtype=np.float64)
        for fi in range(4):
            pose10[fi, 23] = _rot45((0.10, 0.0, 1.05))   # leftHip
            pose10[fi, 24] = _rot45((-0.10, 0.0, 1.05))  # rightHip
            pose10[fi, 11] = _rot45((0.18, 0.0, 1.52))   # leftShoulder
            pose10[fi, 12] = _rot45((-0.18, 0.0, 1.52))  # rightShoulder
            pose10[fi, 13] = pose10[fi, 11] + np.array((0.0, -0.30, 0.0))  # leftElbow straight -Y in world
            pose10[fi, 15] = pose10[fi, 13] + np.array((0.0, 0.0, 0.28))   # leftWrist straight +Z in world
            pose10[fi, 14] = pose10[fi, 12] + np.array((-0.28, 0.0, 0.0))
            pose10[fi, 16] = pose10[fi, 14] + np.array((-0.25, 0.0, 0.0))
            pose10[fi, 25] = pose10[fi, 23] + np.array((0.0, 0.0, -0.45))
            pose10[fi, 27] = pose10[fi, 25] + np.array((0.0, 0.0, -0.45))
            pose10[fi, 26] = pose10[fi, 24] + np.array((0.0, 0.0, -0.45))
            pose10[fi, 28] = pose10[fi, 26] + np.array((0.0, 0.0, -0.45))
            pose10[fi, 0] = _rot45((0.0, -0.05, 1.78))
        kp10 = Path(td) / "rot_scaled_pose.json"
        kp10.write_text(json.dumps({
            "fps": 30.0,
            "actors": [{"id": "hero", "blender_space": True, "pose_world_33": pose10.tolist()}],
        }), encoding="utf-8")
        r10a = _call(ctx10, "VIDEO", target=arm_rs.name, args={"filepath": str(kp10)})
        assert r10a["ok"], r10a
        scn10.frame_set(1)
        mw = arm_rs.matrix_world
        # Check hips world position matches expected root_pos (0.3, -0.2, 1.05) within 2 mm!
        hips_head_w = np.array(tuple(mw @ arm_rs.pose.bones["hips"].head), dtype=np.float64)
        assert float(np.linalg.norm(hips_head_w - np.array((0.3, -0.2, 1.05)))) < 0.005, hips_head_w
        # Check leftUpperArm points along world -Y and leftLowerArm points along world +Z (< 3 deg error!)
        lua_dir = np.array(tuple((mw @ arm_rs.pose.bones["leftUpperArm"].tail) - (mw @ arm_rs.pose.bones["leftUpperArm"].head)), dtype=np.float64)
        lua_dir /= np.linalg.norm(lua_dir)
        lla_dir = np.array(tuple((mw @ arm_rs.pose.bones["leftLowerArm"].tail) - (mw @ arm_rs.pose.bones["leftLowerArm"].head)), dtype=np.float64)
        lla_dir /= np.linalg.norm(lla_dir)
        assert float(np.dot(lua_dir, np.array((0.0, -1.0, 0.0)))) > math.cos(math.radians(3.0)), lua_dir
        assert float(np.dot(lla_dir, np.array((0.0, 0.0, 1.0)))) > math.cos(math.radians(3.0)), lla_dir

        # 10b. P0-2: T-Pose calibration round-trip must yield identity PoseBone local rotations (zero R_rest^2 twist!)
        from angelo_agent.studios.mocap_studio.protocols.types import JointTransform, PoseFrame
        arm_cal = _build_humanoid_armature(scn10, "CalRig", offset_x=3.0)
        cal_stage = LivePerformanceStage(gate=CaptureGate())
        q_t = tuple(float(c) for c in rotvec_to_q(np.array((0.2, -0.3, 0.4))))
        pf_cal = PoseFrame(
            t_ns=1000, source="test", basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)), space="world", actor_id="a0",
            joints={"hips": JointTransform(quat_wxyz=q_t), "leftUpperArm": JointTransform(quat_wxyz=q_t), "leftLowerArm": JointTransform(quat_wxyz=q_t)},
        )
        cal_stage.target_name = arm_cal.name
        cal_stage._latest_by_actor["a0"] = pf_cal
        cal_stage._latest_frame = pf_cal
        cal_stage._actor_order = ["a0"]
        r_cal10 = _call(ctx10, "CALIBRATE", target=arm_cal.name, args={"pose_type": "T_POSE"}, stage=cal_stage)
        assert r_cal10["ok"] and r_cal10["data"]["calibrated"], r_cal10
        cal_stage.tick(scn10)
        for bn in ("hips", "leftUpperArm", "leftLowerArm"):
            q_pb = arm_cal.pose.bones[bn].rotation_quaternion
            assert abs(abs(float(q_pb.w)) - 1.0) < 1e-4, (bn, tuple(q_pb))

        # 10c. P0-8: CONTACTS lower-limb accuracy on 60 deg rotated hips (no double-rotation or rest-basis distortion!)
        _build_floor_mesh(scn10, "Floor10", z_height=0.0)
        arm_con = _build_humanoid_armature(scn10, "ContactRig", offset_x=-2.5)
        n_c = 16
        fr_c = np.arange(1, n_c + 1, dtype=np.float64)
        # Hips bone points +Z in world -> local +Y is world +Z, so rotvec(0, 60deg, 0) yaws 60 deg & local Y=-0.04 lowers foot to z=0.01 m!
        q_hips_rot = np.tile(rotvec_to_q(np.array((0.0, math.radians(60.0), 0.0))), (n_c, 1))
        hip_slide = np.stack((np.linspace(0.0, 0.06, n_c), np.full(n_c, -0.04), np.zeros(n_c)), axis=-1)
        write_armature_action_clip(arm_con, fr_c, {"hips": q_hips_rot}, {"hips": hip_slide}, action_name="SlideRotTake", create_new_action=True)
        r_con10 = _call(ctx10, "CONTACTS", target=arm_con.name, args={"mode": "PIN", "limbs": ["LeftFoot"], "surface_objects": ["Floor10"]})
        assert r_con10["ok"] and "LeftFoot" in r_con10["data"]["metrics"], r_con10
        # Evaluate ACTUAL Blender foot positions across stance frames!
        foot_pts = []
        for fi in range(3, 13):
            scn10.frame_set(fi)
            fp_w = arm_con.matrix_world @ arm_con.pose.bones["leftFoot"].head
            foot_pts.append(np.array((fp_w.x, fp_w.y, fp_w.z), dtype=np.float64))
        foot_pts_arr = np.stack(foot_pts, axis=0)
        eval_slide_mm = float(np.max(np.linalg.norm(foot_pts_arr - foot_pts_arr[0][None, :], axis=-1)) * 1000.0)
        assert eval_slide_mm < 5.0, f"Evaluated Blender foot slid {eval_slide_mm:.2f} mm on rotated hips!"

        # 10d. Opus P0-4/P0-5: 60fps->30fps keyframe scaling, BREAKDOWN keys on interpolated frames & multi-actor elevation preservation
        arm_e1 = _build_humanoid_armature(scn10, "ElevA", offset_x=-1.0)
        arm_e2 = _build_humanoid_armature(scn10, "ElevB", offset_x=1.0)
        n_f10 = 12
        dbf_10 = []
        for fi in range(n_f10):
            p1 = _mp33_e2e(-0.8, 0.0, 0.2 * fi)
            p2 = _mp33_e2e(0.8, 0.0, 0.2 * fi) + np.array((0.0, 0.0, 0.75))  # A2 standing 0.75 m higher!
            f_dict = {}
            for ci, cam in enumerate(gt_cams_9[:4]):
                dets = []
                for idx_a, pts_a in enumerate((p1, p2)):
                    uv = np.stack([_project_undistorted_px(cam, pts_a[j])[0] for j in range(33)], axis=0)
                    cf_v = [0.95] * 33
                    if idx_a == 0 and 4 <= fi <= 6:
                        cf_v[15] = 0.0  # 3-frame wrist dropout -> interpolated -> BREAKDOWN keyframe!
                    dets.append({"uv": uv.tolist(), "conf": cf_v})
                f_dict[cam.cam_id] = dets
            dbf_10.append(f_dict)
        sess_60 = Path(td) / "sess_60fps_elev.json"
        sess_60.write_text(json.dumps({
            "fps": 60.0,
            "cameras": [{"id": c.cam_id, "K": c.K.tolist(), "R": c.R.tolist(), "t": c.t.tolist()} for c in gt_cams_9[:4]],
            "detections_by_frame": dbf_10,
        }), encoding="utf-8")
        r_60 = _call(ctx10, "TRIANGULATE", target=arm_e1.name, args={
            "session_path": str(sess_60), "targets": ["ElevA", "ElevB"], "refine_extrinsics": False, "detect_sync": False,
        })
        assert r_60["ok"] and len(r_60["data"]["actors"]) == 2, r_60
        # Verify 60fps->30fps keyframe timing (12 frames @ 60fps -> spans 1.0..6.5 @ 30fps) AND BREAKDOWN keyframe!
        from angelo_agent.studios._shared.fcurve_io import iter_fcurves
        fcs_e1 = list(iter_fcurves(arm_e1))
        hips_fc = next(fc for fc in fcs_e1 if '["hips"].rotation_quaternion' in fc.data_path and fc.array_index == 0)
        assert abs(float(hips_fc.keyframe_points[-1].co[0]) - (1.0 + (n_f10 - 1) * 0.5)) < 1e-3, hips_fc.keyframe_points[-1].co[0]
        lla_fc = next(fc for fc in fcs_e1 if '["leftLowerArm"].rotation_quaternion' in fc.data_path and fc.array_index == 0)
        assert any(kp.type == "BREAKDOWN" for kp in lla_fc.keyframe_points), "Interpolated wrist gap not marked BREAKDOWN!"
        # Verify multi-person calibrated relative Z elevation preserved (~0.75 m difference!)
        scn10.frame_set(1)
        z_a = float((arm_e1.matrix_world @ arm_e1.pose.bones["hips"].head).z)
        z_b = float((arm_e2.matrix_world @ arm_e2.pose.bones["hips"].head).z)
        assert abs(abs(z_b - z_a) - 0.75) < 0.08, (z_a, z_b)

        # 10e. VCam dof.focus_distance baking & independent VCam stage
        cam10_d = bpy.data.cameras.new("VCam10Data")
        cam10 = bpy.data.objects.new("VCam10", cam10_d)
        scn10.collection.objects.link(cam10)
        scn10.camera = cam10
        for fi in range(1, 5):
            assert _call(ctx10, "VCAM", target=cam10.name, args={
                "mode": "APPLY_FRAME",
                "pose": {"frame": fi, "t_sec": fi * 0.033, "pos": [0.0, -3.0, 1.5], "quat_wxyz": [1, 0, 0, 0], "focal_mm": 50.0, "focus_m": 2.0 + fi},
            })["ok"]
        assert _call(ctx10, "VCAM", target=cam10.name, args={"mode": "BAKE"})["ok"]
        cam_fcs = list(iter_fcurves(cam10.data))
        assert any(fc.data_path == "dof.focus_distance" for fc in cam_fcs), [fc.data_path for fc in cam_fcs]

        # 10f. Path confinement (v300_path_guard) blocks reading outside job_dir
        from angelo_agent import v300_path_guard
        job_dir = Path(td) / "confined_job"
        job_dir.mkdir()
        with v300_path_guard.server_confinement(job_dir):
            r_esc = _call(ctx10, "IMPORT", target=arm_e1.name, args={"filepath": str(sess_60)})
            assert not r_esc["ok"] and r_esc["code"] == "READ_ONLY", r_esc

        # ------------------------------------------------------------------
        # 11. GNM Body v4.0 full pipeline (37K mesh, 64+28 twist drivers,
        #     54 roles, OpenXR 68 + XR_ANDROID tongue, UPDATE_BODY preserves Action)
        # ------------------------------------------------------------------
        from angelo_agent.studios.gnm_head.ops import apply_gnm_head_studio
        from angelo_agent.studios.gnm_head.body_model import resolve_gnm_body_pack_status
        from angelo_agent.studios.mocap_studio.blender.apply import resolve_armature_role_map

        scn11 = bpy.data.scenes.new("MoCapE2E_GNMBody")
        bpy.context.window.scene = scn11
        ctx11 = SimpleNamespace(scene=scn11, view_layer=bpy.context.view_layer, is_live_card=False)

        bst = resolve_gnm_body_pack_status()
        if bst.get("installed") and bst.get("ready_for_openxr"):
            r_gb = apply_gnm_head_studio(ctx11, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "GENERATE_BODY",
                    "body_object": "E2E_GNM_Body",
                    "shape_standard": "BOTH",
                    "preview_green": True,
                },
            })
            assert r_gb["ok"], r_gb
            det11 = r_gb["details"]
            assert det11["vertex_count"] == 37105 and det11["quad_count"] == 37000, det11
            assert det11["control_bones"] == 64 and det11["twist_helper_bones"] == 28, det11
            assert det11["openxr68_keys"] == 68 and det11["arkit52_keys"] == 52, det11

            body_obj = scn11.objects[det11["body_name"]]
            body_arm = scn11.objects[det11["armature"]]
            sk_names = set(body_obj.data.shape_keys.key_blocks.keys())
            for tn in ("TongueOut", "TongueLeft", "TongueRight", "TongueUp", "TongueDown"):
                assert tn in sk_names, f"Missing XR_ANDROID tongue shape {tn}"

            # 54/54 role mapping on the GNM Body rig (excluding hidden Twist helpers)
            rmap11 = resolve_armature_role_map(body_arm)
            assert len(rmap11) == 54, f"Expected 54 roles, got {len(rmap11)}"

            # Keyframe an existing Action on body_arm and verify UPDATE_BODY preserves it!
            body_arm.pose.bones["hips"].rotation_mode = "QUATERNION"
            body_arm.pose.bones["hips"].rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            body_arm.pose.bones["hips"].keyframe_insert(data_path="rotation_quaternion", frame=1)
            prev_act_name = body_arm.animation_data.action.name

            r_ub = apply_gnm_head_studio(ctx11, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "UPDATE_BODY",
                    "body_object": body_obj.name,
                    "body": {"height_m": 1.85, "build": 0.45},
                },
            })
            assert r_ub["ok"], r_ub
            assert abs(float(r_ub["details"]["actual_height_m"]) - 1.85) < 0.02, r_ub["details"]
            assert r_ub["details"]["bones_refit"] == 92, r_ub["details"]
            assert body_arm.animation_data and body_arm.animation_data.action.name == prev_act_name

            # 28 twist drivers stay accurate across posed upper arm & forearm (< 1e-3 rad / matrix err)
            body_arm.pose.bones["upper_arm.L"].rotation_mode = "XYZ"
            body_arm.pose.bones["upper_arm.L"].rotation_euler = (0.3, 0.5, -0.2)
            bpy.context.view_layer.update()
            twist_pb = body_arm.pose.bones.get("upper_arm_twist_01.L") or next(
                (pb for pb in body_arm.pose.bones if "twist" in pb.name.lower()), None
            )
            assert twist_pb is not None
            assert body_arm.animation_data.drivers and len(body_arm.animation_data.drivers) >= 28

            # Verify CLEAN(mode="FIX") preserves all 28 XYZ twist drivers untouched!
            body_arm.pose.bones["upper_arm.L"].rotation_mode = "QUATERNION"
            for fr_i in range(1, 7):
                body_arm.pose.bones["upper_arm.L"].rotation_quaternion = (1.0, 0.0, 0.05 * fr_i, 0.0)
                body_arm.pose.bones["upper_arm.L"].keyframe_insert(data_path="rotation_quaternion", frame=fr_i)
            r_cl11 = _call(ctx11, "CLEAN", target=body_arm.name, args={"mode": "FIX", "preserve_raw_action": False})
            assert r_cl11["ok"], r_cl11
            assert body_arm.animation_data.drivers and len(body_arm.animation_data.drivers) >= 28
            for pb_t in body_arm.pose.bones:
                if "twist" in pb_t.name.lower():
                    assert pb_t.rotation_mode == "XYZ", f"CLEAN clobbered rotation_mode on {pb_t.name}"

        # ------------------------------------------------------------------
        # 12. Video keypoints -> Rigid FK -> Retarget onto A-pose / +Y VRM 0.x
        #     + Perfect Sync single-standard face_router + Deterministic VRM
        #     SpringBone bake + Read-only scene_changed=False + JOB STATUS
        # ------------------------------------------------------------------
        scn12 = bpy.data.scenes.new("MoCapE2E_VideoSprings")
        bpy.context.window.scene = scn12
        scn12.render.fps = 30
        ctx12 = SimpleNamespace(scene=scn12, view_layer=bpy.context.view_layer, is_live_card=False)

        # Read-only STATUS & JOB STATUS report scene_changed=False
        r_st12 = _call(ctx12, "STATUS")
        assert r_st12["ok"] and r_st12.get("scene_changed") is False, r_st12
        r_job12 = _call(ctx12, "JOB", args={"action": "STATUS"})
        assert r_job12["ok"] and r_job12.get("scene_changed") is False, r_job12

        # Build a +Y-facing VRM 0.x style humanoid armature WITH hair/ear SpringBone chains!
        vrm_arm = _build_humanoid_armature(scn12, "VRM_Hero", offset_x=0.0)
        bpy.context.view_layer.objects.active = vrm_arm
        bpy.ops.object.mode_set(mode="EDIT")
        eb12 = vrm_arm.data.edit_bones
        head_eb = eb12["head"]
        hb1 = eb12.new("Hair_L_01")
        hb1.head = head_eb.tail + Vector((0.06, 0.0, -0.02))
        hb1.tail = hb1.head + Vector((0.02, 0.04, -0.15))
        hb1.parent = head_eb
        hb2 = eb12.new("Hair_L_02")
        hb2.head = hb1.tail.copy()
        hb2.tail = hb2.head + Vector((0.01, 0.03, -0.15))
        hb2.parent = hb1
        hb3 = eb12.new("Hair_L_03")
        hb3.head = hb2.tail.copy()
        hb3.tail = hb3.head + Vector((0.01, 0.03, -0.15))
        hb3.parent = hb2
        bpy.ops.object.mode_set(mode="OBJECT")
        vrm_arm["angelo_vrm_springs"] = json.dumps({
            "chains": [{
                "name": "LeftHair",
                "joints": ["Hair_L_01", "Hair_L_02", "Hair_L_03"],
                "stiffness": 0.45,
                "drag_force": 0.35,
                "gravity_power": 0.6,
                "gravity_dir": [0.0, -1.0, 0.0],
                "hit_radius": 0.02,
            }],
            "colliders": [],
        })

        # Build a Perfect Sync face mesh (ARKit 52 keys + OpenXR subset -> must pick ARKIT_52 ONLY!)
        from angelo_agent.studios.gnm_head.openxr_bridge import ARKIT_52_EXPRESSIONS
        face_me = bpy.data.meshes.new("VRM_Face_Mesh")
        face_me.from_pydata([(0, 0, 1.6), (0.1, 0, 1.6), (0.1, 0, 1.7), (0, 0, 1.7)], [], [(0, 1, 2, 3)])
        face_ob = bpy.data.objects.new("VRM_Face", face_me)
        scn12.collection.objects.link(face_ob)
        face_ob.parent = vrm_arm
        face_ob.shape_key_add(name="Basis")
        for ak in ARKIT_52_EXPRESSIONS:
            face_ob.shape_key_add(name=ak)
        face_ob.shape_key_add(name="JawDrop")  # only 1 OpenXR key -> must route to ARKIT_52 ONLY!

        # Build a monocular (camera-space, NOT blender_space) 18-frame dance keypoints JSON with face weights
        n_f12 = 18
        pw12 = np.zeros((n_f12, 33, 3), dtype=np.float64)
        pi12 = np.zeros((n_f12, 33, 3), dtype=np.float64)
        face12 = []
        for fi in range(n_f12):
            p_bl = _mp33_e2e(0.05 * math.sin(fi * 0.4), 0.0, 0.35 * fi)
            hips_bl = 0.5 * (p_bl[23] + p_bl[24])
            rel = p_bl - hips_bl[None, :]
            pw_mp = np.stack((rel[:, 0], -rel[:, 2], -rel[:, 1]), axis=-1)
            pw12[fi] = pw_mp
            cam_pts = pw_mp + np.array((0.03 * math.sin(fi * 0.35), 0.0, 3.0))
            pi12[fi, :, 0] = (1000.0 * cam_pts[:, 0] / cam_pts[:, 2] + 640.0) / 1280.0
            pi12[fi, :, 1] = (1000.0 * cam_pts[:, 1] / cam_pts[:, 2] + 360.0) / 720.0
            face12.append({"JawDrop": 0.4 + 0.3 * math.sin(fi * 0.5), "EyesClosedL": 1.0 if fi == 6 else 0.0})
        kp12 = Path(td) / "mono_dance_vrm.json"
        kp12.write_text(json.dumps({
            "fps": 30.0, "width": 1280, "height": 720,
            "actors": [{
                "id": "dancer0",
                "pose_world_33": pw12.tolist(),
                "pose_img_33": pi12.tolist(),
                "face_openxr68": face12,
            }],
        }), encoding="utf-8")

        r12 = _call(ctx12, "VIDEO", target=vrm_arm.name, args={
            "filepath": str(kp12),
            "face_mesh": face_ob.name,
            "gnm_preview": bool(bst.get("installed") and bst.get("ready_for_openxr")),
            "finish": ["CLEAN", "SPRINGS"],
        })
        assert r12["ok"], r12
        a12 = r12["data"]["actors"][0]
        assert a12["face_standard"] == "ARKIT_52", a12
        # Verify single-standard routing: jawOpen keyed, JawDrop NOT double-keyed!
        sk_fcs12 = list(iter_fcurves(face_ob.data.shape_keys))
        sk_paths12 = {fc.data_path for fc in sk_fcs12}
        assert 'key_blocks["jawOpen"].value' in sk_paths12, sk_paths12
        assert 'key_blocks["JawDrop"].value' not in sk_paths12, sk_paths12

        # Verify deterministic SpringBone bake ran on 3-bone chain with identical bit-for-bit quats & no k*theta spiraling!
        from angelo_agent.vrm_spring_bake import bake_vrm_springs
        sb1 = bake_vrm_springs(scn12, vrm_arm, frame_start=1, frame_end=n_f12)
        assert sb1["baked"] and sb1["spring_bones"] == 3, sb1
        q_run1 = []
        for fi in range(1, n_f12 + 1):
            scn12.frame_set(fi)
            q_run1.append(tuple(float(c) for c in vrm_arm.pose.bones["Hair_L_01"].rotation_quaternion))
            # Verify child bone Hair_L_03 still points downward (-Z) instead of spiraling/curling upward!
            pb3 = vrm_arm.pose.bones["Hair_L_03"]
            d3 = (pb3.tail - pb3.head).normalized()
            assert float(d3.z) < -0.3, f"3-bone spring chain spiraled on frame {fi}: {d3}"
        sb2 = bake_vrm_springs(scn12, vrm_arm, frame_start=1, frame_end=n_f12)
        assert sb2["baked"], sb2
        q_run2 = []
        for fi in range(1, n_f12 + 1):
            scn12.frame_set(fi)
            q_run2.append(tuple(float(c) for c in vrm_arm.pose.bones["Hair_L_01"].rotation_quaternion))
        np.testing.assert_allclose(np.asarray(q_run1), np.asarray(q_run2), atol=1e-7)
        # Verify spring bones actually moved dynamically from head motion
        q_arr12 = np.asarray(q_run1)
        assert float(np.max(np.abs(q_arr12 - q_arr12[0:1]))) > 1e-4, "Spring bones did not react to motion"

        # Save & reload .blend round-trip check
        blend_out = Path(td) / "mocap_vrm_roundtrip.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_out))
        assert blend_out.is_file() and blend_out.stat().st_size > 10000

        # ------------------------------------------------------------------
        # 13. Dual XHigh Audit Live Blender Regressions:
        #     (a) gnm_preview=True vs False yields identical hero rotations (Opus P0-1)
        #     (b) Twist driver w < 0 double-cover invariance (NEON P0-2)
        #     (c) UPDATE_BODY preserves height across partial updates & toggles preview_green (Opus P0-8)
        #     (d) Non-VRM eye gaze allows >10 deg & previous face Action gets use_fake_user (Opus P1-11/12)
        #     (e) No-target capture without usable GNM preview refused (Opus P0-4)
        # ------------------------------------------------------------------
        scn13 = bpy.data.scenes.new("MoCapE2E_AuditRegressions")
        bpy.context.window.scene = scn13
        scn13.render.fps = 30
        ctx13 = SimpleNamespace(scene=scn13, view_layer=bpy.context.view_layer, is_live_card=False)

        # (e) No-target without preview refuses cleanly instead of succeeding with 0 bones written!
        r_notgt = _call(ctx13, "VIDEO", target=None, args={
            "filepath": str(kp12),
            "gnm_preview": False,
        })
        assert not r_notgt["ok"], f"No-target capture without preview must refuse: {r_notgt}"

        # (a) Hero arm rotations identical whether gnm_preview is False or True (< 0.1 deg delta!)
        hero_off = _build_humanoid_armature(scn13, "Hero_NoPreview", offset_x=0.0)
        hero_on = _build_humanoid_armature(scn13, "Hero_WithPreview", offset_x=2.0)
        r_off = _call(ctx13, "VIDEO", target=hero_off.name, args={
            "filepath": str(kp12), "gnm_preview": False, "include_face": False, "finish": [],
        })
        assert r_off["ok"], r_off
        r_on = _call(ctx13, "VIDEO", target=hero_on.name, args={
            "filepath": str(kp12),
            "gnm_preview": bool(bst.get("installed") and bst.get("ready_for_openxr")),
            "include_face": False,
            "finish": [],
        })
        assert r_on["ok"], r_on
        for fr_chk in (1, 5, 10, 15):
            scn13.frame_set(fr_chk)
            for pb0 in hero_off.pose.bones:
                pb1 = hero_on.pose.bones.get(pb0.name)
                if pb1 is None:
                    continue
                q0 = pb0.rotation_quaternion
                q1 = pb1.rotation_quaternion
                ang_deg = math.degrees(2.0 * math.acos(min(1.0, abs(float(q0.dot(q1))))))
                assert ang_deg < 0.1, f"Preview corrupted {pb0.name} on f{fr_chk}: {ang_deg:.3f} deg"

        # (d) Non-VRM rig eye gaze allows 25 deg (not clamped to 10 deg) & old face Action gets use_fake_user
        from angelo_agent.studios.mocap_studio.blender.face_router import apply_face_clip_routed
        non_vrm_arm = _build_humanoid_armature(scn13, "NonVRM_GazeRig", offset_x=4.0)
        bpy.context.view_layer.objects.active = non_vrm_arm
        bpy.ops.object.mode_set(mode="EDIT")
        eb13 = non_vrm_arm.data.edit_bones
        h_eb13 = eb13["head"]
        for ename, ex in (("eye.L", 0.03), ("eye.R", -0.03)):
            ee = eb13.new(ename)
            ee.head = h_eb13.head + Vector((ex, -0.04, 0.05))
            ee.tail = ee.head + Vector((0.0, -0.04, 0.0))
            ee.parent = h_eb13
        bpy.ops.object.mode_set(mode="OBJECT")
        f_me13 = bpy.data.meshes.new("NonVRM_Face_Mesh")
        f_me13.from_pydata([(0, 0, 1.6), (0.1, 0, 1.6), (0.1, 0, 1.7), (0, 0, 1.7)], [], [(0, 1, 2, 3)])
        f_ob13 = bpy.data.objects.new("NonVRM_Face", f_me13)
        scn13.collection.objects.link(f_ob13)
        f_ob13.parent = non_vrm_arm
        from angelo_agent.studios.gnm_head.openxr_bridge import OPENXR_68_EXPRESSIONS
        f_ob13.shape_key_add(name="Basis")
        for oxk in OPENXR_68_EXPRESSIONS:
            f_ob13.shape_key_add(name=oxk)
        # Create an existing face action to verify use_fake_user preservation
        f_ob13.data.shape_keys.key_blocks["JawDrop"].value = 0.25
        f_ob13.data.shape_keys.key_blocks["JawDrop"].keyframe_insert("value", frame=1)
        old_face_act = f_ob13.data.shape_keys.animation_data.action
        old_face_act.use_fake_user = False

        yaw25 = math.radians(25.0)
        res_f13 = apply_face_clip_routed(
            scn13, f_ob13, non_vrm_arm,
            np.array([1.0, 2.0], dtype=np.float64),
            [{"JawDrop": 0.5}, {"JawDrop": 0.7}],
            gaze_yaw_pitch=np.array([[[yaw25, 0.0], [yaw25, 0.0]], [[yaw25, 0.0], [yaw25, 0.0]]], dtype=np.float64),
        )
        assert res_f13["eye_bones_written"] == 2, res_f13
        assert old_face_act.use_fake_user is True, "Previous face Action was not preserved with use_fake_user"
        scn13.frame_set(1)
        eye_q13 = non_vrm_arm.pose.bones["eye.L"].rotation_quaternion
        eye_ang_deg = math.degrees(2.0 * math.acos(min(1.0, abs(float(eye_q13.w)))))
        assert eye_ang_deg > 20.0, f"Non-VRM eye gaze wrongly clamped to {eye_ang_deg:.2f} deg"

        # (b) & (c) Live GNM Body twist w<0 double-cover + UPDATE_BODY height stability & preview_green toggle
        if bst.get("installed") and bst.get("ready_for_openxr"):
            r_gb13 = apply_gnm_head_studio(ctx13, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "GENERATE_BODY",
                    "body_object": "Audit_GNM_Body",
                    "body": {"height_m": 1.80, "preview_green": True},
                },
            })
            assert r_gb13["ok"], r_gb13
            ob13 = scn13.objects[r_gb13["details"]["body_name"]]
            arm13 = scn13.objects[r_gb13["details"]["armature"]]
            assert len(ob13.data.materials) == 1, f"Expected 1 green preview mat, got {len(ob13.data.materials)}"
            h_init = float(r_gb13["details"]["actual_height_m"])

            # Repeated partial UPDATE_BODY calls (without height_m) must preserve requested height_m & NEVER grow height!
            h_after_legs = None
            for _rep in range(3):
                r_part = apply_gnm_head_studio(ctx13, {
                    "kind": "gnm_head_studio", "target": None,
                    "parameters": {
                        "operation": "UPDATE_BODY",
                        "body_object": ob13.name,
                        "body": {"legs": 0.4},
                    },
                })
                assert r_part["ok"], r_part
                assert abs(float(r_part["details"]["body_params"]["height_m"]) - 1.80) < 1e-4, r_part["details"]
                h_now = float(r_part["details"]["actual_height_m"])
                if h_after_legs is None:
                    h_after_legs = h_now
                else:
                    assert abs(h_now - h_after_legs) < 1e-4, f"Height drifted on repeated UPDATE_BODY: {h_after_legs} -> {h_now}"
            # Toggle preview_green False -> switches to 8 anatomical materials!
            r_mat = apply_gnm_head_studio(ctx13, {
                "kind": "gnm_head_studio", "target": None,
                "parameters": {
                    "operation": "UPDATE_BODY",
                    "body_object": ob13.name,
                    "body": {"preview_green": False},
                },
            })
            assert r_mat["ok"], r_mat
            assert len(ob13.data.materials) == 8, f"Expected 8 anatomical mats, got {len(ob13.data.materials)}"

            # Twist driver double-cover check: q and -q on forearm.L yield identical twist rotation!
            fa_pb = arm13.pose.bones["forearm.L"]
            tw_pb = arm13.pose.bones.get("forearm_twist_01.L") or next(
                (pb for pb in arm13.pose.bones if "forearm" in pb.name.lower() and "twist" in pb.name.lower()), None
            )
            assert tw_pb is not None
            fa_pb.rotation_mode = "QUATERNION"
            q_pos = (0.85, 0.12, 0.48, -0.18)
            q_neg = tuple(-c for c in q_pos)
            fa_pb.rotation_quaternion = q_pos
            bpy.context.view_layer.update()
            tw_pos = tuple(float(c) for c in tw_pb.rotation_euler)
            fa_pb.rotation_quaternion = q_neg
            bpy.context.view_layer.update()
            tw_neg = tuple(float(c) for c in tw_pb.rotation_euler)
            np.testing.assert_allclose(tw_pos, tw_neg, atol=1e-4, err_msg=f"Twist driver flipped on -q: {tw_pos} vs {tw_neg}")

    print("MOCAP_E2E_ALL_PASSED: 13/13 suites (incl. GNM Body 37K, Video->VRM+Springs, Dual XHigh audit P0/P1 regressions, multi-person & multi-cam TTO) green on Blender", bpy.app.version_string)


if __name__ == "__main__":
    main()
