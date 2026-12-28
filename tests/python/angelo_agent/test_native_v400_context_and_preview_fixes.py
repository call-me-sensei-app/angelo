# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for v4.0.0 P0-P2 context compaction, rigged garment dep revisions, JPEG preview carry & repeat let."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from angelo_agent import (
    external_direct_format,
    headless_worker_helpers,
    repeat_spec,
    scene_dependency_revisions,
    v330_tools_registry,
    worker_direct_client,
    worker_pictures,
)


class TestContextAndPreviewFixes(unittest.TestCase):
    def test_committed_program_receipt_compacts_geometry_details_floats_and_live_receipts(self):
        raw = {
            "status": "committed",
            "success": True,
            "scene_changed": True,
            "live_revisions": {
                "status": "COMMITTED",
                "document_epoch": "ep1",
                "note": "verbose static instruction note repeated every call",
                "objects": [
                    {"handle": "o3", "name": "Oak", "type": "MESH", "role": "WRITTEN", "object_revision": "abc123"}
                ],
            },
            "changes": {"scope": "verbose scope", "added": [], "removed": [], "modified": [{"name": "Oak", "fields": ["object"]}]},
            "delta": {
                "scope": "delta scope sentence",
                "geometry_scope": "geom scope sentence",
                "object_count_before": 5,
                "object_count_after": 5,
                "truncated": False,
                "summary": "0 added; 1 modified",
                "modified": [{"name": "Oak"}],
                "geometry": [{
                    "handle": "o3", "name": "Oak", "type": "MESH",
                    "bounds": [[-1.123456789, 0.0, 0.0], [1.987654321, 2.0, 4.5]],
                    "matrix": [1.0, 0.0, 0.0, 0.0] * 4,
                    "mesh_counts": {"vertices": 300000, "faces": 250000},
                }],
                "details": [{"handle": "o3", "name": "Oak", "changes": {"location": {"before": [0, 0, 0], "after": [1, 2, 3]}}}],
            },
            "operation_results": [{
                "kind": "transform", "target": "o3", "object": "Oak",
                "location": [1.0, 2.9000000953674316, 0.11999999731779099],
            }],
            "live_receipts": {
                "v400_live_ops": [{
                    "kind": "weathering_ops", "version": 1, "ok": True, "status": "committed",
                    "action": "weathering_ops", "changed": [], "checks": [], "warnings": [],
                    "artifacts": [], "scene_changed": True, "undo_steps": 1, "job": None,
                    "elapsed_ms": 38.51,
                    "details": {
                        "preset": "MOSS", "strength": 0.650000023,
                        "targets": [{"object": "Pavers", "extra": "x" * 2000}],
                    },
                }]
            },
        }
        before_b = len(json.dumps(raw, separators=(",", ":")))
        external_direct_format._compact_passed_program_receipt(raw)
        after_b = len(json.dumps(raw, separators=(",", ":")))
        self.assertLess(after_b, before_b * 0.45)
        self.assertNotIn("details", raw["delta"])
        self.assertNotIn("geometry", raw["delta"])
        self.assertEqual(raw["operation_results"][0]["location"], [1.0, 2.9, 0.12])
        self.assertEqual(raw["live_revisions"]["objects"][0]["vertices"], 300000)
        self.assertNotIn("note", raw["live_revisions"])
        lr = raw["live_receipts"]["v400_live_ops"][0]
        self.assertEqual(lr["kind"], "weathering_ops")
        self.assertEqual(lr["details"]["targets"], ["Pavers"])
        self.assertEqual(lr["details"]["strength"], 0.65)

    def test_batch_catalog_queries_compact_by_default_and_full_kinds_brief_above_two(self):
        res = v330_tools_registry.execute_catalog_search({
            "queries": ["anime character", "tree generator", "weathering moss"],
            "scope": "ACTION",
        })
        self.assertTrue(res["batch"])
        for sub in res["results"].values():
            self.assertLessEqual(len(sub["matches"]), 4)
            self.assertTrue(sub.get("compact"))
        full3 = v330_tools_registry.execute_catalog_search({
            "kinds": ["create_primitive", "transform", "material_principled"],
            "compact": False,
        })
        self.assertEqual(len(full3["matches"]), 3)
        self.assertNotIn("minimal_example", full3["matches"][0])
        full1 = v330_tools_registry.execute_catalog_search({"kinds": ["create_primitive"], "compact": False})
        self.assertIn("minimal_example", full1["matches"][0])

    def test_rigged_body_armatures_helper_accepts_clean_rig_and_rejects_physics_or_subsurf(self):
        arm = SimpleNamespace(type="ARMATURE", parent=None, modifiers=[], constraints=[], session_uid=201)
        body = SimpleNamespace(
            type="MESH", parent=arm, constraints=[], rigid_body=None, rigid_body_constraint=None,
            modifiers=[SimpleNamespace(type="MASK"), SimpleNamespace(type="ARMATURE", object=arm)],
            session_uid=202,
        )
        self.assertEqual(scene_dependency_revisions._rigged_body_armatures(body, {201, 202}), [arm])
        # Outside scene must be refused.
        self.assertIsNone(scene_dependency_revisions._rigged_body_armatures(body, {202}))
        # SUBSURF on body must still be refused (preserves nested_dependency_configuration guard).
        body_sub = SimpleNamespace(**{**body.__dict__, "modifiers": body.modifiers + [SimpleNamespace(type="SUBSURF")]})
        self.assertIsNone(scene_dependency_revisions._rigged_body_armatures(body_sub, {201, 202}))
        # Non-armature parent must still be refused.
        mesh_parent = SimpleNamespace(type="MESH", parent=None, modifiers=[], constraints=[], session_uid=203)
        body_mp = SimpleNamespace(**{**body.__dict__, "parent": mesh_parent})
        self.assertIsNone(scene_dependency_revisions._rigged_body_armatures(body_mp, {201, 202, 203}))
        # Rigid body on dependency must still be refused.
        body_rb = SimpleNamespace(**{**body.__dict__, "rigid_body": object()})
        self.assertIsNone(scene_dependency_revisions._rigged_body_armatures(body_rb, {201, 202}))

    def test_worker_pictures_prefer_jpeg_and_extract_worker_images(self):
        fake_jpg = b"\xff\xd8\xff\xe0" + b"J" * 6000
        fake_png = b"\x89PNG\r\n\x1a\n" + b"P" * 40000
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "view.png"
            p.write_bytes(fake_png)
            store = SimpleNamespace(discard_observation=lambda _r: None)
            res = {"views": [{"kind": "image", "id": "v1", "path": str(p), "label": "ISO"}]}
            with mock.patch.object(worker_pictures, "encode_jpeg_bytes", return_value=(fake_jpg, 768, 768)):
                worker_pictures.carry(res, store, prefer_jpeg=True)
            self.assertEqual(res["views"][0]["mime_type"], "image/jpeg")
            self.assertNotIn("png_b64", res["views"][0])
            images = []
            cleaned = worker_direct_client._extract_worker_images(res, images)
            self.assertEqual(len(images), 1)
            self.assertEqual(images[0]["mimeType"], "image/jpeg")
            self.assertEqual(base64.b64decode(images[0]["data"]), fake_jpg)
            self.assertNotIn("image_b64", cleaned["views"][0])
            # Default prefer_jpeg=False preserves PNG for remote_executor compatibility.
            res2 = {"views": [{"kind": "image", "id": "v2", "path": str(p), "label": "ISO"}]}
            worker_pictures.carry(res2, store, prefer_jpeg=False)
            self.assertIn("png_b64", res2["views"][0])
            self.assertEqual(base64.b64decode(res2["views"][0]["png_b64"]), fake_png)

    def test_sanitize_worker_refusal_and_register_jpeg_thumbnail(self):
        msg = "o5's revision cannot be read (nested_dependency_configuration), so no program can bind it; angelo_execute_python can edit it"
        san = headless_worker_helpers.sanitize_worker_refusal(msg)
        self.assertNotIn("angelo_execute_python can edit it", san)
        self.assertIn("unavailable in headless background workers", san)
        import threading
        session = SimpleNamespace(_lock=threading.Lock(), target=Path("/tmp/ws/scene.blend"))
        jpg_b64 = base64.b64encode(b"\xff\xd8\xff\xe0" + b"X" * 64).decode("ascii")
        rep = {"ok": True, "status": "done", "kind": "RENDER_STILL", "relative_path": "out.png",
               "thumbnail_jpeg_b64": jpg_b64, "thumbnail_size": [512, 384]}
        out = headless_worker_helpers.register_background_job(session, rep, attach_thumbnail=True)
        self.assertNotIn("thumbnail_jpeg_b64", out)
        self.assertEqual(out["images"][0]["mimeType"], "image/jpeg")
        self.assertEqual(out["images"][0]["data"], jpg_b64)
        self.assertEqual(out["thumbnail_size"], [512, 384])

    def test_repeat_let_accepts_unprefixed_and_prefixed_expressions(self):
        items = repeat_spec.expand_repeat_transforms({
            "pattern": "LINEAR", "count": 4,
            "let": {"a": "0.5 * i", "b": "=a + 1"},
            "location": ["=a", "=b", 0.0],
        })
        self.assertEqual(len(items), 4)
        self.assertAlmostEqual(items[2]["location"][0], 1.0)
        self.assertAlmostEqual(items[2]["location"][1], 2.0)

    def test_scene_query_truncation_handles_pageless_objects_and_view_refreshes_scene_rev(self):
        from angelo_agent import identifiers, scene_query_results
        res = {"read_only": True, "objects": [{"handle": f"scn:0:{i}", "blob": "x" * 200} for i in range(6)]}
        out = scene_query_results.payload_bound(res, 500)
        self.assertTrue(out["truncated"])
        self.assertLess(len(out["objects"]), 6)
        table = identifiers.IdentifierTable("worker")
        table.scene_handle = "scn:abc:1"
        table._observed["scn:abc:1"] = "old_rev"
        headless_worker_helpers.refresh_scene_revision(table, {"scene_revision": "new_rev"})
        self.assertEqual(table._observed["scn:abc:1"], "new_rev")


if __name__ == "__main__":
    unittest.main()
