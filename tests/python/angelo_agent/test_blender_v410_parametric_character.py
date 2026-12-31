# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E verification for Angelo v4.1.0 Coupled Parametric Character Pipeline."""

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-parametric-character-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "parametric-character.json"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402
from angelo_agent import native_programs, scene_queries, scene_settings, tool_specs, ui  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None

from angelo_agent.studios.parametric_character import anchors as bary_anchors  # noqa: E402
from angelo_agent.studios.parametric_character.spec import (  # noqa: E402
    CHAR_ANCHOR_PROP, CHAR_BASE_KEY, CHAR_RECIPE_PROP,
    COSTUME_TRIM_META_PROP, MULTITIER_SKIRT_META_PROP, SECONDARY_CHAIN_BONE_PREFIX,
)


def _world_verts(obj):
    n_v = len(obj.data.vertices)
    co = np.empty(n_v * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", co)
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    return co.reshape(n_v, 3) @ mw[:3, :3].T + mw[:3, 3]


def _make_simple_humanoid_rig(scene, body_obj, name="HeroRig"):
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    scene.collection.objects.link(arm_obj)
    vl = bpy.context.view_layer
    vl.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        eb = arm_data.edit_bones
        hips = eb.new("Hips")
        hips.head, hips.tail = (0.0, 0.0, 0.88), (0.0, 0.0, 1.02)
        spine = eb.new("Spine")
        spine.head, spine.tail, spine.parent = (0.0, 0.0, 1.02), (0.0, 0.0, 1.28), hips
        head = eb.new("Head")
        head.head, head.tail, head.parent = (0.0, 0.0, 1.44), (0.0, 0.0, 1.64), spine
        for side, sx in (("L", 0.09), ("R", -0.09)):
            th = eb.new(f"Thigh.{side}")
            th.head, th.tail, th.parent = (sx, 0.0, 0.86), (sx, 0.0, 0.48), hips
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    mod = body_obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    return arm_obj


def _make_hair_cap(scene, body_obj, name="HeroHair"):
    bv = _world_verts(body_obj)
    z_max = float(bv[:, 2].max())
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=10, radius=0.12)
    for v in bm.verts:
        v.co.z = z_max - 0.09 + v.co.z * 1.4
        if v.co.z < z_max - 0.12:
            v.co.z -= 0.18
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    mat = bpy.data.materials.new(name + "_Mat")
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.18, 0.36, 0.88, 1.0)
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _run_prog(ops, *, mode="APPLY", write_objs=(), read_objs=(), bind_scene=None):
    win = bpy.context.window_manager.windows[0]
    bpy.context.view_layer.update()
    w_list = [o for o in write_objs if o is not None]
    w_ids = {id(o) for o in w_list}
    r_list = []
    r_ids = set()

    def _add_r(o):
        if o is not None and id(o) not in w_ids and id(o) not in r_ids:
            r_ids.add(id(o))
            r_list.append(o)

    for o in read_objs:
        _add_r(o)
    for o in list(w_list) + list(r_list):
        _add_r(getattr(o, "parent", None))
        for m in getattr(o, "modifiers", ()):
            _add_r(getattr(m, "object", None))

    wset = [{"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)} for o in w_list]
    rset = [{"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)} for o in r_list]
    if bind_scene is not None:
        s_info = scene_settings.read_settings(win) if hasattr(scene_settings, "read_settings") else {
            "handle": scene_settings.scene_handle(win.scene),
            "revision": scene_settings.settings_revision(win.scene),
        }
        entry = {"handle": s_info["handle"], "revision": s_info["revision"]}
        if bind_scene == "write":
            wset.append(entry)
        else:
            rset.append(entry)
    args = {"mode": mode, "operations": ops}
    if wset:
        args["write_set"] = wset
    if rset:
        args["read_set"] = rset
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(win, "angelo_scene_program", canonical)
    job = native_programs.begin(win, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    if staged.get("ready_to_commit"):
        native_programs.commit_job(job.id)
        bpy.ops.ed.undo_push(message="angelo scene program commit")
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def _handle(obj):
    return scene_queries.object_handle(obj)


def run_all():
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    bpy.context.preferences.use_preferences_save = False
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # 1. Build clean-quad anime base + art-traced 2D face curves & star pupils (Track 2).
    res_base = _run_prog([
        {
            "kind": "anime_character_base",
            "target": None,
            "parameters": {"alias": "hero", "name": "IdolHero", "style": "GENSHIN_MEDIUM", "height_m": 1.66},
        },
        {
            "kind": "anime_eye_kit",
            "target": "$hero",
            "parameters": {
                "alias": "eye_kit",
                "name_prefix": "IdolHero_Eyes",
                "face_curve_preset": "IDOL_STAR",
                "pupil_shape": "STAR",
            },
        },
    ])
    assert res_base.get("success") is True, res_base
    body_obj = scene.objects.get("IdolHero")
    eye_obj = scene.objects.get("IdolHero_Eyes")
    assert body_obj is not None and eye_obj is not None
    eye_step = res_base["operation_results"][1]
    assert eye_step["face_curves_built"] >= 5, eye_step
    assert eye_step["pupil_shape"] == "STAR", eye_step
    assert eye_step["pupil_accents"] == 2, eye_step
    assert CHAR_ANCHOR_PROP in eye_obj, "anime_eye_kit with face curves must carry Darboux anchor metadata"

    arm_obj = _make_simple_humanoid_rig(scene, body_obj)
    hair_obj = _make_hair_cap(scene, body_obj)
    body_h = _handle(body_obj)
    arm_h = _handle(arm_obj)
    hair_h = _handle(hair_obj)
    eye_h = _handle(eye_obj)

    # 2. Track 1: char_measure with millimeter cross-section table + cross_section_table_mm fit.
    res_meas = _run_prog([
        {
            "kind": "char_measure",
            "target": body_h,
            "parameters": {"include_cross_sections": True, "cross_section_rings": 28},
        },
    ], read_objs=[body_obj])
    assert res_meas.get("success") is True, res_meas
    xs_rows = res_meas["operation_results"][0]["cross_sections_mm"]
    assert len(xs_rows) >= 16, len(xs_rows)
    scaled_rows = []
    for r in xs_rows:
        nr = dict(r)
        if 0.45 <= r["z_ratio"] <= 0.72:
            nr["width_mm"] = round(r["width_mm"] * 1.12, 2)
            nr["depth_mm"] = round(r["depth_mm"] * 1.08, 2)
        scaled_rows.append(nr)
    res_xs = _run_prog([
        {
            "kind": "char_proportion_sculpt",
            "target": body_h,
            "parameters": {"cross_section_table_mm": scaled_rows, "save_recipe": False},
        },
    ], write_objs=[body_obj])
    assert res_xs.get("success") is True, res_xs
    xs_fit = res_xs["operation_results"][0]["cross_section_fit"]
    assert xs_fit["rows_used"] >= 8, xs_fit
    assert xs_fit["cross_section_rmse_mm"] < 25.0, xs_fit

    # Reset back to clean base for coupled cascade checks.
    res_reset_xs = _run_prog([
        {"kind": "char_proportion_sculpt", "target": body_h, "parameters": {"body_fat": 0.0, "save_recipe": True}},
    ], write_objs=[body_obj])
    assert res_reset_xs.get("success") is True, res_reset_xs
    body_rest_v = _world_verts(body_obj).copy()
    assert body_obj.data.shape_keys is not None and CHAR_BASE_KEY in body_obj.data.shape_keys.key_blocks

    # 3. Track 3: Co-parameterized 4-tier pleated bell skirt + Darboux-anchored costume trims.
    res_skirt = _run_prog([
        {
            "kind": "garment_pattern_create",
            "target": None,
            "parameters": {
                "alias": "idol_skirt",
                "name": "Idol4TierSkirt",
                "body_object": body_h,
                "block": "PLEATED_SKIRT",
                "tier_preset": "IDOL_4_TIER",
                "pleat_count": 12,
                "tier_radial_gap_mm": 8.0,
            },
        },
        {
            "kind": "garment_procedural_shell",
            "target": body_h,
            "parameters": {
                "operation": "COSTUME_TRIM_ADD",
                "trim_kind": "RIBBON_BOW",
                "trim_zone": "CHEST_CENTER",
                "trim_scale": 1.1,
            },
        },
        {
            "kind": "garment_procedural_shell",
            "target": body_h,
            "parameters": {
                "operation": "COSTUME_TRIM_ADD",
                "trim_kind": "EPAULETTE_FRINGE",
                "trim_zone": "SHOULDERS",
                "mirror_x": True,
            },
        },
        {
            "kind": "garment_procedural_shell",
            "target": body_h,
            "parameters": {
                "operation": "COSTUME_TRIM_ADD",
                "trim_kind": "STAR_ORNAMENT",
                "trim_zone": "COLLAR",
            },
        },
    ], write_objs=[body_obj])
    assert res_skirt.get("success") is True, res_skirt
    skirt_obj = scene.objects.get("Idol4TierSkirt")
    assert skirt_obj is not None
    sk_rec = res_skirt["operation_results"][0]
    assert sk_rec["tier_count"] == 4, sk_rec
    assert sk_rec["min_inter_tier_gap_mm"] >= 3.0, sk_rec
    assert sk_rec["quad_ratio"] == 1.0, sk_rec
    assert len(skirt_obj.data.materials) == 4
    assert MULTITIER_SKIRT_META_PROP in skirt_obj
    assert skirt_obj.vertex_groups.get("angelo_pin") is not None
    assert skirt_obj.vertex_groups.get("angelo_spring_hem") is not None

    # Read-only COSTUME_TRIM_INSPECT.
    res_tinsp = _run_prog([
        {"kind": "garment_procedural_shell", "target": body_h, "parameters": {"operation": "COSTUME_TRIM_INSPECT"}},
    ], read_objs=[body_obj])
    assert res_tinsp.get("success") is True, res_tinsp
    tinsp = res_tinsp["operation_results"][0]
    assert tinsp["trim_count"] >= 4, tinsp  # 1 bow + 2 mirrored epaulettes + 1 star
    assert tinsp["max_drift_mm"] < 0.05, tinsp
    trim_objs = [scene.objects[t["object"]] for t in tinsp["trims"]]
    trim_handles = [_handle(o) for o in trim_objs]
    skirt_h = _handle(skirt_obj)

    # 4. Track 1 Live Coupled Cascade (body_fat + skirt_length_scale + hair_length_scale + hair_hue_shift + refit_armature).
    skirt_z_span_before = float(np.ptp(_world_verts(skirt_obj)[:, 2]))
    hair_z_span_before = float(np.ptp(_world_verts(hair_obj)[:, 2]))
    arm_head_before = np.array(arm_obj.data.bones["Thigh.L"].head_local)

    # First verify PREVIEW mode does NOT mutate live scene.
    cascade_write = [body_obj, arm_obj, skirt_obj, hair_obj, eye_obj, *trim_objs]
    res_prev = _run_prog([
        {
            "kind": "char_proportion_sculpt",
            "target": body_h,
            "parameters": {
                "body_fat": 0.65,
                "skirt_length_scale": 1.25,
                "hair_length_scale": 1.30,
                "hair_hue_shift": 0.15,
                "armature": arm_h,
                "cascade_armature": True,
                "cascade_garments": [skirt_h],
                "cascade_trims": [eye_h, *trim_handles],
                "cascade_hair": hair_h,
                "save_recipe": True,
            },
        },
    ], mode="PREVIEW", write_objs=cascade_write)
    assert res_prev.get("success") is True, res_prev
    assert float(np.max(np.linalg.norm(_world_verts(body_obj) - body_rest_v, axis=1)) * 1000.0) < 0.01

    # Now APPLY coupled cascade.
    res_casc = _run_prog([
        {
            "kind": "char_proportion_sculpt",
            "target": body_h,
            "parameters": {
                "body_fat": 0.65,
                "skirt_length_scale": 1.25,
                "hair_length_scale": 1.30,
                "hair_hue_shift": 0.15,
                "armature": arm_h,
                "cascade_armature": True,
                "cascade_garments": [skirt_h],
                "cascade_trims": [eye_h, *trim_handles],
                "cascade_hair": hair_h,
                "save_recipe": True,
            },
        },
    ], write_objs=cascade_write)
    assert res_casc.get("success") is True, res_casc
    casc_info = res_casc["operation_results"][0]["coupled_cascade"]
    assert casc_info["recipe_saved"] is True
    assert CHAR_RECIPE_PROP in body_obj.data or CHAR_RECIPE_PROP in body_obj
    skirt_z_span_after = float(np.ptp(_world_verts(skirt_obj)[:, 2]))
    hair_z_span_after = float(np.ptp(_world_verts(hair_obj)[:, 2]))
    assert skirt_z_span_after > skirt_z_span_before * 1.15, (skirt_z_span_before, skirt_z_span_after)
    assert hair_z_span_after > hair_z_span_before * 1.10, (hair_z_span_before, hair_z_span_after)
    assert casc_info["hair_cascaded"]["hue_shifted"] is True
    assert casc_info["armature_refit"]["bones_refit"] >= 5
    arm_head_after = np.array(arm_obj.data.bones["Thigh.L"].head_local)
    assert float(np.linalg.norm(arm_head_after - arm_head_before)) > 0.001

    # Verify 0.00 mm barycentric drift on EVERY anchored trim AND face curve kit AFTER body deformation!
    max_post_drift = 0.0
    for anchored in (eye_obj, *trim_objs):
        d_mm = bary_anchors.measure_anchor_drift_mm(anchored, body_obj)
        assert d_mm is not None and d_mm < 0.05, (anchored.name, d_mm)
        max_post_drift = max(max_post_drift, float(d_mm))

    # Verify non-compounding reset back to body_fat=0.0 restores base geometry & rig cleanly.
    res_back = _run_prog([
        {
            "kind": "char_proportion_sculpt",
            "target": body_h,
            "parameters": {
                "body_fat": 0.0,
                "skirt_length_scale": 1.0,
                "hair_length_scale": 1.0,
                "armature": arm_h,
                "cascade_armature": True,
                "cascade_garments": [skirt_h],
                "cascade_trims": [eye_h, *trim_handles],
                "cascade_hair": hair_h,
                "save_recipe": True,
            },
        },
    ], write_objs=[body_obj, arm_obj, skirt_obj, hair_obj, eye_obj, *trim_objs])
    assert res_back.get("success") is True, res_back
    reset_err_mm = float(np.max(np.linalg.norm(_world_verts(body_obj) - body_rest_v, axis=1)) * 1000.0)
    assert reset_err_mm < 0.05, f"Compounding drift detected on reset: {reset_err_mm} mm"
    assert float(np.linalg.norm(np.array(arm_obj.data.bones["Thigh.L"].head_local) - arm_head_before) * 1000.0) < 0.05

    # 5. Track 4: One-click radial skirt secondary spring-bone chains + thigh colliders.
    scene_h = scene_settings.scene_handle(scene)
    res_sec = _run_prog([
        {
            "kind": "rig_anim_studio_ops",
            "target": scene_h,
            "parameters": {
                "operation": "SECONDARY_CHAIN_BUILD",
                "target_mesh": skirt_h,
                "armature": arm_h,
                "body_object": body_h,
                "chain_layout": "RADIAL_SKIRT",
                "chain_count": 8,
                "segments_per_chain": 4,
                "spring_preset": "BOUNCY_IDOL",
                "add_colliders": True,
            },
        },
    ], write_objs=[arm_obj, skirt_obj], read_objs=[body_obj], bind_scene="write")
    def _v400_meas(res):
        live = (res.get("live_receipts") or {}).get("v400_live_ops") or ()
        if live and isinstance(live[0], dict) and live[0].get("measured"):
            return live[0]["measured"]
        ops_r = res.get("operation_results") or ()
        return ops_r[0].get("measured") if ops_r else None

    assert res_sec.get("success") is True, res_sec
    sec_meas = _v400_meas(res_sec)
    assert sec_meas is not None, res_sec
    assert sec_meas["chain_count"] == 8, sec_meas
    assert sec_meas["bone_count"] == 32, sec_meas
    assert sec_meas["collider_count"] >= 2, sec_meas
    assert sec_meas["weight_stats"]["max_influences"] <= 4, sec_meas
    assert sec_meas["weight_stats"]["normalized_ok"] is True, sec_meas
    assert sec_meas["vrm_spring_ready"] is True, sec_meas

    # Read-only SECONDARY_CHAIN_INSPECT.
    res_sec_insp = _run_prog([
        {
            "kind": "rig_anim_studio_ops",
            "target": scene_h,
            "parameters": {"operation": "SECONDARY_CHAIN_INSPECT", "armature": arm_h, "target_mesh": skirt_h},
        },
    ], read_objs=[arm_obj, skirt_obj], bind_scene="read")
    assert res_sec_insp.get("success") is True, res_sec_insp
    assert _v400_meas(res_sec_insp)["total_secondary_bones"] == 32

    # Clean SECONDARY_CHAIN_REMOVE preserves core humanoid bones.
    res_sec_rem = _run_prog([
        {
            "kind": "rig_anim_studio_ops",
            "target": scene_h,
            "parameters": {"operation": "SECONDARY_CHAIN_REMOVE", "armature": arm_h, "target_mesh": skirt_h},
        },
    ], write_objs=[arm_obj, skirt_obj], bind_scene="write")
    assert res_sec_rem.get("success") is True, res_sec_rem
    assert _v400_meas(res_sec_rem)["removed_bones"] == 32
    assert "Hips" in arm_obj.data.bones and "Thigh.L" in arm_obj.data.bones
    assert not any(b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX) for b in arm_obj.data.bones)

    # Clean COSTUME_TRIM_REMOVE via staged program.
    res_trem = _run_prog([
        {"kind": "garment_procedural_shell", "target": body_h, "parameters": {"operation": "COSTUME_TRIM_REMOVE"}},
    ], write_objs=[body_obj])
    assert res_trem.get("success") is True, res_trem
    remaining_trims = [o.name for o in scene.objects if COSTUME_TRIM_META_PROP in o]
    assert not remaining_trims, remaining_trims

    # 6. Verify direct undoable Blender operators (angelo.char_coupled_recipe, multitier_skirt, costume_trim, secondary_chains).
    assert bpy.ops.angelo.garment_multitier_skirt("EXEC_DEFAULT", True, body_name=body_obj.name, tier_preset="GOTHIC_3_TIER") == {"FINISHED"}
    assert bpy.ops.angelo.garment_costume_trim("EXEC_DEFAULT", True, target_name=body_obj.name, trim_kind="BRAIDED_CORD", trim_zone="CHEST_CENTER") == {"FINISHED"}
    assert bpy.ops.angelo.char_coupled_recipe("EXEC_DEFAULT", True, body_name=body_obj.name, body_fat=0.35, skirt_length_scale=1.1) == {"FINISHED"}
    assert bpy.ops.angelo.rig_secondary_chains("EXEC_DEFAULT", True, target_name=skirt_obj.name, armature_name=arm_obj.name, body_name=body_obj.name, chain_layout="RADIAL_SKIRT", chain_count=6, segments_per_chain=3) == {"FINISHED"}
    assert sum(1 for b in arm_obj.data.bones if b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)) == 18

    # 7. Dual XHigh adversarial regressions (transformed/scaled head, shared mat, 2x reset, rollback, VRM 1.0, Mixamo/UE5/MMD).
    from parametric_character_e2e_audit import run_audit_regressions
    run_audit_regressions(scene, _run_prog, _handle, _world_verts, body_obj, arm_obj, skirt_obj, hair_obj)

    REPORT.write_text(json.dumps({
        "ok": True,
        "passed": True,
        "face_curves_built": eye_step["face_curves_built"],
        "pupil_shape": eye_step["pupil_shape"],
        "cross_section_rings": len(xs_rows),
        "cross_section_rmse_mm": xs_fit["cross_section_rmse_mm"],
        "skirt_tiers": sk_rec["tier_count"],
        "skirt_min_gap_mm": sk_rec["min_inter_tier_gap_mm"],
        "trims_created": tinsp["trim_count"],
        "post_cascade_max_anchor_drift_mm": round(max_post_drift, 4),
        "reset_non_compounding_error_mm": round(reset_err_mm, 4),
        "secondary_bones_built": sec_meas["bone_count"],
        "secondary_colliders": sec_meas["collider_count"],
    }, indent=2), encoding="utf-8")
    print("ANGELO_PARAMETRIC_CHARACTER_E2E_OK")


if __name__ == "__main__":
    try:
        run_all()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
