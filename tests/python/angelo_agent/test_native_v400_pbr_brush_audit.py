# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adversarial audit regression suite for Angelo v4.0.0 Painterly PBR Brush Engine & .abr Importer."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ctypes
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    agent_catalog_ux,
    card_kit,
    gpu_sim_v40_brush_bridge as brush_bridge,
    pbr_paint_card as card_mod,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.pbr_paint_v2 import (  # noqa: E402
    abr_desc,
    abr_io,
    abr_parser,
    brush_dynamics as dyn,
    brush_spec,
    brush_tab,
    stroke_session,
)
from test_native_cloth_refit import VIEW  # noqa: E402
from test_native_v400_pbr_brush_studio import _desc_id, _desc_obj, _desc_utf16  # noqa: E402

MESH = "obj:" + "d" * 32 + ":0"


class _DummyHost:
    def redraw(self):
        pass

    def close(self, _reason):
        pass


class _PagedSource:
    def __init__(self, n_presets=40):
        self.calls = []
        self._presets = tuple((f"IMP_P_{i:02d}", f"Pack Brush {i:02d}") for i in range(n_presets))

    def snapshot(self):
        return card_mod.Snapshot(object_name="Bust", layer_count=2, brush_presets=self._presets)

    def apply(self, action, preset, host=None, params=None):
        self.calls.append((action, preset, dict(params or {})))
        return (True, "done", "ok", "")


class SchemaAndContractAuditTests(unittest.TestCase):
    def test_omitted_resolution_and_preset_scalars_preserved(self):
        op = validate_operation({
            "kind": "pbr_paint_layer", "target": MESH,
            "parameters": {
                "operation": "PAINT_3D_STROKE", "brush_preset": "WATERCOLOR_WASH",
                "stroke_points_3d": [[0.0, 0.0, 0.0], [0.2, 0.0, 0.0]],
            },
        })
        p = op["parameters"]
        self.assertIsNone(p["resolution"])
        self.assertIsNone(p["opacity"])
        self.assertIsNone(p["brush_hardness"])
        self.assertIsNone(p["brush_flow"])
        cfg, hrd, flw, opc = brush_spec.resolve_brush_config(p["brush_preset"], p["brush"], {}, strict=True)
        self.assertAlmostEqual(hrd, 0.35, places=3)
        self.assertAlmostEqual(flw, 0.55, places=3)
        self.assertAlmostEqual(opc, 0.78, places=3)
        self.assertEqual(cfg["tip"]["id"], "WATERCOLOR_BLOB")

    def test_strict_refusals_and_new_typed_ops(self):
        # Empty stroke_points_3d refused on PAINT_3D_STROKE
        with self.assertRaises(ValueError):
            validate_operation({"kind": "pbr_paint_layer", "target": MESH, "parameters": {"operation": "PAINT_3D_STROKE"}})
        # Misspelled preset refused with actionable suggestion
        with self.assertRaises(ValueError) as cm:
            validate_operation({
                "kind": "pbr_paint_layer", "target": MESH,
                "parameters": {"operation": "PAINT_STROKE", "brush_preset": "WATERCOLOUR_WASH"},
            })
        self.assertIn("WATERCOLOR_WASH", str(cm.exception))
        # Conflicting stencil + preset refused
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "pbr_paint_layer", "target": MESH,
                "parameters": {"operation": "PAINT_STROKE", "brush_preset": "WATERCOLOR_WASH", "stencil": "CRACK_STAMP"},
            })
        # IMPORT_BRUSHES / SAVE_BRUSH_PRESET / DELETE_BRUSH_PRESET require filepath / preset_name
        with self.assertRaises(ValueError):
            validate_operation({"kind": "pbr_paint_layer", "target": MESH, "parameters": {"operation": "IMPORT_BRUSHES"}})
        with self.assertRaises(ValueError):
            validate_operation({"kind": "pbr_paint_layer", "target": MESH, "parameters": {"operation": "SAVE_BRUSH_PRESET"}})
        # Valid ERASE_STROKE, uv_points polyline, mask_value, channels, low 0.01 flow, LIST_BRUSHES
        op_uv = validate_operation({
            "kind": "pbr_paint_layer", "target": MESH,
            "parameters": {
                "operation": "PAINT_STROKE", "uv_points": [[0.2, 0.2], [0.5, 0.5], [0.8, 0.6]],
                "stroke_pressures": [0.3, 0.8, 1.0], "brush_flow": 0.01, "channels": "COLOR",
            },
        })
        self.assertEqual(op_uv["parameters"]["channels"], "COLOR")
        self.assertAlmostEqual(op_uv["parameters"]["brush_flow"], 0.01)
        op_er = validate_operation({
            "kind": "pbr_paint_layer", "target": MESH,
            "parameters": {"operation": "ERASE_STROKE", "uv_point": [0.5, 0.5]},
        })
        self.assertEqual(op_er["parameters"]["operation"], "ERASE_STROKE")
        op_lb = validate_operation({
            "kind": "pbr_paint_layer", "target": MESH,
            "parameters": {"operation": "LIST_BRUSHES", "page_offset": 10, "page_limit": 25},
        })
        self.assertEqual(op_lb["parameters"]["page_limit"], 25)


class KernelCorrectnessAndAbiAuditTests(unittest.TestCase):
    def test_erase_wet_edges_and_channel_isolation_parity(self):
        tip = dyn.build_tip_mips_u16("ROUND_SOFT", analytic=True)
        cfg = brush_spec.default_brush_config()
        pt = [{"pos": (64.0, 64.0, 0.0), "normal": (0.0, 0.0, 1.0), "udim": 1001, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False}]
        dabs, *_ = dyn.generate_stroke_dabs(
            pt, cfg, base_radius=24.0, base_hardness=0.7, base_flow=0.8, base_opacity=0.6,
            fg_rgb=(0.9, 0.2, 0.1), rmh_base=(0.2, 0.9, 0.8), seed=5,
            main_tip_set=tip, footprint="TEXEL", resolution=128,
        )
        # 1. ERASE with wet_cfg + dither_8bit=True must NEVER alter RGB, RMH, or create a wet rim!
        init_c = np.full((128, 128, 4), (0.35, 0.65, 0.85, 0.90), dtype=np.float32)
        init_r = np.full((128, 128, 4), (0.45, 0.25, 0.55, 1.0), dtype=np.float32)
        outs_er = {}
        for bk in ("CPU", "NUMPY"):
            oc, or_ = init_c.copy(), init_r.copy()
            s = stroke_session.PbrStrokeSession(
                128, footprint="TEXEL", target="ERASE",
                wet_cfg={"width": 0.2, "strength": 0.8, "darken": 0.4, "ridge": 0.2},
                base_diam_px=48.0, constant_opacity=0.6,
            )
            self.assertFalse(s.wet_enabled)
            s.add_dabs(dabs, [tip], backend=bk)
            s.resolve_into_buffers({1001: init_c}, {1001: init_r}, {1001: oc}, {1001: or_}, dither_8bit=True, dither_seed=9, backend=bk)
            outs_er[bk] = (oc, or_)
            np.testing.assert_allclose(oc[..., :3], init_c[..., :3], atol=0.0)
            np.testing.assert_allclose(or_, init_r, atol=0.0)
            self.assertLess(float(oc[64, 64, 3]), 0.65)
            # 8-bit TPDF dither quantizes boundary pixels within 1/255 LSB
            self.assertLessEqual(float(np.max(oc[..., 3])), 0.90 + (1.0 / 255.0) + 1e-6)
        np.testing.assert_allclose(outs_er["CPU"][0], outs_er["NUMPY"][0], atol=1e-4)

        # 2. Channel isolation: channels=1 (COLOR only) keeps RMH exact; channels=2 (RMH only) keeps RGBA exact!
        for ch_bits in (1, 2):
            for bk in ("CPU", "NUMPY"):
                oc, or_ = init_c.copy(), init_r.copy()
                s = stroke_session.PbrStrokeSession(128, footprint="TEXEL", target="CHANNELS", channels=ch_bits, constant_opacity=0.8)
                s.add_dabs(dabs, [tip], backend=bk)
                s.resolve_into_buffers({1001: init_c}, {1001: init_r}, {1001: oc}, {1001: or_}, dither_8bit=True, dither_seed=11, backend=bk)
                if ch_bits == 1:
                    np.testing.assert_allclose(or_, init_r, atol=0.0)
                    self.assertGreater(float(np.max(np.abs(oc - init_c))), 0.1)
                else:
                    np.testing.assert_allclose(oc, init_c, atol=0.0)
                    self.assertGreater(float(np.max(np.abs(or_ - init_r))), 0.1)

    def test_dual_overlay_hardmix_zero_leak_and_non128_border_wet_edges(self):
        # Where main coverage s == 0 and dual coverage d > 0, OVERLAY & HARD_MIX MUST stay exactly 0!
        tip = dyn.build_tip_mips_u16("ROUND_SOFT", analytic=True)
        cfg = brush_spec.default_brush_config()
        cfg["dual"] = {"tip": "ROUND_SOFT", "mode": "HARD_MIX", "scale": 2.0, "spacing": 0.25, "scatter": 0.0, "both_axes": False, "count": 1, "flip": False}
        pt = [{"pos": (64.0, 64.0, 0.0), "normal": (0.0, 0.0, 1.0), "udim": 1001, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False}]
        dabs, *_ = dyn.generate_stroke_dabs(
            pt, cfg, base_radius=12.0, base_hardness=0.9, base_flow=1.0, base_opacity=1.0,
            fg_rgb=(1.0, 0.1, 0.1), rmh_base=(0.5, 0.0, 0.5), seed=12,
            main_tip_set=tip, dual_tip_set=tip, footprint="TEXEL", resolution=128,
        )
        for dm in ("OVERLAY", "HARD_MIX"):
            for bk in ("CPU", "NUMPY"):
                pc = {1001: np.zeros((128, 128, 4), dtype=np.float32)}
                pr = {1001: np.full((128, 128, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)}
                oc, or_ = {1001: pc[1001].copy()}, {1001: pr[1001].copy()}
                s = stroke_session.PbrStrokeSession(128, footprint="TEXEL", target="CHANNELS", has_dual_plane=True, dual_mode=dm, constant_opacity=1.0)
                s.add_dabs(dabs, [tip, tip], backend=bk)
                s.resolve_into_buffers(pc, pr, oc, or_, backend=bk)
                # Outside main radius 12 (e.g. at r=20 -> pixel (64, 84)) dual d>0, s==0 -> alpha MUST be 0!
                self.assertEqual(float(oc[1001][64, 84, 3]), 0.0, f"{dm}/{bk} leaked outside main stroke!")

        # Non-128-multiple res=200 + Wet Edges touching canvas edge: C++ vs NumPy parity & no false border spike
        d_edge, *_ = dyn.generate_stroke_dabs(
            [{"pos": (195.0, 100.0, 0.0), "normal": (0.0, 0.0, 1.0), "udim": 1001, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False}],
            brush_spec.default_brush_config(), base_radius=20.0, base_hardness=0.9, base_flow=0.8, base_opacity=0.9,
            fg_rgb=(0.2, 0.4, 0.9), rmh_base=(0.5, 0.0, 0.5), seed=3, main_tip_set=tip, footprint="TEXEL", resolution=200,
        )
        res_b = {}
        for bk in ("CPU", "NUMPY"):
            pc = {1001: np.zeros((200, 200, 4), dtype=np.float32)}
            pr = {1001: np.full((200, 200, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)}
            oc, or_ = {1001: pc[1001].copy()}, {1001: pr[1001].copy()}
            s = stroke_session.PbrStrokeSession(200, footprint="TEXEL", target="CHANNELS",
                                                wet_cfg={"width": 0.18, "strength": 0.7, "darken": 0.3, "ridge": 0.1},
                                                base_diam_px=40.0, constant_opacity=0.9)
            s.add_dabs(d_edge, [tip], backend=bk)
            s.resolve_into_buffers(pc, pr, oc, or_, backend=bk)
            res_b[bk] = oc[1001]
        np.testing.assert_allclose(res_b["CPU"], res_b["NUMPY"], atol=1e-4)
        # Pixel right at clipped right boundary (100, 199) should NOT exceed interior core brightness/rim artificially
        self.assertLessEqual(float(res_b["CPU"][100, 199, 3]), float(res_b["CPU"][100, 195, 3]) + 0.05)

    def test_rotated_square_obb_and_silhouette_dir_frozen(self):
        # 45-degree rotated SQUARE_CHISEL OBB must reach sqrt(2)*R without clipping its corners
        sq = dyn.build_tip_mips_u16("SQUARE_CHISEL")
        cfg = brush_spec.default_brush_config()
        cfg["tip"].update({"id": "SQUARE_CHISEL", "angle": 45.0, "roundness": 1.0})
        dabs, *_ = dyn.generate_stroke_dabs(
            [{"pos": (64.0, 64.0, 0.0), "normal": (0.0, 0.0, 1.0), "udim": 1001, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False}],
            cfg, base_radius=20.0, base_hardness=0.9, base_flow=1.0, base_opacity=1.0,
            fg_rgb=(1.0, 1.0, 1.0), rmh_base=(0.5, 0.0, 0.5), seed=1, main_tip_set=sq, footprint="TEXEL", resolution=128,
        )
        self.assertGreater(dabs[0]["hi"][0] - dabs[0]["lo"][0], 2.0 * 20.0 * 1.35)
        # Silhouette dir_frozen preserves provided direction instead of overwriting from finite difference
        cfg_dir = brush_spec.default_brush_config()
        cfg_dir["shape"]["angle"]["control"] = "DIRECTION"
        d_froz, *_ = dyn.generate_stroke_dabs(
            [
                {"pos": (0.0, 0.0, 0.0), "normal": (0.0, 0.0, 1.0), "dir": (0.0, 1.0, 0.0), "dir_frozen": True, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False},
                {"pos": (1.0, 0.0, 0.0), "normal": (0.0, 0.0, 1.0), "dir": (0.0, 1.0, 0.0), "dir_frozen": True, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False},
            ],
            cfg_dir, base_radius=0.25, base_hardness=0.5, base_flow=1.0, base_opacity=1.0,
            fg_rgb=(1.0, 0.0, 0.0), rmh_base=(0.5, 0.0, 0.5), seed=2, main_tip_set=sq, footprint="SURFACE", resolution=128,
        )
        self.assertGreater(len(d_froz), 0)
        # Frozen direction is +Y -> inv_u should be aligned along +Y (not overwritten by +X segment!)
        iu = d_froz[0]["inv_u"]
        self.assertGreater(abs(iu[1]), abs(iu[0]) * 5.0)

    def test_cpp_abi_v2_rejects_malformed_inputs_safely(self):
        lib = brush_bridge._ensure_brush_protos()
        if lib is None:
            self.skipTest("Compiled C++17 brush dylib not configured via ANGELO_GPU_SIM_LIB")
        # Bad struct_size on desc -> negative rc
        desc = brush_bridge._BrushBatchDescC(struct_size=8, abi_version=brush_bridge.ANGELO_PBR_BRUSH_ABI_VERSION)
        rc = lib.angelo_gpu_sim_pbr_brush_dabs(ctypes.byref(desc), None, None, None, None, 0)
        self.assertLess(rc, 0)
        # NaN in dab -> negative rc
        tip = brush_bridge._BrushTipC(struct_size=ctypes.sizeof(brush_bridge._BrushTipC), analytic=1)
        planes = np.zeros((7, 128, 128), dtype=np.float32)
        tile = brush_bridge._StrokeTileC(
            struct_size=ctypes.sizeof(brush_bridge._StrokeTileC),
            udim=1001, tx=0, ty=0, planes=planes.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        )
        dab = brush_bridge._BrushDabC(
            struct_size=ctypes.sizeof(brush_bridge._BrushDabC),
            center=(ctypes.c_float * 3)(float("nan"), 64.0, 0.0),
            inv_u=(ctypes.c_float * 3)(0.1, 0.0, 0.0), inv_v=(ctypes.c_float * 3)(0.0, 0.1, 0.0),
            normal=(ctypes.c_float * 3)(0.0, 0.0, 1.0), inv_depth=1.0, flow=0.5, opacity=1.0, hardness=0.5,
        )
        desc_ok = brush_bridge._BrushBatchDescC(
            struct_size=ctypes.sizeof(brush_bridge._BrushBatchDescC),
            abi_version=brush_bridge.ANGELO_PBR_BRUSH_ABI_VERSION,
            footprint=0, resolution=128, tile_size=128, num_tiles=1, num_dabs=1, num_tips=1, plane_flags=0, channels=3,
        )
        changed = (ctypes.c_uint8 * 1)()
        # Bad tile tx < 0 -> negative rc
        bad_tile = brush_bridge._StrokeTileC(
            struct_size=ctypes.sizeof(brush_bridge._StrokeTileC),
            udim=1001, tx=-1, ty=0, planes=planes.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        )
        rc_tile = lib.angelo_gpu_sim_pbr_brush_dabs(
            ctypes.byref(desc_ok), ctypes.byref(tip), ctypes.byref(dab), ctypes.byref(bad_tile), changed, 0,
        )
        self.assertLess(rc_tile, 0)
        # NaN in dab -> safely rejected or skipped with zero pixel mutation and no NaN propagation
        rc_nan = lib.angelo_gpu_sim_pbr_brush_dabs(
            ctypes.byref(desc_ok), ctypes.byref(tip), ctypes.byref(dab), ctypes.byref(tile), changed, 0,
        )
        self.assertEqual(changed[0], 0)
        self.assertTrue(np.all(planes == 0.0) and np.all(np.isfinite(planes)), f"rc_nan={rc_nan}")


class RealWorldAbrAndUiAuditTests(unittest.TestCase):
    def test_real_world_photoshop_cc_abr_keys_groups_and_io_hardening(self):
        # Nested Photoshop CC brush group + real keys: H   , Strt, Brgh, Wtdg, Nose, Rpt , Mnm , bVTy=7, LBrn, Pth , ObAr
        br_tip = _desc_obj("computedBrush", [
            ("Spcn", "UntF", b"#Prc" + struct.pack(">d", 15.0)),
            ("Dmtr", "UntF", b"#Pxl" + struct.pack(">d", 48.0)),
            ("Hrdn", "UntF", b"#Prc" + struct.pack(">d", 70.0)),
        ])
        preset = _desc_obj("brushPreset", [
            ("Nm  ", "TEXT", _desc_utf16("CC Watercolor")),
            ("Brsh", "Objc", br_tip),
            ("useTipDynamics", "bool", b"\x01"),
            ("szVr", "Objc", _desc_obj("brVr", [("bVTy", "long", struct.pack(">i", 2)), ("jitter", "UntF", b"#Prc" + struct.pack(">d", 25.0)), ("Mnm ", "UntF", b"#Prc" + struct.pack(">d", 30.0))])),
            ("angleDynamics", "Objc", _desc_obj("brVr", [("bVTy", "long", struct.pack(">i", 7)), ("jitter", "UntF", b"#Prc" + struct.pack(">d", 10.0))])),
            ("useScatter", "bool", b"\x01"),
            ("scatterDynamics", "Objc", _desc_obj("brVr", [("jitter", "UntF", b"#Prc" + struct.pack(">d", 55.0))])),
            ("useDualBrush", "bool", b"\x01"),
            ("dualBrush", "Objc", _desc_obj("dualBrush", [
                ("Brsh", "Objc", br_tip), ("BlnM", "enum", _desc_id("BlnM") + _desc_id("LBrn")),
            ])),
            ("useColorDynamics", "bool", b"\x01"),
            ("H   ", "UntF", b"#Prc" + struct.pack(">d", 12.0)),
            ("Strt", "UntF", b"#Prc" + struct.pack(">d", 18.0)),
            ("Brgh", "UntF", b"#Prc" + struct.pack(">d", 22.0)),
            ("Wtdg", "bool", b"\x01"),
            ("Nose", "bool", b"\x01"),
            ("Rpt ", "bool", b"\x01"),
            ("useTexture", "bool", b"\x01"),
            ("extraPath", "Pth ", struct.pack(">I", 4) + b"abcd"),
        ])
        group = _desc_obj("brushGroup", [("Nm  ", "TEXT", _desc_utf16("Folder")), ("Brsh", "VlLs", struct.pack(">I", 1) + b"Objc" + preset)])
        root = _desc_obj("null", [("Brsh", "VlLs", struct.pack(">I", 1) + b"Objc" + group)])
        desc_sec = struct.pack(">I", 16) + root
        # Insert 1 padding byte before second 8BIM to exercise non-cumulative 8BIM resync
        blob = struct.pack(">HH", 10, 2) + b"8BIMpatt" + struct.pack(">I", 1) + b"\x00" + b"8BIMdesc" + struct.pack(">I", len(desc_sec)) + desc_sec
        res = abr_parser.parse_abr_bytes(blob)
        self.assertEqual(len(res.presets), 1)
        b = res.presets[0]["brush"]
        self.assertAlmostEqual(b["shape"]["size"]["min"], 0.30, places=3)
        self.assertEqual(b["shape"]["angle"]["control"], "DIRECTION")
        self.assertAlmostEqual(b["scatter"]["amount"], 0.55, places=3)
        self.assertEqual(b["dual"]["mode"], "LINEAR_BURN")
        self.assertAlmostEqual(b["color"]["hue"], 0.12, places=3)
        self.assertAlmostEqual(b["color"]["saturation"], 0.18, places=3)
        self.assertAlmostEqual(b["color"]["brightness"], 0.22, places=3)
        self.assertIsNotNone(b["wet_edges"])
        self.assertGreater(b["noise"], 0.0)
        self.assertGreater(b["buildup"], 0.0)
        self.assertIn("texture_pattern", res.unsupported_features)

        # Windows reserved stem with double extension blocked; __MACOSX skipped in zip; EOF TIFF IFD parsed
        with self.assertRaises(abr_io.BrushImportError):
            abr_io.check_safe_name("pack/CON.tar.abr")
        with tempfile.TemporaryDirectory() as tmp:
            zp = Path(tmp) / "mac.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("__MACOSX/._brush.abr", b"junk")
                zf.writestr("sub\\ok.abr", blob)
            members = abr_io.read_zip_brush_pack(zp)
            self.assertEqual(len(members), 1)
            self.assertEqual(members[0][0], "sub/ok.abr")
            # Little-endian TIFF with IFD placed past 16 KiB (EOF IFD!)
            tp = Path(tmp) / "eof_ifd.tif"
            ifd_off = 20000
            ifd = struct.pack("<H", 2) + struct.pack("<HHII", 256, 4, 1, 64) + struct.pack("<HHII", 257, 4, 1, 48) + struct.pack("<I", 0)
            tp.write_bytes(b"II" + struct.pack("<HI", 42, ifd_off) + b"\x00" * (ifd_off - 8) + ifd)
            self.assertEqual(abr_io.inspect_image_file_header(tp), ("TIFF", 64, 48))

    def test_lossless_brush_tab_roundtrip_pagination_discovery_and_hygiene(self):
        src = _PagedSource(40)
        card = card_mod.PbrPaintCard(src)
        host = _DummyHost()
        # 1. Lossless round-trip across ALL 10 built-in presets + exotic non-UI fields
        for pid in brush_spec.BUILTIN_PRESET_IDS:
            cfg, hrd, flw, opc = brush_spec.resolve_brush_config(pid)
            brush_tab.load_brush_config_into_card(card, cfg, hardness=hrd, flow=flw, opacity=opc)
            self.assertEqual(brush_tab.serialize_brush_config(card), cfg, f"Round-trip drifted for {pid}")
        exotic = brush_spec.default_brush_config()
        exotic["tip"]["flip_x"] = True
        exotic["color"]["purity"] = 0.4
        exotic["color"]["fg_bg"]["control"] = "PEN_PRESSURE"
        exotic["transfer"]["flow"]["min"] = 0.25
        exotic["dual"] = {"tip": "CHALK_BLOCK", "mode": "MULTIPLY", "scale": 0.7, "spacing": 0.2, "scatter": 0.3, "both_axes": True, "count": 2, "flip": True}
        brush_tab.load_brush_config_into_card(card, exotic)
        self.assertEqual(brush_tab.serialize_brush_config(card), exotic)

        # 2. Pagination accesses all 50 presets (10 built-in + 40 imported) and fits short 2x viewport
        card.act("tab_select", "BRUSH", host)
        card.act("preset_page_next", None, host)
        self.assertEqual(card.preset_page, 1)
        ui_state = card_kit.UiState()
        plan = card.layout(VIEW, 1280, 620, 2.0, ui_state)
        self.assertLessEqual(plan.card[3], 620)

        # 3. Paint / Erase / Mask / Channel isolation forwarding
        card.act("paint_target", "ERASE", host)
        card.act("paint_channels", "COLOR", host)
        card.act("paint_brush", None, host)
        self.assertEqual(src.calls[-1][2]["paint_target"], "ERASE")
        self.assertEqual(src.calls[-1][2]["channels"], "COLOR")

        # 4. Expanded agent discovery queries
        for q in ("eraser", "erase", "buildup", "airbrush", "impasto", "smoothing", "watercolor", "chalk", "abr", "dual brush", "wet edges", "brush preset"):
            f_res = agent_catalog_ux.search_action_catalog(q, scope="FEATURE", limit=8)
            self.assertIn("pbr_paint", [m["id"] for m in f_res["matches"]], f"FEATURE query {q!r} missed pbr_paint")
            a_res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=8)
            self.assertIn("pbr_paint_layer", [m["kind"] for m in a_res["matches"]], f"ACTION query {q!r} missed pbr_paint_layer")

        # 5. File size (<= 500 lines) & cross-platform parity invariant on all brush studio modules
        checked = [
            ROOT / "intern/angelo_gpu_sim/gpu_sim_v40_brush_cpu.cpp",
            ROOT / "intern/angelo_gpu_sim/gpu_sim_v40_brush_resolve_cpu.cpp",
            ROOT / "scripts/addons_core/angelo_agent/gpu_sim_v40_brush_bridge.py",
            ROOT / "scripts/addons_core/angelo_agent/pbr_paint_spec.py",
            ROOT / "scripts/addons_core/angelo_agent/pbr_paint_ops.py",
            ROOT / "scripts/addons_core/angelo_agent/pbr_brush_tool.py",
            ROOT / "scripts/addons_core/angelo_agent/pbr_paint_card.py",
            ROOT / "scripts/addons_core/angelo_agent/pbr_paint_ui.py",
            *(p for p in (ROOT / "scripts/addons_core/angelo_agent/studios/pbr_paint_v2").glob("*.py") if p.name != "engine.py"),
        ]
        for fp in checked:
            txt = fp.read_text(encoding="utf-8")
            nlines = len(txt.splitlines())
            self.assertLessEqual(nlines, 500, f"{fp.name} has {nlines} lines (> 500)")
            self.assertNotIn("sys.platform == \"darwin\"", txt, f"macOS-only gate in {fp.name}")
            self.assertNotIn("#ifdef __APPLE__", txt, f"macOS-only preprocessor gate in {fp.name}")


if __name__ == "__main__":
    unittest.main()
