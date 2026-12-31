# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The feature guide's scene, modelling, UV and rigging entries (``feature_guide.GUIDES`` holds them in this order, in
its own place; rigging entries live in ``feature_guide_rigging``): kept apart so each module stays within the size rule.
Model-visible English. No Blender."""

from .feature_guide_rigging import RIGGING_GUIDES
from .feature_guide_types import H, U, Guide  # noqa: F401  (H, U: the examples' placeholders)
from .action_flesh_schema import FLESH_GUIDE
from .hair_card_studio_spec import HAIR_CARD_STUDIO_GUIDE
from .ref_sandbox_spec import REF_SANDBOX_GUIDE

SCENE_GUIDES = (
    Guide("retopology", "Retopology (clean quad topology)",
          "Makes clean, evenly flowing quad topology for a scanned, sculpted or AI-generated mesh as a new object, "
          "following its sharp and marked edges; works on broken meshes (holes, loose parts, triangle soups), keeps "
          "vertex groups, and can be exactly symmetric.",
          "Chat bar §1; Properties > Mesh > Remesh > Retopology; F3 > Retopology.",
          "angelo_job_start kind RETOPOLOGY with the mesh's handle as target, faces (default 5,000) and symmetry when "
          "the mesh is symmetric (deferred job tools: its fields come with the lookup). The result is a new object; "
          "the receipt has its faces, quad ratio, poles and deviation.",
          paths=(('Model', 'Retopology'),),
          examples=({"tool": "angelo_job_start", "arguments": {"kind": "RETOPOLOGY", "target": H, "faces": 8000}},),
          menu=("retopology",), doc="retopology", heading="Retopology", requires=("angelo.retopology",),
          suggest="A scanned, sculpted or generated mesh needs topology for animation, UVs or a game engine."),
    Guide("bake_maps", "Bake every map at once",
          "Bakes all of a material's maps (colour, roughness, normal...) in one job, packed separately or for glTF, "
          "Unreal or Unity; several high-to-low pieces in one job (pairs: each target from its own sources), several "
          "objects into one texture set (atlas with targets or pairs; their UVs must not overlap), mesh maps for "
          "texturing (mesh_maps: "
          "MATERIAL_ID, CURVATURE, THICKNESS, OBJECT_NORMAL) and custom packed files (pack_files: "
          "\"Mask:METALLIC,AO,0,1-ROUGHNESS\", each component a channel, 1-channel or 0..1).",
          "Chat bar §1; F3.",
          "angelo_job_start kind BAKE_MAPS with the object's handle as target and an output folder (deferred job "
          "tools: its fields come with the lookup).",
          paths=(('Create', 'Render', 'Bake maps…'),),
          examples=({"tool": "angelo_job_start", "arguments": {"kind": "BAKE_MAPS", "target": H,
                                                               "output": "textures/crate"}},
                    {"tool": "angelo_job_start", "arguments": {
                        "kind": "BAKE_MAPS", "output": "textures/prop", "atlas": True, "mesh_maps": ["CURVATURE"],
                        "pairs": [{"target": H, "sources": [H[:-1] + "2"]}, {"target": H[:-1] + "3",
                                                                              "sources": [H[:-1] + "4"]}]}}),
          menu=("bake_maps",), doc="long_jobs", heading="Bake every map at once", requires=("angelo.bake_maps",),
          suggest="The person exports to a game engine or the web and the materials use procedural nodes."),
    Guide("render_region", "Region render over the last render",
          "Re-renders only a chosen region over the last finished render, to check a change quickly.",
          "Chat bar §1; Render > Render Region Over Last Render; the region pills in the render window.",
          "angelo_job_start kind RENDER_REGION with region.",
          paths=(('Create', 'Render', 'Render region'),),
          examples=({"tool": "angelo_job_start", "arguments": {"kind": "RENDER_REGION",
                                                               "region": [0.25, 0.25, 0.75, 0.75]}},),
          menu=("render_region",), doc="render_region", heading="Render a region over the last render", requires=("angelo.render_region",),
          suggest="A small change needs checking in a slow final render."),
    Guide("select_through", "Select Through",
          "Lets box, lasso and circle selection reach hidden elements in solid display, as X-ray does, without "
          "changing the display (mesh Edit Mode, paint masks, Particle Edit).",
          "The 3D view header beside X-ray; Director's top bar in Edit Mode; the shading pie (Z); chat bar §1.",
          "A setting of the person's view: tell them where it is; the agent's own selections never need it.",
          paths=(('Inspect', 'Select Through'),),
          menu=("select_through",), doc="select_through", heading="Select Through"),
    Guide("tension_map", "Tension maps",
          "Shows where a deforming mesh stretches or squashes, as an overlay and as data a material can use.",
          "Chat bar §1; Add Modifier > Edit > Tension.",
          "angelo_scene_program modifier_add with type TENSION on the object's handle; the overlay is the person's "
          "view setting.",
          paths=(('Inspect', 'Tension Map'),),
          examples=({"operation": {"kind": "modifier_add", "target": H, "parameters": {"type": "TENSION"}}},),
          menu=("tension_map",), doc="tension_map", heading="Tension maps", requires=("angelo.tension_map",),
          suggest="Rigging or cloth work where stretching matters."),
    FLESH_GUIDE,
    Guide("scatter", "Scatter with biomes",
          "Places assets on a surface by rules (slope, height, a painted mask, distance from objects, noise) in "
          "layers that keep apart by their footprints, as a new object running plain Geometry Nodes; six biome "
          "presets; camera and distance culling and viewport points. The surface and assets are only read.",
          "Chat bar §1 or F3 > Scatter: a card on the active surface, for a biome (each layer's objects from the "
          "selection or models found and added from the Library) or the selected objects.",
          "angelo_execute_python running bpy.ops.angelo.scatter with the surface active: layers as JSON (name, "
          "assets [{object_name, weight}], density per m2, spacing, rules slope/height/mask/distance/noise, "
          "transform, seed), or biome (a preset) with biome_assets {layer: [object names]}; seed, density_scale, "
          "cull_viewport/cull_render/cull_distance (camera: cull_camera or the scene's), proxy. Import Library "
          "items first (angelo_library_import); it reports instances per layer.",
          paths=(('Create', 'Scatter'),),
          menu=("scatter",), doc="scatter", heading="Scatter", requires=("angelo.scatter",),
          suggest="Dressing terrain or a set with vegetation, rocks or props.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Scatter Pine on Terrain's gentle slopes, away from Road",
              "code": "import bpy, json\nground = bpy.data.objects['Terrain']\n"
                      "layers = [{'name': 'Pines', 'assets': [{'object_name': 'Pine'}], 'density': 0.2, "
                      "'rules': {'slope': {'min': 0, 'max': 25, 'soft': 5}, "
                      "'distance': {'objects': ['Road'], 'keep_away': 4, 'falloff': 2}}, 'seed': 1}]\n"
                      "with bpy.context.temp_override(active_object=ground, object=ground, selected_objects=[ground]):\n"
                      "    bpy.ops.angelo.scatter(layers=json.dumps(layers))\n"}},)),
    Guide("camera_look", "Camera look (lens and film)",
          "A lens and film look on the camera: distortion and chromatic aberration, a natural cos^4 vignette from "
          "the real focal length, bloom, streaks and ghosts, halation, a film grade with white balance, grain sized "
          "to the frame, bokeh shape and optional focus breathing; seven presets. Every engine, and the viewport's "
          "camera view through the viewport compositor. CLEAN takes it off and restores what it replaced.",
          "Chat bar §1 or F3 > Camera Look: a card with the look, focus breathing, the camera view's compositor, "
          "Match exposure (shutter and ISO in stops) and Take Off.",
          "angelo_execute_python running bpy.ops.angelo.camera_look: preset CLEAN/VINTAGE/ANAMORPHIC/DOCUMENTARY/"
          "WARM_PORTRAIT/BLEACH_BYPASS/NOIR, stages as JSON over the preset's (lens, vignette, glare, halation, "
          "film, grain), camera_values (aperture_blades/rotation/ratio), breathing (+ breathing_amount), camera, "
          "exposure as JSON ({reference: {f_stop, shutter seconds, iso}, setting: {shutter, iso, f_stop?}}: the "
          "film's exposure in stops from the settings the light is right for to the camera's).",
          paths=(('Create', 'Render', 'Camera Look'),),
          menu=("camera_look",), doc="camera_look", heading="Camera Look", requires=("angelo.camera_look",),
          suggest="Before a final render or a Director shot that should feel filmed rather than rendered.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "A vintage look on the scene camera with stronger grain",
              "code": "import bpy, json\n"
                      "bpy.ops.angelo.camera_look(preset='VINTAGE', stages=json.dumps({'grain': {'amount': 0.1}}))\n"}},)),
    Guide("sky", "Sky and Sun (physical sky, clouds, haze)",
          "A physical sky (Blender's multiple-scattering Sky Texture) with the sun placed for a real place, date and "
          "time or a named moment (sunrise, golden hour, noon, sunset, blue hour), a cloud deck by cover and haze or "
          "fog by visibility, lighting EEVEE and Cycles alike. It uses its own World; Take Off puts the scene's back.",
          "Chat bar §1 or F3 > Sky and Sun: a card with the place, date, moment or time, clouds and haze, and the "
          "sun's height shown as they change.",
          "angelo_execute_python running bpy.ops.angelo.sky: city (a large city by English name) or latitude, "
          "longitude and timezone (IANA); date YYYY-MM-DD (empty: today); time HH:MM local or moment "
          "MIDNIGHT/DAWN/BLUE_HOUR_MORNING/SUNRISE/GOLDEN_HOUR_MORNING/MORNING/NOON/AFTERNOON/GOLDEN_HOUR/SUNSET/"
          "BLUE_HOUR/DUSK; clouds CLEAR/FEW/SCATTERED/BROKEN/OVERCAST; haze CLEAR/LIGHT/HAZY/MIST/FOG (visibility km "
          "over it); look, a named weather (clouds, haze and aerosols: CLEAR/CRISP/FAIR/PARTLY_CLOUDY/OVERCAST/"
          "SUMMER_HAZE/DUST/MORNING_MIST/FOG/STORM; clouds or haze not CLEAR replace its part); star "
          "SUN/BLUE_STAR/WHITE_STAR/YELLOW_WHITE_STAR/ORANGE_DWARF/RED_DWARF or sun_temperature K and sun_irradiance "
          "W/m^2; key=True (key_frame, 0: the current frame) adds this sky as a key, and the sky moves between its "
          "keys; north "
          "(degrees from +Y); night AUTO/OFF (stars, the moon for the date with its phase, and moonlight as night "
          "falls; moonlight in stops); animate_to (a later HH:MM or moment the same day) with frame_start/frame_end "
          "runs the sky through the day; clear=True takes it off. request as JSON instead states sun {elevation, "
          "azimuth} directly. To light from a side of the shot, turn north so the sun's azimuth comes from there. Check "
          "the result with a rendered look of the camera.",
          paths=(('Create', 'Render', 'Sky and Sun'),),
          menu=("sky",), doc="sky_atmosphere", heading="Sky and Sun", requires=("angelo.sky",),
          suggest="An outdoor scene, a time-of-day mood (golden hour, overcast, fog) or a place and date to match.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Midday sun over Tokyo on an October day with a few clouds",
              "code": "import bpy\n"
                      "bpy.ops.angelo.sky(city='Tokyo', date='2026-10-12', moment='NOON', clouds='FEW')\n"}},)),
    Guide("light_tools", "Place Light, Light Rig and Lights",
          "Place Light puts a light where its highlight, its light or a shadow lands on a point of a surface "
          "(as the camera sees it), keeping the light on the point as it moves nearer or farther. Light Rig puts "
          "key, fill, rim, back and top lights around the subject for the camera at stated ratios. Lights lists "
          "every light and the World: on, off, solo, power in stops and colour temperature.",
          "Chat bar §1 (point, wheel distance, Ctrl+wheel power, Shift+wheel size, Tab mode, click), or Chat bar §2 "
          "(the list; Add Rig Lights); F3 > Light Rig.",
          "angelo_execute_python running bpy.ops.angelo.light_rig(roles={'BACK'}, side='RIGHT', subjects=json list "
          "of names, key_irradiance W/m2 (3), temperature Kelvin, light_type AREA/SPOT/POINT): side is as the "
          "camera sees it; a role's light is moved, never duplicated. bpy.ops.angelo.light_place(mode HIGHLIGHT/"
          "DIRECT/SHADOW, light, object or point+normal, distance, caster). bpy.ops.angelo.light_adjust(light, "
          "action ON/OFF/SOLO/STOPS/TEMPERATURE, value; USE with light=a World's name switches the World). "
          "bpy.ops.angelo.light_shape(light, gobo NONE/WINDOW/BLINDS/LEAVES/DAPPLE/BREAKUP (every engine), ies "
          "NONE/DOWNLIGHT/NARROW/BATWING/FLOOD (Cycles only)). Check with a rendered look of the camera.",
          paths=(('Create', 'Render', 'Place Light'), ('Create', 'Render', 'Lights')),
          menu=("light_place", "light_list"), doc="light_tools", heading="Place Light, Light Rig and Lights",
          requires=("angelo.light_rig", "angelo.light_place", "angelo.light_adjust", "angelo.light_shape"),
          suggest="Lighting a subject or product, a rim or kicker for separation, or balancing many lights.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "A top light over the bottle on the table",
              "code": "import bpy, json\n"
                      "bpy.ops.angelo.light_rig(roles={'TOP'}, subjects=json.dumps(['Bottle']))\n"}},)),
    Guide("camera_autofocus", "Camera autofocus",
          "The camera keeps the surface under a point of its frame (the centre by default) in focus, found again on "
          "every frame while scrubbing, playing and rendering, with no keyframes; or follows a focus object. It "
          "focuses on the nearest surface the scene's render engine shows there (Cycles passes an Indirect Only "
          "collection, EEVEE draws it). Bake Autofocus turns it into focus distance keyframes, easing "
          "between subjects over the camera's rack time.",
          "Chat bar §1 (a dialog: Focus On, Frame Point, Rack Time), Chat bar §2 (keys Focus Distance over the "
          "frame range), or the camera's Depth of Field > Autofocus panel in the Properties editor, with In Focus.",
          "angelo_execute_python running bpy.ops.angelo.camera_autofocus: mode SURFACE/OBJECT/OFF, point (x, y) "
          "offsets from the frame centre in shares of its width and height (-0.5 to 0.5), rack_time seconds, target "
          "object for OBJECT, camera (empty: the scene's). OFF holds the distance in focus then; animated Focus "
          "Distance can set it again at once or later. It returns {'FINISHED'}; a refusal is an error report, which "
          "bpy.ops raises as RuntimeError. Its reports say the distance in focus and, on a miss, that no surface was "
          "under the point and the Focus Distance used instead. Keys only when asked, in Object Mode: "
          "bpy.ops.angelo.camera_autofocus_bake() inside reviewed Python (its Undo step covers it); a standalone "
          "script asks for its step with ('EXEC_DEFAULT', True): it needs Global Undo, an undo stack, Undo Steps "
          "above zero. Bake keys into the camera data's action; without one it refuses: when keys were asked for, "
          "bpy.ops.angelo.camera_autofocus_key_and_bake() keys Focus Distance at the playhead then bakes, in the "
          "script's step; refused after the key it raises with what survived, and the runner's main_data_restored "
          "and rollback fields say what it restored.",
          paths=(('Create', 'Render', 'Camera Autofocus'), ('Create', 'Render', 'Bake Autofocus')),
          menu=("camera_autofocus", "camera_autofocus_bake"), doc="camera_look", heading="Camera Autofocus",
          requires=("angelo.camera_autofocus",),
          suggest="When a shot's subject moves towards or away from the camera, or focus should pass from one "
                  "subject to another.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Keep the subject at the frame's centre in focus, then key it with a half-second rack",
              "code": "import bpy\n"
                      "bpy.ops.angelo.camera_autofocus(mode='SURFACE', point=(0.0, 0.0), rack_time=0.5)\n"
                      "animation = bpy.context.scene.camera.data.animation_data\n"
                      "if animation is None or animation.action is None:   # A first bake: one key first\n"
                      "    bpy.ops.angelo.camera_autofocus_key_and_bake()\n"
                      "else:\n"
                      "    bpy.ops.angelo.camera_autofocus_bake()\n"}},)),
    Guide("splat_mesh", "Splats to meshes",
          "Turns imported Gaussian splats into a closed collision mesh within a triangle budget (with convex hulls) "
          "or a mesh coloured from the splats, leaving floaters out, and writes splats back to PLY. For animated "
          "Mesh-to-3DGS, triangle-bound splat rigging, density heatmaps, optimization, and 4DGS SPZ/PLY sequences, "
          "use gsplat_rig_ops (feature gsplat_rig).",
          "Chat bar §1; F3 > Splats to Mesh, Mesh to Animated 3DGS Splats, or Export Splats (.ply).",
          "For splats-to-mesh collision/visual extraction tell the person where Splats to Mesh is; for animated "
          "Mesh-to-3DGS, rigging captured 3DGS clouds onto meshes, optimizing splats, or baking 4DGS sequences, call "
          "angelo_scene_program with kind='gsplat_rig_ops'.",
          paths=(('Model', 'Splats to mesh'),),
          menu=("splat_mesh",), doc="features", heading="Splats to meshes", requires=("angelo.splat_to_mesh",),
          suggest="When the scene holds an imported splat capture and the person needs geometry, collision, rigging, or animated 3DGS."),
    Guide("collision_hulls", "Collision hulls for game engines",
          "Fits convex collision hulls to a mesh as Game Physics colliders, several for a concave mesh so hollows and "
          "openings stay open; each engine's export writes them in its own form (Unreal UCX_, Unity MeshCollider, "
          "Godot OMI or suffixes).",
          "Chat bar §1; F3 > Fit Collision Hulls.",
          "No typed operation yet: tell the person where it is; each hull's Game Physics settings are the "
          "properties a program can read on it.",
          paths=(('Model', 'Collision hulls'),),
          menu=("collision_hulls",), doc="game_physics", heading="Collision hulls for game engines",
          requires=("angelo.fit_collision",),
          suggest="Before sending a concave prop or a level piece to a game engine, or when its collision closes a "
                  "doorway or fills a hollow."),
    Guide("uv_checker", "UV checker",
          "Shows a checker pattern on models in the viewport to judge UV stretching and texel density.",
          "Chat bar §1; Director's top bar; View > Toggle UV Checker.",
          "The person's view setting: tell them where it is; angelo_view's UV look shows the agent a layout.",
          paths=(('Inspect', 'UV Checker'),),
          menu=("uv_checker",), doc="uv_checker", heading="UV checker", requires=("angelo.uv_checker",),
          suggest="After unwrapping, or before texturing or baking."),
    Guide("uv_inspect", "UV inspection (overlaps, padding, flips, bounds)",
          "Marks UV faces that overlap other faces, sit closer to another island of their tile than the padding a "
          "texture size and mip levels need, are mirrored, or belong to an island outside its UDIM tile, with counts "
          "and Select buttons. Islands stacked exactly on another (intentional stacks) are not overlaps. Read-only.",
          "Chat bar §1; the UV editor's Overlays > UV Inspection; UV editor Select > Select All by Trait > "
          "Inspection.",
          "angelo_execute_python calling bpy_extras.uv_inspect.inspect(objects, texture_size=..., mips=...) on the "
          "meshes that share a texture (one call: islands of different objects are checked against each other); it "
          "returns faces and islands per problem. Read-only; turning the overlay on is the person's view setting.",
          paths=(('Inspect', 'UV Inspection'),),
          menu=("uv_inspect",), doc="uv_inspect", heading="UV inspection", requires=("angelo.uv_inspect",),
          suggest="After unwrapping or packing, and before baking or exporting a textured asset.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Check Crate's UVs for overlaps and padding at 2048 px, 4 mip levels",
              "code": "import bpy\nfrom bpy_extras import uv_inspect\n"
                      "print(uv_inspect.inspect([bpy.data.objects['Crate']], texture_size=2048, mips=4))\n"}},)),
    Guide("shape_cut", "Shape Cut (draw-to-cut hard surface)",
          "Draw a box, circle, polygon or freehand shape on a surface (grid-snapped, aligned to the face) to cut, "
          "add, intersect, slice, inset or panel-line it. Cuts stay live and editable (each is a wire cutter object "
          "driving a Boolean) until applied; clean shading adds sharp edges by angle, an optional Bevel and "
          "Weighted Normal.",
          "Chat bar §1; F3 > Shape Cut.",
          "angelo_execute_python running bpy.ops.angelo.shape_cut on the active mesh in Object Mode: a face by "
          "index or towards a direction, BOX size or CIRCLE radius in metres, offset from the face's centre, "
          "operation, depth or through, columns/rows/spacing for grids such as vents. The cut stays live.",
          paths=(('Model', 'Shape Cut'),),
          menu=("shape_cut",), doc="shape_cut", heading="Shape Cut", requires=("angelo.shape_cut",),
          suggest="Hard-surface detail on a panel or prop: vents, recesses, panel lines, holes, slices.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Cut five vent slots 5 mm deep into Panel's top face",
              "code": "import bpy\nobj = bpy.data.objects['Panel']\n"
                      "with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):\n"
                      "    bpy.ops.angelo.shape_cut(towards=(0.0, 0.0, 1.0), shape='BOX', size=(0.08, 0.01),"
                      " operation='CUT', depth=0.005, rows=5, spacing=(0.0, 0.02))\n"
                      "result = {'booleans': sum(m.type == 'BOOLEAN' for m in obj.modifiers)}\n"}},)),
    Guide("detail_kit", "Detail Kit (panels, greebles, fasteners, grilles, cloth, cables, pipes)",
          "Procedural detail, seeded and live as Geometry Nodes: panel detail splits chosen faces (all, Edit Mode's "
          "selection, those facing a direction, or a face attribute) into panels, insets, raises or recesses them "
          "and adds greeble pieces; fasteners (rivets, slotted or cross screws, hex bolts, or a seeded mix) sit at "
          "the corners or in rows along each chosen face's edges; a grille cuts round holes, square holes (a mesh) "
          "or slots into chosen faces; cloth quilts them into puffed squares, channels or diamonds with stitches; "
          "cables hang as catenaries between consecutive anchors (objects or points), "
          "several per span, free, draped on a surface or hugging it; pipes run direct or bridged with filleted "
          "bends and couplings. The Detail Kit adds the node groups (panels, cables, pipes, falloff, grow curves, "
          "edge wires, fasteners, grilles, cloth) to the file as assets. The mesh's geometry is never edited.",
          "Chat bar §1 (a card: Panels, Cables, Pieces, Node groups); F3 > Panel Detail, Cables and Pipes, "
          "Fasteners, Grilles and Cloth, Add Detail Kit.",
          "angelo_execute_python running bpy.ops.angelo.detail_panels on the active mesh (faces ALL/SELECTED/"
          "FACING with a world direction and angle/ATTRIBUTE; panel_size, gap and depth in world metres, 0 "
          "automatic from the faces' size; variation, raise_chance, recess_chance, bevel, greeble_chance, "
          "greeble_size, seed; it panels what the modifiers above it make) or bpy.ops.angelo.detail_cables (anchors "
          "as JSON object names or points as JSON [x, y, z], in order; count, spread, sag as a share of the span, "
          "style CABLE/PIPE, route DIRECT/BRIDGE, rest FREE/DRAPE/HUG with surface, radius, coupling_spacing, "
          "seed), or bpy.ops.angelo.detail_pieces on the active mesh (the same faces choice; kind FASTENERS with "
          "head RIVET/SCREW/BOLT/MIXED, layout CORNERS/ROWS, size, spacing, margin; kind GRILLE with grille_pattern "
          "ROUND/SQUARE/SLOT, cell_size, opening, margin, depth, through; kind CLOTH with cloth_pattern SQUARES/"
          "CHANNELS/DIAMONDS, cell_size, puff, variation, stitches; metres, 0 automatic; another kind's parameter is "
          "refused). A refused call raises RuntimeError with the reason and changes nothing. Each new node group "
          "holds the "
          "receipt as a JSON custom property with its checks (name, passed, detail), read back as the examples do.",
          paths=(('Model', 'Detail Kit'),),
          menu=("detail_kit",), doc="detail_kit", heading="Detail Kit",
          requires=("angelo.detail_panels", "angelo.detail_cables", "angelo.detail_pieces", "angelo.detail_kit"),
          suggest="Sci-fi or industrial surface detail, hull panels, greebles, rivets, screws and bolts, vents, "
                  "grilles and perforated plates, quilted or padded seats, cables between poles, pipe runs.",
          # Panel lines and recessed panels are insets; bevels, subdivisions and curves are not the kit's work.
          instead_of=("mesh_inset",),
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Add raised and recessed panels to Bulkhead's walls that face +X",
              "code": "import bpy, json\nobj = bpy.data.objects['Bulkhead']\n"
                      "with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):\n"
                      "    bpy.ops.angelo.detail_panels(faces='FACING', direction=(1.0, 0.0, 0.0), angle=45.0, seed=1)\n"
                      "result = json.loads(obj.modifiers[-1].node_group['angelo_detail_receipt'])\n"}},
                    {"tool": "angelo_execute_python", "arguments": {
              "description": "Hang four cables from MastA to MastB",
              "code": "import bpy, json\nbefore = set(bpy.data.objects)\n"
                      "bpy.ops.angelo.detail_cables(anchors=json.dumps(['MastA', 'MastB']), count=4, sag=0.1, seed=2)\n"
                      "obj = next(o for o in bpy.data.objects if o not in before and 'Angelo Cables' in o.modifiers)\n"
                      "result = json.loads(obj.modifiers['Angelo Cables'].node_group['angelo_detail_receipt'])\n"}},)),
    Guide("bevel_edit", "Edit Bevels (change or remove applied bevels)",
          "Finds the chamfers and fillets already in a mesh (from the Bevel tool, a CAD import or a generated "
          "model, triangulated or not) and removes them back to sharp edges, or rebuilds them with another width, "
          "segment count or profile; corners where bevels meet are rebuilt too. Softens a mesh with no bevels: its "
          "sharp edges get one. Returns measured facts (old width, segments and profile, faces before and after, "
          "how far the surface moved).",
          "Chat bar §1; in Edit Mode, Edge > Edit Bevels and Select > Select Bevels; F3 > Edit Bevels.",
          "angelo_execute_python running bpy.ops.mesh.bevel_edit on the active mesh in Object Mode (every bevel) or "
          "Edit Mode (the bevels touching the selection): action REBUILD with width (metres, every bevel the same) "
          "or width_scale (each bevel's own width times this, so mixed bevels keep their proportion), segments and "
          "profile (-1 keeps the fitted profile, 0 makes an inward square), REMOVE, "
          "SOFTEN (bevel edges sharper than angle that have no bevel; "
          "width 0 is one percent of the mesh's size) or MEASURE (records facts on the object without changing "
          "geometry). A mesh with shape keys is only measured. "
          "The operator writes its measured facts (with each value's min and max) on the object, read as the example "
          "does.",
          paths=(('Model', 'Edit Bevels'),),
          menu=("bevel_edit",), doc="bevel_edit", heading="Edit Bevels", requires=("mesh.bevel_edit",),
          suggest="A model's edges need rounder, sharper or simpler bevels, bevels removed before other work, or a "
                  "hard-edged (generated) model needs softened edges.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Rebuild Crate's bevels with 4 segments at 2 cm",
              "code": "import bpy\nobj = bpy.data.objects['Crate']\n"
                      "with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):\n"
                      "    status = bpy.ops.mesh.bevel_edit(action='REBUILD', width=0.02, segments=4)\n"
                      "result = obj['_angelo_bevel_edit'].to_dict() if 'FINISHED' in status else {'status': 'CANCELLED'}\n"}},)),
    Guide("insert_detail", "Insert Detail (a detail set into a surface)",
          "Puts a detail mesh (a vent, a bolt, a button, a panel) into a surface: it bends with the surface's curve, "
          "becomes one closed solid with it, and the surface around the seam keeps its old shading. Returns measured "
          "facts (faces, volume, vertices placed on the surface, corners blended).",
          "Chat bar §1; Object > Insert Detail; F3 > Insert Detail.",
          "angelo_execute_python: place the detail where it goes with its local Z out of the surface, make the "
          "surface active, then bpy.ops.angelo.insert_detail(detail=<the detail's name>) in Object Mode. The "
          "operator writes its measured facts on the surface, read as the example does.",
          paths=(('Model', 'Insert Detail'),),
          menu=("insert_detail",), doc="bevel_edit", heading="Insert Detail", requires=("angelo.insert_detail",),
          suggest="Hard-surface detail (vents, bolts, buttons, panels) on a curved or flat surface.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Set the Grille detail into the Canister's lid",
              "code": "import bpy\nlid = bpy.data.objects['Canister']\n"
                      "with bpy.context.temp_override(active_object=lid, object=lid, selected_objects=[lid]):\n"
                      "    status = bpy.ops.angelo.insert_detail(detail='Grille')\n"
                      "result = lid['_angelo_insert_detail'].to_dict() if 'FINISHED' in status else {'status': 'CANCELLED'}\n"}},)),
    Guide("decals", "Decals (Conform Wrap curved stickers, tattoos, labels, panel lines, bolts, wear; no UVs)",
          "Places Planar or curvature-preserving Conform Wrap decals (pipes, bottles, corrugated walls, double-sided "
          "shells, limbs, spheres) with Facing Fade, per-decal Roughness & Normal Strength, without changing the host "
          "or its UVs. Library: relief (panel_line, panel_corner, panel_inset, hatch, bolt_hex, screw_slot, "
          "screw_cross, rivet, vent, grip), signs (hazard_stripes, warning_sign, voltage_sign, arrow, chevrons, "
          "no_entry, target, marker), wear (scuffs, rust_patch, paint_chips, grime_streaks, stain), and your own PNG, "
          "JPEG or OpenEXR pictures. Moving a decal re-fits it; Bake writes decals into host textures for export.",
          "Chat bar §1 (Planar / Conform Wrap, Wrap Angle, Crease Stop, Facing Fade, Your Pictures); F3 > Decals; "
          "drop pictures on a mesh in the 3D view > Use as decals.",
          "angelo_execute_python running bpy.ops.angelo.decal_place (place), bpy.ops.angelo.decal_edit (synchronous "
          "edit + refit), bpy.ops.angelo.decal_inspect (fresh facts + stretch) or bpy.ops.angelo.decal_bake: "
          "projection='CONFORM' (isometric unwrap + Procrustes relaxation up to 180 deg, crease default 75 deg, "
          "fade facing-angle band in deg), finish='OWN' + roughness (0..1), normal_strength (0..10 on relief), "
          "decal (id or words), towards or at+use_at, offset, size [w, h], rotation, columns/rows/spacing, material. "
          "Each decal stores measured checks, stretch, stretch_p95 and unfold_report as JSON in its decal settings' "
          "facts; read them. Pictures: bpy.ops.angelo.decal_add_images(directory=folder, files=[{'name': 'logo.png'}]) "
          "adds files to bpy.data.images; find each by bpy.path.abspath(image.filepath), skipping derived relief/normal "
          "copies; then decal_place(images=[{'name': image.name}], use='AUTO'|'COLOR'|'RELIEF'|'NORMAL_MAP'|'MASK', "
          "mask='AUTO'|'ALPHA'|'LUMINANCE'|'DARK'|'NONE', density=0). bpy.ops.angelo.decal_bake(size='2048') flushes "
          "pending edits and bakes decals into host maps (needs UVs).",
          paths=(('Model', 'Decals'),),
          menu=("decals",), doc="decals", heading="Decals", requires=("angelo.decal_place",),
          suggest="Hard-surface or prop detail without modelling or UVs: labels, warnings, panel lines, fasteners, "
                  "vents, rust and grime; before export when the person needs decals in the textures.",
          examples=({"tool": "angelo_execute_python", "arguments": {
              "description": "Put a warning sticker and a row of four bolts on Crate's front",
              "code": "import bpy, json\nobj = bpy.data.objects['Crate']\n"
                      "with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):\n"
                      "    bpy.ops.angelo.decal_place(decal='warning sticker', towards=(0.0, -1.0, 0.0), "
                      "size=(0.2, 0.2))\n"
                      "    bpy.ops.angelo.decal_place(decal='hex bolt', towards=(0.0, -1.0, 0.0), size=(0.03, 0.03),"
                      " offset=(0.0, 0.3), columns=4, spacing=(0.12, 0.0))\n"
                      "failed = [c for d in obj.children if d.angelo_decal.is_decal"
                      " for c in json.loads(d.angelo_decal.facts).get('checks', []) if not c['passed']]\n"
                      "result = {'decals': sum(d.angelo_decal.is_decal for d in obj.children), 'failed': failed}\n"}},
                    {"tool": "angelo_execute_python", "arguments": {
              "description": "Wrap hazard stripes around a curved pipe with Conform projection, fade and roughness",
              "code": "import bpy, json\npipe = bpy.data.objects['Pipe']\n"
                      "with bpy.context.temp_override(active_object=pipe, object=pipe, selected_objects=[pipe]):\n"
                      "    bpy.ops.angelo.decal_place(decal='hazard_stripes', towards=(0.0, -1.0, 0.0), "
                      "size=(0.8, 0.25), projection='CONFORM', angle=175.0, crease=75.0, fade=20.0, "
                      "finish='OWN', roughness=0.18)\n"
                      "dec = next(d for d in pipe.children if d.angelo_decal.is_decal)\n"
                      "f = json.loads(dec.angelo_decal.facts)['facts']\n"
                      "result = {'stretch': f['stretch'], 'unfold_report': f.get('unfold_report')}\n"}},)),
    Guide("uv_layout", "UV Layout (unwrap and pack)",
          "Unwraps (optional) and packs meshes for one texture set: a texel density in pixels per metre or an even "
          "fill, padding that survives the mip levels asked for, identical parts stacked, a UDIM tile per material "
          "or object, and optionally the packer's Search (more layouts tried, more time). Returns measured facts.",
          "Chat bar §1; F3 > UV Layout.",
          "angelo_job_start kind UV_LAYOUT with the mesh's handle as target and layout: texture_size, use_density "
          "+ density (px/m; 10 px/cm = 1000), mips, unwrap KEEP/SEAMS/SMART, stack, mirrored, group_by "
          "NONE/MATERIAL/OBJECT, search, packer QUALITY (default; it runs only as this job). For speed, only when "
          "the person asks: angelo_execute_python running bpy.ops.angelo.uv_layout with packer='FAST' on the "
          "selected meshes. Both report tiles, coverage and density. Search is this layout's: uv_pack keeps "
          "Blender's own fields.",
          paths=(('Model', 'UV Layout'),),
          menu=("uv_layout",), doc="uv_layout", heading="UV Layout", requires=("angelo.uv_layout",),
          suggest="Before baking or exporting a game asset, after an unwrap, or when a texture set wastes space.",
          examples=({"tool": "angelo_job_start", "arguments": {"kind": "UV_LAYOUT", "target": H, "layout": {
              "texture_size": "2048", "use_density": True, "density": 1024.0, "stack": True}}},
                    {"tool": "angelo_execute_python", "arguments": {
                        "description": "Lay out Crate's UVs quickly (the person asked for speed)",
                        "code": "import bpy\nobj = bpy.data.objects['Crate']\n"
                                "with bpy.context.temp_override(active_object=obj, object=obj,"
                                " selected_objects=[obj]):\n"
                                "    bpy.ops.angelo.uv_layout(texture_size='2048', packer='FAST')\n"
                                "result = {'uv_maps': [m.name for m in obj.data.uv_layers]}\n"}})),
    Guide("engine_skeleton", "Rig check for a game engine (Unreal, Unity, Godot)",
          "Checks whether an armature fits a game engine's humanoid skeleton: Unreal's UE5 Mannequin names and "
          "whether its IK Retargeter would auto-retarget it, Unity Humanoid, Godot's SkeletonProfileHumanoid. Each "
          "bone's role is found by layout; each finding has its fix and engine source. Read-only.",
          "Chat bar §1; F3 > Check Rig for Game Engine.",
          "angelo_skeleton_check {target: UNREAL | UNITY | GODOT, armature, format} (deferred, read-only).",
          paths=(('Inspect', 'Check a rig for a game engine'),),
          examples=({"tool": "angelo_skeleton_check", "arguments": {"target": "UNREAL"}},),
          menu=("engine_skeleton",), doc="engine_skeleton", heading="Rig check for a game engine",
          suggest="Before exporting a rigged character to Unreal, Unity or Godot, or when retargeting fails there."),
    Guide("engine_export", "Export for a game engine (Unity, Unreal, Godot)",
          "Writes an FBX or glTF with the engine's preset (no leaf bones, a clip per action, image names only, "
          "Unreal's smoothing groups), checks the scene against the engine's import rules, then reads the file back "
          "and compares it with the scene: axes, scale, bones, weights, normals, UVs, shape keys, materials, clips "
          "and poses. Procedural Motion exports the selected Pose Connector take and a game runtime in a ZIP "
          "for a matching character. The scene doesn't change.",
          "Chat bar §1; File > Export > Game Engine (.fbx, .glb).",
          "angelo_engine_export {target: UNITY | UNREAL | GODOT, format, output, selection_only} (deferred). "
          "Use format PROCEDURAL for gameplay controls on an existing skeleton, or VRM / VRM0 for humanoid avatars.",
          paths=(('Inspect', 'Export for a Game Engine'),),
          examples=({"tool": "angelo_engine_export", "arguments": {"target": "UNREAL"}},),
          menu=("engine_export",), doc="engine_export", heading="Engine export and the native FBX import",
          suggest="When a model, rig or animation goes to Unity, Unreal Engine or Godot."),
    Guide("vrm_export", "VRM Avatar Studio & Export (VRM 1.0, VRM 0.x, VRMA)",
          "Creates, imports, previews, validates, and exports verified VRM 1.0 and VRM 0.x (.vrm) avatars plus "
          "VRM Animation (.vrma) clips natively without third-party add-ons: 1-click canonical 55-bone T-pose "
          "VRM Humanoid starter, auto-mapped humanoid skeleton across VRoid/Mixamo/Rigify/UE5/Godot/MMD, "
          "canonical bone normalization, 18 preset and ARKit 52 Perfect Sync expressions with baseline-preserving "
          "viewport preview sliders, lossless VRM 0.x/1.0 MToon import & export with reactive EEVEE NPR / Cycles "
          "Toon shaders, per-joint SpringBone chains/colliders with 3D gizmos and Action-layer baking, LookAt, "
          "embedded thumbnails, VRMA 1.0 retargeting import & export, and binary read-back verification. Pairs "
          "with native 3MF, COLLADA (.dae), AutoCAD DXF (.dxf), X3D (.x3d), and MMD PMX/VMD/VPD I/O.",
          "Chat bar §1; drag-and-drop .vrm/.vrma into the 3D Viewport; File > Import/Export > VRM (.vrm) or "
          "VRM Animation (.vrma); Shift+A > Armature > VRM Humanoid; 3D Viewport sidebar (N) > VRM tab; "
          "Properties > Material > VRM MToon; F3 > Export VRM (.vrm).",
          "angelo_scene_program kind='vrm_studio_ops' (operation: INSPECT|VALIDATE|CREATE_HUMANOID|AUTO_SETUP|"
          "SET_METADATA|CONFIGURE_HUMANOID|CONFIGURE_EXPRESSION|CONFIGURE_SPRING|CONFIGURE_MTOON|BAKE_SPRINGS|"
          "IMPORT_VRM|IMPORT_VRMA|EXPORT_VRM|EXPORT_VRMA), asset_import/asset_export (VRM|VRM0|VRMA), or "
          "angelo_engine_export {target: UNITY|GODOT|UNREAL, format: VRM|VRM0|VRMA}. Guide: angelo://guides/vrm-vrma.",
          paths=(('Inspect', 'VRM Avatar Export'),),
          examples=(
              {"operation": {"kind": "vrm_studio_ops", "target": H, "parameters": {
                  "operation": "CREATE_HUMANOID", "name": "AvatarRig", "height": 1.65, "alias": "rig"}}},
              {"operation": {"kind": "vrm_studio_ops", "target": H, "parameters": {
                  "operation": "VALIDATE", "armature": "$rig", "spec_version": "1.0"}}},
              {"tool": "angelo_engine_export",
               "arguments": {"target": "UNITY", "format": "VRM", "output": "engine/avatar.vrm"}},
          ),
          menu=("vrm_export",), doc="vrm_export", heading="VRM Avatar Export",
          requires=("angelo.vrm_panel", "angelo.export_vrm", "angelo.import_vrm", "angelo.import_vrma", "angelo.vrm_create_humanoid"),
          suggest="Creating a VRM humanoid rig from scratch, importing/exporting VRM 1.0 or VRM 0.x avatars with MToon "
                  "and SpringBones (VRChat, VSeeFace, Warudo, UniVRM, Godot), or importing/exporting .vrma animations."),
    Guide("foliage_studio", "Foliage Studio (multi-species brush & Photo-to-Foliage)",
          "Docked 3D Viewport Foliage sidebar combining a 6-mode multi-species brush (Paint, Erase to target density, "
          "Single hero stamp, Fill surface/erosion mask, Select/G/R/S/Snap/Delete, Reapply) with a 1-photo "
          "Photo-to-Foliage asset pipeline (border-flood cutout, PBR + translucent backlit shader, wind_mask, LODs, "
          "and confined reusable Foliage Library) built directly on Angelo Scatter.",
          "Chat bar §1; 3D Viewport sidebar (N) > Foliage tab; View3D Angelo menu > Foliage Studio; F3 > Foliage Studio.",
          "Typed native actions `treegen_studio` (2,137 native C++ ProcThreeTree v2.25.0 trees/plants/rocks, "
          "9 turf/soil presets & ocean wave PBR; feature `treegen_botany`), `foliage_studio` (DESCRIBE, CREATE_SYSTEM, "
          "ADD_SPECIES, REMOVE_SPECIES, SET_SPECIES, "
          "PAINT_STROKE, ERASE_STROKE, STAMP_SINGLE, FILL_SURFACE, REAPPLY_STROKE, SET_WIND, APPLY_BIOME, "
          "LIST_LIBRARY, IMPORT_LIBRARY, SAVE_LIBRARY), `foliage_generate` (local photo-to-foliage), and "
          "`botanical_growth_ops` (anti-tunneling BVH surface-climbing vines/ivy/roots, custom branch trees, "
          "mask-before-delete pruning, seasonal shifts & UE5 Pivot Painter 2.0 wind encoding), and "
          "`painterly_foliage_ops` (stylized anime/painterly trees, smooth canopy normal transfer, brush cutout cards & "
          "game-ready LODs; feature `painterly_foliage`); or "
          "`bpy.ops.angelo.foliage_stroke`, `foliage_species_op`, `foliage_edit_op`, `foliage_generate`, "
          "`botanical_growth_quick`, `painterly_foliage_create_tree`.",
          paths=(('Model', 'Foliage Studio'),),
          menu=("foliage_studio",), doc="features", heading="Foliage Studio",
          requires=("angelo.foliage_studio", "angelo.foliage_stroke"),
          suggest="Painting multi-species grass, flowers, or shrubs on terrain, or turning a plant photo into a paintable 3D foliage asset.",
          examples=({"operation": {"kind": "foliage_studio", "target": H, "parameters": {
              "operation": "PAINT_STROKE", "radius_m": 1.8, "density": 4.0,
              "path_points": [[-3.0, 0.0, 2.0], [3.0, 0.0, 2.0]]}}},)),
    Guide("agent_macros", "Agent Macros (deterministic zero-token replay & batch pipeline)",
          "Saves any verified AI tool sequence (scene programs, recipes, or map bakes) as a reusable parameterized "
          "macro outside the .blend file and replays it deterministically on selected meshes or 100+ asset folders at "
          "zero LLM token cost.",
          "Chat bar §1 or F3 > Agent Macros: a corner card to save the last verified AI sequence, run a saved macro "
          "on selected meshes, or batch-run it across an asset folder.",
          "angelo_scene_program operation batch_pipeline_flow with steps including RUN_MACRO and macro_name; or "
          "interactive operators bpy.ops.angelo.agent_macros_card, bpy.ops.angelo.macro_save_last, "
          "bpy.ops.angelo.macro_run, and bpy.ops.angelo.macro_batch_run.",
          paths=(('Render', 'Agent Macros'),),
          examples=({"operation": {"kind": "batch_pipeline_flow", "target": H, "parameters": {
              "input_files": ["assets/prop.glb"], "output_dir": "Exports/Macros",
              "steps": ["VALIDATE_BUDGET", "RUN_MACRO", "EXPORT_GLB"], "macro_name": "Game Asset Prep"}}},),
          menu=("agent_macros",), doc="features", heading="Agent Macros",
          requires=("angelo.agent_macros_card",),
          suggest="The person wants to save a verified multi-step AI workflow as a reusable zero-token button or "
                  "replay it across a batch of assets."),
    HAIR_CARD_STUDIO_GUIDE,
    REF_SANDBOX_GUIDE,
    *RIGGING_GUIDES,   # Rigging, motion and face-capture tools (feature_guide_rigging.py), in this place of the order.
)
