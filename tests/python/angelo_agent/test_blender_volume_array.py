# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background integration suite for Volume Builder SDF, Parametric Array, Metric UV & 2.5D Snap."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-volume-array-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "volume-array.json"

from angelo_agent import (  # noqa: E402
    parametric_array_engine as arr_eng,
    scene_queries,
    ui,
    volume_array_card as va_card,
    volume_array_ui as va_ui,
    volume_sdf_engine as sdf_eng,
)
from mathutils import Vector  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def main():
    checks = {}
    details = {}
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        window = bpy.context.window

        # 1. Volume Builder SDF CSG UNION + Dilate + Smooth
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0))
        box_a = bpy.context.active_object
        box_a.name = "SDF_Base"
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.5, 0, 0))
        box_b = bpy.context.active_object
        box_b.name = "SDF_Operand"

        res_union = sdf_eng.build_volume_sdf(
            scene, box_a, operand_obj=box_b, operation="UNION",
            voxel_size=0.05, smooth_iters=2, dilate_mm=15.0, bake_mesh=True,
        )
        checks["sdf_union_manifold"] = (
            res_union["faces"] > 10 and res_union["non_manifold_edges"] == 0
        )
        details["sdf_union"] = {k: v for k, v in res_union.items() if k != "created_node_group"}

        # Volume Builder SDF CSG DIFFERENCE
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 3.0, 0))
        diff_a = bpy.context.active_object
        bpy.ops.mesh.primitive_cylinder_add(radius=0.25, depth=2.0, location=(0, 3.0, 0))
        diff_b = bpy.context.active_object
        res_diff = sdf_eng.build_volume_sdf(
            scene, diff_a, operand_obj=diff_b, operation="DIFFERENCE",
            voxel_size=0.05, smooth_iters=1, dilate_mm=0.0, bake_mesh=True,
        )
        checks["sdf_difference_manifold"] = (
            res_diff["faces"] > 12 and res_diff["non_manifold_edges"] == 0
        )

        # 1b. Live non-destructive Volume Builder SDF (bake_mesh=False) with multi-operand ObjectInfo, dilate & BlurAttribute smooth!
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, -3.0, 0))
        live_a = bpy.context.active_object
        live_a.name = "LiveSDF_Base"
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.5, -3.0, 0))
        live_b = bpy.context.active_object
        live_b.name = "LiveSDF_Op"
        res_live_sdf = sdf_eng.build_volume_sdf(
            scene, live_a, operand_obj=live_b, operation="UNION",
            voxel_size=0.05, smooth_iters=3, dilate_mm=25.0, bake_mesh=False,
        )
        sdf_mod = live_a.modifiers.get(sdf_eng.SDF_MOD_NAME)
        node_types = {n.bl_idname for n in sdf_mod.node_group.nodes} if (sdf_mod and sdf_mod.node_group) else set()
        checks["live_sdf_geonodes_modifier_complete"] = (
            sdf_mod is not None
            and sdf_mod.type == "NODES"
            and len(live_a.data.polygons) == 6  # Base mesh preserved non-destructively!
            and res_live_sdf["faces"] > 100
            and res_live_sdf["non_manifold_edges"] == 0
            and {
                "GeometryNodeObjectInfo",
                "GeometryNodeMeshToVolume",
                "GeometryNodeVolumeToMesh",
                "GeometryNodeSetPosition",
                "GeometryNodeBlurAttribute",
            }.issubset(node_types)
        )

        # 2. Parametric Array: GRID, RADIAL, SPLINE (real curve), PHYLLOTAXIS (BMesh + Live Instanced GeoNodes!)
        bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0, 0, 0))
        g_obj = bpy.context.active_object
        res_grid = arr_eng.build_parametric_array_bmesh(g_obj, mode="GRID", count=3, count_y=2, count_z=2)
        checks["array_grid_exact_instances"] = res_grid["instance_count"] == 12 and res_grid["faces"] == 72

        bpy.ops.mesh.primitive_cube_add(size=0.2, location=(0, 0, 0))
        r_obj = bpy.context.active_object
        res_rad = arr_eng.build_parametric_array_bmesh(r_obj, mode="RADIAL", count=8, radius=2.0)
        checks["array_radial_exact_instances"] = res_rad["instance_count"] == 8 and res_rad["faces"] == 48

        bpy.ops.curve.primitive_bezier_curve_add(location=(0, 0, 0))
        crv = bpy.context.active_object
        bpy.ops.mesh.primitive_cube_add(size=0.15, location=(0, 0, 0))
        s_obj = bpy.context.active_object
        res_spl = arr_eng.build_parametric_array_bmesh(s_obj, mode="SPLINE", count=10, curve_obj=crv)
        checks["array_spline_exact_instances"] = res_spl["instance_count"] == 10 and res_spl["faces"] == 60

        bpy.ops.mesh.primitive_cube_add(size=0.1, location=(0, 0, 0))
        p_obj = bpy.context.active_object
        res_phy = arr_eng.build_parametric_array_bmesh(
            p_obj, mode="PHYLLOTAXIS", count=20, radius=1.5, jitter_scale=0.15, jitter_rot_deg=10.0, seed=99,
        )
        checks["array_phyllotaxis_exact_instances"] = res_phy["instance_count"] == 20 and res_phy["faces"] == 120

        # 2b. Non-destructive instanced GeoNodes Parametric Array (GRID, RADIAL, SPLINE, PHYLLOTAXIS)
        gn_counts = {}
        for m_name, kw in (
            ("GRID", {"count": 2, "count_y": 2, "count_z": 2}),
            ("RADIAL", {"count": 6, "radius": 1.2}),
            ("SPLINE", {"count": 5, "curve_obj": crv}),
            ("PHYLLOTAXIS", {"count": 9, "radius": 1.0}),
        ):
            bpy.ops.mesh.primitive_cube_add(size=0.15, location=(0, -6.0, 0))
            gn_obj = bpy.context.active_object
            gn_res = arr_eng.build_parametric_array_geonodes(gn_obj, mode=m_name, **kw)
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            inst_n = sum(
                1 for inst in dg.object_instances
                if inst.is_instance and inst.parent and inst.parent.original == gn_obj
            )
            mod = gn_obj.modifiers.get(arr_eng.ARRAY_MOD_NAME)
            has_iop = bool(mod and mod.node_group and any(
                n.bl_idname == "GeometryNodeInstanceOnPoints" for n in mod.node_group.nodes
            ))
            gn_counts[m_name] = (inst_n, gn_res["instance_count"], has_iop, len(gn_obj.data.polygons))
        checks["live_instanced_array_all_4_modes"] = all(
            inst_n == exp_n and has_iop and base_p == 6
            for inst_n, exp_n, has_iop, base_p in gn_counts.values()
        )
        details["gn_array_counts"] = gn_counts

        # 2c. SPLINE + align_to_tangent=True + jitter_rot_deg=20.0 + non_destructive=True (ROTATION socket fix!)
        def _spline_instance_eulers(j_deg):
            bpy.ops.mesh.primitive_cube_add(size=0.15, location=(0, -8.0, 0))
            o = bpy.context.active_object
            arr_eng.build_parametric_array_geonodes(
                o, mode="SPLINE", count=6, curve_obj=crv, align_to_tangent=True, jitter_rot_deg=j_deg, seed=13,
            )
            bpy.context.view_layer.update()
            dg = bpy.context.evaluated_depsgraph_get()
            euls = [
                tuple(round(v, 5) for v in inst.matrix_world.to_euler())
                for inst in dg.object_instances
                if inst.is_instance and inst.parent and inst.parent.original == o
            ]
            mod = o.modifiers.get(arr_eng.ARRAY_MOD_NAME)
            dead = [
                n.name for n in mod.node_group.nodes
                if n.bl_idname != "NodeGroupOutput" and not any(sock.is_linked for sock in n.outputs)
            ] if (mod and mod.node_group) else ["missing"]
            return euls, dead

        euls_no_jit, dead_no_jit = _spline_instance_eulers(0.0)
        euls_jit, dead_jit = _spline_instance_eulers(20.0)
        checks["live_spline_jitter_rot_wired_and_active"] = (
            len(euls_no_jit) == 6
            and len(euls_jit) == 6
            and len(dead_no_jit) == 0
            and len(dead_jit) == 0
            and euls_jit != euls_no_jit
        )

        # 3. Real-World Map Size UV (2m x 2m plane scaled to 0.5m/UV tile) + UV-less SDF mesh operator (B22!) + persistent scene toggle (G2!)
        bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, 0))
        uv_obj = bpy.context.active_object
        uv_obj.name = "MetricPlane"
        res_uv = arr_eng.apply_real_world_uv_scale(uv_obj, tile_size_m=0.5, per_island=True)
        checks["metric_uv_exact_05m"] = abs(res_uv["measured_m_per_uv"] - 0.5) < 0.005
        details["metric_uv"] = res_uv

        # UV-less SDF mesh (with non-uniform object scale!) through ANGELO_OT_uv_real_world_scale operator
        while len(box_a.data.uv_layers) > 0:
            box_a.data.uv_layers.remove(box_a.data.uv_layers[0])
        box_a.scale = (3.0, 1.0, 1.0)
        bpy.context.view_layer.update()
        bpy.ops.object.select_all(action="DESELECT")
        bpy.context.view_layer.objects.active = box_a
        box_a.select_set(True)
        op_uv = bpy.ops.angelo.uv_real_world_scale(tile_size_m=1.0, per_island=True)
        uv_layer = box_a.data.uv_layers.active
        uv_coords = [lp.uv.copy() for lp in uv_layer.data] if uv_layer else []
        u_span = (max(c.x for c in uv_coords) - min(c.x for c in uv_coords)) if uv_coords else 0.0
        v_span = (max(c.y for c in uv_coords) - min(c.y for c in uv_coords)) if uv_coords else 0.0
        checks["op_uv_real_world_handles_uvless_sdf"] = (
            "FINISHED" in op_uv and len(box_a.data.uv_layers) >= 1 and max(u_span, v_span) > 2.5
        )
        box_a.scale = (1.0, 1.0, 1.0)

        # Persistent scene Real-World Map Size toggle & Volume SDF Live/Bake toggle via VolumeArrayCard
        class _Host:
            def close(self, _r): pass
            def redraw(self): pass
            def window(self): return bpy.context.window

        va_src = va_ui._VolumeArraySource()
        card = va_card.VolumeArrayCard(va_src)
        va_src.card = card
        card.act("toggle_real_world_uv", None, _Host())
        rw_prop = scene.get(arr_eng.REAL_WORLD_MAP_SIZE_PROP)
        checks["real_world_map_size_persistent_toggle"] = (
            rw_prop is not None and bool(rw_prop["enabled"]) is True
            and abs(float(rw_prop["tile_size_m"]) - 1.0) < 1e-4
        )

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -10.0, 0.0))
        card_sdf_obj = bpy.context.active_object
        bpy.ops.object.select_all(action="DESELECT")
        bpy.context.view_layer.objects.active = card_sdf_obj
        card_sdf_obj.select_set(True)
        card.sdf_detail = "0.04"
        card.act("build_sdf", None, _Host())  # Default Live ON -> installs modifier
        live_mod_present = sdf_eng.SDF_MOD_NAME in card_sdf_obj.modifiers and len(card_sdf_obj.data.polygons) == 6
        card.act("toggle_sdf_live", None, _Host())  # Switch to Bake
        card.act("build_sdf", None, _Host())
        baked_ok = sdf_eng.SDF_MOD_NAME not in card_sdf_obj.modifiers and len(card_sdf_obj.data.polygons) > 6
        checks["card_sdf_live_bake_toggle"] = live_mod_present and baked_ok

        # 4. 2.5D Surface Snap (XY lock preserves Z + parented object world-to-local fix B22!)
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
        target_box = bpy.context.active_object
        bpy.ops.mesh.primitive_cube_add(size=0.4, location=(3.0, 2.0, 4.5))
        mover = bpy.context.active_object
        res_snap = arr_eng.snap_object_25d(mover, target_box, lock_plane="XY")
        checks["snap_25d_preserves_locked_z"] = (
            abs(mover.location.z - 4.5) < 1e-5
            and abs(mover.location.x - 1.0) < 1e-4
            and abs(mover.location.y - 1.0) < 1e-4
        )
        details["snap_25d"] = res_snap

        bpy.ops.object.empty_add(location=(10.0, -5.0, 2.0))
        par = bpy.context.active_object
        par.rotation_euler = (0.0, 0.0, 1.57079632679)
        bpy.ops.mesh.primitive_cube_add(size=0.4, location=(3.0, 2.0, 4.5))
        child_mover = bpy.context.active_object
        child_mover.parent = par
        child_mover.matrix_parent_inverse = par.matrix_world.inverted()
        bpy.context.view_layer.update()
        arr_eng.snap_object_25d(child_mover, target_box, lock_plane="XY")
        bpy.context.view_layer.update()
        w_after = child_mover.matrix_world.translation
        checks["snap_25d_parented_object_world_exact"] = (
            abs(w_after.x - 1.0) < 1e-3
            and abs(w_after.y - 1.0) < 1e-3
            and abs(w_after.z - 4.5) < 1e-4
        )

        # 5. Staged angelo_scene_program PREVIEW (zero live mutation) + APPLY + Undo for all 3 verbs
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(5.0, 0.0, 0.0))
        staged_mesh = bpy.context.active_object
        staged_mesh.name = "StagedTarget"
        bpy.context.view_layer.update()

        h = scene_queries.object_handle(staged_mesh)
        r = scene_queries.object_revision(window, staged_mesh)
        prog_arr = {
            "write_set": [{"handle": h, "revision": r}],
            "operations": [
                {"kind": "parametric_array_build", "target": h, "parameters": {"mode": "RADIAL", "count": 5, "radius": 1.0}},
                {"kind": "uv_real_world_scale", "target": h, "parameters": {"tile_size_m": 1.0, "per_island": True}},
            ],
        }
        pv = _run_program(window, dict(prog_arr, mode="PREVIEW"))
        checks["staged_preview_ok"] = (
            pv.get("status") == "preview"
            and pv["operation_results"][0]["instance_count"] == 5
            and abs(pv["operation_results"][1]["measured_m_per_uv"] - 1.0) < 0.01
            and len(staged_mesh.data.polygons) == 6
        )
        bpy.ops.ed.undo_push(message="Before Staged Array Apply")
        ap = _run_program(window, dict(prog_arr, mode="APPLY"))
        checks["staged_apply_ok"] = ap.get("status") == "committed" and len(staged_mesh.data.polygons) == 30
        bpy.ops.ed.undo()
        sm_undo = bpy.context.scene.objects["StagedTarget"]
        checks["staged_undo_restores"] = len(sm_undo.data.polygons) == 6

        # Staged volume_sdf_build APPLY + Undo
        h2 = scene_queries.object_handle(sm_undo)
        r2 = scene_queries.object_revision(window, sm_undo)
        prog_sdf = {
            "write_set": [{"handle": h2, "revision": r2}],
            "operations": [
                {"kind": "volume_sdf_build", "target": h2,
                 "parameters": {"operation": "UNION", "smooth_iters": 1, "dilate_mm": 10.0, "bake_mesh": True}},
            ],
        }
        bpy.ops.ed.undo_push(message="Before Staged SDF Apply")
        sdf_ap = _run_program(window, dict(prog_sdf, mode="APPLY"))
        checks["staged_sdf_apply_ok"] = (
            sdf_ap.get("status") == "committed"
            and sdf_ap["operation_results"][0]["non_manifold_edges"] == 0
            and len(sm_undo.data.polygons) > 6
        )
        bpy.ops.ed.undo()
        sm_undo2 = bpy.context.scene.objects["StagedTarget"]
        checks["staged_sdf_undo_restores"] = len(sm_undo2.data.polygons) == 6

        # 5b. Staged non-destructive volume_sdf_build(bake_mesh=False) & parametric_array_build(non_destructive=True) PREVIEW + APPLY + install_pending hooks (B8/G2!)
        h3 = scene_queries.object_handle(sm_undo2)
        r3 = scene_queries.object_revision(window, sm_undo2)
        prog_live_sdf = {
            "write_set": [{"handle": h3, "revision": r3}],
            "operations": [
                {
                    "kind": "volume_sdf_build", "target": h3,
                    "parameters": {"operation": "UNION", "smooth_iters": 2, "dilate_mm": 10.0, "bake_mesh": False},
                },
            ],
        }
        lsdf_pv = _run_program(window, dict(prog_live_sdf, mode="PREVIEW"))
        checks["staged_live_sdf_preview_ok"] = (
            lsdf_pv.get("status") == "preview"
            and lsdf_pv["operation_results"][0].get("deferred_modifier") is True
            and sdf_eng.PENDING_SDF_PROP not in sm_undo2.data
            and sdf_eng.SDF_MOD_NAME not in sm_undo2.modifiers
        )
        lsdf_ap = _run_program(window, dict(prog_live_sdf, mode="APPLY"))
        sm_undo2 = bpy.context.scene.objects["StagedTarget"]
        checks["staged_live_sdf_apply_and_install_ok"] = (
            lsdf_ap.get("status") == "committed"
            and sdf_eng.SDF_MOD_NAME in sm_undo2.modifiers
            and sdf_eng.PENDING_SDF_PROP not in sm_undo2.data
        )
        sm_undo2.modifiers.remove(sm_undo2.modifiers[sdf_eng.SDF_MOD_NAME])

        h4 = scene_queries.object_handle(sm_undo2)
        r4 = scene_queries.object_revision(window, sm_undo2)
        prog_live_arr = {
            "write_set": [{"handle": h4, "revision": r4}],
            "operations": [
                {
                    "kind": "parametric_array_build", "target": h4,
                    "parameters": {"mode": "RADIAL", "count": 6, "radius": 1.2, "non_destructive": True},
                },
            ],
        }
        larr_pv = _run_program(window, dict(prog_live_arr, mode="PREVIEW"))
        larr_ap = _run_program(window, dict(prog_live_arr, mode="APPLY"))
        sm_undo2 = bpy.context.scene.objects["StagedTarget"]
        checks["staged_live_array_preview_apply_install_ok"] = (
            larr_pv.get("status") == "preview"
            and larr_ap.get("status") == "committed"
            and arr_eng.ARRAY_MOD_NAME in sm_undo2.modifiers
            and arr_eng.PENDING_ARRAY_PROP not in sm_undo2.data
        )

        # 5c. Staged SPLINE + jitter_rot_deg + non_destructive=True AND same-program $alias operand in volume_sdf_build(bake_mesh=False)!
        bpy.ops.mesh.primitive_cube_add(size=0.2, location=(8.0, 0.0, 0.0))
        spl_staged = bpy.context.active_object
        spl_staged.name = "StagedSplineSeed"
        bpy.context.view_layer.update()
        hs = scene_queries.object_handle(spl_staged)
        rs = scene_queries.object_revision(window, spl_staged)
        hc = scene_queries.object_handle(crv)
        rc = scene_queries.object_revision(window, crv)
        prog_spl = {
            "mode": "APPLY",
            "write_set": [{"handle": hs, "revision": rs}],
            "read_set": [{"handle": hc, "revision": rc}],
            "operations": [
                {
                    "kind": "parametric_array_build", "target": hs,
                    "parameters": {
                        "mode": "SPLINE", "count": 6, "source": hc,
                        "align_to_tangent": True, "jitter_rot_deg": 20.0, "non_destructive": True,
                    },
                },
            ],
        }
        spl_ap = _run_program(window, prog_spl)
        spl_live = bpy.context.scene.objects["StagedSplineSeed"]
        spl_mod = spl_live.modifiers.get(arr_eng.ARRAY_MOD_NAME)
        spl_oi = next(
            (n for n in spl_mod.node_group.nodes if n.bl_idname == "GeometryNodeObjectInfo"), None
        ) if (spl_mod and spl_mod.node_group) else None
        spl_has_rot = bool(spl_mod and spl_mod.node_group and any(
            n.bl_idname == "FunctionNodeRotateRotation" for n in spl_mod.node_group.nodes
        ))
        checks["staged_live_spline_jitter_rot_and_curve_wired"] = (
            spl_ap.get("status") == "committed"
            and spl_mod is not None
            and spl_oi is not None
            and spl_oi.inputs["Object"].default_value == crv
            and spl_has_rot
        )

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10.0, 0.0, 0.0))
        alias_base = bpy.context.active_object
        alias_base.name = "AliasSDFBase"
        bpy.context.view_layer.update()
        ha = scene_queries.object_handle(alias_base)
        ra = scene_queries.object_revision(window, alias_base)
        prog_alias_sdf = {
            "mode": "APPLY",
            "write_set": [{"handle": ha, "revision": ra}],
            "operations": [
                {
                    "kind": "create_primitive",
                    "target": None,
                    "parameters": {
                        "primitive": "CYLINDER", "name": "AliasCutter", "alias": "cut",
                        "location": [10.0, 0.0, 0.0], "radius": 0.3, "depth": 1.6,
                    },
                },
                {
                    "kind": "volume_sdf_build", "target": ha,
                    "parameters": {
                        "operation": "DIFFERENCE", "operand": "$cut",
                        "voxel_size": 0.05, "smooth_iters": 1, "bake_mesh": False,
                    },
                },
            ],
        }
        alias_ap = _run_program(window, prog_alias_sdf)
        alias_base_live = bpy.context.scene.objects["AliasSDFBase"]
        alias_cut_live = bpy.context.scene.objects.get("AliasCutter")
        alias_mod = alias_base_live.modifiers.get(sdf_eng.SDF_MOD_NAME)
        alias_oi = next(
            (n for n in alias_mod.node_group.nodes if n.bl_idname == "GeometryNodeObjectInfo"), None
        ) if (alias_mod and alias_mod.node_group) else None
        checks["staged_same_program_alias_operand_wired"] = (
            alias_ap.get("status") == "committed"
            and alias_cut_live is not None
            and alias_mod is not None
            and alias_oi is not None
            and alias_oi.inputs["Object"].default_value == alias_cut_live
            and sdf_eng.PENDING_SDF_PROP not in alias_base_live.data
        )

        # 6. Linked mesh refusal
        lib_path = OUT / "linked_vol_lib.blend"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        bpy.context.active_object.name = "LinkedVolBox"
        bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(str(lib_path), link=True) as (_df, dt):
            dt.objects = ["LinkedVolBox"]
        lnk = dt.objects[0]
        bpy.context.scene.collection.objects.link(lnk)
        bpy.context.view_layer.update()
        lnk_refused = False
        try:
            lr = _run_program(
                bpy.context.window,
                {
                    "mode": "APPLY",
                    "write_set": [{"handle": scene_queries.object_handle(lnk),
                                   "revision": scene_queries.object_revision(bpy.context.window, lnk)}],
                    "operations": [{"kind": "uv_real_world_scale", "target": scene_queries.object_handle(lnk), "parameters": {}}],
                },
            )
            lnk_refused = lr.get("status") != "committed"
        except Exception:
            lnk_refused = True
        checks["linked_mesh_refused"] = lnk_refused

        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("VOLUME ARRAY CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("VOLUME ARRAY DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_VOLUME_ARRAY_TEST_OK")


if __name__ == "__main__":
    main()
