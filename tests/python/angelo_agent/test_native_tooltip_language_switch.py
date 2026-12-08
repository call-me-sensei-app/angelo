# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Language and scale dismiss tooltips. Font file reloads keep them and invalidate text wraps."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "source/blender/windowmanager/intern/wm_event_system.cc"


def notifier_loop():
    text = SOURCE.read_text(encoding="utf-8")
    start = text.index("void wm_event_do_notifiers(bContext *C)")
    return text[start:text.index("\n}\n", start)]


class TooltipLanguageSwitchTests(unittest.TestCase):
    def test_a_language_or_scale_change_clears_the_open_tooltip(self):
        body = notifier_loop()
        branch = re.search(r"if \(note->category == NC_UI &&\s*"
                           r"\(note->data == ND_UI_LANG \|\|\s*"
                           r"\(note->data == ND_UI_FONT && note->subtype != NS_UI_FONT_RELOAD\)\)[^{]*\{\s*"
                           r"WM_tooltip_clear\(C, &win\);", body)
        self.assertIsNotNone(branch, "Only the font reload subtype bypasses the language and scale clear")
        # For a change sent to every window (no window) as well as to this one.
        self.assertIn("ELEM(note->window, nullptr, &win)", body[branch.start():branch.end()])

    def test_reloading_the_font_notifies_all_regions_to_invalidate_text_wrap(self):
        text = (ROOT / "source/blender/makesrna/intern/rna_userdef.cc").read_text(encoding="utf-8")
        reload_font = text.split("static void rna_userdef_font_update(", 1)[1].split("\n}\n", 1)[0]
        self.assertLess(reload_font.index("ui::update_text_styles();"),
                        reload_font.index("WM_main_add_notifier(NC_UI | ND_UI_FONT | NS_UI_FONT_RELOAD, nullptr);"))
        for prop in ("font_path_ui", "font_path_ui_mono"):
            font_path = text.split(f'RNA_def_property(srna, "{prop}"', 1)[1].split("\n\n", 1)[0]
            self.assertIn('RNA_def_property_update(prop, NC_WINDOW, "rna_userdef_font_update")', font_path)
        area = (ROOT / "source/blender/editors/screen/area.cc").read_text(encoding="utf-8")
        listen = area.split("void ED_region_do_listen(", 1)[1].split("\n}\n", 1)[0]
        self.assertRegex(listen, r"if \(notifier->data == ND_UI_FONT\)\s*\{\s*"
                                 r"ui::invalidate_text_wrap_cache\(\*region\);")

    def test_font_revision_advances_before_notifying_the_regions(self):
        body = notifier_loop().split("wm->runtime->notifier_queue_set.remove_contained(note);", 1)[1]
        dispatch = body[:body.index("for (wmWindow &win : wm->windows)")]
        self.assertRegex(
            dispatch,
            r"(?:if \(note->category == NC_UI && note->data == ND_UI_FONT && "
            r"note->subtype == NS_UI_FONT_RELOAD\)|"
            r"const bool font_notifier = \(note->category == NC_UI && note->data == ND_UI_FONT\);\s*"
            r"if \(font_notifier && note->subtype == NS_UI_FONT_RELOAD\)) \{\s*WM_tooltip_font_reloaded\(\);")


if __name__ == "__main__":
    unittest.main()
