# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python DXF-AAMA, SVG 2D sewing-pattern parsers, DXF/SVG exporters, and length expression evaluator.

Imports NO ``bpy`` and NO ``numpy`` (``NO_NUMPY_OK``).
"""

import math
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

from .garment_pattern_spec import UNIT_TO_METERS

_LEN_TERM_RE = re.compile(r"([+-]?)\s*(\d+(?:\.\d+)?|\.\d+)\s*(mm|cm|in|m)?", re.IGNORECASE)
_SVG_TOKEN_RE = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")
_SVG_XFORM_RE = re.compile(r"(translate|scale)\s*\(([^)]*)\)", re.IGNORECASE)
_NUM_RE = re.compile(r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")


def parse_length_expression(expr, default_unit="mm"):
    """Parse metric/imperial arithmetic expressions like ``'1cm + 2mm'`` or ``'2.5in - 4mm'`` into meters."""
    raw = str(expr or "").strip()
    if not raw:
        return 0.0
    def_scale = UNIT_TO_METERS.get(str(default_unit or "mm").lower(), 0.001)
    total = 0.0
    for sign, num, unit in _LEN_TERM_RE.findall(raw):
        val = float(num) * (UNIT_TO_METERS.get(unit.lower(), def_scale) if unit else def_scale)
        total += (-val if sign == "-" else val)
    return round(total, 6)


def _polygon_area_2d(pts):
    return 0.0 if len(pts) < 3 else 0.5 * sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))


def _dedupe_loop(pts, tol=1e-6):
    out = []
    for x, y in pts:
        if not out or math.hypot(x - out[-1][0], y - out[-1][1]) > tol:
            out.append((float(x), float(y)))
    if len(out) > 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


def _normalize_piece_dict(name, outline, internal_lines=(), notches=()):
    pts = _dedupe_loop(outline)
    if len(pts) < 3 or abs(_polygon_area_2d(pts)) < 1e-8:
        return None
    if _polygon_area_2d(pts) < 0.0:
        pts = list(reversed(pts))
    return {
        "name": str(name or "Pattern").strip() or "Pattern",
        "outline": [(round(x, 6), round(y, 6)) for x, y in pts],
        "internal_lines": [[(round(x, 6), round(y, 6)) for x, y in ln] for ln in internal_lines if len(ln) >= 2],
        "notches": [(round(float(x), 6), round(float(y), 6)) for x, y in notches],
    }


def _assemble_pieces(outlines, internals, notches, labels, *, prefix="Pattern", prefer_tag=False):
    pieces = []
    for idx, (tag, pts) in enumerate(outlines):
        if len(pts) < 3:
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        lbl = next((t for lx, ly, t in labels if x0 - 0.02 <= lx <= x1 + 0.02 and y0 - 0.02 <= ly <= y1 + 0.02), None)
        if prefer_tag:
            pname = tag or lbl or f"{prefix}_{idx + 1}"
        else:
            pname = lbl or (tag if tag not in ("0", "1", "OUTLINE") else f"{prefix}_{idx + 1}")
        p_int = [ln for ln in internals if all(x0 - 0.01 <= p[0] <= x1 + 0.01 and y0 - 0.01 <= p[1] <= y1 + 0.01 for p in ln)]
        p_not = [pt for pt in notches if x0 - 0.015 <= pt[0] <= x1 + 0.015 and y0 - 0.015 <= pt[1] <= y1 + 0.015]
        norm = _normalize_piece_dict(pname, pts, p_int, p_not)
        if norm is not None:
            pieces.append(norm)
    return pieces


def _dxf_pairs(text):
    lines = [ln.rstrip("\r\n") for ln in str(text or "").splitlines()]
    out, i = [], 0
    while i + 1 < len(lines):
        try:
            out.append((int(lines[i].strip()), lines[i + 1].strip()))
            i += 2
        except ValueError:
            i += 1
    return out


def _new_dxf_entity(kind):
    return {"type": kind, "layer": "1", "name": "", "pts": [], "closed": False, "text": "",
            "x": 0.0, "y": 0.0, "x2": 0.0, "y2": 0.0, "r": 0.0, "a0": 0.0, "a1": 0.0, "sx": 1.0, "sy": 1.0}


def _dxf_xform_pt(px, py, tx, ty, sx, sy, rot_deg):
    x, y = px * sx, py * sy
    if abs(rot_deg) > 1e-6:
        ca, sa = math.cos(math.radians(rot_deg)), math.sin(math.radians(rot_deg))
        x, y = x * ca - y * sa, x * sa + y * ca
    return x + tx, y + ty


def _expand_dxf_entities(entities, blocks, depth=0):
    if depth > 4:
        return []
    out = []
    for ent in entities:
        if ent["type"] != "INSERT":
            out.append(ent)
            continue
        tx, ty, sx, sy, rot = ent["x"], ent["y"], ent["sx"], ent["sy"], ent["a0"]
        for ch in _expand_dxf_entities(blocks.get(ent["name"], ()), blocks, depth + 1):
            c = dict(ch)
            if c["pts"]:
                c["pts"] = [list(_dxf_xform_pt(p[0], p[1], tx, ty, sx, sy, rot)) for p in c["pts"]]
            c["x"], c["y"] = _dxf_xform_pt(c["x"], c["y"], tx, ty, sx, sy, rot)
            c["x2"], c["y2"] = _dxf_xform_pt(c["x2"], c["y2"], tx, ty, sx, sy, rot)
            if c["type"] == "ARC":
                c["r"], c["a0"], c["a1"] = c["r"] * 0.5 * (abs(sx) + abs(sy)), c["a0"] + rot, c["a1"] + rot
            out.append(c)
    return out


def _stitch_dxf_chains(segments, tol=5e-3):
    """Chain connected LINE/ARC boundary segments into closed outline loops and open polylines."""
    rem = [list(s) for s in segments if len(s) >= 2]
    loops, opens = [], []
    while rem:
        ch, grew = rem.pop(0), True
        while grew:
            grew = False
            for i, s in enumerate(rem):
                if math.hypot(ch[-1][0] - s[0][0], ch[-1][1] - s[0][1]) <= tol:
                    ch.extend(s[1:])
                elif math.hypot(ch[-1][0] - s[-1][0], ch[-1][1] - s[-1][1]) <= tol:
                    ch.extend(s[-2::-1])
                elif math.hypot(ch[0][0] - s[-1][0], ch[0][1] - s[-1][1]) <= tol:
                    ch = s[:-1] + ch
                elif math.hypot(ch[0][0] - s[0][0], ch[0][1] - s[0][1]) <= tol:
                    ch = s[:0:-1] + ch
                else:
                    continue
                rem.pop(i)
                grew = True
                break
        (loops if len(ch) >= 3 and math.hypot(ch[0][0] - ch[-1][0], ch[0][1] - ch[-1][1]) <= tol else opens).append(ch)
    return loops, opens


def parse_dxf_patterns(text, unit="mm"):
    """Parse 2D sewing pattern outlines, internal lines, notches, ARCs, and BLOCKS/INSERT from DXF / DXF-AAMA."""
    scale = UNIT_TO_METERS.get(str(unit or "mm").lower(), 0.001)
    section, blocks, entities = "", {}, []
    cur_blk, blk_ents, cur, in_poly = None, None, None, None

    def _flush(dst):
        nonlocal cur
        if cur is not None and cur is not in_poly:
            dst.append(cur)
        cur = None

    for code, val in _dxf_pairs(text):
        uval = val.upper()
        if code == 0 and uval == "SECTION":
            section = "PENDING"
            continue
        if code == 2 and section == "PENDING":
            section = uval
            continue
        if code == 0 and uval == "ENDSEC":
            if section == "ENTITIES":
                _flush(entities)
            section = ""
            continue
        if section not in ("BLOCKS", "ENTITIES"):
            continue
        dst = blk_ents if (section == "BLOCKS" and blk_ents is not None) else entities
        if code == 0:
            if section == "BLOCKS" and uval in ("BLOCK", "ENDBLK"):
                if uval == "ENDBLK" and blk_ents is not None:
                    _flush(blk_ents)
                    if cur_blk:
                        blocks[cur_blk] = blk_ents
                cur_blk, blk_ents, cur, in_poly = ("", [], None, None) if uval == "BLOCK" else (None, None, None, None)
            elif uval == "POLYLINE":
                _flush(dst)
                in_poly = cur = _new_dxf_entity("POLYLINE")
            elif uval == "VERTEX" and in_poly is not None:
                in_poly["pts"].append([0.0, 0.0])
            elif uval == "SEQEND" and in_poly is not None:
                dst.append(in_poly)
                in_poly = cur = None
            else:
                _flush(dst)
                cur = _new_dxf_entity(uval)
            continue
        if section == "BLOCKS" and cur is None and cur_blk == "" and code == 2:
            cur_blk = val
            continue
        if cur is None:
            continue
        if code == 8:
            cur["layer"] = val
        elif code in (1, 2):
            cur["text" if code == 1 else "name"] = val
        elif code == 70:
            cur["closed"] = bool(int(val) & 1) if val.lstrip("+-").isdigit() else cur["closed"]
        elif code in (10, 20):
            v = float(val) * scale
            if code == 10 and cur["type"] == "LWPOLYLINE":
                cur["pts"].append([v, 0.0])
            elif cur["type"] in ("LWPOLYLINE", "POLYLINE") and cur["pts"]:
                cur["pts"][-1][0 if code == 10 else 1] = v
            else:
                cur["x" if code == 10 else "y"] = v
        elif code in (11, 21, 40, 41, 42, 50, 51):
            key = {11: "x2", 21: "y2", 40: "r", 41: "sx", 42: "sy", 50: "a0", 51: "a1"}[code]
            cur[key] = float(val) * (scale if code in (11, 21, 40) else 1.0)
    _flush(entities)
    entities = _expand_dxf_entities(entities, blocks)

    outlines, internals, notches, labels, boundary_segs = [], [], [], [], []
    for ent in entities:
        layer, etype = ent["layer"].upper(), ent["type"]
        if etype in ("LWPOLYLINE", "POLYLINE"):
            pts = [(p[0], p[1]) for p in ent["pts"]]
            closed = len(pts) >= 3 and (ent["closed"] or layer in ("1", "0", "OUTLINE", "BOUNDARY", "CUT") or math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 5e-3)
            if closed and layer not in ("8", "INTERNAL", "FOLD", "GRAIN"):
                outlines.append((ent["layer"], pts))
            elif len(pts) >= 2:
                internals.append(pts)
        elif etype == "ARC" and ent["r"] > 1e-6:
            da = (ent["a1"] - ent["a0"]) % 360.0 or 360.0
            steps = max(4, min(24, int(round(da / 15.0))))
            arc_pts = [(ent["x"] + ent["r"] * math.cos(math.radians(ent["a0"] + da * k / steps)),
                        ent["y"] + ent["r"] * math.sin(math.radians(ent["a0"] + da * k / steps))) for k in range(steps + 1)]
            (internals if layer in ("8", "INTERNAL", "FOLD", "GRAIN") else boundary_segs).append(arc_pts)
        elif etype == "LINE":
            p0, p1 = (ent["x"], ent["y"]), (ent["x2"], ent["y2"])
            if layer in ("4", "NOTCH") or math.hypot(p1[0] - p0[0], p1[1] - p0[1]) <= 0.015:
                notches.append(p0)
            else:
                (internals if layer in ("8", "INTERNAL", "FOLD", "GRAIN") else boundary_segs).append([p0, p1])
        elif etype == "POINT":
            notches.append((ent["x"], ent["y"]))
        elif etype == "TEXT" and ent["text"]:
            labels.append((ent["x"], ent["y"], ent["text"]))

    if boundary_segs:
        loops, open_chains = _stitch_dxf_chains(boundary_segs)
        outlines.extend(("1", lp) for lp in loops)
        internals.extend(open_chains)
    return _assemble_pieces(outlines, internals, notches, labels, prefix="Pattern", prefer_tag=False)


def export_dxf_patterns(pieces, unit="mm"):
    """Serialize 2D pattern piece dicts to a standards-compliant AC1015 DXF-AAMA string."""
    inv = 1.0 / UNIT_TO_METERS.get(str(unit or "mm").lower(), 0.001)
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1015", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for piece in pieces:
        pts = piece.get("outline") or ()
        if len(pts) < 3:
            continue
        out += ["0", "LWPOLYLINE", "8", "1", "90", str(len(pts)), "70", "1"]
        for x, y in pts:
            out += ["10", f"{float(x) * inv:.4f}", "20", f"{float(y) * inv:.4f}"]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        out += ["0", "TEXT", "8", "1", "10", f"{cx * inv:.4f}", "20", f"{cy * inv:.4f}", "40", "10.0", "1", str(piece.get("name", "Pattern"))]
        for ln in piece.get("internal_lines") or ():
            if len(ln) < 2:
                continue
            out += ["0", "LWPOLYLINE", "8", "8", "90", str(len(ln)), "70", "0"]
            for x, y in ln:
                out += ["10", f"{float(x) * inv:.4f}", "20", f"{float(y) * inv:.4f}"]
        for nx, ny in piece.get("notches") or ():
            out += ["0", "POINT", "8", "4", "10", f"{float(nx) * inv:.4f}", "20", f"{float(ny) * inv:.4f}"]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


def _compose_svg_transform(parent, attr_str):
    tx, ty, sx, sy = parent
    for kind, body in _SVG_XFORM_RE.findall(attr_str or ""):
        nums = [float(v) for v in _NUM_RE.findall(body)]
        if not nums:
            continue
        if kind.lower() == "translate":
            tx += sx * nums[0]
            ty += sy * (nums[1] if len(nums) > 1 else 0.0)
        elif kind.lower() == "scale":
            sx *= nums[0]
            sy *= (nums[1] if len(nums) > 1 else nums[0])
    return tx, ty, sx, sy


def _svg_pt(x, y, xform, scale):
    tx, ty, sx, sy = xform
    return (tx + sx * x) * scale, -(ty + sy * y) * scale


def _svg_arc_points(x1, y1, rx, ry, x_rot_deg, large_arc, sweep, x2, y2, steps=8):
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9 or math.hypot(x2 - x1, y2 - y1) < 1e-9:
        return [(x2, y2)]
    cp, sp = math.cos(math.radians(x_rot_deg)), math.sin(math.radians(x_rot_deg))
    dx, dy = 0.5 * (x1 - x2), 0.5 * (y1 - y2)
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = max(0.0, rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p)
    den = max(1e-12, rx * rx * y1p * y1p + ry * ry * x1p * x1p)
    coef = math.sqrt(num / den) * (-1.0 if bool(large_arc) == bool(sweep) else 1.0)
    cxp, cyp = coef * (rx * y1p / ry), -coef * (ry * x1p / rx)
    cx, cy = cp * cxp - sp * cyp + 0.5 * (x1 + x2), sp * cxp + cp * cyp + 0.5 * (y1 + y2)
    ang = lambda ux, uy, vx, vy: math.copysign(math.acos(max(-1.0, min(1.0, (ux * vx + uy * vy) / max(1e-12, math.hypot(ux, uy) * math.hypot(vx, vy))))), ux * vy - uy * vx)  # noqa: E731
    t1 = ang(1.0, 0.0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    dt += (-math.tau if (not sweep and dt > 0.0) else (math.tau if (sweep and dt < 0.0) else 0.0))
    return [(cx + cp * rx * math.cos(t1 + dt * k / steps) - sp * ry * math.sin(t1 + dt * k / steps),
             cy + sp * rx * math.cos(t1 + dt * k / steps) + cp * ry * math.sin(t1 + dt * k / steps)) for k in range(1, steps + 1)]


def _cubic_pts(p0, p1, p2, p3, n=6):
    return [((1 - k / n) ** 3 * p0[0] + 3 * (1 - k / n) ** 2 * (k / n) * p1[0] + 3 * (1 - k / n) * (k / n) ** 2 * p2[0] + (k / n) ** 3 * p3[0],
             (1 - k / n) ** 3 * p0[1] + 3 * (1 - k / n) ** 2 * (k / n) * p1[1] + 3 * (1 - k / n) * (k / n) ** 2 * p2[1] + (k / n) ** 3 * p3[1]) for k in range(1, n + 1)]


def _quad_pts(p0, p1, p2, n=4):
    return [((1 - k / n) ** 2 * p0[0] + 2 * (1 - k / n) * (k / n) * p1[0] + (k / n) ** 2 * p2[0],
             (1 - k / n) ** 2 * p0[1] + 2 * (1 - k / n) * (k / n) * p1[1] + (k / n) ** 2 * p2[1]) for k in range(1, n + 1)]


def _parse_svg_path_points(d_attr, scale, xform=(0.0, 0.0, 1.0, 1.0)):
    tokens = _SVG_TOKEN_RE.findall(d_attr or "")
    raw, cmd, prev_cmd, i, cx, cy, sx, sy, closed = [], "", "", 0, 0.0, 0.0, 0.0, 0.0, False
    last_c2, last_q1 = (0.0, 0.0), (0.0, 0.0)
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd, i = tok, i + 1
            if cmd in ("Z", "z"):
                closed, cx, cy, prev_cmd = True, sx, sy, cmd
            continue
        if cmd in ("M", "m", "L", "l") and i + 1 < len(tokens):
            x, y = float(tokens[i]), float(tokens[i + 1])
            i += 2
            cx, cy = (cx + x, cy + y) if cmd in ("m", "l") else (x, y)
            if cmd in ("M", "m"):
                sx, sy, cmd = cx, cy, ("L" if cmd == "M" else "l")
            raw.append((cx, cy))
        elif cmd in ("H", "h", "V", "v"):
            val, i = float(tokens[i]), i + 1
            if cmd in ("H", "h"):
                cx = (cx + val) if cmd == "h" else val
            else:
                cy = (cy + val) if cmd == "v" else val
            raw.append((cx, cy))
        elif cmd in ("C", "c") and i + 5 < len(tokens):
            v = [float(tokens[i + k]) for k in range(6)]
            i += 6
            p1, p2, p3 = ((cx + v[0], cy + v[1]), (cx + v[2], cy + v[3]), (cx + v[4], cy + v[5])) if cmd == "c" else ((v[0], v[1]), (v[2], v[3]), (v[4], v[5]))
            raw.extend(_cubic_pts((cx, cy), p1, p2, p3))
            cx, cy, last_c2 = p3[0], p3[1], p2
        elif cmd in ("S", "s") and i + 3 < len(tokens):
            v = [float(tokens[i + k]) for k in range(4)]
            i += 4
            p1 = (2.0 * cx - last_c2[0], 2.0 * cy - last_c2[1]) if prev_cmd in ("C", "c", "S", "s") else (cx, cy)
            p2, p3 = ((cx + v[0], cy + v[1]), (cx + v[2], cy + v[3])) if cmd == "s" else ((v[0], v[1]), (v[2], v[3]))
            raw.extend(_cubic_pts((cx, cy), p1, p2, p3))
            cx, cy, last_c2 = p3[0], p3[1], p2
        elif cmd in ("Q", "q") and i + 3 < len(tokens):
            v = [float(tokens[i + k]) for k in range(4)]
            i += 4
            p1, p2 = ((cx + v[0], cy + v[1]), (cx + v[2], cy + v[3])) if cmd == "q" else ((v[0], v[1]), (v[2], v[3]))
            raw.extend(_quad_pts((cx, cy), p1, p2))
            cx, cy, last_q1 = p2[0], p2[1], p1
        elif cmd in ("T", "t") and i + 1 < len(tokens):
            x, y = float(tokens[i]), float(tokens[i + 1])
            i += 2
            p1 = (2.0 * cx - last_q1[0], 2.0 * cy - last_q1[1]) if prev_cmd in ("Q", "q", "T", "t") else (cx, cy)
            p2 = (cx + x, cy + y) if cmd == "t" else (x, y)
            raw.extend(_quad_pts((cx, cy), p1, p2))
            cx, cy, last_q1 = p2[0], p2[1], p1
        elif cmd in ("A", "a") and i + 6 < len(tokens):
            rx, ry, xrot, la, sw, ex, ey = (float(tokens[i + k]) for k in range(7))
            i += 7
            tx, ty = (cx + ex, cy + ey) if cmd == "a" else (ex, ey)
            raw.extend(_svg_arc_points(cx, cy, rx, ry, xrot, int(la), int(sw), tx, ty))
            cx, cy = tx, ty
        else:
            i += 1
            continue
        prev_cmd = cmd
    return [_svg_pt(x, y, xform, scale) for x, y in raw], closed


def parse_svg_patterns(text, unit="mm"):
    """Parse 2D sewing pattern outlines, internal lines, notches, transforms, and S/T/A curves from SVG."""
    scale = UNIT_TO_METERS.get(str(unit or "mm").lower(), 0.001)
    root = ET.fromstring(str(text or "").strip())
    outlines, internals, notches, labels = [], [], [], []

    def _walk(elem, group_name="", xform=(0.0, 0.0, 1.0, 1.0)):
        tag = elem.tag.split("}")[-1].lower()
        eid = elem.attrib.get("id") or group_name
        cls = (elem.attrib.get("class") or "").lower()
        xf = _compose_svg_transform(xform, elem.attrib.get("transform", ""))
        if tag == "polygon":
            nums = [float(v) for v in _NUM_RE.findall(elem.attrib.get("points", ""))]
            outlines.append((eid, [_svg_pt(nums[k], nums[k + 1], xf, scale) for k in range(0, len(nums) - 1, 2)]))
        elif tag == "polyline":
            nums = [float(v) for v in _NUM_RE.findall(elem.attrib.get("points", ""))]
            pts = [_svg_pt(nums[k], nums[k + 1], xf, scale) for k in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                internals.append(pts)
        elif tag == "line":
            p0 = _svg_pt(float(elem.attrib.get("x1", 0.0)), float(elem.attrib.get("y1", 0.0)), xf, scale)
            p1 = _svg_pt(float(elem.attrib.get("x2", 0.0)), float(elem.attrib.get("y2", 0.0)), xf, scale)
            if "notch" in (eid or "").lower() or "notch" in cls or math.hypot(p1[0] - p0[0], p1[1] - p0[1]) <= 0.015:
                notches.append(p0)
            else:
                internals.append([p0, p1])
        elif tag == "circle":
            cx0, cy0, r0 = float(elem.attrib.get("cx", 0.0)), float(elem.attrib.get("cy", 0.0)), float(elem.attrib.get("r", 0.0))
            cx, cy = _svg_pt(cx0, cy0, xf, scale)
            r = r0 * 0.5 * (abs(xf[2]) + abs(xf[3])) * scale
            if r <= 0.008 or "notch" in (eid or "").lower() or "notch" in cls:
                notches.append((cx, cy))
            else:
                outlines.append((eid, [_svg_pt(cx0 + r0 * math.cos(math.tau * k / 20), cy0 + r0 * math.sin(math.tau * k / 20), xf, scale) for k in range(20)]))
        elif tag == "rect":
            x0, y0 = float(elem.attrib.get("x", 0.0)), float(elem.attrib.get("y", 0.0))
            w0, h0 = float(elem.attrib.get("width", 0.0)), float(elem.attrib.get("height", 0.0))
            outlines.append((eid, [_svg_pt(x0, y0, xf, scale), _svg_pt(x0 + w0, y0, xf, scale), _svg_pt(x0 + w0, y0 + h0, xf, scale), _svg_pt(x0, y0 + h0, xf, scale)]))
        elif tag == "ellipse":
            cx0, cy0 = float(elem.attrib.get("cx", 0.0)), float(elem.attrib.get("cy", 0.0))
            rx0, ry0 = float(elem.attrib.get("rx", 0.0)), float(elem.attrib.get("ry", 0.0))
            outlines.append((eid, [_svg_pt(cx0 + rx0 * math.cos(math.tau * k / 20), cy0 + ry0 * math.sin(math.tau * k / 20), xf, scale) for k in range(20)]))
        elif tag == "path":
            pts, closed = _parse_svg_path_points(elem.attrib.get("d", ""), scale, xf)
            if closed or (len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 5e-3):
                outlines.append((eid, pts))
            elif len(pts) >= 2:
                internals.append(pts)
        elif tag == "text" and (elem.text or "").strip():
            lx, ly = _svg_pt(float(elem.attrib.get("x", 0.0)), float(elem.attrib.get("y", 0.0)), xf, scale)
            labels.append((lx, ly, elem.text.strip()))
        for child in list(elem):
            _walk(child, eid if tag == "g" else group_name, xf)

    _walk(root)
    return _assemble_pieces(outlines, internals, notches, labels, prefix="SVG", prefer_tag=True)


def export_svg_patterns(pieces, unit="mm"):
    """Serialize 2D pattern piece dicts to a clean metric SVG string (roundtrips with ``parse_svg_patterns``)."""
    u_key = str(unit or "mm").lower()
    inv = 1.0 / UNIT_TO_METERS.get(u_key, 0.001)
    svg_u = u_key if u_key in ("mm", "cm", "in") else "mm"
    valid = [p for p in pieces if len(p.get("outline") or ()) >= 3]
    if not valid:
        return '<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"></svg>\n'
    all_x = [float(x) * inv for p in valid for x, _y in p["outline"]]
    all_y = [-float(y) * inv for p in valid for _x, y in p["outline"]]
    pad, nr = 0.015 * inv, 0.002 * inv
    min_x, max_x, min_y, max_y = min(all_x) - pad, max(all_x) + pad, min(all_y) - pad, max(all_y) + pad
    vb_w, vb_h = max(max_x - min_x, 1e-3), max(max_y - min_y, 1e-3)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{vb_w:.3f}{svg_u}" height="{vb_h:.3f}{svg_u}" viewBox="{min_x:.4f} {min_y:.4f} {vb_w:.4f} {vb_h:.4f}">',
    ]
    for piece in valid:
        pts = piece["outline"]
        pname = _xml_escape(str(piece.get("name", "Pattern")), {'"': "&quot;"})
        pts_str = " ".join(f"{float(x) * inv:.4f},{-float(y) * inv:.4f}" for x, y in pts)
        lines.append(f'  <g id="{pname}">\n    <polygon id="{pname}" points="{pts_str}" fill="none" stroke="#111111" stroke-width="{0.001 * inv:.4f}" />')
        for ln in piece.get("internal_lines") or ():
            if len(ln) >= 2:
                l_str = " ".join(f"{float(x) * inv:.4f},{-float(y) * inv:.4f}" for x, y in ln)
                lines.append(f'    <polyline class="internal" points="{l_str}" fill="none" stroke="#0066cc" stroke-width="{0.0007 * inv:.4f}" />')
        for nx, ny in piece.get("notches") or ():
            lines.append(f'    <circle class="notch" cx="{float(nx) * inv:.4f}" cy="{-float(ny) * inv:.4f}" r="{nr:.4f}" fill="#cc2200" />')
        cx, cy = sum(float(p[0]) for p in pts) / len(pts) * inv, -sum(float(p[1]) for p in pts) / len(pts) * inv
        lines.append(f'    <text x="{cx:.4f}" y="{cy:.4f}" font-size="{0.01 * inv:.4f}">{pname}</text>\n  </g>')
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


export_svg_pattern = export_svg_patterns
