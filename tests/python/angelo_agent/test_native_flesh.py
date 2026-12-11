# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh (2.3.0): the contracts that hold without a running Blender (doc/angelo/flesh.rst).

Covered: the choices (strain smoothing sized to a body's thickness and edges, thickness kept within the median's
bounds, which objects a click makes bodies or colliders, a value set elsewhere chosen by no segment); the card's
layout and input against a stand-in source (a corner card inside the region; the controls each state offers; every
action reaching the source; Remove and Done close it); the add-on wiring (+ menu row in the Rig group, registration,
translation scope, the agent's feature guide and generic modifier registries); the native wiring (the modifier's
number clear of upstream, registration, its placement after the deform-only modifiers, the Add Modifier menu, the
collider collection's dependency and ID links, no state between frames). The deformation itself is
``test_blender_flesh.py``; the running app is ``test_blender_flesh_gui.py``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
SOURCE = ROOT / "source/blender"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import card_kit as kit, flesh_logic as logic  # noqa: E402
from test_native_tension_map import FakeView  # noqa: E402


def read(path):
    return Path(path).read_text(encoding="utf-8")


class LogicTests(unittest.TestCase):
    def test_smoothing_follows_the_body_not_its_size(self):
        # The same shape at 1 m and at 10 cm, and twice as dense: passes depend on thickness over edge length only.
        self.assertEqual(logic.smooth_passes(0.2, 0.02), logic.smooth_passes(0.02, 0.002))
        self.assertGreaterEqual(logic.smooth_passes(0.2, 0.01), logic.smooth_passes(0.2, 0.02))
        self.assertEqual(logic.smooth_passes(0.2, 0.0001), logic.SMOOTH_PASSES_MAX)   # A dense mesh stops at the cap.
        self.assertEqual(logic.smooth_passes(0.2, 1.0), logic.SMOOTH_PASSES_MIN)
        self.assertEqual(logic.smooth_passes(0.0, 0.0), logic.SMOOTH_PASSES_MIN)   # Nothing measured.

    def test_thickness_misses_take_the_median_and_outliers_are_bounded(self):
        values, median = logic.clamp_thickness([0.1, None, 0.1, 0.1, 1000.0, 1e-9])
        self.assertEqual(median, 0.1)
        self.assertEqual(values[1], 0.1)   # A ray that never met the far side.
        self.assertAlmostEqual(values[4], 0.1 * logic.THICKNESS_MAX_RATIO)
        self.assertAlmostEqual(values[5], 0.1 * logic.THICKNESS_MIN_RATIO)
        self.assertEqual(logic.clamp_thickness([None, None]), ([0.0, 0.0], 0.0))

    def test_a_click_sets_up_posed_local_meshes_active_first(self):
        objects = [("Prop", 'MESH', True, False, False), ("Rig", 'ARMATURE', True, False, False),
                   ("Body", 'MESH', True, True, True), ("Linked", 'MESH', False, False, True),
                   ("Twin", 'MESH', True, False, True), ("Body", 'MESH', True, True, True)]
        self.assertEqual(logic.body_names(objects), ["Body", "Twin"])

    def test_other_surfaces_become_colliders_never_a_body_or_a_rig(self):
        selected = [("Body", 'MESH'), ("Chair", 'MESH'), ("Rig", 'ARMATURE'), ("Sign", 'FONT'), ("Lamp", 'LIGHT'),
                    ("Chair", 'MESH')]
        self.assertEqual(logic.collider_names(selected, ["Body"]), ["Chair", "Sign"])

    def test_a_value_set_elsewhere_chooses_no_segment(self):
        self.assertEqual(logic.chosen_step(1.0, logic.STRENGTH_STEPS), 1.0)
        self.assertEqual(logic.chosen_step(0.5000001, logic.INFLUENCE_STEPS), 0.5)
        self.assertIsNone(logic.chosen_step(1.3, logic.STRENGTH_STEPS))
        self.assertIsNone(logic.chosen_step(None, logic.STRENGTH_STEPS))


def place_clear(builder, width, height, keep_clear=(), body=None, rtl=False, previous=None):
    """The kit's rule the card places by (``card_keep_clear.place_corner``): ``(plan, corner)``."""
    from angelo_agent import card_keep_clear
    plan, corner, _share = card_keep_clear.place_corner(builder, width, height, keep_clear, body, rtl, previous)
    return plan, corner


class FakeSource:
    def __init__(self, **changes):
        values = dict(bodies=("Body",), colliders=("Chair",), strength=1.0, influence=1.0, shown=True,
                      selectable=("Hand",))
        values.update(changes)
        self.state = logic.Snapshot(**values)
        self.calls = []

    def snapshot(self):
        return self.state

    def apply(self, action, value, window=None):
        self.calls.append((action, value))


class CardTests(unittest.TestCase):
    def setUp(self):
        from angelo_agent import flesh_card
        flesh_card.SESSION.update(collapsed=None, anchor=None)   # The session's choices start fresh per test.
        self.addCleanup(flesh_card.SESSION.update, collapsed=None, anchor=None)

    def card(self, **changes):
        from angelo_agent.flesh_card import FleshCard
        self.source = FakeSource(**changes)
        return FleshCard(self.source)

    def host(self):
        closed = []
        return SimpleNamespace(close=lambda how="done": closed.append(how), redraw=lambda: None, closed=closed)

    def actions(self, card, region=(1600, 900)):
        plan = card.layout(FakeView(), region[0], region[1], 1.0, kit.UiState())
        return plan, {hit[1] for hit in plan.hits}

    def test_a_non_modal_corner_card_inside_the_region(self):
        card = self.card()
        self.assertFalse(card.modal)   # Posing, orbiting and playback go on while it is open.
        for region in ((1600, 900), (700, 500)):
            plan, _ = self.actions(card, region)
            x, y, w, h = plan.card
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x + w, region[0])
            self.assertGreaterEqual(y, 0)
            self.assertLessEqual(y + h, region[1])

    def test_a_body_offers_every_control(self):
        _, actions = self.actions(self.card())
        self.assertTrue({"show", "strength", "drop_collider", "add_selected", "influence", "remove", "done"} <= actions)

    def test_nothing_set_up_offers_only_done(self):
        _, actions = self.actions(self.card(bodies=(), colliders=(), strength=None, influence=None, selectable=()))
        self.assertFalse({"show", "strength", "influence", "remove", "add_selected"} & actions)
        self.assertIn("done", actions)

    def test_a_collider_row_is_a_label_with_an_x_that_removes_it(self):
        plan, actions = self.actions(self.card())
        self.assertNotIn("collider", actions)   # The row itself takes no click (2.2.0 UI/UX audit FL-3).
        self.assertIn(("drop_collider", "Chair"), [(hit[1], hit[2]) for hit in plan.hits])
        self.assertIn(("drop_collider", "Chair"), plan.focus_order)
        self.assertTrue(any(op[0] == "closebtn" for op in plan.ops))

    def test_its_icon_buttons_name_themselves_in_a_tooltip(self):
        """Every icon-only button has a tooltip (UI/UX audit FL-3, through card_tips): each collider's x "Remove
        Chair", the chevron "Collapse", the x "Close"; shown over the icon under the pointer only."""
        from angelo_agent import card_tips
        card = self.card()
        ui = kit.UiState()
        plan = card.layout(FakeView(), 1600, 900, 1.0, ui)
        for key, text in ((("drop_collider", "Chair"), "Remove Chair"), (("collapse", None), "Collapse"),
                          (("done", None), "Close")):
            self.assertEqual(card_tips.text(plan.tips[key]), text, key)
        self.assertNotIn(("strength", 2.0), plan.tips)                 # A worded control: no tooltip.
        # The x and Done share "done": the tooltip goes with the one under the pointer, and only that one.
        ui.hover, ui.hover_since = ("done", None), 0.0
        x_rect, done_rect = sorted((rect for rect, *key in plan.hits if tuple(key) == ("done", None)),
                                   key=lambda rect: -rect[1])     # The x is the higher (y up).
        ui.pointer = (x_rect[0] + 2, x_rect[1] + 2)
        self.assertEqual(card_tips.due(plan, ui, now=10.0)[0], x_rect)
        ui.pointer = (done_rect[0] + 2, done_rect[1] + 2)              # On the worded Done: no tooltip.
        self.assertIsNone(card_tips.due(plan, ui, now=10.0))

    def test_a_short_view_gets_the_compact_card(self):
        tall, tall_actions = self.actions(self.card(colliders=("Chair", "Hand")), region=(1600, 900))
        card = self.card(colliders=("Chair", "Hand"))
        short, short_actions = self.actions(card, region=(660, 640))
        self.assertLess(short.card[3], tall.card[3])                 # Shorter: no captions, no hint.
        self.assertIn("colliders_open", short_actions)                # The colliders as one row ...
        self.assertNotIn("drop_collider", short_actions)
        self.assertNotIn("influence", short_actions)                  # ... with the contact settings behind it.
        self.assertNotIn("colliders_open", tall_actions)
        card.act("colliders_open", None, self.host())                # ... that opens the list.
        _, opened = self.actions(card, region=(660, 640))
        self.assertTrue({"drop_collider", "influence", "add_selected"} <= opened)

    def test_no_body_has_no_remove(self):
        plan, actions = self.actions(self.card(bodies=(), colliders=(), strength=None, influence=None, selectable=()))
        self.assertNotIn("remove", actions)
        self.assertNotIn("Remove", " ".join(op[1] for op in plan.ops if op[0] == "text"))

    def test_the_card_keeps_clear_of_the_pills_and_the_body(self):
        from angelo_agent import flesh_card
        card = self.card()
        width, height = 1000, 700

        def placed(keep_clear=(), body=None, rtl=False):
            builder = card._build(FakeView(), 1.0, width, kit.UiState(), self.source.snapshot(), compact=True)
            return place_clear(builder, width, height, keep_clear, body, rtl)[0].card

        x, y, w, h = placed()
        self.assertGreater(x, width / 2)                              # Bottom-right by default.
        x, y, w, h = placed(body=(500, 0, 500, 700))                  # The body on the right: the left corner.
        self.assertLess(x + w, width / 2 + 1)
        pill = (0, 10, 400, 30)                                       # A pill at the bottom left ...
        x, y, w, h = placed(keep_clear=(pill,), body=(500, 0, 500, 700))
        self.assertGreaterEqual(y, 40)                                # ... the card stands above it.
        x, y, w, h = placed(keep_clear=(pill,), body=(500, 0, 500, 700), rtl=True)
        mirrored = (width - x - w, y, w, h)                           # Drawn mirrored in Arabic: still clear.
        self.assertTrue(mirrored[1] >= 40 or mirrored[0] >= 400)
        builder = card._build(FakeView(), 1.0, width, kit.UiState(), self.source.snapshot(), compact=True)
        _, corner = place_clear(builder, width, height, body=(0, 0, 300, 300))
        builder = card._build(FakeView(), 1.0, width, kit.UiState(), self.source.snapshot(), compact=True)
        _, kept = place_clear(builder, width, height, body=(0, 0, 360, 300), previous=corner)
        self.assertEqual(kept, corner)                                # A small orbit: the card stays where it is.

    def test_the_card_folds_to_its_title_bar_for_the_session(self):
        card = self.card()
        full, _ = self.actions(card, region=(1024, 700))
        card.act("collapse", None, self.host())                       # 2.2.0 UI/UX audit, FL-7.
        folded, actions = self.actions(card, region=(1024, 700))
        self.assertLess(folded.card[3], full.card[3] / 3)
        self.assertEqual(actions, {"move_card", "collapse", "done"})   # The title bar, its chevron and its x.
        self.assertIn(("collapse", None), folded.focus_order)
        reopened, _ = self.actions(self.card(), region=(1024, 700))   # Closed and opened again: still folded.
        self.assertEqual(reopened.card[3], folded.card[3])
        card.act("collapse", None, self.host())
        self.assertEqual(self.actions(card, region=(1024, 700))[0].card[3], full.card[3])

    def test_where_no_corner_leaves_the_body_in_view_it_opens_folded(self):
        """The 1024 x 700 capture (CK-1): the seated body's box takes the middle half of the view; the card opens
        folded, its title says what it holds, and a click on its title row opens it, see-through while the pointer
        is elsewhere (card_fold)."""
        from angelo_agent import card_fold, card_host_input as card_input, card_keep_clear
        card = self.card(colliders=("Seat", "Hand"))
        body = (166, 120, 330, 420)
        self.source.screen = lambda: ((), body, (0, 0, 0))
        card.version()
        plan, actions = self.actions(card, region=(663, 580))
        self.assertTrue(card.fold.folded)
        self.assertNotIn("strength", actions)
        self.assertLessEqual(card_keep_clear.covered(plan.card, body), card_keep_clear.COVER_LIMIT)
        title = " ".join(op[1] for op in plan.ops if op[0] == "text")
        self.assertIn(card_fold.SEPARATOR.strip(), title)
        self.assertIn("Seat, Hand", title)
        x, y, w, h = plan.card
        target = kit.hit_test(plan, x + 30, y + h - 14)
        self.assertEqual(target, ("move_card", "expand"))
        state = SimpleNamespace(card=card, plan=plan, ui=kit.UiState(pressed=target), drag=None)
        done = card_input.release_action(state, target, target)
        card.act(done[0], done[1], self.host())
        opened, actions = self.actions(card, region=(663, 580))
        self.assertIn("strength", actions)
        self.assertIsNotNone(opened.peek)
        self.assertFalse(self.card().fold.folded, "the person's choice stands this session")

    def test_its_title_bar_drags_it_and_it_stays_there(self):
        from angelo_agent import card_host_input as card_input
        card = self.card()
        plan, _ = self.actions(card, region=(1024, 700))
        x, y, w, h = plan.card
        title = (x + 40, y + h - 20)                                  # On the heading, left of the buttons.
        self.assertEqual(kit.hit_test(plan, *title), ("move_card", None))
        chevron = next(rect for rect, action, _ in plan.hits if action == "collapse")
        self.assertEqual(kit.hit_test(plan, chevron[0] + 5, chevron[1] + 5)[0], "collapse")   # Buttons win.
        self.assertEqual(card_input.pointer_for(card, ("move_card", None)), "SCROLL_XY")
        self.assertEqual(card_input.pointer_for(card, ("done", None)), "HAND")
        state = SimpleNamespace(card=card, ui=kit.UiState(pressed=("move_card", None)), plan=plan, drag=None)
        area = SimpleNamespace(tag_redraw=lambda: None)
        self.assertTrue(card_input.dragged(state, title, area))     # The press's first move: the drag starts.
        for step in range(1, 5):                                      # Moves between two redraws all count.
            self.assertTrue(card_input.dragged(state, (title[0] - 75 * step, title[1] + 25 * step), area))
        moved, _ = self.actions(card, region=(1024, 700))
        self.assertEqual((moved.card[0], moved.card[1]), (x - 300, y + 100))
        again, _ = self.actions(self.card(), region=(1024, 700))     # Opened again this session: where it was left.
        self.assertEqual(again.card[:2], moved.card[:2])
        small, _ = self.actions(self.card(), region=(700, 500))       # A smaller view: still wholly inside it.
        self.assertGreaterEqual(small.card[0], 0)
        self.assertLessEqual(small.card[0] + small.card[2], 700)
        self.assertLessEqual(small.card[1] + small.card[3], 500)
        state.ui.pressed = None                                       # Let go: moves no longer drag it.
        self.assertFalse(card_input.dragged(state, (0, 0), area))
        state.plan = self.actions(card, region=(1024, 700))[0]       # The host's plan: as drawn now.
        state.ui.pressed, state.pointer = ("move_card", None), (10, 10)   # A new press (the host notes where).
        card_input.dragged(state, (10, 10), area)                     # It starts where it lands.
        self.assertEqual(self.actions(card, region=(1024, 700))[0].card[:2], moved.card[:2])
        # Blender folds a quick drag's queued moves into one, so the first move after the press can be its last: it
        # counts from where the pointer was pressed (the host notes it at the press), never from itself.
        state.ui.pressed, state.plan = None, self.actions(card, region=(1024, 700))[0]
        x, y, w, h = state.plan.card
        card_input.dragged(state, (x + 40, y + h - 20), area)          # Let go, then onto the title bar.
        state.ui.pressed, state.pointer = ("move_card", None), (x + 40, y + h - 20)   # Pressed there.
        self.assertTrue(card_input.dragged(state, (x + 40 + 60, y + h - 20 - 60), area))
        self.assertEqual(self.actions(card, region=(1024, 700))[0].card[:2], (x + 60, y - 60))
        card.undrag()   # Shown over another area (card_host_area.move): a place dragged in the old one means nothing.
        self.assertNotEqual(self.actions(card, region=(1024, 700))[0].card[:2], (x + 60, y - 60))
        from angelo_agent import flesh_card
        self.assertIsNone(flesh_card.SESSION["anchor"])

    def test_it_opens_clear_of_the_bodies_colliders_and_selection(self):
        from angelo_agent import flesh_card
        card = self.card()
        builder = card._build(FakeView(), 1.0, 1000, kit.UiState(), self.source.snapshot(), compact=True)
        avoid = ((500, 0, 500, 700), (0, 0, 400, 300))                # The body on the right, the seat bottom left.
        x, y, w, h = place_clear(builder, 1000, 700, (), avoid)[0].card
        self.assertLess(x + w, 501)
        self.assertGreater(y, 300)                                    # The top-left corner: clear of both.

    def test_both_scales_read_one_way(self):
        for steps in (logic.STRENGTH_STEPS, logic.INFLUENCE_STEPS):
            self.assertEqual([value for value, _ in steps], [0.0, 0.5, 1.0, 2.0])
        self.assertEqual([label for _, label in logic.INFLUENCE_STEPS], ["Off", "Gentle", "Natural", "Deep"])

    def test_a_heavy_mesh_points_to_the_cage_layout(self):
        def text(card):
            plan, _ = self.actions(card)
            return " ".join(op[1] for op in plan.ops if op[0] == "text")
        self.assertIn("Subdivision", text(self.card(heavy=True)))
        self.assertNotIn("Heavy mesh", text(self.card(heavy=False)))

    def test_the_modifier_reads_the_pieces_the_setup_stores(self):
        source = read(SOURCE / "modifiers/intern/MOD_flesh.cc")
        self.assertIn('PIECE_ATTRIBUTE = "%s"' % logic.PIECE_ATTRIBUTE, source)
        self.assertIn('THICKNESS_ATTRIBUTE = "%s"' % logic.THICKNESS_ATTRIBUTE, source)

    def test_points_at_flesh_count_the_subdivision_above_it(self):
        self.assertEqual(logic.points_at_flesh(12_502, 0), 12_502)
        self.assertEqual(logic.points_at_flesh(12_502, 2), 200_032)
        self.assertGreaterEqual(logic.points_at_flesh(12_502, 2), logic.HEAVY_POINTS)
        self.assertLess(logic.points_at_flesh(12_502, 0), logic.HEAVY_POINTS)
        self.assertIn("static constexpr int HEAVY_POINTS = %d;" % logic.HEAVY_POINTS,
                      read(SOURCE / "modifiers/intern/MOD_flesh.cc"))

    def test_add_selected_and_influence_wait_for_something_to_use(self):
        _, actions = self.actions(self.card(colliders=(), selectable=()))
        self.assertNotIn("add_selected", actions)   # Nothing selected to add.
        self.assertNotIn("influence", actions)      # No collider: nothing to shape.
        self.assertNotIn("drop_collider", actions)

    def test_every_control_reaches_the_source(self):
        card, host = self.card(), self.host()
        for action, value in (("show", None), ("strength", 2.0), ("influence", 2.0), ("add_selected", None),
                              ("drop_collider", "Chair")):
            card.act(action, value, host)
        self.assertEqual(self.source.calls, [("show", None), ("strength", 2.0), ("influence", 2.0),
                                             ("add_selected", None),
                                             ("drop_collider", "Chair")])
        self.assertEqual(host.closed, [])

    def test_remove_and_done_close_it(self):
        card, host = self.card(), self.host()
        card.act("remove", None, host)
        self.assertEqual((self.source.calls, host.closed), ([("remove", None)], ["done"]))
        card, host = self.card(), self.host()
        card.act("done", None, host)
        self.assertEqual((self.source.calls, host.closed), ([], ["done"]))

    def test_the_names_shown_are_capped(self):
        from angelo_agent import flesh_card
        self.assertEqual(flesh_card.on_bodies(logic.Snapshot(bodies=("A", "B", "C", "D"))), "On A, B, C, …")
        self.assertEqual(flesh_card.on_bodies(logic.Snapshot()), flesh_card.NO_BODY)


class AddonWiringTests(unittest.TestCase):
    def test_the_plus_menu_row_runs_the_one_click_operator_in_the_rig_group(self):
        from angelo_agent import chat_destinations
        self.assertEqual(chat_destinations.PARENTS["rig_flesh"], chat_destinations.RIG_GROUP)
        source = read(ADDON / "flesh.py")
        self.assertIn('operator="angelo.flesh"', source)
        self.assertIn('bl_idname = "angelo.flesh"', source)
        self.assertIn("chat_destinations.unregister(MENU_ID)", source)

    def test_registered_with_the_addon(self):
        source = read(ADDON / "__init__.py")
        self.assertTrue("flesh.register()" in source or '_mod_pair("flesh")' in source)
        self.assertTrue("flesh.unregister()" in source or '_mod_pair("flesh")' in source)

    def test_one_undo_step_per_change_and_no_operator_undo_flag(self):
        source = read(ADDON / "flesh.py")
        self.assertNotIn("'UNDO'", source)   # It pushes its own step (a script-run operator pushes none).
        self.assertGreaterEqual(source.count("undo_push("), 8)

    def test_inside_an_agent_script_the_host_makes_the_one_step(self):
        source = read(ADDON / "flesh.py")
        push = source[source.index("def undo_push("):source.index("def _agent_script(")]
        self.assertIn("grant_guard.script_running()", push)   # No second step inside the host's step.
        self.assertIn("not _agent_script()", source)   # And no card the person never asked for.

    def test_translated_ui_modules(self):
        sys.path.insert(0, str(ROOT / "scripts/angelo/i18n"))
        import sources
        self.assertTrue({"flesh", "flesh_card", "flesh_logic"} <= sources.UI_MODULES)

    def test_the_agent_learns_it_from_the_feature_guide(self):
        # A bounded typed route Auto runs alone (a script asks): collection_link, then modifier_add FLESH. Live runs
        # with the script route declined it under AUTO_BOUNDED and never found the feature (flesh.rst, "The agent").
        from angelo_agent import feature_guide
        entry = next(g for g in feature_guide.GUIDES if g.id == "flesh")
        self.assertEqual(entry.menu, ("rig_flesh",))
        self.assertNotIn("angelo_execute_python", entry.agent)
        self.assertEqual([item["operation"]["kind"] for item in entry.examples], ["collection_link", "modifier_add"])
        self.assertEqual(entry.examples[1]["operation"]["parameters"]["type"], "FLESH")
        self.assertEqual(entry.requires, ("angelo.flesh",))
        self.assertTrue((ROOT / "doc/angelo/flesh.rst").exists())

    def test_modifier_add_offers_flesh_typed_with_what_it_is(self):
        # Every modifier_add or modifier_configure lookup returns the typed variants: an agent that has never heard
        # of Angelo's Flesh reads what it is there, where it already looks for modifiers.
        from angelo_agent import action_schemas
        from angelo_agent.action_catalog import validate_operation
        flesh = action_schemas.MODIFIER_SETTINGS["FLESH"]
        self.assertIn("Angelo's Flesh", flesh["description"])
        self.assertIn("pose-driven", flesh["description"])
        self.assertIn("collection_link", flesh["description"])
        self.assertEqual(set(flesh["properties"]), {"strength", "collider_influence", "joint_bulge", "joint_tighten",
                                                     "use_crease_contact", "colliders", "contact_bulge", "bulge_radius",
                                                     "softness", "smooth_iterations"})
        variants = action_schemas.ACTION_SCHEMAS["modifier_add"]["oneOf"]
        self.assertTrue(any(v["properties"]["type"].get("const") == "FLESH" for v in variants))
        operation = validate_operation({"kind": "modifier_add", "target": "$body", "parameters": {
            "type": "FLESH", "settings": {"colliders": "Body Colliders", "joint_bulge": 1.0}}})
        self.assertEqual(operation["parameters"]["settings"], {"colliders": "Body Colliders", "joint_bulge": 1.0})
        with self.assertRaises(ValueError):   # Beyond the modifier's own soft range.
            validate_operation({"kind": "modifier_add", "target": "$body", "parameters": {
                "type": "FLESH", "settings": {"joint_bulge": 9.0}}})
        self.assertEqual(action_schemas.MODIFIER_RNA_NAMES["FLESH"], {"colliders": None})
        kernel = read(ADDON / "action_modifiers.py")
        self.assertIn("def flesh_colliders(", kernel)

    def test_explicit_null_clears_the_pointer_but_omission_keeps_it(self):
        from angelo_agent.action_catalog import validate_operation
        from angelo_agent.action_schemas import also_writes

        for kind, name_field in (("modifier_add", "name"), ("modifier_configure", "modifier")):
            for given in ({"strength": 0.5}, {"strength": 0.5, "colliders": None}):
                with self.subTest(kind=kind, settings=given):
                    operation = validate_operation({"kind": kind, "target": "$body", "parameters": {
                        "type": "FLESH", name_field: "Flesh", "settings": given}})
                    self.assertEqual(operation["parameters"]["settings"], given)
                    self.assertEqual(validate_operation(operation), operation)
                    self.assertEqual("collection" in also_writes("FLESH", given), "colliders" in given)

    def test_the_automatic_check_leaves_out_colliders(self):
        # colliders writes no property of its own (the kernel checks the collection itself): read back by its name it
        # read null and failed a correct edit in a live run, so the derived check states only the RNA settings.
        from angelo_agent.action_catalog import validate_operation
        from angelo_agent.derived_checks import derive_checks
        operation = validate_operation({"kind": "modifier_add", "target": "$body", "parameters": {
            "type": "FLESH", "name": "Flesh", "settings": {"colliders": "Body Colliders", "contact_bulge": 0.8}}})
        checks = derive_checks([operation])
        values = [check["values"] for check in checks if check["kind"] == "modifier_values"]
        self.assertEqual(values, [{"contact_bulge": 0.8}])
        only = validate_operation({"kind": "modifier_add", "target": "$body", "parameters": {
            "type": "FLESH", "name": "Flesh", "settings": {"colliders": "Body Colliders"}}})
        self.assertEqual([c for c in derive_checks([only]) if c["kind"] == "modifier_values"], [])

    def test_features_are_described_as_angelos_own_beyond_blender(self):
        # The model never looked in FEATURES when it read as "app features (game engine live links...)".
        from angelo_agent.execution_spec import EXECUTION_TOOLS
        description = next(t for t in EXECUTION_TOOLS if t["name"] == "angelo_agent_capabilities")["description"]
        self.assertIn("Angelo-only features (flesh,", description)
        from angelo_agent import feature_guide
        ids = {guide.id for guide in feature_guide.GUIDES}
        for named in ("flesh", "tension_map", "retopology", "scatter", "engine_link"):
            self.assertIn(named, ids)

    def test_agent_registries_know_it_moves_points_only(self):
        from angelo_agent import generic_settings, material_faces, scene_read_fields
        self.assertIn("FLESH", generic_settings.DEFORM_MODIFIERS)
        self.assertEqual(generic_settings.bound_factor("FLESH", None), 1)
        self.assertIn("FLESH", material_faces._INDEX_KEEPING)
        self.assertIn("collection", scene_read_fields.MODIFIER_FIELDS["FLESH"])


class NativeWiringTests(unittest.TestCase):
    def test_the_modifier_number_stays_clear_of_upstream(self):
        dna = read(SOURCE / "makesdna/DNA_modifier_types.h")
        self.assertIn("eModifierType_Flesh = 121,", dna)
        numbers = [int(n) for n in re.findall(r"eModifierType_\w+ = (\d+),", dna)]
        self.assertEqual(numbers.count(121), 1)
        for field in ("collection", "vertex_group", "strength", "collider_influence", "joint_bulge", "joint_tighten",
                      "contact_bulge", "bulge_radius", "softness", "smooth_iterations", "MOD_FLESH_CREASE_CONTACT"):
            self.assertIn(field, dna)

    def test_the_modifier_is_registered_everywhere_blender_looks(self):
        self.assertIn("INIT_TYPE(Flesh);", read(SOURCE / "modifiers/intern/MOD_util.cc"))
        self.assertIn("modifierType_Flesh;", read(SOURCE / "modifiers/MOD_modifiertypes.hh"))
        self.assertIn("intern/MOD_flesh.cc", read(SOURCE / "modifiers/CMakeLists.txt"))
        rna = read(SOURCE / "makesrna/intern/rna_modifier.cc")
        self.assertIn('{eModifierType_Flesh,\n     "FLESH",', rna)
        self.assertIn("rna_def_modifier_flesh(brna);", rna)
        self.assertIn("'FLESH'", read(ROOT / "scripts/startup/bl_ui/properties_data_modifier.py"))

    def test_it_is_placed_after_the_deform_only_modifiers(self):
        bke = read(SOURCE / "blenkernel/intern/modifier.cc")
        self.assertIn("else if (ELEM(mt, eModifierType_Tension, eModifierType_Flesh)) {", bke)

    def test_a_deform_only_modifier_with_its_colliders_as_dependencies(self):
        mod = read(SOURCE / "modifiers/intern/MOD_flesh.cc")
        self.assertIn("ModifierTypeType::OnlyDeform", mod)
        # Each member the evaluation reads, never the collection's geometry as a whole (a collection holding the body
        # would tie the body to itself), and each listed collection's hierarchy (a membership change re-evaluates).
        self.assertNotIn("DEG_add_collection_geometry_relation", mod)
        self.assertIn("DEG_add_object_relation(ctx->node, ob, DEG_OB_COMP_GEOMETRY", mod)
        self.assertIn("DEG_add_collection_hierarchy_relation(", mod)
        self.assertIn("IDWALK_CB_USER", mod)   # The collection is counted as used, so it survives saving.
        self.assertIn("cob.ob != body", mod)   # A body is never its own collider.
        self.assertIn('"flesh_thickness"', mod)
        self.assertEqual(read(ADDON / "flesh_logic.py").count('"flesh_thickness"'), 1)

    def test_an_unmeasured_body_measures_itself(self):
        # Flesh works however it is added; the measured attribute only saves the measurement each evaluation.
        mod = read(SOURCE / "modifiers/intern/MOD_flesh.cc")
        self.assertIn("static void measure_thickness(", mod)
        self.assertNotIn("Measure the body first", mod)
        for name, value in (("THICKNESS_MIN_RATIO", "0.05f"), ("THICKNESS_MAX_RATIO", "4.0f"), ("THICKNESS_SMOOTH", "4")):
            self.assertRegex(mod, name + r" = " + re.escape(value))
        self.assertEqual((logic.THICKNESS_MIN_RATIO, logic.THICKNESS_MAX_RATIO, logic.THICKNESS_SMOOTH_PASSES),
                         (0.05, 4.0, 4))

    def test_the_panel_recommends_flesh_before_subdivision(self):
        # The cage layout: Flesh on the cage's points, Subdivision after it (flesh.rst, Performance).
        mod = read(SOURCE / "modifiers/intern/MOD_flesh.cc")
        self.assertIn('IFACE_("Faster with Subdivision after Flesh")', mod)
        self.assertIn("ELEM(md.type, eModifierType_Subsurf, eModifierType_Multires)", mod)
        self.assertIn("Flesh on the cage, before Subdivision Surface", read(ROOT / "doc/angelo/flesh.rst"))

    def test_no_state_between_frames(self):
        mod = read(SOURCE / "modifiers/intern/MOD_flesh.cc")
        self.assertIn("/*free_runtime_data*/ nullptr", mod)
        self.assertIn("/*depends_on_time*/ nullptr", mod)
        self.assertNotIn("static Array", mod)


if __name__ == "__main__":
    unittest.main()
