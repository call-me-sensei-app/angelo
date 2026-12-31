# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's major features as the agent learns them: the ``FEATURES`` family of ``angelo_agent_capabilities``.

A person asks "how do I link Unity?" or "can Angelo render with V-Ray?"; the agent answers from here and, where a
feature can be turned on for them, does it with the tool or action the entry names. Each ``Guide`` says what the
feature does, where the person finds it (the chat bar's + menu first: Angelo's main navigation), how the agent turns
it on or uses it, and which document describes it for people (doc/angelo/features.rst) and as a contract.

A lookup round costs nothing until the agent asks: the tool's description names the family in one clause, and no
instruction text lists features. Where a feature does some action kinds' work as a whole (``Guide.instead_of``), an
ACTIONS lookup naming one of them carries a one-line ``see_also`` to it, so the feature is seen where its work is. Without names the lookup lists every feature in one line each with this computer's
engine facts; with names it returns those entries in full (``engine_link`` with ``angelo_app_feature``'s exact
schema, so turning it on needs no second lookup).

Text here is model-visible and English (never translated). A feature from a branch that has not merged yet lists
the operator a person's click runs in ``requires``; the entry is offered only where that operator is registered, so
the agent never describes a feature this build lacks. ``test_native_feature_guide`` checks that every entry's menu
ids are registered features of the + menu (``chat_destinations.TOP_LEVEL``) and that its documents exist;
``test_native_feature_reach_paths`` that each entry's ``paths`` (held as data, rendered into ``reach`` where it names
them "§1", "§2"...) walk the labels the menu draws, and that ``reach`` leads into the menu only through them (its
docstring lists what it does not check).
No Blender here; ``capabilities_host`` passes what the build has.
"""

import copy

from .feature_guide_types import H, U, Guide  # noqa: F401
from .feature_guide_scene import SCENE_GUIDES
from .feature_guide_v230 import V230_GUIDES
from .feature_guide_v400 import V400_GUIDES

DOCUMENT = "features"   # doc/angelo/features.rst: the people's guide to every entry here.
EXAMPLES_NOTE = ("Ids and handles in examples are placeholders: connection_id and model from angelo_studio_catalog, "
                 "attachment and asset ids from the chat and angelo_studio_list, handles from the observation.")
# The engine link's tools, in its FEATURES entry only where this launch offers them (lookup).
ENGINE_LINK_TOOLS_SENTENCE = (
    "Once it is on: angelo_engine_link_status (read) and angelo_engine_link (deferred): OPEN asks the person on the "
    "engine's own request card to open an asset; PUSH, SAVE and CLOSE (approved) push the live update, save the asset "
    "for re-import and end the link, with each editor's acknowledgement.")

# Coach Mode's 3D viewport reference overlay tool, appended in lookup() whenever this launch offers it.
COACH_GUIDE_TOOL = "angelo_coach_guide"
COACH_GUIDE_SENTENCE = (
    "In Coach Mode, call angelo_coach_guide (deferred, read-only) to draw non-destructive 3D reference overlays in "
    "the 3D Viewport (curves, ribbons, boxes, spheres, points, arrows, rings, highlight_object, studio-card "
    "highlight_control/spotlight_hint, or scalp-fitted hair_preset FRONT_BANGS | SIDE_LOCKS | BACK_LAYER | BRAID_PATH) "
    "with optional HUD progress (steps, current_step, shortcut), action='LIST_LESSONS' / 'LIST_CONTROLS' to inspect "
    "built-in lessons & valid spotlight targets, and action='MEASURE_FIT' (measure_fit) to score manual geometry before advancing.")


GUIDES = (
    Guide("engine_link", "Game engine live link (Godot, Unity, Unreal Engine)",
          "Edit a game engine's models in Angelo: in the engine, Edit in Angelo on a model opens it here; Godot and "
          "Unity show each change live, and saving here updates the model in the engine (Unreal re-imports it; its "
          "live preview needs the Angelo Link Live source plugin). One link serves all three engines.",
          "Chat bar §2 adds the plugin to a project and turns the link on; with the plugin already in the project "
          "and the link off, Chat bar §1. Also File > Export. When an "
          "engine's editor is open, Angelo suggests it once on a card. Then: Godot, enable the plugin in Project "
          "Settings > Plugins; Unreal, enable it in Edit > Plugins and restart; Unity loads it by itself.",
          "angelo_app_feature {feature: ENGINE_LINK, action: ON | OFF | ADD_TO_PROJECT, engine: GODOT | UNITY | "
          "UNREAL (ADD_TO_PROJECT only)}; approved on a card. ADD_TO_PROJECT opens a folder picker the person "
          "answers.",
          paths=(('Share', 'Game engine live link', 'Turn on the live link'),   # §1; the installs: §2.
                 ('Share', 'Game engine live link', ('Add Angelo Link to a Godot project…',
                                                     'Add Angelo Link to a Unity project…',
                                                     'Add Angelo Link to an Unreal Engine project…'))),
          examples=({"tool": "angelo_app_feature", "arguments": {"feature": "ENGINE_LINK", "action": "ON"}},
                    {"tool": "angelo_app_feature", "arguments": {"feature": "ENGINE_LINK", "action": "ADD_TO_PROJECT",
                                                                 "engine": "UNITY"}},
                    {"tool": "angelo_engine_link_status", "arguments": {}},   # Only where offered (lookup).
                    {"tool": "angelo_engine_link", "arguments": {"action": "SAVE"}}),
          menu=("godot_link",), doc="engine_link", heading="Game engine live link (Godot, Unity, Unreal Engine)",
          suggest="The person works for a game engine (Godot, Unity, Unreal), names one, or the request's engines "
                  "note says one runs while the link is off."),
    Guide("game_physics", "Game physics (colliders and bodies for game engines)",
          "Marks what an object is to a game engine: a Static, Rigid (with mass), Kinematic or Trigger body and a "
          "collision shape (box, sphere, capsule, cylinder fitted to the mesh or sized by hand, convex hull or exact "
          "mesh; Collision Only exports a mesh only as its shape). Every glTF export writes it as standard OMI "
          "physics, which Godot 4.4+ imports as RigidBody3D, StaticBody3D, AnimatableBody3D, Area3D and "
          "CollisionShape3D nodes, replacing Godot's -col/-colonly/-rigid name suffixes (still available as the "
          "scene's physics format).",
          "Properties > Physics > Game Physics on the active object, or chat bar §1; the panel lists its findings (a "
          "shape animated inside its body, -colonly on an empty, a Mesh shape that moves, a body without a shape, a "
          "scaled rigid body).",
          "property_set on the object, with the settings path prefix the example shows: body (NONE, STATIC, "
          "RIGID, KINEMATIC, TRIGGER), mass, shape (NONE, BOX, SPHERE, CAPSULE, CYLINDER, CONVEX, TRIMESH), fit "
          "(AUTO fits the shape to the mesh at every export; MANUAL uses size, radius, height (full) and offset in "
          "the object's axes), axis (AUTO longest, X, Y, Z) and collision_only. A shape belongs to the nearest body "
          "at or above its object; keep each shape's object directly below its body or unanimated inside it, "
          "because Godot attaches shapes only to their parent body.",
          paths=(('Share', 'Game engine live link', 'Game physics for the selected object…'),),
          examples=({"operation": {"kind": "property_set", "target": H, "parameters": {"values": {
              "angelo_physics.body": "RIGID", "angelo_physics.mass": 5, "angelo_physics.shape": "BOX"}}}},),
          menu=("godot_link",), doc="game_physics", heading="Game physics for game engines",
          suggest="The person prepares a model for a game engine and mentions collision, colliders, physics, "
                  "triggers or Godot's -col suffixes."),
    Guide("media_studio", "Media Studio (AI images and 3D models, TRELLIS 2 included)",
          "Generates images and 3D models from text or reference pictures (3D: Tripo, Meshy, or TRELLIS 2 through "
          "fal from images), keeps them in the person's Media Studio library, and imports results into the scene.",
          "Chat bar §1 (its 3D tab lists TRELLIS 2 once a fal key is connected: AI Providers > Media generation > "
          "Add, then fal in Provider), or Chat bar §2 (bundled workflow templates and their runs; your own saved "
          "flows: Chat bar §3); the Studio button beside Chat in the top bar.",
          "Deferred angelo_studio_* tools (angelo_agent_capabilities TOOLS with their names). angelo_studio_catalog "
          "names each connection_id/model and its options; angelo_studio_generate takes that pair, a prompt, options "
          "and references (image or model by the model chosen; TRELLIS 2 takes images only, up to four views of one "
          "object); angelo_studio_import_3d brings a finished model into the scene; angelo_studio_import_image only "
          "copies a chat attachment into the Studio library. Paid generation is approved with its price.",
          paths=(('Create', 'Media Studio'), ('Create', 'Workflows'), ('Create', 'Generation Flows')),
          menu=("media_studio", "workflows"), doc="generative_studio",
          suggest="The person wants an asset faster than modelling it, or a 3D model of a picture.",
          heading="Media Studio: AI images and 3D models",
          examples=({"tool": "angelo_studio_catalog", "arguments": {}},
                    {"tool": "angelo_studio_generate", "arguments": {
                        "connection_id": U, "model": "trellis-2", "prompt": "a wooden chair",
                        "references": [{"source": "ATTACHMENT", "id": U}, {"source": "ATTACHMENT", "id": U}]}},
                    {"tool": "angelo_studio_import_3d", "arguments": {"asset_id": U}})),
    Guide("video", "Video generation (fal models, Seedance on BytePlus)",
          "Makes a video clip from a prompt, a still, two frames or a reference video, with fal's video models or "
          "Seedance through the person's BytePlus ModelArk key (about half fal's price), priced per second.",
          "Chat bar §1 (Media Studio's Video tab). A key first: AI Providers > Media generation > Add, then fal, or "
          "BytePlus for Seedance, in Provider; each model picker names its provider and price.",
          "angelo_studio_generate with a video model's connection_id/model from angelo_studio_catalog (the model "
          "decides that it is a video), its duration and audio in options, and frames [first, last] or references; "
          "billed per second and approved with its price. Deferred studio tools.",
          paths=(('Create', 'Video', 'Video'),),
          menu=("video",), doc="generative_studio", heading="Video generation",
          suggest="The person wants motion: a turntable, a shot, an animated idea.",
          examples=({"tool": "angelo_studio_generate", "arguments": {
              "connection_id": U, "model": "seedance-2.0-fast", "prompt": "a slow turntable of the chair",
              "options": {"duration": 5, "audio": False}, "frames": [{"source": "ASSET", "id": U}]}},)),
    Guide("photo_to_3d", "Photo to 3D model",
          "Turns a photo into a 3D model placed in the scene.",
          "Drag a photo from Finder or Explorer onto the 3D view and choose Make a 3D model on the card; or chat bar "
          "§1 (placed at the 3D cursor).",
          "With the photo attached to the chat: angelo_studio_generate with a 3D model and the photo in references "
          "(source ATTACHMENT), then angelo_studio_import_3d; or tell the person to drop it on the 3D view.",
          paths=(('Create', 'Photo to 3D model…'),),
          menu=("photo_to_3d",), doc="photo_drop", heading="Photo to 3D model",
          examples=({"tool": "angelo_studio_generate", "arguments": {
              "connection_id": U, "model": "trellis-2", "prompt": "the object in the photo",
              "references": [{"source": "ATTACHMENT", "id": U}]}},),
          suggest="The person has a photo or concept picture of an object they want in 3D."),
    Guide("render_engine", "Render engine switcher (EEVEE, Cycles Preview / Final, Unreal 5.9)",
          "Chooses the engine F12, Render Animation and render jobs use: EEVEE, Cycles Preview/Final (GPU), "
          "Workbench, or Angelo's built-in Unreal 5.9 (ANGELO_UNREAL) RenderEngine driving a local UE 5.9 worker.",
          "Director's top bar engine button; chat bar §1; Render > Render Engine.",
          "angelo_scene_program property_set on the scene handle (scene_settings.handle) with render.engine "
          "(BLENDER_EEVEE, CYCLES, ANGELO_UNREAL); Cycles samples and device in the same values. "
          "angelo_scene_settings reads it and lists available_engines (including Unreal 5.9 readiness).",
          paths=(('Create', 'Render Engine'),),
          menu=("render_engine",), doc="render_engines", heading="Render engines and AI render",
          examples=({"operation": {"kind": "property_set", "target": H, "parameters": {
              "values": {"render.engine": "CYCLES", "cycles.samples": 128}}}},),
          suggest="A render looks noisy or slow, or the person wants a final-quality picture."),
    Guide("installed_engines", "Installed render engines (V-Ray and other add-on engines)",
          "Lists render engine add-ons installed in Blender (V-Ray and others) in the switcher and sets them up in "
          "Angelo, including the vendor's sign-in.",
          "Director's engine button; chat bar §1; Render > Render Engine. An installed engine not on yet says so; "
          "choose it to set it up.",
          "angelo_scene_settings lists installed_engines; set one with property_set render.engine once it is set "
          "up (Auto asks first). Setting one up is the person's click in the switcher.",
          paths=(('Create', 'Render Engine'),),
          menu=("render_engine",), doc="render_engines", heading="Render engines and AI render", requires=("angelo.render_engine_setup",)),
    Guide("ai_render", "AI render",
          "Restyles the scene camera's view into a finished picture with a Generation Flow, priced in one click.",
          "Chat bar §1; Render > AI Render…; the engine button's menu.",
          "Tell the person where it is; its run is the person's priced click.",
          paths=(('Create', 'Render', 'AI Render'),),
          menu=("ai_render",), doc="render_engines", heading="Render engines and AI render"),
    Guide("camera_to_video", "Camera to video",
          "Makes a video from the scene camera: Make Video from This Shot (AI video from rendered frames) and Video "
          "from This Camera Move; renders can also write MP4.",
          "Chat bar §1; the Render menu; View > Cameras.",
          "angelo_job_start RENDER_ANIMATION with format MP4 for a rendered video; angelo_studio_generate with frames "
          "for an AI video from the shot.",
          paths=(('Create', 'Video', ('Make Video from This Shot', 'Video from This Camera Move')),),
          examples=({"tool": "angelo_job_start", "arguments": {"kind": "RENDER_ANIMATION", "output": "renders/shot",
                                                               "format": "MP4"}},),
          menu=("shot_to_video", "shot_motion"), doc="long_jobs", heading="Camera to video", requires=("angelo.shot_to_video",)),
    Guide("library", "Angelo Library",
          "Ready-made models, materials and HDRIs to search and add to the scene.",
          "The search pill at the top centre of the 3D view in Object Mode; chat bar §1; Browse Library Materials / "
          "HDRIs in the Material and World properties.",
          "angelo_library_search, then angelo_library_import (deferred: angelo_agent_capabilities TOOLS).",
          paths=(('Create', 'Angelo Library'),),
          examples=({"tool": "angelo_library_search", "arguments": {"query": "chair", "limit": 20}},
                    {"tool": "angelo_library_import", "arguments": {"item_id": "tl-chair-01"}}),
          menu=("library",), doc="library", heading="Angelo Library", requires=("angelo.library_open",),
          suggest="Before building or generating a common prop, material or sky from scratch."),
    Guide("download", "Files from the web",
          "Brings one file from an https link (a texture, model, HDRI, image or sound) into the project's "
          "assets/downloads folder (an unsaved file's own temporary folder until it is saved) after the person approves it on a card; its type is checked from its bytes and it "
          "is never opened, run or imported by the download.",
          "Ask in the chat with the link; a card names the website, the size limit and the folder. Free ready-made "
          "assets: chat bar §1.",
          "angelo_download (deferred; a card in Ask and in Auto), then import the returned path. Agent scripts have "
          "no network: never fetch a URL in a script (urllib, requests, sockets); it fails.",
          paths=(('Create', 'Angelo Library'),),
          examples=({"tool": "angelo_download", "arguments": {"url": "https://example.com/textures/brick_4k.png",
                                                               "kind": "texture", "name": "Brick wall"}},),
          menu=("library",), doc="downloads", heading="Files from the web",
          suggest="The person gives a link to a file, or a script would otherwise download something."),
    Guide("markup", "Mark up a picture",
          "The person draws on a picture (pen, closed lasso region, arrows, ellipses, rectangles, text) or circles a "
          "target area directly in the 3D view, pins numbered comments on points or regions, then sends it with "
          "instructions. The same viewer crops or scales it, as a new picture.",
          "Click a picture in the chat's message box, chat bar §1 (the newest picture, or the 3D view as it is "
          "now), or chat bar §2 to circle a target area directly in the 3D view.",
          "angelo_app_feature {feature: MARKUP, action: OPEN, reference_id?} opens the viewer for the person on a "
          "picture of this chat (its reference_id) or, without one, on the 3D view as it is now, after its card; "
          "the person draws and sends, the agent never draws. A marked-up picture arrives as two images, marked then "
          "original, and a block headed 'Pictures the person marked up for you' whose comment numbers are the numbers "
          "on the pins, lasso marks give closed target-region polygons (and target_region_3d when lassoed from the "
          "3D view), and positions are in the original's pixels.",
          paths=(('Mark up a picture…',), ('Inspect', 'Lasso Target Area')),
          examples=({"tool": "angelo_app_feature", "arguments": {"feature": "MARKUP", "action": "OPEN"}},
                    {"tool": "angelo_app_feature", "arguments": {"feature": "MARKUP", "action": "OPEN",
                                                                 "reference_id": U}}),
          menu=("markup", "lasso_target"), doc="attachment_markup", heading="Mark up a picture",
          requires=("angelo.markup_picture", "angelo.lasso_target_select"),
          suggest="Words alone leave it unclear which part of a picture or the 3D view the person means."),
    *SCENE_GUIDES,   # Scene, modelling, UV and rigging tools (feature_guide_scene.py), in this place of the order.
    *V230_GUIDES,    # v2.3.0 Anime, Hand Grab and Shape Key Toolkit cards (feature_guide_v230.py).
    *V400_GUIDES,    # v4.0.0 Unreal 5.9 RenderEngine guide (feature_guide_v400.py).
    Guide("openpbr_fx", "OpenPBR, MaterialX & POM (surface presets, .mtlx I/O & parallax relief)",
          "Physically-based OpenPBR Surface presets (skin, metals, gemstones, porcelain), MaterialX .mtlx import/export, and ray-marched Parallax Occlusion Mapping.",
          "Chat bar §1, View > Angelo, or F3 > OpenPBR, MaterialX & POM: corner card with preset swatches, roughness/coat/POM sliders, and .mtlx export.",
          "angelo_scene_program operations openpbr_material, materialx_io, and parallax_occlusion_map; or bpy.ops.angelo.openpbr_card.",
          paths=(('Render', 'OpenPBR, MaterialX & POM'),), examples=({"operation": {"kind": "openpbr_material", "target": H, "parameters": {"operation": "APPLY_PRESET", "preset": "GLAZED_PORCELAIN"}}},),
          menu=("openpbr_fx",), doc="render_engines", heading="Render engines and AI render", requires=("angelo.openpbr_card",),
          suggest="The person wants OpenPBR surface presets, MaterialX .mtlx exchange, or ray-marched parallax occlusion relief."),
    Guide("blockout_video", "Blockout Video Guides (multi-pass clay, depth, normal & edge reference)",
          "Exports synchronized Clay, Color-ID, Linear Depth, Camera Normal, and Crisp Edge video guides and H.264 MP4s for downstream video generation.",
          "Chat bar §1, View > Angelo, or F3 > Blockout Video Guides: corner card with pass toggles, camera move, resolution/FPS, and output folder.",
          "angelo_scene_program operation blockout_video_render; or bpy.ops.angelo.blockout_video_card and bpy.ops.angelo.blockout_video_render.",
          paths=(('Render', 'Blockout Video Guides'),), examples=({"operation": {"kind": "blockout_video_render", "target": H, "parameters": {"preset": "VIDEO_GEN_5PASS", "camera_move": "TURNTABLE"}}},),
          menu=("blockout_video",), doc="long_jobs", heading="Camera to video", requires=("angelo.blockout_video_card",),
          suggest="The person wants synchronized depth, normal, edge, clay, or color-ID blockout reference videos."),
    Guide("mograph_fields", "Fields & Motion Graphics (cloners, effectors, falloff fields, Voronoi & 3D text)",
          "Stackable 3D falloff fields, Grid/Radial/Linear/Honeycomb/Packing Cloners with Effectors, Voronoi fracture, path tracers, and 3D Motion Text.",
          "Chat bar §1, View > Angelo, or F3 > Fields & Motion Graphics: corner card with cloner/effector/field pickers, count/radius sliders, and editable 3D text.",
          "angelo_scene_program operations mograph_field_stack, mograph_cloner_effector, voronoi_fracture, mograph_tracer, motion_text_3d, and audio_spectrum_ops (WAV/MP3/OGG/FLAC FFT spectrum, beat/BPM & F-Curve bake); or bpy.ops.angelo.mograph_fields_card.",
          paths=(('Model', 'Fields & Motion Graphics'),), examples=({"operation": {"kind": "mograph_cloner_effector", "target": H, "parameters": {"mode": "GRID", "count_x": 3, "count_y": 3}}},),
          menu=("mograph_fields",), doc="volume_array", heading="Volume, Array & Metric UV", requires=("angelo.mograph_fields_card",),
          suggest="The person wants Cinema-style fields, cloners, effectors, motion path tracers, Voronoi splits, or 3D motion text."),
    Guide("pro_scene", "Scene Groups, Primitives & Splines (pivot groups, live primitives, poly stack & splines)",
          "Transformable pivot groups, live parametric primitives (gear, stairs, capsule), instanced modifier syncing, procedural quad chamfer/weighted normals, and 2D spline tools.",
          "Chat bar §1, View > Angelo, or F3 > Scene Groups, Primitives & Splines: corner card with primitive/poly/spline controls and group editing.",
          "angelo_scene_program operations scene_group_object, live_primitive_update, instanced_modifier_sync, multi_object_property_edit, spline_pro_ops, edit_poly_stack, modular_rail_sweep, frustum_scatter, dcc_parity_tools (Preserve UVs, Soft Heatmap, Basepoint Snap, Live Boolean Cutters, Modifier Move/Isolate, Shader Node Preview), roads_facades_ops (RMF roads/intersections, grading & RailClone modular facades), and crowd_studio_ops (10K-agent GN crowds, 10 formations, Road Sidewalks, GPU RVO2, Teams & VAT export); or bpy.ops.angelo.pro_scene_card.",
          paths=(('Model', 'Scene Groups, Primitives & Splines'),), examples=({"operation": {"kind": "live_primitive_update", "target": H, "parameters": {"primitive_type": "GEAR", "size": 1.2}}},),
          menu=("pro_scene",), doc="native_coverage", heading="Volume, Array & Metric UV", requires=("angelo.pro_scene_card",),
          suggest="The person wants pivot groups, live parametric primitives, synced modifiers, quad chamfer/weighted normals, or spline sweeps/offsets."),
    Guide("skin_voxel", "Geodesic Skinning, Twist Ramp & Correctives (voxel binding, weight layers, limb twist & corrective bones)",
          "Solid geodesic voxel skin binding without cross-limb bleed, non-destructive skin weight layers with X-mirror, coil-spring limb twist-bone splitting/adoption with anisotropic edge-loop weight ramps, automated game-ready corrective bones (glutes, hips/crotch, elbows, knees, shoulders, wrists), and background timeline playback caching.",
          "Chat bar §1, View > Angelo, or F3 > Geodesic Skinning & Playback: corner card with Bind & Cache and Twist & Correctives tabs.",
          "angelo_scene_program operations skin_voxel_bind, skin_weight_layer, playback_cache_manage, and twist_corrective_ops (INSPECT, DIAGNOSE, PLAN, BUILD_TWIST, ADOPT_TWIST, SMOOTH_RAMP, BUILD_CORRECTIVES, VALIDATE_DEFORM, BAKE, REMOVE); or bpy.ops.angelo.skin_voxel_card.",
          paths=(('Rig', 'Geodesic Skinning & Playback'),), examples=({"operation": {"kind": "skin_voxel_bind", "target": H, "parameters": {"armature": H[:-1] + "2", "voxel_resolution": 24}}},),
          menu=("skin_voxel",), doc="rigging", heading="Rigging: Rig from Markers, retarget, game rigs and IK", requires=("angelo.skin_voxel_card",),
          suggest="The person wants clean geodesic voxel skinning, layered skin weights, forearm/limb twist weight ramping, game-ready corrective bones, or background timeline caching."),
    Guide("v27_physics", "Multi-Physics, Fracture & World (cloth/hair/rigid, MLS-MPM, fracture, erosion & sculpt layers)",
          "Coupled cloth/hair/rigid/soft-body simulation with tearing, MLS-MPM snow/sand/mud continuum physics, material-aware fracture, hydraulic terrain erosion, crowds, and sculpt layers.",
          "Chat bar §1, View > Angelo, or F3 > Multi-Physics, Fracture & World: corner card with fracture/MPM/cloth selectors, frame/substep/shard sliders, and terrain/sculpt tools.",
          "angelo_scene_program operations multiphysics_coupled_sim, material_fracture_sim, mpm_continuum_sim, terrain_erosion_sim, crowd_navmesh_sim (legacy cones; prefer crowd_studio_ops for production instanced crowds), and sculpt_layer_ops; or bpy.ops.angelo.v27_physics_card.",
          paths=(('Model', 'Multi-Physics, Fracture & World'),), examples=({"operation": {"kind": "material_fracture_sim", "target": H, "parameters": {"material_type": "CONCRETE_RUBBLE", "shard_count": 12}}},),
          menu=("v27_physics",), doc="game_physics", heading="Game physics for game engines", requires=("angelo.v27_physics_card",),
          suggest="The person wants coupled multi-physics, tearing cloth, wood/glass/concrete fracture, MLS-MPM snow/sand, terrain erosion, crowds, or sculpt layers."),
    Guide("v27_char", "Creature Rig, Groom, Hair Sim, Flesh & Time Editor (neural deformer, strand hair collision, creature rigs & clips)",
          "Non-humanoid creature auto-rigging and locomotion, hair/fur/feather grooming, mesh-to-hair strand/card conversion, Blender 5.3 XPBD strand hair dynamics & finger/mesh collision, local neural deformers, dynamic flesh inertia, and clip Time Editor root-motion stitching.",
          "Chat bar §1, View > Angelo, or F3 > Creature Rig, Groom, Flesh & Time: corner card with creature/groom/tissue controls, Hair Sim tab (Silk/Natural/Coarse/Styled presets, colliders, Hand-Sweep Test), ONNX export, and Time Editor clip stitching.",
          "angelo_scene_program operations creature_rig_locomotion, groom_stack_ops, mesh_to_hair_groom, hair_dynamics_sim, neural_deformer_ops, flesh_dynamic_sim, and time_editor_clips; or bpy.ops.angelo.v27_char_card.",
          paths=(('Rig', 'Creature Rig, Groom, Flesh & Time'),), examples=({"operation": {"kind": "creature_rig_locomotion", "target": H, "parameters": {"creature_type": "QUADRUPED", "leg_count": 4}}},),
          menu=("v27_char",), doc="flesh", heading="Flesh", requires=("angelo.v27_char_card",),
          suggest="The person wants strand hair dynamics/collision with hands or body, quadruped/winged/serpentine creature rigs, mesh-to-hair groom conversion, neural deformers, dynamic tissue inertia, or root-motion clip stitching."),
    Guide("v30_fluids", "Fluids, Particles & Expressions (Sparse GPU APIC liquids, bubbles, BFECC steam, smoke/fire & math)",
          "Sparse 8x8x8-tiled GPU APIC liquids (up to 5M particles, Metal/CUDA/HIP + parallel CPU, animated .usdc), 3-part Fresnel surface bubbles, BFECC/MacCormack OpenVDB steam & smoke/fire, PBF liquids, field-driven particles, and Geometry Nodes math expressions.",
          "Chat bar §1, View > Angelo, or F3 > Fluids, Particles & Expressions: corner card with Liquid/Smoke & Fire/Particles/Math sub-modes, calibrated Draft..Hero quality tiers, vessel picker, and transactional Cache tab.",
          "angelo_scene_program operations fluid_liquid_sim, fluid_whitewater_sim, fluid_vdb_sequence, fluid_smoke_fire_sim, field_particle_sim, geonodes_math_expr, and sim_cache_manage; or bpy.ops.angelo.v30_fluids_card.",
          paths=(('Model', 'Fluids, Particles & Expressions'),), examples=({"operation": {"kind": "fluid_liquid_sim", "target": H, "parameters": {"preset": "ESPRESSO_POUR", "quality_tier": "PREVIEW", "cache_sequence": True, "alias": "cup"}}},),
          menu=("v30_fluids",), doc="features", heading="Sparse-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam", requires=("angelo.v30_fluids_card",),
          suggest="The person wants 3D liquid pours (espresso, water, honey, milk, champagne), surface bubbles, rising steam, smoke/fire OpenVDB volumes, field-driven particles, or math expression Geometry Nodes."),
    Guide("v30_pipeline", "Pipeline, USD & Deep EXR (OpenUSD stage, batch flows, wedges, proxies & Deep EXR)",
          "Live non-destructive OpenUSD stage syncing, batch pipeline flows, parameter wedging DAGs, .angelo-asset packaging, heavy-scene proxies, sparse undo, and Deep EXR compositor exchange.",
          "Chat bar §1, View > Angelo, or F3 > Pipeline, USD & Deep EXR: corner card with proxy threshold, Deep EXR slices/range, output folder, USD sync, and sparse undo controls.",
          "angelo_scene_program operations usd_stage_edit, batch_pipeline_flow, heavy_scene_perf, deep_exr_exchange, wedge_dependency_graph, digital_asset_package, scene_checkpoint, scene_verify_snapshot, gsplat_studio_ops (3DGS SOR floater cleanup, camera lasso crop, AgX SH0 calibration & shadow catcher), and vfx_shot_ops (VFX_PIPE tab: OCIO/ACES audit & fix, Log plate ingest/CDL/Macbeth 24, 2.5D feathered projection, median clean-plate, 3DGS set extension); or bpy.ops.angelo.v30_pipeline_card.",
          paths=(('Render', 'Pipeline, USD & Deep EXR'),), examples=({"operation": {"kind": "heavy_scene_perf", "target": H, "parameters": {"operation": "PROXY_OPTIMIZE", "poly_threshold": 5000}}},),
          menu=("v30_pipeline",), doc="engine_export", heading="Engine export and the native FBX import", requires=("angelo.v30_pipeline_card",),
          suggest="The person wants OpenUSD stages, batch asset processing, heavy-scene proxies, sparse undo, or Deep EXR compositor exports."),
    Guide("game_dev", "Game Dev Studio (cage PBR bake, UV/trim sheets, LODs, collision hulls, preflight & live engine link)",
          "Dedicated game-asset toolkit: inflated-cage PBR map baking, lightmap UV2/texel density/trim-sheet/ORM tools, LOD chains and octahedral impostors, convex collision hulls, pre-export asset checks, and live Unity/Unreal/Godot procedural asset link.",
          "F3 > Game Dev Studio, View > Angelo, Studio Command Palette, or alongside pipeline tools at chat bar §1.",
          "angelo_scene_program operations game_cage_bake, game_uv_kit, game_lod_impostor, game_collision_hulls, game_preflight_export, engine_asset_link, vat_livelink_ops, game_ready_pipeline (SH albedo delighting, safe cage bake & Unreal/Unity/Godot ORM/MaskMap pack), bake_skew_cage_ops (Marmoset-grade paintable skew & offset cage), and shader_translate_ops (UE5/Unity/Godot/Three.js shader translator & fallback baking); or bpy.ops.angelo.game_dev_card.",
          paths=(('Inspect', 'Game Dev Studio'),), examples=({"operation": {"kind": "game_cage_bake", "target": H, "parameters": {"cage_offset_m": 0.05, "resolution": 256}}},),
          menu=("game_dev",), doc="engine_export", heading="Engine export and the native FBX import", requires=("angelo.game_dev_card",),
          suggest="The person prepares game assets needing cage bakes, LOD chains, impostors, collision hulls, lightmap UV2/trim sheets, preflight checks, or live engine link sync."),
    Guide("arch_cad", "CAD & Architecture Studio (STEP/IGES/DXF/3DM import, BIM, IFC 4.3, section cuts, 2D plans & NOAA sun)",
          "Dedicated CAD & OpenBIM studio: STEP/IGES/DXF/DWG/3DM import with live dimensions, Geometry Nodes attribute heatmap/vector inspection, parametric walls/slabs/roofs/openings/stairs, IFC 4.3 I/O, live 3D section cut with poche, 2D vector drawings, and NOAA solar/daylight heatmaps.",
          "F3 > CAD & Architecture Studio, View > Angelo, Studio Command Palette, or alongside scene modeling tools at chat bar §1.",
          "angelo_scene_program operations cad_import_ops, attribute_visualizer, arch_bim_build, arch_ifc_io, arch_2d_drawing, arch_sun_study, arch_site_context, arch_interior_suite, print_prep_ops, product_viz_ops, cad_sketcher_ops, and lidar_scan_ops (3MF/Maker Kit/Gridfinity, FEFCO dielines/exploded views, 2D parametric CAD sketcher & feature tree, georeferenced .LAS/.XYZ/.PTS + .E57 inspect LiDAR & Scan-to-BIM); or bpy.ops.angelo.arch_cad_card.",
          paths=(('Model', 'CAD & Architecture Studio'),), examples=({"operation": {"kind": "arch_bim_build", "target": H, "parameters": {"element_type": "WALL", "element_name": "NorthWall", "height_m": 3.0}}},),
          menu=("arch_cad",), doc="native_coverage", heading="Volume, Array & Metric UV", requires=("angelo.arch_cad_card",),
          suggest="The person imports CAD files (STEP/IGES/DXF/DWG/3DM), inspects Geometry Nodes attributes, builds BIM architecture, exchanges IFC, cuts 3D sections, exports 2D plans, or runs sun/daylight studies."),
    Guide("places", "Project Folder Controls / Places (project folders, export destinations & working directories)",
          "Manage project working folders, export directories, and attached reference/context folders so every Angelo export saves cleanly to the project workspace instead of temp paths.",
          "F3 > Project Folder Controls, View > Angelo, Studio Command Palette, choose a save folder at chat bar §2, or attach folders at chat bar §1.",
          "angelo_context_folder (read/list/search) and angelo_context_folder_write (working folder notes); opened interactively via bpy.ops.angelo.places_card.",
          paths=(('Folder as context…',), ('Inspect', 'Project save folder…')), examples=({"tool": "angelo_context_folder", "arguments": {"action": "LIST"}},),
          menu=("context_folder", "project_folder"), doc="agent_chat", heading="Folder as context", requires=("angelo.places_card",),
          suggest="The person wants to configure project folders, export locations, or inspect attached workspace places."),
    Guide("web_export", "Web export and live browser preview",
          "A web-ready .glb for Three.js with its size budget, and a browser preview that updates after every "
          "change.",
          "Chat bar §1; File > Export.",
          "angelo_web_check, angelo_web_export, angelo_web_preview (deferred).",
          paths=(('Share', ('Web export', 'Live browser preview')),),
          examples=({"tool": "angelo_web_check", "arguments": {}},),
          menu=("web_export", "web_preview"), doc="web_export", heading="Web export and live browser preview"),
    Guide("rules", "Rules: standing instructions",
          "Instructions the person writes once and Angelo follows in every request: for this project (kept in the "
          "file) or for all projects (kept on this computer). A file's rules from someone else wait for the person's "
          "review.",
          "Chat bar §1 (footer): This project, All projects, and Scripts (scripts always run in this project, with "
          "Remove).",
          "None: rules are only ever the person's own words; the agent never writes or changes them. Suggest Rules… "
          "when the person repeats the same instruction across requests.",
          paths=(('Rules…',),),
          menu=("rules",), doc="agent_chat", requires=("angelo.chat_rules",), heading="Rules",
          suggest="The person states the same convention again (naming, units, a polycount budget, a style)."),
    Guide("context_folder", "Folder as context",
          "Lets Angelo use up to five folders of the person's (a game project, references) in one chat, never seeing "
          "their paths: it reads them all, and writes text files (notes, checklists, plans) only in the working "
          "folder; it never deletes, moves or renames, and asks before changing a file that was already there.",
          "Chat bar §1 (footer); a card per folder names it and its role, with Make working folder and Remove. The "
          "first folder attached is the working folder.",
          "angelo_context_folder {action: LIST | READ | SEARCH | VIEW, folder, path, query} and "
          "angelo_context_folder_write {action: CREATE | UPDATE, path, content} (both deferred), only in a chat whose "
          "person attached folders (the observation's context_folders names each, with its role); "
          "angelo_attachment_file {folder, path} brings a picture or model from one into the scene. "
          "Only the person attaches a folder; with none attached, point them to this menu row.",
          paths=(('Folder as context…',),),
          examples=({"tool": "angelo_context_folder", "arguments": {"action": "LIST"}},
                    {"tool": "angelo_context_folder", "arguments": {"action": "SEARCH", "query": "player"}}),
          menu=("context_folder",), doc="agent_chat", requires=("angelo.context_folder",), heading="Folder as context",
          suggest="The person mentions files on their computer (a game project, a folder of references)."),
    Guide("attach", "Attach a picture or file",
          "Gives the agent a picture, text, a PDF or a 3D model to work from: pictures reach the model with the "
          "message; any attached file can be brought into the scene (a reference picture, a texture, a camera "
          "background, an import).",
          "Chat bar §1; or drop files on the chat.",
          "The turn lists each attachment's reference id. angelo_read_reference reads a file's text; "
          "angelo_attachment_file {reference} (deferred) brings a picture in as image (packed in bpy.data.images) or a "
          "model as objects, by name, never a file path (agent scripts can't open the chat's own copy).",
          paths=(('Image or file…',),),
          examples=({"tool": "angelo_attachment_file", "arguments": {"reference": U}},),
          menu=("attach",), doc="agent_chat", heading="Attach a picture or file",
          suggest="The person wants an attached picture or model in the scene, or asks whether the agent saw it."),
    Guide("generation_flows", "Generation Flows",
          "Node-tree workflows that chain generation steps (image, 3D, upscaling...) and run with one approval.",
          "Chat bar §1 starts an empty flow; a template or one of your saved flows, listed beside New Flow on the "
          "same page, opens that one instead.",
          "The angelo_flow_* tools (deferred: angelo_agent_capabilities TOOLS).",
          paths=(('Create', 'Generation Flows', 'New Flow'),),
          menu=("flows",), doc="generation_flows", heading="Generation Flows"),
    Guide("goal", "Goal: keep going until it's done",
          "Angelo holds a goal across turns: after each turn it measures it (an outline match against an attached "
          "picture from one camera, scene checks, or the agent's own judgment) and continues the chat with the "
          "result until it passes, stops making progress or its working-time or spend budget runs out.",
          "Chat bar §1 (beside Image or file…): a goal chip in the composer, started by the message it goes with; a "
          "click on the chip opens its card (threshold, budget, rounds), and its close glyph is Stop goal.",
          "When the person asks for work to continue until a condition holds, angelo_goal (deferred) holds the goal "
          "and states how it is measured.",
          paths=(('Goal',),),
          menu=("goal",), doc="goal_mode", heading="Goal mode",
          examples=({"tool": "angelo_goal", "arguments": {"action": "SET", "objective": "Keep refining the model "
                                                          "until its outline matches the attached picture"}},
                    {"tool": "angelo_goal", "arguments": {"action": "STOP", "reason": "NEEDS_INPUT",
                                                          "message": "Which of the two styles in the brief comes first?"}})),
    Guide("plan", "Plan first: research and compare approaches before building",
          "The chat becomes read only and plans: the agent researches (the web, the scene, views), asks what it "
          "needs, and ends with a plan card of up to three approaches, each with steps, risks and an estimate, its "
          "recommendation and open questions. This chat's agent changes nothing until the person presses Go with this on "
          "an approach, which switches the chat to the approval setting the card shows and sends that approach.",
          "Chat bar §1 (beside Image or file… and Goal); or the person says they want to plan first. Edit on an "
          "approach copies it into the message box to change before Go; the Planning chip's close stops planning.",
          "When the person asks to plan, research or discuss approaches before building, angelo_plan (deferred) "
          "START makes the chat read only; PROPOSE ends the planning turn with the plan the person chooses from.",
          paths=(('Plan first',),),
          menu=("plan",), doc="plan_mode", heading="Plan mode",
          examples=({"tool": "angelo_plan", "arguments": {"action": "START"}},
                    {"tool": "angelo_plan", "arguments": {
                        "action": "PROPOSE", "summary": "Two ways to make the shelf, by how often it will change.",
                        "approaches": [{"title": "One mesh with modifiers", "steps": ["Model one board",
                                                                                   "Array and bevel it"],
                                        "risks": ["Harder to move single boards"], "estimate": "a few minutes"},
                                       {"title": "Separate boards", "steps": ["Make each board its own object"],
                                        "estimate": "about ten minutes"}],
                        "recommended": 0, "questions": ["Will it be exported to a game engine?"]}})),
    Guide("learn", "Learn: Watch & Learn cards and Step-by-Step Guided Coach Mode",
          "Two ways to learn 3D work manually in Angelo (off by default). Watch & Learn shows live how-to cards under "
          "completed typed steps with the command, the person's own keymap shortcuts, menu trails (and Angelo UI card "
          "paths for Angelo-native tools), target object names, selection rules, exact setting values and mode/F9 "
          "hints. Step-by-Step Guided Coach Mode turns the chat read-only, reveals Manual controls out of Director "
          "Mode, guides one manual step at a time with optional non-destructive 3D Reference Trace Overlays in the "
          "3D Viewport, and inspects the person's manual edits before advancing.",
          "Chat bar §1, or F3 > Learn, to switch between Off, Guide me step-by-step (Coach), and Teach as you work "
          "(Watch & Learn cards).",
          "Watch & Learn cards are built automatically from angelo_scene_program, angelo_apply_recipe, and accepted "
          "previews using the running app's live RNA, keymap, and interface language. In Coach Mode the turn context "
          "signals coaching and keeps the scene read-only so you guide one manual step at a time, draw 3D reference "
          "shapes when spatial tracing helps, and verify each edit before moving on.",
          paths=(('Learn',),),
          menu=("learn",), doc="learn_mode", heading="Learn: how to do it yourself", requires=("angelo.learn",),
          suggest="When the person asks to learn how to do a 3D task manually step-by-step, trace a 3D guide, or see "
                  "how to reproduce something Angelo did by hand."),
    Guide("base_meshes", "Base meshes and hands",
          "Start from one of Angelo's base meshes, or have the agent start from a rig's hands with Angelo's hand "
          "tools.",
          "Chat bar §1 (pick one; it is added when the message is sent); for hands, chat bar §2.",
          "Chosen by the person in the menu; the request then carries what was added (hands: the inspection). "
          "The hand tools are angelo_rig_hand_* (deferred).",
          paths=(('Start from', 'Base meshes'), ('Rig', 'Work on hands')),
          menu=("base_mesh", "hands"), doc="hand_rigging", heading="Base meshes and hands"),
    Guide("feedback", "Send feedback (bug reports and feature requests)",
          "Opens Angelo's feedback form on angelo.studio with the person's Angelo version, build and system (and, "
          "for a bug, graphics card) already filled in. They see and can edit every detail, and nothing is sent "
          "until they send the form; it never includes their scene, files or paths.",
          "Chat bar §1 (the menu's footer); Help > Report a Bug / Request a Feature; or angelo.studio/feedback in a "
          "browser.",
          "Tell the person where it is; sending is theirs, never the agent's. Offer to help them word what "
          "happened, what they expected and the steps.",
          paths=((('Report a bug…', 'Request a feature…'),),),
          menu=("report_bug", "request_feature"), doc="app_identity", heading="Send feedback",
          suggest="The person hits a bug or a missing feature in Angelo itself (not in their scene), or asks how "
                  "to report one or ask for one."),
)


def offered(available_operators=None):
    """The entries this build has: all of them, or only those whose ``requires`` are in ``available_operators``."""
    if available_operators is None:
        return GUIDES
    return tuple(guide for guide in GUIDES if set(guide.requires) <= set(available_operators))


SEE_ALSO_LINES = 3   # A lookup carries at most this many see_also lines.


def see_also(action_names, available_operators=None):
    """The features offered here that do the named actions' work as a whole (``Guide.instead_of``): one line each,
    for an ACTIONS lookup's answer. Empty when none."""
    names = set(action_names or ())
    return [{"feature": guide.id, "title": guide.name, "when": guide.suggest or guide.what,
             "lookup": "angelo_agent_capabilities FEATURES " + guide.id}
            for guide in offered(available_operators) if names & set(guide.instead_of)][:SEE_ALSO_LINES]


def index(available_operators=None, engines=None):
    """The ``FEATURES`` family without names: one line per feature, and what runs on this computer."""
    result = {"features": [{"name": guide.id, "title": guide.name, "what": guide.what}
                           for guide in offered(available_operators)],
              "next": "Name features for where the person finds each, how you turn it on or run it (a script's "
                      "bpy.ops.angelo call) and when to suggest it."}
    if engines is not None:
        result["engines"] = engines
    return result


def lookup(names, available_operators=None, engines=None):
    """(result, found) for the named features; ``engines`` are this computer's engine facts (names only)."""
    from .app_feature_spec import APP_FEATURE_TOOLS
    from .engine_link_tool_spec import ENGINE_LINK_NAMES
    from .tool_specs import TOOL_MAP
    by_id = {guide.id: guide for guide in offered(available_operators)}
    found = [name for name in names if name in by_id]
    entries = []
    for name in found:
        guide = by_id[name]
        entry = {"name": guide.id, "title": guide.name, "what": guide.what, "where": guide.reach,
                 "agent": guide.agent}
        if guide.suggest:
            entry["suggest_when"] = guide.suggest
        if guide.examples:   # Never an example of a tool this launch doesn't offer (tool_specs.WITHHELD_TOOLS).
            entry["examples"] = [item for item in copy.deepcopy(list(guide.examples))
                                 if "tool" not in item or item["tool"] in TOOL_MAP]
            entry["examples_note"] = EXAMPLES_NOTE
        tool = APP_FEATURE_TOOLS[0]   # Every feature taught through it gets the deferred tool's schema with it.
        if name == "engine_link" or any(item.get("tool") == tool["name"] for item in guide.examples):
            entry["tool"] = {"name": tool["name"], "input_schema": tool["inputSchema"]}
        if name == "engine_link":
            if ENGINE_LINK_NAMES <= set(TOOL_MAP):
                entry["agent"] += " " + ENGINE_LINK_TOOLS_SENTENCE
            if engines is not None:
                entry["this_computer"] = engines
        if name in ("learn", "stylized_hair", "interactive_lessons", "hair_panel_workflow") and COACH_GUIDE_TOOL in TOOL_MAP:
            entry["agent"] += " " + COACH_GUIDE_SENTENCE
        entries.append(entry)
    return {"features": entries}, found
