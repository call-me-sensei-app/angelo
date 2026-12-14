# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A custom provider's model catalog for Codex (``endpoint_catalog``): concurrent first launches, failed listings,
the listing's isolation, reasoning-level text and every profile read from its own wire's catalog (the break-it review
of b73cd8d25d1: SHOULD-1, SHOULD-2, NIT-1 to NIT-3). Fakes stand in for the runtime; nothing is billed or sent."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
import host_waits  # noqa: E402
from angelo_agent import endpoint_catalog, provider_registry, shared_replace  # noqa: E402

LEVELS = [{"effort": "low", "description": "Thinks least"},
          {"effort": "medium", "description": "Google's default thinking level"},
          {"effort": "high", "description": "Thinks longest"}]
CARBON = {"slug": "gemini-4-carbon", "default_reasoning_level": "medium", "supported_reasoning_levels": LEVELS,
          "truncation_policy": {"mode": "tokens", "limit": 10000}}
GPT = {"slug": "gpt-6.1-sol", "use_responses_lite": True, "truncation_policy": {"mode": "tokens", "limit": 10000}}


class Runtime:
    """A fake runtime: Carbon for its Gemini wire, GPT for its bundled catalog; records each listing's call."""

    def __init__(self, fail=0, gate=None):
        self.calls, self.fail, self.gate, self.lock = [], fail, gate, threading.Lock()

    def __call__(self, argv, **kwargs):
        with self.lock:
            self.calls.append((list(argv), kwargs))
            failing = self.fail > 0
            self.fail -= failing
        if self.gate is not None:
            self.gate.wait(host_waits.CAP_S)
        if failing:
            return SimpleNamespace(returncode=1, stdout="")
        models = [GPT] if "--bundled" in argv else [CARBON]
        return SimpleNamespace(returncode=0, stdout=json.dumps({"models": models}))


class Case(unittest.TestCase):
    def setUp(self):
        endpoint_catalog._cache.clear()
        getattr(endpoint_catalog, "_told", set()).clear()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        for patcher in (patch.object(endpoint_catalog, "_signature", return_value=("codex", 1, 1)),
                        patch.object(endpoint_catalog.owned_paths, "require_runnable", side_effect=lambda path: path)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def written(self, path):
        return json.loads(Path(path).read_text())["models"]


class ConcurrentWrites(Case):
    def test_concurrent_first_launches_never_share_a_temporary_file(self):
        """Two launches at once (prewarm and connect, two chats of one connection) each write the catalog: neither
        fails and the file is whole. A fixed temporary name let one replace the other's and fail."""
        spec, runtime = provider_registry.SPECS["gemini_api"], Runtime()
        endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini")   # Listed once, before the race.
        real_replace, both_waiting, errors, paths = shared_replace.replace, threading.Barrier(2), [], []

        def replace(source, target, *args, **kwargs):
            both_waiting.wait(host_waits.CAP_S)   # Each writer holds its own temporary file before either replaces.
            return real_replace(source, target, *args, **kwargs)

        def launch():
            try:
                paths.append(endpoint_catalog.write("codex", spec, self.home.name, runtime, wire="gemini", own=True))
            except Exception as error:   # noqa: BLE001 - the failure under test.
                errors.append(error)
        # The in-process lock off: this proves the temporary names alone keep writers apart (two processes).
        with patch.object(endpoint_catalog.shared_replace, "replace", replace), \
                patch.object(endpoint_catalog, "_writes", contextlib.nullcontext(), create=True):
            threads = [threading.Thread(target=launch) for _ in range(2)]
            [thread.start() for thread in threads]
            [thread.join(host_waits.CAP_S) for thread in threads]
        self.assertEqual(errors, [])
        self.assertEqual(len(paths), 2)
        self.assertEqual([m["slug"] for m in self.written(paths[0])], ["gemini-4-carbon", "gemini-4-neon"])
        self.assertEqual(sorted(os.listdir(self.home.name)), [endpoint_catalog.FILE_NAME])   # No temporary left.

    def test_a_failed_write_leaves_no_temporary_file(self):
        spec = provider_registry.SPECS["gemini_api"]
        with patch.object(endpoint_catalog.shared_replace, "replace", side_effect=OSError("refused")), \
                self.assertRaises(OSError):
            endpoint_catalog.write("codex", spec, self.home.name, Runtime(), wire="gemini", own=True)
        self.assertEqual(os.listdir(self.home.name), [])


class Listings(Case):
    def test_concurrent_first_listings_share_one_run(self):
        gate, runtime, found = threading.Event(), None, []
        runtime = Runtime(gate=gate)
        threads = [threading.Thread(target=lambda: found.append(
            endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini"))) for _ in range(3)]
        [thread.start() for thread in threads]
        host_waits.until(lambda: runtime.calls, what="the first listing")
        gate.set()
        [thread.join(host_waits.CAP_S) for thread in threads]
        self.assertEqual(len(runtime.calls), 1)
        self.assertEqual([list(each) for each in found], [["gemini-4-carbon"]] * 3)

    def test_a_failed_listing_is_told_once_and_tried_again_later(self):
        runtime, now = Runtime(fail=2), [1000.0]
        with patch.object(endpoint_catalog.time, "monotonic", side_effect=lambda: now[0]), \
                patch("builtins.print") as told:
            self.assertEqual(endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini"), {})
            self.assertEqual(endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini"), {})
            self.assertEqual(len(runtime.calls), 1, "a failure is not listed again at once")
            now[0] += endpoint_catalog.RETRY_SECONDS + 1
            self.assertEqual(endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini"), {})
            now[0] += endpoint_catalog.RETRY_SECONDS + 1
            self.assertEqual(list(endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini")),
                             ["gemini-4-carbon"])
            self.assertEqual(list(endpoint_catalog.bundled("codex", self.home.name, runtime, "gemini")),
                             ["gemini-4-carbon"])
        self.assertEqual(len(runtime.calls), 3, "a success is kept")
        self.assertEqual(told.call_count, 1)
        self.assertIn("exit status 1", told.call_args[0][0])
        self.assertIn("gemini", told.call_args[0][0])

    def test_a_refused_runtime_is_never_cached_as_no_catalog(self):
        with patch.object(endpoint_catalog.owned_paths, "require_runnable", side_effect=PermissionError("C: no")), \
                self.assertRaises(PermissionError):
            endpoint_catalog.bundled("codex", self.home.name, Runtime(), "gemini")
        self.assertEqual(endpoint_catalog._cache, {})

    def test_the_listing_reads_nobody_s_configuration(self):
        """``debug models`` has no --ignore-user-config: it runs from an empty CODEX_HOME and folder of its own, a
        private scratch folder (private_roots), removed after; never the profile a configuration may be in."""
        Path(self.home.name, "config.toml").write_text('model_provider = "elsewhere"\n')
        seen = []
        runtime = Runtime()
        listing = runtime.__call__

        def run(argv, **kwargs):
            seen.append(sorted(os.listdir(kwargs["cwd"])))   # What the listing's folder holds while it runs.
            return listing(argv, **kwargs)
        endpoint_catalog.bundled("codex", self.home.name, run, "gemini")
        argv, kwargs = runtime.calls[0]
        self.assertEqual(kwargs["cwd"], kwargs["env"]["CODEX_HOME"])
        self.assertTrue(Path(kwargs["cwd"]).name.startswith(endpoint_catalog.LISTING_PREFIX))
        self.assertNotEqual(Path(kwargs["cwd"]), Path(self.home.name))
        self.assertNotIn("config.toml", seen[0])
        self.assertFalse(Path(kwargs["cwd"]).exists())
        self.assertEqual(argv[-2:], ["debug", "models"])


class Entries(Case):
    def test_team_adds_only_missing_astra_metadata_and_prefers_a_native_entry(self):
        spec = provider_registry.SPECS["codex_team"]
        self.assertTrue(endpoint_catalog.needs_catalog(spec))
        for mode in ("codex_subscription", "codex_api"):
            self.assertFalse(endpoint_catalog.needs_catalog(provider_registry.SPECS[mode]))
        earlier = dict(GPT, slug="gpt-6.2-astra", tool_mode="code_mode_only", max_context_window=872000,
                       supported_reasoning_levels=[{"effort": e} for e in ("low", "medium", "high", "xhigh", "max", "ultra")])
        catalog = {row["slug"]: row for row in (GPT, earlier)}
        with patch.object(endpoint_catalog, "bundled", return_value=catalog):
            path = endpoint_catalog.write("codex", spec, self.home.name, own=True)
            rows = self.written(path)
            self.assertEqual(rows[1:], [GPT, earlier])
            added = rows[0]
            self.assertEqual(added["slug"], "gpt-6.3-astra")
            self.assertEqual((added["tool_mode"], added["use_responses_lite"]), ("code_mode_only", True))
            self.assertEqual(added["max_context_window"], 872000)
            self.assertEqual([level["effort"] for level in added["supported_reasoning_levels"]],
                             ["low", "medium", "high", "xhigh", "max"])
            native = dict(added, max_context_window=900000)
            catalog[native["slug"]] = native
            self.assertIs(endpoint_catalog.entry(native["slug"], catalog), native)
            self.assertIsNone(endpoint_catalog.write("codex", spec, self.home.name, own=True))
            self.assertFalse(Path(path).exists(), "a native catalog replaces the previously needed override")

    def test_neon_s_levels_claim_no_other_model_s_default(self):
        neon = endpoint_catalog.entry("gemini-4-neon", {"gemini-4-carbon": CARBON})
        self.assertEqual(neon["default_reasoning_level"], "high")
        texts = {level["effort"]: level["description"] for level in neon["supported_reasoning_levels"]}
        self.assertNotIn("default", texts["medium"])
        self.assertIn("default", texts["high"])
        self.assertEqual(endpoint_catalog.entry("gemini-4-carbon", {"gemini-4-carbon": CARBON}), CARBON)

    def test_a_gemini_endpoint_model_mapped_to_a_gpt_profile_keeps_the_gpt_entry(self):
        """A profile's entry comes from its own wire's catalog, whatever the endpoint's format."""
        spec = {"models": [{"id": "proxy-sol", "profile": "gpt-6.1-sol"}]}
        path = endpoint_catalog.write("codex", spec, self.home.name, Runtime(), wire="gemini")
        models = self.written(path)
        self.assertEqual(models[0], dict(GPT, slug="proxy-sol", display_name="proxy-sol"))

    def test_an_unmapped_runtime_model_name_keeps_its_built_in_entry_beside_a_mapped_one(self):
        spec = {"models": [{"id": "house-neon", "profile": "gemini-4-neon"}, {"id": "gemini-4-carbon", "profile": None}]}
        path = endpoint_catalog.write("codex", spec, self.home.name, Runtime(), wire="gemini")
        self.assertEqual([m["slug"] for m in self.written(path)], ["house-neon", "gemini-4-carbon"])
        self.assertEqual(self.written(path)[1], CARBON)

    def test_registry_wires(self):
        self.assertEqual(provider_registry.registry_wire("gemini-4-neon"), "gemini")
        self.assertEqual(provider_registry.registry_wire("gemini-4-carbon"), "gemini")
        self.assertIsNone(provider_registry.registry_wire("gpt-6.1-sol"))
        self.assertIsNone(provider_registry.registry_wire("grok-4.6"))


class NonCatalogResponsesTests(Case):
    """Non-catalog Responses models (MiniMax M4, Kimi K3, Grok 4.6) supply Responses metadata with both
    context_window and max_context_window so Codex never clamps them to its 272K fallback maximum, while
    preserving Codex's default 10,000-byte tool-output truncation policy."""

    EXPECTED_WINDOWS = {
        "MiniMax-M4": 1000000,
        "kimi-k3.1-pro": 1048576,
        "kimi-k3": 1048576,
        "k3.1-pro": 262144,
        "k3": 262144,
        "grok-4.7": 500000,
        "grok-4.6": 500000,
        "deepseek-flash": 1048576,
        "deepseek-v4-pro": 1048576,
        "qwen4-max": 1000000,
        "qwen4-35b-a3b": 1000000,
    }

    def test_every_non_openai_responses_model_gets_matching_context_and_max_context(self):
        from angelo_agent import model_profiles
        seen = set()
        for mode, spec in provider_registry.SPECS.items():
            if (spec["group"] != provider_registry.CODING or spec.get("runtime") != "codex"
                    or spec.get("wire_api") or spec.get("provider") == "OPENAI"):
                continue
            for model in spec.get("models", ()):
                identity = model["id"]
                seen.add(identity)
                with self.subTest(mode=mode, model=identity):
                    self.assertEqual(model["context_window"], self.EXPECTED_WINDOWS[identity])
                    canonical = model_profiles.resolve(identity)
                    self.assertIsNotNone(canonical)
                    if mode == "kimi_code_plan":
                        # Unknown Kimi Code tier defaults to 262,144 (Plus/Moderato ceiling); Pro widens at check time.
                        self.assertEqual(model["context_window"], 262144)
                        self.assertLessEqual(model["context_window"], model_profiles.MODELS[canonical]["context_window"])
                    else:
                        self.assertGreater(model["context_window"], 272000)
                        self.assertEqual(model["context_window"], model_profiles.MODELS[canonical]["context_window"])
                    built = endpoint_catalog.responses_entry(identity)
                    self.assertIsNotNone(built)
                    self.assertEqual(built["slug"], identity)
                    self.assertEqual(built["context_window"], model["context_window"])
                    self.assertEqual(built["max_context_window"], model["context_window"])
                    self.assertEqual(built["effective_context_window_percent"],
                                     endpoint_catalog.RESPONSES_EFFECTIVE_PERCENT)
                    self.assertFalse(built["use_responses_lite"])
                    self.assertFalse(built["support_verbosity"])
                    self.assertEqual(built["truncation_policy"], {"mode": "bytes", "limit": 10000})
                    self.assertEqual([level["effort"] for level in built["supported_reasoning_levels"]],
                                     model["efforts"])
                    self.assertEqual(built["input_modalities"], ["text", "image"] if model["images"] else ["text"])
        self.assertEqual(seen, set(self.EXPECTED_WINDOWS))
        for other in ("gpt-6.2-sol", "gpt-6.1-sol", "gemini-4-carbon", "gemini-4-neon", "claude-opus-5-5", "unknown"):
            with self.subTest(other=other):
                self.assertIsNone(endpoint_catalog.responses_entry(other))

    def test_codex_command_writes_responses_catalog_for_all_third_party_providers_without_spawning_codex(self):
        import tomllib
        from angelo_agent import runtime_launch
        runtime = Runtime()
        with patch.object(endpoint_catalog.child_process, "run", runtime):
            for mode in ("minimax_api", "minimax_plan", "minimax_team",
                         "kimi_api", "kimi_code_plan", "kimi_team",
                         "grok_api", "grok_team", "deepseek_api", "qwen_api"):
                with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                    command, _env = runtime_launch.codex_command(
                        "/official/codex", mode, directory, True, api_key="k-test")
                    config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
                    catalog_path = Path(tomllib.loads("p = " + config["model_catalog_json"])["p"])
                    self.assertTrue(catalog_path.is_file())
                    written = {m["slug"]: m for m in self.written(catalog_path)}
                    expected_ids = [m["id"] for m in provider_registry.SPECS[mode]["models"]]
                    self.assertEqual(list(written), expected_ids)
                    for model_id in expected_ids:
                        expected_window = self.EXPECTED_WINDOWS[model_id]
                        self.assertEqual(written[model_id]["context_window"], expected_window)
                        self.assertEqual(written[model_id]["max_context_window"], expected_window)
                    self.assertEqual(int(config["model_context_window"]),
                                     max(self.EXPECTED_WINDOWS[m] for m in expected_ids))
            self.assertEqual(runtime.calls, [], "registry Responses providers need not spawn debug models --bundled")

    def test_a_catalog_without_any_compatible_astra_is_left_alone(self):
        from angelo_agent import runtime_launch
        with patch.object(endpoint_catalog, "bundled", return_value={GPT["slug"]: GPT}), \
                patch("angelo_agent.gateway_capabilities.request_encodings", return_value=frozenset()):
            command, _env = runtime_launch.codex_command(
                "/official/codex", "codex_team", self.home.name, True, api_key="k-test")
            config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
            self.assertNotIn("model_catalog_json", config)

    def test_custom_endpoint_mapped_to_non_catalog_responses_profiles_gets_their_metadata(self):
        from angelo_agent import custom_endpoints
        parsed = custom_endpoints.endpoint({
            "id": "a" * 32, "name": "Corp", "baseUrl": "https://corp.example",
            "formats": {"openai-responses": {"path": "/v1"}},
            "models": [{"id": "corp-legacy-m3", "format": "openai-responses", "profile": "MiniMax-M3"}],
        })
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.models[0].profile, "MiniMax-M4", "saved MiniMax-M3 policy profile migrates to M4")
        spec = {"models": [
            {"id": "corp-m4", "profile": "MiniMax-M4"},
            {"id": "corp-legacy-m3", "profile": parsed.models[0].profile},
            {"id": "corp-kimi31", "profile": "kimi-k3.1-pro"},
            {"id": "corp-kimi", "profile": "kimi-k3"},
            {"id": "corp-grok47", "profile": "grok-4.7"},
            {"id": "corp-grok", "profile": "grok-4.6"},
            {"id": "corp-sol", "profile": "gpt-6.1-sol"},
            {"id": "corp-raw", "profile": None},
        ]}
        path = endpoint_catalog.write("codex", spec, self.home.name, Runtime(), wire=None, own=False)
        written = {m["slug"]: m for m in self.written(path)}
        self.assertEqual(written["corp-m4"]["context_window"], 1000000)
        self.assertEqual(written["corp-m4"]["max_context_window"], 1000000)
        self.assertEqual(written["corp-m4"]["truncation_policy"], {"mode": "bytes", "limit": 10000})
        self.assertEqual(written["corp-legacy-m3"]["context_window"], 1000000)
        self.assertEqual(written["corp-kimi31"]["context_window"], 1048576)
        self.assertEqual(written["corp-kimi"]["context_window"], 1048576)
        self.assertEqual(written["corp-grok47"]["context_window"], 500000)
        self.assertEqual(written["corp-grok"]["context_window"], 500000)
        self.assertTrue(written["corp-sol"]["use_responses_lite"])
        self.assertIn("gpt-6.1-sol", written, "wire built-in entries remain appended for unmapped models")
        self.assertNotIn("corp-raw", written)

    def test_org_endpoint_omits_process_wide_context_window_while_personal_keeps_cap(self):
        from angelo_agent import custom_endpoints, endpoint_connections, runtime_launch
        org_ep = custom_endpoints.endpoint({
            "id": "b" * 32, "name": "Org Proxy", "baseUrl": "https://org.example",
            "formats": {"openai-responses": {"path": "/v1"}},
            "models": [
                {"id": "gpt-5.6-sol", "format": "openai-responses"},
                {"id": "corp-m4", "format": "openai-responses", "profile": "MiniMax-M4"},
            ],
        })
        self.assertIsNotNone(org_ep)
        org_mode = endpoint_connections.mode_for(org_ep.id, "openai-responses")
        personal_ep = custom_endpoints.endpoint({
            "id": "c" * 32, "name": "Local Box", "baseUrl": "http://127.0.0.1:11434",
            "credential": "none", "formats": {"openai-responses": {"path": "/v1"}},
            "models": [{"id": "local-model", "format": "openai-responses"}],
        }, source="personal")
        self.assertIsNotNone(personal_ep)
        personal_mode = endpoint_connections.mode_for(personal_ep.id, "openai-responses", personal=True)
        endpoint_connections.set_current((org_ep,), True)
        endpoint_connections.set_personal((personal_ep,), True)
        self.addCleanup(endpoint_connections.set_current, (), False)
        self.addCleanup(endpoint_connections.set_personal, (), False)
        with patch.object(endpoint_catalog.child_process, "run", Runtime()), \
                tempfile.TemporaryDirectory() as directory:
            org_cmd, _ = runtime_launch.codex_command("/official/codex", org_mode, directory, True, api_key="k-org")
            org_cfg = dict(v.split("=", 1) for i, v in enumerate(org_cmd) if i > 0 and org_cmd[i - 1] == "-c")
            self.assertNotIn("model_context_window", org_cfg)
            self.assertIn("model_catalog_json", org_cfg)
            personal_cmd, _ = runtime_launch.codex_command("/official/codex", personal_mode, directory, True)
            personal_cfg = dict(v.split("=", 1) for i, v in enumerate(personal_cmd) if i > 0 and personal_cmd[i - 1] == "-c")
            self.assertEqual(personal_cfg["model_context_window"], str(endpoint_connections.PERSONAL_CONTEXT["codex"]))

    def test_org_endpoint_mapped_gpt_row_uses_profile_window_bounded_by_runtime_max(self):
        """Mapped org-endpoint rows take their profile's window, bounded by the runtime model maximum (872K for
        gpt-6.2-astra -> 828,400 usable), while unmapped GPT rows keep Codex's unmodified baseline."""
        from angelo_agent import custom_endpoints, endpoint_check_tools, endpoint_connections
        astra = {
            "slug": "gpt-6.2-astra", "use_responses_lite": True, "tool_mode": "code_mode_only",
            "context_window": 272000, "max_context_window": 872000, "effective_context_window_percent": 95,
            "truncation_policy": {"mode": "tokens", "limit": 10000},
        }
        unmapped_gpt = {
            "slug": "gpt-5.6-sol", "use_responses_lite": True,
            "context_window": 272000, "max_context_window": 872000, "effective_context_window_percent": 95,
            "truncation_policy": {"mode": "tokens", "limit": 10000},
        }
        org_ep = custom_endpoints.endpoint({
            "id": "f" * 32, "name": "Org Mapped", "baseUrl": "https://org-mapped.example",
            "formats": {"openai-responses": {"path": "/v1"}},
            "models": [
                {"id": "gpt-5.6-sol", "format": "openai-responses"},
                {"id": "corp-astra", "format": "openai-responses", "profile": "gpt-6.2-astra"},
                {"id": "corp-new", "format": "openai-responses", "profile": "gpt-6.3-astra"},
                {"id": "corp-m4", "format": "openai-responses", "profile": "MiniMax-M4"},
            ],
        })
        self.assertIsNotNone(org_ep)
        spec = endpoint_connections.build_spec(org_ep, "openai-responses")

        def fake_runtime(_argv, **_kwargs):
            return SimpleNamespace(returncode=0, stdout=json.dumps({"models": [astra, unmapped_gpt]}))

        path = endpoint_catalog.write("codex", spec, self.home.name, fake_runtime, wire=None, own=False)
        written = {m["slug"]: m for m in self.written(path)}
        self.assertEqual(written["corp-new"]["context_window"], 872000)
        self.assertEqual(written["corp-new"]["tool_mode"], "code_mode_only")
        shapes = endpoint_check_tools.shapes(org_ep, {astra["slug"]: astra})
        self.assertEqual(shapes["corp-new"], (endpoint_check_tools.CUSTOM, True))
        self.assertEqual(shapes["gpt-5.6-sol"], endpoint_check_tools.PLAIN)
        # Mapped GPT: profile 922,000 bounded by runtime max_context_window 872,000 -> 828,400 usable.
        self.assertEqual(written["corp-astra"]["context_window"], 872000)
        self.assertEqual(written["corp-astra"]["max_context_window"], 872000)
        self.assertEqual(int(written["corp-astra"]["context_window"] * 0.95), 828400)
        # Mapped M4: full 1,000,000 window.
        self.assertEqual(written["corp-m4"]["context_window"], 1000000)
        self.assertEqual(written["corp-m4"]["max_context_window"], 1000000)
        # Unmapped GPT: keeps bundled 272,000 baseline untouched.
        self.assertEqual(written["gpt-5.6-sol"]["context_window"], 272000)
        # Profile window smaller than runtime max is preserved verbatim (never widened past profile).
        tight = endpoint_catalog.entries(
            {"models": [{"id": "tight-astra", "profile": "gpt-6.2-astra", "context_window": 500000}]},
            {"gpt-6.2-astra": astra}, own=False,
        )
        self.assertEqual(tight[0]["context_window"], 500000)

    def test_codex_command_encodes_non_bmp_catalog_path_as_valid_toml(self):
        import tomllib
        from angelo_agent import runtime_launch
        for sample in (r"C:\Users\artist\AppData\Local\Angelo\angelo-endpoint-models.json",
                       "/Users/\U0001F3A8/profile/angelo-endpoint-models.json"):
            with self.subTest(sample=sample):
                encoded = runtime_launch.toml_string(sample)
                self.assertEqual(tomllib.loads("model_catalog_json = " + encoded)["model_catalog_json"], sample)
        with tempfile.TemporaryDirectory() as base:
            state_dir = Path(base) / "artist-\U0001F3A8-state"
            state_dir.mkdir()
            command, _env = runtime_launch.codex_command(
                "/official/codex", "minimax_api", str(state_dir), True, api_key="k-test")
            config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
            raw = config["model_catalog_json"]
            self.assertIn(r"\U0001F3A8", raw, "must emit TOML \\UXXXXXXXX escape, not JSON UTF-16 surrogates")
            parsed_path = Path(tomllib.loads("model_catalog_json = " + raw)["model_catalog_json"])
            self.assertEqual(parsed_path.name, endpoint_catalog.FILE_NAME)
            self.assertIn("artist-\U0001F3A8-state", str(parsed_path))
            self.assertTrue(parsed_path.is_file())


if __name__ == "__main__":
    unittest.main()
