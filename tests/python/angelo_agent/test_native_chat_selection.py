# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A transcript drag and copy through the real chat modal and a mocked Blender window and clipboard."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

from contextlib import ExitStack
from copy import copy
from functools import partial
import hashlib
import json
import sys
from tempfile import TemporaryDirectory
from threading import RLock
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import test_native_composer_input as fixture
from angelo_agent import canvas_rtl, chat_selection, composer_keys
# Load the controller and review fixture before ComposerCase substitutes chat_settings.
from angelo_agent.controller import Controller, ToolCall
from test_native_review_preparation import call_for


class Transcript(fixture.ComposerCase):
    def setUp(self):
        super().setUp()
        self.line.body = "An unsent draft"
        self.draw()
        self.state.update(message_viewport=(0, 150, self.WIDTH, 550), session="chat",
                          hit_region=(self.area.width, self.area.height))
        self.fills = []
        for cache in (chat_selection.wrap, self.view.chat_replies._layout):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def render(self, draw):
        self.fills.clear()
        chat_selection.begin(self.state)
        with ExitStack() as stack:
            stack.enter_context(patch.object(self.view, "text"))
            stack.enter_context(patch.object(self.view, "shape", side_effect=lambda *args: self.fills.append(args)))
            stack.enter_context(patch.object(self.view, "stroke"))
            stack.enter_context(patch.object(self.view, "_scale", self.SCALE))
            canvas_rtl.begin(self.area.regions[0].width / self.SCALE)
            try:
                draw()
            finally:
                canvas_rtl.end()
        chat_selection.active(self.state)
        return self.state["transcript_runs"]

    def prompt(self, source, limit=300):
        def draw():
            inputs = limit, fixture.SIZE, self.view._font, self.SCALE
            rows = chat_selection.wrap(source, *inputs)
            chat_selection.document(self.state, "prompt", rows, source, (*inputs, fixture.LINE))
            chat_selection.draw_rows(self.view, self.state, "prompt", rows, 28, 490, fixture.SIZE, fixture.LINE)
        return self.render(draw)

    def test_equal_redraw_after_wrap_and_reply_cache_eviction_keeps_highlight_and_copy(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for render, key in ((self.prompt, "prompt"), (self.reply, "reply")):
                with self.subTest(key=key):
                    source = "A glass lantern"
                    run, = render(source)
                    start, end = self.point(run, 2), self.point(run, 7)
                    self.select(start, end)
                    old_layout = self.state["transcript_documents"][key].layout
                    self.wm.clipboard = "before copy"
                    reply_layout = self.view.chat_replies._layout
                    for index in range(1 + max(cache.cache_info().maxsize for cache in
                                               (reply_layout, chat_selection.wrap))):
                        reply_layout(f"An offscreen paragraph {index}", 388, fixture.SIZE, fixture.LINE,
                                     self.view._font, self.view._mono)
                    render(source)
                    self.assertIsNot(self.state["transcript_documents"][key].layout, old_layout)
                    self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                    self.send(self.event('C', *end, ctrl=True))
                    self.assertEqual(self.wm.clipboard, "glass")

    def test_owned_preshaped_rows_rebuild_the_same_map_after_cache_eviction(self):
        from angelo_agent import rtl_isolate, rtl_text

        expected = "احفظ A (ب) B هنا"
        for render, key in ((self.prompt, "prompt"), (self.reply, "reply")):
            with self.subTest(key=key), patch.object(rtl_isolate, "_ISOLATED", {}), \
                    patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
                source = rtl_text.to_visual("احفظ " + rtl_text.isolate("A (ب) B") + " هنا")
                run, = render(source)
                start, end = self.point(run, 0), self.point(run, len(run.value))
                self.select(start, end)
                self.send(self.event('A', *end, ctrl=True))
                old_layout = self.state["transcript_documents"][key].layout
                reply_layout = self.view.chat_replies._layout
                count = max(rtl_isolate._ISOLATED_LIMIT, reply_layout.cache_info().maxsize,
                            chat_selection.wrap.cache_info().maxsize)
                for index in range(count):
                    filler = rtl_text.to_visual("ملف " + rtl_text.isolate(f"Render {index}"))
                    reply_layout(filler, 388, fixture.SIZE, fixture.LINE, self.view._font, self.view._mono)
                self.assertNotIn(source, rtl_isolate._ISOLATED)
                self.assertEqual(rtl_text.to_logical(str(source)), "احفظ B (ب) A هنا")
                self.assertEqual(rtl_text.to_logical(source), expected)
                self.send(self.event('C', *end, ctrl=True))
                self.assertEqual(self.wm.clipboard, expected)
                render(source)
                self.assertIsNot(self.state["transcript_documents"][key].layout, old_layout)
                self.assertEqual(self.state["transcript_documents"][key].layout, old_layout)
                self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                self.wm.clipboard = "clipboard sentinel"
                self.send(self.event('C', *end, ctrl=True))
                self.assertEqual(self.wm.clipboard, expected)

    def test_real_preview_and_approval_summaries_wrap_draw_and_copy_catalogue_fields(self):
        from angelo_agent import agent_workspace_ui, approval_review, approvals, canvas_wrap, chat_card_draw
        from angelo_agent import rtl_text, ui_text
        from angelo_agent.chat_hit_testing import clipped_hits, contains
        from angelo_agent.program_spec import validate_program
        from angelo_agent.sculpt_spec import validate_sculpt
        from test_native_complete_checks import TARGET, cube, program as program_arguments, property_set
        from test_native_rtl_field_isolation import CATALOGUE, CATALOGUE_BY_CONTEXT
        from test_native_sculpt import arguments as sculpt_arguments

        self.use_scaled_arabic_canvas()
        self.controller.reviewed_calls = set()
        for kind in ("remember_script", "session_allow", "always_allow"):
            setattr(self.controller, "offers_" + kind, lambda call: False)
        name, width = "A (ب) B", 210
        entered = "A \u2067\ufe8f\u2069.png B"
        document_key = ("document", 1)
        preview_controller = SimpleNamespace(state=self.controller.state, document=document_key,
                                             document_invalid=False, _native_preview_cards={})
        preview_controller._preview_token = partial(Controller._preview_token, preview_controller)
        preview_controller.inspect_native_preview = partial(Controller.inspect_native_preview, preview_controller)
        records = {}
        store = SimpleNamespace(records=records, get=lambda identity, _owner: records[identity])

        def retained_preview(label, object_name, checks):
            # Stand in for the isolated stage, then let the controller produce the inspected card descriptor.
            preview_id, stage_id, call_id = (str(uuid4()) for _ in range(3))
            primitive = cube(0)
            primitive["parameters"]["name"] = object_name
            submitted = program_arguments([primitive, property_set({"show_name": True})], bound=True)
            arguments = validate_program(dict(submitted, mode="PREVIEW"))
            summary = "1 object(s) added; 1 object(s) modified; 0 deleted. No live edits until Accept/commit."
            changes = {"added": [{"name": object_name, "type": "MESH", "vertices": 8}], "removed": [],
                       "modified": [{"handle": TARGET, "name": "Changed", "fields": [], "properties": ["show_name"]}],
                       "object_count_before": 1, "object_count_after": 2, "truncated": False, "summary": summary}
            records[preview_id] = {"program": arguments, "delta": changes, "stage": SimpleNamespace(extras={})}
            call = ToolCall(call_id, "angelo_scene_program", arguments, document_key)
            job = SimpleNamespace(id=stage_id, previews=store, owner=preview_controller.state["id"])
            result = dict(preview_id=preview_id, program_id=stage_id, success=True, status="preview", final=True,
                          scene_changed=False, partial_changes_possible=False, readable_summary=summary,
                          delta=changes, checks=checks, operation_results=[])
            token_input = dict(preview_id=preview_id, stage_id=stage_id, program=arguments,
                               delta=changes, checks=checks, document=list(document_key))
            encoded = json.dumps(token_input, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                 separators=(",", ":")).encode("utf-8")
            expected = dict(preview_id=preview_id, stage_id=stage_id, call_id=call_id,
                            preview_token=hashlib.sha256(encoded).hexdigest())
            Controller._retain_preview_card(preview_controller, call, job, result)
            retained = preview_controller._native_preview_cards[preview_id]
            descriptor = agent_workspace_ui.preview_descriptor(preview_controller, preview_id)
            for origin, evidence in (("retained", retained), ("descriptor", descriptor)):
                self.assertEqual({key: evidence[key] for key in expected}, expected, f"{label} {origin} identity")
            return preview_id, descriptor

        named_id, named_preview = retained_preview(
            "preview with checks", name, [{"kind": "object_count", "status": "pass", "passed": True}])
        entered_id, entered_preview = retained_preview("preview with authored controls", entered, [])
        question = name + "\n" + "Compare the surfaces. " * 48
        delegate = SimpleNamespace(name="angelo_delegate", id="delegate",
                                   arguments={"model": "Claude", "connection_id": "local", "task": question})
        warning = ("Read-only collaborator. Uses the selected account's subscription quota or API billing; "
                   "Fast is off. It cannot edit, run scripts or delegate again.")
        short = SimpleNamespace(name=delegate.name, id="delegate-short", arguments=dict(delegate.arguments, task=entered))
        long_task = entered + "\n" + question
        long = SimpleNamespace(name=delegate.name, id="delegate-long", arguments=dict(delegate.arguments, task=long_task))
        step = dict(sculpt_arguments(), object=entered, region=entered)
        target = {key: step[key] for key in ("object", "mesh_revision")}
        stroke = {key: value for key, value in step.items() if key not in target}
        sculpt = (
            ("region", dict(target, name=entered, position=[-1.25, 2.5, 0.0], radius=0.375, face_set=7),
             "0.375", ("X -1.25, Y 2.5, Z 0.0", rtl_text.to_logical(CATALOGUE[
                 "Limit deformation to existing face set {face_set}."]).format(face_set=7)),
             "Follows the surface as it changes. Redefine after changing topology or working level."),
            ("batch", step, entered, ("0.3", "0.35"),
             "Uses native Blender brushes. Masks and hidden faces are protected. "
             "One Undo reverts the pass; Stop takes effect between passes."),
            ("program", dict(target, steps=[stroke, dict(stroke, radius=0.65)]), entered, ("0.3", "0.65"),
             "One bounded native program and one Undo. Stop takes effect between programs. "
             "Partial failures retain recovery details."),
            ("resolution", dict(target, mode="EXPLICIT", stage="DETAIL", level=2, radius=0.375), entered, ("0.375",),
             "Selects an existing Multires level; preserves higher detail and base topology."),
        )
        shared = [{"step": 1, "material": name, "other_users": ["C (ب) D", "E (ب) F"], "other_count": 2,
                   "holders": ["G (ب) H"]}]
        _, viewport_bottom, wide_width, viewport_height = self.state["message_viewport"]
        top_margin = self.area.height / self.SCALE - viewport_bottom - viewport_height
        context = dict(state=self.state, controller=self.controller, size=fixture.SIZE,
                       line_height=fixture.LINE, expanded=set())

        def translate(message, context=None):
            return CATALOGUE_BY_CONTEXT.get((context, message), message)

        def render_card(build, card_width=width):
            region = self.area.regions[0]
            self.area.width = region.width = round(card_width * self.SCALE)

            def draw():
                self.state["hits"] = []
                block = build(card_width)
                self.assertIsNotNone(block, "The decision card must finish preparing before it is drawn")
                role, card, rows, height, key, _ = block
                # Fit the viewport to the card height so its first logical occurrence is visible.
                visible = max(viewport_height, height)
                top = viewport_bottom + visible
                viewport = (0, viewport_bottom, card_width, visible)
                self.area.height = region.height = round((top + top_margin) * self.SCALE)
                self.state.update(message_viewport=viewport, hit_region=(region.width, region.height))
                chat_selection.block(self.state, role, card, rows, key)
                chat_card_draw.draw(role, card, rows, key, top, top - height,
                                    dict(context, width=card_width, band=(viewport_bottom, top)))
                self.state["hits"] = clipped_hits(self.state["hits"], viewport)

            return self.render(draw)

        def dispatch_preview_hit(preview_id, action):
            value = (self.controller.state["id"], preview_id)
            hits = self.state["hits"]
            self.assertEqual([hit[1:] for hit in hits], [
                ("accept_native_preview", value), ("discard_native_preview", value),
                ("expand", ("native_preview", preview_id)),
            ])
            rect, = [rect for rect, kind, _ in hits if kind == action]
            x, y, w, h = rect
            hit = self.view.canvas_controls.hit_at(hits, x + w / 2, y + h / 2)
            self.assertIsNotNone(hit)
            self.view.dispatch_action(SimpleNamespace(area=self.area), self.controller, *hit[1:])

        def approval(call, card_width):
            return chat_card_draw.approval_block(self.controller, call, self.area, card_width, fixture.SIZE,
                                                 fixture.LINE, set(), self.state)

        def prepare(program):
            iterator = partial(canvas_wrap.iter_wrap, scale=self.SCALE)
            while approval_review.advance_review_layout(
                    program, self.area.session_uid, width - chat_card_draw.REVIEW_INSET, fixture.SIZE,
                    self.view._font, self.view._mono, iterator, time.monotonic() + 1, scale=self.SCALE,
                    selectable=canvas_wrap.selectable):
                pass

        plain_program = call_for()
        prepare(plain_program)
        plain = approval_review._current_review(plain_program).layouts[self.area.session_uid].summary
        self.assertEqual(plain.source.partition("\n\nAngelo works on a copy")[0],
                         "1. Create primitive · new “Part 00”\n\nOpen Details to see every exact setting and check.")
        native = self.view.bpy.ops.angelo
        with (patch.object(ui_text, "_pgettext", dict(iface=translate)),
              patch.object(sys.modules["bpy.app"].translations, "locale", "ar_EG"),
              patch.object(chat_card_draw, "_view", return_value=self.view),
              patch.object(chat_card_draw, "_status", return_value=100),
              patch.object(chat_card_draw, "_measure", self.view.measure),
              patch.object(native, "accept_native_preview") as accept,
              patch.object(native, "discard_native_preview") as discard,
              patch.object(composer_keys, "sys", SimpleNamespace(platform="win32"))):
            with patch.object(approvals, "_shared_review", return_value=shared):
                program = call_for()
            prepare(program)

            def preview_card(descriptor, card_width):
                key = ("native_preview", descriptor["preview_id"])
                available = agent_workspace_ui.preview_available(descriptor)
                return chat_card_draw.preview_block(descriptor, key, card_width, fixture.SIZE, fixture.LINE,
                                                     context["expanded"], available)

            translated_warning = rtl_text.to_logical(CATALOGUE[warning])
            change_counts = tuple(rtl_text.to_logical(CATALOGUE_BY_CONTEXT["plural:one", template]).format(count=1)
                                  for template in ("{count} object added", "{count} object changed"))
            passed = rtl_text.to_logical(CATALOGUE_BY_CONTEXT["plural:one", "The check passed"])
            accept_note = rtl_text.to_logical(CATALOGUE[
                "Accept applies it as one Undo step. Nothing in your scene changes until then."])
            cases = [
                ("preview with checks", partial(preview_card, named_preview), name,
                 ("“" + name + "”", *change_counts, passed, accept_note), named_id),
                ("preview with authored controls", partial(preview_card, entered_preview), entered,
                 ("“" + entered + "”", *change_counts, accept_note), entered_id),
                ("program with shared material", partial(approval, program), name,
                 ("C (ب) D", "E (ب) F", "G (ب) H"), None),
                ("collaborator question", partial(approval, delegate), name, (question[:800], translated_warning), None),
                ("short collaborator question", partial(approval, short), entered, (translated_warning,), None),
                ("long collaborator question with authored controls", partial(approval, long), entered,
                 (long_task[:800], translated_warning), None),
            ]
            for tool, args, selected, fields, warning_template in sculpt:
                kind = "angelo_sculpt_" + tool
                call = SimpleNamespace(name=kind, id=tool, arguments=validate_sculpt(kind, args))
                message = approvals.approval_message(call.name, call.arguments)
                self.assertIsNotNone(rtl_text.source_record(message["body"]), kind)
                if tool != "resolution":
                    self.assertIn(entered, rtl_text.to_logical(message["title"]), kind)
                cases.append((kind, partial(approval, call), selected,
                              (*fields, rtl_text.to_logical(CATALOGUE[warning_template])), None))

            for label, build, selected, expected_fields, preview_id in cases:
                with self.subTest(card=label):
                    if preview_id is not None:
                        accept.reset_mock()
                        discard.reset_mock()
                        render_card(build, wide_width)
                        dispatch_preview_hit(preview_id, "accept_native_preview")
                        accept.assert_called_once_with('INVOKE_DEFAULT', session_id=self.controller.state["id"],
                                                       preview_id=preview_id)
                        discard.assert_not_called()
                        accept.reset_mock()
                        dispatch_preview_hit(preview_id, "discard_native_preview")
                        discard.assert_called_once_with(session_id=self.controller.state["id"], preview_id=preview_id)
                        accept.assert_not_called()
                    runs = render_card(build)
                    viewport = self.state["message_viewport"]
                    geometry = f"viewport={viewport}, region={self.state['hit_region']}, card width={width}"
                    self.assertTrue(runs, geometry)
                    if preview_id is not None:
                        value = (self.controller.state["id"], preview_id)
                        hits = self.state["hits"]
                        self.assertEqual([hit[1:] for hit in hits], [
                            ("accept_native_preview", value), ("discard_native_preview", value),
                        ], geometry)
                        x, _, visible_width, _ = hits[1][0]
                        self.assertEqual(x + visible_width, width, geometry)
                    key = runs[0].key
                    document = self.state["transcript_documents"][key]
                    source = rtl_text.to_logical(document.source)
                    for expected in expected_fields:
                        self.assertIn(expected, source)
                    self.assertGreater(len(document.layout), len(source.splitlines()))
                    self.assertEqual(source, "".join(row.prefix + row.logical for row in document.layout)
                                     + document.layout[-1].suffix)
                    self.assertNotRegex("".join(run.value for run in runs), "[\u202a-\u202e\u2066-\u2069]")

                    visible_rows = {run.position[0]: run for run in runs}
                    self.assertIn(selected, source)
                    occurrences = tuple(index for index in range(len(source)) if source.startswith(selected, index))
                    evidence = f"{geometry}, field={selected!r}, occurrences={occurrences}"

                    def edge(offset, trailing):
                        character = offset - int(trailing)
                        for index, row in enumerate(document.layout):
                            if row.offset <= character < row.offset + len(row.logical):
                                detail = (f"{evidence}, offset={offset}, trailing={trailing}, row={index}, "
                                          f"row offset={row.offset}, logical={row.logical!r}, visual={row.value!r}")
                                self.assertIn(index, visible_rows, f"{detail}, drawn rows={tuple(visible_rows)}")
                                run = visible_rows[index]
                                local = offset - row.offset
                                spans = chat_selection.spans_of(run)
                                self.assertIn(local, [span[3 if trailing else 2] for span in spans],
                                              f"{detail}, run y={run.y}, glyph spans={spans}")
                                point = self.source_edge(run, local, trailing=trailing)
                                self.assertTrue(contains(viewport, *point), f"{detail}, pointer={point}")
                                return point
                        self.fail(f"No logical row for offset={offset}, trailing={trailing}, {evidence}")

                    at = occurrences[0]
                    stop = at + len(selected)
                    start, end = edge(at, False), edge(stop, True)
                    self.select(start, end)
                    selection = chat_selection.active(self.state)
                    self.assertIsNotNone(selection, evidence)
                    self.assertEqual(selection.key, key, evidence)
                    bounds = tuple(document.layout[index].offset + offset for index, _, offset in selection.bounds())
                    self.assertEqual(bounds, (at, stop), f"{evidence}, drag={start, end}")
                    self.wm.clipboard = "before field copy"
                    self.send(self.event("C", *end, ctrl=True))
                    self.assertEqual(self.wm.clipboard, selected, evidence)
                    render_card(build)
                    self.assertIs(self.state["transcript_documents"][key].layout, document.layout)
                    self.wm.clipboard = "before full copy"
                    self.send(self.event("A", *end, ctrl=True))
                    self.send(self.event("C", *end, ctrl=True))
                    self.assertEqual(self.wm.clipboard, source, evidence)

    def test_invisible_controls_belong_to_one_glyph_before_and_after_wrap(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        with (patch.object(self.blf, "dimensions", lambda font, text: (20 * self.SCALE * len(text), 1)),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for text, glyphs in (
                    ("a\u200eb", (("a", "a\u200e"), ("b", "b"))),
                    ("\u2067A\u2069\u2066B\u2069", (("A", "\u2067A\u2069"), ("B", "\u2066B\u2069"))),
                    ("\u202bב\u202c\u200fג", (("ב", "\u202bב\u202c\u200f"), ("ג", "ג")))):
                value = rtl_text.literal(text)
                for width, count in ((60, 1), (20, 2)):
                    with self.subTest(text=text, width=width):
                        self.assertEqual(len(self.prompt(value, width)), count)
                        for glyph, copied in glyphs:
                            run = next(run for run in self.prompt(value, width) if glyph in run.value)
                            column = run.value.index(glyph)
                            x, y = self.point(run, column)
                            left, right = (x + 2, y), (x + 18, y)
                            for start, end in ((left, right), (right, left)):
                                self.select(start, end)
                                self.prompt(value, width)
                                fills = [shape for shape in self.fills if shape[4] == self.view.tk.SELECTION]
                                self.assertEqual([(shape[1], shape[2]) for shape in fills], [(run.y, 20)])
                                self.send(self.event("C", *end, oskey=True))
                                self.assertEqual(self.wm.clipboard, copied)
                        self.send(self.event("A", *right, oskey=True))
                        self.send(self.event("C", *right, oskey=True))
                        self.assertEqual(self.wm.clipboard, text)

    def test_opposing_glyphs_keep_source_and_paint_across_a_soft_wrap(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        first = "\u2067ב\u2069\u200e"
        separator = " \u202c "
        second = "\u2066A\u2069"
        source = "go " + first + separator + second + "Z"
        with (patch.object(self.blf, "dimensions", lambda font, text: (20 * self.SCALE * len(text), 1)),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            value = rtl_text.literal(source)
            before, after = self.prompt(value, 100)
            rows = self.state["transcript_documents"][before.key].layout
            self.assertEqual((before.value, after.value), ("go ב", "AZ"))
            self.assertEqual((rows[0].logical, rows[0].suffix, rows[1].prefix, rows[1].offset),
                             ("go " + first, separator, separator, len("go " + first + separator)))
            self.assertEqual((before.spans[-1], after.spans[0]),
                             ((3, 4, 3, 3 + len(first), True), (0, 1, 0, len(second), False)))
            start = self.source_edge(before, 3, trailing=False)
            end = self.source_edge(after, len(second), trailing=True)
            for grab, drag in ((start, end), (end, start)):
                self.select(grab, drag)
                self.prompt(value, 100)
                fills = [shape[:4] for shape in self.fills if shape[4] == self.view.tk.SELECTION]
                self.assertEqual(fills, [(before.x, before.y, 20, before.height),
                                         (after.x + 20, after.y, 20, after.height)])
                self.send(self.event("C", *drag, oskey=True))
                self.assertEqual(self.wm.clipboard, first + separator + second)

            disjoint = rtl_text.literal("a" + first + "גZ")
            run, = self.prompt(disjoint)
            self.assertEqual(run.value, "aגבZ")
            start = self.source_edge(run, 0, trailing=False)
            end = self.source_edge(run, 1 + len(first), trailing=True)
            for grab, drag in ((end, start), (start, end)):
                self.select(grab, drag)
                self.prompt(disjoint)
                fills = [shape[:4] for shape in self.fills if shape[4] == self.view.tk.SELECTION]
                self.assertEqual(fills, [(run.x + 60, run.y, 20, run.height),
                                         (run.x + 20, run.y, 20, run.height)])
                self.send(self.event("C", *drag, oskey=True))
                self.assertEqual(self.wm.clipboard, "a" + first)

    def test_owned_wrap_partitions_consumed_spaces_and_blank_paragraphs(self):
        from angelo_agent import rtl_isolate, rtl_text

        for text, expected_offsets in (("\u200eX \u200e Y\n\u200f\nZ", (0, 3, 5, 6)),
                                       ("\u200eב \u200e ת\n\u200f\nג", (0, 0, 0, 0))):
            with (self.subTest(text=text), patch.object(self.blf, "dimensions", lambda font, text: (len(text), 1)),
                  patch.object(rtl_isolate, "_ISOLATED", {})):
                value = rtl_text.literal(text)
                history = tuple(rtl_isolate._ISOLATED.items())
                with rtl_text.probing():
                    ordinary = self.view.wrap(value, 2, fixture.SIZE, self.view._font)
                    selected = chat_selection.wrap(value, 2, fixture.SIZE, self.view._font, 1.0)
                self.assertEqual(tuple(rtl_isolate._ISOLATED.items()), history)
                self.assertEqual(tuple(offset for _, offset in ordinary), expected_offsets)
                self.assertEqual([row.rstrip() for row, _ in ordinary], [row.value for row in selected])
                exact = [rtl_text.to_logical(row) for row, _ in ordinary]
                self.assertEqual("".join(exact[:2]) + "\n" + "\n".join(exact[2:]), text)
                self.assertEqual("".join(row.prefix + row.logical for row in selected) + selected[-1].suffix, text)
                for row, _ in ordinary:
                    marked = rtl_text.source_record(row).text
                    self.assertEqual(rtl_text.open_isolates(marked), "")
                    reflowed = self.view.wrap(row, 1, fixture.SIZE, self.view._font)
                    self.assertEqual("".join(rtl_text.to_logical(part) for part, _ in reflowed),
                                     rtl_text.to_logical(row))
                original = self.view.wrap("X  Y", 2, fixture.SIZE, self.view._font, ordered=False)
                self.assertEqual(original, (("X  ", 0), ("Y", 3)))
                self.assertTrue(all(type(row) is str for row, _ in original))

    def test_consumed_rtl_tail_stays_in_source_and_out_of_repeated_reflow(self):
        from angelo_agent import rtl_text, ui_text

        spaces = "\u2003\u200e\u2002"
        source = "בג" + spaces + "תד\n" + spaces + "\nז"
        with patch.object(self.blf, "dimensions", lambda font, text: (len(text), 1)):
            ordinary = self.view.wrap(rtl_text.literal(source), 3, fixture.SIZE, self.view._font)
            first, second, blank, last = (row for row, _ in ordinary)
            self.assertEqual([first, second, blank, last], ["גב", "דת", "", "ז"])
            self.assertEqual([rtl_text.to_logical(row) for row, _ in ordinary],
                             ["בג" + spaces, "תד", spaces, "ז"])
            for row, wide, narrow in ((first, ["גב"], ["ב", "ג"]), (blank, [""], [""])):
                exact = rtl_text.to_logical(row)
                for width, drawn in ((11, wide), (1, narrow)):
                    with self.subTest(row=exact, width=width):
                        parts = self.view.wrap(row, width, fixture.SIZE, self.view._font)
                        self.assertEqual([part for part, _ in parts], drawn)
                        self.assertEqual("".join(rtl_text.to_logical(part) for part, _ in parts), exact)
                        selected = chat_selection.wrap(row, width, fixture.SIZE, self.view._font, 1.0)
                        self.assertEqual([item.value for item in selected], drawn)
                        self.assertEqual("".join(item.prefix + item.logical for item in selected) + selected[-1].suffix,
                                         exact)
                        strips = [part for part, _ in parts]
                        for repeat_width in (9, 2, 13, 1, 8):
                            strips = [part for strip in strips for part in rtl_text.rows_to_visual(strip, len, repeat_width)]
                            self.assertEqual("".join(map(rtl_text.to_logical, strips)), exact)
                            if repeat_width == 1:
                                drawn = narrow
                            self.assertEqual(strips, drawn)

            authored = ui_text._fill_plain("left {row} right", {"row": first})
            self.assertEqual(rtl_text.to_logical(authored), "left בג" + spaces + " right")
            self.assertIn("\u2003", authored)

            padded = rtl_text.to_visual(rtl_text.isolate("ב\u2003") + "\u2002")
            wide, = rtl_text.rows_to_visual(padded, len, 7)
            self.assertEqual(wide, "\u2003ב")
            self.assertEqual(rtl_text.rows_to_visual(wide, len, 12), ["\u2003ב"])
            narrow, = rtl_text.rows_to_visual(wide, len, 1)
            self.assertEqual(narrow, "ב")
            again, = rtl_text.rows_to_visual(narrow, len, 10)
            self.assertEqual(again, "ב")
            self.assertEqual(rtl_text.to_logical(again), "ב\u2003\u2002")

    def test_delegated_details_keep_ltr_authored_controls_in_ordinary_wrap(self):
        from angelo_agent import approval_review, rtl_text

        task = "\u200eAsk \u200e again"
        call = SimpleNamespace(name="angelo_delegate", id="details",
                               arguments={"model": "Claude", "connection_id": "local", "task": task})
        with patch.object(self.blf, "dimensions", lambda font, text: (len(text), 1)):
            _, _, rows = approval_review.review_card(
                call, self.area.session_uid, 5, fixture.SIZE, self.view._font, self.view._mono, self.view.wrap, True)
        self.assertEqual([row.rstrip() for row, _ in rows[-2:]], ["Ask", "again"])
        self.assertEqual("".join(rtl_text.to_logical(row) for row, _ in rows[-2:]), task)

    def test_job_output_notice_keeps_literal_names_across_the_transcript_journal(self):
        from angelo_agent import chat_blocks, job_chat, job_manager, job_ui, rtl_text, ui_text
        from angelo_agent.files import relative_path
        from angelo_agent.job_spec import validate_job
        from angelo_agent.job_store import new_record, output_file_name
        from angelo_agent.sessions import SessionStore, read_transcript
        from test_native_rtl_field_isolation import CATALOGUE

        def translate(message, context=None):
            return CATALOGUE.get(message, message)

        legacy = {"role": "system", "notice": True, "job": "old", "text": "Job old · \ufe8d\u200d\ufea9"}
        marked = "renders/\u2067ب\u2069.png"
        outputs = ("\ufe8f.png", "renders/\ufea9\ufe8d (v2).png", "renders/[A] \\draft.png", marked,
                   "renders/\u202e\ufea9\u202c [A]\u200e.png", "\u2067draft\u2069.png")
        request = validate_job("angelo_job_start", {"kind": "RENDER_STILL", "output": marked})
        self.assertEqual(marked, request["output"])
        self.assertEqual(marked, relative_path(marked).as_posix())
        reported = {"receipt": {"outputs": [{"file": marked}]}}
        self.assertEqual(marked, output_file_name(reported, marked))
        self.assertIsNone(output_file_name(reported, "renders/ب.png"))
        with TemporaryDirectory() as folder:
            store = SessionStore(folder)
            state = store.new()
            controller = SimpleNamespace(lock=RLock(), state=state, version=0, save=lambda: store.save(state))
            ui = SimpleNamespace(_controllers={state["id"]: controller})
            state["messages"].append(legacy)
            store.save(state)
            with patch.object(job_ui, "redraw"):
                for index, output in enumerate(outputs):
                    record = new_record(f"j{index + 1}", state["id"], "call",
                                        {"kind": "RENDER_STILL", "output": output}, now=100.0)
                    record.update(status="done", receipt={"files": 1, "output": output})
                    job_ui._notice(record, ui)
                    row = state["messages"][-1]
                    self.assertIs(type(row["text"]), str)
                    self.assertEqual(row["text"], f"Job {record['id']} (RENDER_STILL) done · {output}")
                    self.assertEqual(row["i18n"][1]["output"], output)
                    with patch.object(ui_text, "_pgettext", dict(iface=translate)):
                        shown = job_chat.notice_text(record)
                        self.assertTrue(rtl_text.to_logical(shown).endswith(output))
            self.assertEqual(read_transcript(store.path)["messages"], state["messages"])
            loaded = SessionStore(folder).load()["messages"]
            self.assertEqual(loaded, state["messages"])

        with (patch.object(job_manager, "shared", return_value=None),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="win32"))):
            self.assertIs(job_chat.notice_display(loaded[0]), loaded[0]["text"])
            console = SimpleNamespace(display_text=job_chat.notice_display)

            def draw(row):
                message, rows = chat_blocks._text_block(row, 300, fixture.SIZE, fixture.LINE, self.view, console)
                chat_selection.block(self.state, "notice", message, rows, row["job"])
                chat_selection.draw_rows(self.view, self.state, row["job"], rows, 28, 490, fixture.SIZE, fixture.LINE)

            for row in loaded[1:]:
                run = self.render(lambda: draw(row))[0]
                document = self.state["transcript_documents"][row["job"]]
                self.assertNotRegex("".join(part.value for part in document.layout), "[\u200e\u202a-\u202e\u2066-\u2069]")
                point = self.point(run, 1)
                self.select(point, point)
                self.send(self.event("A", *point, ctrl=True))
                self.send(self.event("C", *point, ctrl=True))
                self.assertEqual(self.wm.clipboard, row["text"])
                if row["text"].endswith(marked):
                    part, = [part for part in document.layout if marked in part.logical]
                    run = next(run for run in self.state["transcript_runs"]
                               if document.layout[run.position[0]] is part)
                    first = part.logical.index(marked)
                    start = self.source_edge(run, first, trailing=False)
                    end = self.source_edge(run, first + len(marked), trailing=True)
                    self.select(start, end)
                    self.send(self.event("C", *end, ctrl=True))
                    self.assertEqual(marked, self.wm.clipboard)

    def test_ltr_fallback_draws_the_owned_quote_between_both_affixes(self):
        from angelo_agent import rtl_text, ui_text

        logical, spans = rtl_text.logical_for_cut(rtl_text.isolate("خذ 'one two-' هنا"))
        at = logical.index("two-")
        continuation = rtl_text.cut_visual(logical[at:], spans, at, carried=rtl_text.open_isolates(logical[:at]))
        joined = ui_text.join((continuation, rtl_text.to_visual("سطر")))
        logical = rtl_text.to_logical(joined)
        template = "left {item:*^28s} right"
        shown = ui_text._fill_plain(template, {"item": joined})
        expected = template.format(item=logical)
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            run, = self.prompt(shown, 500)
            self.assertEqual(shown, run.value)
            self.assertTrue(run.value.startswith("left ") and run.value.endswith(" right"))
            at = expected.index("two-'")
            start = self.source_edge(run, at, trailing=False)
            end = self.source_edge(run, at + len("two-'"), trailing=True)
            self.select(start, end)
            self.send(self.event("C", *end, ctrl=True))
            self.assertEqual("two-'", self.wm.clipboard)

            runs = self.prompt(shown, 134)
            self.assertGreater(len(runs), 1)
            self.assertTrue(runs[0].value.startswith("left"))
            self.assertTrue(runs[-1].value.endswith("right"))
            point = self.point(runs[0], 1)
            self.select(point, point)
            self.send(self.event("A", *point, ctrl=True))
            self.send(self.event("C", *point, ctrl=True))
            self.assertEqual(expected, self.wm.clipboard)

    def test_changed_wrap_inputs_retire_even_a_single_row_range(self):
        for changed in ("width", "scale", "font"):
            with self.subTest(changed=changed):
                self.SCALE = 1.0
                source = "A short prompt"
                run, = self.prompt(source)
                self.select(self.point(run, 0), self.point(run, 5))
                if changed == "scale":
                    self.SCALE = 1.5
                with patch.object(chat_selection, "_font_revision", chat_selection._font_revision):
                    if changed == "font":
                        chat_selection.fonts_changed()
                    self.prompt(source, limit=290 if changed == "width" else 300)
                self.assertNotIn("transcript_selection", self.state)
                self.assertTrue(self.state["transcript_focus"])
                self.assertNotIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])

    def test_height_only_resize_keeps_the_range_after_a_fresh_draw(self):
        source = "A short prompt"
        run, = self.prompt(source)
        end = self.point(run, 7)
        self.select(self.point(run, 2), end)
        self.area.regions[0].height += 100
        self.area.height += 100
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.send(self.event('C', *end, ctrl=True))
            self.assertEqual(self.wm.clipboard, "")
            self.state["hit_region"] = (self.area.width, self.area.height)
            self.prompt(source)
            self.send(self.event('C', *end, ctrl=True))
        self.assertEqual(self.wm.clipboard, "short")

    def reply(self, source):
        def draw():
            replies = self.view.chat_replies
            _, message, _, height, key, _ = replies.block({"text": source}, "reply", source, self.WIDTH,
                                                           fixture.SIZE, fixture.LINE)
            chat_selection.block(self.state, "reply", message, (), key)
            replies.draw(self.state, message, key, 610, 610 - height, self.WIDTH, fixture.SIZE, fixture.LINE, (150, 700))
        return self.render(draw)

    def point(self, run, column):
        return run.left(self.view.measure) + run.width(self.view.measure, column), run.y + 4

    def use_scaled_arabic_canvas(self):
        self.RTL, self.SCALE = True, 1.5
        self.area = fixture.Area(self.line, int(self.WIDTH * self.SCALE), int(800 * self.SCALE))
        self.draw()
        self.state["hit_region"] = (self.area.width, self.area.height)

    def select(self, start, end):
        self.assertEqual(self.send(self.event('LEFTMOUSE', *start)), {'RUNNING_MODAL'})
        self.assertEqual(self.send(self.event('MOUSEMOVE', *end)), {'RUNNING_MODAL'})
        self.assertEqual(self.send(self.event('LEFTMOUSE', *end, value='RELEASE')), {'RUNNING_MODAL'})

    def test_dragged_prompt_copies_on_windows_linux_and_macos(self):
        for platform, flag in (("win32", "ctrl"), ("linux", "ctrl"), ("darwin", "oskey")):
            with self.subTest(platform=platform), patch.object(composer_keys, "sys", SimpleNamespace(platform=platform)):
                run, = self.prompt("Create a glass lantern.")
                start, end = self.point(run, 9), self.point(run, 14)
                self.wm.clipboard = "previous"
                self.select(start, end)
                self.prompt("Create a glass lantern.")
                self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                self.assertEqual(self.send(self.event('C', *end, **{flag: True})), {'RUNNING_MODAL'})
                self.assertEqual(self.wm.clipboard, "glass")
                self.assertEqual(self.line.body, "An unsent draft")

    def test_reply_copies_inline_text_and_keeps_code_newlines(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            runs = self.reply("Use **warm** `amber` light.\n\n~~~\nset_color()\nrender()\n~~~")
            start = self.point(next(run for run in runs if "warm" in run.value), 4)
            end = self.point(next(run for run in runs if run.value == "render()"), 6)
            self.select(start, end)
            self.send(self.event('C', *end, ctrl=True))
            self.assertEqual(self.wm.clipboard, "warm amber light.\nset_color()\nrender")

    def test_soft_wrap_preserves_english_spaces_and_unspaced_cjk(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for source in ("Turn the lantern toward the window.\nThe rim stays dark.", "窓の近くに木製の椅子を置く"):
                with self.subTest(source=source):
                    runs = self.prompt(source, limit=58)
                    self.assertGreater(len(runs), 1)
                    end = self.point(runs[-1], len(runs[-1].value))
                    self.select(self.point(runs[0], 0), end)
                    self.send(self.event('C', *end, ctrl=True))
                    self.assertEqual(self.wm.clipboard, source)

    def test_copy_follows_the_selection_and_it_expires_with_the_chat(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            run, = self.prompt("Build a sphere.")
            start, end = self.point(run, 0), self.point(run, 5)
            self.select(start, end)
            self.send(self.event('A', *end, ctrl=True))
            self.send(self.event('C', *end, ctrl=True, alt=True))
            self.assertEqual(self.wm.clipboard, "")
            self.send(self.event('C', self.WIDTH + 20, end[1], ctrl=True))
            self.assertEqual(self.wm.clipboard, "Build a sphere.")
            self.controller.state["id"] = "other chat"
            self.wm.clipboard = "new clipboard"
            self.send(self.event('C', *end, ctrl=True))
            self.assertEqual(self.wm.clipboard, "new clipboard")

    def test_clicking_the_composer_restores_draft_select_all_copy_cut_and_paste(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            run, = self.prompt("Keep the draft.")
            self.select(self.point(run, 0), self.point(run, 4))
            center = self.centre()
            self.send(self.event('LEFTMOUSE', *center))
            self.send(self.event('LEFTMOUSE', *center, value='RELEASE'))
            for key in "ACX":
                self.send(self.event(key, *center, ctrl=True))
            self.assertEqual((self.wm.clipboard, self.line.body), ("An unsent draft", ""))
            self.send(self.event('V', *center, ctrl=True))
            self.assertEqual(self.line.body, "An unsent draft")

    def test_arabic_drag_reads_in_logical_order_across_a_wrap(self):
        self.use_scaled_arabic_canvas()
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")):
            value = "حرك الكرسي قرب النافذة"
            runs = self.prompt(value, limit=90)
            self.assertGreater(len(runs), 1)
            start, end = self.point(runs[0], len(runs[0].value)), self.point(runs[-1], 0)
            self.select(start, end)
            self.send(self.event('C', *end, oskey=True))
            self.assertEqual(self.wm.clipboard, value)

    def test_mixed_arabic_latin_and_numbers_copy_in_reading_order(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")):
            value = "افتح Blender 4.5 ثم احفظ"
            run, = self.prompt(value)
            column = run.value.index("Blender")
            start, end = self.point(run, column), self.point(run, column + len("Blender 4.5"))
            for anchor, caret in ((start, end), (end, start)):
                with self.subTest(anchor=anchor):
                    self.wm.clipboard = "previous"
                    self.select(anchor, caret)
                    self.send(self.event('C', *caret, oskey=True))
                    self.assertEqual(self.wm.clipboard, "Blender 4.5")
            self.send(self.event('A', *end, oskey=True))
            self.send(self.event('C', *end, oskey=True))
            self.assertEqual(self.wm.clipboard, value)

    def second_area(self, *, chat=True):
        line = fixture.Line("A different draft")
        area = fixture.Area(line, self.area.width, self.area.height, pointer=42, x=self.area.width + 4)
        area.is_chat = chat
        self.extra_areas.append(area)
        state = {"session": self.controller.state["id"], "selection": (0, len(line.body)), "composer_session": "chat"}
        self.views[area.session_uid] = state
        return area, line, state

    def test_composer_focus_request_wins_over_a_range_in_another_conversation(self):
        run, = self.prompt("Previous conversation")
        self.select(self.point(run, 0), self.point(run, 8))
        old_serial = self.state["input_serial"]
        self.controller.state["id"] = "next"
        area, other, other_state = self.second_area()
        other_state.update(focus_request=True, composer_session="next")
        # The modal has already adopted the current conversation via the other area's draw.
        self.operator.session = "next"
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.send(self.event('C', *self.point(run, 8), ctrl=True))
        self.assertEqual(self.wm.clipboard, other.body)
        self.assertNotIn("transcript_selection", self.state)
        self.assertGreater(self.state["input_serial"], old_serial)
        self.assertEqual(self.operator.focused_area, area.session_uid)

    def test_expired_range_cannot_copy_either_draft_when_pointer_moves_to_another_chat(self):
        run, = self.prompt("Old conversation")
        self.state["selection"] = (0, 4)
        self.select(self.point(run, 0), self.point(run, 4))
        self.controller.state["id"] = "new conversation"
        area, other, state = self.second_area()
        self.wm.clipboard = "clipboard sentinel"
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for key, modifiers in (('C', {"ctrl": True}), ('V', {"ctrl": True}), ('INSERT', {"shift": True})):
                self.assertEqual(self.send(self.event(key, area.x + 20, 400, **modifiers)), {'RUNNING_MODAL'})
        self.assertNotIn("transcript_selection", self.state)
        self.assertEqual(self.wm.clipboard, "clipboard sentinel")
        self.assertEqual(self.state["selection"], (0, 4))
        self.assertEqual(state["selection"], (0, len(other.body)))
        self.assertEqual(other.body, "A different draft")

    def test_an_unrelated_editor_receives_clipboard_keys_once_the_reply_changes(self):
        area, _, _ = self.second_area(chat=False)
        run, = self.reply("Streaming reply")
        start, end = self.point(run, 0), self.point(run, 9)
        self.select(start, end)
        outside = area.x + 20, 400
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.assertEqual(self.send(self.event('C', *outside, ctrl=True)), {'RUNNING_MODAL'})
            self.assertEqual(self.wm.clipboard, "Streaming")
            self.reply("Streaming reply continues")
            for key, modifiers in (('A', {"ctrl": True}), ('C', {"ctrl": True}), ('V', {"ctrl": True}),
                                   ('X', {"ctrl": True}), ('INSERT', {"ctrl": True}), ('INSERT', {"shift": True}),
                                   ('DEL', {"shift": True})):
                self.assertEqual(self.send(self.event(key, *outside, **modifiers)), {'PASS_THROUGH'}, key)
                self.assertEqual(self.send(self.event(key, *end, **modifiers)), {'RUNNING_MODAL'}, key)
        self.assertEqual(self.wm.clipboard, "Streaming")
        self.assertEqual(self.line.body, "An unsent draft")
        self.assertTrue(self.state["transcript_focus"])

    def test_release_over_another_chat_ends_capture_in_the_first(self):
        run, = self.prompt("Across the split")
        other, _, state = self.second_area()
        start = self.point(run, 0)
        outside = (other.x + 30, start[1])
        self.select(start, outside)
        self.assertFalse(self.state["transcript_selection"].dragging)
        self.assertNotIn("transcript_selection", state)
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.send(self.event('C', *outside, ctrl=True))
        self.assertEqual(self.wm.clipboard, run.value)
        self.send(self.event('LEFTMOUSE', *outside))
        self.assertNotIn("transcript_selection", self.state)

    def test_deactivation_cancels_drag_and_pending_link_click(self):
        run, = self.prompt("Hold a link")
        other, _, _ = self.second_area(chat=False)
        start = self.point(run, 0)
        self.send(self.event('LEFTMOUSE', *start))
        self.operator.pending_click = ((28, 490, 100, 22), "url", "https://example.invalid", self.area.session_uid)
        self.state["pressed"] = ("url", "https://example.invalid")
        self.assertEqual(self.send(self.event('WINDOW_DEACTIVATE', *start, value='NOTHING')), {'PASS_THROUGH'})
        self.assertIsNone(self.operator.pending_click)
        self.assertNotIn("pressed", self.state)
        self.assertNotIn("transcript_selection", self.state)
        self.assertEqual(self.send(self.event('MOUSEMOVE', other.x + 8, start[1])), {'PASS_THROUGH'})
        self.assertEqual(self.send(self.event('LEFTMOUSE', *start, value='RELEASE')), {'PASS_THROUGH'})

    def overlay_release(self, window=None):
        from angelo_agent import chat_input_routing
        self.context.window.screen = SimpleNamespace(areas=[self.area])
        with patch.object(self.view, "_views", self.views):
            chat_input_routing.overlay_release(window or self.context.window)

    def test_overlay_release_cancels_a_link_with_or_without_a_text_selection(self):
        label, url = "Lamp guide", "https://example.invalid/lamp"
        run, = self.reply(f"[{label}]({url})")
        hit, = [rect for rect, action, value in self.state["hits"] if (action, value) == ("url", url)]
        self.assertLess(hit[1], run.y)
        for on_text, y in ((False, (hit[1] + run.y) / 2), (True, run.y + 4)):
            with self.subTest(on_text=on_text):
                point = hit[0] + hit[2] / 2, y
                self.assertEqual(self.send(self.event('LEFTMOUSE', *point)), {'RUNNING_MODAL'})
                self.assertEqual(self.operator.pending_click, (hit, "url", url, self.area.session_uid))
                selection = self.state.get("transcript_selection")
                self.assertEqual(selection is not None, on_text)
                self.overlay_release()
                self.send(self.event('MOUSEMOVE', *self.point(run, 0)))
                self.assertIsNone(self.operator.pending_click)
                if selection:
                    self.assertFalse(selection.dragging)
                    self.assertEqual(selection.anchor, selection.caret)
                self.assertEqual(self.send(self.event('LEFTMOUSE', *point, value='RELEASE')), {'PASS_THROUGH'})

    def test_overlay_release_cancels_a_copy_click_only_in_its_window(self):
        code = "samples = 16"
        self.reply(f"~~~\n{code}\n~~~")
        hit, = [rect for rect, action, value in self.state["hits"] if (action, value) == ("copy", code)]
        x, y, width, height = hit
        point = x + width / 2, y + height / 2
        self.assertEqual(self.send(self.event('LEFTMOUSE', *point)), {'RUNNING_MODAL'})
        pending = (hit, "copy", code, self.area.session_uid)
        self.assertEqual(self.operator.pending_click, pending)

        other_area, _, other_state = self.second_area()
        self.extra_areas.remove(other_area)
        other_window = SimpleNamespace(screen=SimpleNamespace(areas=[other_area]))
        self.overlay_release(other_window)
        self.send(self.event('MOUSEMOVE', *point))
        self.assertEqual(self.operator.pending_click, pending)

        self.assertEqual(self.state["pressed"], ("copy", code))
        self.overlay_release()
        self.assertNotIn("pressed", self.state)
        self.assertEqual(self.send(self.event('LEFTMOUSE', *point, value='RELEASE')), {'PASS_THROUGH'})
        self.assertIsNone(self.operator.pending_click)
        self.assertTrue(other_state["overlay_release_intercepted"])

    def test_overlay_release_ends_the_range_only_in_the_target_window(self):
        run, = self.prompt("Hold this range")
        start, end = self.point(run, 0), self.point(run, 4)
        self.send(self.event('LEFTMOUSE', *start))
        self.send(self.event('MOUSEMOVE', *end))
        selection = self.state["transcript_selection"]
        bounds = [(0, 0, 0), (0, 0, 4)]
        self.assertEqual(selection.bounds(), bounds)
        other_area, other_line, other_state = self.second_area()
        self.extra_areas.remove(other_area)
        other_selection = copy(selection)
        other_state.update(transcript_selection=other_selection, transcript_focus=True,
                           transcript_documents=dict(self.state["transcript_documents"]))
        other_window = SimpleNamespace(screen=SimpleNamespace(areas=[other_area]))

        self.overlay_release()
        self.assertFalse(selection.dragging)
        self.assertTrue(other_selection.dragging)
        self.assertNotIn("overlay_release_intercepted", other_state)
        self.assertEqual(other_state["selection"], (0, len(other_line.body)))
        self.send(self.event('MOUSEMOVE', *self.point(run, 8)))
        self.assertEqual(selection.bounds(), bounds)
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.send(self.event('C', *end, ctrl=True))
        self.assertEqual(self.wm.clipboard, "Hold")
        self.overlay_release(other_window)
        self.assertFalse(other_selection.dragging)
        self.assertEqual(other_selection.bounds(), bounds)
        self.assertNotIn("overlay_release_intercepted", self.state)

    def test_overlay_release_stops_active_draft_autoscroll_and_keeps_selection(self):
        from angelo_agent import chat_composer, live_windows

        self.long_draft()
        self.wheel('WHEELUPMOUSE', 4)
        self.draw()
        x = chat_composer.column_x("line 12", 2, fixture.SIZE, self.SCALE) + 0.5
        above = self.row_y("line 10") + 3 * fixture.LINE
        timers = sys.modules["bpy"].app.timers
        timers.register.reset_mock()
        self.send(self.event('LEFTMOUSE', x, self.row_y("line 12") + 5))
        self.send(self.event('MOUSEMOVE', x, above))
        drag = self.state["composer_drag"]
        self.assertTrue(self.operator.dragging and drag["scrolling"])
        tick = timers.register.call_args.args[0]
        window = self.context.window
        with patch.object(self.view, "_views", self.views), patch.object(
                live_windows, "window_areas", return_value=[(window, self.area)]):
            self.assertIsNotNone(tick())
            self.assertEqual(self.state["composer_first"], 8)
            selected = (fixture.LONG.index("line 08") + 2, fixture.LONG.index("line 12") + 2)
            self.assertEqual(self.state["selection"], selected)
            caret = self.line.current_character
            self.overlay_release()
            self.assertNotIn("composer_drag", self.state)
            self.assertIsNone(tick())
        self.assertFalse(drag["scrolling"])
        self.send(self.event('MOUSEMOVE', x, above))
        self.assertFalse(self.operator.dragging)
        self.assertEqual(self.state["composer_first"], 8)
        self.assertEqual(self.state["selection"], selected)
        self.assertEqual((self.line.body, self.line.current_character), (fixture.LONG, caret))

    def test_overlay_release_ends_each_scrollbar_at_its_current_offset(self):
        from angelo_agent import chat_scrollbar

        self.long_draft()
        self.wheel('WHEELUPMOUSE')
        self.draw()
        _, thumb = self.state["composer_bar"]
        x, y = thumb[0] + thumb[2] / 2, thumb[1] + thumb[3] / 2
        self.send(self.event('MOUSEMOVE', x, y))
        self.send(self.event('LEFTMOUSE', x, y))
        self.send(self.event('MOUSEMOVE', x, y + 20))
        self.assertIn("composer_bar_drag", self.state)
        first = self.state["composer_first"]
        self.overlay_release()
        self.assertNotIn("composer_bar_drag", self.state)
        self.send(self.event('MOUSEMOVE', x, y + 60))
        self.assertEqual(self.state["composer_first"], first)

        self.state["max_scroll"] = 400
        scrolls = {}
        x, y = self.WIDTH - 8, 180

        def move_bar(kind, position):
            return chat_scrollbar.handle(self.event(kind, x, position), self.state, self.area, x, position,
                                         "chat", scrolls)

        self.assertTrue(move_bar('MOUSEMOVE', y))
        self.assertTrue(move_bar('LEFTMOUSE', y))
        self.assertTrue(move_bar('MOUSEMOVE', y + 80))
        offset = scrolls["chat"]
        self.assertGreater(offset, 0)
        self.assertIn("scroll_drag", self.state)
        self.overlay_release()
        self.assertNotIn("scroll_drag", self.state)
        move_bar('MOUSEMOVE', y + 160)
        self.assertEqual(scrolls["chat"], offset)

    def test_changing_editors_retires_transcript_capture(self):
        run, = self.prompt("An editor can change")
        start = self.point(run, 0)
        self.send(self.event('LEFTMOUSE', *start))
        self.area.is_chat = False
        self.assertEqual(self.send(self.event('MOUSEMOVE', *start)), {'PASS_THROUGH'})
        self.assertNotIn("transcript_selection", self.state)
        self.assertNotIn("transcript_focus", self.state)

    def test_blur_clears_range_focus_and_cached_frame(self):
        run, = self.prompt("Reading here")
        self.select(self.point(run, 0), self.point(run, 5))
        serial = self.state["input_serial"]
        self.state["blur_request"] = True
        self.send(self.event('NONE', 0, 0, value='NOTHING'))
        self.assertIsNone(self.operator.focused_area)
        self.assertNotIn("transcript_focus", self.state)
        self.assertNotIn("transcript_selection", self.state)
        self.assertGreater(self.state["input_serial"], serial)

    def test_stream_redraw_leaves_the_transcript_read_only_for_platform_aliases(self):
        for platform, primary, aliases in (
                ("darwin", {"oskey": True}, [('X', {"ctrl": True}), ('V', {"ctrl": True}), ('C', {"ctrl": True})]),
                ("win32", {"ctrl": True}, [('DEL', {"shift": True}), ('INSERT', {"shift": True}),
                                          ('INSERT', {"ctrl": True})])):
            with self.subTest(platform=platform), patch.object(composer_keys, "sys", SimpleNamespace(platform=platform)):
                center = self.centre()
                self.send(self.event('LEFTMOUSE', *center))
                self.send(self.event('LEFTMOUSE', *center, value='RELEASE'))
                self.send(self.event('A', *center, **primary))
                draft, selected = self.line.body, self.state["selection"]
                run, = self.reply("Streaming response")
                end = self.point(run, 9)
                self.select(self.point(run, 0), end)
                self.wm.clipboard = "clipboard sentinel"
                for key, mods in [('V', primary), ('X', primary), *aliases[:2]]:
                    self.assertEqual(self.send(self.event(key, *end, **mods)), {'RUNNING_MODAL'})
                    self.assertEqual((self.line.body, self.state["selection"]), (draft, selected))
                self.reply("Streaming response plus a new fragment")
                self.assertNotIn("transcript_selection", self.state)
                self.assertTrue(self.state["transcript_focus"])
                for key, mods in [('C', primary), ('V', primary), ('X', primary), *aliases]:
                    self.assertEqual(self.send(self.event(key, *end, **mods)), {'RUNNING_MODAL'})
                    self.assertEqual((self.line.body, self.state["selection"], self.wm.clipboard),
                                     (draft, selected, "clipboard sentinel"))

    def test_wrapped_source_keeps_space_tabs_blank_rows_and_isolated_units(self):
        from angelo_agent import rtl_text
        for source in (
                "ضوء " + rtl_text.isolate("/route/ A  B	C") + "\n\nلون آخر",
                "פתח " + rtl_text.isolate("(camera_01)  take 2") + " ושמור",
                "पहला शब्द  दो\n\nतीन"):
            with self.subTest(source=source):
                rows = chat_selection.wrap(source, 55, fixture.SIZE, self.view._font, self.SCALE)
                self.assertGreater(len(rows), 2)
                self.assertEqual("".join(row.prefix + row.logical for row in rows), rtl_text.strip_isolates(source))
                old_rows = self.view.wrap(source, 55, fixture.SIZE, self.view._font)
                self.assertEqual([row.value for row in rows], [value.rstrip() for value, _ in old_rows])

    def test_drag_copies_wrapped_isolates_and_line_separators_in_either_direction(self):
        from angelo_agent import rtl_text
        source = "ضوء " + rtl_text.isolate("/route/ A  B\tC") + "\n\nلون آخر"
        runs = self.prompt(source, limit=55)
        start, end = self.point(runs[0], len(runs[0].value)), self.point(runs[-1], 0)
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for anchor, caret in ((start, end), (end, start)):
                self.select(anchor, caret)
                self.send(self.event('C', *caret, ctrl=True))
                self.assertEqual(self.wm.clipboard, rtl_text.strip_isolates(source))

    def test_drag_copies_an_isolate_and_shaped_ligature_in_both_directions(self):
        from angelo_agent import rtl_text
        isolate = "(camera-12)"
        for source, expected in (("لون " + rtl_text.isolate(isolate) + " أصفر", isolate),
                                  ("حدد ل\u064bا قبل الحفظ", "ل\u064bا"),
                                  ("حدد لا\u064b قبل الحفظ", "لا\u064b")):
            with self.subTest(source=source), patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")):
                run, = self.prompt(source)
                if expected == isolate:
                    column = run.value.index(isolate)
                    limit = column + len(isolate)
                else:
                    column = next(i for i, glyph in enumerate(run.value) if rtl_text.unshape(glyph) == "لا")
                    self.assertEqual(run.value[column + 1], "\u064b")
                    limit = column + 2   # Ligature and its displayed combining mark.
                start, end = self.point(run, column), self.point(run, limit)
                for anchor, caret in ((start, end), (end, start)):
                    self.select(anchor, caret)
                    self.send(self.event('C', *caret, oskey=True))
                    self.assertEqual(self.wm.clipboard, expected)

    def test_extended_rtl_clusters_have_two_exact_carets_and_copy_in_both_directions(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        dimensions = self.blf.dimensions
        zero_width = dict.fromkeys(map(ord, "\u200c\u200d\u064b\u0650"))
        cases = ("ب\u200c", "ب\u200d", "ب\u0650", "ل\u064bا", "لا\u064b")
        with (patch.object(self.blf, "dimensions", lambda font, value: dimensions(font, value.translate(zero_width))),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for cluster in cases:
                with self.subTest(cluster=cluster):
                    source = cluster + "ر"
                    run, = self.prompt(source)
                    end_column = len(run.value)
                    start_column = end_column - len(rtl_text.to_visual(cluster))
                    self.assertEqual(run.spans[-1], (start_column, end_column, 0, len(cluster), True))
                    left, right = self.point(run, start_column), self.point(run, end_column)
                    for grab, drag, anchor, caret in ((left, right, len(cluster), 0),
                                                      (right, left, 0, len(cluster))):
                        self.assertEqual(chat_selection._boundary(run, grab[0], self.view.measure)[-1][-1], anchor)
                        self.select(grab, drag)
                        selection = self.state["transcript_selection"]
                        self.assertEqual((selection.anchor[-1], selection.caret[-1]), (anchor, caret))
                        self.prompt(source)
                        self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                        self.wm.clipboard = "clipboard sentinel"
                        self.assertEqual(self.send(self.event('C', *drag, oskey=True)), {'RUNNING_MODAL'})
                        self.assertEqual(self.wm.clipboard, cluster)

    def test_mixed_direction_clusters_keep_their_visual_order_and_clipboard_edges(self):
        from angelo_agent import rtl_text, ui_text

        self.use_scaled_arabic_canvas()
        with patch.object(ui_text, "_gettext", side_effect=lambda _kind, message: message):
            filename = ui_text.filename_title("Open “{name}”", "a\u0301ب.glb")
        cases = (
            ("a\u0301א", "אa\u0301", "a\u0301", False),
            ("بa\u0301ر", "رa\u0301ب", "a\u0301", False),
            ("بa\u200dر", "رa\u200dب", "a\u200d", False),
            ("aب\u200dxא", "אxب\u200da", "ب\u200d", True),
            ("a\u200cא", "אa\u200c", "a\u200c", False),
            ("a\u200d\u2067ב\u2069א", "אבa\u200d", "a\u200d", False),
            ("ب a\u0301 · b ر", "ر a\u0301 · b ب", "a\u0301", False),
            (filename, "Open “a\u0301ب.glb”", "a\u0301", False),
        )
        dimensions = self.blf.dimensions
        zero_width = dict.fromkeys(map(ord, "\u0301\u200c\u200d"))
        with (patch.object(self.blf, "dimensions", lambda font, value: dimensions(font, value.translate(zero_width))),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for source, visual, cluster, backward in cases:
                with self.subTest(source=source):
                    run, = self.prompt(source)
                    self.assertEqual(rtl_text.unshape(run.value), visual)
                    first = visual.index(cluster)
                    last = first + len(cluster)
                    logical = rtl_text.to_logical(source) if source is filename else rtl_text.strip_isolates(source)
                    begin, end = logical.index(cluster), logical.index(cluster) + len(cluster)
                    self.assertIn((first, last, begin, end, backward), run.spans)
                    left, right = self.point(run, first), self.point(run, last)
                    for grab, drag, offsets in ((left, right, (begin, end)), (right, left, (end, begin))):
                        self.select(grab, drag)
                        selection = self.state["transcript_selection"]
                        self.assertEqual((selection.anchor[-1], selection.caret[-1]),
                                         offsets[::-1] if backward else offsets)
                        self.prompt(source)
                        self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                        self.wm.clipboard = "clipboard sentinel"
                        self.send(self.event('C', *drag, oskey=True))
                        self.assertEqual(self.wm.clipboard, cluster)

    def test_joiner_clipboard_keeps_independent_glyphs_in_warm_and_cold_user_rows(self):
        from angelo_agent import rtl_isolate, rtl_text

        self.use_scaled_arabic_canvas()
        cases = (
            ("a\u200d ب", ("a\u200d",)),
            ("ب a\u200d", ("a\u200d",)),
            ("a \u200dب", ("ب",)),
            ("ب \u200da", ("a",)),
            (" a\u200d  ب \t", ("a\u200d",)),
            ("ب a\u200d\u00a0 ", ("a\u200d",)),
            ("ب  a\u200d b", ("a\u200d", "b")),
            ("a\u200d\u200bب", ("a\u200d",)),
            *((f"تب\u200d{sep}", ("ت", "ب\u200d")) for sep in (" ", "\u200b", "\u2009", "\u2003")),
            ("تب\u200dر", ("ت", "ب\u200d", "ر")),
            ("aتب\u200d\u200bxא", ("ت", "ب\u200d", "x")),
            ("aب\u200d7א", ("ب\u200d", "7")),
            ("ب\u2003\u0301د", ("\u2003\u0301",)),
            *((f"ب {cluster} د", (cluster,)) for cluster in (
                "a\u0301\u200d", "ج\u200c", "👩🏽\u200d💻", "🏳️\u200d🌈", "क्\u200dष", "क्ष", "각")),
        )
        dimensions = self.blf.dimensions
        zero_width = dict.fromkeys(map(ord, "\u0301\u200b\u200c\u200d"))
        with (patch.object(self.blf, "dimensions", lambda font, value: dimensions(font, value.translate(zero_width))),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for source, selected_clusters in cases:
                # A pre-shaped row must recover from the bytes alone, including an actual R8 row.
                with rtl_text.probing():
                    visual = str(rtl_text.to_visual(source))
                inputs = (source, visual)
                if source in ("تب\u200d ", "تب\u200d\u200b"):
                    inputs += (source[-1] + "\ufe90\u200d\ufe97",)
                for value in inputs:
                    with self.subTest(source=source, value=value), patch.object(rtl_isolate, "_ISOLATED", {}):
                        chat_selection.wrap.cache_clear()
                        if value != source:
                            self.assertTrue(rtl_text.is_visual(value))
                            self.assertEqual(rtl_text.to_logical(value), source)
                        run, = self.prompt(value)
                        for selected in selected_clusters:
                            begin = source.index(selected)
                            first, last, _, _, _ = next(span for span in run.spans
                                                        if span[2:4] == (begin, begin + len(selected)))
                            self.assertEqual(rtl_text.unshape(run.value[first:last]), selected)
                            # Start inside each edge to disambiguate carets beside a zero-width separator.
                            left_x, y = self.point(run, first)
                            right_x, _ = self.point(run, last)
                            left, right = (left_x + 1, y), (right_x - 1, y)
                            for grab, drag in ((left, right), (right, left)):
                                self.select(grab, drag)
                                self.wm.clipboard = "clipboard sentinel"
                                self.send(self.event('C', *drag, oskey=True))
                                self.assertEqual(self.wm.clipboard, selected)
                                self.send(self.event('A', *drag, oskey=True))
                                self.send(self.event('C', *drag, oskey=True))
                                self.assertEqual(self.wm.clipboard, source)

    def test_wrapped_joiner_clipboard_preserves_source_breaks_and_blank_lines(self):
        from angelo_agent import rtl_isolate, rtl_text

        self.use_scaled_arabic_canvas()
        dimensions = self.blf.dimensions
        invisible = dict.fromkeys(map(ord, "\r\u200b\u200d"))
        with (patch.object(self.blf, "dimensions", lambda font, value: dimensions(font, value.translate(invisible))),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")),
              patch.object(rtl_isolate, "_ISOLATED", {})):
            width = self.view.measure(rtl_text.to_visual("تب"), fixture.SIZE, scale=self.SCALE, shaped=False)
            for separator in (" ", "\u200b", "\u2009", "\u2003"):
                source = f"تب\u200d{separator}در\r\n\nسم"
                with rtl_text.probing():
                    visual = str(rtl_text.to_visual(source))
                for value in (source, visual):
                    with self.subTest(value=value):
                        runs = self.prompt(value, limit=width)
                        self.assertEqual(len(runs), 3)
                        self.assertEqual(rtl_text.unshape(runs[0].value),
                                         (separator if separator == "\u200b" else "") + "ب\u200dت")
                        start = self.point(runs[0], len(runs[0].value))
                        end = self.point(runs[-1], 0)
                        for grab, drag in ((start, end), (end, start)):
                            self.select(grab, drag)
                            self.send(self.event('C', *drag, oskey=True))
                            self.assertEqual(self.wm.clipboard, source)
                            self.send(self.event('A', *drag, oskey=True))
                            self.send(self.event('C', *drag, oskey=True))
                            self.assertEqual(self.wm.clipboard, source)

    def test_equal_visual_notice_fields_keep_independent_glyph_maps_and_clipboards(self):
        from angelo_agent import chat_blocks, rtl_isolate, rtl_text, ui_text

        self.use_scaled_arabic_canvas()
        template, translated = "Field {name}", str(rtl_text.to_visual("حقل {name}"))
        display = SimpleNamespace(display_text=ui_text.display_notice)
        dimensions = self.blf.dimensions
        zero_width = dict.fromkeys(map(ord, "\u200b\u200d"))
        with (patch.object(self.blf, "dimensions", lambda font, value: dimensions(font, value.translate(zero_width))),
              patch.object(ui_text, "_gettext", return_value=translated),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for pair in (("ب\u200b\u200dـ", "ب\u200bـ\u200d"), ("لا\u064b", "ل\u064bا")):
                for order in (pair, pair[::-1]):
                    with (self.subTest(order=order), patch.object(rtl_isolate, "_ISOLATED", {}),
                          patch.object(rtl_isolate, "_ISOLATED_LIMIT", 8)):
                        messages = [ui_text.notice(template, name=source) for source in order]

                        def draw(indices):
                            for index in indices:
                                message, rows = chat_blocks._text_block(messages[index], 300, fixture.SIZE,
                                                                        fixture.LINE, self.view, display)
                                (visual, _), = self.view.wrap(message["_transcript_text"], 300, fixture.SIZE,
                                                              self.view._font)
                                self.assertEqual(rtl_text.to_logical(visual), "حقل " + order[index])
                                chat_selection.block(self.state, "notice", message, rows, index)
                                chat_selection.draw_rows(self.view, self.state, index, rows, 28, 490 - 40 * index,
                                                         fixture.SIZE, fixture.LINE)

                        runs = self.render(lambda: draw((0, 1)))
                        self.assertEqual(runs[0].value, runs[1].value)
                        if "ـ" in pair[0]:
                            self.assertNotEqual(runs[0].spans, runs[1].spans)
                        first_visual = self.state["transcript_documents"][0].source
                        self.check_field_copy(runs, order)
                        # Exhaust the display, selectable and general wrapping histories between redraws.
                        count = max(rtl_isolate._ISOLATED_LIMIT, self.view._wrap.cache_info().maxsize,
                                    chat_selection.wrap.cache_info().maxsize)
                        for index in range(count):
                            filler = rtl_text.to_visual("ملف " + rtl_text.isolate(f"Render {index}"))
                            chat_selection.wrap(filler, 300, fixture.SIZE, self.view._font, self.SCALE)
                            self.view._wrap(filler, 300, fixture.SIZE, self.view._font, True, self.SCALE)
                        self.assertNotIn(first_visual, rtl_isolate._ISOLATED)
                        for indices in ((1, 0), (0,), (1,), (0, 1)):
                            self.check_field_copy(self.render(lambda: draw(indices)), order)

    def check_field_copy(self, runs, order):
        for run in runs:
            source = order[run.key]
            if "ـ" in source:
                selected, begin = source[source.index("ـ"):], source.index("ـ") + len("حقل ")
            else:
                selected, begin = source, len("حقل ")
            first, last, *_ = next(span for span in run.spans if span[2:4] == (begin, begin + len(selected)))
            left, right = self.point(run, first), self.point(run, last)
            left, right = (left[0] + 1, left[1]), (right[0] - 1, right[1])
            for grab, drag in ((left, right), (right, left)):
                self.select(grab, drag)
                self.wm.clipboard = "clipboard sentinel"
                self.send(self.event('C', *drag, oskey=True))
                self.assertEqual(self.wm.clipboard, selected)
                self.send(self.event('A', *drag, oskey=True))
                self.send(self.event('C', *drag, oskey=True))
                self.assertEqual(self.wm.clipboard, "حقل " + source)

    def test_plain_ambiguous_history_has_a_stable_fallback_beside_an_owned_field(self):
        from angelo_agent import rtl_isolate, rtl_text

        for plain, other, fallback in (("ـ\u200d\u200b\ufe8f", "ب\u200b\u200dـ", "ب\u200bـ\u200d"),
                                       (" \ufe8d\u200d\ufea9", "ا\u200dد ", "دا\u200d ")):
            with (self.subTest(plain=plain), patch.object(rtl_isolate, "_ISOLATED", {plain: (other, ())}),
                  patch.object(composer_keys, "sys", SimpleNamespace(platform="win32"))):
                self.assertEqual(rtl_text.to_logical(plain), fallback)
                run, = self.prompt(plain)
                start = self.point(run, 1)
                self.select(start, start)
                self.send(self.event('A', *start, ctrl=True))
                self.send(self.event('C', *start, ctrl=True))
                self.assertEqual(self.wm.clipboard, fallback)
                owned = rtl_isolate._capture(plain, other)
                combined = rtl_text.join_lines(plain, owned, plain)
                expected = "\n".join((fallback, other, fallback))
                self.assertEqual(combined, "\n".join((plain,) * 3))
                self.assertEqual(rtl_text.to_logical(combined), expected)
                run = self.prompt(combined)[0]
                point = self.point(run, 1)
                self.select(point, point)
                self.send(self.event('A', *point, ctrl=True))
                self.send(self.event('C', *point, ctrl=True))
                self.assertEqual(self.wm.clipboard, expected)

    def test_marked_separators_keep_row_source_and_clipboard_in_both_directions(self):
        self.use_scaled_arabic_canvas()
        with (patch.object(self.blf, "dimensions", lambda font, value: (20 * self.SCALE * len(value), 1)),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for source, width, expected in (
                    ("a bc\u2009\u0301d", 5, ("a", "bc\u2009\u0301d")),
                    ("ب رد\u2009\u0301ه", 5, ("ب", "رد\u2009\u0301ه")),
                    ("a\u2009\u0301b", 2, ("a", "\u2009\u0301", "b")),
                    ("ب\u2009\u0301ت", 2, ("ب", "\u2009\u0301", "ت")),
                    ("a\u2009\u0301b", 3, ("a\u2009\u0301", "b")),
                    ("ب\u2009\u0301ت", 3, ("ب\u2009\u0301", "ت"))):
                with self.subTest(source=source, width=width):
                    runs = self.prompt(source, limit=20 * width)
                    rows = self.state["transcript_documents"]["prompt"].layout
                    self.assertEqual(tuple(row.logical for row in rows), expected)
                    self.assertEqual("".join(row.prefix + row.logical for row in rows) + rows[-1].suffix, source)
                    start = self.source_edge(runs[0], 0, trailing=False)
                    end = self.source_edge(runs[-1], len(expected[-1]), trailing=True)
                    for grab, drag in ((start, end), (end, start)):
                        self.select(grab, drag)
                        self.wm.clipboard = "clipboard sentinel"
                        self.send(self.event('C', *drag, oskey=True))
                        self.assertEqual(self.wm.clipboard, source)
                        self.send(self.event('A', *drag, oskey=True))
                        self.send(self.event('C', *drag, oskey=True))
                        self.assertEqual(self.wm.clipboard, source)

    def source_edge(self, run, offset, *, trailing):
        first, last, _, _, backward = next(span for span in chat_selection.spans_of(run)
                                            if span[3 if trailing else 2] == offset)
        right = trailing != backward
        x, y = self.point(run, last if right else first)
        return (x - 1 if right else x + 1), y

    def test_arabic_mark_transparency_keeps_forms_and_selection_source(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        dimensions = self.blf.dimensions
        marks = ("\u064b", "\u06ea", "\u0898", "\u08f0")
        invisible = dict.fromkeys(map(ord, "".join(marks) + "\u061c\u200b\u200c\u200d"))
        with (patch.object(self.blf, "dimensions", lambda font, value: dimensions(font, value.translate(invisible))),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            for mark in marks:
                cases = (
                    (f"ب{mark}\u200d ", f"ب{mark}\u200d", f"\ufe91{mark}\u200d"),
                    (f"ب{mark}ت", f"ب{mark}", f"\ufe91{mark}"),
                    (f"ب{mark}\u200cت", f"ب{mark}\u200c", f"\ufe8f{mark}\u200c"),
                    (f"ب{mark}\u200bت", f"ب{mark}", f"\ufe8f{mark}"),
                    (f"ب{mark}\u061c\u200d ", f"ب{mark}", f"\ufe8f{mark}"),
                    (f"ل{mark}ا", f"ل{mark}ا", f"\ufefb{mark}"),
                )
                self.assertEqual(rtl_text.to_visual(mark), mark)
                for source, selected, glyphs in cases:
                    for value in (source, rtl_text.to_visual(source)):
                        with self.subTest(source=source, value=value):
                            run, = self.prompt(value)
                            first, last, *_ = next(span for span in run.spans if span[2:4] == (0, len(selected)))
                            self.assertEqual(run.value[first:last], glyphs)
                            if source == f"ب{mark}ت":
                                self.assertEqual(run.value, "\ufe96" + glyphs)
                            start = self.source_edge(run, 0, trailing=False)
                            end = self.source_edge(run, len(selected), trailing=True)
                            self.select(start, end)
                            self.send(self.event('C', *end, oskey=True))
                            self.assertEqual(self.wm.clipboard, selected)
                            self.send(self.event('A', *end, oskey=True))
                            self.send(self.event('C', *end, oskey=True))
                            self.assertEqual(self.wm.clipboard, source)

    def test_add_menu_group_and_search_probe_grid_titles_at_cache_capacity(self):
        from angelo_agent import chat_add_draw, chat_add_nav, chat_destinations, rtl_isolate, rtl_text

        original = "لا\u064b"
        limit = 8
        chat_add_draw._width.cache_clear()
        self.addCleanup(chat_add_draw._width.cache_clear)
        with patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", limit):
            cached = rtl_text.to_visual(rtl_text.isolate(original))
            with rtl_text.probing():
                title = rtl_text.to_visual(rtl_text.isolate("ل\u064bا"))
            self.assertEqual(title, cached)
            bar_source = rtl_text.isolate("لون")
            bar_title = rtl_text.to_visual(bar_source)
            for index in range(limit - 2):
                rtl_text.to_visual("ملف " + rtl_text.isolate(f"Render {index}"))

            def isolated_words(length):
                return rtl_text.isolate("ب" * length) + " " + rtl_text.isolate("د" * length)

            def measure(value, *_args, **_kwargs):
                return len(rtl_text.strip_isolates(value)) * (20 if rtl_text.has_rtl(value) else 6)

            feature = chat_destinations.Feature
            action = "popup_add_open"
            child = dict(kind="row", label="Page entry", action=action, value="page_entry", glyph="")
            entries = (
                feature("short", title, order=1, action=action),
                feature("balanced", isolated_words(8), order=2, action=action),
                # Words that each fit a tile: a word wider than its tile is shortened, never split (chat_add_layout),
                # so a title runs past two lines only through more words.
                feature("wrapped", " ".join(rtl_text.isolate(letter * 8) for letter in "بدسشص"), order=3,
                        action=action),
                feature("group", "Grid group", order=4, children=lambda *_args: [child]),
                feature("search", "Find result", order=5, action=action),
                feature("bar", bar_source, order=6, action=action, placement="bar"),
            )
            before = rtl_isolate._ISOLATED.copy()
            self.assertEqual(len(before), limit)
            expected_hidden = before.copy()
            expected_hidden[bar_title] = expected_hidden.pop(bar_title)
            geometry = {}
            with (patch.object(chat_destinations, "_features", {entry.id: entry for entry in entries}),
                  patch.object(self.view, "measure", side_effect=measure), patch.object(self.view, "shape"),
                  patch.object(self.view, "icon"), patch.object(self.view, "stroke")):
                for mode in ("page", "search", "top"):
                    with self.subTest(mode=mode), patch.object(rtl_isolate, "_ISOLATED", before.copy()):
                        popup = {}
                        if mode != "top":
                            chat_add_nav.open_page(popup, "group")
                        if mode == "search":
                            chat_add_nav.set_query(popup, "Find")
                        self.assertEqual(chat_add_nav.mode(popup), mode)
                        state = dict(popover=popup, popup_hits=[])
                        self.blf.drawn.clear()
                        wrap_cache = self.view._wrap.cache_info()
                        chat_add_draw.draw(self.view, state, self.controller, self.WIDTH, 800, "")
                        self.assertEqual(self.view._wrap.cache_info(), wrap_cache)
                        drawn = [value for value, _ in self.blf.drawn]
                        self.assertIn(bar_title, drawn)
                        placed = popup["layout"]
                        geometry[mode] = [placed[key] for key in ("rect", "search", "attach", "list_rect", "cells")]
                        short, balanced, wrapped = [cell["lines"] for cell in placed["cells"][:3]]
                        self.assertEqual(short, [title])
                        self.assertEqual(len(balanced), 2)
                        self.assertGreater(len(wrapped), 2)
                        grid_lines = short + balanced + wrapped
                        if mode == "top":
                            self.assertTrue(all(line in drawn and line in rtl_isolate._ISOLATED for line in grid_lines))
                            self.assertEqual(rtl_text.to_logical(title), "ل\u064bا")
                        else:
                            self.assertFalse(any(line in drawn for line in grid_lines))
                            self.assertIn("Page entry" if mode == "page" else "Find result", drawn)
                            self.assertEqual(list(rtl_isolate._ISOLATED.items()), list(expected_hidden.items()))
            self.assertEqual(geometry["page"], geometry["top"])
            self.assertEqual(geometry["search"], geometry["top"])

    def test_add_menu_page_layout_matches_warm_and_cold_caches(self):
        from angelo_agent import chat_add_draw, chat_add_layout, chat_add_menu, chat_add_nav, chat_destinations
        from angelo_agent import rtl_isolate, rtl_text

        self.RTL = True
        scale, list_width = 2, 171
        width = list_width + 2 * (chat_add_layout.MARGIN + chat_add_layout.PAD)
        feature, leaf = chat_destinations.Feature, chat_destinations.leaf
        self.addCleanup(chat_add_draw._width.cache_clear)

        def dimensions(font, glyphs):
            # Asymmetric bearings make measuring the glyphs in the wrong order observable at a line break.
            size = self.blf.sizes[font]
            overhang = round(size) if glyphs and glyphs[0].isascii() else 0
            return (round(0.55 * size) * len(glyphs) + overhang, size)

        for page, title, description, footer_source in (
                ("lighting", "اختيار مصادر الإضاءة للمعاينة", "اضبط زوايا التصوير واختر نقاط التركيز قبل أخذ اللقطة",
                 "Pencils ء"),
                ("preview", "תאורה מהירה לסצנה עם HDRI", "צבע Light beam", "Scan שלום")):
            with self.subTest(page=page), ExitStack() as stack:
                stack.enter_context(patch.object(rtl_isolate, "_ISOLATED", {}))
                stack.enter_context(patch.object(sys.modules["bpy.app"].translations, "locale", "ar_EG"))
                stack.enter_context(patch.object(self.view, "_scale", scale))
                stack.enter_context(patch.object(self.blf, "dimensions", dimensions))
                for name in ("shape", "icon", "stroke"):
                    stack.enter_context(patch.object(self.view, name))
                canvas_rtl.begin(width)
                stack.callback(canvas_rtl.end)

                rows = [leaf(page, f"{page}_{index}", title, description, glyph="") for index in range(4)]
                footer_title = rtl_text.to_visual(footer_source)
                entries = (feature(page, title, children=lambda *_: rows),
                           feature("guide", footer_title, action="popup_add_open", placement="footer"),
                           feature("keys", "UV", action="popup_add_open", placement="footer"))
                stack.enter_context(patch.object(chat_destinations, "_features", {entry.id: entry for entry in entries}))
                popup = {"kind": "add"}
                chat_add_nav.open_page(popup, page)
                popup["scroll"] = float("inf")  # Request the end. The draw clamps this to the actual list height.

                def draw_page():
                    state = dict(popover=popup, popup_hits=[], add_bottom=40)
                    chat_add_draw.draw(self.view, state, self.controller, width, 440, "")
                    placed = popup["layout"]
                    self.assertEqual(placed["area"][2], list_width)
                    self.assertGreater(placed["max_scroll"], 0)
                    self.assertEqual(placed["drawn_scroll"], placed["max_scroll"])
                    return placed["area"], placed["drawn_scroll"], popup["rows"], popup["stops"], state["popup_hits"]

                chat_add_draw._width.cache_clear()
                rtl_text.to_visual(rtl_text.isolate(title))
                # A raw label measured earlier can have the same bytes as this footer's visual label.
                raw = str(footer_title)
                size = chat_add_layout.WHY
                self.assertNotEqual(self.view.measure(raw, size), self.view.measure(footer_title, size))
                chat_add_draw._measure(self.view)(raw, size)
                first = draw_page()
                self.assertEqual(draw_page(), first)

                chat_add_draw._width.cache_clear()
                self.view._wrap.cache_clear()
                rtl_isolate._ISOLATED.clear()
                self.assertEqual(draw_page(), first)
                for row in popup["rows"]:
                    self.assertGreater(len(row["title_lines"]), 1)
                    self.assertGreater(len(row["subtitle_lines"]), 1)
                    room = list_width - row["text_x"] - 24
                    for line in row["subtitle_lines"]:
                        self.assertLessEqual(self.view.measure(line, size), room, line)

    def test_folded_choice_measures_its_visual_glyphs_with_cold_and_warm_caches(self):
        from angelo_agent import chat_add_draw, chat_add_layout, chat_destinations, rtl_isolate, rtl_text

        source = "Pencils ء"
        self.addCleanup(chat_add_draw._width.cache_clear)
        with (patch.object(rtl_isolate, "_ISOLATED", {}),
              patch.object(self.view, "_scale", 1.0),
              patch.object(chat_destinations, "_features", {})):
            glyphs = str(rtl_text.display_visual(source, remember=False))
            reshaped = str(canvas_rtl.visual(glyphs, remember=False))
            self.assertNotEqual(glyphs, reshaped, "the sample's visual bytes are ambiguous without ownership")

            def dimensions(font, value):
                size = self.blf.sizes[font]
                # Different edge bearings in the two orders, as in a visual line measured twice.
                edge = 12 if value and value[0] == reshaped[0] else 0
                return 6 * len(value) + edge, size

            with patch.object(self.blf, "dimensions", dimensions):
                size = chat_add_layout.WHY
                advance = self.view.measure(glyphs, size, shaped=False)
                double_shaped = self.view.measure(glyphs, size)
                room = (advance + double_shaped) / 2
                width = room + 2 * (chat_add_layout.MARGIN + chat_add_layout.PAD)
                width += chat_add_layout.TITLE_X + chat_add_layout.END
                self.assertLess(advance, room)
                self.assertLess(room, double_shaped)

                def layout_choice():
                    _, _, geometry = chat_add_draw.top_level(self.view, width, 300, 40, folded=(("model", source),))
                    cell, = geometry["cells"]
                    self.assertEqual(cell["rect"][2] - geometry["title_x"] - chat_add_layout.END, room)
                    return cell["choice"]

                chat_add_draw._width.cache_clear()
                for warm in (False, True):
                    with self.subTest(warm=warm):
                        if warm:
                            chat_add_draw._measure(self.view)(glyphs, size)
                        choice = layout_choice()
                        self.assertEqual(str(canvas_rtl.visual(choice)), glyphs,
                                         "the whole folded choice fits at its drawn advance")
                        self.assertLessEqual(self.view.measure(choice, size), room)

                probes = []

                def probe(value):
                    if rtl_text.has_rtl(value) and "…" in value:
                        self.assertIsNotNone(rtl_text.source_record(value), "elided visual probes keep their source")
                        probes.append(value)
                    return chat_add_draw._measure(self.view)(value, size)

                canvas_rtl.elide(source + " aftermarket", probe, room + 10)
                self.assertTrue(probes, "the choice measured at least one shortened RTL candidate")

    def test_add_search_caret_and_width_probes_do_not_invert_or_store_candidates(self):
        from angelo_agent import chat_add_draw, rtl_isolate, rtl_text, text_layout

        query = rtl_text.isolate("حقل " + "ب\u200b\u200dـ" * 8)
        width = 104
        with (patch.object(rtl_isolate, "_ISOLATED", {}),
              patch.object(rtl_text, "_read_visual_line", side_effect=AssertionError("inverted a source candidate")),
              patch.object(self.view, "shape"), patch.object(self.view, "stroke"), patch.object(self.view, "text") as draw):
            whole = rtl_text.display_visual(query, remember=False)
            self.assertGreater(self.view.measure(query, 12.5), width)
            self.assertEqual(rtl_isolate._ISOLATED, {})
            wrap_before = self.view._wrap.cache_info()
            with rtl_text.probing():
                self.view.wrap(query, width, fixture.SIZE, self.view._font)
                text_layout.two_lines(query, len, len(whole) - 2)
            self.assertEqual(self.view._wrap.cache_info(), wrap_before)
            self.assertEqual(rtl_isolate._ISOLATED, {})
            chat_add_draw._bar(self.view, {"popup_hits": []}, {"query": query},
                               {"search": (0, 0, width, 34), "attach": ()}, (), self.WIDTH, 800)
            painted, = [call.args[0] for call in draw.call_args_list]
            self.assertNotEqual(painted, whole)
            self.assertNotIn(whole, rtl_isolate._ISOLATED)
            self.assertLessEqual(set(rtl_isolate._ISOLATED), {painted})

    def test_add_menu_footer_measures_every_description_but_keeps_only_the_drawn_source(self):
        from angelo_agent import chat_add_draw, chat_add_layout, rtl_isolate, rtl_text

        self.use_scaled_arabic_canvas()
        original = "لا\u064b"
        with patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 4):
            title = rtl_text.to_visual(rtl_text.isolate(original))
            inactive_title = rtl_text.to_visual("لون " + rtl_text.isolate("warm"))
            inactive_why = rtl_text.to_visual("هنا " + rtl_text.isolate("a longer field with spaces"))
            rtl_text.to_visual("هنا " + rtl_text.isolate("clipboard source"))
            before = list(rtl_isolate._ISOLATED.items())
            entries = [dict(label=title, subtitle="هنا كلمة طويلة جدا"),
                       dict(label=inactive_title, subtitle=inactive_why)]
            entries = [dict(entry, placement="bar", kind="row", section="") for entry in entries]
            with (patch.object(chat_add_draw.chat_destinations, "entries", return_value=entries),
                  patch.object(chat_add_draw.menu, "_shown", side_effect=lambda entry, key: entry[key]),
                  patch.object(chat_add_draw, "iface_", return_value=""),
                  patch.object(self.view, "measure", side_effect=lambda value, *_args, **_kwargs: 20 * len(value))):
                _, items, geometry = chat_add_draw.top_level(self.view, 224, 800, 120)
                self.assertGreater(geometry["strip_lines"], 1)
                self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)
                source = chat_add_layout.describe(items[0], logical=True)
                whole = rtl_text.display_visual(source, remember=False)
                with patch.object(self.view, "shape"), patch.object(self.view, "text") as draw:
                    chat_add_draw._footer(self.view, self.state, {}, dict(geometry, strip_lines=1), items,
                                          source, 224, 800)
                painted, = [call.args[0] for call in draw.call_args_list]
            self.assertNotEqual(whole, painted)
            self.assertEqual(list(rtl_isolate._ISOLATED), [key for key, _ in before[1:]] + [painted])
            self.assertTrue(rtl_text.to_logical(painted).startswith(original))
            with (patch.object(rtl_text, "_read_visual_line", side_effect=AssertionError("visual fallback used")),
                  patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
                run, = self.prompt(painted)
                column = next(i for i, glyph in enumerate(run.value) if rtl_text.unshape(glyph) == "لا")
                left, right = self.point(run, column), self.point(run, column + 2)
                for grab, drag in ((left, right), (right, left)):
                    self.select(grab, drag)
                    self.wm.clipboard = "clipboard sentinel"
                    self.send(self.event('C', *drag, oskey=True))
                    self.assertEqual(self.wm.clipboard, original)

    def test_derived_displays_keep_exact_source_in_a_cold_clipboard_layout_at_cache_capacity(self):
        self.use_scaled_arabic_canvas()
        # The visual fallback puts the mark before alef. Register the other source order as well.
        for original, equivalent in (("ل\u064bا", "لا\u064b"), ("لا\u064b", "ل\u064bا")):
            for draw in ("elision", "menu"):
                with self.subTest(original=original, draw=draw):
                    self.check_derived_clipboard(original, equivalent, draw)

    def test_add_menu_footer_draws_a_joined_quote_continuation(self):
        from angelo_agent import chat_add_draw, chat_add_layout, rtl_text

        logical, spans = rtl_text.logical_for_cut(rtl_text.isolate("خذ 'one two-' هنا"))
        start = logical.index("'") + 1
        tail = rtl_text.cut_visual(logical[start:], spans, start, carried=rtl_text.open_isolates(logical[:start]))
        source = chat_add_layout.describe({"title": rtl_text.to_visual("تم"), "why": tail}, logical=True)
        geometry = {"rect": (0, 0, 44, 100), "footer_top": 100, "strip": (0, 0, 44, 100), "strip_lines": 3,
                    "links": ()}
        with (patch.object(self.view, "measure", side_effect=lambda value, *args, **kwargs: len(value)),
              patch.object(self.view, "shape"), patch.object(self.view, "text") as draw):
            chat_add_draw._footer(self.view, self.state, {}, geometry, (), source, 44, 100)
        rows = [call.args[0] for call in draw.call_args_list]
        self.assertGreater(len(rows), 1)
        row = next(row for row in rows if "two-'" in row)
        marked, retained, _ = rtl_text.source_record(row)
        self.assertTrue(any("two-'" in marked[start:end] for start, end, _ in retained))

    def check_derived_clipboard(self, original, equivalent, draw):
        from angelo_agent import rtl_isolate, rtl_text, text_layout

        with (patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 3),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            logical = original + " " + rtl_text.isolate_left_to_right("«abc…fgh»")
            visual = rtl_text.to_visual(logical)
            for filler in ("alpha", "beta"):
                rtl_text.to_visual("هنا " + rtl_text.isolate(filler))
            if draw == "elision":
                derived = canvas_rtl.elide_name(equivalent + " «abcdefgh»", len, 12)
            else:
                derived, _ = text_layout.two_lines(equivalent + " «abc…fgh» هنا", len, 12)
            self.assertEqual(derived, visual)
            rtl_text.to_visual("هنا " + rtl_text.isolate("gamma"))
            self.assertEqual(rtl_isolate._ISOLATED[visual], (logical, ()))
            chat_selection.wrap.cache_clear()
            for value, expected in ((visual, original), (derived, equivalent), (visual, original)):
                with patch.object(rtl_text, "_read_visual_line", side_effect=AssertionError("visual fallback used")):
                    run, = self.prompt(value)
                self.assertEqual(run.value, visual)
                column = next(i for i, glyph in enumerate(run.value) if rtl_text.unshape(glyph) == "لا")
                start, end = self.point(run, column), self.point(run, column + 2)
                for anchor, caret in ((start, end), (end, start)):
                    self.wm.clipboard = "clipboard sentinel"
                    self.select(anchor, caret)
                    self.prompt(value)
                    self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                    self.assertEqual(self.send(self.event('C', *caret, oskey=True)), {'RUNNING_MODAL'})
                    self.assertEqual(self.wm.clipboard, expected)

    def test_a_complete_quote_wrap_does_not_replace_preshaped_ligature_source(self):
        from angelo_agent import rtl_isolate, rtl_text

        self.use_scaled_arabic_canvas()
        logical = "ل\u064bا «one» هنا"
        same_glyphs = "لا\u064b «one» هنا"
        with (patch.object(rtl_isolate, "_ISOLATED", {}),
              patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin"))):
            visual = rtl_text.to_visual(rtl_text.isolate(logical))
            self.assertEqual([visual], rtl_text.rows_to_visual(same_glyphs, len, len(visual)))
            run, = self.prompt(visual)
            column = next(i for i, glyph in enumerate(run.value) if rtl_text.unshape(glyph) == "لا")
            start, end = self.point(run, column), self.point(run, column + 2)
            for anchor, caret in ((start, end), (end, start)):
                self.select(anchor, caret)
                self.prompt(visual)
                self.assertIn(self.view.tk.SELECTION, [shape[4] for shape in self.fills])
                self.send(self.event('C', *caret, oskey=True))
                self.assertEqual(self.wm.clipboard, logical.split()[0])

    def assert_wrapped_row_drag(self, source, width, run, expected, first):
        column = run.value.index(expected)
        start, end = self.point(run, column), self.point(run, column + len(expected))
        for anchor, caret in ((start, end), (end, start)):
            self.wm.clipboard = "clipboard sentinel"
            self.select(anchor, caret)
            selection = self.state["transcript_selection"]
            self.assertEqual(selection.bounds(), [(*run.position, first), (*run.position, first + len(expected))])
            self.prompt(source, limit=width)
            highlights = [(run.axis - x - w, y, w, h) for x, y, w, h, color in self.fills
                          if color == self.view.tk.SELECTION]
            self.assertEqual(highlights, [(start[0], run.y, end[0] - start[0], run.height)])
            self.assertEqual(self.send(self.event('C', *caret, oskey=True)), {'RUNNING_MODAL'})
            self.assertEqual(self.wm.clipboard, expected)

    def test_drag_copies_both_edges_of_complete_quotes_on_wrapped_rows(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        leading = "لا "
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")):
            for opening, closing in (("«", "»"), ("'", "'"), ('"', '"'), ("`", "`")):
                with self.subTest(quote=opening):
                    first, second = opening + "one" + closing, opening + "two" + closing
                    source = "\u2066" + rtl_text.isolate(leading + first + " " + leading + second) + "\u2069"
                    expected = [quote + rtl_text.to_visual(leading) for quote in (first, second)]
                    width = self.view.measure(expected[0], fixture.SIZE, scale=self.SCALE, shaped=False)
                    runs = self.prompt(source, limit=width)
                    self.assertEqual([run.value for run in runs], expected)
                    for run, quote in zip(runs, (first, second)):
                        self.assert_wrapped_row_drag(source, width, run, quote[:-1], len(leading))
                        self.assert_wrapped_row_drag(source, width, run, quote[1:], len(leading) + 1)

    def test_drag_copies_both_wrapped_parts_of_a_quote_or_field_beside_a_ligature(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        cases = ((rtl_text.isolate("لا 'one two-'لا"), "لا ", "'one", "two-'", "لا"),
                 ("\u2066" + rtl_text.isolate("لًا 'one two-'لا") + "\u2069", "لًا ", "'one", "two-'", "لا"),
                 ("لا%(name)s", "لا", "%(n", "ame)", ""),
                 ("لا%(name)sلا", "لا", "%(name", ")s", "لا"),
                 ("لا%+05.2fلا", "لا", "%+05", ".2f", "لا"),
                 ("لا%2$+dلا", "لا", "%2$", "+d", "لا"),
                 (rtl_text.isolate("لا{value:{width}}"), "لا", "{value:", "{width}}", ""))
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")):
            for source, preceding, retained, continued, following in cases:
                with self.subTest(source=source, retained=retained):
                    expected = retained + rtl_text.to_visual(preceding)
                    width = self.view.measure(expected, fixture.SIZE, scale=self.SCALE, shaped=False)
                    prepared = self.view._wrap(source, width, fixture.SIZE, self.view._font, True, self.SCALE)
                    first, second, *rest = self.prompt(source, limit=width)
                    self.assertEqual([row.rstrip() for row, _ in prepared if row.rstrip()],
                                     [run.value for run in (first, second, *rest)])
                    self.assertEqual(first.value, expected)
                    self.assertEqual(second.value, rtl_text.to_visual(following) + continued)
                    rows = self.state["transcript_documents"]["prompt"].layout
                    self.assertEqual("".join(row.prefix + row.logical for row in rows) + rows[-1].suffix,
                                     rtl_text.strip_isolates(source))
                    self.assert_wrapped_row_drag(source, width, first, retained, len(preceding))
                    self.assert_wrapped_row_drag(source, width, second, continued, 0)

    def test_hebrew_cluster_and_quote_continuation_keep_their_own_source_edges(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        word, glyphs = "ב\u05b7ר", "רב\u05b7"
        source = "\u2066\u2067" + word + " 'one two-'\u2069\u2069"
        first_visual = "'one " + glyphs
        width = self.view.measure(first_visual, fixture.SIZE, scale=self.SCALE, shaped=False)
        self.assertEqual(rtl_text.to_visual(word), glyphs)
        self.assertEqual(rtl_text.to_logical(glyphs), word)
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="darwin")):
            first, second = self.prompt(source, limit=width)
            self.assertEqual((first.value, second.value), (first_visual, "two-'"))
            self.assert_wrapped_row_drag(source, width, first, word[:2], 0)
            self.assert_wrapped_row_drag(source, width, first, "'one", len(word) + 1)
            self.assert_wrapped_row_drag(source, width, second, "two-'", 0)

    def test_directional_seam_anchor_stays_resolved_across_a_wrap(self):
        from angelo_agent import rtl_text
        self.SCALE = 1.5
        token = "Rotor-27"
        source = f"שמור {rtl_text.isolate(token)} סביב הטקסט שמחוץ לבחירה"
        runs = self.prompt(source, limit=155)
        self.assertGreater(len(runs), 1)
        first = runs[0]
        seam = first.value.index(token) + len(token)
        boundary, y = self.point(first, seam)
        before, _ = self.point(first, seam - 1)
        after, _ = self.point(first, seam + 1)
        self.assertLess(seam, len(first.value))
        end = self.point(runs[-1], 0)  # The logical end of the last right-to-left row.
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for inside, move, expected in ((before, after, "Rotor-27 סביב הטקסט שמחוץ לבחירה"),
                                           (after, before, " סביב הטקסט שמחוץ לבחירה")):
                start = 0.75 * boundary + 0.25 * inside, y
                self.send(self.event('LEFTMOUSE', *start))
                selection = self.state["transcript_selection"]
                preferred = selection.anchor
                self.send(self.event('MOUSEMOVE', move, y))
                resolved = selection.anchor
                self.assertNotEqual(resolved, preferred)
                self.send(self.event('MOUSEMOVE', *end))
                self.send(self.event('LEFTMOUSE', *end, value='RELEASE'))
                self.assertEqual(selection.anchor, resolved)
                self.send(self.event('C', *end, ctrl=True))
                self.assertEqual(self.wm.clipboard, expected)
            start = 0.75 * boundary + 0.25 * after, y  # The press alone prefers the right side of the seam.
            for motion in (True, False):
                with self.subTest(first_cross_row_motion=motion):
                    self.send(self.event('LEFTMOUSE', *start))
                    if motion:
                        self.send(self.event('MOUSEMOVE', *end))
                    self.send(self.event('LEFTMOUSE', *end, value='RELEASE'))
                    self.send(self.event('C', *end, ctrl=True))
                    self.assertEqual(self.wm.clipboard, " סביב הטקסט שמחוץ לבחירה")

    def test_cross_row_bidi_seam_drags_copy_the_exact_logical_range(self):
        from angelo_agent import rtl_text

        self.SCALE = 1.5
        above, below = "אור", "צל"
        lead, token, tail = "סובב ", "Lens-42", " בעדינות"
        source = f"{above}\n{lead}{rtl_text.isolate(token)}{tail}\n{below}"
        previous, middle, following = self.prompt(source)
        seam = middle.value.index(token) + len(token)
        edge, y = self.point(middle, seam)
        next_glyph, _ = self.point(middle, seam + 1)
        start = 0.75 * edge + 0.25 * next_glyph, y
        left, right = len(lead) + len(token), len(lead)
        cases = (
            ("down_right", following, len(following.value), 1, right, 0, token + tail + "\n"),
            ("down_left", following, 0, -1, left, len(below), tail + "\n" + below),
            ("up_right", previous, len(previous.value), 1, right, 0, above + "\n" + lead),
            ("up_left", previous, 0, -1, left, len(above), "\n" + lead + token),
            ("straight_down", following, len(following.value), 0, left, 0, tail + "\n"),
            ("straight_up", previous, len(previous.value), 0, right, 0, above + "\n" + lead),
        )
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for name, row, column, direction, anchor, caret, expected in cases:
                row_x, row_y = self.point(row, column)
                x = min(row_x, start[0] - 1) if direction < 0 else (
                    max(row_x, start[0] + 1) if direction > 0 else start[0])
                for motion in (True, False):
                    with self.subTest(gesture=name, motion=motion):
                        self.wm.clipboard = "clipboard sentinel"
                        self.send(self.event('LEFTMOUSE', *start))
                        if motion:
                            self.send(self.event('MOUSEMOVE', x, row_y))
                        self.send(self.event('LEFTMOUSE', x, row_y, value='RELEASE'))
                        selection = self.state["transcript_selection"]
                        self.assertFalse(selection.dragging)
                        self.assertEqual(selection.anchor, (*middle.position, anchor))
                        self.assertEqual(selection.caret, (*row.position, caret))
                        self.send(self.event('C', x, row_y, ctrl=True))
                        self.assertEqual(self.wm.clipboard, expected)

    def test_select_all_copies_a_preshaped_arabic_prompt_with_blank_lines_and_whitespace(self):
        from angelo_agent import rtl_text

        self.use_scaled_arabic_canvas()
        first, second = "احفظ ", "أدر الضوء"
        token, tail = "Beam 24", " هنا \t"
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            for ending in ("  \t", "  \t\n"):
                with self.subTest(ending=ending):
                    visual = rtl_text.to_visual(f"{first}{rtl_text.isolate(token)}{tail}\n\n{second}{ending}")
                    expected = f"{first}{token}{tail}\n\n{second}{ending}"
                    self.assertTrue(rtl_text.is_visual(visual))
                    runs = self.prompt(visual, limit=130)
                    start = self.point(runs[0], 1)
                    self.select(start, start)
                    self.send(self.event('A', *start, ctrl=True))
                    selection = self.state["transcript_selection"]
                    self.assertEqual(selection.bounds(), [(0, 0, 0), (len(selection.layout), 0, 0)])
                    self.wm.clipboard = "clipboard sentinel"
                    self.send(self.event('INSERT', *start, ctrl=True))
                    self.assertEqual(self.wm.clipboard, expected)

    def test_paste_aliases_in_add_search_and_conversation_fields(self):
        import bpy
        from angelo_agent import chat_add_menu, conversations_popover
        from angelo_agent.ui_kit_field import FieldState

        self.wm.clipboard = "shade lamp"
        chords = (("darwin", 'V', {"oskey": True}), ("darwin", 'V', {"ctrl": True}),
                  ("win32", 'V', {"ctrl": True}), ("win32", 'INSERT', {"shift": True}))
        for platform, key, flags in chords:
            with self.subTest(platform=platform, key=key, flags=flags), \
                    patch.object(bpy.context, "window_manager", self.wm), \
                    patch.object(composer_keys, "sys", SimpleNamespace(platform=platform)):
                event = self.event(key, 0, 0, **flags)
                add = {"kind": "add", "query": "find "}
                chat_add_menu.key(add, event)
                self.assertEqual(add["query"], "find shade lamp")
                search, name = FieldState("find "), FieldState("new ")
                popup = {"conversations": True, "page": "list", "search": search}
                state = {"popover": popup}
                conversations_popover.key(self.context, self.controller, state, event)
                self.assertEqual(search.text, "find shade lamp")
                popup["rename"] = ("chat", name)
                conversations_popover.key(self.context, self.controller, state, event)
                self.assertEqual(name.text, "new shade lamp")

    def test_ltr_isolates_keep_url_hit_code_chip_and_visible_text_copy(self):
        from angelo_agent import rtl_text
        label, code = rtl_text.isolate("Preview"), rtl_text.isolate("snap()")
        url = "https://example.invalid/preview"
        runs = self.reply(f"Open [{label}]({url}) then `{code}`.")
        self.assertIn(url, [value for _, kind, value in self.state["hits"] if kind == "url"])
        self.assertIn(self.view.chat_replies.CHIP_FILL, [shape[4] for shape in self.fills])
        self.assertEqual("".join(run.value for run in runs), "Open Preview then snap().")
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.select(self.point(runs[0], 0), self.point(runs[-1], 1))
            self.send(self.event('C', *self.point(runs[-1], 1), ctrl=True))
            self.assertEqual(self.wm.clipboard, "Open Preview then snap().")

    def test_grid_copy_keeps_empty_cells_and_row_boundaries(self):
        with patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
            runs = self.reply("| A | B | C |\n|---|---|---|\n| x |  | z |\n|  | y |  |")
            start = self.point(next(run for run in runs if run.value == "x"), 0)
            end = self.point(next(run for run in runs if run.value == "y"), 1)
            self.select(start, end)
            self.send(self.event('C', *end, ctrl=True))
            self.assertEqual(self.wm.clipboard, "x\t\tz\n\ty")
            self.send(self.event('A', *end, ctrl=True))
            self.send(self.event('C', *end, ctrl=True))
            self.assertEqual(self.wm.clipboard, "A\tB\tC\nx\t\tz\n\ty\t")

    def test_both_invoke_paths_install_overlay_order_before_dispatch(self):
        self.context.area = self.area
        self.context.region = self.area.regions[0]
        namespace = self.operator.invoke.__func__.__globals__
        for event, forwarded in ((self.event('NONE', 0, 0), False), (self.event('C', 0, 0, ctrl=True), True)):
            with self.subTest(forwarded=forwarded), patch.object(composer_keys, "sys", SimpleNamespace(platform="win32")):
                order = []
                self.wm.modal_handler_add = lambda operator: order.append("install")
                with patch.dict(namespace, {"keep_ahead": lambda window: order.append("overlay")}), \
                        patch.object(self.operator, "modal", lambda *args: order.append("dispatch")):
                    self.assertEqual(self.operator.invoke(self.context, event), {'RUNNING_MODAL'})
                self.assertEqual(order, ["install", "overlay"] + (["dispatch"] if forwarded else []))

    def test_first_key_after_restart_uses_the_focused_areas_draft_range(self):
        area, draft, state = self.second_area()
        self.state["focused"] = False
        state.update(focused=True, selection=(2, 11))
        draft.current_character = 11
        self.context.area, self.context.region = self.area, self.area.regions[0]
        self.wm.modal_handler_add = Mock()
        namespace = self.operator.invoke.__func__.__globals__
        with patch.dict(namespace, {"keep_ahead": Mock()}), patch.object(
                composer_keys, "sys", SimpleNamespace(platform="win32")):
            self.operator.invoke(self.context, self.event('C', *self.centre(), ctrl=True))
            self.assertEqual(self.operator.focused_area, area.session_uid)
            self.assertEqual((self.wm.clipboard, state["selection"]), ("different", (2, 11)))
            self.wm.clipboard = "replacement"
            self.operator.invoke(self.context, self.event('V', *self.centre(), ctrl=True))
            self.assertEqual(draft.body, "A replacement draft")
        self.assertEqual(self.line.body, "An unsent draft")


class AddonKeymap(unittest.TestCase):
    def test_primary_and_alias_chords_are_registered_and_removed(self):
        pc = [(key, "ctrl") for key in "ACXV"] + [("INSERT", "ctrl"), ("INSERT", "shift"), ("DEL", "shift")]
        mac = [(key, "oskey") for key in "ACXV"] + [(key, "ctrl") for key in "CXV"]
        for platform, expected in (("win32", pc), ("linux", pc), ("darwin", mac)):
            with self.subTest(platform=platform), patch.object(composer_keys, "sys", SimpleNamespace(platform=platform)):
                indices = list(range(len(expected)))
                items = SimpleNamespace(new=Mock(side_effect=indices), remove=Mock())
                keymaps = SimpleNamespace(new=Mock(return_value=SimpleNamespace(keymap_items=items)))
                keyconfig = SimpleNamespace(keymaps=keymaps)
                with patch.object(chat_selection, "_keymaps", []):
                    chat_selection.register_keymap(keyconfig, "angelo.chat_input")
                    chat_selection.unregister_keymap()
                self.assertEqual(keymaps.new.call_args.kwargs, {"name": "Console", "space_type": "CONSOLE"})
                self.assertEqual([(call.args, call.kwargs) for call in items.new.call_args_list],
                                 [(("angelo.chat_input", key, "PRESS"), {flag: True}) for key, flag in expected])
                self.assertEqual([call.args[0] for call in items.remove.call_args_list], indices)


if __name__ == "__main__":
    unittest.main()
