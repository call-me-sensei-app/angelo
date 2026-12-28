# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive unit, E2E, and 1,000-permutation chaos tests for JUPITER-08/09/10."""

import ast
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from angelo_agent import (
    apvm_lite,
    headless_mcp_contract,
    jupiter_grammar_rlvr as j08,
    jupiter_silicon_bridge,
    jupiter_swarm_crdt as j10,
    jupiter_world_to_apvm as j09,
    mars_silicon_bridge,
    program_spec,
)

_ADDON_DIR = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent"


def _ray_plane_z(ro, rd, z0=0.0):
    if abs(rd[2]) < 1e-8:
        return None
    t = (z0 - ro[2]) / rd[2]
    if t <= 1e-4:
        return None
    hx, hy = ro[0] + t * rd[0], ro[1] + t * rd[1]
    return t if (-4.0 <= hx <= 4.0 and -4.0 <= hy <= 4.0) else None


def _ray_aabb(ro, rd, bmin, bmax):
    tmin, tmax = 1e-4, 1e9
    for a in range(3):
        if abs(rd[a]) < 1e-9:
            if ro[a] < bmin[a] or ro[a] > bmax[a]:
                return None
        else:
            inv = 1.0 / rd[a]
            t1, t2 = (bmin[a] - ro[a]) * inv, (bmax[a] - ro[a]) * inv
            if t1 > t2:
                t1, t2 = t2, t1
            tmin, tmax = max(tmin, t1), min(tmax, t2)
            if tmin > tmax:
                return None
    return tmin if tmin > 1e-4 else None


def _ray_sphere(ro, rd, ctr, rad):
    ox, oy, oz = ro[0] - ctr[0], ro[1] - ctr[1], ro[2] - ctr[2]
    a = rd[0] * rd[0] + rd[1] * rd[1] + rd[2] * rd[2]
    b = 2.0 * (ox * rd[0] + oy * rd[1] + oz * rd[2])
    c = ox * ox + oy * oy + oz * oz - rad * rad
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    s = math.sqrt(disc)
    t = (-b - s) / (2.0 * a)
    if t <= 1e-4:
        t = (-b + s) / (2.0 * a)
    return t if t > 1e-4 else None


def _ray_cylinder_z(ro, rd, cx, cy, z0, z1, rad):
    best = None
    ox, oy = ro[0] - cx, ro[1] - cy
    a = rd[0] * rd[0] + rd[1] * rd[1]
    if a > 1e-10:
        b = 2.0 * (ox * rd[0] + oy * rd[1])
        c = ox * ox + oy * oy - rad * rad
        disc = b * b - 4.0 * a * c
        if disc >= 0.0:
            s = math.sqrt(disc)
            for t in ((-b - s) / (2.0 * a), (-b + s) / (2.0 * a)):
                if t > 1e-4:
                    hz = ro[2] + t * rd[2]
                    if z0 <= hz <= z1 and (best is None or t < best):
                        best = t
    if abs(rd[2]) > 1e-8:
        for zc in (z0, z1):
            t = (zc - ro[2]) / rd[2]
            if t > 1e-4:
                hx, hy = ro[0] + t * rd[0] - cx, ro[1] + t * rd[1] - cy
                if hx * hx + hy * hy <= rad * rad and (best is None or t < best):
                    best = t
    return best


def _render_synthetic_room_rgbd(cam_pos, cam_look, *, w=44, h=34, fov_deg=62.0):
    """Raycast a 3D room (floor + table box + sphere lamp + cylinder pillar) into exact RGB-D."""
    right, up, fwd = j09._camera_basis(cam_pos, cam_look)
    fx = fy = (0.5 * w) / math.tan(math.radians(fov_deg) * 0.5)
    cx, cy = (w - 1) * 0.5, (h - 1) * 0.5
    depth_grid, rgb_grid = [], []
    floor_col = (0.55, 0.55, 0.52)
    box_col = (0.62, 0.38, 0.20)
    sph_col = (0.95, 0.78, 0.25)
    cyl_col = (0.45, 0.58, 0.72)
    for v in range(h):
        d_row, c_row = [], []
        yn = (cy - v) / fy
        for u in range(w):
            xn = (u - cx) / fx
            rd = (xn * right[0] + yn * up[0] + fwd[0], xn * right[1] + yn * up[1] + fwd[1], xn * right[2] + yn * up[2] + fwd[2])
            hits = []
            for t, col in (
                (_ray_plane_z(cam_pos, rd, 0.0), floor_col),
                (_ray_aabb(cam_pos, rd, (-0.70, -0.40, 0.0), (0.70, 0.40, 0.75)), box_col),
                (_ray_sphere(cam_pos, rd, (2.10, -0.30, 0.40), 0.40), sph_col),
                (_ray_cylinder_z(cam_pos, rd, -2.00, 0.80, 0.0, 1.70, 0.30), cyl_col),
            ):
                if t is not None:
                    hits.append((t, col))
            if hits:
                t_best, col_best = min(hits, key=lambda x: x[0])
                # Optical-axis depth is exactly t_best since dot(rd, fwd) == 1.
                d_row.append(t_best)
                c_row.append(col_best)
            else:
                d_row.append(0.0)
                c_row.append((0.0, 0.0, 0.0))
        depth_grid.append(d_row)
        rgb_grid.append(c_row)
    return {"depth": depth_grid, "rgb": rgb_grid, "cam_pos": cam_pos, "cam_look_at": cam_look, "fov_deg": fov_deg}


def _build_test_vocab():
    """Vocabulary > 80 tokens spanning multiple uint64 bitmask words with valid & adversarial tokens."""
    toks = [
        "{", "}", "[", "]", ":", ",", "[]", "{}", "<eos>",
        '"tool"', '"arguments"', "true", "false", "null",
        "0", "1", "42", "-3.5", "1024",
        '"scene.blend"', '"background"', '"APPLY"', '"VALIDATE"', '"delta"', '"full"',
        '"PNG"', '"RENDER_STILL"', '"out.png"', '"SUMMARY"', '"ACTION"', '"box(\'A\')"',
    ]
    toks.extend(f'"{t}"' for t in headless_mcp_contract.HEADLESS_TOOL_NAMES)
    toks.extend([
        '"file"', '"mode"', '"script"', '"detail"', '"max_bytes"', '"output"',
        '"kind"', '"samples"', '"format"', '"overwrite"', '"query"', '"scope"', '"limit"', '"compact"',
        '"on_error"', '"rollback"', '"in_place"', '"preview"', '"include_signatures"',
    ])
    # APVM builtins & methods for APVM state tests.
    toks.extend(["box", "sphere", "cyl", "mat", "camera", "deliver", "at", "bevel", "shade"])
    # Adversarial / hallucinated / forbidden tokens (must NEVER pass bitmask!).
    toks.extend([
        '"angelo_magic_hack"', '"bpy_exec"', '"rm_rf"', '"shell_run"', '"INVALID_TOOL"',
        '"bogus_arg"', '"not_an_enum"', "eval", "exec", "__import__", "NaN", "bad{json", "UNCLOSED\"",
    ])
    return list(dict.fromkeys(toks))


class TestJupiterHygieneAndFlags(unittest.TestCase):
    def test_addon_modules_line_budget_and_docstrings(self):
        for name in ("jupiter_grammar_rlvr.py", "jupiter_world_to_apvm.py", "jupiter_swarm_crdt.py"):
            path = _ADDON_DIR / name
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLess(len(lines), 460, f"{name} has {len(lines)} lines (limit < 460)")
            tree = ast.parse(text, filename=str(path))
            doc = ast.get_docstring(tree) or ""
            self.assertIn("NO_NUMPY_OK", doc, f"{name} docstring missing NO_NUMPY_OK")
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for al in node.names:
                        self.assertNotEqual(al.name.split(".")[0], "bpy", f"{name} has top-level bpy import")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotEqual((node.module or "").split(".")[0], "bpy", f"{name} has top-level from bpy import")

    def test_no_numpy_subprocess_import_and_execution(self):
        addons_root = str(_ADDON_DIR.parent)
        script = (
            "import sys\n"
            "sys.modules['numpy'] = None\n"
            "sys.modules['bpy'] = None\n"
            f"sys.path.insert(0, {addons_root!r})\n"
            "from angelo_agent import jupiter_grammar_rlvr as j08, jupiter_world_to_apvm as j09, jupiter_swarm_crdt as j10\n"
            "c = j08.AngeloGrammarCompiler()\n"
            "assert 'angelo_open_file' in c.export_gbnf('HEADLESS_MCP')\n"
            "idx = j08.VocabBitmaskIndex(['{', '\"tool\"', ':', '\"angelo_open_file\"', ',', '\"arguments\"', '}', '\"file\"', '\"a.blend\"', '<eos>'])\n"
            "m = idx.mask_logits([1.0]*10, 'TOOL_NAME')\n"
            "assert m[3] == 1.0 and m[0] < -1e20 and idx.last_backend == 'PYTHON_BITMASK'\n"
            "pts = [(x*0.2, y*0.2, 0.0) for x in range(-3, 4) for y in range(-3, 4)]\n"
            "pts += [(x*0.1, y*0.1, 0.5 + z*0.1) for x in (-1, 1) for y in (-1, 1) for z in range(1, 5)]\n"
            "res = j09.compile_world_to_apvm(pts, min_cluster_pts=8, cluster_eps=0.5)\n"
            "assert res['compiled_ops_count'] >= 2\n"
            "a, b = j10.SwarmSceneCRDT('A'), j10.SwarmSceneCRDT('B')\n"
            "a.create_object('Desk'); b.merge(a); assert a.state_hash() == b.state_hash()\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK subprocess failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_jupiter_08_flag_disabled_raises(self):
        env = {"ANGELO_JUPITER_GRAMMAR_RLVR": "0"}
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.AngeloGrammarCompiler(environ=env)
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.VocabBitmaskIndex(["{"], environ=env)
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.mask_logits([0.0], [1], environ=env)
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.verify_constrained_call("angelo_file_status", "{}", environ=env)
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.score_scene_trajectory({"ok": True}, environ=env)
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.compute_grpo_advantages([0.2, 0.8], environ=env)
        with self.assertRaises(j08.GrammarRlvrDisabledError):
            j08.export_rlvr_jsonl([{"reward": 0.5}], "/tmp/never_written.jsonl", environ=env)

    def test_jupiter_09_flag_disabled_raises(self):
        env = {"ANGELO_JUPITER_WORLD_APVM": "0"}
        with self.assertRaises(j09.WorldToApvmDisabledError):
            j09.lift_rgbd_views_to_pointcloud([{"depth": [[1.0]]}], environ=env)
        with self.assertRaises(j09.WorldToApvmDisabledError):
            j09.load_pointcloud_ply_xyz("/tmp/x.xyz", environ=env)
        with self.assertRaises(j09.WorldToApvmDisabledError):
            j09.segment_world_pointcloud([(0.0, 0.0, 0.0)], environ=env)
        with self.assertRaises(j09.WorldToApvmDisabledError):
            j09.compile_world_to_apvm([(0.0, 0.0, 0.0)], environ=env)

    def test_jupiter_10_flag_disabled_raises(self):
        env = {"ANGELO_JUPITER_SWARM_CRDT": "0"}
        with self.assertRaises(j10.SwarmCrdtDisabledError):
            j10.SwarmSceneCRDT("r1", environ=env)
        crdt = j10.SwarmSceneCRDT("r1")
        crdt.create_object("Cube")
        with self.assertRaises(j10.SwarmCrdtDisabledError):
            crdt.compile_to_apvm_ops(environ=env)

    def test_telemetry_trace_recording(self):
        with tempfile.TemporaryDirectory() as td:
            tlog = os.path.join(td, "trace.jsonl")
            env = {
                "ANGELO_TRACE_TELEMETRY": "1",
                "ANGELO_TRACE_LOG": tlog,
                "ANGELO_JUPITER_GRAMMAR_RLVR": "1",
                "ANGELO_JUPITER_WORLD_APVM": "1",
                "ANGELO_JUPITER_SWARM_CRDT": "1",
            }
            j08.AngeloGrammarCompiler(environ=env).export_gbnf("HEADLESS_MCP")
            j08.verify_constrained_call("angelo_file_status", "{}", environ=env)
            pts = [(x * 0.2, y * 0.2, 0.0) for x in range(-3, 4) for y in range(-3, 4)]
            j09.segment_world_pointcloud(pts, environ=env)
            a, b = j10.SwarmSceneCRDT("A", environ=env), j10.SwarmSceneCRDT("B", environ=env)
            a.create_object("Desk")
            b.merge(a)
            b.compile_to_apvm_ops(environ=env)
            lines = [json.loads(ln) for ln in Path(tlog).read_text(encoding="utf-8").splitlines() if ln.strip()]
            tools_seen = {ln.get("tool") for ln in lines}
            self.assertTrue({"jupiter_grammar_rlvr", "jupiter_world_apvm", "jupiter_swarm_crdt"}.issubset(tools_seen))


class TestJupiter08GrammarRlvr(unittest.TestCase):
    def test_gbnf_headless_mcp_contains_all_11_tools(self):
        gbnf = j08.AngeloGrammarCompiler().export_gbnf("HEADLESS_MCP")
        self.assertIn("root ::= tool-call", gbnf)
        self.assertIn("tool-name ::=", gbnf)
        self.assertEqual(len(headless_mcp_contract.HEADLESS_TOOL_NAMES), 11)
        for tool in headless_mcp_contract.HEADLESS_TOOL_NAMES:
            self.assertIn(tool, gbnf, f"Missing headless tool {tool} in GBNF")

    def test_gbnf_apvm_lite_and_json_schemas(self):
        comp = j08.AngeloGrammarCompiler()
        apvm_gbnf = comp.export_gbnf("APVM_LITE")
        for kw in ("box", "sphere", "cyl", "cone", "torus", "mat", "camera", "deliver", "bevel"):
            self.assertIn(f'"{kw}"', apvm_gbnf)
        hs = comp.export_json_schema("HEADLESS_MCP")
        self.assertEqual(len(hs["oneOf"]), 11)
        self.assertEqual({b["properties"]["tool"]["const"] for b in hs["oneOf"]}, set(headless_mcp_contract.HEADLESS_TOOL_NAMES))
        as_schema = comp.export_json_schema("APVM_LITE")
        self.assertIn("box", as_schema["properties"]["allowed_builtins"]["items"]["enum"])
        with self.assertRaises(j08.GrammarRlvrError):
            comp.export_gbnf("UNKNOWN_MODE")

    def test_bitmask_100_random_logit_decodings_zero_invalid(self):
        vocab = _build_test_vocab()
        idx = j08.VocabBitmaskIndex(vocab)
        bad_ids = [vocab.index(t) for t in ('"angelo_magic_hack"', '"bpy_exec"', '"INVALID_TOOL"', '"bogus_arg"', "NaN", "bad{json", 'UNCLOSED"')]
        rng = random.Random(2026)
        invalid_tokens = 0
        total_ff_skipped = 0
        for _ in range(100):
            state, emitted = "START", []
            for _step in range(28):
                ff, state = idx.fast_forward(state)
                total_ff_skipped += len(ff)
                emitted.extend(ff)
                if state == "EOS":
                    break
                logits = [rng.uniform(-5.0, 5.0) for _ in range(len(vocab))]
                # Aggressively poison adversarial/invalid tokens with huge +100 logits!
                for bid in bad_ids:
                    logits[bid] = 100.0
                masked = idx.mask_logits(logits, state)
                best_id = max(range(len(masked)), key=lambda i: masked[i])
                if best_id not in idx.allowed_tokens(state) or masked[best_id] <= -1e20:
                    invalid_tokens += 1
                emitted.append(best_id)
                state = idx.step(state, best_id)
                if state == "EOS":
                    break
            # Finish closing braces if loop truncated mid-object.
            while state != "EOS":
                ff, state = idx.fast_forward(state)
                emitted.extend(ff)
                if state == "EOS":
                    break
                close_id = vocab.index("}")
                if close_id in idx.allowed_tokens(state):
                    emitted.append(close_id)
                    state = idx.step(state, close_id)
                else:
                    tid = idx.allowed_tokens(state)[0]
                    emitted.append(tid)
                    state = idx.step(state, tid)
            raw_json = "".join(vocab[i] for i in emitted)
            parsed = json.loads(raw_json)
            self.assertIn(parsed["tool"], headless_mcp_contract.HEADLESS_TOOL_SET)
            self.assertIsInstance(parsed["arguments"], dict)
        self.assertEqual(invalid_tokens, 0)
        self.assertGreaterEqual(total_ff_skipped, 700)

    def test_outlines_deterministic_fast_forward(self):
        vocab = _build_test_vocab()
        idx = j08.VocabBitmaskIndex(vocab)
        ff1, st1 = idx.fast_forward("START")
        self.assertEqual([vocab[i] for i in ff1], ["{", '"tool"', ":"])
        self.assertEqual(st1, "TOOL_NAME")
        st2 = idx.step(st1, vocab.index('"angelo_open_file"'))
        ff2, st3 = idx.fast_forward(st2)
        self.assertEqual([vocab[i] for i in ff2], [",", '"arguments"', ":", "{"])
        self.assertEqual(st3, "ARG_KEY:angelo_open_file")
        # Selecting a field fast-forwards ":" deterministically.
        st4 = idx.step(st3, vocab.index('"mode"'))
        ff3, st5 = idx.fast_forward(st4)
        # "mode" in angelo_open_file has enum=["background"] (out-degree 1!), so it fast-forwards BOTH ":" AND '"background"'!
        self.assertEqual([vocab[i] for i in ff3], [":", '"background"'])
        self.assertEqual(st5, "ARG_COMMA_OR_CLOSE:angelo_open_file")

    def test_mask_logits_module_and_native_bridge_hook(self):
        vocab = _build_test_vocab()
        idx = j08.VocabBitmaskIndex(vocab)
        logits = [float(i) * 0.1 for i in range(len(vocab))]
        bs = idx.bitmask_for_state("TOOL_NAME")
        m_mod = j08.mask_logits(logits, bs)
        m_idx = idx.mask_logits(logits, "TOOL_NAME")
        self.assertEqual(len(m_mod), len(vocab))
        for a, b in zip(m_mod, m_idx):
            self.assertAlmostEqual(a, b, places=5)
        # Verify native bridge call path when native symbol is present.
        called = {"n": 0}
        def _fake_native(arr, bitset):
            called["n"] += 1
            out = list(arr.tolist() if hasattr(arr, "tolist") else arr)
            for i in range(len(out)):
                if not ((int(bitset[i >> 6]) >> (i & 63)) & 1):
                    out[i] = -1.0e30
            return out, len(idx.allowed_tokens("TOOL_NAME"))
        with mock.patch.object(jupiter_silicon_bridge, "apply_grammar_bitmask_native", side_effect=_fake_native):
            m_nat = idx.mask_logits(logits, "TOOL_NAME")
        self.assertGreaterEqual(called["n"], 1)
        self.assertEqual(idx.last_backend, "NATIVE_BITMASK")
        for a, b in zip(m_nat, m_idx):
            self.assertTrue(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-5), f"{a} != {b}")

    def test_mask_logits_multiword_uint64_bitset_exactness(self):
        vocab = [f"tok_{i}" for i in range(195)]
        allowed = {0, 1, 63, 64, 65, 127, 128, 194}
        bs = j08._pack_bitset(allowed, len(vocab))
        self.assertEqual(len(bs), 4)
        logits = [2.5] * len(vocab)
        masked = j08.mask_logits(logits, bs)
        for i, v in enumerate(masked):
            if i in allowed:
                self.assertAlmostEqual(v, 2.5, places=5)
            else:
                self.assertLess(v, -1e20)

    def test_verify_constrained_call_accepts_valid_and_rejects_hallucinations(self):
        ok1 = j08.verify_constrained_call("angelo_open_file", '{"file": "hero.blend", "mode": "background"}')
        self.assertTrue(ok1["valid"], ok1["errors"])
        self.assertEqual(ok1["parsed_args"]["file"], "hero.blend")
        ok2 = j08.verify_constrained_call("angelo_scene_program", {"script": "box('A')", "mode": "APPLY", "detail": "delta"})
        self.assertTrue(ok2["valid"], ok2["errors"])
        ok3 = j08.verify_constrained_call("angelo_query", '{"queries": [{"kind": "SUMMARY"}]}')
        self.assertTrue(ok3["valid"], ok3["errors"])
        # Reject hallucinated tool.
        bad_tool = j08.verify_constrained_call("angelo_magic_render", "{}")
        self.assertFalse(bad_tool["valid"])
        # Reject broken JSON & NaN.
        self.assertFalse(j08.verify_constrained_call("angelo_file_status", "{broken")["valid"])
        self.assertFalse(j08.verify_constrained_call("angelo_scene_program", '{"max_bytes": NaN}')["valid"])
        # Reject missing required field.
        self.assertFalse(j08.verify_constrained_call("angelo_open_file", "{}")["valid"])
        # Reject unknown field when additionalProperties is False.
        self.assertFalse(j08.verify_constrained_call("angelo_open_file", '{"file": "a.blend", "hallucinated": 1}')["valid"])
        # Reject invalid enum & wrong type.
        self.assertFalse(j08.verify_constrained_call("angelo_scene_program", '{"mode": "TURBO_HACK"}')["valid"])
        self.assertFalse(j08.verify_constrained_call("angelo_scene_program", '{"max_bytes": "not_int"}')["valid"])

    def test_score_scene_trajectory_verifiable_reward_ordering(self):
        r_bad_syn = j08.score_scene_trajectory({"ok": True}, syntax_valid=False)
        r_fail = j08.score_scene_trajectory({"ok": False, "errors": ["boom"]})
        r_float = j08.score_scene_trajectory(
            {"ok": True},
            spatial_digest={"object_count": 4, "floating_count": 2, "interpenetration_count": 1, "visibility_pct": 50.0, "clipped": True},
            lookdev_psnr=16.0, tool_calls=6,
        )
        r_slow_ok = j08.score_scene_trajectory(
            {"ok": True},
            spatial_digest={"object_count": 4, "floating_count": 0, "interpenetration_count": 0, "visibility_pct": 98.0, "clipped": False},
            lookdev_psnr=34.0, tool_calls=8,
        )
        r_perfect = j08.score_scene_trajectory(
            {"ok": True},
            spatial_digest={"object_count": 4, "floating_count": 0, "interpenetration_count": 0, "visibility_pct": 100.0, "clipped": False},
            lookdev_psnr=36.0, tool_calls=1,
        )
        for r in (r_bad_syn, r_fail, r_float, r_slow_ok, r_perfect):
            self.assertGreaterEqual(r["reward"], -1.0)
            self.assertLessEqual(r["reward"], 1.0)
        self.assertEqual(r_bad_syn["reward"], -1.0)
        self.assertLess(r_bad_syn["reward"], r_fail["reward"])
        self.assertLess(r_fail["reward"], r_float["reward"])
        self.assertLess(r_float["reward"], r_slow_ok["reward"])
        self.assertLess(r_slow_ok["reward"], r_perfect["reward"])
        self.assertAlmostEqual(r_perfect["reward"], 1.0, places=5)

    def test_compute_grpo_advantages_zero_mean_unit_std(self):
        rewards = [-0.6, 0.1, 0.4, 0.9, 0.95]
        adv = j08.compute_grpo_advantages(rewards, eps=1e-8)
        self.assertEqual(len(adv), len(rewards))
        mean = sum(adv) / len(adv)
        std = math.sqrt(sum((a - mean) ** 2 for a in adv) / len(adv))
        self.assertAlmostEqual(mean, 0.0, places=9)
        self.assertAlmostEqual(std, 1.0, places=5)
        # Identical rewards -> zero advantages without division by zero.
        self.assertEqual(j08.compute_grpo_advantages([0.5, 0.5, 0.5]), [0.0, 0.0, 0.0])
        # Accepts trajectory score dicts directly.
        dicts = [j08.score_scene_trajectory({"ok": True}, tool_calls=c) for c in (1, 4, 10)]
        adv_d = j08.compute_grpo_advantages(dicts)
        self.assertGreater(adv_d[0], adv_d[2])

    def test_export_rlvr_jsonl_roundtrip_and_auto_scoring(self):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "sub", "grpo_episodes.jsonl")
            trajs = [
                {"prompt": "build table", "completion": "box('Table')", "receipt": {"ok": True}, "spatial_digest": {"object_count": 1, "floating_count": 0}, "tool_calls": 1},
                {"prompt": "build table", "completion": "bad", "receipt": {"ok": False}, "syntax_valid": False, "tool_calls": 4},
                {"prompt": "build lamp", "completion": "sphere('Lamp')", "reward": 0.85},
                {"prompt": "build lamp", "completion": "sphere('Lamp2')", "reward": 0.15},
            ]
            rep = j08.export_rlvr_jsonl(trajs, out)
            self.assertEqual(rep["count"], 4)
            rows = [json.loads(line) for line in Path(out).read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[0]["schema_version"], "angelo.rlvr.v1")
            self.assertAlmostEqual(rows[0]["advantage"] + rows[1]["advantage"], 0.0, places=4)
            self.assertGreater(rows[0]["advantage"], 0.0)
            self.assertAlmostEqual(rows[2]["advantage"] + rows[3]["advantage"], 0.0, places=4)
            with self.assertRaises(j08.GrammarRlvrError):
                j08.export_rlvr_jsonl(trajs, "bad\x00path.jsonl")

    def test_apvm_bitmask_state_allows_only_valid_builtins(self):
        vocab = _build_test_vocab()
        idx = j08.VocabBitmaskIndex(vocab, mode="APVM_LITE")
        allowed_toks = {vocab[i] for i in idx.allowed_tokens("APVM_BUILTIN")}
        self.assertTrue({"box", "sphere", "cyl", "mat", "camera", "deliver"}.issubset(allowed_toks))
        for bad in ("eval", "exec", "__import__", "NaN"):
            self.assertNotIn(bad, allowed_toks)


class TestJupiter09WorldToApvm(unittest.TestCase):
    def test_synthetic_3d_room_rgbd_to_apvm_end_to_end(self):
        views = [
            _render_synthetic_room_rgbd((0.2, -4.6, 2.3), (0.0, 0.1, 0.55)),
            _render_synthetic_room_rgbd((4.5, 2.8, 2.5), (0.0, 0.1, 0.55)),
            _render_synthetic_room_rgbd((-4.6, -2.4, 2.4), (0.0, 0.1, 0.55)),
            _render_synthetic_room_rgbd((-0.3, 4.7, 2.3), (0.0, 0.1, 0.55)),
        ]
        lifted = j09.lift_rgbd_views_to_pointcloud(views)
        self.assertEqual(lifted["num_views"], 4)
        self.assertGreater(lifted["num_points"], 1500)
        self.assertIsNotNone(lifted["colors"])

        seg = j09.segment_world_pointcloud(lifted["points"], colors_rgb=lifted["colors"], plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=15)
        self.assertGreater(seg["ground_count"], 500)
        self.assertEqual(seg["num_clusters"], 3)
        a, b, c, d = seg["ground_plane"]
        self.assertGreater(abs(c), 0.98)
        self.assertLess(abs(d), 0.05)

        res = j09.compile_world_to_apvm(
            lifted["points"], colors_rgb=lifted["colors"], scene_name="SyntheticRoom",
            tolerance=0.09, plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=15, add_ground=True,
        )
        self.assertEqual(res["num_objects"], 3)
        self.assertTrue(res["has_ground"])
        recovered_prims = {obj["primitive"] for obj in res["objects"]}
        self.assertEqual(recovered_prims, {"box", "sphere", "cyl"}, f"Got objects: {res['objects']}")
        self.assertLess(res["mean_rms_error"], 0.05)
        self.assertIn("mat(", res["apvm_source"])
        self.assertIn('plane("Ground"', res["apvm_source"])
        self.assertIn('camera("CaptureCam"', res["apvm_source"])
        # Actually re-compile emitted APVM-Lite source directly through apvm_lite!
        recompiled = apvm_lite.compile_script_to_program(res["apvm_source"])
        ops = recompiled["operations"]
        self.assertEqual(len(ops), res["compiled_ops_count"])
        prim_ops = [op for op in ops if op["kind"] == "create_primitive"]
        self.assertEqual(len(prim_ops), 4)  # Ground plane + box + sphere + cylinder
        self.assertTrue(any(op["kind"] == "camera_create" for op in ops))
        self.assertGreaterEqual(sum(1 for op in ops if op["kind"] == "material_principled"), 4)
        # Verify grounding & approximate centers for recovered primitives.
        by_prim = {obj["primitive"]: obj for obj in res["objects"]}
        self.assertAlmostEqual(by_prim["sphere"]["params"]["r"], 0.40, delta=0.06)
        self.assertAlmostEqual(by_prim["sphere"]["at"][0], 2.10, delta=0.08)
        self.assertAlmostEqual(by_prim["cyl"]["params"]["r"], 0.30, delta=0.06)
        self.assertAlmostEqual(by_prim["cyl"]["params"]["h"], 1.70, delta=0.10)
        self.assertAlmostEqual(by_prim["box"]["params"]["size"][2], 0.75, delta=0.10)

    def test_lift_rgbd_single_and_multiview_exact_geometry(self):
        # Single center pixel looking along +Y at depth 2.5 -> exact world point (0, -1.5, 1.0).
        view = {
            "depth": [[0.0, 0.0, 0.0], [0.0, 2.5, 0.0], [0.0, 0.0, 0.0]],
            "rgb": [[[0, 0, 0]] * 3, [[0, 0, 0], [255, 128, 0], [0, 0, 0]], [[0, 0, 0]] * 3],
            "cam_pos": (0.0, -4.0, 1.0), "cam_look_at": (0.0, 0.0, 1.0), "fov_deg": 60.0,
        }
        out = j09.lift_rgbd_views_to_pointcloud([view])
        self.assertEqual(out["num_points"], 1)
        px, py, pz = out["points"][0]
        self.assertAlmostEqual(px, 0.0, places=5)
        self.assertAlmostEqual(py, -1.5, places=5)
        self.assertAlmostEqual(pz, 1.0, places=5)
        self.assertAlmostEqual(out["colors"][0][0], 1.0, places=4)
        self.assertAlmostEqual(out["colors"][0][1], 128.0 / 255.0, places=4)

    def test_load_pointcloud_xyz_with_comments_and_rgb(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "scan.xyz")
            Path(p).write_text("# VGGT point cloud\n\n0.0 0.0 0.0 255 0 0\n1.0, 2.0, 3.0, 0, 128, 255\n", encoding="utf-8")
            out = j09.load_pointcloud_ply_xyz(p)
            self.assertEqual(out["format"], "xyz")
            self.assertEqual(out["num_points"], 2)
            self.assertEqual(out["points"][1], (1.0, 2.0, 3.0))
            self.assertAlmostEqual(out["colors"][0][0], 1.0, places=4)

    def test_load_pointcloud_ascii_ply_arbitrary_property_order(self):
        with tempfile.TemporaryDirectory() as td:
            ply = os.path.join(td, "capture.ply")
            Path(ply).write_text(
                "ply\nformat ascii 1.0\nelement vertex 2\n"
                "property float nx\nproperty float x\nproperty float y\nproperty float z\n"
                "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
                "0.0 1.5 -0.5 2.0 255 128 64\n0.0 -1.0 0.25 0.0 0 255 0\n",
                encoding="utf-8",
            )
            out = j09.load_pointcloud_ply_xyz(ply)
            self.assertEqual(out["format"], "ply")
            self.assertEqual(out["num_points"], 2)
            self.assertEqual(out["points"][0], (1.5, -0.5, 2.0))
            self.assertAlmostEqual(out["colors"][1][1], 1.0, places=4)
            bad_ply = os.path.join(td, "bin.ply")
            Path(bad_ply).write_text("ply\nformat binary_little_endian 1.0\nend_header\n", encoding="utf-8")
            with self.assertRaises(j09.WorldToApvmError):
                j09.load_pointcloud_ply_xyz(bad_ply)

    def test_segment_world_pointcloud_noise_rejection_and_ground_plane(self):
        pts = [(x * 0.25, y * 0.25, 0.0) for x in range(-6, 7) for y in range(-6, 7)]
        # Cluster 1 around (-1.5, 0, 0.5), Cluster 2 around (1.5, 0, 0.5), plus 3 noise outliers.
        pts += [(-1.5 + 0.08 * i, 0.08 * j, 0.4 + 0.08 * k) for i in range(3) for j in range(3) for k in range(3)]
        pts += [(1.5 + 0.08 * i, 0.08 * j, 0.4 + 0.08 * k) for i in range(3) for j in range(3) for k in range(3)]
        pts += [(5.0, 5.0, 3.0), (5.05, 5.0, 3.0), (-5.0, -5.0, 4.0)]
        seg = j09.segment_world_pointcloud(pts, plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=12)
        self.assertEqual(seg["num_clusters"], 2)
        self.assertEqual(seg["noise_count"], 3)
        self.assertEqual(seg["ground_count"], 169)

    def test_segment_world_pointcloud_native_bridge_hook(self):
        pts = [(0.0, 0.0, 0.0)] * 15 + [(1.0, 1.0, 1.0)] * 15
        cols = [(0.5, 0.5, 0.5)] * 15 + [(0.9, 0.1, 0.2)] * 15
        fake_labels = [-2] * 15 + [0] * 15
        fake_ret = {"num_clusters": 1, "labels": fake_labels, "ground_plane": (0.0, 0.0, 1.0, 0.0)}
        with mock.patch.object(jupiter_silicon_bridge, "pointcloud_segment_native", return_value=fake_ret):
            seg = j09.segment_world_pointcloud(pts, colors_rgb=cols)
        self.assertEqual(seg["backend"], "NATIVE_SEGMENT")
        self.assertEqual(seg["num_clusters"], 1)
        self.assertAlmostEqual(seg["clusters"][0]["dominant_color"][0], 0.9, places=3)

    def test_compile_world_to_apvm_native_ransac_hook(self):
        pts = [(x * 0.25, y * 0.25, 0.0) for x in range(-4, 5) for y in range(-4, 5)]
        pts += [(0.5 * math.sin(p) * math.cos(t), 0.5 * math.sin(p) * math.sin(t), 0.5 + 0.5 * math.cos(p)) for p in (0.4, 0.8, 1.2, 1.6, 2.0) for t in [i * math.tau / 12 for i in range(12)]]
        fake_fit = {"prim_type": 2, "primitive": "SPHERE", "center": [0.0, 0.0, 0.5], "dims": [1.0, 1.0, 1.0], "axis": [0.0, 0.0, 1.0], "major_r": 0.5, "minor_r": 0.0, "r_bottom": 0.0, "r_top": 0.0, "rms_error": 0.005, "max_error": 0.01, "inlier_ratio": 0.99}
        with mock.patch.object(mars_silicon_bridge, "ransac_fit_native", return_value=fake_fit):
            res = j09.compile_world_to_apvm(pts, min_cluster_pts=12)
        self.assertIn("NATIVE_RANSAC", res["backend"])
        self.assertEqual(res["objects"][0]["primitive"], "sphere")
        self.assertGreaterEqual(res["compiled_ops_count"], 2)

    def test_compile_world_to_apvm_cone_and_torus_recovery(self):
        pts = [(x * 0.3, y * 0.3, 0.0) for x in range(-6, 7) for y in range(-6, 7)]
        # Cone at (-1.5, 0, z in [0.1, 1.3]): r(z) tapers 0.45 -> 0.0.
        for zi in range(1, 13):
            z = 0.1 + 1.2 * (zi / 12.0)
            r = 0.45 * (1.0 - zi / 12.0)
            for si in range(20):
                th = math.tau * si / 20.0
                pts.append((-1.5 + r * math.cos(th), r * math.sin(th), z))
        # Torus at (1.8, 0, 0.6): major=0.5, minor=0.14.
        for ui in range(24):
            u = math.tau * ui / 24.0
            for vi in range(12):
                v = math.tau * vi / 12.0
                rr = 0.5 + 0.14 * math.cos(v)
                pts.append((1.8 + rr * math.cos(u), rr * math.sin(u), 0.6 + 0.14 * math.sin(v)))
        res = j09.compile_world_to_apvm(pts, tolerance=0.08, cluster_eps=0.35, min_cluster_pts=15)
        self.assertEqual({o["primitive"] for o in res["objects"]}, {"cone", "torus"})
        prog = apvm_lite.compile_script_to_program(res["apvm_source"])
        self.assertGreaterEqual(len(prog["operations"]), 4)

    def test_compile_world_to_apvm_without_ground_plane(self):
        pts = [(math.sin(p) * math.cos(t) * 0.4, math.sin(p) * math.sin(t) * 0.4, 1.5 + math.cos(p) * 0.4) for p in (0.4, 0.9, 1.4, 1.9, 2.4) for t in [i * math.tau / 12 for i in range(12)]]
        res = j09.compile_world_to_apvm(pts, add_ground=False, min_cluster_pts=12)
        self.assertFalse(res["has_ground"])
        self.assertEqual(res["num_objects"], 1)
        self.assertEqual(res["objects"][0]["primitive"], "sphere")
        self.assertNotIn('plane("Ground"', res["apvm_source"])


class TestJupiter10SwarmCrdt(unittest.TestCase):
    def test_hlc_timestamp_total_order_and_causality(self):
        t1 = j10.HlcTimestamp(1000, 0, "A")
        t2 = j10.HlcTimestamp(1000, 0, "B")
        t3 = j10.HlcTimestamp(1000, 1, "A")
        t4 = j10.HlcTimestamp(1001, 0, "A")
        self.assertTrue(t1 < t2 < t3 < t4)
        self.assertEqual(j10.HlcTimestamp.from_any(t2.to_dict()), t2)

    def test_kleppmann_tpds2022_concurrent_cycle_both_orders(self):
        """Exact Kleppmann et al. TPDS 2022 concurrent cycle test in BOTH delivery orders."""
        seed_a = j10.SwarmSceneCRDT("init")
        op_desk = seed_a.create_object("Desk", primitive="CUBE", wall_ms=100)
        op_lamp = seed_a.create_object("Lamp", primitive="UV_SPHERE", wall_ms=101)

        rep_a, rep_b = j10.SwarmSceneCRDT("A"), j10.SwarmSceneCRDT("B")
        rep_a.merge([op_desk, op_lamp])
        rep_b.merge([op_desk, op_lamp])

        # Concurrent cycle-creating moves at the exact same wall_ms!
        move_a = rep_a.move("Lamp", "Desk", wall_ms=500)
        move_b = rep_b.move("Desk", "Lamp", wall_ms=500)

        # Order 1: [A, B] on rep_a; Order 2: [B, A] on rep_b.
        rep_a.apply_op(move_b)
        rep_b.apply_op(move_a)

        self.assertTrue(rep_a.verify_acyclic())
        self.assertTrue(rep_b.verify_acyclic())
        self.assertEqual(rep_a.state_hash(), rep_b.state_hash())
        self.assertEqual(rep_a.snapshot(), rep_b.snapshot())
        # Since (500, 0, "A") < (500, 0, "B"), Lamp->Desk executes first and Desk->Lamp is cycle-rejected!
        self.assertEqual(rep_a.snapshot()["objects"]["Lamp"]["parent"], "Desk")
        self.assertIsNone(rep_a.snapshot()["objects"]["Desk"]["parent"])

    def test_kleppmann_3node_cycle_resolution(self):
        import itertools
        init = j10.SwarmSceneCRDT("0")
        base_ops = [init.create_object(n, wall_ms=10 + i) for i, n in enumerate(("A", "B", "C"))]
        r1, r2, r3 = j10.SwarmSceneCRDT("r1"), j10.SwarmSceneCRDT("r2"), j10.SwarmSceneCRDT("r3")
        for r in (r1, r2, r3):
            r.merge(base_ops)
        m1 = r1.move("A", "B", wall_ms=200)
        m2 = r2.move("B", "C", wall_ms=200)
        m3 = r3.move("C", "A", wall_ms=200)
        hashes = set()
        for perm in itertools.permutations((m1, m2, m3)):
            rx = j10.SwarmSceneCRDT("eval")
            rx.merge(base_ops)
            rx.merge(perm)
            self.assertTrue(rx.verify_acyclic())
            hashes.add(rx.state_hash())
        self.assertEqual(len(hashes), 1)

    def test_concurrent_field_level_lww_merge_preserves_both(self):
        a, b = j10.SwarmSceneCRDT("agent_a"), j10.SwarmSceneCRDT("agent_b")
        c_op = a.create_object("Lamp", primitive="UV_SPHERE", wall_ms=100)
        b.apply_op(c_op)
        op_loc = a.set_prop("Lamp", "location", [1.5, -0.5, 0.8], wall_ms=200)
        op_rough = b.set_prop("Lamp", "roughness", 0.22, wall_ms=200)
        a.apply_op(op_rough)
        b.apply_op(op_loc)
        self.assertEqual(a.state_hash(), b.state_hash())
        props = a.snapshot()["objects"]["Lamp"]["props"]
        self.assertEqual(props["location"], [1.5, -0.5, 0.8])
        self.assertAlmostEqual(props["roughness"], 0.22, places=6)

    def test_same_field_concurrent_edit_deterministic_lww(self):
        a, b = j10.SwarmSceneCRDT("agent_a"), j10.SwarmSceneCRDT("agent_b")
        c_op = a.create_object("Cube", wall_ms=50)
        b.apply_op(c_op)
        op_a = a.set_prop("Cube", "roughness", 0.1, wall_ms=300)
        op_b = b.set_prop("Cube", "roughness", 0.9, wall_ms=300)
        a.apply_op(op_b)
        b.apply_op(op_a)
        self.assertEqual(a.state_hash(), b.state_hash())
        self.assertAlmostEqual(a.snapshot()["objects"]["Cube"]["props"]["roughness"], 0.9)

    def test_orset_add_wins_over_concurrent_delete(self):
        a, b = j10.SwarmSceneCRDT("A"), j10.SwarmSceneCRDT("B")
        c0 = a.create_object("Chair", wall_ms=100)
        b.apply_op(c0)
        del_a = a.delete_object("Chair", wall_ms=200)
        add_b = b.create_object("Chair", primitive="CUBE", wall_ms=200)
        a.apply_op(add_b)
        b.apply_op(del_a)
        self.assertEqual(a.state_hash(), b.state_hash())
        self.assertIn("Chair", a.snapshot()["objects"])
        # Non-concurrent delete arriving BEFORE create still removes the object cleanly!
        c1 = j10.SwarmSceneCRDT("C")
        del_c = a.delete_object("Chair", wall_ms=400)
        c1.apply_op(del_c)
        c1.apply_op(c0)
        c1.apply_op(add_b)
        self.assertNotIn("Chair", c1.snapshot()["objects"])

    def test_peritext_anchored_spans_concurrent_merge_and_remove(self):
        a, b = j10.SwarmSceneCRDT("A"), j10.SwarmSceneCRDT("B")
        c0 = a.create_object("Door", wall_ms=100)
        b.apply_op(c0)
        sp_a = a.add_span("Door", "animation", 1, 48, {"data_path": "rotation_euler", "interpolation": "LINEAR", "end_value": 1.57}, wall_ms=200)
        sp_b = b.add_span("Door", "animation", 24, 96, {"interpolation": "BEZIER", "easing": "EASE_OUT"}, wall_ms=205)
        a.apply_op(sp_b)
        b.apply_op(sp_a)
        self.assertEqual(a.state_hash(), b.state_hash())
        merged_30 = a.resolve_spans("Door", "animation", at_pos=30)
        self.assertEqual(merged_30["data_path"], "rotation_euler")  # preserved from A
        self.assertEqual(merged_30["interpolation"], "BEZIER")      # later B wins overlap
        self.assertEqual(merged_30["easing"], "EASE_OUT")           # preserved from B
        # Remove arriving before add still removes span.
        rem_op = a.remove_span("Door", sp_a.payload["span_id"], wall_ms=300)
        c = j10.SwarmSceneCRDT("C")
        c.merge([c0, rem_op, sp_a, sp_b])
        self.assertEqual(len(c.resolve_spans("Door", "animation")), 1)

    def test_idempotence_duplicate_delivery_and_delta_sync(self):
        a, b = j10.SwarmSceneCRDT("A"), j10.SwarmSceneCRDT("B")
        op1 = a.create_object("Table", wall_ms=100)
        op2 = a.set_prop("Table", "location", [0.0, 0.0, 0.4], wall_ms=105)
        self.assertTrue(b.apply_op(op1))
        self.assertFalse(b.apply_op(op1))
        delta = a.export_ops(since_ts=op1.ts)
        self.assertEqual(len(delta), 1)
        self.assertEqual(b.merge(delta), 1)
        self.assertEqual(b.merge(delta), 0)
        self.assertEqual(a.state_hash(), b.state_hash())

    def test_compile_to_apvm_ops_validates_against_angelo_program_spec(self):
        r = j10.SwarmSceneCRDT("studio_1")
        r.create_object("Desk", primitive="BOX", props={"location": [0.0, 0.0, 0.4], "scale": [1.4, 0.8, 0.8], "base_color": [0.55, 0.35, 0.18], "roughness": 0.45})
        r.create_object("Lamp", primitive="SPHERE", parent="Desk", props={"location": [0.3, 0.0, 0.95], "radius": 0.18, "metallic": 0.8, "roughness": 0.2})
        r.create_object("KeyLight", primitive="LIGHT", props={"location": [2.0, -2.0, 3.5], "light_type": "AREA", "light_energy": 350.0, "base_color": [1.0, 0.96, 0.9]})
        r.create_object("MainCam", primitive="CAMERA", props={"location": [3.5, -3.5, 2.2], "look_at": [0.0, 0.0, 0.5], "lens": 35.0})
        r.add_span("Desk", "modifier", 0, 1, {"type": "BEVEL", "width": 0.02, "segments": 3})
        r.add_span("Lamp", "animation", 1, 48, {"data_path": "location", "index": 2, "interpolation": "BEZIER", "start_value": 0.95, "end_value": 1.25})
        ops = r.compile_to_apvm_ops()
        # Validate directly against Angelo's real canonical program_spec validator!
        validated = program_spec.validate_program({"mode": "APPLY", "operations": ops})
        self.assertEqual(len(validated["operations"]), len(ops))
        kinds = [op["kind"] for op in ops]
        self.assertIn("create_primitive", kinds)
        self.assertIn("parent_set", kinds)
        self.assertIn("material_principled", kinds)
        self.assertIn("light_create", kinds)
        self.assertIn("camera_create", kinds)
        self.assertIn("modifier_add", kinds)
        self.assertIn("keyframes_set", kinds)
        # Desk must be created strictly before Lamp is parented to Desk.
        desk_idx = next(i for i, op in enumerate(ops) if op["kind"] == "create_primitive" and op["parameters"]["name"] == "Desk")
        par_idx = next(i for i, op in enumerate(ops) if op["kind"] == "parent_set")
        self.assertLess(desk_idx, par_idx)

    def test_1000_permutation_6_replica_randomized_chaos_fuzzer(self):
        """1,000-permutation chaos fuzzer across 6 concurrent agent replicas: 100% convergence & 0 cycles!"""
        rng = random.Random(400_10)
        replicas = [j10.SwarmSceneCRDT(f"agent_{i}") for i in range(6)]
        node_pool = [f"Obj_{i}" for i in range(10)]
        prop_fields = ("location", "rotation", "scale", "roughness", "metallic", "material", "base_color")
        all_ops, span_ids = [], []

        # Phase 1: Concurrent chaos workload across 6 partially-synced replicas.
        for step in range(90):
            rep = replicas[rng.randrange(6)]
            # Deliberately reuse timestamps often to trigger tie-breaking & concurrent cycle races!
            wall = 1000 + (step // 3) * 5
            act = rng.random()
            if step < 12 or act < 0.22:
                oid = node_pool[step % len(node_pool) if step < 10 else rng.randrange(len(node_pool))]
                par = rng.choice([None, *node_pool[:6]])
                prim = rng.choice(["CUBE", "UV_SPHERE", "CYLINDER", "CONE"])
                op = rep.create_object(oid, primitive=prim, parent=par, wall_ms=wall)
            elif act < 0.56:
                child = rng.choice(node_pool)
                parent = rng.choice([None, *node_pool])
                op = rep.move(child, parent, wall_ms=wall)
            elif act < 0.78:
                oid, fld = rng.choice(node_pool), rng.choice(prop_fields)
                val = ([round(rng.uniform(-2.0, 2.0), 2) for _ in range(3)] if fld in ("location", "rotation")
                       else [round(rng.uniform(0.3, 2.0), 2) for _ in range(3)] if fld == "scale"
                       else [round(rng.random(), 2) for _ in range(3)] if fld == "base_color"
                       else f"Mat_{rng.randrange(4)}" if fld == "material"
                       else round(rng.random(), 3))
                op = rep.set_prop(oid, fld, val, wall_ms=wall)
            elif act < 0.88:
                oid = rng.choice(node_pool)
                t0 = rng.randint(1, 30)
                trk = rng.choice(["animation", "modifier"])
                attrs = {"type": "BEVEL", "width": 0.02, "segments": 2} if trk == "modifier" else {"data_path": "location", "interpolation": rng.choice(["LINEAR", "BEZIER"]), "end_value": round(rng.random(), 2)}
                op = rep.add_span(oid, trk, t0, t0 + rng.randint(5, 40), attrs, wall_ms=wall)
                span_ids.append((oid, op.payload["span_id"]))
            elif act < 0.93 and span_ids:
                oid, sid = rng.choice(span_ids)
                op = rep.remove_span(oid, sid, wall_ms=wall)
            else:
                op = rep.delete_object(rng.choice(node_pool), wall_ms=wall)
            all_ops.append(op.to_dict())
            # Partial gossip to 1-2 random peers to create realistic causal + concurrent histories.
            for peer in rng.sample(replicas, k=rng.randint(1, 2)):
                peer.apply_op(op)

        # Phase 2: Deliver all ops in 1,000 arbitrary shuffled + duplicated permutations!
        hashes = set()
        final_replica = None
        for p_idx in range(1000):
            perm = list(all_ops)
            rng.shuffle(perm)
            # Inject random duplicate deliveries on every 5th permutation.
            if p_idx % 5 == 0:
                perm.extend(rng.sample(all_ops, k=10))
                rng.shuffle(perm)
            sim = j10.SwarmSceneCRDT(f"sim_{p_idx % 6}")
            sim.merge(perm)
            self.assertTrue(sim.verify_acyclic(), f"Cycle detected on permutation {p_idx}!")
            hashes.add(sim.state_hash())
            final_replica = sim
        self.assertEqual(len(hashes), 1, f"Divergence across 1,000 permutations: {len(hashes)} unique hashes!")
        # Verify all 6 original replicas also converge to the exact same hash after full merge!
        for rep in replicas:
            rep.merge(all_ops)
            self.assertTrue(rep.verify_acyclic())
            self.assertIn(rep.state_hash(), hashes)
        ops = final_replica.compile_to_apvm_ops()
        self.assertIsInstance(ops, list)
        if ops:
            program_spec.validate_program({"mode": "APPLY", "operations": ops})

    def test_delete_parent_reparents_live_child_cleanly(self):
        r = j10.SwarmSceneCRDT("r1")
        r.create_object("Root", wall_ms=10)
        r.create_object("Mid", parent="Root", wall_ms=20)
        r.create_object("Leaf", parent="Mid", wall_ms=30)
        r.delete_object("Mid", wall_ms=40)
        self.assertTrue(r.verify_acyclic())
        snap = r.snapshot()
        self.assertNotIn("Mid", snap["objects"])
        self.assertEqual(snap["objects"]["Leaf"]["parent"], "Root")
        ops = r.compile_to_apvm_ops()
        program_spec.validate_program({"mode": "APPLY", "operations": ops})


if __name__ == "__main__":
    unittest.main()
