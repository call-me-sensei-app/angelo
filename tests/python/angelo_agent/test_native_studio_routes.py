# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A media job runs only on its binding's own provider: refused before anything is sent otherwise. No Blender.

Until 2.2.0's final audit the worker ran every VIDEO job whose binding was not BytePlus on fal's API, and every 3D
job not on fal through the image/3D path, whatever provider the binding named: a job bound to one provider could reach
another's API with that binding's key, or bill it. ``generative.ROUTES`` lists the (kind, provider) pairs each worker
runs; ``StudioJobs.start`` refuses any other pair before a worker starts. Covered here: every pair outside the table is
refused with nothing started, each pair in it reaches its own provider's worker, and the table runs every kind the
provider catalog offers (so no catalog model is left without a route).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (alibaba_video, byteplus_video, fal_video, generative, higgsfield_media,  # noqa: E402
                          kling_video, magnific_media, scenario_media, studio_generation)
from angelo_agent.generative import GenerationBinding  # noqa: E402
from angelo_agent.provider_registry import GENAI, SPECS, model_kind, service_mode  # noqa: E402
from angelo_agent.studio_generation import StudioJobs  # noqa: E402
from angelo_agent.studio_state import StudioLibrary  # noqa: E402

KINDS = ("IMAGE", "3D", "VIDEO")
MEDIA = sorted(mode for mode, spec in SPECS.items() if spec.get("group") == GENAI and spec.get("kind") in KINDS)
WORKERS = {("VIDEO", "model_studio_api"): "alibaba", ("VIDEO", "seedream_api"): "byteplus",
           ("VIDEO", "fal_api"): "fal_video", ("3D", "fal_api"): "fal_3d", ("IMAGE", "fal_api"): "fal_image",
           ("VIDEO", "higgsfield_api"): "higgsfield_video", ("IMAGE", "higgsfield_api"): "higgsfield_image",
           ("VIDEO", "kling_api"): "kling",
           ("IMAGE", "scenario_api"): "scenario", ("IMAGE", "magnific_api"): "magnific"}


def transport(*_args, **_kwargs):
    raise AssertionError("nothing is sent for a refused job")


class Routes(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.library = StudioLibrary(self.root.name)

    def job(self, kind, mode):
        binding = GenerationBinding("conn", mode, ("model",), True, "key")
        asset = self.library.add(kind, "A fox", "Model", "conn", mode=mode, model_id="model")
        return asset, binding

    def test_media_modes_are_read_from_the_registry(self):
        self.assertGreaterEqual(len(MEDIA), 8, MEDIA)   # Personal and team connections of every media provider.

    def test_a_job_off_its_providers_routes_is_refused_and_nothing_starts(self):
        for mode in MEDIA:
            for kind in KINDS:
                if (kind, service_mode(mode)) in generative.ROUTES:
                    continue
                with self.subTest(kind=kind, mode=mode):
                    jobs = StudioJobs(self.library, transport)
                    asset, binding = self.job(kind, mode)
                    with patch.object(StudioJobs, "_run", side_effect=AssertionError("a worker started")):
                        with self.assertRaisesRegex(ValueError, "isn't supported by that generation provider"):
                            jobs.start(asset, binding, {}, {} if kind == "VIDEO" else [])
                    self.assertEqual(jobs.active, {})
                    self.assertEqual(self.library.assets[asset["id"]]["status"], asset["status"])

    def test_each_route_reaches_its_own_providers_worker(self):
        reached = []
        workers = {"alibaba": (alibaba_video, "generate"), "byteplus": (byteplus_video, "generate"),
                   "fal_video": (fal_video, "generate"), "fal_3d": (fal_video, "generate_3d"),
                   "fal_image": (fal_video, "generate_image"), "higgsfield_video": (higgsfield_media, "generate_video"),
                   "higgsfield_image": (higgsfield_media, "generate_image"), "kling": (kling_video, "generate"),
                   "scenario": (scenario_media, "generate"), "magnific": (magnific_media, "generate"),
                   "generate": (studio_generation, "generate")}
        for kind, service in sorted(generative.ROUTES):
            with self.subTest(kind=kind, service=service):
                expected = WORKERS.get((kind, service), "generate")
                jobs = StudioJobs(self.library, transport)
                asset, binding = self.job(kind, service)
                calls = []
                with patch.object(StudioJobs, "_run", lambda _self, _asset, _binding, _saved, work: work(
                        "folder", lambda _event: None, None)):
                    patches = [patch.object(module, name, lambda *a, _w=worker, **k: calls.append(_w))
                               for worker, (module, name) in workers.items()]
                    for active in patches:
                        active.start()
                    try:
                        jobs.start(asset, binding, {}, {} if kind == "VIDEO" else [])
                    finally:
                        for active in patches:
                            active.stop()
                self.assertEqual(calls, [expected])
                reached.append(expected)
        self.assertEqual(set(reached), {"alibaba", "byteplus", "fal_video", "fal_3d", "fal_image",
                                        "higgsfield_video", "higgsfield_image", "kling", "scenario", "magnific", "generate"})

    def test_every_kind_the_catalog_offers_has_a_route(self):
        # Each media connection's own kind and every listed model's kind run on that connection's provider.
        for mode in MEDIA:
            spec = SPECS[mode]
            kinds = {spec["kind"]} | {model_kind(mode, model["id"]) for model in spec.get("models", ())}
            for kind in kinds:
                with self.subTest(mode=mode, kind=kind):
                    self.assertIn((kind, service_mode(mode)), generative.ROUTES)

    def test_every_model_offered_has_a_route_and_every_route_a_model(self):
        """Every model Media Studio, the agent and Flows can pick, with its kind, on every generation connection,
        personal and team (``studio_state.model_options`` offers exactly the registry's models of each connection,
        each model's own ``kind`` else its connection's), runs on a route ``generative.ROUTES`` admits. ROUTES is
        written by hand (orchestrator's review of 9187a5a43fb): a model added to the registry without a route fails
        here, as a route no model reaches does."""
        genai = sorted(mode for mode, spec in SPECS.items() if spec.get("group") == GENAI)
        self.assertEqual(genai, MEDIA, "every generation connection is a media connection")
        self.assertTrue([m for m in genai if SPECS[m].get("personal")] and [m for m in genai if not SPECS[m].get("personal")])
        pairs = {}
        for mode in genai:
            for model in SPECS[mode]["models"]:
                kind = model.get("kind", SPECS[mode]["kind"])   # As model_options reads it.
                self.assertEqual(kind, model_kind(mode, model["id"]), (mode, model["id"]))
                pairs.setdefault((kind, service_mode(mode)), set()).add(model["id"])
        self.assertEqual({pair: sorted(ids) for pair, ids in pairs.items() if pair not in generative.ROUTES}, {})
        self.assertEqual(generative.ROUTES - set(pairs), set(), "a route no offered model reaches")


if __name__ == "__main__":
    unittest.main()
