# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Pillar 20 on-demand optional component packs, CLI, release gate, and readiness."""

import suite_isolation  # noqa: F401 - must precede all other imports

import base64
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[3]
SCRIPTS_ANGELO = REPO / "scripts" / "angelo"
if str(SCRIPTS_ANGELO) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ANGELO))

from angelo_agent import (
    component_packs_download as packs_dl,
    component_packs_spec as packs_spec,
    ed25519,
    query_tool_spec,
    system_readiness,
    update_download,
)
import pack_optional_components as packer
import release_checks


def _build_signed_manifest(payload_dict, key_id="test-key-2026"):
    seed = bytes(range(32))
    pub = ed25519.public_key(seed)
    payload = json.dumps(payload_dict, sort_keys=True).encode("utf-8")
    sig = ed25519.sign(seed, packs_spec.SIGNING_CONTEXT + payload)
    envelope = json.dumps({
        "format": packs_spec.MANIFEST_FORMAT,
        "version": 1,
        "key_id": key_id,
        "payload": base64.b64encode(payload).decode("ascii"),
        "signature": base64.b64encode(sig).decode("ascii"),
    }).encode("utf-8")
    return envelope, {key_id: pub}, seed.hex()


def _make_mem_fetch(blobs_by_suffix):
    def _fetch(expected, destination, **kwargs):
        url_path = expected.url.split("://", 1)[-1]
        for suffix, blob in blobs_by_suffix.items():
            if url_path.endswith(suffix):
                return update_download.fetch(
                    expected, destination,
                    stream=lambda _u, **_kw: (200, {"Content-Length": str(len(blob))}, io.BytesIO(blob)),
                    **{k: v for k, v in kwargs.items() if k != "stream"},
                )
        raise update_download.DownloadError("http_404", f"missing {url_path}")
    return _fetch


class ComponentPacksSpecTests(unittest.TestCase):
    def tearDown(self):
        packs_dl.reset()

    def test_locale_normalization_preserves_en_gb_and_modifiers(self):
        self.assertEqual(packs_spec.normalize_locale_code("en-US.UTF-8"), "en_US")
        self.assertEqual(packs_spec.normalize_locale_code("en_GB"), "en_GB")
        self.assertEqual(packs_spec.normalize_locale_code("sr_RS@latin"), "sr_RS@latin")
        self.assertEqual(packs_spec.normalize_locale_code("zh-CN"), "zh_HANS")
        self.assertEqual(packs_spec.normalize_locale_code("zh_TW.UTF-8"), "zh_HANT")
        self.assertEqual(packs_spec.normalize_locale_code("ja-JP.UTF-8"), "ja_JP")
        locales_map = {"ja": {}, "fr": {}, "en_GB": {}, "sr@latin": {}, "sr": {}, "zh_HANS": {}}
        self.assertEqual(packs_spec.resolve_manifest_locale("ja_JP", locales_map), "ja")
        self.assertEqual(packs_spec.resolve_manifest_locale("fr_FR", locales_map), "fr")
        self.assertEqual(packs_spec.resolve_manifest_locale("en_GB", locales_map), "en_GB")
        self.assertEqual(packs_spec.resolve_manifest_locale("sr_RS@latin", locales_map), "sr@latin")
        self.assertEqual(packs_spec.resolve_manifest_locale("zh_CN", locales_map), "zh_HANS")

    def test_offline_mode_honors_env_and_both_cli_flags(self):
        self.assertTrue(packs_spec.offline_mode(environ={"ANGELO_OFFLINE": "1"}, argv=[]))
        self.assertTrue(packs_spec.offline_mode(environ={}, argv=["angelo", "--offline"]))
        self.assertTrue(packs_spec.offline_mode(environ={}, argv=["angelo", "--offline-mode"]))
        self.assertFalse(packs_spec.offline_mode(environ={}, argv=["angelo"]))

    def test_canonical_pack_id_rejects_traversal(self):
        for bad in ("../evil", "ja/../../x", "a\\b", "", "unknown_gpu"):
            with self.assertRaises(ValueError):
                packs_spec.canonical_pack_id("gpu", bad)
        with self.assertRaises(ValueError):
            packs_spec.canonical_pack_id("locales", "../etc")

    def test_fail_closed_unsigned_manifest_rejected_without_dev_opt_in(self):
        with tempfile.TemporaryDirectory() as td:
            mpath = Path(td) / "manifest.json"
            payload = {
                "schema": 1, "version": "3.3.0", "blender_series": "5.3",
                "locales": {"ja": {"url": "https://downloads.angelo.studio/components/3.3.0/locales/5.3/ja.zip",
                                   "sha256": "a" * 64, "size": 128}},
                "gpu": {},
            }
            mpath.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError):
                packs_spec.load_local_manifest(path=mpath, environ={})
            # Explicit dev loopback or ANGELO_COMPONENTS_ALLOW_UNSIGNED=1 unlocks local testing.
            loaded = packs_spec.load_local_manifest(path=mpath, environ={"ANGELO_COMPONENTS_ALLOW_UNSIGNED": "1"})
            self.assertFalse(loaded["signed"])
            self.assertIn("ja", loaded["locales"])

            # Signed manifest passes cleanly without any dev override.
            env_bytes, keys, _seed = _build_signed_manifest(payload)
            mpath.write_bytes(env_bytes)
            signed_loaded = packs_spec.load_local_manifest(path=mpath, environ={}, keys=keys)
            self.assertTrue(signed_loaded["signed"])
            self.assertIn("ja", signed_loaded["locales"])

            # Tampered signature fails closed.
            tampered = json.loads(env_bytes.decode("utf-8"))
            tampered["signature"] = base64.b64encode(b"\x00" * 64).decode("ascii")
            with self.assertRaises(ValueError):
                packs_spec.verify_manifest_envelope(json.dumps(tampered).encode("utf-8"), keys=keys)

    def test_oneapi_kept_bundled_and_kernel_classification(self):
        self.assertEqual(packs_spec.classify_kernel_filename("kernel_sm_89.cubin.zst"), "cuda")
        self.assertEqual(packs_spec.classify_kernel_filename("kernel_optix.ptx.zst"), "cuda")
        self.assertEqual(packs_spec.classify_kernel_filename("kernel_gfx1100.fatbin.zst"), "hip")
        self.assertEqual(packs_spec.classify_kernel_filename("kernel_rt_gfx1100.hipfb.zst"), "hip")
        self.assertIsNone(packs_spec.classify_kernel_filename("libcycles_kernel_oneapi_aot.so"))
        self.assertIsNone(packs_spec.classify_kernel_filename("cycles_kernel_oneapi_aot.dll"))

    def test_url_allowlist_and_member_safety(self):
        entry = {"url": "https://downloads.angelo.studio/components/3.3.0/locales/5.3/ja-abc123456789.zip",
                 "sha256": "a" * 64, "size": 1024}
        self.assertEqual(packs_spec.resolve_pack_url(entry, environ={}), entry["url"])
        self.assertEqual(
            packs_spec.resolve_pack_url(entry, environ={"ANGELO_COMPONENTS_URL": "http://127.0.0.1:8888"}),
            "http://127.0.0.1:8888/locales/5.3/ja-abc123456789.zip",
        )
        with self.assertRaises(ValueError):
            packs_spec.resolve_pack_url({"url": "https://evil.example/ja.zip", "sha256": "a" * 64, "size": 10}, environ={})
        self.assertEqual(packs_spec.safe_archive_member("ja/LC_MESSAGES/blender.mo", "locales"), "ja/LC_MESSAGES/blender.mo")
        self.assertIsNone(packs_spec.safe_archive_member("../evil/LC_MESSAGES/blender.mo", "locales"))
        self.assertIsNone(packs_spec.safe_archive_member("ja/LC_MESSAGES/payload.so", "locales"))


class ComponentPacksEndToEndTests(unittest.TestCase):
    def tearDown(self):
        packs_dl.reset()

    def _make_fake_install_tree(self, root):
        ver = root / "5.3"
        (ver / "scripts" / "addons_core" / "angelo_agent").mkdir(parents=True)
        for lang in ("en_US", "en_GB", "ja", "fr", "sr@latin"):
            lc = ver / "datafiles" / "locale" / lang / "LC_MESSAGES"
            lc.mkdir(parents=True)
            (lc / "blender.mo").write_bytes(f"MO-{lang}-blender".encode())
            (lc / "angelo.mo").write_bytes(f"MO-{lang}-angelo".encode())
        # Stray file inside locale dir must never crash packer.
        (ver / "datafiles" / "locale" / "languages").write_text("0:Automatic:DEFAULT\n", encoding="utf-8")
        (ver / "datafiles" / "locale" / "empty_dir").mkdir()
        clib = ver / "scripts" / "addons_core" / "cycles" / "lib"
        clib.mkdir(parents=True)
        (clib / "kernel_sm_89.cubin.zst").write_bytes(b"CUDA_BLOB" * 64)
        (clib / "kernel_optix.ptx.zst").write_bytes(b"OPTIX_BLOB" * 64)
        (clib / "kernel_gfx1100.fatbin.zst").write_bytes(b"HIP_BLOB" * 64)
        (clib / "libcycles_kernel_oneapi_aot.so").write_bytes(b"ONEAPI_KEEP" * 16)
        return ver

    def test_deterministic_pack_sign_verify_install_stale_detect_and_remove(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            install_dir = root / "install"
            out_dir = root / "packs"
            cache_dir = root / "cache"
            ver = self._make_fake_install_tree(install_dir)
            _env, keys, seed_hex = _build_signed_manifest({"schema": 1})

            res = packer.pack_components(
                install_dir, out_dir, version="3.3.0", platform_key="linux-x64",
                strip_locales=True, strip_gpu_kernels=True, write_addon_manifest=True,
                sign_key_hex=seed_hex, sign_key_id="test-key-2026",
            )
            self.assertTrue(res["signed"])
            self.assertEqual(res["stats"]["locales_packed"], 4)  # en_GB, ja, fr, sr@latin
            self.assertEqual(res["stats"]["gpu_packs"], 2)       # cuda, hip
            # Core assets preserved; optional locales & CUDA/HIP stripped.
            self.assertTrue((ver / "datafiles" / "locale" / "en_US" / "LC_MESSAGES" / "blender.mo").is_file())
            self.assertTrue((ver / "datafiles" / "locale" / "languages").is_file())
            self.assertTrue((ver / "scripts" / "addons_core" / "cycles" / "lib" / "libcycles_kernel_oneapi_aot.so").is_file())
            self.assertFalse((ver / "datafiles" / "locale" / "ja").exists())
            self.assertFalse((ver / "scripts" / "addons_core" / "cycles" / "lib" / "kernel_sm_89.cubin.zst").exists())

            # Deterministic zip check: create_system == 3 for every member.
            ja_entry = res["manifest"]["locales"]["ja"]
            ja_zip = out_dir / "locales" / "5.3" / Path(ja_entry["url"]).name
            with zipfile.ZipFile(ja_zip, "r") as zf:
                for info in zf.infolist():
                    self.assertEqual(info.create_system, 3)

            # Re-packing an already stripped tree refuses overwriting populated manifest.
            with self.assertRaises(RuntimeError):
                packer.pack_components(install_dir, out_dir, version="3.3.0", platform_key="linux-x64",
                                       write_addon_manifest=True)

            # Signed manifest verification & offline install of locales:all (including en_GB and sr@latin!).
            manifest = packs_spec.load_local_manifest(path=Path(res["manifest_path"]), environ={}, keys=keys)
            self.assertTrue(manifest["signed"])
            installed = packs_dl.install_cli_specs(
                ["locales:all", "gpu:cuda"], manifest=manifest, base=cache_dir,
                platform_key="linux-x64", environ={"ANGELO_OFFLINE": "1"}, offline_dir=out_dir,
            )
            self.assertEqual(len(installed), 5)
            # ja_JP matches installed canonical ja!
            self.assertTrue(packs_spec.locale_installed("ja_JP", bundled_dir=ver / "datafiles" / "locale",
                                                        base=cache_dir, manifest=manifest))
            self.assertTrue(packs_spec.locale_installed("sr_RS@latin", bundled_dir=ver / "datafiles" / "locale",
                                                        base=cache_dir, manifest=manifest))
            self.assertTrue(packs_spec.gpu_pack_installed("cuda", platform="linux",
                                                          bundled_lib=ver / "scripts" / "addons_core" / "cycles" / "lib",
                                                          base=cache_dir, manifest=manifest, platform_key="linux-x64"))
            # Stale manifest digest makes previous CUDA install NOT ready (prevents loading old kernels after upgrade!).
            stale_manifest = json.loads(json.dumps(manifest))
            stale_manifest["gpu"]["linux-x64"]["cuda"]["sha256"] = "f" * 64
            self.assertFalse(packs_spec.gpu_pack_installed("cuda", platform="linux",
                                                           bundled_lib=ver / "scripts" / "addons_core" / "cycles" / "lib",
                                                           base=cache_dir, manifest=stale_manifest, platform_key="linux-x64"))

            # Removal cleans files & empty directories cleanly.
            freed = packs_dl.remove("locales", "ja_JP", base=cache_dir, manifest=manifest)
            self.assertGreater(freed, 0)
            self.assertFalse((cache_dir / "locales" / "ja").exists())

    def test_bad_zip_sets_failed_phase_instead_of_hanging_downloading(self):
        with tempfile.TemporaryDirectory() as td:
            cache_dir = Path(td) / "cache"
            bad_bytes = b"not-a-valid-zip-archive-at-all"
            sha = hashlib.sha256(bad_bytes).hexdigest()
            manifest = {
                "schema": 1, "version": "3.3.0", "blender_series": "5.3", "signed": True,
                "locales": {"ja": {"url": "https://downloads.angelo.studio/components/3.3.0/locales/5.3/ja.zip",
                                   "sha256": sha, "size": len(bad_bytes), "files": []}},
                "gpu": {},
            }
            packs_dl.start(
                "locales", "ja_JP", manifest=manifest, base=cache_dir, bundled_dir=Path(td) / "empty",
                environ={}, fetch=_make_mem_fetch({"ja.zip": bad_bytes}),
            )
            final = packs_dl.wait("locales", "ja", timeout=5.0, manifest=manifest,
                                  base=cache_dir, bundled_dir=Path(td) / "empty", environ={})
            self.assertEqual(final["phase"], "failed")
            self.assertEqual(final["error_code"], "protocol")

    def test_cli_verify_status_and_release_checks_gate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            install_dir = root / "install"
            out_dir = root / "packs"
            self._make_fake_install_tree(install_dir)
            packer.pack_components(install_dir, out_dir, version="3.3.0", platform_key="linux-x64",
                                   strip_locales=True, strip_gpu_kernels=True)
            rc = release_checks.main(["optional-packs", "--manifest", str(out_dir / "manifest.json"),
                                      "--out-dir", str(out_dir), "--allow-unsigned"])
            self.assertEqual(rc, 0)
            rc_status = packer.main(["status", "--manifest", str(out_dir / "manifest.json"),
                                     "--target-dir", str(root / "cache"), "--allow-unsigned"])
            self.assertEqual(rc_status, 0)

    def test_system_readiness_and_angelo_query_schema(self):
        checked = query_tool_spec.validate_query("angelo_query", {
            "queries": [{"kind": "SYSTEM_READINESS", "domains": ["components", "render_backends", "voice", "dictation", "mocap"]}],
        })
        self.assertEqual(checked["queries"][0]["kind"], "SYSTEM_READINESS")
        snap = system_readiness.snapshot(["components", "render_backends", "voice", "dictation", "mocap"])
        self.assertTrue(snap["read_only"])
        self.assertIn("components", snap)
        self.assertIn("render_backends", snap)
        self.assertIn("voice", snap)
        self.assertIn("dictation", snap)
        self.assertIn("mocap", snap)


if __name__ == "__main__":
    unittest.main()
