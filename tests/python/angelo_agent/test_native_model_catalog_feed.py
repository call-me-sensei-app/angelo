# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signed remote model catalog feed (model_catalog_feed.py): signatures, gating, rollback, caching, overlay."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import ed25519, model_catalog_feed, update_feed  # noqa: E402
from angelo_agent.model_catalog_feed import CatalogFeedError  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
KEY_ID = "catalog-test-key"


def new_key(key_id=KEY_ID):
    seed = os.urandom(32)
    return seed, {key_id: ed25519.public_key(seed)}


def sign_envelope(document, seed, *, key_id=KEY_ID, payload_bytes=None,
                  context=model_catalog_feed.SIGNING_CONTEXT, fmt=model_catalog_feed.FORMAT, version=1):
    data = payload_bytes if payload_bytes is not None else json.dumps(document, sort_keys=True).encode("utf-8")
    sig = ed25519.sign(seed, context + data)
    return json.dumps({
        "format": fmt,
        "version": version,
        "key_id": key_id,
        "payload": base64.b64encode(data).decode("ascii"),
        "signature": base64.b64encode(sig).decode("ascii"),
    }).encode("utf-8")


def sample_models():
    return [
        {
            "id": "seedance-3.0",
            "name": "Seedance 3.0",
            "provider": "fal_api",
            "kind": "VIDEO",
            "app": "bytedance/seedance-3.0",
            "required_controls": ["duration", "resolution", "aspect", "audio", "frames", "references", "reference_videos"],
            "endpoints": {
                "text": "bytedance/seedance-3.0/text-to-video",
                "image": "bytedance/seedance-3.0/image-to-video",
                "reference": "bytedance/seedance-3.0/reference-to-video",
            },
            "durations": [5, 10, 15],
            "duration_format": "string",
            "resolutions": ["480p", "720p", "1080p"],
            "aspects": {"text": ["16:9", "9:16", "1:1"], "reference": ["16:9", "9:16"]},
            "audio_field": "generate_audio",
            "frames": ["image_url", "end_image_url"],
            "references": ["image_urls", 9],
            "reference_videos": ["video_urls", 3],
            "prompt_required": {"text": True, "image": False, "reference": False},
            "rates": {"480p": 0.14, "720p": 0.29, "1080p": 0.65},
            "canonical_id": "seedance-3.0",
        },
        {
            "id": "dreamina-seedance-3-0-261210",
            "name": "Seedance 3.0 (ModelArk)",
            "provider": "seedream_api",
            "kind": "VIDEO",
            "required_controls": ["duration", "resolution", "aspect", "audio", "frames", "references"],
            "endpoints": {"text": "byteplus", "image": "byteplus", "reference": "byteplus"},
            "durations": [4, 8, 12],
            "duration_format": "integer",
            "resolutions": ["480p", "720p", "1080p"],
            "aspects": {"text": ["16:9", "9:16"]},
            "audio_field": "generate_audio",
            "frames": ["first_frame", "last_frame"],
            "references": ["reference_image", 9],
            "prompt_required": {"text": True, "image": False, "reference": False},
            "rates": {"480p": 0.068, "720p": 0.151, "1080p": 0.374},
            "canonical_id": "seedance-3.0",
        },
        {
            "id": "happywan-2",
            "name": "HappyWan 2",
            "provider": "model_studio_api",
            "kind": "VIDEO",
            "required_controls": ["duration", "resolution", "aspect", "audio"],
            "endpoints": {"text": "alibaba", "image": "alibaba", "reference": "alibaba"},
            "durations": [5, 10, 20],
            "duration_format": "integer",
            "resolutions": ["480p", "720p", "1080p"],
            "aspects": {"text": ["16:9", "9:16"]},
            "audio_field": "audio",
            "frames": ["first_frame", "last_frame"],
            "references": ["reference_image", 12],
            "prompt_required": True,
            "rates": {"480P": 0.045, "720P": 0.095, "1080P": 0.19},
        },
        {
            "id": "higgsfield-soul-2",
            "name": "Higgsfield Soul 2",
            "provider": "higgsfield_api",
            "kind": "IMAGE",
            "required_controls": ["aspect", "resolution", "soul_id", "loras", "style_reference"],
            "endpoints": {"text": "higgsfield/soul-2/generate", "edit": "higgsfield/soul-2/edit"},
            "resolutions": ["1K", "2K"],
            "aspects": ["1:1", "16:9", "9:16"],
            "references": 4,
            "prompt_required": True,
            "price_per_output": 0.06,
        },
        {
            "id": "trellis-3",
            "name": "TRELLIS 3",
            "provider": "fal_api",
            "kind": "3D",
            "required_controls": ["polycount", "texture", "references"],
            "endpoints": {"image": "fal-ai/trellis-3", "multi": "fal-ai/trellis-3/multi", "text": None},
            "references": 4,
            "price_per_output": 0.35,
        },
    ]


def sample_payload(sequence=5, models=None, **overrides):
    doc = {
        "schema": 1,
        "sequence": sequence,
        "issued": "2026-12-10T00:00:00Z",
        "expires": "2027-06-10T00:00:00Z",
        "as_of": "2026-12-10",
        "models": sample_models() if models is None else models,
    }
    doc.update(overrides)
    return doc


class CatalogCase(unittest.TestCase):
    def setUp(self):
        self.seed, self.keys = new_key()
        model_catalog_feed.reset_active_catalog()

    def tearDown(self):
        model_catalog_feed.reset_active_catalog()

    def open_doc(self, document=None, **kwargs):
        raw = kwargs.pop("raw", None)
        if raw is None:
            raw = sign_envelope(sample_payload() if document is None else document, self.seed)
        keys = kwargs.pop("keys", self.keys)
        now = kwargs.pop("now", NOW)
        return model_catalog_feed.open_catalog(raw, keys=keys, now=now, **kwargs)

    def assert_refused(self, code, **kwargs):
        with self.assertRaises(CatalogFeedError) as caught:
            self.open_doc(**kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))


class ValidCatalogAndOverlayTests(CatalogCase):
    def test_valid_signed_catalog_exposes_providers_models_specs_and_prices(self):
        catalog = self.open_doc()
        self.assertEqual(catalog.sequence, 5)
        self.assertEqual(catalog.as_of, "2026-12-10")
        self.assertEqual(catalog.skipped, ())
        self.assertEqual(len(catalog.models), 5)

        model_catalog_feed.set_active_catalog(catalog)
        self.assertIs(model_catalog_feed.active_catalog(), catalog)

        # fal.ai (personal and team routing)
        fal_video = model_catalog_feed.extra_models_for("fal_api", kind="VIDEO")
        self.assertEqual([m.id for m in fal_video], ["seedance-3.0"])
        self.assertEqual([m.id for m in model_catalog_feed.extra_models_for("fal_team", kind="3D")], ["trellis-3"])
        self.assertEqual(model_catalog_feed.price_override("fal_api", "seedance-3.0", "720p"), 0.29)
        self.assertEqual(model_catalog_feed.price_override("fal_team", "seedance-3.0", "1080p"), 0.65)
        self.assertIsNone(model_catalog_feed.price_override("fal_api", "seedance-3.0", "4k"))
        self.assertEqual(model_catalog_feed.price_override("fal_api", "trellis-3"), 0.35)
        self.assertEqual(model_catalog_feed.price_override("fal_api", "trellis-3", "1024"), 0.35)

        # BytePlus ModelArk
        bp = model_catalog_feed.extra_models_for("seedream_api", kind="VIDEO")
        self.assertEqual([m.id for m in bp], ["dreamina-seedance-3-0-261210"])
        self.assertEqual(model_catalog_feed.price_override("seedream_team", "dreamina-seedance-3-0-261210", "720p"), 0.151)

        # Alibaba Model Studio (case-insensitive resolution lookup)
        ali = model_catalog_feed.extra_models_for("model_studio_api")
        self.assertEqual([m.id for m in ali], ["happywan-2"])
        self.assertEqual(model_catalog_feed.price_override("model_studio_api", "happywan-2", "720p"), 0.095)
        self.assertEqual(model_catalog_feed.price_override("model_studio_team", "happywan-2", "1080P"), 0.19)

        # Higgsfield
        hf = model_catalog_feed.extra_models_for("higgsfield_api", kind="IMAGE")
        self.assertEqual([m.id for m in hf], ["higgsfield-soul-2"])
        self.assertEqual(model_catalog_feed.price_override("higgsfield_api", "higgsfield-soul-2"), 0.06)

        # Spec override shape & immutability
        spec = model_catalog_feed.model_spec_override("fal_api", "seedance-3.0")
        self.assertEqual(spec["endpoints"]["text"], "bytedance/seedance-3.0/text-to-video")
        self.assertEqual(spec["durations"], (5, 10, 15))
        self.assertEqual(spec["frames"], ("image_url", "end_image_url"))
        self.assertEqual(spec["references"], ("image_urls", 9))
        self.assertEqual(spec["reference_videos"], ("video_urls", 3))
        self.assertEqual(spec["canonical_id"], "seedance-3.0")
        spec["endpoints"]["text"] = "mutated"
        self.assertEqual(model_catalog_feed.model_spec_override("fal_api", "seedance-3.0")["endpoints"]["text"],
                         "bytedance/seedance-3.0/text-to-video")

        # Reset clears overlay
        model_catalog_feed.reset_active_catalog()
        self.assertIsNone(model_catalog_feed.active_catalog())
        self.assertEqual(model_catalog_feed.extra_models_for("fal_api"), ())
        self.assertIsNone(model_catalog_feed.price_override("fal_api", "seedance-3.0", "720p"))
        self.assertIsNone(model_catalog_feed.model_spec_override("fal_api", "seedance-3.0"))

    def test_overlay_thread_safety(self):
        catalog = self.open_doc()
        errors = []

        def worker():
            try:
                for _ in range(50):
                    model_catalog_feed.set_active_catalog(catalog)
                    _ = model_catalog_feed.extra_models_for("fal_api")
                    _ = model_catalog_feed.price_override("higgsfield_api", "higgsfield-soul-2")
                    model_catalog_feed.reset_active_catalog()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


class SignatureAndFailClosedTests(CatalogCase):
    def test_no_keys_unknown_key_revoked_key_and_bad_signatures_fail_closed(self):
        self.assert_refused("no_keys", keys={})
        self.assert_refused("unknown_key", raw=sign_envelope(sample_payload(), self.seed, key_id="other-key"))
        other_seed, _ = new_key()
        self.assert_refused("bad_signature", raw=sign_envelope(sample_payload(), other_seed))
        # Wrong signing context (e.g. update feed context or empty) is refused
        self.assert_refused("bad_signature", raw=sign_envelope(sample_payload(), self.seed, context=update_feed.SIGNING_CONTEXT))
        self.assert_refused("bad_signature", raw=sign_envelope(sample_payload(), self.seed, context=b""))

        # Revoked key dropped by update_feed.load_keys is refused
        revoked_seed, _ = new_key("revoked-2026")
        active_seed, _ = new_key("active-2026")
        key_doc = {"keys": [
            {"id": "active-2026", "public_key": base64.b64encode(ed25519.public_key(active_seed)).decode()},
            {"id": "revoked-2026", "public_key": base64.b64encode(ed25519.public_key(revoked_seed)).decode(), "status": "revoked"},
        ]}
        with tempfile.TemporaryDirectory() as folder:
            key_path = Path(folder) / "keys.json"
            key_path.write_text(json.dumps(key_doc), encoding="utf-8")
            loaded_keys = update_feed.load_keys(key_path)
        self.assertEqual(list(loaded_keys), ["active-2026"])
        self.assert_refused("unknown_key", raw=sign_envelope(sample_payload(), revoked_seed, key_id="revoked-2026"), keys=loaded_keys)
        self.assertEqual(self.open_doc(raw=sign_envelope(sample_payload(), active_seed, key_id="active-2026"), keys=loaded_keys).sequence, 5)

    def test_tampered_payload_or_signature_refused(self):
        raw = json.loads(sign_envelope(sample_payload(), self.seed))
        tampered = json.dumps(sample_payload(sequence=999)).encode("utf-8")
        raw["payload"] = base64.b64encode(tampered).decode("ascii")
        self.assert_refused("bad_signature", raw=json.dumps(raw).encode("utf-8"))

        raw = json.loads(sign_envelope(sample_payload(), self.seed))
        sig = bytearray(base64.b64decode(raw["signature"]))
        sig[7] ^= 0x01
        raw["signature"] = base64.b64encode(bytes(sig)).decode("ascii")
        self.assert_refused("bad_signature", raw=json.dumps(raw).encode("utf-8"))

    def test_expired_oversized_malformed_and_rollback_refused(self):
        self.assert_refused("expired", document=sample_payload(expires="2026-12-10T11:59:59Z"))
        self.assertEqual(self.open_doc(document=sample_payload(expires="2026-12-10T12:00:00Z")).sequence, 5)
        self.assertEqual(self.open_doc(document=sample_payload(expires="")).expires, "")
        self.assert_refused("rollback", min_sequence=6)
        self.assertEqual(self.open_doc(min_sequence=5).sequence, 5)

        self.assert_refused("too_large", raw=b"x" * (model_catalog_feed.MAX_ENVELOPE + 1))
        big_payload = b'{"x":"' + b"a" * (model_catalog_feed.MAX_PAYLOAD + 1) + b'"}'
        self.assert_refused("too_large", raw=sign_envelope(sample_payload(), self.seed, payload_bytes=big_payload))

        for bad_raw in (b"", b"not json", b"[]", "not-bytes"):
            with self.subTest(bad_raw=repr(bad_raw)[:20]):
                self.assert_refused("malformed", raw=bad_raw)
        self.assert_refused("malformed", raw=sign_envelope(sample_payload(), self.seed, fmt=update_feed.FORMAT))
        self.assert_refused("malformed", raw=sign_envelope(sample_payload(), self.seed, version=2))
        self.assert_refused("malformed", raw=sign_envelope(sample_payload(), self.seed, version=True))
        self.assert_refused("malformed", document=sample_payload(schema=2))
        self.assert_refused("malformed", document=sample_payload(schema=True))


class CapabilityGatingAndValidationTests(CatalogCase):
    def test_incompatible_models_are_skipped_while_compatible_models_load(self):
        models = [
            sample_models()[0],
            {"id": "future-schema-model", "name": "Future V2", "provider": "fal_api", "kind": "VIDEO", "min_client_schema": 2},
            {"id": "future-control-model", "name": "Depth LoRA", "provider": "higgsfield_api", "kind": "IMAGE",
             "required_controls": ["aspect", "depth_lora_v9"]},
            {"id": "future-provider-model", "name": "New Provider", "provider": "runway_api", "kind": "VIDEO"},
            {"id": "future-kind-model", "name": "Audio Synth", "provider": "fal_api", "kind": "AUDIO"},
            sample_models()[3],
        ]
        catalog = self.open_doc(document=sample_payload(models=models))
        self.assertEqual([m.id for m in catalog.models], ["seedance-3.0", "higgsfield-soul-2"])
        skipped = dict(catalog.skipped)
        self.assertEqual(set(skipped), {"future-schema-model", "future-control-model",
                                        "future-provider-model", "future-kind-model"})
        self.assertIn("2", skipped["future-schema-model"])
        self.assertIn("depth_lora_v9", skipped["future-control-model"])
        self.assertIn("runway_api", skipped["future-provider-model"])
        self.assertIn("AUDIO", skipped["future-kind-model"])

    def test_host_escaping_endpoints_are_rejected(self):
        for bad_ep in (
            "https://evil.test/v1/run",
            "http://evil.test/run",
            "//evil.test/run",
            "../escape",
            "bytedance/../../escape",
            "bytedance\\escape",
            "/absolute/path",
            "bytedance/model/",
            "user@evil.test/model",
            "fal-ai/model?redirect=evil.test",
            "fal-ai/model#frag",
            "fal-ai/model with space",
            "fal-ai/model\x07",
            "",
        ):
            with self.subTest(endpoint=bad_ep):
                entry = dict(sample_models()[0], endpoints={"text": bad_ep})
                self.assert_refused("invalid", document=sample_payload(models=[entry]))
                entry_app = dict(sample_models()[0], app=bad_ep)
                self.assert_refused("invalid", document=sample_payload(models=[entry_app]))

    def test_malformed_types_negative_prices_and_control_chars_fail_closed(self):
        base = sample_models()[0]
        bad_variants = [
            dict(base, name="Bad \x07 Name"),
            dict(base, name="Bidi \u202e override"),
            dict(base, id="../evil"),
            dict(base, id=" leadspace"),
            dict(base, durations=[0]),
            dict(base, durations=[-5]),
            dict(base, durations=[121]),
            dict(base, durations=[True]),
            dict(base, durations="5"),
            dict(base, duration_format="milliseconds"),
            dict(base, rates={"720p": -0.1}),
            dict(base, rates={"720p": 0}),
            dict(base, rates={"720p": True}),
            dict(base, rates={"720p": 10 ** 400}),
            dict(base, rates={"720p\x00": 0.1}),
            dict(base, price_per_output=-1.0),
            dict(base, price_per_output=0.0),
            dict(base, price_per_output=False),
            dict(base, frames=["only_one"]),
            dict(base, prompt_required={"text": "yes"}),
            dict(base, default="yes"),
            dict(base, canonical_id="https://evil.test/id"),
        ]
        for variant in bad_variants:
            with self.subTest(variant=variant.get("name"), rates=variant.get("rates")):
                self.assert_refused("invalid", document=sample_payload(models=[variant]))

        # Duplicate (provider, id) refused
        self.assert_refused("invalid", document=sample_payload(models=[base, dict(base)]))
        # Bad timestamps and sequence refused
        for bad_seq in (0, -1, True, "5"):
            self.assert_refused("invalid", document=sample_payload(sequence=bad_seq))
        self.assert_refused("invalid", document=sample_payload(issued="2026-02-31T00:00:00Z"))
        self.assert_refused("invalid", document=sample_payload(as_of="2026-02-31"))


class UrlCacheAndFetchTests(CatalogCase):
    def test_catalog_url_policy_and_host_enforcement(self):
        self.assertEqual(model_catalog_feed.catalog_url({}), model_catalog_feed.DEFAULT_URL)
        self.assertEqual(
            model_catalog_feed.catalog_url({"ANGELO_MODEL_CATALOG_URL": "https://cdn.angelo.studio/catalog/v1/models.json"}),
            "https://cdn.angelo.studio/catalog/v1/models.json",
        )
        self.assertEqual(
            model_catalog_feed.catalog_url({"ANGELO_MODEL_CATALOG_URL": "https://angelo.studio:443/catalog/v1/models.json"}),
            "https://angelo.studio:443/catalog/v1/models.json",
        )
        # Disabling switches
        for env in (
            {"ANGELO_MODEL_CATALOG_URL": ""},
            {"ANGELO_MODEL_CATALOG_URL": "   "},
            {"ANGELO_OFFLINE": "1"},
            {"ANGELO_TEST_ISOLATED": "1"},
            {"ANGELO_TEST_ISOLATED": "/tmp/test-profile"},
        ):
            with self.subTest(env=env):
                self.assertEqual(model_catalog_feed.catalog_url(env), "")
        self.assertEqual(model_catalog_feed.catalog_url({}, policy=SimpleNamespace(disable_update_check=True)), "")
        # Disallowed URLs fail closed (never fall back to DEFAULT_URL)
        for bad_url in (
            "http://angelo.studio/catalog/v1/models.json",
            "https://evil.test/catalog/v1/models.json",
            "https://angelo.studio.evil.test/catalog/v1/models.json",
            "https://notangelo.studio/catalog/v1/models.json",
            "https://user:pass@angelo.studio/catalog/v1/models.json",
            "https://angelo.studio@evil.test/catalog/v1/models.json",
            "https://angelo.studio:8443/catalog/v1/models.json",
            "https://angelo.studio/a b",
        ):
            with self.subTest(bad_url=bad_url):
                self.assertEqual(model_catalog_feed.catalog_url({"ANGELO_MODEL_CATALOG_URL": bad_url}), "")
                with self.assertRaises(CatalogFeedError) as caught:
                    model_catalog_feed.validate_catalog_url(bad_url)
                self.assertEqual(caught.exception.code, "invalid")

    def test_fetch_and_cache_roundtrip_rollback_and_zero_auth_headers(self):
        seen_calls = []
        raw_v5 = sign_envelope(sample_payload(sequence=5), self.seed)
        raw_v4 = sign_envelope(sample_payload(sequence=4), self.seed)
        raw_v6 = sign_envelope(sample_payload(sequence=6), self.seed)

        def make_transport(body):
            def transport(url, *, headers=None, limit=None, timeout=None, service=None):
                seen_calls.append({"url": url, "headers": dict(headers or {}), "limit": limit, "service": service})
                return body
            return transport

        with tempfile.TemporaryDirectory() as folder:
            cat5 = model_catalog_feed.fetch_and_cache(
                folder, url=model_catalog_feed.DEFAULT_URL, transport=make_transport(raw_v5), keys=self.keys, now=NOW,
            )
            self.assertEqual(cat5.sequence, 5)
            self.assertEqual(len(seen_calls), 1)
            self.assertFalse(seen_calls[0]["service"])
            header_names = {k.lower() for k in seen_calls[0]["headers"]}
            self.assertFalse(header_names & {"authorization", "x-api-key", "x-goog-api-key"})

            # Reload from disk cache
            cached = model_catalog_feed.load_cached(folder, keys=self.keys, now=NOW)
            self.assertIsNotNone(cached)
            self.assertEqual(cached.sequence, 5)
            self.assertEqual([m.id for m in cached.models], [m.id for m in cat5.models])

            # Rollback sequence refused and does not overwrite cache/state
            with self.assertRaises(CatalogFeedError) as caught:
                model_catalog_feed.fetch_and_cache(
                    folder, url=model_catalog_feed.DEFAULT_URL, transport=make_transport(raw_v4), keys=self.keys, now=NOW,
                )
            self.assertEqual(caught.exception.code, "rollback")
            still = model_catalog_feed.load_cached(folder, keys=self.keys, now=NOW)
            self.assertIsNotNone(still)
            self.assertEqual(still.sequence, 5)

            # Higher sequence succeeds and updates state
            cat6 = model_catalog_feed.fetch_and_cache(
                folder, url=model_catalog_feed.DEFAULT_URL, transport=make_transport(raw_v6), keys=self.keys, now=NOW,
            )
            self.assertEqual(cat6.sequence, 6)

            # Tampered / rolled-back / expired / corrupted disk cache returns None cleanly
            (Path(folder) / model_catalog_feed.CACHE_FILE).write_bytes(raw_v5)
            self.assertIsNone(model_catalog_feed.load_cached(folder, keys=self.keys, now=NOW))

            (Path(folder) / model_catalog_feed.CACHE_FILE).write_bytes(b"{corrupted json")
            self.assertIsNone(model_catalog_feed.load_cached(folder, keys=self.keys, now=NOW))

            (Path(folder) / model_catalog_feed.CACHE_FILE).write_bytes(raw_v6)
            future = datetime(2028, 1, 1, tzinfo=timezone.utc)
            self.assertIsNone(model_catalog_feed.load_cached(folder, keys=self.keys, now=future))

        # Missing folder returns None cleanly
        self.assertIsNone(model_catalog_feed.load_cached(Path(folder) / "missing", keys=self.keys, now=NOW))

    def test_isolated_and_offline_env_skip_network_fetch(self):
        called = []

        def forbid_transport(*args, **kwargs):
            called.append((args, kwargs))
            raise AssertionError("network transport must not be called")

        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(model_catalog_feed.fetch_and_cache(
                folder, transport=forbid_transport, keys=self.keys, now=NOW, environ={"ANGELO_OFFLINE": "1"},
            ))
            self.assertIsNone(model_catalog_feed.fetch_and_cache(
                folder, transport=forbid_transport, keys=self.keys, now=NOW, environ={"ANGELO_TEST_ISOLATED": "1"},
            ))
            # Under suite_isolation, default os.environ has ANGELO_TEST_ISOLATED set too
            self.assertIsNone(model_catalog_feed.fetch_and_cache(
                folder, transport=forbid_transport, keys=self.keys, now=NOW,
            ))
            self.assertEqual(called, [])

    def test_active_catalog_overlays_studio_model_options_and_flow_prices(self):
        from angelo_agent import fal_models, flow_prices, studio_state
        from angelo_agent.api_connections import CheckResult
        catalog = self.open_doc()
        records = [{"id": "c-fal", "mode": "fal_api", "name": "Studio fal"}]
        health = {"c-fal": CheckResult("verified", "ok", True, [])}
        self.assertFalse(fal_models.is_video_model("seedance-3.0"))
        model_catalog_feed.set_active_catalog(catalog)
        try:
            options = studio_state.model_options("VIDEO", records, health)
            added = next((m for m in options if m["id"] == "seedance-3.0" and m["mode"] == "fal_api"), None)
            self.assertIsNotNone(added)
            self.assertTrue(added["ready"])
            self.assertTrue(fal_models.is_video_model("seedance-3.0"))
            self.assertEqual(flow_prices.rate("fal_api", "seedance-3.0", "720p"), 0.29)
            self.assertAlmostEqual(flow_prices.estimate("fal_api", "seedance-3.0", {"duration": 5, "resolution": "720p"}), 1.45, 4)
            self.assertEqual(flow_prices.as_of("fal_api", "seedance-3.0"), "2026-12-10")
        finally:
            model_catalog_feed.reset_active_catalog()
        self.assertFalse(fal_models.is_video_model("seedance-3.0"))


class RuntimeSyncTests(CatalogCase):
    def test_startup_cache_load_background_refresh_and_fail_closed_preservation(self):
        from angelo_agent import model_catalog_sync
        raw_v5 = sign_envelope(sample_payload(sequence=5), self.seed)
        raw_v6 = sign_envelope(sample_payload(sequence=6), self.seed)
        calls = []

        def make_transport(body):
            def transport(url, *, headers=None, limit=None, timeout=None, service=None):
                calls.append(url)
                if isinstance(body, Exception):
                    raise body
                return body
            return transport

        with tempfile.TemporaryDirectory() as folder:
            # 1. Seed cache via refresh_now -> activates catalog and writes cache
            cat5 = model_catalog_sync.refresh_now(
                folder, policy=SimpleNamespace(disable_update_check=False),
                transport=make_transport(raw_v5), keys=self.keys, now=NOW, environ={},
            )
            self.assertIsNotNone(cat5)
            self.assertEqual(model_catalog_feed.active_catalog().sequence, 5)

            # 2. Reset in-memory state, then load_startup restores verified cache with zero network calls
            model_catalog_feed.reset_active_catalog()
            loaded = model_catalog_sync.load_startup(folder, keys=self.keys, now=NOW)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.sequence, 5)
            self.assertEqual(model_catalog_feed.active_catalog().sequence, 5)

            # 3. Failing refresh preserves currently active cached catalog (fail-closed, no crash)
            failed = model_catalog_sync.refresh_now(
                folder, policy=SimpleNamespace(disable_update_check=False),
                transport=make_transport(CatalogFeedError("network", "offline")), keys=self.keys, now=NOW, environ={},
            )
            self.assertIsNone(failed)
            self.assertEqual(model_catalog_feed.active_catalog().sequence, 5)
            self.assertIn("offline", model_catalog_sync.last_error)

            # 4. Offline flag skips transport completely
            before = len(calls)
            self.assertIsNone(model_catalog_sync.refresh_now(
                folder, is_offline=True, transport=make_transport(raw_v6), keys=self.keys, now=NOW, environ={},
            ))
            self.assertEqual(len(calls), before)

            # 5. Policy DisableUpdateCheck skips transport completely
            self.assertIsNone(model_catalog_sync.refresh_now(
                folder, policy=SimpleNamespace(disable_update_check=True),
                transport=make_transport(raw_v6), keys=self.keys, now=NOW, environ={},
            ))
            self.assertEqual(len(calls), before)

            # 6. Background start_refresh fetches sequence 6 and updates active catalog
            started = model_catalog_sync.start_refresh(
                folder, policy=SimpleNamespace(disable_update_check=False),
                transport=make_transport(raw_v6), keys=self.keys, now=NOW, environ={},
            )
            self.assertTrue(started)
            worker = model_catalog_sync._busy
            if worker is not None:
                import host_waits
                worker.join(timeout=host_waits.CAP_S)
            self.assertEqual(model_catalog_feed.active_catalog().sequence, 6)


if __name__ == "__main__":
    unittest.main()
