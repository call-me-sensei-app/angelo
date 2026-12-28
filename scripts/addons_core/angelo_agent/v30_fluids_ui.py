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

    def _inspect_cached(self, cache_dir, *, force=False):
        now = time.monotonic()
        if force or self._cache_rep is None or self._cache_dir != cache_dir or (now - self._cache_ts) > 2.5:
            from .studios.sim_cache.store import SimCacheStore
            self._cache_rep = SimCacheStore(cache_dir).inspect("ALL")
            self._cache_dir = cache_dir
            self._cache_ts = now
        return self._cache_rep

    def _active_sim_object(self):
        obj = self.scope.active() if self.scope else bpy.context.active_object
        if obj is not None and getattr(obj, "type", None) in {"MESH", "VOLUME"}:
            return obj
        return card_ctx.scope_active_mesh(self.scope)

    def snapshot(self):
        _w, _s, _l = card_scene.scene_and_layer(self.card, self.scope)
        active = self._active_sim_object()
        kc = card_keep_clear.view_screen([active] if active is not None else [])
        cache_dir = pal.resolve_project_output_dir("Exports/SimCache")
        rep = self._inspect_cached(cache_dir)
        summary = iface_("{count} cached sims · {size} · {stale} stale", count=len(rep["entries"]), size=rep["total_human"], stale=rep["stale_count"])
        return card_mod.Snapshot(active.name if active else "", kc, cache_dir, summary, rep["stale_count"])

    def apply(self, action, preset, host=None, params=None):
        ctx = card_ctx.make_live_context(self.card, self.scope, host)
        if ctx is None:
            return (False, "warn", rpt_(_MSG_NO_SCENE), "")
        p = params or {}
        gres = max(12, min(128, int(p.get("grid_res", 24))))
        pcount = max(64, min(131072, int(p.get("particles", 256))))
        frames = max(4, min(240, int(p.get("sim_frames", 10))))
        buoy = max(0.5, min(10.0, float(p.get("buoyancy", 3.2))))
        visc = max(0.0, min(0.5, float(p.get("viscosity", 0.04))))
        expr = str(p.get("expression") or "sin(x * 3.0) * 0.25").strip() or "sin(x * 3.0) * 0.25"
        do_vdb = bool(p.get("export_vdb", False))
        do_vdb_seq = bool(p.get("vdb_sequence", False))
        try:
            if action == "smoke_sim":
                if do_vdb_seq:
                    from .studios.sim_cache.ops import apply_fluid_vdb_sequence
                    apply_fluid_vdb_sequence(ctx, {
                        "kind": "fluid_vdb_sequence", "target": None,
                        "parameters": {
                            "sim_mode": preset, "grid_res": gres, "domain_size_m": 2.4, "frames": frames,
                            "frame_start": 1, "buoyancy": buoy, "vorticity": 1.4, "fuel_rate": 1.4,
                            "cooling_rate": 0.25, "emitter_pos": [0.0, 0.0, 0.35], "emitter_radius": 0.4,
                            "domain_name": "Angelo_SmokeFire_Seq", "material_blackbody": True,
                            "output_dir": p.get("output_dir") or pal.resolve_project_output_dir("Exports/SimCache"),
                        },
                    })
                else:
                    vdb_p = (pal.resolve_project_output_dir("Exports/VDB", custom_path=p.get("output_dir", ""), filename="angelo_smoke_fire.vdb")
                             if do_vdb else None)
                    fl.apply_fluid_smoke_fire_sim(ctx, {
                        "kind": "fluid_smoke_fire_sim", "target": None,
                        "parameters": {
                            "sim_mode": preset, "grid_res": gres, "domain_size_m": 2.4, "frames": frames,
                            "buoyancy": buoy, "vorticity": 1.4, "fuel_rate": 1.4, "cooling_rate": 0.25,
                            "emitter_pos": [0.0, 0.0, 0.35], "emitter_radius": 0.4,
                            "domain_name": "Angelo_SmokeFire", "material_blackbody": True,
                            "vdb_export_path": vdb_p,
                        },
                    })
            elif action == "whitewater_sim":
                from .studios.sim_cache.ops import apply_fluid_whitewater_sim
                mesh = card_ctx.scope_active_mesh(self.scope)
                liq_name = mesh.name if (mesh is not None and mesh.get("angelo_sim_domain") == "LIQUID") else "Angelo_Liquid"
                rec = apply_fluid_whitewater_sim(ctx, {
                    "kind": "fluid_whitewater_sim", "target": None,
                    "parameters": {"liquid_object": liq_name, "whitewater_name": f"{liq_name}_Whitewater", "max_particles": pcount},
                })
                if not rec.get("ok"):
                    return (False, "warn", str(rec.get("message") or rpt_(_MSG_ERR, reason="whitewater")), "")
            elif action in {"cache_inspect", "cache_queue_bake", "cache_clear"}:
                from .studios.sim_cache.ops import apply_sim_cache_manage
                op_map = {"cache_inspect": "INSPECT", "cache_queue_bake": "QUEUE_BAKE", "cache_clear": "CLEAR"}
                sim_obj = self._active_sim_object()
                sim_dom = str(sim_obj.get("angelo_sim_domain") or "").upper() if sim_obj is not None else ""
                target_domain = sim_dom if (action == "cache_clear" and sim_dom) else "ALL"
                target_sim = str(sim_obj.name) if (action == "cache_clear" and sim_obj is not None and sim_dom) else ""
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
                fl.apply_fluid_liquid_sim(ctx, {
                    "kind": "fluid_liquid_sim", "target": None,
                    "parameters": {
                        "particle_count": pcount, "frames": frames, "substeps": 2,
                        "rest_density": 1000.0, "viscosity": visc, "smoothing_radius": 0.24,
                        "domain_bounds": [-1.2, -1.2, 0.0, 1.2, 1.2, 2.4],
                        "collider_objects": [], "coupled_rigid_objects": ([mesh.name] if (do_vdb and mesh) else []),
                        "surface_mesh": True, "liquid_name": "Angelo_Liquid",
                    },
                })
            elif action == "particles":
                pf.apply_field_particle_sim(ctx, {
                    "kind": "field_particle_sim", "target": None,
                    "parameters": {
                        "emitter_object": None, "particle_count": pcount, "frames": frames,
                        "lifetime_frames": max(frames * 2, 24), "initial_speed": 1.2, "gravity_z": -9.81,
                        "drag": 0.08, "fields": [], "collider_objects": [],
                        "instance_object": None, "system_name": "Angelo_Particles", "seed": 7,
                    },
                })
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
        except RefusalError as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        return (True, "success", rpt_(_MSG_OK), "")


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
