# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A second Angelo build that turns access on says which build has it and what to do; it never takes it.

The 2.0.1 internal test (2.0.0 held the endpoint) left 2.0.1's status a raw English error naming no build
(acd0d465ee9). Each test names that behaviour. Contract: doc/angelo/external_mcp.rst, "Two Angelo builds".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import external_cli_reasons  # noqa: E402
from angelo_agent.external_cli import TransportUnavailable  # noqa: E402


class HostHolderTests(unittest.TestCase):
    def test_the_host_keeps_who_holds_the_endpoint_and_clears_it_once_listening(self):
        from angelo_agent.external_host import ExternalHost

        class Env:
            def __init__(self, state):
                self.state = state

            def state_directory(self):
                return self.state

        root = Path(tempfile.mkdtemp(prefix="smis-host-"))
        self.addCleanup(shutil.rmtree, root, True)
        attempts = []

        class Server:
            def __init__(self, *args, **options):
                pass

            def start(self):
                attempts.append(1)
                if len(attempts) == 1:
                    raise TransportUnavailable(external_cli_reasons.held_by("2.0.0", 55405), holder=("2.0.0", 55405))

            def stop(self):
                pass

        host = ExternalHost(Env(str(root / "state")), server_factory=Server, environ={}, runtime_directory=root)
        with patch.object(host, "publish", lambda: None):
            self.assertFalse(host.start())
            self.assertEqual(host.holder, ("2.0.0", 55405))
            self.assertTrue(host.status.startswith("Unavailable: Angelo 2.0.0 (PID 55405)"))
            host._retry_after = 0.0
            self.assertTrue(host.start())
        self.assertIsNone(host.holder)


class PanelTests(unittest.TestCase):
    """The panel says which build holds access; entries: test_native_external_entry_elsewhere."""

    @classmethod
    def setUpClass(cls):
        from blender_stand_in import StandIn
        cls.stand_in = StandIn(("ui", "external_ui", "external_clients", "external_setup", "providers_page_external",
                                "managed_policy", "external_host"))
        cls.addClassCleanup(cls.stand_in.__exit__, None, None, None)
        cls.m = cls.stand_in.__enter__()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name) / "state"
        policy = self.m["managed_policy"]
        policy.reset(policy.Policy())
        self.addCleanup(policy.reset)

    def card(self, holder, status="Unavailable: whatever"):
        page, host = self.m["providers_page_external"], self.m["external_host"]
        ui = SimpleNamespace(state_directory=lambda: str(self.state))
        prefs = SimpleNamespace(allow_local_cli=True)
        with patch.object(host, "status_text", lambda: status), \
                patch.object(host, "holder", lambda: holder), patch.object(sys, "platform", "darwin"):
            return page.section(ui, prefs, self.m["managed_policy"].current())

    def access_row(self, holder):
        return self.card(holder)["rows"][0]

    def test_access_held_by_another_build_says_which_and_what_to_do(self):
        """Failed on acd0d465ee9: the chip showed the raw English error, with no build named. UI audit 2.2.0, MW-9:
        a state that keeps apps out is a warning notice above the rows, not the description's first line."""
        card = self.card(("2.0.0", 55405))
        row, (notice,) = card["rows"][0], card["notices"]
        self.assertEqual(row["chip"][0], "Status: Waiting for Angelo 2.0.0")
        self.assertEqual((notice["tone"], notice["glyph"], notice["title"]),
                         ("amber", "alert", "Apps can't reach Angelo right now"))
        self.assertEqual(notice["lines"], ["Angelo 2.0.0 (PID 55405) has access for external apps for your user. Quit "
                                           "it, or turn off access there; this Angelo takes over once it is free."])
        self.assertNotIn(notice["lines"][0], row["lines"])
        self.assertTrue(row["on"], "the switch stays as the person set it")

    def test_every_state_that_keeps_apps_out_is_a_notice_saying_what_to_do(self):
        """MW-9: unavailable (why, and that it retries by itself), stopped (turn access off and on), turned off by
        the environment (what to remove); listening, or locked by a policy (its lock line), has none."""
        from angelo_agent import display_text, external_cli
        host = self.m["external_host"]
        taken = display_text.Text(host.UNAVAILABLE, reason=display_text.Text(external_cli.PIPE_TAKEN))
        stopped = display_text.Text(host.STOPPED, details=display_text.Text(display_text.DETAILS))
        disabled = display_text.Text(host.DISABLED_BY, variable="ANGELO_DISABLE_LOCAL_CLI")
        for status, lines in ((taken, [external_cli.PIPE_TAKEN, self.m["providers_page_external"].RETRYING]),
                              (stopped, [stopped]),
                              (disabled, [disabled, self.m["providers_page_external"].ENVIRONMENT])):
            with self.subTest(status=status.template):
                card = self.card(None, status)
                self.assertEqual([notice["lines"] for notice in card["notices"]], [lines])
                self.assertFalse(any(line in card["rows"][0]["lines"] for line in lines))   # Said once.
        self.assertEqual(self.card(None, host.LISTENING)["notices"], [])

    def test_a_failure_status_is_shown_in_the_interface_language(self):
        """UI audit 2.2.0, MW-4: the Status chip printed listener failures as written, in English (Windows: another
        process holding the pipe's name). Each template is translated, the reason inside it too; MW-4b: never the
        operating system's own words."""
        page, host = self.m["providers_page_external"], self.m["external_host"]
        from angelo_agent import display_text, external_cli
        taken = display_text.Text(external_cli.PIPE_TAKEN)
        failure = display_text.Text(host.UNAVAILABLE, reason=taken)
        translated = lambda template, **fields: "<" + template.format(**fields) + ">"   # Marks each lookup.
        ui = SimpleNamespace(state_directory=lambda: str(self.state))
        with patch.object(host, "status_text", lambda: failure), patch.object(host, "holder", lambda: None), \
                patch.object(display_text, "iface_", translated), patch.object(sys, "platform", "darwin"):
            access = page.section(ui, SimpleNamespace(allow_local_cli=True), self.m["managed_policy"].current())
        (notice,), access = access["notices"], access["rows"][0]
        self.assertEqual(access["chip"][0], "Status: <Unavailable>")   # One word: a sentence ran under the switch.
        self.assertEqual(notice["title"], "<Apps can't reach Angelo right now>")
        self.assertEqual(notice["lines"][0], "<Another program on this computer is already using Angelo's connection "
                                             "for apps.>")

    def test_a_policy_that_turns_access_off_says_it_once(self):
        """Windows card captures: the chip carried the policy's sentence and the lock line repeated it."""
        import dataclasses
        page, host, policy = self.m["providers_page_external"], self.m["external_host"], self.m["managed_policy"]
        from angelo_agent import display_text
        locked = dataclasses.replace(policy.current(), allow_local_cli_access=False)
        ui = SimpleNamespace(state_directory=lambda: str(self.state))
        with patch.object(host, "status_text", lambda: display_text.Text(policy.CLI_OFF)), \
                patch.object(host, "holder", lambda: None), patch.object(sys, "platform", "darwin"):
            access = page.section(ui, SimpleNamespace(allow_local_cli=False), locked)["rows"][0]
        self.assertEqual(access["chip"][0], "Status: Off")
        self.assertNotIn(policy.CLI_OFF, access["lines"])
        self.assertEqual(access["lock"], policy.CLI_OFF)

    def test_an_unknown_holder_is_named_by_pid(self):
        card = self.card((None, 55405))
        self.assertEqual(card["rows"][0]["chip"][0], "Status: Waiting for another Angelo")
        self.assertIn("Another Angelo (PID 55405) has access", " ".join(card["notices"][0]["lines"]))


if __name__ == "__main__":
    unittest.main()
