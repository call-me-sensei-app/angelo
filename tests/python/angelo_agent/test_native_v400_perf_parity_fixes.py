# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform unit tests for v4.0.0 performance parity fixes (Areas 1–5 Python surface)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    external_mcp_tools,
    headless_fast_path,
    headless_gpu_probe,
    headless_mcp_contract,
    query_tool_spec,
    system_readiness,
)


class HeadlessFastPathTests(unittest.TestCase):
    def test_standalone_headless_manifest_exact_parity_and_cache(self):
        standalone = headless_mcp_contract.build_headless_manifest_standalone()
        full_ref = {
            "tools": headless_mcp_contract.build_headless_mcp_tools({t["name"]: t for t in external_mcp_tools.ALL_TOOLS}),
            "instructions": headless_mcp_contract.build_headless_instructions(),
        }
        self.assertEqual(standalone, full_ref)
        self.assertEqual(len(standalone["tools"]), 11)
        self.assertIn("export", standalone["instructions"])
        self.assertIn("on_error", standalone["instructions"])
        with tempfile.TemporaryDirectory() as td:
            headless_fast_path._MEM_MANIFEST_CACHE.clear()
            m1 = headless_fast_path.load_or_build_headless_manifest(td)
            cache_file = Path(td) / "mcp" / "headless_manifest_cache.json"
            self.assertTrue(cache_file.is_file())
            headless_fast_path._MEM_MANIFEST_CACHE.clear()
            m2 = headless_fast_path.load_or_build_headless_manifest(td)
            self.assertEqual(m1, m2)
            self.assertEqual(m1, standalone)

    def test_post_export_and_render_extract_and_merge(self):
        args = {
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}],
            "post": {
                "save": True,
                "export": {"output": "part.glb", "format": "GLB", "overwrite": True},
                "render": {"output": "still.png", "resolution": [512, 512], "samples": 16},
            },
        }
        clean, host_post = headless_fast_path.extract_host_post_actions(args)
        self.assertEqual(clean["post"], {"save": True})
        self.assertEqual(len(host_post["export"]), 1)
        self.assertEqual(host_post["export"][0]["output"], "part.glb")
        self.assertEqual(host_post["render"][0]["output"], "still.png")

        with self.assertRaises(ValueError):
            headless_fast_path.extract_host_post_actions(dict(args, rollback=True))
        with self.assertRaises(ValueError):
            headless_fast_path.extract_host_post_actions({
                "mode": "APPLY", "operations": args["operations"],
                "post": {"export": {"bad_key": 1}},
            })

        class FakeSession:
            def export_file(self, **kw):
                return {"code": "ok", "result": {"exported_path": kw["output"], "format": kw["export_format"], "bytes": 1234}}

        merged = headless_fast_path.merge_host_post_actions(
            FakeSession(), {"status": "committed", "post": {"ok": True, "completed": ["save"]}},
            {"export": host_post["export"], "export_was_list": False},
        )
        self.assertTrue(merged["post"]["ok"])
        self.assertEqual(merged["post"]["completed"], ["save", "export"])
        self.assertEqual(merged["post"]["export"]["exported_path"], "part.glb")

    def test_on_error_commit_prefix_and_skip_with_alias_cascade(self):
        class FakeClient:
            def __init__(self):
                self.calls = []

            def call(self, tool, arguments, deliver_out=None, defer_save=False):
                self.calls.append(arguments)
                ops = arguments["operations"]
                for idx, op in enumerate(ops):
                    if op.get("kind") == "bad_op":
                        return "invalid", f"operations[{idx}] (bad_op): invalid parameter", {
                            "tool": tool, "error": f"operations[{idx}] (bad_op): invalid parameter",
                            "operation_index": idx, "scene_changed": False,
                        }
                return "ok", "committed", {
                    "status": "committed", "scene_changed": True,
                    "operation_count": len(ops),
                }

        ops = [
            {"kind": "create_primitive", "parameters": {"alias": "$a"}},
            {"kind": "bad_op", "parameters": {"alias": "$bad"}},
            {"kind": "transform", "target": "$bad", "parameters": {}},
            {"kind": "create_primitive", "parameters": {"alias": "$good"}},
        ]
        # COMMIT_PREFIX commits op 0 and reports op 1 failed.
        c1 = FakeClient()
        code, _msg, res = headless_fast_path.run_program_with_on_error(
            c1, {"mode": "APPLY", "on_error": "COMMIT_PREFIX", "operations": ops},
        )
        self.assertEqual(code, "ok")
        self.assertEqual(res["status"], "partial_commit")
        self.assertEqual(res["committed_operations"], 1)
        self.assertEqual(res["failed_operation"]["index"], 1)

        # SKIP drops op 1 + cascade-dependent op 2 ($bad), committing op 0 and op 3 ($good)!
        c2 = FakeClient()
        code, _msg, res = headless_fast_path.run_program_with_on_error(
            c2, {"mode": "APPLY", "on_error": "SKIP", "operations": ops},
        )
        self.assertEqual(code, "ok")
        self.assertEqual(res["status"], "partial_commit")
        self.assertEqual(res["committed_operations"], 2)
        self.assertEqual([s["index"] for s in res["skipped_operations"]], [1, 2])
        self.assertTrue(res["skipped_operations"][1].get("cascade"))

    def test_concise_system_readiness_under_1kb_and_verbose_opt_in(self):
        checked_default = query_tool_spec.validate_query("angelo_query", {
            "queries": [{"kind": "SYSTEM_READINESS"}],
        })
        self.assertNotIn("verbose", checked_default["queries"][0])
        checked_verbose = query_tool_spec.validate_query("angelo_query", {
            "queries": [{"kind": "SYSTEM_READINESS", "verbose": True}],
        })
        self.assertTrue(checked_verbose["queries"][0]["verbose"])

        concise = system_readiness.snapshot(verbose=False)
        full = system_readiness.snapshot(verbose=True)
        concise_bytes = len(json.dumps(concise, separators=(",", ":")).encode("utf-8"))
        full_bytes = len(json.dumps(full, separators=(",", ":")).encode("utf-8"))
        self.assertTrue(concise["concise"])
        self.assertLess(concise_bytes, 1024)
        self.assertLess(concise_bytes * 3, full_bytes)

    def test_gpu_verdict_persistent_cache_and_shader_env(self):
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "angelo"
            fake_bin.write_bytes(b"ELF-fake")
            env = {"ANGELO_GPU_CACHE_DIR": str(Path(td) / "gpu_cache")}
            self.assertIsNone(headless_gpu_probe.read_cached_gpu_verdict(str(fake_bin), environ=env))
            # Negative verdicts are never cached.
            self.assertFalse(headless_gpu_probe.write_cached_gpu_verdict(str(fake_bin), False, "no gpu", environ=env))
            self.assertIsNone(headless_gpu_probe.read_cached_gpu_verdict(str(fake_bin), environ=env))
            # Positive verdict persists and hits.
            self.assertTrue(headless_gpu_probe.write_cached_gpu_verdict(str(fake_bin), True, "", environ=env))
            self.assertEqual(headless_gpu_probe.read_cached_gpu_verdict(str(fake_bin), environ=env), (True, ""))
            # QA switches bypass cache cleanly.
            qa_env = dict(env, ANGELO_QA_GPU_PROBE_CRASH="1")
            self.assertIsNone(headless_gpu_probe.read_cached_gpu_verdict(str(fake_bin), environ=qa_env))
            # Binary update invalidates cache automatically.
            fake_bin.write_bytes(b"ELF-fake-updated-v2")
            self.assertIsNone(headless_gpu_probe.read_cached_gpu_verdict(str(fake_bin), environ=env))
            # Shader cache env populates cross-platform keys for all 3 OSes.
            for plat, expect_key in (("linux", "MESA_SHADER_CACHE_DIR"), ("win32", "__GL_SHADER_DISK_CACHE_PATH"), ("darwin", "MTL_SHADER_CACHE_DIR")):
                senv = headless_gpu_probe.shader_cache_env(env, platform=plat)
                self.assertIn("BLENDER_USER_CACHE", senv)
                self.assertIn(expect_key, senv)
                self.assertTrue(Path(senv[expect_key]).is_dir())


if __name__ == "__main__":
    unittest.main()
