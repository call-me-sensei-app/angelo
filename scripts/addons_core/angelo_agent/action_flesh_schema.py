# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The typed ``modifier_add`` / ``modifier_configure`` settings of Angelo's Flesh modifier (doc/angelo/flesh.rst, "The
agent"). Its own module: ``action_schemas`` stays within its size bound. No Blender.

``colliders`` names a collection of the bound scene whose objects press into the flesh (null clears it).
``program_flesh`` binds it and stages private collider copies for evaluation.
"""

from .action_schema_types import integer, nullable, number, obj, text
from .feature_guide_types import H, Guide

BOOL = {'type': 'boolean'}

# What a Flesh modifier does, for an agent that has never heard of it: Angelo's own type, not Blender's. Every lookup
# of modifier_add or modifier_configure returns the typed variants with this description.
FLESH_NOTE = ("Angelo's Flesh (not in stock Blender): on a mesh an armature poses, flesh at bending joints squashes "
              "and bulges beside the crease and stretched skin tightens, every frame from the pose (no simulation or "
              "bake); the objects of the collection colliders names (a chair, a hand, another body) press into it: the "
              "flesh gives way with a dip and bulges around them. Add it to the skinned mesh, not the armature; it "
              "goes after the Armature modifier by itself. strength scales joints, dip and bulge (0 push-out only, "
              "0.5 subtle, 1 natural, 2 strong, 3 cartoon squash); collider_influence scales contact dip and "
              "bulge (0 push-out only, 0.5 gentle, 1 natural, 2 deep). Make the colliders collection first "
              "(collection_link with create) in an earlier program.")
# The modifier's own soft ranges (rna_modifier.cc rna_def_modifier_flesh).
FLESH_SETTINGS = obj({'strength': number(0, 3), 'collider_influence': number(0, 3), 'joint_bulge': number(0, 4),
                      'joint_tighten': number(0, 2), 'use_crease_contact': BOOL,
                      'colliders': nullable(text()), 'contact_bulge': number(0, 4), 'bulge_radius': number(.1, 4),
                      'softness': number(0, 1), 'smooth_iterations': integer(0, 24)}, default={},
                     description=FLESH_NOTE)
# Stated colliders also write the modifier's collection pointer (action_schemas.MODIFIER_ALSO_WRITES).
FLESH_ALSO = ('colliders', ('collection',))

FLESH_GUIDE = Guide(
    "flesh", "Flesh (joint squash and contact)",
    "Pose-driven flesh on a mesh an armature poses: compressed flesh at bending joints (knees, elbows, hips) "
    "swells beside the crease while stretched skin over the joint tightens, and objects in its collider list (a "
    "chair, a hand, another body) press into it with a dip around the contact and the pushed-aside flesh "
    "bulging out. Every frame from the pose alone: no simulation, no bake. The native Flesh modifier.",
    "Chat bar §1 (sets up the selected posed meshes; other selected objects become colliders) "
    "or F3 > Set Up Flesh; Properties > Modifiers > Flesh for every setting.",
    "angelo_scene_program, two programs: first collection_link each object that presses in (a chair, a ball) "
    "into a new collection (create true), then modifier_add with type FLESH on the skinned mesh's handle (not "
    "the armature), settings colliders (that collection's name), strength (joints, dip and bulge: 0 push-out only, "
    "0.5 subtle, 1 natural, 2 strong) and collider_influence (contact dip and bulge: 0.5 gentle, 1 natural, 2 deep); "
    "joints alone need no colliders. The objects must overlap the body to press in: the flesh gives way. Other "
    "settings: joint_bulge, joint_tighten, contact_bulge, bulge_radius, softness, use_crease_contact, smooth_iterations.",
    paths=(("Rig", "Flesh"),),
    menu=("rig_flesh",), doc="flesh", heading="Flesh", requires=("angelo.flesh",),
    suggest="A posed character whose knees, elbows or hips bend, or that sits, leans, grabs or is touched: "
            "flesh squashing, squishing or pressing against something.",
    examples=({"operation": {"kind": "collection_link", "target": H[:-1] + "2",
                             "parameters": {"collection": "Body Colliders", "create": True}}},
              {"operation": {"kind": "modifier_add", "target": H, "parameters": {
                  "type": "FLESH", "settings": {"colliders": "Body Colliders", "strength": 1.0,
                                                "collider_influence": 1.0}}}}),
)
