# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2.2.0 final audit (billing correctness), as pure rules. No Blender.

* **Every line names the job's own provider.** A queued media job's labels (``studio_state.job_provider``), the Video
  tab's lines and the agent's card (``studio_video_ui.provider``, ``media_disclosure``) name the
  provider of the job's connection, personal or team, from the registry; before, every job that was not BytePlus's was
  called fal's, and a BytePlus frame was said to be "uploaded to fal". A record with no provider evidence names none.
* **Each chat view keeps its own Generation Flow choices, and Run binds what it drew, once.** Two views of one chat
  showed one card's selection, so a choice in one changed what the other view's Run ran; and Run read the live ticks,
  so a tick before the next draw ran a total never shown. ``flow_chat.choices(call, view)`` keeps a view's own; a draw
  that offers Run records them with its geometry (``painted``), and Run binds that record once (``bind_view``).
  Whether Run is offered at all (the whole card in view, uncovered, drawn whole) is ``disclosure_gate``'s.
* **Every Stop line says what that Stop does**, and deferred unknown prices read as unknown, never ≈ $0.00.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import flow_chat, studio_approvals, studio_state, studio_video_ui  # noqa: E402
from angelo_agent.provider_registry import GENAI, PROVIDER_NAMES, SPECS, model_kind  # noqa: E402
import test_native_flows as fixtures  # noqa: E402


def video_models():
    """(model, registry provider) for every video model the registry lists, from each spec's own provider."""
    return {(m["id"], SPECS[mode]["provider"]) for mode, spec in SPECS.items()
            if spec.get("group") == GENAI for m in spec.get("models", ()) if model_kind(mode, m["id"]) == "VIDEO"}


class Providers(unittest.TestCase):
    def test_every_media_mode_names_its_own_provider(self):
        media = [mode for mode, spec in SPECS.items() if spec.get("group") == GENAI]
        self.assertTrue(any(SPECS[mode].get("personal") for mode in media), "team modes are covered too")
        for mode in media:
            with self.subTest(mode=mode):
                self.assertEqual(studio_state.job_provider({"mode": mode}), PROVIDER_NAMES[SPECS[mode]["provider"]])
                self.assertEqual(studio_video_ui.provider({"mode": mode}), SPECS[mode]["provider"])

    def test_named_cases_and_evidence(self):
        for mode, name in (("tripo_api", "Tripo"), ("meshy_api", "Meshy"), ("openai_images_api", "OpenAI"),
                           ("gemini_images_api", "Google Gemini"), ("seedream_api", "BytePlus"), ("fal_api", "fal")):
            self.assertEqual(studio_state.job_provider({"mode": mode}), name, mode)
        self.assertEqual(studio_state.job_provider({"mode": "fal_api", "byteplus_task": "t"}), "BytePlus")
        self.assertEqual(studio_state.job_provider({"fal": {"request_id": "r"}}), "fal", "a saved fal request is fal's")
        self.assertEqual(studio_state.job_provider({}), "", "no evidence: no provider named, never fal by default")
        self.assertIsNone(studio_video_ui.provider(None))

    def test_the_status_line_names_it_or_no_one(self):
        self.assertIn("BytePlus", studio_state.card_status({"kind": "VIDEO", "status": "queued", "mode": "seedream_api"}))
        self.assertIn("Tripo", studio_state.card_status({"kind": "3D", "status": "submitting", "mode": "tripo_api"}))
        self.assertEqual(studio_state.card_status({"kind": "VIDEO", "status": "queued"}), "Queued")


class Recovery(unittest.TestCase):
    def test_a_lost_send_names_its_own_provider_or_none(self):
        from angelo_agent import video_resume as vr
        self.assertIn("fal dashboard", vr._notice({"kind": "VIDEO", "mode": "fal_api"}, vr.SUBMIT_LOST))
        self.assertIn("BytePlus console", vr._notice({"kind": "VIDEO", "mode": "seedream_team"}, vr.SUBMIT_LOST))
        for message in (vr.SUBMIT_LOST, vr.UPLOAD_LOST):
            said = vr._notice({"kind": "VIDEO"}, message)
            with self.subTest(message=message):
                self.assertNotIn("fal", said)
                self.assertNotIn("BytePlus", said)


class AgentCard(unittest.TestCase):
    """r1 MUST 1 and r2: the agent's card names the model's own provider and where its frames go
    (``media_disclosure``, win-signing-220), and says what the agent's own Stop does there."""

    def test_every_video_model_resolves_to_its_own_provider(self):
        from angelo_agent import media_disclosure
        models = video_models()
        self.assertEqual({provider for _, provider in models}, {"FAL", "BYTEPLUS", "ALIBABA", "HIGGSFIELD", "KLING"})
        for model, provider in models:
            with self.subTest(model=model):
                self.assertEqual(media_disclosure.provider(media_disclosure.mode_of(model)), provider)

    def test_a_video_card_says_where_frames_go_and_what_the_agents_stop_does(self):
        from angelo_agent import media_disclosure
        for provider, other, stop in (("FAL", "BytePlus", studio_approvals.AGENT_FAL_STOP),
                                      ("BYTEPLUS", "fal", studio_approvals.ONCE_SENT),
                                      ("ALIBABA", "fal", studio_approvals.ONCE_SENT),
                                      ("HIGGSFIELD", "fal", studio_approvals.ONCE_SENT),
                                      ("KLING", "fal", studio_approvals.ONCE_SENT)):
            model = sorted(m for m, p in video_models() if p == provider)[0]
            card = studio_approvals.message("angelo_studio_generate", {
                "connection_id": "c", "model": model, "prompt": "a cat", "frames": ["a"], "references": ["b"]},
                "Production · Model · " + PROVIDER_NAMES[provider] + " · API billing")
            with self.subTest(provider=provider):
                for text, _ in media_disclosure.transfer(media_disclosure.mode_of(model), 2):   # Frame and image.
                    self.assertIn(text, card["body"])
                self.assertIn(stop, card["warning"])
                self.assertNotIn(other, card["body"] + card["warning"])
                self.assertNotIn("Stop asks fal to cancel", card["warning"], "a chat turn's Stop asks fal nothing")

    def test_an_image_card_never_promises_a_cancel_it_cant_make(self):
        card = studio_approvals.message("angelo_studio_generate", {
            "connection_id": "c", "model": "gpt-image-2.5-flare", "prompt": "a cat", "references": ["b"]}, "Acct")
        self.assertIn(studio_approvals.ONCE_SENT, card["warning"])
        self.assertNotIn("fal", card["warning"])
        self.assertNotIn("only ends local monitoring", card["warning"])

    def test_the_tab_counts_a_reference_video_as_a_video(self):
        told = " ".join(text for text, _ in studio_video_ui.disclosure({"mode": "fal_api"}, 1, 1))
        self.assertIn("Uploads 1 image", told)
        self.assertIn("reference video", told)


def review():
    return SimpleNamespace(plan={"digest": "d"}, disclosure_token=object())


def call():
    return SimpleNamespace(id="call-1", name="angelo_flow_run", precondition=review(), approval=True)


GEOMETRY = (0, 600, 700, 1.0, "en_US")   # (scroll, width, height, scale, language) of the draw that offered Run.


class Views(unittest.TestCase):
    def test_each_view_keeps_its_own_choices(self):
        run, first, second = call(), {}, {}
        flow_chat.choices(run, first)["excluded"].add("node-a")
        flow_chat.choices(run, first)["stops"]["node-b"] = True
        self.assertEqual(flow_chat.choices(run, second), {"excluded": set(), "stops": {}})
        self.assertFalse(hasattr(run, "flow_selection"), "nothing chosen on the call until a Run")

    def test_run_binds_exactly_what_its_view_drew(self):
        run, first, second = call(), {}, {}
        flow_chat.choices(run, first)["excluded"].add("node-a")
        flow_chat.choices(run, second)["stops"]["node-c"] = True
        flow_chat.painted(run, second, GEOMETRY)
        self.assertIsNone(flow_chat.bind_view(run, second, GEOMETRY))
        self.assertEqual(run.flow_selection, {"excluded": set(), "stops": {"node-c": True}})
        flow_chat.choices(run, second)["stops"]["node-d"] = True   # A later click: the bound run is unchanged.
        self.assertEqual(run.flow_selection, {"excluded": set(), "stops": {"node-c": True}})

    def test_a_tick_after_the_draw_binds_nothing(self):
        run, view = call(), {}
        flow_chat.painted(run, view, GEOMETRY)
        flow_chat.choices(run, view)["excluded"].add("node-a")   # Before the next draw shows its total.
        self.assertEqual(flow_chat.bind_view(run, view, GEOMETRY), flow_chat.NOT_SHOWN)
        self.assertFalse(hasattr(run, "flow_selection"))

    def test_any_geometry_change_since_the_draw_binds_nothing(self):
        for index, changed in enumerate((240, 500, 400, 1.5, "de_DE")):
            run, view = call(), {}
            flow_chat.painted(run, view, GEOMETRY)
            with self.subTest(changed=index):
                now = GEOMETRY[:index] + (changed,) + GEOMETRY[index + 1:]
                self.assertEqual(flow_chat.bind_view(run, view, now), flow_chat.NOT_SHOWN)
                self.assertFalse(hasattr(run, "flow_selection"))

    def test_each_draw_binds_once_and_only_a_draw_that_offered_run(self):
        run, view = call(), {}
        self.assertEqual(flow_chat.bind_view(run, view, GEOMETRY), flow_chat.NOT_SHOWN, "never offered")
        flow_chat.painted(run, view, GEOMETRY)
        self.assertIsNone(flow_chat.bind_view(run, view, GEOMETRY))
        del run.flow_selection
        self.assertEqual(flow_chat.bind_view(run, view, GEOMETRY), flow_chat.NOT_SHOWN, "a second press, one draw")

    def test_another_plan_binds_nothing(self):
        run, view = call(), {}
        flow_chat.painted(run, view, GEOMETRY)
        run.precondition = review()   # Asked again: a new review with the same digest.
        self.assertEqual(flow_chat.bind_view(run, view, GEOMETRY), flow_chat.NOT_SHOWN)

    def test_a_digest_change_on_the_same_review_binds_nothing(self):
        run, view = call(), {}
        flow_chat.painted(run, view, GEOMETRY)
        run.precondition.plan["digest"] = "updated"
        self.assertEqual(flow_chat.bind_view(run, view, GEOMETRY), flow_chat.NOT_SHOWN)

    def test_without_a_view_the_calls_own(self):
        run = call()
        self.assertIs(flow_chat.choices(run), flow_chat.choices(run))
        self.assertIs(flow_chat.choices(run), run.flow_selection)


def flow_call():
    flow = fixtures.hero_flow()
    review = fixtures.FakeReview(flow, fixtures.plan(flow, fixtures.evaluate(
        flow, fixtures.LibraryIndex(fixtures.library()), catalog=fixtures.catalog)))
    return SimpleNamespace(id="call", name="angelo_flow_run", precondition=review, approval=True,
                           arguments={"flow": "Hero", "expected_revision": None, "scope": "ALL"}, usage_label="Fixture")


def drawn(run, view, width=900):
    ops, _ = flow_chat.approval_layout(run, 16, 900, width, fixtures.fake_wrap, 20, view=view)
    return ops


class CardText(unittest.TestCase):
    def test_the_refusal_is_said_under_run_in_that_view_only(self):
        run = flow_call()
        ops = drawn(run, {"flow_refused": {"call": flow_chat.NOT_SHOWN}})
        said = [op for op in ops if op[0] == "text" and "card changed or moved" in op[1]]
        run_row = next(op[1] for op in ops if op[0] == "hit" and op[2] in {"approve", "disabled"})
        self.assertTrue(said)
        self.assertLess(said[0][3], run_row[1], "below the Run row, outside the span the gate measures")
        self.assertFalse([op for op in drawn(run, {}) if op[0] == "text" and "card changed or moved" in op[1]])

    def test_each_view_draws_its_own_ticks(self):
        run, first, second = flow_call(), {}, {}
        node = next(line["node"] for line in run.precondition.plan["lines"] if line["action"] == "GENERATE")
        flow_chat.choices(run, first)["excluded"].add(node)
        totals = [[op[1] for op in drawn(run, view) if op[0] == "text" and op[1].startswith("Runs ")]
                  for view in (first, second)]
        self.assertNotEqual(totals[0], totals[1])


class StopAndTotals(unittest.TestCase):
    def test_unknown_deferred_prices_read_as_unknown(self):
        from angelo_agent.flow_approvals import later_text
        text = later_text({"later": [{"price_each": None, "count": 2, "node": "n"}], "later_total": 0.0,
                           "later_unknown": 1})
        self.assertIn("price unknown", text)
        self.assertNotIn("$0.00", text)

    def test_every_flow_stop_line_says_what_stop_does(self):
        """Rendered: the Flow approval's warning and the chat card's drawn lines."""
        from angelo_agent.flow_approvals import STOP, message
        run = flow_call()
        card = message("angelo_flow_run", {"flow": "Hero", "_review": run.precondition, "_choices": {}}, "Fixture")
        text = " ".join(op[1] for op in drawn(run, {}) if op[0] == "text")
        for said in (card["warning"], text):
            self.assertNotIn("only ends local monitoring", said)
            self.assertIn("asks fal to cancel", said)
        self.assertIn("may still finish, be billed", STOP)
        self.assertIn("a paused job included", STOP, "a paused job has no worker to ask fal (Codex r2)")
        self.assertNotIn("stops following", STOP, "fal's work is followed to its end after the cancel request")


if __name__ == "__main__":
    unittest.main()
