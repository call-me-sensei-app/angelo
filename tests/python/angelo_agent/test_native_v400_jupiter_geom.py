# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host unit tests for JUPITER-04/05/06/07 Geometry, JIT, Retopo & Diff-XPBD (NO_NUMPY_OK).

Tests flag gating, sandbox security, Nanite Cluster-DAG LOD & crack-free audits,
AST-to-fused-SSA JIT compilation & analytic surface accuracy, 4-RoSy quad retopology &
ABF++ UV flattening, and exact reverse-mode adjoint Differentiable XPBD optimization.
"""

import ast
import ctypes
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = _REPO_ROOT / "scripts" / "addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))

from angelo_agent import jupiter_diff_xpbd as xpbd
from angelo_agent import jupiter_geom_jit as jit
from angelo_agent import jupiter_nanite_dag as nanite
from angelo_agent import jupiter_quad_retopo as retopo
from angelo_agent import jupiter_silicon_bridge as jbridge


def _make_uv_sphere(stacks=16, slices=24, radius=1.0):
    verts = [[0.0, 0.0, radius]]
    for i in range(1, stacks):
        phi = math.pi * i / stacks
        sp, cp = math.sin(phi), math.cos(phi)
        for j in range(slices):
            th = math.tau * j / slices
            verts.append([radius * sp * math.cos(th), radius * sp * math.sin(th), radius * cp])
    south = len(verts)
    verts.append([0.0, 0.0, -radius])
    tris = [[0, 1 + j, 1 + ((j + 1) % slices)] for j in range(slices)]
    for i in range(stacks - 2):
        r0, r1 = 1 + i * slices, 1 + (i + 1) * slices
        for j in range(slices):
            jn = (j + 1) % slices
            tris.append([r0 + j, r1 + j, r1 + jn])
            tris.append([r0 + j, r1 + jn, r0 + jn])
    last = 1 + (stacks - 2) * slices
    tris.extend([[south, last + ((j + 1) % slices), last + j] for j in range(slices)])
    return verts, tris


def _make_torus(nu=24, nv=20, major_r=1.5, minor_r=0.5):
    verts = []
    for iv in range(nv):
        v = math.tau * iv / nv
        r = major_r + minor_r * math.cos(v)
        for iu in range(nu):
            u = math.tau * iu / nu
            verts.append([r * math.cos(u), r * math.sin(u), minor_r * math.sin(v)])
    tris = []
    for iv in range(nv):
        ivn = (iv + 1) % nv
        for iu in range(nu):
            iun = (iu + 1) % nu
            a, b, c, d = iv * nu + iu, iv * nu + iun, ivn * nu + iun, ivn * nu + iu
            tris.append([a, b, c])
            tris.append([a, c, d])
    return verts, tris


def _make_wave_grid(n=8):
    verts = []
    for iy in range(n):
        for ix in range(n):
            x, y = -1.0 + 2.0 * ix / (n - 1), -1.0 + 2.0 * iy / (n - 1)
            verts.append([x, y, 0.2 * math.sin(2.0 * x) * math.cos(2.0 * y)])
    tris, quads = [], []
    for iy in range(n - 1):
        for ix in range(n - 1):
            a = iy * n + ix
            b, c, d = a + 1, a + n + 1, a + n
            tris.append([a, b, c])
            tris.append([a, c, d])
            quads.append([a, b, c, d])
    return verts, tris, quads


def _make_icosahedron():
    phi = 0.5 * (1.0 + math.sqrt(5.0))
    raw = [
        [-1, phi, 0], [1, phi, 0], [-1, -phi, 0], [1, -phi, 0],
        [0, -1, phi], [0, 1, phi], [0, -1, -phi], [0, 1, -phi],
        [phi, 0, -1], [phi, 0, 1], [-phi, 0, -1], [-phi, 0, 1],
    ]
    verts = [[c / math.sqrt(sum(x * x for x in v)) for c in v] for v in raw]
    tris = [
        [0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11],
        [1, 5, 9], [5, 11, 4], [11, 10, 2], [10, 7, 6], [7, 1, 8],
        [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8], [3, 8, 9],
        [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1],
    ]
    return verts, tris


def _make_cube():
    verts = [
        [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
        [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
    ]
    quads = [
        [0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4],
        [2, 3, 7, 6], [1, 2, 6, 5], [3, 0, 4, 7],
    ]
    tris = [t for q in quads for t in ([q[0], q[1], q[2]], [q[0], q[2], q[3]])]
    return verts, tris


class TestJupiterGeomContractsAndFlags(unittest.TestCase):
    """Cross-cutting module contracts, flag gating, telemetry, NO_NUMPY_OK, and ctypes marshaling."""

    def test_module_line_limits_docstrings_and_no_top_level_bpy(self):
        pkg = _ADDONS_CORE / "angelo_agent"
        names = (
            "jupiter_nanite_dag.py",
            "jupiter_geom_jit.py",
            "jupiter_quad_retopo.py",
            "jupiter_diff_xpbd.py",
        )
        for name in names:
            path = pkg / name
            src = path.read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLess(len(lines), 460, f"{name} has {len(lines)} lines (must be < 460)")
            tree = ast.parse(src, filename=str(path))
            doc = ast.get_docstring(tree) or ""
            self.assertIn("NO_NUMPY_OK", doc, f"{name} docstring missing NO_NUMPY_OK")
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name.split(".")[0], "bpy", f"Top-level bpy import in {name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    self.assertNotEqual(mod, "bpy", f"Top-level from bpy import in {name}")

    def test_nanite_flag_disabled_raises(self):
        v, t = _make_cube()
        with self.assertRaises(nanite.NaniteDagDisabledError):
            nanite.build_nanite_dag(v, t, environ={"ANGELO_JUPITER_NANITE_DAG": "0"})
        with nanite.build_nanite_dag(v, t) as dag:
            with self.assertRaises(nanite.NaniteDagDisabledError):
                dag.select_view_cut((0, -5, 0), (0, 0, 0), environ={"ANGELO_JUPITER_NANITE_DAG": "0"})

    def test_geom_jit_flag_disabled_raises(self):
        with self.assertRaises(jit.GeomJitDisabledError):
            jit.compile_geom_kernel("u", "v", "0", environ={"ANGELO_JUPITER_GEOM_JIT": "0"})
        with self.assertRaises(jit.GeomJitDisabledError):
            jit.jit_parametric_surface("u", "v", "0", nu=4, nv=4, environ={"ANGELO_JUPITER_GEOM_JIT": "0"})

    def test_quad_retopo_flag_disabled_raises(self):
        v, t, q = _make_wave_grid(4)
        with self.assertRaises(retopo.QuadRetopoDisabledError):
            retopo.retopologize_to_quads(v, t, environ={"ANGELO_JUPITER_QUAD_RETOPO": "0"})
        with self.assertRaises(retopo.QuadRetopoDisabledError):
            retopo.unwrap_uv_abfpp(v, q, environ={"ANGELO_JUPITER_QUAD_RETOPO": "0"})
        with self.assertRaises(retopo.QuadRetopoDisabledError):
            retopo.retopo_and_unwrap(v, t, environ={"ANGELO_JUPITER_QUAD_RETOPO": "0"})

    def test_diff_xpbd_flag_disabled_raises(self):
        g = xpbd.build_cloth_grid(nx=3, ny=3)
        with self.assertRaises(xpbd.DiffXpbdDisabledError):
            xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], environ={"ANGELO_JUPITER_DIFF_XPBD": "0"})
        with self.assertRaises(xpbd.DiffXpbdDisabledError):
            xpbd.optimize_cloth_drape(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], g["verts"], environ={"ANGELO_JUPITER_DIFF_XPBD": "0"})
        with self.assertRaises(xpbd.DiffXpbdDisabledError):
            xpbd.stabilize_truss_structure(g["verts"], g["edges"], [0], environ={"ANGELO_JUPITER_DIFF_XPBD": "0"})

    def test_all_modules_emit_waterfall_telemetry(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = os.path.join(td, "jupiter_trace.jsonl")
            env = {"ANGELO_TRACE_LOG": log_path, "ANGELO_TRACE_TELEMETRY": "1"}
            v, t, _ = _make_wave_grid(5)
            with nanite.build_nanite_dag(v, t, max_cluster_tris=16, environ=env) as dag:
                dag.select_view_cut((0, -5, 2), (0, 0, 0), environ=env)
            jit.jit_parametric_surface("u", "v", "0.1*sin(u)", nu=4, nv=4, environ=env)
            retopo.retopo_and_unwrap(v, t, environ=env)
            g = xpbd.build_cloth_grid(nx=3, ny=3)
            xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], substeps=2, solver_iters=2, environ=env)
            rows = [json.loads(line) for line in Path(log_path).read_text(encoding="utf-8").splitlines() if line.strip()]
            stages = {r["stage"] for r in rows}
            for expected in ("jupiter_nanite_build", "jupiter_nanite_cut", "jupiter_geom_jit_surface", "jupiter_quad_retopo", "jupiter_uv_abfpp", "jupiter_diff_xpbd"):
                self.assertIn(expected, stages)

    def test_no_numpy_clean_subprocess_import(self):
        code = (
            "import sys\n"
            "class _Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name.split('.')[0] in ('numpy', 'bpy'):\n"
            "            raise ImportError('blocked ' + name)\n"
            "sys.meta_path.insert(0, _Block())\n"
            "from angelo_agent import jupiter_nanite_dag, jupiter_geom_jit, jupiter_quad_retopo, jupiter_diff_xpbd\n"
            "res = jupiter_geom_jit.jit_parametric_surface('u', 'v', 'sin(u)+cos(v)', nu=4, nv=4)\n"
            "assert len(res['verts']) == 16 and len(res['faces']) == 9\n"
            "print('NO_NUMPY_OK')\n"
        )
        env = dict(os.environ, PYTHONPATH=str(_ADDONS_CORE))
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(proc.returncode, 0, f"Subprocess failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_native_ctypes_dispatch_mocked(self):
        """Exercise native ctypes marshaling & release paths for JUPITER-04/05/06/07."""
        released = {"nanite": 0, "jit": 0}

        class _FakeLib:
            def angelo_jupiter_nanite_build_dag(self, vf, nv, ti, nt, mct, st_p):
                st = st_p._obj
                st.num_levels, st.num_clusters, st.num_groups = 3, 7, 2
                st.total_leaf_tris, st.total_dag_tris, st.max_error = nt, nt + 4, 0.05
                return 42

            def angelo_jupiter_nanite_select_cut(self, h, cp, cf, cr, cu, tx, ty, vh, th, mv, mt, ov, ot, onv, ont, oac, b):
                for i, p in enumerate(((0, 0, 0), (1, 0, 0), (0, 1, 0))):
                    ov[i * 3], ov[i * 3 + 1], ov[i * 3 + 2] = p
                ot[0], ot[1], ot[2] = 0, 1, 2
                onv._obj.value, ont._obj.value, oac._obj.value = 3, 1, 1
                return 1  # METAL

            def angelo_jupiter_nanite_destroy(self, h):
                released["nanite"] = h
                return 0

            def angelo_jupiter_jit_compile(self, arr, n, rx, ry, rz, b, ob, oh):
                ob._obj.value, oh._obj.value = 1, 1
                return 99

            def angelo_jupiter_jit_eval(self, h, inp, nu, nv, u0, u1, v0, v1, out):
                for i in range(nu * nv):
                    out[i * 3], out[i * 3 + 1], out[i * 3 + 2] = float(i), 1.0, 2.0
                return 1

            def angelo_jupiter_jit_release(self, h):
                released["jit"] = h
                return 0

            def angelo_jupiter_retopo_field_quad(self, vf, nv, ti, nt, tl, cd, si, mv, mq, ov, oq, onv, onq, omq, b):
                for i, p in enumerate(((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))):
                    ov[i * 3], ov[i * 3 + 1], ov[i * 3 + 2] = p
                oq[0], oq[1], oq[2], oq[3] = 0, 1, 2, 3
                onv._obj.value, onq._obj.value, omq._obj.value = 4, 1, 0.99
                return 2  # CUDA

            def angelo_jupiter_uv_abfpp(self, vf, nv, ti, nt, mi, out_uv, oerr, odist):
                for i in range(nv):
                    out_uv[i * 2], out_uv[i * 2 + 1] = 0.25 * (i % 4), 0.25 * (i // 4)
                oerr._obj.value, odist._obj.value = 0.5, 0.02
                return 0

            def angelo_jupiter_diff_xpbd_step_adjoint(self, pos, im, nv, ed, rl, ne, comp, gz, fz, damp, dt, ss, si, tp, tm, op, ol, ogc, ogp, ogr, b):
                for i in range(nv * 3):
                    op[i] = pos[i]
                    ogp[i] = 0.01
                for e in range(ne):
                    ogr[e] = 0.02
                ol._obj.value, ogc._obj.value = 0.123, -0.456
                return 3  # CPU

        fake = _FakeLib()
        with mock.patch.object(jbridge, "get_lib", return_value=fake), mock.patch.object(
            jbridge, "jupiter_capabilities", return_value={"backend_name": "METAL"}
        ):
            v, t = _make_cube()
            with nanite.build_nanite_dag(v, t) as dag:
                self.assertEqual(dag.stats["num_levels"], 3)
                cut = dag.select_view_cut((0, -5, 0), (0, 0, 0))
                self.assertEqual(cut["backend"], "METAL")
                self.assertEqual(cut["num_tris"], 1)
            self.assertEqual(released["nanite"], 42)

            surf = jit.jit_parametric_surface("u", "v", "0", nu=2, nv=2)
            self.assertEqual(surf["backend"], "METAL")
            self.assertTrue(surf["cache_hit"])
            self.assertEqual(released["jit"], 99)

            rq = retopo.retopologize_to_quads(v, t)
            self.assertEqual(rq["backend"], "CUDA")
            self.assertEqual(rq["num_quads"], 1)
            self.assertTrue(rq["all_quads_valid"])

            uv = retopo.unwrap_uv_abfpp(rq["verts"], rq["quads"])
            self.assertAlmostEqual(uv["mean_angle_err_deg"], 0.5, places=4)

            g = xpbd.build_cloth_grid(nx=2, ny=2)
            ev = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], target_pos=g["verts"])
            self.assertEqual(ev["backend"], "CPU")
            self.assertAlmostEqual(ev["loss"], 0.123, places=4)
            self.assertAlmostEqual(ev["grad_compliance"], -0.456, places=4)


class TestJupiter04NaniteDag(unittest.TestCase):
    """JUPITER-04 Nanite Cluster-DAG build, LOD cut selection, and crack-free verification."""

    def test_build_uv_sphere_multilevel_dag(self):
        verts, tris = _make_uv_sphere(stacks=16, slices=24)
        with nanite.build_nanite_dag(verts, tris, max_cluster_tris=64) as dag:
            st = dag.stats
            self.assertGreaterEqual(st["num_levels"], 3)
            self.assertGreater(st["num_clusters"], st["num_groups"])
            self.assertGreaterEqual(st["num_groups"], 1)
            self.assertEqual(st["total_leaf_tris"], len(tris))
            self.assertGreaterEqual(st["total_dag_tris"], st["total_leaf_tris"])
            self.assertGreater(st["max_error"], 0.0)

    def test_build_torus_near_vs_far_lod_reduction(self):
        verts, tris = _make_torus(nu=24, nv=20)
        with nanite.build_nanite_dag(verts, tris, max_cluster_tris=64) as dag:
            near = dag.select_view_cut((0.0, -3.5, 0.5), (0.0, 0.0, 0.0), pixel_error_threshold=1.0)
            mid = dag.select_view_cut((0.0, -40.0, 2.0), (0.0, 0.0, 0.0), pixel_error_threshold=1.0)
            far = dag.select_view_cut((0.0, -400.0, 10.0), (0.0, 0.0, 0.0), pixel_error_threshold=1.0)
            self.assertGreaterEqual(near["reduction_ratio"], 0.9)
            self.assertLessEqual(mid["num_tris"], near["num_tris"])
            self.assertLess(far["num_tris"], near["num_tris"] * 0.35)
            self.assertLess(far["reduction_ratio"], 0.35)
            self.assertGreater(far["num_tris"], 0)
            self.assertGreater(far["active_clusters"], 0)

    def test_crack_free_cut_audit_all_distances(self):
        for mesh_fn in (_make_uv_sphere, _make_torus):
            verts, tris = mesh_fn()
            with nanite.build_nanite_dag(verts, tris, max_cluster_tris=64) as dag:
                for dist in (3.0, 35.0, 350.0):
                    cut = dag.select_view_cut((0.0, -dist, 0.4), (0.0, 0.0, 0.0), pixel_error_threshold=1.0)
                    audit = nanite.verify_crack_free_cut(cut["verts"], cut["tris"])
                    self.assertTrue(audit["ok"], f"Crack audit failed at dist={dist}: {audit}")
                    self.assertEqual(audit["invalid_index_count"], 0)
                    self.assertEqual(audit["degenerate_tri_count"], 0)
                    self.assertEqual(audit["non_manifold_edge_count"], 0)
                    self.assertEqual(audit["t_junction_count"], 0)
                    self.assertEqual(audit["boundary_edge_count"], 0)

    def test_verify_crack_free_cut_detects_defects(self):
        # Out-of-range index
        bad_idx = nanite.verify_crack_free_cut([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 5]])
        self.assertFalse(bad_idx["ok"])
        self.assertEqual(bad_idx["invalid_index_count"], 1)
        # Degenerate zero-area triangle
        degen = nanite.verify_crack_free_cut([[0, 0, 0], [1, 0, 0], [2, 0, 0]], [[0, 1, 2]])
        self.assertFalse(degen["ok"])
        self.assertEqual(degen["degenerate_tri_count"], 1)
        # T-junction on boundary edge: tri1 has edge (0, 1) from x=0..2, tri2 has midpoint vert 3 at (1, 0, 0)
        tj_verts = [[0, 0, 0], [2, 0, 0], [1, 1, 0], [1, 0, 0], [1, -1, 0]]
        tj_tris = [[0, 1, 2], [0, 4, 3], [3, 4, 1]]
        tj = nanite.verify_crack_free_cut(tj_verts, tj_tris)
        self.assertFalse(tj["ok"])
        self.assertGreaterEqual(tj["t_junction_count"], 1)

    def test_context_manager_and_close_idempotent(self):
        verts, tris = _make_cube()
        dag = nanite.build_nanite_dag(verts, tris)
        with dag:
            self.assertFalse(dag.closed)
            cut = dag.select_view_cut((0, -5, 0), (0, 0, 0))
            self.assertGreater(cut["num_tris"], 0)
        self.assertTrue(dag.closed)
        dag.close()  # idempotent
        with self.assertRaises(nanite.NaniteDagError):
            dag.select_view_cut((0, -5, 0), (0, 0, 0))

    def test_module_level_select_view_cut_helper(self):
        verts, tris = _make_cube()
        with nanite.build_nanite_dag(verts, tris) as dag:
            cut = nanite.select_view_cut(dag, (0, -6, 2), (0, 0, 0), fov_deg=45.0, viewport_height=720)
            self.assertEqual(cut["num_tris"], len(tris))
            self.assertGreaterEqual(cut["elapsed_ms"], 0.0)

    def test_invalid_mesh_rejected(self):
        with self.assertRaises(nanite.NaniteDagError):
            nanite.build_nanite_dag([[0, 0, 0], [1, 0, 0]], [[0, 1, 0]])
        with self.assertRaises(nanite.NaniteDagError):
            nanite.build_nanite_dag([[0, 0, float("nan")], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])


class TestJupiter05GeomJit(unittest.TestCase):
    """JUPITER-05 AST->Fused-SSA compiler, security sandbox, caching, and surface accuracy."""

    def test_security_sandbox_rejects_injections(self):
        attacks = (
            "__import__('os').system('id')",
            "eval('1+1')",
            "exec('x=1')",
            "open('/etc/passwd')",
            "u.__class__",
            "u[0]",
            "(lambda a: a)(u)",
            "__builtins__",
            "import os",
            "sin(u, v)",
            "sin(x=u)",
            "True + u",
            "'abc'",
            "[u, v]",
            "u if v else 0",
        )
        for bad in attacks:
            with self.subTest(expr=bad):
                with self.assertRaises(jit.GeomJitSecurityError):
                    jit.compile_expr_to_ssa(bad, "v", "0")

    def test_security_sandbox_rejects_excessive_regs_and_instrs(self):
        huge = " + ".join(f"sin(u + {i * 0.01:.3f})" for i in range(70))
        with self.assertRaises(jit.GeomJitSecurityError):
            jit.compile_expr_to_ssa(huge, "v", "0")

    def test_ssa_compiler_fma_fusion_constant_folding_and_cse(self):
        ssa = jit.compile_expr_to_ssa(
            "(1.5 + 0.5 * cos(v)) * cos(u)",
            "(1.5 + 0.5 * cos(v)) * sin(u)",
            "(2.0 * pi - 2.0 * pi) + 0.5 * sin(v)",
        )
        ops = [ins[0] for ins in ssa["instrs"]]
        self.assertIn(jbridge.JSSA_OPCODES["fma"], ops)
        self.assertGreaterEqual(ssa["fma_fused"], 1)
        self.assertGreaterEqual(ssa["const_folded"], 1)
        self.assertGreaterEqual(ssa["cse_eliminated"], 1)
        self.assertLessEqual(ssa["num_instrs"], 256)
        self.assertLessEqual(ssa["num_regs"], 64)

    def test_jit_cache_hit_on_repeat_compile(self):
        jit.clear_jit_cache()
        s1 = jit.jit_parametric_surface("cos(u)", "sin(u)", "v", nu=8, nv=8)
        s2 = jit.jit_parametric_surface("cos(u)", "sin(u)", "v", nu=8, nv=8)
        self.assertFalse(s1["cache_hit"])
        self.assertTrue(s2["cache_hit"])

    def test_torus_parametric_surface_analytic_accuracy(self):
        nu, nv = 24, 18
        u0, u1 = 0.0, math.tau
        v0, v1 = 0.0, math.tau
        res = jit.jit_parametric_surface(
            "(1.5 + 0.5 * cos(v)) * cos(u)",
            "(1.5 + 0.5 * cos(v)) * sin(u)",
            "0.5 * sin(v)",
            nu=nu, nv=nv, u_range=(u0, u1), v_range=(v0, v1),
        )
        self.assertEqual(len(res["verts"]), nu * nv)
        self.assertEqual(len(res["faces"]), (nu - 1) * (nv - 1))
        self.assertGreaterEqual(res["fma_fused"], 1)
        max_err = 0.0
        for iv in range(nv):
            vv = v0 + (v1 - v0) * iv / (nv - 1)
            for iu in range(nu):
                uu = u0 + (u1 - u0) * iu / (nu - 1)
                r = 1.5 + 0.5 * math.cos(vv)
                ex, ey, ez = r * math.cos(uu), r * math.sin(uu), 0.5 * math.sin(vv)
                px, py, pz = res["verts"][iv * nu + iu]
                max_err = max(max_err, abs(px - ex), abs(py - ey), abs(pz - ez))
        self.assertLess(max_err, 1e-4)

    def test_wave_surface_math_and_noise_ops(self):
        nu, nv = 16, 16
        res = jit.jit_parametric_surface(
            "u",
            "v",
            "0.3 * sin(2.0 * u) * cos(2.0 * v) * exp(-0.1 * (u * u + v * v))",
            nu=nu, nv=nv, u_range=(-2.0, 2.0), v_range=(-2.0, 2.0),
        )
        max_err = 0.0
        for iv in range(nv):
            vv = -2.0 + 4.0 * iv / (nv - 1)
            for iu in range(nu):
                uu = -2.0 + 4.0 * iu / (nu - 1)
                ez = 0.3 * math.sin(2.0 * uu) * math.cos(2.0 * vv) * math.exp(-0.1 * (uu * uu + vv * vv))
                max_err = max(max_err, abs(res["verts"][iv * nu + iu][2] - ez))
        self.assertLess(max_err, 1e-4)

        noisy = jit.jit_parametric_surface(
            "u", "v", "clamp01(0.5 * noise2d(u, v) + 0.5 * fbm2d(u, v)) + min(abs(u), max(sqrt(abs(v)), floor(0.2)))",
            nu=8, nv=8, u_range=(0.0, 3.0), v_range=(0.0, 3.0),
        )
        for p in noisy["verts"]:
            self.assertTrue(all(math.isfinite(c) for c in p))

    def test_eval_points_transform_and_release(self):
        pts = [[0.0, 0.5, 1.0], [1.0, -0.5, 2.0], [-2.0, 1.2, -0.5]]
        kernel = jit.compile_geom_kernel("x + 0.5 * sin(y)", "2.0 * y + 1.0", "z - 0.25")
        out = kernel.eval_points(pts)
        for (x, y, z), (ox, oy, oz) in zip(pts, out):
            self.assertAlmostEqual(ox, x + 0.5 * math.sin(y), places=5)
            self.assertAlmostEqual(oy, 2.0 * y + 1.0, places=5)
            self.assertAlmostEqual(oz, z - 0.25, places=5)
        kernel.release()
        with self.assertRaises(jit.GeomJitError):
            kernel.eval_points(pts)

    def test_identity_expression_min_instrs(self):
        ssa = jit.compile_expr_to_ssa("u", "v", "x")
        self.assertGreaterEqual(ssa["num_instrs"], 1)
        res = jit.jit_parametric_surface("u", "v", "0", nu=4, nv=4, u_range=(0.0, 1.0), v_range=(0.0, 1.0))
        self.assertAlmostEqual(res["verts"][-1][0], 1.0, places=6)
        self.assertAlmostEqual(res["verts"][-1][1], 1.0, places=6)
        self.assertAlmostEqual(res["verts"][-1][2], 0.0, places=6)


class TestJupiter06QuadRetopo(unittest.TestCase):
    """JUPITER-06 4-RoSy field-aligned all-quad retopology and ABF++ UV flattening."""

    def test_retopo_wave_grid_all_quad_high_quality(self):
        verts, tris, _ = _make_wave_grid(8)
        res = retopo.retopologize_to_quads(verts, tris, target_edge_len=0.3, crease_angle_deg=35.0, smooth_iters=8)
        self.assertTrue(res["all_quads_valid"])
        self.assertGreater(res["num_quads"], 0)
        self.assertTrue(all(len(q) == 4 and len(set(q)) == 4 for q in res["quads"]))
        self.assertGreater(res["mean_quad_quality"], 0.65)

    def test_retopo_icosphere_irregular_tris_to_all_quads(self):
        verts, tris = _make_icosahedron()
        res = retopo.retopologize_to_quads(verts, tris, target_edge_len=0.5, smooth_iters=6)
        self.assertTrue(res["all_quads_valid"])
        self.assertGreaterEqual(res["num_quads"], len(tris))
        self.assertTrue(all(len(q) == 4 and len(set(q)) == 4 for q in res["quads"]))
        self.assertGreater(res["mean_quad_quality"], 0.65)

    def test_retopo_cube_preserves_creases(self):
        verts, tris = _make_cube()
        res = retopo.retopologize_to_quads(verts, tris, target_edge_len=2.0, crease_angle_deg=35.0, smooth_iters=8)
        self.assertTrue(res["all_quads_valid"])
        self.assertGreater(res["mean_quad_quality"], 0.8)

    def test_abfpp_uv_open_mesh_low_distortion(self):
        verts, tris, quads = _make_wave_grid(8)
        for faces in (tris, quads):
            uv = retopo.unwrap_uv_abfpp(verts, faces, max_iters=20)
            self.assertEqual(len(uv["uvs"]), len(verts))
            for u, v in uv["uvs"]:
                self.assertTrue(math.isfinite(u) and math.isfinite(v))
                self.assertGreaterEqual(u, 0.0)
                self.assertLessEqual(u, 1.0)
                self.assertGreaterEqual(v, 0.0)
                self.assertLessEqual(v, 1.0)
            self.assertLess(uv["mean_angle_err_deg"], 10.0)
            self.assertLess(uv["area_distortion"], 0.5)
            self.assertGreater(uv["uv_coverage"], 0.3)

    def test_abfpp_uv_closed_mesh_finite_bounded(self):
        verts, tris = _make_icosahedron()
        uv = retopo.unwrap_uv_abfpp(verts, tris, max_iters=20)
        self.assertEqual(len(uv["uvs"]), len(verts))
        for u, v in uv["uvs"]:
            self.assertTrue(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0)
        self.assertLess(uv["mean_angle_err_deg"], 35.0)
        self.assertGreater(uv["uv_coverage"], 0.2)

    def test_retopo_and_unwrap_pipeline(self):
        verts, tris, _ = _make_wave_grid(7)
        pipe = retopo.retopo_and_unwrap(verts, tris, target_edge_len=0.35, smooth_iters=6, max_uv_iters=16)
        self.assertTrue(pipe["all_quads_valid"])
        self.assertGreater(pipe["mean_quad_quality"], 0.65)
        self.assertEqual(len(pipe["uvs"]), pipe["num_verts"])
        self.assertLess(pipe["mean_angle_err_deg"], 10.0)
        self.assertGreater(pipe["uv_coverage"], 0.3)


class TestJupiter07DiffXpbd(unittest.TestCase):
    """JUPITER-07 exact adjoint Differentiable XPBD finite-difference and inverse optimization tests."""

    def test_build_cloth_grid_pin_modes(self):
        g_tc = xpbd.build_cloth_grid(nx=5, ny=4, size=1.2, z0=1.5, pin_mode="TOP_CORNERS")
        self.assertEqual(len(g_tc["verts"]), 20)
        self.assertEqual(g_tc["inv_mass"].count(0.0), 2)
        self.assertEqual(len(g_tc["edges"]), len(g_tc["rest_lengths"]))
        g_te = xpbd.build_cloth_grid(nx=5, ny=4, pin_mode="TOP_EDGE")
        self.assertEqual(g_te["inv_mass"].count(0.0), 5)
        g_fc = xpbd.build_cloth_grid(nx=5, ny=4, pin_mode="FOUR_CORNERS")
        self.assertEqual(g_fc["inv_mass"].count(0.0), 4)
        g_no = xpbd.build_cloth_grid(nx=3, ny=3, pin_mode="NONE")
        self.assertEqual(g_no["inv_mass"].count(0.0), 0)

    def test_finite_difference_grad_compliance(self):
        g = xpbd.build_cloth_grid(nx=4, ny=4, size=1.0, z0=1.2, pin_mode="TOP_CORNERS")
        kw = dict(gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.12, substeps=6, solver_iters=3)
        target = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=1e-3, **kw)["final_pos"]
        c0, eps = 6e-3, 1e-6
        ev = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=c0, target_pos=target, **kw)
        lp = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=c0 + eps, target_pos=target, **kw)["loss"]
        lm = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=c0 - eps, target_pos=target, **kw)["loss"]
        fd = (lp - lm) / (2.0 * eps)
        rel_err = abs(fd - ev["grad_compliance"]) / max(abs(fd), 1e-12)
        self.assertGreater(abs(fd), 1e-8)
        self.assertLess(rel_err, 2e-3, f"grad_compliance FD={fd} vs AD={ev['grad_compliance']}")

    def test_finite_difference_grad_init_pos(self):
        g = xpbd.build_cloth_grid(nx=4, ny=4, size=1.0, z0=1.2, pin_mode="TOP_CORNERS")
        kw = dict(compliance=5e-3, gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.12, substeps=6, solver_iters=3)
        shifted = [[p[0] + 0.05, p[1], p[2] - 0.08] for p in g["verts"]]
        target = xpbd.eval_diff_xpbd(shifted, g["inv_mass"], g["edges"], g["rest_lengths"], **kw)["final_pos"]
        ev = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], target_pos=target, **kw)
        eps = 1e-4 if ev["backend"] in ("CPU", "METAL", "CUDA") else 1e-6
        # Check free vertex (idx 5), bottom corner (idx 0), and pinned top corner (idx 12).
        for vid, coord in ((0, 0), (5, 2), (12, 0), (12, 2)):
            vp = [list(p) for p in g["verts"]]; vp[vid][coord] += eps
            vm = [list(p) for p in g["verts"]]; vm[vid][coord] -= eps
            lp = xpbd.eval_diff_xpbd(vp, g["inv_mass"], g["edges"], g["rest_lengths"], target_pos=target, **kw)["loss"]
            lm = xpbd.eval_diff_xpbd(vm, g["inv_mass"], g["edges"], g["rest_lengths"], target_pos=target, **kw)["loss"]
            fd = (lp - lm) / (2.0 * eps)
            ad = ev["grad_init_pos"][vid][coord]
            rel_err = abs(fd - ad) / max(abs(fd), 1e-9)
            self.assertLess(rel_err, 2e-3, f"grad_init_pos[{vid}][{coord}] FD={fd} vs AD={ad}")

    def test_finite_difference_grad_rest_lengths(self):
        g = xpbd.build_cloth_grid(nx=4, ny=4, size=1.0, z0=1.2, pin_mode="TOP_CORNERS")
        kw = dict(compliance=5e-3, gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.12, substeps=6, solver_iters=3)
        scaled_rl = [r * 0.94 for r in g["rest_lengths"]]
        target = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], scaled_rl, **kw)["final_pos"]
        ev = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], target_pos=target, **kw)
        eps = 1e-4 if ev["backend"] in ("CPU", "METAL", "CUDA") else 1e-6
        for eid in (0, 3, 10, 22, len(g["edges"]) - 1):
            rp = list(g["rest_lengths"]); rp[eid] += eps
            rm = list(g["rest_lengths"]); rm[eid] -= eps
            lp = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], rp, target_pos=target, **kw)["loss"]
            lm = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], rm, target_pos=target, **kw)["loss"]
            fd = (lp - lm) / (2.0 * eps)
            ad = ev["grad_rest_lengths"][eid]
            rel_err = abs(fd - ad) / max(abs(fd), 1e-9)
            self.assertLess(rel_err, 2e-3, f"grad_rest_lengths[{eid}] FD={fd} vs AD={ad}")

    def test_floor_collision_and_adjoint_gradient(self):
        g = xpbd.build_cloth_grid(nx=3, ny=3, size=0.8, z0=0.05, pin_mode="TOP_CORNERS")
        kw = dict(gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.15, substeps=6, solver_iters=3)
        res = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=5e-3, **kw)
        for p in res["final_pos"]:
            self.assertGreaterEqual(p[2], -1e-9)
        self.assertTrue(any(abs(p[2]) < 1e-9 for p in res["final_pos"]))
        # Shift target in X, Y, Z so tangential floor-contact dynamics produce non-zero compliance gradient.
        target = [[p[0] + 0.05, p[1] - 0.04, p[2] + 0.1] for p in res["final_pos"]]
        ev = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=5e-3, target_pos=target, **kw)
        eps = 1e-4 if ev["backend"] in ("CPU", "METAL", "CUDA") else 1e-6
        lp = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=5e-3 + eps, target_pos=target, **kw)["loss"]
        lm = xpbd.eval_diff_xpbd(g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], compliance=5e-3 - eps, target_pos=target, **kw)["loss"]
        fd = (lp - lm) / (2.0 * eps)
        self.assertGreater(abs(fd), 1e-4)
        rel_err = abs(fd - ev["grad_compliance"]) / max(abs(fd), 1e-9)
        self.assertLess(rel_err, 2e-3)

    def test_inverse_cloth_drape_optimization_reduces_loss_gt_5x(self):
        g = xpbd.build_cloth_grid(nx=4, ny=4, size=1.0, z0=1.2, pin_mode="TOP_CORNERS")
        sim_kw = dict(gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.18, substeps=8, solver_iters=4)
        true_init = [list(p) for p in g["verts"]]
        for i, im in enumerate(g["inv_mass"]):
            if im == 0.0:
                true_init[i][2] += 0.12
        target_pos = xpbd.eval_diff_xpbd(true_init, g["inv_mass"], g["edges"], g["rest_lengths"], compliance=2e-4, **sim_kw)["final_pos"]
        opt = xpbd.optimize_cloth_drape(
            g["verts"], g["inv_mass"], g["edges"], g["rest_lengths"], target_pos,
            init_compliance=5e-2, steps=28, lr=0.2, mode="COMPLIANCE_AND_PINS", **sim_kw,
        )
        self.assertTrue(opt["converged"])
        self.assertGreater(opt["solved_compliance"], 0.0)
        self.assertLess(opt["final_loss"], opt["initial_loss"] / 5.0)

    def test_stabilize_truss_structure_reduces_sag(self):
        nodes = [
            [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [2.0, 0.0, 1.0], [3.0, 0.0, 1.0],
            [0.5, 0.0, 1.8], [1.5, 0.0, 1.8], [2.5, 0.0, 1.8],
        ]
        edges = [
            (0, 1), (1, 2), (2, 3), (4, 5), (5, 6),
            (0, 4), (4, 1), (1, 5), (5, 2), (2, 6), (6, 3),
        ]
        res = xpbd.stabilize_truss_structure(nodes, edges, pinned_indices=[0, 3], steps=24, lr=0.05, compliance=1e-2)
        self.assertTrue(res["converged"])
        self.assertGreater(res["initial_sag"], 0.0)
        self.assertLess(res["final_sag"], res["initial_sag"] * 0.5)
        self.assertGreater(res["sag_reduction_ratio"], 2.0)
        self.assertTrue(all(r > 0.0 and math.isfinite(r) for r in res["solved_rest_lengths"]))


if __name__ == "__main__":
    unittest.main()
