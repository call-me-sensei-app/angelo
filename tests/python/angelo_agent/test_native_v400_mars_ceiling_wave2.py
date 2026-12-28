# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deep unit, benchmark, & integration tests for Angelo v4.0.0 Mars Ceiling Wave 2:

1. MARS-01 CHRONOS Live (``mars_chronos_live.py``):
   - ``JsonToolArgScriptTap`` char-by-char JSON unescaping across 1/2/3/7/random byte boundaries
     (quotes, backslashes, newlines, tabs, ``\\uXXXX``, UTF-16 surrogate pairs, nested decoys).
   - ``ChronosLiveExecutor`` mid-stream speculative pre-execution overlap speedup & 100%
     bit-identical output parity with single-shot ``apvm_lite.compile_script_to_program``.
   - True mid-stream early-abort on line 2 with ``cancel_fn()``, ``surgical_fix``, & >95% token savings.
2. MARS-02 MYCELIUM Stage (``mars_mycelium_stage.py``):
   - ``HOST_PLAN`` compilation, spatial contract, dedup stats, and oracle digest.
   - Mocked native ``_bpy._angelo_stage`` full detach/attach/relink/1-Undo & mid-zone rollback proof.
   - Live macOS Angelo binary end-to-end detached-Main multi-zone staging + 1-Undo test (when binary present).
3. MARS-12 SPECULATIVE-3D Upgrade (``mars_speculative_draft.py``):
   - Cross-platform ``discover_local_draft_backend`` (macOS Apple Silicon MLX/Ollama/llama.cpp vs
     Linux/Windows CUDA/ROCm/Vulkan llama.cpp/Ollama/vLLM, explicit env, non-blocking offline).
   - Zero-cost (<1ms) deterministic ``_builtin_parametric_expand`` across ALL 5 studio archetypes.
   - Closed-loop ``score_rlvr_trajectory`` reward math [0, 1] + OpenAI/TRL JSONL export.
4. Strict hygiene: ``<= 450`` / ``<= 460`` line caps, SPDX headers, & ``NO_NUMPY_OK`` subprocess proof.
"""

import ast
import http.server
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parents[3]
_ADDONS_CORE = _REPO_ROOT / "scripts" / "addons_core"
if str(_ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(_ADDONS_CORE))

from angelo_agent import (
    apvm_lite,
    headless_fast_path,
    mars_chronos_live,
    mars_mycelium_stage,
    mars_speculative_draft,
    tool_specs,
)

SCN_HANDLE = "scn:0123456789abcdef0123456789abcdef:1"
SCN_BASE = {"write_set": [{"handle": SCN_HANDLE, "revision": "rev_1"}]}
ADDON_DIR = _ADDONS_CORE / "angelo_agent"


def _validate_program(prog):
    clean, host_post = headless_fast_path.extract_host_post_actions(prog)
    if "programs" in clean:
        mode = clean.get("mode", "APPLY")
        for ch in clean["programs"]:
            tool_specs.validate_call("angelo_scene_program", {"mode": mode, "operations": ch["operations"]})
    else:
        tool_specs.validate_call("angelo_scene_program", clean)
    return clean, host_post


class TestWave2HygieneAndNoNumpy(unittest.TestCase):
    """Verify strict line caps, SPDX headers, clean imports, and true NO_NUMPY_OK / NO_BPY_OK runtime."""

    def test_line_limits_spdx_and_no_top_level_bpy_or_star_imports(self):
        caps = (
            ("mars_chronos_live.py", 450),
            ("mars_mycelium_stage.py", 450),
            ("mars_speculative_draft.py", 460),
        )
        for fname, cap in caps:
            src = (ADDON_DIR / fname).read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLessEqual(len(lines), cap, f"{fname} has {len(lines)} lines (> {cap})")
            self.assertIn("SPDX-FileCopyrightText:", lines[0])
            self.assertIn("SPDX-License-Identifier:", lines[1])
            tree = ast.parse(src, filename=fname)
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for al in node.names:
                        self.assertNotIn(al.name.split(".")[0], ("bpy", "_bpy", "numpy"))
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], ("bpy", "_bpy", "numpy"))
                    for al in node.names:
                        self.assertNotEqual(al.name, "*")

    def test_no_numpy_and_no_bpy_subprocess_execution(self):
        code = f"""
import sys
sys.path.insert(0, {str(_ADDONS_CORE)!r})
sys.modules['numpy'] = None
sys.modules['bpy'] = None
sys.modules['_bpy'] = None
from angelo_agent import mars_chronos_live, mars_mycelium_stage, mars_speculative_draft

with mars_chronos_live.ChronosLiveExecutor(max_workers=2) as ex:
    ex.feed_json_delta('{{"mode":"APPLY","script":"gear(\\'G1\\', teeth=10)\\narch(\\'A1\\')\\n"}}')
    c_res = ex.finalize()
assert c_res['ok'] and len(c_res['program']['operations']) == 2

stage = mars_mycelium_stage.MyceliumDetachedStageRunner()
m_res = stage.run([{{'name': 'z1', 'script': 'box("B", (1,1,1), at=(0,0,0.5))', 'ground_z': 0.0}}])
assert m_res['ok'] and m_res['backend'] == 'HOST_PLAN'

bp = {{'zones': [{{'zone': 'arch', 'spec': 'courtyard archway', 'bounds': {{'min': [-4,-4,0], 'max': [4,4,4]}}}}]}}
s_res = mars_speculative_draft.SpeculativeDraftOrchestrator().expand_blueprint(bp)
assert s_res['accepted_count'] == 1
rlvr = mars_speculative_draft.score_rlvr_trajectory(bp, s_res)
assert rlvr['reward'] == 1.0
print('ALL_NO_NUMPY_OK')
"""
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK subprocess failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("ALL_NO_NUMPY_OK", proc.stdout)


class TestMars01ChronosLiveTapAndSpeculativeExec(unittest.TestCase):
    """MARS-01 CHRONOS Live JSON tap, speculative overlap execution, parity, and mid-stream early abort."""

    def test_json_tool_arg_script_tap_arbitrary_chunk_boundaries_and_escapes(self):
        expected_script = (
            'label = "Arch \\"North\\" \\\\ path\\t\\u0041\\u0042"\n'
            '# Rocket emoji via surrogate pair: \U0001F680\n'
            'box("Gate/1", (1.2, 0.8, 2.4), at=(0, 0, 1.2))\n'
        )
        raw_payload = (
            '{"mode": "APPLY", "count": 42, "nested": {"script": "DECOY_IGNORED", "arr": [{"script": "NO"}]}, '
            '"escaped_other": "fake \\"script\\": \\"nope\\"", '
            '"script": "label = \\"Arch \\\\\\"North\\\\\\" \\\\\\\\ path\\\\t\\\\u0041\\\\u0042\\"\\n'
            '# Rocket emoji via surrogate pair: \\uD83D\\uDE80\\n'
            'box(\\"Gate\\/1\\", (1.2, 0.8, 2.4), at=(0, 0, 1.2))\\n", '
            '"tail": true}'
        )
        self.assertEqual(json.loads(raw_payload)["script"], expected_script)

        def _fixed(s, k):
            return [s[i:i + k] for i in range(0, len(s), k)]

        def _rand(s, seed):
            rng, i, out = random.Random(seed), 0, []
            while i < len(s):
                step = rng.randint(1, 9)
                out.append(s[i:i + step])
                i += step
            return out

        plans = [
            ("1-byte", _fixed(raw_payload, 1)),
            ("2-byte", _fixed(raw_payload, 2)),
            ("3-byte", _fixed(raw_payload, 3)),
            ("7-byte", _fixed(raw_payload, 7)),
            ("rand-1", _rand(raw_payload, 11)),
            ("rand-2", _rand(raw_payload, 29)),
        ]
        for label, chunks in plans:
            with self.subTest(chunks=label):
                seen = []
                tap = mars_chronos_live.JsonToolArgScriptTap(on_delta=seen.append)
                deltas = [tap.feed(ch) for ch in chunks]
                self.assertEqual("".join(deltas), expected_script)
                self.assertEqual("".join(seen), expected_script)
                self.assertEqual(tap.script, expected_script)
                self.assertTrue(tap.started)
                self.assertTrue(tap.completed)
                self.assertEqual(tap.chars_consumed, len(raw_payload))
                self.assertEqual(tap.script_chars, len(expected_script))

    def test_live_speculative_overlap_speedup_and_bit_identical_parity(self):
        script = "\n".join([
            'steel = mat("LiveSteel", color="#9AA4B0", rough=0.28, metal=0.90)',
            'stone = mat("LiveStone", color="#CFC6B5", rough=0.78, metal=0.0)',
            'g1 = gear("DriveGear", teeth=24, module=0.04, thickness=0.05, bore_r=0.06, at=(-3.0, 0.0, 0.4), mat=steel)',
            'g2 = gear("PinionGear", teeth=16, module=0.04, thickness=0.05, bore_r=0.05, at=(-1.2, 0.0, 0.4), mat=steel)',
            's1 = solid("BlendA", smooth_union(sdf_box((1.0, 1.0, 0.8)), sdf_sphere(0.55, at=(0.35, 0.0, 0.2)), k=0.14), resolution=22, at=(1.5, 0.0, 0.5), mat=steel)',
            's2 = solid("BlendB", smooth_diff(sdf_box((1.0, 1.0, 1.0)), sdf_cyl(0.32, 1.4), k=0.08), resolution=22, at=(3.5, 0.0, 0.5), mat=stone)',
            'u1 = lathe("UrnA", [(0.14, 0.0), (0.34, 0.45), (0.18, 0.95)], segs=24, at=(0.0, -2.5, 0.0), mat=stone)',
            'a1 = arch("NorthArch", width=2.4, height=3.0, depth=0.5, thickness=0.3, segs=16, at=(0.0, 3.0, 0.0), mat=stone)',
            'gr = grove("English Oak", count=3, bounds=((-8.0, -8.0, 0.0), (-4.0, -4.0, 0.0)), max_prototypes=2, detail="PROXY", seed=7)',
            'vn = vine(((-0.6, 2.7, 0.0), (0.6, 3.3, 2.5)), strands=3, wraps=1.5, leaf_count=8, name="ArchIvy")',
            'vc = vault_use("fluted_column", name="EastCol", flutes=8, at=(5.5, 0.0, 0.0))',
            'cam = camera("MainCam", at=(8.0, -8.0, 4.5), look_at=(0.0, 0.0, 1.0), lens=42.0)',
            'deliver(glb="chronos_live.glb", renders=[shot("live.png", camera=cam, res=(320, 240), samples=16)])',
        ]) + "\n"
        payload = json.dumps({"mode": "APPLY", "script": script})
        # Split into realistic streaming token chunks (~24 chars each) with simulated LLM inter-token latency.
        chunks = [payload[i:i + 24] for i in range(0, len(payload), 24)]

        ref_prog = apvm_lite.compile_script_to_program(script, base_args=SCN_BASE)
        completed_before_eof = 0
        submitted_mid_stream = 0
        with mars_chronos_live.ChronosLiveExecutor(max_workers=4, base_args=SCN_BASE) as ex:
            for idx, ch in enumerate(chunks):
                step = ex.feed_json_delta(ch)
                self.assertFalse(step["abort"], f"Unexpected abort: {step}")
                if idx == len(chunks) - 2:
                    submitted_mid_stream = step["submitted"]
                    completed_before_eof = step["completed_speculative"]
                time.sleep(0.004)  # Simulated LLM token cadence (~4ms/token)
            res = ex.finalize()

        self.assertTrue(res["ok"])
        self.assertFalse(res["aborted"])
        self.assertGreaterEqual(res["speculative_count"], 8)
        self.assertGreaterEqual(submitted_mid_stream, 7)
        self.assertGreaterEqual(completed_before_eof, 1)
        self.assertGreater(res["serial_ms"], 0.0)
        self.assertGreater(res["overlapped_ms"], 0.0)
        self.assertGreater(res["overlap_ratio"], 0.30, f"Expected substantial token-arrival overlap, got {res}")
        # BIT-IDENTICAL equality with single-shot apvm_lite.compile_script_to_program!
        self.assertEqual(res["program"], ref_prog)
        _validate_program(res["program"])

    def test_mid_stream_early_abort_cancels_stream_and_saves_over_95_pct_tokens(self):
        huge_tail = "".join(f'box("Tail_{i}", (0.5, 0.5, 0.5), at=({i}, 0, 0.25))\n' for i in range(140))
        cases = (
            ("import_os", 'box("OK", (1, 1, 1), at=(0, 0, 0.5))\nimport os\n', "import"),
            ("while_true", 'box("OK", (1, 1, 1), at=(0, 0, 0.5))\nwhile True:\n    pass\n', "while"),
            ("syntax_error", 'box("OK", (1, 1, 1), at=(0, 0, 0.5))\nbox("Bad", (1, 2])\n', "bracket"),
            ("private_attr", 'box("OK", (1, 1, 1), at=(0, 0, 0.5))\nx = box.__class__\n', "private"),
            ("control_char", 'box("OK", (1, 1, 1), at=(0, 0, 0.5))\nbox("Nul")\x07\n', "control"),
        )
        for name, head, fix_kw in cases:
            with self.subTest(poison=name):
                payload = json.dumps({"mode": "APPLY", "script": head + huge_tail})
                self.assertGreater(len(payload), 4000)
                cancelled = []
                aborted_res = None
                with mars_chronos_live.ChronosLiveExecutor(max_workers=2, cancel_fn=lambda: cancelled.append(1)) as ex:
                    for i in range(0, len(payload), 12):
                        r = ex.feed_json_delta(payload[i:i + 12])
                        if r["abort"]:
                            aborted_res = r
                            break
                    fin = ex.finalize()

                self.assertIsNotNone(aborted_res, f"{name} failed to abort mid-stream")
                self.assertEqual(len(cancelled), 1, f"{name} did not invoke cancel_fn() exactly once")
                self.assertEqual(aborted_res["line"], 2)
                self.assertTrue(aborted_res["error"])
                self.assertIn(fix_kw, aborted_res["surgical_fix"].lower())
                saved_pct = 100.0 * (1.0 - aborted_res["chars_consumed"] / len(payload))
                self.assertGreater(saved_pct, 95.0, f"{name} only saved {saved_pct:.1f}% chars")
                self.assertFalse(fin["ok"])
                self.assertTrue(fin["aborted"])

    def test_duplicate_names_and_chronos_off_parity(self):
        script = (
            'gear("Cog", teeth=12, module=0.05, at=(0, 0, 0.3))\n'
            'gear("Cog", teeth=12, module=0.05, at=(2, 0, 0.3))\n'
            'solid("Part", sdf_box((1, 1, 1)), resolution=14, at=(0, 2, 0.5))\n'
            'solid("Part", sdf_sphere(0.5), resolution=14, at=(2, 2, 0.5))\n'
        )
        payload = json.dumps({"mode": "APPLY", "script": script})
        ref = apvm_lite.compile_script_to_program(script)
        for flag in ("1", "0"):
            with mars_chronos_live.ChronosLiveExecutor(max_workers=4, environ={"ANGELO_MARS_CHRONOS": flag}) as ex:
                for i in range(0, len(payload), 19):
                    ex.feed_json_delta(payload[i:i + 19])
                out = ex.finalize()
            self.assertTrue(out["ok"])
            self.assertEqual(out["program"], ref, f"Parity mismatch for ANGELO_MARS_CHRONOS={flag}")


class TestMars02MyceliumDetachedStageRunner(unittest.TestCase):
    """MARS-02 MYCELIUM detached-Main stage runner (HOST_PLAN, mocked native lifecycle, & live Angelo)."""

    def _sample_zones(self):
        palette = {
            "Limestone": {"color": (0.82, 0.78, 0.70), "rough": 0.74, "metal": 0.0},
            "Brass": {"color": (0.86, 0.66, 0.22), "rough": 0.24, "metal": 0.92},
        }
        zones = [
            {"name": "west_wing", "bounds": [[-6, -2, 0], [-1, 2, 4]], "ground_z": 0.0,
             "script": 'box("Pillar", (1.0, 1.0, 2.0), at=(-3.0, 0.0, 1.0), mat="Limestone")'},
            {"name": "east_wing", "bounds": [[1, -2, 0], [6, 2, 4]], "ground_z": 0.0,
             "script": 'box("Pillar", (1.0, 1.0, 2.0), at=(3.0, 0.0, 1.0), mat="Limestone")'},
            {"name": "courtyard", "bounds": [[-0.8, -2, 0], [0.8, 2, 4]], "ground_z": 0.0,
             "script": 'cyl("Pedestal", r=0.5, h=1.0, at=(0.0, 0.0, 0.5), mat="Brass")'},
        ]
        return zones, palette

    def test_host_plan_mode_compiles_verifies_contract_and_reports_dedup_and_digest(self):
        zones, palette = self._sample_zones()
        runner = mars_mycelium_stage.MyceliumDetachedStageRunner(max_workers=3, verify_oracle=True)
        res = runner.run(zones, palette=palette, base_args=SCN_BASE, bounds_mode="STRICT", dry_run=True)

        self.assertTrue(res["ok"])
        self.assertEqual(res["backend"], "HOST_PLAN")
        self.assertTrue(res["spatial_contract"]["ok"])
        self.assertEqual(len(res["zone_stages"]), 3)
        self.assertEqual([z["collection_name"] for z in res["zone_stages"]],
                         ["Zone_west_wing", "Zone_east_wing", "Zone_courtyard"])
        self.assertEqual(res["undo_steps"], 0)
        self.assertGreaterEqual(res["dedup"]["materials_deduped"], 1)
        self.assertIsInstance(res["spatial_digest"], dict)
        self.assertEqual(res["spatial_digest"]["overlap_count"], 0)
        _validate_program(res["program"])

    def test_mocked_native_detached_stage_relink_single_undo_and_failure_rollback(self):
        """Exercise the exact C++ detach/attach/relink/discard lifecycle cleanly in host Python."""
        uid_seq = [100]

        def _next_uid():
            uid_seq[0] += 1
            return uid_seq[0]

        class _Store(list):
            def get(self, name):
                return next((x for x in self if x.name == name), None)
            def __contains__(self, item):
                return any(x.name == item for x in self) if isinstance(item, str) else super().__contains__(item)
            def new(self, name):
                raise NotImplementedError
            def remove(self, item):
                if item in self:
                    super().remove(item)

        class _ObjList(list):
            def __contains__(self, item):
                return any(x.name == item for x in self) if isinstance(item, str) else super().__contains__(item)
            def link(self, obj):
                if obj not in self:
                    self.append(obj)
            def unlink(self, obj):
                if obj in self:
                    self.remove(obj)

        class _FakeID:
            is_embedded_data = False
            use_fake_user = False
            def __init__(self, id_type, name):
                self.id_type, self.name, self.session_uid = id_type, name, _next_uid()
                self._props = {}
            def __setitem__(self, k, v): self._props[k] = v
            def __getitem__(self, k): return self._props[k]

        class _FakeMat(_FakeID):
            def __init__(self, name, color=(0.8, 0.8, 0.8, 1.0)):
                super().__init__("MATERIAL", name)
                self.use_nodes, self.node_tree = False, None
                self.diffuse_color, self.roughness, self.metallic = color, 0.7, 0.0

        class _FakeArr(list):
            def foreach_get(self, attr, dst):
                vals = [0.0] * len(dst) if attr == "co" else [0] * len(dst)
                dst[:] = vals

        class _FakeMesh(_FakeID):
            def __init__(self, name, mats):
                super().__init__("MESH", name)
                self.vertices = _FakeArr([0, 1, 2])
                self.polygons = _FakeArr([0])
                self.loops = _FakeArr([0, 1, 2])
                self.materials = list(mats)

        class _FakeObj(_FakeID):
            def __init__(self, name, mesh):
                super().__init__("OBJECT", name)
                self.type, self.data = "MESH", mesh
                self.material_slots = []

        class _FakeColl(_FakeID):
            def __init__(self, name):
                super().__init__("COLLECTION", name)
                self.objects, self.children = _ObjList(), _ObjList()

        class _FakeScene(_FakeID):
            def __init__(self, name):
                super().__init__("SCENE", name)
                self.collection = _FakeColl(f"{name}_Master")
                self.view_layers = [types.SimpleNamespace(update=lambda: None)]
                self.world = None

        def _make_fake_env(*, fail_on_zone=None):
            scenes, colls, objs, meshes, mats = _Store(), _Store(), _Store(), _Store(), _Store()
            anchor = _FakeScene("Scene")
            scenes.append(anchor)

            def _new_scene(nm):
                s = _FakeScene(nm); scenes.append(s); return s
            def _new_coll(nm):
                c = _FakeColl(nm); colls.append(c); return c
            scenes.new, colls.new = _new_scene, _new_coll

            calls = {"detach": 0, "attach": 0, "discard": 0, "relink": [], "undo_push": 0}
            capsules = {}

            class _StageMod:
                @staticmethod
                def detach(sc, owned, anc):
                    assert sc["_angelo_program_stage"]
                    assert anc is anchor
                    calls["detach"] += 1
                    cap = ("CAP", calls["detach"])
                    capsules[cap] = list(owned)
                    for b in owned:
                        for st in (scenes, colls, objs, meshes, mats):
                            st.remove(b)
                    return cap
                @staticmethod
                def attach(cap):
                    calls["attach"] += 1
                    for b in capsules.pop(cap, ()):
                        {"SCENE": scenes, "COLLECTION": colls, "OBJECT": objs, "MESH": meshes, "MATERIAL": mats}[b.id_type].append(b)
                @staticmethod
                def discard(cap):
                    calls["discard"] += 1
                    capsules.pop(cap, None)
                @staticmethod
                def relink(holders, pairs):
                    calls["relink"].append(len(pairs))
                    pmap = {int(old.session_uid): new for old, new in pairs}
                    for h in holders:
                        if h.id_type == "OBJECT" and int(h.data.session_uid) in pmap:
                            h.data = pmap[int(h.data.session_uid)]
                        elif h.id_type == "MESH":
                            h.materials = [pmap.get(int(m.session_uid), m) for m in h.materials]
                    return [], []

            class _FakeCtx:
                def __init__(self, sc, col, owned_ids=None, view_layer=None, operations=None):
                    self.scene, self.collection = sc, col
                    self.owned_ids, self.created_ids = set(owned_ids or ()), []
                    self.aliases = {}

            def _fake_apply(ctx, op):
                if fail_on_zone and fail_on_zone in ctx.scene.name:
                    raise RuntimeError("Simulated zone kernel crash")
                if op["kind"] == "create_primitive":
                    p = op["parameters"]
                    me = _FakeMesh(p["name"] + " Mesh", [])
                    ob = _FakeObj(p["name"], me)
                    meshes.append(me); objs.append(ob); ctx.collection.objects.link(ob)
                    ctx.created_ids.extend([me, ob]); ctx.owned_ids.update([me, ob])
                    ctx.aliases["$" + p["alias"]] = ob
                elif op["kind"] == "material_principled":
                    p = op["parameters"]
                    c = tuple(p.get("inputs", {}).get("Base Color", (0.8, 0.8, 0.8, 1.0)))
                    nm = p["name"] if mats.get(p["name"]) is None else f"{p['name']}.001"
                    m = _FakeMat(nm, c); mats.append(m); ctx.created_ids.append(m); ctx.owned_ids.add(m)
                    ob = ctx.aliases.get(op["target"])
                    if ob is not None:
                        ob.data.materials.append(m)

            class _DummyCtxMgr:
                def __enter__(self): return None
                def __exit__(self, *_a): return False

            fake_bpy = types.SimpleNamespace(
                app=types.SimpleNamespace(background=True),
                context=types.SimpleNamespace(scene=anchor, temp_override=lambda **_kw: _DummyCtxMgr()),
                data=types.SimpleNamespace(scenes=scenes, collections=colls, objects=objs, meshes=meshes, materials=mats),
                ops=types.SimpleNamespace(ed=types.SimpleNamespace(undo_push=lambda **_kw: (calls.__setitem__("undo_push", calls["undo_push"] + 1) or {"FINISHED"}))),
            )
            fake_undo = types.SimpleNamespace(keep_background_document=lambda: True)
            return fake_bpy, _StageMod, fake_undo, _FakeCtx, _fake_apply, calls, anchor, scenes, objs, mats, meshes

        zones, palette = self._sample_zones()
        # 1) Full success path: 3 zones detached -> attached -> relinked -> 1 Undo push -> oracle digest!
        fbpy, fstage, fundo, fctx, fapply, calls, anchor, scenes, objs, mats, meshes = _make_fake_env()
        fake_ac = types.SimpleNamespace(StagedActionContext=fctx)
        fake_ak = types.SimpleNamespace(apply_operation=fapply)
        fake_oracle = types.SimpleNamespace(post_commit_spatial_digest=lambda _s, environ=None: {"floating_count": 0, "overlap_count": 0, "camera_ok": None, "hints": []})
        with mock.patch.object(mars_mycelium_stage, "_try_native_stage", return_value=(fbpy, fstage, fundo)), \
             mock.patch.dict(sys.modules, {
                 "angelo_agent.action_context": fake_ac,
                 "angelo_agent.action_kernels": fake_ak,
                 "angelo_agent.mars_silicon_oracle": fake_oracle,
             }):
            res = mars_mycelium_stage.MyceliumDetachedStageRunner().run(zones, palette=palette)

        self.assertEqual(res["backend"], "NATIVE_DETACHED_STAGE")
        self.assertEqual(calls["detach"], 3)
        self.assertEqual(calls["attach"], 3)
        self.assertEqual(calls["discard"], 0)
        self.assertEqual(calls["undo_push"], 1)
        self.assertEqual(res["undo_steps"], 1)
        self.assertEqual(res["dedup"]["materials_deduped"], 1)  # 2 Limestones -> 1 canonical!
        self.assertEqual(res["dedup"]["meshes_deduped"], 1)     # 2 identical Pillars -> 1 canonical!
        self.assertEqual(len(scenes), 1)                        # Zero temp stage scenes remaining!
        self.assertEqual(len(anchor.collection.children), 3)    # 3 zone collections created!
        self.assertEqual(res["spatial_digest"]["floating_count"], 0)

        # 2) Failure in zone 2 discards zone 1 capsule atomically with ZERO scene pollution!
        fbpy2, fstage2, fundo2, fctx2, fapply2, calls2, anchor2, scenes2, objs2, _m2, _me2 = _make_fake_env(fail_on_zone="east_wing")
        with mock.patch.object(mars_mycelium_stage, "_try_native_stage", return_value=(fbpy2, fstage2, fundo2)), \
             mock.patch.dict(sys.modules, {
                 "angelo_agent.action_context": types.SimpleNamespace(StagedActionContext=fctx2),
                 "angelo_agent.action_kernels": types.SimpleNamespace(apply_operation=fapply2),
             }):
            with self.assertRaisesRegex(RuntimeError, "Simulated zone kernel crash"):
                mars_mycelium_stage.MyceliumDetachedStageRunner().run(zones, palette=palette)

        self.assertEqual(calls2["detach"], 1)
        self.assertEqual(calls2["discard"], 1)
        self.assertEqual(calls2["attach"], 0)
        self.assertEqual(calls2["undo_push"], 0)
        self.assertEqual(len(objs2), 0)
        self.assertEqual(len(scenes2), 1)
        self.assertEqual(len(anchor2.collection.children), 0)

    def test_live_angelo_binary_detached_main_staging_and_single_undo(self):
        angelo_bin = Path("/Users/juminoz/CascadeProjects/3d-modeler/build-v400-cad-subd-stability.noindex/bin/Angelo.app/Contents/MacOS/Angelo")
        if not angelo_bin.is_file():
            self.skipTest("Built Angelo binary not present on this host")
        script = f"""
import json, sys
for k in [k for k in sys.modules if k == 'angelo_agent' or k.startswith('angelo_agent.')]:
    del sys.modules[k]
sys.path.insert(0, {str(_ADDONS_CORE)!r})
import bpy
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
from angelo_agent import mars_mycelium_stage
palette = {{'Limestone': {{'color': (0.82, 0.78, 0.70), 'rough': 0.74, 'metal': 0.0}}}}
zones = [
    {{'name': 'west', 'bounds': [[-6, -2, 0], [-1, 2, 4]], 'ground_z': 0.0,
      'script': 'box("Pillar", (1.0, 1.0, 2.0), at=(-3.0, 0.0, 1.0), mat="Limestone")'}},
    {{'name': 'east', 'bounds': [[1, -2, 0], [6, 2, 4]], 'ground_z': 0.0,
      'script': 'box("Pillar", (1.0, 1.0, 2.0), at=(3.0, 0.0, 1.0), mat="Limestone")'}},
    {{'name': 'center', 'bounds': [[-0.9, -2, 0], [0.9, 2, 4]], 'ground_z': 0.0,
      'script': 'gear("Cog", teeth=12, module=0.05, thickness=0.08, bore_r=0.06, at=(0.0, 0.0, 0.04), mat="Limestone")'}},
]
res = mars_mycelium_stage.MyceliumDetachedStageRunner().run(zones, palette=palette)
before_undo = sorted(o.name for o in bpy.data.objects)
bpy.ops.ed.undo()
after_undo = sorted(o.name for o in bpy.data.objects)
print('WAVE2_NATIVE_JSON:' + json.dumps({{
    'backend': res['backend'], 'undo_steps': res['undo_steps'], 'dedup': res['dedup'],
    'digest': res['spatial_digest'], 'scenes': [s.name for s in bpy.data.scenes],
    'before_undo': before_undo, 'after_undo': after_undo,
}}))
"""
        proc = subprocess.run([str(angelo_bin), "-b", "--factory-startup", "--python-expr", script],
                              capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, f"Angelo binary failed:\n{proc.stderr}")
        line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("WAVE2_NATIVE_JSON:")), None)
        self.assertIsNotNone(line, f"Missing marker in Angelo output:\n{proc.stdout}")
        data = json.loads(line.split("WAVE2_NATIVE_JSON:", 1)[1])
        self.assertEqual(data["backend"], "NATIVE_DETACHED_STAGE")
        self.assertEqual(data["undo_steps"], 1)
        self.assertEqual(data["dedup"]["materials_deduped"], 2)
        self.assertEqual(data["dedup"]["meshes_deduped"], 1)
        self.assertGreaterEqual(data["dedup"]["relink_pairs"], 3)
        self.assertEqual(data["digest"]["floating_count"], 0)
        self.assertEqual(data["digest"]["overlap_count"], 0)
        self.assertEqual(data["scenes"], ["Scene"])
        self.assertEqual(len(data["before_undo"]), 3)
        self.assertEqual(data["after_undo"], [])


class TestMars12LocalDiscoveryParametricAndRlvr(unittest.TestCase):
    """MARS-12 SPECULATIVE-3D hardware auto-discovery, 5-archetype expander, & RLVR trajectory scorer."""

    def test_discover_local_draft_backend_non_blocking_offline_and_cross_platform_matrix(self):
        # Default offline (probe_local=False, no URL): zero socket delay (<10ms)!
        t0 = time.perf_counter()
        off = mars_speculative_draft.discover_local_draft_backend(environ={}, timeout_s=0.15)
        self.assertLess((time.perf_counter() - t0) * 1000.0, 20.0)
        self.assertFalse(off["available"])
        self.assertIsNone(off["provider"])
        self.assertIsNone(off["endpoint"])

        # Cross-platform probe order & hardware accelerator labels (mocked probe fn):
        probed_apple, probed_linux, probed_win = [], [], []
        def _mk_probe(log_list, match_url, model_id):
            def _fn(name, url, paths, timeout_s):
                log_list.append((name, url, paths))
                if url == match_url:
                    return {"name": name, "url": url, "available": True, "models": [model_id], "latency_ms": 1.2, "error": None}
                return {"name": name, "url": url, "available": False, "models": [], "latency_ms": 0.5, "error": "ConnectionRefusedError"}
            return _fn

        with mock.patch.object(mars_speculative_draft, "_probe_one_endpoint", side_effect=_mk_probe(probed_apple, "http://127.0.0.1:8080", "mlx-qwen-coder")):
            ap = mars_speculative_draft.discover_local_draft_backend(environ={"ANGELO_MARS_LOCAL_PROBE": "1"}, platform_name="Darwin", arch_name="arm64")
        self.assertTrue(ap["available"])
        self.assertEqual(ap["provider"], "mlx_lm")
        self.assertEqual(ap["hardware_accel"], "APPLE_SILICON_MLX")
        self.assertEqual(ap["model"], "mlx-qwen-coder")
        self.assertEqual({p[0] for p in probed_apple}, {"mlx_lm", "ollama", "llama_cpp"})

        with mock.patch.object(mars_speculative_draft, "_probe_one_endpoint", side_effect=_mk_probe(probed_linux, "http://127.0.0.1:8000", "vllm-qwen3")):
            lx = mars_speculative_draft.discover_local_draft_backend(environ={}, probe_local=True, platform_name="Linux", arch_name="x86_64")
        self.assertTrue(lx["available"])
        self.assertEqual(lx["provider"], "vllm")
        self.assertEqual(lx["hardware_accel"], "CUDA_ROCM_VULKAN")
        self.assertEqual(lx["platform"], "linux")

        with mock.patch.object(mars_speculative_draft, "_probe_one_endpoint", side_effect=_mk_probe(probed_win, "http://127.0.0.1:11434", "qwen2.5-coder:7b")):
            wn = mars_speculative_draft.discover_local_draft_backend(environ={}, probe_local=True, platform_name="win32", arch_name="AMD64")
        self.assertTrue(wn["available"])
        self.assertEqual(wn["provider"], "ollama")
        self.assertEqual(wn["hardware_accel"], "CUDA_ROCM_VULKAN")
        self.assertEqual(wn["platform"], "windows")

    def test_discover_local_draft_backend_live_explicit_url_and_ollama_tags(self):
        class _OllamaHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a): pass
            def do_GET(self):
                if self.path == "/api/tags":
                    body = json.dumps({"models": [{"name": "qwen2.5-coder:7b-q4"}]}).encode("utf-8")
                    self.send_response(200); self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                else:
                    self.send_response(404); self.end_headers()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
        try:
            env = {"ANGELO_DRAFT_LLM_URL": f"http://127.0.0.1:{port}"}
            info = mars_speculative_draft.discover_local_draft_backend(environ=env, timeout_s=0.15)
            self.assertTrue(info["available"])
            self.assertEqual(info["provider"], "configured")
            self.assertEqual(info["endpoint"], f"http://127.0.0.1:{port}")
            self.assertEqual(info["model"], "qwen2.5-coder:7b-q4")
        finally:
            srv.shutdown(); srv.server_close(); th.join(timeout=5)

    def test_builtin_parametric_expander_all_5_studio_archetypes_zero_cost_oracle_gated(self):
        blueprint = {
            "zones": [
                {"zone": "courtyard_arch", "spec": "classical architecture courtyard archway", "bounds": {"min": [-4, -4, 0], "max": [4, 4, 4]}},
                {"zone": "clockwork_core", "spec": "mechanical brass astrolabe gear train", "bounds": {"min": [-2, -2, 0], "max": [2, 2, 3]}},
                {"zone": "botanical_grove", "spec": "forest grove with climbing foliage", "bounds": {"min": [-5, -5, 0], "max": [5, 5, 5]}},
                {"zone": "hero_zone", "spec": "anime hero character centerpiece", "bounds": {"min": [-1.5, -1.5, 0], "max": [1.5, 1.5, 2.5]}},
                {"zone": "lookdev_rig", "spec": "golden hour camera lighting lookdev", "bounds": {"min": [-4, -4, 0], "max": [4, 4, 4]}},
            ]
        }
        # Verify raw parametric expansion itself is sub-millisecond per zone!
        t0 = time.perf_counter()
        raw_scripts = {z["zone"]: mars_speculative_draft._builtin_parametric_expand(z) for z in blueprint["zones"]}
        gen_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(gen_ms, 5.0, f"Pure parametric expansion took {gen_ms:.2f}ms (expected <5ms for 5 zones)")

        # Verify exact Mars v4.0.0 verbs per studio archetype!
        for tok in ("plane(", "radial_tile(", "arch(", "stair(", "solid(", "smooth_union("):
            self.assertIn(tok, raw_scripts["courtyard_arch"])
        for tok in ("gear(", "lathe(", "torus(", "solid("):
            self.assertIn(tok, raw_scripts["clockwork_core"])
        for tok in ("grove(", "obstacles=", "max_prototypes=2", "vine("):
            self.assertIn(tok, raw_scripts["botanical_grove"])
        for tok in ("anime_hero(", "anime_eyes(", "anime_hair(", "anime_garment("):
            self.assertIn(tok, raw_scripts["hero_zone"])
        for tok in ("auto_camera(", "sky(", "strength=0.22", "cycles("):
            self.assertIn(tok, raw_scripts["lookdev_rig"])

        # Run full Oracle-Gated SpeculativeDraftOrchestrator with NO external LLM!
        orch = mars_speculative_draft.SpeculativeDraftOrchestrator(max_workers=4, environ={})
        res = orch.expand_blueprint(blueprint, base_args=SCN_BASE)
        self.assertTrue(res["enabled"])
        self.assertEqual(res["backend"]["provider"], "builtin_parametric")
        self.assertEqual(res["backend"]["cost_usd"], 0.0)
        self.assertEqual(res["accepted_count"], 5)
        self.assertEqual(res["first_pass_accepted_count"], 5)
        self.assertEqual(res["escalated_count"], 0)
        self.assertEqual(res["accepted_pct"], 100.0)

        # Merged script compiles & validates cleanly end-to-end!
        prog = apvm_lite.compile_script_to_program(res["merged_script"], base_args=SCN_BASE)
        _validate_program(prog)

    def test_rlvr_trajectory_scorer_rewards_and_trl_jsonl_export(self):
        bp = {"zones": [
            {"zone": "arch", "spec": "courtyard", "bounds": {"min": [-4, -4, 0], "max": [4, 4, 4]}},
            {"zone": "clockwork", "spec": "astrolabe gear", "bounds": {"min": [-2, -2, 0], "max": [2, 2, 3]}},
        ]}
        res_ok = mars_speculative_draft.SpeculativeDraftOrchestrator(environ={}).expand_blueprint(bp, base_args=SCN_BASE)

        with tempfile.TemporaryDirectory() as tmp:
            jsonl_path = Path(tmp) / "rlvr_trajectories.jsonl"
            s_perfect = mars_speculative_draft.score_rlvr_trajectory(
                bp, res_ok,
                spatial_digest={"floating_count": 0, "overlap_count": 0, "camera_ok": True, "hints": []},
                output_jsonl=jsonl_path,
            )
            self.assertEqual(s_perfect["reward"], 1.0)
            self.assertTrue(s_perfect["passed"])
            self.assertEqual(s_perfect["components"], {
                "compile_ok": 0.3, "zero_escalation": 0.25, "bounds_clean": 0.2, "oracle_grounded_clear": 0.25,
            })

            # Degraded oracle digest (floating + overlap) loses exactly 0.25!
            s_float = mars_speculative_draft.score_rlvr_trajectory(
                bp, res_ok,
                spatial_digest={"floating_count": 1, "overlap_count": 2, "camera_ok": False, "hints": ["ground:A"]},
                output_jsonl=jsonl_path,
            )
            self.assertEqual(s_float["reward"], 0.75)
            self.assertFalse(s_float["passed"])
            self.assertEqual(s_float["components"]["oracle_grounded_clear"], 0.0)

            # Partial escalation (1 of 2 accepted) loses zero_escalation & halves compile_ok/bounds_clean!
            partial = {
                "total_zones": 2, "accepted_count": 1, "escalated_count": 1,
                "merged_script": 'box("Half", (1, 1, 1), at=(0, 0, 0.5))',
                "backend": {"provider": "mlx_lm"},
                "results": [
                    {"zone": "arch", "accepted": True, "escalate_to_frontier": False, "errors": []},
                    {"zone": "clockwork", "accepted": False, "escalate_to_frontier": True, "errors": ["Bounds violation"]},
                ],
            }
            s_part = mars_speculative_draft.score_rlvr_trajectory(
                bp, partial, spatial_digest={"floating_count": 0, "overlap_count": 1},
            )
            self.assertEqual(s_part["components"], {
                "compile_ok": 0.15, "zero_escalation": 0.0, "bounds_clean": 0.1, "oracle_grounded_clear": 0.125,
            })
            self.assertEqual(s_part["reward"], 0.375)

            # Verify OpenAI / TRL JSONL format!
            lines = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(lines), 2)
            for rec in lines:
                self.assertEqual([m["role"] for m in rec["messages"]], ["system", "user", "assistant"])
                self.assertIn("reward", rec)
                self.assertIn("rewards", rec)
                self.assertIn("metadata", rec)
            self.assertEqual(lines[0]["reward"], 1.0)
            self.assertEqual(lines[1]["reward"], 0.75)

    def test_14_hydra_invalid_metric_fails_fast_zero_renders(self):
        """Invalid HYDRA metric must reject before snapshotting/rendering in both worker and dispatch."""
        from angelo_agent import coding_agent_dispatch, mars_hydra_tree, mars_hydra_worker

        class _BoomScene:
            camera = object()

        class _FakeWindow:
            scene = _BoomScene()

        called = {"snap": 0, "render": 0}
        orig_snap = mars_hydra_worker.capture_ram_snapshot
        orig_render = mars_hydra_worker._render_still_png
        mars_hydra_worker.capture_ram_snapshot = lambda *_a, **_kw: called.__setitem__("snap", called["snap"] + 1)
        mars_hydra_worker._render_still_png = lambda *_a, **_kw: called.__setitem__("render", called["render"] + 1)
        try:
            t0 = time.perf_counter()
            with self.assertRaises(mars_hydra_tree.HydraError):
                mars_hydra_worker.run_worker_hydra_batch(
                    _FakeWindow(),
                    {
                        "metric": "DRAMATIC",
                        "variants": [
                            {"label": "A", "operations": [{"kind": "world_sky", "parameters": {"sun_elevation": 0.2}}]},
                            {"label": "B", "operations": [{"kind": "world_sky", "parameters": {"sun_elevation": 0.4}}]},
                        ],
                    },
                    environ={"ANGELO_MARS_HYDRA": "1"},
                )
            dt_ms = (time.perf_counter() - t0) * 1000.0
        finally:
            mars_hydra_worker.capture_ram_snapshot = orig_snap
            mars_hydra_worker._render_still_png = orig_render

        self.assertEqual(called["snap"], 0)
        self.assertEqual(called["render"], 0)
        self.assertLess(dt_ms, 50.0)

        class _FakeSession:
            environ = {"ANGELO_MARS_HYDRA": "1"}
            client = None
            state_directory = None

        code, msg, payload, _ = coding_agent_dispatch._run_hydra_dispatch(
            _FakeSession(),
            "angelo_scene_program",
            {"variants": [{"script": "sky(elevation_deg=10)"}, {"script": "sky(elevation_deg=20)"}], "post": {"tournament": {"metric": "DRAMATIC"}}},
        )
        self.assertEqual(code, "invalid")
        self.assertEqual(payload.get("error_code"), "HYDRA_ERROR")
        self.assertIn("DRAMATIC", msg)


if __name__ == "__main__":
    unittest.main()
