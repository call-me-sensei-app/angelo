# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 suite for Hair Card Studio: staged create/edit/view/inspect, Undo, Triptych PNG & GLB round-trip."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
import math
from pathlib import Path
import struct
import tempfile
import traceback

import addon_utils
import bmesh
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-hair-card-studio-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "hair-card-studio.json"

from angelo_agent import (  # noqa: E402
    agent_catalog_readonly,
    card_scene,
    hair_card_studio_spec as hc_spec,
    hair_card_studio_ui as hc_ui,
    scene_queries,
    scene_settings,
    ui,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _build_head_bust(scene, name="StudioHead"):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=20, radius=0.095)
    for v in bm.verts:
        v.co.x *= 0.88
        v.co.y *= 1.04
        v.co.z = v.co.z * 1.18 + 1.62
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    obj = bpy.data.objects.new(name, me)
    scene.collection.objects.link(obj)
    return obj


def _build_curve_guides(scene, name="GuideCurves"):
    cu = bpy.data.curves.new(f"{name}_Data", "CURVE")
    cu.dimensions = "3D"
    for idx in range(28):
        ang = 2.0 * math.pi * idx / 28.0
        sp = cu.splines.new("POLY")
        sp.points.add(7)
        for k in range(8):
            t = k / 7.0
            r = 0.088 + 0.015 * t
            z = 1.72 - 0.24 * t
            sp.points[k].co = (r * math.cos(ang), r * math.sin(ang), z, 1.0)
    obj = bpy.data.objects.new(name, cu)
    scene.collection.objects.link(obj)
    return obj


def _parse_glb_json(glb_path):
    raw = Path(glb_path).read_bytes()
    magic, version, _length = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67 and version == 2, f"Invalid GLB header: {magic:#x}, v={version}"
    chunk_len, chunk_type = struct.unpack_from("<II", raw, 12)
    assert chunk_type == 0x4E4F534A, f"First chunk not JSON: {chunk_type:#x}"
    return json.loads(raw[20:20 + chunk_len].decode("utf-8"))


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    window = bpy.context.window_manager.windows[0]
    head = _build_head_bust(scene, "StudioHead")
    guides = _build_curve_guides(scene, "GuideCurves")
    bpy.ops.ed.undo_push(message="hc_init")

    scene_queries.invalidate()
    h_head = scene_queries.object_handle(head)
    r_head = scene_queries.object_revision(window, head)
    h_guides = scene_queries.object_handle(guides)
    r_guides = scene_queries.object_revision(window, guides)

    # 1. Read-only inspect_hair_cards before creating any hair asset
    ro = agent_catalog_readonly.execute_read_only_program(window, {
        "mode": "PREVIEW",
        "operations": [{"kind": "inspect_hair_cards", "target": scene_settings.scene_handle(scene), "parameters": {"include": ["presets", "schema"]}}],
    })
    assert ro is not None and ro["read_only"] is True and ro["scene_changed"] is False
    ro_res = ro["operation_results"][0]["result"]
    assert len(ro_res["presets"]) == 6
    assert "WAVY_PONYTAIL" in ro_res["schema"]["presets"]

    # 2. Strict PREVIEW isolation for create_hair_cards
    create_op = {
        "kind": "create_hair_cards", "target": None,
        "parameters": {
            "head_object": h_head, "preset": "WAVY_PONYTAIL", "color_preset": "CHESTNUT",
            "tri_budget": 24000, "atlas_resolution": 512, "shader_profile": "PORTABLE",
            "include_accessories": True, "name": "HeroPonytail", "alias": "pony_1",
        },
    }
    prev = _run_program(window, {"mode": "PREVIEW", "write_set": [{"handle": h_head, "revision": r_head}], "operations": [create_op]})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert "HeroPonytail" not in bpy.data.objects, "PREVIEW leaked Hair Cards object!"

    # 3. Staged APPLY + verify packed images, custom normals, attributes, guide child, accessories
    bpy.ops.ed.undo_push(message="before_hc_create")
    app = _run_program(window, {"mode": "APPLY", "write_set": [{"handle": h_head, "revision": r_head}], "operations": [create_op]})
    assert app.get("status") == "committed", f"Expected committed: {app}"
    hc_obj = bpy.data.objects.get("HeroPonytail")
    assert hc_obj is not None and hc_obj.type == "MESH"
    assert hc_spec.HAIR_CARD_STUDIO_PROP in hc_obj
    assert "UVMap" in hc_obj.data.uv_layers
    assert "Color" in hc_obj.data.color_attributes
    assert "SolidLayer" in hc_obj.data.color_attributes
    assert len(hc_obj.data.materials) == 1
    tex_mat = hc_obj.data.materials[0]
    tex_imgs = [n.image for n in tex_mat.node_tree.nodes if n.type == "TEX_IMAGE" and n.image is not None]
    assert len(tex_imgs) == 4, f"Expected 4 packed atlas images, got {len(tex_imgs)}"
    assert all(img.packed_file is not None for img in tex_imgs), "Atlas images lost packed_file on staged commit!"
    guide_kids = [c for c in hc_obj.children if c.get("angelo_hc_guides_preview")]
    acc_kids = [c for c in hc_obj.children if c.get("angelo_hc_accessory")]
    assert len(guide_kids) == 1, "Expected 1 hidden guide curve child"
    assert len(acc_kids) >= 3, f"Expected ponytail tie + flower pins, got {len(acc_kids)}"

    # 4. Read-only inspect on live Hair Card Studio asset
    scene_queries.invalidate()
    h_hc = scene_queries.object_handle(hc_obj)
    r_hc = scene_queries.object_revision(window, hc_obj)
    ro2 = agent_catalog_readonly.execute_read_only_program(window, {
        "mode": "PREVIEW",
        "operations": [{"kind": "inspect_hair_cards", "target": scene_settings.scene_handle(scene), "parameters": {"hair_object": h_hc, "include": ["audit", "recipe", "export_preflight"]}}],
    })
    insp = ro2["operation_results"][0]["result"]
    assert insp.get("revision") == 1, f"Unexpected inspect result: {insp}"
    assert insp["audit"]["penetration"]["verts"] == 0
    assert insp["audit"]["flipped_faces"] == 0
    assert insp["export_preflight"]["glb_ready"] is True

    # 5. Staged edit_hair_cards: stale revision refusal + macro & pigment edit
    stale = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h_hc, "revision": r_hc}],
        "operations": [{"kind": "edit_hair_cards", "target": h_hc, "parameters": {"expect_rev": 99, "ops": [{"op": "set", "path": "macros.length", "value": "1.2"}]}}],
    })
    assert stale.get("status") != "committed", f"Expected STALE_REVISION refusal, got {stale}"

    edit_res = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h_hc, "revision": r_hc}],
        "operations": [{"kind": "edit_hair_cards", "target": h_hc, "parameters": {
            "expect_rev": 1,
            "ops": [
                {"op": "set", "path": "macros.length", "value": "1.12"},
                {"op": "set", "path": "color.preset", "value": "AUBURN"},
            ],
        }}],
    })
    assert edit_res.get("status") == "committed", f"Edit failed: {edit_res}"
    meta_after = json.loads(str(hc_obj[hc_spec.HAIR_CARD_STUDIO_PROP]))
    assert meta_after["revision"] == 2, f"Expected rev 2 on live object, got {meta_after['revision']}"
    assert abs(meta_after["recipe"]["macros"]["length"] - 1.12) < 1e-4
    # Audit P0 #6 & #7: color.preset updated melanin cleanly and accessories were reused (no leaked hidden children!)
    assert meta_after["recipe"]["color"]["preset"] == "AUBURN"
    acc_after = [c for c in hc_obj.children if c.get("angelo_hc_accessory")]
    assert len(acc_after) == len(acc_kids), f"Accessory leak: {len(acc_kids)} -> {len(acc_after)}"
    assert not tex_mat.use_fake_user, "Replaced textured material kept use_fake_user=True!"

    # Audit P0 #3: moving hair object + editing must NOT double-transform world vertex positions!
    import numpy as np
    hc_obj.location = (0.35, -0.20, 0.10)
    bpy.context.view_layer.update()
    scene_queries.invalidate()
    h_hc = scene_queries.object_handle(hc_obj)
    r_hc = scene_queries.object_revision(window, hc_obj)
    moved_ed = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h_hc, "revision": r_hc}],
        "operations": [{"kind": "edit_hair_cards", "target": h_hc, "parameters": {
            "expect_rev": 2, "ops": [{"op": "set", "path": "macros.wave", "value": "0.0"}],
        }}],
    })
    assert moved_ed.get("status") == "committed", f"Moved edit failed: {moved_ed}"
    mw = np.asarray(hc_obj.matrix_world, dtype=np.float64)
    w_pts = np.array([v.co[:] for v in hc_obj.data.vertices], dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
    expected_c = np.array([0.35, -0.20, 1.72])
    assert float(np.linalg.norm(w_pts.mean(axis=0) - expected_c)) < 0.25, f"Double-transformed moved hair! mean={w_pts.mean(axis=0)}"
    hc_obj.location = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    # 6. Staged view_hair_cards (CURVES -> SOLID -> TEXTURED) + deferred TRIPTYCH PNG + scene restore
    scene_queries.invalidate()
    h_hc = scene_queries.object_handle(hc_obj)
    r_hc = scene_queries.object_revision(window, hc_obj)
    for md in ("CURVES", "SOLID", "TEXTURED"):
        vr = _run_program(window, {
            "mode": "APPLY", "write_set": [{"handle": h_hc, "revision": r_hc}],
            "operations": [{"kind": "view_hair_cards", "target": h_hc, "parameters": {"mode": md}}],
        })
        assert vr.get("status") == "committed", f"view_hair_cards({md}) failed: {vr}"
        assert hc_obj[hc_spec.HAIR_CARD_MODE_PROP] == md
        if md == "CURVES":
            assert hc_obj.hide_viewport is True and guide_kids[0].hide_viewport is False
        else:
            assert hc_obj.hide_viewport is False and guide_kids[0].hide_viewport is True
        scene_queries.invalidate()
        h_hc = scene_queries.object_handle(hc_obj)
        r_hc = scene_queries.object_revision(window, hc_obj)

    trip_png = OUT / "ponytail_triptych.png"
    prev_cam, prev_eng, prev_rx = scene.camera, scene.render.engine, scene.render.resolution_x
    tr = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h_hc, "revision": r_hc}],
        "operations": [{"kind": "view_hair_cards", "target": h_hc, "parameters": {
            "mode": "TRIPTYCH", "cameras": ["front34"], "width": 480, "height": 256, "output_path": str(trip_png),
        }}],
    })
    assert tr.get("status") == "committed", f"TRIPTYCH failed: {tr}"
    assert trip_png.is_file() and trip_png.stat().st_size > 1024, "Triptych PNG missing or tiny"
    assert scene.camera == prev_cam and scene.render.engine == prev_eng and scene.render.resolution_x == prev_rx

    # 7. Real glTF 2.0 (.glb) export & JSON contract verification
    glb_path = OUT / "hero_ponytail.glb"
    for o in scene.objects:
        o.select_set(o == hc_obj or o in acc_kids)
    scene.view_layers[0].objects.active = hc_obj
    bpy.ops.export_scene.gltf(filepath=str(glb_path), export_format="GLB", use_selection=True, export_normals=True, export_attributes=True)
    assert glb_path.is_file() and glb_path.stat().st_size > 8192
    gltf = _parse_glb_json(glb_path)
    hair_mats = [m for m in gltf.get("materials", []) if m.get("alphaMode") == "MASK"]
    assert len(hair_mats) >= 1, f"No MASK hair material in GLB: {gltf.get('materials')}"
    hm = hair_mats[0]
    assert hm.get("doubleSided") is True
    assert 0.15 <= float(hm.get("alphaCutoff", 0.0)) <= 0.65
    pbr = hm.get("pbrMetallicRoughness") or {}
    assert "baseColorTexture" in pbr
    assert "metallicRoughnessTexture" in pbr
    assert "occlusionTexture" in hm
    assert "normalTexture" in hm
    cc = (hm.get("extensions") or {}).get("KHR_materials_clearcoat") or {}
    assert "clearcoatNormalTexture" in cc, f"Missing dual-lobe clearcoatNormalTexture in GLB: {hm}"
    # Verify ORM image is shared between occlusionTexture and metallicRoughnessTexture
    occ_src = gltf["textures"][hm["occlusionTexture"]["index"]]["source"]
    mr_src = gltf["textures"][pbr["metallicRoughnessTexture"]["index"]]["source"]
    assert occ_src == mr_src, "ORM texture not shared between occlusionTexture and metallicRoughnessTexture"
    hair_prims = [pr for ms in gltf.get("meshes", []) for pr in ms.get("primitives", []) if "COLOR_0" in pr.get("attributes", {})]
    assert len(hair_prims) >= 1 and "NORMAL" in hair_prims[0]["attributes"] and "TEXCOORD_0" in hair_prims[0]["attributes"]

    # 8. FROM_CURVES conversion + hide_source + 1-step Undo
    scene_queries.invalidate()
    h_head = scene_queries.object_handle(head)
    r_head = scene_queries.object_revision(window, head)
    h_guides = scene_queries.object_handle(guides)
    r_guides = scene_queries.object_revision(window, guides)
    bpy.ops.ed.undo_push(message="before_from_curves")
    fc = _run_program(window, {
        "mode": "APPLY",
        "write_set": [{"handle": h_head, "revision": r_head}, {"handle": h_guides, "revision": r_guides}],
        "operations": [{"kind": "create_hair_cards", "target": None, "parameters": {
            "head_object": h_head, "source_object": h_guides, "source_mode": "FROM_CURVES",
            "atlas_resolution": 512, "hide_source": True, "name": "ConvertedCurvesHair",
        }}],
    })
    assert fc.get("status") == "committed", f"FROM_CURVES failed: {fc}"
    conv_obj = bpy.data.objects.get("ConvertedCurvesHair")
    assert conv_obj is not None
    assert bpy.data.objects["GuideCurves"].hide_viewport is True
    # Audit P0 #1: editing a converted FROM_CURVES asset MUST preserve its converted guides!
    scene_queries.invalidate()
    h_conv = scene_queries.object_handle(conv_obj)
    r_conv = scene_queries.object_revision(window, conv_obj)
    conv_ed = _run_program(window, {
        "mode": "APPLY", "write_set": [{"handle": h_conv, "revision": r_conv}],
        "operations": [{"kind": "edit_hair_cards", "target": h_conv, "parameters": {
            "expect_rev": 1, "ops": [{"op": "set", "path": "color.preset", "value": "BLONDE"}],
        }}],
    })
    assert conv_ed.get("status") == "committed", f"Edit on converted asset failed: {conv_ed}"
    assert len(conv_obj.data.polygons) > 60, f"Converted hair lost its guide cards on edit! polys={len(conv_obj.data.polygons)}"
    bpy.ops.ed.undo()
    bpy.ops.ed.undo()
    assert "ConvertedCurvesHair" not in bpy.data.objects, "Undo left ConvertedCurvesHair behind"
    assert bpy.data.objects["GuideCurves"].hide_viewport is False, "Undo did not restore GuideCurves visibility"

    # 9. Live UI card bridge (_HairCardSource) create + view_mode + layer toggle
    scene = bpy.context.scene
    for o in scene.objects:
        o.select_set(False)
    head_live = bpy.data.objects["StudioHead"]
    head_live.select_set(True)
    scene.view_layers[0].objects.active = head_live
    scope = card_scene.resolve(bpy.context)
    src = hc_ui._HairCardSource(scope)
    ok, _k, msg, _b = src.apply("create", {"source_mode": "PRESET", "preset": "CURLY_FADE", "color_preset": "RAVEN", "atlas_resolution": 512, "tri_budget": 24000})
    assert ok, f"Card create failed: {msg}"
    ok2, _k2, msg2, _b2 = src.apply("view_mode", {"mode": "SOLID"})
    assert ok2, f"Card view_mode failed: {msg2}"
    snap = src.snapshot()
    assert snap.hair_name.startswith("HairCards_CURLY_FADE") and snap.display_mode == "SOLID" and len(snap.layers) >= 3

    return {
        "ponytail_tris": insp["audit"]["tris"],
        "ponytail_cards": insp["audit"]["cards"],
        "glb_alpha_cutoff": hm["alphaCutoff"],
        "glb_clearcoat_normal": True,
        "glb_shared_orm": True,
        "triptych_bytes": trip_png.stat().st_size,
        "undo_clean": True,
        "ui_bridge_ok": True,
    }


def main():
    try:
        res = run()
        REPORT.write_text(json.dumps({"success": True, **res}, indent=2), encoding="utf-8")
        print("ANGELO_HAIR_CARD_STUDIO_TEST_OK", json.dumps(res))
    except Exception as exc:
        REPORT.write_text(json.dumps({"success": False, "error": str(exc), "tb": traceback.format_exc()}, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
