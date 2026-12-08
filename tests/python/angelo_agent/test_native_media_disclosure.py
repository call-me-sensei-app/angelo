# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every paid media confirmation states a known price and names who receives the images (``media_disclosure``).

Codex r2 MUST 5 on the 2.2.0 flow-video head (de32ad03df3): a 2K Gemini image (a $0.101 estimate) showed no amount in
Studio's dialog or on the agent's card; a native fal Hunyuan 3D on a personal account said "this API account" and
"Upload 1 image reference" before putting the image on fal's unlisted storage; a Flow rounded a $0.0047 step to
"≈ $0.00"; and Flow's Details called a video step's frames references. The cases here fail on 0f719f95c2e and pass
with the fix, and each media kind (image, 3D, video) and route (inline, the provider's file storage, fal's storage)
has its own case. No Blender: the real modules run with English text.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
# Only modules 0f719f95c2e has too, so on it each case fails on its own assertion (media_disclosure is new: ``md``).
from angelo_agent import dialog_disclosure, flow_approvals, flow_graph, flow_prices, studio_approvals  # noqa: E402
from angelo_agent.provider_registry import GENAI, SPECS  # noqa: E402


class _Lazy:
    def __getattr__(self, name):
        from angelo_agent import media_disclosure
        return getattr(media_disclosure, name)


md = _Lazy()


def text(found):
    return " ".join(sentence for sentence, _icon in found)


def model(mode, model_id, account="Production", team=False):
    return {"mode": mode, "id": model_id, "name": model_id, "account": account, "team": team}


class ReportedCases(unittest.TestCase):
    def test_a_2k_gemini_image_shows_its_price_in_studio_and_on_the_agent_card(self):
        chosen = model("gemini_images_api", "gemini-3.1-flash-image")
        price, line = md.image_price(chosen, {"resolution": "2K", "aspect": "1:1", "references": []})
        self.assertAlmostEqual(price, 0.101)
        dialog = text(md.confirmation(chosen, "IMAGE", 0, line))
        self.assertIn("≈ $0.10 per generation", dialog)
        self.assertIn("Google Gemini", dialog)
        from angelo_agent import studio_agent_3d
        note = studio_agent_3d.image_price_note(chosen, {"resolution": "2K"}, [])
        self.assertEqual(note, " · ≈ $0.10")

    def test_a_native_fal_hunyuan_3d_names_fal_and_its_storage(self):
        chosen = model("fal_api", "hunyuan-3d-3.6")
        dialog = text(md.confirmation(chosen, "3D", 1, "≈ $1.40 per generation"))
        self.assertIn("Billed to this fal account by fal", dialog)
        self.assertIn("Uploads 1 image to fal (an unlisted link).", dialog)
        self.assertNotIn("this API account", dialog)
        self.assertNotIn("Upload 1 image reference", dialog)

    def test_the_agent_card_names_the_provider_and_its_storage(self):
        args = {"connection_id": "c1", "model": "hunyuan-3d-3.6", "prompt": "", "references": [{"path": "a.png"}]}
        card = studio_approvals.message("angelo_studio_generate", args, "Production · Hunyuan 3D · API billing · ≈ $1.40")
        self.assertIn("Uploads 1 image to fal (an unlisted link).", card["body"])
        self.assertIn("Billed to this fal account by fal", card["warning"])
        self.assertNotIn("this API account", card["warning"])
        team = studio_approvals.message("angelo_studio_generate", args, "Studio · Hunyuan 3D · Angelo team · ≈ $1.40")
        self.assertIn("Uses your team's fal key through Angelo.", team["warning"])

    def test_a_sub_cent_flow_step_keeps_its_price(self):
        line = {"node": "Cheap", "action": "GENERATE", "count": 1, "review": False, "price_each": 0.0047}
        selection = flow_graph.select({"lines": [line]}, {"nodes": [{"id": "Cheap"}], "links": []})
        self.assertAlmostEqual(selection["total"], 0.0047)
        shown = flow_approvals.price_text(selection["total"], 0)
        self.assertIn("$0.0047", shown)
        self.assertNotIn("$0.00 ", shown + " ")
        self.assertIn("$0.0047", flow_prices.describe(0.0047, 0))
        self.assertEqual(flow_approvals.step_cost(line), "≈ $0.0047")

    def test_flow_details_name_frames_and_who_receives_them(self):
        from angelo_agent import flow_chat
        line = {"node": "Shot", "type": "GENERATE_VIDEO", "model": "veo-3.1-fast",
                "approval": {"model": "veo-3.1-fast", "options": {}, "prompt": "a cat",
                             "references": [["asset", "a"], ["asset", "b"]]}}
        details = flow_chat.detail_text(line)
        self.assertIn("2 frames", details)
        self.assertNotIn("references", details)
        self.assertIn("Uploads 2 images to fal (unlisted links).", details)


class EachKindAndRoute(unittest.TestCase):
    def test_every_generation_provider_has_a_known_route(self):
        providers = {spec["provider"] for spec in SPECS.values() if spec["group"] == GENAI and not spec.get("personal")}
        self.assertTrue(providers)
        self.assertEqual(providers - set(md.ROUTES), set())

    def test_every_model_id_belongs_to_one_provider(self):
        from angelo_agent.provider_registry import PROVIDER_NAMES
        counts = {}
        for mode, spec in SPECS.items():
            if spec["group"] != GENAI or spec.get("personal"):
                continue
            for entry in spec.get("models", ()):
                counts.setdefault(entry["id"], []).append(mode)
        for mode, spec in SPECS.items():
            if spec["group"] != GENAI or spec.get("personal"):
                continue
            provider = PROVIDER_NAMES[spec["provider"]]
            for entry in spec.get("models", ()):
                with self.subTest(mode=mode, model=entry["id"]):
                    account = f"Acct · {entry['name']} · {provider} · API billing"
                    self.assertEqual(md.mode_of(entry["id"], account), mode)
                    if len(counts[entry["id"]]) == 1:
                        self.assertEqual(md.mode_of(entry["id"]), mode)
                    else:
                        self.assertIsNone(md.mode_of(entry["id"]))
                        self.assertEqual(md.mode_of(entry["id"], mode=mode), mode)
        # Adversarial account name containing another provider's name in a later segment (index >= 2)
        # still resolves to the real trailing provider (fails on base's set(parts[2:]) scan).
        self.assertEqual(md.mode_of("meshy-7.1", "My · Work · Meshy · Meshy 7.1 · fal · API billing"), "fal_api")
        self.assertEqual(md.mode_of("meshy-7.1", "My · Work · fal · Meshy 7.1 · Meshy · API billing"), "meshy_api")
        self.assertEqual(flow_approvals.step_transfer({"model": "meshy-7.1",
                                                       "approval": {"references": [["asset", "a"]]}}),
                         ["Sends 1 image to this API account's provider."])

    def test_image_inline_names_the_provider(self):
        for mode, name in (("openai_images_api", "OpenAI"), ("gemini_images_api", "Google Gemini"),
                           ("seedream_api", "BytePlus")):
            with self.subTest(mode=mode):
                found = text(md.lines(mode, "IMAGE", False, 2))
                self.assertIn(f"Sends 2 images to {name} inside the request", found)
                self.assertIn(f"Billed to this {name} account by {name}", found)

    def test_3d_routes(self):
        self.assertIn("Uploads 1 image to Tripo's file storage.", text(md.lines("tripo_api", "3D", False, 1)))
        self.assertIn("Sends 1 image to Meshy inside the request", text(md.lines("meshy_api", "3D", False, 1)))
        self.assertIn("Uploads 1 image to fal (an unlisted link).", text(md.lines("fal_api", "3D", False, 1)))

    def test_video_routes_and_stop(self):
        fal = text(md.lines("fal_api", "VIDEO", False, 2, 1))
        self.assertIn("Uploads 2 images to fal (unlisted links).", fal)
        self.assertIn("Uploads the reference video to fal", fal)
        self.assertIn("Stop asks fal to cancel", fal)
        byteplus = text(md.lines("seedream_api", "VIDEO", True, 1))
        self.assertIn("Uses your team's BytePlus key through Angelo.", byteplus)
        self.assertIn("Sends 1 image to BytePlus inside the request", byteplus)
        self.assertNotIn("fal", byteplus)

    def test_a_team_mode_resolves_to_its_provider(self):
        self.assertEqual(md.provider("fal_team"), "FAL")
        self.assertIn("Uses your team's fal key", md.billing("fal_team", True))

    def test_no_images_no_transfer_sentence(self):
        self.assertEqual(md.transfer("fal_api", 0), [])

    def test_unknown_prices_say_so(self):
        self.assertIn("Price unknown", md.price_line("openai_images_api", "gpt-image-2.5-flare", None))
        self.assertEqual(flow_approvals.price_text(0, 1), "price unknown")


class Amounts(unittest.TestCase):
    def test_cents_and_sub_cents(self):
        for usd, shown in ((0.101, "0.10"), (1.4, "1.40"), (0.0047, "0.0047"), (0.004, "0.004"), (0.00001, "0.00001"),
                           (0.0, "0.00"), (0.005, "0.01")):
            with self.subTest(usd=usd):
                self.assertEqual(md.amount(usd), shown)

    def test_no_price_formatter_rounds_a_positive_estimate_to_zero(self):
        # Every confirmation's dollar figure goes through media_disclosure.amount, never a bare two-place format.
        for name in ("flow_approvals.py", "flow_chat.py", "flow_ui.py", "flow_prices.py", "studio_3d_price.py",
                     "studio_video_ui.py", "studio_agent_3d.py", "studio_agent_video.py", "studio_ops.py"):
            with self.subTest(module=name):
                source = (ADDON / name).read_text(encoding="utf-8")
                for bad in (":.2f}\"", "%.2f\" % usd", "{total:.2f}", "{each * line['count']:.2f}"):
                    self.assertNotIn(bad, source)


class WiredEverywhere(unittest.TestCase):
    def calls(self, module, function):
        tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
        bodies = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == function]
        return {ast.unparse(call.func) for body in bodies for call in ast.walk(body) if isinstance(call, ast.Call)}

    def test_each_confirmation_reads_its_sentences_from_media_disclosure(self):
        self.assertIn("media_disclosure.confirmation", self.calls("studio_ops", "draw"))
        self.assertIn("media_disclosure.confirmation", self.calls("studio_ops", "_draw_video"))
        self.assertIn("media_disclosure.image_price", self.calls("studio_ops", "invoke"))
        self.assertIn("media_disclosure.transfer", self.calls("studio_approvals", "message"))
        self.assertIn("media_disclosure.billing", self.calls("studio_approvals", "message"))
        self.assertIn("transfer", self.calls("flow_approvals", "step_transfer"))
        self.assertIn("step_transfer", self.calls("flow_approvals", "run_lines"))
        self.assertIn("step_transfer", self.calls("flow_ui", "invoke"))
        self.assertIn("transfer", self.calls("ai_render_card", "_compose"))
        self.assertIn("transfer", self.calls("photo_drop_card", "_make_row"))


class ConfirmStillFits(unittest.TestCase):
    """Codex r2 MUST 2: a dialog offered in a larger window isn't rebuilt when its window shrinks, and Return or
    Numpad Enter press its confirm all the same; ``execute`` checks the size the draw needed against the window now."""

    def context(self, height, width=1200):
        return SimpleNamespace(window=SimpleNamespace(screen=SimpleNamespace(
            areas=[SimpleNamespace(x=0, y=0, width=width, height=height)])))

    def test_a_shrunk_window_refuses_and_an_unshown_confirm_refuses(self):
        with mock.patch.object(dialog_disclosure, "_metrics", lambda: (20, 2, 5)):
            self.assertTrue(dialog_disclosure.still_fits(self.context(900), (420.0, 600.0)))
            self.assertFalse(dialog_disclosure.still_fits(self.context(500), (420.0, 600.0)))
            self.assertFalse(dialog_disclosure.still_fits(self.context(900, width=400), (420.0, 600.0)))
            for unshown in (False, None, True):
                self.assertFalse(dialog_disclosure.still_fits(self.context(900), unshown))

    def test_every_dialog_execute_rechecks_the_window(self):
        for module, count in (("studio_ops", 2), ("studio_workflow_ops", 2), ("flow_ui", 1), ("model_picker_ui", 1)):
            with self.subTest(module=module):
                source = (ADDON / (module + ".py")).read_text(encoding="utf-8")
                self.assertEqual(source.count("dialog_disclosure.still_fits(context,"), count)


if __name__ == "__main__":
    unittest.main()
