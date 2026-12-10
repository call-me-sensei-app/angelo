# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Execute the composed draw and chat-switch block; native pixels remain a separate gate."""

import suite_isolation  # noqa: F401  First: no provider or credential source reaches this fixture.

import ast
import symtable
from pathlib import Path
import contextlib
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ADDON = Path(__file__).resolve().parents[3] / "scripts" / "addons_core" / "angelo_agent"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import angelo_guard_twin  # noqa: E402
import module_namespace  # noqa: E402
import test_native_welcome_card as welcome_fixture  # noqa: E402
import angelo_agent  # noqa: E402
from angelo_agent import (agent_tool_scope, canvas_controls, canvas_focus, canvas_rtl, chat_add_draw,  # noqa: E402, F401
                          chat_add_nav, chat_band_overflow, chat_card_draw, chat_composer, chat_cover_input,
                          chat_covers, chat_goal, chat_history, chat_key_arming, chat_layout, chat_pending,
                          chat_picker_draw, chat_popovers, chat_scrollbar, chat_settings, chat_usage, chat_welcome_scroll,
                          composer_chips, external_transcript, goal_controls, goal_loop, goal_state, goal_store,
                          grant_guard, grant_hints, planning_card, planning_controls, render_glyphs, rtl_format,
                          scene_glyphs, usage_meter, usage_windows, w3_card_glyphs, welcome_fit)
from angelo_agent.chat_hit_testing import clip_rect, clipped_hits  # noqa: E402
from angelo_agent.steering import Inbox, PAUSED, QUEUE, STEER, WAITING  # noqa: E402
NS = types.SimpleNamespace


def region_box(width, height, x=0, y=0):
    return NS(width=width, height=height, x=x, y=y, as_pointer=lambda: 701, session_uid=701)


def key_event(kind, value="PRESS", *, shift=False, repeat=False, unicode=""):
    return NS(type=kind, value=value, shift=shift, ctrl=False, alt=False, oskey=False,
              is_repeat=repeat, unicode=unicode)


def noop(*args, **kwargs):
    return None


def module(name, **fields):
    result = types.ModuleType(name)
    vars(result).update(fields)
    return result


def definitions(name, wanted, namespace):
    """``wanted`` production functions, and module-level constants assigned by name, of ``name`` into ``namespace``."""
    tree = ast.parse((ADDON / name).read_text())
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted
                or isinstance(node, ast.Assign) and _assigned(node) & wanted]
    found = {node.name for node in selected if isinstance(node, ast.FunctionDef)}
    found |= {target for node in selected if isinstance(node, ast.Assign) for target in _assigned(node)}
    if not wanted <= found:
        raise AssertionError("Every requested production function must exist: %s" % sorted(wanted - found))
    for imported, value in module_namespace.relative_imports(ADDON / name).items():
        namespace.setdefault(imported, value)   # What the module imports, unless the test stands in for it.
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(ADDON / name), "exec"), namespace)


def _assigned(node):
    """The names an assignment binds (``A, B = ...`` included)."""
    names = set()
    for target in node.targets:
        for item in (target.elts if isinstance(target, ast.Tuple) else [target]):
            if isinstance(item, ast.Name):
                names.add(item.id)
    return names


def global_reads(source_file, function, source=None):
    """The module-level names ``function`` of ``source_file`` (or ``source``) reads, nested scopes included."""
    source = source if source is not None else (ADDON / source_file).read_text()
    table = next(child for child in symtable.symtable(source, str(source_file), "exec").get_children()
                 if child.get_name() == function)
    tree = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == function)
    augmented = {node.target.id for node in ast.walk(tree)
                 if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name)}
    reads, tables = set(), [table]
    while tables:
        scope = tables.pop()
        tables.extend(scope.get_children())
        reads |= {symbol.get_name() for symbol in scope.get_symbols()
                  if symbol.is_global() and (symbol.is_referenced() or symbol.get_name() in augmented)}
    return reads


def missing_stand_ins(source_file, function, namespace):
    """``name.attr`` reads in ``function`` of ``source_file`` on a stand-in of ``namespace`` that lacks ``attr``: a
    new call in the draw is named here instead of failing the composed draw as a whole."""
    tree = ast.parse((ADDON / source_file).read_text())
    body = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function)
    missing = set()
    for node in ast.walk(body):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            stand_in = namespace.get(node.value.id)
            if isinstance(stand_in, types.SimpleNamespace) and not hasattr(stand_in, node.attr):
                missing.add(node.value.id + "." + node.attr)
    # A module-level name the draw reads (a global the module added, e.g. Wave 4's ``_shape_batches``) that the probe
    # lacks: named here too, never a NameError deep in the composed draw. Python's own scope analysis decides what is
    # global (comprehensions, nested functions, ``global`` and parameters as the compiler sees them); ``x += 1`` reads
    # ``x`` although its target is a store.
    import builtins
    missing |= {name for name in global_reads(source_file, function)
                if name not in namespace and not hasattr(builtins, name)}
    return sorted(missing)


class ComposedDrawTests(unittest.TestCase):
    def _open_plus(self, view, state, controller, area):
        state["popover"] = {"kind": "add", "session": controller.state["id"],
                            "connection": controller.selection_connection_id, "scroll": 0, "query": "",
                            "collapsed": set(), "cursor": None}
        return self._paint_plus(view, state, controller)

    def _paint_plus(self, view, state, controller):
        view._draw_chat()
        return state["popup_hits"]

    def _scroll_plus_to_hit(self, view, state, controller, area, target):
        """Scroll the open + menu through real popover_event until ``target`` is painted as a live hit."""
        context = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
        for _ in range(40):
            self._paint_plus(view, state, controller)
            found = next((rect for rect, act, val in reversed(state["popup_hits"]) if (act, val) == target), None)
            if found is not None:
                return found
            chat_cover_input.popover_event(view.popover_event, context, controller, state,
                                           NS(type="WHEELDOWNMOUSE", value="PRESS"), 10, 10)
        self.fail(f"{target!r} never scrolled into painted + menu hits")

    def _click_plus_row(self, view, state, controller, area, target, *, mint_ticket=False):
        """Scroll + to ``target`` and drive MOUSEMOVE + LEFTMOUSE PRESS/RELEASE through real popover_event."""
        rect = self._scroll_plus_to_hit(view, state, controller, area, target)
        cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        context = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
        chat_cover_input.popover_event(view.popover_event, context, controller, state,
                                       NS(type="MOUSEMOVE", value="NOTHING"), cx, cy)
        if mint_ticket:
            angelo_guard_twin.press("canvas." + target[0], grant_guard.value_digest(target[1]))
        for value in ("PRESS", "RELEASE"):
            chat_cover_input.popover_event(view.popover_event, context, controller, state,
                                           NS(type="LEFTMOUSE", value=value), cx, cy)
        return rect

    def _focus_plus_row(self, view, state, controller, area, target):
        """Move keyboard focus in + through real popover_event until ``target`` is focused and shown."""
        context = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
        self._paint_plus(view, state, controller)
        for _ in range(60):
            if chat_popovers.key_focus(state) == target and chat_covers.shown_focus(state) == target:
                return
            chat_cover_input.popover_event(view.popover_event, context, controller, state,
                                           key_event("DOWN_ARROW"), 0, 0)
            self._paint_plus(view, state, controller)
        self.fail(f"keyboard navigation never reached painted + row {target!r}")

    def draw(self, steer=False, windows=(), batches=None, *, width=800, height=600, count=0, draft="", paged=False,
             connected=True, font_size=16, changed=0, queued=False, checkpoint=None, exercise=None, extra_blocks=None,
             row_count=None, usage_bar=0, sent_at=None):
        """The composed draw once; ``windows``: open window stand-ins or pointers, ``batches``: chat_view's shape cache."""
        calls, rows_at_page, fallback = [], [], []
        line = NS(body=draft, current_character=len(draft))
        space = NS(font_size=font_size, history=[line], session_uid=72, as_pointer=lambda: 72)
        area = NS(as_pointer=lambda: 71, session_uid=71, spaces=NS(active=space),
                  tag_redraw=lambda: None)   # chat_covers.redraw_at_lapse redraws a lapsed shield's controls.
        message = {"role": "user", "text": "Own message", "steer": True, "sent_at": sent_at}
        if checkpoint:
            message["checkpoint"] = checkpoint
        default_count = chat_history.PAGE_SIZE + 1 if paged else 1 if steer or count or queued or not connected else 0
        messages = [dict(message) for _ in range(default_count if row_count is None else row_count)]
        attachments = [dict(name=f"reference-{i}.txt", bytes=20, mime="text/plain") for i in range(count)]
        inbox = Inbox()
        if queued:
            inbox.hold("Revise the entrance", steerable=False)
        emitted = []
        controller = NS(state={"id": "chat-a", "messages": messages, "options": {"approval": "ASK"}},
                        busy=False, version=0, attachments=attachments, chosen_tools=[], inbox=inbox,
                        pending={}, turn_running=lambda: False, telemetry=NS(directory="fixture"),
                        selection_models=(), selection_connection_id="conn-1", voice=None, status="",
                        trusted_scripts=False, always_allow_scripts=False, emitted=emitted,
                        emit=lambda kind, data: emitted.append((kind, data)))
        controller.set_options = lambda **options: controller.state["options"].update(options)
        state = {}
        history = module("angelo_agent.chat_history", page=chat_history.page, prepare_scroll=chat_history.prepare_scroll,
                         move=chat_history.move,
                         height=chat_history.height, scroll=chat_history.scroll, draw=chat_history.draw,
                         group_blocks=lambda blocks, *args: blocks)

        def build(controller, ui, expanded, state, *args):
            rows_at_page.append(state["history_scroll"])
            page = history.page(controller.state["messages"], state, "chat-a")
            start = state["history_range"][0]
            built = [("user", item, [(item["text"], 0)], 100, start + index, min(160, width - 32))
                     for index, item in enumerate(page)]
            return extra_blocks(built, expanded, state) if extra_blocks is not None else built

        guard = NS(begin_draw=noop, call=lambda label, fn, *args, **kwargs: fn(*args),
                   checked=lambda blocks, *args: blocks, saved_state=lambda: None,
                   draw_plain=lambda *args: fallback.append(args), shown_approvals=lambda c, hits: hits,
                   draw_approval=noop,
                   errors=lambda: "")
        viewport = (0, 0, width, height)
        gpu_state = NS(blend_set=noop, color_mask_set=noop, scissor_get=lambda: viewport,
                       viewport_get=lambda: viewport, depth_mask_get=lambda: True, depth_mask_set=noop,
                       scissor_test_set=noop, scissor_set=noop)
        modules = {
            "console": module("angelo_agent.console", is_chat=lambda area: True),
            "ui": module("angelo_agent.ui", get_controller=lambda: controller, connection_available=lambda: connected,
                         connection_record=noop, ready_connections=lambda: (), model_choices=lambda *a: (),
                         main_window=lambda: probe.bpy.context.window, _controllers={"chat-a": controller}),
            "chosen_tools_host": module("angelo_agent.chosen_tools_host",
                                        fit_target=lambda _w: None, shown_name=lambda _t: ""),
            "chat_settings": module("angelo_agent.chat_settings", APPROVALS=chat_settings.APPROVALS,
                                    adaptive_enabled=chat_settings.adaptive_enabled,
                                    last_turn_effort=chat_settings.last_turn_effort,
                                    clean_options=chat_settings.clean_options,
                                    planning=chat_settings.planning, stored_options=chat_settings.stored_options,
                                    pinned_effort=chat_settings.pinned_effort, selected_model=noop),
            "chat_layout": chat_layout,
            "chat_popovers": module("angelo_agent.chat_popovers", effective_effort=noop, effort_name=noop,
                                     model_name=noop, compact_name=noop, supports_fast=noop,
                                     model_rows=lambda *a: [], key_focus=chat_popovers.key_focus,
                                     reveal_focused=chat_popovers.reveal_focused,
                                     effort_choices=lambda *a: (), reveal_model=noop, slider_value=noop, tab=noop,
                                     by_key=chat_popovers.by_key,
                                     wheel_scroll=getattr(chat_popovers, "wheel_scroll", None)),
            "voice_ui": module("angelo_agent.voice_ui", mic_visible=lambda *args: False),
            "agent_workspace_ui": module("angelo_agent.agent_workspace_ui", native_cards=lambda c: [],
                                          control_lines=noop, preview_available=noop, draw_native_preview=noop),
            "chat_usage": module("angelo_agent.chat_usage", bar_height=lambda *args: usage_bar,
                                 draw_bar_safely=lambda v, st, c, w, h, conn:
                                     st["hits"].append(((0, h - usage_bar, w, usage_bar), "usage", None)),
                                 draw=chat_usage.draw, dispatch=chat_usage.dispatch),
        }
        probe = module("composed_chat_draw", __package__="angelo_agent")
        tokens = NS(CANVAS=object(), BUBBLE=object(), MUTED=object())
        with mock.patch.dict(sys.modules, welcome_fixture.fake_modules()):
            from angelo_agent import canvas_wrap, chat_reconnect
        font = welcome_fixture.FakeBlf()

        def wrap(value, width, size, face, ordered=True):
            return tuple(canvas_wrap.iter_wrap(value, width, size, face, ordered=ordered))

        def iter_wrap(value, width, size, face, ordered=True, *, scale=None):
            return canvas_wrap.iter_wrap(value, width, size, face, ordered=ordered,
                                         scale=1.0 if scale is None else scale)

        def measure(value, size=14, *args, **kwargs):
            return welcome_fixture.measure(value, size)

        def clip(*rect):
            return contextlib.nullcontext(NS(rect=rect))

        vars(probe).update(
            sys=sys, time=time,
            bpy=NS(context=NS(area=area, region=region_box(width, height),
                              window=NS(as_pointer=lambda: 700, session_uid=700),
                              window_manager=NS(windows=[
                                  NS(as_pointer=lambda p=w: p, session_uid=w) if isinstance(w, int) else w
                                  for w in windows]))),
            gpu=NS(matrix=NS(push=noop, pop=noop, scale=noop, translate=noop), state=gpu_state),
            _enabled=True, _scale=1, _font=0, ui_scale=lambda: 1, _views={71: state},
            _shape_batches={} if batches is None else batches,   # chat_view's shape cache, pruned per window.
            _scroll={(71, "chat-a"): 37 if not paged else 0}, _errors={}, draw_count=0, last_error=None,
            chat_guard=guard, canvas_rtl=NS(begin=noop, end=noop, drawn=lambda rect: rect),
            composer_chips=composer_chips, chat_composer=chat_composer, chat_reconnect=chat_reconnect,
            wrap=wrap, _wrap=canvas_wrap.wrap, iter_wrap=iter_wrap,
            wrap_prefix=(lambda v, w, s, f, lim, ordered=True, *, scale=None:
                         canvas_wrap.wrap_prefix(v, w, s, f, ordered, 1.0 if scale is None else scale, lim))
                        if hasattr(canvas_wrap, "wrap_prefix") else None,
            change_counts=lambda messages: (changed, 0, 0), file_counts=lambda messages: (0, 0, 0),
            shape=noop, stroke=noop, text=lambda *args, **kwargs: calls.append(args), icon=noop, measure=measure,
            iface_=lambda value, **fields: value, elide=lambda value, width, size=14: canvas_rtl.elide(
                value, lambda part: measure(part, size), width),
            BG=(0, 0, 0, 1), POPOVER=(.15, .15, .15, 1), TEXT=(1, 1, 1, 1), MUTED=(.5, .5, .5, 1), LINE=(.3, .3, .3, 1),
            restore_link=lambda width, label: (0, (0, 1)),
            tk=tokens, chat_history=history, chat_blocks=NS(build=build, cards=lambda *args: []),
            marble_draw=NS(with_hero=lambda blocks, c: blocks), _flow_wrap=lambda v, w, s: wrap(v, w, s, 0),
            chat_welcome=NS(draw_empty=noop),
            chat_pending=chat_pending,
            approval_wait=NS(place=lambda state, c, blocks, scroll, visible, clip=None: scroll,
                             top_room=lambda state, total, visible, clip=None: 0,
                             max_scroll=lambda state, total, visible, clip=None: max(0, total - visible),
                             layout_height=lambda state, total, visible, clip=None: max(total, visible)),
            _scissor=lambda *args: args,
            chat_rows=NS(ROLES={"expander"},
                         draw=lambda role, msg, rows, bh, key, top, bottom, w, s, lh, st:
                         st["hits"].append(((16, bottom + 10, max(40, w - 32), 24), "expand", key))),
            chat_scrollbar=NS(draw=noop), clipped_hits=clipped_hits, clip_rect=clip_rect, _this_module=lambda: probe,
            chat_card_draw=chat_card_draw, chat_start_states=NS(draw_blocked=noop),
            chat_notices=NS(draw=noop), chat_replies=NS(draw=noop),
            canvas_controls=NS(draw_canvas=noop),
            grant_guard=grant_guard,
            scissor_rect=NS(host=lambda: NS(begin=lambda: NS(end=noop, reapply=noop)),
                            clip=clip))
        modules["chat_view"] = probe
        injected = {"composed_chat_draw": probe, "bpy": probe.bpy, "gpu": probe.gpu}
        injected.update({"angelo_agent." + name: child for name, child in modules.items()})
        wanted = {"_draw_chat", "_user_footer", "draw_popover", "dispatch_action", "dispatch_popup", "popover_event",
                  "show_popover", "inside"}
        if "def _popup_fast(" in (ADDON / "chat_view.py").read_text():
            wanted.add("_popup_fast")
        definitions("chat_view.py", wanted, vars(probe))
        self.assertEqual(missing_stand_ins("chat_view.py", "_draw_chat", vars(probe)), [],
                         "every module the draw reads has a stand-in for each name it reads")
        options = [dict(action="welcome_connect", value="codex_subscription", label="Sign in with ChatGPT", note=""),
                   dict(action="welcome_api_key", value=None, label="Use an API key", note="")]
        from angelo_agent import scissor_rect
        # Fonts, GPU, voice and provider choices are the boundaries. Draw and clip layout use their real owners.
        with contextlib.ExitStack() as package_patches, \
                mock.patch.dict(sys.modules, injected), mock.patch.object(canvas_wrap, "blf", font), \
                mock.patch.object(scissor_rect, "clip", clip), mock.patch.object(canvas_controls, "ring"), \
                mock.patch.object(chat_composer, "hint", return_value="Do anything"), \
                mock.patch.object(composer_chips, "_picture"), \
                mock.patch.object(chat_card_draw, "_measure", measure), \
                mock.patch.object(chat_pending, "steer_caption", return_value="Delivered while working" if steer else None), \
                mock.patch.object(chat_scrollbar, "_fade_later"), \
                mock.patch.dict(chat_reconnect.quick_connect._flows, {}, clear=True), \
                mock.patch.object(chat_reconnect.chat_welcome, "_options", return_value=options):
            for name, child in modules.items():
                package_patches.enter_context(mock.patch.object(angelo_agent, name, child, create=True))
            def frame():
                previous = probe.draw_count
                probe._draw_chat()
                self.assertIsNone(probe.last_error, "the actual composed draw must reach completion")
                self.assertEqual(fallback, [], "a row fallback cannot hide a composition NameError")
                self.assertEqual(probe.draw_count, previous + 1)

            frame()
            if exercise is not None:
                exercise(state, frame, probe, controller, area)
        return calls, rows_at_page, tokens, state

    def test_a_closed_windows_shape_batches_are_dropped_and_live_ones_kept(self):
        """5a443b88708: the draw drops the cached shapes of a window that has closed (keyed by its pointer first); an
        open window's and the window-less ones (pointer 0) stay."""
        batches = {(1, "a"): "live", (2, "a"): "closed", (2, "b"): "closed too", (0, "x"): "no window"}
        self.draw(windows=[1], batches=batches)
        self.assertEqual(batches, {(1, "a"): "live", (0, "x"): "no window"})

    def test_no_shape_batch_is_dropped_while_its_window_is_open(self):
        batches = {(1, "a"): "one", (2, "a"): "two"}
        self.draw(windows=[1, 2], batches=dict(batches))
        kept = dict(batches)
        self.draw(windows=[2, 1], batches=kept)
        self.assertEqual(kept, batches)

    def test_actual_draw_reads_editor_scroll_before_page(self):
        _, observed, _, _ = self.draw()
        self.assertEqual(observed, [37])

    def test_actual_draw_delivered_steer_uses_theme_role(self):
        calls, _, tokens, _ = self.draw(steer=True)
        captions = [args for args in calls if args[0] == "Delivered while working"]
        self.assertEqual(len(captions), 1)
        self.assertIs(captions[0][-1], tokens.MUTED)

    def test_actual_draw_displays_a_sent_time_under_the_user_bubble(self):
        from angelo_agent.ui_formats import message_time

        epoch = 1765000000
        calls, _, tokens, _ = self.draw(steer=True, sent_at=epoch)
        clock = next(args for args in calls if args[0] == message_time({"sent_at": epoch}))
        caption = next(args for args in calls if args[0] == "Delivered while working")
        self.assertGreater(clock[2], caption[2], "The timestamp and caption have separate baselines")
        self.assertIs(clock[-1], tokens.MUTED)

    def test_timestamp_keeps_restore_hit_below_its_own_line(self):
        from angelo_agent.ui_formats import message_time

        epoch = 1765000000
        calls, _, _, state = self.draw(steer=True, checkpoint="checkpoint", sent_at=epoch)
        clock = next(args for args in calls if args[0] == message_time({"sent_at": epoch}))
        restore, = [rect for rect, action, value in state["hits"] if (action, value) == ("restore", "checkpoint")]
        self.assertLessEqual(restore[1] + restore[3], clock[2], "Restore never claims the timestamp's line")

    def test_reply_timestamp_keeps_upstream_selection_layout_metadata(self):
        from angelo_agent import chat_replies, ui_formats

        view = NS(_font=0, _mono=0, _scale=1.0)
        message = {"text": "Reply", "sent_at": 1765000000}
        with mock.patch.object(chat_replies, "_view", return_value=view), \
                mock.patch.object(chat_replies, "_layout", return_value=((), 22)):
            block = chat_replies.block(message, "reply", "Reply", 360, 14, 22)
        self.assertEqual(block[1]["_transcript_text"], "Reply")
        self.assertEqual(block[1]["_transcript_layout"], (328, 14, 22, 0, 0, 1.0))
        self.assertEqual(block[1]["_message_time"], ui_formats.message_time(message))
        self.assertEqual(block[3], 22 + 26 + 16, "timestamp reserves its own footer line")

    def test_draft_chips_and_transcript_share_the_first_draw_with_history(self):
        for width, height, count, font_size, paged in ((130, 180, 2, 16, False), (84, 117, 1, 16, True),
                                                       (84, 117, 3, 18, True), (97, 131.5, 4, 19, True)):
            with self.subTest(width=width, height=height, references=count, font_size=font_size, paged=paged):
                _, _, _, state = self.draw(width=width, height=height, count=count, paged=paged,
                                           font_size=font_size, draft="Light\nGlass\nFrame")
                _, floor, _, room = state["message_viewport"]
                chip = state["chip_tray"]["rect"]
                self.assertGreaterEqual(room, state["font_size"] + 8, "reserve one whole transcript line")
                history = chat_history.BAR_HEIGHT if any(action == "history" for _, action, _ in state["hits"]) else 0
                self.assertAlmostEqual(floor + room, height - history)
                self.assertLessEqual(chip[1] + chip[3], floor)
                self.assertLessEqual(state["composer"][1] + state["composer"][3], chip[1])
                self.assertTrue(state["draft_rows"])
                remove, = [rect for rect, action, value in state["hits"] if (action, value) == ("remove_reference", 0)]
                self.assertGreaterEqual(remove[3], composer_chips.MIN_CHIP_HEIGHT)
                self.assertEqual(clip_rect(remove, chip), remove)

    def test_reopened_disconnected_chat_keeps_its_direct_connect_hit(self):
        for width, height, paged in ((84, 117, False), (84, 117, True), (103, 132.5, True)):
            with self.subTest(width=width, height=height, paged=paged):
                _, _, _, state = self.draw(width=width, height=height, paged=paged, connected=False)
                action = ("welcome_connect", "codex_subscription")
                hit, = [rect for rect, *target in state["hits"] if tuple(target) == action]
                self.assertEqual(clip_rect(hit, state["welcome_viewport"]), hit)
                self.assertGreaterEqual(hit[3], state["font_size"] + 4)
                self.assertGreaterEqual(state["message_viewport"][3], state["font_size"] + 8,
                                        "a full reconnect row leaves one whole transcript line")

    def test_competing_bands_draw_or_fold_whole_in_a_short_paged_chat(self):
        for connected, count, changed, queued, font_size in (
                (True, 0, 1, False, 20), (False, 0, 1, False, 20), (False, 1, 0, False, 16),
                (False, 1, 0, False, 20), (True, 1, 0, False, 16), (True, 0, 0, True, 20)):
            with self.subTest(connected=connected, references=count, changes=changed, queued=queued, font_size=font_size):
                def check(state, frame, view, controller, area):
                    _, bottom, _, room = state["message_viewport"]
                    line = state["font_size"] + 8
                    self.assertGreaterEqual(room, line, "optional bands may only spend room beyond one text line")
                    actions = {(action, value): rect for rect, action, value in state["hits"]}
                    self.assertNotIn(("changes", None), actions, "omit a pill as a whole when it intersects history")
                    if (connected, count, changed, queued) == (True, 0, 1, False):
                        history = actions["history", "first"]
                        self.assertEqual(history[1], bottom + room, "history shares an edge with the transcript")
                        self.assertEqual(history[3], chat_history.BAR_HEIGHT)
                    connect = ("welcome_connect", "codex_subscription")
                    if not connected and (not count or font_size == 16):
                        row = actions[connect]
                        self.assertGreaterEqual(row[3], state["font_size"] + 4, "draw the complete reconnect action")
                        self.assertLessEqual(row[1] + row[3], bottom, "reconnect keeps its own band")
                        self.assertGreater(row[1], sum(state["composer_card"][1::2]), "keep the composer seam")
                    elif not connected:
                        self.assertNotIn(connect, actions, "omit a reconnect row below its minimum height")
                    overflow = {row["value"] for row in chat_band_overflow.rows(view, state, controller, 84)}
                    if changed:
                        self.assertIn(("changes", None), overflow, "the folded Changes pill keeps its action")
                    if ("history", "first") not in actions:
                        self.assertIn(("history", "first"), overflow, "history can still be opened from +")
                    if not connected and connect not in actions:
                        self.assertIn(connect, overflow, "a hidden reconnect keeps direct Connect in +")
                    if queued:
                        item, = controller.inbox.items()
                        self.assertIn(("pending_edit", item.id), overflow, "the queue stays editable from +")
                        self.assertNotIn(("pending_edit", item.id), actions, "an oversized tray stays out of the transcript")
                        with mock.patch.object(view, "dispatch_action", create=True) as dispatch:
                            from angelo_agent import chat_add_nav
                            state["popover"] = {"kind": "add"}
                            chat_add_nav.dispatch(NS(), controller, state, "popup_add_composer", ("pending_edit", item.id))
                        dispatch.assert_called_once_with(mock.ANY, controller, "pending_edit", item.id)

                    # One user block has space below its line for the bubble and Restore. A short wheel step must
                    # let the person land on the line even when the first frame is at the bottom of that padding.
                    with mock.patch.object(view, "text") as text:
                        for _ in range(24):
                            text.reset_mock()
                            frame()
                            if any(args[0] == "Own message" and bottom <= args[2] - 2
                                   and args[2] + args[3] + 2 <= bottom + room for args, _ in text.call_args_list):
                                break
                            chat_scrollbar.handle(NS(type="WHEELUPMOUSE"), state, area, 40, bottom + 2,
                                                  state["scroll_key"], view._scroll)
                        else:
                            self.fail("the short transcript can scroll a whole message line into its viewport")
                self.draw(width=84, height=117, paged=True, connected=connected, count=count, changed=changed,
                          queued=queued, font_size=font_size, draft="Wax", exercise=check)

    def test_changes_pill_reappears_between_the_composer_and_the_reconnect_row(self):
        def check(state, frame, view, controller, area):
            pills = [rect for rect, action, _ in state["hits"] if action == "changes"]
            self.assertEqual(len(pills), 1, "a Changes pill returns when there is room for it")
            pill, = pills
            reconnect = [rect[1] for rect, action, _ in state["hits"] if action.startswith("welcome_")]
            self.assertTrue(reconnect, "the taller saved chat also shows its reconnect choices")
            self.assertGreater(pill[1], sum(state["composer_card"][1::2]))
            self.assertEqual(pill[3], chat_card_draw.PILL_H, "a fitted Changes pill is painted at its full height")
            self.assertLessEqual(pill[1] + pill[3], min(reconnect), "the pill's paint ends before reconnect's controls")
            self.assertFalse(state["band_overflow"]["changes"])

        self.draw(width=147, height=246.5, paged=True, connected=False, changed=1, draft="Wax", exercise=check)

    def test_paged_chat_tabs_through_three_retained_files_with_a_draw_after_each_step(self):
        from angelo_agent import canvas_controls

        for height in (117, 147):
            with self.subTest(height=height):
                expected = ([("history", "first"), ("history", "earlier")] if height == 147 else [])
                expected += [("remove_reference", index) for index in range(3)] + [("attach", None), ("send", None)]

                def walk(state, frame, view, controller, area):
                    for backwards in (False, True):
                        self.assertIsNone(state.get("focus"))
                        order = expected[::-1] if backwards else expected
                        for target in [*order, None]:
                            event = NS(type="TAB", value="PRESS", shift=backwards, ctrl=False, alt=False, oskey=False)
                            canvas_controls.key(event, state, area.tag_redraw)
                            frame()
                            self.assertEqual(state.get("focus"), target, "painted and hidden chips share one Tab order")
                            if target is not None:
                                self.assertIn(target, [hit[1:] for hit in state["hits"]], "the final band reveals the stop")
                    # A burst of Tab keys between frames must reveal the last chip the person chose.
                    event = NS(type="TAB", value="PRESS", shift=False, ctrl=False, alt=False, oskey=False)
                    for _ in expected[:-2]:
                        canvas_controls.key(event, state, area.tag_redraw)
                    frame()
                    self.assertEqual(state["focus"], ("remove_reference", 2))
                    self.assertIn(state["focus"], [hit[1:] for hit in state["hits"]],
                                  "the last Tab before a draw owns the tray reveal")
                self.draw(width=84, height=height, count=3, paged=True, draft="Wax", exercise=walk)

    def test_saved_chat_tabs_from_history_and_transcript_into_compact_reconnect(self):
        from angelo_agent import canvas_controls

        expected = [("history", "first"), ("history", "earlier"), ("restore", "checkpoint"),
                    ("welcome_connect", "codex_subscription"), ("welcome_api_key", None), ("attach", None), ("send", None)]

        def walk(state, frame, view, controller, area):
            self.assertGreater(state["welcome_overflow"], 0)
            self.assertIn(("restore", "checkpoint"), [hit[1:] for hit in state["hits"]])
            for backwards in (False, True):
                for target in [*(expected[::-1] if backwards else expected), None]:
                    event = NS(type="TAB", value="PRESS", shift=backwards, ctrl=False, alt=False, oskey=False)
                    canvas_controls.key(event, state, area.tag_redraw)
                    frame()
                    self.assertEqual(state.get("focus"), target, "compact reconnect stays between transcript and toolbar")

        self.draw(width=84, height=160, paged=True, connected=False, checkpoint="checkpoint", draft="Wax", exercise=walk)

    def test_compact_to_full_reconnect_transition_syncs_scroll_for_keyboard_activation(self):
        def check(state, frame, view, controller, area):
            def press_key(kind, value="PRESS", repeat=False):
                return chat_key_arming.key(key_event(kind, value, repeat=repeat), state, area.tag_redraw, controller,
                                           lambda action, payload: dispatched.append((kind, action, payload)),
                                           hits_for=view.bpy.context.region)

            dispatched = []
            first = ("welcome_connect", "codex_subscription")
            second = ("welcome_api_key", None)
            self.assertGreater(state["welcome_overflow"], 0, "starts in compact reconnect")
            vp = state["welcome_viewport"]
            self.assertTrue(chat_welcome_scroll.handle(NS(type="WHEELDOWNMOUSE"), state, area, vp[0] + 5, vp[1] + 5, 1.0))
            self.assertGreater(state["welcome_offset"], 0)
            # Focus the lower option so compact redraw genuinely stays at a nonzero welcome_offset immediately before
            # enlarging to the full reconnect row (the exact failure where full draw left welcome_offset > 0).
            state["focus"] = second
            frame()
            self.assertGreater(state["welcome_offset"], 0, "offset stays nonzero right before compact -> full resize")
            self.assertIn(second, [hit[1:] for hit in state["hits"]])
            # Arm while compact at nonzero offset, then enlarge and release before redraw: stale arm cannot dispatch.
            press_key("RET", "PRESS")
            view.bpy.context.region = region_box(420, 400)
            press_key("RET", "RELEASE")
            self.assertEqual(dispatched, [], "release after resize before redraw cannot dispatch stale compact hit")
            # Return to compact at nonzero offset, arm, enlarge + redraw, then release: pre-resize arm cannot dispatch.
            view.bpy.context.region = region_box(84, 117)
            frame()
            vp = state["welcome_viewport"]
            chat_welcome_scroll.handle(NS(type="WHEELDOWNMOUSE"), state, area, vp[0] + 5, vp[1] + 5, 1.0)
            state["focus"] = second
            frame()
            self.assertGreater(state["welcome_offset"], 0, "still genuinely nonzero immediately before growth")
            press_key("RET", "PRESS")
            view.bpy.context.region = region_box(420, 400)
            frame()
            press_key("RET", "RELEASE")
            self.assertEqual(dispatched, [], "pre-resize arm cannot dispatch after compact->full redraw")
            # Full reconnect draws at scroll zero and syncs welcome_offset so Return and Space activate either option.
            self.assertEqual(state["welcome_offset"], 0)
            self.assertEqual(state["welcome_overflow"], 0)
            for target in (first, second):
                self.assertIn(target, [hit[1:] for hit in state["hits"]])
                state["focus"] = target
                for kind in ("RET", "SPACE"):
                    press_key(kind, "PRESS")
                    press_key(kind, "RELEASE")
            self.assertEqual(dispatched, [("RET", *first), ("SPACE", *first), ("RET", *second), ("SPACE", *second)])
            # Shrink back to compact, focus first option, wheel away without redraw: Return reveals rather than firing.
            dispatched.clear()
            view.bpy.context.region = region_box(84, 117)
            state["focus"] = first
            frame()
            self.assertGreater(state["welcome_overflow"], 0)
            vp = state["welcome_viewport"]
            self.assertTrue(chat_welcome_scroll.handle(NS(type="WHEELDOWNMOUSE"), state, area, vp[0] + 5, vp[1] + 5, 1.0))
            press_key("RET", "PRESS")
            press_key("RET", "RELEASE")
            self.assertEqual(dispatched, [], "wheeled compact reconnect must not activate before redraw")
            frame()
            self.assertIn(first, [hit[1:] for hit in state["hits"]], "Return scheduled a reveal on redraw")
            press_key("RET", "PRESS")
            press_key("RET", "RELEASE")
            self.assertEqual(dispatched, [("RET", *first)])
            # Shrink until reconnect folds into +: omitted reconnect cannot activate.
            dispatched.clear()
            view.bpy.context.region = region_box(84, 85)
            frame()
            self.assertNotIn(first, [hit[1:] for hit in state["hits"]])
            press_key("RET", "PRESS")
            press_key("RET", "RELEASE")
            self.assertEqual(dispatched, [])

        self.draw(width=84, height=117, connected=False, exercise=check)

    def test_transcript_wheel_offscreen_redraw_and_real_page_boundary_never_submit_draft(self):
        def add_expander(blocks, expanded, state):
            # Present only on the latest page (blocks ending at the final message), exercising a real page boundary.
            if state["history_range"][1] != state["history_range"][2]:
                return blocks
            return blocks[:-1] + [("expander", {"text": "Steps"}, [("Steps", 0)], 260, "exp-1", 200)] + blocks[-1:]

        def check(state, frame, view, controller, area):
            dispatched = []
            context = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                         space_data=area.spaces.active)

            def dispatch(action, value):
                dispatched.append((action, value))
                view.dispatch_action(context, controller, action, value)

            def send_key(kind, value="PRESS", *, repeat=False, shift=False):
                return chat_key_arming.key(key_event(kind, value, repeat=repeat, shift=shift), state, area.tag_redraw,
                                           controller, dispatch, hits_for=view.bpy.context.region)

            target = ("expand", "exp-1")
            self.assertGreater(state["history_range"][0], 0, "real earlier history page exists beyond PAGE_SIZE")
            self.assertIn(target, [hit[1:] for hit in state["hits"]], "expander starts visible in the transcript")
            vp = state["message_viewport"]
            for kind in ("RET", "SPACE"):
                with self.subTest(key=kind):
                    dispatched.clear()
                    view._scroll[state["scroll_key"]] = 37
                    state["focus"] = target
                    frame()
                    self.assertIn(target, [hit[1:] for hit in state["hits"]])
                    # Arm on visible expander, wheel far enough to move hit out of viewport, release before draw.
                    send_key(kind, "PRESS")
                    for _ in range(2):
                        self.assertTrue(chat_scrollbar.handle(NS(type="WHEELUPMOUSE"), state, area, 40, vp[1] + 20,
                                                              state["scroll_key"], view._scroll))
                    send_key(kind, "RELEASE")
                    self.assertEqual(dispatched, [], "release after transcript wheel before redraw must not dispatch")
                    self.assertNotIn("exp-1", state["expanded"])
                    # After redraw the expander hit is clipped out: Return consumes gesture and reveals it.
                    frame()
                    self.assertNotIn(target, [hit[1:] for hit in state["hits"]])
                    self.assertIs(send_key(kind, "PRESS"), False, "must not fall through to composer execute")
                    self.assertIs(send_key(kind, "PRESS", repeat=True), False)
                    self.assertIs(send_key(kind, "RELEASE"), False)
                    self.assertEqual(dispatched, [])
                    frame()
                    self.assertIn(target, [hit[1:] for hit in state["hits"]], "Return scrolled the expander back in")
                    send_key(kind, "PRESS")
                    send_key(kind, "RELEASE")
                    self.assertEqual(dispatched, [target])
                    self.assertIn("exp-1", state["expanded"])
                    state["expanded"].clear()
            # MUST 3: leave text in composer, focus expander, wheel until its ENTIRE block leaves the viewport,
            # redraw so it drops out of drawn blocks -> Return MUST consume the gesture (never return None to
            # console.execute) AND preserve focus identity to reveal the expander on redraw!
            dispatched.clear()
            view._scroll[state["scroll_key"]] = 37
            state["focus"] = target
            frame()
            for _ in range(16):
                chat_scrollbar.handle(NS(type="WHEELUPMOUSE"), state, area, 40, vp[1] + 20,
                                      state["scroll_key"], view._scroll)
            frame()
            self.assertNotIn(target, [hit[1:] for hit in state["hits"]], "entire expander block is off screen")
            self.assertEqual(state["focus"], target)
            self.assertIs(send_key("RET", "PRESS"), False, "off-screen focused expander Return must not submit draft")
            self.assertIs(send_key("RET", "PRESS", repeat=True), False, "held Return repeat must not submit draft")
            self.assertIs(send_key("RET", "RELEASE"), False, "held Return release is consumed")
            self.assertEqual(dispatched, [])
            self.assertEqual(state["focus"], target, "focus identity preserved to reveal the expander")
            frame()
            self.assertIn(target, [hit[1:] for hit in state["hits"]], "Return revealed the wholly off-screen expander")
            send_key("RET", "PRESS")
            send_key("RET", "RELEASE")
            self.assertEqual(dispatched, [target])
            # Real page boundary transition (from page [12, 172) to page [0, 160)):
            dispatched.clear()
            before_range = state["history_range"]
            send_key("RET", "PRESS")
            chat_history.move(state, "first")
            send_key("RET", "RELEASE")
            self.assertEqual(dispatched, [], "real page boundary invalidates armed release before redraw")
            frame()
            self.assertNotEqual(state["history_range"], before_range, "actually crossed a history page boundary")
            self.assertEqual(state["history_range"][0], 0)
            # Even after the focused expander paged off to another page, the first Return aimed at it consumes the
            # gesture (never submitting the draft), and only a subsequent fresh Return returns to the composer.
            self.assertIs(send_key("RET", "PRESS"), False)
            self.assertIs(send_key("RET", "PRESS", repeat=True), False)
            self.assertIs(send_key("RET", "RELEASE"), False)
            self.assertIsNone(send_key("RET", "PRESS"), "a fresh Return after clearing lost focus reaches the composer")
            # Wheeling the transcript never blocks activating a non-transcript control (toolbar +).
            chat_history.move(state, "latest")
            frame()
            dispatched.clear()
            state["focus"] = ("attach", None)
            frame()
            send_key("RET", "PRESS")
            chat_scrollbar.handle(NS(type="WHEELUPMOUSE"), state, area, 40, vp[1] + 20,
                                  state["scroll_key"], view._scroll)
            with mock.patch.object(view, "dispatch_action") as mocked:
                send_key("RET", "RELEASE")
            mocked.assert_called_once_with(mock.ANY, controller, "attach", None)

        self.draw(width=320, height=320, draft="Keep this draft", row_count=chat_history.PAGE_SIZE + 12,
                  extra_blocks=add_expander, exercise=check)

    def test_plus_this_chat_exposes_and_dispatches_pending_actions_for_older_narrow_and_omitted_trays(self):
        # (a) 300x320 with transcript and room for 1 bubble: older queued message gets real + > This chat menu input.
        def check_partial(state, frame, view, controller, area):
            older = controller.inbox.hold("Older waiting message", steerable=False)
            newer = controller.inbox.hold("Newest waiting message", steerable=False)
            frame()
            shown_edits = {val for _, act, val in state["hits"] if act == "pending_edit"}
            self.assertEqual(shown_edits, {newer.id}, "only the newest bubble fits in the 300x320 tray")
            self._open_plus(view, state, controller, area)
            stops = {stop[1] for stop in state["popover"]["stops"] if stop[0] == "popup_add_composer"}
            self.assertIn(("pending_edit", older.id), stops)
            self.assertIn(("pending_remove", older.id), stops)
            self.assertNotIn(("pending_edit", newer.id), stops, "already visible bubble is not duplicated")
            with mock.patch("angelo_agent.drafts.read_chat_draft", return_value=("", 0)), \
                    mock.patch("angelo_agent.drafts.write_chat_draft") as write_draft:
                self._click_plus_row(view, state, controller, area, ("popup_add_composer", ("pending_edit", older.id)))
            write_draft.assert_called_once()
            self.assertEqual(write_draft.call_args.args[1][0], "Older waiting message")
            self.assertEqual([item.id for item in controller.inbox.items()], [newer.id])

        self.draw(width=300, height=320, row_count=2, exercise=check_partial)

        # (b) Narrow, tall chat: paused bubble fits vertically while right-aligned Edit/Send cannot fit horizontally.
        def check_narrow(state, frame, view, controller, area):
            item = controller.inbox.hold("Paused narrow message", steerable=False)
            controller.inbox.turn_ended(False, "stopped")
            frame()
            pending_hits = [(rect, act, val) for rect, act, val in state["hits"] if act.startswith("pending_")]
            self.assertTrue(pending_hits, "bubble still draws what fits horizontally")
            for rect, act, _ in pending_hits:
                self.assertGreaterEqual(rect[0], 0, f"{act} must not clip past left edge")
                self.assertLessEqual(rect[0] + rect[2], 110, f"{act} must not clip past right edge")
            shown = {(act, val) for _, act, val in pending_hits}
            self.assertIn(("pending_remove", item.id), shown)
            self.assertNotIn(("pending_send", item.id), shown)
            self.assertNotIn(("pending_edit", item.id), shown)
            self._open_plus(view, state, controller, area)
            stops = {stop[1] for stop in state["popover"]["stops"] if stop[0] == "popup_add_composer"}
            self.assertIn(("pending_send", item.id), stops)
            self.assertIn(("pending_edit", item.id), stops)
            self.assertNotIn(("pending_remove", item.id), stops)
            self._click_plus_row(view, state, controller, area, ("popup_add_composer", ("pending_send", item.id)))
            self.assertEqual(item.phase, WAITING, "clicking painted Send row in + resumes the paused message")
            # Running steerable turn at narrow width: Now / After this turn overflow to + and dispatch via menu click.
            controller.turn_running = lambda: True
            with mock.patch.object(chat_pending, "steerable", return_value=True):
                frame()
                self._open_plus(view, state, controller, area)
                self._click_plus_row(view, state, controller, area,
                                     ("popup_add_composer", ("pending_mode", (item.id, STEER))))
            self.assertEqual(item.mode, STEER)

        self.draw(width=110, height=400, row_count=1, exercise=check_narrow)

        # (c) Fully omitted tray: scroll + to the exact painted pending_remove row and click it through menu input.
        def check_omitted(state, frame, view, controller, area):
            item, = controller.inbox.items()
            controller.inbox.turn_ended(False, "stopped")
            frame()
            self.assertEqual([h for h in state["hits"] if h[1].startswith("pending_")], [])
            self._open_plus(view, state, controller, area)
            stops = {stop[1] for stop in state["popover"]["stops"] if stop[0] == "popup_add_composer"}
            for action in ("pending_edit", "pending_remove", "pending_send"):
                self.assertIn((action, item.id), stops)
            self._click_plus_row(view, state, controller, area, ("popup_add_composer", ("pending_remove", item.id)))
            self.assertEqual(len(controller.inbox), 0)

        self.draw(width=84, height=117, font_size=20, queued=True, draft="Wax", exercise=check_omitted)

    def test_holding_return_on_overflow_edit_consumes_full_gesture_through_key_up(self):
        """MUST 2: holding Return on an older hidden bubble's Edit row moves text into the draft and closes +,
        while repeats and key-up of that same Return press never submit or queue the edited draft."""
        def check(state, frame, view, controller, area):
            older = controller.inbox.hold("Older message to revise", steerable=False)
            controller.inbox.hold("Newest visible message", steerable=False)
            frame()
            self._open_plus(view, state, controller, area)
            target = ("popup_add_composer", ("pending_edit", older.id))
            self._focus_plus_row(view, state, controller, area, target)
            context = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                         space_data=area.spaces.active)
            written = []
            with mock.patch("angelo_agent.drafts.read_chat_draft", return_value=("", 0)), \
                    mock.patch("angelo_agent.drafts.write_chat_draft",
                               side_effect=lambda sp, val, *a: written.append(val[0])):
                chat_cover_input.popover_event(view.popover_event, context, controller, state,
                                               key_event("RET", "PRESS"), 0, 0)
            self.assertEqual(written, ["Older message to revise"])
            self.assertIsNone(state.get("popover"), "overflow Edit dismissed the + menu")
            self.assertTrue(canvas_focus.swallowing(state, "RET"), "dismissed menu keeps owning RET until key-up")
            # Simulate modal restoring composer focus after dismissal, then receiving repeats & release of the SAME RET:
            state["focused"] = True
            for repeat_ev in (key_event("RET", "PRESS", repeat=True),
                              key_event("RET", "PRESS", repeat=True, shift=True)):
                handled = chat_key_arming.key(repeat_ev, state, area.tag_redraw, controller,
                                              lambda *a: self.fail("repeat must not dispatch a control"),
                                              hits_for=view.bpy.context.region)
                self.assertIs(handled, False, "Return repeat after menu dismissal must never reach console.execute")
            release = key_event("RET", "RELEASE")
            self.assertTrue(canvas_controls.releases(release, state), "modal admits swallowed RET key-up")
            self.assertIs(chat_key_arming.key(release, state, area.tag_redraw, controller,
                                              lambda *a: self.fail("release must not dispatch"),
                                              hits_for=view.bpy.context.region), False)
            self.assertFalse(canvas_focus.swallowing(state, "RET"))
            # Only a brand-new Return press reaches the composer's execute path.
            self.assertIsNone(chat_key_arming.key(key_event("RET", "PRESS"), state, area.tag_redraw, controller,
                                                  lambda *a: None, hits_for=view.bpy.context.region))

        self.draw(width=300, height=320, row_count=2, exercise=check)

    def test_hidden_pending_messages_show_distinct_positions_filenames_context_and_bounded_preview(self):
        """MUST 4 + SHOULD 7: picture-only messages with different images and messages with identical first lines
        carry distinct queue positions and identifying context in both subtitles and tooltips, and long prompts do
        not wrap the full 32,000-character body during resize."""
        def check(state, frame, view, controller, area):
            pic_a = controller.inbox.hold("", [{"name": "front.png", "mime": "image/png", "bytes": 100}],
                                          steerable=False)
            pic_b = controller.inbox.hold("", [{"name": "side.png", "mime": "image/png", "bytes": 100}],
                                          steerable=False)
            line_a = controller.inbox.hold("Fix the roof\nuse slate tiles", steerable=False)
            line_b = controller.inbox.hold("Fix the roof\nuse copper sheets", steerable=False)
            long_msg = controller.inbox.hold(("Long prompt header " * 1600).strip(), steerable=False)
            ws_only = controller.inbox.hold(" " * 600 + "After leading spaces", steerable=False)
            ws_pic = controller.inbox.hold(" " * 600 + "After spaces with image",
                                           [{"name": "plan.png", "mime": "image/png", "bytes": 100}], steerable=False)
            controller.inbox.hold("Newest visible bubble", steerable=False)
            frame()
            self._open_plus(view, state, controller, area)
            self.assertIsNotNone(state.get("popover"), "empty bounded preview must not raise and close the menu")
            entries = state["popover"]["entries"]
            names = state["popover"]["names"]
            by_remove = {entry["value"][1]: entry for entry in entries
                         if entry["action"] == "popup_add_composer" and isinstance(entry["value"], tuple)
                         and entry["value"][0] == "pending_remove"}
            # SHOULD 3: >= 512 leading whitespace chars fall back cleanly to #N (+ attachment names).
            self.assertEqual(by_remove[ws_only.id]["subtitle"], "#6")
            self.assertIn("#7", by_remove[ws_pic.id]["subtitle"])
            self.assertIn("plan.png", by_remove[ws_pic.id]["subtitle"])
            # Distinct queue positions and filenames for picture-only messages (both subtitle and tooltip/name):
            sub_a, sub_b = by_remove[pic_a.id]["subtitle"], by_remove[pic_b.id]["subtitle"]
            self.assertIn("#1", sub_a)
            self.assertIn("front.png", sub_a)
            self.assertIn("#2", sub_b)
            self.assertIn("side.png", sub_b)
            self.assertNotEqual(sub_a, sub_b)
            tip_a = names[("popup_add_composer", ("pending_remove", pic_a.id))]
            tip_b = names[("popup_add_composer", ("pending_remove", pic_b.id))]
            self.assertIn("front.png", tip_a)
            self.assertIn("side.png", tip_b)
            self.assertNotEqual(tip_a, tip_b)
            # Distinct queue positions and second-line context for messages sharing the same first line:
            lsub_a, lsub_b = by_remove[line_a.id]["subtitle"], by_remove[line_b.id]["subtitle"]
            self.assertIn("#3", lsub_a)
            self.assertIn("use slate tiles", lsub_a)
            self.assertIn("#4", lsub_b)
            self.assertIn("use copper sheets", lsub_b)
            self.assertNotEqual(lsub_a, lsub_b)
            # Clicking #2's Remove removes ONLY side.png, leaving front.png intact:
            self._click_plus_row(view, state, controller, area, ("popup_add_composer", ("pending_remove", pic_b.id)))
            remaining = [item.id for item in controller.inbox.items()]
            self.assertIn(pic_a.id, remaining)
            self.assertNotIn(pic_b.id, remaining)
            # SHOULD 7: resizing + with a 32,000-char hidden prompt never calls view.wrap on the full prompt, and
            # chat_pending._rows streams at most MAX_ROWS + 1 rows via iter_wrap.
            with mock.patch.object(view, "wrap", side_effect=AssertionError("overflow preview must not call wrap")):
                for resize_w in (260, 280, 300):
                    rows_out = chat_band_overflow.rows(view, state, controller, resize_w)
                    self.assertTrue(any(r["value"] == ("pending_remove", long_msg.id) for r in rows_out))
            consumed = []
            def counting_stream(text, room, size, font, ordered=True, *, scale=1.0):
                for idx in range(50):
                    consumed.append(idx)
                    yield f"line-{idx}", idx * 10
            bounded_view = NS(_font=0, _scale=1.0, iter_wrap=counting_stream, elide=lambda t, w, s: t,
                              wrap=lambda *a: self.fail("_rows must stream when iter_wrap is available"))
            rows_built = chat_pending._rows(bounded_view, long_msg, 220, 14)
            self.assertEqual(len(rows_built), chat_pending.MAX_ROWS)
            self.assertEqual(len(consumed), chat_pending.MAX_ROWS + 1)

        self.draw(width=300, height=320, row_count=2, exercise=check)

    def test_clipped_pending_remove_and_send_stay_inert_and_reveal_on_return(self):
        """MUST 2: Remove and Send rows in + > This chat keep their queue position visible in compact rows and
        stay inert to clicks and Return while their identifying text is clipped; Return reveals them first."""
        def check(state, frame, view, controller, area):
            pic_a = controller.inbox.hold("", [{"name": "front.png", "mime": "image/png", "bytes": 100}],
                                          steerable=False)
            paused = controller.inbox.hold("Paused render prompt", steerable=False)
            paused.phase = PAUSED
            controller.inbox.hold("Third queued prompt", steerable=False)
            controller.inbox.hold("Fourth queued prompt", steerable=False)
            controller.inbox.hold("Newest visible bubble", steerable=False)
            frame()
            self._open_plus(view, state, controller, area)
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            for target, item, expected_tag in (
                    (("popup_add_composer", ("pending_remove", pic_a.id)), pic_a, "#1"),
                    (("popup_add_composer", ("pending_send", paused.id)), paused, "#1")):
                with self.subTest(target=target):
                    self._open_plus(view, state, controller, area)
                    self._focus_plus_row(view, state, controller, area, target)
                    popup = state["popover"]
                    layout = popup["layout"]
                    cell = next(c for c in layout["cells"] if (c["action"], c["value"]) == target)
                    self.assertIn(expected_tag, cell.get("choice", ""), "queue position stays visible on the row")
                    self.assertIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                    # Trackpad-scroll until ONLY the row's bottom 4 px padded edge remains inside list_rect
                    # (its identifying title + #N preview are clipped above the top of list_rect).
                    ly, lh = layout["list_rect"][1], layout["list_rect"][3]
                    cy, ch = cell["rect"][1], cell["rect"][3]
                    need_shift = (ly + lh - 4) - cy
                    self.assertGreater(need_shift, 0)
                    chat_cover_input.popover_event(
                        view.popover_event, ctx, controller, state,
                        NS(type="TRACKPADPAN", value="NOTHING", mouse_y=100 + need_shift, mouse_prev_y=100), 20, 20)
                    frame()
                    popup = state["popover"]
                    clipped_cell = next(c for c in popup["layout"]["cells"] if (c["action"], c["value"]) == target)
                    # Only a thin sliver of cell["rect"] intersects list_rect; identifying text is off-screen.
                    sliver = clip_rect(clipped_cell["rect"], popup["layout"]["list_rect"])
                    self.assertIsNotNone(sliver)
                    self.assertLess(sliver[3], 12)
                    self.assertNotIn(target, [(a, v) for _, a, v in state["popup_hits"]],
                                     "clipped identifying text must never register a hit")
                    self.assertEqual(chat_covers.shown_focus(state), ("", None))
                    # Clicking the visible padded edge does nothing:
                    sx, sy = sliver[0] + sliver[2] / 2, sliver[1] + sliver[3] / 2
                    for val in ("PRESS", "RELEASE"):
                        chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                       NS(type="LEFTMOUSE", value=val), sx, sy)
                    self.assertIn(item.id, [it.id for it in controller.inbox.items()])
                    self.assertEqual(item.phase, PAUSED if item is paused else WAITING)
                    # Return on the clipped focused row reveals it instead of removing/sending (and swallows repeats):
                    scroll_before = popup["scroll"]
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                   key_event("RET", repeat=True), 0, 0)
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                   key_event("RET", "RELEASE"), 0, 0)
                    self.assertIn(item.id, [it.id for it in controller.inbox.items()])
                    self.assertEqual(item.phase, PAUSED if item is paused else WAITING)
                    self.assertNotEqual(popup["scroll"], scroll_before, "Return scrolled to reveal the clipped row")
                    # After redraw, the row and its identifying text are whole on screen and a fresh Return acts:
                    frame()
                    self.assertIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                    self.assertEqual(chat_covers.shown_focus(state), target)
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                    if item is pic_a:
                        self.assertNotIn(pic_a.id, [it.id for it in controller.inbox.items()])
                    else:
                        self.assertEqual(paused.phase, WAITING)

        self.draw(width=220, height=210, row_count=2, exercise=check)

        # MUST 1: In a short 84x117 chat (both top-level grid when the tallest tile exceeds the viewport,
        # and search results where a full wrapped preview would exceed the 53-unit viewport), folded Remove
        # and Send rows keep a compact action label + complete queue identifier visible, publish hits after
        # reveal, and activate on a fresh Return.
        def check_compact(state, frame, view, controller, area):
            controller.state["provider"] = "claude_api"
            controller.turn_running = lambda: True
            first = controller.inbox.hold("First very long narrow queued task prompt here", steerable=True)
            second = controller.inbox.hold("Second paused narrow queued task prompt here", steerable=False)
            second.phase = PAUSED
            frame()
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            # (a) Top-level grid at 84x117: tallest tile ("After this turn") exceeds 53-unit viewport,
            # yet Remove (#1) and Send (#2) keep compact label + queue id and activate on fresh Return after reveal.
            for target, item, tag in (
                    (("popup_add_composer", ("pending_remove", first.id)), first, "#1"),
                    (("popup_add_composer", ("pending_send", second.id)), second, "#1")):
                with self.subTest(mode="top_84x117", target=target):
                    self._open_plus(view, state, controller, area)
                    self._focus_plus_row(view, state, controller, area, target)
                    popup = state["popover"]
                    cell = next(c for c in popup["layout"]["cells"] if (c["action"], c["value"]) == target)
                    self.assertTrue(cell["lines"], "compact action label must stay drawn")
                    self.assertIn(tag, cell.get("choice", "") or " ".join(cell["lines"]))
                    self.assertIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                    self.assertEqual(chat_covers.shown_focus(state), target)
                    # Scroll away so target is off-screen, first Return reveals it without acting, fresh Return acts:
                    popup["scroll"] = 0 if popup["scroll"] > 0 else popup["layout"]["max_scroll"]
                    frame()
                    if target not in [(a, v) for _, a, v in state["popup_hits"]]:
                        chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                        self.assertIn(item.id, [it.id for it in controller.inbox.items()])
                        self.assertEqual(item.phase, PAUSED if item is second else WAITING)
                        frame()
                    self.assertIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                    self.assertEqual(chat_covers.shown_focus(state), target)
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                    if item is first:
                        self.assertNotIn(first.id, [it.id for it in controller.inbox.items()])
                    else:
                        self.assertEqual(second.phase, WAITING)
            # (b) Search results at 84x117: typing "rem" matches a pending Remove row whose full preview wraps
            # past the 53-unit viewport; compact layout fits label + #1 together so reveal + fresh Return removes it.
            third = controller.inbox.hold("Third lengthy search preview message wrapping over many lines",
                                          steerable=False)
            frame()
            target_search = ("popup_add_composer", ("pending_remove", third.id))
            self._open_plus(view, state, controller, area)
            for ch in "rem":
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               key_event("A", unicode=ch), 0, 0)
                frame()
            self._focus_plus_row(view, state, controller, area, target_search)
            popup = state["popover"]
            row = next(r for r in popup["rows"] if (r.get("action"), r.get("value")) == target_search)
            self.assertTrue(row.get("title_lines"), "search row keeps compact action label")
            drawn_text = " ".join([*(row.get("title_lines") or ()), *(row.get("subtitle_lines") or ())])
            self.assertIn("#2", drawn_text)
            self.assertIn(target_search, [(a, v) for _, a, v in state["popup_hits"]])
            self.assertEqual(chat_covers.shown_focus(state), target_search)
            # Scroll past it, first Return reveals without removing, fresh Return removes only third:
            popup["scroll"] = popup["layout"]["max_scroll"]
            frame()
            if target_search not in [(a, v) for _, a, v in state["popup_hits"]]:
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                self.assertIn(third.id, [it.id for it in controller.inbox.items()])
                frame()
            self.assertIn(target_search, [(a, v) for _, a, v in state["popup_hits"]])
            chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
            self.assertNotIn(third.id, [it.id for it in controller.inbox.items()])
            self.assertIn(second.id, [it.id for it in controller.inbox.items()])

        self.draw(width=84, height=117, row_count=2, exercise=check_compact)

        # Ultra-short 240x82 (list_rect height 18 < two stacked lines): inline compact label + #N still fits
        # and activates on fresh Return in both top-level grid and search results.
        def check_inline_short(state, frame, view, controller, area):
            item_a = controller.inbox.hold("Ultra short top task", steerable=False)
            item_b = controller.inbox.hold("Ultra short search task", steerable=False)
            frame()
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            target_a = ("popup_add_composer", ("pending_remove", item_a.id))
            self._open_plus(view, state, controller, area)
            self._focus_plus_row(view, state, controller, area, target_a)
            self.assertIn(target_a, [(a, v) for _, a, v in state["popup_hits"]])
            chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
            self.assertNotIn(item_a.id, [it.id for it in controller.inbox.items()])
            target_b = ("popup_add_composer", ("pending_remove", item_b.id))
            self._open_plus(view, state, controller, area)
            for ch in "rem":
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               key_event("A", unicode=ch), 0, 0)
                frame()
            self._focus_plus_row(view, state, controller, area, target_b)
            self.assertIn(target_b, [(a, v) for _, a, v in state["popup_hits"]])
            chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
            self.assertNotIn(item_b.id, [it.id for it in controller.inbox.items()])

        self.draw(width=240, height=82, row_count=2, exercise=check_inline_short)

    def test_arabic_pending_overflow_preserves_queue_identifiers_for_pointer_and_return(self):
        """MUST 2: Arabic picture-only messages with similarly named attachments keep distinct #N identifiers
        when narrowed (never replacing the preview with a shared filename word from visual-order text),
        publish hits only when the complete identifier is drawn, and work via both pointer and Return."""
        def check_arabic(state, frame, view, controller, area):
            from angelo_agent import rtl_text, ui_text
            ar_picture = rtl_text.to_visual("صورة")
            ar_remove = rtl_text.to_visual("إزالة")
            ar_edit = rtl_text.to_visual("تعديل")
            ar_send = rtl_text.to_visual("إرسال")
            table = {chat_pending.PICTURE: ar_picture, chat_pending.REMOVE: ar_remove,
                     chat_pending.EDIT: ar_edit, chat_pending.SEND: ar_send}

            def ar_iface(message, msgctxt=None, /, **fields):
                out = table.get(message, message)
                return out.format(**fields) if fields and "{" in out else out

            pic_a = controller.inbox.hold("", [{"name": "studio render front.png", "mime": "image/png", "bytes": 10}],
                                          steerable=False)
            pic_b = controller.inbox.hold("", [{"name": "studio render back.png", "mime": "image/png", "bytes": 10}],
                                          steerable=False)
            pic_c = controller.inbox.hold("", [{"name": "studio render top.png", "mime": "image/png", "bytes": 10}],
                                          steerable=False)
            pic_d = controller.inbox.hold("Newest visible bubble", steerable=False)
            with mock.patch.object(chat_band_overflow, "iface_", side_effect=ar_iface), \
                    mock.patch.object(chat_pending, "iface_", side_effect=ar_iface), \
                    mock.patch.object(ui_text, "language", return_value="ar"):
                frame()
                self._open_plus(view, state, controller, area)
                cells = {(c["action"], c["value"]): c for c in state["popover"]["layout"]["cells"]}
                target_a = ("popup_add_composer", ("pending_remove", pic_a.id))
                target_b = ("popup_add_composer", ("pending_remove", pic_b.id))
                target_c = ("popup_add_composer", ("pending_remove", pic_c.id))
                choice_a = cells[target_a].get("choice", "")
                choice_b = cells[target_b].get("choice", "")
                log_a = rtl_text.strip_isolates(rtl_text.to_logical(choice_a))
                log_b = rtl_text.strip_isolates(rtl_text.to_logical(choice_b))
                self.assertIn("#1", log_a, f"Arabic preview lost #1: choice={choice_a!r} logical={log_a!r}")
                self.assertIn("#2", log_b, f"Arabic preview lost #2: choice={choice_b!r} logical={log_b!r}")
                self.assertNotEqual(choice_a, choice_b, "Arabic Remove rows must never collapse to the same word")
                self.assertNotEqual(choice_a.strip(), "studio")
                # Pointer click on #2 removes ONLY pic_b (leaving pic_a, pic_c, pic_d):
                self._click_plus_row(view, state, controller, area, target_b)
                remaining = [it.id for it in controller.inbox.items()]
                self.assertIn(pic_a.id, remaining)
                self.assertNotIn(pic_b.id, remaining)
                self.assertIn(pic_c.id, remaining)
                # Keyboard Return on #2 (now pic_c) removes ONLY pic_c (leaving pic_a, pic_d):
                ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                         space_data=area.spaces.active)
                self._open_plus(view, state, controller, area)
                self._focus_plus_row(view, state, controller, area, target_c)
                self.assertIn(target_c, [(a, v) for _, a, v in state["popup_hits"]])
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                self.assertEqual([it.id for it in controller.inbox.items()], [pic_a.id, pic_d.id])

        self.draw(width=110, height=200, row_count=2, exercise=check_arabic)

        # When the row is too narrow even for the complete #N identifier (e.g. #12 truncated to #1… or #…),
        # no hit is published so ambiguous Remove/Send controls stay inert.
        def check_truncated_id_inert(state, frame, view, controller, area):
            for idx in range(12):
                controller.inbox.hold("", [{"name": f"studio render {idx}.png", "mime": "image/png", "bytes": 10}],
                                      steerable=False)
            twelfth = controller.inbox.items()[-1]
            frame()
            self._open_plus(view, state, controller, area)
            target_12 = ("popup_add_composer", ("pending_remove", twelfth.id))
            self.assertNotIn(target_12, [(a, v) for _, a, v in state["popup_hits"]],
                             "truncated queue identifier must not publish a clickable hit")

        self.draw(width=36, height=200, row_count=2, exercise=check_truncated_id_inert)

    def test_withheld_control_on_painted_block_consumes_first_return_and_retires_focus(self):
        """SHOULD 2: when a painted transcript block withholds an action (e.g. Approve while disclosure clips),
        the draw does not synthesize an invisible hit; the first Return consumes the gesture and retires focus."""
        withhold = [False]

        def with_approval(built, _expanded, _state):
            built.append(("approval_gate", {"text": "Approval card"}, [("Approval card", 0)], 140, "call-app", 200))
            return built

        def check(state, frame, view, controller, area):
            def draw_gate(role, msg, rows, bh, key, top, bottom, w, s, lh, st):
                if not withhold[0]:
                    st["hits"].append(((32, bottom + 12, 90, 28), "approve", key))

            view.chat_rows = NS(ROLES={"approval_gate"}, draw=draw_gate)
            frame()
            self.assertIn(("approve", "call-app"), [(a, v) for _, a, v in state["hits"]])
            state["focus"] = ("approve", "call-app")
            frame()
            # Same block remains painted on screen, but approval disclosure clipped so Approve is withheld:
            withhold[0] = True
            frame()
            self.assertNotIn(("approve", "call-app"), [(a, v) for _, a, v in state["hits"]])
            self.assertNotIn(("approve", "call-app"), [(a, v) for _, a, v in state["transcript_reach"]],
                             "painted block that withheld its action must not synthesize an invisible reveal target")
            # First Return press consumes the gesture (never returns None to console.execute) and retires focus:
            result = canvas_controls.key(key_event("RET", "PRESS"), state, area.tag_redraw)
            self.assertIs(result, False, "first Return on withheld control must not submit the composer draft")
            self.assertIsNone(state.get("focus"), "focus retires instead of sticking on an invisible control")
            self.assertIs(canvas_controls.key(key_event("RET", "PRESS", repeat=True), state, area.tag_redraw), False)
            self.assertIs(canvas_controls.key(key_event("RET", "RELEASE"), state, area.tag_redraw), False)
            # Subsequent fresh Return returns cleanly to the composer field:
            self.assertIsNone(canvas_controls.key(key_event("RET", "PRESS"), state, area.tag_redraw))

        self.draw(width=360, height=400, row_count=1, draft="Keep unsent", extra_blocks=with_approval, exercise=check)

    def card_fixture(self):
        """A waiting approval card (140 tall) under five newer rows (100 each), the real approval_wait placing it,
        and a region search for a painted transcript of a given height. Reviews of 69b27d9a1cc and 1848bf65da7."""
        from angelo_agent import approval_wait
        call = types.SimpleNamespace(id="call-app", approval=True, name="angelo_set_transform", needs_person=True,
                                     arguments={"object": "Cube", "location": [0, 0, 0]})
        fixture = types.SimpleNamespace(call=call, painted={}, shown=[False], wait=approval_wait)

        def with_card(built, _expanded, _state):   # From the exercise on, once its row has a stand-in drawer.
            if fixture.shown[0]:
                built.insert(1, ("approval", {"text": "Approval card"}, [("Approval card", 0)], 140, "call-app", 200))
            return built

        def draw_card(role, msg, rows, bh, key, top, bottom, w, s, lh, st):
            fixture.painted[key] = (bottom, top)

        def begin(state, frame, view, controller, waiting=True):
            view.approval_wait = approval_wait
            view.chat_rows = NS(ROLES={"approval"}, draw=draw_card)
            controller.pending = {"call-app": call} if waiting else {}
            fixture.shown[0] = True
            self.addCleanup(approval_wait._reveal.pop, "chat-a", None)
            self.addCleanup(approval_wait._reveal_start.discard, "chat-a")

        def size(state, frame, view, target):
            for height in (h / 2 for h in range(120, 1400)):   # The region whose transcript paints ``target``.
                view.bpy.context.region = region_box(360, height)
                view._scroll[state["scroll_key"]] = 0   # At the newest rows.
                fixture.painted.clear()
                frame()
                if abs(state["message_viewport"][3] - target) < 0.5:
                    return state["message_viewport"][1], state["message_viewport"][3]
            self.fail("no region height paints a %d-point transcript" % target)

        def pill(state, clip):   # The pill as draw_pointer paints it: only where it fits.
            return approval_wait.POINTER_TOP if state.get("approval_pointer") and clip >= approval_wait.POINTER_TOP \
                else 0

        fixture.with_card, fixture.begin, fixture.size, fixture.pill = with_card, begin, size, pill
        return fixture

    def test_opening_a_chat_at_its_waiting_card_brings_it_into_view(self):
        """A Sessions-rail click opens the chat at its waiting card (``request_reveal(start=True)``), the card wholly
        out of view first. A card that fits with 20 points to spare shows whole, its action row unclipped and no pill
        (1848bf65da7 MUST 1 clipped it). In 40- and 45-point transcripts (69b27d9a1cc MUST: the pill's room put the
        card below the view) its content shows, or the pill to it does; the pill's click then shows its action row
        whole."""
        fixture = self.card_fixture()
        wait = fixture.wait

        def check_at(target):
            def check(state, frame, view, controller, area):
                fixture.begin(state, frame, view, controller)
                floor, clip = fixture.size(state, frame, view, target)
                self.assertNotIn("call-app", fixture.painted, "the card starts out of view")
                wait.request_reveal("chat-a", fixture.call, controller=controller, start=True)
                frame()
                self.assertNotIn("chat-a", wait._reveal, "the reveal was taken")
                self.assertIn("call-app", fixture.painted, "the card is in the transcript")
                bottom, top = fixture.painted["call-app"]
                seen = min(top, floor + clip - fixture.pill(state, clip)) - max(bottom, floor)
                row = (bottom + wait.UNDER, bottom + wait.UNDER + wait.ROW_H)
                if top - bottom + 20 <= clip:
                    self.assertTrue(floor <= bottom and top <= floor + clip, "a card that fits shows whole")
                    self.assertIsNone(state.get("approval_pointer"), "its buttons in view: no pill")
                    return
                self.assertTrue(seen >= wait.ROW_H or fixture.pill(state, clip),
                                "a row's height of the card shows, or the pill to its buttons (%r)" % seen)
                wait.request_reveal("chat-a", fixture.call, controller=controller)   # The pill's click.
                frame()
                bottom, top = fixture.painted["call-app"]
                row = (bottom + wait.UNDER, bottom + wait.UNDER + wait.ROW_H)
                self.assertTrue(floor <= row[0] and row[1] <= floor + clip, "its action row whole (%r in %r)"
                                % (row, (floor, clip)))
                self.assertIsNone(state.get("approval_pointer"), "nothing covers it")
            return check

        for target in (40, 45, 160):
            with self.subTest(transcript=target):
                fixture.shown[0] = False
                self.draw(width=360, height=400, row_count=6, extra_blocks=fixture.with_card, exercise=check_at(target))

    def test_another_chats_pill_keeps_room_after_the_view_grows(self):
        """Review of 1848bf65da7 MUST 2: another chat's card waits (its pill shows here); drawn at 45 points (no room
        for the pill) and then grown, the oldest row at the scroll's end lies clear of the pill: the room is read
        from this draw's clip, never kept from a short one."""
        fixture = self.card_fixture()
        wait = fixture.wait

        def check(state, frame, view, controller, area):
            from angelo_agent import launcher_waiting
            fixture.begin(state, frame, view, controller)   # This editor drew a waiting card at 45 points first.
            fixture.size(state, frame, view, 45)
            controller.pending = {}   # Then the view shows a chat with none, while another chat's card waits.
            other = ("chat-b", None, "Waiting for your approval: Move Cube")
            # approval_wait reads it as ``from .launcher_waiting import first`` inside the draw, whose sys.modules
            # patch puts back whatever the frame imported: this module, patched, is the one it finds (restored after).
            sys.modules["angelo_agent.launcher_waiting"] = launcher_waiting
            self.enterContext(mock.patch.object(launcher_waiting, "first", return_value=other))
            frame()
            self.assertEqual(state["approval_pointer"][0], "chat-b")
            floor, clip = fixture.size(state, frame, view, 200)
            view._scroll[state["scroll_key"]] = 10 ** 6   # To the oldest row.
            frame()
            total, scroll = state["content_height"], state["history_scroll"]
            self.assertGreaterEqual(clip - (total - scroll), wait.POINTER_ROOM,
                                    "the oldest row starts below the pill's room")

        self.draw(width=360, height=400, row_count=6, extra_blocks=fixture.with_card, exercise=check)

    def test_another_chats_pill_never_covers_a_history_that_fits(self):
        """Review of 88fd0b3ec49 MUST: another chat's card waits (its pill shows here) over a chat whose history fits
        (one 100-point row); grown from 45 to 200 points, nothing scrolls, so the layout itself keeps the pill's room:
        the oldest row, as painted, lies whole below the pill's room with no scroll at all."""
        fixture = self.card_fixture()
        wait = fixture.wait
        bounds = {}

        def check(state, frame, view, controller, area):
            from angelo_agent import launcher_waiting
            fixture.begin(state, frame, view, controller, waiting=False)
            fixture.shown[0] = False   # This chat has no card: its one row of history.
            real = view.chat_focus_reach   # Where each row was laid out, as the draw reports it.
            spy = types.SimpleNamespace(**{name: getattr(real, name) for name in dir(real) if not name.startswith("__")})
            spy.note = lambda st, transcript, count, **kwargs: (bounds.update(kwargs["block_bounds"]),
                                                               real.note(st, transcript, count, **kwargs))[1]
            view.chat_focus_reach = spy
            other = ("chat-b", None, "Waiting for your approval: Move Cube")
            # approval_wait reads it as ``from .launcher_waiting import first`` inside the draw, whose sys.modules
            # patch puts back whatever the frame imported: this module, patched, is the one it finds (restored after).
            sys.modules["angelo_agent.launcher_waiting"] = launcher_waiting
            self.enterContext(mock.patch.object(launcher_waiting, "first", return_value=other))
            fixture.size(state, frame, view, 45)
            floor, clip = fixture.size(state, frame, view, 200)
            self.assertEqual(state["approval_pointer"][0], "chat-b", "the pill shows")
            self.assertEqual(state["history_scroll"], 0)
            (bottom, height), = bounds.values()
            self.assertGreaterEqual(bottom, floor, "the oldest row whole above the floor")
            self.assertLessEqual(bottom + height, floor + clip - wait.POINTER_ROOM, "and below the pill's room")

        self.draw(width=360, height=400, row_count=1, extra_blocks=fixture.with_card, exercise=check)

    def test_pending_tray_wrap_prefix_is_cached_across_steady_redraws(self):
        """SHOULD 5: steady streaming redraws reuse the cached bounded tray wrap across tray_height, draw_tray,
        and subsequent frames, stopping after MAX_ROWS + 1 rows and invalidating on chat_view.wrap.cache_clear()."""
        with mock.patch.dict(sys.modules, welcome_fixture.fake_modules()):
            from angelo_agent import canvas_wrap
        # Bind chat_view.py's production wrap / wrap.cache_clear definition directly (works at 7595aef9d60 and HEAD).
        tree = ast.parse((ADDON / "chat_view.py").read_text())
        wrap_ns = {"canvas_wrap": canvas_wrap, "_scale": 1.0}
        wrap_nodes = [
            node for node in tree.body
            if (isinstance(node, ast.FunctionDef) and node.name in {"wrap", "_clear_wrap"})
            or (isinstance(node, ast.Assign) and (
                "_wrap" in _assigned(node)
                or any(isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
                       and t.value.id == "wrap" and t.attr == "cache_clear" for t in node.targets)))]
        exec(compile(ast.Module(body=wrap_nodes, type_ignores=[]), str(ADDON / "chat_view.py"), "exec"), wrap_ns)
        clear_wrap = wrap_ns["wrap"].cache_clear
        clear_wrap()
        long_prompt = ("Streaming steady pending prompt text " * 250).strip()
        starts, yielded = [], []
        orig_iter = canvas_wrap.iter_wrap

        def spy_iter(value, width, size, font, ordered=True, scale=1.0):
            if value == long_prompt:
                starts.append((width, size, font, scale))
                yielded.append(0)
                for row in orig_iter(value, width, size, font, ordered, scale):
                    yielded[-1] += 1
                    yield row
            else:
                yield from orig_iter(value, width, size, font, ordered, scale)

        def check(state, frame, view, controller, area):
            controller.inbox.hold(long_prompt, steerable=False)
            with mock.patch.object(canvas_wrap, "iter_wrap", side_effect=spy_iter):
                frame()
                frame()
                frame()
                self.assertEqual(len(starts), 1, "steady redraws must hit the bounded wrap cache")
                self.assertEqual(yielded, [chat_pending.MAX_ROWS + 1],
                                 "bounded tray wrap must stop after MAX_ROWS + 1 rows")
                clear_wrap()
                frame()
                self.assertEqual(len(starts), 2, "chat_view.wrap.cache_clear() invalidates bounded tray wrap")
                self.assertEqual(yielded, [chat_pending.MAX_ROWS + 1, chat_pending.MAX_ROWS + 1])

        self.draw(width=360, height=400, row_count=1, draft="", exercise=check)

    def test_retained_controls_stay_reachable_at_84x117_with_goal_or_plan_status_chip(self):
        goal = goal_state.new("Finish courtyard", goal_state.CHAT_BAR)
        goal["status"] = goal_state.PAUSED

        def check_goal(state, frame, view, controller, area):
            dispatched = []
            with mock.patch.object(chat_goal, "_goal_and_pending", return_value=(goal, None)):
                frame()
                _, _, _, room = state["message_viewport"]
                self.assertGreaterEqual(room, 20, "keeps the 20-unit transcript line")
                band = state["chip_tray"]["rect"]
                self.assertEqual(band[3], 16)
                all_stops = [hit[1:] for hit in state["hits"] + state["focus_only"]]
                self.assertIn(("remove_reference", 0), all_stops)
                self.assertIn(("goal", None), all_stops)
                self.assertIn(("goal_action", "stop"), all_stops)
                # Tab reaches remove_reference and reveals it wholly into the 16-unit tray, then Return dispatches it.
                for _ in range(12):
                    canvas_controls.key(key_event("TAB"), state, area.tag_redraw)
                    frame()
                    if state.get("focus") == ("remove_reference", 0):
                        break
                self.assertEqual(state.get("focus"), ("remove_reference", 0))
                hit, = [rect for rect, act, val in state["hits"] if (act, val) == ("remove_reference", 0)]
                self.assertEqual(clip_rect(hit, band), hit)
                for value in ("PRESS", "RELEASE"):
                    chat_key_arming.key(key_event("RET", value), state, area.tag_redraw, controller,
                                        lambda act, val: dispatched.append((act, val)), hits_for=view.bpy.context.region)
                self.assertEqual(dispatched, [("remove_reference", 0)])
                # Horizontally omitted Resume pill scrolls into painted + > This chat hits and dispatches via real click.
                self._open_plus(view, state, controller, area)
                with mock.patch.object(goal_controls, "resume") as resume_goal:
                    self._click_plus_row(view, state, controller, area, ("popup_add_composer", ("goal_action", "resume")))
                resume_goal.assert_called_once_with(controller)

        self.draw(width=84, height=117, count=1, font_size=16, draft="Wax", exercise=check_goal)

        def check_plan(state, frame, view, controller, area):
            controller.state["options"] = {"approval": "READ_ONLY", "planning": True}
            frame()
            band = state["chip_tray"]["rect"]
            self.assertEqual(band[3], 16)
            all_stops = [hit[1:] for hit in state["hits"] + state["focus_only"]]
            self.assertIn(("remove_reference", 0), all_stops)
            self.assertIn(("plan_chip_stop", ("planning", "chat-a")), all_stops)
            self.assertTrue(composer_chips.wheel(NS(type="WHEELDOWNMOUSE"), state, area, band[0] + 1, band[1] + 1, 1.0))
            frame()
            self.assertIn(("remove_reference", 0), [hit[1:] for hit in state["hits"]])

        self.draw(width=84, height=117, count=1, font_size=16, draft="Wax", exercise=check_plan)

    def test_omitted_usage_meter_remains_reachable_in_add_menu(self):
        from angelo_agent import chat_add_draw, chat_add_nav, chat_usage

        def check_usage(state, frame, view, controller, area):
            usage_stub = sys.modules["angelo_agent.chat_usage"]
            with mock.patch.object(usage_stub, "bar_height", return_value=chat_usage.BAR_HEIGHT):
                frame()
                self.assertEqual(state["usage_bar_height"], 0, "short chat omits the permanent usage meter")
                self.assertNotIn(("usage", None), {(a, v) for _, a, v in state["hits"]})
                rows = chat_band_overflow.rows(view, state, controller, 84)
                usage_rows = [row for row in rows if row["value"] == ("usage", None)]
                self.assertEqual(len(usage_rows), 1, "omitted usage meter exposes its action in + > This chat")
                self.assertEqual(usage_rows[0]["label"], "Usage")
                state["popover"] = {"kind": "add"}
                state["popup_hits"] = []
                chat_add_draw.draw(view, state, controller, 84, 117, "")
                stops = {stop[1] for stop in state["popover"]["stops"] if stop[0] == "popup_add_composer"}
                self.assertIn(("usage", None), stops)
                with mock.patch.object(view, "show_popover", create=True) as show_popover:
                    chat_add_nav.dispatch(NS(area=area, space_data=area.spaces.active), controller, state,
                                          "popup_add_composer", ("usage", None))
                show_popover.assert_called_once()
                self.assertEqual(show_popover.call_args.args[1], "usage")

        self.draw(width=84, height=117, paged=True, connected=True, count=1, font_size=20, draft="Wax",
                  exercise=check_usage)

    def test_plan_overflow_actions_preserve_native_consent_shield_and_cover_handling(self):
        """MUST 1 + SHOULD 1 + SHOULD 6: Revise plan and Stop planning folded into + > This chat keep their shielded
        action names, native C consent regions (shield=True), full-redraw stationary-pointer cover/exit handling, and
        refuse unarmed clicks/keys before the shield while succeeding through real planning_card/planning_controls
        once ticketed. Coverage boundary: host tests use angelo_guard_twin to verify Python registration, cover
        suppression, unarmed refusal and post-ticket dispatch; native C++ GTest
        KeyTest.ArrowKeyOnNewlyShownShieldedRowWaitsTheShield verifies native C ticket minting and shield timing."""
        angelo_guard_twin.strict_for(self)

        # (a) Narrow chat folds Revise plan into + > This chat while a goal is held:
        def check_revise(state, frame, view, controller, area):
            angelo_guard_twin.reset()
            held_goal = goal_state.new("Keep sculpture goal", goal_state.CHAT_BAR)
            stopped = []
            controller.state["options"] = {"approval": "ASK", "planning": False}
            with mock.patch.object(planning_card, "_chosen", return_value=("call-plan", "Bridge layout")), \
                    mock.patch.object(goal_loop, "goal_of", return_value=held_goal), \
                    mock.patch.object(goal_loop, "pending_goal", return_value=None), \
                    mock.patch.object(goal_controls, "discard_pending"), \
                    mock.patch.object(goal_controls, "stop", side_effect=lambda c: stopped.append(c)), \
                    mock.patch.object(grant_hints, "refused", wraps=grant_hints.refused) as hint_refused:
                frame()
                self._open_plus(view, state, controller, area)
                target = ("plan_chip_revise", "call-plan")
                rect = self._scroll_plus_to_hit(view, state, controller, area, target)
                # C consent regions receive shield=True under canvas.plan_chip_revise (not popup_add_composer!).
                regions = angelo_guard_twin._regions[(700, "chat:71")]
                matching = [r for r in regions if r[4] == "canvas.plan_chip_revise"
                            and r[5] == grant_guard.value_digest("call-plan")]
                self.assertEqual(len(matching), 1)
                self.assertIs(matching[0][6], True, "Revise plan in + keeps shield=True in C consent regions")
                # Unarmed pointer click (no C ticket) MUST NOT revise or end the held goal, and keeps + open for hint:
                self._click_plus_row(view, state, controller, area, target, mint_ticket=False)
                self.assertFalse(planning_controls.is_planning(controller))
                self.assertEqual(stopped, [], "unarmed click must not end held goal")
                self.assertIsNotNone(state.get("popover"), "unarmed click keeps menu open for hint")
                self.assertTrue(hint_refused.called)
                # Unarmed Return key (no C ticket) is also refused:
                self._focus_plus_row(view, state, controller, area, target)
                ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                         space_data=area.spaces.active)
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
                self.assertFalse(planning_controls.is_planning(controller))
                self.assertEqual(stopped, [])
                # SHOULD 1: hold pointer stationary over published Revise plan across FULL canvas+popover redraws:
                # frame 1 publishes under pointer; frame 2 paints a tooltip cover over it (after_canvas must NOT
                # wipe popup_under_pointer!); frame 3 clears tooltip with pointer STILL stationary -> row stays
                # suppressed until pointer moves outside rect!
                cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               NS(type="MOUSEMOVE", value="NOTHING"), cx, cy)
                frame()
                self.assertIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                orig_add_draw = chat_add_draw.draw
                tip_rect = (rect[0], rect[1] + rect[3] - 4, rect[2], 12)

                def draw_with_tip(v, st, ctrl, w, h, fit):
                    orig_add_draw(v, st, ctrl, w, h, fit)
                    chat_cover_input.popover_tip(st, tip_rect)

                with mock.patch.object(chat_add_draw, "draw", side_effect=draw_with_tip):
                    frame()
                self.assertNotIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                self.assertNotIn(target, [(a, v) for _, a, v in chat_cover_input.for_c(state)])
                self.assertEqual(chat_covers.shown_focus(state), ("", None))
                # Full redraw with tooltip GONE and pointer STILL stationary on the row: MUST stay suppressed!
                frame()
                self.assertNotIn(target, [(a, v) for _, a, v in state["popup_hits"]],
                                 "stationary pointer over previously covered Plan row must not republish without exit")
                self.assertNotIn(target, [(a, v) for _, a, v in chat_cover_input.for_c(state)])
                # Moving pointer outside the row releases needs_exit so next full redraw restores it; armed click acts:
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               NS(type="MOUSEMOVE", value="NOTHING"), 0, 0)
                frame()
                self.assertIn(target, [(a, v) for _, a, v in state["popup_hits"]])
                self._click_plus_row(view, state, controller, area, target, mint_ticket=True)
                self.assertTrue(planning_controls.is_planning(controller))
                self.assertEqual(controller.state["options"]["approval"], "READ_ONLY")
                self.assertEqual(stopped, [controller])
                self.assertIsNone(state.get("popover"))

        self.draw(width=84, height=117, count=1, font_size=16, draft="Wax", exercise=check_revise)

        # (b) Short chat crushes tray naturally (< MIN_CHIP_HEIGHT) so Stop planning folds into + > This chat:
        def check_stop(state, frame, view, controller, area):
            angelo_guard_twin.reset()
            controller.state["options"] = {"approval": "READ_ONLY", "planning": True}
            frame()
            self.assertNotIn(("plan_chip_stop", ("planning", "chat-a")),
                             [(a, v) for _, a, v in state["hits"] + state["focus_only"]],
                             "short chat crushes tray naturally so Stop planning moves to + > This chat")
            target = ("plan_chip_stop", ("planning", "chat-a"))

            def plan_stop_op(*args, session_id=""):
                if not angelo_guard_twin.admitted("angelo.plan_stop"):
                    grant_hints.refused("angelo.plan_stop")
                    return {'CANCELLED'}
                planning_controls.stop(controller)
                return {'FINISHED'}

            view.bpy.ops = NS(angelo=NS(plan_stop=plan_stop_op))
            self._open_plus(view, state, controller, area)
            self._scroll_plus_to_hit(view, state, controller, area, target)
            regions = angelo_guard_twin._regions[(700, "chat:71")]
            matching = [r for r in regions if r[4] == "canvas.plan_chip_stop"
                        and r[5] == grant_guard.value_digest(("planning", "chat-a"))]
            self.assertEqual(len(matching), 1)
            self.assertIs(matching[0][6], True, "Stop planning in + keeps shield=True in C consent regions")
            # Unarmed Return key refuses and leaves chat in Read only + planning:
            self._focus_plus_row(view, state, controller, area, target)
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            chat_cover_input.popover_event(view.popover_event, ctx, controller, state, key_event("RET"), 0, 0)
            self.assertTrue(planning_controls.is_planning(controller))
            self.assertEqual(controller.state["options"]["approval"], "READ_ONLY")
            self.assertIsNotNone(state.get("popover"))
            # Unarmed pointer click also refuses:
            self._click_plus_row(view, state, controller, area, target, mint_ticket=False)
            self.assertTrue(planning_controls.is_planning(controller))
            self.assertEqual(controller.state["options"]["approval"], "READ_ONLY")
            # Armed click leaves planning and switches Read only -> Ask:
            self._click_plus_row(view, state, controller, area, target, mint_ticket=True)
            self.assertFalse(planning_controls.is_planning(controller))
            self.assertEqual(controller.state["options"]["approval"], "ASK")
            self.assertIsNone(state.get("popover"))

        self.draw(width=240, height=82, count=1, font_size=24, draft="Wax", exercise=check_stop)

    def test_folded_usage_meter_stays_reachable_from_plus_this_chat(self):
        """SHOULD 8 + SHOULD 4: when the allocator omits the Usage meter, + > This chat offers Usage; opening it
        fits the card inside the 84x117 region, scrolls its details via wheel, and lets scope buttons be clicked."""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        ledger = usage_meter.UsageLedger.shared(temp.name)
        self.addCleanup(ledger.drain)
        usage_windows.clear()
        self.addCleanup(usage_windows.clear)
        ledger.add("chat-a", {
            "status": "completed", "phases": {"total_ms": 1}, "counts": {"provider_turn_requests": 1},
            "route": {"mode": "claude_api", "requested_model": "claude-opus-5-5", "cache_ttl": "5m"},
            "usage": {"input_tokens": 100000, "cached_input_tokens": 90000, "cache_write_input_tokens": 0,
                      "output_tokens": 1000, "turns": 1},
        })

        def check(state, frame, view, controller, area):
            controller.telemetry = NS(directory=temp.name)
            controller.state.update(provider="claude_api", connection_id="conn-1")
            self.assertNotIn(("usage", None), [hit[1:] for hit in state["hits"]], "short chat omitted the usage meter")
            self.assertTrue(state["band_overflow"]["usage"])
            self._open_plus(view, state, controller, area)
            self._click_plus_row(view, state, controller, area, ("popup_add_composer", ("usage", None)))
            self.assertEqual(state.get("popover", {}).get("kind"), "usage")
            # Draw the opened Usage card through the real _draw_chat -> draw_popover -> chat_usage.draw path:
            frame()
            x, y, w, h = state["popup_rect"]
            self.assertTrue(x >= 0 and y >= 0 and x + w <= 84 and y + h <= 117,
                            f"Usage card {(x, y, w, h)} must fit inside 84x117 region")
            popup = state["popover"]
            self.assertGreater(popup["layout"]["max_scroll"], 0, "short Usage card is scrollable")
            # Wheel down through real popover_event until 'Last request' details scroll into view, and assert
            # that label + wrapped tokens, cache share and cost fit inside list_rect without overlapping or
            # extending past the left scissor:
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            drawn_in_card = []
            in_usage_draw = [False]
            orig_text = view.text
            orig_usage_draw = sys.modules["angelo_agent.chat_usage"].draw

            def capture_text(value, tx, ty, size=14, *rest, **kw):
                if in_usage_draw[0]:
                    drawn_in_card.append((value, tx, ty, size))
                return orig_text(value, tx, ty, size, *rest, **kw)

            def traced_usage_draw(*args, **kw):
                in_usage_draw[0] = True
                try:
                    return orig_usage_draw(*args, **kw)
                finally:
                    in_usage_draw[0] = False

            lx, ly, lw, lh = popup["layout"]["list_rect"]
            seen_texts = []
            seen_coords = []
            with mock.patch.object(view, "text", side_effect=capture_text), \
                    mock.patch.object(sys.modules["angelo_agent.chat_usage"], "draw", side_effect=traced_usage_draw):
                for _ in range(16):
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                   NS(type="WHEELDOWNMOUSE", value="PRESS"), x + w / 2, y + h / 2)
                    drawn_in_card.clear()
                    frame()
                    visible_lines = [(val, tx, ty, sz) for val, tx, ty, sz in drawn_in_card
                                     if ly - 2 <= ty <= ly + lh]
                    for val, tx, ty, sz in visible_lines:
                        self.assertGreaterEqual(tx, lx - 0.5, f"Usage text {val!r} extends past left scissor {lx}")
                        self.assertLessEqual(tx + view.measure(val, sz), lx + lw + 1.5,
                                             f"Usage text {val!r} overflows right scissor {lx + lw}")
                    seen_texts.extend(val for val, *_ in visible_lines)
                    seen_coords.extend((val, ty - popup["scroll"]) for val, _, ty, _ in visible_lines)
                    if popup["scroll"] >= popup["layout"]["max_scroll"]:
                        break
            self.assertGreater(popup["scroll"], 0, "wheel scrolls the Usage card's details")
            combined = " ".join(seen_texts)
            self.assertIn("Last", combined)
            self.assertIn("101k", combined)
            self.assertIn("90%", combined)
            self.assertIn("$", combined)
            # Label and value lines of 'Last request' stack at distinct y positions (never collide on one baseline):
            last_ys = {round(y_doc, 1) for val, y_doc in seen_coords if "Last" in val}
            val_ys = {round(y_doc, 1) for val, y_doc in seen_coords if "101k" in val or "90%" in val or "$" in val}
            self.assertTrue(last_ys and val_ys and last_ys.isdisjoint(val_ys),
                            f"Last request label {last_ys} and detail {val_ys} must stack without overlapping")
            # Wheel back to the top and click the 'Since Angelo started' scope segment:
            for _ in range(16):
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               NS(type="WHEELUPMOUSE", value="PRESS"), x + w / 2, y + h / 2)
                if popup["scroll"] <= 0:
                    break
            frame()
            since_rect = next(rect for rect, act, val in state["popup_hits"]
                              if (act, val) == ("popup_usage_scope", "since"))
            sx, sy = since_rect[0] + since_rect[2] / 2, since_rect[1] + since_rect[3] / 2
            for val in ("PRESS", "RELEASE"):
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               NS(type="LEFTMOUSE", value=val), sx, sy)
            self.assertEqual(popup["scope"], "since")

        self.draw(width=84, height=117, paged=True, font_size=20, draft="Wax", usage_bar=30, exercise=check)

    def test_wheel_scrolling_reaches_every_fittable_row_in_short_plus_menu(self):
        """Round 7 MUST: discrete wheel scrolling snaps past no fittable row's visibility window (search and
        top-level + grid at 84x117, zero-width h==viewport_h at 84x110), while tall viewports keep full 58-unit steps."""
        def wheel_sweep(view, ctx, controller, state, frame, direction, limit=40):
            popup = state["popover"]
            seen = []
            for _ in range(limit):
                scroll = popup["scroll"]
                hits = [(a, v) for _, a, v in state["popup_hits"]]
                seen.append((scroll, hits))
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               NS(type=direction, value="PRESS"), 20, 20)
                frame()
                if abs(popup["scroll"] - scroll) < 1e-6:
                    break
            return seen

        def run_search_case(height, expect_exact_fit=False):
            def check(state, frame, view, controller, area):
                items = [controller.inbox.hold(f"Pending tall search message {idx} for wheel reach", steerable=False)
                         for idx in range(3)]
                targets = [("popup_add_composer", ("pending_remove", item.id)) for item in items]
                frame()
                ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                         space_data=area.spaces.active)
                self._open_plus(view, state, controller, area)
                for ch in "rem":
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                   key_event("A", unicode=ch), 0, 0)
                    frame()
                popup = state["popover"]
                if expect_exact_fit:
                    area_h = popup["layout"]["area"][3]
                    row_hs = [r["height"] for r in popup["rows"][:3]]
                    self.assertEqual(row_hs, [area_h, area_h, area_h],
                                     "held-out edge case must exercise exact h == viewport_h (zero-width window)")
                down = wheel_sweep(view, ctx, controller, state, frame, "WHEELDOWNMOUSE")
                down_hits = {hit for _, hits in down for hit in hits}
                for target in targets:
                    self.assertIn(target, down_hits,
                                  f"wheel down at 84x{height} skipped {target!r}; stops={[s for s, _ in down]}")
                up = wheel_sweep(view, ctx, controller, state, frame, "WHEELUPMOUSE")
                up_hits = {hit for _, hits in up for hit in hits}
                for target in targets:
                    self.assertIn(target, up_hits,
                                  f"wheel up at 84x{height} skipped {target!r}; stops={[s for s, _ in up]}")
                # Wheel down to the middle row's published hit and click it to confirm live dispatch:
                middle = targets[1]
                for _ in range(20):
                    if middle in [(a, v) for _, a, v in state["popup_hits"]]:
                        break
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                   NS(type="WHEELDOWNMOUSE", value="PRESS"), 20, 20)
                    frame()
                rect = next(r for r, a, v in state["popup_hits"] if (a, v) == middle)
                cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
                for val in ("PRESS", "RELEASE"):
                    chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                                   NS(type="LEFTMOUSE", value=val), cx, cy)
                self.assertEqual([it.id for it in controller.inbox.items()], [items[0].id, items[2].id])

            self.draw(width=84, height=height, row_count=2, exercise=check)

        # 1. Review's exact case (84x117) and 2. Held-out zero-width edge case (84x110, h == viewport_h):
        run_search_case(117, expect_exact_fit=False)
        run_search_case(110, expect_exact_fit=True)

        # 3. Non-search top-level + grid at 84x117 reaches all folded pending Remove rows by mouse wheel:
        def check_top_grid(state, frame, view, controller, area):
            items = [controller.inbox.hold(f"Pending top grid message {idx} for wheel reach", steerable=False)
                     for idx in range(3)]
            targets = [("popup_add_composer", ("pending_remove", item.id)) for item in items]
            frame()
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            self._open_plus(view, state, controller, area)
            down = wheel_sweep(view, ctx, controller, state, frame, "WHEELDOWNMOUSE", limit=60)
            down_hits = {hit for _, hits in down for hit in hits}
            for target in targets:
                self.assertIn(target, down_hits,
                              f"top-level wheel down skipped {target!r}; stops={[s for s, _ in down[:12]]}")
            up = wheel_sweep(view, ctx, controller, state, frame, "WHEELUPMOUSE", limit=60)
            up_hits = {hit for _, hits in up for hit in hits}
            for target in targets:
                self.assertIn(target, up_hits,
                              f"top-level wheel up skipped {target!r}; stops={[s for s, _ in up[:12]]}")

        self.draw(width=84, height=117, row_count=2, exercise=check_top_grid)

        # 4. Taller viewport control: normal tall list keeps full 58-unit wheel steps without stalling:
        def check_tall_control(state, frame, view, controller, area):
            for idx in range(12):
                controller.inbox.hold(f"Tall viewport pending item {idx}", steerable=False)
            frame()
            ctx = NS(area=area, region=view.bpy.context.region, window=view.bpy.context.window,
                     space_data=area.spaces.active)
            self._open_plus(view, state, controller, area)
            for ch in "rem":
                chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                               key_event("A", unicode=ch), 0, 0)
                frame()
            popup = state["popover"]
            self.assertGreater(popup["layout"]["max_scroll"], 58.0)
            self.assertEqual(popup["scroll"], 0)
            chat_cover_input.popover_event(view.popover_event, ctx, controller, state,
                                           NS(type="WHEELDOWNMOUSE", value="PRESS"), 20, 20)
            frame()
            self.assertAlmostEqual(popup["scroll"], 58.0, places=3,
                                   msg="tall viewport must advance a full wheel step without stalling")

        self.draw(width=420, height=500, row_count=2, exercise=check_tall_control)

    def test_cached_shapes_of_a_closed_window_go_and_a_window_between_screens_keeps_its_own(self):
        """Window 11 is shown, 22 is being opened or closed (no screen yet), 33 is gone: only 33's batches go."""
        batches = {(11, "pill"): "a", (22, "pill"): "b", (33, "pill"): "c", (0, "shared"): "d"}
        shown = NS(as_pointer=lambda: 11, session_uid=11, screen=NS(areas=[], is_temporary=False))
        between = NS(as_pointer=lambda: 22, session_uid=22, screen=None)
        self.draw(batches=batches, windows=[shown, between])
        self.assertEqual(sorted(batches), [(0, "shared"), (11, "pill"), (22, "pill")])


class TranscriptReserveTests(unittest.TestCase):
    def test_a_reconnect_row_never_shares_the_composers_edge(self):
        """The composer owns its edges (chat_covers.paint_over): a row laid out flush on it is cut into strips."""
        for room in [x / 2 for x in range(0, 360)]:
            for line, history, usage, reconnect, compact, pills in (
                    (22, 30, 0, 44, 24, (0,)), (22, 30, 30, 60, 20, (0, 43, 86)),
                    (18, 0, 0, 30, 30, (0, 43)), (26, 30, 30, 0, 0, (0, 43))):
                with self.subTest(room=room, reconnect=reconnect, pills=pills):
                    bands = chat_layout.transcript_reserve(room, line, history, usage, reconnect, compact, pills, 23)
                    if bands.reconnect:
                        self.assertGreaterEqual(bands.gap - pills[bands.pill_count], chat_layout.SEAM)
                    self.assertIn(bands.reconnect, (0, compact, reconnect))
                    self.assertEqual(bands.transcript, line if room >= line else 0)
                    self.assertLessEqual(sum((bands.gap, bands.reconnect, bands.transcript, bands.usage, bands.history)),
                                         room + 1e-9)



class GlobalReadTests(unittest.TestCase):
    """The probe check names what the draw reads from its module, scoped as Python scopes it (review of fbcb7137161)."""

    CASES = {
        "def f():\n    global draw_count\n    draw_count += 1\n": {"draw_count"},   # A += reads the old value.
        "def f():\n    return [cache for cache in cache]\n": {"cache"},   # The iterable is read in f.
        "def f():\n    def g():\n        import cache\n    return cache\n": {"cache"},   # g's import binds only in g.
        "def f():\n    global cache\n    cache = cache or {}\n": {"cache"},
        "def f(*args, **kwargs):\n    return args, kwargs\n": set(),
        "def f():\n    import os as o\n    return o, [v for v in o.environ]\n": set(),
        "def f():\n    global done\n    done = True\n": set(),   # Only written: nothing for the probe to hold.
        "def f():\n    def g():\n        return later\n    return g\n": {"later"},   # Read in a nested scope.
    }

    def test_each_scope_case(self):
        for source, expected in self.CASES.items():
            with self.subTest(source=source):
                self.assertEqual(global_reads("case.py", "f", source), expected)

if __name__ == "__main__":
    unittest.main()
