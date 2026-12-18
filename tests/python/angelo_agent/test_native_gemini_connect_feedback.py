# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Preferences Connect Gemini progress/error feedback, console diagnostics, and Windows ACLs."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import io
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ADDON_PARENT = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))


class GeminiConnectFeedbackTests(unittest.TestCase):
    def test_refusal_code_and_own_refusal_parts_preserve_fields_and_exclude_non_refusals(self):
        from angelo_agent import gemini_subscription as gemini
        from angelo_agent.display_text import Text

        self.assertEqual(gemini.refusal_code(gemini.ISOLATION), "ISOLATION")
        self.assertEqual(gemini.refusal_code(Text(gemini.UNSIGNED, path="C:/agy.exe")), "UNSIGNED")
        template, fields = gemini.own_refusal_parts(Text(gemini.UNTRUSTED_FILE, path="C:/agy.exe"))
        self.assertEqual(template, gemini.UNTRUSTED_FILE)
        self.assertEqual(fields, {"path": "C:/agy.exe"})
        for non_refusal in (gemini.MODE, gemini.TERMS, gemini.NAME, gemini.CONNECTED, gemini.NOT_CONNECTED):
            self.assertEqual(gemini.own_refusal_parts(non_refusal), (None, {}))
            self.assertIsNone(gemini.refusal_code(non_refusal))

    def test_gemini_exchange_logs_safe_reason_code_for_login_and_status_checks(self):
        from angelo_agent import antigravity_signin, authentication, gemini_subscription as gemini
        from angelo_agent.antigravity_rpc import AcpError
        from angelo_agent.antigravity_session import Refused

        cases = (
            (True, "sign-in", gemini.failure(gemini.ISOLATION), "ISOLATION"),
            (True, "sign-in", gemini.failure(gemini.UNSIGNED, path="C:\\Users\\secret\\agy.exe"), "UNSIGNED"),
            (True, "sign-in", Refused(gemini.NO_PERSONAL), "NO_PERSONAL"),
            (True, "sign-in", AcpError(-32603, "secret@example.com"), "PROTOCOL"),
            (False, "status check", gemini.failure(gemini.ISOLATION), "ISOLATION"),
            (False, "status check", OSError("C:\\Users\\secret\\profile"), "OSError"),
        )
        for login, expected_kind, error, expected_code in cases:
            buf = io.StringIO()
            target = "sign_in" if login else "status"
            with self.subTest(login=login, code=expected_code), \
                 patch.object(antigravity_signin, target, side_effect=error), \
                 redirect_stdout(buf):
                status, logged_in = authentication.gemini_exchange(
                    {"connection_id": "11111111-1111-1111-1111-111111111111"}, "/tmp", login=login
                )
            self.assertFalse(logged_in)
            out = buf.getvalue()
            self.assertIn(expected_kind, out)
            self.assertIn(expected_code, out)
            self.assertNotIn("secret", out)

    def test_gemini_login_starts_in_checking_and_switches_to_browser_only_on_callback(self):
        import threading
        from angelo_agent import antigravity_signin, authentication

        seen_before = []
        seen_after = []
        entered = threading.Event()
        release = threading.Event()

        def fake_sign_in(_settings, _state_dir, _cancelled, on_browser=None):
            seen_before.append(auth.status.get("cid"))
            entered.set()
            release.wait(2.0)
            if on_browser is not None:
                on_browser()
            seen_after.append(auth.status.get("cid"))
            return "Connected to Gemini (personal Google account)", True

        auth = authentication.NativeAuthentication()
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(antigravity_signin, "sign_in", side_effect=fake_sign_in):
            auth.start(authentication.GEMINI, {"connection_id": "cid"}, tmp, login=True, identity="cid")
            self.assertTrue(entered.wait(2.0))
            self.assertEqual(seen_before, ["Checking native sign-in…"])
            release.set()
            for _ in range(50):
                if auth.pump():
                    break
                import time
                time.sleep(0.02)
        self.assertEqual(seen_after, ["Complete sign-in in your browser…"])

    def test_providers_page_connect_row_shows_progress_cancel_and_coral_failure_with_api_key_fallback(self):
        from angelo_agent import connect_settle, first_run, gemini_subscription as gemini, providers_page_groups

        self.assertIn("quick_connect_cancel", connect_settle.AI_PROVIDERS)
        spec = first_run.CONNECT[gemini.MODE]
        offer = {"mode": gemini.MODE, "signed_in": False}
        fake_qc = types.SimpleNamespace(
            flow=lambda _mode: {"phase": "signing_in", "token": "tok1", "reason": "", "fields": {}},
            feedback=lambda _mode, item: "Finish signing in with your personal Google account in your browser…",
        )
        with patch.dict(sys.modules, {"angelo_agent.quick_connect": fake_qc}):
            row = providers_page_groups.connect_row(gemini.MODE, offer, spec)
        self.assertEqual(row["chip"], ("Waiting for sign-in…", "muted", True))
        self.assertEqual(row["buttons"], [("Cancel", "quick_connect_cancel", (gemini.MODE, "tok1"), "secondary")])
        self.assertIn("Finish signing in", row["lines"][0])

        failed_qc = types.SimpleNamespace(
            flow=lambda _mode: {"phase": "failed", "token": "tok2", "reason": gemini.ISOLATION, "fields": {}},
            feedback=lambda _mode, item: item["reason"],
        )
        with patch.dict(sys.modules, {"angelo_agent.quick_connect": failed_qc}):
            row = providers_page_groups.connect_row(gemini.MODE, offer, spec)
            claude_row = providers_page_groups.connect_row(
                "claude_subscription", {"mode": "claude_subscription", "signed_in": False},
                first_run.CONNECT["claude_subscription"],
            )
        self.assertEqual(row["chip"], ("Not connected", "coral", False))
        self.assertEqual(row["facts"], [("alert", gemini.ISOLATION, "coral")])
        self.assertEqual([b[1] for b in row["buttons"]], ["quick_connect", "add", "dismiss_suggestion"])
        self.assertEqual(row["buttons"][1], ("Use an API key", "add", ("CODING", "GOOGLE"), "secondary"))
        self.assertEqual([b[1] for b in claude_row["buttons"]], ["quick_connect", "dismiss_suggestion"])

    def test_providers_page_keeps_running_connect_row_visible_without_duplicate_record(self):
        from angelo_agent import gemini_subscription as gemini, providers_page_model as model
        from angelo_agent.connections import ConnectionStore

        with tempfile.TemporaryDirectory() as tmp:
            store = ConnectionStore(tmp)
            rec = store.add("GOOGLE", "SUBSCRIPTION", reuse_native=False, group="CODING")
            fake_ui = types.SimpleNamespace(
                state_directory=lambda: tmp,
                _authentication=types.SimpleNamespace(status={}),
            )
            running_flow = {"phase": "signing_in", "token": "tok9", "record": rec["id"], "created": True,
                            "reason": "", "fields": {}}
            fake_qc = types.SimpleNamespace(
                active_flows=lambda: {gemini.MODE: running_flow},
                flow=lambda mode: running_flow if mode == gemini.MODE else None,
                feedback=lambda _m, _f: "Finish signing in with your personal Google account in your browser…",
            )
            with patch.dict(sys.modules, {"angelo_agent.quick_connect": fake_qc}), \
                 patch.object(model, "enabled_in_feed", return_value=True), \
                 patch.object(gemini, "offerable", return_value=True):
                self.assertEqual(model.visible_records(fake_ui, store), [],
                                 "In-flight created record must not duplicate into Coding agents or collapse first_run")
                rows = model.connect_rows(fake_ui, store)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["chip"], ("Waiting for sign-in…", "muted", True))
            self.assertEqual(rows[0]["buttons"][0][1], "quick_connect_cancel")

    def test_press_lands_delegates_to_connect_settle_only(self):
        from angelo_agent import connect_settle, providers_page_layout

        tracker = types.SimpleNamespace(lands=lambda x, y, action=None: (x, y, action) == (10, 10, "quick_connect"))
        with patch.object(connect_settle, "tracker", return_value=tracker):
            self.assertTrue(providers_page_layout.press_lands(object(), 10, 10, ("quick_connect", "gemini_subscription")))
            self.assertFalse(providers_page_layout.press_lands(object(), 5, 5, ("quick_connect", "gemini_subscription")))

    def test_antigravity_home_windows_new_home_heals_existing_dir_and_cleans_up_on_acl_error(self):
        from angelo_agent import antigravity_home, owned_paths, windows_private

        with tempfile.TemporaryDirectory() as tmp:
            cid = "11111111-1111-1111-1111-111111111111"
            created = []
            # First: existing root dir with non-private ACL gets healed via make_private.
            root = Path(tmp) / antigravity_home.FAMILY
            root.mkdir()
            private_calls = {"n": 0}

            def fake_private(path, directory=True):
                private_calls["n"] += 1
                # Report existing root as not private once, then private after healing.
                return Path(path) != root or private_calls["n"] > 1

            with patch.object(antigravity_home, "_is_windows", return_value=True), \
                 patch.object(owned_paths, "require_writable", side_effect=lambda p: Path(p)), \
                 patch.object(windows_private, "make_private", side_effect=lambda p, directory=True: created.append((Path(p), directory))), \
                 patch.object(windows_private, "private", side_effect=fake_private):
                generation, home = antigravity_home._new_home(tmp, cid)
            self.assertTrue(home.is_dir())
            self.assertEqual(home.name, generation)
            paths = [p for p, _ in created]
            self.assertIn(root, paths)
            self.assertIn(home, paths)

            # Second: if make_private fails on the new home dir, the empty dir is removed (no orphan).
            cid2 = "22222222-2222-2222-2222-222222222222"
            before_dirs = set((root / cid2).iterdir()) if (root / cid2).exists() else set()

            def fail_on_leaf(path, directory=True):
                if Path(path).parent == root / cid2:
                    raise OSError("ACL denied")

            with patch.object(antigravity_home, "_is_windows", return_value=True), \
                 patch.object(owned_paths, "require_writable", side_effect=lambda p: Path(p)), \
                 patch.object(windows_private, "make_private", side_effect=fail_on_leaf), \
                 patch.object(windows_private, "private", return_value=True):
                with self.assertRaises(OSError):
                    antigravity_home._new_home(tmp, cid2)
            after_dirs = set((root / cid2).iterdir()) if (root / cid2).exists() else set()
            self.assertEqual(after_dirs, before_dirs)

    def test_failed_and_running_gemini_connect_rows_fit_at_every_width(self):
        from angelo_agent import card_kit as kit, first_run, gemini_subscription as gemini
        from angelo_agent import providers_page_groups, providers_page_layout as page
        from test_native_notice_cards import FakeView

        spec = first_run.CONNECT[gemini.MODE]
        offer = {"mode": gemini.MODE, "signed_in": False}
        for flow, expected_actions in (
            ({"phase": "signing_in", "token": "t1", "reason": "", "fields": {}}, {"quick_connect_cancel"}),
            ({"phase": "failed", "token": "t2", "reason": gemini.ISOLATION, "fields": {}}, {"quick_connect", "add"}),
        ):
            fake_qc = types.SimpleNamespace(
                flow=lambda _m, f=flow: f,
                feedback=lambda _m, item: item["reason"] or spec["phases"]["signing_in"],
            )
            with patch.dict(sys.modules, {"angelo_agent.quick_connect": fake_qc}):
                row = providers_page_groups.connect_row(gemini.MODE, offer, spec)
            built = {
                "hero": {"title": "AI Providers", "purpose": "The accounts Angelo's agent works with."},
                "attention": [], "team": None,
                "sections": [{"title": "Coding agents", "description": "Models that work in Angelo.", "rows": [row]}],
                "trust": "Keys stay private.",
            }
            for width in (1100, 520, 380):
                plan = page.layout(FakeView(), built, width, 2000, 1.0, kit.UiState())
                x, _, w, _ = plan.card
                self.assertTrue(expected_actions.issubset({a for _, a, _ in plan.hits}), (flow["phase"], width))
                for op in plan.ops:
                    if op[0] == "text":
                        self.assertLessEqual(op[2] + FakeView.measure(op[1], op[4], 1), x + w + 1, (width, op[1]))

    def test_quick_connect_lifecycle_hardening_and_redraws(self):
        from angelo_agent import antigravity_signin, gemini_subscription as gemini
        from angelo_agent.display_text import Text
        from test_native_first_run import FakeUI, fake_bpy

        redraws = []
        fake_host = types.SimpleNamespace(_model_cache=[99.0, "stale"])
        fake_prefs = types.SimpleNamespace(redraw=lambda: redraws.append(True))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {
            **fake_bpy(),
            "angelo_agent.providers_page_host": fake_host,
            "angelo_agent.preferences_ui": fake_prefs,
        }):
            sys.modules.pop("angelo_agent.quick_connect", None)
            qc = importlib.import_module("angelo_agent.quick_connect")
            self.addCleanup(lambda: (qc.reset(), sys.modules.pop("angelo_agent.quick_connect", None)))

            # 1. Start + duplicate start no-op returns False + failure redraws Preferences.
            ui = FakeUI(tmp, {})
            with patch.object(gemini, "eligibility", return_value=None), patch.object(gemini, "installed", return_value=True):
                self.assertTrue(qc.start(ui, ui.controller, gemini.MODE))
                self.assertFalse(qc.start(ui, ui.controller, gemini.MODE))
            self.assertEqual(fake_host._model_cache, [0.0, None])
            self.assertEqual(len(redraws), 1)
            identity = next(iter(ui.store.records))
            fake_host._model_cache[:] = [100.0, "stale2"]
            ui._authentication.finish(identity, Text(gemini.UNSIGNED, path="C:/agy.exe"))
            with patch.object(antigravity_signin, "sign_out_later"):
                self.assertTrue(qc.pump(ui))
            self.assertEqual(fake_host._model_cache, [0.0, None])
            self.assertEqual(len(redraws), 2)
            self.assertEqual(qc.flow(gemini.MODE)["phase"], "failed")
            self.assertEqual(qc.flow(gemini.MODE)["reason"], gemini.UNSIGNED)
            self.assertEqual(qc.flow(gemini.MODE)["fields"], {"path": "C:/agy.exe"})

            # 2. feedback() tolerates mismatched placeholder fields.
            self.assertIn("{missing}", qc.feedback(gemini.MODE, {"phase": "failed", "reason": "Err {missing}", "fields": {}}))

            # 3. start() rolls back _flows and created record if initial _advance raises.
            qc.reset()
            ui2 = FakeUI(tmp + "_rb", {})
            with patch.object(ui2._authentication, "start", side_effect=RuntimeError("boom")), \
                 patch.object(antigravity_signin, "sign_out_later"), \
                 patch.object(gemini, "eligibility", return_value=None), patch.object(gemini, "installed", return_value=True):
                with self.assertRaises(RuntimeError):
                    qc.start(ui2, ui2.controller, gemini.MODE)
            self.assertIsNone(qc.flow(gemini.MODE))
            self.assertEqual(ui2.store.records, {})

            # 4. Pre-existing startup status check on an existing UUID record triggers login once when signed out.
            ui3 = FakeUI(tmp + "_wait", {})
            existing = ui3.store.add("GOOGLE", "SUBSCRIPTION", reuse_native=False, group="CODING")
            ui3._authentication.running.add(existing["id"])
            ui3._authentication.status[existing["id"]] = "Checking native sign-in…"
            with patch.object(gemini, "eligibility", return_value=None), patch.object(gemini, "installed", return_value=True):
                self.assertTrue(qc.start(ui3, ui3.controller, gemini.MODE))
            self.assertEqual(ui3._authentication.started, [])
            ui3._authentication.finish(existing["id"], "Not connected")
            qc.pump(ui3)
            self.assertEqual(ui3._authentication.started, [(gemini.MODE, existing["id"], True)])

            # 5. cancel() returns True and never prints raw OSError paths.
            buf = io.StringIO()
            with patch.object(ui3.store, "remove", side_effect=OSError("/Users/secret/path")), redirect_stdout(buf):
                self.assertTrue(qc.cancel(ui3, gemini.MODE))
            self.assertNotIn("secret", buf.getvalue())

            # 6. _bind invalidates cached empty catalog [] on retry and fails cleanly on empty catalog result.
            qc.reset()
            ui4 = FakeUI(tmp + "_cat", {"claude_subscription": "Connected to Claude"})
            invalidated = []
            ui4.catalog = types.SimpleNamespace(
                entries={}, errors={}, loading=set(),
                invalidate=lambda cid: (invalidated.append(cid), ui4.catalog.entries.pop(cid, None), ui4.catalog.errors.pop(cid, None)),
            )
            rec4 = ui4.store.add("ANTHROPIC", "SUBSCRIPTION", reuse_native=True, group="CODING")
            ui4.catalog.entries[rec4["id"]] = []   # Stale empty list from earlier failed catalog.
            qc.start(ui4, ui4.controller, "claude_subscription")
            self.assertIn(rec4["id"], invalidated)
            ui4.catalog.entries[rec4["id"]] = []   # Completed empty catalog with no error.
            qc.pump(ui4)
            self.assertEqual(qc.flow("claude_subscription")["phase"], "failed")
            self.assertIn("no models", qc.flow("claude_subscription")["reason"])

            # 7. _advance_key_form never binds a non-key subscription record.
            qc.reset()
            ui5 = FakeUI(tmp + "_kf", {"claude_subscription": "Connected to Claude"})
            qc.watch_key_form(ui5, ui5.controller)
            ui5.store.add("ANTHROPIC", "SUBSCRIPTION", reuse_native=True, group="CODING")
            qc.pump(ui5)
            self.assertEqual(ui5.bound, [])
            qc.clear_key_form()

    def test_catalog_refresh_does_not_leak_loading_on_mkdir_error(self):
        from angelo_agent import catalogs, owned_paths

        with tempfile.TemporaryDirectory() as tmp:
            cat = catalogs.ModelCatalogs(tmp)
            rec = {"id": "c1", "mode": "claude_subscription"}
            with patch.object(owned_paths, "require_writable", side_effect=PermissionError("refused")):
                with self.assertRaises(PermissionError):
                    cat.refresh(rec, {})
            self.assertNotIn("c1", cat.loading)

    def test_add_connection_sheet_offers_connect_gemini_above_key_tracks_version_and_restores_offer(self):
        import angelo_agent
        from angelo_agent import card_kit as kit, gemini_subscription as gemini, saved_keys_ui
        from angelo_agent.connections import ConnectionStore
        from test_native_notice_cards import FakeView

        with tempfile.TemporaryDirectory() as tmp:
            store = ConnectionStore(tmp)
            store.dismiss_native(gemini.MODE)
            self.assertIn(gemini.MODE, store.ignored_native_modes)

            calls, closed, key_form_cleared = [], [], []
            fake_ui = types.SimpleNamespace(
                connections=lambda: store,
                methods=lambda _g, _p: ("API_KEY",),
                spec_for=lambda _m: {"group": "CODING"},
                _authentication=types.SimpleNamespace(running=set(), status={}),
            )
            fake_qc = types.SimpleNamespace(
                active_flows=lambda: {},
                clear_key_form=lambda: key_form_cleared.append(True),
            )
            fake_bpy = types.ModuleType("bpy")
            fake_bpy.ops = types.SimpleNamespace(
                angelo=types.SimpleNamespace(quick_connect=lambda *a, **k: (calls.append((a, k)), {"FINISHED"})[1]),
                wm=types.SimpleNamespace(url_open=lambda **_k: {"FINISHED"}),
            )
            fake_bpy.context = types.SimpleNamespace(window_manager=types.SimpleNamespace(clipboard=""))
            fake_bpy.types = types.SimpleNamespace(Operator=object)
            fake_host_mod = types.SimpleNamespace(_model_cache=[42.0, "stale"])
            stubs = {
                "bpy": fake_bpy,
                "angelo_agent.ui": fake_ui,
                "angelo_agent.quick_connect": fake_qc,
                "angelo_agent.providers_page_host": fake_host_mod,
            }
            with patch.dict(sys.modules, stubs), patch.object(angelo_agent, "ui", fake_ui, create=True), \
                    patch.object(saved_keys_ui, "available", return_value=True):
                sys.modules.pop("angelo_agent.providers_sheet", None)
                ps = importlib.import_module("angelo_agent.providers_sheet")
                self.addCleanup(lambda: sys.modules.pop("angelo_agent.providers_sheet", None))
                self.assertIn("connect_gemini", ps.ConnectionSheet.grants)
                sheet = ps.ConnectionSheet(group="CODING", provider="GOOGLE", method="API_KEY")

                # version() changes when async Gemini discovery flips offerable() from False -> True.
                with patch.object(gemini, "offerable", return_value=False):
                    v_off = sheet.version()
                with patch.object(gemini, "offerable", return_value=True):
                    v_on = sheet.version()
                    plan = sheet._plan(FakeView(), 900, 700, 1.0, kit.UiState())
                self.assertNotEqual(v_off, v_on)

                # Connect Gemini sits above Name and API key fields (larger y in y-up coordinates).
                y_connect = next(rect[1] for rect, a, _ in plan.hits if a == "connect_gemini")
                y_name = next(rect[1] for rect, a, v in plan.hits if (a, v) == ("field", "name"))
                y_key = next(rect[1] for rect, a, v in plan.hits if (a, v) == ("field", "key"))
                self.assertGreater(y_connect, y_name)
                self.assertGreater(y_name, y_key)

                host = types.SimpleNamespace(redraw=lambda: None, close=lambda how="done": closed.append(how),
                                             after=lambda _s, _fn: None)
                with patch.object(gemini, "offerable", return_value=True):
                    # Refused call must not clear ignored_native_modes or close the sheet.
                    fake_bpy.ops.angelo.quick_connect = lambda *a, **k: {"CANCELLED"}
                    sheet.act("connect_gemini", None, host)
                    self.assertIn(gemini.MODE, store.ignored_native_modes)
                    self.assertEqual(closed, [])

                    # Admitted call clears ignored_native_modes, clears key_form, invalidates cache, and closes.
                    sheet.status = None
                    fake_bpy.ops.angelo.quick_connect = lambda *a, **k: (calls.append((a, k)), {"FINISHED"})[1]
                    sheet.act("connect_gemini", None, host)
                self.assertEqual(calls, [(("EXEC_DEFAULT",), {"mode": gemini.MODE})])
                self.assertNotIn(gemini.MODE, ConnectionStore(tmp).ignored_native_modes)
                self.assertEqual(fake_host_mod._model_cache, [0.0, None])
                self.assertEqual(closed, ["done"])
                self.assertEqual(len(key_form_cleared), 1)

                # closed("cancel") clears key_form; closed("done") does not.
                sheet.closed("done")
                self.assertEqual(len(key_form_cleared), 1)
                sheet.closed("cancel")
                self.assertEqual(len(key_form_cleared), 2)

    def test_sync_failure_installed_none_probe_catalog_error_and_windows_profile_permissions(self):
        from angelo_agent import (
            antigravity_home,
            antigravity_signin,
            authentication,
            gemini_subscription as gemini,
            providers_page_model as model,
            windows_private,
        )
        from angelo_agent.connections import ConnectionStore
        from test_native_first_run import FakeUI, fake_bpy

        # 1. Windows profile permission failures map to specific PROFILE_PERMISSIONS guidance, not generic failure.
        for err in (antigravity_home.Unsafe("another account"), windows_private.NotPrivate(5, "ACL denied")):
            buf = io.StringIO()
            with patch.object(antigravity_signin, "sign_in", side_effect=err), redirect_stdout(buf):
                status, ok = authentication.gemini_exchange(
                    {"connection_id": "11111111-1111-1111-1111-111111111111"}, "/tmp", login=True
                )
            self.assertFalse(ok)
            self.assertEqual(getattr(status, "template", status), gemini.PROFILE_PERMISSIONS)
            self.assertIn("PROFILE_PERMISSIONS", buf.getvalue())

        # 2. installed() is None enters checking and triggers async CLI probe instead of immediate "not installed".
        probed = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, fake_bpy()):
            sys.modules.pop("angelo_agent.quick_connect", None)
            qc = importlib.import_module("angelo_agent.quick_connect")
            self.addCleanup(lambda: (qc.reset(), sys.modules.pop("angelo_agent.quick_connect", None)))
            ui = FakeUI(tmp, {})
            ui.connection_directory = lambda: tmp
            with patch.object(gemini, "eligibility", return_value=None), \
                 patch.object(gemini, "installed", return_value=None), \
                 patch.object(gemini, "refresh_installed_later", side_effect=lambda *a: probed.append(a)):
                self.assertTrue(qc.start(ui, ui.controller, gemini.MODE))
                self.assertEqual(qc.flow(gemini.MODE)["phase"], "checking")
                self.assertEqual(len(probed), 1)
            # Once probe resolves to False, pump transitions to failed with install guidance.
            with patch.object(gemini, "eligibility", return_value=None), \
                 patch.object(gemini, "installed", return_value=False):
                qc.pump(ui)
            self.assertEqual(qc.flow(gemini.MODE)["phase"], "failed")

            # 3. Synchronous operator RuntimeError in Preferences surfaces inline on Connect row instead of no-op.
            qc.reset()
            qc.record_failure(gemini.MODE, "Stop turn")
            self.assertEqual(qc.flow(gemini.MODE)["phase"], "failed")
            self.assertIn("Stop turn", qc.flow(gemini.MODE)["reason"])

            # 4. Ready coding connection with catalog load failure keeps error + Retry loading models button visible.
            store = ConnectionStore(tmp)
            rec = store.add("GOOGLE", "SUBSCRIPTION", reuse_native=False, group="CODING")
            fake_ui = types.SimpleNamespace(
                connection_ready=lambda _r: True,
                connection_status=lambda _r: gemini.CONNECTED,
                catalogs=lambda: types.SimpleNamespace(entries={rec["id"]: []}, errors={rec["id"]: "Catalog timeout"}),
                _memory_keys={},
                _api_connections=types.SimpleNamespace(results={}),
            )
            row = model._connection_row(fake_ui, rec, "CODING")
            self.assertTrue(any("Catalog timeout" in text for _, text, _ in row["facts"]))
            self.assertTrue(any(action == "menu_check" for _, action, _, _ in row["buttons"]))


if __name__ == "__main__":
    unittest.main()
