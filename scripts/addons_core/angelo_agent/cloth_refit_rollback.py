# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Complete F-Curve/driver snapshotting and transactional rollback helpers for cloth refit.

Preserves keyframes, F-Modifiers, and all driver variable/target properties (including bone targets,
transform channels, and spaces). Uses zero ``as_pointer()`` calls; lazy-imports ``numpy``.
"""

from .cloth_refit_spec import ORIG_COORDS_ATTR, ORIG_FP_PROP, REFIT_KEY_PROP, REFIT_KEYS_MAP_PROP
from .cloth_refit_state import (
    read_key_block_coords,
    read_mesh_rest_coords,
    read_original_coords,
    write_key_block_coords,
    write_original_coords,
)
from . import mesh_buffers

_FMOD_SKIP_PROPS = frozenset({"rna_type", "type", "active", "show_expanded", "is_valid"})


def _snapshot_fmod(mod):
    props = {}
    for prop in mod.bl_rna.properties:
        pid = prop.identifier
        if pid in _FMOD_SKIP_PROPS or prop.is_readonly:
            continue
        val = getattr(mod, pid)
        if prop.type == "FLOAT" and getattr(prop, "array_length", 0) > 0:
            props[pid] = tuple(float(x) for x in val)
        elif prop.type in ("BOOLEAN", "INT", "FLOAT", "ENUM", "STRING"):
            props[pid] = val
    return (mod.type, props)


def _restore_fmod(fc, spec):
    mtype, props = spec
    gm = fc.modifiers.new(mtype)
    ordered = sorted(props.items(), key=lambda kv: (0 if kv[0] in ("mode", "poly_order") else 1, kv[0]))
    for pid, val in ordered:
        try:
            setattr(gm, pid, val)
        except (AttributeError, TypeError, ValueError):
            pass


def snapshot_drivers(id_block, paths=None):
    """Capture complete F-Curve, keyframe, F-Modifier, and driver-variable state for matching data paths."""
    snap = []
    anim = getattr(id_block, "animation_data", None)
    if anim is None:
        return snap
    for fc in anim.drivers:
        if paths is not None and fc.data_path not in paths:
            continue
        d = fc.driver
        vars_snap = []
        for v in d.variables:
            t_snap = []
            for t in v.targets:
                t_snap.append({
                    "id_type": getattr(t, "id_type", "OBJECT"),
                    "id": t.id,
                    "data_path": getattr(t, "data_path", ""),
                    "bone_target": getattr(t, "bone_target", ""),
                    "transform_type": getattr(t, "transform_type", "LOC_X"),
                    "transform_space": getattr(t, "transform_space", "WORLD_SPACE"),
                    "rotation_mode": getattr(t, "rotation_mode", "AUTO"),
                    "context_property": getattr(t, "context_property", "ACTIVE_SCENE"),
                    "use_fallback_value": bool(getattr(t, "use_fallback_value", False)),
                    "fallback_value": float(getattr(t, "fallback_value", 0.0)),
                })
            vars_snap.append((v.name, v.type, t_snap))
        kfs = [
            (
                tuple(kp.co), tuple(kp.handle_left), tuple(kp.handle_right),
                kp.handle_left_type, kp.handle_right_type,
                kp.interpolation, kp.easing, float(kp.back), float(kp.amplitude), float(kp.period),
            )
            for kp in fc.keyframe_points
        ]
        fmods = [_snapshot_fmod(m) for m in fc.modifiers]
        snap.append({
            "data_path": fc.data_path,
            "array_index": int(fc.array_index),
            "extrapolation": fc.extrapolation,
            "mute": bool(fc.mute),
            "auto_smoothing": getattr(fc, "auto_smoothing", "NONE"),
            "driver_type": d.type,
            "expression": d.expression,
            "use_self": bool(d.use_self),
            "variables": vars_snap,
            "keyframes": kfs,
            "modifiers": fmods,
        })
    return snap


def restore_drivers(id_block, paths, snap):
    """Remove drivers for ``paths`` (or all if ``paths is None``) and restore complete F-Curves from ``snap``."""
    anim = getattr(id_block, "animation_data", None)
    if anim is not None:
        for fc in list(anim.drivers):
            if paths is None or fc.data_path in paths:
                anim.drivers.remove(fc)
    for item in snap:
        dp = item["data_path"]
        arr_i = item["array_index"]
        if arr_i >= 0:
            try:
                fc = id_block.driver_add(dp, arr_i)
            except TypeError:
                fc = id_block.driver_add(dp)
        else:
            fc = id_block.driver_add(dp)
        if isinstance(fc, list):
            fc = fc[0]
        for m in list(fc.modifiers):
            fc.modifiers.remove(m)
        fc.extrapolation = item["extrapolation"]
        fc.mute = item["mute"]
        if hasattr(fc, "auto_smoothing"):
            try:
                fc.auto_smoothing = item["auto_smoothing"]
            except (AttributeError, TypeError, ValueError):
                pass
        kfs = item["keyframes"]
        if kfs:
            fc.keyframe_points.add(len(kfs))
            for idx, (co, hl, hr, hlt, hrt, interp, easing, back, amp, per) in enumerate(kfs):
                kp = fc.keyframe_points[idx]
                kp.co = co
                kp.handle_left_type = hlt
                kp.handle_right_type = hrt
                kp.handle_left = hl
                kp.handle_right = hr
                kp.interpolation = interp
                kp.easing = easing
                kp.back = back
                kp.amplitude = amp
                kp.period = per
            fc.update()
        for fmod in item["modifiers"]:
            _restore_fmod(fc, fmod)
        d = fc.driver
        d.type = item["driver_type"]
        d.use_self = item["use_self"]
        for vname, vtype, t_list in item["variables"]:
            v = d.variables.new()
            v.name = vname
            v.type = vtype
            for ti, td in enumerate(t_list):
                if ti >= len(v.targets):
                    break
                t = v.targets[ti]
                if vtype == "SINGLE_PROP":
                    t.id_type = td["id_type"]
                t.id = td["id"]
                if vtype == "SINGLE_PROP":
                    t.data_path = td["data_path"]
                elif vtype == "CONTEXT_PROP":
                    t.context_property = td["context_property"]
                    t.data_path = td["data_path"]
                else:
                    if hasattr(t, "bone_target"):
                        t.bone_target = td["bone_target"]
                    if vtype == "TRANSFORMS":
                        t.transform_type = td["transform_type"]
                        t.transform_space = td["transform_space"]
                        t.rotation_mode = td["rotation_mode"]
                if hasattr(t, "use_fallback_value"):
                    t.use_fallback_value = td["use_fallback_value"]
                    t.fallback_value = td["fallback_value"]
        if item["driver_type"] == "SCRIPTED":
            d.expression = item["expression"]
    id_block.update_tag()


def snapshot_garment_geom(garment_obj):
    """Snapshot vertices, shape keys (+ drivers), and refit cache attributes for rollback / best-iterate restore."""
    mesh = garment_obj.data
    n = len(mesh.vertices)
    verts = read_mesh_rest_coords(garment_obj)
    orig_attr = read_original_coords(garment_obj, check_fingerprint=False)
    fp_val = mesh.get(ORIG_FP_PROP)
    key_prop = mesh.get(REFIT_KEY_PROP)
    keys_map = mesh.get(REFIT_KEYS_MAP_PROP)

    keys = getattr(mesh, "shape_keys", None)
    sk_snap = None
    if keys is not None and len(keys.key_blocks) >= 1:
        blocks = []
        for kb in keys.key_blocks:
            blocks.append({
                "name": kb.name,
                "co": read_key_block_coords(kb, n),
                "value": float(kb.value),
                "slider_min": float(kb.slider_min),
                "slider_max": float(kb.slider_max),
                "mute": bool(getattr(kb, "mute", False)),
                "vertex_group": str(getattr(kb, "vertex_group", "") or ""),
                "relative_key": kb.relative_key.name if kb.relative_key is not None else keys.key_blocks[0].name,
            })
        sk_snap = {
            "use_relative": bool(keys.use_relative),
            "blocks": blocks,
            "drivers": snapshot_drivers(keys, paths=None),
        }
    return {
        "verts": verts,
        "orig_attr": orig_attr,
        "had_fp": ORIG_FP_PROP in mesh,
        "fp_val": fp_val,
        "had_key_prop": REFIT_KEY_PROP in mesh,
        "key_prop": key_prop,
        "had_keys_map": REFIT_KEYS_MAP_PROP in mesh,
        "keys_map": keys_map,
        "shape_keys": sk_snap,
    }


def restore_garment_geom(garment_obj, snap):
    """Restore ``garment_obj`` vertices, shape keys, drivers, and cache attributes from ``snapshot_garment_geom``."""
    import numpy as np

    mesh = garment_obj.data
    sk_snap = snap["shape_keys"]
    cur_keys = getattr(mesh, "shape_keys", None)
    if sk_snap is None:
        if cur_keys is not None:
            for kb in list(reversed(list(cur_keys.key_blocks))):
                garment_obj.shape_key_remove(kb)
    else:
        wanted = [b["name"] for b in sk_snap["blocks"]]
        wanted_set = set(wanted)
        if cur_keys is not None:
            for kb in list(reversed(list(cur_keys.key_blocks))):
                if kb.name not in wanted_set:
                    garment_obj.shape_key_remove(kb)
        if mesh.shape_keys is None:
            garment_obj.shape_key_add(name=wanted[0], from_mix=False)
        dst_keys = mesh.shape_keys
        dst_keys.use_relative = sk_snap["use_relative"]
        for b in sk_snap["blocks"]:
            kb = dst_keys.key_blocks.get(b["name"])
            if kb is None:
                kb = garment_obj.shape_key_add(name=b["name"], from_mix=False)
            kb.slider_min = b["slider_min"]
            kb.slider_max = b["slider_max"]
            kb.value = b["value"]
            if "mute" in b:
                kb.mute = b["mute"]
            if "vertex_group" in b:
                kb.vertex_group = b["vertex_group"]
            write_key_block_coords(kb, b["co"])
        for b in sk_snap["blocks"]:
            kb = dst_keys.key_blocks.get(b["name"])
            rel = dst_keys.key_blocks.get(b["relative_key"])
            if kb is not None and rel is not None:
                kb.relative_key = rel
        restore_drivers(dst_keys, None, sk_snap["drivers"])

    mesh_buffers.write_positions(mesh, np.asarray(snap["verts"], dtype=np.float32).ravel())
    if snap["orig_attr"] is not None:
        write_original_coords(garment_obj, snap["orig_attr"])
    else:
        attr = mesh.attributes.get(ORIG_COORDS_ATTR)
        if attr is not None:
            mesh.attributes.remove(attr)
    if snap["had_fp"]:
        mesh[ORIG_FP_PROP] = snap["fp_val"]
    elif ORIG_FP_PROP in mesh:
        del mesh[ORIG_FP_PROP]
    if snap["had_key_prop"]:
        mesh[REFIT_KEY_PROP] = snap["key_prop"]
    elif REFIT_KEY_PROP in mesh:
        del mesh[REFIT_KEY_PROP]
    if snap.get("had_keys_map"):
        mesh[REFIT_KEYS_MAP_PROP] = snap["keys_map"]
    elif REFIT_KEYS_MAP_PROP in mesh:
        del mesh[REFIT_KEYS_MAP_PROP]
    mesh.update()


def snapshot_mask_group_and_mod(body_obj, mask_group, mod_name):
    """Snapshot a body vertex group + MASK modifier (plus its drivers) for atomic rollback."""
    import bpy

    vg = body_obj.vertex_groups.get(mask_group)
    vg_weights = None
    if vg is not None:
        vgi = vg.index
        vg_weights = [
            (v.index, float(g.weight))
            for v in body_obj.data.vertices
            for g in v.groups
            if g.group == vgi
        ]
    mod = body_obj.modifiers.get(mod_name)
    mod_snap = None
    if mod is not None and mod.type == "MASK":
        mod_snap = (
            mod.vertex_group, bool(mod.invert_vertex_group),
            bool(mod.show_viewport), bool(mod.show_render),
        )
    esc = bpy.utils.escape_identifier(mod_name)
    paths = {'modifiers["%s"].show_viewport' % esc, 'modifiers["%s"].show_render' % esc}
    return {
        "mask_group": mask_group,
        "mod_name": mod_name,
        "had_vg": vg is not None,
        "vg_weights": vg_weights,
        "had_mod": mod is not None,
        "mod_snap": mod_snap,
        "paths": paths,
        "drivers": snapshot_drivers(body_obj, paths),
    }


def restore_mask_group_and_mod(body_obj, snap):
    """Restore body vertex group, MASK modifier, and drivers from ``snapshot_mask_group_and_mod``."""
    restore_drivers(body_obj, snap["paths"], snap["drivers"])
    mod = body_obj.modifiers.get(snap["mod_name"])
    if not snap["had_mod"]:
        if mod is not None:
            body_obj.modifiers.remove(mod)
    elif mod is not None and snap["mod_snap"] is not None and mod.type == "MASK":
        mod.vertex_group, mod.invert_vertex_group, mod.show_viewport, mod.show_render = snap["mod_snap"]
    vg = body_obj.vertex_groups.get(snap["mask_group"])
    if not snap["had_vg"]:
        if vg is not None:
            body_obj.vertex_groups.remove(vg)
    elif vg is not None and snap["vg_weights"] is not None:
        all_v = list(range(len(body_obj.data.vertices)))
        if all_v:
            vg.remove(all_v)
        buckets = {}
        for vi, w in snap["vg_weights"]:
            buckets.setdefault(round(float(w), 6), []).append(vi)
        for w, vlist in buckets.items():
            vg.add(vlist, w, "REPLACE")
    body_obj.update_tag()
