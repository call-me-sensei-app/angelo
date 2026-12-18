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


class AngeloVRMExpressionBind(bpy.types.PropertyGroup):
    mesh_name: bpy.props.StringProperty(name="Mesh", default="")
    shape_key: bpy.props.StringProperty(name="Shape Key", default="")
    weight: bpy.props.FloatProperty(name="Weight", default=1.0, min=0.0, max=1.0, subtype='FACTOR')


class AngeloVRMExpressionItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Expression", default="happy")
    is_custom: bpy.props.BoolProperty(name="Custom", default=False)
    is_binary: bpy.props.BoolProperty(name="Binary", default=False)
    override_blink: bpy.props.EnumProperty(name="Override Blink", items=OVERRIDE_ITEMS, default="none")
    override_look_at: bpy.props.EnumProperty(name="Override LookAt", items=OVERRIDE_ITEMS, default="none")
    override_mouth: bpy.props.EnumProperty(name="Override Mouth", items=OVERRIDE_ITEMS, default="none")
    binds: bpy.props.CollectionProperty(type=AngeloVRMExpressionBind)
    expanded: bpy.props.BoolProperty(name="Expanded", default=False)


class AngeloVRMSpringBoneItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="HairSpring")
    root_bone: bpy.props.StringProperty(name="Root Bone", default="")
    stiffness: bpy.props.FloatProperty(name="Stiffness", default=1.0, min=0.0, max=4.0)
    drag_force: bpy.props.FloatProperty(name="Drag Force", default=0.4, min=0.0, max=1.0, subtype='FACTOR')
    gravity_power: bpy.props.FloatProperty(name="Gravity Power", default=0.1, min=0.0, max=2.0)
    gravity_dir: bpy.props.FloatVectorProperty(name="Gravity Dir", size=3, default=(0.0, -1.0, 0.0))
    hit_radius: bpy.props.FloatProperty(name="Hit Radius", default=0.02, min=0.0, max=0.5, unit='LENGTH')
    center_bone: bpy.props.StringProperty(name="Center Bone", default="")
    collider_groups: bpy.props.StringProperty(
        name="Collider Groups", default="", description="Comma-separated collider group names",
    )


class AngeloVRMColliderItem(bpy.types.PropertyGroup):
    group: bpy.props.StringProperty(name="Group", default="Head")
    bone: bpy.props.StringProperty(name="Bone", default="")
    shape: bpy.props.EnumProperty(name="Shape", items=COLLIDER_SHAPE_ITEMS, default="sphere")
    offset: bpy.props.FloatVectorProperty(name="Offset", size=3, default=(0.0, 0.0, 0.0), subtype='TRANSLATION')
    tail: bpy.props.FloatVectorProperty(name="Tail", size=3, default=(0.0, -0.15, 0.0), subtype='TRANSLATION')
    radius: bpy.props.FloatProperty(name="Radius", default=0.08, min=0.001, max=1.0, unit='LENGTH')


class AngeloVRMFirstPersonMeshItem(bpy.types.PropertyGroup):
    mesh_name: bpy.props.StringProperty(name="Mesh", default="")
    annotation: bpy.props.EnumProperty(name="Visibility", items=FIRST_PERSON_ITEMS, default="auto")


class AngeloVRMConfig(bpy.types.PropertyGroup):
    spec_version: bpy.props.EnumProperty(name="VRM Version", items=SPEC_ITEMS, default="1.0")
    # Metadata & license
    model_name: bpy.props.StringProperty(name="Title", default="")
    version: bpy.props.StringProperty(name="Version", default="1.0")
    authors: bpy.props.StringProperty(name="Authors", default="Author", description="Comma-separated author names")
    copyright_info: bpy.props.StringProperty(name="Copyright", default="")
    contact_info: bpy.props.StringProperty(name="Contact", default="")
    references: bpy.props.StringProperty(name="References", default="", description="Comma-separated reference URLs")
    third_party_licenses: bpy.props.StringProperty(name="Third-Party Licenses", default="")
    thumbnail: bpy.props.PointerProperty(name="Thumbnail", type=bpy.types.Image)
    license_url: bpy.props.StringProperty(name="License URL", default=VRM1_DEFAULT_LICENSE_URL)
    other_license_url: bpy.props.StringProperty(name="Other License URL", default="")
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
    first_person_offset: bpy.props.FloatVectorProperty(name="Eye Offset", size=3, default=(0.0, 0.06, 0.0), subtype='TRANSLATION')
    first_person_meshes: bpy.props.CollectionProperty(type=AngeloVRMFirstPersonMeshItem)
    look_at_type: bpy.props.EnumProperty(name="LookAt Type", items=LOOKAT_ITEMS, default="bone")
    look_at_h_inner: bpy.props.FloatProperty(name="Horiz. Inner (°)", default=10.0, min=0.0, max=90.0)
    look_at_h_outer: bpy.props.FloatProperty(name="Horiz. Outer (°)", default=10.0, min=0.0, max=90.0)
    look_at_v_down: bpy.props.FloatProperty(name="Vert. Down (°)", default=10.0, min=0.0, max=90.0)
    look_at_v_up: bpy.props.FloatProperty(name="Vert. Up (°)", default=10.0, min=0.0, max=90.0)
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


class AngeloVRMMToonConfig(bpy.types.PropertyGroup):
    use_custom: bpy.props.BoolProperty(
        name="Override MToon Settings", default=False,
        description="Use custom MToon parameters below instead of auto-extracting from the shader node graph",
    )
    enabled: bpy.props.BoolProperty(name="Export as MToon", default=True)
    unlit: bpy.props.BoolProperty(name="Unlit (KHR_materials_unlit)", default=False)
    shade_color: bpy.props.FloatVectorProperty(
        name="Shade Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.75, 0.72, 0.78),
    )
    shading_shift: bpy.props.FloatProperty(name="Shading Shift", default=-0.1, min=-1.0, max=1.0, subtype='FACTOR')
    shading_toony: bpy.props.FloatProperty(name="Shading Toony", default=0.85, min=0.0, max=1.0, subtype='FACTOR')
    gi_equalization: bpy.props.FloatProperty(name="GI Equalization", default=0.9, min=0.0, max=1.0, subtype='FACTOR')
    rim_color: bpy.props.FloatVectorProperty(
        name="Rim Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.0, 0.0, 0.0),
    )
    rim_fresnel_power: bpy.props.FloatProperty(name="Rim Fresnel Power", default=5.0, min=0.0, max=100.0)
    rim_lift: bpy.props.FloatProperty(name="Rim Lift", default=0.0, min=-1.0, max=1.0, subtype='FACTOR')
    rim_lighting_mix: bpy.props.FloatProperty(name="Rim Lighting Mix", default=1.0, min=0.0, max=1.0, subtype='FACTOR')
    matcap_color: bpy.props.FloatVectorProperty(
        name="MatCap Factor", size=3, subtype='COLOR', min=0.0, max=1.0, default=(1.0, 1.0, 1.0),
    )
    outline_mode: bpy.props.EnumProperty(name="Outline Mode", items=OUTLINE_MODE_ITEMS, default="none")
    outline_width: bpy.props.FloatProperty(name="Outline Width", default=0.002, min=0.0, max=0.1, precision=4)
    outline_color: bpy.props.FloatVectorProperty(
        name="Outline Color", size=3, subtype='COLOR', min=0.0, max=1.0, default=(0.08, 0.06, 0.10),
    )
    outline_lighting_mix: bpy.props.FloatProperty(name="Outline Lighting Mix", default=1.0, min=0.0, max=1.0, subtype='FACTOR')
    transparent_with_z_write: bpy.props.BoolProperty(name="Transparent With ZWrite", default=False)
    render_queue_offset: bpy.props.IntProperty(name="Render Queue Offset", default=0, min=-9, max=9)
    shade_texture: bpy.props.PointerProperty(name="Shade Texture", type=bpy.types.Image)
    matcap_texture: bpy.props.PointerProperty(name="MatCap Texture", type=bpy.types.Image)
    rim_texture: bpy.props.PointerProperty(name="Rim Texture", type=bpy.types.Image)
    outline_texture: bpy.props.PointerProperty(name="Outline Width Texture", type=bpy.types.Image)


CLASSES = (
    AngeloVRMHumanoid,
    AngeloVRMExpressionBind,
    AngeloVRMExpressionItem,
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
    if hasattr(bpy.types.Material, "angelo_vrm_mtoon"):
        del bpy.types.Material.angelo_vrm_mtoon
    if hasattr(bpy.types.Armature, "angelo_vrm"):
        del bpy.types.Armature.angelo_vrm
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
