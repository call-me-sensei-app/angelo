# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for APVM-Lite (Pillar I) and APVM Optimizer & Proxy Validator (Pillar II-A)."""

import json
import math
import tempfile
import unittest
from pathlib import Path

from angelo_agent import (
    apvm_lite,
    apvm_optimizer,
    headless_fast_path,
    perf_flags,
    program_spec,
    tool_specs,
)

SCN_HANDLE = "scn:0123456789abcdef0123456789abcdef:1"
SCN_BASE = {"write_set": [{"handle": SCN_HANDLE, "revision": "rev_1"}]}


def _validate_real(compiled):
    """Validate compiled program against REAL tool_specs.validate_call (splitting host post if present)."""
    clean, host_post = headless_fast_path.extract_host_post_actions(compiled)
    validated = tool_specs.validate_call("angelo_scene_program", clean)
    return validated, host_post


class TestApvmSecurityBoundary(unittest.TestCase):
    """Verify strict restricted-AST security boundary blocks every escape and DoS vector."""

    def _assert_rejected(self, script, match=None):
        with self.assertRaises(apvm_lite.ApvmError) as ctx:
            apvm_lite.compile_script_to_program(script)
        if match:
            self.assertRegex(str(ctx.exception).lower(), match)

    def test_imports_forbidden(self):
        self._assert_rejected("import os\nbox()", "disallowed construct")
        self._assert_rejected("from pathlib import Path\nbox()", "disallowed construct")

    def test_dunder_and_mro_escape_forbidden(self):
        self._assert_rejected("x = ().__class__.__mro__\nbox()", "private attribute|forbidden")
        self._assert_rejected("x = (1).__class__\nbox()", "private attribute")
        self._assert_rejected("_secret = 1\nbox()", "forbidden identifier")
        self._assert_rejected("def _bad(): return 1\nbox()", "forbidden function")

    def test_eval_exec_open_builtins_forbidden(self):
        for bad in ("eval('1+1')", "exec('pass')", "open('/etc/passwd')", "compile('1','','eval')",
                    "__import__('os')", "getattr(box, 'x')", "globals()", "locals()", "type(1)"):
            self._assert_rejected(f"{bad}\nbox()")

    def test_str_format_escape_blocked(self):
        self._assert_rejected('s = "{0.__class__}".format(())\nbox()', "not allowed")

    def test_while_loop_forbidden(self):
        self._assert_rejected("while True:\n    pass\n", "disallowed construct")

    def test_forbidden_statements(self):
        for bad in ("class A:\n    pass", "try:\n    box()\nexcept Exception:\n    pass",
                    "raise ValueError()", "with box() as b:\n    pass", "x = lambda a: a + 1",
                    "@dec\ndef f(): return 1", "def f(*args): return args", "def f(**kw): return kw"):
            self._assert_rejected(bad)

    def test_huge_range_and_collection_caps(self):
        self._assert_rejected("for i in range(10**9):\n    pass\n", "exceeds limit")
        self._assert_rejected("x = 'a' * 100000\nbox()", "exceeds limit")
        self._assert_rejected("x = [0] * 100000\nbox()", "exceeds limit")
        self._assert_rejected("x = 2 ** 100000\nbox()", "exceeds limit")
        self._assert_rejected("a = [1]\nfor i in range(20):\n    a = a + a\nbox()", "exceeds limit")

    def test_vm_step_limit_and_call_depth(self):
        self._assert_rejected(
            "s = 0\nfor i in range(500):\n    for j in range(500):\n        s += 1\nbox()",
            "vm steps",
        )
        self._assert_rejected("def f(n):\n    return f(n + 1)\nf(0)\nbox()", "call depth")

    def test_script_size_and_ast_node_caps(self):
        self._assert_rejected("x = 1\n" * 6000, "characters|ast nodes")
        self._assert_rejected("x = " + " + ".join(["1"] * 1200) + "\nbox()", "ast nodes")

    def test_private_attr_on_dsl_objects_blocked(self):
        self._assert_rejected("b = box()\nx = b._b\n", "private attribute")
        self._assert_rejected("b = box()\nx = b.nonexistent\n", "not allowed")

    def test_empty_or_no_ops_rejected(self):
        self._assert_rejected("")
        self._assert_rejected("x = 1 + 2")

    def test_syntax_error_reports_lineno(self):
        with self.assertRaises(apvm_lite.ApvmError) as ctx:
            apvm_lite.compile_script_to_program("x = 1\ny = (\n")
        self.assertIsNotNone(ctx.exception.lineno)


class TestApvmDomainEndToEndValidation(unittest.TestCase):
    """Compile real 4-domain 3D scripts and validate EVERY op against tool_specs.validate_call."""

    def test_cad_five_hole_flange(self):
        script = """
flange = cyl("Flange", r=0.10, h=0.02, segs=48, at=(0, 0, 0.01))
holes = [
    cyl(f"BoltHole_{i}", r=0.01, h=0.05, segs=24, at=(0.06 * cos(a), 0.06 * sin(a), 0.01))
    for i, a in enumerate(angles(5))
]
center = cyl("CenterBore", r=0.025, h=0.05, segs=32, at=(0, 0, 0.01))
flange = flange - holes
flange = flange - center
steel = mat("MachinedSteel", color=(0.72, 0.74, 0.78), metal=0.92, rough=0.22)
flange.bevel(width=0.0015, segments=2).shade("AUTO_SMOOTH").mat(steel)
measure("DIMENSIONS", flange)
assert_check("watertight", target=flange)
deliver(glb="flange.glb")
"""
        prog, meta = apvm_lite.compile_script_with_meta(script)
        validated, host_post = _validate_real(prog)
        kinds = [op["kind"] for op in validated["operations"]]
        self.assertEqual(kinds.count("mesh_boolean"), 2)
        self.assertEqual(kinds.count("object_delete"), 6)
        self.assertIn("modifier_add", kinds)
        self.assertIn("object_shade", kinds)
        self.assertEqual(kinds.count("material_principled"), 1)
        # 5 identical bolt holes -> 1 prototype + 4 linked duplicates!
        self.assertGreaterEqual(meta["optimizer"]["instanced_count"], 4)
        self.assertEqual(meta["proxy_summary"]["object_count"], 1)
        self.assertEqual(meta["proxy_summary"]["warnings"], [])
        self.assertTrue(meta["proxy_summary"]["grounded"])
        self.assertEqual(host_post["export"][0]["output"], "flange.glb")
        self.assertEqual(host_post["assert"][0]["kind"], "watertight")

    def test_lookdev_three_sphere_checker_cycles(self):
        script = """
chk = checker_mat("StudioFloor", color1=(0.85, 0.85, 0.85), color2=(0.12, 0.12, 0.12), scale=12.0, rough=0.4)
floor = plane("Floor", size=(12.0, 12.0), at=(0, 0, 0), mat=chk)
chrome = mat("Chrome", color=(0.95, 0.95, 0.95), metal=1.0, rough=0.05)
clay = mat("Clay", color=(0.65, 0.55, 0.48), metal=0.0, rough=0.75)
glass = mat("Glass", color=(0.98, 0.99, 1.0), metal=0.0, rough=0.02, ior=1.52, transmission=0.95)
for name, x, m in [("ChromeBall", -1.4, chrome), ("ClayBall", 0.0, clay), ("GlassBall", 1.4, glass)]:
    sphere(name, r=0.5, segs=48, rings=24, at=(x, 0, 0.5), mat=m).shade("SMOOTH")
cam = camera("HeroCam", at=(0, -4.5, 1.4), look_at=(0, 0, 0.5), lens=65.0)
light("Key", kind="AREA", energy=280.0, at=(3.0, -2.5, 4.0), look_at=(0, 0, 0.5), size=2.2, color=(1.0, 0.96, 0.9))
sky(elevation_deg=25.0, rotation_deg=40.0, strength=0.8, aerosol_density=1.2)
cycles(samples=64, device="GPU", denoise=True, resolution=(1024, 768), transparent=False)
deliver(renders=[shot("lookdev.png", camera=cam, res=(1024, 768), samples=64)])
"""
        prog, meta = apvm_lite.compile_script_with_meta(script, base_args=SCN_BASE)
        validated, host_post = _validate_real(prog)
        kinds = [op["kind"] for op in validated["operations"]]
        self.assertIn("node_graph_patch", kinds)
        self.assertIn("world_configure", kinds)
        self.assertIn("property_set", kinds)
        self.assertIn("camera_create", kinds)
        self.assertIn("light_create", kinds)
        # Verify sky degrees -> radians conversion
        sky_op = next(op for op in validated["operations"] if op["kind"] == "world_configure")
        self.assertAlmostEqual(sky_op["parameters"]["sky"]["sun_elevation"], math.radians(25.0), places=5)
        self.assertEqual(host_post["render"][0]["output"], "lookdev.png")
        self.assertEqual(meta["proxy_summary"]["warnings"], [])

    def test_environment_courtyard_columns_treegen_weathering(self):
        script = """
stone = mat("WeatheredStone", color=(0.58, 0.55, 0.50), rough=0.78)
ground = plane("CourtyardGround", size=24.0, at=(0, 0, 0), mat=stone)
cols = []
for i, x in enumerate(linspace(-6.0, 6.0, 4)):
    c = cyl(f"Column_{i}", r=0.35, h=4.2, segs=24, at=(x, 4.0, 2.1), mat=stone)
    cols.append(c)
tree(species="English Oak", height=5.5, detail="SCENE", seed=7, at=(0, -2.0, 0), name="CourtyardOak")
weather(cols, ground=ground, preset="MOSSY_RUIN", apply_shader=True)
sky(elevation_deg=32.0, rotation_deg=110.0, strength=1.1)
camera("CourtyardCam", at=(0, -11, 3.2), look_at=(0, 1.0, 2.0), lens=35.0)
deliver(glb="courtyard.glb", save="courtyard.blend")
"""
        prog, meta = apvm_lite.compile_script_with_meta(script, base_args=SCN_BASE)
        validated, host_post = _validate_real(prog)
        kinds = [op["kind"] for op in validated["operations"]]
        # All 5 stone objects share ONE material_principled via `also`!
        self.assertEqual(kinds.count("material_principled"), 1)
        mat_op = next(op for op in validated["operations"] if op["kind"] == "material_principled")
        self.assertEqual(len(mat_op["parameters"]["also"]), 4)
        # 4 identical columns -> 1 prototype + 3 linked duplicates!
        self.assertEqual(meta["optimizer"]["instanced_count"], 3)
        self.assertIn("treegen_studio", kinds)
        self.assertEqual(kinds.count("weathering_ops"), 2)
        self.assertEqual(validated["post"]["save"], "courtyard.blend")
        self.assertEqual(host_post["export"][0]["output"], "courtyard.glb")

    def test_anime_character_studio_pipeline(self):
        script = """
hero = anime_hero(style="GENSHIN_TALL", body_type="FEMALE", height_m=1.65, pose="A_POSE", at=(0, 0, 0), rot_deg=(0, 0, 15))
eyes = anime_eyes(hero, iris_color=[0.2, 0.55, 0.9, 1.0])
top = anime_garment(hero, preset="TUNIC_TOP", color=[0.95, 0.95, 0.98, 1.0])
skirt = anime_garment(hero, preset="PLEATED_SKIRT", color=[0.18, 0.24, 0.45, 1.0])
hair = anime_hair(hero, hair_color=[0.12, 0.14, 0.25, 1.0])
cam = camera("Portrait", at=(0, -2.6, 1.35), look_at=(0, 0, 1.25), lens=85.0)
"""
        prog = apvm_lite.compile_script_to_program(script, base_args=SCN_BASE)
        validated, _ = _validate_real(prog)
        kinds = [op["kind"] for op in validated["operations"]]
        self.assertEqual(kinds, [
            "anime_character_base", "anime_eye_kit", "anime_garment_fit",
            "anime_garment_fit", "anime_hair_style", "camera_create",
        ])

    def test_procedural_meshes_studios_functions_and_escape_hatch(self):
        script = """
def make_pyramid(name, pos):
    verts = [[-0.5, -0.5, 0.0], [0.5, -0.5, 0.0], [0.5, 0.5, 0.0], [-0.5, 0.5, 0.0], [0.0, 0.0, 1.0]]
    faces = [[0, 3, 2, 1], [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]]
    return mesh(name, verts=verts, faces=faces, at=pos, uvs="BOX")

p1 = make_pyramid("Pyr1", (-2, 0, 0))
p2 = make_pyramid("Pyr2", (2, 0, 0))
prof = profile("ExtrudedHex", shape={"kind": "regular", "sides": 6, "radius": 0.4}, op="EXTRUDE", depth=0.5, at=(0, 2, 0))
surf = surface("Wave", x="=u", y="=v", z="=0.2*sin(u)*cos(v)", u_range=[-1.0, 1.0], v_range=[-1.0, 1.0], u_steps=8, v_steps=8, at=(0, -2, 0))
terr = terrain("Hills", size=(6.0, 6.0), res=(8, 8), height="=0.3*fbm(x*0.5,y*0.5)", at=(0, 0, -1))
stairs = generate("STAIRS", steps=6, rise=0.18, run=0.28, width=1.2, at=(4, 0, 0))
post = box("Post", size=(0.15, 0.15, 1.0), at=(-4, 0, 0.5))
repeat(source=post, mode="LINEAR", count=3, step=[0.0, 1.0, 0.0])
# CSG UNION & INTERSECT + parent + raw op() escape hatch
a = box("A", size=1.0, at=(0, 5, 0.5))
b = sphere("B", r=0.6, at=(0.3, 5, 0.5))
a = a + b
c = box("C", size=1.2, at=(0, 5, 0.5))
a = a & c
a.subsurf(levels=1, render_levels=2).parent(stairs)
op("object_shade", a, mode="FLAT")
"""
        prog, meta = apvm_lite.compile_script_with_meta(script)
        validated, _ = _validate_real(prog)
        kinds = [op["kind"] for op in validated["operations"]]
        for expected in ("mesh_from_data", "mesh_profile", "mesh_parametric", "mesh_heightfield",
                         "generate", "repeat", "mesh_boolean", "parent_set", "object_shade"):
            self.assertIn(expected, kinds)
        # p1 and p2 are identical mesh_from_data with no post-material -> auto-instanced!
        self.assertGreaterEqual(meta["optimizer"]["instanced_count"], 1)


class TestApvmOptimizerPasses(unittest.TestCase):
    """Direct tests of all 4 Phase 2-A optimizer passes and soundness guarantees."""

    def test_transform_fusion_folds_chained_set_transforms(self):
        script = 'b = box("Crate", size=1.0).at(1, 2, 3).rot(0, 0, 90, deg=True).scale(2, 1, 0.5)'
        prog_raw = apvm_lite.compile_script_to_program(script, optimize=False)
        prog_opt, meta = apvm_lite.compile_script_with_meta(script, optimize=True)
        self.assertEqual(len(prog_raw["operations"]), 4)
        self.assertEqual(len(prog_opt["operations"]), 1)
        self.assertEqual(meta["optimizer"]["transforms_fused"], 3)
        p = prog_opt["operations"][0]["parameters"]
        self.assertEqual(p["location"], [1.0, 2.0, 3.0])
        self.assertAlmostEqual(p["rotation"][2], math.pi / 2, places=6)
        self.assertEqual(p["scale"], [2.0, 1.0, 0.5])
        _validate_real(prog_opt)

    def test_material_coalescing_merges_and_chunks_over_32(self):
        ops = []
        for i in range(35):
            ops.append({"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": f"B{i}", "alias": f"b{i}", "size": 0.5, "location": [float(i), 0.0, 0.25]}})
            ops.append({"kind": "material_principled", "target": f"$b{i}", "parameters": {"name": "SharedPaint", "inputs": {"Base Color": [0.2, 0.6, 0.9, 1.0], "Roughness": 0.4}}})
        opt_ops, _, meta = apvm_optimizer.optimize_program(ops)
        mp_ops = [op for op in opt_ops if op["kind"] == "material_principled"]
        ma_ops = [op for op in opt_ops if op["kind"] == "material_assign"]
        self.assertEqual(len(mp_ops), 1)
        self.assertEqual(len(mp_ops[0]["parameters"]["also"]), 31)
        self.assertEqual(len(ma_ops), 1)
        self.assertEqual(len(ma_ops[0]["parameters"]["also"]), 2)
        self.assertEqual(meta["optimizer"]["materials_coalesced"], 33)
        _validate_real({"mode": "APPLY", "operations": opt_ops})

    def test_auto_instancing_respects_deleted_proto_and_distinct_materials(self):
        # Sequential hole cut + delete per loop iteration must NEVER reference deleted proto!
        script = """
base = box("Plate", size=(2.0, 2.0, 0.2), at=(0, 0, 0.1))
for i in range(3):
    h = cyl(f"Cut_{i}", r=0.1, h=0.5, at=(i * 0.5 - 0.5, 0, 0.1))
    base = base - h
red = mat("Red", color=(0.9, 0.1, 0.1))
blue = mat("Blue", color=(0.1, 0.1, 0.9))
box("RedBox", size=0.5, at=(-2, 0, 0.25), mat=red)
box("BlueBox", size=0.5, at=(2, 0, 0.25), mat=blue)
"""
        prog, meta = apvm_lite.compile_script_with_meta(script, optimize=True)
        _validate_real(prog)
        # Neither deleted sequential cutters nor differently-colored boxes should be linked!
        self.assertEqual(meta["optimizer"]["instanced_count"], 0)

    def test_auto_instancing_with_rotation_and_scale_diff(self):
        script = """
for i in range(4):
    box(f"Beam_{i}", size=(1.0, 0.2, 0.2), at=(0, i * 1.0, 0.1), rot_deg=(0, 0, i * 15.0))
"""
        prog, meta = apvm_lite.compile_script_with_meta(script, optimize=True)
        _validate_real(prog)
        self.assertEqual(meta["optimizer"]["instanced_count"], 3)
        dup_ops = [op for op in prog["operations"] if op["kind"] == "object_duplicate"]
        self.assertEqual(len(dup_ops), 3)
        self.assertTrue(all(op["parameters"]["linked"] is True for op in dup_ops))

    def test_proxy_bounds_detects_zero_scale_nan_and_degenerate_mesh(self):
        ops = [
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "bad_scale", "size": 1.0, "scale": [0.0, 1.0, 1.0]}},
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "nan_box", "size": 1.0, "location": [float("nan"), 0.0, 0.0]}},
            {"kind": "mesh_from_data", "target": None, "parameters": {"alias": "tiny_mesh", "verts": [[0, 0, 0], [1, 0, 0]]}},
        ]
        summary = apvm_optimizer.analyze_proxy_bounds(ops)
        joined = " | ".join(summary["warnings"]).lower()
        self.assertIn("zero or near-zero scale", joined)
        self.assertIn("non-finite", joined)
        self.assertIn("degenerate mesh_from_data", joined)


class TestApvmFeatureFlagsAndTelemetry(unittest.TestCase):
    """Verify perf_flags gating (ANGELO_P1_APVM, ANGELO_P2_CPP_CAD_BRIDGE) and JSONL trace."""

    def test_apvm_disabled_flag_raises(self):
        with self.assertRaises(apvm_lite.ApvmDisabledError):
            apvm_lite.compile_script_to_program("box()", environ={"ANGELO_P1_APVM": "0"})

    def test_p2_flag_toggles_optimizer(self):
        script = "for i in range(4):\n    box(f'B{i}', size=1.0).at(i * 2.0, 0, 0.5)\n"
        prog_off, meta_off = apvm_lite.compile_script_with_meta(script, environ={"ANGELO_P2_CPP_CAD_BRIDGE": "0"})
        prog_on, meta_on = apvm_lite.compile_script_with_meta(script, environ={"ANGELO_P2_CPP_CAD_BRIDGE": "1"})
        self.assertNotIn("optimizer", meta_off)
        self.assertEqual(len(prog_off["operations"]), 8)  # 4 create + 4 transform
        self.assertEqual(len(prog_on["operations"]), 4)   # 4 transforms fused + 3 instanced!
        self.assertEqual(meta_on["optimizer"]["transforms_fused"], 4)
        self.assertEqual(meta_on["optimizer"]["instanced_count"], 3)
        _validate_real(prog_off)
        _validate_real(prog_on)

    def test_trace_telemetry_written_when_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "trace.jsonl"
            env = {"ANGELO_TRACE_LOG": str(log_path), "ANGELO_TRACE_TELEMETRY": "1"}
            apvm_lite.compile_script_to_program("box('TraceCube', at=(0, 0, 0.5))", environ=env)
            lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            rec = json.loads(lines[0])
            self.assertEqual(rec["stage"], "apvm_compile")
            self.assertEqual(rec["tool"], "angelo_scene_program")
            self.assertIn("ms", rec)

    def test_all_primitives_duplicate_join_shader_patch_and_base_args_merge(self):
        script = """
m = mat("Metal", color=(0.8, 0.7, 0.5), metal=0.85, rough=0.3)
c1 = cone("ConeA", r1=0.4, r2=0.1, h=1.0, at=(0, 0, 0.5), mat=m)
c2 = c1.duplicate(at=(2, 0, 0.5), rot_deg=(0, 0, 45), scale=1.2, linked=True)
ic = ico("Gem", r=0.3, subdiv=2, at=(-2, 0, 0.5))
tr = torus("Ring", major=0.6, minor=0.1, at=(0, 2, 0.5))
gr = grid("Grid", size=4.0, x_segs=4, y_segs=4, at=(0, -2, 0))
ic.join([tr])
shader_patch(c1, m, [
    {"op": "add", "node": "Noise", "type": "ShaderNodeTexNoise"},
    {"op": "link", "from_node": "Noise", "from_socket": "Fac", "to_node": "Principled BSDF", "to_socket": "Roughness"},
])
# Also test dict.items() & zip() & noise/math builtins
vals = {k: round(clamp(lerp(0.0, 1.0, smoothstep(0.0, 1.0, v)) + 0.01 * noise(v, 0.5) + 0.01 * fbm(v, 0.5) + 0.01 * hash1(i), 0.0, 1.0), 4)
        for i, (k, v) in enumerate(zip(["a", "b"], [0.25, 0.75]))}
for k, v in vals.items():
    pass
measure("VOLUME", c1)
deliver(checkpoint="v1")
"""
        prog = apvm_lite.compile_script_to_program(
            script,
            base_args={"mode": "APPLY", "on_error": "SKIP", "post": {"measure": [{"kind": "BOUNDS", "target": "$grid"}]}},
        )
        self.assertEqual(prog["on_error"], "SKIP")
        prog_for_val = {k: v for k, v in prog.items() if k != "on_error"}
        validated, host_post = _validate_real(prog_for_val)
        self.assertEqual(len(validated["post"]["measure"]["measurements"]), 2)
        self.assertEqual(host_post["checkpoint"], "v1")
        kinds = [op["kind"] for op in validated["operations"]]
        self.assertIn("object_duplicate", kinds)
        self.assertIn("object_join", kinds)
        self.assertIn("node_graph_patch", kinds)

    def test_safe_import_math_hex_colors_positional_prims_and_tuple_mesh(self):
        script = """
import math
from math import sin, cos, pi
c = box(4.0, 1.0, 3.0).bevel(0.125, 3).shade("SMOOTH").mat("M1", color="#4080bf", roughness=0.3, metallic=0.4)
s = sphere(0.5, at=(1.2, 0.0, 0.5)).mat("Wax", color=0.8, subsurface=1.0)
h = cyl(0.25, 1.0, at=(0, 0, 0))
flange = box("Flange", (4.0, 4.0, 0.4)) - h
verts = [(cos(a), sin(a), 0.0) for a in angles(4)]
faces = [(0, 1, 2, 3)]
gm = mesh("Quad", verts=verts, faces=faces)
t = tree("English Oak", height=4.5, detail="SCENE").at(-3.0, 2.0, 0.0)
"""
        prog = apvm_lite.compile_script_to_program(script, base_args=SCN_BASE)
        validated, _ = _validate_real(prog)
        kinds = [op["kind"] for op in validated["operations"]]
        self.assertIn("mesh_from_data", kinds)
        self.assertIn("treegen_studio", kinds)
        # TreeGen .at() fused cleanly into inline treegen_studio location (zero trailing transform!).
        tg = next(op for op in validated["operations"] if op["kind"] == "treegen_studio")
        self.assertEqual(tg["parameters"]["location"], [-3.0, 2.0, 0.0])
        self.assertNotIn("transform", kinds)

    def test_live_friction_fixes_exp_neg_pow_mat_light_sky_cycles_and_large_mesh(self):
        script = """
h_txt = help()
w = exp(-2.5) + (e ** -81.0)
b = box("BrassHub", (1.0, 1.0, 0.2)).mat("Brass", (0.85, 0.65, 0.2), 0.2, 0.95)
verts, faces = [], []
for i in range(100):
    for j in range(40):
        a = tau * i / 100.0
        verts.append((cos(a) * (0.5 + 0.01 * j), sin(a) * (0.5 + 0.01 * j), 0.01 * j + 0.0 * w))
for i in range(99):
    for j in range(39):
        k = i * 40 + j
        faces.append((k, k + 1, k + 41, k + 40))
gm = mesh("HighResRing", verts=verts, faces=faces)
light("Key", (-1.5, -2.6, 2.65), target=(0, 0, 1.0), power=450.0)
sky(sun_elevation=12.0, sun_rotation=135.0, strength=1.2)
cycles(96, 1024, 768, gpu=True)
"""
        prog, meta = apvm_lite.compile_script_with_meta(script, base_args=SCN_BASE)
        validated, _ = _validate_real(prog)
        self.assertLess(meta["compile_ms"], 1000.0)
        kinds = [op["kind"] for op in validated["operations"]]
        self.assertIn("mesh_from_data", kinds)
        self.assertIn("light_create", kinds)
        self.assertIn("world_configure", kinds)
        self.assertIn("property_set", kinds)
        ps = next(op for op in validated["operations"] if op["kind"] == "property_set")
        self.assertEqual(ps["parameters"]["values"]["cycles.device"], "GPU")
        self.assertEqual(ps["parameters"]["values"]["render.resolution_x"], 1024)
        self.assertEqual(ps["parameters"]["values"]["render.resolution_y"], 768)

    def test_v3_zero_friction_rot_wrap_dup_names_print_profile_and_autochunk(self):
        script = """
print("building astrolabe")
p = profile("GearProfile", shape={"kind": "POLYGON", "points": [(0.0, 0.0), (1.0, 0.0), (0.5, 1.0)]}, op="EXTRUDE", depth=0.1)
s = box("Flush screw", 0.05).bevel(0.005, 2).bevel(0.002, 1)
for i in range(6):
    s.duplicate(at=(cos(i), sin(i), 0.1), rot=(0, 0, 6.4577 + i * 0.5), name="Flush screw")
hero = anime_hero(name="Guide")
anime_hair(back_style="LONG_STRAIGHT")
m = mat("Brass", (0.8, 0.6, 0.2), 0.2, 0.9, target=p)
shader_patch(None, m, [{"op": "add", "node": "N", "type": "ShaderNodeTexNoise"}])
"""
        prog = apvm_lite.compile_script_to_program(script, base_args=SCN_BASE)
        validated, _ = _validate_real(prog)
        for op in validated["operations"]:
            rot = op.get("parameters", {}).get("rotation")
            if rot is not None:
                self.assertTrue(all(-math.tau <= a <= math.tau for a in rot))
        dup_names = [op["parameters"]["name"] for op in validated["operations"] if op["kind"] == "object_duplicate"]
        self.assertEqual(len(dup_names), len(set(dup_names)))
        # Auto-chunk > 128 ops into programs[] (<= 6 chunks)
        big_script = "\n".join([f"box('Part_{i}', size=0.1 + 0.001 * {i}, at=({i} * 0.2, 0, 0))" for i in range(160)]) + "\ndeliver(glb='big.glb')\n"
        big_prog, meta = apvm_lite.compile_script_with_meta(big_script)
        self.assertIn("programs", big_prog)
        self.assertNotIn("operations", big_prog)
        self.assertEqual(meta["chunked_programs"], 2)
        self.assertEqual(sum(len(ch["operations"]) for ch in big_prog["programs"]), 160)
        for ch in big_prog["programs"]:
            _validate_real({"mode": "APPLY", "operations": ch["operations"]})
        self.assertEqual(big_prog["post"]["export"]["output"], "big.glb")


if __name__ == "__main__":
    unittest.main()
