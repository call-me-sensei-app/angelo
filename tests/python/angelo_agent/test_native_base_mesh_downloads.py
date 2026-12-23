# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On-demand downloads and local cache for optional Human Base Meshes (``base_mesh_downloads``). No Blender."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from angelo_agent import base_mesh_downloads as bmd  # noqa: E402
from angelo_agent import chosen_tools as ct  # noqa: E402
from angelo_agent import human_base_meshes as hbm  # noqa: E402
from angelo_agent import update_download  # noqa: E402
import publish_base_meshes  # noqa: E402

INTERNAL = re.compile(r"\bGEO-|\w_\w|\.blend\b|\b[0-9a-f]{12,}\b")


class UrlPolicyTests(unittest.TestCase):
    def setUp(self):
        self.asset = hbm.find("Body Female - Realistic")
        self.assertIsNotNone(self.asset)
        self.assertTrue(hbm.is_optional(self.asset))

    def test_default_url_is_pinned_to_downloads_angelo_studio_https(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANGELO_BASE_MESHES_URL", None)
            self.assertEqual(
                bmd.url_for(self.asset),
                "https://downloads.angelo.studio/base-meshes/v1.4.1/body_female_realistic.blend",
            )

    def test_rejects_untrusted_hosts_and_plain_http_without_loopback_override(self):
        bad_hosts = [
            "http://downloads.angelo.studio/base-meshes/v1.4.1/body_female_realistic.blend",
            "https://evil.example.com/body_female_realistic.blend",
            "https://user:pass@downloads.angelo.studio/body_female_realistic.blend",
            "https://downloads.angelo.studio/body_female_realistic.blend?token=1",
        ]
        for bad in bad_hosts:
            tampered = dict(self.asset, download={"url": bad, "multires_levels": 3})
            with self.subTest(url=bad), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ANGELO_BASE_MESHES_URL", None)
                with self.assertRaises(update_download.DownloadError) as ctx:
                    bmd.url_for(tampered)
                self.assertEqual(ctx.exception.code, "bad_url")

    def test_env_override_allows_loopback_only_for_http(self):
        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_URL": "http://127.0.0.1:9999/bm"}):
            self.assertEqual(bmd.url_for(self.asset), "http://127.0.0.1:9999/bm/body_female_realistic.blend")
        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_URL": "http://example.com/bm"}):
            with self.assertRaises(update_download.DownloadError) as ctx:
                bmd.url_for(self.asset)
            self.assertEqual(ctx.exception.code, "bad_url")


class DownloadLifecycleTests(unittest.TestCase):
    def setUp(self):
        bmd.reset()
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo-bm-dl-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(bmd.reset)
        self.payload = b"BLENDER-FAKE-OPTIONAL-MESH-" * 4096
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.fake_asset = {
            "name": "Body Female - Realistic",
            "kind": "body",
            "style": "Realistic",
            "file": "body_female_realistic.blend",
            "bytes": len(self.payload),
            "sha256": self.digest,
            "size": [0.84, 0.28, 1.64],
            "total_vertices": 11674,
            "download": {
                "url": "https://downloads.angelo.studio/base-meshes/v1.4.1/body_female_realistic.blend",
                "multires_levels": 3,
            },
        }

    def _serve(self, routes):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self_h):
                if self_h.path in routes:
                    body = routes[self_h.path]
                    self_h.send_response(200)
                    self_h.send_header("Content-Length", str(len(body)))
                    self_h.send_header("ETag", '"test-etag"')
                    self_h.end_headers()
                    self_h.wfile.write(body)
                else:
                    self_h.send_response(404)
                    self_h.end_headers()

            def log_message(self_h, fmt, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        return "http://127.0.0.1:%d" % server.server_address[1]

    def test_download_from_loopback_mirror_verifies_sha256_and_caches(self):
        base_url = self._serve({"/body_female_realistic.blend": self.payload})
        events = []
        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_DIR": str(self.tmp),
                                          "ANGELO_BASE_MESHES_URL": base_url}), \
                mock.patch.object(hbm, "find", return_value=self.fake_asset):
            self.assertEqual(bmd.status(self.fake_asset)["phase"], "remote")
            bmd.start(self.fake_asset, on_change=lambda n, s: events.append((n, s["phase"])))
            final = bmd.wait(self.fake_asset, timeout=10)
            self.assertEqual(final["phase"], "ready")
            self.assertEqual(final["done"], len(self.payload))
            self.assertTrue(bmd.is_cached(self.fake_asset))
            verified = bmd.cached_path(self.fake_asset, verify=True)
            self.assertIsNotNone(verified)
            self.assertEqual(Path(verified).read_bytes(), self.payload)
            self.assertTrue(any(phase == "ready" for _, phase in events))

            # Tampering with the cached file fails verified lookup.
            Path(verified).write_bytes(b"X" * len(self.payload))
            self.assertIsNone(bmd.cached_path(self.fake_asset, verify=True))

            # Remove frees the cached bytes.
            freed = bmd.remove(self.fake_asset)
            self.assertEqual(freed, len(self.payload))
            self.assertFalse(bmd.is_cached(self.fake_asset))

    def test_digest_mismatch_fails_and_leaves_no_cached_file(self):
        base_url = self._serve({"/body_female_realistic.blend": b"Z" * len(self.payload)})
        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_DIR": str(self.tmp),
                                          "ANGELO_BASE_MESHES_URL": base_url}), \
                mock.patch.object(hbm, "find", return_value=self.fake_asset):
            bmd.start(self.fake_asset)
            final = bmd.wait(self.fake_asset, timeout=10)
            self.assertEqual(final["phase"], "failed")
            self.assertEqual(final["error"], "digest")
            self.assertFalse(bmd.is_cached(self.fake_asset))
            self.assertFalse((self.tmp / self.fake_asset["file"]).exists())

    def test_404_fails_cleanly_without_exposing_internal_codes_in_ui_text(self):
        base_url = self._serve({})
        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_DIR": str(self.tmp),
                                          "ANGELO_BASE_MESHES_URL": base_url}), \
                mock.patch.object(hbm, "find", return_value=self.fake_asset):
            bmd.start(self.fake_asset)
            final = bmd.wait(self.fake_asset, timeout=10)
            self.assertEqual(final["phase"], "failed")
            self.assertEqual(final["error"], "http_404")
            label, meta, problem = ct.chip_status({"tool": "base_mesh", "option": "Body Female - Realistic"})
            self.assertEqual(label, "Body Female – Realistic")
            self.assertEqual(meta, "Download failed")
            self.assertIsNotNone(problem)
            self.assertIsNone(INTERNAL.search(problem))
            msg = ct.pending_download_error([{"tool": "base_mesh", "option": "Body Female - Realistic"}])
            self.assertIsNotNone(msg)
            self.assertIsNone(INTERNAL.search(msg))

    def test_deduplicates_in_flight_download_and_supports_cancel(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def slow_fetch(expected, target, *, progress=None, cancel=None, **_kwargs):
            calls.append(expected.url)
            if progress:
                progress(expected.size // 2, expected.size)
            started.set()
            while not release.is_set():
                if cancel is not None and cancel.is_set():
                    raise update_download.DownloadError("cancelled", "stopped")
                release.wait(0.02)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.payload)
            return target

        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_DIR": str(self.tmp)}), \
                mock.patch.object(hbm, "find", return_value=self.fake_asset):
            bmd.start(self.fake_asset, fetch=slow_fetch)
            self.assertTrue(started.wait(2.0))
            bmd.start(self.fake_asset, fetch=slow_fetch)
            self.assertEqual(len(calls), 1, "a second click while downloading starts no duplicate transfer")

            # While downloading, chip & menu subtitles show progress and Send is guarded.
            label, meta, problem = ct.chip_status({"tool": "base_mesh", "option": "Body Female - Realistic"})
            self.assertEqual((label, meta, problem), ("Body Female – Realistic", "Downloading 50%", None))
            guard = ct.pending_download_error([{"tool": "base_mesh", "option": "Body Female - Realistic"}])
            self.assertIn("50%", guard)
            self.assertIsNone(INTERNAL.search(guard))

            self.assertTrue(bmd.cancel(self.fake_asset))
            final = bmd.wait(self.fake_asset, timeout=5)
            self.assertEqual(final["phase"], "cancelled")


class MenuAndPublishTests(unittest.TestCase):
    def setUp(self):
        bmd.reset()
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo-bm-ui-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(bmd.reset)

    def test_uncached_optional_rows_show_download_size_and_cached_rows_match_bundled_format(self):
        with mock.patch.dict(os.environ, {"ANGELO_BASE_MESHES_DIR": str(self.tmp)}):
            rows = ct.base_mesh_rows()
            by_opt = {r["value"][1]: r for r in rows if r["kind"] == "row"}
            female = by_opt["Body Female - Realistic"]
            self.assertEqual(female["download_state"], "remote")
            tmpl, fields = female["subtitle"]
            shown = tmpl.format(**fields)
            self.assertIn("Download (12 MB)", shown)
            self.assertIsNone(INTERNAL.search(shown))

            # Bundled mesh shows ordinary subtitle with no download tag.
            stylized = by_opt["Body Female - Stylized"]
            self.assertEqual(stylized["download_state"], "bundled")
            self.assertNotIn("Download", stylized["subtitle"][0])

            # Once present at pinned size in the cache, the optional row switches to ready with ordinary subtitle.
            asset = hbm.find("Body Female - Realistic")
            (self.tmp / asset["file"]).write_bytes(b"\0" * asset["bytes"])
            rows_cached = {r["value"][1]: r for r in ct.base_mesh_rows() if r["kind"] == "row"}
            self.assertEqual(rows_cached["Body Female - Realistic"]["download_state"], "ready")
            self.assertEqual(rows_cached["Body Female - Realistic"]["subtitle"][0], ct.OPTION_DETAIL)

    def test_publish_verify_staged_checks_pinned_digests(self):
        optional = [
            {"file": "a.blend", "bytes": 4, "sha256": hashlib.sha256(b"abcd").hexdigest(),
             "download": {"url": "https://downloads.angelo.studio/base-meshes/v1.4.1/a.blend"}},
        ]
        lic = self.tmp / "src_license.txt"
        lic.write_text("CC0\n", encoding="utf-8")
        stage = self.tmp / "stage"
        stage.mkdir()
        (stage / "a.blend").write_bytes(b"abcd")
        verified = publish_base_meshes.verify_staged(stage, optional, license_src=lic)
        self.assertIn("a.blend", verified)
        self.assertIn("LICENSE.txt", verified)
        self.assertIn("SHA256SUMS", verified)

        # Tampered file is refused before upload.
        (stage / "a.blend").write_bytes(b"wxyz")
        with self.assertRaises(publish_base_meshes.PublishError):
            publish_base_meshes.verify_staged(stage, optional, license_src=lic)

    def test_publish_upload_is_immutable_idempotent_and_rejects_conflicts(self):
        data_a = b"mesh-a-bytes"
        sha_a = hashlib.sha256(data_a).hexdigest()
        lic_bytes = b"CC0\n"
        sha_lic = hashlib.sha256(lic_bytes).hexdigest()
        optional = [
            {"file": "a.blend", "bytes": len(data_a), "sha256": sha_a,
             "download": {"url": "https://downloads.angelo.studio/base-meshes/v1.4.1/a.blend"}},
        ]
        lic = self.tmp / "src_license.txt"
        lic.write_bytes(lic_bytes)
        stage = self.tmp / "stage"
        stage.mkdir()
        (stage / "a.blend").write_bytes(data_a)
        files = publish_base_meshes.verify_staged(stage, optional, license_src=lic)

        class FakeBucket:
            def __init__(self):
                self.objects = {}
                self.puts = []
                self.force_put_status = None

            def head(self, key):
                if key not in self.objects:
                    return 404, {}
                size, digest, _headers = self.objects[key]
                return 200, {"content-length": str(size), "x-amz-meta-sha256": digest}

            def put_file(self, key, path, size, digest, headers):
                self.puts.append((key, size, digest, dict(headers)))
                if self.force_put_status is not None:
                    return self.force_put_status
                self.objects[key] = (size, digest, dict(headers))
                return 200

        bucket = FakeBucket()
        sent = publish_base_meshes.upload("1.4.1", files, stage, bucket)
        self.assertEqual([k for k, _, _ in sent][-1], "base-meshes/v1.4.1/SHA256SUMS")
        self.assertEqual(len(bucket.puts), 3)
        for key, _size, digest, headers in bucket.puts:
            self.assertEqual(headers["If-None-Match"], "*")
            self.assertEqual(headers["x-amz-meta-sha256"], digest)
            self.assertIn("immutable", headers["Cache-Control"])
            if key.endswith(".blend"):
                self.assertEqual(headers["Content-Type"], "application/octet-stream")
            else:
                self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")

        # Re-running against an already-populated bucket with matching metadata is idempotent (0 new PUTs).
        bucket.puts.clear()
        sent2 = publish_base_meshes.upload("1.4.1", files, stage, bucket)
        self.assertEqual(sent2, sent)
        self.assertEqual(bucket.puts, [])

        # Existing object with different SHA-256 is refused and never overwritten.
        bucket.objects["base-meshes/v1.4.1/a.blend"] = (len(data_a), "0" * 64, {})
        with self.assertRaises(publish_base_meshes.PublishError):
            publish_base_meshes.upload("1.4.1", files, stage, bucket)
        self.assertEqual(bucket.puts, [])

        # HTTP 412 race during PUT is refused cleanly.
        bucket2 = FakeBucket()
        bucket2.force_put_status = 412
        with self.assertRaises(publish_base_meshes.PublishError):
            publish_base_meshes.upload("1.4.1", files, stage, bucket2)


if __name__ == "__main__":
    unittest.main()
