# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card follows the interface scale (doc/angelo/ui_kit.rst, "Cards and the interface scale"; 2.2.0 UI/UX audit
FR-2 / PE-11: at 4x the face-rig card stayed about 1x, and the Manage sheet ignored the scale).

Generated over every card class (``card_gallery``; a card without a factory fails there): every card module lays out
through ``kit.fit`` (so it starts at the interface scale and shrinks only to the kit's floor), and every card is laid
out at 1x, 2x and 4x in the 3D view of a 1600 x 1000, a 1024 x 700 and a wide 2560 x 1440 window (where 4x leaves room,
so the floor is checked there too), with and without headers drawn over the view's top: it stays inside the view and
below those headers, keeps at least ``card_kit_fit.FLOOR`` of the scale unless the view is narrower than the card
(then it fits the width), and every control it has stays reachable, scrolled into view when the card scrolls. Where
each control is drawn is ``test_native_card_draw``'s."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
from angelo_agent import card_kit as kit, card_kit_fit, card_room  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

REGIONS = ((1037, 971), (663, 671), (1997, 1411))   # 3D views of 1600 x 1000, 1024 x 700 and 2560 x 1440 windows.
SCALES = (1.0, 2.0, 4.0)
TOP = 60.0   # Header and tool header over the view's top (region overlap).


HOST = SimpleNamespace(close=lambda how="done": None, redraw=lambda: None, after=lambda *a: None)


def layout(key, region, scale, ui, opened=None, card=None):
    """The card's plan; with ``opened`` (an ``(action, value)``), after acting on it first: a row that opens more of a
    compact card (Flesh's "What presses into it" below an 800-pixel view). ``card``: one already built (and opened)
    by ``shown``, laid out again as the host does on every redraw (building it anew per layout cost ~7x the time)."""
    ui.view_w = float(region[0])   # As card_host_input.measure reads it.
    if card is not None:
        return card.layout(VIEW, region[0], region[1], scale, ui)
    with shown(key, region, scale, opened) as card:
        return card.layout(VIEW, region[0], region[1], scale, ui)


@contextlib.contextmanager
def shown(key, region, scale, opened=None):
    """The card of ``key`` built once, acted on with ``opened`` first when given, for the block's layouts."""
    with card_gallery.built(key) as card:
        if opened is not None:
            card.layout(VIEW, region[0], region[1], scale, kit.UiState(view_w=float(region[0])))
            card.act(opened[0], opened[1], HOST)
        yield card


def actions(plan):
    """What a click on the plan can do: its hits, and the options of every choice drawn as a list
    (``KitBuilder.choice`` names the choice as its list's value; the options are reached by opening it)."""
    found = {(action, value) for _rect, action, value in plan.hits}
    lists = {value for _rect, action, value in plan.hits if isinstance(value, str)} & {
        op[3].get("value") for op in plan.ops if op[0] == "kit" and op[1] == "select"}
    return found | {("choice", name) for name in lists}


def reachable(expected, seen):
    """``expected`` less what ``seen`` reaches, a choice's segments counting as reached through its list."""
    lists = {value for action, value in seen if action == "choice"}
    return {(action, value) for action, value in expected - seen if action not in lists}


class EveryCardModuleTests(unittest.TestCase):
    def test_every_card_lays_out_through_fit(self):
        """``kit.fit`` is where the interface scale's floor and the scroll fallback live: a card laid out without it
        would ignore them. Every card class with a ``layout`` of its own calls it there (a call, not a word in a
        comment; ``card_fold.layout`` fits too); one inheriting ``NoticeCard``'s layout inherits its fit."""
        for module, name in sorted(card_gallery.card_classes()):
            tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
            card = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == name)
            own = next((node for node in card.body if isinstance(node, ast.FunctionDef) and node.name == "layout"),
                       None)
            if own is None:
                continue
            calls = {node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
                     for node in ast.walk(own) if isinstance(node, ast.Call)}
            with self.subTest(card=name):
                self.assertTrue(calls & {"fit", "layout"}, name)
            self.assertNotIn("minimum", ast.unparse(own), name + ": one floor for every card (card_kit_fit.FLOOR)")


    def test_the_gallery_imports_a_card_module_that_imports_bpy_only_on_the_stand_in(self):
        """A host test never imports Blender's own ``bpy`` (it needs ``_bpy``, only inside Blender): a factory that
        imports a card module whose top level imports ``bpy`` takes it through ``card_gallery._blender``, so the
        gallery works alone and in any order (native-autorig: 67 ModuleNotFoundError _bpy on 08ca4d1b616)."""
        def imports_bpy(module):
            tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
            for node in tree.body:
                names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                         [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                if any(name == "bpy" or name.startswith("bpy.") for name in names):
                    return True
            return False
        tree = ast.parse(Path(card_gallery.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "angelo_agent":
                for alias in node.names:
                    if (ADDON / (alias.name + ".py")).is_file():
                        with self.subTest(module=alias.name, line=node.lineno):
                            self.assertFalse(imports_bpy(alias.name), "import it with _blender(stack, name)")


class EveryScaleTests(unittest.TestCase):
    def test_each_card_at_1x_2x_and_4x(self):
        for key in sorted(card_gallery.FACTORIES):
            reference = layout(key, (1600, 1200), 1.0, kit.UiState())
            for region in REGIONS:
                for scale in SCALES:
                    for top in (0.0, TOP):
                        with self.subTest(card=key[1], region=region, scale=scale, top=top):
                            self.check(key, region, scale, top, actions(reference))

    def check(self, key, region, scale, top, expected):
        with shown(key, region, scale) as card:
            self.check_card(key, region, scale, top, expected, card)

    def check_card(self, key, region, scale, top, expected, card):
        plan = layout(key, region, scale, kit.UiState(top_inset=top), card=card)
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, -1e-6, plan.card)
        self.assertLessEqual(x + w, region[0] + 1e-6, plan.card)
        self.assertGreaterEqual(y, -1e-6, plan.card)
        room = region[1] - (top + card_room.GAP * plan.scale if top else 0.0)
        self.assertLessEqual(y + h, room + 1e-6, ("under the headers", plan.card))
        width_bound = w >= region[0] - card_kit_fit.MARGIN_X * plan.scale - 1
        self.assertTrue(plan.scale >= card_kit_fit.FLOOR * scale - 1e-6 or width_bound,
                        "shrank to %.2f at %gx in %s" % (plan.scale, scale, region))
        seen = self.swept(key, region, scale, top, plan, card)
        for opened in sorted({hit for hit in seen - expected if hit[0] != "choice"}, key=str):
            # A control only the smaller layout has opens more of it (a compact card's row that opens its list).
            with shown(key, region, scale, opened) as other:
                seen |= self.swept(key, region, scale, top,
                                   layout(key, region, scale, kit.UiState(top_inset=top), card=other), other)
        missing = reachable(expected, seen)
        if missing:   # A licence acceptance is clickable only wholly in view: sweep as the wheel turns, a notch at a time.
            seen |= self.swept(key, region, scale, top, plan, card, notch=True)
            missing = reachable(expected, seen) - plan.withheld   # Taller than any window here: drawn unavailable.
        self.assertLessEqual(missing, set(), "controls out of reach: %s" % sorted(missing, key=str))

    def swept(self, key, region, scale, top, plan, card, notch=False):
        """What a click can reach on ``plan``, each scroll box scrolled a window at a time to its end (``notch``: a
        wheel notch at a time as ``card_kit.turn`` turns it, a licence group coming to rest whole on the way
        (``card_kit_section.snap``), as a person reaches a control offered only wholly in view)."""
        from angelo_agent.card_kit_section import WHEEL, snap
        seen = actions(plan)
        for scroll_key, box in plan.scroll.items():
            offset, step = 0.0, max(1.0, WHEEL * plan.scale if notch else box["visible"] / 2)
            most = max(0.0, box["content"] - box["visible"]) if notch else box["content"]
            while offset < most:
                offset = snap(box, offset, min(offset + step, most)) if notch else offset + step
                ui = kit.UiState(top_inset=top, scroll={scroll_key: offset})
                seen |= actions(layout(key, region, scale, ui, card=card))
        return seen


if __name__ == "__main__":
    unittest.main()
