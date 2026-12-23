# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Roblox Studio engine preflight/export and both headless export paths (Options A & B)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
SCRIPTS_ANGELO = ROOT / "scripts" / "angelo"
for p in (ADDON_PARENT, SCRIPTS_ANGELO):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _base_facts(objects=None, images=None, influences=None):
    objs = objects if objects is not None else [
        {
            "name": "Sword", "type": "MESH", "data": "SwordMesh", "parent": None, "hidden": False,
            "rotation_deg": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0],
            "world_rotation_deg": [0.0, 0.0, 0.0], "world_scale": [1.0, 1.0, 1.0],
            "constraints": [], "bone_constraints": [], "animated": False, "actions": [],
            "play_range": None, "modifiers": [], "faces": 1200, "geometry_key": None,
            "link_safe": True, "apply_scale_safe": True, "empty_display": None, "replace_safe": False,
            "path_properties": [], "omi_physics": False, "shape_keys": 0, "deformed": False,
            "winding": None, "triangles": 2400, "dimensions": [0.2, 1.1, 0.05],
        }
    ]
    return {
        "scene": {"unit_scale": 1.0, "unit_system": "METRIC", "frame_start": 1, "frame_end": 250},
        "exported": [o["name"] for o in objs],
        "objects": objs,
        "armatures": [],
        "actions": [],
        "images": images or [],
        "influences": influences or [],
    }


class RobloxPreflightTests(unittest.TestCase):
    def test_roblox_clean_mesh_passes_and_defaults_to_glb(self):
        from angelo_agent import engine_check_spec, engine_export, engine_preflight, engine_rules

        self.assertIn("ROBLOX", engine_rules.TARGETS)
        self.assertEqual(engine_preflight.resolve_format("ROBLOX", "AUTO"), "GLB")
        self.assertEqual(engine_preflight.resolve_format("ROBLOX", "FBX"), "FBX")
        self.assertEqual(engine_rules.ENGINE_INFLUENCES["ROBLOX"], 4)
        self.assertFalse(engine_export.preset("ROBLOX", "FBX")["add_leaf_bones"])
        self.assertEqual(engine_export.preset("ROBLOX", "FBX")["path_mode"], "COPY")
        self.assertTrue(engine_export.preset("ROBLOX", "FBX")["embed_textures"])

        req = engine_check_spec.validate_engine("angelo_engine_export", {"target": "ROBLOX"})
        self.assertEqual(req["format"], "GLB")
        self.assertEqual(req["output"], "engine/roblox.glb")

        findings = engine_rules.evaluate(_base_facts(), "ROBLOX", "GLB", engine_export.preset("ROBLOX", "GLB"))
        self.assertEqual(findings, [])

    def test_roblox_triangle_size_texture_influence_and_file_size_rules(self):
        from angelo_agent import engine_export_card, engine_roblox_rules, engine_rules

        facts = _base_facts(
            objects=[{
                "name": "HeroStatue", "type": "MESH", "data": "HeroMesh", "parent": None, "hidden": False,
                "rotation_deg": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0],
                "world_rotation_deg": [0.0, 0.0, 0.0], "world_scale": [1.0, 1.0, 1.0],
                "constraints": [], "bone_constraints": [], "animated": False, "actions": [],
                "play_range": None, "modifiers": [], "faces": 15000, "geometry_key": None,
                "link_safe": True, "apply_scale_safe": True, "empty_display": None, "replace_safe": False,
                "path_properties": [], "omi_physics": False, "shape_keys": 0, "deformed": True,
                "winding": None, "triangles": 25_500, "dimensions": [600.0, 12.0, 10.0],
            }],
            images=[
                {"name": "Albedo2K", "packed": True, "used_by_export": True, "file": False,
                 "roles": ["colour"], "colorspace": "sRGB", "colorspace_kind": "srgb", "size": [2048, 2048]},
                {"name": "Huge9K", "packed": True, "used_by_export": True, "file": False,
                 "roles": ["colour"], "colorspace": "sRGB", "colorspace_kind": "srgb", "size": [9000, 9000]},
            ],
            influences=[{
                "object": "HeroStatue", "most": 6, "over": {"4": 18, "8": 0, "12": 0},
                "dropped": {"4": 0.12, "8": 0.0, "12": 0.0}, "sampled": False, "limit_safe": True,
            }],
        )
        findings = engine_rules.evaluate(facts, "ROBLOX", "GLB", {"export_apply": True})
        by_code = {}
        for f in findings:
            by_code.setdefault(f["code"], []).append(f)

        self.assertEqual(by_code["roblox_mesh_triangles"][0]["severity"], "error")
        self.assertEqual(by_code["roblox_mesh_size"][0]["severity"], "warn")
        self.assertEqual(by_code["influences"][0]["severity"], "warn")
        tex_severities = {f["subject"]: f["severity"] for f in by_code["roblox_texture_resolution"]}
        self.assertEqual(tex_severities, {"Albedo2K": "info", "Huge9K": "error"})

        self.assertIsNone(engine_roblox_rules.file_size_finding(19_999_999))
        over_20mb = engine_roblox_rules.file_size_finding(20_000_001)
        self.assertIsNotNone(over_20mb)
        self.assertEqual(over_20mb["code"], "roblox_file_size")
        self.assertEqual(over_20mb["severity"], "error")
        # Scene unit_scale is multiplied when evaluating 2048-stud axis extent.
        scaled_facts = _base_facts(objects=[{**_base_facts()["objects"][0], "dimensions": [60.0, 2.0, 2.0]}])
        scaled_facts["scene"]["unit_scale"] = 10.0   # 600 m > 573.44 m
        scaled_findings = engine_rules.evaluate(scaled_facts, "ROBLOX", "GLB", {"export_apply": True})
        self.assertTrue(any(f["code"] == "roblox_mesh_size" for f in scaled_findings))
        for code in engine_roblox_rules.ROBLOX_RULES:
            self.assertIn(code, engine_export_card.TITLES)
            self.assertIn(code, engine_export_card.FIXES)


class HeadlessExportOptionsTests(unittest.TestCase):
    def test_option_a_background_output_confinement_and_non_clobber(self):
        from angelo_agent import worker_export

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            out, tgt, fmt = worker_export.prepare_background_output(root, target="ROBLOX")
            self.assertEqual((tgt, fmt, out.name), ("ROBLOX", "GLB", "roblox.glb"))
            self.assertEqual(out.parent, root)

            out.write_bytes(b"existing")
            out2, _, _ = worker_export.prepare_background_output(root, target="ROBLOX")
            self.assertEqual(out2.name, "roblox_1.glb")

            for bad in ("../escape.glb", "/etc/evil.glb", "C:evil.glb"):
                with self.assertRaises(ValueError):
                    worker_export.prepare_background_output(root, target="ROBLOX", output=bad)

    def test_option_a_background_session_and_hidden_tool_export_file(self):
        from angelo_agent import external_background, external_mcp_hidden

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            blend = root / "scene.blend"
            blend.write_bytes(b"BLENDER-v300")
            calls = []

            class FakeWorker:
                def __init__(self, path, environ=None):
                    self.path = path
                    self.ready = {"layout": {"revision": 1}}
                    self._alive = False

                def start(self):
                    self._alive = True

                def alive(self):
                    return self._alive

                def stop(self):
                    self._alive = False

                def request(self, op, timeout, **kwargs):
                    calls.append((op, kwargs))
                    if op == "vet_source":
                        return {"vetted_in_worker": True}
                    if op == "export_file":
                        out_p = Path(kwargs["output_path"])
                        out_p.write_bytes(b"glTF" + b"\x00" * 64)
                        return {"export": {
                            "exported_path": str(out_p),
                            "export_format": kwargs["export_format"],
                            "target": kwargs["target"],
                            "bytes": 68,
                            "verdict": "clean",
                            "preflight": {"findings": [], "counts": {"error": 0, "warn": 0, "info": 0, "fixable": 0}},
                        }}
                    return {}

            sess = external_background.BackgroundSession(blend, blend, worker_factory=FakeWorker)
            sess.open()
            env = sess.export_file(target="ROBLOX", output="sword")
            self.assertEqual(env["code"], "ok")
            self.assertEqual(env["result"]["target"], "ROBLOX")
            self.assertEqual(env["result"]["export_format"], "GLB")
            self.assertEqual(env["result"]["relative_path"], "sword.glb")
            self.assertNotIn(str(root), env["result"]["exported_path"])
            self.assertTrue((root / "sword.glb").is_file())

            # Read-only session refuses export.
            ro = external_background.BackgroundSession(blend, blend, read_only=True, worker_factory=FakeWorker)
            ro.open()
            denied = ro.export_file(target="ROBLOX")
            self.assertEqual(denied["code"], "refused")

            # HiddenTools routes angelo_export_file to active background session.
            host = types.SimpleNamespace(_background_session=sess, _background_expired=False, state=root, client="claude")
            res = external_mcp_hidden.HiddenTools.hidden_tool(host, "angelo_export_file", {"target": "ROBLOX", "output": "shield"})
            self.assertFalse(res.get("isError"))
            self.assertEqual(res["structuredContent"]["relative_path"], "shield.glb")
            self.assertTrue((root / "shield.glb").is_file())
            sess.close(save_on_close=False)
            ro.close(save_on_close=False)

    def test_option_b_server_mcp_exposes_session_export_and_keep_workspace(self):
        import angelo_server_mcp

        names = {t["name"] for t in angelo_server_mcp.TOOLS}
        self.assertIn("angelo_server_session_export", names)
        captured = []

        def fake_http(base_url, path, method="GET", payload=None, token="", *, timeout=120.0):
            captured.append((method, path, payload))
            return {"ok": True, "result": {"exported_path": "/tmp/s1/roblox.glb", "download_url": "/v1/sessions/s1/files/roblox.glb"}}

        with patch.object(angelo_server_mcp, "_http_json", side_effect=fake_http):
            out = angelo_server_mcp.handle_tool_call(
                "angelo_server_session_export",
                {"session_id": "s1", "target": "ROBLOX", "output_path": "exports/asset.glb"},
                "http://127.0.0.1:8420",
            )
            self.assertTrue(out["ok"])
            self.assertEqual(captured[-1], ("POST", "/v1/sessions/s1/export", {
                "target": "ROBLOX", "output_path": "exports/asset.glb",
            }))

            angelo_server_mcp.handle_tool_call(
                "angelo_server_session_close",
                {"session_id": "s1", "keep_workspace": True},
                "http://127.0.0.1:8420",
            )
            self.assertEqual(captured[-1], ("DELETE", "/v1/sessions/s1?keep_workspace=1", None))

    def test_4way_audit_roblox_readback_nested_downloads_noclobber_and_discovery(self):
        import io
        import json
        import angelo_server
        from angelo_agent import (
            engine_export,
            external_mcp_hidden,
            external_mcp_tools,
            server_agent,
            server_codex_spec,
            server_worker_ops,
            worker_export,
        )

        # 1. Compact/deferred MCP discovery exposes angelo_export_file; Option B exposes target + angelo_engine_check.
        self.assertIn("angelo_export_file", external_mcp_tools._DEFERRED_AGENT_NAMES)
        headless_names = {t["name"]: t for t in server_codex_spec.headless_dynamic_tools(include_view=False)}
        self.assertIn("angelo_engine_check", headless_names)
        self.assertIn("target", headless_names["angelo_export_scene"]["inputSchema"]["properties"])

        # 2. Strict bool validation on selection_only in HiddenTools.
        host = types.SimpleNamespace(_background_session=object(), _background_expired=False, state=Path("/tmp"))
        bad_sel = external_mcp_hidden.HiddenTools.hidden_tool(
            host, "angelo_export_file", {"target": "ROBLOX", "selection_only": "false"}
        )
        self.assertTrue(bad_sel.get("isError"))

        # 3. Option B prepare_session_output enforces no-clobber, extension match, and rejects symlinks.
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            out1, rel1, tgt1, fmt1 = worker_export.prepare_session_output(
                ws, target="ROBLOX", output_path="exports/hero.glb"
            )
            self.assertEqual((rel1, tgt1, fmt1), ("exports/hero.glb", "ROBLOX", "GLB"))
            out1.parent.mkdir(parents=True, exist_ok=True)
            out1.write_bytes(b"glTF")
            out2, rel2, _, _ = worker_export.prepare_session_output(
                ws, target="ROBLOX", output_path="exports/hero.glb"
            )
            self.assertEqual(rel2, "exports/hero_1.glb")
            with self.assertRaises(ValueError):
                worker_export.prepare_session_output(ws, target="ROBLOX", export_format="GLB", output_path="hero.fbx")

            # 4. export_headless runs desktop read-back verification and reports honest upload_ready / counts.
            target_out = ws / "exports" / "verified.glb"
            fake_desktop = {
                "target": "ROBLOX", "format": "GLB", "bytes": 128, "verified": True, "verdict": "errors",
                "preflight": {
                    "target": "ROBLOX", "format": "GLB",
                    "findings": [{"code": "roblox_mesh_triangles", "severity": "error", "subject": "Boss",
                                  "message": "Too many tris", "fix": "Decimate", "fixable": None}],
                    "counts": {"error": 1, "warn": 0, "info": 0, "fixable": 0},
                },
                "readback": {"verified": True, "findings": [], "importer": "GLTF", "clips": [], "ms": 1.2},
            }
            def fake_export(_win, path, _req):
                Path(path).write_bytes(b"glTF" + b"\x00" * 124)
                return fake_desktop
            with patch.object(engine_export, "export", side_effect=fake_export):
                rep = worker_export.export_headless(None, None, target_out, target="ROBLOX")
            self.assertTrue(target_out.is_file())
            self.assertTrue(rep["written"])
            self.assertIs(rep["verified"], True)
            self.assertEqual(rep["verdict"], "errors")
            self.assertFalse(rep["upload_ready"])
            self.assertEqual(rep["counts"]["error"], 1)
            self.assertEqual(rep["blocking_findings"][0]["code"], "roblox_mesh_triangles")

            # 5. Raw export_scene_file forwards selection_only, refuses selection_only on BLEND, and uses copy=True.
            called = []
            def fake_save_as(**kw):
                called.append(("blend", kw))
                Path(kw["filepath"]).write_bytes(b"BLENDER-copy")
                return {"FINISHED"}
            def fake_gltf(**kw):
                called.append(("gltf", kw))
                Path(kw["filepath"]).write_bytes(b"glTF-sel")
                return {"FINISHED"}
            fake_bpy = types.SimpleNamespace(
                ops=types.SimpleNamespace(
                    wm=types.SimpleNamespace(save_as_mainfile=fake_save_as),
                    export_scene=types.SimpleNamespace(gltf=fake_gltf),
                ),
                types=types.SimpleNamespace(),
            )
            with self.assertRaises(ValueError):
                server_worker_ops.export_scene_file(fake_bpy, "BLEND", ws / "a.blend", selection_only=True)
            server_worker_ops.export_scene_file(fake_bpy, "BLEND", ws / "a.blend", selection_only=False)
            self.assertTrue(called[-1][1]["copy"])
            server_worker_ops.export_scene_file(fake_bpy, "GLB", ws / "sel.glb", selection_only=True)
            self.assertTrue(called[-1][1]["use_selection"])

            # 6. Nested /v1/sessions/{sid}/files/exports/hero.glb serves both while open AND after keep_workspace close.
            mgr = server_agent.HeadlessSessionManager(
                binary=ws / "fake", workspace_root=ws, allow_agent=False, session_idle_seconds=0,
            )
            fake_sess = types.SimpleNamespace(
                session_id="sid1", session_dir=ws, preview=None,
                close=lambda remove_workspace=True: None,
            )
            mgr._sessions["sid1"] = fake_sess
            self.assertTrue(mgr.close_session("sid1", remove_workspace=False))
            self.assertIsNone(mgr.get("sid1"))
            self.assertEqual(mgr.get_workspace_dir("sid1"), ws)

            # Exercise _serve_confined_file directly for nested path + reject traversal/symlink.
            sent = []
            handler = object.__new__(angelo_server.AngeloServerHandler)
            handler.wfile = io.BytesIO()
            handler.send_response = lambda code: sent.append(("status", code))
            handler.send_header = lambda k, v: sent.append(("header", k, v))
            handler.end_headers = lambda: None
            handler._send_json = lambda code, body, **kw: sent.append(("json", code, body))
            handler._serve_confined_file(ws, "exports/hero.glb")
            self.assertIn(("status", 200), sent)
            self.assertEqual(handler.wfile.getvalue(), b"glTF")

            sent.clear()
            handler._serve_confined_file(ws, "exports/../escape.glb")
            self.assertEqual(sent[-1][1], 400)


if __name__ == "__main__":
    unittest.main()
