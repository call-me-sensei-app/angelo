# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mars-Shot Adversarial Security, Chaos, Scale, Multi-Process, & Full Dispatch Wiring Stress Suite.

Exercises every v4.0.0 Mars Shot (MARS-01..MARS-15) and every wired host/MCP integration path:
1. MARS-07 (FORGE-JIT) + MARS-13 (VAULT): 32 adversarial escape/DoS vectors (JIT=1 & JIT=0),
   JIT==AST exact equivalence fuzzing, all 13 APVM Mars builtins validation & flag gating.
2. MARS-01 (CHRONOS): 1/3/7/random byte-boundary streaming parity, chunk-1 early-reject,
   and 5x concurrent 12-statement parallel DAG determinism.
3. MARS-02 (MYCELIUM) + MARS-03 (HYDRA-TREE): 6-zone >150-op auto-chunking, conflicting material
   isolation, STRICT/CLAMP/auto_ground_z, mid-tournament exception rollback, SHEET vs BEST,
   and PNG IHDR/IDAT/IEND CRC32 verification for K=2,3,5,8.
4. MARS-15 (BIFROST-IPC) + MARS-05 (ZERO-COPY) + MARS-13 (VAULT): real cross-process 25K-vert
   OS SharedMemory roundtrip with 0 leaks, 1-byte SHM tamper rejection & cleanup, SQLite vault
   disk persistence + 4-thread concurrency + all 6 core parametric macros non-default sweeps.
5. MARS-14 (INVERSE-APVM) + MARS-12 (SPECULATIVE-3D): 10-part nested/rotated/lumpy GLB
   decompile + compile + validate, and chaos draft backend (timeout/fence/syntax-repair/oracle).
6. MARS-06 (AETHER-TRACE) + MARS-10 (DIFF-LOOKDEV): full 3-OS GPU/denoiser/CPU_ONLY matrix,
   exception restoration, FINAL/F12/DELIVERABLE/PRODUCTION refusal, cycles_batch_render
   strict_samples early-stop guarantee, and 5-mood optimization from extreme dark & blown-out starts.
7. Full Wired Host Dispatch & Wire-Budget Matrix: coding_agent_dispatch (all branches Flag=1/0),
   angelo_server_mcp_unified, system_readiness, and 8-permutation <=8192B headless MCP parity.
"""

import ast
import concurrent.futures
import contextlib
import gc
import http.server
import importlib.util
import json
import math
import os
import random
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
import zlib
from multiprocessing import shared_memory
from pathlib import Path
from types import SimpleNamespace

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = _REPO_ROOT / "scripts" / "addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))

from angelo_agent import (
    apvm_lite,
    apvm_stream,
    coding_agent_dispatch,
    cycles_batch_render,
    external_mcp_tools,
    headless_fast_path,
    headless_mcp_contract,
    mars_aether_preview,
    mars_bifrost_ipc,
    mars_diff_lookdev,
    mars_grammar_vault,
    mars_hydra_tree,
    mars_inverse_apvm,
    mars_mycelium,
    mars_speculative_draft,
    mars_zero_copy,
    perf_flags,
    system_readiness,
    tool_specs,
)

SCN_HANDLE = "scn:0123456789abcdef0123456789abcdef:1"
SCN_BASE = {"write_set": [{"handle": SCN_HANDLE, "revision": "rev_1"}]}


def _validate_program_or_chunks(prog):
    """Extract host post actions and validate every emitted program/chunk with real tool_specs."""
    clean, host_post = headless_fast_path.extract_host_post_actions(prog)
    if "programs" in clean:
        validated_chunks = []
        mode = clean.get("mode", "APPLY")
        for chunk in clean["programs"]:
            validated_chunks.append(
                tool_specs.validate_call(
                    "angelo_scene_program",
                    {"mode": mode, "operations": chunk["operations"]},
                )
            )
        return validated_chunks, host_post
    return tool_specs.validate_call("angelo_scene_program", clean), host_post


def _euler_to_quat_xyz(rx, ry, rz):
    cx, sx = math.cos(rx * 0.5), math.sin(rx * 0.5)
    cy, sy = math.cos(ry * 0.5), math.sin(ry * 0.5)
    cz, sz = math.cos(rz * 0.5), math.sin(rz * 0.5)
    return [
        sx * cy * cz - cx * sy * sz,
        cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz,
        cx * cy * cz + sx * sy * sz,
    ]


def _make_box_tris(sx, sy, sz):
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    quads = (
        ((-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz)),
        ((-hx, -hy, hz), (-hx, hy, hz), (hx, hy, hz), (hx, -hy, hz)),
        ((-hx, -hy, -hz), (-hx, -hy, hz), (hx, -hy, hz), (hx, -hy, -hz)),
        ((-hx, hy, -hz), (hx, hy, -hz), (hx, hy, hz), (-hx, hy, hz)),
        ((-hx, -hy, -hz), (-hx, hy, -hz), (-hx, hy, hz), (-hx, -hy, hz)),
        ((hx, -hy, -hz), (hx, -hy, hz), (hx, hy, hz), (hx, hy, -hz)),
    )
    verts, faces = [], []
    for q in quads:
        b = len(verts)
        verts.extend(q)
        faces.extend(((b, b + 1, b + 2), (b, b + 2, b + 3)))
    return verts, faces


def _make_sphere_tris(r, *, segs=24, rings=12, lumpy=False):
    def _rad(th, ph):
        if not lumpy:
            return r
        return r * (1.0 + 0.38 * math.sin(3.0 * th) * math.sin(2.0 * ph) + 0.25 * math.cos(5.0 * th + 2.0 * ph))

    verts, faces = [(0.0, 0.0, _rad(0.0, 0.0))], []
    for ri in range(1, rings):
        ph = math.pi * ri / rings
        sp, cp = math.sin(ph), math.cos(ph)
        for si in range(segs):
            th = math.tau * si / segs
            rr = _rad(th, ph)
            verts.append((rr * sp * math.cos(th), rr * sp * math.sin(th), rr * cp))
    bot = len(verts)
    verts.append((0.0, 0.0, -_rad(0.0, math.pi)))
    for si in range(segs):
        sn = (si + 1) % segs
        faces.append((0, 1 + si, 1 + sn))
    for ri in range(rings - 2):
        r0, r1 = 1 + ri * segs, 1 + (ri + 1) * segs
        for si in range(segs):
            sn = (si + 1) % segs
            faces.extend(((r0 + si, r1 + si, r1 + sn), (r0 + si, r1 + sn, r0 + sn)))
    last = 1 + (rings - 2) * segs
    for si in range(segs):
        sn = (si + 1) % segs
        faces.append((last + si, bot, last + sn))
    return verts, faces


def _make_frustum_tris(r1, r2, h, *, segs=32):
    hh, verts, faces = h * 0.5, [], []
    for si in range(segs):
        th = math.tau * si / segs
        verts.append((r1 * math.cos(th), r1 * math.sin(th), -hh))
    for si in range(segs):
        th = math.tau * si / segs
        verts.append((r2 * math.cos(th), r2 * math.sin(th), hh))
    for si in range(segs):
        sn = (si + 1) % segs
        faces.extend(((si, sn, segs + sn), (si, segs + sn, segs + si)))
    bc, tc = len(verts), len(verts) + 1
    verts.extend(((0.0, 0.0, -hh), (0.0, 0.0, hh)))
    for si in range(segs):
        sn = (si + 1) % segs
        faces.extend(((bc, sn, si), (tc, segs + si, segs + sn)))
    return verts, faces


def _make_torus_tris(major, minor, *, maj_s=36, min_s=16):
    verts, faces = [], []
    for i in range(maj_s):
        u = math.tau * i / maj_s
        cu, su = math.cos(u), math.sin(u)
        for j in range(min_s):
            w = math.tau * j / min_s
            cw, sw = math.cos(w), math.sin(w)
            rr = major + minor * cw
            verts.append((rr * cu, rr * su, minor * sw))
    for i in range(maj_s):
        i1 = (i + 1) % maj_s
        for j in range(min_s):
            j1 = (j + 1) % min_s
            a, b, c, d = i * min_s + j, i1 * min_s + j, i1 * min_s + j1, i * min_s + j1
            faces.extend(((a, b, c), (a, c, d)))
    return verts, faces


def _pack_glb(meshes_spec, nodes_spec, materials_spec, root_nodes):
    bin_buf = bytearray()
    buffer_views, accessors, meshes = [], [], []
    for mname, verts, faces, mat_idx in meshes_spec:
        while len(bin_buf) % 4:
            bin_buf.append(0)
        v_off = len(bin_buf)
        for x, y, z in verts:
            bin_buf.extend(struct.pack("<fff", float(x), float(y), float(z)))
        bv_v = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": v_off, "byteLength": len(bin_buf) - v_off})
        acc_v = len(accessors)
        accessors.append({"bufferView": bv_v, "componentType": 5126, "count": len(verts), "type": "VEC3"})

        while len(bin_buf) % 4:
            bin_buf.append(0)
        i_off = len(bin_buf)
        flat_i = [int(idx) for tri in faces for idx in tri]
        for idx in flat_i:
            bin_buf.extend(struct.pack("<I", idx))
        bv_i = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": i_off, "byteLength": len(bin_buf) - i_off})
        acc_i = len(accessors)
        accessors.append({"bufferView": bv_i, "componentType": 5125, "count": len(flat_i), "type": "SCALAR"})

        prim = {"attributes": {"POSITION": acc_v}, "indices": acc_i, "mode": 4}
        if mat_idx is not None:
            prim["material"] = mat_idx
        meshes.append({"name": mname, "primitives": [prim]})

    while len(bin_buf) % 4:
        bin_buf.append(0)
    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": list(root_nodes)}],
        "nodes": nodes_spec,
        "meshes": meshes,
        "materials": materials_spec,
        "buffers": [{"byteLength": len(bin_buf)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    jb = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4:
        jb += b" "
    total = 12 + 8 + len(jb) + 8 + len(bin_buf)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<II", len(jb), 0x4E4F534A) + jb
        + struct.pack("<II", len(bin_buf), 0x004E4942) + bytes(bin_buf)
    )


def _verify_png_crc_and_chunks(tc, png_bytes):
    """Strictly parse PNG chunks and verify exact CRC32 on IHDR, every IDAT, and IEND."""
    tc.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"), "Missing PNG signature")
    pos, n, kinds, ihdr_dim = 8, len(png_bytes), [], None
    while pos + 12 <= n:
        clen = struct.unpack_from(">I", png_bytes, pos)[0]
        kind = png_bytes[pos + 4:pos + 8]
        cdata = png_bytes[pos + 8:pos + 8 + clen]
        stored_crc = struct.unpack_from(">I", png_bytes, pos + 8 + clen)[0]
        calc_crc = zlib.crc32(cdata, zlib.crc32(kind)) & 0xFFFFFFFF
        tc.assertEqual(stored_crc, calc_crc, f"PNG CRC32 mismatch on chunk {kind!r}")
        kinds.append(kind)
        if kind == b"IHDR":
            tc.assertEqual(clen, 13)
            w, h, depth, ctype, cm, fm, interlace = struct.unpack(">IIBBBBB", cdata)
            tc.assertEqual((depth, ctype, cm, fm, interlace), (8, 2, 0, 0, 0))
            ihdr_dim = (w, h)
        pos += 12 + clen
    tc.assertEqual(pos, n, "Trailing unparsed bytes after PNG chunks")
    tc.assertEqual(kinds[0], b"IHDR")
    tc.assertIn(b"IDAT", kinds)
    tc.assertEqual(kinds[-1], b"IEND")
    return ihdr_dim


def _make_rich_rgb_frame(w, h, *, seed=0, brightness=1.0, contrast=1.0):
    """Generate a deterministic structured RGB frame (checker + gradient + center hero patch)."""
    buf = bytearray(w * h * 3)
    for y in range(h):
        ny = y / max(h - 1, 1)
        for x in range(w):
            nx = x / max(w - 1, 1)
            in_hero = (0.22 <= nx <= 0.78) and (0.20 <= ny <= 0.80)
            checker = 1.0 if (((x // 6) + (y // 6) + seed) & 1) == 0 else -1.0
            if in_hero:
                r = 0.50 + 0.32 * contrast * checker + 0.14 * (nx - 0.5)
                g = 0.44 + 0.24 * contrast * (0.5 - ny) + 0.10 * ((seed % 3) * 0.25)
                b = 0.36 + 0.28 * contrast * (-checker)
            else:
                r = 0.18 + 0.08 * ny
                g = 0.20 + 0.08 * ny
                b = 0.24 + 0.10 * ny
            off = (y * w + x) * 3
            buf[off] = max(0, min(255, int(round(r * brightness * 255.0))))
            buf[off + 1] = max(0, min(255, int(round(g * brightness * 255.0))))
            buf[off + 2] = max(0, min(255, int(round(b * brightness * 255.0))))
    return bytes(buf)


def _mock_cycles_scene(*, device="GPU", denoiser_items=("OPENIMAGEDENOISE",), preview_items=None, prefs=None):
    def _prop(items):
        return SimpleNamespace(enum_items=[SimpleNamespace(identifier=x) for x in items])

    props = {
        "denoiser": _prop(denoiser_items),
        "preview_denoiser": _prop(denoiser_items if preview_items is None else preview_items),
        "denoising_input_passes": _prop(("RGB_ALBEDO_NORMAL", "ALBEDO_NORMAL")),
    }
    cycles = SimpleNamespace(
        device=device,
        samples=256,
        use_adaptive_sampling=False,
        adaptive_threshold=0.01,
        adaptive_min_samples=0,
        use_denoising=False,
        denoiser="OPENIMAGEDENOISE",
        denoising_use_gpu=False,
        denoising_input_passes="RGB_ALBEDO_NORMAL",
        denoising_prefilter="ACCURATE",
        denoising_quality="HIGH",
        max_bounces=12,
        diffuse_bounces=4,
        glossy_bounces=4,
        transmission_bounces=12,
        transparent_max_bounces=8,
        volume_bounces=2,
        caustics_reflective=True,
        caustics_refractive=True,
        use_denoise_early_stop=False,
        preview_denoiser="OPENIMAGEDENOISE",
        preview_denoising_upscale_quality="BALANCED",
        time_limit=0.0,
        use_layer_samples="USE",
        bl_rna=SimpleNamespace(properties=props),
    )
    img_settings = SimpleNamespace(
        file_format="PNG",
        color_mode="RGBA",
        color_depth="8",
        use_preview=True,
    )
    render = SimpleNamespace(
        engine="CYCLES",
        resolution_x=1920,
        resolution_y=1080,
        resolution_percentage=100,
        filepath="/tmp/out",
        use_file_extension=True,
        image_settings=img_settings,
        use_render_cache=True,
        use_auto_generate_texture_cache=True,
        use_compositing=False,
        use_sequencer=False,
        use_single_layer=False,
    )
    layer = SimpleNamespace(use=True, samples=0, path_from_id=lambda: 'view_layers["ViewLayer"]')
    return SimpleNamespace(
        cycles=cycles,
        render=render,
        cycles_preferences=prefs,
        view_layers=[layer],
        compositing_node_group=None,
        sequence_editor=None,
    )


def _snapshot_cycles_scene(scene):
    c_keys = (
        "device", "samples", "use_adaptive_sampling", "adaptive_threshold", "adaptive_min_samples",
        "use_denoising", "denoiser", "denoising_use_gpu", "denoising_input_passes",
        "denoising_prefilter", "denoising_quality", "max_bounces", "diffuse_bounces",
        "glossy_bounces", "transmission_bounces", "transparent_max_bounces", "volume_bounces",
        "caustics_reflective", "caustics_refractive", "use_denoise_early_stop",
        "preview_denoiser", "preview_denoising_upscale_quality",
    )
    r_keys = ("engine", "resolution_x", "resolution_y", "resolution_percentage")
    return (
        {k: getattr(scene.cycles, k) for k in c_keys},
        {k: getattr(scene.render, k) for k in r_keys},
    )


# =============================================================================
# 1. MARS-07 (FORGE-JIT) + MARS-13 (VAULT) Adversarial Security & Fuzzing
# =============================================================================


class TestForgeJitAndVaultAdversarialSecurity(unittest.TestCase):
    """32 sandbox-escape & DoS vectors (JIT=1 & JIT=0), equivalence fuzzing, & 13 Mars builtins."""

    ADVERSARIAL_VECTORS = (
        ("subclasses_escape", "x = ().__class__.__base__.__subclasses__()\nbox('B')"),
        ("gen_gi_frame", "g = (x for x in ())\nx = g.gi_frame\nbox('B')"),
        ("str_format_class", "s = '{0.__class__}'.format(())\nbox('B')"),
        ("fstr_width_10m", "s = f'{1:10000000}'\nbox('B')"),
        ("fstr_dynamic_width_10b", "w = 9999999999\ns = f'{1:{w}}'\nbox('B')"),
        ("list_imul_100k", "a = [1]\na *= 100000\nbox('B')"),
        ("list_slice_70k_direct", "a = [1] * 1000\na[0:1] = [1] * 70000\nbox('B')"),
        ("list_slice_split_80k", "b = [1] * 40000\na = [1] * 40000\na[0:1] = b\nbox('B')"),
        ("mutual_recursion_depth", "def f(n): return g(n + 1)\ndef g(n): return f(n + 1)\nf(0)\nbox('B')"),
        ("private_kwargs_unpack", "box(**{'_bad': 1})"),
        ("private_kwarg_direct", "box('B', _bad=1)"),
        ("from_math_dunder", "from math import __name__\nbox('B')"),
        ("from_math_star", "from math import *\nbox('B')"),
        ("import_builtins", "import builtins\nbox('B')"),
        ("import_os", "import os\nbox('B')"),
        ("str_replace_literal_5k", "s = 'a'.replace('a', 'b' * 5000)\nbox('B')"),
        ("str_replace_expand_10k", "s = ('a' * 100).replace('a', 'b' * 100)\nbox('B')"),
        ("str_join_expand_10k", "s = ','.join(['x' * 500] * 20)\nbox('B')"),
        ("pow_func_10000", "x = pow(2, 10000)\nbox('B')"),
        ("pow_op_10000", "x = 2 ** 10000\nbox('B')"),
        ("math_pow_10000", "x = math.pow(2, 10000)\nbox('B')"),
        ("inf_float_injection", "x = 1e308 * 10\nbox('B', at=(x, 0, 0))"),
        ("nan_float_injection", "x = (1e308 * 10) - (1e308 * 10)\nbox('B', size=x)"),
        ("range_500x500_loop_dos", "t = 0\nfor i in range(500):\n    for j in range(500):\n        t += 1\nbox('B')"),
        ("range_700x700_comp_dos", "xs = [i for i in range(700) for j in range(700) if i < 0]\nbox('B')"),
        ("while_true_loop", "while True:\n    pass\nbox('B')"),
        ("eval_builtin", "eval('1 + 1')\nbox('B')"),
        ("getattr_globals", "getattr(box, '__globals__')\nbox('B')"),
        ("list_extend_80k", "a = [1] * 40000\na.extend(a)\nbox('B')"),
        ("dict_update_80k", "d = {i: i for i in range(40000)}\ne = {i + 40000: i for i in range(40000)}\nd.update(e)\nbox('B')"),
        ("dict_unpack_80k", "d = {i: i for i in range(40000)}\ne = {i + 40000: i for i in range(40000)}\nf = {**d, **e}\nbox('B')"),
        ("control_char_nul", "box('B')\x00"),
    )

    def test_32_adversarial_escape_and_dos_vectors_blocked_both_jit_and_ast(self):
        self.assertGreaterEqual(len(self.ADVERSARIAL_VECTORS), 20)
        for jit_flag in ("1", "0"):
            env = {"ANGELO_MARS_FORGE_JIT": jit_flag, "ANGELO_MARS_CHRONOS": "0"}
            for name, script in self.ADVERSARIAL_VECTORS:
                t0 = time.perf_counter()
                with self.subTest(forge_jit=jit_flag, vector=name):
                    with self.assertRaises(apvm_lite.ApvmError, msg=f"Vector {name} bypassed FORGE_JIT={jit_flag}"):
                        apvm_lite.compile_script_to_program(script, environ=env)
                    self.assertLess(
                        time.perf_counter() - t0, 2.0,
                        f"Vector {name} under FORGE_JIT={jit_flag} exceeded 2s latency bound",
                    )

    def test_vault_save_macro_rejects_malicious_macros(self):
        malicious = (
            ("subclass_escape", "def build():\n    x = ().__class__.__base__.__subclasses__()\n    box('B')"),
            ("import_os", "import os\ndef build(): box('B')"),
            ("while_loop", "def build():\n    while True: pass"),
            ("eval_call", "def build():\n    eval('1+1')\n    box('B')"),
            ("private_attr", "def build():\n    x = box.__globals__\n    box('B')"),
            ("generator_frame", "def build():\n    g = (x for x in ())\n    return g.gi_frame"),
            ("control_char", "def build():\n    box('B')\x07"),
            ("syntax_error", "def build(:\n    box('B')"),
        )
        with mars_grammar_vault.GrammarVault(db_path=None, seed_core=True) as vault:
            before = len(vault.list_macros())
            for mname, src in malicious:
                with self.subTest(macro=mname):
                    with self.assertRaises(mars_grammar_vault.VaultSecurityError):
                        vault.save_macro(f"bad_{mname}", src)
            for bad_name in ("_private", "123start", "bad name!", "a" * 80):
                with self.assertRaises(ValueError):
                    vault.save_macro(bad_name, "box('B')")
            self.assertEqual(len(vault.list_macros()), before)

    def test_forge_jit_vs_ast_exact_equivalence_fuzzing(self):
        scripts = [
            # 1. Multi-function, defaults, recursion (depth 6), nested comps, dict/list mutations, trig, CSG, deliver
            """
import math as m
from math import sin as s_fn, cos, atan2

def harmonic(k, depth=4, amp=0.15):
    if depth <= 0:
        return amp * s_fn(k * 0.7)
    return 0.5 * harmonic(k + 1, depth - 1, amp * 0.8) + 0.02 * cos(k)

def build_pavilion(n=6, radius=2.6):
    cfg = {"r": radius, "h": 1.8}
    cfg2 = {**cfg, "cap": 0.25}
    grid_vals = [[round(cos(i * 0.4) * m.sin(j * 0.3), 4) for j in range(3)] for i in range(n)]
    even_map = {i: sum(grid_vals[i]) for i in range(n) if i % 2 == 0}
    tags = {f"p_{i}" for i in range(n)}
    arr = [0.2, 0.4, 0.6]
    arr[1] = 0.5
    arr[0] += 0.1
    arr.append(0.8)
    arr.extend([0.9])
    stone = mat("PavStone", color="#CFC7B8", rough=0.78, metal=0.0)
    bronze = mat("PavBronze", color=(0.76, 0.55, 0.22), rough=0.32, metal=0.92)
    base = box("PavBase", (6.0, 6.0, 0.3), at=(0, 0, 0.15), mat=stone).bevel(0.02, 2)
    cut = cyl("CenterWell", r=0.8, h=0.5, segs=16, at=(0, 0, 0.15))
    base = base - cut
    posts = []
    for i, ang in enumerate(angles(n)):
        if i == 99:
            break
        dz = harmonic(i, depth=3) + (0.04 if i in even_map else 0.0)
        h = cfg2["h"] + arr[i % len(arr)] * 0.2 + clamp(dz, -0.1, 0.1)
        x, y = radius * cos(ang), radius * m.sin(ang)
        p = cyl(f"Pillar_{i:02d}", r=0.14, h=h, segs=16, at=(x, y, 0.3 + h * 0.5),
                rot=(0.0, 0.0, atan2(y, x)), mat=bronze).shade("SMOOTH")
        posts.append(p)
    else:
        cap = torus("RingCap", major=radius, minor=cfg2["cap"] * 0.4, major_segs=24, minor_segs=8,
                    at=(0, 0, 0.3 + cfg2["h"] + 0.15), mat=stone)
        cap.parent(base)
    if len(tags) == n:
        posts[0].duplicate(at=(0, 0, 0.3 + cfg2["h"] * 0.5), scale=0.8, name="CenterPost")
    cam = camera("MainCam", at=(7.5, -7.5, 4.2), look_at=(0, 0, 1.1), lens=42)
    light("Key", kind="AREA", energy=300, at=(4, -4, 6), look_at=(0, 0, 1), color="#FFEBD2", size=2.0)
    sky(elevation_deg=28, rotation_deg=45, strength=1.0)
    measure("BOUNDS", base)
    assert_check("watertight", target=base)
    deliver(glb="pavilion.glb", renders=[shot("pavilion.png", camera=cam, res=(320, 240), samples=16)])

build_pavilion(6, 2.6)
""",
            # 2. Procedural mesh vertex/face builder with slicing, tuple unpack, fbm/lerp/smoothstep
            """
verts = []
faces = []
nx, ny = 8, 8
xs = linspace(-2.0, 2.0, nx)
ys = linspace(-2.0, 2.0, ny)
for j, y in enumerate(ys):
    for i, x in enumerate(xs):
        u, v = i / (nx - 1), j / (ny - 1)
        z = 0.25 * fbm(x * 0.5, y * 0.5, 0.0) + lerp(0.0, 0.3, smoothstep(0.1, 0.9, u))
        verts.append((round(x, 4), round(y, 4), round(z, 4)))
for j in range(ny - 1):
    for i in range(nx - 1):
        a = j * nx + i
        faces.append((a, a + 1, a + nx + 1, a + nx))
slice_check = [1, 2, 3, 4]
slice_check[1:3] = [20, 30]
offset_z = (slice_check[1] + slice_check[2]) * 0.001
m = checker_mat("GridMat", color1="#E0D8C8", color2="#30343A", scale=6.0)
mesh("Relief", verts=verts, faces=faces, at=(0, 0, offset_z), mat=m, uvs="SMART")
""",
        ]
        for idx, script in enumerate(scripts):
            with self.subTest(script_index=idx):
                p_jit, m_jit = apvm_lite.compile_script_with_meta(
                    script, base_args=SCN_BASE, environ={"ANGELO_MARS_FORGE_JIT": "1", "ANGELO_MARS_CHRONOS": "0"},
                )
                p_ast, m_ast = apvm_lite.compile_script_with_meta(
                    script, base_args=SCN_BASE, environ={"ANGELO_MARS_FORGE_JIT": "0", "ANGELO_MARS_CHRONOS": "0"},
                )
                self.assertEqual(m_jit["vm_mode"], "bytecode")
                self.assertEqual(m_ast["vm_mode"], "ast")
                self.assertEqual(p_jit["operations"], p_ast["operations"])
                self.assertEqual(p_jit.get("post"), p_ast.get("post"))
                _validate_program_or_chunks(p_jit)

    def test_all_13_mars_apvm_builtins_validate_and_flag_gate_cleanly(self):
        script_all_13 = """
m = fit_mat("FitGold", (0.88, 0.68, 0.24), material_hint="gold")
gear("Gear1", teeth=12, module=0.05, thickness=0.04, bore_r=0.06, at=(0, 0, 0.4), mat=m)
lathe("Vase1", [(0.1, 0.0), (0.3, 0.45), (0.15, 0.9)], segs=16, at=(2, 0, 0))
arch("Arch1", width=2.2, height=3.0, depth=0.5, thickness=0.3, segs=12, at=(-3, 0, 0))
tube("Pipe1", [(0, 0, 0), (0, 1, 0.5), (1, 1, 1)], radius=0.08, segs=8, at=(0, 3, 0))
loft("Loft1", [[(0,0,0),(1,0,0),(1,1,0),(0,1,0)], [(0.2,0.2,1),(0.8,0.2,1),(0.8,0.8,1),(0.2,0.8,1)]], at=(3, 3, 0))
stair("Stair1", steps=4, width=1.6, rise=0.18, run=0.3, at=(-3, 3, 0))
radial_tile("Tile1", radius=2.0, rings=2, sectors=8, thickness=0.04, at=(0, -3, 0))
s_node = smooth_union(sdf_box((1.0, 1.0, 1.0)), sdf_sphere(0.6, at=(0.4, 0.0, 0.0)), k=0.15)
solid("Solid1", s_node, resolution=16, at=(4, -2, 0.6), mat=m)
grove("English Oak", count=2, bounds=((-7, -7, 0), (-3, -3, 0)), detail="PROXY", seed=7)
vine(((-1, -1, 0), (1, 1, 2)), strands=2, wraps=1.5, leaf_count=6, name="Ivy1")
vault_use("fluted_column", name="EastCol", flutes=8, at=(6, 0, 0))
auto_camera("HeroCam", {"min": [-2, -2, 0], "max": [2, 2, 2]}, rule="THIRDS")
"""
        prog = apvm_lite.compile_script_to_program(script_all_13, base_args=SCN_BASE)
        validated, _ = _validate_program_or_chunks(prog)
        ops = prog["operations"] if "operations" in prog else [
            op for ch in prog["programs"] for op in ch["operations"]
        ]
        self.assertGreaterEqual(len(ops), 18)
        self.assertTrue(any(
            isinstance(op.get("parameters"), dict) and op["parameters"].get("name") == "EastCol_Plinth"
            for op in ops
        ))
        self.assertIsNotNone(validated)

        # Verify every single one of the 13 builtins disappears cleanly when its Mars flag is 0.
        flag_checks = (
            ("ANGELO_MARS_FORGE_JIT", "gear('G')"),
            ("ANGELO_MARS_FORGE_JIT", "lathe('L', [(0.1,0),(0.2,1)])"),
            ("ANGELO_MARS_FORGE_JIT", "arch('A')"),
            ("ANGELO_MARS_FORGE_JIT", "tube('T', [(0,0,0),(0,0,1)])"),
            ("ANGELO_MARS_FORGE_JIT", "loft('Lo', [[(0,0,0),(1,0,0),(1,1,0)],[(0,0,1),(1,0,1),(1,1,1)]])"),
            ("ANGELO_MARS_FORGE_JIT", "stair('St')"),
            ("ANGELO_MARS_FORGE_JIT", "radial_tile('RT')"),
            ("ANGELO_MARS_HYBRID_SOLID", "solid('S', smooth_union(sdf_box((1,1,1)), sdf_sphere(0.5), k=0.1))"),
            ("ANGELO_MARS_SILVA_GPU", "grove('English Oak', count=1, bounds=((-4,-4,0),(4,4,0)))"),
            ("ANGELO_MARS_SILVA_GPU", "vine(((-1,-1,0),(1,1,2)))"),
            ("ANGELO_MARS_DIFF_LOOKDEV", "auto_camera('C', {'min':[-1,-1,0],'max':[1,1,1]})"),
            ("ANGELO_MARS_DIFF_LOOKDEV", "fit_mat('M', (0.5, 0.5, 0.5))"),
            ("ANGELO_MARS_VAULT", "vault_use('fluted_column')"),
        )
        for flag, snippet in flag_checks:
            with self.subTest(flag=flag, snippet=snippet):
                with self.assertRaises(apvm_lite.ApvmError) as ctx:
                    apvm_lite.compile_script_to_program(snippet, environ={flag: "0", "ANGELO_MARS_CHRONOS": "0"})
                self.assertIn("Undefined name", str(ctx.exception))


# =============================================================================
# 2. MARS-01 (CHRONOS) Byte-Boundary Streaming & DAG Race Stress
# =============================================================================


class TestChronosByteBoundaryAndDagRaceStress(unittest.TestCase):
    """Byte-boundary streaming parity, chunk-1 early-reject, and 5x concurrent DAG stress."""

    COMPLEX_SCRIPT = '''# Leading file comment with : and [unclosed
header = """Triple double-quoted string
with # fake comment inside
and embedded "quotes" and def fake():
"""
note = \'\'\'Single triple-quoted
string with 'inner' quotes
\'\'\'
cfg = {
    "radii": [
        0.2,
        0.35,
        0.5,
    ],
    "label": "arch#1:main",
}

def place_column(idx, r):  # trailing comment on def header
    x = idx * 1.5
    tag = f"Col_{idx:02d}_{r:.2f}"
    if idx == 0:  # trailing comment on if header
        cyl(tag, r=r, h=2.0, at=(x, 0, 1.0))
    elif idx == 1:  # trailing comment on elif
        cyl(tag, r=r * 1.1, h=2.2, at=(x, 0, 1.1))
    else:  # trailing comment on else
        cyl(tag, r=r * 0.9, h=1.8, at=(x, 0, 0.9))

total = 1 + \\
    2 + \\
    3

for i, rad in enumerate(cfg["radii"]):  # trailing comment on for header
    place_column(i, rad)
else:
    box(f"Plinth_{total}", (5.0, 1.5, 0.2), at=(1.5, 0, 0.1))
'''

    def test_streaming_1_3_7_and_random_chunk_boundaries_exact_ast_parity(self):
        single = apvm_stream.ChronosStreamSession()
        ev_s = single.feed(self.COMPLEX_SCRIPT) + single.finish()
        self.assertFalse(single.aborted, f"Single-shot aborted: {single.errors}")
        self.assertTrue(any(e.kind == "complete" for e in ev_s))
        ref_dumps = [ast.dump(st, include_attributes=False) for st in single.statements]
        ref_lines = [getattr(st, "lineno", None) for st in single.statements]
        self.assertEqual(len(ref_dumps), 6)

        def _chunk_fixed(text, step):
            return [text[i:i + step] for i in range(0, len(text), step)]

        def _chunk_random(text, seed):
            rng, pos, out = random.Random(seed), 0, []
            while pos < len(text):
                k = rng.randint(1, 19)
                out.append(text[pos:pos + k])
                pos += k
            return out

        chunk_plans = [
            ("1-byte", _chunk_fixed(self.COMPLEX_SCRIPT, 1)),
            ("3-byte", _chunk_fixed(self.COMPLEX_SCRIPT, 3)),
            ("7-byte", _chunk_fixed(self.COMPLEX_SCRIPT, 7)),
            ("rand-seed-1", _chunk_random(self.COMPLEX_SCRIPT, 101)),
            ("rand-seed-2", _chunk_random(self.COMPLEX_SCRIPT, 202)),
            ("rand-seed-3", _chunk_random(self.COMPLEX_SCRIPT, 303)),
        ]
        for label, chunks in chunk_plans:
            with self.subTest(chunking=label):
                cs = apvm_stream.ChronosStreamSession()
                events = []
                for ch in chunks:
                    events.extend(cs.feed(ch))
                events.extend(cs.finish())
                self.assertFalse(cs.aborted, f"{label} aborted: {cs.errors}")
                self.assertEqual([ast.dump(st, include_attributes=False) for st in cs.statements], ref_dumps)
                self.assertEqual([getattr(st, "lineno", None) for st in cs.statements], ref_lines)
                self.assertEqual(events[-1].kind, "complete")

    def test_chunk_1_early_reject_before_rest_of_stream(self):
        poison_cases = (
            ("syntax_bracket", "x = [1, 2)]\n"),
            ("syntax_header", "def 123bad(a, b):\n"),
            ("syntax_expr", "x = 1 + * 2\n"),
            ("while_true", "while True:\n"),
            ("import_os", "import os\n"),
            ("private_attr", "x = box.__class__\n"),
            ("control_char", "box('A')\x07\n"),
        )
        tail_chunk = "box('HealthyAfterPoison', (1, 1, 1), at=(0, 0, 0.5))\n"
        for label, bad_chunk in poison_cases:
            with self.subTest(case=label):
                cs = apvm_stream.ChronosStreamSession()
                ev1 = cs.feed(bad_chunk)
                self.assertTrue(cs.aborted, f"{label} did not abort on chunk 1")
                self.assertTrue(any(e.kind == "early_reject" for e in ev1), f"{label} missing early_reject")
                self.assertEqual(cs.feed(tail_chunk), [])
                self.assertEqual(cs.finish(), [])
                self.assertEqual(len(cs.statements), 0)

    def test_execute_parallel_dag_12_stmt_concurrent_determinism_5_runs(self):
        dag_script = """
m_steel = mat("DagSteel", color="#88929C", rough=0.3, metal=0.9)
m_stone = mat("DagStone", color="#C8C0B0", rough=0.8, metal=0.0)
gv1, gf1 = gear_mesh(teeth=12, module=0.05, thickness=0.04, bore_r=0.06)
gv2, gf2 = gear_mesh(teeth=16, module=0.04, thickness=0.04, bore_r=0.08)
lv1, lf1 = lathe_mesh([(0.1, 0.0), (0.3, 0.5), (0.15, 1.0)], segs=18)
av1, af1 = arch_mesh(width=2.0, height=2.6, depth=0.5, thickness=0.3, segs=14)
g1 = mesh("GearA", verts=gv1, faces=gf1, at=(-2.0, 0.0, 0.4), mat=m_steel)
g2 = mesh("GearB", verts=gv2, faces=gf2, at=(2.0, 0.0, 0.4), mat=m_steel)
v1 = mesh("VaseA", verts=lv1, faces=lf1, at=(0.0, -2.0, 0.0), mat=m_stone)
a1 = mesh("ArchA", verts=av1, faces=af1, at=(0.0, 2.0, 0.0), mat=m_stone)
cam = camera("DagCam", at=(6, -6, 4), look_at=(0, 0, 1), lens=45)
deliver(glb="dag_scene.glb", renders=[shot("dag.png", camera=cam, res=(320, 240), samples=16)])
"""
        dag = apvm_stream.analyze_statement_dag(dag_script)
        self.assertEqual(len(dag["nodes"]), 12)
        self.assertGreaterEqual(dag["max_parallelism"], 4)

        seq = apvm_stream.execute_parallel_dag(
            dag_script, max_workers=1, use_bytecode=True, scene_handle=SCN_HANDLE,
            environ={"ANGELO_MARS_CHRONOS": "0", "ANGELO_MARS_FORGE_JIT": "1"},
        )
        self.assertEqual(seq["mode"], "sequential")

        runs = []
        for _ in range(5):
            r = apvm_stream.execute_parallel_dag(
                dag_script, max_workers=4, use_bytecode=True, scene_handle=SCN_HANDLE,
                environ={"ANGELO_MARS_CHRONOS": "1", "ANGELO_MARS_FORGE_JIT": "1"},
            )
            self.assertEqual(r["mode"], "parallel_dag")
            self.assertGreaterEqual(r["parallel_waves"], 2)
            runs.append(r)

        for ri, r in enumerate(runs):
            self.assertEqual(r["ops"], seq["ops"], f"Concurrent DAG run #{ri} diverged from sequential ops")
            self.assertEqual(r["post"], seq["post"], f"Concurrent DAG run #{ri} diverged from sequential post")
            if ri > 0:
                self.assertEqual(r["ops"], runs[0]["ops"])
                self.assertEqual(r["post"], runs[0]["post"])


# =============================================================================
# 3. MARS-02 (MYCELIUM) + MARS-03 (HYDRA-TREE) Failure-Mode & Scale Stress
# =============================================================================


class TestMyceliumAndHydraScaleAndFailureStress(unittest.TestCase):
    """MYCELIUM >150-op chunking/isolation/spatial fixes & HYDRA-TREE rollback/PNG CRC stress."""

    def test_mycelium_6_zone_scale_chunking_material_isolation_and_determinism(self):
        palette = {"Granite": {"color": "#7E7A72", "rough": 0.82, "metal": 0.0}}
        zones = []
        for zi in range(6):
            x0 = zi * 12.0
            lines = []
            if zi == 0:
                lines.append('b = mat("Brass", color="#D4AF37", rough=0.28, metal=0.92)')
                mat_expr = "b"
            elif zi == 1:
                lines.append('b = mat("Brass", color="#1C4ED8", rough=0.85, metal=0.05)')
                mat_expr = "b"
            else:
                mat_expr = '"Granite"'
            for bi in range(28):
                sx = round(0.35 + 0.012 * bi, 4)
                lx = round(x0 + (bi % 7) * 1.15, 3)
                ly = round((bi // 7) * 1.15, 3)
                lines.append(f'box("Block_{zi}_{bi}", ({sx}, 0.45, 0.6), at=({lx}, {ly}, 0.3), mat={mat_expr})')
            zones.append({
                "name": f"District_{zi}",
                "script": "\n".join(lines),
                "bounds": [[x0 - 1.0, -1.0, 0.0], [x0 + 9.0, 5.5, 2.0]],
                "ground_z": 0.0,
            })

        res4 = mars_mycelium.compile_spatial_zones(zones, palette=palette, max_workers=4, bounds_mode="STRICT")
        res1 = mars_mycelium.compile_spatial_zones(zones, palette=palette, max_workers=1, bounds_mode="STRICT")
        self.assertEqual(res4["program"], res1["program"])

        prog = res4["program"]
        self.assertIn("programs", prog)
        self.assertGreaterEqual(len(prog["programs"]), 2)
        self.assertGreater(res4["stats"]["emitted_ops"], 150)

        # Every chunk MUST validate standalone via tool_specs.validate_call!
        for ci, chunk in enumerate(prog["programs"]):
            validated = tool_specs.validate_call(
                "angelo_scene_program", {"mode": "APPLY", "operations": chunk["operations"]},
            )
            self.assertGreater(len(validated["operations"]), 0, f"Chunk {ci} empty")
            self.assertLessEqual(len(validated["operations"]), mars_mycelium.MAX_OPS)

        # Conflicting 'Brass' between District_0 and District_1 must be isolated cleanly.
        conflicts = res4["materials"]["conflicts_renamed"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["zone"], "District_1")
        self.assertEqual(conflicts[0]["original"], "Brass")
        self.assertTrue(conflicts[0]["renamed"].startswith("Brass__"))
        self.assertIn("Granite", res4["materials"]["shared_across_zones"])
        self.assertTrue(res4["spatial_contract"]["ok"])

    def test_mycelium_bounds_strict_clamp_and_auto_ground_z(self):
        overflow_zone = [{
            "name": "OverflowPlaza",
            "script": 'box("HugeTower", (6.0, 6.0, 4.0), at=(5.0, 4.0, 3.0))',
            "bounds": [[0.0, 0.0, 0.0], [3.0, 3.0, 2.0]],
        }]
        with self.assertRaises(mars_mycelium.MyceliumError):
            mars_mycelium.compile_spatial_zones(overflow_zone, bounds_mode="STRICT", max_workers=1)

        clamped = mars_mycelium.compile_spatial_zones(overflow_zone, bounds_mode="CLAMP", max_workers=1)
        z_rep = clamped["zones"][0]
        self.assertTrue(z_rep["clamped"])
        sb = z_rep["scene_bounds"]
        for ax in range(3):
            self.assertGreaterEqual(sb["min"][ax], 0.0 - 1e-3)
            self.assertLessEqual(sb["max"][ax], [3.0, 3.0, 2.0][ax] + 1e-3)

        # auto_ground_z fixes both floating and sunken zones cleanly onto ground_z=0.5.
        ground_zones = [
            {"name": "FloatingZone", "script": 'box("Float", (1, 1, 1), at=(0, 0, 4.0))', "ground_z": 0.5},
            {"name": "SunkenZone", "script": 'box("Sunk", (1, 1, 1), at=(5, 0, -2.0))', "ground_z": 0.5},
        ]
        grounded = mars_mycelium.compile_spatial_zones(ground_zones, auto_ground_z=True, max_workers=2)
        self.assertTrue(grounded["spatial_contract"]["ok"])
        for zr in grounded["zones"]:
            self.assertTrue(zr["grounded"])
            self.assertAlmostEqual(zr["ground_delta_z"], 0.0, places=3)
            self.assertNotAlmostEqual(zr["auto_grounded_shift_z"], 0.0, places=2)
            self.assertAlmostEqual(zr["scene_bounds"]["min"][2], 0.5, places=3)

    def test_hydra_mid_tournament_exception_restores_base_cleanly(self):
        scene_state = {"objects": ["BaseFloor", "HeroStatue"], "exposure": 0.0, "sun_az": 30.0}
        original_snapshot = json.loads(json.dumps(scene_state))
        checkpoints = {}
        restore_calls = []

        def _ckpt(name):
            checkpoints[name] = json.loads(json.dumps(scene_state))

        def _restore(name):
            restore_calls.append(name)
            scene_state.clear()
            scene_state.update(json.loads(json.dumps(checkpoints[name])))

        def _apply(variant):
            scene_state["objects"].append(f"Var_{variant['id']}")
            scene_state["exposure"] = variant["exposure"]
            if variant["id"] == "v2":
                raise RuntimeError("Simulated mid-tournament GPU fault on variant #2")

        def _render(variant):
            return (64, 64, _make_rich_rgb_frame(64, 64, seed=1))

        variants = [
            {"id": "v1", "label": "Warm", "exposure": 0.2},
            {"id": "v2", "label": "Faulty", "exposure": 9.9},
            {"id": "v3", "label": "Cool", "exposure": -0.3},
        ]
        with self.assertRaisesRegex(RuntimeError, "mid-tournament GPU fault"):
            mars_hydra_tree.run_hydra_tournament(
                variants, apply_fn=_apply, render_fn=_render,
                checkpoint_fn=_ckpt, restore_fn=_restore,
                base_checkpoint="hydra_base", tile_size=(64, 64),
            )
        self.assertIn("hydra_base", restore_calls)
        self.assertEqual(scene_state, original_snapshot)

    def test_hydra_pick_sheet_vs_best_and_png_crc_verification_k_2_3_5_8(self):
        for k in (2, 3, 5, 8):
            with self.subTest(k=k):
                base_state = {"active": "base", "tags": ["orig"]}
                state = json.loads(json.dumps(base_state))
                ckpts = {}

                def _ckpt(name):
                    ckpts[name] = json.loads(json.dumps(state))

                def _restore(name):
                    state.clear()
                    state.update(json.loads(json.dumps(ckpts[name])))

                def _apply(v):
                    state["active"] = v["id"]
                    state["tags"].append(v["id"])

                # Make variant index (k - 1) have richest contrast & ideal mid exposure so ranking is clear.
                def _render(v):
                    idx = v["idx"]
                    if idx == k - 1:
                        return (64, 64, _make_rich_rgb_frame(64, 64, seed=idx, brightness=1.0, contrast=1.0))
                    return (64, 64, _make_rich_rgb_frame(64, 64, seed=idx, brightness=0.15 + 0.05 * idx, contrast=0.1))

                variants = [{"id": f"v{i}", "idx": i, "label": f"Look_{i}"} for i in range(k)]

                # 1. pick="SHEET" must leave base scene 100% untouched!
                res_sheet = mars_hydra_tree.run_hydra_tournament(
                    variants, apply_fn=_apply, render_fn=_render,
                    checkpoint_fn=_ckpt, restore_fn=_restore,
                    pick="SHEET", tile_size=(64, 48),
                )
                self.assertFalse(res_sheet["committed"])
                self.assertIsNone(res_sheet["committed_index"])
                self.assertEqual(state, base_state)

                # Verify PNG chunk structure, exact CRC32, dimensions, and lossless decode!
                png = res_sheet["contact_sheet_png"]
                ihdr_w, ihdr_h = _verify_png_crc_and_chunks(self, png)
                n_cols = 2 if k <= 4 else min(4, math.ceil(math.sqrt(k)))
                n_rows = math.ceil(k / n_cols)
                exp_w = 8 + n_cols * (64 + 8 + 8)
                exp_h = 8 + n_rows * (48 + 16 + 8 + 8)
                self.assertEqual((ihdr_w, ihdr_h), (exp_w, exp_h))
                self.assertEqual(res_sheet["contact_sheet_size"], [exp_w, exp_h])
                dw, dh, drgb = mars_hydra_tree.decode_png_rgb(png)
                self.assertEqual((dw, dh), (exp_w, exp_h))
                self.assertEqual(len(drgb), exp_w * exp_h * 3)

                # 2. pick="BEST" must commit ONLY Rank #1!
                res_best = mars_hydra_tree.run_hydra_tournament(
                    variants, apply_fn=_apply, render_fn=_render,
                    checkpoint_fn=_ckpt, restore_fn=_restore,
                    pick="BEST", tile_size=(64, 48),
                )
                self.assertTrue(res_best["committed"])
                win_idx = res_best["winner"]["index"]
                self.assertEqual(res_best["committed_index"], win_idx)
                self.assertEqual(state["active"], f"v{win_idx}")
                self.assertEqual(state["tags"], ["orig", f"v{win_idx}"])


# =============================================================================
# 4. MARS-15 (BIFROST-IPC) + MARS-05 (ZERO-COPY) + MARS-13 (VAULT) Stress
# =============================================================================


class TestBifrostZeroCopyVaultMultiprocessAndTamperStress(unittest.TestCase):
    """Real cross-process 25K-vert SHM IPC, 1-byte tamper detection, & SQLite vault stress."""

    def test_real_cross_process_25k_vert_mesh_shm_and_zero_leaks(self):
        child_code = f"""
import json, sys
sys.path.insert(0, {str(_ADDONS_CORE)!r})
from angelo_agent import mars_bifrost_ipc

nx, ny = 250, 100  # exactly 25,000 vertices, 24,651 quad faces, 98,604 UVs
verts = [(round(i * 0.04, 4), round(j * 0.05, 4), round(((i + j) % 17) * 0.01, 4))
         for j in range(ny) for i in range(nx)]
faces = [(j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i)
         for j in range(ny - 1) for i in range(nx - 1)]
uvs = [((i / 249.0), (j / 99.0)) for f in faces for idx in f for i, j in ((idx % nx, idx // nx),)]

ch = mars_bifrost_ipc.BifrostChannel(checksum="blake2b", prefix="angmp_")
tok = ch.put_mesh(verts, faces, uvs)
sys.stdout.write(json.dumps(tok) + "\\n")
sys.stdout.flush()
# Hold handle until parent confirms read (guarantees Windows + POSIX parity).
sys.stdin.readline()
ch.close()
"""
        proc = subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        token = None
        unlinked = False
        try:
            read_box = []
            reader = threading.Thread(target=lambda: read_box.append(proc.stdout.readline()), daemon=True)
            reader.start()
            reader.join(timeout=10.0)
            if reader.is_alive():
                proc.kill()
                _o, err = proc.communicate(timeout=5)
                self.fail(f"Child timed out emitting SHM token; stderr={err}")
            line = read_box[0] if read_box else ""
            if not line.strip():
                _o, err = proc.communicate(timeout=5)
                self.fail(f"Child emitted no token; rc={proc.returncode} stderr={err}")
            token = json.loads(line)
            self.assertTrue(mars_bifrost_ipc.is_bifrost_token(token))

            parent_ch = mars_bifrost_ipc.BifrostChannel(registry=mars_bifrost_ipc.BifrostRegistry())
            with parent_ch.get_mesh(token, unlink=True) as view:
                unlinked = True
                self.assertEqual(view.n_verts, 25000)
                self.assertEqual(view.n_faces, 249 * 99)
                self.assertEqual(view.n_loops, 249 * 99 * 4)
                self.assertTrue(view.has_uvs)
                va = view.verts_array()
                la = view.loops_array()
                ua = view.uvs_array()
                # Verify first, middle, and last vertices & faces match exact child coordinates.
                self.assertAlmostEqual(float(va[0]), 0.0, places=4)
                self.assertAlmostEqual(float(va[1]), 0.0, places=4)
                last_v = 24999 * 3
                self.assertAlmostEqual(float(va[last_v]), round(249 * 0.04, 4), places=3)
                self.assertAlmostEqual(float(va[last_v + 1]), round(99 * 0.05, 4), places=3)
                self.assertEqual([int(la[0]), int(la[1]), int(la[2]), int(la[3])], [0, 1, 251, 250])
                self.assertAlmostEqual(float(ua[0]), 0.0, places=4)

                # Also verify zero-copy commit onto a mock Blender Mesh datablock.
                class _BufColl:
                    def __init__(self):
                        self.count = 0
                        self.written = {}
                    def add(self, n):
                        self.count += n
                    def foreach_set(self, attr, buf):
                        self.written[attr] = len(buf)

                uv_layer_data = _BufColl()
                fake_mesh = SimpleNamespace(
                    vertices=_BufColl(), loops=_BufColl(), polygons=_BufColl(),
                    uv_layers=SimpleNamespace(get=lambda _n: None, new=lambda name="UVMap", do_init=False: SimpleNamespace(data=uv_layer_data)),
                    update=lambda calc_edges=True: None,
                )
                commit_res = mars_zero_copy.commit_contiguous_mesh(fake_mesh, view, shade="SMOOTH")
                self.assertTrue(commit_res["zero_copy"])
                self.assertEqual(commit_res["n_verts"], 25000)
                self.assertEqual(commit_res["n_faces"], 249 * 99)
                self.assertEqual(fake_mesh.vertices.written["co"], 25000 * 3)
                self.assertEqual(uv_layer_data.written["uv"], 249 * 99 * 4 * 2)

            _out, stderr_txt = proc.communicate("DONE\n", timeout=10)
            self.assertEqual(proc.returncode, 0, f"Child exited {proc.returncode}: {stderr_txt}")
        finally:
            if token is not None and not unlinked:
                try:
                    mars_bifrost_ipc.BifrostRegistry().release(token["__bifrost_shm__"], unlink=True)
                except Exception:  # noqa: BLE001
                    pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.communicate(timeout=5)
                except Exception:  # noqa: BLE001
                    pass
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    stream.close()

        # Verify 0 leaked OS SharedMemory segments!
        self.assertIsNotNone(token)
        with self.assertRaises(FileNotFoundError):
            shm = shared_memory.SharedMemory(name=token["__bifrost_shm__"], create=False)
            shm.close()
            shm.unlink()

    def test_shm_single_byte_tamper_rejected_and_unlinked_all_checksums(self):
        verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
        faces = [(0, 1, 2, 3)]
        for algo in ("blake2b", "sha256", "crc32"):
            reg = mars_bifrost_ipc.BifrostRegistry()
            ch = mars_bifrost_ipc.BifrostChannel(checksum=algo, registry=reg, prefix="angtp_")
            # 1. Tamper raw bytes -> get_bytes rejects & unlinks cleanly
            tok_b = ch.put_bytes(b"A" * 40960)
            seg_b = tok_b["__bifrost_shm__"]
            ext = mars_bifrost_ipc._open_shm(name=seg_b, create=False)
            try:
                ext.buf[20480] ^= 0xFF
            finally:
                ext.close()
            with self.assertRaises(mars_bifrost_ipc.BifrostIntegrityError):
                ch.get_bytes(tok_b, unlink=True)
            self.assertEqual(ch.active_count(), 0)
            with self.assertRaises(FileNotFoundError):
                s = mars_bifrost_ipc._open_shm(name=seg_b, create=False)
                s.close()

            # 2. Tamper mesh buffer -> get_mesh rejects & unlinks cleanly
            tok_m = ch.put_mesh(verts, faces)
            seg_m = tok_m["__bifrost_shm__"]
            ext2 = mars_bifrost_ipc._open_shm(name=seg_m, create=False)
            try:
                ext2.buf[mars_zero_copy.HEADER_SIZE + 3] ^= 0x01
            finally:
                ext2.close()
            with self.assertRaises(mars_bifrost_ipc.BifrostIntegrityError):
                ch.get_mesh(tok_m, unlink=True)
            self.assertEqual(ch.active_count(), 0)
            with self.assertRaises(FileNotFoundError):
                s = mars_bifrost_ipc._open_shm(name=seg_m, create=False)
                s.close()

            # 3. Tamper buffer -> get_view rejects & unlinks cleanly
            tok_v = ch.put_bytes(b"Z" * 40960)
            seg_v = tok_v["__bifrost_shm__"]
            ext3 = mars_bifrost_ipc._open_shm(name=seg_v, create=False)
            try:
                ext3.buf[0] ^= 0x80
            finally:
                ext3.close()
            with self.assertRaises(mars_bifrost_ipc.BifrostIntegrityError):
                with ch.get_view(tok_v, unlink=True):
                    pass
            self.assertEqual(ch.active_count(), 0)
            with self.assertRaises(FileNotFoundError):
                s = mars_bifrost_ipc._open_shm(name=seg_v, create=False)
                s.close()

    def test_vault_disk_persistence_4_thread_concurrency_and_all_6_core_macros_sweep(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "stress_vault.sqlite3"
            custom_src = (
                '"""Parametric stepped plinth."""\n'
                'def build(name="Plinth", w=1.2, h=0.4, at=(0.0, 0.0, 0.0)):\n'
                '    box(name, (w, w, h), at=(at[0], at[1], at[2] + h * 0.5))\n'
            )
            with mars_grammar_vault.GrammarVault(db_path=db_path, seed_core=True) as v1:
                saved = v1.save_macro("stepped_plinth", custom_src, tags=("plinth", "pedestal"), domain="ARCHITECTURE")
                cid1 = saved["content_id"]

            # Reopen on-disk SQLite DB across a fresh instance & verify persistence + 4-thread concurrency!
            with mars_grammar_vault.GrammarVault(db_path=db_path, seed_core=True) as v2:
                rec = v2.get_macro("stepped_plinth")
                self.assertIsNotNone(rec)
                self.assertEqual(rec["content_id"], cid1)

                errors = []

                def _worker(tid):
                    try:
                        for step in range(8):
                            mname = f"thr_{tid}_macro_{step}"
                            src = (
                                f'def build(name="M_{tid}_{step}", s={0.5 + 0.1 * step:.2f}):\n'
                                '    box(name, (s, s, s), at=(0, 0, s * 0.5))\n'
                            )
                            v2.save_macro(mname, src, tags=("concurrent", f"t{tid}"), domain="STRESS")
                            hits = v2.search_macros("fluted column", limit=4)
                            assert hits and hits[0]["name"] == "fluted_column"
                            inst = v2.instantiate_macro(mname, compile_ops=True, optimize=False)
                            assert len(inst["operations"]) >= 1
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"thread {tid}: {type(exc).__name__}: {exc}")

                threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join(timeout=20)
                self.assertEqual(errors, [])
                self.assertEqual(len(v2.list_macros(domain="STRESS")), 32)

                # Compile & validate ALL 6 core parametric macros with non-default parameter sweeps!
                core_sweeps = (
                    ("fluted_column", {"name": "IonicEast", "radius": 0.48, "height": 4.8, "flutes": 16, "flute_depth": 0.03, "at": [2.0, -1.0, 0.0], "mat_color": "#E2DACB"}),
                    ("stone_arch", {"name": "GateArch", "span": 3.4, "rise": 1.6, "thickness": 0.55, "depth": 0.7, "voussoirs": 15, "pier_height": 2.2, "at": [-2.0, 1.0, 0.0]}),
                    ("involute_gear", {"name": "DriveCog", "teeth": 18, "module": 0.06, "thickness": 0.18, "bore_radius": 0.14, "at": [0.0, 2.0, 0.5]}),
                    ("spiral_stair", {"name": "TowerStair", "steps": 18, "inner_r": 0.22, "outer_r": 1.4, "height": 4.0, "turns": 1.25, "at": [4.0, 4.0, 0.0]}),
                    ("radial_medallion", {"name": "SunRosette", "radius": 0.85, "petals": 16, "depth": 0.12, "at": [0.0, 0.0, 1.5]}),
                    ("hanging_lantern", {"name": "CourtyardLamp", "radius": 0.30, "body_height": 0.55, "chain_links": 7, "at": [1.0, 1.0, 3.2], "glow_color": "#FFD180"}),
                )
                for mname, params in core_sweeps:
                    with self.subTest(core_macro=mname):
                        inst = v2.instantiate_macro(mname, compile_ops=True, optimize=True, **params)
                        self.assertGreaterEqual(len(inst["operations"]), 2)
                        _validate_program_or_chunks(inst["program"])
                        self.assertTrue(
                            any(
                                isinstance(op.get("parameters"), dict)
                                and str(op["parameters"].get("name") or "").startswith(params["name"])
                                for op in inst["operations"]
                            ),
                            f"Custom name {params['name']!r} not propagated in {mname}",
                        )


# =============================================================================
# 5. MARS-14 (INVERSE-APVM) + MARS-12 (SPECULATIVE-3D) Complex & Chaos Stress
# =============================================================================


class TestInverseApvmAndSpeculative3dChaosStress(unittest.TestCase):
    """10-part nested/rotated/lumpy GLB decompilation & chaos draft-backend orchestration."""

    def test_inverse_apvm_10_part_nested_rotated_glb_roundtrip_and_validate(self):
        mats = [
            {"name": "Limestone", "pbrMetallicRoughness": {"baseColorFactor": [0.72, 0.69, 0.63, 1.0], "metallicFactor": 0.0, "roughnessFactor": 0.8}},
            {"name": "BurnishedCopper", "pbrMetallicRoughness": {"baseColorFactor": [0.85, 0.46, 0.24, 1.0], "metallicFactor": 0.92, "roughnessFactor": 0.24}},
        ]
        meshes_spec = [
            ("NonUniformBox", *_make_box_tris(1.8, 0.7, 1.1), 0),
            ("FrustumCone", *_make_frustum_tris(0.6, 0.25, 1.4), 1),
            ("TiltedTorus", *_make_torus_tris(0.8, 0.18), 1),
            ("OrbSphere", *_make_sphere_tris(0.45), 1),
            ("Pillar", *_make_frustum_tris(0.22, 0.22, 2.2), 0),
            ("LumpyRock", *_make_sphere_tris(0.6, segs=12, rings=8, lumpy=True), 0),
            ("ChildPlinth", *_make_box_tris(0.9, 0.9, 0.3), 0),
        ]
        nodes_spec = [
            {"name": "ParentAssembly", "translation": [2.0, -1.0, 0.5], "rotation": _euler_to_quat_xyz(0.15, -0.2, 0.35), "children": [1, 2, 3, 4]},
            {"name": "SkewBox", "mesh": 0, "translation": [0.0, 0.0, 0.8], "rotation": _euler_to_quat_xyz(0.3, 0.4, -0.25)},
            {"name": "Frustum", "mesh": 1, "translation": [3.0, 0.0, 0.7], "rotation": _euler_to_quat_xyz(0.2, -0.15, 0.1)},
            {"name": "TorusRing", "mesh": 2, "translation": [-3.0, 1.5, 1.0], "rotation": _euler_to_quat_xyz(0.45, -0.3, 0.2)},
            {"name": "ChildPlinth", "mesh": 6, "translation": [0.0, 2.5, 0.2]},
            {"name": "HeroSphere", "mesh": 3, "translation": [-4.0, -3.0, 1.2]},
            {"name": "Pillar_0", "mesh": 4, "translation": [-3.0, 5.0, 1.1]},
            {"name": "Pillar_1", "mesh": 4, "translation": [-1.0, 5.0, 1.1]},
            {"name": "Pillar_2", "mesh": 4, "translation": [1.0, 5.0, 1.1]},
            {"name": "Pillar_3", "mesh": 4, "translation": [3.0, 5.0, 1.1]},
            {"name": "LumpyOrganic", "mesh": 5, "translation": [5.0, -4.0, 0.8]},
        ]
        glb_bytes = _pack_glb(meshes_spec, nodes_spec, mats, root_nodes=[0, 5, 6, 7, 8, 9, 10])
        with tempfile.TemporaryDirectory() as tmp:
            glb_path = Path(tmp) / "ten_part_complex.glb"
            glb_path.write_bytes(glb_bytes)
            res = mars_inverse_apvm.decompile_glb_to_apvm(glb_path)

        self.assertEqual(res["part_count"], 10)
        by_name = {p["name"]: p for p in res["parts"]}

        # Verify every analytic primitive matches type & dimensions within < 2%!
        self.assertEqual(by_name["SkewBox"]["primitive"], "box")
        self.assertLess(by_name["SkewBox"]["error"], 0.02)
        self.assertEqual(sorted(round(x, 2) for x in by_name["SkewBox"]["params"]["size"]), [0.7, 1.1, 1.8])

        self.assertEqual(by_name["Frustum"]["primitive"], "cone")
        self.assertLess(by_name["Frustum"]["error"], 0.02)
        self.assertAlmostEqual(by_name["Frustum"]["params"]["r1"], 0.6, delta=0.012)
        self.assertAlmostEqual(by_name["Frustum"]["params"]["r2"], 0.25, delta=0.005)
        self.assertAlmostEqual(by_name["Frustum"]["params"]["h"], 1.4, delta=0.028)

        self.assertEqual(by_name["TorusRing"]["primitive"], "torus")
        self.assertLess(by_name["TorusRing"]["error"], 0.02)
        self.assertAlmostEqual(by_name["TorusRing"]["params"]["major"], 0.8, delta=0.016)
        self.assertAlmostEqual(by_name["TorusRing"]["params"]["minor"], 0.18, delta=0.005)

        self.assertEqual(by_name["HeroSphere"]["primitive"], "sphere")
        self.assertLess(by_name["HeroSphere"]["error"], 0.02)
        self.assertAlmostEqual(by_name["HeroSphere"]["params"]["r"], 0.45, delta=0.009)

        self.assertEqual(by_name["ChildPlinth"]["primitive"], "box")
        self.assertLess(by_name["ChildPlinth"]["error"], 0.02)

        for i in range(4):
            p = by_name[f"Pillar_{i}"]
            self.assertEqual(p["primitive"], "cyl")
            self.assertLess(p["error"], 0.02)
            self.assertAlmostEqual(p["params"]["r"], 0.22, delta=0.005)
            self.assertAlmostEqual(p["params"]["h"], 2.2, delta=0.044)

        # Lumpy organic mesh falls back cleanly to mesh()!
        self.assertEqual(by_name["LumpyOrganic"]["primitive"], "mesh")
        self.assertIn("mesh(\"LumpyOrganic\"", res["script"])

        # Repeated pillars emit a loop + .duplicate()!
        self.assertGreaterEqual(res["repeated_groups"], 1)
        self.assertEqual(res["instanced_parts"], 3)
        self.assertIn("for i in range(1, 4):", res["script"])
        self.assertIn(".duplicate(", res["script"])

        # Entire emitted APVM script compiles via apvm_lite & validates via tool_specs!
        prog = apvm_lite.compile_script_to_program(res["script"])
        _validate_program_or_chunks(prog)

    def test_speculative_3d_chaos_backend_timeout_fence_syntax_repair_and_oracle_escalation(self):
        seen_feedback = {}

        def _chaos_backend(zone, feedback=None, attempt=0):
            z = zone["zone"]
            seen_feedback.setdefault(z, []).append((attempt, feedback))
            if z == "healthy_fenced":
                return 'Here is your zone:\n```python\nbox("HealthyBox", (1.0, 1.0, 1.0), at=(0.0, 0.0, 0.5))\n```\n'
            if z == "retry_syntax":
                if attempt == 0:
                    return 'box("Broken", (1.0, 1.0, 1.0'  # Missing closing parens
                return 'box("RepairedBox", (1.0, 1.0, 1.0), at=(4.0, 0.0, 0.5))'
            if z == "malicious_os":
                return 'import os\nbox("Evil", (1, 1, 1), at=(8.0, 0.0, 0.5))'
            if z == "timeout_zone":
                time.sleep(0.02)
                raise TimeoutError("local draft server timed out")
            if z == "bounds_repair":
                if attempt == 0:
                    return 'box("TooBig", (10.0, 10.0, 10.0), at=(12.0, 0.0, 5.0))'
                return 'box("ClampedBox", (1.2, 1.2, 1.0), at=(12.0, 0.0, 0.5))'
            return 'box("Default", (1, 1, 1), at=(0, 0, 0.5))'

        blueprint = {
            "zones": [
                {"zone": "healthy_fenced", "spec": "crate", "bounds": {"min": [-2, -2, 0], "max": [2, 2, 3]}},
                {"zone": "retry_syntax", "spec": "crate", "bounds": {"min": [2, -2, 0], "max": [6, 2, 3]}},
                {"zone": "malicious_os", "spec": "evil", "bounds": {"min": [6, -2, 0], "max": [10, 2, 3]}},
                {"zone": "timeout_zone", "spec": "slow", "bounds": {"min": [16, -2, 0], "max": [20, 2, 3]}},
                {"zone": "bounds_repair", "spec": "fit", "bounds": {"min": [10, -2, 0], "max": [14, 2, 3]}},
            ]
        }
        orch = mars_speculative_draft.SpeculativeDraftOrchestrator(backend_fn=_chaos_backend, max_workers=5, max_retries=1)
        res = orch.expand_blueprint(blueprint)

        self.assertEqual(res["total_zones"], 5)
        self.assertEqual(res["accepted_count"], 3)
        self.assertEqual(res["first_pass_accepted_count"], 1)
        self.assertEqual(res["repaired_count"], 2)
        self.assertEqual(res["escalated_count"], 2)
        self.assertEqual(set(res["accepted_zones"]), {"healthy_fenced", "retry_syntax", "bounds_repair"})
        self.assertEqual(set(res["escalated_zones"]), {"malicious_os", "timeout_zone"})

        # Verify retry received real deterministic error feedback!
        self.assertIn("Syntax error", seen_feedback["retry_syntax"][1][1])
        self.assertIn("Bounds violation", seen_feedback["bounds_repair"][1][1])
        by_z = {r["zone"]: r for r in res["results"]}
        self.assertTrue(any("Import" in e or "APVM" in e for e in by_z["malicious_os"]["errors"]))
        self.assertTrue(any("TimeoutError" in e for e in by_z["timeout_zone"]["errors"]))

        # Merged script of all accepted/repaired zones compiles & validates cleanly!
        prog = apvm_lite.compile_script_to_program(res["merged_script"])
        _validate_program_or_chunks(prog)

    def test_speculative_3d_real_http_chaos_server(self):
        class _ChaosHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                if self.path == "/v1/models":
                    body = json.dumps({"data": [{"id": "qwen-coder-draft"}]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                user_txt = payload["messages"][-1]["content"]
                if "Zone: bad_http" in user_txt:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"error":"overloaded"}')
                    return
                reply = '```python\nbox("HttpCrate", (1.0, 1.0, 1.0), at=(0.0, 0.0, 0.5))\n```'
                body = json.dumps({"choices": [{"message": {"content": reply}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ChaosHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            env = {"ANGELO_LOCAL_DRAFT_URL": f"http://127.0.0.1:{port}", "ANGELO_MARS_SPECULATIVE_3D": "1"}
            probe = mars_speculative_draft.detect_draft_backends(environ=env, probe_defaults=False)
            self.assertTrue(probe["ready"])
            self.assertEqual(probe["active_backend"]["models"], ["qwen-coder-draft"])
            self.assertLess(probe["probe_ms"], 150.0)

            orch = mars_speculative_draft.SpeculativeDraftOrchestrator(max_workers=2, max_retries=0, environ=env)
            res = orch.expand_blueprint({"zones": [
                {"zone": "ok_http", "spec": "crate", "bounds": {"min": [-2, -2, 0], "max": [2, 2, 3]}},
                {"zone": "bad_http", "spec": "fail"},
            ]})
            self.assertEqual(res["accepted_zones"], ["ok_http"])
            self.assertEqual(res["escalated_zones"], ["bad_http"])
            _validate_program_or_chunks(apvm_lite.compile_script_to_program(res["merged_script"]))
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=5)


# =============================================================================
# 6. MARS-06 (AETHER-TRACE) + MARS-10 (DIFF-LOOKDEV) Cross-Platform & Extremes
# =============================================================================


class TestAetherTraceAndDiffLookdevCrossPlatformAndPathological(unittest.TestCase):
    """Cross-platform AETHER matrix, rollback, strict_samples safety, & pathological mood sweeps."""

    def test_aether_cross_platform_backend_matrix_and_cpu_only(self):
        cases = (
            ("darwin", "METAL", ("OPENIMAGEDENOISE",), "METAL", "OPENIMAGEDENOISE", True, "OIDN_GPU_METAL", "METALFX"),
            ("win32", "OPTIX", ("DLSS", "OPTIX", "OPENIMAGEDENOISE"), "OPTIX", "DLSS", True, "DLSS_RR", "DLSS_RR"),
            ("win32", "OPTIX", ("OPTIX", "OPENIMAGEDENOISE"), "OPTIX", "OPTIX", True, "OPTIX", "NONE"),
            ("win32", "CUDA", ("OPENIMAGEDENOISE",), "CUDA", "OPENIMAGEDENOISE", True, "OIDN_GPU_CUDA", "NONE"),
            ("win32", "HIP", ("OPTIX", "OPENIMAGEDENOISE"), "HIP", "OPENIMAGEDENOISE", True, "OIDN_GPU_HIP", "NONE"),
            ("win32", "ONEAPI", ("OPENIMAGEDENOISE",), "ONEAPI", "OPENIMAGEDENOISE", True, "OIDN_GPU_ONEAPI", "NONE"),
            ("linux", "OPTIX", ("DLSS", "OPTIX", "OPENIMAGEDENOISE"), "OPTIX", "DLSS", True, "DLSS_RR", "DLSS_RR"),
            ("linux", "HIP", ("OPENIMAGEDENOISE",), "HIP", "OPENIMAGEDENOISE", True, "OIDN_GPU_HIP", "NONE"),
            ("linux", "ONEAPI", ("OPENIMAGEDENOISE",), "ONEAPI", "OPENIMAGEDENOISE", True, "OIDN_GPU_ONEAPI", "NONE"),
        )
        for plat, dev_type, d_items, exp_be, exp_dn, exp_gpu, exp_acc, exp_up in cases:
            with self.subTest(platform=plat, backend=dev_type, denoisers=d_items):
                prefs = SimpleNamespace(
                    compute_device_type=dev_type,
                    devices=[SimpleNamespace(type=dev_type, name=f"{dev_type}_GPU", use=True, meets_driver_requirement=True)],
                )
                scene = _mock_cycles_scene(denoiser_items=d_items, prefs=prefs)
                cfg = mars_aether_preview.select_aether_preview_config(scene, quality="FAST", platform=plat, environ={})
                self.assertTrue(cfg["enabled"])
                self.assertEqual(cfg["backend"], exp_be)
                self.assertEqual(cfg["denoiser"], exp_dn)
                self.assertEqual(cfg["denoising_use_gpu"], exp_gpu)
                self.assertEqual(cfg["accelerator"], exp_acc)
                self.assertEqual(cfg["upscaler"], exp_up)

                # ANGELO_CPU_ONLY=1 forces CPU OIDN on every platform!
                cpu_cfg = mars_aether_preview.select_aether_preview_config(
                    scene, quality="FAST", platform=plat, environ={"ANGELO_CPU_ONLY": "1"},
                )
                self.assertEqual(cpu_cfg["backend"], "CPU")
                self.assertFalse(cpu_cfg["gpu"])
                self.assertFalse(cpu_cfg["denoising_use_gpu"])
                self.assertEqual(cpu_cfg["accelerator"], "OIDN_CPU")

        # Disabled flag returns inactive config
        off = mars_aether_preview.select_aether_preview_config(
            _mock_cycles_scene(), platform="darwin", environ={"ANGELO_MARS_AETHER_PREVIEW": "0"},
        )
        self.assertFalse(off["enabled"])
        self.assertTrue(off["disabled"])

    def test_aether_context_exception_restores_every_attribute_and_refuses_final_purposes(self):
        prefs = SimpleNamespace(
            compute_device_type="OPTIX",
            devices=[SimpleNamespace(type="OPTIX", name="RTX 4090", use=True, meets_driver_requirement=True)],
        )
        scene = _mock_cycles_scene(denoiser_items=("DLSS", "OPTIX", "OPENIMAGEDENOISE"), prefs=prefs)
        before = _snapshot_cycles_scene(scene)

        with self.assertRaisesRegex(RuntimeError, "mid-render crash"):
            with mars_aether_preview.aether_preview_context(
                scene, quality="FAST", platform="win32", resolution=(192, 108), purpose="HYDRA_CONTACT_SHEET", environ={},
            ) as cfg:
                self.assertTrue(cfg["enabled"])
                self.assertEqual(scene.cycles.samples, 4)
                self.assertEqual(scene.cycles.denoiser, "DLSS")
                self.assertTrue(scene.cycles.use_denoise_early_stop)
                self.assertEqual(scene.render.resolution_x, 192)
                self.assertEqual(scene.render.resolution_y, 108)
                raise RuntimeError("mid-render crash")

        # EVERY single Cycles & Render attribute MUST be restored bit-for-bit!
        self.assertEqual(_snapshot_cycles_scene(scene), before)

        # Strict refusal for FINAL, F12, DELIVERABLE, PRODUCTION across all entrypoints!
        for forbidden in ("FINAL", "F12", "DELIVERABLE", "PRODUCTION", "final", "f12"):
            with self.subTest(purpose=forbidden):
                with self.assertRaises(ValueError):
                    mars_aether_preview.select_aether_preview_config(scene, purpose=forbidden, environ={})
                with self.assertRaises(ValueError):
                    with mars_aether_preview.aether_preview_context(scene, purpose=forbidden, environ={}):
                        pass

    def test_cycles_batch_shot_override_strict_samples_always_disables_early_stop(self):
        import angelo_agent
        scene = _mock_cycles_scene(denoiser_items=("OPTIX", "OPENIMAGEDENOISE"))
        scene.cycles.use_denoise_early_stop = True
        window = SimpleNamespace(scene=scene, view_layer=scene.view_layers[0])
        base = {
            "engine": "CYCLES", "res_x": 1920, "res_y": 1080, "res_pct": 100,
            "scene_samples": 128, "has_early_stop": True, "orig_early_stop": True,
        }

        # Load REAL job_render_samples.aether_look_settings using lightweight stubbed job_settings (zero bpy leak).
        fake_jsettings = types.SimpleNamespace(
            get=lambda scn, path: getattr(scn.cycles, path.split(".", 1)[1], 128) if path.startswith("cycles.") else getattr(scn.render, path.split(".", 1)[1], "CYCLES"),
            scene_value=lambda scn, path: getattr(scn.cycles, path.split(".", 1)[1], 128) if path.startswith("cycles.") else getattr(scn.render, path.split(".", 1)[1], "CYCLES"),
        )
        fake_jrs = types.SimpleNamespace(escape=lambda p: str(p))
        fake_jrun = types.SimpleNamespace(SAMPLES={"CYCLES": "cycles.samples"})
        fake_anim = types.SimpleNamespace(channels=lambda *_a, **_k: (), bound=lambda _s, _p, v, _f: v)

        jrs_spec = importlib.util.spec_from_file_location(
            "angelo_agent._test_real_job_render_samples",
            _ADDONS_CORE / "angelo_agent" / "job_render_samples.py",
        )
        real_jsamp = importlib.util.module_from_spec(jrs_spec)
        patched = {
            "angelo_agent.job_settings": fake_jsettings,
            "angelo_agent.job_animated_settings": fake_anim,
            "angelo_agent.job_render_scene": fake_jrs,
            "angelo_agent.job_runners": fake_jrun,
            "angelo_agent.job_render_samples": real_jsamp,
        }
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(sys.modules, patched))
            for k, v in patched.items():
                stack.enter_context(mock.patch.object(angelo_agent, k.split(".", 1)[1], v, create=True))
            jrs_spec.loader.exec_module(real_jsamp)

            # Verify real job_render_samples.aether_look_settings also refuses FINAL/F12/DELIVERABLE/PRODUCTION!
            for forbidden in ("FINAL", "F12", "DELIVERABLE", "PRODUCTION"):
                with self.assertRaises(ValueError):
                    real_jsamp.aether_look_settings(scene, purpose=forbidden, environ={"ANGELO_MARS_AETHER_PREVIEW": "1"})

            # Even when orig_early_stop=True AND purpose="VIEW" AND AETHER=1, strict_samples=True MUST lock early_stop=False!
            strict_plan = {
                "resolution": [640, 480], "samples": 128, "budget_seconds": 60.0,
                "strict_samples": True, "purpose": "VIEW", "aether_quality": "FAST", "fmt": "PNG",
            }
            vals_strict = cycles_batch_render._shot_override_values(
                window, scene, strict_plan, Path("/tmp/still.png"), base, {},
                environ={"ANGELO_MARS_AETHER_PREVIEW": "1"},
            )
            self.assertIs(vals_strict["cycles.use_denoise_early_stop"], False)
            self.assertEqual(vals_strict["cycles.samples"], 128)
            self.assertNotIn("cycles.max_bounces", vals_strict)

            # Conversely, non-strict VIEW preview with AETHER=1 activates Aether overrides while honoring explicit samples!
            preview_plan = {
                "resolution": [320, 240], "samples": 8, "budget_seconds": 60.0,
                "strict_samples": False, "purpose": "VIEW", "aether_quality": "FAST", "fmt": "PNG",
            }
            vals_preview = cycles_batch_render._shot_override_values(
                window, scene, preview_plan, Path("/tmp/prev.png"), base, {},
                environ={"ANGELO_MARS_AETHER_PREVIEW": "1"},
            )
            self.assertIs(vals_preview["cycles.use_denoise_early_stop"], True)
            self.assertEqual(vals_preview["cycles.samples"], 8)
            self.assertEqual(vals_preview["cycles.max_bounces"], 4)

    @unittest.skipIf(np is None, "NumPy required for DIFF-LOOKDEV numeric solver")
    def test_diff_lookdev_all_5_moods_from_extreme_dark_and_blown_out_starts(self):
        # Vectorized synthetic Cycles-like photometric renderer responding realistically to all 4 params.
        lin = np.linspace(-1.0, 1.0, 32, dtype=np.float32)
        xx, yy = np.meshgrid(lin, lin)
        r2 = xx * xx + yy * yy
        mask = r2 <= 0.85
        nx, ny = xx * mask, -yy * mask
        nz = np.sqrt(np.maximum(1.0 - nx * nx - ny * ny, 0.01)) * mask
        nrm = np.stack((nx, ny, nz), axis=-1)

        def _render_scene(params):
            el = math.radians(params["sun_elevation_deg"])
            az = math.radians(params["sun_rotation_deg"])
            exp_gain = 2.0 ** float(params["exposure"])
            rim = float(params["rim_energy"])
            ldir = np.asarray([math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el)], dtype=np.float32)
            ndotl = np.clip(nrm @ ldir, 0.0, 1.0)
            # Low sun -> warm golden tint; negative azimuth / moonlit -> cool blue shift; high elevation -> neutral
            warm_t = max(0.0, 1.0 - params["sun_elevation_deg"] / 55.0)
            cool_t = max(0.0, -params["sun_rotation_deg"] / 90.0)
            sun_col = np.asarray([
                1.0 + 0.55 * warm_t - 0.25 * cool_t,
                0.92 + 0.08 * warm_t - 0.10 * cool_t,
                0.78 - 0.35 * warm_t + 0.45 * cool_t,
            ], dtype=np.float32)
            fill = 0.04 + 0.09 * rim
            rim_term = np.clip((1.0 - nz) ** 2, 0.0, 1.0) * 0.06 * rim
            bg = np.asarray([0.16, 0.17, 0.20], dtype=np.float32) * (0.4 + 0.15 * rim)
            fg = (ndotl[:, :, None] * sun_col[None, None, :] * 0.95 + fill + rim_term[:, :, None]) * 0.72
            lin_img = np.where(mask[:, :, None], fg, bg[None, None, :]) * exp_gain
            # Soft shoulder filmic clamp into [0, 1]
            return np.clip(lin_img / (1.0 + 0.25 * np.maximum(lin_img, 0.0)), 0.0, 1.0).astype(np.float32)

        starts = (
            ("extreme_dark", {"sun_elevation_deg": 4.0, "sun_rotation_deg": -170.0, "exposure": -4.0, "rim_energy": 0.0}),
            ("blown_out", {"sun_elevation_deg": 82.0, "sun_rotation_deg": 170.0, "exposure": 4.0, "rim_energy": 8.0}),
        )
        for mood in ("GOLDEN_HOUR", "STUDIO", "DRAMATIC", "OVERCAST", "MOONLIT"):
            for sname, init_p in starts:
                with self.subTest(mood=mood, start=sname):
                    res = mars_diff_lookdev.optimize_lighting_mood(
                        _render_scene, mood=mood, initial_params=init_p, budget_evals=8, environ={},
                    )
                    self.assertFalse(res["disabled"])
                    self.assertEqual(res["mood"], mood)
                    self.assertLessEqual(res["evals"], 8)
                    self.assertTrue(math.isfinite(res["best_loss"]))
                    self.assertLess(res["best_loss"], res["initial_loss"])
                    self.assertGreater(res["improved_pct"], 35.0)
                    bp = res["best_params"]
                    self.assertTrue(-3.0 <= bp["exposure"] <= 3.0)
                    self.assertTrue(3.0 <= bp["sun_elevation_deg"] <= 82.0)


# =============================================================================
# 7. Full Wired Host Dispatch, Unified Server MCP, Readiness, & Wire Budgets
# =============================================================================


class _FakeWorkerClient:
    """In-memory mock worker client supporting scene_program, query/checkpoints, view, & import."""

    def __init__(self):
        self.calls = []
        self.checkpoints = {}
        self.scene_ops = []
        self.view_counter = 0
        self.query_objects = [
            {"name": "Floor", "type": "MESH", "bbox": {"min": [-5, -5, -0.1], "max": [5, 5, 0.0]}, "materials": ["Stone"]},
            {"name": "Crate", "type": "MESH", "bbox": {"min": [-0.5, -0.5, 0.0], "max": [0.5, 0.5, 1.0]}, "materials": ["Wood"]},
        ]

    def call(self, tool, args, *, deliver_out=None, defer_save=False):
        self.calls.append((tool, json.loads(json.dumps(args, default=str))))
        if tool == "angelo_query":
            qs = args.get("queries") or []
            if qs and qs[0].get("kind") == "SCENE_DIFF":
                against = str(qs[0].get("against") or "")
                if against.startswith("__save__:"):
                    cname = against.split(":", 1)[1]
                    self.checkpoints[cname] = json.loads(json.dumps(self.scene_ops))
                    return "ok", "saved", {"ok": True, "results": [{"kind": "SCENE_DIFF", "ok": True, "data": {"ok": True}}]}
                if against.startswith("__restore__:"):
                    cname = against.split(":", 1)[1]
                    self.scene_ops = json.loads(json.dumps(self.checkpoints.get(cname, [])))
                    return "ok", "restored", {"ok": True, "results": [{"kind": "SCENE_DIFF", "ok": True, "data": {"ok": True}}]}
            return "ok", "queried", {
                "ok": True, "read_only": True, "scene_changed": False,
                "results": [{"id": "q0", "kind": "SCENE_SUMMARY", "ok": True, "data": {"objects": json.loads(json.dumps(self.query_objects))}}],
            }
        if tool == "angelo_view":
            self.view_counter += 1
            rgb = _make_rich_rgb_frame(64, 64, seed=self.view_counter, brightness=0.35 + 0.25 * self.view_counter)
            return "ok", "rendered", {"ok": True, "png_bytes": mars_hydra_tree.encode_png_rgb(rgb, 64, 64)}
        if tool == "angelo_scene_program":
            ops = args.get("operations") or []
            self.scene_ops.extend(ops)
            return "ok", f"applied {len(ops)} ops", {"ok": True, "applied": len(ops), "scene_changed": True}
        if tool == "angelo_import_file":
            return "ok", "imported", {"ok": True, "file": args.get("file"), "objects_imported": 1, "scene_changed": True}
        return "ok", "ok", {"ok": True}


class TestFullWiredHostDispatchAndWireBudgetMatrix(unittest.TestCase):
    """End-to-end host dispatch (all branches Flag=1/0), Unified Server MCP, readiness, & 8-perm budgets."""

    def _make_session(self, tmp_dir, environ):
        client = _FakeWorkerClient()
        sess = SimpleNamespace(
            target=Path(tmp_dir) / "scene.blend",
            state_directory=Path(tmp_dir) / "state",
            environ=dict(environ),
            client=client,
        )
        sess.state_directory.mkdir(parents=True, exist_ok=True)
        return sess, client

    def test_coding_agent_dispatch_all_mars_branches_flag_on_and_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            # --- 1. MYCELIUM zones (Flag=1 and Flag=0) ---
            zones_arg = {
                "zones": [
                    {"name": "North", "script": 'box("NB", (1, 1, 1), at=(0, 3, 0.5))', "bounds": [[-2, 1, 0], [2, 5, 3]]},
                    {"name": "South", "script": 'box("SB", (1, 1, 1), at=(0, -3, 0.5))', "bounds": [[-2, -5, 0], [2, -1, 3]]},
                ],
                "bounds_mode": "STRICT",
            }
            sess_on, _ = self._make_session(tmp, {"ANGELO_MARS_MYCELIUM": "1", "ANGELO_MARS_RT_ORACLE": "1"})
            code, _msg, res, _hp = coding_agent_dispatch.dispatch_background_call(sess_on, "angelo_scene_program", zones_arg)
            self.assertEqual(code, "ok")
            self.assertIn("mycelium", res)
            self.assertTrue(res["mycelium"]["spatial_contract"]["ok"])
            self.assertIn("spatial_digest", res)
            self.assertLessEqual(len(json.dumps(res["spatial_digest"], separators=(",", ":")).encode("utf-8")), 240)

            sess_off, _ = self._make_session(tmp, {"ANGELO_MARS_MYCELIUM": "0"})
            code0, _m0, res0, _ = coding_agent_dispatch.dispatch_background_call(sess_off, "angelo_scene_program", zones_arg)
            self.assertEqual(code0, "invalid")
            self.assertEqual(res0["error_code"], "MYCELIUM_DISABLED")

            # --- 2. HYDRA-TREE variants AND post.tournament.sweep (Flag=1 and Flag=0) ---
            var_arg = {
                "variants": [
                    {"id": "v1", "label": "Low", "script": 'box("V1", (1, 1, 1), at=(0, 0, 0.5))'},
                    {"id": "v2", "label": "High", "script": 'box("V2", (2, 2, 2), at=(0, 0, 1.0))'},
                ],
                "pick": "BEST",
            }
            sess_h, _ = self._make_session(tmp, {"ANGELO_MARS_HYDRA": "1"})
            ch, _mh, rh, _ = coding_agent_dispatch.dispatch_background_call(sess_h, "angelo_scene_program", var_arg)
            self.assertEqual(ch, "ok")
            self.assertTrue(rh["committed"])
            self.assertTrue(Path(rh["contact_sheet_path"]).is_file())

            # Test post.tournament.sweep (exercises fixed expand_parametric_sweep wiring!)
            sweep_arg = {
                "script": 'box("SweepBox", (1, 1, {h}), at=(0, 0, {h} * 0.5))',
                "post": {"tournament": {"sweep": {"h": [0.5, 1.5, 2.5]}, "pick": "SHEET", "tile_size": [64, 64]}},
            }
            cs_code, _cs_m, cs_res, _ = coding_agent_dispatch.dispatch_background_call(sess_h, "angelo_scene_program", sweep_arg)
            self.assertEqual(cs_code, "ok")
            self.assertEqual(len(cs_res["rankings"]), 3)
            self.assertFalse(cs_res["committed"])

            sess_h0, _ = self._make_session(tmp, {"ANGELO_MARS_HYDRA": "0"})
            ch0, _mh0, rh0, _ = coding_agent_dispatch.dispatch_background_call(sess_h0, "angelo_scene_program", var_arg)
            self.assertEqual(ch0, "invalid")
            self.assertEqual(rh0["error_code"], "HYDRA_DISABLED")

            # --- 3. SPECULATIVE-3D blueprint over real local HTTP server (Flag=1 and Flag=0) ---
            class _DraftHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *_a):
                    pass
                def do_GET(self):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"data":[{"id":"draft-local"}]}')
                def do_POST(self):
                    self.rfile.read(int(self.headers.get("Content-Length", "0")))
                    body = json.dumps({"choices": [{"message": {"content": 'box("SpecCrate", (1,1,1), at=(0,0,0.5))'}}]}).encode("utf-8")
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(body)

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DraftHandler)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                bp_arg = {"blueprint": {"zones": [{"zone": "entry", "spec": "crate", "bounds": {"min": [-2, -2, 0], "max": [2, 2, 3]}}]}}
                sess_sp, _ = self._make_session(tmp, {
                    "ANGELO_MARS_SPECULATIVE_3D": "1",
                    "ANGELO_LOCAL_DRAFT_URL": f"http://127.0.0.1:{srv.server_address[1]}",
                })
                csp, _msp, rsp, _ = coding_agent_dispatch.dispatch_background_call(sess_sp, "angelo_scene_program", bp_arg)
                self.assertEqual(csp, "ok")
                self.assertEqual(rsp["speculative"]["accepted_count"], 1)
                self.assertIn("spatial_digest", rsp)

                sess_sp0, _ = self._make_session(tmp, {"ANGELO_MARS_SPECULATIVE_3D": "0"})
                csp0, _msp0, rsp0, _ = coding_agent_dispatch.dispatch_background_call(sess_sp0, "angelo_scene_program", bp_arg)
                self.assertEqual(csp0, "invalid")
                self.assertEqual(rsp0["error_code"], "SPECULATIVE_3D_DISABLED")
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=5)

            # --- 4. script + CHRONOS + spatial_digest (Flag=1 and Flag=0) ---
            sess_sc, cli_sc = self._make_session(tmp, {"ANGELO_MARS_CHRONOS": "1", "ANGELO_MARS_RT_ORACLE": "1"})
            # Early-reject poison script BEFORE any worker RPC!
            c_bad, _m_bad, r_bad, _ = coding_agent_dispatch.dispatch_background_call(
                sess_sc, "angelo_scene_program", {"script": "import os\nbox('Bad')"},
            )
            self.assertEqual(c_bad, "invalid")
            self.assertEqual(r_bad["error_code"], "APVM_ERROR")
            self.assertEqual(len(cli_sc.calls), 0)

            # Valid script succeeds and attaches <=240B spatial_digest
            c_ok, _m_ok, r_ok, _ = coding_agent_dispatch.dispatch_background_call(
                sess_sc, "angelo_scene_program",
                {"script": 'box("Floor", (4, 4, 0.1), at=(0, 0, -0.05))\nbox("FloatBox", (1, 1, 1), at=(0, 0, 2.5))'},
            )
            self.assertEqual(c_ok, "ok")
            self.assertIn("spatial_digest", r_ok)
            self.assertGreaterEqual(r_ok["spatial_digest"]["floating_count"], 1)
            self.assertLessEqual(len(json.dumps(r_ok["spatial_digest"], separators=(",", ":")).encode("utf-8")), 240)

            # RT_ORACLE=0 omits spatial_digest; P1_APVM=0 returns APVM_DISABLED
            sess_no_rt, _ = self._make_session(tmp, {"ANGELO_MARS_CHRONOS": "0", "ANGELO_MARS_RT_ORACLE": "0"})
            c_nrt, _m_nrt, r_nrt, _ = coding_agent_dispatch.dispatch_background_call(
                sess_no_rt, "angelo_scene_program", {"script": 'box("B", (1, 1, 1), at=(0, 0, 0.5))'},
            )
            self.assertEqual(c_nrt, "ok")
            self.assertNotIn("spatial_digest", r_nrt)

            sess_no_apvm, _ = self._make_session(tmp, {"ANGELO_P1_APVM": "0"})
            c_na, _m_na, r_na, _ = coding_agent_dispatch.dispatch_background_call(
                sess_no_apvm, "angelo_scene_program", {"script": 'box("B")'},
            )
            self.assertEqual(c_na, "invalid")
            self.assertEqual(r_na["error_code"], "APVM_DISABLED")

            # --- 5. angelo_query semantic_graph + delta diff (Flag=1 and Flag=0) ---
            sess_q, cli_q = self._make_session(tmp, {"ANGELO_MARS_BIFROST": "1"})
            cq1, _mq1, rq1, _ = coding_agent_dispatch.dispatch_background_call(
                sess_q, "angelo_query", {"queries": [{"kind": "SCENE_SUMMARY"}]},
            )
            self.assertEqual(cq1, "ok")
            self.assertIn("semantic_graph", rq1)
            self.assertFalse(rq1["semantic_graph"].get("delta", False))

            # Mutate scene object + add a new object -> second query must return compact delta diff!
            cli_q.query_objects[1]["bbox"] = {"min": [1.5, -0.5, 0.0], "max": [2.5, 0.5, 1.0]}
            cli_q.query_objects.append({"name": "Lantern", "type": "MESH", "bbox": {"min": [0, 0, 2], "max": [0.4, 0.4, 2.5]}, "materials": ["Brass"]})
            cq2, _mq2, rq2, _ = coding_agent_dispatch.dispatch_background_call(
                sess_q, "angelo_query", {"queries": [{"kind": "SCENE_SUMMARY"}]},
            )
            self.assertEqual(cq2, "ok")
            self.assertTrue(rq2["semantic_graph"]["delta"])
            self.assertIn("Crate", rq2["semantic_graph"]["changed_nodes"])
            self.assertIn("Lantern", rq2["semantic_graph"]["added_nodes"])

            # BIFROST=0 omits semantic_graph
            sess_q0, _ = self._make_session(tmp, {"ANGELO_MARS_BIFROST": "0"})
            cq0, _mq0, rq0, _ = coding_agent_dispatch.dispatch_background_call(
                sess_q0, "angelo_query", {"queries": [{"kind": "SCENE_SUMMARY"}]},
            )
            self.assertEqual(cq0, "ok")
            self.assertNotIn("semantic_graph", rq0)

            # --- 6. angelo_import_file(decompile_apvm=True) (Flag=1 and Flag=0) ---
            glb_path = Path(tmp) / "prop.glb"
            glb_path.write_bytes(_pack_glb(
                [("Crate", *_make_box_tris(1.2, 0.8, 0.6), None)],
                [{"name": "Crate", "mesh": 0, "translation": [0.0, 0.0, 0.3]}],
                [], [0],
            ))
            sess_imp, _ = self._make_session(tmp, {"ANGELO_MARS_INVERSE_APVM": "1"})
            ci1, _mi1, ri1, _ = coding_agent_dispatch.dispatch_background_call(
                sess_imp, "angelo_import_file", {"file": str(glb_path), "decompile_apvm": True},
            )
            self.assertEqual(ci1, "ok")
            self.assertIn("decompiled_apvm", ri1)
            self.assertEqual(ri1["decompiled_apvm"]["part_count"], 1)
            _validate_program_or_chunks(apvm_lite.compile_script_to_program(ri1["decompiled_apvm"]["script"]))

            sess_imp0, _ = self._make_session(tmp, {"ANGELO_MARS_INVERSE_APVM": "0"})
            ci0, _mi0, ri0, _ = coding_agent_dispatch.dispatch_background_call(
                sess_imp0, "angelo_import_file", {"file": str(glb_path), "decompile_apvm": True},
            )
            self.assertEqual(ci0, "ok")
            self.assertTrue(ri0["decompiled_apvm"]["disabled"])

    def test_unified_server_mcp_bridge_zones_chunking_and_script_wiring(self):
        mod_path = _REPO_ROOT / "scripts" / "angelo" / "angelo_server_mcp_unified.py"
        spec = importlib.util.spec_from_file_location("angelo_server_mcp_unified_testmod", mod_path)
        unified = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(unified)

        sent = []

        def _fake_srv(tool, args, base_url, **_kw):
            sent.append((tool, args))
            if tool == "angelo_server_session_create":
                return {"ok": True, "session_id": "sid_test_1"}
            if tool == "angelo_server_session_tool":
                return {"ok": True, "applied": len(args.get("arguments", {}).get("operations", ()))}
            if tool == "angelo_server_session_export":
                return {"ok": True, "download_url": "http://127.0.0.1/dl/out.blend"}
            if tool == "angelo_server_download":
                return {"ok": True, "output_path": args["output_path"], "bytes": 128}
            if tool == "angelo_server_session_close":
                return {"ok": True}
            return {"ok": True}

        bridge = unified.UnifiedServerBridge(_fake_srv)
        with tempfile.TemporaryDirectory() as tmp:
            blend_p = Path(tmp) / "new_scene.blend"
            opened = bridge.call("angelo_open_file", {"file": str(blend_p)}, "http://127.0.0.1:9999")
            self.assertTrue(opened["ok"])

            # 1. Script lowering on unified server bridge
            sres = bridge.call(
                "angelo_scene_program", {"script": 'box("SrvBox", (1, 1, 1), at=(0, 0, 0.5))'}, "http://127.0.0.1:9999",
            )
            self.assertTrue(sres["ok"])
            self.assertEqual(sres["applied"], 1)

            # 2. Multi-zone MYCELIUM >128 ops -> auto-chunks into programs[] -> sequential server calls!
            zones = [
                {
                    "name": f"Z{zi}",
                    "script": "\n".join(f'box("B_{zi}_{i}", ({0.2 + 0.01 * i:.3f}, 0.4, 0.5), at=({zi * 10 + i * 0.5:.2f}, 0, 0.25))' for i in range(45)),
                }
                for zi in range(4)  # 4 * 45 = 180 ops -> 2 chunks
            ]
            zres = bridge.call("angelo_scene_program", {"zones": zones}, "http://127.0.0.1:9999")
            self.assertTrue(zres["ok"])
            self.assertTrue(zres["batch"])
            self.assertGreaterEqual(zres["total"], 2)
            self.assertEqual(zres["completed"], zres["total"])

            # 3. ANGELO_MARS_MYCELIUM=0 refuses cleanly
            prev = os.environ.get("ANGELO_MARS_MYCELIUM")
            try:
                os.environ["ANGELO_MARS_MYCELIUM"] = "0"
                zoff = bridge.call("angelo_scene_program", {"zones": zones[:1]}, "http://127.0.0.1:9999")
                self.assertFalse(zoff["ok"])
                self.assertEqual(zoff["code"], "invalid")
            finally:
                if prev is None:
                    os.environ.pop("ANGELO_MARS_MYCELIUM", None)
                else:
                    os.environ["ANGELO_MARS_MYCELIUM"] = prev

            closed = bridge.call("angelo_close_file", {}, "http://127.0.0.1:9999")
            self.assertTrue(closed["ok"])

    def test_system_readiness_mars_flags_live_reflection(self):
        mars_keys = [k for k in perf_flags.FLAG_SPECS if k.startswith("ANGELO_MARS_")]
        self.assertEqual(len(mars_keys), 15)

        all_on = system_readiness.components_readiness(environ={k: "1" for k in mars_keys})
        self.assertEqual(all_on["mars"]["total_flags"], 15)
        self.assertEqual(all_on["mars"]["enabled_count"], 15)

        all_off = system_readiness.components_readiness(environ={k: "0" for k in mars_keys})
        self.assertEqual(all_off["mars"]["enabled_count"], 0)
        self.assertFalse(all_off["mars"]["speculative_draft"]["enabled"])

        partial_env = {k: "1" for k in mars_keys}
        partial_env["ANGELO_MARS_HYDRA"] = "0"
        partial_env["ANGELO_MARS_VAULT"] = "0"
        partial = system_readiness.components_readiness(environ=partial_env)
        self.assertEqual(partial["mars"]["enabled_count"], 13)
        self.assertFalse(partial["mars"]["flags"]["ANGELO_MARS_HYDRA"])
        self.assertFalse(partial["mars"]["flags"]["ANGELO_MARS_VAULT"])

    def test_headless_mcp_wire_budget_matrix_8_permutations_and_exact_parity(self):
        all_off_env = {
            "ANGELO_P1_APVM": "0",
            "ANGELO_P1_ZERO_LIFECYCLE": "0",
            "ANGELO_P1_TREEGEN_TIERS": "0",
            "ANGELO_MARS_MYCELIUM": "0",
            "ANGELO_MARS_HYDRA": "0",
            "ANGELO_MARS_FORGE_JIT": "0",
            "ANGELO_MARS_CHRONOS": "0",
            "ANGELO_MARS_BIFROST": "0",
        }
        permutations = (
            ("ALL_ON", {}, {"script": True, "zones": True, "variants": True, "studios": True}),
            ("ALL_OFF", all_off_env, {"script": False, "zones": False, "variants": False, "studios": False}),
            ("P1_APVM=0", {"ANGELO_P1_APVM": "0"}, {"script": False, "zones": True, "variants": True, "studios": True}),
            ("MARS_MYCELIUM=0", {"ANGELO_MARS_MYCELIUM": "0"}, {"script": True, "zones": False, "variants": True, "studios": True}),
            ("MARS_HYDRA=0", {"ANGELO_MARS_HYDRA": "0"}, {"script": True, "zones": True, "variants": False, "studios": True}),
            ("P1_ZERO_LIFECYCLE=0", {"ANGELO_P1_ZERO_LIFECYCLE": "0"}, {"script": True, "zones": True, "variants": True, "studios": False}),
            ("P1_TREEGEN_TIERS=0", {"ANGELO_P1_TREEGEN_TIERS": "0"}, {"script": True, "zones": True, "variants": True, "studios": True}),
            ("APVM_ON_MARS_OFF", {"ANGELO_P1_APVM": "1", "ANGELO_MARS_MYCELIUM": "0", "ANGELO_MARS_HYDRA": "0"},
             {"script": True, "zones": False, "variants": False, "studios": True}),
        )
        self.assertEqual(len(permutations), 8)
        saved_env = dict(os.environ)
        try:
            for label, overrides, expect_props in permutations:
                with self.subTest(permutation=label):
                    os.environ.clear()
                    os.environ.update(saved_env)
                    for k in perf_flags.FLAG_SPECS:
                        os.environ.pop(k, None)
                    os.environ.update(overrides)
                    headless_fast_path._MEM_MANIFEST_CACHE.clear()

                    standalone = headless_mcp_contract.build_headless_manifest_standalone()
                    app_hd = external_mcp_tools.app_tools("headless")
                    card = headless_mcp_contract.build_core_signature_card()

                    standalone_wire = json.dumps(standalone, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    app_wire = json.dumps(app_hd, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    instr_bytes = len(standalone["instructions"].encode("utf-8"))
                    card_bytes = len(card.encode("utf-8"))

                    self.assertEqual(standalone_wire, app_wire, f"{label}: standalone != app_tools('headless')")
                    self.assertLessEqual(len(standalone_wire), 8192, f"{label}: wire {len(standalone_wire)}B > 8192B")
                    self.assertLessEqual(instr_bytes, 1024, f"{label}: instructions {instr_bytes}B > 1024B")
                    self.assertLessEqual(card_bytes, 4096, f"{label}: core card {card_bytes}B > 4096B")

                    prog_tool = next(t for t in standalone["tools"] if t["name"] == "angelo_scene_program")
                    props = prog_tool["inputSchema"]["properties"]
                    for pname, should_exist in expect_props.items():
                        self.assertEqual(pname in props, should_exist, f"{label}: property {pname!r} mismatch")
        finally:
            os.environ.clear()
            os.environ.update(saved_env)
            headless_fast_path._MEM_MANIFEST_CACHE.clear()

    def test_live_t4_regressions_delta_receipt_hydra_image_and_bevel_instancing(self):
        """Permanent regression lock for the 3 live Tesla T4 headless MCP bugs caught during E2E."""
        import base64
        from angelo_agent import apvm_optimizer, context_budget

        # 1. context_budget.compact_program_receipt must preserve Mars receipts in default detail="delta".
        raw_receipt = {
            "success": True, "scene_changed": True,
            "spatial_digest": {"floating_count": 0, "overlap_count": 0, "camera_ok": True},
            "mycelium": {"spatial_contract": {"ok": True}, "stats": {"zones": 4}},
            "speculative": {"accepted_count": 3, "total_zones": 3},
            "semantic_graph": {"version": 1, "nodes": {"A": {"type": "MESH"}}},
            "decompiled_apvm": {"part_count": 5, "compression_ratio_x": 104.6},
            "huge_blob": ["x" * 200 for _ in range(40)],
        }
        compacted = context_budget.compact_program_receipt(raw_receipt, detail="delta")
        for key in ("spatial_digest", "mycelium", "speculative", "semantic_graph", "decompiled_apvm"):
            self.assertIn(key, compacted, f"detail='delta' stripped {key!r}")
            self.assertEqual(compacted[key], raw_receipt[key])

        # 2. _extract_view_frame must decode worker_direct_client's images[0]['data'] PNG even when views[0] lacks path/data.
        sample_png = mars_hydra_tree.encode_png_rgb(bytes([120, 140, 160] * 64), 8, 8)
        worker_view_res = {
            "success": True,
            "views": [{"id": "v-uuid-1", "view_id": "v-uuid-1", "mime": "image/png", "width": 8, "height": 8}],
            "images": [{"id": "v-uuid-1", "mimeType": "image/png", "data": base64.b64encode(sample_png).decode("ascii")}],
        }
        extracted = coding_agent_dispatch._extract_view_frame(worker_view_res, "angelo_view completed")
        self.assertEqual(extracted, sample_png)
        # Non-PNG string in 'data' must still be rejected cleanly (zero false positives).
        with self.assertRaises(ValueError):
            coding_agent_dispatch._extract_view_frame({"data": base64.b64encode(b"not a png payload!!").decode("ascii")})

        # 3. compact_payload_to_budget must preserve compact semantic_graph when oversized SUMMARY payload is truncated.
        big_summary = {
            "ok": True, "read_only": True,
            "results": [{"id": "q0", "kind": "SUMMARY", "ok": True, "data": {
                "objects": [{"name": f"Obj_{i}", "blob": "x" * 260} for i in range(40)],
            }}],
            "semantic_graph": {"version": 1, "nodes": {f"Obj_{i}": {"type": "MESH"} for i in range(12)}, "edges": []},
        }
        q_compacted = context_budget.compact_payload_to_budget(big_summary, tag="angelo_query", max_bytes=4096)
        self.assertTrue(q_compacted.get("truncated"))
        self.assertIn("semantic_graph", q_compacted)
        self.assertEqual(q_compacted["semantic_graph"], big_summary["semantic_graph"])

        # 4. apvm_optimizer.auto_instance_geometry must NOT duplicate from a prototype that already had modifier_add!
        prog = apvm_lite.compile_script_to_program(
            'stone = mat("Stone", color=(0.8, 0.78, 0.72), rough=0.7)\n'
            'box("PierL", (0.55, 0.55, 2.8), at=(-1.6, 3.2, 1.4), mat=stone).bevel(0.03, 2)\n'
            'box("PierR", (0.55, 0.55, 2.8), at=(1.6, 3.2, 1.4), mat=stone).bevel(0.03, 2)\n',
        )
        ops = prog["operations"]
        dup_ops = [op for op in ops if op.get("kind") == "object_duplicate"]
        self.assertEqual(dup_ops, [], f"PierR must not duplicate modifier-bearing PierL: {dup_ops}")


def tearDownModule():
    """Flush cyclic stress-test allocations so subsequent benchmark modules see zero Gen-2 GC debt."""
    gc.collect()


if __name__ == "__main__":
    unittest.main()
