# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's launch asks about a hidden session on Angelo's card (UI audit 2.2.0 MW-3), never the platform's dialog
unless the card can't show: ``headless_busy_card`` (layout, buttons, keys), ``headless_window_lock.Choice`` (End it and
Quit) and ``headless_window_busy`` (the launch's side, and its fallback). Contract: doc/angelo/mcp_headless_window.rst,
"The person's launch". The card in Angelo itself, with captures: test_blender_headless_busy_card.py."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from test_native_notice_cards import VIEW, PlanChecks, flat  # noqa: E402
from angelo_agent import card_kit as kit  # noqa: E402
from angelo_agent import headless_busy_card as card_module, headless_window_busy as busy  # noqa: E402
from angelo_agent import headless_window_lock as lock, headless_window_signal as requests  # noqa: E402

REGIONS = ((1024, 700), (640, 420), (1920, 1080))


class Actions:
    def __init__(self):
        self.calls = []

    def quit(self):
        self.calls.append("quit")

    def end(self):
        self.calls.append("end")


def card(busy=True, platform="darwin", app="Claude Code"):
    actions = Actions()
    return card_module.BusyCard(app, busy, actions, platform), actions


class CardTests(unittest.TestCase, PlanChecks):
    def phases(self):
        for made, phase in ((card(True), card_module.ASK), (card(False, "win32"), card_module.ASK),
                            (card(False, "darwin"), card_module.ASK), (card(True), card_module.ENDING),
                            (card(True), card_module.FAILED)):
            made[0].set_phase(phase)
            yield made[0]

    def test_every_phase_fits_every_window_at_every_scale(self):
        for each in self.phases():
            for region in REGIONS:
                for scale in (1.0, 2.0):
                    with self.subTest(phase=each.phase, busy=each.busy, region=region, scale=scale):
                        self.check_plan(each.layout(VIEW, region[0], region[1], scale, kit.UiState()), region)

    def test_one_place_for_every_state(self):
        """2.2.0 audit MW-8: centred as it asks, and its top stays put as it turns to Ending or could-not-end."""
        for region in REGIONS:
            for scale in (1.0, 2.0):
                each = card(True)[0]
                tops = []
                for phase in (card_module.REVEALING, card_module.ASK, card_module.ENDING, card_module.FAILED):
                    each.set_phase(phase)
                    x, y, w, h = each.layout(VIEW, region[0], region[1], scale, kit.UiState()).card
                    tops.append(round(y + h, 3))
                    self.assertAlmostEqual(x + w / 2, region[0] / 2, delta=1.0, msg="centred across")
                with self.subTest(region=region, scale=scale):
                    self.assertEqual(len(set(tops)), 1, tops)
        x, y, w, h = card(True)[0].layout(VIEW, 1024, 700, 1.0, kit.UiState()).card
        self.assertAlmostEqual(y + h / 2, 350, delta=1.0, msg="the asking card is centred down the view too")

    def test_the_choices_are_the_platform_dialogs_and_name_what_they_act_on(self):
        """2.2.0 audit MW-7: German showed "Arbeit beenden" beside Blender's "Beenden" for a bare "Quit"."""
        self.assertEqual((card_module.END, card_module.QUIT), (lock.END_LABEL, lock.QUIT_LABEL))
        self.assertEqual((lock.END_LABEL, lock.QUIT_LABEL), ("End That Work", "Quit This Launch"))
        labels = [label for _, label, _ in card(True)[0].buttons()]
        self.assertEqual(labels, ["End That Work", "Quit This Launch"])

    def test_the_backdrop_covers_the_view_beneath_everything(self):
        plan = card()[0].layout(VIEW, 1024, 700, 1.0, kit.UiState())
        self.assertEqual(plan.ops[0][0], "screen", "RTL-exempt full-region backdrop")
        self.assertEqual(plan.ops[0][1][:2], ("shape", (0, 0, 1024, 700)), "nothing of this launch shows behind it")
        self.assertEqual(plan.ops[0][1][2][3], 1.0, "opaque")

    def test_backdrop_draws_unmirrored_opaque_in_rtl(self):
        from angelo_agent import canvas_rtl, ui_text
        shapes = []
        noop = lambda *_args: None
        fake_gpu = SimpleNamespace(
            state=SimpleNamespace(blend_set=noop),
            matrix=SimpleNamespace(push=noop, pop=noop, translate=noop, scale=noop),
        )
        view = SimpleNamespace(shape=lambda *args: shapes.append((args, canvas_rtl.mirrored())))
        busy_card = card()[0]
        plan = busy_card.layout(VIEW, 1024, 700, 1.0, kit.UiState())
        with mock.patch.dict(sys.modules, {"gpu": fake_gpu}), mock.patch.object(ui_text, "is_rtl", return_value=True):
            from angelo_agent import card_draw
            with mock.patch.object(card_draw, "gpu", fake_gpu):
                canvas_rtl.begin(1024.0)
                try:
                    self.assertTrue(canvas_rtl.mirrored())
                    card_draw._op(view, plan.ops, 0, plan.ops[0], [])
                    self.assertTrue(canvas_rtl.mirrored())
                finally:
                    canvas_rtl.end()
        self.assertEqual(shapes, [((0, 0, 1024, 700, busy_card.backdrop, 0), False)])

    def test_busy_offers_end_it_and_quit_with_quit_the_primary_answer(self):
        each = card(True)[0]
        self.assertEqual([(a, s) for a, _, s in each.buttons()], [("end", "secondary"), ("quit", "primary")])
        plan = each.layout(VIEW, 1024, 700, 1.0, kit.UiState())
        self.assertEqual({action for _, action, _ in plan.hits}, {"end", "quit"})
        self.assertIn("Claude Code", flat(plan))

    def test_an_unreachable_holder_is_only_told_with_the_platforms_way_out(self):
        windows, mac = card(False, "win32")[0], card(False, "darwin")[0]
        self.assertEqual([a for a, _, _ in windows.buttons()], ["quit"])
        self.assertIn("Task Manager", windows.headline()[1])
        self.assertIn("Activity Monitor", mac.headline()[1])

    def test_ending_shows_a_spinner_and_no_buttons_and_failed_offers_quit(self):
        each = card(True)[0]
        each.set_phase(card_module.ENDING)
        self.assertTrue(each.animated)
        self.assertEqual(each.buttons(), [])
        self.assertTrue(any(op[0] == "spinner" for op in each.layout(VIEW, 1024, 700, 1.0, kit.UiState()).ops))
        each.set_phase(card_module.FAILED)
        self.assertEqual([a for a, _, _ in each.buttons()], ["quit"])
        self.assertIn("still working for Claude Code", each.headline()[1])

    def test_escape_and_return_quit_and_only_a_choice_ends(self):
        each, actions = card(True)
        self.assertEqual((each.cancel_action, each.default_action), ("quit", "quit"),
                         "Escape and a bare Return leave the work running: a stray key never ends it")
        each.act("end", None, None)
        self.assertEqual((actions.calls, each.phase), (["end"], card_module.ENDING))
        each.act("quit", None, None)
        self.assertEqual(actions.calls, ["end"], "no Quit while the work is ending")
        held, held_actions = card(False)
        held.act("end", None, None)
        self.assertEqual(held_actions.calls, [], "an unreachable holder can't be ended from here")
        held.act("quit", None, None)
        self.assertEqual(held_actions.calls, ["quit"])

    def test_without_a_name_it_says_an_app(self):
        self.assertIn("an app", card(True, app=None)[0].headline()[0])

    def test_the_card_says_what_the_platform_dialog_says(self):
        for busy_case, platform in ((True, "win32"), (False, "win32"), (False, "darwin")):
            said = []
            lock.ask("Codex", busy=busy_case, platform="win32",
                     dialog=lambda text, keep, end: said.append(text) or False) if platform == "win32" else \
                lock.ask("Codex", busy=busy_case, platform="darwin",
                         run=lambda command, **_: said.append(command[2]) or mock.Mock(returncode=1, stdout=""))
            with self.subTest(busy=busy_case, platform=platform):
                self.assertIn(card(busy_case, platform, "Codex")[0].headline()[1].replace('"', '\\"'), said[0])
        said = []   # A failed End That Work, after the dialog asked: the card's own could-not-end words.
        lock.ask("claude-code", failed=True, platform="win32", dialog=lambda text, keep, end: said.append((text, end)))
        failed = card(True, "win32", "claude-code")[0]
        failed.set_phase(card_module.FAILED)
        self.assertEqual(said, [(failed.headline()[1], None)], "Quit This Launch only, never End again")
        self.assertIn("Claude Code", said[0][0], "the app's name, never its label (break-it delta2 NIT-3)")


class ChoiceTests(unittest.TestCase):
    def make(self, busy=True, live=True, ends_after=None, sends=True):
        self.sent, self.clock, self.takes = [], [0.0], 0

        def take():
            self.takes += 1
            return ends_after is not None and self.clock[0] >= ends_after

        def send(request):
            self.sent.append(request)
            return sends
        return lock.Choice("Claude Code", busy, lambda: live, send, take, lambda: self.clock[0])

    def run_steps(self, choice):
        choice.end()
        while (outcome := choice.step()) is None:
            self.clock[0] += 0.25
        return outcome

    def test_quit_withdraws_the_reveal_only_for_a_live_busy_session(self):
        choice = self.make()
        choice.quit()
        self.assertEqual(self.sent, [requests.CANCEL])
        self.make(busy=False).quit()
        self.assertEqual(self.sent, [], "an unverified holder is never signalled")
        self.make(live=False).quit()
        self.assertEqual(self.sent, [])

    def test_end_stops_and_saves_first_and_the_folder_is_this_launchs(self):
        choice = self.make(ends_after=3.0)
        self.assertEqual(self.run_steps(choice), "ended")
        self.assertEqual(self.sent, [requests.END])

    def test_a_session_that_wont_end_is_ended_harder_only_after_its_time_to_save(self):
        choice = self.make(ends_after=lock.END_SECONDS + 1.0)
        self.assertEqual(self.run_steps(choice), "ended")
        self.assertEqual(self.sent, [requests.END, requests.KILL])
        self.assertGreaterEqual(self.clock[0], lock.END_SECONDS)

    def test_one_that_never_ends_is_kept_and_said(self):
        choice = self.make(ends_after=None)
        self.assertEqual(self.run_steps(choice), "kept")
        self.assertEqual(self.sent, [requests.END, requests.KILL])

    def test_an_unverified_holder_is_never_ended(self):
        choice = self.make(busy=False, ends_after=None)
        self.assertEqual(self.run_steps(choice), "kept")
        self.assertEqual(self.sent, [])


class LaunchTests(unittest.TestCase):
    def setUp(self):
        busy._state.update(choice=None, card=None, since=None, acted=False, maximized=False, platform="darwin")
        self.addCleanup(busy._state.update, choice=None, card=None, acted=False)
        self.exits = []
        patcher = mock.patch.object(busy, "_exit", side_effect=lambda: self.exits.append("exit"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def choice(self, outcome="ended", revealing=False):
        choice = mock.Mock(app="Claude Code", busy=True, revealing=revealing)
        choice.step.side_effect = [None, None, outcome]
        busy._state["choice"] = choice
        busy._state.update(fell_back=False, frames=0, asked_at=None, acted=False)
        return choice

    def timers(self):
        """A stand-in bpy whose timers the test runs: the followed steps run as the app's timers run them."""
        registered = []
        fake = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(
            register=lambda function, first_interval=0: registered.append(function))))
        return registered, mock.patch.dict(sys.modules, {"bpy": fake})

    def run_timers(self, registered):
        while registered:
            function = registered.pop(0)
            if function() is not None:
                registered.append(function)

    def test_a_normal_launch_waits_for_nothing(self):
        self.assertFalse(busy.waiting())

    def test_quit_withdraws_and_exits(self):
        choice = self.choice()
        busy._quit()
        choice.quit.assert_called_once_with()
        self.assertEqual(self.exits, ["exit"])

    def test_closing_the_window_without_an_answer_counts_as_quit_once(self):
        choice = self.choice()
        busy._closed()
        busy._closed()
        choice.quit.assert_called_once_with()

    def test_end_it_followed_to_a_fresh_launch(self):
        self.choice("ended")
        with mock.patch.object(busy, "_restart") as restart:
            self.assertEqual(busy._follow(), busy.STEP)
            self.assertEqual(busy._follow(), busy.STEP)
            self.assertIsNone(busy._follow())
        restart.assert_called_once_with()

    def test_an_end_that_fails_says_so_on_the_card(self):
        self.choice("kept")
        each = card(True)[0]
        busy._state["card"] = each
        for _ in range(3):
            busy._follow()
        self.assertEqual(each.phase, card_module.FAILED)

    def test_the_platform_dialog_asks_when_the_card_cant(self):
        choice = self.choice("ended")
        with mock.patch.object(lock, "ask", return_value=False) as ask:
            busy._fallback()
        ask.assert_called_once_with("Claude Code", busy=True)
        choice.quit.assert_called_once_with()
        choice = self.choice("ended")
        registered, fake = self.timers()
        with fake, mock.patch.object(lock, "ask", return_value=True), mock.patch.object(busy, "_restart") as restart, \
                mock.patch.object(busy.time, "sleep", side_effect=AssertionError("waited on the main thread")):
            busy._fallback()
            self.run_timers(registered)   # Break-it NIT-3: End That Work followed on a timer, never a sleep loop.
        choice.end.assert_called_once_with()
        restart.assert_called_once_with()

    def test_after_the_dialog_a_failed_end_is_told_then_the_launch_ends(self):
        choice = self.choice("kept")
        registered, fake = self.timers()
        with fake, mock.patch.object(lock, "ask", side_effect=[True, None]) as ask:
            busy._fallback()
            self.run_timers(registered)
        self.assertEqual(ask.call_args_list, [mock.call("Claude Code", busy=True), mock.call("Claude Code", failed=True)])
        self.assertEqual(self.exits, ["exit"])

    def test_only_a_delivered_reveal_says_it_comes_up(self):
        """Break-it delta2 S5: one that can't be reached is said so at once, and the folder freeing is still followed."""
        for delivered, phase in ((True, card_module.REVEALING), (False, card_module.ASK)):
            with self.subTest(delivered=delivered):
                timers = []
                fake = SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(
                    register=lambda function, first_interval=0: timers.append(function))),
                    types=SimpleNamespace(SpaceView3D=SimpleNamespace(draw_handler_add=lambda *a: "handle")))
                host, built = SimpleNamespace(register=lambda: None), []
                view = SimpleNamespace(reload_fonts=lambda: None)
                tabs = SimpleNamespace(no_startup_build=lambda: built.append(False))
                choice = mock.Mock(app="claude-code", busy=delivered, revealing=True)
                with mock.patch.dict(sys.modules, {"bpy": fake, "angelo_agent.card_host": host,
                                                   "angelo_agent.chat_view": view,
                                                   "angelo_agent.studio_workspaces": tabs}), \
                        mock.patch("angelo_agent.card_host", host, create=True), \
                        mock.patch("angelo_agent.chat_view", view, create=True), \
                        mock.patch("angelo_agent.studio_workspaces", tabs, create=True), \
                        mock.patch.object(busy.atexit, "register"):
                    busy.begin(choice, platform="win32")
                self.assertEqual(busy._state["card"].phase, phase)
                self.assertIn(busy._await_reveal, timers, "the reveal (or the folder freeing) is followed")
                self.assertEqual(built, [False], "its card never waits for a tab build this launch never runs")
                if not delivered:
                    self.assertIn("can't reach", " ".join(busy._state["card"].headline()))

    def test_the_reveal_is_followed_and_each_outcome_lands(self):
        """Break-it NIT-4/SHOULD-2: the launch's window follows the reveal on a timer, then ends, starts again or asks."""
        for waited, expected in (("revealed", "exit"), ("free", "restart"), ("ask", "card asks")):
            with self.subTest(waited=waited):
                self.exits.clear()
                choice = self.choice(revealing=True)
                choice.reveal_step.side_effect = [None, waited]
                each = card(True)[0]
                each.set_phase(card_module.REVEALING)
                busy._state["card"] = each
                with mock.patch.object(busy, "_restart", side_effect=lambda: self.exits.append("restart")):
                    self.assertEqual(busy._await_reveal(), busy.STEP)
                    self.assertIsNone(busy._await_reveal())
                self.assertEqual(self.exits or (["card asks"] if each.phase == card_module.ASK else []), [expected])

    def test_a_fallback_while_revealing_asks_only_when_the_reveal_is_done(self):
        choice = self.choice(revealing=True)
        choice.reveal_step.side_effect = ["ask"]
        with mock.patch.object(lock, "ask", return_value=False) as ask:
            busy._fallback()
            ask.assert_not_called()
            busy._await_reveal()
        ask.assert_called_once_with("Claude Code", busy=True)
        self.assertEqual(self.exits, ["exit"])

    def test_a_card_the_window_never_draws_falls_back_on_frames_not_a_clock(self):
        """Break-it NIT-3: an event (frames drawn, the card never laid out), not a machine's wall-time threshold."""
        self.choice()
        busy._state["card"] = card(True)[0]
        host = SimpleNamespace(is_active=lambda kind=None: True, queued=lambda kind=None: False,
                               request=lambda c: None, pump=lambda ready: True)
        with mock.patch.dict(sys.modules, {"angelo_agent.card_host": host}), \
                mock.patch("angelo_agent.card_host", host, create=True), \
                mock.patch.object(busy, "_window", return_value=object()), mock.patch.object(busy, "_fill"), \
                mock.patch.object(busy, "_fallback") as fallback:
            busy._state.update(since=None, asked_at=0, frames=busy.DRAW_FRAMES)
            self.assertIsNotNone(busy._show(), "drawn frames so far are within the bound")
            busy._state["frames"] = busy.DRAW_FRAMES + 1
            self.assertIsNone(busy._show())
            fallback.assert_called_once_with()
            busy._state["card"].laid_out = True
            busy._state["frames"] = 10 * busy.DRAW_FRAMES
            fallback.reset_mock()
            self.assertIsNone(busy._show(), "up and drawn: nothing to do")
            fallback.assert_not_called()

    def test_only_this_cards_frames_in_its_own_area_count(self):
        """Break-it delta3 NIT-1: another card shown over the same view, or another view, never counts."""
        busy._state.update(card=card(True)[0], frames=0)
        area = SimpleNamespace(as_pointer=lambda: 7, session_uid=7)
        fake_bpy = SimpleNamespace(context=SimpleNamespace(area=area))
        for active, counted in ((SimpleNamespace(card=busy._state["card"], area=7), 1),
                                (SimpleNamespace(card=card(True)[0], area=7), 0),
                                (SimpleNamespace(card=busy._state["card"], area=8), 0), (None, 0)):
            with self.subTest(active=active):
                busy._state["frames"] = 0
                host = SimpleNamespace(_active=active)
                with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.card_host": host}), \
                        mock.patch("angelo_agent.card_host", host, create=True):
                    busy._frame()
                self.assertEqual(busy._state["frames"], counted)

    def test_the_relaunch_is_the_persons_launch_again(self):
        self.assertEqual(busy.relaunch_command("/A/Angelo", ["/A/Angelo", "/f/scene.blend"]),
                         ["/A/Angelo", "/f/scene.blend"])


class StartupOrderTests(unittest.TestCase):
    """Source-level (the add-on and the start-up layout need Blender): a launch with nothing to ask runs as before."""

    def test_the_add_on_returns_early_only_for_a_choice(self):
        tree = ast.parse((ROOT / "scripts/addons_core/angelo_agent/__init__.py").read_text(encoding="utf-8"))
        branches = [node for node in ast.walk(tree) if isinstance(node, ast.If)
                    and "headless_window_lock.Choice" in ast.unparse(node.test)]
        self.assertEqual(len(branches), 1)
        self.assertIsInstance(branches[0].body[-1], ast.Return)
        self.assertIn("headless_window_busy.begin(outcome)", ast.unparse(branches[0]))

    def test_the_start_up_layout_stops_only_while_the_launch_waits(self):
        source = (ROOT / "scripts/startup/angelo_default_layout.py").read_text(encoding="utf-8")
        self.assertIn('busy = sys.modules.get("angelo_agent.headless_window_busy")', source)
        self.assertIn("if busy is not None and busy.waiting():", source)


if __name__ == "__main__":
    unittest.main()
