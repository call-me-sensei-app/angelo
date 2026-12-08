# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 4 verification for event-wakeup producers, App Nap guard, UI pump throttle,
single-transaction checkpoint output, and deduplicated snapshot ingest/verification.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).
import host_waits  # noqa: E402  A completion wait's cap: only a hang reaches it.

import errno
import hashlib
import os
import pathlib
import struct
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    checkpoint_capture,
    checkpoints,
    external_requests,
    external_service,
    main_wake,
    snapshot_blocks,
    snapshot_ingest,
    snapshot_store,
    snapshot_worker,
    worker_merge_gate,
    worker_mirror_reader,
)


def _blend_v1(blocks):
    parts = [b"BLENDER17-01v0530"]
    header = struct.Struct("<4siQqq")
    for code, payload in blocks:
        parts.append(header.pack(code, 0, 0, len(payload), 1))
        parts.append(payload)
    parts.append(header.pack(b"ENDB", 0, 0, 0, 0))
    return b"".join(parts)


def _sample_scene(tag=b"A"):
    blocks = []
    for index in range(6):
        blocks.append((b"OB\x00\x00", (f"OBItem{index}".encode() + b"\x00" * 64)))
        blocks.append((b"DATA", bytes([index % 251]) * (96 * 1024)))
    blocks.append((b"ME\x00\x00", b"MEMesh" + tag * 32 + b"\x00" * 32))
    blocks.append((b"DATA", tag * (80 * 1024)))
    return _blend_v1(blocks)


class WakeProducerAndActivityTests(unittest.TestCase):
    def setUp(self):
        main_wake._reset_for_tests(clear_native_cache=True)

    def tearDown(self):
        main_wake._reset_for_tests(clear_native_cache=True)

    def test_external_service_wakes_main_loop_on_submit(self):
        service = external_service.RequestService(lambda: {}, main_thread_timeout=1.0)
        client = types.SimpleNamespace(app=True, label="test-app")
        woke = []
        main_wake.set_hook(lambda: woke.append("wake"))

        def complete_soon():
            while True:
                item = service.work.take()
                if item is not None:
                    item.claim()
                    item.complete({"code": "ok", "message": "done", "result": {"ok": True}})
                    return

        thread = threading.Thread(target=complete_soon, daemon=True)
        thread.start()
        reply = service.handle({"command": "status", "args": {}}, client)
        thread.join(timeout=host_waits.CAP_S)
        self.assertEqual(reply["code"], "ok")
        self.assertEqual(woke, ["wake"])

        # Also verify the `_agent` submit path calls main_wake.wake().
        main_wake.acknowledge()
        thread2 = threading.Thread(target=complete_soon, daemon=True)
        thread2.start()
        reply2 = service.handle({"command": "agent", "args": {"action": "stop"}}, client)
        thread2.join(timeout=host_waits.CAP_S)
        self.assertEqual(reply2["code"], "ok")
        self.assertEqual(len(woke), 2)

    def test_worker_merge_gate_ready_and_fail_wake_main_loop(self):
        woke = []
        main_wake.set_hook(lambda: woke.append(1))
        gate = worker_merge_gate.Gate([], [])
        gate._ready()
        self.assertEqual(len(woke), 1)
        self.assertTrue(main_wake.pending())

        main_wake.acknowledge()
        gate2 = worker_merge_gate.Gate([], [])
        gate2.fail(RuntimeError("lease refused"))
        self.assertEqual(len(woke), 2)
        self.assertTrue(main_wake.pending())

    def test_worker_mirror_reader_wakes_main_loop_after_read(self):
        woke = []
        main_wake.set_hook(lambda: woke.append(1))
        fake_store = types.SimpleNamespace(io=threading.Lock(), hint=None, _read=lambda: ({"ok": True}, None))
        reader = worker_mirror_reader.Reader(fake_store)
        worker_mirror_reader.bind(inline=True)
        try:
            num = reader.ask(3)
            self.assertEqual(reader.done(num), ({"ok": True}, None))
            self.assertEqual(len(woke), 1)
            self.assertTrue(main_wake.pending())
        finally:
            worker_mirror_reader.reset()

    def test_snapshot_worker_emit_wakes_main_loop(self):
        woke = []
        main_wake.set_hook(lambda: woke.append(1))
        with tempfile.TemporaryDirectory() as tmp:
            worker = snapshot_worker.SnapshotWorker(tmp)
            worker._emit("ingested", stats={"segments": 1})
            self.assertEqual(len(woke), 1)
            self.assertTrue(main_wake.pending())
            self.assertEqual(worker.events.get_nowait()["kind"], "ingested")

    def test_active_work_app_nap_guard_balanced_and_released_on_unbind(self):
        calls = []
        fake_bpy = types.SimpleNamespace(
            _angelo_wake_main=lambda: None,
            _angelo_wake_set_timer=lambda _fn: None,
            _angelo_wake_activity=lambda flag: calls.append(bool(flag)),
        )
        previous = sys.modules.get("_bpy")
        sys.modules["_bpy"] = fake_bpy
        try:
            main_wake._reset_for_tests(clear_native_cache=True)
            self.assertFalse(main_wake.active_work())
            self.assertFalse(main_wake.set_active_work(False))
            self.assertEqual(calls, [])

            self.assertTrue(main_wake.set_active_work(True))
            self.assertFalse(main_wake.set_active_work(True))
            self.assertTrue(main_wake.active_work())
            self.assertEqual(calls, [True])

            self.assertTrue(main_wake.set_active_work(False))
            self.assertFalse(main_wake.set_active_work(False))
            self.assertFalse(main_wake.active_work())
            self.assertEqual(calls, [True, False])

            # Active work held when unbind_timer() runs must be released automatically.
            self.assertTrue(main_wake.set_active_work(True))
            self.assertEqual(calls, [True, False, True])
            main_wake.unbind_timer()
            self.assertFalse(main_wake.active_work())
            self.assertEqual(calls, [True, False, True, False])
        finally:
            if previous is None:
                sys.modules.pop("_bpy", None)
            else:
                sys.modules["_bpy"] = previous

    def test_active_work_fallback_noop_without_native_symbol(self):
        previous = sys.modules.get("_bpy")
        sys.modules["_bpy"] = types.SimpleNamespace()
        try:
            main_wake._reset_for_tests(clear_native_cache=True)
            self.assertTrue(main_wake.set_active_work(True))
            self.assertTrue(main_wake.active_work())
            self.assertTrue(main_wake.set_active_work(False))
            self.assertFalse(main_wake.active_work())
        finally:
            if previous is None:
                sys.modules.pop("_bpy", None)
            else:
                sys.modules["_bpy"] = previous

    def test_housekeeping_throttle_and_external_work_check(self):
        self.assertTrue(main_wake.housekeeping_due(0.1, now=10.0))
        for step in range(1, 50):
            self.assertFalse(main_wake.housekeeping_due(0.1, now=10.0 + step * 0.001))
        self.assertTrue(main_wake.housekeeping_due(0.1, now=10.101))
        self.assertFalse(main_wake.housekeeping_due(0.1, now=10.12))
        main_wake.request_housekeeping()
        self.assertTrue(main_wake.housekeeping_due(0.1, now=10.12))

        wq = external_requests.WorkQueue()
        fake_host = types.SimpleNamespace(_host=types.SimpleNamespace(
            _agent_waiters=[], service=types.SimpleNamespace(work=wq)))
        self.assertFalse(main_wake.has_external_work(fake_host))
        wq.submit(external_requests.Work("status", None, {}))
        self.assertTrue(main_wake.has_external_work(fake_host))
        wq.take()
        self.assertFalse(main_wake.has_external_work(fake_host))
        fake_host._host._agent_waiters.append({"label": "app"})
        self.assertTrue(main_wake.has_external_work(fake_host))


class SnapshotCaptureAndIngestOptimizationTests(unittest.TestCase):
    def test_native_output_persists_declaration_before_creating_output_in_one_transaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = checkpoints.CheckpointStore(pathlib.Path(tmp), "11111111-1111-4111-8111-111111111111")
            owner = checkpoint_capture.CaptureOwner.reserve(store, "")
            folder_path = store.folder(owner.capture_id)
            try:
                owner._native_begin()
                tx_calls = []
                json_writes = []
                dir_checks = []
                orig_tx = checkpoint_capture._transaction
                orig_write = checkpoint_capture._write_json
                orig_assert_dir = checkpoint_capture.assert_directory_identity

                def counted_tx(root):
                    tx_calls.append(root)
                    return orig_tx(root)

                def counted_write(folder, name, value):
                    role_slot = value.get("capture_outputs", {}).get("roles", {}).get("BASE")
                    json_writes.append((name, (folder_path / "scene.blend@").exists(),
                                        role_slot["created"] if role_slot else "missing"))
                    return orig_write(folder, name, value)

                def counted_assert_dir(path, folder):
                    dir_checks.append((folder_path / "scene.blend@").exists())
                    return orig_assert_dir(path, folder)

                with patch.object(checkpoint_capture, "_transaction", counted_tx), \
                     patch.object(checkpoint_capture, "_write_json", counted_write), \
                     patch.object(checkpoint_capture, "assert_directory_identity", counted_assert_dir):
                    fd = owner._native_output("BASE")
                self.assertEqual(len(tx_calls), 1, "_native_output must execute in one atomic transaction")
                self.assertEqual(len(json_writes), 2, "_native_output must declare before create, then record creation")
                self.assertEqual(json_writes[0], ("checkpoint.json", False, None),
                                 "declaration must be persisted before scene.blend@ is created")
                self.assertEqual(json_writes[1][0], "checkpoint.json")
                self.assertTrue(json_writes[1][1], "scene.blend@ must exist before recording its identity")
                self.assertIsNotNone(json_writes[1][2])
                self.assertGreaterEqual(dir_checks.count(False), 2,
                                        "directory identity must be verified after declaration before file creation")
                self.assertGreaterEqual(fd, 0)
                self.assertEqual(os.fstat(fd).st_size, 0)
                observed = owner.observe_outputs()
                self.assertTrue(observed["outputs"]["BASE"]["creation_observed"])
                self.assertTrue(observed["outputs"]["BASE"]["writer_acknowledged"])
                owner._native_end()
            finally:
                owner.abandon()

    def test_native_output_interrupted_after_creation_never_wedges_inventory_or_pruning(self):
        for fail_role in ("BASE", "RUNTIME"):
            with self.subTest(role=fail_role), tempfile.TemporaryDirectory() as tmp:
                store = checkpoints.CheckpointStore(pathlib.Path(tmp), "11111111-1111-4111-8111-111111111112")
                ready_old = self._make_snapshot(store, _sample_scene(b"O"))
                self._make_snapshot(store, _sample_scene(b"N"))
                owner = checkpoint_capture.CaptureOwner.reserve(store, "")
                folder_path = store.folder(owner.capture_id)
                try:
                    owner._native_begin()
                    if fail_role == "RUNTIME":
                        owner._native_output("BASE")
                    orig_write = checkpoint_capture._write_json
                    writes = [0]

                    def fail_second_write(folder, name, value):
                        writes[0] += 1
                        if writes[0] == 2:
                            raise OSError(errno.ENOSPC, "No space left on device")
                        return orig_write(folder, name, value)

                    with patch.object(checkpoint_capture, "_write_json", fail_second_write):
                        with self.assertRaises(OSError) as caught:
                            owner._native_output(fail_role)
                    self.assertEqual(caught.exception.errno, errno.ENOSPC)
                    expected_name = "scene.blend@" if fail_role == "BASE" else "sculpt.runtime@"
                    self.assertTrue((folder_path / expected_name).exists())
                    observed = owner.observe_outputs()
                    self.assertTrue(observed["failed"])
                    self.assertFalse(observed["ledger_changed"])
                    slot = observed["outputs"][fail_role]
                    self.assertFalse(slot["creation_observed"])
                    self.assertFalse(slot["writer_acknowledged"])
                    self.assertTrue(slot["names"][expected_name]["present"])
                    owner._native_end()
                finally:
                    owner.abandon()
                inspected = store.inspect()
                self.assertEqual(inspected["issues"], [],
                                 "interrupted _native_output must leave a declared role and never wedge inventory")
                plan = store.prune_plan({"max_count": 1, "max_bytes": 0})
                self.assertFalse(plan["blocked"])
                self.assertEqual([c["id"] for c in plan["candidates"]], [ready_old["id"]])
                pruned = store.prune(plan, user_confirmed=True)
                self.assertEqual(len(pruned["removed"]), 1)

    def test_native_output_detects_directory_swap_after_declaration_before_creating_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = checkpoints.CheckpointStore(pathlib.Path(tmp), "11111111-1111-4111-8111-111111111113")
            owner = checkpoint_capture.CaptureOwner.reserve(store, "")
            folder_path = store.folder(owner.capture_id)
            moved = folder_path.with_name(folder_path.name + "-moved")
            try:
                owner._native_begin()
                orig_write = checkpoint_capture._write_json

                def swap_after_declare(folder, name, value):
                    orig_write(folder, name, value)
                    folder_path.rename(moved)
                    folder_path.mkdir(mode=0o700)
                    (folder_path / "checkpoint.json").write_bytes((moved / "checkpoint.json").read_bytes())

                with patch.object(checkpoint_capture, "_write_json", swap_after_declare):
                    with self.assertRaises(ValueError):
                        owner._native_output("BASE")
                self.assertFalse((folder_path / "scene.blend@").exists())
                self.assertFalse((moved / "scene.blend@").exists())
                owner._native_end()
            finally:
                owner.abandon()

    def test_undeclared_at_file_still_blocks_inventory_and_pruning(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = checkpoints.CheckpointStore(pathlib.Path(tmp), "11111111-1111-4111-8111-111111111114")
            owner = checkpoint_capture.CaptureOwner.reserve(store, "")
            folder_path = store.folder(owner.capture_id)
            owner.abandon()
            for payload in (b"", b"foreign"):
                with self.subTest(size=len(payload)):
                    (folder_path / "scene.blend@").write_bytes(payload)
                    inspected = store.inspect()
                    self.assertTrue(any("Unrecognized files" in issue["error"] for issue in inspected["issues"]))
                    self.assertTrue(store.prune_plan({"max_count": 0, "max_bytes": 0})["blocked"])

    def _make_snapshot(self, cp_store, payload):
        rec, path = cp_store.reserve("", purpose="request")
        path.write_bytes(payload)
        return cp_store.complete(rec["id"])

    def test_a_cancel_noticed_by_the_native_segmentation_stops_the_ingest(self):
        """The native read of a whole scene runs without the GIL and asks ``cancelled()`` every 64 MiB; its answer
        reaches the ingest as ``IngestCancelled`` (2.3.0 Windows audit, AUD-W4-04)."""
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333333")
            rec = self._make_snapshot(cp_store, _sample_scene(b"C"))
            asked, stop = [], (lambda: False)

            def native_cancelled(fd, size, cancelled=None):
                asked.append(cancelled)
                return snapshot_blocks.CANCELLED
            with patch.object(snapshot_ingest, "segment_file_native", native_cancelled):
                with self.assertRaises(snapshot_ingest.IngestCancelled):
                    snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=snapshot_store.SnapshotStore(root),
                                                    cancelled=stop)
            self.assertEqual(asked, [stop], "the ingest's own cancellation never reached the native read")

    def test_ingested_verification_verifies_every_referenced_chunk_and_whole_file_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "22222222-2222-4222-8222-222222222222")
            chunk_store = snapshot_store.SnapshotStore(root)

            first_data = _sample_scene(b"A")
            second_data = _sample_scene(b"B")
            rec1 = self._make_snapshot(cp_store, first_data)
            stats1 = snapshot_ingest.ingest_snapshot(cp_store, rec1["id"], store=chunk_store)
            self.assertTrue(stats1["adopted"])
            self.assertGreater(stats1["new_chunks"], 2)

            # Second snapshot shares chunks with the first; verification must still decode and verify every chunk.
            rec2 = self._make_snapshot(cp_store, second_data)
            decoded_calls = []
            orig_decode = snapshot_store.decode_chunk

            def spy_decode(stored, codec, raw_size):
                decoded_calls.append(raw_size)
                return orig_decode(stored, codec, raw_size)

            with patch.object(snapshot_store, "decode_chunk", spy_decode):
                stats2 = snapshot_ingest.ingest_snapshot(cp_store, rec2["id"], store=chunk_store)
            self.assertTrue(stats2["adopted"])
            self.assertLess(stats2["new_chunks"], stats2["segments"])
            self.assertEqual(len(decoded_calls), stats2["segments"],
                             "verification must decode and verify every referenced chunk, including reused chunks")

            # Identical third snapshot adds 0 new chunks but still verifies every referenced chunk before adoption.
            rec3 = self._make_snapshot(cp_store, second_data)
            decoded_calls.clear()
            with patch.object(snapshot_store, "decode_chunk", spy_decode):
                stats3 = snapshot_ingest.ingest_snapshot(cp_store, rec3["id"], store=chunk_store)
            self.assertTrue(stats3["adopted"])
            self.assertEqual(stats3["new_chunks"], 0)
            self.assertEqual(len(decoded_calls), stats3["segments"])

            # Full restore still reassembles exact bytes for all three points.
            for rec, expected in ((rec1, first_data), (rec2, second_data), (rec3, second_data)):
                loaded = cp_store.load(rec["id"])
                self.assertEqual(loaded["storage"], "store")
                with tempfile.NamedTemporaryFile() as out:
                    chunk_store.reassemble(
                        f"{cp_store.session_id}/{rec['id']}", out,
                        expected_digest=bytes.fromhex(loaded["scene_hash"]),
                        expected_size=loaded["scene_bytes"], verify_chunks=True)
                    out.flush()
                    out.seek(0)   # Read through its own handle: Windows refuses a second open of a temporary file.
                    self.assertEqual(out.read(), expected)

    def test_same_length_corruption_in_reused_chunk_refuses_adoption_and_keeps_full_copy(self):
        for compress in (False, True):
            with self.subTest(compress=compress), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333331")
                chunk_store = snapshot_store.SnapshotStore(root)
                first_data = _sample_scene(b"A")
                second_data = _sample_scene(b"B")
                rec1 = self._make_snapshot(cp_store, first_data)
                stats1 = snapshot_ingest.ingest_snapshot(cp_store, rec1["id"], store=chunk_store, compress=compress)
                self.assertTrue(stats1["adopted"])

                # Flip one byte inside the first stored chunk WITHOUT changing the pack file's byte length.
                ref1 = f"{cp_store.session_id}/{rec1['id']}"
                _, _, ids1 = chunk_store.manifest(ref1)
                with chunk_store.reader() as conn:
                    locs1 = chunk_store.locations(conn, ids1)
                pack_id, offset, stored, _, _, _ = locs1[ids1[0]]
                pack_path = chunk_store.packs / snapshot_store.pack_name(pack_id)
                raw_pack = bytearray(pack_path.read_bytes())
                orig_len = len(raw_pack)
                raw_pack[offset + min(4, stored - 1)] ^= 0xFF
                pack_path.write_bytes(bytes(raw_pack))
                self.assertEqual(pack_path.stat().st_size, orig_len)

                def fake_native_segment(fd, size, cancelled=None):
                    os.lseek(fd, 0, os.SEEK_SET)
                    with os.fdopen(os.dup(fd), "rb") as handle:
                        seg = snapshot_blocks.BlendSegmenter(handle, size)
                        whole = hashlib.blake2b(digest_size=32)
                        out, pos = [], 0
                        for piece in seg:
                            whole.update(piece)
                            out.append((pos, len(piece), snapshot_store.digest(piece)))
                            pos += len(piece)
                        return out, whole.digest(), seg.format, seg.blocks, seg.fallback, pos

                # Both an identical snapshot (0 new chunks) and a partially-edited snapshot (shared chunks)
                # must fail verification on the native-segmenter path and preserve their intact scene.blend!
                for label, payload in (("identical", first_data), ("shared", second_data)):
                    with self.subTest(case=label):
                        rec = self._make_snapshot(cp_store, payload)
                        ref = f"{cp_store.session_id}/{rec['id']}"
                        with patch.object(snapshot_ingest, "segment_file_native", fake_native_segment):
                            with self.assertRaisesRegex(snapshot_ingest.IngestError, "full copy was kept"):
                                snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store, compress=compress)
                        self.assertEqual(cp_store.load(rec["id"]).get("storage", "full"), "full")
                        self.assertFalse(chunk_store.has_manifest(ref))
                        scene_path = cp_store.folder(rec["id"]) / "scene.blend"
                        self.assertEqual(scene_path.read_bytes(), payload)
                        _, copy_path = cp_store.recovery_copy(rec["id"])
                        try:
                            self.assertEqual(copy_path.read_bytes(), payload)
                        finally:
                            copy_path.unlink()

    def test_remove_leftover_copies_preserves_scene_blend_if_pack_corrupted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333332")
            chunk_store = snapshot_store.SnapshotStore(root)
            payload = _sample_scene(b"L")
            rec = self._make_snapshot(cp_store, payload)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                stats = snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store, compress=False)
            self.assertTrue(stats["adopted"])
            self.assertTrue((cp_store.folder(rec["id"]) / "scene.blend").exists())

            ref = f"{cp_store.session_id}/{rec['id']}"
            _, _, ids = chunk_store.manifest(ref)
            with chunk_store.reader() as conn:
                pack_id, offset, stored, _, _, _ = chunk_store.locations(conn, ids)[ids[0]]
            pack_path = chunk_store.packs / snapshot_store.pack_name(pack_id)
            raw_pack = bytearray(pack_path.read_bytes())
            raw_pack[offset + min(4, stored - 1)] ^= 0xFF
            pack_path.write_bytes(bytes(raw_pack))

            self.assertEqual(snapshot_ingest.remove_leftover_copies(cp_store, store=chunk_store), 0)
            self.assertEqual((cp_store.folder(rec["id"]) / "scene.blend").read_bytes(), payload)

    def test_ingested_verification_rejects_whole_file_digest_mismatch_even_when_all_chunks_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333334")
            chunk_store = snapshot_store.SnapshotStore(root)
            payload = _sample_scene(b"W")
            rec = self._make_snapshot(cp_store, payload)
            ref = f"{cp_store.session_id}/{rec['id']}"
            expected_segments = [0]

            def fake_native_wrong_whole_digest(fd, size, cancelled=None):
                os.lseek(fd, 0, os.SEEK_SET)
                with os.fdopen(os.dup(fd), "rb") as handle:
                    seg = snapshot_blocks.BlendSegmenter(handle, size)
                    whole = hashlib.blake2b(digest_size=32)
                    out, offset = [], 0
                    for piece in seg:
                        whole.update(piece)
                        out.append((offset, len(piece), snapshot_store.digest(piece)))
                        offset += len(piece)
                    real_digest = whole.digest()
                    wrong_digest = bytes([real_digest[0] ^ 0xFF]) + real_digest[1:]
                    expected_segments[0] = len(out)
                    return out, wrong_digest, seg.format, seg.blocks, seg.fallback, offset

            decoded_chunks = []
            orig_decode = snapshot_store.decode_chunk

            def spy_decode(stored, codec, raw_size):
                decoded_chunks.append(raw_size)
                return orig_decode(stored, codec, raw_size)

            with patch.object(snapshot_ingest, "segment_file_native", fake_native_wrong_whole_digest), \
                 patch.object(snapshot_store, "decode_chunk", spy_decode):
                with self.assertRaisesRegex(snapshot_ingest.IngestError,
                                            "Reassembled snapshot does not match its recorded hash"):
                    snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store)

            # Every chunk passed decode, size and per-chunk digest checks; only whole-file digest failed.
            self.assertGreater(expected_segments[0], 2)
            self.assertEqual(len(decoded_chunks), expected_segments[0])
            self.assertEqual(cp_store.load(rec["id"]).get("storage", "full"), "full")
            self.assertFalse(chunk_store.has_manifest(ref))
            self.assertEqual((cp_store.folder(rec["id"]) / "scene.blend").read_bytes(), payload)
            _, copy_path = cp_store.recovery_copy(rec["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), payload)
            finally:
                copy_path.unlink()

    def test_remove_leftover_copies_verifies_outside_profile_transaction_without_blocking_captures(self):
        from angelo_agent.checkpoint_transactions import _transaction, holds_transaction
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333335")
            chunk_store = snapshot_store.SnapshotStore(root)
            payload = _sample_scene(b"U")
            rec = self._make_snapshot(cp_store, payload)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store)["adopted"])
            self.assertTrue((cp_store.folder(rec["id"]) / "scene.blend").exists())

            in_verify = threading.Event()
            release_verify = threading.Event()
            verify_locks = []
            tx_store_locks = []
            orig_reassemble = snapshot_store.SnapshotStore.reassemble
            orig_tx = snapshot_ingest._transaction

            def paused_reassemble(store_self, *args, **kwargs):
                verify_locks.append((holds_transaction(root), store_self.holds_lock()))
                in_verify.set()
                self.assertTrue(release_verify.wait(host_waits.CAP_S))
                return orig_reassemble(store_self, *args, **kwargs)

            def spy_tx(tx_root):
                tx_store_locks.append(chunk_store.holds_lock())
                return orig_tx(tx_root)

            outcome, errors = [], []

            def run_cleanup():
                try:
                    with patch.object(snapshot_store.SnapshotStore, "reassemble", paused_reassemble), \
                         patch.object(snapshot_ingest, "_transaction", spy_tx):
                        outcome.append(snapshot_ingest.remove_leftover_copies(cp_store, store=chunk_store))
                except Exception as exc:
                    errors.append(exc)

            worker = threading.Thread(target=run_cleanup, daemon=True)
            worker.start()
            try:
                self.assertTrue(in_verify.wait(host_waits.CAP_S), "cleanup must reach store verification")
                # Concurrent capture & profile transaction must succeed immediately while verification pauses.
                concurrent_payload = _sample_scene(b"C")
                with _transaction(root):
                    concurrent_rec = self._make_snapshot(cp_store, concurrent_payload)
                self.assertEqual(cp_store.load(concurrent_rec["id"])["state"], "READY")
            finally:
                release_verify.set()
                worker.join(timeout=host_waits.CAP_S)

            self.assertEqual(errors, [])
            self.assertEqual(outcome, [1])
            self.assertEqual(verify_locks, [(False, True)],
                             "leftover verification must hold store lock without holding profile transaction")
            self.assertTrue(tx_store_locks and all(held is False for held in tx_store_locks),
                            "store lock must never be held when acquiring profile transaction")
            self.assertFalse((cp_store.folder(rec["id"]) / "scene.blend").exists())
            self.assertEqual((cp_store.folder(concurrent_rec["id"]) / "scene.blend").read_bytes(), concurrent_payload)

    def test_remove_leftover_copies_keeps_full_copy_if_manifest_pin_or_file_changes_after_verify(self):
        import sqlite3
        from contextlib import closing
        from angelo_agent.checkpoint_capture_pins import abandon_capture_pin, acquire_capture_pin

        cases = ("manifest_dropped", "manifest_replaced", "capture_pin_active", "file_replaced", "file_modified")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333336")
                chunk_store = snapshot_store.SnapshotStore(root)
                payload = _sample_scene(b"T")
                rec = self._make_snapshot(cp_store, payload)
                ref = f"{cp_store.session_id}/{rec['id']}"
                with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                    self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store)["adopted"])
                scene_path = cp_store.folder(rec["id"]) / "scene.blend"
                self.assertTrue(scene_path.exists())

                orig_tx = snapshot_ingest._transaction
                tx_count = [0]
                pins = []

                def mutate_before_unlink(tx_root):
                    tx_count[0] += 1
                    if tx_count[0] == 3:
                        if case == "manifest_dropped":
                            with chunk_store.writer() as writer:
                                writer.drop_manifests([ref])
                        elif case == "manifest_replaced":
                            with closing(sqlite3.connect(str(chunk_store.directory / "index.sqlite"))) as db, db:
                                db.execute("UPDATE manifests SET chunk_ids = ? WHERE ref = ?",
                                           (snapshot_store.encode_ids([999999]), ref))
                        elif case == "capture_pin_active":
                            with orig_tx(cp_store.root):
                                pins.append(acquire_capture_pin(cp_store.root, cp_store.session_id, rec["id"]))
                        elif case == "file_replaced":
                            scene_path.unlink()
                            scene_path.write_bytes(payload)
                        elif case == "file_modified":
                            scene_path.write_bytes(payload + b"extra")
                    return orig_tx(tx_root)

                try:
                    with patch.object(snapshot_ingest, "_transaction", mutate_before_unlink):
                        removed = snapshot_ingest.remove_leftover_copies(cp_store, store=chunk_store)
                finally:
                    for pin in pins:
                        abandon_capture_pin(pin)

                self.assertEqual(tx_count[0], 3)
                self.assertEqual(removed, 0, f"full copy must NOT be unlinked when {case}")
                self.assertTrue(scene_path.exists())
                expected_bytes = payload + b"extra" if case == "file_modified" else payload
                self.assertEqual(scene_path.read_bytes(), expected_bytes)

    def test_concurrent_compaction_during_ingest_verification_succeeds_with_strict_lock_order(self):
        from angelo_agent import snapshot_maintenance, snapshot_store_writer
        from angelo_agent.checkpoint_transactions import _transaction, holds_transaction

        class _NoPreadOS:
            def __getattr__(self, name):
                if name == "pread":
                    raise AttributeError(name)
                return getattr(os, name)

        def make_doc(blocks):
            return _blend_v1([(b"DATA", data) for data in blocks])

        self.assertEqual(snapshot_maintenance.STORE_LOCK_WAIT_UNDER_TRANSACTION, 0)
        scenarios = (
            ("multi_pack_posix", True, False),
            ("multi_pack_windows_sequential", True, True),
            ("single_pack_posix", False, False),
        )
        for label, multi_pack, simulate_no_pread in scenarios:
            with self.subTest(scenario=label), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333337")
                chunk_store = snapshot_store.SnapshotStore(root)

                with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 128 * 1024), \
                     patch.object(snapshot_store_writer, "COMPACT_MIN_DEAD_BYTES", 16 * 1024):
                    shared_a = bytes([11]) * (40 * 1024)
                    dead_a = bytes([12]) * (120 * 1024)
                    shared_b = bytes([21]) * (40 * 1024)
                    dead_b = bytes([22]) * (120 * 1024)
                    anchor = bytes([31]) * (64 * 1024)

                    if multi_pack:
                        # Seed two sealed packs with both shared live chunks and dead space, plus a newer pack.
                        r_dead1 = self._make_snapshot(cp_store, make_doc([shared_a, dead_a]))
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_dead1["id"], store=chunk_store, compress=False)["adopted"])
                        r_dead2 = self._make_snapshot(cp_store, make_doc([shared_b, dead_b]))
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_dead2["id"], store=chunk_store, compress=False)["adopted"])
                        dead_refs = [f"{cp_store.session_id}/{r_dead1['id']}", f"{cp_store.session_id}/{r_dead2['id']}"]
                        r_anchor = self._make_snapshot(cp_store, make_doc([anchor]))
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_anchor["id"], store=chunk_store, compress=False)["adopted"])
                        target_payload = make_doc([shared_a, shared_b])
                        r_keep = self._make_snapshot(cp_store, target_payload)
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_keep["id"], store=chunk_store, compress=False)["adopted"])
                    else:
                        # Keep ALL chunks of target_payload inside a single sealed pack (pack 1) with dead space.
                        shared_a1 = bytes([11]) * (24 * 1024)
                        shared_a2 = bytes([13]) * (24 * 1024)
                        target_payload = _blend_v1([(b"OB\x00\x00", b"OB1" + b"\x00" * 61), (b"DATA", shared_a1),
                                                    (b"OB\x00\x00", b"OB2" + b"\x00" * 61), (b"DATA", shared_a2)])
                        r_keep = self._make_snapshot(cp_store, target_payload)
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_keep["id"], store=chunk_store, compress=False)["adopted"])
                        r_dead1 = self._make_snapshot(cp_store, make_doc([dead_a]))
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_dead1["id"], store=chunk_store, compress=False)["adopted"])
                        dead_refs = [f"{cp_store.session_id}/{r_dead1['id']}"]
                        r_anchor = self._make_snapshot(cp_store, make_doc([anchor]))
                        self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_anchor["id"], store=chunk_store, compress=False)["adopted"])

                    with chunk_store.writer() as writer:
                        writer.drop_manifests(dead_refs)
                        writer.collect_garbage()
                        candidates = writer.compaction_candidates()
                    self.assertGreaterEqual(len(candidates), 2 if multi_pack else 1)

                    keep_ref = f"{cp_store.session_id}/{r_keep['id']}"
                    _, _, keep_ids = chunk_store.manifest(keep_ref)
                    with chunk_store.reader() as conn:
                        keep_packs = {chunk_store.locations(conn, keep_ids)[cid][0] for cid in keep_ids}
                    self.assertEqual(len(keep_packs), 2 if multi_pack else 1)
                    self.assertTrue(keep_packs.issubset(set(candidates)))

                    # Now ingest another snapshot referencing the exact same pack(s) while compaction races it.
                    r_new = self._make_snapshot(cp_store, target_payload)
                    orig_decoded = snapshot_store.SnapshotStore._decoded_chunks
                    orig_adopt = snapshot_ingest._adopt
                    orig_locked = snapshot_store.SnapshotStore.locked
                    verify_locks = []
                    adopt_locks = []
                    maint_busy = []
                    compact_reclaimed = []
                    compact_errors = []
                    compactor_thread = []
                    compactor_tid = [None]
                    compactor_tried_nonblocking = threading.Event()
                    compactor_waiting_on_lock = threading.Event()

                    def spy_locked(store_self, timeout=30, *, _create=False):
                        if (threading.get_ident() == compactor_tid[0]
                                and compactor_tried_nonblocking.is_set() and timeout > 0):
                            compactor_waiting_on_lock.set()
                        return orig_locked(store_self, timeout=timeout, _create=_create)

                    def run_blocking_compactor():
                        compactor_tid[0] = threading.get_ident()
                        try:
                            # First verify production non-blocking compact() defers immediately on contention.
                            try:
                                snapshot_maintenance.compact(cp_store, chunk_store)
                                maint_busy.append(False)
                            except snapshot_store.StoreBusy:
                                maint_busy.append(True)
                            compactor_tried_nonblocking.set()
                            # Then wait for verification to release store.lock and compact the candidate pack(s).
                            reclaimed = 0
                            with _transaction(root):
                                with chunk_store.writer(timeout=host_waits.CAP_S) as writer:
                                    for pack in writer.compaction_candidates():
                                        reclaimed += writer.compact_pack(pack)
                            compact_reclaimed.append(reclaimed)
                        except Exception as exc:
                            compact_errors.append(exc)
                            compactor_tried_nonblocking.set()
                            compactor_waiting_on_lock.set()

                    def racing_decoded(store_self, folder, ids, locations, verify):
                        verify_locks.append((store_self.holds_lock(), holds_transaction(root)))
                        gen = orig_decoded(store_self, folder, ids, locations, verify)
                        first = True
                        for chunk in gen:
                            yield chunk
                            if first:
                                first = False
                                t = threading.Thread(target=run_blocking_compactor, daemon=True)
                                compactor_thread.append(t)
                                t.start()
                                self.assertTrue(compactor_tried_nonblocking.wait(host_waits.CAP_S),
                                                "compactor must attempt production compact() while verify holds store.lock")
                                self.assertTrue(compactor_waiting_on_lock.wait(host_waits.CAP_S),
                                                "blocking compactor must reach held store.lock during verification")
                                self.assertTrue(t.is_alive(), "compactor must wait on store lock during verification")

                    def spy_adopt(checkpoints_arg, identity_arg, ref_arg, info_arg, digest_arg, store_arg, **kwargs):
                        adopt_locks.append((store_arg.holds_lock(), holds_transaction(root)))
                        return orig_adopt(checkpoints_arg, identity_arg, ref_arg, info_arg, digest_arg, store_arg, **kwargs)

                    patches = [
                        patch.object(snapshot_store.SnapshotStore, "locked", spy_locked),
                        patch.object(snapshot_store.SnapshotStore, "_decoded_chunks", racing_decoded),
                        patch.object(snapshot_ingest, "_adopt", spy_adopt),
                    ]
                    if simulate_no_pread:
                        patches.append(patch.object(snapshot_store, "os", _NoPreadOS()))

                    from contextlib import ExitStack
                    with ExitStack() as stack:
                        for p in patches:
                            stack.enter_context(p)
                        stats = snapshot_ingest.ingest_snapshot(cp_store, r_new["id"], store=chunk_store, compress=False)

                    self.assertEqual(len(compactor_thread), 1)
                    compactor_thread[0].join(timeout=host_waits.CAP_S)
                    self.assertFalse(compactor_thread[0].is_alive())
                    self.assertEqual(compact_errors, [])
                    self.assertEqual(maint_busy, [True], "production compact() must defer immediately on busy store")
                    self.assertTrue(stats["adopted"])
                    self.assertGreater(compact_reclaimed[0], 0, "compaction must actually reclaim packs after verify")
                    self.assertEqual(verify_locks, [(True, False)],
                                     "verification must hold store lock and not profile transaction")
                    self.assertEqual(adopt_locks, [(False, False)],
                                     "store lock must be released BEFORE _adopt acquires profile transaction")

                    for rec_check in (r_keep, r_new):
                        _, copy_path = cp_store.recovery_copy(rec_check["id"])
                        try:
                            self.assertEqual(copy_path.read_bytes(), target_payload)
                        finally:
                            copy_path.unlink()

    def test_startup_recovery_queues_pending_snapshots_and_retries_leftovers_on_profile_or_store_contention(self):
        from angelo_agent.checkpoint_transactions import ProfileBusy

        for contention in ("profile_busy", "store_busy"):
            with self.subTest(contention=contention), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333339")
                chunk_store = snapshot_store.SnapshotStore(root)

                payload_leftover = _sample_scene(b"L")
                payload_pending = _sample_scene(b"P")
                rec_leftover = self._make_snapshot(cp_store, payload_leftover)
                rec_pending = self._make_snapshot(cp_store, payload_pending)
                with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                    self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec_leftover["id"], store=chunk_store)["adopted"])
                self.assertTrue((cp_store.folder(rec_leftover["id"]) / "scene.blend").exists())
                self.assertEqual(cp_store.load(rec_pending["id"]).get("storage", "full"), "full")

                worker = snapshot_worker.SnapshotWorker(root)
                worker.submit_recovery()
                leftover_ref = f"{cp_store.session_id}/{rec_leftover['id']}"

                if contention == "profile_busy":
                    # Simulate a second instance holding checkpoint.lock (> 2s Restore) right when
                    # remove_leftover_copies reacquires _transaction AFTER verifying the specific leftover.
                    orig_tx = snapshot_ingest._transaction
                    orig_reassemble = snapshot_store.SnapshotStore.reassemble
                    reassemble_calls = []
                    arm_post_verify_busy = [False]
                    post_verify_busy_fired = [0]

                    def spy_reassemble(store_self, ref, *args, **kwargs):
                        result = orig_reassemble(store_self, ref, *args, **kwargs)
                        if ref == leftover_ref:
                            reassemble_calls.append(ref)
                            if len(reassemble_calls) == 1:
                                arm_post_verify_busy[0] = True
                        return result

                    def busy_on_post_verify(tx_root):
                        if arm_post_verify_busy[0]:
                            arm_post_verify_busy[0] = False
                            post_verify_busy_fired[0] += 1
                            raise ProfileBusy("Another app is updating snapshots; retry after it finishes")
                        return orig_tx(tx_root)

                    with patch.object(snapshot_store.SnapshotStore, "reassemble", spy_reassemble), \
                         patch.object(snapshot_ingest, "_transaction", busy_on_post_verify), \
                         patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01):
                        worker.run_pending()
                    self.assertEqual(post_verify_busy_fired[0], 1,
                                     "ProfileBusy must fire on the post-verification _transaction reacquire")
                    self.assertEqual(len(reassemble_calls), 2,
                                     "leftover retry must verify the leftover afresh before deleting it")
                else:
                    # Simulate another instance holding store.lock during startup leftover verification.
                    orig_locked = snapshot_store.SnapshotStore.locked
                    lock_calls = [0]

                    def busy_once(store_self, timeout=30, *, _create=False):
                        if not _create:
                            lock_calls[0] += 1
                            if lock_calls[0] == 1:
                                self.assertEqual(timeout, 0, "worker leftover cleanup must not block 30s on store.lock")
                                raise snapshot_store.StoreBusy("Another app is updating the snapshot store")
                        return orig_locked(store_self, timeout=timeout, _create=_create)

                    with patch.object(snapshot_store.SnapshotStore, "locked", busy_once), \
                         patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01):
                        worker.run_pending()
                    self.assertGreaterEqual(lock_calls[0], 2)

                events = []
                while not worker.events.empty():
                    events.append(worker.events.get_nowait())
                self.assertEqual(events[0]["kind"], "recovered")
                self.assertEqual(events[0]["queued"], 1)
                self.assertEqual(events[0]["leftovers"], 0)
                self.assertTrue(events[0].get("leftovers_deferred"))
                self.assertFalse(any(e["kind"] == "failed" for e in events), events)
                self.assertEqual([e["kind"] for e in events[1:]], ["ingested", "leftovers"],
                                 "pending ingestion must complete before leftover cleanup")

                # Pending READY snapshot was queued & migrated; leftover was cleaned on retry.
                self.assertEqual(cp_store.load(rec_pending["id"])["storage"], "store")
                self.assertFalse((cp_store.folder(rec_pending["id"]) / "scene.blend").exists())
                self.assertFalse((cp_store.folder(rec_leftover["id"]) / "scene.blend").exists())
                for rec_ok, expected in ((rec_leftover, payload_leftover), (rec_pending, payload_pending)):
                    _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                    try:
                        self.assertEqual(copy_path.read_bytes(), expected)
                    finally:
                        copy_path.unlink()

    def test_maintenance_never_stalls_capture_when_store_lock_is_held(self):
        from angelo_agent import snapshot_maintenance, snapshot_store_writer
        from angelo_agent.checkpoint_transactions import holds_transaction, lock_descriptor

        self.assertEqual(snapshot_maintenance.STORE_LOCK_WAIT_UNDER_TRANSACTION, 0)
        for mode in ("in_process_leftover_verify", "cross_process_store_lock"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-33333333333a")
                chunk_store = snapshot_store.SnapshotStore(root)

                # Seed an adopted leftover, an orphan manifest (pruned record), and a compactable pack.
                rec_leftover = self._make_snapshot(cp_store, _sample_scene(b"V"))
                with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                    self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec_leftover["id"], store=chunk_store)["adopted"])
                rec_orphan = self._make_snapshot(cp_store, _sample_scene(b"O"))
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec_orphan["id"], store=chunk_store)["adopted"])
                plan = cp_store.prune_plan({"max_count": 1, "max_bytes": 0},
                                           protected_refs=[f"{cp_store.session_id}/{rec_leftover['id']}"])
                cp_store.prune(plan, user_confirmed=True,
                               protected_refs=[f"{cp_store.session_id}/{rec_leftover['id']}"])

                # Keep the store lock held while running maintenance and a concurrent capture.
                in_verify = threading.Event()
                release_verify = threading.Event()
                holder_errors = []
                holder_thread = None
                ext_fd = None
                release_ext = None

                if mode == "in_process_leftover_verify":
                    orig_reassemble = snapshot_store.SnapshotStore.reassemble

                    def paused_reassemble(store_self, *args, **kwargs):
                        in_verify.set()
                        self.assertTrue(release_verify.wait(host_waits.CAP_S))
                        return orig_reassemble(store_self, *args, **kwargs)

                    def run_leftovers():
                        try:
                            with patch.object(snapshot_store.SnapshotStore, "reassemble", paused_reassemble):
                                snapshot_ingest.remove_leftover_copies(cp_store, store=chunk_store)
                        except Exception as exc:
                            holder_errors.append(exc)

                    holder_thread = threading.Thread(target=run_leftovers, daemon=True)
                    holder_thread.start()
                    self.assertTrue(in_verify.wait(host_waits.CAP_S))
                else:
                    # Simulate a second Blender instance holding store.lock via an independent fd.
                    ext_fd = os.open(chunk_store.directory / snapshot_store.LOCK_NAME, os.O_RDWR)
                    release_ext = lock_descriptor(ext_fd, 0, "busy")

                try:
                    # Both maintenance sites try store.lock non-blocking (timeout=0) and defer cleanly.
                    orig_locked = snapshot_store.SnapshotStore.locked
                    observed_timeouts = []

                    def spy_locked(store_self, timeout=30, *, _create=False):
                        observed_timeouts.append(timeout)
                        return orig_locked(store_self, timeout=timeout, _create=_create)

                    with patch.object(snapshot_store.SnapshotStore, "locked", spy_locked):
                        with self.assertRaises(snapshot_store.StoreBusy):
                            snapshot_maintenance.drop_orphan_manifests(cp_store, chunk_store)
                        with self.assertRaises(snapshot_store.StoreBusy):
                            snapshot_maintenance.compact(cp_store, chunk_store)
                        cleanup = snapshot_maintenance.clean_store(root)
                    self.assertEqual(observed_timeouts, [0, 0, 0],
                                     "maintenance under transaction must always try store.lock non-blocking (timeout=0)")
                    self.assertTrue(cleanup.get("busy"))
                    self.assertFalse(holds_transaction(root))

                    # A new capture running alongside contending maintenance completes while store.lock stays held.
                    stop_maint = threading.Event()
                    maint_attempted = threading.Event()
                    capture_done = threading.Event()
                    maint_after_capture = threading.Event()
                    maint_runs = [0]
                    maint_errors = []

                    def spam_maint():
                        try:
                            while not stop_maint.is_set():
                                res = snapshot_maintenance.clean_store(root)
                                self.assertTrue(res.get("busy"))
                                maint_runs[0] += 1
                                maint_attempted.set()
                                if capture_done.is_set():
                                    maint_after_capture.set()
                        except Exception as exc:
                            maint_errors.append(exc)
                            maint_attempted.set()
                            maint_after_capture.set()

                    m_thread = threading.Thread(target=spam_maint, daemon=True)
                    m_thread.start()
                    try:
                        self.assertTrue(maint_attempted.wait(host_waits.CAP_S),
                                        "maintenance thread must attempt the held store.lock before capture")
                        cap_payload = _sample_scene(b"N")
                        cap_rec = self._make_snapshot(cp_store, cap_payload)
                        self.assertEqual(cp_store.load(cap_rec["id"])["state"], "READY")
                        capture_done.set()
                        self.assertTrue(maint_after_capture.wait(host_waits.CAP_S),
                                        "maintenance must still observe busy while holder keeps store.lock")
                        if holder_thread is not None:
                            self.assertFalse(release_verify.is_set())
                            self.assertTrue(holder_thread.is_alive())
                    finally:
                        stop_maint.set()
                        m_thread.join(timeout=host_waits.CAP_S)
                    self.assertEqual(maint_errors, [])
                    self.assertGreaterEqual(maint_runs[0], 2)
                finally:
                    if holder_thread is not None:
                        release_verify.set()
                        holder_thread.join(timeout=host_waits.CAP_S)
                    if release_ext is not None:
                        release_ext()
                    if ext_fd is not None:
                        os.close(ext_fd)
                self.assertEqual(holder_errors, [])
                # Silence unused import check when running minimal subset.
                self.assertTrue(hasattr(snapshot_store_writer, "StoreWriter"))

    def test_ingest_adoption_refuses_manifest_chunk_list_change_with_same_digest_and_size(self):
        import sqlite3
        from contextlib import closing

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-33333333333b")
            chunk_store = snapshot_store.SnapshotStore(root)
            payload = _sample_scene(b"M")
            rec = self._make_snapshot(cp_store, payload)
            ref = f"{cp_store.session_id}/{rec['id']}"

            orig_tx = snapshot_ingest._transaction
            tx_calls = [0]
            mutated = [False]

            def mutate_manifest_before_adopt(tx_root):
                tx_calls[0] += 1
                if tx_calls[0] == 2:
                    # After verification released store.lock and right before _adopt takes _transaction,
                    # reorder the manifest's chunk_ids while keeping file_digest and file_size identical.
                    file_digest, file_size, ids = chunk_store.manifest(ref)
                    reordered = list(reversed(ids))
                    self.assertNotEqual(reordered, list(ids))
                    with closing(sqlite3.connect(str(chunk_store.directory / "index.sqlite"))) as db, db:
                        db.execute("UPDATE manifests SET chunk_ids = ? WHERE ref = ?",
                                   (snapshot_store.encode_ids(reordered), ref))
                    # Digest-only check would still pass!
                    self.assertTrue(chunk_store.has_manifest(ref, file_digest))
                    self.assertEqual(chunk_store.manifest(ref)[1], file_size)
                    mutated[0] = True
                return orig_tx(tx_root)

            with patch.object(snapshot_ingest, "_transaction", mutate_manifest_before_adopt):
                with self.assertRaisesRegex(snapshot_ingest.IngestError, "verified manifest disappeared"):
                    snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store)

            self.assertTrue(mutated[0])
            self.assertEqual(cp_store.load(rec["id"]).get("storage", "full"), "full")
            self.assertEqual((cp_store.folder(rec["id"]) / "scene.blend").read_bytes(), payload)
            _, copy_path = cp_store.recovery_copy(rec["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), payload)
            finally:
                copy_path.unlink()

    def test_corrupt_manifest_zlib_preserves_full_copy_and_recovers_other_snapshots(self):
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333338")
            chunk_store = snapshot_store.SnapshotStore(root)

            payload_bad = _sample_scene(b"1")
            payload_good = _sample_scene(b"2")
            payload_pending = _sample_scene(b"3")
            rec_bad = self._make_snapshot(cp_store, payload_bad)
            rec_good = self._make_snapshot(cp_store, payload_good)
            rec_pending = self._make_snapshot(cp_store, payload_pending)

            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec_bad["id"], store=chunk_store)["adopted"])
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec_good["id"], store=chunk_store)["adopted"])

            # Corrupt the first leftover snapshot's compressed chunk_ids blob so zlib.decompress fails.
            bad_ref = f"{cp_store.session_id}/{rec_bad['id']}"
            with closing(sqlite3.connect(str(chunk_store.directory / "index.sqlite"))) as db, db:
                db.execute("UPDATE manifests SET chunk_ids = ? WHERE ref = ?", (b"not-valid-zlib-data", bad_ref))

            worker = snapshot_worker.SnapshotWorker(root)
            worker.submit_recovery()
            worker.run_pending()

            events = []
            while not worker.events.empty():
                events.append(worker.events.get_nowait())
            self.assertEqual(events[0]["kind"], "recovered")
            self.assertEqual(events[0]["leftovers"], 0)
            self.assertTrue(events[0].get("leftovers_deferred"))
            self.assertEqual(events[0]["queued"], 1)
            self.assertEqual([e["kind"] for e in events[1:]], ["ingested", "leftovers"])
            self.assertEqual(events[2]["leftovers"], 1)

            # Damaged leftover's full copy survives; healthy leftover removed; pending snapshot ingested.
            self.assertEqual((cp_store.folder(rec_bad["id"]) / "scene.blend").read_bytes(), payload_bad)
            self.assertFalse((cp_store.folder(rec_good["id"]) / "scene.blend").exists())
            self.assertEqual(cp_store.load(rec_pending["id"])["storage"], "store")

            for rec_ok, expected in ((rec_good, payload_good), (rec_pending, payload_pending)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

            # Known limit: Restore selects the store for the damaged record and raises ValueError (no orphan recovery file).
            with self.assertRaisesRegex(ValueError, "corrupted"):
                cp_store.recovery_copy(rec_bad["id"])
            recoveries_dir = cp_store.directory / "recoveries"
            if recoveries_dir.exists():
                self.assertEqual(list(recoveries_dir.iterdir()), [])

    def test_ingested_verification_still_rejects_truncated_pack_for_reused_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333333")
            chunk_store = snapshot_store.SnapshotStore(root)
            payload = _sample_scene(b"Z")
            rec1 = self._make_snapshot(cp_store, payload)
            snapshot_ingest.ingest_snapshot(cp_store, rec1["id"], store=chunk_store)

            # Truncate the pack file on disk; reusing those chunks must still fail verification!
            ref1 = f"{cp_store.session_id}/{rec1['id']}"
            file_digest, file_size, ids = chunk_store.manifest(ref1)
            with chunk_store.reader() as conn:
                locs = chunk_store.locations(conn, ids)
            expected_chunks = [locs[cid][5] for cid in ids]

            packs = sorted(chunk_store.packs.glob("pack-*.dat"))
            self.assertTrue(packs)
            packs[0].write_bytes(b"short")

            with self.assertRaisesRegex(ValueError, "truncated"):
                chunk_store.reassemble(
                    ref1, None, expected_digest=file_digest, expected_size=file_size,
                    verify_chunks=True, expected_chunks=expected_chunks)

            rec2 = self._make_snapshot(cp_store, payload)
            with self.assertRaises((ValueError, snapshot_ingest.IngestError)):
                snapshot_ingest.ingest_snapshot(cp_store, rec2["id"], store=chunk_store)
            self.assertEqual(cp_store.load(rec2["id"]).get("storage", "full"), "full")

    def test_native_segmenter_path_reads_only_new_chunks_and_matches_python_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cp_store = checkpoints.CheckpointStore(root, "44444444-4444-4444-8444-444444444444")
            chunk_store = snapshot_store.SnapshotStore(root)
            data1 = _sample_scene(b"X")
            data2 = _sample_scene(b"Y")

            def fake_native_segment(fd, size, cancelled=None):
                os.lseek(fd, 0, os.SEEK_SET)
                with os.fdopen(os.dup(fd), "rb") as handle:
                    seg = snapshot_blocks.BlendSegmenter(handle, size)
                    whole = hashlib.blake2b(digest_size=32)
                    out, offset = [], 0
                    for piece in seg:
                        whole.update(piece)
                        out.append((offset, len(piece), snapshot_store.digest(piece)))
                        offset += len(piece)
                    return out, whole.digest(), seg.format, seg.blocks, seg.fallback, offset

            rec1 = self._make_snapshot(cp_store, data1)
            with patch.object(snapshot_ingest, "segment_file_native", fake_native_segment):
                stats1 = snapshot_ingest.ingest_snapshot(cp_store, rec1["id"], store=chunk_store)
            self.assertTrue(stats1["adopted"])
            self.assertEqual(stats1["format"], "blocks-v1")

            rec2 = self._make_snapshot(cp_store, data2)
            read_at_calls = []
            orig_read_at = snapshot_ingest.read_at

            def spy_read_at(fd, length, offset):
                read_at_calls.append((offset, length))
                return orig_read_at(fd, length, offset)

            with patch.object(snapshot_ingest, "segment_file_native", fake_native_segment), \
                 patch.object(snapshot_ingest, "read_at", spy_read_at):
                stats2 = snapshot_ingest.ingest_snapshot(cp_store, rec2["id"], store=chunk_store)
            self.assertTrue(stats2["adopted"])
            self.assertEqual(len(read_at_calls), stats2["new_chunks"],
                             "native segment path must only read_at unstored chunks")

    def test_superseded_maintenance_retry_refreshes_policy_and_protection_on_main_thread(self):
        import time
        from angelo_agent import snapshot_retention, snapshot_service
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore
        from angelo_agent.checkpoint_transactions import ProfileBusy

        for mode in ("superseded_by_newer_policy_request",
                     "policy_saved_externally_during_contention",
                     "protection_added_on_main_thread_before_retry"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-33333333333c")
                chunk_store = snapshot_store.SnapshotStore(root)
                p1, p2 = _sample_scene(b"1"), _sample_scene(b"2")
                r1 = self._make_snapshot(cp_store, p1)
                r2 = self._make_snapshot(cp_store, p2)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r1["id"], store=chunk_store)["adopted"])
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r2["id"], store=chunk_store)["adopted"])

                controller = types.SimpleNamespace(
                    checkpoints=cp_store, state={"id": cp_store.session_id},
                    request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
                )
                ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)
                snapshot_service.stop()
                allow_busy = threading.Event()
                maintained_events = []
                orig_emit = snapshot_worker.SnapshotWorker._emit

                def spy_emit(worker_self, kind, **data):
                    result = orig_emit(worker_self, kind, **data)
                    if kind == "maintained":
                        maintained_events.append(data["summary"])
                    return result

                with patch.object(snapshot_worker.SnapshotWorker, "_emit", spy_emit):
                    try:
                        worker = snapshot_service.start(root)
                        self.assertIsNotNone(worker)
                        # Drain initial startup recovery/maintenance under default 2 GiB policy.
                        host_waits.until(
                            lambda: len(maintained_events) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial startup recovery/maintenance",
                        )
                        maintained_events.clear()
                        worker.submit_maintenance({"max_bytes": 0, "max_count": 0}, (), 0)
                        host_waits.until(
                            lambda: len(maintained_events) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="unlimited maintenance drain",
                        )
                        maintained_events.clear()

                        # Save restrictive 1-snapshot limit.
                        policy_store = CheckpointPolicyStore(root)
                        policy_store.save({"max_count": 1, "max_bytes": 0}, user_confirmed=True)

                        tx_entered = threading.Event()
                        tx_calls = [0]
                        orig_tx = snapshot_retention._transaction

                        def contend_first_tx(tx_root):
                            tx_calls[0] += 1
                            if tx_calls[0] == 1:
                                tx_entered.set()
                                self.assertTrue(allow_busy.wait(host_waits.CAP_S))
                                raise ProfileBusy("Another app is updating snapshots; retry after it finishes")
                            return orig_tx(tx_root)

                        with patch.object(snapshot_retention, "_transaction", contend_first_tx), \
                             patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.02):
                            snapshot_service.request_maintenance(ui)
                            self.assertTrue(tx_entered.wait(host_waits.CAP_S), "retention must reach profile transaction")

                            if mode == "superseded_by_newer_policy_request":
                                policy_store.save({"max_count": 0, "max_bytes": 0}, user_confirmed=True)
                                snapshot_service.request_maintenance(ui)
                            elif mode == "policy_saved_externally_during_contention":
                                policy_store.save({"max_count": 0, "max_bytes": 0}, user_confirmed=True)
                            else:
                                controller.request_checkpoint = r1["id"]

                            allow_busy.set()
                            host_waits.until(
                                lambda: len(maintained_events) >= 1 and worker.pending() == 0 and worker.events.empty(),
                                pump=lambda: snapshot_service.pump(ui),
                                what="retried maintenance completion",
                            )
                            # Give any stale queued retry time to drain if the bug exists.
                            time.sleep(0.08)
                            snapshot_service.pump(ui)
                    finally:
                        allow_busy.set()
                        snapshot_service.stop()

                if mode == "protection_added_on_main_thread_before_retry":
                    self.assertTrue(cp_store.availability(r1["id"])["available"],
                                    "newly protected oldest point must survive retry")
                    _, copy_path = cp_store.recovery_copy(r1["id"])
                    try:
                        self.assertEqual(copy_path.read_bytes(), p1)
                    finally:
                        copy_path.unlink()
                    self.assertEqual(cp_store.availability(r2["id"])["state"], "PRUNED")
                else:
                    for rec_ok, expected in ((r1, p1), (r2, p2)):
                        self.assertTrue(cp_store.availability(rec_ok["id"])["available"],
                                        f"both points must remain restorable under unlimited policy ({mode})")
                        _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                        try:
                            self.assertEqual(copy_path.read_bytes(), expected)
                        finally:
                            copy_path.unlink()

    def test_startup_recovery_survives_long_restore_beyond_retry_budget_and_runs_leftovers_after_ingest(self):
        from angelo_agent import snapshot_service
        from angelo_agent.checkpoint_transactions import ProfileBusy

        # (A) Lock held beyond all 4 initial attempts and released with an otherwise idle queue (no restart).
        with self.subTest(mode="idle_release_past_retry_budget"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-33333333333d")
            chunk_store = snapshot_store.SnapshotStore(root)

            p_left, p1, p2 = _sample_scene(b"L"), _sample_scene(b"1"), _sample_scene(b"2")
            r_left = self._make_snapshot(cp_store, p_left)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])
            r1 = self._make_snapshot(cp_store, p1)
            r2 = self._make_snapshot(cp_store, p2)

            restore_active = threading.Event()
            restore_active.set()
            past_budget = threading.Event()
            busy_attempts = [0]
            call_order = []
            orig_tx = snapshot_ingest._transaction
            orig_ingest = snapshot_worker.ingest_snapshot
            orig_leftovers = snapshot_worker.remove_leftover_copies

            def held_by_restore(tx_root):
                if restore_active.is_set():
                    busy_attempts[0] += 1
                    if busy_attempts[0] > snapshot_worker.BUSY_RETRIES + 1:
                        past_budget.set()
                    raise ProfileBusy("Another app is updating snapshots; retry after it finishes")
                return orig_tx(tx_root)

            def track_ingest(store_arg, identity_arg, **kwargs):
                call_order.append(("ingest", identity_arg))
                return orig_ingest(store_arg, identity_arg, **kwargs)

            def track_leftovers(*args, **kwargs):
                call_order.append(("leftovers",))
                return orig_leftovers(*args, **kwargs)

            worker = snapshot_worker.SnapshotWorker(root)
            patches = [
                patch.object(snapshot_ingest, "_transaction", held_by_restore),
                patch.object(snapshot_worker, "ingest_snapshot", track_ingest),
                patch.object(snapshot_worker, "remove_leftover_copies", track_leftovers),
                patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01),
            ]
            if hasattr(snapshot_worker, "RECOVERY_DEFER_DELAY"):
                patches.append(patch.object(snapshot_worker, "RECOVERY_DEFER_DELAY", 0.02))
            from contextlib import ExitStack
            try:
                with ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    worker.start()
                    worker.submit_recovery()
                    self.assertTrue(past_budget.wait(host_waits.CAP_S),
                                    f"deferred startup scan must remain eligible past {snapshot_worker.BUSY_RETRIES + 1} attempts (saw {busy_attempts[0]})")
                    restore_active.clear()
                    host_waits.until(
                        lambda: (cp_store.load(r1["id"]).get("storage") == "store"
                                 and cp_store.load(r2["id"]).get("storage") == "store"
                                 and not (cp_store.folder(r_left["id"]) / "scene.blend").exists()),
                        what="deferred recovery must migrate pending snapshots and clean leftovers after lock release",
                    )
            finally:
                worker.stop()

            events = []
            while not worker.events.empty():
                events.append(worker.events.get_nowait())
            self.assertFalse(any(e["kind"] == "failed" for e in events), events)
            self.assertEqual(call_order, [("ingest", r1["id"]), ("ingest", r2["id"]), ("leftovers",)],
                             "leftover verification must run in a separate task behind pending ingestion")
            for rec_ok, expected in ((r_left, p_left), (r1, p1), (r2, p2)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

        # (B) Lock held past retry budget, released, and a later capture immediately wakes deferred recovery.
        with self.subTest(mode="later_capture_wakes_deferred_recovery"), tempfile.TemporaryDirectory() as tmp:
            import time
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-33333333333e")
            p_old, p_new = _sample_scene(b"O"), _sample_scene(b"N")
            r_old = self._make_snapshot(cp_store, p_old)

            restore_active = threading.Event()
            restore_active.set()
            budget_hit = threading.Event()
            busy_attempts = [0]
            orig_tx = snapshot_ingest._transaction
            real_monotonic = time.monotonic
            frozen_at = [None]
            worker_time = types.SimpleNamespace(
                monotonic=lambda: real_monotonic() if frozen_at[0] is None else frozen_at[0],
            )

            def held_past_budget(tx_root):
                if restore_active.is_set():
                    busy_attempts[0] += 1
                    if busy_attempts[0] >= snapshot_worker.BUSY_RETRIES + 1:
                        # Freeze only the worker's monotonic clock on backoff entry so the 60 s retry timer
                        # can never satisfy the CAP_S wait; only the capture wake under test can.
                        if frozen_at[0] is None:
                            frozen_at[0] = real_monotonic()
                        budget_hit.set()
                    raise ProfileBusy("Another app is updating snapshots; retry after it finishes")
                return orig_tx(tx_root)

            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
            )
            snapshot_service.stop()
            patches = [
                patch.object(snapshot_ingest, "_transaction", held_past_budget),
                patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01),
                patch.object(snapshot_worker, "time", worker_time),
            ]
            if hasattr(snapshot_worker, "RECOVERY_DEFER_DELAY"):
                patches.append(patch.object(snapshot_worker, "RECOVERY_DEFER_DELAY", 60.0))
            from contextlib import ExitStack
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                try:
                    worker = snapshot_service.start(root)
                    self.assertTrue(budget_hit.wait(host_waits.CAP_S))
                    def deferral_recorded():
                        with worker._condition:
                            return bool(worker._recovery_deferred)
                    host_waits.until(
                        deferral_recorded,
                        what="worker must record deferred startup recovery before later capture arrives",
                    )
                    with worker._condition:
                        self.assertIsNotNone(frozen_at[0])
                        self.assertGreater(worker._recovery_retry_at, frozen_at[0])
                    restore_active.clear()

                    r_new = self._make_snapshot(cp_store, p_new)
                    self.assertTrue(snapshot_service.after_capture(controller, r_new))
                    host_waits.until(
                        lambda: (cp_store.load(r_new["id"]).get("storage") == "store"
                                 and cp_store.load(r_old["id"]).get("storage") == "store"),
                        what="later capture must wake deferred startup recovery instead of stranding older READY copies",
                    )
                finally:
                    frozen_at[0] = None
                    restore_active.clear()
                    snapshot_service.stop()

            for rec_ok, expected in ((r_old, p_old), (r_new, p_new)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

    def test_store_cleanup_reclaims_pack_after_brief_contention_between_orphan_drop_and_gc(self):
        import time
        from angelo_agent import snapshot_maintenance, snapshot_store_writer
        from angelo_agent.checkpoint_transactions import holds_transaction, lock_descriptor

        def seed_two_pack_store(root, session_id):
            cp_store = checkpoints.CheckpointStore(root, session_id)
            chunk_store = snapshot_store.SnapshotStore(root)
            p1 = b"PACK1" + bytes([17]) * (72 * 1024)
            p2 = b"PACK2" + bytes([29]) * (72 * 1024)
            with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 64 * 1024):
                r1 = self._make_snapshot(cp_store, p1)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r1["id"], store=chunk_store, compress=False)["adopted"])
                r2 = self._make_snapshot(cp_store, p2)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r2["id"], store=chunk_store, compress=False)["adopted"])
            packs = sorted(chunk_store.packs.glob("pack-*.dat"))
            self.assertEqual(len(packs), 2, "each snapshot must live in its own pack")
            _, _, ids1 = chunk_store.manifest(f"{cp_store.session_id}/{r1['id']}")
            _, _, ids2 = chunk_store.manifest(f"{cp_store.session_id}/{r2['id']}")
            self.assertTrue(set(ids1).isdisjoint(set(ids2)), "pruned point must own its pack exclusively")
            plan = cp_store.prune_plan({"max_count": 1, "max_bytes": 0})
            self.assertEqual([c["id"] for c in plan["candidates"]], [r1["id"]])
            cp_store.prune(plan, user_confirmed=True)
            return cp_store, chunk_store, r1, r2, p2, packs[0]

        # (A) Brief store.lock contention between orphan-manifest removal and GC still reclaims the pack.
        with self.subTest(mode="bounded_gc_wait_outside_transaction"), tempfile.TemporaryDirectory() as tmp:
            from angelo_agent import checkpoint_transactions
            root = pathlib.Path(tmp).resolve()
            cp_store, chunk_store, _r1, r2, p2, dead_pack = seed_two_pack_store(
                root, "33333333-3333-4333-8333-33333333333f")

            orig_drop = snapshot_maintenance.drop_orphan_manifests
            orig_writer = snapshot_store.SnapshotStore.writer
            orig_tx_sleep = checkpoint_transactions.time.sleep
            gc_tx_held = []
            holder_acquired = threading.Event()
            gc_contended_on_lock = threading.Event()
            release_holder = threading.Event()
            holder_released = threading.Event()
            holder_errors = []
            holder_thread = []

            def drop_then_contend(cps, store_arg, probed=None):
                count = orig_drop(cps, store_arg, probed)
                self.assertEqual(count, 1)
                # Second instance acquires store.lock between orphan drop and GC.
                ext_fd = os.open(store_arg.directory / snapshot_store.LOCK_NAME, os.O_RDWR)
                release_ext = lock_descriptor(ext_fd, 0, "busy")
                holder_acquired.set()

                def release_after_contested_lock():
                    try:
                        # Only release after GC hits actual BlockingIOError on store.lock (or test cleanup).
                        release_holder.wait(host_waits.CAP_S)
                    except Exception as exc:
                        holder_errors.append(exc)
                    finally:
                        release_ext()
                        os.close(ext_fd)
                        holder_released.set()

                t = threading.Thread(target=release_after_contested_lock, daemon=True)
                holder_thread.append(t)
                t.start()
                return count

            def spy_writer(store_self, timeout=30):
                if holder_acquired.is_set() and not gc_tx_held:
                    gc_tx_held.append(holds_transaction(root))
                return orig_writer(store_self, timeout=timeout)

            def release_on_lock_contention_sleep(seconds):
                if holder_acquired.is_set() and not gc_contended_on_lock.is_set():
                    gc_contended_on_lock.set()
                    release_holder.set()
                return orig_tx_sleep(seconds)

            try:
                with patch.object(snapshot_maintenance, "drop_orphan_manifests", drop_then_contend), \
                     patch.object(snapshot_store.SnapshotStore, "writer", spy_writer), \
                     patch.object(checkpoint_transactions.time, "sleep", release_on_lock_contention_sleep):
                    cleanup = snapshot_maintenance.clean_store(root)
            finally:
                release_holder.set()
                if holder_thread:
                    holder_thread[0].join(timeout=host_waits.CAP_S)

            self.assertEqual(len(holder_thread), 1)
            self.assertTrue(holder_released.is_set())
            self.assertEqual(holder_errors, [])
            self.assertTrue(gc_contended_on_lock.is_set(),
                            "GC must actually contend on the held store.lock before the holder releases it")
            self.assertEqual(gc_tx_held, [False], "GC wait must run outside the profile transaction")
            self.assertFalse(cleanup.get("busy"), cleanup)
            self.assertEqual(cleanup["packs_removed"], 1)
            self.assertFalse(dead_pack.exists(), "pruned point's pack must be removed from disk")
            _, copy_path = cp_store.recovery_copy(r2["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), p2)
            finally:
                copy_path.unlink()

        # (B) Even if clean_store returns busy, worker schedules a cleanup-only retry without re-running retention.
        with self.subTest(mode="worker_cleanup_only_retry_when_busy"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store, chunk_store, _r1, r2, p2, dead_pack = seed_two_pack_store(
                root, "33333333-3333-4333-8333-333333333340")

            orig_writer = snapshot_store.SnapshotStore.writer
            orig_enforce = snapshot_worker.enforce_retention
            writer_calls = [0]
            enforce_calls = [0]

            def busy_on_gc_once(store_self, timeout=30):
                writer_calls[0] += 1
                if writer_calls[0] == 2:
                    # Call #1 is drop_orphan_manifests; call #2 is collect_garbage.
                    raise snapshot_store.StoreBusy("Another app is updating the snapshot store")
                return orig_writer(store_self, timeout=timeout)

            def spy_enforce(*args, **kwargs):
                enforce_calls[0] += 1
                return orig_enforce(*args, **kwargs)

            worker = snapshot_worker.SnapshotWorker(root)
            worker.submit_maintenance({"max_count": 0, "max_bytes": 0}, (), 0)
            with patch.object(snapshot_store.SnapshotStore, "writer", busy_on_gc_once), \
                 patch.object(snapshot_worker, "enforce_retention", spy_enforce), \
                 patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01):
                worker.run_pending()

            self.assertEqual(enforce_calls[0], 1, "cleanup-only retry must not re-run retention")
            self.assertGreaterEqual(writer_calls[0], 3)
            self.assertFalse(dead_pack.exists(), "cleanup-only retry must reclaim the dead pack from disk")
            _, copy_path = cp_store.recovery_copy(r2["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), p2)
            finally:
                copy_path.unlink()

    def test_retention_aborts_before_tombstone_when_looser_policy_saved_during_final_plan(self):
        import json
        import subprocess
        from angelo_agent import snapshot_retention, snapshot_service
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore

        def spawn_policy_save(root, policy_dict, *, expect_lock_contention=False):
            script = (
                "import json, pathlib, sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "root = pathlib.Path(sys.argv[2])\n"
                "policy = json.loads(sys.argv[3])\n"
                "expect = sys.argv[4] == '1'\n"
                "from angelo_agent.checkpoint_policy import CheckpointPolicyStore\n"
                "if expect:\n"
                "    import angelo_agent.checkpoint_transactions as tx\n"
                "    orig_lock = tx.lock_descriptor\n"
                "    def spy_lock(descriptor, timeout, busy_message):\n"
                "        try:\n"
                "            rel = orig_lock(descriptor, 0, busy_message)\n"
                "        except RuntimeError:\n"
                "            print('CONTENDED', flush=True)\n"
                "            return orig_lock(descriptor, timeout, busy_message)\n"
                "        else:\n"
                "            rel()\n"
                "            print('UNCONTENDED', flush=True)\n"
                "            sys.exit(2)\n"
                "    tx.lock_descriptor = spy_lock\n"
                "CheckpointPolicyStore(root).save(policy, user_confirmed=True)\n"
                "print('SAVED', flush=True)\n"
            )
            return subprocess.Popen(
                [sys.executable, "-c", script, str(ROOT / "scripts/addons_core"),
                 str(root), json.dumps(policy_dict), "1" if expect_lock_contention else "0"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )

        for mode in ("same_process_during_final_plan",
                     "cross_process_during_final_plan",
                     "cross_process_between_batch_tombstones"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333341")
                chunk_store = snapshot_store.SnapshotStore(root)
                payloads = [_sample_scene(bytes([65 + idx])) for idx in range(3 if "batch" in mode else 2)]
                records = []
                for payload in payloads:
                    rec = self._make_snapshot(cp_store, payload)
                    self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store)["adopted"])
                    records.append(rec)

                controller = types.SimpleNamespace(
                    checkpoints=cp_store, state={"id": cp_store.session_id},
                    request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
                )
                ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)
                policy_store = CheckpointPolicyStore(root)
                snapshot_service.stop()
                child_procs = []
                maintained = []
                try:
                    worker = snapshot_service.start(root)
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return orig_emit(kind, **data)

                    with patch.object(worker, "_emit", spy_emit):
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial maintenance drain",
                        )
                        maintained.clear()
                        worker.submit_maintenance({"max_bytes": 0, "max_count": 0}, (), 0)
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="unlimited maintenance drain",
                        )
                        maintained.clear()

                        policy_store.save({"max_count": 1, "max_bytes": 0}, user_confirmed=True)
                        orig_plan = snapshot_retention._plan
                        saved_during_plan = threading.Event()

                        def save_unlimited_during_final_plan(*args, **kwargs):
                            result = orig_plan(*args, **kwargs)
                            probe = kwargs.get("probe", args[6] if len(args) > 6 else False)
                            if not probe and not saved_during_plan.is_set():
                                if mode == "same_process_during_final_plan":
                                    policy_store.save({"max_count": 0, "max_bytes": 0}, user_confirmed=True)
                                    snapshot_service.request_maintenance(ui)
                                else:
                                    proc = spawn_policy_save(root, {"max_count": 0, "max_bytes": 0})
                                    child_procs.append(proc)
                                    out, err = proc.communicate(timeout=host_waits.CAP_S)
                                    self.assertEqual(proc.returncode, 0, (out, err))
                                saved_during_plan.set()
                            return result

                        if "batch" in mode:
                            # Exercise a real second process attempting save() while retention holds
                            # policy_lock between its final policy read and tombstone #1 publication,
                            # then unblocking once policy_lock releases (still inside checkpoint.lock).
                            orig_write_json = checkpoints._write_json
                            orig_pop = checkpoints._CAPTURE_STARTS.pop
                            lock_probe = {"started": False, "contended": False, "policy_during_lock": None, "proc": None}

                            def contend_during_tombstone_write(folder, name, value):
                                if (name == "checkpoint.json" and value.get("state") == "PRUNED"
                                        and value.get("bytes_freed") == 0 and not lock_probe["started"]):
                                    lock_probe["started"] = True
                                    proc = spawn_policy_save(
                                        root, {"max_count": 0, "max_bytes": 0}, expect_lock_contention=True,
                                    )
                                    child_procs.append(proc)
                                    lock_probe["proc"] = proc
                                    line = proc.stdout.readline().strip()
                                    lock_probe["contended"] = (line == "CONTENDED" and proc.poll() is None)
                                    lock_probe["policy_during_lock"] = policy_store.load()["max_count"]
                                return orig_write_json(folder, name, value)

                            def wait_child_between_candidates(key, *args):
                                res = orig_pop(key, *args)
                                proc = lock_probe["proc"]
                                if proc is not None and not saved_during_plan.is_set():
                                    try:
                                        out, err = proc.communicate(timeout=host_waits.CAP_S)
                                        lock_probe["child_rc"] = proc.returncode
                                        lock_probe["child_out"] = out
                                        lock_probe["child_err"] = err
                                    finally:
                                        saved_during_plan.set()
                                return res

                            with patch.object(checkpoints, "_write_json", contend_during_tombstone_write), \
                                 patch.object(checkpoints, "_CAPTURE_STARTS",
                                              type("SpyStarts", (dict,), {"pop": lambda _s, k, *a: wait_child_between_candidates(k, *a)})()):
                                snapshot_service.request_maintenance(ui)
                                self.assertTrue(saved_during_plan.wait(host_waits.CAP_S))
                                host_waits.until(
                                    lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                                    pump=lambda: snapshot_service.pump(ui),
                                    what="tested maintenance run must complete before stopping worker",
                                )
                            self.assertTrue(lock_probe["contended"],
                                            "second process must block on checkpoint-policy.lock inside CheckpointPolicyStore.save()")
                            self.assertEqual(lock_probe["policy_during_lock"], 1,
                                             "policy file must remain unchanged while retention holds policy_lock")
                            self.assertEqual(lock_probe.get("child_rc"), 0,
                                             (lock_probe.get("child_out"), lock_probe.get("child_err")))
                            self.assertIn("SAVED", lock_probe.get("child_out", ""))
                        else:
                            with patch.object(snapshot_retention, "_plan", save_unlimited_during_final_plan):
                                snapshot_service.request_maintenance(ui)
                                self.assertTrue(saved_during_plan.wait(host_waits.CAP_S))
                                host_waits.until(
                                    lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                                    pump=lambda: snapshot_service.pump(ui),
                                    what="tested maintenance run must complete before stopping worker",
                                )
                finally:
                    for proc in child_procs:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=host_waits.CAP_S)
                        if proc.stdout is not None:
                            proc.stdout.close()
                        if proc.stderr is not None:
                            proc.stderr.close()
                    snapshot_service.stop()

                if "batch" in mode:
                    self.assertEqual(len(maintained[0]["removed"]), 1,
                                     "exactly the first candidate must be pruned before revision check aborts candidate #2")
                    self.assertEqual(cp_store.availability(records[0]["id"])["state"], "PRUNED",
                                     "first candidate must actually be pruned before mid-batch save took effect")
                    for rec_ok, expected in zip(records[1:], payloads[1:]):
                        self.assertTrue(cp_store.availability(rec_ok["id"])["available"],
                                        "no point may be deleted after looser policy was saved mid-batch")
                        _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                        try:
                            self.assertEqual(copy_path.read_bytes(), expected)
                        finally:
                            copy_path.unlink()
                else:
                    self.assertEqual(maintained[0]["removed"], [],
                                     f"no candidate may be pruned when unlimited policy saved during final plan ({mode})")
                    for rec_ok, expected in zip(records, payloads):
                        self.assertTrue(cp_store.availability(rec_ok["id"])["available"],
                                        f"no restore point may be deleted when unlimited policy saved during final plan ({mode})")
                        _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                        try:
                            self.assertEqual(copy_path.read_bytes(), expected)
                        finally:
                            copy_path.unlink()

    def test_partial_retention_batch_preserves_surviving_checkpoint_file_history(self):
        import json
        import subprocess
        from angelo_agent import snapshot_service
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore
        from angelo_agent.files import FileWorkspace

        def save_policy_in_child(root, policy_dict):
            script = (
                "import json, pathlib, sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from angelo_agent.checkpoint_policy import CheckpointPolicyStore\n"
                "CheckpointPolicyStore(pathlib.Path(sys.argv[2])).save(json.loads(sys.argv[3]), user_confirmed=True)\n"
            )
            res = subprocess.run(
                [sys.executable, "-c", script, str(ROOT / "scripts/addons_core"),
                 str(root), json.dumps(policy_dict)],
                capture_output=True, text=True, timeout=host_waits.CAP_S, check=False,
            )
            self.assertEqual(res.returncode, 0, (res.stdout, res.stderr))

        # (A) Cross-chat late write: Chat A captures A, Chat B captures B, Chat A edits notes.md after B,
        # then C is captured. Every committed prefix of a 1-point batch must keep every survivor's file chain.
        with self.subTest(mode="mid_batch_cross_chat_one_way"), tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp).resolve()
            root = base / "state"
            workspace = base / "workspace"
            root.mkdir()
            workspace.mkdir()
            notes = workspace / "notes.md"
            original_notes = b"original notes before B\n"
            edited_notes = b"edited by chat A after B\n"
            notes.write_bytes(original_notes)
            files = FileWorkspace(workspace)

            chat_a = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333351")
            chat_b = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333352")
            chunk_store = snapshot_store.SnapshotStore(root)
            pa, pb, pc = _sample_scene(b"A"), _sample_scene(b"B"), _sample_scene(b"C")

            rec_a = self._make_snapshot(chat_a, pa)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_a, rec_a["id"], store=chunk_store)["adopted"])
            rec_b = self._make_snapshot(chat_b, pb)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_b, rec_b["id"], store=chunk_store)["adopted"])
            files.execute("angelo_write_file", {"path": "notes.md", "content": edited_notes.decode()}, chat_a, rec_a["id"])
            self.assertEqual(notes.read_bytes(), edited_notes)
            rec_c = self._make_snapshot(chat_b, pc)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_b, rec_c["id"], store=chunk_store)["adopted"])

            emitted_messages = []
            ctrl_a = types.SimpleNamespace(
                checkpoints=chat_a, state={"id": chat_a.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, data: emitted_messages.append((kind, data)),
            )
            ctrl_b = types.SimpleNamespace(
                checkpoints=chat_b, state={"id": chat_b.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, data: emitted_messages.append((kind, data)),
            )
            ui = types.SimpleNamespace(
                _controllers={chat_a.session_id: ctrl_a, chat_b.session_id: ctrl_b},
                _controller=ctrl_a,
            )
            policy_store = CheckpointPolicyStore(root)
            snapshot_service.stop()
            maintained = []
            try:
                worker = snapshot_service.start(root)
                orig_emit = worker._emit

                def spy_emit(kind, **data):
                    result = orig_emit(kind, **data)
                    if kind == "maintained":
                        maintained.append(data["summary"])
                    return result

                with patch.object(worker, "_emit", spy_emit):
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="initial maintenance drain",
                    )
                    maintained.clear()
                    emitted_messages.clear()

                    policy_store.save({"max_count": 1, "max_bytes": 0}, user_confirmed=True)
                    orig_pop = checkpoints._CAPTURE_STARTS.pop
                    saved_mid_batch = threading.Event()

                    def save_after_first(key, *args):
                        res = orig_pop(key, *args)
                        if not saved_mid_batch.is_set():
                            save_policy_in_child(root, {"max_count": 0, "max_bytes": 0})
                            saved_mid_batch.set()
                        return res

                    with patch.object(checkpoints, "_CAPTURE_STARTS",
                                      type("SpyStarts", (dict,), {"pop": lambda _s, k, *a: save_after_first(k, *a)})()):
                        snapshot_service.request_maintenance(ui)
                        self.assertTrue(saved_mid_batch.wait(host_waits.CAP_S))
                        host_waits.until(
                            lambda: (
                                len(maintained) >= 1
                                and any("removed one snapshot" in data.get("text", "")
                                        for _, data in emitted_messages)
                                and worker.pending() == 0 and worker.events.empty()
                            ),
                            pump=lambda: snapshot_service.pump(ui),
                            what="interrupted maintenance notice and drain",
                        )
            finally:
                snapshot_service.stop()

            self.assertEqual(len(maintained[0]["removed"]), 1)
            self.assertTrue(maintained[0].get("interrupted"),
                            "interrupted batch summary must flag interruption for count-only notices")
            interrupted_notice = snapshot_service.notice_text({"kind": "maintained", "summary": maintained[0]})
            self.assertIn("removed one snapshot", interrupted_notice)
            self.assertNotIn("oldest", interrupted_notice,
                             "interrupted reordered batch must not call B 'the oldest' while older A survives")
            self.assertTrue(any("removed one snapshot" in data.get("text", "") and "oldest" not in data.get("text", "")
                                for _, data in emitted_messages), emitted_messages)
            plural_notice = snapshot_service.notice_text({
                "kind": "maintained",
                "summary": dict(maintained[0], removed=["a/1", "a/2"], interrupted=True),
            })
            self.assertIn("removed 2 snapshots", plural_notice)
            self.assertNotIn("oldest", plural_notice)
            # Every surviving point among A and B must still restore notes.md to its exact pre-edit bytes.
            survivors = [(store, rec, payload)
                         for store, rec, payload in ((chat_a, rec_a, pa), (chat_b, rec_b, pb))
                         if store.availability(rec["id"])["available"]]
            self.assertEqual(len(survivors), 1, "exactly one of A/B should survive the mid-batch stop")
            surv_store, surv_rec, surv_payload = survivors[0]
            _, copy_path = surv_store.recovery_copy(surv_rec["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), surv_payload)
            finally:
                copy_path.unlink()
            restored_count = surv_store.restore_since(surv_rec["id"])
            self.assertEqual(restored_count, 1, "surviving checkpoint must still own/find notes.md restore entry")
            self.assertEqual(notes.read_bytes(), original_notes,
                             "restoring the surviving checkpoint after a partial batch must restore notes.md bytes")
            self.assertTrue(chat_b.availability(rec_c["id"])["available"])

        # (B) Mutual cross-chat dependency: A edits notes.md after B and B edits other.md after A.
        # Neither prefix [A] nor [B] preserves the other, so B survives and restoring B restores both files.
        with self.subTest(mode="mid_batch_mutual_dependency_restores_B"), tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp).resolve()
            root = base / "state"
            workspace = base / "workspace"
            root.mkdir()
            workspace.mkdir()
            notes = workspace / "notes.md"
            other = workspace / "other.md"
            original_notes, edited_notes = b"original notes before B\n", b"edited by chat A after B\n"
            original_other, edited_other = b"original other before B\n", b"edited by chat B after A\n"
            notes.write_bytes(original_notes)
            other.write_bytes(original_other)
            files = FileWorkspace(workspace)

            chat_a = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333353")
            chat_b = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333354")
            chunk_store = snapshot_store.SnapshotStore(root)
            pa, pb, pc = _sample_scene(b"D"), _sample_scene(b"E"), _sample_scene(b"F")

            rec_a = self._make_snapshot(chat_a, pa)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_a, rec_a["id"], store=chunk_store)["adopted"])
            rec_b = self._make_snapshot(chat_b, pb)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_b, rec_b["id"], store=chunk_store)["adopted"])
            files.execute("angelo_write_file", {"path": "notes.md", "content": edited_notes.decode()}, chat_a, rec_a["id"])
            files.execute("angelo_write_file", {"path": "other.md", "content": edited_other.decode()}, chat_b, rec_b["id"])
            rec_c = self._make_snapshot(chat_b, pc)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_b, rec_c["id"], store=chunk_store)["adopted"])

            ctrl_a = types.SimpleNamespace(
                checkpoints=chat_a, state={"id": chat_a.session_id},
                request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
            )
            ctrl_b = types.SimpleNamespace(
                checkpoints=chat_b, state={"id": chat_b.session_id},
                request_checkpoint=rec_c["id"], pending={}, emit=lambda *a, **kw: None,
            )
            ui = types.SimpleNamespace(
                _controllers={chat_a.session_id: ctrl_a, chat_b.session_id: ctrl_b},
                _controller=ctrl_b,
            )
            policy_store = CheckpointPolicyStore(root)
            snapshot_service.stop()
            maintained = []
            try:
                worker = snapshot_service.start(root)
                orig_emit = worker._emit

                def spy_emit(kind, **data):
                    result = orig_emit(kind, **data)
                    if kind == "maintained":
                        maintained.append(data["summary"])
                    return result

                with patch.object(worker, "_emit", spy_emit):
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="initial maintenance drain",
                    )
                    maintained.clear()

                    policy_store.save({"max_count": 1, "max_bytes": 0}, user_confirmed=True)
                    orig_pop = checkpoints._CAPTURE_STARTS.pop
                    saved_mid_batch = [False]

                    def save_after_first(key, *args):
                        res = orig_pop(key, *args)
                        if not saved_mid_batch[0]:
                            saved_mid_batch[0] = True
                            save_policy_in_child(root, {"max_count": 0, "max_bytes": 0})
                        return res

                    with patch.object(checkpoints, "_CAPTURE_STARTS",
                                      type("SpyStarts", (dict,), {"pop": lambda _s, k, *a: save_after_first(k, *a)})()):
                        snapshot_service.request_maintenance(ui)
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="mid-batch mutual dependency maintenance completion",
                        )
            finally:
                snapshot_service.stop()

            self.assertTrue(chat_b.availability(rec_b["id"])["available"],
                            "B must survive when neither A nor B can be removed first without breaking the other")
            _, copy_path = chat_b.recovery_copy(rec_b["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), pb)
            finally:
                copy_path.unlink()
            self.assertEqual(chat_b.restore_since(rec_b["id"]), 2,
                             "restoring B must still restore both notes.md (from A) and other.md (from B)")
            self.assertEqual(notes.read_bytes(), original_notes)
            self.assertEqual(other.read_bytes(), original_other)

        # (C) Full batch for one-way cross-chat dependency commits [B, A] so every prefix is safe and budget is met.
        with self.subTest(mode="full_batch_prefix_safe_order_and_accounting"), tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp).resolve()
            root = base / "state"
            workspace = base / "workspace"
            root.mkdir()
            workspace.mkdir()
            notes = workspace / "notes.md"
            notes.write_bytes(b"original\n")
            files = FileWorkspace(workspace)

            chat_a = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333355")
            chat_b = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333356")
            chunk_store = snapshot_store.SnapshotStore(root)
            shared_ab = hashlib.shake_256(b"shared-ab").digest(256 * 1024)
            unique_a = hashlib.shake_256(b"unique-a").digest(96 * 1024)
            unique_b = hashlib.shake_256(b"unique-b").digest(96 * 1024)
            unique_c = hashlib.shake_256(b"unique-c").digest(96 * 1024)
            pa = _blend_v1([
                (b"OB\x00\x00", b"OBSharedAB" + b"\x00" * 64),
                (b"DATA", shared_ab),
                (b"ME\x00\x00", b"MEMeshG" + b"\x00" * 64),
                (b"DATA", unique_a),
            ])
            pb = _blend_v1([
                (b"OB\x00\x00", b"OBSharedAB" + b"\x00" * 64),
                (b"DATA", shared_ab),
                (b"ME\x00\x00", b"MEMeshH" + b"\x00" * 64),
                (b"DATA", unique_b),
            ])
            pc = _blend_v1([
                (b"ME\x00\x00", b"MEMeshI" + b"\x00" * 64),
                (b"DATA", unique_c),
            ])

            rec_a = self._make_snapshot(chat_a, pa)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_a, rec_a["id"], store=chunk_store)["adopted"])
            rec_b = self._make_snapshot(chat_b, pb)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_b, rec_b["id"], store=chunk_store)["adopted"])
            files.execute("angelo_write_file", {"path": "notes.md", "content": "edited\n"}, chat_a, rec_a["id"])
            rec_c = self._make_snapshot(chat_b, pc)
            self.assertTrue(snapshot_ingest.ingest_snapshot(chat_b, rec_c["id"], store=chunk_store)["adopted"])

            from angelo_agent.checkpoint_policy import checkpoint_ref
            ref_a = checkpoint_ref(chat_a.session_id, rec_a["id"])
            ref_b = checkpoint_ref(chat_b.session_id, rec_b["id"])
            ref_c = checkpoint_ref(chat_b.session_id, rec_c["id"])
            _, _, ids_a = chunk_store.manifest(ref_a)
            _, _, ids_b = chunk_store.manifest(ref_b)
            _, _, ids_c = chunk_store.manifest(ref_c)
            set_a, set_b, set_c = set(ids_a), set(ids_b), set(ids_c)
            ab_only = (set_a & set_b) - set_c
            b_only = set_b - set_a - set_c
            a_only = set_a - set_b - set_c
            self.assertTrue(ab_only, "A and B must share a chunk that C lacks")
            with chunk_store.reader() as conn:
                locs = chunk_store.locations(conn, list(set_a | set_b | set_c))
            ab_only_bytes = sum(locs[cid][2] for cid in ab_only)
            b_only_bytes = sum(locs[cid][2] for cid in b_only)
            a_only_bytes = sum(locs[cid][2] for cid in a_only)
            self.assertGreaterEqual(ab_only_bytes, 256 * 1024)

            inv_by_ref = {item["ref"]: item["bytes"] for item in chat_a.inspect()["checkpoints"]}
            plan = chat_a.prune_plan({"max_count": 1, "max_bytes": 0})
            self.assertEqual([c["id"] for c in plan["candidates"]], [rec_b["id"], rec_a["id"]],
                             "dependent B must be removed before A so prefix [B] preserves A's restore chain")
            self.assertEqual(plan["candidates"][0]["store_bytes"], b_only_bytes,
                             "first removal (B) must release none of the A+B shared chunk bytes while A remains")
            self.assertEqual(plan["candidates"][1]["store_bytes"], a_only_bytes + ab_only_bytes,
                             "second removal (A) must receive credit for the A+B shared chunk bytes")
            self.assertEqual(plan["candidates"][0]["bytes"], inv_by_ref[ref_b] + b_only_bytes)
            self.assertEqual(plan["candidates"][1]["bytes"], inv_by_ref[ref_a] + a_only_bytes + ab_only_bytes)
            self.assertTrue(plan["budget_met"])
            result = chat_a.prune(plan, user_confirmed=True)
            self.assertEqual(len(result["removed"]), 2)
            self.assertTrue(chat_b.availability(rec_c["id"])["available"])
            _, copy_path = chat_b.recovery_copy(rec_c["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), pc)
            finally:
                copy_path.unlink()

    def test_superseded_retention_busy_cleanup_reclaims_dead_pack_after_locks_release(self):
        from contextlib import ExitStack
        from angelo_agent import snapshot_maintenance, snapshot_store_writer
        from angelo_agent.checkpoint_transactions import lock_descriptor

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333357")
            chunk_store = snapshot_store.SnapshotStore(root)
            p1 = b"PACK1" + bytes([71]) * (72 * 1024)
            p2 = b"PACK2" + bytes([73]) * (72 * 1024)
            with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 64 * 1024):
                r1 = self._make_snapshot(cp_store, p1)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r1["id"], store=chunk_store, compress=False)["adopted"])
                r2 = self._make_snapshot(cp_store, p2)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r2["id"], store=chunk_store, compress=False)["adopted"])
            packs = sorted(chunk_store.packs.glob("pack-*.dat"))
            self.assertEqual(len(packs), 2)
            dead_pack = packs[0]
            plan = cp_store.prune_plan({"max_count": 1, "max_bytes": 0})
            self.assertEqual([c["id"] for c in plan["candidates"]], [r1["id"]])
            cp_store.prune(plan, user_confirmed=True)

            orig_drop = snapshot_maintenance.drop_orphan_manifests
            orig_tx_lock = snapshot_worker.enforce_retention
            locks = {"store_fd": None, "store_rel": None, "cp_fd": None, "cp_rel": None}
            superseded_during_gc = threading.Event()
            worker = snapshot_worker.SnapshotWorker(root, compress=False)

            def drop_then_contend_and_supersede(cps, store_arg, probed=None):
                count = orig_drop(cps, store_arg, probed)
                if count == 1 and not superseded_during_gc.is_set():
                    # Another instance holds store.lock (packing) while a long Restore holds checkpoint.lock,
                    # and a settings save advances the maintenance generation during the GC wait.
                    s_fd = os.open(store_arg.directory / snapshot_store.LOCK_NAME, os.O_RDWR)
                    locks["store_fd"] = s_fd
                    locks["store_rel"] = lock_descriptor(s_fd, 0, "busy")
                    c_fd = os.open(root / "checkpoint.lock", os.O_RDWR | os.O_CREAT)
                    locks["cp_fd"] = c_fd
                    locks["cp_rel"] = lock_descriptor(c_fd, 0, "busy")
                    superseded_during_gc.set()
                    # Advance maintenance generation with a limited policy so successor needs checkpoint.lock.
                    worker.submit_maintenance({"max_count": 1, "max_bytes": 0}, (), 0)
                return count

            def busy_if_cp_locked(*args, **kwargs):
                if locks["cp_fd"] is not None:
                    from angelo_agent.checkpoint_transactions import ProfileBusy
                    raise ProfileBusy("Another app is updating snapshots; retry after it finishes")
                return orig_tx_lock(*args, **kwargs)

            events = []
            orig_emit = worker._emit

            def record_emit(kind, **data):
                events.append(dict(data, kind=kind))
                return orig_emit(kind, **data)

            patches = [
                patch.object(snapshot_maintenance, "drop_orphan_manifests", drop_then_contend_and_supersede),
                patch.object(snapshot_worker, "enforce_retention", busy_if_cp_locked),
                patch.object(worker, "_emit", record_emit),
                patch.object(snapshot_maintenance, "STORE_LOCK_WAIT_FOR_GC", 0.01),
                patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01),
                patch.object(snapshot_worker, "CLEANUP_DEFER_DELAY", 0.02),
                patch.object(snapshot_worker, "CLEANUP_MAX_DEFER_DELAY", 0.04),
            ]
            try:
                with ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    worker.start()
                    worker.submit_maintenance({"max_count": 0, "max_bytes": 0}, (), 0)
                    self.assertTrue(superseded_during_gc.wait(host_waits.CAP_S))
                    # Wait until the superseding retention run exhausts its retry budget and fails before cleanup.
                    try:
                        host_waits.until(
                            lambda: any(e["kind"] == "failed" and e.get("task") == "maintain" for e in events),
                            what="successor retention run failing on held checkpoint.lock",
                        )
                    except AssertionError as exc:
                        self.fail(f"{exc} (events={events})")
                    self.assertTrue(dead_pack.exists(), "dead pack still present while both locks are held")

                    # Release BOTH store.lock and checkpoint.lock without submitting another maintenance request.
                    locks["cp_rel"]()
                    os.close(locks["cp_fd"])
                    locks["cp_fd"] = locks["cp_rel"] = None
                    locks["store_rel"]()
                    os.close(locks["store_fd"])
                    locks["store_fd"] = locks["store_rel"] = None

                    host_waits.until(
                        lambda: not dead_pack.exists(),
                        what="busy cleanup must stay eligible independently of retention generation and remove dead pack after locks release",
                    )
            finally:
                for fd_key, rel_key in (("cp_fd", "cp_rel"), ("store_fd", "store_rel")):
                    if locks[rel_key] is not None:
                        locks[rel_key]()
                        os.close(locks[fd_key])
                worker.stop()

            self.assertFalse(dead_pack.exists())
            _, copy_path = cp_store.recovery_copy(r2["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), p2)
            finally:
                copy_path.unlink()

    def test_capture_submission_is_constant_time_and_startup_enqueues_in_one_pass(self):
        import collections
        import uuid
        from angelo_agent import snapshot_service

        scan_items = [0]

        class CountingDeque(collections.deque):
            def __iter__(self):
                for item in super().__iter__():
                    scan_items[0] += 1
                    yield item

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            session_id = "33333333-3333-4333-8333-333333333358"
            backlog_size = 200
            discovered = [(session_id, str(uuid.uuid4())) for _ in range(backlog_size)]

            with patch.object(snapshot_worker.collections, "deque", CountingDeque), \
                 patch.object(snapshot_worker, "pending_snapshots", return_value=discovered), \
                 patch.object(snapshot_store.SnapshotStore, "exists", return_value=True):
                worker = snapshot_worker.SnapshotWorker(root)
                with self.subTest(mode="startup_batch_one_pass"):
                    scan_items[0] = 0
                    worker._recover()
                    startup_scans = scan_items[0]
                    self.assertEqual(startup_scans, 0,
                                     f"startup batch enqueue must not scan _tasks per copy (visited {startup_scans} items for {backlog_size} copies)")
                    self.assertGreaterEqual(worker.pending(), backlog_size)

                # Foreground capture submission (via after_capture -> submit_ingest) with a large backlog
                # and pending leftovers must be O(1).
                with self.subTest(mode="foreground_after_capture_constant_time"):
                    controller = types.SimpleNamespace(
                        checkpoints=checkpoints.CheckpointStore(root, session_id),
                        state={"id": session_id},
                        emit=lambda *a, **kw: None,
                    )
                    with patch.dict(snapshot_service._workers, {snapshot_service._key(root): worker}, clear=False):
                        scan_items[0] = 0
                        self.assertTrue(snapshot_service.after_capture(controller, {"id": str(uuid.uuid4())}))
                        self.assertEqual(scan_items[0], 0,
                                         f"foreground after_capture/submit_ingest must be O(1) without scanning backlog (visited {scan_items[0]} items)")

                # Foreground capture submission waking deferred recovery with a backlog must also be O(1),
                # both when no recover task is queued and when one is already queued behind the backlog.
                with self.subTest(mode="submit_ingest_waking_deferred_recovery_constant_time"):
                    for _ in range(2):
                        with worker._condition:
                            worker._recovery_deferred = True
                            worker._recovery_retry_at = 1e18
                        scan_items[0] = 0
                        worker.submit_ingest(session_id, str(uuid.uuid4()), notify=session_id)
                        self.assertEqual(scan_items[0], 0,
                                         f"submit_ingest waking deferred recovery must be O(1) (visited {scan_items[0]} items)")

        # End-to-end ordering check: leftovers still runs strictly after both startup and foreground ingests.
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333359")
            chunk_store = snapshot_store.SnapshotStore(root)
            r_left = self._make_snapshot(cp_store, _sample_scene(b"L"))
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])
            r1 = self._make_snapshot(cp_store, _sample_scene(b"1"))
            r2 = self._make_snapshot(cp_store, _sample_scene(b"2"))

            call_order = []
            orig_ingest = snapshot_worker.ingest_snapshot
            orig_leftovers = snapshot_worker.remove_leftover_copies

            def spy_ingest(store_arg, ident, **kwargs):
                call_order.append(("ingest", ident))
                return orig_ingest(store_arg, ident, **kwargs)

            def spy_leftovers(*args, **kwargs):
                call_order.append(("leftovers",))
                return orig_leftovers(*args, **kwargs)

            worker = snapshot_worker.SnapshotWorker(root)
            with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                 patch.object(snapshot_worker, "remove_leftover_copies", spy_leftovers):
                worker._recover()
                r3 = self._make_snapshot(cp_store, _sample_scene(b"3"))
                worker.submit_ingest(cp_store.session_id, r3["id"])
                worker.run_pending()
            self.assertEqual(
                call_order,
                [("ingest", r1["id"]), ("ingest", r2["id"]), ("ingest", r3["id"]), ("leftovers",)],
                "leftover verification must still run strictly behind startup and foreground ingestions",
            )
            self.assertFalse((cp_store.folder(r_left["id"]) / "scene.blend").exists())

    def test_startup_pump_runs_leftovers_before_retention_and_preserves_checkpoints(self):
        import collections
        from angelo_agent import snapshot_service
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore

        # (A) Startup-pump regression: store-backed checkpoint with surviving full copy + pending snapshot
        # waiting to be packed + UI queuing maintenance from the `recovered` event while packing runs.
        with self.subTest(mode="startup_pump_leftovers_ahead_of_retention"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333360")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_left = _blend_v1([
                (b"ME\x00\x00", b"MELeft" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"startup-left").digest(512 * 1024)),
            ])
            p_pending = _blend_v1([
                (b"ME\x00\x00", b"MEPend" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"startup-pending").digest(512 * 1024)),
            ])
            r_left = self._make_snapshot(cp_store, p_left)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])
            leftover_path = cp_store.folder(r_left["id"]) / "scene.blend"
            self.assertTrue(leftover_path.is_file())
            leftover_size = leftover_path.stat().st_size
            r_pending = self._make_snapshot(cp_store, p_pending)

            # Fits both snapshots cleanly once r_pending is packed and r_left's redundant scene.blend is unlinked,
            # but overflows if the redundant scene.blend is counted alongside the store-backed bytes.
            budget = leftover_size * 2 + 256 * 1024
            CheckpointPolicyStore(root).save({"max_bytes": budget, "max_count": 0}, user_confirmed=True)

            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            call_order = []
            maintained = []
            ingest_started = threading.Event()
            pumped_recovered = threading.Event()
            orig_ingest = snapshot_worker.ingest_snapshot
            orig_leftovers = snapshot_worker.remove_leftover_copies
            orig_enforce = snapshot_worker.enforce_retention

            def spy_ingest(store_arg, ident, **kwargs):
                call_order.append(("ingest", ident))
                ingest_started.set()
                pumped_recovered.wait(host_waits.CAP_S)
                return orig_ingest(store_arg, ident, **kwargs)

            def spy_leftovers(*args, **kwargs):
                call_order.append(("leftovers",))
                return orig_leftovers(*args, **kwargs)

            def spy_enforce(*args, **kwargs):
                call_order.append(("maintain",))
                return orig_enforce(*args, **kwargs)

            snapshot_service.stop()
            try:
                with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                     patch.object(snapshot_worker, "remove_leftover_copies", spy_leftovers), \
                     patch.object(snapshot_worker, "enforce_retention", spy_enforce):
                    worker = snapshot_service.start(root)
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return orig_emit(kind, **data)

                    with patch.object(worker, "_emit", spy_emit):
                        self.assertTrue(ingest_started.wait(host_waits.CAP_S))
                        # Pump `recovered` while packing runs so UI queues maintenance before packing finishes.
                        host_waits.until(
                            lambda: "maintain" in worker._queued_kinds,
                            pump=lambda: snapshot_service.pump(ui),
                            what="UI pump must queue maintenance from recovered event during packing",
                        )
                        pumped_recovered.set()
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="startup leftover cleanup and maintenance completion",
                        )
            finally:
                pumped_recovered.set()
                snapshot_service.stop()

            self.assertFalse(leftover_path.exists(), "redundant leftover scene.blend must be unlinked")
            self.assertEqual(maintained[0]["removed"], [],
                             "startup retention must not tombstone healthy checkpoints that fit once leftover is unlinked")
            self.assertEqual(call_order[:3], [("ingest", r_pending["id"]), ("leftovers",), ("maintain",)],
                             "eligible startup leftover verification must run after pending ingest and ahead of retention")
            self.assertTrue(maintained[0]["budget_met"])
            for rec_ok, expected in ((r_left, p_left), (r_pending, p_pending)):
                self.assertTrue(cp_store.availability(rec_ok["id"])["available"])
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

        # (B) Direct retention planning never double-counts a redundant full copy beside an adopted store manifest.
        with self.subTest(mode="no_double_counting_when_leftover_exists_during_plan"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333361")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_left = _blend_v1([
                (b"ME\x00\x00", b"MEDup1" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"dup-left").digest(512 * 1024)),
            ])
            p_second = _blend_v1([
                (b"ME\x00\x00", b"MEDup2" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"dup-second").digest(512 * 1024)),
            ])
            r_left = self._make_snapshot(cp_store, p_left)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])
            leftover_size = (cp_store.folder(r_left["id"]) / "scene.blend").stat().st_size
            r_second = self._make_snapshot(cp_store, p_second)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_second["id"], store=chunk_store)["adopted"])

            budget = leftover_size * 2 + 256 * 1024
            plan = cp_store.prune_plan({"max_bytes": budget, "max_count": 0})
            self.assertEqual(plan["candidates"], [],
                             "redundant leftover scene.blend beside store-backed checkpoint must not double-count pressure")
            self.assertLessEqual(plan["pressure_bytes"], budget)
            self.assertTrue(cp_store.availability(r_left["id"])["available"])
            self.assertTrue(cp_store.availability(r_second["id"])["available"])

        # (B2) Leftover byte subtraction: oldest candidate has a leftover scene.blend and budget still
        # requires a second removal when counting only the first candidate's actual pressure contribution.
        with self.subTest(mode="leftover_on_oldest_candidate_requires_second_removal"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333363")
            chunk_store = snapshot_store.SnapshotStore(root)
            p1 = _blend_v1([
                (b"ME\x00\x00", b"MESub1" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"sub-oldest-left").digest(512 * 1024)),
            ])
            p2 = _blend_v1([
                (b"ME\x00\x00", b"MESub2" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"sub-middle").digest(512 * 1024)),
            ])
            p3 = _blend_v1([
                (b"ME\x00\x00", b"MESub3" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"sub-newest").digest(512 * 1024)),
            ])
            r1 = self._make_snapshot(cp_store, p1)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r1["id"], store=chunk_store)["adopted"])
            leftover_size = (cp_store.folder(r1["id"]) / "scene.blend").stat().st_size
            r2 = self._make_snapshot(cp_store, p2)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r2["id"], store=chunk_store)["adopted"])
            r3 = self._make_snapshot(cp_store, p3)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r3["id"], store=chunk_store)["adopted"])

            # Budget fits 1 snapshot (~512 KiB) + overhead, but NOT 2 snapshots (~1024 KiB).
            # If removing r1 mistakenly credited its redundant leftover_size toward eviction pressure,
            # remaining_pressure_bytes would drop to ~512 KiB and skip removing r2.
            budget = leftover_size + 256 * 1024
            plan = cp_store.prune_plan({"max_bytes": budget, "max_count": 0})
            self.assertEqual(
                [c["id"] for c in plan["candidates"]],
                [r1["id"], r2["id"]],
                "removing oldest candidate with leftover must subtract only its actual pressure, so r2 is also removed",
            )
            self.assertEqual(plan["remaining_count"], 1)
            self.assertLessEqual(plan["remaining_pressure_bytes"], budget)
            self.assertLessEqual(plan["remaining_bytes"], budget)
            self.assertTrue(plan["budget_met"])

        # (B3) When a leftover's unlink fails and puts physical usage over max_bytes while eviction
        # pressure fits, the over-limit notice names the unreclaimed bytes instead of '0 protected'.
        with self.subTest(mode="unlinked_leftover_over_limit_notice_reports_unreclaimed_bytes"), tempfile.TemporaryDirectory() as tmp:
            from angelo_agent import snapshot_retention
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333364")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_left = _blend_v1([
                (b"ME\x00\x00", b"MENit1" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"nit-left").digest(512 * 1024)),
            ])
            p_second = _blend_v1([
                (b"ME\x00\x00", b"MENit2" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"nit-second").digest(512 * 1024)),
            ])
            r_left = self._make_snapshot(cp_store, p_left)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])
            leftover_size = (cp_store.folder(r_left["id"]) / "scene.blend").stat().st_size
            r_second = self._make_snapshot(cp_store, p_second)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_second["id"], store=chunk_store)["adopted"])

            budget = leftover_size * 2 + 256 * 1024
            for policy_cfg, protected_refs in (
                ({"max_bytes": budget, "max_count": 0}, ()),
                ({"max_bytes": budget, "max_count": 0, "max_age_days": 7}, ((cp_store.session_id, r_second["id"]),)),
            ):
                summary = snapshot_retention.enforce_retention(
                    cp_store, policy_cfg, protected_refs=protected_refs,
                )
                self.assertEqual(summary["removed"], [])
                self.assertFalse(summary["budget_met"])
                self.assertTrue(summary["pressure_budget_met"])
                self.assertEqual(summary["remaining_unavailable_bytes"], leftover_size)
                text = snapshot_service.notice_text({"kind": "maintained", "summary": summary})
                self.assertIsNotNone(text)
                self.assertNotIn("protected", text, f"must not falsely blame protection: {text!r}")
                self.assertIn("unreclaimed", text)
                self.assertIn(snapshot_service._size(leftover_size), text)

        # (C) Startup leftovers run ahead of queued maintain, while later foreground captures stay FIFO behind maintain and O(1).
        with self.subTest(mode="startup_leftovers_ahead_of_maintain_then_fifo_foreground_ingest"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333362")
            chunk_store = snapshot_store.SnapshotStore(root)
            r_left = self._make_snapshot(cp_store, _sample_scene(b"Q"))
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])

            scan_items = [0]

            class CountingDeque(collections.deque):
                def __iter__(self):
                    for item in super().__iter__():
                        scan_items[0] += 1
                        yield item

            call_order = []
            orig_ingest = snapshot_worker.ingest_snapshot
            orig_leftovers = snapshot_worker.remove_leftover_copies
            orig_enforce = snapshot_worker.enforce_retention

            def spy_ingest(store_arg, ident, **kwargs):
                call_order.append(("ingest", ident))
                return orig_ingest(store_arg, ident, **kwargs)

            def spy_leftovers(*args, **kwargs):
                call_order.append(("leftovers",))
                return orig_leftovers(*args, **kwargs)

            def spy_enforce(*args, **kwargs):
                call_order.append(("maintain",))
                return orig_enforce(*args, **kwargs)

            with patch.object(snapshot_worker.collections, "deque", CountingDeque), \
                 patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                 patch.object(snapshot_worker, "remove_leftover_copies", spy_leftovers), \
                 patch.object(snapshot_worker, "enforce_retention", spy_enforce):
                worker = snapshot_worker.SnapshotWorker(root)
                worker._recover()
                worker.submit_maintenance({"max_bytes": 0, "max_count": 0}, (), 0)
                r_fg = self._make_snapshot(cp_store, _sample_scene(b"R"))
                scan_items[0] = 0
                worker.submit_ingest(cp_store.session_id, r_fg["id"])
                self.assertEqual(scan_items[0], 0, "submit_ingest must remain O(1) with queued maintain and leftovers")
                worker.run_pending()
                self.assertEqual(scan_items[0], 0, "draining queued maintain/ingest/leftovers must not scan _tasks")
            self.assertEqual(call_order, [("leftovers",), ("maintain",), ("ingest", r_fg["id"])])
            self.assertFalse((cp_store.folder(r_left["id"]) / "scene.blend").exists())

    def test_maintenance_runs_without_starvation_under_continuous_captures_and_age_limit_drop(self):
        import time
        from angelo_agent import snapshot_service, snapshot_store_writer
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore, checkpoint_ref

        # (A) Continuous captures arriving at every dispatch plus pump refreshes must never starve maintenance.
        with self.subTest(mode="continuous_captures_at_every_dispatch_cannot_starve_maintain"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333365")
            CheckpointPolicyStore(root).save({"max_bytes": 0, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            call_order = []
            maintained = []
            r0_started = threading.Event()
            release_r0 = threading.Event()
            pending_during_maintain = []
            extra_records = []
            orig_ingest = snapshot_worker.ingest_snapshot
            orig_enforce = snapshot_worker.enforce_retention

            r0 = r1 = r2 = None
            extra_records = []
            next_extra = [0]

            def enqueue_wave():
                for _ in range(2):
                    if next_extra[0] < len(extra_records):
                        rec = extra_records[next_extra[0]]
                        next_extra[0] += 1
                        snapshot_service.after_capture(controller, rec)

            def spy_ingest(store_arg, ident, **kwargs):
                call_order.append(("ingest", ident))
                if r0 is not None and ident == r0["id"]:
                    r0_started.set()
                    self.assertTrue(release_r0.wait(host_waits.CAP_S))
                else:
                    enqueue_wave()
                return orig_ingest(store_arg, ident, **kwargs)

            def spy_enforce(*args, **kwargs):
                call_order.append(("maintain",))
                pending_during_maintain.append(worker.pending())
                enqueue_wave()
                return orig_enforce(*args, **kwargs)

            snapshot_service.stop()
            try:
                with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                     patch.object(snapshot_worker, "enforce_retention", spy_enforce):
                    worker = snapshot_service.start(root)
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        res = orig_emit(kind, **data)
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return res

                    with patch.object(worker, "_emit", spy_emit):
                        # Finish startup recovery + initial maintenance cleanly.
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="startup recovery and initial maintenance",
                        )
                        maintained.clear()
                        call_order.clear()
                        pending_during_maintain.clear()

                        r0 = self._make_snapshot(cp_store, _sample_scene(b"0"))
                        r1 = self._make_snapshot(cp_store, _sample_scene(b"1"))
                        r2 = self._make_snapshot(cp_store, _sample_scene(b"2"))
                        for idx in range(3, 8):
                            extra_records.append(self._make_snapshot(cp_store, _sample_scene(bytes([48 + idx]))))

                        self.assertTrue(snapshot_service.after_capture(controller, r0))
                        self.assertTrue(r0_started.wait(host_waits.CAP_S))

                        # Queue maintenance, then queue captures behind it, then refresh policy/protection.
                        snapshot_service.request_maintenance(ui)
                        self.assertTrue(snapshot_service.after_capture(controller, r1))
                        self.assertTrue(snapshot_service.after_capture(controller, r2))
                        controller.request_checkpoint = r2["id"]
                        snapshot_service.request_maintenance(ui)
                        with worker._condition:
                            slot_after_refresh = worker._tasks[0][0]

                        release_r0.set()
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="maintenance and queued captures drain",
                        )
            finally:
                release_r0.set()
                snapshot_service.stop()

            self.assertEqual(slot_after_refresh, "maintain",
                             "refreshing queued maintenance must preserve its FIFO slot ahead of later captures")
            self.assertIn(("maintain",), call_order)
            self.assertLess(
                call_order.index(("maintain",)),
                call_order.index(("ingest", r1["id"])),
                f"maintenance must run in its FIFO slot before later captures (order={call_order})",
            )
            self.assertTrue(pending_during_maintain and pending_during_maintain[0] >= 2,
                            f"maintenance must run while later captures are still queued (pending={pending_during_maintain})")

        # (B) Lowered age limit while worker is busy + pump refresh from prior ingest:
        # expired snapshot and its pack are reclaimed BEFORE later large captures pack their chunks.
        with self.subTest(mode="lowered_age_limit_reclaims_expired_pack_before_later_large_capture"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333366")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_old = b"OLDPK" + hashlib.shake_256(b"expired-pack").digest(72 * 1024)
            p_keep = b"KEEPK" + hashlib.shake_256(b"keep-pack").digest(72 * 1024)
            p_busy1 = _sample_scene(b"B")
            p_busy2 = _sample_scene(b"C")
            p_large1 = b"LARG1" + hashlib.shake_256(b"large-scene-1").digest(72 * 1024)
            p_large2 = b"LARG2" + hashlib.shake_256(b"large-scene-2").digest(72 * 1024)

            real_time = time.time
            with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 64 * 1024):
                with patch.object(checkpoints, "_LAST_CREATED", 0.0), \
                     patch.object(checkpoints.time, "time", lambda: real_time() - 10 * 86400):
                    r_old = self._make_snapshot(cp_store, p_old)
                self.assertLess(r_old["created"], real_time() - 5 * 86400)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
                r_keep = self._make_snapshot(cp_store, p_keep)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_keep["id"], store=chunk_store, compress=False)["adopted"])
            packs = sorted(chunk_store.packs.glob("pack-*.dat"))
            self.assertEqual(len(packs), 2)
            old_pack = packs[0]
            self.assertTrue(old_pack.exists())

            CheckpointPolicyStore(root).save({"max_bytes": 0, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            r_busy1 = r_busy2 = r_large1 = r_large2 = None
            busy1_started = threading.Event()
            release_busy1 = threading.Event()
            busy2_started = threading.Event()
            release_busy2 = threading.Event()
            observed_before_large1 = {}
            maintained = []
            orig_ingest = snapshot_worker.ingest_snapshot

            def spy_ingest(store_arg, ident, **kwargs):
                if r_busy1 is not None and ident == r_busy1["id"]:
                    busy1_started.set()
                    self.assertTrue(release_busy1.wait(host_waits.CAP_S))
                elif r_busy2 is not None and ident == r_busy2["id"]:
                    busy2_started.set()
                    self.assertTrue(release_busy2.wait(host_waits.CAP_S))
                elif r_large1 is not None and ident == r_large1["id"]:
                    observed_before_large1["old_state"] = cp_store.availability(r_old["id"])["state"]
                    observed_before_large1["old_pack_exists"] = old_pack.exists()
                return orig_ingest(store_arg, ident, **kwargs)

            snapshot_service.stop()
            try:
                with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                     patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 64 * 1024):
                    worker = snapshot_service.start(root)
                    worker.compress = False
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        res = orig_emit(kind, **data)
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return res

                    with patch.object(worker, "_emit", spy_emit):
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial maintenance drain",
                        )
                        maintained.clear()

                        r_busy1 = self._make_snapshot(cp_store, p_busy1)
                        r_busy2 = self._make_snapshot(cp_store, p_busy2)
                        r_large1 = self._make_snapshot(cp_store, p_large1)
                        r_large2 = self._make_snapshot(cp_store, p_large2)

                        # Keep worker busy on busy1, queue busy2 behind it, then let busy1 finish so its
                        # 'ingested' event sits ready for pump(ui) while worker is paused inside busy2.
                        self.assertTrue(snapshot_service.after_capture(controller, r_busy1))
                        self.assertTrue(busy1_started.wait(host_waits.CAP_S))
                        self.assertTrue(snapshot_service.after_capture(controller, r_busy2))
                        release_busy1.set()
                        self.assertTrue(busy2_started.wait(host_waits.CAP_S))

                        # User lowers snapshot age limit while worker is busy, then sends large-scene captures.
                        CheckpointPolicyStore(root).save({"max_age_days": 1, "max_bytes": 0, "max_count": 0}, user_confirmed=True)
                        snapshot_service.request_maintenance(ui)
                        self.assertTrue(snapshot_service.after_capture(controller, r_large1))
                        self.assertTrue(snapshot_service.after_capture(controller, r_large2))

                        # Pump processes busy1's 'ingested' event and refreshes maintenance policy/protection.
                        snapshot_service.pump(ui)
                        with worker._condition:
                            slot_after_pump = worker._tasks[0][0]

                        release_busy2.set()
                        host_waits.until(
                            lambda: (
                                cp_store.load(r_large2["id"]).get("storage") == "store"
                                and len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty()
                            ),
                            pump=lambda: snapshot_service.pump(ui),
                            what="age-limit pruning and large captures ingestion",
                        )
            finally:
                release_busy1.set()
                release_busy2.set()
                snapshot_service.stop()

            self.assertEqual(slot_after_pump, "maintain",
                             "pump policy/protection refresh must keep maintenance ahead of queued large captures")
            self.assertEqual(observed_before_large1.get("old_state"), "PRUNED",
                             "expired snapshot must be pruned before later large capture begins packing")
            self.assertIs(observed_before_large1.get("old_pack_exists"), False,
                          "expired snapshot's pack must be reclaimed before later large capture begins packing")
            for rec_ok, expected in ((r_keep, p_keep), (r_large1, p_large1), (r_large2, p_large2)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

        # (C) If pump refreshes policy/protection while maintenance is already executing (popped from queue),
        # the superseding maintenance run keeps its slot ahead of later queued captures.
        with self.subTest(mode="in_flight_maintain_superseded_by_pump_keeps_slot_ahead_of_later_captures"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333367")
            CheckpointPolicyStore(root).save({"max_bytes": 0, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={}, emit=lambda *a, **kw: None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            r_prev = r_later = None
            maintain_entered = threading.Event()
            release_first_maintain = threading.Event()
            order = []
            maintained = []
            enforce_count = [0]
            orig_enforce = snapshot_worker.enforce_retention
            orig_ingest = snapshot_worker.ingest_snapshot

            def spy_enforce(*args, **kwargs):
                enforce_count[0] += 1
                idx = enforce_count[0]
                order.append(("maintain_enter", idx))
                if idx == 1:
                    maintain_entered.set()
                    self.assertTrue(release_first_maintain.wait(host_waits.CAP_S))
                res = orig_enforce(*args, **kwargs)
                if res is not None:
                    order.append(("maintain_done", idx))
                return res

            def spy_ingest(store_arg, ident, **kwargs):
                order.append(("ingest", ident))
                return orig_ingest(store_arg, ident, **kwargs)

            snapshot_service.stop()
            try:
                worker = snapshot_service.start(root)
                orig_emit = worker._emit
                ingested_refs = []

                def spy_emit(kind, **data):
                    res = orig_emit(kind, **data)
                    if kind == "maintained":
                        maintained.append(data["summary"])
                    elif kind == "ingested":
                        ingested_refs.append(data["stats"].get("ref"))
                    return res

                with patch.object(worker, "_emit", spy_emit):
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="initial maintenance drain",
                    )
                    with patch.object(snapshot_worker, "enforce_retention", spy_enforce), \
                         patch.object(snapshot_worker, "ingest_snapshot", spy_ingest):
                        r_prev = self._make_snapshot(cp_store, _sample_scene(b"P"))
                        r_later = self._make_snapshot(cp_store, _sample_scene(b"L"))
                        r_prev_ref = checkpoint_ref(cp_store.session_id, r_prev["id"])
                        # Complete r_prev WITHOUT pumping its 'ingested' event yet.
                        self.assertTrue(snapshot_service.after_capture(controller, r_prev))
                        host_waits.until(
                            lambda: r_prev_ref in ingested_refs and worker.pending() == 0,
                            what="r_prev ingestion completion",
                        )
                        order.clear()
                        maintained.clear()

                        # Start maintain(gen=1), then queue r_later behind it while maintain(gen=1) is paused.
                        CheckpointPolicyStore(root).save({"max_count": 1, "max_bytes": 0, "max_age_days": 0}, user_confirmed=True)
                        snapshot_service.request_maintenance(ui)
                        self.assertTrue(maintain_entered.wait(host_waits.CAP_S))
                        self.assertTrue(snapshot_service.after_capture(controller, r_later))
                        # Now pump r_prev's earlier 'ingested' event -> supersedes in-flight maintain(gen=1).
                        snapshot_service.pump(ui)
                        release_first_maintain.set()

                        host_waits.until(
                            lambda: (
                                len(maintained) >= 1
                                and cp_store.load(r_later["id"]).get("storage") == "store"
                                and worker.pending() == 0 and worker.events.empty()
                            ),
                            pump=lambda: snapshot_service.pump(ui),
                            what="replacement maintenance and r_later ingestion",
                        )
            finally:
                release_first_maintain.set()
                snapshot_service.stop()

            self.assertIn(("maintain_done", 2), order, f"superseded maintenance must finish its replacement run (order={order})")
            self.assertLess(
                order.index(("maintain_done", 2)),
                order.index(("ingest", r_later["id"])),
                f"replacement maintenance must finish before later queued capture (order={order})",
            )

    def test_planner_defers_byte_pressure_while_full_copy_ingest_is_queued_and_replans_on_completion(self):
        import json
        import time
        from angelo_agent import snapshot_service, snapshot_store_writer
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore, checkpoint_ref

        def mostly_shared_scenes(tag, body_kib=512, tail_kib=8):
            shared = hashlib.shake_256(f"{tag}-shared".encode()).digest(body_kib * 1024)
            p_old = _blend_v1([
                (b"ME\x00\x00", b"MEOld1" + b"\x00" * 64),
                (b"DATA", shared),
                (b"DATA", hashlib.shake_256(f"{tag}-old".encode()).digest(tail_kib * 1024)),
            ])
            p_new = _blend_v1([
                (b"ME\x00\x00", b"MENew1" + b"\x00" * 64),
                (b"DATA", shared),
                (b"DATA", hashlib.shake_256(f"{tag}-new".encode()).digest(tail_kib * 1024)),
            ])
            return p_old, p_new

        def tiny_scene(tag):
            return _blend_v1([
                (b"ME\x00\x00", b"MEBusy" + tag + b"\x00" * 64),
                (b"DATA", b"tiny-busy-" + tag * 64),
            ])

        def total_stored_bytes(cp_store, chunk_store):
            inv = cp_store.inspect()
            usage = chunk_store.usage()
            return inv["total_bytes"] + usage["live_bytes"] + usage["index_bytes"]

        # (A) Core fixture: older unprotected checkpoint + mostly unchanged capture of the same large scene,
        # byte cap above their combined deduplicated size but below stored + new full copy, maintenance queued
        # first: maintenance runs in its FIFO slot without evicting the older point, no bogus over-limit notice
        # fires during deferral, and after packing BOTH restore points survive.
        with self.subTest(mode="maintenance_first_preserves_older_checkpoint_when_dedup_fits"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333371")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_old, p_new = mostly_shared_scenes("dedup-both-survive")
            r_old = self._make_snapshot(cp_store, p_old)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
            stored_old = total_stored_bytes(cp_store, chunk_store)
            byte_cap = stored_old + 128 * 1024
            self.assertLess(byte_cap, stored_old + len(p_new))

            CheckpointPolicyStore(root).save({"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            emitted_messages = []
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, payload: emitted_messages.append(payload) if kind == "message" else None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            r_busy = r_new = None
            busy_started = threading.Event()
            release_busy = threading.Event()
            call_order = []
            maintained = []
            orig_ingest = snapshot_worker.ingest_snapshot
            orig_enforce = snapshot_worker.enforce_retention

            def spy_ingest(store_arg, ident, **kwargs):
                call_order.append(("ingest", ident))
                if r_busy is not None and ident == r_busy["id"]:
                    busy_started.set()
                    self.assertTrue(release_busy.wait(host_waits.CAP_S))
                return orig_ingest(store_arg, ident, **kwargs)

            def spy_enforce(*args, **kwargs):
                call_order.append(("maintain",))
                return orig_enforce(*args, **kwargs)

            snapshot_service.stop()
            try:
                with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                     patch.object(snapshot_worker, "enforce_retention", spy_enforce):
                    worker = snapshot_service.start(root)
                    worker.compress = False
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        res = orig_emit(kind, **data)
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return res

                    with patch.object(worker, "_emit", spy_emit):
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial maintenance drain",
                        )
                        maintained.clear()
                        call_order.clear()
                        emitted_messages.clear()

                        r_busy = self._make_snapshot(cp_store, tiny_scene(b"Z"))
                        self.assertTrue(snapshot_service.after_capture(controller, r_busy))
                        self.assertTrue(busy_started.wait(host_waits.CAP_S))

                        # Queue maintenance FIRST, then capture and queue the mostly unchanged large scene.
                        snapshot_service.request_maintenance(ui)
                        r_new = self._make_snapshot(cp_store, p_new)
                        controller.request_checkpoint = r_new["id"]
                        self.assertTrue(snapshot_service.after_capture(controller, r_new))
                        with worker._condition:
                            first_queued = worker._tasks[0][0]

                        release_busy.set()
                        host_waits.until(
                            lambda: (
                                cp_store.load(r_new["id"]).get("storage") == "store"
                                and len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty()
                            ),
                            pump=lambda: snapshot_service.pump(ui),
                            what="r_new ingestion and replanned maintenance",
                        )
            finally:
                release_busy.set()
                snapshot_service.stop()

            self.assertEqual(first_queued, "maintain")
            self.assertLess(
                call_order.index(("maintain",)),
                call_order.index(("ingest", r_new["id"])),
                f"maintenance must keep its FIFO slot ahead of r_new (order={call_order})",
            )
            self.assertEqual(cp_store.availability(r_old["id"])["state"], "READY",
                             "older unprotected checkpoint must survive when combined deduplicated size fits")
            self.assertEqual(cp_store.availability(r_new["id"])["state"], "READY")
            self.assertEqual(cp_store.load(r_new["id"]).get("storage"), "store")
            self.assertLessEqual(total_stored_bytes(cp_store, chunk_store), byte_cap)
            self.assertGreater(maintained[0]["remaining_bytes"], byte_cap,
                               "first maintenance run must preserve physical-usage accounting of unpacked copy")
            self.assertTrue(maintained[-1]["budget_met"])
            self.assertFalse(any("over the limit" in m.get("text", "") for m in emitted_messages),
                             f"deferred byte-pressure run must not emit a bogus over-limit notice: {emitted_messages}")
            for rec_ok, expected in ((r_old, p_old), (r_new, p_new)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

        # (B) Age-limit fixture WITH byte cap ON: expired snapshot and its pack are reclaimed before later
        # large captures pack, while unexpired history that fits after deduplication is NOT evicted for
        # byte pressure during the queued full-copy ingestions.
        with self.subTest(mode="lowered_age_limit_with_byte_cap_on_reclaims_expired_pack_and_preserves_dedup_history"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333372")
            chunk_store = snapshot_store.SnapshotStore(root)
            # Shared DATA block >= 64 KiB is segmented standalone and deduplicates across p_keep/p_large1/p_large2.
            shared_keep = hashlib.shake_256(b"age-bytecap-shared").digest(64 * 1024)
            p_old = b"OLDPK" + hashlib.shake_256(b"age-bytecap-expired").digest(88 * 1024)
            p_keep = _blend_v1([
                (b"ME\x00\x00", b"MEKeep" + b"\x00" * 64),
                (b"DATA", shared_keep),
                (b"DATA", hashlib.shake_256(b"keep-tail").digest(2 * 1024)),
            ])
            p_large1 = _blend_v1([
                (b"ME\x00\x00", b"MELrg1" + b"\x00" * 64),
                (b"DATA", shared_keep),
                (b"DATA", hashlib.shake_256(b"large1-tail").digest(2 * 1024)),
            ])
            p_large2 = _blend_v1([
                (b"ME\x00\x00", b"MELrg2" + b"\x00" * 64),
                (b"DATA", shared_keep),
                (b"DATA", hashlib.shake_256(b"large2-tail").digest(2 * 1024)),
            ])
            p_busy1 = tiny_scene(b"B")
            p_busy2 = tiny_scene(b"C")

            real_time = time.time
            with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 80 * 1024):
                with patch.object(checkpoints, "_LAST_CREATED", 0.0), \
                     patch.object(checkpoints.time, "time", lambda: real_time() - 10 * 86400):
                    r_old = self._make_snapshot(cp_store, p_old)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
                r_keep = self._make_snapshot(cp_store, p_keep)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_keep["id"], store=chunk_store, compress=False)["adopted"])
            packs = sorted(chunk_store.packs.glob("pack-*.dat"))
            self.assertEqual(len(packs), 2)
            old_pack = packs[0]
            self.assertTrue(old_pack.exists())

            # Byte cap fits r_keep + r_busy1 + r_busy2 + deduplicated r_large1/r_large2,
            # but is strictly below r_keep + unpacked r_large1 + unpacked r_large2.
            stored_keep_plus_index = total_stored_bytes(cp_store, chunk_store) - len(p_old)
            byte_cap = stored_keep_plus_index + 64 * 1024
            self.assertLess(byte_cap, stored_keep_plus_index + len(p_large1) + len(p_large2))
            CheckpointPolicyStore(root).save({"max_bytes": 0, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            emitted_messages = []
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, payload: emitted_messages.append(payload) if kind == "message" else None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            r_busy1 = r_busy2 = r_large1 = r_large2 = None
            busy1_started = threading.Event()
            release_busy1 = threading.Event()
            busy2_started = threading.Event()
            release_busy2 = threading.Event()
            observed_before_large1 = {}
            maintained = []
            orig_ingest = snapshot_worker.ingest_snapshot

            def spy_ingest(store_arg, ident, **kwargs):
                if r_busy1 is not None and ident == r_busy1["id"]:
                    busy1_started.set()
                    self.assertTrue(release_busy1.wait(host_waits.CAP_S))
                elif r_busy2 is not None and ident == r_busy2["id"]:
                    busy2_started.set()
                    self.assertTrue(release_busy2.wait(host_waits.CAP_S))
                elif r_large1 is not None and ident == r_large1["id"]:
                    observed_before_large1["old_state"] = cp_store.availability(r_old["id"])["state"]
                    observed_before_large1["keep_state"] = cp_store.availability(r_keep["id"])["state"]
                    observed_before_large1["old_pack_exists"] = old_pack.exists()
                return orig_ingest(store_arg, ident, **kwargs)

            snapshot_service.stop()
            try:
                with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest), \
                     patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 80 * 1024):
                    worker = snapshot_service.start(root)
                    worker.compress = False
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        res = orig_emit(kind, **data)
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return res

                    with patch.object(worker, "_emit", spy_emit):
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial maintenance drain",
                        )
                        maintained.clear()
                        emitted_messages.clear()

                        r_busy1 = self._make_snapshot(cp_store, p_busy1)
                        r_busy2 = self._make_snapshot(cp_store, p_busy2)
                        r_large1 = self._make_snapshot(cp_store, p_large1)
                        r_large2 = self._make_snapshot(cp_store, p_large2)

                        self.assertTrue(snapshot_service.after_capture(controller, r_busy1))
                        self.assertTrue(busy1_started.wait(host_waits.CAP_S))
                        self.assertTrue(snapshot_service.after_capture(controller, r_busy2))
                        release_busy1.set()
                        self.assertTrue(busy2_started.wait(host_waits.CAP_S))

                        # Lower age limit WITH byte cap ON, queue maintenance, then queue large scenes.
                        CheckpointPolicyStore(root).save(
                            {"max_age_days": 1, "max_bytes": byte_cap, "max_count": 0}, user_confirmed=True,
                        )
                        snapshot_service.request_maintenance(ui)
                        self.assertTrue(snapshot_service.after_capture(controller, r_large1))
                        self.assertTrue(snapshot_service.after_capture(controller, r_large2))
                        snapshot_service.pump(ui)
                        with worker._condition:
                            slot_after_pump = worker._tasks[0][0]

                        release_busy2.set()
                        host_waits.until(
                            lambda: (
                                cp_store.load(r_large2["id"]).get("storage") == "store"
                                and len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty()
                            ),
                            pump=lambda: snapshot_service.pump(ui),
                            what="age-limit pruning and deduplicated large scenes ingestion",
                        )
            finally:
                release_busy1.set()
                release_busy2.set()
                snapshot_service.stop()

            self.assertEqual(slot_after_pump, "maintain")
            self.assertEqual(observed_before_large1.get("old_state"), "PRUNED",
                             "age-limit pruning must still run while full-copy ingestions are queued")
            self.assertIs(observed_before_large1.get("old_pack_exists"), False,
                          "expired pack must be reclaimed before queued full copies pack")
            self.assertEqual(observed_before_large1.get("keep_state"), "READY",
                             "unexpired checkpoint must not be evicted for byte pressure before queued copies pack")
            self.assertLessEqual(total_stored_bytes(cp_store, chunk_store), byte_cap)
            self.assertTrue(maintained[-1]["budget_met"])
            self.assertFalse(any("over the limit" in m.get("text", "") for m in emitted_messages),
                             f"no bogus over-limit notice during deferral: {emitted_messages}")
            for rec_ok, expected in ((r_keep, p_keep), (r_large1, p_large1), (r_large2, p_large2)):
                self.assertEqual(cp_store.availability(rec_ok["id"])["state"], "READY")
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

        # (C) Ingest failure triggers one-shot maintenance replan through snapshot_service so byte pressure
        # is enforced against the surviving unpacked full copy instead of staying deferred forever.
        with self.subTest(mode="ingest_failure_triggers_replan_via_service"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333373")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_old, p_new = mostly_shared_scenes("ingest-fail-replan")
            r_old = self._make_snapshot(cp_store, p_old)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
            stored_old = total_stored_bytes(cp_store, chunk_store)
            byte_cap = stored_old + 128 * 1024

            CheckpointPolicyStore(root).save({"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            emitted_messages = []
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, payload: emitted_messages.append(payload) if kind == "message" else None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)

            r_busy = r_new = None
            busy_started = threading.Event()
            release_busy = threading.Event()
            state_when_new_starts = {}
            maintained = []
            orig_ingest = snapshot_worker.ingest_snapshot

            def spy_ingest(store_arg, ident, **kwargs):
                if r_busy is not None and ident == r_busy["id"]:
                    busy_started.set()
                    self.assertTrue(release_busy.wait(host_waits.CAP_S))
                    return orig_ingest(store_arg, ident, **kwargs)
                if r_new is not None and ident == r_new["id"]:
                    state_when_new_starts["old_state"] = cp_store.availability(r_old["id"])["state"]
                    raise snapshot_ingest.IngestError("simulated pack failure")
                return orig_ingest(store_arg, ident, **kwargs)

            snapshot_service.stop()
            try:
                with patch.object(snapshot_worker, "ingest_snapshot", spy_ingest):
                    worker = snapshot_service.start(root)
                    worker.compress = False
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        res = orig_emit(kind, **data)
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return res

                    with patch.object(worker, "_emit", spy_emit):
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial maintenance drain",
                        )
                        maintained.clear()
                        emitted_messages.clear()

                        r_busy = self._make_snapshot(cp_store, tiny_scene(b"W"))
                        self.assertTrue(snapshot_service.after_capture(controller, r_busy))
                        self.assertTrue(busy_started.wait(host_waits.CAP_S))

                        snapshot_service.request_maintenance(ui)
                        r_new = self._make_snapshot(cp_store, p_new)
                        controller.request_checkpoint = r_new["id"]
                        self.assertTrue(snapshot_service.after_capture(controller, r_new))
                        release_busy.set()

                        host_waits.until(
                            lambda: len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="post-failure maintenance replan",
                        )
            finally:
                release_busy.set()
                snapshot_service.stop()

            self.assertEqual(state_when_new_starts.get("old_state"), "READY",
                             "first maintenance run must defer byte removal while r_new is queued")
            self.assertEqual(cp_store.availability(r_old["id"])["state"], "PRUNED",
                             "post-failure maintenance replan must enforce byte cap against surviving full copy")
            self.assertEqual(cp_store.availability(r_new["id"])["state"], "READY")
            self.assertEqual(cp_store.load(r_new["id"]).get("storage", "full"), "full")
            self.assertTrue(any("simulated pack failure" in m.get("text", "") for m in emitted_messages), emitted_messages)

        # (D) Direct SnapshotWorker (without snapshot_service pump) replans once on failure, skipped,
        # and busy-retry exhaustion without waking deferred recovery prematurely.
        for outcome in ("failed", "skipped", "busy_exhausted"):
            with self.subTest(mode=f"direct_worker_replan_{outcome}"), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333374")
                chunk_store = snapshot_store.SnapshotStore(root)
                p_old, p_new = mostly_shared_scenes(f"direct-{outcome}")
                r_old = self._make_snapshot(cp_store, p_old)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
                stored_old = total_stored_bytes(cp_store, chunk_store)
                byte_cap = stored_old + 128 * 1024
                watermark = json.loads((root / "checkpoint-timeline.json").read_text())["sequence"]
                r_new = self._make_snapshot(cp_store, p_new)

                state_before_ingest = {}
                enforce_calls = [0]
                orig_enforce = snapshot_worker.enforce_retention

                def spy_enforce(*args, **kwargs):
                    enforce_calls[0] += 1
                    return orig_enforce(*args, **kwargs)

                def fake_ingest(store_arg, ident, **kwargs):
                    state_before_ingest.setdefault("old_state", cp_store.availability(r_old["id"])["state"])
                    if outcome == "failed":
                        raise snapshot_ingest.IngestError("direct failure")
                    if outcome == "skipped":
                        return {"ref": checkpoint_ref(store_arg.session_id, ident), "skipped": "test skip"}
                    raise snapshot_store.StoreBusy("store locked")

                worker = snapshot_worker.SnapshotWorker(root, compress=False)
                with patch.object(snapshot_worker, "enforce_retention", spy_enforce), \
                     patch.object(snapshot_worker, "ingest_snapshot", fake_ingest), \
                     patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.001):
                    worker.submit_maintenance({"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0}, (), watermark)
                    worker.submit_ingest(cp_store.session_id, r_new["id"])
                    worker.run_pending()

                self.assertEqual(state_before_ingest.get("old_state"), "READY",
                                 f"first maintain must defer byte removal before {outcome}")
                self.assertEqual(enforce_calls[0], 2,
                                 f"expected initial deferred maintain plus one replan after {outcome}")
                self.assertEqual(cp_store.availability(r_old["id"])["state"], "PRUNED",
                                 f"replan after {outcome} must prune r_old when r_new remains unpacked")
                self.assertEqual(cp_store.availability(r_new["id"])["state"], "READY")
                if outcome == "busy_exhausted":
                    self.assertTrue(worker._recovery_deferred,
                                    "replan after busy exhaustion must not prematurely clear deferred recovery")

    def test_gated_handoff_between_ready_publication_and_ingest_submission_preserves_history(self):
        import contextlib
        import json
        import time
        from angelo_agent import (
            carry_over_moves,
            checkpoint_inventory,
            checkpoint_pack_pending,
            checkpoint_policy,
            checkpoint_records,
            checkpoint_transactions,
            snapshot_retention,
            snapshot_service,
            snapshot_store_writer,
        )
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore, checkpoint_ref
        from fake_native_binding import FakeContentBinding

        def mostly_shared_scenes(tag, body_kib=512, tail_kib=8):
            shared = hashlib.shake_256(f"{tag}-shared".encode()).digest(body_kib * 1024)
            p_old = _blend_v1([
                (b"ME\x00\x00", b"MEOld1" + b"\x00" * 64),
                (b"DATA", shared),
                (b"DATA", hashlib.shake_256(f"{tag}-old".encode()).digest(tail_kib * 1024)),
            ])
            p_new = _blend_v1([
                (b"ME\x00\x00", b"MENew1" + b"\x00" * 64),
                (b"DATA", shared),
                (b"DATA", hashlib.shake_256(f"{tag}-new".encode()).digest(tail_kib * 1024)),
            ])
            return p_old, p_new

        def total_stored_bytes(cp_store, chunk_store):
            inv = cp_store.inspect()
            usage = chunk_store.usage()
            return inv["total_bytes"] + usage["live_bytes"] + usage["index_bytes"]

        def native_capture_v3(cp_store, payload):
            binding = FakeContentBinding()
            state = {"token": object(), "owner": None, "facts": None, "ready_checked": False}

            def native_capture(owner):
                state["owner"] = owner
                identity, _ = owner._native_begin()
                fd = owner._native_output("BASE")
                bind = owner._native_binding()
                view = memoryview(payload)
                while view:
                    view = view[os.write(fd, view):]
                if bind:
                    binding.wrote(state["token"], "BASE", payload)
                state["facts"] = {
                    "capture_id": identity, "scene_bytes": len(payload),
                    "runtime_bytes": 0, "owner_count": 0, "format_version": 0,
                    "post_state": "pending",
                }
                return state["token"]

            def native_facts(token, owner):
                self.assertIs(token, state["token"])
                self.assertIs(owner, state["owner"])
                return dict(state["facts"])

            def native_post(token, owner):
                self.assertIs(token, state["token"])
                self.assertIs(owner, state["owner"])
                owner._native_publication()
                state["facts"]["post_state"] = "complete"

            def native_close(token):
                self.assertIs(token, state["token"])
                if state["owner"]._resource is not None and state["owner"]._resource.native_active:
                    state["owner"]._native_end()

            orig_tx = checkpoint_capture._transaction

            @contextlib.contextmanager
            def checked_transaction(tx_root, *args, **kwargs):
                with orig_tx(tx_root, *args, **kwargs):
                    yield
                ident = state["facts"]["capture_id"] if state["facts"] else None
                if ident and not state["ready_checked"]:
                    rec_path = cp_store.folder(ident) / "checkpoint.json"
                    if rec_path.exists() and json.loads(rec_path.read_text()).get("state") == "READY":
                        self.assertIn(
                            checkpoint_ref(cp_store.session_id, ident),
                            checkpoint_pack_pending.pending_refs(cp_store.root),
                            "pending-pack marker must already be visible at the first transaction release exposing READY",
                        )
                        state["ready_checked"] = True

            native = binding.install(types.SimpleNamespace(
                capture=native_capture, capture_facts=native_facts,
                capture_post=native_post, capture_abort=lambda *_: None,
                capture_close=native_close, capture_release=lambda *_: None,
            ))
            with patch.dict(sys.modules, {"_bpy": types.SimpleNamespace(_angelo_checkpoint=native)}), \
                 patch.object(checkpoint_capture, "_transaction", checked_transaction):
                record = checkpoint_capture.capture_checkpoint(cp_store, "")
            self.assertTrue(state["ready_checked"], "expected READY publication transaction release")
            return record

        # (1) Gate between native READY publication and ingestion submission while an expired checkpoint is due:
        # maintenance runs right in the gap with an empty worker ingestion queue, prunes the expired checkpoint and
        # reclaims its pack, preserves the unexpired unprotected checkpoint, and after ingestion BOTH survive.
        with self.subTest(mode="gated_handoff_ready_before_ingest_preserves_both_restore_points"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333381")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_expired = b"EXPPK" + hashlib.shake_256(b"gated-handoff-expired").digest(88 * 1024)
            p_keep, p_new = mostly_shared_scenes("gated-handoff-survive", body_kib=64, tail_kib=2)

            real_time = time.time
            with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 80 * 1024):
                with patch.object(checkpoints, "_LAST_CREATED", 0.0), \
                     patch.object(checkpoints.time, "time", lambda: real_time() - 10 * 86400):
                    r_expired = self._make_snapshot(cp_store, p_expired)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_expired["id"], store=chunk_store, compress=False)["adopted"])
                r_keep = self._make_snapshot(cp_store, p_keep)
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_keep["id"], store=chunk_store, compress=False)["adopted"])
            packs = sorted(chunk_store.packs.glob("pack-*.dat"))
            self.assertEqual(len(packs), 2)
            old_pack = packs[0]
            self.assertTrue(old_pack.exists())

            stored_keep_plus_index = total_stored_bytes(cp_store, chunk_store) - len(p_expired)
            byte_cap = stored_keep_plus_index + 32 * 1024
            self.assertLess(byte_cap, stored_keep_plus_index + len(p_new))

            CheckpointPolicyStore(root).save({"max_bytes": 0, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            emitted_messages = []
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, payload: emitted_messages.append(payload) if kind == "message" else None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)
            maintained = []

            snapshot_service.stop()
            try:
                with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 80 * 1024):
                    worker = snapshot_service.start(root)
                    worker.compress = False
                    orig_emit = worker._emit

                    def spy_emit(kind, **data):
                        res = orig_emit(kind, **data)
                        if kind == "maintained":
                            maintained.append(data["summary"])
                        return res

                    with patch.object(worker, "_emit", spy_emit):
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="initial maintenance drain",
                        )
                        maintained.clear()
                        emitted_messages.clear()

                        # Native capture publishes READY and closes capture ownership, then we GATE before after_capture().
                        r_new = native_capture_v3(cp_store, p_new)
                        self.assertEqual((r_new["version"], r_new["state"], r_new["storage"]), (3, "READY", "full"))
                        self.assertEqual(worker._pending_ingest_refs(), frozenset(),
                                         "worker ingestion queue must still be empty at the handoff gate")
                        # Downgrade contract: checkpoint.json and checkpoint folder keep the exact 1.0.5+ shape.
                        new_folder = cp_store.folder(r_new["id"])
                        self.assertEqual({p.name for p in new_folder.iterdir()}, {"checkpoint.json", "scene.blend"})
                        self.assertLessEqual(set(json.loads((new_folder / "checkpoint.json").read_text())),
                                             checkpoint_records._FIELDS)

                        # Maintenance runs right in the gap between READY publication and ingestion submission.
                        CheckpointPolicyStore(root).save(
                            {"max_age_days": 1, "max_bytes": byte_cap, "max_count": 0}, user_confirmed=True,
                        )
                        snapshot_service.request_maintenance(ui)
                        host_waits.until(
                            lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="handoff-gap maintenance completion",
                        )

                        # Right in the gap (ingestion still NOT submitted): expired pack reclaimed, r_keep survives!
                        self.assertEqual(cp_store.availability(r_expired["id"])["state"], "PRUNED",
                                         "age-limit pruning must still run in the handoff gap")
                        self.assertFalse(old_pack.exists(), "expired pack must be reclaimed in the handoff gap")
                        self.assertEqual(cp_store.availability(r_keep["id"])["state"], "READY",
                                         "unexpired checkpoint must survive maintenance in the READY->ingest handoff gap")
                        self.assertEqual(cp_store.availability(r_new["id"])["state"], "READY")
                        self.assertEqual(len(maintained), 1, "deferred gap maintenance must not spin-replan")
                        self.assertTrue(maintained[0]["byte_removals_deferred"])
                        self.assertTrue(maintained[0]["budget_deferred"])
                        self.assertFalse(any("over the limit" in m.get("text", "") for m in emitted_messages),
                                         f"no bogus over-limit notice in gap: {emitted_messages}")

                        # Release the gate: submit ingestion and finish post-ingest maintenance.
                        controller.request_checkpoint = r_new["id"]
                        self.assertTrue(snapshot_service.after_capture(controller, r_new))
                        host_waits.until(
                            lambda: (
                                cp_store.load(r_new["id"]).get("storage") == "store"
                                and len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty()
                            ),
                            pump=lambda: snapshot_service.pump(ui),
                            what="post-ingest maintenance completion",
                        )
            finally:
                snapshot_service.stop()

            self.assertEqual(cp_store.availability(r_keep["id"])["state"], "READY")
            self.assertEqual(cp_store.availability(r_new["id"])["state"], "READY")
            self.assertEqual(cp_store.load(r_new["id"]).get("storage"), "store")
            self.assertLessEqual(total_stored_bytes(cp_store, chunk_store), byte_cap)
            self.assertTrue(maintained[-1]["budget_met"])
            self.assertFalse(any("over the limit" in m.get("text", "") for m in emitted_messages), emitted_messages)
            from angelo_agent import checkpoint_pack_pending
            self.assertEqual(checkpoint_pack_pending.pending_refs(root), frozenset())
            for rec_ok, expected in ((r_keep, p_keep), (r_new, p_new)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

        # (2) Gated handoff followed by ingestion failure clears the persisted marker and triggers exactly one replan.
        with self.subTest(mode="gated_handoff_ingest_failure_clears_marker_and_replans"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333382")
            chunk_store = snapshot_store.SnapshotStore(root)
            p_old, p_new = mostly_shared_scenes("gated-handoff-fail")
            r_old = self._make_snapshot(cp_store, p_old)
            self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
            stored_old = total_stored_bytes(cp_store, chunk_store)
            byte_cap = stored_old + 128 * 1024

            CheckpointPolicyStore(root).save({"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            emitted_messages = []
            controller = types.SimpleNamespace(
                checkpoints=cp_store, state={"id": cp_store.session_id},
                request_checkpoint=None, pending={},
                emit=lambda kind, payload: emitted_messages.append(payload) if kind == "message" else None,
            )
            ui = types.SimpleNamespace(_controllers={cp_store.session_id: controller}, _controller=controller)
            maintained = []

            def fail_ingest(_store_arg, _ident, **_kwargs):
                raise snapshot_ingest.IngestError("simulated gated pack failure")

            snapshot_service.stop()
            try:
                worker = snapshot_service.start(root)
                worker.compress = False
                orig_emit = worker._emit

                def spy_emit(kind, **data):
                    res = orig_emit(kind, **data)
                    if kind == "maintained":
                        maintained.append(data["summary"])
                    return res

                with patch.object(worker, "_emit", spy_emit):
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="initial maintenance drain",
                    )
                    maintained.clear()
                    emitted_messages.clear()

                    r_new = native_capture_v3(cp_store, p_new)
                    self.assertEqual(worker._pending_ingest_refs(), frozenset())

                    # Run maintenance in the handoff gap before ingestion submission.
                    snapshot_service.request_maintenance(ui)
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="handoff-gap maintenance completion",
                    )
                    self.assertEqual(cp_store.availability(r_old["id"])["state"], "READY",
                                     "maintenance in the READY->ingest gap must defer byte eviction")
                    self.assertEqual(len(maintained), 1)

                    # Release gate with failing ingestion (no blocking capture -> no confounding ingested event).
                    controller.request_checkpoint = r_new["id"]
                    with patch.object(snapshot_worker, "ingest_snapshot", fail_ingest):
                        self.assertTrue(snapshot_service.after_capture(controller, r_new))
                        host_waits.until(
                            lambda: len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty(),
                            pump=lambda: snapshot_service.pump(ui),
                            what="post-failure maintenance replan",
                        )
            finally:
                snapshot_service.stop()

            self.assertEqual(len(maintained), 2, "failure after gated deferral must trigger exactly one replan")
            self.assertEqual(cp_store.availability(r_old["id"])["state"], "PRUNED",
                             "post-failure replan must enforce byte cap once marker is cleared")
            self.assertEqual(cp_store.availability(r_new["id"])["state"], "READY")
            self.assertEqual(cp_store.load(r_new["id"]).get("storage", "full"), "full")
            self.assertTrue(any("simulated gated pack failure" in m.get("text", "") for m in emitted_messages), emitted_messages)
            from angelo_agent import checkpoint_pack_pending
            self.assertEqual(checkpoint_pack_pending.pending_refs(root), frozenset())
            _, copy_path = cp_store.recovery_copy(r_new["id"])
            try:
                self.assertEqual(copy_path.read_bytes(), p_new)
            finally:
                copy_path.unlink()

        # (3) NIT + marker contract: empty queue/markers computes deferral once per record, keeps map sparse,
        # and direct ingest failure / prune / orphan cleanup all clear persisted markers cleanly.
        with self.subTest(mode="sparse_deferral_and_persisted_marker_cleanup"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333383")
            chunk_store = snapshot_store.SnapshotStore(root)
            for idx in range(5):
                rec = self._make_snapshot(cp_store, _sample_scene(bytes([65 + idx])))
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, rec["id"], store=chunk_store, compress=False)["adopted"])
            inv = cp_store.inspect()
            orig_deferred = checkpoint_policy._deferred_ingest_bytes
            calls = [0]

            def count_deferred(*args, **kwargs):
                calls[0] += 1
                return orig_deferred(*args, **kwargs)

            with patch.object(checkpoint_policy, "_deferred_ingest_bytes", count_deferred):
                plan = checkpoint_policy.plan_retention(inv, {"max_bytes": 10 ** 9, "max_count": 0, "max_age_days": 0})
            self.assertLessEqual(calls[0], len(inv["checkpoints"]),
                                 "plan_retention must not repeat per-record deferral computation")
            self.assertEqual(plan["deferred_ingest_refs"], [])
            self.assertEqual(plan["deferred_ingest_bytes"], 0)

            self.assertIn(checkpoint_pack_pending.FOLDER, checkpoints._PRIVATE_NAMES)
            self.assertIn(checkpoint_pack_pending.FOLDER, carry_over_moves.SNAPSHOT_UNIT)

            # Direct ingest_snapshot failure clears marker; prune clears marker; drop_orphans removes stale markers.
            with patch.dict(snapshot_service._workers, {snapshot_service._key(root): object()}):
                r_fail = native_capture_v3(cp_store, _sample_scene(b"X"))
                ref_fail = checkpoint_ref(cp_store.session_id, r_fail["id"])
                self.assertIn(ref_fail, checkpoint_pack_pending.pending_refs(root))
                with patch.object(snapshot_ingest, "_ingest", side_effect=snapshot_ingest.IngestError("direct fail")):
                    with self.assertRaises(snapshot_ingest.IngestError):
                        snapshot_ingest.ingest_snapshot(cp_store, r_fail["id"], store=chunk_store)
                self.assertNotIn(ref_fail, checkpoint_pack_pending.pending_refs(root))

                r_pruned = native_capture_v3(cp_store, _sample_scene(b"Y"))
                ref_pruned = checkpoint_ref(cp_store.session_id, r_pruned["id"])
                self.assertIn(ref_pruned, checkpoint_pack_pending.pending_refs(root))
                prune_plan = cp_store.prune_plan({"max_count": 1, "max_bytes": 0})
                if ref_pruned not in {c["ref"] for c in prune_plan["candidates"]}:
                    # Also verify explicit removal clears marker by pruning all via max_age_days.
                    prune_plan = cp_store.prune_plan({"max_age_days": 1, "max_bytes": 0}, now=r_pruned["created"] + 2 * 86400)
                self.assertIn(ref_pruned, {c["ref"] for c in prune_plan["candidates"]})
                cp_store.prune(prune_plan, user_confirmed=True)
                self.assertNotIn(ref_pruned, checkpoint_pack_pending.pending_refs(root))

                # Orphan sweep inspects only marked refs (no full-history scan when probed=None), removes a stale marker
                # for an already-pruned record, and preserves an active READY full copy's marker.
                r_live = native_capture_v3(cp_store, _sample_scene(b"Z"))
                ref_live = checkpoint_ref(cp_store.session_id, r_live["id"])
                with checkpoints._transaction(root):
                    checkpoint_pack_pending.mark(root, cp_store.session_id, r_pruned["id"])
                self.assertEqual(checkpoint_pack_pending.pending_refs(root), {ref_pruned, ref_live})
                with patch.object(checkpoint_inventory, "inventory",
                                  side_effect=AssertionError("drop_orphans must scope inspection to marked refs")):
                    self.assertEqual(checkpoint_pack_pending.drop_orphans(cp_store), 1)
                    self.assertEqual(checkpoint_pack_pending.drop_orphans(cp_store), 0)
                self.assertEqual(checkpoint_pack_pending.pending_refs(root), {ref_live})

        # (4) r11 non-hosted fix: unlinking one marker between list_names() and _file_info() during the
        # locked retention scan skips only the vanished marker and preserves another capture's surviving marker.
        with self.subTest(mode="concurrent_marker_unlink_during_locked_scan_preserves_remaining_marker"), tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            window_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333384")
            other_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333385")
            chunk_store = snapshot_store.SnapshotStore(root)

            p_old, p_window = mostly_shared_scenes("concurrent-unlink")
            p_other = _blend_v1([(b"ME\x00\x00", b"MEOthr" + b"\x00" * 64), (b"DATA", b"H" * 2048)])
            r_old = self._make_snapshot(window_store, p_old)
            self.assertTrue(snapshot_ingest.ingest_snapshot(window_store, r_old["id"], store=chunk_store, compress=False)["adopted"])
            stored_old = total_stored_bytes(window_store, chunk_store)
            byte_cap = stored_old + 128 * 1024
            self.assertLess(stored_old + len(p_other) + 16 * 1024, byte_cap)
            self.assertLess(byte_cap, stored_old + len(p_window))

            with patch.dict(snapshot_service._workers, {snapshot_service._key(root): object()}):
                r_window = native_capture_v3(window_store, p_window)
                r_other = native_capture_v3(other_store, p_other)
            ref_window = checkpoint_ref(window_store.session_id, r_window["id"])
            ref_other = checkpoint_ref(other_store.session_id, r_other["id"])
            other_marker_name = checkpoint_pack_pending._name(other_store.session_id, r_other["id"])
            self.assertEqual(checkpoint_pack_pending.pending_refs(root), {ref_window, ref_other})

            orig_file_info = checkpoint_pack_pending._file_info
            gate = {"locked_unlinked": False}

            def unlink_other_during_locked_scan(folder, name):
                if (not gate["locked_unlinked"]
                        and name == other_marker_name
                        and checkpoint_transactions.holds_transaction(root)):
                    gate["locked_unlinked"] = True
                    checkpoint_pack_pending.clear(root, other_store.session_id, r_other["id"])
                return orig_file_info(folder, name)

            with patch.object(checkpoint_pack_pending, "_file_info", unlink_other_during_locked_scan):
                summary = snapshot_retention.enforce_retention(
                    window_store,
                    {"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0},
                    pending_ingest=frozenset(),
                )

            self.assertTrue(gate["locked_unlinked"], "gated unlink must run during the locked retention scan")
            self.assertEqual(summary["removed"], [], "window capture's surviving marker must defer byte eviction")
            self.assertTrue(summary["byte_removals_deferred"])
            self.assertEqual(summary["deferred_ingest_refs"], [ref_window])
            self.assertEqual(window_store.availability(r_old["id"])["state"], "READY",
                             "unlinking one marker mid-scan must not expose older history to premature pruning")
            self.assertEqual(checkpoint_pack_pending.pending_refs(root), {ref_window})
            # Packing the window capture now fits both restore points under byte_cap.
            self.assertTrue(snapshot_ingest.ingest_snapshot(window_store, r_window["id"], store=chunk_store, compress=False)["adopted"])
            self.assertLessEqual(total_stored_bytes(window_store, chunk_store), byte_cap)
            self.assertEqual(checkpoint_pack_pending.pending_refs(root), frozenset())


    def test_headless_hosted_capture_never_publishes_marker_or_strands_lead_replan(self):
        import contextlib
        import json
        from angelo_agent import (
            checkpoint_pack_pending,
            snapshot_service,
            worker_chat_host,
        )
        from angelo_agent.checkpoint_policy import CheckpointPolicyStore, checkpoint_ref
        from fake_native_binding import FakeContentBinding

        def total_stored_bytes(cp_store, chunk_store):
            inv = cp_store.inspect()
            usage = chunk_store.usage()
            return inv["total_bytes"] + usage["live_bytes"] + usage["index_bytes"]

        def native_capture_v3(cp_store, payload, *, expect_marker):
            binding = FakeContentBinding()
            state = {"token": object(), "owner": None, "facts": None, "ready_checked": False}

            def native_capture(owner):
                state["owner"] = owner
                identity, _ = owner._native_begin()
                fd = owner._native_output("BASE")
                bind = owner._native_binding()
                view = memoryview(payload)
                while view:
                    view = view[os.write(fd, view):]
                if bind:
                    binding.wrote(state["token"], "BASE", payload)
                state["facts"] = {
                    "capture_id": identity, "scene_bytes": len(payload),
                    "runtime_bytes": 0, "owner_count": 0, "format_version": 0,
                    "post_state": "pending",
                }
                return state["token"]

            def native_facts(token, owner):
                self.assertIs(token, state["token"])
                self.assertIs(owner, state["owner"])
                return dict(state["facts"])

            def native_post(token, owner):
                self.assertIs(token, state["token"])
                self.assertIs(owner, state["owner"])
                owner._native_publication()
                state["facts"]["post_state"] = "complete"

            def native_close(token):
                self.assertIs(token, state["token"])
                if state["owner"]._resource is not None and state["owner"]._resource.native_active:
                    state["owner"]._native_end()

            orig_tx = checkpoint_capture._transaction

            @contextlib.contextmanager
            def checked_transaction(tx_root, *args, **kwargs):
                with orig_tx(tx_root, *args, **kwargs):
                    yield
                ident = state["facts"]["capture_id"] if state["facts"] else None
                if ident and not state["ready_checked"]:
                    rec_path = cp_store.folder(ident) / "checkpoint.json"
                    if rec_path.exists() and json.loads(rec_path.read_text()).get("state") == "READY":
                        ref = checkpoint_ref(cp_store.session_id, ident)
                        refs = checkpoint_pack_pending.pending_refs(cp_store.root)
                        if expect_marker:
                            self.assertIn(
                                ref, refs,
                                "lead capture with running worker must publish pending-pack marker atomically with READY",
                            )
                        else:
                            self.assertNotIn(
                                ref, refs,
                                "headless capture without a packing worker must never publish a pending-pack marker",
                            )
                        state["ready_checked"] = True

            native = binding.install(types.SimpleNamespace(
                capture=native_capture, capture_facts=native_facts,
                capture_post=native_post, capture_abort=lambda *_: None,
                capture_close=native_close, capture_release=lambda *_: None,
            ))
            with patch.dict(sys.modules, {"_bpy": types.SimpleNamespace(_angelo_checkpoint=native)}), \
                 patch.object(checkpoint_capture, "_transaction", checked_transaction):
                record = checkpoint_capture.capture_checkpoint(cp_store, "")
            self.assertTrue(state["ready_checked"], "expected READY publication transaction release")
            return record

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            lead_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333396")
            hosted_chat = types.SimpleNamespace(state={"id": "33333333-3333-4333-8333-333333333397"}, emit=lambda *_: None)
            hosted_store = worker_chat_host._snapshot_store(hosted_chat, root)
            hosted_chat.checkpoints = hosted_store
            chunk_store = snapshot_store.SnapshotStore(root)

            shared = hashlib.shake_256(b"headless-guard-shared").digest(512 * 1024)
            p_base = _blend_v1([
                (b"ME\x00\x00", b"MEBase" + b"\x00" * 64),
                (b"DATA", shared),
                (b"DATA", hashlib.shake_256(b"headless-guard-base").digest(8 * 1024)),
            ])
            p_lead = _blend_v1([
                (b"ME\x00\x00", b"MELead" + b"\x00" * 64),
                (b"DATA", shared),
                (b"DATA", hashlib.shake_256(b"headless-guard-lead").digest(8 * 1024)),
            ])
            p_hosted = _blend_v1([
                (b"ME\x00\x00", b"MEHost" + b"\x00" * 64),
                (b"DATA", hashlib.shake_256(b"headless-guard-hosted").digest(256 * 1024)),
            ])

            r_base = self._make_snapshot(lead_store, p_base)
            self.assertTrue(snapshot_ingest.ingest_snapshot(lead_store, r_base["id"], store=chunk_store, compress=False)["adopted"])
            stored_base = total_stored_bytes(lead_store, chunk_store)
            byte_cap = stored_base + 128 * 1024
            self.assertLess(byte_cap, stored_base + len(p_hosted))
            self.assertLess(byte_cap, stored_base + len(p_lead))

            CheckpointPolicyStore(root).save({"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0}, user_confirmed=True)
            lead_controller = types.SimpleNamespace(
                checkpoints=lead_store, state={"id": lead_store.session_id},
                request_checkpoint=r_base["id"], pending={}, emit=lambda *_: None,
            )
            ui = types.SimpleNamespace(_controllers={lead_store.session_id: lead_controller}, _controller=lead_controller)
            maintained = []

            snapshot_service.stop()
            try:
                worker = snapshot_service.start(root)
                worker.compress = False
                orig_emit = worker._emit

                def spy_emit(kind, **data):
                    res = orig_emit(kind, **data)
                    if kind == "maintained":
                        maintained.append(data["summary"])
                    return res

                with patch.object(worker, "_emit", spy_emit):
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="initial maintenance drain",
                    )
                    maintained.clear()

                    # (1) Headless / hosted capture (no packing worker running for root) publishes READY
                    # without writing any pending-pack marker, so even before after_capture() (or on crash)
                    # it cannot strand lead's _deferred_replan or trigger a mid-turn replan on pump.
                    pre_hosted_watermark = snapshot_service._watermark(root)
                    with patch.dict(snapshot_service._workers, {}, clear=True):
                        self.assertFalse(snapshot_service.running(root))
                        r_hosted = native_capture_v3(hosted_store, p_hosted, expect_marker=False)
                        self.assertEqual((r_hosted["version"], r_hosted["state"], r_hosted["storage"]), (3, "READY", "full"))
                    self.assertEqual(checkpoint_pack_pending.pending_refs(root), frozenset())
                    self.assertFalse((root / checkpoint_pack_pending.FOLDER).exists(),
                                     "headless capture must not create the pending-pack marker folder")

                    # Lead maintenance started with the pre-hosted watermark protects r_hosted via boundary > watermark,
                    # sees zero pending-pack markers, does not defer or strand _deferred_replan, and pumping after
                    # headless after_capture() triggers zero mid-turn replan.
                    worker.submit_maintenance(
                        {"max_bytes": byte_cap, "max_count": 0, "max_age_days": 0},
                        [checkpoint_ref(lead_store.session_id, r_base["id"])],
                        pre_hosted_watermark,
                        lead_store.session_id,
                    )
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="pre-hosted watermark maintenance completion",
                    )
                    self.assertEqual(len(maintained), 1)
                    self.assertFalse(maintained[0]["byte_removals_deferred"])
                    self.assertEqual(maintained[0]["deferred_ingest_refs"], [])
                    self.assertEqual(hosted_store.availability(r_hosted["id"])["state"], "READY")
                    with worker._condition:
                        self.assertIsNone(worker._deferred_replan,
                                          "headless hosted capture must never strand lead worker._deferred_replan")

                    with patch.dict(snapshot_service._workers, {}, clear=True), \
                         patch.object(
                             checkpoint_pack_pending, "clear",
                             side_effect=AssertionError("hosted no-worker after_capture must return fast without clearing"),
                         ):
                        self.assertFalse(snapshot_service.after_capture(hosted_chat, r_hosted))
                    self.assertEqual(checkpoint_pack_pending.pending_refs(root), frozenset())
                    snapshot_service.pump(ui)
                    self.assertEqual(worker.pending(), 0)
                    self.assertEqual(len(maintained), 1, "headless after_capture must not trigger a mid-turn replan")
                    self.assertEqual(hosted_store.availability(r_hosted["id"])["state"], "READY")

                    # Clear hosted point before testing lead handoff below.
                    snapshot_service.request_maintenance(ui)
                    host_waits.until(
                        lambda: len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="hosted point pruning maintenance",
                    )
                    self.assertEqual(hosted_store.availability(r_hosted["id"])["state"], "PRUNED")

                    # (2) Lead capture (with packing worker running for root) STILL atomically writes the
                    # pending-pack marker on READY publication, defers byte eviction across the
                    # READY -> after_capture() handoff gap, and clears the marker once ingested.
                    lead_controller.request_checkpoint = None
                    maintained.clear()
                    self.assertTrue(snapshot_service.running(root))
                    r_lead = native_capture_v3(lead_store, p_lead, expect_marker=True)
                    ref_lead = checkpoint_ref(lead_store.session_id, r_lead["id"])
                    self.assertEqual(checkpoint_pack_pending.pending_refs(root), {ref_lead})
                    self.assertEqual(worker._pending_ingest_refs(), frozenset())

                    snapshot_service.request_maintenance(ui)
                    host_waits.until(
                        lambda: len(maintained) >= 1 and worker.pending() == 0 and worker.events.empty(),
                        pump=lambda: snapshot_service.pump(ui),
                        what="lead handoff-gap maintenance",
                    )
                    self.assertEqual(len(maintained), 1)
                    self.assertTrue(maintained[0]["byte_removals_deferred"])
                    self.assertEqual(maintained[0]["deferred_ingest_refs"], [ref_lead])
                    self.assertEqual(lead_store.availability(r_base["id"])["state"], "READY",
                                     "lead pending-pack marker must preserve older history in READY -> after_capture gap")
                    with worker._condition:
                        self.assertIsNotNone(worker._deferred_replan)

                    lead_controller.request_checkpoint = r_lead["id"]
                    self.assertTrue(snapshot_service.after_capture(lead_controller, r_lead))
                    host_waits.until(
                        lambda: (
                            lead_store.load(r_lead["id"]).get("storage") == "store"
                            and len(maintained) >= 2 and worker.pending() == 0 and worker.events.empty()
                        ),
                        pump=lambda: snapshot_service.pump(ui),
                        what="lead ingestion and post-ingest maintenance",
                    )
                    with worker._condition:
                        self.assertIsNone(worker._deferred_replan)
            finally:
                snapshot_service.stop()

            self.assertEqual(checkpoint_pack_pending.pending_refs(root), frozenset())
            self.assertEqual(lead_store.availability(r_base["id"])["state"], "READY")
            self.assertEqual(lead_store.availability(r_lead["id"])["state"], "READY")
            self.assertLessEqual(total_stored_bytes(lead_store, chunk_store), byte_cap)
            self.assertTrue(maintained[-1]["budget_met"])
            for rec_ok, expected in ((r_base, p_base), (r_lead, p_lead)):
                _, copy_path = lead_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

    def test_startup_migration_survives_long_restore_during_adoption_and_keeps_leftovers_behind_retries(self):
        from angelo_agent.checkpoint_transactions import ProfileBusy

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp).resolve()
            cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333342")
            chunk_store = snapshot_store.SnapshotStore(root)

            p_left, p_pending = _sample_scene(b"L"), _sample_scene(b"P")
            r_left = self._make_snapshot(cp_store, p_left)
            with patch.object(snapshot_ingest, "_remove_copy", return_value=False):
                self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r_left["id"], store=chunk_store)["adopted"])
            r_pending = self._make_snapshot(cp_store, p_pending)

            restore_active = threading.Event()
            past_ingest_budget = threading.Event()
            adopt_busy_attempts = [0]
            in_leftovers = [False]
            call_order = []
            orig_adopt = snapshot_ingest._adopt
            orig_tx = snapshot_ingest._transaction
            orig_leftovers = snapshot_worker.remove_leftover_copies

            def start_restore_at_adopt(*args, **kwargs):
                if adopt_busy_attempts[0] == 0:
                    # Restore begins AFTER startup discovery succeeded and while packing finished.
                    restore_active.set()
                result = orig_adopt(*args, **kwargs)
                if result.get("adopted"):
                    call_order.append(("adopted", args[1]))
                return result

            def held_during_restore(tx_root):
                if restore_active.is_set():
                    if not in_leftovers[0]:
                        adopt_busy_attempts[0] += 1
                        if adopt_busy_attempts[0] > snapshot_worker.BUSY_RETRIES + 1:
                            past_ingest_budget.set()
                    raise ProfileBusy("Another app is updating snapshots; retry after it finishes")
                return orig_tx(tx_root)

            def track_leftovers(*args, **kwargs):
                call_order.append(("leftovers",))
                in_leftovers[0] = True
                try:
                    return orig_leftovers(*args, **kwargs)
                finally:
                    in_leftovers[0] = False

            worker = snapshot_worker.SnapshotWorker(root)
            patches = [
                patch.object(snapshot_ingest, "_adopt", start_restore_at_adopt),
                patch.object(snapshot_ingest, "_transaction", held_during_restore),
                patch.object(snapshot_worker, "remove_leftover_copies", track_leftovers),
                patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01),
            ]
            if hasattr(snapshot_worker, "RECOVERY_DEFER_DELAY"):
                patches.append(patch.object(snapshot_worker, "RECOVERY_DEFER_DELAY", 0.02))
            from contextlib import ExitStack
            try:
                with ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    worker.start()
                    worker.submit_recovery()
                    self.assertTrue(past_ingest_budget.wait(host_waits.CAP_S),
                                    f"startup migration must remain eligible past {snapshot_worker.BUSY_RETRIES + 1} "
                                    f"adoption attempts (saw {adopt_busy_attempts[0]})")
                    self.assertNotIn(("leftovers",), call_order,
                                     "leftover verification must stay behind pending migration retries")
                    # Release Restore lock without restarting Angelo or triggering a new capture.
                    restore_active.clear()
                    host_waits.until(
                        lambda: (cp_store.load(r_pending["id"]).get("storage") == "store"
                                 and not (cp_store.folder(r_left["id"]) / "scene.blend").exists()),
                        what="pending full copy adoption and leftover removal after Restore releases checkpoint.lock",
                    )
            finally:
                worker.stop()

            events = []
            while not worker.events.empty():
                events.append(worker.events.get_nowait())
            self.assertFalse(any(e["kind"] == "failed" for e in events), events)
            self.assertEqual(call_order, [("adopted", r_pending["id"]), ("leftovers",)],
                             "leftover verification must run only after pending migration adopts")
            for rec_ok, expected in ((r_left, p_left), (r_pending, p_pending)):
                _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                try:
                    self.assertEqual(copy_path.read_bytes(), expected)
                finally:
                    copy_path.unlink()

    def test_deferred_cleanup_reclaims_pack_past_retry_budget_while_yielding_to_ingestion(self):
        from contextlib import ExitStack
        from angelo_agent import snapshot_maintenance, snapshot_store_writer
        from angelo_agent.checkpoint_transactions import lock_descriptor

        for mode in ("idle_reclaims_past_budget_without_new_maintenance",
                     "queued_ingestion_proceeds_during_cleanup_backoff"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp).resolve()
                cp_store = checkpoints.CheckpointStore(root, "33333333-3333-4333-8333-333333333343")
                chunk_store = snapshot_store.SnapshotStore(root)
                p1 = b"PACK1" + bytes([31]) * (72 * 1024)
                p2 = b"PACK2" + bytes([43]) * (72 * 1024)
                p3 = b"PACK3" + bytes([59]) * (72 * 1024)
                with patch.object(snapshot_store_writer, "PACK_TARGET_BYTES", 64 * 1024):
                    r1 = self._make_snapshot(cp_store, p1)
                    self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r1["id"], store=chunk_store, compress=False)["adopted"])
                    r2 = self._make_snapshot(cp_store, p2)
                    self.assertTrue(snapshot_ingest.ingest_snapshot(cp_store, r2["id"], store=chunk_store, compress=False)["adopted"])
                packs = sorted(chunk_store.packs.glob("pack-*.dat"))
                self.assertEqual(len(packs), 2)
                dead_pack = packs[0]
                plan = cp_store.prune_plan({"max_count": 1, "max_bytes": 0})
                self.assertEqual([c["id"] for c in plan["candidates"]], [r1["id"]])
                cp_store.prune(plan, user_confirmed=True)

                orig_drop = snapshot_maintenance.drop_orphan_manifests
                orig_writer = snapshot_store.SnapshotStore.writer
                orig_enforce = snapshot_worker.enforce_retention
                orig_ingest = snapshot_worker.ingest_snapshot
                orig_gc = snapshot_store_writer.StoreWriter.collect_garbage
                lock_state = {"fd": None, "release": None}
                past_cleanup_budget = threading.Event()
                cleanup_busy_attempts = [0]
                enforce_calls = [0]
                post_release_order = []

                def drop_then_hold_store_lock(cps, store_arg, probed=None):
                    count = orig_drop(cps, store_arg, probed)
                    if count == 1 and lock_state["fd"] is None:
                        ext_fd = os.open(store_arg.directory / snapshot_store.LOCK_NAME, os.O_RDWR)
                        lock_state["fd"] = ext_fd
                        lock_state["release"] = lock_descriptor(ext_fd, 0, "busy")
                    return count

                class _TrackingCM:
                    def __init__(self, cm, *, on_busy):
                        self._cm = cm
                        self._on_busy = on_busy

                    def __enter__(self):
                        try:
                            return self._cm.__enter__()
                        except snapshot_store.StoreBusy:
                            self._on_busy()
                            raise

                    def __exit__(self, *exc):
                        return self._cm.__exit__(*exc)

                import time
                real_monotonic = time.monotonic
                frozen_at = [None]
                worker_time = types.SimpleNamespace(
                    monotonic=lambda: real_monotonic() if frozen_at[0] is None else frozen_at[0],
                )

                def on_gc_busy():
                    if lock_state["fd"] is not None:
                        cleanup_busy_attempts[0] += 1
                        if (mode == "queued_ingestion_proceeds_during_cleanup_backoff"
                                and cleanup_busy_attempts[0] > snapshot_worker.BUSY_RETRIES
                                and frozen_at[0] is None):
                            # Freeze only the worker's monotonic clock on backoff entry so the 60 s retry timer
                            # can never satisfy the CAP_S wait; only the ingestion wake under test can.
                            frozen_at[0] = real_monotonic()
                        # Strictly beyond initial _maintain + (BUSY_RETRIES + 1) cleanup attempts.
                        if cleanup_busy_attempts[0] > snapshot_worker.BUSY_RETRIES + 2:
                            past_cleanup_budget.set()

                def count_busy_gc(store_self, timeout=30):
                    return _TrackingCM(orig_writer(store_self, timeout=timeout), on_busy=on_gc_busy)

                def spy_enforce(*args, **kwargs):
                    enforce_calls[0] += 1
                    return orig_enforce(*args, **kwargs)

                def spy_ingest(*args, **kwargs):
                    post_release_order.append("ingest")
                    return orig_ingest(*args, **kwargs)

                def spy_gc(writer_self):
                    post_release_order.append("gc")
                    return orig_gc(writer_self)

                worker = snapshot_worker.SnapshotWorker(root, compress=False)
                defer_delay = 60.0 if mode == "queued_ingestion_proceeds_during_cleanup_backoff" else 0.02
                patches = [
                    patch.object(snapshot_maintenance, "drop_orphan_manifests", drop_then_hold_store_lock),
                    patch.object(snapshot_store.SnapshotStore, "writer", count_busy_gc),
                    patch.object(snapshot_worker, "enforce_retention", spy_enforce),
                    patch.object(snapshot_worker, "ingest_snapshot", spy_ingest),
                    patch.object(snapshot_store_writer.StoreWriter, "collect_garbage", spy_gc),
                    patch.object(snapshot_maintenance, "STORE_LOCK_WAIT_FOR_GC", 0.01),
                    patch.object(snapshot_worker, "BUSY_RETRY_DELAY", 0.01),
                ]
                if mode == "queued_ingestion_proceeds_during_cleanup_backoff":
                    patches.append(patch.object(snapshot_worker, "time", worker_time))
                if hasattr(snapshot_worker, "CLEANUP_DEFER_DELAY"):
                    patches.append(patch.object(snapshot_worker, "CLEANUP_DEFER_DELAY", defer_delay))
                if hasattr(snapshot_worker, "CLEANUP_MAX_DEFER_DELAY"):
                    patches.append(patch.object(snapshot_worker, "CLEANUP_MAX_DEFER_DELAY", max(defer_delay, 0.04)))

                r3 = None
                with ExitStack() as stack:
                    for p in patches:
                        stack.enter_context(p)
                    try:
                        worker.start()
                        worker.submit_maintenance({"max_count": 0, "max_bytes": 0}, (), 0)
                        if mode == "idle_reclaims_past_budget_without_new_maintenance":
                            self.assertTrue(past_cleanup_budget.wait(host_waits.CAP_S),
                                            f"deferred cleanup must stay eligible past {snapshot_worker.BUSY_RETRIES + 2} "
                                            f"busy attempts (saw {cleanup_busy_attempts[0]})")
                        else:
                            # Wait until cleanup is actually parked in its 60s backoff window (past BUSY_RETRIES).
                            def cleanup_backed_off():
                                with worker._condition:
                                    return (bool(getattr(worker, "_cleanup_deferred", False))
                                            and getattr(worker, "_cleanup_attempts", 0) > snapshot_worker.BUSY_RETRIES)
                            host_waits.until(
                                cleanup_backed_off,
                                what="cleanup entering non-blocking backoff past initial retries on contention",
                            )
                            with worker._condition:
                                self.assertIsNotNone(frozen_at[0])
                                self.assertGreater(worker._cleanup_retry_at, frozen_at[0])
                        self.assertTrue(dead_pack.exists(), "dead pack still present while second instance holds store.lock")

                        if lock_state["release"] is not None:
                            lock_state["release"]()
                            os.close(lock_state["fd"])
                            lock_state["fd"] = None
                            lock_state["release"] = None

                        if mode == "queued_ingestion_proceeds_during_cleanup_backoff":
                            r3 = self._make_snapshot(cp_store, p3)
                            worker.submit_ingest(cp_store.session_id, r3["id"])
                            host_waits.until(
                                lambda: (cp_store.load(r3["id"]).get("storage") == "store" and not dead_pack.exists()),
                                what="queued ingestion proceeding ahead of 60s cleanup backoff and reclaiming pack",
                            )
                            self.assertEqual(post_release_order[:2], ["ingest", "gc"],
                                             "queued ingestion must run ahead of deferred cleanup")
                        else:
                            host_waits.until(
                                lambda: not dead_pack.exists(),
                                what="deferred cleanup reclaiming dead pack after store.lock release",
                            )
                    finally:
                        frozen_at[0] = None
                        if lock_state["release"] is not None:
                            lock_state["release"]()
                            os.close(lock_state["fd"])
                        worker.stop()

                self.assertEqual(enforce_calls[0], 1, "deferred cleanup must never re-run retention")
                self.assertFalse(dead_pack.exists())
                checks = ((r2, p2), (r3, p3)) if r3 is not None else ((r2, p2),)
                for rec_ok, expected in checks:
                    _, copy_path = cp_store.recovery_copy(rec_ok["id"])
                    try:
                        self.assertEqual(copy_path.read_bytes(), expected)
                    finally:
                        copy_path.unlink()

    def test_cpp_track3_and_track4_wiring_invariants(self):
        wm_wake = (ROOT / "source/blender/windowmanager/intern/wm_angelo_wake.cc").read_text(encoding="utf-8")
        cocoa = (ROOT / "intern/ghost/intern/GHOST_SystemCocoa.mm").read_text(encoding="utf-8")
        bpy_wake = (ROOT / "source/blender/python/intern/bpy_angelo_wake.cc").read_text(encoding="utf-8")
        bpy_cp = (ROOT / "source/blender/python/intern/bpy_angelo_checkpoint.cc").read_text(encoding="utf-8")
        meta = (ROOT / "source/blender/blenloader/intern/metadata_scan.cc").read_text(encoding="utf-8")
        mathutils = (ROOT / "source/blender/python/mathutils/mathutils_bvhtree.cc").read_text(encoding="utf-8")
        kdop = (ROOT / "source/blender/blenlib/intern/BLI_kdopbvh.cc").read_text(encoding="utf-8")
        sculpt = (ROOT / "source/blender/blenkernel/intern/angelo_sculpt.cc").read_text(encoding="utf-8")

        self.assertIn("state->waitable_timer", wm_wake)
        self.assertIn("WM_angelo_active_work_begin", wm_wake)
        self.assertIn("WM_angelo_active_work_end", wm_wake)
        self.assertIn("GHOST_Cocoa_angelo_active_work_begin", cocoa)
        self.assertIn("NSActivityLatencyCritical", cocoa)
        self.assertIn('"_angelo_wake_activity"', bpy_wake)
        self.assertIn('"_segment_blend_file"', bpy_cp)
        # AUD-W4-04: the segmentation reads a duplicate made after the check, and asks ``cancelled()`` as it reads.
        self.assertIn('PyArg_ParseTuple(args, "iL|O", &fd, &expected_size, &cancelled)', bpy_cp)
        self.assertLess(bpy_cp.index("!BLI_file_descriptor_is_open(fd)) {\n    PyErr_SetString(\n        PyExc_ValueError, \"A valid open"),
                        bpy_cp.index("reinterpret_cast<HANDLE>(_get_osfhandle(fd)),"))
        # The duplicate is inherited by no program started meanwhile, made so in one step on each system.
        self.assertIn("const int own = fcntl(fd, F_DUPFD_CLOEXEC, 0);", bpy_cp)
        self.assertIn("                       FALSE,\n                       DUPLICATE_SAME_ACCESS))", bpy_cp)
        self.assertIn("segment_blend_fd(owned.descriptor, int64_t(expected_size), result, stop);", bpy_cp)
        self.assertIn("catch (const std::bad_alloc &) {\n    return PyErr_NoMemory();", bpy_cp)
        self.assertIn("if (stop_ && unchecked_ >= STOP_CHECK_BYTES) {", bpy_cp)
        self.assertIn("SINGLE_PASS_BUFFER_CAP", meta)
        self.assertIn("BLI_bvhtree_prepare_aabb_leafs", mathutils)
        self.assertIn("threading::parallel_reduce", kdop)
        self.assertIn("raycast_leaf_mini_bvh", sculpt)
        self.assertIn("t.order_idx < best_order", sculpt)


if __name__ == "__main__":
    unittest.main()
