# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV-pin, sim shape-key rollback & garment seam/fastener metadata transfer helpers for Adaptive IPC."""

import json

import numpy as np

from .spec import COARSE_BACKUP_PROP, REFINE_META_PROP


def read_uv_pin_per_tri(mesh, bm_tri, uv_names):
    """Snapshot per-triangle UV pin flags from Blender 5.3 ``.pn.<UVMap>`` CORNER/BOOLEAN attributes."""
    out = {}
    for uvn, _act, _act_r in uv_names:
        pn_name = f".pn.{uvn}"
        pn_a = mesh.attributes.get(pn_name)
        if pn_a is None or str(pn_a.domain) != "CORNER" or str(pn_a.data_type) != "BOOLEAN":
            continue
        pn_lay = bm_tri.loops.layers.bool.get(pn_name)
        if pn_lay is None:
            continue
        out[uvn] = [{int(l.vert.index): bool(l[pn_lay]) for l in f.loops} for f in bm_tri.faces]
    return out


def transfer_uv_pins(mesh, uv_pin_per_tri, parent_tri, mid_parents):
    """Transfer ``.pn.<UVMap>`` UV pin flags onto refined child loops (midpoint pinned iff both endpoints pinned)."""
    n_l = len(mesh.loops)
    for uvn, tri_pins in (uv_pin_per_tri or {}).items():
        pn_name = f".pn.{uvn}"
        old_a = mesh.attributes.get(pn_name)
        if old_a is not None:
            mesh.attributes.remove(old_a)
        a_new = mesh.attributes.new(name=pn_name, type="BOOLEAN", domain="CORNER")
        dst = np.zeros(n_l, dtype=np.bool_)
        for new_ti, poly in enumerate(mesh.polygons):
            pti = int(parent_tri[new_ti]) if new_ti < len(parent_tri) else 0
            pmap = tri_pins[pti] if 0 <= pti < len(tri_pins) else {}
            for li in poly.loop_indices:
                vi = int(mesh.loops[li].vertex_index)
                if vi in pmap:
                    dst[li] = bool(pmap[vi])
                elif vi in mid_parents:
                    pa, pb = mid_parents[vi]
                    dst[li] = bool(pmap.get(pa, False) and pmap.get(pb, False))
        a_new.data.foreach_set("value", dst)


def pair_ab(p):
    """Extract vertex pair ``(a, b)`` from list/tuple ``[a, b, ...]`` or dict ``{'a','b'}`` / ``{'button_vert','hole_vert'}``."""
    if isinstance(p, (list, tuple)) and len(p) >= 2: return int(p[0]), int(p[1])
    if isinstance(p, dict):
        if "a" in p and "b" in p: return int(p["a"]), int(p["b"])
        if "button_vert" in p and "hole_vert" in p: return int(p["button_vert"]), int(p["hole_vert"])
    return None


def pair_kind(p, fallback=""):
    """Extract inline seam/closure kind from dict or 3-element list/tuple entry."""
    if isinstance(p, dict):
        dflt = "BUTTON" if ("button_vert" in p and "hole_vert" in p) else fallback
        return str(p.get("kind") or p.get("seam_kind") or dflt).upper()
    if isinstance(p, (list, tuple)) and len(p) >= 3 and isinstance(p[2], str): return p[2].upper()
    return str(fallback).upper()


def merge_non_sim_fcurves(sk, orig_action_ref):
    """Preserve non-sim artist FCurves & multi-layer Action semantics alongside baked sim FCurves without mutating orig_act."""
    from .anim_backup import is_sim_shape_key_path, iter_action_fcurves, populate_fcurve, serialize_fcurve
    if sk is None or not isinstance(orig_action_ref, tuple) or len(orig_action_ref) != 2 or orig_action_ref[0] is None:
        return
    orig_act, orig_slot = orig_action_ref
    orig_slot_h = getattr(orig_slot, "handle", None)
    has_artist = any(not is_sim_shape_key_path(getattr(fc, "data_path", "")) for fc in iter_action_fcurves(orig_act, slot_handle=orig_slot_h))
    if not has_artist:
        return
    ad = sk.animation_data or sk.animation_data_create()
    cur_act = getattr(ad, "action", None)
    if cur_act is None:
        ad.action = orig_act
        if orig_slot is not None and hasattr(ad, "action_slot"):
            try: ad.action_slot = orig_slot
            except Exception: pass
        return
    if cur_act == orig_act:
        return
    cur_slot = getattr(ad, "action_slot", None)
    cur_slot_h = getattr(cur_slot, "handle", None)
    # Preferred lossless path (live Blender 5.3 Action): clone orig_act so ALL layers/influences/mute/solo/mix_mode stay exact!
    if hasattr(orig_act, "copy") and callable(orig_act.copy):
        sim_fcs = [serialize_fcurve(fc) for fc in iter_action_fcurves(cur_act, slot_handle=cur_slot_h) if is_sim_shape_key_path(getattr(fc, "data_path", ""))]
        merged = orig_act.copy()
        orig_ident = getattr(orig_slot, "identifier", None)
        m_slot = None
        if hasattr(merged, "slots"):
            for sl in merged.slots:
                if (orig_slot_h is not None and getattr(sl, "handle", None) == orig_slot_h) or (orig_ident and getattr(sl, "identifier", None) == orig_ident):
                    m_slot = sl; break
            if m_slot is None:
                m_slot = next((sl for sl in merged.slots if getattr(sl, "target_id_type", "") == "KEY"), None) or merged.slots.new(id_type="KEY", name=sk.name)
        m_slot_h = getattr(m_slot, "handle", None)
        if hasattr(merged, "layers"):
            any_solo = any(bool(getattr(lay, "solo", False)) and not bool(getattr(lay, "mute", False)) for lay in merged.layers)
            for lay in merged.layers:
                for st in getattr(lay, "strips", ()):
                    for cb in getattr(st, "channelbags", ()):
                        if m_slot_h is not None and getattr(cb, "slot_handle", None) != m_slot_h: continue
                        for fc in [c for c in list(getattr(cb, "fcurves", ())) if is_sim_shape_key_path(getattr(c, "data_path", ""))]:
                            cb.fcurves.remove(fc)
            if sim_fcs:
                sim_lay = merged.layers.new("AngeloSim")
                for ak, av in (("influence", 1.0), ("mix_mode", "REPLACE"), ("mute", False), ("solo", any_solo)):
                    if hasattr(sim_lay, ak):
                        try: setattr(sim_lay, ak, av)
                        except Exception: pass
                cb_sim = sim_lay.strips.new(type="KEYFRAME").channelbag(m_slot, ensure=True)
                for frec in sim_fcs:
                    populate_fcurve(cb_sim.fcurves.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)
        elif hasattr(merged, "fcurves"):
            for fc in [c for c in list(merged.fcurves) if is_sim_shape_key_path(getattr(c, "data_path", ""))]:
                merged.fcurves.remove(fc)
            for frec in sim_fcs:
                populate_fcurve(merged.fcurves.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)
        ad.action = merged
        if m_slot is not None and hasattr(ad, "action_slot"):
            try: ad.action_slot = m_slot
            except Exception: pass
        _remove_orphan_action(cur_act, keep=merged)
        return
    # Fallback for mock Actions without .copy(): preserve EVERY layer (including empty & unmuted-solo semantics)!
    if hasattr(orig_act, "layers") and hasattr(cur_act, "layers"):
        if cur_slot is None and hasattr(cur_act, "slots"):
            cur_slot = cur_act.slots.new(id_type="KEY", name=sk.name); ad.action_slot = cur_slot
        any_solo = any(bool(getattr(l, "solo", False)) and not bool(getattr(l, "mute", False)) for l in orig_act.layers)
        if any_solo and len(cur_act.layers) > 0 and hasattr(cur_act.layers[0], "solo"):
            try: cur_act.layers[0].solo = True
            except Exception: pass
        for orig_lay in orig_act.layers:
            lfcs = []
            for st in getattr(orig_lay, "strips", ()):
                for cb in getattr(st, "channelbags", ()):
                    if orig_slot_h is not None and getattr(cb, "slot_handle", None) != orig_slot_h: continue
                    lfcs.extend(serialize_fcurve(fc) for fc in getattr(cb, "fcurves", ()) if not is_sim_shape_key_path(getattr(fc, "data_path", "")))
            dst_lay = cur_act.layers.new(str(getattr(orig_lay, "name", "ArtistLayer")))
            for ak in ("influence", "mix_mode", "mute", "solo"):
                if hasattr(orig_lay, ak) and hasattr(dst_lay, ak):
                    try: setattr(dst_lay, ak, getattr(orig_lay, ak))
                    except Exception: pass
            if lfcs:
                dst_st = dst_lay.strips[0] if len(getattr(dst_lay, "strips", ())) > 0 else dst_lay.strips.new(type="KEYFRAME")
                if hasattr(dst_st, "channelbag"):
                    fcs_t = dst_st.channelbag(cur_slot, ensure=True).fcurves
                    for frec in lfcs:
                        populate_fcurve(fcs_t.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)
    elif hasattr(cur_act, "fcurves"):
        existing_keys = {(str(getattr(c, "data_path", "")), int(getattr(c, "array_index", 0))) for c in list(cur_act.fcurves)}
        for fc_o in iter_action_fcurves(orig_act, slot_handle=orig_slot_h):
            if is_sim_shape_key_path(getattr(fc_o, "data_path", "")): continue
            frec = serialize_fcurve(fc_o)
            key = (frec["data_path"], int(frec.get("array_index", 0)))
            if key not in existing_keys:
                populate_fcurve(cur_act.fcurves.new(data_path=key[0], index=key[1]), frec); existing_keys.add(key)


def _remove_orphan_action(act, keep=None):
    if act is None:
        return
    try:
        if act != keep and getattr(act, "users", 1) == 0:
            import bpy
            bpy.data.actions.remove(act)
    except Exception:
        pass


def snapshot_sim_shape_keys(obj):
    """Snapshot all pre-existing Angelo sim playback shape keys & their Action/FCurves for lossless early-exit restore."""
    from .anim_backup import is_sim_shape_key_name, serialize_sk_anim
    sks = obj.data.shape_keys if (obj is not None and obj.data is not None) else None
    if sks is None:
        return {"had_sk": False, "keys": [], "sk_anim": None}
    n_v = len(obj.data.vertices)
    keys = []
    for kb in sks.key_blocks:
        if is_sim_shape_key_name(kb.name):
            buf = np.empty(n_v * 3, dtype=np.float32)
            if n_v > 0:
                kb.data.foreach_get("co", buf)
            keys.append({
                "name": kb.name, "coords": buf, "value": float(kb.value),
                "slider_min": float(kb.slider_min), "slider_max": float(kb.slider_max),
                "mute": bool(kb.mute), "interpolation": str(kb.interpolation),
                "vertex_group": str(kb.vertex_group),
                "relative_key": (kb.relative_key.name if kb.relative_key is not None else ""),
            })
    rel_map = {kb.name: kb.relative_key.name for kb in sks.key_blocks if kb.relative_key is not None}
    return {"had_sk": True, "keys": keys, "rel_map": rel_map, "sk_anim": serialize_sk_anim(sks)}


def restore_sim_shape_keys(obj, snap, *, orig_action_ref=None):
    """Remove temporary scratch sim keys and restore pre-existing AngeloSim_F* keys, relative_key graph & Action verbatim."""
    from .anim_backup import apply_sk_props, is_sim_shape_key_name, restore_sk_anim
    if obj is None or obj.data is None or not isinstance(snap, dict):
        return
    sks = obj.data.shape_keys
    if sks is None:
        return
    for kb in [k for k in list(sks.key_blocks) if is_sim_shape_key_name(k.name)]:
        obj.shape_key_remove(kb)
    created = []
    for krec in (snap.get("keys") or ()):
        kb = obj.shape_key_add(name=krec["name"], from_mix=False)
        apply_sk_props(kb, krec)
        if len(kb.data) * 3 == len(krec["coords"]):
            kb.data.foreach_set("co", krec["coords"])
        created.append((kb, krec["relative_key"]))
    sks = obj.data.shape_keys
    if sks is not None:
        for kb, rname in created:
            if rname and rname in sks.key_blocks:
                kb.relative_key = sks.key_blocks[rname]
        for kname, rname in (snap.get("rel_map") or {}).items():
            if kname in sks.key_blocks and rname in sks.key_blocks:
                sks.key_blocks[kname].relative_key = sks.key_blocks[rname]
        orig_act, orig_slot = orig_action_ref if (isinstance(orig_action_ref, tuple) and len(orig_action_ref) == 2) else (None, None)
        ad_cur = getattr(sks, "animation_data", None)
        prev_tmp = getattr(ad_cur, "action", None) if ad_cur is not None else None
        if orig_act is not None:
            ad = sks.animation_data or sks.animation_data_create()
            ad.action = orig_act
            if orig_slot is not None and hasattr(ad, "action_slot"):
                try:
                    ad.action_slot = orig_slot
                except Exception:
                    pass
            _remove_orphan_action(prev_tmp, keep=orig_act)
        elif snap.get("sk_anim"):
            restore_sk_anim(sks, snap["sk_anim"])
            _remove_orphan_action(prev_tmp)
        else:
            if ad_cur is not None and prev_tmp is not None:
                ad_cur.action = None
                _remove_orphan_action(prev_tmp)


def rollback_failed_transfer(
    obj, pre_blob, orig_backup_val, orig_rmeta_val, *, restore_fn, orig_action_ref=None, orig_angelo_props=None,
):
    """Atomically roll back a failed refinement transfer; if rollback itself fails, clean scratch metadata, preserve recovery blob & raise."""
    if obj is None or obj.data is None or pre_blob is None:
        return
    obj.data[COARSE_BACKUP_PROP] = pre_blob
    restored_ok = False
    rb_exc = None
    try:
        restore_fn(obj, force=True)
        restored_ok = True
    except Exception as exc:
        rb_exc = exc
    finally:
        if restored_ok:
            if orig_backup_val is not None:
                obj.data[COARSE_BACKUP_PROP] = orig_backup_val
            elif COARSE_BACKUP_PROP in obj.data:
                del obj.data[COARSE_BACKUP_PROP]
            if orig_rmeta_val is not None:
                obj.data[REFINE_META_PROP] = orig_rmeta_val
            elif REFINE_META_PROP in obj.data:
                del obj.data[REFINE_META_PROP]
            if isinstance(orig_action_ref, tuple) and len(orig_action_ref) == 2 and orig_action_ref[0] is not None:
                sks = getattr(obj.data, "shape_keys", None)
                if sks is not None:
                    ad = sks.animation_data or sks.animation_data_create()
                    tmp_act = getattr(ad, "action", None)
                    ad.action = orig_action_ref[0]
                    if orig_action_ref[1] is not None and hasattr(ad, "action_slot"):
                        try: ad.action_slot = orig_action_ref[1]
                        except Exception: pass
                    _remove_orphan_action(tmp_act, keep=orig_action_ref[0])
        else:
            # Rollback failed: restore pre-pass angelo_* metadata FIRST, then preserve recovery backup for force=True!
            if orig_angelo_props is not None:
                from .backup import restore_angelo_props
                try: restore_angelo_props(obj.data, orig_angelo_props)
                except Exception: pass
            obj.data[COARSE_BACKUP_PROP] = orig_backup_val if orig_backup_val is not None else pre_blob
            if orig_rmeta_val is not None:
                obj.data[REFINE_META_PROP] = orig_rmeta_val
            elif REFINE_META_PROP in obj.data:
                del obj.data[REFINE_META_PROP]
        obj.data.update()
    if rb_exc is not None:
        raise RuntimeError(
            f"Refinement transfer failed AND automatic rollback failed ({rb_exc}); "
            f"recovery backup preserved on {obj.name!r} for force=True restore"
        ) from rb_exc


from .meta_transfer import (  # noqa: E402, F401
    remap_barycentric_to_child_tri,
    update_garment_metadata,
)
