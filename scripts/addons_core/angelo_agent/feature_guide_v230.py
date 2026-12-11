# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The feature guide's v2.3.0 Anime, Hand Grab and Shape Key Toolkit entries (appended to ``feature_guide.GUIDES``):
kept apart so each module stays within the size rule. Model-visible English. No Blender."""

from .feature_guide_types import H, Guide

V230_GUIDES = (
    Guide("anime_toolkit", "Anime & Stylized (cel shaders, character base, eyes, hair, face SDF, garments, outlines, line art)",
          "Full anime and stylized 3D pipeline: builds clean-quad anime character bases (Genshin/Shonen/Shojo/Chibi, "
          "A/T pose with landmarks), layered parallax anime eye kits and mouth interiors, 4-layer zero-clipping anime "
          "hairstyles, bilaterally symmetric Genshin/Star-Rail face shadow SDF shaders, BVH-cleared starter/custom "
          "garment fitting, quantitative character QC checks, plus 2/3-band cel shaders (EEVEE Cel, NPR Light or "
          "Cycles Toon), inverted-hull outlines, ellipsoidal face normals, Grease Pencil v3 Line Art, stylized hair "
          "strands and 3-point anime lighting.",
          "Chat bar §1 or F3 > Anime & Stylized: a non-modal corner card over the 3D view with shader style and band "
          "controls, outline thickness presets, face normal mode, and Line Art, Hair Strand and 3-Point Lighting "
          "actions.",
          "angelo_scene_program operations: anime_character_base, anime_eye_kit, anime_hair_style, "
          "anime_face_sdf_shader, anime_garment_fit, anime_character_check, anime_cel_shader, anime_outline, "
          "anime_face_normals, anime_lineart, anime_hair_strand and anime_lighting; or interactive operators "
          "bpy.ops.angelo.anime_cel_shader, anime_outline, anime_face_normals, anime_lineart, anime_hair_strand and "
          "anime_lighting.",
          paths=(('Create', 'Render', 'Anime & Stylized'),),
          examples=({"operation": {"kind": "anime_cel_shader", "target": H,
                                   "parameters": {"style": "EEVEE_CEL", "bands": 3}}},
                    {"operation": {"kind": "anime_character_base", "target": None,
                                   "parameters": {"style": "GENSHIN_MEDIUM", "body_type": "FEMALE",
                                                  "part": "FULL_BODY", "pose": "A_POSE"}}}),
          menu=("anime_toolkit",), doc="anime_toolkit", heading="Anime & Stylized",
          requires=("angelo.anime_card",),
          suggest="The person wants an anime character, anime eyes/hair/face SDF/garment, cel shading, inverted-hull "
                  "outlines, smooth anime face normals, Line Art or stylized anime lighting."),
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
          "angelo_scene_program operation hand_grab_prop on the armature handle (props [prop handles], side "
          "LEFT|RIGHT|BOTH or hand bone name, mode WRAP|RESOLVE|RELEASE, grip_style AUTO|POWER|PINCH|SURFACE, "
          "clearance, keyframe, frame_start/frame_end/frame_step); or interactive operator "
          "bpy.ops.angelo.hand_grab_prop with the armature active and prop meshes selected.",
          paths=(('Rig', 'Hand Grab'),),
          examples=({"operation": {"kind": "hand_grab_prop", "target": H,
                                   "parameters": {"props": [H[:-1] + "2"], "side": "RIGHT", "mode": "WRAP",
                                                  "grip_style": "AUTO"}}},),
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
          "angelo_scene_program operations shape_key_add, shape_key_value, shape_key_sync (action "
          "LINK|COPY_VALUES|UNLINK, targets, match_mode, categories, overwrite_drivers), shape_key_cleanup "
          "(remove_empty, remove_duplicates, remove_broken_drivers, reset_values) and shape_key_batch (mode "
          "SET_VALUES|ZERO|MUTE|UNMUTE|SOLO|SORT_BY_CATEGORY, values, sync_targets, frame); for JSON preset files, "
          "bpy.ops.angelo.shape_key_preset_save and shape_key_preset_load.",
          paths=(('Rig', 'Shape Key Toolkit'),),
          examples=({"operation": {"kind": "shape_key_sync", "target": H,
                                   "parameters": {"action": "LINK", "targets": [H[:-1] + "2"]}}},
                    {"operation": {"kind": "shape_key_cleanup", "target": H,
                                   "parameters": {"remove_empty": True, "remove_broken_drivers": True}}}),
          menu=("shape_keys",), doc="shape_keys", heading="Shape Key Toolkit",
          requires=("angelo.shape_key_card",),
          suggest="A character or garment mesh needs shape keys synced across meshes, cleaned up, sorted, zeroed or "
                  "saved as reusable presets."),
    Guide("cloth_refit", "Clothing Refit (profile-free garment refit, weight repainting, clipping repair and toggles)",
          "Refits any garment mesh onto any humanoid avatar body without conversion profiles: automatically aligns "
          "proportions and A-pose/T-pose rest differences, relaxes cloth over the body with XPBD physics and BVH "
          "collision clearance (preserving rigid trim islands such as buttons and buckles), repaints smoothed bone "
          "weights with optional 4-bone pruning, sweeps a multi-pose battery to detect and fix movement clipping via "
          "rest-space push, pose-driven corrective Shape Keys or non-destructive body masks, and exports non-destructive "
          "Shape Keys (Refit_<Avatar> / Original_Fit) and avatar toggle drivers.",
          "Chat bar §1 or F3 > Clothing Refit: a non-modal corner card over the 3D view with alignment and fit presets, "
          "weight repainting and rigid-trim toggles, multi-pose clipping scan and repair, and Shape Key / avatar toggle export.",
          "angelo_scene_program operations cloth_refit_avatar, cloth_refit_clipping_fix and cloth_refit_export_toggle; "
          "or interactive operators bpy.ops.angelo.cloth_refit, cloth_refit_clipping and cloth_refit_export.",
          paths=(('Rig', 'Clothing Refit'),),
          examples=({"operation": {"kind": "cloth_refit_avatar", "target": H,
                                   "parameters": {"body_object": H[:-1] + "2", "clearance_mm": 3.5}}},
                    {"operation": {"kind": "cloth_refit_clipping_fix", "target": H,
                                   "parameters": {"body_object": H[:-1] + "2", "fix_mode": "HYBRID"}}}),
          menu=("cloth_refit",), doc="clothing_refit", heading="Clothing Refit",
          requires=("angelo.cloth_refit_card",),
          suggest="Fitting or refitting clothing, jackets, tops or skirts onto a different avatar body, repainting "
                  "garment weights, fixing movement poke-through/clipping, or wiring avatar clothing toggles."),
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
    Guide("stylized_hair", "Stylized Hair (guide curves, 2D profiles, Curve Brush, Trace Guides, Inspect, Pose Lock and highlights)",
          "Authors stylized and anime hair cleanly in 3D: draw hair guide curves with live endpoint welding, outward-safe "
          "multi-mesh BVH clearance (head, ears, lower layers with root exemption & rigid-ring shifts), non-destructive "
          "Live Curve↔Mesh sync (Live/Baked toggle) & Live X-Mirror symmetry, scalp-fitted 3D Trace Guides, bridge 2+ "
          "curves or sweep a single spine into a hair wall (F), extrude tapered thickness (E: 9 built-in 2D shapes + "
          "floating Interactive 2D Profile Canvas Editor with 3-stage Root→Mid→Tip morphing & Copy/Paste), Edit-Mode & "
          "Shape-Key-safe Mesh Brushes (Curve Brush for sweeping hair tips, Shape-Preserving Grab, Tangential Relax, "
          "Offset Surface Snap) with automatic Connected-Island Masking so adjacent strands never tangle, procedural "
          "Extras (Curls, Noise, Twist, Thickness, Mask), Scissors screen-space/wall splitting (K), horizontal NURBS "
          "Loop Disc guides (U), watertight Y-branch split ends (Y) & trunk merging, Crown Parting/Whorl root connectors "
          "(W), Anchor Brush, Average Curve, Optimize Anchors, Edges-to-Curves extraction, Wall Gap Fill, concentric "
          "Layer Shell Drawing Panels, non-destructive Topology/Normals/Layers/UV Flow inspection overlays, Smooth Crown "
          "Normals, Tip-Safe Ink Outlines, Pose Lock LBS unpose, modular quad braids, and EEVEE Next & Cycles HEAD_DOME "
          "angel-ring shaders.",
          "Chat bar §1 or F3 > Stylized Hair: a non-modal corner card over the 3D view (with live 2D Profile thumbnail, "
          "2D Profile Canvas Editor, Sculpt/Brushes & Panels/Crown/Inspect disclosures), or F3 > Draw Stylized Hair Guides "
          "for the unified 5-mode 3D viewport studio (D draw, V curve brush, G anchor/mesh brush, K scissors, U loop disc, "
          "[ ] brush size, I island auto-mask, F bridge, E thicken, B braid, X mirror, M live, Y split end, C curl, "
          "W crown part, P panel snap, L pose lock, 1-4 profile).",
          "angelo_scene_program operations stylized_hair_panel, stylized_hair_wall, stylized_hair_braid, "
          "stylized_hair_highlight and stylized_hair_spec (declarative Spec-Only Mode with 3 user-selectable "
          "construction_method options — ask the user to pick when unspecified: HYBRID_SHEETS recommended default "
          "combining relief-sculpted seamless crown/nape sheets with rounded nu=5 hero clumps, SCULPTED_SHEETS "
          "HoYoverse-style smooth closed multi-tip sheets with clean low-seam UVs ready to hand-paint/texture-paint "
          "over or hit ultra-low mobile budgets, or LAYERED_CLUMPS 100% individual volumetric nu=5 clumps for deep "
          "3D silhouette breakup and per-lock physics; layered parting-valley domes, hairline root anchoring, "
          "persisted spec datablock, full 11-sheet + 8-view turntable review on every build, tip_density_bias and 3D "
          "helical/belly curl shaping, two-stage workflow (Stage A exploded layer alignment -> Stage B mandatory "
          "final turnaround volume & hard_gates.passed Gate-Zero polish pass), and standardized gpt-image-2.5-sunburst "
          "6-layer reference generation with fal Sunburst / Gemini fallback); or interactive operators "
          "bpy.ops.angelo.stylized_hair_draw, stylized_hair_panel, "
          "stylized_hair_bridge, stylized_hair_thicken, stylized_hair_braid, stylized_hair_pose_lock, "
          "stylized_hair_highlight, stylized_hair_live_toggle, stylized_hair_mirror, stylized_hair_scissors, "
          "stylized_hair_branch, stylized_hair_extras, stylized_hair_crown, stylized_hair_brush, "
          "stylized_hair_edges_to_curves, stylized_hair_fill_gap, stylized_hair_mesh_brush, "
          "stylized_hair_profile_editor, stylized_hair_inspect, stylized_hair_crown_normals, stylized_hair_outline, "
          "stylized_hair_trace_view and stylized_hair_fit_depth.",
          paths=(('Model', 'Stylized Hair'),),
          examples=({"operation": {"kind": "stylized_hair_panel", "target": None,
                                   "parameters": {"preset": "FRONT_BANGS", "clearance_mm": 6.0}}},
                    {"operation": {"kind": "stylized_hair_braid", "target": None,
                                   "parameters": {"link_count": 14, "strands": 3, "profile": "OVAL"}}}),
          menu=("stylized_hair",), doc="stylized_hair", heading="Stylized Hair",
          requires=("angelo.stylized_hair_card",),
          suggest="The person wants to sculpt, trace or draw stylized hair cards, hair walls, bangs, braids, Drawing "
                  "Panels, posed hair authoring (Pose Lock), or an anime angel-ring hair highlight shader."),
)
