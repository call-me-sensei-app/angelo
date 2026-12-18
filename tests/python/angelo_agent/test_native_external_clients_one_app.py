# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A machine signed in to only one app runs that app's prompts in the live client check, on launch models.

The Codex live run on angelo-win-aids-astra-a-c1 (2026-11-27 17:10, ea08c55d383) never reached Codex: that machine has
a Codex sign-in only, the Windows harness required a Claude profile (``apps_found``) and then passed the missing
profile's empty values to check_external_mcp_clients.py, which shifted every argument after them (``clients``: a usage
error). The check now needs an app's program and profile only when a selected prompt launches it; Angelo's own agent
runs on the Claude connection when the machine has one, else on the Codex one, each on its family's launch model; and
the Codex app runs on a launch model by default (it was gpt-6.1-sol).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import argparse  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CHECK = HERE / "check_external_mcp_clients.py"
HARNESS = ROOT / "scripts" / "angelo" / "windows_mcp_live.ps1"
LAUNCH_MODELS = {"claude-opus-5-5", "gpt-6.2-astra", "gpt-6.2-sol", "gemini-4-carbon"}


def _check_module():
    """The check's own functions, without its Blender half (the file ends the import outside Blender by design)."""
    source = CHECK.read_text(encoding="utf-8").split('if "--native-phase" not in sys.argv:')[0]
    namespace = {"__file__": str(CHECK), "__name__": "check_external_mcp_clients_test"}
    exec(compile(source, str(CHECK), "exec"), namespace)
    return namespace


def _args(**values):
    fields = {"only": [], "claude": None, "claude_config_dir": None, "codex": None, "codex_home": None}
    fields.update(values)
    return argparse.Namespace(**fields)


class OneAppMachines(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.check = _check_module()

    def test_a_codex_only_run_needs_no_claude_program_or_profile(self):
        args = _args(only=["codex_agent", "codex_stop"], codex="codex.exe", codex_home="C:/p/codex_x")
        self.assertEqual([], self.check["missing_app_arguments"](args))
        self.assertEqual([("codex-profile", "C:/p/codex_x")], self.check["launched_profiles"](args))

    def test_a_launched_app_without_its_program_or_profile_is_named(self):
        args = _args(only=["claude_agent", "codex_agent"], claude="claude.exe", codex_home="C:/p/codex_x")
        self.assertEqual(["--claude-config-dir", "--codex"], self.check["missing_app_arguments"](args))

    def test_every_prompt_belongs_to_one_app(self):
        for name in self.check["PROMPTS"]:
            self.assertIn(self.check["_family"](name), self.check["APP_ARGUMENTS"], name)

    def test_angelos_agent_and_both_apps_default_to_launch_models(self):
        ids = {mode: str(uuid.uuid4()) for mode in ("claude_subscription", "codex_subscription", "gemini_subscription")}
        with tempfile.TemporaryDirectory() as folder:   # A store as the app writes it: the family is the record's mode.
            (Path(folder) / "connections.json").write_text(json.dumps({"connections": [
                {"id": identity, "mode": mode} for mode, identity in ids.items()]}), encoding="utf-8")
            model = lambda mode: self.check["task_model"](folder, ids[mode].upper())   # A UUID in any case.
            self.assertEqual("claude-opus-5-5", model("claude_subscription"))
            self.assertEqual("gpt-6.2-sol", model("codex_subscription"))
            for refused in (lambda: model("gemini_subscription"), lambda: self.check["task_model"](folder, "codex_x"),
                            lambda: self.check["task_model"](folder, str(uuid.uuid4()))):
                with self.assertRaises(SystemExit):
                    refused()
        self.assertLessEqual(set(self.check["TASK_MODELS"].values()), LAUNCH_MODELS)
        text = CHECK.read_text(encoding="utf-8")
        for flag in ("--claude-model", "--codex-model"):
            default = text.split('"%s", default="' % flag)[1].split('"')[0]
            self.assertIn(default, LAUNCH_MODELS, flag)

    def test_the_check_refuses_a_missing_app_argument_before_it_starts_anything(self):
        with tempfile.TemporaryDirectory() as folder:
            said = subprocess.run([sys.executable, "-B", str(CHECK), "--binary", "angelo", "--out", folder,
                                   "--connections-dir", folder, "--task-connection", str(uuid.uuid4()),
                                   "--only", "codex_agent", "--codex", "codex.exe"],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(2, said.returncode, said.stderr)
            self.assertIn("--codex-home", said.stderr)
            self.assertEqual([], list(Path(folder).iterdir()))   # Nothing written, nothing launched.


class SharedScene(unittest.TestCase):
    """The prompts share one scene, in PROMPTS order: a run of a later prompt alone gets what an earlier one makes
    (2.2.0, angelo-win-aids-sol-a-c1: ``--only codex_agent codex_stop`` found no MCPProbe to move, and the check then
    raised on the missing object, so no report was written)."""

    @classmethod
    def setUpClass(cls):
        cls.check = _check_module()

    def test_a_prompt_run_without_the_one_that_makes_its_object_gets_it_made(self):
        fixtures = self.check["fixtures"]
        self.assertEqual({"MCPProbe": (0, 0, 2)}, fixtures(["codex_agent", "codex_stop"]))
        self.assertEqual({}, fixtures(list(self.check["PROMPTS"])))   # claude_agent makes it first.
        self.assertEqual({}, fixtures(["claude_agent"]))
        self.assertEqual({}, fixtures(["codex_stop"]))

    def test_every_needed_object_is_made_by_an_earlier_prompt_that_names_it(self):
        order, prompts = list(self.check["PROMPTS"]), self.check["PROMPTS"]
        for name, needed in self.check["NEEDS"].items():
            for obj in needed:
                makers = [maker for maker, made in self.check["MAKES"].items() if obj in made]
                self.assertTrue(makers, obj)
                for maker in makers:
                    self.assertLess(order.index(maker), order.index(name), (maker, name))
                    self.assertIn(obj, prompts[maker])
                self.assertIn(obj, prompts[name])

    def test_a_missing_or_malformed_object_is_a_miss_never_a_crash(self):
        shows_it = self.check["shows_it"]
        self.assertEqual((False, None), shows_it("codex_agent", {}, []))
        self.assertEqual((False, None), shows_it("codex_agent", {"MCPProbe": [None, 0, 2]}, []))
        self.assertEqual((True, None), shows_it("codex_agent", {"MCPProbe": [1.0004, 0.0, 2.0]}, []))
        said, error = shows_it("claude_agent", None, [])
        self.assertFalse(said)
        self.assertIn("TypeError", error)

    def test_the_fixtures_are_made_before_angelo_says_it_is_ready(self):
        text = CHECK.read_text(encoding="utf-8")
        start = text[text.index("def _start():"):text.index("def _person():")]
        self.assertLess(start.index("_make_fixtures()"), start.index('(ROOT / "ready").write_text'))
        self.assertIn('"--fixtures", json.dumps(fixtures(args.only))', text)


class WindowsHarness(unittest.TestCase):
    def setUp(self):
        self.text = HARNESS.read_text(encoding="utf-8")

    def test_the_harness_passes_an_app_only_when_the_run_needs_it(self):
        self.assertIn('if ($needed -contains "claude") { $arguments += @("--claude", $claude, "--claude-config-dir"',
                      self.text)
        self.assertIn('if ($needed -contains "codex") { $arguments += @("--codex", $codex, "--codex-home"', self.text)
        self.assertIn('"--task-connection", $taskProfile.Name', self.text)
        self.assertNotIn("$claudeProfile.Name", self.text)

    def test_a_missing_app_stops_the_run_before_the_clients(self):
        found = self.text.index('Step "apps_found" $found')
        self.assertLess(found, self.text.index('throw "an app the asked prompts launch is missing or older than its pinned version"'))
        self.assertLess(self.text.index('throw "an app the asked prompts launch is missing or older than its pinned version"'),
                        self.text.index('Step "clients"'))

    def test_a_codex_older_than_the_pinned_runtime_stops_the_run_before_the_clients(self):
        """2.2.0, angelo-win-ab-sol: stock Codex 0.163.0 (an older bench prep) knew no launch model, and ChatGPT
        refused gpt-6.2-sol only once the billed clients ran."""
        self.assertIn('scripts\\addons_core\\angelo_agent\\agent_runtime.json', self.text)
        self.assertIn("[version]$codexVersion -ge [version]$codexPinned", self.text)
        self.assertIn('[bool]$codex -and [bool]$codexProfile -and $codexCurrent', self.text)
        self.assertLess(self.text.index("$codexCurrent ="), self.text.index('Step "apps_found" $found'))
        pinned = json.loads((ROOT / "scripts/addons_core/angelo_agent/agent_runtime.json").read_text(encoding="utf-8"))
        self.assertRegex(pinned["version"], r"^\d+\.\d+\.\d+$")   # A [version] PowerShell can compare.


if __name__ == "__main__":
    unittest.main()
