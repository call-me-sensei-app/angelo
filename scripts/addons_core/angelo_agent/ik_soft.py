# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live cycle-free Soft-IK rig driver & inverse-reach math for Angelo IK limbs.

Pure math helpers import NO ``bpy`` and NO ``numpy`` so host tests can verify
algebraic parity and inverse-reach stability without Blender.

Topology per limb (strictly acyclic):
    Upstream parent
    ├── MCH_IK_<upper> -> MCH_IK_<lower> -> MCH_IK_<end> [IK -> SoftTarget]
    └── SoftRoot (same rest head/orient/parent as MCH_IK_<upper>, length = L1 + L2)
        └── SoftGauge (connected child at SoftRoot.tail)

    Unparented (use_connect=False, identity pose):
    └── SoftTarget
        ├── Copy Location <- SoftRoot   (influence = 1.0, POSE -> POSE)
        └── Copy Location <- IK_<end>   (influence = k via pure-C Simple Expression)

Both ``d = LOC_DIFF(SoftRoot, IK_<end>)`` and ``l = LOC_DIFF(SoftRoot, SoftGauge)``
scale linearly under uniform object or inherited parent scaling so ``r = d / l`` is
scale-invariant. Default ``angelo_soft_ik = 0.0`` preserves exact v4.0.0 behavior.
"""

import math

# Pure-C Simple Expression (zero Python execution required, works with auto-execute OFF).
SOFT_IK_EXPRESSION = (
    "1 if w<=0 or l<=0 or s<0 or m<=s or m>1 or d<=s*l "
    "else 1-min(w,1)*(1-min(1,(m-(m-s)*exp((s-d/l)/(m-s)))*l/d))"
)

SOFT_MARK = "angelo_soft_ik_helper"   # "root" | "gauge" | "target"
SOFT_FOR = "angelo_soft_ik_for"       # limb["end"]
SOFT_CON_ROOT = "Angelo SoftIK Root"
SOFT_CON_EFF = "Angelo SoftIK Effector"

PROP_STRENGTH = "angelo_soft_ik"
PROP_RATIO = "angelo_soft_ik_ratio"
PROP_MAX = "angelo_soft_ik_max"

DEFAULT_SOFT_RATIO = 0.955
DEFAULT_MAX_RATIO = 0.994
MIN_SOFT_RATIO = 0.80
MAX_SOFT_RATIO = 0.995
MIN_MAX_RATIO = 0.85
MAX_MAX_RATIO = 0.999
MAX_INVERSE_RATIO_CAP = 2.5


def soft_ik_effective_ratio(raw_ratio, strength=1.0, soft_ratio=DEFAULT_SOFT_RATIO, max_ratio=DEFAULT_MAX_RATIO):
    """Evaluate ``G(r) = (1 - w) * r + w * F(r)`` matching ``SOFT_IK_EXPRESSION``."""
    r = float(raw_ratio)
    w = max(0.0, min(1.0, float(strength)))
    s = float(soft_ratio)
    m = float(max_ratio)
    if not (math.isfinite(r) and math.isfinite(w) and math.isfinite(s) and math.isfinite(m)):
        return r
    if w <= 0.0 or s < 0.0 or m <= s or m > 1.0 or r <= s:
        return r
    band = m - s
    f_r = m - band * math.exp((s - r) / band)
    return (1.0 - w) * r + w * f_r


def soft_ik_influence(d, l, w, s=DEFAULT_SOFT_RATIO, m=DEFAULT_MAX_RATIO):
    """Exact scalar mirror of ``SOFT_IK_EXPRESSION`` for host parity tests."""
    d_f, l_f, w_f, s_f, m_f = float(d), float(l), float(w), float(s), float(m)
    if w_f <= 0.0 or l_f <= 0.0 or s_f < 0.0 or m_f <= s_f or m_f > 1.0 or d_f <= s_f * l_f:
        return 1.0
    ratio = (m_f - (m_f - s_f) * math.exp((s_f - d_f / l_f) / (m_f - s_f))) * l_f / d_f
    return 1.0 - min(w_f, 1.0) * (1.0 - min(1.0, ratio))


def invert_soft_ik_ratio(
    desired_ratio,
    strength=1.0,
    soft_ratio=DEFAULT_SOFT_RATIO,
    max_ratio=DEFAULT_MAX_RATIO,
    *,
    tol=1e-7,
    max_iter=64,
    max_ratio_cap=MAX_INVERSE_RATIO_CAP,
):
    """Invert ``G(r) = y`` for ``r >= y``; returns ``(r_raw, status)``.

    ``status`` is ``'EXACT'`` when solved within ``tol``, ``'BELOW_ONSET'`` when
    ``y <= s`` or ``w <= 0``, or ``'CLAMPED_ASYMPTOTE'`` when ``y`` meets/exceeds
    the reachable asymptote (e.g. ``w == 1`` and ``y >= m``) or exceeds ``max_ratio_cap``.
    """
    y = float(desired_ratio)
    w = max(0.0, min(1.0, float(strength)))
    s = float(soft_ratio)
    m = float(max_ratio)
    cap = max(1.05, float(max_ratio_cap))
    if not math.isfinite(y) or y <= 0.0:
        return max(0.0, y) if math.isfinite(y) else 0.0, "BELOW_ONSET"
    if w <= 1e-9 or s < 0.0 or m <= s or m > 1.0 or y <= s:
        return y, "BELOW_ONSET"

    if w >= 1.0 - 1e-9:
        if y >= m:
            return cap, "CLAMPED_ASYMPTOTE"
        g_cap = soft_ik_effective_ratio(cap, 1.0, s, m)
        if y > g_cap + tol:
            return cap, "CLAMPED_ASYMPTOTE"
        if y >= g_cap:
            return cap, "EXACT"
        band = m - s
        r_exact = s - band * math.log(max((m - y) / band, 1e-15))
        if r_exact > cap + 1e-9:
            return cap, "CLAMPED_ASYMPTOTE"
        return min(cap, r_exact), "EXACT"

    # 0 < w < 1: G(r) is strictly increasing and concave on [s, +inf).
    g_cap = soft_ik_effective_ratio(cap, w, s, m)
    if y >= g_cap:
        return cap, "CLAMPED_ASYMPTOTE"
    lo = y
    hi = min(cap, s + (y - s) / max(1.0 - w, 1e-9))
    if soft_ik_effective_ratio(hi, w, s, m) < y:
        hi = cap
    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        gm = soft_ik_effective_ratio(mid, w, s, m)
        if abs(gm - y) <= tol:
            return mid, "EXACT"
        if gm < y:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi), "EXACT"


def _set_prop_with_ui(pb, key, value, *, lo, hi, default, desc):
    pb[key] = float(value)
    try:
        ui = pb.id_properties_ui(key)
        ui.update(min=float(lo), max=float(hi), soft_min=float(lo), soft_max=float(hi), default=float(default), description=desc)
    except Exception:
        pass


def _soft_driver_path(target_bone_name):
    import bpy
    esc_b = bpy.utils.escape_identifier(target_bone_name)
    esc_c = bpy.utils.escape_identifier(SOFT_CON_EFF)
    return f'pose.bones["{esc_b}"].constraints["{esc_c}"].influence'


def _find_driver(obj, data_path):
    ad = getattr(obj, "animation_data", None)
    if ad is None:
        return None
    for fc in getattr(ad, "drivers", ()):
        if fc.data_path == data_path:
            return fc
    return None


def _check_uniform_similarity(obj):
    """Refuse non-uniform object scale or shear that invalidates LOC_DIFF / SoftGauge length parity."""
    m3 = obj.matrix_world.to_3x3()
    cols = [m3.col[0], m3.col[1], m3.col[2]]
    lens = [c.length for c in cols]
    if min(lens) < 1e-6:
        raise ValueError(f"Armature {obj.name!r} has degenerate zero scale; apply scale before Live Soft-IK")
    if max(lens) / min(lens) > 1.01:
        raise ValueError(
            f"Armature {obj.name!r} has non-uniform object scale ({lens[0]:.3f}, {lens[1]:.3f}, {lens[2]:.3f}); "
            "apply scale (Ctrl+A -> Scale) before using Live Soft-IK"
        )
    for i in range(3):
        for j in range(i + 1, 3):
            if abs(cols[i].dot(cols[j]) / (lens[i] * lens[j])) > 0.02:
                raise ValueError(
                    f"Armature {obj.name!r} has a sheared world transform; apply transform before using Live Soft-IK"
                )


def _same_obj(a, b):
    """Compare two Blender objects safely across original and evaluated Copy-on-Write instances."""
    if a is None or b is None:
        return False
    return getattr(a, "original", a) == getattr(b, "original", b)


def _driver_signature_valid(obj, fc, root_name, gauge_name, effector_name):
    """Verify the Soft-IK driver is unmuted, simple-expression, valid, and bound to exact expected targets."""
    import bpy
    if fc is None or getattr(fc, "mute", False):
        return False
    if len(getattr(fc, "modifiers", ())) > 0:
        return False
    drv = getattr(fc, "driver", None)
    if drv is None or drv.type != "SCRIPTED" or drv.expression != SOFT_IK_EXPRESSION:
        return False
    if not getattr(drv, "is_simple_expression", False) or not getattr(drv, "is_valid", False):
        return False
    vars_by_name = {v.name: v for v in getattr(drv, "variables", ())}
    if set(vars_by_name) != {"d", "l", "w", "s", "m"}:
        return False
    for vname, b0, b1 in (("d", root_name, effector_name), ("l", root_name, gauge_name)):
        v = vars_by_name[vname]
        if v.type != "LOC_DIFF" or len(v.targets) < 2:
            return False
        if not _same_obj(v.targets[0].id, obj) or v.targets[0].bone_target != b0 or v.targets[0].transform_space != "WORLD_SPACE":
            return False
        if not _same_obj(v.targets[1].id, obj) or v.targets[1].bone_target != b1 or v.targets[1].transform_space != "WORLD_SPACE":
            return False
    esc_e = bpy.utils.escape_identifier(effector_name)
    for vname, pkey in (("w", PROP_STRENGTH), ("s", PROP_RATIO), ("m", PROP_MAX)):
        v = vars_by_name[vname]
        if v.type != "SINGLE_PROP" or len(v.targets) < 1:
            return False
        if not _same_obj(v.targets[0].id, obj) or v.targets[0].data_path != f'pose.bones["{esc_e}"]["{pkey}"]':
            return False
    return True


def resolve_soft_ik(obj, limb):
    """Authoritatively verify and resolve owned Soft-IK helpers for ``limb``, or return ``None``."""
    from . import ik_controls_setup as ics
    if obj is None or obj.type != "ARMATURE" or obj.data is None or not limb:
        return None
    end_name = limb.get("end")
    eff_name = limb.get("effector")
    if not end_name or not eff_name or eff_name not in obj.pose.bones:
        return None
    mech = ics.mechanism(obj, limb)
    if mech is None:
        return None
    m_upper, _m_lower, m_tip = mech

    db = obj.data.bones
    pb = obj.pose.bones
    by_kind = {"root": [], "gauge": [], "target": []}
    for b in db:
        if b.get(SOFT_FOR) == end_name:
            k = b.get(SOFT_MARK)
            if k in by_kind:
                by_kind[k].append(b.name)
    if any(len(v) != 1 for v in by_kind.values()):
        return None

    root_n, gauge_n, tgt_n = by_kind["root"][0], by_kind["gauge"][0], by_kind["target"][0]
    if not all(n in pb for n in (root_n, gauge_n, tgt_n)):
        return None
    # Verify exact hierarchy: SoftRoot shares m_upper.parent, SoftGauge connected to SoftRoot, SoftTarget unparented.
    expected_parent = db[m_upper].parent.name if db[m_upper].parent is not None else None
    actual_parent = db[root_n].parent.name if db[root_n].parent is not None else None
    if actual_parent != expected_parent or db[root_n].use_connect:
        return None
    if db[gauge_n].parent is None or db[gauge_n].parent.name != root_n or not db[gauge_n].use_connect:
        return None
    if db[tgt_n].parent is not None or db[tgt_n].use_connect:
        return None

    # Verify Copy Location stack order, spaces, mute flags, and targets.
    t_pb = pb[tgt_n]
    cons = list(t_pb.constraints)
    c_root = t_pb.constraints.get(SOFT_CON_ROOT)
    c_eff = t_pb.constraints.get(SOFT_CON_EFF)
    if c_root is None or c_eff is None or cons.index(c_root) >= cons.index(c_eff):
        return None
    if (
        c_root.type != "COPY_LOCATION" or c_root.mute or not _same_obj(c_root.target, obj) or c_root.subtarget != root_n
        or c_root.target_space != "POSE" or c_root.owner_space != "POSE"
        or c_root.use_offset or abs(float(c_root.head_tail)) > 1e-5 or float(c_root.influence) < 0.999
        or not (c_root.use_x and c_root.use_y and c_root.use_z)
        or (c_root.invert_x or c_root.invert_y or c_root.invert_z)
    ):
        return None
    if (
        c_eff.type != "COPY_LOCATION" or c_eff.mute or not _same_obj(c_eff.target, obj) or c_eff.subtarget != eff_name
        or c_eff.target_space != "POSE" or c_eff.owner_space != "POSE"
        or c_eff.use_offset or abs(float(c_eff.head_tail)) > 1e-5
        or not (c_eff.use_x and c_eff.use_y and c_eff.use_z)
        or (c_eff.invert_x or c_eff.invert_y or c_eff.invert_z)
    ):
        return None
    # Refuse interfering active constraints stacked after c_eff on SoftTarget.
    for extra_c in cons[cons.index(c_eff) + 1:]:
        if not getattr(extra_c, "mute", False) and float(getattr(extra_c, "influence", 0.0)) > 1e-4:
            return None

    # Verify terminal IK constraint actually routes through SoftTarget and is active.
    ik_con = pb[m_tip].constraints.get(ics._IK_CON) if m_tip in pb else None
    if (
        ik_con is None or ik_con.type != "IK" or getattr(ik_con, "mute", False)
        or float(getattr(ik_con, "influence", 0.0)) < 0.999
        or not _same_obj(ik_con.target, obj) or ik_con.subtarget != tgt_n
    ):
        return None

    dpath = _soft_driver_path(tgt_n)
    fc = _find_driver(obj, dpath)
    if not _driver_signature_valid(obj, fc, root_n, gauge_n, eff_name):
        return None

    eff_pb = pb[eff_name]
    strength = float(eff_pb.get(PROP_STRENGTH, 0.0))
    soft_ratio = float(eff_pb.get(PROP_RATIO, DEFAULT_SOFT_RATIO))
    max_ratio = float(eff_pb.get(PROP_MAX, DEFAULT_MAX_RATIO))
    return {
        "end": end_name,
        "effector": eff_name,
        "root": root_n,
        "gauge": gauge_n,
        "target": tgt_n,
        "constraints": (c_root, c_eff),
        "driver_fcurve": fc,
        "driver_path": dpath,
        "strength": strength,
        "soft_ratio": soft_ratio,
        "max_ratio": max_ratio,
        "driver_simple": bool(getattr(fc.driver, "is_simple_expression", False)),
        "driver_valid": bool(getattr(fc.driver, "is_valid", False)),
    }


def soft_ik_driver_paths(obj, limbs_list=None):
    """Return exact set of owned Soft-IK driver RNA paths (exempted from ``ik_controls.driven``)."""
    from . import ik_controls_setup as ics
    out = set()
    if obj is None or obj.type != "ARMATURE" or obj.data is None:
        return out
    chosen = limbs_list if limbs_list is not None else ics.limbs(obj)
    for limb in chosen:
        info = resolve_soft_ik(obj, limb)
        if info is not None:
            out.add(info["driver_path"])
    return out


def _preflight_cycle_safe(obj, limb, mech):
    """Traverse parent chains, constraints (including zero-influence), and drivers to prove zero cycles."""
    import re
    db = obj.data.bones
    pb = obj.pose.bones
    m_upper, m_lower, m_tip = mech
    solved = {limb["upper"], limb["lower"], limb["end"], m_upper, m_lower, m_tip}
    eff_name = limb["effector"]
    pole_name = limb.get("pole")
    u_parent = db[m_upper].parent.name if db[m_upper].parent is not None else None

    # Build upstream dependency map across parents, ALL pose-bone constraints, and object drivers.
    driver_deps = {}
    ad = getattr(obj, "animation_data", None)
    if ad is not None:
        pb_re = re.compile(r"""pose\.bones\[(['"])((?:\\.|(?!\1).)+)\1\]""")
        def _unesc(s):
            return s.replace(r'\"', '"').replace(r"\'", "'").replace(r'\\', '\\')
        for fc in getattr(ad, "drivers", ()):
            m_owner = pb_re.search(fc.data_path or "")
            if not m_owner:
                continue
            owner_bn = _unesc(m_owner.group(2))
            for var in getattr(fc.driver, "variables", ()):
                for tgt in getattr(var, "targets", ()):
                    if tgt.id != obj:
                        continue
                    if getattr(tgt, "bone_target", ""):
                        driver_deps.setdefault(owner_bn, set()).add(tgt.bone_target)
                    m_ref = pb_re.search(getattr(tgt, "data_path", "") or "")
                    if m_ref:
                        driver_deps.setdefault(owner_bn, set()).add(_unesc(m_ref.group(2)))

    def _upstream_reaches_solved(start_bn):
        visited = set()
        stack = [start_bn]
        while stack:
            cur = stack.pop()
            if not cur or cur in visited:
                continue
            visited.add(cur)
            if cur in solved:
                return cur
            b = db.get(cur)
            if b is not None and b.parent is not None and b.parent.name not in visited:
                stack.append(b.parent.name)
            p = pb.get(cur)
            if p is not None:
                for c in p.constraints:
                    if getattr(c, "target", None) == obj and getattr(c, "subtarget", ""):
                        if c.subtarget not in visited:
                            stack.append(c.subtarget)
            for dep in driver_deps.get(cur, ()):
                if dep not in visited:
                    stack.append(dep)
        return None

    for label, seed in (("Effector", eff_name), ("Limb parent", u_parent), ("Pole", pole_name)):
        if not seed:
            continue
        hit = _upstream_reaches_solved(seed)
        if hit is not None:
            raise ValueError(
                f"{label} {seed!r} depends upstream on solved limb bone {hit!r}; cannot install cycle-free Soft-IK"
            )


def _wire_soft_driver(obj, target_name, root_name, gauge_name, effector_name):
    """Create and validate the pure-C Simple Expression driver on ``SoftTarget``'s effector Copy Location."""
    import bpy
    from .rig_edit import RigError

    t_pb = obj.pose.bones[target_name]
    c_eff = t_pb.constraints[SOFT_CON_EFF]
    dpath = _soft_driver_path(target_name)
    existing = _find_driver(obj, dpath)
    if existing is not None:
        raise ValueError(
            f"Conflicting driver already exists on {dpath!r}; remove it cleanly before installing Live Soft-IK"
        )

    fc = c_eff.driver_add("influence")
    drv = fc.driver
    drv.type = "SCRIPTED"
    drv.use_self = False

    def _add_loc_diff(var_name, bone_a, bone_b):
        v = drv.variables.new()
        v.name = var_name
        v.type = "LOC_DIFF"
        v.targets[0].id = obj
        v.targets[0].bone_target = bone_a
        v.targets[0].transform_space = "WORLD_SPACE"
        v.targets[1].id = obj
        v.targets[1].bone_target = bone_b
        v.targets[1].transform_space = "WORLD_SPACE"

    def _add_prop(var_name, prop_key):
        v = drv.variables.new()
        v.name = var_name
        v.type = "SINGLE_PROP"
        v.targets[0].id_type = "OBJECT"
        v.targets[0].id = obj
        esc_e = bpy.utils.escape_identifier(effector_name)
        v.targets[0].data_path = f'pose.bones["{esc_e}"]["{prop_key}"]'

    _add_loc_diff("d", root_name, effector_name)
    _add_loc_diff("l", root_name, gauge_name)
    _add_prop("w", PROP_STRENGTH)
    _add_prop("s", PROP_RATIO)
    _add_prop("m", PROP_MAX)

    drv.expression = SOFT_IK_EXPRESSION
    if not getattr(drv, "is_simple_expression", False):
        obj.animation_data.drivers.remove(fc)
        raise RigError("soft_ik_not_simple")
    return fc


def install_soft_ik(
    obj,
    *,
    ends=None,
    strength=1.0,
    soft_ratio=DEFAULT_SOFT_RATIO,
    max_ratio=DEFAULT_MAX_RATIO,
):
    """Transactionally and idempotently install or update live Simple-Expression Soft-IK on Angelo IK limbs."""
    import bpy
    from mathutils import Vector
    from . import ik_controls_setup as ics
    from .rig_edit import RigError, edit_bones, new_bone

    if obj is None or obj.type != "ARMATURE" or obj.data is None:
        raise ValueError("Live Soft-IK requires an ARMATURE object")
    if (
        obj.library is not None or obj.data.library is not None
        or getattr(obj, "override_library", None) is not None
        or getattr(obj.data, "override_library", None) is not None
    ):
        raise ValueError(f"Armature {obj.name!r} is linked or a library override and cannot be edited")
    _check_uniform_similarity(obj)
    rs = max(MIN_SOFT_RATIO, min(MAX_SOFT_RATIO, float(soft_ratio)))
    rm = max(rs + 0.002, min(MAX_MAX_RATIO, float(max_ratio)))
    w = max(0.0, min(1.0, float(strength)))

    if ends is not None and len(ends) == 0:
        raise RigError("no_ik")
    all_limbs = ics.limbs(obj)
    chosen = [lb for lb in all_limbs if ends is None or lb["end"] in ends]
    if not chosen:
        raise RigError("no_ik")

    # 1. Preflight ALL target limbs BEFORE any mutation.
    to_update = []
    to_create = []
    for limb in chosen:
        mech = ics.mechanism(obj, limb)
        if mech is None:
            raise ValueError(f"Limb {limb['end']!r} is missing its Angelo IK mechanism bones")
        m_tip = mech[2]
        ik_con = obj.pose.bones[m_tip].constraints.get(ics._IK_CON) if m_tip in obj.pose.bones else None
        if ik_con is None or ik_con.type != "IK":
            raise ValueError(f"Limb {limb['end']!r} is missing its terminal Angelo IK constraint on {m_tip!r}")
        existing = resolve_soft_ik(obj, limb)
        if existing is not None:
            _preflight_cycle_safe(obj, limb, mech)
            to_update.append((limb, mech, existing))
            continue
        # Refuse partial/corrupt/unowned helpers instead of silently deleting them.
        orphan_helpers = [b.name for b in obj.data.bones if b.get(SOFT_FOR) == limb["end"] and b.get(SOFT_MARK)]
        if orphan_helpers:
            raise ValueError(
                f"Limb {limb['end']!r} has malformed or conflicting Soft-IK helper bones ({', '.join(orphan_helpers)}); "
                "remove Soft-IK cleanly before reinstalling"
            )
        _preflight_cycle_safe(obj, limb, mech)
        to_create.append((limb, mech, ik_con.subtarget))

    # Snapshot exact pre-state of effector properties and IK subtargets for transactional rollback.
    prop_backup = {}
    for limb, _mech, _extra in [*to_update, *to_create]:
        eff_name = limb["effector"]
        if eff_name not in prop_backup:
            epb = obj.pose.bones[eff_name]
            prop_backup[eff_name] = {
                k: (k in epb, epb.get(k)) for k in (PROP_STRENGTH, PROP_RATIO, PROP_MAX)
            }

    created_bones = []
    created_drivers = []
    retargeted_ik = []
    updated = []

    def _rollback():
        for m_tip_n, old_sub in reversed(retargeted_ik):
            pb_t = obj.pose.bones.get(m_tip_n)
            if pb_t is not None:
                ic = pb_t.constraints.get(ics._IK_CON)
                if ic is not None and ic.type == "IK":
                    ic.subtarget = old_sub
        ad = getattr(obj, "animation_data", None)
        if ad is not None:
            for dpath in reversed(created_drivers):
                fc_d = _find_driver(obj, dpath)
                if fc_d is not None:
                    ad.drivers.remove(fc_d)
        if created_bones:
            try:
                with edit_bones(obj) as edit:
                    for bn in created_bones:
                        if bn in edit:
                            edit.remove(edit[bn])
            except Exception:
                pass
        for eff_n, pmap in prop_backup.items():
            epb = obj.pose.bones.get(eff_n)
            if epb is None:
                continue
            for k, (had, val) in pmap.items():
                if had:
                    epb[k] = val
                elif k in epb:
                    del epb[k]
        obj.update_tag()
        if bpy.context.view_layer is not None:
            bpy.context.view_layer.update()

    try:
        # 2. Update already-installed limbs.
        for limb, _mech, _existing in to_update:
            eff_pb = obj.pose.bones[limb["effector"]]
            _set_prop_with_ui(eff_pb, PROP_STRENGTH, w, lo=0.0, hi=1.0, default=0.0, desc="Live Soft-IK strength")
            _set_prop_with_ui(eff_pb, PROP_RATIO, rs, lo=MIN_SOFT_RATIO, hi=MAX_SOFT_RATIO, default=DEFAULT_SOFT_RATIO, desc="Soft-IK onset reach ratio")
            _set_prop_with_ui(eff_pb, PROP_MAX, rm, lo=MIN_MAX_RATIO, hi=MAX_MAX_RATIO, default=DEFAULT_MAX_RATIO, desc="Soft-IK max reach ratio")
            updated.append(limb["end"])

        # 3. Create new helper bones in one edit_bones block.
        created_specs = []
        if to_create:
            with edit_bones(obj) as edit:
                for limb, mech, old_sub in to_create:
                    m_upper, m_lower, m_tip = mech
                    eu, el, ee = edit[m_upper], edit[m_lower], edit[limb["effector"]]
                    l0 = float(eu.length) + float(el.length)
                    if l0 <= 1e-6:
                        raise ValueError(f"Limb {limb['end']!r} has zero mechanism length")
                    s_root = new_bone(edit, "MCH_SoftRoot_" + limb["end"], eu.matrix.copy(), l0)
                    created_bones.append(s_root.name)
                    s_root.parent = eu.parent
                    s_root.use_connect = False
                    s_root.use_deform = False
                    s_root.inherit_scale = eu.inherit_scale

                    s_gauge = edit.new("MCH_SoftGauge_" + limb["end"])
                    created_bones.append(s_gauge.name)
                    s_gauge.head = s_root.tail.copy()
                    axis_y = (s_root.tail - s_root.head).normalized() if (s_root.tail - s_root.head).length > 1e-9 else Vector((0.0, 0.0, -1.0))
                    s_gauge.tail = s_gauge.head + axis_y * max(0.02, 0.05 * l0)
                    s_gauge.parent = s_root
                    s_gauge.use_connect = True
                    s_gauge.use_deform = False

                    s_tgt = new_bone(edit, "MCH_SoftTgt_" + limb["end"], ee.matrix.copy(), max(0.02, float(ee.length)))
                    created_bones.append(s_tgt.name)
                    s_tgt.parent = None
                    s_tgt.use_connect = False
                    s_tgt.use_deform = False

                    created_specs.append((limb, mech, old_sub, s_root.name, s_gauge.name, s_tgt.name))

            for limb, mech, old_sub, root_n, gauge_n, tgt_n in created_specs:
                end_name = limb["end"]
                eff_name = limb["effector"]
                for bname, kind in ((root_n, "root"), (gauge_n, "gauge"), (tgt_n, "target")):
                    db_b = obj.data.bones[bname]
                    db_b[SOFT_MARK] = kind
                    db_b[SOFT_FOR] = end_name
                    if kind == "target" and old_sub:
                        db_b["angelo_soft_ik_orig_subtarget"] = str(old_sub)
                    ics.set_bone_visible(obj, bname, False)

                eff_pb = obj.pose.bones[eff_name]
                _set_prop_with_ui(eff_pb, PROP_STRENGTH, w, lo=0.0, hi=1.0, default=0.0, desc="Live Soft-IK strength")
                _set_prop_with_ui(eff_pb, PROP_RATIO, rs, lo=MIN_SOFT_RATIO, hi=MAX_SOFT_RATIO, default=DEFAULT_SOFT_RATIO, desc="Soft-IK onset reach ratio")
                _set_prop_with_ui(eff_pb, PROP_MAX, rm, lo=MIN_MAX_RATIO, hi=MAX_MAX_RATIO, default=DEFAULT_MAX_RATIO, desc="Soft-IK max reach ratio")

                t_pb = obj.pose.bones[tgt_n]
                t_pb.location = (0.0, 0.0, 0.0)
                t_pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
                t_pb.rotation_euler = (0.0, 0.0, 0.0)
                t_pb.scale = (1.0, 1.0, 1.0)

                c_r = t_pb.constraints.new("COPY_LOCATION")
                c_r.name = SOFT_CON_ROOT
                c_r.target = obj
                c_r.subtarget = root_n
                c_r.target_space = "POSE"
                c_r.owner_space = "POSE"
                c_r.head_tail = 0.0
                c_r.use_offset = False
                c_r.influence = 1.0

                c_e = t_pb.constraints.new("COPY_LOCATION")
                c_e.name = SOFT_CON_EFF
                c_e.target = obj
                c_e.subtarget = eff_name
                c_e.target_space = "POSE"
                c_e.owner_space = "POSE"
                c_e.head_tail = 0.0
                c_e.use_offset = False
                c_e.influence = 1.0

                dpath_tgt = _soft_driver_path(tgt_n)
                created_drivers.append(dpath_tgt)
                _wire_soft_driver(obj, tgt_n, root_n, gauge_n, eff_name)

                m_tip = mech[2]
                ik_con = obj.pose.bones[m_tip].constraints[ics._IK_CON]
                retargeted_ik.append((m_tip, old_sub))
                ik_con.subtarget = tgt_n
                updated.append(end_name)

        # 4. Tag object & depsgraph, evaluate, and verify live driver parity against scalar mirror!
        obj.update_tag()
        if bpy.context.view_layer is not None:
            bpy.context.view_layer.update()
        eval_obj = obj
        try:
            deps = bpy.context.evaluated_depsgraph_get()
            if deps is not None:
                eval_obj = obj.evaluated_get(deps)
        except Exception:
            eval_obj = obj
        mw = eval_obj.matrix_world
        pb = eval_obj.pose.bones
        for limb in chosen:
            info = resolve_soft_ik(eval_obj, limb)
            if info is None or not info["driver_simple"] or not info["driver_valid"]:
                raise RigError("soft_ik_driver_invalid")
            r_w = mw @ pb[info["root"]].head
            g_w = mw @ pb[info["gauge"]].head
            e_w = mw @ pb[info["effector"]].head
            t_w = mw @ pb[info["target"]].head
            l_w = (g_w - r_w).length
            if l_w > 1e-6:
                raw_r = (e_w - r_w).length / l_w
                eff_r = (t_w - r_w).length / l_w
                expected_r = soft_ik_effective_ratio(raw_r, info["strength"], info["soft_ratio"], info["max_ratio"])
                if abs(eff_r - expected_r) > 2e-3:
                    raise ValueError(
                        f"Live Soft-IK evaluation parity failed on {limb['end']!r}: "
                        f"evaluated ratio {eff_r:.5f} != expected {expected_r:.5f}"
                    )
    except Exception:
        _rollback()
        raise

    return {
        "limbs_updated": updated,
        "installed_count": len(to_create),
        "strength": round(w, 4),
        "soft_ratio": round(rs, 4),
        "max_ratio": round(rm, 4),
        "status": soft_ik_status(obj, ends=ends),
    }


def remove_soft_ik(obj, *, ends=None):
    """Restore IK constraint subtargets to artist effectors, remove owned drivers, and delete Soft-IK helpers."""
    import bpy
    from . import ik_controls_setup as ics
    from .rig_edit import edit_bones

    if obj is None or obj.type != "ARMATURE" or obj.data is None:
        return {"removed_bones": 0, "restored_limbs": [], "affected_limbs": []}
    if (
        obj.library is not None or obj.data.library is not None
        or getattr(obj, "override_library", None) is not None
        or getattr(obj.data, "override_library", None) is not None
    ):
        raise ValueError(f"Armature {obj.name!r} is linked or a library override and cannot be edited")
    if ends is not None and len(ends) == 0:
        return {"removed_bones": 0, "restored_limbs": [], "affected_limbs": []}

    target_ends = set(ends) if ends is not None else None
    valid_limb_ends = {lb["end"] for lb in ics.limbs(obj)}
    allowed_ends = (valid_limb_ends & target_ends) if target_ends is not None else valid_limb_ends
    restored = []
    affected = set()
    # 1. Restore terminal IK constraint subtarget back to exact pre-install subtarget BEFORE deleting bones.
    for limb in ics.limbs(obj):
        if limb["end"] not in allowed_ends:
            continue
        mech = ics.mechanism(obj, limb)
        if mech is None:
            continue
        m_tip = mech[2]
        ik_con = obj.pose.bones[m_tip].constraints.get(ics._IK_CON) if m_tip in obj.pose.bones else None
        if ik_con is not None and ik_con.type == "IK" and _same_obj(ik_con.target, obj):
            sub_b = obj.data.bones.get(ik_con.subtarget)
            if sub_b is not None and sub_b.get(SOFT_MARK) == "target" and sub_b.get(SOFT_FOR) == limb["end"]:
                orig_sub = str(sub_b.get("angelo_soft_ik_orig_subtarget") or "").strip()
                ik_con.subtarget = orig_sub if (orig_sub and orig_sub in obj.pose.bones) else limb["effector"]
                restored.append(limb["end"])
                affected.add(limb["end"])

    # 2. Remove ONLY owned Soft-IK bones matching valid Angelo IK limbs and non-deform helper prefix.
    soft_bones = []
    for b in obj.data.bones:
        if (
            b.get(SOFT_MARK) in ("root", "gauge", "target")
            and b.get(SOFT_FOR) in allowed_ends
            and not b.use_deform
            and b.name.startswith("MCH_Soft")
        ):
            soft_bones.append(b.name)
            affected.add(str(b.get(SOFT_FOR)))
    ad = getattr(obj, "animation_data", None)
    if ad is not None and soft_bones:
        target_paths = {_soft_driver_path(bn) for bn in soft_bones}
        for fc in list(getattr(ad, "drivers", ())):
            if fc.data_path in target_paths:
                ad.drivers.remove(fc)

    # 3. Remove Soft-IK helper bones and owned effector properties cleanly.
    if soft_bones:
        with edit_bones(obj) as edit:
            for bn in soft_bones:
                if bn in edit:
                    edit.remove(edit[bn])
    for limb in ics.limbs(obj):
        if limb["end"] in affected:
            epb = obj.pose.bones.get(limb["effector"])
            if epb is not None:
                for k in (PROP_STRENGTH, PROP_RATIO, PROP_MAX):
                    if k in epb:
                        del epb[k]
    if soft_bones or restored:
        obj.update_tag()
        if bpy.context.view_layer is not None:
            bpy.context.view_layer.update()
    return {"removed_bones": len(soft_bones), "restored_limbs": restored, "affected_limbs": sorted(affected)}


def soft_ik_status(obj, *, ends=None):
    """Read-only per-limb live Soft-IK status and evaluated world-space raw vs effective reach."""
    from . import ik_controls_setup as ics

    if obj is None or obj.type != "ARMATURE" or obj.data is None:
        return []
    if ends is not None and len(ends) == 0:
        return []
    out = []
    pb = obj.pose.bones
    mw = obj.matrix_world
    for limb in ics.limbs(obj):
        if ends is not None and limb["end"] not in ends:
            continue
        info = resolve_soft_ik(obj, limb)
        if info is None:
            out.append({
                "end": limb["end"],
                "effector": limb["effector"],
                "installed": False,
                "strength": 0.0,
                "soft_ratio": DEFAULT_SOFT_RATIO,
                "max_ratio": DEFAULT_MAX_RATIO,
                "driver_simple": False,
                "driver_valid": False,
            })
            continue
        # Measure world-space distances matching Blender's LOC_DIFF(WORLD_SPACE) driver metric!
        r_pos = mw @ pb[info["root"]].head
        g_pos = mw @ pb[info["gauge"]].head
        e_pos = mw @ pb[info["effector"]].head
        t_pos = mw @ pb[info["target"]].head
        l_len = max((g_pos - r_pos).length, 1e-6)
        raw_r = (e_pos - r_pos).length / l_len
        eff_r = (t_pos - r_pos).length / l_len
        out.append({
            "end": limb["end"],
            "effector": limb["effector"],
            "installed": True,
            "strength": round(info["strength"], 4),
            "soft_ratio": round(info["soft_ratio"], 4),
            "max_ratio": round(info["max_ratio"], 4),
            "driver_simple": info["driver_simple"],
            "driver_valid": info["driver_valid"],
            "raw_ratio": round(raw_r, 5),
            "effective_ratio": round(eff_r, 5),
        })
    return out


def inverse_effector_matrix_armature(obj, limb, visual_end_matrix, pose_map=None):
    """Adjust FK->IK snap effector matrix to invert active live Soft-IK using exact world-space distances.

    Returns ``(adjusted_matrix, status)`` where ``status`` is ``'PASSTHROUGH'``,
    ``'INVERTED'``, or ``'CLAMPED_ASYMPTOTE'``.
    """
    info = resolve_soft_ik(obj, limb)
    if info is None or info["strength"] <= 1e-6:
        return visual_end_matrix.copy(), "PASSTHROUGH"

    pb = obj.pose.bones
    mw = obj.matrix_world
    r_head_a = pose_map[info["root"]].translation if (pose_map and info["root"] in pose_map) else pb[info["root"]].head
    g_head_a = pose_map[info["gauge"]].translation if (pose_map and info["gauge"] in pose_map) else pb[info["gauge"]].head
    r_w = mw @ r_head_a
    g_w = mw @ g_head_a
    e_w = mw @ visual_end_matrix.translation
    l_len_w = (g_w - r_w).length
    if l_len_w <= 1e-6:
        return visual_end_matrix.copy(), "PASSTHROUGH"

    vec_w = e_w - r_w
    d_vis_w = vec_w.length
    y = d_vis_w / l_len_w
    r_raw, st = invert_soft_ik_ratio(y, info["strength"], info["soft_ratio"], info["max_ratio"])
    if st == "BELOW_ONSET" or d_vis_w <= 1e-9:
        return visual_end_matrix.copy(), "PASSTHROUGH"

    out = visual_end_matrix.copy()
    new_w = r_w + vec_w * ((r_raw * l_len_w) / d_vis_w)
    out.translation = mw.inverted_safe() @ new_w
    return out, ("CLAMPED_ASYMPTOTE" if st == "CLAMPED_ASYMPTOTE" else "INVERTED")
