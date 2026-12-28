# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit & contract tests for Pillar III-A (C++20 Textured/VC/Instanced GLB) and Pillar III-B (C++ O(1) Mesh Digest Cache)."""

import os
from pathlib import Path
import re
import sys
import types
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts/addons_core"))

from angelo_agent import native_fingerprint  # noqa: E402

GLTF_EXPORT_CC = REPO_ROOT / "source/blender/python/intern/bpy_angelo_gltf_export.cc"
FINGERPRINT_CC = REPO_ROOT / "source/blender/python/intern/bpy_angelo_fingerprint.cc"
NATIVE_FP_PY = REPO_ROOT / "scripts/addons_core/angelo_agent/native_fingerprint.py"

FORBIDDEN_PLATFORM_PATTERNS = (
    re.compile(r"#\s*if(?:def|ndef)?\s+.*__APPLE__"),
    re.compile(r"#\s*include\s*<unistd\.h>"),
    re.compile(r"#\s*include\s*<sys/mman\.h>"),
    re.compile(r"#\s*include\s*<dlfcn\.h>"),
    re.compile(r"#\s*include\s*<pthread\.h>"),
)


class _DummyWork:
    def __init__(self, packed=1_000_000, elements=1_000_000):
        self.packed = packed
        self.elements = elements
        self.deadline = None
        self.charged = []

    def take(self, **kwargs):
        self.charged.append(kwargs)
        self.packed -= kwargs.get("packed", 0)
        self.elements -= kwargs.get("elements", 0)


class _FakeCachedNativeBridge:
    """In-memory Python mirror of `_bpy._angelo_fingerprint`'s O(1) mesh digest cache semantics."""

    def __init__(self):
        self.cache = {}
        self.epoch = 1
        self.hits = 0
        self.misses = 0
        self.capacity = 512
        self.invalidate_calls = []

    def _enabled(self):
        val = os.environ.get("ANGELO_P1_CACHED_DIGEST", "").strip().lower()
        return val not in ("0", "false", "no", "off")

    def mesh_digest(self, obj, max_bytes=-1, max_elements=-1, timeout_s=-1.0):
        faces, corners = obj["faces"], obj["corners"]
        total_bytes = obj["bytes"]
        if max_elements >= 0 and (faces + corners) > max_elements:
            raise OverflowError("budget")
        key = (self.epoch, obj["mesh_uid"], obj["object_uid"], obj["rev"])
        if self._enabled() and key in self.cache:
            self.hits += 1
            entry = self.cache[key]
            if max_bytes >= 0 and entry[1] > max_bytes:
                raise OverflowError("budget")
            return entry
        if self._enabled():
            self.misses += 1
        if max_bytes >= 0 and total_bytes > max_bytes:
            raise OverflowError("budget")
        result = (obj["digest"], total_bytes, obj["verts"], obj["edges"], faces, corners, 0)
        if self._enabled():
            self.cache[key] = result
        return result

    def invalidate_mesh_cache(self, uid=None):
        self.invalidate_calls.append(uid)
        if uid is None:
            self.epoch += 1
            self.cache.clear()
            return None
        targets = {uid} if isinstance(uid, int) else set(uid)
        for k in list(self.cache):
            if k[1] in targets or k[2] in targets:
                del self.cache[k]
        return None

    def mesh_cache_stats(self):
        return {
            "hits": self.hits,
            "misses": self.misses,
            "entries": len(self.cache),
            "enabled": self._enabled(),
            "epoch": self.epoch,
            "capacity": self.capacity,
        }


class TestNativeFingerprintMeshCache(unittest.TestCase):
    def test_native_fingerprint_line_budget(self):
        line_count = len(NATIVE_FP_PY.read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(line_count, 450, f"native_fingerprint.py exceeded 450 lines ({line_count})")

    def test_degrades_cleanly_without_bpy_bridge(self):
        with patch.object(native_fingerprint, "bridge", return_value=None):
            self.assertFalse(native_fingerprint.invalidate_mesh_cache())
            self.assertFalse(native_fingerprint.invalidate_mesh_cache(42))
            self.assertFalse(native_fingerprint.invalidate_mesh_cache({1, 2, 3}))
            self.assertEqual(
                native_fingerprint.mesh_cache_stats(),
                {"hits": 0, "misses": 0, "entries": 0, "enabled": False},
            )

    def test_degrades_cleanly_with_legacy_bridge_missing_cache_methods(self):
        legacy = types.SimpleNamespace(mesh_digest=lambda *a, **k: None)
        with patch.object(native_fingerprint, "bridge", return_value=legacy):
            self.assertFalse(native_fingerprint.invalidate_mesh_cache())
            self.assertFalse(native_fingerprint.invalidate_mesh_cache(7))
            self.assertEqual(
                native_fingerprint.mesh_cache_stats(),
                {"hits": 0, "misses": 0, "entries": 0, "enabled": False},
            )

    def test_degrades_cleanly_on_runtime_or_type_error(self):
        def _boom(*_args):
            raise RuntimeError("off main thread")

        broken = types.SimpleNamespace(invalidate_mesh_cache=_boom, mesh_cache_stats=_boom)
        with patch.object(native_fingerprint, "bridge", return_value=broken):
            self.assertFalse(native_fingerprint.invalidate_mesh_cache())
            self.assertFalse(native_fingerprint.invalidate_mesh_cache(99))
            self.assertEqual(
                native_fingerprint.mesh_cache_stats(),
                {"hits": 0, "misses": 0, "entries": 0, "enabled": False},
            )

    def test_cached_digest_lifecycle_targeted_eviction_and_env_flag(self):
        fake = _FakeCachedNativeBridge()
        tree_a = {"mesh_uid": 101, "object_uid": 201, "rev": 1, "digest": "a" * 32,
                  "bytes": 1024, "verts": 100, "edges": 200, "faces": 50, "corners": 200}
        cube_b = {"mesh_uid": 102, "object_uid": 202, "rev": 1, "digest": "b" * 32,
                  "bytes": 256, "verts": 8, "edges": 12, "faces": 6, "corners": 24}

        with patch.object(native_fingerprint, "bridge", return_value=fake), \
             patch.dict(os.environ, {"ANGELO_P1_CACHED_DIGEST": "1"}, clear=False):
            counters = {"fingerprint_bytes": 0}
            w1 = _DummyWork()
            res_a1 = native_fingerprint.mesh_capture(tree_a, w1, counters)
            res_b1 = native_fingerprint.mesh_capture(cube_b, w1, counters)
            self.assertEqual(res_a1["geometry_revision"], "xxh3:" + "a" * 32)
            self.assertEqual(res_b1["geometry_revision"], "xxh3:" + "b" * 32)
            stats = native_fingerprint.mesh_cache_stats()
            self.assertTrue(stats["enabled"])
            self.assertEqual((stats["hits"], stats["misses"], stats["entries"]), (0, 2, 2))

            # Second read hits O(1) cache even with different remaining budget / details call.
            rev_a = native_fingerprint.mesh_revision_for_details(tree_a, _DummyWork())
            self.assertEqual(rev_a, "xxh3:" + "a" * 32)
            self.assertEqual(native_fingerprint.mesh_cache_stats()["hits"], 1)

            # Targeted UID eviction only evicts cube_b, keeping tree_a hot!
            self.assertTrue(native_fingerprint.invalidate_mesh_cache({102}))
            self.assertEqual(native_fingerprint.mesh_cache_stats()["entries"], 1)
            self.assertEqual(native_fingerprint.mesh_revision_for_details(tree_a, _DummyWork()), "xxh3:" + "a" * 32)
            self.assertEqual(native_fingerprint.mesh_cache_stats()["hits"], 2)

            # Global invalidation bumps epoch and clears all entries.
            self.assertTrue(native_fingerprint.invalidate_mesh_cache())
            stats_after = native_fingerprint.mesh_cache_stats()
            self.assertEqual(stats_after["entries"], 0)
            self.assertGreater(stats_after["epoch"], 1)

            # Env flag OFF disables cache cleanly for A/B ablation.
            with patch.dict(os.environ, {"ANGELO_P1_CACHED_DIGEST": "0"}, clear=False):
                self.assertFalse(native_fingerprint.mesh_cache_stats()["enabled"])
                prev_hits = native_fingerprint.mesh_cache_stats()["hits"]
                prev_misses = native_fingerprint.mesh_cache_stats()["misses"]
                self.assertEqual(
                    native_fingerprint.mesh_revision_for_details(tree_a, _DummyWork()),
                    "xxh3:" + "a" * 32,
                )
                self.assertEqual(native_fingerprint.mesh_cache_stats()["hits"], prev_hits)
                self.assertEqual(native_fingerprint.mesh_cache_stats()["misses"], prev_misses)


class TestCppSourceContracts(unittest.TestCase):
    def test_cross_platform_purity_no_apple_or_posix_headers(self):
        for path in (GLTF_EXPORT_CC, FINGERPRINT_CC):
            src = path.read_text(encoding="utf-8")
            for pat in FORBIDDEN_PLATFORM_PATTERNS:
                self.assertIsNone(
                    pat.search(src),
                    f"Forbidden platform-specific construct {pat.pattern!r} found in {path.name}",
                )

    def test_pillar_3a_gltf_export_cpp_contract(self):
        src = GLTF_EXPORT_CC.read_text(encoding="utf-8")
        required_tokens = (
            # Runtime env flag & A/B ablation
            'ANGELO_P1_CPP_TEXTURED_GLB',
            'cpp_textured_glb_enabled()',
            # Supported shader node graphs (TreeGen PORTABLE + standard PBR)
            'SH_NODE_TEX_IMAGE',
            'SH_NODE_NORMAL_MAP',
            'SH_NODE_MIX',
            'SH_NODE_SEPARATE_COLOR',
            'SH_NODE_VERTEX_COLOR',
            'SH_NODE_ATTRIBUTE',
            'MA_RAMP_MULT',
            'SOCK_RGBA',
            'NODE_COMBSEP_COLOR_RGB',
            'SHD_SPACE_TANGENT',
            'SHD_NORMAL_MAP_CONVENTION_OPENGL',
            'glTF Material Output',
            'unwrap_treegen_leaf_surface',
            # Alpha MASK / BLEND
            'AlphaMode::Mask',
            'AlphaMode::Blend',
            '"alphaCutoff"',
            'NODE_MATH_ROUND',
            'MA_BM_CLIP',
            'MA_BM_HASHED',
            # Image encoding (zero-copy PackedFile + ImBuf in-memory PNG + Non-Color data space)
            'BKE_image_is_dirty',
            'packedfiles',
            '\\x89PNG\\r\\n\\x1a\\n',
            'image/png',
            'image/jpeg',
            'BKE_image_acquire_ibuf',
            'BKE_image_release_ibuf',
            'IMB_save_image_to_buffer',
            'IMB_colormanagement_space_name_is_data',
            'COLOR_ROLE_DATA',
            # Texture / image / sampler deduplication & glTF material textures
            'GltfTextureRegistry',
            'direct_image_map',
            'packed_image_map',
            '"baseColorTexture"',
            '"metallicRoughnessTexture"',
            '"normalTexture"',
            '"occlusionTexture"',
            '"emissiveTexture"',
            '"images"',
            '"textures"',
            '"samplers"',
            # Vertex color COLOR_0 support
            'ColorGeometry4f',
            'ColorGeometry4b',
            'color::decode',
            'AttrDomain::Point',
            'AttrDomain::Corner',
            '"COLOR_0"',
            # Shared Mesh* instancing deduplication
            'SharedMeshKey',
            'shared_mesh_map',
        )
        for token in required_tokens:
            self.assertIn(token, src, f"Missing expected Pillar III-A symbol/token {token!r} in bpy_angelo_gltf_export.cc")

    def test_pillar_3b_cached_digest_cpp_contract(self):
        src = FINGERPRINT_CC.read_text(encoding="utf-8")
        required_tokens = (
            # Runtime env flag
            'ANGELO_P1_CACHED_DIGEST',
            'cpp_cached_digest_enabled()',
            # Bounded 512-entry LRU cache
            'kCapacity = 512',
            'struct MeshDigestCacheKey',
            'struct MeshDigestCache',
            'g_mesh_digest_cache',
            # Structural signature & belt-and-suspenders guards
            'compute_mesh_digest_cache_key',
            'mesh.attribute_storage.wrap()',
            'sharing_info.get()',
            'bounds_cache.is_cached()',
            'wrapper_type',
            'ob.shapenr',
            'ob.shapeflag',
            'budget.charge_bytes(hit->total_bytes)',
            # PyMethodDef exports
            '"invalidate_mesh_cache"',
            'fingerprint_invalidate_mesh_cache',
            '"mesh_cache_stats"',
            'fingerprint_mesh_cache_stats',
        )
        for token in required_tokens:
            self.assertIn(token, src, f"Missing expected Pillar III-B symbol/token {token!r} in bpy_angelo_fingerprint.cc")


if __name__ == "__main__":
    unittest.main()
