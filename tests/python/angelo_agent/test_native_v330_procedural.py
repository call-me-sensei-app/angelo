# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Angelo v3.3.0 procedural geometry & repeat modules (WS-1)."""

import suite_isolation  # noqa: F401

import ast
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import (
    mesh_from_data_spec,
    mesh_profile_math,
    mesh_profile_spec,
    mesh_surface_math,
    mesh_surface_spec,
    repeat_spec,
)
from angelo_agent.action_parametric_math import polygon_signed_area_2d
from angelo_agent.action_schema_types import _validate, pointer_union, stored_forms

ADDON_DIR = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
TEST_FILE = Path(__file__).resolve()
ALL_11_FILES = [
    ADDON_DIR / name for name in (
        "mesh_from_data_spec.py", "mesh_from_data_ops.py",
        "mesh_profile_spec.py", "mesh_profile_math.py", "mesh_profile_ops.py",
        "mesh_surface_spec.py", "mesh_surface_math.py", "mesh_surface_ops.py",
        "repeat_spec.py", "repeat_ops.py",
    )
] + [TEST_FILE]
PURE_MODULES = [
    ADDON_DIR / name for name in (
        "mesh_from_data_spec.py", "mesh_profile_spec.py", "mesh_profile_math.py",
        "mesh_surface_spec.py", "mesh_surface_math.py", "repeat_spec.py",
    )
]


def _edge_stats(faces):
    counts = {}
    for f in faces:
        m = len(f)
        for k in range(m):
            a, b = f[k], f[(k + 1) % m]
            key = (a, b) if a < b else (b, a)
            counts[key] = counts.get(key, 0) + 1
    return len(counts), sum(c == 1 for c in counts.values()), sum(c > 2 for c in counts.values())


class StructuralAndRegistryTests(unittest.TestCase):
    def test_spdx_line_limit_explicit_imports_and_pure_python(self):
        for path in ALL_11_FILES:
            src = path.read_text(encoding="utf-8")
            lines = src.splitlines()
            with self.subTest(file=path.name):
                self.assertLessEqual(len(lines), 450, f"{path.name} has {len(lines)} lines (>450)")
                self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
                for node in ast.walk(ast.parse(src)):
                    if isinstance(node, ast.ImportFrom):
                        self.assertFalse(any(a.name == "*" for a in node.names), f"Wildcard import in {path.name}")
        for path in PURE_MODULES:
            with self.subTest(pure=path.name):
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"})
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"})

    def test_registry_export_contracts(self):
        specs = (
            (mesh_from_data_spec, "MESH_FROM_DATA", "mesh_from_data", {"mesh_from_data"}),
            (mesh_profile_spec, "MESH_PROFILE", "mesh_profile", {"mesh_profile"}),
            (mesh_surface_spec, "MESH_SURFACE", "mesh_surface", {"mesh_heightfield", "mesh_parametric"}),
            (repeat_spec, "REPEAT", "repeat", {"repeat"}),
        )
        for mod, up, lo, kinds in specs:
            with self.subTest(module=mod.__name__):
                self.assertEqual(set(getattr(mod, f"{up}_SCHEMAS")), kinds)
                self.assertIsInstance(getattr(mod, f"{up}_SCENE_KINDS"), frozenset)
                self.assertEqual(getattr(mod, f"{up}_CREATE_KINDS"), frozenset(kinds))
                self.assertEqual(set(getattr(mod, f"{up}_MUTATIONS")), kinds)
                self.assertEqual(set(getattr(mod, f"{up}_NOTES")), kinds)
                self.assertEqual(getattr(mod, f"{up}_GEOMETRY_KEEPS"), frozenset(kinds))
                self.assertEqual(set(getattr(mod, f"{lo}_spec_rules")()), kinds)
                self.assertEqual(getattr(mod, f"{lo}_references")({"kind": "other", "parameters": {}}), [])
                self.assertIsNone(getattr(mod, f"{lo}_work_counts")("other", {}, (0, 0, 0)))

    def test_schema_consistency_conventions(self):
        all_schemas = {
            **mesh_from_data_spec.MESH_FROM_DATA_SCHEMAS,
            **mesh_profile_spec.MESH_PROFILE_SCHEMAS,
            **mesh_surface_spec.MESH_SURFACE_SCHEMAS,
            **repeat_spec.REPEAT_SCHEMAS,
        }
        for kind, schema in all_schemas.items():
            props = schema["properties"]
            with self.subTest(kind=kind):
                for key in ("material", "collection"):
                    if key in props:
                        non_null = [m for m in props[key]["oneOf"] if m != {"type": "null"}]
                        self.assertEqual(non_null, [{"type": "string", "minLength": 1, "maxLength": 64}])
                if "parent" in props:
                    self.assertTrue(pointer_union(props["parent"]["oneOf"]))
        curve_s = repeat_spec.REPEAT_SCHEMA["properties"]["curve"]
        self.assertTrue(pointer_union(curve_s["oneOf"]))
        self.assertEqual(_validate({"object": "$path"}, curve_s, "curve"), "$path")
        self.assertEqual(_validate([[0, 0, 0], [1, 0, 0]], curve_s, "curve"), [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]])
        self.assertFalse(any(m.get("type") == "object" for m in stored_forms(curve_s)["oneOf"]))


class MeshFromDataTests(unittest.TestCase):
    def test_flat_verts_quads_tris_scale_quantize_and_stats(self):
        raw = {
            "verts": [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0.5003, 0.5004, 1.0002],
            "faces_quads": [0, 3, 2, 1],
            "faces_tris": [0, 1, 4, 1, 2, 4, 2, 3, 4, 3, 0, 4],
            "unit_scale": 2.0, "quantize": 0.01, "edges": [],
        }
        params = _validate(raw, mesh_from_data_spec.MESH_FROM_DATA_SCHEMA, "p")
        verts, _, _, stats = mesh_from_data_spec.normalize_mesh_data(params)
        self.assertEqual((stats["vertices"], stats["faces"], stats["triangles"]), (5, 5, 6))
        self.assertEqual((stats["boundary_edges"], stats["nonmanifold_edges"]), (0, 0))
        self.assertEqual(stats["bounds"], [[0.0, 0.0, 0.0], [2.0, 2.0, 2.0]])
        self.assertAlmostEqual(verts[4][0], 1.0, places=5)

    def test_mirror_winding_flip_weld_and_radial(self):
        raw = {
            "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]],
            "faces": [[0, 3, 2, 1], [4, 5, 6, 7], [1, 2, 6, 5], [0, 1, 5, 4], [3, 7, 6, 2]],
            "mirror": ["X"], "merge_distance": 1e-4,
        }
        params = _validate(raw, mesh_from_data_spec.MESH_FROM_DATA_SCHEMA, "p")
        verts, _, faces, stats = mesh_from_data_spec.normalize_mesh_data(params)
        self.assertEqual((stats["vertices"], stats["faces"], stats["boundary_edges"], stats["nonmanifold_edges"]), (12, 10, 0, 0))
        vol6 = sum(
            verts[f[0]][0] * (verts[f[k]][1] * verts[f[k + 1]][2] - verts[f[k]][2] * verts[f[k + 1]][1])
            + verts[f[0]][1] * (verts[f[k]][2] * verts[f[k + 1]][0] - verts[f[k]][0] * verts[f[k + 1]][2])
            + verts[f[0]][2] * (verts[f[k]][0] * verts[f[k + 1]][1] - verts[f[k]][1] * verts[f[k + 1]][0])
            for f in faces for k in range(1, len(f) - 1)
        )
        self.assertAlmostEqual(vol6 / 6.0, 2.0, places=5)
        rad = _validate({
            "verts": [[1, 0, 0], [2, 0, 0], [2, 0.2, 0], [1, 0.2, 0]],
            "faces": [[0, 1, 2, 3]], "radial": {"count": 4, "axis": "Z"}, "edges": [0, 1],
        }, mesh_from_data_spec.MESH_FROM_DATA_SCHEMA, "p")
        rv, re_, rf, rstats = mesh_from_data_spec.normalize_mesh_data(rad)
        self.assertEqual((len(rv), len(re_), len(rf), rstats["triangles"]), (16, 4, 4, 8))

    def test_validation_rejections_and_helpers(self):
        for bad in (
            {"verts": [[0, 0, float("nan")]]},
            {"verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 5]]},
            {"verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 0, 1]]},
            {"verts": [[0, 0, 0]] * 50001},
        ):
            with self.assertRaises(ValueError):
                mesh_from_data_spec.normalize_mesh_data(bad)
        self.assertEqual(mesh_from_data_spec.derive_alias("Roof Panel #1"), "roof_panel_1")
        self.assertEqual(mesh_from_data_spec.derive_alias("123"), "m_123")
        mname, rgba = mesh_from_data_spec.parse_material_spec("#FF8000")
        self.assertEqual(mname, "Mat_FF8000")
        self.assertAlmostEqual(rgba[0], 1.0, places=3)
        self.assertEqual(mesh_from_data_spec.mesh_from_data_references({"kind": "mesh_from_data", "parameters": {"parent": "$rig"}}), ["$rig"])
        self.assertIsNotNone(mesh_from_data_spec.mesh_from_data_work_counts("mesh_from_data", {"verts": [[0, 0, 0]]}, (0, 0, 0)))


class MeshProfileTests(unittest.TestCase):
    def test_all_2d_primitives_and_arch_styles(self):
        cases = [
            {"kind": "rect", "width": 2.0, "height": 1.0},
            {"kind": "rounded_rect", "width": 2.0, "height": 1.0, "corner_radius": 0.2},
            {"kind": "circle", "radius": 1.0, "segments": 24},
            {"kind": "ellipse", "rx": 1.5, "ry": 0.75, "segments": 24},
            {"kind": "polygon", "points": [[0, 0], [2, 0], [2, 1], [1, 0.5], [0, 1]]},
            {"kind": "regular", "sides": 6, "radius": 1.0},
            {"kind": "star", "sides": 5, "outer_radius": 1.0, "inner_radius": 0.4},
            {"kind": "gear", "teeth": 10, "module": 0.1},
        ] + [{"kind": "arch", "width": 1.2, "height": 2.0, "arch_style": st} for st in mesh_profile_spec.ARCH_STYLES]
        for node in cases:
            with self.subTest(kind=node["kind"], style=node.get("arch_style")):
                regions = mesh_profile_math.eval_profile_2d(node)
                self.assertEqual(len(regions), 1)
                self.assertGreater(polygon_signed_area_2d(regions[0][0]), 0.0)

    def test_2d_csg_offset_mirror_array_and_hole_triangulation(self):
        regions = mesh_profile_math.eval_profile_2d({
            "kind": "rect", "width": 4.0, "height": 4.0,
            "holes": [{"kind": "circle", "radius": 0.8, "segments": 24}],
        })
        outer, holes = regions[0]
        self.assertEqual(len(holes), 1)
        pts, tris = mesh_profile_math.triangulate_region_2d(outer, holes)
        tri_area = sum(
            0.5 * ((pts[b][0] - pts[a][0]) * (pts[c][1] - pts[a][1]) - (pts[b][1] - pts[a][1]) * (pts[c][0] - pts[a][0]))
            for a, b, c in tris
        )
        self.assertAlmostEqual(tri_area, polygon_signed_area_2d(outer) + polygon_signed_area_2d(holes[0]), places=4)

        uni = mesh_profile_math.eval_profile_2d({
            "kind": "union",
            "a": {"kind": "rect", "width": 2.0, "height": 2.0, "center": [0.0, 0.0]},
            "b": {"kind": "rect", "width": 2.0, "height": 2.0, "center": [1.0, 0.0]},
        })
        self.assertAlmostEqual(sum(polygon_signed_area_2d(o) for o, _ in uni), 6.0, places=4)
        inter = mesh_profile_math.eval_profile_2d({
            "kind": "intersect",
            "a": {"kind": "rect", "width": 2.0, "height": 2.0, "center": [0.0, 0.0]},
            "b": {"kind": "rect", "width": 2.0, "height": 2.0, "center": [1.0, 0.0]},
        })
        self.assertAlmostEqual(sum(polygon_signed_area_2d(o) for o, _ in inter), 2.0, places=4)
        mir = mesh_profile_math.eval_profile_2d({
            "kind": "mirror", "axis": "X",
            "target": {"kind": "rect", "width": 1.0, "height": 1.0, "center": [0.5, 0.5]},
        })
        self.assertEqual(len(mir), 1)
        self.assertAlmostEqual(polygon_signed_area_2d(mir[0][0]), 2.0, places=4)
        off = mesh_profile_math.eval_profile_2d({"kind": "offset", "distance": 0.5, "target": {"kind": "rect", "width": 2.0, "height": 2.0}})
        self.assertAlmostEqual(polygon_signed_area_2d(off[0][0]), 9.0, places=4)
        arr = mesh_profile_math.eval_profile_2d({"kind": "array", "count": 3, "step": [2.0, 0.0], "target": {"kind": "rect", "width": 1.0, "height": 1.0}})
        self.assertEqual(len(arr), 3)

    def test_3d_extrude_revolve_sweep_and_loft(self):
        specs = [
            {
                "op": "EXTRUDE", "plane": "XY", "depth": 2.0, "taper": 0.8, "twist_deg": 45.0, "bevel": 0.1,
                "profile": {"kind": "rect", "width": 2.0, "height": 2.0, "holes": [{"kind": "circle", "radius": 0.4, "segments": 12}]},
            },
            {
                "op": "EXTRUDE", "plane": "XZ", "depth": 1.5,
                "profile": {"kind": "arch", "width": 1.2, "height": 2.0, "arch_style": "POINTED"},
            },
            {"op": "REVOLVE", "axis": "Z", "segments": 16, "angle_deg": 360.0, "profile": {"kind": "rect", "width": 0.4, "height": 0.6, "center": [1.0, 0.0]}},
            {"op": "REVOLVE", "axis": "Z", "segments": 16, "angle_deg": 180.0, "profile": {"kind": "rect", "width": 0.4, "height": 0.6, "center": [1.0, 0.0]}},
            {"op": "SWEEP", "path": [[0, 0, 0], [2, 0, 0], [2, 2, 1]], "scale_along": [1.0, 0.7], "twist_deg": 30.0, "profile": {"kind": "regular", "sides": 6, "radius": 0.2}},
            {
                "op": "LOFT", "plane": "XY",
                "sections": [
                    {"profile": {"kind": "rect", "width": 2.0, "height": 2.0}, "z": 0.0},
                    {"profile": {"kind": "circle", "radius": 1.0, "segments": 16}, "z": 1.5},
                    {"profile": {"kind": "regular", "sides": 6, "radius": 0.6}, "z": 3.0},
                ],
            },
        ]
        rule = mesh_profile_spec.mesh_profile_spec_rules()["mesh_profile"]
        for raw in specs:
            with self.subTest(op=raw["op"], plane=raw.get("plane"), ang=raw.get("angle_deg")):
                p = _validate(raw, mesh_profile_spec.MESH_PROFILE_SCHEMA, "p")
                rule({"parameters": p}, raw)
                _, faces, uvs = mesh_profile_math.build_profile_mesh(p)
                self.assertEqual(len(faces), len(uvs))
                _, bnd, nm = _edge_stats(faces)
                self.assertEqual((bnd, nm), (0, 0))


class MeshSurfaceTests(unittest.TestCase):
    def test_heightfield_expr_skirt_attributes_and_array(self):
        hf = _validate({
            "size": [4.0, 4.0], "resolution": [8, 8], "seed": 7,
            "height": "=0.5 + 0.3 * fbm(x, y, 3, seed)",
            "clamp_min": 0.0, "clamp_max": 2.0, "skirt_z": -1.0,
            "emit_attributes": ["SLOPE", "HEIGHT"],
        }, mesh_surface_spec.MESH_HEIGHTFIELD_SCHEMA, "p")
        mesh_surface_spec.mesh_surface_spec_rules()["mesh_heightfield"]({"parameters": hf}, {})
        verts, faces, uvs, attrs = mesh_surface_math.build_heightfield(hf)
        self.assertEqual((len(faces), len(attrs["height"]), len(attrs["slope"])), (len(uvs), len(verts), len(verts)))
        self.assertEqual(_edge_stats(faces)[1:], (0, 0))

        ramp = _validate({"size": [4.0, 4.0], "resolution": [5, 5], "height": "=x", "emit_attributes": ["SLOPE"]}, mesh_surface_spec.MESH_HEIGHTFIELD_SCHEMA, "p")
        _, _, _, r_attrs = mesh_surface_math.build_heightfield(ramp)
        self.assertAlmostEqual(r_attrs["slope"][12], math.sqrt(0.5), places=5)

        arr = _validate({"size": [2.0, 2.0], "resolution": [3, 2], "heights": [[0.0, 0.5, 1.0], [0.0, 0.5, 1.0]]}, mesh_surface_spec.MESH_HEIGHTFIELD_SCHEMA, "p")
        av, af, _, _ = mesh_surface_math.build_heightfield(arr)
        self.assertEqual((len(av), len(af)), (6, 2))
        with self.assertRaises(ValueError):
            mesh_surface_math.build_heightfield({"size": [2.0, 2.0], "resolution": [4, 4], "height": "=0", "skirt_z": 0.5})

    def test_parametric_torus_sphere_and_capped_cylinder(self):
        tor = _validate({
            "u_range": [0.0, "=tau"], "v_range": [0.0, "=tau"], "u_steps": 16, "v_steps": 10,
            "x": "=(2 + 0.5 * cos(v)) * cos(u)", "y": "=(2 + 0.5 * cos(v)) * sin(u)", "z": "=0.5 * sin(v)",
            "close_u": True, "close_v": True,
        }, mesh_surface_spec.MESH_PARAMETRIC_SCHEMA, "p")
        mesh_surface_spec.mesh_surface_spec_rules()["mesh_parametric"]({"parameters": tor}, {})
        tv, tf, _ = mesh_surface_math.build_parametric(tor)
        ec, bnd, nm = _edge_stats(tf)
        self.assertEqual((bnd, nm, len(tv) - ec + len(tf)), (0, 0, 0))

        sph = _validate({
            "u_range": [0.0, "=tau"], "v_range": [0.0, "=pi"], "u_steps": 16, "v_steps": 10,
            "x": "=sin(v) * cos(u)", "y": "=sin(v) * sin(u)", "z": "=cos(v)", "close_u": True,
        }, mesh_surface_spec.MESH_PARAMETRIC_SCHEMA, "p")
        sv, sf, _ = mesh_surface_math.build_parametric(sph)
        ec, bnd, nm = _edge_stats(sf)
        self.assertEqual((bnd, nm, len(sv) - ec + len(sf)), (0, 0, 2))

        cyl = _validate({
            "u_range": [0.0, "=tau"], "v_range": [0.0, 2.0], "u_steps": 12, "v_steps": 4,
            "x": "=cos(u)", "y": "=sin(u)", "z": "=v", "close_u": True, "cap_v": "BOTH",
        }, mesh_surface_spec.MESH_PARAMETRIC_SCHEMA, "p")
        _, cf, _ = mesh_surface_math.build_parametric(cyl)
        self.assertEqual(_edge_stats(cf)[1:], (0, 0))


class RepeatSpecTests(unittest.TestCase):
    def test_all_patterns_expressions_conditions_and_determinism(self):
        lin = _validate({
            "source": "$pillar", "pattern": "LINEAR", "count": 6, "step": [2.0, 0.0, 0.0],
            "let": {"phase": "=i * 0.5", "lift": "=sin(phase)"},
            "condition": "=i % 2 == 0",
            "location": ["=x", "=lift", 0.0], "rotation_deg": [0.0, 0.0, "=i * 15"], "scale": ["=1 + 0.1 * i", 1.0, 1.0],
            "name_pattern": "{base}_{i:02d}", "alias_prefix": "col",
        }, repeat_spec.REPEAT_SCHEMA, "p")
        res = repeat_spec.expand_repeat_transforms(lin, base_name="Pillar")
        self.assertEqual([r["name"] for r in res], ["Pillar_00", "Pillar_02", "Pillar_04"])
        self.assertEqual([r["alias"] for r in res], ["$col_00", "$col_01", "$col_02"])
        self.assertAlmostEqual(res[1]["location"][0], 4.0)
        self.assertAlmostEqual(res[1]["rotation_deg"][2], 30.0)
        self.assertAlmostEqual(res[2]["scale"][0], 1.4)

        grd = _validate({"primitive": {"primitive": "CUBE"}, "pattern": "GRID", "grid": [2, 3, 2], "step": [1, 2, 3]}, repeat_spec.REPEAT_SCHEMA, "p")
        g_res = repeat_spec.expand_repeat_transforms(grd, base_name="Box")
        self.assertEqual((len(g_res), g_res[-1]["location"]), (12, [1.0, 4.0, 3.0]))

        rad = _validate({"source": "$spoke", "pattern": "RADIAL", "count": 4, "radius": 2.0, "axis": "Z", "align_to_path": True}, repeat_spec.REPEAT_SCHEMA, "p")
        r_res = repeat_spec.expand_repeat_transforms(rad, base_name="Spoke")
        self.assertAlmostEqual(r_res[1]["location"][1], 2.0, places=5)
        self.assertAlmostEqual(r_res[1]["rotation_deg"][2], 90.0, places=5)

        crv = _validate({"source": "$post", "pattern": "ALONG_CURVE", "count": 5, "align_to_path": True, "curve": [[0, 0, 0], [4, 0, 0], [4, 4, 0]]}, repeat_spec.REPEAT_SCHEMA, "p")
        c_res = repeat_spec.expand_repeat_transforms(crv, base_name="Post")
        self.assertAlmostEqual(c_res[2]["location"][0], 4.0, places=5)
        self.assertAlmostEqual(c_res[-1]["rotation_deg"][2], 90.0, places=5)

        srf = _validate({"source": "$rock", "pattern": "ON_SURFACE", "surface": "$ground", "count": 5, "seed": 42, "align_normal": True}, repeat_spec.REPEAT_SCHEMA, "p")
        self.assertEqual(repeat_spec.expand_repeat_transforms(srf, base_name="Rock"), repeat_spec.expand_repeat_transforms(srf, base_name="Rock"))

        val = _validate({"source": "$pin", "pattern": "VALUES", "values": [[1, 2, 3], [4, 5, 6, 10, 20, 30]]}, repeat_spec.REPEAT_SCHEMA, "p")
        v_res = repeat_spec.expand_repeat_transforms(val, base_name="Pin")
        self.assertEqual((v_res[1]["location"], v_res[1]["rotation_deg"]), ([4.0, 5.0, 6.0], [10.0, 20.0, 30.0]))

    def test_repeat_safety_caps_and_references(self):
        safe = repeat_spec.format_instance_name("{base.__class__}_{i:02d}", {"base": "Box", "i": 3})
        self.assertEqual(safe, "{base.__class__}_03")
        with self.assertRaises(ValueError):
            repeat_spec.expand_repeat_transforms({"pattern": "GRID", "grid": [33, 33], "step": [1, 1, 1]})
        rule = repeat_spec.repeat_spec_rules()["repeat"]
        with self.assertRaises(ValueError):
            rule({"parameters": _validate({"pattern": "LINEAR", "count": 2}, repeat_spec.REPEAT_SCHEMA, "p")}, {})
        self.assertEqual(repeat_spec.repeat_references({"kind": "repeat", "parameters": {"source": "$a", "surface": "$s", "parent": "$p", "curve": [[0, 0, 0], [1, 0, 0]]}}), ["$a", "$s", "$p"])
        self.assertEqual(repeat_spec.repeat_references({"kind": "repeat", "parameters": {"source": "$a", "curve": "$path"}}), ["$a", "$path"])

    def test_fable_regressions_profile_offset_loft_and_repeat_aliases(self):
        # FABLE-16: collapsed/inverted offset returns [] and huge bevel clamps without inverting caps
        sq = [(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)]
        self.assertEqual(mesh_profile_spec.offset_loop_2d(sq, -1.5), [])
        self.assertEqual(mesh_profile_spec.offset_loop_2d(sq, -1.0), [])
        thin = [(-2.0, -0.2), (2.0, -0.2), (2.0, 0.2), (-2.0, 0.2)]
        self.assertEqual(mesh_profile_spec.offset_loop_2d(thin, -0.3), [])
        bev_p = _validate({"op": "EXTRUDE", "depth": 4.0, "bevel": 0.8, "profile": {"kind": "rect", "width": 1.0, "height": 1.0}}, mesh_profile_spec.MESH_PROFILE_SCHEMA, "p")
        bv, bf, _ = mesh_profile_math.build_profile_mesh(bev_p)
        self.assertEqual(_edge_stats(bf)[1:], (0, 0))
        bvol = sum(bv[f[0]][0] * (bv[f[k]][1] * bv[f[k + 1]][2] - bv[f[k]][2] * bv[f[k + 1]][1])
                   + bv[f[0]][1] * (bv[f[k]][2] * bv[f[k + 1]][0] - bv[f[k]][0] * bv[f[k + 1]][2])
                   + bv[f[0]][2] * (bv[f[k]][0] * bv[f[k + 1]][1] - bv[f[k]][1] * bv[f[k + 1]][0])
                   for f in bf for k in range(1, len(f) - 1)) / 6.0
        self.assertGreater(bvol, 3.0)

        # FABLE-18: LOFT refuses holed/multi-region profiles, preserves sharp corners, aligns loops without twist
        with self.assertRaises(ValueError):
            mesh_profile_math.build_loft([
                {"profile": {"kind": "rect", "width": 2.0, "height": 2.0, "holes": [{"kind": "circle", "radius": 0.3}]}, "z": 0.0},
                {"profile": {"kind": "circle", "radius": 1.0}, "z": 1.0},
            ])
        with self.assertRaises(ValueError):
            mesh_profile_math.build_loft([
                {"profile": {"kind": "array", "count": 2, "step": [3.0, 0.0], "target": {"kind": "rect", "width": 1.0, "height": 1.0}}, "z": 0.0},
                {"profile": {"kind": "circle", "radius": 1.0}, "z": 1.0},
            ])
        lv, lf, _ = mesh_profile_math.build_loft([
            {"profile": {"kind": "rect", "width": 2.0, "height": 1.0}, "z": 0.0},
            {"profile": {"kind": "circle", "radius": 1.0, "segments": 16}, "z": 2.0},
        ])
        self.assertEqual(_edge_stats(lf)[1:], (0, 0))
        ring0, ring1 = lv[:16], lv[16:32]
        for cx, cy in ((-1.0, -0.5), (1.0, -0.5), (1.0, 0.5), (-1.0, 0.5)):
            self.assertTrue(any(math.hypot(v[0] - cx, v[1] - cy) < 1e-6 for v in ring0))
        # Rect vertex 0 is (-1, -0.5) in Q3 -> aligned circle vertex 0 must also be in Q3 (no 135 deg twist!)
        self.assertLess(ring1[0][0], 0.0)
        self.assertLess(ring1[0][1], 0.0)

        # FABLE-28: missing 'kind' raises ValueError; ear-clipping stall raises ValueError
        with self.assertRaises(ValueError):
            mesh_profile_math.eval_profile_2d({"kind": "union", "a": {"width": 1.0}, "b": {"kind": "rect"}})
        with self.assertRaises(ValueError):
            mesh_profile_math.eval_profile_2d({"kind": "offset", "distance": 0.1})
        with self.assertRaises(ValueError):
            mesh_profile_math.triangulate_region_2d([(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)])

        # ASTRA-06 / NEON-10 / FABLE-17: repeat_program_aliases + cubic Bezier sampling
        op = {"kind": "repeat", "parameters": _validate({
            "source": "$p", "pattern": "LINEAR", "count": 6, "condition": "=i % 2 == 0", "alias_prefix": "col",
        }, repeat_spec.REPEAT_SCHEMA, "p")}
        self.assertEqual(repeat_spec.repeat_program_aliases(op), ["$col_00", "$col_01", "$col_02"])
        self.assertEqual(repeat_spec.repeat_program_aliases({"kind": "repeat", "parameters": {"count": 3}}), [])
        self.assertEqual(repeat_spec.repeat_program_aliases({"kind": "other", "parameters": {}}), [])
        bez = repeat_spec.sample_cubic_bezier((0.0, 0.0, 0.0), (0.0, 2.0, 0.0), (2.0, 2.0, 0.0), (2.0, 0.0, 0.0), steps=8)
        self.assertAlmostEqual(bez[4][0], 1.0, places=5)
        self.assertAlmostEqual(bez[4][1], 1.5, places=5)


if __name__ == "__main__":
    unittest.main()
