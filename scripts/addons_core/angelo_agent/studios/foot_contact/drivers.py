# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole-token foot/toe bone resolution and zero-Python Blender C simple-expression drivers."""

import re

from ... import char_studio_ops as cops
from .bake import floor_top_offset, validate_flat_floor_for_drivers
from .journal import _add_native_driver, _remove_foot_drivers

_FOOT_EXACT = {
    "L": ("def-foot.l", "foot.l", "foot_l", "leftfoot", "mixamorig:leftfoot", "l_foot", "ankle.l", "ankle_l"),
    "R": ("def-foot.r", "foot.r", "foot_r", "rightfoot", "mixamorig:rightfoot", "r_foot", "ankle.r", "ankle_r"),
}
_TOE_EXACT = {
    "L": ("def-toe.l", "toe.l", "toe_l", "ball.l", "ball_l", "foot_ball.l", "lefttoebase", "mixamorig:lefttoebase", "lefttoe", "l_toe"),
    "R": ("def-toe.r", "toe.r", "toe_r", "ball.r", "ball_r", "foot_ball.r", "righttoebase", "mixamorig:righttoebase", "righttoe", "r_toe"),
}
_SIDE_TOKENS = {"L": frozenset({"l", "left"}), "R": frozenset({"r", "right"})}
_FOOT_CORE = frozenset({"foot", "ankle"})
_TOE_CORE = frozenset({"toe", "toes", "toebase", "ball", "forefoot"})
_TOE_REJECT = frozenset({"eye", "eyeball", "eyelid", "hair", "head", "finger", "thumb", "hand", "breast", "shoulder"})
_SHOULDER_CORE = frozenset({"shoulder", "clavicle", "upperarm"})
_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def tokenize_bone(name):
    low = str(name or "").lower()
    camel = re.sub(r"([a-z])([A-Z])", r"\1_\2", str(name or "")).lower()
    return low, {t for t in _TOKEN_SPLIT_RE.split(camel) if t}


def find_bone_name(arm_obj, sfx, *, role="foot"):
    """Whole-token bone resolver: matches foot/toe bones accurately and rejects false substrings like 'eyeball.L'."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return None
    bones = arm_obj.data.bones
    exact_list = _FOOT_EXACT[sfx] if role == "foot" else _TOE_EXACT[sfx]
    low_map = {b.name.lower(): b.name for b in bones}
    for alias in exact_list:
        if alias in low_map:
            return low_map[alias]

    side_toks = _SIDE_TOKENS[sfx]
    other_toks = _SIDE_TOKENS["R" if sfx == "L" else "L"]
    core_toks = _FOOT_CORE if role == "foot" else _TOE_CORE
    candidates = []
    for b in bones:
        low, toks = tokenize_bone(b.name)
        if toks & _TOE_REJECT or not (toks & side_toks) or (toks & other_toks):
            continue
        if toks & core_toks:
            score = (0 if getattr(b, "use_deform", True) else 1, 0 if "def" in toks else 1, len(low))
            candidates.append((score, b.name))
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1] if candidates else None


def extract_foot_bone_anchors(arm_obj):
    """Extract real 3D world-space foot/toe/shoulder bone positions plus Z landmarks for AUTO facing & masking."""
    base = cops._extract_bone_anchors(arm_obj, world_space=True) or {}
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return base or None
    mw = arm_obj.matrix_world
    for sfx in ("L", "R"):
        sl = sfx.lower()
        fb = find_bone_name(arm_obj, sfx, role="foot")
        if fb:
            pos = mw @ arm_obj.data.bones[fb].head_local
            base[f"foot_{sl}"] = [float(pos.x), float(pos.y), float(pos.z)]
        tb = find_bone_name(arm_obj, sfx, role="toe")
        if tb:
            pos = mw @ arm_obj.data.bones[tb].head_local
            base[f"toe_{sl}"] = [float(pos.x), float(pos.y), float(pos.z)]
    for b in arm_obj.data.bones:
        _low, toks = tokenize_bone(b.name)
        if toks & _SHOULDER_CORE:
            pos = mw @ b.head_local
            if (toks & _SIDE_TOKENS["L"]) and "shoulder_l" not in base:
                base["shoulder_l"] = [float(pos.x), float(pos.y), float(pos.z)]
            elif (toks & _SIDE_TOKENS["R"]) and "shoulder_r" not in base:
                base["shoulder_r"] = [float(pos.x), float(pos.y), float(pos.z)]
    return base or None


def install_drivers_from_recipe(obj, recipe, *, arm_obj=None, floor_obj=None,
                                contact_margin_m=0.014, press_depth_m=0.004, depsgraph=None):
    """Install native C simple-expression floor-contact drivers using stored bone-to-sole rest offsets."""
    sk = obj.data.shape_keys
    if sk is None:
        return {"installed": 0, "drivers": [], "driver_mode": "NONE", "warnings": []}

    validate_flat_floor_for_drivers(floor_obj, depsgraph=depsgraph)

    ramp = max(1e-4, float(contact_margin_m) + float(press_depth_m))
    ground_z = float(recipe.get("ground_z", 0.0))
    sole_z_ref = float(recipe.get("sole_z_rest", ground_z))
    fl_off = floor_top_offset(floor_obj, depsgraph=depsgraph) if floor_obj is not None else 0.0
    use_floor_var = floor_obj is not None
    installed = []
    warnings = []
    driver_mode = "OBJECT_Z"

    _remove_foot_drivers(sk)

    for sfx, zinfo in (recipe.get("foot_zones") or {}).items():
        skeys = zinfo.get("shape_keys") or {}
        if not skeys:
            continue

        foot_bone = zinfo.get("foot_bone") or (find_bone_name(arm_obj, sfx, role="foot") if arm_obj is not None else None)
        if foot_bone and (arm_obj is None or foot_bone not in arm_obj.data.bones):
            foot_bone = find_bone_name(arm_obj, sfx, role="foot") if arm_obj is not None else None
        toe_bone = zinfo.get("toe_bone") or (find_bone_name(arm_obj, sfx, role="toe") if arm_obj is not None else None)
        if toe_bone and (arm_obj is None or toe_bone not in arm_obj.data.bones):
            toe_bone = find_bone_name(arm_obj, sfx, role="toe") if arm_obj is not None else None

        if arm_obj is not None and foot_bone is not None:
            driver_mode = "ARMATURE_BONES"
            z_sole_side = float(zinfo.get("sole_z_rest", sole_z_ref))
            if zinfo.get("rest_foot_bone_offset_z") is not None:
                off_h = max(0.0, float(zinfo["rest_foot_bone_offset_z"]))
            else:
                off_h = max(0.0, float((arm_obj.matrix_world @ arm_obj.data.bones[foot_bone].head_local).z) - z_sole_side)
            if toe_bone is not None:
                if zinfo.get("rest_toe_bone_offset_z") is not None:
                    off_b = max(0.0, float(zinfo["rest_toe_bone_offset_z"]))
                else:
                    off_b = max(0.0, float((arm_obj.matrix_world @ arm_obj.data.bones[toe_bone].head_local).z) - z_sole_side)
            else:
                toe_bone = foot_bone
                off_b = off_h

            top_h = off_h + contact_margin_m
            top_b = off_b + contact_margin_m
            fl_term_h = f"(fl_z+{fl_off + top_h:.5f})" if use_floor_var else f"{ground_z + top_h:.5f}"
            fl_term_b = f"(fl_z+{fl_off + top_b:.5f})" if use_floor_var else f"{ground_z + top_b:.5f}"
            expr_h = f"clamp(({fl_term_h}-h_z)/{ramp:.5f},0,1)"
            expr_b = f"clamp(({fl_term_b}-b_z)/{ramp:.5f},0,1)"
            expr_arch = f"clamp(0.55*{expr_h}+0.45*{expr_b},0,1)"
            expr_comb = f"clamp(0.5*{expr_h}+0.5*{expr_b},0,1)"

            v_h = [("h_z", arm_obj, foot_bone, "LOC_Z")] + ([("fl_z", floor_obj, "", "LOC_Z")] if use_floor_var else [])
            v_b = [("b_z", arm_obj, toe_bone, "LOC_Z")] + ([("fl_z", floor_obj, "", "LOC_Z")] if use_floor_var else [])
            v_hb = [("h_z", arm_obj, foot_bone, "LOC_Z"), ("b_z", arm_obj, toe_bone, "LOC_Z")] + (
                [("fl_z", floor_obj, "", "LOC_Z")] if use_floor_var else []
            )
            expr_map = {
                "heel_squash": (expr_h, v_h), "ball_squash": (expr_b, v_b),
                "arch_flatten": (expr_arch, v_hb), "toe_splay": (expr_b, v_b), "combined": (expr_comb, v_hb),
            }
        else:
            if arm_obj is not None:
                warnings.append(f"No recognized {sfx} foot bone found on '{arm_obj.name}'; fell back to OBJECT_Z driver.")
            off_obj = float(recipe["rest_obj_offset_z"]) if recipe.get("rest_obj_offset_z") is not None else (
                float(obj.matrix_world.translation.z) - sole_z_ref
            )
            top_o = off_obj + contact_margin_m
            fl_term_o = f"(fl_z+{fl_off + top_o:.5f})" if use_floor_var else f"{ground_z + top_o:.5f}"
            expr_o = f"clamp(({fl_term_o}-o_z)/{ramp:.5f},0,1)"
            v_o = [("o_z", obj, "", "LOC_Z")] + ([("fl_z", floor_obj, "", "LOC_Z")] if use_floor_var else [])
            expr_map = {z: (expr_o, v_o) for z in ("heel_squash", "ball_squash", "arch_flatten", "toe_splay", "combined")}

        for zkey, kname in skeys.items():
            if kname not in sk.key_blocks or zkey not in expr_map:
                continue
            expr, vspecs = expr_map[zkey]
            _add_native_driver(sk, kname, expr, vspecs)
            installed.append(kname)

    return {"installed": len(installed), "drivers": installed, "driver_mode": driver_mode, "warnings": warnings}
