# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless ``Angelo -b`` (Blender 5.3.1) E2E verification for Angelo v4.0.0 VFX Shot Studio & Workspace Focus.

Verifies real Blender 5.3.1 OCIO/ACES 1.3 & 2.0 + Log IDTs, staged ``angelo_scene_program`` APPLY + mixed mutate/read,
zero orphan VFX compositor nodes, real Cycles Shadow Catcher Pro zero-brightening pixel output, real Cycles 2.5D
projection baking, LookDev turntable zero-jump parenting, HTML dailies, honest MP4 refusal, and unsaved-scene safety.

Run with:
    Angelo -b --factory-startup --python-exit-code 1 --python test_blender_v400_vfx_shot_e2e.py
"""

from __future__ import annotations

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: isolate from user profile/credentials.

import json
import math
from pathlib import Path
import tempfile

import bpy
import numpy as np

_ADDONS_CORE = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))
for _k in [k for k in sys.modules if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_k]

from angelo_agent import (  # noqa: E402
    light_mixer_ui,
    native_programs,
    scene_queries,
    scene_settings,
    takes_ui,
    tool_specs,
    v30_pipeline_ui,
    workspace_focus as wf,
)
from angelo_agent.studios._shared.image_io import read_bpy_image_rgba  # noqa: E402
from angelo_agent.studios.vfx_shot import ops as vfx_ops  # noqa: E402
from angelo_agent.studios.vfx_shot.color_math import MACBETH_24_LINEAR_SRGB  # noqa: E402
from angelo_agent.studios.vfx_shot.projection_dailies import write_png_rgb_u8  # noqa: E402


def _call(op_name, params=None):
    p = {"operation": op_name}
    if params:
        p.update(params)
    return vfx_ops.apply_vfx_shot_ops(bpy.context, {"kind": "vfx_shot_ops", "target": None, "parameters": p})


def _setup_vfx_scene(work_dir: Path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.frame_start = 1001
    scene.frame_end = 1024

    blend_path = work_dir / "vfx_shot_e2e.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))

    cam_data = bpy.data.cameras.new("ShotCam")
    cam_data.lens = 35.0
    cam_data.sensor_width = 36.0
    cam = bpy.data.objects.new("ShotCam", cam_data)
    cam.location = (0.0, -5.0, 1.6)
    cam.rotation_euler = (math.radians(85.0), 0.0, 0.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    g_mesh = bpy.data.meshes.new("GroundMesh")
    g_mesh.from_pydata([(-4, -4, 0), (4, -4, 0), (4, 4, 0), (-4, 4, 0)], [], [(0, 1, 2, 3)])
    g_mesh.update()
    ground = bpy.data.objects.new("GroundPlane", g_mesh)
    scene.collection.objects.link(ground)

    c_mesh = bpy.data.meshes.new("HeroMesh")
    c_mesh.from_pydata(
        [(-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0),
         (-0.5, -0.5, 1), (0.5, -0.5, 1), (0.5, 0.5, 1), (-0.5, 0.5, 1)],
        [],
        [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
    )
    c_mesh.update()
    hero = bpy.data.objects.new("HeroProp", c_mesh)
    hero.location = (1.25, 0.75, 0.0)
    scene.collection.objects.link(hero)

    light_data = bpy.data.lights.new("KeyLight", type="SUN")
    light_data.energy = 4.0
    light = bpy.data.objects.new("KeyLight", light_data)
    light.location = (2.0, -2.0, 3.0)
    light.rotation_euler = (math.radians(35.0), math.radians(15.0), math.radians(25.0))
    scene.collection.objects.link(light)

    world = bpy.data.worlds.new("ShotWorld")
    scene.world = world
    nt = world.node_tree
    nt.nodes.clear()
    bg = nt.nodes.new("ShaderNodeBackground")
    out = nt.nodes.new("ShaderNodeOutputWorld")
    env_node = nt.nodes.new("ShaderNodeTexEnvironment")
    hdri_img = bpy.data.images.new("TestHDRI", width=64, height=32, alpha=True, float_buffer=True)
    arr = np.full((32, 64, 4), [0.25, 0.30, 0.35, 1.0], dtype=np.float32)
    arr[22:26, 16:20, :3] = 180.0
    hdri_img.pixels.foreach_set(arr.ravel())
    env_node.image = hdri_img
    nt.links.new(env_node.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    plate_path = work_dir / "plate_SH010.png"
    rng = np.random.default_rng(7)
    plate_u8 = np.clip(128 + rng.normal(0.0, 5.0, size=(72, 128, 3)), 0, 255).astype(np.uint8)
    write_png_rgb_u8(plate_path, plate_u8)

    lut_path = work_dir / "show_look.cube"
    rows = "\n".join(f"{r * 0.8} {g * 0.9} {b * 1.0}" for b in (0, 1) for g in (0, 1) for r in (0, 1))
    lut_path.write_text(f'TITLE "ShowLook"\nLUT_3D_SIZE 2\n{rows}\n', encoding="utf-8")

    plate_frames = []
    for idx in range(5):
        fp = work_dir / f"clean_src_{idx:02d}.png"
        fr = np.full((36, 64, 3), 80, dtype=np.uint8)
        fr[8:16, idx * 10 : idx * 10 + 10, :] = 240
        write_png_rgb_u8(fp, fr)
        plate_frames.append(str(fp))

    mat = bpy.data.materials.new("HeroMat")
    mnt = mat.node_tree
    bsdf = next(n for n in mnt.nodes if n.type == "BSDF_PRINCIPLED")
    tex_node = mnt.nodes.new("ShaderNodeTexImage")
    r_img = bpy.data.images.new("hero_roughness_map.png", width=8, height=8, alpha=True)
    tex_node.image = r_img
    mnt.links.new(tex_node.outputs["Color"], bsdf.inputs["Roughness"])
    # Also attach a color map whose Alpha socket drives Alpha (foliage/decal pattern — MUST stay color!)
    fol_node = mnt.nodes.new("ShaderNodeTexImage")
    fol_img = bpy.data.images.new("platform.png", width=8, height=8, alpha=True)
    fol_node.image = fol_img
    mnt.links.new(fol_node.outputs["Color"], bsdf.inputs["Base Color"])
    mnt.links.new(fol_node.outputs["Alpha"], bsdf.inputs["Alpha"])
    hero.data.materials.append(mat)

    return scene, cam, ground, hero, plate_path, lut_path, plate_frames


def _run_staged_program(ops_list, *, mode="APPLY"):
    """Run a real staged ``angelo_scene_program`` through ``validate_call -> precondition -> begin -> poll -> commit_job``."""
    window = bpy.context.window
    bpy.context.view_layer.update()
    scene_queries.invalidate()
    sh = scene_settings.scene_handle(window.scene)
    srev = scene_settings.settings_revision(window.scene)
    resolved_ops = []
    for op in ops_list:
        entry = dict(op)
        if entry.get("target") == "$SCENE":
            entry["target"] = sh
        resolved_ops.append(entry)
    args = {
        "mode": mode,
        "read_set": [],
        "write_set": [{"handle": sh, "revision": srev}],
        "operations": resolved_ops,
    }
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(window, "angelo_scene_program", canonical)
    job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    if staged.get("ready_to_commit"):
        native_programs.commit_job(job.id)
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def _verify_live_cycles_shadow_catcher_pro(work_dir: Path):
    """Render a real 64x64 Cycles frame and prove Shadow Catcher Pro produces ZERO background brightening."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.render.resolution_x = 64
    scene.render.resolution_y = 64
    scene.render.resolution_percentage = 100
    bpy.ops.wm.save_as_mainfile(filepath=str(work_dir / "sc_pixel_test.blend"))

    # Flat camera looking straight down at ground plane + small occluder cube in center.
    cam_d = bpy.data.cameras.new("TopCam")
    cam_d.type = "ORTHO"
    cam_d.ortho_scale = 6.0
    cam = bpy.data.objects.new("TopCam", cam_d)
    cam.location = (0.0, 0.0, 5.0)
    cam.rotation_euler = (0.0, 0.0, 0.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    g_mesh = bpy.data.meshes.new("SCGround")
    g_mesh.from_pydata([(-5, -5, 0), (5, -5, 0), (5, 5, 0), (-5, 5, 0)], [], [(0, 1, 2, 3)])
    g_mesh.update()
    ground = bpy.data.objects.new("SCGround", g_mesh)
    scene.collection.objects.link(ground)

    # Small cube hovering off-center casting a crisp shadow onto the ground at (-1, 0, 0).
    c_mesh = bpy.data.meshes.new("Caster")
    c_mesh.from_pydata(
        [(-0.3, -0.3, 1.0), (0.3, -0.3, 1.0), (0.3, 0.3, 1.0), (-0.3, 0.3, 1.0),
         (-0.3, -0.3, 1.6), (0.3, -0.3, 1.6), (0.3, 0.3, 1.6), (-0.3, 0.3, 1.6)],
        [],
        [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
    )
    c_mesh.update()
    caster = bpy.data.objects.new("Caster", c_mesh)
    caster.location = (0.8, 0.0, 0.0)
    scene.collection.objects.link(caster)

    sun_d = bpy.data.lights.new("HardSun", type="SUN")
    sun_d.energy = 8.0
    sun_d.angle = math.radians(0.5)
    sun = bpy.data.objects.new("HardSun", sun_d)
    sun.rotation_euler = (0.0, math.radians(40.0), 0.0)
    scene.collection.objects.link(sun)

    # Uniform linear 0.40 EXR plate!
    from angelo_agent.studios.vfx_shot.lens_stmap_math import write_float32_exr
    plate_arr = np.full((64, 64, 4), [0.40, 0.40, 0.40, 1.0], dtype=np.float32)
    plate_exr = work_dir / "flat_plate_040.exr"
    write_float32_exr(plate_exr, plate_arr)

    r_in = _call("INGEST_PLATE", {"plate_path": str(plate_exr), "log_profile": "LINEAR_EXR"})
    assert r_in["ok"], r_in
    r_sc = _call("SETUP_SHADOW_CATCHER_PRO", {
        "shadow_catchers": ["SCGround"],
        "shadow_density": 1.0,
        "shadow_tint": [0.9, 0.95, 1.0],
        "ao_strength": 0.0,
        "gi_bounce_gain": 0.0,
    })
    assert r_sc["ok"], r_sc
    assert r_sc["measured"]["compositor"]["orphan_vfx_nodes"] == [], r_sc

    out_exr = work_dir / "sc_rendered.exr"
    scene.render.filepath = str(out_exr)
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_depth = "32"
    bpy.ops.render.render(write_still=True)

    rendered_img = bpy.data.images.load(str(out_exr))
    rgba = read_bpy_image_rgba(rendered_img, max_dim=1024, top_down=False)
    # Corner (far from caster & its shadow) must match plate (0.40) with ZERO brightening!
    corner_mean = float(np.mean(rgba[:8, :8, :3]))
    assert abs(corner_mean - 0.40) < 0.03, f"Shadow Catcher Pro brightened/shifted corner background: {corner_mean:.4f} vs 0.40"
    # Shadowed area (cast by hovering caster) must be noticeably darker than 0.40!
    min_ground_luma = float(np.min(rgba[16:48, 8:40, :3].mean(axis=2)))
    assert min_ground_luma < 0.30, f"Expected cast shadow < 0.30 on shadow catcher ground, got min={min_ground_luma:.4f}"


def run_all():
    with tempfile.TemporaryDirectory(prefix="angelo-vfx-e2e-") as tmp:
        work_dir = Path(tmp)
        scene, cam, ground, hero, plate_path, lut_path, plate_frames = _setup_vfx_scene(work_dir)
        out_dir = str(work_dir / "vfx_out")

        # 0. Staged angelo_scene_program APPLY + Mixed [SET_OVERSCAN, INSPECT] verification!
        st_ro = _run_staged_program([{"kind": "vfx_shot_ops", "target": "$SCENE", "parameters": {"operation": "AUDIT_COLOR"}}])
        assert st_ro.get("success"), f"Staged read-only AUDIT_COLOR failed: {st_ro}"
        st_mix = _run_staged_program([
            {"kind": "vfx_shot_ops", "target": "$SCENE", "parameters": {"operation": "SET_OVERSCAN", "overscan_percent": 12.0}},
            {"kind": "vfx_shot_ops", "target": "$SCENE", "parameters": {"operation": "INSPECT"}},
        ])
        assert st_mix.get("success"), f"Staged mixed [SET_OVERSCAN, INSPECT] failed: {st_mix}"
        assert scene.render.resolution_x > 1280, "Staged SET_OVERSCAN did not commit to live scene!"
        # Verify INSPECT ran AFTER SET_OVERSCAN committed and observed the live overscanned resolution!
        live_ops = (st_mix.get("live_receipts") or {}).get("v400_live_ops") or ()
        insp_after = next((r for r in live_ops if r.get("operation") == "INSPECT"), None)
        assert insp_after is not None and insp_after["measured"]["resolution"][0] > 1280, st_mix
        # Restore overscan cleanly via staged CLEAR_OVERSCAN.
        st_clr = _run_staged_program([{"kind": "vfx_shot_ops", "target": "$SCENE", "parameters": {"operation": "CLEAR_OVERSCAN"}}])
        assert st_clr.get("success") and scene.render.resolution_x == 1280, st_clr

        # 1. HELP & INSPECT
        r_help = _call("HELP")
        assert r_help["ok"] and len(r_help["measured"]["operations"]) == 31, r_help
        assert "INGEST_PLATE" in r_help["measured"]["param_guide"], r_help
        r_insp = _call("INSPECT")
        assert r_insp["ok"] and r_insp["measured"]["camera"] == "ShotCam", r_insp

        # 2. Pillar 1: AUDIT_COLOR (platform.png stays color!) -> FIX_COLOR (default fix_exr_output=False!) -> OCIO exact -> INGEST_PLATE + LUT -> CALIBRATE_MACBETH
        r_audit = _call("AUDIT_COLOR")
        flagged_imgs = {i.get("image") for i in r_audit["measured"]["issues"] if i["kind"] == "DATA_TEXTURE_NOT_RAW"}
        assert "hero_roughness_map.png" in flagged_imgs, flagged_imgs
        assert "platform.png" not in flagged_imgs, f"False positive on foliage/platform color texture: {flagged_imgs}"

        r_fix_data = _call("FIX_COLOR")  # default fix_exr_output=False!
        assert r_fix_data["ok"] and not r_fix_data["measured"]["exr_updated"], r_fix_data
        assert r_fix_data["measured"]["remaining_data_issues"] == 0, r_fix_data

        r_fix_exr = _call("FIX_COLOR", {"fix_exr_output": True})
        assert r_fix_exr["ok"] and r_fix_exr["measured"]["exr_updated"] and r_fix_exr["measured"]["remaining_issues"] == 0, r_fix_exr

        # Verify exact Blender 5.3 OCIO ACES 1.3 & ACES 2.0 + AGX matches!
        for prof in ("ACES_2_0", "ACES_1_3", "AGX"):
            r_ocio = _call("SET_OCIO_PROFILE", {"ocio_profile": prof})
            assert r_ocio["ok"] and r_ocio["measured"]["exact_match"], (prof, r_ocio)

        # Verify exact Log IDT matches on plate ingest + genuine .cube LUT evaluation + real Blender 5.3 CDL sockets!
        for log_prof in ("ARRI_LOGC4", "SONY_SLOG3", "RED_LOG3G10", "CANON_LOG2", "APPLE_LOG"):
            r_plate = _call("INGEST_PLATE", {
                "plate_path": str(plate_path),
                "log_profile": log_prof,
                "lut_path": str(lut_path),
                "cdl_slope": [1.05, 1.0, 0.96],
            })
            assert r_plate["ok"] and r_plate["measured"]["exact_colorspace_match"], (log_prof, r_plate)
            assert r_plate["measured"]["lut_image_name"] in bpy.data.images, r_plate

        # Verify Blender 5.3 CompositorNodeColorBalance socket values (NOT legacy dead attributes!).
        cdl_n = scene.compositing_node_group.nodes.get("Angelo_VFX_Show_CDL")
        assert cdl_n is not None
        type_s = vfx_ops._find_input_by_id(cdl_n, "Type")
        assert type_s is not None and "ASC-CDL" in str(type_s.default_value), type_s.default_value
        slope_s = vfx_ops._find_input_by_id(cdl_n, "Color Slope")
        assert slope_s is not None and abs(float(slope_s.default_value[0]) - 1.05) < 1e-4, list(slope_s.default_value)

        obs = [[c[0] * 0.9, c[1] * 1.05, c[2] * 0.95] for c in MACBETH_24_LINEAR_SRGB]
        r_mac = _call("CALIBRATE_MACBETH", {"macbeth_samples": obs})
        assert r_mac["ok"] and r_mac["measured"]["rms_after"] < 1e-3, r_mac
        assert r_mac["measured"]["compositor"]["orphan_vfx_nodes"] == [], r_mac

        # 3. Pillar 2: Per-camera SET_OVERSCAN + GENERATE_STMAPS (no double overscan!) + VERIFY + EXPORT_VFX_CAMERA
        r_over = _call("SET_OVERSCAN", {"overscan_percent": 10.0})
        assert r_over["ok"] and scene.render.resolution_x > 1280 and cam.data.sensor_width > 36.0, r_over
        # Generating STMaps while overscan is active MUST use base 1280x720 (not double-overscan!).
        r_st = _call("GENERATE_STMAPS", {"k1": -0.08, "k2": 0.015, "output_dir": out_dir})
        assert r_st["ok"] and r_st["measured"]["overscan"]["base_width"] == 1280, r_st
        assert Path(r_st["measured"]["undistort_stmap"]["path"]).is_file(), r_st
        assert Path(r_st["measured"]["redistort_stmap"]["path"]).is_file(), r_st

        r_clr = _call("CLEAR_OVERSCAN")
        assert r_clr["ok"] and scene.render.resolution_x == 1280 and abs(cam.data.sensor_width - 36.0) < 1e-4, r_clr

        r_vrf = _call("VERIFY_STMAP_ROUNDTRIP", {"k1": -0.08, "k2": 0.015, "stmap_width": 64, "stmap_height": 36})
        assert r_vrf["ok"] and r_vrf["measured"]["passed"] and not r_vrf["measured"]["foldover_detected"], r_vrf

        r_cam = _call("EXPORT_VFX_CAMERA", {
            "exchange_target": "AFTER_EFFECTS", "export_formats": ["CHAN"], "frame_start": 1001, "frame_end": 1003,
            "subframe_samples": 2, "output_dir": out_dir,
        })
        assert r_cam["ok"] and "after_effects_jsx" in r_cam["measured"]["written_files"], r_cam
        assert r_cam["measured"]["frame_count"] == 6, r_cam  # 3 frames * 2 subframes

        # 4. Pillar 3: SPAWN_LOOKDEV_RIG (with backing card & visible_shadow=False) -> BUILD_LOOKDEV_WEDGE (zero 2x jump!) -> UNCLIP_HDRI -> REMOVE_LOOKDEV_RIG (purges orphans!)
        r_rig = _call("SPAWN_LOOKDEV_RIG", {"rig_scale": 0.12, "rig_distance": 1.5})
        assert r_rig["ok"] and len(r_rig["measured"]["objects"]) == 4, r_rig
        mb_obj = bpy.data.objects.get("VFX_Macbeth_ColorChecker24")
        assert mb_obj is not None and len(mb_obj.data.polygons) == 25 and not mb_obj.visible_shadow

        hero_pos_before = hero.matrix_world.translation.copy()
        r_wedge = _call("BUILD_LOOKDEV_WEDGE", {"target_object": "HeroProp", "turntable_frames": 24})
        assert r_wedge["ok"] and r_wedge["measured"]["world_hdri_animated"], r_wedge
        assert (hero.matrix_world.translation - hero_pos_before).length < 1e-4, "BUILD_LOOKDEV_WEDGE jumped hero position!"

        r_unclip = _call("UNCLIP_HDRI", {"clip_threshold": 10.0, "sun_boost": 5.0, "output_dir": out_dir})
        assert r_unclip["ok"] and r_unclip["measured"]["detected_clipped"] and r_unclip["measured"]["sun_light"], r_unclip
        r_rm = _call("REMOVE_LOOKDEV_RIG")
        assert r_rm["ok"] and vfx_ops.LOOKDEV_COLLECTION not in bpy.data.collections and r_rm["measured"]["purged_meshes"] == 4, r_rm

        # 5. Pillar 4: EEVEE refusal + Cycles SETUP_SHADOW_CATCHER_PRO -> MATCH_PLATE_GRAIN -> TUNE_INTEGRATION (ZERO orphan nodes!)
        scene.render.engine = "BLENDER_EEVEE"
        r_sc_eevee = _call("SETUP_SHADOW_CATCHER_PRO", {"shadow_catchers": ["GroundPlane"]})
        assert not r_sc_eevee["ok"] and r_sc_eevee.get("code") == "UNSUPPORTED", r_sc_eevee
        scene.render.engine = "CYCLES"

        r_sc = _call("SETUP_SHADOW_CATCHER_PRO", {"shadow_catchers": ["GroundPlane"], "shadow_density": 0.9, "ao_strength": 0.4})
        assert r_sc["ok"] and ground.is_shadow_catcher and r_sc["measured"]["compositor"]["orphan_vfx_nodes"] == [], r_sc

        r_gr = _call("MATCH_PLATE_GRAIN", {"plate_path": str(plate_path), "grain_strength": 1.0})
        assert r_gr["ok"] and r_gr["measured"]["compositor"]["orphan_vfx_nodes"] == [], r_gr

        r_tune = _call("TUNE_INTEGRATION", {"light_wrap_intensity": 0.4, "edge_soften_px": 0.5})
        assert r_tune["ok"] and r_tune["measured"]["compositor"]["orphan_vfx_nodes"] == [], r_tune

        # 6. Pillar 5: MANAGE_LAYERS -> APPLY_AOV_PRESET(layer_name) -> VALIDATE_AOVS -> EXPORT_COMP_SCRIPT (NUKE/FUSION/BLENDER)
        fg_col = bpy.data.collections.new("HeroCG")
        bg_col = bpy.data.collections.new("EnvHoldout")
        scene.collection.children.link(fg_col)
        scene.collection.children.link(bg_col)
        r_lay = _call("MANAGE_LAYERS", {
            "layer_name": "VFX_HERO",
            "layer_action": "CREATE_OR_UPDATE",
            "collection_rules": [
                {"collection": "HeroCG", "role": "INCLUDE"},
                {"collection": "EnvHoldout", "role": "HOLDOUT"},
                {"collection": "NonExistentColl", "role": "EXCLUDE"},
            ],
            "light_links": [{"light": "KeyLight", "collection": "HeroCG", "shadow_link": False}],
        })
        assert r_lay["ok"] and "VFX_HERO" in scene.view_layers and "NonExistentColl" in r_lay["measured"]["missing_collections"], r_lay

        r_aov = _call("APPLY_AOV_PRESET", {"layer_name": "VFX_HERO", "aov_preset": "VFX_COMP_STANDARD", "exr_half_float": True})
        assert r_aov["ok"] and r_aov["measured"]["view_layer"] == "VFX_HERO" and r_aov["measured"]["memory"]["total_channels"] >= 80, r_aov
        r_val = _call("VALIDATE_AOVS", {"layer_name": "VFX_HERO"})
        assert r_val["ok"] and r_val["measured"]["beauty_rebuild_complete"] and r_val["measured"]["exr_multilayer_ready"], r_val

        for target in ("NUKE", "FUSION", "BLENDER"):
            r_comp = _call("EXPORT_COMP_SCRIPT", {"layer_name": "VFX_HERO", "comp_target": target, "output_dir": out_dir})
            assert r_comp["ok"], (target, r_comp)
            if target in ("NUKE", "FUSION"):
                assert Path(r_comp["measured"]["script_path"]).is_file(), (target, r_comp)
            else:
                assert r_comp["measured"]["compositor"]["orphan_vfx_nodes"] == [], r_comp

        # 7. Pillar 6: SETUP_PROJECTION -> REAL CYCLES BAKE_PROJECTION -> EXTRACT_CLEAN_PLATE -> SETUP_GSPLAT_SET_EXT -> INGEST_TIMELINE (exact 23.976!) -> EXPORT_DAILIES (HTML + MP4 refusal) -> PREFLIGHT
        r_proj = _call("SETUP_PROJECTION", {
            "target_object": "GroundPlane",
            "projection_frames": [1001],
            "projection_images": [str(plate_path)],
        })
        assert r_proj["ok"], r_proj

        r_bake = _call("BAKE_PROJECTION", {"target_object": "GroundPlane", "bake_resolution": 256, "output_dir": out_dir})
        assert r_bake["ok"] and Path(r_bake["measured"]["output_path"]).is_file(), r_bake
        assert r_bake["measured"]["nonzero_coverage_pct"] > 5.0, f"Projection bake produced blank image: {r_bake}"

        r_clean = _call("EXTRACT_CLEAN_PLATE", {"clean_plate_paths": plate_frames, "output_dir": out_dir})
        assert r_clean["ok"] and Path(r_clean["measured"]["clean_plate_exr"]["path"]).is_file(), r_clean

        r_gs = _call("SETUP_GSPLAT_SET_EXT", {"gsplat_object": "GroundPlane", "proxy_budget_tris": 4000})
        assert r_gs["ok"] and r_gs["measured"]["shadow_proxy"] in bpy.data.objects and r_gs["measured"]["proxy_triangles"] <= 4000, r_gs

        otio_path = work_dir / "seq.otio"
        otio_path.write_text(json.dumps({
            "OTIO_SCHEMA": "Timeline.1",
            "name": "SQ010",
            "tracks": {
                "OTIO_SCHEMA": "Stack.1",
                "children": [{
                    "OTIO_SCHEMA": "Track.1",
                    "kind": "Video",
                    "children": [{
                        "OTIO_SCHEMA": "Clip.1",
                        "name": "SH099",
                        "source_range": {"start_time": {"value": 1001, "rate": 23.976}, "duration": {"value": 24, "rate": 23.976}},
                    }],
                }],
            },
        }), encoding="utf-8")
        # Unmatched shot_name MUST refuse cleanly!
        r_tl_bad = _call("INGEST_TIMELINE", {"timeline_path": str(otio_path), "shot_name": "MISSING_SHOT"})
        assert not r_tl_bad["ok"] and r_tl_bad.get("code") == "NOT_FOUND", r_tl_bad

        r_tl = _call("INGEST_TIMELINE", {"timeline_path": str(otio_path), "handles": 4})
        assert r_tl["ok"] and scene.frame_start == 997 and scene.frame_end == 1028, r_tl
        assert scene.render.fps == 24 and abs(scene.render.fps_base - 1.001) < 1e-5

        # EXPORT_DAILIES without shot_name inherits SH099 from ingested timeline & writes valid REVIEW_HTML!
        r_dai = _call("EXPORT_DAILIES", {"dailies_format": "REVIEW_HTML", "output_dir": out_dir})
        assert r_dai["ok"] and r_dai["measured"]["shot"] == "SH099", r_dai
        assert Path(r_dai["measured"]["review_html"]).is_file(), r_dai
        assert r_dai["measured"]["burnin_source"] == "plate", r_dai

        # EXPORT_DAILIES with MP4 MUST return honest UNSUPPORTED error!
        r_mp4 = _call("EXPORT_DAILIES", {"dailies_format": "MP4", "output_dir": out_dir})
        assert not r_mp4["ok"] and r_mp4.get("code") == "UNSUPPORTED", r_mp4

        r_pre = _call("PREFLIGHT_VFX_QUEUE", {"vram_budget_gb": 16.0})
        assert r_pre["ok"] and r_pre["measured"]["estimated_peak_vram_gb"] > 0.0, r_pre

        # 8. Host studio cards VFX live snapshots & canonical lowercase Workspace Focus preferred tabs!
        wf_dir = work_dir / "wf_cfg"
        wf.set_active_profile("VFX_FILM", base_dir=wf_dir, notify_bus=False)
        assert wf.preferred_tab_for("light_mixer", base_dir=wf_dir) == "vfx"
        assert wf.preferred_tab_for("takes", base_dir=wf_dir) == "vfx_layers"
        assert wf.preferred_tab_for("v30_pipeline", base_dir=wf_dir) == "vfx_pipeline"

        snap_lm = light_mixer_ui._LightMixerSource().snapshot()
        assert snap_lm is not None and snap_lm.render_engine == "CYCLES" and snap_lm.vfx_shadow_catchers >= 1, snap_lm
        snap_tk = takes_ui._TakesSource().snapshot()
        assert snap_tk is not None and snap_tk.vfx_shot_label == "SH099", snap_tk
        snap_pp = v30_pipeline_ui._V30PipelineSource().snapshot()
        assert snap_pp is not None and snap_pp.vfx_ocio_view, snap_pp

        # 9. Path confinement guard refuses escaping server job workspace cleanly.
        from angelo_agent.refusal_codes import RefusalError
        from angelo_agent.v300_path_guard import server_confinement
        with server_confinement(work_dir):
            try:
                _call("EXPORT_DAILIES", {"output_dir": "/etc/angelo_forbidden"})
            except RefusalError as err:
                assert err.code == "READ_ONLY", err
            else:
                raise AssertionError("Expected RefusalError for out-of-workspace output_dir")

        # 10. Real live Cycles Shadow Catcher Pro pixel comparison (zero background brightening!).
        _verify_live_cycles_shadow_catcher_pro(work_dir)

        # 11. Unsaved scene export safety (must NOT crash when .blend is unsaved!).
        bpy.ops.wm.read_factory_settings(use_empty=True)
        r_unsaved = _call("EXPORT_DAILIES", {"dailies_format": "PNG_SLATE"})
        assert r_unsaved["ok"] and Path(r_unsaved["measured"]["slate_png"]["path"]).is_file(), r_unsaved

    print("ANGELO_V400_VFX_SHOT_E2E_OK")


if __name__ == "__main__":
    run_all()
