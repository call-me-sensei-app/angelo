# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Angelo v4.0.0 Full-ROM Clothing Visibility Audit.

Verifies end-to-end in real Blender:
1. Full-ROM pose battery (``FULL`` / ``EXTENDED``) including rest-angle-calibrated ``arms_down``
   (both A-pose and T-pose avatars lower arms cleanly to side without crashing into hips),
   ``arms_back``, and ``leg_split_l`` / ``leg_split_r``.
2. Structured ``per_pose`` breakdown in ``detect_and_fix_clipping`` receipts (``pose_id``,
   ``penetrating_verts``, ``max_depth_mm``, ``regions``, ``applied``) with exact pose restoration.
3. ``run_clothing_rom_check`` multi-camera poke-through detection + annotated diagnostic PNG export.
4. ``run_clothing_rom_check`` zero-penetration ``open_gap`` detection on a wide open kimono sleeve
   AND proof that adding a close-fitting pink under-sleeve eliminates the open-gap findings!
5. Undoable interactive operator ``bpy.ops.angelo.clothing_rom_check`` executing headless cleanly.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v400-cloth-vis-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    cloth_refit_clipping as clip_mod,
    cloth_refit_pose_spec as pose_spec,
    cloth_refit_poses as poses_mod,
    cloth_visibility_audit as vis_mod,
    owned_paths,
    ui,
)
from angelo_agent.cloth_refit_align import infer_body_frame  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from test_blender_cloth_refit import _add_loft_tube, build_rigged_avatar  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "v400-cloth-visibility.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _skin_garment_to_armature(garment, arm, *, only_bones=None):
    """Assign smooth proximity bone weights so synthetic test garments deform cleanly with the rig."""
    vgs = {b.name: garment.vertex_groups.new(name=b.name) for b in arm.data.bones if b.use_deform}
    segs = []
    for b in arm.data.bones:
        if not b.use_deform:
            continue
        if only_bones and b.name not in only_bones:
            continue
        segs.append((b.name, arm.matrix_world @ b.head_local, arm.matrix_world @ b.tail_local))
    mw = garment.matrix_world
    for v in garment.data.vertices:
        p = mw @ v.co
        scored = []
        for bname, h, t in segs:
            ab = t - h
            u = max(0.0, min(1.0, (p - h).dot(ab) / max(ab.length_squared, 1e-8)))
            scored.append(((p - (h + ab * u)).length, bname))
        scored.sort(key=lambda it: it[0])
        top = scored[:2]
        d0 = top[0][0]
        ws = [(bn, 1.0 / (d + 0.005)) for d, bn in top if d <= d0 + 0.06]
        wsum = sum(w for _, w in ws)
        for bn, w in ws:
            vgs[bn].add([v.index], w / wsum, "REPLACE")
    mod = garment.modifiers.new("Armature", "ARMATURE")
    mod.object = arm


def _make_mesh_obj(name, bm):
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _build_torso_shell(name, height=1.60, torso_rx=0.14, torso_ry=0.10, hip_rx=0.16, clearance=0.015, poke_chest=False):
    bm = bmesh.new()
    segs = 24
    z_crotch, z_hip, z_waist, z_chest, z_sh = (
        0.46 * height, 0.52 * height, 0.62 * height, 0.72 * height, 0.80 * height,
    )
    profile = [
        (z_crotch + 0.03 * height, hip_rx * 0.94 + clearance, torso_ry * 1.00 + clearance),
        (z_hip, hip_rx + clearance, torso_ry * 1.06 + clearance),
        (z_waist, torso_rx * 0.82 + clearance, torso_ry * 0.86 + clearance),
        (z_chest, torso_rx * 1.10 + clearance, torso_ry * 1.20 + clearance),
        (z_sh, torso_rx * 1.16 + clearance, torso_ry * 0.98 + clearance),
    ]
    rings = []
    for z, rx, ry in profile:
        ring = []
        for s in range(segs):
            a = 2.0 * math.pi * s / segs
            x, y = rx * math.cos(a), ry * math.sin(a)
            if poke_chest and abs(z - z_chest) < 0.05 * height and y < -0.08 and abs(x) < 0.08:
                y += 0.032  # Indent chest patch inward inside body!
            ring.append((x, y, z))
        rings.append(ring)
    _add_loft_tube(bm, rings, cap_bottom=False, cap_top=False)
    return _make_mesh_obj(name, bm)


def _build_kimono_sleeve(name, height=1.60, torso_rx=0.14, arm_angle_deg=38.0, *, radius=0.095, open_vent=True):
    """Build wide open hanging kimono sleeves (or close-fitting under-sleeves) around both arms."""
    bm = bmesh.new()
    ang = math.radians(arm_angle_deg)
    sh_x = torso_rx * 1.12
    z_sh = 0.80 * height
    arm_len = 0.32 * height
    for sign in (-1.0, 1.0):
        ax, az = sign * math.cos(ang), -math.sin(ang)
        ux, uz = sign * math.sin(ang), math.cos(ang)
        if open_vent:
            # Wide sleeve wrapping top/front/back with a generous open vent on the underside/lower-front!
            n_arc = 14
            # Angle th=0 is +Y (back), th=pi/2 is +up (top of arm), th=pi is -Y (front), th=3pi/2 is -up (underside)
            th_start, th_end = -0.15 * math.pi, 1.18 * math.pi
            grid = []
            for s_i in range(8):
                u = (s_i / 7.0) * (arm_len * 0.88)
                cx, cz = sign * sh_x + u * ax, z_sh + u * az
                rad = radius * (1.0 + 0.25 * (s_i / 7.0))
                row = []
                for k in range(n_arc):
                    th = th_start + (th_end - th_start) * (k / float(n_arc - 1))
                    ca, sa = math.cos(th), math.sin(th)
                    row.append(bm.verts.new(Vector((cx + rad * sa * ux, rad * ca, cz + rad * sa * uz))))
                grid.append(row)
            for i in range(len(grid) - 1):
                for k in range(n_arc - 1):
                    bm.faces.new((grid[i][k], grid[i][k + 1], grid[i + 1][k + 1], grid[i + 1][k]))
        else:
            # Close-fitting full-circumference pink under-sleeve covering shoulder through wrist!
            rings = []
            for s_i in range(9):
                u = (-0.02 * height) + (s_i / 8.0) * (arm_len + 0.03 * height)
                cx, cz = sign * sh_x + u * ax, z_sh + u * az
                rad = radius * (1.0 - 0.15 * (s_i / 8.0))
                rings.append([
                    (cx + rad * math.sin(2.0 * math.pi * k / 16) * ux,
                     rad * math.cos(2.0 * math.pi * k / 16),
                     cz + rad * math.sin(2.0 * math.pi * k / 16) * uz)
                    for k in range(16)
                ])
            _add_loft_tube(bm, rings, cap_bottom=True, cap_top=True)
    return _make_mesh_obj(name, bm)


def run_all():
    _clear_scene()

    # 1. Verify arms_down rest-angle calibration on BOTH A-pose (38 deg) and T-pose (0 deg) rigs!
    for label, ang_deg in (("a_pose", 38.0), ("t_pose", 0.0)):
        body, arm = build_rigged_avatar("Avatar_" + label, height=1.60, arm_angle_deg=ang_deg)
        b_world, *_ = clip_mod.eval_body_rest_world(body)
        frame = infer_body_frame(b_world, poses_mod.armature_bones_world(arm))
        saved = poses_mod.snapshot_pose(arm, bpy.context.scene)
        try:
            bname, _q, _rq = poses_mod.apply_pose_definition_full(
                arm, frame.bone_roles, "arms_down", saved[0], orient=frame.orient,
            )
            bpy.context.view_layer.update()
            pb_l = arm.pose.bones[frame.bone_roles["upper_arm_l"]]
            head_w = arm.matrix_world @ pb_l.head
            tail_w = arm.matrix_world @ pb_l.tail
            # Arm lowered steeply downward (tail below head) yet still strictly outside hip (tail.x > 0.14)!
            check("arms_down_lowers_" + label, tail_w.z < head_w.z - 0.18 and tail_w.x > 0.14,
                  {"head": tuple(round(c, 3) for c in head_w), "tail": tuple(round(c, 3) for c in tail_w)})

            # Verify arms_back extends behind torso (+Y)
            poses_mod.apply_pose_definition_full(arm, frame.bone_roles, "arms_back", saved[0], orient=frame.orient)
            bpy.context.view_layer.update()
            head_b = arm.matrix_world @ pb_l.head
            tail_b = arm.matrix_world @ pb_l.tail
            check("arms_back_behind_" + label, tail_b.y > head_b.y + 0.08,
                  {"head_y": round(head_b.y, 3), "tail_y": round(tail_b.y, 3)})

            # Verify leg_split_l abducts left thigh outward (+X)
            poses_mod.apply_pose_definition_full(arm, frame.bone_roles, "leg_split_l", saved[0], orient=frame.orient)
            bpy.context.view_layer.update()
            pb_th = arm.pose.bones[frame.bone_roles["thigh_l"]]
            th_h = arm.matrix_world @ pb_th.head
            th_t = arm.matrix_world @ pb_th.tail
            check("leg_split_l_abducts_" + label, th_t.x > th_h.x + 0.15,
                  {"head_x": round(th_h.x, 3), "tail_x": round(th_t.x, 3)})
        finally:
            poses_mod.restore_pose(arm, bpy.context.scene, saved, restore_frame=False)
            bpy.context.view_layer.update()

    # 2. FULL pose battery + structured per_pose receipt in detect_and_fix_clipping
    _clear_scene()
    body, arm = build_rigged_avatar("HeroBody", height=1.60, arm_angle_deg=38.0)
    poke_shirt = _build_torso_shell("PokeShirt", height=1.60, clearance=0.015, poke_chest=True)
    _skin_garment_to_armature(poke_shirt, arm)
    bpy.context.view_layer.update()

    rest_quats_before = {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones}
    clip_rec = clip_mod.detect_and_fix_clipping(
        bpy.context.scene, bpy.context.view_layer, body, poke_shirt, arm,
        pose_profile="FULL", scan_only=True,
    )
    for pid in pose_spec.POSE_PROFILES["FULL"]:
        check("clipping_full_has_" + pid, pid in clip_rec["poses_evaluated"], clip_rec["poses_evaluated"])
    check("clipping_unverified_empty", len(clip_rec["unverified_poses"]) == 0, clip_rec["unverified_poses"])
    per_pose = clip_rec.get("per_pose", [])
    check("clipping_per_pose_len", len(per_pose) == len(clip_rec["poses_evaluated"]), len(per_pose))
    for row in per_pose:
        check("per_pose_keys_" + row["pose_id"],
              {"pose_id", "penetrating_verts", "max_depth_mm", "regions", "applied"} <= set(row.keys()), row)
        check("per_pose_applied_" + row["pose_id"], row["applied"] is True, row)
    rest_row = next(r for r in per_pose if r["pose_id"] == "rest")
    check("per_pose_rest_detects_chest_poke",
          rest_row["penetrating_verts"] > 0 and rest_row["max_depth_mm"] > 5.0 and "chest" in rest_row["regions"],
          rest_row)
    rest_quats_after = {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones}
    check("clipping_restores_exact_pose", rest_quats_before == rest_quats_after)

    # 3. Multi-camera visibility audit: Poke-through + diagnostic PNG export (under path guard)
    png_dir = OUT / "diag_pngs"
    png_dir.mkdir(parents=True, exist_ok=True)
    with owned_paths.vouched_during([str(png_dir)], folder=True):
        poke_report = vis_mod.run_clothing_rom_check(
            [poke_shirt], body, arm,
            pose_profile="PRE_SIM_SCREEN", cameras=8, output_dir=str(png_dir), resolution=160,
        )
    check("rom_poke_verified", poke_report["verified"] is True and poke_report["poses_skipped"] == [],
          {"verified": poke_report["verified"], "skipped": poke_report["poses_skipped"]})
    check("rom_poke_applied_matches_requested",
          poke_report["poses_applied"] == poke_report["poses_requested"],
          {"applied": poke_report["poses_applied"], "requested": poke_report["poses_requested"]})
    check("rom_poke_not_clean", poke_report["clean"] is False, poke_report["summary"][:5])
    check("rom_poke_found", poke_report["poke_through_count"] > 0 and poke_report["max_depth_mm"] > 5.0,
          {"poke_count": poke_report["poke_through_count"], "max_depth_mm": poke_report["max_depth_mm"]})
    poke_imgs = [f["image_path"] for f in poke_report["findings"] if f["kind"] == "poke_through" and f["image_path"]]
    check("rom_poke_png_written", bool(poke_imgs) and Path(poke_imgs[0]).is_file(), poke_imgs[:2])

    # 3b. P2-8: Symlink and unsaved '//' diagnostic folders MUST be refused
    sym_dir = OUT / "sym_diag_pngs"
    if sym_dir.is_symlink() or sym_dir.exists():
        sym_dir.unlink()
    try:
        sym_dir.symlink_to(png_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        sym_dir = None
    if sym_dir is not None:
        sym_refused = False
        try:
            vis_mod.run_clothing_rom_check(
                [poke_shirt], body, arm,
                pose_profile="PRE_SIM_SCREEN", cameras=4, output_dir=str(sym_dir), resolution=96,
            )
        except RefusalError:
            sym_refused = True
        finally:
            sym_dir.unlink(missing_ok=True)
        check("rom_refuses_symlink_output_dir", sym_refused)
    unsaved_rel_refused = False
    try:
        vis_mod.run_clothing_rom_check(
            [poke_shirt], body, arm,
            pose_profile="PRE_SIM_SCREEN", cameras=4, output_dir="//rel_diag_pngs", resolution=96,
        )
    except RefusalError:
        unsaved_rel_refused = True
    check("rom_refuses_unsaved_blend_relative_output_dir", unsaved_rel_refused)

    # 4. Open-gap kimono sleeve detection (ZERO penetration) + Pink Under-Sleeve Elimination!
    clean_torso = _build_torso_shell("KimonoTorso", height=1.60, clearance=0.022, poke_chest=False)
    _skin_garment_to_armature(clean_torso, arm)
    kimono_sleeves = _build_kimono_sleeve("KimonoSleeves", height=1.60, arm_angle_deg=38.0, radius=0.095, open_vent=True)
    _skin_garment_to_armature(kimono_sleeves, arm, only_bones={"upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R"})
    pink_undersleeves = _build_kimono_sleeve("PinkUnderSleeves", height=1.60, arm_angle_deg=38.0, radius=0.052, open_vent=False)
    _skin_garment_to_armature(pink_undersleeves, arm, only_bones={"upper_arm.L", "forearm.L", "upper_arm.R", "forearm.R"})
    bpy.context.view_layer.update()

    # Run with ONLY kimono (wide open sleeves) -> must detect open_gap on arms/underarm!
    kimono_only = vis_mod.run_clothing_rom_check(
        [clean_torso, kimono_sleeves], body, arm,
        pose_profile="PRE_SIM_SCREEN", cameras=10, resolution=160,
    )
    arm_gaps_before = [
        f for f in kimono_only["findings"]
        if f["kind"] == "open_gap" and any(tok in f["region"] for tok in ("arm", "underarm"))
    ]
    check("kimono_detects_arm_open_gap", len(arm_gaps_before) > 0, kimono_only["summary"][:8])

    # Add close-fitting pink under-sleeves and evaluate ALL garments together -> arm open gaps eliminated!
    with_undersleeve = vis_mod.run_clothing_rom_check(
        [clean_torso, kimono_sleeves, pink_undersleeves], body, arm,
        pose_profile="PRE_SIM_SCREEN", cameras=10, resolution=160,
    )
    arm_gaps_after = [
        f for f in with_undersleeve["findings"]
        if f["kind"] == "open_gap" and any(tok in f["region"] for tok in ("arm", "underarm"))
    ]
    check("undersleeve_eliminates_arm_open_gaps", len(arm_gaps_after) == 0,
          {"before": len(arm_gaps_before), "after": len(arm_gaps_after), "remaining": arm_gaps_after[:5]})

    # 5. Interactive Undoable operator bpy.ops.angelo.clothing_rom_check on FULL battery!
    op_res = bpy.ops.angelo.clothing_rom_check(
        "EXEC_DEFAULT",
        garment_names=json.dumps([clean_torso.name, kimono_sleeves.name, pink_undersleeves.name]),
        body_name=body.name,
        armature_name=arm.name,
        pose_profile="FULL",
        cameras=8,
        resolution=128,
    )
    check("op_clothing_rom_check_finished", op_res == {"FINISHED"}, str(op_res))
    op_rec = vis_mod.last_rom_check_receipt()
    check("op_evaluated_all_full_poses",
          set(pose_spec.POSE_PROFILES["FULL"]).issubset(set(op_rec.get("poses_evaluated", ()))),
          op_rec.get("poses_evaluated"))
    check("op_restored_rest_pose",
          {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones} == rest_quats_before)
    check("op_verified_full_rig", op_rec.get("verified") is True and op_rec.get("poses_skipped") == [],
          {"verified": op_rec.get("verified"), "skipped": op_rec.get("poses_skipped")})

    # 6. P2-6: Unverified / incomplete rigs MUST NEVER report clean=True!
    # 6a. Unrigged body (no armature)
    _clear_scene()
    body_na, arm_na = build_rigged_avatar("NoArmBody", height=1.60, arm_angle_deg=38.0)
    for mod in list(body_na.modifiers):
        if mod.type == "ARMATURE":
            body_na.modifiers.remove(mod)
    bpy.data.objects.remove(arm_na, do_unlink=True)
    clean_na = _build_torso_shell("CleanNoArmShirt", height=1.60, clearance=0.022, poke_chest=False)
    bpy.context.view_layer.update()
    res_na = vis_mod.run_clothing_rom_check(
        [clean_na], body_na, None,
        pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=128,
    )
    check("no_armature_not_verified", res_na["verified"] is False, res_na["poses_skipped"])
    check("no_armature_not_clean", res_na["clean"] is False,
          {"clean": res_na["clean"], "verified": res_na["verified"], "findings": res_na["total_findings"]})
    check("no_armature_lists_all_skipped",
          res_na["poses_applied"] == []
          and len(res_na["poses_skipped"]) == len(res_na["poses_requested"])
          and all(s["reason"] == "no_armature" for s in res_na["poses_skipped"]),
          res_na["poses_skipped"])

    # 6b. Rig missing arm bones -> verified=False, clean=False, skips arm poses with reason="missing_bones"
    _clear_scene()
    body_pa, arm_pa = build_rigged_avatar("PartialArmBody", height=1.60, arm_angle_deg=38.0)
    clean_pa = _build_torso_shell("CleanPartialShirt", height=1.60, clearance=0.022, poke_chest=False)
    _skin_garment_to_armature(clean_pa, arm_pa)
    bpy.context.view_layer.objects.active = arm_pa
    bpy.ops.object.mode_set(mode="EDIT")
    for bname in ("clavicle.L", "clavicle.R", "upper_arm.L", "upper_arm.R", "forearm.L", "forearm.R"):
        eb = arm_pa.data.edit_bones.get(bname)
        if eb is not None:
            arm_pa.data.edit_bones.remove(eb)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    res_pa = vis_mod.run_clothing_rom_check(
        [clean_pa], body_pa, arm_pa,
        pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=128,
    )
    skipped_pa = {s["pose"]: s["reason"] for s in res_pa["poses_skipped"]}
    check("missing_arms_not_verified", res_pa["verified"] is False, res_pa["poses_skipped"])
    check("missing_arms_not_clean", res_pa["clean"] is False,
          {"clean": res_pa["clean"], "verified": res_pa["verified"], "skipped": res_pa["poses_skipped"]})
    check("missing_arms_skipped_reasons",
          skipped_pa.get("arms_raised") == "missing_bones"
          and skipped_pa.get("cross_body_reach") == "missing_bones",
          res_pa["poses_skipped"])
    check("missing_arms_applied_seated", "seated_chair" in res_pa["poses_applied"], res_pa["poses_applied"])

    # 6c. Locked rig (LIMIT_ROTATION pins chest + upper_arm + clavicle at 0) -> pose_not_applied, verified=False, clean=False
    _clear_scene()
    body_lk, arm_lk = build_rigged_avatar("LockedBody", height=1.60, arm_angle_deg=38.0)
    clean_lk = _build_torso_shell("CleanLockedShirt", height=1.60, clearance=0.022, poke_chest=False)
    _skin_garment_to_armature(clean_lk, arm_lk)
    for bname in ("chest", "clavicle.L", "clavicle.R", "upper_arm.L", "upper_arm.R"):
        pb = arm_lk.pose.bones[bname]
        con = pb.constraints.new("LIMIT_ROTATION")
        con.use_limit_x = con.use_limit_y = con.use_limit_z = True
        con.min_x = con.max_x = con.min_y = con.max_y = con.min_z = con.max_z = 0.0
        con.owner_space = "LOCAL"
    bpy.context.view_layer.update()
    res_lk = vis_mod.run_clothing_rom_check(
        [clean_lk], body_lk, arm_lk,
        pose_profile="PRE_SIM_SCREEN", cameras=4, resolution=128,
    )
    skipped_lk = {s["pose"]: s["reason"] for s in res_lk["poses_skipped"]}
    check("locked_rig_not_verified", res_lk["verified"] is False, res_lk["poses_skipped"])
    check("locked_rig_not_clean", res_lk["clean"] is False, res_lk["poses_skipped"])
    check("locked_rig_pose_not_applied",
          skipped_lk.get("arms_raised") == "pose_not_applied"
          and skipped_lk.get("cross_body_reach") == "pose_not_applied",
          res_lk["poses_skipped"])

    state["success"] = True


def main():
    try:
        run_all()
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        raise
    REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print("ANGELO_V400_CLOTH_VISIBILITY_TEST_OK")


if __name__ == "__main__":
    main()
