# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive driver, F-curve, and transactional undo-journal helpers for Foot Contact."""

import re

import bpy
import numpy as np

from ... import anim_channels
from .spec import COMBINED_ZONE_KEY, FOOT_CONTACT_PROP, SPLIT_4_ZONE_KEYS

_ALL_KEY_PREFIXES = tuple(p for _, p in SPLIT_4_ZONE_KEYS) + (COMBINED_ZONE_KEY,)


def _is_angelo_foot_key(name):
    return any(name.startswith(pref + "_") for pref in _ALL_KEY_PREFIXES)


def _is_angelo_foot_path(dp):
    return bool(dp) and any(f'"{pref}_' in dp for pref in _ALL_KEY_PREFIXES)


def _key_data_path(name):
    return f'key_blocks["{bpy.utils.escape_identifier(name)}"].value'


def _remove_foot_drivers(sk, key_names=None):
    if sk is None or getattr(sk, "animation_data", None) is None:
        return 0
    wanted = {_key_data_path(k) for k in key_names} if key_names is not None else None
    removed = 0
    for fc in list(sk.animation_data.drivers):
        dp = fc.data_path or ""
        hit = (dp in wanted) if wanted is not None else _is_angelo_foot_path(dp)
        if hit:
            sk.animation_data.drivers.remove(fc)
            removed += 1
    return removed


def _iter_managed_fcurves(sk, *, keep_keys=None):
    """Yield ``(fcurves_collection, fcurve)`` for Angelo-managed foot F-curves on ``sk``'s Action/slot."""
    ad = getattr(sk, "animation_data", None)
    if ad is None or ad.action is None:
        return
    act = ad.action
    slot = getattr(ad, "action_slot", None)
    keep_paths = {_key_data_path(k) for k in keep_keys} if keep_keys is not None else None
    if hasattr(act, "layers") and slot is not None:
        for layer in act.layers:
            for strip in getattr(layer, "strips", ()):
                bag = strip.channelbag(slot)
                if bag is None:
                    continue
                for fc in list(bag.fcurves):
                    dp = fc.data_path or ""
                    if _is_angelo_foot_path(dp) and (keep_paths is None or dp not in keep_paths):
                        yield bag.fcurves, fc
    elif hasattr(act, "fcurves"):
        for fc in list(act.fcurves):
            dp = fc.data_path or ""
            if _is_angelo_foot_path(dp) and (keep_paths is None or dp not in keep_paths):
                yield act.fcurves, fc


def _remove_foot_fcurves(sk, *, keep_keys=None):
    removed = 0
    for coll, fc in list(_iter_managed_fcurves(sk, keep_keys=keep_keys)):
        coll.remove(fc)
        removed += 1
    return removed


def _add_native_driver(sk, key_name, expr, var_specs, *, mute=False):
    """Install a zero-Python Blender C simple-expression driver on ``sk.key_blocks[key_name].value``."""
    dp = _key_data_path(key_name)
    try:
        sk.driver_remove(dp)
    except Exception:
        pass
    fc = sk.driver_add(dp)
    drv = fc.driver
    drv.type = "SCRIPTED"
    drv.use_self = False
    for v in list(drv.variables):
        drv.variables.remove(v)
    for vname, target_obj, bone_name, ttype in var_specs:
        dv = drv.variables.new()
        dv.name = vname
        dv.type = "TRANSFORMS"
        tgt = dv.targets[0]
        tgt.id = target_obj
        if bone_name:
            tgt.bone_target = bone_name
        tgt.transform_type = ttype
        tgt.transform_space = "WORLD_SPACE"
    drv.expression = expr
    if not bool(getattr(drv, "is_simple_expression", False)):
        sk.driver_remove(dp)
        raise RuntimeError(f"Driver expression rejected by Blender C simple-expression evaluator: {expr}")
    fc.mute = bool(mute)
    fc.update()
    return fc


def _snapshot_driver(fc):
    drv = fc.driver
    vspecs = []
    for dv in drv.variables:
        tgt = dv.targets[0] if len(dv.targets) else None
        vspecs.append((
            dv.name,
            tgt.id if tgt else None,
            str(getattr(tgt, "bone_target", "") or ""),
            str(getattr(tgt, "transform_type", "LOC_Z")),
        ))
    return (fc.data_path, bool(fc.mute), str(drv.expression), vspecs)


def _snapshot_fcurve(fc):
    pts = [
        (float(kp.co.x), float(kp.co.y), str(kp.interpolation), str(kp.handle_left_type), str(kp.handle_right_type),
         (float(kp.handle_left.x), float(kp.handle_left.y)), (float(kp.handle_right.x), float(kp.handle_right.y)))
        for kp in fc.keyframe_points
    ]
    return (fc.data_path, int(fc.array_index), bool(fc.mute), pts)


def _journal_foot_contact_state(context, obj):
    """Transactional rollback snapshot that NEVER mutates base mesh rest verts (B1) or user key drivers (B2)."""
    uj = getattr(context, "undo_journal", None)
    if uj is None or obj is None or obj.data is None:
        return
    mesh = obj.data
    had_prop = FOOT_CONTACT_PROP in mesh
    prev_prop = mesh.get(FOOT_CONTACT_PROP)
    sk = mesh.shape_keys
    had_sk = sk is not None
    prev_keys = []
    prev_drivers = []
    prev_action = None
    prev_slot_name = None
    prev_fcurves = []
    if sk is not None:
        n_v = len(mesh.vertices)
        for kb in sk.key_blocks:
            buf = np.empty(n_v * 3, dtype=np.float32)
            kb.data.foreach_get("co", buf)
            rel_name = kb.relative_key.name if getattr(kb, "relative_key", None) is not None else None
            prev_keys.append((
                kb.name, float(kb.value), float(kb.slider_min), float(kb.slider_max),
                rel_name, str(getattr(kb, "vertex_group", "") or ""), bool(getattr(kb, "mute", False)), buf,
            ))
        ad = getattr(sk, "animation_data", None)
        if ad is not None:
            for fc in ad.drivers:
                if _is_angelo_foot_path(fc.data_path):
                    prev_drivers.append(_snapshot_driver(fc))
            prev_action = ad.action
            prev_slot = getattr(ad, "action_slot", None)
            prev_slot_name = getattr(prev_slot, "name_display", None) if prev_slot is not None else None
            for _coll, fc in _iter_managed_fcurves(sk):
                prev_fcurves.append(_snapshot_fcurve(fc))

    def _rollback():
        cur_sk = obj.data.shape_keys
        if cur_sk is not None:
            _remove_foot_drivers(cur_sk)
            _remove_foot_fcurves(cur_sk)
        if not had_sk:
            # B1: Clear all shape keys safely without promoting a deformed key onto Basis!
            if cur_sk is not None:
                obj.shape_key_clear()
        else:
            # If REMOVE deleted the lone Basis key, recreate Basis first.
            if cur_sk is None and prev_keys:
                obj.shape_key_add(name=prev_keys[0][0], from_mix=False)
                cur_sk = obj.data.shape_keys
            if cur_sk is not None:
                prev_name_set = {row[0] for row in prev_keys}
                # B2: NEVER delete pre-existing user shape keys (preserves user drivers intact!).
                # Remove only newly-added Angelo keys in reverse order.
                for kb in reversed(list(cur_sk.key_blocks)):
                    if kb.name not in prev_name_set and _is_angelo_foot_key(kb.name):
                        obj.shape_key_remove(kb)
                # Recreate only missing keys; restore coords/metadata on managed or recreated keys.
                for kname, kval, smin, smax, _rel, vgrp, kmute, buf in prev_keys:
                    existed = kname in cur_sk.key_blocks
                    kb = cur_sk.key_blocks[kname] if existed else obj.shape_key_add(name=kname, from_mix=False)
                    if not existed or _is_angelo_foot_key(kname):
                        kb.data.foreach_set("co", buf)
                        kb.slider_min, kb.slider_max, kb.value = smin, smax, kval
                        kb.vertex_group = vgrp
                        kb.mute = kmute
                for kname, _v, _mn, _mx, rel_name, _vg, _mt, _buf in prev_keys:
                    if rel_name and kname in cur_sk.key_blocks and rel_name in cur_sk.key_blocks:
                        if _is_angelo_foot_key(kname):
                            cur_sk.key_blocks[kname].relative_key = cur_sk.key_blocks[rel_name]
                for dp, was_muted, expr, vspecs in prev_drivers:
                    m = re.search(r'key_blocks\["(.+)"\]\.value', dp)
                    if m:
                        kn = m.group(1).replace('\\"', '"').replace('\\\\', '\\')
                        if kn in cur_sk.key_blocks:
                            _add_native_driver(cur_sk, kn, expr, vspecs, mute=was_muted)
                ad_now = getattr(cur_sk, "animation_data", None)
                if prev_action is None:
                    if ad_now is not None and ad_now.action is not None:
                        orphan = ad_now.action
                        ad_now.action = None
                        if orphan.users == 0:
                            bpy.data.actions.remove(orphan)
                else:
                    ad_now = ad_now or cur_sk.animation_data_create()
                    ad_now.action = prev_action
                    slot = None
                    if prev_slot_name and hasattr(prev_action, "slots"):
                        slot = next((s for s in prev_action.slots if s.name_display == prev_slot_name), None)
                    if slot is not None:
                        ad_now.action_slot = slot
                    if prev_fcurves:
                        bag = anim_channels.bottom_channelbag(cur_sk, ensure=True, slot=slot)
                        coll = bag.fcurves if bag is not None else prev_action.fcurves
                        for dp, aidx, was_muted, pts in prev_fcurves:
                            fc = coll.find(dp, index=aidx) or coll.new(data_path=dp, index=aidx, group_name="Angelo Foot Contact")
                            if hasattr(fc.keyframe_points, "clear"):
                                fc.keyframe_points.clear()
                            fc.keyframe_points.add(len(pts))
                            for i, (fx, fy, interp, hl, hr, hl_co, hr_co) in enumerate(pts):
                                kp = fc.keyframe_points[i]
                                kp.co = (fx, fy)
                                kp.interpolation = interp
                                kp.handle_left_type = hl
                                kp.handle_right_type = hr
                                kp.handle_left.x, kp.handle_left.y = hl_co
                                kp.handle_right.x, kp.handle_right.y = hr_co
                            fc.mute = was_muted
                            fc.update()
        if had_prop:
            obj.data[FOOT_CONTACT_PROP] = prev_prop
        elif FOOT_CONTACT_PROP in obj.data:
            del obj.data[FOOT_CONTACT_PROP]
        obj.data.update()

    uj.append(_rollback)
