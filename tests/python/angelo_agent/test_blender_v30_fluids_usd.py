# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for v3.0.0 Sparse Smoke/Fire, PBF Liquid Meshing, Field Particles, Native pxr.Usd OpenUSD Stage, Batch Pipeline & Engine Assets."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bmesh
import bpy
from pxr import Usd, UsdGeom

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v30-fluids-usd-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "v30-fluids-usd.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_cube(scene, name, size=1.0, loc=(0.0, 0.0, 0.0)):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _attach_procedural_gn(obj):
    ng = bpy.data.node_groups.new("ProcPillarGN", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    s_h = ng.interface.new_socket("HeightScale", in_out="INPUT", socket_type="NodeSocketFloat")
    s_h.default_value = 2.0
    s_n = ng.interface.new_socket("Segments", in_out="INPUT", socket_type="NodeSocketInt")
    s_n.default_value = 6
    s_b = ng.interface.new_socket("UseCap", in_out="INPUT", socket_type="NodeSocketBool")
    s_b.default_value = True
    gi = ng.nodes.new("NodeGroupInput")
    go = ng.nodes.new("NodeGroupOutput")
    ng.links.new(gi.outputs["Geometry"], go.inputs["Geometry"])
    mod = obj.modifiers.new("ProcPillar", "NODES")
    mod.node_group = ng
    return mod


def _write_sample_obj(path):
    lines = [
        "v 0 0 0", "v 1 0 0", "v 1 1 0", "v 0 1 0",
        "v 0 0 1", "v 1 0 1", "v 1 1 1", "v 0 1 1",
        "f 1 2 3 4", "f 5 6 7 8", "f 1 2 6 5", "f 2 3 7 6", "f 3 4 8 7", "f 4 1 5 8",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    collider = _make_cube(scene, "FluidCollider", size=0.6, loc=(0.0, 0.0, 0.3))
    emitter = _make_cube(scene, "ParticleEmitter", size=0.4, loc=(3.0, 0.0, 1.5))
    proc_obj = _make_cube(scene, "EnginePillar", size=1.0, loc=(-3.0, 0.0, 0.5))
    _attach_procedural_gn(proc_obj)
    bpy.ops.ed.undo_push(message="v30_fu_init")

    # Prepare USD paths, batch input files, and engine bridge dir
    usd_dir = OUT / "usd_stage"
    usd_dir.mkdir(parents=True, exist_ok=True)
    sub_usd = usd_dir / "hero_geo.usda"
    root_usd = usd_dir / "shot_root.usda"
    payload_usd = usd_dir / "prop_payload.usda"
    for p in (sub_usd, root_usd, payload_usd):
        if p.exists():
            p.unlink()

    # Author a standalone source sublayer + payload layer (sublayer must NEVER be modified by root overrides!)
    s_sub = Usd.Stage.CreateNew(str(sub_usd))
    UsdGeom.Xform.Define(s_sub, "/World")
    cube_p = UsdGeom.Cube.Define(s_sub, "/World/HeroCube")
    cube_p.GetSizeAttr().Set(1.0)
    s_sub.GetRootLayer().Save()
    sub_bytes_before = sub_usd.read_bytes()

    s_pay = Usd.Stage.CreateNew(str(payload_usd))
    pay_p = UsdGeom.Sphere.Define(s_pay, "/PropSphere")
    s_pay.SetDefaultPrim(pay_p.GetPrim())
    s_pay.GetRootLayer().Save()

    import shutil
    batch_in = OUT / "batch_in"
    batch_out = OUT / "batch_out"
    eng_out = OUT / "engine_bridges"
    for d in (batch_out, eng_out):
        if d.exists():
            shutil.rmtree(d)
    batch_in.mkdir(parents=True, exist_ok=True)
    obj_a = batch_in / "crate_a.obj"
    _write_sample_obj(obj_a)

    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_col = scene_queries.object_handle(collider)
    r_col = scene_queries.object_revision(window, collider)
    h_em = scene_queries.object_handle(emitter)
    r_em = scene_queries.object_revision(window, emitter)
    h_s = scene_settings.scene_handle(scene)
    r_s = scene_settings.settings_revision(scene)

    wset = [
        {"handle": h_col, "revision": r_col},
        {"handle": h_em, "revision": r_em},
        {"handle": h_s, "revision": r_s},
    ]

    ops = [
        {"kind": "fluid_smoke_fire_sim", "target": h_s, "parameters": {
            "sim_mode": "FIRE_EXPLOSION", "grid_res": 12, "domain_size_m": 2.4, "frames": 8,
            "domain_name": "FirePlumeV3", "material_blackbody": True,
        }},
        {"kind": "fluid_liquid_sim", "target": h_s, "parameters": {
            "particle_count": 96, "frames": 10, "substeps": 2,
            "collider_objects": [h_col], "surface_mesh": True, "liquid_name": "LiquidPoolV3",
        }},
        {"kind": "field_particle_sim", "target": h_s, "parameters": {
            "emitter_object": h_em, "particle_count": 64, "frames": 10,
            "collider_objects": [h_col], "system_name": "SparkFieldV3",
            "fields": [{"field_type": "SPHERICAL", "strength": 1.8, "outer_radius": 3.0, "center": [3.0, 0.0, 1.5]}],
        }},
        {"kind": "usd_stage_edit", "target": h_s, "parameters": {
            "operation": "CREATE_STAGE", "stage_path": str(root_usd), "prim_path": "/World/StageRoot",
        }},
        {"kind": "usd_stage_edit", "target": h_s, "parameters": {
            "operation": "ADD_SUBLAYER", "stage_path": str(root_usd), "sublayer_path": str(sub_usd),
        }},
        {"kind": "usd_stage_edit", "target": h_s, "parameters": {
            "operation": "SET_VARIANT", "stage_path": str(root_usd), "prim_path": "/World/HeroCube",
            "variant_set": "shading", "variant_name": "hero_gold",
        }},
        {"kind": "usd_stage_edit", "target": h_s, "parameters": {
            "operation": "TOGGLE_PAYLOAD", "stage_path": str(root_usd), "prim_path": "/World/PayloadProp",
            "payload_path": str(payload_usd), "load_payload": True,
        }},
        {"kind": "usd_stage_edit", "target": h_s, "parameters": {
            "operation": "AUTHOR_OVERRIDE", "stage_path": str(root_usd), "prim_path": "/World/HeroCube",
            "override_translate": [4.0, 2.0, 1.0], "override_color": [0.9, 0.4, 0.1, 1.0],
            "override_visibility": "INHERITED",
        }},
        {"kind": "batch_pipeline_flow", "target": h_s, "parameters": {
            "input_files": [str(obj_a)], "output_dir": str(batch_out),
            "steps": ["VALIDATE_BUDGET", "RETOPOLOGY_DECIMATE", "UV_REAL_WORLD", "EXPORT_GLB", "EXPORT_USD"],
            "max_triangles": 1000, "decimate_ratio": 0.75, "dry_run": False,
        }},
        {"kind": "engine_asset_link", "target": h_s, "parameters": {
            "operation": "UPDATE_PARAM", "target_object": "EnginePillar", "modifier_name": "ProcPillar",
            "param_name": "HeightScale", "float_val": 4.25,
        }},
        {"kind": "engine_asset_link", "target": h_s, "parameters": {
            "operation": "EXPORT_ASSET_BRIDGE", "target_object": "EnginePillar", "modifier_name": "ProcPillar",
            "target_engine": "ALL", "output_dir": str(eng_out), "stream_glb": True,
        }},
    ]

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert "FirePlumeV3" not in bpy.data.objects
    assert "LiquidPoolV3" not in bpy.data.objects
    assert not root_usd.exists(), "PREVIEW created USD stage on disk!"
    assert not (batch_out / "batch_report.json").exists(), "PREVIEW ran batch pipeline!"
    assert not (eng_out / "EnginePillar_asset.json").exists(), "PREVIEW wrote engine bridge!"

    bpy.ops.ed.undo_push(message="before_v30_fu_apply")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    # Verify Fluids & Particles
    smoke_o = bpy.data.objects.get("FirePlumeV3")
    liq_o = bpy.data.objects.get("LiquidPoolV3")
    part_o = bpy.data.objects.get("SparkFieldV3")
    assert smoke_o is not None and len(smoke_o.data.vertices) > 0 and smoke_o.active_material is not None
    assert liq_o is not None and len(liq_o.data.vertices) == 96
    deps = bpy.context.evaluated_depsgraph_get()
    liq_eval = liq_o.evaluated_get(deps).to_mesh()
    liq_faces = len(liq_eval.polygons)
    liq_o.evaluated_get(deps).to_mesh_clear()
    assert liq_faces > 0, f"PBF Liquid VolumeToMesh produced 0 faces!"
    assert part_o is not None and len(part_o.data.vertices) == 64

    # Verify OpenUSD non-destructive over layer isolation!
    assert root_usd.is_file()
    assert sub_usd.read_bytes() == sub_bytes_before, "OpenUSD override mutated source sublayer!"
    st_check = Usd.Stage.Open(str(root_usd))
    prim_h = st_check.GetPrimAtPath("/World/HeroCube")
    assert prim_h.IsValid()
    vset = prim_h.GetVariantSets().GetVariantSet("shading")
    assert vset.GetVariantSelection() == "hero_gold"
    xform = UsdGeom.Xformable(prim_h)
    ops_xf = xform.GetOrderedXformOps()
    assert any(op.GetOpType() == UsdGeom.XformOp.TypeTranslate for op in ops_xf)

    # Verify Batch Pipeline outputs
    rep = json.loads((batch_out / "batch_report.json").read_text(encoding="utf-8"))
    assert rep["passed_assets"] == 1
    assert (batch_out / "crate_a_processed.glb").is_file()
    assert (batch_out / "crate_a_processed.usda").is_file()

    # Verify Engine Asset Bridges (Unity C#, Godot 4 @tool, Unreal DataAsset JSON, GLB) + HeightScale == 4.25
    from angelo_agent import engine_asset_ops as ea_ops
    assert ea_ops._safe_id("class").startswith("p_")
    assert ea_ops._safe_id("123; rm -rf /").startswith("p_")
    assert ";" not in ea_ops._safe_id("foo; bar // baz")
    eng_man = json.loads((eng_out / "EnginePillar_asset.json").read_text(encoding="utf-8"))
    assert len(eng_man["params"]) == 3
    h_param = next(pr for pr in eng_man["params"] if pr["name"] == "HeightScale")
    assert abs(float(h_param["value"]) - 4.25) < 1e-4, f"Expected HeightScale=4.25 after UPDATE_PARAM, got {h_param}"
    cs_txt = (eng_out / "AngeloAsset_EnginePillar.cs").read_text(encoding="utf-8")
    gd_txt = (eng_out / "angelo_asset_enginepillar.gd").read_text(encoding="utf-8")
    assert "UnityWebRequest" in cs_txt and "8420" in cs_txt
    assert "HTTPRequest" in gd_txt and "8420" in gd_txt
    expected_eng_files = [
        eng_out / "AngeloAsset_EnginePillar.cs",
        eng_out / "angelo_asset_enginepillar.gd",
        eng_out / "AngeloAsset_EnginePillar.ue.json",
        eng_out / "EnginePillar_live.glb",
    ]
    for fp_chk in expected_eng_files:
        assert fp_chk.is_file(), f"Missing bridge file: {fp_chk}"

    smoke_voxels = len(smoke_o.data.vertices)
    part_count = len(part_o.data.vertices)
    usd_var = vset.GetVariantSelection()

    # Verify live V30PipelineCard export_engine action on EnginePillar
    from angelo_agent import card_scene, v30_pipeline_ui
    bpy.context.view_layer.objects.active = bpy.data.objects["EnginePillar"]
    bpy.data.objects["EnginePillar"].select_set(True)
    pipe_src = v30_pipeline_ui._V30PipelineSource(card_scene.resolve(bpy.context))
    ok_eng, _k, _t, _b = pipe_src.apply("export_engine", "GODOT")
    assert ok_eng, f"V30PipelineCard export_engine failed: {_t}"

    # Verify 1-step Undo removes generated fluid/particle objects cleanly
    bpy.ops.ed.undo()
    assert "FirePlumeV3" not in bpy.data.objects
    assert "LiquidPoolV3" not in bpy.data.objects
    assert "SparkFieldV3" not in bpy.data.objects

    return {
        "smoke_voxels": smoke_voxels,
        "liquid_surface_faces": liq_faces,
        "particles": part_count,
        "usd_sublayer_untouched": True,
        "usd_variant": usd_var,
        "batch_passed": rep["passed_assets"],
        "engine_bridge_files": len(expected_eng_files) + 1,
        "undo_clean": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_V30_FLUIDS_USD_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
