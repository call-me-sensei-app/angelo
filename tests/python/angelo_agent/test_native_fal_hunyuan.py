# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hunyuan 3D v3.6 through fal (``fal_3d``): text to 3D and image to 3D, bodies against fal's own schemas, refusals
before anything is sent, one submit each, the GLB, and the price everywhere a person or the agent decides to pay."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import fal_3d, fal_queue, fal_video, flow_prices, studio_3d_price, studio_agent_3d  # noqa: E402
from angelo_agent.provider_registry import model_kind  # noqa: E402
from angelo_agent.studio_agent import StudioAgent, capabilities  # noqa: E402
from angelo_agent.studio_controls import generation_options  # noqa: E402
from angelo_agent.studio_generation import StudioJobs, validate_generation  # noqa: E402
from angelo_agent.studio_http import GenerationError  # noqa: E402
REFUSED = (ValueError, GenerationError)
from angelo_agent.studio_state import StudioLibrary, model_options  # noqa: E402
from test_native_fal_3d import CONNECTION, GLB, KEY, REQUEST, binding  # noqa: E402
from test_native_fal_video import SCHEMAS, satisfies  # noqa: E402
from test_native_fal_video_jobs import PNG  # noqa: E402

MODEL = "hunyuan-3d-3.6"
TEXT, IMAGE = "hunyuan-3d/v3.6/text-to-3d", "hunyuan-3d/v3.6/image-to-3d"


class Fal:
    """fal's queue for one endpoint: uploads, ONE submit answered with this request's links, status, result, GLB."""

    def __init__(self, prefix):
        self.calls, self.prefix = [], prefix
        self.queued = f"https://queue.fal.run/{prefix}/requests/{REQUEST}"

    def __call__(self, url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None, timeout=None):
        self.calls.append((method or ("POST" if body is not None else "GET"), url, (headers or {}).get("Authorization"),
                           json.loads(body) if body and url.startswith("https://queue.fal.run/") else None))
        if url.startswith("https://rest.fal.ai/storage/upload/initiate"):
            return json.dumps({"upload_url": "https://storage.example/u?sig=1", "file_url": "https://v3b.fal.media/files/v.png"}).encode()
        if url.startswith("https://storage.example/"):
            return b""
        if url.endswith("/status"):
            return json.dumps({"status": "COMPLETED", "request_id": REQUEST}).encode()
        if url == self.queued:
            return json.dumps({"model_glb": {"url": "https://v3b.fal.media/files/out.glb"}}).encode()
        if url == "https://v3b.fal.media/files/out.glb":
            return GLB
        if url in (f"https://queue.fal.run/{TEXT}", f"https://queue.fal.run/{IMAGE}"):
            return json.dumps({"request_id": REQUEST, "status": "IN_QUEUE", "status_url": self.queued + "/status",
                               "response_url": self.queued, "cancel_url": self.queued + "/cancel"}).encode()
        raise AssertionError("unexpected request " + url)


def wait(jobs):
    deadline = time.monotonic() + CAP_S
    while jobs.active and time.monotonic() < deadline:
        jobs.pump()
        time.sleep(0.01)
    jobs.pump()


class TableTests(unittest.TestCase):
    def test_hunyuan_is_a_3d_model_of_the_fal_connection_and_its_team_route(self):
        self.assertEqual((model_kind("fal_api", MODEL), model_kind("fal_team", MODEL)), ("3D", "3D"))
        self.assertIn(MODEL, [m["id"] for m in model_options("3D", [], {}) if m["mode"] == "fal_api"])
        self.assertNotIn(MODEL, [m["id"] for m in model_options("VIDEO", [], {})])
        self.assertEqual(fal_3d.ENDPOINTS & {TEXT, IMAGE}, {TEXT, IMAGE})

    def test_every_body_for_every_offered_setting_satisfies_fals_schema(self):
        controls = capabilities("fal_api", MODEL)
        low, high = controls["polycount"]["minimum"], controls["polycount"]["maximum"]
        for images in (0, 1):
            for texture in controls["texture"]:
                for polycount in (low, 10000, high):
                    with self.subTest(images=images, texture=texture, polycount=polycount):
                        endpoint, body = fal_3d.request(MODEL, {"polycount": polycount, "texture": texture},
                                                        ["https://v3b.fal.media/v.png"] * images, "A wooden chest")
                        self.assertEqual(endpoint, IMAGE if images else TEXT)
                        schema = SCHEMAS[endpoint]
                        self.assertFalse(set(schema["required"]) - set(body))
                        for key, value in body.items():
                            self.assertTrue(satisfies(value, schema["properties"][key]), key)
                        self.assertEqual(body["face_count"], polycount)
                        self.assertEqual(body["generate_type"], "Normal" if texture else "Geometry")
                        self.assertEqual(body.get("enable_pbr", False), texture)   # "Textures & PBR".
                        self.assertEqual("prompt" in body, not images)   # The image endpoint takes no prompt.
                        self.assertIn(fal_queue.app_of(endpoint), ("hunyuan-3d/v3.6", endpoint))

    def test_controls_are_what_fal_documents(self):
        self.assertEqual(capabilities("fal_api", MODEL), {"polycount": {"minimum": 1000, "maximum": 2000000, "may_exceed": True},
                         "texture": [False, True], "references_min": 0, "references_max": 1})
        self.assertEqual(generation_options("fal_api", MODEL, {"texture": False})["texture"], False)
        with self.assertRaises(ValueError):
            generation_options("fal_api", MODEL, {"resolution": "4K"})

    def test_refusals_before_anything_is_sent(self):
        cases = (({}, [], ""), ({}, [], "   "), ({}, [], "x" * 1025), ({}, ["u", "u"], "two views"),
                 ({"polycount": 999}, [], "chest"), ({"polycount": 2000001}, ["u"], ""), ({"polycount": "many"}, [], "a"))
        for options, images, prompt in cases:
            with self.subTest(options=options, images=len(images), prompt=prompt[:8]), self.assertRaises(ValueError):
                validate_generation("fal_api", MODEL, prompt, options, images)
        validate_generation("fal_api", MODEL, "x" * 1024, {}, [])   # fal's maxLength, inclusive.

    def test_trellis_keeps_its_own_rules(self):   # Held out: the table change must not loosen TRELLIS.
        with self.assertRaises(ValueError):
            validate_generation("fal_api", "trellis-2", "a chair", {}, [])
        with self.assertRaises(ValueError):
            validate_generation("fal_api", "trellis-2", "", {"texture": False}, ["u"])
        self.assertEqual(fal_3d.request("trellis-2", {}, ["u"] * 3)[0], "fal-ai/trellis-2/multi")
        self.assertEqual(fal_queue.app_of("fal-ai/trellis-2/multi"), "fal-ai/trellis-2")


class PriceTests(unittest.TestCase):
    def test_list_prices_by_input_and_textures(self):
        for mode in ("fal_api", "fal_team"):
            self.assertEqual(flow_prices.estimate(mode, MODEL, {"texture": True}, 0), 2.00)
            self.assertEqual(flow_prices.estimate(mode, MODEL, {"texture": False}, 0), 0.80)
            self.assertEqual(flow_prices.estimate(mode, MODEL, {"texture": True}, 1), 1.40)
            self.assertEqual(flow_prices.estimate(mode, MODEL, {"texture": False}, 1), 0.60)
        self.assertIsNone(flow_prices.estimate("fal_api", MODEL, {}, 2))
        self.assertEqual(flow_prices.as_of("fal_api", MODEL), "2026-12-01")

    def test_studio_shows_the_price_before_generate(self):
        model = {"mode": "fal_api", "id": MODEL}
        state = {"kind": "3D", "texture": True, "references": [], "prompt": "A chest", "polycount": "10000"}
        self.assertEqual(studio_3d_price.short_price(state, model), "≈ $2.00")
        self.assertIn("≈ $2.00 per generation", studio_3d_price.price_line(state, model))
        image = dict(state, texture=False, references=[{"path": "front.png"}])
        self.assertEqual(studio_3d_price.short_price(image, model), "≈ $0.60")
        self.assertTrue(studio_3d_price.prompt_unused(image, model))
        self.assertFalse(studio_3d_price.prompt_unused(state, model))
        self.assertFalse(studio_3d_price.prompt_unused(dict(image, prompt=""), model))

    def test_other_3d_models_read_their_own_rows_or_unknown(self):   # Held out: Tripo, Meshy, a model with no row.
        state = {"kind": "3D", "texture": True, "references": [], "prompt": "A chest"}
        self.assertEqual(studio_3d_price.short_price(state, {"mode": "meshy_api", "id": "meshy-7"}), "≈ $0.60")
        self.assertEqual(studio_3d_price.short_price(dict(state, texture=False), {"mode": "tripo_api", "id": "P2-20260801"}), "≈ $1.00")
        unknown = {"mode": "fal_api", "id": "trellis-2"}
        self.assertEqual(studio_3d_price.short_price(dict(state, references=[{}, {}]), unknown), "")
        self.assertEqual(studio_3d_price.price_line(dict(state, references=[{}, {}]), unknown),
                         "Price unknown · confirmation before run")
        self.assertIsNone(studio_3d_price.estimate(dict(state, kind="IMAGE"), unknown))

    def test_the_agent_sees_prices_in_the_catalog_and_approval(self):
        found = studio_agent_3d.model_prices({"mode": "fal_api", "id": MODEL})
        self.assertEqual(found["usd_estimates"], {"text_textured": 2.00, "text_untextured": 0.80,
                                                  "one_image_textured": 1.40, "one_image_untextured": 0.60})
        self.assertEqual(studio_agent_3d.model_prices({"mode": "fal_api", "id": "trellis-2"})["usd_estimates"],
                         {"one_image_textured": 0.30})   # Only what TRELLIS takes: images, textured.
        self.assertEqual(studio_agent_3d.model_prices({"mode": "fal_api", "id": "seedance-2.0"}), {})
        choice = {"mode": "fal_api", "id": MODEL}
        self.assertEqual(studio_agent_3d.model_price_note(choice, {"texture": True}, []), " · ≈ $2.00")
        self.assertEqual(studio_agent_3d.model_price_note(choice, {"texture": True}, [{}, {}]), " · price unknown")


class JobTests(unittest.TestCase):
    def run_job(self, prompt, references, options, root):
        library = StudioLibrary(Path(root) / "lib")
        fal = Fal(IMAGE if references else TEXT)
        jobs = StudioJobs(library, fal)
        asset = library.add("3D", prompt, "Hunyuan 3D v3.6", CONNECTION, mode="fal_api", model_id=MODEL)
        with patch.object(fal_video, "POLL_SECONDS", 0):
            jobs.start(asset, binding(), options, references)
            wait(jobs)
        return library, library.assets[asset["id"]], fal

    def test_a_prompt_makes_one_text_submit_and_the_glb(self):
        with tempfile.TemporaryDirectory() as root:
            library, done, fal = self.run_job("A rustic treasure chest", [], {"polycount": 40000, "texture": True}, root)
            self.assertEqual((done["status"], done["files"]), ("ready", ["model.glb"]))
            self.assertEqual(library.checked_file(done, "model.glb").read_bytes(), GLB)
            submits = [(c[1], c[3]) for c in fal.calls if c[0] == "POST" and c[1].startswith("https://queue.fal.run/")]
            self.assertEqual(submits, [("https://queue.fal.run/" + TEXT, {"face_count": 40000, "generate_type": "Normal",
                                                                         "enable_pbr": True, "prompt": "A rustic treasure chest"})])
            for _verb, url, authorization, _body in fal.calls:
                admitted = url.startswith(("https://queue.fal.run/", "https://rest.fal.ai/"))
                self.assertEqual(authorization, "Key " + KEY if admitted else None, url)

    def test_an_image_makes_one_image_submit_without_the_prompt(self):
        with tempfile.TemporaryDirectory() as root:
            frame = Path(root) / "front.png"
            frame.write_bytes(PNG)
            _library, done, fal = self.run_job("ignored words", [{"path": str(frame), "name": "front"}],
                                               {"polycount": 5000, "texture": False}, root)
            self.assertEqual(done["status"], "ready")
            submits = [c[3] for c in fal.calls if c[0] == "POST" and c[1] == "https://queue.fal.run/" + IMAGE]
            self.assertEqual(submits, [{"face_count": 5000, "generate_type": "Geometry",
                                        "image_url": "https://v3b.fal.media/files/v.png"}])

    def test_a_refused_request_sends_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            _library, done, fal = self.run_job("", [], {"polycount": 10000, "texture": True}, root)
            self.assertEqual(done["status"], "failed")
            self.assertEqual(fal.calls, [])


class AgentTests(unittest.TestCase):
    def test_the_agent_makes_a_model_from_words_with_the_price_on_its_card_and_record(self):
        with tempfile.TemporaryDirectory() as root:
            library, fal = StudioLibrary(root), Fal(TEXT)
            jobs = StudioJobs(library, fal)
            entry = next(dict(m, connection=CONNECTION, ready=True, verified=True, account="fal")
                         for m in model_options("3D", [], {}) if m["id"] == MODEL)
            controller = type("C", (), {"turn_attachments": [], "state": {"messages": []}})()
            def no_enhancer(_args):
                raise ValueError("No enhancer in this test")
            agent = StudioAgent(library, jobs, lambda: [entry], lambda _i: binding(), controller, None, no_enhancer)
            args = {"connection_id": CONNECTION, "model": MODEL, "prompt": "A low stone well",
                    "options": {"polycount": 20000, "texture": False}}
            self.assertTrue(agent.usage_label("angelo_studio_generate", args).endswith(" · ≈ $0.80"))
            catalog = agent.execute("angelo_studio_catalog", {})
            listed = next(m for m in catalog["models"] if m["id"] == MODEL)
            self.assertEqual(listed["usd_estimates"]["text_untextured"], 0.80)
            self.assertIs(listed["controls"]["polycount"]["may_exceed"], True)   # What the agent itself receives.
            with patch.object(fal_video, "POLL_SECONDS", 0):
                pending = agent.execute("angelo_studio_generate", args)
                wait(jobs)
            asset = library.assets[pending.asset_id]
            self.assertEqual((asset["kind"], asset["status"], asset["price"]), ("3D", "ready", 0.80))



class ReviewR1Tests(unittest.TestCase):
    """Regressions for review r1 of 84c9adbf9f6 (each finding's class, with held-out models)."""

    def test_the_approval_card_says_when_a_3d_model_drops_the_prompt(self):   # M3: every 3D model, not only Hunyuan.
        from angelo_agent.studio_approvals import message
        dropped = "Only the image is sent: this model takes no prompt with an image."
        image = [{"source": "ASSET", "id": "a"}]
        for model in (MODEL, "trellis-2", "P2-20260801", "meshy-7"):   # Tripo and Meshy are held out.
            with self.subTest(model=model):
                body = message("angelo_studio_generate", {"connection_id": "c", "model": model, "prompt": "no handle",
                                                          "references": image})["body"]
                self.assertIn(dropped, body)
        for args in ({"model": MODEL, "prompt": "a chest", "references": []},
                     {"model": MODEL, "prompt": "  ", "references": image},
                     {"model": "gemini-3-pro-image", "prompt": "a chest", "references": image}):   # Images use it.
            with self.subTest(args=args):
                self.assertNotIn(dropped, message("angelo_studio_generate", dict(args, connection_id="c"))["body"])

    def test_a_refused_request_is_never_priced(self):   # M4: the model's own checks come first.
        trellis = {"mode": "fal_api", "id": "trellis-2"}
        hunyuan = {"mode": "fal_api", "id": MODEL}
        cases = ((trellis, {"prompt": "a chair", "references": []}),
                 (trellis, {"texture": False, "references": [{"path": "f.png"}]}),
                 (hunyuan, {"prompt": "x" * 1025, "references": []}),
                 (hunyuan, {"references": [{"path": "a"}, {"path": "b"}]}),
                 ({"mode": "meshy_api", "id": "meshy-7"}, {"prompt": "x" * 801, "references": []}))   # Held out.
        for model, state in cases:
            with self.subTest(model=model["id"], state=sorted(state)):
                state = dict({"kind": "3D", "texture": True, "prompt": "", "polycount": "10000"}, **state)
                self.assertIsNone(studio_3d_price.estimate(state, model))
                self.assertEqual(studio_3d_price.short_price(state, model), "")
                self.assertNotIn("$", studio_3d_price.price_line(state, model))

    def plan_of(self, mesh_fields, *, upstream_image=False):
        """The real planner over a Flow whose 3D step is ``mesh_fields``: (the step's state, its plan line)."""
        from angelo_agent.flow_graph import LibraryIndex, evaluate, plan
        from angelo_agent.flow_spec import normalize
        image, mesh = str(__import__("uuid").UUID(int=11)), str(__import__("uuid").UUID(int=12))

        def catalog(connection, model):
            if connection == image:
                return {"kind": "IMAGE", "ready": True, "name": "Image", "mode": "gemini_images_api", "references_max": 4}
            return {"kind": "3D", "ready": True, "name": model, "mode": "fal_api",
                    "references_max": capabilities("fal_api", model)["references_max"]}
        nodes = [{"id": "Mesh", "type": "GENERATE_3D", "fields": dict({"connection_id": mesh}, **mesh_fields)}]
        links = []
        if upstream_image:
            nodes.append({"id": "Picture", "type": "GENERATE_IMAGE", "fields": {
                "connection_id": image, "model": "gemini-3-pro-image", "prompt": "A wooden chair, front view"}})
            links.append({"from": "Picture", "to": "Mesh", "input": "reference"})
        flow = normalize({"nodes": nodes, "links": links})
        states = evaluate(flow, LibraryIndex({}), catalog=catalog)
        line = next(l for l in plan(flow, states, price=flow_prices.price)["lines"] if l["node"] == "Mesh")
        return states["Mesh"], line

    def test_a_flow_3d_step_the_model_refuses_is_blocked_not_priced(self):   # M4 in Flows, through the planner.
        cases = ({"model": MODEL, "prompt": "x" * 1025},                         # Over the model's prompt limit.
                 {"model": MODEL, "prompt": "a chest", "options": {"resolution": "4K"}},   # A control it lacks.
                 {"model": "trellis-2", "prompt": "a chair"})                      # TRELLIS needs an image.
        for fields in cases:
            with self.subTest(fields=sorted(fields)):
                state, line = self.plan_of(fields)
                self.assertEqual((state["state"], line["action"], line["count"]), ("BLOCKED", "BLOCKED", 0))
        state, line = self.plan_of({"model": MODEL, "prompt": "a chest"})
        self.assertEqual((line["action"], line["price_each"]), ("GENERATE", 2.00))

    def test_a_step_waiting_for_an_upstream_image_is_checked_before_it_waits(self):   # r2 M1.
        state, line = self.plan_of({"model": "trellis-2", "options": {"texture": False}}, upstream_image=True)
        self.assertEqual((state["state"], line["action"]), ("BLOCKED", "BLOCKED"))
        state, line = self.plan_of({"model": "trellis-2"}, upstream_image=True)   # Valid: waits, priced.
        self.assertEqual((state["state"], line["price_each"]), ("WAITING", 0.30))

    def test_the_shared_schema_admits_every_models_polygon_range(self):   # S1: the widest model's ceiling.
        from angelo_agent.studio_spec import validate_studio
        args = {"connection_id": CONNECTION, "model": MODEL, "prompt": "a chest", "options": {"polycount": 1750000}}
        self.assertEqual(validate_studio("angelo_studio_generate", args)["options"]["polycount"], 1750000)
        validate_generation("fal_api", MODEL, "a chest", {"polycount": 1750000}, [])
        with self.assertRaises(REFUSED):   # Each model still checks its own range.
            validate_generation("tripo_api", "P2-20260801", "a chest", {"polycount": 1750000}, [])

    def test_stop_while_a_reference_downloads_uploads_nothing(self):   # S2: read everything, then upload.
        from angelo_agent.studio_http import GenerationCancelled, StopSignal
        cancel, calls = StopSignal(), []

        def transport(url, body=None, headers=None, service=False, method=None, accept=(200, 201), limit=None, timeout=None):
            calls.append(url)
            if url == "https://example.org/front.png":
                cancel.set()   # The person presses Stop while the reference is still being fetched.
                return PNG
            raise AssertionError("nothing may reach fal after Stop: " + url)
        with tempfile.TemporaryDirectory() as root, self.assertRaises(GenerationCancelled):
            fal_video.generate_3d(binding(), MODEL, {"texture": True}, [{"url": "https://example.org/front.png"}],
                                  Path(root), lambda _e: None, cancel, transport)
        self.assertEqual(calls, ["https://example.org/front.png"])

    def test_stop_after_an_upload_says_nothing_was_submitted(self):   # r2: the message matches what happened.
        from angelo_agent.studio_http import GenerationCancelled, StopSignal
        cancel, fal = StopSignal(), Fal(IMAGE)

        def transport(url, **kwargs):
            answer = fal(url, **kwargs)
            if url.startswith("https://storage.example/"):
                cancel.set()   # Stop lands while the only image is uploading.
            return answer
        with tempfile.TemporaryDirectory() as root:
            frame = Path(root) / "front.png"
            frame.write_bytes(PNG)
            with self.assertRaises(GenerationCancelled) as stopped:
                fal_video.generate_3d(binding(), MODEL, {}, [{"path": str(frame), "name": "front"}], Path(root),
                                      lambda _e: None, cancel, transport)
        self.assertEqual(str(stopped.exception), "Stopped locally before submission")
        self.assertFalse([c for c in fal.calls if c[0] == "POST" and c[1].startswith("https://queue.fal.run/")])

    def test_resume_follows_only_a_request_made_for_the_records_model(self):   # S4: video records are held out.
        trellis = fal_queue.checked_handle("fal-ai/trellis-2", {
            "request_id": REQUEST, "status_url": f"https://queue.fal.run/fal-ai/trellis-2/requests/{REQUEST}/status",
            "response_url": f"https://queue.fal.run/fal-ai/trellis-2/requests/{REQUEST}",
            "cancel_url": f"https://queue.fal.run/fal-ai/trellis-2/requests/{REQUEST}/cancel"})
        self.assertEqual(fal_queue.handle_from(trellis.saved(), "trellis-2"), trellis)
        self.assertEqual(fal_queue.handle_from(trellis.saved()), trellis)   # A record without a model keeps resuming.
        for other in (MODEL, "seedance-2.0", "unknown-model"):
            with self.subTest(model=other), self.assertRaises(REFUSED):
                fal_queue.handle_from(trellis.saved(), other)

    def test_a_flow_total_is_dated_by_its_oldest_price_row(self):   # NIT: a sum is no fresher than its oldest row.
        lines = [{"model": MODEL, "price_each": 2.0}, {"model": "meshy-7", "price_each": 0.6}]
        self.assertEqual(flow_prices.prices_as_of(lines[:1]), "2026-12-01")
        self.assertEqual(flow_prices.prices_as_of(lines), flow_prices.AS_OF)
        self.assertEqual(flow_prices.prices_as_of([dict(lines[0], price_each=None)]), flow_prices.AS_OF)

    def test_a_webp_reference_is_refused_before_tripo_or_meshy_is_priced(self):   # r2 S1: known type, early.
        state = {"kind": "3D", "texture": True, "prompt": "", "polycount": "10000",
                 "references": [{"path": "f.webp", "mime": "image/webp"}]}
        for model in ({"mode": "tripo_api", "id": "P2-20260801"}, {"mode": "meshy_api", "id": "meshy-7"}):
            with self.subTest(model=model["id"]):
                self.assertEqual(studio_3d_price.short_price(state, model), "")
                self.assertIn("PNG or JPEG", studio_3d_price.price_line(state, model))
        self.assertEqual(studio_3d_price.short_price(state, {"mode": "fal_api", "id": MODEL}), "≈ $1.40")   # fal takes WebP.

    def test_a_crash_while_reading_references_reads_as_nothing_sent(self):   # r2 S2: "uploading" is saved first.
        from angelo_agent.studio_http import StopSignal
        events = []

        def transport(url, **_kwargs):
            self.assertEqual([e.get("status") for e in events], ["uploading"])   # Saved before the read starts.
            raise OSError("the app closed")
        with tempfile.TemporaryDirectory() as root, self.assertRaises(OSError):
            fal_video.generate_3d(binding(), MODEL, {}, [{"url": "https://example.org/front.png"}], Path(root),
                                  events.append, StopSignal(), transport)

    def test_resume_never_writes_a_jobs_saved_state(self):   # r3 M1: the job's owner alone writes it.
        from angelo_agent import video_resume
        trellis = fal_queue.checked_handle("fal-ai/trellis-2", {
            "request_id": REQUEST, "status_url": f"https://queue.fal.run/fal-ai/trellis-2/requests/{REQUEST}/status",
            "response_url": f"https://queue.fal.run/fal-ai/trellis-2/requests/{REQUEST}",
            "cancel_url": f"https://queue.fal.run/fal-ai/trellis-2/requests/{REQUEST}/cancel"})
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(root)
            for status, saved in (("queued", {"status": "queued", "fal": trellis.saved()}),   # Refused: another model's.
                                  ("uploading", {"status": "uploading"})):                    # Another Angelo's upload.
                with self.subTest(status=status):
                    asset = library.add("3D", "a chest", "Hunyuan 3D v3.6", CONNECTION, mode="fal_api", model_id=MODEL)
                    path = library.result_directory(asset["id"]) / "job-state.json"
                    path.write_text(json.dumps(saved))
                    before = path.read_bytes()
                    library.update(dict(asset, status=status, **({"fal": trellis.saved()} if "fal" in saved else {})))
                    video_resume._next_resume.clear()
                    video_resume.tick(library, StudioJobs(library, Fal(TEXT)), lambda _i: binding(), lambda *a: False)
                    self.assertIn(library.assets[asset["id"]]["status"], {"failed", "stopped"})
                    self.assertEqual(path.read_bytes(), before)   # Untouched: its owner may be writing it.

    def test_a_text_job_never_reports_uploading(self):   # r3 NIT: nothing to upload.
        events, fal = [], Fal(TEXT)
        with tempfile.TemporaryDirectory() as root, patch.object(fal_video, "POLL_SECONDS", 0):
            fal_video.generate_3d(binding(), MODEL, {}, [], Path(root), events.append,
                                  __import__("angelo_agent.studio_http", fromlist=["StopSignal"]).StopSignal(), fal,
                                  prompt="a chest")
        self.assertNotIn("uploading", [e.get("status") for e in events])



class AuditTests(unittest.TestCase):
    """The maintainer's audit of cb0d74c21a1 (#310)."""

    def test_a_stopped_request_stays_stopped_after_a_reload_and_is_never_resumed(self):
        from angelo_agent import video_resume
        handle = fal_queue.checked_handle(TEXT, {
            "request_id": REQUEST, "status_url": f"https://queue.fal.run/{TEXT}/requests/{REQUEST}/status",
            "response_url": f"https://queue.fal.run/{TEXT}/requests/{REQUEST}",
            "cancel_url": f"https://queue.fal.run/{TEXT}/requests/{REQUEST}/cancel"})
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(root)
            asset = library.add("3D", "a chest", "Hunyuan 3D v3.6", CONNECTION, mode="fal_api", model_id=MODEL)
            path = library.result_directory(asset["id"]) / "job-state.json"
            path.write_text(json.dumps({"status": "queued", "fal": handle.saved(), "task_id": REQUEST}))
            library = StudioLibrary(root)   # Paused: its saved request read back.
            self.assertEqual(library.assets[asset["id"]]["status"], "queued")
            video_resume.stop_following(library, library.assets[asset["id"]])   # The person's Stop.
            before = path.read_bytes()
            reloaded = StudioLibrary(root)
            self.assertEqual(reloaded.assets[asset["id"]]["status"], "stopped")
            jobs = StudioJobs(reloaded, Fal(TEXT))
            with patch.object(jobs, "resume", side_effect=AssertionError("a stopped request was resumed")):
                video_resume._next_resume.clear()
                video_resume.tick(reloaded, jobs, lambda _i: binding(), lambda *a: False)
            self.assertEqual(reloaded.assets[asset["id"]]["status"], "stopped")
            self.assertEqual(path.read_bytes(), before)   # The worker's state file is never written here.

    def test_the_stop_belongs_to_its_request_only(self):   # Held out: another request's saved state still applies.
        from angelo_agent.studio_state import stopped_here
        record = {"stopped_request": REQUEST}
        self.assertTrue(stopped_here(record, {"fal": {"request_id": REQUEST}}))
        self.assertFalse(stopped_here(record, {"fal": {"request_id": "another-request"}}))
        self.assertFalse(stopped_here({}, {"fal": {"request_id": REQUEST}}))
        self.assertTrue(stopped_here({"stopped_request": "task-1"}, {"byteplus_task": "task-1"}))   # Video on BytePlus.

    def test_a_paused_fal_3d_job_offers_the_local_stop(self):   # Source-level: the menu's condition (bpy-free test).
        source = (ROOT / "scripts/addons_core/angelo_agent/studio_asset_ops.py").read_text()
        self.assertIn('elif provider in cancelable and followed and asset["status"] in RESUMABLE:', source)
        self.assertIn('PROVIDER_NAMES["FAL"]', source)
        self.assertIn('PROVIDER_NAMES["ALIBABA"]', source)
        self.assertIn('PROVIDER_NAMES["HIGGSFIELD"]', source)


class PolygonCountTests(unittest.TestCase):
    """The live run's 93,857 triangles for 20,000 asked (text) vs exactly 20,000 (image): the request is the same."""

    def test_both_endpoints_get_the_count_under_fals_own_name_and_type(self):
        for images, endpoint in ((0, TEXT), (1, IMAGE)):
            with self.subTest(endpoint=endpoint):
                found, body = fal_3d.request(MODEL, {"polycount": 20000, "texture": True}, ["https://x/f.png"] * images,
                                             "A small wooden treasure chest")
                self.assertEqual(found, endpoint)
                schema = SCHEMAS[endpoint]["properties"]
                self.assertEqual((body["face_count"], schema["face_count"]["type"]), (20000, "integer"))
                self.assertIn("face_strict_mode", schema)   # fal's switch for an exact count; Angelo keeps its default.
                self.assertNotIn("face_strict_mode", body)
                self.assertTrue(set(body) <= set(schema), set(body) - set(schema))

    def test_a_target_count_is_said_where_the_person_and_the_agent_choose_it(self):
        self.assertIs(capabilities("fal_api", MODEL)["polycount"]["may_exceed"], True)
        for prose in capabilities("fal_api", MODEL)["polycount"].values():   # Shown raw in activity details: no prose.
            self.assertNotIsInstance(prose, str)
        self.assertIn("target", studio_3d_price.count_note({"mode": "fal_api", "id": MODEL}))
        for other in ({"mode": "fal_api", "id": "trellis-2"}, {"mode": "tripo_api", "id": "P2-20260801"}, None):
            with self.subTest(model=other):
                self.assertEqual(studio_3d_price.count_note(other), "")


class ReviewR4Tests(unittest.TestCase):
    """Review r4 of 975248a65fa: what the planner and chat quote must be what the run accepts."""

    def video_plan(self, fields, *, frames=0):
        from angelo_agent.flow_graph import LibraryIndex, evaluate, plan
        from angelo_agent.flow_spec import normalize
        uid = __import__("uuid").UUID
        image, video = str(uid(int=21)), str(uid(int=22))

        def catalog(connection, model):
            if connection == image:
                return {"kind": "IMAGE", "ready": True, "name": "Image", "mode": "gemini_images_api", "references_max": 4}
            return {"kind": "VIDEO", "ready": True, "name": model, "mode": "fal_api", "references_max": 2}
        nodes = [{"id": "Clip", "type": "GENERATE_VIDEO", "fields": dict({"connection_id": video}, **fields)}]
        links = []
        for index in range(frames):
            nodes.append({"id": f"Frame{index}", "type": "GENERATE_IMAGE", "fields": {
                "connection_id": image, "model": "gemini-3-pro-image", "prompt": "A red ball on a table"}})
            links.append({"from": f"Frame{index}", "to": "Clip", "input": "frames"})
        flow = normalize({"nodes": nodes, "links": links})
        states = evaluate(flow, LibraryIndex({}), catalog=catalog)
        line = next(l for l in plan(flow, states, price=flow_prices.price)["lines"] if l["node"] == "Clip")
        return states["Clip"], line

    def test_a_video_step_with_a_control_video_models_lack_is_blocked_before_approval(self):   # r4 MUST.
        state, line = self.video_plan({"model": "veo-3.1", "prompt": "The ball rolls", "options": {"polycount": 1750000}},
                                      frames=1)
        self.assertEqual((state["state"], line["action"]), ("BLOCKED", "BLOCKED"))
        state, line = self.video_plan({"model": "veo-3.1", "prompt": "The ball rolls"}, frames=1)   # Valid: runs.
        self.assertNotEqual(state["state"], "BLOCKED")

    def test_a_video_model_that_needs_a_prompt_with_a_frame_is_blocked_without_one(self):   # Held out: r2's Veo case.
        state, _line = self.video_plan({"model": "veo-3.1"}, frames=1)
        self.assertEqual(state["state"], "BLOCKED")
        state, _line = self.video_plan({"model": "kling-o3-pro"}, frames=1)   # Kling takes a frame alone.
        self.assertNotEqual(state["state"], "BLOCKED")

    def test_a_library_webp_carries_its_type_so_tripo_refuses_it_before_a_price(self):   # r4 SHOULD (chat).
        with tempfile.TemporaryDirectory() as root:
            library = StudioLibrary(root)
            image = library.add("IMAGE", "A chair", "Imported image", status="ready")
            (library.result_directory(image["id"]) / "image.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
            library.update(dict(image, files=["image.webp"], thumbnail="image.webp"))
            entry = next(dict(m, connection=CONNECTION, ready=True, verified=True, account="Tripo")
                         for m in model_options("3D", [], {}) if m["id"] == "P2-20260801")
            controller = type("C", (), {"turn_attachments": [], "state": {"messages": []}})()
            agent = StudioAgent(library, StudioJobs(library, Fal(TEXT)), lambda: [entry], lambda _i: binding(), controller,
                                None, None)
            reference = agent.reference({"source": "ASSET", "id": image["id"]})
            self.assertEqual(reference["mime"], "image/webp")
            args = {"connection_id": CONNECTION, "model": "P2-20260801", "prompt": "a chair",
                    "references": [{"source": "ASSET", "id": image["id"]}]}
            with self.assertRaises(REFUSED):
                agent.usage_label("angelo_studio_generate", args)

if __name__ == "__main__":
    unittest.main()
