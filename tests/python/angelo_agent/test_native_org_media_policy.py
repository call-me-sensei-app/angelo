# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Organization-keys-only media policy (``AllowPersonalMediaConnections``) and org-scoped Scenario project ID."""

import suite_isolation  # noqa: F401

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import connection_access, connections, managed_policy, team_view  # noqa: E402
from angelo_agent.provider_registry import CODING, GENAI, TEAM  # noqa: E402


class OrganizationMediaPolicyTests(unittest.TestCase):
    def tearDown(self):
        managed_policy.reset()

    def test_machine_and_org_policy_narrow_personal_media_only(self):
        machine = managed_policy.combine([("MDM", {"AllowPersonalMediaConnections": False})])
        self.assertTrue(machine.allow_personal_connections)
        self.assertFalse(machine.allow_personal_media_connections)
        self.assertFalse(machine.team_only)
        self.assertTrue(machine.media_team_only)
        self.assertIsNone(managed_policy.personal_refusal(machine, False, group=CODING))
        self.assertIsNone(managed_policy.personal_refusal(machine, False))
        refusal = managed_policy.personal_refusal(machine, False, group=GENAI)
        self.assertIsNotNone(refusal)
        self.assertIn("Media Studio", str(refusal))

        # Typo in AllowPersonalMediaConnections fails closed (restrictive = False).
        bad = managed_policy.combine([("MDM", {"AllowPersonalMediaConnections": "sometimes"})])
        self.assertFalse(bad.allow_personal_media_connections)
        self.assertIn("AllowPersonalMediaConnections", bad.problems)

        # Console org policy narrows personal media + carries optional scenarioProjectId without altering legacy shape.
        self.assertNotIn("allowPersonalMediaConnections", team_view.org_policy({}))
        org = team_view.org_policy({"allowPersonalMediaConnections": False, "scenarioProjectId": "proj_studio_01"})
        self.assertFalse(org["allowPersonalMediaConnections"])
        self.assertEqual(org["scenarioProjectId"], "proj_studio_01")
        combined = managed_policy.with_organization(managed_policy.Policy(), org)
        self.assertTrue(combined.allow_personal_connections)
        self.assertFalse(combined.allow_personal_media_connections)
        self.assertEqual(combined.scenario_project_id, "proj_studio_01")
        self.assertIn("allowPersonalMediaConnections", combined.organization_keys)

        # Invalid scenarioProjectId is ignored safely.
        bad_proj = team_view.org_policy({"scenarioProjectId": "../evil/path"})
        self.assertNotIn("scenarioProjectId", bad_proj)

    def test_store_and_connection_access_hide_personal_media_while_keeping_team_and_coding(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = connections.ConnectionStore(tmp)
            coding = store.add("XAI", "API_KEY", "My Grok", group=CODING)
            media = store.add("FAL", "API_KEY", "My fal", group=GENAI)
            team_media = {
                "id": "team-fal-1", "name": "fal Video · Northwind", "provider": "FAL",
                "method": TEAM, "mode": "fal_team", "model": "", "reuse_native": False,
                "group": GENAI, "native_profile": None,
            }
            managed_policy.reset(managed_policy.combine([("MDM", {"AllowPersonalMediaConnections": False})]))
            # Adding a new personal GENAI connection is refused; adding a CODING connection still works.
            with self.assertRaises(ValueError):
                store.add("OPENAI", "API_KEY", "My OpenAI Images", group=GENAI)
            coding2 = store.add("MINIMAX", "API_KEY", "My MiniMax", group=CODING)
            self.assertIn(coding2["id"], store.records)

            fake_ui = SimpleNamespace(connections=lambda: store, _memory_keys={})
            fake_team = SimpleNamespace(
                signed_in=lambda: True,
                records=lambda: {team_media["id"]: team_media},
                find=lambda i: team_media if i == team_media["id"] else None,
            )
            fake_empty = SimpleNamespace(records=lambda: {}, find=lambda _i: None)
            with patch.object(connection_access, "_ui", lambda: fake_ui), \
                    patch.object(connection_access, "_team", lambda: fake_team), \
                    patch.object(connection_access, "_endpoints", lambda: fake_empty), \
                    patch.object(connection_access, "_personal_endpoints", lambda: fake_empty):
                visible = connection_access.connection_records()
                self.assertIn(coding["id"], visible)
                self.assertIn(team_media["id"], visible)
                self.assertNotIn(media["id"], visible)
                self.assertIsNone(connection_access.find_connection(media["id"]))
                self.assertEqual(connection_access.find_connection(team_media["id"]), team_media)
                self.assertTrue(connection_access.personal_allowed(CODING))
                self.assertFalse(connection_access.personal_media_allowed())

                # Operator refusal reports WARNING and cancels GENAI saves while allowing CODING saves.
                reports = []
                op_media = SimpleNamespace(group=GENAI, report=lambda lvl, msg: reports.append((lvl, msg)))
                self.assertEqual(connection_access.report_refusal(op_media), {'CANCELLED'})
                self.assertEqual(reports[0][0], {'WARNING'})
                op_coding = SimpleNamespace(group=CODING, report=lambda lvl, msg: reports.append((lvl, msg)))
                self.assertIsNone(connection_access.report_refusal(op_coding))


if __name__ == "__main__":
    unittest.main()
