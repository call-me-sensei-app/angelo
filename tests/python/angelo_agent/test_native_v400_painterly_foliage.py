# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Painterly Foliage & Stylized Canopy Studio (no Blender)."""

import suite_isolation  # noqa: F401

import ast
import json
import math
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

try:
    import numpy as np
except ImportError:
    np = None

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card as asc,
    action_v400_registry as v4r,
    agent_catalog_examples as ex,
    agent_catalog_ux,
    anime_card,
    card_keep_clear,
    external_mcp_tools,
    feature_guide,
    v300_path_guard,
    v330_live_gn_registry as live_gn,
    v330_tools_registry,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios.painterly_foliage import (  # noqa: E402
    card_section,
    look_math,
    presets,
    spec as pf_spec,
)


class _FakeSocket:
    def __init__(self, name, sock_type="VALUE", default_value=None, identifier=None, enabled=True, links=()):
        self.name = name
        self.identifier = identifier or name
        self.type = sock_type
        self.default_value = default_value
        self.enabled = enabled
        self.links = list(links)
        self.is_linked = bool(self.links)


class _FakeLink:
    def __init__(self, from_node, from_socket, to_node, to_socket, is_valid=True, is_muted=False):
        self.from_node = from_node
        self.from_socket = from_socket
        self.to_node = to_node
        self.to_socket = to_socket
        self.is_valid = is_valid
        self.is_muted = is_muted


class _FakeNode:
    def __init__(self, bl_idname, name=None, inputs=(), outputs=(), **props):
        self.bl_idname = bl_idname
        self.name = name or bl_idname
        self.inputs = list(inputs)
        self.outputs = list(outputs)
        self.node_tree = None
        for k, v in props.items():
            setattr(self, k, v)


class _FakeIfaceItem:
    def __init__(self, name, in_out, socket_type, identifier=None, default_value=None, min_value=None, max_value=None):
        self.item_type = "SOCKET"
        self.name = name
        self.in_out = in_out
        self.socket_type = socket_type
        self.identifier = identifier or name
        self.default_value = default_value
        self.min_value = min_value
        self.max_value = max_value


class _FakeTree(dict):
    def __init__(self, name, nodes, links, items):
        super().__init__()
        self.name = name
        self.nodes = list(nodes)
        self.links = list(links)
        self.interface = SimpleNamespace(items_tree=list(items))
        self.library = None
        self.animation_data = None
        self.is_tool = False
        self.node_tool_idname = ""


def _build_fake_painterly_tree(
    camera_socket_name="View Camera",
    link_camera=True,
    extra_obj_info=0,
    density_default=40.0,
    link_geometry_out=False,
):
    gi_geo = _FakeSocket("Geometry", "GEOMETRY", identifier="Socket_0")
    gi_dens = _FakeSocket("Density", "VALUE", default_value=density_default, identifier="Socket_1")
    gi_cam = _FakeSocket(camera_socket_name, "OBJECT", identifier="Socket_2")
    gi = _FakeNode("NodeGroupInput", outputs=[gi_geo, gi_dens, gi_cam])

    oi_in = _FakeSocket("Object", "OBJECT")
    oi_loc = _FakeSocket("Location", "VECTOR")
    oi_geo = _FakeSocket("Geometry", "GEOMETRY")
    oi = _FakeNode("GeometryNodeObjectInfo", inputs=[oi_in], outputs=[oi_loc, oi_geo])

    dist_mesh = _FakeSocket("Mesh", "GEOMETRY")
    dist_dmax = _FakeSocket("Density Max", "VALUE", default_value=density_default)
    dist_pts = _FakeSocket("Points", "GEOMETRY")
    dist = _FakeNode(
        "GeometryNodeDistributePointsOnFaces",
        inputs=[dist_mesh, dist_dmax],
        outputs=[dist_pts],
        distribute_method="POISSON",
    )

    inst_pts = _FakeSocket("Points", "GEOMETRY")
    inst_ins = _FakeSocket("Instance", "GEOMETRY")
    inst_out = _FakeSocket("Instances", "GEOMETRY")
    inst = _FakeNode("GeometryNodeInstanceOnPoints", inputs=[inst_pts, inst_ins], outputs=[inst_out])

    card_v = _FakeSocket("Vertices", "INT", default_value=8)
    card_out = _FakeSocket("Mesh", "GEOMETRY")
    card = _FakeNode("GeometryNodeMeshCircle", inputs=[card_v], outputs=[card_out], fill_type="NGON")

    real_in = _FakeSocket("Geometry", "GEOMETRY")
    real_out = _FakeSocket("Geometry", "GEOMETRY")
    real = _FakeNode("GeometryNodeRealizeInstances", inputs=[real_in], outputs=[real_out])

    sw_f = _FakeSocket("False", "GEOMETRY")
    sw_t = _FakeSocket("True", "GEOMETRY")
    sw_out = _FakeSocket("Output", "GEOMETRY")
    sw = _FakeNode("GeometryNodeSwitch", inputs=[sw_f, sw_t], outputs=[sw_out], input_type="GEOMETRY")

    go_geo = _FakeSocket("Geometry", "GEOMETRY")
    go = _FakeNode("NodeGroupOutput", inputs=[go_geo])

    nodes = [gi, oi, dist, card, inst, real, sw, go]
    links = [
        _FakeLink(gi, gi_geo, dist, dist_mesh),
        _FakeLink(gi, gi_dens, dist, dist_dmax),
        _FakeLink(dist, dist_pts, inst, inst_pts),
        _FakeLink(card, card_out, inst, inst_ins),
        _FakeLink(inst, inst_out, real, real_in),
        _FakeLink(inst, inst_out, sw, sw_f),
        _FakeLink(real, real_out, sw, sw_t),
        _FakeLink(sw, sw_out, go, go_geo),
    ]
    if link_camera:
        lk_cam = _FakeLink(gi, gi_cam, oi, oi_in)
        oi_in.links.append(lk_cam)
        oi_in.is_linked = True
        links.append(lk_cam)
    if link_geometry_out:
        lk_geo = _FakeLink(oi, oi_geo, sw, sw_f)
        oi_geo.is_linked = True
        links.append(lk_geo)
    for lk in links:
        if lk not in lk.to_socket.links:
            lk.to_socket.links.append(lk)
            lk.to_socket.is_linked = True
    for i in range(extra_obj_info):
        extra_in = _FakeSocket("Object", "OBJECT")
        extra_oi = _FakeNode("GeometryNodeObjectInfo", name=f"ExtraOI_{i}", inputs=[extra_in])
        lk_e = _FakeLink(gi, gi_cam, extra_oi, extra_in)
        extra_in.links.append(lk_e)
        extra_in.is_linked = True
        nodes.append(extra_oi)
        links.append(lk_e)

    items = [
        _FakeIfaceItem("Geometry", "INPUT", "NodeSocketGeometry", identifier="Socket_0"),
        _FakeIfaceItem("Density", "INPUT", "NodeSocketFloat", identifier="Socket_1", default_value=density_default),
        _FakeIfaceItem(camera_socket_name, "INPUT", "NodeSocketObject", identifier="Socket_2"),
        _FakeIfaceItem("Geometry", "OUTPUT", "NodeSocketGeometry", identifier="Socket_3"),
    ]
    return _FakeTree("Angelo_Painterly_Foliage_GN", nodes, links, items)


class PureModuleAndSchemaTests(unittest.TestCase):
    def test_pure_modules_import_zero_bpy_zero_numpy_and_cross_platform(self):
        pure_files = (
            "studios/painterly_foliage/__init__.py",
            "studios/painterly_foliage/spec.py",
            "studios/painterly_foliage/presets.py",
            "studios/painterly_foliage/look_math.py",
            "studios/painterly_foliage/card_section.py",
            "studios/painterly_foliage/gn_policy.py",
        )
        for rel in pure_files:
            src = (ADDON / rel).read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    self.assertFalse({"bpy", "bmesh", "mathutils", "numpy"} & {a.name for a in node.names}, rel)
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, {"bpy", "bmesh", "mathutils", "numpy"}, rel)

        # Every file in studios/painterly_foliage must be 100% cross-platform (no macOS-only gates).
        pf_dir = ADDON / "studios/painterly_foliage"
        for py_path in sorted(pf_dir.glob("*.py")):
            txt = py_path.read_text(encoding="utf-8")
            self.assertNotIn('sys.platform == "darwin"', txt, py_path.name)
            self.assertNotIn("sys.platform == 'darwin'", txt, py_path.name)
            # Zero trademark "ghibli" in identifiers, class names, or studio source labels.
            self.assertNotIn("ghibli", txt.lower(), f"Trademark word found in {py_path.name}")

        # Verify pure modules truly run with numpy blocked in a fresh subprocess.
        code = (
            "import sys; sys.modules['numpy'] = None; sys.modules['bpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r}); "
            "from angelo_agent.studios.painterly_foliage import spec, presets, look_math, card_section; "
            "assert len(spec.PAINTERLY_FOLIAGE_OPS) == 7; "
            "assert len(presets.TREE_PRESET_DEFS) == 6; "
            "r = look_math.derive_painterly_ramp(base_color=(0.22, 0.56, 0.16)); "
            "assert 'lit' in r and 'shadow' in r"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_schema_validation_canonicalization_and_readonly_allowlist(self):
        self.assertIn("painterly_foliage_ops", action_catalog.ACTION_SCHEMAS)
        min_ex = ex.minimal_example_for_action("painterly_foliage_ops")
        canon = action_catalog.validate_operation(min_ex)
        self.assertEqual(canon["parameters"]["operation"], "INSPECT")

        # Read-only allow-list: INSPECT only.
        self.assertTrue(ex.is_read_only_operation(min_ex))
        for op in pf_spec.PAINTERLY_FOLIAGE_OPS:
            if op == "INSPECT":
                continue
            self.assertFalse(
                ex.is_read_only_operation({"kind": "painterly_foliage_ops", "target": None, "parameters": {"operation": op}}),
                op,
            )

        # Valid CREATE_TREE & SET_PARAMS
        c_tree = action_catalog.validate_operation({
            "kind": "painterly_foliage_ops",
            "target": "scn:0",
            "parameters": {"operation": "CREATE_TREE", "preset": "SAKURA", "brush_style": "SAKURA_BLOSSOM", "alias": "sakura_1"},
        })
        self.assertEqual(c_tree["parameters"]["preset"], "SAKURA")
        c_set = action_catalog.validate_operation({
            "kind": "painterly_foliage_ops",
            "target": "scn:0",
            "parameters": {"operation": "SET_PARAMS", "target_object": "TreeRoot", "wind_strength": 0.4},
        })
        self.assertEqual(c_set["parameters"]["wind_strength"], 0.4)
        self.assertNotIn("preset", {k for k, v in c_set["parameters"].items() if v is not None})

        # Semantic rejections
        bad_cases = [
            {"operation": "DRESS_PROXY"},  # missing proxy_object
            {"operation": "RESTYLE_MESH"},  # missing source_object
            {"operation": "RESTYLE_MESH", "source_object": "Tree", "normal_source": "PROXY"},  # missing proxy_object
            {"operation": "SET_PARAMS"},  # missing target_object
            {"operation": "BAKE_GAME_READY"},  # missing target_object
            {"operation": "BAKE_GAME_READY", "target_object": "Tree", "export_format": "GLB"},  # missing output_dir
            {"operation": "REMOVE"},  # missing target_object
            {"operation": "CREATE_TREE", "brush_style": "CUSTOM"},  # missing custom_alpha_path
            {"operation": "DRESS_PROXY", "proxy_object": "A", "target_object": "B"},  # conflicting refs
            {"operation": "RESTYLE_MESH", "source_object": "A", "target_object": "B"},  # conflicting refs
        ]
        for bad in bad_cases:
            with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                action_catalog.validate_operation({"kind": "painterly_foliage_ops", "target": "scn:0", "parameters": bad})

        # Critical regression: nullable(boolean(...)) canonicalizes omitted booleans to None -> resolve_op_bool & v400_written_extra MUST preserve defaults!
        dress_canon = action_catalog.validate_operation({
            "kind": "painterly_foliage_ops", "target": "scn:0",
            "parameters": {"operation": "DRESS_PROXY", "proxy_object": "CanopyProxy"},
        })
        self.assertIsNone(dress_canon["parameters"]["in_place"])
        self.assertTrue(pf_spec.resolve_op_bool("DRESS_PROXY", dress_canon["parameters"], "in_place"))
        self.assertTrue(pf_spec.resolve_op_bool("CREATE_TREE", {"tune_render": None}, "tune_render"))
        self.assertFalse(pf_spec.resolve_op_bool("RESTYLE_MESH", {"in_place": None}, "in_place"))
        self.assertEqual(v4r.v400_written_extra(dress_canon), ["CanopyProxy"])
        # Empty strings allowed for clearing density_mask / camera_object; location accepted on CREATE_TREE.
        clear_canon = action_catalog.validate_operation({
            "kind": "painterly_foliage_ops", "target": "scn:0",
            "parameters": {"operation": "SET_PARAMS", "target_object": "CanopyProxy", "density_mask": "", "camera_object": ""},
        })
        self.assertEqual(clear_canon["parameters"]["density_mask"], "")
        loc_canon = action_catalog.validate_operation({
            "kind": "painterly_foliage_ops", "target": "scn:0",
            "parameters": {"operation": "CREATE_TREE", "location": [1.5, -2.0, 0.0]},
        })
        self.assertEqual(loc_canon["parameters"]["location"], [1.5, -2.0, 0.0])


class LookMathTests(unittest.TestCase):
    def test_oklab_oklch_roundtrip_and_warm_lit_cool_shadow_ramp(self):
        samples = [
            (0.22, 0.56, 0.16),
            (0.88, 0.46, 0.58),
            (0.75, 0.24, 0.08),
            (0.14, 0.30, 0.17),
            (0.92, 0.90, 0.86),
        ]
        for rgb in samples:
            lab = look_math.linear_rgb_to_oklab(rgb)
            back = look_math.oklab_to_linear_rgb(lab)
            for a, b in zip(rgb, back):
                self.assertAlmostEqual(a, b, places=4)
            lch = look_math.linear_rgb_to_oklch(rgb)
            back2 = look_math.oklch_to_linear_rgb(lch)
            for a, b in zip(rgb, back2):
                self.assertAlmostEqual(a, b, places=4)

        ramp = look_math.derive_painterly_ramp(base_color=(0.22, 0.56, 0.16))
        L_lit, _, h_lit = look_math.linear_rgb_to_oklch(ramp["lit"][:3])
        L_mid, _, _ = look_math.linear_rgb_to_oklch(ramp["mid"][:3])
        L_sh, _, h_sh = look_math.linear_rgb_to_oklch(ramp["shadow"][:3])
        self.assertGreater(L_lit, L_mid)
        self.assertGreater(L_mid, L_sh)
        # Warm lit shifts green toward yellow-gold; cool shadow shifts toward blue-teal.
        self.assertGreater(abs(look_math.hue_delta_deg(h_lit, h_sh)), 30.0)

    def test_bounce_lod_and_card_geometry_math(self):
        crossings = look_math.estimate_transparent_crossings(4000, 0.45, 2.2)
        bounces = look_math.recommended_transparent_bounces(crossings)
        self.assertGreaterEqual(bounces, 32)
        self.assertLessEqual(bounces, 128)
        lod0 = look_math.lod_level_params(0)
        lod1 = look_math.lod_level_params(1)
        lod2 = look_math.lod_level_params(2)
        self.assertEqual(lod0, (1.0, 1.0))
        self.assertLess(lod2[0], lod1[0])
        self.assertGreater(lod2[1], lod1[1])
        # Area preservation check: keep_ratio * scale^2 ~= 1.0.
        for keep, sc in (lod1, lod2):
            self.assertAlmostEqual(keep * sc * sc, 1.0, places=2)
        pts, uvs = look_math.chamfer_octagon_uvs()
        self.assertEqual(len(pts), pf_spec.CARD_VERTICES)
        self.assertEqual(len(uvs), pf_spec.CARD_VERTICES)


@unittest.skipIf(np is None, "NumPy not available in this interpreter")
class NumpyProceduralGeneratorsTests(unittest.TestCase):
    def test_brush_atlas_determinism_coverage_defringe_and_iso(self):
        from angelo_agent.studios.painterly_foliage import brush_atlas

        for style in ("GOUACHE_CLUSTER", "ANIME_CRISP", "SAKURA_BLOSSOM", "PINE_DAB", "CLOUD_PUFF"):
            rgba1, sha1 = brush_atlas.generate_brush_atlas(style, 512, seed=7)
            rgba2, sha2 = brush_atlas.generate_brush_atlas(style, 512, seed=7)
            self.assertEqual(sha1, sha2, style)
            self.assertTrue(np.array_equal(rgba1, rgba2), style)
            self.assertEqual(rgba1.shape, (512, 512, 4))
            metrics = brush_atlas.measure_atlas_cell_metrics(rgba1)
            self.assertEqual(len(metrics), 4)
            for idx, m in enumerate(metrics):
                self.assertGreaterEqual(m["coverage"], 0.24, f"{style}[{idx}] cov={m['coverage']}")
                self.assertLessEqual(m["coverage"], 0.65, f"{style}[{idx}] cov={m['coverage']}")
                if style == "CLOUD_PUFF":
                    self.assertLessEqual(m["isoperimetric_quotient"], 1.8, f"{style}[{idx}] iso={m['isoperimetric_quotient']}")
                else:
                    self.assertGreaterEqual(m["isoperimetric_quotient"], 2.4, f"{style}[{idx}] iso={m['isoperimetric_quotient']}")
                self.assertGreaterEqual(m["aa_width_px"], 0.8, f"{style}[{idx}] aa={m['aa_width_px']}")
                self.assertLessEqual(m["aa_width_px"], 3.2, f"{style}[{idx}] aa={m['aa_width_px']}")
                self.assertLessEqual(m["defringe_delta"], 0.02, f"{style}[{idx}] defringe={m['defringe_delta']}")

        # Guard empty & NaN custom brush arrays cleanly.
        with self.assertRaises(ValueError):
            brush_atlas.ingest_custom_brush_rgba(np.zeros((0, 0, 4), dtype=np.float32), resolution=512)
        nan_img = np.full((16, 16, 4), np.nan, dtype=np.float32)
        sanitized = brush_atlas.ingest_custom_brush_rgba(nan_img, resolution=512)
        self.assertTrue(np.all(np.isfinite(sanitized)))

        # Baked sRGB albedo helper produces clean finite [0, 1] RGBA (clamps 256 -> 512 min resolution).
        rgba, _ = brush_atlas.generate_brush_atlas("GOUACHE_CLUSTER", 256, seed=11)
        ramp = look_math.derive_painterly_ramp(palette="SUMMER_MEADOW")
        albedo = brush_atlas.build_baked_albedo_atlas(rgba, ramp["lit"], ramp["mid"], ramp["shadow"])
        self.assertEqual(albedo.shape, (512, 512, 4))
        self.assertTrue(np.all(np.isfinite(albedo)))
        self.assertGreaterEqual(float(albedo.min()), 0.0)
        self.assertLessEqual(float(albedo.max()), 1.0)

        # 1:1 custom alpha ingestion preserves non-tiled silhouette (tile_2x2=False) + 1024 atlas speed check.
        import time
        src_leaf = np.zeros((64, 64, 4), dtype=np.float32)
        src_leaf[16:48, 16:48, :3] = 0.5
        src_leaf[16:48, 16:48, 3] = 1.0
        one_to_one, _ = brush_atlas.generate_brush_atlas("CUSTOM", 512, seed=7, custom_rgba=src_leaf, tile_2x2=False)
        self.assertGreater(float(one_to_one[256, 256, 3]), 0.9)
        self.assertLess(float(one_to_one[10, 10, 3]), 0.1)
        t0 = time.perf_counter()
        brush_atlas.generate_brush_atlas("SAKURA_BLOSSOM", 1024, seed=99)
        dt = time.perf_counter() - t0
        self.assertLess(dt, 2.0, f"1024 SAKURA_BLOSSOM took {dt:.2f}s")

    def test_tree_skeleton_and_lobe_math_invariants_across_all_presets(self):
        from angelo_agent.studios.painterly_foliage import lobe_math, tree_skeleton

        for preset in pf_spec.TREE_PRESETS:
            cfg = presets.resolve_tree_preset(preset)
            lobes = tree_skeleton.generate_canopy_lobes(preset, height_m=cfg["height_m"], seed=7)
            self.assertEqual(len(lobes) % 2, 1, f"{preset} should have odd lobe count")
            radii = [max(lb["radii"]) for lb in lobes]
            self.assertGreaterEqual(max(radii) / max(min(radii), 1e-6), 2.0, preset)

            vols = np.array([lb["radii"][0] * lb["radii"][1] * lb["radii"][2] for lb in lobes], dtype=np.float64)
            com = (np.array([lb["center"][:2] for lb in lobes]) * vols[:, None]).sum(axis=0) / max(vols.sum(), 1e-8)
            com_pct = float(np.linalg.norm(com)) / cfg["height_m"]
            self.assertGreaterEqual(com_pct, 0.03, preset)
            self.assertLessEqual(com_pct, 0.13, preset)

            sk = tree_skeleton.generate_branch_skeleton(preset, height_m=cfg["height_m"], lobes=lobes, seed=7)
            if cfg["has_trunk"]:
                self.assertGreater(len(sk["nodes"]), 40, preset)
                self.assertLessEqual(sk["pipe_residual"], 0.05, preset)
                ang_mean = float(np.mean(sk["branch_angles_deg"]))
                self.assertGreaterEqual(ang_mean, 34.0, f"{preset} ang={ang_mean}")
                self.assertLessEqual(ang_mean, 56.0, f"{preset} ang={ang_mean}")
                # Monotone taper: every child radius <= parent radius.
                for idx in range(1, len(sk["nodes"])):
                    p = int(sk["parents"][idx])
                    if p >= 0:
                        self.assertLessEqual(float(sk["radii"][idx]), float(sk["radii"][p]) + 1e-5, preset)
                mesh = tree_skeleton.sweep_skeleton_mesh(sk, lobes)
                self.assertGreater(len(mesh["verts"]), 100, preset)
                self.assertGreater(len(mesh["faces"]), 80, preset)
                self.assertEqual(len(mesh["verts"]), len(mesh["uvs"]))
                self.assertEqual(len(mesh["verts"]), len(mesh["wind_mask"]))
                self.assertEqual(len(mesh["verts"]), len(mesh["pf_ao"]))
                # Verify swept trunk/branch chains have pinched start+tip end caps (zero open boundary edges!).
                from collections import Counter
                edge_counts = Counter()
                for f in mesh["faces"]:
                    nf = len(f)
                    for ei in range(nf):
                        a, b = f[ei], f[(ei + 1) % nf]
                        edge_counts[(a, b) if a < b else (b, a)] += 1
                open_edges = sum(1 for c in edge_counts.values() if c == 1)
                self.assertEqual(open_edges, 0, f"{preset} swept trunk had {open_edges} open boundary edges")
            else:
                self.assertEqual(len(sk["nodes"]), 0, preset)

        # Analytic metaball field gradient points outward on a unit sphere lobe.
        unit_lobes = [{"center": (0.0, 0.0, 2.0), "radii": (1.0, 1.0, 1.0), "weight": 1.0}]
        test_pts = np.array([[0.8, 0.0, 2.0], [0.0, 0.8, 2.0], [0.0, 0.0, 2.8], [-0.5, 0.5, 2.2]], dtype=np.float64)
        _field, nrm = lobe_math.eval_metaball_field_and_gradient(test_pts, unit_lobes)
        expected = test_pts - np.array([0.0, 0.0, 2.0])
        expected /= np.linalg.norm(expected, axis=1, keepdims=True)
        dots = np.sum(nrm * expected, axis=1)
        self.assertTrue(np.all(dots > 0.999), f"dots={dots}")

        # Empty lobes guard in lobe_math returns finite unit fallback normals.
        f0, n0 = lobe_math.eval_metaball_field_and_gradient(test_pts, [])
        self.assertEqual(f0.shape, (len(test_pts),))
        self.assertTrue(np.all(np.isfinite(n0)))

        # K-means++ ellipsoid lobe fitter for RESTYLE_MESH.
        rng = np.random.default_rng(42)
        c1 = rng.normal(loc=[-1.2, 0.0, 3.0], scale=[0.5, 0.5, 0.35], size=(120, 3))
        c2 = rng.normal(loc=[1.2, 0.3, 3.5], scale=[0.6, 0.4, 0.4], size=(120, 3))
        cloud = np.vstack([c1, c2])
        fitted = lobe_math.fit_canopy_lobes_from_points(cloud, k=2, seed=7)
        self.assertEqual(len(fitted), 2)
        fn = lobe_math.compute_smooth_radial_normals(cloud, fitted)
        self.assertEqual(fn.shape, cloud.shape)
        norms = np.linalg.norm(fn, axis=1)
        self.assertTrue(np.allclose(norms, 1.0, atol=1e-4))


class LiveGNRegistryAndUIHostTests(unittest.TestCase):
    def test_live_gn_registry_allowlists_only_view_camera_socket(self):
        # Valid painterly_foliage tree with View Camera ObjectInfo wired from Group Input.
        tree = _build_fake_painterly_tree(camera_socket_name="View Camera", link_camera=True, density_default=25.0)
        live_gn.stamp_verified_tree(tree, source_kind="painterly_foliage")
        ok, man, detail = live_gn.verify_tree_manifest(tree)
        self.assertTrue(ok, detail)
        self.assertEqual(man["source"], "painterly_foliage")

        # Concrete modifier-aware bound succeeds with CAMERA object on View Camera socket.
        cam_mod = SimpleNamespace(
            node_group=tree,
            properties=SimpleNamespace(inputs={"Socket_2": {"value": SimpleNamespace(type="CAMERA")}}),
        )
        bound = live_gn.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), cam_mod, input_count=64, input_area=lambda: 12.0)
        self.assertGreaterEqual(bound, 64)
        self.assertLess(bound, 500000)

        # Denied: View Camera socket bound to a non-CAMERA (MESH) object.
        bad_cam_mod = SimpleNamespace(
            node_group=tree,
            properties=SimpleNamespace(inputs={"Socket_2": {"value": SimpleNamespace(type="MESH")}}),
        )
        with self.assertRaises(RefusalError) as ctx_cam:
            live_gn.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), bad_cam_mod, input_count=64, input_area=lambda: 12.0)
        self.assertEqual(ctx_cam.exception.code, "UNSUPPORTED")

        # Denied: View Camera socket attribute-driven.
        attr_cam_mod = SimpleNamespace(
            node_group=tree,
            properties=SimpleNamespace(inputs={"Socket_2": {"type": "ATTRIBUTE", "value": None}}),
        )
        with self.assertRaises(RefusalError) as ctx_attr:
            live_gn.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), attr_cam_mod, input_count=64, input_area=lambda: 12.0)
        self.assertEqual(ctx_attr.exception.code, "UNSUPPORTED")

        # Verify GeometryNodeSwitch takes max(parents) (no 2x double-count): 30,000-card tree stays under 500k!
        big_tree = _build_fake_painterly_tree(camera_socket_name="View Camera", link_camera=True, density_default=100.0)
        live_gn.stamp_verified_tree(big_tree, source_kind="painterly_foliage")
        big_mod = SimpleNamespace(node_group=big_tree, properties=None)
        big_bound = live_gn.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), big_mod, input_count=64, input_area=lambda: 300.0)
        self.assertLess(big_bound, 500000, f"Switch double-counted: {big_bound}")

        # Oversized area exceeds MAX_EVALUATED_VERTICES -> LIMIT_EXCEEDED.
        mod = SimpleNamespace(node_group=tree, properties=None)
        with self.assertRaises(RefusalError) as ctx_lim:
            live_gn.verify_and_bound_live_gn(SimpleNamespace(), SimpleNamespace(), mod, input_count=64, input_area=lambda: 50000.0)
        self.assertEqual(ctx_lim.exception.code, "LIMIT_EXCEEDED")

        # Denied: ObjectInfo linking Geometry output (only Location output is allowed).
        bad_geo = _build_fake_painterly_tree(camera_socket_name="View Camera", link_camera=True, link_geometry_out=True)
        live_gn.stamp_verified_tree(bad_geo, source_kind="painterly_foliage")
        ok_geo, _, det_geo = live_gn.verify_tree_manifest(bad_geo)
        self.assertFalse(ok_geo)
        self.assertIn("denied_node:GeometryNodeObjectInfo", det_geo)

        # Denied: ObjectInfo wired from wrong socket name ("Source Mesh").
        bad_sock = _build_fake_painterly_tree(camera_socket_name="Source Mesh", link_camera=True)
        live_gn.stamp_verified_tree(bad_sock, source_kind="painterly_foliage")
        ok_bad, _, det_bad = live_gn.verify_tree_manifest(bad_sock)
        self.assertFalse(ok_bad)
        self.assertIn("denied_node:GeometryNodeObjectInfo", det_bad)

        # Denied: Unlinked ObjectInfo (direct pointer).
        bad_unlinked = _build_fake_painterly_tree(camera_socket_name="View Camera", link_camera=False)
        live_gn.stamp_verified_tree(bad_unlinked, source_kind="painterly_foliage")
        ok_un, _, det_un = live_gn.verify_tree_manifest(bad_unlinked)
        self.assertFalse(ok_un)
        self.assertIn("denied_node:GeometryNodeObjectInfo", det_un)

        # Denied: >1 ObjectInfo node (max_oi == 1 for painterly_foliage).
        bad_many = _build_fake_painterly_tree(camera_socket_name="View Camera", link_camera=True, extra_obj_info=1)
        live_gn.stamp_verified_tree(bad_many, source_kind="painterly_foliage")
        ok_many, _, det_many = live_gn.verify_tree_manifest(bad_many)
        self.assertFalse(ok_many)
        self.assertIn("denied_node:GeometryNodeObjectInfo", det_many)

    def test_anime_card_fourth_tab_ltr_and_rtl_layout(self):
        class _Src:
            def __init__(self, can_bake=False):
                self.calls = []
                self.can_bake = can_bake

            def snapshot(self):
                return anime_card.Snapshot(
                    names=("SakuraTree",),
                    engine="CYCLES",
                    active_name="SakuraTree",
                    pf_name="SakuraTree_Canopy",
                    pf_can_bake=self.can_bake,
                    pf_cards=2400,
                    pf_bounces_low=True,
                    pf_cur_bounces=8,
                    pf_rec_bounces=32,
                )

            def apply(self, action, options, _host=None):
                self.calls.append((action, dict(options)))
                return (True, f"ran {action}")

        class _Host:
            def redraw(self):
                pass

            def close(self, _why):
                pass

        class _View:
            _font = 0
            _mono = 1

            def measure(self, text, size, font=0):
                return max(8.0, len(str(text)) * size * 0.55)

            def wrap(self, text, width, size, font=0):
                s = str(text or "")
                return [(s, len(s) * size * 0.55)] if s else []

        src = _Src()
        host = _Host()
        card = anime_card.AnimeCard(src)
        card.select_target_tab("painterly_foliage")
        self.assertEqual(card.active_tab, "PAINTERLY_FOLIAGE")
        # Exercise preset auto-sync (SAKURA auto-picks SAKURA_BLOSSOM + SPRING_SAKURA), state choices & 2-click remove.
        card.act("pf_preset", "SAKURA", host)
        self.assertEqual((card.pf_preset, card.pf_brush, card.pf_palette), ("SAKURA", "SAKURA_BLOSSOM", "SPRING_SAKURA"))
        card.act("pf_density", "HIGH", host)  # invalid choice ignored
        self.assertEqual(card.pf_density, "MEDIUM")
        card.act("pf_density", "DENSE", host)
        self.assertEqual(card.pf_density, "DENSE")
        card.act("pf_card_mode", "BILLBOARD", host)
        card.act("pf_normal_blend", "FULL", host)
        card.act("pf_shadow_source", "BOTH", host)
        card.act("pf_wind", "BREEZE", host)
        self.assertEqual((card.pf_normal_blend, card.pf_shadow_source), ("FULL", "BOTH"))
        # Live-tune mode when pf_can_bake=True immediately fires pf_tune & pf_reroll_seed!
        src.can_bake = True
        card.act("pf_palette", "AUTUMN_MAPLE", host)
        card.act("pf_reroll_seed", None, host)
        self.assertEqual([c[0] for c in src.calls], ["pf_tune", "pf_reroll_seed"])
        src.calls.clear()
        # Build UI geometry in both LTR and RTL without errors.
        from angelo_agent import ui_text
        for rtl in (False, True):
            old_rtl = ui_text.is_rtl
            try:
                ui_text.is_rtl = lambda r=rtl: r
                b = card._build(_View(), 1.0, 1200, SimpleNamespace(hover=None, active=None), src.snapshot(), folded=False)
                self.assertGreater(b.height(), 200.0)
            finally:
                ui_text.is_rtl = old_rtl
        # 2-click remove guard
        card.act("pf_remove", None, host)
        self.assertEqual(card.confirm_remove, "pf_remove")
        self.assertNotIn("pf_remove", [c[0] for c in src.calls])
        card.act("pf_remove", None, host)
        self.assertIsNone(card.confirm_remove)
        # Invoke create, dress, restyle, bake & bounce-fix actions
        for act in ("pf_create_tree", "pf_dress_proxy", "pf_restyle_mesh", "pf_bake_game_ready", "pf_fix_bounces"):
            card.act(act, None, host)
        self.assertEqual(
            [c[0] for c in src.calls],
            ["pf_remove", "pf_create_tree", "pf_dress_proxy", "pf_restyle_mesh", "pf_bake_game_ready", "pf_fix_bounces"],
        )

    def test_discovery_mcp_signature_and_staged_preview_plan(self):
        # Catalog search finds painterly_foliage_ops for all key synonyms (including search-only "ghibli").
        for q in ("ghibli", "painterly tree", "anime tree", "canopy normals", "sakura tree"):
            res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=8)
            kinds = [m["kind"] for m in res.get("matches", ())]
            self.assertIn("painterly_foliage_ops", kinds, f"Query {q!r} got {kinds}")

        # Feature guide search finds painterly_foliage.
        f_res = v330_tools_registry.execute_catalog_search({"query": "ghibli", "scope": "FEATURE", "limit": 6})
        f_ids = [m["id"] for m in f_res.get("matches", ())]
        self.assertIn("painterly_foliage", f_ids, f"Feature search got {f_ids}")

        # Signature card classifies painterly_foliage_ops in Creation & Procedural.
        self.assertEqual(asc.classify_domain("painterly_foliage_ops"), "Creation & Procedural")
        sig = asc.signature_for_kind("painterly_foliage_ops")
        self.assertIsNotNone(sig)
        self.assertIn("DRESS_PROXY needs proxy_object", sig)

        # Feature guide & External MCP deferred payload budget (<= 16,500 B).
        self.assertIn("painterly_foliage", {g.id for g in feature_guide.GUIDES})
        self.assertIn("painterly_foliage_ops", v4r.V400_SCHEMAS)
        deferred_bytes = len(json.dumps(external_mcp_tools.app_tools("deferred"), separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(deferred_bytes, 16500)

        # Staged PREVIEW planning works cleanly without Blender, tracks alias, and enforces path confinement.
        import tempfile
        tree_obj = SimpleNamespace(name="HeroOak", type="MESH", library=None, override_library=None, data=SimpleNamespace(name="HeroOak", library=None))
        scene = SimpleNamespace(objects={"HeroOak": tree_obj})
        stage_ctx = SimpleNamespace(scene=scene, objects=scene.objects, aliases={}, extras={}, track_id="trk-pf", is_live_card=False)
        rec = v4r.v400_apply_scene_or_create_kernel(
            stage_ctx,
            {
                "kind": "painterly_foliage_ops",
                "target": None,
                "parameters": {
                    "operation": "CREATE_TREE",
                    "preset": "BROADLEAF",
                    "alias": "hero_tree",
                },
            },
        )
        self.assertTrue(rec["ok"] and rec["preview_only"] and not rec["scene_changed"])
        # CREATE_TREE alias resolves to root Empty (base_nm) matching live commit!
        self.assertEqual(stage_ctx.extras.get("v400_planned_aliases", {}).get("hero_tree"), "Painterly_Broadleaf")
        # Chaining DRESS_PROXY(in_place=True, alias="dressed") -> SET_PARAMS($dressed) -> BAKE_GAME_READY($dressed) works in PREVIEW!
        rec_dp = v4r.v400_apply_scene_or_create_kernel(
            stage_ctx,
            {"kind": "painterly_foliage_ops", "target": None, "parameters": {"operation": "DRESS_PROXY", "proxy_object": "HeroOak", "in_place": True, "alias": "dressed"}},
        )
        self.assertTrue(rec_dp["ok"])
        rec_sp = v4r.v400_apply_scene_or_create_kernel(
            stage_ctx,
            {"kind": "painterly_foliage_ops", "target": None, "parameters": {"operation": "SET_PARAMS", "target_object": "$dressed", "wind_strength": 0.4}},
        )
        self.assertTrue(rec_sp["ok"])
        rec_bk = v4r.v400_apply_scene_or_create_kernel(
            stage_ctx,
            {"kind": "painterly_foliage_ops", "target": None, "parameters": {"operation": "BAKE_GAME_READY", "target_object": "$dressed", "lod_count": 3}},
        )
        self.assertEqual(rec_bk["estimated"]["will_create"], ["HeroOak_LOD0", "HeroOak_LOD1", "HeroOak_LOD2"])

        with tempfile.TemporaryDirectory() as td, v300_path_guard.server_confinement(td):
            with self.assertRaises(RefusalError):
                v4r.v400_apply_scene_or_create_kernel(
                    stage_ctx,
                    {
                        "kind": "painterly_foliage_ops",
                        "target": None,
                        "parameters": {
                            "operation": "BAKE_GAME_READY",
                            "target_object": "HeroOak",
                            "export_format": "GLB",
                            "output_dir": "../../etc/evil",
                        },
                    },
                )
            # Inherited custom_alpha_path inside target object metadata is also confined on SET_PARAMS/BAKE_GAME_READY.
            esc_obj = SimpleNamespace(
                name="EscTree",
                type="MESH",
                library=None,
                override_library=None,
                data=SimpleNamespace(name="EscTree", library=None),
                get=lambda k, d=None: json.dumps({"custom_alpha_path": "/etc/passwd"}) if k == pf_spec.META_KEY else d,
            )
            esc_scene = SimpleNamespace(objects={"EscTree": esc_obj})
            esc_ctx = SimpleNamespace(scene=esc_scene, objects=esc_scene.objects, aliases={}, extras={}, track_id="trk-esc", is_live_card=False)
            with self.assertRaises(RefusalError):
                v4r.v400_apply_scene_or_create_kernel(
                    esc_ctx,
                    {
                        "kind": "painterly_foliage_ops",
                        "target": None,
                        "parameters": {"operation": "BAKE_GAME_READY", "target_object": "EscTree"},
                    },
                )


if __name__ == "__main__":
    unittest.main()
