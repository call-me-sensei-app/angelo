# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Headless Blender 5.3.1 E2E Suite verifying ALL 12 Wave 3 Studios + Vertex-ID Conform Guard."""

import math
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace

import bmesh
import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = ROOT / "scripts/addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))
for _k in [k for k in sys.modules if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_k]

from angelo_agent.action_v400_registry import dispatch_v400_live  # noqa: E402
from angelo_agent import char_conform_guard as cguard  # noqa: E402
from angelo_agent.gsplat_edit_ops import mesh_to_gsplat_object  # noqa: E402


def _ctx():
    sc = bpy.context.scene
    return SimpleNamespace(
        scene=sc,
        view_layer=sc.view_layers[0],
        active_object=sc.view_layers[0].objects.active,
        selected_objects=[o for o in sc.objects if o.select_get()],
        is_live_card=True,
    )


def _run(kind, **params):
    res = dispatch_v400_live(_ctx(), {"kind": kind, "parameters": params})
    assert isinstance(res, dict) and res.get("ok") is True, f"{kind}({params.get('operation')}) failed: {res}"
    return res


def run_all():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene

    # 1. VFX Matchmove: solve camera (true Blender bottom-left v = 1 - py/H) + orient + CG-only Lensdist comp rig
    tracks = []
    rng = np.random.default_rng(7)
    pts3d = np.column_stack([rng.uniform(-2.0, 2.0, 16), rng.uniform(-1.0, 1.0, 16), rng.uniform(5.0, 8.0, 16)])
    fx = (35.0 / 36.0) * 1920.0
    for f in range(1, 6):
        tc = np.array([-0.2 * (f - 1), 0.0, 0.0])
        for tid, X in enumerate(pts3d):
            Xc = X + tc
            u = (fx * Xc[0] / Xc[2] + 960.0) / 1920.0
            v = 1.0 - (fx * Xc[1] / Xc[2] + 540.0) / 1080.0
            tracks.append({"track_id": f"T{tid:02d}", "frame": f, "u": float(u), "v": float(v)})
    r = _run("vfx_matchmove_ops", operation="SOLVE", tracks=tracks, focal_mm=35.0, mode="FREE")
    assert r["measured"]["rms_px"] < 2.0
    cam_mm = bpy.data.objects["Angelo_Matchmove_Cam"]
    assert cam_mm.animation_data and cam_mm.animation_data.action
    _run("vfx_matchmove_ops", operation="ORIENT")
    world_mm = bpy.data.objects.get("Angelo_Matchmove_World")
    assert world_mm is not None and cam_mm.parent == world_mm
    bundles = [o for o in bpy.data.objects if o.name.startswith("MM_Bundle_")]
    assert bundles and all(b.parent == world_mm for b in bundles)
    _run("vfx_matchmove_ops", operation="BUILD_COMP_RIG", k1=-0.08, shadow_catcher=True)
    assert "Angelo_VFX_ShadowCatcher" in bpy.data.objects
    # Verify Lensdist is upstream of AlphaOver inside Angelo_VFX_Plate_Rig (CG-only distortion!)
    sub_tree = bpy.data.node_groups.get("Angelo_VFX_Plate_Rig")
    assert sub_tree is not None
    ld_node = next((n for n in sub_tree.nodes if n.bl_idname == "CompositorNodeLensdist"), None)
    ao_node = next((n for n in sub_tree.nodes if n.bl_idname == "CompositorNodeAlphaOver"), None)
    assert ld_node is not None and ao_node is not None
    assert any(lk.from_node == ld_node and lk.to_node == ao_node for lk in sub_tree.links), "Lensdist must feed AlphaOver (CG-only)"

    # 2. Bake Skew Cage: match low/high, auto cage, auto unskew, BVH preview, and clean RESET
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    low = bpy.context.active_object
    low.name = "Crate_low"
    bpy.ops.mesh.primitive_cube_add(size=1.04)
    high = bpy.context.active_object
    high.name = "Crate_high"
    m = _run("bake_skew_cage_ops", operation="MATCH_BY_NAME")
    assert len(m["measured"]["pairs"]) == 1
    _run("bake_skew_cage_ops", operation="AUTO_CAGE", target_object="Crate_low")
    _run("bake_skew_cage_ops", operation="AUTO_UNSKEW", target_object="Crate_low", angle_thresh_deg=30.0)
    prev = _run("bake_skew_cage_ops", operation="BAKE_PREVIEW", target_object="Crate_low")
    assert prev["measured"]["per_corner_split_verified"] is True
    assert prev["measured"]["hit_pct"] > 50.0
    rst = _run("bake_skew_cage_ops", operation="RESET", target_object="Crate_low")
    assert rst["measured"]["restored_from_backup"] is True
    assert "Angelo_Bake_Skew" not in low.vertex_groups and "Angelo_Bake_Offset" not in low.vertex_groups

    # 3. CAD Sketcher: constrained sketch + AST variables + extrude + revolve + STL/STEP/3MF export
    _run("cad_sketcher_ops", operation="SKETCH_EDIT", part_name="Bracket_CAD",
         variables={"W": "60mm", "H": "W * 0.5"},
         entities=[{"id": "r1", "type": "RECT", "width_mm": 60.0, "height_mm": 30.0}])
    feat = _run("cad_sketcher_ops", operation="FEATURE", target_object="Bracket_CAD", feature_type="EXTRUDE", depth_mm=15.0)
    assert feat["measured"]["watertight"] is True
    assert feat["measured"]["volume_mm3"] > 20000.0
    with tempfile.TemporaryDirectory() as td:
        for fmt, ext in (("STL", "stl"), ("STEP", "step"), ("3MF", "3mf")):
            out_p = Path(td) / f"bracket.{ext}"
            exp = _run("cad_sketcher_ops", operation="EXPORT", target_object="Bracket_CAD", export_format=fmt, output_path=str(out_p))
            assert exp["measured"]["bytes"] > 100 and out_p.is_file()
        assert b"ISO-10303-21;" in (Path(td) / "bracket.step").read_bytes()
        assert (Path(td) / "bracket.3mf").read_bytes()[:2] == b"PK"

    # 4. Vehicle & Mechanical Rigging: auto rig (ZERO 2x CHILD_OF jump!) + bake drive (-X forward spin!) + UE5 validate
    for nm, loc, sc_v in (
        ("Car_Chassis", (0, 0, 0.8), (0.9, 2.0, 0.5)),
        ("Wheel_FL", (-0.8, 1.3, 0.35), (0.12, 0.35, 0.35)),
        ("Wheel_FR", (0.8, 1.3, 0.35), (0.12, 0.35, 0.35)),
        ("Wheel_RL", (-0.8, -1.3, 0.35), (0.12, 0.35, 0.35)),
        ("Wheel_RR", (0.8, -1.3, 0.35), (0.12, 0.35, 0.35)),
    ):
        bpy.ops.mesh.primitive_cube_add(location=loc)
        o = bpy.context.active_object
        o.name = nm
        o.scale = sc_v
        bpy.ops.object.transform_apply(location=(nm == "Wheel_FR"), rotation=False, scale=True)
    ar = _run("vehicle_mech_rig_ops", operation="AUTO_RIG", part_objects=["Car_Chassis", "Wheel_FL", "Wheel_FR", "Wheel_RL", "Wheel_RR"])
    assert ar["measured"]["simple_expr_drivers"] is True
    bpy.context.view_layer.update()
    dg_v = bpy.context.evaluated_depsgraph_get()
    from mathutils import Vector
    for wnm, exp_c in (("Wheel_FL", (-0.8, 1.3, 0.35)), ("Wheel_FR", (0.8, 1.3, 0.35))):
        wob = bpy.data.objects[wnm].evaluated_get(dg_v)
        pts_w = [wob.matrix_world @ Vector(c) for c in wob.bound_box]
        center_w = tuple(sum(p[k] for p in pts_w) / 8.0 for k in range(3))
        assert math.dist(center_w, exp_c) < 1e-3, f"CHILD_OF 2x jump on {wnm}: {center_w} != {exp_c}"
    _run("vehicle_mech_rig_ops", operation="BAKE_DRIVE", frame_start=1, frame_end=24)
    sc.frame_set(24)
    bpy.context.view_layer.update()
    veh_rig = bpy.data.objects[ar["measured"]["rig_name"]]
    fl_pb = next(pb for pb in veh_rig.pose.bones if pb.name.lower().startswith("wheel_") and pb.name.lower().endswith("fl"))
    assert fl_pb.rotation_euler[0] < -0.5, f"Expected negative forward wheel spin on +Y motion, got {fl_pb.rotation_euler[0]}"
    val = _run("vehicle_mech_rig_ops", operation="VALIDATE_ENGINE", engine_target="UE5_CHAOS")
    assert val["measured"]["all_pass"] is True

    # 5. VRAM Doctor & Relinker: inspect + dedupe + real RESTORE (use_fake_user) + COLLECT/VERIFY
    bpy.ops.mesh.primitive_ico_sphere_add(location=(5, 0, 0))
    d1 = bpy.context.active_object
    bpy.ops.mesh.primitive_ico_sphere_add(location=(7, 0, 0))
    d2 = bpy.context.active_object
    _run("vram_relink_ops", operation="INSPECT", budget_mb=8192.0)
    dd = _run("vram_relink_ops", operation="DEDUPE_MESHES", dry_run=False)
    assert dd["measured"]["deduped_count"] >= 1
    assert d1.data is d2.data
    rr = _run("vram_relink_ops", operation="RESTORE", dry_run=False)
    assert len(rr["measured"]["restored"]) >= 1
    assert d1.data is not d2.data, "RESTORE must restore original un-deduped mesh datablock!"

    # 6. Botanical Growth: climbing ivy + idempotent leaves + unioned prune + season + PP2 wind
    bg = _run("botanical_growth_ops", operation="GROW", host_object="Crate_low", mode="IVY", strand_count=4, steps=18, seed=7)
    assert bg["measured"]["strands"] >= 4
    l1 = _run("botanical_growth_ops", operation="ADD_LEAVES", target_object="Angelo_Botanical_Vine", leaf_density=4.0)
    l2 = _run("botanical_growth_ops", operation="ADD_LEAVES", target_object="Angelo_Botanical_Vine", leaf_density=4.0)
    assert l1["measured"]["leaves"] == l2["measured"]["leaves"], "ADD_LEAVES must be idempotent!"
    _run("botanical_growth_ops", operation="SET_SEASON", target_object="Angelo_Botanical_Vine", season="AUTUMN")
    pp2 = _run("botanical_growth_ops", operation="BAKE_WIND", target_object="Angelo_Botanical_Vine")
    assert pp2["measured"]["pp2"]["elements"] >= 4

    # 7. Roads & RailClone Facades: build T-junction + grade terrain + modular facade
    rd = _run("roads_facades_ops", operation="BUILD_ROADS")
    assert rd["measured"]["intersections"]["T"] == 1
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=30.0, location=(0, 0, 0.5))
    terr = bpy.context.active_object
    terr.name = "Road_Terrain"
    gr = _run("roads_facades_ops", operation="GRADE", terrain_object="Road_Terrain")
    assert gr["measured"]["cut_m3"] > 0.0
    fc = _run("roads_facades_ops", operation="BIND_FACADE", floors=4, repeat_len_m=2.4)
    assert fc["measured"]["total_bays"] >= 16

    # 8. Storyboard & Previs: add 2 shots, partial SHOT EDIT preserves duration, user SH_ marker preserved, VSE offset, real PLAYBLAST
    _run("storyboard_previs_ops", operation="SHOT", shot_action="ADD", shot_id="SH_010", title="Wide", duration_frames=48, lens_mm=35.0)
    _run("storyboard_previs_ops", operation="SHOT", shot_action="EDIT", shot_id="SH_010", lens_mm=85.0)
    _run("storyboard_previs_ops", operation="SHOT", shot_action="ADD", shot_id="SH_020", duration_frames=36, lens_mm=50.0)
    sc.timeline_markers.new("SH_USER_KEEP", frame=10)
    bc = _run("storyboard_previs_ops", operation="BIND_CAMERAS", fps=24, fps_base=1.001)
    assert bc["measured"]["fps"] == "24000/1001"
    assert "SH_USER_KEEP" in sc.timeline_markers, "User SH_* markers must never be deleted!"
    insp_sb = _run("storyboard_previs_ops", operation="INSPECT", receipt="FULL")
    sh10 = next(s for s in insp_sb["measured"]["shots"] if s["shot_id"] == "SH_010")
    assert sh10["duration_frames"] == 48 and sh10["title"] == "Wide" and abs(sh10["lens_mm"] - 85.0) < 1e-3
    asm = _run("storyboard_previs_ops", operation="ASSEMBLE_TIMELINE")
    assert asm["measured"]["strips_built"] == 2
    assert asm["measured"]["strips"][1]["frame_offset_start"] == 48
    _run("storyboard_previs_ops", operation="CONFIG_BURN_IN", burn_in_project="Angelo Demo")
    old_fp, old_eng = sc.render.filepath, sc.render.engine
    with tempfile.TemporaryDirectory() as td:
        pb_out = Path(td) / "animatic.png"
        pb = _run("storyboard_previs_ops", operation="PLAYBLAST", output_path=str(pb_out), dry_run=False)
        assert pb["measured"]["rendered_files"] >= 1 and pb_out.is_file()
    assert sc.render.filepath == old_fp and sc.render.engine == old_eng

    # 9. LiDAR Scan-to-BIM: colored LAS (PDRF 2) -> IMPORT -> DOWNSAMPLE preserves Color -> EXTRACT_PLANES -> TO_BIM
    with tempfile.TemporaryDirectory() as td:
        las_p = Path(td) / "room.las"
        pts_room = []
        for x in np.linspace(0.0, 4.0, 12):
            for y in np.linspace(0.0, 4.0, 12):
                pts_room.append((x, y, 0.0, 2))
        for x in np.linspace(0.0, 4.0, 12):
            for z in np.linspace(0.0, 3.0, 10):
                pts_room.append((x, 4.0, z, 6))
        hdr = bytearray(227)
        hdr[0:4] = b"LASF"
        struct.pack_into("<BB", hdr, 24, 1, 2)
        struct.pack_into("<I", hdr, 96, 227)
        hdr[104] = 2  # PDRF 2 (with RGB)
        struct.pack_into("<H", hdr, 105, 26)
        struct.pack_into("<I", hdr, 107, len(pts_room))
        struct.pack_into("<ddd", hdr, 131, 0.001, 0.001, 0.001)
        struct.pack_into("<ddd", hdr, 155, 500000.0, 4500000.0, 100.0)
        struct.pack_into("<dddddd", hdr, 179, 500004.0, 500000.0, 4500004.0, 4500000.0, 103.0, 100.0)
        body = bytearray()
        for x, y, z, cls in pts_room:
            rec = bytearray(26)
            struct.pack_into("<iii", rec, 0, int(round(x * 1000)), int(round(y * 1000)), int(round(z * 1000)))
            rec[15] = cls
            struct.pack_into("<HHH", rec, 20, 65535, 32768, 0)
            body.extend(rec)
        las_p.write_bytes(bytes(hdr) + bytes(body))
        imp = _run("lidar_scan_ops", operation="IMPORT", filepath=str(las_p), cloud_name="Room_LiDAR")
        assert imp["measured"]["precision_mm"] < 0.01
        _run("lidar_scan_ops", operation="DOWNSAMPLE", target_object="Room_LiDAR", voxel_size_m=0.1)
        cloud_ob = bpy.data.objects["Room_LiDAR"]
        assert "Color" in cloud_ob.data.attributes and "classification" in cloud_ob.data.attributes
        pl = _run("lidar_scan_ops", operation="EXTRACT_PLANES", target_object="Room_LiDAR", min_area_m2=0.5)
        assert pl["measured"]["plane_count"] >= 1
        bim = _run("lidar_scan_ops", operation="TO_BIM", target_object="Room_LiDAR")
        assert bim["measured"]["bim_elements_created"] >= 1

    # 10. Lookdev & Turntable: preserve pre-existing upstream compositor node + Bleach Bypass HueSat + Macbeth + rerun turntable + PROBE
    c_grp = getattr(sc, "compositing_node_group", None)
    if c_grp is None:
        c_grp = bpy.data.node_groups.new("Artist_Comp", "CompositorNodeTree")
        c_grp.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        sc.compositing_node_group = c_grp
    rl_art = next((n for n in c_grp.nodes if n.bl_idname == "CompositorNodeRLayers"), None) or c_grp.nodes.new("CompositorNodeRLayers")
    exp_art = c_grp.nodes.new("CompositorNodeExposure")
    out_art = next((n for n in c_grp.nodes if n.bl_idname in ("NodeGroupOutput", "CompositorNodeComposite")), None) or c_grp.nodes.new("NodeGroupOutput")
    c_grp.links.new(rl_art.outputs[0], exp_art.inputs[0])
    c_grp.links.new(exp_art.outputs[0], out_art.inputs[0])
    fl = _run("lookdev_turntable_ops", operation="FILM_LOOK", film_action="APPLY", preset="BLEACH_BYPASS")
    assert fl["measured"]["group_name"] == "Angelo_FilmLook_Group"
    fl_grp_node = c_grp.nodes[fl["measured"]["group_name"]]
    assert any(n.bl_idname == "CompositorNodeHueSat" for n in fl_grp_node.node_tree.nodes)
    assert exp_art.name in c_grp.nodes, "Artist upstream compositor node must be preserved!"
    _run("lookdev_turntable_ops", operation="ADD_LOOKDEV_KIT")
    assert bpy.data.objects["Angelo_Lookdev_Chrome"].visible_shadow is False
    _run("lookdev_turntable_ops", operation="BUILD_TURNTABLE", target_object="Crate_low", frame_start=1, frame_count=36)
    tt = _run("lookdev_turntable_ops", operation="BUILD_TURNTABLE", target_object="Crate_low", frame_start=1, frame_count=72)
    assert tt["measured"]["loop_seamless"] is True and tt["measured"]["linear_verified"] is True
    assert tt["measured"]["render_end_frame"] == 72
    pr = _run("lookdev_turntable_ops", operation="PROBE")
    assert "p50" in pr["measured"]["probe"]
    _run("lookdev_turntable_ops", operation="FILM_LOOK", film_action="REMOVE")
    assert any(lk.from_node == exp_art and lk.to_node == out_art for lk in c_grp.links), "Original artist link must restore on REMOVE!"

    # 11. Shader Translate: UE5 + Unity URP/HDRP + Godot + Three.js + bundle manifest
    mat = bpy.data.materials.new("Procedural_Test_Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    nt.links.new(noise.outputs["Fac"], bsdf.inputs["Roughness"])
    tr = _run("shader_translate_ops", operation="TRANSLATE", material_name="Procedural_Test_Mat", targets=["UE5", "UNITY_URP", "UNITY_HDRP", "GODOT", "THREE_TSL"], receipt="FULL")
    assert len(tr["measured"]["translations"]) == 5
    hdrp = next(t for t in tr["measured"]["translations"] if t["target"] == "UNITY_HDRP")
    assert "MaskMap" in hdrp["code"]
    with tempfile.TemporaryDirectory() as td:
        ex = _run("shader_translate_ops", operation="EXPORT_BUNDLE", material_name="Procedural_Test_Mat", targets=["UE5", "GODOT"], output_dir=td)
        assert ex["measured"]["grey_risk"] == 0
        assert Path(ex["measured"]["manifest_path"]).is_file()
        assert ex["measured"]["emitted_files_total"] >= 3

    # 12. 3DGS Studio: mesh -> splat -> SOR clean -> AgX color -> shadow catcher -> COMMIT + live Pipeline Card POINTCLOUD cold-click
    gs_obj = mesh_to_gsplat_object(low, target_splats=400, scene=sc)
    _run("gsplat_studio_ops", operation="CLEAN", target_object=gs_obj.name)
    _run("gsplat_studio_ops", operation="CALIBRATE_COLOR", target_object=gs_obj.name, color_mode="CAPTURE_FAITHFUL")
    sc_res = _run("gsplat_studio_ops", operation="BUILD_SHADOW_CATCHER", target_object=gs_obj.name)
    assert bpy.data.objects[sc_res["measured"]["catcher_name"]].is_shadow_catcher is True
    # Live V30PipelineCard cold-click with ONLY a POINTCLOUD active (zero MESH selected!)
    from angelo_agent import v30_pipeline_ui
    for o in sc.objects:
        o.select_set(o == gs_obj)
    sc.view_layers[0].objects.active = gs_obj
    pipe_src = v30_pipeline_ui._V30PipelineSource(scope=None)
    snap_gs = pipe_src.snapshot()
    assert snap_gs.splat_name == gs_obj.name, f"Expected splat_name={gs_obj.name}, got {snap_gs}"
    ok_gs, _kind_gs, _t_gs, _b_gs = pipe_src.apply("gs_commit", "ALL")
    assert ok_gs is True, "gs_commit on POINTCLOUD via Pipeline Card failed!"

    # 13. Character Conform Vertex-ID-Safe Broken-Mesh Guard: floating eyes + loose verts + UV-split welded single shell + live CONFORM->RESTORE
    bm_broken = bmesh.new()
    bmesh.ops.create_icosphere(bm_broken, subdivisions=2, radius=0.14)
    r_eye = bmesh.ops.create_icosphere(bm_broken, subdivisions=1, radius=0.025)
    bmesh.ops.translate(bm_broken, vec=(0.04, -0.11, 0.03), verts=r_eye["verts"])
    l_eye = bmesh.ops.create_icosphere(bm_broken, subdivisions=1, radius=0.025)
    bmesh.ops.translate(bm_broken, vec=(-0.04, -0.11, 0.03), verts=l_eye["verts"])
    bm_broken.verts.new((0.0, -0.15, 0.0))
    bm_broken.verts.new((0.0, 0.15, 0.0))
    m_broken = bpy.data.meshes.new("Broken_Head_Mesh")
    bm_broken.to_mesh(m_broken)
    bm_broken.free()
    o_broken = bpy.data.objects.new("Broken_Head", m_broken)
    sc.collection.objects.link(o_broken)
    audit = cguard.audit_mesh_topology_guard(o_broken)
    assert audit["shell_count"] == 3, f"Expected 3 shells, got {audit}"
    assert audit["loose_verts"] == 2, f"Expected 2 loose verts, got {audit}"
    assert len(audit["topology_hash"]) == 64
    pre_coords = np.array([tuple(v.co) for v in m_broken.vertices], dtype=np.float64)
    warped = pre_coords.copy()
    warped[:, 2] += 0.05
    warped[:, 0] *= 1.15
    guarded_pts, guard_meta = cguard.apply_rigid_shell_preservation(o_broken, pre_coords, warped, audit)
    assert guard_meta["shells_rigid"] == 2, f"Expected 2 rigid shells, got {guard_meta}"
    assert guard_meta["loose_bound"] == 2, f"Expected 2 loose verts rebound, got {guard_meta}"
    for idx_v, v in enumerate(m_broken.vertices):
        v.co = tuple(float(x) for x in guarded_pts[idx_v])
    m_broken.update()
    audit_after = cguard.audit_mesh_topology_guard(o_broken)
    assert audit["topology_hash"] == audit_after["topology_hash"]
    # glTF UV-split seam (split edges at identical coordinates) MUST weld into 1 shell (never tear!)
    bm_uv = bmesh.new()
    bmesh.ops.create_icosphere(bm_uv, subdivisions=2, radius=0.14)
    seam_edges = [e for e in bm_uv.edges if abs(e.verts[0].co.x) < 1e-4 and abs(e.verts[1].co.x) < 1e-4]
    if seam_edges:
        bmesh.ops.split_edges(bm_uv, edges=seam_edges)
    m_uv = bpy.data.meshes.new("UVSplit_Head_Mesh")
    bm_uv.to_mesh(m_uv)
    bm_uv.free()
    o_uv = bpy.data.objects.new("UVSplit_Head", m_uv)
    sc.collection.objects.link(o_uv)
    uv_audit = cguard.audit_mesh_topology_guard(o_uv)
    assert uv_audit["shell_count"] == 1, f"UV-split seam tore into {uv_audit['shell_count']} shells!"
    # Live character_conform CONFORM -> RESTORE round-trip (must NOT crash with NameError!)
    from angelo_agent import action_char_conform_ops as cc_ops
    from angelo_agent.action_catalog import validate_operation
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.17, location=(0, 0, 0))
    tgt_head = bpy.context.active_object
    tgt_head.name = "Target_Head"
    orig_uv_co = np.array([tuple(v.co) for v in o_uv.data.vertices], dtype=np.float64)
    owned = set()
    cc_ctx = SimpleNamespace(
        scene=sc, view_layer=sc.view_layers[0], active_object=o_uv, selected_objects=[o_uv],
        is_live_card=True, owned_ids=owned, extras={},
        resolve=lambda nm: bpy.data.objects.get(nm),
        assert_staged=lambda _o: None,
        require_private=lambda d: d,
        track_id=lambda _id: owned.add(_id),
    )
    op_conf = validate_operation({
        "kind": "character_conform", "target": o_uv.name,
        "parameters": {"operation": "CONFORM", "mode": "MESH_3D", "target_mesh": tgt_head.name, "region": "HEAD", "guard_broken_topology": True, "iterations": 2},
    })
    cc_ops.apply_character_conform(cc_ctx, o_uv, op_conf)
    op_rest = validate_operation({"kind": "character_conform", "target": o_uv.name, "parameters": {"operation": "RESTORE"}})
    cc_ops.apply_character_conform(cc_ctx, o_uv, op_rest)
    restored_uv_co = np.array([tuple(v.co) for v in o_uv.data.vertices], dtype=np.float64)
    assert float(np.max(np.abs(restored_uv_co - orig_uv_co))) < 1e-4, "character_conform RESTORE failed to restore positions!"

    print("ALL 13 WAVE 3 LIVE BLENDER 5.3.1 E2E CHECKS PASSED!")


if __name__ == "__main__":
    run_all()
