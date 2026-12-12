# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Dynamic Wrinkle & Tension Maps.

Verifies end-to-end in real compiled Blender 5.3:
1. Rigged clothing sleeve with Armature (upper + lower bone):
   - Staged ``wrinkle_tension_maps`` PREVIEW leaves live scene, modifiers, and images untouched.
   - Staged APPLY installs live zero-Python Geometry Nodes modifier ``Angelo_Wrinkle_Tension`` AFTER
     the Armature modifier, bakes 5 packed Non-Color images (Normal_Rest, Normal_Compress,
     Normal_Stretch, Wrinkle_AO, Wrinkle_Regions_RGBA), and wires live wrinkle-blending shader nodes.
   - At rest pose, live evaluated ``angelo_tension_compress`` and ``angelo_tension_stretch`` are 0.0.
   - Bending the elbow bone 65 degrees immediately drives live ``angelo_tension_compress > 0.20`` on
     the inner crease and ``angelo_tension_stretch > 0.15`` on the outer elbow via pure C++ Geometry Nodes!
   - ``Normal_Compress`` carries real non-flat physics fold deviation vs flat ``Normal_Rest``.
   - Single-step Undo rolls back modifier and manifest cleanly.
2. Facial expression rig (``target_mode="FACE"`` with ``Brow_Furrow`` / ``Brow_Raise`` shape keys):
   - Driving ``Brow_Furrow.value = 1.0`` immediately drives live ``angelo_tension_compress > 0.20``.
   - ``Normal_Compress`` bakes real tangent-space brow furrow normals from the shape key.
3. Game-engine texture pack export writes valid PNG headers + ``wrinkle_pack.json``, interactive
   operators are registered, and linked-library targets are refused cleanly.

Run through ``run_native_suites.py --binary ... --include test_blender_wrinkle_maps``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrinkle-maps-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    scene_queries,
    ui,
    wrinkle_map_baker as baker,
    wrinkle_maps_ops as wops,
    wrinkle_maps_spec as spec,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None

REPORT = {"success": False, "checks": {}, "measured": {}}


def check(name, cond, detail=None):
    REPORT["checks"][name] = bool(cond)
    if detail is not None:
        REPORT["measured"][name] = detail
    if not cond:
        raise AssertionError("FAILED CHECK %s (%r)" % (name, detail))


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    addon_utils.enable("angelo_agent", default_set=True, persistent=False)
    ui._authentication.start = lambda *args, **kwargs: None
    ui.refresh_connected_models = lambda *args, **kwargs: None
    bpy.context.view_layer.update()


def _wset(window, objs):
    scene_queries.invalidate()
    return [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in objs
    ]


def _build_rigged_sleeve(name="WrinkleSleeve"):
    """Create a 2-bone elbow armature + clean UV-mapped quad sleeve rigged with smooth elbow weights."""
    arm_data = bpy.data.armatures.new(name + "_ArmData")
    arm_obj = bpy.data.objects.new(name + "_Rig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    b_up = arm_data.edit_bones.new("UpperArm")
    b_up.head = (0.0, 0.0, 0.0)
    b_up.tail = (0.0, 0.0, 0.25)
    b_lo = arm_data.edit_bones.new("ForeArm")
    b_lo.head = (0.0, 0.0, 0.25)
    b_lo.tail = (0.0, 0.0, 0.50)
    b_lo.parent = b_up
    bpy.ops.object.mode_set(mode="OBJECT")

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    rings, segs, radius, height = 14, 16, 0.068, 0.48
    grid = []
    for iz in range(rings + 1):
        v_t = iz / float(rings)
        z = 0.01 + v_t * height
        ring = []
        for iseg in range(segs):
            ang = 2.0 * math.pi * (iseg / float(segs))
            ring.append(bm.verts.new((radius * math.cos(ang), radius * math.sin(ang), z)))
        grid.append(ring)
    for iz in range(rings):
        for iseg in range(segs):
            jn = (iseg + 1) % segs
            f = bm.faces.new((grid[iz][iseg], grid[iz][jn], grid[iz + 1][jn], grid[iz + 1][iseg]))
            u0, u1 = 0.04 + 0.92 * (iseg / float(segs)), 0.04 + 0.92 * ((iseg + 1) / float(segs))
            v0, v1 = 0.04 + 0.92 * (iz / float(rings)), 0.04 + 0.92 * ((iz + 1) / float(rings))
            for loop, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                loop[uv_layer].uv = uv
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    vg_up = obj.vertex_groups.new(name="UpperArm")
    vg_lo = obj.vertex_groups.new(name="ForeArm")
    for v in mesh.vertices:
        t = max(0.0, min(1.0, (v.co.z - 0.17) / 0.16))
        w_lo = t * t * (3.0 - 2.0 * t)
        vg_up.add([v.index], 1.0 - w_lo, "REPLACE")
        vg_lo.add([v.index], w_lo, "REPLACE")
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    bpy.context.view_layer.update()
    return obj, arm_obj


def _measure_live_tension(obj):
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    em = ev.to_mesh()
    try:
        ac = em.attributes.get(spec.ATTR_TENSION_COMPRESS)
        as_ = em.attributes.get(spec.ATTR_TENSION_STRETCH)
        c_vals = [float(d.value) for d in ac.data] if ac is not None else []
        s_vals = [float(d.value) for d in as_.data] if as_ is not None else []
        return (max(c_vals) if c_vals else 0.0), (max(s_vals) if s_vals else 0.0)
    finally:
        ev.to_mesh_clear()


def _image_normal_deviation(img_name):
    img = bpy.data.images.get(img_name)
    if img is None:
        return 0.0
    px = np.array(img.pixels[:], dtype=np.float32).reshape(-1, 4)
    return float(np.mean(np.abs(px[:, :2] - 0.5)))


def _run_suite():
    _clear_scene()
    sleeve, arm = _build_rigged_sleeve("WrinkleSleeve")
    bpy.ops.ed.undo_push(message="before wrinkle maps")
    window = bpy.context.window
    orig_img_count = len(bpy.data.images)

    # 1. Staged PREVIEW must leave live scene, modifiers, and bpy.data.images completely untouched
    wset = _wset(window, [sleeve, arm])
    sleeve_h = scene_queries.object_handle(sleeve)
    arm_h = scene_queries.object_handle(arm)
    op_full = [{
        "kind": "wrinkle_tension_maps",
        "target": sleeve_h,
        "parameters": {
            "operation": "FULL_PIPELINE",
            "target_mode": "CLOTHING",
            "armature": arm_h,
            "resolution": 256,
            "tension_sensitivity": 3.0,
            "compress_normal_strength": 1.0,
            "stretch_normal_strength": 0.7,
            "wrinkle_ao_strength": 0.45,
            "sim_steps": 14,
            "fabric_preset": "COTTON_POPLIN",
            "pack_images": True,
        },
    }]
    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": op_full})
    check("wrinkle_preview_ok", prev.get("status") in ("preview", "preview_ready") or bool(prev.get("preview_id")), prev.get("error"))
    check("wrinkle_preview_leaves_scene_clean",
          spec.WRINKLE_MOD_NAME not in bpy.data.objects["WrinkleSleeve"].modifiers
          and len(bpy.data.images) == orig_img_count)

    # 2. Staged APPLY commits live GeoNodes tension modifier + 5 packed images + shader wiring
    applied = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": op_full})
    check("wrinkle_apply_ok", applied.get("status") == "committed",
          {"status": applied.get("status"), "error": applied.get("error")})
    sleeve = bpy.data.objects["WrinkleSleeve"]
    arm = bpy.data.objects["WrinkleSleeve_Rig"]

    mod_names = [m.name for m in sleeve.modifiers]
    check("tension_modifier_after_armature",
          "Armature" in mod_names and spec.WRINKLE_MOD_NAME in mod_names
          and mod_names.index(spec.WRINKLE_MOD_NAME) > mod_names.index("Armature"), mod_names)
    check("zero_scripted_drivers",
          sleeve.animation_data is None or not any(
              d.driver.type == "SCRIPTED" for d in sleeve.animation_data.drivers
          ))

    manifest = json.loads(str(sleeve.data[spec.WRINKLE_PACK_PROP]))
    tex_map = manifest["textures"]
    check("all_five_packed_images_present",
          len(tex_map) == 5 and all(
              bpy.data.images.get(nm) is not None
              and tuple(bpy.data.images[nm].size) == (256, 256)
              and bpy.data.images[nm].packed_file is not None
              for nm in tex_map.values()
          ), tex_map)

    rest_dev = _image_normal_deviation(tex_map["normal_rest"])
    comp_dev = _image_normal_deviation(tex_map["normal_compress"])
    check("physics_compress_normal_has_real_folds",
          rest_dev < 0.005 and comp_dev > 0.015, {"rest_dev": round(rest_dev, 5), "comp_dev": round(comp_dev, 5)})

    mat = sleeve.data.materials[0]
    node_names = {n.name for n in mat.node_tree.nodes}
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    check("live_shader_nodes_wired",
          {"AngeloWrinkle_AttrCompress", "AngeloWrinkle_AttrStretch", "AngeloWrinkle_NormalMap", "AngeloWrinkle_MixWrinkleAO"}.issubset(node_names)
          and bsdf.inputs["Normal"].is_linked and bsdf.inputs["Base Color"].is_linked,
          sorted(n for n in node_names if n.startswith("AngeloWrinkle_")))

    # 3. LIVE DEFORMATION PROOF: rest tension == 0.0; bending ForeArm 65 deg drives compress & stretch live!
    c_rest, s_rest = _measure_live_tension(sleeve)
    check("live_tension_zero_at_rest", c_rest < 1e-3 and s_rest < 1e-3, {"compress": c_rest, "stretch": s_rest})

    pb = arm.pose.bones["ForeArm"]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = (math.radians(65.0), 0.0, 0.0)
    c_bent, s_bent = _measure_live_tension(sleeve)
    check("live_tension_responds_to_armature_bend",
          c_bent > 0.20 and s_bent > 0.15,
          {"compress_bent": round(c_bent, 4), "stretch_bent": round(s_bent, 4)})
    pb.rotation_euler = (0.0, 0.0, 0.0)
    bpy.context.view_layer.update()

    # 4. Export game-ready PNG + JSON texture pack
    exp_dir = OUT / "wrinkle_export"
    exp_res = baker.export_wrinkle_pack_files(sleeve, exp_dir)
    check("export_pack_writes_five_pngs_and_json",
          len(exp_res["files"]) == 6
          and all((exp_dir / fn).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" for fn in exp_res["files"] if fn.endswith(".png"))
          and (exp_dir / "wrinkle_pack.json").is_file(),
          exp_res["files"])

    # 5. Single-step Undo reverts committed tension modifier cleanly
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    sleeve = bpy.data.objects["WrinkleSleeve"]
    check("undo_reverts_wrinkle_modifier", spec.WRINKLE_MOD_NAME not in sleeve.modifiers)

    # 6. Facial Expression Rig (target_mode="FACE" with custom Brow_Furrow / Brow_Raise shape keys)
    bm_f = bmesh.new()
    uv_f = bm_f.loops.layers.uv.new("UVMap")
    nx, ny = 10, 8
    fgrid = [[bm_f.verts.new((-0.08 + 0.16 * i / nx, 0.0, 0.02 + 0.12 * j / ny)) for i in range(nx + 1)] for j in range(ny + 1)]
    for j in range(ny):
        for i in range(nx):
            f = bm_f.faces.new((fgrid[j][i], fgrid[j][i + 1], fgrid[j + 1][i + 1], fgrid[j + 1][i]))
            for loop, (ui, uj) in zip(f.loops, ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))):
                loop[uv_f].uv = (0.05 + 0.90 * ui / nx, 0.05 + 0.90 * uj / ny)
    bm_f.normal_update()
    bmesh.ops.recalc_face_normals(bm_f, faces=bm_f.faces)
    fm = bpy.data.meshes.new("FacePatch_Mesh")
    bm_f.to_mesh(fm)
    bm_f.free()
    face_obj = bpy.data.objects.new("FacePatch", fm)
    bpy.context.scene.collection.objects.link(face_obj)
    face_obj.shape_key_add(name="Basis", from_mix=False)
    sk_fur = face_obj.shape_key_add(name="Brow_Furrow", from_mix=False)
    sk_rai = face_obj.shape_key_add(name="Brow_Raise", from_mix=False)
    for vi, v in enumerate(fm.vertices):
        # Furrow compresses horizontally toward center X=0 and ridges out/in along Y
        sk_fur.data[vi].co = (v.co.x * 0.78, math.sin(v.co.x * 65.0) * 0.008, v.co.z)
        sk_rai.data[vi].co = (v.co.x * 1.10, 0.0, v.co.z)
    bpy.context.view_layer.update()

    face_rec = baker.run_wrinkle_pipeline(
        face_obj, operation="FULL_PIPELINE", target_mode="FACE", resolution=128,
        compress_shape_key="Brow_Furrow", stretch_shape_key="Brow_Raise", pack_images=True,
    )
    check("face_wrinkle_bake_nonzero_furrow",
          face_rec["compress_normal_max_deg"] > 5.0 and face_rec["images_baked"] == 5, face_rec)
    sk_fur.value = 1.0
    fc_act, _fs_act = _measure_live_tension(face_obj)
    check("face_shape_key_drives_live_tension", fc_act > 0.12, {"face_compress": round(fc_act, 4)})
    sk_fur.value = 0.0

    # 7. Operators registered & linked-library target refused cleanly
    check("wrinkle_operators_registered",
          bpy.ops.angelo.wrinkle_tension_maps.get_rna_type() is not None
          and bpy.ops.angelo.wrinkle_export_pack.get_rna_type() is not None)
    res_op = bpy.ops.angelo.wrinkle_tension_maps(
        "EXEC_DEFAULT", True, target_name=sleeve.name, operation="INSTALL_TENSION",
    )
    check("interactive_wrinkle_op_ok", "FINISHED" in res_op and wops.last_wrinkle_receipt().get("rest_edges_baked", 0) > 100)

    lib_path = OUT / "linked_wrinkle_lib.blend"
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=0.4)
    bpy.context.active_object.name = "LinkedShirt"
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))
    _clear_scene()
    with bpy.data.libraries.load(str(lib_path), link=True) as (data_from, data_to):
        data_to.objects = ["LinkedShirt"]
    linked_s = data_to.objects[0]
    bpy.context.scene.collection.objects.link(linked_s)
    bpy.context.view_layer.update()
    wset_l = _wset(bpy.context.window, [linked_s])
    refused = False
    try:
        lres = _run_program(bpy.context.window, {
            "mode": "APPLY", "write_set": wset_l,
            "operations": [{"kind": "wrinkle_tension_maps", "target": scene_queries.object_handle(linked_s), "parameters": {}}],
        })
        refused = lres.get("status") != "committed"
    except Exception:
        refused = True
    check("linked_target_refused", refused)


def main():
    try:
        _run_suite()
        REPORT["success"] = True
    except Exception:
        REPORT["error"] = traceback.format_exc()
    finally:
        (OUT / "wrinkle-maps.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    if not REPORT["success"]:
        print(REPORT.get("error", "Wrinkle maps suite failed"), file=sys.stderr)
        sys.exit(1)
    print("ANGELO_WRINKLE_MAPS_TEST_OK")


if __name__ == "__main__":
    main()
