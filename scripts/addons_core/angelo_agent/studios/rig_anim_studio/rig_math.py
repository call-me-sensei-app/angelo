# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib modular rig blueprint & Reference Layer solvers (NO_NUMPY_OK)."""

from __future__ import annotations

import copy
import math

from ...v330_domain_rig_anim_spec import validate_simple_driver_expr


def validate_safe_driver_expr(expr: str) -> str:
    """Validate a safe C-evaluable simple driver expression using only bound variables."""
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("Driver expression must be a non-empty string")
    validate_simple_driver_expr(expr.strip(), var_names=("x", "frame"))
    return expr.strip()


def default_modules_for_preset(preset: str) -> list[dict]:
    p = str(preset or "HUMANOID_FULL").upper()
    base = [
        {"id": "spine", "kind": "spine", "side": "CENTER", "segments": 4, "bendy_segments": 2},
        {"id": "neck_head", "kind": "neck_head", "side": "CENTER", "segments": 2},
        {"id": "arms", "kind": "limb_arm", "side": "BOTH", "segments": 2, "add_ik": True, "bendy_segments": 2},
        {"id": "legs", "kind": "limb_leg", "side": "BOTH", "segments": 2, "add_ik": True, "bendy_segments": 2},
        {"id": "hands", "kind": "hand_fingers", "side": "BOTH", "segments": 3},
    ]
    if p == "HUMANOID_FACE_CURVES":
        base.append({"id": "face", "kind": "face_curves", "side": "CENTER", "segments": 5})
    elif p == "QUADRUPED_MODULAR":
        return [
            {"id": "quad_spine", "kind": "spine", "side": "CENTER", "segments": 4, "bendy_segments": 2, "quadruped": True},
            {"id": "quad_neck", "kind": "neck_head", "side": "CENTER", "segments": 2, "quadruped": True},
            {"id": "front_legs", "kind": "limb_leg", "side": "BOTH", "segments": 2, "add_ik": True, "quadruped_front": True},
            {"id": "hind_legs", "kind": "limb_leg", "side": "BOTH", "segments": 2, "add_ik": True, "quadruped_hind": True},
            {"id": "tail", "kind": "tail_chain", "side": "CENTER", "segments": 5, "quadruped": True},
            {"id": "ears", "kind": "ear_chain", "side": "BOTH", "segments": 2, "quadruped": True},
        ]
    elif p == "STYLIZED_CREATURE":
        base.extend([
            {"id": "face", "kind": "face_curves", "side": "CENTER", "segments": 5},
            {"id": "tail", "kind": "tail_chain", "side": "CENTER", "segments": 5},
            {"id": "ears", "kind": "ear_chain", "side": "BOTH", "segments": 3},
            {"id": "wings", "kind": "wing_chain", "side": "BOTH", "segments": 4},
        ])
    return base


def _vec_add(a, b):
    return [float(a[0]) + float(b[0]), float(a[1]) + float(b[1]), float(a[2]) + float(b[2])]


def _scale_about(pt, pivot, s):
    return [
        float(pivot[0]) + (float(pt[0]) - float(pivot[0])) * s,
        float(pivot[1]) + (float(pt[1]) - float(pivot[1])) * s,
        float(pivot[2]) + (float(pt[2]) - float(pivot[2])) * s,
    ]


def expand_rig_modules(modules: list[dict], height_m: float = 1.72) -> dict:
    """Expand modular rig descriptors into deterministic bones, IK chains, guide curves & custom props."""
    h = max(0.2, float(height_m)) / 1.72
    bones: list[dict] = []
    ik_chains: list[dict] = []
    curves: list[dict] = []
    custom_props: dict[str, float] = {}
    kind_counts: dict[str, int] = {}
    spine_top = "Chest"
    pelvis_name = "Hips"
    head_name = "Head"
    quadruped_mode = any(bool(m.get("quadruped") or m.get("quadruped_front") or m.get("quadruped_hind")) for m in (modules or ()))

    def _add(name, head, tail, parent=None, *, deform=True, roll=0.0, bbone=1, col="DEF"):
        bones.append({
            "name": name,
            "head": [round(head[0], 5), round(head[1], 5), round(head[2], 5)],
            "tail": [round(tail[0], 5), round(tail[1], 5), round(tail[2], 5)],
            "parent": parent,
            "deform": bool(deform),
            "roll": float(roll),
            "bbone_segments": max(1, int(bbone)),
            "collection": col,
        })

    if modules:
        _add("Root", [0.0, 0.0, 0.0], [0.0, 0.22 * h, 0.0], None, deform=False, col="CTRL")

    for mod in modules or ():
        kind = str(mod.get("kind", "spine")).lower()
        mod_id = str(mod.get("id", kind))
        side_spec = str(mod.get("side", "CENTER")).upper()
        sides = ["L", "R"] if side_spec == "BOTH" else ([side_spec] if side_spec in ("L", "R") else [""])
        segs = max(1, min(16, int(mod.get("segments", 4))))
        sc = float(mod.get("scale", 1.0)) * h
        origin = mod.get("origin") or [0.0, 0.0, 0.0]
        bb = max(1, int(mod.get("bendy_segments", 1)))
        add_ik = bool(mod.get("add_ik", True))
        parent_override = mod.get("parent_bone")
        occ = kind_counts.get(kind, 0)
        kind_counts[kind] = occ + 1
        pfx = "" if occ == 0 else f"{mod_id}_"

        if kind == "spine":
            is_quad = bool(mod.get("quadruped"))
            if is_quad:
                pts = [
                    _vec_add(origin, [0.0, (0.42 - 0.78 * (i / segs)) * sc, (0.86 + 0.03 * math.sin(math.pi * i / segs)) * sc])
                    for i in range(segs + 1)
                ]
            else:
                z0, z1 = 0.94 * sc, 1.44 * sc
                pts = [_vec_add(origin, [0.0, 0.0, z0 + (z1 - z0) * (i / segs)]) for i in range(segs + 1)]
            names = [f"{pfx}Hips", f"{pfx}Spine", f"{pfx}Spine1", f"{pfx}Chest", f"{pfx}UpperChest"]
            prev = parent_override or "Root"
            for i in range(segs):
                bname = names[i] if i < len(names) else f"{pfx}Spine{i}"
                _add(bname, pts[i], pts[i + 1], prev, deform=True, bbone=bb, col="DEF")
                prev = bname
            pelvis_name = names[0]
            spine_top = prev

        elif kind == "neck_head":
            is_quad = bool(mod.get("quadruped")) or quadruped_mode
            p0 = parent_override or spine_top
            if is_quad:
                n_h = _vec_add(origin, [0.0, -0.36 * sc, 0.88 * sc])
                n_t = _vec_add(origin, [0.0, -0.56 * sc, 1.06 * sc])
                h_t = _vec_add(origin, [0.0, -0.78 * sc, 1.08 * sc])
                j_h = _vec_add(origin, [0.0, -0.60 * sc, 1.00 * sc])
                j_t = _vec_add(origin, [0.0, -0.76 * sc, 0.97 * sc])
                e_y, e_z = -0.64 * sc, 1.09 * sc
            else:
                n_h = _vec_add(origin, [0.0, 0.0, 1.44 * sc])
                n_t = _vec_add(origin, [0.0, 0.0, 1.54 * sc])
                h_t = _vec_add(origin, [0.0, 0.0, 1.72 * sc])
                j_h = _vec_add(origin, [0.0, -0.02 * sc, 1.57 * sc])
                j_t = _vec_add(origin, [0.0, -0.09 * sc, 1.53 * sc])
                e_y, e_z = -0.08 * sc, 1.63 * sc
            neck_nm, head_nm = f"{pfx}Neck", f"{pfx}Head"
            _add(neck_nm, n_h, n_t, p0, deform=True, bbone=bb)
            _add(head_nm, n_t, h_t, neck_nm, deform=True)
            _add(f"{pfx}Jaw", j_h, j_t, head_nm, deform=True)
            _add(f"{pfx}Eye.L", _vec_add(origin, [0.032 * sc, e_y, e_z]), _vec_add(origin, [0.032 * sc, e_y - 0.04 * sc, e_z]), head_nm, deform=True)
            _add(f"{pfx}Eye.R", _vec_add(origin, [-0.032 * sc, e_y, e_z]), _vec_add(origin, [-0.032 * sc, e_y - 0.04 * sc, e_z]), head_nm, deform=True)
            _add(f"{pfx}EyeTarget", _vec_add(origin, [0.0, e_y - 0.42 * sc, e_z]), _vec_add(origin, [0.0, e_y - 0.48 * sc, e_z]), head_nm, deform=False, col="CTRL")
            head_name = head_nm

        elif kind == "limb_arm":
            p0 = parent_override or spine_top
            for s in sides:
                sx = 1.0 if s != "R" else -1.0
                sfx = f".{s}" if s else ""
                sh_h = _vec_add(origin, [0.04 * sx * sc, 0.0, 1.40 * sc])
                sh_t = _vec_add(origin, [0.16 * sx * sc, 0.0, 1.40 * sc])
                el = _vec_add(origin, [0.44 * sx * sc, 0.025 * sc, 1.40 * sc])
                wr = _vec_add(origin, [0.70 * sx * sc, 0.0, 1.40 * sc])
                hd = _vec_add(origin, [0.80 * sx * sc, 0.0, 1.40 * sc])
                sh_nm = f"{pfx}Shoulder{sfx}"
                ua_nm = f"{pfx}UpperArm{sfx}"
                la_nm = f"{pfx}LowerArm{sfx}"
                ha_nm = f"{pfx}Hand{sfx}"
                _add(sh_nm, sh_h, sh_t, p0, deform=True)
                _add(ua_nm, sh_t, el, sh_nm, deform=True, bbone=bb)
                _add(la_nm, el, wr, ua_nm, deform=True, bbone=bb)
                _add(ha_nm, wr, hd, la_nm, deform=True)
                if add_ik:
                    ik_nm = f"{pfx}IK_Hand{sfx}"
                    pl_nm = f"{pfx}Pole_Elbow{sfx}"
                    prop_nm = f"{pfx}ik_arm_{(s or 'c').lower()}"
                    _add(ik_nm, wr, hd, "Root", deform=False, col="CTRL")
                    _add(pl_nm, [el[0], el[1] + 0.35 * sc, el[2]], [el[0], el[1] + 0.42 * sc, el[2]], "Root", deform=False, col="CTRL")
                    ik_chains.append({
                        "upper": ua_nm, "lower": la_nm, "end": ha_nm,
                        "target": ik_nm, "pole": pl_nm, "chain_count": 2, "prop": prop_nm,
                    })
                    custom_props[prop_nm] = 1.0

        elif kind == "limb_leg":
            is_q_front = bool(mod.get("quadruped_front"))
            is_q_hind = bool(mod.get("quadruped_hind"))
            if is_q_front:
                p0 = parent_override or spine_top
                leg_pfx = "Front"
                y_off, knee_y = -0.30 * sc, 0.03 * sc
                z_top, z_mid, z_ank = 0.84 * sc, 0.44 * sc, 0.07 * sc
                x_off = 0.14 * sc
            elif is_q_hind:
                p0 = parent_override or pelvis_name
                leg_pfx = "Hind"
                y_off, knee_y = 0.40 * sc, -0.04 * sc
                z_top, z_mid, z_ank = 0.86 * sc, 0.46 * sc, 0.07 * sc
                x_off = 0.14 * sc
            else:
                p0 = parent_override or pelvis_name
                leg_pfx = pfx
                y_off, knee_y = 0.0, -0.03 * sc
                z_top, z_mid, z_ank = 0.92 * sc, 0.49 * sc, 0.08 * sc
                x_off = 0.10 * sc
            for s in sides:
                sx = 1.0 if s != "R" else -1.0
                sfx = f".{s}" if s else ""
                hip = _vec_add(origin, [x_off * sx, y_off, z_top])
                knee = _vec_add(origin, [x_off * sx, y_off + knee_y, z_mid])
                ank = _vec_add(origin, [x_off * sx, y_off, z_ank])
                toe = _vec_add(origin, [x_off * sx, y_off - 0.14 * sc, 0.02 * sc])
                ul_nm = f"{leg_pfx}UpperLeg{sfx}"
                ll_nm = f"{leg_pfx}LowerLeg{sfx}"
                ft_nm = f"{leg_pfx}Foot{sfx}"
                _add(ul_nm, hip, knee, p0, deform=True, bbone=bb)
                _add(ll_nm, knee, ank, ul_nm, deform=True, bbone=bb)
                _add(ft_nm, ank, toe, ll_nm, deform=True)
                if add_ik:
                    ik_nm = f"{leg_pfx}IK_Foot{sfx}"
                    pl_nm = f"{leg_pfx}Pole_Knee{sfx}"
                    prop_nm = f"{leg_pfx.lower()}ik_leg_{(s or 'c').lower()}"
                    pole_dir = 1.0 if knee_y > 0 else -1.0
                    _add(ik_nm, ank, toe, "Root", deform=False, col="CTRL")
                    _add(pl_nm, [knee[0], knee[1] + 0.35 * pole_dir * sc, knee[2]],
                         [knee[0], knee[1] + 0.42 * pole_dir * sc, knee[2]], "Root", deform=False, col="CTRL")
                    ik_chains.append({
                        "upper": ul_nm, "lower": ll_nm, "end": ft_nm,
                        "target": ik_nm, "pole": pl_nm, "chain_count": 2, "prop": prop_nm,
                    })
                    custom_props[prop_nm] = 1.0

        elif kind == "hand_fingers":
            finger_segs = max(1, min(6, segs))
            f_scale = float(mod.get("scale", 1.0))
            for s in sides:
                sx = 1.0 if s != "R" else -1.0
                sfx = f".{s}" if s else ""
                p_hand = parent_override or f"Hand{sfx}"
                wrist = _vec_add(origin, [0.78 * sx * h, 0.0, 1.40 * h])
                for fi, fname in enumerate(("Thumb", "Index", "Middle", "Ring", "Pinky")):
                    y_off = (-0.035 + fi * 0.017) * h
                    base_p = _scale_about([wrist[0] + (0.02 * sx * h), wrist[1] + y_off, wrist[2]], wrist, f_scale)
                    prev = p_hand
                    seg_len = (0.085 / finger_segs) * h * f_scale
                    for k in range(finger_segs):
                        p_h = [base_p[0] + sx * k * seg_len, base_p[1], base_p[2]]
                        p_t = [base_p[0] + sx * (k + 1) * seg_len, base_p[1], base_p[2]]
                        nm = f"{pfx}{fname}{k + 1:02d}{sfx}"
                        _add(nm, p_h, p_t, prev, deform=True)
                        prev = nm

        elif kind == "face_curves":
            p_head = parent_override or head_name
            curve_defs = [
                ("Brow.L", [[0.018, -0.082, 1.665], [0.036, -0.078, 1.673], [0.056, -0.068, 1.664]]),
                ("Brow.R", [[-0.018, -0.082, 1.665], [-0.036, -0.078, 1.673], [-0.056, -0.068, 1.664]]),
                ("LipUpper", [[-0.032, -0.084, 1.590], [0.0, -0.095, 1.594], [0.032, -0.084, 1.590]]),
                ("LipLower", [[-0.030, -0.084, 1.580], [0.0, -0.094, 1.576], [0.030, -0.084, 1.580]]),
                ("Cheek.L", [[0.026, -0.085, 1.615], [0.048, -0.074, 1.610], [0.064, -0.052, 1.618]]),
                ("Cheek.R", [[-0.026, -0.085, 1.615], [-0.048, -0.074, 1.610], [-0.064, -0.052, 1.618]]),
            ]
            for cname, raw_pts in curve_defs:
                pts = [_vec_add(origin, [pt[0] * sc, pt[1] * sc, pt[2] * sc]) for pt in raw_pts]
                c_bones = []
                for idx_pt, pt in enumerate(pts):
                    bn = f"{pfx}FaceCurve_{cname}_{idx_pt + 1:02d}"
                    _add(bn, pt, [pt[0], pt[1] - 0.015 * sc, pt[2]], p_head, deform=True, col="FACE")
                    c_bones.append(bn)
                curves.append({"name": f"{pfx}Curve_{cname}", "points": pts, "bones": c_bones, "parent": p_head, "kind": "FACE"})

        elif kind == "tail_chain":
            p_base = parent_override or pelvis_name
            is_quad = bool(mod.get("quadruped")) or quadruped_mode
            for s in sides:
                sx = (0.08 if s == "L" else (-0.08 if s == "R" else 0.0)) * sc
                sfx = f".{s}" if s else ""
                prev = p_base
                c_pts, c_bones = [], []
                base_y = 0.42 if is_quad else 0.06
                base_z = 0.86 if is_quad else 0.92
                for k in range(segs):
                    p_h = _vec_add(origin, [sx, (base_y + k * 0.11) * sc, (base_z - k * 0.04) * sc])
                    p_t = _vec_add(origin, [sx, (base_y + (k + 1) * 0.11) * sc, (base_z - (k + 1) * 0.04) * sc])
                    nm = f"{pfx}Tail{k + 1:02d}{sfx}"
                    _add(nm, p_h, p_t, prev, deform=True, bbone=bb)
                    c_pts.append(p_h)
                    c_bones.append(nm)
                    prev = nm
                c_pts.append(p_t)
                curves.append({"name": f"{pfx}Curve_Tail{sfx}", "points": c_pts, "bones": c_bones, "parent": p_base, "kind": "TAIL"})

        elif kind == "ear_chain":
            p_head = parent_override or head_name
            is_quad = bool(mod.get("quadruped")) or quadruped_mode
            base_y = -0.60 if is_quad else 0.0
            base_z = 1.12 if is_quad else 1.70
            for s in sides:
                sx = 1.0 if s != "R" else -1.0
                sfx = f".{s}" if s else ""
                prev = p_head
                for k in range(segs):
                    p_h = _vec_add(origin, [(0.06 + k * 0.03) * sx * sc, base_y * sc, (base_z + k * 0.06) * sc])
                    p_t = _vec_add(origin, [(0.09 + k * 0.03) * sx * sc, base_y * sc, (base_z + (k + 1) * 0.06) * sc])
                    nm = f"{pfx}Ear{k + 1:02d}{sfx}"
                    _add(nm, p_h, p_t, prev, deform=True)
                    prev = nm

        elif kind == "wing_chain":
            p_base = parent_override or spine_top
            for s in sides:
                sx = 1.0 if s != "R" else -1.0
                sfx = f".{s}" if s else ""
                prev = p_base
                c_pts, c_bones = [], []
                for k in range(segs):
                    p_h = _vec_add(origin, [(0.12 + k * 0.24) * sx * sc, 0.10 * sc, (1.38 + (0.08 if k == 0 else -0.02 * k)) * sc])
                    p_t = _vec_add(origin, [(0.36 + k * 0.24) * sx * sc, 0.12 * sc, (1.38 + (0.08 if k == 0 else -0.02 * (k + 1))) * sc])
                    nm = f"{pfx}Wing{k + 1:02d}{sfx}"
                    _add(nm, p_h, p_t, prev, deform=True, bbone=bb)
                    c_pts.append(p_h)
                    c_bones.append(nm)
                    prev = nm
                c_pts.append(p_t)
                curves.append({"name": f"{pfx}Curve_Wing{sfx}", "points": c_pts, "bones": c_bones, "parent": p_base, "kind": "WING"})

    return {
        "bones": bones,
        "ik_chains": ik_chains,
        "curves": curves,
        "custom_props": custom_props,
        "drivers": [],
    }


def _collect_descendants(by_name: dict[str, dict], root_name: str, ik_chains: list[dict]) -> set[str]:
    """Collect all bone descendants of ``root_name`` plus any IK targets/poles whose chain end/lower is affected."""
    children: dict[str, list[str]] = {}
    for nm, b in by_name.items():
        p = b.get("parent")
        if p:
            children.setdefault(p, []).append(nm)
    seen: set[str] = set()
    stack = [root_name]
    while stack:
        cur = stack.pop()
        for ch in children.get(cur, ()):
            if ch not in seen:
                seen.add(ch)
                stack.append(ch)
    affected = seen | {root_name}
    for ch in ik_chains:
        if ch.get("end") in affected or ch.get("lower") in affected or ch.get("upper") in affected:
            for ctrl in (ch.get("target"), ch.get("pole")):
                if ctrl and ctrl in by_name and ctrl != root_name:
                    seen.add(ctrl)
    return seen


def resolve_blueprint_with_layers(blueprint: dict, ref_layers: list[dict]) -> dict:
    """Resolve base blueprint + priority-ordered non-destructive Reference Layers (pure Python)."""
    raw_mods = blueprint.get("modules")
    if raw_mods is None:
        base_mods = default_modules_for_preset(blueprint.get("preset", "HUMANOID_FULL"))
    else:
        base_mods = list(raw_mods)
    height_m = float(blueprint.get("height_m", 1.72))
    active_layers = sorted(
        [copy.deepcopy(ly) for ly in (ref_layers or ()) if ly.get("enabled", True)],
        key=lambda ly: (int(ly.get("priority", 10)), str(ly.get("name", ""))),
    )
    solo_layers = [ly for ly in active_layers if ly.get("solo", False)]
    if solo_layers:
        active_layers = solo_layers

    merged_mods = [copy.deepcopy(m) for m in base_mods]
    mod_idx = {m.get("id"): i for i, m in enumerate(merged_mods) if m.get("id")}
    for ly in active_layers:
        for m in ly.get("modules") or ():
            mid = m.get("id")
            if mid and mid in mod_idx:
                merged_mods[mod_idx[mid]].update(copy.deepcopy(m))
            else:
                mod_idx[mid] = len(merged_mods)
                merged_mods.append(copy.deepcopy(m))

    resolved = expand_rig_modules(merged_mods, height_m=height_m)
    by_name = {b["name"]: b for b in resolved["bones"]}
    drivers = list(resolved["drivers"])

    def _build_curves_by_bone() -> dict[str, list[tuple[dict, int]]]:
        cmap: dict[str, list[tuple[dict, int]]] = {}
        for cv in resolved["curves"]:
            cbones = cv.get("bones") or ()
            for idx_b, bn in enumerate(cbones):
                cmap.setdefault(bn, []).append((cv, idx_b))
            # Tail/wing guide curves carry an extra tip point (len(pts) == len(bones) + 1) owned by the last bone.
            if cbones and len(cv.get("points") or ()) == len(cbones) + 1:
                cmap.setdefault(cbones[-1], []).append((cv, len(cbones)))
        return cmap

    curves_by_bone = _build_curves_by_bone()

    unknown_offset_bones: list[str] = []
    renamed_bones: dict[str, str] = {}
    for ly in active_layers:
        propagate = bool(ly.get("propagate_children", True))
        for bname, off in (ly.get("joint_offsets") or {}).items():
            if bname not in by_name:
                unknown_offset_bones.append(bname)
                continue
            dx, dy, dz = float(off[0]), float(off[1]), float(off[2])
            targets = {bname}
            if propagate:
                targets |= _collect_descendants(by_name, bname, resolved["ik_chains"])
            for tnm in targets:
                tb = by_name[tnm]
                tb["head"] = [tb["head"][0] + dx, tb["head"][1] + dy, tb["head"][2] + dz]
                tb["tail"] = [tb["tail"][0] + dx, tb["tail"][1] + dy, tb["tail"][2] + dz]
                for cv, idx_b in curves_by_bone.get(tnm, ()):
                    if idx_b < len(cv["points"]):
                        pt = cv["points"][idx_b]
                        cv["points"][idx_b] = [pt[0] + dx, pt[1] + dy, pt[2] + dz]
        for bname, roll_deg in (ly.get("bone_rolls_deg") or {}).items():
            if bname in by_name:
                by_name[bname]["roll"] = by_name[bname]["roll"] + math.radians(float(roll_deg))
        deleted_any = False
        for del_bn in (ly.get("delete_bones") or ()):
            if del_bn in by_name:
                deleted_any = True
                del_parent = by_name[del_bn].get("parent")
                for b in resolved["bones"]:
                    if b.get("parent") == del_bn:
                        b["parent"] = del_parent
                resolved["bones"] = [b for b in resolved["bones"] if b["name"] != del_bn]
                by_name.pop(del_bn, None)
                resolved["ik_chains"] = [
                    ch for ch in resolved["ik_chains"]
                    if del_bn not in (ch.get("upper"), ch.get("lower"), ch.get("end"), ch.get("target"), ch.get("pole"))
                ]
                for cv in resolved["curves"]:
                    if cv.get("parent") == del_bn:
                        cv["parent"] = del_parent
                    old_b = list(cv.get("bones") or ())
                    if del_bn in old_b:
                        old_p = list(cv.get("points") or ())
                        keep_b, keep_p = [], []
                        for i_pt, bn in enumerate(old_b):
                            if bn != del_bn:
                                keep_b.append(bn)
                                if i_pt < len(old_p):
                                    keep_p.append(old_p[i_pt])
                        if len(old_p) == len(old_b) + 1:
                            keep_p.append(old_p[-1])
                        cv["bones"] = keep_b
                        cv["points"] = keep_p
        if deleted_any:
            curves_by_bone = _build_curves_by_bone()
        renamed_any = False
        for old_nm, new_nm in (ly.get("rename_bones") or {}).items():
            if old_nm in by_name and new_nm and new_nm not in by_name:
                renamed_any = True
                b = by_name.pop(old_nm)
                b["name"] = new_nm
                by_name[new_nm] = b
                # Compose chained renames so renamed_bones always maps canonical_name -> final_live_name.
                canon_key = next((k for k, v in renamed_bones.items() if v == old_nm), None)
                if canon_key is not None:
                    if canon_key == new_nm:
                        renamed_bones.pop(canon_key, None)
                    else:
                        renamed_bones[canon_key] = new_nm
                else:
                    renamed_bones[old_nm] = new_nm
                for other in resolved["bones"]:
                    if other.get("parent") == old_nm:
                        other["parent"] = new_nm
                for ch in resolved["ik_chains"]:
                    for k in ("upper", "lower", "end", "target", "pole"):
                        if ch.get(k) == old_nm:
                            ch[k] = new_nm
                for cv in resolved["curves"]:
                    if cv.get("parent") == old_nm:
                        cv["parent"] = new_nm
                    cv["bones"] = [new_nm if bn == old_nm else bn for bn in cv.get("bones") or ()]
        if renamed_any:
            curves_by_bone = _build_curves_by_bone()
        for drv in ly.get("driver_overrides") or ():
            expr = validate_safe_driver_expr(drv.get("expression", ""))
            dcopy = dict(drv)
            dcopy["expression"] = expr
            drivers.append(dcopy)

    resolved["drivers"] = drivers
    resolved["active_layers"] = [ly.get("name", "") for ly in active_layers]
    resolved["modules"] = merged_mods
    resolved["unknown_offset_bones"] = unknown_offset_bones
    resolved["renamed_bones"] = renamed_bones
    return resolved
