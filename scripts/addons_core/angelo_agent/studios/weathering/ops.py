# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 dispatch for ``weathering_ops`` (masks, reversible shader, scatter-around, growth, shell decay, bake, freeze, remove, recipe)."""

from __future__ import annotations

import difflib
import json
import math
from pathlib import Path
import tempfile
import time

from .._shared.validation import make_error_receipt, make_measured_receipt, validate_allowed_keys
from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path
from .decay_nodes import build_shell_decay_group
from .masks_nodes import build_weathering_masks_group, verify_masks_tree_topology_safe
from .presets import PRESET_SPECS, resolve_preset_knobs
from .props import ensure_registered as ensure_weathering_props
from .scratches_shader import (
    SCRATCH_META_PROP,
    SCRATCH_SPLICE_PROP,
    apply_scratches_to_object,
    inspect_object_scratches,
    remove_scratches_from_object,
)
from .shader_group import _find_principled, remove_weathering_shader, splice_weathering_shader
from .spec import (
    DECAY_MODIFIER_NAME,
    MASK_ATTR_NAMES,
    MASKS_MODIFIER_NAME,
    OBJECT_META_PROP,
    REST_ATTR_NAME,
    SHADER_SPLICE_PROP,
    WEATHERING_SCHEMA,
    detect_dependency_cycle,
    validate_weathering_params,
)

_ALLOWED_KEYS = frozenset(WEATHERING_SCHEMA["properties"].keys())
_DEFORMER_TYPES = frozenset({
    "ARMATURE", "LATTICE", "MESH_DEFORM", "SURFACE_DEFORM", "HOOK", "CURVE",
    "CAST", "WAVE", "SIMPLE_DEFORM", "LAPLACIANDEFORM", "WARP",
    "MESH_CACHE", "MESH_SEQUENCE_CACHE",
})
_ATTR_DROPPING_MODS = frozenset({"REMESH", "SKIN", "BOOLEAN"})


def _is_linked(id_block) -> bool:
    if id_block is None:
        return False
    if getattr(id_block, "library", None) is not None:
        return True
    if getattr(id_block, "override_library", None) is not None:
        return True
    return False


def _nearest_mesh_names(query: str, limit: int = 3) -> list[str]:
    import bpy

    names = sorted(o.name for o in bpy.data.objects if o.type == "MESH")
    if not names:
        return []
    if not query:
        return names[:limit]
    matches = difflib.get_close_matches(str(query), names, n=limit, cutoff=0.35)
    if not matches:
        q = str(query).lower()
        matches = [n for n in names if q in n.lower()][:limit]
    return matches or names[:limit]


def _weather_error(
    code: str,
    message: str,
    *,
    field: str = "",
    state: str = "unchanged",
    suggested_call: dict | None = None,
    nearest_matches=(),
    retryable: bool = False,
):
    return make_error_receipt(
        "weathering_ops",
        code,
        message,
        state=state,
        field=field,
        retryable=retryable,
        suggested_call=suggested_call,
        nearest_matches=nearest_matches,
    )


def _resolve_targets(context, p):
    import bpy

    names = [str(n) for n in (p.get("target_objects") or ()) if n]
    if names:
        missing = []
        wrong_type = []
        objs = []
        for n in names:
            o = bpy.data.objects.get(n)
            if o is None:
                missing.append(n)
            elif o.type != "MESH":
                wrong_type.append(f"{n} ({o.type})")
            else:
                objs.append(o)
        if missing:
            return [], (
                "WT_NO_TARGET",
                f"WT_NO_TARGET: target mesh(es) not found: {missing}",
                "target_objects",
                _nearest_mesh_names(missing[0]),
            )
        if wrong_type:
            return [], (
                "WT_NO_TARGET",
                f"WT_NO_TARGET: target object(s) are not MESH: {wrong_type}",
                "target_objects",
                _nearest_mesh_names(names[0]),
            )
        return objs, None
    act = getattr(context, "active_object", None)
    if act is not None and act.type == "MESH" and not getattr(getattr(act, "angelo_decal", None), "is_decal", False):
        return [act], None
    sel = [
        o for o in (getattr(context, "selected_objects", ()) or ())
        if o.type == "MESH" and not getattr(getattr(o, "angelo_decal", None), "is_decal", False)
    ]
    if not sel:
        return [], (
            "WT_NO_TARGET",
            "WT_NO_TARGET: No editable mesh target found",
            "target_objects",
            _nearest_mesh_names(""),
        )
    return sel, None


def _resolve_ground_and_contacts(p, targets):
    import bpy

    ground_obj = None
    g_raw = str(p.get("ground_object") or "").strip()
    if g_raw:
        g_obj = bpy.data.objects.get(g_raw)
        if g_obj is None or g_obj.type != "MESH":
            return None, [], (
                "WT_NO_TARGET",
                f"WT_NO_TARGET: ground_object '{g_raw}' not found or is not a MESH",
                "ground_object",
                _nearest_mesh_names(g_raw),
            )
        ground_obj = g_obj

    target_set = {o.name for o in targets}
    out = []
    for raw_name in (p.get("contact_objects") or ()):
        name = str(raw_name).strip()
        if not name:
            continue
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            return None, [], (
                "WT_NO_TARGET",
                f"WT_NO_TARGET: contact_object '{name}' not found or is not a MESH",
                "contact_objects",
                _nearest_mesh_names(name),
            )
        if obj.name in target_set:
            continue
        if getattr(getattr(obj, "angelo_decal", None), "is_decal", False):
            continue
        if obj.name.startswith("Angelo_WeatherScatter_"):
            continue
        out.append(obj)
    return ground_obj, out, None


def _host_diagonal_and_median_edge(obj) -> tuple[float, float]:
    import numpy as np

    mesh = obj.data
    if not mesh or not len(mesh.vertices):
        return 1.0, 0.1
    mw = np.array(obj.matrix_world, dtype=np.float64)
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    pts = co.reshape(-1, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
    diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
    n_edges = len(mesh.edges)
    if n_edges:
        ev = np.empty(n_edges * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ev)
        ev = ev.reshape(-1, 2)
        if n_edges > 8192:
            ev = ev[::max(1, n_edges // 8192)]
        elens = np.linalg.norm(pts[ev[:, 1]] - pts[ev[:, 0]], axis=1)
        med = float(np.median(elens))
    else:
        med = diag
    return max(diag, 1e-4), max(med, 1e-6)


def _is_topology_locked(obj) -> tuple[bool, str]:
    import bpy

    if getattr(obj.data, "shape_keys", None) and len(obj.data.shape_keys.key_blocks) > 0:
        return True, "shape_keys"
    if any(m.type == "MULTIRES" for m in obj.modifiers):
        return True, "multires"
    for other in bpy.data.objects:
        dec = getattr(other, "angelo_decal", None)
        if dec is not None and dec.is_decal and dec.host == obj:
            return True, "bound_decals"
    return False, ""


def _existing_contact_edges() -> dict[str, set[str]]:
    import bpy

    edges: dict[str, set[str]] = {}
    for o in bpy.data.objects:
        raw = o.get(OBJECT_META_PROP)
        if isinstance(raw, str):
            try:
                meta = json.loads(raw)
                c = set(meta.get("contact_objects") or ())
                if meta.get("ground_object"):
                    c.add(str(meta["ground_object"]))
                if c:
                    edges[o.name] = c
            except Exception:
                pass
    return edges


def _check_cycles(targets, ground_obj, contact_objs):
    edges = _existing_contact_edges()
    new_deps = {c.name for c in contact_objs}
    if ground_obj is not None:
        new_deps.add(ground_obj.name)
    for t in targets:
        edges[t.name] = set(new_deps)
    return detect_dependency_cycle(edges)


_MAX_SUBDIV_POLYS = 200_000


def _opt_float(p: dict, key: str, default: float) -> float:
    val = p.get(key)
    return float(default if val is None else val)


def _safe_remove_id(coll, block, **kw) -> None:
    """Remove ``block`` from ``coll``; under native commit scope unlink objects and leave zero-user orphans safely."""
    if block is None:
        return
    if kw.get("do_unlink") and hasattr(block, "users_collection"):
        for col in list(block.users_collection):
            try:
                col.objects.unlink(block)
            except Exception:
                pass
    try:
        coll.remove(block, **kw)
    except RuntimeError:
        pass


def _place_modifier_for_evaluate(obj, mod_name: str, evaluate: str, *, before_masks: bool = False):
    """Order ``mod_name`` appropriately (before deformers in AUTO/REST, and before BOTH masks & deformers for Shell Decay)."""
    import bpy

    mods = list(obj.modifiers)
    idx = next((i for i, m in enumerate(mods) if m.name == mod_name), -1)
    if idx < 0:
        return
    desired = idx
    first_def = next((i for i, m in enumerate(mods) if m.type in _DEFORMER_TYPES), -1)
    if before_masks:
        m_idx = next((i for i, m in enumerate(mods) if m.name == MASKS_MODIFIER_NAME), -1)
        candidates = [c for c in (m_idx, first_def) if c >= 0]
        if candidates:
            desired = min(desired, min(candidates))
    elif evaluate in {"AUTO", "REST"}:
        if first_def >= 0 and idx > first_def:
            desired = first_def
    if desired != idx:
        try:
            with bpy.context.temp_override(object=obj, active_object=obj):
                bpy.ops.object.modifier_move_to_index(modifier=mod_name, index=desired)
        except Exception:
            pass


def _read_mask_stats(obj, depsgraph) -> dict:
    import numpy as np

    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    stats = {}
    try:
        nverts = len(mesh.vertices)
        for aname in MASK_ATTR_NAMES:
            attr = mesh.attributes.get(aname)
            if attr is None or attr.data_type != "FLOAT" or attr.domain != "POINT" or nverts == 0:
                continue
            vals = np.empty(nverts, dtype=np.float32)
            attr.data.foreach_get("value", vals)
            stats[aname] = {
                "min": round(float(vals.min()), 4),
                "mean": round(float(vals.mean()), 4),
                "max": round(float(vals.max()), 4),
            }
    finally:
        ev.to_mesh_clear()
    return stats


def _load_meta(obj) -> dict:
    raw = obj.get(OBJECT_META_PROP)
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            pass
    return {}


def _save_meta(obj, meta: dict):
    obj[OBJECT_META_PROP] = json.dumps(meta, sort_keys=True)


def _apply_masks_to_object(obj, p, ground_obj, contact_objs, preset_spec):
    import bpy

    diag, med_edge = _host_diagonal_and_median_edge(obj)
    contact_r = _opt_float(p, "contact_radius_m", preset_spec["masks"]["contact_radius_m"])
    ground_h = _opt_float(p, "ground_height_m", preset_spec["masks"]["ground_height_m"])
    drip_l = _opt_float(p, "drip_length_m", preset_spec["masks"]["drip_length_m"])
    slope_deg = _opt_float(p, "slope_up_deg", preset_spec["masks"]["slope_up_deg"])
    crevice_rays = int(p.get("crevice_rays", 8))
    seed = int(p.get("seed", 7))
    detail_mode = str(p.get("mask_detail") or "AUTO").upper()
    req_subdiv = int(p.get("mask_subdiv_levels", 2))
    topo_locked, lock_reason = _is_topology_locked(obj)

    poly_count = max(1, len(obj.data.polygons))
    lowpoly = med_edge > max(contact_r * 0.55, 0.12) and poly_count < 256
    subdiv_levels = 0
    lowpoly_warning = False
    if detail_mode == "SUBDIVIDE":
        if topo_locked:
            return None, f"WT_TOPOLOGY_LOCKED: cannot subdivide {obj.name} ({lock_reason})"
        subdiv_levels = max(1, min(req_subdiv, 3))
    elif detail_mode == "AUTO" and lowpoly:
        if not topo_locked:
            subdiv_levels = max(1, min(req_subdiv, 2))
        else:
            lowpoly_warning = True
    elif detail_mode == "VERTEX" and lowpoly:
        lowpoly_warning = True
    # Guard face budget so SUBDIVIDE never explodes dense meshes (V-4).
    while subdiv_levels > 0 and poly_count * (4 ** subdiv_levels) > _MAX_SUBDIV_POLYS:
        subdiv_levels -= 1

    # Remove old modifier node group cleanly if replacing.
    mod = obj.modifiers.get(MASKS_MODIFIER_NAME)
    old_group = mod.node_group if (mod is not None and mod.type == "NODES") else None
    gname = f"Angelo_WeatherMasks_{obj.name}"
    ng = build_weathering_masks_group(
        group_name=gname,
        ground_obj=ground_obj,
        contact_objs=contact_objs,
        ground_height_m=ground_h,
        contact_radius_m=contact_r,
        crevice_rays=crevice_rays,
        slope_up_deg=slope_deg,
        drip_length_m=drip_l,
        diag_m=diag,
        subdiv_levels=subdiv_levels,
        seed=seed,
    )
    if mod is None:
        mod = obj.modifiers.new(MASKS_MODIFIER_NAME, "NODES")
    mod.node_group = ng
    if old_group is not None and old_group != ng and old_group.users == 0:
        _safe_remove_id(bpy.data.node_groups, old_group)

    _place_modifier_for_evaluate(obj, MASKS_MODIFIER_NAME, str(p.get("evaluate") or "AUTO").upper())
    topo_safe, bad_nodes = verify_masks_tree_topology_safe(ng)

    meta = _load_meta(obj)
    meta.update({
        "preset": str(p.get("preset") or "RUSTED_CORRUGATED").upper(),
        "ground_object": ground_obj.name if ground_obj is not None else None,
        "contact_objects": [c.name for c in contact_objs],
        "subdiv_levels": subdiv_levels,
        "masks_modifier": MASKS_MODIFIER_NAME,
    })
    _save_meta(obj, meta)
    return {
        "object": obj.name,
        "modifier": mod.name,
        "node_group": ng.name,
        "subdiv_levels": subdiv_levels,
        "topology_safe": topo_safe and subdiv_levels == 0,
        "bad_nodes": bad_nodes,
        "lowpoly_warning": lowpoly_warning,
    }, None


def _prevalidate_shader_targets(targets) -> tuple[str, str] | None:
    """Validate every target material slot before mutating any knobs or splicing any material."""
    for obj in targets:
        for sl in obj.material_slots:
            mat = sl.material
            if mat is None:
                continue
            if _is_linked(mat):
                return "WT_LINKED_DATA", f"WT_LINKED_DATA: material '{mat.name}' on '{obj.name}' is library-linked"
            if not getattr(mat, "use_nodes", False) or mat.node_tree is None or _find_principled(mat.node_tree) is None:
                return "WT_NO_PRINCIPLED", f"WT_NO_PRINCIPLED: material '{mat.name}' on '{obj.name}' has no Principled BSDF"
    return None


def _apply_shader_to_object(obj, knobs: dict[str, float], preset_name: str, *,
                            single_user: bool = False, enable_alpha: bool = False):
    import bpy

    err_check = _prevalidate_shader_targets([obj])
    if err_check is not None:
        return None, err_check[1]

    ensure_weathering_props()
    meta = _load_meta(obj)
    replaced_slots = dict(meta.get("replaced_slots") or {})
    added_slot = bool(meta.get("added_slot", False))
    created_mats = list(meta.get("created_materials") or ())

    if not obj.material_slots or all(sl.material is None for sl in obj.material_slots):
        # Create a clean default Principled material so weathering works out of the box on untextured meshes.
        mat = bpy.data.materials.new(f"Angelo_WeatherBase_{obj.name}")
        mat.use_nodes = True
        if len(obj.data.materials) == 0:
            obj.data.materials.append(mat)
            added_slot = True
        else:
            replaced_slots.setdefault("0", None)
            obj.material_slots[0].material = mat
        if mat.name not in created_mats:
            created_mats.append(mat.name)

    spliced = []
    shared_notes = []
    for slot_idx, sl in enumerate(obj.material_slots):
        mat = sl.material
        if mat is None:
            continue
        if single_user and mat.users > 1:
            replaced_slots.setdefault(str(slot_idx), mat.name)
            mat = mat.copy()
            sl.material = mat
            if mat.name not in created_mats:
                created_mats.append(mat.name)
        elif mat.users > 1:
            shared_notes.append({"material": mat.name, "users": int(mat.users)})
        ok, detail = splice_weathering_shader(mat, enable_alpha_cutout=enable_alpha)
        if not ok:
            return None, f"{detail}: material '{mat.name}' on '{obj.name}'"
        spliced.append({"material": mat.name, "status": detail})

    w = obj.angelo_weathering
    w.preset = preset_name
    for k, v in knobs.items():
        if hasattr(w, k):
            setattr(w, k, float(v))

    meta["replaced_slots"] = replaced_slots
    meta["added_slot"] = added_slot
    meta["spliced_materials"] = sorted({s["material"] for s in spliced})
    meta["created_materials"] = created_mats
    _save_meta(obj, meta)
    return {"object": obj.name, "spliced": spliced, "shared_materials": shared_notes, "knobs": knobs}, None


def _apply_shell_decay_to_object(obj, p, preset_spec, *, use_preset_erosion: bool = False):
    import bpy

    default_dent = preset_spec["shell"]["dent_depth_m"]
    if not use_preset_erosion and default_dent <= 0.0:
        default_dent = 0.008
    dent_depth = _opt_float(p, "dent_depth_m", default_dent)
    dent_scale = float(p.get("dent_scale", 2.5))
    explicit_erosion = p.get("erosion") is not None
    default_erosion = preset_spec["shell"]["erosion"] if use_preset_erosion else 0.0
    erosion = _opt_float(p, "erosion", default_erosion)
    cut_holes = bool(p.get("cut_holes", False))
    seed = int(p.get("seed", 7))

    if cut_holes:
        locked, reason = _is_topology_locked(obj)
        if locked:
            return None, f"WT_TOPOLOGY_LOCKED: cannot cut_holes on '{obj.name}' ({reason})"

    mod = obj.modifiers.get(DECAY_MODIFIER_NAME)
    old_group = mod.node_group if (mod is not None and mod.type == "NODES") else None
    ng = build_shell_decay_group(
        group_name=f"Angelo_ShellDecay_{obj.name}",
        dent_depth_m=dent_depth,
        dent_scale=dent_scale,
        erosion=erosion,
        cut_holes=cut_holes,
        seed=seed,
    )
    if mod is None:
        mod = obj.modifiers.new(DECAY_MODIFIER_NAME, "NODES")
    mod.node_group = ng
    if old_group is not None and old_group != ng and old_group.users == 0:
        _safe_remove_id(bpy.data.node_groups, old_group)

    _place_modifier_for_evaluate(obj, DECAY_MODIFIER_NAME, "AUTO", before_masks=True)

    ensure_weathering_props()
    if explicit_erosion or use_preset_erosion:
        obj.angelo_weathering.erosion = max(0.0, min(1.0, erosion))
    if erosion > 1e-4:
        for sl in obj.material_slots:
            if sl.material is not None and SHADER_SPLICE_PROP in sl.material and hasattr(sl.material, "surface_render_method"):
                sl.material.surface_render_method = "DITHERED"

    meta = _load_meta(obj)
    meta["decay_modifier"] = DECAY_MODIFIER_NAME
    meta["dent_depth_m"] = float(dent_depth)
    _save_meta(obj, meta)
    return {
        "object": obj.name,
        "modifier": mod.name,
        "dent_depth_m": dent_depth,
        "erosion": erosion,
        "cut_holes": cut_holes,
    }, None


def _helper_referenced_elsewhere(helper_name: str, exclude_names: set[str]) -> bool:
    import bpy

    for other in bpy.data.objects:
        if other.name in exclude_names or OBJECT_META_PROP not in other:
            continue
        om = _load_meta(other)
        for key in ("scatter_objects", "growth_objects"):
            if helper_name in (om.get(key) or ()):
                return True
    return False


def _run_scatter_around(context, targets, p, ground_obj):
    import bpy
    from ... import scatter_spec, scatter_system

    assets = [str(a) for a in (p.get("scatter_assets") or ()) if a]
    if not assets:
        return None, "WT_NO_SCATTER_ASSETS: supply scatter_assets object names"
    asset_objs = [bpy.data.objects.get(a) for a in assets]
    missing = [a for a, o in zip(assets, asset_objs) if o is None]
    if missing:
        return None, f"WT_NO_SCATTER_ASSETS: missing scatter asset(s): {missing}"

    scatter_on = str(p.get("scatter_on") or "GROUND").upper()
    density = max(0.05, min(100.0, _opt_float(p, "scatter_density", 4.0)))
    contact_r = max(0.05, _opt_float(p, "contact_radius_m", 0.5))
    seed = max(0, int(p.get("seed", 7)))

    # Clean up prior weathering scatter helpers owned exclusively by these targets (no .001/.002 accumulation).
    target_names = {t.name for t in targets}
    for t in targets:
        t_meta = _load_meta(t)
        old_sc = list(t_meta.get("scatter_objects") or ())
        if old_sc:
            for sname in old_sc:
                if not _helper_referenced_elsewhere(str(sname), target_names):
                    sobj = bpy.data.objects.get(str(sname))
                    if sobj is not None:
                        _safe_remove_id(bpy.data.objects, sobj, do_unlink=True)
            t_meta["scatter_objects"] = []
            _save_meta(t, t_meta)

    created = []
    if scatter_on == "GROUND":
        surface = ground_obj
        if surface is None:
            return None, "WT_NO_TARGET: scatter_on='GROUND' requires ground_object"
        layer = scatter_spec.check_layer({
            "name": "Weathering Debris",
            "assets": [{"object_name": a, "weight": 1.0} for a in assets],
            "density": density,
            "spacing": 0.9,
            "transform": {"scale": [0.75, 1.35], "align": 0.75, "yaw": True, "tilt": 12.0},
            "seed": seed,
            "rules": {
                "distance": {
                    "objects": [t.name for t in targets],
                    "near": contact_r * 1.5,
                    "falloff": contact_r * 0.6,
                },
                "noise": {"scale": 1.8, "amount": 0.65},
            },
        })
        sys_name = f"Angelo_WeatherScatter_{targets[0].name}"
        sys_obj, _radii = scatter_system.create(context, surface, [layer], [asset_objs], name=sys_name)
        scatter_system.set_inputs(sys_obj, {"Seed": seed})
        created.append(sys_obj.name)
        # Record shared ground scatter helper on ALL targets so removing one never orphans or prematurely deletes it.
        for t in targets:
            meta = _load_meta(t)
            meta.setdefault("scatter_objects", [])
            if sys_obj.name not in meta["scatter_objects"]:
                meta["scatter_objects"].append(sys_obj.name)
            _save_meta(t, meta)
    else:
        for t in targets:
            layer = scatter_spec.check_layer({
                "name": "Host Moss & Debris",
                "assets": [{"object_name": a, "weight": 1.0} for a in assets],
                "density": density,
                "spacing": 0.9,
                "transform": {"scale": [0.7, 1.3], "align": 0.85, "yaw": True, "tilt": 15.0},
                "seed": seed,
                "rules": {
                    "mask": {"name": "angelo_w_crevice", "invert": False},
                    "noise": {"scale": 2.2, "amount": 0.55},
                },
            })
            sys_name = f"Angelo_WeatherScatter_{t.name}"
            sys_obj, _radii = scatter_system.create(context, t, [layer], [asset_objs], name=sys_name)
            scatter_system.set_inputs(sys_obj, {"Seed": seed})
            created.append(sys_obj.name)
            meta = _load_meta(t)
            meta.setdefault("scatter_objects", [])
            if sys_obj.name not in meta["scatter_objects"]:
                meta["scatter_objects"].append(sys_obj.name)
            _save_meta(t, meta)

    return {"scatter_objects": created, "scatter_on": scatter_on, "density": density}, None


def _run_grow_around(context, targets, p):
    from ..botanical_growth.ops import apply_botanical_growth_ops

    gmode = str(p.get("growth_mode") or "IVY").upper()
    if gmode == "NONE":
        return {"growth_objects": []}, None
    seed = int(p.get("seed", 7))
    created = []
    for idx, t in enumerate(targets):
        gname = f"Angelo_WeatherGrowth_{t.name}"
        rec = apply_botanical_growth_ops(context, {
            "kind": "botanical_growth_ops",
            "target": None,
            "parameters": {
                "operation": "GROW",
                "host_object": t.name,
                "growth_name": gname,
                "mode": gmode,
                "seed_mask": "angelo_w_ground",
                "seed_mask_threshold": 0.25,
                "strand_count": 4,
                "steps": 36,
                "seed": seed + idx,
            },
        })
        if not rec.get("ok"):
            return None, str(rec.get("message") or rec.get("error") or "GROW_AROUND failed")
        created.append(gname)
        meta = _load_meta(t)
        meta.setdefault("growth_objects", [])
        if gname not in meta["growth_objects"]:
            meta["growth_objects"].append(gname)
        _save_meta(t, meta)
    return {"growth_objects": created, "growth_mode": gmode}, None


def _freeze_masks_to_mesh(obj, depsgraph):
    """Copy evaluated ``angelo_w_*`` attributes into base mesh data and remove live GN mask modifier."""
    import bpy
    import numpy as np

    mod = obj.modifiers.get(MASKS_MODIFIER_NAME)
    if mod is None:
        return None, f"WT_NOT_APPLIED: '{obj.name}' has no {MASKS_MODIFIER_NAME} modifier"
    # Temporarily mute modifiers AFTER Masks (e.g. Solidify/Bevel) so topology-mutating downstream modifiers
    # do not block freezing vertex-domain masks onto the base mesh (W8).
    mods = list(obj.modifiers)
    m_idx = next((i for i, m in enumerate(mods) if m == mod), -1)
    muted = []
    if m_idx >= 0:
        for m in mods[m_idx + 1:]:
            if m.show_viewport:
                m.show_viewport = False
                muted.append(m)
    try:
        if muted:
            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(depsgraph)
        emesh = ev.to_mesh()
        written = []
        try:
            if len(emesh.vertices) != len(obj.data.vertices):
                return None, (
                    f"WT_TOPOLOGY_LOCKED: evaluated vertex count ({len(emesh.vertices)}) differs from base "
                    f"({len(obj.data.vertices)}) on '{obj.name}' — use BAKE or disable mask subdivision before FREEZE"
                )
            for aname in (*MASK_ATTR_NAMES, REST_ATTR_NAME):
                src = emesh.attributes.get(aname)
                if src is None or src.domain != "POINT":
                    continue
                dst = obj.data.attributes.get(aname)
                if dst is not None and (dst.data_type != src.data_type or dst.domain != "POINT"):
                    obj.data.attributes.remove(dst)
                    dst = None
                if dst is None:
                    dst = obj.data.attributes.new(aname, src.data_type, "POINT")
                if src.data_type == "FLOAT":
                    buf = np.empty(len(emesh.vertices), dtype=np.float32)
                    src.data.foreach_get("value", buf)
                    dst.data.foreach_set("value", buf)
                elif src.data_type == "FLOAT_VECTOR":
                    buf = np.empty(len(emesh.vertices) * 3, dtype=np.float32)
                    src.data.foreach_get("vector", buf)
                    dst.data.foreach_set("vector", buf)
                written.append(aname)
        finally:
            ev.to_mesh_clear()
    finally:
        for m in muted:
            m.show_viewport = True
        if muted:
            bpy.context.view_layer.update()

    old_ng = mod.node_group
    obj.modifiers.remove(mod)
    if old_ng is not None and old_ng.users == 0:
        _safe_remove_id(bpy.data.node_groups, old_ng)
    meta = _load_meta(obj)
    meta["frozen"] = True
    meta["contact_objects"] = []
    meta["ground_object"] = None
    _save_meta(obj, meta)
    obj.data.update()
    return {"object": obj.name, "frozen_attributes": written}, None


def _bake_weathering_atlas(obj, depsgraph, res: int, out_dir: Path):
    """Bake 4-channel weathering mask atlas (R=contact/ground, G=crevice, B=edge_wear, A=drip) into UV space."""
    import bpy
    import numpy as np

    mesh = obj.data
    if not mesh.uv_layers:
        return None, f"WT_NOT_APPLIED: '{obj.name}' needs a UV map to bake a mask atlas"

    ev = obj.evaluated_get(depsgraph)
    emesh = ev.to_mesh()
    try:
        emesh.calc_loop_triangles()
        uv_layer = emesh.uv_layers.active
        if uv_layer is None or not len(emesh.loop_triangles):
            return None, f"WT_NOT_APPLIED: '{obj.name}' has no evaluated UV triangles"

        nverts = len(emesh.vertices)
        def _read_f(name):
            a = emesh.attributes.get(name)
            if a is None or a.data_type != "FLOAT" or a.domain != "POINT":
                return np.zeros(nverts, dtype=np.float32)
            arr = np.empty(nverts, dtype=np.float32)
            a.data.foreach_get("value", arr)
            return np.clip(arr, 0.0, 1.0)

        r_v = np.maximum(_read_f("angelo_w_ground"), _read_f("angelo_w_proximity"))
        g_v = _read_f("angelo_w_crevice")
        b_v = _read_f("angelo_w_edge_wear")
        a_v = _read_f("angelo_w_drip")
        rgba_v = np.stack((r_v, g_v, b_v, a_v), axis=1)

        ntri = len(emesh.loop_triangles)
        tri_v = np.empty(ntri * 3, dtype=np.int32)
        tri_l = np.empty(ntri * 3, dtype=np.int32)
        emesh.loop_triangles.foreach_get("vertices", tri_v)
        emesh.loop_triangles.foreach_get("loops", tri_l)
        tri_v = tri_v.reshape(-1, 3)
        tri_l = tri_l.reshape(-1, 3)

        uvs = np.empty(len(emesh.loops) * 2, dtype=np.float32)
        uv_layer.data.foreach_get("uv", uvs)
        uvs = uvs.reshape(-1, 2)
        tri_uv = uvs[tri_l]  # (T, 3, 2)
        tri_col = rgba_v[tri_v]  # (T, 3, 4)
    finally:
        ev.to_mesh_clear()

    # Fast pure-NumPy barycentric triangle rasterizer (cross-platform, zero Cycles overhead!).
    img_buf = np.zeros((res, res, 4), dtype=np.float32)
    covered = np.zeros((res, res), dtype=bool)
    for ti in range(len(tri_uv)):
        p = tri_uv[ti] * (res - 1)
        xmin = max(0, int(math.floor(float(p[:, 0].min()))))
        xmax = min(res - 1, int(math.ceil(float(p[:, 0].max()))))
        ymin = max(0, int(math.floor(float(p[:, 1].min()))))
        ymax = min(res - 1, int(math.ceil(float(p[:, 1].max()))))
        if xmax < xmin or ymax < ymin:
            continue
        x0, y0 = float(p[0, 0]), float(p[0, 1])
        x1, y1 = float(p[1, 0]), float(p[1, 1])
        x2, y2 = float(p[2, 0]), float(p[2, 1])
        denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denom) < 1e-12:
            continue
        xs = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :]
        ys = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None]
        w0 = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) / denom
        w1 = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue
        c = tri_col[ti]
        w0_in = w0[inside]
        w1_in = w1[inside]
        w2_in = w2[inside]
        vals = (
            w0_in[:, None] * c[0]
            + w1_in[:, None] * c[1]
            + w2_in[:, None] * c[2]
        )
        sub_buf = img_buf[ymin:ymax + 1, xmin:xmax + 1]
        sub_cov = covered[ymin:ymax + 1, xmin:xmax + 1]
        sub_buf[inside] = np.clip(vals, 0.0, 1.0)
        sub_cov[inside] = True

    # 6-pixel iterative 4-neighbor UV seam dilation prevents dark mipmap bleeding across UV island borders.
    dil_cov = covered.copy()
    for _ in range(6):
        if bool(dil_cov.all()) or not bool(dil_cov.any()):
            break
        acc = np.zeros_like(img_buf)
        cnt = np.zeros((res, res), dtype=np.float32)
        acc[1:, :] += img_buf[:-1, :] * dil_cov[:-1, :, None]
        cnt[1:, :] += dil_cov[:-1, :]
        acc[:-1, :] += img_buf[1:, :] * dil_cov[1:, :, None]
        cnt[:-1, :] += dil_cov[1:, :]
        acc[:, 1:] += img_buf[:, :-1] * dil_cov[:, :-1, None]
        cnt[:, 1:] += dil_cov[:, :-1]
        acc[:, :-1] += img_buf[:, 1:] * dil_cov[:, 1:, None]
        cnt[:, :-1] += dil_cov[:, 1:]
        fill = (~dil_cov) & (cnt > 0.0)
        if not np.any(fill):
            break
        img_buf[fill] = acc[fill] / cnt[fill, None]
        dil_cov[fill] = True

    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in obj.name)
    out_path = out_dir / f"{safe_name}_weather_mask_{res}.png"
    img_name = f"Angelo_WeatherMask_{obj.name}"
    img = bpy.data.images.get(img_name)
    if img is not None:
        # Reuse existing image in-place so Shader Image Texture nodes stay linked (W7).
        if img.size[0] != res or img.size[1] != res:
            img.scale(res, res)
    else:
        img = bpy.data.images.new(img_name, width=res, height=res, alpha=True)
    img.colorspace_settings.name = "Non-Color"
    if hasattr(img, "alpha_mode"):
        img.alpha_mode = "STRAIGHT"
    img.pixels.foreach_set(img_buf.ravel())
    img.filepath_raw = str(out_path)
    img.file_format = "PNG"
    img.save()
    file_bytes = out_path.stat().st_size if out_path.exists() else 0
    return {
        "object": obj.name,
        "mode": "MASK_ATLAS",
        "image": img.name,
        "path": str(out_path),
        "resolution": res,
        "bytes": int(file_bytes),
        "coverage_ratio": round(float(covered.mean()), 4),
    }, None


def _bake_weathering_pbr(context, obj, res: int, out_dir: Path):
    """Bake weathered Base Color, Roughness, Metallic and Normal PBR maps via Cycles onto ``obj``'s active UV map."""
    import bpy

    mesh = obj.data
    if not mesh.uv_layers:
        return None, f"WT_NOT_APPLIED: '{obj.name}' needs a UV map to bake PBR maps"
    mats = [sl.material for sl in obj.material_slots if sl.material is not None]
    if not mats:
        return None, f"WT_NOT_APPLIED: '{obj.name}' has no materials to bake"
    for mat in mats:
        if _is_linked(mat):
            return None, f"WT_LINKED_DATA: cannot insert temporary bake target into linked material '{mat.name}'"
        if not getattr(mat, "use_nodes", False) or mat.node_tree is None or _find_principled(mat.node_tree) is None:
            return None, f"WT_NO_PRINCIPLED: material '{mat.name}' on '{obj.name}' has no Principled BSDF"

    scene = getattr(context, "scene", None) or bpy.context.scene
    view_layer = getattr(context, "view_layer", None) or bpy.context.view_layer
    if scene is None or view_layer is None:
        return None, "WT_NOT_APPLIED: no active scene/view layer for PBR bake"

    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in obj.name)

    prev_engine = scene.render.engine
    prev_device = getattr(scene.cycles, "device", "CPU") if hasattr(scene, "cycles") else "CPU"
    prev_samples = getattr(scene.cycles, "samples", 16) if hasattr(scene, "cycles") else 16
    prev_denoise = getattr(scene.cycles, "use_denoising", False) if hasattr(scene, "cycles") else False
    bake_s = scene.render.bake
    prev_bake = {
        "margin": bake_s.margin,
        "use_selected_to_active": bake_s.use_selected_to_active,
        "use_clear": bake_s.use_clear,
    }
    prev_active = view_layer.objects.active
    prev_selected = [o for o in view_layer.objects if o.select_get()]
    prev_hide_render = obj.hide_render
    prev_hide_viewport = obj.hide_viewport
    unique_mats = list(dict.fromkeys(mats))
    prev_mat_active = {m: m.node_tree.nodes.active for m in unique_mats}
    temp_nodes = []
    saved_outputs = []

    def _cleanup_pass():
        for nt, out_nd, prev_from in saved_outputs:
            try:
                surf = out_nd.inputs.get("Surface")
                if surf is not None:
                    for lk in list(surf.links):
                        nt.links.remove(lk)
                    if prev_from is not None:
                        nt.links.new(prev_from, surf)
            except Exception:
                pass
        saved_outputs.clear()
        for nt, nd in temp_nodes:
            try:
                if nd.name in nt.nodes:
                    nt.nodes.remove(nd)
            except Exception:
                pass
        temp_nodes.clear()

    maps_out = {}
    total_bytes = 0
    try:
        scene.render.engine = "CYCLES"
        if hasattr(scene, "cycles"):
            scene.cycles.device = "CPU"
            scene.cycles.samples = 1
            scene.cycles.use_denoising = False
        bake_s.margin = 8
        bake_s.use_selected_to_active = False
        bake_s.use_clear = True

        obj.hide_render = False
        obj.hide_viewport = False
        for o in view_layer.objects:
            if o.select_get():
                o.select_set(False)
        obj.select_set(True)
        view_layer.objects.active = obj

        # Bake Base Color & Metallic via Emit (exact for metals too!), Roughness & Normal via Cycles passes.
        for chan, bake_type, emit_socket, cspace in (
            ("basecolor", "EMIT", "Base Color", "sRGB"),
            ("roughness", "ROUGHNESS", None, "Non-Color"),
            ("metallic", "EMIT", "Metallic", "Non-Color"),
            ("normal", "NORMAL", None, "Non-Color"),
        ):
            img_name = f"Angelo_WeatherPBR_{obj.name}_{chan}"
            img = bpy.data.images.get(img_name)
            if img is not None:
                if img.size[0] != res or img.size[1] != res:
                    img.scale(res, res)
            else:
                img = bpy.data.images.new(img_name, width=res, height=res, alpha=False)
            img.colorspace_settings.name = cspace

            for m in unique_mats:
                nt = m.node_tree
                tn = nt.nodes.new("ShaderNodeTexImage")
                tn.name = f"__AngeloWeatherBakeTmp_{chan}"
                tn.image = img
                nt.nodes.active = tn
                temp_nodes.append((nt, tn))

                if emit_socket is not None:
                    bsdf = _find_principled(nt)
                    outs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
                    outs.sort(key=lambda n: not bool(getattr(n, "is_active_output", False)))
                    out_nd = outs[0] if outs else None
                    if bsdf is not None and out_nd is not None:
                        surf = out_nd.inputs.get("Surface")
                        prev_from = surf.links[0].from_socket if (surf and surf.is_linked) else None
                        saved_outputs.append((nt, out_nd, prev_from))
                        em = nt.nodes.new("ShaderNodeEmission")
                        em.name = f"__AngeloWeatherEmitTmp_{chan}"
                        em.inputs["Strength"].default_value = 1.0
                        temp_nodes.append((nt, em))
                        bsock = bsdf.inputs.get(emit_socket)
                        if bsock is not None and bsock.is_linked:
                            nt.links.new(bsock.links[0].from_socket, em.inputs["Color"])
                        elif bsock is not None:
                            dv = bsock.default_value
                            if hasattr(dv, "__len__"):
                                em.inputs["Color"].default_value = tuple(float(x) for x in dv)
                            else:
                                fv = float(dv)
                                em.inputs["Color"].default_value = (fv, fv, fv, 1.0)
                        for lk in list(surf.links):
                            nt.links.remove(lk)
                        nt.links.new(em.outputs["Emission"], surf)

            with bpy.context.temp_override(
                scene=scene,
                view_layer=view_layer,
                active_object=obj,
                object=obj,
                selected_objects=[obj],
                selected_editable_objects=[obj],
            ):
                bpy.ops.object.bake(type=bake_type)

            out_path = out_dir / f"{safe_name}_weather_{chan}_{res}.png"
            img.filepath_raw = str(out_path)
            img.file_format = "PNG"
            img.save()
            fbytes = int(out_path.stat().st_size) if out_path.exists() else 0
            total_bytes += fbytes
            maps_out[chan] = {"image": img.name, "path": str(out_path), "bytes": fbytes}

            _cleanup_pass()
    finally:
        _cleanup_pass()
        for m, prev_nd in prev_mat_active.items():
            try:
                if m.node_tree is not None and prev_nd is not None and prev_nd.name in m.node_tree.nodes:
                    m.node_tree.nodes.active = prev_nd
            except Exception:
                pass
        obj.hide_render = prev_hide_render
        obj.hide_viewport = prev_hide_viewport
        for o in view_layer.objects:
            try:
                o.select_set(o in prev_selected)
            except Exception:
                pass
        try:
            view_layer.objects.active = prev_active
        except Exception:
            pass
        for k, v in prev_bake.items():
            setattr(bake_s, k, v)
        if hasattr(scene, "cycles"):
            scene.cycles.device = prev_device
            scene.cycles.samples = prev_samples
            scene.cycles.use_denoising = prev_denoise
        scene.render.engine = prev_engine

    return {
        "object": obj.name,
        "mode": "PBR",
        "resolution": res,
        "maps": maps_out,
        "path": maps_out["basecolor"]["path"],
        "bytes": total_bytes,
    }, None


def _remove_weathering_from_object(obj) -> dict:
    import bpy

    removed_mods = []
    for mname in (MASKS_MODIFIER_NAME, DECAY_MODIFIER_NAME):
        mod = obj.modifiers.get(mname)
        if mod is not None:
            ng = getattr(mod, "node_group", None)
            obj.modifiers.remove(mod)
            if ng is not None and ng.users == 0:
                _safe_remove_id(bpy.data.node_groups, ng)
            removed_mods.append(mname)

    ensure_weathering_props()
    w = obj.angelo_weathering
    w.preset = ""
    for k in ("strength", "rust", "moss", "grime", "damp", "peel", "dust", "erosion"):
        setattr(w, k, 0.0)

    # Unsplice materials ONLY when no other weathered object still uses them (even if its strength is currently 0).
    other_weathered_mats = set()
    for other in bpy.data.objects:
        if other == obj or other.type != "MESH":
            continue
        other_meta = _load_meta(other)
        is_other_weathered = (
            OBJECT_META_PROP in other
            or other.modifiers.get(MASKS_MODIFIER_NAME) is not None
            or float(getattr(getattr(other, "angelo_weathering", None), "strength", 0.0)) > 0.0
        )
        if is_other_weathered:
            spliced_names = set(other_meta.get("spliced_materials") or ())
            for sl in other.material_slots:
                if sl.material is not None and (not spliced_names or sl.material.name in spliced_names):
                    other_weathered_mats.add(sl.material)

    unspliced = []
    for sl in obj.material_slots:
        mat = sl.material
        if mat is not None and mat not in other_weathered_mats and SHADER_SPLICE_PROP in mat:
            if remove_weathering_shader(mat):
                unspliced.append(mat.name)

    # Restore only replaced/added material slots in-place so polygon.material_index on multi-material meshes stays intact.
    meta = _load_meta(obj)
    created_mats = set(str(c) for c in (meta.get("created_materials") or ()))
    replaced_slots = meta.get("replaced_slots")
    if isinstance(replaced_slots, dict):
        for idx_str, orig_name in replaced_slots.items():
            try:
                idx = int(idx_str)
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(obj.material_slots):
                obj.material_slots[idx].material = bpy.data.materials.get(orig_name) if orig_name else None
        if meta.get("added_slot") and len(obj.data.materials) == 1:
            slot0 = obj.data.materials[0]
            if slot0 is None or slot0.name in created_mats:
                obj.data.materials.pop(index=0)
    elif isinstance(meta.get("orig_slots"), list):
        # Legacy metadata fallback: restore in-place without .clear() to preserve polygon.material_index.
        orig_slots = meta["orig_slots"]
        for idx, mname in enumerate(orig_slots):
            if idx < len(obj.material_slots):
                obj.material_slots[idx].material = bpy.data.materials.get(mname) if mname else None
        while len(obj.data.materials) > len(orig_slots):
            obj.data.materials.pop(index=len(obj.data.materials) - 1)

    for cname in created_mats:
        cmat = bpy.data.materials.get(cname)
        if cmat is not None and cmat.users == 0:
            _safe_remove_id(bpy.data.materials, cmat)

    removed_helpers = []
    for key in ("scatter_objects", "growth_objects"):
        for hname in (meta.get(key) or ()):
            if _helper_referenced_elsewhere(str(hname), {obj.name}):
                continue
            hobj = bpy.data.objects.get(str(hname))
            if hobj is not None:
                _safe_remove_id(bpy.data.objects, hobj, do_unlink=True)
                removed_helpers.append(hname)
    if OBJECT_META_PROP in obj:
        del obj[OBJECT_META_PROP]
    return {
        "object": obj.name,
        "removed_modifiers": removed_mods,
        "unspliced_materials": unspliced,
        "removed_helpers": removed_helpers,
    }


def apply_weathering_ops(context, operation):
    """Execute ``weathering_ops`` live inside Blender 5.3."""
    import bpy

    t0 = time.perf_counter()
    p = operation.get("parameters") or {}
    op = str(p.get("operation") or "INSPECT").upper()
    key_err = validate_allowed_keys(p, _ALLOWED_KEYS, "weathering_ops", op)
    if key_err is not None:
        return key_err
    try:
        validate_weathering_params(p)
    except ValueError as exc:
        code = str(exc).split(":", 1)[0].strip() if ":" in str(exc) else "VALIDATION"
        return make_error_receipt("weathering_ops", code, str(exc))

    ensure_weathering_props()
    targets, target_err = _resolve_targets(context, p)
    if target_err is not None:
        code, msg, field, matches = target_err
        return _weather_error(code, msg, field=field, nearest_matches=matches)

    if op not in {"INSPECT", "DIAGNOSE"}:
        for t in targets:
            if _is_linked(t) or _is_linked(t.data):
                return _weather_error(
                    "WT_LINKED_DATA",
                    f"Object '{t.name}' or its mesh is library-linked/overridden",
                    field="target_objects",
                )

    preset_name = str(p.get("preset") or "RUSTED_CORRUGATED").upper()
    preset_spec = PRESET_SPECS.get(preset_name, PRESET_SPECS["RUSTED_CORRUGATED"])
    knobs = resolve_preset_knobs(preset_name, p)
    ground_obj, contact_objs, ref_err = _resolve_ground_and_contacts(p, targets)
    if ref_err is not None:
        code, msg, field, matches = ref_err
        return _weather_error(code, msg, field=field, nearest_matches=matches)
    dry_run = bool(p.get("dry_run", False))
    depsgraph = bpy.context.evaluated_depsgraph_get()

    if op in {"INSPECT", "DIAGNOSE"}:
        reports = []
        for t in targets:
            diag, med_edge = _host_diagonal_and_median_edge(t)
            has_masks = t.modifiers.get(MASKS_MODIFIER_NAME) is not None
            has_decay = t.modifiers.get(DECAY_MODIFIER_NAME) is not None
            mask_idx = next((i for i, m in enumerate(t.modifiers) if m.name == MASKS_MODIFIER_NAME), -1)
            dropping_after = [
                m.name for i, m in enumerate(t.modifiers)
                if mask_idx >= 0 and i > mask_idx and m.type in _ATTR_DROPPING_MODS
            ]
            spliced_mats = [sl.material.name for sl in t.material_slots if sl.material and SHADER_SPLICE_PROP in sl.material]
            meta = _load_meta(t)
            locked, lock_reason = _is_topology_locked(t)
            missing_refs = []
            if meta.get("ground_object") and bpy.data.objects.get(str(meta["ground_object"])) is None:
                missing_refs.append(f"ground:{meta['ground_object']}")
            for cname in (meta.get("contact_objects") or ()):
                if bpy.data.objects.get(str(cname)) is None:
                    missing_refs.append(f"contact:{cname}")
            for hkey in ("scatter_objects", "growth_objects"):
                for hname in (meta.get(hkey) or ()):
                    if bpy.data.objects.get(str(hname)) is None:
                        missing_refs.append(f"{hkey}:{hname}")

            warnings = []
            fixes = []
            if med_edge > 0.25 and len(t.data.polygons) < 256:
                warnings.append("WT_LOWPOLY_MASKS")
                if not locked:
                    fixes.append({"operation": "ADD_MASKS", "target_objects": [t.name], "mask_detail": "SUBDIVIDE"})
            if dropping_after:
                warnings.append(f"ATTR_DROPPED_BY:{','.join(dropping_after)}")
                fixes.append({"operation": "BAKE", "target_objects": [t.name], "bake_mode": "MASK_ATLAS"})
            if missing_refs:
                warnings.append("MISSING_WEATHERING_REFS")
                fixes.append({"operation": "ADD_MASKS", "target_objects": [t.name]})
            if not has_masks and not spliced_mats:
                fixes.append({"operation": "RECIPE", "target_objects": [t.name], "preset": preset_name})

            w = t.angelo_weathering
            knob_state = {
                k: round(float(getattr(w, k, 0.0)), 4)
                for k in ("strength", "rust", "moss", "grime", "damp", "peel", "dust", "erosion")
            }
            sc_rep = inspect_object_scratches(t, context=context)
            for sw in sc_rep.get("warnings") or ():
                if sw not in warnings:
                    warnings.append(sw)
            for sf in sc_rep.get("recommended_fixes") or ():
                if isinstance(sf, dict) and sf not in fixes:
                    fixes.append(sf)
            reports.append({
                "object": t.name,
                "diagonal_m": round(diag, 4),
                "median_edge_m": round(med_edge, 4),
                "has_masks": has_masks,
                "has_decay": has_decay,
                "spliced_materials": spliced_mats,
                "strength": knob_state["strength"],
                "preset": w.preset,
                "knobs": knob_state,
                "scratches": sc_rep,
                "ground_object": meta.get("ground_object"),
                "contact_objects": list(meta.get("contact_objects") or ()),
                "topology_locked": {"locked": locked, "reason": lock_reason},
                "missing_refs": missing_refs,
                "masks": _read_mask_stats(t, depsgraph) if has_masks else {},
                "warnings": warnings,
                "recommended_fixes": fixes,
            })
        return make_measured_receipt(
            "weathering_ops", op,
            measured={"targets": reports, "count": len(reports)},
            scene_changed=False,
            undo_steps=0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "ADD_MASKS":
        cycle = _check_cycles(targets, ground_obj, contact_objs)
        if cycle is not None:
            return _weather_error(
                "WT_DEPENDENCY_CYCLE",
                f"Contact dependency cycle detected: {' -> '.join(cycle)}",
                field="contact_objects",
                suggested_call={
                    "kind": "weathering_ops",
                    "parameters": {"operation": "FREEZE", "target_objects": [cycle[0]]},
                },
            )
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={"dry_run": True, "targets": [t.name for t in targets], "cycle_free": True},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        # Pre-check topology locks for SUBDIVIDE before mutating any target.
        if str(p.get("mask_detail") or "AUTO").upper() == "SUBDIVIDE":
            for t in targets:
                locked, reason = _is_topology_locked(t)
                if locked:
                    return _weather_error(
                        "WT_TOPOLOGY_LOCKED",
                        f"WT_TOPOLOGY_LOCKED: cannot subdivide {t.name} ({reason})",
                        field="mask_detail",
                        suggested_call={
                            "kind": "weathering_ops",
                            "parameters": {**p, "mask_detail": "VERTEX"},
                        },
                    )
        results = []
        for t in targets:
            res, err = _apply_masks_to_object(t, p, ground_obj, contact_objs, preset_spec)
            if err:
                code = err.split(":", 1)[0]
                return _weather_error(code, err)
            results.append(res)
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for r, t in zip(results, targets):
            r["masks"] = _read_mask_stats(t, depsgraph)
        return make_measured_receipt(
            "weathering_ops", op,
            measured={"targets": results, "count": len(results)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "APPLY_SHADER":
        scratches_param = p.get("scratches")
        _AGING_EXPLICIT_KEYS = (
            "preset", "strength", "rust", "moss", "grime", "damp", "peel", "dust", "snow", "frost", "erosion",
        )
        has_explicit_aging = any(p.get(k) is not None for k in _AGING_EXPLICIT_KEYS)
        scratches_only = scratches_param is not None and not has_explicit_aging

        if not scratches_only:
            pre_err = _prevalidate_shader_targets(targets)
            if pre_err is not None:
                code, msg = pre_err
                return _weather_error(code, msg)
        if dry_run:
            mats = sorted({sl.material.name for t in targets for sl in t.material_slots if sl.material})
            return make_measured_receipt(
                "weathering_ops", op,
                measured={
                    "dry_run": True,
                    "targets": [t.name for t in targets],
                    "materials": mats,
                    "scratches_only": scratches_only,
                    "scratches": scratches_param,
                    **({} if scratches_only else {"knobs": knobs}),
                },
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        results = []
        single_user = bool(p.get("single_user_materials", False))
        enable_alpha = float(knobs.get("erosion", 0.0)) > 1e-4
        for t in targets:
            row = {"object": t.name}
            if not scratches_only:
                res, err = _apply_shader_to_object(t, knobs, preset_name, single_user=single_user, enable_alpha=enable_alpha)
                if err:
                    code = err.split(":", 1)[0]
                    return _weather_error(code, err)
                row.update(res)
            if scratches_param is not None:
                sc_res, sc_err = apply_scratches_to_object(t, scratches_param, single_user=single_user, context=context)
                if sc_err:
                    code = sc_err.split(":", 1)[0].strip()
                    sug = None
                    if code == "WT_COAT_ANISOTROPY_UNSUPPORTED":
                        sug = {
                            "kind": "weathering_ops",
                            "parameters": {
                                **p,
                                "scratches": {**scratches_param, "surface": "BASE"},
                            },
                        }
                    elif code == "WT_SHARED_MATERIAL_CONFLICT":
                        sug = {"kind": "weathering_ops", "parameters": {**p, "single_user_materials": True}}
                    return _weather_error(code, sc_err, field="scratches", suggested_call=sug)
                row["scratches"] = sc_res["scratches"]
                row["scratch_materials"] = sc_res["materials"]
                if scratches_only:
                    row["materials"] = sc_res["materials"]
                    row["warnings"] = sc_res["warnings"]
                    row["recommended_fixes"] = sc_res["recommended_fixes"]
            results.append(row)
        return make_measured_receipt(
            "weathering_ops", op,
            measured={
                "targets": results,
                "preset": (scratches_param.get("preset") if scratches_only and isinstance(scratches_param, dict) else preset_name),
                "scratches_only": scratches_only,
                "count": len(results),
            },
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SHELL_DECAY":
        if bool(p.get("cut_holes", False)):
            for t in targets:
                locked, reason = _is_topology_locked(t)
                if locked:
                    return _weather_error(
                        "WT_TOPOLOGY_LOCKED",
                        f"WT_TOPOLOGY_LOCKED: cannot cut_holes on '{t.name}' ({reason})",
                        field="cut_holes",
                        suggested_call={
                            "kind": "weathering_ops",
                            "parameters": {**p, "cut_holes": False, "erosion": _opt_float(p, "erosion", 0.35)},
                        },
                    )
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={"dry_run": True, "targets": [t.name for t in targets], "cut_holes": bool(p.get("cut_holes", False))},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        results = []
        for t in targets:
            res, err = _apply_shell_decay_to_object(t, p, preset_spec, use_preset_erosion=False)
            if err:
                code = err.split(":", 1)[0]
                return _weather_error(code, err)
            results.append(res)
        bpy.context.view_layer.update()
        return make_measured_receipt(
            "weathering_ops", op,
            measured={"targets": results, "count": len(results)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "SCATTER_AROUND":
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={"dry_run": True, "targets": [t.name for t in targets], "scatter_assets": list(p.get("scatter_assets") or ())},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        res, err = _run_scatter_around(context, targets, p, ground_obj)
        if err:
            code = err.split(":", 1)[0]
            assets = [str(a) for a in (p.get("scatter_assets") or ()) if a]
            matches = _nearest_mesh_names(assets[0] if assets else "")
            return _weather_error(code, err, field="scatter_assets" if code == "WT_NO_SCATTER_ASSETS" else "ground_object", nearest_matches=matches)
        return make_measured_receipt("weathering_ops", op, measured=res, elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    if op == "GROW_AROUND":
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={"dry_run": True, "targets": [t.name for t in targets], "growth_mode": str(p.get("growth_mode") or "IVY")},
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
        res, err = _run_grow_around(context, targets, p)
        if err:
            return _weather_error("GROWTH_FAILED", err)
        return make_measured_receipt("weathering_ops", op, measured=res, elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    if op == "FREEZE":
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={"dry_run": True, "targets": [t.name for t in targets]},
                scene_changed=False, undo_steps=0,
            )
        results = []
        for t in targets:
            res, err = _freeze_masks_to_mesh(t, depsgraph)
            if err:
                code = err.split(":", 1)[0]
                sug = None
                if code == "WT_TOPOLOGY_LOCKED":
                    sug = {"kind": "weathering_ops", "parameters": {"operation": "BAKE", "target_objects": [t.name], "bake_mode": "MASK_ATLAS"}}
                elif code == "WT_NOT_APPLIED":
                    sug = {"kind": "weathering_ops", "parameters": {"operation": "ADD_MASKS", "target_objects": [t.name]}}
                return _weather_error(code, err, suggested_call=sug)
            results.append(res)
        return make_measured_receipt("weathering_ops", op, measured={"targets": results}, elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    if op == "BAKE":
        res_px = int(str(p.get("bake_resolution") or "2048"))
        bake_mode = str(p.get("bake_mode") or "MASK_ATLAS").upper()
        out_raw = p.get("output_dir")
        if out_raw:
            raw_target = str(out_raw)
        elif bpy.data.filepath:
            raw_target = str(Path(bpy.path.abspath("//")) / "textures" / "angelo_weathering")
        else:
            raw_target = str(Path(tempfile.gettempdir()) / "angelo_weathering")
        try:
            out_dir = Path(require_write_path(raw_target, "weathering_ops.BAKE", forbid_symlinks=True))
        except (RefusalError, OSError, ValueError) as exc:
            return _weather_error("PATH_REFUSED", str(exc), field="output_dir")
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={
                    "dry_run": True,
                    "targets": [t.name for t in targets],
                    "resolution": res_px,
                    "bake_mode": bake_mode,
                    "output_dir": str(out_dir),
                },
                scene_changed=False, undo_steps=0,
            )
        baked = []
        for t in targets:
            try:
                if bake_mode == "PBR":
                    b, err = _bake_weathering_pbr(context, t, res_px, out_dir)
                else:
                    b, err = _bake_weathering_atlas(t, depsgraph, res_px, out_dir)
            except OSError as exc:
                return _weather_error("PATH_REFUSED", str(exc), field="output_dir")
            if err:
                code = err.split(":", 1)[0]
                return _weather_error(code, err)
            baked.append(b)
        return make_measured_receipt(
            "weathering_ops", op,
            measured={"bake_mode": bake_mode, "baked": baked, "total_bytes": sum(x["bytes"] for x in baked)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "REMOVE":
        effect = str(p.get("effect") or "ALL").upper()
        if dry_run:
            return make_measured_receipt(
                "weathering_ops", op,
                measured={"dry_run": True, "effect": effect, "targets": [t.name for t in targets]},
                scene_changed=False, undo_steps=0,
            )
        removed = []
        for t in targets:
            entry = {"object": t.name, "effect": effect}
            if effect in {"ALL", "SCRATCHES"}:
                sc_rem = remove_scratches_from_object(t)
                entry["unspliced_scratch_materials"] = sc_rem["unspliced_scratch_materials"]
            if effect in {"ALL", "AGING"}:
                ag_rem = _remove_weathering_from_object(t)
                entry.update(ag_rem)
            removed.append(entry)
        return make_measured_receipt(
            "weathering_ops", op,
            measured={"removed": removed, "effect": effect, "count": len(removed)},
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    if op == "RECIPE":
        cycle = _check_cycles(targets, ground_obj, contact_objs)
        if cycle is not None:
            return _weather_error(
                "WT_DEPENDENCY_CYCLE",
                f"Contact dependency cycle detected: {' -> '.join(cycle)}",
                field="contact_objects",
                suggested_call={
                    "kind": "weathering_ops",
                    "parameters": {"operation": "FREEZE", "target_objects": [cycle[0]]},
                },
            )
        pre_err = _prevalidate_shader_targets(targets)
        if pre_err is not None:
            code, msg = pre_err
            return _weather_error(code, msg)
        dent_val = _opt_float(p, "dent_depth_m", preset_spec["shell"]["dent_depth_m"])
        eros_val = float(knobs.get("erosion", 0.0))
        eff_growth = str(p.get("growth_mode") or preset_spec["growth_mode"]).upper()
        if dry_run:
            mats = sorted({sl.material.name for t in targets for sl in t.material_slots if sl.material})
            return make_measured_receipt(
                "weathering_ops", op,
                measured={
                    "dry_run": True,
                    "preset": preset_name,
                    "targets": [t.name for t in targets],
                    "materials_affected": len(mats),
                    "cycle_free": True,
                    "plan": [
                        "ADD_MASKS",
                        "APPLY_SHADER",
                        *(["SHELL_DECAY"] if (dent_val > 1e-5 or eros_val > 1e-4 or bool(p.get("cut_holes", False))) else []),
                        *(["SCATTER_AROUND"] if (p.get("scatter_assets") or ()) else []),
                        *(["GROW_AROUND"] if eff_growth != "NONE" else []),
                    ],
                },
                scene_changed=False, undo_steps=0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        pre_weathered = {t.name for t in targets if OBJECT_META_PROP in t or t.modifiers.get(MASKS_MODIFIER_NAME) is not None}
        touched = []
        try:
            mask_res = []
            shader_res = []
            decay_res = []
            single_user = bool(p.get("single_user_materials", False))
            do_decay = dent_val > 1e-5 or eros_val > 1e-4 or bool(p.get("cut_holes", False))

            for t in targets:
                touched.append(t)
                if do_decay:
                    dr, err = _apply_shell_decay_to_object(t, p, preset_spec, use_preset_erosion=True)
                    if err:
                        raise ValueError(err)
                    decay_res.append(dr)
                mr, err = _apply_masks_to_object(t, p, ground_obj, contact_objs, preset_spec)
                if err:
                    raise ValueError(err)
                mask_res.append(mr)
                sr, err = _apply_shader_to_object(t, knobs, preset_name, single_user=single_user, enable_alpha=eros_val > 1e-4)
                if err:
                    raise ValueError(err)
                if p.get("scratches") is not None:
                    sc_res, sc_err = apply_scratches_to_object(t, p["scratches"], single_user=single_user, context=context)
                    if sc_err:
                        raise ValueError(sc_err)
                    sr["scratches"] = sc_res["scratches"]
                shader_res.append(sr)

            bpy.context.view_layer.update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            for mr, t in zip(mask_res, targets):
                mr["masks"] = _read_mask_stats(t, depsgraph)

            scatter_res = None
            if p.get("scatter_assets"):
                scatter_res, err = _run_scatter_around(context, targets, p, ground_obj)
                if err:
                    raise ValueError(err)

            growth_res = None
            if eff_growth != "NONE":
                p_grow = dict(p, growth_mode=eff_growth)
                growth_res, err = _run_grow_around(context, targets, p_grow)
                if err:
                    raise ValueError(err)

        except Exception as exc:
            # Roll back freshly weathered objects cleanly; preserve prior weathering on pre-weathered targets (W9).
            had_pre = False
            for t in touched:
                if t.name in pre_weathered:
                    had_pre = True
                else:
                    _remove_weathering_from_object(t)
            msg = str(exc)
            code = msg.split(":", 1)[0].strip() if ":" in msg and msg.split(":", 1)[0].startswith("WT_") else "RECIPE_FAILED"
            return _weather_error(code, msg, state="partial" if had_pre else "rolled_back")

        return make_measured_receipt(
            "weathering_ops", op,
            measured={
                "preset": preset_name,
                "masks": mask_res,
                "shaders": shader_res,
                "shell_decay": decay_res,
                "scatter": scatter_res,
                "growth": growth_res,
            },
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    return _weather_error("UNKNOWN_OP", f"Unsupported operation: {op}", field="operation")


__all__ = ("apply_weathering_ops",)
