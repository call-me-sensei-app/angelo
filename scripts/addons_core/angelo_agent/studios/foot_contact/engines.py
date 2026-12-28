# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Manifest builder & facade for MIT cross-engine Foot Ground-Contact runtimes (NO_NUMPY_OK)."""

from .engine_godot import generate_godot_gd
from .engine_threejs import generate_threejs_js
from .engine_unity import generate_unity_cs
from .engine_unreal import generate_unreal_cpp, generate_unreal_h, unreal_bone_name
from .spec import COMBINED_ZONE_KEY, SPLIT_4_ZONE_KEYS


def _bl_to_unity(xyz):
    return [round(-float(xyz[0]), 5), round(float(xyz[2]), 5), round(-float(xyz[1]), 5)]


def _bl_to_godot(xyz):
    return [round(float(xyz[0]), 5), round(float(xyz[2]), 5), round(-float(xyz[1]), 5)]


def _bl_to_unreal_cm(xyz):
    return [round(float(xyz[0]) * 100.0, 3), round(-float(xyz[1]) * 100.0, 3), round(float(xyz[2]) * 100.0, 3)]


def _defaults_from_manifest(manifest):
    m = dict(manifest or {})
    rd = dict(m.get("runtime_defaults") or {})
    feet = dict(m.get("feet") or {})
    fl, fr = dict(feet.get("L") or {}), dict(feet.get("R") or {})
    return {
        "contact_margin_m": float(rd.get("contact_margin_m", m.get("contact_margin_m", 0.014))),
        "press_depth_m": float(rd.get("press_depth_m", m.get("press_depth_m", 0.004))),
        "single_support_boost": float(rd.get("single_support_boost", m.get("single_support_boost", 1.25))),
        "attack_s": float(rd.get("attack_s", m.get("attack_s", 0.035))),
        "release_s": float(rd.get("release_s", m.get("release_s", 0.095))),
        "left_foot_bone": str(rd.get("left_foot_bone") or fl.get("foot_bone") or "foot.L"),
        "left_toe_bone": str(rd.get("left_toe_bone") or fl.get("toe_bone") or "toe.L"),
        "right_foot_bone": str(rd.get("right_foot_bone") or fr.get("foot_bone") or "foot.R"),
        "right_toe_bone": str(rd.get("right_toe_bone") or fr.get("toe_bone") or "toe.R"),
        "left_heel_offset_m": float(rd.get("left_heel_offset_m", fl.get("rest_foot_bone_offset_m", 0.07))),
        "left_ball_offset_m": float(rd.get("left_ball_offset_m", fl.get("rest_toe_bone_offset_m", 0.025))),
        "right_heel_offset_m": float(rd.get("right_heel_offset_m", fr.get("rest_foot_bone_offset_m", 0.07))),
        "right_ball_offset_m": float(rd.get("right_ball_offset_m", fr.get("rest_toe_bone_offset_m", 0.025))),
    }


def build_foot_contact_manifest(asset_name, recipe):
    """Build portable engine-agnostic JSON manifest with mesh-local anchors & measured per-foot bone offsets."""
    r = dict(recipe or {})
    zones_out = {}
    for sfx, z in (r.get("foot_zones") or {}).items():
        anc_local = z.get("anchors_local") or z.get("anchors") or {}
        off_h = round(float(z.get("rest_foot_bone_offset_z", 0.07)), 5)
        off_b = round(float(z.get("rest_toe_bone_offset_z", 0.025)), 5)
        fb = z.get("foot_bone") or f"foot.{sfx}"
        tb = z.get("toe_bone") or f"toe.{sfx}"
        zones_out[sfx] = {
            "side": z.get("side", "LEFT" if sfx == "L" else "RIGHT"),
            "length_m": z.get("length_m", 0.24),
            "width_m": z.get("width_m", 0.095),
            "foot_bone": fb,
            "toe_bone": tb,
            "foot_bone_unreal": unreal_bone_name(fb, f"foot_{sfx.lower()}"),
            "toe_bone_unreal": unreal_bone_name(tb, f"toe_{sfx.lower()}"),
            "rest_foot_bone_offset_m": off_h,
            "rest_toe_bone_offset_m": off_b,
            "rest_foot_bone_offset_cm": round(off_h * 100.0, 3),
            "rest_toe_bone_offset_cm": round(off_b * 100.0, 3),
            "shape_keys": dict(z.get("shape_keys") or {}),
            "anchor_space": "MESH_LOCAL" if z.get("anchors_local") else "OBJECT_WORLD",
            "anchors_blender_m": anc_local,
            "anchors_unity_m": {k: _bl_to_unity(v) for k, v in anc_local.items()},
            "anchors_godot_threejs_m": {k: _bl_to_godot(v) for k, v in anc_local.items()},
            "anchors_unreal_cm": {k: _bl_to_unreal_cm(v) for k, v in anc_local.items()},
        }

    fl, fr = zones_out.get("L") or {}, zones_out.get("R") or {}
    cm_m = round(float(r.get("contact_margin_mm", 14.0)) * 0.001, 5)
    pd_m = round(float(r.get("press_depth_mm", 4.0)) * 0.001, 5)
    ssb = float(r.get("single_support_boost", 1.25))
    att_s = round(float(r.get("attack_ms", 35.0)) * 0.001, 5)
    rel_s = round(float(r.get("release_ms", 95.0)) * 0.001, 5)

    runtime_defaults = {
        "contact_margin_m": cm_m, "press_depth_m": pd_m, "single_support_boost": ssb,
        "attack_s": att_s, "release_s": rel_s,
        "left_foot_bone": fl.get("foot_bone", "foot.L"), "left_toe_bone": fl.get("toe_bone", "toe.L"),
        "right_foot_bone": fr.get("foot_bone", "foot.R"), "right_toe_bone": fr.get("toe_bone", "toe.R"),
        "left_heel_offset_m": fl.get("rest_foot_bone_offset_m", 0.07),
        "left_ball_offset_m": fl.get("rest_toe_bone_offset_m", 0.025),
        "right_heel_offset_m": fr.get("rest_foot_bone_offset_m", 0.07),
        "right_ball_offset_m": fr.get("rest_toe_bone_offset_m", 0.025),
    }

    return {
        "schema_version": "angelo_foot_contact_v1",
        "generator": "Angelo Studio v4.0.0",
        "asset_name": str(asset_name or "Character"),
        "mode": str(r.get("mode", "SPLIT_4")),
        "facing_axis": str(r.get("facing_axis", "-Y")),
        "forward_xy_blender": list(r.get("forward_xy") or [0.0, -1.0]),
        "ground_z_blender_m": float(r.get("ground_z", 0.0)),
        "contact_margin_m": cm_m,
        "press_depth_m": pd_m,
        "single_support_boost": ssb,
        "attack_s": att_s,
        "release_s": rel_s,
        "split_4_prefixes": dict(SPLIT_4_ZONE_KEYS),
        "combined_prefix": COMBINED_ZONE_KEY,
        "runtime_defaults": runtime_defaults,
        "feet": zones_out,
    }


def generate_unity_foot_contact_cs(manifest=None):
    return generate_unity_cs(_defaults_from_manifest(manifest))


def generate_godot_foot_contact_gd(manifest=None):
    return generate_godot_gd(_defaults_from_manifest(manifest))


def generate_unreal_foot_contact_h(manifest=None):
    return generate_unreal_h(_defaults_from_manifest(manifest))


def generate_unreal_foot_contact_cpp(manifest=None):
    del manifest
    return generate_unreal_cpp()


def generate_threejs_foot_contact_js(manifest=None):
    return generate_threejs_js(_defaults_from_manifest(manifest))
