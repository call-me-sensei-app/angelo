# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform Light & Dark mode contrast, draw-time token resolution, AST hygiene, and CSS theme audit.

Guards against unreadable light/dark contrast regressions across every Angelo-drawn surface:
- ``ui_tokens`` contrast matrix (every ``TEXT_ON`` >= 4.5:1, ``GLYPH_ON`` >= 3.0:1 in both variants)
- ``ui_kit_*`` controls (toggle, segmented control, select & popover, field, rows/scrollbar, chips/notices/code)
- Banner-topped cards (``SetupCard``, ``StartCard``, ``PlacesCard``, ``AboutCard``, ``providers_page_layout._hero``)
- Chat/Flow/Media/Overlays/Rail surfaces (``chat_replies``, ``chat_usage``, ``flow_chat``, ``studio_media_tiles``,
  ``connect_hero``, ``session_rail_draw``, ``fab_overlay``, ``library_overlay_draw``, ``shelf_empty``)
- AST hygiene preventing hardcoded white-alpha tuples and import-time/default-arg palette captures
- Web preview & session page light/dark CSS parity.
"""
import suite_isolation  # noqa: F401  First: isolated provider state.

import ast
import inspect
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    card_kit as kit,
    chat_replies,
    chat_usage,
    firstlaunch_controls,
    flow_chat,
    places_card,
    providers_page_layout,
    setup_card,
    start_card,
    ui_kit,
    ui_kit_controls,
    ui_kit_field,
    ui_kit_rows,
    ui_kit_select,
    ui_kit_status,
    ui_tokens as tk,
)
from test_native_first_launch_cards import Recorder  # noqa: E402
from test_native_light_card_closure import View  # noqa: E402


DARK_BANNER = tk.DARK["CARD"]


class RecordingView(View):
    """Fake drawing view that records every shape, text, icon, and stroke call with its exact RGBA."""

    def __init__(self):
        super().__init__()
        self.shapes = []
        self.texts = []
        self.icons = []
        self.strokes = []

    def shape(self, *args, **kwargs):
        super().shape(*args)
        self.shapes.append((args, kwargs))

    def text(self, *args, **kwargs):
        super().text(*args)
        self.texts.append((args, kwargs))

    def icon(self, *args, **kwargs):
        super().icon(*args)
        self.icons.append((args, kwargs))

    def stroke(self, *args, **kwargs):
        self.strokes.append((args, kwargs))


def _resolve_backdrop(palette, spec):
    if "/" not in spec:
        return palette[spec]
    layer, base = spec.split("/", 1)
    return tk.over(palette[layer], palette[base])


class TokenContrastMatrixTests(unittest.TestCase):
    def tearDown(self):
        self.assertEqual(tk._applied["depth"], 0)
        tk._apply("dark")

    def test_every_text_on_and_glyph_on_pair_meets_wcag_in_both_variants(self):
        for variant, palette in tk.VARIANTS.items():
            for fg_role, backdrops in tk.TEXT_ON.items():
                fg = palette[fg_role]
                for spec in backdrops:
                    bg = _resolve_backdrop(palette, spec)
                    ratio = tk.contrast(fg, bg)
                    self.assertGreaterEqual(
                        ratio, tk.BODY,
                        f"{variant}: {fg_role} on {spec} contrast {ratio:.2f} < {tk.BODY}",
                    )
            for fg_role, backdrops in tk.GLYPH_ON.items():
                fg = palette[fg_role]
                for spec in backdrops:
                    bg = _resolve_backdrop(palette, spec)
                    ratio = tk.contrast(fg, bg)
                    self.assertGreaterEqual(
                        ratio, tk.GLYPH,
                        f"{variant}: {fg_role} on {spec} contrast {ratio:.2f} < {tk.GLYPH}",
                    )

    def test_overlay_and_segmented_roles_keep_contrast_in_both_modes(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                self.assertGreaterEqual(tk.contrast(tk.TEXT, tk.SEG_SELECTED), tk.BODY)
                self.assertGreaterEqual(tk.contrast(tk.MUTED, tk.INSET), tk.BODY)
                self.assertGreaterEqual(tk.contrast(tk.TEXT, tk.POPOVER), tk.BODY)
                hovered_pop = tk.over(tk.veil(0.055), tk.POPOVER)
                self.assertGreaterEqual(tk.contrast(tk.TEXT, hovered_pop), tk.BODY)
                self.assertGreaterEqual(tk.contrast(tk.OVERLAY_TEXT, DARK_BANNER), tk.BODY)
                self.assertGreaterEqual(tk.contrast(tk.OVERLAY_SUBTITLE, DARK_BANNER), tk.BODY)
                scrim_on_card = tk.over(tk.SCRIM, tk.CARD)
                self.assertGreaterEqual(tk.contrast(tk.TIP_TEXT, scrim_on_card), tk.BODY)


class UiKitLightDarkDrawTests(unittest.TestCase):
    def tearDown(self):
        self.assertEqual(tk._applied["depth"], 0)
        tk._apply("dark")

    def _draw_with_fake_gpu(self, fn):
        outlines = []
        fake_gpu = types.ModuleType("gpu")
        fake_gpu.state = types.SimpleNamespace(
            blend_set=lambda mode: None,
            scissor_get=lambda: (0, 0, 2000, 2000),
            scissor_set=lambda *rect: None,
            scissor_test_set=lambda on: None,
            color_mask_set=lambda *m: None,
            viewport_get=lambda: (0, 0, 2000, 2000),
            depth_mask_get=lambda: True,
            depth_mask_set=lambda on: None,
        )
        fake_gpu.shader = types.SimpleNamespace(
            from_builtin=lambda *a, **k: types.SimpleNamespace(bind=lambda: None, uniform_float=lambda *a: None)
        )
        fake_batch = types.ModuleType("gpu_extras.batch")
        fake_batch.batch_for_shader = lambda *a, **k: types.SimpleNamespace(draw=lambda *a: None)
        fake_gpu_extras = types.ModuleType("gpu_extras")
        fake_gpu_extras.batch = fake_batch
        with (
            mock.patch.dict(sys.modules, {"gpu": fake_gpu, "gpu_extras": fake_gpu_extras, "gpu_extras.batch": fake_batch}),
            mock.patch.object(ui_kit, "outline", side_effect=lambda rect, r, t, c: outlines.append(c)),
        ):
            fn()
        return outlines

    def test_segmented_control_adapts_fill_and_keeps_contrast_in_both_themes(self):
        options = [("dark", "Angelo Dark"), ("light", "Angelo Light")]
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                view = RecordingView()
                self._draw_with_fake_gpu(lambda: ui_kit_controls.draw_segmented(
                    view, (20, 100, 260, 32), 1.0,
                    ui=kit.UiState(hover=("look", "dark")),
                    segments=options, selected="light", action="look",
                ))
                fills = [args[4] for args, _ in view.shapes if len(args) >= 5]
                self.assertIn(tk.INSET, fills)
                self.assertIn(tk.SEG_SELECTED, fills)
                if variant == "light":
                    self.assertNotIn((1, 1, 1, 0.035), fills)
                    self.assertIn(tk.veil(0.035), fills)
                text_by_label = {args[0]: args[4] for args, _ in view.texts}
                self.assertEqual(text_by_label["Angelo Light"], tk.TEXT)
                self.assertEqual(text_by_label["Angelo Dark"], tk.TEXT)
                self.assertGreaterEqual(tk.contrast(text_by_label["Angelo Light"], tk.SEG_SELECTED), tk.BODY)
                self.assertGreaterEqual(tk.contrast(text_by_label["Angelo Dark"], tk.INSET), tk.BODY)

    def test_toggle_adapts_track_and_knob_in_both_themes(self):
        for variant in ("dark", "light"):
            for on in (False, True):
                with self.subTest(variant=variant, on=on), tk.themed(variant):
                    view = RecordingView()
                    self._draw_with_fake_gpu(lambda: ui_kit_controls.draw_toggle(
                        view, (10, 10, 38, 22), 1.0, ui=kit.UiState(), on=on, action="tog",
                    ))
                    fills = [args[4] for args, _ in view.shapes if len(args) >= 5]
                    expected_track = tk.TEAL if on else tk.LINE
                    expected_knob = tk.INK if on else tk.TEXT
                    self.assertIn(expected_track, fills)
                    self.assertIn(expected_knob, fills)
                    self.assertGreaterEqual(tk.contrast(expected_knob, expected_track), tk.GLYPH)

    def test_select_and_popover_use_theme_surfaces_and_legible_rows(self):
        options = [("all", "All-Around 3D"), ("arch", "Architecture"), ("char", "Character")]
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                view = RecordingView()
                self._draw_with_fake_gpu(lambda: (
                    ui_kit_select.draw_select(
                        view, (20, 200, 240, 32), 1.0, ui=kit.UiState(),
                        text="All-Around 3D", action="focus_menu",
                    ),
                    ui_kit_select.draw_popover(
                        view, (20, 200, 240, 32), 1.0,
                        ui=kit.UiState(hover=("focus", "arch")),
                        options=options, selected="all", action="focus", region_h=600,
                    ),
                ))
                fills = [args[4] for args, _ in view.shapes if len(args) >= 5]
                self.assertIn(tk.INSET, fills)
                self.assertIn(tk.POPOVER, fills)
                self.assertIn(tk.veil(0.055), fills)
                if variant == "light":
                    self.assertFalse(any(c[:3] == (1, 1, 1) and c[3] < 1.0 for c in fills))
                for args, _ in view.texts:
                    self.assertGreaterEqual(tk.contrast(args[4], tk.POPOVER), tk.BODY)

    def test_field_uses_theme_fill_hairlines_and_veil_in_both_themes(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                view = RecordingView()
                fs = ui_kit_field.FieldState(text="sk-test", secret=True)
                outlines = self._draw_with_fake_gpu(lambda: ui_kit_field.draw_field(
                    view, (20, 100, 260, 32), 1.0,
                    ui=kit.UiState(hover=("paste", "k")), fs=fs,
                    action="field", value="k", paste_action="paste", reveal_action="reveal",
                ))
                fills = [args[4] for args, _ in view.shapes if len(args) >= 5]
                self.assertIn(tk.INSET, fills)
                self.assertIn(tk.HAIRLINE, outlines)
                if variant == "light":
                    self.assertFalse(any(c[:3] == (1, 1, 1) and c[3] < 1.0 for c in fills + outlines))

    def test_rows_and_scrollbar_adapt_in_both_themes(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                view = RecordingView()
                self._draw_with_fake_gpu(lambda: (
                    ui_kit_rows.draw_provider_tile(
                        view, (10, 100, 260, 60), 1.0,
                        ui=kit.UiState(),
                        letter="O", name="OpenAI", caption="Connected", action="provider", value="openai",
                    ),
                    ui_kit_rows.draw_list_row(
                        view, (10, 200, 260, 44), 1.0,
                        ui=kit.UiState(hover=("row", "r1")),
                        title="Status row", lead=("letter", "O", "ok"), action="row", value="r1",
                    ),
                    ui_kit_rows.draw_scrollbar(view, (280, 20, 20, 200), 1.0, 600, 200, 100, alpha=1.0),
                ))
                fills = [args[4] for args, _ in view.shapes if len(args) >= 5]
                self.assertIn(tk.PANEL, fills)
                self.assertIn(tk.INSET, fills)
                self.assertIn(tk.TEAL, fills)
                self.assertIn(tk.veil(0.04), fills)
                self.assertIn(tk.veil(0.26), fills)
                if variant == "light":
                    self.assertFalse(any(c[:3] == (1, 1, 1) and c[3] < 1.0 for c in fills))

    def test_status_chips_notices_and_code_blocks_adapt_in_both_themes(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                view = RecordingView()
                self._draw_with_fake_gpu(lambda: (
                    [ui_kit_status.draw_chip(view, (10, 10, 90, 22), 1.0, kind=kind) for kind in ui_kit_status.CHIP_KINDS],
                    ui_kit_status.notice(
                        view, 10, 300, 360, 1.0, draw=True, kind="warn", title="Warning",
                        body="Body text", details="Detail line", details_action="d", expanded=True,
                    ),
                    ui_kit_status.draw_code_block(
                        view, (10, 400, 360, 90), 1.0,
                        ui=kit.UiState(hover=("copy", None)), code="print('hi')", label="Python",
                        copy_action="copy",
                    ),
                ))
                fills = [args[4] for args, _ in view.shapes if len(args) >= 5]
                self.assertIn(tk.PANEL, fills)
                self.assertIn(tk.INSET, fills)
                self.assertIn(tk.INSET_RAISED, fills)
                self.assertIn(tk.AMBER, fills)
                if variant == "light":
                    self.assertFalse(any(c[:3] == (1, 1, 1) and c[3] < 1.0 for c in fills))


class BannerAndCardContrastTests(unittest.TestCase):
    def tearDown(self):
        self.assertEqual(tk._applied["depth"], 0)
        tk._apply("dark")

    def test_setup_card_banner_and_body_contrast_in_dark_and_light(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                rec = Recorder()
                rec.prefs["look"] = variant
                card = setup_card.SetupCard(rec, lambda _: None)
                plan = card.layout(View(), 1280, 900, 1.0, kit.UiState())
                texts = {op[1]: op[5] for op in plan.ops if op[0] == "text"}
                title_col = texts[setup_card.TITLE]
                sub_col = texts[setup_card.SUBTITLE]
                self.assertEqual(title_col, tk.OVERLAY_TEXT)
                self.assertEqual(sub_col, tk.OVERLAY_SUBTITLE)
                self.assertGreaterEqual(tk.contrast(title_col, DARK_BANNER), tk.BODY)
                self.assertGreaterEqual(tk.contrast(sub_col, DARK_BANNER), tk.BODY)
                self.assertEqual(texts["Look"], tk.MUTED)
                self.assertGreaterEqual(tk.contrast(texts["Look"], tk.CARD), tk.BODY)

    def test_start_places_and_about_cards_use_overlay_text_and_on_dark_close(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                # StartCard
                sc = start_card.StartCard([], lambda _: None)
                splan = sc.layout(View(), 1280, 900, 1.0, kit.UiState())
                stexts = {op[1]: op[5] for op in splan.ops if op[0] == "text"}
                self.assertEqual(stexts[start_card.TITLE], tk.OVERLAY_TEXT)
                self.assertEqual(stexts[start_card.SUBTITLE], tk.OVERLAY_SUBTITLE)
                close_ops = [op for op in splan.ops if op[0] == "closebtn"]
                self.assertTrue(close_ops and len(close_ops[0]) >= 5 and close_ops[0][4] is True)

                # PlacesCard
                pc = places_card.PlacesCard()
                pplan = pc.layout(View(), 1280, 900, 1.0, kit.UiState())
                ptexts = {op[1]: op[5] for op in pplan.ops if op[0] == "text"}
                self.assertEqual(ptexts[places_card.TITLE], tk.OVERLAY_TEXT)
                self.assertEqual(ptexts[places_card.SUBTITLE], tk.OVERLAY_SUBTITLE)
                pclose = [op for op in pplan.ops if op[0] == "closebtn"]
                self.assertTrue(pclose and len(pclose[0]) >= 5 and pclose[0][4] is True)

                # AboutCard with banner vs without banner
                fake_bpy = types.ModuleType("bpy")
                fake_bpy.app = types.SimpleNamespace(
                    version=(5, 3, 1), version_string="5.3.1",
                    build_date=b"2026-12-29", build_commit_date=b"2026-12-29", build_hash=b"deadbeef",
                )
                fake_bpy_types = types.ModuleType("bpy.types")
                fake_bpy_types.Operator = object
                fake_bpy.types = fake_bpy_types
                with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "bpy.types": fake_bpy_types}):
                    from angelo_agent import about_card
                    with mock.patch.object(about_card, "banner_ready", return_value=True):
                        ac = about_card.AboutCard()
                        aplan = ac.layout(View(), 1280, 900, 1.0, kit.UiState())
                        atexts = {op[1]: op[5] for op in aplan.ops if op[0] == "text"}
                        name_color = next(col for text, col in atexts.items() if text.startswith("Angelo "))
                        self.assertEqual(name_color, tk.OVERLAY_TEXT)
                        self.assertEqual(atexts["Based on Blender 5.3.1"], tk.PICTURE_ACCENT)
                        aclose = [op for op in aplan.ops if op[0] == "closebtn"]
                        self.assertTrue(aclose and len(aclose[0]) >= 5 and aclose[0][4] is True)

    def test_card_draw_close_button_on_dark_stays_light_in_light_theme(self):
        fake_gpu = types.ModuleType("gpu")
        fake_gpu.state = types.SimpleNamespace(blend_set=lambda mode: None)
        with mock.patch.dict(sys.modules, {"gpu": fake_gpu}), tk.themed("light"):
            from angelo_agent import card_draw
            v_dark = RecordingView()
            card_draw._close_button(v_dark, (0, 0, 28, 28), (False, False, False, True), "close", on_dark=True)
            self.assertTrue(v_dark.strokes)
            self.assertEqual(v_dark.strokes[-1][0][4], tk.OVERLAY_SUBTITLE)
            self.assertGreaterEqual(tk.contrast(v_dark.strokes[-1][0][4], DARK_BANNER), tk.BODY)

            v_hover = RecordingView()
            card_draw._close_button(v_hover, (0, 0, 28, 28), (True, False, False, True), "close", on_dark=True)
            self.assertEqual(v_hover.strokes[-1][0][4], tk.OVERLAY_TEXT)
            self.assertEqual(v_hover.shapes[0][0][4][:3], (1.0, 1.0, 1.0))

            v_light = RecordingView()
            card_draw._close_button(v_light, (0, 0, 28, 28), (False, False, False, True), "close", on_dark=False)
            self.assertEqual(v_light.strokes[-1][0][4], tk.MUTED)

    def test_providers_hero_switches_between_banner_overlay_and_light_card(self):
        hero = {"banner": object(), "title": "AI Providers", "purpose": "Connect a model"}
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                # Wide: title sits over dark banner -> OVERLAY_TEXT / OVERLAY_SUBTITLE.
                wide = providers_page_layout.Page(View(), 1.0, 800, kit.UiState())
                providers_page_layout._hero(wide, hero)
                wtexts = {op[1]: op[-1] for op in wide.items if op[0] == "text"}
                self.assertEqual(wtexts["AI Providers"], tk.OVERLAY_TEXT)
                self.assertEqual(wtexts["Connect a model"], tk.OVERLAY_SUBTITLE)
                # Narrow: title sits below banner on CARD -> TEXT / SUBTITLE.
                narrow = providers_page_layout.Page(View(), 1.0, 420, kit.UiState())
                providers_page_layout._hero(narrow, hero)
                ntexts = {op[1]: op[-1] for op in narrow.items if op[0] == "text"}
                self.assertEqual(ntexts["AI Providers"], tk.TEXT)
                self.assertEqual(ntexts["Connect a model"], tk.SUBTITLE)

    def test_firstlaunch_controls_track_follows_theme(self):
        for variant in ("dark", "light"):
            with tk.themed(variant):
                self.assertEqual(firstlaunch_controls.TRACK, tk.INSET)


class ChatOverlaysAndSurfaceTests(unittest.TestCase):
    def tearDown(self):
        self.assertEqual(tk._applied["depth"], 0)
        tk._apply("dark")

    def test_chat_replies_chat_usage_and_flow_chat_follow_theme(self):
        for variant in ("dark", "light"):
            with self.subTest(variant=variant), tk.themed(variant):
                self.assertEqual(chat_replies.CODE_FILL, tk.DETAIL_FILL)
                self.assertEqual(chat_replies.CODE_EDGE, tk.EDGE)
                self.assertEqual(chat_replies.CHIP_FILL, tk.NEUTRAL_SOFT)
                self.assertEqual(chat_replies.CODE_TEXT, tk.SUBTITLE)
                self.assertEqual(chat_replies.TABLE_HEADER, tk.veil(0.05))
                self.assertEqual(chat_replies.LINK, tk.TEAL)
                self.assertEqual(chat_replies.LINK_HOVER, tk.TEAL_HOVER)

                self.assertEqual(chat_usage.BAR_HOVER, tk.CANVAS_HOVER)
                self.assertEqual(chat_usage.TRACK, tk.WELL)
                self.assertEqual(chat_usage.COLORS["output"], tk.CHART_D)

                self.assertEqual(flow_chat.TEXT, tk.TEXT)
                self.assertEqual(flow_chat.MUTED, tk.MUTED)
                self.assertEqual(flow_chat.CARD, tk.CARD)
                self.assertEqual(flow_chat.PANEL, tk.PANEL)
                self.assertEqual(flow_chat.BUTTON, tk.LINE)
                self.assertEqual(flow_chat.DISABLED, tk.DISABLED_FILL)
                self.assertEqual(flow_chat.ACCENT, tk.TEAL)
                self.assertEqual(flow_chat.WARN, tk.AMBER)
                self.assertEqual(flow_chat._AMBER_CHIP, tk.over(tk.AMBER_SOFT, tk.PANEL))
                self.assertGreaterEqual(tk.contrast(flow_chat.TEXT, flow_chat.PANEL), tk.BODY)

    def test_studio_media_tiles_overlay_glyphs_stay_light_on_scrim_in_light_mode(self):
        strokes, texts, icons = [], [], []
        fake_canvas = types.SimpleNamespace(
            shape=lambda *a, **k: None,
            stroke=lambda *a, **k: strokes.append(a[4]),
            text=lambda *a, **k: texts.append((a[0], a[4])),
            icon=lambda *a, **k: icons.append((a[0], a[3])),
            measure=lambda s, sz: len(s) * 6,
            elide=lambda s, w, sz: s,
        )
        fake_studio = types.SimpleNamespace(
            FIELD=tk.LIGHT["INSET"], LINE=tk.LIGHT["LINE"],
            MUTED=tk.LIGHT["MUTED"], SCRIM=tk.LIGHT["SCRIM"],
        )
        fake_draw = types.SimpleNamespace(hit=lambda *a, **k: None)
        with mock.patch.dict(sys.modules, {
            "angelo_agent.chat_view": fake_canvas,
            "angelo_agent.studio": fake_studio,
            "angelo_agent.studio_draw": fake_draw,
        }):
            from angelo_agent import studio_media_tiles
            with (
                tk.themed("light"),
                mock.patch.object(studio_media_tiles, "canvas", fake_canvas),
                mock.patch.object(studio_media_tiles, "_picture", return_value=False),
            ):
                studio_media_tiles.tile(
                    {}, (0, 0, 120, 90),
                    {"path": "", "label": "clip.mp4", "seconds": 4.2, "remove": ("rm", "1")},
                )
        scrim_bg = tk.over(tk.LIGHT["SCRIM"], tk.LIGHT["CARD"])
        self.assertTrue(strokes and all(c == tk.TIP_TEXT for c in strokes))
        self.assertEqual(icons, [("close", tk.TIP_TEXT)])
        duration_colors = [c for label, c in texts if "4.2" in label]
        self.assertEqual(duration_colors, [tk.TIP_TEXT])
        self.assertGreaterEqual(tk.contrast(tk.TIP_TEXT, scrim_bg), tk.BODY)

    def test_overlay_default_args_are_none_and_shelf_empty_uses_themed(self):
        from angelo_agent import fab_overlay_footer, library_overlay_draw
        self.assertIsNone(inspect.signature(library_overlay_draw.Painter.text).parameters["color"].default)
        self.assertIsNone(inspect.signature(fab_overlay_footer.draw_note).parameters["color"].default)

        shelf_src = (ADDON / "shelf_empty.py").read_text(encoding="utf-8")
        self.assertIn("with tk.themed():", shelf_src)

        hero_src = (ADDON / "connect_hero.py").read_text(encoding="utf-8")
        self.assertIn('tk.DARK["LINK_HOVER"]', hero_src)
        self.assertIn("tk.PICTURE_ACCENT", hero_src)

        fab_src = (ADDON / "fab_overlay.py").read_text(encoding="utf-8")
        self.assertNotIn("(0.05, 0.05, 0.06, 1.0)", fab_src)


class AstThemeHygieneTests(unittest.TestCase):
    AUDITED_MODULES = (
        "ui_kit_controls.py",
        "ui_kit_select.py",
        "ui_kit_field.py",
        "ui_kit_rows.py",
        "ui_kit_status.py",
        "firstlaunch_controls.py",
        "chat_replies.py",
        "chat_usage.py",
        "flow_chat.py",
        "library_overlay_draw.py",
        "library_overlay_ghost.py",
        "fab_overlay.py",
        "fab_overlay_footer.py",
        "session_rail_draw.py",
        "studio_media_tiles.py",
    )

    @staticmethod
    def _num(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        return None

    def test_no_hardcoded_white_alpha_tuples_in_audited_modules(self):
        offenders = []
        for filename in self.AUDITED_MODULES:
            tree = ast.parse((ADDON / filename).read_text(encoding="utf-8"), filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, ast.Tuple) and len(node.elts) == 4:
                    vals = [self._num(elt) for elt in node.elts]
                    if vals[:3] == [1.0, 1.0, 1.0] and vals[3] is not None and 0.0 < vals[3] < 1.0:
                        offenders.append(f"{filename}:{node.lineno}")
        self.assertEqual(offenders, [], "Use tk.veil(...) or tk.HAIRLINE* instead of (1, 1, 1, alpha)")

    def test_no_module_level_or_default_arg_palette_captures(self):
        offenders = []
        palette_mods = {"tk", "ui_tokens", "tokens", "kit", "card_kit"}
        for filename in self.AUDITED_MODULES:
            tree = ast.parse((ADDON / filename).read_text(encoding="utf-8"), filename=filename)
            for stmt in tree.body:
                if isinstance(stmt, ast.Assign):
                    for node in ast.walk(stmt.value):
                        if (
                            isinstance(node, ast.Attribute)
                            and isinstance(node.value, ast.Name)
                            and node.value.id in palette_mods
                            and node.attr in tk.COLOURS
                        ):
                            offenders.append(f"{filename}:{stmt.lineno} module-level {node.value.id}.{node.attr}")
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                        if (
                            isinstance(default, ast.Attribute)
                            and isinstance(default.value, ast.Name)
                            and default.value.id in palette_mods
                            and default.attr in tk.COLOURS
                        ):
                            offenders.append(
                                f"{filename}:{node.lineno} default arg {default.value.id}.{default.attr}"
                            )
        self.assertEqual(offenders, [], "Resolve theme colour tokens at draw time, never at import/def time")


class WebCssLightDarkTests(unittest.TestCase):
    def test_session_page_ended_overlay_uses_light_and_dark_scrim_var(self):
        css = (ADDON / "session_page/app.css").read_text(encoding="utf-8")
        self.assertIn("--scrim:", css)
        light_block = css[css.index("prefers-color-scheme:light"):]
        self.assertIn("--scrim:", light_block)
        ended_match = re.search(r"\.ended\{[^}]+\}", css)
        self.assertIsNotNone(ended_match)
        self.assertIn("background:var(--scrim)", ended_match.group(0))
        self.assertNotIn("rgba(14,12,11", ended_match.group(0))

    def test_web_preview_pin_composer_and_diff_row_use_theme_variables(self):
        css = (ADDON / "web_preview/app.css").read_text(encoding="utf-8")
        self.assertIn("prefers-color-scheme:light", css)
        for selector in (".pin-composer", ".pin-item", ".pin-resolve", ".diff-row"):
            idx = css.index(selector)
            rule = css[idx:css.index("}", idx) + 1]
            self.assertNotIn("#141210", rule, selector)
            self.assertNotIn("#26231f", rule, selector)
            self.assertNotIn("#f3ece2", rule, selector)


if __name__ == "__main__":
    unittest.main()
