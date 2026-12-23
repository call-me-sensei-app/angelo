# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Meshy T3 Preview, provider key format hints/validation, Media Studio provider UI, and Magnific finish."""

import suite_isolation  # noqa: F401
import team_library_fixtures  # noqa: F401

import json
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from angelo_agent import (
    connection_form,
    dialog_disclosure,
    flow_prices,
    magnific_ops,
    magnific_run,
    provider_specs,
    studio_3d_price,
    studio_approvals,
    studio_controls,
    studio_generation,
    studio_provider_ui,
)
from angelo_agent.generative import GenerationBinding


def _png(width=4, height=4):
    raw = b"".join(b"\x00" + b"\x80\x80\x80\xff" * width for _ in range(height))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _glb():
    doc = json.dumps({"asset": {"version": "2.0"}}).encode("utf-8")
    pad = (4 - len(doc) % 4) % 4
    doc += b" " * pad
    total = 20 + len(doc)
    return b"glTF" + struct.pack("<III", 2, total, len(doc)) + b"JSON" + doc


PNG = _png()
GLB = _glb()


class MeshyT3Tests(unittest.TestCase):
    def test_meshy_t3_in_specs_controls_and_prices(self):
        models = {m["id"]: m for m in provider_specs.BASE_SPECS["meshy_api"]["models"]}
        self.assertIn("meshy-t3-preview", models)
        self.assertEqual(models["meshy-t3-preview"]["name"], "Meshy T3 Preview")

        caps = studio_controls.capabilities("meshy_api", "meshy-t3-preview")
        self.assertEqual(caps["polycount"], {"minimum": 100, "maximum": 15000})
        self.assertEqual(flow_prices.estimate("meshy_api", "meshy-t3-preview", {"texture": True}, 0), 0.40)
        self.assertEqual(flow_prices.estimate("meshy_api", "meshy-t3-preview", {"texture": False}, 0), 0.20)
        self.assertEqual(flow_prices.estimate("meshy_team", "meshy-t3-preview", {"texture": True}, 0), 0.40)
        self.assertIn("quad", studio_3d_price.count_note({"id": "meshy-t3-preview"}).lower())

    def test_meshy_t3_validation_bounds_and_no_two_stage_approval(self):
        studio_generation.validate_generation("meshy_api", "meshy-t3-preview", "A ceramic teapot", {"polycount": 15000}, [])
        studio_generation.validate_generation("meshy_team", "meshy-t3-preview", "A ceramic teapot", {"polycount": 100}, [])
        with self.assertRaises(studio_generation.GenerationError):
            studio_generation.validate_generation("meshy_api", "meshy-t3-preview", "A ceramic teapot", {"polycount": 15001}, [])
        msg = studio_approvals.message(
            "angelo_studio_generate",
            {"connection_id": "c1", "model": "meshy-t3-preview", "prompt": "Teapot", "options": {"texture": True}, "references": []},
            provider_mode="meshy_api", is_team=False,
        )
        self.assertNotIn("Two billable stages", msg["body"])

    def test_meshy_t3_text_and_image_are_single_call_quad_requests(self):
        calls = []

        def transport(url, body=None, headers=None, **kwargs):
            calls.append((url, json.loads(body.decode("utf-8")) if body else None))
            if body is not None:
                return json.dumps({"result": "task-t3-1"}).encode("utf-8")
            if url.endswith("/task-t3-1"):
                return json.dumps({
                    "status": "SUCCEEDED", "progress": 100,
                    "model_urls": {"glb": "https://assets.meshy.ai/model.glb"},
                }).encode("utf-8")
            return GLB

        binding = GenerationBinding("m1", "meshy_api", ("meshy-t3-preview",), True, "msy_secret_12345")
        with tempfile.TemporaryDirectory() as root:
            events = []
            res = studio_generation.generate(
                binding, "meshy-t3-preview", "Low-poly lantern", {"polycount": 7500, "texture": True},
                [], Path(root), events.append, threading.Event(), transport=transport, poll_interval=0,
            )
            self.assertEqual(res["status"], "ready")
            self.assertEqual(res["files"], ["model.glb"])
            posts = [entry for entry in calls if entry[1] is not None]
            self.assertEqual(len(posts), 1, "Meshy T3 must not trigger a legacy second refine stage")
            url, payload = posts[0]
            self.assertTrue(url.endswith("/openapi/v2/text-to-3d"))
            self.assertEqual(payload["ai_model"], "meshy-t3-preview")
            self.assertEqual(payload["topology"], "quad")
            self.assertEqual(payload["target_polycount"], 7500)
            self.assertTrue(payload["should_texture"])
            self.assertTrue(payload["enable_pbr"])
            self.assertEqual(payload["texture_model"], "meshy-7")
            self.assertNotIn("mode", payload)
            self.assertNotIn("should_remesh", payload)

        # Image-to-3D single call
        calls.clear()
        with tempfile.TemporaryDirectory() as root:
            ref = Path(root) / "ref.png"
            ref.write_bytes(PNG)
            res = studio_generation.generate(
                binding, "meshy-t3-preview", "", {"polycount": 5000, "texture": False},
                [{"path": str(ref), "mime": "image/png"}], Path(root), lambda _e: None, threading.Event(),
                transport=transport, poll_interval=0,
            )
            self.assertEqual(res["status"], "ready")
            posts = [entry for entry in calls if entry[1] is not None]
            self.assertEqual(len(posts), 1)
            url, payload = posts[0]
            self.assertTrue(url.endswith("/openapi/v1/image-to-3d"))
            self.assertEqual(payload["topology"], "quad")
            self.assertFalse(payload["should_texture"])
            self.assertFalse(payload["enable_pbr"])
            self.assertNotIn("should_remesh", payload)
            self.assertTrue(payload["image_url"].startswith("data:image/png;base64,"))


class ConnectionFormKeyFormatTests(unittest.TestCase):
    def test_placeholders_hints_and_format_validation(self):
        self.assertIn("Key ID", connection_form.key_label("higgsfield_api"))
        self.assertIn("Key secret", connection_form.secret_label("higgsfield_api"))
        self.assertIn("API key", connection_form.key_label("scenario_api"))
        self.assertIn("API secret", connection_form.secret_label("scenario_api"))
        self.assertIn("Key ID", connection_form.key_placeholder("higgsfield_api"))
        self.assertIn("Key secret", connection_form.secret_placeholder("higgsfield_api"))
        self.assertIn("Scenario API key", connection_form.key_placeholder("scenario_api"))
        self.assertIn("Scenario API secret", connection_form.secret_placeholder("scenario_api"))
        self.assertIn("Freepik", connection_form.key_placeholder("magnific_api"))
        self.assertIn("Kling", connection_form.key_placeholder("kling_api"))
        self.assertTrue(connection_form.key_hint("higgsfield_api"))
        self.assertTrue(connection_form.key_hint("kling_api"))
        self.assertTrue(connection_form.key_hint("scenario_api"))
        self.assertTrue(connection_form.key_hint("magnific_api"))

        # Combining separate fields AND legacy single-field key:secret paste both work.
        self.assertEqual(connection_form.combine_credential("scenario_api", "api_1", "sec_2"), "api_1:sec_2")
        self.assertEqual(connection_form.combine_credential("scenario_api", "api_1:sec_2", ""), "api_1:sec_2")
        self.assertEqual(connection_form.combine_credential("higgsfield_api", "kid_1", "ksec_2"), "kid_1:ksec_2")
        self.assertEqual(connection_form.combine_credential("higgsfield_api", "kid_1:ksec_2", ""), "kid_1:ksec_2")
        self.assertEqual(connection_form.combine_credential("magnific_api", "mk_1", "ignored"), "mk_1")

        self.assertEqual(connection_form.validate_key_format("higgsfield_api", "kid_1:ksec_2"), "kid_1:ksec_2")
        self.assertEqual(connection_form.validate_key_format("scenario_api", "api_1:sec_2"), "api_1:sec_2")
        for bad in ("no-colon-here", ":missing-id", "missing-secret:", "id:has space"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    connection_form.validate_key_format("higgsfield_api", bad)
                with self.assertRaises(ValueError):
                    connection_form.validate_key_format("scenario_api", bad)

    def test_sheet_check_status_accepts_deferred_configured_providers_and_punctuates_errors(self):
        from types import SimpleNamespace
        from angelo_agent.api_connections import CheckResult
        for mode in ("magnific_api", "scenario_api", "higgsfield_api", "kling_api", "model_studio_api", "seedream_api"):
            rec = {"id": "c1", "mode": mode, "name": "Demo"}
            res = CheckResult("configured", "Key configured · verification deferred until first generation", models=[{"id": "m"}])
            fake_ui = SimpleNamespace(
                connection_ready=lambda _r: False,
                connection_status=lambda _r, msg=res.message: msg,
                shown=lambda v: str(v),
                _api_connections=SimpleNamespace(results={"c1": res}),
                _memory_keys={"c1": "secret-val"},
            )
            action, status = connection_form.sheet_check_status(rec, fake_ui, running=False)
            self.assertEqual(action, "close", f"{mode} configured state must succeed and close, not error")
            self.assertEqual(status[0], "success")
            self.assertEqual(status[1], "Key saved")
            self.assertIn("deferred", status[2])

        # Rejected API key still shows coral error with proper sentence punctuation before Paste hint.
        rec_err = {"id": "c2", "mode": "tripo_api", "name": "Tripo"}
        err_ui = SimpleNamespace(
            connection_ready=lambda _r: False,
            connection_status=lambda _r: "API key was rejected",
            shown=lambda v: str(v),
            _api_connections=SimpleNamespace(results={"c2": CheckResult("error", "API key was rejected")}),
            _memory_keys={"c2": "bad"},
        )
        action, status = connection_form.sheet_check_status(rec_err, err_ui, running=False)
        self.assertEqual(action, "error_key")
        self.assertEqual(status[0], "error")
        self.assertIn("API key was rejected. Paste a new key", status[2])


class StudioProviderUITests(unittest.TestCase):
    def _state(self, **extra):
        base = {"kind": "IMAGE", "aspect": "16:9", "resolution": "2K", "quality": "auto", "background": "auto",
                "size": "", "polycount": "10000", "texture": True, "prompt": "", "references": [], "notice": "",
                **studio_provider_ui.defaults()}
        base.update(extra)
        return base

    def test_prompt_optional_and_option_collection_for_all_new_providers(self):
        mg = {"mode": "magnific_api", "id": "magnific-upscale-creative"}
        self.assertTrue(studio_provider_ui.prompt_optional(self._state(references=[{"path": "a.png"}]), mg))
        self.assertFalse(studio_provider_ui.prompt_optional(self._state(references=[]), mg))
        self.assertFalse(studio_provider_ui.prompt_optional(self._state(references=[{"path": "a.png"}]),
                                                            {"mode": "scenario_api", "id": "scenario-custom"}))

        hf_opts = studio_provider_ui.collect_options(
            self._state(hf_soul_id="hero_01"), {"mode": "higgsfield_api", "id": "hf-soul-2"})
        self.assertEqual(hf_opts, {"aspect": "16:9", "resolution": "2K", "soul_id": "hero_01"})

        sc_opts = studio_provider_ui.collect_options(
            self._state(resolution="1K", sc_model_id="mdl_1", sc_loras="l1:0.8, l2:0.5", sc_negative_prompt="blurry"),
            {"mode": "scenario_api", "id": "scenario-custom"})
        self.assertEqual(sc_opts, {"aspect": "16:9", "resolution": "1K", "scenario_model_id": "mdl_1",
                                   "loras": "l1:0.8, l2:0.5", "negative_prompt": "blurry"})

        mg_c = studio_provider_ui.collect_options(
            self._state(mg_scale_factor="4x", mg_optimized_for="3d_renders", mg_creativity="3", mg_hdr="-2"),
            {"mode": "magnific_api", "id": "magnific-upscale-creative"})
        self.assertEqual(mg_c["scale_factor"], "4x")
        self.assertEqual(mg_c["creativity"], 3)
        self.assertEqual(mg_c["hdr"], -2)

        mg_p = studio_provider_ui.collect_options(
            self._state(mg_scale_factor="4x", mg_flavor="photo", mg_sharpen="15"),
            {"mode": "magnific_api", "id": "magnific-upscale-precision"})
        self.assertEqual(mg_p["scale_factor"], 4)
        self.assertEqual(mg_p["flavor"], "photo")
        self.assertEqual(mg_p["sharpen"], 15)

        with self.assertRaises(ValueError):
            studio_provider_ui.collect_options(
                self._state(mg_creativity="not-a-number"),
                {"mode": "magnific_api", "id": "magnific-upscale-creative"})

    def test_popovers_toggles_and_scenario_event_drain(self):
        state = self._state()
        self.assertTrue(studio_provider_ui.click(None, state, "sp_mg_toggle", "mg_change_bg", (0, 0, 100, 30)))
        self.assertFalse(state["mg_change_bg"])
        self.assertTrue(studio_provider_ui.click(None, state, "sp_mg_popup", "mg_scale_factor", (10, 20, 100, 30)))
        self.assertEqual(state["popover"]["action"], "sp_mg_scale_factor")
        self.assertTrue(studio_provider_ui.choose(state, "sp_mg_scale_factor", "8x"))
        self.assertEqual(state["mg_scale_factor"], "8x")

        # Drain Scenario model list event and select a model with a trigger word
        studio_provider_ui._scenario_events.put(("42", {"models": [
            {"id": "lora_sky", "name": "Sky Style", "trigger_word": "skystyle"},
        ]}))
        views = {42: state}
        self.assertTrue(studio_provider_ui.drain_events(views))
        self.assertEqual(len(state["sc_models_cache"]), 1)
        self.assertTrue(studio_provider_ui.choose(state, "sp_sc_pick", "lora_sky"))
        self.assertEqual(state["sc_model_id"], "lora_sky")
        self.assertIn("skystyle", str(state["notice"]))


class MagnificRunEndToEndTests(unittest.TestCase):
    def tearDown(self):
        magnific_run._pending.clear()

    def test_start_finish_captures_submits_and_tick_delivers(self):
        with tempfile.TemporaryDirectory() as root:
            out_img = Path(root) / "result.png"
            out_img.write_bytes(PNG)
            refs_dir = Path(root) / "refs"
            refs_dir.mkdir()
            started = []

            def fake_start_job(kind, prompt, model, folder, options, references, **kwargs):
                started.append((kind, prompt, model, references, kwargs))
                return {"id": "asset-mg-1"}

            def fake_capture(bpy_mod, context, source, out_path, node_name=""):
                Path(out_path).write_bytes(PNG)
                return str(out_path)

            fake_studio = SimpleNamespace(
                library=lambda: None,
                _references=SimpleNamespace(directory=refs_dir),
            )
            op = SimpleNamespace(
                model="magnific-upscale-creative", source="VIEWPORT", target="IMAGE_EDITOR",
                prompt="crisp studio lighting", node_name="", asset_id="", reference_path="", image_path="",
                _model={"connection": "c-mg", "mode": "magnific_api", "id": "magnific-upscale-creative",
                        "name": "Magnific Creative Upscaler", "ready": True, "account": "Freepik", "verified": True},
                _scope="scope-digest-1", _offered=True, report=lambda *_a: None,
            )
            ctx = SimpleNamespace(active_object=None)
            fake_ops = SimpleNamespace(start_job=fake_start_job)
            with patch.object(dialog_disclosure, "still_fits", lambda *_a: True), \
                    patch.dict("sys.modules", {"angelo_agent.studio": fake_studio, "angelo_agent.studio_ops": fake_ops}), \
                    patch.object(magnific_ops, "capture_source_image", fake_capture):
                result = magnific_run.start_finish(op, SimpleNamespace(), ctx)
            self.assertEqual(result, {"asset_id": "asset-mg-1"})
            self.assertEqual(len(started), 1)
            self.assertEqual(started[0][4]["scope"], "scope-digest-1")
            self.assertIn("asset-mg-1", magnific_run._pending)

            # Now tick when the library asset becomes ready -> auto-delivered!
            delivered = []
            lib = SimpleNamespace(
                assets={"asset-mg-1": {"id": "asset-mg-1", "status": "ready", "files": ["result.png"]}},
                checked_file=lambda asset, fn: out_img,
            )
            fake_bpy = SimpleNamespace(context=ctx, data=SimpleNamespace(objects={}))
            with patch.object(magnific_ops, "deliver_result",
                              lambda bpy_m, c, target, path, **kw: delivered.append((target, path, kw))), \
                    patch("angelo_agent.grant_gestures.landed", lambda: None):
                self.assertTrue(magnific_run.tick(lib, bpy_mod=fake_bpy))
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0][0], "IMAGE_EDITOR")
            self.assertEqual(delivered[0][1], str(out_img))
            self.assertEqual(magnific_run._pending, {})


if __name__ == "__main__":
    unittest.main()
