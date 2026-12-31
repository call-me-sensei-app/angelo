# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Multi-Physics, Material Fracture, Sculpt Layers & Terrain Erosion Blender operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    material_fracture_ops as mf,
    multiphysics_ops as mp,
    pro_dcc_ops as pd,
    sculpt_proc_ops as sp,
    terrain_crowd_ops as tc,
    v260_card_ctx as card_ctx,
    v27_physics_card as card_mod,
)
from .refusal_codes import RefusalError
from .studios.airflow.ui_helpers import (  # noqa: F401
    _BODY_NAME_HINTS,
    _NOZZLE_GIZMO_HANDLES,
    _build_merged_airflow_cfg,
    _draw_nozzle_gizmos,
    _ensure_nozzle_gizmo,
    _is_likely_body_collider,
    _resolve_multiphysics_roles,
    remove_nozzle_gizmos,
)
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Multi-Physics, Fracture & World")
WHY = n_("Coupled cloth/hair/rigid solver, material fracture, sculpt layers & terrain erosion")
GLYPH = "v27_physics"
_MSG_NO_SEL = n_("Select a mesh object first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated physics / fracture / world simulation.")
_MSG_ERR = n_("Could not run physics action: {reason}")
_MSG_IPC_CANCELLED = n_("Exact IPC soft-body solve cancelled")
_MSG_IPC_NO_MOD = n_("Select a mesh with a Cloth or Soft Body modifier")


class _V27PhysicsSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        kc = card_keep_clear.view_screen([mesh] if mesh is not None else [])
        has_phys_mod = bool(
            mesh is not None and any(m.type in {"CLOTH", "SOFT_BODY"} for m in getattr(mesh, "modifiers", ()))
        )
        has_rb_world = bool(scene is not None and getattr(scene, "rigidbody_world", None) is not None)
        has_jolt_rest = False
        if scene is not None:
            from .jolt_physics_cache import JOLT_REST_PROP
            has_jolt_rest = any(JOLT_REST_PROP in o for o in list(scene.objects)[:256])
        ipc_lbl = ""
        try:
            from .ipc_physics_bridge import ipc_backend_info
            info = ipc_backend_info()
            if info.get("available"):
                if info.get("has_metal"):
                    ipc_lbl = iface_(n_("IPC: Metal"))
                elif info.get("has_cuda"):
                    ipc_lbl = iface_(n_("IPC: CUDA"))
                else:
                    ipc_lbl = iface_(n_("IPC: CPU"))
        except Exception:
            ipc_lbl = ""
        jolt_lbl = ""
        try:
            from .jolt_physics_bridge import jolt_backend_public_info
            jinfo = jolt_backend_public_info()
            if jinfo.get("available"):
                jolt_lbl = iface_(n_("Jolt: {t}T"), t=int(jinfo.get("cpu_threads") or 1))
        except Exception:
            jolt_lbl = ""
        roles = _resolve_multiphysics_roles(self.scope, mesh)
        rparts = []
        if roles["cloth"]: rparts.append(f"Cloth: {', '.join(o.name for o in roles['cloth'][:2])}")
        if roles["colliders"]: rparts.append(f"Collider: {', '.join(o.name for o in roles['colliders'][:2])}")
        if roles["strands"]: rparts.append(f"Hair: {len(roles['strands'])}")
        if roles["nozzles"]: rparts.append(f"Nozzles: {len(roles['nozzles'])}")
        return card_mod.Snapshot(
            mesh.name if mesh else "", len(card_ctx.scope_selected(self.scope)), kc,
            has_physics_mod=has_phys_mod, ipc_device_label=ipc_lbl,
            jolt_device_label=jolt_lbl, has_rb_world=has_rb_world, has_jolt_rest=has_jolt_rest,
            role_summary=" · ".join(rparts),
        )

    def apply(self, action, material, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        sim_f = max(4, int(p.get("sim_frames", 16)))
        shards = max(4, int(p.get("shard_count", 16)))
        substeps = max(1, min(16, int(p.get("substeps", 2))))
        grid_sz = max(16, min(192, int(p.get("grid_size", 24))))
        cloth_mat = str(p.get("cloth_material") or "COTTON_DENIM")
        sb_preset = str(p.get("soft_body_preset") or "GUMMY_BEAR")
        press_preset = str(p.get("pressure_preset") or "PILLOW_PLUMP")
        ipc_bake_mode = str(p.get("ipc_bake_mode") or "SHAPE_KEYS")
        brush_t = str(p.get("brush_type") or "INFLATE")
        brush_str = float(p.get("brush_strength", 0.12))
        mpm_mat = str(p.get("mpm_material") or "SNOW")
        tear = bool(p.get("enable_tearing", True))
        use_ipc = bool(p.get("use_exact_ipc", False))
        try:
            if action == "open_crowd_rvo":
                bpy.ops.angelo.pro_scene_card("INVOKE_DEFAULT", target_tab="crowd_rvo")
                return (True, "success", iface_("Opened Procedural Crowds (RVO2 Simulation)."), "")
            if action == "open_sim_pipeline":
                bpy.ops.angelo.sim_pipeline_open("EXEC_DEFAULT")
                return (True, "success", iface_(n_("Opened Angelo Simulation Pipeline Node Graph.")), "")
            if action == "airflow_place_nozzle":
                from mathutils import Vector
                mesh_ref = card_ctx.scope_active_mesh(self.scope)
                tgt = mesh_ref.matrix_world.translation if mesh_ref is not None else Vector((0.0, 0.0, 1.0))
                nz = bpy.data.objects.new("Angelo_AirNozzle", None)
                nz.empty_display_type, nz.empty_display_size = "CONE", 0.25
                nz.location = tgt + Vector((0.0, -1.2, 0.15))
                nz.rotation_euler = (tgt - nz.location).to_track_quat("Z", "Y").to_euler()
                nz["angelo_airflow_nozzle_v1"], nz["angelo_nozzle_radius_m"] = True, 0.22
                ctx.scene.collection.objects.link(nz)
                mp.apply_multiphysics_coupled_sim(ctx, {
                    "kind": "multiphysics_coupled_sim", "target": None,
                    "parameters": {"operation": "CONFIGURE", "airflow": _build_merged_airflow_cfg(ctx.scene, p, force_bind_obj=nz.name)},
                })
                _ensure_nozzle_gizmo(); card_ctx.push_undo(iface_(n_("Place Airflow Nozzle")))
                return (True, "success", iface_(n_("Placed airflow nozzle '{name}' aimed at target."), name=nz.name), "")
            if action == "airflow_aim_nozzle":
                from mathutils import Vector
                mesh_ref = card_ctx.scope_active_mesh(self.scope)
                if mesh_ref is None: return (False, "warn", rpt_(_MSG_NO_SEL), "")
                nz_list = [o for o in ctx.scene.objects if "angelo_airflow_nozzle_v1" in o]
                if not nz_list: return (False, "warn", iface_(n_("Place an Airflow Nozzle first.")), "")
                tgt = mesh_ref.matrix_world.translation
                for nz in nz_list: nz.rotation_euler = (tgt - nz.location).to_track_quat("Z", "Y").to_euler()
                card_ctx.push_undo(iface_(n_("Aim Airflow Nozzle")))
                return (True, "success", plural_(len(nz_list), "Aimed {n} nozzle at {name}.", "Aimed {n} nozzles at {name}.", n=len(nz_list), name=mesh_ref.name), "")
            if action == "airflow_clear_flow_view":
                mp.apply_multiphysics_coupled_sim(ctx, {
                    "kind": "multiphysics_coupled_sim", "target": None, "parameters": {"operation": "CLEAR_FLOW_VIEW"},
                })
                card_ctx.push_undo(iface_(n_("Clear Flow View")))
                return (True, "success", iface_(n_("Cleared Flow View overlay & baked visuals.")), "")
            if action in ("airflow_domain_preview", "airflow_bake_flow_view"):
                air_op = "DOMAIN_PREVIEW" if action == "airflow_domain_preview" else "BAKE_FLOW_VIEW"
                roles = _resolve_multiphysics_roles(self.scope, card_ctx.scope_active_mesh(self.scope))
                air_cfg = _build_merged_airflow_cfg(ctx.scene, p)
                res = mp.apply_multiphysics_coupled_sim(ctx, {
                    "kind": "multiphysics_coupled_sim", "target": None,
                    "parameters": {"operation": air_op, "cloth_objects": [o.name for o in roles["cloth"]], "colliders": [o.name for o in roles["colliders"]], "strand_objects": [o.name for o in roles["strands"]], "airflow": air_cfg},
                })
                if air_op == "DOMAIN_PREVIEW":
                    d = res.get("domain") or {}
                    return (True, "success", iface_(n_("Airflow grid {nx}x{ny}x{nz} ({dx} mm)"), nx=d.get("nx", 0), ny=d.get("ny", 0), nz=d.get("nz", 0), dx=round(float(d.get("cell_size_m", 0.04)) * 1000.0, 1)), "")
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_(n_("Updated Flow View ({mode})"), mode=p.get("flow_view_mode", "STREAMLINES")), "")
            if action == "mpm_sim":
                pd.apply_mpm_continuum_sim(ctx, {
                    "kind": "mpm_continuum_sim", "target": None,
                    "parameters": {
                        "continuum_material": mpm_mat, "sim_name": f"Angelo_MPM_{mpm_mat}",
                        "particle_count": 512, "grid_res": min(48, grid_sz),
                        "frames": min(60, sim_f), "substeps": max(2, substeps),
                        "domain_size_m": 3.0, "emitter_center": [0.0, 0.0, 1.2],
                        "emitter_radius": 0.35, "initial_velocity": [0.0, 0.0, 0.0],
                        "youngs_modulus": 1.4e5, "friction_angle_deg": 32.0,
                        "yield_stress": 2000.0, "seed": 42,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            if action == "jolt_bake_world":
                scene = getattr(ctx, "scene", None)
                if scene is not None and getattr(scene, "rigidbody_world", None) is not None:
                    res = bpy.ops.angelo.jolt_bake_world(
                        "EXEC_DEFAULT", True,
                        bake_mode="POINT_CACHE", frames=sim_f, substeps=substeps, use_scene_settings=True,
                    )
                    if not (res & {"FINISHED"}):
                        return (False, "warn", rpt_(_MSG_ERR, reason=iface_("Jolt Rigid Body bake failed")), "")
                    return (True, "success", iface_("Baked Rigid Body World with Angelo Jolt 5.6."), "")
                sel_meshes = [o for o in card_ctx.scope_selected(self.scope) if o.type == "MESH"]
                mesh_fb = card_ctx.scope_active_mesh(self.scope)
                if mesh_fb is not None and mesh_fb not in sel_meshes:
                    sel_meshes.insert(0, mesh_fb)
                if not sel_meshes:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                mp.apply_multiphysics_coupled_sim(ctx, {
                    "kind": "multiphysics_coupled_sim", "target": None,
                    "parameters": {
                        "operation": "SIMULATE", "cloth_objects": [], "strand_objects": [],
                        "rigid_objects": [o.name for o in sel_meshes], "soft_body_objects": [],
                        "solver_mode": "JOLT", "bake_mode": "KEYFRAMES",
                        "frames": sim_f, "substeps": substeps, "gravity_z": -9.80665, "ground_z": 0.0,
                        "bake_keyframes": True,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", iface_("Baked rigid bodies with Angelo Jolt 5.6."), "")
            if action == "ipc_reset_rest":
                from .jolt_physics_cache import JOLT_REST_PROP
                scene = getattr(ctx, "scene", None)
                mesh_r = card_ctx.scope_active_mesh(self.scope)
                has_jolt = (
                    (mesh_r is not None and JOLT_REST_PROP in mesh_r)
                    or (scene is not None and any(JOLT_REST_PROP in o for o in list(scene.objects)[:256]) and (mesh_r is None or "_angelo_deformable_rest" not in mesh_r))
                )
                if has_jolt:
                    res = bpy.ops.angelo.jolt_reset_rest("EXEC_DEFAULT", True)
                    if res & {"FINISHED"}:
                        return (True, "success", iface_("Restored Jolt rigid-body rest poses."), "")
                if mesh_r is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                res = bpy.ops.angelo.deformable_reset("EXEC_DEFAULT", True, target_name=mesh_r.name)
                if not (res & {"FINISHED"}):
                    return (False, "warn", rpt_(_MSG_ERR, reason=iface_("No saved rest pose on active mesh")), "")
                return (True, "success", iface_("Restored pre-simulation rest pose."), "")
            mesh = card_ctx.scope_active_mesh(self.scope)
            if action == "multiphysics":
                roles = _resolve_multiphysics_roles(self.scope, mesh)
                cloth_names = [o.name for o in roles["cloth"]]
                sb_names = [o.name for o in roles["soft_body"]]
                col_names = [o.name for o in roles["colliders"]]
                strand_names = [o.name for o in roles["strands"]]
                air_active = bool(p.get("enable_airflow", False))
                air_cfg = _build_merged_airflow_cfg(ctx.scene, p) if air_active else {"enabled": False}
                if not (cloth_names or sb_names or strand_names or air_active):
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                if air_active and strand_names and not cloth_names and not sb_names:
                    from .studios.hair_dynamics.ops import apply_hair_dynamics_sim
                    from .studios.sim_pipeline.executor_helpers import resolve_base_airflow_cache_path, split_airflow_cache_cfg
                    base_air_p = resolve_base_airflow_cache_path(ctx.scene, air_cfg) if len(roles["strands"]) > 1 else None
                    for hi, st_o in enumerate(roles["strands"]):
                        if base_air_p is not None:
                            h_air = split_airflow_cache_cfg(ctx.scene, air_cfg, f"g{hi}", base_path=base_air_p) if hi < len(roles["strands"]) - 1 else dict(air_cfg, cache_path=str(base_air_p))
                        else:
                            h_air = air_cfg
                        h_res = apply_hair_dynamics_sim(ctx, {
                            "kind": "hair_dynamics_sim", "target": None,
                            "parameters": {"operation": "BAKE_COSSERAT", "groom_object": st_o.name, "collider_objects": col_names, "frames": sim_f, "airflow": h_air},
                        })
                        if not isinstance(h_res, dict) or not h_res.get("ok"):
                            raise RefusalError((h_res.get("message") if isinstance(h_res, dict) else None) or f"Hair simulation failed on {st_o.name}")
                else:
                    from .studios.sim_pipeline.executor_helpers import resolve_base_airflow_cache_path, split_airflow_cache_cfg
                    base_air_p = resolve_base_airflow_cache_path(ctx.scene, air_cfg) if (air_active and strand_names) else None
                    mp_air = dict(air_cfg, cache_path=str(base_air_p)) if base_air_p is not None else air_cfg
                    mp.apply_multiphysics_coupled_sim(ctx, {
                        "kind": "multiphysics_coupled_sim", "target": None,
                        "parameters": {
                            "operation": "SIMULATE", "cloth_objects": cloth_names,
                            "strand_objects": ([] if air_active else strand_names), "rigid_objects": [],
                            "soft_body_objects": sb_names, "colliders": col_names,
                            "material_preset": cloth_mat, "soft_body_preset": sb_preset,
                            "solver_mode": "IPC_EXACT" if (use_ipc or bool(sb_names) or air_active) else "AUTO",
                            "airflow": mp_air, "frames": sim_f, "substeps": substeps,
                            "gravity_z": -9.80665, "wind_vec": [0.0, 0.0, 0.0], "ground_z": 0.0,
                            "enable_tearing": (False if air_active else tear), "tear_strain_override": None,
                            "bake_keyframes": (ipc_bake_mode == "SHAPE_KEYS"),
                        },
                    })
                    if air_active and strand_names:
                        from .studios.hair_dynamics.ops import apply_hair_dynamics_sim
                        for hi, st_o in enumerate(roles["strands"]):
                            h_air = split_airflow_cache_cfg(ctx.scene, air_cfg, f"hair{hi}", base_path=base_air_p)
                            h_res = apply_hair_dynamics_sim(ctx, {
                                "kind": "hair_dynamics_sim", "target": None,
                                "parameters": {"operation": "BAKE_COSSERAT", "groom_object": st_o.name, "collider_objects": col_names, "frames": sim_f, "airflow": h_air},
                            })
                            if not isinstance(h_res, dict) or not h_res.get("ok"):
                                raise RefusalError((h_res.get("message") if isinstance(h_res, dict) else None) or f"Hair simulation failed on {st_o.name}")
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
            if action == "ipc_soft_body":
                res = bpy.ops.angelo.deformable_simulate(
                    "EXEC_DEFAULT", True, target_name=mesh.name, role="SOFT_BODY",
                    soft_body_preset=sb_preset, solver_mode="IPC_EXACT",
                    frames=sim_f, substeps=substeps, bake_mode=ipc_bake_mode, enable_dat=True,
                )
                if not (res & {"FINISHED"}):
                    return (False, "warn", rpt_(_MSG_ERR, reason=rpt_(_MSG_IPC_CANCELLED)), "")
                return (True, "success", rpt_(_MSG_OK), "")
            elif action == "ipc_inflate":
                eff_press = press_preset if press_preset != "NONE" else "PILLOW_PLUMP"
                res = bpy.ops.angelo.deformable_simulate(
                    "EXEC_DEFAULT", True, target_name=mesh.name, role="CLOTH",
                    solver_mode="IPC_EXACT", pressure_preset=eff_press,
                    frames=sim_f, substeps=substeps, bake_mode=ipc_bake_mode, enable_dat=True,
                )
                if not (res & {"FINISHED"}):
                    return (False, "warn", rpt_(_MSG_ERR, reason=rpt_(_MSG_IPC_CANCELLED)), "")
                return (True, "success", rpt_(_MSG_OK), "")
            elif action == "ipc_bake_modifier":
                mod_bm = "SHAPE_KEYS" if ipc_bake_mode == "SHAPE_KEYS" else "MODIFIER_CACHE"
                res = bpy.ops.angelo.ipc_bake_modifier(
                    "EXEC_DEFAULT", True, target_name=mesh.name, modifier_kind="AUTO",
                    bake_mode=mod_bm,
                )
                if not (res & {"FINISHED"}):
                    return (False, "warn", rpt_(_MSG_ERR, reason=rpt_(_MSG_IPC_NO_MOD)), "")
                return (True, "success", rpt_(_MSG_OK), "")
            elif action == "fracture":
                from mathutils import Vector
                bb = [mesh.matrix_world @ Vector(c) for c in mesh.bound_box]
                ctr = sum(bb, Vector((0.0, 0.0, 0.0))) / 8.0
                rad = max(0.25, max((c - ctr).length for c in bb))
                min_z = min(c.z for c in bb)
                scene_f = getattr(ctx, "scene", None)
                imp = ctr
                if scene_f is not None and getattr(scene_f, "cursor", None) is not None:
                    cur = Vector(scene_f.cursor.location)
                    if (cur - ctr).length <= rad * 1.25:
                        imp = cur
                mf.apply_material_fracture_sim(ctx, mesh, {
                    "kind": "material_fracture_sim", "target": None,
                    "parameters": {
                        "material_type": material, "shard_count": shards, "seed": 42,
                        "impact_point": [float(imp.x), float(imp.y), float(imp.z)],
                        "impact_impulse_ns": 240.0,
                        "field_radius": max(0.4, float(rad * 1.2)),
                        "glue_strength_mpa": None,
                        "sim_frames": sim_f, "ground_z": min(0.0, float(min_z)),
                        "explode_preview": 0.02, "separate_shards": False,
                    },
                })
            elif action == "erosion":
                tc.apply_terrain_erosion_sim(ctx, mesh, {
                    "kind": "terrain_erosion_sim", "target": None,
                    "parameters": {
                        "grid_size": grid_sz, "terrain_size_m": 20.0, "height_scale": 4.0,
                        "hydraulic_steps": sim_f, "thermal_steps": max(4, sim_f // 2), "rain_rate": 0.02,
                        "evaporation": 0.15, "talus_angle_deg": 35.0, "seed": 7, "bake_masks": True,
                    },
                })
            elif action == "sculpt":
                sp.apply_sculpt_layer_ops(ctx, mesh, {
                    "kind": "sculpt_layer_ops", "target": None,
                    "parameters": {
                        "operation": "STAMP_BRUSH", "layer_name": "Detail_01",
                        "strength": 1.0, "muted": False, "solo": False, "invert": False,
                        "mask_vertex_group": None, "brush_type": brush_t,
                        "center": [0.0, 0.0, 0.0], "radius": 0.6, "brush_strength": brush_str,
                    },
                })
        except (RefusalError, RuntimeError, ValueError) as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_v27_physics_card(bpy.types.Operator):
    """Open the Multi-Physics, Fracture & World card"""

    bl_idname = "angelo.v27_physics_card"
    bl_label = "Multi-Physics, Fracture & World"
    bl_description = "Open the Multi-Physics, Fracture, and World card"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(name="Target Tab", default="")

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active_c = getattr(card_host, "active_card", lambda: None)()
            if active_c is not None and self.target_tab and hasattr(active_c, "select_target_tab"):
                active_c.select_target_tab(self.target_tab)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _V27PhysicsSource(scope)
        card = card_mod.V27PhysicsCard(src)
        if self.target_tab:
            card.select_target_tab(self.target_tab)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_v27_physics_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "v27_physics", TITLE, WHY, glyph=GLYPH, order=71,
        operator="angelo.v27_physics_card", owner="v27_physics_ui", opens="card",
        keywords=("physics", "multiphysics", "jolt", "rigid body", "airflow", "wind tunnel", "hair dryer", "spinning fan", "flow view", "nozzle", "exact ipc", "soft body", "fracture", "simulation nodes", "node graph"),  # i18n: search keywords
    ))


def unregister():
    remove_nozzle_gizmos()
    chat_destinations.unregister("v27_physics")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
