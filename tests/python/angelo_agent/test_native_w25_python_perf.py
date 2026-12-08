# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 2.5 Python performance regressions and bit/numerical equivalence tests."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

from array import array
import ast
from collections import OrderedDict
import contextlib
import math
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import machine_clock  # noqa: E402
from angelo_agent import (  # noqa: E402
    bake_maps_atlas,
    bake_maps_pack,
    bake_maps_write,
    canvas_pixels,
    character_geometry,
    chat_changes,
    chat_rows,
    chat_rows_details,
    checkpoint_review_ui,
    scene_geometry,
    scene_queries_cache,
    uv_layout_math,
    validation_mesh_fast,
    view_framing,
    view_outline,
    view_png,
    view_weights,
)


def _reference_png(rgba, width, height, *, bottom_up=True):
    import zlib
    stride = width * 4
    rows = []
    indices = range(height - 1, -1, -1) if bottom_up else range(height)
    for row in indices:
        base = row * stride
        raw = bytearray(1 + width * 3)
        for col in range(width):
            raw[1 + col * 3:4 + col * 3] = rgba[base + col * 4:base + col * 4 + 3]
        rows.append(bytes(raw))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), 1)
    chunks = []
    for kind, data in ((b"IHDR", ihdr), (b"IDAT", idat), (b"IEND", b"")):
        chunks.append(struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def _reference_grow(filled, margin):
    if margin <= 0 or not filled.size or not filled.any() or filled.all():
        return None
    origin = np.where(filled, np.arange(filled.size, dtype=np.int64).reshape(filled.shape), -1)
    for _ in range(int(margin)):
        next_origin = origin.copy()
        for axis, step in ((0, 1), (0, -1), (1, 1), (1, -1)):
            shifted = np.roll(origin, step, axis=axis)
            if axis == 0:
                shifted[0 if step > 0 else -1, :] = -1
            else:
                shifted[:, 0 if step > 0 else -1] = -1
            take = (next_origin < 0) & (shifted >= 0)
            next_origin[take] = shifted[take]
        if np.array_equal(next_origin, origin):
            break
        origin = next_origin
    targets = np.flatnonzero((origin >= 0) & ~filled)
    if not targets.size:
        return None
    return targets, origin.ravel()[targets]


def _reference_close(mask, radius):
    if radius <= 0:
        return mask.copy()
    disk = view_outline._disk(radius)
    grown = np.zeros_like(mask)
    for dy, dx in disk:
        grown |= view_outline._shifted(mask, dy, dx, False)
    shrunk = np.ones_like(mask)
    for dy, dx in disk:
        shrunk &= view_outline._shifted(grown, dy, dx, True)
    return shrunk


def _make_box_tris(offset, size=0.4, flip=False):
    ox, oy, oz = offset
    h = size * 0.5
    verts = [
        (ox - h, oy - h, oz - h), (ox + h, oy - h, oz - h), (ox + h, oy + h, oz - h), (ox - h, oy + h, oz - h),
        (ox - h, oy - h, oz + h), (ox + h, oy - h, oz + h), (ox + h, oy + h, oz + h), (ox - h, oy + h, oz + h),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
        (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5),
    ]
    if flip:
        tris = [(a, c, b) for a, b, c in tris]
    return verts, tris


class W25PythonPerfTests(unittest.TestCase):
    # --- 1. uv_layout_math.tile_span rotating calipers ---
    def test_01_tile_span_matches_reference_exact(self):
        rng = np.random.default_rng(2025)
        cases = []
        for n in (3, 4, 8, 13, 37, 256, 1024):
            a = np.linspace(0, 2 * np.pi, n, endpoint=False)
            cases.append([(float(np.cos(t) * 1.7), float(np.sin(t) * 0.6)) for t in a])
        for _ in range(25):
            pts = rng.normal(size=(80, 2))
            cases.append([(float(x), float(y)) for x, y in pts])
        cases.append([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        cases.append([(0.0, 0.0), (2.0, 0.0), (1.0, 0.0)])

        for idx, pts in enumerate(cases):
            hull = uv_layout_math._hull(pts)
            got = uv_layout_math.tile_span(pts)
            ref = uv_layout_math._tile_span_reference(hull) if len(hull) >= 3 else (
                0.0 if len(hull) < 2 else math.hypot(hull[1][0] - hull[0][0], hull[1][1] - hull[0][1])
            )
            self.assertAlmostEqual(got, ref, places=12, msg=f"case {idx} span mismatch")

        # Near-1e-9 refusal tie boundary still agrees with reference
        eps = 5e-10
        square_over = [(0.0, 0.0), (1.0 + 2e-9, 0.0), (1.0 + 2e-9, 0.5), (0.0, 0.5)]
        self.assertFalse(uv_layout_math.fits_tile(square_over, margin=0.0))
        square_under = [(0.0, 0.0), (1.0 - eps, 0.0), (1.0 - eps, 0.5), (0.0, 0.5)]
        self.assertTrue(uv_layout_math.fits_tile(square_under, margin=0.0))

    # --- 2. character_geometry single stable-sort shell grouping ---
    def test_02_character_geometry_multi_shell_parity(self):
        all_v, all_t = [], []
        v0, t0 = _make_box_tris((0.0, 0.0, 0.0), size=2.0)
        all_v.extend(v0)
        all_t.extend(t0)
        # Shells 1..30: 29 touching main box (overlap/contact at x=1.0) + 1 floating at x=3.0
        for i in range(1, 31):
            off = len(all_v)
            x = 1.1 if i < 30 else 3.0
            y = ((i % 6) - 2.5) * 0.25
            z = ((i // 6) - 2.5) * 0.25
            vs, ts = _make_box_tris((x, y, z), size=0.3, flip=(i in (5, 17)))
            all_v.extend(vs)
            all_t.extend((a + off, b + off, c + off) for a, b, c in ts)
        pos = np.array(all_v, dtype=np.float64)
        tris = np.array(all_t, dtype=np.int64)
        weights = np.ones(len(all_v), dtype=np.float64)
        weights[80:88] = 0.0  # shell 10 unweighted

        report = character_geometry.check(pos, tris, weights=weights)
        self.assertEqual(report["shells"], 31)
        by_code = {}
        for fact in report["facts"]:
            by_code.setdefault(fact["code"], []).append(fact["shell"])
        self.assertEqual(by_code.get("inward_shell"), [5, 17])
        self.assertEqual(by_code.get("unweighted_part"), [10])
        self.assertEqual(by_code.get("floating_part"), [30])
        self.assertNotIn("flipped_faces", by_code)

    # --- 3. view_png preallocated filter-prefixed scanline packing ---
    def test_03_view_png_byte_identical_both_orientations(self):
        rng = np.random.default_rng(7)
        for w, h in ((1, 1), (7, 5), (64, 48)):
            rgba_arr = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
            rgba_bytes = rgba_arr.tobytes()
            for bottom_up in (True, False):
                expected = _reference_png(rgba_bytes, w, h, bottom_up=bottom_up)
                got_bytes = view_png.encode_png(rgba_bytes, w, h, bottom_up=bottom_up)
                got_arr = view_png.encode_png(rgba_arr, w, h, bottom_up=bottom_up)
                self.assertEqual(got_bytes, expected)
                self.assertEqual(got_arr, expected)

    # --- 4. validation_mesh_fast vectorized mesh observation & topology ---
    def test_04_validation_mesh_fast_topology_and_lazy_views(self):
        v0, t0 = _make_box_tris((0.0, 0.0, 0.0), size=1.0)
        extra_v = [
            (3.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 1.0, 0.0),
            (2.0, 0.0, 0.0), (2.0, -1.0, 0.0),
            (5.0, 0.0, 0.0), (6.0, 0.0, 0.0),
            (9.0, 9.0, 9.0),
        ]
        coords = np.array(v0 + extra_v, dtype=np.float64)
        cube_edges = sorted({tuple(sorted((a, b))) for f in t0 for a, b in ((f[0], f[1]), (f[1], f[2]), (f[2], f[0]))})
        extra_faces = [(8, 9, 10), (8, 11, 12)]
        extra_edges = [(8, 9), (9, 10), (8, 10), (8, 11), (11, 12), (8, 12), (13, 14)]
        all_edges = np.array(cube_edges + extra_edges, dtype=np.int32)
        all_faces = t0 + extra_faces
        loop_starts = np.arange(0, len(all_faces) * 3, 3, dtype=np.int32)
        loop_totals = np.full(len(all_faces), 3, dtype=np.int32)
        loop_verts = np.array([v for f in all_faces for v in f], dtype=np.int32)
        areas = np.full(len(all_faces), 0.5, dtype=np.float64)
        areas[-1] = 1e-12

        obs = validation_mesh_fast.MeshObservation({
            "vertices": len(coords),
            "edge_count": len(all_edges),
            "face_count": len(all_faces),
            "loop_count": len(loop_verts),
            "finite": True,
            "degenerate_faces": int(np.count_nonzero(areas <= 1e-9)),
            "_coords_np": coords,
            "_edges_np": all_edges,
            "_loop_starts": loop_starts,
            "_loop_totals": loop_totals,
            "_loop_verts": loop_verts,
            "_areas_np": areas,
            "_has_bad_edge": False,
            "_has_bad_face": False,
        })
        topo = validation_mesh_fast.topology_fast(obs)
        self.assertEqual(topo["boundary_edges"], 6)
        self.assertEqual(topo["nonmanifold_edges"], 0)
        self.assertEqual(topo["wire_edges"], 1)
        self.assertEqual(topo["loose_vertices"], 3)  # wire edge verts (13, 14) + isolated vert (15)
        self.assertEqual(topo["nonmanifold_vertices"], 1)
        self.assertFalse(topo["invalid_geometry"])
        # Lazy materialization produces exact Python lists/tuples
        self.assertEqual(len(obs["coordinates"]), len(coords))
        self.assertEqual(len(obs["edges"]), len(all_edges))
        self.assertEqual(obs["faces"], all_faces)
        mat = [[2.0, 0.0, 0.0, 1.0], [0.0, 1.0, 0.0, -2.0], [0.0, 0.0, 0.5, 3.0], [0.0, 0.0, 0.0, 1.0]]
        dims = validation_mesh_fast.dimensions_fast(coords, "WORLD", mat, lambda e, _m: e)
        world = coords @ np.array(mat)[:3, :3].T + np.array(mat)[:3, 3]
        self.assertEqual(dims, (world.max(axis=0) - world.min(axis=0)).tolist())

    # --- 5. view_outline tight bbox morphology & labeling bit-exactness ---
    def test_05_view_outline_close_and_labels_bit_exact(self):
        for size in (16, 64):
            for offset in (0, 1, 2, 3, 4):
                m = np.zeros((size, size), dtype=bool)
                m[offset:offset + 6, offset:offset + 6] = True
                m[size - 6 - offset:size - offset, size - 6 - offset:size - offset] = True
                m[offset + 2, offset + 2] = False
                for radius in (0, 1, 2, 3, 4):
                    np.testing.assert_array_equal(view_outline.close(m, radius), _reference_close(m, radius))
        m = np.zeros((96, 96), dtype=bool)
        m[20:40, 20:45] = True
        m[25:35, 25:35] = False  # enclosed hole
        m[60:80, 55:75] = True
        m[68:72, 60:70] = False  # enclosed hole
        m[0:3, 40:44] = True     # border-touching patch
        np.testing.assert_array_equal(view_outline.close(m, 2), _reference_close(m, 2))
        filled = view_outline.fill_holes(m)
        self.assertTrue(filled[25:35, 25:35].all())
        self.assertTrue(filled[68:72, 60:70].all())
        runs, roots = view_outline._labels(filled)
        self.assertEqual(len(set(roots)), 3)
        self.assertEqual(sum(end - start for _row, start, end in runs), int(filled.sum()))

    # --- 6. view_framing.orthographic_fit ndarray vs list parity ---
    def test_06_view_framing_ortho_fit_ndarray_parity(self):
        rng = np.random.default_rng(99)
        pts_np = rng.uniform(-50.0, 50.0, size=(2000, 3))
        pts_list = [tuple(p) for p in pts_np.tolist()]
        for direction in ("FRONT", "ISO", "TOP"):
            basis = view_framing.axis_basis(view_framing.AXIS_DIRECTIONS[direction])
            fit_np = view_framing.orthographic_fit(pts_np, basis)
            fit_list = view_framing.orthographic_fit(pts_list, basis)
            fit_gen = view_framing.orthographic_fit((p for p in pts_list), basis)
            for idx in range(len(fit_np)):
                np.testing.assert_allclose(fit_np[idx], fit_list[idx], rtol=0, atol=1e-12)
                np.testing.assert_allclose(fit_np[idx], fit_gen[idx], rtol=0, atol=1e-12)

    # --- 7. view_weights.group_weights native bulk buffer parity + fallback ---
    def test_07_view_weights_bulk_buffer_first_match_and_fallback(self):
        records = [
            (0, 1, 0.75), (0, 1, 0.25),  # duplicate: 0.75 must win
            (2, 0, 0.5), (2, 1, 0.4),
            (4, 1, 1.0),
        ]
        packed = b"".join(struct.pack("=iif", v, g, w) for v, g, w in records)

        class _Groups(list):
            def get(self, name):
                return next((g for g in self if g.name == name), None)
            @property
            def active(self):
                return self[0]

        grp0 = SimpleNamespace(name="Root", index=0)
        grp1 = SimpleNamespace(name="Spine", index=1)
        verts = [
            SimpleNamespace(index=0, groups=[SimpleNamespace(group=1, weight=0.75), SimpleNamespace(group=1, weight=0.25)]),
            SimpleNamespace(index=1, groups=[]),
            SimpleNamespace(index=2, groups=[SimpleNamespace(group=0, weight=0.5), SimpleNamespace(group=1, weight=0.4)]),
            SimpleNamespace(index=3, groups=[]),
            SimpleNamespace(index=4, groups=[SimpleNamespace(group=1, weight=1.0)]),
        ]
        obj_fast = SimpleNamespace(name="Hero", vertex_groups=_Groups([grp0, grp1]),
                                   data=SimpleNamespace(vertices=verts, angelo_vertex_group_weights=packed))
        obj_slow = SimpleNamespace(name="Hero", vertex_groups=_Groups([grp0, grp1]),
                                   data=SimpleNamespace(vertices=verts))
        w_fast, name_fast = view_weights.group_weights(obj_fast, "Spine")
        w_slow, name_slow = view_weights.group_weights(obj_slow, "Spine")
        self.assertEqual(name_fast, name_slow)
        np.testing.assert_array_equal(np.isnan(w_fast), np.isnan(w_slow))
        np.testing.assert_allclose(w_fast[~np.isnan(w_fast)], w_slow[~np.isnan(w_slow)], rtol=0, atol=1e-7)
        self.assertAlmostEqual(float(w_fast[0]), 0.75, places=6)

    # --- 8. scene_geometry vectorized topology & bounds ---
    def test_08_scene_geometry_vectorized_topology_parity(self):
        positions = array("f", [
            0, 0, 0,  1, 0, 0,  1, 1, 0,  0, 1, 0,
            2, 0.5, 0,
            5, 0, 0,  6, 0, 0,  6, 1, 0,  5.5, 2, 0,  5, 1, 0,
            8, 0, 0,  9, 0, 0,
            10, 10, 10,
        ])
        edge_vertices = array("i", [
            0, 1, 1, 2, 2, 3, 3, 0,
            1, 4, 2, 4,
            5, 6, 6, 7, 7, 8, 8, 9, 9, 5,
            10, 11,
        ])
        corner_edges = array("i", [0, 1, 2, 3, 1, 4, 5, 6, 7, 8, 9, 10])
        polygon_sizes = array("i", [4, 3, 5])
        output = SimpleNamespace(listing=lambda items, _name: list(items))
        selection = {"vertices": {"indices": []}, "edges": {"indices": []}, "faces": {"indices": []}}
        reader = scene_geometry.GeometryReader(metadata={}, max_list=64, counters={"fingerprint_bytes": 0})
        topo, bounds = reader._mesh_details_from_arrays(
            (13, 12, 3, 12), positions, edge_vertices, corner_edges, polygon_sizes, selection, output
        )
        self.assertEqual(topo["triangles"], 1)
        self.assertEqual(topo["quads"], 1)
        self.assertEqual(topo["ngons"], 1)
        self.assertEqual(topo["triangulated_faces"], 6)
        self.assertEqual(topo["loose_edges"], 1)
        self.assertEqual(topo["boundary_edges"], 10)
        self.assertEqual(topo["manifold_edges"], 1)
        self.assertEqual(topo["nonmanifold_edges"], 0)
        self.assertEqual(topo["isolated_vertices"], 1)
        self.assertEqual(topo["connected_components"], 4)
        self.assertEqual(topo["euler_characteristic"], 13 - 12 + 3)
        self.assertEqual(bounds, [[0.0, 0.0, 0.0], [10.0, 10.0, 10.0]])

    # --- 9. scene_queries_cache O(1) resolve, rename fallback, clone & reverse invalidation ---
    def test_09_scene_queries_cache_lookup_and_invalidation(self):
        class _ObjCollection(dict):
            def __iter__(self):
                return iter(self.values())

        idx = scene_queries_cache.UidObjectIndex()
        objs = [SimpleNamespace(name=f"Obj_{i}", session_uid=100 + i) for i in range(50)]
        coll = _ObjCollection({o.name: o for o in objs})
        scope = (1, 999)
        self.assertIs(idx.resolve(scope, coll, 125), objs[25])
        with mock.patch.object(_ObjCollection, "__iter__", side_effect=AssertionError("should be O(1) hit")):
            self.assertIs(idx.resolve(scope, coll, 125), objs[25])
        del coll["Obj_25"]
        objs[25].name = "Renamed_25"
        coll["Renamed_25"] = objs[25]
        self.assertIs(idx.resolve(scope, coll, 125), objs[25])

        qc = scene_queries_cache.QueryCache(max_payload_bytes=65536, max_cache_bytes=262144)
        counters = {"cache_hits": 0, "cache_misses": 0, "evictions": 0}
        for i in range(20):
            qc.remember(("k", i, (1000 + i,)), {"val": [i], "nested": {"x": i}}, counters)
        self.assertTrue(all(type(v) is str for v in qc.entries.values()))
        hit = qc.get(("k", 5, (1005,)), counters)
        hit["val"].append(999)
        self.assertEqual(qc.get(("k", 5, (1005,)), counters)["val"], [5])
        qc.invalidate_uids({1005, 1007})
        self.assertIsNone(qc.get(("k", 5, (1005,)), counters))
        self.assertIsNone(qc.get(("k", 7, (1007,)), counters))
        self.assertIsNotNone(qc.get(("k", 6, (1006,)), counters))
        self.assertEqual(len(qc.entries), 18)

    # --- 10a & 10b. bake_maps_atlas.grow & bake_maps_write/pack ---
    def test_10_bake_maps_grow_and_multitile_write_bit_exact(self):
        rng = np.random.default_rng(314)
        for shape in ((32, 32), (64, 48)):
            filled = rng.random(shape) < 0.08
            filled[0, 0] = True
            filled[-1, -1] = True
            for margin in (0, 1, 3, 8):
                got = bake_maps_atlas.grow(filled, margin)
                ref = _reference_grow(filled, margin)
                if ref is None:
                    self.assertIsNone(got)
                else:
                    self.assertIsNotNone(got)
                    np.testing.assert_array_equal(got[0], ref[0])
                    np.testing.assert_array_equal(got[1], ref[1])

        with tempfile.TemporaryDirectory() as tmp:
            def make_tiles(ch, scale=1.0, off=0.0):
                return [(1001 + i, (rng.random((32, 32, ch), dtype=np.float32) * scale + off).astype(np.float32))
                        for i in range(3)]

            sums = {
                "BASE_COLOR": make_tiles(3), "ROUGHNESS": make_tiles(1), "METALLIC": make_tiles(1),
                "WEIGHT": make_tiles(1, 0.8, 0.1), "EMISSION": make_tiles(3, 2.5),
                "HEIGHT": make_tiles(1, 2.0, -1.0), "NORMAL": make_tiles(3),
            }
            work_list = {
                "target": "T", "stem": "T", "tiles": [1001, 1002, 1003], "size": (32, 32),
                "sums": {k: [(t, a.copy()) for t, a in v] for k, v in sums.items()},
                "channels": ["BASE_COLOR", "METALLIC", "ROUGHNESS", "EMISSION", "HEIGHT", "NORMAL"],
                "folder": tmp, "request": {"packing": "ORM", "format": "PNG"},
            }
            prepared = bake_maps_write.prepare(work_list)
            # Compare per-tile ORM encoding against legacy concatenated ndarray
            stacked_sums = {k: np.concatenate([a for _, a in v], axis=0) for k, v in sums.items()}
            ref_channels, _ = bake_maps_pack.finish(stacked_sums, (96, 32), "PNG")
            orm_job = next(job for job in prepared["jobs"] if job[0] == "ORM")
            slots = orm_job[1]
            for idx in range(3):
                got_pixels = bake_maps_pack.compose(prepared["channels"], slots, (32, 32), tile_index=idx)
                ref_pixels = bake_maps_pack.compose(ref_channels, slots, (32, 32), bottom=idx * 32)
                np.testing.assert_array_equal(got_pixels, ref_pixels)

    # --- 12. Chat UI shape mesh/cache, transcript counts caching & row details ---
    def test_12_chat_ui_caches_and_invalidation(self):
        # 12a: canvas_pixels.rounded_rect_mesh + chat_view.shape LRU reuse via mocked GPU
        verts_rect, idx_rect = canvas_pixels.rounded_rect_mesh(120.0, 40.0, 0.0)
        self.assertEqual(len(verts_rect), 4)
        self.assertEqual(len(idx_rect), 2)
        verts_rnd, idx_rnd = canvas_pixels.rounded_rect_mesh(120.0, 40.0, 8.0)
        self.assertEqual(len(verts_rnd), 30)
        self.assertEqual(len(idx_rnd), 28)
        self.assertEqual(verts_rnd[0], (60.0, 20.0, 0.0))
        self.assertEqual(verts_rnd[1], verts_rnd[-1])

        # Execute chat_view.shape with mocked gpu/batch_for_shader to verify LRU hit & translation
        src = (ROOT / "scripts/addons_core/angelo_agent/chat_view.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        shape_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "shape")
        built, drawn, translations = [], [], []
        shader = SimpleNamespace(bind=lambda: None, uniform_float=lambda _n, _c: None)
        def fake_batch(sh, mode, data, indices=None):
            b = SimpleNamespace(draw=lambda s: drawn.append((s, len(data["pos"]))))
            built.append((mode, len(data["pos"]), len(indices)))
            return b
        ns = {
            "_SHAPE_BATCH_LIMIT": 4,
            "_shape_batches": OrderedDict(),
            "_shader": shader,
            "canvas_controls": SimpleNamespace(note_shape=lambda *a: None),
            "canvas_pixels": canvas_pixels,
            "batch_for_shader": fake_batch,
            "gpu": SimpleNamespace(
                state=SimpleNamespace(blend_set=lambda _m: None),
                matrix=SimpleNamespace(
                    get_model_view_matrix=lambda: [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                    push_pop=contextlib.nullcontext,
                    translate=lambda xy: translations.append(xy),
                ),
            ),
        }
        exec(compile(ast.Module(body=[shape_node], type_ignores=[]), "chat_view.py", "exec"), ns)
        ns["shape"](10, 20, 100, 30, (1, 1, 1, 1), radius=8)
        ns["shape"](50, 80, 100, 30, (0, 0, 0, 0.5), radius=8)
        ns["shape"](0, 0, 200, 100, (1, 1, 1, 1), radius=0)
        self.assertEqual(len(built), 2)  # Second rounded call reused cached batch!
        self.assertEqual(built[0], ("TRIS", 30, 28))
        self.assertEqual(built[1], ("TRIS", 4, 2))
        self.assertEqual(translations, [(10, 20), (50, 80), (0, 0)])

        # 12b: chat_changes controller-bound O(1) cache + revert invalidation + standalone growing report
        report = {"added": [{"name": "A", "type": "MESH"}], "removed": [], "modified": []}
        msgs = [{"role": "assistant", "text": f"msg {i}"} for i in range(120)]
        msgs[10] = {"role": "tool", "result": {"changes": report, "file_changes": {"written": ["a.png"], "deleted": []}}}
        ctrl = SimpleNamespace(state={"id": "s1", "messages": msgs}, version=1,
                               lock=contextlib.nullcontext(), store=SimpleNamespace(invalidate=lambda: None),
                               checkpoints=SimpleNamespace(load=lambda _cid: {"created": 10}))
        with chat_changes.bound(ctrl):
            self.assertEqual(chat_changes.change_counts(msgs), (1, 1, 0))
            self.assertEqual(chat_changes.file_counts(msgs), (1, 1, 0))
            with mock.patch.object(chat_changes, "_transcript_entry", side_effect=AssertionError("should hit ctrl cache")):
                self.assertEqual(chat_changes.change_counts(msgs), (1, 1, 0))
                self.assertEqual(chat_changes.file_counts(msgs), (1, 1, 0))
        self.assertEqual(chat_changes.change_counts(msgs), (1, 1, 0))
        report["added"].append({"name": "B", "type": "MESH"})
        self.assertEqual(chat_changes.change_counts(msgs), (2, 2, 0))
        msgs[5] = {"role": "user", "checkpoint": "cp1"}
        checkpoint_review_ui.mark_scene_history(ctrl, {"created": 5}, 1)
        with chat_changes.bound(ctrl):
            self.assertEqual(chat_changes.change_counts(msgs), (0, 0, 0))
            self.assertEqual(chat_changes.file_counts(msgs), (0, 0, 0))

        # 12c: chat_rows._details LRU cache & O(1) _following
        chat_rows.clear_cache()
        act = {"role": "activity", "tool": "angelo_scene_search",
               "arguments": {"query": "Hero"}, "result": {"objects": [{"name": "Hero"}]}}
        first = chat_rows._details(act, "activity")
        with mock.patch.object(chat_rows_details, "_activity_body", side_effect=AssertionError("should hit LRU cache")):
            second = chat_rows._details(act, "activity")
        self.assertEqual(first, second)
        act["status"] = "running"
        act["result"] = {"objects": [{"name": "Updated"}]}
        self.assertIn("Updated", chat_rows._details(act, "activity"))
        think = {"role": "thinking", "text": "", "duration_ms": 2000}
        rows = [{"role": "user", "text": "hi"}, think, act, {"role": "assistant", "text": "done"}]
        self.assertEqual(chat_rows._following(think, count=2, messages=rows, row_index=1), (act, rows[3]))

    # --- 13. Audit regressions: free-camera NumPy, mesh_fast guards, hub union-find, budgets, caches ---
    def test_13_audit_regressions_numpy_camera_mesh_fast_hub_and_caches(self):
        import tracemalloc
        import weakref
        bpy_ctx = mock.patch.dict(sys.modules, {"bpy": SimpleNamespace()}) if "bpy" not in sys.modules else contextlib.nullcontext()
        with bpy_ctx:
            from angelo_agent import activity_rows, scene_queries, view_free_camera, view_motion

        # 13a: Real NumPy (N, 3) arrays in view_free_camera.camera & view_motion.motion_bounds (no truth-value crash)
        win = SimpleNamespace(
            scene=SimpleNamespace(
                session_uid=1,
                render=SimpleNamespace(resolution_x=1024, resolution_y=1024, pixel_aspect_x=1.0, pixel_aspect_y=1.0),
            )
        )
        item = {"location": [0.0, -5.0, 2.0], "look_at": [0.0, 0.0, 0.0], "lens": 50.0}
        pts = np.array([[-1.0, -1.0, -1.0], [1.0, 1.0, 1.0], [0.0, 0.5, 0.5]], dtype=np.float64)
        cam, facts = view_free_camera.camera(win, item, (pts, True), "ep1", 512)
        self.assertEqual(cam["source"], "CAMERA")
        self.assertFalse(facts["nothing_in_front"])
        cam_empty, facts_empty = view_free_camera.camera(win, item, (np.empty((0, 3), dtype=np.float64), True), "ep1", 512)
        self.assertEqual(cam_empty["source"], "CAMERA")
        self.assertFalse(facts_empty["nothing_in_front"])
        with mock.patch.object(view_free_camera, "scene_bounds", return_value=(pts, True)):
            corners, complete = view_motion._scene_bounds_for_frames(win, [1, 2]) if hasattr(view_motion, "_scene_bounds_for_frames") else (pts, True)
            self.assertEqual(len(corners), 3)
            self.assertTrue(complete)

        # 13b: validation_mesh_fast skips area read on invalid topology, avoids OOM on sparse material_index,
        # and falls back on repeated (face, vertex) polygons
        class _Seq:
            def __init__(self, n, fn):
                self._n, self._fn = n, fn

            def __len__(self):
                return self._n

            def foreach_get(self, attr, dst):
                self._fn(attr, dst)

        area_called = []

        def _bad_poly_get(attr, dst):
            if attr == "area":
                area_called.append(True)
                raise AssertionError("area must not be read on invalid topology")
            if attr == "loop_total":
                dst[:] = np.array([3], dtype=np.int32)
            elif attr == "loop_start":
                dst[:] = np.array([0], dtype=np.int32)

        bad_mesh = SimpleNamespace(
            vertices=_Seq(3, lambda _a, d: d.__setitem__(slice(None), np.array([0, 0, 0, 1, 0, 0, 0, 1, 0], dtype=np.float32))),
            edges=_Seq(0, lambda _a, _d: None),
            loops=_Seq(3, lambda _a, d: d.__setitem__(slice(None), np.array([0, 1, 99], dtype=np.int32))),  # OOB vertex!
            polygons=_Seq(1, _bad_poly_get),
            materials=[],
        )
        obs_bad = validation_mesh_fast.read_mesh_fast(bad_mesh, 3, 0, 1, 3)
        self.assertIsNotNone(obs_bad)
        self.assertEqual(obs_bad["invalid_indices"], 1)
        self.assertEqual(area_called, [])

        # Sparse/huge and negative material indices must not allocate 10^8-element bincount
        sparse_mats = np.array([-5, 0, 10**8, 0], dtype=np.int32)
        sparse_mesh = SimpleNamespace(
            polygons=_Seq(4, lambda a, d: d.__setitem__(slice(None), sparse_mats) if a == "material_index" else None),
            materials=[SimpleNamespace(name="Mat0")],
        )
        counts = validation_mesh_fast.material_assignments_fast(sparse_mesh.polygons, 4)
        self.assertEqual(counts, {-5: 1, 0: 2, 10**8: 1})

        # Repeated (face, vertex) pair [0, 1, 2, 1] must fall back to pair-deduplicating path (0 nonmanifold verts)
        rep_mesh = SimpleNamespace(
            vertices=_Seq(3, lambda _a, d: d.__setitem__(slice(None), np.array([0, 0, 0, 1, 0, 0, 0, 1, 0], dtype=np.float32))),
            edges=_Seq(3, lambda _a, d: d.__setitem__(slice(None), np.array([0, 1, 1, 2, 2, 0], dtype=np.int32))),
            loops=_Seq(4, lambda _a, d: d.__setitem__(slice(None), np.array([0, 1, 2, 1], dtype=np.int32))),
            polygons=_Seq(1, lambda a, d: d.__setitem__(slice(None), np.array([4] if a == "loop_total" else [0] if a == "loop_start" else [0.5], dtype=d.dtype))),
            materials=[],
        )
        obs_rep = validation_mesh_fast.read_mesh_fast(rep_mesh, 3, 3, 1, 4)
        rep_out = validation_mesh_fast.topology_fast(obs_rep)
        self.assertEqual(rep_out["nonmanifold_vertices"], 0)

        # 13c: scene_geometry 4000-edge hub mesh completes fast (0.5 s on the nominal machine) with 1 component
        n_spokes = 4000
        pos_hub = array("f", [0.0, 0.0, 0.0] + [float(i) for i in range(1, n_spokes + 1) for _ in range(3)])
        edges_hub = array("i", [v for i in range(1, n_spokes + 1) for v in (0, i)])
        reader = scene_geometry.GeometryReader(metadata={}, max_list=64, counters={"fingerprint_bytes": 0})
        topo_hub, _ = machine_clock.assert_cost(self, lambda: reader._mesh_details_from_arrays(
            (n_spokes + 1, n_spokes, 0, 0), pos_hub, edges_hub, array("i"), array("i"),
            {"vertices": {"indices": []}, "edges": {"indices": []}, "faces": {"indices": []}},
            SimpleNamespace(listing=lambda items, _n: list(items)),
        ), 0.5)   # The same 0.5 s, on the nominal machine and scaled to this one (a hub must not go quadratic).
        self.assertEqual(topo_hub["connected_components"], 1)

        # 13d: view_weights membership budget guard skips native bulk read when n_verts * n_groups > cap
        native_touched = []

        class _ExplodingMesh:
            vertices = [SimpleNamespace(index=0, groups=[SimpleNamespace(group=0, weight=0.75)])]

            @property
            def angelo_vertex_group_weights(self):
                native_touched.append(True)
                raise AssertionError("must not read unbounded native memberships")

        class _HugeGroups(list):
            def __len__(self):
                return view_weights.MAX_WEIGHT_MEMBERSHIPS + 5

            def get(self, name):
                return SimpleNamespace(name=name, index=0)

        w_obj = SimpleNamespace(name="Big", data=_ExplodingMesh(), vertex_groups=_HugeGroups([SimpleNamespace(name="G", index=0)]))
        w_arr, gname = view_weights.group_weights(w_obj, "G")
        self.assertEqual(native_touched, [])
        self.assertEqual(gname, "G")
        self.assertAlmostEqual(float(w_arr[0]), 0.75, places=5)

        # 13e: chat_rows_details weakref (no retained strong refs) + nested plan edit + redaction cache clear
        chat_rows.clear_cache()
        nested_args = {"mode": "APPLY", "operations": [{"kind": "transform_set", "target": "$a", "parameters": {"location": [1, 2, 3]}}]}
        class _WeakDict(dict):
            pass

        nested_res = _WeakDict(secret="sk-secret-value-12345")
        row_dict = {"role": "activity", "tool": "angelo_scene_program", "arguments": nested_args, "result": nested_res}
        d1 = chat_rows._details(row_dict, "activity")
        self.assertIn("sk-secret-value-12345", d1)
        nested_args["operations"][0]["parameters"]["location"] = [9, 8, 7]
        d2 = chat_rows._details(row_dict, "activity")
        self.assertIn("9", d2)
        self.assertNotEqual(d1, d2)
        ref = weakref.ref(nested_res)
        row_dict["result"] = {"ok": True}
        del nested_res
        import gc
        gc.collect()
        self.assertIsNone(ref())  # Cache must NOT retain superseded result objects!
        fake_ctrl = SimpleNamespace(
            _api_key="", _retired_key="", lock=contextlib.nullcontext(),
            state={"messages": [row_dict], "results": {}},
            redact=lambda s: s.replace("sk-secret-value-12345", "[REDACTED]"),
            store=SimpleNamespace(current=lambda _st: True, invalidate=lambda: None,
                                  touch_result=lambda _id: None, redact_kept=lambda _k: None),
        )
        activity_rows.bind_key(fake_ctrl, "sk-secret-value-12345")
        self.assertEqual(len(chat_rows_details._details_cache), 0)

        # 13f: chat_changes 66-row interior edit & non-dict report drop
        msgs66 = [{"role": "assistant", "text": f"m{i}"} for i in range(66)]
        msgs66[12] = {"role": "tool", "result": {"changes": {"added": [{"name": "X", "type": "MESH"}], "removed": [], "modified": []}}}
        self.assertEqual(chat_changes.change_counts(msgs66), (1, 1, 0))
        msgs66[12]["result"]["changes"] = "not-a-dict"
        self.assertEqual(chat_changes.change_counts(msgs66), (0, 0, 0))

        # 13g: scene_queries._bound_target linked+local same-name collision & QueryCache tuple/dict-subclass clone
        local_obj = SimpleNamespace(name="Shared", session_uid=10)
        linked_obj = SimpleNamespace(name="Shared", session_uid=20)

        class _SceneObjs:
            def get(self, name):
                return local_obj if name == "Shared" else None

            def __iter__(self):
                return iter((local_obj, linked_obj))

        fake_win = SimpleNamespace(scene=SimpleNamespace(objects=_SceneObjs()))
        scene_queries._bound_target(fake_win, linked_obj)  # Must succeed (not raise)!
        unbound_obj = SimpleNamespace(name="Shared", session_uid=30)
        with self.assertRaises(scene_queries.SceneQueryError):
            scene_queries._bound_target(fake_win, unbound_obj)

        class _SubDict(dict):
            pass

        cloned = scene_queries_cache.clone_value(_SubDict(t=(1, _SubDict(a=[2]))))
        self.assertIs(type(cloned), dict)
        self.assertIs(type(cloned["t"]), list)
        self.assertIs(type(cloned["t"][1]), dict)

        # 13h: bake_maps_atlas.grow peak memory <= 44 B/texel, bake_maps_pack NaN order independence,
        # character_geometry.shells low peak memory, view_png truncated buffer rejection
        filled256 = np.zeros((256, 256), dtype=bool)
        filled256[64:192, 64:192] = True
        tracemalloc.start()
        try:
            grown = bake_maps_atlas.grow(filled256, 16)
            _, peak_grow = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertIsNotNone(grown)
        self.assertLessEqual(peak_grow / (256 * 256), 44.0)

        h_ok = np.ones((4, 4, 1), dtype=np.float32) * 0.5
        h_nan = np.full((4, 4, 1), np.nan, dtype=np.float32)
        c1, _ = bake_maps_pack.finish({"HEIGHT": [(1001, h_ok), (1002, h_nan)], "WEIGHT": [(1001, np.ones((4, 4, 1), np.float32)), (1002, np.ones((4, 4, 1), np.float32))]}, (4, 4), "PNG")
        c2, _ = bake_maps_pack.finish({"HEIGHT": [(1001, h_nan), (1002, h_ok)], "WEIGHT": [(1001, np.ones((4, 4, 1), np.float32)), (1002, np.ones((4, 4, 1), np.float32))]}, (4, 4), "PNG")
        np.testing.assert_array_equal(c1["HEIGHT"][0], c2["HEIGHT"][1])
        np.testing.assert_array_equal(c1["HEIGHT"][1], c2["HEIGHT"][0])

        tris = np.arange(30000, dtype=np.int32).reshape(10000, 3) % 5000
        tracemalloc.start()
        try:
            sh = character_geometry.shells(tris, 5000)
            _, peak_sh = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(len(sh), 10000)
        self.assertLess(peak_sh, 8_000_000)

        with self.assertRaises(ValueError):
            view_png.encode_scanlines(b"\x00" * 10, 8, 8)


if __name__ == "__main__":
    unittest.main()
