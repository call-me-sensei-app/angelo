# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed typed schema and constants for Angelo v4.0.0 Dynamic Foot Ground-Contact Deformation (NO_NUMPY_OK)."""

from ...action_schema_types import (
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
)

FOOT_CONTACT_PROP = "angelo_foot_contact_v1"

FOOT_CONTACT_OPERATIONS = (
    "SETUP_SHAPES",
    "INSTALL_DRIVERS",
    "BAKE_ANIMATION",
    "EXPORT_ENGINE_RUNTIME",
    "INSPECT",
    "REMOVE",
)

FOOT_CONTACT_MODES = ("SPLIT_4", "COMBINED")
FOOT_CONTACT_SIDES = ("BOTH", "LEFT", "RIGHT")
FOOT_CONTACT_FACING = ("AUTO", "-Y", "+Y", "+X", "-X")
FOOT_CONTACT_ENGINES = ("ALL", "UNITY", "GODOT", "UNREAL", "THREEJS")

# Canonical BlendShape names (portable across Blender, Unity, Unreal, Godot, Three.js & glTF/FBX).
SPLIT_4_ZONE_KEYS = (
    ("heel_squash", "Angelo_FootHeelSquash"),
    ("ball_squash", "Angelo_FootBallSquash"),
    ("arch_flatten", "Angelo_FootArchFlatten"),
    ("toe_splay", "Angelo_FootToeSplay"),
)
COMBINED_ZONE_KEY = "Angelo_FootContact"

CHAR_FOOT_CONTACT_SCHEMA = obj({
    "operation": enum(FOOT_CONTACT_OPERATIONS, "SETUP_SHAPES"),
    "target_object": nullable(text(64)),
    "armature": nullable(text(64)),
    "floor_object": nullable(text(64)),
    "side": enum(FOOT_CONTACT_SIDES, "BOTH"),
    "mode": enum(FOOT_CONTACT_MODES, "SPLIT_4"),
    "facing_axis": enum(FOOT_CONTACT_FACING, "AUTO"),
    "ground_z": nullable(number(-1000.0, 1000.0)),
    "plantar_load": number(0.0, 1.5, 1.0),
    "heel_squash": number(0.0, 1.5, 1.0),
    "ball_squash": number(0.0, 1.5, 1.0),
    "arch_flatten": number(0.0, 1.5, 0.75),
    "toe_splay": number(0.0, 1.5, 0.85),
    "grip": number(0.0, 1.0, 0.35),
    "contact_margin_mm": nullable(number(1.0, 80.0)),
    "press_depth_mm": nullable(number(0.0, 30.0)),
    "single_support_boost": nullable(number(1.0, 1.5)),
    "attack_ms": nullable(number(0.0, 300.0)),
    "release_ms": nullable(number(0.0, 500.0)),
    "velocity_gating": boolean(True),
    "install_drivers": boolean(True),
    "mute_drivers_on_bake": boolean(True),
    "frame_start": nullable(integer(-10000, 100000)),
    "frame_end": nullable(integer(-10000, 100000)),
    "engine": enum(FOOT_CONTACT_ENGINES, "ALL"),
    "output_dir": nullable(text(512)),
    "keep_shapes": boolean(False),
}, required=("operation",))

FOOT_CONTACT_SCHEMAS = {"char_foot_contact": CHAR_FOOT_CONTACT_SCHEMA}
FOOT_CONTACT_SCENE_KINDS = {"char_foot_contact"}
FOOT_CONTACT_MUTATIONS = {
    "char_foot_contact": ("object", "mesh", "animation"),
}
FOOT_CONTACT_GEOMETRY_KEEPS = frozenset({"char_foot_contact"})

FOOT_CONTACT_NOTES = {
    "char_foot_contact": (
        "char_foot_contact: dynamic biomechanical foot ground-contact deformation — authors per-foot "
        "Heel Squash, Ball Squash, Arch Flatten, and radial Toe Splay Shape Keys (SPLIT_4 or COMBINED), "
        "wires zero-Python native floor-proximity drivers, bakes weight-transferred damped contact F-curves "
        "for FBX/GLB export, and exports drop-in MIT Unity/Godot/Unreal/Three.js runtime scripts."
    ),
}
