# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sparse Smoke/Fire, PBF Liquid, Field Particles & Math Expressions Blender operators."""

import time

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    fluid_sim_ops as fl,
    particle_field_ops as pf,
    sculpt_proc_ops as sp,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
    v30_fluids_card as card_mod,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Fluids, Particles & Expressions")
WHY = n_("Sparse 3D smoke & fire, PBF liquid meshing, field particles & inline math nodes")
GLYPH = "v30_fluids"
_MSG_NO_SEL = n_("Select a mesh object for math expression nodes.")
_MSG_NO_SCENE = n_("No active scene available for this card.")
_MSG_OK = n_("Updated fluid / particle / math expression graph.")
_MSG_ERR = n_("Could not run fluid / expression action: {reason}")


class _V30FluidsSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None
        self._cache_rep = None
        self._cache_ts = 0.0
        self._cache_dir = ""
        self._backend_label = ""
        self._backend_ts = 0.0

    def _inspect_cached(self, cache_dir, *, force=False):
        now = time.monotonic()
        if force or self._cache_rep is None or self._cache_dir != cache_dir or (now - self._cache_ts) > 2.5:
            from .studios.sim_cache.store import SimCacheStore
            self._cache_rep = SimCacheStore(cache_dir).inspect("ALL")
            self._cache_dir = cache_dir
            self._cache_ts = now
        return self._cache_rep

    def _backend_chip_label(self):
        now = time.monotonic()
        if not self._backend_label or (now - self._backend_ts) > 15.0:
            try:
                from .gpu_sim_apic_fluid_bridge import apic_backend_summary
                info = apic_backend_summary()
                rec = str(info.get("recommended_backend") or "CPU")
                self._backend_label = f"{rec} GPU" if rec in {"METAL", "CUDA", "HIP"} else f"{rec} APIC"
            except Exception:
                self._backend_label = "CPU"
            self._backend_ts = now
        return self._backend_label

    def _active_sim_object(self):
        obj = self.scope.active() if self.scope else bpy.context.active_object
        if obj is not None and getattr(obj, "type", None) in {"MESH", "VOLUME"}:
            return obj
        return card_ctx.scope_active_mesh(self.scope)

    def _active_liquid_object(self, scene=None):
        active = self._active_sim_object()
        if active is not None and active.get("angelo_sim_domain") == "LIQUID" and not active.get("angelo_bubble_mode"):
            return active
        scn = scene or (bpy.context.scene if hasattr(bpy, "context") and bpy.context else None)
        if scn is not None:
            for o in reversed(list(scn.objects)):
                if o.type == "MESH" and o.get("angelo_sim_domain") == "LIQUID" and not o.get("angelo_bubble_mode"):
                    return o
        return None

    def snapshot(self):
        _w, scn, _l = card_scene.scene_and_layer(self.card, self.scope)
        active = self._active_sim_object()
        active_liq = self._active_liquid_object(scn)
        kc = card_keep_clear.view_screen([active] if active is not None else [])
        default_dir = pal.resolve_project_output_dir("Exports/SimCache")
        typed_dir = (self.card.output_field.text.strip() if self.card is not None else "") or default_dir
        rep = self._inspect_cached(typed_dir)
        summary = iface_("{count} cached sims · {size} · {stale} stale", count=len(rep["entries"]), size=rep["total_human"], stale=rep["stale_count"])
        return card_mod.Snapshot(
            active.name if active else "",
            kc,
            default_dir,
            summary,
            rep["stale_count"],
            self._backend_chip_label(),
            active_liq.name if active_liq is not None else "",
            typed_dir,
        )

    def apply(self, action, preset, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        gres = max(12, min(192, int(p.get("grid_res", 24))))
        pcount = max(64, min(5000000, int(p.get("particles", 256))))
        frames = max(4, min(600, int(p.get("sim_frames", 10))))
        buoy = max(0.5, min(10.0, float(p.get("buoyancy", 3.2))))
        visc = max(0.0, min(0.5, float(p.get("viscosity", 0.04))))
        expr = str(p.get("expression") or "sin(x * 3.0) * 0.25").strip() or "sin(x * 3.0) * 0.25"
        do_vdb = bool(p.get("export_vdb", False))
        do_vdb_seq = bool(p.get("vdb_sequence", False))
        summary_msg = rpt_(_MSG_OK)
        summary_body = ""
        try:
            if action == "smoke_sim":
                smode = str(preset or "FIRE_EXPLOSION").upper()
                is_fire = smode == "FIRE_EXPLOSION"
                liq_target = self._active_liquid_object(ctx.scene) if bool(p.get("couple_liquid", False)) else None
                use_seq = do_vdb_seq or (smode == "STEAM_PLUME" and liq_target is not None)
                if use_seq:
                    from .studios.sim_cache.ops import apply_fluid_vdb_sequence
                    seq_params = {
                        "sim_mode": smode,
                        "advection_mode": "BFECC",
                        "grid_res": gres,
                        "domain_size_m": None if liq_target is not None else 2.4,
                        "frames": frames,
                        "frame_start": int(getattr(ctx.scene, "frame_start", 1) or 1),
                        "buoyancy": buoy,
                        "vorticity": 1.6,
                        "fuel_rate": 1.4,
                        "cooling_rate": 0.25,
                        "emitter_pos": None if liq_target is not None else [0.0, 0.0, 0.35],
                        "emitter_radius": None if liq_target is not None else 0.4,
                        "liquid_object": liq_target.name if liq_target is not None else None,
                        "stream_active": bool(liq_target is not None and smode == "STEAM_PLUME"),
                        "fast_volume_shading": smode == "STEAM_PLUME",
                        "domain_name": "Angelo_Steam_Seq" if smode == "STEAM_PLUME" else "Angelo_SmokeFire_Seq",
                        "material_blackbody": is_fire,
                        "output_dir": p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache"),
                    }
                    rec = apply_fluid_vdb_sequence(ctx, {"kind": "fluid_vdb_sequence", "target": None, "parameters": seq_params})
                    if not rec.get("ok"):
                        return (False, "warn", str(rec.get("message") or rpt_(_MSG_ERR, reason="smoke_sim")), "")
                    det = rec.get("details") or {}
                    summary_msg = iface_(
                        "{mode}: {f} frames · {be} ({adv})",
                        mode=smode.replace("_", " ").title(),
                        f=det.get("frame_count", frames),
                        be=det.get("backend", "CPU"),
                        adv=det.get("advection_mode", "BFECC"),
                    )
                    summary_body = str(det.get("vdb_dir") or "")
                else:
                    vdb_p = (pal.resolve_project_output_dir("Exports/VDB", custom_path=p.get("output_dir", ""), filename="angelo_smoke_fire.vdb")
                             if do_vdb else None)
                    sres = fl.apply_fluid_smoke_fire_sim(ctx, {
                        "kind": "fluid_smoke_fire_sim", "target": None,
                        "parameters": {
                            "sim_mode": smode, "grid_res": gres, "domain_size_m": 2.4, "frames": frames,
                            "buoyancy": buoy, "vorticity": 1.4, "fuel_rate": 1.4, "cooling_rate": 0.25,
                            "emitter_pos": [0.0, 0.0, 0.35], "emitter_radius": 0.4,
                            "domain_name": "Angelo_Steam" if smode == "STEAM_PLUME" else "Angelo_SmokeFire",
                            "material_blackbody": is_fire,
                            "vdb_export_path": vdb_p,
                        },
                    })
                    summary_msg = iface_(
                        "{mode}: {vox} active voxels · {be}",
                        mode=smode.replace("_", " ").title(),
                        vox=sres.get("active_voxels", 0),
                        be=sres.get("backend", "CPU"),
                    )
            elif action == "whitewater_sim":
                from .studios.sim_cache.ops import apply_fluid_whitewater_sim
                liq_obj = self._active_liquid_object(ctx.scene)
                liq_name = liq_obj.name if liq_obj is not None else "Angelo_Liquid"
                bmode = "SURFACE_BUBBLES" if bool(p.get("surface_bubbles", False)) else "WHITEWATER"
                rec = apply_fluid_whitewater_sim(ctx, {
                    "kind": "fluid_whitewater_sim", "target": None,
                    "parameters": {
                        "liquid_object": liq_name,
                        "whitewater_name": f"{liq_name}_{'Bubbles' if bmode == 'SURFACE_BUBBLES' else 'Whitewater'}",
                        "bubble_mode": bmode,
                        "max_particles": min(131072, pcount),
                        "cache_sequence": do_vdb_seq,
                        "output_dir": p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache"),
                    },
                })
                if not rec.get("ok"):
                    return (False, "warn", str(rec.get("message") or rpt_(_MSG_ERR, reason="whitewater")), "")
                det = rec.get("details") or {}
                if bmode == "SURFACE_BUBBLES":
                    summary_msg = iface_("Surface Bubbles: {n} bubbles · {f}f", n=det.get("peak_bubbles", 0), f=det.get("frames", 1))
                else:
                    summary_msg = iface_("Whitewater: {n} particles ({be})", n=det.get("total_particles", 0), be=det.get("backend", "CPU"))
            elif action in {"cache_inspect", "cache_queue_bake", "cache_clear"}:
                from .studios.sim_cache.ops import apply_sim_cache_manage
                op_map = {"cache_inspect": "INSPECT", "cache_queue_bake": "QUEUE_BAKE", "cache_clear": "CLEAR"}
                sim_obj = self._active_sim_object()
                sim_dom = str(sim_obj.get("angelo_sim_domain") or "").upper() if sim_obj is not None else ""
                target_domain = sim_dom if (action in {"cache_clear", "cache_queue_bake"} and sim_dom) else "ALL"
                target_sim = str(sim_obj.name) if (action in {"cache_clear", "cache_queue_bake"} and sim_obj is not None and sim_dom) else ""
                cdir = p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache")
                rec = apply_sim_cache_manage(ctx, {
                    "kind": "sim_cache_manage", "target": None,
                    "parameters": {
                        "operation": op_map[action],
                        "domain": target_domain,
                        "sim_name": target_sim,
                        "cache_dir": cdir,
                        "offload_server": bool(p.get("offload_server", False)),
                    },
                })
                self._inspect_cached(cdir, force=True)
                if not rec.get("ok"):
                    return (False, "warn", str(rec.get("message") or rec.get("error") or rpt_(_MSG_ERR, reason=action)), "")
                det = rec.get("details") or {}
                if action == "cache_clear":
                    msg = iface_("Freed {size}", size=det.get("freed_human", "0 B"))
                elif action == "cache_queue_bake":
                    msg = iface_("Baked local cache ({job})", job=det.get("job_id", "simbake"))
                else:
                    msg = iface_("{count} caches · {size}", count=len(det.get("entries", [])), size=det.get("total_human", "0 B"))
                return (True, "success", msg, "")
            elif action == "liquid_sim":
                mesh = card_ctx.scope_active_mesh(self.scope)
                lsolver = str(p.get("liquid_solver") or "AUTO").upper()
                lpreset = str(p.get("liquid_preset") or "CUSTOM").upper()
                qtier = str(p.get("quality_tier") or "CUSTOM").upper()
                pour_on = bool(p.get("pour_stream", False))
                cprof = str(p.get("container_profile") or ("ESPRESSO_CUP" if (lpreset == "ESPRESSO_POUR" and pour_on) else "NONE")).upper()
                use_extra_col = bool(p.get("use_extra_collider", False))
                f_start = int(getattr(ctx.scene, "frame_start", 1) or 1)
                # Never hardcode 2.4m box or hijack active Cube unless user explicitly opted in!
                lparams = {
                    "solver_mode": lsolver,
                    "preset": lpreset,
                    "quality_tier": qtier,
                    "emitter_mode": "POUR_STREAM" if pour_on else "BLOCK",
                    "container_profile": cprof,
                    "spawn_container": bool(cprof != "NONE"),
                    "particle_count": pcount,
                    "frames": frames,
                    "frame_start": f_start,
                    "substeps": 2,
                    "rest_density": None,
                    "viscosity": visc,
                    "smoothing_radius": 0.24,
                    "domain_bounds": None,
                    "collider_objects": ([mesh.name] if (use_extra_col and mesh is not None) else []),
                    "coupled_rigid_objects": ([mesh.name] if (do_vdb and mesh is not None and not pour_on and lpreset == "CUSTOM") else []),
                    "surface_mesh": True,
                    "cache_sequence": do_vdb_seq,
                    "output_dir": (p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache")) if do_vdb_seq else None,
                    "liquid_name": "Angelo_Liquid",
                }
                lres = fl.apply_fluid_liquid_sim(ctx, {"kind": "fluid_liquid_sim", "target": None, "parameters": lparams})
                liq_handle = str(lres.get("object_handle") or lres.get("liquid_name") or "Angelo_Liquid")
                extras_notes = []
                if bool(p.get("surface_bubbles", False)) and lres.get("solver_mode") == "APIC_SPARSE":
                    from .studios.sim_cache.ops import apply_fluid_whitewater_sim
                    brec = apply_fluid_whitewater_sim(ctx, {
                        "kind": "fluid_whitewater_sim", "target": None,
                        "parameters": {
                            "liquid_object": liq_handle,
                            "whitewater_name": f"{liq_handle}_Bubbles",
                            "bubble_mode": "SURFACE_BUBBLES",
                            "cache_sequence": do_vdb_seq,
                            "output_dir": p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache"),
                        },
                    })
                    if brec.get("ok"):
                        bdet = brec.get("details") or {}
                        extras_notes.append(f"{bdet.get('peak_bubbles', 0)} bubbles")
                if bool(p.get("chain_steam", False)) and lres.get("solver_mode") == "APIC_SPARSE":
                    from .studios.sim_cache.ops import apply_fluid_vdb_sequence
                    srec = apply_fluid_vdb_sequence(ctx, {
                        "kind": "fluid_vdb_sequence", "target": None,
                        "parameters": {
                            "domain_name": f"{liq_handle}_Steam",
                            "sim_mode": "STEAM_PLUME",
                            "advection_mode": "BFECC",
                            "grid_res": min(48, max(20, gres)),
                            "domain_size_m": None,
                            "frames": max(2, min(frames, 48)),
                            "frame_start": f_start,
                            "liquid_object": liq_handle,
                            "stream_active": pour_on,
                            "fast_volume_shading": True,
                            "material_blackbody": False,
                            "output_dir": p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache"),
                        },
                    })
                    if srec.get("ok"):
                        sdet = srec.get("details") or {}
                        extras_notes.append(f"steam {sdet.get('frame_count', 0)}f")
                summary_msg = iface_(
                    "{preset}: {pts} pts · {tris} tris · {f}f ({be})",
                    preset=lpreset.replace("_", " ").title(),
                    pts=lres.get("particle_count", 0),
                    tris=lres.get("surface_triangles", 0),
                    f=lres.get("frames", frames),
                    be=lres.get("backend", "CPU"),
                )
                if extras_notes:
                    summary_body = " + ".join(extras_notes)
            elif action == "particles":
                pres = pf.apply_field_particle_sim(ctx, {
                    "kind": "field_particle_sim", "target": None,
                    "parameters": {
                        "emitter_object": None, "particle_count": min(131072, pcount), "frames": frames,
                        "lifetime_frames": max(frames * 2, 24), "initial_speed": 1.2, "gravity_z": -9.81,
                        "drag": 0.08, "fields": [], "collider_objects": [],
                        "instance_object": None, "system_name": "Angelo_Particles", "seed": 7,
                    },
                })
                summary_msg = iface_("Particles: {n} pts · {f}f", n=pres.get("particle_count", min(131072, pcount)), f=frames)
            elif action == "math_expr":
                mesh = card_ctx.scope_active_mesh(self.scope)
                if mesh is None:
                    return (False, "warn", rpt_(_MSG_NO_SEL), "")
                sp.apply_geonodes_math_expr(ctx, mesh, {
                    "kind": "geonodes_math_expr", "target": None,
                    "parameters": {
                        "expression": expr, "output_target": "OFFSET_Z",
                        "attribute_name": "math_val", "modifier_name": "Angelo_MathExpr",
                    },
                })
                summary_msg = iface_("Applied math expression on {name}.", name=mesh.name)
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", summary_msg, summary_body)


class ANGELO_OT_v30_fluids_card(bpy.types.Operator):
    """Open the Fluids, Particles & Expressions card"""

    bl_idname = "angelo.v30_fluids_card"
    bl_label = "Fluids, Particles & Expressions"
    bl_description = "Open the Fluids, Particles, and Expressions card"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _V30FluidsSource(scope)
        card = card_mod.V30FluidsCard(src)
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_v30_fluids_card,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "v30_fluids", TITLE, WHY, glyph=GLYPH, order=72,
        operator="angelo.v30_fluids_card", owner="v30_fluids_ui", opens="card",
    ))


def unregister():
    chat_destinations.unregister("v30_fluids")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
