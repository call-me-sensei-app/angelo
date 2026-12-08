# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Art card without Blender (``pixel_art_card``): the compose card's controls in plain words (the pixel
size as pixels per metre and centimetres, the palette's Automatic choice, colours greyed while a palette brings its
own, the UVs behind a disclosure), Make Pixel Art handing the set-up its spec, a refusal staying on the card in its
template, the result in the corner (thumbnail, swatches, Export, Paint, Done) that keeps the mesh and Angelo's
overlays in view (compact when the full card would hide the mesh), Return and Escape, and layouts that fit small
regions with no overlapping controls. Contract: doc/angelo/pixel_art.rst, "By hand".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import card_kit as kit, pixel_art_card as pac  # noqa: E402
from test_native_scatter_card import VIEW, Host, hits, overlap, texts as _texts  # noqa: E402


def texts(plan):
    """The card's words with wrapped lines joined: what a person reads."""
    return " ".join(_texts(plan).split())

RECEIPT = {"object": "Crate", "size": [64, 64], "colours_used": 12, "palette": ["#%02x%02x%02x" % (i, i, i)
                                                                                 for i in range(0, 240, 15)],
           "density_px_per_m": {"mean": 31.8}}


class Actions:
    def __init__(self, refusal=None):
        self.refusal, self.specs, self.painted, self.exported = refusal, [], 0, 0

    def run(self, spec):
        self.specs.append(spec)
        if self.refusal is not None:
            raise self.refusal
        return dict(RECEIPT)

    def check(self):
        if getattr(self, "paint_refusal", None) is not None:
            raise self.paint_refusal

    def paint(self):
        self.painted += 1

    def export(self):
        self.exported += 1

    def painter(self, receipt):
        return lambda rect, opacity: None


class Refused(ValueError):
    template, fields = "{name} has no UV map to keep: choose Smart Project or From Seams", {"name": "Crate"}


class Seen(Actions):
    """Actions whose 3D view shows the mesh at ``target`` with Angelo's overlays ``clear`` (``card_keep_clear``)."""

    def __init__(self, target, clear=()):
        super().__init__()
        self.target, self.clear = target, tuple(clear)

    def screen(self):
        return (self.clear, self.target, (0, 0, 0))


def wells(plan):
    """The rects of the result's texture (its well, a card item: ``pixel_art_well``)."""
    return [op[2] for op in plan.ops if op[0] == "kit" and op[1] == "pixel_art_well"]


def clipped_wells(plan):
    """Each ``pixel_art_well`` rect intersected with any enclosing ``clip`` op (what GPU scissor actually draws)."""
    clips, out = [], []
    for op in plan.ops:
        if op[0] == "clip":
            clips.append(op[1])
        elif op[0] == "unclip" and clips:
            clips.pop()
        elif op[0] == "kit" and op[1] == "pixel_art_well":
            x0, y0, w, h = op[2]
            x1, y1 = x0 + w, y0 + h
            for cx, cy, cw, ch in clips:
                x0, y0 = max(x0, cx), max(y0, cy)
                x1, y1 = min(x1, cx + cw), min(y1, cy + ch)
            out.append((x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0)))
    return out


def card(actions=None, palettes=("Rock",), name="Crate"):
    return pac.PixelArtCard(name, palettes, actions or Actions())


class CardTests(unittest.TestCase):
    def layout(self, card, region=(1200, 900), scale=1.0, overlay=()):
        plan = card.layout(VIEW, region[0], region[1], scale, kit.UiState())
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x + w, region[0] + 1e-6)
        self.assertGreaterEqual(y, -1e-6)
        rects = [rect for rect, name, _value in plan.hits if name not in overlay]
        for index, first in enumerate(rects):
            for second in rects[index + 1:]:
                self.assertFalse(overlap(first, second), (first, second))
        return plan

    def test_pixel_size_is_in_words_people_use(self):
        self.assertEqual([pac.pixel_cm(n) for n in pac.SIZES], ["12.5", "6.2", "3.1", "1.6", "0.8"])
        c = card()
        plan = self.layout(c)
        words = texts(plan)
        self.assertIn("Pixel size", words)
        # Steps named by a pixel's size, coarse to fine (2.2.0 UI/UX audit PX-8).
        sizes = next(op[3] for op in plan.ops
                     if op[0] == "kit" and op[1] == "segmented" and op[3]["action"] == "density")
        self.assertEqual([label for _value, label in sizes["segments"]],
                         ["12.5 cm", "6.2 cm", "3.1 cm", "1.6 cm", "0.8 cm"])
        self.assertIn("32 pixels per metre: one pixel is 3.1 cm on the model", words)
        self.assertNotIn("Texel", words)
        self.assertEqual(sorted(v for v, _ in hits(plan, "density")), sorted(pac.SIZES))
        c.act("density", 64, Host())
        self.assertIn("64 pixels per metre: one pixel is 1.6 cm", texts(self.layout(c)))

    def test_the_palette_starts_automatic_and_a_palette_brings_its_colours(self):
        c = card()
        plan = self.layout(c)
        selects = [op for op in plan.ops if op[0] == "kit" and op[1] == "select"]
        self.assertEqual(selects[0][3]["text"], "Automatic from the Current Look")
        self.assertEqual(len(hits(plan, "colours")), len(pac.COLOURS))
        c.act("palette_open", None, Host())
        open_plan = self.layout(c, overlay={"palette_pick"})
        self.assertEqual([v for v, _ in hits(open_plan, "palette_pick")], ["", "Rock"])
        c.act("palette_pick", "Rock", Host())
        plan = self.layout(c)
        self.assertEqual(hits(plan, "colours"), [])   # Greyed: the palette's own colours.
        self.assertIn("The palette brings its own colors", texts(plan))

    def test_escape_closes_an_open_list_before_the_card(self):
        c, host = card(), Host()
        c.act("palette_open", None, host)
        c.act(c.cancel_action, None, host)
        self.assertFalse(c.palette_open)
        self.assertIsNone(host.closed)
        c.act(c.cancel_action, None, host)
        self.assertEqual(host.closed, "done")

    def test_uvs_open_behind_a_disclosure(self):
        c = card()
        self.assertEqual(hits(self.layout(c), "snap"), [])
        c.act("uvs", None, Host())
        plan = self.layout(c)
        self.assertEqual(sorted(v for v, _ in hits(plan, "snap")), ["CORNERS", "ISLANDS", "NONE"])
        c.act("unwrap_open", None, Host())
        c.act("unwrap_pick", "SEAMS", Host())
        self.assertEqual(c.spec["unwrap"], "SEAMS")

    def test_make_runs_the_set_up_then_shows_the_result_in_the_corner(self):
        actions = Actions()
        c = card(actions)
        self.assertTrue(c.modal)
        self.assertEqual(c.default_action, "make")
        c.act("colours", 16, Host())
        c.act("start_painting", None, Host())   # Off: the card does not start painting.
        c.act("make", None, Host())
        self.assertEqual(actions.specs[-1]["colours"], 16)
        self.assertEqual((c.phase, c.modal, c.default_action, actions.painted), ("done", False, "done", 0))
        plan = self.layout(c)
        words = texts(plan)
        self.assertIn("Pixel art on Crate", words)
        self.assertIn("64 x 64 pixels, 12 of 16 colors, 32 pixels per metre", words)
        self.assertEqual(len(wells(plan)), 1)   # The texture, texel for texel.
        x, y, w, h = plan.card
        self.assertGreater(x, 1200 / 2)   # The corner: the model stays in view.
        self.assertEqual(sorted(name for _, name, _ in plan.hits), ["collapse", "done", "done", "export", "paint"])
        c.act("export", None, Host())
        host = Host()
        c.act("paint", None, host)
        self.assertEqual((actions.exported, actions.painted, host.closed), (1, 1, "done"))

    def test_paint_refused_before_the_card_closes(self):
        """W-20 review r5 SHOULD: a deleted launch layer is said on the card, which stays open; nothing paints."""
        from angelo_agent import launch_view, uv_layout_refusals
        actions = Actions()
        c = card(actions)
        c.act("make", None, Host())
        actions.paint_refusal = uv_layout_refusals.Refusal(launch_view.LAYER_GONE)
        host = Host()
        c.act("paint", None, host)
        self.assertEqual((actions.painted, host.closed, c.error), (0, None, (launch_view.LAYER_GONE, {})))

    def test_start_painting_is_on_by_default(self):
        """Make carries Start Painting into its own Undo step (CardActions.run enters Texture Paint before the push,
        review r2bc M2): the card asks for it in the spec and never paints again after."""
        actions = Actions()
        c = card(actions)
        c.act("make", None, Host())
        self.assertIs(actions.specs[-1]["start_painting"], True)
        self.assertEqual(actions.painted, 0)

    def test_a_refusal_stays_on_the_card(self):
        c = card(Actions(Refused()))
        c.act("make", None, Host())
        self.assertEqual(c.phase, "compose")
        plan = self.layout(c)
        self.assertIn("Crate has no UV map to keep", texts(plan))
        self.assertTrue(hits(plan, "make"))   # Try again with another choice.

    def test_uv_layout_plural_refusal_is_drawn(self):
        from angelo_agent import uv_layout_refusals as refusals
        failure = refusals.Refusal(refusals.TOO_WIDE, count=2, density="512", span="2.5")
        c = card(Actions(failure))
        c.act("make", None, Host())
        self.assertIn("2 islands are wider than a tile", texts(self.layout(c)))

    def test_preview_painter_receives_card_opacity(self):
        observed = []
        view = SimpleNamespace(shape=lambda *args: None, _alpha=0.4)
        pac._well(view, (0, 0, 88, 88), 1, None, lambda rect, opacity: observed.append((rect, opacity)))
        self.assertEqual(observed, [((4, 4, 80, 80), 0.4)])

    def test_compact_result_reflows_from_the_room_it_has(self):
        c = card()
        c.act("make", None, Host())
        for width in (540, 600, 760):
            b = c._done(VIEW, 4.0, width, kit.UiState(), compact=True)
            well = next(item for item in b.items if item[:2] == ("kit", "pixel_art_well"))
            facts = next(item for item in b.items if item[0] == "text" and item[1].startswith("64"))
            self.assertLessEqual(well[2] + well[4], b.width - b.pad)
            self.assertLess(facts[2], b.width - b.pad)
            self.assertTrue(facts[2] >= well[2] + well[4] or facts[3] >= well[3] + well[5])

    def test_without_a_mesh_it_says_how_to_start(self):
        c = card(name=None)
        plan = self.layout(c)
        self.assertIn("Select a mesh", texts(plan))
        self.assertEqual(hits(plan, "make"), [])
        self.assertEqual(c.default_action, "cancel")

    def test_both_cards_stay_above_the_asset_shelf(self):
        """Texture Paint's brush shelf (and Director's shelf header) covers the 3D view's bottom: nothing under it."""
        for region in ((663, 671), (1037, 971)):
            c, ui = card(), kit.UiState(bottom_inset=96.0)
            for _ in range(2):
                plan = c.layout(VIEW, region[0], region[1], 1.0, ui)
                self.assertGreaterEqual(plan.card[1], 96.0 - 1e-6, (region, c.phase))
                self.assertTrue(all(rect[1] >= 96.0 - 1e-6 for rect, _a, _v in plan.hits), (region, c.phase))
                c.act("make", None, Host())

    def test_the_result_keeps_the_mesh_and_the_pills_in_view(self):
        """2.2.0 UI/UX audit PX-7: at 1024 x 700 (a 663 x 580 3D view beside the chat, Texture Paint's shelf under
        it) the result card sat over the crate it had just converted and over the Generation Flows pill."""
        from angelo_agent import card_keep_clear as keep
        pills = ((10, 106, 128, 30), (148, 106, 160, 30))
        for region, target in (((663, 580), (280, 250, 104, 96)), ((663, 580), (220, 160, 220, 200)),
                               ((1400, 900), (600, 350, 200, 200)), ((663, 580), None)):
            c = card(Seen(target, pills))
            c.act("make", None, Host())
            c.version()
            plan = c.layout(VIEW, region[0], region[1], 1.0, kit.UiState(bottom_inset=96.0))
            for pill in pills:
                self.assertFalse(overlap(plan.card, pill), (region, target, pill))
            self.assertGreaterEqual(plan.card[1], 96.0 - 1e-6)
            share = keep.covered(plan.card, target)
            if target and target[2] * target[3] < 0.15 * region[0] * region[1]:
                self.assertLessEqual(share, keep.COVER_LIMIT, (region, target, plan.card))
            self.assertEqual(len(wells(plan)), 1)
            self.assertEqual(sorted(name for _, name, _ in plan.hits), ["collapse", "done", "done", "export", "paint"])

    def test_a_compact_result_only_when_the_full_card_would_hide_the_mesh(self):
        c = card(Seen((600, 350, 200, 200)))
        c.act("make", None, Host())
        c.version()
        wide = c.layout(VIEW, 1400, 900, 1.0, kit.UiState())
        c.screen = ((), (280, 250, 104, 96), (0, 0, 0))
        narrow = c.layout(VIEW, 663, 580, 1.0, kit.UiState(bottom_inset=96.0))
        self.assertLess(narrow.card[2], wide.card[2])
        self.assertLess(narrow.card[3], wide.card[3])
        self.assertIn("64 x 64 pixels", texts(narrow))

    def test_when_no_corner_leaves_the_mesh_in_view_the_card_opens_folded(self):
        """A view about as small as the card (a large Resolution Scale, a small window) with the mesh in its middle:
        every corner of both layouts hides all of it, so the card opens folded to its title bar, which says what it
        holds and opens it with a click; opened, it is compact (the smaller card shows more of the view), and the
        person's choice stands as the view changes (card_fold, CK-1; 2.2.0 card GUI suite at 2x)."""
        from angelo_agent import card_keep_clear as keep
        c = card(Seen((190, 190, 40, 40)))
        c.act("make", None, Host())
        c.version()
        plan = c.layout(VIEW, 420, 420, 1.0, kit.UiState())
        self.assertTrue(c.fold.folded)
        self.assertEqual(wells(plan), [])
        self.assertIn("Pixel Art \u00b7 Crate", texts(plan))
        self.assertLessEqual(keep.covered(plan.card, (190, 190, 40, 40)), keep.COVER_LIMIT)
        self.assertEqual(sorted(name for _, name, _ in plan.hits), ["collapse", "done", "expand"])
        c.act("expand", None, Host())
        plan = c.layout(VIEW, 420, 420, 1.0, kit.UiState())
        self.assertFalse(c.fold.folded)
        self.assertEqual(len(wells(plan)), 1)
        self.assertLess(plan.card[2], pac.CORNER_WIDTH)   # Compact.
        c.screen = ((), (60, 60, 40, 40), (0, 0, 0))   # The view orbits: the person's choice stands.
        c.layout(VIEW, 420, 420, 1.0, kit.UiState())
        self.assertFalse(c.fold.folded)
        c.act("make", None, Host())   # A new result opens by the rule again.
        c.screen = ((), (190, 190, 40, 40), (0, 0, 0))
        c.layout(VIEW, 420, 420, 1.0, kit.UiState())
        self.assertTrue(c.fold.folded)

    def test_the_heading_stays_when_the_card_scrolls(self):
        """The kit scrolls a card taller than its view below its heading (card_kit_fit.auto_scroll): the Pixel Art
        card draws its own heading (icon, title, subtitle), so it marks where that heading ends."""
        c = card()
        b = c._compose(VIEW, 1.0, 1200, kit.UiState())
        self.assertIsNotNone(b.header_bottom)
        self.assertLess(b.header_bottom, 120)
        c.act("make", None, Host())
        self.assertIsNotNone(c._done(VIEW, 1.0, 1200, kit.UiState()).header_bottom)

    def test_the_texture_scrolls_with_its_rows(self):
        """The texture is an item of the card (``pixel_art_well``), so when the card scrolls below its heading it moves
        with the facts beside or under it and is clipped with them, never left in place over Export and Paint (the
        break-it review of v8, SHOULD-2). For every region, scale and scroll offset: one texture, no control under
        it, and it moves exactly as the facts do."""
        for region in ((560, 520), (663, 671), (700, 600), (1024, 700)):
            for scale in (1.0, 1.25, 2.0):
                c = card()
                c.act("make", None, Host())
                first = None
                for offset in (0.0, 40.0, 400.0, 4000.0):
                    plan = c.layout(VIEW, region[0], region[1], scale, kit.UiState(scroll={"card": offset}))
                    well = wells(plan)
                    drawn = clipped_wells(plan)
                    self.assertEqual(len(well), 1, (region, scale))
                    for rect, name, _value in plan.hits:
                        if drawn[0][2] > 0 and drawn[0][3] > 0:
                            self.assertFalse(overlap(rect, drawn[0]), (region, scale, offset, name))
                    facts = next(op for op in plan.ops if op[0] == "text" and "64 x 64" in op[1])
                    first = first or (well[0][1], facts[3])
                    self.assertAlmostEqual(well[0][1] - first[0], facts[3] - first[1], places=3,
                                           msg=(region, scale, offset))

    def test_the_compose_card_stands_beside_the_mesh_when_there_is_room(self):
        from angelo_agent import card_keep_clear as keep
        c = card(Seen((640, 380, 120, 120)))
        c.version()
        plan = c.layout(VIEW, 1400, 900, 1.0, kit.UiState())
        self.assertEqual(keep.covered(plan.card, (640, 380, 120, 120)), 0.0)
        c = card(Seen(None))
        c.version()
        plan = c.layout(VIEW, 1400, 900, 1.0, kit.UiState())
        self.assertAlmostEqual(plan.card[0] + plan.card[2] / 2, 700, delta=1)   # Nothing to clear: centred.

    def test_small_regions_and_scales_fit(self):
        for region in ((560, 520), (700, 600), (1024, 700)):
            for scale in (1.0, 1.25, 2.0):
                c = card()
                c.uvs_open = True
                self.layout(c, region, scale)
                c.act("make", None, Host())
                self.layout(c, region, scale)


class StartPaintingTool(unittest.TestCase):
    def test_start_painting_selects_the_pixel_pencil_tool(self):
        """start_painting (pixel_art_history) names the Pencil's tool by id: it must be the tool pixel_art_ui
        declares (read statically: both modules need bpy)."""
        import ast
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        tool = next(node for node in ast.walk(ast.parse((addon / "pixel_art_ui.py").read_text(encoding="utf-8")))
                    if isinstance(node, ast.ClassDef) and node.name == "ANGELO_TL_pixel_pencil")
        declared = next(item.value.value for item in tool.body if isinstance(item, ast.Assign)
                        and getattr(item.targets[0], "id", None) == "bl_idname")
        named = next(node.value.value for node in ast.parse((addon / "pixel_art_history.py").read_text(
            encoding="utf-8")).body if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None)
            == "PENCIL_TOOL")
        self.assertEqual(named, declared)


class CardActionsRedrawScanTests(unittest.TestCase):
    """Redraws read the held object directly without scanning ``scene.objects`` (review-ag1-0132 MUST)."""

    def test_redraw_does_not_scan_scene_objects_and_actions_keep_membership_check(self):
        from contextlib import ExitStack
        import types
        from unittest import mock
        import angelo_agent
        import card_gallery
        from suite_isolation import next_session_uid

        class CountingObjects:
            def __init__(self, items):
                self._items = list(items)
                self._by_name = {o.name: o for o in self._items}
                self.iterations = 0
                self.items_visited = 0

            def __iter__(self):
                self.iterations += 1
                for item in self._items:
                    self.items_visited += 1
                    yield item

            def get(self, name, default=None):
                return self._by_name.get(name, default)

            def remove(self, item):
                self._items.remove(item)
                self._by_name.pop(item.name, None)

        def stub_module(name, **attrs):
            mod = types.ModuleType(name)
            for key, value in attrs.items():
                setattr(mod, key, value)
            return mod

        with ExitStack() as stack:
            before_sys = set(sys.modules)
            before_attrs = {k: v for k, v in vars(angelo_agent).items() if isinstance(v, types.ModuleType)}

            def restore_imports():
                for key in list(sys.modules):
                    if key not in before_sys:
                        sys.modules.pop(key, None)
                for key, value in list(vars(angelo_agent).items()):
                    if isinstance(value, types.ModuleType) and before_attrs.get(key) is not value:
                        if key in before_attrs:
                            setattr(angelo_agent, key, before_attrs[key])
                        else:
                            delattr(angelo_agent, key)
            stack.callback(restore_imports)

            stubs = {
                "bmesh": stub_module("bmesh"),
                "mathutils": stub_module("mathutils", Color=type("Color", (), {}), Vector=type("Vector", (), {})),
                "mathutils.bvhtree": stub_module("mathutils.bvhtree", BVHTree=type("BVHTree", (), {})),
                "mathutils.interpolate": stub_module("mathutils.interpolate", poly_3d_calc=lambda *a, **k: None),
                "gpu_extras": stub_module("gpu_extras"),
                "gpu_extras.batch": stub_module("gpu_extras.batch", batch_for_shader=lambda *a, **k: None),
                "bpy_extras": stub_module("bpy_extras", uv_inspect=SimpleNamespace(), view3d_utils=SimpleNamespace()),
                "angelo_agent.pixel_art_export": stub_module(
                    "angelo_agent.pixel_art_export",
                    ANGELO_OT_pixel_art_export=type("ANGELO_OT_pixel_art_export", (),
                                                    {"bl_idname": "angelo.pixel_art_export"})),
            }
            for key, mod in stubs.items():
                sys.modules.setdefault(key, mod)
            pui = card_gallery._blender(stack, "pixel_art_ui")
            from angelo_agent import card_keep_clear, card_scene

            class FakeObject(pui.bpy.types.Object):
                def __init__(self, name):
                    self.name = name
                    self.type = "MESH"
                    self.session_uid = next_session_uid()

            target = FakeObject("Crate")
            clutter = [FakeObject("Prop_%d" % i) for i in range(199)]
            scene_objects = CountingObjects([target, *clutter])
            layer_objects = CountingObjects([target, *clutter])
            data_objects = CountingObjects([target, *clutter])
            layer_a = SimpleNamespace(name="ViewLayer", objects=layer_objects)
            scene_a = SimpleNamespace(name="SceneA", session_uid=next_session_uid(),
                                      objects=scene_objects, view_layers=[layer_a])
            layer_a.id_data = scene_a
            scene_b = SimpleNamespace(name="SceneB", session_uid=next_session_uid(),
                                      objects=CountingObjects([]), view_layers=[])

            pui.bpy.data.objects = data_objects
            pui.bpy.data.scenes = [scene_a, scene_b]
            pui.bpy.context.scene = scene_a
            pui.bpy.context.view_layer = layer_a

            scope = card_scene.Scope(scene_a, layer_a)
            actions = pui.CardActions(target, scope)
            c = pac.PixelArtCard(target.name, [], actions)

            seen_args = []
            shown_results = []

            def fake_view_screen(items):
                seen_args.append(tuple(items))
                live = [item for item in items if item is not None
                        and not isinstance(item, str)
                        and card_keep_clear._shows(pui.bpy.context.view_layer, item)]
                shown_results.append(live)
                return ((), (100, 100, 80, 80), (0, 0, 0)) if live else ((), None, (0, 0, 0))

            with mock.patch.object(card_keep_clear, "view_screen", side_effect=fake_view_screen):
                c.version()   # First draw.
                after_first = (scene_objects.iterations, scene_objects.items_visited)
                for _ in range(5):   # Subsequent redraws (orbit / paint).
                    c.version()
                redraw_iters = scene_objects.iterations - after_first[0]
                redraw_visits = scene_objects.items_visited - after_first[1]
                self.assertEqual(redraw_iters, 0,
                                 "subsequent redraws scanned scene.objects %d time(s) (%d items)"
                                 % (redraw_iters, redraw_visits))
                self.assertEqual(scene_objects.iterations, 0,
                                 "initial draw scanned scene.objects %d time(s) (%d items)"
                                 % (scene_objects.iterations, scene_objects.items_visited))
                self.assertEqual(layer_objects.iterations, 0)
                self.assertEqual(data_objects.iterations, 0)
                self.assertEqual(seen_args[0], (target,), "screen() passes the held object block directly")
                self.assertEqual(shown_results[0], [target])

                # Switching the drawing scene to another scene returns NOTHING without scanning.
                pui.bpy.context.scene = scene_b
                c.version()
                self.assertEqual(c.screen, card_keep_clear.NOTHING)
                self.assertEqual(len(seen_args), 6)
                self.assertEqual(scene_objects.iterations, 0)

                # Once the launch scene is gone, screen() returns NOTHING without scanning.
                pui.bpy.context.scene = scene_a
                with mock.patch.object(scope, "scene_ref", return_value=None):
                    c.version()
                    self.assertEqual(c.screen, card_keep_clear.NOTHING)
                    self.assertEqual(len(seen_args), 6)

                # Moving the object out of scene A: redraw still does 0 scene scans and view_layer drops its rect;
                # actions (_object) still enforce Scope.holds(obj).
                scene_objects.remove(target)
                layer_objects.remove(target)
                c.version()
                self.assertEqual(scene_objects.iterations, 0)
                self.assertEqual(shown_results[-1], [])
                self.assertIsNone(actions._object())

    def test_keep_clear_view_screen_checks_visibility_by_identity_not_name(self):
        """SHOULD/NIT: card_keep_clear.view_screen() checks visibility via Object.visible_get(view_layer=...,
        viewport=...) by identity in O(1), immune to a same-named linked shadow in layer.objects and honouring
        viewport/Local View state end-to-end."""
        import angelo_agent
        from unittest import mock
        from angelo_agent import card_keep_clear

        class ShadowedObjects:
            def __init__(self, shadow):
                self.shadow = shadow
                self.gets = 0
                self.iters = 0

            def get(self, _name):
                self.gets += 1
                return self.shadow

            def __iter__(self):
                self.iters += 1
                return iter((self.shadow,))

        class IdentityMatrix:
            def __matmul__(self, vec):
                return vec

        class Vec(tuple):
            @property
            def x(self):
                return self[0]

            @property
            def y(self):
                return self[1]

        shadow = SimpleNamespace(name="Crate")
        layer_objs = ShadowedObjects(shadow)
        layer = SimpleNamespace(objects=layer_objs)
        v3d = SimpleNamespace(type="VIEW_3D", local_view=object(), region_3d=object())
        region = SimpleNamespace(type="WINDOW", width=1000, height=800)
        area = SimpleNamespace(type="VIEW_3D", regions=[region])
        window = SimpleNamespace()
        vis_calls = []

        class LiveObj:
            name = "Crate"
            bound_box = ((100.0, 200.0, 0.0), (220.0, 310.0, 0.0))
            matrix_world = IdentityMatrix()

            def __init__(self, visible):
                self.visible = visible

            def visible_get(self, *, view_layer=None, viewport=None):
                vis_calls.append((view_layer, viewport))
                return self.visible

        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(window=window, area=area, region=region, space_data=v3d, view_layer=layer),
            data=SimpleNamespace(objects=layer_objs),
        )
        fake_chat = SimpleNamespace(insets=lambda _regs, _reg: (12.0, 24.0, 0.0))
        fake_lib = SimpleNamespace(state_for=lambda _a: {"rects": {"pill": (10, 20, 40, 24)}})
        fake_rail = SimpleNamespace(top_inset=lambda _regs, _reg: 30.0)
        fake_place = SimpleNamespace(pill_rects=lambda *_a: (), corners=lambda *_a: ())
        fake_view3d_utils = SimpleNamespace(location_3d_to_region_2d=lambda _r, _rv, pt: Vec(pt))
        fake_mathutils = SimpleNamespace(Vector=Vec)
        fake_bpy_extras = SimpleNamespace(view3d_utils=fake_view3d_utils)

        patches = {
            "bpy": fake_bpy,
            "bpy_extras": fake_bpy_extras,
            "bpy_extras.view3d_utils": fake_view3d_utils,
            "mathutils": fake_mathutils,
            "angelo_agent.chat_launcher": fake_chat,
            "angelo_agent.library_overlay": fake_lib,
            "angelo_agent.session_rail": fake_rail,
            "angelo_agent.session_rail_place": fake_place,
        }
        pkg_attrs = {
            "chat_launcher": fake_chat, "library_overlay": fake_lib,
            "session_rail": fake_rail, "session_rail_place": fake_place,
        }
        saved_attrs = {k: getattr(angelo_agent, k, None) for k in pkg_attrs}
        try:
            for k, v in pkg_attrs.items():
                setattr(angelo_agent, k, v)
            with mock.patch.dict(sys.modules, patches):
                target = LiveObj(True)
                clear, rect, edges = card_keep_clear.view_screen((target,))
                self.assertEqual(vis_calls[-1], (layer, v3d))
                self.assertEqual((layer_objs.gets, layer_objs.iters), (0, 0))
                self.assertEqual(clear, ((8, 16, 40, 24),))
                self.assertEqual(rect, (96, 192, 128, 112))
                self.assertEqual(edges, (12, 24, 30))

                hidden = LiveObj(False)
                _clear2, rect2, _edges2 = card_keep_clear.view_screen((hidden,))
                self.assertEqual(vis_calls[-1], (layer, v3d))
                self.assertIsNone(rect2)
                self.assertEqual((layer_objs.gets, layer_objs.iters), (0, 0))

                # Outside a 3D View main region, view_screen returns NOTHING.
                area.type = "PROPERTIES"
                self.assertEqual(card_keep_clear.view_screen((target,)), card_keep_clear.NOTHING)
        finally:
            for k, v in saved_attrs.items():
                if v is None:
                    if hasattr(angelo_agent, k):
                        delattr(angelo_agent, k)
                else:
                    setattr(angelo_agent, k, v)


if __name__ == "__main__":
    unittest.main()
