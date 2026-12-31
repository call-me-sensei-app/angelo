# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for pointcache."""

import suite_isolation  # noqa: F401

import bpy
import json
import numpy as np
import tempfile
from pathlib import Path


def verify_pointcache(sc_r3):
    from types import SimpleNamespace as _PipeSNS
    from angelo_agent.studios.tailor.seam_service import apply_seam_canonical
    from angelo_agent.deformable_solver_helpers import bake_sim_frames_to_object
    from angelo_agent.studios.airflow.ops import handle_multiphysics_airflow_op
    from angelo_agent.studios.tailor.seam_service import remove_seam_canonical
    # O1 (Astra P1-R01 + Neon P1-1/P1-2 LIVE in Blender 5.3.1): External-to-external rollback, Restore Prev, AND Free Cache NEVER rename blendcache_<stem> neighbors!
    from angelo_agent.ipc_physics_ops import _attach_blender_modifier_cache, free_ipc_modifier_cache, restore_previous_ipc_cache
    from angelo_agent.studios.sim_pipeline.executor_rollback import _snapshot_cache_modifiers, _restore_cache_modifiers
    with tempfile.TemporaryDirectory() as td_o1:
        o1_blend = Path(td_o1) / "test_o1.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(o1_blend))
        bc_o1 = Path(td_o1) / "blendcache_test_o1"; bc_o1.mkdir(parents=True, exist_ok=True)
        f_c0 = bc_o1 / "Cloth_000001_00.bphys"; f_c0.write_bytes(b"CLOTH_OWN_O1")
        f_ca = bc_o1 / "Cloth_Alt_000001_00.bphys"; f_ca.write_bytes(b"CLOTH_ALT_O1")
        me_o1 = bpy.data.meshes.new("O1_Shirt_Mesh")
        me_o1.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
        o_o1 = bpy.data.objects.new("O1_Shirt", me_o1)
        sc_r3.collection.objects.link(o_o1)
        cm_o1 = o_o1.modifiers.new("Cloth", "CLOTH")
        cm_o1.point_cache.use_disk_cache = True
        cm_o1.point_cache.name = "Cloth"
        cm_o1.point_cache.index = 0
        pos_o1 = [np.array([[0, 0, 0], [0.2, 0, 0], [0.2, 0.2, 0]], dtype=np.float32)]
        vel_o1 = [np.zeros((3, 3), dtype=np.float32)]
        d_ext1 = Path(td_o1) / "ext1"; d_ext2 = Path(td_o1) / "ext2"
        # Bake #1: internal 'Cloth' -> external ext1 ('O1_Shirt')
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext1), start_frame=1, mod=cm_o1)
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Bake #1 damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        # External-to-external rollback (Bake #2 -> rollback back to ext1):
        sn_o1 = _snapshot_cache_modifiers(o_o1)
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext2), start_frame=1, mod=cm_o1)
        _restore_cache_modifiers(o_o1, sn_o1)
        assert cm_o1.point_cache.use_external is True and str(d_ext1) in cm_o1.point_cache.filepath
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Ext->Ext rollback damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        # Bake #2 again -> Restore Prev (ext2 -> ext1) -> Free Cache (ext1 -> internal):
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext2), start_frame=1, mod=cm_o1)
        restore_previous_ipc_cache(o_o1, modifier_kind="CLOTH")
        assert cm_o1.point_cache.use_external is True
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Ext->Ext Restore Prev damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        free_ipc_modifier_cache(o_o1, modifier_kind="CLOTH")
        assert cm_o1.point_cache.use_external is False
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Free Cache damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        # Single-bake external-to-internal Restore Prev:
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext1), start_frame=1, mod=cm_o1)
        restore_previous_ipc_cache(o_o1, modifier_kind="CLOTH")
        assert cm_o1.point_cache.use_external is False and cm_o1.point_cache.name == "Cloth"
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Ext->Int Restore Prev damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        # O5 + O7 (Astra P1-R11-01 & P1-R12-01 + Neon P1-R12-01 LIVE):
        # 1) Rename Cloth -> Drape + add BEVEL named 'Cloth' -> rebake -> Free Cache preserves blendcache!
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext1), start_frame=1, mod=cm_o1)
        cm_o1.name = "Drape"
        o_o1.modifiers.new("Cloth", "BEVEL")
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext2), start_frame=1, mod=cm_o1)
        free_ipc_modifier_cache(o_o1, modifier_kind="CLOTH")
        assert cm_o1.point_cache.use_external is False and cm_o1.point_cache.name == "Cloth"
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Renamed+BEVEL Free Cache damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        # 2) Sequential Cloth + SoftBody bake on same object -> Free SoftBody -> Free Cloth preserves blendcache!
        sb_o7 = o_o1.modifiers.new("Softbody", "SOFT_BODY")
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, role="CLOTH", cache_dir=str(d_ext1), start_frame=1, mod=cm_o1)
        _attach_blender_modifier_cache(o_o1, sc_r3, pos_o1, vel_o1, role="SOFT_BODY", cache_dir=str(d_ext2), start_frame=1, mod=sb_o7)
        free_ipc_modifier_cache(o_o1, modifier_kind="SOFT_BODY")
        free_ipc_modifier_cache(o_o1, modifier_kind="CLOTH")
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Multi-mod Free Cache damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        bpy.data.objects.remove(o_o1, do_unlink=True)
        # 3) Already-external modifier (no prior _PREV_CACHE_PROP!) -> IPC bake -> Free Cache preserves blendcache!
        me_o7e = bpy.data.meshes.new("O7_PreExt_Mesh")
        me_o7e.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
        o_o7e = bpy.data.objects.new("O7_PreExt", me_o7e); sc_r3.collection.objects.link(o_o7e)
        cm_o7e = o_o7e.modifiers.new("Cloth", "CLOTH")
        cm_o7e.point_cache.use_disk_cache = True; cm_o7e.point_cache.name = "Cloth"; cm_o7e.point_cache.index = 0
        cm_o7e.point_cache.filepath = str(d_ext1); cm_o7e.point_cache.use_external = True; cm_o7e.point_cache.name = "UserExt"
        _attach_blender_modifier_cache(o_o7e, sc_r3, pos_o1, vel_o1, cache_dir=str(d_ext2), start_frame=1, mod=cm_o7e)
        free_ipc_modifier_cache(o_o7e, modifier_kind="CLOTH")
        assert f_c0.read_bytes() == b"CLOTH_OWN_O1" and f_ca.read_bytes() == b"CLOTH_ALT_O1", f"Pre-external Free Cache damaged blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        bpy.data.objects.remove(o_o7e, do_unlink=True)

        # O8 (Neon P1-R12-02 LIVE): [Softbody (disk 'Soft'), Cloth (disk 'Cloth', idx=1)] -> IPC bake Cloth -> rename Cloth->Drape
        # -> restore_previous_ipc_cache(AUTO) restores Drape (NOT Softbody!) and preserves Soft_*.bphys!
        f_s0 = bc_o1 / "Soft_000001_00.bphys"; f_s0.write_bytes(b"SOFT_OWN_O8")
        f_sa = bc_o1 / "Soft_Alt_000001_00.bphys"; f_sa.write_bytes(b"SOFT_ALT_O8")
        me_o8 = bpy.data.meshes.new("O8_Dual_Mesh")
        me_o8.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
        o_o8 = bpy.data.objects.new("O8_Dual", me_o8); sc_r3.collection.objects.link(o_o8)
        sb_o8 = o_o8.modifiers.new("Softbody", "SOFT_BODY")
        sb_o8.point_cache.use_disk_cache = True; sb_o8.point_cache.name = "Soft"; sb_o8.point_cache.index = 0
        cm_o8 = o_o8.modifiers.new("Cloth", "CLOTH")
        cm_o8.point_cache.use_disk_cache = True; cm_o8.point_cache.name = "Cloth"; cm_o8.point_cache.index = 1
        _attach_blender_modifier_cache(o_o8, sc_r3, pos_o1, vel_o1, role="CLOTH", cache_dir=str(d_ext1), start_frame=1, mod=cm_o8)
        cm_o8.name = "Drape"
        res_o8 = restore_previous_ipc_cache(o_o8, modifier_kind="AUTO")
        assert res_o8["modifier"] == "Drape" and cm_o8.point_cache.use_external is False and sb_o8.point_cache.name == "Soft", f"O8 restored wrong modifier: {res_o8}"
        assert f_s0.read_bytes() == b"SOFT_OWN_O8" and f_sa.read_bytes() == b"SOFT_ALT_O8", f"O8 damaged Softbody blendcache: {sorted(p.name for p in bc_o1.iterdir())}"
        bpy.data.objects.remove(o_o8, do_unlink=True)

        # O9 (Astra P1-R12-02 LIVE): Rollback of natively baked in-memory Cloth cache preserves ALL baked frames & playback!
        me_o9 = bpy.data.meshes.new("O9_MemBaked_Mesh")
        me_o9.from_pydata([(0, 0, 2), (0.5, 0, 2), (0.5, 0.5, 2), (0, 0.5, 2)], [], [[0, 1, 2, 3]])
        o_o9 = bpy.data.objects.new("O9_MemBaked", me_o9); sc_r3.collection.objects.link(o_o9)
        cm_o9 = o_o9.modifiers.new("Cloth", "CLOTH")
        pc_o9 = cm_o9.point_cache; pc_o9.frame_start = 1; pc_o9.frame_end = 5
        prev_win_o9 = bpy.context.window.scene; bpy.context.window.scene = sc_r3
        try:
            sc_r3.frame_start = 1; sc_r3.frame_end = 5
            with bpy.context.temp_override(scene=sc_r3, active_object=o_o9, object=o_o9, point_cache=pc_o9):
                bpy.ops.ptcache.bake(bake=True)
            sc_r3.frame_set(5)
            ev_o9a = o_o9.evaluated_get(bpy.context.evaluated_depsgraph_get()); m_o9a = ev_o9a.to_mesh()
            z_orig_o9 = round(float(m_o9a.vertices[0].co.z), 5); ev_o9a.to_mesh_clear()
            sn_o9 = _snapshot_cache_modifiers(o_o9)
            pos_o9 = [np.array([[0, 0, 9], [0.5, 0, 9], [0.5, 0.5, 9], [0, 0.5, 9]], dtype=np.float32)] * 5
            vel_o9 = [np.zeros((4, 3), dtype=np.float32)] * 5
            _attach_blender_modifier_cache(o_o9, sc_r3, pos_o9, vel_o9, cache_dir=str(Path(td_o1) / "ext_o9"), start_frame=1, mod=cm_o9)
            _restore_cache_modifiers(o_o9, sn_o9)
            sc_r3.frame_set(4); sc_r3.frame_set(5)
            ev_o9b = o_o9.evaluated_get(bpy.context.evaluated_depsgraph_get()); m_o9b = ev_o9b.to_mesh()
            z_rest_o9 = round(float(m_o9b.vertices[0].co.z), 5); ev_o9b.to_mesh_clear()
            assert z_rest_o9 == z_orig_o9 and pc_o9.is_baked is True and pc_o9.use_disk_cache is False and pc_o9.use_external is False and "5 frames in memory" in pc_o9.info, f"O9 lost baked mem_cache: z={z_rest_o9} vs {z_orig_o9}, info={pc_o9.info!r}"
            # O10 (Astra P1-R13-01 + P1-R14-01 LIVE): Direct restore_previous_ipc_cache preserves baked memory frames AND refuses when mem_backup_dir disappears!
            _attach_blender_modifier_cache(o_o9, sc_r3, pos_o9, vel_o9, cache_dir=str(Path(td_o1) / "ext_o10"), start_frame=1, mod=cm_o9)
            restore_previous_ipc_cache(o_o9, modifier_kind="CLOTH")
            sc_r3.frame_set(4); sc_r3.frame_set(5)
            ev_o10 = o_o9.evaluated_get(bpy.context.evaluated_depsgraph_get()); m_o10 = ev_o10.to_mesh()
            z_rest_o10 = round(float(m_o10.vertices[0].co.z), 5); ev_o10.to_mesh_clear()
            assert z_rest_o10 == z_orig_o9 and pc_o9.is_baked is True and pc_o9.use_disk_cache is False and pc_o9.use_external is False and "5 frames in memory" in pc_o9.info, f"O10 Restore Prev lost baked mem_cache: z={z_rest_o10} vs {z_orig_o9}, info={pc_o9.info!r}"
            # Missing mem_backup_dir MUST raise FileNotFoundError instead of silently wiping mem_cache!
            import shutil as _sh10
            _attach_blender_modifier_cache(o_o9, sc_r3, pos_o9, vel_o9, cache_dir=str(Path(td_o1) / "ext_o10b"), start_frame=1, mod=cm_o9)
            p10_rec = json.loads(str(o_o9["_angelo_ipc_prev_cache"]))
            _sh10.rmtree(p10_rec["mem_backup_dir"], ignore_errors=True)
            o10_refused = False
            try: restore_previous_ipc_cache(o_o9, modifier_kind="CLOTH")
            except FileNotFoundError: o10_refused = True
            assert o10_refused, "Restore Prev silently succeeded after mem_backup_dir disappeared!"
            # Also verify unsaved-at-bake-then-saved-later refuses instead of silently clearing mem_cache!
            p10_rec.pop("mem_backup_dir", None); p10_rec["had_mem_frames"] = True
            for _k10, _v10 in (p10_rec.get("by_modifier") or {}).items():
                _v10.pop("mem_backup_dir", None); _v10["had_mem_frames"] = True
            o_o9["_angelo_ipc_prev_cache"] = json.dumps(p10_rec)
            o10_unsaved_refused = False
            try: restore_previous_ipc_cache(o_o9, modifier_kind="CLOTH")
            except RuntimeError: o10_unsaved_refused = True
            assert o10_unsaved_refused, "Restore Prev silently wiped pre-save memory frames after document save!"
        finally:
            bpy.context.window.scene = prev_win_o9; sc_r3.frame_set(1)
        bpy.data.objects.remove(o_o9, do_unlink=True)

        # O11 (Astra P1-R13-02 + P1-R14-02 + Astra P2-1 LIVE):
        # 1) Switching active PointCache slot to slot 1 ('Second', disk cache) then calling Restore Prev restores slot 0 cleanly without renaming slot 1!
        f_sec0 = bc_o1 / "Second_000001_01.bphys"; f_sec0.write_bytes(b"SEC_OWN_O11")
        f_seca = bc_o1 / "Second_Alt_000001_01.bphys"; f_seca.write_bytes(b"SEC_ALT_O11")
        me_o11 = bpy.data.meshes.new("O11_Slots_Mesh")
        me_o11.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
        o_o11 = bpy.data.objects.new("O11_Slots", me_o11); sc_r3.collection.objects.link(o_o11)
        cm_o11 = o_o11.modifiers.new("Panel", "CLOTH")
        cm_o11.point_cache.use_disk_cache = True; cm_o11.point_cache.name = "Original"; cm_o11.point_cache.index = 0
        _attach_blender_modifier_cache(o_o11, sc_r3, pos_o1, vel_o1, role="CLOTH", cache_dir=str(d_ext1), start_frame=1, mod=cm_o11)
        with bpy.context.temp_override(scene=sc_r3, active_object=o_o11, object=o_o11, point_cache=cm_o11.point_cache):
            bpy.ops.ptcache.add()
        pcs_o11 = cm_o11.point_cache.point_caches
        pcs_o11.active_index = 1
        cm_o11.point_cache.use_disk_cache = True; cm_o11.point_cache.name = "Second"; cm_o11.point_cache.index = 1
        restore_previous_ipc_cache(o_o11, modifier_kind="CLOTH")
        pcs_o11 = cm_o11.point_cache.point_caches
        assert pcs_o11[0].use_external is False and pcs_o11[0].name == "Original"
        assert pcs_o11[1].name == "Second" and f_sec0.read_bytes() == b"SEC_OWN_O11" and f_seca.read_bytes() == b"SEC_ALT_O11", f"O11 slot-switch damaged Second_*.bphys: {sorted(p.name for p in bc_o1.iterdir())}"
        # 2) Astra P1-R14-02: 3 slots A/B/C -> IPC on B (slot 1) -> remove A (B shifts to 0, C moves to 1) -> Restore Prev restores B (slot 0) and NEVER touches C!
        with bpy.context.temp_override(scene=sc_r3, active_object=o_o11, object=o_o11, point_cache=cm_o11.point_cache):
            bpy.ops.ptcache.add()
        pcs_o11 = cm_o11.point_cache.point_caches
        assert len(pcs_o11) == 3
        pcs_o11.active_index = 2; cm_o11.point_cache.name = "SlotC_Mem"
        pcs_o11.active_index = 1
        _attach_blender_modifier_cache(o_o11, sc_r3, pos_o1, vel_o1, role="CLOTH", cache_dir=str(d_ext2), start_frame=1, mod=cm_o11)
        pcs_o11 = cm_o11.point_cache.point_caches
        pcs_o11.active_index = 0
        with bpy.context.temp_override(scene=sc_r3, active_object=o_o11, object=o_o11, point_cache=cm_o11.point_cache):
            bpy.ops.ptcache.remove()
        pcs_o11 = cm_o11.point_cache.point_caches
        assert len(pcs_o11) == 2 and pcs_o11[0].use_external is True and pcs_o11[1].name == "SlotC_Mem"
        pcs_o11.active_index = 1  # Point active slot at C before Restore Prev!
        restore_previous_ipc_cache(o_o11, modifier_kind="CLOTH")
        pcs_o11 = cm_o11.point_cache.point_caches
        assert pcs_o11[0].use_external is False and pcs_o11[0].name == "Second", f"O11 shifted slot B not restored: {pcs_o11[0].name!r}"
        assert pcs_o11[1].use_external is False and pcs_o11[1].name == "SlotC_Mem", f"O11 Restore Prev corrupted slot C: {pcs_o11[1].name!r}"
        # 3) Cross-type rename collision: Cloth 'Panel' -> 'Drape', SoftBody -> 'Panel' baked -> Restore Prev(CLOTH) still restores 'Drape'!
        pcs_o11.active_index = 0
        _attach_blender_modifier_cache(o_o11, sc_r3, pos_o1, vel_o1, role="CLOTH", cache_dir=str(d_ext1), start_frame=1, mod=cm_o11)
        cm_o11.name = "Drape"
        sb_o11 = o_o11.modifiers.new("Panel", "SOFT_BODY")
        _attach_blender_modifier_cache(o_o11, sc_r3, pos_o1, vel_o1, role="SOFT_BODY", cache_dir=str(d_ext2), start_frame=1, mod=sb_o11)
        res_o11c = restore_previous_ipc_cache(o_o11, modifier_kind="CLOTH")
        assert res_o11c["modifier"] == "Drape" and cm_o11.point_cache.point_caches[0].use_external is False, f"O11 cross-type rename lost Cloth history: {res_o11c}"
        bpy.data.objects.remove(o_o11, do_unlink=True)

        # O6 (Astra P1-R11-02 + Neon Repro A & Repro B LIVE): Rollback of memory-cached Cloth (index=-1 AND index=1)
        # NEVER deletes sibling SoftBody disk cache OR another object's named 'Cloth' disk cache!
        # Repro A: Single object 'GarmentO6' with SoftBody disk cache (name='', index=0) + default Cloth memory cache (index=-1).
        me_o6a = bpy.data.meshes.new("GarmentO6_Mesh")
        me_o6a.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
        o_o6a = bpy.data.objects.new("GarmentO6", me_o6a)
        sc_r3.collection.objects.link(o_o6a)
        sb_o6a = o_o6a.modifiers.new("Softbody", "SOFT_BODY")
        sb_o6a.point_cache.use_disk_cache = True; sb_o6a.point_cache.name = ""; sb_o6a.point_cache.index = 0
        hex_o6a = o_o6a.name.encode("utf-8").hex().upper()
        f_sb_o6a = bc_o1 / f"{hex_o6a}_000001_00.bphys"; f_sb_o6a.write_bytes(b"SB_DISK_O6A")
        cm_o6a = o_o6a.modifiers.new("Cloth", "CLOTH")
        assert cm_o6a.point_cache.use_disk_cache is False and cm_o6a.point_cache.index == -1
        sn_o6a = _snapshot_cache_modifiers(o_o6a)
        # Clear Softbody's write-back bytes so the test proves SoftBody's disk file is NEVER deleted in Pass 1!
        sn_o6a["phys_mods"]["Softbody"]["bphys"] = {}
        _attach_blender_modifier_cache(o_o6a, sc_r3, pos_o1, vel_o1, cache_dir=str(Path(td_o1) / "ext_o6a"), start_frame=1, mod=cm_o6a)
        _restore_cache_modifiers(o_o6a, sn_o6a)
        assert f_sb_o6a.is_file() and f_sb_o6a.read_bytes() == b"SB_DISK_O6A", f"Repro A deleted sibling SoftBody disk cache! {sorted(p.name for p in bc_o1.iterdir())}"
        assert cm_o6a.point_cache.use_external is False and cm_o6a.point_cache.use_disk_cache is False and cm_o6a.point_cache.is_baked is False
        bpy.data.objects.remove(o_o6a, do_unlink=True)
        # Repro B: Cross-object Object B memory-cached Cloth (name='Cloth', index=-1 AND index=1) vs existing Cloth_000001_00.bphys!
        for idx_o6b in (-1, 1):
            me_o6b = bpy.data.meshes.new(f"ShirtO6B_{idx_o6b}_Mesh")
            me_o6b.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
            o_o6b = bpy.data.objects.new(f"ShirtO6B_{idx_o6b}", me_o6b)
            sc_r3.collection.objects.link(o_o6b)
            cm_o6b = o_o6b.modifiers.new("Cloth", "CLOTH")
            cm_o6b.point_cache.name = "Cloth"; cm_o6b.point_cache.index = idx_o6b
            assert cm_o6b.point_cache.use_disk_cache is False and f_c0.is_file()
            sn_o6b = _snapshot_cache_modifiers(o_o6b)
            _attach_blender_modifier_cache(o_o6b, sc_r3, pos_o1, vel_o1, cache_dir=str(Path(td_o1) / f"ext_o6b_{idx_o6b}"), start_frame=1, mod=cm_o6b)
            _restore_cache_modifiers(o_o6b, sn_o6b)
            assert f_c0.is_file() and f_c0.read_bytes() == b"CLOTH_OWN_O1", f"Repro B (idx={idx_o6b}) deleted other object's Cloth_000001_00.bphys!"
            assert cm_o6b.point_cache.use_external is False and cm_o6b.point_cache.use_disk_cache is False and cm_o6b.point_cache.index == idx_o6b
            bpy.data.objects.remove(o_o6b, do_unlink=True)

        # O2 (Astra P1-R03 LIVE in Blender 5.3.1): Default PC2 caches in A.blend vs B.blend NEVER overwrite each other!
        doc_a = Path(td_o1) / "DocA.blend"; doc_b = Path(td_o1) / "DocB.blend"
        me_o2 = bpy.data.meshes.new("DocIsoShirt_Mesh")
        me_o2.from_pydata([(0, 0, 0), (0.2, 0, 0), (0.2, 0.2, 0)], [], [[0, 1, 2]])
        o_o2 = bpy.data.objects.new("DocIsoShirt", me_o2)
        sc_r3.collection.objects.link(o_o2)
        bpy.ops.wm.save_as_mainfile(filepath=str(doc_a))
        f_doc_a = [np.array([[0, 0, 0.11], [0.2, 0, 0.11], [0.2, 0.2, 0.11]], dtype=np.float32)]
        _, pc2_doc_a, _ = bake_sim_frames_to_object(o_o2, sc_r3, f_doc_a, bake_mode="POINT_CACHE_PC2", cache_dir=None, start_frame=1)
        bytes_doc_a = Path(pc2_doc_a).read_bytes()
        bpy.ops.wm.save_as_mainfile(filepath=str(doc_b))
        f_doc_b = [np.array([[0, 0, 0.99], [0.2, 0, 0.99], [0.2, 0.2, 0.99]], dtype=np.float32)]
        _, pc2_doc_b, _ = bake_sim_frames_to_object(o_o2, sc_r3, f_doc_b, bake_mode="POINT_CACHE_PC2", cache_dir=None, start_frame=1)
        assert pc2_doc_a != pc2_doc_b, f"DocA and DocB shared identical default PC2 path: {pc2_doc_a}"
        assert Path(pc2_doc_a).read_bytes() == bytes_doc_a, "DocB default PC2 bake overwrote DocA's simulation!"
        Path(pc2_doc_a).unlink(missing_ok=True); Path(pc2_doc_b).unlink(missing_ok=True)
        bpy.data.objects.remove(o_o2, do_unlink=True)

        # O12 (Neon P1-R13-01 LIVE): With Angelo native write confinement active (install_app + run_confined -> script_originated=True),
        # snapshot_mem_cache & restore_mem_cache succeed via owned_paths.angelo_writes with 0 writes_refused!
        import _bpy as _raw_bpy
        _guard_o12 = getattr(_raw_bpy, "_angelo_guard", None)
        if _guard_o12 is not None and hasattr(_guard_o12, "script_originated"):
            from confinement_attacks_admit import admit as _admit_o12
            from angelo_agent import owned_paths as _op12, script_confinement as _sc12, script_confinement_blender as _scb12
            o_o12 = None
            prev_win_o12 = bpy.context.window.scene; bpy.context.window.scene = sc_r3
            try:
                _scb12.install_app(bpy)
                sc_r3.frame_start = 1; sc_r3.frame_end = 4
                _src_o12 = (
                    'me = bpy.data.meshes.new("O12_Confined_Mesh")\n'
                    'me.from_pydata([(0,0,2),(0.5,0,2),(0.5,0.5,2),(0,0.5,2)],[],[[0,1,2,3]])\n'
                    'ob = bpy.data.objects.new("O12_Confined", me)\n'
                    'bpy.context.scene.collection.objects.link(ob)\n'
                    'ob.modifiers.new("Cloth", "CLOTH")\n'
                )
                _admit_o12("o12-make", _src_o12)
                _sc12.run_confined(_src_o12, {"bpy": bpy}, call_id="o12-make")
                o_o12 = bpy.data.objects["O12_Confined"]
                assert _guard_o12.script_originated(o_o12) is True, "O12 object must be script_originated!"
                cm_o12 = o_o12.modifiers["Cloth"]; pc_o12 = cm_o12.point_cache
                pc_o12.frame_start = 1; pc_o12.frame_end = 4
                with bpy.context.temp_override(scene=sc_r3, active_object=o_o12, object=o_o12, point_cache=pc_o12):
                    bpy.ops.ptcache.bake(bake=True)
                sc_r3.frame_set(4)
                ev_12a = o_o12.evaluated_get(bpy.context.evaluated_depsgraph_get()); m_12a = ev_12a.to_mesh()
                z_12a = round(float(m_12a.vertices[0].co.z), 5); ev_12a.to_mesh_clear()
                ref_before_12 = len(_guard_o12.writes_refused())
                sn_o12 = _snapshot_cache_modifiers(o_o12)
                assert sn_o12["phys_mods"]["Cloth"].get("mem_bphys") is not None, "O12 confined snapshot_mem_cache failed!"
                assert "4 frames in memory" in pc_o12.info
                ext_o12 = Path(td_o1) / "ext_o12"; ext_o12.mkdir(); _op12.own(ext_o12)
                pos_12 = [np.array([[0, 0, 8], [0.5, 0, 8], [0.5, 0.5, 8], [0, 0.5, 8]], dtype=np.float32)] * 4
                vel_12 = [np.zeros((4, 3), dtype=np.float32)] * 4
                _attach_blender_modifier_cache(o_o12, sc_r3, pos_12, vel_12, cache_dir=str(ext_o12), start_frame=1, mod=cm_o12)
                _restore_cache_modifiers(o_o12, sn_o12)
                sc_r3.frame_set(3); sc_r3.frame_set(4)
                ev_12b = o_o12.evaluated_get(bpy.context.evaluated_depsgraph_get()); m_12b = ev_12b.to_mesh()
                z_12b = round(float(m_12b.vertices[0].co.z), 5); ev_12b.to_mesh_clear()
                assert z_12b == z_12a and pc_o12.is_baked is True and "4 frames in memory" in pc_o12.info, f"O12 confined restore failed: {z_12b} vs {z_12a}"
                assert len(_guard_o12.writes_refused()) == ref_before_12, f"O12 triggered write refusal: {_guard_o12.writes_refused()}"
            finally:
                bpy.context.window.scene = prev_win_o12; sc_r3.frame_set(1)
                if o_o12 is not None: bpy.data.objects.remove(o_o12, do_unlink=True)

    # O3 (Astra P2-R01 LIVE in Blender 5.3.1): HAIR_DRYER & SPINNING_FAN CONFIGURE digest matches INSPECT_RECIPE after disconnecting last nozzle!
    for pr_o3 in ("HAIR_DRYER", "SPINNING_FAN"):
        sc_r3["angelo_airflow_recipe_v1"] = json.dumps({
            "doc_path": str(getattr(bpy.data, "filepath", "") or ""),
            "airflow": {"enabled": True, "preset": pr_o3, "nozzles": [{"id": "n_o3", "object": "JetA_K5"}]},
            "disconnected_nozzle_objects": ["JetA_K5"],
        })
        c_o3 = handle_multiphysics_airflow_op(_PipeSNS(scene=sc_r3, track_id=None, extras={}), {"parameters": {"operation": "CONFIGURE", "airflow": {"enabled": True, "preset": pr_o3}}})
        i_o3 = handle_multiphysics_airflow_op(_PipeSNS(scene=sc_r3, track_id=None, extras={}), {"parameters": {"operation": "INSPECT_RECIPE"}})
        assert c_o3["nozzle_count"] == 0 and len(i_o3["recipe"]["nozzles"]) == 0, f"{pr_o3}: default nozzle resurrected!"
        assert c_o3["recipe_digest"] == i_o3["recipe_digest"], f"{pr_o3}: digest mismatch!"

    # O4 (Neon P3-1 LIVE in Blender 5.3.1): Removing Tailor STITCH overlapping native Pattern Graph ZIPPER preserves ZIPPER!
    me_o4 = bpy.data.meshes.new("NativeZip_O4_Mesh")
    me_o4.from_pydata([(0, 0, 0), (0, 0.2, 0), (0.005, 0, 0), (0.005, 0.2, 0)], [], [])
    o_o4 = bpy.data.objects.new("NativeZip_O4", me_o4)
    sc_r3.collection.objects.link(o_o4)
    me_o4["angelo_garment_pattern"] = json.dumps({
        "seam_pairs": [[0, 2], [1, 3]], "sim_stitches": [[0, 2], [1, 3]],
        "stitch_kinds": ["ZIPPER", "ZIPPER"], "seam_pair_ids": ["pg_zip", "pg_zip"], "stitch_seam_ids": ["pg_zip", "pg_zip"],
    })
    apply_seam_canonical(o_o4, seam_id="t_st", seam_pairs=[[0, 2], [1, 3]], seam_kind="STITCH")
    remove_seam_canonical(o_o4, seam_id="t_st")
    assert json.loads(me_o4["angelo_garment_pattern"])["stitch_kinds"] == ["ZIPPER", "ZIPPER"], "Removing Tailor STITCH downgraded native Pattern Graph ZIPPER!"
    bpy.data.objects.remove(o_o4, do_unlink=True)
