# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transactional hair groom (POLY/NURBS/BEZIER shape-key FCurves, drivers, slider bounds & CURVES) rollback helpers."""


def _snapshot_sk_drivers(ad):
    if ad is None:
        return []
    from ..ipc_refine.anim_backup import serialize_fcurve
    out = []
    for fc in (getattr(ad, "drivers", None) or ()):
        drv = getattr(fc, "driver", None)
        if drv is None:
            continue
        vs = [{
            "name": str(v.name), "type": str(v.type),
            "targets": [{
                "id_type": str(getattr(tg, "id_type", "OBJECT")), "id": getattr(tg, "id", None),
                "data_path": str(getattr(tg, "data_path", "")), "bone_target": str(getattr(tg, "bone_target", "")),
                "transform_type": str(getattr(tg, "transform_type", "LOC_X")),
                "transform_space": str(getattr(tg, "transform_space", "WORLD_SPACE")),
                "rotation_mode": str(getattr(tg, "rotation_mode", "AUTO")),
                "context_property": getattr(tg, "context_property", None),
                "use_fallback_value": getattr(tg, "use_fallback_value", None),
                "fallback_value": getattr(tg, "fallback_value", None),
            } for tg in (getattr(v, "targets", None) or ())]
        } for v in (getattr(drv, "variables", None) or ())]
        out.append({
            "data_path": str(fc.data_path), "array_index": int(getattr(fc, "array_index", 0)),
            "mute": bool(getattr(fc, "mute", False)), "type": str(getattr(drv, "type", "SCRIPTED")),
            "expression": str(getattr(drv, "expression", "")), "use_self": bool(getattr(drv, "use_self", False)),
            "variables": vs, "fcurve": serialize_fcurve(fc),
        })
    return out


def _restore_sk_action_and_drivers(sks, sk_snap):
    """Restore snapshotted Action FCurves in-place AND shape-key Drivers cleanly on Blender 5.3."""
    from ..ipc_refine.anim_backup import populate_fcurve
    ad = getattr(sks, "animation_data", None)
    orig_act = sk_snap.get("action")
    orig_slot = sk_snap.get("action_slot")
    orig_slot_h = sk_snap.get("action_slot_handle")
    anim_rec = sk_snap.get("anim_rec")
    drv_snaps = sk_snap.get("drivers") or ()
    if (orig_act is not None or drv_snaps) and ad is None and hasattr(sks, "animation_data_create"):
        ad = sks.animation_data_create()
    if ad is not None:
        cur_slot_h = getattr(getattr(ad, "action_slot", None), "handle", None)
        ad.action = orig_act
        if orig_act is not None and hasattr(ad, "action_slot"):
            try: ad.action_slot = orig_slot
            except Exception: pass
        if orig_act is not None:
            if hasattr(orig_act, "layers") and len(orig_act.layers) > 0:
                pre_shs = set(sk_snap.get("pre_slot_handles") or ())
                target_hs = (
                    {orig_slot_h} if orig_slot_h is not None
                    else ({cur_slot_h} if (cur_slot_h is not None and cur_slot_h not in pre_shs) else set())
                )
                for lay in orig_act.layers:
                    for st in getattr(lay, "strips", ()):
                        for cb in getattr(st, "channelbags", ()):
                            cb_h = getattr(cb, "slot_handle", None)
                            if target_hs and cb_h not in target_hs: continue
                            if not target_hs and orig_slot_h is None and cb_h in pre_shs: continue
                            for fc in list(getattr(cb, "fcurves", ())): cb.fcurves.remove(fc)
                # Remove any newly allocated slots created during failed rebake when Action originally had no slot!
                if orig_slot is None and hasattr(orig_act, "slots"):
                    for sl_new in list(orig_act.slots):
                        if getattr(sl_new, "handle", None) not in pre_shs:
                            try: orig_act.slots.remove(sl_new)
                            except Exception: pass
                if isinstance(anim_rec, dict):
                    slot_use = orig_slot or getattr(ad, "action_slot", None)
                    if slot_use is None and hasattr(orig_act, "slots"):
                        slot_use = orig_act.slots.new(id_type="KEY", name=sks.name); ad.action_slot = slot_use
                    lrecs = anim_rec.get("layers") or [{"name": "Layer", "fcurves": anim_rec.get("fcurves") or ()}]
                    for li, lrec in enumerate(lrecs):
                        lay = orig_act.layers[li] if li < len(orig_act.layers) else orig_act.layers.new(str(lrec.get("name") or f"Layer{li}"))
                        strip = lay.strips[0] if len(lay.strips) > 0 else lay.strips.new(type="KEYFRAME")
                        if hasattr(strip, "channelbag") and slot_use is not None:
                            fcs_t = strip.channelbag(slot_use, ensure=True).fcurves
                            for frec in (lrec.get("fcurves") or ()):
                                populate_fcurve(fcs_t.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)
            elif hasattr(orig_act, "fcurves"):
                for fc in list(orig_act.fcurves): orig_act.fcurves.remove(fc)
                if isinstance(anim_rec, dict):
                    for frec in (anim_rec.get("fcurves") or ()):
                        populate_fcurve(orig_act.fcurves.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)
        for dfc in list(getattr(ad, "drivers", ()) or ()):
            try: ad.drivers.remove(dfc)
            except Exception: pass
        for drec in drv_snaps:
            idx_d = int(drec.get("array_index", 0))
            try:
                fc_d = sks.driver_add(drec["data_path"], idx_d)
            except TypeError:
                try: fc_d = sks.driver_add(drec["data_path"])
                except Exception: continue
            except Exception:
                continue
            if isinstance(fc_d, (list, tuple)):
                fc_d = fc_d[idx_d] if 0 <= idx_d < len(fc_d) else (fc_d[0] if fc_d else None)
            if fc_d is None:
                continue
            fc_d.mute = bool(drec.get("mute", False))
            drv = fc_d.driver
            drv.type = drec["type"]; drv.expression = drec["expression"]; drv.use_self = bool(drec.get("use_self", False))
            for vrec in (drec.get("variables") or ()):
                v = drv.variables.new(); v.name = vrec["name"]; v.type = vrec["type"]
                for ti, tgrec in enumerate(vrec.get("targets") or ()):
                    if ti >= len(v.targets): break
                    tg = v.targets[ti]
                    for ak in ("id_type", "id", "data_path", "bone_target", "transform_type", "transform_space", "rotation_mode", "context_property", "use_fallback_value", "fallback_value"):
                        if hasattr(tg, ak) and tgrec.get(ak) is not None:
                            try: setattr(tg, ak, tgrec[ak])
                            except Exception: pass
            if isinstance(drec.get("fcurve"), dict):
                for kp_old in list(getattr(fc_d, "keyframe_points", ()) or ())[::-1]:
                    try: fc_d.keyframe_points.remove(kp_old)
                    except Exception: pass
                for m_old in list(getattr(fc_d, "modifiers", ()) or ()):
                    try: fc_d.modifiers.remove(m_old)
                    except Exception: pass
                populate_fcurve(fc_d, drec["fcurve"])


def snapshot_hair_state(h_obj):
    """Snapshot ALL hair groom curve data (POLY/NURBS/BEZIER, shape-key FCurves/drivers/mute/relative_key, CURVES & props)."""
    me = getattr(h_obj, "data", None)
    if me is None:
        return None
    pts_snap, sk_snap = None, None
    if getattr(h_obj, "type", "") == "CURVE" and hasattr(me, "splines"):
        spl_data = []
        for i, sp in enumerate(me.splines):
            st = str(getattr(sp, "type", "POLY"))
            if st == "BEZIER":
                bpts = [(tuple(p.co), tuple(p.handle_left), tuple(p.handle_right),
                         str(getattr(p, "handle_left_type", "FREE")), str(getattr(p, "handle_right_type", "FREE")),
                         getattr(p, "radius", None), getattr(p, "tilt", None))
                        for p in sp.bezier_points]
                spl_data.append((i, "BEZIER", bpts))
            else:
                spl_data.append((i, st, [(tuple(pt.co), getattr(pt, "radius", None), getattr(pt, "tilt", None)) for pt in sp.points]))
        pts_snap = ("CURVE", spl_data)
        sks = getattr(me, "shape_keys", None)
        if sks is not None:
            from ..ipc_refine.anim_backup import serialize_sk_anim
            kbs = []
            for kb in sks.key_blocks:
                kpts = [(tuple(d.co), getattr(d, "radius", None), getattr(d, "tilt", None),
                         tuple(d.handle_left) if hasattr(d, "handle_left") else None,
                         tuple(d.handle_right) if hasattr(d, "handle_right") else None) for d in kb.data]
                rk = getattr(kb, "relative_key", None)
                kbs.append((kb.name, float(kb.value), bool(getattr(kb, "mute", False)),
                            (rk.name if rk is not None else ""), float(getattr(kb, "slider_min", 0.0)),
                            float(getattr(kb, "slider_max", 1.0)), kpts))
            ad = getattr(sks, "animation_data", None)
            act_s = getattr(ad, "action", None) if ad is not None else None
            slot = getattr(ad, "action_slot", None) if ad is not None else None
            # Unassigned slot on a Blender 5.3 layered Action owns ZERO FCurves (never serialize other objects' slots!).
            unassigned_layered = bool(act_s is not None and hasattr(act_s, "layers") and len(act_s.layers) > 0 and slot is None)
            sk_snap = {
                "had_sk": True, "blocks": kbs, "action": act_s, "action_slot": slot,
                "action_slot_handle": getattr(slot, "handle", None),
                "pre_slot_handles": [getattr(s, "handle", None) for s in (getattr(act_s, "slots", None) or ())],
                "anim_rec": (None if unassigned_layered else serialize_sk_anim(sks)), "drivers": _snapshot_sk_drivers(ad),
            }
        else:
            sk_snap = {"had_sk": False}
    elif getattr(h_obj, "type", "") == "CURVES" and hasattr(me, "points") and hasattr(me.points, "foreach_get"):
        import numpy as np
        n = len(me.points)
        buf = np.empty(n * 3, dtype=np.float32)
        me.points.foreach_get("position", buf)
        pts_snap = ("CURVES", buf)
    from ..ipc_refine.backup import snapshot_angelo_props
    return {"obj": h_obj, "pts": pts_snap, "sk": sk_snap, "props": snapshot_angelo_props(h_obj), "data_props": snapshot_angelo_props(me)}


def restore_hair_snapshot(snap):
    """Restore snapshotted hair groom cleanly (CURVE slider bounds, FCurves, drivers, mute, relative_key + modern CURVES)."""
    if not snap:
        return
    h_obj, pts, sk_snap = snap["obj"], snap["pts"], snap.get("sk")
    me = getattr(h_obj, "data", None)
    if me is None:
        return
    if pts is not None:
        kind, payload = pts
        if kind == "CURVE" and hasattr(me, "splines"):
            for i, st, coords in payload:
                if not (0 <= i < len(me.splines)): continue
                sp = me.splines[i]
                if st == "BEZIER":
                    for pt, (co, hl, hr, hlt, hrt, rad, tlt) in zip(sp.bezier_points, coords):
                        pt.handle_left_type = hlt; pt.handle_right_type = hrt
                        pt.co = co; pt.handle_left = hl; pt.handle_right = hr
                        if rad is not None and hasattr(pt, "radius"): pt.radius = rad
                        if tlt is not None and hasattr(pt, "tilt"): pt.tilt = tlt
                else:
                    for pt, (co, rad, tlt) in zip(sp.points, coords):
                        pt.co = co
                        if rad is not None and hasattr(pt, "radius"): pt.radius = rad
                        if tlt is not None and hasattr(pt, "tilt"): pt.tilt = tlt
            if isinstance(sk_snap, dict):
                sks = getattr(me, "shape_keys", None)
                if not sk_snap.get("had_sk"):
                    if sks is not None and hasattr(h_obj, "shape_key_remove"):
                        for kb in list(sks.key_blocks)[::-1]: h_obj.shape_key_remove(kb)
                elif sk_snap.get("had_sk"):
                    from ..ipc_refine.anim_backup import apply_sk_props
                    blocks = sk_snap.get("blocks", ())
                    if sks is None and blocks and hasattr(h_obj, "shape_key_add"):
                        h_obj.shape_key_add(name=blocks[0][0], from_mix=False)
                        sks = getattr(me, "shape_keys", None)
                    if sks is not None:
                        orig_names = {b[0] for b in blocks}
                        for kb in list(sks.key_blocks)[::-1]:
                            if kb.name not in orig_names: h_obj.shape_key_remove(kb)
                        for nm, val, mute, _rel_nm, smin, smax, dpts in blocks:
                            kb = sks.key_blocks.get(nm) or h_obj.shape_key_add(name=nm, from_mix=False)
                            apply_sk_props(kb, {"slider_min": smin, "slider_max": smax, "value": val, "mute": mute})
                            for d, (co, rad, tlt, hl, hr) in zip(kb.data, dpts):
                                d.co = co
                                if rad is not None and hasattr(d, "radius"): d.radius = rad
                                if tlt is not None and hasattr(d, "tilt"): d.tilt = tlt
                                if hl is not None and hasattr(d, "handle_left"): d.handle_left = hl
                                if hr is not None and hasattr(d, "handle_right"): d.handle_right = hr
                        for nm, _val, _mute, rel_nm, _smin, _smax, _dpts in blocks:
                            if rel_nm and nm in sks.key_blocks and rel_nm in sks.key_blocks:
                                try: sks.key_blocks[nm].relative_key = sks.key_blocks[rel_nm]
                                except Exception: pass
                        _restore_sk_action_and_drivers(sks, sk_snap)
        elif kind == "CURVES" and hasattr(me, "points") and len(me.points) * 3 == len(payload):
            me.points.foreach_set("position", payload)
            if hasattr(me, "update"): me.update()
            elif hasattr(me, "update_tag"): me.update_tag()
    from ..ipc_refine.backup import restore_angelo_props
    restore_angelo_props(h_obj, snap["props"])
    restore_angelo_props(me, snap["data_props"])
