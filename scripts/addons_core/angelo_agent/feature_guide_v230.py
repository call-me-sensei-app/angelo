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
          "Shape Keys (Refit_<Avatar> / Original_Fit) and avatar toggle drivers. Fabric presets control drape.",
          "Chat bar §1 or F3 > Clothing Refit: a non-modal corner card over the 3D view with alignment and fit presets, "
          "weight repainting and rigid-trim toggles, multi-pose clipping scan and repair, and Shape Key / avatar toggle export.",
          "angelo_scene_program operations cloth_refit_avatar, cloth_refit_multilayer, cloth_refit_clipping_fix and "
          "cloth_refit_export_toggle; or interactive operators bpy.ops.angelo.cloth_refit, cloth_refit_multilayer, "
          "cloth_refit_clipping and cloth_refit_export. For an existing mesh, cloth_refit_avatar saves the "
          "fabric_preset. JACKET_LEATHER is a starting point for a leather jacket. Use LEATHER_SOFT for supple "
          "leather, LEATHER_HEAVY for stiff hides and FAUX_LEATHER for leatherette. Only when the person also "
          "wants the surface changed, use material_pbr_preset with preset LEATHER for the appearance. "
          "For silk, choose SATIN_WEAVE by default, SILK_SATIN_88 for lightweight silk satin or "
          "SILK_CHIFFON for sheer silk.",
          paths=(('Rig', 'Clothing Refit'),),
          examples=({"operation": {"kind": "cloth_refit_avatar", "target": H,
                                   "parameters": {"body_object": H[:-1] + "2", "fabric_preset": "JACKET_LEATHER"}}},
                    {"operation": {"kind": "cloth_refit_clipping_fix", "target": H,
                                   "parameters": {"body_object": H[:-1] + "2", "fix_mode": "HYBRID"}}}),
          menu=("cloth_refit",), doc="clothing_refit", heading="Clothing Refit",
          requires=("angelo.cloth_refit_card",),
          suggest="Setting fabric physics on an existing garment, fitting clothing to an avatar, repainting "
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
          "spec saved on the root, optional silhouette_fairing on a layer or lock with max_shift_mm and range_v, "
          "face_view to roll spline_3d toward a camera, prong_widths_mm for split sheet tips, edge_ink_strength, "
          "separate CLI for review sheets and 8-view turntable, tip_density_bias and 3D "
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
    Guide("garment_studio", "Garment Studio (parametric 2D tailored patterns, 3D panel draw, sew & drape, clean quads, trim & shading)",
          "Authors clean game-ready tailored garments directly on any avatar body: drafts 13 parametric all-quad 2D "
          "pattern blocks (oversized/fitted tees, collared shirt, 2-piece hoodie, tailored open blazer, pleated/A-line "
          "skirts, tailored/cargo trousers, dress, scarf, cape, harness straps) with 6 size charts and DXF-AAMA/SVG "
          "import-export, extracts pattern-free procedural body shells, retopologizes 2D flat panels, or draws custom "
          "3D surface panels with live L/R mirroring, simulates cloth, soft bodies and hair on "
          "native Apple Metal GPU / Accelerate AMX / portable C++17 with the bundled 113K learned optimizer, refines "
          "into crisp clean-fold quads with Dynamic Wrinkle & Tension Maps, 1:1 metric + packed UVs, proxy-blended "
          "smooth cel normals and Seam AO, and adds clamped rolled hems, collars, piping, rigid hardware, and outlines.",
          "Chat bar §1 or F3 > Garment Studio: a non-modal corner card over the 3D view with block and fabric pickers, "
          "Draft Pattern and interactive Draw Panel actions, Sew & Drape and Clean Quads & Normals passes, and a "
          "collapsible Trim, Hardware & Shading disclosure.",
          "angelo_scene_program operations garment_pattern_create, garment_sew_drape, garment_quad_finalize, "
          "garment_trim_shade, garment_stylized_folds, garment_pattern_tools, garment_flat_retopo, "
          "garment_procedural_shell, deformable_physics_sim and wrinkle_tension_maps; or interactive operators "
          "bpy.ops.angelo.garment_pattern_create, garment_import_pattern, garment_export_pattern, "
          "garment_extract_patterns, garment_pattern_edit, garment_auto_arrange, garment_measure_ease, garment_diagnose, "
          "garment_live_drape, garment_flat_retopo, garment_procedural_shell, deformable_simulate, deformable_reset, "
          "garment_draw_panel, garment_sketch_folds, garment_sew_drape, garment_quad_finalize, garment_trim_shade, "
          "garment_stylized_folds, wrinkle_tension_maps and wrinkle_export_pack. Select the cut with block and "
          "the drape with fabric_preset when drafting. Sew & Drape reuses the pattern's fabric by default.",
          paths=(('Model', 'Garment Studio'),),
          examples=({"operation": {"kind": "garment_pattern_create", "target": None,
                                   "parameters": {"alias": "blazer", "body_object": H, "block": "TAILORED_BLAZER",
                                                  "fabric_preset": "WOOL_GABARDINE"}}},
                    {"operation": {"kind": "garment_sew_drape", "target": H,
                                   "parameters": {"body_object": H[:-1] + "2", "sim_steps": 26}}}),
          menu=("garment_studio",), doc="garment_studio", heading="Garment Studio",
          requires=("angelo.garment_studio_card",),
          instead_of=("mesh_separate",),
          suggest="The person wants to create tailored 3D clothing, draft 2D garment patterns, flat retopo or "
                  "procedural garment shells, draw cloth panels on an avatar, run deformable physics or soft body / "
                  "cloth simulation on Metal GPU / CPU, bake wrinkle and tension maps, sew and drape pleated "
                  "skirts/jackets/shirts/trousers, or add rolled hems, collars, piping, buttons and stylized fabric "
                  "shading."),
    Guide("character_conform", "Character Conform (3D Head+Body Conform, 2D Turnaround Silhouette Fit, Rig & Shape Key Transfer)",
          "Conforms any clean production-topology character mesh (head, body, or full body) onto an arbitrary-topology "
          "3D target sculpt/scan (MESH_3D), orthographic 2D turnaround silhouettes (SILHOUETTE_2D), or both (HYBRID), "
          "preserving exact vertex order, UV layout, and open eye/lip/neck edge loops. Supports exact UV-space transfer, "
          "interactive 3D landmark correspondence pins, X-symmetry enforcement, local-frame shape-key delta transfer, "
          "automatic armature joint refitting, eyeball/lash/teeth attachment seating, worn-garment cascade refit, and "
          "1-click pre-conform restore or non-destructive shape key output.",
          "Chat bar §1 or F3 > Character Conform: a non-modal corner card over the 3D view with mode and anatomy "
          "region selectors, Conform Character, interactive Pin Landmarks, Restore, Transfer & Attachments toggles, "
          "and Fine-Tuning controls.",
          "angelo_scene_program operation character_conform (CONFORM, INSPECT, DETECT_LANDMARKS; mode MESH_3D | "
          "SILHOUETTE_2D | HYBRID; region AUTO | FULL_BODY | HEAD | BODY; target_mesh, armature, reference_images, "
          "landmark_pairs, match_by_uv, symmetry_x, preserve_loops, rig_fit, transfer_shape_keys, attachments, "
          "cascade_garments, stiffness, iterations, write_as_shape_key); or interactive operators "
          "bpy.ops.angelo.char_conform_run, char_conform_detect_landmarks, char_conform_restore and "
          "char_conform_pin_modal.",
          paths=(('Model', 'Character Conform'),),
          examples=({"operation": {"kind": "character_conform", "target": H,
                                   "parameters": {"operation": "CONFORM", "mode": "MESH_3D",
                                                  "target_mesh": H[:-1] + "2", "region": "AUTO",
                                                  "rig_fit": True, "transfer_shape_keys": True}}},
                    {"operation": {"kind": "character_conform", "target": H,
                                   "parameters": {"operation": "CONFORM", "mode": "SILHOUETTE_2D",
                                                  "region": "FULL_BODY"}}}),
          menu=("char_conform",), doc="char_precision", heading="Character Precision",
          requires=("angelo.char_conform_card",),
          instead_of=("object_align", "shape_key_value"),
          suggest="The person wants to conform or wrap a clean head, body, or full character template mesh onto a "
                  "3D scan/sculpt target or 2D turnaround silhouette while transferring its rig, facial shape keys, "
                  "eyeballs/lashes, and worn clothing."),
    Guide("rig_transfer", "Transfer Rig & Skinning (Target-Preserving Donor Rig, COR Helper Bones & Corrective Shape Keys)",
          "Transfers an existing donor rig's skeleton, COR/volume-preservation helper bones, hand-painted weights, and "
          "corrective shape keys (plus non-scripted native drivers and Pose-Space RBF tables) onto an unrigged target "
          "humanoid mesh while keeping the target mesh's exact topology, UVs, and materials untouched. Supports 5-finger "
          "per-digit alignment, anatomical cross-section joint-pivot centering, 3-factor confidence-masked barycentric "
          "weight transfer with part/digit-isolated harmonic inpainting, interactive viewport joint-pivot nudging with "
          "1-click Refit/Revert, optional worn-garment cascade, and a clean-room built-in Angelo Studio Donor Rig "
          "(52 base bones + 12 COR helpers = 64 bones + 8 analytical volume-preserving correctives) when no external donor is provided.",
          "Chat bar §1 or F3 > Transfer Rig & Skinning: a non-modal corner card over the 3D view with Transfer Rig, "
          "interactive Adjust Joints modal, Apply Refit, Revert, Add Studio Donor, and Transfer/Skinning options.",
          "angelo_scene_program operation rig_transfer (TRANSFER, REFIT_JOINTS, RESTORE, INSPECT, BUILD_STUDIO_DONOR; "
          "donor_mesh, donor_armature, use_studio_donor, joint_overrides, transfer_helpers, transfer_shape_keys, "
          "include_fingers, cross_section_center, symmetry_x, preserve_volume, max_influences, smooth_iters, "
          "driver_policy, reproject_weights, restore_mode, cascade_garments); or interactive operators "
          "bpy.ops.angelo.rig_transfer_run, rig_transfer_refit, rig_transfer_restore, rig_transfer_joints_modal and "
          "rig_transfer_build_studio_donor.",
          paths=(('Rig', 'Transfer Rig & Skinning'),),
          examples=({"operation": {"kind": "rig_transfer", "target": H,
                                   "parameters": {"operation": "TRANSFER", "donor_mesh": H[:-1] + "2",
                                                  "transfer_helpers": True, "transfer_shape_keys": True}}},
                    {"operation": {"kind": "rig_transfer", "target": H,
                                   "parameters": {"operation": "TRANSFER", "use_studio_donor": True,
                                                  "include_fingers": True, "cross_section_center": True}}}),
          menu=("rig_transfer",), doc="char_precision", heading="Character Precision",
          requires=("angelo.rig_transfer_card",),
          suggest="The person wants to transfer a well-authored rig, skin weights, helper/COR bones, and corrective "
                  "shape keys from a donor character (or built-in Studio Donor) onto an unrigged character mesh "
                  "without changing the target mesh's topology or textures, or adjust joint pivots and refit."),
    Guide("char_precision", "Character Precision (Manual Retopo, Set Flow, Smart Extrude, Pose-Space RBF & 5-View Audit)",
          "Precision character modeling toolkit: interactive BVH surface-snapped manual retopology (click dots, quad "
          "fill, loop insert, boundary strip extend, surface-locked relax, L/R mirror), cubic Catmull-Rom Set Flow "
          "edge-loop fitting, manifold push-pull Smart Extrude with automatic wall welding and internal face cleanup, "
          "Pose-Space Radial Basis Function (RBF) corrective Shape Keys baked via exact inverse LBS with 1-click L/R "
          "mirroring, 5-View Reference Board silhouette IoU/gap auditing with 3D IN/OUT markers, and 5-layer stylized "
          "hair collision/outline/solo-explode helpers.",
          "Chat bar §1 or F3 > Character Precision: a non-modal corner card over the 3D view with Manual Retopo, Set "
          "Flow, Smart Extrude, Pose-Space RBF Correctives, and 5-View Reference & Hair Layers controls.",
          "angelo_scene_program operations mesh_set_flow, mesh_smart_extrude, pose_rbf_corrective and ref_board_audit; "
          "or interactive operators bpy.ops.angelo.retopo_surface_draw, retopo_insert_loop, retopo_extend_strip, "
          "mesh_set_flow, mesh_flow_connect, mesh_smart_extrude, pose_rbf_capture, ref_board_audit, "
          "ref_board_load_images, ref_board_audit_sheet and hair_sculpt_polish.",
          paths=(('Model', 'Character Precision'),),
          examples=({"operation": {"kind": "mesh_set_flow", "target": H,
                                   "parameters": {"edge_indices": [0, 1, 2], "strength": 1.0}}},
                    {"operation": {"kind": "ref_board_audit", "target": H,
                                   "parameters": {"views": ["FRONT", "BACK", "LEFT", "RIGHT", "TOP"]}}}),
          menu=("char_precision",), doc="char_precision", heading="Character Precision",
          requires=("angelo.char_precision_card",),
          instead_of=("mesh_subdivide", "mesh_bridge_fill", "shape_key_add"),
          suggest="The person wants manual surface-snapped retopo / retopology, Set Flow loop curvature fitting, "
                  "Smart Extrude push-pull welding, Pose-Space RBF corrective shape keys, or a 5-view silhouette "
                  "reference audit."),
    Guide("takes", "Takes & Render Overrides (Non-Destructive Scene Variations & Batch Render)",
          "Manage non-destructive scene takes in one .blend file: override active camera, world lighting/color, AgX "
          "color management, collection visibility, clay or custom material overrides, frame range, and Cycles/EEVEE "
          "render presets per take, restore Base cleanly without override bleed, and batch-render all marked takes.",
          "Chat bar §1 or F3 > Takes & Overrides: a non-modal corner card over the 3D view with Capture Take, Restore "
          "Base, Add Clay Take, per-take Activate/Mark/Delete buttons, and Batch Render Marked.",
          "angelo_scene_program operation scene_take_manage (CREATE, UPDATE, ACTIVATE, DELETE, LIST, MARK, "
          "CAPTURE_CURRENT, RESTORE_BASE); batch rendering runs only via interactive operator "
          "bpy.ops.angelo.take_batch_render (also bpy.ops.angelo.take_manage).",
          paths=(('Render', 'Takes & Overrides'),),
          examples=({"operation": {"kind": "scene_take_manage", "target": H,
                                   "parameters": {"operation": "CREATE", "take_name": "Clay_Preview",
                                                  "override_material": "CLAY_OVERRIDE", "activate": True}}},),
          menu=("takes",), doc="takes", heading="Takes & Overrides",
          requires=("angelo.takes_card",),
          instead_of=("visibility_set", "scene_studio_setup"),
          suggest="The person wants multiple lighting, camera, visibility, clay, or render-setting variations in one "
                  "scene file, or wants to batch render marked scene takes."),
    Guide("light_mixer", "Light Mixer & Gobos (Interactive Post-Render Light Mixer & Procedural Gobo/IES Projectors)",
          "Split scene lights and World into Cycles Light Groups, adjust per-light EV exposure, RGBA tint, solo, and "
          "mute live over linear multi-pass outputs without re-rendering, bake edits back with Push to Scene Lights, "
          "and attach 8 clean-room procedural shader-node Gobo / IES projection patterns to any light.",
          "Chat bar §1 or F3 > Light Mixer & Gobos: a non-modal corner card over the 3D view with Setup Light Groups, "
          "per-group EV/Solo/Mute controls, Push to Scene Lights, Reset, and a Gobo / IES Projector preset selector.",
          "angelo_scene_program operations light_mixer_adjust and light_gobo_ies; or interactive operators "
          "bpy.ops.angelo.light_mixer_setup, light_mixer_push, and light_gobo_apply.",
          paths=(('Render', 'Light Mixer & Gobos'),),
          examples=({"operation": {"kind": "light_mixer_adjust", "target": H,
                                   "parameters": {"operation": "SETUP_GROUPS", "assign_all_lights": True}}},
                    {"operation": {"kind": "light_gobo_ies", "target": H,
                                   "parameters": {"pattern": "WINDOW_BLINDS", "scale": 2.0}}}),
          menu=("light_mixer",), doc="light_mixer", heading="Light Mixer & Gobos",
          requires=("angelo.light_mixer_card",),
          instead_of=("shader_nodes",),
          suggest="The person wants to rebalance light exposure/color after rendering, solo/mute light groups, push "
                  "light mixer changes back into scene lights, or project procedural Gobo / IES lighting patterns."),
    Guide("animator_pack", "Animator Pack (Zero-Pop Space Switcher, Bone Masks, 3D Motion Trails, Ghosts & 2D Rig Picker)",
          "Tactile character animation toolkit: zero-pop parent/constraint Space Switcher preserving world-space bone "
          "trajectories (< 0.1 mm pop) across frame ranges, non-destructive Action Layer per-bone/collection masks, "
          "editable 3D Motion Trails with direct keyframe knot nudging, 3D onion-skin Mesh Ghosting GPU overlay, and "
          "auto-generated collision-free 2D front-body Rig Picker buttons.",
          "Chat bar §1 or F3 > Animator Pack: a non-modal corner card over the 3D view with Space Switch, Action Layer "
          "Bone Mask presets, 3D Motion Trail & Mesh Ghosting overlay controls, clickable 2D Rig Picker buttons, plus "
          "Live Full-Body Puppet Pose, Live Tactile Hand Feel contour grasping, Viewport Pose Tweener (Breakdown/Push/Relax/"
          "Blend with Overshoot), Plant Feet Between Keys, and Paste Mirrored Pose.",
          "angelo_scene_program operations anim_space_switch, anim_rig_picker_build, tactile_hand_feel, and puppet_body_pose; "
          "or interactive operators bpy.ops.angelo.anim_space_switch, anim_bone_mask, anim_ghost_overlay, "
          "anim_motion_trail_edit, puppet_pose_modal, tactile_hand_feel, pose_tween_slider, "
          "puppet_pose_plant_feet, puppet_pose_fit_ground, and puppet_pose_mirror.",
          paths=(('Rig', 'Animator Pack'),),
          examples=({"operation": {"kind": "anim_space_switch", "target": H,
                                   "parameters": {"bone_name": "Hand.L", "space_type": "WORLD",
                                                  "frame_start": 1, "frame_end": 24}}},
                    {"operation": {"kind": "anim_rig_picker_build", "target": H,
                                   "parameters": {"mask_preset": "ALL"}}},
                    {"operation": {"kind": "tactile_hand_feel", "target": H,
                                   "parameters": {"side": "RIGHT", "mode": "SURFACE_DRAPE"}}},
                    {"operation": {"kind": "puppet_body_pose", "target": H,
                                   "parameters": {"operation": "PASTE_MIRRORED"}}}),
          menu=("animator_pack",), doc="animator_pack", heading="Animator Pack",
          requires=("angelo.animator_pack_card",),
          instead_of=("bone_set", "body_pose", "constraint_add"),
          suggest="The person wants zero-pop space switching, per-bone Action Layer masks, editable 3D motion trails, "
                  "3D mesh ghosting/onion-skinning, a 2D rig picker, full-body puppet posing, tactile hand and finger "
                  "surface draping, pose tween / breakdown / overshoot, plant feet between keys, or mirror pose."),
    Guide("volume_array", "Volume, Array & Metric UV (Volume Builder SDF, Parametric Array, Real-World UV & 2.5D Snap)",
          "Procedural modeling and layout kit: Geometry-Nodes-backed Volume Builder SDF CSG (Union/Difference/"
          "Intersect) with smooth and normal-offset Dilate/Erode, deterministic Parametric Array (Grid, Radial, Spline "
          "along curve, Phyllotaxis golden-angle spiral with seeded jitter), exact 1:1 Real-World Map Size UV island "
          "rescaling, and plane-locked 2.5D Surface Snap.",
          "Chat bar §1 or F3 > Volume, Array & Metric UV: a non-modal corner card over the 3D view with Volume SDF CSG, "
          "Parametric Array presets, Real-World UV buttons, and 2.5D Lock Plane snapping.",
          "angelo_scene_program operations volume_sdf_build, parametric_array_build, and uv_real_world_scale; or "
          "interactive operators bpy.ops.angelo.volume_sdf_build, parametric_array_build, uv_real_world_scale, and "
          "snap_25d.",
          paths=(('Model', 'Volume, Array & Metric UV'),),
          examples=({"operation": {"kind": "volume_sdf_build", "target": H,
                                   "parameters": {"operation": "UNION", "voxel_size": 0.025, "smooth_iters": 2}}},
                    {"operation": {"kind": "parametric_array_build", "target": H,
                                   "parameters": {"mode": "PHYLLOTAXIS", "count": 16, "radius": 1.2}}},
                    {"operation": {"kind": "uv_real_world_scale", "target": H,
                                   "parameters": {"tile_size_m": 1.0, "per_island": True}}}),
          menu=("volume_array",), doc="volume_array", heading="Volume, Array & Metric UV",
          requires=("angelo.volume_array_card",),
          instead_of=("mesh_boolean", "pattern_linear", "pattern_radial", "uv_unwrap"),
          suggest="The person wants SDF/volume CSG boolean smoothing/dilate/erode, Grid/Radial/Spline/Phyllotaxis "
                  "parametric arrays, 1:1 real-world metric UV map scaling, or plane-locked 2.5D snapping."),
    Guide("shelves_migrator", "Custom Shelves & Workflow Guide (JSON Shelves, Radial Pie Menu & Migrator Coach)",
          "Pin favorite safe modeling, rigging, and lookdev tools onto JSON-persisted Custom Shelves and an 8-slot "
          "dynamic Radial Pie Menu (validated against a closed non-grant allowlist with zero arbitrary script "
          "execution), plus an interactive Workflow Migrator Coach mapping standard 3D industry concepts to exact "
          "Angelo menu paths, F3 commands, and Blender 5.3 shortcuts.",
          "Chat bar §1 or F3 > Custom Shelves & Guide: a non-modal corner card over the 3D view with Active Shelf "
          "picker, clickable tool buttons, Open Custom Pie, Reset Starter Shelves, and the Workflow Migrator Coach.",
          "User-managed custom shelves and radial pie menu stored in custom_shelves.json; opened by the person via "
          "bpy.ops.angelo.shelves_migrator_card or bpy.ops.angelo.custom_pie_open.",
          paths=(('Model', 'Custom Shelves & Guide'),),
          menu=("shelves_migrator",), doc="shelves_migrator", heading="Custom Shelves & Guide",
          requires=("angelo.shelves_migrator_card",),
          suggest="The person wants custom tool shelves, a customizable radial pie menu, or wants to find how a "
                  "familiar 3D workflow concept or shortcut maps to Angelo."),
)
