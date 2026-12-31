# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Your organization's file rules: cross-platform policy reading, fail-closed gating, and enforcement across
script confinement, FileWorkspace, context folders, and chat attachments (doc/angelo/script_confinement.rst).

Host-only (no Blender); real C++ ``_bpy._angelo_guard`` enforcement is verified by ``test_blender_org_file_rules.py``
and ``python_intern_tests --gtest_filter="ConfinementPolicyGlobs.*"``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import base64
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (action_catalog, antigravity_provider, api_connections, attachment_folder, child_process,  # noqa: E402
                          codex_reference, codex_text, context_folder, context_folder_host, context_folder_roots,
                          context_folder_write, derived_checks, display_text, external_state, feature_guide,
                          feature_guide_v230, files, managed_policy, policy_claude, policy_cloud, policy_codex,
                          policy_deny_read, policy_gate, policy_globs, policy_owner, policy_sources, protocol,
                          provider_registry, provider_specs, providers, providers_page_model, references,
                          scene_read_fields, scene_settings, script_confinement, script_confinement_hook, ui_text)


def _jwt(claims):
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return "%s.%s.sig" % (header, body)


def _cloud_cache(config_frags=(), req_frags=(), account_id="acct-1", user_id="user-1", expires_delta=3600):
    now = datetime.now(timezone.utc)
    return {
        "signed_payload": {
            "version": 1,
            "cached_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=expires_delta)).isoformat(),
            "account_id": account_id,
            "chatgpt_user_id": user_id,
            "bundle": {
                "config_toml": {"enterprise_managed": list(config_frags)},
                "requirements_toml": {"enterprise_managed": list(req_frags)},
            },
        },
        "signature": "sig-fixture",
    }


def _isolated_env(base):
    """Patch OS system paths to empty folders under ``base`` so tests never read the host machine's real policies."""
    sys_codex = base / "etc-codex"
    sys_claude = base / "sys-claude"
    mdm_dir = base / "mdm"
    prog_data = base / "ProgramData"
    for folder in (sys_codex, sys_claude, mdm_dir, prog_data):
        folder.mkdir(parents=True, exist_ok=True)
    return {
        "codex_sys": str(sys_codex),
        "claude_sys": {"darwin": str(sys_claude), "linux": str(sys_claude), "win32": str(sys_claude)},
        "mdm_dir": str(mdm_dir),
        "prog_data": str(prog_data),
    }


class PolicyCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="angelo-org-rules-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.iso = _isolated_env(self.tmp / "sys")
        self.home = self.tmp / "home"
        self.home.mkdir()
        managed_policy.reset(managed_policy.Policy())
        policy_deny_read.reset()
        self.addCleanup(managed_policy.reset)
        self.addCleanup(policy_deny_read.reset)
        patches = [
            mock.patch.object(policy_sources, "UNIX_SYSTEM", self.iso["codex_sys"]),
            mock.patch.object(policy_sources, "_windows_program_data", return_value=self.iso["prog_data"]),
            mock.patch.object(policy_sources, "mdm_value", return_value=(None, None)),
            mock.patch.object(policy_sources, "_HOME", str(self.home)),
            mock.patch.object(policy_claude, "SYSTEM", self.iso["claude_sys"]),
            mock.patch.object(policy_claude, "MDM_FOLDER", self.iso["mdm_dir"]),
            mock.patch.object(policy_claude, "WSL_SYSTEM", str(self.tmp / "wsl-claude")),
            mock.patch.object(policy_claude, "wsl", return_value=False),
            mock.patch.object(policy_claude, "_registry", return_value=None),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)


class GlobParityTests(unittest.TestCase):
    def test_shared_policy_glob_cases_match_python_and_cpp_test_rows(self):
        cases = json.loads((HERE / "policy_glob_cases.json").read_text(encoding="utf-8"))["cases"]
        self.assertGreaterEqual(len(cases), 40)
        for case in cases:
            with self.subTest(pattern=case["pattern"], path=case["path"], escapes=case["escapes"]):
                self.assertEqual(policy_globs.matches(case["pattern"], case["path"], case["escapes"]), case["match"])
        # Verify the C++ GTest file carries the exact same 41 rows between BEGIN CASES and END CASES.
        cpp = (ROOT / "source/blender/python/intern/bpy_angelo_guard_confine_policy_test.cc").read_text(encoding="utf-8")
        section = cpp.split("/* BEGIN CASES", 1)[1].split("/* END CASES", 1)[0]
        cpp_rows = [line for line in section.splitlines() if line.strip().startswith('{"')]
        self.assertEqual(len(cpp_rows), len(cases))

    def test_brace_expansion_and_alternative_limit(self):
        self.assertEqual(policy_globs.expand("/srv/{a,b}/{1,2}.pem", True),
                         ["/srv/a/1.pem", "/srv/a/2.pem", "/srv/b/1.pem", "/srv/b/2.pem"])
        # Unclosed brace stays literal.
        self.assertEqual(policy_globs.expand("/srv/{unclosed", True), ["/srv/{unclosed"])
        # Escaped brace stays literal on POSIX.
        self.assertEqual(policy_globs.expand(r"/srv/\{a,b\}", True), [r"/srv/\{a,b\}"])
        # > 256 alternatives fails closed.
        huge = "/srv/" + "/".join("{a,b}" for _ in range(9))   # 512 > 256
        with self.assertRaises(policy_globs.TooManyAlternatives):
            policy_globs.expand(huge, True)

    def test_windows_drive_root_globs_literal_prefix_and_fast_matching(self):
        import ntpath
        import time

        self.assertEqual(policy_globs.literal_prefix(r"C:\**\*.env", False), ("C:\\", r"**\*.env"))
        self.assertEqual(policy_globs.literal_prefix("C:/**/*.env", False), ("C:/", "**/*.env"))
        self.assertEqual(policy_globs.literal_prefix(r"C:\*.pem", False), ("C:\\", "*.pem"))
        for pat in (r"C:\**\*.env", "C:/**/*.env", r"C:\*.pem"):
            prefix, _ = policy_globs.literal_prefix(pat, False)
            self.assertTrue(ntpath.isabs(prefix), f"{prefix!r} must stay absolute for ntpath")

        # Enforce Windows drive-root globs through policy_deny_read.denies() (win32).
        policy = policy_deny_read.Policy((
            policy_deny_read.Rule("glob", "c:/**/*.env", "test"),
            policy_deny_read.Rule("glob", "c:/*.pem", "test"),
        ), (), ())
        self.assertTrue(policy_deny_read.denies(r"C:\app\prod\.env", policy=policy, platform="win32"))
        self.assertTrue(policy_deny_read.denies(r"C:\.env", policy=policy, platform="win32"))
        self.assertFalse(policy_deny_read.denies(r"D:\app\prod\.env", policy=policy, platform="win32"))
        self.assertTrue(policy_deny_read.denies(r"C:\root.pem", policy=policy, platform="win32"))
        self.assertFalse(policy_deny_read.denies(r"C:\sub\root.pem", policy=policy, platform="win32"))

        import machine_clock
        clock = machine_clock.start(self)
        self.assertFalse(policy_globs.matches("/a/" + "*b" * 18 + "c", "/a/" + "b" * 40, True))
        self.assertFalse(policy_globs.matches("/a/" + "**/x/" * 18 + "z", "/a/" + "x/" * 25 + "y", True))
        clock.assert_within(0.25)

        from angelo_agent import script_confinement_paths
        matcher = policy_globs.PolicyMatcher(script_confinement_paths.make())
        matcher.add([], [policy_globs.fold("/ws/secrets/*.pem")])
        self.assertTrue(matcher.above("/ws"))
        self.assertTrue(matcher.above("/ws/secrets"))
        self.assertFalse(matcher.above("/ws/other"))
        self.assertFalse(matcher.above("/ws/secrets2"))


class PolicyOwnerTests(PolicyCase):
    def test_regular_file_oversize_and_non_regular_rejection(self):
        good = self.tmp / "ok.toml"
        good.write_text("x = 1\n", encoding="utf-8")
        self.assertEqual(policy_owner.read(good), b"x = 1\n")
        big = self.tmp / "big.toml"
        with mock.patch.object(policy_owner, "LIMIT", 16):
            big.write_bytes(b"a" * 32)
            with self.assertRaises(policy_owner.TooLarge):
                policy_owner.read(big)
        if hasattr(os, "mkfifo"):
            fifo = self.tmp / "pipe"
            os.mkfifo(fifo)
            with self.assertRaises(policy_owner.NotRegular):
                policy_owner.read(fifo)

    def test_personal_check_rejects_symlinks_and_outside_home(self):
        cfg_dir = self.home / ".codex"
        cfg_dir.mkdir()
        real_cfg = cfg_dir / "config.toml"
        real_cfg.write_text("", encoding="utf-8")
        self.assertTrue(policy_owner.personal(str(real_cfg), str(cfg_dir), str(self.home)))
        outside = self.tmp / "outside.toml"
        outside.write_text("", encoding="utf-8")
        link = cfg_dir / "link.toml"
        link.symlink_to(outside)
        self.assertFalse(policy_owner.personal(str(link), str(cfg_dir), str(self.home)))
        self.assertFalse(policy_owner.personal(str(outside), str(self.tmp), str(self.home)))


class CodexPolicyTests(PolicyCase):
    def test_system_codex_requirements_and_profiles_parse_cleanly(self):
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        secret_dir = self.tmp / "secret"
        secret_dir.mkdir()
        (Path(self.iso["codex_sys"]) / "requirements.toml").write_text(
            '[permissions.filesystem]\ndeny_read = ["%s", "/srv/*.pem"]\n' % str(secret_dir).replace("\\", "\\\\"),
            encoding="utf-8")
        (codex_home / "work.config.toml").write_text(
            '[permissions.work.filesystem]\n"~/private" = "deny"\n":project_roots/secrets" = "none"\n',
            encoding="utf-8")
        policy = policy_deny_read.read(homes=[str(codex_home)], platform="darwin", environ={})
        self.assertEqual(policy.problems, ())
        self.assertEqual(policy.skipped, ())
        self.assertTrue(policy_deny_read.denies(secret_dir / "file.txt", policy=policy, platform="darwin"))
        self.assertTrue(policy_deny_read.denies("/srv/key.pem", policy=policy, platform="darwin"))
        self.assertTrue(policy_deny_read.denies(self.home / "private" / "a.txt", policy=policy, platform="darwin"))
        ws = self.tmp / "proj"
        ws.mkdir()
        self.assertTrue(policy_deny_read.denies(ws / "secrets" / "k.txt", policy=policy, workspaces=(ws,),
                                                platform="darwin"))
        self.assertFalse(policy_deny_read.denies(ws / "public" / "a.txt", policy=policy, workspaces=(ws,),
                                                 platform="darwin"))

    def test_unknown_codex_filesystem_key_and_unsupported_special_token_fail_closed(self):
        (Path(self.iso["codex_sys"]) / "requirements.toml").write_text(
            '[permissions.filesystem]\ndeny_reads = ["/srv/x"]\n', encoding="utf-8")
        policy = policy_deny_read.read(homes=[], platform="linux", environ={})
        self.assertEqual(len(policy.problems), 1)
        self.assertEqual(policy.problems[0].detail[0], policy_deny_read.UNKNOWN_KEY)
        (Path(self.iso["codex_sys"]) / "requirements.toml").write_text(
            '[permissions.p.filesystem]\n":root" = "deny"\n', encoding="utf-8")
        # requirements_only=False reads profiles under permissions too.
        policy2 = policy_deny_read.read(homes=[], platform="linux", environ={})
        self.assertEqual(len(policy2.problems), 1)
        self.assertEqual(policy2.problems[0].detail[0], policy_deny_read.SPECIAL)

    def test_macos_mdm_and_windows_gpo_sources(self):
        encoded = base64.b64encode(b'[permissions.filesystem]\ndeny_read = ["/corp/vault"]\n').decode()
        with mock.patch.object(policy_sources, "mdm_value",
                               side_effect=lambda k: (encoded, None) if k == "requirements_toml_base64" else (None, None)):
            policy = policy_deny_read.read(homes=[], platform="darwin", environ={})
        self.assertEqual(policy.problems, ())
        self.assertTrue(policy_deny_read.denies("/corp/vault/plan.txt", policy=policy, platform="darwin"))

        # Unreadable forced MDM preference fails closed with organization message.
        with mock.patch.object(policy_sources, "mdm_value",
                               side_effect=lambda k: (None, (policy_sources.PREFERENCE_UNREADABLE, {}))
                               if k == "requirements_toml_base64" else (None, None)):
            bad_mdm = policy_deny_read.read(homes=[], platform="darwin", environ={})
        self.assertEqual(len(bad_mdm.problems), 1)
        self.assertEqual(policy_deny_read.refusal_text(bad_mdm.problems[0]).template,
                         policy_deny_read.ORGANIZATION_UNREADABLE)

        # Windows GPO RequirementsPath pointing to a missing file fails closed.
        with mock.patch.object(policy_sources, "registry_text",
                               return_value=(str(self.tmp / "missing-req.toml"), None)):
            win_missing = policy_deny_read.read(homes=[], platform="win32", environ={})
        self.assertEqual(len(win_missing.problems), 1)
        self.assertEqual(win_missing.problems[0].detail[0], policy_sources.NAMED_MISSING)

        # Windows GPO RequirementsPath pointing to a real file succeeds (including drive-root globs).
        req_file = self.tmp / "corp-req.toml"
        req_file.write_text(
            '[permissions.filesystem]\ndeny_read = ["C:/Corp/Secrets", "C:\\\\**\\\\*.env", "C:\\\\*.pem"]\n',
            encoding="utf-8")
        with mock.patch.object(policy_sources, "registry_text", return_value=(str(req_file), None)):
            win_ok = policy_deny_read.read(homes=[], platform="win32", environ={})
        self.assertEqual(win_ok.problems, ())
        self.assertTrue(policy_deny_read.denies("c:\\corp\\secrets\\a.txt", policy=win_ok, platform="win32"))
        self.assertTrue(policy_deny_read.denies(r"C:\app\prod\.env", policy=win_ok, platform="win32"))
        self.assertTrue(policy_deny_read.denies(r"C:\root.pem", policy=win_ok, platform="win32"))
        self.assertFalse(policy_deny_read.denies(r"D:\app\prod\.env", policy=win_ok, platform="win32"))

    def test_cloud_bundle_cache_valid_and_malformed_envelope(self):
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        cache = codex_home / "cloud-config-bundle-cache.json"
        cache.write_text(json.dumps(_cloud_cache(
            req_frags=[{"id": "r1", "name": "OrgVault",
                        "contents": '[permissions.filesystem]\ndeny_read = ["/srv/cloud-secret"]\n'}]
        )), encoding="utf-8")
        policy = policy_deny_read.read(homes=[str(codex_home)], platform="linux", environ={})
        self.assertEqual(policy.problems, ())
        self.assertTrue(policy_deny_read.denies("/srv/cloud-secret/doc.pdf", policy=policy, platform="linux"))

        # Malformed envelope (missing signature) fails closed as organization cloud cache problem.
        cache.write_text(json.dumps({"signed_payload": {"version": 1}}), encoding="utf-8")
        bad = policy_deny_read.read(homes=[str(codex_home)], platform="linux", environ={})
        self.assertEqual(len(bad.problems), 1)
        self.assertEqual(bad.problems[0].detail[0], policy_sources.CACHE_INVALID)
        self.assertEqual(policy_deny_read.refusal_text(bad.problems[0]).template,
                         policy_deny_read.ORGANIZATION_UNREADABLE)

    def test_verified_personal_broken_toml_is_skipped_and_notified_once(self):
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        cfg = codex_home / "config.toml"
        cfg.write_text("not valid = [toml", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=self.home):
            policy = policy_deny_read.require("codex", codex_home=str(codex_home), environ={}, platform="darwin")
        self.assertEqual(policy.problems, ())
        self.assertEqual(policy.skipped, (("Codex", str(cfg)),))
        emitted = []
        controller = SimpleNamespace(emit=lambda event, payload: emitted.append((event, payload)))
        policy_deny_read.notify_skipped(controller, policy)
        policy_deny_read.notify_skipped(controller, policy)   # Shown only once per chat.
        self.assertEqual(len(emitted), 1)
        self.assertIn("config.toml", emitted[0][1]["text"])
        self.assertNotIn(str(self.home), emitted[0][1]["text"])


class ClaudePolicyTests(PolicyCase):
    def test_claude_managed_dropin_and_gitignore_rules(self):
        sys_dir = Path(self.iso["claude_sys"]["darwin"])
        (sys_dir / "managed-settings.json").write_text(json.dumps({
            "permissions": {"deny": ["Read(//srv/claude-secret/**)", "Grep(.env)", "Read(!.env.example)"]},
            "sandbox": {"filesystem": {"denyRead": ["~/.aws"]}},
        }), encoding="utf-8")
        drop = sys_dir / "managed-settings.d"
        drop.mkdir()
        (drop / "10-hr.json").write_text(json.dumps({
            "permissions": {"deny": ["Glob(/hr-data/**)", "LS(./payroll)"]},
        }), encoding="utf-8")
        ws = self.tmp / "workspace"
        ws.mkdir()
        policy = policy_deny_read.read(homes=[], workspace=str(ws), platform="darwin", environ={})
        self.assertEqual(policy.problems, ())
        self.assertTrue(policy_deny_read.denies("/srv/claude-secret/a.txt", policy=policy, platform="darwin"))
        self.assertTrue(policy_deny_read.denies(self.home / ".aws" / "credentials", policy=policy, platform="darwin"))
        self.assertTrue(policy_deny_read.denies(ws / "nested" / ".env", policy=policy, workspaces=(ws,),
                                                platform="darwin"))
        self.assertTrue(policy_deny_read.denies(ws / "hr-data" / "x.csv", policy=policy, workspaces=(ws,),
                                                platform="darwin"))
        self.assertTrue(policy_deny_read.denies(ws / "payroll" / "pay.txt", policy=policy, workspaces=(ws,),
                                                platform="darwin"))
        # Windows //c/... mapping
        self.assertEqual(policy_claude.to_rule("rule", "//c/Corp/Vault", "win32"), ("absolute", "C:/Corp/Vault"))

    def test_claude_bare_tool_explicit_null_and_server_trace_without_body_fail_closed(self):
        sys_dir = Path(self.iso["claude_sys"]["linux"])
        (sys_dir / "managed-settings.json").write_text(json.dumps({
            "permissions": {"deny": ["Read"]},
        }), encoding="utf-8")
        bare = policy_deny_read.read(homes=[], platform="linux", environ={})
        self.assertEqual(len(bare.problems), 1)
        self.assertEqual(bare.problems[0].detail[0], policy_claude.EVERYTHING)

        # Explicit null fails closed.
        (sys_dir / "managed-settings.json").write_text(json.dumps({"permissions": {"deny": None}}), encoding="utf-8")
        null_p = policy_deny_read.read(homes=[], platform="linux", environ={})
        self.assertEqual(len(null_p.problems), 1)
        self.assertEqual(null_p.problems[0].detail[0], policy_deny_read.BAD_VALUE)
        (sys_dir / "managed-settings.json").unlink()

        # Server-managed trace without remote-settings.json body fails closed.
        claude_dir = self.home / ".claude"
        claude_dir.mkdir()
        (claude_dir / "remote-settings.json.signature.json").write_text("{}", encoding="utf-8")
        traced = policy_deny_read.read(homes=[], claude_folder=str(claude_dir), platform="linux",
                                       environ={"CLAUDE_CONFIG_DIR": str(claude_dir)})
        self.assertEqual(len(traced.problems), 1)
        self.assertEqual(traced.problems[0].detail[0], policy_claude.SERVER_MISSING)

    def test_claude_macos_mdm_plist_and_wsl_inheritance(self):
        plist_path = Path(self.iso["mdm_dir"]) / (policy_claude.MDM_DOMAIN + ".plist")
        plist_path.write_bytes(plistlib.dumps({
            "sandbox": {"filesystem": {"denyRead": ["/corp/mdm-claude"]}},
        }))
        policy = policy_deny_read.read(homes=[], platform="darwin", environ={})
        self.assertEqual(policy.problems, ())
        self.assertTrue(policy_deny_read.denies("/corp/mdm-claude/doc.txt", policy=policy, platform="darwin"))

        # WSL inherits Windows DrvFs managed-settings.json + reg.exe query.
        wsl_dir = self.tmp / "wsl-claude"
        wsl_dir.mkdir()
        (wsl_dir / "managed-settings.json").write_text(json.dumps({
            "sandbox": {"filesystem": {"denyRead": ["/mnt/c/Secrets"]}},
        }), encoding="utf-8")
        reg_out = SimpleNamespace(
            returncode=0,
            stdout='HKEY_LOCAL_MACHINE\\SOFTWARE\\Policies\\ClaudeCode\n'
                   '    Settings    REG_SZ    {"sandbox":{"filesystem":{"denyRead":["/mnt/c/RegSecret"]}}}\n',
            stderr="")
        reg_missing = SimpleNamespace(
            returncode=1, stdout="",
            stderr="ERROR: The system was unable to find the specified registry key or value.\r\n")
        reg_denied = SimpleNamespace(returncode=1, stdout="", stderr="ERROR: Access is denied.\r\n")
        reg_unknown = SimpleNamespace(returncode=1, stdout="", stderr="")
        # Test _wsl_registry directly with fake runner.
        src = policy_claude._wsl_registry("HKEY_LOCAL_MACHINE", run=lambda *a, **k: reg_out)
        self.assertIsNotNone(src)
        self.assertIn("/mnt/c/RegSecret", src.text)
        self.assertIsNone(policy_claude._wsl_registry("HKEY_CURRENT_USER", run=lambda *a, **k: reg_missing))
        denied_src = policy_claude._wsl_registry("HKEY_LOCAL_MACHINE", run=lambda *a, **k: reg_denied)
        self.assertIsNotNone(denied_src)
        self.assertEqual(denied_src.detail[0], policy_claude.REGISTRY_UNREADABLE)
        unknown_src = policy_claude._wsl_registry("HKEY_LOCAL_MACHINE", run=lambda *a, **k: reg_unknown)
        self.assertIsNotNone(unknown_src)
        self.assertEqual(unknown_src.detail[0], policy_claude.REGISTRY_UNREADABLE)

        # WSL signature_paths includes WSL_SYSTEM and policy_sources.signature includes claude-wsl-registry.
        with mock.patch.object(policy_claude, "wsl", return_value=True), \
                mock.patch.object(policy_claude, "_wsl_registry", return_value=None):
            sig_paths = [str(p) for p in policy_claude.signature_paths(platform="linux", environ={})]
            self.assertTrue(any(str(wsl_dir) in p for p in sig_paths))
            sig = policy_sources.signature(homes=[], platform="linux", environ={})
            self.assertTrue(any(isinstance(entry, tuple) and entry and entry[0] == "claude-wsl-registry"
                                for entry in sig))


class AngeloManagedPolicyAndGateTests(PolicyCase):
    def test_angelo_denied_read_folders_enforced_and_shows_lock_chip(self):
        vault = self.tmp / "org-vault"
        vault.mkdir()
        policy = managed_policy.combine([("device", {"DeniedReadFolders": [str(vault), "/srv/*.key"]})])
        managed_policy.reset(policy)
        loaded = policy_deny_read.read(homes=[], platform="darwin", environ={})
        self.assertEqual(loaded.problems, ())
        self.assertTrue(policy_deny_read.denies(vault / "budget.csv", policy=loaded, platform="darwin"))
        self.assertTrue(policy_deny_read.denies("/srv/prod.key", policy=loaded, platform="darwin"))
        self.assertFalse(policy_deny_read.denies(self.tmp / "public.txt", policy=loaded, platform="darwin"))
        fake_modules = {
            "angelo_agent.team_account_ui": SimpleNamespace(MANAGED="Managed by your organization"),
            "angelo_agent.saved_keys_ui": SimpleNamespace(notices=lambda: []),
            "angelo_agent.version_carry_over": SimpleNamespace(attention_notices=lambda: []),
        }
        with mock.patch.dict(sys.modules, fake_modules), \
                mock.patch("angelo_agent.connection_access._team",
                           return_value=SimpleNamespace(signed_in=lambda: False)):
            notices = providers_page_model._attention(None, policy)
        self.assertTrue(any("File access rules" in lock for n in notices for lock in n.get("locks", ())))

    def test_policy_gate_allows_clean_rules_and_fails_closed_on_unreadable_policy(self):
        vault = self.tmp / "vault"
        vault.mkdir()
        managed_policy.reset(managed_policy.combine([("device", {"DeniedReadFolders": [str(vault)]})]))
        kwargs = {"env": {"CODEX_HOME": str(self.tmp / "ch")}, "cwd": str(self.tmp)}
        # Clean enforceable policy ALLOWS child process start and returns launch record.
        launch = policy_gate.check(["/usr/local/bin/codex", "app-server"], kwargs)
        self.assertIsNotNone(launch)
        self.assertEqual(launch[0], policy_gate.CODEX)

        # Unreadable/malformed org policy FAILS CLOSED at process start and on recheck (ending runtime).
        (Path(self.iso["codex_sys"]) / "requirements.toml").write_text("bad = [toml", encoding="utf-8")
        with self.assertRaises(policy_deny_read.DenyReadRefused) as caught:
            policy_gate.check(["/usr/local/bin/codex", "app-server"], kwargs)
        self.assertIsNotNone(caught.exception.i18n)

        ended = []
        fake_proc = SimpleNamespace()
        policy_gate.remember(fake_proc, launch)
        with self.assertRaises(policy_deny_read.DenyReadRefused):
            policy_gate.recheck(fake_proc, lambda: ended.append(True))
        self.assertEqual(ended, [True], "running runtime must be ended immediately on refusal")

    def test_readable_machine_policy_allows_codex_while_unreadable_machine_policy_fails_closed(self):
        from angelo_agent import gemini_subscription, policy_cache
        policy_file = self.tmp / "etc-angelo" / "policy.json"
        policy_file.parent.mkdir(parents=True)
        kwargs = {"env": {"CODEX_HOME": str(self.tmp / "ch")}, "cwd": str(self.tmp)}

        # 1. Readable Linux machine policy with non-deny settings: Gemini sees MACHINE_POLICY, Codex stays allowed.
        policy_file.write_text(json.dumps({"CustomEndpoints": []}), encoding="utf-8")
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(managed_policy, "LINUX_FILE", str(policy_file)), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANGELO_POLICY_FILE", None)
            policy_cache.reset()
            policy_cache.reload_checked(gemini_subscription._checked_read)
            _, unverified = policy_cache.machine_checked()
            _, unreadable = policy_cache.machine_unreadable()
            self.assertEqual(unverified, gemini_subscription.MACHINE_POLICY)
            self.assertFalse(unreadable)
            loaded = policy_deny_read.read(homes=[], platform="linux", environ={})
            self.assertEqual(loaded.problems, ())
            self.assertIsNotNone(policy_gate.check(["/usr/local/bin/codex", "login", "status"], kwargs))

        # 2. Readable Windows Registry key (e.g. CustomEndpoints only): Gemini sees MACHINE_POLICY, Codex allowed.
        def fake_win_readable(failed=None, opened=None):
            if opened is not None:
                opened("HKLM\\Software\\Policies\\Angelo")
            return [("device", {"CustomEndpoints": []})]

        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(managed_policy, "windows_sources", side_effect=fake_win_readable):
            policy_cache.reset()
            policy_cache.reload_checked(gemini_subscription._checked_read)
            self.assertEqual(policy_cache.machine_checked()[1], gemini_subscription.MACHINE_POLICY)
            self.assertFalse(policy_cache.machine_unreadable()[1])
            self.assertEqual(policy_deny_read.read(homes=[], platform="win32", environ={}).problems, ())

        # 3. Corrupt/unreadable machine policy file: unverified is STILL MACHINE_POLICY (a string, not True),
        # so unreadable MUST stay True and fail closed with CANT_READ for Codex too.
        policy_file.write_text("{not valid json", encoding="utf-8")
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(managed_policy, "LINUX_FILE", str(policy_file)):
            policy_cache.reset()
            policy_cache.reload_checked(gemini_subscription._checked_read)
            self.assertEqual(policy_cache.machine_checked()[1], gemini_subscription.MACHINE_POLICY)
            self.assertTrue(policy_cache.machine_unreadable()[1])
            bad = policy_deny_read.read(homes=[], platform="linux", environ={})
            self.assertEqual([p.detail[0] for p in bad.problems], [policy_sources.CANT_READ])
            with self.assertRaises(policy_deny_read.DenyReadRefused):
                policy_gate.check(["/usr/local/bin/codex", "login", "status"], kwargs)

        # 4. Unreadable personal ANGELO_POLICY_FILE without machine policy also fails closed with CANT_READ.
        policy_file.unlink()
        personal = self.tmp / "broken-personal.json"
        personal.write_text("{broken", encoding="utf-8")
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(managed_policy, "LINUX_FILE", str(policy_file)), \
                mock.patch.dict(os.environ, {"ANGELO_POLICY_FILE": str(personal)}):
            policy_cache.reset()
            policy_cache.reload_checked(gemini_subscription._checked_read)
            self.assertIs(policy_cache.machine_checked()[1], True)
            self.assertTrue(policy_cache.machine_unreadable()[1])
            bad_personal = policy_deny_read.read(homes=[], platform="linux", environ={})
            self.assertEqual([p.detail[0] for p in bad_personal.problems], [policy_sources.CANT_READ])

    def test_cloud_plan_fetch_isolation_and_cache_confirmation(self):
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        token = _jwt({"https://api.openai.com/auth": {
            "chatgpt_plan_type": "enterprise",
            "chatgpt_user_id": "u-42",
            "chatgpt_account_id": "acc-42",
        }})
        (codex_home / "auth.json").write_text(json.dumps({
            "tokens": {"id_token": token, "account_id": "acc-42"},
        }), encoding="utf-8")
        self.assertTrue(policy_cloud.capable(str(codex_home)))
        self.assertFalse(policy_cloud.confirmed(str(codex_home)))

        ws = self.tmp / "work"
        ws.mkdir()
        kwargs = {"env": {"CODEX_HOME": str(codex_home)}, "cwd": str(ws)}
        launch = policy_gate.check(["/usr/local/bin/codex", "app-server"], kwargs)
        # Startup is isolated in an empty private fetch folder, never the real workspace!
        self.assertNotEqual(kwargs["cwd"], str(ws))
        self.assertTrue(launch[4])

        # Without an unexpired cache, note_account fails closed and closes rpc.
        closed = []
        proc = policy_gate.remember(SimpleNamespace(), launch)
        rpc = SimpleNamespace(process=proc, close=lambda: closed.append(True))
        with self.assertRaises(policy_deny_read.DenyReadRefused):
            policy_gate.note_account(rpc, {"type": "chatgpt", "planType": "enterprise"})
        self.assertEqual(closed, [True])

        # Once an unexpired matching cache is present, note_account succeeds and applies its rules!
        (codex_home / "cloud-config-bundle-cache.json").write_text(json.dumps(_cloud_cache(
            req_frags=[{"id": "c1", "name": "Ent",
                        "contents": '[permissions.filesystem]\ndeny_read = ["/corp/ent-only"]\n'}],
            account_id="acc-42", user_id="u-42", expires_delta=3600,
        )), encoding="utf-8")
        self.assertTrue(policy_cloud.confirmed(str(codex_home)))
        decision = policy_gate.note_account(rpc, {"type": "chatgpt", "planType": "enterprise"})
        self.assertEqual(decision.problems, ())
        self.assertTrue(policy_deny_read.denies("/corp/ent-only/a.txt", policy=decision))

    def test_active_summary_personal_vs_org_and_non_managed_lock_chip(self):
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        personal_secret = self.tmp / "personal-secret"
        personal_secret.mkdir()
        (codex_home / "config.toml").write_text(
            '[permissions.filesystem]\ndeny_read = ["%s"]\n' % str(personal_secret).replace("\\", "\\\\"),
            encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=self.home):
            loaded = policy_deny_read.read(homes=[str(codex_home)], platform="darwin", environ={})
        self.assertEqual(loaded.problems, ())
        count, sources = policy_deny_read.active_summary(loaded, platform="darwin")
        self.assertEqual(count, 1)
        self.assertEqual(sources, ("Codex",))
        self.assertTrue(policy_deny_read.source_is_personal(personal_secret, policy=loaded, platform="darwin"))

        with mock.patch.object(policy_deny_read, "current", return_value=loaded):
            # vet_root distinguishes personal rules from org rules.
            with self.assertRaises(context_folder_roots.FolderRefused) as caught:
                context_folder_roots.vet_root(str(personal_secret))
            self.assertEqual(str(caught.exception), context_folder_roots.PERSONAL_DENIED)

            # providers_page_model._attention shows the File access rules chip even when policy.managed is False.
            fake_modules = {
                "angelo_agent.team_account_ui": SimpleNamespace(MANAGED="Managed by your organization"),
                "angelo_agent.saved_keys_ui": SimpleNamespace(notices=lambda: []),
                "angelo_agent.version_carry_over": SimpleNamespace(attention_notices=lambda: []),
            }
            unmanaged = managed_policy.Policy()
            self.assertFalse(unmanaged.managed)
            with mock.patch.dict(sys.modules, fake_modules), \
                    mock.patch("angelo_agent.connection_access._team",
                               return_value=SimpleNamespace(signed_in=lambda: False)):
                notices = providers_page_model._attention(None, unmanaged)
            self.assertTrue(any("File access rules" in lock for n in notices for lock in n.get("locks", ())))
            combined = " ".join(str(n.get("title", "")) + " " + " ".join(str(line) for line in n.get("lines", ()))
                                + " " + " ".join(n.get("locks", ())) for n in notices)
            self.assertIn("Codex", combined)
            self.assertNotIn(str(self.home), combined)
            self.assertNotIn(str(personal_secret), combined)

    def test_antigravity_provider_and_turns_enforce_policy_gate(self):
        emitted = []
        closed = []
        ctx = SimpleNamespace(workspace=str(self.tmp), state={"id": "ag-1"},
                              emit=lambda ev, payload: emitted.append((ev, payload)))
        prov = antigravity_provider.AntigravityProvider.__new__(antigravity_provider.AntigravityProvider)
        import threading
        prov._lock = threading.Lock()
        prov._connection = SimpleNamespace(process=SimpleNamespace())
        prov.close = lambda: closed.append(True)

        fake_decision = policy_deny_read.Policy((), (), (("Codex", str(self.home / ".codex/config.toml")),))
        with mock.patch.object(policy_gate, "note_projects", return_value=fake_decision) as note_mock:
            prov._enforce_policy(ctx)
        note_mock.assert_called_once()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(closed, [])

        # DenyReadRefused closes connection and re-raises.
        with mock.patch.object(policy_gate, "note_projects",
                               side_effect=policy_deny_read.DenyReadRefused(display_text.Text("bad"))):
            with self.assertRaises(policy_deny_read.DenyReadRefused):
                prov._enforce_policy(ctx)
        self.assertEqual(closed, [True])

        # Turns._turn_request rechecks policy before sending prompt and closes on refusal.
        closed2 = []
        prov2 = antigravity_provider.AntigravityProvider.__new__(antigravity_provider.AntigravityProvider)
        prov2._lock = threading.Lock()
        conn2 = SimpleNamespace(process=SimpleNamespace(), alive=lambda: True)
        prov2._connection = conn2
        prov2._session = "sid"
        prov2._admit = lambda context, turn=True: None
        prov2.close = lambda: closed2.append(True)
        owner2 = SimpleNamespace(controller=ctx)
        with mock.patch.object(policy_gate, "recheck",
                               side_effect=lambda proc, close: (close(), (_ for _ in ()).throw(
                                   policy_deny_read.DenyReadRefused(display_text.Text("bad"))))):
            with self.assertRaises(policy_deny_read.DenyReadRefused):
                prov2._turn_request("sid", "hello", None, owner2, ())
        self.assertEqual(closed2, [True])


class EnforcementSurfaceTests(PolicyCase):
    def test_file_workspace_context_folder_host_and_references_enforce_deny_read(self):
        ws = self.tmp / "ws"
        allowed_dir = ws / "allowed"
        denied_dir = ws / "secret"
        allowed_dir.mkdir(parents=True)
        denied_dir.mkdir(parents=True)
        (allowed_dir / "ok.txt").write_text("hello", encoding="utf-8")
        (denied_dir / "top_secret.txt").write_text("classified", encoding="utf-8")
        (ws / "key.secret").write_text("k", encoding="utf-8")
        # Fake 1x1 PNG inside denied_dir to test chat attachment refusal.
        img_denied = denied_dir / "ref.png"
        img_denied.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

        managed_policy.reset(managed_policy.combine([("device", {
            "DeniedReadFolders": [str(denied_dir), str(ws / "*.secret")],
        })]))

        # 1. FileWorkspace hides denied folders/files in LIST (with limits: ["deny_read"]) and refuses READ.
        fw = files.FileWorkspace(str(ws))
        listed_top = fw.execute("angelo_list_files", {"path": "."})
        top_names = [e["name"] for e in listed_top["entries"]]
        self.assertIn("allowed", top_names)
        self.assertNotIn("secret", top_names)
        self.assertNotIn("key.secret", top_names)
        self.assertEqual(listed_top.get("limits"), ["deny_read"])
        listed_allowed = fw.execute("angelo_list_files", {"path": "allowed"})
        self.assertNotIn("limits", listed_allowed)
        with self.assertRaises(policy_deny_read.Denied):
            fw.execute("angelo_read_file", {"path": "secret/top_secret.txt", "start": 0, "length": 100})
        with self.assertRaises(policy_deny_read.Denied):
            fw.execute("angelo_read_file", {"path": "key.secret", "start": 0, "length": 100})
        self.assertEqual(fw.execute("angelo_read_file", {"path": "allowed/ok.txt", "start": 0, "length": 100})["text"],
                         "hello")

        # 2. context_folder_roots.vet_root refuses attaching an org-denied folder.
        with self.assertRaises(context_folder_roots.FolderRefused) as caught:
            context_folder_roots.vet_root(str(denied_dir))
        self.assertEqual(str(caught.exception), context_folder_roots.ORG_DENIED)
        context_folder_roots.vet_root(str(ws))

        # 3. context_folder.ReadOnlyFolder omits denied paths, passes limits on LIST, and doesn't retry Denied 4x.
        ro = context_folder.ReadOnlyFolder(str(ws))
        listed_cf = context_folder.run(ro, {"action": "LIST", "path": "."}, lambda *a, **k: None)
        self.assertEqual(listed_cf.get("limits"), ["deny_read"])
        self.assertNotIn("secret", [e["name"] for e in listed_cf["entries"]])
        listed_cf_ok = context_folder.run(ro, {"action": "LIST", "path": "allowed"}, lambda *a, **k: None)
        self.assertNotIn("limits", listed_cf_ok)
        read_calls = [0]
        orig_exec = ro.execute

        def counted_exec(*args, **kwargs):
            read_calls[0] += 1
            return orig_exec(*args, **kwargs)

        with mock.patch.object(ro, "execute", side_effect=counted_exec):
            with self.assertRaises(policy_deny_read.Denied):
                context_folder._read_window(ro, "secret/top_secret.txt", 0, 50)
        self.assertEqual(read_calls[0], 1, "_read_window must fail immediately on Denied without retrying 4x")

        manifest = context_folder.manifest(ro, label="Project")
        self.assertIn("deny_read", manifest.get("limits", ()))
        names = manifest.get("top_level", ())
        self.assertTrue(any("allowed" in n for n in names))
        self.assertFalse(any("secret" in n or "key.secret" in n for n in names))
        search_secret = context_folder._search(ro, "classified")
        self.assertEqual(search_secret["hits"], [])
        self.assertIn("deny_read", search_secret["limits"])
        search_ok = context_folder._search(ro, "hello")
        self.assertEqual([h["path"] for h in search_ok["hits"]], ["allowed/ok.txt"])
        with self.assertRaises(policy_deny_read.Denied):
            ro.read_file("secret/top_secret.txt")

        # 4. context_folder_host refuses previously saved grants and reports unreadable + limits in observation().
        fake_store = SimpleNamespace(
            records=lambda cid: [{"id": "f1", "path": denied_dir, "label": "secret", "working": True}],
            writable=lambda cid, fid: denied_dir,
            readable=lambda cid, fid: denied_dir,
            get=lambda cid: denied_dir,
        )
        chat = SimpleNamespace(state={"id": "chat-org-1"}, workspace=str(ws))
        with mock.patch.object(context_folder_host, "_store", return_value=fake_store):
            self.assertIsNone(context_folder_host.working(chat))
            self.assertIsNone(context_folder_host.folder_of(chat))
            chosen, reason = context_folder_host.resolve(chat, "secret")
            self.assertIsNone(chosen)
            self.assertEqual(reason, policy_deny_read.TOOL_DENIED)
            obs = context_folder_host.observation(chat)
            self.assertEqual(obs, [{"folder": "secret", "role": "working",
                                    "unreadable": True, "limits": ["deny_read"]}])

            # context_folder_write._target returns READ_ONLY + TOOL_DENIED (not NO_WORKING) when working folder denied.
            with self.assertRaises(context_folder_write.Refusal) as w_err:
                context_folder_write._target(chat, {"path": "x.txt"})
            self.assertEqual(w_err.exception.code, "READ_ONLY")
            self.assertEqual(str(w_err.exception), policy_deny_read.TOOL_DENIED)

        # context_folder_write.said/_code and attachment_folder map Denied to READ_ONLY + TOOL_DENIED.
        denied_err = policy_deny_read.Denied("x")
        msg = context_folder_write.said(denied_err)
        self.assertEqual(msg, policy_deny_read.TOOL_DENIED)
        self.assertEqual(context_folder_write._code(msg), "READ_ONLY")
        import threading
        job_results = []
        job = attachment_folder.FolderCopyJob.__new__(attachment_folder.FolderCopyJob)
        job.host, job.call, job.workspace, job.binding = chat, SimpleNamespace(arguments={"path": "secret/top_secret.txt"}), ro, None
        job.cancelled = threading.Event()
        job.granted = lambda: True
        job._complete = lambda result: job_results.append(result)
        job._run()
        self.assertEqual(job_results, [attachment_folder.problem("READ_ONLY", policy_deny_read.TOOL_DENIED)])

        # 5. references.ReferenceStore.import_images refuses denied files with plain language and basename only.
        store = references.ReferenceStore(str(self.tmp / "refs"), "6f9d1e0c-8f4b-4b1e-9a55-3c1f0f2b6d11")
        with self.assertRaises(ValueError) as caught:
            store.import_images([str(img_denied)])
        self.assertIn("file access rule", str(caught.exception))
        self.assertIn("ref.png", str(caught.exception))
        self.assertNotIn(str(denied_dir), str(caught.exception))

    def test_policy_refusal_clears_what_no_symlink_path_leak(self):
        err = script_confinement._PythonConfined(script_confinement.POLICY, "/corp/secret/payroll.csv")
        self.assertEqual(err.what, "")
        self.assertNotIn("/corp/secret/payroll.csv", str(err))
        self.assertEqual(str(err), script_confinement.POLICY)

    def test_python_standin_confinement_refuses_policy_roots_and_globs(self):
        ws = self.tmp / "confined-ws"
        denied = ws / "restricted"
        denied.mkdir(parents=True)
        secret = denied / "data.txt"
        secret.write_text("secret", encoding="utf-8")
        glob_file = ws / "private.pem"
        glob_file.write_text("key", encoding="utf-8")
        ok_file = ws / "ok.txt"
        ok_file.write_text("ok", encoding="utf-8")

        # Exercise PolicyMatcher directly as used by script_confinement_hook.
        from angelo_agent import script_confinement_paths
        hook_checks = script_confinement_paths.make()
        matcher = policy_globs.PolicyMatcher(hook_checks)
        matcher.add([str(denied)], [policy_globs.fold(str(ws / "*.pem"))])
        self.assertTrue(matcher.holds(os.path.realpath(secret), []))
        self.assertTrue(matcher.holds(os.path.realpath(glob_file), []))
        self.assertFalse(matcher.holds(os.path.realpath(ok_file), []))
        self.assertTrue(matcher.above(os.path.realpath(ws)))


class ByokAndCoreWiringTests(unittest.TestCase):
    def test_deepseek_text_only_tool_filtering_and_qwen_international_hint(self):
        self.assertFalse(codex_text.model_allows_images(
            [{"id": "deepseek-v4-pro", "images": False}], "deepseek-v4-pro", "deepseek_api"))
        self.assertFalse(codex_text.model_allows_images([], "deepseek-v4-pro", "deepseek_api"))
        self.assertTrue(codex_text.model_allows_images([], "deepseek-flash", "deepseek_api"))
        self.assertTrue(codex_text.model_allows_images([], "qwen4-max", "qwen_api"))

        sample_tools = [
            {"name": "angelo_scene_object"},
            {"name": "angelo_view"},
            {"name": "angelo_sculpt_view"},
            {"name": "more__angelo_rig_hand_views"},
            {"name": "angelo_scene_bounds"},
        ]
        filtered = codex_text.filter_image_tools(sample_tools, images=False)
        self.assertEqual([t["name"] for t in filtered], ["angelo_scene_object", "angelo_scene_bounds"])
        self.assertEqual(codex_text.filter_image_tools(sample_tools, images=True), sample_tools)

        text_only_prompt = codex_text.codex_instructions(short_identifiers=True, deferred=False, images=False)
        self.assertIn("angelo_query", text_only_prompt)
        self.assertIn("angelo_measure", text_only_prompt)
        self.assertIn("ref_board_audit", text_only_prompt)
        self.assertNotIn("angelo_view returns scene images", text_only_prompt)

        note = provider_registry.SPECS["qwen_api"].get("endpoint_note", "")
        self.assertIn("dashscope-intl.aliyuncs.com", note)
        self.assertIn("aliyun.com", note)

        import io
        import urllib.error
        import urllib.request
        req = urllib.request.Request("https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models")
        err = urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))
        fake_opener = SimpleNamespace(open=mock.Mock(side_effect=err))
        with mock.patch("urllib.request.build_opener", return_value=fake_opener):
            with self.assertRaises(api_connections.ConnectionCheckError) as caught:
                api_connections.read_probe(req)
        msg = str(caught.exception)
        self.assertIn("Singapore", msg)
        self.assertIn("dashscope-intl.aliyuncs.com", msg)

    def test_derived_checks_action_catalog_feature_guide_and_v250_inspection(self):
        # 1. derived_checks v2.5.0 sets (mutating v2.5.0 kinds included in STACK_EDITS and excluded from *_KEEPS).
        self.assertTrue({"deformable_physics_sim", "garment_procedural_shell", "garment_sew_drape",
                         "garment_stylized_folds", "garment_trim_shade", "parametric_array_build",
                         "volume_sdf_build", "wrinkle_tension_maps"} <= derived_checks.STACK_EDITS)
        for kind in ("garment_quad_finalize", "garment_flat_retopo", "garment_procedural_shell",
                     "garment_pattern_tools", "garment_sew_drape", "garment_trim_shade", "volume_sdf_build"):
            self.assertNotIn(kind, derived_checks.UV_KEEPS)
        for kind in ("anim_space_switch", "puppet_body_pose", "tactile_hand_feel"):
            self.assertNotIn(kind, derived_checks.KEYS_KEEPS)
            self.assertNotIn(kind, derived_checks.BONE_KEEPS)
        self.assertNotIn("anim_space_switch", derived_checks.CONSTRAINT_KEEPS)
        for kind in ("scene_take_manage", "light_mixer_adjust", "light_gobo_ies"):
            self.assertNotIn(kind, derived_checks.PROPERTY_KEEPS)

        # 2. action_catalog emits target='scene_handle' for SCENE_KINDS.
        for kind in ("scene_take_manage", "light_mixer_adjust"):
            meta = action_catalog.catalog_meta(kind)
            self.assertEqual(meta["target"], "scene_handle", kind)

        # 3. feature_guide_v230 suggest keywords + instead_of nudges and codex_reference v2.5 line.
        all_suggest = " ".join(g.suggest.lower() for g in feature_guide_v230.V230_GUIDES)
        for kw in ("puppet", "tactile", "hand", "finger", "tween", "plant feet", "mirror pose",
                   "physics", "soft body", "deformable", "wrinkle", "tension", "retopo", "flat retopo",
                   "metal", "gpu"):
            self.assertIn(kw, all_suggest, f"keyword {kw!r} missing from feature_guide_v230 suggest text")
        self.assertTrue(any(g.instead_of for g in feature_guide_v230.V230_GUIDES if g.id == "garment_studio"))
        self.assertTrue(any(g.instead_of for g in feature_guide_v230.V230_GUIDES if g.id == "takes"))
        self.assertIn("v2.5:", codex_reference.lean_tool_reference())

        # 4. Read-only v250 inspection: 0 bytes when absent, compact fields & zero paths when present.
        plain_scene = {}
        plain_obj = SimpleNamespace(data={})
        self.assertEqual(scene_read_fields.v250_scene_summary(plain_scene), {})
        self.assertEqual(scene_read_fields.v250_object_markers(plain_obj), {})
        self.assertEqual(scene_settings._v250(plain_scene), {})

        rich_scene = {
            "angelo_takes_v1": json.dumps({
                "version": 1, "active_take": "Clay", "order": ["Base", "Clay"],
                "takes": {"Base": {"marked": True}, "Clay": {"marked": False}},
            }),
            "angelo_light_mixer_v1": json.dumps({
                "version": 1, "order": ["Key"],
                "channels": {"Key": {"ev": 1.0, "muted": False, "solo": True}},
            }),
        }
        v250_scene = scene_read_fields.v250_scene_summary(rich_scene)
        self.assertEqual(v250_scene["takes"]["active_take"], "Clay")
        self.assertEqual(v250_scene["takes"]["takes"], [{"name": "Base", "marked": True},
                                                        {"name": "Clay", "marked": False}])
        self.assertEqual(v250_scene["light_mixer"], [{"group": "Key", "ev": 1.0, "gain": 2.0,
                                                      "mute": False, "solo": True}])
        self.assertEqual(scene_settings._v250(rich_scene), {"v250": v250_scene})

        rich_obj = SimpleNamespace(data={
            "angelo_garment_pattern": json.dumps({"block": "tshirt", "fabric": "cotton", "panel_count": 4}),
            "angelo_wrinkle_pack_manifest": json.dumps({
                "target_mode": "SHADER_MIX", "resolution": 1024,
                "textures": {"stretch": "/secret/path/stretch.png", "compress": "/secret/path/compress.png"},
            }),
            "angelo_pose_rbf_table": json.dumps([{"bone": "upper_arm.L"}, {"bone": "upper_arm.R"}]),
            "angelo_rig_picker_v1": json.dumps({"version": 1, "buttons": [{"bone": "hand.L"}, {"bone": "foot.L"}]}),
            "angelo_deformable_sim": json.dumps({
                "role": "SOFT_BODY", "frames": 24, "compute_backend": "METAL",
                "neural_weights_active": True, "cache_path": "/secret/path/sim.cache",
            }),
            "angelo_gobo_pattern": "VENETIAN_BLINDS",
        })
        markers = scene_read_fields.v250_object_markers(rich_obj)
        self.assertEqual(markers["garment_pattern"]["block"], "tshirt")
        self.assertEqual(markers["wrinkle_pack"]["textures"], ["compress", "stretch"])
        self.assertEqual(markers["pose_rbf_count"], 2)
        self.assertEqual(markers["rig_picker_buttons"], 2)
        self.assertEqual(markers["deformable_sim"]["compute_backend"], "METAL")
        self.assertNotIn("cache_path", markers["deformable_sim"])
        self.assertNotIn("/secret/path", json.dumps(markers))
        self.assertEqual(markers["gobo_pattern"], "VENETIAN_BLINDS")

        # 5. capabilities_host._runtime_facts exposes openvdb + deformable_backend when build_options has openvdb.
        import importlib
        import angelo_agent
        had_cap = "angelo_agent.capabilities_host" in sys.modules
        had_ctx = "angelo_agent.action_context" in sys.modules
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.app = SimpleNamespace(build_options=SimpleNamespace(opensubdiv=True, openvdb=True))
        fake_mathutils = types.ModuleType("mathutils")
        fake_mathutils.Vector = tuple
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy, "mathutils": fake_mathutils}):
            cap_mod = importlib.import_module("angelo_agent.capabilities_host")
            ctx_mod = importlib.import_module("angelo_agent.action_context")
            try:
                cap_mod = importlib.reload(cap_mod)
                ctx_mod = importlib.reload(ctx_mod)
                facts = cap_mod._runtime_facts()
                self.assertTrue(facts["runtime_features"]["openvdb"])
                db = facts["runtime_features"]["deformable_backend"]
                self.assertTrue({"recommended_backend", "device_name", "neural_weights_ready"} <= set(db))

                # 6. action_context._readback scrubs __angelo_copy_<hex>_ prefixes via live-name map + regex fallback.
                staged = SimpleNamespace(name="__angelo_copy_a1b2c3d4_HeroBody", type="EMPTY")
                ctx = SimpleNamespace(objects={"h1": staged},
                                      extras={"live_names": {"h1": "HeroBody"}, "renames": {}})
                ctx_mod._LAST_CONTEXT = lambda: ctx
                rb = ctx_mod._readback(staged, {"kind": "test", "target": "h1"},
                                       note="moved __angelo_copy_a1b2c3d4_HeroBody and __angelo_copy_deadbeef_Prop")
                self.assertEqual(rb["object"], "HeroBody")
                self.assertEqual(rb["note"], "moved HeroBody and Prop")
                self.assertNotIn("__angelo_copy_", json.dumps(rb))
            finally:
                ctx_mod._LAST_CONTEXT = None
                if not had_cap and hasattr(angelo_agent, "capabilities_host"):
                    delattr(angelo_agent, "capabilities_host")
                if not had_ctx and hasattr(angelo_agent, "action_context"):
                    delattr(angelo_agent, "action_context")


if __name__ == "__main__":
    unittest.main()
