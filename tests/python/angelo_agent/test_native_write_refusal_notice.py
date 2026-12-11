# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for ``write_refusal_notice``, write grants in ``context_folder_grants``, card actions & ``ui_text``.

Dependency-free (no Blender): uses a fake ``_angelo_guard`` and strict ``angelo_guard_twin``.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import ast
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_guard_twin  # noqa: E402
from angelo_agent import context_folder_grants as cfg  # noqa: E402
from angelo_agent import context_folder_host as cf_host  # noqa: E402
from angelo_agent import context_rebase, external_transcript, grant_authority, row_audience  # noqa: E402
from angelo_agent import rtl_text, script_confinement, ui_text, write_roots  # noqa: E402
from angelo_agent import write_refusal_notice as notice  # noqa: E402
from angelo_agent import write_roots_policy as policy  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.document_offer import person_only  # noqa: E402
from angelo_agent.routing import handoff  # noqa: E402

angelo_guard_twin.stand_in_for_the_person(globals())


class FakeGuard:
    """Fake ``_angelo_guard`` exposing ``writes_refused`` and ``set_write_roots``."""

    def __init__(self):
        self.serial = 0
        self.entries = []
        self.running = False
        self.snapshots = {}
        self.publishes = []

    def confined(self):
        return self.running

    def in_agent_modal(self):
        return False

    def agent_modal_pending(self):
        return False

    def add_chat_workspaces(self, *_args):
        pass

    def retire_chat(self, *_args):
        return False

    def refuse(self, call_key, folder, *, identity=None, grantable=True, recursive=True):
        self.serial += 1
        if identity is None and os.path.isdir(folder):
            identity = policy.stat_dir_identity(folder)
        self.entries = self.entries[-15:] + [(self.serial, call_key, str(folder), identity, grantable, recursive)]

    def writes_refused(self):
        if self.running:
            raise PermissionError("confined")
        return list(self.entries)

    def set_write_roots(self, chat_id, roots):
        if self.running:
            raise PermissionError("confined")
        snap = tuple(roots)
        self.snapshots[chat_id] = snap
        self.publishes.append((chat_id, snap))
        return len(self.publishes)


class NoticeFixture:
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.home.mkdir()
        self.folder = self.home / "GameExports"
        self.other = self.home / "RenderOut"
        self.desktop = self.home / "Desktop"
        self.hidden = self.home / ".config" / "autostart"
        for d in (self.folder, self.other, self.desktop, self.hidden):
            d.mkdir(parents=True)
        self.guard = FakeGuard()
        notice._reset_for_tests()
        write_roots._reset_for_tests()
        self.addCleanup(notice._reset_for_tests)
        self.addCleanup(write_roots._reset_for_tests)
        for p in (
            mock.patch.object(script_confinement, "_guard", self.guard),
            mock.patch.object(notice, "_guard", lambda: self.guard),
            mock.patch.object(policy, "_HOME", str(self.home)),
            mock.patch.object(policy, "_ENVIRON", {}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.chat = self.open_chat("one")

    def open_chat(self, name):
        controller = Controller(str(self.base / ("state_" + name)))
        controller.set_document(("write-notice-" + name, 1))
        controller.busy = True
        self.addCleanup(controller.close)
        return controller

    def cards(self, chat=None):
        chat = chat or self.chat
        chat.pump_events()
        return [m for m in chat.state["messages"] if (m.get("i18n") or [None])[0] in notice.TEMPLATES]

    def script_refused(self, chat, call, folder, *, grantable=True, recursive=True, identity=None,
                       use_call_key=True):
        key = grant_authority.call_key(chat.state["id"], call) if use_call_key else ""
        chat.emit("activity", {"id": call, "tool": "angelo_execute_python", "status": "running",
                               "arguments": {"code": "open('x', 'w')"}})
        with notice.attributed(grant_authority.call_key(chat.state["id"], call)):
            self.guard.refuse(key, folder, identity=identity, grantable=grantable, recursive=recursive)
        chat.emit("activity", {"id": call, "status": "failed", "result": {"error": "outside"}})


class WriteRefusalNoticeTests(NoticeFixture, unittest.TestCase):
    def test_grantable_card_one_click_grants_and_republishes_synchronously(self):
        self.script_refused(self.chat, "s1", self.folder, grantable=True, recursive=True)
        (card,) = self.cards()
        self.assertEqual(card["i18n"][0], notice.REFUSED)
        self.assertIn(self.folder.name, ui_text.display_notice(card))
        self.assertTrue(person_only(card))
        self.assertTrue(row_audience.model_hidden(card))

        offer = notice.card_offer(self.chat, card)
        self.assertIsNotNone(offer)
        offer_id, label = offer
        self.assertEqual(label, self.folder.name)
        button_text = ui_text.iface_(notice.ALLOW_BUTTON, folder=label)
        self.assertEqual(button_text, f"Allow writing in {self.folder.name} for this chat")

        # Click inside person grant scope -> records write grant in C, republishes roots synchronously!
        ok = angelo_guard_twin.harness(notice.allow, self.chat, offer_id)
        self.assertTrue(ok)
        self.assertIsNone(notice.card_offer(self.chat, card), "button disappears once granted")

        chat_id = self.chat.state["id"]
        published_grants = [r for r in self.guard.snapshots[chat_id] if r[0] == "grant"]
        self.assertEqual(len(published_grants), 1)
        self.assertEqual(published_grants[0][1], str(self.folder))
        self.assertTrue(published_grants[0][2])   # recursive=True
        self.assertEqual(published_grants[0][3], policy.stat_dir_identity(str(self.folder)))

        # Confirmation row is person-only too.
        self.chat.pump_events()
        allowed_rows = [m for m in self.chat.state["messages"] if (m.get("i18n") or [None])[0] == notice.ALLOWED]
        self.assertEqual(len(allowed_rows), 1)
        self.assertTrue(person_only(allowed_rows[0]))

    def test_non_grantable_card_has_exact_wording_and_no_button(self):
        self.script_refused(self.chat, "s2", self.hidden, grantable=False, recursive=False)
        (card,) = self.cards()
        self.assertEqual(card["i18n"][0], notice.NON_GRANTABLE)
        shown = ui_text.display_notice(card)
        self.assertIn("Angelo never lets scripts change hidden, startup or program files.", shown)
        self.assertIsNone(card.get("write_refusal_id"))
        self.assertIsNone(notice.card_offer(self.chat, card))

    def test_click_outside_grant_scope_or_while_confined_is_refused(self):
        self.script_refused(self.chat, "s1", self.folder, grantable=True, recursive=True)
        (card,) = self.cards()
        offer_id = card["write_refusal_id"]

        # Another thread with no person grant scope -> PermissionError caught (never escapes into UI), no grant, offer kept!
        returned = []
        def elsewhere():
            returned.append(notice.allow(self.chat, offer_id))
        t = threading.Thread(target=elsewhere)
        t.start()
        t.join()
        self.assertEqual(returned, [False])
        store = cf_host.grants(self.chat.store.directory)
        self.assertEqual(store.write_grants(self.chat.state["id"]), [])
        self.assertIsNotNone(notice.card_offer(self.chat, card))

        # While confined -> grant_guard.Refused (PermissionError)!
        self.guard.running = True
        try:
            with self.assertRaises(PermissionError):
                notice.allow(self.chat, offer_id)
        finally:
            self.guard.running = False

    def test_identity_mismatch_between_refusal_and_click_refuses_grant(self):
        self.script_refused(self.chat, "s1", self.folder, grantable=True, recursive=True)
        (card,) = self.cards()
        offer_id = card["write_refusal_id"]

        # Folder moved and replaced before person clicks!
        self.folder.rename(self.home / "GameExports_old")
        self.folder.mkdir()

        ok = angelo_guard_twin.harness(notice.allow, self.chat, offer_id)
        self.assertFalse(ok)
        self.chat.pump_events()
        changed = [m for m in self.chat.state["messages"] if (m.get("i18n") or [None])[0] == notice.FOLDER_CHANGED]
        self.assertEqual(len(changed), 1)
        self.assertTrue(person_only(changed[0]))
        store = cf_host.grants(self.chat.store.directory)
        self.assertEqual(store.write_grants(self.chat.state["id"]), [])

    def test_cross_chat_attribution_and_isolation(self):
        chat_b = self.open_chat("two")
        self.script_refused(self.chat, "s1", self.folder, grantable=True, recursive=True)
        self.script_refused(chat_b, "s2", self.other, grantable=True, recursive=True)

        (card_a,), (card_b,) = self.cards(self.chat), self.cards(chat_b)
        self.assertIn(self.folder.name, card_a["text"])
        self.assertNotIn(self.other.name, card_a["text"])
        self.assertIn(self.other.name, card_b["text"])
        self.assertNotIn(self.folder.name, card_b["text"])

        # Chat B cannot consume Chat A's offer_id!
        self.assertIsNone(notice.card_offer(chat_b, card_a))
        self.assertFalse(angelo_guard_twin.harness(notice.allow, chat_b, card_a["write_refusal_id"]))

        # Granting for Chat A never grants for Chat B!
        self.assertTrue(angelo_guard_twin.harness(notice.allow, self.chat, card_a["write_refusal_id"]))
        store_b = cf_host.grants(chat_b.store.directory)
        self.assertEqual(store_b.write_grants(chat_b.state["id"]), [])

    def test_never_leaks_to_models_handoff_external_apps_or_rebase(self):
        self.script_refused(self.chat, "s1", self.folder, grantable=True, recursive=True)
        (card,) = self.cards()
        self.assertNotIn(self.folder.name, handoff(self.chat.state["messages"])[0])
        self.assertIsNone(external_transcript.app_row(0, card))
        self.assertNotIn(self.folder.name, context_rebase.seed(self.chat.state["messages"]))
        # Persisted and reopened stays person_only.
        self.chat.save()
        reopened = Controller(str(self.base / "state_one"))
        self.addCleanup(reopened.close)
        reopened.set_document(("write-notice-one", 1))
        found = self.cards(reopened)
        self.assertTrue(found and all(person_only(m) for m in found))
        self.assertNotIn(self.folder.name, handoff(reopened.state["messages"])[0])

    def test_worker_mirror_skips_naming_and_sanitizes_control_chars(self):
        mirror = self.open_chat("mirror")
        mirror.hosted_in_worker = True
        self.guard.refuse("", "/tmp/evil\u202e\nname" + "x" * 120, grantable=False, recursive=False)
        self.assertFalse(notice.note(mirror))
        self.assertEqual(self.cards(mirror), [])
        self.assertTrue(notice.note(self.chat))
        (card,) = self.cards()
        shown_folder = card["i18n"][1]["folder"]
        self.assertLessEqual(len(shown_folder), notice.NAME)
        self.assertNotIn("\n", shown_folder)
        self.assertNotIn("\u202e", shown_folder)

    def test_chat_notices_registers_templates_and_dispatch(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/chat_notices.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        table = next(node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                     and any(getattr(target, "id", None) == "_OWN" for target in node.targets))
        keys = {ast.unparse(k): ast.unparse(v) for k, v in zip(table.keys, table.values)}
        self.assertTrue(keys["write_refusal_notice.REFUSED"].startswith("('warn'"))
        self.assertTrue(keys["write_refusal_notice.NON_GRANTABLE"].startswith("('warn'"))
        self.assertTrue(keys["write_refusal_notice.ALLOWED"].startswith("('info'"))
        self.assertTrue(keys["write_refusal_notice.FOLDER_CHANGED"].startswith("('warn'"))
        self.assertIn("write_refusal_notice.ALLOW_ACTION", source)

    def test_op1_19_run_confined_wires_write_refusal_attributed_and_unowned_never_mints_offer(self):
        # 1. script_confinement.run_confined enters write_refusal_notice.attributed(call_id).
        entered = []
        orig_attributed = notice.attributed

        class _SpyAttributed:
            def __init__(self, call_id):
                entered.append(call_id)
                self._ctx = orig_attributed(call_id)

            def __enter__(self):
                return self._ctx.__enter__()

            def __exit__(self, *a):
                return self._ctx.__exit__(*a)

        self.guard.run_confined = lambda source, mark, ns, call_id, compiler=None, finish=None: "ok"
        with mock.patch.object(notice, "attributed", _SpyAttributed), \
                mock.patch.object(script_confinement, "_ensure_sealed"), \
                mock.patch.object(script_confinement, "_ensure_installed"):
            self.assertEqual(script_confinement.run_confined("1+1", {}, call_id="c-attr/tool-1"), "ok")
        self.assertEqual(entered, ["c-attr/tool-1"])

        # 2. Unattributed refusal (call_key == "") NEVER mints a grant offer, even if grantable=True!
        chat_b = self.open_chat("two")
        self.guard.refuse("", self.folder, grantable=True, recursive=True)
        # unnamed(chat_id) does NOT steal _unowned by default.
        self.assertEqual(notice.unnamed(self.chat.state["id"]), [])
        # drain() routes _unowned ONLY to the active controller, never another chat!
        self.assertTrue(notice.drain([self.chat, chat_b], active_controller=chat_b))
        self.assertEqual(self.cards(self.chat), [])
        (card_b,) = self.cards(chat_b)
        self.assertEqual(card_b["i18n"][0], notice.NON_GRANTABLE)
        self.assertIsNone(card_b.get("write_refusal_id"))
        self.assertIsNone(notice.card_offer(chat_b, card_b))

        # 3. Direct row() call for an unattributed refusal also refuses to mint an offer!
        ident = policy.stat_dir_identity(self.folder)
        unowned_row = notice.row(notice.Refusal(99, "", str(self.folder), ident, True, True),
                                 chat_id=self.chat.state["id"])
        self.assertEqual(unowned_row["i18n"][0], notice.NON_GRANTABLE)
        self.assertIsNone(unowned_row.get("write_refusal_id"))

        # 4. clear_unowned() (called on on_document_load) and clear_all() (called on unregister) drop _unowned!
        self.guard.refuse("", self.other, grantable=True, recursive=True)
        notice._collect()
        notice.clear_unowned()
        self.assertFalse(notice.drain([self.chat, chat_b], active_controller=chat_b))

    def test_op1_20_zero_or_missing_identity_never_mints_offer_and_fails_closed_in_allow(self):
        cid = self.chat.state["id"]
        for bad_ident in (None, (1, 0), (0, 0)):
            r = notice.row(notice.Refusal(10, cid + "/s1", str(self.folder), bad_ident, True, True), chat_id=cid)
            self.assertEqual(r["i18n"][0], notice.NON_GRANTABLE, f"bad identity {bad_ident} must not mint offer")
            self.assertIsNone(r.get("write_refusal_id"))

        # Even if a bad-identity offer were somehow injected into _offers, allow() fails closed without calling store!
        offer_id = "injected-zero-ino"
        with notice._lock:
            notice._offers[offer_id] = notice.Offer(
                offer_id=offer_id, chat_id=cid, folder=str(self.folder),
                real=os.path.realpath(str(self.folder)),
                identity=(1, 0), recursive=True,
            )
        store = cf_host.grants(self.chat.store.directory)
        with mock.patch.object(store, "grant_write", side_effect=AssertionError("must not call grant_write")):
            ok = angelo_guard_twin.harness(notice.allow, self.chat, offer_id)
        self.assertFalse(ok)
        self.assertEqual(self.cards()[-1]["i18n"][0], notice.NON_GRANTABLE)

        # write_grants_store itself also refuses st_ino == 0.
        from angelo_agent import write_grants_store
        with mock.patch.object(write_grants_store, "_live_identity",
                               return_value=(os.path.realpath(str(self.folder)), 1, 0)):
            with self.assertRaises(write_grants_store.NonGrantableFolderError):
                angelo_guard_twin.harness(store.grant_write, cid, self.folder, recursive=True)

    def test_op1_35_allow_error_handling_bounds_locking_and_retire_cleanup(self):
        from angelo_agent import chat_workspace, write_grants_store
        cid = self.chat.state["id"]
        store = cf_host.grants(self.chat.store.directory)

        # 1. Filesystem PermissionError in store.grant_write is caught -> returns False, keeps offer, no FOLDER_CHANGED.
        self.script_refused(self.chat, "p1", self.folder, grantable=True, recursive=True)
        card = self.cards()[-1]
        offer_id = card["write_refusal_id"]
        with mock.patch.object(store, "grant_write", side_effect=PermissionError("EACCES")):
            self.assertFalse(angelo_guard_twin.harness(notice.allow, self.chat, offer_id))
        self.assertIsNotNone(notice.card_offer(self.chat, card), "offer stays alive on transient PermissionError")

        # 2. WriteGrantLimitError -> returns False, keeps offer, no FOLDER_CHANGED.
        with mock.patch.object(store, "grant_write", side_effect=write_grants_store.WriteGrantLimitError("limit")):
            self.assertFalse(angelo_guard_twin.harness(notice.allow, self.chat, offer_id))
        self.assertIsNotNone(notice.card_offer(self.chat, card))
        self.assertFalse(any((m.get("i18n") or [None])[0] == notice.FOLDER_CHANGED
                             for m in self.chat.state["messages"]))

        # 3. NonGrantableFolderError -> drops offer, emits NON_GRANTABLE (not FOLDER_CHANGED).
        with mock.patch.object(store, "grant_write", side_effect=write_grants_store.NonGrantableFolderError("hidden")):
            self.assertFalse(angelo_guard_twin.harness(notice.allow, self.chat, offer_id))
        self.assertIsNone(notice.card_offer(self.chat, card))
        self.assertEqual(self.chat.state["messages"][-1]["i18n"][0], notice.NON_GRANTABLE)

        # 4. _owed / _unowned bounds & worker pruning in drain().
        worker = self.open_chat("worker_chat")
        worker.hosted_in_worker = True
        self.guard.refuse(worker.state["id"] + "/w1", self.folder, grantable=True, recursive=True)
        notice._collect()
        self.assertIn(worker.state["id"], notice._owed)
        notice.drain([worker, self.chat], active_controller=self.chat)
        self.assertNotIn(worker.state["id"], notice._owed, "worker chat must be pruned from _owed in drain()")

        # Exceed MAX_UNOWNED and verify cap holds.
        for i in range(notice.MAX_UNOWNED + 10):
            self.guard.refuse("", self.folder, grantable=False, recursive=False)
            notice._collect()
        self.assertLessEqual(len(notice._unowned), notice.MAX_UNOWNED)
        notice.clear_unowned()

        # Exceed MAX_OWED_CHATS and verify cap holds.
        for i in range(notice.MAX_OWED_CHATS + 10):
            self.guard.refuse(f"chat-cap-{i}/s1", self.folder, grantable=True, recursive=True)
            notice._collect()
        self.assertLessEqual(len(notice._owed), notice.MAX_OWED_CHATS)

        # 5. Concurrent unnamed()/forget_chat() inside attributed() does not orphan subsequent refusals!
        notice._reset_for_tests()
        with notice.attributed(cid + "/race"):
            self.guard.refuse(cid + "/race", self.folder, grantable=True, recursive=True)
            # Another caller pops _owed[cid] mid-attributed!
            notice.forget_chat(cid)
            self.guard.refuse(cid + "/race", self.other, grantable=True, recursive=True)
        found = notice.unnamed(cid)
        self.assertTrue(any(item.folder == str(self.other) for item in found),
                        "OP1-35: refusal recorded after concurrent forget_chat must not land in orphaned list")

        # 6. chat_workspace.retire() calls write_refusal_notice.forget_chat(identity) for canonical UUID chat ids.
        valid_cid = "01234567-89ab-cdef-0123-456789abcdef"
        with mock.patch.object(notice, "forget_chat") as spy_forget:
            chat_workspace.retire(valid_cid)
        spy_forget.assert_called_once_with(valid_cid)


class WriteGrantStoreTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.state = self.base / "state"
        self.work = self.home / "work"
        self.extra = self.home / "extra"
        self.desktop = self.home / "Desktop"
        for d in (self.work, self.extra, self.desktop):
            d.mkdir(parents=True)
        for p in (mock.patch.object(policy, "_HOME", str(self.home)), mock.patch.object(policy, "_ENVIRON", {})):
            p.start()
            self.addCleanup(p.stop)

    def test_write_grants_persist_check_identity_resist_tampering_and_coexist_with_context_folders(self):
        grants = cfg.Grants(self.state)
        ctx_id = angelo_guard_twin.harness(grants.attach, "c1", self.work)
        wg_id = angelo_guard_twin.harness(grants.grant_write, "c1", self.extra, recursive=True)
        desk_id = angelo_guard_twin.harness(grants.grant_write, "c1", self.desktop, recursive=True)

        # Desktop clamped to non-recursive even when recursive=True requested.
        found = {g["id"]: g for g in grants.write_grants("c1")}
        self.assertTrue(found[wg_id]["recursive"])
        self.assertFalse(found[desk_id]["recursive"])
        self.assertEqual(grants.get("c1"), self.work, "context folder logic unaffected")

        # Tampering Python memory to widen Desktop to recursive=True is rejected by C ledger digest!
        for rec in grants._write_grants["c1"]:
            if rec["id"] == desk_id:
                rec["recursive"] = True
        self.assertNotIn(desk_id, {g["id"] for g in grants.write_grants("c1")})

        # Reloading from context-folders.json restores both context folders and write grants.
        reloaded = cfg.Grants(self.state)
        self.assertEqual(reloaded.get("c1"), self.work)
        reloaded_ids = {g["id"]: g["recursive"] for g in reloaded.write_grants("c1")}
        self.assertEqual(reloaded_ids, {wg_id: True, desk_id: False})

        # Removing context folder never clobbers write grants!
        reloaded.remove("c1", ctx_id)
        self.assertIsNone(reloaded.get("c1"))
        self.assertEqual({g["id"] for g in reloaded.write_grants("c1")}, {wg_id, desk_id})

        # Moving/replacing granted folder invalidates it automatically.
        self.extra.rename(self.home / "extra_moved")
        self.extra.mkdir()
        self.assertEqual({g["id"] for g in reloaded.write_grants("c1")}, {desk_id})

        # Revoking chat clears remaining write grants in C and on disk.
        self.assertTrue(reloaded.revoke("c1"))
        self.assertEqual(reloaded.write_grants("c1"), [])
        self.assertEqual(cfg.Grants(self.state).write_grants("c1"), [])

    def test_must5_rename_preserving_inode_shows_card_button_and_allows_regrant(self):
        store = cf_host.grants(self.state)
        ctrl = Controller(self.state)
        chat_id = ctrl.state["id"]
        dir_v1 = self.home / "export_v1"
        dir_v2 = self.home / "export_v2"
        dir_v1.mkdir()
        ident = policy.stat_dir_identity(dir_v1)

        # Approve dir_v1 first.
        old_id = angelo_guard_twin.harness(store.grant_write, chat_id, dir_v1, recursive=True, expected_identity=ident)
        self.assertEqual([g["id"] for g in store.write_grants(chat_id)], [old_id])

        # Rename dir_v1 -> dir_v2 on the SAME volume: (dev, ino) is preserved!
        os.rename(dir_v1, dir_v2)
        self.assertEqual(policy.stat_dir_identity(dir_v2), ident, "same-volume rename preserves (dev, ino)")
        self.assertEqual(store.write_grants(chat_id), [], "old dir_v1 grant no longer matches live path")

        # Refusal arrives for dir_v2 carrying the same (dev, ino): card MUST still offer the grant button!
        refusal = notice.Refusal(1, chat_id + "/c1", str(dir_v2), ident, True, True)
        card_row = notice.row(refusal, chat_id=chat_id)
        offered = notice.card_offer(ctrl, card_row)
        self.assertIsNotNone(offered, "stale dir_v1 grant must not hide dir_v2 button")
        offer_id, label = offered
        self.assertEqual(label, "export_v2")

        # Clicking Allow records a fresh grant for dir_v2 and prunes stale dir_v1!
        self.assertTrue(angelo_guard_twin.harness(notice.allow, ctrl, offer_id))
        active = store.write_grants(chat_id)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["real"], os.path.realpath(str(dir_v2)))
        self.assertEqual(active[0]["identity"], ident)
        self.assertNotEqual(active[0]["id"], old_id)
        self.assertEqual(len(store._write_grants.get(chat_id, ())), 1, "stale renamed record pruned")
        self.assertIsNone(notice.card_offer(ctrl, card_row), "button hides once dir_v2 is actively granted")

        # Non-recursive grant must not hide a recursive offer for the same canonical path; clicking upgrades it.
        dir_up = self.home / "upgrade_dir"
        dir_up.mkdir()
        up_id = policy.stat_dir_identity(dir_up)
        angelo_guard_twin.harness(store.grant_write, chat_id, dir_up, recursive=False, expected_identity=up_id)
        up_row = notice.row(notice.Refusal(2, chat_id + "/c2", str(dir_up), up_id, True, True), chat_id=chat_id)
        up_offer = notice.card_offer(ctrl, up_row)
        self.assertIsNotNone(up_offer, "non-recursive grant must not hide recursive offer")
        self.assertTrue(angelo_guard_twin.harness(notice.allow, ctrl, up_offer[0]))
        upgraded = [g for g in store.write_grants(chat_id) if g["real"] == os.path.realpath(str(dir_up))]
        self.assertTrue(upgraded and upgraded[0]["recursive"])

    def test_must6_deferred_refusal_after_turn_end_delivers_to_idle_chat_via_drain(self):
        fake = FakeGuard()
        with mock.patch.object(script_confinement, "_guard", fake):
            notice._reset_for_tests()
            chat_a = Controller(self.state)
            chat_b = Controller(self.state)
            cid_a, cid_b = chat_a.state["id"], chat_b.state["id"]
            ver_a, ver_b = chat_a.version, chat_b.version

            # Both chats are completely idle (turn already ended); a deferred render job hits a write refusal.
            target = self.home / "deferred_out"
            target.mkdir()
            fake.refuse(cid_a + "/render-job", target, grantable=True, recursive=True)
            fake.refuse("unopened-chat/render-job", target, grantable=True, recursive=True)

            # Main-thread drain delivers immediately to idle chat_a without any new message or activity event!
            self.assertTrue(notice.drain([chat_a, chat_b]))
            self.assertGreater(chat_a.version, ver_a)
            self.assertEqual(chat_b.version, ver_b)
            a_cards = [m for m in chat_a.state["messages"] if m.get("write_refusal_id")]
            b_cards = [m for m in chat_b.state["messages"] if m.get("write_refusal_id")]
            self.assertEqual(len(a_cards), 1)
            self.assertEqual(b_cards, [])

            # Unopened chat's refusal stays queued until its controller appears.
            chat_c = Controller(self.state)
            chat_c.state["id"] = "unopened-chat"
            self.assertTrue(notice.drain([chat_a, chat_b, chat_c]))
            self.assertEqual(len([m for m in chat_c.state["messages"] if m.get("write_refusal_id")]), 1)

    def test_must6_late_refusal_card_keeps_resend_and_put_back_until_newer_request(self):
        from angelo_agent import chat_resend, drafts, notice_kinds
        fake = FakeGuard()
        with mock.patch.object(script_confinement, "_guard", fake):
            notice._reset_for_tests()
            chat = Controller(self.state)
            chat_id = chat.state["id"]
            user_row = {"role": "user", "text": "Render the hero pass please", "references": []}
            error_row = {"role": "error", "text": "Rate limit exceeded"}
            chat.state["messages"] = [user_row, error_row]
            chat.turn_outcome = ("failed", False, False, len(chat.state["messages"]))

            kind = notice_kinds.kind(error_row)
            self.assertEqual(drafts.failed_request(chat, error_row), ("Render the hero pass please", []))
            self.assertTrue(chat_resend.offered(chat, error_row, kind))

            # Deferred write refusal arrives AFTER turn_outcome recorded len(messages) == 2.
            target = self.home / "late_deferred_out"
            target.mkdir()
            fake.refuse(chat_id + "/deferred-render", target, grantable=True, recursive=True)
            self.assertTrue(notice.drain([chat]))
            self.assertEqual(len(chat.state["messages"]), 3)
            card = chat.state["messages"][-1]
            self.assertTrue(notice.is_write_notice(card))

            # BOTH Resend and Put message back MUST remain available and bound to the original failed request!
            self.assertEqual(drafts.failed_request(chat, error_row), ("Render the hero pass please", []))
            self.assertTrue(chat_resend.offered(chat, error_row, kind))

            # Clicking Allow on the late refusal card appends the person-only confirmation; both controls STILL stay!
            self.assertTrue(angelo_guard_twin.harness(notice.allow, chat, card["write_refusal_id"]))
            self.assertEqual(len(chat.state["messages"]), 4)
            self.assertEqual(drafts.failed_request(chat, error_row), ("Render the hero pass please", []))
            self.assertTrue(chat_resend.offered(chat, error_row, kind))

            # Put message back restores the exact original request text into the saved composer draft.
            saved = {}
            self.assertTrue(drafts.put_back(chat, active=False, spaces=(), saved=saved, read=None, write=None))
            self.assertEqual(saved[chat_id][0], "Render the hero pass please")

            # Reset _put_back_row and verify a genuinely newer user request invalidates both controls!
            chat._put_back_row = None
            self.assertTrue(chat_resend.offered(chat, error_row, kind))
            chat.state["messages"].append({"role": "user", "text": "A brand new request"})
            self.assertIsNone(drafts.failed_request(chat, error_row))
            self.assertFalse(chat_resend.offered(chat, error_row, kind))


class UiTextWriteRefusalTests(unittest.TestCase):
    def test_write_refusal_templates_translate_at_display_and_keep_english_stored_text(self):
        catalogue = {
            ui_text.WRITE_REFUSED: "تم رفض كتابة نص برمجي في “{folder}”.",
            ui_text.WRITE_ALLOW_BUTTON: "السماح بالكتابة في {folder} لهذه المحادثة",
            ui_text.WRITE_NON_GRANTABLE: "تم رفض الكتابة في {folder}. لا يسمح Angelo بتغيير الملفات المخفية.",
        }
        lookup = lambda message, context=None: rtl_text.to_visual(catalogue.get(message, message))  # noqa: E731
        msg = ui_text.notice(ui_text.WRITE_REFUSED, folder="GameExports")
        self.assertEqual(msg["text"], "An agent script was refused writing in “GameExports”.")
        with mock.patch.dict(ui_text._pgettext, {"iface": lookup}):
            shown = ui_text.display_notice({"role": "system", **msg})
            self.assertIn("GameExports", rtl_text.to_logical(shown))
            btn = ui_text.iface_(ui_text.WRITE_ALLOW_BUTTON, folder="GameExports")
            self.assertIn("GameExports", rtl_text.to_logical(btn))
            self.assertEqual(msg["text"], "An agent script was refused writing in “GameExports”.",
                             "stored notice text must stay English")


if __name__ == "__main__":
    unittest.main()
