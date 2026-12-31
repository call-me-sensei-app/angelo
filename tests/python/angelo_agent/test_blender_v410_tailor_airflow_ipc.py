# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 Two-Way Coupled Airflow, Tailor Craft & Multi-Pass IPC."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
from pathlib import Path  # noqa: E402
import tempfile  # noqa: E402

import bpy  # noqa: E402
import numpy as np  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
ADDON_PARENT = REPO / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent.studios.airflow.bridge import airflow_backend_summary
from v410_live_fixture import _clear_scene
from v410_live_airflow import verify_airflow
from v410_live_tailor import verify_tailor
from v410_live_refinement import verify_refinement
from v410_live_refine_rollback import verify_refine_rollback
from v410_live_refine_animation import verify_refine_animation
from v410_live_pipeline import verify_pipeline
from v410_live_retessellation import verify_retessellation
from v410_live_graph_rollback import verify_graph_rollback
from v410_live_groom_rollback import verify_groom_rollback
from v410_live_pointcache import verify_pointcache


def _expect_error(error, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except error as exc:
        return str(exc)
    raise AssertionError(f"{fn.__name__} unexpectedly succeeded")


def _memory_checks(obj, mod, attach):
    from unittest.mock import patch
    from angelo_agent import ipc_pointcache as ipc
    from angelo_agent.studios.sim_pipeline import ptcache_mem_backup as memory

    pc = mod.point_cache
    pc.frame_start, pc.frame_end = 1, 5
    with bpy.context.temp_override(active_object=obj, object=obj, point_cache=pc):
        assert "FINISHED" in bpy.ops.ptcache.bake(bake=True)
        assert "FINISHED" in bpy.ops.ptcache.free_bake()
    assert not pc.is_baked and memory.mem_cache_frame_count(pc) == 5, pc.info

    # R15-01. The native unbaked toggle clears its import directory before read-back.
    count = memory.mem_cache_frame_count
    with patch.object(memory, "mem_cache_frame_count", side_effect=[5, 5, 4]):
        error = _expect_error(RuntimeError, memory.snapshot_mem_cache, pc)
    assert "4/5" in error, error
    recovery = Path(error.split("preserved at ")[-1])
    assert memory.count_frame_bphys(memory._data_files(recovery)) == 5
    assert count(pc) == 5 and not pc.is_baked, pc.info
    memory._discard(recovery)
    attach()
    rec = json.loads(obj[ipc._PREV_CACHE_PROP])
    original = memory.cache_state(pc)
    assert rec["mem_expected_frames"] == 5, rec
    folder = Path(rec["mem_backup_dir"])
    missing = folder / rec["mem_manifest"][2]
    data = missing.read_bytes()
    missing.unlink()

    # R15-02/03/05. Refusal must leave the unbaked active slot completely alone.
    with bpy.context.temp_override(active_object=obj, object=obj, point_cache=pc):
        assert "FINISHED" in bpy.ops.ptcache.add()
    mod.point_cache.point_caches.active_index = 1
    active = mod.point_cache
    assert not active.is_baked
    before = memory.cache_state(active), active.is_outdated
    _expect_error(FileNotFoundError, ipc.restore_previous_ipc_cache, obj)
    assert mod.point_cache.point_caches.active_index == 1
    assert (memory.cache_state(active), active.is_outdated) == before
    missing.write_bytes(data)
    history = obj[ipc._PREV_CACHE_PROP]
    legacy = dict(rec["by_modifier"]["CLOTH:" + mod.name])
    for field in ("cache_slot_index", "attached_name", "attached_index", "attached_filepath"):
        legacy.pop(field)
    obj[ipc._PREV_CACHE_PROP] = json.dumps(legacy)
    _expect_error(ValueError, ipc.restore_previous_ipc_cache, obj)
    assert (memory.cache_state(active), active.is_outdated) == before
    obj[ipc._PREV_CACHE_PROP] = history
    # Lose one staged file after preflight. Blender still reports a successful disk toggle.
    native_import = memory.import_staged_memory

    def partial_import(target, staged, *args):
        (staged[0] / missing.name).unlink()
        native_import(target, staged, *args)

    with patch.object(memory, "import_staged_memory", side_effect=partial_import):
        error = _expect_error(RuntimeError, ipc.restore_previous_ipc_cache, obj)
    assert "4/5" in error and "rollback errors" not in error, error
    assert mod.point_cache.point_caches.active_index == 1
    after = memory.cache_state(mod.point_cache.point_caches[0])
    assert after == original, (after, original)
    assert missing.read_bytes() == data
    ipc.restore_previous_ipc_cache(obj)
    assert mod.point_cache.point_caches.active_index == 0
    assert not mod.point_cache.is_baked and count(mod.point_cache) == 5, mod.point_cache.info
    memory._discard(folder)
    # Free after a rebake follows the attachment chain to the original memory cache.
    attach()
    first_backup = Path(json.loads(obj[ipc._PREV_CACHE_PROP])["mem_backup_dir"])
    attach()
    ipc.free_ipc_modifier_cache(obj)
    assert count(mod.point_cache) == 5 and not mod.point_cache.is_baked
    memory._discard(first_backup)

    # The transaction copy and the attachment copy have separate lifetimes.
    from angelo_agent.studios.sim_pipeline import executor_rollback as rollback
    prior = obj[ipc._PREV_CACHE_PROP]
    snapshot = rollback._snapshot_cache_modifiers(obj)
    private = snapshot["phys_mods"][mod.name]["mem_bphys"][0]
    attach()
    current = obj[ipc._PREV_CACHE_PROP]
    attachment = Path(json.loads(current)["mem_backup_dir"])
    assert private != attachment
    with patch.object(memory, "import_staged_memory", side_effect=partial_import):
        error = _expect_error(RuntimeError, rollback._restore_cache_modifiers, obj, snapshot)
    assert "4/5" in error and str(private) in error, error
    assert obj[ipc._PREV_CACHE_PROP] == current and mod.point_cache.use_external
    assert private.is_dir() and attachment.is_dir()
    rollback._restore_cache_modifiers(obj, snapshot)
    assert count(mod.point_cache) == 5 and obj[ipc._PREV_CACHE_PROP] == prior
    assert not private.exists() and not attachment.exists()


def _disk_checks(scene, obj, mod, attach, root):
    from unittest.mock import patch
    from angelo_agent import ipc_pointcache as ipc
    from angelo_agent.deformable_solver_helpers import bake_sim_frames_to_object
    from angelo_agent.studios.sim_pipeline import executor, executor_rollback as rollback
    from angelo_agent.studios.sim_pipeline import ptcache_mem_backup as memory

    # R15-04. Two slots on the same modifier share one internal disk directory and index.
    folder = root / "blendcache_slots"
    folder.mkdir(exist_ok=True)
    for i, name in enumerate(("Left", "Right")):
        mod.point_cache.point_caches.active_index = i
        pc = mod.point_cache
        pc.use_disk_cache = True
        pc.name, pc.index = name, 0
        (folder / f"{name}_000001_00.bphys").write_bytes(name.encode())
        attach()
    mod.point_cache.point_caches.active_index = 0
    pc = mod.point_cache
    pc.index = 1
    mismatch = memory.cache_state(pc)
    _expect_error(ValueError, ipc.free_ipc_modifier_cache, obj)
    _expect_error(ValueError, attach)
    assert memory.cache_state(pc) == mismatch
    pc.index = 0
    attach()
    ipc.free_ipc_modifier_cache(obj)
    assert pc.name == "Left" and not pc.use_external
    for name in ("Left", "Right"):
        assert (folder / f"{name}_000001_00.bphys").read_bytes() == name.encode()

    # R15-06/07. A transient inventory failure aborts. A failed atomic replacement keeps both versions.
    target = folder / "Left_000001_00.bphys"
    with patch.object(os, "listdir", side_effect=PermissionError("cannot enumerate")):
        _expect_error(PermissionError, rollback._snapshot_cache_modifiers, obj)
    assert target.read_bytes() == b"Left"
    snap = rollback._snapshot_cache_modifiers(obj)
    target.write_bytes(b"after bake")
    with patch.object(os, "replace", side_effect=OSError(28, "disk full")):
        error = _expect_error(OSError, rollback._restore_cache_modifiers, obj, snap)
    backup = snap["phys_mods"][mod.name]["bphys"][str(target.resolve())][1]
    assert str(backup) in error and backup.read_bytes() == b"Left" and target.read_bytes() == b"after bake"
    rollback._restore_cache_modifiers(obj, snap)
    assert target.read_bytes() == b"Left"
    assert not backup.parent.exists()

    # R15-08. A Cloth modifier with the PC2 display name is still a Cloth modifier.
    mod.name = "Angelo_SimCache"
    uid = mod.persistent_uid
    snap = rollback._snapshot_cache_modifiers(obj)
    _expect_error(ValueError, bake_sim_frames_to_object, obj, scene, [np.zeros((4, 3))],
                  bake_mode="POINT_CACHE_PC2", cache_dir=str(root))
    executor._strip_intermediate_sim_mods(obj, {"cache_mods": snap})
    rollback._restore_cache_modifiers(obj, snap)
    assert obj.modifiers["Angelo_SimCache"].persistent_uid == uid and mod.type == "CLOTH"
    assert not list(root.glob("*.pc2"))

    # On a late rename failure neither a new playback modifier nor a new rest key may survive.
    mod.name = "Fabric"
    with patch.object(os, "replace", side_effect=OSError(28, "disk full")):
        _expect_error(OSError, bake_sim_frames_to_object, obj, scene, [np.zeros((4, 3))],
                      bake_mode="POINT_CACHE_PC2", cache_dir=str(root))
    assert obj.data.shape_keys is None and obj.modifiers.get("Angelo_SimCache") is None
    assert not list(root.glob("*.pc2*"))


def _publication_checks(scene, obj, root):
    from unittest.mock import patch
    from angelo_agent.studios.airflow import cache
    from angelo_agent.studios.sim_pipeline import executor, executor_rollback as rollback, ops

    # R15-09. A small AGAF file has a durable sibling even if rollback itself hits ENOSPC.
    original = rollback.snapshot_scene_air_props(scene)
    staged, live = root / "incoming.tmp", root / "cache.agaf"
    live.write_bytes(cache.MAGIC + b"before")
    staged.write_bytes(cache.MAGIC + b"after")
    published = []
    executor._publish_deferred_air([({"tmp_path": staged, "path": live}, scene)], published)
    backup = published[0][2]
    assert backup.parent == live.parent and backup.read_bytes() == cache.MAGIC + b"before"
    with patch.object(os, "replace", side_effect=OSError(28, "disk full")):
        error = _expect_error(
            RuntimeError, executor._rollback_transaction, ValueError("quality gate"), scene=scene,
            prev_scene_air=original, deferred_air=[], published_air_rb=published, abort_deferred_fn=list.clear,
        )
    assert "published_air" in error and str(backup) in error
    assert rollback.snapshot_scene_air_props(scene) == original
    assert live.read_bytes() == cache.MAGIC + b"after"
    executor._rollback_published_air(published)
    assert not backup.exists() and live.read_bytes() == cache.MAGIC + b"before"

    # R15-10. Fail during snapshot acquisition with both missing and already-present scene keys.
    hair = bpy.data.curves.new("RollbackGroom", "CURVE")
    groom = bpy.data.objects.new("RollbackGroom", hair)
    scene.collection.objects.link(groom)
    try:
        for subject, kind, socket, method in (
            (obj, "GARMENT_INPUT", "garment", "snapshot_garment_state"),
            (groom, "HAIR_GROOM", "hair", "snapshot_hair_state"),
        ):
            ir = {
                "schema_version": 1, "graph_id": "snapshot", "revision": 1,
                "nodes": [
                    {"id": "target", "type": kind, "params": {"object": subject.name}},
                    {"id": "air", "type": "AIR_DOMAIN", "params": {"enabled": True}},
                    {"id": "solve", "type": "COUPLED_IPC_SOLVE", "params": {"frames": 2}},
                ],
                "links": [
                    {"from_node": "target", "from_socket": "geometry", "to_node": "solve", "to_socket": socket},
                    {"from_node": "air", "from_socket": "airflow", "to_node": "solve", "to_socket": "airflow"},
                ],
            }

            def fail_snapshot(_subject):
                for key in rollback.SCENE_AIR_CACHE_KEYS:
                    scene[key] = "interrupted"
                raise OSError("snapshot failed")

            with patch.object(executor, "read_scene_pipeline_ir", return_value=ir), \
                    patch.object(executor, method, side_effect=fail_snapshot), \
                    patch.object(ops, "sync_ir_airflow_to_scene") as sync:
                _expect_error(OSError, executor.execute_pipeline_graph, scene)
                sync.assert_not_called()
            assert rollback.snapshot_scene_air_props(scene) == original
    finally:
        bpy.data.objects.remove(groom, do_unlink=True)
        bpy.data.curves.remove(hair)
        rollback.restore_scene_air_props(scene, original)


def verify_cache_transactions(scene):
    from unittest.mock import patch
    from angelo_agent import ipc_pointcache as ipc
    from angelo_agent.studios.sim_pipeline import ptcache_mem_backup as memory

    previous = bpy.context.window.scene
    bpy.context.window.scene = scene
    mesh = bpy.data.meshes.new("Rollback")
    coords = np.array([[0, 0, 2], [0.5, 0, 2], [0.5, 0.5, 2], [0, 0.5, 2]], dtype=np.float32)
    mesh.from_pydata(coords.tolist(), [], [[0, 1, 2, 3]])
    obj = bpy.data.objects.new("Rollback", mesh)
    scene.collection.objects.link(obj)
    mod = obj.modifiers.new("Fabric", "CLOTH")
    start, end, frame = scene.frame_start, scene.frame_end, scene.frame_current
    try:
        scene.frame_start, scene.frame_end = 1, 5
        scene.frame_set(1)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bpy.ops.wm.save_as_mainfile(filepath=str(root / "slots.blend"))

            def attach():
                return ipc._attach_blender_modifier_cache(
                    obj, scene, [coords], [np.zeros_like(coords)], mod=mod, cache_dir=str(root))

            with patch.object(memory, "mem_backup_root", return_value=root):
                _memory_checks(obj, mod, attach)
                _disk_checks(scene, obj, mod, attach, root)
                _publication_checks(scene, obj, root)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        scene.frame_start, scene.frame_end = start, end
        scene.frame_set(frame)
        bpy.context.window.scene = previous


def run_e2e():
    report = {"ok": False, "tracks": {}}
    _clear_scene()
    scene = bpy.context.scene
    layer = bpy.context.view_layer

    verify_airflow(layer, report, scene)
    verify_tailor(report)
    fs_init, layer, mpr, orig_co, orig_f_cnt, orig_v_cnt, pn_init, scene, sheet = verify_refinement()
    _boom_after_clear, _make_two_tri_loose = verify_refine_rollback(layer, scene)
    ss_ipc_air = verify_refine_animation(
        _boom_after_clear, _make_two_tri_loose, fs_init, layer, mpr, orig_co, orig_f_cnt, orig_v_cnt, pn_init,
        report, scene, sheet,
    )
    _mutating_warn_solver, nt = verify_pipeline(layer, scene)
    # H. Re-Audit #3 P0 & P1 live Blender regressions!
    # H1 (P0-01): Retessellation-safe Tailor seam remapping (45 mm -> 30 mm -> 25 mm) NEVER binds intra-panel stitches!
    sc_r3 = bpy.data.scenes.new("AngeloReAudit3Scene")
    try:
        _vert_panel_map, h_obj = verify_retessellation(_mutating_warn_solver, sc_r3)
        verify_graph_rollback(_vert_panel_map, h_obj, sc_r3)
        verify_groom_rollback(sc_r3)
        verify_cache_transactions(sc_r3)
        verify_pointcache(sc_r3)
    finally:
        bpy.data.scenes.remove(sc_r3)

    report["tracks"]["track4_sim_pipeline_and_audit_fixes"] = {
        "node_tree_idname": nt.bl_idname,
        "node_count": len(nt.nodes),
        "fv_refine_rebuild_ok": True,
        "direct_readonly_ops_verified": 3,
        "reaudit_regressions_verified": True,
        "reaudit3_regressions_verified": True,
        "reaudit4_regressions_verified": True,
        "reaudit5_regressions_verified": True,
        "reaudit6_regressions_verified": True,
        "reaudit7_regressions_verified": True,
        "reaudit8_regressions_verified": True,
        "reaudit9_regressions_verified": True,
        "reaudit10_regressions_verified": True,
        "reaudit15_cache_transactions_verified": True,
    }
    print("Cache and pipeline checks complete", airflow_backend_summary(), flush=True)
    if sys.platform == "darwin":
        assert "METAL" in ss_ipc_air["coupled_airflow_native"]["backends"]
    report["ok"] = True

    out_path = os.environ.get("ANGELO_E2E_REPORT")
    if out_path:
        Path(out_path).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("TAILOR_AIRFLOW_IPC_E2E_REPORT:", json.dumps(report))
    print("ANGELO_TAILOR_AIRFLOW_IPC_E2E_OK")


if __name__ == "__main__":
    run_e2e()
