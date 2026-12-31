# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3 E2E suite for v4.1.0 Jolt 5.6.0 Rigid Bodies, .bphys Caching & Bonded Destruction."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import bmesh  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-jolt-physics-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "jolt-physics.json"

sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    agent_catalog_readonly,
    jolt_physics_bridge,
    jolt_physics_ops,
    native_programs as native,
    refusal_codes,
    scene_queries as queries,
    scene_settings,
    system_readiness,
    ui,
)
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, commit_qa_job  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def _win():
    return bpy.context.window_manager.windows[0]


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")
    sys.stderr.write(f"  [jolt-e2e] {name}: ok\n")
    sys.stderr.flush()


def _clear_scene():
    if bpy.context.scene.rigidbody_world is not None:
        bpy.ops.rigidbody.world_remove()
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for act in list(bpy.data.actions):
        if act.users == 0:
            bpy.data.actions.remove(act)


def _add_box(name, loc, scale=(0.5, 0.5, 0.5)):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    ob.scale = scale
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.view_layer.update()
    return ob


def _add_concave_l(name, loc):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.6)
    bm2 = bmesh.new()
    bmesh.ops.create_cube(bm2, size=0.6)
    for v in bm2.verts:
        v.co.x += 0.55
        v.co.z -= 0.35
    me2 = bpy.data.meshes.new("_tmp_l")
    bm2.to_mesh(me2)
    bm2.free()
    bm.from_mesh(me2)
    bpy.data.meshes.remove(me2)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.view_layer.update()
    return ob


def _binding(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(_win(), obj)}


def _scene_binding():
    s = scene_settings.execute(_win(), {})
    return {"handle": s["handle"], "revision": s["revision"]}


def _begin_program(operations, writes=(), scene=False, mode="APPLY"):
    w = _win()
    queries.invalidate(w)
    write_set = [_binding(o) for o in writes] + ([_scene_binding()] if scene else [])
    args = validate_call("angelo_scene_program", {
        "mode": mode, "read_set": [], "write_set": write_set, "operations": operations,
    })
    job = native.begin(w, "angelo_scene_program", args)
    res = {}
    for _ in range(400):
        res = job.poll()
        if res.get("final") or res.get("ready_to_commit"):
            break
    return job, res


def main():
    qa_report = {"checks": {}}
    try:
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        bpy.utils.register_class(commit_operator(qa_report))

        # 1. Readiness, ABI v2 & scene_settings live telemetry
        be = jolt_physics_bridge.jolt_backend_info()
        check("jolt_backend_available", be.get("available") and be.get("abi_version") == jolt_physics_bridge.ABI_VERSION, be)
        sr = system_readiness.components_readiness()
        check("system_readiness_jolt", sr["optional_backends"]["jolt_rigid_body"]["available"] and sr["optional_backends"]["jolt_rigid_body"]["abi_version"] == 2, sr["optional_backends"]["jolt_rigid_body"])
        cs = system_readiness.compact_capabilities_summary()
        check("compact_capabilities_jolt", cs.get("jolt_rigid_body_ready") is True and cs.get("jolt_cpu_threads", 0) >= 1, cs)
        ss = scene_settings.execute(_win(), {})
        check("scene_settings_jolt", ss.get("jolt_rigid_body", {}).get("available") is True, ss.get("jolt_rigid_body"))
        check("scene_jolt_settings_registered", hasattr(bpy.context.scene, "angelo_jolt"))

        # 2. Read-only INSPECT_JOLT sanitization & strict stale-handle refusal
        ro = agent_catalog_readonly.execute_read_only_program(
            _win(),
            {"operations": [{"kind": "multiphysics_coupled_sim", "target": _scene_binding()["handle"], "parameters": {"operation": "INSPECT_JOLT"}}]},
        )
        ins_res = ro["operation_results"][0]["result"]
        check("readonly_inspect_jolt", ro is not None and ro.get("read_only") is True and ins_res["backend"]["available"], ro)
        check("inspect_jolt_sanitized_no_path", "library_path" not in ins_res["backend"], ins_res["backend"])
        stale_refused = False
        try:
            agent_catalog_readonly.execute_read_only_program(
                _win(),
                {"operations": [{"kind": "multiphysics_coupled_sim", "target": _scene_binding()["handle"],
                                 "parameters": {"operation": "INSPECT_JOLT", "rigid_objects": ["obj:DoesNotExist999"]}}]},
            )
        except refusal_codes.RefusalError:
            stale_refused = True
        check("inspect_jolt_refuses_stale_handle", stale_refused)

        # 3. Staged BAKE_WORLD (POINT_CACHE): zero disk writes during PREVIEW, live .bphys playback on COMMIT!
        _clear_scene()
        scene = bpy.context.scene
        scene.frame_start = 1
        scene.frame_end = 30
        bpy.ops.rigidbody.world_add()
        rbw = scene.rigidbody_world
        rbw.point_cache.frame_start = 1
        rbw.point_cache.frame_end = 30

        floor = _add_box("Floor", (0.0, 0.0, -0.5), (10.0, 10.0, 0.5))
        box_a = _add_box("BoxA", (0.0, 0.0, 2.5), (0.4, 0.4, 0.4))
        concave = _add_concave_l("ConcaveL", (2.0, 0.0, 2.2))

        for ob, rtype, shape in ((floor, "PASSIVE", "MESH"), (box_a, "ACTIVE", "BOX"), (concave, "ACTIVE", "MESH")):
            bpy.context.view_layer.objects.active = ob
            bpy.ops.rigidbody.object_add(type=rtype)
            ob.rigid_body.collision_shape = shape

        import shutil
        bw_cache_root = OUT / "staged_bw_cache"
        shutil.rmtree(bw_cache_root, ignore_errors=True)
        bw_prev_job, bw_prev = _begin_program(
            [{"kind": "multiphysics_coupled_sim", "target": _scene_binding()["handle"],
              "parameters": {"operation": "BAKE_WORLD", "bake_mode": "POINT_CACHE", "cache_dir": str(bw_cache_root)}}],
            scene=True, mode="PREVIEW",
        )
        check("staged_bake_world_preview_ok", bw_prev.get("status") == "preview" or bw_prev.get("final"), bw_prev)
        check("staged_bake_world_preview_no_disk_write", not bw_cache_root.exists() and not rbw.point_cache.use_external, str(bw_cache_root))

        bw_job, bw_poll = _begin_program(
            [{"kind": "multiphysics_coupled_sim", "target": _scene_binding()["handle"],
              "parameters": {"operation": "BAKE_WORLD", "bake_mode": "POINT_CACHE", "cache_dir": str(bw_cache_root)}}],
            scene=True, mode="APPLY",
        )
        check("staged_bake_world_ready", bw_poll.get("ready_to_commit"), bw_poll)
        cm_bw = commit_qa_job(bw_job)
        check("staged_bake_world_commit_ok", "FINISHED" in cm_bw and bw_job.result.get("status") == "committed", cm_bw)
        check("staged_bake_world_external_bound", rbw.point_cache.use_external is True and bw_cache_root.exists(), rbw.point_cache.filepath)
        meta = json.loads(str(scene.get(jolt_physics_ops.JOLT_META_PROP, "{}")))
        check("jolt_decomposed_concave", meta.get("decomposed_concave_bodies", 0) >= 1, meta)

        # Verify Blender's native rigid-body timeline evaluation reads our .bphys cache and drops BoxA onto Floor.
        scene.frame_set(1)
        z_start = float(box_a.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_translation().z)
        scene.frame_set(28)
        z_end = float(box_a.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_translation().z)
        check("bphys_live_playback_moved", z_end < z_start - 1.2 and z_end > 0.1, f"z_start={z_start:.3f}, z_end={z_end:.3f}")

        # Free & restore cache round-trip + delete_files option
        check("op_jolt_free_cache", "FINISHED" in bpy.ops.angelo.jolt_free_cache("EXEC_DEFAULT", True))
        check("rbw_cache_freed", rbw.point_cache.use_external is False)
        check("op_jolt_restore_cache", "FINISHED" in bpy.ops.angelo.jolt_restore_cache("EXEC_DEFAULT", True))

        # 4. Non-destructive KEYFRAMES bake (preserves drivers/NLA/user Action + plays through active RBW) + Reset Rest
        scene.frame_set(1)
        user_act = bpy.data.actions.new("UserKeepAction")
        ad = box_a.animation_data_create()
        ad.action = user_act
        nla_track = ad.nla_tracks.new()
        nla_track.name = "UserKeepNLA"
        drv = box_a.driver_add("scale", 0)
        drv.driver.expression = "0.4"
        check("op_jolt_bake_keyframes", "FINISHED" in bpy.ops.angelo.jolt_bake_world("EXEC_DEFAULT", True, bake_mode="KEYFRAMES"))
        check("keyframes_copy_on_write_action", box_a.animation_data.action is not None and box_a.animation_data.action.name != "UserKeepAction")
        check("keyframes_sets_kinematic_for_playback", box_a.rigid_body.kinematic is True)
        scene.frame_set(26)
        z_kf = float(box_a.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.to_translation().z)
        check("keyframes_live_rbw_playback_matches", z_kf < 1.2 and z_kf > 0.1, f"z_kf={z_kf:.3f}")
        scene.frame_set(1)
        check("op_jolt_reset_rest", "FINISHED" in bpy.ops.angelo.jolt_reset_rest("EXEC_DEFAULT", True))
        check("rest_pose_restored", abs(float(box_a.location.z) - 2.5) < 1e-4, box_a.location)
        check("rest_restores_kinematic_flag", box_a.rigid_body.kinematic is False)
        check("rest_preserves_user_action", box_a.animation_data is not None and box_a.animation_data.action == user_act)
        check("rest_preserves_driver_and_nla", len(box_a.animation_data.drivers) == 1 and len(box_a.animation_data.nla_tracks) == 1)

        # 5. Blender property parity: scene.use_gravity=False, rbo.enabled=False, animated kinematic handoff, GENERIC_SPRING ang
        _clear_scene()
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 20
        scene.use_gravity = False
        bpy.ops.rigidbody.world_add()
        rbw = scene.rigidbody_world
        rbw.point_cache.frame_start, rbw.point_cache.frame_end = 1, 20
        zbox = _add_box("ZeroGBox", (0.0, 0.0, 3.0), (0.3, 0.3, 0.3))
        bpy.context.view_layer.objects.active = zbox
        bpy.ops.rigidbody.object_add(type="ACTIVE")
        res_zg = jolt_physics_ops.bake_jolt_rigid_body_world(scene, bake_mode="APPLY_FRAME", frames=15)
        check("zero_gravity_stays_floating", abs(float(zbox.location.z) - 3.0) < 1e-3, (zbox.location, res_zg))
        scene.use_gravity = True

        # Animated kinematic->dynamic handoff (frames 1..8 moving +X, released at frame 9!)
        _clear_scene()
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 24
        bpy.ops.rigidbody.world_add()
        rbw = scene.rigidbody_world
        rbw.point_cache.frame_start, rbw.point_cache.frame_end = 1, 24
        ball = _add_box("HandoffBox", (0.0, 0.0, 4.0), (0.25, 0.25, 0.25))
        bpy.context.view_layer.objects.active = ball
        bpy.ops.rigidbody.object_add(type="ACTIVE")
        ball.rigid_body.kinematic = True
        ball.location = (0.0, 0.0, 4.0)
        ball.keyframe_insert("location", frame=1)
        ball.rigid_body.keyframe_insert("kinematic", frame=1)
        ball.location = (2.0, 0.0, 4.0)
        ball.keyframe_insert("location", frame=8)
        ball.rigid_body.keyframe_insert("kinematic", frame=8)
        ball.rigid_body.kinematic = False
        ball.rigid_body.keyframe_insert("kinematic", frame=9)
        res_ho = jolt_physics_ops.bake_jolt_rigid_body_world(scene, bake_mode="APPLY_FRAME", frames=24)
        check("animated_kinematic_handoff_launches_and_falls", float(ball.location.x) > 3.0 and float(ball.location.z) < 3.0, (ball.location, res_ho))

        # 6. Non-uniform scaled Material Fracture with materials, UVs, intact source preservation & keyframed shards
        _clear_scene()
        scene = bpy.context.scene
        scene.frame_start, scene.frame_end = 1, 30
        wall = _add_box("ConcreteWall", (0.0, 0.0, 0.5), (1.2, 0.25, 0.5))
        mat = bpy.data.materials.new("WallConcreteMat")
        wall.data.materials.append(mat)
        orig_wall_polys = len(wall.data.polygons)
        mf_job, mf_poll = _begin_program(
            [{
                "kind": "material_fracture_sim",
                "target": queries.object_handle(wall),
                "parameters": {
                    "material_type": "CONCRETE_RUBBLE",
                    "solver_mode": "JOLT",
                    "shard_count": 10,
                    "seed": 7,
                    "impact_point": [0.0, 0.0, 0.5],
                    "impact_impulse_ns": 650.0,
                    "field_radius": 1.8,
                    "glue_strength_mpa": 1.2,
                    "sim_frames": 18,
                    "ground_z": 0.0,
                    "explode_preview": 0.0,
                    "separate_shards": True,
                    "bake_keyframes": True,
                },
            }],
            writes=(wall,),
        )
        check("material_fracture_ready_to_commit", mf_poll.get("ready_to_commit"), mf_poll)
        cm_mf = commit_qa_job(mf_job)
        check("material_fracture_commit_ok", "FINISHED" in cm_mf and mf_job.result.get("status") == "committed", (cm_mf, mf_job.result))
        op0 = (mf_job.result.get("operation_results") or [{}])[0]
        mf = op0.get("material_fracture") or (op0.get("result") or {}).get("material_fracture") or {}
        check("material_fracture_uses_jolt", mf.get("solver") == "JOLT_5_6" and mf.get("shard_count", 0) >= 6, mf)
        check("material_fracture_bonds_broke", mf.get("broken_bonds", 0) > 0, mf)
        shards_created = [o for o in bpy.data.objects if o.name.startswith("ConcreteWall_Shard_")]
        check("material_fracture_keyframed_shards", len(shards_created) >= 6 and shards_created[0].animation_data is not None, len(shards_created))
        check("material_fracture_preserves_intact_source", len(wall.data.polygons) == orig_wall_polys and wall.hide_viewport is True)
        check("material_fracture_copies_material_and_uvs", len(shards_created[0].data.materials) == 1 and len(shards_created[0].data.uv_layers) >= 1)

        # 7. Staged angelo_scene_program PREVIEW isolation + COMMIT with multiphysics_coupled_sim(solver_mode="JOLT")
        _clear_scene()
        c1 = _add_box("DropCube1", (0.0, 0.0, 2.0), (0.3, 0.3, 0.3))
        c2 = _add_box("DropCube2", (0.0, 0.0, 2.65), (0.3, 0.3, 0.3))
        mp_job, mp_poll = _begin_program(
            [{
                "kind": "multiphysics_coupled_sim",
                "target": _scene_binding()["handle"],
                "parameters": {
                    "operation": "SIMULATE",
                    "rigid_objects": [queries.object_handle(c1), queries.object_handle(c2)],
                    "solver_mode": "JOLT",
                    "bonded_destruction": True,
                    "glue_strength_mpa": 0.5,
                    "impact_point": [0.0, 0.0, 2.3],
                    "impact_impulse_ns": 120.0,
                    "frames": 16,
                    "substeps": 4,
                    "ground_z": 0.0,
                    "bake_keyframes": True,
                },
            }],
            writes=(c1, c2),
            scene=True,
        )
        check("staged_preview_ok", mp_poll.get("ready_to_commit"), mp_poll)
        check("staged_preview_isolated", abs(float(c1.location.z) - 2.0) < 1e-4, c1.location)
        cm_mp = commit_qa_job(mp_job)
        check("staged_commit_ok", "FINISHED" in cm_mp and mp_job.result.get("status") == "committed", (cm_mp, mp_job.result))
        mp_op0 = (mp_job.result.get("operation_results") or [{}])[0]
        mp_res = mp_op0.get("result") or mp_op0
        check("staged_commit_used_jolt", mp_res.get("backend") == "JOLT_5_6" and mp_res.get("broken_bonds_total", 0) >= 1, mp_res)
        scene = bpy.context.scene
        scene.frame_set(1)
        z_f1 = float(c1.location.z)
        scene.frame_set(16)
        z_f16 = float(c1.location.z)
        check("staged_commit_moved_and_keyed", abs(z_f1 - 2.0) < 0.05 and abs(z_f16 - 2.0) > 0.3 and c1.animation_data is not None, f"z_f1={z_f1:.3f}, z_f16={z_f16:.3f}")

        REPORT.write_text(json.dumps({"ok": True, "checks": RESULTS}, indent=2), encoding="utf-8")
        print("ANGELO_JOLT_PHYSICS_E2E_OK", flush=True)
    except Exception:
        REPORT.write_text(json.dumps({"ok": False, "checks": RESULTS, "traceback": traceback.format_exc()}, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)
    finally:
        native.cleanup_all()


if __name__ == "__main__":
    main()
