# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Angelo v3.0.0 Jewelry Studio, mm precision, dispersion & OpenNURBS .3dm (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import math
import struct
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    agent_catalog_examples,
    agent_catalog_ux,
    cad_3dm_chunks as chunks3dm,
    cad_3dm_writer as writer3dm,
    cad_nurbs_binary as cad_bin,
    card_keep_clear,
    card_kit as kit,
    identifiers,
    jewelry_card,
    jewelry_gem_math as gem_math,
    jewelry_math as jmath,
    jewelry_spec as jspec,
    learn_routes,
    learn_routes_angelo,
    shelves_migrator_spec,
    studio_command_palette as palette,
    ui_text,
    w3_card_glyphs,
)
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from angelo_agent.materialx_io import openpbr_to_mtlx_xml, parse_mtlx_xml  # noqa: E402
from angelo_agent.openpbr_spec import OPENPBR_PRESETS  # noqa: E402

OBJ = "scn:" + "a" * 32 + ":1"
OBJ_B = "scn:" + "a" * 32 + ":2"
SCENE = "scn:" + "a" * 32 + ":3"


class _FakeView:
    """Minimal dependency-free font/wrap stub so this test suite stays truly NO_NUMPY_OK."""
    _font = _mono = 0

    def measure(self, text, size, _font=0):
        return len(str(text)) * 0.56 * float(size)

    def wrap(self, text, width, size, _font=0):
        step = max(8, int(float(width) / max(1.0, 0.56 * float(size))))
        s = str(text)
        return [(s[i:i + step], None) for i in range(0, max(1, len(s)), step)]


VIEW = _FakeView()


def _is_watertight(faces):
    edges = {}
    for f in faces:
        n = len(f)
        for i in range(n):
            u, v = f[i], f[(i + 1) % n]
            key = (u, v) if u < v else (v, u)
            edges[key] = edges.get(key, 0) + 1
    return bool(edges) and all(cnt == 2 for cnt in edges.values())


def _build_synthetic_3dm(version=70, compress=True):
    """Build a standards-compliant OpenNURBS .3dm archive containing a 10 mm mesh cube and a 20 mm NURBS curve."""
    verts = [(float(x), float(y), float(z)) for x in (0, 10) for y in (0, 10) for z in (0, 10)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 2, 6, 4), (1, 5, 7, 3), (0, 4, 5, 1), (2, 3, 7, 6)]
    curve = {"ctrl_pts": [(0.0, 0.0, 0.0), (5.0, 8.0, 0.0), (15.0, 8.0, 0.0), (20.0, 0.0, 0.0)], "degree": 3}
    return writer3dm.write_3dm_binary(meshes=[(verts, faces)], curves=[curve], version=version, compress=compress)


def _build_v7_qib_compressed_3dm():
    """Build a Rhino v7 .3dm whose ON_Mesh vertex buffer uses the 64-bit <QIB compressed header + CRC32."""
    verts = [(float(x), float(y), float(z)) for x in (0, 10) for y in (0, 10) for z in (0, 10)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 2, 6, 4), (1, 5, 7, 3), (0, 4, 5, 1), (2, 3, 7, 6)]
    v_raw = b"".join(struct.pack("<fff", *p) for p in verts * 2)  # 192 bytes > 128
    f_raw = b"".join(struct.pack("<iiii", *f) for f in faces)
    v_crc = zlib.crc32(v_raw) & 0xFFFFFFFF
    v_comp = zlib.compress(v_raw, level=6)
    v_buf = struct.pack("<iQIB", len(verts) * 2, len(v_raw), v_crc, 1) + v_comp
    f_buf = struct.pack("<i", len(faces)) + f_raw
    mesh_data = bytes([0x10]) + v_buf + f_buf

    hdr = f"3D Geometry File Format {70:8d}".encode("ascii")
    comment = b"Rhino 7 QIB\x00"
    out = bytearray(hdr) + struct.pack("<II", chunks3dm.TCODE_COMMENTBLOCK, len(comment)) + comment
    rec = writer3dm._wrap_3dm_object_record(32, chunks3dm.ON_UUID_MESH, mesh_data, True)
    out += writer3dm._pack_3dm_chunk(chunks3dm.TCODE_OBJECT_TABLE, rec, True)
    out += struct.pack("<Iq", chunks3dm.TCODE_ENDOFFILE, 0)
    return bytes(out)


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeJewelrySource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return jewelry_card.Snapshot(
            "Ring_Shank", "MESH", True, 1, card_keep_clear.NOTHING,
            detected_ring="Ring_Shank", detected_gem="Center_Diamond",
            default_output_dir="/tmp/Exports/Jewelry", heatmap_active=False,
        )

    def apply(self, action, params, _host=None):
        self.calls.append((action, dict(params)))
        return (True, "success", f"Ran {action}", "OK")


class JewelryStudioHostTests(unittest.TestCase):
    def test_ring_size_standards_bs6820_fractions_and_watertight_profiles(self):
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("US", "7"), 17.3196, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("US", "7 1/2"), 17.726, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("US", 6.25), 11.63 + 0.8128 * 6.25, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("EU", "54"), 54.0 / math.pi, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("JP", "14"), 17.3333, places=3)
        # Exact BS 6820:1987 UK formula: A = 37.50/pi, N = (37.50 + 13*1.25)/pi = 17.1092 mm, half step = 0.625/pi.
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("UK", "A"), 37.50 / math.pi, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("UK", "N"), (37.50 + 13 * 1.25) / math.pi, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("UK", "L 1/2"), jmath.UK_DIAMETER_MM["L"] + 0.625 / math.pi, places=3)
        self.assertAlmostEqual(jmath.ring_inner_diameter_mm("DIAMETER_MM", "18.0"), 18.0, places=4)
        self.assertAlmostEqual(jmath.mm_to_bu_scale(1.0), 0.001, places=6)
        self.assertAlmostEqual(jmath.mm_to_bu_scale(0.001), 1.0, places=6)
        with self.assertRaises(ValueError):
            jmath.ring_inner_diameter_mm("UK", "ZZ99")

        eq = jmath.ring_size_equivalents(17.32)
        self.assertEqual(eq["US"], 7.0)
        self.assertEqual(eq["UK"], "N 1/2")
        cm = jmath.ring_crown_metrics(17.32, "CATHEDRAL", 2.2, 1.6, 2.0)
        self.assertAlmostEqual(cm["crown_outer_z_mm"], 8.66 + 2.2, places=3)
        self.assertAlmostEqual(cm["shoulder_peak_z_mm"], 8.66 + 4.2, places=3)

        for prof in jspec.SHANK_PROFILES:
            verts, faces = jmath.build_ring_shank_geometry(17.32, profile=prof, ring_segments=48, profile_segments=16)
            self.assertTrue(_is_watertight(faces), f"Ring profile {prof} not watertight")
            min_rad_mm = min(math.hypot(x, z) * 1000.0 for x, _y, z in verts)
            self.assertAlmostEqual(min_rad_mm, 8.66, places=2, msg=prof)
            # Every profile loop must stay non-negative radially (zero concave finger pinch).
            loop = jmath.shank_profile_2d(prof, 2.8, 2.2, 24)
            self.assertTrue(all(r >= -1e-6 for r, _a in loop), prof)

    def test_all_10_gem_cuts_coplanar_facets_carat_and_cutters(self):
        d1 = jmath.gem_dimensions_and_carat("ROUND_BRILLIANT", "DIAMOND", size_mm=6.5)
        self.assertAlmostEqual(d1["carat"], 1.00, delta=0.06)
        d2 = jmath.gem_dimensions_and_carat("ROUND_BRILLIANT", "DIAMOND", carat=1.0)
        self.assertAlmostEqual(d2["width_mm"], 6.5, delta=0.15)
        # Cabochon calibrated GIA factor k = 0.00270.
        cab = jmath.gem_dimensions_and_carat("CABOCHON", "SAPPHIRE", size_mm=6.0)
        self.assertGreater(cab["carat"], 1.35)

        for cut in jspec.GEM_CUTS:
            dims = jmath.gem_dimensions_and_carat(cut, "DIAMOND", size_mm=6.0)
            verts, faces = gem_math.build_gem_geometry(cut, dims["width_mm"], dims["length_mm"], dims["depth_mm"])
            self.assertTrue(_is_watertight(faces), f"Gem cut {cut} not watertight")
            if cut == "ROUND_BRILLIANT":
                self.assertEqual(len(faces), 73)
                # Verify zero facet twist (all quad facets coplanar within 0.5 deg).
                for f in faces:
                    if len(f) == 4:
                        p0, p1, p2, p3 = (verts[i] for i in f)
                        def _cross(a, b):
                            return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
                        def _sub(a, b):
                            return (a[0]-b[0], a[1]-b[1], a[2]-b[2])
                        n1 = _cross(_sub(p1, p0), _sub(p2, p0))
                        n2 = _cross(_sub(p2, p0), _sub(p3, p0))
                        l1, l2 = math.hypot(*n1), math.hypot(*n2)
                        if l1 > 1e-12 and l2 > 1e-12:
                            cos_a = max(-1.0, min(1.0, sum(a*b for a, b in zip(n1, n2)) / (l1 * l2)))
                            self.assertLess(math.degrees(math.acos(cos_a)), 0.5)
            # Prong anchors: V-tips on Pear & Marquise; 4 corners on Princess/Emerald/Asscher.
            anchors = gem_math.cut_prong_anchors(cut, dims["width_mm"], dims["length_mm"], 4)
            self.assertEqual(len(anchors), 4)
            if cut in ("PEAR", "MARQUISE"):
                self.assertTrue(any(is_v for _x, _y, is_v in anchors), cut)
            c_verts, c_faces = gem_math.build_gem_seat_cutter(cut, dims["width_mm"], dims["length_mm"], dims["depth_mm"])
            self.assertTrue(_is_watertight(c_faces), f"Seat cutter for {cut} not watertight")
            self.assertGreater(len(c_verts), 16)

    def test_exact_gap_spaced_pave_shrinkage_and_17_alloys(self):
        pts = [(0.0, 0.0, 0.0), (0.020, 0.0, 0.0)]
        stones, prongs = jmath.distribute_pave_along_polyline(pts, 1.8, 1.2, 0.20, closed=False)
        self.assertGreaterEqual(len(stones), 10)
        # Paired lateral castable prongs: 1 gap entry per stone pair, diameter >= 0.62 mm + lateral_offset_mm.
        self.assertEqual(len(prongs), len(stones) - 1)
        self.assertTrue(all(p["diameter_mm"] >= 0.62 and p["lateral_offset_mm"] >= 0.32 for p in prongs))

        # Closed 9 mm halo must distribute gap residual uniformly (zero giant closing gap).
        ring_pts = [(0.009 * math.cos(2 * math.pi * k / 64), 0.009 * math.sin(2 * math.pi * k / 64), 0.0) for k in range(64)]
        c_stones, c_prongs = jmath.distribute_pave_along_polyline(ring_pts, 1.5, 1.5, 0.20, closed=True)
        self.assertGreaterEqual(len(c_stones), 30)
        self.assertEqual(len(c_prongs), len(c_stones))
        gaps = [math.dist(c_stones[i]["pos_m"], c_stones[(i + 1) % len(c_stones)]["pos_m"]) * 1000.0 - 1.5
                for i in range(len(c_stones))]
        self.assertLess(max(gaps) - min(gaps), 0.08)

        # Exact 1 / (1 - s) linear shrinkage compensation + 17 alloys incl. Pt950/Co (20.10) & Pt950/Ru (20.70).
        self.assertEqual(len(jspec.ALLOY_SPECS), 17)
        self.assertAlmostEqual(jmath.shrinkage_linear_scale(2.5), 1.0 / 0.975, places=6)
        self.assertEqual(jspec.ALLOY_SPECS["CASTABLE_WAX"]["metalness"], 0.0)
        w = jmath.estimate_alloy_weights(300.0, shrinkage_pct=2.5)
        self.assertAlmostEqual(w["weights_g"]["GOLD_18K_YELLOW"], 4.674, places=2)
        self.assertAlmostEqual(w["weights_g"]["PLATINUM_950"], 6.03, places=2)
        self.assertAlmostEqual(w["weights_g"]["PLATINUM_950_RU"], 6.21, places=2)
        self.assertAlmostEqual(w["wax_print_volume_mm3"], 300.0 / (0.975 ** 3), places=1)

    def test_short_handle_pointers_routing_openpbr_and_learn_filter(self):
        # Short-handle o1/o2 resolution across ALL jewelry, MaterialX & SIMPLE_DEFORM POINTER fields!
        tbl = identifiers.IdentifierTable()
        s_short = tbl.short_handle(SCENE)
        o1 = tbl.short_handle(OBJ)
        o2 = tbl.short_handle(OBJ_B)
        r_s = tbl.short_revision(SCENE, "1" * 64)
        r_o1 = tbl.short_revision(OBJ, "2" * 64)
        r_o2 = tbl.short_revision(OBJ_B, "3" * 64)
        prog_args = {
            "mode": "PREVIEW",
            "write_set": [{"handle": s_short, "revision": r_s}, {"handle": o1, "revision": r_o1}],
            "read_set": [{"handle": o2, "revision": r_o2}],
            "operations": [
                {"kind": "jewelry_ring_build", "target": s_short, "parameters": {"operation": "RESIZE", "target_ring": o1, "size_value": 7.5}},
                {"kind": "jewelry_gem_build", "target": s_short, "parameters": {"host_ring": o1, "carat": 1.0}},
                {"kind": "jewelry_setting_build", "target": s_short, "parameters": {"operation": "SEAT_CUT", "host_object": o1, "gem_object": o2}},
                {"kind": "jewelry_preflight", "target": s_short, "parameters": {"operation": "PREFLIGHT_CHECK", "target_objects": [o1]}},
                {"kind": "materialx_io", "target": s_short, "parameters": {"operation": "IMPORT_MTLX", "filepath": "/tmp/a.mtlx", "target_object": o1}},
                {"kind": "modifier_add", "target": o1, "parameters": {"name": "Bend", "type": "SIMPLE_DEFORM", "settings": {"origin": o2}}},
            ],
        }
        expanded = identifiers.expand_call("angelo_scene_program", prog_args, tbl)
        ops = expanded["operations"]
        self.assertEqual(ops[0]["parameters"]["target_ring"], OBJ)
        self.assertEqual(ops[1]["parameters"]["host_ring"], OBJ)
        self.assertEqual(ops[2]["parameters"]["host_object"], OBJ)
        self.assertEqual(ops[2]["parameters"]["gem_object"], OBJ_B)
        self.assertEqual(ops[3]["parameters"]["target_objects"], [OBJ])
        self.assertEqual(ops[4]["parameters"]["target_object"], OBJ)
        self.assertEqual(ops[5]["parameters"]["settings"]["origin"], OBJ_B)
        self.assertIn(OBJ_B, affected_references(validate_operation(ops[5])))

        # Action catalog search routing & read-only classification:
        for query, expected in (("diamond ring", "jewelry_ring_build"), ("wall thickness", "jewelry_preflight"),
                                ("pave", "jewelry_setting_build"), ("3dm", "cad_import_ops")):
            top3 = [m["kind"] for m in agent_catalog_ux.search_action_catalog(query, limit=5)["matches"][:4]]
            self.assertIn(expected, top3, (query, top3))
        self.assertIn("METAL_WEIGHT", agent_catalog_examples.READ_ONLY_OP_VALUES["jewelry_preflight"][1])

        # Learn route filters setting parameters per operation (PRONG_HEAD excludes engrave_text & bezel_wall_mm).
        pf = learn_routes_angelo.param_fields("jewelry_setting_build", {"operation": "PRONG_HEAD"})
        self.assertIn("prong_count", pf)
        self.assertNotIn("engrave_text", pf)
        self.assertNotIn("bezel_wall_mm", pf)

        # OpenPBR calibrated jewelry presets & MaterialX dispersion round-trip:
        self.assertAlmostEqual(OPENPBR_PRESETS["DIAMOND"]["specular_ior"], 2.417, places=3)
        self.assertAlmostEqual(OPENPBR_PRESETS["DIAMOND"]["transmission_dispersion_abbe_number"], 55.3, places=1)
        self.assertEqual(OPENPBR_PRESETS["GOLD_18K_WHITE"].get("coat_weight", 0.0), 0.0)
        self.assertLess(OPENPBR_PRESETS["PLATINUM_950"]["base_color"][0], 0.72)
        parsed = parse_mtlx_xml(openpbr_to_mtlx_xml("Solitaire_Diamond", OPENPBR_PRESETS["DIAMOND"]))
        self.assertAlmostEqual(parsed["params"]["transmission_dispersion_scale"], 1.0, places=4)
        self.assertAlmostEqual(parsed["params"]["transmission_dispersion_abbe_number"], 55.3, places=2)

    def test_opennurbs_3dm_v4_v7_and_qib_compressed_decoder(self):
        for ver in (4, 70, 80):
            raw = _build_synthetic_3dm(version=ver, compress=(ver >= 50))
            vs, fs, es = cad_bin.parse_3dm_binary(raw, scale=0.001, segs=16)
            self.assertGreaterEqual(len(vs), 8, f"v{ver} missing mesh/curve verts")
            self.assertEqual(len(fs), 6, f"v{ver} expected 6 mesh faces")
            self.assertGreaterEqual(len(es), 15, f"v{ver} expected sampled NURBS curve edges")
            self.assertAlmostEqual(max(v[0] for v in vs), 0.020, places=4)

        # Also exercise Rhino v5-v8 64-bit <QIB compressed buffer + CRC32 decoding:
        vs_q, fs_q, _es_q = cad_bin.parse_3dm_binary(_build_v7_qib_compressed_3dm(), scale=0.001, segs=16)
        self.assertEqual(len(fs_q), 6)
        self.assertGreaterEqual(len(vs_q), 16)

    def test_redesigned_3tab_card_discoverability_and_glyph(self):
        # Discoverability: valid workspace dock + safe shelf allowlist + command palette.
        dock_ids = {k for k, _lbl in palette.WORKSPACE_DOCKS}
        j_cmd = next(c for c in palette.STUDIO_COMMANDS if c["id"] == "jewelry_studio")
        self.assertIn(j_cmd["dock"], dock_ids)
        self.assertTrue(any(c["id"] == "jewelry_studio" for c in palette.search_studio_commands("diamond ring")))
        self.assertTrue(shelves_migrator_spec.is_safe_shelf_operator("angelo.jewelry_studio_card"))
        self.assertTrue(shelves_migrator_spec.is_safe_shelf_operator("angelo.jewelry_ring_build"))

        # All 17 alloys & 10 species exposed in card choices.
        self.assertEqual(len(jewelry_card.ALLOY_CHOICES), 17)
        self.assertEqual(len(jewelry_card.SPECIES_CHOICES), 10)

        # 3-tab card layout in LTR & Arabic RTL + live international ring & carat conversion!
        src = FakeJewelrySource()
        card = jewelry_card.JewelryCard(src)
        host = FakeHost()
        for tab in ("RING", "GEM_SET", "CAST_SPEC"):
            card.act("tab", tab, host)
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                    plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                    self.assertGreater(plan.card[2], 260)
                    self.assertLessEqual(plan.card[2], 460)
                    self.assertLessEqual(plan.card[3], 760, f"Tab {tab} overflowed 800px height")

        # Live international ring size conversion & stepping:
        card.act("tab", "RING", host)
        card.act("size_system", "UK", host)
        self.assertEqual(card.ring_size_field.text, "N 1/2")
        card.act("size_up", None, host)
        self.assertEqual(card.ring_size_field.text, "O")
        card.act("size_system", "US", host)
        card.act("profile", "CATHEDRAL", host)
        card.act("build_ring", None, host)
        self.assertEqual(src.calls[-1][0], "build_ring")
        self.assertEqual(src.calls[-1][1]["profile"], "CATHEDRAL")

        # Live mm <-> ct toggle on Gem tab:
        card.act("tab", "GEM_SET", host)
        card.act("gem_unit", "CT", host)
        self.assertAlmostEqual(float(card.gem_size_field.text), 1.0, delta=0.1)
        card.act("prong_count", 6, host)
        card.act("prong_head", None, host)
        self.assertEqual(src.calls[-1][1]["prong_count"], 6)

        card.act("done", None, host)
        self.assertEqual(host.closed, "done")

        rec = []
        class _RecView:
            def shape(self, *a): rec.append(("shape", a))
            def stroke(self, *a): rec.append(("stroke", a))
        self.assertTrue(w3_card_glyphs.draw_tile(_RecView(), "jewelry_studio", 0, 0))
        self.assertGreaterEqual(len(rec), 10)


if __name__ == "__main__":
    unittest.main()
