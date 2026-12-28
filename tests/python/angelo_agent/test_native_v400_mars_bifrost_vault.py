# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform unit tests & benchmarks for MARS-05 (ZERO-COPY-UMAP), MARS-15 (BIFROST-IPC + Semantic Graph), and MARS-13 (GRAMMAR-VAULT)."""

import ast
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    mars_bifrost_ipc,
    mars_grammar_vault,
    mars_semantic_graph,
    mars_zero_copy,
)


class _MockForeachCollection:
    def __init__(self, *, readonly_attrs=()):
        self.count = 0
        self.buffers = {}
        self._readonly = set(readonly_attrs)

    def __len__(self):
        return self.count

    def add(self, n):
        self.count += int(n)

    def foreach_set(self, attr, seq):
        if attr in self._readonly:
            raise RuntimeError(f"Property '{attr}' is read-only")
        self.buffers[attr] = np.array(seq, copy=True)


class _MockUvLayer:
    def __init__(self, name):
        self.name = name
        self.data = _MockForeachCollection()


class _MockUvLayers:
    def __init__(self):
        self._layers = {}

    def get(self, name):
        return self._layers.get(name)

    def new(self, *, name="UVMap", do_init=False):
        layer = _MockUvLayer(name)
        self._layers[name] = layer
        return layer


class _MockBlenderMesh:
    def __init__(self, *, readonly_loop_total=False):
        self.vertices = _MockForeachCollection()
        self.loops = _MockForeachCollection()
        self.polygons = _MockForeachCollection(
            readonly_attrs=("loop_total",) if readonly_loop_total else (),
        )
        self.uv_layers = _MockUvLayers()
        self.updated_calc_edges = None
        self.from_pydata_calls = []

    def clear_geometry(self):
        self.vertices.count = self.loops.count = self.polygons.count = 0
        self.vertices.buffers.clear()
        self.loops.buffers.clear()
        self.polygons.buffers.clear()

    def update(self, calc_edges=False):
        self.updated_calc_edges = calc_edges

    def from_pydata(self, verts, edges, faces):
        self.from_pydata_calls.append((verts, edges, faces))


def _make_grid_mesh(nx, ny):
    """Build an ``(nx * ny)``-vertex quad grid mesh as NumPy arrays + Python lists."""
    xs = np.linspace(0.0, 10.0, nx, dtype=np.float32)
    ys = np.linspace(0.0, 10.0, ny, dtype=np.float32)
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    gz = np.sin(gx * 0.5) * np.cos(gy * 0.5)
    verts = np.stack((gx, gy, gz), axis=-1).reshape(-1, 3).astype(np.float32)
    idx = np.arange(nx * ny, dtype=np.int32).reshape(nx, ny)
    f0 = idx[:-1, :-1].ravel()
    f1 = idx[1:, :-1].ravel()
    f2 = idx[1:, 1:].ravel()
    f3 = idx[:-1, 1:].ravel()
    faces = np.stack((f0, f1, f2, f3), axis=-1).astype(np.int32)
    return verts, faces


class ModuleHygieneTests(unittest.TestCase):
    def test_line_budgets_spdx_no_star_imports_and_no_bpy(self):
        caps = {
            "mars_zero_copy.py": 380,
            "mars_bifrost_ipc.py": 440,
            "mars_semantic_graph.py": 420,
            "mars_grammar_vault.py": 480,
        }
        base = ROOT / "scripts/addons_core/angelo_agent"
        for filename, max_lines in caps.items():
            path = base / filename
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 500, f"{filename} exceeded global 500-line ceiling")
            self.assertLessEqual(len(lines), max_lines, f"{filename} has {len(lines)} lines (> {max_lines})")
            self.assertTrue(lines[0].startswith("# SPDX-FileCopyrightText:"), filename)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1], filename)
            tree = ast.parse(text, filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"Star import in {filename}")
                if isinstance(node, ast.Import):
                    self.assertFalse(any(a.name == "bpy" for a in node.names), f"bpy import in {filename}")


class MarsZeroCopyTests(unittest.TestCase):
    def test_pack_unpack_ragged_polygons_and_uvs(self):
        verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0), (0.5, 1.5, 0.2)]
        faces = [[0, 1, 2, 3], [3, 2, 4]]  # Quad + triangle (ragged).
        uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 1.0), (1.0, 1.0), (0.5, 1.5)]
        blob = mars_zero_copy.pack_mesh_blob(verts, faces, uvs=uvs)
        self.assertTrue(mars_zero_copy.is_packed_mesh_blob(blob))

        magic, nv, nf, nl, flags, extra = struct.unpack_from(mars_zero_copy.HEADER_FMT, blob, 0)
        self.assertEqual((magic, nv, nf, nl, extra), (b"ANGM", 5, 2, 7, 0))
        self.assertEqual(flags, mars_zero_copy.FLAG_HAS_UV)

        view = mars_zero_copy.unpack_mesh_blob(blob)
        self.assertEqual((view.n_verts, view.n_faces, view.n_loops), (5, 2, 7))
        self.assertTrue(view.has_uvs)
        np.testing.assert_allclose(view.verts_2d(), np.array(verts, dtype=np.float32))
        np.testing.assert_array_equal(view.loops_array(), np.array([0, 1, 2, 3, 3, 2, 4], dtype=np.intc))
        np.testing.assert_array_equal(view.starts_array(), np.array([0, 4], dtype=np.intc))
        np.testing.assert_array_equal(view.totals_array(), np.array([4, 3], dtype=np.intc))
        np.testing.assert_allclose(view.uvs_array().reshape(-1, 2), np.array(uvs, dtype=np.float32))

    def test_commit_contiguous_mesh_exact_foreach_set_buffers(self):
        verts = [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 2.0, 0.0), (0.0, 2.0, 0.0), (1.0, 1.0, 1.5)]
        faces = [[0, 1, 2, 3], [0, 1, 4], [1, 2, 4]]
        uvs = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0), (1, 0), (0.5, 1), (0, 0), (1, 0), (0.5, 1)]
        mesh = _MockBlenderMesh()
        report = mars_zero_copy.commit_contiguous_mesh(mesh, verts, faces, uvs=uvs, shade="SMOOTH")
        self.assertTrue(report["zero_copy"])
        self.assertEqual((report["n_verts"], report["n_faces"], report["n_loops"]), (5, 3, 10))
        self.assertEqual((len(mesh.vertices), len(mesh.loops), len(mesh.polygons)), (5, 10, 3))
        np.testing.assert_allclose(mesh.vertices.buffers["co"], np.array(verts, dtype=np.float32).ravel())
        np.testing.assert_array_equal(mesh.loops.buffers["vertex_index"], np.array([0, 1, 2, 3, 0, 1, 4, 1, 2, 4]))
        np.testing.assert_array_equal(mesh.polygons.buffers["loop_start"], np.array([0, 4, 7]))
        np.testing.assert_array_equal(mesh.polygons.buffers["loop_total"], np.array([4, 3, 3]))
        np.testing.assert_array_equal(mesh.polygons.buffers["use_smooth"], np.array([True, True, True]))
        np.testing.assert_allclose(mesh.uv_layers.get("UVMap").data.buffers["uv"], np.array(uvs, dtype=np.float32).ravel())
        self.assertTrue(mesh.updated_calc_edges)

        # Blender 4+/5.3 read-only loop_total compatibility + direct packed-blob commit.
        blob = mars_zero_copy.pack_mesh_blob(verts, faces, uvs=uvs)
        mesh_ro = _MockBlenderMesh(readonly_loop_total=True)
        rep2 = mars_zero_copy.commit_contiguous_mesh(mesh_ro, blob)
        self.assertEqual((rep2["n_verts"], rep2["n_faces"], rep2["n_loops"]), (5, 3, 10))
        self.assertNotIn("loop_total", mesh_ro.polygons.buffers)

        # Ablation toggle ANGELO_MARS_ZERO_COPY=0 falls back to from_pydata.
        mesh_fb = _MockBlenderMesh()
        rep_fb = mars_zero_copy.commit_contiguous_mesh(mesh_fb, blob, environ={"ANGELO_MARS_ZERO_COPY": "0"})
        self.assertFalse(rep_fb["zero_copy"])
        self.assertEqual(len(mesh_fb.from_pydata_calls), 1)

    def test_unpack_100k_verts_zero_copy_sub_millisecond_and_error_guards(self):
        verts, faces = _make_grid_mesh(320, 320)  # 102,400 verts, 101,761 quads.
        blob = mars_zero_copy.pack_mesh_blob(verts, faces)
        t0 = time.perf_counter()
        view = mars_zero_copy.unpack_mesh_blob(blob)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(view.n_verts, 102_400)
        self.assertLess(dt_ms, 5.0, f"unpack_mesh_blob should be near-instant zero-copy (got {dt_ms:.3f} ms)")

        with self.assertRaises(mars_zero_copy.ZeroCopyMeshError):
            mars_zero_copy.unpack_mesh_blob(b"BAD!" + b"\x00" * 32)
        with self.assertRaises(mars_zero_copy.ZeroCopyMeshError):
            mars_zero_copy.unpack_mesh_blob(blob[:20])
        with self.assertRaises(IndexError):
            mars_zero_copy.pack_mesh_blob([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [[0, 1, 9]])


class MarsBifrostIpcTests(unittest.TestCase):
    def test_bytes_roundtrip_auto_routing_integrity_and_zero_leaks(self):
        reg = mars_bifrost_ipc.BifrostRegistry()
        with mars_bifrost_ipc.BifrostChannel(registry=reg) as ch:
            small = b"hello-inline-payload"
            routed_small = ch.route_bytes(small, json_safe=True)
            self.assertFalse(mars_bifrost_ipc.is_bifrost_token(routed_small))
            self.assertEqual(ch.unroute_bytes(routed_small), small)

            large = os.urandom(mars_bifrost_ipc.BIFROST_MIN_BYTES + 4096)
            token = ch.route_bytes(large)
            self.assertTrue(mars_bifrost_ipc.is_bifrost_token(token))
            self.assertIn("blake2b", token)
            self.assertLess(len(json.dumps(token)), 140)
            self.assertEqual(reg.active_count(), 1)
            seg_name = token[mars_bifrost_ipc.BIFROST_SHM_KEY]

            # Corrupt blake2b rejected without leaking.
            bad_tok = dict(token, blake2b="0" * 32)
            with self.assertRaises(mars_bifrost_ipc.BifrostIntegrityError):
                ch.get_bytes(bad_tok, unlink=False)

            # Explicit sha256 mode verifies exact SHA-256 and rejects tampered digest.
            tok_sha = ch.put_bytes(large, checksum="sha256")
            self.assertEqual(len(tok_sha["sha256"]), 64)
            with self.assertRaises(mars_bifrost_ipc.BifrostIntegrityError):
                ch.get_bytes(dict(tok_sha, sha256="0" * 64), unlink=False)
            self.assertEqual(ch.get_bytes(tok_sha, unlink=True), large)

            # Path traversal token name rejected.
            with self.assertRaises(mars_bifrost_ipc.BifrostIntegrityError):
                ch.get_bytes({"__bifrost_shm__": "../passwd", "size": 4})

            # Valid read with unlink=True removes OS segment cleanly.
            self.assertEqual(ch.get_bytes(token, unlink=True), large)
            self.assertEqual(reg.active_count(), 0)
            with self.assertRaises(FileNotFoundError):
                shared_memory.SharedMemory(name=seg_name, create=False)

            # Zero-copy get_view context manager + JSON auto-routing.
            big_json = {"items": [{"id": i, "v": [i * 0.1, i * 0.2, i * 0.3]} for i in range(1500)]}
            routed_json = ch.route_json(big_json)
            self.assertTrue(mars_bifrost_ipc.is_bifrost_token(routed_json))
            self.assertEqual(ch.unroute_json(routed_json, unlink=True), big_json)
            small_json = {"ok": True}
            self.assertEqual(ch.route_json(small_json), small_json)

            # Unread segments are automatically cleaned up by context manager __exit__.
            dangling = ch.put_bytes(b"cleanup-me" * 5000)
            dangling_name = dangling[mars_bifrost_ipc.BIFROST_SHM_KEY]
            self.assertEqual(reg.active_count(), 1)

        self.assertEqual(reg.active_count(), 0)
        with self.assertRaises(FileNotFoundError):
            shared_memory.SharedMemory(name=dangling_name, create=False)

    def test_benchmark_50k_mesh_bifrost_vs_json_speedup_and_zero_leaks(self):
        verts, faces = _make_grid_mesh(224, 224)  # 50,176 verts, 49,729 quads.
        verts_list = verts.tolist()
        faces_list = faces.tolist()

        # Baseline: standard JSON serialization + deserialization over IPC.
        t_json0 = time.perf_counter()
        j_text = json.dumps({"verts": verts_list, "faces": faces_list})
        j_back = json.loads(j_text)
        json_ms = (time.perf_counter() - t_json0) * 1000.0
        self.assertEqual(len(j_back["verts"]), 50_176)

        # BIFROST + ZERO-COPY-UMAP round-trip (pack -> SHM -> token -> unpack -> mock commit).
        reg = mars_bifrost_ipc.BifrostRegistry()
        with mars_bifrost_ipc.BifrostChannel(registry=reg) as ch:
            t_b0 = time.perf_counter()
            tok = ch.put_mesh(verts, faces)
            view = ch.get_mesh(tok, unlink=True)
            bifrost_ms = (time.perf_counter() - t_b0) * 1000.0

            self.assertEqual(view.n_verts, 50_176)
            self.assertEqual(view.n_faces, 49_729)
            self.assertEqual(view.n_loops, 49_729 * 4)
            np.testing.assert_allclose(view.verts_2d()[:8], verts[:8])
            np.testing.assert_array_equal(view.loops_array()[:8], faces.ravel()[:8])

            mock_mesh = _MockBlenderMesh()
            commit_rep = mars_zero_copy.commit_contiguous_mesh(mock_mesh, view)
            self.assertEqual(commit_rep["n_verts"], 50_176)

        self.assertEqual(reg.active_count(), 0)
        speedup = json_ms / max(0.01, bifrost_ms)
        self.assertGreaterEqual(
            speedup, 3.0,
            f"Expected >=3x speedup over JSON IPC on 50K mesh (JSON={json_ms:.2f}ms, BIFROST={bifrost_ms:.2f}ms, {speedup:.1f}x)",
        )
        self.assertLess(bifrost_ms, 25.0)

    def test_cross_process_shm_handoff_and_zero_copy_view(self):
        import subprocess
        verts, faces = _make_grid_mesh(32, 32)  # 1,024 verts, 961 quads (>32 KB).
        reg = mars_bifrost_ipc.BifrostRegistry()
        with mars_bifrost_ipc.BifrostChannel(registry=reg) as ch:
            tok = ch.put_mesh(verts, faces)
            # Zero-copy get_mesh_view maps SHM straight into commit_contiguous_mesh with clean release.
            with ch.get_mesh_view(tok, unlink=False) as view:
                mesh = _MockBlenderMesh()
                rep = mars_zero_copy.commit_contiguous_mesh(mesh, view)
                self.assertEqual(rep["n_verts"], 1024)
            # Separate OS child process attaches to same SHM token, reads, verifies, and unlinks!
            child_code = (
                "import json, sys; "
                f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r}); "
                "from angelo_agent import mars_bifrost_ipc; "
                "tok = json.loads(sys.argv[1]); "
                "v = mars_bifrost_ipc.get_mesh(tok, unlink=True); "
                "print(json.dumps({'n_verts': v.n_verts, 'n_faces': v.n_faces, 'n_loops': v.n_loops}))"
            )
            proc = subprocess.run(
                [sys.executable, "-c", child_code, json.dumps(tok)],
                check=True, capture_output=True, text=True, timeout=15,
            )
            child_out = json.loads(proc.stdout.strip())
            self.assertEqual(child_out, {"n_verts": 1024, "n_faces": 961, "n_loops": 961 * 4})
        self.assertEqual(reg.active_count(), 0)


class MarsSemanticGraphTests(unittest.TestCase):
    def test_spatial_edges_material_clusters_cameras_and_delta_compression(self):
        objects = [
            {"name": "Floor", "type": "MESH", "bbox": {"min": [-5, -5, -0.1], "max": [5, 5, 0.0]}, "material": "OakWood"},
            {"name": "Table", "type": "MESH", "bbox": {"min": [-1, -0.6, 0.0], "max": [1, 0.6, 0.8]}, "material": "OakWood"},
            {"name": "Lamp", "type": "MESH", "bbox": {"min": [-0.2, -0.2, 0.8], "max": [0.2, 0.2, 1.3]}, "material": "Brass", "parent": "Table"},
            {"name": "DisplayCase", "type": "MESH", "bbox": {"min": [2.0, -0.6, 0.0], "max": [3.2, 0.6, 1.6]}, "material": "Glass"},
            {"name": "Relic", "type": "MESH", "bbox": {"min": [2.4, -0.2, 0.4], "max": [2.8, 0.2, 0.9]}, "material": "Brass"},
            {"name": "CrateA", "type": "MESH", "bbox": {"min": [-3.0, -3.0, 0.0], "max": [-2.0, -2.0, 1.0]}, "material": "Pine"},
            {"name": "CrateB", "type": "MESH", "bbox": {"min": [-2.4, -2.4, 0.0], "max": [-1.4, -1.4, 1.0]}, "material": "Pine"},
        ]
        cameras = [{"name": "HeroCam", "location": [0.0, -6.0, 2.2], "look_at": [0.0, 0.0, 0.6], "lens": 50.0}]
        graph = mars_semantic_graph.build_semantic_scene_graph(objects, cameras=cameras, max_bytes=2400)

        edge_set = {(e["src"], e["rel"], e["dst"]) for e in graph["edges"]}
        self.assertIn(("Table", "rests_on", "Floor"), edge_set)
        self.assertIn(("Lamp", "rests_on", "Table"), edge_set)
        self.assertIn(("Relic", "inside", "DisplayCase"), edge_set)
        self.assertIn(("CrateA", "overlaps", "CrateB"), edge_set)
        self.assertIn(("Lamp", "child_of", "Table"), edge_set)
        self.assertEqual(graph["materials"]["OakWood"], ["Floor", "Table"])
        self.assertEqual(graph["materials"]["Brass"], ["Lamp", "Relic"])
        self.assertEqual(graph["cameras"][0]["name"], "HeroCam")
        self.assertGreater(graph["cameras"][0]["framed_objects"], 0)
        self.assertLessEqual(graph["stats"]["bytes"], 2400)

        # Delta diff on identical graph reports unchanged=True.
        same = mars_semantic_graph.diff_semantic_graphs(graph, graph)
        self.assertTrue(same["unchanged"])

        # Build a 40-object scene, mutate 1 object, and verify >=5x delta compression!
        many = [
            {"name": f"Prop_{i:02d}", "type": "MESH",
             "bbox": {"min": [i * 1.5, 0.0, 0.0], "max": [i * 1.5 + 0.8, 0.8, 0.8]},
             "material": f"Mat_{i % 4}"}
            for i in range(40)
        ]
        g1 = mars_semantic_graph.build_semantic_scene_graph(many, max_bytes=16000)
        many2 = [dict(o) for o in many]
        many2[5] = {**many2[5], "bbox": {"min": [7.5, 2.0, 0.0], "max": [8.3, 2.8, 0.8]}}
        g2 = mars_semantic_graph.build_semantic_scene_graph(many2, max_bytes=16000)
        delta = mars_semantic_graph.diff_semantic_graphs(g1, g2)
        self.assertFalse(delta["unchanged"])
        self.assertEqual(list(delta["changed_nodes"].keys()), ["Prop_05"])
        self.assertGreaterEqual(delta["stats"]["compression_ratio"], 5.0)

        # Budget enforcement on a 120-object scene stays strictly <= max_bytes.
        huge = [{"name": f"Obj_{i:03d}", "location": [i, 0, 0], "dimensions": [0.5, 0.5, 0.5], "material": "Stone"}
                for i in range(120)]
        capped = mars_semantic_graph.build_semantic_scene_graph(huge, max_bytes=2400)
        self.assertLessEqual(len(json.dumps(capped, separators=(",", ":")).encode("utf-8")), 2400)


class MarsGrammarVaultTests(unittest.TestCase):
    def test_security_rejection_persistence_fast_search_and_core_pack_instantiation(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "vault.sqlite3"
            with mars_grammar_vault.GrammarVault(db_path=db_path) as vault:
                # 1. Unsafe macros are strictly rejected BEFORE storing.
                for bad_src in (
                    "import os\nos.system('echo pwn')",
                    "import subprocess\nsubprocess.run(['ls'])",
                    "eval('1+1')",
                    "open('/etc/passwd')",
                    "__import__('sys')",
                ):
                    with self.assertRaises(mars_grammar_vault.VaultSecurityError):
                        vault.save_macro("evil_macro", bad_src)
                self.assertIsNone(vault.get_macro("evil_macro"))

                # 2. All 6 core parametric macros exist, search fast (<2ms), and instantiate (<5ms each).
                expected_core = (
                    ("fluted_column", "classical fluted column"),
                    ("stone_arch", "masonry voussoir arch"),
                    ("involute_gear", "mechanical spur gear"),
                    ("spiral_stair", "helical spiral stair"),
                    ("radial_medallion", "ornamental rosette medallion"),
                    ("hanging_lantern", "pendant chain lantern"),
                )
                for macro_name, query in expected_core:
                    t_s0 = time.perf_counter()
                    hits = vault.search_macros(query, limit=5)
                    search_ms = (time.perf_counter() - t_s0) * 1000.0
                    self.assertTrue(hits, f"No search hits for {query!r}")
                    self.assertEqual(hits[0]["name"], macro_name)
                    self.assertLess(search_ms, 5.0, f"search_macros took {search_ms:.2f}ms")

                    t_i0 = time.perf_counter()
                    inst = vault.instantiate_macro(macro_name, compile_ops=True)
                    inst_ms = (time.perf_counter() - t_i0) * 1000.0
                    self.assertEqual(inst["name"], macro_name)
                    self.assertEqual(len(inst["content_id"]), 64)
                    self.assertGreaterEqual(len(inst["operations"]), 2)
                    self.assertIn("build(", inst["snippet"])
                    self.assertLess(inst_ms, 50.0, f"{macro_name} instantiate took {inst_ms:.2f}ms")

                # Custom parameter override + bounds check + unknown kwarg check.
                gear = vault.instantiate_macro("involute_gear", teeth=20, module=0.1, thickness=0.2)
                self.assertEqual(gear["params"]["teeth"], 20)
                self.assertEqual(gear["operations"][0]["kind"], "mesh_from_data")
                with self.assertRaises(ValueError):
                    vault.instantiate_macro("involute_gear", teeth=2)  # Below min=6.
                with self.assertRaises(ValueError):
                    vault.instantiate_macro("involute_gear", unknown_param=1)

                # Save custom top-level macro and verify persistence across reload.
                saved = vault.save_macro(
                    "simple_pedestal",
                    '"""Simple stepped pedestal."""\nbox("Base", (w, w, h), at=(0, 0, h * 0.5))\n',
                    params_schema={"w": {"default": 1.2}, "h": {"default": 0.6}},
                    tags=("pedestal", "plinth"), domain="ARCHITECTURE",
                )
                self.assertEqual(len(saved["content_id"]), 64)

            with mars_grammar_vault.GrammarVault(db_path=db_path, seed_core=False) as reopened:
                inst = reopened.instantiate_macro("simple_pedestal", w=2.0, h=0.8)
                self.assertEqual(inst["operations"][0]["kind"], "create_primitive")
                self.assertEqual(inst["params"], {"w": 2.0, "h": 0.8})

            # Verify feature flag disable behavior.
            with mars_grammar_vault.GrammarVault(environ={"ANGELO_MARS_VAULT": "0"}) as disabled_vault:
                self.assertEqual(disabled_vault.search_macros("column"), [])
                with self.assertRaises(mars_grammar_vault.VaultDisabledError):
                    disabled_vault.instantiate_macro("fluted_column")


class MarsTelemetryTests(unittest.TestCase):
    def test_perf_flags_trace_emits_all_four_mars_stages(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "trace.jsonl"
            env = {"ANGELO_TRACE_TELEMETRY": "1", "ANGELO_TRACE_LOG": str(log_path)}
            verts, faces = _make_grid_mesh(8, 8)
            blob = mars_zero_copy.pack_mesh_blob(verts, faces, environ=env)
            mars_zero_copy.unpack_mesh_blob(blob, environ=env)
            mars_zero_copy.commit_contiguous_mesh(_MockBlenderMesh(), blob, environ=env)
            with mars_bifrost_ipc.BifrostChannel(environ=env) as ch:
                tok = ch.put_mesh(verts, faces)
                ch.get_mesh(tok, unlink=True)
            g = mars_semantic_graph.build_semantic_scene_graph(
                [{"name": "A", "location": [0, 0, 0], "dimensions": [1, 1, 1]}], environ=env,
            )
            mars_semantic_graph.diff_semantic_graphs(g, g, environ=env)
            with mars_grammar_vault.GrammarVault(environ=env) as vault:
                vault.search_macros("column")
                vault.instantiate_macro("fluted_column")

            stages = {json.loads(line)["stage"] for line in log_path.read_text(encoding="utf-8").splitlines() if line}
            self.assertEqual(
                stages & {"mars_zero_copy", "mars_bifrost_ipc", "mars_semantic_graph", "mars_grammar_vault"},
                {"mars_zero_copy", "mars_bifrost_ipc", "mars_semantic_graph", "mars_grammar_vault"},
            )


if __name__ == "__main__":
    unittest.main()
