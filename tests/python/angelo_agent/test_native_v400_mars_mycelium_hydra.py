# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit & integration tests for MARS-02 MYCELIUM and MARS-03 HYDRA-TREE (Angelo v4.0.0)."""

import ast
import copy
import json
import math
import re
import tempfile
import unittest
from pathlib import Path

from angelo_agent import (
    apvm_lite,
    headless_fast_path,
    mars_hydra_tree,
    mars_mycelium,
    perf_flags,
    post_review_guide,
    tool_specs,
)

SCN_HANDLE = "scn:0123456789abcdef0123456789abcdef:1"
SCN_BASE = {"write_set": [{"handle": SCN_HANDLE, "revision": "rev_1"}]}
ADDON_DIR = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent"


def _validate_real(program):
    """Validate single or chunked program against REAL tool_specs.validate_call."""
    if "programs" in program:
        validated_chunks = []
        for ch in program["programs"]:
            clean, _ = headless_fast_path.extract_host_post_actions({"mode": program.get("mode", "APPLY"), **ch})
            validated_chunks.append(tool_specs.validate_call("angelo_scene_program", clean))
        return validated_chunks, program.get("post")
    clean, host_post = headless_fast_path.extract_host_post_actions(program)
    return tool_specs.validate_call("angelo_scene_program", clean), host_post


def _make_rgb_frame(w, h, fn):
    buf = bytearray(w * h * 3)
    for y in range(h):
        for x in range(w):
            r, g, b = fn(x, y, w, h)
            off = (y * w + x) * 3
            buf[off] = max(0, min(255, int(r)))
            buf[off + 1] = max(0, min(255, int(g)))
            buf[off + 2] = max(0, min(255, int(b)))
    return w, h, bytes(buf)


def _well_exposed_hero_frame(w=64, h=64):
    def _px(x, y, ww, hh):
        nx, ny = (x / max(1, ww - 1)) * 2.0 - 1.0, (y / max(1, hh - 1)) * 2.0 - 1.0
        dist = math.hypot(nx, ny)
        if dist < 0.55:
            # Lit colorful golden-amber hero sphere with specular highlight + shaded rim.
            nz = math.sqrt(max(0.0, 0.55 * 0.55 - dist * dist)) / 0.55
            lit = max(0.08, min(1.0, 0.25 + 0.75 * max(0.0, (-0.45 * nx - 0.5 * ny + 0.74 * nz))))
            spec = (max(0.0, (-0.3 * nx - 0.4 * ny + 0.86 * nz)) ** 10) * 140.0
            return (min(255, int(220 * lit + spec)), min(255, int(135 * lit + spec)), min(255, int(45 * lit + spec)))
        # Cool studio gradient background with crisp shadow on lower-right.
        bg_v = 68 + int(115 * (1.0 - y / max(1, hh - 1)))
        if nx > 0.15 and ny > 0.25:
            bg_v = int(bg_v * 0.40)
        return (int(bg_v * 0.80), int(bg_v * 0.92), min(255, int(bg_v * 1.15)))
    return _make_rgb_frame(w, h, _px)


class TestMarsHygieneAndFlags(unittest.TestCase):
    """Verify <=480 line caps, SPDX headers, zero bpy/star imports, feature flags, and telemetry."""

    def test_module_line_limits_spdx_and_clean_imports(self):
        for fname in ("mars_mycelium.py", "mars_hydra_tree.py"):
            path = ADDON_DIR / fname
            src = path.read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLessEqual(len(lines), 480, f"{fname} has {len(lines)} lines (> 480)")
            self.assertIn("SPDX-FileCopyrightText:", lines[0])
            self.assertIn("SPDX-License-Identifier:", lines[1])
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for al in node.names:
                        self.assertNotIn(al.name.split(".")[0], ("bpy", "PIL", "matplotlib"))
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    self.assertNotIn(mod, ("bpy", "PIL", "matplotlib"))
                    for al in node.names:
                        self.assertNotEqual(al.name, "*", f"Star import forbidden in {fname}")

    def test_feature_flags_cleanly_disable_both_engines(self):
        with self.assertRaises(mars_mycelium.MyceliumDisabledError):
            mars_mycelium.compile_spatial_zones(
                [{"name": "z1", "script": "box('A', at=(0, 0, 0.5))"}],
                environ={"ANGELO_MARS_MYCELIUM": "0"},
            )
        dummy = lambda *_a, **_kw: None
        with self.assertRaises(mars_hydra_tree.HydraDisabledError):
            mars_hydra_tree.run_hydra_tournament(
                [{"id": "a"}, {"id": "b"}],
                apply_fn=dummy, render_fn=dummy, checkpoint_fn=dummy, restore_fn=dummy,
                environ={"ANGELO_MARS_HYDRA": "0"},
            )

    def test_trace_telemetry_recorded_for_both_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "mars_trace.jsonl"
            env = {"ANGELO_TRACE_LOG": str(log_path), "ANGELO_TRACE_TELEMETRY": "1"}
            mars_mycelium.compile_spatial_zones(
                [{"name": "arch", "script": "box('Wall', size=(2, 0.5, 2), at=(0, 0, 1))"}],
                environ=env,
            )
            f_good = _well_exposed_hero_frame(32, 32)
            f_dark = _make_rgb_frame(32, 32, lambda *_a: (10, 10, 10))
            mars_hydra_tree.run_hydra_tournament(
                [{"id": "good"}, {"id": "dark"}],
                apply_fn=lambda v: v["id"],
                render_fn=lambda v: f_good if v["id"] == "good" else f_dark,
                checkpoint_fn=lambda _n: None,
                restore_fn=lambda _n: None,
                tile_size=(48, 48),
                environ=env,
            )
            recs = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            stages = [r["stage"] for r in recs]
            self.assertIn("mars_mycelium", stages)
            self.assertIn("mars_hydra_tree", stages)
            for st in ("mars_mycelium", "mars_hydra_tree"):
                r = next(x for x in recs if x["stage"] == st)
                self.assertGreaterEqual(r["ms"], 0.0)
                self.assertIsInstance(r.get("extra"), dict)


class TestMarsMycelium(unittest.TestCase):
    """Comprehensive tests for MARS-02 MYCELIUM parallel spatial-contract compiler & atomic merger."""

    def _four_zones(self):
        palette = {
            "Limestone": {"color": (0.82, 0.78, 0.70), "rough": 0.74, "metal": 0.0},
            "Brass": {"color": (0.85, 0.65, 0.22), "rough": 0.22, "metal": 0.92},
        }
        zones = [
            {
                "name": "arch",
                "bounds": [[-6.0, 2.0, 0.0], [6.0, 6.0, 5.0]],
                "ground_z": 0.0,
                "script": """
stone = mat("Limestone", color=(0.82, 0.78, 0.70), rough=0.74)
base = box("Base", size=(10.0, 2.0, 0.4), at=(0, 4.0, 0.2), mat=stone)
for i, x in enumerate(linspace(-3.0, 3.0, 3)):
    pillar = cyl(f"Pillar_{i}", r=0.3, h=3.6, segs=24, at=(x, 4.0, 2.2), mat=stone)
trim = box("Trim", size=(10.0, 0.6, 0.2), at=(0, 4.0, 4.1), mat="Brass")
""",
            },
            {
                "name": "props",
                "bounds": [[-5.0, -4.0, 0.0], [-1.0, 1.0, 2.5]],
                "ground_z": 0.0,
                "script": """
stone = mat("Limestone", color=(0.82, 0.78, 0.70), rough=0.74, metal=0.0)
brass = mat("Brass", color=(0.85, 0.65, 0.22), rough=0.22, metal=0.92)
base = box("Base", size=(2.0, 0.8, 0.5), at=(-3.0, -1.5, 0.25), mat=stone)
trim = cyl("Trim", r=0.12, h=1.4, segs=20, at=(-3.0, -0.5, 0.7), mat=brass)
""",
            },
            {
                "name": "hero",
                "bounds": [[1.0, -3.0, 0.0], [4.0, 1.0, 3.0]],
                "ground_z": 0.0,
                "script": """
base = cyl("Base", r=0.6, h=0.3, segs=32, at=(2.5, -1.0, 0.15), mat="Limestone")
trim = torus("Trim", major=0.55, minor=0.06, at=(2.5, -1.0, 0.36), mat="Brass")
hero = anime_hero(name="Guide", at=(2.5, -1.0, 0.3))
measure("BOUNDS", base)
deliver(renders=[shot("courtyard_hero.png", res=(512, 384), samples=32)])
""",
            },
            {
                "name": "lighting",
                "script": """
sky(elevation_deg=26.0, rotation_deg=115.0, strength=1.1)
light("Key", kind="AREA", energy=320.0, at=(4.0, -6.0, 6.0), look_at=(0, 1.0, 1.5), size=2.5)
cam = camera("HeroCam", at=(0.0, -9.0, 2.8), look_at=(0.0, 1.5, 1.5), lens=42.0)
cycles(samples=48, device="GPU", resolution=(1024, 768))
""",
            },
        ]
        return zones, palette

    def test_four_zones_parallel_zero_collisions_material_dedup_and_validation(self):
        zones, palette = self._four_zones()
        res_par = mars_mycelium.compile_spatial_zones(zones, palette=palette, max_workers=4, base_args=SCN_BASE)
        res_seq = mars_mycelium.compile_spatial_zones(zones, palette=palette, max_workers=1, base_args=SCN_BASE)

        # Deterministic: parallel ThreadPoolExecutor output == single-thread output!
        self.assertEqual(res_par["program"], res_seq["program"])
        self.assertTrue(res_par["ok"])
        self.assertTrue(res_par["spatial_contract"]["ok"], res_par["spatial_contract"]["warnings"])
        self.assertEqual(res_par["spatial_contract"]["bounds_overflows"], [])
        self.assertEqual(res_par["spatial_contract"]["cross_zone_overlaps"], [])
        self.assertEqual(res_par["spatial_contract"]["ungrounded_zones"], [])

        # Validate EVERY emitted op against real tool_specs.validate_call!
        validated, host_post = _validate_real(res_par["program"])
        ops = validated["operations"]

        # Verify zero alias collisions, valid <=32-char z_<zone>_<alias> namespace isolation.
        aliases = [op["parameters"]["alias"] for op in ops if op.get("parameters", {}).get("alias")]
        self.assertEqual(len(aliases), len(set(aliases)))
        for al in aliases:
            self.assertRegex(al, r"^z_[a-z0-9_]+$")
            self.assertLessEqual(len(al), 32)
        for prefix in ("z_arch_", "z_props_", "z_hero_", "z_lighting_"):
            self.assertTrue(any(al.startswith(prefix) for al in aliases), f"Missing namespace {prefix}")

        # Verify object names isolated cleanly across zones (even though 3 zones created 'Base' & 'Trim'!).
        obj_names = [
            op["parameters"]["name"] for op in ops
            if op["kind"] in ("create_primitive", "object_duplicate", "anime_character_base", "camera_create", "light_create")
            and op["parameters"].get("name")
        ]
        self.assertEqual(len(obj_names), len(set(obj_names)))

        # Verify shared "Limestone" & "Brass" materials deduplicated into ONE material_principled each!
        mp_ops = [op for op in ops if op["kind"] == "material_principled"]
        mp_by_name = {}
        for op in mp_ops:
            mp_by_name.setdefault(op["parameters"]["name"], []).append(op)
        self.assertEqual(len(mp_by_name["Limestone"]), 1)
        self.assertEqual(len(mp_by_name["Brass"]), 1)
        lime_targets = [mp_by_name["Limestone"][0]["target"]] + list(mp_by_name["Limestone"][0]["parameters"]["also"])
        brass_targets = [mp_by_name["Brass"][0]["target"]] + list(mp_by_name["Brass"][0]["parameters"]["also"])
        self.assertTrue(any(t.startswith("$z_arch_") for t in lime_targets))
        self.assertTrue(any(t.startswith("$z_props_") for t in lime_targets))
        self.assertTrue(any(t.startswith("$z_hero_") for t in lime_targets))
        self.assertTrue(any(t.startswith("$z_arch_") for t in brass_targets))
        self.assertTrue(any(t.startswith("$z_props_") for t in brass_targets))
        self.assertTrue(any(t.startswith("$z_hero_") for t in brass_targets))
        self.assertEqual(res_par["materials"]["shared_across_zones"], ["Brass", "Limestone"])
        self.assertGreaterEqual(res_par["materials"]["coalesced_ops"], 4)
        self.assertEqual(host_post["render"][0]["output"], "courtyard_hero.png")

    def test_bounds_overflow_warn_strict_and_clamp(self):
        zone = {
            "name": "tower",
            "bounds": [[0.0, 0.0, 0.0], [2.0, 2.0, 2.0]],
            "script": "box('Block', size=(2.0, 1.0, 1.0), at=(2.5, 1.0, 0.5))",  # x in [1.5, 3.5] -> over +1.5m
        }
        warn_res = mars_mycelium.compile_spatial_zones([zone], bounds_mode="WARN")
        self.assertFalse(warn_res["spatial_contract"]["ok"])
        ov = warn_res["spatial_contract"]["bounds_overflows"][0]
        self.assertEqual(ov["zone"], "tower")
        self.assertAlmostEqual(ov["over"][0], 1.5, places=4)
        self.assertAlmostEqual(ov["max_delta"], 1.5, places=4)

        with self.assertRaises(mars_mycelium.MyceliumError):
            mars_mycelium.compile_spatial_zones([zone], bounds_mode="STRICT")

        clamp_res = mars_mycelium.compile_spatial_zones([zone], bounds_mode="CLAMP")
        self.assertTrue(clamp_res["zones"][0]["clamped"])
        sb = clamp_res["zones"][0]["scene_bounds"]
        self.assertGreaterEqual(sb["min"][0], -1e-4)
        self.assertLessEqual(sb["max"][0], 2.0 + 1e-4)
        _validate_real(clamp_res["program"])

    def test_cross_zone_aabb_overlap_and_touching_non_overlap(self):
        # Overlapping cubes: A in [0, 2]^3, B in [1, 3] x [0, 2] x [0, 2] -> overlap 1x2x2 = 4.0 m^3.
        ov_zones = [
            {"name": "left", "bounds": [[0, 0, 0], [1, 2, 2]], "script": "box('A', size=2.0, at=(1, 1, 1))"},
            {"name": "right", "bounds": [[1, 0, 0], [3, 2, 2]], "script": "box('B', size=2.0, at=(2, 1, 1))"},
        ]
        res = mars_mycelium.compile_spatial_zones(ov_zones)
        self.assertFalse(res["spatial_contract"]["ok"])
        overlaps = res["spatial_contract"]["cross_zone_overlaps"]
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0]["zones"], ["left", "right"])
        self.assertEqual(overlaps[0]["overlap_dims"], [1.0, 2.0, 2.0])
        self.assertAlmostEqual(overlaps[0]["overlap_volume"], 4.0, places=5)
        self.assertTrue(overlaps[0]["declared_disjoint"])

        # Exactly touching faces at x=0: NO overlap reported!
        touch_zones = [
            {"name": "west", "bounds": [[-2, 0, 0], [0, 2, 2]], "script": "box('W', size=2.0, at=(-1, 1, 1))"},
            {"name": "east", "bounds": [[0, 0, 0], [2, 2, 2]], "script": "box('E', size=2.0, at=(1, 1, 1))"},
        ]
        res_touch = mars_mycelium.compile_spatial_zones(touch_zones)
        self.assertTrue(res_touch["spatial_contract"]["ok"])
        self.assertEqual(res_touch["spatial_contract"]["cross_zone_overlaps"], [])

    def test_ground_z_detection_and_auto_ground_shift(self):
        floating = [{"name": "statue", "ground_z": 0.0, "script": "box('Pedestal', size=1.0, at=(0, 0, 1.75))"}]
        res_warn = mars_mycelium.compile_spatial_zones(floating, auto_ground_z=False)
        self.assertFalse(res_warn["spatial_contract"]["ok"])
        self.assertFalse(res_warn["zones"][0]["grounded"])
        self.assertAlmostEqual(res_warn["zones"][0]["ground_delta_z"], -1.25, places=4)

        res_fix = mars_mycelium.compile_spatial_zones(floating, auto_ground_z=True)
        self.assertTrue(res_fix["spatial_contract"]["ok"])
        self.assertTrue(res_fix["zones"][0]["grounded"])
        self.assertAlmostEqual(res_fix["zones"][0]["auto_grounded_shift_z"], -1.25, places=4)
        self.assertAlmostEqual(res_fix["zones"][0]["scene_bounds"]["min"][2], 0.0, places=4)
        _validate_real(res_fix["program"])

    def test_auto_chunking_over_128_merged_ops_validates_every_chunk(self):
        palette = {"Limestone": {"color": (0.8, 0.76, 0.7), "rough": 0.7}}
        zones = []
        for zi in range(4):
            lines = [
                f"box('Block_{i}', size={0.4 + 0.005 * i:.3f}, at=({zi * 12.0 + (i % 6) * 1.2:.2f}, {(i // 6) * 1.2:.2f}, 0.5), mat='Limestone')"
                for i in range(45)
            ]
            zones.append({"name": f"sector_{zi}", "script": "\n".join(lines)})
        res = mars_mycelium.compile_spatial_zones(zones, palette=palette, max_workers=4)
        prog = res["program"]
        self.assertIn("programs", prog)
        self.assertNotIn("operations", prog)
        self.assertGreaterEqual(len(prog["programs"]), 2)
        self.assertLessEqual(len(prog["programs"]), 6)
        self.assertGreater(res["stats"]["emitted_ops"], 128)
        for ch in prog["programs"]:
            self.assertLessEqual(len(ch["operations"]), 128)
        _validate_real(prog)

    def test_raw_operations_zone_conflict_rename_and_contract_prompt(self):
        zones = [
            {
                "name": "z_raw",
                "operations": [
                    {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": "Cube", "alias": "box", "size": 1.0, "location": [-3.0, 0.0, 0.5]}},
                    {"kind": "material_principled", "target": "$box", "parameters": {"name": "Accent", "inputs": {"Base Color": [0.9, 0.1, 0.1, 1.0], "Roughness": 0.4}}},
                ],
            },
            {
                "name": "z_dsl",
                "script": 'box("Cube", size=1.0, at=(3.0, 0.0, 0.5)).mat("Accent", color=(0.1, 0.2, 0.9), rough=0.4)',
            },
        ]
        res = mars_mycelium.compile_spatial_zones(zones)
        self.assertEqual(len(res["materials"]["conflicts_renamed"]), 1)
        _validate_real(res["program"])

        prompt = mars_mycelium.build_zone_contract_prompt(
            "courtyard_props", bounds=[[-5, -4, 0], [-1, 1, 2.5]], ground_z=0.0,
            palette={"Limestone": {"color": "#d0c7b3"}, "Brass": {"color": (0.85, 0.65, 0.2), "metal": 0.9}},
            neighbor_bounds={"arch": [[-6, 2, 0], [6, 6, 5]]},
            objective="Author benches and lanterns",
            extra_rules=["Keep walkable center aisle clear"],
        )
        for token in ("courtyard_props", "Allowed AABB", "Ground plane Z: 0.0000m", "Brass, Limestone", "arch", "walkable"):
            self.assertIn(token, prompt)

    def test_long_zone_and_alias_names_palette_assign_weather_barrier_and_budget_cap(self):
        palette = {"Limestone": {"Base Color": [0.8, 0.76, 0.68, 1.0], "Roughness": 0.72}}
        zones = [
            {
                "name": "very_long_courtyard_architecture_zone_north",
                "script": """
col = cyl("very_long_ornamental_limestone_column_alpha", r=0.3, h=3.0, at=(0, 3, 1.5), mat="Limestone")
grd = plane("courtyard_floor", size=6.0, at=(0, 3, 0), mat="Limestone")
weather([col], ground=grd, preset="MOSSY_RUIN", apply_shader=True)
""",
            },
            {
                "name": "very_long_courtyard_architecture_zone_south",
                "operations": [
                    {"kind": "create_primitive", "target": None, "parameters": {
                        "primitive": "CUBE", "name": "very_long_ornamental_limestone_column_alpha",
                        "alias": "very_long_ornamental_limestone_column_alpha", "size": 1.0, "location": [0.0, -3.0, 0.5],
                    }},
                    {"kind": "material_assign", "target": "$very_long_ornamental_limestone_column_alpha",
                     "parameters": {"material": "Limestone"}},
                ],
            },
        ]
        res = mars_mycelium.compile_spatial_zones(zones, palette=palette, base_args=SCN_BASE)
        validated, _ = _validate_real(res["program"])
        # Because zone 1 had a weathering_ops barrier, zone 1 keeps material_principled and zone 2 gets material_assign!
        mp = [op for op in validated["operations"] if op["kind"] == "material_principled"]
        ma = [op for op in validated["operations"] if op["kind"] == "material_assign"]
        self.assertEqual(len(mp), 1)
        self.assertEqual(len(ma), 1)
        self.assertEqual(ma[0]["parameters"]["material"], "Limestone")
        for op in validated["operations"]:
            al = op.get("parameters", {}).get("alias")
            if al:
                self.assertLessEqual(len(al), 32)
                self.assertRegex(al, r"^[A-Za-z][A-Za-z0-9_]{0,31}$")

        # Exceeding 6 x 128 = 768 ops raises MyceliumError cleanly.
        huge = [{"name": f"z{i}", "operations": [
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": f"b{j}", "size": 0.5 + 0.001 * j, "location": [float(j), float(i * 3), 0.25]}}
            for j in range(120)
        ]} for i in range(7)]
        with self.assertRaises(mars_mycelium.MyceliumError):
            mars_mycelium.compile_spatial_zones(huge, optimize=False)


class TestMarsHydraTree(unittest.TestCase):
    """Comprehensive tests for MARS-03 HYDRA-TREE speculative branching, scoring, PNG sheet, and sweeps."""

    def test_four_variant_tournament_picks_best_commits_only_winner_and_renders_valid_png(self):
        base_scene = {"objects": ["HeroMesh"], "lighting": "default", "history": []}
        state = copy.deepcopy(base_scene)
        checkpoints = {}
        events = []

        def checkpoint_fn(name):
            checkpoints[name] = copy.deepcopy(state)
            events.append(("checkpoint", name))

        def restore_fn(name):
            state.clear()
            state.update(copy.deepcopy(checkpoints[name]))
            events.append(("restore", name))

        def apply_fn(var):
            state["lighting"] = var["id"]
            state["objects"].append(f"Light_{var['id']}")
            events.append(("apply", var["id"]))
            return {"applied": var["id"]}

        frames = {
            "crushed_dark": _make_rgb_frame(64, 64, lambda x, y, _w, _h: (8 + (x % 4), 8 + (y % 4), 10)),
            "golden_hero": _well_exposed_hero_frame(64, 64),
            "blown_overexp": _make_rgb_frame(64, 64, lambda x, y, _w, _h: (248 + (x % 5), 248 + (y % 5), 252)),
            "flat_grey": _make_rgb_frame(64, 64, lambda *_a: (128, 128, 128)),
        }
        variants = [{"id": k, "label": k} for k in ("crushed_dark", "golden_hero", "blown_overexp", "flat_grey")]

        with tempfile.TemporaryDirectory() as tmp:
            sheet_path = Path(tmp) / "hydra_sheet.png"
            res = mars_hydra_tree.run_hydra_tournament(
                variants,
                apply_fn=apply_fn,
                render_fn=lambda v: frames[v["id"]],
                checkpoint_fn=checkpoint_fn,
                restore_fn=restore_fn,
                metric="BALANCED",
                pick="BEST",
                tile_size=(96, 72),
                output_sheet_path=sheet_path,
            )

            self.assertTrue(res["ok"])
            self.assertTrue(res["committed"])
            self.assertEqual(res["committed_index"], 1)
            self.assertEqual(res["winner"]["index"], 1)
            self.assertEqual(res["winner"]["label"], "golden_hero")
            self.assertEqual(res["winner"]["rank"], 1)
            self.assertGreater(res["winner"]["score"], 0.65)
            for loser in res["rankings"][1:]:
                self.assertLess(loser["score"], res["winner"]["score"] - 0.35)

            # Scene contains ONLY base objects + winning variant light (zero pollution from losers!).
            self.assertEqual(state["lighting"], "golden_hero")
            self.assertEqual(state["objects"], ["HeroMesh", "Light_golden_hero"])
            self.assertEqual(events[0], ("checkpoint", "hydra_base"))
            self.assertEqual(events[-2], ("restore", "hydra_base"))
            self.assertEqual(events[-1], ("apply", "golden_hero"))

            # Verify valid PNG bytes on return AND on disk, decodable by BOTH pure-Python & post_review_guide decoders!
            png = res["contact_sheet_png"]
            self.assertEqual(png, sheet_path.read_bytes())
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            sw, sh, rgb = mars_hydra_tree.decode_png_rgb(png)
            self.assertEqual([sw, sh], res["contact_sheet_size"])
            rgba_np = post_review_guide._decode_png_bytes_rgba(png)
            self.assertEqual((int(rgba_np.shape[1]), int(rgba_np.shape[0])), (sw, sh))

            # Verify vivid GREEN winner highlight border around Rank #1 (top-left cell at x=8, y=8).
            def _px(px, py):
                off = (py * sw + px) * 3
                return (rgb[off], rgb[off + 1], rgb[off + 2])

            self.assertEqual(_px(8, 8), (46, 220, 96))
            self.assertEqual(_px(8 + 96 + 7, 8 + 16 + 72 + 7), (46, 220, 96))
            # Rank #2 (top-right cell) has neutral slate border (64, 70, 80), NOT green!
            cell2_x = 8 + (96 + 8) + 8
            self.assertEqual(_px(cell2_x, 8), (64, 70, 80))
            # Header bar of Rank #1 contains bright mint-green bitmap font text pixels!
            bar_colors = {_px(x, y) for y in range(12, 28) for x in range(12, 12 + 96)}
            self.assertIn((140, 255, 168), bar_colors)

    def test_pick_sheet_leaves_base_scene_unpolluted_and_exception_restores_base(self):
        state = {"val": "base"}
        snaps = {}
        f_a = _well_exposed_hero_frame(40, 40)
        f_b = _make_rgb_frame(40, 40, lambda *_a: (20, 20, 20))
        res = mars_hydra_tree.run_hydra_tournament(
            [{"id": "a"}, {"id": "b"}],
            apply_fn=lambda v: state.__setitem__("val", v["id"]),
            render_fn=lambda v: mars_hydra_tree.encode_png_rgb(f_a[2], 40, 40) if v["id"] == "a" else f_b,
            checkpoint_fn=lambda n: snaps.__setitem__(n, dict(state)),
            restore_fn=lambda n: (state.clear(), state.update(snaps[n])),
            pick="SHEET",
            tile_size=(64, 64),
        )
        self.assertFalse(res["committed"])
        self.assertIsNone(res["committed_index"])
        self.assertEqual(state["val"], "base")

        # Mid-tournament failure must restore base checkpoint!
        def _boom(v):
            if v["id"] == "b":
                raise RuntimeError("GPU OOM")
            return f_a

        with self.assertRaises(RuntimeError):
            mars_hydra_tree.run_hydra_tournament(
                [{"id": "a"}, {"id": "b"}],
                apply_fn=lambda v: state.__setitem__("val", v["id"]),
                render_fn=_boom,
                checkpoint_fn=lambda n: snaps.__setitem__(n, dict(state)),
                restore_fn=lambda n: (state.clear(), state.update(snaps[n])),
                tile_size=(64, 64),
            )
        self.assertEqual(state["val"], "base")

    def test_metrics_custom_score_fn_and_standalone_contact_sheet(self):
        hero = _well_exposed_hero_frame(48, 48)
        dark = _make_rgb_frame(48, 48, lambda *_a: (12, 12, 12))
        for metric in ("BALANCED", "CONTRAST", "EXPOSURE", "COVERAGE"):
            s_hero, _ = mars_hydra_tree.score_frame(hero[2], 48, 48, metric=metric)
            s_dark, _ = mars_hydra_tree.score_frame(dark[2], 48, 48, metric=metric)
            self.assertGreater(s_hero, s_dark, f"Hero should beat dark under {metric}")

        # Custom score_fn overrides built-in metric deterministically.
        res = mars_hydra_tree.run_hydra_tournament(
            [{"id": "a", "pref": 0.2}, {"id": "b", "pref": 0.9}],
            apply_fn=lambda _v: None,
            render_fn=lambda _v: hero,
            checkpoint_fn=lambda _n: None,
            restore_fn=lambda _n: None,
            score_fn=lambda _m, v: v["pref"],
            tile_size=(48, 48),
        )
        self.assertEqual(res["winner"]["index"], 1)

        # Standalone compose_contact_sheet with explicit cols & winner_index=2.
        png = mars_hydra_tree.compose_contact_sheet(
            [dark, dark, hero, dark], ["V1", "V2", "WIN", "V4"], cols=4, tile_size=(48, 48), winner_index=2,
        )
        sw, sh, rgb = mars_hydra_tree.decode_png_rgb(png)
        self.assertGreater(sw, sh)
        cell2_x = 8 + 2 * (48 + 8 + 8)
        off = (8 * sw + cell2_x) * 3
        self.assertEqual((rgb[off], rgb[off + 1], rgb[off + 2]), (46, 220, 96))

    def test_expand_parametric_sweep_compiles_cleanly_with_apvm_lite(self):
        # Includes a dict literal `{...}` in template to verify safe placeholder substitution!
        template = (
            'profile("Hex", shape={"kind": "regular", "sides": 6, "radius": 0.4}, depth=0.3)\n'
            'sky(elevation_deg={elev}, rotation_deg={rot}, strength={strength})\n'
            'camera("Shot", at=(0, -6, 2.2), lens={lens})\n'
        )
        variants = mars_hydra_tree.expand_parametric_sweep(
            template,
            {"elev": [10.0, 28.0, 52.0], "rot": [30.0, 140.0, 250.0], "strength": [1.1], "lens": [35.0, 65.0]},
            max_variants=8,
        )
        self.assertEqual(len(variants), 8)
        # First and last corners of parameter space both covered via strided sampling.
        self.assertEqual(variants[0]["params"]["elev"], 10.0)
        self.assertEqual(variants[-1]["params"]["elev"], 52.0)
        for v in variants:
            prog = apvm_lite.compile_script_to_program(v["script"], base_args=SCN_BASE)
            _validate_real(prog)

        # ZIP mode pairs curated lighting presets 1-to-1.
        zip_vars = mars_hydra_tree.expand_parametric_sweep(
            'tree("{species}", height=5.0, seed={seed})',
            {"species": ["English Oak", "Japanese Maple", "Scots Pine", "Silver Birch"], "seed": [1, 7, 19, 42]},
            mode="ZIP",
        )
        self.assertEqual(len(zip_vars), 4)
        self.assertIn('"Japanese Maple"', zip_vars[1]["script"])
        self.assertIn("seed=7", zip_vars[1]["script"])
        for v in zip_vars:
            prog = apvm_lite.compile_script_to_program(v["script"], base_args=SCN_BASE)
            _validate_real(prog)

    def test_eight_variant_sheet_numpy_and_path_frame_inputs(self):
        try:
            import numpy as np
        except ImportError:
            np = None
        hero = _well_exposed_hero_frame(48, 48)
        dark = _make_rgb_frame(48, 48, lambda *_a: (14, 14, 14))
        with tempfile.TemporaryDirectory() as tmp:
            png_path = Path(tmp) / "tile.png"
            png_path.write_bytes(mars_hydra_tree.encode_png_rgb(hero[2], 48, 48))
            rgba_buf = bytearray(48 * 48 * 4)
            rgba_buf[0::4], rgba_buf[1::4], rgba_buf[2::4], rgba_buf[3::4] = dark[2][0::3], dark[2][1::3], dark[2][2::3], bytes([255]) * (48 * 48)
            frames = [
                dark,
                (48, 48, bytes(rgba_buf)),
                {"path": str(png_path)},
                mars_hydra_tree.encode_png_rgb(dark[2], 48, 48),
                {"width": 48, "height": 48, "rgb": dark[2]},
                dark,
                dark,
                dark,
            ]
            if np is not None:
                arr_f = np.frombuffer(dark[2], dtype=np.uint8).reshape(48, 48, 3).astype(np.float32) / 255.0
                frames[5] = arr_f
                frames[6] = np.full((48, 48), 20, dtype=np.uint8)
            variants = [{"id": f"v{i + 1}", "idx": i} for i in range(8)]
            res = mars_hydra_tree.run_hydra_tournament(
                variants,
                apply_fn=lambda _v: None,
                render_fn=lambda v: frames[v["idx"]],
                checkpoint_fn=lambda _n: None,
                restore_fn=lambda _n: None,
                tile_size=(64, 48),
                pick="BEST",
            )
            self.assertEqual(len(res["rankings"]), 8)
            self.assertEqual(res["winner"]["index"], 2)
            sw, sh, _ = mars_hydra_tree.decode_png_rgb(res["contact_sheet_png"])
            self.assertEqual([sw, sh], res["contact_sheet_size"])
            # 8 tiles -> 3 or 4 columns x 2-3 rows.
            self.assertGreater(sw, 64 * 2)
            self.assertGreater(sh, 48 * 2)


if __name__ == "__main__":
    unittest.main()
