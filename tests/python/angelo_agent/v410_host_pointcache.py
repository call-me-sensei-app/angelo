# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for pointcache."""

import suite_isolation  # noqa: F401

import sys
import tempfile
import unittest
from pathlib import Path
from v410_host_fixture import ADDON_PARENT, CacheObject


class TestPointCacheRegressions(unittest.TestCase):
    def test_reaudit10_all_p1_p2_regressions_host(self):
        import types
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch
        from angelo_agent import deformable_solver_helpers as dsh
        from angelo_agent.studios.airflow.recipe import compile_physics_recipe
        from angelo_agent.studios.airflow.spec import resolve_airflow_settings
        from angelo_agent.studios.sim_pipeline import executor_rollback as rb_mod

        class _FML(list):
            def get(self, nm): return next((m for m in self if m.name == nm), None)
            def remove(self, m): super().remove(m)

        # 1. Astra P1-R02: Cross-directory rollback MUST NOT apply cur_own_spec to orig_dir (both shared internal AND shared external)!
        for orig_ext in (False, True):
            with tempfile.TemporaryDirectory() as td_cd:
                orig_d = Path(td_cd) / ("shared_ext" if orig_ext else "blendcache_proj")
                gen_d = Path(td_cd) / "ipc_gen_1"
                orig_d.mkdir(); gen_d.mkdir()
                (orig_d / "Cloth_000001_00.bphys").write_bytes(b"ORIG_OWN")
                pc_c = _SNS(use_external=orig_ext, use_disk_cache=True, use_library_path=True, is_baked=True, index=0, filepath=(str(orig_d) if orig_ext else ""), name="Cloth", frame_start=1, frame_end=10)
                obj_c = CacheObject(name="Cloth_Alt", modifiers=_FML([_SNS(name="ClothMod", type="CLOTH", point_cache=pc_c)]))
                with patch.object(rb_mod, "_shared_blendcache_dir", return_value=(None if orig_ext else orig_d)), \
                     patch("angelo_agent.deformable_solver_helpers.safe_pc2_filepath", return_value=Path(td_cd) / "Cloth_Alt.pc2"):
                    snap_c = rb_mod._snapshot_cache_modifiers(obj_c)
                    # Attach IPC cache in separate gen_d using stem 'Cloth_Alt'; independently add Cloth_Alt_000002_00.bphys in orig_d!
                    pc_c.use_external, pc_c.filepath, pc_c.name = True, str(gen_d), "Cloth_Alt"
                    obj_c.record_attachment(created=False)
                    f_gen = gen_d / "Cloth_Alt_000001_00.bphys"; f_gen.write_bytes(b"IPC_TEMP")
                    f_neighbor = orig_d / "Cloth_Alt_000002_00.bphys"; f_neighbor.write_bytes(b"NEIGHBOR_NEW")
                    rb_mod._restore_cache_modifiers(obj_c, snap_c)
                self.assertTrue(f_neighbor.is_file(), f"orig_ext={orig_ext}: rollback deleted neighbor Cloth_Alt_000002_00.bphys in orig_dir!")
                self.assertFalse(f_gen.exists(), f"orig_ext={orig_ext}: rollback failed to clean IPC temp in gen_dir!")

        # 2. Neon P1-2: _clean_external_pc_dir for newly added modifier preserves unrelated neighbors in shared external dir!
        with tempfile.TemporaryDirectory() as td_new:
            sh_ext = Path(td_new) / "shared_ext"; sh_ext.mkdir()
            f_mine = sh_ext / "Shirt_000001_00.bphys"; f_mine.write_bytes(b"MINE")
            f_other = sh_ext / "Cloth_Alt_000001_00.bphys"; f_other.write_bytes(b"OTHER")
            f_idx1 = sh_ext / "Shirt_000001_01.bphys"; f_idx1.write_bytes(b"IDX1")
            pc_n = _SNS(use_external=True, filepath=str(sh_ext), name="Shirt", index=0)
            info = sh_ext.stat()
            receipt = dict(directory_identity=[info.st_dev, info.st_ino], attached_start=1, attached_end=1)
            rb_mod._clean_external_pc_dir(pc_n, "Shirt", entry=receipt)
            self.assertFalse(f_mine.exists())
            self.assertTrue(f_other.is_file() and f_idx1.is_file(), "_clean_external_pc_dir deleted unrelated neighbor .bphys!")

        # 3. Astra P1-R03: Default safe_pc2_filepath isolates A.blend vs B.blend AND unsaved doc epochs while staying under scratch_root!
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.data = _SNS(filepath="/proj/A.blend")
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            p_a1 = dsh.safe_pc2_filepath(None, "Shirt")
            p_a2 = dsh.safe_pc2_filepath(None, "Shirt")
            fake_bpy.data.filepath = "/proj/B.blend"
            p_b = dsh.safe_pc2_filepath(None, "Shirt")
            fake_bpy.data.filepath = ""
            p_u0 = dsh.safe_pc2_filepath(None, "Shirt")
            dsh._PC2_DOC_EPOCH[0] += 1
            p_u1 = dsh.safe_pc2_filepath(None, "Shirt")
        self.assertEqual(p_a1, p_a2, "Default PC2 path not deterministic within same document!")
        self.assertEqual(len({p_a1, p_b, p_u0, p_u1}), 4, f"Default PC2 paths collided across documents: {p_a1}, {p_b}, {p_u0}, {p_u1}")

        # 4. Astra P2-R01: Filtering last nozzle with _no_default_nozzle=True keeps 0 nozzles & identical digest across ALL presets!
        for pr_nm in ("CUSTOM", "WIND_TUNNEL", "HAIR_DRYER", "SPINNING_FAN"):
            cfg_filtered = resolve_airflow_settings({"enabled": True, "preset": pr_nm, "nozzles": [], "_no_default_nozzle": True})
            cfg_reloaded = resolve_airflow_settings(dict(cfg_filtered))
            self.assertEqual(len(cfg_filtered["nozzles"]), 0, f"{pr_nm}: expected 0 nozzles")
            self.assertEqual(len(cfg_reloaded["nozzles"]), 0, f"{pr_nm}: reload resurrected default nozzle!")
            self.assertEqual(compile_physics_recipe(cfg_filtered)["digest"], compile_physics_recipe(cfg_reloaded)["digest"])
        ops_src = (ADDON_PARENT / "angelo_agent" / "studios" / "airflow" / "ops.py").read_text(encoding="utf-8")
        self.assertIn('"_no_default_nozzle": True', ops_src)

        # 5. Neon P3-2: system_readiness detail string mentions Intel oneAPI consistently!
        from angelo_agent import system_readiness as sr_mod
        with patch("angelo_agent.studios.airflow.bridge.airflow_backend_summary", return_value={"available": True, "recommended_backend": "CPU"}):
            self.assertIn("Intel oneAPI", sr_mod._coupled_airflow_native_info()["detail"])

        # 6. Astra P1-R11-02 + Neon P1-R11: Restoring internal memory cache (use_disk_cache=False, index=1 or -1)
        #    MUST toggle use_disk_cache=False WHILE use_external=True against a nonexistent noop dir BEFORE clearing use_external!
        for orig_idx in (-1, 1):
            with tempfile.TemporaryDirectory() as td_r11:
                events = []
                class _TracePC:
                    def __init__(self):
                        object.__setattr__(self, "use_external", False)
                        object.__setattr__(self, "use_disk_cache", False)
                        object.__setattr__(self, "use_library_path", True)
                        object.__setattr__(self, "is_baked", False)
                        object.__setattr__(self, "index", orig_idx)
                        object.__setattr__(self, "filepath", "")
                        object.__setattr__(self, "name", "Cloth")
                        object.__setattr__(self, "frame_start", 1)
                        object.__setattr__(self, "frame_end", 10)
                    def __setattr__(self, k, v):
                        events.append((k, v, self.use_external, self.filepath, self.index, self.name, self.use_disk_cache))
                        object.__setattr__(self, k, v)
                pc_t = _TracePC()
                obj_t = _SNS(name="Shirt", modifiers=_FML([_SNS(name="Cloth", type="CLOTH", point_cache=pc_t)]))
                with patch.object(rb_mod, "_shared_blendcache_dir", return_value=Path(td_r11)), \
                     patch("angelo_agent.deformable_solver_helpers.safe_pc2_filepath", return_value=Path(td_r11) / "Shirt.pc2"):
                    sn_t = rb_mod._snapshot_cache_modifiers(obj_t)
                    # Simulate external IPC bake (sets use_external=True, use_disk_cache=True, index=0, name='Shirt')
                    pc_t.filepath = str(Path(td_r11) / "ext_gen"); pc_t.use_external = True; pc_t.use_disk_cache = True; pc_t.index = 0; pc_t.name = "Shirt"
                    events.clear()
                    rb_mod._restore_cache_modifiers(obj_t, sn_t)
                disk_off = [e for e in events if e[0] == "use_disk_cache" and e[1] is False]
                self.assertTrue(disk_off, f"orig_idx={orig_idx}: use_disk_cache=False never called!")
                # Must happen while use_external=True against a nonexistent noop dir!
                self.assertTrue(disk_off[0][2], f"orig_idx={orig_idx}: use_disk_cache=False ran AFTER use_external=False: {events}")
                self.assertFalse(Path(disk_off[0][3]).exists(), f"orig_idx={orig_idx}: noop dir unexpectedly exists: {disk_off[0][3]}")
                self.assertEqual((pc_t.use_external, pc_t.use_disk_cache, pc_t.index, pc_t.name), (False, False, orig_idx, "Cloth"))

        # 7. Astra P1-R11-01 & P1-R12-01 + Neon P1-R12-02: _prev_matches_mod matches renamed modifier (even if BEVEL reuses 'Cloth')
        #    and strictly rejects unrelated modifier types (SOFT_BODY never matches CLOTH prev entry)!
        ipo_src = (ADDON_PARENT / "angelo_agent" / "ipc_pointcache.py").read_text(encoding="utf-8")
        ns_ipo = {}
        import ast as _ast
        tree_ipo = _ast.parse(ipo_src)
        fns = [n for n in tree_ipo.body if isinstance(n, _ast.FunctionDef) and n.name in ("_prev_role_to_mod_type", "_prev_matches_mod")]
        exec(compile(_ast.Module(body=fns, type_ignores=[]), "<ipc_physics_ops>", "exec"), ns_ipo)
        m_drape = _SNS(name="Drape", type="CLOTH", point_cache=_SNS(name="O1_Shirt"))
        m_bevel = _SNS(name="Cloth", type="BEVEL")
        m_soft = _SNS(name="Softbody", type="SOFT_BODY", point_cache=_SNS(name="Soft"))
        obj_ren = _SNS(modifiers=_FML([m_soft, m_bevel, m_drape]))
        p_cloth = {"modifier": "Cloth", "role": "CLOTH", "attached_name": "O1_Shirt", "internal_name": "Cloth"}
        self.assertTrue(ns_ipo["_prev_matches_mod"](p_cloth, m_drape, obj_ren))
        self.assertFalse(ns_ipo["_prev_matches_mod"](p_cloth, m_soft, obj_ren))
        self.assertFalse(ns_ipo["_prev_matches_mod"](p_cloth, m_bevel, obj_ren))
        self.assertIn('"by_modifier"', ipo_src)
        self.assertIn("memory.restore_settings(", ipo_src)

        # 8. Neon P1-R13-01 + Astra P1-R13-03 + Astra P2-2:
        #    - has_mem_cache_frames is locale-independent (French '5 images en mémoire' -> True, '0 images...' -> False).
        #    - snapshot_mem_cache NEVER calls pc.use_disk_cache=False when export was refused/failed (keeps mem_cache intact!).
        #    - snapshot_mem_cache re-imports frames & restores pc cleanly before rmtree on OSError during read_bytes, and propagates OSError!
        #    - restore_mem_cache propagates OSError (disk full) instead of silently swallowing!
        from angelo_agent.studios.sim_pipeline import ptcache_mem_backup as pmb
        self.assertTrue(pmb.has_mem_cache_frames(_SNS(is_baked=False, info="5 images en mémoire (1 Kio).")))
        self.assertFalse(pmb.has_mem_cache_frames(_SNS(is_baked=False, info="0 images en mémoire (0 o).")))
        fake_bpy_m = types.ModuleType("bpy")
        fake_bpy_m.data = _SNS(filepath="/proj/saved.blend")
        with tempfile.TemporaryDirectory() as td_mb, \
             patch.dict(sys.modules, {"bpy": fake_bpy_m}), \
             patch.object(pmb, "mem_backup_root", return_value=Path(td_mb)):
            # 8a: Export refused (use_disk_cache=True rolls back to False) -> MUST NOT invoke use_disk_cache=False!
            ref_events = []
            class _RefusePC:
                def __init__(self):
                    object.__setattr__(self, "use_external", False); object.__setattr__(self, "use_disk_cache", False)
                    object.__setattr__(self, "is_baked", True); object.__setattr__(self, "info", "5 frames in memory")
                    object.__setattr__(self, "filepath", ""); object.__setattr__(self, "name", "Cloth")
                    object.__setattr__(self, "index", -1); object.__setattr__(self, "frame_start", 1); object.__setattr__(self, "frame_end", 5)
                def __setattr__(self, k, v):
                    ref_events.append((k, v))
                    if k == "use_disk_cache" and v is True:
                        return  # Simulate C++ refusal rolling use_disk_cache back to False!
                    object.__setattr__(self, k, v)
            pc_ref = _RefusePC()
            with self.assertRaises(RuntimeError):
                pmb.snapshot_mem_cache(pc_ref)
            self.assertNotIn(("use_disk_cache", False), ref_events, f"Refused export invoked destructive use_disk_cache=False: {ref_events}")
            self.assertEqual((pc_ref.use_external, pc_ref.use_disk_cache, pc_ref.name, pc_ref.index), (False, False, "Cloth", -1))

            # 8b: OSError while reading exported .bphys -> finally MUST re-import (use_disk_cache=False while m_tmp still exists) & propagate OSError!
            reimp_ok = [False]
            class _ExportPC:
                def __init__(self):
                    object.__setattr__(self, "use_external", False); object.__setattr__(self, "use_disk_cache", False)
                    object.__setattr__(self, "is_baked", True); object.__setattr__(self, "info", "5 frames in memory")
                    object.__setattr__(self, "filepath", ""); object.__setattr__(self, "name", "Cloth")
                    object.__setattr__(self, "index", -1); object.__setattr__(self, "frame_start", 1); object.__setattr__(self, "frame_end", 5)
                def __setattr__(self, k, v):
                    if k == "use_disk_cache" and v is True:
                        (Path(self.filepath) / "_000001_00.bphys").write_bytes(b"FRAME1")
                    if k == "use_disk_cache" and v is False:
                        reimp_ok[0] = (Path(self.filepath) / "_000001_00.bphys").is_file()
                    object.__setattr__(self, k, v)
            pc_oe = _ExportPC()
            orig_rb_fn = Path.read_bytes
            def _fail_bphys_rb(p_self):
                if p_self.suffix == ".bphys": raise OSError("disk read error")
                return orig_rb_fn(p_self)
            with patch.object(Path, "read_bytes", _fail_bphys_rb):
                with self.assertRaises(OSError):
                    pmb.snapshot_mem_cache(pc_oe)
            self.assertTrue(reimp_ok[0], "finally failed to re-import mem_cache before deleting m_tmp!")
            self.assertEqual((pc_oe.use_external, pc_oe.use_disk_cache, pc_oe.name, pc_oe.index), (False, False, "Cloth", -1))

            # 8c: Disk-full OSError during restore_mem_cache propagates instead of being swallowed!
            def _fail_wb(p_self, _data): raise OSError("ENOSPC")
            with patch.object(Path, "write_bytes", _fail_wb):
                with self.assertRaises(OSError):
                    pmb.restore_mem_cache(pc_oe, {"_000001_00.bphys": b"F1"}, "", 0, orig_name="Cloth", orig_index=-1, frame_start=1, frame_end=5)

            # 8d (Astra P1-R14-03): Persistent read failure where Blender re-imports < exported frames PRESERVES m_tmp on disk & raises RuntimeError!
            saved_dir_ref = [None]
            class _PartialReimpPC:
                def __init__(self):
                    object.__setattr__(self, "use_external", False); object.__setattr__(self, "use_disk_cache", False)
                    object.__setattr__(self, "is_baked", True); object.__setattr__(self, "info", "3 frames in memory")
                    object.__setattr__(self, "filepath", ""); object.__setattr__(self, "name", "Cloth")
                    object.__setattr__(self, "index", -1); object.__setattr__(self, "frame_start", 1); object.__setattr__(self, "frame_end", 3)
                def __setattr__(self, k, v):
                    if k == "use_disk_cache" and v is True:
                        saved_dir_ref[0] = Path(self.filepath)
                        for fi in (1, 2, 3): (Path(self.filepath) / f"_00000{fi}_00.bphys").write_bytes(f"F{fi}".encode())
                    if k == "use_disk_cache" and v is False:
                        object.__setattr__(self, "info", "2 frames in memory")  # Persistent read failure lost frame 3!
                    object.__setattr__(self, k, v)
            pc_pr = _PartialReimpPC()
            with self.assertRaises(RuntimeError) as ctx_pr:
                pmb.snapshot_mem_cache(pc_pr)
            self.assertIn("2/3", str(ctx_pr.exception))
            self.assertTrue(saved_dir_ref[0] is not None and saved_dir_ref[0].is_dir(), "m_tmp was deleted despite incomplete native re-import!")

        # 9. Astra P1-R14-04: Multi-garment rollback isolates ENOSPC on Garment B so Garment A STILL rolls back completely!
        from angelo_agent.studios.sim_pipeline import executor as ex_mod
        restored_names = []
        def _fake_restore_g(snap):
            restored_names.append(snap["name"])
            if snap["name"] == "GarmentB":
                raise OSError("ENOSPC restoring GarmentB mem_cache")
        g_a = _SNS(name="GarmentA", type="MESH"); g_b = _SNS(name="GarmentB", type="MESH")
        sc_ex = _SNS(objects={"GarmentA": g_a, "GarmentB": g_b}, frame_start=1, frame_end=2, angelo_sim_pipeline_v1="")
        ir_ex = {
            "schema_version": 1, "graph_id": "rb_iso", "revision": 1,
            "nodes": [
                {"id": "ga", "type": "GARMENT_INPUT", "params": {"object": "GarmentA"}},
                {"id": "gb", "type": "GARMENT_INPUT", "params": {"object": "GarmentB"}},
                {"id": "sv", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2, "bake_mode": "APPLY_FRAME"}},
            ],
            "links": [
                {"from_node": "ga", "from_socket": "geometry", "to_node": "sv", "to_socket": "garment"},
                {"from_node": "gb", "from_socket": "geometry", "to_node": "sv", "to_socket": "garment"},
            ],
        }
        fake_dso = types.ModuleType("angelo_agent.deformable_solver_ops")
        fake_dso.run_deformable_simulation = lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("quality gate failed"))
        fake_oh = types.ModuleType("angelo_agent.studios.ipc_refine.ops_helpers")
        fake_oh._abort_deferred_air_commits = lambda *_a, **_kw: None
        fake_oh._supports_kwarg = lambda *_a, **_kw: True
        with patch.dict(sys.modules, {"angelo_agent.deformable_solver_ops": fake_dso, "angelo_agent.studios.ipc_refine.ops_helpers": fake_oh}), \
             patch.object(ex_mod, "read_scene_pipeline_ir", return_value=ir_ex), \
             patch.object(ex_mod, "snapshot_scene_air_props", return_value={}), \
             patch.object(ex_mod, "restore_scene_air_props"), \
             patch.object(ex_mod, "snapshot_garment_state", side_effect=lambda g: {"name": g.name}), \
             patch.object(ex_mod, "restore_garment_snapshot", side_effect=_fake_restore_g):
            with self.assertRaises(RuntimeError) as ctx_ex:
                ex_mod.execute_pipeline_graph(sc_ex)
        self.assertEqual(restored_names, ["GarmentB", "GarmentA"], f"ENOSPC on GarmentB aborted rollback of GarmentA: {restored_names}")
        self.assertIn("ENOSPC", str(ctx_ex.exception))
