# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Compact .blend & .angelo Scene / Bundle Codec (blend_compact_ops)."""

import suite_isolation  # noqa: F401

from contextlib import redirect_stdout
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
SCRIPTS_ANGELO = ROOT / "scripts/angelo"
for _p in (str(ADDON_PARENT), str(SCRIPTS_ANGELO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card as asc,
    action_v400_registry as v400,
    agent_catalog_ux,
    agent_discovery_guides as guides,
    cli_client,
    feature_guide,
    system_readiness,
    takes_card,
)
from angelo_agent.studios.blend_compact import analyzer, angelo_codec, cli as bc_cli, compactor  # noqa: E402
from angelo_agent.ui_shell.registry import DENIED_SHELF_OPERATORS, default_registry  # noqa: E402

try:
    import numpy as _np
    import zstandard as _zstd
    _HAS_CODEC_DEPS = True
except ImportError:
    _np = None
    _zstd = None
    _HAS_CODEC_DEPS = False


def _build_synthetic_sdna(endian="<"):
    """Build a minimal valid Blender SDNA block with ID (0), MDeformVert (1), MDeformWeight (2)."""
    names = [b"next", b"prev", b"name[66]", b"*dw", b"totweight", b"flag", b"def_nr", b"weight"]
    types = [b"void", b"char", b"int", b"float", b"ID", b"MDeformVert", b"MDeformWeight"]
    tlens = [0, 1, 4, 4, 82, 16, 8]

    def _pad4(buf: bytearray) -> None:
        while len(buf) % 4:
            buf.append(0)

    out = bytearray(b"SDNA")
    out += b"NAME" + struct.pack(endian + "i", len(names))
    for nm in names:
        out += nm + b"\x00"
    _pad4(out)
    out += b"TYPE" + struct.pack(endian + "i", len(types))
    for tp in types:
        out += tp + b"\x00"
    _pad4(out)
    out += b"TLEN" + struct.pack(f"{endian}{len(tlens)}h", *tlens)
    _pad4(out)
    # 3 structs: ID (type 4, 3 fields), MDeformVert (type 5, 3 fields), MDeformWeight (type 6, 2 fields)
    out += b"STRC" + struct.pack(endian + "i", 3)
    out += struct.pack(endian + "hh", 4, 3) + struct.pack(endian + "hhhhhh", 0, 0, 0, 1, 1, 2)
    out += struct.pack(endian + "hh", 5, 3) + struct.pack(endian + "hhhhhh", 6, 3, 2, 4, 2, 5)
    out += struct.pack(endian + "hh", 6, 2) + struct.pack(endian + "hhhh", 2, 6, 3, 7)
    return bytes(out)


def _pack_bhead(kind, code, sdna_nr, old_ptr, data, count=1, endian="<"):
    if kind == "LargeBHead8":
        return struct.pack(endian + "4siQqq", code, sdna_nr, old_ptr, len(data), count) + data
    if kind == "SmallBHead8":
        return struct.pack(endian + "4siQii", code, len(data), old_ptr, sdna_nr, count) + data
    return struct.pack(endian + "4siIii", code, len(data), old_ptr, sdna_nr, count) + data


def _make_id_payload(prefix2: bytes, name: str, ptr_size: int) -> bytes:
    # Matches our synthetic ID struct: void next (ptr_size? actually non-pointer void=0 in synthetic, let's pad nicely)
    # In synthetic SDNA: next(void,0) + prev(void,0) -> name[66] starts at offset 0!
    raw = (prefix2 + name.encode("utf-8"))[:65]
    return raw + b"\x00" * (66 - len(raw)) + b"\x00" * (16 if ptr_size == 8 else 8)


def _build_synthetic_blend(*, version_kind="LargeBHead8", n_verts=2048, seed=7, mesh_name="HeroMesh"):
    """Build a valid synthetic Blender 4.x or 5.x .blend stream with ME, KE shape keys, MDeformVert/Weight, IM & DNA1."""
    if version_kind == "LargeBHead8":
        buf = bytearray(b"BLENDER17-01v0503")
        ptr_size = 8
    elif version_kind == "SmallBHead8":
        buf = bytearray(b"BLENDER-v405")
        ptr_size = 8
    else:
        buf = bytearray(b"BLENDER_v305")
        ptr_size = 4

    ptr = 0x100000
    buf += _pack_bhead(version_kind, b"ME\x00\x00", 0, ptr, _make_id_payload(b"ME", mesh_name, ptr_size), 1)
    ptr += 64

    pos_vals = []
    for i in range(n_verts):
        t = (i + seed) * 0.01
        pos_vals.extend((t, t * 0.5, -t * 0.25))
    pos_bytes = struct.pack(f"<{len(pos_vals)}f", *pos_vals)
    buf += _pack_bhead(version_kind, b"DATA", 0, ptr, pos_bytes, n_verts)
    ptr += 64

    idx_bytes = struct.pack(f"<{n_verts * 4}i", *[(i + k) % n_verts for i in range(n_verts) for k in range(4)])
    buf += _pack_bhead(version_kind, b"DATA", 0, ptr, idx_bytes, n_verts * 4)
    ptr += 64

    if version_kind in ("LargeBHead8", "SmallBHead8"):
        dw_base = 0x700000000
        mdv = bytearray()
        for i in range(min(n_verts, 256)):
            mdv += struct.pack("<Qii", dw_base + i * 16, 1, 0)
        buf += _pack_bhead(version_kind, b"DATA", 1, ptr, bytes(mdv), min(n_verts, 256))
        ptr += 64
        for i in range(min(n_verts, 256)):
            w_bytes = struct.pack("<if", i % 4, (i % 64) / 64.0)
            buf += _pack_bhead(version_kind, b"DATA", 2, dw_base + i * 16, w_bytes, 1)

    buf += _pack_bhead(version_kind, b"KE\x00\x00", 0, ptr, _make_id_payload(b"KE", "HeroKey", ptr_size), 1)
    ptr += 64
    buf += _pack_bhead(version_kind, b"DATA", 0, ptr, pos_bytes, n_verts)
    ptr += 64
    smile_vals = list(pos_vals)
    for i in range(0, n_verts // 10):
        smile_vals[i * 3 + 2] += 0.15
    smile_bytes = struct.pack(f"<{len(smile_vals)}f", *smile_vals)
    buf += _pack_bhead(version_kind, b"DATA", 0, ptr, smile_bytes, n_verts)
    ptr += 64

    buf += _pack_bhead(version_kind, b"IM\x00\x00", 0, ptr, _make_id_payload(b"IM", "HeroAlbedo.png", ptr_size), 1)
    ptr += 64
    buf += _pack_bhead(version_kind, b"DATA", 0, ptr, b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 16, 1)
    ptr += 64

    buf += _pack_bhead(version_kind, b"DNA1", 0, ptr, _build_synthetic_sdna(), 1)
    buf += _pack_bhead(version_kind, b"ENDB", 0, 0, b"", 0)
    return bytes(buf)


class BlendAnalyzerTests(unittest.TestCase):
    def test_parses_blender_4x_and_5x_headers_sdna_top_assets_and_min_version(self):
        for kind, exp_ver in (("LargeBHead8", "5.0"), ("SmallBHead8", "4.5"), ("BHead4", "3.5")):
            raw = _build_synthetic_blend(version_kind=kind, n_verts=512, mesh_name="DragonMesh")
            rep = analyzer.analyze_blend_bytes(raw)
            self.assertEqual(rep["bhead_kind"], kind)
            self.assertEqual(rep["raw_bytes"], len(raw))
            self.assertEqual(rep["min_blender_version"], exp_ver)
            self.assertIn("ME", rep["by_owner_bytes"])
            self.assertIn("KE", rep["by_owner_bytes"])
            self.assertIn("IM", rep["by_owner_bytes"])
            asset_names = [a["name"] for a in rep["top_assets"]]
            self.assertIn("DragonMesh", asset_names)

    def test_rejects_missing_endb_missing_dna1_and_truncated_gzip(self):
        raw = _build_synthetic_blend(version_kind="LargeBHead8", n_verts=128)
        # Missing ENDB terminator (strip last 32 bytes)
        with self.assertRaisesRegex(ValueError, "ENDB"):
            analyzer.parse_blend_blocks(raw[:-32], strict=True)
        # Trailing junk after ENDB
        with self.assertRaisesRegex(ValueError, "Trailing|Truncated"):
            analyzer.parse_blend_blocks(raw + b"JUNK", strict=True)
        # Truncated gzip bomb / stream
        gz = gzip.compress(raw)
        with self.assertRaises(ValueError):
            analyzer.decompress_gzip_bytes(gz[: len(gz) // 2])
        # Gzip bomb exceeds max_bytes cap
        bomb_gz = gzip.compress(b"\x00" * (2 * 1024 * 1024))
        with self.assertRaisesRegex(ValueError, "safety limit"):
            analyzer.decompress_gzip_bytes(bomb_gz, max_bytes=256 * 1024)


@unittest.skipUnless(_HAS_CODEC_DEPS, "Requires bundled numpy & zstandard (run with Angelo/Blender Python)")
class AngeloCodecAndBundleTests(unittest.TestCase):
    def test_seekable_and_max_zstd_roundtrip_window_clamp_and_truncation_detection(self):
        raw = _build_synthetic_blend(version_kind="LargeBHead8", n_verts=2048)
        seek_bytes = angelo_codec.write_seekable_zstd_bytes(raw, frame_size=4 * 1024 * 1024, level=3)
        self.assertEqual(struct.unpack_from("<I", seek_bytes, len(seek_bytes) - 4)[0], 0x8F92EAB1)
        self.assertEqual(analyzer.decompress_zstd_bytes(seek_bytes), raw)

        # Clamps excessive window_log > 27 cleanly to stock Blender limit
        max_bytes = angelo_codec.write_max_zstd_bytes(raw, level=9, window_log=30)
        self.assertEqual(analyzer.decompress_zstd_bytes(max_bytes), raw)

        # P1-1 regression: 50%-truncated Zstd frame MUST raise ValueError (zstandard.stream_reader ignores it!)
        with self.assertRaisesRegex(ValueError, "Truncated|incomplete|Corrupt"):
            analyzer.decompress_zstd_bytes(max_bytes[: len(max_bytes) // 2])
        # Truncated seekable skippable frame MUST raise ValueError
        with self.assertRaisesRegex(ValueError, "Truncated|skippable"):
            analyzer.decompress_zstd_bytes(seek_bytes[:-3])

    def test_decompression_bomb_rejected_immediately(self):
        # Known content-size bomb: 16 MiB zeros compresses to ~1 KB; cap at 1 MiB -> rejected with 0 alloc
        cctx = _zstd.ZstdCompressor(level=3)
        known_bomb = cctx.compress(b"\x00" * (16 * 1024 * 1024))
        with self.assertRaisesRegex(ValueError, "safety limit"):
            analyzer.decompress_zstd_bytes(known_bomb, max_bytes=1024 * 1024)

        # Unknown content-size streaming bomb -> rejected mid-stream via tiny input steps
        buf = io.BytesIO()
        with cctx.stream_writer(buf, closefd=False) as writer:
            writer.write(b"\x00" * (16 * 1024 * 1024))
        stream_bomb = buf.getvalue()
        with self.assertRaisesRegex(ValueError, "safety limit"):
            analyzer.decompress_zstd_bytes(stream_bomb, max_bytes=1024 * 1024)

    def test_large_buffer_multi_window_filter_probing_beats_raw(self):
        # P2-1 regression: >1 MiB smooth float32 vertex buffer (150,000 verts = 1.8 MB) must NOT fall back to RAW!
        n_v = 150_000
        t = _np.linspace(-5.0, 5.0, n_v, dtype=_np.float32)
        xyz = _np.stack([t, _np.sin(t), _np.cos(t)], axis=-1).astype("<f4").tobytes()
        self.assertGreater(len(xyz), 1024 * 1024)
        probe_cctx = _zstd.ZstdCompressor(level=1)
        fid, transformed = angelo_codec._choose_numeric_filter(xyz, probe_cctx)
        self.assertNotEqual(fid, angelo_codec.FILT_RAW)
        cctx = _zstd.ZstdCompressor(level=6)
        self.assertLess(len(cctx.compress(transformed)), len(cctx.compress(xyz)) * 0.85)

    def test_single_angelo_bit_exact_roundtrip_and_tamper_detection(self):
        for kind in ("LargeBHead8", "SmallBHead8", "BHead4"):
            raw = _build_synthetic_blend(version_kind=kind, n_verts=2048)
            ang_bytes, enc_meta = angelo_codec.encode_angelo_bytes(raw, zstd_level=9)
            self.assertLess(len(ang_bytes), len(raw))
            restored, dec_meta = angelo_codec.decode_angelo_bytes(ang_bytes, verify_sha256=True)
            self.assertEqual(restored, raw)
            self.assertEqual(dec_meta["sha256"], enc_meta["sha256"])
            self.assertTrue(dec_meta["sha256_verified"])

        # Corrupt the embedded SHA-256 -> must fail closed
        raw = _build_synthetic_blend(version_kind="LargeBHead8", n_verts=512)
        ang_bytes, _ = angelo_codec.encode_angelo_bytes(raw, zstd_level=3)
        inner = bytearray(analyzer.decompress_zstd_bytes(ang_bytes))
        inner[32] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "SHA-256 checksum mismatch"):
            angelo_codec.decode_angelo_bytes(bytes(inner), verify_sha256=True)
        # Corrupt raw_blend_len -> must fail closed
        inner_len = bytearray(analyzer.decompress_zstd_bytes(ang_bytes))
        inner_len[24] ^= 0xFF
        with self.assertRaisesRegex(ValueError, "Length mismatch|SHA-256|exceeds"):
            angelo_codec.decode_angelo_bytes(bytes(inner_len), verify_sha256=True)

    def test_overwrite_protection_and_posix_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = _build_synthetic_blend(n_verts=512)
            src = root / "scene.blend"
            dst = root / "scene.angelo"
            src.write_bytes(raw)

            angelo_codec.encode_angelo_file(src, dst, zstd_level=3)
            # Default overwrite=False refuses clobbering existing file
            with self.assertRaises(FileExistsError):
                angelo_codec.encode_angelo_file(src, dst, zstd_level=3)
            # Explicit overwrite=True succeeds
            angelo_codec.encode_angelo_file(src, dst, zstd_level=3, overwrite=True)
            # P1-2: POSIX mode should not be stuck at 0o600
            if os.name != "nt":
                mode = stat.S_IMODE(dst.stat().st_mode)
                self.assertTrue(bool(mode & 0o400))
                self.assertNotEqual(mode, 0o600)

    def test_multi_file_bundle_live_concurrent_dir_edits_and_smart_scanning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "concurrent_proj"
            (proj / "assets").mkdir(parents=True)
            (proj / "parts").mkdir(parents=True)
            raw_main = _build_synthetic_blend(n_verts=1024, seed=1)
            raw_lib = _build_synthetic_blend(n_verts=1024, seed=2)
            raw_part = _build_synthetic_blend(n_verts=1024, seed=3)
            raw_apt = _build_synthetic_blend(n_verts=512, seed=4)
            raw_cal = _build_synthetic_blend(n_verts=512, seed=5)
            # Top-level scenes + nested library + concurrent part + tricky names (apartment / calibration)
            (proj / "shot_01.blend").write_bytes(raw_main)
            (proj / "assets" / "hero.blend").write_bytes(raw_lib)
            (proj / "parts" / "worker_a.blend").write_bytes(raw_part)
            (proj / "apartment.blend").write_bytes(raw_apt)
            (proj / "calibration.blend").write_bytes(raw_cal)
            # Transient scratch + companion texture + old ANGBDL01 bundle inside folder must all behave cleanly!
            (proj / "shot_01.blend@").write_bytes(b"scratch")
            (proj / "albedo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            old_b, _ = angelo_codec.encode_angelo_bundle_entries([{"rel_path": "old.blend", "raw_blend": raw_apt}], zstd_level=3)
            (proj / "stale_backup.angelo").write_bytes(old_b)

            bundle_path = root / "project.angelo"
            enc = angelo_codec.encode_angelo_bundle_from_dir(proj, bundle_path, bundle_mode="BUNDLE", zstd_level=6)
            self.assertEqual(enc["format"], "angelo_bundle")
            self.assertEqual(enc["member_count"], 5)
            # P1-7: top-level shot_01.blend beats alphabetically earlier assets/hero.blend!
            self.assertEqual(enc["main_member"], "shot_01.blend")
            # P3-4: apartment.blend and calibration.blend are NOT mistagged as concurrent_part/library
            roles = {m["rel_path"]: m["role"] for m in enc["members"]}
            self.assertEqual(roles["apartment.blend"], "scene")
            self.assertEqual(roles["calibration.blend"], "scene")
            self.assertEqual(roles["parts/worker_a.blend"], "concurrent_part")
            self.assertEqual(roles["assets/hero.blend"], "library")
            # P1-8 & P1-5: skipped nested bundle and reported excluded companion texture
            self.assertIn("stale_backup.angelo", enc.get("skipped_nested_bundles", []))
            self.assertEqual(enc.get("excluded_companion_count"), 1)

            # Unpack to concurrent .angelo workspace dir
            ws_dir = root / "workspace.angelo"
            angelo_codec.decode_angelo_bundle(bundle_path, ws_dir, unpack_mode="ANGELO_DIR")
            # Refuses overwriting non-empty directory when overwrite=False
            with self.assertRaises(FileExistsError):
                angelo_codec.decode_angelo_bundle(bundle_path, ws_dir, unpack_mode="ANGELO_DIR", overwrite=False)

            # P0-15 regression: edit one nested .angelo AND add a brand-new .angelo scene in the workspace!
            edited_raw = _build_synthetic_blend(n_verts=1024, seed=77)
            edited_ang, _ = angelo_codec.encode_angelo_bytes(edited_raw, zstd_level=3)
            (ws_dir / "parts" / "worker_a.angelo").write_bytes(edited_ang)
            new_raw = _build_synthetic_blend(n_verts=512, seed=88)
            new_ang, _ = angelo_codec.encode_angelo_bytes(new_raw, zstd_level=3)
            (ws_dir / "parts" / "worker_b.angelo").write_bytes(new_ang)

            # verify_angelo_directory succeeds on live edits while reporting drift clearly
            v_live = angelo_codec.verify_angelo_file(ws_dir)
            self.assertTrue(v_live["valid"])
            self.assertFalse(v_live["manifest_in_sync"])
            self.assertIn("parts/worker_a.angelo", v_live["modified_since_pack"])
            self.assertIn("parts/worker_b.angelo", v_live["added_since_pack"])
            with self.assertRaises(ValueError):
                angelo_codec.verify_angelo_file(ws_dir, strict_manifest=True)

            # Repack live workspace dir picks up edited AND added members (6 total!)
            repacked = root / "repacked.angelo"
            re_meta = angelo_codec.encode_angelo_bundle_from_dir(ws_dir, repacked, bundle_mode="BUNDLE", zstd_level=3)
            self.assertEqual(re_meta["member_count"], 6)
            self.assertIn("parts/worker_b.blend", re_meta["workspace_sync"]["added"])
            self.assertIn("parts/worker_a.blend", re_meta["workspace_sync"]["modified"])
            out_blends = root / "restored_blends"
            angelo_codec.decode_angelo_bundle(repacked, out_blends, unpack_mode="BLEND", restore_zstd="NONE")
            self.assertEqual((out_blends / "parts" / "worker_a.blend").read_bytes(), edited_raw)
            self.assertEqual((out_blends / "parts" / "worker_b.blend").read_bytes(), new_raw)

            # P1-8 pair resolution: foo.blend + foo.angelo in same folder picks newer mtime cleanly
            pair_dir = root / "pair_proj"
            pair_dir.mkdir()
            (pair_dir / "hero.blend").write_bytes(raw_main)
            time.sleep(0.02)
            (pair_dir / "hero.angelo").write_bytes(edited_ang)
            pair_out = root / "pair.angelo"
            p_res = angelo_codec.encode_angelo_bundle_from_dir(pair_dir, pair_out, bundle_mode="BUNDLE", zstd_level=3)
            self.assertEqual(p_res["member_count"], 1)
            self.assertEqual(p_res["pair_resolutions"][0]["chosen"], "hero.angelo")

    def test_bundle_rejects_traversal_win32_reserved_and_case_unicode_collisions(self):
        raw = _build_synthetic_blend(n_verts=128)
        for bad in (
            "../escape.blend",
            "/abs/path.blend",
            "assets/CON.blend",
            "assets/COM0.blend",
            "assets/LPT0.blend",
            "assets/CONIN$.blend",
            "assets/COM\u00b9.blend",
            "assets/bad..blend",  # wait: 'bad..blend' has no trailing dot, check 'bad./a.blend' & 'bad .blend'
            "bad./a.blend",
            "bad /a.blend",
            "bad\x01name.blend",
            "bad:name.blend",
        ):
            if bad == "assets/bad..blend":
                continue
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                angelo_codec.encode_angelo_bundle_entries([{"rel_path": bad, "raw_blend": raw}], zstd_level=3)

        # P0-14: Case collision & Unicode NFC/NFD collision & file/dir prefix collision
        for pair in (
            ("Hero.blend", "hero.blend"),
            ("caf\u00e9.blend", "cafe\u0301.blend"),
            ("scene.blend", "scene.blend/sub.blend"),
        ):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                angelo_codec.encode_angelo_bundle_entries(
                    [{"rel_path": pair[0], "raw_blend": raw}, {"rel_path": pair[1], "raw_blend": raw}],
                    zstd_level=3,
                )

    def test_angelo_convert_cli_single_bundle_lite_subcommands_and_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = _build_synthetic_blend(n_verts=1024)
            src_blend = root / "hero.blend"
            src_blend.write_bytes(raw)
            out_ang = root / "hero.angelo"
            restored = root / "hero_out.blend"
            recomp_blend = root / "hero_zstd.blend"

            def _run(fn, argv):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = fn(argv)
                return rc, json.loads(buf.getvalue())

            # P1-18 & P2-22: leading options (`angelo convert --level 6 ...`), `--format=json`, `angelo lite convert verify`!
            rc, enc = _run(cli_client.main, ["convert", "--level", "6", str(src_blend), str(out_ang)])
            self.assertEqual(rc, 0)
            self.assertTrue(enc["ok"] and enc["sha256_verified"] and out_ang.is_file())

            # Overwrite refused without --force, succeeds with --force
            rc_dup, dup_err = _run(bc_cli.run_cli, [str(src_blend), str(out_ang)])
            self.assertEqual(rc_dup, 1)
            self.assertEqual(dup_err["code"], "exists")
            rc_frc, _ = _run(bc_cli.run_cli, [str(src_blend), str(out_ang), "--force", "--level", "3"])
            self.assertEqual(rc_frc, 0)

            rc, ins = _run(bc_cli.run_cli, ["--format=json", "inspect", str(src_blend)])
            self.assertEqual(rc, 0)
            self.assertEqual(ins["raw_bytes"], len(raw))

            rc, ver = _run(cli_client.main, ["lite", "convert", "verify", str(out_ang)])
            self.assertEqual(rc, 0)
            self.assertTrue(ver["valid"])

            # P2-23: existing directory output resolves to <dir>/<stem>.angelo
            out_dir_single = root / "drop_dir"
            out_dir_single.mkdir()
            rc, enc_dir = _run(bc_cli.run_cli, [str(src_blend), str(out_dir_single), "--level", "3"])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir_single / "hero.angelo").is_file())

            rc, dec = _run(bc_cli.run_cli, ["convert", str(out_ang), str(restored), "--restore-zstd", "none"])
            self.assertEqual(rc, 0)
            self.assertEqual(restored.read_bytes(), raw)
            rc, zbl = _run(bc_cli.run_cli, ["convert", str(src_blend), str(recomp_blend), "--blend-zstd", "seekable", "--level", "3"])
            self.assertEqual(rc, 0)
            self.assertTrue(zbl["stock_blender_compatible"])
            self.assertEqual(analyzer.decompress_zstd_bytes(recomp_blend.read_bytes()), raw)

            # Multi-file folder -> bundle -> unpacks into non-clashing folder by default!
            proj = root / "multi"
            proj.mkdir()
            (proj / "a.blend").write_bytes(raw)
            (proj / "b.blend").write_bytes(_build_synthetic_blend(n_verts=512, seed=99))
            bundle = root / "multi.angelo"
            rc, b_enc = _run(cli_client.main, ["lite", "convert", str(proj), str(bundle), "--level", "6", "--main", "b.blend"])
            self.assertEqual(rc, 0)
            self.assertEqual(b_enc["main_member"], "b.blend")
            # Default unpack of multi.angelo does NOT overwrite live multi/ folder (writes multi_blends/)
            rc, b_dec = _run(cli_client.main, ["convert", str(bundle), "--restore-zstd", "none"])
            self.assertEqual(rc, 0)
            self.assertEqual(Path(b_dec["output_path"]).name, "multi_blends")
            self.assertTrue((root / "multi_blends" / "a.blend").is_file())

    def test_bitround_adaptive_origin_safety_and_rdp_math(self):
        arr = _np.array([0.0, -0.0, 1.2345678, -0.9876543, float("inf"), float("nan")], dtype=_np.float32)
        out = compactor.bitround_f32(arr, 10)
        self.assertEqual(int(out.view(_np.uint32)[1]), 0)
        self.assertEqual(int(out.view(_np.uint32)[2]) & ((1 << 10) - 1), 0)
        self.assertAlmostEqual(float(out[2]), 1.2345678, places=3)
        self.assertTrue(_np.isinf(out[4]) and _np.isnan(out[5]))

        # P1-10: 2m mesh at origin gets full 10 bits; same mesh at 100m reduces drop bits to keep error <= 0.2mm!
        near = _np.array([[0.0, 0.0, 0.0], [2.0, 0.5, 0.5]], dtype=_np.float32)
        far = near + _np.array([100.0, 0.0, 0.0], dtype=_np.float32)
        d_near = compactor.adaptive_pos_drop_bits(near, 10, rel_bbox_tol=1e-4)
        d_far = compactor.adaptive_pos_drop_bits(far, 10, rel_bbox_tol=1e-4)
        self.assertEqual(d_near, 10)
        self.assertLess(d_far, d_near)
        far_err = float(_np.max(_np.abs(compactor.bitround_f32(far, d_far) - far)))
        self.assertLessEqual(far_err, 2.5e-4)

        frames = _np.arange(1, 101, dtype=_np.float32)
        vals = frames * 0.25 + 1.0
        kept = compactor.rdp_decimate_indices(frames, vals, tol=1e-4)
        self.assertEqual(kept, [0, 99])


class DiscoverySchemaAndUiContractTests(unittest.TestCase):
    def test_schema_canonicalization_safe_defaults_and_read_only_rules(self):
        self.assertIn("blend_compact_ops", action_catalog.ACTION_SCHEMAS)
        scene_h = "scn:" + "0" * 32 + ":1"
        canon = action_catalog.validate_operation({
            "kind": "blend_compact_ops",
            "target": scene_h,
            "parameters": {"operation": "ANALYZE"},
        })
        self.assertEqual(canon["parameters"]["operation"], "ANALYZE")
        self.assertEqual(canon["parameters"]["preset"], "AUTO")
        self.assertEqual(canon["parameters"]["seek_frame_mb"], 4)
        self.assertFalse(canon["parameters"]["overwrite"])
        self.assertTrue(v400.v400_read_only_target(canon))
        self.assertTrue(v400.v400_read_only_target({
            "kind": "blend_compact_ops",
            "parameters": {"operation": "VERIFY_ANGELO", "source_path": "a.angelo"},
        }))
        self.assertFalse(v400.v400_read_only_target({
            "kind": "blend_compact_ops",
            "parameters": {"operation": "ENCODE_ANGELO", "output_path": "a.angelo"},
        }))

        # Reject missing output_path, wrong extension, or seek_frame_mb > 15
        for bad_params in (
            {"operation": "COMPACT_BLEND"},
            {"operation": "COMPACT_BLEND", "output_path": "bad.angelo"},
            {"operation": "COMPACT_BLEND", "output_path": "ok.blend", "bundle_mode": "BUNDLE"},
            {"operation": "ENCODE_ANGELO", "output_path": "bad.blend"},
            {"operation": "COMPACT_BLEND", "output_path": "ok.blend", "seek_frame_mb": 32},
        ):
            with self.subTest(bad_params=bad_params), self.assertRaises(ValueError):
                action_catalog.validate_operation({
                    "kind": "blend_compact_ops",
                    "target": scene_h,
                    "parameters": bad_params,
                })

    def test_staged_preview_reports_exists_preset_and_lossy_without_disk_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "out.angelo"
            staged_ctx = SimpleNamespace(
                track_id=lambda *_a, **_kw: None, scene=None, objects={}, aliases={}, extras={},
            )
            rec = v400.v400_apply_scene_or_create_kernel(
                staged_ctx,
                {"kind": "blend_compact_ops", "target": None, "parameters": {"operation": "ENCODE_ANGELO", "output_path": str(dst)}},
            )
            self.assertTrue(rec["ok"])
            self.assertEqual(rec["status"], "QUEUED")
            self.assertEqual(rec["estimated"]["effective_preset"], "RAW")
            self.assertFalse(rec["estimated"]["content_lossy"])
            self.assertFalse(rec["estimated"]["output_exists"])
            self.assertFalse(dst.exists())

            # Existing file warns in PREVIEW when overwrite=False
            dst.write_bytes(b"existing")
            rec2 = v400.v400_apply_scene_or_create_kernel(
                staged_ctx,
                {"kind": "blend_compact_ops", "target": None, "parameters": {"operation": "ENCODE_ANGELO", "output_path": str(dst)}},
            )
            self.assertTrue(rec2["estimated"]["output_exists"])
            self.assertFalse(rec2["estimated"]["will_overwrite"])
            self.assertTrue(any("exists" in w.lower() for w in rec2["warnings"]))

    def test_discovery_feature_guide_readiness_registry_and_shelf_denylist(self):
        by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("blend_compact", by_id)
        self.assertIn(".angelo", by_id["blend_compact"].what)
        self.assertIn("blend_compact_ops", asc.render_signature_card(include_mcp=False))
        self.assertIn("blend_compact_ops", guides.BUILTIN_STUDIO_SUMMARY)
        self.assertIn("blend_compact_ops", guides.render_guide("beyond-blender"))

        hits = agent_catalog_ux.search_action_catalog(query="reduce file size", scope="ACTION")
        kinds = [a["kind"] for a in hits.get("matches") or ()]
        self.assertIn("blend_compact_ops", kinds)

        fhits = agent_catalog_ux.search_action_catalog(query="angelo_format", scope="FEATURE")
        fids = [f["id"] for f in fhits.get("matches") or ()]
        self.assertIn("blend_compact", fids)

        cap_sum = system_readiness.compact_capabilities_summary()
        self.assertIn("blend_compact_ready", cap_sum)

        # File-IO operators must stay excluded from safe custom shelves
        reg = default_registry()
        safe = reg.safe_shelf_ops()
        for op in ("angelo.save_compact_blend", "angelo.open_angelo_scene", "angelo.save_back_to_angelo"):
            self.assertIn(op, DENIED_SHELF_OPERATORS)
            self.assertNotIn(op, safe)

    def test_takes_card_doctor_tab_routes_and_exposes_compact_actions(self):
        self.assertEqual(takes_card.TAB_DOCTOR, "Doctor")
        src = SimpleNamespace(snapshot=lambda: takes_card.Snapshot(angelo_source_name="hero.angelo"), clipboard=lambda: "")
        card = takes_card.TakesCard(src)
        card.select_target_tab("compact")
        self.assertEqual(card.active_tab, "DOCTOR")
        for act in ("compact_analyze", "compact_save_angelo", "compact_save_blend", "compact_open_angelo", "compact_save_back"):
            self.assertIn(act, card.scene_actions)


if __name__ == "__main__":
    unittest.main()
