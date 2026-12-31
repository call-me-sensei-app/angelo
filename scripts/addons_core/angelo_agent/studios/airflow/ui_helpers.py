# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport nozzle gizmo, selection role classification & airflow config merge helpers for v27_physics_ui."""

import json

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from ... import v260_card_ctx as card_ctx

_BODY_NAME_HINTS = ("body", "avatar", "mannequin", "character", "human", "base_mesh", "basemesh")
_NOZZLE_GIZMO_HANDLES = set()


def _is_likely_body_collider(obj, has_other_cloth):
    """Identify avatar/mannequin/collider meshes so multi-physics NEVER turns a selected character into cloth."""
    if obj is None or getattr(obj, "type", "") != "MESH":
        return False
    me = getattr(obj, "data", None)
    if me is not None and any(k in me for k in ("angelo_garment_pattern", "angelo_tailor_v1", "angelo_finished_view_v1")):
        return False
    if any(m.type == "CLOTH" for m in getattr(obj, "modifiers", ())):
        return False
    if any(m.type == "COLLISION" for m in getattr(obj, "modifiers", ())):
        return True
    if has_other_cloth:
        if any(m.type == "ARMATURE" for m in getattr(obj, "modifiers", ())) or getattr(getattr(obj, "parent", None), "type", "") == "ARMATURE":
            return True
        low = str(obj.name).lower()
        if any(h in low for h in _BODY_NAME_HINTS):
            return True
    return False


def _resolve_multiphysics_roles(scope, active_mesh):
    """Classify selected scene objects explicitly into cloth, soft_body, colliders, strands & nozzles."""
    sel = list(card_ctx.scope_selected(scope))
    if active_mesh is not None and active_mesh not in sel:
        sel.insert(0, active_mesh)
    nozzles = [o for o in sel if o is not None and "angelo_airflow_nozzle_v1" in o]
    strands = [o for o in sel if o is not None and o.type in ("CURVE", "CURVES")]
    meshes = [o for o in sel if o is not None and o.type == "MESH" and o not in nozzles]
    sb = [o for o in meshes if any(m.type == "SOFT_BODY" for m in getattr(o, "modifiers", ()))]
    rem = [o for o in meshes if o not in sb]
    has_explicit_cloth = any(
        (getattr(o, "data", None) is not None and any(k in o.data for k in ("angelo_garment_pattern", "angelo_tailor_v1")))
        or any(m.type == "CLOTH" for m in getattr(o, "modifiers", ()))
        for o in rem
    )
    has_multi = (len(rem) > 1) or has_explicit_cloth
    cols = [o for o in rem if _is_likely_body_collider(o, has_multi)]
    cloth = [o for o in rem if o not in cols]
    return {"cloth": cloth, "soft_body": sb, "colliders": cols, "strands": strands, "nozzles": nozzles}


def _build_merged_airflow_cfg(scene, p, *, force_bind_obj=None):
    """Merge UI airflow settings cleanly over any saved scene recipe (preserving custom nozzles & expressions)."""
    from .ops import resolve_scene_airflow_config
    from .spec import AIRFLOW_RECIPE_PROP, build_curve_recipe_binding
    patch = {
        "enabled": True, "preset": str(p.get("airflow_preset") or "HAIR_DRYER"),
        "flow_view_mode": str(p.get("flow_view_mode") or "STREAMLINES"),
        "slice_axis": str(p.get("flow_slice_axis") or "Y"),
        "slice_fraction": float(p.get("flow_slice_frac", 0.5) or 0.5),
    }
    cfg = dict(resolve_scene_airflow_config(scene, patch))
    if scene is not None:
        disconnected_objs, rblob_no_def = set(), False
        try:
            if AIRFLOW_RECIPE_PROP in scene:
                rblob = json.loads(str(scene[AIRFLOW_RECIPE_PROP]))
                if isinstance(rblob, dict):
                    disconnected_objs.update(str(x) for x in (rblob.get("disconnected_nozzle_objects") or ()) if x)
                    if isinstance(rblob.get("airflow"), dict):
                        rblob_no_def = bool(rblob["airflow"].get("_no_default_nozzle", False))
            from ..sim_pipeline.ir import read_scene_pipeline_ir
            pir = read_scene_pipeline_ir(scene)
            if isinstance(pir, dict):
                linked_nz = {str(l.get("from_node") or "") for l in (pir.get("links") or ()) if l.get("to_socket") == "nozzles"}
                for nd in (pir.get("nodes") or ()):
                    if isinstance(nd, dict) and nd.get("type") == "AIR_NOZZLE" and (str(nd.get("id") or "") not in linked_nz or nd.get("muted")):
                        onm = str((nd.get("params") or {}).get("object") or "").strip()
                        if onm:
                            disconnected_objs.add(onm)
        except Exception:
            pass
        had_no_default = bool(cfg.get("_no_default_nozzle", False)) or rblob_no_def
        if force_bind_obj:
            disconnected_objs.discard(str(force_bind_obj))
            cfg.pop("_no_default_nozzle", None)
        existing_nz = [
            nz for nz in (cfg.get("nozzles") or ())
            if not (isinstance(nz, dict) and nz.get("object") and str(nz.get("object")) in disconnected_objs)
        ]
        if not had_no_default or force_bind_obj:
            bound_objs = {str(nz.get("object") or "") for nz in existing_nz if isinstance(nz, dict) and nz.get("object")}
            skipped_free = []
            for obj in getattr(scene, "objects", ()):
                if "angelo_airflow_nozzle_v1" not in obj or obj.name in bound_objs or obj.name in disconnected_objs:
                    continue
                if had_no_default and obj.name != force_bind_obj:
                    skipped_free.append(obj.name)
                    continue
                existing_nz.append({
                    "id": f"ui_{obj.name}"[:48], "shape": "CONE", "object": obj.name,
                    "velocity_mps": [0.0, 0.0, 12.0], "velocity_space": "LOCAL",
                    "radius_m": float(obj.get("angelo_nozzle_radius_m", 0.22)),
                    "length_m": 0.55, "spread_rad": 0.22, "strength": 0.90,
                })
                bound_objs.add(obj.name)
            if skipped_free:
                cfg["_persist_disconnected_nozzles"] = skipped_free
        cfg["nozzles"] = existing_nz
    curve_p = str(p.get("airflow_curve_preset") or "STEADY").upper()
    if curve_p != "STEADY":
        binding = build_curve_recipe_binding(curve_p, parameter="nozzle_strength")
        if binding:
            cfg["recipes"] = [r for r in (cfg.get("recipes") or ()) if not (isinstance(r, dict) and r.get("output_node") == "timing_curve")] + [binding]
    return cfg


def _draw_nozzle_gizmos():
    """Lightweight wireframe cone/arrow draw overlay for placed Angelo_AirNozzle objects (local +Z jet axis)."""
    if bpy is None:
        return
    try:
        import math, gpu
        from gpu_extras.batch import batch_for_shader
        from mathutils import Vector
        sc = getattr(bpy.context, "scene", None)
        if sc is None:
            return
        pts = []
        for obj in sc.objects:
            if "angelo_airflow_nozzle_v1" not in obj:
                continue
            mw = obj.matrix_world
            o = mw.translation
            fwd = (mw.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
            up = (mw.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
            rt = fwd.cross(up).normalized()
            tip = o + fwd * 0.65
            pts.extend((tuple(o), tuple(tip)))
            r = float(obj.get("angelo_nozzle_radius_m", 0.18))
            ring = [o + fwd * 0.35 + (rt * math.cos(a) + up * math.sin(a)) * r for a in (i * math.tau / 12.0 for i in range(12))]
            for i in range(12):
                pts.extend((tuple(ring[i]), tuple(ring[(i + 1) % 12])))
                if i % 3 == 0:
                    pts.extend((tuple(o), tuple(ring[i])))
        if not pts:
            return
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        batch = batch_for_shader(sh, "LINES", {"pos": pts})
        sh.bind()
        sh.uniform_float("color", (0.20, 0.78, 0.98, 0.85))
        batch.draw(sh)
    except Exception:
        pass


def _ensure_nozzle_gizmo():
    if bpy is None or _NOZZLE_GIZMO_HANDLES or bpy.app.background:
        return
    try:
        h = bpy.types.SpaceView3D.draw_handler_add(_draw_nozzle_gizmos, (), "WINDOW", "POST_VIEW")
        _NOZZLE_GIZMO_HANDLES.add(h)
    except Exception:
        pass


def remove_nozzle_gizmos():
    if bpy is not None:
        for h in list(_NOZZLE_GIZMO_HANDLES):
            try:
                bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
            except Exception:
                pass
    _NOZZLE_GIZMO_HANDLES.clear()
