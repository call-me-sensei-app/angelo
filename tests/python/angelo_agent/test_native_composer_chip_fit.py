# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Retained composer chips fit their band and stay accessible after the waiting draft gives way."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import (canvas_rtl, chat_band_overflow, chat_goal, chat_key_arming, chat_layout, composer_chips,
                          goal_state, planning_card, rtl_format)  # noqa: F401
from angelo_agent.chat_hit_testing import clip_rect


class View:
    LINE = (0.4, 0.4, 0.4, 1.0)
    MUTED = (0.6, 0.6, 0.6, 1.0)

    def measure(self, value, size=12, *args, **kwargs):
        return len(value) * size / 2

    def elide(self, value, width, size):
        return canvas_rtl.elide(value, lambda part: len(part) * size / 2, width)

    def shape(self, *args):
        pass

    text = icon = shape


class ComposerChips(unittest.TestCase):
    def setUp(self):
        gpu = mock.patch.dict(sys.modules, {"gpu": NS(state=NS(blend_set=lambda mode: None))})
        gpu.start()
        self.addCleanup(gpu.stop)

    def test_a_reduced_composer_keeps_every_attachment_clear_of_the_toolbar(self):
        for width, height, references in ((84, 117, 1), (76, 128, 4), (151, 179, 3), (243, 202, 4)):
            with self.subTest(width=width, height=height, references=references):
                refs = [dict(name=f"terrain-{index}.obj", mime="application/octet-stream", bytes=2048)
                        for index in range(references)]
                controller = NS(attachments=refs, state={"id": "attachment-chat"})
                with mock.patch.object(composer_chips, "status_rows", return_value=()):
                    rows = composer_chips.count(controller, width)
                    geometry = chat_layout.composer_layout(width, attachment_rows=rows)
                    geometry["compact"] = True
                    visible_height = composer_chips.compact_height(controller, height, geometry, rows)
                    state = {}

                    def draw():
                        state.update(hits=[], focus_only=[])
                        composer_chips.draw(View(), state, controller, geometry, visible_height, width, rows)

                    draw()
                    band = state["chip_tray"]["rect"]
                    self.assertGreaterEqual(band[1], geometry["toolbar_y"] + chat_layout.BUTTON / 2)
                    self.assertEqual(clip_rect(band, (0, 0, width, height)), band)
                    self.assertTrue(state["hits"])
                    self.assertEqual({value for _, action, value in state["hits"] + state["focus_only"]
                                      if action == "remove_reference"}, set(range(references)))
                    if state["chip_tray"]["max_scroll"]:
                        event = NS(type="WHEELDOWNMOUSE")
                        redraw = mock.Mock()
                        self.assertTrue(composer_chips.wheel(event, state, NS(tag_redraw=redraw),
                                                            band[0] + 1, band[1] + 1, 1))
                        redraw.assert_called_once()
                    # Tab moves the same focus in the real canvas, and the next draw brings its chip wholly into view.
                    for value in reversed(range(references)):
                        state["focus"] = ("remove_reference", value)
                        draw()
                        hit, = [rect for rect, action, payload in state["hits"]
                                if (action, payload) == state["focus"]]
                        self.assertEqual(hit[3], composer_chips.COMPACT_HEIGHT)
                        self.assertEqual(clip_rect(hit, band), hit)

    def test_a_chosen_tool_and_an_image_keep_separate_controls_in_one_column(self):
        controller = NS(attachments=[dict(name="floodplain.png", mime="image/png", bytes=2048)],
                        chosen_tools=[{}], state={"id": "attachment-chat"})
        width, height = 91, 121
        with mock.patch.object(composer_chips, "status_rows", return_value=()), \
                mock.patch.object(composer_chips.chosen_tools, "chip", return_value=("Fit to target", "Tool")):
            rows = composer_chips.count(controller, width)
            self.assertEqual(rows, 2)
            geometry = dict(chat_layout.composer_layout(width, attachment_rows=rows), compact=True)
            fitted = composer_chips.compact_height(controller, height, geometry, rows)
            state = dict(hits=[], focus_only=[])
            composer_chips.draw(View(), state, controller, geometry, fitted, width, rows)
        hits = {(action, value): rect for rect, action, value in state["hits"]}
        self.assertIsNone(clip_rect(hits["open_reference", 0], hits["remove_reference", 0]))
        self.assertIn(("remove_chosen", 0), [(action, value) for _, action, value in state["focus_only"]])

    def test_connected_composer_budgets_retained_rows_after_the_live_draft(self):
        for width, height, count in ((130, 180, 2), (84, 117, 3), (244, 168.5, 5)):
            with self.subTest(width=width, height=height, count=count):
                state, geometry = self.draw_tray(width, height, count, waiting=False)
                band, card_top = state["chip_tray"]["rect"], state["card_top"]
                self.assertFalse(geometry.get("compact"), "the connected draft still has its field")
                self.assertGreater(band[1], composer_chips.tray_bottom(geometry))
                self.assertLessEqual(card_top, height)
                self.assertGreater(state["chip_tray"]["max_scroll"], 0)
                self.assertEqual(clip_rect(band, (0, 0, width, height)), band)
                self.assertTrue(state["hits"])
                self.assertTrue(all(clip_rect(rect, (0, 0, width, height)) == rect for rect, *_ in state["hits"]))

    def test_hidden_attachment_cannot_be_removed_by_press_repeat_or_release(self):
        for kind in ("RET", "SPACE"):
            for paint, arm_before_wheel, repeat in (
                    (False, False, True), (True, False, True), (False, True, False), (True, True, False)):
                with self.subTest(key=kind, paint=paint, arm_before_wheel=arm_before_wheel, repeat=repeat):
                    refs = [dict(name=f"scene-{index}.blend", mime="application/octet-stream", bytes=2048)
                            for index in range(3)]
                    controller = NS(attachments=list(refs), state={"id": "retained"})
                    state = {}
                    target = ("remove_reference", 0)

                    def draw():
                        self.draw_tray(84, 98, 3, waiting=False, state=state, controller=controller)

                    def dispatch(action, index):
                        if action == "remove_reference":
                            controller.attachments.pop(index)

                    def key(key_type, value="PRESS", repeat=False):
                        event = NS(type=key_type, value=value, shift=False, ctrl=False, alt=False, oskey=False,
                                   is_repeat=repeat)
                        chat_key_arming.key(event, state, lambda: None, controller, dispatch)

                    draw()
                    key("TAB")
                    draw()
                    self.assertEqual(state["focus"], target)
                    self.assertIn(target, [hit[1:] for hit in state["hits"]])
                    if arm_before_wheel:
                        key(kind)
                    band = state["chip_tray"]["rect"]
                    self.assertTrue(composer_chips.wheel(NS(type="WHEELDOWNMOUSE"), state, NS(tag_redraw=lambda: None),
                                                        band[0] + 1, band[1] + 1, 1))
                    if paint:
                        draw()
                        self.assertNotIn(target, [hit[1:] for hit in state["hits"]])
                        self.assertIn(target, [hit[1:] for hit in state["focus_only"]])
                    if not arm_before_wheel:
                        key(kind)
                    if repeat:
                        key(kind, repeat=True)
                    key(kind, "RELEASE")
                    self.assertEqual(controller.attachments, refs, "only drawn chip hits can dispatch a removal")
                    if arm_before_wheel:
                        draw()
                        key(kind)
                    draw()
                    self.assertIn(target, [hit[1:] for hit in state["hits"]], "the band's draw reveals the focused chip")

    def test_goal_and_plan_status_rows_keep_retained_controls_reachable_in_an_84x117_tray(self):
        """Real status rows (not stubbed out) in a 16-unit tray below a 20-unit transcript line."""
        goal = goal_state.new("Finish facade", goal_state.CHAT_BAR)
        goal["status"] = goal_state.PAUSED
        cases = (
            ("goal", dict(approval="ASK", planning=False), (goal, None), None,
             ("goal", None), ("goal_action", "resume")),
            ("plan", dict(approval="READ_ONLY", planning=True), (None, None), None,
             ("plan_chip_stop", ("planning", "status-chat")), None),
            ("chosen_plan", dict(approval="ASK", planning=False), (None, None), ("call-p", "Facade pass"),
             ("plan_chip_dismiss", "call-p"), ("plan_chip_revise", "call-p")),
            ("goal_and_plan", dict(approval="READ_ONLY", planning=True), (goal, None), None,
             ("goal", None), ("goal_action", "resume")),
        )
        for name, options, goal_pair, chosen, expected_stop, overflow_pill in cases:
            with self.subTest(case=name):
                refs = [dict(name="facade.png", mime="image/png", bytes=2048)]
                controller = NS(attachments=list(refs), chosen_tools=[],
                                state={"id": "status-chat", "messages": [], "options": dict(options)})
                state = {}
                with mock.patch.object(chat_goal, "_goal_and_pending", return_value=goal_pair), \
                        mock.patch.object(planning_card, "_chosen", return_value=chosen), \
                        mock.patch.object(composer_chips, "_picture"):
                    rows = composer_chips.count(controller, 84)
                    geometry = chat_layout.composer_layout(84, 1, rows)
                    # 117 logical height minus a 20-unit transcript line leaves 97 for the composer -> 16-unit tray.
                    visible = composer_chips.fit_height(controller, geometry, 97, geometry["rect"][3], rows, 1, 20, 0, False)

                    def draw():
                        state.update(hits=[], focus_only=[])
                        composer_chips.draw(View(), state, controller, geometry, visible, 84, rows)
                        state["hits"].append(((4, 28, 28, 28), "attach", None))

                    draw()
                    band = state["chip_tray"]["rect"]
                    self.assertEqual(band[3], composer_chips.MIN_CHIP_HEIGHT)
                    stops = [hit[1:] for hit in state["hits"] + state["focus_only"]]
                    self.assertIn(("remove_reference", 0), stops)
                    self.assertIn(("open_reference", 0), stops)
                    self.assertIn(expected_stop, stops)
                    # Wheel scrolls the attachment into live hits and Return dispatches removal.
                    for _ in range(rows):
                        composer_chips.wheel(NS(type="WHEELDOWNMOUSE"), state, NS(tag_redraw=lambda: None),
                                             band[0] + 1, band[1] + 1, 1)
                    draw()
                    self.assertIn(("remove_reference", 0), [hit[1:] for hit in state["hits"]])
                    removed = []
                    state["focus"] = ("remove_reference", 0)
                    draw()
                    for value in ("PRESS", "RELEASE"):
                        chat_key_arming.key(NS(type="RET", value=value, shift=False, ctrl=False, alt=False, oskey=False,
                                               is_repeat=False), state, lambda: None, controller,
                                            lambda action, payload: removed.append((action, payload)))
                    self.assertEqual(removed, [("remove_reference", 0)])
                    from angelo_agent import grant_guard
                    state["band_overflow"] = {"tray_shown": composer_chips.reachable(state, 84, 117)}
                    rows_out = chat_band_overflow.rows(View(), state, controller, 84)
                    overflow = {(row["action"], row["value"]) if row["action"] != "popup_add_composer" else row["value"]
                                for row in rows_out}
                    if overflow_pill is not None:
                        self.assertIn(overflow_pill, overflow)
                        if overflow_pill[0] in grant_guard.SHIELDED:
                            self.assertIn(overflow_pill, {(row["action"], row["value"]) for row in rows_out},
                                          "shielded overflow controls keep their native shielded action name")
                    self.assertNotIn(("remove_reference", 0), overflow)

    def test_crushed_tray_below_minimum_height_exposes_every_retained_control_in_overflow(self):
        from angelo_agent import grant_guard
        goal = goal_state.new("Finish facade", goal_state.CHAT_BAR)
        refs = [dict(name="facade.png", mime="image/png", bytes=2048)]
        controller = NS(attachments=refs, chosen_tools=[{}],
                        state={"id": "tiny-chat", "messages": [],
                               "options": {"approval": "READ_ONLY", "planning": True}})
        geometry = dict(chat_layout.composer_layout(84, 1, 3), chip_height=10, chip_compact=True)
        state = dict(hits=[], focus_only=[])
        with mock.patch.object(chat_goal, "_goal_and_pending", return_value=(None, goal)), \
                mock.patch.object(composer_chips.chosen_tools, "chip", return_value=("Fit to target", "Tool")):
            composer_chips.draw(View(), state, controller, geometry, geometry["rect"][3], 84, 3)
            self.assertNotIn("chip_tray", state)
            state["band_overflow"] = {"tray_shown": composer_chips.reachable(state, 84, 70)}
            rows_out = chat_band_overflow.rows(View(), state, controller, 84)
        overflow = {(row["action"], row["value"]) if row["action"] != "popup_add_composer" else row["value"]
                    for row in rows_out}
        self.assertIn(("goal", None), overflow)
        self.assertIn(("goal_action", "discard"), overflow)
        stop = ("plan_chip_stop", ("planning", "tiny-chat"))
        self.assertIn(stop, overflow)
        self.assertIn(stop, {(row["action"], row["value"]) for row in rows_out},
                      "Stop planning keeps its shielded action name in overflow")
        self.assertIn(stop[0], grant_guard.SHIELDED)
        self.assertIn(("open_reference", 0), overflow)
        self.assertIn(("remove_reference", 0), overflow)
        self.assertIn(("remove_chosen", 0), overflow)

    def draw_tray(self, width, height, count, waiting, state=None, controller=None):
        state = {} if state is None else state
        if controller is None:
            refs = [dict(name=f"reference-{index}.txt", mime="text/plain", bytes=2048) for index in range(count)]
            controller = NS(attachments=refs, state={"id": "retained"})
        with mock.patch.object(composer_chips, "status_rows", return_value=()), \
                mock.patch.object(composer_chips, "_picture"):
            rows = composer_chips.count(controller, width)
            geometry = chat_layout.composer_layout(width, attachment_rows=rows)
            box = geometry["rect"]
            visible = composer_chips.fit_height(controller, geometry, height, box[3], rows, 1, 22, 0, waiting)
            state.update(hits=[], focus_only=[], card_top=geometry["rect"][1] + visible)
            composer_chips.draw(View(), state, controller, geometry, visible, width, rows)
            state["hits"].append(((4, 28, 28, 28), "attach", None))
        return state, geometry


if __name__ == "__main__":
    unittest.main()
