# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Who may use a Gemini subscription, which CLI file runs and with what environment, the connection's own home, and
the sign-in checks that make the person's own personal sign-in, made in Angelo, the only one a session can use."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import host_waits
from host_test_policy import environment_skip

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from fake_acp_agent import Credentials, Launcher
from angelo_agent import antigravity_cli as cli
from angelo_agent import antigravity_home as homes
from angelo_agent import antigravity_workspaces as workspaces
from angelo_agent import antigravity_signin as signin
from angelo_agent import gemini_subscription as gemini
from angelo_agent import managed_policy
from angelo_agent.display_text import Text
from angelo_agent.protocol import RpcError
from angelo_agent.team_token_store import STORE_UNREAD
from angelo_agent.team_view import AccountView, OFFLINE, RESTORING, SIGNED_IN, SIGNING_IN

INDIVIDUAL = AccountView()
POSIX = os.name != "nt"


def wait_for(predicate):
    """``predicate()`` once true: waits on the work itself, capped only against a hang (``host_waits.until``)."""
    return host_waits.until(predicate)


class Eligibility(unittest.TestCase):
    def test_an_individual_is_eligible_and_the_feed_can_turn_it_off(self):
        self.assertIsNone(gemini.eligibility(managed_policy.Policy(), INDIVIDUAL, feed=True))
        self.assertEqual(gemini.eligibility(managed_policy.Policy(), INDIVIDUAL, feed=False), gemini.FEED_OFF)

    def test_team_and_unknown_team_states_are_refused(self):
        views = [AccountView(status=RESTORING), AccountView(status=SIGNING_IN), AccountView(status=OFFLINE),
                 AccountView(status=SIGNED_IN), AccountView(status=SIGNED_IN, org_id="workspace", seat=True),
                 AccountView(seat=True), AccountView(org_id="workspace"), AccountView(org_policy={}),
                 AccountView(stored="saved"), AccountView(stored="unreadable"),
                 AccountView(message=Text(STORE_UNREAD, problem="synthetic"))]
        for team in views:
            with self.subTest(team=team):
                self.assertEqual(gemini.eligibility(managed_policy.Policy(), team, feed=True), gemini.INDIVIDUAL_ONLY)

    def test_any_organization_managed_policy_is_refused(self):
        for entries in ({"RequireAskForEdits": True}, {"AllowPersonalConnections": False},
                        {"Organization": "workspace"}, {"RequireTeamSignIn": True}, {"AllowVoice": False}):
            with self.subTest(entries=entries):
                managed = managed_policy.combine([("device policy", entries)])
                self.assertEqual(gemini.eligibility(managed, INDIVIDUAL, feed=True), gemini.INDIVIDUAL_ONLY)

    def test_the_notice_explains_and_a_refusal_keeps_the_message(self):
        policy = managed_policy.Policy()
        self.assertEqual(gemini.notice_reasons(policy, INDIVIDUAL, True), ())
        self.assertEqual(gemini.notice_reasons(policy, INDIVIDUAL, False), (gemini.INSTALL, gemini.MODEL))
        self.assertEqual(gemini.notice_reasons(policy, AccountView(seat=True), True), (gemini.INDIVIDUAL_ONLY,))
        with patch.object(gemini, "eligibility", return_value=gemini.INDIVIDUAL_ONLY), \
                self.assertRaises(RpcError) as raised:
            gemini.require_eligible()
        self.assertTrue(raised.exception.message_not_sent)
        self.assertEqual(raised.exception.i18n[0], gemini.INDIVIDUAL_ONLY)

    def test_status_is_gated_by_eligibility_and_the_feed(self):
        with patch.object(gemini, "eligibility", return_value=gemini.FEED_OFF):
            self.assertEqual(gemini.gated(gemini.MODE, gemini.CONNECTED), gemini.FEED_OFF)
            self.assertEqual(gemini.gated("claude_subscription", "Connected to Claude"), "Connected to Claude")
        with patch.object(gemini, "eligibility", return_value=None):
            self.assertEqual(gemini.gated(gemini.MODE, gemini.CONNECTED), gemini.CONNECTED)


@unittest.skipUnless(POSIX, environment_skip("POSIX owner and mode rules; Windows checks the CLI by its Authenticode "
                                             "signer and cli_windows' folder rules"))
class Provenance(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix="agy provenance "))
        self.addCleanup(lambda: shutil.rmtree(self.directory, ignore_errors=True))
        os.chmod(self.directory, 0o755)
        self.folder = self.directory / "bin"
        self.folder.mkdir(mode=0o755)
        os.chmod(self.folder, 0o755)
        self.program = self.folder / "agy"
        self.program.write_text("#!/bin/sh\n")
        os.chmod(self.program, 0o755)
        self.signed = lambda path: True

    def check(self, path, platform="linux", **kwargs):
        return cli.require_provenance(str(path), platform, signature=kwargs.pop("signature", self.signed), **kwargs)

    def test_the_real_file_runs_through_a_link(self):
        self.assertEqual(self.check(self.program), os.path.realpath(self.program))
        link = self.directory / "agy-link"
        link.symlink_to(self.program)
        self.assertEqual(self.check(link), os.path.realpath(self.program))   # Never the link's spelling.

    def test_files_and_folders_others_can_change_are_refused_up_the_whole_chain(self):
        for target, mode in ((self.program, 0o775), (self.program, 0o757), (self.folder, 0o777),
                             (self.folder, 0o775), (self.directory, 0o777)):
            with self.subTest(target=target.name, mode=oct(mode)):
                before = stat.S_IMODE(target.stat().st_mode)
                os.chmod(target, mode)
                try:
                    with self.assertRaises(RpcError):
                        self.check(self.program)
                finally:
                    os.chmod(target, before)
        for path, kwargs in ((self.folder, {}), (self.program, {"uid": os.getuid() + 12345}),
                             (self.directory / "missing", {})):
            with self.subTest(path=path.name), self.assertRaises(RpcError):
                self.check(path, **kwargs)

    def test_a_file_without_googles_signature_is_refused(self):
        for platform in ("darwin", "win32"):
            with self.subTest(platform=platform), self.assertRaises(RpcError) as raised:
                self.check(self.program, platform, signature=lambda path: False)
            self.assertEqual(raised.exception.i18n[0], gemini.UNSIGNED)
        self.assertTrue(cli.windows_signer("CN=Google LLC, O=Google LLC, L=Mountain View, S=California, C=US"))
        for subject in ("CN=Google LLC, O=Evil Google LLC", "CN=Google LLC", "O=Google LLC Ltd", ""):
            with self.subTest(subject=subject):
                self.assertFalse(cli.windows_signer(subject))
        self.assertIn('"EQHXZ8M8AV"', cli.MAC_REQUIREMENT)

    def test_versions(self):
        for text, expected in (("1.5.12\n", (1, 5, 12)), ("agy 1.6.0-rc.1", (1, 6, 0)), ("v2.0.1", (2, 0, 1)),
                               ("1.5", None), ("1.5.12.3", None), ("1.5.12\nextra", None), ("", None)):
            with self.subTest(text=text):
                self.assertEqual(cli.parse_version(text), expected)

        class Probe:
            returncode, stdout = 0, "1.5.15\n"
        with patch.object(cli, "run_cli", return_value=Probe()), self.assertRaisesRegex(RpcError, "1.5.16"):
            cli.version("/x/agy", {})
        Probe.stdout = "1.5.16\n"
        with patch.object(cli, "run_cli", return_value=Probe()):
            self.assertEqual(cli.version("/x/agy", {}), (1, 5, 16))


class Environment(unittest.TestCase):
    def test_settings_deny_every_native_action_and_allow_only_angelos_server(self):
        settings = cli.settings([("/w/a", "angelo0123456789ab"), ("/w/b", "angelofedcba987654")])
        self.assertEqual(set(settings["permissions"]["deny"]),
                         {"read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "command(*)",
                          "unsandboxed(*)"})
        self.assertEqual(settings["permissions"]["allow"], ["mcp(angelo/*)"])   # Angelo's server only, while live.
        self.assertEqual(settings["trustedWorkspaces"], ["/w/a", "/w/b"])
        self.assertEqual(cli.settings([])["permissions"]["allow"], [])   # No live launch: no server allowed.
        self.assertEqual((settings["agentMode"], settings["toolPermission"], settings["useG1Credits"]),
                         ("", "request-review", False))
        self.assertEqual(cli.acp_command("/x/agy"), ["/x/agy", "acp", "--sandbox"])

    def test_no_other_credential_profile_or_loader_reaches_the_child(self):
        base = {"PATH": "/usr/bin", "HOME": "/Users/person", "GEMINI_API_KEY": "k", "gemini_api_key": "k",
                "GOOGLE_API_KEY": "k", "AGY_ADC_AUTH": "true", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "0",
                "agy_cli_force_file_token_storage": "false", "GOOGLE_APPLICATION_CREDENTIALS": "/c.json",
                "GOOGLE_CLOUD_PROJECT": "p", "GOOGLE_GEMINI_BASE_URL": "https://x", "ANTIGRAVITY_LS_ADDRESS": "a",
                "GEMINI_MODEL": "m", "VERTEXAI_PROJECT": "p", "CLOUDSDK_CONFIG": "/c", "LANG": "en_US.UTF-8",
                "LD_PRELOAD": "/x.so", "DYLD_INSERT_LIBRARIES": "/x.dylib", "XDG_CONFIG_HOME": "/Users/person/.config",
                "APPDATA": "C:/Users/person/AppData/Roaming", "LOCALAPPDATA": "C:/Users/person/AppData/Local",
                "NODE_OPTIONS": "--require x"}
        home = Path("/private/home")
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform=platform):
                env = cli.environment(base, home, "/usr/bin/agy", platform=platform)
                self.assertEqual(env["HOME"], str(home))
                self.assertEqual(env["LANG"], "en_US.UTF-8")
                self.assertEqual(env.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE"), "1")
                self.assertNotIn("agy_cli_force_file_token_storage", env)
                self.assertNotIn("SSH_CONNECTION", env)
                leaked = [n for n in env if n != "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"
                          and n.upper().startswith(("GEMINI", "GOOGLE", "AGY", "ANTIGRAVITY", "VERTEX",
                                                    "CLOUDSDK", "LD_", "DYLD_", "NODE_OPTIONS"))]
                self.assertEqual(leaked, [])
                profile = [env.get(n) for n in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                                                "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME") if n in env]
                self.assertTrue(profile and all(value.startswith(str(home)) for value in profile))
                self.assertEqual("USERPROFILE" in env, platform == "win32")


class Home(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="angelo accounts ")
        self.addCleanup(lambda: shutil.rmtree(self.directory, ignore_errors=True))
        self.identity = str(uuid.uuid4())

    def test_each_sign_in_gets_a_new_home_and_only_the_marked_one_is_used(self):
        first, home_a = homes.new_home(self.directory, self.identity)
        second, home_b = homes.new_home(self.directory, self.identity)
        self.assertNotEqual(home_a, home_b)
        self.assertIsNone(homes.home(self.directory, self.identity))   # No mark yet.
        homes.write_mark(self.directory, self.identity, second)
        self.assertEqual(homes.home(self.directory, self.identity), home_b)
        lease = workspaces.open_launch(home_b, cli.launch_id())
        target = home_b / ".gemini" / "antigravity-cli" / "settings.json"
        self.assertEqual(json.loads(target.read_text()), cli.settings([(lease.workspace, lease.launch)]))
        target.write_text(json.dumps({"toolPermission": "always-proceed"}))
        again = workspaces.open_launch(home_b, cli.launch_id())   # Angelo's settings again, whatever was saved.
        both = sorted([(lease.workspace, lease.launch), (again.workspace, again.launch)], key=lambda live: live[1])
        self.assertEqual(json.loads(target.read_text()), cli.settings(both))
        for ended in (again, lease):   # Released off the caller's thread (r38 SHOULD 2): done before retiring.
            ended.release()
            self.assertTrue(ended.done.wait(host_waits.CAP_S))
        self.assertTrue(homes.retire(self.directory, self.identity))
        self.assertIsNone(homes.home(self.directory, self.identity))

    def test_a_removal_that_cannot_finish_is_written_down_and_retried(self):
        kept, home = homes.new_home(self.directory, self.identity)
        stale, _ = homes.new_home(self.directory, self.identity)
        homes.write_mark(self.directory, self.identity, kept)
        note = Path(self.directory) / homes.FAMILY / ("%s.retry" % self.identity)
        with patch.object(homes, "_remove", return_value=False):   # A file another program holds open.
            self.assertFalse(homes.retire(self.directory, self.identity, [stale]))
        self.assertTrue(note.exists())
        later, _ = homes.new_home(self.directory, self.identity)   # Made after the note: never swept.
        homes.sweep(self.directory, busy={self.identity})
        self.assertTrue(note.exists())   # A connection signing in now is left alone.
        homes.sweep(self.directory)
        self.assertFalse(note.exists())
        self.assertEqual(sorted(homes.generations(self.directory, self.identity)), sorted([kept, later]))
        self.assertEqual(homes.home(self.directory, self.identity), home)
        with patch.object(homes, "_remove", return_value=False):
            self.assertFalse(homes.retire(self.directory, self.identity))
        homes.sweep(self.directory)
        self.assertFalse((Path(self.directory) / homes.FAMILY / self.identity).exists())
        self.assertFalse(note.exists())

    @unittest.skipUnless(POSIX, environment_skip("POSIX symbolic links, which an unprivileged Windows account "
                                                 "cannot make"))
    def test_links_never_lead_out_of_the_connection(self):
        other = str(uuid.uuid4())
        generation, home = homes.new_home(self.directory, other)
        homes.write_mark(self.directory, other, generation)
        folder = Path(self.directory) / homes.FAMILY
        (folder / self.identity).symlink_to(folder / other)   # A connection folder that is a link.
        self.assertIsNone(homes.home(self.directory, self.identity))
        with self.assertRaises(OSError):
            homes.new_home(self.directory, self.identity)
        (folder / self.identity).unlink()
        mine, own = homes.new_home(self.directory, self.identity)
        (own.parent / homes.MARK).symlink_to(folder / other / homes.MARK)   # A mark that is a link.
        self.assertIsNone(homes.read_mark(self.directory, self.identity))
        (own.parent / homes.MARK).unlink()
        homes.write_mark(self.directory, self.identity, mine)
        settings = own / ".gemini"
        settings.symlink_to(home / ".gemini" if (home / ".gemini").exists() else Path(self.directory))
        with self.assertRaises(OSError):
            workspaces.open_launch(own, cli.launch_id())   # A redirected settings folder is never written through.
        settings.unlink()
        os.chmod(own, 0o777)
        self.assertIsNone(homes.home(self.directory, self.identity))   # Another account could change it.
        os.chmod(own, 0o700)
        for bad in ("../x", "not-a-uuid"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                homes.connection_folder(self.directory, bad)


class SignIn(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="angelo accounts ")
        self.addCleanup(lambda: shutil.rmtree(self.directory, ignore_errors=True))
        self.identity = str(uuid.uuid4())
        self.settings = {"connection_id": self.identity, "auth_directory": self.directory}
        for patcher in (patch.object(cli, "find", return_value="/opt/agy/agy"),
                        patch.object(cli, "version", return_value=(1, 5, 16)),
                        patch.object(managed_policy, "current", return_value=managed_policy.Policy()),
                        patch("angelo_agent.remote_features.enabled", return_value=True),
                        patch.object(gemini, "_live_team", return_value=AccountView())):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(signin._revoked.clear)

    def run_with(self, credentials, function, **options):
        launcher = Launcher(credentials)
        with patch("angelo_agent.cli_runtime.launch", launcher):
            try:
                return function(self.settings, self.directory, **options), launcher
            except RpcError as error:
                return (error.i18n[0] if getattr(error, "i18n", None) else str(error), False), launcher

    def test_a_personal_sign_in_in_an_isolated_home_connects(self):
        credentials = Credentials()
        (status, logged_in), launcher = self.run_with(credentials, signin.sign_in)
        self.assertEqual((status, logged_in), (gemini.CONNECTED, True))
        self.assertEqual(credentials.authenticated, ["oauth-personal"])   # Never another method.
        home = homes.home(self.directory, self.identity)
        self.assertEqual(launcher.agents[0].home, str(home))
        self.assertNotIn(launcher.agents[-1].home, [a.home for a in launcher.agents[:-1]])   # The probe's own home.
        self.assertTrue(all(cmd == ["/opt/agy/agy", "acp", "--sandbox"] for cmd in launcher.commands))
        self.assertTrue(wait_for(lambda: all(agent.terminated for agent in launcher.agents)))
        (status, logged_in), _ = self.run_with(credentials, signin.status)
        self.assertEqual((status, logged_in), (gemini.CONNECTED, False))   # A check never reports a new login.
        self.assertFalse(signin.running())   # Every ended process leaves the registry (nothing left to end).
        self.assertEqual(signin._running, {})

    def test_a_sign_in_that_already_reaches_a_fresh_home_is_refused_without_signing_in(self):
        credentials = Credentials(shared=True)
        credentials.sign_in("/somewhere/else", "oauth-business")
        status, _ = self.run_with(credentials, signin.sign_in)[0]
        self.assertEqual(status, gemini.ISOLATION)
        self.assertEqual(credentials.authenticated, ["oauth-business"])
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))

    def test_a_shared_store_found_after_the_sign_in_is_refused_and_never_logged_out(self):
        credentials = Credentials(shared=True)
        status, _ = self.run_with(credentials, signin.sign_in)[0]
        self.assertEqual(status, gemini.ISOLATION)
        self.assertEqual(credentials.logouts, 0)   # The shared store holds the person's other sign-ins.
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))

    def test_shared_os_keyring_is_bypassed_when_file_token_storage_is_forced(self):
        """agy 1.5.16+ defaults to the shared OS keyring (Windows Credential Manager / macOS Keychain)
        unless AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 is set. With an external OS keyring login already present,
        Angelo's sign-in and status checks stay isolated in the connection's private home without touching
        the shared keyring."""
        from fake_acp_agent import FakeAgent

        keyring_creds = Credentials(shared=True)
        keyring_creds.sign_in("/external/cli", "oauth-personal")
        file_creds = Credentials(shared=False)
        agents = []

        def launch_like_agy_1_5_16(command, *, env=None, **_kwargs):
            use_file = (env or {}).get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") in ("1", "true")
            agent = FakeAgent(file_creds if use_file else keyring_creds, env or {})
            agents.append(agent)
            return agent

        with patch("angelo_agent.cli_runtime.launch", launch_like_agy_1_5_16):
            status, logged_in = signin.sign_in(self.settings, self.directory)
            self.assertEqual((status, logged_in), (gemini.CONNECTED, True))
            status, logged_in = signin.status(self.settings, self.directory)
            self.assertEqual((status, logged_in), (gemini.CONNECTED, False))
        self.assertTrue(agents and all(a.env.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") == "1" for a in agents))
        self.assertEqual(keyring_creds.logouts, 0)
        self.assertTrue(keyring_creds.signed_in("/external/cli"))   # External OS keyring untouched.

    def test_status_never_launches_without_the_mark_and_invalidates_it_when_the_check_fails(self):
        credentials = Credentials()
        (status, _), launcher = self.run_with(credentials, signin.status)
        self.assertEqual((status, launcher.agents), (gemini.NOT_CONNECTED, []))
        self.run_with(credentials, signin.sign_in)
        credentials.signed.clear()   # Signed out outside Angelo (its token revoked).
        (status, logged_in), _ = self.run_with(credentials, signin.status)
        self.assertEqual((status, logged_in), (gemini.NOT_CONNECTED, False))
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))
        self.run_with(credentials, signin.sign_in)
        credentials.shared = True   # The CLI's store became shared after the sign-in (an update, say).
        credentials.signed.add("*")
        status, _ = self.run_with(credentials, signin.status)[0]
        self.assertEqual(status, gemini.ISOLATION)
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))   # The binding is invalidated.

    def test_a_cancelled_or_removed_attempt_never_publishes_its_mark(self):
        credentials = Credentials()
        status, _ = self.run_with(credentials, signin.sign_in, cancelled=lambda: True)[0]
        self.assertEqual(status, gemini.SIGN_IN_FAILED)
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))
        original = credentials.sign_in

        def removed_meanwhile(home, method):   # The connection is removed while the browser is open.
            original(home, method)
            signin.revoke(self.identity)
        credentials.sign_in = removed_meanwhile
        status, _ = self.run_with(credentials, signin.sign_in)[0]
        self.assertEqual(status, gemini.SIGN_IN_FAILED)
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))

    def test_an_ineligible_person_is_refused_before_anything_starts(self):
        for team in (AccountView(status=SIGNED_IN, seat=True), AccountView(org_id="workspace")):
            with self.subTest(team=team), patch.object(gemini, "_live_team", return_value=team):
                status, launcher = self.run_with(Credentials(), signin.sign_in)
                self.assertEqual(status, (gemini.INDIVIDUAL_ONLY, False))
                self.assertEqual(launcher.agents, [])

    def test_sign_out_removes_the_connections_folder_and_never_logs_out(self):
        credentials = Credentials()
        self.run_with(credentials, signin.sign_in)
        self.run_with(credentials, signin.sign_out)
        self.assertEqual(credentials.logouts, 0)
        self.assertFalse((Path(self.directory) / homes.FAMILY / self.identity).exists())
        self.assertFalse(signin.signed_in_here(self.directory, self.identity))

    def test_no_home_outlives_its_sign_in(self):
        credentials = Credentials()
        self.run_with(credentials, signin.sign_in)
        first = homes.generations(self.directory, self.identity)
        self.run_with(credentials, signin.sign_in)   # A new sign-in: the earlier home goes.
        kept = homes.read_mark(self.directory, self.identity)["generation"]
        self.assertEqual(homes.generations(self.directory, self.identity), [kept])
        self.assertNotIn(kept, first)
        status, _ = self.run_with(credentials, signin.sign_in, cancelled=lambda: True)[0]   # One that didn't finish.
        self.assertEqual((status, homes.generations(self.directory, self.identity)), (gemini.SIGN_IN_FAILED, []))
        self.run_with(credentials, signin.sign_in)
        credentials.signed.clear()
        self.run_with(credentials, signin.status)   # Signed out: its home goes with the mark.
        self.assertEqual(homes.generations(self.directory, self.identity), [])
        family = Path(self.directory) / homes.FAMILY
        # No probe home stays either, nor a refusal note for a generation that is gone; the connection's fence
        # lock file stays (a lock file other Angelo processes may hold is never deleted under them).
        self.assertEqual(sorted(p.name for p in family.iterdir()), [self.identity, self.identity + ".lock"])

    def test_raw_agent_errors_never_reach_the_page(self):
        from angelo_agent import authentication
        from angelo_agent.antigravity_rpc import AcpEnded, AcpError
        for error, template in ((AcpError(-32603, "quota for someone@example.com"), gemini.PROTOCOL),
                                (AcpEnded("disconnected", "stderr: someone@example.com"), gemini.SIGN_IN_FAILED),
                                (OSError("/Users/someone/agy: busy"), gemini.SIGN_IN_FAILED),
                                (RuntimeError("someone@example.com"), gemini.SIGN_IN_FAILED)):
            with self.subTest(error=type(error).__name__), patch.object(signin, "status", side_effect=error):
                status, logged_in = authentication.gemini_exchange(self.settings, self.directory, False)
                self.assertEqual((status.template, logged_in), (template, False))
                self.assertNotIn("someone", status)


def setUpModule():   # This computer's own policy sources are never these tests' (antigravity_fixtures).
    global _restore_policy_sources
    from antigravity_fixtures import isolate_policy_sources
    _restore_policy_sources = isolate_policy_sources()


def tearDownModule():
    _restore_policy_sources()


if __name__ == "__main__":
    unittest.main()
