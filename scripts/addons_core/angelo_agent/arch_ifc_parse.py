# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python float64 4x4 transform math, STEP-SPF positional tokenizer & IFC unit resolver."""

import math
import re

_IFC_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_IFC_ENTITY_RE = re.compile(r"^#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*;\s*$", re.DOTALL)
_IFC_REF_RE = re.compile(r"#(\d+)")
_IFC_STR_RE = re.compile(r"'((?:[^']|'')*)'")
_FLOAT_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?")
MAX_IFC_BYTES = 512 * 1024 * 1024

_SI_PREFIX_SCALE = {
    "EXA": 1e18,
    "PETA": 1e15,
    "TERA": 1e12,
    "GIGA": 1e9,
    "MEGA": 1e6,
    "KILO": 1e3,
    "HECTO": 1e2,
    "DECA": 1e1,
    "DECI": 1e-1,
    "CENTI": 1e-2,
    "MILLI": 1e-3,
    "MICRO": 1e-6,
    "NANO": 1e-9,
    "PICO": 1e-12,
}

_BIM_ELEMENT_CLASSES = frozenset({
    "IFCWALL", "IFCWALLSTANDARDCASE", "IFCWALLELEMENTEDCASE",
    "IFCWINDOW", "IFCWINDOWSTANDARDCASE",
    "IFCDOOR", "IFCDOORSTANDARDCASE",
    "IFCSLAB", "IFCSLABSTANDARDCASE", "IFCSLABELEMENTEDCASE",
    "IFCROOF",
    "IFCCOLUMN", "IFCCOLUMNSTANDARDCASE",
    "IFCBEAM", "IFCBEAMSTANDARDCASE",
    "IFCSTAIR", "IFCSTAIRFLIGHT",
    "IFCRAMP", "IFCRAMPFLIGHT",
    "IFCRAILING", "IFCCURTAINWALL",
    "IFCPLATE", "IFCMEMBER", "IFCFOOTING", "IFCPILE", "IFCCOVERING",
    "IFCFURNISHINGELEMENT", "IFCFURNITURE",
    "IFCBUILDINGELEMENTPROXY", "IFCSPACE",
    "IFCFLOWSEGMENT", "IFCFLOWTERMINAL", "IFCFLOWFITTING",
    "IFCFLOWCONTROLLER", "IFCFLOWMOVINGDEVICE", "IFCDISTRIBUTIONELEMENT",
    "IFCDISTRIBUTIONFLOWELEMENT", "IFCDISTRIBUTIONCONTROLELEMENT",
    "IFCDUCTSEGMENT", "IFCDUCTFITTING", "IFCPIPESEGMENT", "IFCPIPEFITTING",
    "IFCCABLECARRIERSEGMENT", "IFCCABLECARRIERFITTING", "IFCAIRTERMINAL",
    "IFCSANITARYTERMINAL", "IFCLIGHTFIXTURE", "IFCVALVE", "IFCPUMP", "IFCDAMPER",
})


def _v3_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v3_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v3_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _v3_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v3_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _v3_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _v3_norm(a, fallback=(0.0, 0.0, 1.0)):
    ln = _v3_len(a)
    if ln <= 1e-12:
        return fallback
    inv = 1.0 / ln
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def _mat4_identity():
    return (
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _mat4_mul(a, b):
    return tuple(
        tuple(sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4))
        for r in range(4)
    )


def _mat4_transform_pt(m, p):
    x, y, z = p[0], p[1], p[2]
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def _mat4_det3(m):
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def _mat4_rigid_inv(m):
    """Inverse of an orthonormal rigid 4x4 matrix (R^T, -R^T t)."""
    r00, r01, r02, tx = m[0]
    r10, r11, r12, ty = m[1]
    r20, r21, r22, tz = m[2]
    itx = -(r00 * tx + r10 * ty + r20 * tz)
    ity = -(r01 * tx + r11 * ty + r21 * tz)
    itz = -(r02 * tx + r12 * ty + r22 * tz)
    return (
        (r00, r10, r20, itx),
        (r01, r11, r21, ity),
        (r02, r12, r22, itz),
        (0.0, 0.0, 0.0, 1.0),
    )


def _mat4_from_axis2_3d(loc, axis_z=None, ref_x=None):
    """Exact 4x4 matrix from IFCAXIS2PLACEMENT3D(Location, Axis, RefDirection) with Gram-Schmidt."""
    z = _v3_norm(axis_z if axis_z is not None else (0.0, 0.0, 1.0), (0.0, 0.0, 1.0))
    rx_in = ref_x if ref_x is not None else (1.0, 0.0, 0.0)
    proj = _v3_dot(rx_in, z)
    xr = _v3_sub(rx_in, _v3_scale(z, proj))
    if _v3_len(xr) <= 1e-9:
        fb = (1.0, 0.0, 0.0) if abs(z[0]) < 0.9 else (0.0, 1.0, 0.0)
        xr = _v3_sub(fb, _v3_scale(z, _v3_dot(fb, z)))
    x = _v3_norm(xr, (1.0, 0.0, 0.0))
    y = _v3_norm(_v3_cross(z, x), (0.0, 1.0, 0.0))
    return (
        (x[0], y[0], z[0], loc[0]),
        (x[1], y[1], z[1], loc[1]),
        (x[2], y[2], z[2], loc[2]),
        (0.0, 0.0, 0.0, 1.0),
    )


def _mat4_from_axis2_2d(loc2, ref2=None):
    """Exact 4x4 matrix from IFCAXIS2PLACEMENT2D(Location, RefDirection)."""
    dx, dy = (ref2[0], ref2[1]) if ref2 is not None else (1.0, 0.0)
    ln = math.hypot(dx, dy)
    if ln <= 1e-12:
        ux, uy = 1.0, 0.0
    else:
        ux, uy = dx / ln, dy / ln
    vx, vy = -uy, ux
    return (
        (ux, vx, 0.0, loc2[0]),
        (uy, vy, 0.0, loc2[1]),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    )


def _mat4_from_cartesian_op(axis1, axis2, local_origin, s1=1.0, s2=1.0, s3=1.0, axis3=None):
    """Exact 4x4 matrix from IFCCARTESIANTRANSFORMATIONOPERATOR3D / 3DNONUNIFORM."""
    u1 = _v3_norm(axis1 if axis1 is not None else (1.0, 0.0, 0.0), (1.0, 0.0, 0.0))
    a2 = axis2 if axis2 is not None else (0.0, 1.0, 0.0)
    u2_raw = _v3_sub(a2, _v3_scale(u1, _v3_dot(a2, u1)))
    if _v3_len(u2_raw) <= 1e-9:
        fb = (0.0, 1.0, 0.0) if abs(u1[1]) < 0.9 else (0.0, 0.0, 1.0)
        u2_raw = _v3_sub(fb, _v3_scale(u1, _v3_dot(fb, u1)))
    u2 = _v3_norm(u2_raw, (0.0, 1.0, 0.0))
    u3_base = _v3_norm(_v3_cross(u1, u2), (0.0, 0.0, 1.0))
    if axis3 is not None:
        a3 = _v3_norm(axis3, u3_base)
        u3 = u3_base if _v3_dot(a3, u3_base) >= 0.0 else _v3_scale(u3_base, -1.0)
    else:
        u3 = u3_base
    return (
        (u1[0] * s1, u2[0] * s2, u3[0] * s3, local_origin[0]),
        (u1[1] * s1, u2[1] * s2, u3[1] * s3, local_origin[1]),
        (u1[2] * s1, u2[2] * s2, u3[2] * s3, local_origin[2]),
        (0.0, 0.0, 0.0, 1.0),
    )


def _transform_mesh(verts, tris, mat):
    if not verts or not tris:
        return [], []
    out_v = [_mat4_transform_pt(mat, p) for p in verts]
    if _mat4_det3(mat) < 0.0:
        out_t = [(c, b, a) for a, b, c in tris]
    else:
        out_t = list(tris)
    return out_v, out_t


# ---------------------------------------------------------------------------
# STEP-SPF Positional Argument Tokenizer
# ---------------------------------------------------------------------------
def _split_ifc_args(text):
    """Split top-level comma-separated STEP-SPF arguments respecting (...) and '...'."""
    args, buf = [], []
    depth, in_str, i, n = 0, False, 0, len(text)
    while i < n:
        ch = text[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    in_str = False
        elif ch == "'":
            in_str = True
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(buf).strip())
            buf.clear()
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or args:
        args.append(tail)
    return args


def _strip_parens(tok):
    s = (tok or "").strip()
    if len(s) >= 2 and s[0] == "(" and s[-1] == ")":
        return s[1:-1].strip()
    return s


def _parse_ref(tok):
    if not tok:
        return None
    s = tok.strip()
    if s in ("$", "*"):
        return None
    m = _IFC_REF_RE.fullmatch(s)
    if m:
        return int(m.group(1))
    return None


def _parse_ref_list(tok):
    if not tok or tok.strip() in ("$", "*"):
        return []
    return [int(x) for x in _IFC_REF_RE.findall(tok)]


def _parse_float(tok, default=None):
    if not tok:
        return default
    s = tok.strip()
    if s in ("$", "*"):
        return default
    # Handle typed wrappers like IFCLENGTHMEASURE(0.3048) or IFCPLANEANGLEMEASURE(90.)
    m = _FLOAT_RE.search(s)
    if not m:
        return default
    try:
        v = float(m.group(0).replace("D", "E").replace("d", "e"))
        return v if math.isfinite(v) else default
    except ValueError:
        return default


def _parse_float_list(tok):
    if not tok or tok.strip() in ("$", "*"):
        return []
    out = []
    for x in _FLOAT_RE.findall(tok):
        try:
            v = float(x.replace("D", "E").replace("d", "e"))
            if math.isfinite(v):
                out.append(v)
        except ValueError:
            pass
    return out


_IFC_X2_RE = re.compile(r"\\X2\\([0-9A-Fa-f]+)\\X0\\")
_IFC_X4_RE = re.compile(r"\\X4\\([0-9A-Fa-f]+)\\X0\\")
_IFC_X1_RE = re.compile(r"\\X\\([0-9A-Fa-f]{2})")


def _decode_step_str(raw):
    s = raw.replace("''", "'")

    def _dec_x2(m):
        hx = m.group(1)
        try:
            return bytes.fromhex(hx).decode("utf-16-be", errors="replace")
        except Exception:
            return m.group(0)

    def _dec_x4(m):
        hx = m.group(1)
        try:
            return bytes.fromhex(hx).decode("utf-32-be", errors="replace")
        except Exception:
            return m.group(0)

    def _dec_x1(m):
        try:
            return bytes.fromhex(m.group(1)).decode("latin-1")
        except Exception:
            return m.group(0)

    s = _IFC_X2_RE.sub(_dec_x2, s)
    s = _IFC_X4_RE.sub(_dec_x4, s)
    s = _IFC_X1_RE.sub(_dec_x1, s)
    return s.replace("\\\\", "\\")


def _parse_str(tok, default=None):
    if not tok:
        return default
    m = _IFC_STR_RE.search(tok)
    if not m:
        return default
    return _decode_step_str(m.group(1))


def _parse_enum(tok, default=""):
    s = (tok or "").strip()
    if len(s) >= 2 and s[0] == "." and s[-1] == ".":
        return s[1:-1].upper()
    return default


def _parse_bool(tok, default=True):
    e = _parse_enum(tok)
    if e == "F":
        return False
    if e == "T":
        return True
    return default


def _parse_ifc_entities(text):
    """Parse STEP-SPF DATA section into {eid: (ETYPE_UPPER, raw_args_str)}, handling multi-line & multi-stmt lines."""
    clean = _IFC_COMMENT_RE.sub(" ", text)
    m_data = re.search(r"\bDATA\s*;", clean, re.IGNORECASE)
    if not m_data:
        return {}
    start = m_data.end()
    m_end = re.search(r"\bENDSEC\s*;", clean[start:], re.IGNORECASE)
    body = clean[start:start + m_end.start()] if m_end else clean[start:]

    entities = {}
    buf = []
    in_str = False
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and body[i + 1] == "'":
                    buf.append("'")
                    i += 1
                else:
                    in_str = False
        elif ch == "'":
            in_str = True
            buf.append(ch)
        elif ch == ";":
            buf.append(";")
            stmt = "".join(buf).strip()
            buf.clear()
            if stmt:
                m = _IFC_ENTITY_RE.match(stmt)
                if m:
                    entities[int(m.group(1))] = (m.group(2).upper(), m.group(3))
        else:
            buf.append(ch)
        i += 1
    return entities


def _resolve_ifc_units(entities):
    """Resolve (length_scale_to_m, angle_scale_to_rad) from IFCUNITASSIGNMENT / IFCSIUNIT / IFCCONVERSIONBASEDUNIT."""
    def _unit_scale(uid, visited=frozenset()):
        if uid is None or uid in visited or uid not in entities:
            return None, None
        utype, uargs_str = entities[uid]
        uargs = _split_ifc_args(uargs_str)
        if utype == "IFCSIUNIT" and len(uargs) >= 4:
            unit_type = _parse_enum(uargs[1])
            prefix = _parse_enum(uargs[2])
            name = _parse_enum(uargs[3])
            if unit_type == "LENGTHUNIT" and name == "METRE":
                return "LENGTHUNIT", _SI_PREFIX_SCALE.get(prefix, 1.0)
            if unit_type == "PLANEANGLEUNIT" and name == "RADIAN":
                return "PLANEANGLEUNIT", _SI_PREFIX_SCALE.get(prefix, 1.0)
        elif utype == "IFCCONVERSIONBASEDUNIT" and len(uargs) >= 4:
            unit_type = _parse_enum(uargs[1])
            uname = (_parse_str(uargs[2], "") or "").upper()
            mwu_id = _parse_ref(uargs[3])
            if mwu_id in entities and entities[mwu_id][0] == "IFCMEASUREWITHUNIT":
                m_args = _split_ifc_args(entities[mwu_id][1])
                factor = _parse_float(m_args[0], None) if len(m_args) >= 1 else None
                base_id = _parse_ref(m_args[1]) if len(m_args) >= 2 else None
                _bt, base_sc = _unit_scale(base_id, visited | {uid})
                if factor is not None:
                    return unit_type, factor * (base_sc if base_sc is not None else 1.0)
            if unit_type == "LENGTHUNIT":
                if "INCH" in uname:
                    return "LENGTHUNIT", 0.0254
                if "FOOT" in uname or "FEET" in uname:
                    return "LENGTHUNIT", 0.3048
            if unit_type == "PLANEANGLEUNIT" and "DEGREE" in uname:
                return "PLANEANGLEUNIT", math.pi / 180.0
        return None, None

    length_scale = None
    angle_scale = None

    # 1. Prefer IFCPROJECT -> UnitsInContext (arg 8)
    unit_assign_ids = []
    for eid, (etype, args_str) in entities.items():
        if etype == "IFCPROJECT":
            args = _split_ifc_args(args_str)
            if len(args) >= 9:
                ua = _parse_ref(args[8])
                if ua is not None:
                    unit_assign_ids.append(ua)
    for eid, (etype, _args_str) in entities.items():
        if etype == "IFCUNITASSIGNMENT" and eid not in unit_assign_ids:
            unit_assign_ids.append(eid)

    for ua_id in unit_assign_ids:
        if ua_id not in entities or entities[ua_id][0] != "IFCUNITASSIGNMENT":
            continue
        for uid in _parse_ref_list(entities[ua_id][1]):
            ut, sc = _unit_scale(uid)
            if ut == "LENGTHUNIT" and length_scale is None and sc is not None and sc > 0:
                length_scale = sc
            elif ut == "PLANEANGLEUNIT" and angle_scale is None and sc is not None and sc > 0:
                angle_scale = sc
        if length_scale is not None and angle_scale is not None:
            break

    # 2. Fallback scan of standalone IFCSIUNITs
    if length_scale is None or angle_scale is None:
        for eid, (etype, _args_str) in entities.items():
            if etype in ("IFCSIUNIT", "IFCCONVERSIONBASEDUNIT"):
                ut, sc = _unit_scale(eid)
                if ut == "LENGTHUNIT" and length_scale is None and sc is not None and sc > 0:
                    length_scale = sc
                elif ut == "PLANEANGLEUNIT" and angle_scale is None and sc is not None and sc > 0:
                    angle_scale = sc

    return (length_scale if length_scale is not None else 1.0,
            angle_scale if angle_scale is not None else 1.0)
