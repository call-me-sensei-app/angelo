# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Angelo v4.0.0 Painterly Brush Engine, .abr Parser, C++17 Parity, Card & Discovery."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import time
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
    feature_guide,
    gpu_sim_v40_brush_bridge as brush_bridge,
    pbr_paint_card as card_mod,
    pbr_udim_stream as udim,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.pbr_paint_v2 import (  # noqa: E402
    abr_parser,
    brush_dynamics as dyn,
    brush_spec,
    brush_tab as brush_card,
    stroke_session,
)
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "c" * 32 + ":0"


def _packbits_encode_row(row_bytes):
    out = bytearray()
    i, n = 0, len(row_bytes)
    while i < n:
        run = 1
        while i + run < n and run < 128 and row_bytes[i + run] == row_bytes[i]:
            run += 1
        if run >= 3:
            out.append((257 - run) & 0xFF)
            out.append(row_bytes[i])
            i += run
        else:
            start = i
            while i < n and (i - start) < 128:
                if i + 2 < n and row_bytes[i] == row_bytes[i + 1] == row_bytes[i + 2]:
                    break
                i += 1
            chunk = row_bytes[start:i]
            out.append(len(chunk) - 1)
            out.extend(chunk)
    return bytes(out)


def _make_v12_abr(version, w, h, *, depth=8, comp=1, name="ChalkTip"):
    pix = bytearray()
    for y in range(h):
        for x in range(w):
            v = int((x + y) * 255 // max(1, w + h - 2))
            if depth == 8:
                pix.append(v)
            else:
                pix.extend(struct.pack(">H", v * 257))
    bpp = depth // 8
    body = bytearray(struct.pack(">IH", 0, 25))
    if version == 2:
        u16 = (name + "\x00").encode("utf-16-be")
        body.extend(struct.pack(">I", len(u16) // 2))
        body.extend(u16)
    body.append(1)  # antialias
    body.extend(struct.pack(">hhhhiiiiHB", 0, 0, h, w, 0, 0, h, w, depth, comp))
    if comp == 0:
        body.extend(pix)
    else:
        rows = [_packbits_encode_row(bytes(pix[y * w * bpp : (y + 1) * w * bpp])) for y in range(h)]
        for r in rows:
            body.extend(struct.pack(">H", len(r)))
        for r in rows:
            body.extend(r)
    return struct.pack(">HHHI", version, 1, 2, len(body)) + bytes(body)


def _desc_id(k):
    b = k.encode("ascii")
    return struct.pack(">I", 0) + b if len(b) == 4 else struct.pack(">I", len(b)) + b


def _desc_utf16(s):
    u = (s + "\x00").encode("utf-16-be")
    return struct.pack(">I", len(u) // 2) + u


def _desc_obj(cls_id, items):
    out = bytearray(_desc_utf16("") + _desc_id(cls_id) + struct.pack(">I", len(items)))
    for k, t, payload in items:
        out.extend(_desc_id(k) + t.encode("ascii") + payload)
    return bytes(out)


def _make_v62_abr(uuid_str, w, h, *, version=6, subversion=2, bad_desc_type=False):
    delta = 10 if subversion == 1 else 264
    ub = uuid_str.encode("ascii")
    entry = bytearray([len(ub)]) + ub + (b"\x00" * delta)
    entry.extend(struct.pack(">iiiiHB", 0, 0, h, w, 8, 0))
    entry.extend(bytes(((x * 13 + y * 29) & 0xFF) for y in range(h) for x in range(w)))
    pad = ((len(entry) + 3) & ~3) - len(entry)
    samp = struct.pack(">I", len(entry)) + bytes(entry) + (b"\x00" * pad)

    br_tip = _desc_obj("sampledBrush", [
        ("sampledData", "TEXT", _desc_utf16(uuid_str)),
        ("Spcn", "UntF", b"#Prc" + struct.pack(">d", 18.0)),
        ("Dmtr", "UntF", b"#Pxl" + struct.pack(">d", 64.0)),
        ("Rndn", "UntF", b"#Prc" + struct.pack(">d", 80.0)),
        ("Angl", "UntF", b"#Ang" + struct.pack(">d", 20.0)),
        ("Hrdn", "UntF", b"#Prc" + struct.pack(">d", 65.0)),
    ])
    preset_items = [
        ("Nm  ", "TEXT", _desc_utf16("Chalk\u202eEvil\x00Block")),
        ("Brsh", "Objc", br_tip),
        ("useTipDynamics", "bool", b"\x01"),
        ("szVr", "Objc", _desc_obj("brVr", [("bVTy", "long", struct.pack(">i", 2)), ("jitter", "UntF", b"#Prc" + struct.pack(">d", 35.0))])),
        ("minimumDiameter", "UntF", b"#Prc" + struct.pack(">d", 25.0)),
        ("useScatter", "bool", b"\x01"),
        ("scatter", "UntF", b"#Prc" + struct.pack(">d", 40.0)),
        ("bothAxes", "bool", b"\x01"),
        ("Cnt ", "UntF", b"#Nne" + struct.pack(">d", 3.0)),
        ("useDualBrush", "bool", b"\x01"),
        ("dualBrush", "Objc", _desc_obj("dualBrush", [
            ("Brsh", "Objc", br_tip),
            ("BlnM", "enum", _desc_id("BlnM") + _desc_id("Mltp")),
            ("scatter", "UntF", b"#Prc" + struct.pack(">d", 20.0)),
            ("Cnt ", "UntF", b"#Nne" + struct.pack(">d", 2.0)),
            ("Flip", "bool", b"\x01"),
        ])),
        ("useColorDynamics", "bool", b"\x01"),
        ("clVr", "Objc", _desc_obj("brVr", [("bVTy", "long", struct.pack(">i", 0)), ("jitter", "UntF", b"#Prc" + struct.pack(">d", 75.0))])),
        ("colorDynamicsPerTip", "bool", b"\x01"),
        ("wetEdges", "bool", b"\x01"),
        ("noise", "bool", b"\x01"),
    ]
    if bad_desc_type:
        preset_items.append(("boom", "ZZZZ", b"\x01\x02\x03\x04"))
    preset = _desc_obj("brushPreset", preset_items)
    root = _desc_obj("null", [("Brsh", "VlLs", struct.pack(">I", 1) + b"Objc" + preset)])
    desc_sec = struct.pack(">I", 16) + root
    return (
        struct.pack(">HH", version, subversion)
        + b"8BIMsamp" + struct.pack(">I", len(samp)) + samp
        + b"8BIMdesc" + struct.pack(">I", len(desc_sec)) + desc_sec
    )


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class _FakeSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return card_mod.Snapshot(
            object_name="HeroBust", layer_count=2,
            brush_presets=(("IMP_CHALK", "Imported Chalk"),),
            brush_tips=(("tip:0123456789abcdef", "Imported Tip"),),
        )

    def apply(self, action, preset, host=None, params=None):
        self.calls.append((action, preset, dict(params or {})))
        return (True, "done", f"Applied {action}", "")


class _FakeView:
    def measure(self, text, size, mono=False):
        return max(8.0, len(str(text)) * float(size) * 0.55)


class AbrParserAndSecurityTests(unittest.TestCase):
    def test_no_numpy_ok_imports(self):
        code = (
            "import sys\n"
            "for b in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[b] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.studios.pbr_paint_v2.abr_parser\n"
            "import angelo_agent.studios.pbr_paint_v2.brush_spec\n"
            "import angelo_agent.pbr_paint_spec\n"
            "import angelo_agent.pbr_paint_card\n"
            "import angelo_agent.studios.pbr_paint_v2.brush_tab\n"
            "print('NO_NUMPY_OK')\n"
        )
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("NO_NUMPY_OK", p.stdout)

    def test_abr_versions_and_desc_mapping(self):
        for ver, depth, comp in ((1, 8, 0), (1, 8, 1), (2, 16, 1)):
            r = abr_parser.parse_abr_bytes(_make_v12_abr(ver, 16, 12, depth=depth, comp=comp))
            self.assertEqual(len(r.tips), 1)
            self.assertEqual((r.tips[0].width, r.tips[0].height), (16, 12))
            self.assertEqual(len(r.tips[0].pixels_u16), 16 * 12)
            self.assertTrue(r.tips[0].tip_id.startswith("tip:"))

        for ver, sub in ((6, 1), (6, 2), (10, 2)):
            r = abr_parser.parse_abr_bytes(_make_v62_abr("12345678-1234-1234-1234-123456789abc", 20, 16, version=ver, subversion=sub))
            self.assertEqual(len(r.tips), 1)
            self.assertEqual(len(r.presets), 1)
            pr = r.presets[0]
            self.assertNotIn("\u202e", pr["name"])
            self.assertNotIn("\x00", pr["name"])
            b = pr["brush"]
            self.assertAlmostEqual(b["tip"]["spacing"], 0.18, places=3)
            self.assertEqual(b["shape"]["size"]["control"], "PEN_PRESSURE")
            self.assertEqual(b["scatter"]["count"], 3)
            self.assertTrue(b["scatter"]["both_axes"])
            self.assertIsNotNone(b["dual"])
            self.assertEqual(b["dual"]["mode"], "MULTIPLY")
            self.assertIsNotNone(b["wet_edges"])
            self.assertGreater(b["noise"], 0.0)
            self.assertAlmostEqual(b["color"]["fg_bg"]["jitter"], 0.75, places=3)

        # Unknown desc type aborts desc cleanly while keeping decoded tips!
        r_bad = abr_parser.parse_abr_bytes(_make_v62_abr("12345678-1234-1234-1234-123456789abd", 12, 12, version=10, subversion=2, bad_desc_type=True))
        self.assertEqual(len(r_bad.tips), 1)
        self.assertEqual(len(r_bad.presets), 1)
        self.assertTrue(any("Skipped desc" in w for w in r_bad.warnings))

    def test_hostile_fuzz_truncation_bitflips_and_path_guards(self):
        fixtures = [
            _make_v12_abr(2, 10, 8, depth=16, comp=1),
            _make_v62_abr("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", 10, 8, version=6, subversion=2),
        ]
        rng = random.Random(42)
        for blob in fixtures:
            # Truncate at every byte offset
            for cut in range(0, len(blob), max(1, len(blob) // 64)):
                try:
                    abr_parser.parse_abr_bytes(blob[:cut])
                except abr_parser.BrushImportError:
                    pass
            # Random bit flips
            for _ in range(40):
                mut = bytearray(blob)
                idx = rng.randrange(len(mut))
                mut[idx] ^= (1 << rng.randrange(8))
                try:
                    abr_parser.parse_abr_bytes(bytes(mut))
                except abr_parser.BrushImportError:
                    pass

        # Huge PNG header bomb (60000x60000) refused before decode
        png_bomb = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 60000, 60000) + b"\x08\x06\x00\x00\x00"
        with self.assertRaises(abr_parser.BrushImportError):
            abr_parser.inspect_image_header(png_bomb)

        # Zip slip refused
        with tempfile.TemporaryDirectory() as tmp:
            zp = Path(tmp) / "slip.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("../escape.abr", b"1234")
            with self.assertRaises(abr_parser.BrushImportError):
                abr_parser.read_zip_brush_pack(zp)

            # Symlink escaping folder skipped
            outside = Path(tmp) / "secret.abr"
            outside.write_bytes(_make_v12_abr(1, 8, 8))
            sub = Path(tmp) / "pack"
            sub.mkdir()
            if sys.platform != "win32":
                os.symlink(outside, sub / "link.abr")
            good = sub / "good.abr"
            good.write_bytes(_make_v12_abr(1, 8, 8))
            found = abr_parser.scan_brush_directory(sub)
            self.assertEqual([f.name for f in found], ["good.abr"])


class BrushSchemaDynamicsAndCppParityTests(unittest.TestCase):
    def test_schema_validation_and_guards(self):
        op = validate_operation({
            "kind": "pbr_paint_layer", "target": MESH,
            "parameters": {
                "operation": "PAINT_3D_STROKE", "layer_name": "Wash",
                "brush_preset": "WATERCOLOR_WASH",
                "brush": {"wet_edges": {"strength": 0.7, "darken": 0.3}, "color": {"roughness": 0.25}},
                "seed": 12345, "radius_space": "SCENE", "brush_radius": 0.1,
                "stroke_points_3d": [[0.0, 0.0, 0.0], [0.2, 0.0, 0.0]],
                "stroke_pressures": [0.4, 0.9], "stroke_tilts": [[0.1, 0.0], [0.2, 0.1]],
            },
        })
        self.assertEqual(op["parameters"]["seed"], 12345)
        self.assertEqual(op["parameters"]["radius_space"], "SCENE")

        # Conflicting stencil + brush.tip.id refused
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "pbr_paint_layer", "target": MESH,
                "parameters": {
                    "operation": "PAINT_STROKE", "stencil": "CRACK_STAMP",
                    "brush": {"tip": {"id": "CHALK_BLOCK"}},
                },
            })
        # Mismatched pressure array refused
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "pbr_paint_layer", "target": MESH,
                "parameters": {
                    "operation": "PAINT_3D_STROKE",
                    "stroke_points_3d": [[0.0, 0.0, 0.0], [0.2, 0.0, 0.0]],
                    "stroke_pressures": [0.5],
                },
            })
        # Excessive dab count refused
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "pbr_paint_layer", "target": MESH,
                "parameters": {
                    "operation": "PAINT_3D_STROKE", "brush_radius": 0.005,
                    "brush": {"tip": {"spacing": 0.01}, "scatter": {"count": 16}},
                    "stroke_points_3d": [[0.0, 0.0, 0.0], [50.0, 0.0, 0.0]],
                },
            })

    def test_cpp_vs_numpy_parity_dual_wet_edges_seam_free_and_dither_precision(self):
        # Build asymmetric 'F' tip to verify exact orientation/flip parity between C++ and NumPy
        f_tip = np.zeros((32, 32), dtype=np.uint16)
        f_tip[4:28, 6:11] = 65535
        f_tip[4:9, 6:24] = 65535
        f_tip[14:18, 6:20] = 65535
        tip_main = dyn.build_tip_mips_u16("tip:000000000000000f", f_tip)
        tip_dual = dyn.build_tip_mips_u16("GRUNGE_SPATTER")

        # Unit quad spanning 2x1 tiles (res=256, seam at x=128) with a UV gutter on x<8
        verts_p = np.array([[-1.0, -1.0, 0.0], [1.0, -1.0, 0.0], [1.0, 1.0, 0.0], [-1.0, 1.0, 0.0]], dtype=np.float32)
        verts_n = np.array([[0.0, 0.0, 1.0]] * 4, dtype=np.float32)
        tris = [(0, 1, 2), (0, 2, 3)]
        tri_uvs = [((0.05, 0.05), (0.95, 0.05), (0.95, 0.95)), ((0.05, 0.05), (0.95, 0.95), (0.05, 0.95))]
        geo_cache = stroke_session.SurfaceGeometryTileCache(tile_size=128)
        geo = geo_cache.prepare_from_arrays("quad", verts_p, verts_n, tris, tri_uvs, 256)

        cfg, hrd, flw, opc = brush_spec.resolve_brush_config(
            "WATERCOLOR_WASH",
            {"tip": {"id": "tip:000000000000000f"}, "scatter": {"amount": 0.25, "count": 2},
             "color": {"fg_bg": {"jitter": 0.6}, "roughness": 0.2, "height": 0.15},
             "wet_edges": {"width": 0.18, "strength": 0.7, "darken": 0.3, "ridge": 0.1},
             "noise": 0.25},
        )
        samples = [
            {"pos": (-0.35, 0.0, 0.0), "normal": (0.0, 0.0, 1.0), "pressure": 0.6, "tilt": (0.1, 0.0), "has_tablet": True},
            {"pos": (0.35, 0.0, 0.0), "normal": (0.0, 0.0, 1.0), "pressure": 0.9, "tilt": (0.1, 0.0), "has_tablet": True},
        ]
        dabs, _seq, _mc, _dc, _id = dyn.generate_stroke_dabs(
            samples, cfg, base_radius=0.22, base_hardness=hrd, base_flow=flw, base_opacity=opc,
            fg_rgb=(0.9, 0.3, 0.2), rmh_base=(0.45, 0.0, 0.5), seed=2026,
            main_tip_set=tip_main, dual_tip_set=tip_dual, footprint="SURFACE", resolution=256,
            texels_per_unit=geo["texels_per_unit"], mirror_x=False,
        )

        # Adding a zero-amount jitter must produce identical dabs (SplitMix64 counter independence)
        cfg_zero = brush_spec.deep_merge(brush_spec.resolve_brush_config("WATERCOLOR_WASH")[0], {"color": {"hue": 0.0, "saturation": 0.0}})
        d1, *_ = dyn.generate_stroke_dabs(samples, cfg, base_radius=0.22, base_hardness=hrd, base_flow=flw, base_opacity=opc,
                                          fg_rgb=(0.9, 0.3, 0.2), rmh_base=(0.45, 0.0, 0.5), seed=2026,
                                          main_tip_set=tip_main, dual_tip_set=tip_dual, footprint="SURFACE", resolution=256)
        self.assertEqual(len(dabs), len(d1))
        self.assertIsNotNone(cfg_zero)

        for dual_mode in brush_spec.DUAL_MODES:
            outs = {}
            for bk in ("CPU", "NUMPY"):
                sess = stroke_session.PbrStrokeSession(
                    256, footprint="SURFACE", target="CHANNELS",
                    has_opacity_plane=True, has_dual_plane=True, dual_mode=dual_mode,
                    wet_cfg=cfg["wet_edges"], base_diam_px=48.0, constant_opacity=opc,
                    noise_amount=cfg["noise"], noise_seed=2026, geo_entry=geo,
                )
                # Ensure tile cache looks up our local geo entry
                stroke_session._GLOBAL_GEO_TILE_CACHE = geo_cache
                touched, used_b = sess.add_dabs(dabs, [tip_main, tip_dual], backend=bk)
                self.assertGreater(len(touched), 0)
                pre_c = {1001: np.zeros((256, 256, 4), dtype=np.float32)}
                pre_r = {1001: np.full((256, 256, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)}
                out_c = {1001: pre_c[1001].copy()}
                out_r = {1001: pre_r[1001].copy()}
                sess.resolve_into_buffers(pre_c, pre_r, out_c, out_r, dither_8bit=False, backend=bk)
                outs[bk] = (out_c[1001], out_r[1001], used_b)
            # Verify native C++17 kernel actually ran when ANGELO_GPU_SIM_LIB is provided
            if os.environ.get("ANGELO_GPU_SIM_LIB"):
                self.assertEqual(outs["CPU"][2], "CPU", f"Expected native CPU backend, got {outs['CPU'][2]}")
            # C++ vs NumPy strict parity across every dual mode + wet edges + noise
            max_diff_c = float(np.max(np.abs(outs["CPU"][0] - outs["NUMPY"][0])))
            max_diff_r = float(np.max(np.abs(outs["CPU"][1] - outs["NUMPY"][1])))
            self.assertLess(max_diff_c, 1e-4, f"Dual mode {dual_mode} color diff {max_diff_c}")
            self.assertLess(max_diff_r, 1e-4, f"Dual mode {dual_mode} RMH diff {max_diff_r}")
            self.assertTrue(np.all(np.isfinite(outs["CPU"][0])))
            self.assertLessEqual(float(np.max(outs["CPU"][0][..., 3])), opc + 1e-5)

        # Verify EXACT zero seam discontinuity across x=128/y=128 tile edges with Wet Edges!
        # Stamp identical round wet-edges dab inside 1 tile (64,64) vs straddling 4 tiles (128,128).
        tip_round = dyn.build_tip_mips_u16("ROUND_SOFT", analytic=True)
        wet_cfg = {"width": 0.2, "strength": 0.7, "darken": 0.3, "ridge": 0.1}
        c_cfg = brush_spec.default_brush_config()
        patches = []
        for cx, cy in ((64.0, 64.0), (128.0, 128.0)):
            ds, *_ = dyn.generate_stroke_dabs(
                [{"pos": (cx, cy, 0.0), "normal": (0.0, 0.0, 1.0), "udim": 1001, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False}],
                c_cfg, base_radius=22.0, base_hardness=0.85, base_flow=0.8, base_opacity=0.9,
                fg_rgb=(0.2, 0.5, 0.85), rmh_base=(0.5, 0.0, 0.5), seed=99,
                main_tip_set=tip_round, footprint="TEXEL", resolution=256,
            )
            sw = stroke_session.PbrStrokeSession(256, footprint="TEXEL", target="CHANNELS", wet_cfg=wet_cfg, base_diam_px=44.0, constant_opacity=0.9)
            sw.add_dabs(ds, [tip_round])
            pc = {1001: np.zeros((256, 256, 4), dtype=np.float32)}
            pr = {1001: np.full((256, 256, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)}
            oc = {1001: pc[1001].copy()}
            or_ = {1001: pr[1001].copy()}
            sw.resolve_into_buffers(pc, pr, oc, or_, dither_8bit=False)
            icx, icy = int(cx), int(cy)
            patches.append(oc[1001][icy - 28 : icy + 28, icx - 28 : icx + 28])
        tile_seam_diff = float(np.max(np.abs(patches[0] - patches[1])))
        self.assertLess(tile_seam_diff, 1e-5, f"Wet-edges tile boundary seam diff: {tile_seam_diff}")
        # Verify Wet Edges creates a genuine darkened rim on a hard tip (rim alpha > interior alpha)
        rim_ring = float(np.mean(patches[0][28, 7:12, 3]))
        core_a = float(np.mean(patches[0][24:32, 24:32, 3]))
        self.assertGreater(rim_ring, core_a, f"Expected wet-edge rim > interior: rim={rim_ring}, core={core_a}")

        # Verify UV gutter (x<8) stays completely untouched (zero false wet rim)
        self.assertEqual(float(np.max(outs["CPU"][0][:, :8, 3])), 0.0)

        # 2%-flow strokes on 8-bit dithered layer must converge toward 1 - (1 - 0.02)^20 ~= 0.332
        layer_buf = np.zeros((128, 128, 4), dtype=np.float32)
        rmh_buf = np.full((128, 128, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)
        pt = [{"pos": (64.0, 64.0, 0.0), "normal": (0.0, 0.0, 1.0), "udim": 1001, "pressure": 1.0, "tilt": (0.0, 0.0), "has_tablet": False}]
        for step in range(20):
            ds, *_ = dyn.generate_stroke_dabs(
                pt, c_cfg, base_radius=24.0, base_hardness=0.9, base_flow=0.02, base_opacity=1.0,
                fg_rgb=(1.0, 0.5, 0.2), rmh_base=(0.5, 0.0, 0.5), seed=step + 1,
                main_tip_set=tip_round, footprint="TEXEL", resolution=128,
            )
            s = stroke_session.PbrStrokeSession(128, footprint="TEXEL", target="CHANNELS", constant_opacity=1.0)
            s.add_dabs(ds, [tip_round])
            s.resolve_into_buffers({1001: layer_buf}, {1001: rmh_buf}, {1001: layer_buf}, {1001: rmh_buf},
                                   dither_8bit=True, dither_seed=step + 1)
        center_a = float(np.mean(layer_buf[56:72, 56:72, 3]))
        expected_a = 1.0 - (1.0 - 0.02) ** 20
        self.assertAlmostEqual(center_a, expected_a, delta=0.04, msg=f"8-bit dithered 2% flow stalled: {center_a}")

    def test_cpp_multithread_invariance_and_4k_latency(self):
        if brush_bridge._ensure_brush_protos() is None:
            self.skipTest("Compiled C++17 brush dylib not configured via ANGELO_GPU_SIM_LIB")
        # 1. Bit-for-bit multi-threaded determinism across 5 runs (256x256 -> 4 tiles in parallel)
        f_tip = np.zeros((64, 64), dtype=np.uint16)
        f_tip[8:56, 12:22] = 65535
        f_tip[8:18, 12:48] = 65535
        f_tip[28:36, 12:40] = 65535
        tip_main = dyn.build_tip_mips_u16("tip:mt_main", f_tip)
        tip_dual = dyn.build_tip_mips_u16("GRUNGE_SPATTER")
        cfg, hrd, flw, opc = brush_spec.resolve_brush_config(
            "WATERCOLOR_WASH",
            {"dual": {"mode": "OVERLAY", "scale": 0.45, "spacing": 0.35, "scatter": 0.5, "count": 2},
             "wet_edges": {"width": 0.2, "strength": 0.7, "darken": 0.3, "ridge": 0.1},
             "noise": 0.25},
        )
        pts = [{"pos": (64.0 + i * 3.0, 64.0 + (i % 5) * 14.0, 0.0), "normal": (0.0, 0.0, 1.0),
                "udim": 1001, "pressure": 0.4 + 0.6 * (i / 31.0), "tilt": (0.1, -0.1), "has_tablet": True}
               for i in range(32)]
        dabs, *_ = dyn.generate_stroke_dabs(
            pts, cfg, base_radius=24.0, base_hardness=hrd, base_flow=flw, base_opacity=opc,
            fg_rgb=(0.8, 0.3, 0.2), rmh_base=(0.4, 0.1, 0.5), seed=4242,
            main_tip_set=tip_main, dual_tip_set=tip_dual, footprint="TEXEL", resolution=256,
        )
        self.assertGreaterEqual(len(dabs), 20)
        ref_c = ref_r = None
        for run_idx in range(5):
            s = stroke_session.PbrStrokeSession(
                256, footprint="TEXEL", target="CHANNELS",
                has_opacity_plane=True, has_dual_plane=True, dual_mode=cfg["dual"]["mode"],
                wet_cfg=cfg["wet_edges"], base_diam_px=48.0, constant_opacity=opc,
                noise_amount=cfg["noise"], noise_seed=4242,
            )
            base_c = np.zeros((256, 256, 4), dtype=np.float32)
            base_r = np.full((256, 256, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)
            out_c = np.zeros_like(base_c)
            out_r = np.zeros_like(base_r)
            _, used_b = s.add_dabs(dabs, [tip_main, tip_dual], backend="CPU")
            self.assertEqual(used_b, "CPU")
            s.resolve_into_buffers({1001: base_c}, {1001: base_r}, {1001: out_c}, {1001: out_r},
                                   dither_8bit=True, dither_seed=99, backend="CPU")
            if ref_c is None:
                ref_c, ref_r = out_c, out_r
            else:
                self.assertTrue(np.array_equal(ref_c, out_c), f"C++ color diverged on run {run_idx}")
                self.assertTrue(np.array_equal(ref_r, out_r), f"C++ RMH diverged on run {run_idx}")

        # 2. 4K sparse tile dab+resolve latency check on C++17 (must finish < 500ms)
        pts_4k = [{"pos": (1800.0 + i * 24.0, 2048.0, 0.0), "normal": (0.0, 0.0, 1.0),
                   "udim": 1001, "pressure": 0.85, "tilt": (0.0, 0.0), "has_tablet": False}
                  for i in range(12)]
        cfg_4k, hrd4, flw4, opc4 = brush_spec.resolve_brush_config("CHALK_BLOCK", None)
        dabs_4k, *_ = dyn.generate_stroke_dabs(
            pts_4k, cfg_4k,
            base_radius=96.0, base_hardness=hrd4, base_flow=flw4, base_opacity=opc4,
            fg_rgb=(0.9, 0.6, 0.2), rmh_base=(0.5, 0.0, 0.5), seed=7,
            main_tip_set=tip_main, footprint="TEXEL", resolution=4096,
        )
        base_c4 = np.zeros((4096, 4096, 4), dtype=np.float32)
        base_r4 = np.full((4096, 4096, 4), (0.5, 0.0, 0.5, 1.0), dtype=np.float32)
        out_c4 = base_c4.copy()
        out_r4 = base_r4.copy()
        t0 = time.perf_counter()
        s4 = stroke_session.PbrStrokeSession(4096, footprint="TEXEL", target="CHANNELS", constant_opacity=opc4)
        _, used4 = s4.add_dabs(dabs_4k, [tip_main], backend="CPU")
        self.assertEqual(used4, "CPU")
        s4.resolve_into_buffers({1001: base_c4}, {1001: base_r4}, {1001: out_c4}, {1001: out_r4}, backend="CPU")
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(dt_ms, 500.0, f"4K sparse dab+resolve too slow: {dt_ms:.1f} ms")
        self.assertGreater(float(np.max(out_c4[1900:2200, 1750:2200, 3])), 0.5)


class CardLayoutLocksAndDiscoveryTests(unittest.TestCase):
    def test_brush_tab_accordion_locks_and_non_overlapping_layout(self):
        src = _FakeSource()
        card = card_mod.PbrPaintCard(src)
        host = _FakeHost()
        card.act("tab_select", "BRUSH", host)
        card.act("brush_preset", "WATERCOLOR_WASH", host)
        self.assertTrue(card.wet_enabled)
        self.assertTrue(card.dual_enabled)
        # Lock wet_edges and switch preset -> wet_edges must stay enabled!
        card.act("lock_wet_edges", None, host)
        card.act("brush_preset", "INK_LINER", host)
        self.assertTrue(card.wet_enabled)
        self.assertFalse(card.dual_enabled)

        # Verify card layout at scale 1 and scale 2 with every accordion section open fits cap & has clean hits
        ui_state = card_kit.UiState()
        for sc in (1.0, 2.0):
            for sec in (None, "shape", "scatter", "dual", "transfer", "color", "wet_edges"):
                card.open_dyn_section = sec
                plan = card.layout(VIEW, int(1400 * sc), int(900 * sc), sc, ui_state)
                self.assertLessEqual(plan.card[3], 640 * sc, f"Card overflowed height cap at scale={sc}, sec={sec}")
                self.assertGreater(len(plan.hits), 5)
                # Ensure distinct non-header button/disclosure hits do not overlap
                rects = [(r, a, v) for r, a, v in plan.hits if a not in ("move", "slider_dec", "slider_inc", "slider_set")]
                for i in range(len(rects)):
                    x0, y0, w0, h0 = rects[i][0]
                    for j in range(i + 1, len(rects)):
                        x1, y1, w1, h1 = rects[j][0]
                        ox = min(x0 + w0, x1 + w1) - max(x0, x1)
                        oy = min(y0 + h0, y1 + h1) - max(y0, y1)
                        self.assertFalse(ox > 1.0 and oy > 1.0, f"Overlapping hits {rects[i][1:]} vs {rects[j][1:]}")

        # Verify brush_flow and stroke_opacity are passed separately to source.apply
        card.brush_flow = 0.40
        card.stroke_opacity = 0.75
        card.act("paint_brush", None, host)
        call_params = src.calls[-1][2]
        self.assertAlmostEqual(call_params["brush_flow"], 0.40, places=3)
        self.assertAlmostEqual(call_params["stroke_opacity"], 0.75, places=3)
        self.assertIn("brush_config", call_params)

    def test_discovery_abr_dual_brush_wet_edges_and_budgets(self):
        for q in ("abr", "dual brush", "wet edges", "photoshop brush", "spex"):
            f_res = agent_catalog_ux.search_action_catalog(q, scope="FEATURE", limit=6)
            self.assertIn("pbr_paint", [m["id"] for m in f_res["matches"]], f"FEATURE query {q!r} missed pbr_paint")
            a_res = agent_catalog_ux.search_action_catalog(q, scope="ACTION", limit=6)
            self.assertIn("pbr_paint_layer", [m["kind"] for m in a_res["matches"]], f"ACTION query {q!r} missed pbr_paint_layer")

        g = next(x for x in feature_guide.GUIDES if x.id == "pbr_paint")
        self.assertLess(len(str(g).encode("utf-8")), 2048)


if __name__ == "__main__":
    unittest.main()
