# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified per-pillar ablation feature flags & waterfall telemetry for Angelo v4.0.0 (NO_NUMPY_OK).

Pure standard library (zero ``bpy``), cross-platform across macOS, Windows, and Linux.
Every optimization pillar defaults to ON (``1``) and can be toggled OFF (``0``) at runtime
via environment variables so live benchmarks can isolate the exact wall-time, token, call,
and quality contribution of each phase on the identical compiled binary.
"""

import json
import os
import threading
import time

_FALSE_VALUES = frozenset({"0", "false", "no", "off", "disabled"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on", "enabled"})

FLAG_SPECS = {
    # Phase 1: Immediate 3.3x-3.9x architectural multipliers.
    "ANGELO_P1_APVM": ("1", "Safe AST-compiled Python-DSL (APVM-Lite) inside angelo_scene_program"),
    "ANGELO_P1_ZERO_LIFECYCLE": ("1", "Implicit auto-open, multi-camera post.render, scoped alias rebind, scene material_assign, fast coercion"),
    "ANGELO_P1_DEFER_SAVE": ("1", "RAM-resident background MCP edits (flush .blend on post.save/export/close)"),
    "ANGELO_P1_TREEGEN_TIERS": ("1", "TreeGen PROXY/LOW/SCENE/HERO/CLOSEUP tiers + universal inline placement params"),
    "ANGELO_P1_CPP_TEXTURED_GLB": ("1", "Native C++20 textured/vertex-color/shared-mesh GLB fast path"),
    "ANGELO_P1_CACHED_DIGEST": ("1", "Native C++ generation-cached O(1) mesh digest fast path"),
    # Phase 2: Deep C++/GPU/compiler moat.
    "ANGELO_P2_CPP_CAD_BRIDGE": ("1", "APVM auto-instancing CSE optimizer, Manifold CSG lowering, and proxy validator"),
    "ANGELO_P2_CYCLES_PREWARM": ("1", "Background Cycles GPU prewarm + single-sync persistent multi-camera batch"),
    "ANGELO_P2_TREEGEN_INSTANCING": ("1", "TreeGen shared prototype mesh/material instancing across identical recipes"),
    # Mars Shots (v4.0.0 parallel ablation candidates; empirically proven winners kept Sunday night).
    "ANGELO_MARS_CHRONOS": ("1", "MARS-01: Incremental streaming APVM statement parser, early-reject, & DAG pre-dispatch"),
    "ANGELO_MARS_MYCELIUM": ("1", "MARS-02: Parallel Spatial-Contract multi-zone scene compilation & atomic relink"),
    "ANGELO_MARS_HYDRA": ("1", "MARS-03: Speculative COW branch tournament exploration & persistent contact-sheet pruning"),
    "ANGELO_MARS_RT_ORACLE": ("1", "MARS-04: Cross-platform BVH/RT-Core <1ms grounding, clearance, & camera visibility oracle"),
    "ANGELO_MARS_ZERO_COPY": ("1", "MARS-05: Contiguous float32/int32 zero-copy mesh commit & GPU buffer pool fast path"),
    "ANGELO_MARS_AETHER_PREVIEW": ("1", "MARS-06: Ultra-fast 2-8 spp adaptive + DLSS-RR/MetalFX/OIDN-GPU agent preview mode"),
    "ANGELO_MARS_FORGE_JIT": ("1", "MARS-07: Restricted bytecode APVM compiler, O(1) mesh hash cutoff, & native mesh kernels"),
    "ANGELO_MARS_HYBRID_SOLID": ("1", "MARS-08: Unified OCCT B-Rep + Manifold CSG + OpenVDB/DualCon SDF solid algebra"),
    "ANGELO_MARS_SILVA_GPU": ("1", "MARS-09: Scene-aware obstacle-avoiding TreeGen groves, vines, & instanced foliage"),
    "ANGELO_MARS_DIFF_LOOKDEV": ("1", "MARS-10: Analytic/GPU auto-framing, lighting mood sweep, & Principled BSDF material fit"),
    "ANGELO_MARS_AUTO_SETTLE": ("1", "MARS-11: Sub-50ms GPU XPBD cloth drape (angelo_deformable) & rigid resting-contact settle"),
    "ANGELO_MARS_SPECULATIVE_3D": ("1", "MARS-12: Tiered local/fast 3D blueprint draft expansion with deterministic oracle gate"),
    "ANGELO_MARS_VAULT": ("1", "MARS-13: Content-addressed verified parametric APVM macro vault with fast search"),
    "ANGELO_MARS_INVERSE_APVM": ("1", "MARS-14: Geometric mesh/GLB-to-parametric APVM-Lite source decompiler"),
    "ANGELO_MARS_BIFROST": ("1", "MARS-15: Cross-platform shared-memory binary IPC & compact delta semantic scene graph"),
    # Experimental Jupitershots (v4.0.0 candidate lanes; individually isolated & toggleable).
    "ANGELO_JUPITER_PHOTON_ADJOINT": ("1", "JUPITER-01: Path-replay reverse-mode differentiable BRDF/light/env lookdev solver"),
    "ANGELO_JUPITER_NRC": ("1", "JUPITER-02: Online multiresolution hash-grid Neural Radiance Cache + ReSTIR resampling"),
    "ANGELO_JUPITER_GAUSSIAN_PROXY": ("1", "JUPITER-03: Bidirectional Mesh <-> Relightable 2D/3D Gaussian Surfel Proxy & LOD"),
    "ANGELO_JUPITER_NANITE_DAG": ("1", "JUPITER-04: Virtualized 128-tri meshlet QEM cluster-DAG & crack-free screen-error cut"),
    "ANGELO_JUPITER_GEOM_JIT": ("1", "JUPITER-05: Live Metal MSL / runtime NVRTC CUDA / SIMD fused-SSA geometry kernel JIT"),
    "ANGELO_JUPITER_QUAD_RETOPO": ("1", "JUPITER-06: GPU/CPU 4-RoSy field-aligned all-quad retopology + ABF++ UV flattening"),
    "ANGELO_JUPITER_DIFF_XPBD": ("1", "JUPITER-07: Implicit adjoint differentiable GPU/CPU XPBD cloth & structural solver"),
    "ANGELO_JUPITER_GRAMMAR_RLVR": ("1", "JUPITER-08: XGrammar/Outlines CFG bitset decoding + GRPO verifiable 3D RLVR engine"),
    "ANGELO_JUPITER_WORLD_APVM": ("1", "JUPITER-09: Multi-view RGB-D/pointcloud segmentation -> CAD-Recode APVM-Lite compiler"),
    "ANGELO_JUPITER_SWARM_CRDT": ("1", "JUPITER-10: Lock-free Kleppmann Replicated Tree Move + JSON + Peritext scene CRDT"),
    # Diagnostics.
    "ANGELO_TRACE_TELEMETRY": ("1", "Emit stage-by-stage millisecond waterfall telemetry to ANGELO_TRACE_LOG when set"),
}

_TRACE_LOCK = threading.Lock()


def flag_enabled(name, default=True, *, environ=None):
    """Return True when ablation flag ``name`` is enabled in ``environ`` (defaults to ``FLAG_SPECS``)."""
    env = os.environ if environ is None else environ
    if name in FLAG_SPECS:
        default = FLAG_SPECS[name][0] not in _FALSE_VALUES
    raw = env.get(name)
    if raw is None:
        return bool(default)
    low = str(raw).strip().lower()
    if low in _FALSE_VALUES:
        return False
    if low in _TRUE_VALUES:
        return True
    return bool(default)


def p1_apvm(environ=None):
    return flag_enabled("ANGELO_P1_APVM", True, environ=environ)


def p1_zero_lifecycle(environ=None):
    return flag_enabled("ANGELO_P1_ZERO_LIFECYCLE", True, environ=environ)


def p1_defer_save(environ=None):
    return flag_enabled("ANGELO_P1_DEFER_SAVE", True, environ=environ)


def p1_treegen_tiers(environ=None):
    return flag_enabled("ANGELO_P1_TREEGEN_TIERS", True, environ=environ)


def p1_cpp_textured_glb(environ=None):
    return flag_enabled("ANGELO_P1_CPP_TEXTURED_GLB", True, environ=environ)


def p1_cached_digest(environ=None):
    return flag_enabled("ANGELO_P1_CACHED_DIGEST", True, environ=environ)


def p2_cpp_cad_bridge(environ=None):
    return flag_enabled("ANGELO_P2_CPP_CAD_BRIDGE", True, environ=environ)


def p2_cycles_prewarm(environ=None):
    return flag_enabled("ANGELO_P2_CYCLES_PREWARM", True, environ=environ)


def p2_treegen_instancing(environ=None):
    return flag_enabled("ANGELO_P2_TREEGEN_INSTANCING", True, environ=environ)


def mars_chronos(environ=None): return flag_enabled("ANGELO_MARS_CHRONOS", True, environ=environ)
def mars_mycelium(environ=None): return flag_enabled("ANGELO_MARS_MYCELIUM", True, environ=environ)
def mars_hydra(environ=None): return flag_enabled("ANGELO_MARS_HYDRA", True, environ=environ)
def mars_rt_oracle(environ=None): return flag_enabled("ANGELO_MARS_RT_ORACLE", True, environ=environ)
def mars_zero_copy(environ=None): return flag_enabled("ANGELO_MARS_ZERO_COPY", True, environ=environ)
def mars_aether_preview(environ=None): return flag_enabled("ANGELO_MARS_AETHER_PREVIEW", True, environ=environ)
def mars_forge_jit(environ=None): return flag_enabled("ANGELO_MARS_FORGE_JIT", True, environ=environ)
def mars_hybrid_solid(environ=None): return flag_enabled("ANGELO_MARS_HYBRID_SOLID", True, environ=environ)
def mars_silva_gpu(environ=None): return flag_enabled("ANGELO_MARS_SILVA_GPU", True, environ=environ)
def mars_diff_lookdev(environ=None): return flag_enabled("ANGELO_MARS_DIFF_LOOKDEV", True, environ=environ)
def mars_auto_settle(environ=None): return flag_enabled("ANGELO_MARS_AUTO_SETTLE", True, environ=environ)
def mars_speculative_3d(environ=None): return flag_enabled("ANGELO_MARS_SPECULATIVE_3D", True, environ=environ)
def mars_vault(environ=None): return flag_enabled("ANGELO_MARS_VAULT", True, environ=environ)
def mars_inverse_apvm(environ=None): return flag_enabled("ANGELO_MARS_INVERSE_APVM", True, environ=environ)
def mars_bifrost(environ=None): return flag_enabled("ANGELO_MARS_BIFROST", True, environ=environ)


def jupiter_photon_adjoint(environ=None): return flag_enabled("ANGELO_JUPITER_PHOTON_ADJOINT", True, environ=environ)
def jupiter_nrc(environ=None): return flag_enabled("ANGELO_JUPITER_NRC", True, environ=environ)
def jupiter_gaussian_proxy(environ=None): return flag_enabled("ANGELO_JUPITER_GAUSSIAN_PROXY", True, environ=environ)
def jupiter_nanite_dag(environ=None): return flag_enabled("ANGELO_JUPITER_NANITE_DAG", True, environ=environ)
def jupiter_geom_jit(environ=None): return flag_enabled("ANGELO_JUPITER_GEOM_JIT", True, environ=environ)
def jupiter_quad_retopo(environ=None): return flag_enabled("ANGELO_JUPITER_QUAD_RETOPO", True, environ=environ)
def jupiter_diff_xpbd(environ=None): return flag_enabled("ANGELO_JUPITER_DIFF_XPBD", True, environ=environ)
def jupiter_grammar_rlvr(environ=None): return flag_enabled("ANGELO_JUPITER_GRAMMAR_RLVR", True, environ=environ)
def jupiter_world_apvm(environ=None): return flag_enabled("ANGELO_JUPITER_WORLD_APVM", True, environ=environ)
def jupiter_swarm_crdt(environ=None): return flag_enabled("ANGELO_JUPITER_SWARM_CRDT", True, environ=environ)


def snapshot(environ=None):
    """Return dict of all active ablation flags for benchmark manifests and diagnostics."""
    return {k: flag_enabled(k, environ=environ) for k in FLAG_SPECS}


def carried_worker_env(environ):
    """Return validated perf/trace env switches from ``environ`` safe to forward to a worker process."""
    if not isinstance(environ, dict) and not hasattr(environ, "get"):
        return {}
    out = {}
    for name in FLAG_SPECS:
        value = environ.get(name)
        if value is None:
            continue
        tok = str(value).strip().lower()
        if tok in _TRUE_VALUES:
            out[name] = "1"
        elif tok in _FALSE_VALUES:
            out[name] = "0"
    log_path = environ.get("ANGELO_TRACE_LOG")
    if (isinstance(log_path, str) and 0 < len(log_path) <= 512
            and not any(ch in log_path for ch in ("\x00", "\r", "\n"))
            and log_path.endswith(".jsonl")):
        out["ANGELO_TRACE_LOG"] = log_path
    return out


def record_since(stage, t0, *, tool=None, extra=None, environ=None):
    """Record elapsed wall time since ``time.perf_counter()`` timestamp ``t0``."""
    record_trace(stage, (time.perf_counter() - float(t0)) * 1000.0, tool=tool, extra=extra, environ=environ)


def record_trace(stage, elapsed_ms, *, tool=None, extra=None, environ=None):
    """Append one compact JSONL telemetry event to ``ANGELO_TRACE_LOG`` when configured (never raises)."""
    env = os.environ if environ is None else environ
    if not flag_enabled("ANGELO_TRACE_TELEMETRY", True, environ=env):
        return
    log_path = str(env.get("ANGELO_TRACE_LOG") or "").strip()
    if not log_path:
        return
    try:
        rec = {
            "ts": round(time.time(), 4),
            "stage": str(stage),
            "ms": round(float(elapsed_ms), 3),
        }
        if tool:
            rec["tool"] = str(tool)
        if isinstance(extra, dict) and extra:
            rec["extra"] = extra
        line = json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n"
        with _TRACE_LOCK:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(line)
    except (OSError, TypeError, ValueError):
        pass
