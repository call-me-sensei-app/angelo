# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JUPITER Adversarial Security, Chaos, Concurrency, APVM & Ablation Stress Suite (45 tests).

Runs live against the compiled native silicon dylib (Metal/CUDA/CPU via ``ANGELO_GPU_SIM_LIB``)
AND in pure-Python/NumPy fallback mode (``ANGELO_GPU_SIM_LIB=/nonexistent``):

1. C ABI Null/Bad-Arg/Overflow/Tiny-Buffer/Double-Destroy/NaN Fuzzing across ALL 24 native
   entry points in ``angelo_jupiter_render_api.h`` and ``angelo_jupiter_geom_api.h``.
2. 8-Thread Concurrency, Race-Condition, Metal PSO Cache-Contention & Determinism Torture
   across NRC, NaniteClusterDAG, GeomJIT, PHOTON-ADJOINT, DIFF-XPBD, Splat Render & SWARM-CRDT.
3. Zero-Mercy Security Red-Team Suite for JUPITER-05 (17+ injection/overflow payloads + C ABI),
   JUPITER-03 / JUPITER-09 (malformed/truncated/DoS/NaN/path-traversal .ply/.xyz),
   JUPITER-08 (NaN, duplicate JSON keys, hallucinated tools, oversized payload, bitmask),
   JUPITER-01/02/10 malformed inputs.
4. APVM-Lite End-to-End Builtin Wiring for all 8 Jupiter builtins + Per-Lane Ablation Isolation
   toggling each of the 10 ``ANGELO_JUPITER_*`` flags while keeping the other 9 Jupiter lanes
   and all 15 Mars lanes 100% operational.
5. Cross-Platform Discovery, ``system_readiness``, ``agent_discovery_guides``,
   ``headless_mcp_contract`` (<=8192 B wire / <=1024 B instructions), & Module Hygiene Audit.
"""

import ast
import concurrent.futures
import ctypes
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    import numpy as np
except ImportError:  # pragma: no cover - NO_NUMPY_OK
    np = None

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = _REPO_ROOT / "scripts" / "addons_core"
_ADDON_DIR = _ADDONS_CORE / "angelo_agent"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))

from angelo_agent import (  # noqa: E402
    agent_discovery_guides as adg,
    agent_discovery_guides_v400 as adg_v400,
    apvm_lite,
    apvm_mesh_kernels,
    apvm_stream,
    headless_fast_path,
    headless_mcp_contract as hmc,
    jupiter_apvm_builtins,
    jupiter_diff_xpbd as j07,
    jupiter_gaussian_proxy as j03,
    jupiter_geom_jit as j05,
    jupiter_grammar_rlvr as j08,
    jupiter_nanite_dag as j04,
    jupiter_photon_adjoint as j01,
    jupiter_quad_retopo as j06,
    jupiter_radiance_cache as j02,
    jupiter_silicon_bridge as jsb,
    jupiter_swarm_crdt as j10,
    jupiter_world_to_apvm as j09,
    mars_aether_preview,
    mars_auto_settle,
    mars_diff_lookdev,
    mars_grammar_vault,
    mars_hybrid_solid,
    mars_hydra_tree,
    mars_inverse_apvm,
    mars_mycelium,
    mars_semantic_graph,
    mars_silicon_oracle,
    mars_silva_gpu,
    mars_speculative_draft,
    mars_zero_copy,
    perf_flags,
    system_readiness,
    tool_specs,
)

_NULL_F32 = ctypes.POINTER(ctypes.c_float)()
_NULL_I32 = ctypes.POINTER(ctypes.c_int32)()
_NULL_U64 = ctypes.POINTER(ctypes.c_uint64)()
_NULL_SURFEL = ctypes.POINTER(jsb.SurfelC)()
_NULL_NSTATS = ctypes.POINTER(jsb.NaniteStatsC)()
_NULL_SSA = ctypes.POINTER(jsb.SsaInstrC)()

_JUPITER_FLAGS = (
    "ANGELO_JUPITER_PHOTON_ADJOINT",
    "ANGELO_JUPITER_NRC",
    "ANGELO_JUPITER_GAUSSIAN_PROXY",
    "ANGELO_JUPITER_NANITE_DAG",
    "ANGELO_JUPITER_GEOM_JIT",
    "ANGELO_JUPITER_QUAD_RETOPO",
    "ANGELO_JUPITER_DIFF_XPBD",
    "ANGELO_JUPITER_GRAMMAR_RLVR",
    "ANGELO_JUPITER_WORLD_APVM",
    "ANGELO_JUPITER_SWARM_CRDT",
)

_MARS_FLAGS = (
    "ANGELO_MARS_CHRONOS",
    "ANGELO_MARS_MYCELIUM",
    "ANGELO_MARS_HYDRA",
    "ANGELO_MARS_RT_ORACLE",
    "ANGELO_MARS_ZERO_COPY",
    "ANGELO_MARS_AETHER_PREVIEW",
    "ANGELO_MARS_FORGE_JIT",
    "ANGELO_MARS_HYBRID_SOLID",
    "ANGELO_MARS_SILVA_GPU",
    "ANGELO_MARS_DIFF_LOOKDEV",
    "ANGELO_MARS_AUTO_SETTLE",
    "ANGELO_MARS_SPECULATIVE_3D",
    "ANGELO_MARS_VAULT",
    "ANGELO_MARS_INVERSE_APVM",
    "ANGELO_MARS_BIFROST",
)


def _to_list(obj):
    return obj.tolist() if hasattr(obj, "tolist") else obj


def _make_cube_mesh(size=1.4):
    h = 0.5 * size
    verts = [
        [-h, -h, -h], [h, -h, -h], [h, h, -h], [-h, h, -h],
        [-h, -h, h], [h, -h, h], [h, h, h], [-h, h, h],
    ]
    tris = [
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
    ]
    return verts, tris


def _make_sphere_mesh(stacks=10, slices=14, radius=1.0):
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


def _make_synthetic_pointcloud():
    pts = [(ix * 0.35, iy * 0.35, 0.0) for ix in range(-4, 5) for iy in range(-4, 5)]
    pts += [
        (ix * 0.12, iy * 0.12, iz * 0.12 + 0.25)
        for ix in range(3) for iy in range(3) for iz in range(3)
    ]
    return pts


def _validate_apvm_program(prog):
    clean, host_post = headless_fast_path.extract_host_post_actions(prog)
    # Program MUST also be cleanly JSON-serializable for MCP transport.
    encoded = json.dumps(clean)
    assert len(encoded) > 2
    if "programs" in clean:
        mode = clean.get("mode", "APPLY")
        total = 0
        for ch in clean["programs"]:
            tool_specs.validate_call("angelo_scene_program", {"mode": mode, "operations": ch["operations"]})
            total += len(ch["operations"])
        return total, host_post
    tool_specs.validate_call("angelo_scene_program", clean)
    return len(clean.get("operations") or ()), host_post


def _require_native_lib(testcase):
    lib = jsb.get_lib()
    caps = jsb.jupiter_capabilities()
    if lib is None or not (caps.get("render_ready") and caps.get("geom_ready")):
        testcase.skipTest("Native Jupiter silicon symbols unavailable (fallback mode)")
    return lib


# ==============================================================================
# PILLAR 1: C ABI NULL / BAD-ARG / OVERFLOW / TINY-BUF / DOUBLE-DESTROY FUZZING
# ==============================================================================


class TestJupiterCAbiFuzzingAndChaos(unittest.TestCase):
    """Direct C ABI fuzzing across all 24 native entry points (render + geom headers)."""

    def test_c_abi_photon_adjoint_eval_null_bad_args_and_nan(self):
        lib = _require_native_lib(self)
        p = (ctypes.c_float * 6)(0, 0, 0, 1, 0, 0)
        n = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        v = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        m = (ctypes.c_float * 2)(1.0, 1.0)
        t = (ctypes.c_float * 6)(0.4, 0.3, 0.2, 0.5, 0.4, 0.3)
        pr = (ctypes.c_float * 16)(0.5, 0.5, 0.5, 0.4, 0.0, 0, 0, 1, 2, 2, 2, 0.2, 0.2, 0.2, 1.0, 0.5)
        out = (ctypes.c_float * 6)()
        loss = ctypes.c_float(0.0)
        grads = (ctypes.c_float * 16)()

        # NULL required pointers and bad pixel counts must return < 0.
        self.assertLess(lib.angelo_jupiter_photon_adjoint_eval(_NULL_F32, n, v, m, t, 2, pr, 1, 42, out, ctypes.byref(loss), grads, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_eval(p, _NULL_F32, v, m, t, 2, pr, 1, 42, out, ctypes.byref(loss), grads, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_eval(p, n, _NULL_F32, m, t, 2, pr, 1, 42, out, ctypes.byref(loss), grads, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_eval(p, n, v, m, t, 2, _NULL_F32, 1, 42, out, ctypes.byref(loss), grads, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_eval(p, n, v, m, t, 0, pr, 1, 42, out, ctypes.byref(loss), grads, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_eval(p, n, v, m, t, -5, pr, 1, 42, out, ctypes.byref(loss), grads, 0), 0)

        # Optional NULL mask/target/outputs must succeed cleanly without segfault.
        rc_opt = lib.angelo_jupiter_photon_adjoint_eval(p, n, v, _NULL_F32, _NULL_F32, 2, pr, 0, 42, _NULL_F32, _NULL_F32, _NULL_F32, 3)
        self.assertGreaterEqual(rc_opt, 0)

        # NaN/Inf in G-buffer must not segfault across CPU & Metal backends.
        nan, inf = float("nan"), float("inf")
        p_nan = (ctypes.c_float * 6)(nan, inf, -inf, 0.0, 0.0, 0.0)
        n_nan = (ctypes.c_float * 6)(nan, 0.0, 1.0, 0.0, 0.0, 1.0)
        for be in (3, 1):
            rc = lib.angelo_jupiter_photon_adjoint_eval(p_nan, n_nan, v, m, t, 2, pr, 1, 42, out, ctypes.byref(loss), grads, be)
            self.assertIsInstance(rc, int)

    def test_c_abi_photon_adjoint_optimize_null_bad_args_and_nan_lr(self):
        lib = _require_native_lib(self)
        p = (ctypes.c_float * 6)(0, 0, 0, 1, 0, 0)
        n = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        v = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        m = (ctypes.c_float * 2)(1.0, 1.0)
        t = (ctypes.c_float * 6)(0.4, 0.3, 0.2, 0.5, 0.4, 0.3)
        pr = (ctypes.c_float * 16)(0.5, 0.5, 0.5, 0.4, 0.0, 0, 0, 1, 2, 2, 2, 0.2, 0.2, 0.2, 1.0, 0.5)
        l0, l1 = ctypes.c_float(0.0), ctypes.c_float(0.0)
        out = (ctypes.c_float * 6)()

        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(_NULL_F32, n, v, m, t, 2, pr, _NULL_I32, 5, 0.05, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(p, n, v, m, _NULL_F32, 2, pr, _NULL_I32, 5, 0.05, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(p, n, v, m, t, 2, _NULL_F32, _NULL_I32, 5, 0.05, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(p, n, v, m, t, 0, pr, _NULL_I32, 5, 0.05, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(p, n, v, m, t, 2, pr, _NULL_I32, -1, 0.05, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(p, n, v, m, t, 2, pr, _NULL_I32, 5, 0.0, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)
        self.assertLess(lib.angelo_jupiter_photon_adjoint_optimize(p, n, v, m, t, 2, pr, _NULL_I32, 5, -0.1, 1, 42, ctypes.byref(l0), ctypes.byref(l1), out, 0), 0)

        # NaN/Inf learning_rate MUST be rejected (< 0) and never corrupt inout_params with NaNs.
        for bad_lr in (float("nan"), float("inf"), float("-inf")):
            pr_copy = (ctypes.c_float * 16)(*pr)
            rc = lib.angelo_jupiter_photon_adjoint_optimize(
                p, n, v, m, t, 2, pr_copy, _NULL_I32, 2, bad_lr, 1, 42,
                ctypes.byref(l0), ctypes.byref(l1), out, 3,
            )
            self.assertLess(rc, 0, f"photon_adjoint_optimize accepted non-finite learning_rate={bad_lr} (rc={rc}, pr[0]={pr_copy[0]})")
            self.assertTrue(all(math.isfinite(x) for x in pr_copy), "inout_params poisoned with NaN/Inf")

    def test_c_abi_nrc_lifecycle_null_invalid_handles_double_destroy_and_nan_lr(self):
        lib = _require_native_lib(self)
        bmin, bmax = jsb._vec3((-1, -1, -1)), jsb._vec3((1, 1, 1))
        p = (ctypes.c_float * 6)(0, 0, 0, 0.5, 0.5, 0.5)
        d = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        n = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        t = (ctypes.c_float * 6)(0.5, 0.4, 0.3, 0.2, 0.6, 0.8)
        out = (ctypes.c_float * 6)()
        loss = ctypes.c_float(0.0)

        # Create NULL bounds.
        self.assertLessEqual(lib.angelo_jupiter_nrc_create(_NULL_F32, bmax, 4, 8, 16, 42), 0)
        self.assertLessEqual(lib.angelo_jupiter_nrc_create(bmin, _NULL_F32, 4, 8, 16, 42), 0)

        # Invalid handles across destroy/reset/train/query.
        for bad_h in (0, -1, 999999999):
            self.assertLess(lib.angelo_jupiter_nrc_destroy(bad_h), 0)
            self.assertLess(lib.angelo_jupiter_nrc_reset(bad_h, 42), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(bad_h, p, d, n, t, 2, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_query_batch(bad_h, p, d, n, 2, out, 0), 0)

        # Valid lifecycle + NULL args + double destroy + post-destroy use.
        h = lib.angelo_jupiter_nrc_create(bmin, bmax, 4, 8, 16, 42)
        self.assertGreater(h, 0)
        try:
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, _NULL_F32, d, n, t, 2, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, _NULL_F32, n, t, 2, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, d, _NULL_F32, t, 2, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, d, n, _NULL_F32, 2, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, d, n, t, 0, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, d, n, t, -3, 0.01, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, d, n, t, 2, 0.0, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_train_batch(h, p, d, n, t, 2, -0.5, ctypes.byref(loss), 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_query_batch(h, _NULL_F32, d, n, 2, out, 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_query_batch(h, p, d, n, 2, _NULL_F32, 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_query_batch(h, p, d, n, 0, out, 0), 0)
            self.assertLess(lib.angelo_jupiter_nrc_query_batch(h, p, d, n, -4, out, 0), 0)

            # Non-finite learning_rate MUST return < 0 and MUST NOT poison NRC weights with NaNs!
            for bad_lr in (float("nan"), float("inf")):
                rc_bad = lib.angelo_jupiter_nrc_train_batch(h, p, d, n, t, 2, bad_lr, ctypes.byref(loss), 3)
                self.assertLess(rc_bad, 0, f"nrc_train_batch accepted non-finite learning_rate={bad_lr} (rc={rc_bad})")
            rc_q = lib.angelo_jupiter_nrc_query_batch(h, p, d, n, 2, out, 3)
            self.assertGreaterEqual(rc_q, 0)
            self.assertTrue(all(math.isfinite(x) for x in out), f"NRC weights poisoned with NaN: {list(out)}")

            self.assertEqual(lib.angelo_jupiter_nrc_destroy(h), 0)
            # Double-destroy and post-destroy calls must fail cleanly without crash.
            self.assertLess(lib.angelo_jupiter_nrc_destroy(h), 0)
            self.assertLess(lib.angelo_jupiter_nrc_reset(h, 42), 0)
            self.assertLess(lib.angelo_jupiter_nrc_query_batch(h, p, d, n, 2, out, 0), 0)
            h = 0
        finally:
            if h > 0:
                lib.angelo_jupiter_nrc_destroy(h)

    def test_c_abi_restir_spatial_reuse_null_bad_dims_and_nan(self):
        lib = _require_native_lib(self)
        pos = (ctypes.c_float * 12)(0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0)
        nrm = (ctypes.c_float * 12)(0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1)
        crgb = (ctypes.c_float * 12)(*([0.4, 0.5, 0.6] * 4))
        cw = (ctypes.c_float * 4)(1.0, 1.0, 1.0, 1.0)
        orgb = (ctypes.c_float * 12)()
        ow = (ctypes.c_float * 4)()

        self.assertLess(lib.angelo_jupiter_restir_spatial_reuse(_NULL_F32, nrm, crgb, cw, 2, 2, 2, 4, 42, orgb, ow, 0), 0)
        self.assertLess(lib.angelo_jupiter_restir_spatial_reuse(pos, _NULL_F32, crgb, cw, 2, 2, 2, 4, 42, orgb, ow, 0), 0)
        self.assertLess(lib.angelo_jupiter_restir_spatial_reuse(pos, nrm, _NULL_F32, cw, 2, 2, 2, 4, 42, orgb, ow, 0), 0)
        self.assertLess(lib.angelo_jupiter_restir_spatial_reuse(pos, nrm, crgb, cw, 2, 2, 2, 4, 42, _NULL_F32, ow, 0), 0)
        self.assertLess(lib.angelo_jupiter_restir_spatial_reuse(pos, nrm, crgb, cw, 0, 2, 2, 4, 42, orgb, ow, 0), 0)
        self.assertLess(lib.angelo_jupiter_restir_spatial_reuse(pos, nrm, crgb, cw, 2, -1, 2, 4, 42, orgb, ow, 0), 0)

        # Optional NULL cand_weight/out_weight and negative radius/neighbors handled safely.
        rc_ok = lib.angelo_jupiter_restir_spatial_reuse(pos, nrm, crgb, _NULL_F32, 2, 2, -3, -2, 42, orgb, _NULL_F32, 0)
        self.assertGreaterEqual(rc_ok, 0)
        self.assertTrue(all(math.isfinite(x) for x in orgb))

    def test_c_abi_mesh_to_surfels_null_bad_counts_tiny_buf_and_oob_tris(self):
        lib = _require_native_lib(self)
        v = (ctypes.c_float * 9)(0, 0, 0, 1, 0, 0, 0, 1, 0)
        t = (ctypes.c_int32 * 3)(0, 1, 2)
        alb = jsb._vec3((0.7, 0.6, 0.5))
        out1 = (jsb.SurfelC * 1)()

        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(_NULL_F32, 3, t, 1, alb, 0.5, 0.0, 4, 42, out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 3, _NULL_I32, 1, alb, 0.5, 0.0, 4, 42, out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 3, t, 1, alb, 0.5, 0.0, 4, 42, _NULL_SURFEL, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 2, t, 1, alb, 0.5, 0.0, 4, 42, out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 3, t, 0, alb, 0.5, 0.0, 4, 42, out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 3, t, -1, alb, 0.5, 0.0, 4, 42, out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 3, t, 1, alb, 0.5, 0.0, 0, 42, out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_mesh_to_surfels(v, 3, t, 1, alb, 0.5, 0.0, 4, 42, out1, 0), 0)

        # Tiny output buffer max_surfels=1 bounds output strictly <= 1.
        nw = lib.angelo_jupiter_mesh_to_surfels(v, 3, t, 1, _NULL_F32, 0.5, 0.0, 500, 42, out1, 1)
        self.assertEqual(nw, 1)

        # Out-of-range triangle indices must not segfault.
        t_oob_all = (ctypes.c_int32 * 6)(-1, 0, 1, 999999, 0, 1)
        self.assertEqual(lib.angelo_jupiter_mesh_to_surfels(v, 3, t_oob_all, 2, alb, 0.5, 0.0, 8, 42, out1, 1), 0)
        t_oob_mix = (ctypes.c_int32 * 6)(999999, 0, 1, 0, 1, 2)
        out8 = (jsb.SurfelC * 8)()
        rc_mix = lib.angelo_jupiter_mesh_to_surfels(v, 3, t_oob_mix, 2, alb, 0.5, 0.0, 8, 42, out8, 8)
        self.assertGreaterEqual(rc_mix, 0)
        self.assertLessEqual(rc_mix, 8)

    def test_c_abi_splat_lod_render_and_sdf_null_tiny_buf_and_nan(self):
        lib = _require_native_lib(self)
        s_in = (jsb.SurfelC * 16)()
        for i in range(16):
            s_in[i].pos[:] = (0.1 * i, 0.0, 0.0)
            s_in[i].normal[:] = (0.0, -1.0, 0.0)
            s_in[i].scale[:] = (0.15, 0.15)
            s_in[i].albedo[:] = (0.6, 0.5, 0.4)
            s_in[i].roughness, s_in[i].opacity, s_in[i].area = 0.5, 1.0, 0.05
        s_out1 = (jsb.SurfelC * 1)()
        cam = jsb._vec3((0, -3, 0))
        fwd, right, up = jsb._vec3((0, 1, 0)), jsb._vec3((1, 0, 0)), jsb._vec3((0, 0, 1))
        ld, lrgb, ergb = jsb._vec3((0, -1, 1)), jsb._vec3((2, 2, 2)), jsb._vec3((0.2, 0.2, 0.2))
        rgb = (ctypes.c_float * (16 * 16 * 3))()
        dep = (ctypes.c_float * (16 * 16))()

        # splat_lod_cut NULL / bad args / tiny buffer max_out=1.
        self.assertLess(lib.angelo_jupiter_splat_lod_cut(_NULL_SURFEL, 16, cam, 1.0, 4, s_out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_splat_lod_cut(s_in, 16, cam, 1.0, 4, _NULL_SURFEL, 1), 0)
        self.assertLess(lib.angelo_jupiter_splat_lod_cut(s_in, -1, cam, 1.0, 4, s_out1, 1), 0)
        self.assertLess(lib.angelo_jupiter_splat_lod_cut(s_in, 16, cam, 1.0, 4, s_out1, 0), 0)
        self.assertEqual(lib.angelo_jupiter_splat_lod_cut(s_in, 0, cam, 1.0, 4, s_out1, 1), 0)
        n_lod = lib.angelo_jupiter_splat_lod_cut(s_in, 16, cam, 1.5, 8, s_out1, 1)
        self.assertEqual(n_lod, 1)

        # splat_render NULL / bad dims / NULL surfels with num_surfels=10 / mixed NaN surfels.
        self.assertLess(lib.angelo_jupiter_splat_render(s_in, 16, _NULL_F32, fwd, right, up, 0.5, 0.5, ld, lrgb, ergb, 16, 16, rgb, dep, 0), 0)
        self.assertLess(lib.angelo_jupiter_splat_render(s_in, 16, cam, fwd, right, up, 0.5, 0.5, ld, lrgb, ergb, 16, 16, _NULL_F32, dep, 0), 0)
        self.assertLess(lib.angelo_jupiter_splat_render(s_in, -1, cam, fwd, right, up, 0.5, 0.5, ld, lrgb, ergb, 16, 16, rgb, dep, 0), 0)
        self.assertLess(lib.angelo_jupiter_splat_render(s_in, 16, cam, fwd, right, up, 0.5, 0.5, ld, lrgb, ergb, 0, 16, rgb, dep, 0), 0)
        self.assertGreaterEqual(lib.angelo_jupiter_splat_render(_NULL_SURFEL, 10, cam, fwd, right, up, 0.5, 0.5, ld, lrgb, ergb, 16, 16, rgb, _NULL_F32, 0), 0)

        nan = float("nan")
        s_nan = (jsb.SurfelC * 64)()
        for i in range(64):
            s_nan[i] = s_in[i % 16]
            if i % 3 == 0:
                s_nan[i].pos[:] = (nan, nan, nan)
        for be in (3, 1):
            rc = lib.angelo_jupiter_splat_render(s_nan, 64, cam, fwd, right, up, 0.5, 0.5, ld, lrgb, ergb, 16, 16, rgb, dep, be)
            self.assertGreaterEqual(rc, 0)
            self.assertTrue(all(math.isfinite(x) for x in rgb))

        # surfels_to_sdf NULL / bad dims / NaN surfels.
        bmin, bmax = jsb._vec3((-1, -1, -1)), jsb._vec3((1, 1, 1))
        fld = (ctypes.c_float * (4 * 4 * 4))()
        self.assertLess(lib.angelo_jupiter_surfels_to_sdf(s_in, 16, _NULL_F32, bmax, 4, 4, 4, fld, 0), 0)
        self.assertLess(lib.angelo_jupiter_surfels_to_sdf(s_in, 16, bmin, bmax, 4, 4, 4, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_surfels_to_sdf(s_in, 16, bmin, bmax, 1, 4, 4, fld, 0), 0)
        self.assertLess(lib.angelo_jupiter_surfels_to_sdf(s_in, -1, bmin, bmax, 4, 4, 4, fld, 0), 0)
        self.assertGreaterEqual(lib.angelo_jupiter_surfels_to_sdf(s_nan, 64, bmin, bmax, 4, 4, 4, fld, 0), 0)
        self.assertTrue(all(math.isfinite(x) for x in fld))

    def test_c_abi_nanite_null_invalid_handles_tiny_buf_double_destroy_and_nan_fov(self):
        lib = _require_native_lib(self)
        verts, tris = _make_cube_mesh()
        vf = (ctypes.c_float * (len(verts) * 3))(*[c for p in verts for c in p])
        ti = (ctypes.c_int32 * (len(tris) * 3))(*[i for tri in tris for i in tri])
        st = jsb.NaniteStatsC()

        self.assertLessEqual(lib.angelo_jupiter_nanite_build_dag(_NULL_F32, 8, ti, 12, 8, ctypes.byref(st)), 0)
        self.assertLessEqual(lib.angelo_jupiter_nanite_build_dag(vf, 8, _NULL_I32, 12, 8, ctypes.byref(st)), 0)
        self.assertLessEqual(lib.angelo_jupiter_nanite_build_dag(vf, 2, ti, 12, 8, ctypes.byref(st)), 0)
        self.assertLessEqual(lib.angelo_jupiter_nanite_build_dag(vf, 8, ti, 0, 8, ctypes.byref(st)), 0)
        ti_oob = (ctypes.c_int32 * 6)(-1, 0, 1, 999999, 0, 1)
        self.assertLessEqual(lib.angelo_jupiter_nanite_build_dag(vf, 8, ti_oob, 2, 8, ctypes.byref(st)), 0)

        for bad_h in (0, -1, 999999999):
            self.assertLess(lib.angelo_jupiter_nanite_destroy(bad_h), 0)

        h = lib.angelo_jupiter_nanite_build_dag(vf, 8, ti, 12, 8, _NULL_NSTATS)
        self.assertGreater(h, 0)
        try:
            cam, fwd, right, up = jsb._vec3((0, -5, 0)), jsb._vec3((0, 1, 0)), jsb._vec3((1, 0, 0)), jsb._vec3((0, 0, 1))
            ov1 = (ctypes.c_float * 3)()
            ot1 = (ctypes.c_int32 * 3)()
            nv, nt, ac = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0)

            self.assertLess(lib.angelo_jupiter_nanite_select_cut(h, _NULL_F32, fwd, right, up, 0.5, 0.5, 1080, 1.0, 1, 1, ov1, ot1, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0), 0)
            self.assertLess(lib.angelo_jupiter_nanite_select_cut(h, cam, fwd, right, up, 0.0, 0.5, 1080, 1.0, 1, 1, ov1, ot1, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0), 0)
            self.assertLess(lib.angelo_jupiter_nanite_select_cut(h, cam, fwd, right, up, 0.5, 0.5, 0, 1.0, 1, 1, ov1, ot1, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0), 0)
            self.assertLess(lib.angelo_jupiter_nanite_select_cut(999999999, cam, fwd, right, up, 0.5, 0.5, 1080, 1.0, 1, 1, ov1, ot1, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0), 0)

            # Tiny output buffers (max_out_verts=1, max_out_tris=1) MUST NEVER overflow or silently truncate!
            rc_tiny = lib.angelo_jupiter_nanite_select_cut(
                h, cam, fwd, right, up, 0.5, 0.5, 1080, 1.0, 1, 1, ov1, ot1,
                ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0,
            )
            self.assertEqual(rc_tiny, -4, f"Expected -4 (insufficient buffer capacity), got {rc_tiny}")
            self.assertGreater(nv.value, 1)
            self.assertGreater(nt.value, 1)

            # NaN FOV MUST return < 0 rather than succeeding with undefined frustum math!
            rc_nan = lib.angelo_jupiter_nanite_select_cut(
                h, cam, fwd, right, up, float("nan"), float("nan"), 1080, 1.0, 1, 1,
                ov1, ot1, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0,
            )
            self.assertLess(rc_nan, 0, f"nanite_select_cut accepted NaN tan_half_fov (rc={rc_nan})")

            self.assertEqual(lib.angelo_jupiter_nanite_destroy(h), 0)
            self.assertLess(lib.angelo_jupiter_nanite_destroy(h), 0)
            self.assertLess(lib.angelo_jupiter_nanite_select_cut(h, cam, fwd, right, up, 0.5, 0.5, 1080, 1.0, 1, 1, ov1, ot1, ctypes.byref(nv), ctypes.byref(nt), ctypes.byref(ac), 0), 0)
            h = 0
        finally:
            if h > 0:
                lib.angelo_jupiter_nanite_destroy(h)

    def test_c_abi_geom_jit_null_bad_ssa_overflow_double_release_and_stats(self):
        lib = _require_native_lib(self)
        bu, ch = ctypes.c_int32(0), ctypes.c_int32(0)
        ok_ins = (jsb.SsaInstrC * 1)(jsb.SsaInstrC(0, 6, 0, 0, 0, 1.0))

        # Invalid compile arguments.
        self.assertLessEqual(lib.angelo_jupiter_jit_compile(_NULL_SSA, 1, 0, 1, 6, 0, ctypes.byref(bu), ctypes.byref(ch)), 0)
        self.assertLessEqual(lib.angelo_jupiter_jit_compile(ok_ins, 0, 0, 1, 6, 0, ctypes.byref(bu), ctypes.byref(ch)), 0)
        self.assertLessEqual(lib.angelo_jupiter_jit_compile(ok_ins, -1, 0, 1, 6, 0, ctypes.byref(bu), ctypes.byref(ch)), 0)
        self.assertLessEqual(lib.angelo_jupiter_jit_compile(ok_ins, 1, 99, 1, 6, 0, ctypes.byref(bu), ctypes.byref(ch)), 0)
        self.assertLessEqual(lib.angelo_jupiter_jit_compile(ok_ins, 1, 0, -1, 6, 0, ctypes.byref(bu), ctypes.byref(ch)), 0)

        # Register OOB, invalid opcodes, non-finite immediates, and >256 instruction overflow.
        for bad_arr, n_ins in (
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(0, 99, 0, 0, 0, 1.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(0, -1, 0, 0, 0, 1.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(10, 6, 64, 0, 0, 0.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(10, 6, 0, -2, 0, 0.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(14, 6, 0, 1, 70, 0.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(999, 6, 0, 0, 0, 0.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(-7, 6, 0, 0, 0, 0.0)), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(0, 6, 0, 0, 0, float("nan"))), 1),
            ((jsb.SsaInstrC * 1)(jsb.SsaInstrC(0, 6, 0, 0, 0, float("inf"))), 1),
            ((jsb.SsaInstrC * 300)(*[jsb.SsaInstrC(0, 6, 0, 0, 0, 1.0) for _ in range(300)]), 300),
        ):
            self.assertLessEqual(lib.angelo_jupiter_jit_compile(bad_arr, n_ins, 0, 1, 6, 0, ctypes.byref(bu), ctypes.byref(ch)), 0)

        # jit_stats tolerates all-NULL and non-NULL pointers.
        lib.angelo_jupiter_jit_stats(_NULL_I32, _NULL_I32, _NULL_I32, _NULL_I32)
        ck, chi, mj, nj = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_int32(0)
        lib.angelo_jupiter_jit_stats(ctypes.byref(ck), ctypes.byref(chi), ctypes.byref(mj), ctypes.byref(nj))
        self.assertGreaterEqual(ck.value, 0)

        # Invalid release & eval handles + double-release + NaN input points -> finite output.
        for bad_h in (0, -1, 999999999):
            self.assertLess(lib.angelo_jupiter_jit_release(bad_h), 0)
            out3 = (ctypes.c_float * 3)()
            self.assertLess(lib.angelo_jupiter_jit_eval(bad_h, _NULL_F32, 1, 1, 0, 1, 0, 1, out3), 0)

        h = lib.angelo_jupiter_jit_compile(ok_ins, 1, 2, 3, 6, 0, _NULL_I32, _NULL_I32)
        self.assertGreater(h, 0)
        try:
            out3 = (ctypes.c_float * 3)()
            self.assertLess(lib.angelo_jupiter_jit_eval(h, _NULL_F32, 1, 1, 0, 1, 0, 1, _NULL_F32), 0)
            self.assertLess(lib.angelo_jupiter_jit_eval(h, _NULL_F32, 0, 1, 0, 1, 0, 1, out3), 0)
            self.assertLess(lib.angelo_jupiter_jit_eval(h, _NULL_F32, 1, -2, 0, 1, 0, 1, out3), 0)
            self.assertLess(lib.angelo_jupiter_jit_eval(h, _NULL_F32, 10000, 10000, 0, 1, 0, 1, out3), 0)
            nan_in = (ctypes.c_float * 3)(float("nan"), float("inf"), float("-inf"))
            self.assertGreaterEqual(lib.angelo_jupiter_jit_eval(h, nan_in, 1, 1, 0, 1, 0, 1, out3), 0)
            self.assertTrue(all(math.isfinite(x) for x in out3))
            self.assertEqual(lib.angelo_jupiter_jit_release(h), 0)
            self.assertLess(lib.angelo_jupiter_jit_release(h), 0)
            self.assertLess(lib.angelo_jupiter_jit_eval(h, _NULL_F32, 1, 1, 0, 1, 0, 1, out3), 0)
            h = 0
        finally:
            if h > 0:
                lib.angelo_jupiter_jit_release(h)

    def test_c_abi_retopo_field_quad_null_tiny_buf_oob_tris_and_nan(self):
        lib = _require_native_lib(self)
        v = (ctypes.c_float * 12)(0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0)
        t = (ctypes.c_int32 * 6)(0, 1, 2, 1, 3, 2)
        ov = (ctypes.c_float * 12)()
        oq = (ctypes.c_int32 * 4)()
        nv, nq, mq = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_float(0.0)

        self.assertLess(lib.angelo_jupiter_retopo_field_quad(_NULL_F32, 4, t, 2, 0.5, 35.0, 2, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0), 0)
        self.assertLess(lib.angelo_jupiter_retopo_field_quad(v, 4, _NULL_I32, 2, 0.5, 35.0, 2, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0), 0)
        self.assertLess(lib.angelo_jupiter_retopo_field_quad(v, 2, t, 2, 0.5, 35.0, 2, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0), 0)
        self.assertLess(lib.angelo_jupiter_retopo_field_quad(v, 4, t, 0, 0.5, 35.0, 2, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0), 0)
        # Tiny output buffer max_out_verts=1 -> must return < 0!
        self.assertLess(lib.angelo_jupiter_retopo_field_quad(v, 4, t, 2, 0.5, 35.0, 2, 1, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0), 0)
        # Minimal valid output buffer max_out_verts=4, max_out_quads=1 -> bounded cleanly!
        rc_b = lib.angelo_jupiter_retopo_field_quad(v, 4, t, 2, 0.5, 35.0, 2, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0)
        self.assertGreaterEqual(rc_b, 0)
        self.assertLessEqual(nv.value, 4)
        self.assertLessEqual(nq.value, 1)
        # All-OOB tris must fail cleanly without segfault.
        t_oob = (ctypes.c_int32 * 6)(-1, 0, 1, 9999, 0, 1)
        self.assertLess(lib.angelo_jupiter_retopo_field_quad(v, 4, t_oob, 2, 0.5, 35.0, 2, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0), 0)

    def test_c_abi_uv_abfpp_null_bad_counts_oob_tris_and_nan(self):
        lib = _require_native_lib(self)
        v = (ctypes.c_float * 12)(0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0)
        t = (ctypes.c_int32 * 6)(0, 1, 2, 1, 3, 2)
        uv = (ctypes.c_float * 8)()
        me, ad = ctypes.c_float(0.0), ctypes.c_float(0.0)

        self.assertLess(lib.angelo_jupiter_uv_abfpp(_NULL_F32, 4, t, 2, 5, uv, ctypes.byref(me), ctypes.byref(ad)), 0)
        self.assertLess(lib.angelo_jupiter_uv_abfpp(v, 4, _NULL_I32, 2, 5, uv, ctypes.byref(me), ctypes.byref(ad)), 0)
        self.assertLess(lib.angelo_jupiter_uv_abfpp(v, 4, t, 2, 5, _NULL_F32, ctypes.byref(me), ctypes.byref(ad)), 0)
        self.assertLess(lib.angelo_jupiter_uv_abfpp(v, 2, t, 2, 5, uv, ctypes.byref(me), ctypes.byref(ad)), 0)
        self.assertLess(lib.angelo_jupiter_uv_abfpp(v, 4, t, 0, 5, uv, ctypes.byref(me), ctypes.byref(ad)), 0)
        t_oob = (ctypes.c_int32 * 6)(-1, 0, 1, 9999, 0, 1)
        self.assertLess(lib.angelo_jupiter_uv_abfpp(v, 4, t_oob, 2, 5, uv, ctypes.byref(me), ctypes.byref(ad)), 0)
        # NaN vertices must never segfault or emit non-finite UVs.
        v_nan = (ctypes.c_float * 12)(float("nan"), 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0)
        rc_n = lib.angelo_jupiter_uv_abfpp(v_nan, 4, t, 2, 5, uv, _NULL_F32, _NULL_F32)
        self.assertIsInstance(rc_n, int)
        self.assertTrue(all(math.isfinite(x) for x in uv))

    def test_c_abi_diff_xpbd_null_bad_args_oob_edges_and_nan_dt(self):
        lib = _require_native_lib(self)
        p = (ctypes.c_float * 6)(0, 0, 1, 1, 0, 1)
        im = (ctypes.c_float * 2)(0.0, 1.0)
        e = (ctypes.c_int32 * 2)(0, 1)
        rl = (ctypes.c_float * 1)(1.0)
        out = (ctypes.c_float * 6)()

        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(_NULL_F32, im, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, _NULL_F32, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, 2, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 0, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, _NULL_I32, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e, _NULL_F32, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.0, 4, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 0, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)
        self.assertLess(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, 0.016, 4, -1, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 0), 0)

        # Out-of-range edges + self-loop skipped safely on BOTH CPU adjoint and Metal forward!
        e_oob = (ctypes.c_int32 * 6)(-1, 1, 0, 999999, 0, 0)
        rl3 = (ctypes.c_float * 3)(1.0, 1.0, 1.0)
        g_comp = ctypes.c_float(0.0)
        g_pos = (ctypes.c_float * 6)()
        g_rl = (ctypes.c_float * 3)()
        self.assertGreaterEqual(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e_oob, rl3, 3, 1e-4, -9.81, 0.0, 0.02, 0.016, 2, 2, p, _NULL_F32, out, _NULL_F32, ctypes.byref(g_comp), g_pos, g_rl, 3), 0)
        self.assertGreaterEqual(lib.angelo_jupiter_diff_xpbd_step_adjoint(p, im, 2, e_oob, rl3, 3, 1e-4, -9.81, 0.0, 0.02, 0.016, 2, 2, _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 1), 0)

        # Non-finite dt MUST be rejected (< 0) instead of writing NaNs into out_final_pos_xyz!
        for bad_dt in (float("nan"), float("inf")):
            rc_dt = lib.angelo_jupiter_diff_xpbd_step_adjoint(
                p, im, 2, e, rl, 1, 1e-4, -9.81, 0.0, 0.02, bad_dt, 2, 2,
                _NULL_F32, _NULL_F32, out, _NULL_F32, _NULL_F32, _NULL_F32, _NULL_F32, 3,
            )
            self.assertLess(rc_dt, 0, f"diff_xpbd_step_adjoint accepted non-finite dt={bad_dt} (rc={rc_dt}, out={list(out)})")

    def test_c_abi_grammar_apply_bitmask_null_bad_counts_and_short_bitset(self):
        lib = _require_native_lib(self)
        lg = (ctypes.c_float * 128)(*[1.0] * 128)
        bs = (ctypes.c_uint64 * 1)(0x5)  # allow tokens 0 and 2 only

        self.assertLess(lib.angelo_jupiter_grammar_apply_bitmask(lg, -1, bs, 1), 0)
        self.assertLess(lib.angelo_jupiter_grammar_apply_bitmask(lg, 128, bs, -1), 0)
        self.assertLess(lib.angelo_jupiter_grammar_apply_bitmask(_NULL_F32, 128, bs, 1), 0)
        self.assertLess(lib.angelo_jupiter_grammar_apply_bitmask(lg, 128, _NULL_U64, 1), 0)
        self.assertEqual(lib.angelo_jupiter_grammar_apply_bitmask(_NULL_F32, 0, _NULL_U64, 0), 0)

        # Short bitset (1 word for 128 logits) cleanly masks word 1 to -1e30f!
        allowed = lib.angelo_jupiter_grammar_apply_bitmask(lg, 128, bs, 1)
        self.assertEqual(allowed, 2)
        self.assertEqual(lg[0], 1.0)
        self.assertEqual(lg[2], 1.0)
        self.assertLess(lg[1], -1e20)
        self.assertLess(lg[127], -1e20)

        # Parallel path (vocab_size >= 65536).
        big_n = 70000
        big_lg = (ctypes.c_float * big_n)(*[0.5] * big_n)
        big_bs = (ctypes.c_uint64 * 1)(0x3)
        self.assertEqual(lib.angelo_jupiter_grammar_apply_bitmask(big_lg, big_n, big_bs, 1), 2)
        self.assertEqual(big_lg[0], 0.5)
        self.assertLess(big_lg[69999], -1e20)

    def test_c_abi_pointcloud_segment_null_bad_counts_and_nan_inf(self):
        lib = _require_native_lib(self)
        nan, inf = float("nan"), float("inf")
        pts = (ctypes.c_float * 30)(
            nan, 0, 0, inf, 0, 0, -inf, 0, 0, 1e35, 0, 0,
            0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0, 0, 0, 2, 0.05, 0, 2,
        )
        lbl = (ctypes.c_int32 * 10)()
        pl = (ctypes.c_float * 4)()

        self.assertLess(lib.angelo_jupiter_pointcloud_segment(_NULL_F32, 10, 0.05, 0.3, 2, 42, lbl, pl), 0)
        self.assertLess(lib.angelo_jupiter_pointcloud_segment(pts, 10, 0.05, 0.3, 2, 42, _NULL_I32, pl), 0)
        self.assertLess(lib.angelo_jupiter_pointcloud_segment(pts, -1, 0.05, 0.3, 2, 42, lbl, pl), 0)
        self.assertEqual(lib.angelo_jupiter_pointcloud_segment(pts, 0, 0.05, 0.3, 2, 42, lbl, _NULL_F32), 0)

        k = lib.angelo_jupiter_pointcloud_segment(pts, 10, -1.0, -1.0, -5, 42, lbl, pl)
        self.assertGreaterEqual(k, 0)
        self.assertTrue(all(math.isfinite(x) for x in pl))


# ==============================================================================
# PILLAR 2: MULTI-THREADED CONCURRENCY & RACE-CONDITION TORTURE
# ==============================================================================


class TestJupiterConcurrencyAndDeterminism(unittest.TestCase):
    """8-thread concurrent torture across all 6 native+Python Jupiter domains."""

    def test_multithread_8x_all_six_domains_interleaved_torture(self):
        gb = j01.synthesize_sphere_gbuffer(res=14)
        gt = j01.dict_to_params({"albedo": (0.72, 0.28, 0.18), "roughness": 0.35})
        tgt = j01.eval_photon_adjoint(gb, gt)["rendered_rgb"]
        verts, tris = _make_sphere_mesh(stacks=8, slices=12)
        cloth = j07.build_cloth_grid(nx=5, ny=5)

        def _worker(tid):
            ops_out = []
            for it in range(6):
                # 1. NRC create/train/query/reset/destroy
                with j02.NeuralRadianceCache(num_levels=4, hashmap_size_log2=8, hidden_dim=16, seed=tid * 100 + it) as nrc:
                    pts = [[(k % 4) * 0.25, (k // 4) * 0.25, 0.1] for k in range(16)]
                    dirs = [[0.0, 0.0, 1.0]] * 16
                    rgb = [[0.4, 0.5, 0.6]] * 16
                    tr = nrc.train_batch(pts, dirs, dirs, rgb, lr=0.02)
                    qr = nrc.query_batch(pts, dirs, dirs)
                    nrc.reset(seed=tid * 100 + it + 7)
                    qr2 = nrc.query_batch(pts, dirs, dirs)
                    assert math.isfinite(tr["loss"])
                    for row in _to_list(qr["rgb"]) + _to_list(qr2["rgb"]):
                        assert all(math.isfinite(c) for c in row)
                # 2. NaniteClusterDAG build/select_cut/destroy
                with j04.build_nanite_dag(verts, tris, max_cluster_tris=32) as dag:
                    cut = dag.select_view_cut((0.0, -5.0, 1.5), (0.0, 0.0, 0.0), pixel_error_threshold=1.5)
                    assert cut["num_tris"] > 0
                # 3. GeomJIT live Metal MSL / SIMD compile/eval/release
                expr = f"0.15*sin(u*{1 + (it % 3)}) + 0.1*cos(v*{1 + (tid % 2)})"
                with j05.compile_geom_kernel("u", "v", expr, backend="AUTO") as kern:
                    gv = kern.eval_grid(16, 16, 0.0, 3.14, 0.0, 3.14)
                    assert len(gv) == 256 and all(math.isfinite(c) for p in gv for c in p)
                # 4. PHOTON-ADJOINT eval + optimize
                ev = j01.eval_photon_adjoint(gb, gt, tgt, spp=1)
                sol = j01.solve_adjoint_lookdev(gb, tgt, steps=4, lr=0.05)
                assert math.isfinite(ev["loss"]) and math.isfinite(sol["final_loss"])
                # 5. DIFF-XPBD forward + adjoint
                xp = j07.eval_diff_xpbd(
                    cloth["init_pos"], cloth["inv_mass"], cloth["edges"], cloth["rest_lengths"],
                    substeps=4, solver_iters=2, target_pos=cloth["init_pos"],
                )
                assert math.isfinite(xp["loss"]) and math.isfinite(xp["grad_compliance"])
                assert all(math.isfinite(c) for p in xp["final_pos"] for c in p)
                # 6. SWARM-CRDT concurrent op generation
                rep = j10.SwarmSceneCRDT(f"w{tid}_{it}")
                oid = f"Prop_{tid}_{it}"
                rep.create_object(oid, props={"location": [float(tid), float(it), 0.0]})
                rep.set_prop(oid, "roughness", 0.2 + 0.05 * it)
                ops_out.extend(rep.export_ops())
            return ops_out

        all_ops = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(_worker, tid) for tid in range(8)]
            for f in concurrent.futures.as_completed(futs):
                all_ops.extend(f.result())

        self.assertGreaterEqual(len(all_ops), 96)
        hashes = set()
        for seed in range(8):
            shuffled = list(all_ops)
            random.Random(seed).shuffle(shuffled)
            merged = j10.SwarmSceneCRDT(f"merger_{seed}")
            merged.merge(shuffled)
            self.assertTrue(merged.verify_acyclic())
            hashes.add(merged.state_hash())
        self.assertEqual(len(hashes), 1, "Out-of-order CRDT merges diverged across 8 shuffles")

    def test_multithread_geom_jit_cache_contention_and_pso_lifecycle(self):
        # Golden single-threaded reference for shared kernel.
        shared_expr = "0.25*sin(u*2.0) + 0.15*cos(v*3.0)"
        with j05.compile_geom_kernel("u", "v", shared_expr, backend="AUTO") as ref_k:
            golden = ref_k.eval_grid(64, 64, 0.0, 3.14159, 0.0, 3.14159)

        def _hammer(tid):
            for it in range(10):
                # Alternate shared kernel (cache hit contention) and unique kernel (compile + release).
                if it % 2 == 0:
                    with j05.compile_geom_kernel("u", "v", shared_expr, backend="AUTO") as k:
                        got = k.eval_grid(64, 64, 0.0, 3.14159, 0.0, 3.14159)
                        for a, b in zip(got[::64], golden[::64]):
                            for c in range(3):
                                assert abs(a[c] - b[c]) < 1e-5
                else:
                    uniq = f"0.1*sin(u*{tid + 1}.{it}) + 0.05*cos(v*{it + 1})"
                    with j05.compile_geom_kernel("u", "v", uniq, backend="AUTO") as k:
                        got = k.eval_grid(16, 16, 0.0, 2.0, 0.0, 2.0)
                        assert len(got) == 256 and all(math.isfinite(c) for p in got for c in p)
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            results = [f.result() for f in [ex.submit(_hammer, i) for i in range(8)]]
        self.assertEqual(results, [True] * 8)

    def test_multithread_nrc_concurrent_instances_and_deterministic_parity(self):
        pts = [[(k % 8) * 0.25 - 0.8, (k // 8) * 0.25 - 0.8, 0.1] for k in range(64)]
        dirs = [[0.0, 0.0, 1.0]] * 64
        tgt = [[0.3 + 0.005 * k, 0.4, 0.5 - 0.003 * k] for k in range(64)]

        def _run_seed():
            with j02.NeuralRadianceCache(num_levels=4, hashmap_size_log2=8, hidden_dim=16, seed=777) as nrc:
                for _ in range(3):
                    nrc.train_batch(pts, dirs, dirs, tgt, lr=0.02)
                q = nrc.query_batch(pts, dirs, dirs)
                return _to_list(q["rgb"])

        ref = _run_seed()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            outs = [f.result() for f in [ex.submit(_run_seed) for _ in range(8)]]
        for out in outs:
            for r_row, o_row in zip(ref, out):
                for c in range(3):
                    self.assertTrue(math.isfinite(o_row[c]))
                    self.assertAlmostEqual(o_row[c], r_row[c], places=4)

    def test_multithread_nanite_and_splat_render_contention(self):
        verts, tris = _make_sphere_mesh(stacks=10, slices=14)
        cloud = j03.compile_mesh_to_surfels(verts, tris, target_surfels=256, seed=42)
        ref_ren = _to_list(j03.render_relightable_surfels(cloud, (0, -4, 1), (0, 0, 0), width=32, height=32)["rgb"])

        def _worker(tid):
            for _ in range(4):
                with j04.build_nanite_dag(verts, tris, max_cluster_tris=32) as dag:
                    cut = dag.select_view_cut((0.0, -5.0, 1.0), (0.0, 0.0, 0.0), pixel_error_threshold=1.5)
                    assert cut["num_tris"] > 0
                lod = j03.select_hierarchical_lod(cloud, (0, -4, 1), target_budget=64)
                assert 0 < lod.count <= 64
                ren = j03.render_relightable_surfels(cloud, (0, -4, 1), (0, 0, 0), width=32, height=32)
                arr = _to_list(ren["rgb"])
                assert abs(arr[16][16][0] - ref_ren[16][16][0]) < 1e-4
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            self.assertEqual([f.result() for f in [ex.submit(_worker, i) for i in range(8)]], [True] * 8)

    def test_multithread_photon_adjoint_and_diff_xpbd_deterministic_parity(self):
        gb = j01.synthesize_sphere_gbuffer(res=20)
        gt = j01.dict_to_params({"albedo": (0.8, 0.25, 0.15), "roughness": 0.3})
        tgt = j01.eval_photon_adjoint(gb, gt)["rendered_rgb"]
        p0 = j01.dict_to_params({"albedo": (0.3, 0.6, 0.5), "roughness": 0.7})
        ref_ev = j01.eval_photon_adjoint(gb, p0, tgt, spp=1)
        cloth = j07.build_cloth_grid(nx=6, ny=6)
        ref_xp = j07.eval_diff_xpbd(
            cloth["init_pos"], cloth["inv_mass"], cloth["edges"], cloth["rest_lengths"],
            substeps=4, solver_iters=2, target_pos=cloth["init_pos"],
        )

        def _worker(_tid):
            for _ in range(5):
                ev = j01.eval_photon_adjoint(gb, p0, tgt, spp=1)
                assert abs(ev["loss"] - ref_ev["loss"]) < 1e-5
                xp_adj = j07.eval_diff_xpbd(
                    cloth["init_pos"], cloth["inv_mass"], cloth["edges"], cloth["rest_lengths"],
                    substeps=4, solver_iters=2, target_pos=cloth["init_pos"],
                )
                assert abs(xp_adj["loss"] - ref_xp["loss"]) < 1e-5
                assert abs(xp_adj["grad_compliance"] - ref_xp["grad_compliance"]) < 1e-4
                xp_fwd = j07.eval_diff_xpbd(
                    cloth["init_pos"], cloth["inv_mass"], cloth["edges"], cloth["rest_lengths"],
                    substeps=4, solver_iters=2,
                )
                assert all(math.isfinite(c) for p in xp_fwd["final_pos"] for c in p)
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            self.assertEqual([f.result() for f in [ex.submit(_worker, i) for i in range(8)]], [True] * 8)

    def test_multithread_swarm_crdt_concurrent_tree_moves_and_cycle_torture(self):
        nodes = [f"Node_{i}" for i in range(8)]

        def _agent(tid):
            r = j10.SwarmSceneCRDT(f"agent_{tid}")
            for i, nid in enumerate(nodes):
                if i % 8 == tid:
                    r.create_object(nid, props={"location": [float(i), 0.0, 0.0]})
            # Deliberate conflicting cyclic moves across agents!
            r.move(nodes[tid], nodes[(tid + 1) % 8])
            r.move(nodes[(tid + 1) % 8], nodes[tid])
            r.set_prop(nodes[tid % 8], f"field_{tid}", tid * 0.1)
            r.add_span(nodes[tid % 8], "modifier", 0.0, 10.0, {"type": "BEVEL", "width": 0.02 * (tid + 1)})
            return r.export_ops()

        all_ops = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for f in [ex.submit(_agent, i) for i in range(8)]:
                all_ops.extend(f.result())

        hashes = set()
        for perm in range(10):
            seq = list(all_ops)
            random.Random(perm + 1000).shuffle(seq)
            m = j10.SwarmSceneCRDT(f"conv_{perm}")
            m.merge(seq)
            self.assertTrue(m.verify_acyclic(), f"Cycle detected on permutation {perm}")
            hashes.add(m.state_hash())
            if perm == 0:
                ops = m.compile_to_apvm_ops()
                tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": ops})
        self.assertEqual(len(hashes), 1)

    def test_native_vs_python_fallback_numerical_parity(self):
        gb = j01.synthesize_sphere_gbuffer(res=12)
        gt = j01.dict_to_params({"albedo": (0.75, 0.3, 0.2), "roughness": 0.4})
        tgt = j01.eval_photon_adjoint(gb, gt, backend="PYTHON")["rendered_rgb"]
        p0 = j01.dict_to_params({"albedo": (0.4, 0.5, 0.6), "roughness": 0.6})
        e_auto = j01.eval_photon_adjoint(gb, p0, tgt, spp=1, backend="AUTO")
        e_py = j01.eval_photon_adjoint(gb, p0, tgt, spp=1, backend="PYTHON")
        self.assertAlmostEqual(e_auto["loss"], e_py["loss"], places=4)

        s_auto = j05.jit_parametric_surface("u", "v", "0.2*sin(u)*cos(v)", nu=8, nv=8, backend="AUTO")
        s_py = j05.jit_parametric_surface("u", "v", "0.2*sin(u)*cos(v)", nu=8, nv=8, backend="PYTHON")
        for va, vb in zip(s_auto["verts"], s_py["verts"]):
            for c in range(3):
                self.assertAlmostEqual(va[c], vb[c], places=4)

        g = j07.build_cloth_grid(nx=4, ny=4)
        x_auto = j07.eval_diff_xpbd(g["init_pos"], g["inv_mass"], g["edges"], g["rest_lengths"], substeps=4, solver_iters=2, target_pos=g["init_pos"], backend="AUTO")
        x_py = j07.eval_diff_xpbd(g["init_pos"], g["inv_mass"], g["edges"], g["rest_lengths"], substeps=4, solver_iters=2, target_pos=g["init_pos"], backend="PYTHON")
        for pa, pb in zip(x_auto["final_pos"], x_py["final_pos"]):
            for c in range(3):
                self.assertAlmostEqual(pa[c], pb[c], places=3)


# ==============================================================================
# PILLAR 3: ZERO-MERCY SECURITY RED-TEAM SUITE
# ==============================================================================


class TestJupiterSecurityRedTeam(unittest.TestCase):
    """Adversarial injection, DoS, path traversal, NaN & malformed payload red-team tests."""

    def test_jupiter05_geom_jit_hostile_injection_payloads(self):
        hostile_payloads = (
            "__import__('os').system('id')",
            "(lambda: 1)()",
            "[x for x in range(10)]",
            "open('/etc/passwd')",
            "u.__class__.__mro__",
            "sin.__globals__",
            "eval('1+1')",
            "exec('x=1')",
            "getattr(u, 'real')",
            "u if u > 0 else 0",
            "sin(u, v)",
            "sin(a=u)",
            "'string_literal'",
            "True",
            "u; import os",
            "u\x00 + v",
            "float('nan')",
            "float('inf')",
            "1e999",
            "sin(" * 45 + "u" + ")" * 45,
            "u + " * 600 + "v",
        )
        for payload in hostile_payloads:
            with self.subTest(payload=payload[:48]):
                with self.assertRaises(j05.GeomJitSecurityError):
                    j05.compile_expr_to_ssa(payload, "v", "0")

    def test_jupiter05_geom_jit_register_and_instruction_overflow(self):
        # Balanced wide tree (depth ~7 < 40) that exceeds 64 virtual registers.
        terms = [f"sin(u*{i + 1} + v*{i + 2})" for i in range(40)]
        def _tree_sum(items):
            if len(items) == 1:
                return items[0]
            mid = len(items) // 2
            return f"({_tree_sum(items[:mid])} + {_tree_sum(items[mid:])})"
        wide_expr = _tree_sum(terms)
        self.assertLessEqual(len(wide_expr), 2048)
        with self.assertRaises(j05.GeomJitSecurityError):
            j05.compile_expr_to_ssa(wide_expr, "v", "0")

    def test_jupiter03_ply_malformed_truncated_dos_nan_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Zero-byte, bad header, missing end_header, huge DoS vertex count, negative count, bad format, trunc binary.
            for name, raw in (
                ("zero.ply", b""),
                ("garbage.ply", b"NOT_A_PLY_FILE\n"),
                ("no_end_header.ply", b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\n"),
                ("dos_999m.ply", b"ply\nformat ascii 1.0\nelement vertex 999999999\nproperty float x\nproperty float y\nproperty float z\nend_header\n"),
                ("neg_verts.ply", b"ply\nformat ascii 1.0\nelement vertex -5\nproperty float x\nend_header\n"),
                ("bad_fmt.ply", b"ply\nformat binary_big_endian 1.0\nelement vertex 1\nproperty float x\nend_header\n"),
                ("trunc_bin.ply", b"ply\nformat binary_little_endian 1.0\nelement vertex 10\nproperty float x\nproperty float y\nproperty float z\nend_header\n\x00\x00"),
                ("non_ascii_hdr.ply", b"ply\n\xff\xfe\nend_header\n"),
                ("bad_int.ply", b"ply\nformat ascii 1.0\nelement vertex abc\nend_header\n"),
            ):
                fp = td_path / name
                fp.write_bytes(raw)
                with self.subTest(case=name):
                    with self.assertRaises(ValueError):
                        j03.import_surfels_ply(fp)

            # Truncated ASCII PLY (claims 10 vertices, provides 1) MUST be rejected!
            trunc_ascii = td_path / "trunc_ascii.ply"
            trunc_ascii.write_bytes(
                b"ply\nformat ascii 1.0\nelement vertex 10\nproperty float x\nproperty float y\nproperty float z\nend_header\n1.0 2.0 3.0\n"
            )
            with self.subTest(case="trunc_ascii.ply"):
                with self.assertRaises(j03.GaussianProxyError, msg="Truncated ASCII PLY silently accepted"):
                    j03.import_surfels_ply(trunc_ascii)

            # NaN/Inf ASCII PLY MUST be rejected (never pollute GaussianSurfelCloud with NaN)!
            nan_ply = td_path / "nan_ascii.ply"
            nan_ply.write_bytes(
                b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\nnan inf -inf\n"
            )
            with self.subTest(case="nan_ascii.ply"):
                with self.assertRaises(j03.GaussianProxyError, msg="NaN/Inf PLY silently accepted"):
                    j03.import_surfels_ply(nan_ply)

            # Path traversal (.. segment) & NUL byte MUST be rejected!
            (td_path / "secret.ply").write_bytes(
                b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\n0 0 0\n"
            )
            sub = td_path / "sub"
            sub.mkdir()
            with self.subTest(case="path_traversal_dotdot"):
                with self.assertRaises(ValueError, msg="Path traversal '..' silently allowed in import_surfels_ply"):
                    j03.import_surfels_ply(str(sub / ".." / "secret.ply"))
            with self.subTest(case="path_nul_byte"):
                with self.assertRaises(ValueError):
                    j03.import_surfels_ply(str(td_path / "a\x00b.ply"))

    def test_jupiter09_ply_xyz_malformed_truncated_dos_nan_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Zero-byte .ply and .xyz MUST be rejected as WorldToApvmError (not silently empty).
            for name in ("zero.ply", "zero.xyz"):
                fp = td_path / name
                fp.write_bytes(b"")
                with self.subTest(case=name):
                    with self.assertRaises(j09.WorldToApvmError, msg=f"Zero-byte {name} silently accepted"):
                        j09.load_pointcloud_ply_xyz(fp)

            # Huge vertex-count DoS header & negative vertex count MUST raise WorldToApvmError.
            for name, raw in (
                ("dos_999m.ply", b"ply\nformat ascii 1.0\nelement vertex 999999999\nproperty float x\nproperty float y\nproperty float z\nend_header\n"),
                ("neg_verts.ply", b"ply\nformat ascii 1.0\nelement vertex -5\nproperty float x\nproperty float y\nproperty float z\nend_header\n"),
                ("short_format.ply", b"ply\nformat\nend_header\n"),
                ("short_elem.ply", b"ply\nelement vertex\nend_header\n"),
                ("bad_int.ply", b"ply\nformat ascii 1.0\nelement vertex abc\nend_header\n"),
                ("bin.ply", b"ply\nformat binary_little_endian 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\nend_header\n"),
                ("short_row.ply", b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float a\nproperty float b\nproperty float c\nproperty float x\nproperty float y\nproperty float z\nend_header\n1 2 3\n"),
                ("trunc_ascii.ply", b"ply\nformat ascii 1.0\nelement vertex 10\nproperty float x\nproperty float y\nproperty float z\nend_header\n1 2 3\n"),
                ("nan.xyz", b"nan inf -inf\n1.0 2.0 3.0\n"),
            ):
                fp = td_path / name
                fp.write_bytes(raw)
                with self.subTest(case=name):
                    with self.assertRaises(j09.WorldToApvmError, msg=f"Malformed {name} did not raise WorldToApvmError"):
                        j09.load_pointcloud_ply_xyz(fp)

            # Path traversal (..) and NUL byte MUST be rejected!
            (td_path / "secret.xyz").write_text("0.0 0.0 0.0\n", encoding="utf-8")
            sub = td_path / "sub"
            sub.mkdir()
            with self.assertRaises(ValueError, msg="Path traversal '..' silently allowed in load_pointcloud_ply_xyz"):
                j09.load_pointcloud_ply_xyz(str(sub / ".." / "secret.xyz"))
            with self.assertRaises(ValueError):
                j09.load_pointcloud_ply_xyz(str(td_path / "a\x00b.xyz"))

    def test_jupiter08_verify_constrained_call_nan_inf_and_hallucinated_tools(self):
        for tool, args in (
            ("angelo_scene_program", '{"mode": "APPLY", "max_bytes": NaN}'),
            ("angelo_scene_program", '{"mode": "APPLY", "max_bytes": Infinity}'),
            ("angelo_scene_program", '{"mode": "APPLY", "max_bytes": -Infinity}'),
            ("rm_rf", "{}"),
            ("exec_python", '{"code": "import os"}'),
            ("shell_run", '{"cmd": "id"}'),
            ("", "{}"),
            ("angelo_scene_program", "[1, 2, 3]"),
            ("angelo_scene_program", '"not_an_object"'),
            ("angelo_scene_program", "{bad json"),
            ("angelo_scene_program", '{"unknown_injected_key": true}'),
            ("angelo_open_file", '{"mode": "background"}'),  # missing required "file"
        ):
            with self.subTest(tool=tool, args=args[:40]):
                res = j08.verify_constrained_call(tool, args)
                self.assertFalse(res["valid"], f"Expected rejection for ({tool}, {args})")
                self.assertTrue(res["errors"])

    def test_jupiter08_verify_constrained_call_duplicate_keys_and_oversized_payload(self):
        # Duplicate JSON keys MUST be rejected to prevent JSON parser-differential smuggling!
        with self.subTest(case="duplicate_top_level_key"):
            dup = j08.verify_constrained_call("angelo_scene_program", '{"mode": "APPLY", "mode": "VALIDATE"}')
            self.assertFalse(dup["valid"], f"Duplicate JSON keys silently accepted: {dup}")

        # Nested duplicate JSON keys MUST also be rejected!
        with self.subTest(case="duplicate_nested_key"):
            dup_nested = j08.verify_constrained_call(
                "angelo_scene_program",
                '{"mode": "APPLY", "post": {"save": true, "save": false}}',
            )
            self.assertFalse(dup_nested["valid"], f"Nested duplicate JSON keys silently accepted: {dup_nested}")

        # Oversized payload (> 256 KB) MUST be rejected cleanly!
        with self.subTest(case="oversized_500kb_payload"):
            huge = '{"script": "' + ("A" * 500_000) + '"}'
            ov = j08.verify_constrained_call("angelo_scene_program", huge)
            self.assertFalse(ov["valid"], f"500KB oversized JSON payload silently accepted (valid={ov['valid']}, errors={ov['errors']})")

    def test_jupiter08_vocab_bitmask_blocks_all_adversarial_tokens(self):
        good = ["{", "}", ":", ",", '"tool"', '"arguments"', '"angelo_open_file"', '"file"', '"a.blend"', "<eos>"]
        bad = ['"rm_rf"', '"exec_python"', '"bpy_exec"', '"__import__"', "eval", "exec", "NaN", "bad{json", "UNCLOSED\""]
        vocab = good + bad
        idx = j08.VocabBitmaskIndex(vocab)
        for state in ("START", "KEY_TOOL", "TOOL_NAME", "ARG_KEY:angelo_open_file"):
            masked = idx.mask_logits([2.5] * len(vocab), state)
            for btok in bad:
                bi = vocab.index(btok)
                self.assertLessEqual(masked[bi], -1e29, f"Adversarial token {btok!r} survived mask in state {state}")

    def test_jupiter08_export_rlvr_jsonl_rejects_bad_paths_and_nonfinite_rewards(self):
        with self.assertRaises(j08.GrammarRlvrError):
            j08.compute_grpo_advantages([0.5, float("nan")])
        with self.assertRaises(j08.GrammarRlvrError):
            j08.compute_grpo_advantages([0.5, float("inf")])
        with self.assertRaises(j08.GrammarRlvrError):
            j08.compute_grpo_advantages([])
        for bad_path in ("", "/tmp/a\x00b.jsonl", "/tmp/a\nb.jsonl", "/tmp/a\rb.jsonl"):
            with self.assertRaises(j08.GrammarRlvrError):
                j08.export_rlvr_jsonl([{"reward": 0.5}], bad_path)

    def test_jupiter01_and_02_reject_nan_inf_and_malformed_png(self):
        gb = j01.synthesize_sphere_gbuffer(res=8)
        bad_p = j01.default_params()
        bad_p[0] = float("nan")
        with self.assertRaises(j01.PhotonAdjointError):
            j01.eval_photon_adjoint(gb, bad_p)
        with tempfile.TemporaryDirectory() as td:
            bad_png = Path(td) / "corrupt.png"
            bad_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 30)
            with self.assertRaises(j01.PhotonAdjointError):
                j01.solve_adjoint_lookdev(gb, bad_png, steps=2)

        with self.assertRaises(j02.RadianceCacheError):
            j02.NeuralRadianceCache(bmin=(float("nan"), 0, 0), bmax=(1, 1, 1))
        with j02.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16) as nrc:
            with self.assertRaises(j02.RadianceCacheError):
                nrc.train_batch([(float("nan"), 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.5, 0.5, 0.5)])
            with self.assertRaises(j02.RadianceCacheError):
                nrc.train_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.5, 0.5, 0.5)], lr=float("nan"))
        with self.assertRaises(j02.RadianceCacheError):
            nrc.query_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)])

    def test_jupiter10_crdt_rejects_malformed_ops_and_unknown_kinds(self):
        with self.assertRaises(j10.SwarmCrdtError):
            j10.SwarmSceneCRDT("")
        r = j10.SwarmSceneCRDT("r1")
        with self.assertRaises(j10.SwarmCrdtError):
            r.create_object("")
        with self.assertRaises(j10.SwarmCrdtError):
            r.add_span("Obj", "animation", 10.0, 2.0, {})
        with self.assertRaises(j10.SwarmCrdtError):
            r.apply_op({"ts": [1, 0, "r2"], "kind": "exec_shell", "obj_id": "Obj", "payload": {}})
        with self.assertRaises(j10.SwarmCrdtError):
            j10.HlcTimestamp.from_any("not_a_ts")


# ==============================================================================
# PILLAR 4: APVM-LITE E2E BUILTIN WIRING + PER-LANE ABLATION ISOLATION
# ==============================================================================


class TestJupiterApvmBuiltinsAndPerLaneAblation(unittest.TestCase):
    """End-to-end APVM-Lite execution for all 8 Jupiter builtins + 10-flag ablation matrix."""

    def test_apvm_lite_jit_surface_builtin_e2e(self):
        prog = apvm_lite.compile_script_to_program(
            "s = jit_surface('JitWave', 'u', 'v', '0.15*sin(u)*cos(v)', nu=8, nv=8)\n"
        )
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 1)

    def test_apvm_lite_retopo_quad_builtin_e2e(self):
        for unwrap_uv in (True, False):
            src = (
                "v = [[-1,-1,0],[1,-1,0],[1,1,0],[-1,1,0],[0,0,0.25]]\n"
                "t = [[0,1,4],[1,2,4],[2,3,4],[3,0,4]]\n"
                f"q = retopo_quad('RetopoQuad', v, t, target_edge_len=0.5, smooth_iters=2, unwrap_uv={unwrap_uv})\n"
            )
            prog = apvm_lite.compile_script_to_program(src)
            nops, _ = _validate_apvm_program(prog)
            self.assertGreaterEqual(nops, 1)

    def test_apvm_lite_nanite_lod_builtin_e2e(self):
        src = (
            "v = [[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]]\n"
            "t = [[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],[2,3,7],[2,7,6],[1,2,6],[1,6,5],[3,0,4],[3,4,7]]\n"
            "n = nanite_lod('NaniteCube', v, t, pixel_error=2.0, max_cluster_tris=8)\n"
        )
        prog = apvm_lite.compile_script_to_program(src)
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 1)

    def test_apvm_lite_diff_drape_builtin_e2e(self):
        prog = apvm_lite.compile_script_to_program(
            "d = diff_drape('DrapedSheet', nx=4, ny=4, substeps=4)\n"
        )
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 1)

    def test_apvm_lite_surfel_proxy_builtin_e2e(self):
        src = (
            "v = [[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]]\n"
            "t = [[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],[2,3,7],[2,7,6],[1,2,6],[1,6,5],[3,0,4],[3,4,7]]\n"
            "p = surfel_proxy('SurfelBox', v, t, target_surfels=64, reconstruct_res=10)\n"
        )
        prog = apvm_lite.compile_script_to_program(src)
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 1)

    def test_apvm_lite_adjoint_match_builtin_e2e(self):
        src = (
            "tgt = [[0.45, 0.25, 0.15] for i in range(24 * 24)]\n"
            "b = box('LookdevBall')\n"
            "m = adjoint_match('SolvedMat', tgt, target=b, steps=6)\n"
        )
        prog = apvm_lite.compile_script_to_program(src)
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 2)

    def test_apvm_lite_nrc_cache_builtin_e2e(self):
        # Indexing res['predicted_rgb'][0] directly into mat(color=...) MUST work even when NumPy is installed!
        src = (
            "res = nrc_cache({'pos_xyz': [[0,0,0],[1,0,0],[0,1,0],[1,1,0]], 'rgb': [[0.4,0.3,0.2]]*4}, [[0.5,0.5,0]], train_steps=5)\n"
            "rgb = res['predicted_rgb'][0]\n"
            "m = mat('GiMat', color=(rgb[0], rgb[1], rgb[2], 1.0))\n"
            "box('GiBox', mat=m)\n"
        )
        prog = apvm_lite.compile_script_to_program(src)
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 2)

    def test_apvm_lite_world_compile_builtin_e2e(self):
        src = (
            "pts = []\n"
            "for ix in range(-3, 4):\n"
            "    for iy in range(-3, 4):\n"
            "        pts.append([ix * 0.4, iy * 0.4, 0.0])\n"
            "for ix in range(3):\n"
            "    for iy in range(3):\n"
            "        for iz in range(1, 4):\n"
            "            pts.append([ix * 0.12, iy * 0.12, iz * 0.12 + 0.15])\n"
            "refs = world_compile(pts, min_cluster_pts=8, cluster_eps=0.3)\n"
        )
        prog = apvm_lite.compile_script_to_program(src)
        nops, _ = _validate_apvm_program(prog)
        self.assertGreaterEqual(nops, 2)

    def test_per_lane_ablation_each_jupiter_flag_off_keeps_other_9_jupiter_lanes_alive(self):
        gb = j01.synthesize_sphere_gbuffer(res=6)
        cube_v, cube_t = _make_cube_mesh()
        cloth = j07.build_cloth_grid(nx=3, ny=3)
        pts = _make_synthetic_pointcloud()
        quad_v = [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0], [0, 0, 0.2]]
        quad_t = [[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]]

        lane_runners = {
            "ANGELO_JUPITER_PHOTON_ADJOINT": (
                j01.PhotonAdjointDisabledError,
                lambda env: j01.eval_photon_adjoint(gb, j01.default_params(), environ=env),
            ),
            "ANGELO_JUPITER_NRC": (
                j02.RadianceCacheDisabledError,
                lambda env: j02.restir_spatial_resample([(0, 0, 0)], [(0, 0, 1)], [(0.5, 0.5, 0.5)], [1.0], 1, 1, environ=env),
            ),
            "ANGELO_JUPITER_GAUSSIAN_PROXY": (
                j03.GaussianProxyDisabledError,
                lambda env: j03.compile_mesh_to_surfels(cube_v, cube_t, target_surfels=16, environ=env),
            ),
            "ANGELO_JUPITER_NANITE_DAG": (
                j04.NaniteDagDisabledError,
                lambda env: j04.build_nanite_dag(cube_v, cube_t, max_cluster_tris=8, environ=env).close(),
            ),
            "ANGELO_JUPITER_GEOM_JIT": (
                j05.GeomJitDisabledError,
                lambda env: j05.jit_parametric_surface("u", "v", "0", nu=4, nv=4, environ=env),
            ),
            "ANGELO_JUPITER_QUAD_RETOPO": (
                j06.QuadRetopoDisabledError,
                lambda env: j06.retopologize_to_quads(quad_v, quad_t, smooth_iters=1, environ=env),
            ),
            "ANGELO_JUPITER_DIFF_XPBD": (
                j07.DiffXpbdDisabledError,
                lambda env: j07.eval_diff_xpbd(cloth["init_pos"], cloth["inv_mass"], cloth["edges"], cloth["rest_lengths"], substeps=2, solver_iters=1, environ=env),
            ),
            "ANGELO_JUPITER_GRAMMAR_RLVR": (
                j08.GrammarRlvrDisabledError,
                lambda env: j08.verify_constrained_call("angelo_file_status", "{}", environ=env),
            ),
            "ANGELO_JUPITER_WORLD_APVM": (
                j09.WorldToApvmDisabledError,
                lambda env: j09.segment_world_pointcloud(pts, min_cluster_pts=6, cluster_eps=0.35, environ=env),
            ),
            "ANGELO_JUPITER_SWARM_CRDT": (
                j10.SwarmCrdtDisabledError,
                lambda env: j10.SwarmSceneCRDT("r_iso", environ=env),
            ),
        }
        apvm_builtin_by_flag = {
            "ANGELO_JUPITER_PHOTON_ADJOINT": "adjoint_match",
            "ANGELO_JUPITER_NRC": "nrc_cache",
            "ANGELO_JUPITER_GAUSSIAN_PROXY": "surfel_proxy",
            "ANGELO_JUPITER_NANITE_DAG": "nanite_lod",
            "ANGELO_JUPITER_GEOM_JIT": "jit_surface",
            "ANGELO_JUPITER_QUAD_RETOPO": "retopo_quad",
            "ANGELO_JUPITER_DIFF_XPBD": "diff_drape",
            "ANGELO_JUPITER_WORLD_APVM": "world_compile",
        }

        for off_flag in _JUPITER_FLAGS:
            env = {f: ("0" if f == off_flag else "1") for f in _JUPITER_FLAGS}
            with self.subTest(disabled=off_flag):
                # Disabled lane MUST raise its typed DisabledError.
                exc_cls, off_fn = lane_runners[off_flag]
                with self.assertRaises(exc_cls):
                    off_fn(env)
                # APVM builtin attachment skips ONLY the disabled lane.
                dummy_env = {}
                jupiter_apvm_builtins.attach_jupiter_builtins(dummy_env, SimpleNamespace(), environ=env)
                if off_flag in apvm_builtin_by_flag:
                    self.assertNotIn(apvm_builtin_by_flag[off_flag], dummy_env)
                for other_flag, bname in apvm_builtin_by_flag.items():
                    if other_flag != off_flag:
                        self.assertIn(bname, dummy_env)
                # ALL other 9 Jupiter lanes MUST remain 100% operational!
                for other_flag, (_cls, run_fn) in lane_runners.items():
                    if other_flag != off_flag:
                        run_fn(env)

    def test_per_lane_ablation_jupiter_off_keeps_all_15_mars_lanes_operational(self):
        cube_v, cube_t = _make_cube_mesh()

        def _verify_all_15_mars(env):
            snap = perf_flags.snapshot(environ=env)
            for mf in _MARS_FLAGS:
                self.assertTrue(snap[mf], f"Mars flag {mf} unexpectedly disabled")
            # 1. CHRONOS
            sess = apvm_stream.ChronosStreamSession(environ=env)
            evs = sess.feed("b = box('M1')\n") + sess.finish()
            self.assertGreaterEqual(len(evs), 1)
            # 2. MYCELIUM
            zprog = mars_mycelium.compile_spatial_zones_to_program(
                [{"name": "z1", "bounds": [[-2, -2, 0], [2, 2, 2]], "script": "box('M2')"}], environ=env,
            )
            self.assertTrue(zprog.get("operations"))
            # 3. HYDRA
            sw = mars_hydra_tree.expand_parametric_sweep("box('M3', size={s})", {"s": [1, 2]})
            self.assertEqual(len(sw), 2)
            # 4. RT-ORACLE
            bvh = mars_silicon_oracle.SpatialMeshBVH("Box", cube_v, cube_t)
            self.assertIsNotNone(bvh)
            # 5. ZERO-COPY
            blob = mars_zero_copy.pack_mesh_blob(cube_v, cube_t, environ=env)
            self.assertTrue(mars_zero_copy.is_packed_mesh_blob(blob))
            # 6. AETHER-PREVIEW
            cfg = mars_aether_preview.select_aether_preview_config(None, purpose="PREVIEW", environ=env)
            self.assertTrue(cfg.get("enabled") and "render_settings" in cfg)
            # 7. FORGE-JIT
            gv, gf = apvm_mesh_kernels.gear_mesh(teeth=8, environ=env)
            self.assertGreater(len(gv), 0)
            self.assertGreater(len(gf), 0)
            # 8. HYBRID-SOLID
            sph = mars_hybrid_solid.SolidNode("sphere", {"radius": 0.5, "center": (0.0, 0.0, 0.0)})
            sdf_m = mars_hybrid_solid.evaluate_sdf_mesh(sph, resolution=10, environ=env)
            self.assertGreater(len(sdf_m["verts"]), 0)
            # 9. SILVA-GPU
            grove = mars_silva_gpu.plan_scene_aware_grove("OAK", 2, ((-4, -4), (4, 4)), environ=env)
            self.assertTrue(grove.get("ok") and len(grove.get("operations") or ()) >= 1)
            # 10. DIFF-LOOKDEV
            fit = mars_diff_lookdev.fit_principled_material((0.7, 0.25, 0.2), environ=env)
            self.assertIn("params", fit)
            # 11. AUTO-SETTLE
            self.assertTrue(callable(mars_auto_settle.settle_objects))
            # 12. SPECULATIVE-3D
            vd = mars_speculative_draft.verify_draft_script("box('M12', at=(0, 0, 0.5))", environ=env)
            self.assertTrue(vd.get("ok"))
            # 13. VAULT
            mars_grammar_vault.validate_macro_source("def m():\n    return box('M13')\n")
            # 14. INVERSE-APVM
            inv = mars_inverse_apvm.decompile_meshes_to_apvm([{"name": "B", "verts": cube_v, "tris": cube_t}], environ=env)
            self.assertIn("script", inv)
            # 15. BIFROST / SEMANTIC GRAPH
            ssg = mars_semantic_graph.build_semantic_scene_graph(
                [{"name": "B", "bounds": [[-1, -1, -1], [1, 1, 1]], "type": "MESH"}], environ=env,
            )
            self.assertIn("nodes", ssg)

        # Toggle each Jupiter flag individually to "0" (verify snapshot) and run full 15-Mars suite with all 10 OFF!
        for jf in _JUPITER_FLAGS:
            env = {jf: "0"}
            snap = perf_flags.snapshot(environ=env)
            self.assertFalse(snap[jf])
            self.assertTrue(all(snap[mf] for mf in _MARS_FLAGS))
        _verify_all_15_mars({jf: "0" for jf in _JUPITER_FLAGS})


# ==============================================================================
# PILLAR 5: CROSS-PLATFORM DISCOVERY, READINESS & MODULE HYGIENE AUDIT
# ==============================================================================


class TestJupiterReadinessDiscoveryAndHygiene(unittest.TestCase):
    """Verify system_readiness, discovery guides, headless wire budgets & module hygiene."""

    def test_system_readiness_jupiter_flags_and_silicon_capabilities(self):
        cr = system_readiness.components_readiness()
        self.assertIn("jupiter", cr)
        jup = cr["jupiter"]
        self.assertEqual(jup["enabled_count"], 10)
        self.assertEqual(jup["total_flags"], 10)
        jsil = jup["jupiter_silicon"]
        if jsb.jupiter_capabilities().get("available"):
            self.assertTrue(jsil["available"])
            self.assertTrue(jsil["render_ready"])
            self.assertTrue(jsil["geom_ready"])
            if sys.platform == "darwin":
                self.assertTrue(jsil["metal_jit_ready"])
        else:
            self.assertFalse(jsil["available"])
            self.assertFalse(jsil["render_ready"])
            self.assertFalse(jsil["geom_ready"])
            self.assertFalse(jsil["metal_jit_ready"])

        cr_one_off = system_readiness.components_readiness(environ={"ANGELO_JUPITER_NRC": "0"})
        self.assertEqual(cr_one_off["jupiter"]["enabled_count"], 9)
        self.assertEqual(cr_one_off["jupiter"]["total_flags"], 10)

    def test_agent_discovery_guides_keywords_and_beyond_blender_coverage(self):
        keywords = ("jupiter", "nanite", "adjoint", "nrc", "restir", "crdt", "rlvr", "abfpp", "xpbd")
        for kw in keywords:
            with self.subTest(keyword=kw):
                self.assertEqual(adg._TOPIC_TO_URI.get(kw), "angelo://guides/beyond-blender")
                rendered = adg.render_guide(kw)
                self.assertIn("JUPITER-01", rendered)
        guide = adg_v400.guide_beyond_blender()
        for idx in range(1, 11):
            self.assertIn(f"JUPITER-{idx:02d}", guide)
        for token in ("adjoint_match", "nrc_cache", "surfel_proxy", "nanite_lod", "jit_surface", "retopo_quad", "diff_drape", "world_compile"):
            self.assertIn(token, guide)
        feat = adg.search_feature_catalog("jupiter")
        self.assertTrue(feat["ok"] and len(feat["matches"]) >= 1)

    def test_headless_mcp_contract_wire_and_instruction_budgets(self):
        manifest = hmc.build_headless_manifest_standalone()
        tools_bytes = len(json.dumps(manifest["tools"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        instr_bytes = len(manifest["instructions"].encode("utf-8"))
        full_bytes = len(json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(tools_bytes, 8192, f"Headless tool catalog {tools_bytes} B > 8192 B")
        self.assertLessEqual(full_bytes, 8192, f"Headless manifest {full_bytes} B > 8192 B")
        self.assertLessEqual(instr_bytes, 1024, f"Headless instructions {instr_bytes} B > 1024 B")

    def test_all_jupiter_modules_hygiene_line_budget_no_numpy_ok_and_zero_bpy(self):
        jup_files = sorted(_ADDON_DIR.glob("jupiter_*.py"))
        self.assertGreaterEqual(len(jup_files), 12, f"Expected >= 12 jupiter_*.py modules, found {len(jup_files)}")
        for path in jup_files:
            with self.subTest(module=path.name):
                src = path.read_text(encoding="utf-8")
                lines = src.splitlines()
                self.assertLess(len(lines), 460, f"{path.name} has {len(lines)} lines (must be < 460)")
                tree = ast.parse(src, filename=str(path))
                doc = ast.get_docstring(tree) or ""
                self.assertIn("NO_NUMPY_OK", doc, f"{path.name} missing NO_NUMPY_OK in docstring")
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for al in node.names:
                            self.assertNotEqual(al.name.split(".")[0], "bpy", f"Top-level import bpy in {path.name}")
                    elif isinstance(node, ast.ImportFrom):
                        self.assertNotEqual((node.module or "").split(".")[0], "bpy", f"Top-level from bpy import in {path.name}")

    def test_all_jupiter_modules_clean_no_numpy_no_bpy_subprocess_import(self):
        names = [p.stem for p in sorted(_ADDON_DIR.glob("jupiter_*.py"))]
        script = (
            "import importlib, sys\n"
            "class _Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name.split('.')[0] in ('numpy', 'bpy'):\n"
            "            raise ImportError('blocked ' + name)\n"
            "sys.meta_path.insert(0, _Block())\n"
            f"sys.path.insert(0, {str(_ADDONS_CORE)!r})\n"
            f"for mod_name in {names!r}:\n"
            "    importlib.import_module('angelo_agent.' + mod_name)\n"
            "print('ALL_JUPITER_NO_NUMPY_OK', len(" + repr(names) + "))\n"
        )
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=25)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK subprocess failed:\n{proc.stderr}")
        self.assertIn("ALL_JUPITER_NO_NUMPY_OK", proc.stdout)


class TestAstraAuditHardeningRegressions(unittest.TestCase):
    """Dedicated regressions for every P0/P1 fixed from the 5-slice GPT-6.3-Astra xhigh audit."""

    def test_python_audit_regressions_png_scalars_grammar_crdt_and_adjoint(self):
        # 1. uint8 PNG values [0, 1, 2] must NOT scale 1 -> 255 (detected per-image, not per-channel).
        if np is not None:
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / "u8.png"
                img = np.array([[[0, 1, 2], [1, 2, 0]]], dtype=np.uint8)
                j03.save_rgb_png(img, str(p))
                self.assertTrue(p.exists() and p.stat().st_size > 20)
            # 2. np.float32 scalars accepted cleanly by render modules (_fin uses numbers.Real).
            c = j03.compile_mesh_to_surfels(
                np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32),
                np.array([[0, 1, 2]], dtype=np.int32),
                albedo=(np.float32(0.5), np.float32(0.4), np.float32(0.3)),
                roughness=np.float32(0.45), metallic=np.float32(0.1), target_surfels=8,
            )
            self.assertEqual(c.count, 8)
            # 3. Read-only logits array in native bitmask must NOT raise or mutate caller!
            logits = np.array([1.0, 2.0, 3.0, 4.0], dtype=np.float32)
            logits.flags.writeable = False
            out_m = jsb.apply_grammar_bitmask_native(logits, [0b0101])
            if out_m is not None:
                out_arr, allowed_cnt = out_m
                self.assertEqual(allowed_cnt, 2)
                self.assertEqual(float(out_arr[0]), 1.0)
                self.assertLess(float(out_arr[1]), -1e20)

        # 4. verify_constrained_call rejects JSON "null" & score_scene_trajectory({}) is non-verifiable!
        v_null = j08.verify_constrained_call("angelo_file_status", "null")
        self.assertFalse(v_null["valid"])
        sc_empty = j08.score_scene_trajectory({})
        self.assertFalse(sc_empty["verifiable"])
        self.assertLess(sc_empty["reward"], 0.0)

        # 5. CRDT replay-after-restore advances HLC, mutators return detached copies, failed apply is transactional.
        r1 = j10.SwarmSceneCRDT("worker-1")
        op1 = r1.create_object("Hero", props={"location": [1.0, 2.0, 3.0]})
        op1.payload["props"]["location"][0] = 999.0
        self.assertEqual(r1.snapshot()["objects"]["Hero"]["props"]["location"], [1.0, 2.0, 3.0])
        r1_restored = j10.SwarmSceneCRDT("worker-1")
        r1_restored.apply_op(r1.export_ops()[0])
        op2 = r1_restored.set_prop("Hero", "location", [4.0, 5.0, 6.0])
        self.assertGreater(op2.ts, op1.ts)
        self.assertEqual(r1_restored.snapshot()["objects"]["Hero"]["props"]["location"], [4.0, 5.0, 6.0])
        with self.assertRaises(j10.SwarmCrdtError):
            r1_restored.apply_op({"ts": op2.ts.to_dict(), "kind": "create_object", "obj_id": "Conflict", "payload": {"tag": list(op2.ts.as_tuple()), "props": {}}})
        self.assertNotIn("Conflict", r1_restored.snapshot()["objects"])

        # 6. Photon roughness gradient below clamp 0.02 is exact zero; XPBD steps=1 evaluates final iterate.
        gbuf = {"pos_xyz": [(0, 0, 0)], "nrm_xyz": [(0, 0, 1)], "view_xyz": [(0, 0, 1)], "mask": [1.0]}
        p_low = j01.dict_to_params({"roughness": 0.01})
        r_low = j01.eval_photon_adjoint(gbuf, p_low, [(0.5, 0.5, 0.5)], backend="PYTHON")
        self.assertEqual(float(r_low["grads"][3]), 0.0)
        res_1 = j07.optimize_cloth_drape(
            [(0, 0, 1), (0, 0, 0)], [0.0, 1.0], [(0, 1)], [1.0],
            target_pos=[(0, 0, 1), (0, 0, -0.5)], mode="compliance", steps=1, lr=0.05, backend="CPU",
        )
        self.assertLessEqual(res_1["final_loss"], res_1["initial_loss"] + 1e-5)

        # 7. JIT pow(0, -1) parity across NumPy & CPU (both return 0.0, not 1e12).
        k_pow = j05.compile_geom_kernel("u", "v", "pow(0.0, -1.0)", backend="PYTHON")
        out_p = k_pow.eval_grid(nu=4, nv=4)
        self.assertTrue(all(abs(v[2]) < 1e-6 for v in out_p))

    def test_native_c_abi_astra_p0_p1_hardening(self):
        lib = _require_native_lib(self)
        # 1. Unused out-of-range SSA operands (e.g. CONST with a=999, b=-50, c=999) canonicalized safely (P0-01).
        ins_dirty = (jsb.SsaInstrC * 1)(jsb.SsaInstrC(0, 6, 999, -50, 12345, 2.5))
        bu, ch = ctypes.c_int32(0), ctypes.c_int32(0)
        h = lib.angelo_jupiter_jit_compile(ins_dirty, 1, 0, 1, 6, 3, ctypes.byref(bu), ctypes.byref(ch))
        self.assertGreater(h, 0)
        try:
            out = (ctypes.c_float * (4 * 4 * 3))()
            rc = lib.angelo_jupiter_jit_eval(h, _NULL_F32, 4, 4, 0.0, 1.0, 0.0, 1.0, out)
            self.assertEqual(rc, 3)
            self.assertAlmostEqual(out[2], 2.5, places=5)
        finally:
            lib.angelo_jupiter_jit_release(h)

        # 2. XPBD excessive tape (>256MB) rejected cleanly with -5 (P0-02).
        pos2 = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 0)
        im2 = (ctypes.c_float * 2)(0.0, 1.0)
        ed1 = (ctypes.c_int32 * 2)(0, 1)
        rl1 = (ctypes.c_float * 1)(1.0)
        out2 = (ctypes.c_float * 6)()
        loss, gc = ctypes.c_float(0.0), ctypes.c_float(0.0)
        rc_ov = lib.angelo_jupiter_diff_xpbd_step_adjoint(
            pos2, im2, 2, ed1, rl1, 1, 1e-4, -9.81, 0.0, 0.1, 0.1,
            100000, 100000, pos2, _NULL_F32, out2, ctypes.byref(loss), ctypes.byref(gc), _NULL_F32, _NULL_F32, 3,
        )
        self.assertEqual(rc_ov, -5)

        # 3. Planar square retopo preserves exact 1x1 corners (P1-19) & tiny buffer returns -4 (P0-07).
        sq_v = (ctypes.c_float * 12)(0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0)
        sq_t = (ctypes.c_int32 * 6)(0, 1, 2, 0, 2, 3)
        ov, oq = (ctypes.c_float * 300)(), (ctypes.c_int32 * 400)()
        nv, nq, mq = ctypes.c_int32(0), ctypes.c_int32(0), ctypes.c_float(0.0)
        rc_sq = lib.angelo_jupiter_retopo_field_quad(sq_v, 4, sq_t, 2, 0.0, 35.0, 20, 100, 100, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0)
        self.assertGreaterEqual(rc_sq, 0)
        xs = [ov[i * 3] for i in range(nv.value)]
        ys = [ov[i * 3 + 1] for i in range(nv.value)]
        self.assertAlmostEqual(max(xs) - min(xs), 1.0, places=3)
        self.assertAlmostEqual(max(ys) - min(ys), 1.0, places=3)
        cv, ct = _make_cube_mesh()
        cv_f = (ctypes.c_float * (len(cv) * 3))(*[c for p in cv for c in p])
        ct_i = (ctypes.c_int32 * (len(ct) * 3))(*[i for t in ct for i in t])
        rc_tiny_r = lib.angelo_jupiter_retopo_field_quad(cv_f, len(cv), ct_i, len(ct), 0.0, 35.0, 8, 4, 1, ov, oq, ctypes.byref(nv), ctypes.byref(nq), ctypes.byref(mq), 0)
        self.assertEqual(rc_tiny_r, -4)

        # 4. Pointcloud extreme coordinates quantized cleanly relative to local origin (P0-04).
        pts_big = (ctypes.c_float * 18)(1e7, 1e7, 0.0, 1e7 + 0.05, 1e7, 0.0, 1e7, 1e7 + 0.05, 0.0,
                                        1e7, 1e7, 2.0, 1e7 + 0.04, 1e7, 2.0, 1e7, 1e7 + 0.04, 2.0)
        lbl = (ctypes.c_int32 * 6)()
        gpl = (ctypes.c_float * 4)()
        nc_big = lib.angelo_jupiter_pointcloud_segment(pts_big, 6, 0.05, 0.2, 2, 42, lbl, gpl)
        self.assertGreaterEqual(nc_big, 1)

        # 5. ReSTIR in-place aliasing (cand_rgb == out_rgb) executes race-free and finite (P0).
        pos4 = (ctypes.c_float * 12)(0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0)
        nrm4 = (ctypes.c_float * 12)(0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1)
        rgb4 = (ctypes.c_float * 12)(0.2, 0.4, 0.6, 0.3, 0.5, 0.7, 0.4, 0.6, 0.8, 0.5, 0.7, 0.9)
        w4 = (ctypes.c_float * 4)(1.0, 1.0, 1.0, 1.0)
        rc_ali = lib.angelo_jupiter_restir_spatial_reuse(pos4, nrm4, rgb4, w4, 2, 2, 2, 4, 42, rgb4, w4, 0)
        self.assertGreaterEqual(rc_ali, 0)
        self.assertTrue(all(math.isfinite(x) for x in rgb4))

        # 6. Photon-adjoint optimization mask respected when only one light component is active (P1).
        gpos = (ctypes.c_float * 6)(0, 0, 0, 1, 0, 0)
        gnrm = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        gvw = (ctypes.c_float * 6)(0, 0, 1, 0, 0, 1)
        gtgt = (ctypes.c_float * 6)(0.4, 0.3, 0.2, 0.4, 0.3, 0.2)
        pr = (ctypes.c_float * 16)(0.5, 0.5, 0.5, 0.4, 0.0, 2.0, 3.0, 4.0, 2, 2, 2, 0.2, 0.2, 0.2, 1.0, 0.5)
        omask = (ctypes.c_int32 * 16)(0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        l0, l1 = ctypes.c_float(0.0), ctypes.c_float(0.0)
        rc_om = lib.angelo_jupiter_photon_adjoint_optimize(gpos, gnrm, gvw, _NULL_F32, gtgt, 2, pr, omask, 3, 0.05, 1, 42, ctypes.byref(l0), ctypes.byref(l1), _NULL_F32, 3)
        self.assertGreaterEqual(rc_om, 0)
        self.assertAlmostEqual(pr[6], 3.0, places=5)
        self.assertAlmostEqual(pr[7], 4.0, places=5)

    def test_perf_flags_carried_worker_env_handles_all_jupiter_switches(self):
        """Regression: carried_worker_env must not raise NameError (_TRUTHY/_FALSY) when forwarding flags."""
        from angelo_agent import perf_flags

        env = {
            "ANGELO_JUPITER_PHOTON_ADJOINT": "1",
            "ANGELO_JUPITER_NRC": "true",
            "ANGELO_JUPITER_GAUSSIAN_PROXY": "0",
            "ANGELO_JUPITER_NANITE_DAG": "off",
            "ANGELO_JUPITER_GEOM_JIT": "YES",
            "ANGELO_JUPITER_QUAD_RETOPO": "disabled",
            "ANGELO_JUPITER_DIFF_XPBD": "1",
            "ANGELO_JUPITER_GRAMMAR_RLVR": "false",
            "ANGELO_JUPITER_WORLD_APVM": "on",
            "ANGELO_JUPITER_SWARM_CRDT": "invalid_ignored",
            "ANGELO_TRACE_TELEMETRY": "1",
            "ANGELO_TRACE_LOG": "/tmp/angelo_trace_test.jsonl",
            "UNRELATED_SECRET": "must_not_leak",
        }
        carried = perf_flags.carried_worker_env(env)
        self.assertEqual(carried["ANGELO_JUPITER_PHOTON_ADJOINT"], "1")
        self.assertEqual(carried["ANGELO_JUPITER_NRC"], "1")
        self.assertEqual(carried["ANGELO_JUPITER_GAUSSIAN_PROXY"], "0")
        self.assertEqual(carried["ANGELO_JUPITER_NANITE_DAG"], "0")
        self.assertEqual(carried["ANGELO_JUPITER_GEOM_JIT"], "1")
        self.assertEqual(carried["ANGELO_JUPITER_QUAD_RETOPO"], "0")
        self.assertEqual(carried["ANGELO_JUPITER_DIFF_XPBD"], "1")
        self.assertEqual(carried["ANGELO_JUPITER_GRAMMAR_RLVR"], "0")
        self.assertEqual(carried["ANGELO_JUPITER_WORLD_APVM"], "1")
        self.assertNotIn("ANGELO_JUPITER_SWARM_CRDT", carried)
        self.assertEqual(carried["ANGELO_TRACE_LOG"], "/tmp/angelo_trace_test.jsonl")
        self.assertNotIn("UNRELATED_SECRET", carried)

    def test_apvm_heightfield_and_parametric_accept_keyword_name_with_positional_expr(self):
        """Regression: heightfield('sin(x)', name='Floor') and parametric(x, y, z, name='Ribbon') must not fail."""
        from angelo_agent import apvm_lite
        script = (
            'heightfield("0.1*sin(x)", size=(2.0, 2.0), nx=8, ny=8, name="FloorKw")\n'
            'heightfield("FloorPos", "0.1*cos(x)", size=(2.0, 2.0), nx=8, ny=8)\n'
            'parametric("cos(u)", "sin(u)", "v", nu=8, nv=6, name="RibbonKw")\n'
            'parametric("RibbonPos", "2*cos(u)", "sin(u)", "v", nu=8, nv=6)\n'
        )
        prog = apvm_lite.compile_script_to_program(script)
        ops = prog.get("operations", [])
        names = [op["parameters"].get("name") for op in ops if op.get("kind") == "mesh_from_data"]
        self.assertEqual(names, ["FloorKw", "FloorPos", "RibbonKw", "RibbonPos"])


if __name__ == "__main__":
    unittest.main()
