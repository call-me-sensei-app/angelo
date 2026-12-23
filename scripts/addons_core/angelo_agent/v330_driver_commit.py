# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Channel-scoped, lossless commit and rollback for Angelo v3.3.0 staged drivers."""

import contextlib

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from . import driver_rules
from .program_jobs import ProgramError
from .program_transfers import _live_id

_SKIP_FMOD = frozenset({"rna_type", "type", "active", "show_expanded"})
_FMOD_FIRST = ("mode", "poly_order", "use_restricted_range", "use_influence")
_KP_ATTRS = ("interpolation", "easing", "back", "amplitude", "period", "handle_left_type", "handle_right_type")
_LIM_BOOLS = ("use_min_x", "use_max_x", "use_min_y", "use_max_y")
_LIM_VALS = ("min_x", "max_x", "min_y", "max_y")


def record_touched_channels(extras, target_key, channels):
    """Record deduplicated JSON-safe ``[data_path, array_index]`` channels touched by ``driver_set``."""
    bucket = extras.setdefault("v330_touched_driver_channels", {}).setdefault(str(target_key), [])
    seen = {(str(dp), int(idx)) for dp, idx in bucket}
    for dp, idx in channels:
        key = (str(dp), int(idx))
        if key not in seen:
            seen.add(key); bucket.append([key[0], key[1]])


def remove_matching_drivers(obj, dpath, idx):
    """Remove existing driver F-curves matching ``(dpath, idx)`` (or all indices if ``idx < 0``)."""
    anim = getattr(obj, "animation_data", None)
    if anim is None: return []
    removed = []
    for fc in list(anim.drivers):
        if fc.data_path == dpath and (idx < 0 or int(fc.array_index) == idx):
            removed.append((fc.data_path, int(fc.array_index))); anim.drivers.remove(fc)
    return removed


def _copy_val(val):
    if val is None or isinstance(val, (bool, int, float, str)): return val
    try: return [float(x) if isinstance(x, float) else x for x in val]
    except TypeError: return val


def _snapshot_fmodifiers(fc):
    mods = []
    for m in getattr(fc, "modifiers", None) or ():
        mtype = str(getattr(m, "type", ""))
        entry = {"type": mtype, "mute": bool(getattr(m, "mute", False))}
        if hasattr(m, "bl_rna"):
            for prop in m.bl_rna.properties:
                pid = prop.identifier
                if not prop.is_readonly and pid not in _SKIP_FMOD and prop.type not in ("COLLECTION", "POINTER"):
                    with contextlib.suppress(AttributeError, TypeError): entry[pid] = _copy_val(getattr(m, pid))
        else:
            if mtype == "GENERATOR":
                entry.update(mode=str(getattr(m, "mode", "POLYNOMIAL")), poly_order=int(getattr(m, "poly_order", 1)),
                             use_additive=bool(getattr(m, "use_additive", False)),
                             coefficients=[float(c) for c in (getattr(m, "coefficients", None) or ())])
            elif mtype == "LIMITS":
                entry.update({f: bool(getattr(m, f, False)) for f in _LIM_BOOLS}, **{f: float(getattr(m, f, 0.0)) for f in _LIM_VALS})
            for k, v in vars(m).items():
                if not k.startswith("_") and k not in entry and k not in _SKIP_FMOD and isinstance(v, (bool, int, float, str, list, tuple)):
                    entry[k] = _copy_val(v)
        if mtype == "ENVELOPE" and (cps := getattr(m, "control_points", None)) is not None:
            entry["control_points"] = [(float(cp.frame), float(cp.min), float(cp.max)) for cp in cps]
        mods.append(entry)
    return mods

def _restore_fmodifiers(lfc, mods):
    if not hasattr(lfc, "modifiers"): return
    for old_m in list(lfc.modifiers): lfc.modifiers.remove(old_m)
    for mspec in mods or ():
        mtype = mspec["type"]
        lm = lfc.modifiers.new(type=mtype); lm.mute = bool(mspec.get("mute", False))
        keys = [k for k in _FMOD_FIRST if k in mspec] + [k for k in mspec if k not in _FMOD_FIRST and k not in ("type", "mute", "control_points")]
        for k in keys:
            val = mspec[k]
            if isinstance(val, list) and (cur := getattr(lm, k, None)) is not None and hasattr(cur, "__len__") and hasattr(cur, "__setitem__"):
                for ci, cval in enumerate(val):
                    if ci < len(cur): cur[ci] = float(cval) if isinstance(cval, (int, float)) and not isinstance(cval, bool) else cval
            else:
                with contextlib.suppress(AttributeError, TypeError, ValueError): setattr(lm, k, list(val) if isinstance(val, list) else val)
        if mtype == "ENVELOPE" and mspec.get("control_points") and hasattr(lm, "control_points"):
            for old_cp in list(lm.control_points):
                with contextlib.suppress(AttributeError, RuntimeError): lm.control_points.remove(old_cp)
            for frame, cmin, cmax in mspec["control_points"]:
                cp = lm.control_points.add(frame); cp.min, cp.max = cmin, cmax

def _snapshot_keyframes(fc):
    out = []
    for kp in getattr(fc, "keyframe_points", None) or ():
        item = {"co": (float(kp.co[0]), float(kp.co[1])), **{a: getattr(kp, a) for a in _KP_ATTRS if hasattr(kp, a)}}
        for h in ("handle_left", "handle_right"):
            if (hv := getattr(kp, h, None)) is not None: item[h] = (float(hv[0]), float(hv[1]))
        out.append(item)
    return out

def _restore_keyframes(lfc, kps):
    coll = getattr(lfc, "keyframe_points", None)
    if coll is None or not kps: return
    if hasattr(coll, "clear"): coll.clear()
    for row in kps:
        co = row["co"]
        kp = coll.insert(co[0], co[1], options={"FAST"}) if hasattr(coll, "insert") else coll.new(co[0], co[1])
        for attr in _KP_ATTRS + ("handle_left", "handle_right"):
            if attr in row and hasattr(kp, attr):
                with contextlib.suppress(AttributeError, TypeError, ValueError): setattr(kp, attr, row[attr])


def _snapshot_drivers(obj, channels=None):
    anim = getattr(obj, "animation_data", None)
    if anim is None: return False, []
    snaps = []
    for fc in anim.drivers:
        if channels is not None and (fc.data_path, int(fc.array_index)) not in channels: continue
        drv = fc.driver
        vlist = [{"name": v.name, "type": v.type, "targets": [{
            "id": t.id, "id_type": getattr(t, "id_type", "OBJECT"), "data_path": getattr(t, "data_path", ""),
            "bone_target": getattr(t, "bone_target", ""), "transform_type": getattr(t, "transform_type", "LOC_X"),
            "transform_space": getattr(t, "transform_space", "WORLD_SPACE"), "rotation_mode": getattr(t, "rotation_mode", "AUTO"),
            **{opt: getattr(t, opt) for opt in ("context_property", "use_fallback_value", "fallback_value") if hasattr(t, opt)},
        } for t in v.targets]} for v in drv.variables]
        expr = ""
        if drv.type == "SCRIPTED":
            with contextlib.suppress(Exception): expr = drv.expression
        snap = {"data_path": fc.data_path, "array_index": int(fc.array_index), "type": drv.type, "expression": expr,
                "use_self": bool(getattr(drv, "use_self", False)), "mute": bool(getattr(fc, "mute", False)),
                "variables": vlist, "modifiers": _snapshot_fmodifiers(fc), "keyframes": _snapshot_keyframes(fc),
                **{opt: getattr(fc, opt) for opt in ("extrapolation", "auto_smoothing") if hasattr(fc, opt)}}
        snaps.append(snap)
    return True, snaps


def _restore_drivers(obj, had_anim, snaps, source_map=None, channels=None, preserve_use_self=True):
    anim = getattr(obj, "animation_data", None)
    if anim is not None:
        for fc in list(anim.drivers):
            if channels is None or (fc.data_path, int(fc.array_index)) in channels: anim.drivers.remove(fc)
    if not snaps and not had_anim:
        anim = getattr(obj, "animation_data", None)
        if (anim is not None and hasattr(obj, "animation_data_clear") and not list(getattr(anim, "drivers", ()))
                and getattr(anim, "action", None) is None and not (getattr(anim, "nla_tracks", None) or ())):
            obj.animation_data_clear()
        return
    mapping = source_map or {}
    for row in snaps:
        dp, idx = row["data_path"], int(row["array_index"])
        remove_matching_drivers(obj, dp, idx)
        try: lfc = obj.driver_add(dp, idx) if idx >= 0 else obj.driver_add(dp)
        except TypeError: lfc = obj.driver_add(dp)
        if isinstance(lfc, list): lfc = lfc[0]
        lfc.mute = bool(row["mute"])
        for opt in ("extrapolation", "auto_smoothing"):
            if opt in row and hasattr(lfc, opt):
                with contextlib.suppress(AttributeError, TypeError, ValueError): setattr(lfc, opt, row[opt])
        drv = lfc.driver
        drv.type, drv.use_self = row["type"], (bool(row.get("use_self", False)) if preserve_use_self else False)
        for old_v in list(drv.variables): drv.variables.remove(old_v)
        for vspec in row["variables"]:
            dv = drv.variables.new(); dv.name, dv.type = vspec["name"], vspec["type"]
            for st, lt in zip(vspec["targets"], dv.targets):
                if vspec["type"] == "SINGLE_PROP":
                    with contextlib.suppress(AttributeError, TypeError): lt.id_type = st["id_type"]
                lt.id = _live_id(st["id"], mapping)
                if vspec["type"] == "SINGLE_PROP": lt.data_path = st["data_path"]
                elif vspec["type"] == "CONTEXT_PROP":
                    if st.get("context_property") is not None:
                        with contextlib.suppress(AttributeError, TypeError): lt.context_property = st["context_property"]
                    lt.data_path = st.get("data_path", "")
                else:
                    if st.get("bone_target"): lt.bone_target = st["bone_target"]
                    for a in ("transform_type", "transform_space", "rotation_mode"):
                        with contextlib.suppress(AttributeError, TypeError): setattr(lt, a, st[a])
                for opt in ("use_fallback_value", "fallback_value"):
                    if opt in st and hasattr(lt, opt):
                        with contextlib.suppress(AttributeError, TypeError, ValueError): setattr(lt, opt, st[opt])
        if row["type"] == "SCRIPTED": drv.expression = row["expression"]
        _restore_keyframes(lfc, row.get("keyframes")); _restore_fmodifiers(lfc, row.get("modifiers"))
        if hasattr(lfc, "update"):
            with contextlib.suppress(Exception): lfc.update()


def _resolve_live(stage, originals, live_scene, ref):
    if not isinstance(ref, str): return None
    if isinstance(originals, dict) and ref in originals: return originals[ref]
    st_orig = getattr(stage, "originals", None)
    if isinstance(st_orig, dict) and ref in st_orig: return st_orig[ref]
    aliases = getattr(getattr(stage, "context", None), "aliases", {}) or {}
    if ref.startswith("$"): return aliases.get(ref) or aliases.get(ref.lstrip("$"))
    name = ref[6:] if ref.startswith("scene:") else ref
    if live_scene is not None and hasattr(live_scene.objects, "get") and (found := live_scene.objects.get(name)) is not None: return found
    return bpy.data.objects.get(name) if bpy is not None else None

def _resolve_staged(stage, ref):
    if not isinstance(ref, str): return None
    st_objs = getattr(stage, "objects", None) or {}
    if ref in st_objs: return st_objs[ref]
    aliases = getattr(getattr(stage, "context", None), "aliases", {}) or {}
    return (aliases.get(ref) or aliases.get(ref.lstrip("$"))) if ref.startswith("$") else None

def _build_source_map(stage, originals):
    smap, st_objs = dict(getattr(stage, "_v330_smap", None) or {}), getattr(stage, "objects", None) or {}
    for mapping in (originals, getattr(stage, "originals", None)):
        if not isinstance(mapping, dict): continue
        for k, v in mapping.items():
            if isinstance(k, int): smap.setdefault(k, v)
            elif isinstance(k, str) and k in st_objs and hasattr(st_objs[k], "session_uid"): smap.setdefault(int(st_objs[k].session_uid), v)
    for so in (getattr(getattr(stage, "context", None), "aliases", {}) or {}).values():
        if so is not None and hasattr(so, "session_uid"): smap.setdefault(int(so.session_uid), so)
    return smap


def apply_drivers(stage, originals, live_scene, undo_journal, field_journal=None):
    """Transfer ONLY touched driver channels from staged copies to live objects with lossless rollback."""
    _ = field_journal
    extras = getattr(stage, "extras", None) or {}
    raw_handles, touched_map = extras.get("v330_drivers") or (), extras.get("v330_touched_driver_channels") or {}
    handles = list(dict.fromkeys((list(raw_handles.keys()) if isinstance(raw_handles, dict) else list(raw_handles)) + list(touched_map.keys())))
    if not handles: return
    source_map = _build_source_map(stage, originals)
    for handle in handles:
        live_obj, staged_obj = _resolve_live(stage, originals, live_scene, handle), _resolve_staged(stage, handle)
        if live_obj is None or staged_obj is None: continue
        raw_ch = next((touched_map[k] for k in (handle, getattr(staged_obj, "name", None), getattr(live_obj, "name", None)) if k in touched_map), None)
        if raw_ch is not None:
            touched = frozenset((str(dp), int(idx)) for dp, idx in raw_ch)
        else:
            st_a, lv_a = getattr(staged_obj, "animation_data", None), getattr(live_obj, "animation_data", None)
            touched = frozenset((fc.data_path, int(fc.array_index)) for fc in (st_a.drivers if st_a else ())) or frozenset(
                (fc.data_path, int(fc.array_index)) for fc in (lv_a.drivers if lv_a else ()))
        if not touched: continue
        for sfc in (getattr(staged_obj, "animation_data", None).drivers if getattr(staged_obj, "animation_data", None) else ()):
            if (sfc.data_path, int(sfc.array_index)) in touched and (bad := driver_rules.problem(sfc, staged_obj)) is not None:
                raise ProgramError(f"driver_set refused non-native driver at commit: {bad}", code="UNSUPPORTED")
        had_anim, before_touched = _snapshot_drivers(live_obj, channels=touched)
        undo_journal.append(lambda o=live_obj, ha=had_anim, sn=before_touched, ch=touched: _restore_drivers(o, ha, sn, {}, channels=ch, preserve_use_self=True))
        _sh, desired = _snapshot_drivers(staged_obj, channels=touched)
        desired_expr = {(r["data_path"], int(r["array_index"])): r["expression"] for r in desired if r["type"] == "SCRIPTED"}
        _restore_drivers(live_obj, bool(desired) or had_anim, desired, source_map, channels=touched, preserve_use_self=False)
        for lfc in (getattr(live_obj, "animation_data", None).drivers if getattr(live_obj, "animation_data", None) else ()):
            ch_key = (lfc.data_path, int(lfc.array_index))
            if ch_key not in touched: continue
            if (bad := driver_rules.problem(lfc, live_obj)) is not None:
                raise ProgramError(f"driver_set live driver failed validation: {bad}", code="UNSUPPORTED")
            if lfc.driver.type == "SCRIPTED" and (
                bool(getattr(lfc.driver, "use_self", False)) or not bool(getattr(lfc.driver, "is_simple_expression", False))
                or lfc.driver.expression != desired_expr.get(ch_key)
            ):
                raise ProgramError("driver_set live SCRIPTED driver failed simple-expression verification", code="UNSUPPORTED")
        if hasattr(live_obj, "update_tag"): live_obj.update_tag()
