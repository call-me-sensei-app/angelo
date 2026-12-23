# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Phase 0 pure-Python safe_math_ast, safe_math_noise, and tier0_surface."""

import suite_isolation  # noqa: F401

import ast
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import safe_math_ast, safe_math_noise, tier0_surface


class SafeMathAstTests(unittest.TestCase):
    def test_pure_modules_import_no_blender_or_numpy(self):
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        for mod in ("safe_math_ast", "safe_math_noise", "tier0_surface"):
            src = (addon / f"{mod}.py").read_text(encoding="utf-8")
            self.assertLessEqual(len(src.splitlines()), 400)
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Import):
                    names = {a.name.split(".")[0] for a in node.names}
                    self.assertFalse(names & {"bpy", "bmesh", "mathutils", "numpy"})
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"})

    def test_basic_math_trig_ternary_and_constants(self):
        expr = safe_math_ast.compile_expr("=sin(pi/2) + cos(0) + (3 if i > 2 else 1)", allowed_vars=("i",))
        self.assertAlmostEqual(expr.eval({"i": 5}), 5.0, places=6)
        self.assertAlmostEqual(expr.eval({"i": 1}), 3.0, places=6)

        e2 = safe_math_ast.compile_expr("=clamp(lerp(10, 20, t), 12, 18)", allowed_vars=("t",))
        self.assertAlmostEqual(e2.eval({"t": 0.0}), 12.0, places=6)
        self.assertAlmostEqual(e2.eval({"t": 0.5}), 15.0, places=6)
        self.assertAlmostEqual(e2.eval({"t": 1.0}), 18.0, places=6)

    def test_seeded_noise_determinism(self):
        e = safe_math_ast.compile_expr("=fbm(x*0.5, y*0.5, 4, 7) + ridged(x, y, 3, 9) + voronoi(x, y, 5)", allowed_vars=("x", "y"))
        v1 = e.eval({"x": 1.25, "y": -2.75})
        v2 = e.eval({"x": 1.25, "y": -2.75})
        self.assertEqual(v1, v2)
        self.assertTrue(math.isfinite(v1))
        self.assertNotEqual(safe_math_noise.fbm(1.2, 3.4, 4, 1), safe_math_noise.fbm(1.2, 3.4, 4, 2))

    def test_security_rejections(self):
        bad_cases = [
            "__import__('os').system('echo hi')",
            "(1).__class__.__base__",
            "[x for x in (1,2)]",
            "lambda x: x",
            "open('/etc/passwd')",
            "x[0]",
            "2 ** 100",
            "1 / 0",
            "unknown_var + 1",
            "sin(x, y=1)",
            "",
            "x" + " + 1" * 100,
        ]
        for bad in bad_cases:
            with self.subTest(expr=bad):
                with self.assertRaises(safe_math_ast.SafeMathError):
                    c = safe_math_ast.compile_expr(bad, allowed_vars=("x",))
                    c.eval({"x": 1.0})

    def test_overflow_allowed_vars_none_eval_bool_and_budget(self):
        c = safe_math_ast.compile_expr("=x + 1", allowed_vars=None)
        self.assertAlmostEqual(c.eval({"x": 2.0}), 3.0)
        self.assertAlmostEqual(safe_math_ast.resolve_number_or_expr("=x * 2", {"x": 3.0}), 6.0)
        for bad in ("=1e9 * 1e9 * 0", "=1e9 + 1e9", "=1e9 / 1e-6"):
            with self.assertRaises(safe_math_ast.SafeMathError):
                safe_math_ast.compile_expr(bad).eval()
        with self.assertRaises(safe_math_ast.SafeMathError):
            safe_math_ast.compile_expr("=x > 0", allowed_vars=("x",)).eval_bool({"x": float("nan")})
        limited = safe_math_ast.compile_expr("=x + 1", allowed_vars=("x",), max_evals=2)
        self.assertEqual(limited.eval({"x": 1.0}), 2.0)
        self.assertEqual(limited.eval({"x": 2.0}), 3.0)
        with self.assertRaises(safe_math_ast.SafeMathError):
            limited.eval({"x": 3.0})

    def test_tier0_surface_invariants(self):
        self.assertEqual(len(tier0_surface.SHARED_CORE_3D_TOOLS), 9)
        self.assertEqual(len(tier0_surface.MCP_COMPACT_TOOLS), 22)
        self.assertFalse(tier0_surface.BUILTIN_TIER0_SET & tier0_surface.DEMOTED_LEGACY_TOOLS)
        self.assertFalse(tier0_surface.MCP_COMPACT_SET & tier0_surface.DEMOTED_LEGACY_TOOLS)
        card = tier0_surface.compact_routing_card(include_mcp=False)
        self.assertIn("angelo_query", card)
        self.assertIn("angelo_measure", card)
        self.assertIn("angelo_scene_program", card)
        self.assertIn("angelo.run", card)


if __name__ == "__main__":
    unittest.main()
