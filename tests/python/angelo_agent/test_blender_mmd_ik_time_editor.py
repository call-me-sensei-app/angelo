# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for PMX import (with IK limits, 付与, skirts & visibility), VMD/VPD I/O
(stashing, Euler preservation, orbit cameras, 30fps resampling, plateau-preserving export & IK properties),
partial-limb Arm IK, guarded single-pass IK/FK range baking, MMD-aware 2D Rig Picker, and
Bezier-preserving multi-slot Slotted-Action Time Editor LAYER_CLIPS.

Run via ``run_native_suites.py --include test_blender_mmd_ik_time_editor``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy
from mathutils import Euler, Quaternion, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-mmd-ik-time-editor-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "mmd-ik-time-editor.json"

from angelo_agent import (  # noqa: E402
    animator_trails_ghost as tg,
    ik_controls,
    pmx_import,
    time_editor_ops,
    ui,
    vmd_format,
    vmd_import,
)
from test_native_pmx_format import BONE, TEXTURE, VERTEX, Writer  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_mmd_humanoid_pmx_bytes():
    """Build a realistic PMX 2.0 humanoid with Japanese MMD skeleton, skirt under 下半身,
    PMX leg IK + knee angle limits, 付与 inherited-rotation D-bone, invisible helper bone, and morphs."""
    verts = [
        {"position": (-1.5, 10.0, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.0, 0.0), "weights": [(1, 1.0)]},
        {"position": (1.5, 10.0, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (1.0, 0.0), "weights": [(1, 1.0)]},
        {"position": (0.0, 14.5, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.5, 0.5), "weights": [(2, 1.0)]},
        {"position": (0.0, 18.0, -0.5), "normal": (0.0, 0.0, -1.0), "uv": (0.5, 1.0), "weights": [(4, 1.0)]},
        # Left arm (MMD +X = left side)
        {"position": (2.2, 14.5, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.2, 0.5), "weights": [(5, 1.0)]},
        {"position": (5.5, 14.2, 0.1), "normal": (0.0, 0.0, -1.0), "uv": (0.3, 0.5), "weights": [(6, 1.0)]},
        {"position": (8.5, 14.0, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.4, 0.5), "weights": [(7, 1.0)]},
        # Right arm (MMD -X = right side)
        {"position": (-2.2, 14.5, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.6, 0.5), "weights": [(8, 1.0)]},
        {"position": (-5.5, 14.2, 0.1), "normal": (0.0, 0.0, -1.0), "uv": (0.7, 0.5), "weights": [(9, 1.0)]},
        {"position": (-8.5, 14.0, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.8, 0.5), "weights": [(10, 1.0)]},
        # Left leg & Right leg
        {"position": (1.2, 9.5, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.2, 0.2), "weights": [(11, 1.0)]},
        {"position": (1.2, 5.0, -0.2), "normal": (0.0, 0.0, -1.0), "uv": (0.2, 0.1), "weights": [(12, 1.0)]},
        {"position": (1.2, 0.8, -0.5), "normal": (0.0, 0.0, -1.0), "uv": (0.2, 0.0), "weights": [(13, 1.0)]},
        {"position": (-1.2, 9.5, 0.0), "normal": (0.0, 0.0, -1.0), "uv": (0.8, 0.2), "weights": [(15, 1.0)]},
        {"position": (-1.2, 5.0, -0.2), "normal": (0.0, 0.0, -1.0), "uv": (0.8, 0.1), "weights": [(16, 1.0)]},
        {"position": (-1.2, 0.8, -0.5), "normal": (0.0, 0.0, -1.0), "uv": (0.8, 0.0), "weights": [(17, 1.0)]},
        # Skirt & D-bone vertices
        {"position": (0.0, 8.2, -1.2), "normal": (0.0, 0.0, -1.0), "uv": (0.5, 0.2), "weights": [(21, 1.0)]},
        {"position": (1.3, 9.0, 0.2), "normal": (0.0, 0.0, -1.0), "uv": (0.3, 0.2), "weights": [(22, 1.0)]},
    ]
    faces = [
        (0, 1, 2), (1, 3, 2), (2, 4, 5), (4, 5, 6), (2, 7, 8), (7, 8, 9),
        (0, 10, 11), (10, 11, 12), (1, 13, 14), (13, 14, 15), (0, 1, 16), (10, 11, 17),
    ]
    bones = [
        # 0: root, 1: hips, 2: spine, 3: neck, 4: head
        {"name": "センター", "name_en": "center", "position": (0.0, 10.0, 0.0), "parent": -1, "tail": (0.0, 1.0, 0.0)},
        {"name": "下半身", "name_en": "lower body", "position": (0.0, 10.0, 0.0), "parent": 0, "tail": (0.0, -1.0, 0.0)},
        {"name": "上半身", "name_en": "upper body", "position": (0.0, 10.5, 0.0), "parent": 0, "tail_bone": 3},
        {"name": "首", "name_en": "neck", "position": (0.0, 15.8, 0.0), "parent": 2, "tail_bone": 4},
        {"name": "頭", "name_en": "head", "position": (0.0, 16.8, 0.0), "parent": 3, "tail": (0.0, 2.2, 0.0)},
        # 5..7: Left arm (pure FK)
        {"name": "左腕", "name_en": "arm_L", "position": (2.2, 14.5, 0.0), "parent": 2, "tail_bone": 6},
        {"name": "左ひじ", "name_en": "elbow_L", "position": (5.5, 14.2, 0.2), "parent": 5, "tail_bone": 7},
        {"name": "左手首", "name_en": "wrist_L", "position": (8.5, 14.0, 0.0), "parent": 6, "tail": (1.2, 0.0, 0.0)},
        # 8..10: Right arm (pure FK)
        {"name": "右腕", "name_en": "arm_R", "position": (-2.2, 14.5, 0.0), "parent": 2, "tail_bone": 9},
        {"name": "右ひじ", "name_en": "elbow_R", "position": (-5.5, 14.2, 0.2), "parent": 8, "tail_bone": 10},
        {"name": "右手首", "name_en": "wrist_R", "position": (-8.5, 14.0, 0.0), "parent": 9, "tail": (-1.2, 0.0, 0.0)},
        # 11..14: Left leg + toe
        {"name": "左足", "name_en": "leg_L", "position": (1.2, 9.5, 0.0), "parent": 1, "tail_bone": 12},
        {"name": "左ひざ", "name_en": "knee_L", "position": (1.2, 5.0, -0.3), "parent": 11, "tail_bone": 13},
        {"name": "左足首", "name_en": "ankle_L", "position": (1.2, 0.8, 0.0), "parent": 12, "tail_bone": 14},
        {"name": "左つま先", "name_en": "toe_L", "position": (1.2, 0.2, -1.5), "parent": 13, "tail": (0.0, 0.0, -0.8)},
        # 15..18: Right leg + toe
        {"name": "右足", "name_en": "leg_R", "position": (-1.2, 9.5, 0.0), "parent": 1, "tail_bone": 16},
        {"name": "右ひざ", "name_en": "knee_R", "position": (-1.2, 5.0, -0.3), "parent": 15, "tail_bone": 17},
        {"name": "右足首", "name_en": "ankle_R", "position": (-1.2, 0.8, 0.0), "parent": 16, "tail_bone": 18},
        {"name": "右つま先", "name_en": "toe_R", "position": (-1.2, 0.2, -1.5), "parent": 17, "tail": (0.0, 0.0, -0.8)},
        # 19..20: Standard PMX leg IK targets WITH knee X-axis angle limit
        {"name": "左足ＩＫ", "name_en": "leg_IK_L", "position": (1.2, 0.8, 0.0), "parent": -1, "tail": (0.0, 0.0, 1.0),
         "ik": {"target": 13, "loops": 40, "limit_rad": 2.0,
                "links": [{"bone": 12, "limits": ((-math.pi, 0.0, 0.0), (-0.01, 0.0, 0.0))}, {"bone": 11}]}},
        {"name": "右足ＩＫ", "name_en": "leg_IK_R", "position": (-1.2, 0.8, 0.0), "parent": -1, "tail": (0.0, 0.0, 1.0),
         "ik": {"target": 17, "loops": 40, "limit_rad": 2.0,
                "links": [{"bone": 16, "limits": ((-math.pi, 0.0, 0.0), (-0.01, 0.0, 0.0))}, {"bone": 15}]}},
        # 21: Skirt bone parented directly under 下半身 (regression for Opus P0-3 / Astra split-torso!)
        {"name": "スカート前", "name_en": "skirt_front", "position": (0.0, 9.0, -1.0), "parent": 1, "tail": (0.0, -2.5, -0.5)},
        # 22: D-bone inheriting 100% rotation from 左足 via 付与 (regression for Opus P1-8!)
        {"name": "左足D", "name_en": "leg_D_L", "position": (1.2, 9.5, 0.0), "parent": 1, "tail": (0.0, -4.5, 0.0),
         "inherit": {"parent": 11, "influence": 1.0, "rotation": True, "translation": False}},
        # 23: Invisible unweighted helper bone (regression for PoseBone.hide + use_deform=False!)
        {"name": "操作中心", "name_en": "view_cnt", "position": (0.0, 0.0, 0.0), "parent": -1, "tail": (0.0, 0.5, 0.0),
         "visible": False},
    ]
    morphs = [
        {"name": "あ", "name_en": "aa", "kind": "vertex", "offsets": [{"vertex": 3, "offset": (0.0, -0.4, -0.2)}]},
        {"name": "まばたき", "name_en": "blink", "kind": "vertex", "offsets": [{"vertex": 3, "offset": (0.0, -0.1, 0.1)}]},
    ]
    materials = [{"name": "Body", "name_en": "Body", "diffuse": (0.85, 0.85, 0.9, 1.0), "face_count": len(faces)}]
    w = Writer(encoding=0, sizes=(2, 1, 1, 2, 1, 1), uvs=0, version=2.0)
    w.header()
    w.raw("i", len(verts))
    for v in verts:
        px, py, pz = v["position"]
        nx, ny, nz = v["normal"]
        u, vv = v["uv"]
        w.raw("8f", px, py, pz, nx, ny, nz, u, vv)
        w.raw("B", 0)
        w.index(BONE, v["weights"][0][0])
        w.raw("f", 1.0)
    w.raw("i", len(faces) * 3)
    for a, b, c in faces:
        w.index(VERTEX, a); w.index(VERTEX, b); w.index(VERTEX, c)
    w.raw("i", 0)
    w.raw("i", len(materials))
    for m in materials:
        w.text(m["name"]); w.text(m["name_en"])
        w.raw("4f", *m["diffuse"]); w.raw("3f", 0.1, 0.1, 0.1); w.raw("f", 5.0); w.raw("3f", 0.4, 0.4, 0.4)
        w.raw("B", 0x01); w.raw("4f", 0, 0, 0, 1); w.raw("f", 1.0)
        w.index(TEXTURE, -1); w.index(TEXTURE, -1); w.raw("B", 0); w.raw("B", 1); w.raw("B", 0)
        w.text("")
        w.raw("i", m["face_count"] * 3)
    w.raw("i", len(bones))
    for b in bones:
        w.text(b["name"]); w.text(b["name_en"])
        w.raw("3f", *b["position"])
        w.index(BONE, b["parent"])
        w.raw("i", 0)
        flags = 0x0002 | 0x0004 | 0x0010
        if b.get("visible", True):
            flags |= 0x0008
        if "tail_bone" in b:
            flags |= 0x0001
        if "inherit" in b:
            if b["inherit"].get("rotation"):
                flags |= 0x0100
            if b["inherit"].get("translation"):
                flags |= 0x0200
        if "ik" in b:
            flags |= 0x0020
        w.raw("H", flags)
        if "tail_bone" in b:
            w.index(BONE, b["tail_bone"])
        else:
            w.raw("3f", *b["tail"])
        if "inherit" in b:
            w.index(BONE, b["inherit"]["parent"])
            w.raw("f", b["inherit"]["influence"])
        if "ik" in b:
            ik = b["ik"]
            w.index(BONE, ik["target"])
            w.raw("i", ik["loops"])
            w.raw("f", ik["limit_rad"])
            w.raw("i", len(ik["links"]))
            for lnk in ik["links"]:
                w.index(BONE, lnk["bone"])
                if lnk.get("limits"):
                    w.raw("B", 1)
                    w.raw("3f", *lnk["limits"][0])
                    w.raw("3f", *lnk["limits"][1])
                else:
                    w.raw("B", 0)
    w.raw("i", len(morphs))
    for m in morphs:
        w.text(m["name"]); w.text(m["name_en"])
        w.raw("BB", 3, 1)
        w.raw("i", len(m["offsets"]))
        for off in m["offsets"]:
            w.index(VERTEX, off["vertex"])
            w.raw("3f", *off["offset"])
    w.raw("i", 0)
    w.raw("i", 0)
    w.raw("i", 0)
    return bytes(w.out)


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 20

    checks = {}
    details = {}

    # 1. PMX 2.0 Import (incl. skirt, knee IK limits, 付与 D-bone, invisible helper PoseBone.hide)
    pmx_path = OUT / "test_miku.pmx"
    pmx_path.write_bytes(_make_mmd_humanoid_pmx_bytes())
    res_op = bpy.ops.angelo.import_pmx(filepath=str(pmx_path), scale=0.08, english=False)
    arm = bpy.context.view_layer.objects.active
    mesh = next((o for o in scene.objects if o.type == "MESH" and o.parent == arm), None)
    knee_pb = arm.pose.bones["左ひざ"]
    d_bone_pb = arm.pose.bones["左足D"]
    helper_pb = arm.pose.bones["操作中心"]
    helper_db = arm.data.bones["操作中心"]
    ik_target_db = arm.data.bones["左足ＩＫ"]
    checks["pmx_import_fidelity"] = (
        res_op == {"FINISHED"}
        and arm is not None and arm.type == "ARMATURE"
        and mesh is not None and mesh.data.shape_keys is not None
        and "あ" in mesh.data.shape_keys.key_blocks
        and all(abs(kb.value) < 1e-6 for kb in mesh.data.shape_keys.key_blocks)
        and abs(float(arm.get("pmx_scale", 0.0)) - 0.08) < 1e-6
        and bool(knee_pb.use_ik_limit_x) and bool(knee_pb.lock_ik_y) and bool(knee_pb.lock_ik_z)
        and any(c.type == "COPY_ROTATION" and c.subtarget == "左足" for c in d_bone_pb.constraints)
        and bool(helper_pb.hide) and bool(helper_db.hide) and not bool(helper_db.use_deform)
        and not bool(ik_target_db.use_deform)
    )
    details["pmx_import"] = {
        "knee_limits": (knee_pb.use_ik_limit_x, round(knee_pb.ik_min_x, 3), round(knee_pb.ik_max_x, 3), knee_pb.lock_ik_y, knee_pb.lock_ik_z),
        "d_bone_constraints": [c.name for c in d_bone_pb.constraints],
        "helper_pose_hidden": bool(helper_pb.hide),
    }

    # 2. Partial-limb Arm IK on skirted PMX model (skirt under 下半身 must NOT break spine/arm mapping!)
    refused_all = False
    try:
        ik_controls.add_ik_controls(arm, limb="ALL")
    except Exception:
        refused_all = True
    arm_ik_count = ik_controls.add_ik_controls(arm, limb="AUTO")
    ik_limbs = ik_controls.limbs(arm)
    mch_bones = [b.name for b in arm.data.bones if b.get("angelo_ik_mechanism")]
    mch_hidden_in_pose = all(bool(arm.pose.bones[n].hide) for n in mch_bones)
    checks["partial_arm_ik_on_skirted_pmx"] = (
        refused_all
        and arm_ik_count == 2
        and len(ik_limbs) == 2
        and {l["upper"] for l in ik_limbs} == {"左腕", "右腕"}
        and {l["end"] for l in ik_limbs} == {"左手首", "右手首"}
        and bool(mch_bones) and mch_hidden_in_pose
    )
    details["arm_ik_limbs"] = [(l["upper"], l["lower"], l["end"]) for l in ik_limbs]

    # 3. MMD-aware 2D Rig Picker classification & exclusion of MCH_IK / invisible helpers
    picker = tg.build_rig_picker_data(arm, mask_preset="ALL", hide_inactive_ik=True)
    regions = {b["bone"]: b["region"] for b in picker["buttons"]}
    has_mch = any(b["bone"].startswith("MCH_IK_") for b in picker["buttons"])
    has_hidden_helper = "操作中心" in regions
    checks["mmd_picker_classified"] = (
        regions.get("頭") == "HEAD"
        and regions.get("左腕") == "ARM_L"
        and regions.get("右ひじ") == "ARM_R"
        and regions.get("左足首") == "LEG_L"
        and not has_mch
        and not has_hidden_helper
    )

    # 4. Non-destructive VMD import: preserves existing Euler action via NLA stash + keeps Euler mode + Bezier + Orbit camera!
    ik_controls.set_ik_fk(arm, "FK", snap=False)
    # Give 左腕 an existing Euler action before importing VMD
    arm.pose.bones["左腕"].rotation_mode = "XYZ"
    arm.pose.bones["左腕"].rotation_euler = Euler((0.2, 0.0, 0.0), "XYZ")
    arm.pose.bones["左腕"].keyframe_insert("rotation_euler", frame=1)
    prior_action = arm.animation_data.action
    prior_action_name = prior_action.name

    vmd_path = OUT / "dance_clip.vmd"
    q_rest = (0.0, 0.0, 0.0, 1.0)
    ang1 = math.radians(35.0) * 0.5
    ang2 = math.radians(-45.0) * 0.5
    q_arm_mid = (0.0, 0.0, math.sin(ang1), math.cos(ang1))
    q_elbow_mid = (0.0, math.sin(ang2), 0.0, math.cos(ang2))
    # Steep ease-in Bezier on 左腕 rotation so midpoint at frame 5 differs clearly from linear!
    steep_bez = (115, 5, 120, 15)
    vmd_blob = vmd_format.write_vmd_bytes({
        "model_name": "TestMiku",
        "bones": [
            {"name": "左腕", "frame": 0, "location": (0.0, 0.0, 0.0), "rotation": q_rest, "interp": vmd_format.DEFAULT_BONE_INTERP},
            {"name": "左腕", "frame": 8, "location": (0.0, 0.0, 0.0), "rotation": q_arm_mid,
             "interp": ((20, 20, 107, 107), (20, 20, 107, 107), (20, 20, 107, 107), steep_bez)},
            {"name": "左腕", "frame": 14, "location": (0.0, 0.0, 0.0), "rotation": q_rest, "interp": vmd_format.DEFAULT_BONE_INTERP},
            {"name": "左ひじ", "frame": 0, "location": (0.0, 0.0, 0.0), "rotation": q_rest, "interp": vmd_format.DEFAULT_BONE_INTERP},
            {"name": "左ひじ", "frame": 8, "location": (0.0, 0.0, 0.0), "rotation": q_elbow_mid, "interp": vmd_format.DEFAULT_BONE_INTERP},
            {"name": "左ひじ", "frame": 14, "location": (0.0, 0.0, 0.0), "rotation": q_rest, "interp": vmd_format.DEFAULT_BONE_INTERP},
        ],
        "morphs": [
            # Hold-blink-return-hold pattern to test lossless plateau pruning on export!
            {"name": "あ", "frame": 0, "weight": 0.0},
            {"name": "あ", "frame": 4, "weight": 0.0},
            {"name": "あ", "frame": 8, "weight": 0.85},
            {"name": "あ", "frame": 10, "weight": 0.0},
            {"name": "あ", "frame": 14, "weight": 0.0},
            {"name": "まばたき", "frame": 6, "weight": 1.0},
        ],
        "cameras": [
            # 90-degree pure yaw orbit at constant distance -30 MMD units
            {"frame": 0, "distance": -30.0, "location": (0.0, 10.0, 0.0), "rotation": (0.0, 0.0, 0.0),
             "interp": vmd_format.DEFAULT_CAMERA_INTERP, "fov": 35, "orthographic": False},
            {"frame": 14, "distance": -30.0, "location": (0.0, 10.0, 0.0), "rotation": (0.0, math.pi * 0.5, 0.0),
             "interp": vmd_format.DEFAULT_CAMERA_INTERP, "fov": 45, "orthographic": False},
        ],
        "properties": [
            {"frame": 0, "visible": True, "ik_states": [{"name": "左足ＩＫ", "enabled": True}]},
            {"frame": 10, "visible": True, "ik_states": [{"name": "左足ＩＫ", "enabled": False}]},
        ],
    })
    vmd_path.write_bytes(vmd_blob)

    imp_res = vmd_import.import_vmd_file(bpy.context, str(vmd_path), armature=arm, mesh=mesh, frame_offset=1, layer_in_time_editor=True)
    # Check non-destructive stashing + preserved Euler mode!
    prior_survived = (
        prior_action_name in imp_res["stashed_actions"]
        and bpy.data.actions.get(prior_action_name) is not None
        and bpy.data.actions[prior_action_name].users >= 1
    )
    euler_preserved = (arm.pose.bones["左腕"].rotation_mode == "XYZ")

    # Check Bezier handles survived LAYER_CLIPS mid-segment (frame 5 between frame 1 and frame 9)!
    body_act = bpy.data.actions[imp_res["body_action"]]
    layered_act = bpy.data.actions[imp_res["layered_action"]]
    fcs_body = time_editor_ops._get_action_fcurves(body_act, id_type="OBJECT")
    fcs_lay = time_editor_ops._get_action_fcurves(layered_act, id_type="OBJECT")
    arm_fcs_body = [fc for fc in fcs_body if '左腕' in fc.data_path and 'rotation_euler' in fc.data_path]
    arm_fcs_lay = [fc for fc in fcs_lay if '左腕' in fc.data_path and 'rotation_euler' in fc.data_path]
    max_bezier_diff = 0.0
    non_linear_confirmed = False
    for fb in arm_fcs_body:
        fl = next((c for c in arm_fcs_lay if c.data_path == fb.data_path and c.array_index == fb.array_index), None)
        if fl is not None:
            v_b5 = float(fb.evaluate(5.0))
            v_l5 = float(fl.evaluate(5.0))
            max_bezier_diff = max(max_bezier_diff, abs(v_b5 - v_l5))
            v_lin = 0.5 * (float(fb.evaluate(1.0)) + float(fb.evaluate(9.0)))
            if abs(v_l5 - v_lin) > 0.05:
                non_linear_confirmed = True

    # Check true circular orbit camera arc at midpoint frame 8 (distance from target must stay 30 * 0.08 = 2.4m!)
    cam_obj = bpy.data.objects[imp_res["camera"]]
    cam_tgt = bpy.data.objects[imp_res["camera_target"]]
    scene.frame_set(8)
    bpy.context.view_layer.update()
    orbit_radius_mid = (cam_obj.matrix_world.translation - cam_tgt.matrix_world.translation).length
    expected_radius = 30.0 * 0.08

    scene.frame_set(9)
    bpy.context.view_layer.update()
    aa_val_f9 = float(mesh.data.shape_keys.key_blocks["あ"].value)
    wrist_f9_fk = (arm.matrix_world @ arm.pose.bones["左手首"].head).copy()
    arm_moved_mm = (wrist_f9_fk - (arm.matrix_world @ arm.data.bones["左手首"].head_local)).length * 1000.0

    scene.frame_set(11)
    bpy.context.view_layer.update()
    pmx_ik_con = next((c for c in arm.pose.bones["左ひざ"].constraints if c.type == "IK"), None)
    ik_disabled_at_11 = pmx_ik_con is not None and pmx_ik_con.influence < 0.05

    checks["vmd_import_stash_euler_bezier_orbit"] = (
        imp_res["bones_matched"] == 2
        and imp_res["morphs_matched"] == 2
        and imp_res["camera_keys"] == 2
        and prior_survived
        and euler_preserved
        and max_bezier_diff < 1e-4
        and non_linear_confirmed
        and abs(orbit_radius_mid - expected_radius) < 0.02
        and abs(aa_val_f9 - 0.85) < 0.02
        and arm_moved_mm > 50.0
        and ik_disabled_at_11
    )
    details["vmd_import"] = {
        "prior_survived": prior_survived,
        "euler_preserved": euler_preserved,
        "max_bezier_diff": round(max_bezier_diff, 6),
        "non_linear_confirmed": non_linear_confirmed,
        "orbit_radius_mid": round(orbit_radius_mid, 4),
        "expected_radius": round(expected_radius, 4),
    }

    # 5. Explicit Time Editor LAYER_CLIPS with +5 frame facial offset + full undo_journal rollback
    undo_journal = []
    te_res = time_editor_ops.execute_time_editor_live(
        scene, arm,
        {
            "operation": "LAYER_CLIPS",
            "armature": arm.name,
            "clip_a_action": imp_res["body_action"],
            "face_action": imp_res["face_action"],
            "face_mesh": mesh.name,
            "face_frame_offset": 5,
            "face_speed_scale": 1.0,
            "camera_action": imp_res["camera_action"],
            "camera_object": imp_res["camera"],
            "camera_frame_offset": 0,
            "camera_speed_scale": 1.0,
            "speed_scale": 1.0,
            "blend_frames": 0,
            "root_bone": "センター",
            "output_action": "Layered_Offset5",
        },
        undo_journal=undo_journal,
    )
    scene.frame_set(14)
    bpy.context.view_layer.update()
    aa_shifted_f14 = float(mesh.data.shape_keys.key_blocks["あ"].value)
    checks["time_editor_layer_clips_offset"] = (
        te_res["slots_bound"] >= 4
        and abs(aa_shifted_f14 - 0.85) < 0.02
        and te_res["face_channels"] >= 2
    )
    for fn in reversed(undo_journal):
        fn()
    scene.frame_set(9)
    bpy.context.view_layer.update()
    aa_restored_f9 = float(mesh.data.shape_keys.key_blocks["あ"].value)
    checks["time_editor_layer_clips_rollback"] = (
        bpy.data.actions.get("Layered_Offset5") is None
        and abs(aa_restored_f9 - 0.85) < 0.02
    )

    # 6. Guarded Single-Pass Partial-Range IK <-> FK Bake (5..12 inside 1..20) + PoseBone.hide visibility
    ref_wrists = {}
    for fr in range(1, 18):
        scene.frame_set(fr)
        bpy.context.view_layer.update()
        ref_wrists[fr] = (arm.matrix_world @ arm.pose.bones["左手首"].head).copy()

    # Bake full 1..15 to IK first, then partial 5..12 back to FK and verify exterior frames 3 & 14 STAY in IK (1.0)!
    res_to_ik = ik_controls.bake_ik_fk_range(arm, "IK", 1, 15, scene=scene, step=1, hide_inactive=True)
    max_ik_err_mm = 0.0
    for fr in range(1, 16):
        scene.frame_set(fr)
        bpy.context.view_layer.update()
        pos = arm.matrix_world @ arm.pose.bones["左手首"].head
        max_ik_err_mm = max(max_ik_err_mm, (pos - ref_wrists[fr]).length * 1000.0)
    eff_name = next(l["effector"] for l in ik_limbs if l["end"] == "左手首")
    eff_visible_pose_ik = not bool(arm.pose.bones[eff_name].hide)

    # Partial bake FK on frames 5..12 ONLY (with playhead inside range so hide_inactive hides controls in Pose Mode)
    scene.frame_set(8)
    res_partial_fk = ik_controls.bake_ik_fk_range(arm, "FK", 5, 12, scene=scene, step=1, hide_inactive=True)
    eff_hidden_pose_fk = bool(arm.pose.bones[eff_name].hide)
    sw_con = ik_controls.switches(arm, next(l for l in ik_limbs if l["end"] == "左手首"))[0]
    scene.frame_set(3)
    infl_before = float(sw_con.influence)
    scene.frame_set(8)
    infl_inside = float(sw_con.influence)
    scene.frame_set(14)
    infl_after = float(sw_con.influence)

    max_partial_err_mm = 0.0
    for fr in range(1, 16):
        scene.frame_set(fr)
        bpy.context.view_layer.update()
        pos = arm.matrix_world @ arm.pose.bones["左手首"].head
        max_partial_err_mm = max(max_partial_err_mm, (pos - ref_wrists[fr]).length * 1000.0)

    picker_fk = tg.build_rig_picker_data(arm, mask_preset="ALL", hide_inactive_ik=True)
    eff_in_fk_picker = any(b["bone"] == eff_name for b in picker_fk["buttons"])

    checks["partial_range_bake_isolation_and_pose_hide"] = (
        res_to_ik["frames_baked"] == 15
        and res_partial_fk["frames_baked"] == 8
        and res_partial_fk["guarded_left"] and res_partial_fk["guarded_right"]
        and max_ik_err_mm < 10.0
        and max_partial_err_mm < 10.0
        and eff_visible_pose_ik
        and eff_hidden_pose_fk
        and not eff_in_fk_picker
        and abs(infl_before - 1.0) < 1e-4
        and abs(infl_inside - 0.0) < 1e-4
        and abs(infl_after - 1.0) < 1e-4
    )
    details["range_bake"] = {
        "max_ik_err_mm": round(max_ik_err_mm, 3),
        "max_partial_err_mm": round(max_partial_err_mm, 3),
        "infl_before_inside_after": (round(infl_before, 3), round(infl_inside, 3), round(infl_after, 3)),
        "eff_visible_pose_ik": eff_visible_pose_ik,
        "eff_hidden_pose_fk": eff_hidden_pose_fk,
    }

    # 7. Lossless Plateau-Preserving Bake-to-VMD Export + IK Property Export & Round-Trip Verification
    vmd_out = OUT / "baked_export.vmd"
    exp_rep = vmd_import.export_vmd_file(
        bpy.context, str(vmd_out), armature=arm, mesh=mesh, frame_start=1, frame_end=15,
    )
    clone_info = pmx_import.import_file(bpy.context, str(pmx_path), scale=0.08, english=False)
    arm2 = bpy.data.objects[clone_info["armature"]]
    mesh2 = bpy.data.objects[clone_info["mesh"]]
    vmd_import.import_vmd_file(bpy.context, str(vmd_out), armature=arm2, mesh=mesh2, frame_offset=1, layer_in_time_editor=True)
    scene.frame_set(9)
    bpy.context.view_layer.update()
    rt_wrist_err_mm = ((arm2.matrix_world @ arm2.pose.bones["左手首"].head) - ref_wrists[9]).length * 1000.0
    rt_aa_f9 = float(mesh2.data.shape_keys.key_blocks["あ"].value)
    # Regression for P0-2: frame 5 (hold at 0 before blink) and frame 12 (return to 0 after peak) MUST stay ~0.0!
    scene.frame_set(5)
    bpy.context.view_layer.update()
    rt_aa_f5 = float(mesh2.data.shape_keys.key_blocks["あ"].value)
    scene.frame_set(12)
    bpy.context.view_layer.update()
    rt_aa_f12 = float(mesh2.data.shape_keys.key_blocks["あ"].value)
    # Verify IK state transition (disabled at frame 11) survived export + reimport!
    scene.frame_set(11)
    bpy.context.view_layer.update()
    pmx_ik_con2 = next((c for c in arm2.pose.bones["左ひざ"].constraints if c.type == "IK"), None)
    rt_ik_disabled = pmx_ik_con2 is not None and pmx_ik_con2.influence < 0.05

    checks["vmd_export_plateau_and_ik_round_trip"] = (
        exp_rep["verified"]
        and exp_rep["stats"]["bone_keys"] > 0
        and exp_rep["stats"]["morph_keys"] > 0
        and exp_rep["stats"]["property_keys"] >= 2
        and rt_wrist_err_mm < 10.0
        and abs(rt_aa_f9 - 0.85) < 0.02
        and abs(rt_aa_f5) < 0.02
        and abs(rt_aa_f12) < 0.02
        and rt_ik_disabled
    )
    details["vmd_round_trip"] = {
        "stats": exp_rep["stats"],
        "rt_wrist_err_mm": round(rt_wrist_err_mm, 3),
        "rt_aa_f5_f9_f12": (round(rt_aa_f5, 4), round(rt_aa_f9, 4), round(rt_aa_f12, 4)),
        "rt_ik_disabled": rt_ik_disabled,
    }

    # 8. VPD pose import check
    vpd_path = OUT / "pose_test.vpd"
    vpd_path.write_bytes(vmd_format.write_vpd_bytes({
        "model_name": "TestMiku.osm",
        "bones": [{"name": "右腕", "location": (0.0, 0.0, 0.0), "rotation": (0.0, 0.0, -0.258819, 0.965926)}],
        "morphs": [{"name": "まばたき", "weight": 0.75}],
    }))
    vpd_res = vmd_import.import_vmd_file(bpy.context, str(vpd_path), armature=arm2, mesh=mesh2, frame_offset=1, layer_in_time_editor=False)
    checks["vpd_pose_import"] = vpd_res["bones_matched"] == 1 and vpd_res["morphs_matched"] == 1

    success = all(checks.values())
    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2), encoding="utf-8")
    if not success:
        failed = [k for k, v in checks.items() if not v]
        raise AssertionError(f"Failed checks: {failed}\nDetails: {json.dumps(details, indent=2)}")
    print("ANGELO_MMD_IK_TIME_EDITOR_TEST_OK")


if __name__ == "__main__":
    try:
        _run_suite()
    except Exception:
        REPORT.write_text(json.dumps({"success": False, "traceback": traceback.format_exc()}, indent=2), encoding="utf-8")
        raise
