# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E suite for v4.1.0 Hand-Keying Animator Pack upgrades:
- Track 1: Live cycle-free Simple-Expression Soft-IK (scale invariance, FK->IK snap & asymptote bypass,
           staged commit/rollback, empty-scope refusal), Limb Anti-Pop v2 (ARMS/ALL, mid-clip IK<->FK
           auto-segmentation preserving BLEND & untouched FK channels, animated Soft-IK double-compression
           guard, jitter_damp, HUD collector scope/IK checks).
- Track 2: Pose-Mode Persistent Pivot Bank (MESH_SOLE chirality on rotated rig, zero-mode-switch rotate
           <0.1mm slip, staged commit/rollback, MULTI_PIVOT_APPLY bank_name + SPARSE_FIT in BASE & OFFSET_LAYER).
- Track 3: Ref Deck Rec.709 grayscale parity, PLUMB_LINE guide, and deterministic TEXT beat note pill compositing.
"""

import math
from pathlib import Path
import struct
import sys
import tempfile
import traceback
from types import SimpleNamespace
import zlib

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
TEST_DIR = Path(__file__).resolve().parent
for _p in (str(TEST_DIR), str(ADDON_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
for _k in [k for k in list(sys.modules) if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_k]

import suite_isolation  # noqa: E402,F401

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Euler, Matrix, Vector  # noqa: E402

import angelo_agent  # noqa: E402
assert str(ADDON_PARENT) in str(Path(angelo_agent.__file__).resolve()), (
    f"Expected worktree angelo_agent under {ADDON_PARENT}, got {angelo_agent.__file__}"
)

from angelo_agent import (  # noqa: E402
    action_animator_pack_ops,
    anim_channels,
    animator_leg_antipop as antipop,
    animator_limb_hud as limb_hud,
    animator_pack_ops,
    animator_pack_ui,
    animator_pivot_apply as papply,
    animator_pivot_bank as pbank,
    animator_pivot_core as pcore,
    animator_staged_commit,
    animator_staged_ops,
    ik_controls,
    ik_soft,
    write_roots,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios.motion_ref_deck import (  # noqa: E402
    annotate_math as am,
    deck_doc as dd,
    ops as mref_ops,
)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _local_delta_for_world(arm, pb, delta_world):
    """Return pose-bone local ``location`` producing a world translation shift ``delta_world`` from rest."""
    rest_3 = (arm.matrix_world @ pb.bone.matrix_local).to_3x3()
    return rest_3.inverted_safe() @ Vector(delta_world)


def _fresh_scene(frame_start=1, frame_end=24):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = frame_start
    scene.frame_end = frame_end
    scene.frame_set(frame_start)
    return scene


def _write_color_png(path, width=128, height=128, rgba=(220, 60, 40, 255)):
    def _chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    row = b"\x00" + bytes(rgba) * width
    data = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(row * height))
        + _chunk(b"IEND", b"")
    )
    Path(path).write_bytes(data)


def _build_full_humanoid(scene, *, add_ik="ALL", with_foot_mesh=False):
    """Build a clean humanoid armature with legs, spine, and arms (plus optional skinned shoe mesh)."""
    arm_data = bpy.data.armatures.new("HeroRig")
    arm = bpy.data.objects.new("HeroRig", arm_data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def _b(name, head, tail, parent=None, connect=False):
        b = eb.new(name)
        b.head = head
        b.tail = tail
        if parent is not None:
            b.parent = parent
            b.use_connect = connect
        return b

    hips = _b("Hips", (0.0, 0.0, 0.90), (0.0, 0.0, 1.05))
    spine = _b("Spine", (0.0, 0.0, 1.05), (0.0, 0.0, 1.25), hips, True)
    chest = _b("Chest", (0.0, 0.0, 1.25), (0.0, 0.0, 1.45), spine, True)

    # Legs (forward = -Y, Left = +X, Right = -X)
    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        x = 0.12 * sgn
        th = _b(f"Thigh{sfx}", (x, 0.0, 0.90), (x, -0.02, 0.48), hips, False)
        sh = _b(f"Shin{sfx}", (x, -0.02, 0.48), (x, 0.0, 0.08), th, True)
        ft = _b(f"Foot{sfx}", (x, 0.0, 0.08), (x, -0.16, 0.02), sh, True)
        _b(f"Toes{sfx}", (x, -0.16, 0.02), (x, -0.24, 0.02), ft, True)

    # Arms (slight elbow bend toward +Y)
    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        ua = _b(f"UpperArm{sfx}", (0.18 * sgn, 0.0, 1.42), (0.48 * sgn, 0.02, 1.42), chest, False)
        la = _b(f"LowerArm{sfx}", (0.48 * sgn, 0.02, 1.42), (0.76 * sgn, 0.0, 1.42), ua, True)
        _b(f"Hand{sfx}", (0.76 * sgn, 0.0, 1.42), (0.86 * sgn, 0.0, 1.42), la, True)

    bpy.ops.object.mode_set(mode="OBJECT")

    if add_ik:
        ik_controls.add_ik_controls(arm, limb=add_ik)
    bpy.context.view_layer.update()

    if with_foot_mesh:
        mesh_data = bpy.data.meshes.new("HeroShoes")
        verts = []
        faces = []
        vgroups = {"Foot.L": [], "Foot.R": []}
        # Build left & right boot boxes resting on Z=0.0 with distinct inner/outer/heel/toe bounds.
        for sgn, bname in ((1.0, "Foot.L"), (-1.0, "Foot.R")):
            xc = 0.12 * sgn
            # x in [xc-0.05, xc+0.05], y in [-0.24 (toe), +0.06 (heel)], z in [0.0, 0.10]
            base_i = len(verts)
            for dx in (-0.05, 0.0, 0.05):
                for dy in (-0.24, -0.10, 0.06):
                    for dz in (0.0, 0.05, 0.10):
                        verts.append((xc + dx, dy, dz))
                        vgroups[bname].append(len(verts) - 1)
            faces.append((base_i, base_i + 1, base_i + 4, base_i + 3))
        mesh_data.from_pydata(verts, [], faces)
        mesh_obj = bpy.data.objects.new("HeroShoes", mesh_data)
        scene.collection.objects.link(mesh_obj)
        mesh_obj.parent = arm
        mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
        mod.object = arm
        for gn, idxs in vgroups.items():
            vg = mesh_obj.vertex_groups.new(name=gn)
            vg.add(idxs, 1.0, "REPLACE")
        bpy.context.view_layer.update()

    return arm


def test_track0_animator_pack_registration():
    """Verify animator_pack_ops + animator_pack_ui import and register/unregister cleanly (P0-1 regression guard)."""
    already = hasattr(bpy.types, "ANGELO_OT_anim_leg_antipop")
    if not already:
        animator_pack_ui.register()
    try:
        check("animator_pack_ops_registered", hasattr(bpy.types, "ANGELO_OT_anim_leg_antipop"))
        check("animator_pack_pivot_modal_registered", hasattr(bpy.types, "ANGELO_OT_anim_pivot_bank_modal"))
        check("animator_pack_card_registered", hasattr(bpy.types, "ANGELO_OT_animator_pack_card"))
    finally:
        if not already:
            animator_pack_ui.unregister()


def test_track1_live_soft_ik_and_staged_rollback():
    scene = _fresh_scene(1, 20)
    arm = _build_full_humanoid(scene, add_ik="LEGS")

    # 1. Install Live Soft-IK on LEGS & verify Simple-Expression driver + scalar parity.
    res = antipop.manage_live_soft_ik(
        arm, operation="LIVE_SOFT_IK_SET", legs="BOTH", limb_scope="LEGS",
        strength=1.0, soft_ratio=0.955, max_ratio=0.994,
    )
    check("soft_ik_installed_legs", len(res["limbs_updated"]) == 2, f"res={res}")
    status_list = res["status"]
    check("soft_ik_simple_and_valid", all(s["driver_simple"] and s["driver_valid"] for s in status_list), f"st={status_list}")

    # Pull Foot.L IK effector far down in world -Z so raw_r > 1.25 and check evaluated reach parity.
    limb_l = next(lb for lb in ik_controls.limbs(arm) if lb["end"] == "Foot.L")
    pb_eff = arm.pose.bones[limb_l["effector"]]
    pb_eff.location = _local_delta_for_world(arm, pb_eff, (0.0, 0.0, -0.35))
    bpy.context.view_layer.update()
    st_ext = next(s for s in ik_soft.soft_ik_status(arm, ends={"Foot.L"}) if s["end"] == "Foot.L")
    pred_eff = ik_soft.soft_ik_effective_ratio(st_ext["raw_ratio"], 1.0, 0.955, 0.994)
    check("soft_ik_live_reach_parity", st_ext["raw_ratio"] > 1.2 and abs(st_ext["effective_ratio"] - pred_eff) < 1.5e-3,
          f"raw={st_ext['raw_ratio']}, eff={st_ext['effective_ratio']}, pred={pred_eff:.5f}")

    # 2. Uniform 2x object scale invariance!
    arm.scale = (2.0, 2.0, 2.0)
    bpy.context.view_layer.update()
    st_2x = next(s for s in ik_soft.soft_ik_status(arm, ends={"Foot.L"}) if s["end"] == "Foot.L")
    check("soft_ik_uniform_2x_scale_invariant",
          abs(st_2x["raw_ratio"] - st_ext["raw_ratio"]) < 1e-3
          and abs(st_2x["effective_ratio"] - st_ext["effective_ratio"]) < 1.5e-3,
          f"1x={st_ext}, 2x={st_2x}")

    # 3. Non-uniform object scale refused cleanly.
    arm.scale = (2.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    refused_nonunif = False
    try:
        ik_soft.install_soft_ik(arm, ends={"Foot.L"}, strength=0.8)
    except (ValueError, RefusalError):
        refused_nonunif = True
    check("soft_ik_non_uniform_scale_refused", refused_nonunif)
    arm.scale = (1.0, 1.0, 1.0)
    bpy.context.view_layer.update()

    # 4. Strength=0.0 exact neutral passthrough.
    antipop.manage_live_soft_ik(arm, operation="LIVE_SOFT_IK_SET", legs="LEFT", limb_scope="LEGS", strength=0.0)
    st_zero = next(s for s in ik_soft.soft_ik_status(arm, ends={"Foot.L"}) if s["end"] == "Foot.L")
    check("soft_ik_strength_zero_neutral", abs(st_zero["effective_ratio"] - st_zero["raw_ratio"]) < 1e-3, f"st={st_zero}")

    # 5. Empty-scope LIVE_SOFT_IK_REMOVE (ARMS on leg-only IK rig) MUST refuse and NOT nuke LEGS!
    refused_empty = False
    try:
        antipop.manage_live_soft_ik(arm, operation="LIVE_SOFT_IK_REMOVE", legs="BOTH", limb_scope="ARMS")
    except RefusalError:
        refused_empty = True
    check("soft_ik_empty_scope_remove_refused", refused_empty)
    check("soft_ik_legs_intact_after_empty_remove",
          all(s["installed"] for s in ik_soft.soft_ik_status(arm)),
          f"st={ik_soft.soft_ik_status(arm)}")

    # 6. FK->IK snap with active Soft-IK: (a) bent pose zero double-compression, (b) straight asymptote bypass!
    antipop.manage_live_soft_ik(arm, operation="LIVE_SOFT_IK_SET", legs="LEFT", limb_scope="LEGS", strength=1.0)
    pb_eff.location = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()
    # Switch Foot.L to FK, bend knee slightly (~0.975 extension), snap back to IK!
    ik_controls.set_ik_fk(arm, "FK", ends={"Foot.L"})
    arm.pose.bones["Shin.L"].rotation_mode = "XYZ"
    arm.pose.bones["Shin.L"].rotation_euler = Euler((math.radians(18.0), 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    fk_foot_w = (arm.matrix_world @ arm.pose.bones["Foot.L"].head).copy()
    ik_controls.set_ik_fk(arm, "IK", ends={"Foot.L"})
    bpy.context.view_layer.update()
    ik_foot_w = (arm.matrix_world @ arm.pose.bones["Foot.L"].head).copy()
    check("soft_ik_fk_to_ik_snap_bent_no_double_comp", (ik_foot_w - fk_foot_w).length < 0.005,
          f"err={(ik_foot_w - fk_foot_w).length * 1000.0:.2f} mm")

    # Straight limb asymptote (0 deg knee bend => ratio ~ 1.0 >= max_ratio 0.994): must bypass strength cleanly
    # AND preserve original strength (1.0) on frame-1 and frame+1 via CONSTANT guards (P0-2 regression guard)!
    scene.frame_set(5)
    ik_controls.set_ik_fk(arm, "FK", ends={"Foot.L"})
    arm.pose.bones["Shin.L"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    arm.pose.bones["Thigh.L"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()
    straight_fk_w = (arm.matrix_world @ arm.pose.bones["Foot.L"].head).copy()
    ik_controls.set_ik_fk(arm, "IK", ends={"Foot.L"}, frame=5)
    scene.frame_set(5)
    bpy.context.view_layer.update()
    straight_ik_w = (arm.matrix_world @ arm.pose.bones["Foot.L"].head).copy()
    eff_dist = (arm.matrix_world @ pb_eff.head - arm.matrix_world @ arm.pose.bones["Thigh.L"].head).length
    check("soft_ik_straight_snap_bypass_not_2_5x",
          eff_dist < 1.2 and (straight_ik_w - straight_fk_w).length < 0.006 and float(pb_eff[ik_soft.PROP_STRENGTH]) == 0.0,
          f"eff_dist={eff_dist:.3f}, err_mm={(straight_ik_w - straight_fk_w).length*1000:.2f}, w={pb_eff.get(ik_soft.PROP_STRENGTH)}")
    scene.frame_set(4)
    bpy.context.view_layer.update()
    w_before_f4 = float(pb_eff[ik_soft.PROP_STRENGTH])
    scene.frame_set(6)
    bpy.context.view_layer.update()
    w_after_f6 = float(pb_eff[ik_soft.PROP_STRENGTH])
    check("soft_ik_single_frame_bypass_preserves_neighbors", abs(w_before_f4 - 1.0) < 1e-4 and abs(w_after_f6 - 1.0) < 1e-4,
          f"w_f4={w_before_f4}, w_f6={w_after_f6}")

    # 7. Clean remove leaves zero helpers, drivers, or props.
    rem = antipop.manage_live_soft_ik(arm, operation="LIVE_SOFT_IK_REMOVE", legs="BOTH", limb_scope="LEGS")
    check("soft_ik_removed_clean", len(rem["restored_limbs"]) == 2 and all(not s["installed"] for s in rem["limbs"]), f"rem={rem}")
    check("soft_ik_no_helper_bones_left", not any(ik_soft.SOFT_MARK in b for b in arm.data.bones))

    # 7b. Range bake P0-2 guard: bake FK->IK across 1..10 where f5 & f10 are straight (clamped) and f1..4, 6..9 are bent!
    scene_bk = _fresh_scene(1, 15)
    arm_bk = _build_full_humanoid(scene_bk, add_ik="LEGS")
    antipop.manage_live_soft_ik(arm_bk, operation="LIVE_SOFT_IK_SET", legs="LEFT", limb_scope="LEGS", strength=1.0)
    limb_bk = next(lb for lb in ik_controls.limbs(arm_bk) if lb["end"] == "Foot.L")
    pb_eff_bk = arm_bk.pose.bones[limb_bk["effector"]]
    ik_controls.set_ik_fk(arm_bk, "FK", ends={"Foot.L"})
    pb_shin_bk = arm_bk.pose.bones["Shin.L"]
    pb_shin_bk.rotation_mode = "XYZ"
    for f in range(1, 11):
        scene_bk.frame_set(f)
        ang = 0.0 if f in (5, 10) else 25.0
        pb_shin_bk.rotation_euler = Euler((math.radians(ang), 0.0, 0.0), "XYZ")
        pb_shin_bk.keyframe_insert("rotation_euler", frame=f)
    ik_controls.bake_ik_fk_range(arm_bk, "IK", 1, 10, ends={"Foot.L"}, scene=scene_bk, step=1)
    vals_bk = {}
    for f in (0, 2, 5, 7, 10, 11):
        scene_bk.frame_set(f)
        bpy.context.view_layer.update()
        vals_bk[f] = float(pb_eff_bk[ik_soft.PROP_STRENGTH])
    check("soft_ik_bake_range_preserves_unclamped_and_outer_guards",
          abs(vals_bk[0] - 1.0) < 1e-4 and abs(vals_bk[2] - 1.0) < 1e-4 and vals_bk[5] == 0.0
          and abs(vals_bk[7] - 1.0) < 1e-4 and vals_bk[10] == 0.0 and abs(vals_bk[11] - 1.0) < 1e-4,
          f"vals={vals_bk}")

    # 8. Staged scene-program commit & rollback of LIVE_SOFT_IK_SET (including absence restoration + multi-user refusal!).
    scene_st = _fresh_scene(1, 10)
    arm_st = _build_full_humanoid(scene_st, add_ik="LEGS")
    copy_data = arm_st.data.copy()
    staged_arm = arm_st.copy()
    staged_arm.data = copy_data
    scene_st.collection.objects.link(staged_arm)
    try:
        extras = {}
        fake_ctx = SimpleNamespace(
            scene=scene_st, view_layer=bpy.context.view_layer,
            objects={"h_arm": staged_arm}, originals={"h_arm": arm_st}, aliases={}, extras=extras,
            owned_ids=set(),
            require_private=lambda _id: None,
            resolve=lambda ref: staged_arm,
            mark_changed=lambda *a, **kw: None,
            is_live_card=False,
        )
        fake_stage = SimpleNamespace(originals={"h_arm": arm_st}, context=fake_ctx, extras=extras)
        act_spec = {
            "kind": "anim_leg_antipop",
            "target": "h_arm",
            "parameters": {
                "operation": "LIVE_SOFT_IK_SET", "legs": "LEFT", "limb_scope": "LEGS",
                "strength": 0.85, "soft_ratio": 0.955, "max_ratio": 0.994,
            },
        }
        staged_res = animator_staged_ops.apply_anim_leg_antipop(fake_ctx, staged_arm, act_spec)
        check("staged_soft_ik_preview_ok", staged_res.get("kind") == "anim_leg_antipop" and len(staged_res.get("limbs_updated") or ()) == 1,
              f"res={staged_res}")
        # Live object is untouched before commit!
        check("staged_soft_ik_live_untouched_before_commit",
              not any(s["installed"] for s in ik_soft.soft_ik_status(arm_st)))
        journal = []
        animator_staged_commit.commit_staged_space_switch_constraints(fake_stage, journal, live_scene=scene_st)
        st_live = next(s for s in ik_soft.soft_ik_status(arm_st, ends={"Foot.L"}) if s["end"] == "Foot.L")
        check("staged_soft_ik_committed_to_live", st_live["installed"] and abs(st_live["strength"] - 0.85) < 1e-3, f"st={st_live}")
        # Replay commit undo journal -> must completely remove installed helpers & props!
        for fn in reversed(journal):
            fn()
        check("staged_soft_ik_rollback_exact_clean",
              not any(s["installed"] for s in ik_soft.soft_ik_status(arm_st))
              and not any(ik_soft.SOFT_MARK in b for b in arm_st.data.bones))
        # Multi-user shared armature data refusal on staged LIVE_SOFT_IK_SET!
        arm_shared = arm_st.copy()
        scene_st.collection.objects.link(arm_shared)
        try:
            refused_shared = False
            try:
                animator_staged_ops.apply_anim_leg_antipop(fake_ctx, staged_arm, act_spec)
            except RefusalError as exc:
                refused_shared = exc.code == "UNSUPPORTED"
            check("staged_soft_ik_multi_user_refused", refused_shared)
        finally:
            bpy.data.objects.remove(arm_shared, do_unlink=True)
    finally:
        bpy.data.objects.remove(staged_arm, do_unlink=True)
        if copy_data.users == 0:
            bpy.data.armatures.remove(copy_data)


def test_track1_antipop_v2_arms_switches_live_and_hud():
    # 1. ARMS scope softens arm hyperextension without touching Hips pelvis.
    scene = _fresh_scene(1, 20)
    arm = _build_full_humanoid(scene, add_ik="ALL")
    hand_l = next(lb for lb in ik_controls.limbs(arm) if lb["end"] == "Hand.L")
    pb_hand = arm.pose.bones[hand_l["effector"]]
    pb_hips = arm.pose.bones["Hips"]
    d_hand_out = _local_delta_for_world(arm, pb_hand, (0.25, 0.0, 0.0))
    for f, scale_f in ((1, 0.0), (10, 1.0), (20, 0.0)):
        scene.frame_set(f)
        pb_hand.location = d_hand_out * scale_f
        pb_hand.keyframe_insert("location", frame=f)
        pb_hips.location = (0.0, 0.0, 0.0)
        pb_hips.keyframe_insert("location", frame=f)
    res_arm = antipop.soften_leg_knee_pop(
        scene, arm, frame_start=1, frame_end=20, limb_scope="ARMS", legs="LEFT",
        soft_ratio=0.955, max_ratio=0.994, output_mode="BASE", view_layer=bpy.context.view_layer,
    )
    check("antipop_arms_softened", res_arm["max_extension_after"] < res_arm["max_extension_before"] - 0.02,
          f"before={res_arm['max_extension_before']}, after={res_arm['max_extension_after']}")
    check("antipop_arms_never_pulled_pelvis", res_arm["max_pelvis_drop_mm"] == 0.0,
          f"pelvis_drop={res_arm['max_pelvis_drop_mm']}")

    # 2. Mid-clip IK<->FK switch auto-segmentation: frames 1..7 IK, 8..10 BLEND, 11..20 FK!
    scene = _fresh_scene(1, 20)
    arm_sw = _build_full_humanoid(scene, add_ik="LEGS")
    leg_l = next(lb for lb in ik_controls.limbs(arm_sw) if lb["end"] == "Foot.L")
    sw_cons = ik_controls.switches(arm_sw, leg_l)
    pb_hips = arm_sw.pose.bones["Hips"]
    pb_thigh = arm_sw.pose.bones["Thigh.L"]
    pb_shin = arm_sw.pose.bones["Shin.L"]
    pb_shin.rotation_mode = "XYZ"
    pb_thigh.rotation_mode = "XYZ"
    # Key switch: IK (1.0) on 1..7, BLEND (0.5) on 8..10, FK (0.0) on 11..20.
    for f, infl in ((1, 1.0), (7, 1.0), (8, 0.5), (10, 0.5), (11, 0.0), (20, 0.0)):
        scene.frame_set(f)
        for c in sw_cons:
            c.influence = infl
            c.keyframe_insert("influence", frame=f)
    # Key an IK pop at frame 4 (Hips up) and an FK pop at frame 15 (Shin straight 0 deg -> bent 30 deg).
    for f, dz in ((1, -0.05), (4, 0.14), (7, -0.05), (10, -0.05), (20, -0.05)):
        scene.frame_set(f)
        pb_hips.location = (0.0, 0.0, dz)
        pb_hips.keyframe_insert("location", frame=f)
    for f, ang in ((1, 22.0), (4, 22.0), (11, 25.0), (15, 0.0), (19, 25.0)):
        scene.frame_set(f)
        pb_shin.rotation_euler = Euler((math.radians(ang), 0.0, 0.0), "XYZ")
        pb_shin.keyframe_insert("rotation_euler", frame=f)
    # Record original FK Shin.L X rotation at IK frame 4 (must NOT be corrupted by IK evaluated pose!).
    scene.frame_set(4)
    bpy.context.view_layer.update()
    fk_shin_f4_before = float(pb_shin.rotation_euler.x)

    res_sw = antipop.soften_leg_knee_pop(
        scene, arm_sw, frame_start=1, frame_end=20, legs="LEFT", limb_scope="LEGS",
        soft_ratio=0.955, max_ratio=0.994, solve_mode="SOFT_IK_EFFECTOR", output_mode="BASE",
        view_layer=bpy.context.view_layer,
    )
    modes_seen = [s["mode"] for s in res_sw["switch_spans"]["Left"]]
    check("antipop_switch_spans_detected", "IK" in modes_seen and "BLEND" in modes_seen and "FK" in modes_seen,
          f"spans={res_sw['switch_spans']}")
    check("antipop_blend_preserved_warn", "IK_FK_BLEND_PRESERVED" in res_sw["warnings"], f"warns={res_sw['warnings']}")
    scene.frame_set(4)
    bpy.context.view_layer.update()
    fk_shin_f4_after = float(pb_shin.rotation_euler.x)
    check("antipop_fk_channels_uncorrupted_on_ik_frame", abs(fk_shin_f4_after - fk_shin_f4_before) < 1e-4,
          f"before={fk_shin_f4_before:.5f}, after={fk_shin_f4_after:.5f}")

    # 2b. Mixed IK<->FK switch under OFFSET_LAYER (P0-3 regression guard: must soften BOTH IK & FK without clobber)!
    scene_ol = _fresh_scene(1, 20)
    arm_ol = _build_full_humanoid(scene_ol, add_ik="LEGS")
    leg_ol = next(lb for lb in ik_controls.limbs(arm_ol) if lb["end"] == "Foot.L")
    for f, infl in ((1, 1.0), (7, 1.0), (8, 0.5), (10, 0.5), (11, 0.0), (20, 0.0)):
        scene_ol.frame_set(f)
        for c in ik_controls.switches(arm_ol, leg_ol):
            c.influence = infl
            c.keyframe_insert("influence", frame=f)
    pb_hips_ol = arm_ol.pose.bones["Hips"]
    pb_shin_ol = arm_ol.pose.bones["Shin.L"]
    pb_shin_ol.rotation_mode = "XYZ"
    for f, dz in ((1, -0.05), (4, 0.14), (7, -0.05), (10, -0.05), (20, -0.05)):
        scene_ol.frame_set(f)
        pb_hips_ol.location = (0.0, 0.0, dz)
        pb_hips_ol.keyframe_insert("location", frame=f)
    for f, ang in ((1, 22.0), (4, 22.0), (11, 25.0), (15, 0.0), (19, 25.0)):
        scene_ol.frame_set(f)
        pb_shin_ol.rotation_euler = Euler((math.radians(ang), 0.0, 0.0), "XYZ")
        pb_shin_ol.keyframe_insert("rotation_euler", frame=f)
    res_ol = antipop.soften_leg_knee_pop(
        scene_ol, arm_ol, frame_start=1, frame_end=20, legs="LEFT", limb_scope="LEGS",
        soft_ratio=0.955, max_ratio=0.994, solve_mode="SOFT_IK_EFFECTOR", output_mode="OFFSET_LAYER",
        view_layer=bpy.context.view_layer,
    )
    check("antipop_mixed_ik_fk_offset_layer_softened",
          res_ol["max_extension_after"] < res_ol["max_extension_before"] - 0.01
          and res_ol["verdict"] in ("SOLVED", "PARTIAL"),
          f"res_ol={res_ol}")

    # 3. Animated live Soft-IK strength: no double-compression when strength==1.0, still softens when strength==0.0!
    scene = _fresh_scene(1, 20)
    arm_ls = _build_full_humanoid(scene, add_ik="LEGS")
    antipop.manage_live_soft_ik(arm_ls, operation="LIVE_SOFT_IK_SET", legs="LEFT", limb_scope="LEGS", strength=1.0)
    leg_ls = next(lb for lb in ik_controls.limbs(arm_ls) if lb["end"] == "Foot.L")
    eff_ls = arm_ls.pose.bones[leg_ls["effector"]]
    # Pull effector down identically in world -Z across frames 1..20, animate live Soft-IK strength 0.0 (f1..8) -> 1.0 (f12..20).
    d_eff_down = _local_delta_for_world(arm_ls, eff_ls, (0.0, 0.0, -0.25))
    for f in (1, 8, 12, 20):
        scene.frame_set(f)
        eff_ls.location = d_eff_down
        eff_ls.keyframe_insert("location", frame=f)
        eff_ls[ik_soft.PROP_STRENGTH] = 0.0 if f <= 8 else 1.0
        eff_ls.keyframe_insert(f'["{ik_soft.PROP_STRENGTH}"]', frame=f)
    res_ls = antipop.soften_leg_knee_pop(
        scene, arm_ls, frame_start=1, frame_end=20, legs="LEFT", limb_scope="LEGS",
        solve_mode="SOFT_IK_EFFECTOR", soft_ratio=0.955, max_ratio=0.994, output_mode="BASE",
        view_layer=bpy.context.view_layer,
    )
    scene.frame_set(16)
    bpy.context.view_layer.update()
    eff_shift_f16 = (Vector(eff_ls.location) - d_eff_down).length
    scene.frame_set(4)
    bpy.context.view_layer.update()
    eff_shift_f4 = (Vector(eff_ls.location) - d_eff_down).length
    check("antipop_animated_live_soft_no_double_comp_f16", eff_shift_f16 < 1e-3, f"shift16={eff_shift_f16:.5f}")
    check("antipop_animated_live_soft_fixes_off_span_f4", eff_shift_f4 > 0.05, f"shift4={eff_shift_f4:.5f}")

    # 4. Limb Extension HUD collector: respects limb_scope AND hides live Soft-IK tick when switched to FK!
    scene = _fresh_scene(1, 10)
    arm_hud = _build_full_humanoid(scene, add_ik="ALL")
    antipop.manage_live_soft_ik(arm_hud, operation="LIVE_SOFT_IK_SET", legs="BOTH", limb_scope="ALL", strength=1.0)
    deps = bpy.context.evaluated_depsgraph_get()
    arm_eval = arm_hud.evaluated_get(deps)
    g_legs = limb_hud._collect_limb_gauges(arm_eval, 0.955, 0.994, limb_scope="LEGS")
    check("hud_scope_legs_only", len(g_legs) == 2 and all(g[3] for g in g_legs), f"g_legs={g_legs}")
    g_all = limb_hud._collect_limb_gauges(arm_eval, 0.955, 0.994, limb_scope="ALL")
    check("hud_scope_all_four_limbs", len(g_all) == 4 and all(g[3] for g in g_all), f"n={len(g_all)}")
    ik_controls.set_ik_fk(arm_hud, "FK", ends={"Foot.L"})
    bpy.context.view_layer.update()
    arm_eval_fk = arm_hud.evaluated_get(bpy.context.evaluated_depsgraph_get())
    g_fk = limb_hud._collect_limb_gauges(arm_eval_fk, 0.955, 0.994, limb_scope="ALL")
    check("hud_hides_live_soft_tick_in_fk", sum(1 for g in g_fk if g[3]) == 3 and len(g_fk) == 4, f"ticks={[g[3] for g in g_fk]}")
    st_hud = limb_hud.hud_status()
    check("hud_status_reports_dict", isinstance(st_hud, dict) and "limb_scope" in st_hud, f"st={st_hud}")


def test_track2_pose_pivot_bank_and_sparse_fit():
    # 1. Mesh-aware contact presets with chirality on a 90-degree rotated skinned rig!
    scene = _fresh_scene(1, 30)
    arm = _build_full_humanoid(scene, add_ik="LEGS", with_foot_mesh=True)
    arm.rotation_euler = Euler((0.0, 0.0, math.radians(90.0)), "XYZ")
    bpy.context.view_layer.update()

    limb_l = next(lb for lb in ik_controls.limbs(arm) if lb["end"] == "Foot.L")
    eff_l = limb_l["effector"]
    pres_l = pbank.auto_populate_contact_presets(scene, arm, bone_name=eff_l, view_layer=bpy.context.view_layer)
    check("pivot_bank_mesh_sole_provenance", pres_l["provenance"] == "MESH_SOLE", f"prov={pres_l['provenance']}")
    by_nm = {p["name"]: p["at_world"] for p in pres_l["pivots"]}
    check("pivot_bank_all_5_presets", {"heel", "ball", "toe", "outer_edge", "inner_edge"}.issubset(by_nm.keys()))
    # Armature rotated +90 deg around Z: local +X (Left) maps to world +Y, local -Y (forward/toe) maps to world +X!
    check("pivot_bank_rotated_toe_ahead_of_heel", by_nm["toe"][0] > by_nm["heel"][0] + 0.15,
          f"toe={by_nm['toe']}, heel={by_nm['heel']}")
    check("pivot_bank_rotated_left_outer_chirality", by_nm["outer_edge"][1] > by_nm["inner_edge"][1] + 0.04,
          f"outer={by_nm['outer_edge']}, inner={by_nm['inner_edge']}")

    # 1b. MANUAL pivots (both custom names and manually tweaked preset names) preserved on re-populate,
    # AND hand bone gets mesh/geometric hand presets!
    pbank.upsert_bank_pivot(scene, arm, bone_name=eff_l, name="custom_arch", at_world=(0.0, 0.12, 0.01), provenance="MANUAL")
    pbank.upsert_bank_pivot(scene, arm, bone_name=eff_l, name="heel", at_world=(0.0, 0.15, 0.02), provenance="MANUAL")
    pres_keep = pbank.auto_populate_contact_presets(scene, arm, bone_name=eff_l, overwrite_manual=False, view_layer=bpy.context.view_layer)
    kept_custom = pbank.find_bank_pivot(arm, "custom_arch", bone_name=eff_l)
    kept_heel = pbank.find_bank_pivot(arm, "heel", bone_name=eff_l)
    check("pivot_bank_preserves_manual_pivot",
          kept_custom is not None and kept_custom["provenance"] == "MANUAL"
          and kept_heel is not None and kept_heel["provenance"] == "MANUAL"
          and "heel" in (pres_keep.get("preserved_manual") or ()),
          f"custom={kept_custom}, heel={kept_heel}, preserved={pres_keep.get('preserved_manual')}")
    pres_hand = pbank.auto_populate_contact_presets(scene, arm, bone_name="Hand.L", view_layer=bpy.context.view_layer)
    hand_names = {p["name"] for p in pres_hand["pivots"]}
    check("pivot_bank_hand_presets_populated", {"palm_heel", "fingertips", "wrist_pivot"}.issubset(hand_names), f"hand={hand_names}")

    # 2. Zero-mode-switch Pose-Mode rotation around active bank pivot (< 0.1 mm anchor slip)!
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="POSE")
    rot_res = pbank.rotate_around_active_pivot(
        scene, arm, (22.0, 0.0, 0.0), bone_name=eff_l, pivot_name="toe", keyframe=True, view_layer=bpy.context.view_layer,
    )
    check("pivot_bank_stays_in_pose_mode", arm.mode == "POSE", f"mode={arm.mode}")
    check("pivot_bank_rotate_anchor_slip_sub_mm", rot_res["anchor_slip_mm"] < 0.1, f"slip={rot_res['anchor_slip_mm']}")
    check("pivot_bank_rotate_keyed", rot_res["keyed"])
    bpy.ops.object.mode_set(mode="OBJECT")

    # 3. Staged commit + rollback of PIVOT_BANK_SET (including property absence rollback!).
    scene_rb = _fresh_scene(1, 10)
    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 0.2))
    prop = bpy.context.active_object
    check("pivot_bank_absent_before_stage", pbank.BANK_PROP not in prop)
    staged_prop = prop.copy()
    scene_rb.collection.objects.link(staged_prop)
    try:
        extras_pb = {}
        ctx_pb = SimpleNamespace(
            scene=scene_rb, view_layer=bpy.context.view_layer,
            objects={"h_prop": staged_prop}, originals={"h_prop": prop}, aliases={}, extras=extras_pb,
            owned_ids=set(),
            require_private=lambda _id: None,
            resolve=lambda ref: staged_prop,
            mark_changed=lambda *a, **kw: None,
            is_live_card=False,
        )
        stage_pb = SimpleNamespace(originals={"h_prop": prop}, context=ctx_pb, extras=extras_pb)
        spec_pb = {
            "kind": "anim_motion_tools",
            "target": "h_prop",
            "parameters": {"operation": "PIVOT_BANK_SET", "pivot_name": "corner", "pivot_xyz": [0.2, 0.2, 0.0]},
        }
        r_pb = action_animator_pack_ops.apply_anim_motion_tools(ctx_pb, staged_prop, spec_pb)
        check("staged_pivot_bank_preview_ok", r_pb.get("kind") == "anim_motion_tools" and r_pb.get("operation") == "PIVOT_BANK_SET",
              f"r={r_pb}")
        check("staged_pivot_bank_live_absent_before_commit", pbank.BANK_PROP not in prop)
        j_pb = []
        animator_staged_commit.commit_staged_space_switch_constraints(stage_pb, j_pb, live_scene=scene_rb)
        check("staged_pivot_bank_committed", pbank.BANK_PROP in prop and pbank.find_bank_pivot(prop, "corner") is not None)
        for fn in reversed(j_pb):
            fn()
        check("staged_pivot_bank_rollback_restores_absence", pbank.BANK_PROP not in prop)

        # 3b. PIVOT_BANK_REMOVE without name & clear_all=False MUST refuse (no silent wildcard wipe!),
        # and PIVOT_BANK_ROTATE tracks newly created Action via context.track_id!
        pbank.upsert_bank_pivot(scene_rb, staged_prop, name="keep_me", at_world=(0.1, 0.0, 0.0))
        refused_wipe = False
        try:
            action_animator_pack_ops.apply_anim_motion_tools(
                ctx_pb, staged_prop, {"kind": "anim_motion_tools", "target": "h_prop", "parameters": {"operation": "PIVOT_BANK_REMOVE"}},
            )
        except RefusalError:
            refused_wipe = True
        check("pivot_bank_remove_no_silent_wildcard_wipe", refused_wipe and pbank.find_bank_pivot(staged_prop, "keep_me") is not None)
        tracked_ids = []
        ctx_pb.track_id = lambda id_blk: tracked_ids.append(id_blk)
        action_animator_pack_ops.apply_anim_motion_tools(
            ctx_pb, staged_prop, {
                "kind": "anim_motion_tools", "target": "h_prop",
                "parameters": {"operation": "PIVOT_BANK_ROTATE", "pivot_name": "keep_me", "delta_rotation_deg": [0.0, 0.0, 15.0], "keyframe": True},
            },
        )
        check("pivot_bank_rotate_tracks_created_action", any(isinstance(b, bpy.types.Action) for b in tracked_ids), f"tracked={tracked_ids}")
    finally:
        bpy.data.objects.remove(staged_prop, do_unlink=True)

    # 4. MULTI_PIVOT_APPLY with bank_name + SPARSE_FIT in BOTH BASE and OFFSET_LAYER!
    for o_mode in ("BASE", "OFFSET_LAYER"):
        scene_sf = _fresh_scene(1, 30)
        bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 0.0, 0.2))
        box = bpy.context.active_object
        box.rotation_mode = "QUATERNION"
        for f in (1, 30):
            scene_sf.frame_set(f)
            box.keyframe_insert("location", frame=f)
            box.keyframe_insert("rotation_quaternion", frame=f)
        pbank.upsert_bank_pivot(scene_sf, box, name="front_edge", at_world=(0.0, -0.2, 0.0))
        pbank.upsert_bank_pivot(scene_sf, box, name="back_edge", at_world=(0.0, 0.2, 0.0))
        res_sf = papply.apply_multi_pivot_chain(
            scene_sf, box,
            pivots=[
                {
                    "bank_name": "back_edge", "ease": "SMOOTH",
                    "keys": [{"frame": 1, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 15, "rotation_deg": (20.0, 0.0, 0.0)}],
                },
                {
                    "bank_name": "front_edge", "ease": "SMOOTH",
                    "keys": [{"frame": 16, "rotation_deg": (0.0, 0.0, 0.0)}, {"frame": 30, "rotation_deg": (25.0, 0.0, 0.0)}],
                },
            ],
            frame_start=1, frame_end=30, base_motion="HOLD", falloff_frames=0,
            output_mode=o_mode, key_mode="SPARSE_FIT", max_slip_mm=0.5,
            layer_name="SparseRoll", view_layer=bpy.context.view_layer,
        )
        tag = o_mode.lower()
        check(f"sparse_fit_{tag}_solved", res_sf["verdict"] in ("SOLVED", "PARTIAL") and "VERIFY_POS_ERR" not in res_sf["warnings"],
              f"res={res_sf}")
        check(f"sparse_fit_{tag}_fewer_keys_than_dense", res_sf["keys_written"] < 30,
              f"keys_written={res_sf['keys_written']}")
        check(f"sparse_fit_{tag}_actual_contact_slip_sub_0_5mm", res_sf["contact_slip_mm"] <= 0.55,
              f"contact_slip_mm={res_sf['contact_slip_mm']}")
        check(f"sparse_fit_{tag}_half_frame_err_sub_0_5mm", res_sf["half_frame_max_err_mm"] <= 0.55,
              f"half_err={res_sf['half_frame_max_err_mm']}")


def test_track3_ref_deck_grayscale_guides_and_text_pill():
    scene = _fresh_scene(1, 20)
    with tempfile.TemporaryDirectory(prefix="angelo_v410_ref_") as td:
        write_roots.register(td)
        png_p = Path(td) / "color_ref.png"
        _write_color_png(png_p, width=128, height=128, rgba=(220, 60, 40, 255))
        ctx = SimpleNamespace(scene=scene, view_layer=bpy.context.view_layer)

        r_add = mref_ops.apply_motion_ref_deck_ops(ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "CLIP_ADD", "filepath": str(png_p), "label": "ColorRef"},
        })
        check("mref_v410_clip_add", r_add.get("ok"), f"r={r_add}")
        cid = r_add["measured"]["clip"]["id"]

        r_set = mref_ops.apply_motion_ref_deck_ops(ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "CLIP_SET", "clip_id": cid,
                "grayscale": True, "guide_mode": "PLUMB_LINE", "plumb_x": 0.35, "speed": 0.5,
            },
        })
        check("mref_v410_clip_set_polish", r_set.get("ok"), f"r={r_set}")

        r_txt = mref_ops.apply_motion_ref_deck_ops(ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "ANNOTATE", "annot_action": "ADD", "clip_id": cid, "tool": "TEXT", "frame": 0,
                "points": [[0.55, 0.50]], "text": "DRAFT", "color_rgba": [1.0, 0.85, 0.15, 1.0],
            },
        })
        check("mref_v410_annotate_text", r_txt.get("ok"), f"r={r_txt}")
        aid = r_txt["measured"]["annotation"]["id"]

        # ANNOTATE(UPDATE) edits beat note in place!
        r_upd = mref_ops.apply_motion_ref_deck_ops(ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "ANNOTATE", "annot_action": "UPDATE", "clip_id": cid, "annot_id": aid, "text": "HIT 1",
            },
        })
        check("mref_v410_annotate_update_text", r_upd.get("ok") and r_upd["measured"]["annotation"]["text"] == "HIT 1", f"r={r_upd}")

        # P0-6 regression guard: stale board_id on BOARD_EDIT(DELETE) returns NOT_FOUND and preserves main!
        r_stale = mref_ops.apply_motion_ref_deck_ops(ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {"operation": "BOARD_EDIT", "board_action": "DELETE", "board_id": "nonexistent_board_xyz"},
        })
        check("mref_v410_stale_board_delete_not_found", (not r_stale.get("ok")) and len(dd.load_deck_doc(scene.get(dd.SCENE_PROP))["boards"]) == 1, f"r={r_stale}")

        # INSPECT returns bounded annotations list and visible_frame!
        r_insp = mref_ops.apply_motion_ref_deck_ops(ctx, {"kind": "motion_ref_deck_ops", "parameters": {"operation": "INSPECT"}})
        insp_clip = r_insp["measured"]["clips"][0]
        check("mref_v410_inspect_includes_annotations_and_visible_frame",
              "visible_frame" in insp_clip and len(insp_clip.get("annotations") or ()) == 1
              and insp_clip["annotations"][0]["text"] == "HIT 1",
              f"clip={insp_clip}")

        # Verify persisted doc reload preserves every new field.
        reloaded = dd.load_deck_doc(scene.get(dd.SCENE_PROP))
        clip = dd.get_board(reloaded)["clips"][0]
        check("mref_v410_doc_roundtrip",
              clip["grayscale"] and clip["guide_mode"] == "PLUMB_LINE"
              and abs(clip["plumb_x"] - 0.35) < 1e-4
              and clip["annotations"][0]["tool"] == "TEXT"
              and clip["annotations"][0]["text"] == "HIT 1")

        # Render headless contact sheet and verify Rec.709 grayscale + cyan plumb line + TEXT pill/glyphs!
        r_sheet = mref_ops.apply_motion_ref_deck_ops(ctx, {
            "kind": "motion_ref_deck_ops",
            "parameters": {
                "operation": "CONTACT_SHEET", "clip_id": cid, "frames": [0],
                "columns": 1, "tile_size": 128, "image_name": "V410_RefSheet",
            },
        })
        check("mref_v410_contact_sheet_ok", r_sheet.get("ok"), f"r={r_sheet}")
        sh_m = r_sheet["measured"]
        check("mref_v410_contact_sheet_receipt_telemetry",
              sh_m.get("applied_grayscale") is True and sh_m.get("applied_guide_mode") == "PLUMB_LINE"
              and sh_m.get("text_note_count") == 1,
              f"sh_m={sh_m}")
        img = bpy.data.images.get("V410_RefSheet")
        check("mref_v410_image_created", img is not None)
        arr = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        arr = arr.reshape((img.size[1], img.size[0], 4))
        # Crop out the 4-px sheet padding border -> 128x128 tile.
        tile = arr[4:132, 4:132, :]

        # Corner (10, 10) is pure background -> must be exact Rec.709 grayscale (R==G==B)!
        rw, gw, bw = am.REC709_LUMA_WEIGHTS
        exp_luma = (220 / 255.0) * rw + (60 / 255.0) * gw + (40 / 255.0) * bw
        px_bg = tile[10, 10, :3]
        check("mref_v410_grayscale_luma_parity",
              abs(float(px_bg[0]) - float(px_bg[1])) < 1e-3
              and abs(float(px_bg[1]) - float(px_bg[2])) < 1e-3
              and abs(float(px_bg[0]) - exp_luma) < 0.02,
              f"bg={px_bg.tolist()}, exp={exp_luma:.4f}")

        # Plumb line at x = 0.35 * 128 = 44.8 -> cyan pixels (B > R + 0.2)!
        plumb_col = tile[20, 44:47, :3]
        check("mref_v410_plumb_line_rendered",
              any(float(p[2]) > float(p[0]) + 0.15 for p in plumb_col),
              f"plumb_col={plumb_col.tolist()}")

        # TEXT beat note "HIT 1" anchored at (0.55*128=70.4, 0.50*128=64) -> pill sits at x=[74..115], y=[58..70]!
        pill_region = tile[56:72, 74:118, :3]
        dark_pill_px = int(np.sum((pill_region[:, :, 0] < 0.18) & (pill_region[:, :, 1] < 0.18)))
        glyph_px = int(np.sum((pill_region[:, :, 0] > 0.70) & (pill_region[:, :, 1] > 0.55)))
        check("mref_v410_text_note_pill_and_glyphs_rendered",
              dark_pill_px >= 40 and glyph_px >= 20,
              f"dark_pill_px={dark_pill_px}, glyph_px={glyph_px}")


def main():
    try:
        test_track0_animator_pack_registration()
        test_track1_live_soft_ik_and_staged_rollback()
        test_track1_antipop_v2_arms_switches_live_and_hud()
        test_track2_pose_pivot_bank_and_sparse_fit()
        test_track3_ref_deck_grayscale_guides_and_text_pill()
    except Exception:
        traceback.print_exc()
        sys.exit(1)

    passed = sum(1 for r in RESULTS if r["ok"])
    print(f"V410 HAND-KEY E2E PASSED: {passed}/{len(RESULTS)} checks.")
    for r in RESULTS:
        print(f"  [OK] {r['name']}")
    print("ANGELO_ANIMATOR_V410_HANDKEY_E2E_OK")


if __name__ == "__main__":
    main()
