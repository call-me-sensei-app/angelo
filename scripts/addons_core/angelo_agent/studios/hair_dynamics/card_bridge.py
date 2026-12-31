# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""V27CharCard corner-card bridge for v4.0.0 Strand Hair Dynamics & Collision."""

import bpy

from ... import v260_card_ctx
from ...refusal_codes import RefusalError
from ...ui_text import iface_, n_
from .bake import bake_hair_dynamics_to_sim_cache, build_hand_sweep_demo_fixture
from .graph import is_hair_dynamics_modifier
from .measure import _inspect_simulation_bakes, compute_scene_staleness_hash, read_recipe
from .ops import apply_hair_dynamics_sim

_MSG_NO_GROOM = n_("Select a Hair Curves object, legacy Curve, or Hair Particle mesh first.")
_MSG_NO_COL = n_("Select the hair groom AND at least one collider mesh or armature.")
_MSG_SETUP_OK = n_("Hair Dynamics ready on {name} ({substeps} substeps, {cols} colliders).")
_MSG_COL_OK = n_("Added {added} colliders to {name} ({substeps} substeps).")
_MSG_BAKE_OK = n_("Baked {frames} Hair Dynamics frames into Sim Cache.")
_MSG_DEMO_OK = n_("Spawned Hand-Sweep Collision Test ({hair}) — press Play to preview.")
_MSG_REM_OK = n_("Removed Hair Dynamics from {name}.")
_MSG_COSSERAT_OK = n_("Cosserat Rod Hair baked {frames} frames on {name} ({device}).")
_MSG_COSSERAT_RESET = n_("Restored Cosserat hair rest pose on {name}.")


def _pick_groom_and_extras(scope, scene):
    """Find the active/selected groom object (CURVES > CURVE > Hair-Particle MESH) and other selected objects."""
    sel = v260_card_ctx.scope_selected(scope) if scope is not None else [o for o in scene.objects if o.select_get()]
    active = scope.active() if scope is not None else bpy.context.active_object
    if active is not None and active not in sel:
        sel = [active] + sel

    def _is_hair_psys_mesh(o):
        return o.type == "MESH" and any(
            ps.settings and ps.settings.type == "HAIR" for ps in getattr(o, "particle_systems", ())
        )

    groom = None
    for pred in (
        lambda o: o == active and o.type == "CURVES",
        lambda o: o.type == "CURVES",
        lambda o: o == active and o.type == "CURVE",
        lambda o: o.type == "CURVE",
        lambda o: o == active and _is_hair_psys_mesh(o),
        _is_hair_psys_mesh,
    ):
        groom = next((o for o in sel if pred(o)), None)
        if groom is not None:
            break
    extras = [o for o in sel if o != groom and o.type in {"MESH", "ARMATURE"}]
    return groom, extras


def snapshot_hair_dynamics(scope, scene):
    """Lightweight, strictly read-only snapshot for ``V27CharCard`` Hair Sim tab (never steps frames)."""
    if scene is None:
        return {}
    groom, extras = _pick_groom_and_extras(scope, scene)
    cosserat_dev = iface_(n_("CPU SIMD"))
    try:
        from ...ipc_physics_bridge import ipc_backend_info
        binfo = ipc_backend_info()
        if binfo.get("hair_available"):
            cosserat_dev = iface_(n_("CUDA GPU")) if binfo.get("recommended_hair_device") == "cuda" else iface_(n_("CPU SIMD"))
        else:
            cosserat_dev = iface_(n_("Unavailable"))
    except Exception:
        cosserat_dev = iface_(n_("CPU SIMD"))
    if groom is None:
        return {"hair_dyn_has_extra_sel": bool(extras), "hair_cosserat_device": cosserat_dev}
    recipe = read_recipe(groom)
    dyn_mod = next((m for m in getattr(groom, "modifiers", ()) if is_hair_dynamics_modifier(m)), None)
    configured = bool(recipe is not None and dyn_mod is not None)
    guides = len(groom.data.curves) if (groom.type == "CURVES" and groom.data is not None) else 0
    surf = (recipe or {}).get("surface_object") or (
        groom.data.surface.name if (groom.type == "CURVES" and groom.data and groom.data.surface) else ""
    )
    substeps = int(((recipe or {}).get("params") or {}).get("substeps", 0))
    cols = len((recipe or {}).get("colliders") or ())
    baked_frames = 0
    stale = False
    if configured:
        binfo = _inspect_simulation_bakes(dyn_mod)
        baked_frames = int(binfo.get("baked_frames", 0))
        if baked_frames > 0:
            baked_h = str((recipe or {}).get("baked_hash") or "")
            if baked_h:
                stale = baked_h != compute_scene_staleness_hash(groom, scene, recipe)
    return {
        "groom_name": groom.name,
        "groom_guides": guides,
        "hair_dyn_configured": configured,
        "hair_dyn_surface": surf,
        "hair_dyn_colliders": cols,
        "hair_dyn_substeps": substeps,
        "hair_dyn_baked_frames": baked_frames,
        "hair_dyn_stale": stale,
        "hair_dyn_has_extra_sel": bool(extras),
        "hair_cosserat_device": cosserat_dev,
    }


def _maybe_start_playback():
    if bpy.app.background:
        return
    try:
        scr = getattr(bpy.context, "screen", None)
        if scr is not None and not getattr(scr, "is_animation_playing", False):
            bpy.ops.screen.animation_play()
    except Exception:
        pass


def apply_hair_dynamics_card_action(action, ctx, scope, params, push_undo):
    """Execute one Hair Sim card action and return ``(ok, kind, title, body)``."""
    p = dict(params or {})
    scene = ctx.scene
    groom, extras = _pick_groom_and_extras(scope, scene)
    preset = str(p.get("hd_preset") or "NATURAL")
    quality = str(p.get("hd_quality") or "GOOD")
    role = str(p.get("hd_collider_role") or "HAND")
    edge_c = bool(p.get("hd_edge_contacts", True))
    margin_mm = float(p.get("hd_margin_mm", 4.0))
    wind_x = float(p.get("hd_wind_x", 0.0))

    try:
        if action == "hair_dyn_hand_sweep":
            res = build_hand_sweep_demo_fixture(scene, preset=preset, quality=quality)
            if not res.get("ok"):
                return False, "warn", str(res), ""
            push_undo(iface_("Hair Dynamics Hand-Sweep Test"))
            _maybe_start_playback()
            return True, "success", iface_(_MSG_DEMO_OK, hair=res.get("hair_object", "")), ""

        if groom is None:
            return False, "warn", iface_(_MSG_NO_GROOM), ""

        if action == "hair_dyn_setup":
            # Partition extras: if groom has no surface yet and one extra is a head/scalp mesh, infer scalp vs collider
            surf_name = None
            col_names = []
            if groom.type == "CURVES" and groom.data and groom.data.surface:
                surf_name = groom.data.surface.name
            for o in extras:
                if surf_name is None and o.type == "MESH" and any(k in o.name.lower() for k in ("head", "scalp", "bust", "body")):
                    surf_name = o.name
                elif o.name != surf_name:
                    col_names.append(o.name)
            rec = apply_hair_dynamics_sim(ctx, {
                "kind": "hair_dynamics_sim", "target": None,
                "parameters": {
                    "operation": "SETUP",
                    "groom_object": groom.name,
                    "surface_object": surf_name,
                    "collider_objects": col_names,
                    "collider_role": role,
                    "preset": preset,
                    "quality": quality,
                    "edge_contacts": edge_c,
                    "margin_mm": margin_mm,
                    "wind": [wind_x, 0.0, 0.0],
                    "convert_input": True,
                },
            })
            if not rec.get("ok"):
                return False, "warn", str(rec.get("message") or rec.get("error") or action), ""
            push_undo(iface_("Setup Hair Dynamics"))
            det = rec.get("details") or {}
            _maybe_start_playback()
            return True, "success", iface_(
                _MSG_SETUP_OK,
                name=det.get("groom_object", groom.name),
                substeps=det.get("substeps", 14),
                cols=len(det.get("colliders") or ()),
            ), ""

        if action == "hair_dyn_add_collider":
            if not extras:
                return False, "warn", iface_(_MSG_NO_COL), ""
            rec = apply_hair_dynamics_sim(ctx, {
                "kind": "hair_dynamics_sim", "target": None,
                "parameters": {
                    "operation": "ADD_COLLIDER",
                    "groom_object": groom.name,
                    "collider_objects": [o.name for o in extras],
                    "collider_role": role,
                    "edge_contacts": edge_c,
                    "margin_mm": margin_mm,
                },
            })
            if not rec.get("ok"):
                return False, "warn", str(rec.get("message") or rec.get("error") or action), ""
            push_undo(iface_("Add Hair Collider"))
            det = rec.get("details") or {}
            return True, "success", iface_(
                _MSG_COL_OK, added=len(extras), name=groom.name, substeps=det.get("substeps", 14),
            ), ""

        if action == "hair_dyn_bake":
            res = bake_hair_dynamics_to_sim_cache(scene, groom)
            push_undo(iface_("Bake Hair Dynamics Cache"))
            return True, "success", iface_(_MSG_BAKE_OK, frames=res.get("blob_frames", 0)), str(res.get("bake_dir", ""))

        if action == "hair_dyn_remove":
            rec = apply_hair_dynamics_sim(ctx, {
                "kind": "hair_dynamics_sim", "target": None,
                "parameters": {"operation": "REMOVE", "groom_object": groom.name},
            })
            if not rec.get("ok"):
                return False, "warn", str(rec.get("message") or rec.get("error") or action), ""
            push_undo(iface_("Remove Hair Dynamics"))
            return True, "success", iface_(_MSG_REM_OK, name=groom.name), ""

        if action == "hair_dyn_cosserat_bake":
            fibre = str(p.get("hd_fibre_preset") or "HUMAN_HAIR")
            hold = float(p.get("hd_hold_groom", 0.65))
            frames = max(2, int(p.get("hd_cosserat_frames", 24)))
            col_names = [o.name for o in extras if o.type == "MESH"]
            rec = apply_hair_dynamics_sim(ctx, {
                "kind": "hair_dynamics_sim", "target": None,
                "parameters": {
                    "operation": "BAKE_COSSERAT",
                    "groom_object": groom.name,
                    "collider_objects": col_names,
                    "fibre_preset": fibre,
                    "hold_groom": hold,
                    "frames": frames,
                    "wind": [wind_x, 0.0, 0.0],
                    "bake_animation": True,
                },
            })
            if not rec.get("ok"):
                return False, "warn", str(rec.get("message") or rec.get("error") or action), ""
            push_undo(iface_("Bake Cosserat Rod Hair"))
            det = rec.get("details") or {}
            return True, "success", iface_(
                _MSG_COSSERAT_OK,
                frames=det.get("frames", frames),
                name=groom.name,
                device=str(det.get("device") or "cpu").upper(),
            ), ""

        if action == "hair_dyn_cosserat_reset":
            from ... import ipc_physics_ops
            ipc_physics_ops.reset_ipc_cosserat_hair(groom)
            push_undo(iface_("Reset Cosserat Rod Hair"))
            return True, "success", iface_(_MSG_COSSERAT_RESET, name=groom.name), ""
    except RefusalError as exc:
        return False, "warn", str(exc), ""
    except Exception as exc:  # noqa: BLE001 — card_host boundary must stay safe
        return False, "warn", str(exc), ""
    return False, "warn", str(action), ""
