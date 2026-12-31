# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python schema and cross-field validation for ``vrm_studio_ops`` (NO_NUMPY_OK)."""

from __future__ import annotations

from ...action_schema_types import (
    ALIAS,
    array,
    boolean,
    enum,
    integer,
    nullable,
    number,
    obj,
    text,
    vector,
)

VRM_STUDIO_OPS = (
    "INSPECT",
    "VALIDATE",
    "CREATE_HUMANOID",
    "AUTO_SETUP",
    "SET_METADATA",
    "CONFIGURE_HUMANOID",
    "CONFIGURE_EXPRESSION",
    "CONFIGURE_SPRING",
    "CONFIGURE_MTOON",
    "BAKE_SPRINGS",
    "IMPORT_VRM",
    "IMPORT_VRMA",
    "EXPORT_VRM",
    "EXPORT_VRMA",
)

VRM_SPEC_VERSIONS = ("1.0", "0.0")
VRM_BAKE_MODES = ("REPLACE_RANGE", "NEW_LAYER")
VRM_VRMA_ACTION_MODES = ("STASH", "REPLACE", "NEW_LAYER")
VRM_EXPRESSION_ACTIONS = ("UPSERT", "REMOVE", "SET_PREVIEW", "RESET_PREVIEWS")
VRM_SPRING_ACTIONS = ("UPSERT_CHAIN", "REMOVE_CHAIN", "UPSERT_COLLIDER", "REMOVE_COLLIDER", "CLEAR_SPRINGS")
VRM_COLLIDER_SHAPES = ("SPHERE", "CAPSULE")
VRM_MTOON_ALPHA_MODES = ("OPAQUE", "MASK", "BLEND")
VRM_MTOON_OUTLINE_MODES = ("none", "worldCoordinates", "screenCoordinates")
VRM_OVERRIDE_MODES = ("none", "block", "blend")
VRM_LOOK_AT_TYPES = ("bone", "expression")

VRM_STUDIO_SCHEMA = obj(
    {
        "operation": enum(VRM_STUDIO_OPS),
        "armature": nullable(text(128)),
        "target_object": nullable(text(128)),
        "material": nullable(text(128)),
        "name": nullable(text(128)),
        "alias": ALIAS,
        "filepath": nullable(text(1024)),
        "spec_version": nullable(enum(VRM_SPEC_VERSIONS)),
        "selection_only": boolean(False),
        "dry_run": boolean(False),
        "reset": boolean(False),
        # CREATE_HUMANOID
        "height": number(0.2, 4.0, 1.65),
        "include_fingers": boolean(True),
        "add_colliders": boolean(True),
        "add_look_at": boolean(True),
        # SET_METADATA
        "title": nullable(text(128)),
        "version": nullable(text(64)),
        "authors": nullable(text(256)),
        "copyright_info": nullable(text(256)),
        "contact_info": nullable(text(256)),
        "references": nullable(text(512)),
        "third_party_licenses": nullable(text(512)),
        "avatar_permission": nullable(text(64)),
        "commercial_usage": nullable(text(64)),
        "modification": nullable(text(64)),
        "allow_violent": nullable(boolean(False)),
        "allow_sexual": nullable(boolean(False)),
        "allow_political_religious": nullable(boolean(False)),
        "allow_antisocial_hate": nullable(boolean(False)),
        "allow_redistribution": nullable(boolean(False)),
        "credit_notation": nullable(text(64)),
        "other_license_url": nullable(text(512)),
        "other_permission_url": nullable(text(512)),
        "thumbnail_image": nullable(text(128)),
        "normalize_bones": nullable(boolean(True)),
        "bake_pose": nullable(boolean(False)),
        "export_mtoon": nullable(boolean(True)),
        "export_springs": nullable(boolean(True)),
        "export_expressions": nullable(boolean(True)),
        "export_look_at": nullable(boolean(True)),
        "look_at_type": nullable(enum(VRM_LOOK_AT_TYPES)),
        "look_at_offset": nullable(vector()),
        # CONFIGURE_HUMANOID
        "bones": nullable({"type": "object", "additionalProperties": {"type": "string", "maxLength": 128}}),
        # CONFIGURE_EXPRESSION
        "expression_action": enum(VRM_EXPRESSION_ACTIONS, "UPSERT"),
        "expression_name": nullable(text(64)),
        "is_binary": nullable(boolean(False)),
        "override_blink": nullable(enum(VRM_OVERRIDE_MODES)),
        "override_look_at": nullable(enum(VRM_OVERRIDE_MODES)),
        "override_mouth": nullable(enum(VRM_OVERRIDE_MODES)),
        "preview_weight": nullable(number(0.0, 1.0)),
        "binds": nullable(
            array(
                obj(
                    {
                        "mesh": text(128),
                        "shape_key": text(128),
                        "weight": number(0.0, 1.0, 1.0),
                    },
                    required=("mesh", "shape_key"),
                ),
                0,
                64,
            )
        ),
        # CONFIGURE_SPRING
        "spring_action": enum(VRM_SPRING_ACTIONS, "UPSERT_CHAIN"),
        "spring_name": nullable(text(128)),
        "root_bone": nullable(text(128)),
        "center_bone": nullable(text(128)),
        "stiffness": nullable(number(0.0, 4.0)),
        "drag": nullable(number(0.0, 1.0)),
        "gravity_power": nullable(number(0.0, 5.0)),
        "gravity_dir": nullable(vector()),
        "hit_radius": nullable(number(0.0, 0.5)),
        "collider_groups": nullable(text(256)),
        "joints": nullable(
            array(
                obj(
                    {
                        "bone_name": text(128),
                        "stiffness": nullable(number(0.0, 4.0)),
                        "drag": nullable(number(0.0, 1.0)),
                        "gravity_power": nullable(number(0.0, 5.0)),
                        "gravity_dir": nullable(vector()),
                        "hit_radius": nullable(number(0.0, 0.5)),
                    },
                    required=("bone_name",),
                ),
                0,
                128,
            )
        ),
        "collider_name": nullable(text(128)),
        "bone_name": nullable(text(128)),
        "shape": nullable(enum(VRM_COLLIDER_SHAPES)),
        "radius": nullable(number(0.001, 2.0)),
        "offset": nullable(vector()),
        "tail": nullable(vector()),
        "group": nullable(text(128)),
        # CONFIGURE_MTOON
        "base_color_factor": nullable(array(number(0.0, 1.0), 3, 4)),
        "shade_color": nullable(array(number(0.0, 1.0), 3, 4)),
        "shading_shift": nullable(number(-1.0, 1.0)),
        "shading_toony": nullable(number(0.0, 1.0)),
        "gi_equalization": nullable(number(0.0, 1.0)),
        "alpha_mode": nullable(enum(VRM_MTOON_ALPHA_MODES)),
        "alpha_cutoff": nullable(number(0.0, 1.0)),
        "double_sided": nullable(boolean(False)),
        "emissive_color": nullable(array(number(0.0, 10.0), 3, 3)),
        "emissive_strength": nullable(number(0.0, 100.0)),
        "rim_color": nullable(array(number(0.0, 10.0), 3, 3)),
        "rim_fresnel": nullable(number(0.0, 20.0)),
        "rim_lift": nullable(number(0.0, 1.0)),
        "rim_mix": nullable(number(0.0, 1.0)),
        "outline_mode": nullable(enum(VRM_MTOON_OUTLINE_MODES)),
        "outline_width": nullable(number(0.0, 0.2)),
        "outline_color": nullable(array(number(0.0, 1.0), 3, 3)),
        "outline_lighting_mix": nullable(number(0.0, 1.0)),
        "shade_uses_base_tex": nullable(boolean(True)),
        "uv_anim_scroll_x": nullable(number(-20.0, 20.0)),
        "uv_anim_scroll_y": nullable(number(-20.0, 20.0)),
        "uv_anim_rotation": nullable(number(-20.0, 20.0)),
        "make_single_user": boolean(False),
        "rebuild_nodes": boolean(False),
        # BAKE_SPRINGS / IMPORT_VRMA / EXPORT_VRMA
        "frame_start": nullable(integer(-100000, 1000000)),
        "frame_end": nullable(integer(-100000, 1000000)),
        "substeps": integer(1, 8, 2),
        "bake_mode": enum(VRM_BAKE_MODES, "REPLACE_RANGE"),
        "action": nullable(text(128)),
        "action_mode": enum(VRM_VRMA_ACTION_MODES, "STASH"),
        "apply_mtoon": boolean(True),
        "auto_setup": boolean(False),
        "apply_expressions": boolean(True),
        "apply_look_at": boolean(True),
        "scale_hips": boolean(True),
    },
    required=("operation",),
)


def canonical_vrm_studio_ops(result, _raw=None):
    """Cross-field pure-Python validation for ``vrm_studio_ops`` (NO_NUMPY_OK)."""
    p = result.get("parameters") or {}
    op = str(p.get("operation") or "").upper()
    if op in {"IMPORT_VRM", "IMPORT_VRMA"} and not (isinstance(p.get("filepath"), str) and p["filepath"].strip()):
        raise ValueError(f"vrm_studio_ops {op} requires filepath")
    if op in {"EXPORT_VRM", "EXPORT_VRMA"} and not bool(p.get("dry_run", False)):
        if not (isinstance(p.get("filepath"), str) and p["filepath"].strip()):
            raise ValueError(f"vrm_studio_ops {op} requires filepath (or set dry_run=True)")
    if op == "CONFIGURE_HUMANOID":
        bones = p.get("bones")
        if not isinstance(bones, dict) or not bones:
            raise ValueError("vrm_studio_ops CONFIGURE_HUMANOID requires a non-empty 'bones' mapping")
    if op == "CONFIGURE_EXPRESSION":
        act = str(p.get("expression_action") or "UPSERT").upper()
        if act != "RESET_PREVIEWS" and not (isinstance(p.get("expression_name"), str) and p["expression_name"].strip()):
            raise ValueError(f"vrm_studio_ops CONFIGURE_EXPRESSION ({act}) requires expression_name")
    if op == "CONFIGURE_SPRING":
        act = str(p.get("spring_action") or "UPSERT_CHAIN").upper()
        if act == "UPSERT_CHAIN" and not (
            (isinstance(p.get("root_bone"), str) and p["root_bone"].strip())
            or (isinstance(p.get("joints"), list) and p["joints"])
        ):
            raise ValueError("vrm_studio_ops CONFIGURE_SPRING UPSERT_CHAIN requires root_bone or joints")
        if act == "REMOVE_CHAIN" and not (isinstance(p.get("spring_name"), str) and p["spring_name"].strip()):
            raise ValueError("vrm_studio_ops CONFIGURE_SPRING REMOVE_CHAIN requires spring_name")
        if act == "UPSERT_COLLIDER" and not (isinstance(p.get("bone_name"), str) and p["bone_name"].strip()):
            raise ValueError("vrm_studio_ops CONFIGURE_SPRING UPSERT_COLLIDER requires bone_name")
        if act == "REMOVE_COLLIDER" and not (isinstance(p.get("collider_name"), str) and p["collider_name"].strip()):
            raise ValueError("vrm_studio_ops CONFIGURE_SPRING REMOVE_COLLIDER requires collider_name")
    f0, f1 = p.get("frame_start"), p.get("frame_end")
    if f0 is not None and f1 is not None and int(f1) < int(f0):
        raise ValueError(f"vrm_studio_ops frame_end ({f1}) must be >= frame_start ({f0})")
    return result


VRM_STUDIO_SCHEMAS = {"vrm_studio_ops": VRM_STUDIO_SCHEMA}
VRM_STUDIO_SCENE_KINDS = frozenset({"vrm_studio_ops"})
VRM_STUDIO_MUTATIONS = {
    "vrm_studio_ops": ("scene", "object", "armature", "mesh", "materials", "images", "animation", "shape_keys"),
}
VRM_STUDIO_GEOMETRY_KEEPS = frozenset({"vrm_studio_ops"})
VRM_STUDIO_READ_ONLY_OPS = frozenset({
    ("vrm_studio_ops", "INSPECT"),
    ("vrm_studio_ops", "VALIDATE"),
})
VRM_STUDIO_REF_SPECS = {
    "vrm_studio_ops": (("armature", "target_object"), (), ()),
}
VRM_STUDIO_NOTES = {
    "vrm_studio_ops": (
        "Native VRM 1.0/0.x & VRMA Avatar Studio: CREATE_HUMANOID (55-bone starter), IMPORT_VRM/IMPORT_VRMA "
        "(lossless MToon, metadata, SpringBones, LookAt, CUBICSPLINE/action-safe retarget), AUTO_SETUP, "
        "SET_METADATA, CONFIGURE_HUMANOID/EXPRESSION/SPRING/MTOON, BAKE_SPRINGS (NEW_LAYER|REPLACE_RANGE), "
        "read-only INSPECT/VALIDATE, and verified EXPORT_VRM/EXPORT_VRMA."
    ),
}

__all__ = (
    "VRM_BAKE_MODES",
    "VRM_COLLIDER_SHAPES",
    "VRM_EXPRESSION_ACTIONS",
    "VRM_LOOK_AT_TYPES",
    "VRM_MTOON_ALPHA_MODES",
    "VRM_MTOON_OUTLINE_MODES",
    "VRM_OVERRIDE_MODES",
    "VRM_SPEC_VERSIONS",
    "VRM_SPRING_ACTIONS",
    "VRM_STUDIO_GEOMETRY_KEEPS",
    "VRM_STUDIO_MUTATIONS",
    "VRM_STUDIO_NOTES",
    "VRM_STUDIO_OPS",
    "VRM_STUDIO_READ_ONLY_OPS",
    "VRM_STUDIO_REF_SPECS",
    "VRM_STUDIO_SCENE_KINDS",
    "VRM_STUDIO_SCHEMA",
    "VRM_STUDIO_SCHEMAS",
    "VRM_VRMA_ACTION_MODES",
    "canonical_vrm_studio_ops",
)
