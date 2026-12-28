# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E & visual parity suite for Angelo v4.0.0 3D Painterly Brushstroke Studio."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402

from angelo_agent.studios._shared import compositor_stack as cstack  # noqa: E402
from angelo_agent.studios.lookdev_turntable.ops import apply_lookdev_turntable_ops  # noqa: E402
from angelo_agent.studios.painterly.ops import apply_painterly_studio_ops  # noqa: E402
from angelo_agent.studios.painterly.spec import (  # noqa: E402
    PAINTERLY_PAPER_EFFECT_NAME,
    PAINTERLY_SHELL_PROP,
    PAINTERLY_STUDIO_TAG,
    PAINTERLY_TOD_PROP,
)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-painterly-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "painterly-e2e.json"


def _ctx(active=None, selected=()):
    scene = bpy.context.scene
    vl = bpy.context.view_layer
    return SimpleNamespace(
        scene=scene,
        view_layer=vl,
        active_object=active,
        selected_objects=list(selected),
        evaluated_depsgraph_get=lambda: bpy.context.evaluated_depsgraph_get(),
    )


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x = 128
    scene.render.resolution_y = 128
    scene.render.resolution_percentage = 100
    bpy.ops.object.camera_add(location=(-2.8, -3.2, 2.5))
    cam = bpy.context.active_object
    cam.rotation_euler = Vector((2.8, 3.2, -2.4)).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    return scene


def _render_rgb(scene, engine: str, tag: str, samples: int = 8) -> np.ndarray:
    scene.render.engine = engine
    if engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = False
    else:
        scene.eevee.taa_render_samples = samples
    out_p = str(OUT / f"{tag}.png")
    scene.render.filepath = out_p
    bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(out_p, check_existing=False)
    arr = np.empty(im.size[0] * im.size[1] * 4, dtype=np.float32)
    im.pixels.foreach_get(arr)
    w, h = im.size[0], im.size[1]
    bpy.data.images.remove(im)
    return arr.reshape((h, w, 4))[:, :, :3]


def _run_checks():
    results = {}

    # 1. Core Diorama Apply + Visibility Flags + Binary Alpha + Noon/Sunset Relight + EEVEE<->Cycles Parity
    scene = _reset_scene()
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0, location=(0.0, 0.0, 0.2))
    rock = bpy.context.active_object
    rock.name = "Rock"
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=6, y_subdivisions=6, size=2.4, location=(0.0, -0.4, -0.3))
    pond = bpy.context.active_object
    pond.name = "Pond"
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=6, y_subdivisions=6, size=2.6, location=(0.0, -0.4, -0.7))
    bed = bpy.context.active_object
    bed.name = "Bed"
    bed.visible_camera = False

    ctx = _ctx(rock, [rock])
    est = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "ESTIMATE", "target_object": "Rock", "style": "GOUACHE", "max_strokes": 1200},
    })
    assert est["ok"] and est["scene_changed"] is False and est["measured"]["targets"][0]["total_strokes"] > 0

    res = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {
            "operation": "APPLY_LOOK",
            "target_object": "Rock",
            "water_objects": ["Pond"],
            "terrain_object": "Bed",
            "style": "GOUACHE",
            "passes": ["BASE", "FILL", "LICHEN", "MOSS", "DABS", "FLECKS"],
            "time_of_day": 0.0,
            "max_strokes": 900,
        },
    })
    assert res["ok"], f"APPLY_LOOK failed: {res}"
    shell = scene.objects.get("Rock.Painterly")
    assert shell is not None, "Shell object missing"
    # Failure #1 check: S strictly camera-only (no self-shadowing!), T hidden from camera while casting shadows
    assert shell.visible_camera is True
    assert shell.visible_shadow is False
    assert shell.visible_diffuse is False
    assert shell.visible_glossy is False
    assert rock.visible_camera is False and rock.visible_shadow is True
    # Failure #2 check: Cycles transparent_max_bounces raised automatically
    assert scene.cycles.transparent_max_bounces >= 24
    # Failure #3 check: DITHERED material + binary alpha GREATER_THAN product
    bmat = shell.data.materials[0]
    assert bmat.surface_render_method == "DITHERED"
    assert any(n.name == "BinaryStrokeAlpha" for n in bmat.node_tree.nodes)
    # C Simple Expression drivers check
    assert res["measured"]["relight"]["all_simple_expressions"] is True

    # Idempotent NO_OP on repeat PAINT_PASSES with identical params
    rep = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {
            "operation": "PAINT_PASSES",
            "target_object": "Rock",
            "style": "GOUACHE",
            "passes": ["BASE", "FILL", "LICHEN", "MOSS", "DABS", "FLECKS"],
            "max_strokes": 900,
        },
    })
    assert rep["ok"] and rep["measured"]["status"] == "NO_OP" and rep["undo_steps"] == 0

    # Render Noon & Sunset in BOTH EEVEE 5.3 and Cycles and verify exact parity + relighting shift
    hash_noon = json.loads(shell[PAINTERLY_SHELL_PROP])["layout_hash"]
    ee_noon = _render_rgb(scene, "BLENDER_EEVEE", "e2e_eevee_noon")
    cy_noon = _render_rgb(scene, "CYCLES", "e2e_cycles_noon")
    mae_noon = float(np.abs(ee_noon - cy_noon).mean())

    # Static relight to Sunset (no animation keyframes yet) -> immediate sunset at frame 1
    rel = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "RELIGHT", "time_of_day": 1.0},
    })
    assert rel["ok"] and rel["measured"]["all_simple_expressions"] is True
    hash_sunset = json.loads(shell[PAINTERLY_SHELL_PROP])["layout_hash"]
    assert hash_noon == hash_sunset, "Relighting must keep identical stroke geometry hash"

    ee_sun = _render_rgb(scene, "BLENDER_EEVEE", "e2e_eevee_sunset")
    cy_sun = _render_rgb(scene, "CYCLES", "e2e_cycles_sunset")
    mae_sun = float(np.abs(ee_sun - cy_sun).mean())
    warm_shift = float((ee_sun[:, :, 0] - ee_sun[:, :, 2]).mean() - (ee_noon[:, :, 0] - ee_noon[:, :, 2]).mean())
    paper_shift = float(np.abs(ee_sun[4, 4] - ee_noon[4, 4]).sum())
    assert mae_noon < 0.02, f"Noon EEVEE<->Cycles parity MAE too high: {mae_noon}"
    assert mae_sun < 0.02, f"Sunset EEVEE<->Cycles parity MAE too high: {mae_sun}"
    assert warm_shift > 0.03, f"Expected warm sunset shift, got {warm_shift}"
    assert paper_shift > 0.05, f"Expected paper color tint shift at sunset, got {paper_shift}"

    # Also verify animated keyframed noon->sunset across frames 1..24
    rel_anim = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "RELIGHT", "time_of_day": 0.0, "animate": {"frame_start": 1, "frame_end": 24}},
    })
    assert rel_anim["ok"] and rel_anim["measured"]["animated_frames"] == (1, 24)
    scene.frame_set(1)
    assert abs(float(scene[PAINTERLY_TOD_PROP]) - 0.0) < 1e-3
    scene.frame_set(24)
    assert abs(float(scene[PAINTERLY_TOD_PROP]) - 1.0) < 1e-3
    scene.frame_set(1)
    results["parity_and_relight"] = {"mae_noon": round(mae_noon, 5), "mae_sunset": round(mae_sun, 5), "warm_shift": round(warm_shift, 4)}

    # 2. GLB REALIZED_CARDS + UV_TEXTURE export checks + P1-28/P1-29/P1-31 GLB JSON verification!
    import struct as _struct

    glb_path = str(OUT / "rock_painterly.glb")
    ex_glb = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "BAKE_EXPORT", "target_object": "Rock", "export": {"mode": "REALIZED_CARDS", "path": glb_path, "overwrite": True}},
    })
    assert ex_glb["ok"] and Path(glb_path).exists() and Path(glb_path).stat().st_size > 1024
    # Parse GLB JSON chunk to verify alphaMode==MASK and exact TEXCOORD_0/TEXCOORD_1 (no stroke_uv in TEXCOORD_1!)
    raw_glb = Path(glb_path).read_bytes()
    assert raw_glb[:4] == b"glTF"
    j_len = _struct.unpack_from("<I", raw_glb, 12)[0]
    gltf_json = json.loads(raw_glb[20:20 + j_len].decode("utf-8"))
    mat0 = gltf_json["materials"][0]
    prim0 = gltf_json["meshes"][0]["primitives"][0]
    attrs0 = set(prim0["attributes"].keys())
    assert mat0.get("alphaMode") == "MASK", f"Expected GLB alphaMode=MASK, got {mat0}"
    assert {"TEXCOORD_0", "TEXCOORD_1", "COLOR_0", "NORMAL"}.issubset(attrs0), f"Missing GLB attrs: {attrs0}"
    assert "TEXCOORD_2" not in attrs0, f"Unexpected TEXCOORD_2 (stroke_uv leaked!): {attrs0}"

    # P1-31: .gltf sidecar export must be refused
    bad_gltf = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "BAKE_EXPORT", "target_object": "Rock", "export": {"mode": "REALIZED_CARDS", "path": str(OUT / "bad.gltf"), "overwrite": True}},
    })
    assert not bad_gltf["ok"], "Expected .gltf export to be refused"

    # P0-1: Verify surface ribbon quads are wound strictly outward matching stroke_normal!
    dg_w = bpy.context.evaluated_depsgraph_get()
    ev_sh = shell.evaluated_get(dg_w).to_mesh()
    sp_f = np.empty(len(ev_sh.polygons), dtype=np.int32)
    ev_sh.attributes["stroke_pass"].data.foreach_get("value", sp_f)
    sn_v = np.empty(len(ev_sh.vertices) * 3, dtype=np.float32)
    ev_sh.attributes["stroke_normal"].data.foreach_get("vector", sn_v)
    sn_v = sn_v.reshape((-1, 3))
    outward_ok = outward_tot = 0
    for fi, poly in enumerate(ev_sh.polygons):
        if int(sp_f[fi]) >= 0 and int(sp_f[fi]) != 6:  # surface ribbons (not underpaint / foliage)
            fn = poly.normal
            avg_sn = sn_v[list(poly.vertices)].mean(axis=0)
            if float(fn.x * avg_sn[0] + fn.y * avg_sn[1] + fn.z * avg_sn[2]) > 0.2:
                outward_ok += 1
            outward_tot += 1
    shell.evaluated_get(dg_w).to_mesh_clear()
    assert outward_tot > 0 and (outward_ok / outward_tot) > 0.95, f"Outward winding ratio too low: {outward_ok}/{outward_tot}"

    uv_path = str(OUT / "rock_painterly_uv.png")
    ex_uv = apply_painterly_studio_ops(ctx, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "BAKE_EXPORT", "target_object": "Rock", "export": {"mode": "UV_TEXTURE", "path": uv_path, "texture_size": 256, "overwrite": True}},
    })
    assert ex_uv["ok"] and Path(uv_path).exists() and Path(uv_path).stat().st_size > 256
    results["export"] = {"glb_bytes": Path(glb_path).stat().st_size, "glb_alpha_mode": mat0.get("alphaMode"), "outward_winding_pct": round(100.0 * outward_ok / outward_tot, 1), "uv_bytes": Path(uv_path).stat().st_size}

    # 3. Failure #8 + P1-15 + Runtime Check #1: Compositor coexistence, terminal paper, & live input sync!
    user_eff = scene.compositor_effects.new("UserCustomGrade")
    user_ng = bpy.data.node_groups.new("UserCustomGradeNG", "CompositorNodeTree")
    user_ng.interface.new_socket("Image", in_out="INPUT", socket_type="NodeSocketColor")
    user_ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    u_gi = user_ng.nodes.new("NodeGroupInput")
    u_go = user_ng.nodes.new("NodeGroupOutput")
    user_ng.links.new(u_gi.outputs["Image"], u_go.inputs["Image"])
    user_eff.node_group = user_ng
    scene.compositor_effects.active = user_eff

    lk1 = apply_lookdev_turntable_ops(ctx, {"kind": "lookdev_turntable_ops", "parameters": {"operation": "FILM_LOOK", "film_action": "APPLY", "preset": "KODAK_2383"}})
    assert lk1["ok"], f"lookdev FILM_LOOK APPLY failed: {lk1}"
    p_eff_before = cstack.find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
    assert p_eff_before is not None
    # P1-15: Paper MUST remain terminal even after Lookdev installs a new effect!
    assert cstack.is_effect_terminal(scene, p_eff_before), "Lookdev pushed Paper off terminal position!"
    assert not any(n.name == "Angelo_FilmLook_Group" for n in p_eff_before.node_group.nodes), "Lookdev clobbered Paper compositor group!"
    p2 = apply_painterly_studio_ops(ctx, {"kind": "painterly_studio_ops", "parameters": {"operation": "SET_PAPER", "style": "WATERCOLOR", "paper": {"tooth": 0.88}}})
    assert p2["ok"]
    assert scene.compositor_effects.active == user_eff, "SET_PAPER hijacked active compositor effect!"
    # Runtime check #1: SET_PAPER must sync new Tooth input value to eff.properties.inputs!
    p_eff_after = cstack.find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME)
    tooth_sock = next(it for it in p_eff_after.node_group.interface.items_tree if getattr(it, "in_out", "") == "INPUT" and it.name == "Tooth")
    tooth_val = float(getattr(p_eff_after.properties.inputs, tooth_sock.identifier).value)
    assert abs(tooth_val - 0.88) < 1e-3, f"SET_PAPER failed to sync Tooth input value: got {tooth_val}"
    lk2 = apply_lookdev_turntable_ops(ctx, {"kind": "lookdev_turntable_ops", "parameters": {"operation": "FILM_LOOK", "film_action": "REMOVE"}})
    assert lk2["ok"], f"lookdev FILM_LOOK REMOVE failed: {lk2}"
    results["compositor_coexistence"] = "PASS"

    # 3b. P1-25/P1-26/P1-27: dry_run, explicit bad target refusal, and SET_FLOW parameter inheritance
    dr = apply_painterly_studio_ops(ctx, {"kind": "painterly_studio_ops", "parameters": {"operation": "REMOVE", "dry_run": True}})
    assert dr["ok"] and dr["scene_changed"] is False and scene.objects.get("Rock.Painterly") is not None
    bad_t = apply_painterly_studio_ops(ctx, {"kind": "painterly_studio_ops", "parameters": {"operation": "PAINT_PASSES", "target_object": "DoesNotExist"}})
    assert not bad_t["ok"] and bad_t["code"] == "EMPTY_TARGET"
    sf = apply_painterly_studio_ops(ctx, {"kind": "painterly_studio_ops", "parameters": {"operation": "SET_FLOW", "target_object": "Rock", "flow_mode": "DOWNHILL"}})
    assert sf["ok"] and json.loads(scene.objects["Rock.Painterly"][PAINTERLY_SHELL_PROP])["max_strokes"] == 900
    results["contract_guards"] = "PASS"

    # 4. Full REMOVE restoration check (including P1-17 sun cleanup after SET_PAPER!)
    rem = apply_painterly_studio_ops(ctx, {"kind": "painterly_studio_ops", "parameters": {"operation": "REMOVE"}})
    assert rem["ok"] and rem["measured"]["scene_restored"] is True
    assert scene.objects.get("Rock.Painterly") is None
    assert scene.objects.get("Angelo_Painterly_Sun") is None, "P1-17 regression: Angelo_Painterly_Sun leaked after SET_PAPER + REMOVE!"
    assert rock.visible_camera is True
    assert cstack.find_owned_effect(scene, PAINTERLY_STUDIO_TAG, fallback_name=PAINTERLY_PAPER_EFFECT_NAME) is None
    assert scene.render.film_transparent is False
    assert PAINTERLY_TOD_PROP not in scene
    results["remove_restore"] = "PASS"

    # 4b. P0-2: Generative modifier (MIRROR) covers both mirrored halves!
    scene = _reset_scene()
    bpy.ops.mesh.primitive_cube_add(size=0.8, location=(0.6, 0.0, 0.4))
    mir_o = bpy.context.active_object
    mir_o.name = "MirroredMesh"
    # Shift vertices to +X in local space and mirror across X
    mv = np.empty(len(mir_o.data.vertices) * 3, dtype=np.float32)
    mir_o.data.vertices.foreach_get("co", mv)
    mv = mv.reshape((-1, 3))
    mv[:, 0] += 0.6
    mir_o.data.vertices.foreach_set("co", mv.ravel())
    mir_o.data.update()
    mir_mod = mir_o.modifiers.new("Mir", "MIRROR")
    mir_mod.use_axis = (True, False, False)
    bpy.context.view_layer.update()
    rmir = apply_painterly_studio_ops(_ctx(mir_o, [mir_o]), {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "APPLY_LOOK", "target_object": "MirroredMesh", "passes": ["BASE"], "max_strokes": 300},
    })
    assert rmir["ok"], f"MirroredMesh failed: {rmir}"
    sh_m = scene.objects["MirroredMesh.Painterly"]
    sm_co = np.empty(len(sh_m.data.vertices) * 3, dtype=np.float32)
    sh_m.data.vertices.foreach_get("co", sm_co)
    sm_co = sm_co.reshape((-1, 3))
    assert float(sm_co[:, 0].min()) < -0.5 and float(sm_co[:, 0].max()) > 0.5, f"Mirror half missing strokes: x=[{sm_co[:,0].min()}, {sm_co[:,0].max()}]"
    results["mirror_modifier_coverage"] = "PASS"

    # 5. Failure #5: Rigged/Deforming mesh binding + Subsurf topology-change fallback (zero swim, finite verts)
    scene = _reset_scene()
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.4, depth=2.0, location=(0, 0, 1.0))
    cyl = bpy.context.active_object
    cyl.name = "BendCyl"
    sk0 = cyl.shape_key_add(name="Basis")
    sk1 = cyl.shape_key_add(name="Bend")
    for i, kv in enumerate(sk1.data):
        kv.co.x += 0.35 * (kv.co.z ** 2)
    sk1.value = 0.0
    sub = cyl.modifiers.new("Sub", "SUBSURF")
    sub.levels = 0
    sub.render_levels = 1

    ctx_c = _ctx(cyl, [cyl])
    rc = apply_painterly_studio_ops(ctx_c, {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "APPLY_LOOK", "target_object": "BendCyl", "style": "OIL_IMPASTO", "passes": ["BASE", "FILL"], "max_strokes": 400},
    })
    assert rc["ok"]
    assert cyl.add_rest_position_attribute is True
    sh_c = scene.objects["BendCyl.Painterly"]

    # Deform shape key & verify shell follows deformed vertices cleanly
    sk1.value = 1.0
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev_m = sh_c.evaluated_get(dg).to_mesh()
    co_def = np.empty(len(ev_m.vertices) * 3, dtype=np.float32)
    ev_m.vertices.foreach_get("co", co_def)
    co_def = co_def.reshape((-1, 3))
    sh_c.evaluated_get(dg).to_mesh_clear()
    assert np.all(np.isfinite(co_def))
    assert float(co_def[:, 0].max()) > 0.55, f"Shell failed to deform with Bend shape key (max_x={co_def[:,0].max()})"

    # Now flip Subsurf levels=1 (topology count mismatch -> automatic rest_position nearest-surface fallback!)
    sub.levels = 1
    bpy.context.view_layer.update()
    dg2 = bpy.context.evaluated_depsgraph_get()
    ev_m2 = sh_c.evaluated_get(dg2).to_mesh()
    co_sub = np.empty(len(ev_m2.vertices) * 3, dtype=np.float32)
    ev_m2.vertices.foreach_get("co", co_sub)
    sh_c.evaluated_get(dg2).to_mesh_clear()
    assert np.all(np.isfinite(co_sub)) and len(co_sub) > 0
    results["rig_and_subsurf_rebind"] = "PASS"

    # 6. Failure #6: Broken/degenerate clay mesh + EMPTY_TARGET refusal
    scene = _reset_scene()
    empty_m = bpy.data.meshes.new("EmptyClay")
    empty_o = bpy.data.objects.new("EmptyClay", empty_m)
    scene.collection.objects.link(empty_o)
    r_emp = apply_painterly_studio_ops(_ctx(empty_o, [empty_o]), {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "APPLY_LOOK", "target_object": "EmptyClay"},
    })
    assert not r_emp["ok"] and r_emp["code"] == "EMPTY_TARGET"

    # Degenerate clay with zero-area triangles & loose verts (no UVs)
    bad_m = bpy.data.meshes.new("BrokenClay")
    verts_b = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0), (9, 9, 9)]
    faces_b = [(0, 1, 2, 3), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4), (0, 5, 1)]  # last tri is zero-area!
    bad_m.from_pydata(verts_b, [], faces_b)
    bad_o = bpy.data.objects.new("BrokenClay", bad_m)
    scene.collection.objects.link(bad_o)
    r_bad = apply_painterly_studio_ops(_ctx(bad_o, [bad_o]), {
        "kind": "painterly_studio_ops",
        "parameters": {"operation": "APPLY_LOOK", "target_object": "BrokenClay", "style": "DRY_BRUSH", "max_strokes": 250},
    })
    assert r_bad["ok"], f"BrokenClay failed: {r_bad}"
    # Verify remaining presets (WATERCOLOR + INK_WASH) and SCENE_LIT BSDF mode
    for style_nm, lmode in (("WATERCOLOR", "SCENE_LIT"), ("INK_WASH", "PAINTED")):
        r_st = apply_painterly_studio_ops(_ctx(bad_o, [bad_o]), {
            "kind": "painterly_studio_ops",
            "parameters": {
                "operation": "APPLY_LOOK",
                "target_object": "BrokenClay",
                "style": style_nm,
                "lighting_mode": lmode,
                "max_strokes": 200,
                "passes": ["BASE", "FILL"],
            },
        })
        assert r_st["ok"], f"Style {style_nm}/{lmode} failed: {r_st}"
    results["broken_clay_and_empty_guard"] = "PASS"
    results["all_styles_and_scene_lit"] = "PASS"

    return results


def main():
    try:
        res = _run_checks()
        payload = {"ok": True, "checks": res}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print("PAINTERLY E2E PASS:", json.dumps(res))
        print("ANGELO_PAINTERLY_E2E_OK")
    except Exception as exc:
        tb = traceback.format_exc()
        REPORT.write_text(json.dumps({"ok": False, "error": str(exc), "traceback": tb}, indent=2), encoding="utf-8")
        print("PAINTERLY E2E FAIL:", exc)
        print(tb)
        sys.exit(1)


if __name__ == "__main__":
    main()
