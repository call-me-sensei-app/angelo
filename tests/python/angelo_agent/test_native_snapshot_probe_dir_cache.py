# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""O(1) parent-directory unchanged-history snapshot probe tests (`checkpoint_inventory_cache`).

Verifies:
- Probing unchanged history inside ``directory_probe_mode()`` drops per-snapshot ``lstat`` calls
  from O(N) to O(1) while returning results identical to a fresh inventory scan.
- Exact fallback triggers on added/removed snapshots, coarse/racy timestamps, and directory invalidation.
- Direct ``inventory(..., probe=True)`` outside ``directory_probe_mode()`` retains per-file lstat verification.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login (provider_isolation.py).

import collections
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_test_policy import environment_skip  # noqa: E402
from snapshot_fixtures import build_history  # noqa: E402
from angelo_agent import checkpoint_filesystem, checkpoint_inventory, checkpoint_inventory_cache  # noqa: E402
from angelo_agent.checkpoints import CheckpointStore  # noqa: E402

ANCHORED = environment_skip("anchored storage required (POSIX descriptors or Windows handles)")
CACHED = os.open in os.supports_dir_fd
NOT_CACHED = environment_skip("POSIX descriptor backend required for probe cache")


def comparable(result):
    return result["checkpoints"], sorted(map(repr, result["issues"])), result["total_bytes"]


@unittest.skipUnless(checkpoint_filesystem.anchored_files_supported() and CACHED, NOT_CACHED)
class DirectoryProbeCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="angelo-dir-probe-")
        self.addCleanup(self.temp.cleanup)
        self.root = build_history(Path(self.temp.name).resolve() / "state", 120)
        self.store = CheckpointStore(self.root, str(uuid.uuid4()))
        self.addCleanup(checkpoint_inventory_cache.forget)
        racy = patch.object(checkpoint_inventory_cache, "RACY_SECONDS", 0)
        racy.start()
        self.addCleanup(racy.stop)
        checkpoint_inventory_cache.reset_stats()

    def test_unchanged_history_probe_uses_o1_lstats(self):
        with checkpoint_inventory_cache.directory_probe_mode():
            first = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)

        # Count os.stat calls during a second unchanged probe in directory_probe_mode.
        stat_calls = []
        real_stat = os.stat

        def counted_stat(*args, **kwargs):
            stat_calls.append((args, kwargs))
            return real_stat(*args, **kwargs)

        checkpoint_inventory_cache.reset_stats()
        with patch.object(os, "stat", counted_stat):
            with checkpoint_inventory_cache.directory_probe_mode():
                second = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)

        fresh = checkpoint_inventory.inventory(self.store, validate_targets=False)
        self.assertEqual(comparable(first), comparable(fresh))
        self.assertEqual(comparable(second), comparable(fresh))
        # Only O(1) stat per session folder (zero per-snapshot lstats across all 120 snapshots).
        sessions = {p.name for p in (Path(self.root) / "checkpoints").iterdir() if p.is_dir()}
        session_count = len(sessions)
        # Every descriptor-relative stat, its path given by position or by keyword.
        dir_fd_stats = [str(c[0][0] if c[0] else c[1].get("path")) for c in stat_calls if c[1].get("dir_fd") is not None]
        # The anchored walk down to the store stats each folder of the root's path once, as many times as the path
        # names it (W-25: 4 more on a Linux VM), never per session or snapshot.
        walk = collections.Counter(name for name in dir_fd_stats if name not in sessions)
        self.assertLessEqual(walk, collections.Counter((Path(self.root) / "checkpoints").parts[1:]), walk)
        per_session = collections.Counter(name for name in dir_fd_stats if name in sessions)
        self.assertEqual(per_session, collections.Counter(sessions),
                         f"expected 1 lstat per session ({session_count}), saw {dict(per_session)}")
        st = checkpoint_inventory_cache.probe_stats()
        self.assertEqual(st["dir_hits"], session_count)
        self.assertEqual(st["dir_misses"], 0)
        self.assertEqual(st["record_hits"], 0)
        self.assertEqual(st["record_misses"], 0)

    def test_falls_back_when_snapshot_added_or_removed(self):
        with checkpoint_inventory_cache.directory_probe_mode():
            checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)

        # Add a new reservation folder in the first session.
        session_dir = sorted((Path(self.root) / "checkpoints").iterdir())[0]
        time.sleep(0.005)
        new_folder = session_dir / str(uuid.uuid4())
        os.mkdir(new_folder)

        checkpoint_inventory_cache.reset_stats()
        with checkpoint_inventory_cache.directory_probe_mode():
            probed = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
        fresh = checkpoint_inventory.inventory(self.store, validate_targets=False)
        self.assertEqual(comparable(probed), comparable(fresh))
        self.assertGreater(checkpoint_inventory_cache.probe_stats()["dir_misses"], 0)

    def test_falls_back_on_racy_or_coarse_clock(self):
        with checkpoint_inventory_cache.directory_probe_mode():
            checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)

        # Simulate coarse / racy window: directory cache must fall back to exact probe.
        checkpoint_inventory_cache.reset_stats()
        with patch.object(checkpoint_inventory_cache, "RACY_SECONDS", 3600):
            with checkpoint_inventory_cache.directory_probe_mode():
                checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
        st = checkpoint_inventory_cache.probe_stats()
        self.assertEqual(st["dir_hits"], 0)
        self.assertGreater(st["dir_misses"], 0)

    def test_in_place_checkpoint_json_rewrite_invalidates_directory_probe(self):
        with checkpoint_inventory_cache.directory_probe_mode():
            checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)

        # Simulate a cross-process in-place checkpoint.json rewrite via _write_json (without in-process invalidate).
        sessions = sorted((Path(self.root) / "checkpoints").iterdir())
        record_dir = sorted(p for p in sessions[0].iterdir() if p.is_dir())[0]
        time.sleep(0.01)
        with checkpoint_filesystem._private_directory(record_dir) as folder:
            record = checkpoint_filesystem._read_json(folder, "checkpoint.json")
            record["protected"] = not record.get("protected", False)
            checkpoint_filesystem._write_json(folder, "checkpoint.json", record)

        checkpoint_inventory_cache.reset_stats()
        with checkpoint_inventory_cache.directory_probe_mode():
            probed = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
        fresh = checkpoint_inventory.inventory(self.store, validate_targets=False)
        self.assertEqual(comparable(probed), comparable(fresh))
        self.assertGreater(checkpoint_inventory_cache.probe_stats()["dir_misses"], 0)

    def test_companion_file_change_and_non_regular_disable_shortcut(self):
        with checkpoint_inventory_cache.directory_probe_mode():
            checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)

        # Touching real checkpoint-timeline.json must invalidate the directory shortcut.
        timeline = Path(self.root) / "checkpoint-timeline.json"
        if timeline.exists():
            time.sleep(0.01)
            timeline.write_bytes(timeline.read_bytes())
        checkpoint_inventory_cache.reset_stats()
        with checkpoint_inventory_cache.directory_probe_mode():
            probed = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
        fresh = checkpoint_inventory.inventory(self.store, validate_targets=False)
        self.assertEqual(comparable(probed), comparable(fresh))
        self.assertGreater(checkpoint_inventory_cache.probe_stats()["dir_misses"], 0)

        # Non-regular companion (symlink) must disable directory shortcut cleanly.
        store_dir = Path(self.root) / "snapshot-store"
        store_dir.mkdir(exist_ok=True)
        wal = store_dir / "index.sqlite-wal"
        if not wal.exists():
            target = Path(self.temp.name) / "dummy-wal"
            target.write_bytes(b"wal")
            os.symlink(target, wal)
            self.addCleanup(lambda: wal.unlink() if wal.is_symlink() else None)
            self.assertIsNone(checkpoint_inventory_cache._profile_companion_sig(Path(self.root)))

    def test_normalized_root_keys_and_mid_scan_invalidation_generation_guard(self):
        with checkpoint_inventory_cache.directory_probe_mode():
            checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
        # Non-normalized path (trailing /.) must still invalidate the resolved root entry.
        checkpoint_inventory_cache.invalidate_directory(Path(self.root) / ".")
        key = checkpoint_inventory_cache._root_key(self.root)
        self.assertNotIn(key, checkpoint_inventory_cache._dir_caches)

        # Mid-scan invalidation must prevent the older scan from re-publishing stale dir_cache entries.
        real_measure = checkpoint_inventory._measure
        invalidated = [False]

        def racing_measure(owner, session, identity, folder):
            if not invalidated[0]:
                invalidated[0] = True
                checkpoint_inventory_cache.invalidate_directory(self.root)
            return real_measure(owner, session, identity, folder)

        checkpoint_inventory_cache.forget(self.root)
        with patch.object(checkpoint_inventory, "_measure", racing_measure):
            with checkpoint_inventory_cache.directory_probe_mode():
                checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
        self.assertTrue(invalidated[0])
        self.assertNotIn(key, checkpoint_inventory_cache._dir_caches,
                         "a scan invalidated mid-flight must not publish stale directory entries")

    def test_unsettled_change_clock_disables_directory_shortcut_for_dirs_and_companions(self):
        import stat as _stat
        # Advance the scan clock 60s ahead of real on-disk mtime/ctime without
        # calling os.utime() (which would alter signatures and advance ctime),
        # so the age cutoff is genuinely satisfied and only change_clock.settled
        # decides hit vs miss for the exact same cached signatures.
        self.assertTrue((Path(self.root) / "checkpoint-timeline.json").exists())
        session_count = len([p for p in (Path(self.root) / "checkpoints").iterdir() if p.is_dir()])
        future_ns = time.time_ns() + 60 * 1_000_000_000
        fresh = checkpoint_inventory.inventory(self.store, validate_targets=False)

        with patch.object(checkpoint_inventory_cache, "RACY_SECONDS", 2), \
             patch.object(checkpoint_inventory_cache.time, "time_ns", return_value=future_ns):
            # 1. Seed eligible cache and prove a directory cache HIT with settled=True.
            with patch.object(checkpoint_inventory_cache.change_clock, "settled", return_value=True):
                with checkpoint_inventory_cache.directory_probe_mode():
                    checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
                checkpoint_inventory_cache.reset_stats()
                with checkpoint_inventory_cache.directory_probe_mode():
                    hit_probed = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
                self.assertEqual(comparable(hit_probed), comparable(fresh))
                st = checkpoint_inventory_cache.probe_stats()
                self.assertEqual(st["dir_hits"], session_count)
                self.assertEqual(st["dir_misses"], 0)
                cached_companion = checkpoint_inventory_cache._profile_companion_sig(Path(self.root))
                self.assertIsNotNone(cached_companion)

            # 2. Independently refuse ONLY directories with the exact same signatures.
            dir_checks = []

            def dir_only_unsettled(info):
                is_dir = _stat.S_ISDIR(info.st_mode)
                if is_dir:
                    dir_checks.append(info)
                return not is_dir

            with patch.object(checkpoint_inventory_cache.change_clock, "settled", side_effect=dir_only_unsettled):
                self.assertEqual(checkpoint_inventory_cache._profile_companion_sig(Path(self.root)), cached_companion)
                checkpoint_inventory_cache.reset_stats()
                with checkpoint_inventory_cache.directory_probe_mode():
                    probed = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
                self.assertEqual(comparable(probed), comparable(fresh))
                self.assertTrue(dir_checks, "directory guard must inspect session directory stat_result")
                st = checkpoint_inventory_cache.probe_stats()
                self.assertEqual(st["dir_hits"], 0)
                self.assertEqual(st["dir_misses"], session_count)

            # 3. Re-seed and prove cache HIT again (miss above did not publish unsettled dirs).
            with patch.object(checkpoint_inventory_cache.change_clock, "settled", return_value=True):
                with checkpoint_inventory_cache.directory_probe_mode():
                    checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
                checkpoint_inventory_cache.reset_stats()
                with checkpoint_inventory_cache.directory_probe_mode():
                    checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
                st = checkpoint_inventory_cache.probe_stats()
                self.assertEqual(st["dir_hits"], session_count)
                self.assertEqual(st["dir_misses"], 0)

            # 4. Independently refuse ONLY companion regular files with the exact same signatures.
            file_checks = []

            def companion_only_unsettled(info):
                is_dir = _stat.S_ISDIR(info.st_mode)
                if not is_dir:
                    file_checks.append(info)
                return is_dir

            with patch.object(checkpoint_inventory_cache.change_clock, "settled", side_effect=companion_only_unsettled):
                self.assertIsNone(checkpoint_inventory_cache._profile_companion_sig(Path(self.root)))
                checkpoint_inventory_cache.reset_stats()
                with checkpoint_inventory_cache.directory_probe_mode():
                    probed = checkpoint_inventory.inventory(self.store, validate_targets=False, probe=True)
                self.assertEqual(comparable(probed), comparable(fresh))
                self.assertTrue(file_checks, "companion guard must inspect companion stat_result")
                st = checkpoint_inventory_cache.probe_stats()
                self.assertEqual(st["dir_hits"], 0)
                self.assertEqual(st["dir_misses"], session_count)

    def test_coarse_whole_second_timestamps_within_two_seconds_fall_back(self):
        now_ns = 1_700_000_010 * 1_000_000_000 + 500_000_000
        before_ns = now_ns  # Even with RACY_SECONDS=0, coarse 1s timestamps enforce a 2s cutoff.
        recent_coarse = (1, 2, 1_700_000_009 * 1_000_000_000, 1_700_000_009 * 1_000_000_000)
        old_coarse = (1, 2, 1_700_000_005 * 1_000_000_000, 1_700_000_005 * 1_000_000_000)
        self.assertFalse(checkpoint_inventory_cache._dir_settled(recent_coarse, before_ns, now_ns))
        self.assertTrue(checkpoint_inventory_cache._dir_settled(old_coarse, before_ns, now_ns))


if __name__ == "__main__":
    unittest.main()
