# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room Photoshop Action Descriptor (desc) parser & brush dynamics mapper (NO_NUMPY_OK)."""

import math
import struct

from .abr_io import BrushImportError, sanitize_label

MAX_DESC_DEPTH = 32
MAX_DESC_ITEMS = 4096
MAX_DESC_LIST = 65536
MAX_DESC_STR = 4096

_DUAL_BLEND_MAP = {
    "Mltp": "MULTIPLY", "multiply": "MULTIPLY",
    "Drkn": "DARKEN", "darken": "DARKEN",
    "Ovrl": "OVERLAY", "overlay": "OVERLAY",
    "CBrn": "COLOR_BURN", "ClBr": "COLOR_BURN", "colorBurn": "COLOR_BURN",
    "LBrn": "LINEAR_BURN", "linearBurn": "LINEAR_BURN",
    "HMix": "HARD_MIX", "hardMix": "HARD_MIX",
}


def _safe_float(val, default=0.0, lo=None, hi=None):
    try:
        if isinstance(val, tuple) and len(val) == 2 and isinstance(val[0], str):
            val = val[1]
        f = float(val)
        if not math.isfinite(f):
            return default
    except (TypeError, ValueError):
        return default
    if lo is not None:
        f = max(lo, f)
    if hi is not None:
        f = min(hi, f)
    return f


def _safe_int(val, default=0):
    try:
        if isinstance(val, tuple) and len(val) == 2:
            val = val[1]
        if isinstance(val, bool):
            return int(val)
        if isinstance(val, float) and not math.isfinite(val):
            return default
        return int(val)
    except (TypeError, ValueError):
        return default


def _read_desc_key(r):
    n = r.u32()
    if n == 0:
        return r.read(4).decode("latin-1")
    if n > MAX_DESC_STR:
        raise BrushImportError("Descriptor key too long")
    return r.read(n).decode("latin-1")


def _read_utf16_str(r):
    chars = r.u32()
    if chars > MAX_DESC_STR:
        raise BrushImportError("Descriptor UTF-16 string too long")
    raw = r.read(chars * 2)
    return raw.decode("utf-16-be", errors="replace").rstrip("\x00")


def _read_reference(r, depth):
    if depth > MAX_DESC_DEPTH:
        raise BrushImportError("Descriptor reference depth exceeded")
    n = r.u32()
    if n > MAX_DESC_ITEMS:
        raise BrushImportError("Descriptor reference list too large")
    out = []
    for _ in range(n):
        ost = r.read(4).decode("latin-1")
        if ost == "prop":
            out.append((ost, _read_utf16_str(r), _read_desc_key(r), _read_desc_key(r)))
        elif ost == "Clss":
            out.append((ost, _read_utf16_str(r), _read_desc_key(r)))
        elif ost == "Enmr":
            out.append((ost, _read_utf16_str(r), _read_desc_key(r), _read_desc_key(r), _read_desc_key(r)))
        elif ost == "rele":
            out.append((ost, _read_utf16_str(r), _read_desc_key(r), r.i32()))
        elif ost in ("Idnt", "indx"):
            out.append((ost, r.u32()))
        elif ost == "name":
            out.append((ost, _read_utf16_str(r), _read_desc_key(r), _read_utf16_str(r)))
        else:
            raise BrushImportError(f"Unsupported reference OSType {ost!r}")
    return out


def _read_object_array(r, depth):
    if depth > MAX_DESC_DEPTH:
        raise BrushImportError("Descriptor ObAr depth exceeded")
    cnt = r.u32()
    _class_name = _read_utf16_str(r)
    _class_id = _read_desc_key(r)
    n_items = r.u32()
    if cnt > MAX_DESC_LIST or n_items > MAX_DESC_ITEMS:
        raise BrushImportError("Descriptor ObAr too large")
    out = {}
    for _ in range(n_items):
        key = _read_desc_key(r)
        ost = r.read(4).decode("latin-1")
        if ost == "UnFl":
            unit = r.read(4).decode("latin-1")
            n_vals = r.u32()
            if n_vals > MAX_DESC_LIST:
                raise BrushImportError("ObAr UnFl array too large")
            out[key] = (unit, [r.f64() for _ in range(n_vals)])
        else:
            out[key] = _read_desc_value(r, ost, depth + 1)
    return out


def read_descriptor(r, depth=0):
    """Decode one Photoshop Action Descriptor dict safely with depth/count bounds."""
    if depth > MAX_DESC_DEPTH:
        raise BrushImportError("Descriptor nesting limit exceeded")
    _name = _read_utf16_str(r)
    _class_id = _read_desc_key(r)
    count = r.u32()
    if count > MAX_DESC_ITEMS:
        raise BrushImportError(f"Descriptor item count {count} exceeds limit")
    out = {}
    for _ in range(count):
        key = _read_desc_key(r)
        ost = r.read(4).decode("latin-1")
        out[key] = _read_desc_value(r, ost, depth + 1)
    return out


def _read_desc_value(r, ost, depth):
    if depth > MAX_DESC_DEPTH:
        raise BrushImportError("Descriptor value depth exceeded")
    if ost in ("Objc", "GlbO"):
        return read_descriptor(r, depth)
    if ost == "VlLs":
        n = r.u32()
        if n > MAX_DESC_LIST:
            raise BrushImportError("Descriptor list too large")
        items = []
        for _ in range(n):
            iot = r.read(4).decode("latin-1")
            items.append(_read_desc_value(r, iot, depth + 1))
        return items
    if ost == "doub":
        return r.f64()
    if ost == "UntF":
        _unit = r.read(4).decode("latin-1")
        return r.f64()
    if ost == "UnFl":
        unit = r.read(4).decode("latin-1")
        n = r.u32()
        if n > MAX_DESC_LIST:
            raise BrushImportError("Descriptor UnFl list too large")
        return (unit, [r.f64() for _ in range(n)])
    if ost == "TEXT":
        return _read_utf16_str(r)
    if ost == "enum":
        return (_read_desc_key(r), _read_desc_key(r))
    if ost == "long":
        return r.i32()
    if ost == "comp":
        return r.i64()
    if ost == "bool":
        return bool(r.u8())
    if ost in ("type", "GlbC"):
        return (_read_utf16_str(r), _read_desc_key(r))
    if ost in ("alis", "tdta", "Pth "):
        n = r.u32()
        if n > 8 * 1024 * 1024:
            raise BrushImportError(f"Descriptor {ost!r} blob too large")
        return r.read(n)
    if ost == "ObAr":
        return _read_object_array(r, depth + 1)
    if ost == "obj ":
        return _read_reference(r, depth + 1)
    raise BrushImportError(f"Unsupported descriptor OSType {ost!r}")


def _pct(val, default=0.0):
    v = _safe_float(val, default * 100.0)
    return max(0.0, min(1.0, v / 100.0 if v > 1.0 else v))


def _ctrl_from_bvty(v, *, is_angle=False):
    code = _safe_int(v, 0)
    if code == 1:
        return "FADE"
    if code == 2:
        return "PEN_PRESSURE"
    if code == 3:
        return "PEN_TILT"
    if is_angle:
        if code == 6:
            return "INITIAL_DIRECTION"
        if code == 7:
            return "DIRECTION"
    return "OFF"


def _walk_brush_entries(node, out_entries, depth=0):
    if depth > MAX_DESC_DEPTH:
        return
    if isinstance(node, list):
        for item in node:
            _walk_brush_entries(item, out_entries, depth + 1)
        return
    if not isinstance(node, dict):
        return
    # Photoshop CC brush groups store nested child brushes in "Brsh" (a list) without a brush dict
    child_list = node.get("Brsh")
    if isinstance(child_list, list):
        _walk_brush_entries(child_list, out_entries, depth + 1)
        return
    if isinstance(child_list, dict) or "Nm  " in node or "sampledData" in node:
        out_entries.append(node)


def map_desc_presets(root, uuid_to_tip, res):
    """Map decoded Photoshop Action Descriptor brush entries (including CC groups) into presets."""
    entries = []
    _walk_brush_entries(root.get("Brsh"), entries, 0)
    if not entries:
        return
    unsupported_set = set(getattr(res, "unsupported_features", ()))
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        pname = sanitize_label(str(entry.get("Nm  ") or entry.get("name") or "Brush"))
        brsh = entry.get("Brsh") if isinstance(entry.get("Brsh"), dict) else {}
        suid = str(brsh.get("sampledData") or "")
        tip_obj = uuid_to_tip.get(suid)
        tip_id = tip_obj.tip_id if tip_obj else "ROUND_SOFT"
        spacing = _pct(brsh.get("Spcn"), tip_obj.spacing if tip_obj else 0.25)
        spacing = max(0.01, min(10.0, spacing if spacing > 0.0 else 0.25))
        hardness = _pct(brsh.get("Hrdn"), tip_obj.hardness if tip_obj else 0.55)
        roundness = max(0.01, min(1.0, _pct(brsh.get("Rndn"), 1.0)))
        angle = _safe_float(brsh.get("Angl"), 0.0, -360.0, 360.0)
        flip_x = bool(brsh.get("flipX", False))
        flip_y = bool(brsh.get("flipY", False))

        cfg = {
            "tip": {
                "id": tip_id, "spacing": round(spacing, 4),
                "roundness": round(roundness, 4), "angle": round(angle, 2),
                "flip_x": flip_x, "flip_y": flip_y,
            },
        }
        if entry.get("useTipDynamics"):
            sz = entry.get("szVr") if isinstance(entry.get("szVr"), dict) else {}
            ag = entry.get("angleDynamics") if isinstance(entry.get("angleDynamics"), dict) else {}
            rd = entry.get("roundnessDynamics") if isinstance(entry.get("roundnessDynamics"), dict) else {}
            min_diam = _pct(sz.get("Mnm ", entry.get("minimumDiameter")), 0.0)
            min_rnd = _pct(rd.get("Mnm ", entry.get("minimumRoundness")), 0.25)
            cfg["shape"] = {
                "size": {"jitter": round(_pct(sz.get("jitter"), 0.0), 4),
                         "control": _ctrl_from_bvty(sz.get("bVTy", 0)),
                         "min": round(min_diam, 4)},
                "angle": {"jitter": round(_pct(ag.get("jitter"), 0.0), 4),
                          "control": _ctrl_from_bvty(ag.get("bVTy", 0), is_angle=True)},
                "roundness": {"jitter": round(_pct(rd.get("jitter"), 0.0), 4),
                              "control": _ctrl_from_bvty(rd.get("bVTy", 0)),
                              "min": round(max(0.01, min_rnd), 4)},
                "flip_x_jitter": bool(entry.get("flipX", False)),
                "flip_y_jitter": bool(entry.get("flipY", False)),
            }
        if entry.get("useScatter"):
            sc_dyn = entry.get("scatterDynamics") if isinstance(entry.get("scatterDynamics"), dict) else {}
            raw_sc = sc_dyn.get("jitter", entry.get("Sct ", entry.get("scatter", 0.0)))
            sc_val = _safe_float(raw_sc, 0.0, 0.0, 1000.0)
            sc_amt = min(10.0, sc_val / 100.0 if sc_val > 10.0 else sc_val)
            cnt_dyn = entry.get("countDynamics") if isinstance(entry.get("countDynamics"), dict) else {}
            cnt_v = max(1, min(16, int(round(_safe_float(entry.get("Cnt ", 1), 1.0, 1.0, 16.0)))))
            cfg["scatter"] = {
                "amount": round(sc_amt, 4),
                "both_axes": bool(entry.get("BthA", entry.get("bothAxes", False))),
                "count": cnt_v,
                "count_jitter": round(_pct(cnt_dyn.get("jitter"), 0.0), 4),
            }
        if entry.get("useDualBrush"):
            db = entry.get("dualBrush") if isinstance(entry.get("dualBrush"), dict) else {}
            if db.get("useDualBrush", True):
                db_br = db.get("Brsh") if isinstance(db.get("Brsh"), dict) else {}
                duid = str(db_br.get("sampledData") or "")
                dtip = uuid_to_tip.get(duid)
                dtip_id = dtip.tip_id if dtip else "ROUND_SOFT"
                raw_bm = db.get("BlnM")
                bm_key = raw_bm[1] if isinstance(raw_bm, tuple) and len(raw_bm) == 2 else str(raw_bm or "")
                dmode = _DUAL_BLEND_MAP.get(bm_key)
                if dmode is None:
                    if bm_key:
                        unsupported_set.add(f"dual_mode:{bm_key}")
                        res.warnings.append(f"Brush '{pname}': dual blend mode {bm_key!r} mapped to MULTIPLY")
                    dmode = "MULTIPLY"
                d_diam = _safe_float(db_br.get("Dmtr"), 32.0, 1.0, 5000.0)
                m_diam = max(1.0, _safe_float(brsh.get("Dmtr"), 64.0, 1.0, 5000.0))
                dsc_val = _safe_float(db.get("Sct ", db.get("scatter", 0.0)), 0.0, 0.0, 1000.0)
                cfg["dual"] = {
                    "tip": dtip_id, "mode": dmode,
                    "scale": round(max(0.1, min(4.0, d_diam / m_diam)), 4),
                    "spacing": round(max(0.05, min(10.0, _pct(db_br.get("Spcn"), 0.35))), 4),
                    "scatter": round(min(10.0, dsc_val / 100.0 if dsc_val > 10.0 else dsc_val), 4),
                    "both_axes": bool(db.get("BthA", db.get("bothAxes", True))),
                    "count": max(1, min(16, int(round(_safe_float(db.get("Cnt ", 1), 1.0, 1.0, 16.0))))),
                }
        if entry.get("usePaintDynamics"):
            opv = entry.get("opVr") if isinstance(entry.get("opVr"), dict) else {}
            prv = entry.get("prVr") if isinstance(entry.get("prVr"), dict) else {}
            cfg["transfer"] = {
                "opacity": {"jitter": round(_pct(opv.get("jitter"), 0.0), 4),
                            "control": _ctrl_from_bvty(opv.get("bVTy", 0)),
                            "min": round(_pct(opv.get("Mnm "), 0.0), 4)},
                "flow": {"jitter": round(_pct(prv.get("jitter"), 0.0), 4),
                         "control": _ctrl_from_bvty(prv.get("bVTy", 0)),
                         "min": round(_pct(prv.get("Mnm "), 0.0), 4)},
            }
        if entry.get("useColorDynamics"):
            clv = entry.get("clVr") if isinstance(entry.get("clVr"), dict) else {}
            cfg["color"] = {
                "fg_bg": {"jitter": round(_pct(clv.get("jitter"), 0.0), 4),
                          "control": _ctrl_from_bvty(clv.get("bVTy", 0))},
                "hue": round(_pct(entry.get("H   ", entry.get("hueJitter")), 0.0), 4),
                "saturation": round(_pct(entry.get("Strt", entry.get("saturationJitter")), 0.0), 4),
                "brightness": round(_pct(entry.get("Brgh", entry.get("brightnessJitter")), 0.0), 4),
                "purity": round(max(-1.0, min(1.0, _safe_float(entry.get("Prty", entry.get("purity")), 0.0) / 100.0)), 4),
            }
        if entry.get("Wtdg") or entry.get("useWetEdges") or entry.get("wetEdges"):
            cfg["wet_edges"] = {"width": 0.14, "strength": 0.6, "darken": 0.25, "ridge": 0.05}
        if entry.get("Nose") or entry.get("useNoise") or entry.get("noise"):
            cfg["noise"] = 0.25
        if entry.get("Rpt ") or entry.get("useAirbrush") or entry.get("buildup"):
            cfg["buildup"] = 0.5
        if entry.get("useTexture") or entry.get("Txtr"):
            unsupported_set.add("texture_pattern")
            res.warnings.append(f"Brush '{pname}': Photoshop Texture/Pattern modulation is not yet mapped")
        res.presets.append({"name": pname, "brush": cfg, "hardness": round(hardness, 4)})
    res.unsupported_features = sorted(unsupported_set)
