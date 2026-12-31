# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for publication."""

import suite_isolation  # noqa: F401

import bpy
from pathlib import Path


def verify_publication(_mock_patch, td):
    # Round 5 P0/P1: missing staged tmp reports airflow_cache_published=False AND Save As rollback restores ALL 3 props!
    from types import SimpleNamespace as _SNS
    from angelo_agent import v300_commit_hooks
    from angelo_agent.studios.airflow import ops as _air_ops
    from angelo_agent.studios.airflow.cache import AirflowCacheError
    from angelo_agent.studios.airflow.spec import AIRFLOW_CACHE_PROP
    scn_rb = bpy.data.scenes.new("AirSaveAsRollback")
    try:
        scn_rb[AIRFLOW_CACHE_PROP] = str(Path(td) / "sceneA.agaf")
        scn_rb["angelo_airflow_cache_doc"] = "/tmp/docA/A.blend"
        scn_rb["angelo_airflow_scene_uid"] = "uid-A"
        st1 = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(Path(td) / "missing.agaf.tmp")}}]},
            originals={}, context=_SNS(aliases={}),
        )
        missing_raised = False
        try:
            v300_commit_hooks.apply(st1, scn_rb, undo_journal=[])
        except AirflowCacheError:
            missing_raised = True
        assert missing_raised, "Missing staged AGAF temp file MUST raise AirflowCacheError loudly (no silent skip)!"
        tmp_b = Path(td) / "real_b.agaf.tmp"
        tmp_b.write_bytes(b"AGAF0001TEST_DATA")
        st2 = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(tmp_b)}}]},
            originals={}, context=_SNS(aliases={}),
        )
        j_rb = []
        with _mock_patch.object(_air_ops, "_current_doc_path", return_value="/tmp/docB/B.blend"):
            r2_rb = v300_commit_hooks.apply(st2, scn_rb, undo_journal=j_rb)
            assert r2_rb["v300_multiphysics_commits"][0]["airflow_cache_published"] is True
            pub_b = Path(str(scn_rb[AIRFLOW_CACHE_PROP]))
            assert pub_b.is_file() and str(scn_rb["angelo_airflow_cache_doc"]) == "/tmp/docB/B.blend"
            for fn in reversed(j_rb):
                fn()
            assert str(scn_rb[AIRFLOW_CACHE_PROP]) == str(Path(td) / "sceneA.agaf")
            assert str(scn_rb["angelo_airflow_cache_doc"]) == "/tmp/docA/A.blend"
            assert str(scn_rb["angelo_airflow_scene_uid"]) == "uid-A"
            assert not pub_b.exists()
            next_b = _air_ops._resolve_cache_path(scn_rb, None, staged=False)
            assert str(next_b) != str(Path(td) / "sceneA.agaf"), "Save As rollback corrupted doc ownership!"
        # R6-08: cross-volume copy disk-full & metadata-write failure MUST keep previous cache intact!
        old_dst = Path(td) / "existing_cache.agaf"
        old_dst.write_bytes(b"AGAF0001oldcache")
        tmp_c = Path(td) / "new_c.agaf.tmp"
        tmp_c.write_bytes(b"AGAF0001newcache_data")
        # Astra P0-05: existing non-AGAF destination MUST be refused without clobbering!
        non_agaf_dst = Path(td) / "user_data.bin"
        non_agaf_dst.write_bytes(b"USER_IMPORTANT_FILE")
        st_bad_dst = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(tmp_c), "explicit_path": str(non_agaf_dst)}}]},
            originals={}, context=_SNS(aliases={}),
        )
        bad_dst_refused = False
        try:
            v300_commit_hooks.apply(st_bad_dst, scn_rb, undo_journal=[])
        except Exception:
            bad_dst_refused = True
        assert bad_dst_refused and non_agaf_dst.read_bytes() == b"USER_IMPORTANT_FILE", "Non-AGAF destination must be refused!"
        st3 = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(tmp_c), "explicit_path": str(old_dst)}}]},
            originals={}, context=_SNS(aliases={}),
        )
        disk_full_raised = False
        try:
            import os as _os_m, shutil as _shutil_m
            with _mock_patch.object(_os_m, "replace", side_effect=OSError("EXDEV")), \
                 _mock_patch.object(_shutil_m, "copyfile", side_effect=OSError("ENOSPC")):
                v300_commit_hooks.apply(st3, scn_rb, undo_journal=[])
        except OSError:
            disk_full_raised = True
        assert disk_full_raised and old_dst.read_bytes() == b"AGAF0001oldcache"
        meta_fail_raised = False
        try:
            with _mock_patch.object(_air_ops, "record_scene_cache_path", side_effect=RuntimeError("meta write fail")):
                v300_commit_hooks.apply(st3, scn_rb, undo_journal=[])
        except RuntimeError:
            meta_fail_raised = True
        assert meta_fail_raised and old_dst.read_bytes() == b"AGAF0001oldcache"
        # R6-08: metadata failure + ENOSPC during write_bytes STILL restores b"AGAF0001oldcache" via hardlink AND restores scene meta!
        scn_rb["angelo_airflow_cache_doc"] = "/tmp/docA/A.blend"
        tmp_d = Path(td) / "new_d.agaf.tmp"
        tmp_d.write_bytes(b"AGAF0001newcache_d")
        st4 = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(tmp_d), "explicit_path": str(old_dst)}}]},
            originals={}, context=_SNS(aliases={}),
        )
        meta_enospc_raised = False
        try:
            with _mock_patch.object(_air_ops, "record_scene_cache_path", side_effect=RuntimeError("meta fail")), \
                 _mock_patch.object(Path, "write_bytes", side_effect=OSError("ENOSPC")):
                v300_commit_hooks.apply(st4, scn_rb, undo_journal=[])
        except RuntimeError:
            meta_enospc_raised = True
        assert meta_enospc_raised and old_dst.read_bytes() == b"AGAF0001oldcache"
        assert str(scn_rb["angelo_airflow_cache_doc"]) == "/tmp/docA/A.blend"
        # R6-08: Undo with ENOSPC on write_bytes MUST NOT truncate dst AND MUST still restore scene meta!
        tmp_e = Path(td) / "new_e.agaf.tmp"
        tmp_e.write_bytes(b"AGAF0001newcache_e")
        st5 = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(tmp_e), "explicit_path": str(old_dst)}}]},
            originals={}, context=_SNS(aliases={}),
        )
        j_enospc = []
        with _mock_patch.object(_air_ops, "_current_doc_path", return_value="/tmp/docB/B.blend"):
            v300_commit_hooks.apply(st5, scn_rb, undo_journal=j_enospc)
        assert old_dst.read_bytes() == b"AGAF0001newcache_e" and str(scn_rb["angelo_airflow_cache_doc"]) == "/tmp/docB/B.blend"
        with _mock_patch.object(Path, "write_bytes", side_effect=OSError("ENOSPC")):
            for fn in reversed(j_enospc):
                fn()
        assert old_dst.read_bytes() == b"AGAF0001oldcache", "Undo must atomically restore even small caches on ENOSPC"
        assert str(scn_rb["angelo_airflow_cache_doc"]) == "/tmp/docA/A.blend", "Undo ENOSPC must STILL restore scene metadata!"
        # Round 8 P1-06: os.link raises ENOTSUP + metadata failure + write_bytes ENOSPC STILL restores oldcache via same-dir rename!
        old_dst.write_bytes(b"AGAF0001oldcache")
        scn_rb["angelo_airflow_cache_doc"] = "/tmp/docA/A.blend"
        tmp_f = Path(td) / "new_f.agaf.tmp"
        tmp_f.write_bytes(b"AGAF0001newcache_f")
        st6 = _SNS(
            extras={"v300_multiphysics_commits": [{"airflow_cache_stage": {"tmp_path": str(tmp_f), "explicit_path": str(old_dst)}}]},
            originals={}, context=_SNS(aliases={}),
        )
        enotsup_raised = False
        try:
            with _mock_patch.object(_os_m, "link", side_effect=OSError("ENOTSUP")), \
                 _mock_patch.object(_air_ops, "record_scene_cache_path", side_effect=RuntimeError("meta fail")), \
                 _mock_patch.object(Path, "write_bytes", side_effect=OSError("ENOSPC")):
                v300_commit_hooks.apply(st6, scn_rb, undo_journal=[])
        except RuntimeError:
            enotsup_raised = True
        assert enotsup_raised and old_dst.read_bytes() == b"AGAF0001oldcache", "ENOTSUP+meta-fail+ENOSPC must still restore oldcache!"
        assert str(scn_rb["angelo_airflow_cache_doc"]) == "/tmp/docA/A.blend"
    finally:
        bpy.data.scenes.remove(scn_rb)
