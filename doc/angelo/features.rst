.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

########################################
Angelo's features and where to find them
########################################

This page is for people who use Angelo. It says what each major feature does and how to reach it. Almost
everything starts from the **+ button in the chat bar**, Angelo's main menu, in Director and in Manual mode alike.
Video and rendering tools sit in two rows of their own there, **Video** and **Render**, each opening to its tools.
You can also ask the agent: "how do I link Unity?" or "can you turn on the engine link?" get an answer, and, where a
feature can be switched on for you, a card to approve.

Each section names the developer contract that describes the feature in depth.

.. contents::
   :local:

Game engine live link (Godot, Unity, Unreal Engine)
===================================================

Edit a game engine's models in Angelo. In the engine, choose **Edit in Angelo** on a model: it opens here. Godot
and Unity show every change live in their editor while you work; saving in Angelo updates the model in the engine.
Unreal Engine re-imports the model when you save (its live preview needs the separate Angelo Link Live source
plugin). One link serves all three engines.

**Set it up once per project:**

1. Chat bar :menuselection:`+ --> Share --> Game engine live link --> Add Angelo Link to a Godot project…`, or
   :menuselection:`+ --> Share --> Game engine live link --> Add Angelo Link to a Unity project…` or :menuselection:`+
   --> Share --> Game engine live link --> Add Angelo Link to an Unreal Engine project…` (also in **File > Export**).
   Choose the project's folder. Angelo copies its plugin into the project and turns the link on.
2. Finish in the engine: in **Godot**, enable *Angelo Link* in Project Settings > Plugins; **Unity** loads it by
   itself; in **Unreal Engine**, enable *Angelo Link* in Edit > Plugins and restart the editor.

**Every day:** the link stays on across launches until you turn it off (chat bar :menuselection:`+ --> Game engine live
link --> Turn off the live link`). The status bar, or Director's top bar, shows which model is linked and whether the
engine is connected.

**Angelo notices your engine.** When Godot, Unity or the Unreal Editor is open on your computer, Angelo shows a
small card once per engine offering to link it: **Link a project…** sets it up, **Not now** dismisses it for good.
Nothing connects unless you click. Angelo only checks which of these three editors is running; it never sends
your list of programs or any file path anywhere.

**Your own Three.js page.** The same link shows Angelo's edits in a web page you build with Three.js and Vite,
with your lights, shaders and game state left alone. :menuselection:`+ --> Game engine live link --> Add Angelo Link to
a Three.js project…`, choose the folder with ``package.json``: Angelo puts ``npm i -D @call-me-sensei/angelo`` on the
clipboard. Run it, add ``angeloLive()`` from ``@call-me-sensei/angelo/vite`` to the Vite config's plugins, and call
``live.track(gltf, url)`` on the models your page loads. Alt-click a model in the page to edit it here; saving writes
the ``.glb`` your page loads.

Contracts: :doc:`engine_link`, :doc:`godot_link`, :doc:`unity_link`, :doc:`unreal_link`, :doc:`web_link`.

Game physics for game engines
=============================

Mark what an object is to a game engine: **Properties > Physics > Game Physics**, or chat bar :menuselection:`+ --> Game
engine live link --> Game physics for the selected object…`. Choose a **Body** (Static, Rigid with its mass, Kinematic
or Trigger) and a **Shape** (box, sphere, capsule or cylinder fitted to the mesh, or sized by hand; convex hull; or the
exact mesh). **Collision Only** exports a mesh only as its collision shape. Every glTF export writes this as standard
OMI physics, which Godot 4.4 and newer import as physics bodies and collision shapes, so you no longer need name
suffixes such as -col or -rigid. The panel warns about setups an engine would import differently, such as a shape
animated inside its body.

Contract: :doc:`game_physics`.

Media Studio: AI images and 3D models
=====================================

Make images and 3D models from a description or reference pictures; results stay in your Media Studio library and
import into the scene with one click. 3D models come from Tripo, Meshy, **TRELLIS 2** or **Hunyuan 3D v3.6**.
TRELLIS works from pictures only (one image, or several views of one object). Hunyuan 3D v3.6 makes a model from a
description or from one image, textured with PBR materials or as bare geometry. Both appear in the 3D tab once a fal
key is connected (**AI Providers** > **Media generation** > **Add**, then **fal** in **Provider**). The estimated
price shows on the Generate button before anything is paid.

* Chat bar :menuselection:`+ --> Create --> Media Studio`, or :menuselection:`+ --> Create --> Workflows` to run a
  bundled workflow template (your own saved flows are in :menuselection:`+ --> Create --> Generation Flows`).
* The **Studio** button beside Chat in the top bar.
* Or ask the agent: it can generate and import for you, and shows the price on the card before anything is paid.

Video generation
================

Make a short video clip from a prompt, a still, a first and last frame, or a reference video. The models come
through **fal** (one key, many video models) or, for **Seedance**, through your **BytePlus ModelArk** key at about half
fal's price; every model picker shows its provider and the price per second.

* Chat bar :menuselection:`+ --> Create --> Video --> Video` (Media Studio's Video tab).
* Connect a key first: **AI Providers** > **Media generation** > **Add**, then **fal**, or **BytePlus** for
  Seedance, in **Provider**.

Contracts: :doc:`generative_studio`, :doc:`generation_flows`.

Generation Flows
================

Chain generation steps (an image, a 3D model, an upscale...) into a node-tree workflow that runs with one approval,
and reuse it: chat bar :menuselection:`+ --> Create --> Generation Flows --> New Flow`, or a template or one of your
saved flows on the same page.

Contract: :doc:`generation_flows`.

Goal mode
=========

Ask Angelo to keep going until the work is done: chat bar :menuselection:`+ --> Goal` adds a goal chip to your message,
or just say so ("don't stop until it matches the picture"). After every turn Angelo measures the goal (how closely the
outline matches an attached picture from one camera, a set of scene checks, or the agent's own judgment) and continues
on its own until it passes, stops improving, or its working time or spend runs out. The chip shows the score, the round
and the time used; click it to set the threshold and budget or to see every round. Stop goal on the chip, or the chat's
Stop, ends it; sending your own message pauses it until you press Resume.

Contract: :doc:`goal_mode`.

Plan mode
=========

Talk it through before anything is built: chat bar :menuselection:`+ --> Plan first`, or just say "let's plan first".
The chat becomes read only, so nothing in the scene changes, while the agent researches on the web, looks at the scene
and asks what it needs. It ends with a plan card: up to three approaches, each with its steps, risks and an estimate,
the one it recommends and its open questions. **Edit** puts an approach in the message box to change; **Go with this**
switches the chat to the setting shown under **Then** (Ask before changes, or Auto) and sends that approach, with
anything you typed, as your next message. Keep talking to revise the plan; afterwards the **Plan** chip keeps the chosen
approach in view and **Revise plan** starts planning again.

Contract: :doc:`plan_mode`.

Base meshes and hands
=====================

Start from one of Angelo's base meshes (chat bar :menuselection:`+ --> Start from --> Base meshes`; it is added when you
send your message), or choose **Work on hands** (chat bar :menuselection:`+ --> Rig --> Work on hands`) so the agent
starts from your rig's hands with Angelo's hand tools.

Contract: :doc:`hand_rigging`.

Photo to 3D model
=================

Turn a photo into a 3D model placed in your scene.

* Drag a photo from Finder or Explorer onto the 3D view and choose **Make a 3D model** on the card that opens
  (it also offers using the photo as a chat reference, a material or a picture).
* Or chat bar :menuselection:`+ --> Create --> Photo to 3D model…`; the model is placed at the 3D cursor.

Contract: :doc:`photo_drop`.

Render engines and AI render
============================

Choose how F12, Render Animation and render jobs draw your scene: **EEVEE** (fast), **Cycles Preview** (quick
path-traced check), **Cycles Final** (full quality; Cycles uses your GPU when it can), or **Unreal 5.9**
(``ANGELO_UNREAL``, Angelo's built-in RenderEngine bridge driving a local Unreal Engine 5.9 ``AgentEditor`` or
``UnrealEditor`` out-of-process over Metal, Direct3D 12 or Vulkan for real-time Lumen GI/Reflections and Path Tracer;
no Epic binaries are bundled — see :doc:`unreal_render`).

* Director's top bar: the engine button.
* Chat bar :menuselection:`+ --> Create --> Render Engine`.
* **Render** > **Render Engine**.

Render engine add-ons installed in Blender, such as **V-Ray**, appear in the same list with "Installed, not on in
Angelo yet": choose one to set it up, sign-in included, without leaving Angelo.

**AI render** restyles the scene camera's view into a finished picture in one priced click: chat bar :menuselection:`+
--> Create --> Render --> AI Render`, or **Render** > **AI Render…**.

Contract: :doc:`render_engines`.

Camera to video
===============

Make a video from your scene camera: **Make Video from This Shot** (an AI video from rendered frames) or **Video
from This Camera Move**; renders can also be written straight to MP4.

* Chat bar :menuselection:`+ --> Create --> Video --> Make Video from This Shot` or
  :menuselection:`+ --> Create --> Video --> Video from This Camera Move`.
* The **Render** menu, or **View** > **Cameras** in the 3D view.

Contract: :doc:`long_jobs`.

Angelo Library
==============

Ready-made models, materials and skies (HDRIs) to search and add to your scene.

* The search pill at the top centre of the 3D view, in Object Mode.
* Chat bar :menuselection:`+ --> Create --> Angelo Library`.
* **Browse Library Materials** in the Material properties and **Browse Library HDRIs** in the World properties.

Files from the web
==================

Give the agent a link to a texture, model, HDRI, image or sound and it brings the file into your project's
``assets/downloads`` folder (a temporary folder while the file is unsaved). A card first names the website, the size limit and the folder; nothing downloads until
you approve. The file's type is checked, and it is saved without being opened, run or imported.

* Ask in the chat, with the link.
* For free ready-made assets, chat bar :menuselection:`+ --> Create --> Angelo Library`.

Contract: :doc:`downloads`.

Bake every map at once
======================

Bake all of a material's maps (colour, roughness, metallic, normal...) in one job, as separate images or packed for
glTF, Unreal Engine or Unity: chat bar :menuselection:`+ --> Create --> Render --> Bake maps…`, or F3. Select several
low and high pieces named alike (``Crate_low`` and ``Crate_high``) to bake each from its own high mesh in one job, turn
on **One Texture Set for All** to put every object into the same maps, and add mesh maps for texturing (material ID,
curvature, thickness, object-space normal). Transmission, coat, sheen, specular and subsurface are baked too wherever a
material uses them. **Lighting and Node Maps** adds Cycles' lighting bakes (combined, shadow, and the diffuse, glossy
and transmission passes with their direct, indirect and colour parts) and the output of the node you made active in
the Shader Editor, each as a file of its own.

Contract: :doc:`long_jobs`.

Mark up a picture
=================

Show the agent what you mean on a picture: click a picture in the chat's message box, or chat bar :menuselection:`+ -->
Mark up a picture…` (the newest picture, or the 3D view as it is now). You can also use chat bar
:menuselection:`+ --> Inspect --> Lasso Target Area` to circle a region directly in the 3D view and pass both the
highlighted capture and its enclosed 3D objects and bounds to the agent. Draw with a pen, closed lasso, arrows,
ellipses, rectangles and text in six colours, pin numbered comments on a point or a region, add instructions and send.
The agent gets the marked picture, the original and every comment with its place. The same bar crops or scales the
picture.

Contract: :doc:`attachment_markup`.

Retopology
==========

Turn a scanned, sculpted or AI-generated mesh into clean quad topology that follows its shape and its sharp and
marked edges, as a new object: chat bar :menuselection:`+ --> Model --> Retopology`, **Properties** > **Mesh** >
**Remesh** > **Retopology**, or F3. It works on broken meshes (holes, loose parts, flipped faces, triangle soups), keeps
vertex groups, and can make the result exactly symmetric. Ask the agent ("retopologize this at about 8k faces") and it
runs the same tool as a background job.

Contract: :doc:`retopology`.

Render a region over the last render
====================================

Re-render only part of the picture over your last finished render, to check a small change without waiting for a
whole frame: chat bar :menuselection:`+ --> Create --> Render --> Render region`, **Render** > **Render Region Over Last
Render**, or the region pills in the render window.

Select Through
==============

Box, lasso and circle selection reach hidden elements too, as in X-ray, while the view stays solid (mesh Edit
Mode, paint masks and Particle Edit).

* The 3D view's header, beside X-ray; in Director, the top bar while you are in Edit Mode.
* The shading pie (Z).
* Chat bar :menuselection:`+ --> Inspect --> Select Through`.

Contract: :doc:`select_through`.

Scatter
=======

Place trees, rocks or any objects from your scene on a surface by slope, height, a painted mask and distance from
paths or buildings, in layers that keep out of each other's way: select the objects, then the surface, and choose
chat bar :menuselection:`+ --> Create --> Scatter` (or **F3** > **Scatter**). The result is a new object with plain
Geometry Nodes you can open and edit; density, seed, camera culling and viewport points are its modifier's inputs. With
a scatter active, the same row opens its card: add wind (a seeded sway with no keyframes, the same in every render
engine), or **Make Editable** to turn its instances into objects you can move or delete one by one.
Contract: :doc:`scatter`.

Camera Look
===========

Give the camera a lens and film look (vignette, glare, halation, a film grade, grain and bokeh shape) from a
preset: chat bar :menuselection:`+ --> Create --> Render --> Camera Look` (or **F3** > **Camera Look**). It works with
every render engine and shows in the viewport's camera view; **Clean** takes it off and puts back what it replaced.
Contract: :doc:`camera_look`.

Camera Autofocus
================

Keep the surface under a point of the camera's frame in focus, found again on every frame while you scrub, play and
render, with no keyframes: chat bar :menuselection:`+ --> Create --> Render --> Camera Autofocus`, or the camera's
**Depth of Field** > **Autofocus** panel. It focuses on the nearest surface the scene's render engine shows there
(Cycles skips what its camera rays pass, such as an Indirect Only collection, which EEVEE draws), and every frame
focuses the same however you reach it. **Bake Autofocus** turns it into keyframes, easing the focus from one subject to the next over the
**Rack Time**. Contract: :doc:`camera_look` ("Autofocus").

Sky and Sun
===========

A physical sky with the sun where it really is for a place, a date and a time (or sunrise, golden hour, noon,
sunset, blue hour), clouds and haze or fog, lighting EEVEE and Cycles alike: chat bar :menuselection:`+ --> Create -->
Render --> Sky and Sun` (or **F3** > **Sky and Sun**). It uses its own World; **Take Off** puts yours back. Contract:
:doc:`sky_atmosphere`.

Place Light, Light Rig and Lights
=================================

Point at a surface and the light goes where its highlight, its light or a shadow lands there: chat bar :menuselection:`+
--> Create --> Render --> Place Light` (wheel: distance, keeping the light on the point; Ctrl+wheel: power; Shift+wheel:
size; Tab: mode). **Lights** lists every light and the World to solo, turn off, or change power and colour, and adds
key, fill and rim lights placed for the camera (**Light Rig**). Contract: :doc:`light_tools`.

Tension maps
============

See where a deforming mesh stretches (red) or squashes (blue), live in the viewport, and use it in materials: chat
bar :menuselection:`+ --> Inspect --> Tension Map`, or **Add Modifier** > **Edit** > **Tension**.

Flesh
=====

Flesh that squashes and bulges at bending knees, elbows and hips, and gives way to a chair, a hand or another body
pressing into it, from the pose alone: chat bar :menuselection:`+ --> Rig --> Flesh` on a posed character, with the
objects that press into it selected too; every setting is on the **Flesh** modifier. Ask the agent ("make her thigh
squish against the chair") and it sets it up the same way. Contract: :doc:`flesh`.

Loops (LoopTools tools)
=======================

Blender's built-in versions of the LoopTools tools, together and under the names LoopTools used: **Bridge**,
**Circle**, **Curve**, **Flatten**, **Gstretch to Annotation**, **Relax** and **Space**. In mesh Edit Mode:

* right-click: **Loops**, at the top of the menu, where LoopTools put its own;
* **Edge** > **Loops**, the Edge menu's last entry, so F3 search finds each tool by its LoopTools name ("Relax",
  "Gstretch").

Each item runs Blender's own operator, the same one **Mesh** > **Transform** offers under its longer name. LoopTools'
Loft has no built-in equivalent; Bridge is the closest. Source: ``angelo_agent/loops_menu.py``. Both places are fixed
ranks in ``angelo_agent/menu_sections.py``, so Angelo's other items in these menus (Edit Bevels in Edge) stay inside them.

Splats to meshes
================

Turn Gaussian splats (imported with **File** > **Import** > **PLY**) into meshes you can use: select the splats and run
**Splats to Mesh** (chat bar :menuselection:`+ --> Model --> Splats to mesh`, or F3). **Collision** makes a closed,
light mesh within a triangle budget for physics and game engines; **Visual** makes a finer mesh coloured from the
splats. Faint splats floating off the captured surface are left out, judged against the capture's own density. The
splats themselves are not changed. **Export Splats (.ply)** writes splats back in the format other splat tools read.
For UV-textured adaptive animated Mesh-to-3DGS, triangle-bound splat rigging (including rigging captured 3DGS scans),
density heatmaps, splat optimization, and 4DGS SPZ/PLY sequence export, see **Animated Mesh-to-3DGS & Triangle-Bound
Splats** below (:doc:`gsplat_rig`).
Source: ``angelo_agent/splat_mesh.py``.

A collision mesh always fits its triangle budget, stays closed and never passes through itself
(``angelo_agent/splat_budget.py``). Walls and other features at least about the splats' spacing across are kept: a
closed room keeps every wall wherever the voxel grid falls, and a result that has lost part of the capture is refused
(each splat must lie within its own radius plus half a voxel of the surface, judged against the finest surface,
which keeps everything). When thinning it would make a thin wall's two sides cross, or lose part of the capture, the
mesh is rebuilt a little coarser instead, then refined toward finer voxels only while that brings it measurably closer
to the splats, and no closer than the splats' own size. If a result were ever over the budget, or missing part of the
splats, the operator says so.

Thin walls sit about a splat radius off on both sides, so a sparse capture of a large space fits looser than a dense
one (a 20 m floor plan from 60,000 splats has splats about 0.3 m across), and a large flat space at the default
budget sits further off than with more triangles. For tighter collision, raise the triangle budget or capture more
densely: a 20 m floor plan of six rooms with 15 cm interior walls, from a million splats, stays well within 2% of its
size at about 18,000 triangles.

On a test machine a million splats take about 20 s (an object shaped like a sphere, or a 20 m floor plan, 5,000
triangles) and about 1.5 GB of memory; 60,000 splats take a few seconds. A later release narrows the costly part to the
thin or enclosed places that need it. A Visual mesh of a million splats takes about 4 s and 0.9 GB, and has about
1.3 million triangles.

Collision hulls for game engines
================================

Give a mesh collision a game engine reads: chat bar :menuselection:`+ --> Model --> Collision hulls` (F3: **Fit
Collision Hulls**). A concave mesh gets several convex hulls, so a doorway stays open and a bowl stays hollow; each
engine's export writes them its way (Unreal ``UCX_``, Unity MeshCollider, Godot OMI or name suffixes).

Contract: :doc:`game_physics`.

UV checker
==========

Show a checker pattern on your models to spot UV stretching and uneven texel density: chat bar :menuselection:`+ -->
Inspect --> UV Checker`, Director's top bar, or **View** > **Toggle UV Checker**.

UV inspection
=============

See where a UV layout will go wrong before you bake or paint: in the UV editor, **Overlays** > **UV Inspection**, or
chat bar :menuselection:`+ --> Inspect --> UV Inspection`. Faces that overlap other faces turn red, faces closer to
another island than the padding your texture size and mip levels need turn cyan, mirrored faces are hatched violet and
islands outside their tile are hatched yellow, with a count beside each and a button that selects them. Islands
stacked exactly on top of each other on purpose are not counted as overlaps. It checks every object you are editing
together, so parts sharing one texture are checked against each other, and it stays fast on meshes with hundreds of
thousands of faces.

Shape Cut
=========

Draw on a surface to cut it: chat bar :menuselection:`+ --> Model --> Shape Cut`, or F3 > **Shape Cut**. Hover a face,
drag a box or circle (click corners for a polygon, or hold and draw freehand), then move the mouse to set the depth and
click. The shape snaps to a grid lined up with the face's edge. Keys 1 to 6 choose Cut, Union, Intersect, Slice, Inset
or Panel; T cuts all the way through. Every cut stays live: select its wire cutter to move or scale it, or delete the
cutter to undo the cut. Ask the agent for the same thing in words, such as "cut a 2 cm vent grid into this panel".

Edit Bevels
===========

Change the bevels already in a mesh, whoever made them: chat bar :menuselection:`+ --> Model --> Edit Bevels`, or in
Edit Mode **Edge** > **Edit Bevels** / **Remove Bevels** and **Select** > **Select Bevels**. Angelo finds the chamfers
and fillets by their shape (the Bevel tool's, a CAD import's or a generated model's) and rebuilds them: drag to change
the width, scroll for more or fewer segments, press P and drag for the profile, click to keep. **Remove Bevels** turns
them back into sharp edges; the corners where bevels meet are rebuilt too. In Edit Mode it works on the bevels
touching the selection, or all of them when nothing is selected. Ask the agent in words, such as "make these bevels
rounder" or "remove the chamfers from this model".

Insert Detail
=============

Set a detail into a surface: place the detail (a vent, a bolt, a button, a panel) where it goes, with its local Z
pointing out of the surface, select it, make the surface active, then chat bar :menuselection:`+ --> Model --> Insert
Detail`, or **Object** > **Insert Detail**. The detail bends with the surface's curve, becomes one solid with it, and
the surface around it keeps its old shading, so the seam does not show. Ask the agent in words, such as "put this vent
into the tank's side".

Decals
======

Put labels, panel lines, bolts, vents and wear on any surface without UVs: chat bar :menuselection:`+ --> Model -->
Decals`, or F3 > **Decals**. Pick one in the card, choose **Planar** or **Conform Wrap** (with Wrap Angle, Crease Stop
and Facing Fade controls remembered across the session), and click surfaces to place it with a live conforming preview;
the wheel sizes it, Ctrl+wheel turns it, C or W toggles Planar/Conform, ``[``/``]`` adjusts angle, Shift+``[``/``]``
adjusts crease stop and Alt+``[``/``]`` adjusts facing fade. A decal follows the surface's curve and shades like it, and
the surface itself is never changed. Move, turn or scale a decal with G, R and S: it fits itself to the surface where it
lands. In **Properties > Object > Decal**, fine-tune Projection, Facing Fade, Own-Finish **Roughness** and relief
**Normal Strength**, inspect live stretch telemetry (with one-click **Switch to Conform Wrap** on curved surfaces), or
**Bake into Textures** to write decals into the host's maps for a game engine or the web. Ask the agent in words, such
as "wrap hazard stripes around this pipe with 20 degree facing fade and matte finish".

Your own pictures make decals too: drop one or many PNG, JPEG or OpenEXR files on a model and choose **Use as decals**,
or open the card's **Your Pictures** group and **Add Pictures…**. Angelo works out where each picture shows (its transparency,
or the ink on a paper scan) and sizes a batch at one pixel density; a picture can also be a relief or a normal map.

UV Layout
=========

Unwrap and pack the selected meshes for one texture: chat bar :menuselection:`+ --> Model --> UV Layout`, or F3 > **UV
Layout**. Choose the texture size, an optional texel density in pixels per metre (extra UDIM tiles are added when the
parts do not fit one), how many mip levels the padding keeps clean, whether to unwrap first, stack identical parts,
give each material or object its own tile, and how many extra layouts to search. Pack Islands has the same **Search**
setting. Ask the agent in words, such as "unwrap and pack this for 2K at 10 px/cm".

Pixel Art
=========

Turn a model into pixel art: chat bar :menuselection:`+ --> Model --> Pixel Art`, or F3 > **Pixel Art**, opens a card.
Choose the pixel size (how many pixels cover a metre of the model), a palette or one made automatically from the model's
look, and how many colours it has, then **Make Pixel Art**. Every face gets texels of the same size on the texture's
grid, the model's current colours are baked in and reduced to the palette, and the texture shows each texel as a crisp
square. Then paint with the **Pixel Pencil** in Texture Paint (also in the Image Editor): it paints whole texels with
the palette's colour, fills an area of one colour, and Ctrl-click takes a texel's colour. **Export Pixel Art Texture**
saves the picture, scaled by whole texels, with its palette for Aseprite, Krita or GIMP. Ask the agent in words, such
as "give this model an 8-bit look with a 24-colour palette".

Stylized Hair
=============

Draw hair guide curves directly in the 3D view with live endpoint snapping and optional scalp surface attachment,
bridge curves into quad-strip hair walls (**F**), extrude tapered stylized volume thickness (**E**: Diamond, Crescent,
Flat Ribbon or Oval profiles), attach 3D floating Drawing Panels to constrain stroke depth, sweep modular link-based
quad braids along curves, lock an armature pose while authoring and map authored hair back into rest-bind space via
exact linear-blend skinning inverse matrices (**Pose Lock**), and apply customizable EEVEE Next and Cycles anime hair
highlight shaders: chat bar :menuselection:`+ --> Model --> Stylized Hair`, or **F3** > **Stylized Hair**.

For strand painting, choose **Hair Texture** on the card or use **F3** > **Hair Texture**. Draw a boundary
across a lock to fill the tip or root, clip brush strokes to another layer, or vary a gradient by strand.

Contract: :doc:`stylized_hair`.

Garment Studio
==============

Draft clean all-quad tailored clothing directly on any avatar body from arbitrary custom multi-panel 2D pattern
graphs (**2D Pattern CAD Editor** with gridded millimeter canvas, mannequin silhouette underlay, upward grainlines,
Point/Edge/Guide/Grid snapping, internal stitch lines, color-coded paired seams, snapshots, and 11-panel multi-fabric
templates) or 13 parametric 2D pattern blocks (tees, collared shirt, hoodie, open blazer, pleated and A-line skirts,
tailored and cargo trousers, dress, scarf, cape and harness straps) with 6 size charts and DXF-AAMA/SVG import-export,
extract pattern-free procedural body shells with sewing-driven gathered folds (**Gather & Sew**: ``SEW_GATHER_FOLDS`` with ``AUTO``/``SKIRT_GATHER``/``BRIDGE_RIMS``/``SURFACE_TUCKS``, watertight ``BRIDGE_FACES`` seam finish, and 1-click **Stage for Live Drape**), zippers/rips/pockets, retopologize 2D flat panels, or draw custom 3D
panels directly on the avatar surface with live L/R mirroring (**Draw Panel**). Sew pattern seams (with elastic
shrinkage, intentional ``planned_ba_ratio`` gathering with gather-safe welding, unilateral tension-only loose-edge sewing springs with progressive seam ramping and ``angelo_sew_thread`` preservation in Live Drape and Deformable Physics, seam puckering, physical buttons, and dynamic zippers) and simulate directional Warp/Weft/Shear Linear or
Non-Linear Kawabata (KES) multi-fabric cloth, soft bodies, hair, or volumetric meshes on native Apple Metal GPU /
NVIDIA CUDA / Accelerate AMX / portable C++17 with the bundled 113K learned optimizer and live 2D↔3D GPU draping,
refine folds into clean game-ready quads with Dynamic Wrinkle & Tension Maps, 1:1 metric + packed UVs, proxy-blended
smooth normals and Seam AO, and finish with clamped rolled hems, structured collars, seam piping, rigid hardware
(buttons, zipper pulls, buckles), stylized fabric shaders and weighted outlines: chat bar :menuselection:`+ --> Model
--> Garment Studio`, or **F3** > **Garment Studio** / **2D Pattern CAD Editor**.

Contract: :doc:`garment_studio`.

Character Precision
===================

Draw clean surface-snapped quads directly over any high-poly sculpt with live L/R symmetry, ``L`` loop insert, ``E``
boundary strip extend, and surface-locked relax (**Manual Retopo**), fit edge loops smoothly onto surrounding surface
curvature (**Set Flow** / **Flow Connect**), push-pull faces with automatic wall welding and internal face cleanup
(**Smart Extrude**), bake posed joint correctives into rest-space Shape Keys driven by smooth multi-axis quaternion
RBF interpolation with 1-click L/R mirroring (**Pose-Space RBF Correctives**), and load orthographic reference planes
or score silhouette accuracy across five views with 3D **IN**/**OUT** gap markers and audit sheets (**5-View Reference
Audit**): chat bar :menuselection:`+ --> Model --> Character Precision`, or **F3** > **Character Precision**.

Contract: :doc:`char_precision`.

Quick Helpers
=============

Press **Shift+Q** over the 3D view for the Quick Helpers wheel, or chat bar :menuselection:`+ --> Model --> Quick
Helpers`. Point at a pill and let go of the keys, or let go first and click. **Set Down** brings the selected assemblies
straight down onto whatever is below them (the floor where nothing is); **Origin** puts the origin at the bottom, the
center, the selected points, the 3D cursor or the world origin without moving anything; **Line Up** lines objects up
with the one you clicked last, puts them on top of it, matches its rotation or spaces whole assemblies evenly. **Tidy Mesh** merges
compatible doubled points, removes duplicate faces, keeps loose guides by default and turns faces outward.
**Mirror Across** mirrors across the active object or the world. **Add Modifier** adds a modifier to every selected
mesh, sized to each. **Organize** makes a collection from the selection, shows one collection alone and copies
materials or modifiers. **Save Version** saves an existing working file and keeps a numbered copy on disk.
If Blender shows a Save confirmation, finish saving there and run **Save Version** again.
Undo applies to the scene helpers.
Save Version's files stay on disk after Undo. The agent can call the same scene operators
("set the chairs down on the floor", "tidy this imported mesh").

Detail Kit
==========

Add hard-surface detail and cables in a few clicks: chat bar :menuselection:`+ --> Model --> Detail Kit`. **Panels**
splits a mesh's faces (all, selected or the top ones) into panels, raises or recesses some and adds greeble pieces;
**Cables** hangs sagging cables or runs pipes between the selected objects; **Pieces** adds screws, bolts or rivets
along the faces' edges, a grille of holes, slots or mesh, or quilted cloth with stitches; **Node groups** adds the
kit's node groups to the file so they appear in Add Modifier. Everything is seeded and stays a modifier you can change. Ask the agent in
words, such as "add sci-fi panel detail to the top faces", "rivet the edges of this hull plate" or "quilt the
seat's top".
Contract: :doc:`detail_kit`.

Rigging: Rig from Markers, retarget, game rigs and IK
=====================================================

Chat bar :menuselection:`+ --> Rig` holds the rigging tools, :menuselection:`+ --> Rig --> Work on hands` among them.
**Rig from Markers** rigs a standing character (A or T pose) on Rigify: it finds the joints on the mesh and shows them
as markers you can drag (M mirrors left and right), then Enter builds the rig and skins the mesh to it. The rest work on
any humanoid armature by the role each bone plays, whatever its bones are called: **Retarget animation** copies the
other selected rig's animation onto the active one; **Make game rig** makes a deform-only copy named for Unreal Engine,
Unity or Godot, with every action baked and one root; **Root motion** moves the hips' travel onto the root bone or keeps
the clip in place; **Export clips** writes one clip per action, the way each engine imports them; **IK controls** adds
hand and foot effectors with elbow and knee poles, and **Switch IK/FK** moves the limbs between them, keeping the pose.
F3 > **Pose Body** poses the whole body from where the hands, feet, head or hips should be, within a human range of
motion and balanced over the planted feet. The agent runs the same operators. Details: ``doc/angelo/rigging.rst``.

Motion from Words
=================

Describe what your character does, step by step ("a person walks to the door", then "waves with the right hand"),
and the motion is made on this computer's NVIDIA graphics card and put on your rig as a new action: chat bar
:menuselection:`+ --> Rig --> Motion from Words…`, or F3. Select a curve to walk along, or an object to walk to, with
the character. Your previous action is kept, and the card says whether the feet stay planted and the character arrives
where you asked. The first time, the card downloads the models after you accept their licences (Built with Meta Llama
3). Ask the agent ("make her walk to the door, then wave") and it starts the same job.

Pose Connector
==============

Select a rig or its mesh and open :menuselection:`+ --> Rig --> Pose Connector…` or use F3.
Pose the character with its existing controls, capture each pose, and choose the timing and easing
of each transition. **Connect Poses** creates a new editable action and keeps the previous one.
Use **Load Action Poses** to revise a saved sequence. Select the destination pose to key a correction
in that transition. On supported humanoid gaps, **Refine Gap** and **Reroll Gap** generate variations
between the same two poses. See :doc:`ai_motion`.

In-between
==========

Key your character's pose at two frames (0.57 to 1.9 s apart) and Angelo fills the motion between them, carrying on
from the motion before and into the motion after: chat bar :menuselection:`+ --> Rig --> In-between…`, or F3. The card
picks the keys around the playhead; nudge either one a frame at a time. Only the frames between the two change, and
the pose at both frames stays exactly yours; your previous action is kept. It runs on this computer's processor
(Windows, Linux, or a Mac with Apple silicon on macOS 14 or later) and takes about a second. Ask the agent ("fill
frames 30 to 55") and it starts the same job.

Contract: :doc:`ai_motion`.

Face expressions and capture
============================

Chat bar :menuselection:`+ --> Rig --> Face Expressions` makes the 52 standard expression shape keys, under the names
Apple's ARKit face tracking uses (``eyeBlinkLeft``, ``jawOpen``, ``mouthSmileRight`` and the rest), on the selected face
mesh and on its eyeball, teeth and tongue meshes. It first places markers on the eyes, nose, mouth corners, lips, chin,
brows and jaw hinge, each saying on its card whether it was found on the mesh or placed by proportion; move any that
are off, then **Make Expressions**; the card then shows the checks (every shape moves, sides mirror, nothing folds,
only the face moves). **Face Controls** adds a board of controls beside the face that drive the keys. **Face Capture** keys a recorded face-tracking take (a CSV file with ARKit
names, as phone face-capture apps record) onto any face whose shape keys carry those names, in any spelling. **Live
Face Capture** streams a phone's face tracking (Live Link Face, iFacialMocap or a VMC app on the same network) onto
the face as it happens, and records it to keys. Markers are found on whole characters too (the head above its neck,
arms, collars and long hair left out) and on imported glTF and FBX meshes. The agent runs the same operators; going
live is the person's own click. Details: ``doc/angelo/face_expressions.rst``.

Animation layers
================

Chat bar :menuselection:`+ --> Rig --> Animation Layers` opens the **Animation Layers** panel in the 3D view's sidebar
(also in the Dope Sheet's and the Graph Editor's sidebars). Each layer of the active object's animation blends onto the
ones below it: **Offset** adds a motion on top (offsets from rest; rotations compose and scale multiplies), **Replace**
overrides by the layer's influence. Set each layer's influence, mute it or solo it; the selected layer is the one
keys go into and the Dope Sheet and Graph Editor show, and keying it gives exactly the pose you set, whatever the
other layers do. **Merge Down** bakes a layer into the one below and **Merge All** bakes them all into one, without
changing how the animation plays. Ask the agent in your own words to add, mute or merge a layer. Details:
``doc/angelo/animation_layers.rst``.

Rig check for a game engine
===========================

See whether a rigged character fits Unreal Engine, Unity or Godot before you export it: chat bar :menuselection:`+ -->
Inspect --> Check a rig for a game engine`, or F3 > **Check Rig for Game Engine**. The card says, for the engine you
choose, whether its bone names and hierarchy match (and for Unreal, whether its IK Retargeter would set itself up), and
checks the root bone, rest pose, axes, transform, constraints and weights, each with its fix. The agent runs the same
check (``engine_skeleton.rst``).

Engine export and the native FBX import
=======================================

Export for Unity, Unreal Engine or Godot from **File > Export > Game Engine (.fbx, .glb)** or from the chat bar's
:menuselection:`+ --> Inspect --> Export for a Game Engine`. Angelo uses the engine's preset, then reads the file back
and reports what changed in the export. The agent can run the same export after you approve it.

For a connected humanoid take, **File > Export > Procedural Motion (.zip)** saves the motion and a player
for Unity, Unreal Engine or Godot. Use the matching character to adjust travel, foot placement and poses
at runtime. See :doc:`engine_export` for setup.

In **File > Import > FBX**, choose **Bone Orientation** to control whether imported bones point at their children or
keep the file's joint axes. See :doc:`engine_export` and :doc:`fbx_io`.

VRM Avatar Export
=================

Create, import, preview, validate, bake, and export humanoid avatars as verified **VRM 1.0** or **VRM 0.x** (``.vrm``)
files plus **VRM Animation** (``.vrma``) clips natively across macOS, Windows, and Linux without third-party add-ons:
drag-and-drop ``.vrm``/``.vrma`` into the 3D Viewport, chat bar :menuselection:`+ --> Inspect --> VRM Avatar Export`,
**File > Import/Export > VRM (.vrm)** and **VRM Animation (.vrma)**, **Add > Armature > VRM Humanoid**, or
**3D Viewport sidebar (N) > VRM**. Angelo ships a 1-click canonical 55-bone T-pose VRM Humanoid starter, idempotent
multi-ecosystem bone auto-mapping (VRoid, Mixamo, Rigify, UE5, Godot, MMD, and ``vrm_addon_extension``), 18 preset +
ARKit 52 Perfect Sync expressions with baseline-preserving preview & Solo toggles, lossless **MToon** round-trip on
VRM 0.x/1.0 import/export with reactive dual **EEVEE NPR / Cycles Toon** shaders (including alpha cutout/blend, base
tint, emissive, shading shift, and UV animation), per-joint SpringBone overrides with non-destructive Action-layer
baking and cached 3D collider gizmos, transactional ``.vrma`` import/export (bones + expressions + LookAt),
non-destructive normalization, preflight validation, and binary read-back verification. Agents drive the full workflow
via typed ``vrm_studio_ops`` in ``angelo_scene_program``, headless ``angelo_import_file`` / ``angelo_export_file`` /
``asset_import`` / ``asset_export``, ``angelo_engine_export`` (``format: "VRM" | "VRM0" | "VRMA"``), and MCP guide
``angelo://guides/vrm-vrma``.

Under **File > Export**, Angelo also adds five zero-dependency formats missing from stock Blender 5.x:
**3D Manufacturing Format (.3mf)**, **COLLADA 1.4.1 (.dae)**, **AutoCAD DXF (.dxf)** (3D and 2D orthographic
projections), **X3D Extensible 3D (.x3d)**, and **MikuMikuDance (.pmx)**.

Contracts: :doc:`vrm_export`, :doc:`extra_exports`.

Anime & Stylized
================

Style meshes with 2-, 3- or 4-band cel shaders (**EEVEE Cel**, **NPR Light**, **Cycles Toon**), inverted-hull ink
outlines (**Thin**, **Medium**, **Bold**), ellipsoidal face normals (**Modifier** or **Bake Apply**), Grease Pencil v3
Line Art, stylized hair strands and 3-point anime lighting from a non-modal corner card in the 3D view: chat bar
:menuselection:`+ --> Create --> Render --> Anime & Stylized`, or **F3** > **Anime & Stylized**. Outlines and **Cycles
Toon** work in both EEVEE and Cycles; choosing an EEVEE-only style while Cycles is active displays a non-blocking
warning banner.

For **Swept Fur**, **Plush**, **Velvet**, **Opal** or **Hammered Metal**, select a mesh in Object Mode
and choose :menuselection:`Material Properties --> Surface Effects`. The removable effect covers the active
material slot. View the result in **Material Preview** or **Rendered**.
For a UV-mapped animated character choose **Real-Time Fur** in the same panel. The
shader preserves the mesh and exports as a textured coat with :doc:`engine_export`.

Contract: :doc:`anime_toolkit`.

Hand Grab
=========

Wrap a rigged character's **Left**, **Right** or **Both** hands cleanly around one or more selected prop meshes, resolve
interpenetration or release a grasp from a non-modal corner card: chat bar :menuselection:`+ --> Rig --> Hand Grab`, or
**F3** > **Hand Grab**. Choose surface clearance (**Flush**, **1 mm**, **2 mm**, **4 mm**), **Thumb opposition** and
**Multi-frame animation**, and read back wrapped digits and maximum penetration in millimetres after each apply.

Contract: :doc:`hand_grab`.

Shape Key Toolkit
=================

Inspect the active mesh's shape keys (total, category breakdown, driven and locked counts), sync body shape keys onto
selected clothing or secondary meshes (**Link Drivers**, **Copy Values**, **Unlink**), dry-run preview and clean up
empty keys, duplicates and broken drivers while protecting driven and locked keys, sort keys by category, zero all
values, and save or load JSON presets from a non-modal corner card: chat bar :menuselection:`+ --> Rig --> Shape Key
Toolkit`, or **F3** > **Shape Key Toolkit**.

Contract: :doc:`shape_keys`.

Clothing Refit
==============

Refit any garment mesh onto any humanoid avatar body without conversion profiles: automatically align proportions and
A-pose/T-pose rest differences, relax cloth over the body with XPBD physics and BVH clearance while preserving rigid
trim islands, repaint smoothed 4-bone weights, scan and repair multi-pose movement clipping (rest-space push,
pose-driven corrective Shape Keys, or covered-body masks), and export non-destructive Shape Keys and coordinated avatar
toggles from a non-modal corner card: chat bar :menuselection:`+ --> Rig --> Clothing Refit`, or **F3** > **Clothing
Refit**.

Contract: :doc:`clothing_refit`.

Takes & Overrides
=================

Store multiple non-destructive scene variations (camera, world lighting, AgX look, collection visibility, clay or
custom material overrides, frame range, and Cycles/EEVEE render presets) in one file, switch takes cleanly without
override bleed, and batch-render all marked takes from a non-modal corner card: chat bar
:menuselection:`+ --> Render --> Takes & Overrides`, or **F3** > **Takes & Overrides**.

Contract: :doc:`takes`.

Light Mixer & Gobos
===================

Split scene lights and World into Cycles Light Groups wired into a live non-destructive Compositor mixer, adjust
per-light EV exposure, color tint, solo, and mute without re-rendering, bake mixer edits back into live lights with
**Push to Scene Lights**, and attach 8 procedural Gobo / real ``IESNA:LM-63-2002`` IES shader projection profiles from
a non-modal corner card: chat bar :menuselection:`+ --> Render --> Light Mixer & Gobos`, or **F3** > **Light Mixer & Gobos**.

Contract: :doc:`light_mixer`.

Animator Pack
=============

Switch bone parent/constraint spaces across frames with zero world-space pop, prevent straight-limb knee and elbow
popping in real time via C-driver **Live Soft-IK** + **Limb Extension HUD** or bake-fix across legs and arms
(mid-clip IK/FK auto-segmentation, optional micro-jitter damping, ``BASE`` or non-destructive ``OFFSET_LAYER`` in
``DENSE``, ``KEYFRAMES_ONLY``, or ``CURRENT_FRAME`` mode), switch and rotate around persistent **Pose-Mode Multi-Pivot
Banks** (mesh-aware heel/ball/toe/edge presets + ``SPARSE_FIT`` minimal-key bake) or live multi-pivot chains,
apply per-bone/collection masks to Blender 5.3 Action Layers, pick and drag 3D Motion Trail keyframe knots in the
viewport, capture 3D onion-skin Mesh Ghosts, open the cross-platform **Motion Video Reference Deck** (**Ref Deck** tab),
select controls from an auto-generated 2D Rig Picker, pose hands with **Live Tactile Hand Feel**, and pose characters
interactively with **Full-Body Puppet Posing** and the **Viewport Pose Tweener** via a non-modal corner card: chat bar
:menuselection:`+ --> Rig --> Animator Pack`, or **F3** > **Animator Pack**.

Contract: :doc:`animator_pack`.

Volume, Array & Metric UV
=========================

Combine meshes with live non-destructive Geometry Nodes Volume Builder SDF CSG + smooth/dilate/erode, generate live
non-destructive or baked Grid/Radial/Spline/Phyllotaxis Parametric Arrays with seeded jitter, calibrate UV islands to
exact 1:1 Real-World Map Size in meters (with automatic metric box UV projection), and snap objects in 2.5D with a
locked work-plane axis from a non-modal corner card: chat bar
:menuselection:`+ --> Model --> Volume, Array & Metric UV`, or **F3** > **Volume, Array & Metric UV**.

Contract: :doc:`volume_array`.

Custom Shelves & Guide
======================

Pin allowlisted modeling, rigging, and lookdev operators onto JSON-persisted Custom Shelves and an 8-slot dynamic
Radial Pie Menu, and translate standard 3D workflow concepts and shortcuts into Angelo paths with the built-in
Workflow Migrator Coach from a non-modal corner card: chat bar
:menuselection:`+ --> Model --> Custom Shelves & Guide`, or **F3** > **Custom Shelves & Guide**.

Contract: :doc:`shelves_migrator`.

Web export and live browser preview
===================================

A web-ready .glb for Three.js with its size budget, and a browser preview that updates after every change: chat bar
:menuselection:`+ --> Share --> Web export` or :menuselection:`+ --> Share --> Live browser preview`, and
**File > Export**.

Contract: :doc:`web_export`.

Rules
=====

Instructions Angelo follows in every request, written once: for this project (saved in the file) or for all projects
(kept on this computer). Rules that came with someone else's file wait until you review them: chat bar :menuselection:`+
--> Rules…`.

Contract: :doc:`agent_chat`.

Attach a picture or file
========================

Give Angelo a picture, text, a PDF or a 3D model to work from: chat bar :menuselection:`+ --> Image or file…`, or drop
files on the chat. Pictures go to the agent with your message. When you ask for an attached file in the scene (a
reference picture to model over, a texture, a camera background, an imported model), Angelo brings it in itself: a
picture is packed into your file, a model (GLB, FBX, OBJ, USD, STL or PLY) goes into a new collection, each one Undo
step, and nothing in the file runs. A .blend is never brought in this way. If the agent can't see or use a file, it says
so before working from it.

Contract: :doc:`agent_chat` ("Using an attachment in the scene").

Folder as context
=================

Let Angelo read a folder of yours in one chat, such as a game project or a folder of references. It only reads it,
never changes it, and the model never sees where it is on your computer: chat bar :menuselection:`+ --> Folder as
context…`; the chat's card names the folder, with **Remove**.

A picture or model in an attached folder can go into the scene too: Angelo brings in a copy and uses it.

Contract: :doc:`agent_chat`.

Session continuity and Continue in New Chat
===========================================

Reopen your ``.blend`` file after a crash, **Recover Auto Save**, or **Recover Last Session** and Angelo keeps your
chat attached — even if the file had never been saved in Angelo yet, or another chat saved it in the meantime. When
you switch files, open an Auto Save copy, or want a clean thread without losing progress, **Continue in new chat**
starts a fresh chat on the open file with a redacted summary of your requests, Project Brief, active goal, planned
steps, and any cut-off turn while dropping stale handles, folder grants, attachments, and script consent, and requires
the agent to inspect the live scene before editing.

Reach **Continue in new chat** from the Conversations popover, the live recovery banner on waiting or unsaved chats,
document notice cards, Chat Settings, or the Chats menu. You can also reach it from chat bar :menuselection:`+ -->
Share --> Apps and settings --> Continue in new chat`.

Contract: :doc:`agent_chat`.

Learn: how to do it yourself
============================

See how to do by hand what Angelo just did, when you want to. Learn is off until you turn it on for a chat, and
until then nothing of it shows. With it on, under each step Angelo makes is the command a person would use, the keys
for it in **your** keymap, where it is in the menus, the settings Angelo used and the mode it needs. Angelo reads all
of it from the app as it is on your computer, so a key you have rebound, another keymap or another language shows as
yours. Where there is no single command for what Angelo did, the step says so.

* Chat bar :menuselection:`+ --> Learn` (at the bottom of the menu), then **Teach me as you work** on its card: the
  steps of your latest request open by themselves with their how-to, and opening an earlier step shows its how-to too,
  in that chat. It is your choice per chat, and it changes nothing about how Angelo works.

A step Angelo made with a script has no card: the script is what it did.

Contract: :doc:`learn_mode`.

Foliage Studio
==============

Paint multi-species foliage across any visible mesh or turn a single plant photo into a game-ready paintable 3D plant
asset directly inside Angelo. Built natively on Angelo Scatter's C++ ``SpacingGrid`` and Geometry Nodes instancing:

* **6-mode interactive brush** in the docked 3D Viewport ``Foliage`` sidebar (``N``): **Paint** (multi-species Mix %
  sliders), **Erase** (including Erase-to-Target-Density), **Single** (drag to yaw & scale hero stamps), **Fill**
  (whole surface or Terrain Erosion masks), **Select** (click/lasso + ``G``/``R``/``S``/Snap/Delete), and **Reapply**
  (update scale, alignment, Z-offset, or relax clumps).
* **Photo-to-Foliage** (Generate tab): 5-step pipeline from one photo to curved quad botanical mesh with border-seeded
  flood-fill cutout alpha, defringed PBR + two-sided backlit translucent shader, ``wind_mask`` attribute, optional
  decimated LOD1/LOD2 chain, optional connected AI atlas / 3D volumetric buds (with explicit cost confirmation), and
  one-click save/re-import in **My Foliage Library**.
* **Programmatic & agent access**: typed native actions ``foliage_studio`` and ``foliage_generate``, plus headless-safe
  ``angelo.foliage_stroke``, ``angelo.foliage_species_op``, ``angelo.foliage_edit_op``, and ``angelo.foliage_generate``.

Chat bar :menuselection:`+ --> Model --> Foliage Studio`, :menuselection:`Angelo --> Foliage Studio`, or :kbd:`N` >
**Foliage**.

Contract: :doc:`scatter` ("Foliage Studio").

Jewelry Studio
==============

Model, set, inspect, render, and prepare fine jewelry for wax/resin 3D printing and lost-wax casting at millimeter
scale: chat bar :menuselection:`+ --> Model --> Jewelry Studio`, :menuselection:`Angelo --> Jewelry Studio`, or
**F3** > **Jewelry Studio**.

* **Millimeter & Macro Setup**: one-click millimeter units, 1 mm grid, and 0.5 mm near clip distance, plus unlocked
  sub-millimeter precision across Volume Builder SDF, Parametric Arrays, Live Primitives, Pro Splines, Quad Chamfer,
  Sculpt Layers, 3D Text, and ``SIMPLE_DEFORM`` (Bend/Taper/Twist).
* **Parametric Rings, Calibrated Gems & Settings**: US/EU/UK/JP ring size shanks (Comfort Fit, D-Shape, Flat,
  Knife-Edge, Euro-Shank, Cathedral), 10 calibrated gemstone cuts sized by mm or carat with automatic boolean seat
  cutters, 4/6/8-prong heads, tapered bezels, edge-to-edge gap-spaced pave rows with shared prongs, and wrapped
  inside/outside ring engraving.
* **Casting Preflight, Alloy Weights, Lookdev & Rhino .3dm**: castability audit with live wall-thickness heatmap,
  16-alloy weight estimation, shrinkage-compensated millimeter STL/3MF export, JSON/CSV/Markdown spec sheets,
  OpenPBR Cycles spectral dispersion & precious metal/gem presets, ``JEWELRY_MACRO`` studio lighting, and native
  OpenNURBS ``.3dm`` (v2–v8) CAD import.

Contract: :doc:`jewelry_studio`.

Character Studio
================

Measure, proportion-sculpt, detail extremities, optimize 4-bone skinning and bake export-ready garment textiles on
any humanoid or garment mesh: chat bar :menuselection:`+ --> Model --> Character Studio`, **View > Angelo > Character
Studio**, or ``F3 > Character Studio``.

* **Anthropometric Tapes & Canonical Views**: plane-sliced convex-hull height, shoulder, bust, waist, hip and limb
  girths (isolated from hanging arms), hand/foot extremity metrics, symmetry error and 1-click canonical close-up
  viewport framing.
* **Measurement-Pinned Proportions & Foot/Nail Detail**: smooth anatomical body sculpting with Woodbury/Gauss-Newton
  cm target pinning, plus normalized ankle-ball padding, medial arch lift, multi-chamber plantar ground squash, toe
  grooves and dorsal nail-bed / cuticle ridge sculpting.
* **Motion-Fit 4-Bone Skinning & Baked Textile PBR**: exact combinatorial simplex-QP <=4-influence weight reduction
  fitted against sampled rig poses, 8 seamless procedural weave/knit/lace/sheer PBR map bakes (with striped hems and
  strain-reactive sheer coverage) and per-panel ``Angelo_FitMap`` strain/proximity diagnostics with chord clearance.

Contract: :doc:`character_studio`.

Fracture & Edge Damage
======================

Fracture and weather manifold meshes non-destructively with a live Geometry Nodes modifier, interactive 3D
cut-plane gizmos, interior break relief, SDF-intersected geometric edge chipping and one-click shard baking:
chat bar :menuselection:`+ --> Model --> Fracture & Edge Damage`, **View > Angelo > Fracture & Edge Damage**,
or ``F3 > Fracture & Edge Damage``.

* **Auto & Manual 3D Cut Gizmo**: split meshes automatically along each chunk's longest principal axis (with
  iterations, noise, hairline cracks and seed) or switch to **Manual** mode to drag and rotate a live 3D cut-plane
  gizmo directly in the viewport (with Horizontal, Vertical and Diagonal quick presets).
* **Interior Relief, Edge Chipping & Ground Mask**: add displaced interior surface detail, chip corners and
  bevels with scale-relative SDF edge damage and ``Harden Boundary`` sharp edges, mask ground-contact faces
  (``Minimum Z``) to keep bases planted, auto-solidify open shells and finish with ``Weighted Normal`` shading.
* **Standard Material Slots & Bake to Shards**: edit Exterior (slot 0), Interior (slot 1) and Edge Damage
  (slot 2) directly in Material Properties (with Stone, Concrete and Molten presets), preview live exploded
  chunks and bake separated watertight shard objects with centered origins, preserved UVs and optional Active
  Rigid Body physics.

Contract: :doc:`fracture_damage`.

Image to PBR
============

Turn a single surface photograph or image into a complete 5-map PBR material locally on your machine: chat bar
:menuselection:`+ --> Model --> Image to PBR`, **View > Angelo > Model > Image to PBR**, drop a photo onto a mesh in
the 3D view and choose **Make PBR material**, or ``F3 > Image to PBR``.

* **Delighted 5-Map Generation & Photo Peel (v4.0.0)**: rectifies angled or curved surfaces via 4-corner homography,
  Zhang-He auto aspect and curved-edge Coons unwarping (with an interactive 4× loupe quad picker), produces delighted
  Base Color, Roughness, tangent-space Normal (OpenGL ``+Y`` or DirectX ``-Y``), multi-scale Height and tangent-aware
  Ambient Occlusion wired into ``glTF Material Output``, plus optional Metallic separation and ``Stitch`` (pattern
  period aligned 2-band DP) or organic ``Stamp`` seamless tiling.
* **3D Surface Painting, PBR Atlas & Optional AI Clean**: paints extracted swatches directly onto 3D model surfaces
  (``One Surface`` or ``Whole Part`` with upright ``Fill`` / ``Repeat`` / ``Model UV`` projection), packs multi-swatch
  MaxRects PBR atlases with 90° normal-safe rotation and single-material mesh baking, and optionally offers AI Clean
  Surface via connected Media Studio image-gen accounts (prompting to connect one if none is enabled).

Contract: :doc:`image_to_pbr`.

Hair Card Studio
================

Generate real-time, game-ready layered hair cards directly on any head mesh (or convert an existing hair mesh or curves)
with a baked 12-entry multi-density procedural strand atlas, dome-transferred split normals, optical-depth vertex AO,
and verified glTF 2.0 export for Three.js, Unity, Unreal Engine and Godot: chat bar
:menuselection:`+ --> Model --> Hair Card Studio`, **View > Angelo > Model > Hair Card Studio**, or
``F3 > Hair Card Studio``.

* **Multi-Tier Grooming & Six Styles**: ships with Wavy Ponytail (with anchored tie band and flower pins), Curly Fade
  (dropped behind-ear hairline and dense helical coil clumps), Layered Bob, Long Waves, Short Crop and Side Part, plus
  six melanin-driven natural pigment palettes with root darkness, tip lightening and silver/grey blending.
* **Live Curves | Solid | Textured Inspection**: switch between curve guides, pastel per-layer solid cards and full
  textured dual-lobe shading in one click, or capture synchronized ``Curves | Solid | Textured`` diagnostic triptych
  PNGs and one-click ``.glb`` exports.

Contract: :doc:`hair_card_studio`.

Agent Macros
============

Save any verified AI tool sequence (scene programs, recipes, or map bakes) as a reusable, parameterized macro outside
the ``.blend`` file and replay it deterministically on selected meshes or folders of 100+ assets at zero LLM token
cost: chat bar :menuselection:`+ --> Render --> Agent Macros`, or ``F3 > Agent Macros``.

* **Record & Parameterize**: captures mutating steps from the last verified AI turn, strips scene-specific revisions
  so replay always binds fresh live targets, and lifts tunable parameters automatically.
* **Single-Asset & Batch Replay**: run saved macros on the active selection in one click or batch-process folders of
  ``.glb``, ``.gltf``, ``.obj``, ``.usd``, and ``.blend`` files via the card or ``batch_pipeline_flow`` (``RUN_MACRO``).

Reference & Fold Sandbox
========================

Zero-setup 3D artist reference and quick-drape sandbox for studying hands, live pose-coupled clothing folds,
Notan value grouping, and Line Art contours across macOS, Windows, and Linux: chat bar
:menuselection:`+ --> Model --> Reference Studio`, **View > Angelo > Model > Reference Studio**, or
``F3 > Reference Studio``.

* **Rigged Hands (Realistic, BJD & Planar)**: pose one or both 16-bone hands (or any selected character rig)
  using 16 roll-invariant anatomical presets and per-finger ``MCP``/``PIP``/``DIP`` flexion and spread sliders.
* **Live Pose-Coupled Clothing Folds**: spawn a rigged studio mannequin (or dress your selected avatar) wearing
  a Shirt, Coat, Hoodie, Pleated Skirt, Long Skirt, or Trousers, switch across 11 body poses while cloth physics
  updates around moving colliders, tune **Stiffness**, **Creases**, **Fit**, **Unbutton (0–7)**, and **Wind**,
  pull fabric interactively, and save/load fold Shape Keys.
* **Study Shading, Lighting & Capture**: switch non-destructively between **Default**, **Notan**, and
  **Line Art** outlines, pick from 6 studio lighting presets, frame canonical views, and export reference PNGs.

Contract: :doc:`reference_sandbox`.

Angelo 4.0 Studio Expansions
============================

Angelo 4.0 adds nine new multi-DCC workflows hosted directly inside existing Studio corner cards (zero extra floating
windows) and accessible to AI coding agents through ``action_v400_registry``:

* **Unified Simulation Cache, Animated OpenVDB & GPU Whitewater** (Fluids, Particles & Expressions card, **Sim Cache**
  tab): inspect, relocate, clear, and queue simulation bakes with SHA-256 staleness detection; stream animated
  OpenVDB sequences; and run Metal/CUDA/HIP/parallel-CPU whitewater foam, spray, and bubbles.
* **MoGraph & Fields 100K GPU Instancing** (MoGraph & Fields card): scale up to 100,000 GPU-instanced clones with
  Object fields, Surface / Spline Bead / Partition distributions, and Push Apart / Shader / Formula effectors.
* **4K/8K Dirty-Tile 3D PBR Layer Painter v2 & Painterly Brush Engine** (Materials & Paint Studio, **Layers**,
  **Brush**, **Materials**, and **Weathering** tabs): paint across 128x128 dirty tiles with RNM normal blending,
  Height-Blend masks, 20 Smart Materials, 8 procedural triplanar patterns, UDIM 1002+ live shader wiring, clean-room
  Photoshop ``.abr`` (v1/v2/v6/v10) / alpha / ``.zip`` brush pack import (with optional Blender Texture Paint / Sculpt
  Brush Asset sync), 10 built-in painterly brush presets, live 3D viewport cursor HUD (``F``/``Shift+F`` radial
  size/flow, ``E`` Erase, ``M`` Mask, ``S`` Mirror X, ``X`` FG/BG, ``Alt`` color pick, ``Shift`` straight line,
  ``-X`` mirror ghost & pulled-string tether), and deterministic C++17 stroke dynamics (Shape Dynamics, Scattering,
  Dual Brush with 6 blend modes, Transfer Opacity/Flow separation, cross-tile/cross-UDIM halo-seam-free Wet Edges,
  Color & 3D PBR Roughness/Height Dynamics, channel isolation ``ALL``/``COLOR``/``RMH``, Noise, Airbrush Build-up,
  pulled-string Smoothing, and category locks).
* **Parametric Realistic Human Head, GNM Body v4.0 & OpenXR 68 Bridge** (Character Studio,
  **Realistic Human Head & Body** section; see ``doc/angelo/gnm_body.rst``): build the 17.8K GNM
  head or the 37,105-vertex all-quad Google GNM Body v4.0 (on-demand Apache-2.0 pack) with exact
  half-edge quad-walk OpenXR 68 + ``XR_ANDROID_face_tracking`` tongue shapes, ARKit 52 bridge,
  64 control + 28 twist-driver skeleton (54/54 MoCap roles + VRM humanoid), parametric height/build
  live refit (``GENERATE_BODY``, ``UPDATE_BODY``), neck stitching, and GLR-Small 729-point photo/video
  face + gaze + tongue capture.
* **DCC Parity, Visual Pose/Clip Library & CoM HUD** (Shape Key Toolkit and Game Dev Studio): toggle Persistent
  Preserve UVs, Edit Mode Soft Selection heatmaps, Apply Modifiers Keeping Shape Keys, CAD Zebra / Curvature /
  Draft-Angle shaders, cross-rig Pose & Clip blending/mirroring, biomechanical Center-of-Mass HUD, and Secondary
  Overlap.
* **VAT, VFX Flipbooks & Guided AI Mesh Cleanup** (Game Dev Studio, **VAT & AI Cleanup** tab): export Soft-Body,
  Rigid-Body, and Fluid Vertex Animation Textures with MIT Unreal/Unity/Godot/Three.js shaders, VFX Flipbooks, Live
  Link v2 descriptors, and 4-stage AI mesh cleanup.
* **Architecture & Interior Design Suite & Maker 3D Print Prep** (CAD & Architecture Studio, **Interior** and
  **3D Print** tabs): convert polygon or DXF floor plans into editable BIM shells with lossless IFC4X3 round-trip,
  shoot 1-click 2-point perspective interior cameras with GI-safe camera-ray wall cutaways and Kelvin lighting, generate
  Herringbone/Chevron/Staggered Plank flooring and millwork, export Room Area & FF&E schedules and 360° A/B/C Design
  Takes, inspect overhang heatmaps, hollow with drain holes, split with dowel/dovetail keys, and export multi-filament
  ``.3mf`` files for Bambu AMS and Prusa MMU.
* **Cross-Platform Multi-Person MoCap Studio, Multi-Camera TTO & Phone VCam** (Animator Pack, **MoCap** tab, and
  Light Mixer & Camera, **VCam** tab): stream live multi-person body, hands, face and audio across macOS, Windows and
  Linux via Xsens MVN, OptiTrack NatNet, pure-Python LZ4 Rokoko, Sony Mocopi, SlimeVR/VMC, or QR-paired browser
  companions with raw ``.amcap`` recording and deterministic replay; repair takes with MoCap Doctor (pop removal,
  One-Euro/Savitzky-Golay filtering, multi-surface BVH foot/hand pinning, Hof XCoM balance, seamless locomotion loops,
  offset layers, props, two-character interaction, and headless batch export); import Intel/DEC/SGI multi-actor C3D
  optical markers; lift commercial-safe multi-person video to 3D in an isolated 3-OS ``video_capture``
  runtime (``mocap_studio_ops`` ``VIDEO`` / ``JOB`` — MediaPipe Pose + 42 hand joints + GLR-Small 729-pt
  OpenXR-68/gaze/tongue + convex Audaspace audio fusion -> optional green GNM Body preview mannequin ->
  retarget onto VRM/Rigify characters + single-standard face routing + deterministic VRM SpringBone
  secondary-motion baking via ``finish=["CLEAN", "CONTACTS", "BALANCE", "SPRINGS"]``); and solve unlabeled multi-camera multi-person
  sessions with self-calibrating Test-Time Optimization (``mocap_studio_ops`` ``TRIANGULATE`` — Schur-complement
  GNC/Tukey bundle adjustment, per-camera window quarantine & sync recovery, O(F) block-pentadiagonal smoothing,
  14-capsule anti-interpenetration with contact exemptions, and read-only ``diagnose=True``).
* **Wave 3 Cross-DCC Production Studios (12 Typed Actions + Vertex-ID-Safe Conform Guard)** hosted cleanly inside existing studio tabs (zero new floating cards): **VFX Matchmove & Plate Compositing** (``vfx_matchmove_ops`` — GRIC free/tripod solver, 7-DOF gauge-fixed GNC/Tukey BA, planar tracking, overscan & CGI-to-plate rig), **Paintable Bake Cage & Normal Skew Painting** (``bake_skew_cage_ops`` — per-vertex offset/skew paint vgroups, exact per-corner split-ray cage & ``_low``/``_high`` matching), **2D Parametric CAD Sketcher** (``cad_sketcher_ops`` — AST-safe variables, damped LM constraint solver, SVD DOF/conflict analysis & parametric feature tree), **Vehicle & Mechanical Rigging** (``vehicle_mech_rig_ops`` — Ackermann steering, subframe slip-free wheel spin, involute gear phase, pistons, treads & UE5 Chaos/Unity/Godot checks), **VRAM Budget Doctor & Dependency Relinker** (``vram_relink_ops`` — header-only Cycles/EEVEE VRAM profiler, non-destructive cache downscale, lossless mesh dedupe & SHA-256 Collect-Project), **Botanical Vines, Ivy, Roots & Pivot Painter 2.0** (``botanical_growth_ops``), **Procedural Roads & RailClone Modular Facades** (``roads_facades_ops``), **Storyboard, Previs & Burn-In Playblast** (``storyboard_previs_ops`` — exact rational FPS & SMPTE DF/NDF timecode), **Native LiDAR (.LAS/.XYZ/.PTS, optional .LAZ & .E57 inspect) & Scan-to-BIM** (``lidar_scan_ops`` — float64 scene georeferencing & RANSAC plane-to-BIM), **Cinema Lookdev, Film Look & Seamless Turntable** (``lookdev_turntable_ops``), **Cross-Engine Shader Translator** (``shader_translate_ops`` — UE5/Unity/Godot/Three.js + auto fallback baking), **3DGS Production Cleanup & Shadow Catcher** (``gsplat_studio_ops``), plus **Vertex-ID-Safe Broken-Mesh Guard** on ``character_conform`` (``REPAIR_PROXY`` + ``guard_broken_topology``).
* **Adaptive Workspace Focus** (First-Launch Setup Card and Custom Shelves & Guide): pick an artist discipline profile
  (All-Around 3D, VFX & Compositing, Game Dev & Real-Time, Characters & VTuber, Animation & MoCap, ArchViz & BIM, or
  Product & 3D Print) to prioritize studios, search results, default card tabs, empty-chat suggestions, Workflow
  Migrator entries, and 1-click starter shelves without hiding any tools or altering ``.blend`` files.

2.5D Layered Puppet & 2D-Look Anime
===================================

Build 3D-native 2.5D anime characters inside real 3D scenes—or give real 3D anime heads full-360° camera-driven
2D-look appeal—without any proprietary Live2D SDK or runtime plugin. Open chat bar
:menuselection:`+ --> Create --> Render --> Anime & Stylized` (or **F3** > **Anime & Stylized**) and switch to the
**2.5D Puppet** or **2D-Look 3D** tab:

* **2.5D Layered Puppet**: import a layered ``.psd`` file, auto-decompose a single portrait image with occlusion
  inpainting behind bangs and chin, or build from built-in anime presets into curved Z-stratified cutout cards with
  shader-level eye-iris clipping, Armature spring hair bones, spherical Head-Turn FFD + ARKit-52 shape keys, clamped
  camera-angle drivers, hidden 3D shadow-caster proxies, and lossless layered ``.psd`` export (for Live2D Cubism,
  Spine, or Inochi2D).
* **Hybrid 2.5D Head on 3D Body**: attach a 2.5D head cleanly onto any 3D character body/armature with a non-stretching
  3D neck collar bridge and clamped camera-angle FFD turn.
* **2D-Look 3D Camera Cheats & Wide-Angle Camera-Axis Flattening (v4.1.0):** add 6 neck-safe additive corrective shape
  keys driven by camera azimuth and elevation in pure C Simple Expressions, and apply one-click *Guilty Gear*-style
  **Wide-Angle Camera Flatten** (``Angelo_CameraFlatten_GN``, compiled Blender 5.3 Geometry Nodes, zero Python
  handlers) to dynamically compress head + linked hair/eyes (with smooth neck/collar masking) or whole characters along
  the live active camera's viewing axis with optical **Auto-FOV** telephoto equivalence, bit-exact pre-flatten shading
  normal preservation, instant **Before / After** comparison, and MIT Unity, Unreal Engine 5, Godot 4, and Three.js
  runtime vertex shaders.

Contract: :doc:`puppet_25d`.

Modular Procedural Rig, Shot Sculpt & Live Cage
===============================================

Build editable mid-production character rigs, pose directly on character meshes, polish per-shot silhouettes,
stream live deformed geometry caches to Unreal (``AngeloLinkLive``), and export portable ``.agcd``/Alembic/USD
caches for Unreal, Godot, Unity, and Three.js from **Animator Pack** (chat bar
:menuselection:`+ --> Rig --> Animator Pack` or **F3** > **Animator Pack**, **Rig & Cage** tab):

* **Direct Surface Posing**: in **Live Puppet Pose**, press ``D`` (on by default) to click and drag directly on the
  deformed character mesh—highlighting the active limb on the skin silhouette with transparent IK/FK switching and
  ``Shift+Drag`` axial bone twist.
* **Modular Procedural Rigs & Reference Layers**: compose rigs from body, hand, creature, and **curve-based facial
  skeleton** modules; stack non-destructive **Reference Layers** for joint offsets, extra modules, and safe C drivers;
  and rebuild rigs mid-production without losing Blender 5.3 Action/Slot animation.
* **Layered Bone & Matrix-Curve Skinning + Global Deformers**: author non-destructive bone and spline-ribbon weight
  layers that compile down to normalized vertex groups, plus 1-click **Delta Mush**, global **RBF**, and **Voronoi**
  spatial deformers.
* **Per-Shot Sculpt & Sticky Pin Layers**: sculpt posed silhouettes or pin localized contact regions over frame ranges
  with automatic rest-space inversion and feathered keyframe envelopes.
* **Live Deforming Base-Cage Streaming & Zero-Mutation Playback**: stream compact pre-Subsurf ``AGCD`` vertex frames
  over Angelo Link (with Unreal-side Loop subdivision in ``AngeloLinkLive``), scrub zero-mutation cached playback, and
  manage multi-shot editorial sequences synced to Timeline Camera Markers and VSE strips.

Contract: :doc:`rig_anim_studio`.

Animated Mesh-to-3DGS & Triangle-Bound Splats
=============================================

Convert static or animated UV-textured meshes into sharp-silhouette 3D Gaussian Splats—or bind imported 3DGS captures
onto rigged proxy meshes for skeletal and blendshape animation—natively on Blender 5.3's cross-platform
``PointCloudType::GSplat`` renderer. Open chat bar :menuselection:`+ --> Inspect --> Game Dev Studio` (**3DGS Splats**
tab), **View > Angelo > Model > Gaussian Splats (3DGS / 4DGS)**, or **F3** (**Mesh to Animated 3DGS Splats** /
**Bind Captured 3DGS to Mesh** / **Optimize 3DGS Splats** / **Bake / Unbind 3DGS Rig** / **Export 4DGS Splat Sequence**):

* **Adaptive UV-Textured Mesh-to-3DGS**: samples per-material UV textures, vertex colors, Sobel image detail gradients,
  dihedral curvature, and silhouette boundaries with exact triangle edge-clearance clamping so eyes, brows, freckles,
  and silhouettes stay crisp up close.
* **Compiled C++ Geometry Nodes Triangle Rig (``ANGELO_GSPLAT_RIG``)**: tracks deformed triangle frames live across
  Armatures, Shape Keys, Cloth, and GNM Head expressions with elbow-bend stretch clamping, live PGSR relighting normals,
  and zero Python per-frame handlers.
* **Captured 3DGS Rigging, Optimization & 4DGS Export**: bind imported ``.ply``/``.spz`` captures to any proxy/rigged
  mesh with real-time Wigner-D L1 SH rotation, inspect clustering with a toggleable blue-to-red density heatmap, thin
  flat-region splats without hurting silhouettes, and export compact **SPZ v2** or **PLY** 4DGS sequences.

Contract: :doc:`gsplat_rig`.

Live Procedural Weathering & Thin-Shell Decay
=============================================

Age props, architectural facades, and whole scenes non-destructively without UVs inside **Materials & Paint**
(:menuselection:`+ --> Model --> Materials & Paint`, **Weathering** tab; or ``F3 > Materials & Paint``), paired with
stretch-free **Conform Wrap** curved decals inside **Decals** (:menuselection:`+ --> Model --> Decals`):

* **EEVEE & Cycles-Identical Geometry Nodes Masks**: computes deterministic ground dampness, neighbor-object contact
  proximity, hemisphere-raycast crevices, convex edge wear, upward slope, and overhang drips (``angelo_w_*``) with
  adaptive low-poly resolution (`AUTO` / `VERTEX` / `SUBDIVIDE`).
* **Reversible Shared-Material Weathering & Thin-Shell Decay**: splices one lossless shader group before Principled
  BSDF with per-object knobs (zero recompiles; unweathered objects sharing the material stay untouched), adds
  non-manifold sheet dents and rust-eaten edges (`SHELL_DECAY`), drives `SCATTER_AROUND` debris and masked climbing
  ivy (`GROW_AROUND`), and bakes 4-channel UV mask atlases (`BAKE`) or full `RECIPE` presets in one Undo step.
* **Conform Wrap Curved Decals**: unfolds host triangles isometrically (cross-platform C++ accelerated, with vectorized
  2D Procrustes relaxation on spheres/saddles, oriented double-sided sheet handling and O(footprint) local adjacency on
  dense sculpts) to wrap pipes, bottles, corrugated walls, double-sided cloth/shells and rigged limbs up to 180° without
  planar stretching; includes WYSIWYG conforming hover previews, smooth placement normals, deformation-safe per-corner
  **Facing Fade**, on-demand per-decal **Roughness** and **Normal Strength**, live stretch diagnostics with one-click
  **Switch to Conform Wrap**, synchronous ``decal_edit`` / ``decal_inspect``, and inherited host weathering masks.

Contract: :doc:`weathering` and :doc:`decals`.

Motion Video Reference Deck
===========================

Compare and study live-action or animated reference videos right inside the 3D viewport on macOS, Windows, and Linux
without external Windows-only players. Open chat bar :menuselection:`+ --> Rig --> Animator Pack` (or **F3** >
**Animator Pack**) and switch to the **Ref Deck** tab:

* **Multi-Clip Reference Boards**: arrange videos and images in ``1X1``, ``2X1``, ``2X2``, or ``3X3`` grids across
  tabbed boards with tag filters and portable scene-relative paths.
* **Synced Playback, Guides, Grayscale & Flip**: lock clips to the scene timeline (``REAL_TIME`` or ``FRAME_FOR_FRAME``)
  or play independently with ``0.25x``–``2x`` speed control, interactive selected-cell A-B scrub strip + hover hotkeys
  (``[``/``]``, ``G``, ``V``), Rec.709 grayscale silhouette check, composition/balance guides (Rule of Thirds, Center
  Cross, Dynamic Symmetry, draggable Plumb Line), horizontal/vertical flip, and per-cell zoom/pan without blocking 3D posing.
* **Frame Draw-Over, Beat Notes & Headless Sheets**: sketch frame-bound, onion-skinned arcs, arrows, lines, trajectories,
  and pinned ``TEXT`` beat notes directly over reference footage, or render a ``CONTACT_SHEET`` (with grayscale & guide
  parity) / ``EXPORT_FRAMES`` for agent or review inspection.

Contract: :doc:`animator_pack`.

Cornea & Eye Studio
===================

Author realistic, stylized, and creature/VRChat eyes with analytical single-mesh cornea refraction,
concave-bowl iris caustics, and tapetum-lucidum retro-reflection eyeshine across EEVEE, Cycles, and
game engines. Open chat bar :menuselection:`+ --> Model --> Character Studio` (or **F3** > **Character
Studio**) and expand **Cornea & Eyes**:

* **Parametric Eyeballs & Non-Destructive Upgrades**: build anatomically profiled ``Angelo_Eye_L`` /
  ``Angelo_Eye_R`` pairs with analytic split normals and non-overlapping planar-polar UVs, or run
  ``UPGRADE`` on existing GNM, VRChat, or VRM characters with full ``RESTORE`` support.
* **Dual EEVEE + Cycles Optics**: single-mesh Snell cornea refraction, refraction-folded per-light iris
  caustics, per-light GGX retro-reflection eyeshine, 11 presets (including round, feline/reptile
  vertical slit, and horizontal slit pupils), and seamless binding of ``char_portrait_skin_bake`` iris
  textures.
* **Portable Fallback Baking & MIT Engine Shaders**: bake glTF 2.0 / VRM / VRChat Quest fallback PBR
  maps with front-view refraction intact, or export clean-room MIT shaders for VRChat Built-in, Unity
  URP, Godot 4, Unreal Engine 5, and Three.js TSL.

Contract: :doc:`cornea_eye`.

Limb Twist Ramp & Game-Ready Corrective Bones
=============================================

Eliminate candy-wrapper forearm pinch and joint volume collapse for real-time game engines (Unreal Engine 5, Unity,
Godot, glTF/FBX) without relying on runtime dual-quaternion skinning or cloth/flesh modifiers. Open chat bar
:menuselection:`+ --> Rig --> Geodesic Skinning & Playback` (or **F3** > **Geodesic Skinning & Playback**) and
switch to the **Twist & Correctives** tab (or call ``twist_corrective_ops``):

* **Limb Twist Chains & Coil-Spring Weight Ramps**: split or adopt ``N = 2..6`` sibling twist deform bones on
  Forearms, Upper Arms, Thighs, and Shins (preserving direct game-rig parent chains such as ``hand_l <- lowerarm_l``),
  driven gimbal-free via pure C Simple Expressions (``SWING_TWIST_Y`` and projected quaternion twist), and distribute
  weights with an anisotropic harmonic edge-loop Laplace solver so circumferential edge loops rotate evenly like a
  coil spring while respecting the 4-bone influence limit. **Rig from Markers** automatically applies this smoothing
  to multi-segment Rigify limb chains during skinning cleanup.
* **Game-Ready Corrective Bones**: automatically place, orient, drive (roll- and twist-invariant C Simple Expressions,
  zero Python handlers), and donor-only geodesically weight anatomical corrective bones for hips/glutes, anterior
  hip/crotch, shoulders (deltoid & axilla), elbows, knees, wrists, or custom bone pairs.
* **LBS Validation, Baking & Exact Teardown**: measure ring twist uniformity, linearity, cross-section radius
  retention, joint volume, influence limits, and game-rig hierarchy compliance with Preserve Volume off, bake visual
  deform Actions, or remove cleanly with exact donor weight restoration.

Contract: :doc:`twist_corrective`.

Painterly Foliage & Stylized Canopies
=====================================

Create hand-painted anime trees, bushes, hedges, and stylized clouds—or restyle existing trees and sculpted proxy
volumes—with smooth canopy normal transfer, defringed 2×2 brushstroke alpha cutout cards, dual EEVEE 5.3 NPR / Cycles
Toon foliage shading, and game-ready LOD export. Open chat bar
:menuselection:`+ --> Create --> Render --> Anime & Stylized` (**Painterly Foliage** tab), **Foliage Studio**
(**Biomes** tab), **View > Angelo > Model > Painterly Foliage**, or **F3** (**Create Painterly Anime Tree** /
**Dress Canopy Proxy (Painterly)** / **Restyle Tree as Painterly Anime** / **Bake Painterly Canopy (Game-Ready)**):

* **Stylized Trees & Canopy Proxies**: generate multi-lobe trees (``BROADLEAF``, ``SAKURA``, ``PINE_TIERS``,
  ``CYPRESS``, ``BUSH``, ``CLOUD``) with space-colonized S-bend trunks and metaball canopies, or dress any custom proxy
  mesh non-destructively via the live ``ANGELO_PAINTERLY_FOLIAGE`` Geometry Nodes modifier.
* **Smooth Canopy Normals & Dual NPR Shading**: transfer smooth proxy normals onto every cupped brush-cutout card
  (eliminating flat-card shading noise), pair 5 deterministic defringed 2×2 brushstroke atlases (or custom PNG alpha)
  with OKLCh warm-lit / cool-shadow shading across EEVEE 5.3 NPR and Cycles Toon, and auto-size Cycles transparent
  bounces to avoid dark cutout artifacts.
* **Restyle Existing Trees & Bake Game-Ready LODs**: upgrade existing foliage meshes via automatic canopy-lobe normal
  fitting, and bake realized ``_LOD0``–``_LOD3`` meshes with verified custom split normals, pivot UVs, vertex colors,
  and portable ``.glb`` (``alphaMode="MASK"``) / ``.fbx`` export.

Contract: :doc:`painterly_foliage`.

Body Jiggle Studio (Breast & Butt Secondary Motion)
===================================================

Add natural or stylized breast and butt jiggle physics to any rigged humanoid character in one click—with zero rig
edits by default or optional bone-mode export for game and VTuber engines. Open chat bar
:menuselection:`+ --> Rig --> Animator Pack` (**Body Jiggle** tab). Quick links also open it from
:menuselection:`+ --> Rig --> Flesh`, the VRM export panel, **View > Angelo > Rig**, or **F3**
(**Set Up Body Jiggle** / **Adjust Body Jiggle Regions** / **Test Body Jiggle Bounce** / **Remove Body Jiggle**):

* **Zero-Rig-Edit Mesh, Bone & Two-Way Coupled IPC Modes**: drives body and fitted garments in lockstep through compiled
  Blender 5.3 Geometry Nodes (``Angelo_BodyJiggle_GN``, 180°-rotation-safe, motion-blur-ready, zero Python handlers),
  switches cleanly to Bone mode reusing existing Rigify/VRM/VRoid/MMD/DAZ/CC4 bones or injecting zero-drift leaf bones
  into a non-destructive Blender 5.3 ``Action.layers`` ``OFFSET`` layer (``Angelo_Jiggle``), or runs ``mode="COUPLED_IPC"``
  for two-way Exact IPC frictional contact between volumetric ``FLESH_TISSUE`` soft tissue and loose/multi-zone garments
  (sides hugging while center necklines drape freely, with gap and vertical cushioning telemetry across macOS/Windows/Linux).
* **Exact Closed-Form Physics & Mirrored 3D Region Editor**: unconditionally stable closed-form damped harmonic solver
  with exact periodic loop closure, 4 presets (``FIRM``/``NATURAL``/``SOFT``/``STYLIZED``), 4 clothing support tiers,
  asymmetric chest/pelvis wall clamping, interactive 3D ellipsoid handles with a live falloff weight heatmap, and a
  non-destructive 2-hop **Test Bounce** preview.
* **Cross-Engine Export with Double-Apply Guard**: exports pole-matched runtime physics for **VRM 1.0**
  (``VRMC_springBone``), **VRChat** (``VRCPhysBone v1.1`` + Unity C#), **Godot 4.6+** (``SpringBoneSimulator3D`` +
  GDScript), and **Unreal 5** (experimental ``AnimDynamics`` / ``KawaiiPhysics``), strictly muting baked jiggle during
  runtime export so physics never double-apply.

Contract: :doc:`body_jiggle`.
Compact .blend & .angelo Scene Codec
====================================

Shrink Blender scenes 5×–17× as 100% stock-Blender-compatible ``.blend`` files—or up to 41× as Angelo's reversible
SDNA-aware ``.angelo`` single scenes and multi-file concurrent bundles—across macOS, Windows, and Linux. Open
**File > Export > Compact .blend / .angelo Scene**, **File > Import > Open / Unpack .angelo Scene**, chat bar
:menuselection:`+ --> Render --> Takes & Render Queue` (**Doctor** tab), **View > Angelo > Inspect & Export**, or **F3**:

* **Stock-Compatible Compact ``.blend``**: non-destructive copy saves (default ``LOSSLESS`` zero quality loss; opt-in
  ``PERCEPTUAL``/``AGGRESSIVE``) with 4 MiB seekable or LDM Zstd (clamped to stock Blender's 128 MiB ``ZSTD_DCtx``
  window), full-attribute Mesh/Image deduplication, lossless ``CORNER`` → ``POINT`` promotion, safe Non-Color ORM
  packing, lossless Normal/ORM/Displacement + WebP/AVIF & EXR ``PIZ``/``DWAA``, origin-safe BitRound, and LINEAR-only
  F-curve cleanup preserving Bezier handles and ``//`` relative links.
* **``.angelo`` Single Scenes & Multi-File Concurrent Bundles**: default bit-exact columnar ``BHead``/``MDeformVert``/
  ``MDeformWeight`` splitting, Basis-XOR shape-key coding, 16-window adaptive SoA delta + 2/4/8-byte shuffle, and
  embedded SHA-256 verification; handles both single scenes (``ANGELO01``) and folders of linked libraries or
  concurrent-edit scenes (``ANGBDL01`` bundles & live concurrent ``.angelo`` workspace directories) with bit-exact
  round-trip back to stock ``.blend`` and **Save Back to .angelo** working-copy tracking.
* **Zero-Blender Angelo Lite Converter**: convert, inspect, and verify between ``.blend`` (file or folder) and
  ``.angelo`` (single scene or bundle) offline via ``scripts/angelo/angelo_convert.py``, ``angelo convert``, or
  ``angelo lite convert`` with safe no-clobber defaults (``--force`` to overwrite).

Contract: :doc:`blend_compact`.

TreeGen Native Botany
=====================

Grow 2,137 deterministic procedural botanical species—trees, shrubs, flowers, ferns, crops, grasses, fungi, water
plants, and rocks matching ProcThreeTree v2.25.0—plus 9 ground turf & soil presets and tiling Phillips/Tessendorf
ocean wave PBR directly inside Angelo with zero external assets (macOS, Windows, and Linux):

* **Native C++23 Core & Fused Blender Adapter**: ``extern/treegen`` (MIT) linked into ``bf_intern_angelo_treegen``
  swizzles ``+Y`` up to ``+Z`` up, compacts unused ``closeup`` vertices, preserves HDR linear vertex tints in
  ``FLOAT_COLOR`` ``Col``, synthesizes ``wind_mask`` and 4-channel hierarchical ``wind_rgba``, assigns dedicated
  material slots to 3-part broken/pollarded cut-wood rings, and runs a fast Level-0 multi-threaded PBR finisher
  (delighted albedo, OpenGL ``+Y`` normals, glTF ORM + height, backlit leaf/soil/water scatter).
* **Interactive Botany Tab & Typed Action**: hosted inside **Foliage Studio > Botany** with diacritic-tolerant ASCII
  species search (e.g. ``Pohutukawa`` matches ``Pōhutukawa``), fast geometry-only texture reuse on ``EDIT_PLANT``,
  parametric ``LOD1``/``LOD2`` + textured octahedral impostors, ``.treegen`` recipe import, and 1-click Palette/Library
  handoff via ``treegen_studio`` (``CATALOG``, ``GROW_PLANT``, ``EDIT_PLANT``, ``BAKE_LODS``, ``GROW_GROUND``,
  ``GENERATE_WATER``, ``IMPORT_TREEGEN``).

Contract: :doc:`scatter`.

CAD/BIM/Revit Remodeling & 3-Way Revision Sync
==============================================

Remodel sloppy architect Revit, IFC, STEP, IGES, DXF, DWG, and 3DM exports cleanly once and sync future architect
updates (``Rev 1 -> Rev 2``) without re-remodeling unchanged or moved elements across macOS, Windows, and Linux. Open
chat bar :menuselection:`+ --> Model --> CAD & Architecture Studio` (or **F3** > **CAD & Architecture Studio**) and
select the **Remodel** tab:

* **Clean Structural Ingestion**: IFC2x3/IFC4/IFC4.3 up to 512 MiB with welded B-Rep shells, preserved local origins,
  Revit Element ID and Family/Type tagging, Exact Boolean opening cuts, and shared-Type instancing; Revit
  FBX/glTF/OBJ assemblies via ``asset_import(profile='ARCH_ASSEMBLY')``; and DXF ``BLOCK``/``INSERT`` + ``.3dm``
  assemblies via ``cad_import_ops(preserve_assembly=True)``.
* **One-Click Architectural Cleanup**: diagnose tri-soup, baked origins, non-manifold edges, and z-fighting; dissolve
  coplanar CAD triangles while keeping materials, sharps, and UVs; resolve coplanar wall/slab z-fighting; link
  repeated windows, doors, and columns via transform-invariant PCA auto-instancing; apply 1 m metric box UVs; and
  rebuild sloppy architectural elements into clean beveled quad geometry.
* **3-Way Override-Preserving Revision Sync**: register the raw Rev 1 baseline before remodeling, inspect color-coded
  Rev 2 diffs (4-tier ``IFC_GUID -> Revit ID -> Name/Class -> OBB`` matcher), and sync updates while preserving 100% of
  remodeled meshes on unchanged and moved elements, archiving geometry-changed remodels, auto-instancing added families,
  and safely quarantining deleted elements.

Contract: :doc:`cad_bim_remodel`.

Low-LoD SubD Control Cages & Bought-Asset Cleanup
=================================================

Convert sloppy, over-dense bought or AI-generated assets into clean low-LoD quad control cages with proper edge loops,
holding loops, bevel weights/creases, and render-time GPU Subdivision across macOS, Windows, and Linux. Open chat bar
:menuselection:`+ --> Model --> Scene Groups, Primitives & Splines` (or **F3** > **Pro Scene**) and expand
**SubD & Low-LoD Cage**:

* **Read-Only SubD & Topology Auditor**: measures curved-region N-gons and triangles (separately from planar caps),
  vertex valence poles (3/5/6+ curved hotspots), non-planar quad warp, coplanar waste, unsupported sharp edges, bevel
  clamp-overlap risk, live C++ GPU Subdivision status, and two-sided Hausdorff fidelity against a reference mesh.
* **Bought-Asset → SubD Cage Reconstruction**: detects baked Catmull-Clark meshes for guarded Reverse-SubD, or strips
  dense baked bevels (``mesh.bevel_edit``), runs native C++ quad ``object.retopology``, installs non-destructive
  ``bevel_weight_edge``, ``crease_edge``, or symmetric twin holding loops, and keeps ``SUBSURF(levels=0, render_levels=2)``
  last in stack for GPU Subdivision.
* **Heavy-Scene Stability & Light/VRAM Guard**: Takes & Overrides (**Doctor** tab) adds one-click **Stabilize Scene**,
  **Audit Lights** (EEVEE 4096-tilemap shadow atlas & Cycles light-group OOM guard), **Dedupe Images**, **Enable .tx
  Cache**, cross-platform C++ modifier/Geometry Nodes explosion guards, and host-RAM-scaled GUI undo budgets.

Contract: :doc:`subd_cage`.

VFX Shot Studio
===============

Solve end-to-end VFX shot production natively across macOS, Windows, and Linux without leaving Angelo or adding extra
floating windows:

* **Plate, Lens, LookDev & Shadow Catcher Pro**: chat bar :menuselection:`+ --> Render --> Light Mixer & Camera`
  (**VFX** tab) for calibrated 18% grey/chrome/Macbeth LookDev rigs, multi-HDRI turntable wedges, clipped-HDRI sun
  extraction, FOV-preserving camera overscan, Brown-Conrady lens-grid calibration, paired 32-bit float OpenEXR STMaps,
  Nuke/Houdini/Maya/After Effects camera export, Shadow Catcher Pro without background brightening, sampled plate grain
  matching, and optical light wrap.
* **VFX View Layers, EXR AOVs, Nuke/Fusion Comp Bridge & Dailies**: chat bar
  :menuselection:`+ --> Render --> Takes & Render Queue` (**VFX Layers** tab) for declarative include/holdout/indirect-only
  view layers and light linking, multi-layer OpenEXR AOV presets with VRAM estimates and beauty-parity verification,
  1-click Foundry Nuke ``.nk`` / DaVinci Resolve Fusion ``.comp`` / Blender Compositor rebuild scripts, OpenTimelineIO
  ``.otio`` & CMX 3600 ``.edl`` shot ingest, bitmap VFX slate and burn-in dailies with Kitsu/AYON/ShotGrid publish
  manifests, and pre-render VRAM preflight.
* **OCIO/ACES Color Audit, Log Plates, 2.5D Projection & 3DGS Set Extension**: chat bar
  :menuselection:`+ --> Render --> Pipeline, USD & Deep EXR` (**VFX Pipeline** tab) for OCIO/ACES 1.3 & 2.0 auditing and
  auto-fixing, ARRI LogC4/3, Sony S-Log3, REDLog3G10, Canon Log 2 & Apple Log plate ingest with ``.cube`` LUT/ASC CDL &
  Macbeth 24 linear calibration, multi-camera feathered 2.5D projection, temporal-median clean plates, and 3D Gaussian
  Splatting shadow-catcher set extensions.

Contract: :doc:`vfx_shot_studio`.

Procedural Crowd Studio
=======================

Fill city streets, plazas, concerts, stadiums, and game environments with up to 10,000 animated 3D crowd agents
natively inside Blender 5.3's compiled C++ Geometry Nodes engine—with zero Python per-frame handlers, cross-platform
Metal/CUDA/HIP/oneAPI/C++17 RVO2 collision avoidance, and engine-ready glTF/VAT export. Open chat bar
:menuselection:`+ --> Model --> Scene Groups, Primitives & Splines` (**Procedural Crowds**),
**View > Angelo > Model > Procedural Crowds**, or **F3** (**Create Procedural Crowd** / **Populate Road Sidewalks** /
**Simulate RVO2 Crowd** / **Realize Crowd Instances** / **Export Crowd Package**):

* **10 Formations & 1-Click Road Sidewalks**: ``AUDIENCE`` (with Focus look-at), ``CIRCLE``, ``FOLLOW_CURVE``,
  ``SIDEWALK`` (direct extraction from ``roads_facades_ops`` networks with intersection hub trimming and dual-lane
  U-turn loops), ``MARCH``, ``STADIUM`` bleachers, ``SURFACE`` / ``WEIGHT_PAINT`` Poisson-disk scatter, ``GROUPS``
  social clusters, and obstacle-aware GPU ``RVO2_SIM`` with Dijkstra flow fields.
* **Built-In 2-Bone IK Actors & Custom Rigs**: 6 clean-room articulated human variants across 5 looping clips
  (foot-locked ``WALK``/``RUN``, ``CHEER``, ``IDLE``, ``SEATED``) and 3 LOD tiers, or drop in any custom rigged
  character collection.
* **Teams, Culling, Overrides & VAT/glTF Export**: Instancer-attribute wardrobe/team palettes, camera frustum culling
  and 3-tier distance LOD, keyed per-agent swap/rotate/scale/hide overrides surviving rebuilds, single-Undo
  ``REALIZE``, and atomic ``EXPORT_CROWD`` packages (``crowd.json``, ``agents.csv``, ``tracks.bin``, actor ``.glb`` +
  UV2 EXR VAT + Unreal/Unity/Godot/Three.js shaders).

Contract: :doc:`crowd_studio`.

3D Painterly Brushstroke Studio
===============================

Turn any clay, sculpted, rigged, or UV-less mesh into a relightable 3D watercolor, gouache, oil impasto, dry-brush, or
ink-wash painting from the **Painterly** tab in **Anime & Stylized** (:menuselection:`+ --> Create --> Render --> Anime
& Stylized`, or **Material Properties > Surface Effects > 3D Painterly Brushstrokes**):

* **3D Surface-Anchored Brush Ribbons & Passes** (``painterly_studio_ops``): generates deterministic rest-space 3-point
  curved brush ribbons across **Underpaint**, **Base**, **Fill**, **Lichen**, **Moss**, **Dabs**, **Flecks**, and
  **Foliage** passes using a shared 16-tile procedural bristle atlas, clustered ridge overhangs, and self-validating
  Geometry Nodes deformation skinning (zero swimming on rigged characters or Subsurf level changes).
* **Exact EEVEE 5.3 & Cycles Relighting, Caustic Water & Paper Canvas:** relights the exact same stroke geometry from
  noon to sunset via C Simple Expression drivers (``angelo_painterly_tod``), paints depth-tinted water with two-phase
  warped Voronoi caustics and current-aligned reflections, frames the silhouette with a removable dry-brush paper
  compositor effect, and exports instant **GLB** realized cards or **UV** albedo textures.

Contract: :doc:`painterly_studio`.

Headless Performance, ``angelo-lite cad`` & Single-Call Agent Pipelines
=======================================================================

Every cross-platform headless workflow (macOS, Windows, Linux) includes native C++20 and protocol-level fast paths:

* **Single-Call ``angelo_scene_program`` Pipelines**: combine scene edits with ``post: {save, preview, measure, export, render, log}``
  and opt-in per-step recovery ``on_error`` (``ABORT`` | ``COMMIT_PREFIX`` | ``SKIP``) so build + verify + preview + GLB export + still render
  complete in 1–2 tool calls.
* **Sub-60 ms Headless MCP Handshake, Zero-Loss ``angelo_call_tool`` & Concise ``SYSTEM_READINESS``**: ``angelo_mcp.py --mode headless``
  and ``angelo_server_mcp.py --mode unified`` serve their canonical 12-tool contract (≤ 8 KB JSON) from a fingerprint-validated
  manifest cache (lazy-loading full action schemas only on demand), expose all 9 studio-profile enums directly in ``tools/list``,
  filter ``angelo_action_catalog_search(scope='TOOL')`` to mode-callable tools with ``call_via='angelo_call_tool'`` and headless
  redirect hints, let agents invoke any unlisted mode-supported tool via ``angelo_call_tool`` across ``headless``, ``compact``,
  ``deferred``, and ``unified`` server modes, and default ``angelo_query(kind='SYSTEM_READINESS')`` to a compact ``< 1 KB`` readiness
  summary (pass ``verbose: true`` for the full component inventory).
* **Persistent GPU Verdict & Shader Pipeline Caches**: headless workers persist offscreen GPU probe verdicts (keyed by binary + driver)
  and cross-platform GPU shader caches (``BLENDER_USER_CACHE``, NVIDIA/Mesa/AMD/Metal shader caches), plus share persistent Cycles sessions
  between ``angelo_view(RENDERED)`` and ``angelo_job_start(RENDER_STILL)``.
* **Warm CLI Daemon, Native C++ Fast GLB Export & ``angelo-lite cad``**: ``angelo --file`` auto-starts the cross-platform warm background
  worker daemon (``--no-daemon`` to bypass), newly created Boolean modifiers default to the watertight ``MANIFOLD`` solver, static PBR
  GLB exports route through ``_bpy._angelo_gltf.try_export`` in native C++, and ``angelo-lite cad`` / ``angelo_lite_cad`` builds watertight
  Manifold CSG solids directly to ``.glb`` in milliseconds without booting Blender or Python.
* **Async Parallel SIMD Delta Undo**: cold MemFile undo chunks compress asynchronously across CPU threads with NEON/SSE2 4-byte transpose
  and 3-lane delta preconditioning, preserving Angelo's ``~55×`` lower undo RAM footprint without blocking the main thread.
* **Coding-Agent Workflow Suite (Cross-Platform macOS, Windows, Linux)**:
  file-based ``.ang.json`` scene programs with recursive ``$include`` / ``${var}`` substitution (``angelo run``, ``angelo program dump``);
  official zero-``bpy`` typed Python authoring SDK (``angelo_sdk`` with ``.pyi`` stubs and ``py.typed``);
  default delta-only receipts (``detail="delta"``), hard ``max_bytes`` context budgets, and per-session ``$res_N`` handle slicing (``angelo_query(kind='SLICE')``);
  declarative 3D unit testing (``post.assert``, ``angelo_query(kind='ASSERTIONS')``, and CI ``angelo test <scene.blend> --spec <checks.json>``);
  agent-native ``angelo_view`` diagnostic overlays (``annotate``: handles/axes/dimensions/non_manifold/intersections/grid) and smart ``crop``;
  zero-cost ``< 5 ms`` static preflight (``angelo_scene_program(mode='VALIDATE')``, ``angelo check``) reporting all errors with JSON Pointer paths and ``did_you_mean`` patches;
  semantic scene diffs (``angelo_query(kind='SCENE_DIFF')``, ``angelo diff``) and named checkpoints (``post.checkpoint``, ``restore_checkpoint``);
  headless parallel part workers (``part="<id>"``, ``angelo part``);
  on-demand **Studio Profiles** (``angelo_open_file(studios=[...])``, ``angelo_action_catalog_search(studios=[...])``, ``angelo_mcp.py --profile``, and ``ANGELO_MCP_PROFILE`` across ``cad``, ``anime``, ``environment``, ``lookdev``, ``rig_anim``, ``vfx``, ``arch_bim``, ``game_dev``, ``subd_sculpt``) plus zero-round-trip GLB readback metrics (``vertices``, ``triangles``, ``dimensions``, ``bounds``);
  one-command coding-agent bootstrap (``angelo init-agent``) plus live schema generation (``angelo schema --format json-schema|typescript|pyi``);
  **APVM-Lite** safe restricted-AST procedural Python-DSL (``angelo_scene_program(script=...)`` with zero ``eval``/``exec``, automatic structural-hash geometry instancing, material coalescing, transform fusion, ``export_glb()``/``render_still()``/``deliver()``, top-level ``export_glb``/``export_path``, inline ``mesh_summary`` telemetry with handle/verts/tris/bbox/watertight/volume, and 1-Undo transactional rollback), zero-lifecycle auto-open (implicit blank scene auto-open on first headless call plus explicit ``file``/``studios`` directly on ``angelo_scene_program``/``angelo_query``/``angelo_job_start``), plain object name resolution + field/kind aliases + smart ``SLICE`` section unwrapping on ``angelo_query``/``angelo_measure``, RAM-resident deferred ``.blend`` saving, persistent single-sync multi-camera ``post.render`` batches (cross-platform Metal/OptiX/CUDA/HIP/oneAPI GPU prewarm), TreeGen ``PROXY``/``LOW``/``SCENE``/``HERO``/``CLOSEUP`` detail tiers with inline placement and prototype instancing, native C++20 textured/vertex-color/shared-mesh GLB fast export, and O(1) generation-cached mesh digests;
  and **Codex Persistent Mode** (opt-in ``effort="persistent"`` in the effort picker for long-horizon Codex models such as GPT Astra 6.3, backed by extended stretch wait ceilings while preserving silence/Stop guards).
* **Mars-Shot Acceleration Engine (``MARS-01``..``MARS-15``, Cross-Platform macOS, Windows, Linux)**:
  15 flag-gated acceleration pillars (``ANGELO_MARS_*``, with live ``mars_silicon`` hardware capabilities reported in ``SYSTEM_READINESS``) backed by native C++17 + Apple Metal + NVIDIA CUDA Mars Silicon kernels (``gpu_sim_mars_forge``, ``gpu_sim_mars_spatial``) and parity pure-Python/NumPy fallbacks identically across all three platforms:
  **FORGE-JIT** (restricted CPython bytecode APVM compiler, O(1) ``fast_mesh_geom_hash``, native C++17 watertight ``gear_mesh``/``lathe_mesh``, vectorized ``arch_mesh``/``tube_mesh``/``loft_mesh``/``stair_mesh``/``radial_tile_mesh``, and sandboxed GPU/C++17 RPN JIT ``heightfield()``/``parametric()`` via ``compile_expr_to_rpn``);
  **CHRONOS** (live token-stream JSON argument tap ``mars_chronos_live`` with mid-stream speculative pre-execution, instant early-abort, & deterministic parallel DAG dispatch);
  **MYCELIUM** (parallel Spatial-Contract multi-zone scene compilation via ``zones``, detached-Main ``mars_mycelium_stage`` isolation, palette/mesh deduplication, overlap checks, and atomic 1-Undo relink);
  **HYDRA-TREE** (in-worker RAM-COW persistent Cycles speculative branch tournaments ``mars_hydra_worker`` via ``variants`` with zero-disk checkpoint/restore and contact-sheet pruning);
  **SILICON-ORACLE** (``< 1 ms`` native C++17 8-bin SAH-BVH ray-packet oracle, ``ground_object``, ``check_clearances``, single-pass ``audit_camera_visibility``, 36-azimuth ``auto_frame_camera``, and compact post-commit spatial digests);
  **ZERO-COPY** (contiguous ``float32``/``np.intc`` ``foreach_set`` mesh commit, Windows LLP64-safe, plus persistent ``MTLStorageModeShared`` / CUDA mapped-pinned GPU heap ``stage_mesh_in_gpu_heap`` & ``zero_copy_capabilities``);
  **AETHER-TRACE** (ultra-fast 2–8 spp adaptive GPU Cycles agent preview across Metal/OIDN-GPU/OptiX/DLSS-RR/HIP/oneAPI with frame telemetry, strictly forbidden on final F12 / ``RENDER_STILL`` renders to keep 100% bit-exact Stock Blender Cycles parity);
  **DIFF-LOOKDEV** (live in-worker GPU closed-loop lighting mood sweeps, Principled BRDF ``fit_mat``, and analytic rule-of-thirds ``auto_camera``);
  **HYBRID-SOLID** (unified SolidIR routing hard-surface CAD to ``OCCT_BREP``/``MANIFOLD_CSG`` and organic ``sdf_*``/``smooth_union`` blends to native Metal/CUDA/C++17 Smooth-SDF + watertight Marching Cubes via ``evaluate_sdf_mesh`` with NumPy Marching Tetrahedra fallback);
  **SILVA-GPU** (obstacle-avoiding instanced TreeGen groves ``grove``, surface-climbing vines ``vine``, and native C++17 Philox Space-Colonization ``colonize_tree_skeleton`` with Murray pipe radii);
  **AUTO-SETTLE** (sub-50 ms rigid ``GROUND``/``STACK`` and native ``bf_intern_angelo_deformable`` XPBD cloth ``DRAPE`` via ``settle_objects``);
  **SPECULATIVE-3D** (cross-platform local draft LLM auto-discovery across Apple Silicon MLX / Linux & Windows CUDA/ROCm/Vulkan Ollama/llama.cpp/vLLM, zero-cost 5-archetype parametric expansion, deterministic oracle repair, & RLVR trajectory scoring);
  **GRAMMAR-VAULT** (content-addressed SQLite BM25+trigram verified APVM macro vault via ``vault_search``/``vault_use``);
  **INVERSE-APVM** (native C++17 RANSAC+PCA accelerated geometric mesh/GLB-to-APVM decompiler with pure-stdlib fallback via ``decompile_glb_to_apvm`` and opt-in ``decompile_apvm=True`` on ``angelo_import_file``);
  and **BIFROST** (cross-platform shared-memory binary mesh IPC and compact delta Semantic Scene Graph for ``angelo_query``).
* **Jupitershot Silicon & AI Engine (``JUPITER-01``..``JUPITER-10``, Cross-Platform macOS, Windows, Linux)**:
  10 individually flag-gated native C++17 + Apple Metal + NVIDIA CUDA experimental acceleration lanes (``ANGELO_JUPITER_*``, with live ``jupiter_silicon`` hardware capabilities in ``SYSTEM_READINESS``) backed by ``gpu_sim_jupiter_render`` and ``gpu_sim_jupiter_geom`` with parity pure-Python/NumPy fallbacks:
  **PHOTON-ADJOINT** (O(1)-memory path-replay reverse-mode differentiable Cook-Torrance GGX PBR + light solver via ``adjoint_match``),
  **NEURAL-RADIANCE-CACHE** (online Instant-NGP multiresolution hash-grid MLP + spatial ReSTIR resampling via ``nrc_cache``),
  **GAUSSIAN-HYBRID-PROXY** (bidirectional Mesh ↔ relightable 2D/3D surfels, area-conserving hierarchical LOD, surfel → SDF → Marching Cubes round-trip, & ``.ply`` I/O via ``surfel_proxy``),
  **NANITE-DAG-CORE** (128-triangle meshlet boundary-locked QEM cluster-DAG with crack-free monotonic screen-error cuts via ``nanite_lod``),
  **NVRTC-METAL-GEOM-JIT** (sandboxed AST → fused-SSA live runtime Metal MSL / dynamic runtime NVRTC CUDA / SIMD kernel JIT via ``jit_surface``),
  **NEURAL-QUAD-RETOPO** (parallel 4-RoSy field-aligned all-quad retopology + ABF++ angle-based UV flattening via ``retopo_quad``),
  **DIFF-XPBD-ENGINEERING** (forward + implicit reverse-mode adjoint compliant XPBD cloth drape & truss stabilization via ``diff_drape``),
  **GRAMMAR-LOCKED-RLVR** (XGrammar/Outlines CFG uint64 bitmask logit masking, live GBNF export, & DeepSeekMath GRPO verifiable 3D reward engine in ``jupiter_grammar_rlvr``),
  **WORLD-MODEL-TO-APVM** (multi-view RGB-D / point-cloud RANSAC ground-plane + 3D spatial clustering → editable parametric APVM-Lite reverse compiler via ``world_compile``),
  and **SWARM-CRDT-SCENE** (lock-free Kleppmann TPDS 2022 cycle-free Replicated Tree Move + OR-Set + field-level JSON LWW + Peritext span multi-agent scene CRDT in ``jupiter_swarm_crdt``).

Procedural Humanoid Motion & Gesture Composer
=============================================

Compose offline humanoid locomotion, traversal, gestures, 7 ARKit facial channels, and sparse keyframe in-betweens with zero
external downloads across macOS, Windows, and Linux from **Animator Pack** (:menuselection:`+ --> Rig --> Animator Pack`,
**Procedural Motion** tab; or ``proc_motion_ops``):

* **Goal-Directed Curved Arrival, Scene-BVH Stairs & Ballistic Jumps (``COMPOSE_TRAVERSAL``)**: chain
  ``arrive`` (exact-time :math:`C^2` curved waypoint locomotion with centripetal turn banking and foot-first world IK),
  ``stairs`` / uneven terrain (Blender ``BVHTree`` discrete tread snapping, riser-clearing swing arcs, slope-normal
  ankle pitch, and elevation-preserving ``retarget_feet`` planting across all motion sources), ``jump`` (4-phase
  ballistic takeoff, flight tuck, and impact-absorbing landing validated against **Level Blockout** Player Metrics),
  ``turn``, and ``pause`` into one unbroken clip with a built-in **Traversal Critic** and owned ``Angelo_CharStep_*``
  timeline markers.
* **Curated 15-Clip MIT Bank, Gestures & Sparse Solver**: pure-NumPy MIT Ajian Motion bank (51-joint neutral rig,
  7 preserved ARKit facial channels, and prop trajectories), analytical ``walk``/``run``/``sprint`` cycles,
  declarative timed gestures, and 3–21 keyframe ``PhaseNetwork`` MLP **Procedural Lite** Pose Connector solving.

Infinite-Resolution Procedural PBR Shaders & Image-to-PBR Infinite-Zoom
=======================================================================

Shade wood, stone, brick, concrete, metal, soil, snow, glacial ice, and woven/knitted/pile/hide fabrics at infinite
zoom with zero texture tiling or VRAM limits across EEVEE Next and Cycles (CPU/Metal/CUDA/HIP/oneAPI/OSL) on macOS,
Windows, and Linux:

* **Four Native Matsynth Procedural Shader Nodes (MPL-2.0)**: ``ShaderNodeTexAngeloSolid`` (27 woods, brick, concrete,
  stone, metals & fittings with ``Finished``/``Sawn``/``Broken`` interior faces and live burn/wet/wear, auto-wired by
  **Fracture & Edge Damage**), ``ShaderNodeTexAngeloEarth`` (6 soils with pebbles, cracks, roots, moss & water),
  ``ShaderNodeTexAngeloSnow`` (two-stream radiative snow/ice + rest-space chromatic crystal glints), and
  ``ShaderNodeTexAngeloCloth`` (28 weaves/knits, 5 piles, 4 hides) available in **Shader Editor > Add > Texture** and
  via 22 ``ANGELO_*`` presets in ``material_pbr_preset``.
* **Image to PBR Infinite-Zoom**: adds close-up procedural Detail Grain overlays (``detail_grain_strength``), exact
  Toksvig slope-variance mipmaps (``toksvig_mips``), and 64-ray radial stone/tile contour tracing (``trace_contours``).

Composable Virtual Hairdressing Pipeline
========================================

Author stylized hairstyles declaratively through composable salon operations inside **Stylized Hair**
(:menuselection:`+ --> Model --> Stylized Hair`, **Salon** tab; or ``hair_salon_ops``):

* **Composable Salon Graph**: chain scalp parting, guide-strand ``CUT``/layering/fringe, helical/wavy/coily/braid
  ``CURL_PERM``, aerodynamic ``BLOW_DRY``, ponytail/twin-tail/bun ``TIE``, and zone/ombré/highlight ``DYE`` operations
  with non-destructive replay and deterministic presets (``BOB_CUT``, ``LONG_LAYERED``, ``TWIN_TAILS``, ``PONYTAIL``,
  ``BRAIDED_CROWN``, ``WAVY_SHOULDER``).
* **Quad-Ribbon Compilation & Spring Rigs**: compiles clean stylized quad-strip meshes with root-to-tip UVs, vertex
  dye colors, and optional spring-ready armature chains.

Coupled 6-Group Hair Guide Cage & Overlap-Order Solver
======================================================

Shape coherent procedural anime/stylized hairstyles from bounded macro guide groups inside **Stylized Hair**
(:menuselection:`+ --> Model --> Stylized Hair`, **Production Pipeline --> Guide Cage (6-Group Coupled)** editor;
``hair_salon_ops`` ``GUIDE_CAGE_INSPECT`` / ``GUIDE_CAGE_BUILD`` / ``GUIDE_CAGE_PATCH`` / ``GUIDE_CAGE_RENDER_4VIEW``;
or ``angelo.hair_guide_cage_build`` / ``angelo.hair_guide_cage_adjust`` / ``angelo.hair_guide_cage_4view``) across
macOS, Windows, and Linux:

* **6 DAG Layer-Ordered Anatomical Groups (37 Default Guides)**: ``SIDEBURNS < BACK_L1 < SIDE_L1 < BACK_L2 <
  SIDE_L2 < BANGS`` with per-group color coding, visibility-invariant toggles, interactive card sliders + chips, and
  6 starter presets (``ANIME_BOB``, ``SIDE_SWEPT_BOB``, ``HIME_CUT``, ``LONG_STRAIGHT``, ``SHORT_LAYERED``,
  ``WOLF_SHAG``).
* **Coupled Bounded Millimeter/Percentage Parameters**: ``part_x_mm`` (smooth crown parting re-fan across all crown
  groups), ``front_edge_mm`` (coupled bangs + side-hair hairline shift eliminating temple gaps), ``root_lift_pct``,
  ``side_back_length_mm``, ``bangs_length_mm``, ``layer_spacing_mm``, ``curl_inward_pct``, ``volume_pct``, plus
  bounded per-group overrides with strict validation and explicit clamp reporting so AI agents stay inside
  anatomically valid hairstyles.
* **Curve + Swept-Surface Overlap-Order Solver & 4-View Sheet**: enforces acyclic cross-group inter-layer and
  longitudinal swept-ribbon clearance across all 6 presets and standard working ranges, coupled with evaluated-head
  BVH scalp clearance and cross-group collision telemetry before meshing (``auto_overlap_order=True``), paired with
  outward cranial ribbon frames, seam-safe strip UVs, root-origin dots (``show_roots``), translucent baseline-bob
  (``overlay_baseline``), head-framed 2x2 Front/Right/Back/Top orthographic inspection sheets, and full downstream
  compatibility with Hair Salon steps, ``stylized_hair_spec`` single-lock patching, bound armature chains, Hair Card
  Studio, and Hair Dynamics.

Select a cage or one of its locks to edit a particular style on a head with multiple cages. Each diagnostic
toggle changes only that setting on the selected cage. For card conversion, select the root and choose
**Hair Card Studio** then **From Curves**.

``GUIDE_CAGE_INSPECT`` reports live child counts in ``live_metrics`` and recompiles the base cage for ``telemetry``.
With saved Salon steps or lock overrides, ``salon_telemetry`` measures the replayed strands separately.
``min_frame_outward_dot`` includes twist. A negative value means that a frame turns inward. Ties, braids,
and other styling can introduce crossings after the base solver runs. On a bound head, the compiler lifts
penetrating profile rings along the scalp normal by up to one profile radius. It preserves intentional
strand contacts in a braid or tie. Check the replay and the four views
before export. Manual mesh edits are outside the recipe replay.

Closed-Loop Concept-Art Hair Matching & Isolated Strand Editing
===============================================================

Match stylized hairstyles quantitatively to concept art or turnaround references inside **Stylized Hair**
(:menuselection:`+ --> Model --> Stylized Hair`) without rebuilding untouched hair locks:

* **LOCK_ID & Semantic ``cm²`` Turnaround Diff**: ``hair_turnaround_compare(render_mode='SEMANTIC_DIFF')`` (and
  ``LOCK_ID``) reports calibrated physical ``missing_cm2``, ``excess_cm2``, and per-lock weighted shift vectors.
* **Surgical In-Place Single-Lock Patching & 3D Strand Gizmo**: ``stylized_hair_spec(target_root=..., patch_ops=[...])``
  updates, moves, adds, deletes, or renames targeted locks while preserving exact Mesh UIDs on all untouched sibling
  locks, paired with an interactive 3D viewport strand gizmo and epipolar rail-pair reconstruction.

Layered Realistic Snow & Winter Environment System
==================================================

Build and simulate 12-layer winter environments identically across macOS, Windows, and Linux from **Fluids, Particles
& Expressions** (:menuselection:`+ --> Model --> Fluids, Particles & Expressions`, **Winter Snow** tab; ``snow_env_ops``),
**Sky & Sun**, and **Weathering**:

* **Optical Snow, 22° Arctic Ice Halo & Whiteout**: combines ``ShaderNodeTexAngeloSnow`` (two-stream subsurface reach
  + EEVEE/Cycles chromatic crystal glints), pure-shader 22° ice halo + parhelia sundogs + vertical sun pillar
  (``ice_halo``), ``WHITEOUT`` sky look, and Aeolian wind-aligned snowdrifts, sastrugi, and tree-wells.
* **5-Backend GPU/CPU Dirty-Tile Snow Tracks & GN Weather**: Metal/CUDA/HIP/oneAPI/CPU dirty-tile heightfield solver
  (boot sole SDF, swept spheres/wheels, raised rims, angle-of-repose slumping, wind-sheltered refill driving 32-bit
  float RGBA GN displacement), non-destructive GN Snow Caps & ``WINTER_SNOWFALL`` weathering, and zero-bake Scene-Time
  GN Snowfall & Spindrift.

Game Level Design & Greybox Blockout Toolkit
============================================

Block out metric-locked game levels across macOS, Windows, and Linux inside **Game Dev Studio**
(:menuselection:`+ --> Inspect --> Game Dev Studio`, **Blockout** tab; ``level_blockout_ops`` &
``angelo_measure(kind='TRAVERSAL')``):

* **12 Live Parametric Shapes & Auto-Healing Booleans**: Box, Stair, Ramp (with auto smooth Ramp Collision proxy),
  Arch, Bridge, L-Room, Corridor, Cylinder, Wall, Doorway, Window, and Platform backed by ``MANIFOLD`` Solid/Cutter/Room
  CSG Booleans and EEVEE=Cycles triplanar metric grid shaders in 8 semantic LD categories.
* **Player Metrics, Traversal Audits & Engine Marker Export**: ``FPS_STANDARD``, ``THIRD_PERSON``, ``PLATFORMER``, and
  ``CUSTOM`` profiles with 6 traversal verdicts (``WALKABLE``, ``STEP_UP``, ``JUMPABLE``, ``MANTLE``, ``TOO_STEEP``,
  ``UNREACHABLE``), parabolic jump-arc checks, viewport walkability/sightline overlays, and lossless glTF
  ``extras.angelo_ld_marker`` export for Unreal, Unity, Godot, and Three.js.

Dynamic Flex Folds & Stretch Shading
====================================

Add real-time, zero-mesh-edit, pose-driven clothing creases and sheer fabric stretching to any rigged garment or
character across macOS, Windows, and Linux inside **Garment Studio** (:menuselection:`+ --> Model --> Garment Studio`,
**Dynamic Flex Folds** section; ``flex_folds_ops``):

* **Post-Armature Anisotropic Strain & Pure-C Joint Drivers**: installs a zero-Python Blender 5.3 Geometry Nodes
  modifier (``Angelo_FlexFolds_GN``) computing live per-vertex compression, tensile stretch, and directional fold axes
  from rest geometry (never hijacking UV channels), dual-gated by pure-C Simple Expression joint-bend drivers across
  knees, ankles, toes, hips, waist, chest, elbows, wrists, custom bone pairs, and soft tissue.
* **EEVEE Next = Cycles Procedural Creases, Black-Safe Blend Modes & Sheer Stretch**: non-destructively splices into
  Principled BSDF, Anime NPR, and v4.1.0 ``ShaderNodeTexAngeloCloth`` with 8 fabric/skin presets (``STOCKINGS``,
  ``DENIM``, ``LATEX``, ``COTTON``, ``LEATHER``, ``LOOSE_CLOTH``, ``SOFT_KNIT``, ``SKIN``), ``PINCH_POINTS`` and
  ``ROLLS`` creases, ``DARKEN``/``MULTIPLY``/``REPLACE`` shadow blend + ridge ``Sheen`` (visible even on pure black
  fabric), opposite-side sheer-tights translucency + denser bunched folds, camera-distance fade, orange/blue
  compression debug shading, and 1-click verbatim material restore (``REMOVE``).
* **3D Fold-Zone Gizmos, Drawn Creases, Resting-Wrinkle Suppression & MIT Engine Shaders**: place/orient zones with
  click-drag handles (``angelo.flex_folds_place_zone``), rasterize hand-drawn crease strokes, auto-detect and hide
  static baked outfit wrinkles when straight (fading them back in on bend), safely test bends with guaranteed rest-pose
  restore (``PREVIEW_BEND``), and export SHA-256 verified clean-room **MIT** runtime shaders for **VRChat Built-in**
  (+ Editor-only UV2 C# helper), **Unity URP**, **Unreal Engine 5**, **Godot 4**, **Three.js TSL**, and **Quest/VRM**
  baked fallback maps.

Weighted Cinematic Camera Studio
================================

Direct physically grounded, weighted camera moves—or audit and auto-fix any animated camera—across macOS, Windows,
and Linux inside **Light Mixer & Camera** (:menuselection:`+ --> Create --> Render --> Light Mixer & Camera`,
**Camera** tab > **Weighted Cinematic Camera**; ``cine_camera_ops``):

* **18 Physical Camera Supports, Kerb Smoothing & 120 Hz Dynamics Solver**: compiles declarative camera marks,
  holds, spherical arm/orbit arcs, shot-size framing (``EXTREME_CLOSE_UP`` through ``WIDE`` & ``OVER_SHOULDER``), and
  lagged ``TRAIL``/``FOLLOW`` tracking across ``LOCK``, ``HEAD``, ``SLIDER``, ``DOLLY``, ``PEDESTAL``, ``JIB``,
  ``CRANE``, ``SHOULDER``, ``HIP``, ``STABILIZER``, ``LOW_STABILIZER``, ``TRINITY``, ``GIMBAL``, ``VEHICLE``,
  ``ARM_CAR``, ``DRONE``, ``FPV`` (lookahead lateral-G banking), and ``VIRTUAL`` with 2nd-order sub-stepped springs,
  gentle kerb elevation lifting, mass scaling, cadence-coupled operator breathing/steps/tremor, reversal auto-stops,
  and mid-shot **pass** handoffs on a non-destructive parent rig (1-click ``BAKE_SHOT`` or lossless ``REMOVE_SHOT``).
* **Decoupled Cinematography Timing & 7 Cinema Lens Kits**: independent late-settling aim, overshooting whip pans,
  diopter-space (``1/d``) focus pulls, log-focal (``ln(mm)``) zooms, and 7 format-accurate optical kits
  (``CLASSIC_S35``, ``FAST_PRIME_S35``, ``VINTAGE_FF``, ``LARGE_FORMAT``, ``ANAMORPHIC_2X``, ``SUPER_16``,
  ``CINE_ZOOM``) chaining directly into **Camera Look** for cross-platform focus breathing, cos⁴ vignette, halation,
  and anamorphic streaks.
* **96 Hz Camera Critic, Pan Stutter, BVH Clearance & Multi-Shot Cut Continuity**: audits any Blender camera (or an
  entire **Storyboard & Previs** sequence via ``AUDIT_STORYBOARD``) at 96 Hz+ for kinematic ``FAULT``s, pan stutter
  (``pan.stutter``), native ``BVHTree`` swept scene-mesh collisions (``set.touch``), frustum framing
  (``frame.leaves``), thin-lens Circle-of-Confusion softness (``frame.soft``), and consecutive-cut editorial
  continuity (180° ``cut.line``, 30° ``cut.jump``, ``cut.eyeline``, ``cut.direction``), with verified bisection timing
  ``AUTO_FIX``, footstep Timeline Markers, and optional viewport-only rig proxies.

Sewing-Driven Gather Folds
==========================

Generate physically gathered skirts, ruffles, peplums, sleeves, and ruched pinch folds from tension-only loose sewing
edges across macOS, Windows, and Linux inside **Garment Studio** (:menuselection:`+ --> Model --> Garment Studio`,
**Gather & Sew (Sewing Folds)** section; ``garment_procedural_shell(operation="SEW_GATHER_FOLDS")``):

* **Smart Multi-Mode Authoring**: ``AUTO`` (detects two-object or multi-island ``BRIDGE_RIMS`` vs single-island
  ``SKIRT_GATHER``), ``SKIRT_GATHER`` (world-space gathered panel with metric ``UVMap`` + packed ``UVMap_Packed`` and
  armature rim weight transfer), ``BRIDGE_RIMS`` (bridges detached rims across one mesh or two objects via
  ``garment_object``), and ``SURFACE_TUCKS`` (non-overlapping pinch/ruching tucks on ``OPENING``, ``MID_BAND``,
  ``SELECTION``, or ``VERTEX_GROUP``) with ``RADIAL``, ``STAGGERED_TUCKS``, and ``DIRECTIONAL_PLEATS`` patterns and
  ``LOOP_NORMAL`` orientation for angled cuffs or scaled/rotated FBX meshes.
* **Unilateral Ramped Sewing & Watertight Seam Finish**: tags sewing threads with ``angelo_sew_thread`` (preserving user
  drawstrings/wires), simulates with tension-only progressive seam ramping across CPU/Accelerate, Metal, CUDA, and NumPy
  (``ramp_seams``, ``loose_edge_filter="TAGGED_FIRST"``, ``has_floor="AUTO"``), bridges watertight seam faces
  (``seam_finish="BRIDGE_FACES"``) or hands off pinned threads directly to **Live Cloth Drape** (**Stage for Live
  Drape**), and pairs with ``planned_ba_ratio`` + gather-safe seam welding in ``garment_pattern_graph``.

Contract: :doc:`garment_studio`.

Node Editor Auto-Layout (Left-to-Right)
=======================================

Every native Blender Node Editor in Angelo — Shader (Object, World, Light, Line Style), Geometry Nodes, Compositor
(Blender 5.3 ``compositor_effects`` stack), and Texture (explicitly excluding ``ANGELO_GenerationFlowTree``) —
distributes newly created and agent-authored node graphs left-to-right without overlapping nodes by default across
macOS, Windows, and Linux:

* **Anchor-Aware Size-Accurate Left-to-Right DAG Layout**: models Blender 5.3.1 node bounds accurately (Principled
  BSDF collapsed/open panels, ColorRamp, Image Texture, Curves, unlinked 4-row Vector/Rotation inputs, centered
  collapsed ``node.hide`` nodes, ``NodeReroute``, ``show_preview`` top clearance, ``NodeFrame`` ``label_size`` and
  ``shrink=False`` rectangles, and Matsynth nodes), pins primary inputs (``NodeGroupInput``, ``CompositorNodeRLayers``,
  multi-consumer ``TexCoord``) on the left and outputs on the right, packs columns vertically via L2-optimal centered
  Pool-Adjacent-Violators (PAV) alignment so fan-in PBR inputs sit centered with zero droop, groups Geometry Nodes
  Repeat/Simulation/Foreach/Closure zone interiors, preserves artist-authored ``NodeFrame`` groups, and keeps arranged
  graphs centered in view.
* **Synchronous, Undo-Safe Automatic Layout Across All Agent & Studio Paths**: enabled by default via
  :menuselection:`Preferences --> Auto-arrange node graphs left-to-right` and the Node Editor header **Node Layout**
  popover (**Auto-Arrange New Graphs**). Runs strictly synchronously inside the originating Undo step (never via an
  uncontrolled background timer) on ``node_graph_patch`` (``auto_layout=true`` default; non-creating existing-target
  ``{"op": "layout"}`` step; omits manual coordinates unless requested), ``material_pbr_setup``, ``material_pbr_preset``
  (including Matsynth presets), ``shader_nodes``, ``geometry_nodes``, ``scene_hygiene_ops`` (``WORLD_SETUP``),
  ``world_configure``, unplaced ``node_edit`` additions (rigid L->R sub-block local placement keeping existing artist
  nodes untouched), reviewed ``angelo_execute_python`` scripts (lazy-snapshot ``ScriptPass`` returning
  ``node_graphs_auto_arranged`` readback and skipping opened ``.blend`` files or rollback dry-runs), all
  ``angelo_scene_program`` studio builders, and live studio corner cards — never touching saved ``.blend`` layouts,
  Undo/Redo, or manual Shift+A placements.
* **One-Click Node Editor Controls**: click the **Arrange** icon in any native Node Editor header (showing Auto-Arrange
  state alongside the always-accessible **Node Layout** popover with Compact/Standard/Spacious presets and **Frame
  Result**), or use the **Node** menu, right-click context menu, :menuselection:`View --> Angelo --> Quick Helpers`, or
  :kbd:`F3` > *Arrange Nodes Left-to-Right* to run ``angelo.node_graph_arrange`` (full tree or obstacle-aware
  **Arrange Selected**, skipping no-op Undo writes), or **Tidy with Frames & Reroutes…**
  (``angelo.node_graph_coauthor_tidy``, preserving muted links, multi-input order, and customized frames).

Exact IPC Cloth, Volumetric Soft Bodies, Inflatables & Cosserat Hair
====================================================================

Simulate guaranteed zero-self-intersection cloth, volumetric Finite-Cell soft bodies on arbitrary open or closed
meshes, closed-shell ideal-gas inflatables, drop-in Blender Cloth/Soft Body modifier bakes, and direct banded
:math:`O(N)` Cosserat rod hair across macOS (Apple Metal GPU + CPU), Windows (NVIDIA CUDA + CPU), and Linux
(NVIDIA CUDA + CPU) — compiled directly into ``bf_intern_angelo_deformable`` with zero extra runtime downloads:

* **Zero-Self-Intersection IPC Cloth & Measured Fabrics**: run ``deformable_physics_sim(solver_mode="IPC_EXACT")``
  or click **Exact IPC Drape** / **Exact IPC Bake Anim** inside **Garment Studio** (:menuselection:`+ --> Model --> Garment Studio`) to solve
  tightly folded garments with continuous collision detection (CCD), logarithmic contact barriers, all 16 Kawabata
  KES presets plus 5 lab-measured fabrics (``MEASURED_COTTON``, ``MEASURED_DENIM``, ``MEASURED_JERSEY``,
  ``MEASURED_SILK``, ``MEASURED_LEATHER``) and calculated SI elastomer sheet (``MEASURED_RUBBER``), and physical
  sharp-edge tearing (``tear_strength_nm`` in N/m).
* **Volumetric Finite-Cell Soft Bodies & Ideal-Gas Inflatables**: simulate real volume-preserving squishy solids
  on closed *or* open-hole triangle meshes without manual tetrahedral meshing via ``role="SOFT_BODY"`` and 8 presets
  (``GUMMY_BEAR``, ``FLESH_TISSUE``, ``PLUSH_CUSHION``, ``BOUNCY_BALL``, ``SQUISHY_RUBBER``, ``SOFT_JELLY``,
  ``FIRM_FOAM``, ``STIFF_SILICONE``), inflate cushions/pillows/balloons with ideal-gas internal pressure
  (``pressure_preset="CUSHION_SOFT"|"PILLOW_PLUMP"|"BALLOON_LATEX"|"INFLATABLE_MATTRESS"`` or explicit
  ``pressure_pa``/``gas_stiffness_pa``), or couple cloth (including multi-zone stiffness ``fabric_zones``) and
  volumetric soft bodies two-way — on static meshes or animated rigged characters (``armature``, ``measure_gap_metrics``)
  — in ``multiphysics_coupled_sim(solver_mode="IPC_EXACT")``, ``body_jiggle_ops(mode="COUPLED_IPC")``, and the
  **Multi-Physics, Fracture & World** card.
* **Drop-In Blender Cloth & Soft Body Modifier Baker**: click **Bake with Angelo Exact IPC** inside
  **Properties > Physics > Cloth** or **Soft Body** (``angelo.ipc_bake_modifier`` or
  ``deformable_physics_sim(operation="BAKE_MODIFIER")``) to read native Blender modifier stiffness, mass, pin
  groups, collision objects, and scene frame ranges and write native ``.bphys`` point caches (``MODIFIER_CACHE``)
  or Shape Keys directly into Blender's timeline playback, with **Free Cache**, **Restore Previous**, and
  **Inspect Mesh** preflight controls.
* **Direct Banded O(N) Cosserat Rod Hair**: run ``hair_dynamics_sim(operation="BAKE_COSSERAT")`` (or **Cosserat Rod Bake**
  inside **Character & Hair Studio > Hair Sim** / ``angelo.hair_dynamics_cosserat_bake``) on Blender
  ``CURVES``, ``CURVE``, or particle hair meshes with 8 measured keratin fibre presets (``HUMAN_HAIR``..``BRISTLE``),
  groom-hold shaping, wind, and exact body collision (accelerated on NVIDIA CUDA on Windows/Linux and multi-threaded
  CPU SIMD across macOS, Windows, and Linux).

Contract: :doc:`garment_studio`.

Jolt 5.6 Multi-Threaded Rigid Bodies & Bonded Structural Destruction
====================================================================

Simulate multi-threaded, double-precision, cross-platform deterministic rigid bodies, constraints, and
bonded structural destruction across macOS, Windows, and Linux via Blender's bundled **Jolt Physics 5.6.0**
library — compiled natively into ``bf_intern_angelo_jolt`` with zero extra downloads and zero legacy
Bullet regressions:

* **Drop-In Rigid Body World Baker**: configure bake mode, CCD, concave auto-decomposition, and bonded
  destruction under **Options** and click **Bake with Angelo Jolt** (native Blender ``.bphys`` point
  cache) or **Keyframes** (non-destructive copy-on-write 6-DOF Actions preserving existing drivers/NLA
  and reversible via **Reset Rest**) inside **Properties > Scene > Rigid Body World** or **Properties >
  Physics > Rigid Body** (``angelo.jolt_bake_world``, **Multi-Physics, Fracture & World** card's **Jolt
  Bake**, or ``multiphysics_coupled_sim(operation="BAKE_WORLD"|"INSPECT_JOLT")`` across desktop and
  ``angelo-server:cpu``). Supports ``ACTIVE``/``PASSIVE``, animated ``KINEMATIC`` impactors & mid-sim
  kinematic-to-dynamic handoffs, ``lock_location``/``lock_rotation`` DOF locks, 20-bit collision
  collections (including mask ``0``), mirrored negative-scale winding correction, ``BOX``/``SPHERE``/
  ``CAPSULE``/``CYLINDER``/``CONE``/``CONVEX_HULL``/``COMPOUND``/static ``MESH`` shapes, automatic
  multi-hull convex decomposition for dynamic concave ``MESH`` bodies, continuous collision detection
  (CCD), and all 8 Blender Rigid Body Constraint types (``FIXED``, ``POINT``, ``HINGE``, ``SLIDER``,
  ``PISTON``, ``GENERIC``, ``GENERIC_SPRING`` linear + angular, ``MOTOR``) with substep-invariant,
  momentum-conserving breaking.
* **Bonded Structural Destruction**: ``material_fracture_sim`` (default ``solver_mode="AUTO"`` ->
  ``JOLT_5_6``; preserves the intact source mesh and copies materials/UVs/interior masks onto keyframed
  shards) and ``multiphysics_coupled_sim(solver_mode="JOLT", bonded_destruction=True)`` build
  substep-invariant O(N) spatial-AABB notched-interface tensile/shear shard bond graphs (wood, glass,
  concrete, Voronoi, or custom MPa) that hold cracked structures rock-solid under gravity until impact
  stress breaks bonds dynamically into colliding, tumbling 6-DOF debris clusters.

Offline Interactive Guided Lessons & Card Control Spotlighting
==============================================================

Built-in, zero-LLM interactive **"Watch, or take over at any moment"** tutorials in the chat bar
(:menuselection:`+ --> Learn`; or :kbd:`F3` > *Start Interactive Lesson*, ``angelo.learn_lesson_start``), working
identically across macOS, Windows, and Linux:

* **6 Starter-Scene Lessons**: hands-on offline walkthroughs for *Stylized Hair: Panels & Marker*, *Hair Salon: Braid
  & Zone Dye*, *Flex Folds: Pose-Driven Creases*, *Level Blockout: Stairs & Jump Audit*, *Cine Camera: Rigs & 96 Hz
  Critic*, and *Winter Snow: Glints, Tracks & Halo*, each spawning a lightweight procedural starter scene inside a
  dedicated ``Angelo_Lesson`` collection with zero downloads.
* **Watch, or Take Over at Any Moment**: live **Show Me** playback animates 3D ghost stroke tracers and runs
  real studio operations across all 6 lessons (including a 2-bone rigged sleeve for Flex Folds, Hair Salon, Level
  Blockout, Weighted Cine Camera, and Winter Snow); clicking or pressing any modeling key in the viewport or
  clicking a spotlighted studio card control hands control over immediately without dropping input, distinct
  per-step predicates mark manual steps **Done**, and **< Back** restores reversible per-step checkpoints cleanly.
  Session-scoped ownership preserves kept artist work and restores ``scene.camera`` on exit.
* **Validated Studio Card Control Spotlighting**: both offline lessons (which auto-open and expand the owning card
  section via ``reveal_control``) and AI Coach Mode (``angelo_coach_guide`` with ``action="LIST_CONTROLS"`` or
  ``action="SHOW"``, ``highlight_control="<card_kind>:<action>"``, ``spotlight_hint="..."``) draw an animated,
  scroll-safe external focus halo and wrapped micro-hint over matching controls, reporting live visibility status
  (``VISIBLE`` | ``SECTION_CLOSED`` | ``CARD_CLOSED`` | ``UNKNOWN_CONTROL`` + ``did_you_mean``).

Contract: :doc:`learn_mode`.

Shapeable Hair Drawing Panels, Panel Marker Painting & Sub-Assembly Migration
=============================================================================

Artist-ergonomic stylized hair upgrades hosted in the chat bar (:menuselection:`+ --> Model --> Stylized Hair`,
``stylized_hair_panel``) across macOS, Windows, and Linux:

* **3D Hair Sketch Plan** (hotkey **T**, ``angelo.hair_sketch_plan``): draw or spawn thin white non-renderable 3D
  hairstyle planning lines directly over the head (front, side, or any angle) before modeling.
* **Soft-Falloff Shapeable Drawing Panels** (hotkey **S**, ``angelo.hair_panel_shape``): drag green control points
  directly on curved Drawing Panels with a yellow **Soft** falloff reach ring (``[`` / ``]``), live X-symmetry, and
  scalp BVH clearance without entering Edit Mode.
* **Panel Marker Strand Painting & Compilation** (hotkey **A**, ``angelo.hair_panel_paint`` / ``angelo.hair_panel_compile``):
  paint rainbow Lock-ID strands directly in multi-island panel UV space root-to-tip, outline wide locks (visible 3D
  preview contour + translucent fill) and right-click inside to auto-fill, hold **Ctrl** to erase (splitting gaps
  cleanly), mirror with **X** (with live mirror ghost stroke), cycle **Trunk → Branch → Twig** tiers with **Q**,
  undo strokes with **Backspace**, inspect all panels' silhouettes together in 3D, and press **Enter** (or **Compile
  Strands**) to emit clean thickened quad hair locks with Strip UVs and canonical ``angelo_hair_spec_json`` writeback.
* **One-Click Hair/Tail Sub-Assembly Migration & Head Proxy** (``angelo.hair_migrate_subassembly`` /
  ``angelo.hair_head_proxy``): drop clean-room procedural sub-assembly cards (``FLUFFY_TAIL``, ``TWIN_TAILS``,
  ``ANIME_BANGS``, ``SIDE_BRAID_ACCENT``, ``AHOGE_CREST``) or pick another ``.blend`` via **From .blend…** with
  strict donor filtering, tracked datablocks, and automatic ``hair_refit_avatar`` alignment, plus an optional
  centered ``ANIME_HEAD`` / ``REALISTIC_HEAD`` / ``CHIBI_HEAD`` proxy with a true shaped-surface patch overlap readout.

Contract: :doc:`stylized_hair`.

Adaptive Facial Temporal Smoothing & GNM Capture Stabilization
==============================================================

Pure-NumPy, zero-phase, region-adaptive facial capture de-jittering across macOS, Windows, and Linux — hosted inside
existing **Animator Pack** (:menuselection:`+ --> Rig --> Animator Pack`, **MoCap > Clean** and **MoCap > Video** tabs),
**Character Studio** (:menuselection:`+ --> Model --> Character Studio`, **Realistic Human Head & Body** in both
**Head** and **Body** modes), and **Face Expressions** (``FaceCard`` and ``angelo.face_capture``) with zero external
downloads or GPU requirements:

* **Blink-Safe, Saccade-Safe Region-Adaptive Filtering (24–120 fps)**: groups OpenXR 68, ARKit 52, VRM/VRoid/VRChat/MMD,
  and custom shape-key or Face Control Board channels into 7 anatomical classes (left/right/paired eyelids, gaze lids,
  mouth/speech/tongue, upper/mid face, and generic) with FPS-invariant physical-stride velocity gating and shot-cut
  partitioning so stationary idle jitter is strongly damped (typically 70–95% on synthetic/captured idle tremor) while
  2–3 frame blinks, single-eye winks, rapid eye saccades, and speech plosives preserve their peak timing with zero phase
  lag. Both **Quaternion** and **Euler** (e.g., GNM ``XYZ``) eye bones are stabilized automatically.
* **Single-Pass GNM & Video Capture Stabilization + Hardened External GNM ``.npz`` Import**: enabled by default on
  GLR-Small facial tracking (``gnm_head_studio`` ``VIDEO_FACE_CAPTURE`` and ``mocap_studio_ops`` ``VIDEO`` with
  ``smoothing`` / ``face_smoothing`` in ``ADAPTIVE`` | ``LIGHT`` | ``STRONG`` | ``NONE``; single-pass with zero double
  smoothing), plus hardened import and stabilization of external Google GNM OpenXR parameter ``.npz`` archives
  (``params_npz_path`` — including head rotation onto the ``Head`` bone, anti-zip-bomb preflight, and non-finite guards).
* **Non-Destructive Partial-Range Splicing, Raw | Smooth A-B Preview & One-Click Revert**: run
  ``gnm_head_studio(operation="STABILIZE_FACE", source="AUTO"|"RAW"|"ACTIVE", revert_raw=...)`` or
  ``mocap_studio_ops(operation="CLEAN", args={"mode": "FACE_ADAPTIVE"|"REVERT_FACE"|"FIX"|"CHECK", "include_face": True})``
  on any animated face mesh, Control Board, or rigged character (including multi-mesh VRM characters). Partial
  ``frame_start``..``frame_end`` edits splice cleanly while keeping out-of-range keys and Bezier handles untouched,
  re-tuning always reads from the preserved immutable raw Action (never compounding smoothing), and artists can toggle
  **Raw | Smooth** or click **Revert Raw** directly in the existing cards. ``angelo.face_capture`` and live recordings
  default to **Adaptive (Blink-Safe)** smoothing applied at native capture rate before downsampling.

Contract: :doc:`gnm_body` and :doc:`face_expressions`.

Sparse-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam
============================================================

Simulate up to 5 million GPU-accelerated liquid particles with coupled capillary surface tension, continuous pour
inflow, watertight animated ``.usdc`` surface meshing (with native USD ``velocities`` for Cycles motion blur), 3-part
outward-normal Fresnel surface bubbles, and BFECC/MacCormack steam plumes natively across macOS (Apple Metal +
parallel C++17 CPU), Windows (NVIDIA CUDA / AMD HIP + parallel C++17 CPU), and Linux (CUDA / HIP + parallel C++17
CPU; Intel oneAPI hosts run parallel CPU in ``AUTO`` and explicitly refuse ``backend="ONEAPI"``) — compiled directly
into ``bf_intern_angelo_gpu_sim`` with zero NVIDIA Warp or external runtime dependencies, hosted inside **Fluids,
Particles & Expressions** (:menuselection:`+ --> Model --> Fluids, Particles & Expressions`, **Simulation** tab with
**Liquid | Smoke & Fire | Particles | Math** sub-modes):

* **Sparse 8×8×8-Tiled GPU APIC Liquid Solver (``fluid_liquid_sim``)**: select ``solver_mode="APIC_SPARSE"`` (or
  ``"AUTO"`` for any named preset, ``quality_tier``, pour stream, vessel, surface tension, sequence cache,
  ``cell_size_m``, or ``particle_count >= 4096``) with preset-first defaults across ``ESPRESSO_POUR``,
  ``WATER_SPLASH``, ``HONEY_DRIP``, ``MILK_POUR``, and ``CHAMPAGNE_FIZZ`` plus calibrated ``quality_tier``
  (``DRAFT`` / ``PREVIEW`` / ``FINAL`` / ``HERO``). Features sparse 8×8×8 tile allocation with explicit tile-capacity
  and 512³ domain validation (zero silent truncation), affine particle-in-cell (APIC) P2G/G2P transfers, zero-sync
  GPU Symmetric-RBGS Preconditioned CG (``PCG_RBGS`` on Metal/CUDA/HIP) and CPU Geometric Multigrid–Preconditioned CG
  (``MGPCG``) pressure coupled with free-surface ghost-fluid capillary surface tension (:math:`\sigma \kappa`) and
  measured post-projection divergence, adaptive CFL/capillary/viscosity substepping, composed union of evaluated
  scene-mesh SDF and analytic lathe vessel colliders (``ESPRESSO_CUP``, ``TUMBLER_GLASS``, ``BOWL`` with optional
  ``spawn_container=True``), zero-lag watertight Marching Cubes surface extraction to atomic animated OpenUSD
  ``.usdc`` (``MeshSequenceCache``) + Geometry Nodes ``Angelo_PoolSmooth``, and EEVEE = Cycles liquid materials
  (including Espresso Crema subsurface scattering + 3-scale micro-foam Voronoi pores). Supports same-program
  ``alias`` chaining and read-only ``fluid_liquid_sim(operation="INSPECT_APIC")`` capability inspection.
* **3-Part Non-Spherical Surface Bubbles & Micro-Foam Specks (``fluid_whitewater_sim``)**: pass
  ``bubble_mode="SURFACE_BUBBLES"`` (with ``liquid_object`` or same-program ``"$alias"``) to generate time-sampled
  animated ``.usdc`` outward-normal meniscus collars, recessed liquid bowls, and thin-film Fresnel domes (smooth
  shaded, tagged by vertex/part ID with EEVEE = Cycles dual-part shader) plus drifting micro-foam specks coupled to
  stationary or rising liquid pools and container walls.
* **Native GPU/CPU BFECC / MacCormack Steam & Smoke Sequences (``fluid_vdb_sequence``)**: pass
  ``advection_mode="BFECC"`` (default) and optional ``liquid_object`` / ``"$alias"`` coupling to simulate crisp
  curling white steam plumes (``sim_mode="STEAM_PLUME"``, ``material_blackbody=False``, auto-fitted cup domain,
  world-aligned ``domain_min``, exact ``frame_offset = frame_start - 1``) with Fedkiw vorticity confinement,
  divergence-free 2-octave curl turbulence, downward pour-stream entrainment, rising liquid surface emission,
  atomic per-frame OpenVDB ``frame_####.vdb`` streaming tracked by ``sim_cache_manage`` (including
  ``MeshSequenceCache`` relocation remapping), and Undo-journaled ``fast_volume_shading=True`` Cycles volume tuning.

Contract: :doc:`v400_studios` and :doc:`native_coverage`.

Portrait-to-Head PBR Bake, 31-mm Sliders & Anchored 3D Facial Hair
==================================================================

Clean-room, 100% commercial-safe realistic portrait head reconstruction, millimeter anatomical sculpting, and
barycentric-anchored 3D facial hair hosted inside **Character Studio** (:menuselection:`+ --> Model --> Character Studio`,
**Realistic Human Head & Body** section) across macOS, Windows, and Linux with zero non-commercial weights or new
model downloads:

* **Multi-Photo Portrait Fit & 4-Map UDIM 1001 Skin PBR Bake (``PHOTO_TO_HEAD``, ``BAKE_SKIN_PBR``)**: pass 1–5
  portrait/side-profile photos (``photo_paths``) to jointly solve a shared Apache-2.0 Google GNM v4.0 identity via
  Schur-complement GLR-Small fitting with per-view focal/pose estimation, outlier view rejection, and clean
  ``neutralize_expression=True`` resting-head recovery. Automatically bakes packed **Base Color**, **OpenGL Tangent
  Normal**, **Anatomically Zoned Roughness**, and **glTF-Ready Crevice AO** maps strictly onto skin UDIM 1001 using
  CIE Lab exposure alignment across views, 3-band spatial frequency fusion, bilateral symmetry fill, CIE Lab
  scalp/ear/neck tone synthesis, and seamless 3D tri-planar micro-pores.
* **31 Calibrated Millimeter Anatomical Sliders, Coupled Decoupling & Versioned Rollback (``EDIT_SLIDERS_MM``,
  ``LIST_SLIDERS``, ``HISTORY_REVERT``, ``INSPECT_HEAD``)**: sculpt skull, forehead, brows, temples, eyes, ears,
  nose, cheeks, lips, jaw, chin, double chin, and neck in exact physical millimeters with 10 unilateral
  ``_left``/``_right`` asymmetric controls (51 addressable sliders), harmonic mesh-Laplacian smoothing, rigid
  eyeball/eye-bone tracking, coupled ``keep_sliders`` cross-influence solving (moving requested features while
  holding neighboring features steady), fold guards, and non-destructive versioned snapshot rollback (``v001``,
  ``PREV``, ``BASE``).
* **Standalone Barycentric-Anchored 3D Facial Hair (``GROOM_FACIAL_HAIR``)**: generate editable 3D **eyebrows**,
  **eyelashes**, **mustache**, **beard**, and **stubble** directly on GNM or CC0 heads (presets ``BROWS_LASHES``,
  ``STUBBLE``, ``MUSTACHE``, ``GOATEE``, ``SHORT_BEARD``, ``FULL_BEARD``, ``LONG_BEARD`` or per-region density,
  length, thickness, sweep, lift, and color) as Blender 5.3 Hair ``CURVES`` (Principled Hair BSDF) or GLB/FBX-ready
  ``MESH_STRANDS``, bound via triangle-vertex barycentric Darboux frames so every follicle root stays 0.00 mm locked
  to the skin surface across every ``UPDATE_IDENTITY``, ``EDIT_SLIDERS_MM``, ``HISTORY_REVERT``, and
  ``STITCH_NECK_SEAM`` edit.

Contract: :doc:`gnm_body` and :doc:`native_coverage`.

Anisotropic Micro-Scratches & Directional Surface Imperfections
===============================================================

Add infinite-resolution directional micro-scratches, brushed metal streaks, turned lathe grooves, and polish swirl
marks across macOS, Windows, and Linux inside **Materials & Paint** (:menuselection:`+ --> Model --> Materials & Paint`,
**Weathering > Scratches** sub-tab; **Shader Editor > Add > Texture > Angelo Scratches**; or ``weathering_ops``):

* **Native ``ShaderNodeTexAngeloScratches`` (C++ / EEVEE-BSL / Cycles-SVM / OSL)**: clean-room procedural scratch
  field across 5 finishing patterns (``FINE_WIPE``, ``BRUSHED_FINISH``, ``RANDOM_HANDLING``, ``CIRCULAR_POLISH``,
  ``TURNED_METAL`` with smooth pole falloff) featuring correlated priority-winner crossings, energy-conserving
  pixel-footprint anti-aliasing, and canonical highlight-spread tangent output (:math:`H = N \times S`) wired directly
  into Cycles Principled BSDF (with exact Cycles vertex-domain UV tangent support).
* **Shared-Material-Safe Reversible Splice & Honest Renderer Badges**: extends ``weathering_ops`` with a dedicated
  ``scratches`` payload across 8 finishing presets (``FINE_WIPE``, ``BRUSHED_FINISH``, ``RANDOM_HANDLING``,
  ``CIRCULAR_POLISH``, ``TURNED_METAL``, ``HEAVY_SCUFF``, ``CLEARCOAT_SWIRLS``, ``WIPED_GLASS``), zero-recompile
  per-object attributes, independent ``REMOVE(effect='SCRATCHES')`` verbatim restoration, live viewport capability
  badges (honestly distinguishing Cycles Directional GGX, Coat Approx with exact Principled-to-Glossy sign conversion,
  and EEVEE Glint Preview / Roughness Only), and filter-safe double-angle preconversion for external RGB EXR and glTF
  ``KHR_materials_anisotropy`` maps.

Contract: :doc:`weathering` and :doc:`native_coverage`.

True Folded Pleats, Render-Time 3D Yarn Weave & Cloth Physics Sweep
===================================================================

Production-grade digital tailoring hosted inside Garment Studio (:menuselection:`+ --> Model --> Garment Studio`)
across macOS, Windows, and Linux with zero 2M-polygon brute-force cloth simulation:

* **True Overlapping Flat-Strip Folded Pleats & Exact IPC Crease Memory (``garment_pattern_create``,
  ``deformable_physics_sim``)**: draft ``PLEATED_SKIRT`` (and pleated ``ALINE_SKIRT``) with true crossing-free
  overlapping flat-strip pleats (``pleat_style="KNIFE"|"BOX"|"INVERTED_BOX"|"ACCORDION"|"WAVE"``,
  ``pleat_depth_ratio``), per-row 1:1 unfolded metric ``UVMap`` (< 1% waist/hem stretch), body-cleared waistband
  pinning, auto-sewn side seams, and per-edge ``fold_edge_angles``. In Exact IPC cloth physics, monotonic
  ``fold_memory`` (``0..1``) and ``stiffness_scale`` (``0.05..20``) lock authored crease triangles via multi-fabric
  ``fabric_of`` (keeping pressed pleats sharp while panel interiors drape softly) with tunable **Pleat Fold Hold**
  inside Garment Studio.
* **Render-Time Non-Destructive 3D Yarn-Level Cloth Weave (``garment_procedural_shell`` ``YARN_WEAVE_ADD`` /
  ``YARN_WEAVE_REMOVE`` / ``YARN_WEAVE_INSPECT``)**: simulate a fast 2K–8K-tri cloth mesh, then bind UV-chart-isolated
  3D interlacing warp/weft woven or knitted yarn polylines (``PLAIN``, ``TWILL_2_2``, ``TWILL_3_1``, ``SATIN_4``,
  ``BASKET_2_2``, ``JERSEY_KNIT``, ``RIB_KNIT``; hem-aware ``hem_stripes``, plaid, ply twist, slub, and backlit
  surface-frame micro-fuzz) live onto the animated cloth surface via verified native Blender 5.3
  ``GeometryNodeSampleUVSurface`` (zero Python frame handlers), with early ``GeometryNodeIsViewport`` preview LOD,
  strict hard point caps, scale-invariant ``CURVES`` or ``TUBE_MESH`` rendering, and ownership-verified removal.
* **Multi-Variant Cloth Physics Parameter Sweep & 3D Comparison Grid (``deformable_physics_sim`` ``PARAM_SWEEP`` /
  ``INSPECT_SWEEP`` / ``APPLY_SWEEP_VARIANT`` / ``CLEAR_SWEEP``)**: compare 2–9 stiffness × fold-memory or fabric drape
  variants from a clean ``Angelo_SimRest`` baseline with signed-dihedral ``pleat_retention_pct``,
  ``hem_flare_radius_mm``, ``drape_drop_mm``, and validity-gated rankings, render-hidden side-by-side 3D comparison
  galleries (``Angelo_ClothSweep_*``), and interactive winner selection & 1-click transfer onto the hero garment.

Contract: :doc:`garment_studio` and :doc:`native_coverage`.

Translucent Anime Film Look, Through-Bangs Transparency & Bone-Radial Normals
=============================================================================

Clean-room translucent (*Toumeikan* / lineless anime film) character rendering hosted inside **Anime & Stylized**
(:menuselection:`+ --> Create --> Render --> Anime & Stylized`) and **Stylized Hair**
(:menuselection:`+ --> Model --> Stylized Hair`) across macOS, Windows, and Linux with full **EEVEE Next = Cycles**
parity and zero Python frame handlers:

* **Native Through-Bangs Eye, Lash & Brow Transparency (``puppet_25d_ops`` ``SETUP_THROUGH_BANGS`` /
  ``TOGGLE_THROUGH_BANGS``; **2D-Look 3D > Through-Bangs** subtab)**: compiles ``Angelo_ThroughBangs_GN`` to raycast
  each lash/brow/eye vertex against the live hair/bangs mesh (or multi-lock hair collection / single-mesh VRoid hair
  proxy) along the active Perspective or Orthographic camera ray, pulling only occluded
  geometry smoothly in front of the bangs with ``0.0 px`` screen-space perspective shift, preserving live Shape Keys
  and alpha-cutout textures, fading cleanly at side
  profile angles (``45°–78°``), rendering shadowless camera-ray-only transparent overlays in both EEVEE Next and
  Cycles (automatically suppressed during exports), and exporting clean-room **MIT** runtime shaders for Unity URP,
  Unreal Engine 5, Godot 4, and Three.js (``EXPORT_ENGINE_SCRIPTS(include_through_bangs_shaders=True)``).
* **Deformation-Immune Bone-Radial GN Smooth Normals & Ridge-Safe Rim (``anime_face_normals`` ``mode="BONE_RADIAL"``;
  **Shading & Hair > Bone-Radial GN**)**: compiles ``Angelo_BoneRadialNormals_GN`` anchored to the posed ``Head``
  bone using covariant inverse-transpose normal transport (exact under non-uniform and negative scales) so ellipsoidal
  shading normals never tear or crease during Armature animation or hair sway, while writing the
  pure smooth normal to ``angelo_smooth_normal`` (``CORNER``) to drive ridge-safe rim lighting in
  ``AngeloNPRStylized`` v2 and Cycles without thin-mesh silhouette spikes.
* **Translucent Film Shading, Layered Parallax Hair Luster & 3-Elevation RGB Face SDF**: adds the ``TOUMEIKAN`` look on
  ``anime_cel_shader`` (soft pastel shadow terminator, per-light backlit forward-scatter wrap, and ridge-safe rim in
  EEVEE Next & Cycles), ``TOUMEIKAN_POM`` on ``stylized_hair_highlight`` (multi-layer tangent-space procedural parallax
  anisotropic hair luster with front-bang skin bleed), and 3-elevation RGB Face SDF baking on ``anime_face_sdf_shader``
  (``R`` eye-level, ``G`` overhead, ``B`` under-lit blended smoothly by light pitch with live ``Head``-bone drivers and
  multi-material VRoid slot preservation, plus ``look_preset="TOUMEIKAN"``).

Contract: :doc:`anime_toolkit`, :doc:`puppet_25d`, and :doc:`native_coverage`.

Coupled Parametric Character Recipe, Face Curves, Multi-Tier Skirts & Secondary Chains
======================================================================================

A clean-room, cross-platform (macOS, Windows, and Linux) coupled parametric character pipeline hosted inside
**Character Studio**, **Garment Studio**, **Anime & Stylized**, and **Animator Pack** (zero net-new top-level MCP
verbs, zero new floating studio cards):

* **Live Coupled Character Parameter Graph & Millimeter Cross-Section Spec** (``char_measure``
  ``include_cross_sections=True`` & ``char_proportion_sculpt``; **Character Studio > Proportions**):
  extracts and fits 2D-art millimeter cross-section profiles (``cross_section_table_mm``, including ``ARM_L``/``ARM_R``
  and facing-axis-aware triangle slicing), exposes a unified ``body_fat`` (``-1..1``) control backed by an owned
  ``_Angelo_ParamBase`` rest shape key so repeated edits and neutral resets never compound, and cascades body
  deformations onto bound garments (BVH normal-aware body clearance preserving relative shape keys and
  ``skirt_length_scale``), barycentric-Darboux-anchored trims/face curves (scale-invariant exact triangle lookup with
  reflection handedness), hair (``hair_length_scale`` and rest-RGB non-compounding HSV ``hair_hue_shift`` isolating
  shared materials), and deform armature bones (``cascade_armature`` from immutable rest snapshot), saving a
  reproducible ``angelo_char_recipe_v1`` payload on the character.
* **Art-Traced Parametric 2D Face Curves & Idol Pupil Shapes** (``anime_eye_kit``; **Anime & Stylized > Face Curves &
  Pupils** and ``angelo.anime_face_curves``): projects parallel-transported tapered 2D-art millimeter spline ribbons
  (``face_curve_preset=IDOL_STAR|SHARP_CAT|SOFT_SHOJO|COOL_ALMOND`` or custom ``face_curves_mm`` with per-curve custom
  colors, suppressing duplicate procedural lashes/brows/mouth) plus all-quad stylized geometric pupils
  (``pupil_shape=CIRCLE|STAR|HEART|DIAMOND`` with dedicated accent material slot) anchored to facial landmarks and
  surface triangles via Darboux frames so features track head/body edits without floating or shearing internal parts.
* **Co-Parameterized Multi-Tier Pleated Bell Skirts & Costume Haberdashery Trims** (``garment_pattern_create``
  ``block="PLEATED_SKIRT"`` ``tier_preset=IDOL_4_TIER|PETTICOAT_2_TIER|GOTHIC_3_TIER|ASYMMETRIC_PEPLUM``,
  ``garment_procedural_shell`` ``MULTI_TIER_SKIRT`` / ``COSTUME_TRIM_ADD`` / ``COSTUME_TRIM_INSPECT`` /
  ``COSTUME_TRIM_REMOVE``, and ``garment_trim_shade`` ``costume_trim``; **Garment Studio > Patterns & Trim**): generates
  coaxial multi-tier pleated bell skirts verified crossing-free by 3D triangle-triangle intersection checks with
  continuous unfolded closing-seam UVs, per-tier materials, and ``angelo_pin`` / ``angelo_hem`` / ``angelo_spring_hem``
  weights, plus watertight quad-capped costume haberdashery trims (``RIBBON_BOW``, ``BRAIDED_CORD``,
  ``EPAULETTE_FRINGE``, ``LACE_RUFFLE``, ``STAR_ORNAMENT``) bound to host triangles via exact Darboux frames with
  rollback-safe staged removal.
* **One-Click Radial Skirt, Coat-Tail & Ribbon Secondary Spring-Bone Chains + Thigh Colliders**
  (``rig_anim_studio_ops`` ``SECONDARY_CHAIN_BUILD`` / ``SECONDARY_CHAIN_INSPECT`` / ``SECONDARY_CHAIN_REMOVE``;
  **Animator Pack > Rig & Sculpt > Secondary Spring Chains** & **Garment Studio > Trim**): injects per-mesh namespaced
  ``Angelo_Sec_`` radial bone rings or ribbon/coat/ponytail chains parented via canonical Rigify/VRM/Mixamo/UE5/MMD
  deform-bone mapping, writes verified normalized ``<= 4``-influence live mesh weights (restoring artist weights on
  remove), synthesizes anatomical thigh/pelvis/head capsule colliders, populates live ``angelo_vrm.springs`` & VRM 1.0
  Y-up ``angelo_vrm.colliders`` for native VRM 1.0 export/baking, and emits VRM 1.0 ``VRMC_springBone``, VRChat
  ``VRCPhysBone v1.1``, Godot 4 ``SpringBoneSimulator3D``, and UE5 ``KawaiiPhysics`` descriptors.

Contract: :doc:`character_studio`, :doc:`garment_studio`, :doc:`anime_toolkit`, and :doc:`native_coverage`.

Robust Skin Weight Transfer via Harmonic Weight Inpainting
==========================================================

Clean-room, cross-platform (macOS, Windows, and Linux) native C++17 Eigen + NumPy harmonic skin weight
transfer (no external SciPy/libigl wheels) hosted inside **Geodesic Skinning & Playback** (**Transfer** tab),
**Clothing Refit** (**Robust Inpaint** weight transfer mode & **Transfer Weights** button), 3D View
:menuselection:`Weight Paint --> Weights --> Robust Weight Transfer (Angelo)`, and **F3** > **Robust Weight
Transfer** (``angelo.weight_transfer``) — zero new floating studio cards and zero net-new top-level MCP verbs:

* **Positive-Conductance Harmonic Inpainting** (``bf_intern_angelo_gpu_sim`` ``angelo_weight_inpaint_v1`` via Eigen
  ``SimplicialLDLT`` with parallel multi-column block solves and equilibrated PCG/NumPy fallback): samples
  confident source-body skin weights within adaptive distance & normal-angle gates, rejects low-confidence, spiky,
  or inner-lining vertices, and inpaints smooth nonnegative weights across open garments, wide lapels, collars, thick
  jackets, and loose sleeves without mutating target mesh geometry or shape keys.
* **Cross-Shell Double-Wall Coupling & Orientation Analysis** (``inpaint_mode="POINT"``): automatically
  classifies outer shells vs inward-facing inner linings (preventing inverted inner linings from sampling distant body
  faces), couples corresponding double-wall pairs via 1-to-1 **Hard Ties** (reducing relative inner/outer lining
  drift under motion; weight transfer does not perform collision resolution) + soft lining bridges, and bridges
  detached trims/fur collars to the main garment shell while recovering globally inverted single-sided and
  double-walled meshes logically without flipping faces.
* **3-Stage Humanoid Anatomy Guard & Non-Destructive Masks**: isolates limbs across armpits and inner thighs
  (``anatomy_guard="AUTO"|"ON"|"OFF"``), respects artist **Transfer Mask** and **Inpaint Mask** (each with optional
  invert + threshold), locked vertex groups, garment-only deform bones (e.g., skirt/cape spring bones), boundary
  soft-anchor smoothing, rigid trim islands, and configurable ``0..8`` bone influence caps (default ``4``).
* **Typed Agent & Multi-Target Atomic Workflows**: run standalone via ``skin_weight_layer(operation="TRANSFER",
  source_object=..., inpaint_mode="POINT", bind_armature="AUTO"|"MATCH_SOURCE"|"WEIGHTS_ONLY")`` or integrated into
  garment refits via ``cloth_refit_avatar`` / ``cloth_refit_multilayer(weight_transfer_mode="ROBUST_INPAINT")``, with
  atomic multi-target rollback and 1-step Undo.

Contract: :doc:`clothing_refit` and :doc:`native_coverage`.

3D Pose Gallery, Reference Pack & Photo-to-Pose
===============================================

Author production-quality 3D character poses, export multi-angle AI/illustration control passes (**Clay**, **Line Art**,
and linear **Depth**), and lift still reference photos directly onto any rigged character across macOS, Windows, and
Linux — hosted inside **Reference Studio** (:menuselection:`+ --> Model --> Reference Studio`, **Poses** tab),
**Animator Pack** (:menuselection:`+ --> Rig --> Animator Pack`, **Pose Library** tab), **Photo Drop**, and
**Media Studio > Flows**:

* **84-Pose Biomechanical 3D Starter Pose Bank & Runtime Collision/ROM Guards (``pose_library_ops`` ``SEARCH_BANK`` /
  ``APPLY_BANK`` / ``INSPECT_POSE`` / ``SET_LIMITS``)**: 72 single-character poses across 9 categories (``Standing``,
  ``Fashion``, ``Anime``, ``Action``, ``Seated (Chair)``, ``Seated (Floor)``, ``Kneeling``, ``Dance & Sport``,
  ``Lying``) plus 12 two-character ``Duo`` interaction poses (including hand-clasping pairs solved to ``<= 0.5 mm``
  contact accuracy), every pose verified with zero intra-body and zero 14×14 inter-character Duo collisions, runtime
  target-mesh capsule + ``BVHTree`` limb push-out & bulky-Duo separation (``avoid_collisions=True``), AAOS ROM clamping
  (``enforce_limits=True``), live toggleable ``Angelo_PoseROM`` ``LIMIT_ROTATION`` + IK constraints (blocking backward
  knees/elbows/wrists/necks during manual posing while preserving user constraints), contrapposto weight balance,
  automatic finger posing, mirror symmetry, 0–100% SLERP blend, cross-rig A/T-pose rest alignment (Rigify, VRM,
  Mixamo, UE5, MMD, GNM, and full-body sculpted Reference Studio mannequins), and evaluated-mesh floor locking.
* **Control-Pass Reference Packs & ``pose_my_character`` Flow (``ref_sandbox_stage`` / ``ref_sandbox_pose`` /
  ``ref_sandbox_look``)**: switch non-destructively between ``DEFAULT`` (Clay), ``NOTAN``, ``LINE_ART``, and linear
  camera ``DEPTH`` (white near to black far, **EEVEE Next = Cycles** parity), frame ``FRONT``, ``THREE_QUARTER``
  (3/4), and ``SIDE`` views, export 1-click ``PASS_PACK`` (3 passes) or ``MULTI_ANGLE_PACK`` (3 angles × 3 passes
  + ``pose_pack_manifest.json``), and feed posed clay captures directly into the bundled **Pose My Character**
  Media Studio Flow.
* **Single-Image Photo-to-Pose (``mocap_studio_ops`` ``PHOTO_TO_POSE`` & Photo Drop)**: drop any reference photo onto
  a rigged character and choose **Pose character from photo** (or call ``PHOTO_TO_POSE`` on a still image or offline
  single-frame keypoints JSON) to lift full-body + 42-joint hand poses with automatic floor grounding and read-only
  quality telemetry.

Contract: :doc:`reference_sandbox`, :doc:`animator_pack`, and :doc:`native_coverage`.

Two-Way Coupled Airflow, Tailor Mode Craft & Multi-Pass Adaptive IPC
====================================================================

Clean-room cross-platform (macOS Apple Metal + CPU, Windows/Linux NVIDIA CUDA + AMD HIP + Intel oneAPI + CPU) physics and digital
tailoring extensions built directly into **Multi-Physics, Fracture & World** and **Garment Studio** (zero new floating
cards, zero net-new top-level MCP verbs):

* **Native Two-Way Coupled Eulerian Airflow, Nozzles, Flow View & Declarative Recipes**
  (``multiphysics_coupled_sim``, ``deformable_physics_sim``, and ``hair_dynamics_sim`` with ``airflow={...}``):
  staggered-MAC Eulerian airflow solver inside ``bf_intern_angelo_gpu_sim`` with bounded RK2/BFECC advection, Fedkiw
  vorticity confinement, RBGS-SOR pressure projection with thin-sheet cloth permeability, conservative equal-and-opposite
  momentum exchange with Exact IPC cloth and Cosserat hair (zero double-drag), ``CONE``/``DISK``/``SLOT``/closed-``MESH``
  nozzles (``LOCAL``/``WORLD`` velocity space, animated ``follow_transform`` and ``inherit_motion``), seekable CRC32
  ``AGAF`` binary flow cache, viewport Flow View / ``BAKE_FLOW_VIEW`` (Curve streamlines, speed/pressure/arrow slices,
  solid-sliding tracers), and a safe declarative DAG recipe system (``CONFIGURE`` / ``INSPECT_RECIPE`` / ``DOMAIN_PREVIEW`` /
  ``INSPECT_FLOW``, zero ``eval``).
* **Garment Studio Tailor Mode Craft & Non-Destructive Blender 5.3 Finished View**
  (``garment_pattern_graph`` ``SUGGEST_SEAMS`` & seam allowance/signed fold fields; ``deformable_physics_sim``
  ``START_FROM_FRAME`` / ``BACK_TO_FIRST_START`` / ``CHECK_FIT_SLIDE`` / ``HOLD_WAIST``; ``garment_procedural_shell``
  ``TOPSTITCH_ADD`` / ``TRIM_TACK_ADD`` / ``FINISHED_VIEW_BUILD`` / ``FINISHED_VIEW_REMOVE`` / ``FINISHED_VIEW_INSPECT``;
  interactive 3D viewport ``angelo.garment_tailor_seam_modal``): mutual-best seam border matching with live ease %
  (``GREEN``/``AMBER``/``RED``), multi-ply seam allowance physics (``NONE``/``PRESSED_OPEN``/``TO_ONE_SIDE``/``FELLED``),
  exact signed fold angles preserving ``0.0°``, immutable flat-pattern rest separation across layered dressing,
  elastic topstitch IPC struts, barycentric-weighted rigid trim tacks, and a non-destructive Blender 5.3
  ``GeometryNodeMergePoints`` Finished View modifier stack that merges **only** authorized closed seams while keeping
  unsewn overlapping layers strictly separate.
* **Multi-Pass Adaptive Exact IPC Cloth Refinement**
  (``deformable_physics_sim`` ``refine_passes=1..4`` / ``REFINE_SHELLS`` / ``RESTORE_COARSE_MESH``): temporal
  fold-curvature indicators (with a ``0.05 rad`` physical noise floor) from solved frames drive conforming red-green
  marked-edge subdivision (zero T-junctions, original vertex indices ``0..N-1`` preserved, green-triangle red promotion),
  guarded by the IPC minimum edge-length constraint :math:`L_{\min} \ge 2.3 (h + g)`, cloth/collider clearance & float32
  quantization certification, mandatory Exact IPC pass certification, automatic Finished View suspend/rebuild, lossless
  UV-island/pin/group/shape-key/seam/allowance/waist-hold/topstitch/trim transfer, and compressed reversible coarse backup.
* **Unified Simulation Pipeline Graph IR & Native ``AngeloSimNodeTree``**
  (``multiphysics_coupled_sim`` ``INSPECT_PIPELINE`` / ``VALIDATE_PIPELINE`` / ``PATCH_PIPELINE`` / ``PLAN_SIMULATION`` /
  ``INSPECT_RESULT`` / ``COMPARE_RESULTS`` / ``RESTORE_RESULT`` / ``CLEAR_FLOW_VIEW``; Node Editor → **Angelo Simulation
  Pipeline**): bidirectional 16-node visual graph covering 100% of Tailor, Airflow, Exact IPC, Adaptive Refine, Finished
  View, Flow View, and QA gates, synced 1:1 with Studio Cards and ``scene["angelo_sim_pipeline_v1"]``, with structural
  downstream validation, dry-run cost/memory/dirty-node planning, and explicit Run/Compare/Restore (never auto-baking).

Contract: :doc:`garment_studio` and :doc:`native_coverage`.

Native C++20 Volumetric Mesh-to-Hair, Beard Groom, Anime 3D Blades & Maya XGen
==============================================================================

Cross-platform (macOS, Windows, Linux — deterministic CPU BVH4) native C++20 volumetric hair, sculpted beard,
and Hair Cards v2 engine (``bf_intern_angelo_anyhair``) integrated into **Creature Rig, Groom, Flesh & Time**
and **Hair Card Studio** (zero new floating cards, zero net-new top-level MCP verbs):

* **Volumetric Head & Beard Grooming** (``mesh_to_hair_groom`` ``solver_backend="AUTO"|"NATIVE_VOLUMETRIC"``,
  ``groom_mode="HEAD_HAIR"|"FACIAL_HAIR"``, ``groom_preset="DRAFT"|"STANDARD"|"HIGH"|"ULTRA"`` up to 64k strands,
  ``facial_preset``, ``parting_mode``, ``flow_precision``, ``under_scalp_root_cap``): generates dense Blender 5.3
  ``CURVES`` bound directly to a UV-mapped scalp mesh with full UE5 Groom v1.5 and Angelo Hair Dynamics attributes.
* **Hair Cards v2 & Realistic Curves-to-Anime-Blades** (``create_hair_cards`` / ``mesh_to_hair_groom``
  ``card_style="ANIME_BLADES"|"REALISTIC_LAYERS"``): converts sculpted hair meshes into opaque 3D VRoid anime
  foil blades or MetaHuman 16-tile alpha-atlas strips, and converts realistic hair curves directly into stylized
  opaque 3D anime hair cards via ``create_hair_cards(source_mode="FROM_CURVES", card_style="ANIME_BLADES")``.
* **Prefab Quad Scalp, 5 um Cubic UE5 .abc & Maya XGen** (``groom_stack_ops`` ``groom_type="FIT_PREFAB_SCALP"|"EXPORT_XGEN"``,
  ``angelo.fit_prefab_scalp``, ``angelo.export_groom_xgen``, ``export_abc_cubic=True``, ``export_xgen_path``): fits a
  pole-free circular-UV quad scalp mesh and exports 5 um adaptive cubic UE5 Groom ``.abc`` archives or Maya XGen
  Classic/Interactive bundles (``.abc`` + UV scalp ``.obj`` + Maya Python loader).

Contract: :doc:`hair_card_studio`, :doc:`character_studio`, and :doc:`native_coverage`.

Native Visual Diagnostics (Contact Sheets, Silhouettes, Diff Heatmaps & Target Isolation)
=========================================================================================

Inspect and verify 3D models at pixel precision across macOS, Windows, and Linux directly through the read-only
``angelo_view`` tool (zero external OpenCV dependency, zero new top-level MCP verbs, and zero scene mutations),
alongside 1-click **Turnaround PNG** / **Silhouette PNG** capture and 5-view silhouette auditing in **Character Precision**
(:menuselection:`+ --> Model --> Character Precision`):

* **1-Image Multi-Angle Turnaround Contact Sheets (``sheet=true``)**: pack 2–12 views — including full 8-angle eye-level
  turnarounds (``FRONT``, ``FRONT_RIGHT``, ``RIGHT``, ``BACK_RIGHT``, ``BACK``, ``BACK_LEFT``, ``LEFT``, ``FRONT_LEFT``)
  with uniform orthographic scale and aspect-preserving letterboxing — into one labeled contact sheet (counting as 1 image
  slot in the conversation vision budget).
* **Pure B&W Geometric Silhouette Mask (``shading="SILHOUETTE"``)**: host-drawn pure black-and-white target silhouette mask
  with zero lighting or material interference and zero scene writes, returning ``area_px``, ``foreground_share``,
  ``bbox_px``, ``centroid_px``, and ``touches_border`` telemetry (plus directional cyan/red overlap and ``silhouette_diff``
  IoU when combined with ``against``).
* **Read-Only Target Isolation (``isolate=true``)**: temporarily hide non-target drawable geometry while preserving
  scene lights, light probes, and cameras (indirect occlusion/emission from hidden meshes omitted), restoring and verifying
  visibility, selection, and active object identically (refused if any hidden candidate is in Edit or Sculpt mode; Armatures
  in Pose Mode stay unaffected).
* **False-Color Diff Heatmaps, Before/After Comparison & Auto-Hotspot Zoom (``against``, ``compare="HEATMAP"``,
  ``crop="HOTSPOT"``)**: compare any live view or contact sheet tile-by-identity against lossless cached baselines across
  multi-turn and headless/worker sessions (``STRIP``, ``HEATMAP``, or ``PAIR`` with inline Turbo legend, ``camera_matched``,
  ``changed_pct`` / ``mean_abs_diff`` / ``p95_abs_diff`` stats, and deterministic non-overlapping ``#1``–``#3`` defect
  hotspots), diff against attached references via alpha-masked ``compare="HEATMAP"`` (supporting ``axis`` + ``reference``),
  and automatically crop and upscale top defects with ``crop="HOTSPOT"`` / ``"HOTSPOT:1"``–``"HOTSPOT:3"``.

Contract: :doc:`view_sources` and :doc:`native_coverage`.

Send feedback
=============

Found a bug, or want Angelo to do something it can't yet? Chat bar :menuselection:`+ --> Report a bug…` or
:menuselection:`+ --> Request a feature…` (the menu's footer), or **Help** > **Report a Bug** / **Request a Feature**.
Angelo opens the feedback form on angelo.studio with your Angelo version, build and system (and, for a bug, your
graphics card) filled in. You see and can change every detail before you send it, and nothing is sent until you do. The
form never includes your scene, your files or their paths. Your email is optional and only used to reply.

Contract: :doc:`app_identity` ("Links").

How this page stays complete
============================

The + menu is one registry (``chat_destinations``), and the agent's view of these features is one list
(``feature_guide``; the ``FEATURES`` family of ``angelo_agent_capabilities``). ``test_native_feature_guide`` checks
that every feature the agent knows is reachable from the + menu and has a section here, so a new feature adds its
menu row, its ``feature_guide`` entry and its section together. A feature that does some action kinds' work as a whole names them
(``Guide.instead_of``): an ACTIONS lookup naming one of them answers with a one-line ``see_also`` to the feature, so
the agent meets it where its work is (the Detail Kit names mesh inset). A claim names only work the feature does as
a whole, never a kind exact in a plan (never looked up), and one feature per kind; a lookup carries at most three.
