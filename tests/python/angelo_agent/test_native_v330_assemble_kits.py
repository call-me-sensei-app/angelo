# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v3.3.0 `scene_assemble` and 13 `generate` procedural kits (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
import math
from pathlib import Path
import subprocess
import sys
import unittest

ADDON_PARENT = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (
    action_schema_types,
    generate_kit_arch_math as arch_math,
    generate_kit_mech_math as mech_math,
    generate_kit_nature_math as nat_math,
    generate_kit_spec as kit_spec,
    safe_math_ast,
    scene_assemble_spec as asm_spec,
)

WS2_FILES = (
    "scripts/addons_core/angelo_agent/scene_assemble_spec.py",
    "scripts/addons_core/angelo_agent/scene_assemble_ops.py",
    "scripts/addons_core/angelo_agent/generate_kit_spec.py",
    "scripts/addons_core/angelo_agent/generate_kit_arch_math.py",
    "scripts/addons_core/angelo_agent/generate_kit_mech_math.py",
    "scripts/addons_core/angelo_agent/generate_kit_nature_math.py",
    "scripts/addons_core/angelo_agent/generate_kit_gn.py",
    "scripts/addons_core/angelo_agent/generate_kit_ops.py",
    "tests/python/angelo_agent/test_native_v330_assemble_kits.py",
)

PURE_MODULES = (
    "scene_assemble_spec",
    "generate_kit_spec",
    "generate_kit_arch_math",
    "generate_kit_mech_math",
    "generate_kit_nature_math",
)


def _validate_gen(params):
    op = {"kind": "generate", "target": None, "parameters": params}
    canon = action_schema_types._validate(params, kit_spec.GENERATE_SCHEMA, "parameters")
    res = {"kind": "generate", "target": None, "parameters": canon}
    kit_spec.generate_kit_spec_rules()["generate"](res, op)
    return res


def _validate_asm(params):
    op = {"kind": "scene_assemble", "target": "scn:00000000000000000000000000000000:1", "parameters": params}
    canon = action_schema_types._validate(params, asm_spec.SCENE_ASSEMBLE_SCHEMA, "parameters")
    res = {"kind": "scene_assemble", "target": op["target"], "parameters": canon}
    asm_spec.scene_assemble_spec_rules()["scene_assemble"](res, op)
    return res


class WS2HygieneAndExportsTests(unittest.TestCase):
    def test_file_spdx_line_limits_and_explicit_imports(self):
        root = Path(__file__).resolve().parents[3]
        for rel in WS2_FILES:
            with self.subTest(file=rel):
                src = (root / rel).read_text(encoding="utf-8")
                lines = src.splitlines()
                self.assertLessEqual(len(lines), 450, f"{rel} has {len(lines)} lines (>450)")
                self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", src)
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", src)
                tree = ast.parse(src)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        self.assertFalse(any(a.name == "*" for a in node.names), f"Wildcard import in {rel}")

    def test_pure_modules_no_bpy_no_numpy_subprocess(self):
        addon = ADDON_PARENT / "angelo_agent"
        for mod in PURE_MODULES:
            src = (addon / f"{mod}.py").read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Import):
                    self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"})
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"})
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ADDON_PARENT)!r}); "
            "from angelo_agent import scene_assemble_spec, generate_kit_spec, "
            "generate_kit_arch_math, generate_kit_mech_math, generate_kit_nature_math; "
            "print('NO_NUMPY_OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_exact_registry_exports(self):
        for mod, pref, fn_pref in (
            (kit_spec, "GENERATE_KIT", "generate_kit"),
            (asm_spec, "SCENE_ASSEMBLE", "scene_assemble"),
        ):
            for suffix in ("SCHEMAS", "SCENE_KINDS", "CREATE_KINDS", "MUTATIONS", "NOTES", "GEOMETRY_KEEPS"):
                self.assertTrue(hasattr(mod, f"{pref}_{suffix}"), f"Missing {pref}_{suffix}")
            for fn in ("spec_rules", "references", "work_counts"):
                self.assertTrue(callable(getattr(mod, f"{fn_pref}_{fn}", None)), f"Missing {fn_pref}_{fn}")
        self.assertEqual(set(kit_spec.GENERATE_KIT_SCHEMAS), {"generate"})
        self.assertEqual(kit_spec.GENERATE_KIT_CREATE_KINDS, frozenset({"generate"}))
        self.assertEqual(set(asm_spec.SCENE_ASSEMBLE_SCHEMAS), {"scene_assemble"})
        self.assertEqual(asm_spec.SCENE_ASSEMBLE_SCENE_KINDS, frozenset({"scene_assemble"}))


class GenerateKitMathAndSchemaTests(unittest.TestCase):
    def _assert_valid_mesh(self, verts, faces, uvs, meta, *, require_watertight=True):
        self.assertGreater(len(verts), 3)
        self.assertGreater(len(faces), 1)
        self.assertEqual(len(uvs), len(faces))
        nv = len(verts)
        for v in verts:
            self.assertEqual(len(v), 3)
            self.assertTrue(all(math.isfinite(c) for c in v))
        for fi, f in enumerate(faces):
            self.assertGreaterEqual(len(f), 3)
            self.assertEqual(len(set(f)), len(f))
            self.assertTrue(all(0 <= idx < nv for idx in f))
            self.assertEqual(len(uvs[fi]), len(f))
        wt, bnd, nm, vol = arch_math.check_mesh_watertight(verts, faces)
        if require_watertight:
            self.assertTrue(wt, f"{meta['generator']} not watertight: bnd={bnd} nm={nm} vol={vol}")
            self.assertGreater(vol, 0.0, f"{meta['generator']} non-positive volume {vol}")

    def test_all_13_kits_and_styles_watertight(self):
        cases = [
            ("STAIRS", {"style": "STRAIGHT", "steps": 8, "stringer": True, "railing": True}),
            ("STAIRS", {"style": "SPIRAL", "steps": 10, "turns": 0.75, "railing": True}),
            ("STAIRS", {"style": "L_SHAPED", "steps": 10, "stringer": True, "railing": True}),
            ("ARCH", {"style": "SEMICIRCLE", "voussoirs": 9, "keystone": True}),
            ("ARCH", {"style": "POINTED", "voussoirs": 10, "keystone": False}),
            ("ARCH", {"style": "SEGMENTAL", "voussoirs": 7, "keystone": True}),
            ("ARCH", {"style": "TUDOR", "voussoirs": 11, "keystone": True}),
            ("WALL", {"length": 8.0, "height": 3.5, "openings": [
                {"x": 2.0, "z": 0.0, "width": 1.1, "height": 2.2},
                {"x": 5.5, "z": 1.0, "width": 1.4, "height": 1.5, "arch_height": 0.5},
            ], "crenellations": {"count": 5, "width": 0.6, "height": 0.5}}),
            ("WINDOW", {"width": 1.4, "height": 1.6, "mullions_x": 2, "mullions_y": 2, "sill": True}),
            ("DOOR", {"width": 1.0, "height": 2.2, "panels": 4, "handle_side": "LEFT"}),
            ("DOOR", {"width": 0.9, "height": 2.1, "panels": 2, "handle_side": "RIGHT"}),
            ("ROOF", {"style": "GABLE"}),
            ("ROOF", {"style": "HIP", "width": 6.0, "depth": 9.0}),
            ("ROOF", {"style": "HIP", "width": 9.0, "depth": 6.0}),
            ("ROOF", {"style": "SHED"}),
            ("ROOF", {"style": "CONE"}),
            ("ROOF", {"style": "PYRAMID"}),
            ("FENCE", {"length": 6.0, "post_spacing": 2.0, "rails": 2, "pickets_per_bay": 5}),
            ("FENCE", {"points": [[0, 0, 0], [3, 0, 0], [3, 3, 0.2]], "rails": 3, "pickets_per_bay": 4}),
            ("PIPE", {"points": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [1, 1, 1]], "radius": 0.1, "inner_radius": 0.0, "flanges": True}),
            ("PIPE", {"points": [[0, 0, 0], [2, 0, 0], [2, 1, 0]], "radius": 0.12, "inner_radius": 0.08, "flanges": True}),
            ("GEAR", {"teeth": 16, "module": 0.05, "bore_radius": 0.0, "spokes": 0}),
            ("GEAR", {"teeth": 20, "module": 0.05, "bore_radius": 0.12, "spokes": 0}),
            ("GEAR", {"teeth": 24, "module": 0.06, "bore_radius": 0.12, "spokes": 5}),
            ("CHAIN", {"links": 6, "segments": 8}),
            ("CHAIN", {"links": 8, "segments": 8, "path": [[0, 0, 0], [0.5, 0.2, 0.1], [1.0, 0.0, 0.3]]}),
            ("ROCK", {"radius": 1.0, "subdivisions": 2, "roughness": 0.4, "flatness": 0.25, "seed": 7}),
            ("TREE_SIMPLE", {"crown_style": "SPHERE", "branches": 4, "seed": 11}),
            ("TREE_SIMPLE", {"crown_style": "CONE", "branches": 0, "seed": 11}),
            ("TREE_SIMPLE", {"crown_style": "LAYERED", "branches": 2, "seed": 11}),
            ("TREE_SIMPLE", {"crown_style": "CANOPY", "branches": 5, "seed": 11}),
            ("SCATTER", {"bounds_min": [-3, -3, 0], "bounds_max": [3, 3, 0], "count": 16, "min_distance": 0.6, "seed": 99}),
        ]
        seen_gens = set()
        for gen, kp in cases:
            seen_gens.add(gen)
            with self.subTest(generator=gen, style=kp.get("style", kp.get("crown_style"))):
                canon = _validate_gen({"generator": gen, "params": kp})
                verts, faces, uvs, meta = kit_spec.dispatch_kit_math(gen, canon["parameters"]["params"], seed=canon["parameters"]["seed"])
                self._assert_valid_mesh(verts, faces, uvs, meta)
                w = kit_spec.generate_kit_work_counts("generate", canon["parameters"], (0, 0, 0))
                self.assertEqual(len(w), 3)
                self.assertTrue(all(x > 0 for x in w))
        self.assertEqual(seen_gens, set(kit_spec.GENERATOR_KINDS))

    def test_rock_and_scatter_determinism_and_invariants(self):
        v1, f1, _, _ = nat_math.build_rock({"radius": 1.0, "subdivisions": 2, "seed": 123})
        v2, f2, _, _ = nat_math.build_rock({"radius": 1.0, "subdivisions": 2, "seed": 123})
        v3, _, _, _ = nat_math.build_rock({"radius": 1.0, "subdivisions": 2, "seed": 124})
        self.assertEqual(v1, v2)
        self.assertEqual(f1, f2)
        self.assertNotEqual(v1, v3)

        _, _, _, m1 = nat_math.build_scatter({"bounds_min": [-4, -4, 0], "bounds_max": [4, 4, 0], "count": 20, "min_distance": 0.8, "scale_range": [0.5, 1.5], "seed": 5})
        _, _, _, m2 = nat_math.build_scatter({"bounds_min": [-4, -4, 0], "bounds_max": [4, 4, 0], "count": 20, "min_distance": 0.8, "scale_range": [0.5, 1.5], "seed": 5})
        self.assertEqual(m1["placements"], m2["placements"])
        pls = m1["placements"]
        self.assertGreater(len(pls), 5)
        for i in range(len(pls)):
            loc = pls[i]["location"]
            self.assertTrue(-4.0 <= loc[0] <= 4.0 and -4.0 <= loc[1] <= 4.0)
            self.assertTrue(0.5 <= pls[i]["scale"][0] <= 1.5)
            for j in range(i + 1, len(pls)):
                self.assertGreaterEqual(math.dist(loc, pls[j]["location"]), 0.8 - 1e-5)

    def test_generate_schema_refusals_and_references(self):
        _validate_gen({"generator": "STAIRS", "live_modifier": True})
        for bad in (
            {"generator": "ARCH", "live_modifier": True},
            {"generator": "PIPE", "params": {"radius": 0.1, "inner_radius": 0.1}},
            {"generator": "WINDOW", "params": {"width": 0.4, "frame_width": 0.25}},
            {"generator": "SCATTER", "params": {"bounds_min": [2, 0, 0], "bounds_max": [1, 0, 0]}},
            {"generator": "ROCK", "scale": [1.0, 0.0, 1.0]},
        ):
            with self.assertRaises(ValueError): _validate_gen(bad)
        op = _validate_gen({"generator": "SCATTER", "parent": "o1", "params": {"surface": "o2", "source": "$pebble"}})
        self.assertEqual(kit_spec.generate_kit_references(op), ["o1", "o2", "$pebble"])


class SceneAssembleExpandAndReconcileTests(unittest.TestCase):
    def test_defs_repeat_expr_children_and_place_resolution(self):
        params = {
            "assembly_id": "cafe_table_01",
            "defs": {"leg": {"primitive": "CYLINDER", "params": {"radius": 0.04, "depth": 0.72}, "material": "Oak"}},
            "parts": [
                {"key": "leg_{ix}_{iy}", "use": "leg", "place": {"ground": True},
                 "repeat": {"grid": [2, 2], "let": {"sx": "=(ix - 0.5) * 1.0", "sy": "=(iy - 0.5) * 0.6"}, "location": ["=sx", "=sy", 0.0]}},
                {"key": "top", "primitive": "CUBE", "params": {"size": 1.0}, "scale": [1.2, 0.8, 0.06],
                 "place": {"on": "leg_0_0", "face": "TOP", "align": ["KEEP", "KEEP", "CENTER"]},
                 "children": [{"key": "lamp", "generator": "ROCK", "params": {"radius": 0.1, "subdivisions": 1},
                               "place": {"on": "top", "face": "TOP", "align": "CENTER"}}]},
            ],
        }
        canon = _validate_asm(params)
        ordered, bounds = asm_spec.expand_assembly_parts("cafe_table_01", canon["parameters"]["defs"], canon["parameters"]["parts"])
        keys = [p["key"] for p in ordered]
        self.assertEqual(len(ordered), 6)
        self.assertLess(keys.index("leg_0_0"), keys.index("top"))
        self.assertLess(keys.index("top"), keys.index("top/lamp"))
        self.assertAlmostEqual(bounds["leg_0_0"][0][2], 0.0, places=5)
        self.assertAlmostEqual(bounds["leg_0_0"][1][2], 0.72, places=5)
        self.assertAlmostEqual(bounds["top"][0][2], 0.72, places=5)
        self.assertAlmostEqual(bounds["top"][1][2], 0.78, places=5)
        self.assertAlmostEqual(bounds["top/lamp"][0][2], 0.78, places=4)

    def test_place_dependency_cycle_and_security_and_limits(self):
        # Cycle A -> B -> A must name the cycle!
        with self.assertRaises(ValueError) as ctx:
            asm_spec.expand_assembly_parts("cyc", {}, [
                {"key": "a", "primitive": "CUBE", "place": {"on": "b"}},
                {"key": "b", "primitive": "CUBE", "place": {"on": "a"}},
            ])
        self.assertIn("PLACE_CYCLE", str(ctx.exception))
        self.assertIn("a -> b -> a", str(ctx.exception))

        # Exceeding MAX_ASSEMBLY_PARTS (512) fails closed
        with self.assertRaises(ValueError):
            asm_spec.expand_assembly_parts("big", {}, [
                {"key": "p_{i}", "primitive": "CUBE", "repeat": {"count": 300}},
                {"key": "q_{i}", "primitive": "CUBE", "repeat": {"count": 300}},
            ])

        # Unsafe math expression rejected by safe_math_ast
        with self.assertRaises(safe_math_ast.SafeMathError):
            asm_spec.expand_assembly_parts("bad", {}, [
                {"key": "x_{i}", "primitive": "CUBE", "repeat": {"count": 2, "location": ["=__import__('os')", 0, 0]}},
            ])

    def test_reconcile_ownership_conflicts_duplicates_prune_and_unrelated(self):
        ordered, _ = asm_spec.expand_assembly_parts("desk", {}, [
            {"key": "base", "name": "DeskBase", "primitive": "CUBE"},
            {"key": "top", "name": "DeskTop", "primitive": "CUBE", "place": {"on": "base"}},
        ])
        fp_base, fp_top = "fp_base_v1", "fp_top_v1"

        # 1. Fresh scene -> CREATE root + both parts
        p1 = asm_spec.reconcile_assembly_plan("desk", ordered, [])
        self.assertTrue(p1["ok"])
        self.assertEqual(p1["root_action"], "CREATE")
        self.assertEqual([p["key"] for p in p1["create"]], ["base", "top"])
        self.assertEqual(p1["manifest"], asm_spec.assembly_manifest_hash(["base", "top"]))

        # 2. Unchanged owned scene -> REUSE
        existing = [
            {"handle": "o1", "name": "Assembly_desk", "is_root": True, "assembly_root": "desk", "assembly_key": None},
            {"handle": "o2", "name": "DeskBase", "is_root": False, "assembly_root": "desk", "assembly_key": "desk/base",
             "stored_fingerprint": fp_base, "current_fingerprint": fp_base, "stored_spec_hash": ordered[0]["spec_hash"]},
            {"handle": "o3", "name": "DeskTop", "is_root": False, "assembly_root": "desk", "assembly_key": "desk/top",
             "stored_fingerprint": fp_top, "current_fingerprint": fp_top, "stored_spec_hash": ordered[1]["spec_hash"]},
        ]
        p2 = asm_spec.reconcile_assembly_plan("desk", ordered, existing)
        self.assertTrue(p2["ok"])
        self.assertEqual(p2["root_action"], "REUSE")
        self.assertEqual(len(p2["reuse"]), 2)
        self.assertEqual(p2["update"], [])

        # 3. mode='CREATE' refuses existing assembly
        p_create = asm_spec.reconcile_assembly_plan("desk", ordered, existing, mode="CREATE")
        self.assertFalse(p_create["ok"])
        self.assertEqual(p_create["error_code"], "ASSEMBLY_EXISTS")

        # 4. Spec changed on unmodified member -> UPDATE cleanly
        existing_spec_old = [dict(existing[0]), dict(existing[1], stored_spec_hash="old_hash"), dict(existing[2])]
        p_upd = asm_spec.reconcile_assembly_plan("desk", ordered, existing_spec_old)
        self.assertTrue(p_upd["ok"])
        self.assertEqual([u["part"]["key"] for u in p_upd["update"]], ["base"])
        self.assertEqual([r["part"]["key"] for r in p_upd["reuse"]], ["top"])

        # 5. Human-modified member -> CONFLICT and refuse unless force_overwrite_modified=True
        existing_mod = [dict(existing[0]), dict(existing[1], current_fingerprint="human_edited_fp"), dict(existing[2])]
        p_conf = asm_spec.reconcile_assembly_plan("desk", ordered, existing_mod)
        self.assertFalse(p_conf["ok"])
        self.assertEqual(p_conf["error_code"], "CONFLICT")
        self.assertEqual(p_conf["conflicts"][0]["key"], "base")

        p_force = asm_spec.reconcile_assembly_plan("desk", ordered, existing_mod, force_overwrite_modified=True)
        self.assertTrue(p_force["ok"])
        self.assertEqual([u["part"]["key"] for u in p_force["update"]], ["base"])

        # 6. Duplicate _angelo_assembly_key -> refuse AMBIGUOUS_OWNERSHIP
        dup_existing = list(existing) + [dict(existing[1], handle="o99", name="DeskBase.001")]
        p_dup = asm_spec.reconcile_assembly_plan("desk", ordered, dup_existing)
        self.assertFalse(p_dup["ok"])
        self.assertEqual(p_dup["error_code"], "AMBIGUOUS_OWNERSHIP")

        # 7. Unrelated object with colliding name -> NEVER adopted, NEVER pruned; refused in strict_names
        unrelated = [{"handle": "o50", "name": "DeskBase", "is_root": False, "assembly_root": None, "assembly_key": None}]
        p_unrel = asm_spec.reconcile_assembly_plan("desk", ordered, unrelated, prune=True, strict_names=False)
        self.assertTrue(p_unrel["ok"])
        self.assertEqual(len(p_unrel["create"]), 2)
        self.assertEqual(p_unrel["prune"], [])
        self.assertEqual(len(p_unrel["name_collisions"]), 1)

        p_strict = asm_spec.reconcile_assembly_plan("desk", ordered, unrelated, strict_names=True)
        self.assertFalse(p_strict["ok"])
        self.assertEqual(p_strict["error_code"], "NAME_COLLISION")

        # 8. Prune deletes ONLY proven owned unmodified surplus members; refuses modified surplus
        surplus_clean = {"handle": "o4", "name": "OldShelf", "is_root": False, "assembly_root": "desk",
                         "assembly_key": "desk/old_shelf", "stored_fingerprint": "fp_s", "current_fingerprint": "fp_s"}
        p_prune = asm_spec.reconcile_assembly_plan("desk", ordered, existing + [surplus_clean] + unrelated, prune=True)
        self.assertTrue(p_prune["ok"])
        self.assertEqual([x["handle"] for x in p_prune["prune"]], ["o4"])

        surplus_dirty = dict(surplus_clean, current_fingerprint="human_edited_shelf")
        p_prune_dirty = asm_spec.reconcile_assembly_plan("desk", ordered, existing + [surplus_dirty], prune=True)
        self.assertFalse(p_prune_dirty["ok"])
        self.assertEqual(p_prune_dirty["error_code"], "CONFLICT")

    def test_scene_assemble_references_and_work_counts(self):
        op = _validate_asm({
            "assembly_id": "kit_room",
            "defs": {"wdef": {"generator": "WALL", "children": [{"key": "trim", "primitive": "CUBE", "place": {"on": "o12"}}]}},
            "parts": [
                {"key": "wall", "use": "wdef"},
                {"key": "r_{i}", "primitive": "CUBE", "repeat": {"count": 2}, "place": {"against": "$ext_{i}"}},
            ],
        })
        self.assertEqual(asm_spec.scene_assemble_references(op), ["o12", "$ext_0", "$ext_1"])
        w = asm_spec.scene_assemble_work_counts("scene_assemble", op["parameters"], (10, 20, 10))
        self.assertEqual(w, (10 + 48 + 24, 20 + 96 + 36, 10 + 40 + 18))
        rock_op = _validate_asm({"assembly_id": "boulder", "parts": [{"key": "r", "generator": "ROCK", "params": {"subdivisions": 3}}]})
        rw = asm_spec.scene_assemble_work_counts("scene_assemble", rock_op["parameters"], (0, 0, 0))
        self.assertGreater(rw[0], 600)

    def test_fable_kit_math_and_seed_and_live_gn_regressions(self):
        # FABLE-04: POINTED arch intrados spans [-hw, +hw] with equilateral apex
        p0, pmid, p1 = (arch_math._arch_intrados_point("POINTED", 2.0, 1.5, t) for t in (0.0, 0.5, 1.0))
        self.assertAlmostEqual(p0[0], -1.0, places=5); self.assertAlmostEqual(p1[0], 1.0, places=5)
        self.assertAlmostEqual(pmid[0], 0.0, places=5); self.assertAlmostEqual(pmid[1], 1.5 + math.sqrt(3.0), places=5)
        # FABLE-07: WALL arch spandrel emitted once (zero coincident duplicate solids)
        wv, wf, _, _ = arch_math.build_wall({"length": 8.0, "height": 4.0, "openings": [
            {"x": 2.0, "z": 0.0, "width": 1.6, "height": 2.6, "arch_height": 0.8},
            {"x": 5.5, "z": 2.2, "width": 1.0, "height": 1.0},
        ]})
        osigs = [tuple(pts[m:] + pts[:m]) for f in wf for pts in ([(round(wv[i][0], 4), round(wv[i][1], 4), round(wv[i][2], 4)) for i in f],)
                 for m in (min(range(len(pts)), key=lambda k: pts[k]),)]
        self.assertEqual(len(osigs), len(set(osigs)))
        # FABLE-05: CHAIN pitch avoids interpenetration & straight sides are parallel
        cv, _, _, cm = mech_math.build_chain({"links": 4, "link_length": 0.12, "link_width": 0.06, "wire_radius": 0.012, "segments": 10})
        self.assertAlmostEqual(cm["pitch"], 0.12 - 4.1 * 0.012, places=6)
        self.assertLess(cm["pitch"] - 0.06 + 0.024, 0.06 - 0.024)
        self.assertEqual(len(cv), 4 * 12 * 10)  # arc_steps+1 = 6 per half -> 12 rings/link when half_s > 0
        # FABLE-08: PIPE 90-deg elbow applies sqrt(2) in-plane bend miter (no pinching)
        pv, _, _, _ = mech_math.build_pipe({"points": [[0, 0, 0], [1, 0, 0], [1, 1, 0]], "radius": 0.1, "segments": 16, "flanges": False})
        self.assertAlmostEqual(max(math.hypot(v[0] - 1.0, v[1]) for v in pv[16:32]), 0.1 * math.sqrt(2.0), places=3)
        # FABLE-13: top-level seed affects ROCK / TREE_SIMPLE / SCATTER when params.seed omitted
        for gen in ("ROCK", "TREE_SIMPLE", "SCATTER"):
            c1, c2 = _validate_gen({"generator": gen, "seed": 101}), _validate_gen({"generator": gen, "seed": 202})
            v1, _, _, m1 = kit_spec.dispatch_kit_math(gen, c1["parameters"]["params"], seed=c1["parameters"]["seed"])
            v2, _, _, m2 = kit_spec.dispatch_kit_math(gen, c2["parameters"]["params"], seed=c2["parameters"]["seed"])
            self.assertEqual((m1["seed"], m2["seed"]), (101, 202)); self.assertNotEqual(v1, v2)
        # FABLE-14: live_modifier=True refuses unsupported params
        for gen, kp in (
            ("STAIRS", {"style": "SPIRAL"}), ("STAIRS", {"railing": True}), ("STAIRS", {"stringer": True}),
            ("FENCE", {"points": [[0, 0, 0], [3, 0, 0]]}), ("FENCE", {"pickets_per_bay": 4}),
            ("PIPE", {"inner_radius": 0.05}), ("PIPE", {"flanges": True}),
            ("GEAR", {"bore_radius": 0.1}), ("GEAR", {"pressure_angle_deg": 25.0}), ("GEAR", {"spokes": 4}),
            ("SCATTER", {"align_normal": True}), ("SCATTER", {"yaw_random": False}),
        ):
            with self.assertRaisesRegex(ValueError, "live_modifier=False"):
                _validate_gen({"generator": gen, "live_modifier": True, "params": kp})

    def test_fable_scene_assemble_world_place_validation_and_unknown_target(self):
        ordered, bounds = asm_spec.expand_assembly_parts(
            "wf", {}, [{"key": "base", "primitive": "CUBE", "params": {"size": 2.0}, "location": [1.0, 0.0, 1.0],
                        "children": [{"key": "cap", "primitive": "CUBE", "params": {"size": 1.0}, "place": {"on": "base", "face": "TOP"}},
                                     {"key": "foot", "primitive": "CUBE", "params": {"size": 1.0}, "place": {"ground": True}}]}],
            root_location=(10.0, 0.0, 5.0),
        )
        by_k = {p["key"]: p for p in ordered}
        self.assertAlmostEqual(bounds["base/cap"][0][2], 7.0, places=5)
        self.assertAlmostEqual(by_k["base/cap"]["location"][2], 1.5, places=5)
        self.assertAlmostEqual(bounds["base/foot"][0][2], 0.0, places=5)
        self.assertAlmostEqual(by_k["base/foot"]["location"][2], -5.5, places=5)
        with self.assertRaises(ValueError):
            _validate_asm({"assembly_id": "badg", "parts": [{"key": "p", "generator": "PIPE", "params": {"radius": 0.1, "inner_radius": 0.2}}]})
        with self.assertRaises(ValueError):
            _validate_asm({"assembly_id": "badp", "parts": [{"key": "p", "primitive": "CUBE", "params": {"size": -1.0}}]})
        clamped, _ = asm_spec.expand_assembly_parts("cl", {}, [
            {"key": "s", "primitive": "ICO_SPHERE", "params": {"subdivisions": 99}},
            {"key": "c", "primitive": "CYLINDER", "params": {"segments": 1}},
        ])
        self.assertEqual((clamped[0]["params"]["subdivisions"], clamped[1]["params"]["segments"]), (6, 3))
        with self.assertRaisesRegex(ValueError, "UNKNOWN_PLACE_TARGET"):
            asm_spec.expand_assembly_parts("miss", {}, [{"key": "a", "primitive": "CUBE", "place": {"on": "o99"}}], external_bounds={})

    def test_repeat_values_against_mesh_data_and_fingerprint_sensitivity(self):
        ordered, bounds = asm_spec.expand_assembly_parts("shelf", {}, [
            {"key": "post_{i}", "primitive": "CUBE", "params": {"size": 1.0}, "scale": [0.1, 0.1, 1.0],
             "repeat": {"values": [-1.0, 1.0], "var": "x", "location": ["=x", 0.0, 0.5]}},
            {"key": "side", "mesh_data": {"verts": [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], "faces": [(0, 1, 2, 3)]},
             "place": {"against": "post_1", "face": "RIGHT", "offset": [0.05, 0.0, 0.0]}},
        ])
        self.assertEqual(len(ordered), 3)
        self.assertAlmostEqual(bounds["side"][0][0], bounds["post_1"][1][0] + 0.05, places=5)

        fp1 = asm_spec.compute_state_fingerprint([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], [0, 0, 0], [0, 0, 0], [1, 1, 1], ["MatA"], ["BEVEL:B"])
        fp2 = asm_spec.compute_state_fingerprint([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], [0, 0, 0], [0, 0, 0], [1, 1, 1], ["MatA"], ["BEVEL:B"])
        fp_vert = asm_spec.compute_state_fingerprint([(0, 0, 0), (1.1, 0, 0), (0, 1, 0)], [(0, 1, 2)], [0, 0, 0], [0, 0, 0], [1, 1, 1], ["MatA"], ["BEVEL:B"])
        fp_loc = asm_spec.compute_state_fingerprint([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], [0.5, 0, 0], [0, 0, 0], [1, 1, 1], ["MatA"], ["BEVEL:B"])
        fp_mat = asm_spec.compute_state_fingerprint([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], [0, 0, 0], [0, 0, 0], [1, 1, 1], ["MatB"], ["BEVEL:B"])
        self.assertEqual(fp1, fp2)
        self.assertEqual(len({fp1, fp_vert, fp_loc, fp_mat}), 4)


if __name__ == "__main__":
    unittest.main()
