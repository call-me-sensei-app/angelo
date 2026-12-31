# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender RNA PropertyGroups for VRM 1.0 / VRM 0.x avatar authoring and MToon materials.

Registered synchronously on ``bpy.types.Armature.angelo_vrm`` and ``bpy.types.Material.angelo_vrm_mtoon`` so
saved .blend files keep full VRM metadata, humanoid bone maps, expressions, first-person annotations, look-at
curves, spring bones, colliders, and MToon material parameters across sessions.
"""

import bpy

from .vrm_spec import (
    HUMANOID_BONE_NAMES,
    VRM1_DEFAULT_LICENSE_URL,
    VRM1_EXPRESSION_PRESETS,
)

SPEC_ITEMS = (
    ("1.0", "VRM 1.0", "Modern VRM 1.0 specification (VRMC_vrm, VRMC_materials_mtoon, VRMC_springBone; +Z forward)"),
    ("0.0", "VRM 0.x", "Legacy VRM 0.0 specification (UniVRM 0.x, VSeeFace, VMagicMirror, Luppet; -Z forward)"),
)
AVATAR_PERM_ITEMS = (
    ("onlyAuthor", "Only Author", "Only the author may act as this avatar"),
    ("onlySeparatelyLicensedPerson", "Separately Licensed", "Only explicitly licensed persons may use this avatar"),
    ("everyone", "Everyone", "Anyone may use this avatar"),
)
COMMERCIAL_ITEMS = (
    ("personalNonProfit", "Personal Non-Profit", "Personal non-commercial use only"),
    ("personalProfit", "Personal Profit", "Individual commercial/monetized use allowed"),
    ("corporation", "Corporation", "Corporate and commercial use allowed"),
)
CREDIT_ITEMS = (
    ("required", "Required", "Credit notation is required"),
    ("unnecessary", "Unnecessary", "Credit notation is not required"),
)
MODIFICATION_ITEMS = (
    ("prohibited", "Prohibited", "Modification is not allowed"),
    ("allowModification", "Allow Modification", "Private modification allowed without redistribution"),
    ("allowModificationRedistribution", "Allow Modification & Redistribution", "Modification and redistribution allowed"),
)
VRM0_LICENSE_ITEMS = (
    ("Redistribution_Prohibited", "Redistribution Prohibited", ""),
    ("CC0", "CC0 (Public Domain)", ""),
    ("CC_BY", "CC BY", ""),
    ("CC_BY_NC", "CC BY-NC", ""),
    ("CC_BY_SA", "CC BY-SA", ""),
    ("CC_BY_NC_SA", "CC BY-NC-SA", ""),
    ("CC_BY_ND", "CC BY-ND", ""),
    ("CC_BY_NC_ND", "CC BY-NC-ND", ""),
    ("Other", "Other", ""),
)
OVERRIDE_ITEMS = (
    ("none", "None", "Do not override procedural playback"),
    ("block", "Block", "Block procedural motion while this expression is active"),
    ("blend", "Blend", "Blend procedural motion smoothly with this expression"),
)
FIRST_PERSON_ITEMS = (
    ("auto", "Auto", "Automatically hide head vertices in first-person"),
    ("both", "Both", "Visible in both first-person and third-person"),
    ("thirdPersonOnly", "Third-Person Only", "Hide this mesh in first-person VR view"),
    ("firstPersonOnly", "First-Person Only", "Show this mesh only in first-person VR view"),
)
LOOKAT_ITEMS = (
    ("bone", "Bone", "Rotate leftEye and rightEye humanoid bones"),
    ("expression", "Expression", "Drive lookUp/lookDown/lookLeft/lookRight expressions"),
)
COLLIDER_SHAPE_ITEMS = (
    ("sphere", "Sphere", "Spherical spring collider"),
    ("capsule", "Capsule", "Capsule spring collider (VRM 1.0 native; 3-sphere chain in VRM 0.x)"),
)
OUTLINE_MODE_ITEMS = (
    ("none", "None", "No MToon outline"),
    ("worldCoordinates", "World Coordinates", "Outline thickness in world meters"),
    ("screenCoordinates", "Screen Coordinates", "Constant screen-space outline thickness"),
)
ALPHA_MODE_ITEMS = (
    ("AUTO", "Auto", "Infer alpha mode from material shader and surface render method"),
    ("OPAQUE", "Opaque", "Solid opaque surface"),
    ("MASK", "Alpha Cutout (Mask)", "Binary alpha cutout using Alpha Cutoff threshold"),
    ("BLEND", "Alpha Blend", "Smooth alpha transparency"),
)
DOUBLE_SIDED_ITEMS = (
    ("AUTO", "Auto", "Infer double-sided state from material backface culling setting"),
    ("TRUE", "Double Sided", "Render both front and back faces"),
    ("FALSE", "Single Sided", "Cull back faces"),
)


def _humanoid_annotations():
    return {
        bone: bpy.props.StringProperty(
            name=bone, default="",
            description="Armature bone assigned to this VRM humanoid slot",
        )
        for bone in HUMANOID_BONE_NAMES
    }


AngeloVRMHumanoid = type(
    "AngeloVRMHumanoid",
    (bpy.types.PropertyGroup,),
    {"__annotations__": _humanoid_annotations()},
)


_APPLYING_EXPR_PREVIEW = False
_EXPR_PREVIEW_BASELINES = {}  # arm_data.as_pointer() -> {(mesh_name, sk_name): baseline_float}
_EXPR_PREVIEW_TOUCHED = {}    # arm_data.as_pointer() -> set[(mesh_name, sk_name)]


def _armatures_for_data(arm_data):
    return [o for o in bpy.data.objects if o.type == "ARMATURE" and o.data == arm_data]


def _driven_shape_meshes(arm_objs):
    arm_set = set(arm_objs)
    out = []
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.data is None or obj.data.shape_keys is None:
            continue
        if obj.parent in arm_set or any(m.type == "ARMATURE" and getattr(m, "object", None) in arm_set for m in obj.modifiers):
            out.append(obj)
    return out


def clear_preview_baselines():
    """Clear stored expression preview baselines (e.g. on file load or unregister)."""
    _EXPR_PREVIEW_BASELINES.clear()
    _EXPR_PREVIEW_TOUCHED.clear()


def apply_expression_previews(arm_data):
    """Apply active ``angelo_vrm.expressions[*].preview_weight`` sliders while preserving artist baselines.

    When transitioning from idle (no active previews) into preview mode, existing shape-key values are
    snapshotted once per ``(mesh, shape_key)`` so resetting restores the artist's original values rather
    than clobbering unrelated shape keys to zero.
    """
    global _APPLYING_EXPR_PREVIEW
    if _APPLYING_EXPR_PREVIEW or arm_data is None or not hasattr(arm_data, "angelo_vrm"):
        return {}
    cfg = arm_data.angelo_vrm
    arm_objs = _armatures_for_data(arm_data)
    if not arm_objs:
        return {}
    meshes = _driven_shape_meshes(arm_objs)
    by_name = {m.name: m for m in meshes}
    ptr = arm_data.as_pointer()

    active_accum = {}
    any_active = False
    for ex in cfg.expressions:
        raw_w = float(getattr(ex, "preview_weight", 0.0))
        if raw_w <= 1e-6:
            continue
        any_active = True
        eff_w = (1.0 if raw_w >= 0.5 else 0.0) if ex.is_binary else max(0.0, min(1.0, raw_w))
        for b in ex.binds:
            key = (b.mesh_name, b.shape_key)
            active_accum[key] = max(0.0, min(1.0, active_accum.get(key, 0.0) + eff_w * float(b.weight)))

    baseline = _EXPR_PREVIEW_BASELINES.setdefault(ptr, {})
    touched = _EXPR_PREVIEW_TOUCHED.setdefault(ptr, set())

    # Snapshot baseline values for any newly previewed shape keys before modifying them.
    for key in active_accum:
        if key not in baseline:
            m = by_name.get(key[0])
            if m is not None and m.data.shape_keys is not None:
                kb = m.data.shape_keys.key_blocks.get(key[1])
                if kb is not None:
                    baseline[key] = float(kb.value)

    _APPLYING_EXPR_PREVIEW = True
    try:
        # Restore previously previewed keys that are no longer active back to their baseline.
        for key in list(touched):
            if key not in active_accum:
                m = by_name.get(key[0])
                if m is not None and m.data.shape_keys is not None:
                    kb = m.data.shape_keys.key_blocks.get(key[1])
                    if kb is not None:
                        kb.value = float(baseline.get(key, 0.0))
                touched.discard(key)
        # Apply active preview keys on top of baseline (additive clamped to [0, 1]).
        for key, delta in active_accum.items():
            m = by_name.get(key[0])
            if m is None or m.data.shape_keys is None:
                continue
            kb = m.data.shape_keys.key_blocks.get(key[1])
            if kb is not None:
                base_v = float(baseline.get(key, 0.0))
                kb.value = max(0.0, min(1.0, base_v + float(delta)))
                touched.add(key)
    finally:
        _APPLYING_EXPR_PREVIEW = False

    if not any_active and not touched:
        _EXPR_PREVIEW_BASELINES.pop(ptr, None)
        _EXPR_PREVIEW_TOUCHED.pop(ptr, None)
    return active_accum


def reset_expression_previews(arm_data):
    """Zero every expression ``preview_weight`` on ``arm_data`` and restore shape keys to their pre-preview baseline."""
    global _APPLYING_EXPR_PREVIEW
    if arm_data is None or not hasattr(arm_data, "angelo_vrm"):
        return
    cfg = arm_data.angelo_vrm
    _APPLYING_EXPR_PREVIEW = True
    try:
        for ex in cfg.expressions:
            ex.preview_weight = 0.0
    finally:
        _APPLYING_EXPR_PREVIEW = False
    apply_expression_previews(arm_data)


def _on_expression_preview_update(self, _context):
    apply_expression_previews(getattr(self, "id_data", None))


def _on_expression_name_update(self, _context):
    # Keep preset/custom classification synchronized so renaming to a preset (e.g. "happy") is never silently dropped.
    name = str(getattr(self, "name", "") or "").strip()
    want_custom = name not in VRM1_EXPRESSION_PRESETS
    if bool(getattr(self, "is_custom", False)) != want_custom:
        self.is_custom = want_custom


def _on_gizmos_toggle(_self, context):
    try:
        from . import vrm_overlay
        vrm_overlay.sync_overlay(context)
    except Exception:
        pass


def _on_mtoon_prop_update(self, _context):
    mat = getattr(self, "id_data", None)
    if mat is None:
        return
    try:
        from . import vrm_materials
        vrm_materials.sync_mtoon_viewport_material(mat)
    except Exception:
        pass


def _on_vrm_config_dirty(self, _context):
    """Invalidate cached validation reports and gizmo batches when VRM config changes."""
    arm_data = getattr(self, "id_data", None)
    if arm_data is None:
        return
    try:
        from . import vrm_export, vrm_overlay
        vrm_export.invalidate_validation_cache(arm_data)
        vrm_overlay.invalidate_gizmo_cache(arm_data)
    except Exception:
        pass


class AngeloVRMExpressionBind(bpy.types.PropertyGroup):
    mesh_name: bpy.props.StringProperty(name="Mesh", default="", update=_on_vrm_config_dirty)
    shape_key: bpy.props.StringProperty(name="Shape Key", default="", update=_on_vrm_config_dirty)
    weight: bpy.props.FloatProperty(
        name="Weight", default=1.0, min=0.0, max=1.0, subtype='FACTOR', update=_on_expression_preview_update,
    )


class AngeloVRMExpressionItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Expression", default="happy", update=_on_expression_name_update)
    is_custom: bpy.props.BoolProperty(name="Custom", default=False)
    is_binary: bpy.props.BoolProperty(name="Binary", default=False, update=_on_expression_preview_update)
    override_blink: bpy.props.EnumProperty(name="Override Blink", items=OVERRIDE_ITEMS, default="none")
    override_look_at: bpy.props.EnumProperty(name="Override LookAt", items=OVERRIDE_ITEMS, default="none")
    override_mouth: bpy.props.EnumProperty(name="Override Mouth", items=OVERRIDE_ITEMS, default="none")
    binds: bpy.props.CollectionProperty(type=AngeloVRMExpressionBind)
    expanded: bpy.props.BoolProperty(name="Expanded", default=False)
    preview_weight: bpy.props.FloatProperty(
        name="Preview", default=0.0, min=0.0, max=1.0, subtype='FACTOR',
        description="Live viewport preview weight for this expression",
        update=_on_expression_preview_update,
    )


class AngeloVRMSpringJointItem(bpy.types.PropertyGroup):
    bone: bpy.props.StringProperty(name="Bone", default="", update=_on_vrm_config_dirty)
    stiffness: bpy.props.FloatProperty(name="Stiffness", default=1.0, min=0.0, max=4.0)
    drag_force: bpy.props.FloatProperty(name="Drag Force", default=0.4, min=0.0, max=1.0, subtype='FACTOR')
    gravity_power: bpy.props.FloatProperty(name="Gravity Power", default=0.1, min=0.0, max=2.0)
    gravity_dir: bpy.props.FloatVectorProperty(
        name="Gravity Dir (VRM Y-Up)", size=3, default=(0.0, -1.0, 0.0),
        description="Gravity direction in canonical VRM 1.0 space (+X left, +Y up, +Z forward)",
    )
    hit_radius: bpy.props.FloatProperty(
        name="Hit Radius", default=0.02, min=0.0, max=0.5, unit='LENGTH', update=_on_vrm_config_dirty,
    )


class AngeloVRMSpringBoneItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="HairSpring")
    root_bone: bpy.props.StringProperty(name="Root Bone", default="", update=_on_vrm_config_dirty)
    stiffness: bpy.props.FloatProperty(name="Stiffness", default=1.0, min=0.0, max=4.0)
    drag_force: bpy.props.FloatProperty(name="Drag Force", default=0.4, min=0.0, max=1.0, subtype='FACTOR')
    gravity_power: bpy.props.FloatProperty(name="Gravity Power", default=0.1, min=0.0, max=2.0)
    gravity_dir: bpy.props.FloatVectorProperty(
        name="Gravity Dir (VRM Y-Up)", size=3, default=(0.0, -1.0, 0.0),
        description="Gravity direction in canonical VRM 1.0 space (+X left, +Y up, +Z forward)",
    )
    hit_radius: bpy.props.FloatProperty(
        name="Hit Radius", default=0.02, min=0.0, max=0.5, unit='LENGTH', update=_on_vrm_config_dirty,
    )
    center_bone: bpy.props.StringProperty(name="Center Bone", default="")
    collider_groups: bpy.props.StringProperty(
        name="Collider Groups", default="", description="Comma-separated collider group names",
        update=_on_vrm_config_dirty,
    )
    joints: bpy.props.CollectionProperty(type=AngeloVRMSpringJointItem)
    show_joints: bpy.props.BoolProperty(name="Per-Joint Overrides", default=False)


class AngeloVRMColliderItem(bpy.types.PropertyGroup):
    group: bpy.props.StringProperty(
        name="Group", default="Head",
        description="Collider group name (comma-separated for multi-group membership)",
        update=_on_vrm_config_dirty,
    )
    bone: bpy.props.StringProperty(name="Bone", default="", update=_on_vrm_config_dirty)
    shape: bpy.props.EnumProperty(name="Shape", items=COLLIDER_SHAPE_ITEMS, default="sphere", update=_on_vrm_config_dirty)
    offset: bpy.props.FloatVectorProperty(
        name="Offset (VRM Y-Up)", size=3, default=(0.0, 0.0, 0.0), subtype='TRANSLATION',
        description="Collider center offset in canonical VRM 1.0 meters (+X left, +Y up, +Z forward)",
        update=_on_vrm_config_dirty,
    )
    tail: bpy.props.FloatVectorProperty(
        name="Tail (VRM Y-Up)", size=3, default=(0.0, -0.15, 0.0), subtype='TRANSLATION',
        description="Capsule tail offset in canonical VRM 1.0 meters (+X left, +Y up, +Z forward)",
        update=_on_vrm_config_dirty,
    )
    radius: bpy.props.FloatProperty(
        name="Radius", default=0.08, min=0.001, max=1.0, unit='LENGTH', update=_on_vrm_config_dirty,
    )


class AngeloVRMFirstPersonMeshItem(bpy.types.PropertyGroup):
    mesh_name: bpy.props.StringProperty(name="Mesh", default="")
    annotation: bpy.props.EnumProperty(name="Visibility", items=FIRST_PERSON_ITEMS, default="auto")


class AngeloVRMConfig(bpy.types.PropertyGroup):
    spec_version: bpy.props.EnumProperty(name="VRM Version", items=SPEC_ITEMS, default="1.0", update=_on_vrm_config_dirty)
    # Metadata & license
    model_name: bpy.props.StringProperty(name="Title", default="", update=_on_vrm_config_dirty)
    version: bpy.props.StringProperty(name="Version", default="1.0")
    authors: bpy.props.StringProperty(
        name="Authors", default="Author", description="Comma-separated author names", update=_on_vrm_config_dirty,
    )
    copyright_info: bpy.props.StringProperty(name="Copyright", default="")
    contact_info: bpy.props.StringProperty(name="Contact", default="")
    references: bpy.props.StringProperty(name="References", default="", description="Comma-separated reference URLs")
    third_party_licenses: bpy.props.StringProperty(name="Third-Party Licenses", default="")
    thumbnail: bpy.props.PointerProperty(name="Thumbnail", type=bpy.types.Image)
    license_url: bpy.props.StringProperty(name="License URL", default=VRM1_DEFAULT_LICENSE_URL, update=_on_vrm_config_dirty)
    other_license_url: bpy.props.StringProperty(name="Other License URL", default="")
    other_permission_url: bpy.props.StringProperty(name="Other Permission URL", default="")
    avatar_permission: bpy.props.EnumProperty(name="Avatar Usage", items=AVATAR_PERM_ITEMS, default="onlyAuthor")
    allow_violent: bpy.props.BoolProperty(name="Allow Violent Usage", default=False)
    allow_sexual: bpy.props.BoolProperty(name="Allow Sexual Usage", default=False)
    commercial_usage: bpy.props.EnumProperty(name="Commercial Usage", items=COMMERCIAL_ITEMS, default="personalNonProfit")
    allow_political_religious: bpy.props.BoolProperty(name="Allow Political/Religious", default=False)
    allow_antisocial_hate: bpy.props.BoolProperty(name="Allow Antisocial/Hate", default=False)
    credit_notation: bpy.props.EnumProperty(name="Credit Notation", items=CREDIT_ITEMS, default="required")
    allow_redistribution: bpy.props.BoolProperty(name="Allow Redistribution", default=False)
    modification: bpy.props.EnumProperty(name="Modification", items=MODIFICATION_ITEMS, default="prohibited")
    vrm0_license_name: bpy.props.EnumProperty(name="VRM 0.x License", items=VRM0_LICENSE_ITEMS, default="Redistribution_Prohibited")
    # Humanoid, expressions, look-at, first-person, spring physics
    humanoid: bpy.props.PointerProperty(type=AngeloVRMHumanoid)
    expressions: bpy.props.CollectionProperty(type=AngeloVRMExpressionItem)
    first_person_offset: bpy.props.FloatVectorProperty(
        name="Eye Offset (VRM Y-Up)", size=3, default=(0.0, 0.06, 0.0), subtype='TRANSLATION',
        description="First-person camera offset from Head bone in canonical VRM 1.0 meters",
        update=_on_vrm_config_dirty,
    )
    first_person_meshes: bpy.props.CollectionProperty(type=AngeloVRMFirstPersonMeshItem)
    look_at_type: bpy.props.EnumProperty(name="LookAt Type", items=LOOKAT_ITEMS, default="bone")
    look_at_h_inner: bpy.props.FloatProperty(name="Horiz. Inner (°)", default=10.0, min=0.0, max=90.0)
    look_at_h_outer: bpy.props.FloatProperty(name="Horiz. Outer (°)", default=10.0, min=0.0, max=90.0)
    look_at_v_down: bpy.props.FloatProperty(name="Vert. Down (°)", default=10.0, min=0.0, max=90.0)
    look_at_v_up: bpy.props.FloatProperty(name="Vert. Up (°)", default=10.0, min=0.0, max=90.0)
    look_at_h_inner_in: bpy.props.FloatProperty(name="Horiz. Inner Input Max (°)", default=90.0, min=0.0, max=90.0)
    look_at_h_outer_in: bpy.props.FloatProperty(name="Horiz. Outer Input Max (°)", default=90.0, min=0.0, max=90.0)
    look_at_v_down_in: bpy.props.FloatProperty(name="Vert. Down Input Max (°)", default=90.0, min=0.0, max=90.0)
    look_at_v_up_in: bpy.props.FloatProperty(name="Vert. Up Input Max (°)", default=90.0, min=0.0, max=90.0)
    springs: bpy.props.CollectionProperty(type=AngeloVRMSpringBoneItem)
    colliders: bpy.props.CollectionProperty(type=AngeloVRMColliderItem)
    # Panel foldout state
    show_meta: bpy.props.BoolProperty(name="Metadata & License", default=True)
    show_humanoid: bpy.props.BoolProperty(name="Humanoid Bones", default=True)
    show_optional_bones: bpy.props.BoolProperty(name="Optional Bones", default=False)
    show_finger_bones: bpy.props.BoolProperty(name="Finger Bones", default=False)
    show_expressions: bpy.props.BoolProperty(name="Expressions", default=False)
    show_first_person: bpy.props.BoolProperty(name="First Person & LookAt", default=False)
    show_springs: bpy.props.BoolProperty(name="Spring Bones & Colliders", default=False)
    show_all_validation: bpy.props.BoolProperty(name="Show All Findings", default=False)
    show_gizmos: bpy.props.BoolProperty(
        name="Show 3D Gizmos", default=False,
        description="Draw SpringBone colliders, joint radii, and first-person eye offset in the 3D Viewport",
        update=_on_gizmos_toggle,
    )
    show_gizmos_xray: bpy.props.BoolProperty(
        name="X-Ray Gizmos", default=True,
        description="Draw VRM collider wireframes through character meshes",
        update=_on_gizmos_toggle,
    )


class AngeloVRMMToonConfig(bpy.types.PropertyGroup):
    use_custom: bpy.props.BoolProperty(
        name="Override MToon Settings", default=False,
        description="Use custom MToon parameters below instead of auto-extracting from the shader node graph",
        update=_on_mtoon_prop_update,
    )
    enabled: bpy.props.BoolProperty(name="Export as MToon", default=True, update=_on_mtoon_prop_update)
    unlit: bpy.props.BoolProperty(name="Unlit (KHR_materials_unlit)", default=False, update=_on_mtoon_prop_update)
    base_color_factor: bpy.props.FloatVectorProperty(
        name="Base Color Factor", size=4, subtype='COLOR', min=0.0, max=1.0, default=(1.0, 1.0, 1.0, 1.0),
        description="Multiplicative base color tint & alpha applied over Base Color texture (glTF baseColorFactor)",
        update=_on_mtoon_prop_update,
    )
    alpha_mode: bpy.props.EnumProperty(
        name="Alpha Mode", items=ALPHA_MODE_ITEMS, default="AUTO", update=_on_mtoon_prop_update,
    )
    alpha_cutoff: bpy.props.FloatProperty(
        name="Alpha Cutoff", default=0.5, min=0.0, max=1.0, subtype='FACTOR', update=_on_mtoon_prop_update,
    )
    double_sided: bpy.props.EnumProperty(name="Double Sided", items=DOUBLE_SIDED_ITEMS, default="AUTO")
    emissive_color: bpy.props.FloatVectorProperty(
        name="Emissive Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.0, 0.0, 0.0),
        update=_on_mtoon_prop_update,
    )
    emissive_strength: bpy.props.FloatProperty(
        name="Emissive Strength", default=1.0, min=0.0, max=20.0, update=_on_mtoon_prop_update,
    )
    emissive_texture: bpy.props.PointerProperty(
        name="Emissive Texture", type=bpy.types.Image, update=_on_mtoon_prop_update,
    )
    shade_color: bpy.props.FloatVectorProperty(
        name="Shade Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.75, 0.72, 0.78),
        update=_on_mtoon_prop_update,
    )
    shade_uses_base_tex: bpy.props.BoolProperty(
        name="Shade Uses Base Texture", default=True,
        description="When no separate Shade Texture is set, mirror baseColorTexture into shadeMultiplyTexture",
        update=_on_mtoon_prop_update,
    )
    shading_shift: bpy.props.FloatProperty(
        name="Shading Shift", default=-0.1, min=-1.0, max=1.0, subtype='FACTOR', update=_on_mtoon_prop_update,
    )
    shading_shift_texture: bpy.props.PointerProperty(
        name="Shading Shift Texture", type=bpy.types.Image, update=_on_mtoon_prop_update,
    )
    shading_shift_texture_scale: bpy.props.FloatProperty(
        name="Shading Shift Tex Scale", default=1.0, min=-5.0, max=5.0, update=_on_mtoon_prop_update,
    )
    shading_toony: bpy.props.FloatProperty(
        name="Shading Toony", default=0.85, min=0.0, max=1.0, subtype='FACTOR', update=_on_mtoon_prop_update,
    )
    gi_equalization: bpy.props.FloatProperty(
        name="GI Equalization", default=0.9, min=0.0, max=1.0, subtype='FACTOR', update=_on_mtoon_prop_update,
    )
    rim_color: bpy.props.FloatVectorProperty(
        name="Rim Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.0, 0.0, 0.0),
        update=_on_mtoon_prop_update,
    )
    rim_fresnel_power: bpy.props.FloatProperty(
        name="Rim Fresnel Power", default=5.0, min=0.0, max=100.0, update=_on_mtoon_prop_update,
    )
    rim_lift: bpy.props.FloatProperty(
        name="Rim Lift", default=0.0, min=-1.0, max=1.0, subtype='FACTOR', update=_on_mtoon_prop_update,
    )
    rim_lighting_mix: bpy.props.FloatProperty(
        name="Rim Lighting Mix", default=1.0, min=0.0, max=1.0, subtype='FACTOR', update=_on_mtoon_prop_update,
    )
    matcap_color: bpy.props.FloatVectorProperty(
        name="MatCap Factor", size=3, subtype='COLOR', min=0.0, max=1.0, default=(1.0, 1.0, 1.0),
        update=_on_mtoon_prop_update,
    )
    outline_mode: bpy.props.EnumProperty(name="Outline Mode", items=OUTLINE_MODE_ITEMS, default="none")
    outline_width: bpy.props.FloatProperty(name="Outline Width", default=0.002, min=0.0, max=0.1, precision=4)
    outline_color: bpy.props.FloatVectorProperty(
        name="Outline Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.08, 0.06, 0.10),
    )
    outline_lighting_mix: bpy.props.FloatProperty(name="Outline Lighting Mix", default=1.0, min=0.0, max=1.0, subtype='FACTOR')
    transparent_with_z_write: bpy.props.BoolProperty(name="Transparent With ZWrite", default=False)
    render_queue_offset: bpy.props.IntProperty(name="Render Queue Offset", default=0, min=-9, max=9)
    shade_texture: bpy.props.PointerProperty(name="Shade Texture", type=bpy.types.Image, update=_on_mtoon_prop_update)
    matcap_texture: bpy.props.PointerProperty(name="MatCap Texture", type=bpy.types.Image, update=_on_mtoon_prop_update)
    rim_texture: bpy.props.PointerProperty(name="Rim Texture", type=bpy.types.Image, update=_on_mtoon_prop_update)
    outline_texture: bpy.props.PointerProperty(name="Outline Width Texture", type=bpy.types.Image)
    uv_anim_mask_texture: bpy.props.PointerProperty(name="UV Anim Mask Texture", type=bpy.types.Image)
    uv_anim_scroll_x: bpy.props.FloatProperty(name="UV Scroll X", default=0.0, min=-10.0, max=10.0)
    uv_anim_scroll_y: bpy.props.FloatProperty(name="UV Scroll Y", default=0.0, min=-10.0, max=10.0)
    uv_anim_rotation: bpy.props.FloatProperty(name="UV Rotation", default=0.0, min=-10.0, max=10.0)


CLASSES = (
    AngeloVRMHumanoid,
    AngeloVRMExpressionBind,
    AngeloVRMExpressionItem,
    AngeloVRMSpringJointItem,
    AngeloVRMSpringBoneItem,
    AngeloVRMColliderItem,
    AngeloVRMFirstPersonMeshItem,
    AngeloVRMConfig,
    AngeloVRMMToonConfig,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Armature.angelo_vrm = bpy.props.PointerProperty(type=AngeloVRMConfig)
    bpy.types.Material.angelo_vrm_mtoon = bpy.props.PointerProperty(type=AngeloVRMMToonConfig)


def unregister():
    clear_preview_baselines()
    if hasattr(bpy.types.Material, "angelo_vrm_mtoon"):
        del bpy.types.Material.angelo_vrm_mtoon
    if hasattr(bpy.types.Armature, "angelo_vrm"):
        del bpy.types.Armature.angelo_vrm
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
