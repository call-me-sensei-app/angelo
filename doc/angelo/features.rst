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
extract pattern-free procedural body shells with zippers/rips/pockets, retopologize 2D flat panels, or draw custom 3D
panels directly on the avatar surface with live L/R mirroring (**Draw Panel**). Sew pattern seams (with elastic
shrinkage, seam puckering, physical buttons, and dynamic zippers) and simulate directional Warp/Weft/Shear Linear or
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

Export humanoid avatars as verified **VRM 1.0** or **VRM 0.x** (``.vrm``) files and **VRM Animation** (``.vrma``)
clips with full Blender VRM Add-on parity: chat bar :menuselection:`+ --> Inspect --> VRM Avatar Export`,
**File > Export > VRM (.vrm)**, or **3D Viewport sidebar (N) > VRM**. Angelo auto-maps 55 humanoid bones across
VRM/VRoid, Mixamo, Rigify, UE5, Godot, and MMD naming schemes (and reads existing ``vrm_addon_extension`` metadata),
auto-maps 18 preset expressions plus optional ARKit 52 Perfect Sync custom expressions, bridges Angelo Anime Toon
and PBR materials to **MToon**, detects spring bone chains and body colliders, normalizes bone axes and forward
orientation non-destructively, validates before export, and verifies the written binary container on read-back. The
agent can run the same export with ``angelo_engine_export`` (``format: "VRM"`` or ``"VRM0"``).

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

Switch bone parent/constraint spaces across frames with zero world-space pop, soften straight-leg knee popping and
hyperextension (directly on Base or non-destructively on an ``OFFSET_LAYER`` in ``DENSE``, ``KEYFRAMES_ONLY``, or
``CURRENT_FRAME`` mode) while keeping planted feet locked, chain live multi-pivot contact rolls (heel -> edge -> toe),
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
* **2D-Look 3D Camera Cheats**: add 6 neck-safe additive corrective shape keys driven by camera azimuth and elevation
  in pure C Simple Expressions (zero Python scripts, safe for shadows, reflections, VR, and multi-camera renders) and
  export drop-in Unity, Godot, Three.js, and Unreal runtime scripts.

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
* **Synced Playback & Flip**: lock clips to the scene timeline (``REAL_TIME`` or ``FRAME_FOR_FRAME``) or play
  independently with speed control, in/out loops/ping-pong, horizontal/vertical flip, and per-cell zoom/pan without
  blocking 3D posing.
* **Frame Draw-Over & Headless Sheets**: sketch frame-bound, onion-skinned arcs, arrows, lines, and trajectories
  directly over reference footage, or render a ``CONTACT_SHEET`` / ``EXPORT_FRAMES`` for agent or review inspection.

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

* **Zero-Rig-Edit Mesh Mode (Default) & Bone Mode**: drives body and bound garments in lockstep through compiled
  Blender 5.3 Geometry Nodes (``Angelo_BodyJiggle_GN``, 180°-rotation-safe, motion-blur-ready, zero Python handlers), or
  switches cleanly to Bone mode reusing existing Rigify/VRM/VRoid/MMD/DAZ/CC4 bones or injecting zero-drift leaf bones
  baked into a non-destructive Blender 5.3 ``Action.layers`` ``OFFSET`` layer (``Angelo_Jiggle``).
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
* **Sub-60 ms Headless MCP Handshake & Concise ``SYSTEM_READINESS``**: ``angelo_mcp.py --mode headless`` serves its 11-tool contract from a
  fingerprint-validated manifest cache (lazy-loading full action schemas only on demand), and ``angelo_query(kind='SYSTEM_READINESS')``
  defaults to a compact ``< 1 KB`` readiness summary (pass ``verbose: true`` for the full component inventory).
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
