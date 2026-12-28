# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (no Blender required) for Angelo v4.0.0 garment tailoring, closures, darts, sizing, sleeves & undersleeve."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import json
import math
import sys
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import (  # noqa: E402
    garment_darts as darts,
    garment_interlining as il,
    garment_pattern_templates as tmpl,
    garment_studio_spec as spec,
)
from test_native_cloth_refit import _make_synthetic_humanoid_cloud  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


def _make_fake_vg_obj(n_verts, *, piece_cfg=None, vgroups=None, panel_ids=None, pattern_meta=None):
    """Build a lightweight Blender-like mesh/object stub for testing garment_interlining without bpy."""
    vg_objs = {}
    vg_list = []
    for idx, (name, weights) in enumerate((vgroups or {}).items()):
        vg = types.SimpleNamespace(name=name, index=idx)
        vg_objs[name] = (vg, weights)
        vg_list.append(vg)

    class _VGColl:
        def __contains__(self, k): return k in vg_objs
        def __getitem__(self, k): return vg_objs[k][0]
        def get(self, k, d=None): return vg_objs[k][0] if k in vg_objs else d

    verts = []
    for vi in range(n_verts):
        gs = []
        for _name, (vg, weights) in vg_objs.items():
            w = float(weights.get(vi, 0.0)) if isinstance(weights, dict) else float(weights[vi])
            if w > 0.0:
                gs.append(types.SimpleNamespace(group=vg.index, weight=w))
        verts.append(types.SimpleNamespace(index=vi, groups=gs))

    attrs = {}
    polys = []
    if panel_ids is not None:
        class _AttrData:
            def __init__(self, vals): self._v = vals
            def __len__(self): return len(self._v)
            def foreach_get(self, _k, arr): arr[:] = self._v
        attrs[spec.ATTR_PANEL_ID] = types.SimpleNamespace(data=_AttrData(panel_ids))
        for pi, _pid in enumerate(panel_ids):
            v0 = min(n_verts - 1, pi)
            polys.append(types.SimpleNamespace(vertices=(v0,)))

    class _Mesh(dict):
        pass

    mesh = _Mesh()
    mesh.vertices = verts
    mesh.polygons = polys
    mesh.attributes = attrs
    if piece_cfg is not None:
        mesh["angelo_piece_physics"] = json.dumps(piece_cfg)
    if pattern_meta is not None:
        mesh[spec.PATTERN_META_PROP] = json.dumps(pattern_meta)
    return types.SimpleNamespace(data=mesh, vertex_groups=_VGColl())


def _build_cylinder_arm_body(frame):
    """Build a triangulated humanoid body mesh with dense upper-arm sleeves for undersleeve geometry tests."""
    verts, faces = [], []
    # Simple torso tube
    n_t, n_r = 12, 8
    for ir in range(n_r):
        z = frame.z_min + (0.35 + 0.50 * ir / (n_r - 1)) * frame.height
        for it in range(n_t):
            th = math.tau * it / n_t
            verts.append([frame.center_x + 0.14 * math.cos(th), frame.center_y + 0.10 * math.sin(th), z])
    for ir in range(n_r - 1):
        for it in range(n_t):
            jn = (it + 1) % n_t
            a, b = ir * n_t + it, ir * n_t + jn
            c, d = (ir + 1) * n_t + jn, (ir + 1) * n_t + it
            faces.append((a, b, c, d))

    # Left and right dense arm tubes following frame.arm_paths
    for side, sgn in (("l", 1.0), ("r", -1.0)):
        sh, el, wr = frame.arm_paths[side]
        r_sh, r_el, r_wr = frame.arm_radii[side]
        up = el - sh
        fo = wr - el
        up_l, fo_l = float(np.linalg.norm(up)), float(np.linalg.norm(fo))
        u_up, u_fo = up / up_l, fo / fo_l
        base_v = len(verts)
        n_rings, n_seg = 15, 12
        for ir in range(n_rings):
            s = (up_l + fo_l) * (ir / float(n_rings - 1))
            pt = sh + min(s, up_l) * u_up + max(0.0, s - up_l) * u_fo
            ax = u_up if s <= up_l else u_fo
            rad = float(np.interp(s, [0.0, up_l, up_l + fo_l], [r_sh, r_el, r_wr]))
            ref = np.array([0.0, -1.0, 0.0])
            o1 = np.cross(ref, ax) * sgn
            o1 /= max(float(np.linalg.norm(o1)), 1e-8)
            o2 = np.cross(ax, o1) * sgn
            o2 /= max(float(np.linalg.norm(o2)), 1e-8)
            for iseg in range(n_seg):
                phi = math.tau * iseg / n_seg
                p = pt + rad * (math.cos(phi) * o1 + math.sin(phi) * o2)
                verts.append(p.tolist())
        for ir in range(n_rings - 1):
            for iseg in range(n_seg):
                jn = (iseg + 1) % n_seg
                a = base_v + ir * n_seg + iseg
                b = base_v + ir * n_seg + jn
                c = base_v + (ir + 1) * n_seg + jn
                d = base_v + (ir + 1) * n_seg + iseg
                faces.append((a, b, c, d))
    return np.asarray(verts, dtype=np.float64), faces


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class V400GarmentTailoringHostTests(unittest.TestCase):
    def setUp(self):
        from angelo_agent.cloth_refit_align import infer_body_frame

        cloud, bones = _make_synthetic_humanoid_cloud(height=1.70, torso_rx=0.145, arm_angle_deg=40.0)
        self.frame = infer_body_frame(cloud, bones)

    def test_1_closure_exclusion_in_placement_and_filter(self):
        from angelo_agent.garment_pattern_graph import tessellate_panel_2d
        from angelo_agent.garment_pattern_placement import place_panel_3d, resolve_graph_seams

        jg = tmpl.build_template_graph("TAILORED_JACKET", body_frame=self.frame)
        panel_meshes, cur = [], 0
        for pid, panel in enumerate(jg["panels"]):
            tess = tessellate_panel_2d(panel, mesh_resolution_mm=28.0)
            pts_3d = place_panel_3d(tess["pts_2d_m"], panel, self.frame, panel_index=pid)
            panel_meshes.append({
                "id": panel["id"], "pid": pid, "panel": panel, "vert_offset": cur,
                "n_orig_edges": len(panel["outline_mm"]), "pts_3d": pts_3d, **tess,
            })
            cur += len(tess["pts_2d_m"])
        all_3d = np.vstack([pm["pts_3d"] for pm in panel_meshes])
        sr = resolve_graph_seams(jg, panel_meshes, verts_3d=all_3d)

        # Button pairs MUST be tagged separately and NEVER merged into weldable_stitches!
        self.assertGreaterEqual(len(sr["button_pairs"]), 2)
        self.assertGreaterEqual(len(sr["closure_pairs"]), 2)
        self.assertTrue(all(cp["kind"] == "BUTTON" for cp in sr["closure_pairs"]))
        btn_set = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in sr["button_pairs"]}
        weld_set = {(min(int(a), int(b)), max(int(a), int(b))) for a, b in sr["weldable_stitches"]}
        self.assertTrue(btn_set.isdisjoint(weld_set), "Button closures leaked into weldable_stitches!")
        self.assertGreater(len(sr["weldable_stitches"]), 30)

        # filter_weldable_seam_pairs excludes button_pairs, zipper_pairs, closure_pairs, tagged dicts & fasteners
        meta = {
            "seam_pairs": [[0, 1], [2, 3], [4, 5], {"a": 6, "b": 7, "kind": "BUTTON"}, [8, 9]],
            "seam_pair_ids": ["side_l", "btn_1", "zip_1", "btn_2", "fast_1"],
            "button_pairs": [[2, 3]],
            "zipper_pairs": [[4, 5]],
        }
        w_pairs, w_ids = darts.filter_weldable_seam_pairs(meta, extra_fasteners=[{"button_vert": 8, "hole_vert": 9}])
        self.assertEqual(w_pairs, [[0, 1]])
        self.assertEqual(w_ids, ["side_l"])

    def test_2_settling_defaults_and_painted_interlining_fix(self):
        import ast

        self.assertGreaterEqual(spec.DEFAULT_STUDIO_SIM_STEPS, 90)
        self.assertEqual(spec.GARMENT_SEW_DRAPE_SCHEMA["properties"]["sim_steps"]["default"], spec.DEFAULT_STUDIO_SIM_STEPS)
        sim_src = (ROOT / "scripts/addons_core/angelo_agent/garment_pattern_sim.py").read_text(encoding="utf-8")
        sim_fn = next(
            n for n in ast.parse(sim_src).body
            if isinstance(n, ast.FunctionDef) and n.name == "simulate_pattern_graph_garment"
        )
        kw_defaults = {a.arg: d for a, d in zip(sim_fn.args.kwonlyargs, sim_fn.args.kw_defaults)}
        self.assertGreaterEqual(ast.literal_eval(kw_defaults["frames"]), 32)

        # Regression test: painted angelo_interlining MUST still apply when piece_cfg exists without whole-piece interlining!
        obj = _make_fake_vg_obj(
            6,
            piece_cfg={"elastic_shrink": 0.96, "per_panel": {"Collar": {"interlining": "HEAVY_CANVAS_COLLAR"}}},
            vgroups={"angelo_interlining": {0: 1.0, 1: 0.5}, "angelo_lapel": {2: 1.0}},
            panel_ids=[0, 0, 0, 1, 1, 1],
            pattern_meta={"panel_names": ["Front", "Collar"]},
        )
        smap = il.extract_mesh_structure_maps(obj, 6, panel_names=("Front", "Collar"))
        self.assertTrue(smap["has_structure"])
        # Painted interlining on vert 0 (Front panel, no whole-piece interlining!) must stiffen cleanly
        self.assertGreater(float(smap["stiff_mult"][0]), 1.8)
        self.assertGreater(float(smap["bend_mult"][0]), 8.0)
        # Half-weight painted vert 1 gets proportional stiffening
        self.assertGreater(float(smap["bend_mult"][1]), 4.0)
        self.assertLess(float(smap["bend_mult"][1]), float(smap["bend_mult"][0]))
        # Lapel group on vert 2 also stiffens
        self.assertGreater(float(smap["bend_mult"][2]), 3.0)
        # Per-panel Collar (verts 3..5) gets HEAVY_CANVAS_COLLAR
        self.assertGreaterEqual(float(smap["bend_mult"][3]), 14.0)

        # Verify dynamic settle tail in step_session_until_settled reserves >= 16 post-sew settle frames!
        from angelo_agent.deformable_solver_core import DeformableSimSession
        verts = np.array([[i * 0.04, 0.0, 1.0 + j * 0.04] for j in range(4) for i in range(4)], dtype=np.float64)
        tris, edges = [], []
        for j in range(3):
            for i in range(3):
                a, b, c, d = j * 4 + i, j * 4 + i + 1, (j + 1) * 4 + i + 1, (j + 1) * 4 + i
                tris.extend(((a, b, c), (a, c, d)))
                edges.extend(((a, b), (b, c), (c, a), (c, d), (d, a)))
        seams = np.array([[0, 3]], dtype=np.int32)
        sess = DeformableSimSession(
            verts, np.asarray(tris, np.int32), np.unique(np.sort(np.asarray(edges, np.int32), axis=1), axis=0),
            role="CLOTH", loose_stitch_edges=seams, pin_indices=[12, 13, 14, 15],
            compute_backend="NUMPY", optimizer_mode="ANALYTICAL", self_collision=False, enable_dat=False,
        )
        try:
            # Force tight settle_tol_mm so it runs full tail after sewing finishes.
            res = il.step_session_until_settled(
                sess, max_frames=16, dt=1.0 / 24.0, substeps=2, iterations=4,
                settle_tol_mm=1e-6, min_gravity_frames=4, sew_max_frames=6, min_settle_tail=16,
            )
            self.assertGreaterEqual(res["gravity_frames_run"], 16, f"Expected >= 16 post-sew settle frames, got {res}")
        finally:
            sess.close()

    def test_3_real_geometric_darts_blazer_tailoring_and_sml_grading(self):
        from angelo_agent.garment_patterns_2d import draft_parametric_garment
        from angelo_agent.garment_tailoring import enhance_tailored_studio_draft

        # A. Studio tailored blazer includes lapels, collar stand, chest canvas & separate button closure
        d0 = draft_parametric_garment(self.frame, "TAILORED_BLAZER")
        d1, ex = enhance_tailored_studio_draft(d0, self.frame, spec.get_block_spec("TAILORED_BLAZER"))
        for pname in ("Lapel_Left", "Lapel_Right", "Collar_Panel", "Front_Left_Panel", "Front_Right_Panel"):
            self.assertIn(pname, d1.panel_names)
        self.assertGreaterEqual(len(ex["button_pairs"]), 2)
        self.assertGreater(len(ex["fold_edge_angles"]), 10)
        self.assertGreater(float(ex["bend_scale"].max()), 4.0)
        self.assertIn("Collar_Panel", ex["per_panel_interlining"])

        # B. Real geometric fabric-removing wedge & contour darts cut 2D area and add matched STITCH seams
        rect_graph = {
            "name": "DartTest",
            "panels": [{"id": "Front", "outline_mm": [[0.0, 0.0], [260.0, 0.0], [260.0, 420.0], [0.0, 420.0]]}],
            "seams": [{"id": "side_edge", "panel_a": "Front", "edge_a": [1, 2], "panel_b": "Front", "edge_b": [3, 0], "reversed": True}],
        }
        area0 = tmpl.polygon_area_cm2(rect_graph["panels"][0]["outline_mm"])
        g_w, info_w = darts.cut_wedge_dart(rect_graph, "Front", edge_index=0, t_along=0.5, width_mm=24.0, depth_mm=140.0)
        area_w = tmpl.polygon_area_cm2(g_w["panels"][0]["outline_mm"])
        self.assertLess(area_w, area0 - 10.0)
        self.assertAlmostEqual(info_w["leg_a_mm"], info_w["leg_b_mm"], delta=0.3)
        self.assertTrue(tmpl.validate_pattern_graph_structure(g_w, strict_winding=True)["valid"])
        # Existing side seam remapped atomically by +3!
        side_s = next(s for s in g_w["seams"] if s["id"] == "side_edge")
        self.assertEqual(side_s["edge_a"], [4, 5])
        self.assertEqual(side_s["edge_b"], [6, 0])

        # C. TAILORED_JACKET uses real geometric dart STITCH seams (zero passive dart_fold_* FOLD seams!)
        jg = tmpl.build_template_graph("TAILORED_JACKET", body_frame=self.frame)
        val = tmpl.validate_pattern_graph_structure(jg, strict_winding=True)
        self.assertTrue(val["valid"], val)
        self.assertEqual(val["warnings"], [], f"Unexpected seam warnings: {val['warnings']}")
        dart_seams = [s for s in jg["seams"] if s.get("is_dart")]
        self.assertGreaterEqual(len(dart_seams), 4)
        self.assertTrue(all(s.get("seam_kind") == "STITCH" for s in dart_seams))
        self.assertFalse(any("dart_fold" in str(s.get("id")) for s in jg["seams"]))

        # D. S/M/L size grading produces strictly monotonic garment dimensions XS < S < M < L < XL
        areas = []
        for sz in ("XS", "S", "M", "L", "XL"):
            gsz = tmpl.build_template_graph("TAILORED_JACKET", body_frame=self.frame, size_preset=sz)
            self.assertTrue(tmpl.validate_pattern_graph_structure(gsz, strict_winding=True)["valid"], sz)
            areas.append(sum(tmpl.polygon_area_cm2(p["outline_mm"]) for p in gsz["panels"]))
        for i in range(len(areas) - 1):
            self.assertLess(areas[i], areas[i + 1], f"Non-monotonic size grading areas: {areas}")

        eases = [
            darts.apply_size_grade_to_studio_params(spec.get_block_spec("TAILORED_BLAZER"), size_preset=sz)[1]
            for sz in ("XS", "S", "M", "L", "XL")
        ]
        self.assertEqual(eases, sorted(eases))
        self.assertLess(eases[0], eases[-1])

    def test_4_no_sleeve_squash_kimono_vent_and_undersleeve_extractor(self):
        from angelo_agent.cloth_refit_orient import AvatarOrient
        from angelo_agent.garment_pattern_placement import place_panel_3d
        from angelo_agent.garment_undersleeve import compute_sleeve_corrective_deltas, extract_undersleeve_geometry

        # A. Sleeves > 115% arm length MUST NOT be squashed axially!
        sh, el, wr = self.frame.arm_paths["l"]
        arm_len = float(np.linalg.norm(el - sh) + np.linalg.norm(wr - el))
        long_v = arm_len * 1.45  # 145% arm length (well past old 115% clamp!)
        us = np.linspace(-0.18, 0.18, 7)
        vs = np.linspace(0.0, long_v, 15)
        uu, vv = np.meshgrid(us, vs)
        pts_2d = np.column_stack([uu.ravel(), vv.ravel()])
        placed = place_panel_3d(pts_2d, {"placement": "ARM_L", "layer_order": 2}, self.frame)
        # Measure centerline arc length along the 15 stations -> must match long_v within 5%!
        rings = placed.reshape(15, 7, 3).mean(axis=1)
        arc = float(np.sum(np.linalg.norm(np.diff(rings, axis=0), axis=1)))
        self.assertGreater(arc, long_v * 0.94, f"Long sleeve was squashed: arc={arc:.3f} vs true={long_v:.3f}")

        # B. Kimono Pattern Graph block validates with zero warnings and leaves open underarm vent
        kg = tmpl.build_template_graph("KIMONO_JACKET", body_frame=self.frame)
        kv = tmpl.validate_pattern_graph_structure(kg, strict_winding=True)
        self.assertTrue(kv["valid"], kv)
        self.assertEqual(kv["warnings"], [])
        self.assertIn("Kimono_Sleeve_L", [p["id"] for p in kg["panels"]])

        # C. Undersleeve extractor: exact outward 2.5 mm offset, 1-to-1 body indices, yaw-invariant!
        b_verts, b_faces = _build_cylinder_arm_body(self.frame)
        ext = extract_undersleeve_geometry(b_verts, b_faces, self.frame, side="BOTH", offset_mm=2.5, upper_ratio=0.0, lower_ratio=0.68)
        self.assertGreater(len(ext["verts"]), 30)
        self.assertGreater(len(ext["faces"]), 20)
        self.assertGreater(len(ext["covered_body_verts"]), 8)
        # Every extracted vertex is offset outward by ~2.5 mm from its exact source body vertex!
        disp_mm = np.linalg.norm(ext["verts"] - b_verts[ext["src_vert_indices"]], axis=1) * 1000.0
        self.assertTrue(np.allclose(disp_mm, 2.5, atol=0.05), f"Offset drift: {disp_mm.min()}..{disp_mm.max()}")

        # Yaw-rotated avatar parity
        yaw = math.radians(63.0)
        orient = AvatarOrient((0.3, -0.2), math.cos(yaw), math.sin(yaw), 63.0, False)
        b_rot = orient.from_canonical(b_verts)
        frame_rot = types.SimpleNamespace(**vars(self.frame))
        frame_rot.orient = orient
        ext_rot = extract_undersleeve_geometry(b_rot, b_faces, frame_rot, side="BOTH", offset_mm=2.5, upper_ratio=0.0, lower_ratio=0.68)
        np.testing.assert_array_equal(ext_rot["src_vert_indices"], ext["src_vert_indices"])
        np.testing.assert_allclose(orient.to_canonical(ext_rot["verts"]), ext["verts"], atol=1e-6)

        # Corrective delta clamping helper
        sk = np.zeros((4, 3), dtype=np.float64)
        dr = np.array([[0.0, 0.0, 0.02], [0.0, 0.0, 0.30], [0.0, 0.0, 0.0], [0.01, 0.0, 0.0]])
        d_out, d_stats = compute_sleeve_corrective_deltas(sk, dr, max_delta_m=0.10)
        self.assertAlmostEqual(d_stats["max_delta_mm"], 100.0, delta=0.1)
        self.assertEqual(d_stats["moved_verts"], 3)
        self.assertAlmostEqual(float(np.linalg.norm(d_out[1])), 0.10, places=6)

    def test_5_collar_orientation_symmetric_darts_and_meta_weld_remap(self):
        from angelo_agent.garment_pattern_graph import tessellate_panel_2d
        from angelo_agent.garment_pattern_placement import _chain_for_edge_range, place_panel_3d, resolve_graph_seams
        from angelo_agent.garment_studio_helpers import remap_garment_meta_after_weld

        # A. P1-8: NO template seam across TAILORED_JACKET and KIMONO_JACKET may report twist_suspect,
        #    and right-front collar seams (collar_front_r, eri_front_r) must be reversed=True with un-twisted endpoints!
        for tname, r_seam_id, l_seam_id in (
            ("TAILORED_JACKET", "collar_front_r", "collar_front_l"),
            ("KIMONO_JACKET", "eri_front_r", "eri_front_l"),
        ):
            g = tmpl.build_template_graph(tname, body_frame=self.frame)
            pms, cur = [], 0
            for pid, panel in enumerate(g["panels"]):
                tess = tessellate_panel_2d(panel, mesh_resolution_mm=24.0)
                pts_3d = place_panel_3d(tess["pts_2d_m"], panel, self.frame, panel_index=pid)
                pms.append({
                    "id": panel["id"], "pid": pid, "panel": panel, "vert_offset": cur,
                    "n_orig_edges": len(panel["outline_mm"]), "pts_3d": pts_3d, **tess,
                })
                cur += len(tess["pts_2d_m"])
            all_3d = np.vstack([pm["pts_3d"] for pm in pms])
            sr = resolve_graph_seams(g, pms, verts_3d=all_3d)
            twisted = [sm["id"] for sm in sr["seam_metrics"] if sm.get("twist_suspect")]
            self.assertEqual(twisted, [], f"{tname} reported twist_suspect on seams: {twisted}")
            r_seam = next(s for s in g["seams"] if s["id"] == r_seam_id)
            self.assertTrue(r_seam.get("reversed"), f"{tname}.{r_seam_id} must have reversed=True")
            by_id = {pm["id"]: pm for pm in pms}
            for sid_chk in (l_seam_id, r_seam_id):
                sc = next(s for s in g["seams"] if s["id"] == sid_chk)
                pma, pmb = by_id[sc["panel_a"]], by_id[sc["panel_b"]]
                ch_a = _chain_for_edge_range(pma["edge_chains"], pma["n_orig_edges"], sc["edge_a"], pma["id"])
                ch_b = _chain_for_edge_range(pmb["edge_chains"], pmb["n_orig_edges"], sc["edge_b"], pmb["id"])
                a0, a1 = all_3d[pma["vert_offset"] + ch_a[0]], all_3d[pma["vert_offset"] + ch_a[-1]]
                b0, b1 = all_3d[pmb["vert_offset"] + ch_b[0]], all_3d[pmb["vert_offset"] + ch_b[-1]]
                d_norm = float(np.linalg.norm(a0 - b0) + np.linalg.norm(a1 - b1))
                d_flip = float(np.linalg.norm(a0 - b1) + np.linalg.norm(a1 - b0))
                d_chosen, d_other = (d_flip, d_norm) if sc.get("reversed") else (d_norm, d_flip)
                self.assertLessEqual(d_chosen, d_other + 1e-6, f"{tname}.{sid_chk} sewn backwards: {d_chosen} > {d_other}")
            m_by_id = {sm["id"]: sm for sm in sr["seam_metrics"]}
            self.assertAlmostEqual(m_by_id[l_seam_id]["gap_mm"], m_by_id[r_seam_id]["gap_mm"], delta=1.0)

        # B. P2-12: Multiple darts on the same edge resolve t_along against the ORIGINAL un-cut edge length (< 1 mm symmetry!)
        for dtype, extra in (
            ("CONTOUR", {"hem_width_mm": 10.0, "waist_width_mm": 22.0, "waist_depth_mm": 130.0, "total_depth_mm": 240.0}),
            ("WEDGE", {"width_mm": 22.0, "depth_mm": 140.0}),
        ):
            rect = {"name": "SymDart", "panels": [{"id": "Back", "outline_mm": [[0.0, 0.0], [400.0, 0.0], [400.0, 500.0], [0.0, 500.0]]}], "seams": []}
            specs = (
                {"panel_id": "Back", "edge_index": 0, "t_along": 0.28, "dart_type": dtype, "seam_id": "dart_l", **extra},
                {"panel_id": "Back", "edge_index": 0, "t_along": 0.72, "dart_type": dtype, "seam_id": "dart_r", **extra},
            )
            g_sym, _ = darts.cut_panel_darts(rect, specs)
            out_pts = g_sym["panels"][0]["outline_mm"]
            seams_by_id = {s["id"]: s for s in g_sym["seams"]}
            apex_l = out_pts[seams_by_id["dart_l"]["edge_a"][1]]
            apex_r = out_pts[seams_by_id["dart_r"]["edge_a"][1]]
            self.assertAlmostEqual(apex_l[0], 0.28 * 400.0, delta=0.5, msg=f"{dtype} left dart shifted: {apex_l}")
            self.assertAlmostEqual(apex_r[0], 0.72 * 400.0, delta=0.5, msg=f"{dtype} right dart shifted: {apex_r}")
            self.assertLess(abs(apex_l[0] - (400.0 - apex_r[0])), 1.0, f"{dtype} darts asymmetric: L={apex_l} R={apex_r}")

        jg = tmpl.build_template_graph("TAILORED_JACKET", body_frame=self.frame)
        back_p = next(p for p in jg["panels"] if p["id"] == "Back")
        w_back = max(pt[0] for pt in back_p["outline_mm"])
        js_by_id = {s["id"]: s for s in jg["seams"]}
        jb_l = back_p["outline_mm"][js_by_id["dart_back_l"]["edge_a"][1]][0]
        jb_r = back_p["outline_mm"][js_by_id["dart_back_r"]["edge_a"][1]][0]
        self.assertLess(abs(jb_l - (w_back - jb_r)), 1.0, f"Jacket back darts asymmetric: L={jb_l}, R={jb_r}, w={w_back}")

        # C. P1-9: Unified remap_garment_meta_after_weld remaps every index-bearing key & angelo_fastener_pairs cleanly!
        fake_obj = _make_fake_vg_obj(6)
        fake_obj.name = "Jacket"
        fake_obj.data["angelo_fastener_pairs"] = json.dumps([
            {"button_vert": 2, "hole_vert": 4},
            {"button_vert": 0, "hole_vert": 1},  # collapses 0==0 -> dropped
            {"button_vert": 7, "hole_vert": 5, "partner": "Jacket"},
        ])
        old_to_new = [0, 0, 1, 2, 3, 4, 5, 1]  # merges 0<->1 and 2<->7
        meta = {
            "seam_pairs": [[0, 1], [3, 4], [99, 100]],
            "seam_pair_ids": ["welded_side", "open_shoulder", "oob"],
            "sim_stitches": [[0, 1], [2, 4], [3, 5]],
            "stitch_rest": [0.0, 0.002, 0.0],
            "stitch_scale": [1.0, 1.4, 1.0],
            "stitch_seam_ids": ["welded_side", "front_buttons", "open_shoulder"],
            "stitch_kinds": ["STITCH", "BUTTON", "STITCH"],
            "closure_pairs": [{"a": 2, "b": 4, "kind": "BUTTON"}, {"a": 0, "b": 1, "kind": "BUTTON"}],
            "button_pairs": [[2, 4], [0, 1]],
            "zipper_pairs": [[3, 6]],
            "fold_edge_angles": {"0,1": 2.5, "7,3": 2.6, "2,3": 1.2},
            "fold_edge_weights": {"0,1": 12.0, "7,3": 10.0, "2,3": 16.0},
            "seam_edge_elastic": {"0,1": 0.85, "6,4": 0.9},
            "vert_puckering": {"0": 0.2, "1": 0.65, "7": 0.4, "99": 0.9},
        }
        remap_garment_meta_after_weld(fake_obj, meta, old_to_new)
        self.assertEqual(meta["seam_pairs"], [[2, 3]])
        self.assertEqual(meta["seam_pair_ids"], ["open_shoulder"])
        self.assertEqual(meta["sim_stitches"], [[1, 3], [2, 4]])
        self.assertEqual(meta["stitch_rest"], [0.002, 0.0])
        self.assertEqual(meta["stitch_scale"], [1.4, 1.0])
        self.assertEqual(meta["stitch_seam_ids"], ["front_buttons", "open_shoulder"])
        self.assertEqual(meta["stitch_kinds"], ["BUTTON", "STITCH"])
        self.assertEqual(meta["button_pairs"], [[1, 3]])
        self.assertEqual(meta["zipper_pairs"], [[2, 5]])
        self.assertEqual(meta["closure_pairs"], [{"a": 1, "b": 3, "kind": "BUTTON"}])
        self.assertEqual(meta["fold_edge_angles"], {"1,2": 2.6})
        self.assertEqual(meta["fold_edge_weights"], {"1,2": 16.0})
        self.assertEqual(meta["seam_edge_elastic"], {"3,5": 0.9})
        self.assertEqual(meta["vert_puckering"], {"0": 0.65, "1": 0.4})
        fp_out = json.loads(str(fake_obj.data["angelo_fastener_pairs"]))
        self.assertEqual(fp_out, [{"button_vert": 1, "hole_vert": 3}, {"button_vert": 1, "hole_vert": 4, "partner": "Jacket"}])

        # D. P1-B: filter_weldable_seam_pairs must NOT misalign stitch_kinds against seam_pairs!
        #    PLEATED_DRESS side_r and TAILORED_JACKET side_l must survive 100% intact while closures stay excluded.
        from angelo_agent.garment_darts import filter_weldable_seam_pairs
        for tname, must_keep_sid, closure_sid in (
            ("PLEATED_DRESS", "side_r", "side_zip"),
            ("TAILORED_JACKET", "side_l", "front_buttons"),
        ):
            g = tmpl.build_template_graph(tname, body_frame=self.frame)
            pms, cur = [], 0
            for pid, panel in enumerate(g["panels"]):
                tess = tessellate_panel_2d(panel, mesh_resolution_mm=24.0)
                pts_3d = place_panel_3d(tess["pts_2d_m"], panel, self.frame, panel_index=pid)
                pms.append({
                    "id": panel["id"], "pid": pid, "panel": panel, "vert_offset": cur,
                    "n_orig_edges": len(panel["outline_mm"]), "pts_3d": pts_3d, **tess,
                })
                cur += len(tess["pts_2d_m"])
            all_3d = np.vstack([pm["pts_3d"] for pm in pms])
            sr = resolve_graph_seams(g, pms, verts_3d=all_3d)
            meta_pg = {
                "seam_pairs": [[int(a), int(b)] for a, b in sr["weldable_stitches"]],
                "seam_pair_ids": list(sr["weldable_seam_ids"]),
                "sim_stitches": [[int(a), int(b)] for a, b in sr["stitches"]],
                "stitch_seam_ids": list(sr["stitch_seam_ids"]),
                "stitch_kinds": list(sr["stitch_kinds"]),
                "closure_pairs": list(sr["closure_pairs"]),
                "button_pairs": [[int(a), int(b)] for a, b in sr["button_pairs"]],
                "zipper_pairs": [[int(a), int(b)] for a, b in sr["zipper_pairs"]],
            }
            expected_keep = sum(1 for s in sr["weldable_seam_ids"] if s == must_keep_sid)
            self.assertGreater(expected_keep, 0, f"{tname} should have weldable {must_keep_sid} pairs")
            w_pairs, w_ids = filter_weldable_seam_pairs(meta_pg)
            self.assertEqual(len(w_pairs), len(sr["weldable_stitches"]), f"{tname} dropped real weldable seams!")
            self.assertEqual(sum(1 for s in w_ids if s == must_keep_sid), expected_keep, f"{tname}.{must_keep_sid} lost pairs")
            self.assertNotIn(closure_sid, w_ids, f"{tname}.{closure_sid} leaked into weldable pairs")


if __name__ == "__main__":
    unittest.main()
