# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests & benchmarks for MARS-07 (FORGE-JIT) and MARS-01 (CHRONOS)."""

import ast
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest

from angelo_agent import (
    apvm_bytecode,
    apvm_lite,
    apvm_mesh_kernels,
    apvm_optimizer,
    apvm_stream,
    headless_fast_path,
    tool_specs,
)

ADDON_DIR = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent"
SCN_HANDLE = "scn:0123456789abcdef0123456789abcdef:1"
SCN_BASE = {"write_set": [{"handle": SCN_HANDLE, "revision": "rev_1"}]}


def _validate_real(compiled):
    clean, host_post = headless_fast_path.extract_host_post_actions(compiled)
    return tool_specs.validate_call("angelo_scene_program", clean), host_post


def _run_both_vms(script, *, extra_env=None, scene_handle=None):
    tree = ast.parse(script, filename="<apvm>", mode="exec")
    apvm_lite._validate_ast(tree)

    b_ast = apvm_lite._Builder(scene_target=scene_handle)
    env_ast = apvm_lite._build_env(b_ast)
    if extra_env:
        env_ast.update(extra_env)
    vm_ast = apvm_lite._Vm(env_ast)
    t0 = time.perf_counter()
    vm_ast.run_stmts(tree.body)
    b_ast._flush_mats_for(None)
    ast_ms = (time.perf_counter() - t0) * 1000.0

    b_jit = apvm_lite._Builder(scene_target=scene_handle)
    env_jit = apvm_lite._build_env(b_jit)
    if extra_env:
        env_jit.update(extra_env)
    t1 = time.perf_counter()
    jit_meta = apvm_bytecode.run_bytecode_vm(tree, env_jit, validate=False)
    b_jit._flush_mats_for(None)
    jit_ms = (time.perf_counter() - t1) * 1000.0
    return (b_ast.ops, b_ast.post, ast_ms, vm_ast.steps), (b_jit.ops, b_jit.post, jit_ms, jit_meta)


def _assert_watertight_manifold(tc, verts, faces, label):
    nv = len(verts)
    tc.assertGreaterEqual(nv, 3, f"{label}: too few verts")
    tc.assertGreaterEqual(len(faces), 4, f"{label}: too few faces")
    for v in verts:
        tc.assertEqual(len(v), 3, f"{label}: non-3D vert")
        tc.assertTrue(all(math.isfinite(c) for c in v), f"{label}: non-finite vert")
    undirected = Counter()
    directed = Counter()
    for f in faces:
        tc.assertTrue(3 <= len(f) <= 4, f"{label}: face size {len(f)} out of [3, 4]")
        tc.assertEqual(len(set(f)), len(f), f"{label}: duplicate vertex in face {f}")
        for idx in f:
            tc.assertTrue(isinstance(idx, int) and 0 <= idx < nv, f"{label}: invalid index {idx}")
        m = len(f)
        for i in range(m):
            u, v = f[i], f[(i + 1) % m]
            undirected[(min(u, v), max(u, v))] += 1
            directed[(u, v)] += 1
    non_manifold = [e for e, c in undirected.items() if c != 2]
    tc.assertEqual(non_manifold, [], f"{label}: non-manifold edges: {non_manifold[:5]}")
    bad_dir = [e for e, c in directed.items() if c != 1 or directed.get((e[1], e[0]), 0) != 1]
    tc.assertEqual(bad_dir, [], f"{label}: inverted/duplicate half-edges: {bad_dir[:5]}")


class TestForgeJitSecurityBoundary(unittest.TestCase):
    """Verify FORGE-JIT bytecode preserves 100% of APVM's security & DoS guarantees."""

    def _assert_jit_blocked(self, script, match=None):
        with self.assertRaises(apvm_lite.ApvmError) as ctx:
            tree = ast.parse(script, filename="<apvm>", mode="exec")
            b = apvm_lite._Builder()
            apvm_bytecode.run_bytecode_vm(tree, apvm_lite._build_env(b), validate=True)
        if match:
            self.assertRegex(str(ctx.exception).lower(), match)

    def test_all_classic_apvm_attacks_blocked(self):
        self._assert_jit_blocked("import os\nbox()", "disallowed construct")
        self._assert_jit_blocked("from pathlib import Path\nbox()", "disallowed construct")
        self._assert_jit_blocked("x = ().__class__.__mro__\nbox()", "private attribute|forbidden")
        self._assert_jit_blocked("x = (1).__class__\nbox()", "private attribute")
        self._assert_jit_blocked("_secret = 1\nbox()", "forbidden identifier")
        self._assert_jit_blocked("def _bad(): return 1\nbox()", "forbidden function")
        for bad in ("eval('1+1')", "exec('pass')", "open('/etc/passwd')", "compile('1','','eval')",
                    "__import__('os')", "getattr(box, 'x')", "globals()", "locals()", "type(1)"):
            self._assert_jit_blocked(f"{bad}\nbox()")
        self._assert_jit_blocked('s = "{0.__class__}".format(())\nbox()', "not allowed")
        self._assert_jit_blocked("while True:\n    pass\n", "disallowed construct")
        for bad in ("class A:\n    pass", "try:\n    box()\nexcept Exception:\n    pass",
                    "raise ValueError()", "with box() as b:\n    pass", "x = lambda a: a + 1",
                    "@dec\ndef f(): return 1", "def f(*args): return args", "def f(**kw): return kw"):
            self._assert_jit_blocked(bad)
        self._assert_jit_blocked("b = box()\nx = b._b\n", "private attribute")
        self._assert_jit_blocked("b = box()\nx = b.nonexistent\n", "not allowed")

    def test_resource_explosion_and_bytecode_specific_attacks_blocked(self):
        self._assert_jit_blocked("for i in range(10**9):\n    pass\n", "exceeds limit")
        self._assert_jit_blocked("x = 'a' * 100000\nbox()", "exceeds limit")
        self._assert_jit_blocked("x = [0] * 100000\nbox()", "exceeds limit")
        self._assert_jit_blocked("x = 2 ** 100000\nbox()", "exceeds limit")
        self._assert_jit_blocked("a = [1]\nfor i in range(20):\n    a = a + a\nbox()", "exceeds limit")
        self._assert_jit_blocked("a = [1]\nfor i in range(20):\n    a += a\nbox()", "exceeds limit")
        self._assert_jit_blocked("a = [1]\nfor i in range(20):\n    a *= 2\nbox()", "exceeds limit")
        self._assert_jit_blocked("a = [1, 2]\na[0:1] = [0] * 65536\nbox()", "list limit")
        self._assert_jit_blocked("a = []\nfor i in range(70000):\n    a.append(i)\n", "exceeds limit|list limit")
        self._assert_jit_blocked("a = []\nfn = a.append\nfor i in range(65537):\n    pass\n", "exceeds limit")
        self._assert_jit_blocked("a = [0] * 40000\na.extend([0] * 40000)\n", "list limit")
        self._assert_jit_blocked("d = {}\nfor i in range(40000):\n    d[i] = i\nfor i in range(40000, 70000):\n    d[i] = i\n", "dict limit")
        self._assert_jit_blocked('x = f"{1:100000}"\n', "exceeds limit")
        self._assert_jit_blocked('x = ("a" * 500).join(["b"] * 20)\n', "exceeds limit")
        self._assert_jit_blocked("x = [0 for i in range(300) for j in range(300)]\n", "comprehension limit")
        self._assert_jit_blocked('def f(a=1): return a\nf(**{"__class__": 1})\n', "invalid \\*\\*kwargs")
        self._assert_jit_blocked("for x in 123:\n    pass\n", "invalid/large")
        self._assert_jit_blocked("def f(n):\n    return f(n + 1)\nf(0)\nbox()", "call depth")

    def test_dos_nested_loop_aborts_fast(self):
        script = "s = 0\nfor i in range(500):\n    for j in range(500):\n        s += 1\nbox()\n"
        t0 = time.perf_counter()
        self._assert_jit_blocked(script, "vm steps")
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(dt_ms, 200.0, f"DoS abort took {dt_ms:.1f}ms (expected <200ms)")

    def test_runtime_errors_report_lineno_and_flag_fallback(self):
        with self.assertRaises(apvm_lite.ApvmError) as ctx:
            tree = ast.parse("a = 1\nb = 1 / 0\n", filename="<apvm>", mode="exec")
            apvm_bytecode.run_bytecode_vm(tree, apvm_lite._build_env(apvm_lite._Builder()))
        self.assertEqual(ctx.exception.lineno, 2)

        tree = ast.parse("b = box('FallbackBox', size=1.0)\n", filename="<apvm>", mode="exec")
        builder = apvm_lite._Builder()
        meta = apvm_bytecode.run_bytecode_vm(tree, apvm_lite._build_env(builder), environ={"ANGELO_MARS_FORGE_JIT": "0"})
        self.assertEqual(meta["mode"], "ast_fallback")
        self.assertEqual(len(builder.ops), 1)


class TestForgeJitParityAndBenchmarks(unittest.TestCase):
    """Verify exact AST-vs-bytecode parity and measure 10K-vertex & O(1)-hash speedups."""

    def test_multi_domain_scripts_exact_parity(self):
        script = """
import math
from math import sin, cos, pi
steel = mat("Steel", color="#b0b8c4", metal=0.9, rough=0.25)
flange = cyl("Flange", r=0.10, h=0.02, segs=32, at=(0, 0, 0.01))
holes = [cyl(f"Hole_{i}", r=0.01, h=0.05, segs=16, at=(0.06 * cos(a), 0.06 * sin(a), 0.01)) for i, a in enumerate(angles(5))]
flange = flange - holes
flange.bevel(width=0.002, segments=2).shade("AUTO_SMOOTH").mat(steel)
def make_pin(name, idx):
    d = {"x": idx * 0.25}
    d["x"] += 0.1
    pts = [0.0, 0.2, 0.4]
    pts[1:2] = [0.25]
    return box(name, size=0.05, at=(d["x"], pts[1], 0.025))
pins = [make_pin(f"Pin_{i}", i) for i in range(3)]
s_set = {i * 2 for i in range(4)}
d_comp = {f"k{i}": i for i in range(3) if i != 1}
fn_app = pins.append
fn_app(box("Extra", size=0.04, at=(1.0, 0.0, 0.02)))
sky(elevation_deg=25.0, rotation_deg=45.0)
deliver(glb="parity.glb")
"""
        (ast_ops, ast_post, _, _), (jit_ops, jit_post, _, jit_meta) = _run_both_vms(script, scene_handle=SCN_HANDLE)
        self.assertEqual(jit_meta["mode"], "bytecode")
        self.assertEqual(jit_ops, ast_ops)
        self.assertEqual(jit_post, ast_post)
        _validate_real({**SCN_BASE, "mode": "APPLY", "operations": jit_ops, "post": jit_post})

    def test_10k_vertex_procedural_mesh_parity_and_speedup(self):
        script = """
verts, faces = [], []
for i in range(100):
    a = tau * i / 100.0
    ca, sa = cos(a), sin(a)
    for j in range(100):
        r = 0.5 + 0.008 * j + 0.02 * sin(a * 6.0)
        verts.append((ca * r, sa * r, 0.01 * j))
for i in range(99):
    base = i * 100
    for j in range(99):
        k = base + j
        faces.append((k, k + 1, k + 101, k + 100))
gm = mesh("HighResShell", verts=verts, faces=faces, uvs="BOX")
"""
        # Warm bytecode import/caches once, then time cleanly.
        (ast_ops, ast_post, ast_ms, _), (jit_ops, jit_post, jit_ms, jit_meta) = _run_both_vms(script)
        self.assertEqual(jit_ops, ast_ops)
        self.assertEqual(jit_post, ast_post)
        self.assertEqual(len(jit_ops[0]["parameters"]["verts"]), 10000)
        self.assertEqual(len(jit_ops[0]["parameters"]["faces"]), 9801)
        speedup = ast_ms / max(jit_ms, 1e-6)
        print(f"\n[BENCH] 10K-vert loop: AST={ast_ms:.2f}ms, Bytecode={jit_ms:.2f}ms, speedup={speedup:.1f}x, steps={jit_meta['vm_steps']}")
        self.assertGreaterEqual(speedup, 6.0, f"Expected >=6x speedup, got {speedup:.2f}x")
        self.assertLess(jit_ms, 100.0)

        # Also benchmark a genuine 20,000-vertex procedural loop (pure VM computation without mesh() marshalling)
        loop20k = """
verts = []
for i in range(200):
    a = tau * i / 200.0
    ca, sa = cos(a), sin(a)
    for j in range(100):
        r = 0.5 + 0.005 * j
        verts.append((ca * r, sa * r, 0.01 * j))
"""
        t20_ast0 = time.perf_counter()
        env_a = apvm_lite._build_env(apvm_lite._Builder())
        t20_tree = ast.parse(loop20k, filename="<apvm>", mode="exec")
        apvm_lite._Vm(env_a).run_stmts(t20_tree.body)
        ast20_ms = (time.perf_counter() - t20_ast0) * 1000.0

        t20_jit0 = time.perf_counter()
        env_j = apvm_lite._build_env(apvm_lite._Builder())
        apvm_bytecode.run_bytecode_vm(t20_tree, env_j)
        jit20_ms = (time.perf_counter() - t20_jit0) * 1000.0
        self.assertEqual(env_j["verts"], env_a["verts"])
        self.assertEqual(len(env_j["verts"]), 20000)
        print(f"[BENCH] 20K-vert pure loop: AST={ast20_ms:.2f}ms, Bytecode={jit20_ms:.2f}ms, speedup={ast20_ms / max(jit20_ms, 1e-6):.1f}x")
        self.assertGreaterEqual(ast20_ms / max(jit20_ms, 1e-6), 10.0)
        self.assertLess(jit20_ms, 40.0)

    def test_fast_mesh_geom_hash_correctness_and_speedup(self):
        verts, faces = apvm_mesh_kernels.lathe_mesh([(0.4 + 0.1 * math.sin(i * 0.1), i * 0.02) for i in range(100)], segs=100)
        self.assertGreaterEqual(len(verts), 10000)
        op_a = {"kind": "mesh_from_data", "target": None, "parameters": {"name": "A", "alias": "a", "verts": verts, "faces": faces, "shade": "SMOOTH"}}
        op_b = {"kind": "mesh_from_data", "target": None, "parameters": {"name": "B", "alias": "b", "location": [2.0, 0.0, 0.0], "verts": verts, "faces": faces, "shade": "SMOOTH"}}
        verts_mod = [list(v) for v in verts]
        verts_mod[0][0] += 0.25
        op_c = {"kind": "mesh_from_data", "target": None, "parameters": {"name": "C", "alias": "c", "verts": verts_mod, "faces": faces, "shade": "SMOOTH"}}
        op_d = {"kind": "mesh_from_data", "target": None, "parameters": {"name": "D", "alias": "d", "verts": verts, "faces": faces, "shade": "FLAT"}}

        ha = apvm_bytecode.fast_mesh_geom_hash(op_a)
        hb = apvm_bytecode.fast_mesh_geom_hash(op_b)
        hc = apvm_bytecode.fast_mesh_geom_hash(op_c)
        hd = apvm_bytecode.fast_mesh_geom_hash(op_d)
        self.assertEqual(ha, hb)
        self.assertNotEqual(ha, hc)
        self.assertNotEqual(ha, hd)

        # Small mesh <= 512 verts matches apvm_optimizer._geom_hash exactly!
        sv, sf = apvm_mesh_kernels.stair_mesh(steps=4)
        small_op = {"kind": "mesh_from_data", "target": None, "parameters": {"name": "S", "alias": "s", "verts": sv, "faces": sf}}
        self.assertEqual(apvm_bytecode.fast_mesh_geom_hash(small_op), apvm_optimizer._geom_hash(small_op))
        # Flag OFF falls back to exact apvm_optimizer._geom_hash!
        self.assertEqual(
            apvm_bytecode.fast_mesh_geom_hash(op_a, environ={"ANGELO_MARS_FORGE_JIT": "0"}),
            apvm_optimizer._geom_hash(op_a),
        )

        # Benchmark O(1) hash vs json.dumps SHA-256 on 10K-vert mesh
        t0 = time.perf_counter()
        for _ in range(5):
            canon = {k: v for k, v in op_a["parameters"].items() if k not in apvm_optimizer._MESH_SKIP}
            hashlib.sha256(json.dumps(["mesh_from_data", canon], sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]
        json_ms = (time.perf_counter() - t0) * 1000.0 / 5.0

        t1 = time.perf_counter()
        for _ in range(200):
            apvm_bytecode.fast_mesh_geom_hash(op_a)
        fast_ms = (time.perf_counter() - t1) * 1000.0 / 200.0
        speedup = json_ms / max(fast_ms, 1e-6)
        print(f"[BENCH] 10K-vert hash: json_sha256={json_ms:.3f}ms, fast_hash={fast_ms:.4f}ms, speedup={speedup:.1f}x")
        self.assertGreaterEqual(speedup, 10.0, f"Expected >=10x hash speedup, got {speedup:.1f}x")
        self.assertLess(fast_ms, 1.0)


class TestForgeMeshKernels(unittest.TestCase):
    """Validate all 7 vectorized mesh kernels for topology, speed, fallback parity, & tool_specs."""

    def test_all_seven_kernels_watertight_fast_and_schema_valid(self):
        chalice_prof = [(0.0, 0.0), (0.35, 0.0), (0.32, 0.06), (0.08, 0.14), (0.08, 0.55), (0.38, 0.95), (0.34, 0.95), (0.10, 0.62), (0.0, 0.60)]
        helix_pts = [(0.3 * math.cos(t), 0.3 * math.sin(t), 0.1 * t) for t in [i * 0.25 for i in range(24)]]
        trefoil_pts = [
            (math.sin(t) + 2.0 * math.sin(2.0 * t), math.cos(t) - 2.0 * math.cos(2.0 * t), -math.sin(3.0 * t))
            for t in [math.tau * i / 36.0 for i in range(36)]
        ]
        loft_rings = [
            [(r * math.cos(math.tau * j / 12.0), r * math.sin(math.tau * j / 12.0), z) for j in range(12)]
            for r, z in ((0.4, 0.0), (0.28, 0.5), (0.45, 1.0), (0.35, 1.4))
        ]
        cases = [
            ("lathe_chalice", lambda np_: apvm_mesh_kernels.lathe_mesh(chalice_prof, segs=32, _use_numpy=np_), True),
            ("lathe_column", lambda np_: apvm_mesh_kernels.lathe_mesh([(0.3, 0.0), (0.26, 2.0), (0.34, 2.2)], segs=24, cap_bottom=True, cap_top=True, _use_numpy=np_), True),
            ("gear_solid", lambda np_: apvm_mesh_kernels.gear_mesh(teeth=16, module=0.02, thickness=0.015, _use_numpy=np_), True),
            ("gear_bored", lambda np_: apvm_mesh_kernels.gear_mesh(teeth=20, module=0.02, thickness=0.02, bore_r=0.05, _use_numpy=np_), True),
            ("gear_spoked", lambda np_: apvm_mesh_kernels.gear_mesh(teeth=24, module=0.02, thickness=0.018, bore_r=0.04, spokes=5, _use_numpy=np_), True),
            ("gear_spoked_nobore", lambda np_: apvm_mesh_kernels.gear_mesh(teeth=18, module=0.02, thickness=0.015, bore_r=0.0, spokes=4, _use_numpy=np_), True),
            ("arch_round", lambda np_: apvm_mesh_kernels.arch_mesh(2.4, 3.2, 0.6, 0.35, segs=24, style="ROUND", _use_numpy=np_), True),
            ("arch_pointed", lambda np_: apvm_mesh_kernels.arch_mesh(2.4, 3.4, 0.6, 0.35, segs=24, style="POINTED", _use_numpy=np_), True),
            ("tube_open", lambda np_: apvm_mesh_kernels.tube_mesh(helix_pts, radius=0.04, segs=12, closed=False, cap_ends=True, _use_numpy=np_), True),
            ("tube_closed_trefoil", lambda np_: apvm_mesh_kernels.tube_mesh(trefoil_pts, radius=0.18, segs=12, closed=True, _use_numpy=np_), True),
            ("tube_tapered", lambda np_: apvm_mesh_kernels.tube_mesh(helix_pts, radius=[0.06 - 0.002 * i for i in range(len(helix_pts))], segs=10, _use_numpy=np_), True),
            ("loft_capped", lambda np_: apvm_mesh_kernels.loft_mesh(loft_rings, closed_u=True, closed_v=False, cap_ends=True, _use_numpy=np_), True),
            ("stair_solid", lambda np_: apvm_mesh_kernels.stair_mesh(steps=8, width=2.4, rise=0.18, run=0.32, solid=True, _use_numpy=np_), True),
            ("stair_slab", lambda np_: apvm_mesh_kernels.stair_mesh(steps=6, width=2.0, rise=0.18, run=0.30, solid=False, _use_numpy=np_), True),
            ("radial_tile", lambda np_: apvm_mesh_kernels.radial_tile_mesh(radius=3.0, rings=4, sectors=24, thickness=0.02, _use_numpy=np_), True),
        ]

        builder = apvm_lite._Builder()
        timings = {}
        for name, fn, check_manifold in cases:
            t0 = time.perf_counter()
            verts_np, faces_np = fn(True)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            timings[name] = round(dt_ms, 3)
            verts_py, faces_py = fn(False)
            self.assertEqual(faces_np, faces_py, f"{name}: NumPy vs pure-Python face mismatch")
            self.assertEqual(len(verts_np), len(verts_py), f"{name}: NumPy vs pure-Python vert count mismatch")
            for a, b in zip(verts_np, verts_py):
                for c0, c1 in zip(a, b):
                    self.assertAlmostEqual(c0, c1, places=4, msg=f"{name}: NumPy vs pure-Python vert mismatch")
            if check_manifold:
                _assert_watertight_manifold(self, verts_np, faces_np, name)
            self.assertLess(dt_ms, 25.0, f"{name} took {dt_ms:.2f}ms")
            builder.mesh(name, verts=verts_np, faces=faces_np, uvs="BOX")

        print(f"[BENCH] Mesh kernel timings (ms): {timings}")
        validated, _ = _validate_real({"mode": "APPLY", "operations": builder.ops})
        self.assertEqual(len(validated["operations"]), len(cases))

    def test_kernel_telemetry_and_validation_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "kernels.jsonl"
            env = {"ANGELO_TRACE_LOG": str(log_path), "ANGELO_TRACE_TELEMETRY": "1"}
            apvm_mesh_kernels.gear_mesh(teeth=12, environ=env)
            rec = json.loads(log_path.read_text(encoding="utf-8").strip().splitlines()[0])
            self.assertEqual(rec["stage"], "forge_mesh_kernel")
            self.assertEqual(rec["extra"]["kernel"], "gear_mesh")
        with self.assertRaises(ValueError):
            apvm_mesh_kernels.gear_mesh(teeth=12, module=0.02, bore_r=0.5)
        with self.assertRaises(ValueError):
            apvm_mesh_kernels.arch_mesh(width=1.0, thickness=0.6)
        with self.assertRaises(ValueError):
            apvm_mesh_kernels.lathe_mesh([(0.5, 0.0)], segs=16)


class TestChronosStreamAndParallelDag(unittest.TestCase):
    """Verify CHRONOS mid-stream statement parsing, chunk-1 early-reject, & deterministic parallel DAG."""

    def test_incremental_streaming_detects_statements_mid_stream(self):
        sess = apvm_stream.ChronosStreamSession()
        # Chunk 1 completes stmt 0 and starts multiline stmt 1.
        ev1 = sess.feed("steel = mat('Steel', color=(0.7, 0.7, 0.7))\npts = [\n    (0.0, 0.0),\n")
        self.assertEqual([e.kind for e in ev1], ["statement_valid"])
        self.assertEqual(ev1[0].lineno, 1)
        # Chunk 2 finishes multiline list and starts a `for` loop.
        ev2 = sess.feed("    (1.0, 1.0),\n]\nfor i in range(3):\n    box(f'B{i}', at=(i, 0, 0))\n")
        self.assertEqual([e.kind for e in ev2], ["statement_valid"])
        # Chunk 3 starts a new top-level statement -> flushes the `for` loop AND validates the new stmt!
        ev3 = sess.feed("deliver(glb='out.glb')\n")
        self.assertEqual([e.kind for e in ev3], ["statement_valid", "statement_valid"])
        ev_end = sess.finish()
        self.assertEqual([e.kind for e in ev_end], ["complete"])
        self.assertFalse(sess.aborted)
        self.assertEqual(len(sess.statements), 4)

    def test_early_reject_on_chunk_1_security_and_syntax(self):
        for bad_chunk in (
            "import os\n",
            "x = ().__class__.__mro__\n",
            "while True:\n",
            "def _secret(a):\n",
            "y = (1 + )\n",
        ):
            sess = apvm_stream.ChronosStreamSession()
            evs = sess.feed(bad_chunk)
            self.assertTrue(sess.aborted, f"Expected chunk-1 abort for {bad_chunk!r}")
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0].kind, "early_reject")
            self.assertEqual(evs[0].lineno, 1)
            # Subsequent chunks after abort are ignored immediately.
            self.assertEqual(sess.feed("box('Ignored')\n"), [])

        # Unclosed bracket caught at finish()
        sess = apvm_stream.ChronosStreamSession()
        self.assertEqual(sess.feed("x = [1, 2\n"), [])
        end_evs = sess.finish()
        self.assertTrue(sess.aborted)
        self.assertEqual(end_evs[0].kind, "early_reject")

        # Flag OFF defers parsing until finish()
        sess_off = apvm_stream.ChronosStreamSession(environ={"ANGELO_MARS_CHRONOS": "0"})
        self.assertEqual(sess_off.feed("import os\n"), [])
        end_off = sess_off.finish()
        self.assertTrue(sess_off.aborted)
        self.assertEqual(end_off[0].kind, "early_reject")

    def test_dag_analysis_and_concurrent_deterministic_execution(self):
        script = """
brass = mat("Brass", color=(0.85, 0.68, 0.28), metal=0.92, rough=0.22)
stone = mat("Stone", color=(0.55, 0.52, 0.48), rough=0.80)
gv, gf = gear_mesh(teeth=20, module=0.02, thickness=0.015, bore_r=0.04, spokes=5)
av, af = arch_mesh(width=2.4, height=3.2, depth=0.6, thickness=0.35, segs=24, style="POINTED")
lv, lf = lathe_mesh([(0.0, 0.0), (0.35, 0.0), (0.2, 0.8), (0.3, 1.2), (0.0, 1.2)], segs=32)
sv, sf = stair_mesh(steps=6, width=2.0, rise=0.18, run=0.32)
g_ref = mesh("ClockGear", verts=gv, faces=gf, at=(0, 0, 1.5), mat=brass)
a_ref = mesh("GothicArch", verts=av, faces=af, at=(0, 3.0, 0.0), mat=stone)
l_ref = mesh("Pedestal", verts=lv, faces=lf, at=(0, 0, 0.0), mat=stone)
s_ref = mesh("Steps", verts=sv, faces=sf, at=(0, -3.0, 0.0), mat=stone)
oak = tree(species="English Oak", height=5.0, detail="SCENE", seed=3, at=(4.0, 2.0, 0.0))
dup_a = box("Part", size=0.5, at=(-2, 0, 0.25))
dup_b = box("Part", size=0.5, at=(2, 0, 0.25))
deliver(glb="astrolabe_courtyard.glb")
"""
        dag = apvm_stream.analyze_statement_dag(script)
        self.assertGreaterEqual(dag["max_parallelism"], 4)
        self.assertGreaterEqual(len(dag["parallel_groups"]), 2)

        res_seq = apvm_stream.execute_parallel_dag(script, max_workers=1, scene_handle=SCN_HANDLE)
        res_par = apvm_stream.execute_parallel_dag(script, max_workers=4, scene_handle=SCN_HANDLE)
        self.assertEqual(res_seq["mode"], "sequential")
        self.assertEqual(res_par["mode"], "parallel_dag")
        self.assertGreaterEqual(res_par["parallel_waves"], 2)
        self.assertEqual(res_par["ops"], res_seq["ops"])
        self.assertEqual(res_par["post"], res_seq["post"])
        validated, host_post = _validate_real({**SCN_BASE, "mode": "APPLY", "operations": res_par["ops"], "post": res_par["post"]})
        self.assertEqual(host_post["export"][0]["output"], "astrolabe_courtyard.glb")
        self.assertGreaterEqual(len(validated["operations"]), 8)

    def test_parallel_dag_proves_true_concurrency(self):
        active = [0]
        peak = [0]
        lock = threading.Lock()

        def slow_work(tag):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.06)
            with lock:
                active[0] -= 1
            return float(tag)

        script = "a = slow_work(1)\nb = slow_work(2)\nc = slow_work(3)\nd = slow_work(4)\nbox('Sum', size=a + b + c + d)\n"
        t0 = time.perf_counter()
        res = apvm_stream.execute_parallel_dag(script, extra_env={"slow_work": slow_work}, max_workers=4)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertGreaterEqual(peak[0], 2, f"Expected concurrent workers, peak={peak[0]}")
        self.assertLess(dt_ms, 190.0, f"4x60ms parallel wave should finish in <190ms, took {dt_ms:.1f}ms")
        self.assertEqual(res["ops"][0]["parameters"]["size"], 10.0)


class TestModuleHygiene(unittest.TestCase):
    """Verify SPDX headers, line limits, no bpy, and no star imports."""

    def test_spdx_line_limits_and_clean_imports(self):
        limits = {"apvm_bytecode.py": 450, "apvm_mesh_kernels.py": 480, "apvm_stream.py": 420}
        for fname, max_lines in limits.items():
            src = (ADDON_DIR / fname).read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLessEqual(len(lines), max_lines, f"{fname} has {len(lines)} lines (limit {max_lines})")
            self.assertEqual(lines[0], "# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.")
            self.assertEqual(lines[1], "# SPDX-License-Identifier: GPL-2.0-or-later")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for al in node.names:
                        self.assertNotEqual(al.name, "bpy", f"{fname} imports bpy")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotEqual(node.module, "bpy", f"{fname} imports bpy")
                    self.assertFalse(any(al.name == "*" for al in node.names), f"{fname} uses star import")


if __name__ == "__main__":
    unittest.main()
