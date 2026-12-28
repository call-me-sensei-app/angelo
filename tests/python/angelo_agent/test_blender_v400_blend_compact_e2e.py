# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 E2E & P0/P1 regression test for Angelo v4.0.0 Compact .blend & .angelo Codec."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import blend_compact_ui  # noqa: E402
from angelo_agent.studios.blend_compact import analyzer, angelo_codec  # noqa: E402
from angelo_agent.studios.blend_compact.ops import apply_blend_compact_ops  # noqa: E402


def _make_packed_png(name: str, rgba: np.ndarray, tmp_dir: Path, colorspace: str = "sRGB", *, pack: bool = True):
    h, w, _ = rgba.shape
    tmp_img = bpy.data.images.new(name + "_tmp", width=w, height=h, alpha=True, float_buffer=False)
    tmp_img.pixels.foreach_set(rgba.ravel())
    p = tmp_dir / f"{name}.png"
    tmp_img.filepath_raw = str(p)
    tmp_img.file_format = "PNG"
    tmp_img.save()
    bpy.data.images.remove(tmp_img)
    img = bpy.data.images.load(str(p), check_existing=False)
    img.name = name
    img.colorspace_settings.name = colorspace
    if pack:
        img.pack()
    return img


def _make_packed_exr_disp(name: str, w: int, h: int, tmp_dir: Path):
    img = bpy.data.images.new(name + "_tmp", width=w, height=h, alpha=True, float_buffer=True)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    val = (xx / max(1, w)) * 3.5  # > 1.0 float displacement
    rgba = np.stack([val, val, val, np.full_like(val, 0.5)], axis=-1)
    img.pixels.foreach_set(rgba.ravel())
    p = tmp_dir / f"{name}.exr"
    img.filepath_raw = str(p)
    img.file_format = "OPEN_EXR"
    img.save()
    bpy.data.images.remove(img)
    loaded = bpy.data.images.load(str(p), check_existing=False)
    loaded.name = name
    loaded.colorspace_settings.name = "Non-Color"
    loaded.pack()
    return loaded


def _build_test_scene(proj_dir: Path, ext_lib_path: Path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rng = np.random.default_rng(42)

    # Displaced grid mesh (~16K verts) with UV, per-vertex CORNER FLOAT_COLOR, HDR color attr, vertex groups, shape keys
    nx, ny = 128, 128
    u = np.linspace(-1.0, 1.0, nx, dtype=np.float32)
    v = np.linspace(-1.0, 1.0, ny, dtype=np.float32)
    uu, vv = np.meshgrid(u, v, indexing="xy")
    zz = 0.15 * np.sin(uu * 4.0) * np.cos(vv * 4.0) + rng.normal(0.0, 0.002, size=uu.shape).astype(np.float32)
    xyz = np.stack([uu.ravel(), vv.ravel(), zz.ravel()], axis=-1).astype(np.float32)
    n_v = xyz.shape[0]

    ri = np.arange(ny - 1, dtype=np.int32)[:, None]
    ci = np.arange(nx - 1, dtype=np.int32)[None, :]
    v00 = (ri * nx + ci).ravel()
    v10 = (ri * nx + ci + 1).ravel()
    v11 = ((ri + 1) * nx + ci + 1).ravel()
    v01 = ((ri + 1) * nx + ci).ravel()
    n_p = v00.shape[0]
    lv = np.stack([v00, v10, v11, v01], axis=-1).ravel()
    n_l = lv.shape[0]

    mesh = bpy.data.meshes.new("HeroMesh")
    mesh.vertices.add(n_v)
    mesh.vertices.foreach_set("co", xyz.ravel())
    mesh.loops.add(n_l)
    mesh.loops.foreach_set("vertex_index", lv)
    mesh.polygons.add(n_p)
    mesh.polygons.foreach_set("loop_start", np.arange(0, n_l, 4, dtype=np.int32))
    mesh.polygons.foreach_set("loop_total", np.full(n_p, 4, dtype=np.int32))

    uv_layer = mesh.uv_layers.new(name="UVMap")
    uv_v = np.stack([(xyz[:, 0] + 1.0) * 0.5, (xyz[:, 1] + 1.0) * 0.5], axis=-1)
    uv_layer.data.foreach_set("uv", uv_v[lv].ravel())

    ca = mesh.color_attributes.new(name="Col", type="FLOAT_COLOR", domain="CORNER")
    c_v = np.stack([
        np.clip(xyz[:, 0] * 0.5 + 0.5, 0, 1),
        np.clip(xyz[:, 1] * 0.5 + 0.5, 0, 1),
        np.full(n_v, 0.5, dtype=np.float32),
        np.ones(n_v, dtype=np.float32),
    ], axis=-1)
    ca.data.foreach_set("color", c_v[lv].ravel())

    # HDR FLOAT_COLOR attribute (>1.0) MUST NEVER be clipped to [0, 1] on CORNER->POINT promotion!
    hdr_ca = mesh.color_attributes.new(name="HDRCol", type="FLOAT_COLOR", domain="CORNER")
    hdr_v = np.full((n_v, 4), [2.5, 0.5, 0.25, 1.0], dtype=np.float32)
    hdr_ca.data.foreach_set("color", hdr_v[lv].ravel())

    # Data attribute named 'pivot_data' MUST NOT convert to BYTE_COLOR even though values are in [0, 1]!
    piv_ca = mesh.color_attributes.new(name="pivot_data", type="FLOAT_COLOR", domain="POINT")
    piv_ca.data.foreach_set("color", np.full(n_v * 4, 0.3333333, dtype=np.float32))

    mesh.update(calc_edges=True)

    hero = bpy.data.objects.new("Hero", mesh)
    bpy.context.collection.objects.link(hero)

    vg_a = hero.vertex_groups.new(name="WeightA")
    vg_a.add(list(range(0, n_v, 2)), 0.75, "REPLACE")
    vg_locked = hero.vertex_groups.new(name="LockedGroup")
    vg_locked.add([0, 1, 2], 0.123456, "REPLACE")
    vg_locked.lock_weight = True

    hero.shape_key_add(name="Basis", from_mix=False)
    sk = hero.shape_key_add(name="Lift", from_mix=False)
    sk_xyz = xyz.copy()
    sk_xyz[: n_v // 8, 2] += 0.2
    sk.data.foreach_set("co", sk_xyz.ravel())
    sk.value = 0.5

    # Duplicate meshes: Dup_1 & Dup_2 are truly identical -> should merge;
    # Dup_DiffAttr has a different GN FLOAT attribute -> MUST NOT merge (P0-7)!
    for i in range(3):
        dup_m = mesh.copy()
        dup_m.name = f"DupMesh_{i}"
        ob = bpy.data.objects.new(f"Dup_{i}", dup_m)
        ob.location = (2.5 * (i + 1), 0.0, 0.0)
        bpy.context.collection.objects.link(ob)

    diff_m = bpy.data.objects["Dup_1"].data.copy()
    diff_m.name = "DupMesh_DiffGN"
    gn_a = diff_m.attributes.new(name="gn_custom_weight", type="FLOAT", domain="POINT")
    gn_a.data.foreach_set("value", np.full(n_v, 0.77, dtype=np.float32))
    ob_diff = bpy.data.objects.new("Dup_DiffGN", diff_m)
    ob_diff.location = (12.0, 0.0, 0.0)
    bpy.context.collection.objects.link(ob_diff)

    # Packed 256x256 PBR textures + fake-user transparent image + float displacement EXR + relative unpacked texture
    tex_dir = proj_dir / "textures"
    tex_dir.mkdir(parents=True, exist_ok=True)
    s = 256
    base = rng.random((s, s, 4), dtype=np.float32)
    base[:, :, 3] = 1.0
    g1 = rng.random((s, s), dtype=np.float32)
    g2 = rng.random((s, s), dtype=np.float32)
    g3 = rng.random((s, s), dtype=np.float32)
    img_alb = _make_packed_png("Hero_Albedo", base, tex_dir, "sRGB")
    img_alb_dup = _make_packed_png("Hero_Albedo_Dup", base, tex_dir, "sRGB")
    img_ao = _make_packed_png("Hero_AO", np.stack([g1, g1, g1, np.ones_like(g1)], axis=-1), tex_dir, "Non-Color")
    img_rough = _make_packed_png("Hero_Roughness", np.stack([g2, g2, g2, np.ones_like(g2)], axis=-1), tex_dir, "Non-Color")
    img_metal = _make_packed_png("Hero_Metallic", np.stack([g3, g3, g3, np.ones_like(g3)], axis=-1), tex_dir, "Non-Color")

    # Fake-user image with alpha=0.25 (P0-10 & P0-11: must keep fake_user AND alpha!)
    alpha_arr = np.full((64, 64, 4), [0.8, 0.2, 0.4, 0.25], dtype=np.float32)
    img_fake = _make_packed_png("FakeUser_Alpha", alpha_arr, tex_dir, "sRGB")
    img_fake.use_fake_user = True

    # Float 32-bit EXR displacement map (must keep 32-bit float in LOSSLESS & PERCEPTUAL!)
    img_disp = _make_packed_exr_disp("Hero_Disp", 64, 64, tex_dir)

    # Unpacked relative texture (//textures/RelTex.png) — P0-5 check!
    rel_arr = np.full((32, 32, 4), [0.1, 0.9, 0.2, 1.0], dtype=np.float32)
    img_rel = _make_packed_png("RelTex", rel_arr, tex_dir, "sRGB", pack=False)
    img_rel.use_fake_user = True

    mat = bpy.data.materials.new("Mat_Hero")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    out_node = nt.nodes.get("Material Output")
    t_alb = nt.nodes.new("ShaderNodeTexImage"); t_alb.image = img_alb
    t_ao = nt.nodes.new("ShaderNodeTexImage"); t_ao.image = img_ao
    t_r = nt.nodes.new("ShaderNodeTexImage"); t_r.image = img_rough
    t_m = nt.nodes.new("ShaderNodeTexImage"); t_m.image = img_metal
    t_d = nt.nodes.new("ShaderNodeTexImage"); t_d.image = img_disp
    disp_n = nt.nodes.new("ShaderNodeDisplacement")
    mix = nt.nodes.new("ShaderNodeMix"); mix.data_type = "RGBA"; mix.blend_type = "MULTIPLY"
    nt.links.new(t_alb.outputs["Color"], mix.inputs["A"])
    nt.links.new(t_ao.outputs["Color"], mix.inputs["B"])
    nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    nt.links.new(t_r.outputs["Color"], bsdf.inputs["Roughness"])
    nt.links.new(t_m.outputs["Color"], bsdf.inputs["Metallic"])
    nt.links.new(t_d.outputs["Color"], disp_n.inputs["Height"])
    nt.links.new(disp_n.outputs["Displacement"], out_node.inputs["Displacement"])
    mesh.materials.append(mat)

    mat2 = bpy.data.materials.new("Mat_Dup")
    mat2.use_nodes = True
    t2 = mat2.node_tree.nodes.new("ShaderNodeTexImage"); t2.image = img_alb_dup
    mat2.node_tree.links.new(t2.outputs["Color"], mat2.node_tree.nodes.get("Principled BSDF").inputs["Base Color"])
    bpy.data.objects["Dup_0"].data.materials.append(mat2)

    # Link an out-of-tree library object (P1-4 test!)
    with bpy.data.libraries.load(str(ext_lib_path), link=True) as (data_from, data_to):
        data_to.objects = ["LibProp"]
    for lo in data_to.objects:
        if lo is not None:
            bpy.context.collection.objects.link(lo)

    # Animation:
    # - Hero location X: 60 dense LINEAR frames (safe to decimate in PERCEPTUAL)
    # - Hero location Y: 10 Bezier keyframes (MUST be preserved untouched!)
    # - Hero location Z: 10 CONSTANT stepped keyframes (MUST be preserved untouched!)
    for f in range(1, 61):
        hero.location.x = f * 0.02
        hero.keyframe_insert("location", index=0, frame=f)
    for idx_f, f in enumerate(range(1, 51, 5)):
        hero.location.y = float(idx_f % 3) * 0.5
        hero.keyframe_insert("location", index=1, frame=f)
        hero.location.z = float(idx_f // 2)
        hero.keyframe_insert("location", index=2, frame=f)

    # Set exact interpolation modes on the 3 channels
    from angelo_agent.studios.blend_compact.compactor import _iter_action_fcurves
    act = hero.animation_data.action
    for fc in _iter_action_fcurves(act):
        if fc.data_path == "location" and fc.array_index == 0:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
        elif fc.data_path == "location" and fc.array_index == 1:
            for kp in fc.keyframe_points:
                kp.interpolation = "BEZIER"
        elif fc.data_path == "location" and fc.array_index == 2:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"

    # Save main scene inside proj_dir and make relative paths clean (//textures/RelTex.png)
    main_blend = proj_dir / "hero_scene.blend"
    img_rel.filepath = "//textures/RelTex.png"
    bpy.ops.wm.save_as_mainfile(filepath=str(main_blend), compress=True)
    return hero, main_blend


def run_e2e():
    with tempfile.TemporaryDirectory(prefix="angelo_blend_compact_e2e_") as tmp:
        root = Path(tmp)

        # Build out-of-tree library file first (P1-4 test)
        ext_lib_dir = root / "ext_libs"
        ext_lib_dir.mkdir()
        ext_lib_path = ext_lib_dir / "prop_lib.blend"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        bpy.context.active_object.name = "LibProp"
        bpy.ops.wm.save_as_mainfile(filepath=str(ext_lib_path), compress=True)

        proj_dir = root / "project"
        proj_dir.mkdir()
        hero, main_blend = _build_test_scene(proj_dir, ext_lib_path)
        stock_sz = main_blend.stat().st_size
        orig_mesh_count = len(bpy.data.meshes)
        orig_verts = len(hero.data.vertices)
        orig_co = np.empty(orig_verts * 3, dtype=np.float32)
        hero.data.vertices.foreach_get("co", orig_co)

        # 1. P1-16: Active-scene ANALYZE must be pure in-memory (ZERO save_pre handlers triggered!)
        save_hits = []
        def _on_save_pre(_dummy):
            save_hits.append(1)
        bpy.app.handlers.save_pre.append(_on_save_pre)
        try:
            r_an = apply_blend_compact_ops(bpy.context, {"kind": "blend_compact_ops", "parameters": {"operation": "ANALYZE"}})
        finally:
            bpy.app.handlers.save_pre.remove(_on_save_pre)
        assert r_an["ok"], r_an
        assert len(save_hits) == 0, "Read-only ANALYZE triggered save_pre handler!"
        assert r_an["measured"]["exact_scan"] is False
        assert "ME" in r_an["measured"]["by_owner_bytes"]
        assert len(r_an["measured"]["top_assets"]) > 0

        # 2. P0-12: Default ENCODE_ANGELO uses bit-exact RAW (`content_lossy=False`)
        ang_raw = proj_dir / "hero_bitexact.angelo"
        r_raw = apply_blend_compact_ops(
            bpy.context,
            {"kind": "blend_compact_ops", "parameters": {"operation": "ENCODE_ANGELO", "output_path": str(ang_raw), "zstd_level": 9}},
        )
        assert r_raw["ok"], r_raw
        assert r_raw["measured"]["preset"] == "RAW"
        assert r_raw["measured"]["content_lossy"] is False
        assert r_raw["measured"]["bit_exact_source"] is True
        assert r_raw["measured"]["sha256_verified"] is True
        bitexact_sz = ang_raw.stat().st_size

        # 3. P0-2: Overwrite refused without overwrite=True -> returns code="EXISTS"
        r_dup = apply_blend_compact_ops(
            bpy.context,
            {"kind": "blend_compact_ops", "parameters": {"operation": "ENCODE_ANGELO", "output_path": str(ang_raw)}},
        )
        assert not r_dup["ok"] and r_dup["code"] == "EXISTS", r_dup

        # 4. LOSSLESS COMPACT_BLEND (default AUTO -> LOSSLESS)
        lossless_blend = proj_dir / "hero_lossless.blend"
        r_ll = apply_blend_compact_ops(
            bpy.context,
            {"kind": "blend_compact_ops", "parameters": {"operation": "COMPACT_BLEND", "output_path": str(lossless_blend), "zstd_level": 12}},
        )
        assert r_ll["ok"], r_ll
        assert r_ll["measured"]["preset"] == "LOSSLESS"
        assert r_ll["measured"]["content_lossy"] is False
        assert len(bpy.data.meshes) == orig_mesh_count, "Non-destructive copy mutated open scene!"

        # 5. PERCEPTUAL COMPACT_BLEND & ENCODE_ANGELO
        perc_blend = proj_dir / "hero_perceptual.blend"
        r_pc = apply_blend_compact_ops(
            bpy.context,
            {
                "kind": "blend_compact_ops",
                "parameters": {"operation": "COMPACT_BLEND", "output_path": str(perc_blend), "preset": "PERCEPTUAL", "zstd_level": 12},
            },
        )
        assert r_pc["ok"], r_pc
        assert r_pc["measured"]["content_lossy"] is True
        assert perc_blend.stat().st_size < stock_sz * 0.65, f"Expected substantial reduction: {perc_blend.stat().st_size} vs {stock_sz}"

        ang_perc = proj_dir / "hero_perceptual.angelo"
        r_enc = apply_blend_compact_ops(
            bpy.context,
            {
                "kind": "blend_compact_ops",
                "parameters": {"operation": "ENCODE_ANGELO", "output_path": str(ang_perc), "preset": "PERCEPTUAL", "zstd_level": 12},
            },
        )
        assert r_enc["ok"] and r_enc["measured"]["sha256_verified"], r_enc
        assert ang_perc.stat().st_size < perc_blend.stat().st_size

        # 6. P1-4: Bundle active scene + out-of-tree linked library -> unpack -> verify library resolves!
        lib_bundle = root / "with_libs.angelo"
        r_lb = apply_blend_compact_ops(
            bpy.context,
            {
                "kind": "blend_compact_ops",
                "parameters": {
                    "operation": "ENCODE_ANGELO",
                    "output_path": str(lib_bundle),
                    "include_linked_libraries": True,
                    "bundle_mode": "BUNDLE",
                    "zstd_level": 6,
                },
            },
        )
        assert r_lb["ok"] and r_lb["measured"]["member_count"] == 2, r_lb
        unpacked_lib_dir = root / "unpacked_with_libs"
        r_ulb = apply_blend_compact_ops(
            bpy.context,
            {
                "kind": "blend_compact_ops",
                "parameters": {
                    "operation": "DECODE_ANGELO",
                    "source_path": str(lib_bundle),
                    "output_path": str(unpacked_lib_dir),
                },
            },
        )
        assert r_ulb["ok"], r_ulb
        assert (unpacked_lib_dir / "libraries" / "prop_lib.blend").is_file()

        # 7. Open LOSSLESS output & verify ZERO silent data loss (HDR, fake-user, alpha, // relative path, GN attr, float EXR)!
        bpy.ops.wm.open_mainfile(filepath=str(lossless_blend))
        ob_ll = bpy.data.objects["Hero"]
        # P0-5: Relative texture path preserved as //textures/RelTex.png (NO /tmp path!)
        rel_img = bpy.data.images["RelTex"]
        assert rel_img.filepath == "//textures/RelTex.png", f"Relative path corrupted: {rel_img.filepath!r}"
        # P0-10 & P0-11: Fake-user alpha image survived with exact fake_user & alpha=0.25!
        fake_img = bpy.data.images.get("FakeUser_Alpha")
        assert fake_img is not None and fake_img.use_fake_user, "Fake-user image was lost!"
        fpx = np.empty(64 * 64 * 4, dtype=np.float32)
        fake_img.pixels.foreach_get(fpx)
        assert abs(float(np.mean(fpx[3::4])) - 0.25) < 0.02, f"Alpha lost: {float(np.mean(fpx[3::4]))}"
        # P0-11: HDR vertex color (>1.0) NOT clipped!
        hdr_attr = ob_ll.data.color_attributes["HDRCol"]
        hvals = np.empty(len(hdr_attr.data) * 4, dtype=np.float32)
        hdr_attr.data.foreach_get("color", hvals)
        assert float(np.max(hvals)) > 2.4, f"HDR color was clipped to {float(np.max(hvals))}!"
        # P0-7: Dup_DiffGN stayed distinct from Dup_1 because of GN FLOAT attribute!
        assert bpy.data.objects["Dup_1"].data == bpy.data.objects["Dup_2"].data
        assert bpy.data.objects["Dup_DiffGN"].data != bpy.data.objects["Dup_1"].data
        # Float displacement stayed 32-bit float
        assert bpy.data.images["Hero_Disp"].is_float

        # 8. Open PERCEPTUAL output & verify fidelity guards (Bezier/Constant F-curves, LockedGroup, pivot_data, ORM, disp)!
        bpy.ops.wm.open_mainfile(filepath=str(perc_blend))
        ob_pc = bpy.data.objects["Hero"]
        got_co = np.empty(orig_verts * 3, dtype=np.float32)
        ob_pc.data.vertices.foreach_get("co", got_co)
        assert float(np.max(np.abs(got_co - orig_co))) < 1e-3
        # P0-6: LINEAR X curve decimated, BEZIER Y & CONSTANT Z curves 100% untouched!
        from angelo_agent.studios.blend_compact.compactor import _iter_action_fcurves
        fcs = {(fc.data_path, fc.array_index): fc for fc in _iter_action_fcurves(ob_pc.animation_data.action)}
        assert len(fcs[("location", 0)].keyframe_points) < 10, "Linear ramp should decimate"
        assert len(fcs[("location", 1)].keyframe_points) == 10, "Bezier curve must be untouched!"
        assert all(kp.interpolation == "BEZIER" for kp in fcs[("location", 1)].keyframe_points)
        assert len(fcs[("location", 2)].keyframe_points) == 10, "Constant curve must be untouched!"
        assert all(kp.interpolation == "CONSTANT" for kp in fcs[("location", 2)].keyframe_points)
        # P1-11: LockedGroup weight exact & untouched!
        locked_idx = ob_pc.vertex_groups["LockedGroup"].index
        w0 = next(g.weight for g in ob_pc.data.vertices[0].groups if g.group == locked_idx)
        assert abs(w0 - 0.123456) < 1e-5, f"Locked vertex group mutated: {w0}"
        # P1-12: pivot_data stayed FLOAT_COLOR while Col converted to POINT BYTE_COLOR
        assert ob_pc.data.color_attributes["pivot_data"].data_type == "FLOAT_COLOR"
        assert ob_pc.data.color_attributes["Col"].domain == "POINT"
        assert ob_pc.data.color_attributes["Col"].data_type == "BYTE_COLOR"
        assert "Mat_Hero_ORM" in bpy.data.images
        assert bpy.data.images["Hero_Disp"].is_float

        # 9. Open unpacked library bundle & verify remapped out-of-tree library resolves!
        bpy.ops.wm.open_mainfile(filepath=str(unpacked_lib_dir / "hero_scene.blend"))
        assert len(bpy.data.libraries) == 1
        assert bpy.data.libraries[0].filepath == "//libraries/prop_lib.blend", bpy.data.libraries[0].filepath
        assert "LibProp" in bpy.data.objects

        # 10. Artist UI workflow regression (P0-1, P0-3, P0-4): safe filename switch, open working copy, Save Back to .angelo!
        blend_compact_ui.register()
        try:
            # P0-1: Switching .angelo -> .blend NEVER targets open hero_scene.blend!
            bpy.ops.wm.open_mainfile(filepath=str(main_blend))
            sug_blend = blend_compact_ui._compute_suggested_save_path(str(proj_dir / "hero_scene.angelo"), "BLEND")
            assert Path(sug_blend).name == "hero_scene_compact.blend", sug_blend
            assert Path(sug_blend).resolve() != main_blend.resolve()

            # P0-3 & P0-4: Open .angelo creates visible sibling *.working.blend (NOT /tmp!) & stamps provenance
            res_open = bpy.ops.angelo.open_angelo_scene(
                "EXEC_DEFAULT", filepath=str(ang_raw), action_mode="OPEN", confirm_discard_unsaved=True
            )
            assert "FINISHED" in res_open
            opened_fp = Path(bpy.data.filepath)
            assert opened_fp.parent.resolve() == ang_raw.parent.resolve(), f"Opened in wrong folder: {opened_fp}"
            assert ".working" in opened_fp.name
            assert bpy.context.scene.get("angelo_source_path") == str(ang_raw.resolve())

            # Edit scene and run Save Back to .angelo -> verifies SHA-256 and writes .bak backup!
            bpy.data.objects["Hero"].location.x += 1.0
            res_sb = bpy.ops.angelo.save_back_to_angelo("EXEC_DEFAULT")
            assert "FINISHED" in res_sb
            assert ang_raw.with_name(ang_raw.name + ".bak").is_file()
            assert angelo_codec.verify_angelo_file(ang_raw)["valid"]

            # Conflict check: external modification to source .angelo causes Save Back to refuse without force!
            ang_raw.write_bytes(ang_perc.read_bytes())
            refused = False
            try:
                res_conflict = bpy.ops.angelo.save_back_to_angelo("EXEC_DEFAULT", force_overwrite=False)
                refused = "CANCELLED" in res_conflict
            except RuntimeError as exc:
                refused = "changed on disk" in str(exc)
            assert refused, "Save Back should refuse when source .angelo changed externally on disk"
        finally:
            blend_compact_ui.unregister()
            bpy.ops.wm.read_factory_settings(use_empty=True)

        report = {
            "stock_blend_bytes": stock_sz,
            "lossless_blend_bytes": lossless_blend.stat().st_size,
            "perceptual_blend_bytes": perc_blend.stat().st_size,
            "bitexact_angelo_bytes": bitexact_sz,
            "perceptual_angelo_bytes": ang_perc.stat().st_size,
        }
        print("BLEND_COMPACT_E2E_REPORT:" + json.dumps(report))
        print("ANGELO_BLEND_COMPACT_E2E_OK")


if __name__ == "__main__":
    run_e2e()
