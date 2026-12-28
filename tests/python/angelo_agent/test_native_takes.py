# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Takes & Render Overrides (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import json
import os
import struct
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_kit as kit, takes_card, takes_review, takes_spec, ui_text  # noqa: E402
from angelo_agent.action_catalog import action_capabilities, affected_references, validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.learn_routes import hand  # noqa: E402
from angelo_agent.scene_binding import SCENE_KINDS  # noqa: E402
from unittest import mock  # noqa: E402

from test_native_cloth_refit import VIEW  # noqa: E402


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class TakesSpecTests(unittest.TestCase):
    def test_sanitize_names_and_suffixes(self):
        self.assertEqual(takes_spec.sanitize_take_name("  Hero   Day  "), "Hero Day")
        with self.assertRaises(ValueError):
            takes_spec.sanitize_take_name("")
        with self.assertRaises(ValueError):
            takes_spec.sanitize_take_name("Base")
        self.assertEqual(takes_spec.sanitize_output_suffix("../Night Shot!"), "Night_Shot")
        self.assertEqual(takes_spec.sanitize_output_suffix("///", "Clay_01"), "Clay_01")

        # Output dir confinement (B14 + custom default_root)
        default_dir = takes_spec.confine_batch_output_dir("")
        self.assertTrue(default_dir.endswith("angelo-takes"))
        sub_ok = takes_spec.confine_batch_output_dir(str(takes_spec.default_batch_output_root() / "shot_01"))
        self.assertIn("shot_01", sub_ok)
        custom_root = Path("/tmp/angelo-private-scratch/angelo-takes")
        self.assertEqual(
            takes_spec.confine_batch_output_dir("", default_root=custom_root),
            str(custom_root.resolve()),
        )
        self.assertIn(
            "shot_02",
            takes_spec.confine_batch_output_dir("shot_02", default_root=custom_root),
        )
        with self.assertRaises(ValueError):
            takes_spec.confine_batch_output_dir("/etc")
        with self.assertRaises(ValueError):
            takes_spec.confine_batch_output_dir("../escape")

    def test_store_roundtrip_and_batch_plan(self):
        store = takes_spec.default_store()
        store["base"] = {
            "camera": "Cam_Main", "frame_start": 1, "frame_end": 120,
            "render_engine": "CYCLES", "samples": 64,
        }
        t1 = takes_spec.build_take_record(
            "Hero_Clay",
            {"camera": "Cam_Close", "override_material": "CLAY_OVERRIDE", "frame_start": 10, "frame_end": 30},
            marked=True,
        )
        t2 = takes_spec.build_take_record("Skipped_Draft", {"render_engine": "BLENDER_EEVEE"}, marked=False)
        t3 = takes_spec.build_take_record("Night_Look", {"samples": 128}, marked=True, output_suffix="night")
        store["takes"] = {t1["name"]: t1, t2["name"]: t2, t3["name"]: t3}
        store["order"] = [t1["name"], t2["name"], t3["name"]]
        store["active_take"] = "Hero_Clay"

        parsed = takes_spec.parse_store(takes_spec.serialize_store(store))
        self.assertEqual(parsed["active_take"], "Hero_Clay")
        self.assertEqual(parsed["order"], ["Hero_Clay", "Skipped_Draft", "Night_Look"])

        plan = takes_spec.plan_batch_render(parsed, base_stem="shot01")
        self.assertEqual([p["take"] for p in plan], ["Hero_Clay", "Night_Look"])
        self.assertEqual(plan[0]["output_stem"], "shot01_Hero_Clay")
        self.assertEqual(plan[0]["frame_count"], 21)
        self.assertEqual(plan[1]["output_stem"], "shot01_night")
        self.assertEqual(plan[1]["camera"], "Cam_Main")
        self.assertEqual(plan[1]["samples"], 128)

    def test_schema_registration_and_validation(self):
        self.assertIn("scene_take_manage", ACTION_SCHEMAS)
        self.assertIn("scene_take_manage", SCENE_KINDS)
        caps = action_capabilities()
        self.assertIn("scene_take_manage", caps.get("kinds") or caps.get("action_kinds") or ACTION_SCHEMAS)

        scn = "scn:" + "a" * 32 + ":1"
        op = validate_operation({
            "kind": "scene_take_manage",
            "target": scn,
            "parameters": {
                "operation": "CREATE",
                "take_name": "Clay_View",
                "camera": "o2",
                "exposure": 1.25,
                "override_material": "CLAY_OVERRIDE",
                "targets": ["o3"],
                "override_rules": [
                    {"pattern": "Prop_*", "object_type": "MESH", "rule_action": "HIDE"},
                    {"pattern": "Hero*", "object_type": "MESH", "rule_action": "MATERIAL", "material_name": "CLAY_OVERRIDE"},
                ],
                "frame_start": 1,
                "frame_end": 24,
                "render_engine": "BLENDER_EEVEE",
                "samples": 32,
                "activate": True,
            },
        })
        self.assertEqual(op["parameters"]["take_name"], "Clay_View")
        self.assertEqual(op["parameters"]["exposure"], 1.25)
        self.assertEqual(len(op["parameters"]["override_rules"]), 2)
        refs = affected_references(op)
        self.assertIn("o2", refs)
        self.assertIn("o3", refs)

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "scene_take_manage", "target": scn,
                "parameters": {"operation": "CREATE"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "scene_take_manage", "target": scn,
                "parameters": {"operation": "CREATE", "take_name": "BadRange", "frame_start": 50, "frame_end": 10},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "scene_take_manage", "target": scn,
                "parameters": {"operation": "CREATE", "take_name": "MissingMat", "targets": ["o3"]},
            })

    def test_learn_route_resolves(self):
        res = hand({"kind": "scene_take_manage", "parameters": {"operation": "CREATE", "take_name": "Clay"}})
        self.assertTrue(res.routes)
        self.assertEqual(res.routes[0].angelo_path[0], "+")


class TakesCardTests(unittest.TestCase):
    def _make_card(self):
        calls = []
        snap = takes_card.Snapshot(
            active_take="Hero_Day",
            takes=(
                takes_card.TakeItem("Hero_Day", marked=True, active=True, summary="Cam_Main"),
                takes_card.TakeItem("Clay", marked=False, active=False, summary="Clay"),
            ),
            camera_name="Cam_Main",
            render_engine="CYCLES",
        )
        source = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        return takes_card.TakesCard(source), calls

    def test_card_layout_and_actions(self):
        card, calls = self._make_card()
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 560)
        card.act("toggle_quick", None, host)
        card.act("choice_open", "engine", host)
        card.act("engine", "CYCLES", host)
        self.assertEqual(card.engine_choice, "CYCLES")
        card.act("rule_preset", "HIDE_LIGHTS", host)
        card.act("add_rule_take", "HIDE_LIGHTS", host)
        card.act("capture_take", None, host)
        card.act("add_clay_take", None, host)
        card.act("activate_take", "Clay", host)
        card.act("toggle_mark", "Clay", host)
        card.act("delete_take", "Clay", host)
        card.act("restore_base", None, host)
        card.act("batch_render", None, host)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertEqual(len(calls), 8)

    def test_card_with_review_sheet_layout_and_open_action(self):
        calls = []
        snap = takes_card.Snapshot(
            active_take="Hero_Day",
            takes=(
                takes_card.TakeItem("Hero_Day", marked=True, active=True, summary="Cam_Main"),
                takes_card.TakeItem("Clay", marked=True, active=False, summary="Clay"),
            ),
            camera_name="Cam_Main",
            render_engine="CYCLES",
            last_review_html="/tmp/angelo-takes/takes_review.html",
        )
        source = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        card = takes_card.TakesCard(source)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 560)
        card.act("open_review", None, host)
        self.assertEqual(calls, [("open_review", None, {
            "engine_choice": "KEEP", "color_preset": "KEEP", "rule_preset": "HIDE_BACKDROP", "take_name": "",
        })])


def _make_png(width, height, rows_bytes, color_type=2, bit_depth=8, filter_type=0):
    """Write a minimal valid PNG using stdlib zlib + struct with configurable PNG scanline filter."""
    def _chunk(ctype, payload):
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[color_type] * (2 if bit_depth == 16 else 1)
    stride = width * bpp
    raw = bytearray()
    prev = bytes(stride)
    for y in range(height):
        row = rows_bytes[y * stride:(y + 1) * stride]
        raw.append(filter_type)
        if filter_type == 0:
            raw.extend(row)
        elif filter_type == 1:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                raw.append((row[i] - left) & 0xFF)
        elif filter_type == 2:
            for i in range(stride):
                raw.append((row[i] - prev[i]) & 0xFF)
        elif filter_type == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                raw.append((row[i] - ((left + prev[i]) >> 1)) & 0xFF)
        elif filter_type == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                ul = prev[i - bpp] if i >= bpp else 0
                raw.append((row[i] - takes_review._paeth(left, up, ul)) & 0xFF)
        prev = row
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")


class TakesReviewTests(unittest.TestCase):
    def test_png_decode_all_filters_and_pure_python_fallback(self):
        w, h = 4, 3
        pixels = bytearray()
        for y in range(h):
            for x in range(w):
                pixels.extend(((x * 60 + 10) & 0xFF, (y * 80 + 20) & 0xFF, ((x + y) * 35) & 0xFF, 255))
        expected_rgb = bytes(v for i, v in enumerate(pixels) if i % 4 != 3)

        with tempfile.TemporaryDirectory() as tmp:
            for flt in (0, 1, 2, 3, 4):
                p = Path(tmp) / f"f{flt}.png"
                p.write_bytes(_make_png(w, h, bytes(pixels), color_type=6, bit_depth=8, filter_type=flt))
                decoded = takes_review.decode_png_rgb(p)
                self.assertIsNotNone(decoded, f"filter {flt} failed with numpy")
                dw, dh, bd, ch, rgb = decoded
                self.assertEqual((dw, dh, bd, ch), (w, h, 8, 4))
                self.assertEqual(rgb.tobytes() if hasattr(rgb, "tobytes") else rgb, expected_rgb)

                with mock.patch.object(takes_review, "np", None):
                    dec_py = takes_review.decode_png_rgb(p)
                    self.assertIsNotNone(dec_py, f"filter {flt} failed pure-Python")
                    self.assertEqual(dec_py[4], expected_rgb)

    def test_review_sheet_diffs_warnings_xss_and_symlink_confinement(self):
        w, h = 8, 6
        img_a = bytearray()
        img_b = bytearray()
        img_flat = bytes([12, 12, 12] * (w * h))
        for y in range(h):
            for x in range(w):
                v = (x * 30 + y * 10) & 0xFF
                img_a.extend((v, 40, 200 - v // 2))
                img_b.extend((255 - v, 180, v))

        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            root = Path(tmp)
            p_a = root / "render_Hero.png"
            p_b = root / "render_Clay.png"
            p_c = root / "render_Flat.png"
            p_a.write_bytes(_make_png(w, h, bytes(img_a), color_type=2, filter_type=4))
            p_b.write_bytes(_make_png(w, h, bytes(img_b), color_type=2, filter_type=1))
            p_c.write_bytes(_make_png(w, h, img_flat, color_type=2, filter_type=0))

            escaped = Path(outside) / "secret.png"
            escaped.write_bytes(_make_png(w, h, img_flat, color_type=2))
            sym_link = root / "symlink_escape.png"
            os.symlink(escaped, sym_link)

            store = takes_spec.default_store()
            xss_name = "Take </script><img src=x onerror=alert(1)>"
            store["takes"] = {
                xss_name: takes_spec.build_take_record(xss_name, {"camera": "Cam_A", "render_engine": "CYCLES", "samples": 64}),
                "Clay": takes_spec.build_take_record("Clay", {"override_material": "CLAY_OVERRIDE"}),
                "Flat_Clone": takes_spec.build_take_record("Flat_Clone", {"exposure": -5.0}),
                "Escaped": takes_spec.build_take_record("Escaped", {}),
            }
            store["order"] = [xss_name, "Clay", "Flat_Clone", "Escaped"]

            res = takes_review.write_review_sheet(
                root,
                [
                    {"take": xss_name, "filepath": str(p_a), "render_s": 1.25},
                    {"take": "Clay", "filepath": str(p_b), "render_s": 0.45},
                    {"take": "Flat_Clone", "filepath": str(p_c), "render_s": 0.10},
                    {"take": "Escaped", "filepath": str(sym_link), "render_s": 0.05},
                ],
                scene_name="Scene </script> Test",
                store=store,
            )

            html_path = Path(res["review_html"])
            json_path = Path(res["review_json"])
            self.assertTrue(html_path.is_file())
            self.assertTrue(json_path.is_file())

            manifest = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema"], takes_review.REVIEW_SCHEMA)
            self.assertEqual(manifest["take_count"], 4)
            self.assertTrue(manifest["takes"][0]["exists"])
            self.assertEqual(manifest["takes"][0]["width"], w)
            self.assertEqual(manifest["takes"][0]["height"], h)
            self.assertFalse(manifest["takes"][0]["low_contrast"])
            self.assertTrue(manifest["takes"][2]["low_contrast"])
            # Symlink escaping output_dir must be rejected.
            self.assertFalse(manifest["takes"][3]["exists"])
            # Pairwise diff between Take 0 and Take 1 must detect changed pixels.
            pair_01 = manifest["pairwise_diffs"]["0:1"]
            self.assertEqual(pair_01["pixel_count"], w * h)
            self.assertGreater(pair_01["changed_pixels"], 0)
            self.assertFalse(pair_01["identical"])
            self.assertIsNotNone(manifest["takes"][1]["diff_vs_prev"])

            html_text = html_path.read_text(encoding="utf-8")
            self.assertIn("Content-Security-Policy", html_text)
            self.assertIn("default-src 'none'", html_text)
            self.assertNotIn("</script><img", html_text)
            self.assertIn("\\u003c/script\\u003e", html_text)
            self.assertIn("Split Wipe", html_text)
            self.assertNotIn("symlink_escape.png", html_text)

    def test_store_preserves_last_review_roundtrip(self):
        store = takes_spec.default_store()
        store["last_review"] = {
            "html": "/tmp/angelo-takes/takes_review.html",
            "json": "/tmp/angelo-takes/takes_review.json",
            "output_dir": "/tmp/angelo-takes",
            "take_count": 2,
        }
        parsed = takes_spec.parse_store(takes_spec.serialize_store(store))
        self.assertEqual(parsed["last_review"]["html"], "/tmp/angelo-takes/takes_review.html")
        self.assertEqual(parsed["last_review"]["take_count"], 2)


if __name__ == "__main__":
    unittest.main()
