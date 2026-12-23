# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3.1 end-to-end suite verifying Angelo v3.0.0 Matsuri improvements.

Background, local only; writes matsuri-improvements.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKOUT_ADDONS = str(HERE.parents[2] / "scripts/addons_core")
sys.path.insert(0, CHECKOUT_ADDONS)

import json  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import bpy  # noqa: E402
import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    cloth_motion_audit as cm_audit,
    cloth_multilayer_sim as msim,
    cloth_pattern_checks as pat_chk,
    deformable_bvh_bridge as bvh_bridge,
    deformable_multilayer_bridge as ml_bridge,
    deformable_solver_core as solver_core,
    diagnostics_panel_ui,
    engine_export_card,
    engine_findings,
    engine_preflight,
    garment_pattern_sim as pat_sim,
    motion_combo,
    motion_conditions,
    review_provenance as prov,
    rig_bind_audit as bind_audit,
    scene_metadata,
    shape_key_audit,
    sim_checkpoint as ckpt,
    verify_audits,
    vrm_export,
)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-matsuri-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="angelo-matsuri-e2e-"))
checks, details = {}, {}


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.render.fps = 30


def case(fn):
    name = fn.__name__
    try:
        _clear_scene()
        ok = bool(fn())
        checks[name] = ok
        details[name] = "ok" if ok else "returned False"
    except Exception as exc:
        checks[name] = False
        details[name] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
    return fn


def _make_mesh_obj(name, verts, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _make_simple_armature(name="MatsuriRig"):
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    hips = arm_data.edit_bones.new("Hips")
    hips.head, hips.tail = (0.0, 0.0, 0.9), (0.0, 0.0, 1.05)
    spine = arm_data.edit_bones.new("Spine")
    spine.head, spine.tail = (0.0, 0.0, 1.05), (0.0, 0.0, 1.35)
    spine.parent = hips
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


@case
def test_blender_review_provenance_and_image_pixel_digest():
    cube = _make_mesh_obj(
        "AvatarMesh",
        [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
        [(0, 1, 2, 3)],
    )
    img = bpy.data.images.new("FaceAtlas", width=4, height=4, alpha=True)
    img.pixels = [0.2, 0.4, 0.6, 1.0] * 16
    mat = bpy.data.materials.new("FaceMat")
    mat.use_nodes = True
    nt = mat.node_tree
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    nt.links.new(tex.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    cube.data.materials.append(mat)

    # Confirm scene_metadata preserves image_pixel_dependency AND emits image_content_digest!
    class _Work:
        def take(self, **_kw):
            pass
    reader = scene_metadata.MetadataReader(lambda item, kind="": f"{kind}:{getattr(item, 'name', '')}", 64)
    tree_meta = reader.nodes(mat.node_tree, _Work())
    assert "image_pixel_dependency" in tree_meta["revision_limitations"], tree_meta
    tex_node_meta = next(n for n in tree_meta["nodes"] if "image_content_digest" in n)
    assert tex_node_meta["image_content_digest"] == prov.image_content_digest(img), tex_node_meta

    p1 = prov.capture_scene_provenance(bpy.context.scene, [cube], outfit="base", performer="matsuri")
    # Mutate ONLY one pixel of the texture atlas (same filename, same geometry!).
    px = list(img.pixels)
    px[0] = 0.95
    img.pixels = px
    p2 = prov.capture_scene_provenance(bpy.context.scene, [cube], outfit="base", performer="matsuri")
    diff_img = prov.verify_provenance(p1, p2)
    assert not diff_img["ok"], diff_img
    assert "atlases" in diff_img["stale_fields"], diff_img
    assert "meshes" not in diff_img["stale_fields"], diff_img

    # Mutate ONLY one vertex coordinate -> meshes drifts while atlases stays identical.
    cube.data.vertices[0].co.z += 0.01
    cube.data.update()
    p3 = prov.capture_scene_provenance(bpy.context.scene, [cube], outfit="base", performer="matsuri")
    diff_mesh = prov.verify_provenance(p2, p3)
    assert not diff_mesh["ok"], diff_mesh
    assert "meshes" in diff_mesh["stale_fields"], diff_mesh
    return True


@case
def test_blender_rig_bind_and_exact_shape_key_diff():
    rig_a = _make_simple_armature("RigA")
    rig_b = _make_simple_armature("RigB")
    fa = bind_audit.read_armature_bind(rig_a, scene=bpy.context.scene)
    fb = bind_audit.read_armature_bind(rig_b, scene=bpy.context.scene)
    assert bind_audit.compare_armature_binds(fa, fb)["match"]

    # Shift Spine tail on RigB -> bind mismatch detected.
    bpy.context.view_layer.objects.active = rig_b
    bpy.ops.object.mode_set(mode="EDIT")
    rig_b.data.edit_bones["Spine"].tail.z += 0.05
    bpy.ops.object.mode_set(mode="OBJECT")
    fb2 = bind_audit.read_armature_bind(rig_b, scene=bpy.context.scene)
    assert not bind_audit.compare_armature_binds(fa, fb2)["match"]

    # Shape key library diff catches a 1-coord delta edit!
    m1 = _make_mesh_obj("HeadA", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    m2 = _make_mesh_obj("HeadB", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    for obj in (m1, m2):
        obj.shape_key_add(name="Basis")
        sk = obj.shape_key_add(name="eyeBlinkLeft")
        sk.data[2].co.z = -0.02
    assert shape_key_audit.compare_mesh_shape_libraries(m1, m2)["match"]
    m2.data.shape_keys.key_blocks["eyeBlinkLeft"].data[2].co.z = -0.025
    diff = shape_key_audit.compare_mesh_shape_libraries(m1, m2)
    assert not diff["match"] and "eyeBlinkLeft" in diff["channels"], diff
    return True


@case
def test_blender_pose_connector_timeline_nla_and_allow_tracks():
    rig = _make_simple_armature("ConnectorRig")
    act1 = bpy.data.actions.new("ActA")
    act2 = bpy.data.actions.new("ActB")
    rig.animation_data_create()
    for act, end_f in ((act1, 60), (act2, 40)):
        rig.animation_data.action = act
        rig.pose.bones["Hips"].location = (0.0, 0.0, 0.0)
        rig.pose.bones["Hips"].keyframe_insert("location", frame=1)
        rig.pose.bones["Hips"].location = (0.0, 0.0, 0.0)
        rig.pose.bones["Hips"].keyframe_insert("location", frame=end_f)
    rig.animation_data.action = None

    s1 = motion_combo.capture_action_clip_slot(rig, act1, start_frame=0)
    s2 = motion_combo.capture_action_clip_slot(rig, act2, start_frame=s1["end"])
    tl = {"items": [s1, s2], "transitions": {}}
    motion_combo.save_timeline_on_rig(rig, tl)
    loaded = motion_combo.load_timeline_from_rig(rig)
    assert loaded is not None and len(loaded["items"]) == 2 and loaded["items"][0]["sample_count"] == 60, loaded

    # Sync NLA clips and verify refuse_nla_playback admits PoseConnectorClips when allow_tracks is set!
    motion_combo.sync_nla_clips(rig, loaded["items"])
    refused = False
    try:
        motion_conditions.refuse_nla_playback(rig, rig.name)
    except Exception:
        refused = True
    assert refused, "Expected strict refuse_nla_playback to reject active NLA track"
    motion_conditions.refuse_nla_playback(rig, rig.name, allow_tracks=("PoseConnectorClips",))
    return True


@case
def test_blender_cloth_paper_uv_stretch_and_preflight_cut_gate():
    obj = _make_mesh_obj(
        "PatternPanel",
        [(0.0, 0.0, 0.0), (0.112, 0.0, 0.0), (0.112, 0.10, 0.0), (0.0, 0.10, 0.0)],
        [(0, 1, 2, 3)],
    )
    uv_layer = obj.data.uv_layers.new(name="Paper_mm")
    paper_uvs = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    for poly in obj.data.polygons:
        for li in poly.loop_indices:
            vi = obj.data.loops[li].vertex_index
            uv_layer.data[li].uv = paper_uvs[vi]
    rep, axial, _shear = pat_chk.read_draped_grain_stretch(obj, paper_uv_name="Paper_mm", scene=bpy.context.scene)
    assert abs(rep["axes"][0]["high"]["pct"] - 12.0) < 0.5, rep
    assert abs(float(axial[0, 0]) - 0.12) < 0.005, axial

    # Verify inverted CW pattern panel stored on mesh is rejected BEFORE solver start in simulate_pattern_graph_garment!
    cw_graph = {
        "panels": [{"id": "bad_cw", "outline_mm": [(0, 0), (0, 200), (200, 200), (200, 0)], "edges": {}}],
        "seams": [],
    }
    obj.data["angelo_pattern_graph"] = json.dumps(cw_graph)
    try:
        pat_sim.simulate_pattern_graph_garment(obj, None, bpy.context.scene, frames=2, strict_preflight=True)
        assert False, "Expected ValueError on inverted CW pattern outline"
    except ValueError as err:
        assert "Pre-sim pattern validation failed" in str(err), str(err)
    return True


@case
def test_blender_engine_preflight_morph_channel_range_check():
    obj = _make_mesh_obj("MorphMesh", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    obj.shape_key_add(name="Basis")
    sk = obj.shape_key_add(name="cloth_wind_0")
    sk.slider_min = -5.0
    sk.slider_max = 5.0
    sk.value = 0.0
    sk.keyframe_insert(data_path="value", frame=1)
    sk.value = 2.75  # Out of [0, 1] glTF/WebGL unit range!
    sk.keyframe_insert(data_path="value", frame=10)

    # Verify facts["exported"] as real list[str] produces schema-compliant findings (no P0 AttributeError!).
    findings = engine_preflight._morph_channel_range_findings(
        bpy.context.scene, {"exported": [obj.name]},
    )
    assert findings, "Expected morph_channel_range finding for curve exceeding [0, 1]"
    f0 = next(f for f in findings if f.get("code") == "morph_channel_range")
    for req_key in ("code", "severity", "subject", "message", "fix", "facts", "source", "versions", "fixable"):
        assert req_key in f0, f"Missing schema key {req_key} in {f0}"
    # Verify engine_findings.summarize + real engine_preflight.run() + engine_export_card.groups consume it cleanly!
    summ = engine_findings.summarize(findings)
    assert summ["total"] >= 1 and any(r["code"] == "morph_channel_range" for r in summ["rules"]), summ
    full = engine_preflight.check(bpy.context.window, "WEB", "GLB", selection_only=False)
    assert any(f.get("code") == "morph_channel_range" for f in full["findings"]), full
    groups = engine_export_card.groups({"preflight": full, "readback": {"findings": []}})
    assert any(g["code"] == "morph_channel_range" for g in groups), groups
    return True


@case
def test_blender_provenance_dirty_packed_image_and_colorspace():
    img = bpy.data.images.new("PackedAtlas", width=4, height=4, alpha=True)
    img.pixels = [0.25, 0.5, 0.75, 1.0] * 16
    img.pack()
    d_packed = prov.image_content_digest(img)
    # Paint pixels in-memory so image.is_dirty becomes True while packed_file stays stale!
    px = list(img.pixels)
    px[0] = 0.99
    img.pixels = px
    assert img.is_dirty, "Expected in-memory pixel edit to mark packed image dirty"
    d_dirty = prov.image_content_digest(img)
    assert d_dirty != d_packed, "Dirty in-memory pixels on packed image must invalidate digest!"
    # Change colorspace_settings -> digest MUST change!
    img.colorspace_settings.name = "Non-Color"
    d_cs = prov.image_content_digest(img)
    assert d_cs != d_dirty, "Color-space change must invalidate image digest!"
    return True


@case
def test_blender_cloth_solidify_uv_and_playback_extension_range():
    obj = _make_mesh_obj(
        "KimonoPanel",
        [(0.0, 0.0, 0.0), (0.10, 0.0, 0.0), (0.10, 0.10, 0.0), (0.0, 0.10, 0.0)],
        [(0, 1, 2, 3)],
    )
    uv_layer = obj.data.uv_layers.new(name="Paper_mm")
    paper_uvs = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    for poly in obj.data.polygons:
        for li in poly.loop_indices:
            uv_layer.data[li].uv = paper_uvs[obj.data.loops[li].vertex_index]
    # Add SOLIDIFY modifier creating zero-area rim UV triangles -> read_draped_grain_stretch MUST skip rims cleanly!
    sol = obj.modifiers.new("Thick", "SOLIDIFY")
    sol.thickness = 0.002
    rep, axial, _shear = pat_chk.read_draped_grain_stretch(obj, paper_uv_name="Paper_mm", scene=bpy.context.scene)
    assert rep["triangles"] >= 2 and np.all(np.isfinite(axial)), (rep, axial)
    assert abs(rep["axes"][0]["high"]["pct"]) < 1.0, rep

    # Animate scale X across frames 1..4 so frame 3 stretches +10% on warp -> audit_playback_extension_range catches it
    # AND restores exact (frame_current, frame_subframe)!
    obj.scale = (1.0, 1.0, 1.0)
    obj.keyframe_insert("scale", frame=1)
    obj.scale = (1.10, 1.0, 1.0)
    obj.keyframe_insert("scale", frame=3)
    obj.scale = (1.0, 1.0, 1.0)
    obj.keyframe_insert("scale", frame=4)
    sc = bpy.context.scene
    sc.frame_set(2, subframe=0.35)
    scan = cm_audit.audit_playback_extension_range(
        obj, frame_start=1, frame_end=4, paper_uv_name="Paper_mm", extension_threshold=0.05, scene=sc,
    )
    assert not scan["ok"], scan
    assert scan["peak_u"]["frame"] == 3, scan
    assert int(sc.frame_current) == 2 and abs(float(sc.frame_subframe) - 0.35) < 1e-4, (sc.frame_current, sc.frame_subframe)
    return True


@case
def test_blender_cpp_crossing_counter_and_verify_audits_and_diagnostics_panel():
    # Verify C++ angelo_def_count_mesh_crossings catches 1 mm scale triangles directly!
    v_mm = np.array([
        [0.0, 0.0, 0.0], [0.001, 0.0, 0.0], [0.0, 0.001, 0.0],
        [0.0002, 0.0002, -0.0004], [0.0002, 0.0002, 0.0004], [0.0006, 0.0002, 0.0],
    ], dtype=np.float64)
    tris = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32)
    cpp_res = bvh_bridge.try_count_mesh_crossings(v_mm, tris)
    assert cpp_res is not None and cpp_res["crossing_count"] > 0, cpp_res

    # Build a small scene with armature + morph mesh + pattern mesh and run verify_audits & diagnostics_panel_ui!
    rig = _make_simple_armature("DiagRig")
    head = _make_mesh_obj("DiagHead", [(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [(0, 1, 2)])
    head.shape_key_add(name="Basis")
    sk = head.shape_key_add(name="eyeBlinkLeft")
    sk.slider_max = 5.0
    sk.data[2].co.z = -0.01
    sk.value = 1.5  # Exceeds [0, 1]!
    garment = _make_mesh_obj("DiagCloth", [(0, 0, 0), (0.1, 0, 0), (0.1, 0.1, 0), (0, 0.1, 0)], [(0, 1, 2, 3)])
    uv_l = garment.data.uv_layers.new(name="Paper_mm")
    for poly in garment.data.polygons:
        for li in poly.loop_indices:
            v = garment.data.vertices[garment.data.loops[li].vertex_index].co
            uv_l.data[li].uv = (v.x * 1000.0, v.y * 1000.0)

    aud = verify_audits.run_requested_audits(
        bpy.context.scene, {"audits": ["PROVENANCE", "RIG_BIND", "SHAPE_KEYS", "FACE_SWEEP", "CLOTH_AUDIT"]},
    )
    assert aud["provenance"]["ok"] and aud["provenance"]["input_digest"], aud
    assert aud["rig_bind"]["armature_count"] == 1, aud
    assert not aud["shape_keys"]["ok"], aud  # sk.value=1.5 flagged!
    assert aud["cloth_audit"]["ok"], aud

    # Register diagnostics_panel_ui and execute its artist operators end-to-end!
    diagnostics_panel_ui.register()
    try:
        bpy.context.view_layer.objects.active = rig
        assert bpy.ops.angelo.diag_bind_snap() == {"FINISHED"}
        assert bpy.ops.angelo.diag_bind_compare() == {"FINISHED"}
        bpy.context.view_layer.objects.active = head
        assert bpy.ops.angelo.diag_sk_snap() == {"FINISHED"}
        assert bpy.ops.angelo.diag_sk_compare() == {"FINISHED"}
        assert bpy.ops.angelo.diag_face_sweep() == {"FINISHED"}
        bpy.context.view_layer.objects.active = garment
        assert bpy.ops.angelo.diag_cloth_check() == {"FINISHED"}
        assert bpy.ops.angelo.diag_prov_pin() == {"FINISHED"}
        assert bpy.ops.angelo.diag_prov_check() == {"FINISHED"}
        st = diagnostics_panel_ui.last_diagnostics_state()
        assert st["bind_cmp"]["match"] and st["sk_cmp"]["match"] and st["prov_cmp"]["ok"], st
    finally:
        diagnostics_panel_ui.unregister()
    return True


@case
def test_blender_vrm_posed_copy_disables_subsurf_and_widens_sliders():
    rig = _make_simple_armature("VrmRig")
    me = _make_mesh_obj("VrmBody", [(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0), (0, 0.2, 0)], [(0, 1, 2, 3)])
    me.parent = rig
    arm_mod = me.modifiers.new("Arm", "ARMATURE")
    arm_mod.object = rig
    sub_mod = me.modifiers.new("Sub", "SUBSURF")
    sub_mod.levels = 1
    me.shape_key_add(name="Basis")
    sk = me.shape_key_add(name="Smile")
    sk.slider_min = 0.0
    sk.slider_max = 0.5  # Tight slider_max must be widened to bake full shape delta cleanly!
    sk.data[2].co.z = 0.05
    vg = me.vertex_groups.new(name="Hips")
    vg.add([0, 1, 2, 3], 1.0, "REPLACE")
    rig.pose.bones["Hips"].location = (0.0, 0.0, 0.1)
    bpy.context.view_layer.update()

    with vrm_export._posed_export_copies(bpy.context, rig, [me], {"leaf_bone_tails": {}}) as (_ta, tmp_ms, _rm, _pt):
        assert len(tmp_ms) == 1
        baked_sk = tmp_ms[0].data.shape_keys.key_blocks["Smile"]
        dz = baked_sk.data[2].co.z - tmp_ms[0].data.shape_keys.key_blocks["Basis"].data[2].co.z
        assert abs(dz - 0.05) < 1e-4, f"Expected full 0.05m delta despite slider_max=0.5 & SUBSURF, got {dz}"
    # Original SUBSURF modifier viewport toggle must remain untouched!
    assert sub_mod.show_viewport is True
    return True


@case
def test_native_cpp_multilayer_stateful_velocity_handoff_and_checkpoint():
    assert ml_bridge.multilayer_native_available(), "Native multilayer library unavailable"
    assert ml_bridge.multilayer_stateful_available(), "angelo_def_multilayer_solve_stateful missing from dylib"

    col_v = np.array([
        [-2.0, -2.0, -0.1], [2.0, -2.0, -0.1], [2.0, 2.0, -0.1], [-2.0, 2.0, -0.1],
        [-2.0, -2.0, 0.0], [2.0, -2.0, 0.0], [2.0, 2.0, 0.0], [-2.0, 2.0, 0.0],
    ], dtype=np.float64)
    col_t = np.array([
        [4, 5, 6], [4, 6, 7], [0, 2, 1], [0, 3, 2],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    bvh = bvh_bridge.NativeBvh(col_v, col_t)

    def _query(pts):
        n, nm, sd = bvh.query(pts)
        return n, nm, sd
    _query.native_bvh = bvh
    _query.backend = "NATIVE_BVH"

    verts = np.array([
        [-0.1, 0.0, 1.0], [0.1, 0.0, 1.0],
        [-0.1, 0.0, 0.8], [0.1, 0.0, 0.8],
    ], dtype=np.float64)
    edges = np.array([[0, 1], [2, 3], [0, 2], [1, 3], [0, 3]], dtype=np.int32)
    tris = np.array([[0, 2, 3], [0, 3, 1]], dtype=np.int32)
    pin_w = np.array([1.0, 1.0, 0.0, 0.0], dtype=np.float64)

    v_push = np.array([[0, 0, 0], [0, 0, 0], [0, 1.5, 0], [0, 1.5, 0]], dtype=np.float64)
    lyr_zero = msim.ClothLayerInput("L1", verts.copy(), edges, tris, pin_weights=pin_w, fabric_preset="SILK_CHIFFON")
    lyr_push = msim.ClothLayerInput(
        "L1", verts.copy(), edges, tris, pin_weights=pin_w, fabric_preset="SILK_CHIFFON", init_vel=v_push,
    )
    pos_zero, rec_zero = msim.solve_multilayer_cloth(
        [lyr_zero], _query, substeps=6, dt=1.0 / 180.0, return_velocities=True,
    )
    pos_push, rec_push = msim.solve_multilayer_cloth(
        [lyr_push], _query, substeps=6, dt=1.0 / 180.0, return_velocities=True,
    )
    dy_zero = float(np.mean(pos_zero[0][2:4, 1]))
    dy_push = float(np.mean(pos_push[0][2:4, 1]))
    assert dy_push > dy_zero + 0.015, f"Velocity handoff did not carry momentum: dy_push={dy_push}, dy_zero={dy_zero}"
    vel_out = rec_push["layer_velocities"][0]
    assert vel_out.shape == verts.shape and np.all(np.isfinite(vel_out))
    assert float(np.mean(vel_out[2:4, 1])) > 0.1, f"Returned velocity lost momentum: {vel_out}"

    # Verify DeformableSimSession exact-prefix checkpoint capture & restore.
    sess = solver_core.DeformableSimSession(verts, tris, edges, pin_indices=(0, 1), compute_backend="NUMPY")
    sess.step_frame(dt=1.0 / 30.0, substeps=2, iterations=4)
    p_hash = ckpt.compute_prefix_hash([{"f": 0}, {"f": 1}], solver_revision="v3.0.0")
    cp_file = WORK / "session_f1.npz"
    sess.capture_checkpoint(cp_file, 1, prefix_hash=p_hash)
    pos_saved, vel_saved = sess.pos.copy(), sess.vel.copy()
    sess.pos[:] = 99.0
    sess.vel[:] = 99.0
    sess.restore_checkpoint(cp_file, expected_prefix_hash=p_hash, expected_frame=1)
    assert np.allclose(sess.pos, pos_saved) and np.allclose(sess.vel, vel_saved)
    try:
        sess.restore_checkpoint(cp_file, expected_prefix_hash="0" * 64, expected_frame=1)
        assert False, "Expected ValueError on mismatched prefix hash"
    except ValueError:
        pass
    sess.close()
    bvh.close()
    return True


report = {"success": all(checks.values()) and bool(checks), "checks": checks, "details": details}
(OUT / "matsuri-improvements.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("ANGELO_MATSURI_IMPROVEMENTS_TEST:", json.dumps(report))
if not report["success"]:
    sys.exit(1)
print("ANGELO_MATSURI_IMPROVEMENTS_TEST_OK")
