# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact built-in attribute classifier, animation digest hashing & shape-key playback backup for Adaptive IPC."""

import re

import numpy as np

from .spec import COARSE_BACKUP_PROP, REFINE_META_PROP

_SIM_SK_RE = re.compile(r"^(?:AngeloSim_F-?\d+|Angelo_Sim_F?-?\d+|Angelo_F-?\d+)$")
_SIM_SK_DP_RE = re.compile(r'key_blocks\[["\'](?:AngeloSim_F-?\d+|Angelo_Sim_F?-?\d+|Angelo_F-?\d+)["\']\]')

# Exact Blender 5.3 built-in mesh attributes (name, domain, data_type) — NEVER wildcard-skip unknown dot-prefixed attrs!
# Note: .sculpt_face_set (FACE/INT) is intentionally omitted so it is backed up, transferred & restored losslessly;
# obsolete .uv_seam (migrated to uv_seam in Blender 5.0.2+) is intentionally omitted so authored .uv_seam is refused!
BUILTIN_ATTR_SPECS = {
    ("position", "POINT"): ("FLOAT_VECTOR",),
    (".edge_verts", "EDGE"): ("INT32_2D",),
    (".corner_vert", "CORNER"): ("INT",),
    (".corner_edge", "CORNER"): ("INT",),
    ("material_index", "FACE"): ("INT",),
    ("sharp_face", "FACE"): ("BOOLEAN",),
    ("sharp_edge", "EDGE"): ("BOOLEAN",),
    ("uv_seam", "EDGE"): ("BOOLEAN",),
    (".select_vert", "POINT"): ("BOOLEAN",),
    (".select_edge", "EDGE"): ("BOOLEAN",),
    (".select_poly", "FACE"): ("BOOLEAN",),
    (".hide_vert", "POINT"): ("BOOLEAN",),
    (".hide_edge", "EDGE"): ("BOOLEAN",),
    (".hide_poly", "FACE"): ("BOOLEAN",),
    (".uv_select_vert", "CORNER"): ("BOOLEAN",),
    (".uv_select_edge", "CORNER"): ("BOOLEAN",),
    (".uv_select_face", "FACE"): ("BOOLEAN",),
}


def apply_sk_props(kb, rec):
    """Restore shape-key slider bounds BEFORE assigning value (avoids Blender RNA value clamping on extended ranges)."""
    cur_max = float(getattr(kb, "slider_max", 1.0))
    new_min = float(rec["slider_min"]) if "slider_min" in rec else float(getattr(kb, "slider_min", 0.0))
    new_max = float(rec["slider_max"]) if "slider_max" in rec else cur_max
    if new_max > cur_max:
        kb.slider_max = new_max
    kb.slider_min = new_min
    kb.slider_max = new_max
    kb.value = float(rec.get("value", 0.0))
    kb.mute = bool(rec.get("mute", False))
    if rec.get("interpolation"):
        kb.interpolation = str(rec["interpolation"])
    if rec.get("vertex_group"):
        kb.vertex_group = str(rec["vertex_group"])


def is_sim_shape_key_name(name):
    return bool(_SIM_SK_RE.match(str(name or "")))


def is_sim_shape_key_path(data_path):
    return bool(_SIM_SK_DP_RE.search(str(data_path or "")))


def attr_field_spec(data_type):
    if data_type == "FLOAT": return "value", 1, np.float32
    if data_type in ("INT", "INT8"): return "value", 1, np.int32
    if data_type == "BOOLEAN": return "value", 1, np.bool_
    if data_type == "FLOAT2": return "vector", 2, np.float32
    if data_type == "FLOAT_VECTOR": return "vector", 3, np.float32
    if data_type in ("FLOAT_COLOR", "BYTE_COLOR"): return "color", 4, np.float32
    return None, 0, None


def is_builtin_attr(mesh, attr):
    """Return True strictly for Blender's known built-in mesh attributes (exact name, domain & data_type)."""
    name, dom, dt = str(attr.name), str(attr.domain), str(attr.data_type)
    allowed = BUILTIN_ATTR_SPECS.get((name, dom))
    if allowed is not None and dt in allowed: return True
    if dom == "CORNER" and dt == "FLOAT2" and name in mesh.uv_layers: return True
    if dom == "CORNER" and dt == "BOOLEAN" and name.startswith(".pn.") and name[4:] in mesh.uv_layers: return True
    return False


def is_custom_attr(mesh, attr):
    return (not is_builtin_attr(mesh, attr)) and (attr_field_spec(attr.data_type)[0] is not None)


def is_unsupported_authored_attr(mesh, attr):
    """Return True for any non-built-in attribute that refinement cannot losslessly transfer/back up."""
    if is_builtin_attr(mesh, attr): return False
    if str(attr.domain) in ("EDGE", "CORNER"): return True
    return attr_field_spec(attr.data_type)[0] is None


def iter_action_fcurves(action, *, slot_handle=None):
    """Iterate fcurves across Blender 5.3 slotted actions and legacy action.fcurves."""
    if action is None:
        return ()
    out = []
    if hasattr(action, "layers"):
        for layer in action.layers:
            for strip in getattr(layer, "strips", ()):
                for cb in getattr(strip, "channelbags", ()):
                    if slot_handle is not None and getattr(cb, "slot_handle", None) != slot_handle:
                        continue
                    out.extend(getattr(cb, "fcurves", ()))
    if not out and hasattr(action, "fcurves"):
        out.extend(action.fcurves)
    return out


_SK_VALUE_DP_RE = re.compile(r'^key_blocks\[(?:"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\')\]\.value$')
_FMOD_SKIP_ATTRS = frozenset({"rna_type", "type", "is_valid", "show_expanded", "bl_rna"})


def _iter_nla_strips_rec(strips):
    for st in (strips or ()):
        yield st
        sub = getattr(st, "strips", None)
        if sub:
            yield from _iter_nla_strips_rec(sub)


def _strip_slot_handle(st):
    sh = getattr(getattr(st, "action_slot", None), "handle", None)
    return sh if sh is not None else getattr(st, "action_slot_handle", None)


def _extract_fmod_dict(m):
    """Introspect ALL FCurve modifier RNA/mock settings (FNGENERATOR, GENERATOR, NOISE, ENVELOPE, CYCLES, etc.)."""
    mtype = str(getattr(m, "type", ""))
    props, coeffs, ctrl_pts = {}, None, None
    bl_rna = getattr(m, "bl_rna", None)
    if bl_rna is not None and hasattr(bl_rna, "properties"):
        for prop in bl_rna.properties:
            pid = str(prop.identifier)
            if pid in _FMOD_SKIP_ATTRS:
                continue
            if pid == "control_points":
                ctrl_pts = [
                    {"frame": float(cp.frame), "min": float(cp.min), "max": float(cp.max)}
                    for cp in (getattr(m, "control_points", None) or ())
                ]
            elif pid == "coefficients":
                try:
                    coeffs = [float(x) for x in getattr(m, "coefficients", ())]
                except Exception:
                    pass
            elif not getattr(prop, "is_readonly", False):
                try:
                    v = getattr(m, pid)
                except Exception:
                    continue
                if isinstance(v, (bool, int, float, str)):
                    props[pid] = v
                elif hasattr(v, "__len__") and not isinstance(v, (bytes, bytearray)):
                    try:
                        props[pid] = [float(x) for x in v]
                    except Exception:
                        pass
    else:
        for pid in sorted(dir(m)):
            if pid.startswith("_") or pid in _FMOD_SKIP_ATTRS:
                continue
            try:
                v = getattr(m, pid)
            except Exception:
                continue
            if callable(v):
                continue
            if pid == "control_points":
                ctrl_pts = [
                    {"frame": float(cp.frame), "min": float(cp.min), "max": float(cp.max)}
                    for cp in (v or ())
                ]
            elif pid == "coefficients":
                try:
                    coeffs = [float(x) for x in v]
                except Exception:
                    pass
            elif isinstance(v, (bool, int, float, str)):
                props[pid] = v
            elif isinstance(v, (list, tuple)) and all(isinstance(x, (int, float)) for x in v):
                props[pid] = [float(x) for x in v]
    rec = {"type": mtype, "props": props}
    if coeffs is not None:
        rec["coefficients"] = coeffs
    if ctrl_pts is not None:
        rec["control_points"] = ctrl_pts
    return rec


def _fmod_sig(fc):
    out = []
    for m in (getattr(fc, "modifiers", None) or ()):
        rec = _extract_fmod_dict(m)
        psig = tuple(
            (k, tuple(repr(float(x)) for x in v) if isinstance(v, list) else (repr(float(v)) if isinstance(v, float) else (int(v) if isinstance(v, bool) else str(v))))
            for k, v in sorted(rec["props"].items())
        )
        csig = tuple(repr(float(x)) for x in rec["coefficients"]) if "coefficients" in rec else ()
        epsig = tuple((repr(float(cp["frame"])), repr(float(cp["min"])), repr(float(cp["max"]))) for cp in rec.get("control_points") or ())
        out.append((rec["type"], psig, csig, epsig))
    return tuple(out)


def _one_fc_sig(fc):
    return (
        str(getattr(fc, "data_path", "")), int(getattr(fc, "array_index", 0)),
        str(getattr(fc, "extrapolation", "")), int(bool(getattr(fc, "mute", False))),
        tuple(
            (
                repr(float(kp.co[0])), repr(float(kp.co[1])),
                repr(float(getattr(kp, "handle_left", (0.0, 0.0))[0])),
                repr(float(getattr(kp, "handle_left", (0.0, 0.0))[1])),
                repr(float(getattr(kp, "handle_right", (0.0, 0.0))[0])),
                repr(float(getattr(kp, "handle_right", (0.0, 0.0))[1])),
                str(getattr(kp, "interpolation", "")), str(getattr(kp, "handle_left_type", "")),
                str(getattr(kp, "handle_right_type", "")), str(getattr(kp, "easing", "")),
                repr(float(getattr(kp, "back", 0.0))), repr(float(getattr(kp, "amplitude", 0.0))),
                repr(float(getattr(kp, "period", 0.0))),
            )
            for kp in getattr(fc, "keyframe_points", ())
        ),
        tuple((repr(float(sp.co[0])), repr(float(sp.co[1]))) for sp in (getattr(fc, "sampled_points", None) or ())),
        _fmod_sig(fc),
    )


def _fcurves_sig(act, *, slot_handle=None):
    if act is None:
        return []
    if hasattr(act, "layers") and len(act.layers) > 0:
        out = []
        for lay in act.layers:
            lfcs = []
            for st in getattr(lay, "strips", ()):
                for cb in getattr(st, "channelbags", ()):
                    if slot_handle is not None and getattr(cb, "slot_handle", None) != slot_handle:
                        continue
                    lfcs.extend(getattr(cb, "fcurves", ()))
            out.append((
                str(getattr(lay, "name", "")), repr(float(getattr(lay, "influence", 1.0))),
                str(getattr(lay, "mix_mode", "")), int(bool(getattr(lay, "mute", False))),
                int(bool(getattr(lay, "solo", False))), sorted(_one_fc_sig(fc) for fc in lfcs),
            ))
        return out
    return sorted(_one_fc_sig(fc) for fc in iter_action_fcurves(act, slot_handle=slot_handle))


def animated_shape_key_value_names(sk):
    """Return names of shape keys whose ``.value`` is driven/animated (excludes volatile evaluated values from digest)."""
    if sk is None:
        return frozenset()
    ad = getattr(sk, "animation_data", None)
    if ad is None:
        return frozenset()
    out = set()
    def _collect(dp):
        m = _SK_VALUE_DP_RE.match(str(dp or ""))
        if m:
            out.add(m.group(1) if m.group(1) is not None else m.group(2))
    slot_h = getattr(getattr(ad, "action_slot", None), "handle", None)
    for fc in iter_action_fcurves(getattr(ad, "action", None), slot_handle=slot_h):
        _collect(getattr(fc, "data_path", ""))
    for d in (getattr(ad, "drivers", None) or ()):
        _collect(getattr(d, "data_path", ""))
    for t in (getattr(ad, "nla_tracks", None) or ()):
        for st in _iter_nla_strips_rec(getattr(t, "strips", None)):
            st_act = getattr(st, "action", None)
            if st_act is not None:
                for fc in iter_action_fcurves(st_act, slot_handle=_strip_slot_handle(st)):
                    _collect(getattr(fc, "data_path", ""))
    return frozenset(out)


def hash_anim_data(h, tag, ad):
    """Hash complete semantic action/fcurve (handles, easing, all FCurve modifiers), drivers & nested NLA actions."""
    if ad is None:
        return
    act = getattr(ad, "action", None)
    slot_h = getattr(getattr(ad, "action_slot", None), "handle", None)
    fc_sig = _fcurves_sig(act, slot_handle=slot_h)
    drv_sig = sorted(
        (
            str(getattr(d, "data_path", "")), int(getattr(d, "array_index", 0)), int(bool(getattr(d, "mute", False))),
            str(getattr(getattr(d, "driver", None), "type", "")), str(getattr(getattr(d, "driver", None), "expression", "")),
            int(bool(getattr(getattr(d, "driver", None), "use_self", False))),
            tuple(
                (
                    str(getattr(v, "name", "")), str(getattr(v, "type", "")),
                    tuple(
                        (
                            str(getattr(tg, "id_type", "")), str(getattr(getattr(tg, "id", None), "name", "")),
                            str(getattr(tg, "data_path", "")), str(getattr(tg, "bone_target", "")),
                            str(getattr(tg, "transform_type", "")), str(getattr(tg, "transform_space", "")),
                            str(getattr(tg, "rotation_mode", "")), str(getattr(tg, "context_property", "")),
                        )
                        for tg in (getattr(v, "targets", None) or ())
                    ),
                )
                for v in (getattr(getattr(d, "driver", None), "variables", None) or ())
            ),
        )
        for d in (getattr(ad, "drivers", None) or ())
    )
    nla_sig = sorted(
        (
            str(getattr(t, "name", "")),
            tuple(
                (
                    str(getattr(st, "type", "")), int(getattr(st, "action", None) is not None),
                    repr(float(getattr(st, "frame_start", 0.0))), repr(float(getattr(st, "frame_end", 0.0))),
                    int(bool(getattr(st, "mute", False))),
                    _fcurves_sig(getattr(st, "action", None), slot_handle=_strip_slot_handle(st)) if getattr(st, "action", None) is not None else (),
                )
                for st in _iter_nla_strips_rec(getattr(t, "strips", None))
            ),
        )
        for t in (getattr(ad, "nla_tracks", None) or ())
    )
    if act is not None or fc_sig or drv_sig or nla_sig:
        h.update(f"ad:{tag}:{int(act is not None)}:{fc_sig}:{drv_sig}:{nla_sig};".encode("utf-8"))


def _hash_raw_val(val):
    if isinstance(val, (bytes, bytearray)):
        return repr(bytes(val))
    if isinstance(val, (str, int, float, bool)) or val is None:
        return repr(val)
    try:
        return "(" + ",".join(_hash_raw_val(x) for x in val) + ")"
    except TypeError:
        return repr(val)


def hash_non_builtin_unsupported_attrs(h, mesh):
    """Hash ALL non-built-in unsupported attributes (STRING, QUATERNION, FLOAT4X4, INT32_2D, etc.) so edits invalidate digest."""
    for attr in sorted((a for a in mesh.attributes if not is_builtin_attr(mesh, a) and attr_field_spec(a.data_type)[0] is None), key=lambda a: a.name):
        h.update(f"uattr:{attr.name}:{attr.domain}:{attr.data_type}:{len(attr.data)};".encode("utf-8"))
        vals = [_hash_raw_val(getattr(it, "value", None)) for it in attr.data]
        h.update(("|".join(vals)).encode("utf-8"))


def serialize_fcurve(fc):
    kps = [{
        "co": [float(kp.co[0]), float(kp.co[1])],
        "hl": [float(kp.handle_left[0]), float(kp.handle_left[1])],
        "hr": [float(kp.handle_right[0]), float(kp.handle_right[1])],
        "interp": str(getattr(kp, "interpolation", "BEZIER")),
        "hlt": str(getattr(kp, "handle_left_type", "AUTO")),
        "hrt": str(getattr(kp, "handle_right_type", "AUTO")),
        "easing": str(getattr(kp, "easing", "AUTO")),
        "back": float(getattr(kp, "back", 0.0)),
        "amplitude": float(getattr(kp, "amplitude", 0.0)),
        "period": float(getattr(kp, "period", 0.0)),
    } for kp in getattr(fc, "keyframe_points", ())]
    samples = [[float(sp.co[0]), float(sp.co[1])] for sp in (getattr(fc, "sampled_points", None) or ())]
    frec_d = {
        "data_path": str(getattr(fc, "data_path", "")), "array_index": int(getattr(fc, "array_index", 0)),
        "extrapolation": str(getattr(fc, "extrapolation", "CONSTANT")), "mute": bool(getattr(fc, "mute", False)),
        "kps": kps, "mods": [_extract_fmod_dict(m) for m in (getattr(fc, "modifiers", None) or ())],
    }
    if samples:
        frec_d["samples"] = samples
    return frec_d


def populate_fcurve(fc, frec):
    if hasattr(fc, "extrapolation") and frec.get("extrapolation"):
        fc.extrapolation = str(frec["extrapolation"])
    if hasattr(fc, "mute"):
        fc.mute = bool(frec.get("mute", False))
    for krec in frec.get("kps") or ():
        co = krec["co"]
        kp = fc.keyframe_points.insert(float(co[0]), float(co[1]), options={"FAST"})
        if krec.get("interp"): kp.interpolation = str(krec["interp"])
        if krec.get("hlt"): kp.handle_left_type = str(krec["hlt"])
        if krec.get("hrt"): kp.handle_right_type = str(krec["hrt"])
        if krec.get("easing"): kp.easing = str(krec["easing"])
        for ek in ("back", "amplitude", "period"):
            if ek in krec and hasattr(kp, ek):
                try: setattr(kp, ek, float(krec[ek]))
                except Exception: pass
        if "hl" in krec: kp.handle_left = (float(krec["hl"][0]), float(krec["hl"][1]))
        if "hr" in krec: kp.handle_right = (float(krec["hr"][0]), float(krec["hr"][1]))
    samples_r = frec.get("samples") or ()
    if samples_r and not (frec.get("kps") or ()):
        if hasattr(fc, "convert_to_samples"):
            n_s = len(samples_r)
            fc.keyframe_points.insert(0.0, float(samples_r[0][1]), options={"FAST"})
            if n_s > 1:
                fc.keyframe_points.insert(float(n_s - 1), float(samples_r[-1][1]), options={"FAST"})
            fc.update()
            fc.convert_to_samples(0, n_s)
            if len(getattr(fc, "sampled_points", ())) == n_s:
                for si, sp_co in enumerate(samples_r):
                    fc.sampled_points[si].co = (float(sp_co[0]), float(sp_co[1]))
            else:
                for sp_co in samples_r:
                    kp = fc.keyframe_points.insert(float(sp_co[0]), float(sp_co[1]), options={"FAST"})
                    kp.interpolation = "LINEAR"
        else:
            for sp_co in samples_r:
                kp = fc.keyframe_points.insert(float(sp_co[0]), float(sp_co[1]), options={"FAST"})
                kp.interpolation = "LINEAR"
    for mrec in (frec.get("mods") or ()):
        mtype = str(mrec.get("type") or "")
        if mtype and hasattr(fc, "modifiers"):
            mod = fc.modifiers.new(type=mtype)
            mprops = mrec.get("props") or {}
            if "poly_order" in mprops and hasattr(mod, "poly_order"):
                try: setattr(mod, "poly_order", mprops["poly_order"])
                except Exception: pass
            for p, pv in mprops.items():
                if p != "poly_order" and hasattr(mod, p):
                    try: setattr(mod, p, pv)
                    except Exception: pass
            if "coefficients" in mrec and hasattr(mod, "coefficients"):
                coeffs_r = [float(cv) for cv in mrec["coefficients"]]
                if len(mod.coefficients) == len(coeffs_r):
                    for ci, cv in enumerate(coeffs_r): mod.coefficients[ci] = cv
                else:
                    try: mod.coefficients = coeffs_r
                    except Exception:
                        for ci, cv in enumerate(coeffs_r):
                            if ci < len(mod.coefficients): mod.coefficients[ci] = cv
            if "control_points" in mrec and hasattr(mod, "control_points"):
                for cpr in mrec["control_points"]:
                    cp = mod.control_points.add(float(cpr["frame"]))
                    cp.min, cp.max = float(cpr["min"]), float(cpr["max"])
    fc.update()


def serialize_sk_anim(sk):
    """Serialize shape-key Action + FCurves cleanly (preserving Blender 5.3 layered Actions)."""
    if sk is None: return None
    ad = getattr(sk, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None: return None
    slot_h = getattr(getattr(ad, "action_slot", None), "handle", None)
    if hasattr(act, "layers") and len(act.layers) > 0:
        layers_out, flat_out = [], []
        for lay in act.layers:
            lfcs = []
            for st in getattr(lay, "strips", ()):
                for cb in getattr(st, "channelbags", ()):
                    if slot_h is not None and getattr(cb, "slot_handle", None) != slot_h: continue
                    lfcs.extend(serialize_fcurve(fc) for fc in getattr(cb, "fcurves", ()))
            layers_out.append({
                "name": str(getattr(lay, "name", "Layer")), "influence": float(getattr(lay, "influence", 1.0)),
                "mix_mode": str(getattr(lay, "mix_mode", "REPLACE")), "mute": bool(getattr(lay, "mute", False)),
                "solo": bool(getattr(lay, "solo", False)), "fcurves": lfcs,
            })
            flat_out.extend(lfcs)
        return {"action_name": str(act.name), "layers": layers_out, "fcurves": flat_out} if flat_out else None
    fcs_out = [serialize_fcurve(fc) for fc in iter_action_fcurves(act, slot_handle=slot_h)]
    return {"action_name": str(act.name), "fcurves": fcs_out} if fcs_out else None


def restore_sk_anim(sk, anim_rec):
    """Restore serialized shape-key Action, layers & FCurves on Blender 5.3 slotted Actions (or legacy Actions)."""
    if sk is None or not isinstance(anim_rec, dict) or not (anim_rec.get("layers") or anim_rec.get("fcurves")): return
    import bpy
    ad = sk.animation_data or sk.animation_data_create()
    act = bpy.data.actions.new(name=str(anim_rec.get("action_name") or f"{sk.name}_RestoredAction"))
    ad.action = act
    if hasattr(act, "layers"):
        slot = getattr(ad, "action_slot", None)
        if slot is None and hasattr(act, "slots"):
            slot = act.slots.new(id_type="KEY", name=sk.name); ad.action_slot = slot
        lrecs = anim_rec.get("layers") or [{"name": "Layer", "fcurves": anim_rec.get("fcurves") or ()}]
        for li, lrec in enumerate(lrecs):
            lay = act.layers[li] if li < len(act.layers) else act.layers.new(str(lrec.get("name") or f"Layer{li}"))
            for attr_k in ("influence", "mix_mode", "mute", "solo"):
                if attr_k in lrec and hasattr(lay, attr_k):
                    try: setattr(lay, attr_k, lrec[attr_k])
                    except Exception: pass
            strip = lay.strips[0] if len(lay.strips) > 0 else lay.strips.new(type="KEYFRAME")
            if hasattr(strip, "channelbag"):
                fcs_t = strip.channelbag(slot, ensure=True).fcurves
                for frec in (lrec.get("fcurves") or ()):
                    populate_fcurve(fcs_t.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)
    elif hasattr(act, "fcurves"):
        for frec in (anim_rec.get("fcurves") or ()):
            populate_fcurve(act.fcurves.new(data_path=frec["data_path"], index=int(frec.get("array_index", 0))), frec)


from .seam_transfer import (  # noqa: E402, F401
    read_uv_pin_per_tri,
    restore_sim_shape_keys,
    rollback_failed_transfer,
    snapshot_sim_shape_keys,
    transfer_uv_pins,
)
