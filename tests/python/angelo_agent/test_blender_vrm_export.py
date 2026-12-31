# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3.1 end-to-end test suite for VRM 1.0, VRM 0.x, VRMA, and engine_export VRM routes.

Background, local only; writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT_ADDONS = str(HERE.parents[2] / "scripts/addons_core")
sys.path.insert(0, CHECKOUT_ADDONS)

import json  # noqa: E402
import math  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

from angelo_agent import (  # noqa: E402
    engine_export,
    engine_export_card,
    engine_export_files,
    vrm_export,
    vrm_glb,
    vrm_humanoid,
    vrm_overlay,
    vrm_props,
    vrm_sandbox,
    vrm_spec,
    vrm_spring_bake,
    vrm_ui,
    vrm_verify,
    vrm_vrma_import,
)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-vrm-export-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="angelo-vrm-e2e-")).resolve()
checks, details = {}, {}


def _ensure_registered():
    if not hasattr(bpy.types.Armature, "angelo_vrm"):
        vrm_props.register()
    if not hasattr(bpy.types, "ANGELO_OT_export_vrm"):
        vrm_ui.register()


def _build_full_vrm_character(facing_plus_y=False):
    """Build a 55-bone humanoid armature + hair springs + twist constraint + anime toon body + unlit lashes +
    ARKit shape keys + bone-parented glasses + PNG thumbnail image."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()
    scene = bpy.context.scene
    sign_y = 1.0 if facing_plus_y else -1.0

    arm_data = bpy.data.armatures.new("HeroRig")
    arm_obj = bpy.data.objects.new("HeroRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")

    eb = arm_data.edit_bones

    def add_bone(name, head, tail, parent=None, roll=0.0):
        b = eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.roll = roll
        if parent:
            b.parent = eb[parent]
        return b

    # Core torso & head (non-zero roll to verify bone normalization).
    add_bone("hips", (0.0, 0.0, 0.92), (0.0, 0.0, 1.04), None, roll=0.35)
    add_bone("spine", (0.0, 0.0, 1.04), (0.0, 0.0, 1.18), "hips", roll=-0.2)
    add_bone("chest", (0.0, 0.0, 1.18), (0.0, 0.0, 1.32), "spine")
    add_bone("upperChest", (0.0, 0.0, 1.32), (0.0, 0.0, 1.44), "chest")
    add_bone("neck", (0.0, 0.0, 1.44), (0.0, 0.0, 1.52), "upperChest")
    add_bone("head", (0.0, 0.0, 1.52), (0.0, 0.0, 1.72), "neck")
    add_bone("jaw", (0.0, sign_y * 0.03, 1.56), (0.0, sign_y * 0.09, 1.54), "head")
    add_bone("leftEye", (0.032, sign_y * 0.07, 1.63), (0.032, sign_y * 0.11, 1.63), "head")
    add_bone("rightEye", (-0.032, sign_y * 0.07, 1.63), (-0.032, sign_y * 0.11, 1.63), "head")

    # Hair spring bone chains (1 multi-bone chain + 1 single leaf bone chain to test synthetic tail injection!).
    add_bone("Hair_Back_01", (0.0, -sign_y * 0.08, 1.64), (0.0, -sign_y * 0.12, 1.48), "head")
    add_bone("Hair_Back_02", (0.0, -sign_y * 0.12, 1.48), (0.0, -sign_y * 0.14, 1.32), "Hair_Back_01")
    add_bone("Hair_Ahoge_01", (0.0, 0.0, 1.72), (0.0, -sign_y * 0.02, 1.84), "head")

    # Arms, twist helper, and all 30 finger bones.
    for side, sx in (("left", 1.0), ("right", -1.0)):
        add_bone(f"{side}Shoulder", (sx * 0.04, 0.0, 1.40), (sx * 0.14, 0.0, 1.40), "upperChest")
        add_bone(f"{side}UpperArm", (sx * 0.14, 0.0, 1.40), (sx * 0.42, 0.0, 1.40), f"{side}Shoulder", roll=0.25)
        add_bone(f"{side}LowerArm", (sx * 0.42, 0.0, 1.40), (sx * 0.68, 0.0, 1.40), f"{side}UpperArm")
        add_bone(f"{side}Hand", (sx * 0.68, 0.0, 1.40), (sx * 0.78, 0.0, 1.40), f"{side}LowerArm")
        # Fingers (thumb + 4 fingers)
        add_bone(f"{side}ThumbMetacarpal", (sx * 0.70, sign_y * 0.02, 1.39), (sx * 0.73, sign_y * 0.04, 1.39), f"{side}Hand")
        add_bone(f"{side}ThumbProximal", (sx * 0.73, sign_y * 0.04, 1.39), (sx * 0.76, sign_y * 0.06, 1.39), f"{side}ThumbMetacarpal")
        add_bone(f"{side}ThumbDistal", (sx * 0.76, sign_y * 0.06, 1.39), (sx * 0.79, sign_y * 0.07, 1.39), f"{side}ThumbProximal")
        for fi, fname in enumerate(("Index", "Middle", "Ring", "Little")):
            fy = sign_y * (0.025 - fi * 0.015)
            add_bone(f"{side}{fname}Proximal", (sx * 0.78, fy, 1.40), (sx * 0.81, fy, 1.40), f"{side}Hand")
            add_bone(f"{side}{fname}Intermediate", (sx * 0.81, fy, 1.40), (sx * 0.835, fy, 1.40), f"{side}{fname}Proximal")
            add_bone(f"{side}{fname}Distal", (sx * 0.835, fy, 1.40), (sx * 0.855, fy, 1.40), f"{side}{fname}Intermediate")

        # Legs
        add_bone(f"{side}UpperLeg", (sx * 0.09, 0.0, 0.90), (sx * 0.09, 0.0, 0.48), "hips")
        add_bone(f"{side}LowerLeg", (sx * 0.09, 0.0, 0.48), (sx * 0.09, 0.0, 0.08), f"{side}UpperLeg")
        add_bone(f"{side}Foot", (sx * 0.09, 0.0, 0.08), (sx * 0.09, sign_y * 0.12, 0.02), f"{side}LowerLeg")
        add_bone(f"{side}Toes", (sx * 0.09, sign_y * 0.12, 0.02), (sx * 0.09, sign_y * 0.20, 0.02), f"{side}Foot")

    # Forearm twist helper bone for VRMC_node_constraint test.
    add_bone("ForearmTwist_L", (0.55, 0.0, 1.40), (0.64, 0.0, 1.40), "leftLowerArm")

    bpy.ops.object.mode_set(mode="POSE")
    con = arm_obj.pose.bones["ForearmTwist_L"].constraints.new("COPY_ROTATION")
    con.target = arm_obj
    con.subtarget = "leftHand"
    con.use_x = False
    con.use_y = True
    con.use_z = False
    con.influence = 0.5
    bpy.ops.object.mode_set(mode="OBJECT")

    # Build skinned character Body+Face mesh with UV map, 2 materials (Anime Toon + Unlit Lashes), and ARKit shape keys.
    me = bpy.data.meshes.new("AvatarBody")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.22, matrix=Vector((0, 0, 1.35)).to_track_quat('Z', 'Y').to_matrix().to_4x4())
    for v in bm.verts:
        v.co.z = v.co.z * 3.0 + 0.95
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for face in bm.faces:
        for loop in face.loops:
            loop[uv_layer].uv = (0.5 + loop.vert.co.x, 0.5 + loop.vert.co.z * 0.5)
    bm.to_mesh(me)
    bm.free()

    body = bpy.data.objects.new("AvatarBody", me)
    scene.collection.objects.link(body)
    body.parent = arm_obj
    mod = body.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj

    # Assign skinning weights across hips, spine, head.
    vg_hips = body.vertex_groups.new(name="hips")
    vg_spine = body.vertex_groups.new(name="spine")
    vg_head = body.vertex_groups.new(name="head")
    for v in me.vertices:
        if v.co.z > 1.48:
            vg_head.add([v.index], 1.0, "REPLACE")
        elif v.co.z > 1.05:
            vg_spine.add([v.index], 0.8, "REPLACE")
            vg_hips.add([v.index], 0.2, "REPLACE")
        else:
            vg_hips.add([v.index], 1.0, "REPLACE")

    # Material 0: Non-PBR Angelo Anime Toon style (ShaderNodeShaderToRGB + ColorRamp + Image texture) to test bridge!
    tex_img = bpy.data.images.new("SkinAlbedo", width=16, height=16, alpha=True)
    tex_img.pixels[:] = [0.96, 0.82, 0.76, 1.0] * (16 * 16)
    tex_img.pack()

    mat_toon = bpy.data.materials.new("AnimeSkinToon")
    mat_toon.use_nodes = True
    nt = mat_toon.node_tree
    nt.nodes.clear()
    n_out = nt.nodes.new("ShaderNodeOutputMaterial")
    n_diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    n_s2rgb = nt.nodes.new("ShaderNodeShaderToRGB")
    n_ramp = nt.nodes.new("ShaderNodeValToRGB")
    n_ramp.color_ramp.elements[0].color = (0.72, 0.52, 0.50, 1.0)
    n_ramp.color_ramp.elements[1].color = (0.98, 0.85, 0.80, 1.0)
    n_tex = nt.nodes.new("ShaderNodeTexImage")
    n_tex.image = tex_img
    nt.links.new(n_tex.outputs["Color"], n_diff.inputs["Color"])
    nt.links.new(n_diff.outputs["BSDF"], n_s2rgb.inputs["Shader"])
    nt.links.new(n_s2rgb.outputs["Color"], n_ramp.inputs["Fac"])
    nt.links.new(n_ramp.outputs["Color"], n_out.inputs["Surface"])

    # Material 1: Unlit Emissive material (Lashes) -> KHR_materials_unlit!
    mat_unlit = bpy.data.materials.new("EyeLashes")
    mat_unlit.use_nodes = True
    nt2 = mat_unlit.node_tree
    nt2.nodes.clear()
    o2 = nt2.nodes.new("ShaderNodeOutputMaterial")
    em2 = nt2.nodes.new("ShaderNodeEmission")
    em2.inputs["Color"].default_value = (0.05, 0.04, 0.06, 1.0)
    nt2.links.new(em2.outputs["Emission"], o2.inputs["Surface"])

    me.materials.append(mat_toon)
    me.materials.append(mat_unlit)
    for pi, p in enumerate(me.polygons):
        p.material_index = 1 if pi % 7 == 0 else 0

    # ARKit shape keys (plus deliberately non-zero rest value to test zeroing!).
    body.shape_key_add(name="Basis", from_mix=False)
    for sk_name, dz in (
        ("eyeBlinkLeft", -0.015), ("eyeBlinkRight", -0.015), ("jawOpen", -0.03),
        ("mouthSmileLeft", 0.02), ("mouthSmileRight", 0.02), ("cheekPuff", 0.025),
    ):
        sk = body.shape_key_add(name=sk_name, from_mix=False)
        for vi, pt in enumerate(sk.data):
            if me.vertices[vi].co.z > 1.48:
                pt.co.z += dz
    body.data.shape_keys.key_blocks["jawOpen"].value = 0.25  # Non-zero at rest in scene!

    # Bone-parented rigid prop (Glasses parented to head bone).
    g_me = bpy.data.meshes.new("Glasses")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.14)
    uv_g = bm.loops.layers.uv.new("UVMap")
    for face in bm.faces:
        for loop in face.loops:
            loop[uv_g].uv = (0.5, 0.5)
    bm.to_mesh(g_me)
    bm.free()
    g_me.materials.append(mat_unlit)
    glasses = bpy.data.objects.new("Glasses", g_me)
    scene.collection.objects.link(glasses)
    glasses.parent = arm_obj
    glasses.parent_type = "BONE"
    glasses.parent_bone = "head"
    glasses.location = (0.0, sign_y * 0.08, 0.0)

    # Thumbnail image (packed PNG).
    thumb = bpy.data.images.new("AvatarThumb", width=32, height=32, alpha=True)
    thumb.pixels[:] = [0.25, 0.55, 0.90, 1.0] * (32 * 32)
    thumb.pack()

    return arm_obj, body, glasses, mat_toon, thumb


def case(fn):
    try:
        checks[fn.__name__] = bool(fn())
    except Exception:  # noqa: BLE001
        checks[fn.__name__] = False
        details[fn.__name__] = traceback.format_exc()[-2000:]
    return fn


@case
def test_auto_setup_validate_and_vrm1_export_roundtrip():
    arm, body, glasses, mat_toon, thumb = _build_full_vrm_character(facing_plus_y=False)
    cfg = arm.data.angelo_vrm
    cfg.model_name = "Angelo Hero"
    cfg.authors = "Hyperbond QA"
    cfg.thumbnail = thumb

    setup_report = vrm_export.auto_setup_vrm(bpy.context, arm, include_arkit_custom=True)
    assert setup_report["valid"], setup_report
    val_report = vrm_export.validate_vrm(bpy.context, arm)
    assert val_report["valid"], val_report
    assert cfg.humanoid.hips == "hips" and cfg.humanoid.leftThumbMetacarpal == "leftThumbMetacarpal"

    # Snapshot scene state before export to guarantee ZERO scene mutation.
    before_toon_nodes = sorted(n.type for n in mat_toon.node_tree.nodes)
    before_pose_pos = arm.data.pose_position
    before_jaw_val = body.data.shape_keys.key_blocks["jawOpen"].value

    out_vrm1 = str(WORK / "hero_v1.vrm")
    report = vrm_export.export_vrm(
        bpy.context.window_manager.windows[0], out_vrm1,
        spec_version="1.0", normalize_bones=True, auto_map=True,
        export_mtoon=True, export_springs=True, include_arkit_custom=True,
    )
    assert report["verified"] and report["verdict"] == "clean", report
    assert report["stats"]["humanoid_bones"] == 55, report["stats"]
    assert report["stats"]["mtoon_materials"] >= 1, report["stats"]
    assert report["stats"]["springs"] == 2, report["stats"]
    assert report["stats"]["constraints"] >= 1, report["stats"]

    # Verify zero scene mutation (toon bridge restored cleanly).
    assert sorted(n.type for n in mat_toon.node_tree.nodes) == before_toon_nodes
    assert arm.data.pose_position == before_pose_pos
    assert abs(body.data.shape_keys.key_blocks["jawOpen"].value - before_jaw_val) < 1e-6

    # Inspect raw GLB structure.
    doc, _ = vrm_glb.parse_glb(Path(out_vrm1).read_bytes())
    vrm1 = doc["extensions"]["VRMC_vrm"]
    assert "thumbnailImage" in vrm1["meta"]
    assert "cheekPuff" in vrm1["expressions"]["custom"]
    assert "happy" in vrm1["expressions"]["preset"]
    # Verify AnimeSkinToon (ShaderToRGB -> ColorRamp + TEX_IMAGE) preserved its albedo texture & shade color!
    skin_mat = next(m for m in doc["materials"] if m["name"] == "AnimeSkinToon")
    assert "baseColorTexture" in skin_mat["pbrMetallicRoughness"], skin_mat
    skin_mtoon = skin_mat["extensions"]["VRMC_materials_mtoon"]
    assert abs(skin_mtoon["shadeColorFactor"][0] - 0.72) < 0.05, skin_mtoon
    assert "shadeMultiplyTexture" in skin_mtoon

    # Also verify Blender 5.3 AngeloNPRStylized dual-output material extraction & lossless bridge restore!
    from angelo_agent import anime_char_shaders, vrm_materials
    npr_mat = anime_char_shaders.build_toon_material(
        None, "NprHeroSkin", [0.95, 0.78, 0.70, 1.0], shadow_color=[0.55, 0.36, 0.44, 1.0], rim_strength=0.35,
    )
    npr_cfg = vrm_materials.extract_material_mtoon(npr_mat, {}, export_mtoon=True)
    assert npr_cfg["_bridge_needed"] is True, npr_cfg
    assert npr_cfg["baseColorFactor"][0] > npr_cfg["shadeColorFactor"][0] + 0.15, npr_cfg
    assert max(npr_cfg["parametricRimColorFactor"]) > 0.05, npr_cfg
    before_outputs = sorted(
        (n.target, n.inputs["Surface"].links[0].from_node.type if n.inputs["Surface"].is_linked else None)
        for n in npr_mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"
    )
    dummy_me = bpy.data.meshes.new("NprDummy")
    dummy_me.materials.append(npr_mat)
    dummy_obj = bpy.data.objects.new("NprDummy", dummy_me)
    with vrm_materials.bridged_toon_materials([dummy_obj], {npr_mat.name: npr_cfg}):
        mid_outputs = [
            n.inputs["Surface"].links[0].from_node.type
            for n in npr_mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.inputs["Surface"].is_linked
        ]
        assert mid_outputs and all(t == "BSDF_PRINCIPLED" for t in mid_outputs), mid_outputs
    after_outputs = sorted(
        (n.target, n.inputs["Surface"].links[0].from_node.type if n.inputs["Surface"].is_linked else None)
        for n in npr_mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"
    )
    assert after_outputs == before_outputs, (before_outputs, after_outputs)
    bpy.data.objects.remove(dummy_obj, do_unlink=True)
    bpy.data.meshes.remove(dummy_me, do_unlink=True)
    bpy.data.materials.remove(npr_mat, do_unlink=True)
    # Verify ForearmTwist_L roll constraint mapped horizontal bone axis to glTF rollAxis == "X"!
    twist_nd = next(n for n in doc["nodes"] if n.get("name") == "ForearmTwist_L")
    assert twist_nd["extensions"]["VRMC_node_constraint"]["constraint"]["roll"]["rollAxis"] == "X", twist_nd
    # Verify hips joint has zero local rotation after normalization.
    hips_node = doc["nodes"][vrm1["humanoid"]["humanBones"]["hips"]["node"]]
    assert "rotation" not in hips_node, hips_node
    # Verify rest morph weights reset to 0.0.
    for m in doc["meshes"]:
        if "weights" in m:
            assert all(abs(w) < 1e-6 for w in m["weights"]), m["weights"]

    # Re-import written .vrm via Blender's official glTF importer to prove round-trip geometry/rig integrity!
    tmp_glb = str(WORK / "hero_v1_reimport.glb")
    shutil.copy2(out_vrm1, tmp_glb)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    res = bpy.ops.import_scene.gltf(filepath=tmp_glb)
    assert "FINISHED" in res
    imported_arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    imported_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    assert len(imported_arms) == 1 and len(imported_meshes) >= 2
    assert any(o.data.shape_keys and "jawOpen" in o.data.shape_keys.key_blocks for o in imported_meshes)
    return True


@case
def test_vrm0_export_and_reimport():
    arm, body, _glasses, _mat_toon, thumb = _build_full_vrm_character(facing_plus_y=False)
    arm.data.angelo_vrm.model_name = "Angelo Hero V0"
    arm.data.angelo_vrm.authors = "Hyperbond QA"
    arm.data.angelo_vrm.thumbnail = thumb
    vrm_export.auto_setup_vrm(bpy.context, arm, include_arkit_custom=False)

    out_vrm0 = str(WORK / "hero_v0.vrm")
    report = vrm_export.export_vrm(
        bpy.context.window_manager.windows[0], out_vrm0,
        spec_version="0.0", normalize_bones=True, auto_map=True,
        export_mtoon=True, export_springs=True,
    )
    assert report["verified"] and report["verdict"] == "clean", report
    assert report["spec_version"] == "0.0"

    doc, _ = vrm_glb.parse_glb(Path(out_vrm0).read_bytes())
    vrm0 = doc["extensions"]["VRM"]
    assert vrm0["specVersion"] == "0.0"
    assert "texture" in vrm0["meta"]
    bone_names = {b["bone"] for b in vrm0["humanoid"]["humanBones"]}
    assert "leftThumbIntermediate" in bone_names and "leftThumbMetacarpal" not in bone_names
    assert any(mp["shader"] == "VRM/MToon" for mp in vrm0["materialProperties"])
    assert any(mp["shader"] == "VRM/UnlitTexture" for mp in vrm0["materialProperties"])

    # Round-trip re-import via glTF importer.
    tmp_glb = str(WORK / "hero_v0_reimport.glb")
    shutil.copy2(out_vrm0, tmp_glb)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assert "FINISHED" in bpy.ops.import_scene.gltf(filepath=tmp_glb)
    assert any(o.type == "ARMATURE" for o in bpy.data.objects)
    return True


@case
def test_reversed_character_auto_orientation_and_vrma():
    # Character facing +Y instead of standard Blender -Y: VRM 1.0 must auto-flip 180 deg around Y!
    arm, _body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=True)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    out_flipped = str(WORK / "flipped_v1.vrm")
    rep = vrm_export.export_vrm(bpy.context.window_manager.windows[0], out_flipped, spec_version="1.0")
    assert rep["verified"] and rep["verdict"] == "clean", rep
    doc, _ = vrm_glb.parse_glb(Path(out_flipped).read_bytes())
    # Verify jaw/eye sit on +Z side (canonical VRM 1.0 forward) relative to head!
    hb = doc["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]
    world, _ = vrm_glb.compute_world_matrices(doc)
    head_z = world[hb["head"]["node"]][2][3]
    eye_z = world[hb["leftEye"]["node"]][2][3]
    assert eye_z > head_z + 0.01, f"Expected eye +Z in front of head after flip: eye_z={eye_z}, head_z={head_z}"

    # Keyframe a short arm wave and export VRMA (.vrma).
    bpy.context.scene.frame_start = 1
    bpy.context.scene.frame_end = 10
    pb = arm.pose.bones["leftUpperArm"]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (0.0, 0.0, 0.0)
    pb.keyframe_insert(data_path="rotation_euler", frame=1)
    pb.rotation_euler = (0.0, 0.0, 0.8)
    pb.keyframe_insert(data_path="rotation_euler", frame=10)

    out_vrma = str(WORK / "wave.vrma")
    vrma_rep = vrm_export.export_vrma(bpy.context.window_manager.windows[0], out_vrma, armature=arm)
    assert vrma_rep["verified"] and vrma_rep["verdict"] == "clean", vrma_rep
    assert vrma_rep["stats"]["animations"] >= 1
    vrma_doc, _ = vrm_glb.parse_glb(Path(out_vrma).read_bytes())
    vrma_bones = vrma_doc["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"]
    assert "leftEye" not in vrma_bones and "rightEye" not in vrma_bones and "hips" in vrma_bones
    return True


@case
def test_engine_export_vrm_witness_and_operators():
    arm, _body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    win = bpy.context.window_manager.windows[0]

    # Route 1: engine_export.export with _readback_receipt (proves witness_readback SHA-256 digest works!).
    for fmt in ("VRM", "VRM0"):
        scratch = WORK / f"agent_{fmt.lower()}.vrm"
        with engine_export_files._readback_receipt(scratch) as receipt:
            rep = engine_export.export(win, str(scratch), {"target": "UNITY", "format": fmt, "selection_only": False})
            assert receipt.started and receipt.digest is not None and len(receipt.digest) == 32
        assert rep["verified"] and rep["verdict"] == "clean" and rep["format"] == fmt
        agent_res = engine_export.for_agent(rep)
        assert "note" in agent_res and agent_res["verified"] is True
        card = engine_export_card.from_step(dict(agent_res, output=f"engine/avatar_{fmt}.vrm"), None)
        assert card is not None and "VRM" in card._publication_text()

    # Route 2: Direct bpy.ops.angelo.export_vrm operator execution.
    op_out = str(WORK / "op_test.vrm")
    assert "FINISHED" in bpy.ops.angelo.export_vrm(filepath=op_out, spec_version="1.0")
    rb = vrm_verify.verify_vrm_file(op_out, expected_version="1.0")
    assert rb["verified"] and rb["verdict"] == "clean", rb
    return True


@case
def test_translated_armature_rigid_child_external_thumb_and_bake_pose():
    arm, body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=False)
    arm.location = (2.0, 0.0, 0.0)
    # Add a rigid prop directly parented to the Armature object (not bone-parented!).
    prop_me = bpy.data.meshes.new("ArmProp")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.1)
    uv_p = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for lp in f.loops:
            lp[uv_p].uv = (0.5, 0.5)
    bm.to_mesh(prop_me)
    bm.free()
    prop_obj = bpy.data.objects.new("ArmProp", prop_me)
    bpy.context.scene.collection.objects.link(prop_obj)
    prop_obj.parent = arm
    prop_obj.location = (0.0, 0.0, 1.0)

    # Save an external (non-packed) PNG thumbnail on disk and assign it.
    ext_png = WORK / "ext_thumb.png"
    ext_png.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    ext_img = bpy.data.images.load(str(ext_png))
    arm.data.angelo_vrm.thumbnail = ext_img
    vrm_export.auto_setup_vrm(bpy.context, arm)
    win = bpy.context.window_manager.windows[0]

    # 1. Rest pose export: skinned body center X stays near 2.0 (NOT double-transformed to 4.0!) and rigid prop stays X=2.0.
    out_rest = str(WORK / "translated_rest.vrm")
    rep = vrm_export.export_vrm(win, out_rest, spec_version="1.0", normalize_bones=True)
    assert rep["verified"] and rep["verdict"] == "clean", rep
    doc, bin_data = vrm_glb.parse_glb(Path(out_rest).read_bytes())
    assert "thumbnailImage" in doc["extensions"]["VRMC_vrm"]["meta"]
    body_mi = next(n["mesh"] for n in doc["nodes"] if n.get("name") == "AvatarBody")
    verts = vrm_glb.read_accessor_floats(doc, bin_data, doc["meshes"][body_mi]["primitives"][0]["attributes"]["POSITION"])
    avg_x = sum(v[0] for v in verts) / len(verts)
    assert abs(avg_x - 2.0) < 0.2, f"Skinned mesh double-transformed! avg_x={avg_x}"
    worlds, _ = vrm_glb.compute_world_matrices(doc)
    prop_ni = next(i for i, n in enumerate(doc["nodes"]) if n.get("name") == "ArmProp")
    assert abs(worlds[prop_ni][0][3] - 2.0) < 0.05, f"Rigid armature child lost transform! x={worlds[prop_ni][0][3]}"
    hand_ni = doc["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]["leftHand"]["node"]
    hand_rest_pos = (worlds[hand_ni][0][3], worlds[hand_ni][1][3], worlds[hand_ni][2][3])

    # 2. Bake Current Pose export: raise leftUpperArm in Pose Mode and verify baked hand position shifts!
    pb = arm.pose.bones["leftUpperArm"]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (0.0, 0.0, 0.9)
    bpy.context.view_layer.update()
    out_posed = str(WORK / "translated_posed.vrm")
    rep_p = vrm_export.export_vrm(win, out_posed, spec_version="1.0", normalize_bones=True, bake_pose=True)
    assert rep_p["verified"], rep_p
    doc_p, _ = vrm_glb.parse_glb(Path(out_posed).read_bytes())
    worlds_p, _ = vrm_glb.compute_world_matrices(doc_p)
    hand_ni_p = doc_p["extensions"]["VRMC_vrm"]["humanoid"]["humanBones"]["leftHand"]["node"]
    hand_posed_pos = (worlds_p[hand_ni_p][0][3], worlds_p[hand_ni_p][1][3], worlds_p[hand_ni_p][2][3])
    shift = math.dist(hand_posed_pos, hand_rest_pos)
    assert shift > 0.30, f"bake_pose=True did not move hand: {hand_rest_pos} vs {hand_posed_pos} (dist={shift})"
    return True


@case
def test_create_vrm_humanoid_starter_and_vrma_import_roundtrip():
    # 1. Create canonical 55-bone VRM Humanoid starter via operator on an empty scene.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()
    assert "FINISHED" in bpy.ops.angelo.vrm_create_humanoid(name="StarterVRM", height=1.70)
    starter = bpy.data.objects.get("StarterVRM")
    assert starter is not None and starter.type == "ARMATURE"
    assert len(starter.data.bones) == 55
    assert starter.data.angelo_vrm.humanoid.hips == "hips"
    assert starter.data.angelo_vrm.humanoid.leftIndexDistal == "leftIndexDistal"
    assert len(starter.data.angelo_vrm.colliders) >= 4
    val_rep = vrm_export.validate_vrm(bpy.context, starter)
    # Only warning/error allowed on an unskinned bare starter is vrm_no_meshes.
    non_mesh_errs = [f for f in val_rep["findings"] if f["severity"] == "error" and f["code"] != "vrm_no_meshes"]
    assert not non_mesh_errs, val_rep

    # 2. Export a .vrma clip from an animated rolled armature (with hips travel + arm raise),
    # then import it back onto the canonical VRM Humanoid starter AND into an empty scene!
    arm_src, _body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm_src)
    bpy.context.scene.frame_start = 1
    bpy.context.scene.frame_end = 10
    pb_arm = arm_src.pose.bones["leftUpperArm"]
    pb_arm.rotation_mode = "XYZ"
    pb_arm.rotation_euler = (0.0, 0.0, 0.0)
    pb_arm.keyframe_insert(data_path="rotation_euler", frame=1)
    pb_arm.rotation_euler = (0.0, 0.0, 0.85)
    pb_arm.keyframe_insert(data_path="rotation_euler", frame=10)
    pb_hips = arm_src.pose.bones["hips"]
    pb_hips.location = (0.0, 0.0, 0.0)
    pb_hips.keyframe_insert(data_path="location", frame=1)
    pb_hips.location = (0.0, 0.25, 0.0)
    pb_hips.keyframe_insert(data_path="location", frame=10)

    vrma_path = str(WORK / "roundtrip_wave.vrma")
    exp_rep = vrm_export.export_vrma(bpy.context.window_manager.windows[0], vrma_path, armature=arm_src)
    assert exp_rep["verified"] and exp_rep["verdict"] == "clean", exp_rep

    # Import onto empty scene -> auto-creates a 55-bone VRM Humanoid armature and keys Blender 5.3 Action/ChannelBag.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()
    assert "FINISHED" in bpy.ops.angelo.import_vrma(filepath=vrma_path, frame_start=1, create_armature_if_missing=True)
    imp_arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    assert imp_arm is not None and len(imp_arm.data.bones) == 55
    assert imp_arm.animation_data is not None and imp_arm.animation_data.action is not None
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    hand_f1 = (imp_arm.matrix_world @ imp_arm.pose.bones["leftHand"].head).copy()
    bpy.context.scene.frame_set(10)
    bpy.context.view_layer.update()
    hand_f10 = (imp_arm.matrix_world @ imp_arm.pose.bones["leftHand"].head).copy()
    assert (hand_f10 - hand_f1).length > 0.25, f"Imported VRMA did not animate arm: {hand_f1} -> {hand_f10}"
    return True


@case
def test_mtoon_import_roundtrip_and_live_viewport_shader():
    arm, body, _glasses, mat_toon, thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    # Configure rich custom MToon parameters + embedded matcap texture.
    mcfg = mat_toon.angelo_vrm_mtoon
    mcfg.use_custom = True
    mcfg.enabled = True
    mcfg.shade_color = (0.45, 0.32, 0.52)
    mcfg.shading_shift = -0.18
    mcfg.shading_toony = 0.92
    mcfg.gi_equalization = 0.75
    mcfg.rim_color = (0.85, 0.60, 0.40)
    mcfg.rim_fresnel_power = 4.0
    mcfg.outline_mode = "worldCoordinates"
    mcfg.outline_width = 0.0035
    mcfg.matcap_texture = thumb
    # Build live viewport MToon shader and verify dual EEVEE NPR + Cycles Toon outputs.
    bpy.context.view_layer.objects.active = body
    body.active_material_index = 0
    assert "FINISHED" in bpy.ops.angelo.vrm_make_mtoon()
    nt_nodes = mat_toon.node_tree.nodes
    assert any(n.type == "GROUP" and n.get("angelo_npr_stylized_group") for n in nt_nodes), "Expected AngeloNPRStylized group"
    assert any(n.type == "BSDF_TOON" for n in nt_nodes), "Expected Cycles Toon BSDF fallback"
    targets = {n.target for n in nt_nodes if n.type == "OUTPUT_MATERIAL"}
    assert "EEVEE" in targets and "CYCLES" in targets, targets

    win = bpy.context.window_manager.windows[0]
    vrm1_path = str(WORK / "mtoon_rt_v1.vrm")
    vrm0_path = str(WORK / "mtoon_rt_v0.vrm")
    assert vrm_export.export_vrm(win, vrm1_path, spec_version="1.0")["verified"]
    assert vrm_export.export_vrm(win, vrm0_path, spec_version="0.0")["verified"]

    # Re-import BOTH VRM 1.0 and VRM 0.x via angelo.import_vrm and verify lossless MToon hydration + live shader + clean re-export!
    for label, path in (("1.0", vrm1_path), ("0.0", vrm0_path)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _ensure_registered()
        assert "FINISHED" in bpy.ops.angelo.import_vrm(filepath=path, build_mtoon_shaders=True)
        imp_mat = bpy.data.materials.get("AnimeSkinToon")
        assert imp_mat is not None, f"Missing AnimeSkinToon after VRM {label} import"
        icfg = imp_mat.angelo_vrm_mtoon
        assert icfg.use_custom and icfg.enabled and not icfg.unlit, f"VRM {label} MToon not hydrated"
        assert abs(icfg.shade_color[0] - 0.45) < 0.03, (label, tuple(icfg.shade_color))
        assert abs(icfg.shading_shift - (-0.18)) < 0.03, (label, icfg.shading_shift)
        assert abs(icfg.shading_toony - 0.92) < 0.03, (label, icfg.shading_toony)
        assert abs(icfg.rim_color[0] - 0.85) < 0.03, (label, tuple(icfg.rim_color))
        assert icfg.outline_mode == "worldCoordinates", (label, icfg.outline_mode)
        assert abs(icfg.outline_width - 0.0035) < 0.0005, (label, icfg.outline_width)
        assert icfg.matcap_texture is not None and icfg.matcap_texture.packed_file is not None, f"VRM {label} matcap lost"
        assert icfg.matcap_texture.filepath == "", f"Temp path leaked into matcap image: {icfg.matcap_texture.filepath!r}"
        assert any(n.type == "GROUP" and n.get("angelo_npr_stylized_group") for n in imp_mat.node_tree.nodes)
        # Clean re-export proves zero path leaks and preserved MToon parameters!
        re_out = str(WORK / f"mtoon_reexport_{label}.vrm")
        re_rep = vrm_export.export_vrm(bpy.context.window_manager.windows[0], re_out, spec_version="1.0")
        assert re_rep["verified"] and re_rep["verdict"] == "clean", (label, re_rep)
    return True


@case
def test_expression_preview_gizmos_and_per_joint_springs():
    arm, body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    cfg = arm.data.angelo_vrm

    # 1. Live expression preview sliders drive shape keys and export guards rest morph weights!
    expr_happy = next((e for e in cfg.expressions if e.name == "happy"), None)
    assert expr_happy is not None and len(expr_happy.binds) > 0
    expr_happy.preview_weight = 0.75
    kb_smile = body.data.shape_keys.key_blocks.get(expr_happy.binds[0].shape_key)
    assert kb_smile is not None and kb_smile.value > 0.3, f"Preview slider did not drive shape key: {kb_smile.value}"

    out_guard = str(WORK / "preview_guard.vrm")
    rep_g = vrm_export.export_vrm(bpy.context.window_manager.windows[0], out_guard, spec_version="1.0")
    assert rep_g["verified"] and rep_g["verdict"] == "clean", rep_g
    # Rest weights in exported GLB must be 0.0 while live scene preview state is restored afterwards!
    doc_g, _ = vrm_glb.parse_glb(Path(out_guard).read_bytes())
    for mesh_doc in doc_g.get("meshes") or ():
        assert all(abs(w) < 1e-6 for w in (mesh_doc.get("weights") or ())), mesh_doc.get("weights")
    assert kb_smile.value > 0.3, "Export mutated live preview shape key without restoring"
    assert "FINISHED" in bpy.ops.angelo.vrm_list_op(action="RESET_EXPR_PREVIEW")
    assert abs(expr_happy.preview_weight) < 1e-6 and abs(kb_smile.value) < 1e-6

    # 2. 3D viewport collider / spring joint / eye-offset gizmo batch generation.
    cfg.show_gizmos = True
    batches = vrm_overlay.collect_armature_gizmo_batches(arm)
    assert len(batches) >= 2 and all(len(pts) > 0 and len(pts) % 2 == 0 for _col, pts in batches)
    cfg.show_gizmos = False

    # 3. Per-joint SpringBone overrides: split joints, taper stiffness/hitRadius, export -> re-import -> bake.
    hair_idx = next(i for i, sp in enumerate(cfg.springs) if sp.root_bone == "Hair_Back_01")
    assert "FINISHED" in bpy.ops.angelo.vrm_list_op(action="POPULATE_SPRING_JOINTS", index=hair_idx)
    sp = cfg.springs[hair_idx]
    assert len(sp.joints) == 2 and sp.joints[0].bone == "Hair_Back_01" and sp.joints[1].bone == "Hair_Back_02"
    sp.joints[0].stiffness, sp.joints[0].hit_radius = 2.1, 0.045
    sp.joints[1].stiffness, sp.joints[1].hit_radius = 0.35, 0.012

    out_pj = str(WORK / "per_joint_springs.vrm")
    rep_pj = vrm_export.export_vrm(bpy.context.window_manager.windows[0], out_pj, spec_version="1.0")
    assert rep_pj["verified"] and rep_pj["verdict"] == "clean", rep_pj
    doc_pj, _ = vrm_glb.parse_glb(Path(out_pj).read_bytes())
    sb_pj = next(s for s in doc_pj["extensions"]["VRMC_springBone"]["springs"] if s["name"] == sp.name)
    assert abs(sb_pj["joints"][0]["stiffness"] - 2.1) < 1e-4
    assert abs(sb_pj["joints"][1]["stiffness"] - 0.35) < 1e-4
    assert abs(sb_pj["joints"][1]["hitRadius"] - 0.012) < 1e-4

    # Deterministic per-joint spring bake works cleanly.
    bake_res = vrm_spring_bake.bake_vrm_springs(bpy.context.scene, arm, frame_start=1, frame_end=6, preroll_s=0.1)
    assert bake_res.get("baked") and bake_res.get("spring_bones", 0) >= 2, bake_res

    # Re-import preserves per-joint SpringBone overrides!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()
    imp_pj = vrm_sandbox.import_vrm_file(out_pj, bpy.context)
    imp_arm = bpy.data.objects[imp_pj["armature"]]
    imp_sp = next(s for s in imp_arm.data.angelo_vrm.springs if s.name == "Hair_Back_01")
    assert len(imp_sp.joints) == 2
    assert abs(imp_sp.joints[0].stiffness - 2.1) < 1e-4 and abs(imp_sp.joints[1].stiffness - 0.35) < 1e-4
    return True


@case
def test_spring_bake_humanoid_protection_and_action_layers():
    arm, _body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    cfg = arm.data.angelo_vrm
    # Deliberately add a bad spring targeting the humanoid 'head' bone to verify humanoid protection!
    bad_sp = cfg.springs.add()
    bad_sp.name, bad_sp.root_bone = "BadHeadSpring", "head"
    pb_head = arm.pose.bones["head"]
    pb_head.rotation_mode = "QUATERNION"
    pb_head.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    pb_head.keyframe_insert(data_path="rotation_quaternion", frame=1)
    pb_head.rotation_quaternion = (0.96, 0.28, 0.0, 0.0)
    pb_head.keyframe_insert(data_path="rotation_quaternion", frame=10)
    # Key outside bake range [3, 6] on hair bone to verify REPLACE_RANGE preserves outside keys!
    pb_h1 = arm.pose.bones["Hair_Back_01"]
    pb_h1.rotation_mode = "QUATERNION"
    pb_h1.rotation_quaternion = (0.8, 0.6, 0.0, 0.0)
    pb_h1.keyframe_insert(data_path="rotation_quaternion", frame=1)

    res_rep = vrm_spring_bake.bake_vrm_springs(
        bpy.context.scene, arm, frame_start=3, frame_end=6, preroll_s=0.1, bake_mode="REPLACE_RANGE",
    )
    assert res_rep.get("baked"), res_rep
    assert "head" in (res_rep.get("skipped_humanoid_bones") or ()), res_rep
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    assert abs(pb_h1.rotation_quaternion[1] - 0.6) < 1e-3, f"Outside-range key clobbered: {tuple(pb_h1.rotation_quaternion)}"

    # NEW_LAYER creates an isolated SpringBones layer on the Action!
    res_lay = vrm_spring_bake.bake_vrm_springs(
        bpy.context.scene, arm, frame_start=1, frame_end=5, preroll_s=0.1, bake_mode="NEW_LAYER",
    )
    assert res_lay.get("baked") and res_lay.get("bake_mode") == "NEW_LAYER", res_lay
    act = arm.animation_data.action
    assert any(ly.name == "SpringBones" for ly in act.layers), [ly.name for ly in act.layers]
    return True


@case
def test_vrma_transactional_safety_rotated_rig_and_rest_skeleton():
    arm, body, _glasses, _mat, _thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    # Pose frame 0 heavily + animate expression + eye LookAt, then export VRMA and verify rest pose stays clean!
    bpy.context.scene.frame_start = 1
    bpy.context.scene.frame_end = 6
    pb_arm = arm.pose.bones["leftUpperArm"]
    pb_arm.rotation_mode = "XYZ"
    pb_arm.rotation_euler = (0.0, 0.0, 0.7)
    pb_arm.keyframe_insert(data_path="rotation_euler", frame=1)
    pb_arm.rotation_euler = (0.0, 0.0, 0.2)
    pb_arm.keyframe_insert(data_path="rotation_euler", frame=6)
    kb_smile = body.data.shape_keys.key_blocks.get("mouthSmileLeft")
    if kb_smile is not None:
        kb_smile.value = 0.0
        kb_smile.keyframe_insert(data_path="value", frame=1)
        kb_smile.value = 0.85
        kb_smile.keyframe_insert(data_path="value", frame=6)

    vrma_p = str(WORK / "posed_frame0.vrma")
    exp = vrm_export.export_vrma(bpy.context.window_manager.windows[0], vrma_p, armature=arm, export_expressions=True)
    assert exp["verified"], exp
    # Verify STASH preserves existing Action in NLA!
    prev_act = arm.animation_data.action
    assert prev_act is not None
    imp = vrm_vrma_import.import_vrma_file(vrma_p, bpy.context, armature=arm, frame_start=1, action_mode="STASH")
    assert imp["bones_keyed"] >= 1, imp
    nla_acts = [st.action for tr in arm.animation_data.nla_tracks for st in tr.strips]
    assert prev_act in nla_acts, f"Previous action not stashed in NLA: {nla_acts}"

    # Verify rotated armature (180 deg Z) imports cleanly without inverting or failing!
    arm.rotation_euler = (0.0, 0.0, math.pi)
    bpy.context.view_layer.update()
    imp_rot = vrm_vrma_import.import_vrma_file(vrma_p, bpy.context, armature=arm, frame_start=1, action_mode="REPLACE")
    assert imp_rot["bones_keyed"] >= 1, imp_rot
    return True


@case
def test_metadata_baseline_preview_pose_props_and_multi_avatar():
    arm, body, glasses, mat_toon, thumb = _build_full_vrm_character(facing_plus_y=False)
    vrm_export.auto_setup_vrm(bpy.context, arm)
    cfg = arm.data.angelo_vrm
    cfg.model_name = "AuditAvatar"
    cfg.version = "2.5"
    cfg.authors = "Alice, Bob"
    cfg.copyright_info = "Copyright 2026"
    cfg.contact_info = "hello@example.com"
    cfg.references = "https://example.com/ref"
    cfg.third_party_licenses = "MIT"
    cfg.other_permission_url = "https://example.com/perm"
    cfg.thumbnail = thumb

    # Baseline-preserving expression preview: pre-existing unrelated shape key must NOT be zeroed!
    kb_unrelated = body.data.shape_keys.key_blocks.get("eyeBlinkLeft")
    if kb_unrelated is not None:
        kb_unrelated.value = 0.42
    expr_happy = next(e for e in cfg.expressions if e.name == "happy")
    expr_happy.preview_weight = 0.8
    assert kb_unrelated is None or abs(kb_unrelated.value - 0.42) < 1e-4, "Preview zeroed unrelated shape key!"
    vrm_props.reset_expression_previews(arm.data)
    assert kb_unrelated is None or abs(kb_unrelated.value - 0.42) < 1e-4, "Reset zeroed unrelated shape key!"

    # Reactive MToon slider update syncs viewport shader in-place!
    mat_toon.angelo_vrm_mtoon.use_custom = True
    mat_toon.angelo_vrm_mtoon.enabled = True
    mat_toon.angelo_vrm_mtoon.alpha_mode = "MASK"
    mat_toon.angelo_vrm_mtoon.alpha_cutoff = 0.33
    mat_toon.angelo_vrm_mtoon.base_color_factor = (0.9, 0.7, 0.6, 1.0)
    vrm_export.build_mtoon_viewport_material(mat_toon)
    mat_toon.angelo_vrm_mtoon.shading_shift = 0.25  # Triggers _on_mtoon_prop_update -> sync_mtoon_viewport_material!

    # Export with bake_pose=True and verify bone-parented Glasses follows posed head!
    pb_head = arm.pose.bones["head"]
    pb_head.rotation_mode = "XYZ"
    pb_head.rotation_euler = (0.5, 0.0, 0.0)
    bpy.context.view_layer.update()
    out_meta = str(WORK / "audit_meta_v1.vrm")
    rep = vrm_export.export_vrm(bpy.context.window_manager.windows[0], out_meta, spec_version="1.0", bake_pose=True)
    assert rep["verified"], rep

    # Import TWO copies into the same scene to verify .001 multi-avatar isolation & full metadata hydration!
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()
    imp1 = vrm_sandbox.import_vrm_file(out_meta, bpy.context)
    imp2 = vrm_sandbox.import_vrm_file(out_meta, bpy.context)
    assert imp1["armature"] != imp2["armature"], (imp1["armature"], imp2["armature"])
    arm2 = bpy.data.objects[imp2["armature"]]
    c2 = arm2.data.angelo_vrm
    assert c2.model_name == "AuditAvatar", c2.model_name
    assert c2.version == "2.5", c2.version
    assert "Alice" in c2.authors and "Bob" in c2.authors, c2.authors
    assert c2.copyright_info == "Copyright 2026", c2.copyright_info
    assert c2.contact_info == "hello@example.com", c2.contact_info
    assert c2.thumbnail is not None and c2.thumbnail.packed_file is not None
    return True


@case
def test_vrm_studio_ops_live_end_to_end():
    from angelo_agent.studios.vrm_studio.ops import apply_vrm_studio_ops
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _ensure_registered()
    ctx = bpy.context
    # 1. CREATE_HUMANOID -> INSPECT -> VALIDATE -> SET_METADATA -> EXPORT_VRM (dry_run)
    r_create = apply_vrm_studio_ops(ctx, {
        "kind": "vrm_studio_ops", "target": None,
        "parameters": {"operation": "CREATE_HUMANOID", "name": "StudioRig", "height": 1.72},
    })
    assert r_create["ok"] and r_create["measured"]["bone_count"] == 55, r_create
    r_insp = apply_vrm_studio_ops(ctx, {
        "kind": "vrm_studio_ops", "target": None,
        "parameters": {"operation": "INSPECT", "armature": "StudioRig"},
    })
    assert r_insp["ok"] and r_insp["measured"]["vrma_ready"] and not r_insp["measured"]["vrm_ready"], r_insp
    r_meta = apply_vrm_studio_ops(ctx, {
        "kind": "vrm_studio_ops", "target": None,
        "parameters": {"operation": "SET_METADATA", "armature": "StudioRig", "title": "StudioAvatar", "authors": "Angelo"},
    })
    assert r_meta["ok"] and "title" in r_meta["measured"]["updated_fields"], r_meta
    r_val = apply_vrm_studio_ops(ctx, {
        "kind": "vrm_studio_ops", "target": None,
        "parameters": {"operation": "VALIDATE", "armature": "StudioRig"},
    })
    assert r_val["ok"] and r_val["measured"]["vrma_ready"], r_val
    r_dry = apply_vrm_studio_ops(ctx, {
        "kind": "vrm_studio_ops", "target": None,
        "parameters": {"operation": "EXPORT_VRM", "armature": "StudioRig", "dry_run": True},
    })
    assert r_dry["ok"] and r_dry["measured"]["dry_run"] is True, r_dry
    return True


report = {"success": all(checks.values()) and bool(checks), "checks": checks, "details": details}
(OUT / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("ANGELO_VRM_EXPORT_TEST:", json.dumps(report))
if not report["success"]:
    sys.exit(1)
print("ANGELO_VRM_EXPORT_TEST_OK")
