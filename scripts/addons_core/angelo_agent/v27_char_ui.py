# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Neural Deformer, Hair/Feather Groom, Creature Auto-Rig & Flesh Inertia Blender operators."""

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    flesh_time_ops as ft,
    groom_abc_export as abc_exp,
    groom_rig_ops as gr,
    mesh_to_hair_ops as m2h,
    neural_deformer_ops as nd,
    studio_command_palette as pal,
    time_editor_ops as te,
    v260_card_ctx as card_ctx,
    v27_char_card as card_mod,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_
from .v300_path_guard import safe_filename

TITLE = n_("Creature Rig, Groom, Flesh & Time")
WHY = n_("Neural pose deformers, hair/feather grooming, creature locomotion, soft-tissue & clip Time Editor")
GLYPH = "v27_char"
_MSG_NO_SEL = n_("Select a mesh object first.")
_MSG_NO_RIG = n_("Select an armature or animated object for the Time Editor.")
_MSG_NO_CLIP = n_("Enter an existing Action name for Clip A first.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated creature rig / groom / flesh simulation.")
_MSG_M2H_CURVES = n_("Generated '{name}' ({curves} hair curves).")
_MSG_M2H_CARDS = n_("Generated '{name}' ({tris} tris, {cards} hair cards).")
_MSG_TIME_OK = n_("Built Time Editor clip '{action}' ({frames} frames).")
_MSG_ERR = n_("Could not run character action: {reason}")


def _find_armature(scope):
    sel = card_ctx.scope_selected(scope)
    active = scope.active() if scope else bpy.context.active_object
    if active and active not in sel:
        sel.append(active)
    arm = next((o for o in sel if o.type == "ARMATURE"), None)
    if arm is None:
        mesh = card_ctx.scope_active_mesh(scope)
        if mesh is not None:
            mod = next((m for m in mesh.modifiers if m.type == "ARMATURE" and m.object), None)
            arm = mod.object if mod else None
    return arm


def _classify_actions(scene, arm, mesh):
    """Partition Blender Actions by Slotted Action target_id_type so Time Editor pickers show relevant clips."""
    body_acts, face_acts, cam_acts = [], [], []
    for act in getattr(bpy.data, "actions", ()):
        slots = getattr(act, "slots", None)
        if slots:
            types = {getattr(sl, "target_id_type", None) for sl in slots}
            if "KEY" in types:
                face_acts.append(act.name)
            if "CAMERA" in types or ("OBJECT" in types and "camera" in act.name.lower()):
                cam_acts.append(act.name)
            if "OBJECT" in types and "camera" not in act.name.lower():
                body_acts.append(act.name)
            elif not (types & {"KEY", "CAMERA"}):
                body_acts.append(act.name)
        else:
            body_acts.append(act.name)
            if "face" in act.name.lower() or "morph" in act.name.lower():
                face_acts.append(act.name)
            if "cam" in act.name.lower():
                cam_acts.append(act.name)
    active_body = arm.animation_data.action.name if (arm and arm.animation_data and arm.animation_data.action) else ""
    default_a = active_body if active_body in body_acts else (body_acts[0] if body_acts else "")
    other_body = [a for a in body_acts if a != default_a]
    default_b = other_body[0] if other_body else ""

    active_face = ""
    if mesh is not None and mesh.data and mesh.data.shape_keys and mesh.data.shape_keys.animation_data and mesh.data.shape_keys.animation_data.action:
        active_face = mesh.data.shape_keys.animation_data.action.name
    default_face = active_face if active_face in face_acts else (face_acts[0] if face_acts else "")

    cam = scene.camera if scene is not None else None
    active_cam = ""
    if cam is not None:
        if cam.animation_data and cam.animation_data.action:
            active_cam = cam.animation_data.action.name
        elif cam.parent and cam.parent.animation_data and cam.parent.animation_data.action:
            active_cam = cam.parent.animation_data.action.name
    default_cam = active_cam if active_cam in cam_acts else (cam_acts[0] if cam_acts else "")
    return (
        tuple(body_acts), tuple(face_acts), tuple(cam_acts),
        default_a, default_b, default_face, default_cam,
    )


class _V27CharSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        mesh = card_ctx.scope_active_mesh(self.scope)
        arm = _find_armature(self.scope)
        face_meshes = tuple(
            o.name for o in getattr(scene, "objects", ())
            if o.type == "MESH" and o.data and o.data.shape_keys and o.data.shape_keys.key_blocks
        )
        cameras = tuple(o.name for o in getattr(scene, "objects", ()) if o.type == "CAMERA")
        bound_face = te._resolve_face_mesh(scene, arm, None) if (scene is not None and arm is not None) else mesh
        body_acts, face_acts, cam_acts, def_a, def_b, def_face, def_cam = _classify_actions(scene, arm, bound_face)
        kc = card_keep_clear.view_screen([o for o in (mesh, arm) if o is not None])
        out_dir = pal.resolve_project_output_dir("Exports/Neural")
        from .studios.hair_dynamics import card_bridge as hd_bridge
        hd_snap = hd_bridge.snapshot_hair_dynamics(self.scope, scene)
        return card_mod.Snapshot(
            mesh.name if mesh else "", kc, arm.name if arm else "",
            out_dir, def_a, def_b,
            body_actions=body_acts,
            face_actions=face_acts,
            camera_actions=cam_acts,
            face_meshes=face_meshes,
            cameras=cameras,
            default_face_action=def_face,
            default_camera_action=def_cam,
            default_face_mesh=bound_face.name if (bound_face and bound_face.name in face_meshes) else "",
            default_camera_obj=scene.camera.name if (scene and scene.camera) else (cameras[0] if cameras else ""),
            **hd_snap,
        )

    def apply(self, action, creature_type, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        strands = max(16, int(p.get("strand_count", 96)))
        child_m = max(1, int(p.get("child_mult", 8)))
        hair_len = max(0.05, float(p.get("hair_length", 0.25)))
        groom_t = str(p.get("groom_type") or "REALISTIC_HAIR")
        tissue = str(p.get("tissue_preset") or "MUSCLE_FIRM")
        inertia = max(0.1, float(p.get("inertia_scale", 1.0)))
        do_onnx = bool(p.get("export_onnx", True))
        cards_mode = bool(p.get("hair_cards_mode", False))
        facial_mode = bool(p.get("facial_hair_mode", False))
        try:
            from .studios.hair_dynamics import card_bridge as hd_bridge, card_section as hd_sec
            if action in hd_sec.HAIR_DYN_ACTIONS:
                return hd_bridge.apply_hair_dynamics_card_action(action, ctx, self.scope, p, card_ctx.push_undo)
            if action == "export_groom_abc":
                sel = card_ctx.scope_selected(self.scope)
                active = self.scope.active() if self.scope else bpy.context.active_object
                cobj = active if (active and active.type == "CURVES") else next((o for o in sel if o.type == "CURVES"), None)
                if cobj is None:
                    return (False, "warn", rpt_(n_("Select a Hair Curves object first.")), "")
                abc_path = pal.resolve_project_output_dir(
                    "Exports/Groom", custom_path="",
                    filename=f"{safe_filename(cobj.name)}.abc",
                )
                cubic = bool(p.get("vol_ue5_cubic", bool(cobj.get("angelo_anyhair_volumetric"))))
                res = abc_exp.export_groom_abc(cobj, abc_path, cubic_bezier=cubic)
                return (True, "success", rpt_(n_("Exported UE5 Groom v1.5 ({curves} strands) -> {path}"), curves=res["curves"], path=res["filepath"]), "")
            if action == "export_groom_xgen":
                from .studios.anyhair.export_xgen import export_groom_xgen
                sel = card_ctx.scope_selected(self.scope)
                active = self.scope.active() if self.scope else bpy.context.active_object
                cobj = active if (active and active.type == "CURVES") else next((o for o in sel if o.type == "CURVES"), None)
                if cobj is None:
                    return (False, "warn", rpt_(n_("Select a Hair Curves object first.")), "")
                xg_path = pal.resolve_project_output_dir(
                    "Exports/XGen", custom_path="",
                    filename=f"{safe_filename(cobj.name)}_xgen.abc",
                )
                res = export_groom_xgen(cobj, xg_path, profile=str(p.get("vol_xgen_profile") or "GUIDES"))
                return (True, "success", rpt_(n_("Exported Maya XGen {profile} ({curves} curves) -> {path}"), profile=res["profile"], curves=res["curves"], path=res["filepath"]), "")
            if action == "fit_prefab_scalp":
                from .studios.anyhair.prefab_scalp import fit_prefab_scalp_to_mesh
                mesh = card_ctx.scope_active_mesh(self.scope)
                if mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                fwd_ax = str(p.get("vol_facing_axis") or "-Y")
                if fwd_ax.upper() == "AUTO":
                    fwd_ax = "-Y"
                s_obj, info = fit_prefab_scalp_to_mesh(
                    ctx.scene, mesh, head_obj=mesh,
                    preset=str(p.get("vol_prefab_preset") or "AUTO"),
                    forward_axis=fwd_ax,
                )
                # Deterministically select ONLY the active source mesh and newly fitted scalp via the bound view layer.
                vl = ctx.view_layer
                for prev in list(card_ctx.scope_selected(self.scope)):
                    try:
                        prev.select_set(False, view_layer=vl) if vl is not None else prev.select_set(False)
                    except TypeError:
                        prev.select_set(False)
                    except Exception:
                        pass
                try:
                    s_obj.select_set(True, view_layer=vl) if vl is not None else s_obj.select_set(True)
                    mesh.select_set(True, view_layer=vl) if vl is not None else mesh.select_set(True)
                except TypeError:
                    s_obj.select_set(True)
                    mesh.select_set(True)
                if vl is not None:
                    vl.objects.active = mesh
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(n_("Fitted prefab scalp '{name}' ({quads} quads)."), name=s_obj.name, quads=info["quads"]), "")
            if action == "time_editor":
                arm = _find_armature(self.scope) or card_ctx.scope_active_mesh(self.scope)
                if arm is None:
                    return (False, "warn", rpt_(_MSG_NO_RIG), "")
                clip_a = str(p.get("clip_a") or "").strip()
                if not clip_a:
                    return (False, "warn", rpt_(_MSG_NO_CLIP), "")
                time_op = str(p.get("time_op") or "STITCH_ROOT_MOTION")
                spd = max(0.1, min(4.0, float(p.get("speed_scale", 1.0))))
                res = te.apply_time_editor_clips(ctx, {
                    "kind": "time_editor_clips", "target": None,
                    "parameters": {
                        "operation": time_op,
                        "armature": arm.name,
                        "clip_a_action": clip_a,
                        "clip_b_action": str(p.get("clip_b") or "").strip() or None,
                        "face_action": str(p.get("face_action") or "").strip() or None,
                        "face_mesh": str(p.get("face_mesh") or "").strip() or None,
                        "face_frame_offset": max(-100000, min(100000, int(p.get("face_offset", 0)))),
                        "face_speed_scale": max(0.1, min(4.0, float(p.get("face_speed_scale", spd)))),
                        "camera_action": str(p.get("camera_action") or "").strip() or None,
                        "camera_object": str(p.get("camera_object") or "").strip() or None,
                        "camera_frame_offset": max(-100000, min(100000, int(p.get("camera_offset", 0)))),
                        "camera_speed_scale": max(0.1, min(4.0, float(p.get("camera_speed_scale", spd)))),
                        "root_bone": str(p.get("root_bone") or "Root").strip() or "Root",
                        "blend_frames": max(0, min(60, int(p.get("blend_frames", 6)))),
                        "speed_scale": spd,
                        "output_action": str(p.get("output_action") or "Angelo_StitchedAction").strip() or "Angelo_StitchedAction",
                    },
                })
                card_ctx.push_undo(f"Time Editor: {time_op}")  # i18n: Blender undo step label
                return (True, "success", rpt_(_MSG_TIME_OK, action=res.get("output_action", ""), frames=res.get("total_frames", 0)), "")
            if action == "creature_rig":
                gr.apply_creature_rig_locomotion(ctx, {
                    "kind": "creature_rig_locomotion", "target": None,
                    "parameters": {
                        "creature_type": creature_type, "rig_name": "Angelo_CreatureRig",
                        "body_length": 1.4, "body_height": 0.9, "leg_count": 4,
                        "terrain_object": None, "generate_walk_cycle": True,
                        "cycle_frames": 24, "stride_length": 0.7, "step_height": 0.16,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                return (True, "success", rpt_(_MSG_OK), "")
            mesh = card_ctx.scope_active_mesh(self.scope)
            if mesh is None:
                return (False, "warn", rpt_(_MSG_NO_SEL), "")
            if action == "groom_hair":
                gr.apply_groom_stack_ops(ctx, mesh, {
                    "kind": "groom_stack_ops", "target": None,
                    "parameters": {
                        "groom_type": groom_t, "groom_name": "Angelo_Groom",
                        "strand_count": strands, "segments_per_strand": 8, "length": hair_len,
                        "parting_x": 0.0, "clump_strength": 0.35, "clump_count": 6,
                        "curl_amplitude": 0.015, "curl_frequency": 2.5, "frizz_strength": 0.008,
                        "cut_mask_noise": 0.1, "simulate_dynamics": False, "sim_frames": 4,
                        "child_multiplier": child_m, "seed": 7,
                    },
                })
            elif action == "mesh_to_hair":
                other_meshes = [o for o in card_ctx.scope_selected(self.scope) if o.type == "MESH" and o != mesh]
                scalp_ref = other_meshes[0].name if other_meshes else None
                vol_mode = str(p.get("vol_groom_mode") or "HEAD_HAIR")
                if vol_mode == "FACIAL_HAIR":
                    cards_mode = False
                use_vol = bool(
                    p.get("vol_open")
                    or p.get("vol_configured")
                    or vol_mode == "FACIAL_HAIR"
                    or ("vol_groom_preset" in p and p.get("vol_open") is not False)
                )
                use_legacy_facial = bool(facial_mode and vol_mode != "FACIAL_HAIR")
                raw_vc = str(p.get("vol_card_style") or "ANIME_BLADES").upper()
                vol_card_style = (raw_vc if raw_vc in ("ANIME_BLADES", "REALISTIC_LAYERS") else "ANIME_BLADES") if use_vol else "AUTO"
                m2h_res = m2h.apply_mesh_to_hair_groom(ctx, mesh, {
                    "kind": "mesh_to_hair_groom", "target": None,
                    "parameters": {
                        "scalp_object": scalp_ref, "collision_object": scalp_ref,
                        "output_mode": "HAIR_CARDS" if cards_mode else "CURVES",
                        "chroma_key_mode": "AUTO", "chroma_key_color": [0.22, 0.92, 0.22, 1.0],
                        "chroma_key_threshold": 0.36,
                        "strand_count": None if use_vol else max(64, strands * 3),
                        "segments_per_strand": None if use_vol else 12,
                        "macro_lock_count": None if use_vol else 28,
                        "child_multiplier": child_m, "clump_strength": 0.55,
                        "curl_amplitude": 0.008, "curl_frequency": 2.5, "frizz_strength": 0.005,
                        "strand_radius": 0.0018, "card_width": 0.018, "collision_margin": 0.003,
                        "sample_albedo": True, "despill_strength": 0.85,
                        "base_color": [0.18, 0.11, 0.07, 1.0],
                        "hair_shader": "ANISOTROPIC_CARD" if cards_mode else "PRINCIPLED_HAIR_HUANG",
                        "simulate_dynamics": False, "sim_frames": 8, "wind_strength": 0.35,
                        "keep_isolated_mesh": False, "hide_source_mesh": False,
                        "enable_facial_hair": use_legacy_facial, "enabled_regions": None,
                        "facing_axis": str(p.get("vol_facing_axis") or "AUTO"),
                        "reconstruct_dermis": use_legacy_facial,
                        "despill_v2": True, "write_ue5_attributes": True,
                        "export_abc_path": None, "export_abc_preset": "ALEMBIC_YUP_CM",
                        "export_abc_cubic": bool(p.get("vol_ue5_cubic", use_vol)),
                        "export_groups": None, "ue5_scale": 1.0, "ue5_offset_cm": [0.0, 0.0, 0.0],
                        "solver_backend": "AUTO", "groom_mode": vol_mode,
                        "groom_preset": str(p.get("vol_groom_preset") or "STANDARD") if (use_vol and vol_mode != "FACIAL_HAIR") else None,
                        "hair_style_preset": str(p.get("vol_style_preset") or "DEFAULT") if use_vol else "DEFAULT",
                        "facial_preset": str(p.get("vol_facial_preset") or "SHORT_BEARD"),
                        "facial_topology_mode": "AUTO",
                        "parting_mode": str(p.get("vol_parting_mode") or "AUTO") if use_vol else "AUTO",
                        "flow_precision": "AUTO",
                        "card_style": vol_card_style if cards_mode else "AUTO",
                        "card_triangle_budget": 16000, "card_atlas_resolution": 1024,
                        "under_scalp_root_cap": bool(p.get("vol_root_cap", False)) if use_vol else False,
                        "export_xgen_path": None,
                        "xgen_profile": str(p.get("vol_xgen_profile") or "GUIDES"),
                        "xgen_scale_mode": "SCENE_METERS_TO_CM", "xgen_scale_cm": 100.0,
                        "groom_name": f"{mesh.name[:40]}_Hair", "seed": 19,
                    },
                })
                card_ctx.push_undo(iface_(TITLE))
                mg = (m2h_res or {}).get("mesh_to_hair") or {}
                out_name = mg.get("groom_name") or mg.get("object") or mg.get("groom_object") or f"{mesh.name[:40]}_Hair"
                if cards_mode:
                    tris = int(mg.get("triangle_count") or mg.get("triangles") or 0)
                    cards = int(mg.get("card_count") or mg.get("cards") or 0)
                    return (True, "success", rpt_(_MSG_M2H_CARDS, name=out_name, tris=tris, cards=cards), "")
                curves = int(mg.get("effective_strands") or mg.get("guide_strands") or mg.get("strands") or mg.get("curves") or 0)
                return (True, "success", rpt_(_MSG_M2H_CURVES, name=out_name, curves=curves), "")
            elif action == "neural_train":
                nd.apply_neural_deformer_ops(ctx, mesh, {
                    "kind": "neural_deformer_ops", "target": None,
                    "parameters": {
                        "operation": "TRAIN_FROM_SIM", "armature": None,
                        "pose_samples": 10, "hidden_basis": 6, "regularization": 1e-3,
                        "pose_vector": None, "export_path": None,
                    },
                })
                if do_onnx:
                    onnx_path = pal.resolve_project_output_dir(
                        "Exports/Neural", custom_path=p.get("output_dir", ""),
                        filename=f"angelo-neural-{safe_filename(mesh.name)}.onnx",
                    )
                    nd.apply_neural_deformer_ops(ctx, mesh, {
                        "kind": "neural_deformer_ops", "target": None,
                        "parameters": {"operation": "EXPORT_ONNX", "export_path": onnx_path, "armature": None},
                    })
                    nd.apply_neural_deformer_ops(ctx, mesh, {
                        "kind": "neural_deformer_ops", "target": None,
                        "parameters": {"operation": "INSTALL_LIVE_HOOK", "armature": None},
                    })
            elif action == "flesh_sim":
                ft.apply_flesh_dynamic_sim(ctx, mesh, {
                    "kind": "flesh_dynamic_sim", "target": None,
                    "parameters": {
                        "armature": None, "collider_objects": [], "tissue_preset": tissue,
                        "frames": 10, "substeps": 2, "inertia_scale": inertia,
                        "slide_strength": 0.55, "vertex_group": None, "bake_shape_key": True,
                    },
                })
        except (RefusalError, ValueError) as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


class ANGELO_OT_v27_char_card(bpy.types.Operator):
    """Open the Creature Rig, Groom & Flesh card"""

    bl_idname = "angelo.v27_char_card"
    bl_label = "Creature Rig, Groom & Flesh"
    bl_description = "Open the Creature Rig, Groom, and Flesh card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _V27CharSource(scope)
        card = card_mod.V27CharCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_v27_char_card,)


def register():
    from .studios.hair_dynamics import ui as hd_ui
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hd_ui.register()
    chat_destinations.register(chat_destinations.Feature(
        "v27_char", TITLE, WHY, glyph=GLYPH, order=65,
        operator="angelo.v27_char_card", owner="v27_char_ui", opens="card",
    ))


def unregister():
    from .studios.hair_dynamics import ui as hd_ui
    chat_destinations.unregister("v27_char")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    hd_ui.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
