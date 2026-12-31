# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""v3.3.2 regression tests: synchronous --background RENDERED looks & RENDER_STILL, Base64 magic-byte projection
safety, post.preview honesty + LIT shading, export modifier/shape-key preservation + bounded structural GLB readback
+ cross-platform overwrite confinement, deferred post-commit render honesty, compact MCP & derived error schemas
(cross-platform: macOS, Windows, Linux; NO_NUMPY_OK).
"""

import suite_isolation  # noqa: F401

import base64
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_schemas,
    external_background,
    external_direct_format,
    external_mcp_tools,
    external_requests,
    measure_tool_spec,
    plan_schema,
    post_review,
    post_review_hooks,
    query_tool_spec,
    server_worker_ops,
    tool_specs,
    view_spec,
    worker_direct_client,
    worker_export,
    worker_process,
    worker_render,
)


def _make_minimal_glb(doc):
    """Build a valid GLB 2.0 binary payload from a JSON dict."""
    j = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(j) % 4:
        j += b" "
    total = 12 + 8 + len(j)
    return struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(j), 0x4E4F534A) + j


def _make_png_b64_with_slash_tmp():
    """Create a genuine Base64-encoded PNG whose ASCII encoding contains '/tmp' (forces M6 collision on Linux)."""
    # Bytes b"\xfe\xda\x69" encode to "/tpp"; b"\xfe\xda\x65" -> "/tpl"; b"\xfe\xd9\xa9" -> "/tmp"!!
    # Check: base64.b64encode(b"\xfe\xd9\xa9") == b"/tmp" -> 0xfe=111111 10, 0xd9=1101 1001, 0xa9=10 101001 -> 63,45,38,41 = '/', 't', 'm', 'p'!
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 11 + b"\xfe\xd9\xa9" * 4 + b"\x00" * 8
    b64 = base64.b64encode(raw).decode("ascii")
    assert "/tmp" in b64, f"Expected /tmp token in {b64}"
    return b64


class Base64ProjectionAndErrorSchemaTests(unittest.TestCase):
    def test_project_preserves_genuine_binary_base64_and_still_redacts_attacker_spoofs(self):
        real_png_b64 = _make_png_b64_with_slash_tmp()
        data_uri = "data:image/png;base64," + real_png_b64
        spoofed_text_b64 = base64.b64encode(b"/Users/alice/.angelo/secret_token_plaintext").decode("ascii")
        roots = (("/tmp", "<temp>"), ("/Users/alice", "<home>"))
        raw = {
            "note": "Saved to /tmp/scene.blend for /Users/alice/work",
            "path": "/tmp/private_obs.png",
            "images": [{"mimeType": "image/png", "data": real_png_b64, "label": "SCENE_CAMERA"}],
            "raw_list": [real_png_b64],
            "wrapped_bin": {"b": real_png_b64},
            "data_uri": data_uri,
            # Attacker-controlled dicts spoofing mimeType/png_b64 MUST STILL BE REDACTED!
            "spoofed_mime": {"mimeType": "image/png", "data": "/Users/alice/.angelo/secret_token"},
            "spoofed_field": {"png_b64": "/tmp/leaked_path"},
            "plaintext_b64": spoofed_text_b64,
        }
        projected = external_requests.project(raw, roots)
        self.assertEqual(projected["images"][0]["data"], real_png_b64)
        self.assertEqual(projected["raw_list"][0], real_png_b64)
        self.assertEqual(projected["wrapped_bin"]["b"], real_png_b64)
        self.assertEqual(projected["data_uri"], data_uri)
        self.assertEqual(projected["path"], "<withheld>")
        self.assertIn("<temp>/scene.blend", projected["note"])
        self.assertIn("<home>/work", projected["note"])
        self.assertNotIn("/Users/alice", projected["spoofed_mime"]["data"])
        self.assertIn("<home>", projected["spoofed_mime"]["data"])
        self.assertNotIn("/tmp", projected["spoofed_field"]["png_b64"])
        self.assertIn("<temp>", projected["spoofed_field"]["png_b64"])

    def test_compact_mcp_instructions_accurate_and_error_schema_round_trips(self):
        compact = external_mcp_tools.app_tools("compact")
        tools_bytes = len(json.dumps(compact["tools"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        instr_bytes = len(compact["instructions"].encode("utf-8"))
        self.assertEqual(len(compact["tools"]), 23)
        self.assertLessEqual(tools_bytes, 20 * 1024)
        self.assertLessEqual(instr_bytes, 3072, f"Compact instructions bloated: {instr_bytes} B")
        self.assertLessEqual(tools_bytes + instr_bytes, 24 * 1024)

        # Every angelo_* tool name AND every quoted query/measure/view kind in COMPACT_INSTRUCTIONS must exist (N3, L6).
        mentioned = set(re.findall(r"\bangelo_[a-z0-9_]+\b", compact["instructions"]))
        self.assertTrue(mentioned)
        self.assertEqual(mentioned - (external_mcp_tools.ALL_NAMES | {external_mcp_tools.CALL_TOOL_NAME}), set())
        m_q = re.search(r"angelo_query \(([^)]+)\)", compact["instructions"])
        m_m = re.search(r"angelo_measure \(([^)]+)\)", compact["instructions"])
        m_v = re.search(r"angelo_view \(([^)]+)\)", compact["instructions"])
        self.assertTrue(m_q and m_m and m_v)
        self.assertEqual(set(m_q.group(1).split("/")) - set(query_tool_spec.QUERY_KINDS), set())
        self.assertEqual(set(m_m.group(1).split("/")) - set(measure_tool_spec.MEASURE_KINDS), set())
        self.assertEqual(set(m_v.group(1).split("/")) - set(view_spec.SHADINGS), set())

        # N4: angelo_export_file supports overwrite=true and must carry destructiveHint=True.
        export_tool = next(t for t in compact["tools"] if t["name"] == "angelo_export_file")
        self.assertIs(export_tool["annotations"]["destructiveHint"], True)

        # H3: derived exact_schema_for("angelo_scene_program") must match real contract and NEVER invent fields!
        generic = external_direct_format.exact_schema_for("angelo_scene_program")
        self.assertIsInstance(generic, dict)
        self.assertIn("$defs", generic)
        self.assertEqual(sorted(generic.get("required") or ()), ["mode", "operations"])
        self.assertIs(generic.get("additionalProperties"), False)
        op_def = generic["$defs"]["operation"]
        self.assertIs(op_def.get("additionalProperties"), False)
        real_op_keys = {k for s in action_schemas.OPERATION_SCHEMAS.values() for k in (s.get("properties") or {})}
        self.assertLessEqual(set(op_def["properties"]), real_op_keys)
        self.assertNotIn("targets", op_def["properties"])
        self.assertNotIn("alias", op_def["properties"])
        props = generic["properties"]
        self.assertIn("expected_checks", props)
        self.assertNotIn("checks", props)
        for key in ("mode", "operations", "read_set", "write_set", "post_views", "post", "rollback"):
            self.assertIn(key, props)
        self.assertLessEqual(len(json.dumps(generic, separators=(",", ":")).encode("utf-8")), 2048)

        # N2: Background RENDERED view host timeout must exceed LookRunner's 120 s budget.
        self.assertGreaterEqual(
            worker_direct_client._read_timeout_for("angelo_view", {"shading": "RENDERED", "views": ["SCENE_CAMERA"]}),
            150.0,
        )
        self.assertEqual(
            worker_direct_client._read_timeout_for("angelo_view", {"shading": "SOLID", "views": ["ISO"]}),
            worker_direct_client.READ_SECONDS,
        )

        # Round-trip validation using the advertised top-level keys!
        sample = {
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "parameters": {"primitive": "CUBE", "name": "TestCube"}}],
            "expected_checks": [],
        }
        validated = tool_specs.validate_call("angelo_scene_program", sample)
        self.assertEqual(validated["mode"], "APPLY")

        targeted = external_direct_format.exact_schema_for(
            "angelo_scene_program",
            arguments={"operations": [{"kind": "modifier_add", "parameters": {"bad": 1}}]},
            error_message="modifier_add invalid",
        )
        self.assertIn("modifier_add", targeted["$defs"])
        self.assertLessEqual(
            len(json.dumps(targeted, separators=(",", ":")).encode("utf-8")),
            external_direct_format.MAX_ERROR_SCHEMA_BYTES,
        )


class PostPreviewDeferredAndBackgroundRenderTests(unittest.TestCase):
    def test_post_preview_lit_enum_and_honest_errors(self):
        schema = plan_schema._lookup_tool_schema("angelo_scene_program", {"properties": {"post": {}}})
        shadings = schema["properties"]["post"]["properties"]["preview"]["properties"]["shading"]["enum"]
        self.assertIn("LIT", shadings)
        self.assertIn("RENDERED", shadings)

        with tempfile.TemporaryDirectory() as td:
            cancelled = []

            class _FakePending:
                def cancel(self):
                    cancelled.append(True)

            res_pending = post_review.run_post(
                {"preview": {"out": "out.png", "shading": "RENDERED", "views": ["SCENE_CAMERA"]}},
                workspace_root=td,
                call_view=lambda _req: _FakePending(),
            )
            self.assertFalse(res_pending["ok"])
            self.assertEqual(res_pending["failed_step"], "preview")
            self.assertIn("async view pending", res_pending["error"])
            self.assertEqual(cancelled, [True])
            self.assertFalse((Path(td) / "out.png").exists())

            res_no_win = post_review.run_post(
                {"preview": {"out": "out_nowin.png", "shading": "SOLID", "views": ["ISO"]}},
                workspace_root=td,
            )
            self.assertFalse(res_no_win["ok"])
            self.assertEqual(res_no_win["failed_step"], "preview")
            self.assertIn("no view capture backend", res_no_win["error"])

            res_empty = post_review.run_post(
                {"preview": {"out": "out2.png", "shading": "SOLID", "views": ["ISO"]}},
                workspace_root=td,
                call_view=lambda _req: {"views": []},
            )
            self.assertFalse(res_empty["ok"])
            self.assertEqual(res_empty["failed_step"], "preview")
            self.assertFalse((Path(td) / "out2.png").exists())

    def test_deferred_post_renders_never_silently_drop(self):
        call = types.SimpleNamespace(
            name="angelo_scene_program",
            arguments={"mode": "APPLY", "operations": [{"kind": "scene_verify_snapshot", "parameters": {}}]},
            _deferred_post_renders=[("v300_verify_sheet", 99999, ("/tmp/sheet.png", 512))],
        )
        committed = {"success": True, "status": "committed", "scene_changed": True, "verified": {"object_count": 1}}

        # Off main thread: MUST report incomplete failure and clear attribute.
        box = {}

        def _worker():
            box["res"] = post_review_hooks.maybe_run_committed_post(None, call, committed)

        t = threading.Thread(target=_worker)
        t.start()
        t.join()
        self.assertIsNone(call._deferred_post_renders)
        self.assertTrue(box["res"].get("post_renders_incomplete"))
        self.assertFalse(box["res"]["post_renders"][0]["ok"])
        self.assertIn("main thread", box["res"]["post_renders"][0]["error"])

        # On main thread with no matching window/scene: MUST report incomplete failure, not silently omit.
        call._deferred_post_renders = [("blockout_video_render", 99999, {"output_dir": "/tmp/b"})]
        res_no_scene = post_review_hooks.maybe_run_committed_post(None, call, committed, window=None)
        self.assertIsNone(call._deferred_post_renders)
        self.assertTrue(res_no_scene.get("post_renders_incomplete"))
        self.assertFalse(res_no_scene["post_renders"][0]["ok"])

    def test_worker_render_lexical_confinement_timeout_kill_and_projection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            rel1, fmt1 = worker_render.prepare_background_render_output(root, "lookdev", "PNG")
            self.assertEqual(rel1, "lookdev.png")
            self.assertEqual(fmt1, "PNG")

            rel_scene, fmt_scene = worker_render.prepare_background_render_output(root, "shot.exr", "SCENE")
            self.assertEqual(rel_scene, "shot.exr")
            self.assertEqual(fmt_scene, "SCENE")

            # H1, H5, M3 lexical rejections BEFORE any filesystem syscall.
            bad_cases = [
                ("../escape.png", "PNG"),
                (".hidden.png", "PNG"),
                (".dir/a.png", "PNG"),
                ("scene.blend", "PNG"),
                ("scene.blend3", "SCENE"),
                ("script.py", "PNG"),
                ("hero.fbx", "SCENE"),
                ("src/app.js", "SCENE"),
                ("\\\\attacker\\share\\x.png", "PNG"),
                ("/etc/passwd.png", "PNG"),
                ("C:\\temp\\a.png", "PNG"),
                ("render.png:ads", "PNG"),
                ("CON.png", "PNG"),
                ("CONIN$.png", "PNG"),
                ("CONOUT$.png", "PNG"),
                ("COM¹.png", "PNG"),
                ("dir./shot.png", "PNG"),
                ("dir /shot.png", "PNG"),
                ("sub/NUL.png", "PNG"),
                ("COM1.png", "PNG"),
                ("shot_###.png", "PNG"),
                ("a{blend_name}.png", "PNG"),
            ]
            for bad_out, bad_fmt in bad_cases:
                with self.assertRaises(ValueError, msg=f"Should reject ({bad_out!r}, {bad_fmt!r})"):
                    worker_render.prepare_background_render_output(root, bad_out, bad_fmt)

            if os.name != "nt":
                (root / "real.png").write_bytes(b"x")
                (root / "sym.png").symlink_to(root / "real.png")
                with self.assertRaises(ValueError):
                    worker_render.prepare_background_render_output(root, "sym.png", "PNG")

            blend = root / "work.blend"
            blend.write_bytes(b"BLENDER-v300")
            stopped_count = [0]

            class _FakeWorker:
                def __init__(self, path, environ=None):
                    self.path = path
                    self.ready = {"layout": {"revision": 1}}
                    self._alive = False
                    self.mode = "ok"

                def start(self):
                    self._alive = True

                def alive(self):
                    return self._alive

                def stop(self):
                    self._alive = False
                    stopped_count[0] += 1

                def request(self, op, timeout, **kwargs):
                    if op == "vet_source":
                        return {"vetted_in_worker": True}
                    if op == "render_still":
                        if self.mode == "timeout":
                            raise worker_process.WorkerUnavailable("timed out waiting for worker", timed_out=True)
                        if self.mode == "error":
                            return {"error": {"type": "JobRequestError", "code": "VALIDATION",
                                              "message": f"bad output under {root}"}}
                        p = root / kwargs["relative_output"]
                        p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
                        return {"render": {
                            "ok": True, "status": "done", "kind": "RENDER_STILL",
                            "output_path": str(p), "format": kwargs["format"],
                            "width": 1280, "height": 720, "bytes": p.stat().st_size,
                            "engine": "CYCLES", "samples": kwargs["samples"], "seconds": 0.4,
                            "scene_changed": False,
                        }, "gpu_verdict": [True, ""]}
                    return {}

            sess = external_background.BackgroundSession(blend, blend, worker_factory=_FakeWorker)
            sess.open()
            try:
                ok = sess.call("angelo_job_start", {
                    "kind": "RENDER_STILL", "output": "still.png",
                    "resolution": [1280, 720], "samples": 64, "format": "PNG",
                })
                self.assertEqual(ok["code"], "ok", ok)
                self.assertEqual(ok["result"]["relative_path"], "still.png")
                self.assertEqual(ok["result"]["width"], 1280)
                self.assertEqual(sess.client.gpu_verdict, [True, ""])
                self.assertTrue((root / "still.png").is_file())

                # M5: VALIDATION error preserves error_code and maps to cli_code="invalid".
                sess.client.worker.mode = "error"
                inv = sess.call("angelo_job_start", {"kind": "RENDER_STILL", "output": "bad.png"})
                self.assertEqual(inv["code"], "invalid")
                self.assertEqual(inv["result"]["error_code"], "VALIDATION")

                refused = sess.call("angelo_job_start", {
                    "kind": "RENDER_ANIMATION", "output": "anim", "frame_start": 1, "frame_end": 5,
                })
                self.assertEqual(refused["code"], "refused")

                # H7: Refuses minutes > 30 explicitly rather than silently clamping.
                too_long = sess.call("angelo_job_start", {"kind": "RENDER_STILL", "output": "long.png", "minutes": 60})
                self.assertEqual(too_long["code"], "invalid")

                # H7: Timeout closes session/worker cleanly so late render cannot publish or leave dead open session.
                sess.client.worker.mode = "timeout"
                to_res = sess.call("angelo_job_start", {"kind": "RENDER_STILL", "output": "slow.png"})
                self.assertEqual(to_res["code"], "unavailable")
                self.assertTrue(to_res["result"]["timed_out"])
                self.assertTrue(to_res["result"]["session_closed"])
                self.assertGreaterEqual(stopped_count[0], 1)
                self.assertFalse(sess.client.alive())
            finally:
                sess.close(save_on_close=False)


class ExportShapeKeysConfinementAndReadbackTests(unittest.TestCase):
    def test_export_applies_modifiers_for_static_meshes_and_preserves_shape_keys_for_rigged_meshes(self):
        calls = {}

        def _make_op(name):
            def _op(**kwargs):
                calls[name] = kwargs
                Path(kwargs["filepath"]).write_bytes(b"DATA")
                return {"FINISHED"}
            return _op

        static_obj = types.SimpleNamespace(
            name="Cube", type="MESH",
            data=types.SimpleNamespace(shape_keys=None),
            modifiers=[types.SimpleNamespace(name="Bevel", type="BEVEL")],
        )
        fake_bpy = types.SimpleNamespace(
            context=types.SimpleNamespace(scene=types.SimpleNamespace(objects=[static_obj])),
            ops=types.SimpleNamespace(
                export_scene=types.SimpleNamespace(gltf=_make_op("gltf"), fbx=_make_op("fbx")),
                wm=types.SimpleNamespace(obj_export=_make_op("obj"), stl_export=_make_op("stl"), ply_export=_make_op("ply")),
            ),
            types=types.SimpleNamespace(EXPORT_SCENE_OT_fbx=object),
        )
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            server_worker_ops.export_scene_file(fake_bpy, "GLB", root / "a.glb")
            server_worker_ops.export_scene_file(fake_bpy, "FBX", root / "a.fbx")
            server_worker_ops.export_scene_file(fake_bpy, "OBJ", root / "a.obj")
            server_worker_ops.export_scene_file(fake_bpy, "STL", root / "a.stl")
            server_worker_ops.export_scene_file(fake_bpy, "PLY", root / "a.ply")
            self.assertTrue(calls["gltf"]["export_apply"])
            self.assertTrue(calls["fbx"]["use_mesh_modifiers"])
            self.assertTrue(calls["obj"]["apply_modifiers"])
            self.assertTrue(calls["stl"]["apply_modifiers"])
            self.assertTrue(calls["ply"]["apply_modifiers"])

            # N1/H2: Basis-only shape key (len==1) must NOT disable modifiers!
            basis_only = types.SimpleNamespace(
                name="BasisCube", type="MESH",
                data=types.SimpleNamespace(shape_keys=types.SimpleNamespace(key_blocks=[object()])),
                modifiers=[types.SimpleNamespace(name="Bevel", type="BEVEL")],
            )
            fake_bpy.context.scene.objects = [basis_only]
            server_worker_ops.export_scene_file(fake_bpy, "GLB", root / "basis.glb")
            server_worker_ops.export_scene_file(fake_bpy, "FBX", root / "basis.fbx")
            self.assertTrue(calls["gltf"]["export_apply"])
            self.assertTrue(calls["fbx"]["use_mesh_modifiers"])

            # N1: Mixed scene (rigged character with Armature-only + real shape keys alongside Mirror-modified prop):
            # - FBX keeps use_mesh_modifiers=True (FBX preserves shape keys on Armature-only meshes AND bakes Mirror!)
            # - GLB disables export_apply=False (glTF drops morphs on Armature) AND warns about BOTH character and Mirror prop!
            rig_char = types.SimpleNamespace(
                name="RigChar", type="MESH",
                data=types.SimpleNamespace(shape_keys=types.SimpleNamespace(key_blocks=[object(), object()])),
                modifiers=[types.SimpleNamespace(name="Armature", type="ARMATURE")],
            )
            mirror_prop = types.SimpleNamespace(
                name="MirrorProp", type="MESH",
                data=types.SimpleNamespace(shape_keys=None),
                modifiers=[types.SimpleNamespace(name="Mirror", type="MIRROR")],
            )
            fake_bpy.context.scene.objects = [rig_char, mirror_prop]
            warns_glb, warns_fbx = [], []
            server_worker_ops.export_scene_file(fake_bpy, "GLB", root / "mixed.glb", warnings_out=warns_glb)
            server_worker_ops.export_scene_file(fake_bpy, "FBX", root / "mixed.fbx", warnings_out=warns_fbx)
            self.assertFalse(calls["gltf"]["export_apply"])
            self.assertTrue(calls["fbx"]["use_mesh_modifiers"])
            self.assertEqual(warns_fbx, [])
            self.assertEqual(warns_glb[0]["code"], "MODIFIERS_SKIPPED_TO_PRESERVE_SHAPE_KEYS")
            self.assertIn("MirrorProp", warns_glb[0]["message"])

            # Shape-key mesh with non-Armature modifier -> BOTH glTF and FBX disable modifier apply and warn.
            sk_subsurf = types.SimpleNamespace(
                name="HeroHead", type="MESH",
                data=types.SimpleNamespace(shape_keys=types.SimpleNamespace(key_blocks=[object(), object()])),
                modifiers=[
                    types.SimpleNamespace(name="Armature", type="ARMATURE"),
                    types.SimpleNamespace(name="Subsurf", type="SUBSURF"),
                ],
            )
            fake_bpy.context.scene.objects = [sk_subsurf]
            warns_glb2, warns_fbx2 = [], []
            server_worker_ops.export_scene_file(fake_bpy, "GLB", root / "hero.glb", warnings_out=warns_glb2)
            server_worker_ops.export_scene_file(fake_bpy, "FBX", root / "hero.fbx", warnings_out=warns_fbx2)
            self.assertFalse(calls["gltf"]["export_apply"])
            self.assertFalse(calls["fbx"]["use_mesh_modifiers"])
            self.assertEqual(warns_glb2[0]["code"], "MODIFIERS_SKIPPED_TO_PRESERVE_SHAPE_KEYS")
            self.assertEqual(warns_fbx2[0]["code"], "MODIFIERS_SKIPPED_TO_PRESERVE_SHAPE_KEYS")

    def test_case_variant_unicode_overwrite_protection_and_structural_glb_readback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            # H4: NFC vs NFD and samefile case variants caught by _same_file_or_path.
            work = root / "work.blend"
            work.write_bytes(b"BLENDER-v300")
            self.assertTrue(worker_export._same_file_or_path(root / "caf\u00e9.blend", root / "cafe\u0301.blend"))
            if os.path.exists(root / "WORK.blend"):
                self.assertTrue(worker_export._same_file_or_path(root / "WORK.blend", work))

            # H5: Reject UNC, ADS, and reserved device names in worker_export too.
            for bad in ("\\\\srv\\share\\a.glb", "a.glb:stream", "CON.glb", "sub/NUL.fbx"):
                with self.assertRaises(ValueError, msg=f"Export should reject {bad}"):
                    worker_export.prepare_background_output(root, export_format="GLB", output=bad)

            # M7: Structural readback on mesh GLB, rig-only GLB, empty GLB, and raw FBX.
            good_glb = root / "good.glb"
            good_glb.write_bytes(_make_minimal_glb({
                "asset": {"version": "2.0"},
                "nodes": [{"mesh": 0}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "targets": [{"POSITION": 1}]}]}],
                "materials": [{"name": "Mat"}],
            }))
            v, verdict, ready, rb = worker_export._verify_raw_export(good_glb, "GLB", expected_shape_keys=1)
            self.assertEqual(v, "structural")
            self.assertEqual(verdict, "clean")
            self.assertIs(ready, True)
            self.assertEqual(rb["primitives"], 1)
            self.assertEqual(rb["morph_targets"], 1)

            # Valid rig/node-only GLB -> warnings (not errors!), upload_ready=True.
            rig_glb = root / "rig.glb"
            rig_glb.write_bytes(_make_minimal_glb({
                "asset": {"version": "2.0"}, "nodes": [{"name": "Root"}], "skins": [{"joints": [0]}],
            }))
            vr, verd_r, ready_r, rb_r = worker_export._verify_raw_export(rig_glb, "GLB")
            self.assertEqual(vr, "structural")
            self.assertEqual(verd_r, "warnings")
            self.assertIs(ready_r, True)
            self.assertIn("warning", rb_r)

            # Totally empty GLB -> errors.
            empty_glb = root / "empty.glb"
            empty_glb.write_bytes(_make_minimal_glb({"asset": {"version": "2.0"}, "meshes": []}))
            v2, verdict2, ready2, _ = worker_export._verify_raw_export(empty_glb, "GLB")
            self.assertEqual(v2, "structural")
            self.assertEqual(verdict2, "errors")
            self.assertIs(ready2, False)

            raw_fbx = root / "mesh.fbx"
            raw_fbx.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00")
            v3, verdict3, ready3, rb3 = worker_export._verify_raw_export(raw_fbx, "FBX")
            self.assertEqual(v3, "skipped")
            self.assertEqual(verdict3, "unverified")
            self.assertIs(ready3, False)
            self.assertIsNone(rb3)

            # Atomic overwrite succeeds on existing regular GLB via export_headless.
            with mock.patch.object(server_worker_ops, "export_scene_file", side_effect=lambda _b, _f, st, **_kw: (
                Path(st).write_bytes(_make_minimal_glb({
                    "asset": {"version": "2.0"}, "nodes": [{"mesh": 0}],
                    "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
                })) and str(st)
            )):
                rep = worker_export.export_headless(None, None, good_glb, export_format="GLB", overwrite=True)
            self.assertTrue(rep["written"])
            self.assertEqual(rep["verified"], "structural")
            self.assertIs(rep["upload_ready"], True)

    def test_no_numpy_ok_and_module_line_caps(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.worker_render\n"
            "import angelo_agent.worker_export\n"
            "import angelo_agent.external_requests\n"
            "import angelo_agent.external_direct_format\n"
            "import angelo_agent.external_mcp_tools\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)

        # Enforce hard repository module line caps across all touched v3.3.2 modules.
        caps = {
            "worker_render.py": 500, "worker_export.py": 500, "worker_direct_client.py": 500,
            "worker_host.py": 500, "view_capture.py": 500, "view_render.py": 500,
            "view_render_runner.py": 500, "external_background.py": 500, "external_requests.py": 500,
            "external_direct_format.py": 500, "external_mcp_tools.py": 480, "server_worker_ops.py": 500,
            "program_commit.py": 500, "program_commit_controller.py": 500, "post_review.py": 500,
            "post_review_hooks.py": 500, "blockout_video_ops.py": 500, "agent_verify_ux.py": 500,
            "capabilities_host.py": 500,
        }
        addon_dir = ADDON_PARENT / "angelo_agent"
        for filename, limit in caps.items():
            lines = len((addon_dir / filename).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, limit, f"{filename} is {lines} lines (cap {limit})")


if __name__ == "__main__":
    unittest.main()
