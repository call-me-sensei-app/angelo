# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""CLI tests for scripts/angelo/sign_model_catalog.py: build, sign, verify, rollback, context separation."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import ed25519, model_catalog_feed, update_feed  # noqa: E402
import sign_model_catalog  # noqa: E402
import sign_update_feed  # noqa: E402


def _sample_source():
    return {
        "as_of": "2026-12-10",
        "models": [
            {
                "id": "seedance-3.0",
                "name": "Seedance 3.0",
                "provider": "fal_api",
                "kind": "VIDEO",
                "app": "bytedance/seedance-3.0",
                "required_controls": ["duration", "resolution", "aspect", "audio"],
                "endpoints": {"text": "bytedance/seedance-3.0/text-to-video"},
                "durations": [5, 10],
                "duration_format": "string",
                "resolutions": ["720p", "1080p"],
                "aspects": {"text": ["16:9", "9:16"]},
                "audio_field": "generate_audio",
                "prompt_required": {"text": True},
                "rates": {"720p": 0.29, "1080p": 0.65},
            }
        ],
    }


class SignModelCatalogTests(unittest.TestCase):
    def test_build_sign_verify_roundtrip_and_context_isolation(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            seed = os.urandom(32)
            pub = ed25519.public_key(seed)
            key_pem = folder / "key.pem"
            key_pem.write_text(sign_update_feed.key_file_text(seed), encoding="ascii")
            keys_json = folder / "keys.json"
            keys_json.write_text(json.dumps({"keys": [sign_update_feed.key_entry("test-2026", pub)]}), encoding="utf-8")

            src = folder / "source.json"
            src.write_text(json.dumps(_sample_source()), encoding="utf-8")
            payload = folder / "payload.json"
            signed = folder / "models.json"

            out = io.StringIO()
            self.assertEqual(sign_model_catalog.main(
                ["build", str(src), "--sequence", "1", "--out", str(payload)], out=out,
            ), 0)
            self.assertIn("sequence 1, 1 models, 0 skipped", out.getvalue())

            out = io.StringIO()
            self.assertEqual(sign_model_catalog.main(
                ["sign", str(payload), "--key-id", "test-2026", "--key-file", str(key_pem), "--out", str(signed)],
                out=out,
            ), 0)
            self.assertIn("signed", out.getvalue())

            out = io.StringIO()
            self.assertEqual(sign_model_catalog.main(
                ["verify", str(signed), "--keys", str(keys_json)], out=out,
            ), 0)
            self.assertIn("ok: model catalog sequence 1", out.getvalue())

            # Cryptographic separation: update_feed must refuse a signed model catalog envelope
            with self.assertRaises(update_feed.FeedError):
                update_feed.open_feed(signed.read_bytes(), {"test-2026": pub})

            # Previous sequence guard refuses equal or lower sequence
            payload2 = folder / "payload2.json"
            self.assertEqual(sign_model_catalog.main(
                ["build", str(src), "--sequence", "1", "--previous", str(signed), "--out", str(payload2)],
                out=io.StringIO(),
            ), 1)
            self.assertEqual(sign_model_catalog.main(
                ["build", str(src), "--sequence", "2", "--previous", str(signed), "--out", str(payload2)],
                out=io.StringIO(),
            ), 0)

    def test_skipped_entry_refused_unless_allow_skipped(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            doc = _sample_source()
            doc["models"].append({"id": "future-x", "name": "Future X", "provider": "fal_api", "kind": "VIDEO", "min_client_schema": 99})
            src = folder / "src.json"
            src.write_text(json.dumps(doc), encoding="utf-8")
            payload = folder / "payload.json"
            self.assertEqual(sign_model_catalog.main(
                ["build", str(src), "--sequence", "1", "--out", str(payload)], out=io.StringIO(),
            ), 1)
            self.assertEqual(sign_model_catalog.main(
                ["build", str(src), "--sequence", "1", "--allow-skipped", "--out", str(payload)], out=io.StringIO(),
            ), 0)


if __name__ == "__main__":
    unittest.main()
