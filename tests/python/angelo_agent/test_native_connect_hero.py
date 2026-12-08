# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The not-connected showcase over the 3D view (``connect_hero``): its media slot and lifecycle, without Blender.

The window suite ``test_blender_connect_hero`` shows it with screenshots.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
SOURCE = (ADDON / "connect_hero.py").read_text()


def _media():
    """``MEDIA`` as data, read from the source (``n_`` marks a string and returns it)."""
    class Unmark(ast.NodeTransformer):
        def visit_Call(self, node):
            return node.args[0] if isinstance(node.func, ast.Name) and node.func.id == "n_" else node

    tree = ast.parse(SOURCE)
    node = next(n.value for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "MEDIA")
    return ast.literal_eval(Unmark().visit(node))


def _content(path):
    """A bundled still's bytes. Stills are Git LFS files: CI fetches them (host-tests.yml ``LFS_ASSETS``)."""
    data = path.read_bytes()
    assert not data.startswith(b"version https://git-lfs"), f"{path.name} is an LFS pointer: fetch it (LFS_ASSETS)"
    return data


def _webp_size(path):
    """Width and height from a WebP header (VP8, VP8L or VP8X), without an image library."""
    data = _content(path)[:30]
    assert data[:4] == b"RIFF" and data[8:12] == b"WEBP", path
    kind = data[12:16]
    if kind == b"VP8X":
        return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
    if kind == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)
    return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF


class MediaTests(unittest.TestCase):
    def test_one_table_a_bundled_still_now(self):
        entry, = _media()
        self.assertEqual(entry["kind"], "image")
        still = ADDON / "assets" / entry["file"]
        self.assertLess(len(_content(still)), 400_000, "A few hundred KB at most in the add-on")

    def test_each_release_ships_its_own_art(self):
        # Angelo's own version, the identity's (app_version.current()), never Blender's bpy.app.version.
        version = json.loads((ROOT / "scripts/modules/angelo_identity.json").read_text())["version"]["label"]
        app = tuple(int(part) for part in version.split(".")[:2])
        entry, = _media()
        self.assertRegex(entry["release"], r"^\d+\.\d+$", "An entry names its release as major.minor")
        art = tuple(int(part) for part in entry["release"].split("."))
        self.assertGreaterEqual(art, app, f"Angelo {version} still shows the {entry['release']} "
                                "showcase art: each release brings its own (doc/angelo/releasing.rst)")

    def test_every_bundled_still_is_in_the_table(self):
        named = {entry.get("file") or entry.get("poster") for entry in _media()}
        bundled = {path.name for path in (ADDON / "assets").glob("hero-*")}
        self.assertEqual(bundled, named, "A replaced still leaves the add-on with its table entry")

    def test_a_bundled_still_is_16_9_and_sharp_on_retina(self):
        for entry in _media():
            width, height = _webp_size(ADDON / "assets" / (entry.get("file") or entry["poster"]))
            self.assertEqual(width * 9, height * 16, "The showcase frame is 16:9")
            self.assertIn("1280 * s)", SOURCE.split("\ndef layout(", 1)[1].split("\ndef ", 1)[0])
            self.assertGreaterEqual(width, 2 * 1280, "Sharp at the layout's widest, 1280 points, on a 2x display")

    def test_a_video_entry_shows_its_poster_until_it_plays(self):
        self.assertIn('return ASSETS / (entry["file"] if entry["kind"] == "image" else entry["poster"])', SOURCE)

    def test_captions_are_translatable_whole_sentences(self):
        for marker in ('n_("Connect an AI account in the chat to start creating.")', 'n_("Explore the empty scene")'):
            self.assertIn(marker, SOURCE)
        for entry in _media():
            self.assertIn(f'"credit": n_("{entry["credit"]}")', SOURCE)
            self.assertIn(f'"title": n_("{entry["title"]}")', SOURCE)
        self.assertIn('iface_(MEDIA[0]["credit"])', SOURCE)
        self.assertIn('iface_(MEDIA[0]["title"])', SOURCE)


class CaptionTests(unittest.TestCase):
    """The caption is drawn whole or not at all: inside its picture and clear of the card or welcome over it."""

    def setUp(self):
        from test_native_modal_pass_through import Fresh
        self.hero = Fresh(self).connect_hero
        # Measured as ``view.text`` draws (ui_kit.measure): a stand-in where every glyph is half its size wide.
        self.view = SimpleNamespace(_font=0, _mono=0, measure=lambda text, size, font: 0.5 * size * len(text))
        self.image = (100, 300, 1280, 720)

    def caption(self, cover=None, scale=1, title=None):
        media = (dict(self.hero.MEDIA[0], **({"title": title} if title else {})),)
        with patch.object(self.hero, "MEDIA", media):
            return self.hero._caption(self.view, self.image, scale, cover)

    def test_alone_it_is_drawn_with_its_measured_bounds(self):
        x, y, w, h = self.caption()
        title = self.hero.MEDIA[0]["title"]
        self.assertEqual((x, w), (124, 0.5 * 22 * len(title)))
        self.assertLessEqual(y, 300 + 30 - 0.3 * 22)
        self.assertGreaterEqual(y + h, 300 + 64 + 12)

    def test_beside_a_card_it_is_drawn(self):
        self.assertIsNotNone(self.caption(cover=(900, 200, 400, 600)))
        self.assertIsNotNone(self.caption(cover=(100, 420, 1280, 400)), "A card above the caption leaves it clear")

    def test_partly_beneath_a_card_it_is_not_drawn(self):
        for cover in ((300, 200, 540, 600), (110, 310, 20, 20), (0, 0, 2000, 2000)):
            with self.subTest(cover=cover):
                self.assertIsNone(self.caption(cover=cover))

    def test_longer_than_its_picture_it_is_not_drawn(self):
        self.assertIsNone(self.caption(title="W" * 200), "A long translation never spills off the picture")
        self.assertIsNone(self.caption(scale=4), "Nor does a large interface scale")

    def test_the_drawn_caption_is_the_measured_one(self):
        paint = SOURCE.split("\ndef _paint(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('plan["caption"] = caption = _caption(view, plan["image"], s, cover)', paint)
        self.assertIn("if caption is not None:", paint)
        self.assertEqual(1, SOURCE.count('iface_(MEDIA[0]["title"]), x + 24 * s, y + 30 * s, 22 * s'))


class CoveredLinkTests(unittest.TestCase):
    """Audit SC-1: at 1280 x 800 the first-run setup card covered "Explore the empty scene", cut by its edge. What a
    card or the welcome covers of the showcase's prompt and link is not drawn, and a hidden link takes no click."""

    def setUp(self):
        from test_native_modal_pass_through import Fresh
        self.hero = Fresh(self).connect_hero

    def test_clear_means_fully_outside_the_cover(self):
        clear = self.hero.clear
        self.assertTrue(clear(10, 10, 100, 20, None))
        self.assertTrue(clear(10, 10, 100, 20, (200, 0, 50, 50)), "beside it")
        self.assertTrue(clear(10, 10, 100, 20, (0, 30, 400, 400)), "below an edge it only touches")
        for cover in ((50, 0, 400, 400), (0, 25, 400, 400), (105, 25, 10, 10)):
            with self.subTest(cover=cover):
                self.assertFalse(clear(10, 10, 100, 20, cover), "partly beneath: not drawn")

    def test_a_covered_link_is_neither_drawn_nor_clicked(self):
        paint = SOURCE.split("\ndef _paint(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("if not clear(*rect, cover):", paint)
        self.assertIn('plan["hits"] = []', paint)
        self.assertLess(paint.index("if not clear(*rect, cover):"), paint.index("view.text(plan[\"link\"]"))
        self.assertIn("clear((region.width - width) / 2", paint, "each prompt line is drawn whole or not at all")

class LifecycleTests(unittest.TestCase):
    def test_it_shows_only_while_an_empty_chat_has_no_connection(self):
        self.assertIn('return not controller.state["messages"] and not ui.connection_available()', SOURCE)

    def test_it_fades_then_releases_everything(self):
        release = SOURCE.split("\ndef _release():", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("draw_handler_remove", release)
        self.assertIn("_state.clear()", release, "Pixels and the GPU texture go with the state")
        tick = SOURCE.split("\ndef _tick():", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("_release()", tick)
        self.assertIn("return 1 / 60", tick, "It redraws on its own only while it fades")

    def test_the_welcome_screen_and_cards_draw_over_it(self):
        draw = SOURCE.split("\ndef _draw():", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("if area is not None and not _yields(area.session_uid):", draw,
                      "Its own handler yields while the welcome or a card is open")
        yields = SOURCE.split("\ndef _yields(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("return intro.is_open() or card_host.shown_on(area_pointer)", yields)
        intro = (ADDON / "intro.py").read_text().split("\ndef _draw():", 1)[1].split("\ndef ", 1)[0]
        self.assertLess(intro.index('connect_hero.paint_beneath(area, region, plan["card"])'),
                        intro.index("welcome_screen.draw("),
                        "The welcome paints the showcase beneath its scrim, so the empty scene never shows")
        cards = (ADDON / "card_host.py").read_text().split("\ndef _draw():", 1)[1].split("\ndef ", 1)[0]
        # The card's rectangle as the showcase (mirrored about the view) lays it out: a card mirrors about itself.
        self.assertLess(cards.index("connect_hero.paint_beneath(area, region, canvas_rtl.region_rect(state.plan.card, "
                                    "region.width))"),
                        cards.index("card_draw.draw("),
                        "A card paints it beneath itself too, whichever of the two opened first")
        modal = SOURCE.split("class ANGELO_OT_connect_hero", 1)[1]
        self.assertIn("if intro.is_open() or", modal)
        self.assertLess(modal.index("if card_host.takes_input("), modal.index("hit = canvas_controls.hit_at("),
                        "A card under it in the handler stack still gets its clicks")

    def test_a_drawing_failure_dismisses_it(self):
        paint = SOURCE.split("\ndef paint_beneath(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("except Exception:", paint)
        self.assertIn("_dismissed = True", paint)
        self.assertIn('_state["fading_since"] = time.monotonic() - FADE_SECONDS', paint)


class InputTests(unittest.TestCase):
    def test_the_chat_counts_it_as_a_canvas_not_a_foreground_tool(self):
        sys.path.insert(0, str(ROOT / "scripts/addons_core"))
        from angelo_agent import input_policy

        class Showcase:
            bl_idname = "angelo.connect_hero"

        class Window:
            modal_operators = (Showcase(),)

        self.assertFalse(input_policy.interaction_active(Window()), "Otherwise the connect options stop responding")

    def test_shortcuts_timers_and_the_chats_focus_keys_pass_through(self):
        modal = SOURCE.split("class ANGELO_OT_connect_hero", 1)[1]
        self.assertIn("if event.type in WINDOW_EVENTS or event.ctrl or event.oskey or function_key:", modal)
        self.assertIn("if event.type in CHAT_FOCUS_KEYS and _chat_has_focus():", modal)
        self.assertIn('CHAT_FOCUS_KEYS = frozenset({"TAB", "RET", "NUMPAD_ENTER", "SPACE", "ESC"})', SOURCE)
        self.assertIn('"TIMER"', SOURCE.split("WINDOW_EVENTS = ", 1)[1].split(")", 1)[0])

    def test_automation_turns_it_off(self):
        self.assertIn('product_env.flag("DISABLE_HERO")', SOURCE)
        runner = (Path(__file__).resolve().parent / "run_native_suites.py").read_text()
        self.assertIn('ANGELO_DISABLE_HERO="1"', runner)


if __name__ == "__main__":
    unittest.main()
