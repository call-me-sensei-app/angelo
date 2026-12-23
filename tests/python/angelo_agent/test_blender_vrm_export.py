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
    vrm_props,
    vrm_spec,
    vrm_ui,
    vrm_verify,
)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-vrm-export-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="angelo-vrm-e2e-"))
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


report = {"success": all(checks.values()) and bool(checks), "checks": checks, "details": details}
(OUT / "results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("ANGELO_VRM_EXPORT_TEST:", json.dumps(report))
if not report["success"]:
    sys.exit(1)
print("ANGELO_VRM_EXPORT_TEST_OK")
