# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A finished step whose tool has a report card opens it again from its row (``step_reports``, 2.2.0 UI/UX audit
FX-10).

Evidence: the engine export capture where the agent's own export ended "Done, with problems". The row had a chip and
nothing else, and clicking it opened only the call's raw JSON. Once the report card was closed, or in a later session,
the person had no way back to what went wrong. The same held for the agent's rig check (``angelo_skeleton_check``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from package_isolation import stubbed_modules  # noqa: E402  The package left as it was (no stand-in modules).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_scene, step_reports  # noqa: E402

RIG = {"role": "activity", "call_id": "c1", "tool": "angelo_skeleton_check", "status": "done",
       "result": {"verdict": "fail", "armature": {"handle": "h", "name": "Hero"}, "target": "UNREAL",
                  "format": "FBX"}}


class FakeView:
    _font = _mono = None

    def __init__(self):
        self.drawn = []

    def measure(self, value, size, font=None):
        return len(value) * size * 0.5

    def elide(self, value, width, size=14):
        while value and self.measure(value + "…", size) > width:
            value = value[:-1]
        return value + "…"

    def wrap(self, value, width, size, font, ordered=True):   # Greedy by spaces, with source offsets.
        rows, start, line = [], 0, ""
        for index, word in enumerate(value.split(" ")):
            trial = (line + " " + word) if line else word
            if line and self.measure(trial, size) > width:
                rows.append((line, start))
                start += len(line) + 1
                line = word
            else:
                line = trial
        return rows + [(line, start)]

    def text(self, value, x, y, size, colour):
        self.drawn.append(("text", value, x))

    def stroke(self, *args):
        self.drawn.append(("stroke",) + args[:4])


class WhichStepsTests(unittest.TestCase):
    def test_every_finished_verdict_of_a_tool_with_a_card(self):
        for verdict in ("fail", "warn", "pass", "info"):
            with self.subTest(verdict=verdict):
                step = dict(RIG, result=dict(RIG["result"], verdict=verdict))
                self.assertEqual(step_reports.card_name(step), "skeleton_report_card")

    def test_no_link_where_there_is_no_report(self):
        cases = {"running": dict(RIG, status="running"), "failed": dict(RIG, status="failed"),
                 "queued": dict(RIG, status="queued"), "no verdict": dict(RIG, result={"armature": "Hero"}),
                 "no result": dict(RIG, result=None), "no call id": dict(RIG, call_id=None),
                 "a tool without a card": dict(RIG, tool="angelo_web_export")}
        for name, step in cases.items():
            with self.subTest(name):
                self.assertIsNone(step_reports.card_name(step))

    def test_each_card_module_can_open_from_a_step(self):
        import importlib
        for tool, name in step_reports.CARDS.items():
            with self.subTest(tool):
                source = (ADDON / (name + ".py")).read_text(encoding="utf-8")
                self.assertIn("\ndef from_step(result, context, controller", source)
                self.assertTrue("KIND" in source, name)
                self.assertIn(tool, (ADDON / "chat_titles.py").read_text(encoding="utf-8"), "a step title")
        self.assertIsNotNone(importlib.util.find_spec("angelo_agent.step_reports"))


class LinkTests(unittest.TestCase):
    def test_the_link_is_drawn_before_the_chip_and_its_hit_before_the_rows(self):
        view, state = FakeView(), {"hits": []}
        right = step_reports.link(view, state, RIG, 400, 100, 14)
        label = state["step_report_links"]["c1"]
        self.assertEqual(label, "Show Report")
        self.assertEqual(state["hits"][0][1:], (step_reports.ACTION, "c1"))
        x, _, width, _ = state["hits"][0][0]
        self.assertLessEqual(x + width, 404, "the link ends at the chip's gap")
        self.assertLess(right, x, "the title stops before the link")
        self.assertEqual(state["hit_style"][(step_reports.ACTION, "c1")], "link")

    def test_the_icon_form_draws_a_page_with_the_words_as_its_tooltip(self):
        view, state = FakeView(), {"hits": [], "step_report_form": "icon"}
        right = step_reports.link(view, state, RIG, 400, 100, 14)
        self.assertEqual(state["step_report_links"]["c1"], "icon")
        self.assertNotIn("text", {item[0] for item in view.drawn}, "no words in the row")
        self.assertEqual(right, 400 - 20 - 10)
        self.assertEqual(state["hits"][0][1:], (step_reports.ACTION, "c1"), "still a control, before the row's")
        self.assertEqual(state["hit_labels"][(step_reports.ACTION, "c1")], "Show Report", "its words as a tooltip")

    def test_no_link_leaves_the_row_as_it_was(self):
        view, state = FakeView(), {"hits": []}
        self.assertEqual(step_reports.link(view, state, dict(RIG, status="running"), 400, 100, 14), 400)
        self.assertEqual((view.drawn, state["hits"]), ([], []))

    def test_the_row_draws_it_and_the_chat_dispatches_it(self):
        rows = (ADDON / "chat_rows.py").read_text(encoding="utf-8")
        branch = rows.split('    if role == "activity":\n        status =', 1)[1].split("draw_title(", 1)[0]
        self.assertIn("step_reports.link(view, state, message,", branch)
        self.assertIn("step_rows.form, page, width, size",
                      (ADDON / "chat_blocks.py").read_text(encoding="utf-8"), "one form per chat, before any row")
        view_source = (ADDON / "chat_view.py").read_text(encoding="utf-8")
        self.assertIn('elif action == "%s":' % step_reports.ACTION, view_source)
        self.assertIn("step_reports.open_card(controller, value, context)", view_source)


class FormAndTitleTests(unittest.TestCase):   # FX-11: one form per chat; a title wraps before it is cut.
    def setUp(self):
        from angelo_agent import step_rows
        self.rows = step_rows
        self.problems = dict(RIG, call_id="c2", result=dict(RIG["result"], verdict="fail"))
        self.clean = dict(RIG, result=dict(RIG["result"], verdict="pass"))

    def test_every_report_row_of_a_chat_takes_the_same_form(self):
        view = FakeView()
        rows = [self.clean, self.problems]
        self.assertEqual(self.rows.form(rows, 2000, 14, view), "text", "room for every title beside the words")
        narrow = self.rows.form(rows, 420, 14, view)
        self.assertEqual(narrow, "icon", "the words would cut one title: the icon on every row")
        for row in rows:   # Each row draws the chat's form, whatever its own chip.
            state = {"hits": [], "step_report_form": narrow}
            step_reports.link(view, state, row, 300, 100, 14)
            self.assertEqual(state["step_report_links"][row["call_id"]], "icon")
        self.assertEqual(self.rows.form([dict(RIG, tool="angelo_web_export")], 100, 14), "text",
                         "rows without a report never change it")
        self.assertEqual(self.rows.form(["not a record", None, self.clean], 2000, 14, view), "text",
                         "a message that is no record is skipped, as each row's own guard does")
        source = (ADDON / "chat_blocks.py").read_text(encoding="utf-8")
        self.assertIn('chat_guard.call("Show Report\'s form", step_rows.form,', source, "never stops the chat")

    def test_a_title_its_room_would_cut_wraps_to_a_second_line(self):
        from angelo_agent import activity_text
        view = FakeView()
        title = activity_text.step_title(self.problems)
        wide = self.rows.lay_out(view, self.problems, 2000, 14, 20, {"step_report_form": "text"})
        self.assertNotIn("_title_lines", wide, "a title that fits stays one line")
        narrow = self.rows.lay_out(view, self.problems, 400, 14, 20, {"step_report_form": "icon"})
        lines = narrow["_title_lines"]
        self.assertEqual(len(lines), 2)
        self.assertEqual(" ".join(lines), title, "every word of the title, none elided")
        self.assertEqual(narrow["_title_extra"], 18)
        tight = self.rows.lay_out(view, self.problems, 250, 14, 20, {"step_report_form": "icon"})
        self.assertEqual(len(tight["_title_lines"]), 2, "never more than two lines")
        self.assertTrue(tight["_title_lines"][1].endswith("…"), "the rest elided only past two lines")

    def test_a_step_folded_into_a_group_takes_the_layout_for_its_indent(self):
        view = FakeView()
        laid = self.rows.lay_out(view, self.problems, 400, 14, 20, {"step_report_form": "icon"})
        lines, extra = laid["_title_grouped"]
        self.assertGreaterEqual(len(lines), len(laid["_title_lines"]), "the indent leaves the title less room")
        folded, height = self.rows.grouped(laid, 100)
        self.assertTrue(folded["_grouped"])
        self.assertEqual((folded["_title_lines"], folded["_title_extra"]), (lines, extra))
        self.assertEqual(height, 100 - laid["_title_extra"] + extra)
        plain, same = self.rows.grouped({"role": "thinking"}, 50)
        self.assertEqual((plain, same), ({"role": "thinking", "_grouped": True}, 50))
        source = (ADDON / "chat_rows.py").read_text(encoding="utf-8")
        self.assertIn("message, height = step_rows.grouped(message, height)", source.split("def group_blocks", 1)[1])

    def test_the_row_lays_out_and_draws_the_wrapped_title(self):
        rows = (ADDON / "chat_rows.py").read_text(encoding="utf-8")
        self.assertIn("step_rows.lay_out(view, message, width, size, line_height, state)", rows)
        self.assertIn("step_rows.draw_title(view, message, label,", rows)
        self.assertIn("top - ROW - extra", rows, "the row's hit covers both lines")


class OpenTests(unittest.TestCase):
    def _open(self, messages, active=False):
        host = SimpleNamespace(requested=[], closed=[])
        card_host = SimpleNamespace(is_active=lambda kind: active, close=host.closed.append,
                                    request=lambda card, scope=None: host.requested.append((card, scope)),
                                    pump=lambda ready: None)
        controller = SimpleNamespace(state={"messages": messages})
        context = SimpleNamespace(scene="the scene")
        built = []

        class Card:
            def __init__(self, *args):
                built.append(args)
        module = SimpleNamespace(KIND="k", from_step=lambda result, ctx, owner: Card(result["armature"]["name"], ctx.scene))
        with mock.patch.dict(sys.modules, {"bpy": SimpleNamespace(context=context),
                                           "angelo_agent.card_host": card_host}), \
                mock.patch("angelo_agent.card_host", card_host, create=True), \
                mock.patch("importlib.import_module", return_value=module), \
                mock.patch.object(card_scene, "resolve", lambda ctx: ("scope of", ctx.scene)):
            opened = step_reports.open_card(controller, "c1", context)
        return opened, host, built

    def test_it_opens_the_steps_own_card(self):
        opened, host, built = self._open([{"role": "user", "text": "x"}, RIG])
        self.assertTrue(opened)
        self.assertEqual(built, [("Hero", "the scene")])
        self.assertEqual([scope for _card, scope in host.requested], [("scope of", "the scene")],
                         "bound to the scene its report reads (W-20)")
        self.assertEqual(host.closed, [])

    def test_an_open_card_of_its_kind_is_replaced(self):
        _, host, _ = self._open([RIG], active=True)
        self.assertEqual(host.closed, ["replaced"])

    def test_a_step_that_is_gone_or_has_no_report_opens_nothing(self):
        for messages in ([], [dict(RIG, status="running")], [dict(RIG, call_id="other")]):
            with self.subTest(messages=messages):
                opened, host, _ = self._open(messages)
                self.assertFalse(opened)
                self.assertEqual(host.requested, [])


def _scene_queries(resolve):
    """``angelo_agent.scene_queries`` stubbed where ``from . import scene_queries`` finds it: in ``sys.modules`` and, once
    an earlier test imported the real module, as the package's attribute (which that import reads first); any submodule
    first imported inside the block (such as ``card_identity``) is unwound from the package along with ``sys.modules``."""
    import contextlib
    stub = SimpleNamespace(resolve_object=resolve)
    stack = contextlib.ExitStack()
    stack.enter_context(stubbed_modules({"angelo_agent.scene_queries": stub}))
    stack.enter_context(mock.patch("angelo_agent.scene_queries", stub, create=True))
    return stack


class SkeletonFromStepTests(unittest.TestCase):
    def test_the_rig_check_step_opens_the_rig_card_for_its_armature(self):
        # The rig the step checked, by its handle in the scene the window shows (W-20 r1 MUST-7: by name, a namesake
        # or another scene's rig was checked again).
        from angelo_agent import skeleton_report_card as cards
        scene = object()
        context = SimpleNamespace(scene=scene, window=SimpleNamespace(scene=scene))
        rig = SimpleNamespace(name="Hero Renamed", type="ARMATURE")
        found = {"h": rig}

        def resolve(window, handle):
            if handle not in found:
                raise ValueError("Use an exact observed scene object handle")
            return found[handle]
        with mock.patch("angelo_agent.live_target.scene_ref", lambda value: (lambda: value)), \
                _scene_queries(resolve):
            with mock.patch.object(cards.SkeletonReportCard, "run", lambda self: None):
                card = cards.from_step(RIG["result"], context)
                self.assertEqual((card.armature_name, card.target, card.fmt), ("Hero Renamed", "UNREAL", "FBX"))
                self.assertIs(card.scene_ref(), scene)
                self.assertEqual(cards.from_step(dict(RIG["result"], format="OBJ"), context).fmt, "AUTO")
                gone = dict(RIG["result"], armature={"handle": "other", "name": "Hero"})
                self.assertIsNone(cards.from_step(gone, context), "gone or another scene's: no report")
                self.assertIsNone(cards.from_step(RIG["result"], SimpleNamespace(scene=scene, window=None)))
        self.assertIsNone(cards.from_step({"verdict": "fail", "target": "UNREAL"}, context))
        self.assertIsNone(cards.from_step(dict(RIG["result"], target="CRYENGINE"), context))

    RECORDED = dict(RIG["result"], verdict="warn", passed=["single_root", "not_a_check"], findings=[
        {"check": "leaf_bones", "status": "warn", "source": "facts", "looked_for": "no leaf bones",
         "found": "leaf bones (2): 'a_end', 'b_end'", "fix": "Untick Add Leaf Bones"}])

    def _expired(self, cards, result):
        scene = object()
        context = SimpleNamespace(scene=scene, window=SimpleNamespace(scene=scene))

        def stale(window, handle):
            raise RuntimeError("Scene object handle expired after document load/Undo ID replacement; search again")
        with mock.patch("angelo_agent.live_target.scene_ref", lambda value: (lambda: value)), \
                _scene_queries(stale):
            return cards.from_step(result, context)

    def test_a_stale_handle_shows_the_findings_the_step_recorded(self):
        # W-20 r2 MUST-4: after Undo or in a later session the handle expires; Show Report then showed nothing.
        from angelo_agent import skeleton_report_card as cards
        with mock.patch.object(cards.SkeletonReportCard, "run", side_effect=AssertionError("checked again")):
            card = self._expired(cards, self.RECORDED)
        self.assertTrue(card.recorded)
        self.assertEqual((card.armature_name, card.target, card.fmt), ("Hero", "UNREAL", "FBX"))
        self.assertEqual(card.report["verdict"], "warn")
        self.assertEqual([(f["check"], f["status"]) for f in card.report["findings"]],
                         [("leaf_bones", "warn"), ("single_root", "pass")], "an unknown passed name is left out")
        host = SimpleNamespace(redraw=lambda: None, close=lambda *a: None)
        for action, value in (("again", None), ("target", "GODOT"), ("format", "GLB")):
            card.act(action, value, host)   # Nothing to check again: the card stays as recorded.
        self.assertEqual((card.target, card.fmt, card.report["verdict"]), ("UNREAL", "FBX", "warn"))

    def test_a_stale_handle_without_usable_findings_opens_nothing(self):
        from angelo_agent import skeleton_report_card as cards
        for result in (RIG["result"],   # No findings recorded.
                       dict(self.RECORDED, findings=[{"check": "made_up", "status": "warn"}]),
                       dict(self.RECORDED, findings=[{"check": "leaf_bones", "status": "pass"}]),
                       dict(self.RECORDED, format="AUTO"), dict(self.RECORDED, verdict="odd")):
            with self.subTest(result=result):
                self.assertIsNone(self._expired(cards, result))

    def test_check_again_reads_the_held_armature_never_its_name(self):
        # W-20 r2 MUST-4: the card held only the rig's name, so Check Again could report a namesake or a replacement.
        from angelo_agent import skeleton_report_card as cards, skeleton_check_host
        class Rig:   # Equal only to itself, as Blender's blocks are (SimpleNamespace compares its fields).
            name, type = "Hero", "ARMATURE"
        rig, namesake = Rig(), Rig()
        scene = SimpleNamespace(objects=[namesake, rig])
        seen = []

        def report(scene_, armature, target, fmt="AUTO"):
            seen.append(armature)
            return {"verdict": "pass", "format": "GLB", "findings": []}
        held = SimpleNamespace(rig=rig)
        with mock.patch.object(skeleton_check_host, "report", report):
            card = cards.SkeletonReportCard(rig, lambda: scene, "GODOT")
            card.armature = SimpleNamespace(get=lambda: held.rig, last="Hero", name="Hero", __bool__=lambda: True)
            card.run()
            self.assertIs(seen[-1], rig)
            self.assertIsNone(card.error)
            scene.objects.remove(rig)   # Another scene's now: refused, never the namesake left here.
            card.run()
            self.assertIsNone(card.report)
            self.assertIn("no longer in this scene", card.error)
            held.rig = None   # Deleted.
            card.run()
            self.assertIn("is gone", card.error)
        self.assertEqual(seen, [rig], "a refusal reads nothing")


if __name__ == "__main__":
    unittest.main()
