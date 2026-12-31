# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender fixtures for airflow."""

import suite_isolation  # noqa: F401

import bpy
import json
import numpy as np
import sys
import tempfile
from pathlib import Path
from angelo_agent import deformable_solver_ops, ipc_physics_ops, multiphysics_ops
from angelo_agent.studios.airflow.bridge import airflow_backend_summary
from angelo_agent.studios.hair_dynamics.ops import apply_hair_dynamics_sim
from v410_live_fixture import _LiveCtx, _make_closed_box, _make_grid_mesh, _make_hair_curves
from v410_live_publication import verify_publication


def verify_airflow(layer, report, scene):
    # =========================================================================
    # TRACK 1: Two-Way Coupled Airflow + Mesh/Cone Nozzles + Cloth + Hair + Flow View
    # =========================================================================
    air_caps = airflow_backend_summary()
    assert air_caps["available"], f"Coupled airflow native backend unavailable: {air_caps}"

    cloth = _make_grid_mesh("AirCloth", nx=6, ny=6, sx=0.5, sy=0.5, z=0.45, pin_row=True)
    noz_box = _make_closed_box("WindNozzleBox", size=0.25, loc=(0.0, 0.0, 0.15))
    hair = _make_hair_curves("AirHair", n_strands=6, pts_per=6)
    layer.update()
    ctx = _LiveCtx(scene, layer)

    with tempfile.TemporaryDirectory() as td:
        cache_path = str(Path(td) / "e2e_airflow.agaf")
        air_cfg = {
            "enabled": True,
            "preset": "CUSTOM",
            "cell_size_m": 0.08,
            "air_density": 1.225,
            "ambient_wind": [0.0, 0.0, 0.5],
            "two_way": True,
            "substeps": 2,
            "pressure_iters": 36,
            "cache_path": cache_path,
            "flow_view_mode": "STREAMLINES",
            "nozzles": [
                {
                    "id": "mesh_jet", "shape": "MESH", "object": noz_box.name,
                    "velocity_mps": [0.0, 0.0, 14.0], "velocity_space": "WORLD", "strength": 1.0,
                },
            ],
            "recipes": [{
                "parameter": "nozzle_strength", "output_node": "s",
                "nodes": [{"id": "s", "op": "CONSTANT", "value": 1.0}],
            }],
        }

        # Read-only recipe & domain preview
        rec_r = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "INSPECT_RECIPE", "cloth_objects": [cloth.name], "airflow": air_cfg},
        })
        assert rec_r["target_read_only"] and rec_r["binding_count"] == 1
        dom_r = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "DOMAIN_PREVIEW", "cloth_objects": [cloth.name], "airflow": air_cfg},
        })
        assert dom_r["target_read_only"] and dom_r["domain"]["total_cells"] > 500

        # Coupled Exact IPC cloth + two-way airflow (upward jet lifts silk strongly above initial rest height!).
        z_before = np.array([v.co.z for v in cloth.data.vertices], dtype=np.float64)
        ipc_air = ipc_physics_ops.run_ipc_deformable_simulation(
            cloth, scene, role="CLOTH", pin_group="angelo_pin",
            fabric_preset="SILK_CHIFFON", frames=6, gravity_z=-2.0,
            bake_mode="SHAPE_KEYS", airflow=air_cfg, view_layer=layer,
        )
        assert "coupled_airflow" in ipc_air
        assert ipc_air["coupled_airflow"]["max_impulse_balance_rel"] < 1e-4
        assert ipc_air["ipc_crossing_pairs_final"] == 0
        sk_z_means = [
            float(np.mean([v.co.z for v in kb.data]))
            for kb in cloth.data.shape_keys.key_blocks[1:]
            if kb.name.startswith("AngeloSim_F")
        ]
        assert sk_z_means and max(sk_z_means) > float(z_before.mean()) + 0.05, (
            f"Upward jet did not lift silk cloth: before={z_before.mean():.4f} peak={max(sk_z_means) if sk_z_means else 0:.4f}"
        )
        assert Path(cache_path).is_file()

        # Bake Flow View Streamlines & Speed Slice objects from AGAF cache
        fv_lines = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "BAKE_FLOW_VIEW", "flow_frame": 2,
                           "airflow": {**air_cfg, "flow_view_mode": "STREAMLINES"}},
        })
        assert fv_lines["object_name"] in scene.objects and scene.objects[fv_lines["object_name"]].type == "CURVE"
        fv_slice = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "BAKE_FLOW_VIEW", "flow_frame": 2,
                           "airflow": {**air_cfg, "flow_view_mode": "SLICE_SPEED"}},
        })
        slice_obj = scene.objects[fv_slice["object_name"]]
        assert slice_obj.type == "MESH" and "angelo_flow_speed" in slice_obj.data.attributes

        # P0-11: Flow View must NEVER delete an unrelated user object lacking angelo_flow_view ownership.
        user_obj = _make_closed_box("UserGuardBox", size=0.1, loc=(1.0, 1.0, 0.0))
        from angelo_agent.studios.airflow.flow_view import bake_flow_view_objects
        old_name = fv_slice["object_name"]
        bpy.data.objects.remove(slice_obj, do_unlink=True)
        user_obj.name = old_name
        fv_slice2 = bake_flow_view_objects(scene, cache_path, frame=2, mode="SLICE_SPEED")
        assert fv_slice2["object_name"] != old_name and old_name in scene.objects
        bpy.data.objects.remove(scene.objects[fv_slice2["object_name"]], do_unlink=True)
        bpy.data.objects.remove(user_obj, do_unlink=True)

        # P1-01 & P1-04: CONFIGURE -> standalone airflow SIMULATE works; rigid & FAST_DEFORMABLE + airflow refuse;
        # read-only INSPECT_FLOW causes ZERO scene property mutation; TRACERS & CELLS bake distinct objects!
        uid_prop = "angelo_airflow_scene_uid"
        if uid_prop in scene:
            del scene[uid_prop]
        if "angelo_airflow_cache_v1" in scene:
            del scene["angelo_airflow_cache_v1"]
        insp_ro = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "INSPECT_FLOW"},
        })
        assert insp_ro["target_read_only"] is True
        assert uid_prop not in scene, "Read-only INSPECT_FLOW must NOT mutate scene UID property!"

        # Bake distinct TRACERS (R2-NEW-07: honors exact tracer_count=8, no clamp to 48!), CELLS & SLICE_ARROWS (P2 #3)!
        fv_arr = bake_flow_view_objects(scene, cache_path, frame=2, mode="SLICE_ARROWS")
        assert fv_arr["mode"] == "SLICE_ARROWS" and fv_arr.get("arrow_count", 0) > 0, f"Expected SLICE_ARROWS arrows > 0, got {fv_arr}"
        bpy.data.objects.remove(scene.objects[fv_arr["object_name"]], do_unlink=True)
        fv_tr = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "BAKE_FLOW_VIEW", "flow_frame": 2,
                           "airflow": {**air_cfg, "flow_view_mode": "TRACERS", "tracer_count": 8}},
        })
        fv_ce = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "BAKE_FLOW_VIEW", "flow_frame": 2,
                           "airflow": {**air_cfg, "flow_view_mode": "CELLS"}},
        })
        assert fv_tr["mode"] == "TRACERS" and fv_tr["object_name"] in scene.objects
        assert len(scene.objects[fv_tr["object_name"]].data.splines) == 8, "TRACERS must honor exact tracer_count=8"
        assert fv_ce["mode"] == "CELLS" and fv_ce["object_name"] in scene.objects
        assert fv_tr["object_name"] != fv_ce["object_name"] and fv_tr["object_name"] != fv_lines["object_name"]

        # P0-11: Save As stale persisted explicit cache_path protection!
        from angelo_agent.studios.airflow.ops import resolve_scene_airflow_config
        from angelo_agent.studios.airflow.spec import AIRFLOW_RECIPE_PROP
        multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "CONFIGURE", "airflow": {"enabled": True, "cache_path": str(Path(td) / "old_file.agaf")}},
        })
        persisted = json.loads(str(scene[AIRFLOW_RECIPE_PROP]))
        persisted["doc_path"] = "/nonexistent/prior_document_AA.blend"
        scene[AIRFLOW_RECIPE_PROP] = json.dumps(persisted)
        resolved_after_save_as = resolve_scene_airflow_config(scene)
        assert not resolved_after_save_as.get("cache_path"), "Save As must strip stale persisted explicit cache_path"

        # P0-11: existing valid published AGAF cache MUST NOT be overwritten if structural bake throws!
        orig_bytes = Path(cache_path).read_bytes()
        from unittest.mock import patch as _patch
        bake_failed = False
        with _patch("angelo_agent.ipc_cloth_bake.bake_sim_frames_to_object", side_effect=RuntimeError("injected bake error")):
            try:
                ipc_physics_ops.run_ipc_deformable_simulation(
                    cloth, scene, role="CLOTH", pin_group="angelo_pin",
                    fabric_preset="SILK_CHIFFON", frames=2, bake_mode="APPLY_FRAME",
                    airflow={**air_cfg, "ambient_wind": [5.0, 0.0, 0.0]}, view_layer=layer,
                )
            except RuntimeError:
                bake_failed = True
        assert bake_failed and Path(cache_path).read_bytes() == orig_bytes, "Published AGAF overwritten on failed bake!"

        # P1-05: multiphysics bake_keyframes=True starting at frame_current=40 writes keys at 40..42 (not 1..3)!
        mp_kf_cloth = _make_grid_mesh("MPKfCloth", nx=3, ny=3, sx=0.3, sy=0.3, z=0.4, pin_row=True)
        scene.frame_start = 1
        scene.frame_set(40)
        multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {
                "operation": "SIMULATE", "solver_mode": "IPC_EXACT", "cloth_objects": [mp_kf_cloth.name],
                "frames": 3, "bake_keyframes": True, "airflow": {**air_cfg, "cache_path": str(Path(td) / "mp_kf.agaf")},
            },
        })
        sk_names_mp = [k.name for k in mp_kf_cloth.data.shape_keys.key_blocks]
        assert "AngeloSim_F0040" in sk_names_mp and "AngeloSim_F0042" in sk_names_mp, f"Expected keys at 40..42, got {sk_names_mp}"
        scene.frame_set(1)
        bpy.data.objects.remove(mp_kf_cloth, do_unlink=True)

        # P1-01 & Round 4 P1: staged CONFIGURE + staged coupled airflow publishes recipe & AGAF on commit and rolls back!
        from angelo_agent import v300_commit_hooks
        stage_sc = bpy.data.scenes.new("StageAirScene")
        class _StageCtx(_LiveCtx):
            def __init__(self, sc):
                super().__init__(sc, sc.view_layers[0])
                self.collection = sc.collection
                self.owned_ids = ()
                self.is_live_card = True
                self.track_id = "stage_track_r4"
            def resolve(self, ref):
                return self.aliases.get(ref) or self.scene.objects.get(str(ref).replace("obj:", ""))
        st_cloth = _make_grid_mesh("StageCloth", nx=3, ny=3, sx=0.3, sy=0.3, z=0.4, pin_row=True)
        stage_sc.collection.objects.link(st_cloth)
        st_noz = _make_closed_box("StageFan", size=0.2, loc=(0.0, 0.0, 0.1))
        stage_sc.collection.objects.link(st_noz)
        sctx = _StageCtx(stage_sc)
        sctx.aliases["$fan"] = st_noz
        st_cpath = str(Path(td) / "staged_commit_flow.agaf")
        multiphysics_ops.apply_multiphysics_coupled_sim(sctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "CONFIGURE", "airflow": {"enabled": True, "preset": "CUSTOM", "cell_size_m": 0.10, "ambient_wind": [1.0, 0.0, 0.0]}},
        })
        multiphysics_ops.apply_multiphysics_coupled_sim(sctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {
                "operation": "SIMULATE", "solver_mode": "IPC_EXACT", "cloth_objects": [st_cloth.name],
                "frames": 2, "airflow": {
                    "enabled": True, "preset": "CUSTOM", "cell_size_m": 0.10, "substeps": 1, "pressure_iters": 16,
                    "cache_path": st_cpath, "nozzles": [{"shape": "CONE", "object": "$fan", "velocity_mps": [0.0, 0.0, 6.0]}],
                },
            },
        })
        assert not Path(st_cpath).is_file(), "Staged airflow must NOT publish AGAF before commit!"
        class _FakeStage:
            extras = sctx.extras
            originals = {st_cloth.name: st_cloth}
            context = sctx
        uj_air = []
        v300_commit_hooks.apply(_FakeStage(), scene, undo_journal=uj_air)
        assert Path(st_cpath).is_file(), "Commit hook must publish staged AGAF cache to live destination!"
        assert AIRFLOW_RECIPE_PROP in scene
        for fn_rb in reversed(uj_air):
            fn_rb()
        assert not Path(st_cpath).is_file(), "Undo rollback must remove newly published AGAF cache!"
        bpy.data.scenes.remove(stage_sc)
        bpy.data.objects.remove(st_cloth, do_unlink=True)
        bpy.data.objects.remove(st_noz, do_unlink=True)

        # P1-04: multiphysics IPC_EXACT + enable_tearing=True + airflow MUST refuse explicitly!
        refused_tear = False
        try:
            multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
                "kind": "multiphysics_coupled_sim", "target": None,
                "parameters": {
                    "operation": "SIMULATE", "solver_mode": "IPC_EXACT", "enable_tearing": True,
                    "cloth_objects": [cloth.name], "frames": 2, "airflow": air_cfg,
                },
            })
        except ValueError:
            refused_tear = True
        assert refused_tear, "Expected explicit refusal for IPC_EXACT + enable_tearing + airflow"

        # R2-NEW-05: FAST_DEFORMABLE + refine_passes=2 MUST refuse explicitly!
        from angelo_agent import action_catalog
        refused_fast_ref = False
        try:
            op_fr = action_catalog.validate_operation({
                "kind": "deformable_physics_sim", "target": f"obj:{cloth.name}",
                "parameters": {"operation": "SIMULATE_TIMELINE", "solver_mode": "FAST_DEFORMABLE", "refine_passes": 2, "frames": 2},
            })
            deformable_solver_ops.apply_deformable_physics_sim(ctx, cloth, op_fr)
        except ValueError:
            refused_fast_ref = True
        assert refused_fast_ref, "Expected explicit refusal for FAST_DEFORMABLE + refine_passes > 1"

        # R3-NEW-02: BAKE_MODIFIER dispatch accepts resolver without TypeError!
        bm_cloth = _make_grid_mesh("BakeModCloth", nx=3, ny=3, sx=0.3, sy=0.3, z=0.4, pin_row=True)
        bm_cloth.modifiers.new("Cloth", "CLOTH")
        op_bm = action_catalog.validate_operation({
            "kind": "deformable_physics_sim", "target": f"obj:{bm_cloth.name}",
            "parameters": {"operation": "BAKE_MODIFIER", "frames": 2, "start_frame": 1},
        })
        bm_res = deformable_solver_ops.apply_deformable_physics_sim(ctx, bm_cloth, op_bm)
        bm_det = bm_res.get("details") or bm_res
        assert bm_det.get("frames_simulated", 0) >= 1 or bm_det.get("bake_mode_effective") == "MODIFIER_CACHE", bm_res
        bpy.data.objects.remove(bm_cloth, do_unlink=True)

        cfg_r = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "CONFIGURE", "airflow": {
                "enabled": True, "preset": "CUSTOM", "cell_size_m": 0.12,
                "ambient_wind": [2.0, 0.0, 0.0], "substeps": 1, "pressure_iters": 16,
            }},
        })
        assert cfg_r["configured"] is True
        stand_r = multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
            "kind": "multiphysics_coupled_sim", "target": None,
            "parameters": {"operation": "SIMULATE", "frames": 3},
        })
        assert stand_r["mode"] == "AIRFLOW_STANDALONE" and stand_r["frames_simulated"] == 3
        refused_rigid = False
        try:
            multiphysics_ops.apply_multiphysics_coupled_sim(ctx, {
                "kind": "multiphysics_coupled_sim", "target": None,
                "parameters": {"operation": "SIMULATE", "rigid_objects": [noz_box.name], "frames": 2, "airflow": air_cfg},
            })
        except ValueError:
            refused_rigid = True
        assert refused_rigid, "Expected explicit ValueError when coupling airflow with unsupported rigid XPBD"

        # FAST_DEFORMABLE + airflow must refuse explicitly!
        refused_fast = False
        try:
            deformable_solver_ops.run_deformable_simulation(
                cloth, scene, solver_mode="FAST_DEFORMABLE", frames=2, airflow=air_cfg,
            )
        except ValueError:
            refused_fast = True
        assert refused_fast, "Expected explicit ValueError for FAST_DEFORMABLE + airflow"

        # Staged hair airflow (track_id is not None) must NOT publish cache path onto live scene!
        prev_scene_cpath = scene.get("angelo_airflow_cache_v1", "")
        hair_staged = ipc_physics_ops.run_ipc_cosserat_hair(
            hair, scene, fibre_preset="HUMAN_HAIR", hold_groom=0.4, frames=3,
            airflow={
                "enabled": True, "preset": "CUSTOM", "cell_size_m": 0.10,
                "ambient_wind": [4.0, 0.0, 0.0], "two_way": True, "substeps": 1, "pressure_iters": 16,
                "cache_path": str(Path(td) / "staged_hair.agaf"),
            },
            track_id="staged_test_track",
        )
        assert hair_staged["coupled_airflow"]["two_way"] is True
        assert scene.get("angelo_airflow_cache_v1", "") == prev_scene_cpath

        # Coupled Cosserat Hair + Two-Way Airflow
        hair_res = apply_hair_dynamics_sim(ctx, {
            "kind": "hair_dynamics_sim", "target": None,
            "parameters": {
                "operation": "BAKE_COSSERAT", "groom_object": hair.name,
                "fibre_preset": "HUMAN_HAIR", "hold_groom": 0.4, "frames": 5,
                "airflow": {
                    "enabled": True, "preset": "CUSTOM", "cell_size_m": 0.08,
                    "ambient_wind": [6.0, 0.0, 0.0], "two_way": True, "substeps": 2, "pressure_iters": 24,
                },
            },
        })
        assert hair_res["ok"] and hair_res["details"]["coupled_airflow"]["two_way"] is True
        # Round 5 & 6 P0-11 / R6-07: internal hair playback handler registration failure MUST propagate & abort staged AGAF!
        from types import SimpleNamespace as _SNS
        from unittest.mock import patch as _mock_patch
        hair_fail_cache = Path(td) / "hair_fail_abort.agaf"
        hair_failed_exc = False
        class _BrokenHandlers(list):
            def append(self, _item):
                raise RuntimeError("injected frame_change_post append failure")
        _fake_bpy_h = _SNS(app=_SNS(handlers=_SNS(frame_change_post=_BrokenHandlers())))
        _orig_inst_h = ipc_physics_ops._install_cosserat_playback_handler
        def _call_real_installer_with_broken_bpy():
            with _mock_patch.dict(sys.modules, {"bpy": _fake_bpy_h}):
                return _orig_inst_h()
        try:
            with _mock_patch("angelo_agent.ipc_hair_simulation._install_cosserat_playback_handler", side_effect=_call_real_installer_with_broken_bpy):
                ipc_physics_ops.run_ipc_cosserat_hair(
                    hair, scene, frames=3, bake_animation=True,
                    airflow={
                        "enabled": True, "preset": "HAIR_DRYER", "cell_size_m": 0.08,
                        "cache_path": str(hair_fail_cache),
                    },
                    view_layer=layer,
                )
        except RuntimeError:
            hair_failed_exc = True
        assert hair_failed_exc, "Expected real internal hair playback handler failure to propagate!"
        assert not hair_fail_cache.exists(), "Staged hair airflow cache MUST be aborted on playback handler failure!"

        # R6-07: unrelated handler named "_on_frame_change" MUST NOT block Cosserat's uniquely-tagged handler,
        # AND a CURVE with a 3-point POLY spline + 1-point POLY spline MUST bake real keyframes (not 0)!
        def _on_frame_change(_s, _d=None):
            pass
        h_list = [_on_frame_change]
        with _mock_patch.dict(sys.modules, {"bpy": _SNS(app=_SNS(handlers=_SNS(frame_change_post=h_list)))}):
            ipc_physics_ops._install_cosserat_playback_handler()
        assert len(h_list) == 2 and getattr(h_list[-1], "_angelo_cosserat_handler_id", None) == ipc_physics_ops._COSSERAT_HANDLER_TAG
        c_data = bpy.data.curves.new("MixedCurveHair", type="CURVE")
        c_data.dimensions = "3D"
        sp3 = c_data.splines.new("POLY"); sp3.points.add(2)
        sp3.points[0].co = (0.0, 0.0, 1.0, 1.0); sp3.points[1].co = (0.0, 0.0, 0.9, 1.0); sp3.points[2].co = (0.0, 0.0, 0.8, 1.0)
        sp1 = c_data.splines.new("POLY")
        sp1.points[0].co = (0.2, 0.0, 1.0, 1.0)
        c_obj = bpy.data.objects.new("MixedCurveHairObj", c_data)
        scene.collection.objects.link(c_obj)
        layer.update()
        c_res = ipc_physics_ops.run_ipc_cosserat_hair(c_obj, scene, frames=2, bake_animation=True, view_layer=layer)
        assert c_res["animation_cached"] is True and c_obj.data.shape_keys is not None
        from angelo_agent.studios.ipc_refine.backup import iter_action_fcurves
        ad_ch = c_obj.data.shape_keys.animation_data
        assert ad_ch is not None and len(iter_action_fcurves(ad_ch.action, slot_handle=getattr(getattr(ad_ch, "action_slot", None), "handle", None))) >= 2
        bpy.data.objects.remove(c_obj, do_unlink=True)

        verify_publication(_mock_patch, td)
        report["tracks"]["track1_airflow"] = {
            "backend": ipc_air["coupled_airflow"]["backend_used"],
            "impulse_balance_rel": ipc_air["coupled_airflow"]["max_impulse_balance_rel"],
            "cloth_lift_m": round(float(max(sk_z_means) - z_before.mean()), 5),
            "streamlines_obj": fv_lines["object_name"],
            "slice_obj": fv_slice["object_name"],
            "hair_coupled": True,
        }
