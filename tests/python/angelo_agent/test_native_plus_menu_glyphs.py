# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every + menu destination draws a glyph of its own, never the placeholder dot (``chat_add_menu.draw_glyph``).

2.2.0 regression this pins: Splats to mesh, Collision hulls, Check a rig for a game engine, Shape Cut and UV Layout (all
2.1.0) drew the fallback dot because ``draw_glyph`` had no case for their glyph names, and Retopology and the Model
group borrowed the base meshes' head and shoulders. The class: a destination whose glyph name ``draw_glyph`` does not
draw. Checked for every feature the add-on's modules register (``plus_menu_features``, read from their source) and
``chat_destinations``' own, and for every row a group shows: each glyph is drawn with a recording view and must differ
from the placeholder, and features do not share a glyph unless they are the same kind of thing (``SHARED``). No
Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import chat_add_menu, chat_add_nav, chat_destinations as cd, plus_glyphs, ui_tokens  # noqa: E402
from plus_menu_features import shipped_features  # noqa: E402

# Glyphs several destinations may share whole: none. A family shares a motif (the Rig rows a smaller figure, the Video
# rows a film frame or camera), each row with its own mark (2.2.0 audit PM-5).
SHARED = frozenset()


class Recorder:
    """A drawing view that records calls instead of drawing (``card_view.View``'s primitives)."""

    def __init__(self):
        self.calls = []

    def shape(self, *args):
        self.calls.append(("shape",) + tuple(round(a, 3) if isinstance(a, float) else a for a in args[:4]))

    def stroke(self, *args):
        self.calls.append(("stroke",) + tuple(round(a, 3) for a in args[:4]))

    def icon(self, *args):
        self.calls.append(("icon", args[0]))

    def text(self, *args, **kwargs):
        self.calls.append(("text", args[0]))

    def measure(self, value, *args, **kwargs):
        return 7.0 * len(value)


def drawn(glyph):
    view = Recorder()
    chat_add_menu.draw_glyph(view, glyph, 0, 0)
    return view.calls


class Painter(Recorder):
    """Records each shape and stroke with its colour, as ``qa_plus_menu.recorded_shapes`` does in the app."""

    def shape(self, x, y, w, h, color, radius=0):
        if w > 0 and h > 0:
            self.calls.append(("shape", (x, y, w, h), tuple(color), radius))

    def stroke(self, x1, y1, x2, y2, color, thickness=1.2, *args):
        if (x1, y1) != (x2, y2):
            self.calls.append(("stroke", (x1, y1, x2, y2, max(1, thickness)), tuple(color)))

    def icon(self, *args):   # A font glyph, not a shape: qa's rule is for shapes and strokes.
        pass

    def text(self, *args, **kwargs):
        pass


def drawn_small(glyph):
    view = Recorder()
    return view.calls if plus_glyphs.small(view, glyph, 0, 0, ui_tokens.MENU) else None


def placements():
    """``{feature id: placement}`` of the top level's destinations: bar, grid or footer."""
    found = {feature.id: getattr(feature, "placement", "grid") or "grid" for feature in shipped_features()}
    for feature in cd.features():
        found.setdefault(feature.id, getattr(feature, "placement", "grid") or "grid")
    return found


def destinations():
    """``{feature id: glyph}`` of every feature and every row a group shows."""
    found = {feature.id: feature.glyph for feature in shipped_features()}
    for feature in cd.features():
        found.setdefault(feature.id, feature.glyph)
    return found


class GlyphTests(unittest.TestCase):
    PLACEHOLDER = None

    @classmethod
    def setUpClass(cls):
        cls.PLACEHOLDER = drawn("a glyph no destination has")

    def test_the_placeholder_is_recognised(self):
        self.assertEqual(drawn("dot"), self.PLACEHOLDER)

    def test_no_destination_draws_the_placeholder(self):
        missing = sorted("%s (%s)" % (fid, glyph) for fid, glyph in destinations().items()
                         if drawn(glyph) == self.PLACEHOLDER)
        self.assertEqual(missing, [], "draw these glyphs in chat_add_menu.draw_glyph")

    def test_every_glyph_is_read(self):
        unread = sorted(fid for fid, glyph in destinations().items() if glyph.startswith("?"))
        self.assertEqual(unread, [], "plus_menu_features could not read these glyphs")

    def test_glyphs_are_not_borrowed(self):
        """A group's own title can bring all of its members into the same results list."""
        by_glyph = {}
        for fid, glyph in destinations().items():
            by_glyph.setdefault(glyph, set()).add(fid)
        borrowed = {}
        for glyph, ids in by_glyph.items():
            if len(ids) < 2 or glyph in SHARED:
                continue
            borrowed[glyph] = sorted(ids)
        self.assertEqual(borrowed, {}, "give each its own glyph, or list a deliberate family in SHARED")

    def test_search_shows_groups_and_their_members_with_distinct_glyphs(self):
        features = {feature.id: feature for feature in shipped_features()}
        features.update({feature.id: feature for feature in cd.features()})
        states = {app: ("found", None) for app in cd.CONNECTED_APPS}
        with mock.patch.object(cd, "_features", features), mock.patch.object(cd, "_app_states", return_value=states), \
                mock.patch.object(cd, "_team_sign_in_label", return_value=cd.TEAM_SIGN_IN):
            for group_id in (cd.RENDER_GROUP, cd.MODEL_GROUP, cd.INSPECT_GROUP, cd.RIG_GROUP, "apps_settings"):
                group = features[group_id]
                with self.subTest(group=group_id):
                    found = chat_add_nav.search(group.title, (), "", False, chat_add_menu._shown)
                    heading = next(row for row in found if row["value"] == group_id)
                    children = {row["value"] for row in cd.group_rows(group_id)}
                    members = [row for row in found if row["value"] in children]
                    self.assertEqual({row["value"] for row in members}, children)
                    for row in members:
                        self.assertNotEqual(drawn(row["glyph"]), drawn(heading["glyph"]), row["value"])

    def test_top_level_rows_differ(self):
        """2.2.0 audit PM-5/PM-6: Media Studio, Photo to 3D model… and Workflows drew one framed spark, Web export and
        Live browser preview one globe, and the footer's four links one speech bubble. On the top level every
        destination has a glyph of its own (a family may share a motif, never the whole glyph)."""
        glyphs = destinations()
        shown = {fid: glyphs[fid] for fid in cd.TOP_LEVEL if fid in glyphs}
        self.assertGreater(len(shown), 20)
        by_drawing = {}
        for fid, glyph in sorted(shown.items()):
            by_drawing.setdefault(tuple(drawn(glyph)), []).append(fid)
        self.assertEqual([ids for ids in by_drawing.values() if len(ids) > 1], [])

    def test_bar_and_footer_destinations_have_marks_of_their_own(self):
        """2.2.0 audit PM-6/PM-8: the bar drew a plain + for every button but Goal and Plan first (two identical +
        beside the search field), and the footer a speech bubble for every link but Learn. Each bar button and footer
        link draws its own small mark (``plus_glyphs.small``), none the same as another's."""
        glyphs, where = destinations(), placements()
        small = {fid: glyphs[fid] for fid in cd.TOP_LEVEL if where.get(fid) in {"bar", "footer"} and fid in glyphs}
        self.assertGreaterEqual(len(small), 8)
        small["more"] = "more"   # The footer's links folded into one (chat_add_layout.fit).
        missing = sorted(fid for fid, glyph in small.items() if drawn_small(glyph) is None)
        self.assertEqual(missing, [], "give these a mark in plus_glyphs.small")
        by_drawing = {}
        for fid, glyph in sorted(small.items()):
            by_drawing.setdefault(tuple(drawn_small(glyph)), []).append(fid)
        self.assertEqual([ids for ids in by_drawing.values() if len(ids) > 1], [])
        self.assertIsNone(drawn_small("a glyph no destination has"), "no shared stand-in")

    def test_rows_on_one_group_page_differ(self):
        """A group's page shows its rows together: each its own glyph (2.2.0: six Rig rows drew one figure, the three
        Video rows one film frame, Apps and settings' rows one plug and two placeholder dots)."""
        glyphs = destinations()
        pages = {}
        for member, group in cd.PARENTS.items():
            if member in glyphs:
                pages.setdefault(group, []).append(member)
        self.assertGreaterEqual(len(pages), 4)
        for group, members in sorted(pages.items()):
            by_drawing = {}
            for fid in sorted(members):
                by_drawing.setdefault(tuple(drawn(glyphs[fid])), []).append(fid)
            with self.subTest(group=group):
                self.assertEqual([ids for ids in by_drawing.values() if len(ids) > 1], [])
                self.assertEqual([fid for fid in members if drawn(glyphs[fid]) == self.PLACEHOLDER], [])

    def test_apps_and_settings_rows_differ(self):
        """The Connect rows are one kind (each named by its app) and share the plug; every other row has its own."""
        offered = cd._team_sign_in_label
        cd._team_sign_in_label = lambda: cd.TEAM_SIGN_IN
        try:
            rows = cd._apps_settings_rows(None, "", platform="linux",
                                          states={app: ("found", None) for app in cd.CONNECTED_APPS})
        finally:
            cd._team_sign_in_label = offered
        own = {row["value"]: row["glyph"] for row in rows if not row["value"].startswith("connect_")}
        self.assertIn("team_sign_in", own)
        self.assertEqual(sorted(value for value, glyph in own.items() if drawn(glyph) == self.PLACEHOLDER), [])
        by_drawing = {}
        for value, glyph in sorted(own.items()):
            by_drawing.setdefault(tuple(drawn(glyph)), []).append(value)
        by_drawing.setdefault(tuple(drawn("apps")), []).append("connect_*")
        self.assertEqual([ids for ids in by_drawing.values() if len(ids) > 1], [])

    def test_no_glyph_draws_an_invisible_mark(self):
        """The audit suite's rule (``qa_plus_menu.invisible``) on every glyph at both sizes, without the app: a cut-out
        must lie on a mark, never on the tile (2.2.0: Shape Cut's bite lay half on the tile, and the snapshot clock's
        opening was a cut box over it; test_blender_plus_menu_audit failed in every language)."""
        import qa_plus_menu
        names = set(destinations().values()) | set(plus_glyphs.DRAWINGS) | {"more", "learn", "feedback", "attach"}
        for glyph in sorted(names):
            tile = Painter()
            chat_add_menu.draw_glyph(tile, glyph, 0, 0)
            with self.subTest(glyph=glyph, size="tile"):
                self.assertEqual(qa_plus_menu.invisible(tile.calls, ui_tokens.MENU), [])
            for paper in (ui_tokens.MENU, ui_tokens.HIGHLIGHT):
                mark = Painter()
                if plus_glyphs.small(mark, glyph, 0, 0, paper):
                    with self.subTest(glyph=glyph, size="small"):
                        self.assertEqual(qa_plus_menu.invisible(mark.calls, paper), [])

    def test_glyphs_differ_from_each_other(self):
        seen = {}
        for glyph in sorted(set(destinations().values())):
            calls = tuple(drawn(glyph))
            self.assertNotIn(calls, seen, "%s draws the same as %s" % (glyph, seen.get(calls)))
            seen[calls] = glyph


if __name__ == "__main__":
    unittest.main()
