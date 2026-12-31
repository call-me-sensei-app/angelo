# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for rollback."""

import suite_isolation  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path
from v410_host_fixture import ADDON_PARENT, CacheObject


class TestRollbackRegressions(unittest.TestCase):
    def test_reaudit6_all_p1_p2_regressions_host(self):
        import importlib
        import sys as _sys
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch
        from angelo_agent.studios.sim_pipeline.executor_helpers import _resolve_seam_verts_from_pattern
        from angelo_agent.studios.sim_pipeline import executor_rollback as rb_mod
        from angelo_agent.studios.sim_pipeline.ir import sync_ir_from_scene
        from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op, sync_ir_airflow_to_scene

        class _FakeSc(dict):
            objects = []

        # 1. Neon P1-01 / Astra P2-05: v27_physics_ui / airflow ui_helpers imports json AND excludes disconnected/muted scene nozzles!
        v27_src = (
            (ADDON_PARENT / "angelo_agent" / "v27_physics_ui.py").read_text(encoding="utf-8")
            + "\n"
            + (ADDON_PARENT / "angelo_agent" / "studios" / "airflow" / "ui_helpers.py").read_text(encoding="utf-8")
        )
        self.assertIn("\nimport json\n", v27_src)
        self.assertIn('nd.get("muted")', v27_src)
        with patch.dict(_sys.modules, {"bmesh": _SNS()}):
            backup_mod = importlib.import_module("angelo_agent.studios.ipc_refine.backup")
            restore_angelo_props = backup_mod.restore_angelo_props

        # 2. Neon P1-03 / Astra P1-02 & P2-04: Save As foreign cache purge covers missing prev_blob, stale NodeTree, & preserves new explicit path!
        sc_np = _FakeSc(
            angelo_airflow_cache_doc="/A.blend", angelo_airflow_cache_v1="/A.agaf",
            angelo_sim_pipeline_v1=json.dumps({
                "schema_version": 1, "graph_id": "np", "revision": 1,
                "nodes": [
                    {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                    {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/A.agaf"}},
                ],
                "links": [{"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
            }),
        )
        handle_sim_pipeline_op(_SNS(scene=sc_np, track_id=None, extras={}), {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"solve_ipc": {"frames": 8}}}}})
        self.assertIsNone(json.loads(sc_np["angelo_airflow_recipe_v1"])["airflow"].get("cache_path"))
        # Stale open NodeTree re-submitting /A.agaf AFTER doc_path was rewritten to cur_doc MUST STILL purge /A.agaf!
        stale_ir = json.loads(sc_np["angelo_sim_pipeline_v1"])
        stale_ir["nodes"][1]["params"]["cache_path"] = "/A.agaf"
        sync_ir_airflow_to_scene(sc_np, stale_ir)
        self.assertIsNone(json.loads(sc_np["angelo_airflow_recipe_v1"])["airflow"].get("cache_path"))
        # docA had cache_path=None -> Save As docB -> explicit patch /work/B.agaf MUST be preserved!
        sc_nb = _FakeSc(
            angelo_airflow_recipe_v1=json.dumps({"doc_path": "/A.blend", "airflow": {"enabled": True, "cache_path": None}}),
            angelo_airflow_cache_doc="/A.blend",
            angelo_sim_pipeline_v1=json.dumps({
                "schema_version": 1, "graph_id": "nb", "revision": 1,
                "nodes": [
                    {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                    {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": ""}},
                ],
                "links": [{"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
            }),
        )
        handle_sim_pipeline_op(_SNS(scene=sc_nb, track_id=None, extras={}), {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"air_domain": {"cache_path": "/work/B.agaf"}}}}})
        self.assertEqual(json.loads(sc_nb["angelo_airflow_recipe_v1"])["airflow"].get("cache_path"), "/work/B.agaf")

        # 3. Astra P2-06: Position-only nozzle with empty params.id never duplicates across repeated syncs!
        sc_pos = _FakeSc(angelo_sim_pipeline_v1=json.dumps({
            "schema_version": 1, "graph_id": "pos_nz", "revision": 1,
            "nodes": [
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True}},
                {"id": "fan_pos", "type": "AIR_NOZZLE", "params": {"position": [1.0, 2.0, 3.0], "speed_mps": 6.0}},
            ],
            "links": [
                {"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                {"from_node": "fan_pos", "from_socket": "field", "to_node": "air_domain", "to_socket": "nozzles"},
            ],
        }))
        for _ in range(3):
            ir_p = json.loads(sc_pos["angelo_sim_pipeline_v1"])
            sync_ir_airflow_to_scene(sc_pos, ir_p)
            sc_pos["angelo_sim_pipeline_v1"] = json.dumps(sync_ir_from_scene(sc_pos))
        pos_nzs = [n for n in json.loads(sc_pos["angelo_sim_pipeline_v1"])["nodes"] if n["type"] == "AIR_NOZZLE"]
        self.assertEqual(len(pos_nzs), 1, f"Position-only nozzle duplicated: {pos_nzs}")

        # 4. Astra P2-09: _resolve_seam_verts_from_pattern accepts dict stitches {"a": 0, "b": 3}!
        class _FM_Dict(dict): pass
        fake_me = _FM_Dict(angelo_garment_pattern=json.dumps({
            "sim_stitches": [{"a": 0, "b": 3}, {"a": 1, "b": 4}],
            "stitch_seam_ids": ["s0", "s0"],
        }))
        self.assertEqual(_resolve_seam_verts_from_pattern(fake_me, "s0"), ([0, 1, 3, 4], [0, 1], [3, 4]))

        # 5. Neon P1-02 / Astra P1-01 & P1-03: External CLOTH rollback preserves shared blendcache AND cur_pc2=None still restores pre_default_pc2!
        with tempfile.TemporaryDirectory() as td_rb:
            shared_dir = Path(td_rb) / "blendcache_proj"
            ext_dir = Path(td_rb) / "ext_cloth"
            shared_dir.mkdir(); ext_dir.mkdir()
            unrelated_bphys = shared_dir / "other_obj_000001_00.bphys"
            unrelated_bphys.write_bytes(b"KEEP_OTHER_OBJECT_CACHE")
            temp_ext_bphys = ext_dir / "new_000001_00.bphys"
            temp_ext_bphys.write_bytes(b"CLEAN_ME")
            def_pc2_p = Path(td_rb) / "default_g.pc2"
            def_pc2_p.write_bytes(b"OVERWRITTEN_BY_INTERMEDIATE")

            class _FakeModList(list):
                def get(self, nm): return next((m for m in self if m.name == nm), None)
                def remove(self, m): super().remove(m)

            new_cloth_mod = _SNS(name="TempCloth", type="CLOTH", point_cache=_SNS(use_external=True, filepath=str(ext_dir), name="new", index=0))
            fake_obj = CacheObject(name="G", modifiers=_FakeModList([new_cloth_mod]))
            fake_obj.record_attachment(created=True)
            snap_rb = {
                "pc2": None,
                "pre_default_pc2": (str(def_pc2_p.resolve()), str(def_pc2_p), b"FOREIGN_ORIGINAL_PC2"),
                "default_pc2_path": str(def_pc2_p),
                "phys_mods": {},
            }
            with patch.object(rb_mod, "_shared_blendcache_dir", return_value=shared_dir):
                rb_mod._restore_cache_modifiers(fake_obj, snap_rb)
            self.assertTrue(unrelated_bphys.is_file() and unrelated_bphys.read_bytes() == b"KEEP_OTHER_OBJECT_CACHE")
            self.assertFalse(temp_ext_bphys.exists())
            self.assertEqual(def_pc2_p.read_bytes(), b"FOREIGN_ORIGINAL_PC2")

        # 6. Neon bonus asymmetry: snapshot/restore_angelo_props & backup.py handle _angelo_* consistently!
        tgt_p = {"angelo_keep": 9, "_angelo_orig": 4, "artist_key": 3}
        snap_p = backup_mod.snapshot_angelo_props(tgt_p)
        tgt_p["_angelo_temp"] = 1; tgt_p["angelo_keep"] = 2; del tgt_p["_angelo_orig"]
        restore_angelo_props(tgt_p, snap_p)
        self.assertNotIn("_angelo_temp", tgt_p)
        self.assertEqual(tgt_p["_angelo_orig"], 4)
        self.assertEqual(tgt_p["angelo_keep"], 9)
        self.assertEqual(tgt_p["artist_key"], 3)
        self.assertIn('startswith(("angelo_", "_angelo_"))', (ADDON_PARENT / "angelo_agent" / "studios" / "ipc_refine" / "backup.py").read_text(encoding="utf-8"))

    def test_reaudit7_all_p1_p2_regressions_host(self):
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch
        from angelo_agent.studios.sim_pipeline import executor as ex_mod, executor_rollback as rb_mod
        from angelo_agent.studios.sim_pipeline.executor_helpers import split_airflow_cache_cfg
        from angelo_agent.studios.sim_pipeline.ir import sync_ir_from_scene
        from angelo_agent.studios.sim_pipeline.ops import handle_sim_pipeline_op, sync_ir_airflow_to_scene

        class _FakeSc(dict):
            objects = []

        # 1. Astra P1-01 + P2-07: Unreadable shared .bphys & pre-existing unreadable default PC2 are NEVER deleted;
        #    AND newly partially-written default PC2 IS cleaned even when orig_pc2 points elsewhere!
        with tempfile.TemporaryDirectory() as td_r7:
            sh_dir = Path(td_r7) / "blendcache_B"
            sh_dir.mkdir()
            other_bphys = sh_dir / "Other_000002_00.bphys"
            other_bphys.write_bytes(b"OTHER_OBJ_KEEP")
            unreadable_def = Path(td_r7) / "def_unreadable.pc2"
            unreadable_def.write_bytes(b"KEEP_IF_READ_FAILS")
            partial_def = Path(td_r7) / "def_partial.pc2"
            partial_def.write_bytes(b"PARTIAL_TRUNCATED")
            orig_custom_pc2 = Path(td_r7) / "custom_orig.pc2"
            orig_custom_pc2.write_bytes(b"CUSTOM_ORIG")

            class _FModList(list):
                def get(self, nm): return next((m for m in self if m.name == nm), None)
                def remove(self, m): super().remove(m)

            pc_int = _SNS(use_external=False, use_disk_cache=True, use_library_path=True, index=0, filepath="", name="", frame_start=1, frame_end=10)
            mod_int = _SNS(name="Cloth", type="CLOTH", point_cache=pc_int)
            obj_int = _SNS(name="Shirt", modifiers=_FModList([mod_int]))
            # Simulate snapshot where read_bytes failed (bphys={} empty, default_pc2_existed=True, pre_default_pc2=None).
            snap_unreadable = {
                "pc2": None, "pre_default_pc2": None,
                "default_pc2_path": str(unreadable_def), "default_pc2_existed": True,
                "phys_mods": {
                    "Cloth": {
                        "type": "CLOTH", "use_disk_cache": True, "use_external": False,
                        "use_library_path": True, "index": 0, "filepath": "", "cache_name": "",
                        "frame_start": 1, "frame_end": 10, "bphys": {}, "existing_bphys": set(),
                    }
                },
            }
            with patch.object(rb_mod, "_shared_blendcache_dir", return_value=sh_dir):
                rb_mod._restore_cache_modifiers(obj_int, snap_unreadable)
            self.assertTrue(other_bphys.is_file(), "Unrelated Other_000002_00.bphys in shared dir was deleted!")
            self.assertTrue(unreadable_def.is_file(), "Pre-existing default PC2 whose snapshot read failed was deleted!")

            # Interrupted write left partial_def when orig_pc2 pointed to custom_orig.pc2 -> MUST unlink partial_def!
            pc2_mod_c = _SNS(name="Angelo_SimCache", type="MESH_CACHE", cache_format="PC2", filepath=str(orig_custom_pc2))
            from angelo_agent.deformable_pc2 import _OWNER, _owner
            obj_pc2 = CacheObject(name="Shirt2", modifiers=_FModList([pc2_mod_c]))
            pc2_mod_c.filepath = str(partial_def)
            obj_pc2[_OWNER] = _owner(pc2_mod_c)
            snap_partial = {
                "pc2": {"name": "Angelo_SimCache", "type": "MESH_CACHE", "cache_format": "PC2", "filepath": str(orig_custom_pc2), "bytes": b"CUSTOM_ORIG"},
                "pre_default_pc2": None, "default_pc2_path": str(partial_def), "default_pc2_existed": False, "phys_mods": {},
            }
            rb_mod._restore_cache_modifiers(obj_pc2, snap_partial)
            self.assertFalse(partial_def.exists(), "Interrupted partial default PC2 was left behind!")
            self.assertEqual(orig_custom_pc2.read_bytes(), b"CUSTOM_ORIG")
            self.assertEqual(pc2_mod_c.filepath, str(orig_custom_pc2))

        # 2. Astra P1-03 + Neon P2-01 + Astra P2-04 + Astra P2-05:
        #    CONFIGURE preserves purged_foreign_cache_paths & disconnected_nozzle_objects; ALL Flow Views purged; explicit path wins over stale published cache!
        sc_c = _FakeSc(
            angelo_airflow_recipe_v1=json.dumps({
                "doc_path": "/A.blend", "airflow": {"enabled": True, "cache_path": "/work/A.agaf"},
                "disconnected_nozzle_objects": ["JetA"],
            }),
            angelo_airflow_cache_doc="/A.blend", angelo_airflow_cache_v1="/work/A.agaf",
            angelo_sim_pipeline_v1=json.dumps({
                "schema_version": 1, "graph_id": "r7_sa", "revision": 1,
                "nodes": [
                    {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                    {"id": "air_domain", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/work/A.agaf"}},
                    {"id": "fv1", "type": "FLOW_VIEW_OUTPUT", "params": {"cache_path": "/work/A.agaf"}},
                    {"id": "fv2", "type": "FLOW_VIEW_OUTPUT", "params": {"cache_path": "/work/A.agaf"}},
                ],
                "links": [
                    {"from_node": "air_domain", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"},
                    {"from_node": "air_domain", "from_socket": "airflow", "to_node": "fv1", "to_socket": "airflow"},
                    {"from_node": "solve_ipc", "from_socket": "result", "to_node": "fv2", "to_socket": "result"},
                ],
            }),
        )
        handle_sim_pipeline_op(
            _SNS(scene=sc_c, track_id=None, extras={}),
            {"parameters": {"operation": "PATCH_PIPELINE", "pipeline_patch": {"set_params": {"air_domain": {"cache_path": "/work/B.agaf"}}}}},
        )
        # All Flow View nodes (both fv1 and result-only fv2!) must be purged of /work/A.agaf!
        ir_after_p = json.loads(sc_c["angelo_sim_pipeline_v1"])
        for nfv in ir_after_p["nodes"]:
            if nfv["type"] == "FLOW_VIEW_OUTPUT":
                self.assertEqual(nfv["params"]["cache_path"], "")
        blob_cfg = json.loads(sc_c["angelo_airflow_recipe_v1"])
        self.assertTrue(any("/work/A.agaf" in x for x in (blob_cfg.get("purged_foreign_cache_paths") or ())))
        self.assertIn("JetA", blob_cfg.get("disconnected_nozzle_objects") or ())
        # Stale open NodeTree re-submitting /work/A.agaf MUST STILL be purged!
        stale_ir_c = json.loads(sc_c["angelo_sim_pipeline_v1"])
        stale_ir_c["nodes"][1]["params"]["cache_path"] = "/work/A.agaf"
        sync_ir_airflow_to_scene(sc_c, stale_ir_c)
        self.assertIsNone(json.loads(sc_c["angelo_airflow_recipe_v1"])["airflow"].get("cache_path"))
        # Verify CONFIGURE preserves purged_foreign_cache_paths & disconnected_nozzle_objects (also live-tested in Blender L5!).
        air_ops_src = (ADDON_PARENT / "angelo_agent" / "studios" / "airflow" / "ops.py").read_text(encoding="utf-8")
        self.assertIn("purged_foreign_cache_paths", air_ops_src)
        self.assertIn("disconnected_nozzle_objects", air_ops_src)
        # Astra P2-05: Same-doc sync prefers explicit patched cache_path over older published angelo_airflow_cache_v1!
        sc_sync_p = _FakeSc(
            angelo_airflow_cache_doc="", angelo_airflow_cache_v1="/work/older_published.agaf",
            angelo_airflow_recipe_v1=json.dumps({"doc_path": "", "airflow": {"enabled": True, "cache_path": "/work/newly_patched.agaf"}}),
        )
        ir_sp = sync_ir_from_scene(sc_sync_p)
        ad_sp = next(n for n in ir_sp["nodes"] if n["id"] == "air_domain")
        self.assertEqual(ad_sp["params"]["cache_path"], "/work/newly_patched.agaf")

        # 3. Astra P1-05: Implicit multi-producer cache paths resolve distinct destinations (even when cache_path is empty)!
        sc_imp = _FakeSc(angelo_airflow_cache_doc="", angelo_airflow_cache_v1="/work/prior.agaf")
        c_g0 = split_airflow_cache_cfg(sc_imp, {"enabled": True}, "g0")["cache_path"]
        c_g1 = split_airflow_cache_cfg(sc_imp, {"enabled": True}, "g1")["cache_path"]
        c_h0 = split_airflow_cache_cfg(sc_imp, {"enabled": True}, "hair0")["cache_path"]
        self.assertEqual(len({c_g0, c_g1, c_h0, "/work/prior.agaf"}), 4)

        # 4. Astra P2-01: _publish_deferred_air refuses missing staged temp file instead of silently succeeding!
        with self.assertRaises(RuntimeError):
            ex_mod._publish_deferred_air([({"tmp_path": "/nonexistent/missing_stage.agaf", "path": "/tmp/dst.agaf"}, sc_imp)], [])

    def test_reaudit8_all_p1_p2_regressions_host(self):
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch
        from angelo_agent.garment_darts import filter_weldable_seam_pairs
        from angelo_agent.studios.sim_pipeline import executor_rollback as rb_mod
        from angelo_agent.studios.sim_pipeline.executor_helpers import resolve_base_airflow_cache_path, split_airflow_cache_cfg
        from angelo_agent.studios.sim_pipeline.ops import sync_ir_airflow_to_scene

        # 1. Astra P1-01: Exact .bphys ownership matching protects Cloth_Alt_* and index-01 files, AND real read_bytes failure preserves existing files!
        with tempfile.TemporaryDirectory() as td_r8:
            sh_dir = Path(td_r8) / "blendcache_proj"
            sh_dir.mkdir()
            f_own_old = sh_dir / "Cloth_000001_00.bphys"; f_own_old.write_bytes(b"OWN1")
            f_alt = sh_dir / "Cloth_Alt_000001_00.bphys"; f_alt.write_bytes(b"ALT_KEEP")
            f_idx1 = sh_dir / "Cloth_000004_01.bphys"; f_idx1.write_bytes(b"IDX1_KEEP")
            f_other = sh_dir / "Other_000001_00.bphys"; f_other.write_bytes(b"OTHER_KEEP")

            class _FModList(list):
                def get(self, nm): return next((m for m in self if m.name == nm), None)
                def remove(self, m): super().remove(m)

            pc = _SNS(use_external=False, use_disk_cache=True, use_library_path=True, is_baked=False, index=0, filepath="", name="Cloth", frame_start=1, frame_end=10)
            obj_c = _SNS(name="Shirt", modifiers=_FModList([_SNS(name="ClothMod", type="CLOTH", point_cache=pc)]))
            real_read = Path.open
            injected_hits = [0]
            def _flaky_read(self_p, *args, **kwargs):
                if self_p.name == "Cloth_000001_00.bphys":
                    injected_hits[0] += 1
                    raise PermissionError("simulated unreadable owned file")
                return real_read(self_p, *args, **kwargs)
            with patch.object(rb_mod, "_shared_blendcache_dir", return_value=sh_dir), \
                 patch.object(Path, "open", _flaky_read), \
                 patch("angelo_agent.deformable_solver_helpers.safe_pc2_filepath", return_value=Path(td_r8) / "Shirt.pc2"):
                with self.assertRaises(PermissionError):
                    rb_mod._snapshot_cache_modifiers(obj_c)
            self.assertEqual(f_own_old.read_bytes(), b"OWN1")
            with patch.object(rb_mod, "_shared_blendcache_dir", return_value=sh_dir), \
                 patch("angelo_agent.deformable_solver_helpers.safe_pc2_filepath", return_value=Path(td_r8) / "Shirt.pc2"):
                snap = rb_mod._snapshot_cache_modifiers(obj_c)
            self.assertGreaterEqual(injected_hits[0], 1, "Unreadable-file injection never triggered!")
            # Create post-snapshot files: own frame 2 (should be removed) + Cloth_Alt & index-01 (MUST survive!).
            f_own_new = sh_dir / "Cloth_000002_00.bphys"; f_own_new.write_bytes(b"OWN2_TEMP")
            f_alt2 = sh_dir / "Cloth_Alt_000002_00.bphys"; f_alt2.write_bytes(b"ALT2_KEEP")
            f_idx1_new = sh_dir / "Cloth_000005_01.bphys"; f_idx1_new.write_bytes(b"IDX1_NEW_KEEP")
            with patch.object(rb_mod, "_shared_blendcache_dir", return_value=sh_dir):
                rb_mod._restore_cache_modifiers(obj_c, snap)
            self.assertTrue(f_own_old.is_file() and f_own_old.read_bytes() == b"OWN1")
            self.assertFalse(f_own_new.exists(), "Own newly created frame was not cleaned")
            self.assertTrue(f_alt.is_file() and f_alt2.is_file(), "Cloth_Alt_* deleted by naive prefix check!")
            self.assertTrue(f_idx1.is_file() and f_idx1_new.is_file(), "Index-01 cache deleted by index-0 rollback!")
            self.assertTrue(f_other.is_file(), "Unreadable Other_* deleted!")

        # 2. Neon P1-01 / Astra P1-05: Anchored base cache path strips chained implicit suffixes (never _g0_g0 or _hair0_hair0!).
        sc_ch = {"angelo_airflow_cache_v1": "/work/base_hair0_g0.agaf"}
        b_p = resolve_base_airflow_cache_path(sc_ch, {"enabled": True})
        self.assertEqual(str(b_p), "/work/base.agaf")
        self.assertEqual(split_airflow_cache_cfg(sc_ch, {"enabled": True}, "g0", base_path=b_p)["cache_path"], "/work/base_g0.agaf")
        self.assertEqual(split_airflow_cache_cfg(sc_ch, {"enabled": True}, "hair0", base_path=b_p)["cache_path"], "/work/base_hair0.agaf")

        # 3. Astra P2-02: Muted/missing AIR_DOMAIN still purges foreign cache_path from result-linked FLOW_VIEW_OUTPUT nodes!
        sc_m = {
            "angelo_airflow_cache_doc": "/docA.blend", "angelo_airflow_cache_v1": "/work/A.agaf",
            "angelo_airflow_recipe_v1": json.dumps({"doc_path": "/docA.blend", "airflow": {"enabled": True, "cache_path": "/work/A.agaf"}}),
        }
        ir_muted = {
            "schema_version": 1, "graph_id": "muted_ad", "revision": 1,
            "nodes": [
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                {"id": "air_domain", "type": "AIR_DOMAIN", "muted": True, "params": {"cache_path": "/work/A.agaf"}},
                {"id": "fv_res", "type": "FLOW_VIEW_OUTPUT", "params": {"cache_path": "/work/A.agaf"}},
            ],
            "links": [{"from_node": "solve_ipc", "from_socket": "result", "to_node": "fv_res", "to_socket": "result"}],
        }
        sync_ir_airflow_to_scene(sc_m, ir_muted)
        ir_m_after = json.loads(sc_m["angelo_sim_pipeline_v1"])
        for nd_m in ir_m_after["nodes"]:
            if nd_m["type"] in ("AIR_DOMAIN", "FLOW_VIEW_OUTPUT"):
                self.assertEqual(nd_m["params"]["cache_path"], "", f"Foreign path survived muted domain on {nd_m}")

        # 4. Astra P1-06: filter_weldable_seam_pairs excludes ZIPPER tailor_seam_records EVEN WITHOUT stitch_kinds!
        weld_p, _ = filter_weldable_seam_pairs({
            "seam_pairs": [[0, 2], [1, 3]],
            "tailor_seam_records": {"z1": {"id": "z1", "seam_kind": "ZIPPER", "pairs": [[0, 2], [1, 3]]}},
        })
        self.assertEqual(weld_p, [], "Active ZIPPER tailor_seam_record was still weldable without stitch_kinds!")

    def test_reaudit9_all_p1_p2_regressions_host(self):
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch
        from angelo_agent.deformable_solver_helpers import safe_pc2_filepath
        from angelo_agent.studios.sim_pipeline import executor_rollback as rb_mod
        from angelo_agent.studios.sim_pipeline.ir import sync_ir_from_scene
        from angelo_agent.studios.sim_pipeline.ops import sync_ir_airflow_to_scene

        # 1. Astra P1-02: Shared external directory rollback NEVER overwrites or deletes unrelated Cloth_Alt / index-01 files!
        with tempfile.TemporaryDirectory() as td_ext:
            ext_d = Path(td_ext) / "shared_ext"
            ext_d.mkdir()
            f_own = ext_d / "Cloth_000001_00.bphys"; f_own.write_bytes(b"OWN_V1")
            f_alt = ext_d / "Cloth_Alt_000001_00.bphys"; f_alt.write_bytes(b"ALT_V1")
            class _FML(list):
                def get(self, nm): return next((m for m in self if m.name == nm), None)
                def remove(self, m): super().remove(m)
            pc_e = _SNS(use_external=True, use_disk_cache=True, use_library_path=True, is_baked=True, index=0, filepath=str(ext_d), name="Cloth", frame_start=1, frame_end=10)
            obj_e = _SNS(name="ShirtExt", modifiers=_FML([_SNS(name="ClothMod", type="CLOTH", point_cache=pc_e)]))
            with patch("angelo_agent.deformable_solver_helpers.safe_pc2_filepath", return_value=Path(td_ext) / "ShirtExt.pc2"):
                snap_e = rb_mod._snapshot_cache_modifiers(obj_e)
            # Independently update Cloth_Alt and create Cloth_Alt_000002_00 + Cloth_000005_01 + own Cloth_000002_00!
            f_alt.write_bytes(b"ALT_V2_UPDATED")
            f_alt2 = ext_d / "Cloth_Alt_000002_00.bphys"; f_alt2.write_bytes(b"ALT_NEW")
            f_idx1 = ext_d / "Cloth_000005_01.bphys"; f_idx1.write_bytes(b"IDX1_NEW")
            f_own2 = ext_d / "Cloth_000002_00.bphys"; f_own2.write_bytes(b"OWN_TEMP")
            rb_mod._restore_cache_modifiers(obj_e, snap_e)
            self.assertEqual(f_own.read_bytes(), b"OWN_V1")
            self.assertFalse(f_own2.exists())
            self.assertEqual(f_alt.read_bytes(), b"ALT_V2_UPDATED", "External rollback clobbered neighbor Cloth_Alt!")
            self.assertTrue(f_alt2.is_file() and f_idx1.is_file(), "External rollback deleted unrelated neighbor files!")

        # 2. Astra P1-04: sync_ir_from_scene NEVER promotes published _hair0 cache into AIR_DOMAIN explicit cache_path!
        sc_sy = {
            "angelo_airflow_cache_doc": "", "angelo_airflow_cache_v1": "/work/base_hair0.agaf",
            "angelo_airflow_recipe_v1": json.dumps({"doc_path": "", "airflow": {"enabled": True, "cache_path": None}}),
        }
        ir_sy = sync_ir_from_scene(sc_sy)
        ad_sy = next(n for n in ir_sy["nodes"] if n["id"] == "air_domain")
        fv_sy = next(n for n in ir_sy["nodes"] if n["id"] == "flow_view")
        self.assertEqual(ad_sy["params"]["cache_path"], "", f"sync_ir_from_scene promoted published hair path into air_domain: {ad_sy}")
        self.assertEqual(fv_sy["params"]["cache_path"], "/work/base_hair0.agaf")

        # 3. Astra P1-05: Distinct object names 'Silk A' vs 'Silk_A' and non-ASCII names NEVER collide in safe_pc2_filepath!
        with tempfile.TemporaryDirectory() as td_pc2:
            p_sp = safe_pc2_filepath(td_pc2, "Silk A")
            p_us = safe_pc2_filepath(td_pc2, "Silk_A")
            p_ja = safe_pc2_filepath(td_pc2, "着物A")
            p_jb = safe_pc2_filepath(td_pc2, "着物B")
            self.assertEqual(len({p_sp, p_us, p_ja, p_jb}), 4, f"PC2 collision: {p_sp}, {p_us}, {p_ja}, {p_jb}")

        # 4. Astra P2-06: Muted sibling AIR_DOMAIN alongside active AIR_DOMAIN ALSO has foreign cache_path purged!
        sc_ms = {
            "angelo_airflow_cache_doc": "/docA.blend", "angelo_airflow_cache_v1": "/work/A.agaf",
            "angelo_airflow_recipe_v1": json.dumps({"doc_path": "/docA.blend", "airflow": {"enabled": True, "cache_path": "/work/A.agaf"}}),
        }
        ir_ms = {
            "schema_version": 1, "graph_id": "ms", "revision": 1,
            "nodes": [
                {"id": "solve_ipc", "type": "COUPLED_IPC_SOLVE"},
                {"id": "air_active", "type": "AIR_DOMAIN", "params": {"enabled": True, "cache_path": "/work/B.agaf"}},
                {"id": "air_muted", "type": "AIR_DOMAIN", "muted": True, "params": {"enabled": True, "cache_path": "/work/A.agaf"}},
            ],
            "links": [{"from_node": "air_active", "from_socket": "airflow", "to_node": "solve_ipc", "to_socket": "airflow"}],
        }
        sync_ir_airflow_to_scene(sc_ms, ir_ms)
        ad_m = next(n for n in json.loads(sc_ms["angelo_sim_pipeline_v1"])["nodes"] if n["id"] == "air_muted")
        self.assertEqual(ad_m["params"]["cache_path"], "", "Muted sibling AIR_DOMAIN retained foreign /work/A.agaf!")
