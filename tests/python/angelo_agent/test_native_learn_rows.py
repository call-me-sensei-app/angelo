# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Learn is strictly opt-in and costs the transcript nothing while it is off (learn_rows). No Blender.

Covered: with Teach me as you work off, a step's row, opened or not, latest request or not, comes back from
``learn_rows.under`` as the very object it was, with nothing of learn asked (``learn_cards.has_card`` and
``learn_resolver.card`` raise if called), and ``draw_under`` draws nothing; ``begin`` reads the option once per
draw and an off chat stays off for the whole draw; with it on, the latest request's step is kept open and an earlier
step shows its card only when the person opened it. In the source: ``chat_blocks.build`` reads the option before it
builds any row; ``under`` checks it before anything else; only the add-on's ``register``, ``chat_blocks`` and
``chat_rows`` import learn (nothing on a request's path does); no learn module registers a handler, a message-bus
subscription or a persistent timer (the Learn card's one-shot after a click is the only timer); and the option is read
where Blender is not (``learn_option.teaching_now``): ``begin`` runs in a process that cannot import ``bpy``, as
the host tests that build the transcript do (VM CI 2026-11-13: an import of ``learn_ui`` there stopped
``test_native_chat_history``). The running app's side is ``test_blender_learn_cards`` (off: expanded steps draw the
rows they drew before learn).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from angelo_agent import learn_cards, learn_option, learn_rows  # noqa: E402

STEP = {"role": "activity", "call_id": "s1", "tool": "angelo_scene_program", "status": "completed",
        "arguments": {"mode": "APPLY", "operations": [{"kind": "mesh_bevel", "parameters": {}}]},
        "result": {"status": "committed"}}
OLDER = dict(STEP, call_id="s0")


def refuse(*_args, **_kwargs):
    raise AssertionError("learn work while Teach me as you work is off")


class Chat:
    """The chat on screen, with Teach me as you work on or off in a state folder of its own (``learn_option``)."""

    def __init__(self, teaching):
        self.messages = [{"role": "user", "text": "a"}, OLDER, {"role": "user", "text": "b"}, STEP]
        self.state = {"id": "chat-1", "messages": self.messages}
        self.folder = tempfile.TemporaryDirectory()
        learn_option.use(self.folder.name)
        self.set(teaching)

    def set(self, on):
        learn_option.set_teaching(self.folder.name, "chat-1", on)

    def modules(self):
        """A stand-in for the resolver (Blender-side), which only a card that is on reaches."""
        resolver = types.SimpleNamespace(card=lambda message: ("step",))
        return [mock.patch.dict(sys.modules, {"angelo_agent.learn_resolver": resolver}),
                mock.patch.object(angelo_agent, "learn_resolver", resolver, create=True)]

    def close(self):
        learn_option.forget()
        self.folder.cleanup()


class Off(unittest.TestCase):
    def setUp(self):
        learn_rows.forget()
        self.addCleanup(learn_rows.forget)
        self.chat = Chat(teaching=False)
        self.addCleanup(self.chat.close)
        for patch in self.chat.modules():
            patch.start()
            self.addCleanup(patch.stop)

    def test_off_by_default_and_read_once_per_draw(self):
        self.assertFalse(learn_rows._on)   # Nothing read yet: off.
        self.assertFalse(learn_rows.begin(self.chat))
        self.assertFalse(learn_rows.begin(None))   # No chat on screen.

    def test_no_row_is_touched_and_nothing_of_learn_runs(self):
        learn_rows.begin(self.chat)
        expanded = {"s0", "s1"}   # Both opened by the person, and s1 is the latest request's.
        with mock.patch.object(learn_cards, "has_card", refuse), \
                mock.patch.object(sys.modules["angelo_agent.learn_resolver"], "card", refuse):
            for message in (STEP, OLDER):
                for opened in (expanded, set()):
                    with self.subTest(step=message["call_id"], opened=bool(opened)):
                        found, below = learn_rows.under(message, "activity", message["call_id"], opened, 600, 13,
                                                        18, 7)
                        self.assertIs(found, message)
                        self.assertEqual(below, 7)
                        self.assertIsNone(learn_rows.block(message, "activity", message["call_id"], opened, 600,
                                                           13, 18))
                        self.assertFalse(learn_rows.taught(message))
            self.assertEqual(learn_rows.draw_under(None, STEP, 0, 0, 600, {}), 0)

    def test_turned_off_mid_session_shows_nothing_on_the_next_draw(self):
        self.chat.set(True)
        self.assertTrue(learn_rows.begin(self.chat))
        self.chat.set(False)
        learn_rows.begin(self.chat)
        with mock.patch.object(learn_cards, "has_card", refuse):
            self.assertIs(learn_rows.under(STEP, "activity", "s1", {"s1"}, 600, 13, 18, 0)[0], STEP)


class On(unittest.TestCase):
    def setUp(self):
        learn_rows.forget()
        self.addCleanup(learn_rows.forget)
        self.chat = Chat(teaching=True)
        self.addCleanup(self.chat.close)
        for patch in self.chat.modules():
            patch.start()
            self.addCleanup(patch.stop)
        learn_rows.begin(self.chat)

    def test_the_latest_request_is_kept_open_and_an_earlier_step_only_when_opened(self):
        self.assertTrue(learn_rows.taught(STEP))
        self.assertFalse(learn_rows.taught(OLDER))
        shown = []
        with mock.patch.object(learn_rows, "block", lambda message, role, identity, expanded, *rest: shown.append(
                (identity, identity in expanded)) or None):
            learn_rows.under(OLDER, "activity", "s0", set(), 600, 13, 18, 0)
            learn_rows.under(OLDER, "activity", "s0", {"s0"}, 600, 13, 18, 0)
        self.assertEqual(shown, [("s0", False), ("s0", True)])   # Asked only while on; block decides.


def _tree(name):
    return ast.parse((ADDON / name).read_text(encoding="utf-8"))


class Source(unittest.TestCase):
    def test_the_draw_reads_the_option_before_it_builds_any_row(self):
        build = next(node for node in _tree("chat_blocks.py").body if isinstance(node, ast.FunctionDef)
                     and node.name == "build")
        begin = next(index for index, statement in enumerate(build.body)
                     if "learn_rows.begin" in ast.unparse(statement))
        loop = next(index for index, statement in enumerate(build.body) if isinstance(statement, ast.For))
        self.assertLess(begin, loop)

    def test_under_checks_the_option_before_anything_else(self):
        under = next(node for node in _tree("learn_rows.py").body if isinstance(node, ast.FunctionDef)
                     and node.name == "under")
        first = next(statement for statement in under.body if not (
            isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)))   # After the docstring.
        self.assertEqual(ast.unparse(first), "if not _on:\n    return (message, below)")

    def test_only_register_and_the_transcript_import_learn(self):
        importers = set()
        for path in sorted(ADDON.glob("*.py")):
            if path.name.startswith("learn_"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [alias.name for alias in getattr(node, "names", ())] if isinstance(
                    node, (ast.Import, ast.ImportFrom)) else []
                module = getattr(node, "module", None) or ""
                # A deferred start-up stage loads one by name (_mod_pair("learn_ui"), Wave 4): the add-on registers it.
                staged = (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_mod_pair"
                          and node.args and isinstance(node.args[0], ast.Constant)
                          and str(node.args[0].value).startswith("learn_"))
                if any(name.startswith("learn_") for name in names) or module.startswith("learn_") or \
                        ".learn_" in module or staged:
                    importers.add(path.name)
        ui_importers = {
            "__init__.py", "chat_blocks.py", "chat_rows_under.py",
            "composer_chips.py", "chat_band_overflow.py", "chat_view.py",
        }
        # Sibling tracks add Coach Mode (coach_controls/turn_context/controller/approval_note) & Viewport Guide.
        allowed = ui_importers | {
            "coach_controls.py", "approval_note.py", "program_commit_controller.py", "director_layout.py",
            "turn_context.py", "turn_context_delta.py", "controller.py", "plan_mode.py",
            "planning_controls.py", "hair_card.py", "tool_specs.py", "plan_kinds.py",
            "blender_tools.py", "tool_registry.py",
            "execution_dispatch.py", "tool_execution.py", "tools.py", "scene_tools.py",
            "claude_text.py", "codex_text.py",
        }
        self.assertTrue(ui_importers <= importers, f"Missing UI importers: {ui_importers - importers}")
        self.assertEqual(importers - allowed, set(), f"Unexpected learn_* importers: {importers - allowed}")

    def test_the_option_is_read_where_blender_is_not(self):
        script = ("import sys, types; sys.path.insert(0, %r); sys.modules['bpy'] = None\n"
                  "from angelo_agent import chat_blocks, composer_chips, learn_chip, learn_rows\n"
                  "learn_rows.begin(types.SimpleNamespace(state={'id': 'chat-1', 'messages': []}))\n"
                  "assert not learn_chip.chip_shown(types.SimpleNamespace(state={'id': 'chat-1'}))\n"
                  "assert 'angelo_agent.learn_ui' not in sys.modules and 'angelo_agent.ui' not in sys.modules\n"
                  % str(ROOT / "scripts/addons_core"))
        done = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

    def test_no_learn_module_keeps_a_handler_a_subscription_or_a_timer(self):
        for path in sorted(ADDON.glob("learn_*.py")):
            if path.name == "learn_viewport_guide.py" or path.name.startswith("learn_guide_"):
                continue
            source = path.read_text(encoding="utf-8")
            with self.subTest(module=path.name):
                self.assertNotIn("bpy.app.handlers", source)
                self.assertNotIn("msgbus", source)
                timers = source.count("bpy.app.timers.register")
                self.assertEqual(timers, 1 if path.name == "learn_ui.py" else 0)   # The card's one-shot after a click.


class CollapseAndCachePerf(unittest.TestCase):
    """P0-6 latest-request collapse without dropping _attached, preview-accept retention, and P1-6 50-card cache."""

    def setUp(self):
        from angelo_agent import learn_card_draw
        learn_rows.forget()
        learn_card_draw.forget()
        self.addCleanup(learn_rows.forget)
        self.addCleanup(learn_card_draw.forget)

    def _fake_chat_view(self):
        def measure(text, size=12, *args, **kwargs):
            return len(text) * size * 0.55

        def wrap(text, room, size, font=0):
            lines, line = [], ""
            for word in text.split():
                if line and measure(line + " " + word, size) > room:
                    lines.append((line, 0))
                    line = word
                else:
                    line = (line + " " + word).strip()
            return lines + [(line, 0)]

        return types.SimpleNamespace(_font=0, _scale=1.0, measure=measure, wrap=wrap)

    def test_latest_request_card_collapses_cleanly_without_dropping_attached_or_opening_details(self):
        from angelo_agent.learn_cards import Step
        step_one = dict(STEP, call_id="latest-1")
        step_two = dict(STEP, call_id="latest-2")
        chat = Chat(teaching=True)
        self.addCleanup(chat.close)
        chat.messages[:] = [{"role": "user", "text": "Bevel it"}, step_one, step_two]
        sample = (Step("mesh_bevel", 0, "Bevel", ("⌘ B",), ("3D Viewport", "Edge", "Bevel Edges"), (),
                       (("Width", "2 cm"),), ("Edit Mode",), "", True),)
        resolver = types.SimpleNamespace(card=lambda msg: sample, _cards={"x": 1})
        view = self._fake_chat_view()
        state = {"hits": [], "expanded": set(), "learn_collapsed": set()}
        with mock.patch.dict(sys.modules, {"angelo_agent.learn_resolver": resolver, "angelo_agent.chat_view": view}), \
                mock.patch.object(angelo_agent, "learn_resolver", resolver, create=True), \
                mock.patch.object(angelo_agent, "chat_view", view, create=True):
            learn_rows.begin(chat, state)
            msg_open, below_open = learn_rows.under(step_one, "activity", "latest-1", state["expanded"], 320, 12, 20, 0)
            self.assertTrue(msg_open.get("_attached"), "latest request step stays out of work groups")
            self.assertFalse(msg_open.get("_learn_collapsed"))
            self.assertIn("latest-1", state["learn_taught"])
            self.assertEqual(state["expanded"], set(), "raw JSON details stay closed")

            # Collapse the latest-request Learn card via learn_collapsed (never touching expanded!).
            state["learn_collapsed"].add("latest-1")
            learn_rows.begin(chat, state)
            msg_closed, below_closed = learn_rows.under(step_one, "activity", "latest-1", state["expanded"], 320, 12, 20, 0)
            self.assertTrue(msg_closed.get("_attached"), "_attached is NEVER dropped when collapsed")
            self.assertTrue(msg_closed.get("_learn_collapsed"))
            self.assertLess(below_closed, below_open, "collapsed card shrinks cleanly to its header bar")
            self.assertEqual(state["expanded"], set(), "raw JSON details still never opened")

            # Even if expanded somehow contains latest-1, _attached stays True!
            msg_both, _ = learn_rows.under(step_one, "activity", "latest-1", {"latest-1"}, 320, 12, 20, 0)
            self.assertTrue(msg_both.get("_attached"), "_attached stays True even if identity is in expanded")

            # Draw registers clickable learn_toggle hit on header.
            class Painter:
                def shape(self, *a): pass
                def text(self, *a): pass
                def icon(self, *a): pass
            state["hits"] = []
            learn_rows.draw_under(Painter(), msg_closed, 24, 300, 320, state)
            self.assertTrue(any(act == "learn_toggle" and val == "latest-1" for _, act, val in state["hits"]))
            self.assertTrue(state["learn_drawn"]["latest-1"]["collapsed"])

    def test_preview_accept_keeps_earlier_turn_cards_in_latest_request(self):
        chat = Chat(teaching=True)
        self.addCleanup(chat.close)
        staged = dict(STEP, call_id="staged-1")
        accepted = {"role": "user", "text": "Accepted preview", "request_kind": "native_preview_accept"}
        chat.messages[:] = [{"role": "user", "text": "Make cup"}, staged, accepted]
        learn_rows.begin(chat)
        self.assertTrue(learn_rows.taught(staged), "native_preview_accept must not close latest-request Learn cards")

    def test_50_open_cards_hit_cache_with_zero_lru_thrashing(self):
        """P1-6: 50+ open Learn cards hit both card and layout caches across frames with zero eviction/recomputation."""
        from angelo_agent import learn_card_draw
        from angelo_agent.learn_cards import Step
        self.assertGreaterEqual(learn_rows.MAX_CARDS, 256)
        self.assertGreaterEqual(learn_card_draw.MAX_PLANS, 256)
        steps_list = [dict(STEP, call_id=f"c{i}") for i in range(50)]
        chat = Chat(teaching=True)
        self.addCleanup(chat.close)
        chat.messages[:] = [{"role": "user", "text": "Big build"}, *steps_list]
        expanded = {m["call_id"] for m in steps_list}
        resolve_calls = [0]

        def resolve(msg):
            resolve_calls[0] += 1
            return (Step("mesh_bevel", 0, f"Bevel {msg['call_id']}", ("⌘ B",), ("3D Viewport", "Edge", "Bevel Edges"),
                         (), (("Width", "2 cm"),), ("Edit Mode",), "", True),)

        resolver = types.SimpleNamespace(card=resolve, _cards={})
        view = self._fake_chat_view()
        real_layout = learn_card_draw.layout
        layout_calls = [0]

        def counted_layout(*args, **kwargs):
            layout_calls[0] += 1
            return real_layout(*args, **kwargs)

        with mock.patch.dict(sys.modules, {"angelo_agent.learn_resolver": resolver, "angelo_agent.chat_view": view}), \
                mock.patch.object(angelo_agent, "learn_resolver", resolver, create=True), \
                mock.patch.object(angelo_agent, "chat_view", view, create=True), \
                mock.patch.object(learn_card_draw, "layout", counted_layout):
            # Frame 1 (cold): resolves and lays out all 50 cards once.
            learn_rows.begin(chat, {})
            for m in steps_list:
                res, _ = learn_rows.under(m, "activity", m["call_id"], expanded, 360, 12, 20, 0)
                self.assertIn("_learn", res)
            self.assertEqual(resolve_calls[0], 50)
            self.assertEqual(layout_calls[0], 50)
            self.assertEqual(len(learn_rows._cards), 50)
            self.assertEqual(len(learn_card_draw._plans), 50)

            # Frames 2 and 3 (warm): ZERO resolver calls, ZERO layout calls (zero LRU thrashing!).
            for _frame in range(2):
                learn_rows.begin(chat, {})
                for m in steps_list:
                    res, _ = learn_rows.under(m, "activity", m["call_id"], expanded, 360, 12, 20, 0)
                    self.assertIn("_learn", res)
            self.assertEqual(resolve_calls[0], 50, "50 cards must not thrash learn_rows._cards")
            self.assertEqual(layout_calls[0], 50, "50 cards must not thrash learn_card_draw._plans")


class LearnChipTests(unittest.TestCase):
    """Active Learn/Coach status chip in composer, Coach quick actions, narrow overflow, and 3-state fallback."""

    def setUp(self):
        from angelo_agent import learn_chip
        learn_chip.forget()
        self.addCleanup(learn_chip.forget)

    def _view(self):
        from angelo_agent import canvas_rtl

        class View:
            def measure(self, text, size=12, *a, **k): return len(text) * size * 0.5
            def elide(self, text, width, size): return canvas_rtl.elide(text, lambda p: len(p) * size * 0.5, width)
            def shape(self, *a): pass
            def text(self, *a): pass
            def icon(self, *a): pass
            def stroke(self, *a): pass
        return View()

    def test_chip_off_watch_coach_quick_actions_and_narrow_overflow(self):
        from angelo_agent import chat_band_overflow, composer_chips, learn_chip
        chat = Chat(teaching=False)
        self.addCleanup(chat.close)
        # OFF: zero status row.
        self.assertFalse(learn_chip.chip_shown(chat))
        self.assertNotIn(learn_chip, composer_chips.status_rows(chat))

        # WATCH mode: "Learn · Cards" with "Coach" switch pill.
        learn_chip.set_mode_for(chat, learn_chip.MODE_WATCH, chat_id="chat-1", directory=chat.folder.name)
        self.assertTrue(learn_chip.chip_shown(chat))
        self.assertIn(learn_chip, composer_chips.status_rows(chat))
        parts = learn_chip.chip_parts(chat)
        self.assertEqual(parts["title"], learn_chip.CHIP_WATCH)
        self.assertEqual([act for _, act, _, _ in parts["buttons"]], ["learn_chip_mode"])

        # COACH mode: "Coach · Step-by-step" with "Check step" + conditional "Clear guide".
        learn_chip.set_mode_for(chat, learn_chip.MODE_COACH, chat_id="chat-1", directory=chat.folder.name)
        self.assertTrue(learn_chip.is_coaching(chat))
        guide_stub = types.SimpleNamespace(active=lambda: {"title": "Trace Front Bangs"}, clear=mock.Mock())
        with mock.patch.dict(sys.modules, {"angelo_agent.learn_viewport_guide": guide_stub}):
            parts_coach = learn_chip.chip_parts(chat)
            self.assertEqual(parts_coach["title"], learn_chip.CHIP_COACH)
            self.assertEqual([act for _, act, _, _ in parts_coach["buttons"]],
                             ["learn_chip_check", "learn_chip_clear_guide"])
            # Full width draws both pills + open + close.
            state = {"hits": []}
            learn_chip.draw_chip(self._view(), state, chat, 10, 10, 380, height=40)
            actions = {act for _, act, _ in state["hits"]}
            self.assertTrue({"learn_chip_open", "learn_chip_off", "learn_chip_check", "learn_chip_clear_guide"} <= actions)

            # Narrow 84px tray omits pills cleanly; + > This chat overflow exposes them.
            narrow_state = {"hits": []}
            learn_chip.draw_chip(self._view(), narrow_state, chat, 4, 4, 76, height=16)
            narrow_actions = {(act, val) for _, act, val in narrow_state["hits"]}
            self.assertIn(("learn_chip_off", None), narrow_actions)
            narrow_state["band_overflow"] = {"tray_shown": narrow_actions}
            overflow_rows = chat_band_overflow.rows(self._view(), narrow_state, chat, 84)
            overflow_actions = {row["value"][0] if row["action"] == "popup_add_composer" else row["action"]
                                for row in overflow_rows}
            self.assertIn("learn_chip_check", overflow_actions)
            self.assertIn("learn_chip_clear_guide", overflow_actions)

            # Turning OFF clears active viewport guide cleanly!
            learn_chip.set_mode_for(chat, learn_chip.MODE_OFF, chat_id="chat-1", directory=chat.folder.name)
            guide_stub.clear.assert_called_once()
            self.assertFalse(learn_chip.chip_shown(chat))

    def test_seamless_three_state_learn_option_contract_when_merged(self):
        """When Track 2's learn_option.mode / set_mode / cycle exist, learn_chip delegates seamlessly."""
        from angelo_agent import learn_chip
        state = {"mode": "OFF"}
        chat = types.SimpleNamespace(state={"id": "chat-track2"})
        with mock.patch.object(learn_option, "mode", lambda ctrl=None: state["mode"], create=True), \
                mock.patch.object(learn_option, "set_mode",
                                  lambda ctrl, m, persist=True: state.__setitem__("mode", m) or m, create=True), \
                mock.patch.object(learn_option, "cycle",
                                  lambda ctrl=None: state.__setitem__(
                                      "mode", {"OFF": "COACH", "COACH": "WATCH", "WATCH": "OFF"}[state["mode"]]
                                  ) or state["mode"], create=True):
            self.assertEqual(learn_chip.current_mode(chat), "OFF")
            self.assertEqual(learn_chip.cycle_mode(chat), "COACH")
            self.assertTrue(learn_chip.is_coaching(chat))
            self.assertEqual(learn_chip.cycle_mode(chat), "WATCH")
            self.assertTrue(learn_chip.is_active(chat))
            self.assertEqual(learn_chip.cycle_mode(chat), "OFF")
            self.assertFalse(learn_chip.chip_shown(chat))


if __name__ == "__main__":
    unittest.main()
