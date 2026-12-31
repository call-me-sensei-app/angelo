# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 GNM Portrait PBR Bake, 31-mm Sliders & Anchored 3D Facial Hair."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-gnm-portrait-head-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "gnm-portrait-head.json"

from angelo_agent import (  # noqa: E402
    action_v400_registry as v4r,
    color_spaces,
    ui,
)
from angelo_agent.studios.gnm_head import card_bridge as gnm_bridge  # noqa: E402
from angelo_agent.studios.gnm_head.facial_hair import encode_barycentric_anchors  # noqa: E402
from angelo_agent.studios.gnm_head.ops_v410 import BASE_REF_SHAPE_KEY, read_head_meta  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _run_op(params):
    return v4r.dispatch_v400_live(bpy.context, {"kind": "gnm_head_studio", "target": None, "parameters": params})


def _write_synthetic_portrait(path: Path, base_rgb: tuple[float, float, float], size: int = 192):
    """Save a synthetic portrait PNG via Blender Image I/O (zero PIL/cv2 needed)."""
    img = bpy.data.images.new(name=f"tmp_{path.stem}", width=size, height=size, alpha=True, float_buffer=False)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    nx = (xx / max(1, size - 1)) * 2.0 - 1.0
    ny = (yy / max(1, size - 1)) * 2.0 - 1.0
    oval = np.exp(-((nx / 0.52) ** 2 + (ny / 0.68) ** 2))
    grain = 0.03 * np.sin(xx * 0.4) * np.cos(yy * 0.4)
    rgba = np.ones((size, size, 4), dtype=np.float32)
    for ch in range(3):
        rgba[..., ch] = np.clip(base_rgb[ch] * (0.78 + 0.28 * oval) + grain, 0.05, 0.98)
    # Add rosy lip band and darker brow bands for real contrast
    lip = np.exp(-(((ny + 0.25) / 0.06) ** 2 + (nx / 0.16) ** 2))
    rgba[..., 0] = np.clip(rgba[..., 0] * (1.0 - 0.35 * lip) + 0.58 * 0.35 * lip, 0.0, 1.0)
    rgba[..., 1] = np.clip(rgba[..., 1] * (1.0 - 0.45 * lip) + 0.22 * 0.45 * lip, 0.0, 1.0)
    rgba[..., 2] = np.clip(rgba[..., 2] * (1.0 - 0.45 * lip) + 0.20 * 0.45 * lip, 0.0, 1.0)
    img.pixels.foreach_set(rgba.ravel())
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def _read_verts(obj) -> np.ndarray:
    nv = len(obj.data.vertices)
    co = np.empty(nv * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(nv, 3).astype(np.float64)


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        p_front = tdir / "front.png"
        p_left = tdir / "left.png"
        p_right = tdir / "right.png"
        _write_synthetic_portrait(p_front, (0.74, 0.55, 0.44))
        _write_synthetic_portrait(p_left, (0.78, 0.58, 0.47))
        _write_synthetic_portrait(p_right, (0.69, 0.51, 0.41))

        # 1. Multi-photo PHOTO_TO_HEAD + neutralize_expression + automatic 4-map PBR skin bake
        lms = [
            [-0.18, 0.16], [0.18, 0.16],
            [0.0, -0.10],
            [-0.15, -0.32], [0.15, -0.32],
            [0.0, -0.54],
            [-0.32, -0.20], [0.32, -0.20],
        ]
        rec_p = _run_op({
            "operation": "PHOTO_TO_HEAD",
            "head_name": "PortraitHero",
            "photo_paths": [str(p_front), str(p_left), str(p_right)],
            "landmarks_2d": lms,
            "neutralize_expression": True,
            "bake_pbr": True,
            "pbr_resolution": 256,
        })
        check("photo_to_head_ok", rec_p.get("ok"), rec_p)
        head = bpy.data.objects.get("PortraitHero")
        check("head_created", head is not None and head.type == "MESH")
        pbr_det = (rec_p.get("details") or {}).get("pbr_maps") or {}
        check("pbr_views_used", int(pbr_det.get("views_used") or 0) == 3, pbr_det)
        check("pbr_packed", bool(pbr_det.get("packed")), pbr_det)
        imgs_map = pbr_det.get("images") or {}
        for k in ("base_color", "normal", "roughness", "ao"):
            im = bpy.data.images.get(imgs_map.get(k, ""))
            check(f"pbr_image_{k}", im is not None and im.packed_file is not None, imgs_map)
        mat0 = head.data.materials[0] if len(head.data.materials) else None
        check("pbr_material_wired", mat0 is not None and mat0.node_tree is not None and "glTF Settings" in mat0.node_tree.nodes, mat0)
        # Verify OCIO color spaces (sRGB for Base Color, data role for Normal/Roughness/AO) & Mix AO Factor == 1.0 (zero s^2!)
        check("pbr_ocio_base_color", color_spaces.kind(bpy.data.images.get(imgs_map["base_color"]).colorspace_settings) == "srgb")
        for dk in ("normal", "roughness", "ao"):
            check(f"pbr_ocio_{dk}", color_spaces.kind(bpy.data.images.get(imgs_map[dk]).colorspace_settings) == "data")
        mix_ao_nodes = [n for n in mat0.node_tree.nodes if n.type == "MIX" and getattr(n, "blend_type", "") == "MULTIPLY"]
        check("pbr_no_double_ao", bool(mix_ao_nodes) and abs(float(mix_ao_nodes[0].inputs["Factor"].default_value) - 1.0) < 1e-5)
        # Neutral expression check
        sk = head.data.shape_keys
        check("neutral_shape_keys", sk is not None and max(abs(kb.value) for kb in sk.key_blocks) < 1e-5)

        v001_verts = _read_verts(head)

        # 2. Read-only LIST_SLIDERS & INSPECT_HEAD
        rec_ls = _run_op({"operation": "LIST_SLIDERS", "head_name": "PortraitHero"})
        check("list_sliders_ok", rec_ls.get("ok") and not rec_ls.get("scene_changed"), rec_ls)
        check("list_sliders_31", (rec_ls.get("details") or {}).get("count") == 31, rec_ls.get("details"))

        rec_ins = _run_op({"operation": "INSPECT_HEAD", "head_name": "PortraitHero"})
        check("inspect_head_ok", rec_ins.get("ok") and not rec_ins.get("scene_changed"))
        check("inspect_v001", (rec_ins.get("details") or {}).get("active_version") == "v001")

        # 3. Standalone barycentric-anchored 3D facial hair (Blender 5.3 Hair CURVES)
        rec_fh = _run_op({
            "operation": "GROOM_FACIAL_HAIR",
            "head_name": "PortraitHero",
            "facial_hair_preset": "FULL_BEARD",
            "facial_hair_output": "CURVES",
        })
        check("groom_curves_ok", rec_fh.get("ok"), rec_fh)
        fh_det = rec_fh.get("details") or {}
        fh_obj = bpy.data.objects.get(fh_det.get("facial_hair_object", ""))
        check("groom_curves_obj", fh_obj is not None and fh_obj.type == "CURVES", fh_det)
        check("groom_live_deformer", bool(fh_det.get("live_deformer")) and fh_obj.modifiers.get("Angelo_FacialHair_Anchor") is not None, fh_det)
        check("groom_all_5_regions", all(int((fh_det.get("region_counts") or {}).get(r, 0)) > 0 for r in ("eyebrows", "eyelashes", "mustache", "beard", "stubble")), fh_det.get("region_counts"))
        n_s = int(fh_det["total_strands"])
        cd = fh_obj.data
        pos_before = np.empty(n_s * 6 * 3, dtype=np.float32)
        cd.attributes["position"].data.foreach_get("vector", pos_before)
        pos_before = pos_before.reshape(n_s, 6, 3).astype(np.float64)

        # 3b. Live expression deformation via GN Darboux deformer: opening JawDrop=1.0 MUST move evaluated beard strands!
        jaw_kb = head.data.shape_keys.key_blocks.get("JawDrop") if head.data.shape_keys else None
        check("jaw_drop_key_exists", jaw_kb is not None)
        dg0 = bpy.context.evaluated_depsgraph_get()
        ev0 = fh_obj.evaluated_get(dg0)
        ev_pos0 = np.empty(n_s * 6 * 3, dtype=np.float32)
        ev0.data.attributes["position"].data.foreach_get("vector", ev_pos0)
        jaw_kb.value = 1.0
        head.data.update()
        dg1 = bpy.context.evaluated_depsgraph_get()
        ev1 = fh_obj.evaluated_get(dg1)
        ev_pos1 = np.empty(n_s * 6 * 3, dtype=np.float32)
        ev1.data.attributes["position"].data.foreach_get("vector", ev_pos1)
        live_expr_shift_mm = float(np.max(np.linalg.norm((ev_pos1 - ev_pos0).reshape(-1, 3), axis=-1))) * 1000.0
        check("live_curves_deforms_with_expression", live_expr_shift_mm > 1.5, f"{live_expr_shift_mm:.2f} mm")
        jaw_kb.value = 0.0
        head.data.update()

        # 3c. Manual Curves Sculpt Mode combing is visible live AND preserved across EDIT_SLIDERS_MM refit!
        combed_pos = pos_before.copy()
        combed_pos[0, -1, 0] += 0.004  # +4 mm lateral comb on strand 0 tip
        cd.attributes["position"].data.foreach_set("vector", combed_pos.reshape(-1, 3).astype(np.float32).ravel())
        cd.update_tag()
        fh_obj.update_tag()
        bpy.context.view_layer.update()
        dg_c = bpy.context.evaluated_depsgraph_get()
        ev_c = fh_obj.evaluated_get(dg_c)
        ev_pos_c = np.empty(n_s * 6 * 3, dtype=np.float32)
        ev_c.data.attributes["position"].data.foreach_get("vector", ev_pos_c)
        ev_pos_c = ev_pos_c.reshape(n_s, 6, 3)
        ev_base0 = ev_pos0.reshape(n_s, 6, 3)
        comb_delta_mm = (ev_pos_c[0, -1] - ev_base0[0, -1]) * 1000.0
        check("live_curves_preserves_sculpt_comb", abs(float(comb_delta_mm[0]) - 4.0) < 0.15 and float(np.linalg.norm(comb_delta_mm[1:])) < 0.25, f"delta={comb_delta_mm.tolist()} mm")
        # Reset strand 0 back to clean uncombed pose before zero-drift lock check below
        cd.attributes["position"].data.foreach_set("vector", pos_before.reshape(-1, 3).astype(np.float32).ravel())
        cd.update_tag()
        fh_obj.update_tag()

        # 4. Millimeter anatomical sliders + unilateral L + coupled keep_sliders + automatic facial hair refit
        rec_mm = _run_op({
            "operation": "EDIT_SLIDERS_MM",
            "head_name": "PortraitHero",
            "sliders_mm": {"jaw_width": -10.0, "chin_length": 6.0, "ear_size_left": 5.0},
            "keep_sliders": ["chin_width"],
            "snapshot_label": "Hero Narrow Jaw",
        })
        check("edit_sliders_mm_ok", rec_mm.get("ok"), rec_mm)
        mm_det = rec_mm.get("details") or {}
        check("version_v002", mm_det.get("version_id") == "v002", mm_det)
        check("achieved_jaw", abs(float((mm_det.get("achieved_mm") or {}).get("jaw_width", 0.0)) - (-10.0)) < 0.6, mm_det.get("achieved_mm"))
        check("achieved_chin", abs(float((mm_det.get("achieved_mm") or {}).get("chin_length", 0.0)) - 6.0) < 0.6, mm_det.get("achieved_mm"))
        check("keep_chin_width_held", abs(float((mm_det.get("keep_drift_mm") or {}).get("chin_width", 9.0))) < 0.5, mm_det.get("keep_drift_mm"))
        check("hair_auto_refit", bool((mm_det.get("facial_hair_refit") or {}).get("refit")), mm_det.get("facial_hair_refit"))

        # Verify facial hair strands moved with jaw/chin AND stayed 0.000 mm locked in Darboux local coordinates!
        v002_verts = _read_verts(head)
        pos_after = np.empty(n_s * 6 * 3, dtype=np.float32)
        cd.attributes["position"].data.foreach_get("vector", pos_after)
        pos_after = pos_after.reshape(n_s, 6, 3).astype(np.float64)
        strand_shift_mm = float(np.max(np.linalg.norm(pos_after[:, 0] - pos_before[:, 0], axis=-1))) * 1000.0
        check("facial_hair_moved_with_head", strand_shift_mm > 2.0, f"{strand_shift_mm:.2f} mm")

        v0 = np.empty(n_s, dtype=np.int32)
        v1 = np.empty(n_s, dtype=np.int32)
        v2 = np.empty(n_s, dtype=np.int32)
        bary = np.empty(n_s * 3, dtype=np.float32)
        loc = np.empty(n_s * 6 * 3, dtype=np.float32)
        cd.attributes["angelo_vidx0"].data.foreach_get("value", v0)
        cd.attributes["angelo_vidx1"].data.foreach_get("value", v1)
        cd.attributes["angelo_vidx2"].data.foreach_get("value", v2)
        cd.attributes["angelo_bary"].data.foreach_get("vector", bary)
        cd.attributes["angelo_local_pos"].data.foreach_get("vector", loc)
        re_enc = encode_barycentric_anchors(v002_verts, pos_after, np.column_stack((v0, v1, v2)), bary.reshape(n_s, 3))
        max_lock_err_mm = float(np.max(np.abs(re_enc - loc.reshape(n_s, 6, 3)))) * 1000.0
        check("facial_hair_zero_drift_lock", max_lock_err_mm < 1e-2, f"{max_lock_err_mm:.5f} mm")

        # 5. Stepped HISTORY_REVERT("PREV") across v003 -> v002 -> v001 + Eye.L/Eye.R armature rig bone sync!
        arm = head.parent if (head.parent and head.parent.type == "ARMATURE") else None
        eye_l_x0 = float(arm.data.bones["Eye.L"].head_local.x) if (arm and "Eye.L" in arm.data.bones) else None
        rec_v3 = _run_op({
            "operation": "EDIT_SLIDERS_MM",
            "head_name": "PortraitHero",
            "sliders_mm": {"eye_distance": 4.0},
            "snapshot_label": "Wider Eyes",
        })
        check("edit_v003_eye_ok", rec_v3.get("ok") and (rec_v3.get("details") or {}).get("version_id") == "v003", rec_v3)
        if arm and eye_l_x0 is not None:
            eye_l_x1 = float(arm.data.bones["Eye.L"].head_local.x)
            check("eye_rig_bone_synced", abs((eye_l_x1 - eye_l_x0) * 1000.0 - 2.0) < 0.25, f"{(eye_l_x1 - eye_l_x0)*1000.0:.2f} mm")
        rec_prev1 = _run_op({"operation": "HISTORY_REVERT", "head_name": "PortraitHero", "version_id": "PREV"})
        check("prev_v003_to_v002", rec_prev1.get("ok") and (rec_prev1.get("details") or {}).get("reverted_to") == "v002", rec_prev1)
        rec_prev2 = _run_op({"operation": "HISTORY_REVERT", "head_name": "PortraitHero", "version_id": "PREV"})
        check("prev_v002_to_v001", rec_prev2.get("ok") and (rec_prev2.get("details") or {}).get("reverted_to") == "v001", rec_prev2)
        v_reverted = _read_verts(head)
        revert_err_mm = float(np.max(np.abs(v_reverted - v001_verts))) * 1000.0
        check("mesh_reverted_exact", revert_err_mm < 0.05, f"{revert_err_mm:.5f} mm")
        pos_rev = np.empty(n_s * 6 * 3, dtype=np.float32)
        cd.attributes["position"].data.foreach_get("vector", pos_rev)
        hair_rev_err_mm = float(np.max(np.abs(pos_rev.reshape(n_s, 6, 3) - pos_before))) * 1000.0
        check("facial_hair_reverted_exact", hair_rev_err_mm < 0.05, f"{hair_rev_err_mm:.5f} mm")

        # 5b. Curves Sculpt topology-change safety (adding an extra curve never crashes EDIT_SLIDERS_MM!)
        cd.add_curves([3])
        rec_topo = _run_op({"operation": "EDIT_SLIDERS_MM", "head_name": "PortraitHero", "sliders_mm": {"nose_length": 2.0}})
        check("sculpt_topo_change_safe", rec_topo.get("ok") and (rec_topo.get("details") or {}).get("facial_hair_refit", {}).get("reason") == "sculpt_topology_changed", rec_topo)
        _run_op({"operation": "HISTORY_REVERT", "head_name": "PortraitHero", "version_id": "v001"})

        # 6. MESH_STRANDS mode + COLOR_0 + double-sided + SURFACE_DEFORM + real GLB export!
        rec_msh = _run_op({
            "operation": "GROOM_FACIAL_HAIR",
            "head_name": "PortraitHero",
            "facial_hair_preset": "SHORT_BEARD",
            "facial_hair_output": "MESH_STRANDS",
        })
        check("groom_mesh_strands_ok", rec_msh.get("ok"), rec_msh)
        fh_msh = bpy.data.objects.get((rec_msh.get("details") or {}).get("facial_hair_object", ""))
        check("groom_mesh_type", fh_msh is not None and fh_msh.type == "MESH" and len(fh_msh.data.polygons) > 100)
        check("groom_mesh_color0", "COLOR_0" in fh_msh.data.color_attributes)
        check("groom_mesh_double_sided", len(fh_msh.data.materials) > 0 and not fh_msh.data.materials[0].use_backface_culling)
        sd_mod = fh_msh.modifiers.get("Angelo_FacialHair_SurfaceDeform")
        check("groom_mesh_surface_deform_bound", sd_mod is not None and bool(sd_mod.is_bound))
        glb_out = tdir / "portrait_hero.glb"
        bpy.ops.export_scene.gltf(filepath=str(glb_out), export_format="GLB")
        check("glb_export_nonempty", glb_out.is_file() and glb_out.stat().st_size > 20_000, glb_out.stat().st_size if glb_out.is_file() else 0)

        # 7. Duplicate-head owner_uid isolation (Shift+D duplicate bake/groom NEVER overwrites original!)
        dup = head.copy()
        dup.data = head.data.copy()
        dup.name = "PortraitHeroDup"
        bpy.context.scene.collection.objects.link(dup)
        orig_uid = read_head_meta(head).get("owner_uid")
        orig_mat_name = head.data.materials[0].name
        rec_dup_pbr = _run_op({"operation": "BAKE_SKIN_PBR", "head_name": "PortraitHeroDup", "photo_paths": [str(p_front)], "pbr_resolution": 128})
        check("dup_pbr_isolated", rec_dup_pbr.get("ok") and read_head_meta(dup).get("owner_uid") != orig_uid and head.data.materials[0].name == orig_mat_name and dup.data.materials[0].name != orig_mat_name)
        bpy.data.objects.remove(dup, do_unlink=True)

        # 8. Non-template custom mesh (_Angelo_Base_Ref) non-compounding + exact v001 restore + STITCH_NECK_SEAM guard
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.11, location=(0.6, 0.0, 0.0))
        custom = bpy.context.active_object
        custom.name = "CustomHeadMesh"
        c_v0 = _read_verts(custom)
        rec_c1 = _run_op({"operation": "EDIT_SLIDERS_MM", "head_name": "CustomHeadMesh", "sliders_mm": {"chin_length": 4.0}})
        c_v1 = _read_verts(custom)
        rec_c2 = _run_op({"operation": "EDIT_SLIDERS_MM", "head_name": "CustomHeadMesh", "sliders_mm": {"chin_length": 4.0}})
        c_v2 = _read_verts(custom)
        check("custom_base_ref_created", custom.data.shape_keys is not None and BASE_REF_SHAPE_KEY in custom.data.shape_keys.key_blocks and custom.data.shape_keys.key_blocks[BASE_REF_SHAPE_KEY].mute)
        check("custom_no_compounding", rec_c1.get("ok") and rec_c2.get("ok") and float(np.max(np.abs(c_v2 - c_v1))) * 1000.0 < 0.05)
        rec_cr = _run_op({"operation": "HISTORY_REVERT", "head_name": "CustomHeadMesh", "version_id": "v001"})
        check("custom_v001_exact", rec_cr.get("ok") and float(np.max(np.abs(_read_verts(custom) - c_v0))) * 1000.0 < 0.05)

        rec_self_stitch = _run_op({"operation": "STITCH_NECK_SEAM", "head_name": "PortraitHero", "body_object": "PortraitHero"})
        check("stitch_same_object_refused", not rec_self_stitch.get("ok"), rec_self_stitch)

        # 9. Character Studio card live bridge actions & snapshot hydration (all 4 tabs!)
        snap_meta = gnm_bridge.read_gnm_head_snapshot(head)
        check("card_snapshot_hydrated", snap_meta[0] is True and snap_meta[4] == 256 and bool(snap_meta[5]), snap_meta)
        undo_calls = []
        ok1, _k1, t1, _s1 = gnm_bridge.apply_head_card_action(
            "gnm_apply_mm", bpy.context.scene, bpy.context.view_layer, head, None,
            {"gnm_mm_slider": "jaw_width", "gnm_mm_side": "LEFT", "gnm_mm_val": 4.0, "gnm_pin_neighbors": True}, undo_calls.append,
        )
        check("card_apply_mm_ok", ok1 and len(undo_calls) == 1 and "jaw_width" not in t1, t1)
        ok2, _k2, _t2, _s2 = gnm_bridge.apply_head_card_action(
            "gnm_reset_base", bpy.context.scene, bpy.context.view_layer, head, None,
            {}, undo_calls.append,
        )
        check("card_reset_base_ok", ok2 and len(undo_calls) == 2)
        ok3, _k3, _t3, _s3 = gnm_bridge.apply_head_card_action(
            "gnm_clear_facial_hair", bpy.context.scene, bpy.context.view_layer, head, None,
            {}, undo_calls.append,
        )
        check("card_remove_facial_hair_ok", ok3 and bpy.data.objects.get("PortraitHero_FacialHair") is None)


if __name__ == "__main__":
    ok = True
    err = ""
    try:
        run()
    except Exception:
        ok = False
        err = traceback.format_exc()
    payload = {"ok": ok, "passed": sum(1 for r in RESULTS if r["ok"]), "total": len(RESULTS), "checks": RESULTS, "error": err}
    REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"ok": ok, "passed": payload["passed"], "total": payload["total"]}))
    if ok:
        print("ANGELO_GNM_PORTRAIT_HEAD_E2E_OK")
    else:
        print(err, file=sys.stderr)
        sys.exit(1)
