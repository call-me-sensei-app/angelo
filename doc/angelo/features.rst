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
path-traced check) or **Cycles Final** (full quality); Cycles uses your GPU when it can.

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
Decals`, or F3 > **Decals**. Pick one in the card and click surfaces to place it; the wheel sizes it, Ctrl+wheel turns
it. A decal follows the surface's curve and shades like it, and the surface itself is never changed. Move, turn or scale
a decal with G, R and S: it fits itself to the surface where it lands. **Bake into Textures** writes a model's decals
into its own maps for a game engine or the web. Ask the agent in words, such as "add warning stickers and panel lines to
this crate".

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
hyperextension while keeping planted feet locked, apply per-bone/collection masks to Blender 5.3 Action Layers, pick
and drag 3D Motion Trail keyframe knots in the viewport, capture 3D onion-skin Mesh Ghosts, select controls from an
auto-generated 2D Rig Picker, pose hands with **Live Tactile Hand Feel**, and pose characters interactively with
**Full-Body Puppet Posing** and the **Viewport Pose Tweener** via a non-modal corner card: chat bar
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

* **Delighted 5-Map Generation**: produces Base Color (specular glare removed, lighting flattened and cast shadows
  lifted), Roughness, tangent-space Normal (OpenGL ``+Y`` or DirectX ``-Y``), multi-scale Height and tangent-aware
  Ambient Occlusion wired into ``glTF Material Output``, plus optional Metallic separation and seamless tiling.
* **Surface Profiles, Channel Preview & Export**: auto-detects or applies 8 surface profiles (ceramic tile, masonry,
  wood, fabric, concrete, metal, leather, organic), previews any channel on the mesh in one click, drives
  Displacement, Parallax Occlusion (POM) or Normal-only relief, and exports 8/16-bit PNGs and packed ``_ORM.png``.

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
