# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for v2.7.0 Terrain Erosion, NavMesh Crowds, Sculpt Layers, Seamless Textures, AST Math GeoNodes, Attribute Viz & Native CAD."""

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
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v27-world-cad-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "v27-world-cad.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from angelo_agent.cad_import_ops import _detect_and_parse_cad  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.sculpt_proc_ops import validate_math_expression  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

SAMPLE_STEP = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('Box'),'2;1');
ENDSEC;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,0.));
#2=CARTESIAN_POINT('',(200.,0.,0.));
#3=CARTESIAN_POINT('',(200.,100.,0.));
#4=CARTESIAN_POINT('',(0.,100.,0.));
#10=VERTEX_POINT('',#1);
#11=VERTEX_POINT('',#2);
#12=VERTEX_POINT('',#3);
#13=VERTEX_POINT('',#4);
#20=EDGE_CURVE('',#10,#11,#99,.T.);
#21=EDGE_CURVE('',#11,#12,#99,.T.);
#22=EDGE_CURVE('',#12,#13,#99,.T.);
#23=EDGE_CURVE('',#13,#10,#99,.T.);
#30=ORIENTED_EDGE('',*,*,#20,.T.);
#31=ORIENTED_EDGE('',*,*,#21,.T.);
#32=ORIENTED_EDGE('',*,*,#22,.T.);
#33=ORIENTED_EDGE('',*,*,#23,.T.);
#40=EDGE_LOOP('',(#30,#31,#32,#33));
ENDSEC;
END-ISO-10303-21;
"""

SAMPLE_DXF = """0
SECTION
2
ENTITIES
0
3DFACE
10
0.0
20
0.0
30
0.0
11
100.0
21
0.0
31
0.0
12
100.0
22
100.0
32
50.0
13
0.0
23
100.0
33
50.0
0
ENDSEC
0
EOF
"""

SAMPLE_IGES = """                                                                        S      1
110,0.0,0.0,0.0,100.0,0.0,0.0,0,0;                                     P      1
110,100.0,0.0,0.0,100.0,50.0,0.0,0,0;                                  P      2
110,100.0,50.0,0.0,0.0,0.0,0.0,0,0;                                    P      3
"""


def _make_grid(scene, name, segs=10, size=2.0, loc=(0.0, 0.0, 0.0)):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=segs, y_segments=segs, size=size * 0.5)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    scene.collection.objects.link(obj)
    return obj


def _run_suite():
    # 1. Verify AST Math Sandbox refuses code injection & CAD parsers handle STEP/IGES/DXF + honest binary refusal
    for bad_expr in (
        "__import__('os').system('echo pwn')", "eval('1+1')", "open('/etc/passwd')", "x.__class__",
        "sin(x, y)", "pow(x)", "'abc' + x", "True + x", "sin + 1",
        "sin(" * 28 + "x" + ")" * 28,
    ):
        try:
            validate_math_expression(bad_expr)
            raise AssertionError(f"AST sandbox allowed dangerous expression: {bad_expr}")
        except (ValueError, RefusalError):
            pass

    _f1, v_ig, _fi, e_ig = _detect_and_parse_cad(None, SAMPLE_IGES, "IGES", 0.001)
    assert len(v_ig) >= 3 and len(e_ig) >= 3
    _f2, v_dx, f_dx, _ed = _detect_and_parse_cad(None, SAMPLE_DXF, "DXF", 0.001)
    assert len(v_dx) == 4 and len(f_dx) == 1
    bad_dwg = OUT / "fake.dwg"
    bad_dwg.write_bytes(b"AC1032\x00\x01\x02\x03BINARY_DWG")
    try:
        _detect_and_parse_cad(str(bad_dwg), None, "DWG", 0.001)
        raise AssertionError("Binary DWG should honestly refuse with UNSUPPORTED")
    except RefusalError as err:
        assert err.code == "UNSUPPORTED"

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    terr = _make_grid(scene, "TerrainMesh", segs=8, size=10.0)
    sculpt = _make_grid(scene, "SculptSlab", segs=8, size=2.0, loc=(15.0, 0.0, 0.0))
    tex_obj = _make_grid(scene, "TexTile", segs=2, size=2.0, loc=(20.0, 0.0, 0.0))
    math_obj = _make_grid(scene, "MathWave", segs=8, size=2.0, loc=(25.0, 0.0, 0.0))
    bpy.ops.ed.undo_push(message="v27_wc_init")

    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    hs = {o.name: (scene_queries.object_handle(o), scene_queries.object_revision(window, o))
          for o in (terr, sculpt, tex_obj, math_obj)}
    h_s = scene_settings.scene_handle(scene)
    r_s = scene_settings.settings_revision(scene)
    wset = [{"handle": h, "revision": r} for h, r in hs.values()] + [{"handle": h_s, "revision": r_s}]

    step_path = OUT / "bracket.stp"
    step_path.write_text(SAMPLE_STEP, encoding="utf-8")

    ops = [
        {"kind": "terrain_erosion_sim", "target": hs["TerrainMesh"][0], "parameters": {
            "grid_size": 24, "terrain_size_m": 24.0, "height_scale": 5.0,
            "hydraulic_steps": 18, "thermal_steps": 8, "seed": 27, "bake_masks": True,
        }},
        {"kind": "crowd_navmesh_sim", "target": h_s, "parameters": {
            "terrain_object": hs["TerrainMesh"][0], "agent_count": 6, "frames": 12,
            "max_slope_deg": 40.0, "agent_radius_m": 0.35, "crowd_prefix": "Walker",
        }},
        {"kind": "sculpt_layer_ops", "target": hs["SculptSlab"][0], "parameters": {
            "operation": "STAMP_BRUSH", "layer_name": "Bulge", "brush_type": "INFLATE",
            "center": [0.0, 0.0, 0.0], "radius": 0.8, "brush_strength": 0.3,
        }},
        {"kind": "proc_texture_graph", "target": hs["TexTile"][0], "parameters": {
            "pattern": "BRICK_MORTAR", "resolution": 128, "scale": 4.0, "material_name": "TileMat",
        }},
        {"kind": "geonodes_math_expr", "target": hs["MathWave"][0], "parameters": {
            "expression": "sin(x * 2.0) * 0.25", "output_target": "OFFSET_Z", "modifier_name": "WaveGN",
        }},
        {"kind": "attribute_visualizer", "target": hs["TerrainMesh"][0], "parameters": {
            "attribute_name": "angelo_flow_mask", "mode": "BOTH", "palette": "TURBO", "arrow_scale": 0.3,
        }},
        {"kind": "cad_import_ops", "target": h_s, "parameters": {
            "format": "STEP", "filepath": str(step_path), "unit_scale_m": 0.001,
            "object_name": "BracketSTEP", "create_live_dimensions": True,
        }},
    ]

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert "BracketSTEP" not in bpy.data.objects, "PREVIEW materialized CAD object!"
    assert not any(o.name.startswith("Walker") for o in bpy.data.objects), "PREVIEW materialized crowd!"
    assert "WaveGN" not in math_obj.modifiers, "PREVIEW added live GeoNodes modifier!"

    bpy.ops.ed.undo_push(message="before_v27_wc_apply")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    live_terr = bpy.data.objects["TerrainMesh"]
    assert "angelo_flow_mask" in live_terr.data.attributes
    assert "angelo_cliff_mask" in live_terr.data.attributes
    assert "angelo_sediment_mask" in live_terr.data.attributes
    assert "Angelo_Heatmap" in live_terr.data.color_attributes

    walkers = [o for o in bpy.data.objects if o.name.startswith("Walker")]
    assert len(walkers) >= 2, f"Expected crowd walkers, got {len(walkers)}"
    min_sep = min(
        (walkers[i].location - walkers[j].location).length
        for i in range(len(walkers)) for j in range(i + 1, len(walkers))
    )
    assert min_sep >= 0.35, f"Crowd agents interpenetrated in live scene: min_sep={min_sep:.4f}"

    live_sculpt = bpy.data.objects["SculptSlab"]
    max_sc_z = max(abs(v.co.z) for v in live_sculpt.data.vertices)
    assert max_sc_z > 0.05, f"Sculpt layer did not displace slab: {max_sc_z}"

    live_tex = bpy.data.objects["TexTile"]
    assert live_tex.active_material is not None and live_tex.active_material.name.startswith("TileMat")

    # Verify evaluated Geometry Nodes math expression matches sin(x * 2.0) * 0.25!
    live_math = bpy.data.objects["MathWave"]
    assert "WaveGN" in live_math.modifiers
    deps = bpy.context.evaluated_depsgraph_get()
    eval_me = live_math.evaluated_get(deps).to_mesh()
    errs = [abs(v.co.z - np.sin(v.co.x * 2.0) * 0.25) for v in eval_me.vertices]
    live_math.evaluated_get(deps).to_mesh_clear()
    max_math_err = max(errs)
    assert max_math_err < 1e-3, f"Evaluated GeoNodes math expression mismatch: {max_math_err}"

    # Verify CAD STEP import + live 3-axis caliper dimension bars
    cad_o = bpy.data.objects.get("BracketSTEP")
    assert cad_o is not None and len(cad_o.data.vertices) == 4 and len(cad_o.data.polygons) >= 1
    dim_o = bpy.data.objects.get("BracketSTEP_Dimensions")
    assert dim_o is not None and dim_o.type == "CURVE" and len(dim_o.data.splines) == 3

    terr_verts = len(live_terr.data.vertices)
    cad_verts = len(cad_o.data.vertices)
    cad_bars = len(dim_o.data.splines)

    # Verify 1-step clean Undo
    bpy.ops.ed.undo()
    assert "BracketSTEP" not in bpy.data.objects
    assert "BracketSTEP_Dimensions" not in bpy.data.objects
    assert not any(o.name.startswith("Walker") for o in bpy.data.objects)
    assert "WaveGN" not in bpy.data.objects["MathWave"].modifiers

    return {
        "terrain_verts": terr_verts,
        "crowd_agents": len(walkers),
        "sculpt_max_z": round(max_sc_z, 4),
        "math_expr_max_err": round(float(max_math_err), 6),
        "cad_step_verts": cad_verts,
        "cad_dim_bars": cad_bars,
        "ast_sandbox_refused_all": True,
        "binary_dwg_honest_refusal": True,
        "undo_clean": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_V27_WORLD_CAD_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
