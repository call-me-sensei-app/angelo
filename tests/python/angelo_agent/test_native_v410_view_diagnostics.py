# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 Native Visual Diagnostics on ``angelo_view`` (no Blender required)."""

import suite_isolation  # noqa: F401

import json
import math
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts/addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

from angelo_agent import (  # noqa: E402
    action_schemas,
    agent_catalog_data,
    agent_discovery_guides,
    claude_evidence,
    external_mcp_tools,
    feature_guide,
    headless_mcp_contract,
    post_review,
    post_review_hooks,
    program_run,
    view_cache,
    view_compare,
    view_diag_math,
    view_diagnostics,
    view_framing,
    view_isolate,
    view_policy,
    view_spec,
)
from angelo_agent.post_review_guide import _decode_png_bytes_rgba  # noqa: E402
from angelo_agent.refusal_codes import RefusalError, refusal_code  # noqa: E402
from angelo_agent.references import ReferenceStore  # noqa: E402
from angelo_agent.view_png import encode_png  # noqa: E402

H1 = "scn:" + "a" * 32 + ":1"
H2 = "scn:" + "a" * 32 + ":2"


def _cam(offset=0.0):
    eye = [[1.0, 0.0, 0.0, offset], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
    return {
        "source": "AXIS:FRONT",
        "projection": "ORTHOGRAPHIC",
        "matrix_world": eye,
        "view_matrix": eye,
        "projection_matrix": eye,
        "aspect": 1.0,
        "details": {"ortho_scale": 2.0},
    }


def _solid_rgba(h, w, rgb=(90, 110, 130)):
    arr = np.empty((h, w, 4), dtype=np.uint8)
    arr[..., 0], arr[..., 1], arr[..., 2], arr[..., 3] = rgb[0], rgb[1], rgb[2], 255
    return arr


class ContractAndNoNumpyTests(unittest.TestCase):
    def test_45deg_axes_are_eye_level_and_orthonormal(self):
        new_axes = ("FRONT_LEFT", "FRONT_RIGHT", "BACK_LEFT", "BACK_RIGHT")
        for axis in new_axes:
            self.assertIn(axis, view_spec.AXES)
            self.assertIn(axis, view_spec.FRAMINGS)
            self.assertIn(axis, view_framing.AXIS_DIRECTIONS)
            direction = view_framing.AXIS_DIRECTIONS[axis]
            self.assertEqual(direction[2], 0.0)
            right, up, forward = view_framing.axis_basis(direction)
            self.assertAlmostEqual(up[2], 1.0, places=9)
            self.assertAlmostEqual(sum(a * b for a, b in zip(right, forward)), 0.0, places=9)
            self.assertAlmostEqual(math.sqrt(sum(v * v for v in forward)), 1.0, places=9)

    def test_sheet_isolate_against_hotspot_silhouette_and_heatmap_validation(self):
        vid = str(uuid.uuid4())
        # Contact sheet accepts 2..6 views including 45-deg axes and defaults to 768.
        req = view_spec.validate_view("angelo_view", {
            "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK_RIGHT", "BACK", "LEFT"],
            "shading": "MATCAP",
            "sheet": True,
        })
        self.assertTrue(req["sheet"])
        self.assertEqual(req["resolution"], 768)
        self.assertEqual(view_spec.validate_view("angelo_view", req), req)

        # sheet=False omits the flag idempotently.
        req_f = view_spec.validate_view("angelo_view", {"views": ["FRONT", "BACK"], "sheet": False})
        self.assertNotIn("sheet", req_f)
        self.assertEqual(view_spec.validate_view("angelo_view", req_f), req_f)

        # SILHOUETTE shading works with or without targets.
        sil = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "shading": "SILHOUETTE"})
        self.assertEqual(sil["shading"], "SILHOUETTE")
        self.assertEqual(view_spec.validate_view("angelo_view", sil), sil)

        # isolate=True requires targets and is idempotent.
        iso = view_spec.validate_view("angelo_view", {"targets": [H1], "views": ["FRONT"], "isolate": True})
        self.assertTrue(iso["isolate"])
        self.assertEqual(view_spec.validate_view("angelo_view", iso), iso)

        # against UUID string & dict modes (STRIP collapses to UUID, HEATMAP/PAIR stay dict).
        ag_s = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "against": vid.upper()})
        self.assertEqual(ag_s["against"], vid.lower())
        self.assertEqual(view_spec.validate_view("angelo_view", ag_s), ag_s)
        ag_s2 = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "against": {"view_id": vid, "mode": "STRIP"}})
        self.assertEqual(ag_s2["against"], vid.lower())
        ag_h = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "against": {"view_id": vid, "mode": "HEATMAP"}})
        self.assertEqual(ag_h["against"], {"view_id": vid.lower(), "mode": "HEATMAP"})
        self.assertEqual(view_spec.validate_view("angelo_view", ag_h), ag_h)

        # crop HOTSPOT string & object forms.
        c1 = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "crop": "HOTSPOT"})
        self.assertEqual(c1["crop"], {"hotspot": 1})
        self.assertEqual(view_spec.validate_view("angelo_view", c1), c1)
        c2 = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "crop": "HOTSPOT:3"})
        self.assertEqual(c2["crop"], {"hotspot": 3})
        c3 = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "crop": {"hotspot": 2, "pad": 0.15}})
        self.assertEqual(c3["crop"], {"hotspot": 2, "pad": 0.15})
        self.assertEqual(view_spec.validate_view("angelo_view", c3), c3)

        # compare HEATMAP on free camera with reference.
        ref_id = str(uuid.uuid4())
        hm = view_spec.validate_view("angelo_view", {
            "views": [{"location": [0, -3, 1], "look_at": [0, 0, 1], "reference": ref_id, "compare": "HEATMAP"}],
        })
        self.assertEqual(hm["views"][0]["compare"], "HEATMAP")
        self.assertEqual(view_spec.validate_view("angelo_view", hm), hm)

    def test_invalid_diagnostic_arguments_are_refused(self):
        vid = str(uuid.uuid4())
        bad_cases = [
            {"views": ["FRONT"], "sheet": True},
            {"views": ["FRONT", "BACK"], "sheet": "yes"},
            {"views": ["FRONT", "BACK"], "shading": "RENDERED", "sheet": True},
            {"views": ["FRONT"], "frames": [1, 2], "sheet": True},
            {"views": ["FRONT", "BACK", "LEFT", "RIGHT"]},
            {"views": ["FRONT"], "isolate": True},
            {"targets": [H1], "views": ["FRONT"], "isolate": "yes"},
            {"targets": [H1], "views": ["SCENE_CAMERA"], "shading": "RENDERED", "isolate": True},
            {"views": ["FRONT"], "against": "not-a-uuid"},
            {"views": ["FRONT"], "against": {"view_id": vid, "mode": "INVALID"}},
            {"views": ["FRONT"], "against": {"view_id": vid, "extra": 1}},
            {"views": ["FRONT"], "frames": [1, 2], "against": vid},
            {"views": ["FRONT"], "crop": "HOTSPOT:0"},
            {"views": ["FRONT"], "crop": "HOTSPOT:4"},
            {"views": ["FRONT"], "crop": {"hotspot": 1, "pad": 0.9}},
            {"views": ["FRONT"], "crop": {"hotspot": 1, "bogus": True}},
        ]
        for args in bad_cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                view_spec.validate_view("angelo_view", args)

    def test_no_numpy_ok_for_validation_and_discovery(self):
        code = (
            "import sys, uuid\n"
            "class BlockNumpy:\n"
            "    def find_spec(self, name, path, target=None):\n"
            "        if name == 'numpy' or name.startswith('numpy.'):\n"
            "            raise ModuleNotFoundError('numpy blocked')\n"
            "sys.meta_path.insert(0, BlockNumpy())\n"
            f"sys.path.insert(0, {str(ADDONS_CORE)!r})\n"
            "from angelo_agent import view_spec, view_diag_math, view_diagnostics, headless_mcp_contract, agent_discovery_guides, feature_guide\n"
            "u = str(uuid.uuid4())\n"
            "res = view_spec.validate_view('angelo_view', {'views': ['FRONT', 'FRONT_RIGHT'], 'sheet': True, 'against': u, 'crop': 'HOTSPOT:2'})\n"
            "assert res['sheet'] is True and res['crop'] == {'hotspot': 2}\n"
            "m = headless_mcp_contract.build_headless_manifest_standalone()\n"
            "assert 'sheet' in m['tools'][5]['inputSchema']['properties']\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)


class MathAndCompositionTests(unittest.TestCase):
    def test_silhouette_picture_is_pure_bw_with_exact_metrics(self):
        mask = np.zeros((64, 80), dtype=bool)
        mask[12:32, 20:50] = True
        raw, facts = view_diag_math.silhouette_picture(mask)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape(64, 80, 4)[::-1]
        self.assertEqual(set(np.unique(arr[..., :3]).tolist()), {0, 255})
        self.assertTrue(np.all(arr[..., 3] == 255))
        self.assertEqual(facts["area_px"], 20 * 30)
        self.assertAlmostEqual(facts["foreground_share"], 600 / (64 * 80), places=4)
        self.assertEqual(facts["bbox_px"], [20, 12, 50, 32])
        self.assertAlmostEqual(facts["centroid_px"][0], 34.5, places=2)
        self.assertAlmostEqual(facts["centroid_px"][1], 21.5, places=2)
        self.assertFalse(facts["touches_border"])

        edge_mask = np.zeros((32, 32), dtype=bool)
        edge_mask[0, 5] = True
        _, edge_facts = view_diag_math.silhouette_picture(edge_mask)
        self.assertTrue(edge_facts["touches_border"])

    def test_diff_heatmap_and_deterministic_hotspots(self):
        base = _solid_rgba(128, 128, (80, 80, 80))
        heat_eq, stats_eq, hs_eq = view_diag_math.compute_diff_heatmap(base, base)
        self.assertEqual(heat_eq.shape, (128, 128, 4))
        self.assertTrue(stats_eq["identical"])
        self.assertEqual(stats_eq["changed_pixels"], 0)
        self.assertEqual(hs_eq, [])

        edited = base.copy()
        edited[16:32, 20:36, :3] = (240, 240, 240)  # Strong blob #1 (delta=160)
        edited[88:104, 88:104, :3] = (145, 145, 145)  # Moderate blob #2 (delta=65)
        h1, s1, hs1 = view_diag_math.compute_diff_heatmap(base, edited)
        h2, s2, hs2 = view_diag_math.compute_diff_heatmap(base, edited)
        self.assertTrue(np.array_equal(h1, h2))
        self.assertEqual(s1, s2)
        self.assertEqual(hs1, hs2)
        self.assertFalse(s1["identical"])
        self.assertGreaterEqual(len(hs1), 2)
        self.assertEqual(hs1[0]["rank"], 1)
        self.assertGreater(hs1[0]["score"], hs1[1]["score"])
        self.assertLess(hs1[0]["center_px"][0], 50)
        self.assertGreater(hs1[1]["center_px"][0], 75)

    def test_contact_sheet_header_preserves_clean_tile_pixels(self):
        for count, expected_grid in ((2, (2, 1)), (3, (3, 1)), (4, (2, 2)), (5, (3, 2)), (6, (3, 2))):
            tiles = [(f"V{i}", _solid_rgba(64, 64, (20 + i * 30, 60, 120))) for i in range(count)]
            sheet, layout = view_diag_math.compose_contact_sheet(tiles)
            self.assertEqual((layout["columns"], layout["rows"]), expected_grid)
            self.assertEqual(len(layout["rects"]), count)
            for idx, (x0, y0, x1, y1) in enumerate(layout["rects"]):
                sliced = sheet[y0:y1, x0:x1, :3]
                expected_rgb = np.array([20 + idx * 30, 60, 120], dtype=np.uint8)
                self.assertTrue(np.all(sliced == expected_rgb), f"Header contaminated tile {idx}")

    def test_before_after_modes_and_hotspot_crop_and_gaps(self):
        before = _solid_rgba(96, 96, (40, 40, 40))
        after = before.copy()
        after[20:36, 56:72, :3] = (230, 100, 60)
        for mode, min_ratio in (("HEATMAP", 0.75), ("PAIR", 1.6), ("STRIP", 2.4)):
            img, stats, hs = view_diag_math.compose_before_after(before, after, mode=mode)
            self.assertGreater(img.shape[1] / float(img.shape[0]), min_ratio)
            self.assertFalse(stats["identical"])
            self.assertTrue(hs)
        heat, _, hs = view_diag_math.compute_diff_heatmap(before, after, draw_boxes=False, label="")
        cropped, meta = view_diag_math.crop_hotspot_panel(after, hs, before_rgba=before, heatmap_rgba=heat, rank=1)
        self.assertTrue(meta["cropped"])
        self.assertEqual(meta["hotspot_rank"], 1)
        self.assertGreater(cropped.shape[1], cropped.shape[0] * 2)  # 3 panels side-by-side

        # Requesting a rank beyond detected hotspots reports rank_unavailable explicitly (VD-14).
        unavail_img, unavail_meta = view_diag_math.crop_hotspot_panel(after, hs, rank=3)
        self.assertFalse(unavail_meta["cropped"])
        self.assertEqual(unavail_meta["reason"], "rank_unavailable")
        self.assertEqual(unavail_meta["requested_rank"], 3)
        self.assertTrue(np.array_equal(unavail_img, after))

        # Boundary checks: 1x1 changed source stays clamped; uniform delta 7 detects diffuse hotspot (VD-14/F-12).
        one_a, one_b = _solid_rgba(1, 1, (10, 10, 10)), _solid_rgba(1, 1, (200, 200, 200))
        _, _, one_hs = view_diag_math.compute_diff_heatmap(one_a, one_b)
        self.assertTrue(one_hs)
        _, one_meta = view_diag_math.crop_hotspot_panel(one_b, one_hs, rank=1)
        self.assertEqual(one_meta["region"], [0.0, 0.0, 1.0, 1.0])
        self.assertEqual(one_meta["source_px"], [0, 0, 1, 1])
        uni_a, uni_b = _solid_rgba(64, 64, (40, 40, 40)), _solid_rgba(64, 64, (47, 47, 47))
        _, uni_stats, uni_hs = view_diag_math.compute_diff_heatmap(uni_a, uni_b)
        self.assertEqual(uni_stats["changed_pct"], 100.0)
        self.assertTrue(uni_hs)
        self.assertTrue(uni_hs[0].get("diffuse"))

        # Broad diff splits into localized peak windows instead of a single 80% box (F-12).
        broad_a = _solid_rgba(128, 128, (30, 30, 30))
        broad_b = _solid_rgba(128, 128, (80, 80, 80))
        broad_b[16:28, 16:28, :3] = (250, 250, 250)
        broad_b[96:108, 96:108, :3] = (210, 210, 210)
        _, _, broad_hs = view_diag_math.compute_diff_heatmap(broad_a, broad_b)
        self.assertGreaterEqual(len(broad_hs), 2)
        self.assertLess(broad_hs[0]["area_pct"], 25.0)

        # 8-panel & 12-panel contact sheets + mixed-aspect letterboxing + strict caps (VD-06/VD-11/F-04/F-13).
        for count, expected_grid in ((8, (4, 2)), (12, (4, 3))):
            tiles = [(f"V{i}", _solid_rgba(64, 64, (30 + i * 15, 70, 110))) for i in range(count)]
            sh, lay = view_diag_math.compose_contact_sheet(tiles)
            self.assertEqual((lay["columns"], lay["rows"]), expected_grid)
            self.assertLessEqual(max(sh.shape[:2]), view_diag_math.MAX_PICTURE_SIDE)
            self.assertLessEqual(sh.shape[0] * sh.shape[1], view_diag_math.MAX_PICTURE_PIXELS)
        # Mixed aspect 1:1 + 16:9 letterboxes cleanly without distorting content_rects.
        mixed_sh, mixed_lay = view_diag_math.compose_contact_sheet([("FRONT", _solid_rgba(128, 128, (80, 90, 100))),
                                                                    ("CAM", _solid_rgba(72, 128, (100, 90, 80)))])
        c0, c1 = mixed_lay["content_rects"][0], mixed_lay["content_rects"][1]
        self.assertAlmostEqual((c1[2] - c1[0]) / float(c1[3] - c1[1]), 128 / 72.0, places=1)
        # 1024^2 PAIR stays strictly <= 1,600,000 total pixels including header bar.
        big_a, big_b = _solid_rgba(1024, 1024, (20, 20, 20)), _solid_rgba(1024, 1024, (90, 90, 90))
        big_pair, _, _ = view_diag_math.compose_before_after(big_a, big_b, mode="PAIR")
        self.assertLessEqual(big_pair.shape[0] * big_pair.shape[1], view_diag_math.MAX_PICTURE_PIXELS)
        self.assertLessEqual(max(big_pair.shape[:2]), view_diag_math.MAX_PICTURE_SIDE)
        # Extreme aspect tile size stays bounded (never 32x24576).
        ext_w, ext_h = view_diag_math.sheet_tile_size(768, 1.0 / 768.0, 4)
        self.assertLessEqual(max(ext_w, ext_h), view_diag_math.MAX_PICTURE_SIDE)
        # Silhouette diff computes exact IoU & directional added/removed counts.
        sil_a = _solid_rgba(64, 64, (0, 0, 0))
        sil_a[16:48, 16:48, :3] = 255
        sil_b = _solid_rgba(64, 64, (0, 0, 0))
        sil_b[16:48, 24:56, :3] = 255
        sil_img, sil_stats, sil_hs, sil_diff = view_diag_math.compute_silhouette_diff(sil_a, sil_b)
        self.assertAlmostEqual(sil_diff["iou"], (32 * 24) / float(32 * 40), places=3)
        self.assertEqual(sil_diff["added_px"], 32 * 8)
        self.assertEqual(sil_diff["removed_px"], 32 * 8)
        self.assertTrue(sil_hs)

        # Equalize turnaround cameras enforces identical ortho_scale across eye-level tiles (F-05).
        pts = np.array([[-0.5, -0.5, 0.0], [0.5, 0.5, 1.2], [-0.5, 0.5, 0.0], [0.5, -0.5, 1.2]], dtype=np.float64)
        p_front = {"item": "FRONT", "camera": {"projection": "ORTHOGRAPHIC", "aspect": 1.0, "projection_matrix": [[1]*4]*4, "details": {"ortho_scale": view_framing.orthographic_fit(pts, view_framing.axis_basis(view_framing.AXIS_DIRECTIONS["FRONT"]))[1] * 2}}}
        p_diag = {"item": "FRONT_RIGHT", "camera": {"projection": "ORTHOGRAPHIC", "aspect": 1.0, "projection_matrix": [[1]*4]*4, "details": {"ortho_scale": view_framing.orthographic_fit(pts, view_framing.axis_basis(view_framing.AXIS_DIRECTIONS["FRONT_RIGHT"]))[1] * 2}}}
        self.assertNotAlmostEqual(p_front["camera"]["details"]["ortho_scale"], p_diag["camera"]["details"]["ortho_scale"], places=3)
        view_framing.equalize_turnaround_cameras([p_front, p_diag])
        self.assertAlmostEqual(p_front["camera"]["details"]["ortho_scale"], p_diag["camera"]["details"]["ortho_scale"], places=6)

        no_crop, no_meta = view_diag_math.crop_hotspot_panel(after, [])
        self.assertFalse(no_meta["cropped"])
        self.assertTrue(np.array_equal(no_crop, after))

        g_hs = view_diag_math.gaps_to_hotspots([{"targets_edge_px": [100, 120], "gap_px": 18.0}], 256, 256)
        self.assertEqual(len(g_hs), 1)
        self.assertEqual(g_hs[0]["rank"], 1)
        self.assertEqual(g_hs[0]["center_px"], [100, 120])


class _FakeObj:
    def __init__(self, uid, name, otype="MESH", mode="OBJECT", hidden=False, selected=False, inst="NONE"):
        self.session_uid = uid
        self.name = name
        self.type = otype
        self.mode = mode
        self._hidden = hidden
        self._selected = selected
        self.instance_type = inst

    def visible_get(self, view_layer=None):
        return not self._hidden

    def hide_set(self, val):
        self._hidden = bool(val)
        if val:
            self._selected = False  # Mirror Blender's actual behavior.

    def select_get(self, view_layer=None):
        return self._selected

    def select_set(self, val):
        self._selected = bool(val)


class _FakeLayerObjects(list):
    def __init__(self, objs, active=None):
        super().__init__(objs)
        self.active = active


class RuntimeOrchestrationAndBudgetTests(unittest.TestCase):
    def test_isolate_targets_preserves_lights_selection_active_and_restores_on_error(self):
        head = _FakeObj(1, "Head", "MESH", selected=True)
        hair = _FakeObj(2, "Hair", "MESH", selected=True)
        light = _FakeObj(3, "KeyLight", "LIGHT")
        cam = _FakeObj(4, "Camera", "CAMERA")
        inst = _FakeObj(5, "PropInst", "EMPTY", inst="COLLECTION")
        updates = []
        layer = SimpleNamespace(objects=_FakeLayerObjects([head, hair, light, cam, inst], active=hair),
                                update=lambda: updates.append(1))
        win = SimpleNamespace(view_layer=layer)

        with view_isolate.isolate_targets(win, [head]) as hidden_count:
            self.assertEqual(hidden_count, 2)
            self.assertFalse(head._hidden)
            self.assertTrue(hair._hidden)
            self.assertTrue(inst._hidden)
            self.assertFalse(light._hidden)
            self.assertFalse(cam._hidden)
        self.assertFalse(hair._hidden)
        self.assertFalse(inst._hidden)
        self.assertTrue(hair._selected)
        self.assertTrue(head._selected)
        self.assertIs(layer.objects.active, hair)
        self.assertEqual(len(updates), 2)

        # Exception inside context still restores visibility, selection, and active object.
        with self.assertRaises(RuntimeError):
            with view_isolate.isolate_targets(win, [head]):
                raise RuntimeError("draw failed")
        self.assertFalse(hair._hidden)
        self.assertTrue(hair._selected)
        self.assertIs(layer.objects.active, hair)

        # Excluded active object in EDIT mode is refused cleanly; Armature in POSE mode is NOT refused (F-07).
        rig = _FakeObj(6, "Armature", "ARMATURE", mode="POSE")
        layer_rig = SimpleNamespace(objects=_FakeLayerObjects([head, hair, rig], active=rig), update=lambda: None)
        with view_isolate.isolate_targets(SimpleNamespace(view_layer=layer_rig), [head]) as hc_rig:
            self.assertEqual(hc_rig, 1)
        self.assertFalse(rig._hidden)

        # Multi-object EDIT mode on a non-target object is refused even when active IS in targets (F-07).
        hair.mode = "EDIT"
        layer_multi = SimpleNamespace(objects=_FakeLayerObjects([head, hair], active=head), update=lambda: None)
        with self.assertRaises(RuntimeError) as caught:
            with view_isolate.isolate_targets(SimpleNamespace(view_layer=layer_multi), [head]):
                pass
        self.assertEqual(refusal_code(caught.exception), "VALIDATION")
        self.assertFalse(hair._hidden)
        hair.mode = "OBJECT"

        # Active setter is NEVER written when active did not change (VD-01), and restoration failures raise (VD-09).
        active_writes = []
        class _TrackedObjs(list):
            def __init__(self, items, active):
                super().__init__(items)
                self._active = active
            @property
            def active(self): return self._active
            @active.setter
            def active(self, v):
                active_writes.append(v)
                self._active = v
        tr_layer = SimpleNamespace(objects=_TrackedObjs([head, hair], active=head), update=lambda: None)
        with view_isolate.isolate_targets(SimpleNamespace(view_layer=tr_layer), [head]):
            pass
        self.assertEqual(active_writes, [], "Unchanged active object must not trigger gratuitous RNA write")

        broken_sel = _FakeObj(9, "BadSel", "MESH", selected=True)
        broken_sel.select_set = lambda _v: (_ for _ in ()).throw(RuntimeError("sel fail"))
        bad_layer = SimpleNamespace(objects=_FakeLayerObjects([head, broken_sel], active=head), update=lambda: None)
        with self.assertRaises(RuntimeError):
            with view_isolate.isolate_targets(SimpleNamespace(view_layer=bad_layer), [head]):
                pass
        self.assertIn(("LayerObjects", "active"), view_isolate.ISOLATE_KEYS)
        self.assertIn(("Object", "hide_viewport"), view_isolate.ISOLATE_KEYS)

    def test_finalize_single_and_sheet_to_sheet_against_and_hotspot_crop(self):
        view_cache.clear()
        with tempfile.TemporaryDirectory() as tmp:
            refs = ReferenceStore(tmp, str(uuid.uuid4()))
            pub_cam = lambda c: {"source": c["source"], "projection": c["projection"]}

            # 1) Single-view baseline -> edited against STRIP -> turn 3 unchanged against v2 (VD-02/F-03) + worker discard (VD-04/F-02).
            img_a = _solid_rgba(96, 96, (60, 70, 80))
            img_b = img_a.copy()
            img_b[24:44, 24:44, :3] = (240, 220, 60)
            png_a = encode_png(img_a, 96, 96, bottom_up=False)
            png_b = encode_png(img_b, 96, 96, bottom_up=False)
            plan_a = [{"item": "FRONT", "camera": _cam(0.0), "width": 96, "height": 96, "cached": None}]
            v1_list, _, _ = view_isolate.finalize_diagnostic_views(
                refs, plan_a, {0: png_a}, {"shading": "MATCAP"}, public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            v1_id = v1_list[0]["view_id"]
            view_cache.cameras.remember(v1_id, dict(_cam(0.0), epoch="e1", scene_uid=1))

            # Simulate worker_pictures.carry() unlinking v1's PNG on disk; baseline cache still serves it cleanly!
            refs.discard_observation(v1_list[0])
            v2_list, _, _ = view_isolate.finalize_diagnostic_views(
                refs, plan_a, {0: png_b}, {"shading": "MATCAP", "against": v1_id},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertTrue(v2_list[0]["against"]["camera_matched"])
            self.assertFalse(v2_list[0]["diff"]["identical"])
            self.assertTrue(v2_list[0]["hotspots"])
            self.assertGreater(v2_list[0]["width"], 96 * 2)
            v2_id = v2_list[0]["view_id"]
            view_cache.cameras.remember(v2_id, dict(plan_a[0]["camera"], epoch="e1", scene_uid=1))

            # Turn 3: against=v2 (a STRIP!) with unchanged pixels must report 0.000% changed, NOT 39.8%!
            v2_repeat, _, _ = view_isolate.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": _cam(0.0), "width": 96, "height": 96, "cached": None}],
                {0: png_b}, {"shading": "MATCAP", "against": v2_id},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertTrue(v2_repeat[0]["diff"]["identical"])
            self.assertEqual(v2_repeat[0]["diff"]["changed_pct"], 0.0)
            self.assertTrue(v2_repeat[0]["against"]["camera_matched"])

            # Annotate + against must compute diff BEFORE drawing grid overlays (F-06).
            v_ann, _, _ = view_isolate.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": _cam(0.0), "width": 96, "height": 96, "cached": None}],
                {0: png_b}, {"shading": "MATCAP", "against": {"view_id": v2_id, "mode": "HEATMAP"}, "annotate": ["grid"]},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertTrue(v_ann[0]["diff"]["identical"])
            self.assertEqual(v_ann[0]["diff"]["changed_pct"], 0.0)

            v3_list, _, _ = view_isolate.finalize_diagnostic_views(
                refs, plan_a, {0: png_b}, {"shading": "MATCAP", "against": v1_id, "crop": {"hotspot": 1}},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertTrue(v3_list[0]["hotspot_crop"]["cropped"])

            v_nodiff, _, _ = view_isolate.finalize_diagnostic_views(
                refs, plan_a, {0: png_a}, {"shading": "MATCAP", "crop": {"hotspot": 1}},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertFalse(v_nodiff[0]["hotspot_crop"]["cropped"])
            self.assertEqual(v_nodiff[0]["hotspot_crop"]["reason"], "no_diff_source")

            # 2) 4-view contact sheet -> tile-identity sheet diff (incl. reordered subset & cross-layout refusal, VD-03/F-11).
            plans_s = [
                {"item": ax, "camera": _cam(float(i)), "width": 80, "height": 80, "cached": None}
                for i, ax in enumerate(("FRONT", "FRONT_RIGHT", "RIGHT", "BACK"))
            ]
            tile_base = [_solid_rgba(80, 80, (50 + i * 20, 70, 90)) for i in range(4)]
            enc_s1 = {i: encode_png(tile_base[i], 80, 80, bottom_up=False) for i in range(4)}
            s1_list, s1_cams, _ = view_isolate.finalize_diagnostic_views(
                refs, plans_s, enc_s1, {"shading": "MATCAP", "sheet": True},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertEqual(len(s1_list), 1)
            self.assertTrue(s1_list[0]["sheet"])
            self.assertEqual(s1_list[0]["grid"], [2, 2])
            s1_id = s1_list[0]["view_id"]
            view_cache.cameras.remember(s1_id, s1_cams[s1_id])

            tile_edit = [t.copy() for t in tile_base]
            tile_edit[0][20:36, 20:36, :3] = (255, 80, 40)
            enc_s2 = {i: encode_png(tile_edit[i], 80, 80, bottom_up=False) for i in range(4)}
            s2_list, _, _ = view_isolate.finalize_diagnostic_views(
                refs, plans_s, enc_s2, {"shading": "MATCAP", "sheet": True, "against": s1_id},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            tiles_out = s2_list[0]["tiles"]
            self.assertTrue(all(t["against"]["camera_matched"] for t in tiles_out))
            self.assertFalse(tiles_out[0]["diff"]["identical"])
            self.assertTrue(tiles_out[0]["hotspots"])
            for idx in (1, 2, 3):
                self.assertTrue(tiles_out[idx]["diff"]["identical"], f"Unmodified tile {idx} showed diff")

            # Reordered subset ["BACK", "FRONT"] matches BACK->BACK and FRONT->FRONT cleanly!
            reordered_plans = [plans_s[3], plans_s[0]]
            reordered_enc = {0: encode_png(tile_base[3], 80, 80, bottom_up=False),
                             1: encode_png(tile_base[0], 80, 80, bottom_up=False)}
            s_reord, _, _ = view_isolate.finalize_diagnostic_views(
                refs, reordered_plans, reordered_enc, {"shading": "MATCAP", "sheet": True, "against": s1_id},
                public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
            )
            self.assertTrue(all(t["diff"]["identical"] and t["against"]["camera_matched"] for t in s_reord[0]["tiles"]))

            # Comparing sheet=True against a single-view baseline is refused cleanly (VD-03/F-11).
            with self.assertRaises(RefusalError):
                view_isolate.finalize_diagnostic_views(
                    refs, reordered_plans, reordered_enc, {"shading": "MATCAP", "sheet": True, "against": v1_id},
                    public_camera_fn=pub_cam, epoch="e1", scene_uid=1,
                )

    def test_view_compare_heatmap_and_evidence_and_post_review_and_policy(self):
        # 1) view_compare HEATMAP encoder populates diff & hotspots without targets.
        ref_rows = _solid_rgba(64, 64, (40, 60, 80))
        view_arr = ref_rows.copy()
        view_arr[10:26, 10:26, :3] = (240, 200, 30)
        facts = {}
        enc = view_compare.encoder(ref_rows, "HEATMAP", facts=facts)
        png_bytes = enc(view_arr[::-1].tobytes(), 64, 64)
        decoded = _decode_png_bytes_rgba(png_bytes)
        self.assertEqual(decoded.shape, (64, 64, 4))
        self.assertFalse(facts["diff"]["identical"])
        self.assertTrue(facts["hotspots"])
        rec = view_compare.with_pair(
            {"item": {"location": [0, -3, 1], "look_at": [0, 0, 1], "reference": str(uuid.uuid4()), "compare": "HEATMAP"},
             "pair": {"id": str(uuid.uuid4()), "source_size": (64, 64)},
             "width": 64, "height": 64, "reference_guide_holder": facts},
            {},
        )
        self.assertEqual(rec["layout"], "DIFF_HEATMAP_ON_VIEW")
        self.assertIn("diff", rec)
        self.assertIn("hotspots", rec)

        # 1b) Transparent reference HEATMAP alpha-masks transparent pixels cleanly (VD-15).
        t_alpha = np.zeros((64, 64), dtype=np.uint8)
        t_alpha[:, :32] = 255
        t_view = ref_rows.copy()
        t_view[:, 32:, :3] = (250, 250, 250)  # Differ only where ref is transparent!
        t_facts = {}
        view_compare.encoder(ref_rows, "HEATMAP", alpha=t_alpha, facts=t_facts)(t_view[::-1].tobytes(), 64, 64)
        self.assertTrue(t_facts["diff"]["alpha_masked"])
        self.assertEqual(t_facts["diff"]["changed_pct"], 0.0)

        # 2) claude_evidence counts sheet=True as 1 slot AND refreshes ALL angles atomically after edit (F-01/VD-07).
        class _FakeRefs:
            def tool_images(self, res): return list(res.get("views") or [])
        ev = claude_evidence.ClaudeVisualEvidence(_FakeRefs())
        op_sheet4 = {"tool": "angelo_view", "arguments": {
            "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"], "shading": "MATCAP", "sheet": True,
        }}
        op_sheet2 = {"tool": "angelo_view", "arguments": {
            "views": ["LEFT", "TOP"], "shading": "MATCAP", "sheet": True,
        }}
        self.assertEqual(len(ev._parts(op_sheet4)), 1)
        ev.admit(op_sheet4, {"views": [{"id": "s4", "name": "sheet4"}]})
        ev.admit(op_sheet2, {"views": [{"id": "s2", "name": "sheet2"}]})
        ev.invalidate()
        dispatched = []
        def _fake_call(op):
            dispatched.append(op["arguments"])
            view_spec.validate_view("angelo_view", op["arguments"])
            return {"success": True, "views": [{"id": f"r{len(dispatched)}", "name": "refreshed"}]}
        rep = ev.refresh(_fake_call, lambda: True)
        self.assertNotIn("stale_views", rep)
        self.assertEqual(len(dispatched), 2)
        self.assertEqual(sorted(len(d["views"]) for d in dispatched), [2, 4])
        validated_pv = program_run.validate_post_views([op_sheet4["arguments"]] * 4)
        self.assertEqual(len(validated_pv), 4)

        # 3) post_review validates strictly against canonical angelo_view, rejects bad combos, & keeps tile telemetry (F-08/VD-08).
        vid = str(uuid.uuid4())
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"views": ["FRONT", "RIGHT"], "against": vid, "compare": "HEATMAP"}})
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"views": ["FRONT"], "compare": "HEATMAP"}})
        pv_spec = post_review.validate_post({
            "preview": {
                "views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"],
                "shading": "MATCAP", "sheet": True, "isolate": True, "targets": [H1],
                "against": vid, "crop": "HOTSPOT", "attach": "none",
            }
        })
        self.assertTrue(pv_spec["preview"]["sheet"])
        self.assertTrue(pv_spec["preview"]["isolate"])
        self.assertEqual(pv_spec["preview"]["against"], vid)
        captured_calls = []
        post_review.run_post(
            pv_spec,
            call_view=lambda req: (
                view_spec.validate_view("angelo_view", req["arguments"]),
                captured_calls.append(req["arguments"]),
                {"views": []},
            )[2],
        )
        self.assertTrue(captured_calls[0]["sheet"])
        self.assertTrue(captured_calls[0]["isolate"])
        self.assertEqual(captured_calls[0]["against"], vid)
        self.assertEqual(captured_calls[0]["resolution"], 768)
        # Compact receipt retains tiles, against, hotspot_crop, and silhouette_diff!
        comp = {}
        post_review_hooks.compact_v320_fields(
            comp,
            {"post": {"ok": True, "completed": ["preview"], "preview": {"attach": "small", "views": [{
                "id": "t1", "view_id": vid, "sheet": True, "grid": [2, 2],
                "tiles": [{"index": 0, "label": "FRONT", "diff": {"changed_pct": 4.2}, "against": {"camera_matched": True}}],
            }]}}},
            lambda rows, fields: ([{k: r[k] for k in fields if k in r} for r in rows], 0),
        )
        self.assertEqual(comp["post"]["preview"]["views"][0]["tiles"][0]["label"], "FRONT")
        self.assertIn("tiles", program_run._VIEW_RECEIPT_FIELDS)
        budget_call = post_review_hooks.budget_post_preview_call(
            {"post": {"preview": {"views": ["FRONT", "RIGHT"], "sheet": True, "attach": "small"}}},
            "angelo_view", lambda a, _s: a, {},
        )
        self.assertTrue(budget_call["arguments"]["sheet"])

        # 4) view_policy.admit_display enforces isolate force_dirties + ISOLATE_KEYS.
        from angelo_agent import view_looks
        space = SimpleNamespace(shading=SimpleNamespace(type="SOLID"), overlay=SimpleNamespace(show_overlays=False))
        seen = {}
        def _fake_admit(self_vp, keys, dirties, what):
            seen["mode"], seen["keys"], seen["dirties"] = self_vp.mode, keys, dirties
            raise RefusalError("blocked in ask", code="READ_ONLY")
        with mock.patch.dict(sys.modules, {"angelo_agent.view_capture": SimpleNamespace(display_keys=view_looks.display_keys)}), \
                mock.patch.object(view_policy.ViewPython, "admit", _fake_admit):
            with self.assertRaises(RefusalError):
                view_policy.admit_display(space, "SOLID", SimpleNamespace(approval_mode="ASK"),
                                          force_dirties=True, extra_keys=view_isolate.ISOLATE_KEYS)
            self.assertTrue(seen["dirties"])
            self.assertIn(("Object", "hide_viewport"), seen["keys"])
            self.assertIn(("LayerObjects", "active"), seen["keys"])


class DiscoveryAndMcpParityTests(unittest.TestCase):
    def test_feature_guide_mcp_resources_aliases_and_budgets(self):
        by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("visual_diagnostics", by_id)
        for q in ("contact sheet", "diff heatmap", "silhouette mask", "opencv qa", "isolate view",
                  "差异热力图", "黑白轮廓", "差分ヒートマップ"):
            res = agent_discovery_guides.search_feature_catalog(q, limit=3)
            ids = [m["id"] for m in res["matches"]]
            self.assertIn("visual_diagnostics", ids, f"Query {q!r} missed visual_diagnostics: {ids}")

        uris = [r["uri"] for r in agent_discovery_guides.list_resources()]
        self.assertIn("angelo://guides/visual-diagnostics", uris)
        md = agent_discovery_guides.render_guide("visual-diagnostics")
        self.assertIn("sheet=true", md)
        self.assertIn("SILHOUETTE", md)
        self.assertIn("HOTSPOT", md)

        # Every VIEW_DIAG_ALIASES target is a real OPERATION_SCHEMAS kind.
        ops = set(action_schemas.OPERATION_SCHEMAS)
        for alias, kinds in view_diag_math.VIEW_DIAG_ALIASES.items():
            self.assertIn(alias, agent_catalog_data.ACTION_ALIASES)
            for k in kinds:
                self.assertIn(k, ops, f"Alias {alias!r} points to unknown action {k!r}")

        # TOOL-scope search ranks angelo_view #1 for diagnostic phrases & CONTACT_SHEET is in IMAGE_FRAMINGS (VD-13/F-10).
        from angelo_agent import request_path, v330_tools_registry
        self.assertIn("CONTACT_SHEET", view_spec.CURRENT_FRAMINGS)
        self.assertIn("CONTACT_SHEET", request_path.IMAGE_FRAMINGS)
        for q in ("contact sheet", "turnaround", "pixel diff", "hotspot crop", "silhouette"):
            tr = v330_tools_registry.search_tool_catalog(q, limit=3)
            self.assertTrue(tr["matches"], f"TOOL search {q!r} returned empty")
            self.assertEqual(tr["matches"][0]["name"], "angelo_view", f"TOOL search {q!r} ranked {tr['matches'][0]['name']} first")

        # Headless MCP accepts string AND object forms for crop/against (F-09) and description leads with diagnostics (F-10).
        self.assertIn("sheets", view_spec.VIEW_TOOLS[0]["description"][:72])
        self.assertIn("SILHOUETTE", view_spec.VIEW_TOOLS[0]["description"][:72])
        hm = headless_mcp_contract.build_headless_manifest_standalone()
        hb = len(json.dumps(hm["tools"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        ib = len(hm["instructions"].encode("utf-8"))
        self.assertLessEqual(hb, headless_mcp_contract.MAX_HEADLESS_CATALOG_BYTES)
        self.assertLessEqual(ib, headless_mcp_contract.MAX_HEADLESS_INSTRUCTIONS_BYTES)
        vtool = next(t for t in hm["tools"] if t["name"] == "angelo_view")
        for prop in ("sheet", "isolate", "against"):
            self.assertIn(prop, vtool["inputSchema"]["properties"])
        self.assertEqual(vtool["inputSchema"]["properties"]["against"]["type"], ["string", "object"])
        self.assertEqual(vtool["inputSchema"]["properties"]["crop"]["type"], ["string", "object"])

        # Character Precision collapsed height stays 0.0 px changed; audit disclosure exposes Turnaround/Silhouette PNG (VD-17/F-15).
        from angelo_agent import char_precision_card
        calls = []
        class _FakeCharSrc:
            def snapshot(self): return char_precision_card.Snapshot(mesh_name="Head", tri_count=100)
            def apply(self, action, opts, host):
                calls.append(action)
                return True, char_precision_card.SUCCESS_KIND, "ok", ""
        card = char_precision_card.CharPrecisionCard(_FakeCharSrc())
        self.assertFalse(card.audit_open)
        fake_host = SimpleNamespace(redraw=lambda: None)
        card.act("capture_turnaround_png", None, fake_host)
        card.act("capture_silhouette_png", None, fake_host)
        self.assertEqual(calls, ["capture_turnaround_png", "capture_silhouette_png"])

        db = len(json.dumps(external_mcp_tools.app_tools("deferred"), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(db, 16384)

    def test_code_hygiene_no_opencv_no_unstable_argsort_and_500_line_cap(self):
        modules = (
            "view_diag_math.py", "view_diag_render.py", "view_diag_finalize.py", "view_isolate.py",
            "view_spec.py", "view_framing.py", "view_diagnostics.py", "view_compare.py", "view_policy.py",
            "view_capture.py", "view_cache.py", "view_free_camera.py", "view_warm.py", "view_png.py",
            "claude_evidence.py", "claude_outcomes.py", "handoff_receipts.py", "external_mcp_tools.py",
            "post_review.py", "post_review_hooks.py", "post_review_guide.py", "program_run.py",
            "plan_schema.py", "headless_mcp_contract.py", "worker_pictures.py", "worker_share.py",
            "char_precision_card.py", "char_precision_ui.py", "char_precision_extra_ops.py",
            "feature_guide_v410_more.py", "agent_discovery_guides.py", "agent_catalog_data_v410.py",
        )
        for rel in modules:
            path = ADDONS_CORE / "angelo_agent" / rel
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 500, f"{rel} has {len(lines)} lines (> 500)")
            self.assertNotIn("import cv2", text)
            if rel in ("view_diag_math.py", "view_diag_render.py", "view_diag_finalize.py", "view_isolate.py"):
                self.assertNotIn("argsort(", text)
                self.assertNotIn("darwin", text)


class Round2HardeningRegressionTests(unittest.TestCase):
    """Locks down every Round-2 dual-audit catch against regressions."""

    def test_equalize_turnaround_cameras_ignores_dict_camera_items(self):
        from angelo_agent import view_framing
        plans = [
            {"item": "FRONT", "camera": {"projection": "ORTHOGRAPHIC", "aspect": 1.0, "details": {"ortho_scale": 2.0}}},
            {"item": {"axis": "RIGHT", "reference": "00000000-0000-4000-8000-000000000001"},
             "camera": {"projection": "ORTHOGRAPHIC", "aspect": 1.0, "details": {"ortho_scale": 4.0}}},
            {"item": {"position": [2, 2, 2], "target": [0, 0, 0]},
             "camera": {"projection": "ORTHOGRAPHIC", "aspect": 1.0, "details": {"ortho_scale": 6.0}}},
            {"item": "BACK", "camera": {"projection": "ORTHOGRAPHIC", "aspect": 1.0, "details": {"ortho_scale": 3.0}}},
        ]
        view_framing.equalize_turnaround_cameras(plans)
        self.assertEqual(plans[0]["camera"]["details"]["ortho_scale"], 3.0)
        self.assertEqual(plans[3]["camera"]["details"]["ortho_scale"], 3.0)
        self.assertEqual(plans[1]["camera"]["details"]["ortho_scale"], 4.0)
        self.assertEqual(plans[2]["camera"]["details"]["ortho_scale"], 6.0)

    def test_disk_fallback_refuses_derived_layouts_and_stale_epoch_after_eviction(self):
        import uuid
        from angelo_agent import view_cache, view_diag_finalize, view_isolate, view_png
        img = np.full((32, 32, 4), 120, dtype=np.uint8)
        raw_png = view_png.encode_png(img, 32, 32, bottom_up=False)
        with tempfile.TemporaryDirectory(prefix="angelo-r2-evict-") as tmp:
            refs = ReferenceStore(tmp, str(uuid.uuid4()))
            # Derived STRIP written with provenance=None still embeds angelo_view_meta and is refused on disk fallback.
            strip_ref, _ = view_diag_finalize._write_one(
                refs, "Derived strip", raw_png, provenance=None, camera_pub=None,
                extra_prov={"document_epoch": 1, "scene_uid": 7, "derived_layout": "STRIP"},
            )
            view_cache.baselines.clear()
            with self.assertRaisesRegex(ValueError, "derived"):
                view_isolate._load_against_baseline(refs, {"view_id": strip_ref["id"], "mode": "STRIP"}, 1, 7)

            # Raw single view written with epoch=1 is refused when current epoch=2.
            raw_ref, _ = view_diag_finalize._write_one(
                refs, "Raw front", raw_png, provenance=None, camera_pub=None,
                extra_prov={"document_epoch": 1, "scene_uid": 7},
            )
            with self.assertRaisesRegex(ValueError, "document epoch"):
                view_isolate._load_against_baseline(refs, {"view_id": raw_ref["id"], "mode": "STRIP"}, 2, 7)
            with self.assertRaisesRegex(ValueError, "another scene"):
                view_isolate._load_against_baseline(refs, {"view_id": raw_ref["id"], "mode": "STRIP"}, 1, 8)
            ok = view_isolate._load_against_baseline(refs, {"view_id": raw_ref["id"], "mode": "STRIP"}, 1, 7)
            self.assertEqual(ok["view_id"], raw_ref["id"])

    def test_pair_hotspot_crop_fallback_is_contiguous_and_encodable(self):
        from angelo_agent import view_compare, view_diag_math, view_png
        pw, ph = 64, 48
        pair = np.zeros((ph, pw * 2 + view_compare.GAP, 4), dtype=np.uint8)
        pair[:, :, 3] = 255
        before_slice = np.ascontiguousarray(pair[:, :pw])
        after_slice = np.ascontiguousarray(pair[:, pw + view_compare.GAP:pw * 2 + view_compare.GAP])
        # Missing hotspot fallback must be contiguous and encodable.
        cropped, meta = view_diag_math.crop_hotspot_panel(after_slice, [], before_rgba=before_slice, rank=1)
        self.assertFalse(meta["cropped"])
        self.assertTrue(cropped.flags["C_CONTIGUOUS"])
        encoded = view_png.encode_png(cropped, cropped.shape[1], cropped.shape[0], bottom_up=False)
        self.assertTrue(encoded.startswith(b"\x89PNG"))
        # Rank unavailable fallback must also be contiguous and encodable.
        hs = [{"rank": 1, "bbox": [4, 4, 20, 20], "bbox_norm": [0.0, 0.0, 0.3, 0.3], "area_px": 256, "mean_delta": 80.0}]
        cropped2, meta2 = view_diag_math.crop_hotspot_panel(after_slice, hs, before_rgba=before_slice, rank=3)
        self.assertFalse(meta2["cropped"])
        self.assertEqual(meta2["reason"], "rank_unavailable")
        self.assertTrue(cropped2.flags["C_CONTIGUOUS"])
        encoded2 = view_png.encode_png(cropped2, cropped2.shape[1], cropped2.shape[0], bottom_up=False)
        self.assertTrue(encoded2.startswith(b"\x89PNG"))

    def test_subset_sheet_resolution_lock_gives_zero_false_diff(self):
        from angelo_agent import view_cache, view_diag_math, view_isolate, view_png
        # Draw a synthetic binary circle at 256x192 tile size (8-tile sheet tile dims).
        h, w = 192, 256
        yy, xx = np.ogrid[:h, :w]
        mask = (xx - w // 2) ** 2 + (yy - h // 2) ** 2 <= 50 ** 2
        sil = np.zeros((h, w, 4), dtype=np.uint8)
        sil[:, :, 3] = 255
        sil[mask, :3] = 255
        png = view_png.encode_png(sil, w, h, bottom_up=False)
        cam = {"location": [0, -5, 0], "rotation": [1.57, 0, 0], "ortho_scale": 2.5, "lens": 50.0, "type": "ORTHO"}
        view_cache.baselines.clear()
        axes8 = ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK_RIGHT", "BACK", "BACK_LEFT", "LEFT", "FRONT_LEFT"]
        tiles = [{"item": a, "item_key": view_isolate._item_key(a), "label": a, "png": png, "width": w, "height": h, "camera": cam}
                 for a in axes8]
        view_cache.baselines.put("sheet-8", epoch=1, scene_uid=1, shading="SILHOUETTE", is_sheet=True, tiles=tiles)
        locked = view_isolate.resolve_locked_sheet_cameras(
            {"against": {"view_id": "sheet-8"}, "views": ["FRONT", "BACK"]}, 1, 1)
        self.assertEqual(len(locked), 2)
        self.assertEqual(locked[0]["locked_tile_size"], (w, h))
        self.assertEqual(locked[1]["locked_tile_size"], (w, h))
        _, stats, _, sil_diff = view_diag_math.compute_silhouette_diff(sil, sil, draw_boxes=False)
        self.assertEqual(stats["changed_pct"], 0.0)
        self.assertEqual(sil_diff["iou"], 1.0)

    def test_fully_transparent_reference_reports_honest_metrics(self):
        from angelo_agent import view_diag_math
        ref = np.zeros((32, 32, 4), dtype=np.uint8)
        view = np.full((32, 32, 4), 200, dtype=np.uint8)
        view[:, :, 3] = 255
        _, stats, hs = view_diag_math.compute_diff_heatmap(ref, view, valid_mask=np.zeros((32, 32), dtype=bool))
        self.assertFalse(stats["identical"])
        self.assertTrue(stats["no_opaque_pixels"])
        self.assertEqual(stats["compared_pixels"], 0)
        self.assertEqual(stats["mean_abs_diff"], 0.0)
        self.assertEqual(stats["max_abs_diff"], 0)
        self.assertEqual(stats["p95_abs_diff"], 0.0)
        self.assertEqual(hs, [])

    def test_view_compare_fitted_strictly_respects_max_picture_pixels(self):
        from angelo_agent import view_compare
        pair_item = {"compare": view_compare.PAIR}
        for w, h in ((1704, 939), (1024, 1024), (1600, 1200), (2048, 2048), (1200, 1600)):
            fw, fh = view_compare.fitted(w, h, pair_item)
            total_w = fw * 2 + view_compare.GAP
            self.assertLessEqual(total_w, view_compare.MAX_PICTURE_SIDE)
            self.assertLessEqual(fh, view_compare.MAX_PICTURE_SIDE)
            self.assertLessEqual(total_w * fh, view_compare.MAX_PICTURE_PIXELS)

    def test_post_preview_precommit_validation_rejects_invalid_combinations(self):
        from angelo_agent import post_review
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"views": ["FRONT", "RIGHT", "BACK", "LEFT"], "sheet": False}})
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"views": ["FRONT", "FRONT"], "sheet": True}})
        with self.assertRaises(ValueError):
            post_review.validate_post({"preview": {"views": ["FRONT"], "shading": "DEPTH"}})
        # Valid 4-view sheet with $alias passes pre-commit validation cleanly.
        clean = post_review.validate_post({
            "preview": {"views": ["FRONT", "FRONT_RIGHT", "RIGHT", "BACK"], "sheet": True,
                        "shading": "SILHOUETTE", "targets": ["$hero"], "isolate": True},
        })
        self.assertTrue(clean["preview"]["sheet"])

    def test_small_preview_preserves_shading_and_binary_silhouette_pixels(self):
        from angelo_agent import post_review_guide, post_review_hooks
        h, w = 256, 256
        sil = np.zeros((h, w, 4), dtype=np.uint8)
        sil[:, :, 3] = 255
        sil[40:200, 60:180, :3] = 255
        small = post_review_guide._downscale_rgba(sil, max_side=128, nearest=True)
        self.assertEqual(set(np.unique(small[:, :, :3]).tolist()), {0, 255})

        merged = post_review_hooks.merge_small_preview_meta(
            {"id": "thumb-1", "path": "/tmp/t.png"},
            [{"id": "orig-1", "view_id": "orig-1", "shading": "SILHOUETTE", "silhouette": {"coverage_pct": 25.0}}],
        )
        self.assertEqual(merged["shading"], "SILHOUETTE")
        self.assertEqual(merged["view_id"], "orig-1")
        self.assertEqual(merged["thumbnail_id"], "thumb-1")

        # Atomic new_observation(label, data=...) path is used when supported.
        called = {}
        class _AtomicRefs:
            def new_observation(self, label, *, data=None):
                called["label"] = label
                called["data_len"] = len(data) if data else 0
                return {"id": "obs-atomic", "path": "/tmp/fake.png"}
        ref = post_review_guide._write_small_observation(_AtomicRefs(), small, label="Sil preview")
        self.assertEqual(called["label"], "Sil preview")
        self.assertGreater(called["data_len"], 0)
        self.assertEqual(ref["view_id"], "obs-atomic")

    def test_compact_and_handoff_receipts_preserve_post_views_and_post_preview(self):
        from angelo_agent import claude_outcomes, handoff_json, handoff_receipts
        sample = {
            "success": True, "final": True, "status": "committed",
            "checks": [{"passed": True, "status": "pass", "checks": [
                {"passed": True, "status": "pass", "kind": "dimensions", "observed": {"dimensions": [1, 2, 3]}},
            ]}],
            "post": {
                "ok": True, "completed": ["preview"],
                "preview": {
                    "attach": "small", "attached": True,
                    "views": [{"id": "t1", "view_id": "v1", "shading": "SILHOUETTE", "sheet": True,
                               "diff": {"changed_pct": 4.2}, "silhouette_diff": {"iou": 0.91}}],
                },
            },
            "post_views": [{
                "index": 0, "success": True, "shading": "MATCAP",
                "views": [{"id": "v2", "view_id": "v2", "shading": "MATCAP", "sheet": True,
                           "against": {"view_id": "v1", "mode": "HEATMAP"}, "diff": {"changed_pct": 1.5}}],
            }],
        }
        c_rec = claude_outcomes.compact_receipt("angelo_scene_program", sample)
        h_rec = handoff_receipts.compact_receipt("angelo_scene_program", sample, budget=handoff_json.HandoffBudget(100000))
        self.assertIsNone(h_rec.reason)
        self.assertEqual(h_rec.value, c_rec)
        self.assertEqual(c_rec["post"]["preview"]["views"][0]["view_id"], "v1")
        self.assertEqual(c_rec["post"]["preview"]["views"][0]["shading"], "SILHOUETTE")
        self.assertEqual(c_rec["post_views"][0]["views"][0]["view_id"], "v2")

        c_terse = claude_outcomes.terse_receipt("angelo_scene_program", sample)
        h_terse = handoff_receipts.terse_receipt("angelo_scene_program", sample, budget=handoff_json.HandoffBudget(100000))
        self.assertIsNone(h_terse.reason)
        self.assertEqual(h_terse.value, c_terse)
        self.assertIn("post_views", h_terse.value)
        self.assertIn("post", h_terse.value)

    def test_annotate_preserved_on_strip_and_hotspot_crop_without_polluting_diff(self):
        import uuid
        from angelo_agent import view_cache, view_diag_finalize, view_png
        base = np.full((64, 64, 4), 100, dtype=np.uint8)
        base[:, :, 3] = 255
        after = base.copy()
        after[16:36, 16:36, :3] = 230
        base_png = view_png.encode_png(base, 64, 64, bottom_up=False)
        after_png = view_png.encode_png(after, 64, 64, bottom_up=False)
        cam = {"location": [0, -5, 0], "rotation": [1.57, 0, 0], "ortho_scale": 2.0, "lens": 50.0, "type": "ORTHO"}

        with tempfile.TemporaryDirectory(prefix="angelo-r2-ann-") as tmp:
            refs = ReferenceStore(tmp, str(uuid.uuid4()))
            view_cache.baselines.clear()
            view_cache.baselines.put("v-base", epoch=1, scene_uid=1, shading="SOLID", is_sheet=False,
                                     png=base_png, width=64, height=64, camera=cam)
            # 1) STRIP + annotate=["GRID"] on identical frame must keep changed_pct == 0.0 while AFTER panel shows grid!
            plans = [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}]
            views_strip, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, plans, [base_png],
                {"shading": "SOLID", "annotate": ["grid"], "against": {"view_id": "v-base", "mode": "STRIP"},
                 "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            self.assertEqual(views_strip[0]["diff"]["changed_pct"], 0.0)
            strip_rgba = _decode_png_bytes_rgba(Path(views_strip[0]["path"]).read_bytes())
            # Compare BEFORE panel vs AFTER panel pixels inside the strip — AFTER must contain GRID lines!
            panel_w = (strip_rgba.shape[1] - 2 * 6) // 3
            before_p = strip_rgba[28:, :panel_w, :3]
            after_p = strip_rgba[28:, panel_w + 6:2 * panel_w + 6, :3]
            self.assertGreater(int(np.count_nonzero(np.any(before_p != after_p, axis=2))), 0)

            # 2) Hotspot crop + annotate=["grid"] on changed frame must still annotate the magnified AFTER panel!
            plans2 = [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}]
            views_hs, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, plans2, [after_png],
                {"shading": "SOLID", "annotate": ["grid"], "against": {"view_id": "v-base", "mode": "STRIP"},
                 "crop": {"hotspot": 1, "pad": 0.15}, "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            self.assertTrue(views_hs[0]["hotspot_crop"]["cropped"])

    def test_compact_mcp_budget_under_20480_and_live_windows_compliance(self):
        from angelo_agent import external_mcp_tools
        from test_native_live_windows import direct_walks, native_hwnd_sites
        compact_tools = external_mcp_tools.app_tools("compact")["tools"]
        compact_bytes = len(json.dumps(compact_tools, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(compact_bytes, 20480)
        ops_path = ADDONS_CORE / "angelo_agent" / "char_precision_extra_ops.py"
        ops_src = ops_path.read_text(encoding="utf-8")
        self.assertEqual(direct_walks(ops_src, native_hwnd_sites(ops_src, "scripts/addons_core/angelo_agent/char_precision_extra_ops.py")), [])
        self.assertIn("check_existing=False", ops_src)
        self.assertNotIn("img.reload()", ops_src)

    def test_isolate_targets_catches_unexpected_newly_selected_object(self):
        from angelo_agent import view_isolate
        class _Obj:
            def __init__(self, uid, name, sel=False):
                self.session_uid = uid
                self.name = name
                self.type = "MESH"
                self.hide_viewport = False
                self._sel = sel
            def select_get(self, view_layer=None): return self._sel
            def select_set(self, v, view_layer=None): self._sel = bool(v)
        o1, o2 = _Obj(1, "Hero", True), _Obj(2, "Prop", False)
        layer = SimpleNamespace(objects=SimpleNamespace(active=o1, __iter__=lambda self: iter([o1, o2])))
        # Make layer.objects iterable cleanly
        class _LO(list):
            def __init__(self, items, active):
                super().__init__(items)
                self.active = active
        layer = SimpleNamespace(objects=_LO([o1, o2], o1))
        win = SimpleNamespace(scene=SimpleNamespace(objects=[o1, o2]), view_layer=layer)
        with view_isolate.isolate_targets(win, [o1]):
            o2.select_set(True, view_layer=layer)
        self.assertFalse(o2.select_get(view_layer=layer))

    def test_narrow_8_panel_headers_keep_percentages_and_honest_colorbar(self):
        from angelo_agent import view_compare, view_diag_math
        # Test both standard 8-tile and extreme narrow 256px 12-tile headers (60px tile width).
        for count, tw, th in ((8, 160, 120), (12, 64, 64)):
            tile = np.full((th, tw, 4), 40, dtype=np.uint8)
            tile[:, :, 3] = 255
            sheet_a, _ = view_diag_math.compose_contact_sheet(
                [("FRONT_RIGHT 13.1%", tile) for _ in range(count)],
                tile_meta=[{"colorbar_max": 120} for _ in range(count)],
            )
            sheet_b, _ = view_diag_math.compose_contact_sheet(
                [("FRONT_RIGHT 99.9%", tile) for _ in range(count)],
                tile_meta=[{"colorbar_max": 120} for _ in range(count)],
            )
            self.assertFalse(np.array_equal(sheet_a, sheet_b), f"{count}-panel {tw}x{th} headers must not truncate 13.1% vs 99.9%")
        # Extreme tall/thin aspect ratios strictly obey MAX_PICTURE_SIDE and MAX_PICTURE_PIXELS.
        for w, h in ((1, 500000), (100, 3000), (1704, 939)):
            fw, fh = view_compare.fitted(w, h, {"compare": view_compare.PAIR})
            self.assertLessEqual(fw * 2 + view_compare.GAP, view_compare.MAX_PICTURE_SIDE)
            self.assertLessEqual(fh, view_compare.MAX_PICTURE_SIDE)
            self.assertLessEqual((fw * 2 + view_compare.GAP) * fh, view_compare.MAX_PICTURE_PIXELS)

    def test_production_provenance_and_real_eviction_refuse_all_derived_composites(self):
        import uuid
        from angelo_agent import view_cache, view_diag_finalize, view_isolate, view_png
        base = np.full((64, 64, 4), 90, dtype=np.uint8)
        base[:, :, 3] = 255
        base_png = view_png.encode_png(base, 64, 64, bottom_up=False)
        cam = {"projection": "ORTHOGRAPHIC", "view_matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, -5], [0, 0, 0, 1]],
               "projection_matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]],
               "matrix_world": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 5], [0, 0, 0, 1]], "aspect": 1.0, "details": {}}
        prov = {"schema": "angelo.provenance.v1", "kind": "view", "extra": {}}

        with tempfile.TemporaryDirectory(prefix="angelo-r3-prov-") as tmp:
            refs = ReferenceStore(tmp, str(uuid.uuid4()))
            view_cache.baselines.clear()
            view_cache.cameras.clear()

            # 1) Plain raw single view with real provenance -> accepted on same epoch/scene, refused on wrong epoch/scene!
            v_raw, _, emb = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [base_png], {"shading": "SOLID", "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, provenance=prov, epoch=1, scene_uid=7,
            )
            self.assertTrue(emb)
            # Evict baselines completely (simulate >16 later observations).
            view_cache.baselines.clear()
            with self.assertRaisesRegex(ValueError, "document epoch"):
                view_isolate._load_against_baseline(refs, v_raw[0]["view_id"], 2, 7)
            with self.assertRaisesRegex(ValueError, "another scene"):
                view_isolate._load_against_baseline(refs, v_raw[0]["view_id"], 1, 8)
            ok_raw = view_isolate._load_against_baseline(refs, v_raw[0]["view_id"], 1, 7)
            self.assertEqual(ok_raw["view_id"], v_raw[0]["view_id"])

            # 2) Annotated single view, cropped single view, and diff contact sheet with real provenance -> ALL refused after eviction!
            v_ann, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [base_png], {"shading": "SOLID", "annotate": ["grid"], "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, provenance=prov, epoch=1, scene_uid=7,
            )
            v_crop, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [base_png], {"shading": "SOLID", "crop": {"grid": "B2"}, "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, provenance=prov, epoch=1, scene_uid=7,
            )
            v_sheet, sc_store, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [
                    {"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None},
                    {"item": "BACK", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None},
                ],
                [base_png, base_png], {"shading": "SOLID", "sheet": True, "isolate": False},
                public_camera_fn=lambda c: c, provenance=prov, epoch=1, scene_uid=7,
            )
            for k, v in sc_store.items():
                view_cache.cameras.remember(k, v)
            view_cache.baselines.clear()
            for vid in (v_ann[0]["view_id"], v_crop[0]["view_id"], v_sheet[0]["view_id"]):
                with self.assertRaisesRegex(ValueError, "derived|evicted|cached"):
                    view_isolate._load_against_baseline(refs, vid, 1, 7)

    def test_annotated_silhouette_strip_heatmap_header_and_ref_sheet_hotspot_crops(self):
        import uuid
        from angelo_agent import view_cache, view_compare, view_diag_finalize, view_diag_render, view_png
        sil_a = np.zeros((64, 64, 4), dtype=np.uint8)
        sil_a[:, :, 3] = 255
        sil_a[16:48, 16:48, :3] = 255
        sil_b = sil_a.copy()
        sil_b[20:44, 44:56, :3] = 255
        png_a = view_png.encode_png(sil_a, 64, 64, bottom_up=False)
        png_b = view_png.encode_png(sil_b, 64, 64, bottom_up=False)
        cam = {"projection": "ORTHOGRAPHIC", "view_matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, -5], [0, 0, 0, 1]],
               "projection_matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]],
               "matrix_world": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 5], [0, 0, 0, 1]], "aspect": 1.0, "details": {}}

        with tempfile.TemporaryDirectory(prefix="angelo-r3-silann-") as tmp:
            refs = ReferenceStore(tmp, str(uuid.uuid4()))
            view_cache.baselines.clear()
            view_cache.baselines.put("v-sil", epoch=1, scene_uid=1, shading="SILHOUETTE", is_sheet=False,
                                     png=png_a, width=64, height=64, camera=cam)
            # 1) SILHOUETTE + against(STRIP) + annotate=["grid"] must NOT crash and BEFORE panel stays strictly binary {0, 255}!
            v_sil_strip, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [png_b], {"shading": "SILHOUETTE", "annotate": ["grid"],
                          "against": {"view_id": "v-sil", "mode": "STRIP"}, "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            self.assertIn("silhouette_diff", v_sil_strip[0])
            rgba_strip = _decode_png_bytes_rgba(Path(v_sil_strip[0]["path"]).read_bytes())
            hh = view_diag_render.header_height_for(64, rgba_strip.shape[1])
            before_sil = rgba_strip[hh:, :64, :3]
            self.assertTrue(set(np.unique(before_sil).tolist()).issubset({0, 255}))

            # 2) HEATMAP + annotate=["grid"] must NOT overwrite header bar pixels!
            v_hm_plain, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [png_b], {"shading": "SOLID", "against": {"view_id": "v-sil", "mode": "HEATMAP"},
                          "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            v_hm_ann, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [png_b], {"shading": "SOLID", "annotate": ["grid"],
                          "against": {"view_id": "v-sil", "mode": "HEATMAP"}, "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            hm_plain = _decode_png_bytes_rgba(Path(v_hm_plain[0]["path"]).read_bytes())
            hm_ann = _decode_png_bytes_rgba(Path(v_hm_ann[0]["path"]).read_bytes())
            hh_hm = view_diag_render.header_height_for(64, hm_plain.shape[1])
            self.assertTrue(np.array_equal(hm_plain[:hh_hm], hm_ann[:hh_hm]), "HEATMAP header bar must stay untouched by annotate")
            self.assertFalse(np.array_equal(hm_plain[hh_hm:], hm_ann[hh_hm:]), "HEATMAP body must reflect annotate=['grid']")

            # 3) Reference PAIR hotspot crop + annotate=["grid"] differs from un-annotated reference PAIR hotspot crop!
            pair_rgba = np.zeros((64, 64 * 2 + view_compare.GAP, 4), dtype=np.uint8)
            pair_rgba[:, :, 3] = 255
            pair_rgba[:, :64] = sil_a
            pair_rgba[:, 64 + view_compare.GAP:] = sil_b
            pair_png = view_png.encode_png(pair_rgba, pair_rgba.shape[1], 64, bottom_up=False)
            ref_hs = [{"rank": 1, "region": [0.65, 0.3, 0.9, 0.7], "area_px": 256, "mean_delta": 120.0, "score": 0.5}]
            plan_pair = {"item": {"axis": "FRONT", "reference": "r1", "compare": "PAIR"}, "camera": dict(cam),
                         "width": 64, "height": 64, "cached": None, "pair": {"id": "r1", "source_size": [64, 64]},
                         "outline": {"hotspots": ref_hs}}
            vp_plain, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [dict(plan_pair)], [pair_png],
                {"shading": "SOLID", "crop": {"hotspot": 1, "pad": 0.15}, "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            vp_ann, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [dict(plan_pair)], [pair_png],
                {"shading": "SOLID", "annotate": ["grid"], "crop": {"hotspot": 1, "pad": 0.15}, "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            self.assertNotEqual(Path(vp_plain[0]["path"]).read_bytes(), Path(vp_ann[0]["path"]).read_bytes())

            # 4) Sheet hotspot crop + annotate=["grid"] also differs from un-annotated sheet hotspot crop!
            view_cache.baselines.put("sheet-hs", epoch=1, scene_uid=1, shading="SOLID", is_sheet=True, tiles=[
                {"item": "FRONT", "item_key": "FRONT", "label": "FRONT", "png": png_a, "width": 64, "height": 64, "camera": cam},
                {"item": "BACK", "item_key": "BACK", "label": "BACK", "png": png_a, "width": 64, "height": 64, "camera": cam},
            ])
            sh_plans = [
                {"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None},
                {"item": "BACK", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None},
            ]
            vs_plain, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [dict(p) for p in sh_plans], [png_b, png_b],
                {"shading": "SOLID", "against": {"view_id": "sheet-hs", "mode": "HEATMAP"},
                 "crop": {"hotspot": 1, "pad": 0.15}, "sheet": True, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            vs_ann, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [dict(p) for p in sh_plans], [png_b, png_b],
                {"shading": "SOLID", "annotate": ["grid"], "against": {"view_id": "sheet-hs", "mode": "HEATMAP"},
                 "crop": {"hotspot": 1, "pad": 0.15}, "sheet": True, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            self.assertNotEqual(Path(vs_plain[0]["path"]).read_bytes(), Path(vs_ann[0]["path"]).read_bytes())

    def test_program_admission_rejects_duplicate_and_undeclared_post_preview_aliases(self):
        from angelo_agent import tool_specs
        base_prog = {
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive",
                            "parameters": {"primitive": "CUBE", "name": "Box", "alias": "$box", "size": 1.0}}],
        }
        with self.assertRaisesRegex(ValueError, "Repeated view target"):
            tool_specs.validate_call("angelo_scene_program", dict(
                base_prog, post={"preview": {"views": ["FRONT"], "targets": ["$box", "$box"]}},
            ))
        with self.assertRaisesRegex(ValueError, "unknown alias"):
            tool_specs.validate_call("angelo_scene_program", dict(
                base_prog, post={"preview": {"views": ["FRONT"], "targets": ["$missing"]}},
            ))
        ok = tool_specs.validate_call("angelo_scene_program", dict(
            base_prog, post={"preview": {"views": ["FRONT", "RIGHT"], "sheet": True, "targets": ["$box"]}},
        ))
        self.assertEqual(ok["post"]["preview"]["targets"], ["$box"])

    def test_oversized_provenance_fail_closed_heatmap_crops_and_camera_reuse_cleanliness(self):
        import uuid
        from angelo_agent import view_cache, view_diag_finalize, view_diag_math, view_diag_render, view_isolate, view_png
        base = np.zeros((64, 64, 4), dtype=np.uint8)
        base[:, :, 3] = 255
        base[16:48, 16:48, :3] = 255
        after = base.copy()
        after[20:44, 44:56, :3] = 255
        png_a = view_png.encode_png(base, 64, 64, bottom_up=False)
        png_b = view_png.encode_png(after, 64, 64, bottom_up=False)
        cam = {"projection": "ORTHOGRAPHIC", "view_matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, -5], [0, 0, 0, 1]],
               "projection_matrix": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]],
               "matrix_world": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 5], [0, 0, 0, 1]], "aspect": 1.0, "details": {}}
        huge_prov = {"schema": "angelo.provenance.v1", "kind": "view", "extra": {"blob": "x" * (4 * 1024 * 1024 + 8192)}}

        with tempfile.TemporaryDirectory(prefix="angelo-r4-edge-") as tmp:
            refs = ReferenceStore(tmp, str(uuid.uuid4()))
            view_cache.baselines.clear()
            view_cache.cameras.clear()

            # 1) >4 MiB provenance chunk still keeps bounded angelo_view_meta readable -> evicted ANNOTATED & wrong epoch refused!
            v_huge_ann, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [png_a], {"shading": "SOLID", "annotate": ["grid"], "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, provenance=huge_prov, epoch=1, scene_uid=7,
            )
            v_huge_raw, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                [png_a], {"shading": "SOLID", "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, provenance=huge_prov, epoch=1, scene_uid=7,
            )
            view_cache.baselines.clear()
            with self.assertRaisesRegex(ValueError, "derived|evicted"):
                view_isolate._load_against_baseline(refs, v_huge_ann[0]["view_id"], 1, 7)
            with self.assertRaisesRegex(ValueError, "document epoch"):
                view_isolate._load_against_baseline(refs, v_huge_raw[0]["view_id"], 2, 7)
            self.assertEqual(view_isolate._load_against_baseline(refs, v_huge_raw[0]["view_id"], 1, 7)["view_id"],
                             v_huge_raw[0]["view_id"])

            # 2) Completely untagged disk PNG fails closed (cannot silently pass disk fallback).
            bare_ref = refs.new_observation("Untagged", data=png_a)
            with self.assertRaisesRegex(ValueError, "verifiable layout/ownership metadata"):
                view_isolate._load_against_baseline(refs, bare_ref["id"], 1, 7)

            # 3) HEATMAP + non-hotspot grid crop (B2) crops BOTH SOLID and SILHOUETTE heatmaps, and SILHOUETTE header color matches plain!
            view_cache.baselines.put("v-base-hm", epoch=1, scene_uid=1, shading="SILHOUETTE", is_sheet=False,
                                     png=png_a, width=64, height=64, camera=cam)
            for sh in ("SOLID", "SILHOUETTE"):
                v_plain, _, _ = view_diag_finalize.finalize_diagnostic_views(
                    refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                    [png_b], {"shading": sh, "against": {"view_id": "v-base-hm", "mode": "HEATMAP"},
                              "sheet": False, "isolate": False},
                    public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
                )
                v_crop, _, _ = view_diag_finalize.finalize_diagnostic_views(
                    refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                    [png_b], {"shading": sh, "against": {"view_id": "v-base-hm", "mode": "HEATMAP"},
                              "crop": {"grid": "B2"}, "sheet": False, "isolate": False},
                    public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
                )
                v_ann, _, _ = view_diag_finalize.finalize_diagnostic_views(
                    refs, [{"item": "FRONT", "camera": dict(cam), "width": 64, "height": 64, "cached": None, "pair": None}],
                    [png_b], {"shading": sh, "annotate": ["grid"], "against": {"view_id": "v-base-hm", "mode": "HEATMAP"},
                              "sheet": False, "isolate": False},
                    public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
                )
                plain_img = _decode_png_bytes_rgba(Path(v_plain[0]["path"]).read_bytes())
                crop_img = _decode_png_bytes_rgba(Path(v_crop[0]["path"]).read_bytes())
                ann_img = _decode_png_bytes_rgba(Path(v_ann[0]["path"]).read_bytes())
                self.assertNotEqual(Path(v_plain[0]["path"]).read_bytes(), Path(v_crop[0]["path"]).read_bytes(),
                                    f"{sh} HEATMAP with crop B2 must differ from uncropped")
                hh = view_diag_render.header_height_for(64, plain_img.shape[1])
                self.assertTrue(np.array_equal(plain_img[:hh], ann_img[:hh]),
                                f"{sh} HEATMAP annotated header must match plain header pixel-for-pixel")

            # 4) Reusing a camera dict carrying derived_layout + sheet_rects strips all stale sheet/derived keys!
            reused_plan = {"item": "FRONT",
                           "camera": dict(cam, derived_layout="CONTACT_SHEET", sheet_rects=[[0, 0, 64, 64]],
                                          content_rects=[[0, 0, 64, 64]], sheet_items=["FRONT"], sheet_cameras=[cam]),
                           "width": 64, "height": 64, "cached": None, "pair": None}
            v_reused, _, _ = view_diag_finalize.finalize_diagnostic_views(
                refs, [reused_plan], [png_a], {"shading": "SOLID", "sheet": False, "isolate": False},
                public_camera_fn=lambda c: c, epoch=1, scene_uid=1,
            )
            for k in ("derived_layout", "sheet_rects", "content_rects", "sheet_items", "sheet_cameras"):
                self.assertNotIn(k, reused_plan["camera"])
            self.assertNotIn("derived_layout", view_cache.baselines.resolve(v_reused[0]["view_id"], epoch=1, scene_uid=1)["camera"])

            # 5) Malformed / unknown / null / non-string derived_layout in compact angelo_view_meta fails closed without TypeError!
            prov_strip = {"schema": "angelo.provenance.v1", "kind": "view",
                          "extra": {"derived_layout": "STRIP", "document_epoch": 1, "scene_uid": 7}}
            from angelo_agent import review_provenance
            for bad_val in ("UNKNOWN", None, [], {}):
                raw_tampered = review_provenance.embed_png_provenance(png_a, prov_strip)
                raw_tampered = view_png.inject_png_text_chunk(
                    raw_tampered, "angelo_view_meta",
                    json.dumps({"derived_layout": bad_val, "document_epoch": 1, "scene_uid": 7}),
                )
                bad_ref = refs.new_observation("Tampered", data=raw_tampered)
                with self.assertRaisesRegex(ValueError, "derived"):
                    view_isolate._load_against_baseline(refs, bad_ref["id"], 1, 7)

            # 5b) Aggregate metadata 1 byte over 4 MiB (each chunk <= 4 MiB) still reads provenance independently!
            compact_ok = json.dumps({"document_epoch": 1, "scene_uid": 7}, separators=(",", ":"))
            prov_edge = {"schema": "angelo.provenance.v1", "kind": "view",
                         "extra": {"derived_layout": "STRIP", "document_epoch": 1, "scene_uid": 7, "blob": ""}}
            base_len = len(json.dumps(prov_edge, sort_keys=True, separators=(",", ":")).encode("utf-8"))
            prov_edge["extra"]["blob"] = "a" * (view_png._MAX_TOTAL_TEXT_BYTES - len(compact_ok) + 1 - base_len)
            edge_png = review_provenance.embed_png_provenance(png_a, prov_edge)
            edge_png = view_png.inject_png_text_chunk(edge_png, "angelo_view_meta", compact_ok)
            edge_ref = refs.new_observation("AggregateEdge", data=edge_png)
            with self.assertRaisesRegex(ValueError, "derived"):
                view_isolate._load_against_baseline(refs, edge_ref["id"], 1, 7)

        # 6) 48px-wide actual 256px 12-view tile headers distinguish 13.1% vs 13.9%!
        tiny_tile = np.full((48, 48, 4), 40, dtype=np.uint8)
        tiny_tile[:, :, 3] = 255
        s1, _ = view_diag_math.compose_contact_sheet([("FRONT_RIGHT 13.1%", tiny_tile) for _ in range(12)])
        s2, _ = view_diag_math.compose_contact_sheet([("FRONT_RIGHT 13.9%", tiny_tile) for _ in range(12)])
        self.assertFalse(np.array_equal(s1, s2), "48px 12-tile header must distinguish 13.1% vs 13.9%")


if __name__ == "__main__":
    unittest.main()
