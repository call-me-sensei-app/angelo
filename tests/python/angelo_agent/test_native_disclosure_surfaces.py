# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The disclosure rule (``disclosure_gate``) on Studio, Flow, Markup, Enable Fast, AI Render and Photo Drop (2.2.0).

An action that bills or commits the person is offered only in a pass that drew its whole disclosure where it can be
seen; otherwise it is withheld with the surface's own hint. And what the disclosure says is true: the video
confirmation names the provider the job goes to. The 2.2.0 audit of F5final16 found each of these sites clipping,
eliding, overlapping or scrolling away its account, price or provider while the action stayed enabled, and the video
dialog saying fal for a BytePlus job. No Blender here: text is measured at a fixed width per character; the GUI
suite ``test_blender_disclosure_surfaces`` draws them in the app.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (card_kit as kit, chat_popovers, disclosure_cards, disclosure_gate,  # noqa: E402
                          markup_layout as ml, photo_drop_choices as choices, studio_video_ui)

MINE = ("studio_generate", "studio_generate_video", "studio_enhance", "studio_fit_parts", "studio_check_parts",
        "flow_run", "flow_run_chat", "markup_paid_answer", "enable_fast", "enable_fast_dialog", "ai_render",
        "photo_drop_3d", "endpoint_test")


def measure(text, size):
    return len(text) * size * 0.55


class ProviderTruthTests(unittest.TestCase):
    """The Generate video confirmation says who bills, where images go and what Stop does for the job's provider."""

    def sentences(self, mode, team=False, sent=2):
        return " ".join(text for text, _ in studio_video_ui.disclosure({"mode": mode, "team": team}, sent))

    def test_byteplus_jobs_never_name_fal(self):
        for mode, team in (("seedream_api", False), ("seedream_team", True)):
            with self.subTest(mode=mode):
                text = self.sentences(mode, team)
                self.assertIn("BytePlus", text)
                self.assertNotIn("fal", text.replace("finishes", ""))
                self.assertIn("inside the request", text)          # Inline images: nothing uploaded first.
                self.assertIn("can't cancel", text)                # byteplus_video never sends DELETE.
                self.assertIn("team's" if team else "Billed to this BytePlus account", text)

    def test_fal_jobs_keep_fal_terms(self):
        for mode, team in (("fal_api", False), ("fal_team", True)):
            with self.subTest(mode=mode):
                text = self.sentences(mode, team)
                self.assertIn("fal", text)
                self.assertNotIn("BytePlus", text)
                self.assertIn("unlisted", text)
                self.assertIn("Stop asks fal to cancel", text)

    def test_kling_jobs_use_kling_terms_and_never_name_fal(self):
        for mode, team in (("kling_api", False), ("kling_team", True)):
            with self.subTest(mode=mode):
                text = self.sentences(mode, team)
                self.assertIn("Kling AI", text)
                self.assertNotIn("fal", text.replace("finishes", ""))
                self.assertIn("inside the request", text)
                self.assertIn("can't cancel", text)
                self.assertIn("team's" if team else "Billed to this Kling AI account", text)

    def test_no_images_no_upload_sentence_and_unknown_provider_claims_nothing_specific(self):
        self.assertNotIn("Images go", self.sentences("seedream_api", sent=0))
        self.assertNotIn("Uploads", self.sentences("fal_api", sent=0))
        generic = self.sentences("meshy_api")
        self.assertNotIn("fal", generic)
        self.assertNotIn("BytePlus", generic)
        self.assertEqual(studio_video_ui.provider({"mode": "seedream_team"}), "BYTEPLUS")
        self.assertIsNone(studio_video_ui.provider(None))


class VideoMediaTests(unittest.TestCase):
    def test_a_reference_video_is_not_counted_as_an_image(self):
        text = " ".join(t for t, _ in studio_video_ui.disclosure({"mode": "fal_api"}, 1, 1))
        self.assertIn("Uploads 1 image to fal", text)
        self.assertIn("reference video", text)
        self.assertNotIn("reference video", " ".join(t for t, _ in studio_video_ui.disclosure({"mode": "fal_api"}, 2)))

    def test_byteplus_never_promises_a_saved_video(self):
        # A task BytePlus reports done can still have a missing or expired download link (byteplus_video): the line
        # says what is true either way, a possible charge and an attempt to download, never that the video is saved.
        text = " ".join(t for t, _ in studio_video_ui.disclosure({"mode": "seedream_api"}, 1))
        self.assertIn("may still bill it", text)
        self.assertIn("tries to download it", text)
        for promise in ("saves", "is saved", "saved"):
            self.assertNotIn(promise, text)


class DialogTests(unittest.TestCase):
    """A confirmation dialog's sentences, measured as Blender draws them, and the dialog against its window."""

    def fit(self, height, width=420, sentences=("Billed to this API account, not your coding subscription.",)):
        from unittest import mock
        from angelo_agent import dialog_disclosure
        labels = []
        layout = SimpleNamespace(label=lambda text="", **kwargs: labels.append(text))
        dialog = dialog_disclosure.Dialog('qa_dialog', width)
        for text in sentences:
            dialog.add(text)
        window = SimpleNamespace(screen=SimpleNamespace(areas=[SimpleNamespace(x=0, y=0, width=1200, height=height)]))
        with mock.patch.object(dialog_disclosure, "_scale", lambda: 1.0), \
                mock.patch.object(dialog_disclosure, "_metrics", lambda: (20, 2, 5)), \
                mock.patch.object(dialog_disclosure, "measure", lambda text: 7.0 * len(text)), \
                mock.patch.object(dialog_disclosure, "rows", lambda text, width: disclosure_gate.rows(
                    text, lambda t: 7.0 * len(t), width)):
            offered = dialog.draw(layout, SimpleNamespace(window=window))
        return offered, labels

    def test_every_sentence_whole_in_a_window_that_holds_it(self):
        offered, labels = self.fit(900)
        self.assertTrue(offered)
        self.assertEqual(" ".join(labels), "Billed to this API account, not your coding subscription.")
        self.assertTrue(all(7.0 * len(label) <= 420 - 40 for label in labels))
        self.assertTrue(disclosure_gate.DISCLOSED["qa_dialog"])

    def test_a_window_too_short_shows_only_the_request_to_enlarge(self):
        offered, labels = self.fit(150, sentences=["One sentence."] * 6)
        self.assertFalse(offered)
        self.assertNotIn("One sentence.", labels)
        self.assertTrue(labels)   # The request to enlarge, in its place.
        self.assertFalse(disclosure_gate.DISCLOSED["qa_dialog"])


class MeasuredDialogTests(unittest.TestCase):
    """2.3.0 (roadmap s6, native confirmation polish): C measures the dialog's real laid-out size before the window
    clips it (``UILayout.angelo_dialog_disclosure``) and the draw decides on that, never on the estimate, which errs
    high. A draw that offers every sentence marks its build disclosing: C arms its confirm only once painted. The
    stand-in plays C's side: it returns the last disclosing build's size and records each call."""

    SENTENCES = ["One sentence that bills."] * 16   # A long confirmation: the estimate's error grows with rows.

    def fit(self, window_height, measure, window_width=1200, sentences=SENTENCES):
        from unittest import mock
        from angelo_agent import dialog_disclosure
        labels, calls = [], []

        def disclosure(disclosing=False):
            calls.append(disclosing)
            return measure

        layout = SimpleNamespace(label=lambda text="", **kwargs: labels.append(text), angelo_dialog_disclosure=disclosure)
        dialog = dialog_disclosure.Dialog('qa_measured', 420)
        for text in sentences:
            dialog.add(text)
        window = SimpleNamespace(screen=SimpleNamespace(areas=[
            SimpleNamespace(x=0, y=0, width=window_width, height=window_height)]))
        with mock.patch.object(dialog_disclosure, "_scale", lambda: 1.0), \
                mock.patch.object(dialog_disclosure, "_metrics", lambda: (20, 2, 5)), \
                mock.patch.object(dialog_disclosure, "measure", lambda text: 7.0 * len(text)), \
                mock.patch.object(dialog_disclosure, "rows", lambda text, width: disclosure_gate.rows(
                    text, lambda t: 7.0 * len(t), width)):
            offered = dialog.draw(layout, SimpleNamespace(window=window))
            estimate = dialog_disclosure.Dialog('qa_estimate', 420)
            for text in sentences:
                estimate.add(text)
            estimated = estimate.fit(SimpleNamespace(window=window))   # No layout: the estimate alone.
        return offered, labels, calls, estimated

    def test_before_any_measurement_it_draws_every_sentence_and_marks_the_build(self):
        offered, labels, calls, _ = self.fit(900, (0.0, 0.0, 0.0, 0.0))
        self.assertTrue(offered)
        self.assertEqual(labels.count("One sentence that bills."), 16)
        self.assertEqual(calls, [False, True])   # Read, then marked disclosing: C measures it and builds again.

    def test_its_own_size_decides_where_the_estimate_refused(self):
        """The 2.3.0 audit's case: a long dialog whose estimate exceeds a window it really fits in."""
        tall = 16 * 20 + 70.0   # What C measured: its rows and its chrome, less than the estimate.
        offered, labels, calls, estimated = self.fit(int(tall) + 40, (420.0, tall, 20.0, 20.0))
        self.assertFalse(estimated)   # The estimate wanted more room than the window has...
        self.assertEqual(offered, (420.0, tall, 20.0, 20.0))   # ...the measured dialog fits, and is offered.
        self.assertEqual(labels.count("One sentence that bills."), 16)
        self.assertEqual(calls, [False, True])

    def test_a_dialog_measured_too_tall_shows_only_the_request_and_is_not_marked(self):
        offered, labels, calls, _ = self.fit(400, (420.0, 600.0, 20.0, 20.0))
        self.assertFalse(offered)
        self.assertNotIn("One sentence that bills.", labels)
        self.assertTrue(labels)
        self.assertEqual(calls, [False])   # The request to enlarge is no disclosing build: its size is not the dialog's.

    def test_too_wide_is_refused_on_the_measured_width(self):
        offered, _labels, calls, _ = self.fit(900, (420.0, 300.0, 20.0, 20.0), window_width=430)
        self.assertFalse(offered)
        self.assertEqual(calls, [False])

    def test_execute_rechecks_the_measured_size_with_cs_margins(self):
        from angelo_agent import dialog_disclosure

        def context(height, width=1200):
            return SimpleNamespace(window=SimpleNamespace(screen=SimpleNamespace(
                areas=[SimpleNamespace(x=0, y=0, width=width, height=height)])))
        offered = (420.0, 600.0, 20.0, 20.0)
        self.assertTrue(dialog_disclosure.still_fits(context(620), offered))
        self.assertFalse(dialog_disclosure.still_fits(context(619), offered))
        self.assertFalse(dialog_disclosure.still_fits(context(900, width=439), offered))
        self.assertFalse(dialog_disclosure.still_fits(context(900), (420.0, 600.0, 20.0)))   # Malformed: refused.

    def test_without_the_call_the_estimate_decides_as_before(self):
        """An older build or a stand-in layout without the call (or a mock answering nonsense)."""
        from angelo_agent import dialog_disclosure
        self.assertIsNone(dialog_disclosure._measured(SimpleNamespace()))
        self.assertIsNone(dialog_disclosure._measured(None))
        self.assertIsNone(dialog_disclosure._measured(SimpleNamespace(angelo_dialog_disclosure=lambda **_: ())))
        self.assertEqual(dialog_disclosure._measured(
            SimpleNamespace(angelo_dialog_disclosure=lambda **_: (0, 0, 0, 0))), ())
        # -1: C has no measurement to give here (not a refreshable popup's build): the estimate decides.
        self.assertIsNone(dialog_disclosure._measured(
            SimpleNamespace(angelo_dialog_disclosure=lambda **_: (-1.0, -1.0, -1.0, -1.0))))


class MarkupCardTests(unittest.TestCase):
    TITLE = "Remove the background?"
    LINES = ("Nano Banana Pro · Personal Google account with a long name",
             "≈ $0.14 per edit (prices as of 2026-10-30)", "Billed to this API account, not your coding subscription.",
             "Takes about a minute.", "The original stays in the library.")

    def plan(self, width=1400, height=900, scale=1.0, lines=LINES):
        return ml.layout(width, height, scale, "view", False, measure, card=(self.TITLE, lines))

    def test_every_line_is_drawn_whole_and_run_is_offered(self):
        for width, scale in ((1400, 1.0), (520, 1.0), (900, 2.0)):
            with self.subTest(width=width, scale=scale):
                p = self.plan(width, 1400, scale)
                text = p["card_text"]
                room = p["card"][2] - 2 * ml.EDGE * scale
                self.assertTrue(text["whole"])
                rows = text["title"] + text["lines"]
                self.assertTrue(all(measure(row, 16 * scale) <= room + 0.5 for row in text["title"]))
                self.assertTrue(all(measure(row, 12 * scale) <= room + 0.5 for row in text["lines"]))
                self.assertEqual("".join(rows).replace(" ", ""),
                                 (self.TITLE + "".join(self.LINES)).replace(" ", ""))   # Nothing elided or dropped.
                self.assertIn(("answer", True), {(hit[1], hit[2]) for hit in p["hits"]})
                self.assertTrue(disclosure_gate.DISCLOSED["markup_paid_answer"])

    def test_a_card_that_cannot_show_it_all_withholds_run_but_keeps_cancel(self):
        for width, height, lines in ((1400, 230, self.LINES), (1400, 150, ("Short.",))):
            with self.subTest(width=width, height=height):
                p = self.plan(width, height, lines=lines)
                hits = {(hit[1], hit[2]) for hit in p["hits"]}
                self.assertNotIn(("answer", True), hits)
                self.assertIn(("answer", False), hits)
                self.assertFalse(p["card_text"]["whole"])
                self.assertFalse(disclosure_gate.DISCLOSED["markup_paid_answer"])
                self.assertFalse(next(a for a in p["answers"] if a["value"])["enabled"])

    def test_a_counted_card_keeps_its_old_shape(self):
        p = ml.layout(1400, 900, 1.0, "view", False, measure, card=3)
        self.assertEqual(p["card"][3], ml.CARD_TITLE + 3 * ml.CARD_LINE + ml.CARD_BUTTONS)


class EnableFastTests(unittest.TestCase):
    def test_the_popover_takes_the_height_its_warning_needs(self):
        for rows, busy in ((3, False), (6, False), (6, True)):
            needed = chat_popovers.fast_confirm_height(rows, busy)
            layout = chat_popovers.popup_layout("fast_confirm", 400, 900, (200, 28, 150, 28), busy=busy, needed=needed)
            self.assertGreaterEqual(layout["rect"][3], needed)
            self.assertTrue(layout["whole"])

    def test_a_short_chat_withholds_enable_fast(self):
        needed = chat_popovers.fast_confirm_height(6, False)
        layout = chat_popovers.popup_layout("fast_confirm", 400, 160, (200, 28, 150, 28), needed=needed)
        self.assertLess(layout["rect"][3], needed)
        self.assertFalse(layout["whole"])
        self.assertTrue(chat_popovers.popup_layout("controls", 400, 160, (200, 28, 150, 28))["whole"])

    def test_heights_grow_with_rows_and_the_busy_note(self):
        self.assertLess(chat_popovers.fast_confirm_height(3, False), chat_popovers.fast_confirm_height(4, False))
        self.assertLess(chat_popovers.fast_confirm_height(3, False), chat_popovers.fast_confirm_height(3, True))
        self.assertEqual(chat_popovers.popup_width(300), 256)


class FlowChatTests(unittest.TestCase):
    def setUp(self):
        import test_native_flows as flows
        self.flows = flows
        flow, assets = flows.hero_flow(), flows.library()
        review = flows.FakeReview(flow, flows.plan(flow, flows.evaluate(flow, flows.LibraryIndex(assets),
                                                                        catalog=flows.catalog)))
        self.call = SimpleNamespace(id="call", name="angelo_flow_run", precondition=review, approval=True,
                                    arguments={"flow": "Hero", "expected_revision": None, "scope": "ALL"},
                                    usage_label="Fixture")

    def layout(self, width=360, band=None):
        from angelo_agent.flow_chat import approval_layout
        return approval_layout(self.call, 16, 800, width, self.flows.fake_wrap, 20, band=band)

    def test_rows_wrap_whole_at_a_narrow_card(self):
        ops, height = self.layout(280)
        _, wide = self.layout(900)
        texts = [op for op in ops if op[0] == "text" and op[4] in (12, 13) and op[1] != "✓"]   # Rows, not chips.
        self.assertTrue(all(len(op[1]) * 7 <= max(40, op[6]) + 7 for op in texts), [op for op in texts if len(op[1]) * 7 > op[6]])
        joined = " ".join(op[1] for op in texts)
        self.assertIn("paid generation", joined)
        self.assertGreater(height, wide)   # Wrapped rows grow the card; nothing is cut to fit.

    def test_run_only_while_the_whole_card_is_in_the_band(self):
        ops, height = self.layout(600, band=(0, 2000))
        self.assertIn("approve", {op[2] for op in ops if op[0] == "hit"})
        self.assertTrue(disclosure_gate.DISCLOSED["flow_run_chat"])
        for band in ((0, 700), (750, 2000)):   # Its top scrolled above the band, its warning under the composer.
            with self.subTest(band=band):
                ops, _ = self.layout(600, band=band)
                hits = {(op[2], op[3]) for op in ops if op[0] == "hit"}
                self.assertNotIn("approve", {hit[0] for hit in hits})
                self.assertIn(("disabled", "Scroll, or make the chat taller, until this whole card shows to run it"), hits)
                self.assertIn("decline", {hit[0] for hit in hits})
                self.assertFalse(disclosure_gate.DISCLOSED["flow_run_chat"])


class FlowChatColumnTests(unittest.TestCase):
    def test_a_step_column_narrower_than_the_wrap_withholds_run(self):
        flows = FlowChatTests("test_rows_wrap_whole_at_a_narrow_card")
        flows.setUp()
        ops, _ = flows.layout(width=200, band=(0, 2000))   # 200 - 24 - 150 = 26: rows would be elided at draw.
        self.assertNotIn("approve", {op[2] for op in ops if op[0] == "hit"})


class FlowChatCoverTests(unittest.TestCase):
    def test_a_page_or_list_drawn_over_the_card_withholds_run(self):
        from angelo_agent.flow_chat import approval_layout
        flows = FlowChatTests("test_rows_wrap_whole_at_a_narrow_card")
        flows.setUp()
        args = (flows.call, 16, 800, 600, flows.flows.fake_wrap, 20)
        ops, _ = approval_layout(*args, band=(0, 2000), covers=[None, (0, 900, 600, 200)])   # Above the card.
        self.assertIn("approve", {op[2] for op in ops if op[0] == "hit"})
        ops, _ = approval_layout(*args, band=(0, 2000), covers=[(16, 700, 300, 120)])   # Over its rows.
        self.assertNotIn("approve", {op[2] for op in ops if op[0] == "hit"})


class CardSpanTests(unittest.TestCase):
    def builder(self, shown=None, offset=0.0):
        section = None if shown is None else {"top": 100.0, "bottom": 500.0, "shown": shown, "offset": offset}
        return SimpleNamespace(section=section)

    def test_span_clip_follows_the_scroll_window(self):
        self.assertTrue(disclosure_gate.inside(*disclosure_cards.span(self.builder(), 200, 240)))
        self.assertTrue(disclosure_gate.inside(*disclosure_cards.span(self.builder(150, 0), 200, 240)))
        self.assertFalse(disclosure_gate.inside(*disclosure_cards.span(self.builder(150, 0), 230, 270)))
        self.assertTrue(disclosure_gate.inside(*disclosure_cards.span(self.builder(150, 120), 230, 270)))
        self.assertTrue(disclosure_gate.inside(*disclosure_cards.span(self.builder(150, 0), 40, 80)))   # Pinned.

    def test_plan_builds_again_only_when_out_of_view(self):
        calls = []

        def build(shown, seen=True):
            calls.append(shown)
            return SimpleNamespace(shown=shown), (lambda: seen)
        self.assertTrue(disclosure_cards.plan(build, lambda b: b).shown)
        self.assertEqual(calls, [True])
        calls.clear()
        self.assertFalse(disclosure_cards.plan(lambda shown: build(shown, False), lambda b: b).shown)
        self.assertEqual(calls, [True, False])


class PhotoDropTests(unittest.TestCase):
    MODEL = {"id": "meshy-7", "mode": "meshy_api", "name": "Meshy 7", "account": "Studio account with a very long name",
             "connection": "c", "ready": True, "team": False, "verified": True}

    def card(self):
        from angelo_agent.photo_drop_card import PhotoDropCard
        facts = choices.Facts(name="chair.jpg", model_photo=True, models=[self.MODEL], model=self.MODEL,
                              target="Table", decal_target="Table")
        return PhotoDropCard(facts, None, lambda action, card: None, area=1)

    def test_make_3d_line_wraps_whole_beside_its_price(self):
        import test_native_photo_drop as drop
        card = self.card()
        plan = card.layout(drop.FakeView(), 380, 1200, 1.5, kit.UiState())   # Narrow, at 1.5x.
        self.assertIn(choices.MAKE_3D, {hit[1] for hit in plan.hits})
        self.assertTrue(card._make_offered)
        drawn = self.joined(plan)
        for word in ("Meshy", "Studio", "account", "very", "long", "name", "placed", "done", "$0.60"):
            self.assertIn(word, drawn)   # Every word of the line and its price, on one row or wrapped under it.

    def joined(self, plan):
        words = []
        for op in plan.ops:
            for part in op if isinstance(op, tuple) else ():
                if isinstance(part, str):
                    words.append(part)
                elif isinstance(part, dict):
                    words.extend(v for v in part.values() if isinstance(v, str))
        return " ".join(words)

    def test_an_open_model_picker_withholds_make(self):
        import test_native_photo_drop as drop
        card = self.card()
        card.picking = True   # Its popover is drawn over the row.
        plan = card.layout(drop.FakeView(), 1400, 900, 1.0, kit.UiState())
        self.assertNotIn(choices.MAKE_3D, {hit[1] for hit in plan.hits})
        self.assertFalse(card._make_offered)

    def test_scrolled_out_of_view_it_is_withheld_with_a_hint(self):
        import test_native_photo_drop as drop
        from angelo_agent.photo_drop_card import MAKE_HIDDEN
        ui = kit.UiState()
        ui.scroll["card"] = 10000.0   # Scrolled to its end in a short view: Make a 3D model, at its top, is gone.
        card = self.card()
        plan = card.layout(drop.FakeView(), 1200, 300, 1.0, ui)
        self.assertNotIn(choices.MAKE_3D, {hit[1] for hit in plan.hits})
        self.assertFalse(disclosure_gate.DISCLOSED["photo_drop_3d"])
        self.assertFalse(card._make_offered)
        self.assertIn(MAKE_HIDDEN.split()[0], self.joined(plan))
        self.assertIn("cancel", {hit[1] for hit in plan.hits})
        calls = []
        card.run = lambda action, card: calls.append(action)
        card.act(choices.MAKE_3D, None, SimpleNamespace(close=lambda how="done": None))
        self.assertEqual(calls, [])   # A press that reached it anyway (a stale hit) starts nothing.


class RegistryTests(unittest.TestCase):
    """Every site of this lane is listed as converted, and its listed function opens its own ``Gate`` (or, for a
    Blender dialog, its ``dialog_disclosure.Dialog``)."""

    def test_converted_sites_route_through_a_gate(self):
        self.assertEqual(disclosure_gate.PENDING, {})
        for action in MINE:
            module, function = disclosure_gate.COMMITS[action]
            tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
            bodies = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == function]
            self.assertTrue(bodies, (module, function))
            gates = {call.args[0].value for body in bodies for call in ast.walk(body)
                     if isinstance(call, ast.Call) and getattr(call.func, "attr", None) in ("Gate", "Dialog") and call.args
                     and isinstance(call.args[0], ast.Constant)}
            self.assertIn(action, gates, (module, function))

    def test_dialogs_draw_no_fixed_width_label_and_refuse_an_unshown_confirm(self):
        confirmations = {"studio_ops": 2, "studio_workflow_ops": 2, "flow_ui": 1, "model_picker_ui": 1}
        for module, expected in confirmations.items():
            tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
            found = 0
            for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
                methods = {node.name: ast.unparse(node) for node in cls.body if isinstance(node, ast.FunctionDef)}
                draws = [methods[name] for name in ("draw", "_draw_video") if "dialog_disclosure.Dialog(" in
                         methods.get(name, "")]
                if not draws:
                    continue   # Another class (a panel, a picker): not a billing confirmation.
                found += 1
                with self.subTest(module=module, operator=cls.name):
                    for source in draws:
                        # Every row through the Dialog, measured as drawn; only Flow Run's notice that a newer review
                        # replaced it (no price, account or action beside it) is a plain label.
                        plain = source.replace("layout.label(text=iface_(REPLACED), icon='ERROR', translate=False)", "")
                        self.assertNotIn(".label(", plain)
                        self.assertRegex(source, r"self\._offered = dialog\.draw\(|_dialog\['offered'\] = offered")
                    # This operator's own execute refuses the confirm of a draw that wasn't offered.
                    self.assertIn("dialog_disclosure.WITHHELD", methods.get("execute", ""))
            self.assertEqual(found, expected, module)   # Each confirmation found, so nothing passes by absence.

if __name__ == "__main__":
    unittest.main()
