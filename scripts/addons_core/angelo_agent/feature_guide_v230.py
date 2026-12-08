# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The feature guide's v2.3.0 Anime, Hand Grab and Shape Key Toolkit entries (appended to ``feature_guide.GUIDES``):
kept apart so each module stays within the size rule. Model-visible English. No Blender."""

from .feature_guide_types import H, Guide

V230_GUIDES = (
    Guide("anime_toolkit", "Anime & Stylized (cel shaders, outlines, face normals, line art, hair and lighting)",
          "Styles selected meshes with 2/3/4-band cel shaders (EEVEE Cel, NPR Light or Cycles Toon), inverted-hull "
          "outlines, ellipsoidal face normals (live Data Transfer modifier or baked), Grease Pencil v3 Line Art, "
          "stylized hair strands and 3-point anime lighting. Outlines and Cycles Toon work in both EEVEE and Cycles; "
          "EEVEE Cel and NPR Light warn when Cycles is active.",
          "Chat bar §1 or F3 > Anime & Stylized: a non-modal corner card over the 3D view with shader style and band "
          "controls, outline thickness presets, face normal mode, and Line Art, Hair Strand and 3-Point Lighting "
          "actions.",
          "angelo_scene_program operations anime_cel_shader, anime_outline, anime_face_normals, anime_lineart, "
          "anime_hair_strand and anime_lighting; or interactive operators bpy.ops.angelo.anime_cel_shader, "
          "anime_outline, anime_face_normals, anime_lineart, anime_hair_strand and anime_lighting.",
          paths=(('Create', 'Render', 'Anime & Stylized'),),
          examples=({"operation": {"kind": "anime_cel_shader", "target": H,
                                   "parameters": {"style": "EEVEE_CEL", "bands": 3}}},),
          menu=("anime_toolkit",), doc="anime_toolkit", heading="Anime & Stylized",
          requires=("angelo.anime_card",),
          suggest="The person wants an anime, toon or NPR look, cel shading, inverted-hull outlines, smooth anime "
                  "face normals, Line Art or stylized hair strands."),
    Guide("hand_grab", "Hand Grab (finger-to-prop posing)",
          "Wraps (WRAP) or resolves (RESOLVE) a rigged character's left, right or both hands on one or more prop "
          "meshes within the surface clearance chosen (Flush, 1 mm, 2 mm, 4 mm: the gap WRAP aims its contact at; "
          "every finger and the palm may go at most 0.05 finger radii past the prop's surface, RESOLVE alike, at "
          "every preset), checked on "
          "the mesh Blender displays; a placement it cannot pose within that clearance is refused, naming the "
          "fingers or palm and how deep, and nothing is posed. A mesh it cannot check (a viewport modifier other "
          "than deforms, Subdivision or Multires; instancing; Subdivision under a grab of the body itself) is "
          "refused naming the modifier. RELEASE opens a grasp (no prop check). Optional thumb opposition and "
          "multi-frame animation baking.",
          "Chat bar §1 or F3 > Hand Grab: a non-modal corner card that detects the selected armature and prop "
          "meshes, lets you choose hand side, mode, clearance, thumb opposition and multi-frame baking, and reports "
          "wrapped digits and worst penetration.",
          "angelo_execute_python calling bpy.ops.angelo.hand_grab_prop(mode=WRAP|RESOLVE|RELEASE, "
          "grip_style=AUTO|SURFACE, hand_side=LEFT|RIGHT|BOTH, clearance=, keyframe=, bake_range=) with the "
          "armature active and prop meshes selected.",
          paths=(('Rig', 'Hand Grab'),),
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Wrap the character's right hand onto Sword with thumb opposition",
              "code": "import bpy\nrig, prop = bpy.data.objects['Rig'], bpy.data.objects['Sword']\n"
                      "with bpy.context.temp_override(active_object=rig, object=rig, selected_objects=[rig, prop]):\n"
                      "    bpy.ops.angelo.hand_grab_prop(hand_side='RIGHT', mode='WRAP', grip_style='AUTO')\n"}},),
          menu=("hand_grab",), doc="hand_grab", heading="Hand Grab",
          requires=("angelo.hand_grab_card",),
          suggest="A character needs to hold, grip or rest fingers cleanly on a prop, weapon, handle or object."),
    Guide("shape_keys", "Shape Key Toolkit (sync, cleanup, sort, batch and presets)",
          "Inspects a mesh's shape keys (total, category summary, driven and locked counts), syncs body shape keys "
          "onto clothing or secondary meshes (link drivers, copy values or unlink), previews and cleans up empty "
          "keys, duplicates and broken drivers while protecting driven or locked keys, sorts keys by category, "
          "zeros all keys, and saves or loads JSON shape-key presets.",
          "Chat bar §1 or F3 > Shape Key Toolkit: a non-modal corner card showing live shape-key stats on the active "
          "mesh, body-to-target sync controls, dry-run cleanup preview and clean up, category sorting, Zero All and "
          "preset save/load.",
          "angelo_execute_python calling bpy.ops.angelo.shape_key_sync(action=LINK|COPY_VALUES|UNLINK), "
          "bpy.ops.angelo.shape_key_cleanup, bpy.ops.angelo.shape_key_sort, bpy.ops.angelo.shape_key_batch, "
          "bpy.ops.angelo.shape_key_preset_save and bpy.ops.angelo.shape_key_preset_load.",
          paths=(('Rig', 'Shape Key Toolkit'),),
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Link matching shape keys from Body onto Jacket with drivers",
              "code": "import bpy\nbody, jacket = bpy.data.objects['Body'], bpy.data.objects['Jacket']\n"
                      "with bpy.context.temp_override(active_object=body, object=body, selected_objects=[body, jacket]):\n"
                      "    bpy.ops.angelo.shape_key_sync(action='LINK')\n"}},),
          menu=("shape_keys",), doc="shape_keys", heading="Shape Key Toolkit",
          requires=("angelo.shape_key_card",),
          suggest="A character or garment mesh needs shape keys synced across meshes, cleaned up, sorted, zeroed or "
                  "saved as reusable presets."),
    Guide("helpers", "Quick Helpers (set down, line up, tidy, mirror)",
          "Everyday placement and clean-up in one call each: Set Down (onto the surface below or the floor, "
          "optionally with the origin moved to the bottom first), Line Up (sides, origins or rotation/scale) and "
          "Distribute (equal gaps) measure whole assemblies, Mirror Across (a live Mirror modifier or mirrored "
          "copies of meshes without children, across the active object, cursor or world), Tidy Mesh "
          "(merge in world metres and preserve authored data while dissolving degenerate and duplicate faces and "
          "straight-line points, and turning faces outward; set loose=True to discard loose parts), "
          "Place Origin (bottom, center, selected points, cursor, "
          "world), Save Version (once the working file has been saved), New Collection and Solo Collection.",
          "Shift+Q over the 3D view opens the Quick Helpers wheel; chat bar §1; F3 by name.",
          "angelo_execute_python running bpy.ops.angelo.set_down / line_up / distribute / mirror_across / tidy_mesh "
          "/ place_origin with objects as a JSON array of current scene and view-layer names (omit or use [] for "
          "the selection). Place Origin takes where=\"BOTTOM\", \"CENTER\", \"SELECTION\" (selected vertices on every "
          "target in Edit Mode), \"CURSOR\" or \"WORLD\". Tidy Mesh requires single-user meshes and, in Edit Mode, "
          "targets in the edit set. Only Line Up and Mirror Across take active as a target name. "
          "Each operator reports what it did or the reason it refused.",
          paths=(('Model', 'Quick Helpers'),),
          menu=("helpers",), doc="helpers", heading="Quick Helpers",
          requires=("angelo.set_down", "angelo.line_up", "angelo.tidy_mesh", "angelo.mirror_across",
                    "angelo.place_origin"),
          suggest="Objects floating above or sunk into the floor, a row to line up or space evenly, or an imported "
                  "or generated mesh to clean.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Place the lantern's origin at its bottom",
              "code": "import bpy, json\n"
                      "bpy.ops.angelo.place_origin(where='BOTTOM', objects=json.dumps(['Lantern']))\n"}},)),
    Guide("pixel_art", "Pixel art on a model (texels, palette, Pixel Pencil)",
          "Makes a mesh a pixel-art asset: a PixelArt UV map at one texel density (texels per metre, the same on "
          "every face, islands on the texel grid), a texture sized for it, the current look of any material baked in "
          "and reduced to a palette (or a palette given as hex colours), one material sampling it by nearest texel, "
          "and the palette for the Pixel Pencil (Texture Paint and Image Editor: whole texels, fill, pick). Geometry "
          "is never changed. Returns measured facts and checks.",
          "Chat bar §1; F3 > Pixel Art. Paint with the Pixel Pencil tool in Texture Paint.",
          "angelo_execute_python running bpy.ops.angelo.pixel_art on the active mesh in Object Mode: density "
          "(texels per metre: a few dozen is typical pixel art, fewer gives chunkier texels), colours (palette "
          "size), or palette (hex colours) for a "
          "fixed palette; unwrap SMART/SEAMS/KEEP, snap ISLANDS or CORNERS (boxy low-poly models), source LOOK "
          "(bake the current materials) or BLANK, shading LIT or FLAT (unlit, exact colours). Then read "
          "json.loads(bpy.context.window_manager.angelo_pixel_art_receipt): checks (each passed), size, "
          "colours_used, density_px_per_m, palette. To paint further texels, write image.pixels with palette "
          "colours only; bpy.ops.angelo.pixel_art_check(density=, colours=) measures again.",
          paths=(('Model', 'Pixel Art'),),
          menu=("pixel_art",), doc="pixel_art", heading="Pixel Art", requires=("angelo.pixel_art",),
          suggest="Stylized, retro or voxel-look game props and characters; a request for a limited palette.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Texture the active mesh as 24-colour pixel art at 24 texels per metre",
              "code": "import bpy, json\nobj = bpy.context.active_object\n"
                      "with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):\n"
                      "    bpy.ops.angelo.pixel_art(density=24.0, colours=24)\n"
                      "facts = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt)\n"
                      "result = {'checks': facts['checks'], 'size': facts['size'], "
                      "'colours_used': facts['colours_used']}\n"}},)),
    Guide("flesh", "Flesh (joint squash and contact)",
          "Pose-driven flesh on a mesh an armature poses: compressed flesh at bending joints (knees, elbows, hips) "
          "swells beside the crease while stretched skin over the joint tightens, and objects in its collider list (a "
          "chair, a hand, another body) press into it with a dip around the contact and the pushed-aside flesh "
          "bulging out. Every frame from the pose alone: no simulation, no bake. The native Flesh modifier.",
          "Chat bar §1 (sets up the selected posed meshes; other selected objects become colliders) or F3 > Set Up "
          "Flesh; Properties > Modifiers > Flesh for every setting.",
          "angelo_scene_program, two programs: first collection_link each object that presses in (a chair, a ball) "
          "into a new collection (create true), then modifier_add with type FLESH on the skinned mesh's handle (not "
          "the armature), settings colliders (that collection's name), strength (the whole effect: 0 off, 0.5 "
          "subtle, 1 natural, 2 strong) and collider_influence (how much contacts press in: 0.5 gentle, 1 "
          "natural, 2 deep); joints alone need no colliders. The objects must overlap the body to press in: the flesh "
          "gives way. Other settings: joint_bulge, joint_tighten, contact_bulge, "
          "bulge_radius, softness, use_crease_contact, smooth_iterations.",
          paths=(('Rig', 'Flesh'),),
          menu=("rig_flesh",), doc="flesh", heading="Flesh", requires=("angelo.flesh",),
          suggest="A posed character whose knees, elbows or hips bend, or that sits, leans, grabs or is touched: "
                  "flesh squashing, squishing or pressing against something.",
          examples=({"operation": {"kind": "collection_link", "target": H[:-1] + "2",
                                   "parameters": {"collection": "Body Colliders", "create": True}}},
                    {"operation": {"kind": "modifier_add", "target": H, "parameters": {
                        "type": "FLESH", "settings": {"colliders": "Body Colliders", "strength": 1.0,
                                                      "collider_influence": 1.0}}}})),
    Guide("anim_layers", "Animation layers",
          "Stacks layers on an object's animation (Blender's layered Actions): each layer blends onto the ones below "
          "by its mix mode (OFFSET adds offsets from rest, rotations compose and scale multiplies; REPLACE overrides) "
          "and influence 0-1, and can be muted or soloed. Keys go into the active layer, which the Dope Sheet and "
          "Graph Editor show; merging bakes a layer into the one below without changing how it plays.",
          "Chat bar §1; the Animation Layers panel in the 3D view's sidebar (Animation tab), the Dope Sheet's "
          "(Action tab) and the Graph Editor's (F-Curve tab).",
          "angelo_scene_program with an anim_layer operation on the object's handle: operation ADD (layer = the new "
          "name; mix_mode, influence 0-1; keys [{property, index (-1: list values), frames [{frame, value}]}] in the "
          "layer's own values; cyclic repeats them), SET (layer, name, mix_mode, influence, mute, solo, keys), "
          "ACTIVATE, MOVE (to_index, 0 = bottom), REMOVE, MERGE_DOWN and FLATTEN (frame_range, default the scene's; "
          "step). The receipt lists every layer bottom first; typed keyframe operations work on the active layer.",
          # Neutral by design: no eval task's object, channel, strength or words (break-it M3, 2026-11-27).
          paths=(('Rig', 'Animation Layers'),),
          examples=({"operation": {"kind": "anim_layer", "target": H, "parameters": {
              "operation": "ADD", "layer": "Correction", "influence": 0.85, "keys": [
                  {"property": 'pose.bones["Arm"].rotation_quaternion', "frames": [
                      {"frame": 1, "value": [1, 0, 0, 0]}, {"frame": 30, "value": [0.9962, 0.0872, 0, 0]}]}]}}},),
          menu=("anim_layers",), doc="animation_layers", heading="Animation layers",
          requires=("angelo.anim_layer",),
          suggest="Adding a motion on top of an existing animation (a correction, a secondary motion) that should "
                  "stay editable apart from it, or blending two takes."),
)
