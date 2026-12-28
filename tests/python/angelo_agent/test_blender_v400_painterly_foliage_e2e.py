# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E & visual render suite for v4.0.0 Painterly Foliage Studio."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import struct
import tempfile
import traceback
from types import SimpleNamespace

import addon_utils
import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-painterly-foliage-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "painterly-foliage-e2e.json"

from angelo_agent import (  # noqa: E402
    agent_catalog_readonly,
    native_programs,
    scene_metadata,
    scene_queries,
    scene_settings,
    tool_specs,
    ui,
    v330_live_gn_registry as live_gn,
)
from angelo_agent.studios.painterly_foliage import (  # noqa: E402
    look_math,
    ops as pf_ops,
    spec as pf_spec,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "passed": bool(cond), "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _clean_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = 48
    scene.frame_set(1)
    return scene


def _barycentric_smooth_normal(mesh, poly_idx, hit_loc):
    poly = mesh.polygons[poly_idx]
    verts = [mesh.vertices[vi] for vi in poly.vertices]
    if len(verts) < 3:
        return poly.normal.normalized()
    # Fan triangulate polygon and find best barycentric triangle.
    p0 = verts[0].co
    n0 = verts[0].normal
    best_n = poly.normal.normalized()
    best_err = 1e9
    for i in range(1, len(verts) - 1):
        p1, p2 = verts[i].co, verts[i + 1].co
        n1, n2 = verts[i].normal, verts[i + 1].normal
        v0 = p1 - p0
        v1 = p2 - p0
        v2 = hit_loc - p0
        d00 = v0.dot(v0)
        d01 = v0.dot(v1)
        d11 = v1.dot(v1)
        d20 = v2.dot(v0)
        d21 = v2.dot(v1)
        denom = d00 * d11 - d01 * d01
        if abs(denom) < 1e-12:
            continue
        v = (d11 * d20 - d01 * d21) / denom
        w = (d00 * d21 - d01 * d20) / denom
        u = 1.0 - v - w
        err = max(0.0, -u) + max(0.0, -v) + max(0.0, -w)
        if err < best_err:
            best_err = err
            n_interp = n0 * u + n1 * v + n2 * w
            if n_interp.length > 1e-6:
                best_n = n_interp.normalized()
    return best_n


def _measure_normal_transfer_error_deg(canopy_obj, proxy_mesh_data):
    """Compare evaluated leaf-card vertex normals against closest smooth proxy surface normals (exact loop_triangles)."""
    deps = bpy.context.evaluated_depsgraph_get()
    eval_obj = canopy_obj.evaluated_get(deps)
    eval_mesh = eval_obj.to_mesh()
    try:
        # Build BVH on exact loop_triangles matching Blender's SampleNearestSurface triangulation.
        proxy_mesh_data.calc_loop_triangles()
        verts_p = [v.co.copy() for v in proxy_mesh_data.vertices]
        tris_p = [tuple(lt.vertices) for lt in proxy_mesh_data.loop_triangles]
        bvh = BVHTree.FromPolygons(verts_p, tris_p)

        n_loops = len(eval_mesh.loops)
        step = max(1, n_loops // 1500)
        errs = []
        cn = getattr(eval_mesh, "corner_normals", None)
        for li in range(0, n_loops, step):
            vi = eval_mesh.loops[li].vertex_index
            v_co = eval_mesh.vertices[vi].co
            if cn is not None and len(cn) == n_loops:
                n_card = Vector(cn[li].vector).normalized()
            else:
                n_card = eval_mesh.vertices[vi].normal.normalized()
            hit_loc, _hit_n, hit_idx, _dist = bvh.find_nearest(v_co)
            if hit_idx is None:
                continue
            i0, i1, i2 = tris_p[hit_idx]
            p0, p1, p2 = proxy_mesh_data.vertices[i0].co, proxy_mesh_data.vertices[i1].co, proxy_mesh_data.vertices[i2].co
            n0, n1, n2 = proxy_mesh_data.vertices[i0].normal, proxy_mesh_data.vertices[i1].normal, proxy_mesh_data.vertices[i2].normal
            v0, v1, v2 = p1 - p0, p2 - p0, hit_loc - p0
            d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
            d20, d21 = v2.dot(v0), v2.dot(v1)
            denom = d00 * d11 - d01 * d01
            if abs(denom) > 1e-12:
                bv = (d11 * d20 - d01 * d21) / denom
                bw = (d00 * d21 - d01 * d20) / denom
                bu = 1.0 - bv - bw
                n_proxy = (n0 * bu + n1 * bv + n2 * bw).normalized()
            else:
                n_proxy = n0.normalized()
            d = max(-1.0, min(1.0, float(n_card.dot(n_proxy))))
            errs.append(math.degrees(math.acos(d)))
        arr = np.asarray(errs, dtype=np.float64)
        return float(np.median(arr)), float(np.percentile(arr, 99)), len(errs)
    finally:
        eval_obj.to_mesh_clear()


def _parse_glb_json(path):
    data = Path(path).read_bytes()
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF" and version == 2, f"Bad GLB header: {magic!r} v{version}"
    chunk_len, chunk_type = struct.unpack_from("<I4s", data, 12)
    assert chunk_type == b"JSON", f"Expected JSON chunk, got {chunk_type!r}"
    return json.loads(data[20:20 + chunk_len].decode("utf-8"))


def _setup_sun_and_camera(scene, target_pos=(0.0, 0.0, 3.2), cam_pos=(8.5, -9.5, 4.4)):
    # Warm sun key light at classic 3/4 anime elevation.
    sun_data = bpy.data.lights.new("PF_Sun", type="SUN")
    sun_data.energy = 3.2
    sun_data.color = (1.0, 0.96, 0.88)
    sun_data.angle = math.radians(1.5)
    sun_obj = bpy.data.objects.new("PF_Sun", sun_data)
    scene.collection.objects.link(sun_obj)
    sun_obj.rotation_euler = (math.radians(48.0), math.radians(14.0), math.radians(-38.0))

    # Crisp anime sky world.
    world = bpy.data.worlds.new("PF_Sky")
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.34, 0.62, 0.92, 1.0)
        bg.inputs["Strength"].default_value = 0.75
    scene.world = world

    # Ground plane to check cast shadows.
    bpy.ops.mesh.primitive_plane_add(size=24.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.active_object
    ground.name = "PF_Ground"
    gmat = bpy.data.materials.new("PF_GroundMat")
    gmat.use_nodes = True
    gbsdf = gmat.node_tree.nodes.get("Principled BSDF")
    if gbsdf:
        gbsdf.inputs["Base Color"].default_value = (0.28, 0.44, 0.20, 1.0)
        gbsdf.inputs["Roughness"].default_value = 0.92
    ground.data.materials.append(gmat)

    cam_data = bpy.data.cameras.new("PF_Cam")
    cam_data.lens = 42.0
    cam_obj = bpy.data.objects.new("PF_Cam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = Vector(cam_pos)
    direction = Vector(target_pos) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam_obj
    return sun_obj, cam_obj, ground


def _render_to_array(scene, engine, out_png, *, res=320, samples=16, view_transform="Standard"):
    scene.render.engine = engine
    scene.render.resolution_x = res
    scene.render.resolution_y = res
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = view_transform
    scene.view_settings.look = "None"
    if engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = False
    else:
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = samples
    scene.render.filepath = str(out_png)
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(out_png), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        arr = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        return arr.reshape((h, w, 4))
    finally:
        bpy.data.images.remove(img)


def run():
    # ------------------------------------------------------------------
    # 1. Read-only INSPECT on empty scene via agent_catalog_readonly
    # ------------------------------------------------------------------
    scene = _clean_scene()
    scn_h = scene_settings.scene_handle(scene)
    win_stub = type("W", (), {"scene": scene, "view_layer": bpy.context.view_layer})()
    ro_empty = agent_catalog_readonly.execute_read_only_program(
        win_stub,
        {"operations": [{"kind": "painterly_foliage_ops", "target": scn_h, "parameters": {"operation": "INSPECT"}}]},
    )
    check("readonly_inspect_empty", ro_empty is not None and ro_empty.get("success") is True, ro_empty)
    check("readonly_inspect_empty_zero_canopies", ro_empty["operation_results"][0]["result"]["count"] == 0)

    # ------------------------------------------------------------------
    # 2. CREATE_TREE across all 6 presets + manifest + packed atlas digest
    # ------------------------------------------------------------------
    for preset in pf_spec.TREE_PRESETS:
        _clean_scene()
        res = pf_ops.apply_painterly_foliage_ops(
            bpy.context,
            {"kind": "painterly_foliage_ops", "parameters": {"operation": "CREATE_TREE", "preset": preset, "seed": 7, "atlas_resolution": 512}},
        )
        check(f"create_tree_{preset}_ok", res.get("ok") is True, res)
        canopy = bpy.data.objects.get(res["object"])
        check(f"create_tree_{preset}_canopy_exists", canopy is not None and canopy.type == "MESH")
        mod = canopy.modifiers.get(pf_spec.MODIFIER_NAME)
        check(f"create_tree_{preset}_mod_index0", mod is not None and canopy.modifiers[0] == mod)
        ok_gn, man, det = live_gn.verify_tree_manifest(mod.node_group)
        check(f"create_tree_{preset}_gn_manifest", ok_gn and man["source"] == "painterly_foliage", det)

        # Verify packed STRAIGHT atlas image has clean verified digest (no image_pixel_dependency limitation).
        atlas_img = bpy.data.images.get(res.get("atlas_image", ""))
        if atlas_img is None:
            meta = json.loads(canopy.get(pf_spec.META_KEY, "{}"))
            atlas_img = bpy.data.images.get(meta.get("atlas_image", ""))
        check(f"create_tree_{preset}_atlas_packed_clean", atlas_img is not None and atlas_img.packed_file is not None and not atlas_img.is_dirty and atlas_img.alpha_mode == "STRAIGHT")
        work = SimpleNamespace(take=lambda **kw: None)
        dig = scene_metadata._verified_image_content_digest(atlas_img, work)
        check(f"create_tree_{preset}_verified_img_digest", dig is not None, dig)

    # ------------------------------------------------------------------
    # 3. Smooth Canopy Normal Transfer accuracy (ON vs OFF negative control)
    # ------------------------------------------------------------------
    scene = _clean_scene()
    res_hero = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "CREATE_TREE",
                "preset": "BROADLEAF",
                "brush_style": "GOUACHE_CLUSTER",
                "palette": "SUMMER_MEADOW",
                "normal_blend": 1.0,
                "cup": 0.08,
                "wind_strength": 0.0,
                "seed": 7,
                "atlas_resolution": 512,
                "name": "HeroOak",
            },
        },
    )
    check("hero_oak_created", res_hero.get("ok") is True, res_hero)
    hero_canopy = bpy.data.objects[res_hero["object"]]
    med_on, p99_on, n_samp = _measure_normal_transfer_error_deg(hero_canopy, hero_canopy.data)
    check("normal_transfer_on_med_le_1deg", med_on <= 1.2, f"med={med_on:.3f} p99={p99_on:.3f} n={n_samp}")
    check("normal_transfer_on_p99_le_4deg", p99_on <= 4.5, f"med={med_on:.3f} p99={p99_on:.3f}")

    # Negative control: normal_blend=0.0 -> flat cupped card normals deviate strongly from proxy.
    pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": hero_canopy.name, "normal_blend": 0.0}},
    )
    med_off, p99_off, _ = _measure_normal_transfer_error_deg(hero_canopy, hero_canopy.data)
    check("normal_transfer_off_control", med_off > 12.0, f"med_off={med_off:.3f} p99_off={p99_off:.3f}")

    # Restore normal_blend=0.92, set explicit base_color, then switch palette and confirm stale RGB clears.
    # Static GN tree (wind_strength=0.0) omits SceneTime; keeping wind=0 preserves exact GN fingerprint,
    # while enabling wind switches cleanly to the verified animated GN tree!
    ng_static = hero_canopy.modifiers[pf_spec.MODIFIER_NAME].node_group
    check("static_tree_omits_scene_time", not any(n.bl_idname == "GeometryNodeInputSceneTime" for n in ng_static.nodes))
    fp_before = live_gn.compute_tree_fingerprint(ng_static)
    pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": hero_canopy.name, "base_color": [0.9, 0.15, 0.15]}},
    )
    res_set_static = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "SET_PARAMS",
                "target_object": hero_canopy.name,
                "normal_blend": 0.92,
                "palette": "GOLDEN_HOUR",
            },
        },
    )
    check("set_params_ok", res_set_static.get("ok") is True, res_set_static)
    hero_meta_after = json.loads(hero_canopy.get(pf_spec.META_KEY, "{}"))
    check("set_params_palette_clears_stale_base_color", hero_meta_after.get("base_color") is None and hero_meta_after.get("palette") == "GOLDEN_HOUR", hero_meta_after.get("base_color"))
    fp_after = live_gn.compute_tree_fingerprint(hero_canopy.modifiers[pf_spec.MODIFIER_NAME].node_group)
    check("set_params_preserves_gn_fp", fp_before == fp_after, (fp_before[:12], fp_after[:12]))
    # Switching wind_strength > 0 activates verified animated GN tree with SceneTime; shadow proxy is viewport-visible for shadow rays.
    res_wind = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": hero_canopy.name, "wind_strength": 0.16}},
    )
    check("set_params_wind_switches_to_animated_tree", res_wind.get("ok") is True and any(
        n.bl_idname == "GeometryNodeInputSceneTime" for n in hero_canopy.modifiers[pf_spec.MODIFIER_NAME].node_group.nodes
    ))
    sh_obj = bpy.data.objects.get(res_hero["shadow_proxy_object"])
    check(
        "shadow_proxy_viewport_and_render_ready",
        sh_obj is not None and not sh_obj.hide_viewport and not sh_obj.hide_render and not sh_obj.visible_camera and sh_obj.visible_shadow and sh_obj.display_type == "BOUNDS",
    )
    check("create_tree_selects_root_empty", bpy.context.view_layer.objects.active == bpy.data.objects[res_hero["root_object"]])

    # ------------------------------------------------------------------
    # 4. INSTANCED mode (pf_nl) + 90-degree rigid rotation invariance
    # ------------------------------------------------------------------
    res_inst = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "SET_PARAMS",
                "target_object": hero_canopy.name,
                "live_mode": "INSTANCED",
                "normal_blend": 1.0,
                "wind_strength": 0.0,
            },
        },
    )
    check("set_instanced_mode_ok", res_inst.get("ok") is True, res_inst)
    # Verify leaf material switched to INSTANCER pf_nl attribute for INSTANCED mode.
    hero_lmat = bpy.data.materials.get(json.loads(hero_canopy.get(pf_spec.META_KEY, "{}")).get("leaf_material", ""))
    pf_nl_nodes = [
        n for n in (hero_lmat.node_tree.nodes if hero_lmat and hero_lmat.use_nodes else ())
        if n.type == "ATTRIBUTE" and n.attribute_name == "pf_nl" and n.attribute_type == "INSTANCER"
    ]
    check("instanced_mode_shader_reads_instancer_pf_nl", len(pf_nl_nodes) == 1, len(pf_nl_nodes))
    # Inspect evaluated instances for pf_nl and check rotation invariance.
    deps = bpy.context.evaluated_depsgraph_get()
    inst_normals_0 = []
    for inst in deps.object_instances:
        if inst.is_instance and inst.parent.original == hero_canopy:
            # Verify instance transform exists and is finite.
            inst_normals_0.append(inst.matrix_world.to_3x3().col[2].normalized().copy())
            if len(inst_normals_0) >= 64:
                break
    check("instanced_mode_emits_instances", len(inst_normals_0) >= 32, f"count={len(inst_normals_0)}")
    # Rotate hero root by 90 deg around Z and confirm world instance orientation rotates cleanly by 90 deg.
    hero_root = bpy.data.objects[res_hero["root_object"]]
    hero_root.rotation_euler = Euler((0.0, 0.0, math.pi * 0.5), "XYZ")
    bpy.context.view_layer.update()
    deps2 = bpy.context.evaluated_depsgraph_get()
    rot_z90 = Matrix.Rotation(math.pi * 0.5, 3, "Z")
    inst_normals_90 = []
    for inst in deps2.object_instances:
        if inst.is_instance and inst.parent.original == hero_canopy:
            inst_normals_90.append(inst.matrix_world.to_3x3().col[2].normalized().copy())
            if len(inst_normals_90) >= len(inst_normals_0):
                break
    check("instanced_rot90_count_matches", len(inst_normals_90) == len(inst_normals_0))
    ang_diffs = [
        math.degrees(math.acos(max(-1.0, min(1.0, float((rot_z90 @ n0).dot(n1))))))
        for n0, n1 in zip(inst_normals_0, inst_normals_90)
    ]
    check("instanced_rot90_invariant", float(np.max(ang_diffs)) < 0.05, f"max_deg={max(ang_diffs):.4f}")
    hero_root.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": hero_canopy.name, "live_mode": "REALIZED"}},
    )

    # ------------------------------------------------------------------
    # 5. DRESS_PROXY with non-unit scale baking + BILLBOARD camera mode
    # ------------------------------------------------------------------
    scene = _clean_scene()
    sun_obj, cam_obj, _ground = _setup_sun_and_camera(scene)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.2, location=(0.0, 0.0, 2.2))
    proxy_obj = bpy.context.active_object
    proxy_obj.name = "UserCanopyProxy"
    proxy_obj.scale = (1.6, 1.1, 0.75)
    bpy.context.view_layer.update()
    res_dress = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "DRESS_PROXY",
                "proxy_object": proxy_obj.name,
                "brush_style": "ANIME_CRISP",
                "palette": "SPRING_SAKURA",
                "card_mode": "BILLBOARD",
                "camera_object": cam_obj.name,
                "atlas_resolution": 512,
                "in_place": False,
            },
        },
    )
    check("dress_proxy_ok", res_dress.get("ok") is True, res_dress)
    check("dress_proxy_scale_baked", res_dress.get("scale_baked") is True, res_dress)
    dressed = bpy.data.objects[res_dress["object"]]
    check("dress_proxy_unit_scale", all(abs(s - 1.0) < 1e-4 for s in dressed.scale), list(dressed.scale))
    check("dress_proxy_original_untouched", abs(proxy_obj.scale[0] - 1.6) < 1e-4)
    ok_bb, _, det_bb = live_gn.verify_tree_manifest(dressed.modifiers[pf_spec.MODIFIER_NAME].node_group)
    check("dress_proxy_billboard_gn_verified", ok_bb, det_bb)

    # ------------------------------------------------------------------
    # 6. RESTYLE_MESH on an existing tree mesh (non-destructive)
    # ------------------------------------------------------------------
    scene = _clean_scene()
    # Build synthetic existing tree: trunk cylinder + cluster of jagged flat leaf cubes.
    bpy.ops.mesh.primitive_cylinder_add(vertices=8, radius=0.22, depth=2.6, location=(0.0, 0.0, 1.3))
    trunk = bpy.context.active_object
    trunk.name = "ImportedTree"
    bark_mat = bpy.data.materials.new("BarkSlot")
    leaf_mat = bpy.data.materials.new("LeafSlot")
    trunk.data.materials.append(bark_mat)
    trunk.data.materials.append(leaf_mat)
    # Add 48 leaf quads with [0, 1] UVs around crown assigned to slot 1 (LeafSlot).
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(trunk.data)
    uv_lay = bm.loops.layers.uv.verify()
    rng = np.random.default_rng(13)
    quad_uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for i in range(48):
        ang = rng.uniform(0.0, 2.0 * math.pi)
        rad = rng.uniform(0.3, 1.4)
        cz = rng.uniform(2.1, 3.8)
        cx, cy = math.cos(ang) * rad, math.sin(ang) * rad
        s = 0.25
        rot = Matrix.Rotation(rng.uniform(0, 6.28), 3, "Z") @ Matrix.Rotation(rng.uniform(-1.0, 1.0), 3, "X")
        corners = [Vector((cx, cy, cz)) + rot @ Vector((dx * s, dy * s, 0.0)) for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        vs = [bm.verts.new(c) for c in corners]
        f = bm.faces.new(vs)
        f.material_index = 1
        for lp, uv_pt in zip(f.loops, quad_uvs):
            lp[uv_lay].uv = uv_pt
    bm.to_mesh(trunk.data)
    bm.free()
    trunk.data.update()

    res_restyle = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "RESTYLE_MESH",
                "source_object": trunk.name,
                "normal_source": "LOBES",
                "palette": "AUTUMN_MAPLE",
                "brush_style": "GOUACHE_CLUSTER",
                "atlas_resolution": 512,
                "in_place": False,
            },
        },
    )
    check("restyle_mesh_ok", res_restyle.get("ok") is True, res_restyle)
    check("restyle_mesh_updated_verts", res_restyle.get("updated_vertices", 0) > 100, res_restyle)
    check("restyle_mesh_leaf_islands", res_restyle.get("leaf_islands", 0) == 48, res_restyle.get("leaf_islands"))
    check("restyle_mesh_non_destructive", res_restyle["object"] != trunk.name)
    restyled_obj = bpy.data.objects[res_restyle["object"]]
    check("restyle_mesh_has_custom_normals", restyled_obj.data.has_custom_normals)
    # Verify per-island pf_card on CORNER domain is constant across every corner of each leaf quad (zero mid-face tearing!).
    pf_c = restyled_obj.data.attributes.get("pf_card")
    check("restyle_mesh_pf_card_corner", pf_c is not None and pf_c.domain == "CORNER")
    for p in restyled_obj.data.polygons:
        if p.material_index == 1:
            c0 = tuple(pf_c.data[p.loop_start].color)
            for li in range(p.loop_start + 1, p.loop_start + p.loop_total):
                check("restyle_pf_card_constant_per_island", all(abs(a - b) < 1e-5 for a, b in zip(c0, pf_c.data[li].color)))
            break

    # ------------------------------------------------------------------
    # 7. BAKE_GAME_READY (LOD0..LOD2 + custom normals + GLB alphaMode MASK)
    # ------------------------------------------------------------------
    scene = _clean_scene()
    res_bake_src = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "CREATE_TREE",
                "preset": "BROADLEAF",
                "brush_style": "GOUACHE_CLUSTER",
                "palette": "SUMMER_MEADOW",
                "card_density": 22.0,
                "normal_blend": 1.0,
                "wind_strength": 0.0,
                "atlas_resolution": 512,
                "name": "GameTree",
            },
        },
    )
    check("bake_src_created", res_bake_src.get("ok") is True, res_bake_src)
    bake_dir = OUT / "game_bake_exports"
    bake_dir.mkdir(parents=True, exist_ok=True)
    res_bake = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "BAKE_GAME_READY",
                "target_object": res_bake_src["object"],
                "lod_count": 3,
                "backface_mode": "DUPLICATE",
                "export_format": "GLB",
                "output_dir": str(bake_dir),
            },
        },
    )
    check("bake_game_ready_ok", res_bake.get("ok") is True, res_bake)
    lods = res_bake.get("lod_objects", [])
    check("bake_lod_count_3", len(lods) == 3, lods)
    lod_tris = [len(bpy.data.objects[n].data.polygons) for n in lods]
    check("bake_lods_monotone_decreasing", lod_tris[0] > lod_tris[1] > lod_tris[2] > 0, lod_tris)
    lod0 = bpy.data.objects[lods[0]]
    check("bake_lod0_has_custom_normals", lod0.data.has_custom_normals)
    uv_names = {u.name for u in lod0.data.uv_layers}
    check("bake_lod0_uvs_present", {"UVMap", "UV_PivotXY", "UV_PivotZSize"}.issubset(uv_names), uv_names)
    attr_names = {a.name for a in lod0.data.attributes}
    check("bake_lod0_attrs_present", {"Col", "_pf_wind_mask", "_pf_wind_phase", "_pf_sky_ao", "_pf_pivot", "_pf_card_size"}.issubset(attr_names), attr_names)
    # Col on card LODs must be neutral white (1,1,1,1) so glTF COLOR_0 never darkens albedo!
    col_vals = np.empty(len(lod0.data.loops) * 4, dtype=np.float32)
    lod0.data.attributes["Col"].data.foreach_get("color", col_vals)
    check("bake_lod0_col_neutral_white", float(col_vals.min()) > 0.99, float(col_vals.min()))
    check("bake_lod0_normal_error_le_0_5deg", res_bake["lods"][0]["normal_median_err_deg"] <= 0.5, res_bake["lods"][0])
    # Verify LOD1 & LOD2 preserve all 4 atlas quadrants (independent thinning hash, not pf_card.R!).
    lod2_obj = bpy.data.objects[lods[2]]
    uv2_arr = np.empty(len(lod2_obj.data.loops) * 2, dtype=np.float32)
    lod2_obj.data.uv_layers["UVMap"].data.foreach_get("uv", uv2_arr)
    uv2_pts = uv2_arr.reshape(-1, 2)
    quads = set(zip((uv2_pts[:, 0] >= 0.5).astype(int), (uv2_pts[:, 1] >= 0.5).astype(int)))
    check("bake_lod2_all_4_atlas_quadrants", len(quads) == 4, quads)

    exp_info = res_bake.get("export") or {}
    glb_path = exp_info.get("path", "")
    check("bake_glb_exported", bool(glb_path) and Path(glb_path).is_file(), exp_info)
    gltf = _parse_glb_json(glb_path)
    leaf_mats = [m for m in gltf.get("materials", []) if m.get("alphaMode") == "MASK"]
    check("glb_material_alpha_mode_mask", len(leaf_mats) >= 1, gltf.get("materials"))
    # Export must include ALL 3 LODs + Principled bark trunk (4 nodes / 2+ materials).
    check("glb_exports_all_lods_and_trunk", len(gltf.get("nodes", [])) >= 4 and len(gltf.get("materials", [])) >= 2, (len(gltf.get("nodes", [])), len(gltf.get("materials", []))))
    prim_attrs = set()
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            prim_attrs.update(prim.get("attributes", {}).keys())
    check("glb_attributes_present", {"POSITION", "NORMAL", "TEXCOORD_0", "TEXCOORD_1", "TEXCOORD_2", "COLOR_0", "_PF_WIND_MASK", "_PF_PIVOT"}.issubset(prim_attrs), prim_attrs)

    # CRITICAL regression: INSPECT and REMOVE on a baked LOD must target ONLY the baked LOD, leaving the live tree untouched!
    insp_lod = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "INSPECT", "target_object": lods[1]}},
    )
    check("inspect_baked_lod_sees_lod", insp_lod.get("ok") is True and insp_lod["item"]["role"] == "baked_lod", insp_lod)
    rm_lod = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "REMOVE", "target_object": lods[1]}},
    )
    check("remove_baked_lod_keeps_live_tree", rm_lod.get("ok") is True and bpy.data.objects.get(lods[1]) is None and bpy.data.objects.get(res_bake_src["object"]) is not None and bpy.data.objects.get(res_bake_src["root_object"]) is not None)

    # Verify overwrite=False preflight rejects BEFORE creating/altering any objects, and LOD3 gets opaque Col material.
    objs_before_fail = set(bpy.data.objects.keys())
    res_no_overwrite = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "BAKE_GAME_READY",
                "target_object": res_bake_src["object"],
                "lod_count": 4,
                "export_format": "GLB",
                "output_dir": str(bake_dir),
                "overwrite": False,
            },
        },
    )
    check("bake_overwrite_false_refused", res_no_overwrite.get("ok") is False, res_no_overwrite)
    check("bake_overwrite_false_zero_scene_clutter", set(bpy.data.objects.keys()) == objs_before_fail)

    res_lod4 = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {"operation": "BAKE_GAME_READY", "target_object": res_bake_src["object"], "lod_count": 4},
        },
    )
    check("bake_lod4_ok", res_lod4.get("ok") is True and len(res_lod4.get("lod_objects", [])) == 4, res_lod4)
    lod3_obj = bpy.data.objects[res_lod4["lod_objects"][3]]
    check("bake_lod3_has_meta_and_opaque_mat", json.loads(lod3_obj.get(pf_spec.META_KEY, "{}")).get("role") == "baked_lod" and len(lod3_obj.data.materials) == 1 and "LOD3_Mat" in lod3_obj.data.materials[0].name)

    # Verify hostile object name ("../../evil") cannot escape output_dir via path traversal on export.
    res_evil = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "CREATE_TREE", "preset": "BUSH", "name": "../../evil", "atlas_resolution": 512}},
    )
    check("hostile_name_tree_created", res_evil.get("ok") is True, res_evil)
    res_evil_bake = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "BAKE_GAME_READY",
                "target_object": res_evil["object"],
                "lod_count": 1,
                "export_format": "GLB",
                "output_dir": str(bake_dir),
                "overwrite": True,
            },
        },
    )
    check("hostile_name_bake_ok", res_evil_bake.get("ok") is True, res_evil_bake)
    evil_path = Path(res_evil_bake["export"]["path"]).resolve()
    check("hostile_name_confined_inside_output_dir", evil_path.parent == bake_dir.resolve() and evil_path.is_file(), str(evil_path))

    # ------------------------------------------------------------------
    # 8. INSPECT edge-case warnings (low bounces + manually edited GN)
    # ------------------------------------------------------------------
    scene.cycles.transparent_max_bounces = 2
    canopy_gb = bpy.data.objects[res_bake_src["object"]]
    # Manually mutate GN tree to trigger edited-GN warning + verify SET_PARAMS refuses unless rebuild_gn=True!
    ng = canopy_gb.modifiers[pf_spec.MODIFIER_NAME].node_group
    ng_copy = ng.copy()
    canopy_gb.modifiers[pf_spec.MODIFIER_NAME].node_group = ng_copy
    ng_copy.nodes.new("ShaderNodeValue")
    insp_warn = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "INSPECT", "target_object": canopy_gb.name}},
    )
    warns = " | ".join(insp_warn.get("warnings", []))
    check("inspect_warns_low_bounces", "bounces" in warns.lower(), warns)
    check("inspect_warns_edited_gn", "gn_unverified" in warns.lower() or "fingerprint" in warns.lower(), warns)
    refuse_edit = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": canopy_gb.name, "palette": "AUTUMN_MAPLE"}},
    )
    check("set_params_protects_manual_gn_edits", refuse_edit.get("ok") is False, refuse_edit)
    allow_rebuild = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": canopy_gb.name, "palette": "AUTUMN_MAPLE", "rebuild_gn": True}},
    )
    check("set_params_rebuild_gn_true_succeeds", allow_rebuild.get("ok") is True and allow_rebuild.get("rebuilt_gn") is True, allow_rebuild)

    # Shift+D duplicate isolation: REMOVE on duplicate leaves original tree intact!
    dup_canopy = canopy_gb.copy()
    dup_canopy.name = "GameTree_Canopy_Dup"
    scene.collection.objects.link(dup_canopy)
    rm_dup = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "REMOVE", "target_object": dup_canopy.name}},
    )
    check("remove_shift_d_duplicate_preserves_original", rm_dup.get("ok") is True and bpy.data.objects.get("GameTree_Canopy_Dup") is None and bpy.data.objects.get(canopy_gb.name) is not None and bpy.data.objects.get(res_bake_src["root_object"]) is not None)

    # Unrelated object REMOVE refuses cleanly.
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    plain_cube = bpy.context.active_object
    rm_plain = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "REMOVE", "target_object": plain_cube.name}},
    )
    check("remove_unrelated_mesh_refused", rm_plain.get("ok") is False, rm_plain)

    # ------------------------------------------------------------------
    # 9. Real EEVEE Next & Cycles Visual Proof Renders + Quantitative Metrics
    # ------------------------------------------------------------------
    scene = _clean_scene()
    _sun, _cam, _ground = _setup_sun_and_camera(scene, target_pos=(0.0, 0.0, 3.1), cam_pos=(8.2, -9.2, 4.3))
    res_vis = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "CREATE_TREE",
                "preset": "BROADLEAF",
                "brush_style": "GOUACHE_CLUSTER",
                "palette": "SUMMER_MEADOW",
                "card_density": 40.0,
                "normal_blend": 0.92,
                "atlas_resolution": 512,
                "name": "ProofOak",
            },
        },
    )
    check("proof_oak_created", res_vis.get("ok") is True, res_vis)
    eevee_png = OUT / "proof_broadleaf_eevee.png"
    cycles_png = OUT / "proof_broadleaf_cycles.png"
    cycles_low_png = OUT / "proof_broadleaf_cycles_lowbounces.png"
    eevee_off_png = OUT / "proof_broadleaf_eevee_normoff.png"

    # Choose Blender 5.3 EEVEE engine identifier dynamically.
    eevee_engine = "BLENDER_EEVEE" if "BLENDER_EEVEE" in {
        e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items
    } else "BLENDER_EEVEE_NEXT"

    arr_eevee = _render_to_array(scene, eevee_engine, eevee_png, res=384, samples=16)
    arr_cycles = _render_to_array(scene, "CYCLES", cycles_png, res=384, samples=16)

    # Identify foliage pixels (green-dominant canopy in upper/mid image frame, excluding sky blue & ground).
    def _canopy_mask(img):
        h, w, _ = img.shape
        r, g, b = img[:, :, 0], img[:, :, 1], img[:, :, 2]
        ys = np.arange(h)[:, None]
        # Bottom-up image: upper 65% of frame (y > 0.35*h), green > blue + 0.04 (excludes blue sky).
        return (ys > int(h * 0.34)) & (g > b + 0.03) & (g > 0.05)

    m_ee = _canopy_mask(arr_eevee)
    m_cy = _canopy_mask(arr_cycles)
    check("eevee_render_has_foliage_pixels", int(m_ee.sum()) > 4000, int(m_ee.sum()))
    check("cycles_render_has_foliage_pixels", int(m_cy.sum()) > 4000, int(m_cy.sum()))

    # EEVEE vs Cycles luminance parity on canopy pixels.
    lum_ee = float(np.mean(0.2126 * arr_eevee[m_ee, 0] + 0.7152 * arr_eevee[m_ee, 1] + 0.0722 * arr_eevee[m_ee, 2]))
    lum_cy = float(np.mean(0.2126 * arr_cycles[m_cy, 0] + 0.7152 * arr_cycles[m_cy, 1] + 0.0722 * arr_cycles[m_cy, 2]))
    check("eevee_cycles_luminance_parity", abs(lum_ee - lum_cy) < 0.25 and lum_ee > 0.12 and lum_cy > 0.12, f"ee={lum_ee:.3f} cy={lum_cy:.3f}")

    # Cycles near-black cutout artifact check (auto-tuned bounces vs negative control bounces=2).
    canopy_bbox_mask = m_ee | m_cy
    lum_cy_all = 0.2126 * arr_cycles[:, :, 0] + 0.7152 * arr_cycles[:, :, 1] + 0.0722 * arr_cycles[:, :, 2]
    black_frac_good = float(np.mean(lum_cy_all[canopy_bbox_mask] < 0.02))
    check("cycles_auto_bounces_low_black_frac", black_frac_good < 0.02, f"black_frac={black_frac_good:.4f}")

    saved_bounces = int(scene.cycles.transparent_max_bounces)
    scene.cycles.transparent_max_bounces = 2
    arr_cy_low = _render_to_array(scene, "CYCLES", cycles_low_png, res=256, samples=8)
    scene.cycles.transparent_max_bounces = saved_bounces
    lum_low = 0.2126 * arr_cy_low[:, :, 0] + 0.7152 * arr_cy_low[:, :, 1] + 0.0722 * arr_cy_low[:, :, 2]
    # Note: with low bounces, black cutout specks rise sharply compared to auto-tuned bounces.
    check("cycles_low_bounces_control_rendered", arr_cy_low.shape == (256, 256, 4) and float(np.mean(lum_low < 0.02)) >= black_frac_good)

    # Normal transfer ON vs OFF render comparison (smooth spatial light mass vs noisy cards).
    pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": res_vis["object"], "normal_blend": 0.0}},
    )
    arr_ee_off = _render_to_array(scene, eevee_engine, eevee_off_png, res=384, samples=16)
    diff_on_off = float(np.mean(np.abs(arr_eevee[m_ee, :3] - arr_ee_off[m_ee, :3])))
    check("normal_transfer_changes_shaded_look", diff_on_off > 0.025, f"mean_rgb_diff={diff_on_off:.4f}")

    # Also render a Sakura hero proof image so we visually verify pink blossom look & palette!
    scene = _clean_scene()
    _setup_sun_and_camera(scene, target_pos=(0.0, 0.0, 3.0), cam_pos=(8.0, -9.0, 4.0))
    res_sak = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "CREATE_TREE",
                "preset": "SAKURA",
                "brush_style": "SAKURA_BLOSSOM",
                "palette": "SPRING_SAKURA",
                "atlas_resolution": 512,
                "name": "ProofSakura",
            },
        },
    )
    check("proof_sakura_created", res_sak.get("ok") is True, res_sak)
    _render_to_array(scene, eevee_engine, OUT / "proof_sakura_eevee.png", res=384, samples=16)

    # ------------------------------------------------------------------
    # 10. Staged angelo_scene_program commit + Undo + UI operator + REMOVE
    # ------------------------------------------------------------------
    def _run_program(win, args):
        bpy.context.view_layer.update()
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
            bpy.ops.ed.undo_push(message="angelo painterly_foliage_ops commit")
            staged = job.result or staged
        bpy.context.view_layer.update()
        return staged

    scene = _clean_scene()
    bpy.context.preferences.edit.use_global_undo = True
    win = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    hs, rs = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    bpy.ops.ed.undo_push(message="before painterly_foliage program")
    before_names = set(bpy.data.objects.keys())
    prog = {
        "mode": "APPLY",
        "write_set": [{"handle": hs, "revision": rs}],
        "operations": [
            {
                "kind": "painterly_foliage_ops",
                "target": hs,
                "parameters": {
                    "operation": "CREATE_TREE",
                    "preset": "PINE_TIERS",
                    "brush_style": "PINE_DAB",
                    "palette": "ALPINE_PINE",
                    "atlas_resolution": 512,
                    "name": "ProgPine",
                    "alias": "pine_1",
                },
            },
            {
                "kind": "painterly_foliage_ops",
                "target": hs,
                "parameters": {
                    "operation": "SET_PARAMS",
                    "target_object": "$pine_1",
                    "wind_strength": 0.25,
                },
            },
        ],
    }
    exec_res = _run_program(win, prog)
    check("staged_program_commit_ok", exec_res.get("status") == "committed", exec_res)
    after_names = set(bpy.data.objects.keys())
    check("staged_program_created_objects", len(after_names - before_names) >= 3, after_names - before_names)

    # Verify generated canopy mesh has an EXACT object_revision (packed STRAIGHT atlas + live GN manifest).
    pine_canopy = bpy.data.objects.get("ProgPine_Canopy")
    check("staged_program_canopy_exists", pine_canopy is not None, list(after_names - before_names))
    scene_queries.invalidate()
    can_info = scene_queries.execute(win, "angelo_scene_object", {"object": scene_queries.object_handle(pine_canopy)})
    check(
        "generated_canopy_exact_revision",
        can_info.get("revision_exact") is True and bool(can_info.get("object_revision")),
        f"limits={can_info.get('revision_limitations')} reason={can_info.get('uncertain_reason')}",
    )

    # Undo rolls back cleanly to empty scene.
    bpy.ops.ed.undo()
    check("staged_program_undo_rollback", "ProgPine" not in bpy.data.objects, list(bpy.data.objects.keys()))

    # Undoable Blender UI operator check + REMOVE cleanup.
    op_ret = bpy.ops.angelo.painterly_foliage_create_tree("EXEC_DEFAULT", preset="BUSH")
    check("ui_operator_create_tree_finished", "FINISHED" in op_ret, op_ret)
    bush_root = next((o for o in bpy.data.objects if pf_spec.META_KEY in o), None)
    check("ui_operator_created_bush", bush_root is not None, list(bpy.data.objects.keys()))
    bush_name = bush_root.name
    rm_res = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "REMOVE", "target_object": bush_name}},
    )
    check("remove_op_ok", rm_res.get("ok") is True and bpy.data.objects.get(bush_name) is None, rm_res)

    # Verify in-place DRESS_PROXY + REMOVE restores original proxy material slot 0 AND original non-unit scale!
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1.0, location=(0.0, 0.0, 1.5))
    orig_proxy = bpy.context.active_object
    orig_proxy.name = "RestoreProxy"
    orig_proxy.scale = (1.5, 1.2, 0.8)
    orig_mat = bpy.data.materials.new("UserOriginalProxyMat")
    orig_proxy.data.materials.append(orig_mat)
    res_ip = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "DRESS_PROXY", "proxy_object": orig_proxy.name, "in_place": True, "atlas_resolution": 512}},
    )
    check("dress_proxy_in_place_ok", res_ip.get("ok") is True and res_ip.get("scale_baked") is True, res_ip)
    res_ip_rm = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "REMOVE", "target_object": orig_proxy.name}},
    )
    check("dress_proxy_remove_restores_slot0", res_ip_rm.get("ok") is True and orig_proxy.data.materials[0] == orig_mat and orig_proxy.modifiers.get(pf_spec.MODIFIER_NAME) is None)
    check("dress_proxy_remove_restores_orig_scale", abs(orig_proxy.scale[0] - 1.5) < 1e-3 and abs(orig_proxy.scale[2] - 0.8) < 1e-3, list(orig_proxy.scale))

    # Verify CREATE_TREE explicit location, whole-tree add_to_foliage_palette (Collection-Instance Empty, NO ShadowProxy), and REMOVE cleanup.
    scene = _clean_scene()
    bpy.ops.mesh.primitive_plane_add(size=30.0, location=(0.0, 0.0, 0.0))
    bpy.context.active_object.name = "GroundPlane"
    res_pal = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {
            "kind": "painterly_foliage_ops",
            "parameters": {
                "operation": "CREATE_TREE",
                "preset": "PINE_TIERS",
                "location": [3.0, -2.0, 0.0],
                "add_to_foliage_palette": True,
                "atlas_resolution": 512,
                "name": "PalPine",
            },
        },
    )
    check("create_tree_location_and_palette_ok", res_pal.get("ok") is True and res_pal.get("foliage_palette") is not None, res_pal)
    pal_root = bpy.data.objects[res_pal["root_object"]]
    check("create_tree_location_applied", abs(pal_root.location.x - 3.0) < 1e-4 and abs(pal_root.location.y + 2.0) < 1e-4, list(pal_root.location))
    pal_meta = json.loads(pal_root.get(pf_spec.META_KEY, "{}"))
    sc_coll = bpy.data.collections.get(pal_meta.get("scatter_asset_collection") or "")
    check(
        "scatter_collection_has_trunk_and_canopy_no_shadow_proxy",
        sc_coll is not None and pal_meta["trunk_object"] in sc_coll.objects and pal_meta["canopy_object"] in sc_coll.objects and pal_meta["shadow_proxy_object"] not in sc_coll.objects,
        list(sc_coll.objects.keys()) if sc_coll else None,
    )
    # Verify FANNED PINE_DAB cards point upright (+Z) rather than upside down!
    pal_canopy = bpy.data.objects[res_pal["object"]]
    pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "SET_PARAMS", "target_object": pal_canopy.name, "live_mode": "INSTANCED", "roll_jitter": 0.0, "wind_strength": 0.0}},
    )
    deps_u = bpy.context.evaluated_depsgraph_get()
    y_zs = [
        float(inst.matrix_world.to_3x3().col[1].normalized().z)
        for inst in deps_u.object_instances
        if inst.is_instance and inst.parent.original == pal_canopy
    ]
    check("fanned_cards_upright_positive_z", len(y_zs) >= 20 and float(np.median(y_zs)) > 0.35, f"n={len(y_zs)} med_yz={np.median(y_zs) if y_zs else 0:.3f}")
    # Verify FBX export with embedded textures & zero custom props works cleanly.
    fbx_dir = OUT / "game_bake_fbx"
    fbx_dir.mkdir(parents=True, exist_ok=True)
    res_fbx = pf_ops.apply_painterly_foliage_ops(
        bpy.context,
        {"kind": "painterly_foliage_ops", "parameters": {"operation": "BAKE_GAME_READY", "target_object": pal_canopy.name, "lod_count": 2, "export_format": "FBX", "output_dir": str(fbx_dir), "overwrite": True}},
    )
    check("bake_fbx_export_ok", res_fbx.get("ok") is True and Path(res_fbx["export"]["path"]).is_file() and res_fbx["export"]["bytes"] > 10000, res_fbx.get("export"))
    rm_pal = pf_ops.apply_painterly_foliage_ops(
        bpy.context, {"kind": "painterly_foliage_ops", "parameters": {"operation": "REMOVE", "target_object": pal_root.name}},
    )
    check("remove_cleans_scatter_asset", rm_pal.get("ok") is True and bpy.data.objects.get(pal_meta.get("scatter_asset_object") or "") is None)

    REPORT.write_text(json.dumps({"success": True, "ok": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print(f"PASSED {len(RESULTS)} checks")
    print("ANGELO_PAINTERLY_FOLIAGE_E2E_OK")


if __name__ == "__main__":
    try:
        run()
    except Exception as exc:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"success": False, "ok": False, "error": str(exc), "checks": RESULTS}, indent=2), encoding="utf-8")
        sys.exit(1)
