# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side verification suite for Angelo v4.1.0 native C++20 volumetric hair, beard, Cards v2 & Maya XGen."""

import suite_isolation  # noqa: F401

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts" / "addons_core" / "angelo_agent"
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))
sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    action_catalog,
    agent_catalog_ux,
    agent_discovery_guides as disc_guides,
    card_keep_clear,
    card_kit as kit,
    hair_card_studio_card as hc_card,
    shared_replace,
    system_readiness,
    ui_text,
    v27_char_card as char_card,
    v27_char_spec,
)
from angelo_agent.groom_abc_inspect import inspect_ogawa_groom  # noqa: E402
from angelo_agent.groom_abc_ogawa import write_ue5_groom_abc  # noqa: E402
from angelo_agent.studios.anyhair import ctypes_abi, presets, solver  # noqa: E402
from angelo_agent.studios.anyhair.cubic_tessellate import tessellate_cubic_strands_5um  # noqa: E402
from angelo_agent.studios.anyhair.curves_to_anime import convert_curves_to_anime_blades  # noqa: E402
from angelo_agent.studios.anyhair.export_xgen import write_maya_xgen_bundle  # noqa: E402
from angelo_agent.studios.anyhair.prefab_scalp import build_prefab_scalp_geometry  # noqa: E402
from angelo_agent.studios.anyhair.xgen_io import atomic_publish_bundle, verify_xgen_ogawa_structure, xgen_bundle_paths  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH_H = "obj:" + "5" * 32 + ":0"
HEAD_H = "obj:" + "6" * 32 + ":0"


def _make_ribbed_hair_shell():
    """Build a synthetic volumetric double-walled ribbed hair shell with clear -Y facial opening."""
    u = np.linspace(-np.pi * 0.76, np.pi * 0.76, 44)
    v = np.linspace(0.08, np.pi * 0.74, 22)
    verts = []
    for phi in v:
        for th in u:
            ridge = 1.0 + 0.06 * np.sin(th * 12.0) * np.sin(phi)
            r = 0.115 * ridge
            verts.append([r * np.sin(phi) * np.sin(th), r * 1.05 * np.sin(phi) * np.cos(th), 1.65 + 0.125 * np.cos(phi)])
    verts_in = [[x * 0.86, y * 0.86, 1.65 + (z - 1.65) * 0.86] for x, y, z in verts]
    V = np.array(verts + verts_in, dtype=np.float32)
    nu, nv, off = len(u), len(v), len(verts)
    tris = []
    for i in range(nv - 1):
        for j in range(nu - 1):
            a, b, c, d = i * nu + j, i * nu + j + 1, (i + 1) * nu + j + 1, (i + 1) * nu + j
            tris.extend(([a, b, c], [a, c, d], [off + a, off + c, off + b], [off + a, off + d, off + c]))
    return V, np.array(tris, dtype=np.int32)


def _signed_volume(verts, tris):
    v0 = verts[tris[:, 0]].astype(np.float64)
    v1 = verts[tris[:, 1]].astype(np.float64)
    v2 = verts[tris[:, 2]].astype(np.float64)
    return float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)


def _make_sample_strands(offset=(0.0, 0.0, 0.0)):
    rng = np.random.default_rng(11)
    strands, locks, cols = [], [], []
    ox, oy, oz = offset
    for i in range(280):
        th = rng.uniform(-2.4, 2.4)
        phi = rng.uniform(0.15, 1.35)
        t = np.linspace(0.0, 1.0, 12)
        rx = 0.10 * np.sin(phi) * np.sin(th)
        ry = 0.105 * np.sin(phi) * np.cos(th)
        rz = 1.68 + 0.11 * np.cos(phi)
        pts = np.column_stack([ox + rx * (1 + 0.3 * t), oy + ry * (1 + 0.3 * t), oz + rz - 0.28 * (t ** 1.1)])
        strands.append(pts)
        locks.append(i % 24)
        cols.append([0.16, 0.28, 0.56, 1.0])
    return strands, np.asarray(cols), np.asarray(locks)


class _FakeHost:
    def __init__(self):
        self.redraws, self.closed = 0, None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class _FakeHCSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return hc_card.Snapshot(head_name="Head", source_name="HairMesh", keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, payload, host=None):
        self.calls.append((action, dict(payload)))
        return (True, "done", "OK", "")


class _FakeCharSource:
    def __init__(self):
        self.calls, self.last_params = [], None

    def snapshot(self):
        return char_card.Snapshot(mesh_name="SculptedHair", keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, ctype, host=None, params=None):
        self.calls.append((action, ctype))
        self.last_params = dict(params or {})
        return (True, "success", "OK", "")


class AnyHairV410HostTests(unittest.TestCase):
    def test_no_numpy_ok_and_enum_parity(self):
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts' / 'addons_core')!r}); "
            "from angelo_agent import v27_char_spec, hair_card_studio_spec, v27_char_card, hair_card_studio_card, "
            "system_readiness, agent_discovery_guides, action_signature_card; "
            "from angelo_agent.studios.anyhair import ctypes_abi, presets, catalog_aliases, card_section; "
            "assert ctypes_abi.verify_ctypes_layout() == ''; "
            "assert 'ANIME_BLADES' in presets.CARD_STYLES; "
            "assert 'anyhair' in catalog_aliases.ANYHAIR_CATALOG_ALIASES"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        # Single source of truth enum parity between spec and solver presets
        self.assertEqual(v27_char_spec.MESH_TO_HAIR_GROOM_PRESETS, presets.GROOM_PRESETS)
        self.assertEqual(v27_char_spec.MESH_TO_HAIR_STYLE_PRESETS, presets.HAIR_STYLE_PRESETS)
        self.assertEqual(v27_char_spec.MESH_TO_HAIR_FACIAL_PRESETS, presets.FACIAL_PRESETS)
        self.assertEqual(v27_char_spec.MESH_TO_HAIR_PARTING, presets.PARTING_MODES)
        self.assertEqual(v27_char_spec.MESH_TO_HAIR_FLOW, presets.FLOW_PRECISION_MODES)
        self.assertEqual(presets.resolve_groom_preset("ULTRA")[1]["strand_count"], 64000)
        self.assertEqual(presets.resolve_facial_preset("LONG_BEARD")[0], "LONG_BEARD")
        self.assertEqual(presets.resolve_parting_mode("NONE"), 4)
        for bad_fn in (presets.resolve_groom_preset, presets.resolve_hair_style_preset, presets.resolve_facial_preset, presets.resolve_parting_mode, presets.resolve_flow_precision):
            with self.assertRaises(ValueError):
                bad_fn("NONEXISTENT_ENUM_TOKEN")

        # Readiness never leaks filesystem paths on unavailable library
        with mock.patch.object(ctypes_abi, "load_anyhair_library", return_value=None), mock.patch.object(
            ctypes_abi, "_LIB_ERROR", "dlopen(/Users/secret/libbf_intern_angelo_anyhair.dylib): no such file"
        ):
            pub = ctypes_abi.anyhair_backend_public_info()
            self.assertFalse(pub["available"])
            self.assertEqual(pub.get("diagnostic"), "library_not_found")
            self.assertNotIn("/", str(pub.get("diagnostic") or ""))
            self.assertNotIn("\\", str(pub.get("diagnostic") or ""))

    def test_ctypes_abi_layout_and_native_solvers(self):
        self.assertEqual(ctypes_abi.verify_ctypes_layout(), "")
        info = ctypes_abi.anyhair_backend_public_info()
        if not info["available"]:
            self.skipTest(environment_skip(f"Native bf_intern_angelo_anyhair library unavailable: {info.get('diagnostic')}"))
        self.assertEqual(info["groom_abi"], 101)
        self.assertEqual(info["cards_v2_abi"], 2)
        self.assertTrue(info["deterministic_cpu_bvh4"])

        V, T = _make_ribbed_hair_shell()
        g = solver.solve_volumetric_head_groom(V, T, groom_preset="DRAFT", strand_count=240, points_per_curve=12, front_axis="AUTO")
        self.assertGreater(g["curve_count"], 50)
        self.assertTrue(np.all(np.isfinite(g["positions"])))
        self.assertGreater(len(g["scalp_tris"]), 0)

        f = solver.solve_volumetric_facial_groom(V, T, facial_preset="SHORT_BEARD", strand_count=160, points_per_curve=8, forward_axis="-Y")
        self.assertGreater(f["curve_count"], 40)
        self.assertEqual(f["groom_mode"], "FACIAL_HAIR")

        ca = solver.solve_hair_cards_v2(V, T, card_style="ANIME_BLADES", triangle_budget=4000, atlas_resolution=512, front_axis="-Y")
        self.assertEqual(ca["card_style"], "ANIME_BLADES")
        self.assertEqual(ca["material_mode"], "OPAQUE")
        self.assertFalse(ca["has_baked_ao"])
        self.assertGreater(ca["stats"]["card_count"], 10)
        self.assertIn("albedo_alpha", ca["atlas_planes"])

        cr = solver.solve_hair_cards_v2(V, T, card_style="REALISTIC_LAYERS", triangle_budget=6000, atlas_resolution=512, front_axis="-Y")
        self.assertEqual(cr["card_style"], "REALISTIC_LAYERS")
        self.assertEqual(cr["material_mode"], "ALPHA")
        self.assertGreater(cr["stats"]["card_count"], 10)
        self.assertIn("albedo_alpha", cr["atlas_planes"])
        self.assertIn("normal_flow", cr["atlas_planes"])

    def test_curves_to_anime_outward_winding_translation_invariance_and_prefab_scalp(self):
        strands, cols, locks = _make_sample_strands((0.0, 0.0, 0.0))
        res = convert_curves_to_anime_blades(strands, strand_colors=cols, lock_ids=locks, triangle_budget=5000, atlas_resolution=512)
        self.assertEqual(res["card_style"], "ANIME_BLADES")
        self.assertEqual(res["material_mode"], "OPAQUE")
        self.assertTrue(res["has_baked_ao"])
        self.assertGreaterEqual(res["stats"]["card_count"], 16)
        self.assertEqual(res["stats"]["closed_tube_count"], res["stats"]["card_count"])
        self.assertLessEqual(res["stats"]["triangle_count"], 5500)
        self.assertTrue(np.all(np.isfinite(res["vertices"])))
        self.assertEqual(res["atlas_planes"]["albedo_alpha"]["width"], 512)
        self.assertEqual(res["atlas_planes"]["albedo_alpha"]["height"], 512)

        # Strictly positive enclosed signed volume (outward CCW winding, never inside-out!)
        svol = _signed_volume(res["vertices"], res["indices"])
        self.assertGreater(svol, 1e-7, f"Anime blades must have outward CCW winding (signed volume={svol})")

        # Non-degenerate cap UVs across the blade triangles
        iuv = res["index_uv"].reshape(-1, 3, 2)
        e1, e2 = iuv[:, 1] - iuv[:, 0], iuv[:, 2] - iuv[:, 0]
        uv_areas = 0.5 * np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
        self.assertTrue(np.all(uv_areas > 1e-9), "Every blade & cap triangle must have non-zero UV area")

        # 10m translation invariance when cranial_center is omitted
        offset = np.array([10.0, -7.5, 4.2], dtype=np.float64)
        strands_sh, _, _ = _make_sample_strands(tuple(offset))
        res_sh = convert_curves_to_anime_blades(strands_sh, strand_colors=cols, lock_ids=locks, triangle_budget=5000, atlas_resolution=512)
        self.assertEqual(res_sh["stats"]["card_count"], res["stats"]["card_count"])
        self.assertEqual(res_sh["stats"]["triangle_count"], res["stats"]["triangle_count"])
        diff = np.max(np.abs((res_sh["vertices"].astype(np.float64) - offset[None, :]) - res["vertices"].astype(np.float64)))
        self.assertLess(float(diff), 1e-4, f"Translation invariance broken: max diff={diff}")

        for preset in ("AUTO", "REALISTIC", "ANIME"):
            sv, sf, suv = build_prefab_scalp_geometry(preset, resolution=24)
            self.assertEqual(sf.shape[1], 4)
            self.assertGreaterEqual(float(suv.min()), 0.0)
            self.assertLessEqual(float(suv.max()), 1.0)
        # AUTO forward_axis must match -Y (Blender front), never backwards +Y.
        v_auto, _, _ = build_prefab_scalp_geometry("ANIME", resolution=16, forward_axis="AUTO")
        v_negy, _, _ = build_prefab_scalp_geometry("ANIME", resolution=16, forward_axis="-Y")
        self.assertTrue(np.allclose(v_auto, v_negy))

    def test_maya_xgen_multi_guide_structure_and_exact_5um_cubic_abc(self):
        # 1. Exact <= 5.0 um chord deviation on a curved 1 cm cubic arch
        p0 = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        p1 = np.array([0.0, 0.005, 0.008], dtype=np.float64)
        p2 = np.array([0.010, 0.005, 0.008], dtype=np.float64)
        p3 = np.array([0.010, 0.0, 0.0], dtype=np.float64)
        poly, pcnt, _, _ = tessellate_cubic_strands_5um(
            np.stack([p0, p1, p2, p3], axis=0), np.array([4], dtype=np.int32),
            np.full(4, 0.001, dtype=np.float64), np.full((4, 3), 0.2, dtype=np.float32),
            chord_error_m=5e-6,
        )
        self.assertEqual(int(pcnt[0]), len(poly))
        self.assertGreater(len(poly), 10)
        ts = np.linspace(0.0, 1.0, 1001)
        mt = 1.0 - ts
        exact = (
            (mt ** 3)[:, None] * p0 + 3.0 * (mt ** 2 * ts)[:, None] * p1
            + 3.0 * (mt * ts ** 2)[:, None] * p2 + (ts ** 3)[:, None] * p3
        )
        # Max distance from analytical Bezier samples to polyline segments
        a, b = poly[:-1], poly[1:]
        ab = b - a
        ab2 = np.maximum(np.sum(ab * ab, axis=1), 1e-18)
        max_err = 0.0
        for q in exact:
            proj = np.clip(np.sum((q[None, :] - a) * ab, axis=1) / ab2, 0.0, 1.0)
            closest = a + proj[:, None] * ab
            d = float(np.sqrt(np.min(np.sum((closest - q[None, :]) ** 2, axis=1))))
            if d > max_err:
                max_err = d
        self.assertLessEqual(max_err, 5.0e-6, f"Cubic tessellation exceeded 5 um: {max_err * 1e6:.2f} um")

        # 1b. Astra's exact 1 m cubic arch counterexample must remain <= 5.0 um even after float32 cast!
        cp1 = np.array([[0.0, 0.0, 0.0], [1.0 / 3.0, 0.445, 0.0], [2.0 / 3.0, 0.445, 0.0], [1.0, 0.0, 0.0]], dtype=np.float64)
        poly1, _, _, _ = tessellate_cubic_strands_5um(cp1, np.array([4], dtype=np.int32), np.full(4, 0.001), np.zeros((4, 3), dtype=np.float32), chord_error_m=5e-6)
        p32 = poly1.astype(np.float32).astype(np.float64)
        ex1 = (mt ** 3)[:, None] * cp1[0] + 3.0 * (mt ** 2 * ts)[:, None] * cp1[1] + 3.0 * (mt * ts ** 2)[:, None] * cp1[2] + (ts ** 3)[:, None] * cp1[3]
        a1, b1 = p32[:-1], p32[1:]
        ab1, ab1_2 = b1 - a1, np.maximum(np.sum((b1 - a1) ** 2, axis=1), 1e-18)
        err1 = max(float(np.sqrt(np.min(np.sum((a1 + np.clip(np.sum((q[None, :] - a1) * ab1, axis=1) / ab1_2, 0.0, 1.0)[:, None] * ab1 - q[None, :]) ** 2, axis=1)))) for q in ex1)
        self.assertLessEqual(err1, 5.0e-6, f"1 m arch float32 error exceeded 5 um: {err1 * 1e6:.3f} um")
        # 1b2. Large post-tessellation ue5_offset_cm (9000 cm) & short-strand budget must refuse loudly!
        cp_off = np.array([[4.8e-6, 0.0, 4.8e-6], [4.8e-6, 0.1, 4.8e-6], [4.8e-6, 0.2, 4.8e-6], [4.8e-6, 0.3, 4.8e-6]], dtype=np.float64)
        with tempfile.TemporaryDirectory() as td_off:
            with self.assertRaises(ValueError):
                write_ue5_groom_abc(os.path.join(td_off, "bad_off.abc"), cp_off, np.array([4], dtype=np.int32), cubic_bezier=True, ue5_offset_cm=(9000.0, 9000.0, 0.0))
        with self.assertRaises(ValueError):
            tessellate_cubic_strands_5um(cp_off[:3], np.array([3], dtype=np.int32), np.full(3, 0.001), np.zeros((3, 3), dtype=np.float32), max_total_points=2)

        # 1c. Atomic bundle rollback restores prior files & leaves zero temp residue on 2nd-file failure
        with tempfile.TemporaryDirectory() as rtd:
            f1, f2 = os.path.join(rtd, "one.abc"), os.path.join(rtd, "two.obj")
            Path(f1).write_bytes(b"ORIG_1"); Path(f2).write_bytes(b"ORIG_2")
            orig_rep, n_calls = shared_replace.replace, [0]
            def _boom(src, dst):
                n_calls[0] += 1
                if n_calls[0] == 2:
                    raise OSError("injected_replace_fail")
                return orig_rep(src, dst)
            with mock.patch.object(shared_replace, "replace", side_effect=_boom):
                with self.assertRaises(OSError):
                    atomic_publish_bundle([(f1, b"NEW_1"), (f2, b"NEW_2")])
            self.assertEqual(Path(f1).read_bytes(), b"ORIG_1")
            self.assertEqual(Path(f2).read_bytes(), b"ORIG_2")
            self.assertEqual(set(os.listdir(rtd)), {"one.abc", "two.obj"})

        # 2. Multi-guide (1, 2, 24) XGen Ogawa structural validity + per-corner OBJ vt + UE5 5 um .abc
        t = np.linspace(0.0, 1.0, 10)
        sv, sf, suv = build_prefab_scalp_geometry("REALISTIC", resolution=12)
        s_tris = np.hstack([sf[:, :3], sf[:, [0, 2, 3]]]).reshape(-1, 3)
        with tempfile.TemporaryDirectory() as td:
            for n_guides in (1, 2, 24):
                strands = [np.column_stack([0.08 * np.cos(a) + 0.02 * np.sin(t * 4.0), np.full_like(t, 0.08 * np.sin(a)), 1.75 - 0.26 * (t ** 1.2)]) for a in np.linspace(0, 5.5, n_guides)]
                pts, cnt = np.vstack(strands), np.full(n_guides, 10, dtype=np.int32)
                g_abc = os.path.join(td, f"classic_{n_guides}.abc")
                rg = write_maya_xgen_bundle(g_abc, pts, cnt, profile="GUIDES", scalp_verts=sv, scalp_tris=s_tris, scalp_uv=suv)
                self.assertTrue(os.path.isfile(rg["filepath"]) and os.path.isfile(rg["scalp_path"]) and os.path.isfile(rg["script_path"]))
                self.assertEqual(rg["curves"], n_guides)
                g_names = verify_xgen_ogawa_structure(Path(g_abc).read_bytes(), expected_root_children=1, expected_nested_children=n_guides)
                self.assertEqual(len(g_names), n_guides)
                if n_guides == 24:
                    obj_txt = Path(rg["scalp_path"]).read_text(encoding="utf-8")
                    self.assertIn("vt ", obj_txt)
                    self.assertIn("f 1/1 ", obj_txt)

            i_abc = os.path.join(td, "inter.abc")
            ri = write_maya_xgen_bundle(i_abc, pts, cnt, profile="INTERACTIVE")
            self.assertEqual(ri["curves"], 24)
            verify_xgen_ogawa_structure(Path(i_abc).read_bytes(), expected_root_children=1)

            ue_abc = os.path.join(td, "ue_cubic.abc")
            ru = write_ue5_groom_abc(ue_abc, pts, cnt, cubic_bezier=True, verify=True)
            self.assertEqual(ru["curves"], 24)
            self.assertGreater(ru["points"], len(pts))
            insp = inspect_ogawa_groom(ue_abc)
            self.assertEqual(insp["groom_version"], (1, 5))
            self.assertTrue(insp["counts_sum_matches"])

    def test_schemas_ui_cards_readiness_and_multilingual_discovery(self):
        op = action_catalog.validate_operation({
            "kind": "mesh_to_hair_groom", "target": MESH_H,
            "parameters": {
                "solver_backend": "NATIVE_VOLUMETRIC", "groom_mode": "HEAD_HAIR",
                "groom_preset": "STANDARD", "strand_count": 20000, "segments_per_strand": 24,
                "export_abc_cubic": True, "export_xgen_path": "/tmp/test_xgen.abc", "xgen_profile": "GUIDES",
            },
        })
        self.assertEqual(op["parameters"]["strand_count"], 20000)
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "mesh_to_hair_groom", "target": MESH_H,
                "parameters": {"output_mode": "HAIR_CARDS", "export_xgen_path": "/tmp/bad.abc"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "mesh_to_hair_groom", "target": MESH_H,
                "parameters": {"export_abc_path": "/tmp/same.abc", "export_xgen_path": "/tmp/same.abc"},
            })

        # Typed groom_stack_ops FIT_PREFAB_SCALP & EXPORT_XGEN
        op_sc = action_catalog.validate_operation({
            "kind": "groom_stack_ops", "target": HEAD_H,
            "parameters": {"groom_type": "FIT_PREFAB_SCALP", "prefab_preset": "ANIME", "facing_axis": "-Y"},
        })
        self.assertEqual(op_sc["parameters"]["groom_type"], "FIT_PREFAB_SCALP")
        op_xg = action_catalog.validate_operation({
            "kind": "groom_stack_ops", "target": MESH_H,
            "parameters": {"groom_type": "EXPORT_XGEN", "export_xgen_path": "/tmp/out_xgen.abc", "xgen_profile": "GUIDES"},
        })
        self.assertEqual(op_xg["parameters"]["groom_type"], "EXPORT_XGEN")

        op_hc = action_catalog.validate_operation({
            "kind": "create_hair_cards", "target": None,
            "parameters": {"source_mode": "FROM_CURVES", "source_object": MESH_H, "head_object": HEAD_H, "card_style": "ANIME_BLADES"},
        })
        self.assertEqual(op_hc["parameters"]["card_style"], "ANIME_BLADES")

        # HairCardStudioCard default height delta == 0 in PRESET mode, clamps FROM_CURVES card_style cleanly
        hsrc = _FakeHCSource()
        hcard, host = hc_card.HairCardStudioCard(hsrc), _FakeHost()
        p0 = hcard.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        hcard.act("card_style", "REALISTIC_LAYERS", host)
        hcard.act("source_mode", "FROM_CURVES", host)
        self.assertEqual(hcard.card_style, "ANIME_BLADES")
        hcard.act("create", None, host)
        self.assertEqual(hsrc.calls[-1][1]["card_style"], "ANIME_BLADES")
        hcard.act("source_mode", "PRESET", host)
        self.assertEqual(hcard.card_style, "STANDARD")
        self.assertGreater(p0.card[3], 200)

        # V27CharCard collapsed disclosure keeps default height <= 760 in LTR & RTL, sticky vol_configured survives fold
        csrc = _FakeCharSource()
        ccard = char_card.V27CharCard(csrc)
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                pl = ccard.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLessEqual(pl.card[3], 760)
        ccard.act("toggle_vol_sec", None, host)
        self.assertTrue(ccard.vol_open)
        ccard.act("vol_groom_mode", "FACIAL_HAIR", host)
        ccard.act("vol_facial_preset", "LONG_BEARD", host)
        ccard.act("toggle_vol_sec", None, host)
        self.assertFalse(ccard.vol_open)
        self.assertTrue(ccard.vol_configured)
        ccard.act("mesh_to_hair", None, host)
        self.assertEqual(csrc.last_params["vol_groom_mode"], "FACIAL_HAIR")
        self.assertEqual(csrc.last_params["vol_facial_preset"], "LONG_BEARD")
        self.assertTrue(csrc.last_params["vol_configured"])

        # Readiness + EN + held-out continuous/punctuated CJK Discovery parity + non-hair anime precision
        comp = system_readiness.components_readiness()
        self.assertIn("anyhair_volumetric", comp["optional_backends"])
        for q in (
            "anyhair", "anime_blades", "maya_xgen", "prefab_scalp",
            "把头发转成二次元卡片", "把头发转成二次元卡片，用Maya导出", "3D 二次元发片",
            "动漫风格发片", "把头发做成动漫发片", "リアルな髪をアニメ風のヘアカードに", "髪をヘアカードに変換",
        ):
            res_f = disc_guides.search_feature_catalog(q, limit=5)
            fids = [m["id"] for m in res_f["matches"]]
            self.assertIn("volumetric_mesh_to_hair", fids, f"Feature query {q!r} missed volumetric_mesh_to_hair: {fids}")
            res_a = agent_catalog_ux.search_action_catalog(q, limit=5)
            akinds = [m["kind"] for m in res_a["matches"]]
            self.assertTrue(any(k in akinds for k in ("create_hair_cards", "mesh_to_hair_groom", "groom_stack_ops")), f"Action query {q!r} missed: {akinds}")
        for neg_q in ("二次元建筑", "アニメ背景", "把建筑从写实转二次元"):
            na = [m["kind"] for m in agent_catalog_ux.search_action_catalog(neg_q, limit=1)["matches"]]
            nf = [m["id"] for m in disc_guides.search_feature_catalog(neg_q, limit=1)["matches"]]
            self.assertNotIn("create_hair_cards", na)
            self.assertNotIn("volumetric_mesh_to_hair", nf)

        # Shared work estimator + exact-revision cap covers MUSTACHE/GOATEE 64k x 48 & AUTO native triggers
        from angelo_agent import action_v300_registry as reg300
        from angelo_agent.studios.anyhair import card_section, curves_fingerprint, presets as ah_presets
        self.assertNotIn("STANDARD", [k for k, _ in card_section.CARD_STYLE_CHOICES])
        for fp_name in ("MUSTACHE", "GOATEE", "SHORT_BEARD", "LONG_BEARD"):
            est = ah_presets.estimate_mesh_to_hair_counts({"groom_mode": "FACIAL_HAIR", "facial_preset": fp_name, "strand_count": 64000, "segments_per_strand": 48})
            self.assertLessEqual(est["total_points"], curves_fingerprint.MAX_HAIR_CURVES_POINTS)
            self.assertLessEqual(est["estimated_bytes"], curves_fingerprint.MAX_HAIR_CURVES_BYTES)
        ev_auto, _, _ = reg300.v300_work_counts("mesh_to_hair_groom", {"solver_backend": "AUTO", "parting_mode": "LEFT"}, (0, 0, 0))
        self.assertGreaterEqual(ev_auto, 400_000)

        # Exact Cox-de Boor cyclic NURBS closes a 100 mm square with zero endpoint gap
        with mock.patch.dict(sys.modules, {"bmesh": mock.MagicMock(), "bpy": mock.MagicMock(), "mathutils": mock.MagicMock()}):
            from angelo_agent.studios.anyhair import blender_extract
            sq = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.1, 0.1, 0.0], [0.0, 0.1, 0.0]], dtype=np.float64)
            nurbs_cyc = blender_extract._sample_nurbs_cubic(sq, cyclic=True, order=4, subdiv=4)
            self.assertLess(float(np.linalg.norm(nurbs_cyc[0] - nurbs_cyc[-1])), 1e-9)
            nurbs_ep = blender_extract._sample_nurbs_cubic(sq, cyclic=False, order=3, weights=[1.0, 4.0, 4.0, 1.0], endpoint=True, subdiv=4)
            self.assertLess(float(np.linalg.norm(nurbs_ep[0] - sq[0])), 1e-9)
            self.assertLess(float(np.linalg.norm(nurbs_ep[-1] - sq[-1])), 1e-9)

        # Internal guide-builder failure injection must register curve, material & object via on_alloc BEFORE failing
        with mock.patch.dict(sys.modules, {"bmesh": mock.MagicMock(), "bpy": mock.MagicMock(), "mathutils": mock.MagicMock(), "mathutils.bvhtree": mock.MagicMock()}):
            import importlib
            from angelo_agent import hair_card_build as hcb
            importlib.reload(hcb)
            allocs = []
            hcb.bpy.data.curves.new.return_value.splines.new.side_effect = RuntimeError("spline_boom")
            with self.assertRaises(RuntimeError):
                hcb.build_guide_preview_obj(mock.MagicMock(), mock.MagicMock(children=[], name="HC"), [{"kind": "cards", "id": "c", "color_hex": "#FFFFFF", "strands": [np.zeros((3, 3))]}], on_alloc=lambda k, b: allocs.append(k))
            self.assertIn("curve", allocs)
            self.assertIn("material", allocs)
            allocs2 = []
            hcb.bpy.data.curves.new.return_value.splines.new.side_effect = None
            sc_boom = mock.MagicMock(); sc_boom.collection.objects.link.side_effect = RuntimeError("link_boom")
            with self.assertRaises(RuntimeError):
                hcb.build_guide_preview_obj(sc_boom, mock.MagicMock(children=[], name="HC"), [{"kind": "cards", "id": "c", "color_hex": "#FFFFFF", "strands": [np.zeros((3, 3))]}], on_alloc=lambda k, b: allocs2.append(k))
            self.assertEqual(allocs2, ["curve", "material", "object"])

    def test_spdx_headers_and_500_loc_cap(self):
        anyhair_dir = ADDON / "studios" / "anyhair"
        for p in sorted(anyhair_dir.glob("*.py")):
            text = p.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", text[:240], p.name)
            self.assertLessEqual(len(lines), 500, f"{p.name} has {len(lines)} lines (> 500)")


if __name__ == "__main__":
    unittest.main()
