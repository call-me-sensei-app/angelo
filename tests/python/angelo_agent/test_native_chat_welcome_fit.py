# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The empty chat's welcome always fits between the composer and the header (``chat_welcome.draw_empty``, uiux
CW-5: at 1024 x 700 the heading and subtitle drew over the header's token row).

Every start state the welcome draws (the connect welcome with one or several ways in and the no-CLI line, a
team-only policy, the connected examples, a team's ready line, and each model card of ``chat_start_states``) in
English, German, Japanese and Arabic (the shipped catalogues), in a chat as tall as a 2294 x 1408 window's and a
1024 x 700 or 600 one's, and the first two at Resolution Scale 2: nothing is drawn above the header or below the composer; what gives way does so in order
(the tip, examples from the end down to three, the subtitle to one line), and a welcome still too tall scrolls
inside its room, never past it, its hits clipped to it. ``test_blender_model_default_label_gui`` captures it.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import sys
import unicodedata
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts"))
import test_native_welcome_card as card  # noqa: E402  Its stand-ins for Blender and the chat's surface.
import angelo_agent  # noqa: E402
from angelo_agent import canvas_controls, chat_start_states, connection_access, managed_policy, ui_text  # noqa: E402
from angelo.i18n import po  # noqa: E402

LANGUAGES = {"en": None, "de": "de", "ja": "ja", "ar": "ar"}
# (window, the chat's ceiling: its height less the header's token row and title, the composer's top). The island
# at 1024 wide is a narrow column.
# At Resolution Scale 2 the chat lays out in half as many units (uiux CW-5's addendum: the default window at 2x).
SIZES = {"2294x1408": (1408 - 120, 120, 593), "1024x700": (700 - 120, 120, 360), "1024x600": (600 - 120, 120, 360),
         "2294x1408@2x": (1408 // 2 - 120, 120, 300), "1024x700@2x": (700 // 2 - 120, 120, 180)}
ELLIPSIS = "\u2026"
HEADER_GAP = 0   # Not one pixel of the welcome above the ceiling.


def wide(char):
    return unicodedata.east_asian_width(char) in ("W", "F")


def measure(value, size):
    """Half the font size per Latin or Arabic character, the full size per CJK one (as the fonts draw them)."""
    return sum((1.0 if wide(char) else 0.5) * size for char in value)


class LanguageView(card.FakeView):
    """The chat's surface, wrapping as the chat does: at spaces, and between any two CJK characters."""

    def measure(self, value, size=14, font=None, scale=None):
        return measure(value, size)

    def wrap(self, value, width, size, font):
        tokens, word = [], ""
        for char in value:
            if char == " ":
                tokens.append(word + " ")
                word = ""
            elif wide(char):
                if word:
                    tokens.append(word)
                tokens.append(char)
                word = ""
            else:
                word += char
        tokens.append(word)
        rows, line = [], ""
        for token in tokens:
            if line and measure((line + token).rstrip(), size) > width:
                rows.append((line, 0))
                line = token
            else:
                line += token
        return rows + [(line, 0)] if line.strip() else rows

    def elide(self, value, width, size=14):
        if measure(value, size) <= width:
            return value
        while value and measure(value + "…", size) > width:
            value = value[:-1]
        return value + "…"

    def shape(self, *args, **kwargs):
        pass

    def stroke(self, *args, **kwargs):
        pass


def catalogue(code):
    if code is None:
        return {}
    _header, entries = po.read(ROOT / ("locale/angelo/po/%s.po" % code))
    return {entry.id: entry.str for entry in entries if entry.str}


STATES = {
    "connect_several_ways": dict(connected=False, options=[
        {"id": "codex", "label": "Sign in with ChatGPT", "note": "Uses your ChatGPT plan",
         "action": "welcome_connect", "value": "codex_subscription"},
        {"id": "claude", "label": "Sign in with Claude", "note": "Uses your Claude plan",
         "action": "welcome_connect", "value": "claude_subscription"},
        {"id": "api_key", "label": "Use an API key", "note": "Pay as you go", "action": "welcome_api_key", "value": None}]),
    "connect_api_key_only": dict(connected=False, options=[
        {"id": "api_key", "label": "Use an API key", "note": "Pay as you go", "action": "welcome_api_key", "value": None}]),
    "connect_team_only": dict(connected=False, team_only=True, options=[]),
    "connected_examples": dict(connected=True),
    "connected_team_ready": dict(connected=True, team_line="Connected through your team's account"),
}
for _problem in (chat_start_states.LOADING, chat_start_states.FAILED, chat_start_states.EMPTY,
                 chat_start_states.CHOOSE):
    STATES["model_card_%s" % _problem] = dict(connected=True, problem=_problem)


class WelcomeFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(sys.modules, card.fake_modules()):
            for name in ("angelo_agent.chat_welcome", "angelo_agent.quick_connect", "angelo_agent.chat_welcome_scroll"):
                sys.modules.pop(name, None)
            cls.welcome = importlib.import_module("angelo_agent.chat_welcome")
        cls.catalogues = {name: catalogue(code) for name, code in LANGUAGES.items()}

    @classmethod
    def tearDownClass(cls):
        for name in ("angelo_agent.chat_welcome", "angelo_agent.quick_connect", "angelo_agent.chat_welcome_scroll"):
            sys.modules.pop(name, None)

    def draw(self, language, state_name, ceiling, floor, width, offset=0, carry=None, *, personal=True, flows=None):
        spec = STATES[state_name]
        strings = self.catalogues[language]
        translate = lambda message, context=None: strings.get(message, message)   # noqa: E731
        view, state = LanguageView(), carry if carry is not None else {"welcome_offset": offset}
        state["hits"] = []   # A new draw's hits; the rest (focus, the last plan, the scroll) carries over.
        policy = managed_policy.Policy(require_team_sign_in=spec.get("team_only", False) or bool(spec.get("team_line")),
                                       allow_personal_connections=personal and not spec.get("team_only", False))
        team_chat = SimpleNamespace(ready_line=lambda record: spec.get("team_line"))
        problem = spec.get("problem")
        from angelo_agent import ui_kit_status

        def notice_drawn(surface, rect, *args):   # The card's frame as a row at its top edge (its own drawing: gpu).
            surface.texts.append(("<notice>", rect[0], rect[1] + rect[3] - 14, 14, None))
        patches = [mock.patch.object(canvas_controls, "ring", lambda *args, **kwargs: None),
                   mock.patch.dict(ui_text._pgettext, {"iface": translate}, clear=True),
                   mock.patch.object(ui_kit_status, "_draw_notice", notice_drawn),
                   mock.patch.object(connection_access.managed_policy, "current", return_value=policy),
                   mock.patch.object(connection_access, "_team", return_value=SimpleNamespace(
                       signed_in=lambda: bool(spec.get("team_line")))),
                   mock.patch.dict(self.welcome.quick_connect._flows, flows or {}, clear=True),
                   mock.patch.dict(sys.modules, {"gpu": card.fake_modules()["gpu"]})]   # The kit's blending.
        for name, module in (("chat_view", view), ("connection_access", connection_access), ("team_chat", team_chat)):
            patches += [mock.patch.dict(sys.modules, {"angelo_agent." + name: module}),
                        mock.patch.object(angelo_agent, name, module, create=True)]
        patches.append(mock.patch.object(self.welcome, "_options", return_value=list(spec.get("options", ()))))
        patches.append(mock.patch.object(self.welcome, "model_card", return_value=chat_start_states.model_card(
            problem, "the provider said no" if problem == chat_start_states.FAILED else "") if problem else None))
        for item in patches:
            item.start()
        try:
            ui = SimpleNamespace(connection_record=lambda: None, get_controller=lambda: None)
            self.welcome.draw_empty(state, ui, width, ceiling, floor, 14, spec["connected"])
        finally:
            for item in reversed(patches):
                item.stop()
        return state, view

    def test_every_start_state_stays_between_the_composer_and_the_header(self):
        for language in LANGUAGES:
            for state_name in STATES:
                for window, (ceiling, floor, width) in SIZES.items():
                    with self.subTest(language=language, state=state_name, window=window):
                        state, view = self.draw(language, state_name, ceiling, floor, width)
                        self.assertTrue(view.texts)
                        top = max(y + size for _text, _x, y, size, _color in view.texts)
                        self.assertLessEqual(top, ceiling - HEADER_GAP, state["welcome_fit"])
                        if not state["welcome_overflow"]:
                            bottom = min(y for _text, _x, y, _size, _color in view.texts)
                            self.assertGreaterEqual(bottom, floor, state["welcome_fit"])
                        room = state["welcome_viewport"]
                        for rect, action, _value in state["hits"]:
                            self.assertGreaterEqual(rect[1], room[1], action)
                            self.assertLessEqual(rect[1] + rect[3], room[1] + room[3], action)

    def test_the_default_window_keeps_everything(self):
        for language in LANGUAGES:
            ceiling, floor, width = SIZES["2294x1408"]
            state, _view = self.draw(language, "connected_examples", ceiling, floor, width)
            self.assertEqual(state["welcome_overflow"], 0)
            self.assertTrue(state["welcome_fit"]["tip"], language)
            self.assertEqual(state["welcome_fit"]["blocks"], len(self.welcome.first_run.suggestions()))

    def test_a_connected_team_welcome_draws_settings_only_when_personal_connections_are_allowed(self):
        for personal in (False, True):
            with self.subTest(allow_personal_connections=personal):
                state, _ = self.draw("en", "connected_team_ready", 1288, 120, 593, personal=personal)
                self.assertEqual(state["team_ready_line"], STATES["connected_team_ready"]["team_line"])
                self.assertEqual(("settings", None) in [hit[1:] for hit in state["hits"]], personal)

    def test_compact_connect_keeps_retry_and_browser_status_in_the_scroll_band(self):
        mode = "codex_subscription"
        for phase, action, value, sample in (("failed", "welcome_connect", mode, "Please"),
                                              ("signing_in", "welcome_cancel", (mode, "trial"), "Finish")):
            with self.subTest(phase=phase):
                flows = {mode: dict(phase=phase, token="trial", reason="Please retry the connection.", fields={})}
                floor, ceiling = 92, 117
                state, _ = self.draw("en", "connect_several_ways", ceiling, floor, 84, flows=flows)
                state["focus"] = action, value
                state, view = self.draw("en", "connect_several_ways", ceiling, floor, 84, carry=state, flows=flows)
                self.assertIn((action, value), [hit[1:] for hit in state["hits"]])
                self.assertIn(sample, canvas_controls.label_of(state, (action, value)))
                row = next(entry for entry in view.texts if entry[0].startswith(sample))
                state["welcome_offset"] += floor + 2 - row[2]
                _, view = self.draw("en", "connect_several_ways", ceiling, floor, 84, carry=state, flows=flows)
                self.assertTrue(any(text.startswith(sample) and floor <= y <= ceiling - size
                                    for text, _x, y, size, _color in view.texts))

    def test_what_gives_way_goes_in_order(self):
        """The tip first, then examples from the end, never below three, then the subtitle to one line."""
        for language in LANGUAGES:
            for window in ("1024x700", "1024x600", "2294x1408@2x", "1024x700@2x"):
                ceiling, floor, width = SIZES[window]
                state, _view = self.draw(language, "connected_examples", ceiling, floor, width)
                fit = state["welcome_fit"]
                full = len(self.welcome.first_run.suggestions())
                if fit["tip"]:
                    self.assertEqual(fit["blocks"], full, (language, window))
                self.assertGreaterEqual(fit["blocks"], min(full, self.welcome.MIN_EXAMPLES))
                if fit["blocks"] > self.welcome.MIN_EXAMPLES or fit["tip"]:
                    self.assertGreater(fit["subtitle_lines"], 0)

    def test_a_control_scrolled_out_of_the_room_stays_a_tab_stop_and_tab_scrolls_it_in(self):
        """2.2.0 review W-M1: controls scrolled out of the room left the Tab order (the pointer's hits only)."""
        ceiling, floor, width = 260, 120, 300
        seen = 0
        for language in LANGUAGES:
            for state_name in ("connect_several_ways", "model_card_choose", "connected_examples"):
                with self.subTest(language=language, state=state_name):
                    state, _view = self.draw(language, state_name, ceiling, floor, width)
                    if not state["welcome_overflow"]:
                        continue
                    out = state["focus_only"]
                    self.assertTrue(out, "something is below the room")
                    pointer = {(action, value) for _rect, action, value in state["hits"]}
                    self.assertFalse(pointer & {(action, value) for _rect, action, value in out})
                    target = out[-1]
                    state["focus"] = (target[1], target[2])   # Tab moved focus to it (canvas_controls.key adds them).
                    state, _view = self.draw(language, state_name, ceiling, floor, width, carry=state)
                    room = state["welcome_viewport"]
                    drawn = next(rect for rect, action, value in state["hits"] if (action, value) == state["focus"])
                    self.assertGreaterEqual(drawn[1], room[1] - 0.5, "scrolled wholly into the room")
                    self.assertLessEqual(drawn[1] + drawn[3], room[1] + room[3] + 0.5)
                    seen += 1
        self.assertGreater(seen, 0, "a welcome taller than its room was drawn")

    def test_a_control_taller_than_its_room_is_no_tab_stop(self):
        """2.2.0 review W-S3: connected in a chat the composer fills, the welcome's room is 0 high, and every control
        became a Tab stop ``revealed`` could never bring into view (an invisible focus). A control the room cannot
        show whole is no stop; one it can show once scrolled stays one."""
        chat_welcome_scroll = self.welcome.chat_welcome_scroll
        drawn = [((10, 300, 80, 24), "welcome_connect", None), ((10, 40, 80, 24), "url", None)]
        state = {}
        kept = chat_welcome_scroll.keep(state, drawn, (0, 100, 200, 0), 0)
        self.assertEqual((kept, state["focus_only"]), ([], []), "a 0-high room: no stops at all")
        kept = chat_welcome_scroll.keep(state, drawn, (0, 100, 200, 60), 0)
        self.assertEqual([action for _rect, action, _value in state["focus_only"]], ["welcome_connect", "url"])

    def test_a_different_welcome_starts_at_its_top(self):
        """The scroll of one welcome is not the next one's (connecting, or a card appearing, after a scroll or a Tab
        reveal left the connect welcome scrolled; seen in test_blender_chat_welcome_fit_gui at 1024 x 600)."""
        ceiling, floor, width = 260, 120, 300
        state, _view = self.draw("en", "connect_several_ways", ceiling, floor, width, offset=40)
        self.assertGreater(state["welcome_offset"], 0)
        state, _view = self.draw("en", "model_card_choose", ceiling, floor, width, carry=state)
        self.assertEqual(state["welcome_offset"], 0)
        state["welcome_offset"] = 30
        state, _view = self.draw("en", "model_card_choose", ceiling, floor, width, carry=state)
        self.assertEqual(state["welcome_offset"], 30, "the same welcome keeps its scroll")

    def test_the_subtitle_keeps_whole_sentences(self):
        """2.2.0 review W-S2: the subtitle was elided mid-sentence ("Connect an AI account to st...")."""
        for language in LANGUAGES:
            for window in SIZES:
                ceiling, floor, width = SIZES[window]
                with self.subTest(language=language, window=window):
                    _state, view = self.draw(language, "connect_several_ways", ceiling, floor, width)
                    self.assertFalse(any(text.endswith(ELLIPSIS) for text, *_ in view.texts), "nothing cut")

    def test_resolution_scale_4_still_offers_the_way_in(self):
        """2.2.0 review W-S1: at 1024 x 700 and Resolution Scale 4 the welcome had about no room (the composer took
        it) and the Connect options never showed. With nothing connected the composer gives way to its toolbar row,
        and the first Connect option is in the room or one scroll away."""
        chat_welcome_scroll = self.welcome.chat_welcome_scroll   # As loaded with the stand-ins (no gpu here).
        height, composer_top = 700 // 4 - 30, 20 + 98 + 8   # The chat under its header; a one-row composer.
        self.assertTrue(chat_welcome_scroll.composer_gives_way(height, composer_top))
        self.assertFalse(chat_welcome_scroll.composer_gives_way(700 - 120, 20 + 98 + 8), "a roomy chat keeps it")
        floor = 20 + chat_welcome_scroll.COMPOSER_TOOLBAR + 8
        for language in LANGUAGES:
            for width, chat_height, start in ((84, 117, "connect_several_ways"), (91.5, 121.5, "connect_api_key_only"),
                                               (100, height, "connect_several_ways")):
                with self.subTest(language=language, width=width, height=chat_height, start=start):
                    state, _view = self.draw(language, start, chat_height, floor, width)
                    self.assertGreater(state["welcome_viewport"][3], 0)
                    self.assertGreaterEqual(state["welcome_fit"]["top"] - min(21, 14 + 5), floor, "the heading shows")
                    self.assertLessEqual(state["welcome_fit"]["top"], chat_height, "under the chat's top")
                    option = STATES[start]["options"][0]
                    target = option["action"], option["value"]
                    event = SimpleNamespace(type="TAB", value="PRESS", shift=False)
                    canvas_controls.key(event, state, lambda: None)
                    self.assertEqual(state["focus"], target)
                    self.draw(language, start, chat_height, floor, width, carry=state)
                    self.assertIn(target, [hit[1:] for hit in state["hits"]])

    def test_a_narrow_welcome_keeps_its_text_and_controls_inside_both_edges(self):
        for language in LANGUAGES:
            for width in (73, 84, 101.5, 139):
                for name in ("connect_several_ways", "connected_team_ready", "model_card_choose"):
                    with self.subTest(language=language, width=width, state=name):
                        state, view = self.draw(language, name, 238, 96, width, offset=180)
                        self.assertTrue(view.texts)
                        for value, x, _, size, _ in view.texts:
                            self.assertGreaterEqual(x, 0, value)
                            self.assertLessEqual(x + measure(value, size), width + 0.01, value)
                        for (x, _, w, _), action, _ in state["hits"] + state["focus_only"]:
                            self.assertGreaterEqual(x, 0, action)
                            self.assertLessEqual(x + w, width + 0.01, action)

    def test_a_welcome_still_too_tall_scrolls_inside_its_room(self):
        ceiling, floor, width = 260, 120, 300   # Far smaller than any window: only scrolling can show it all.
        state, view = self.draw("de", "model_card_choose", ceiling, floor, width)
        self.assertGreater(state["welcome_overflow"], 0)
        heading = max(y for _text, _x, y, _size, _color in view.texts)
        scrolled, view = self.draw("de", "model_card_choose", ceiling, floor, width, offset=40)
        self.assertEqual(max(y for _text, _x, y, _size, _color in view.texts), heading + 40)   # Moved up by 40.
        from angelo_agent import chat_welcome_scroll
        event = SimpleNamespace(type="WHEELDOWNMOUSE", value="PRESS", is_repeat=False, shift=False, ctrl=False,
                                alt=False, oskey=False)
        area = SimpleNamespace(tag_redraw=lambda: None)
        scrolled["welcome_offset"] = 0
        self.assertTrue(chat_welcome_scroll.handle(event, scrolled, area, 100, 200))
        self.assertGreater(scrolled["welcome_offset"], 0)
        self.assertLessEqual(scrolled["welcome_offset"], scrolled["welcome_overflow"])
        self.assertFalse(chat_welcome_scroll.handle(event, scrolled, area, 100, 40))   # Over the composer: not its.
        scrolled["welcome_overflow"] = 0
        self.assertFalse(chat_welcome_scroll.handle(event, scrolled, area, 100, 200))   # Fits: the chat's own wheel.


class WelcomeTabOrderTests(unittest.TestCase):
    def test_scrolling_never_reorders_the_welcomes_tab_stops(self):
        """Tab walks the welcome's controls in their own order, then the composer's, at any scroll: by screen
        position the composer fell between them (chat_welcome_fit_gui@small_s2 never reached Settings)."""
        from angelo_agent import chat_welcome_scroll
        names = [("welcome_team", ""), ("welcome_connect", "claude"), ("welcome_connect", "codex"),
                 ("welcome_api_key", None), ("settings", None)]
        header = [((0, 102, 300, 30), "usage", None)]
        composer = [((20, 8, 28, 28), "attach", None), ((52, 8, 60, 28), "approval", None)]
        viewport = (0, 62, 300, 40)
        for offset in (0, 30, 64, 96, 128):
            with self.subTest(offset=offset):
                drawn = [((10, 62 + 40 - 36 * (i + 1) + offset, 200, 30), *key) for i, key in enumerate(names)]
                state = {"welcome_overflow": 150, "focus": None}
                shown = chat_welcome_scroll.keep(state, drawn, viewport, offset)
                hits = shown + composer + header
                order = [hit[1:] for hit in chat_welcome_scroll.tab_order(state, hits)]
                self.assertEqual(order, [("usage", None)] + names + [("attach", None), ("approval", None)],
                                 "the usage bar comes before the welcome at every scroll offset")
        self.assertIsNone(chat_welcome_scroll.tab_order({"welcome_plan": None}, composer), "no welcome: reading order")

    def test_tab_from_the_chat_reaches_every_welcome_stop_with_an_empty_transcript_noted(self):
        """The draw notes the transcript every frame, empty too; the welcome's order must still drive Tab."""
        from angelo_agent import canvas_controls, chat_welcome_scroll
        names = [("welcome_team", ""), ("welcome_connect", "claude"), ("welcome_api_key", None), ("settings", None)]
        composer = [((20, 8, 28, 28), "attach", None), ((52, 8, 60, 28), "approval", None)]
        viewport = (0, 62, 300, 40)
        header = [((0, 102, 30, 30), "history", "earlier"), ((0, 132, 300, 30), "usage", None)]
        state = {"welcome_overflow": 150, "focus": None, "transcript_reach": [], "transcript_shown": 0,
                 "message_viewport": (0, 102, 300, 0)}

        def draw():
            offset = chat_welcome_scroll.revealed(state, state.get("welcome_offset", 0), 150, viewport, edge=0)
            state["welcome_offset"], state["focus_only"] = offset, []
            drawn = [((10, 62 + 40 - 36 * (i + 1) + offset, 200, 30), *key) for i, key in enumerate(names)]
            state["hits"] = chat_welcome_scroll.keep(state, drawn, viewport, offset) + composer + header

        draw()
        expected = [("usage", None), ("history", "earlier")] + names + [("attach", None), ("approval", None)]
        for backwards in (False, True):
            for target in [*(expected[::-1] if backwards else expected), None]:
                canvas_controls.key(SimpleNamespace(type="TAB", value="PRESS", shift=backwards, ctrl=False, alt=False,
                                                    oskey=False, is_repeat=False), state, lambda: None)
                draw()
                self.assertEqual(state.get("focus"), target, "Tab follows all bands in reading order after redraw")
                if target is not None:
                    self.assertIn(target, [hit[1:] for hit in state["hits"]], "the welcome reveals its own focus")


if __name__ == "__main__":
    unittest.main()
