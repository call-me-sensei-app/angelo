.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

######
Decals
######

Labels, panel lines, bolts, vents and wear that sit on any surface, follow its curvature and shade like it, with no UV
work and no change to the surface itself; a library of original decals and decals from the person's own pictures,
one or a batch at once; a bake that writes them into the surface's own
textures for export; and an agent operation that places decals from a description and checks each one. Stock Blender
has the pieces (Shrinkwrap with Data Transfer, projection painting, the Boolean modifier) but no decal object. Shipped
in Angelo 2.2.0.

What a decal is
===============

A decal is a mesh object whose **transform is its box**: the unit cube [-0.5, 0.5]^3 of its own space, X and Y across
the image, Z its depth, the image facing +Z. Scale it (S) to size it, rotate it (R) to turn it, move it (G) to slide
it; it is projected again from where the box is. ``Object.angelo_decal`` marks it and holds its host, library item
(or picture, use and mask), finish, lift, layer, opacity and the last check.

How a decal sits on a surface
=============================

``decal_geometry.project`` takes the host's **evaluated** triangles (its modifiers applied) and keeps the part inside
the box: in ``PLANAR`` mode (default), each triangle is clipped by the box's six planes (Sutherland-Hodgman, exact
because clipping is affine) and carries, at every corner, its source triangle and barycentric weights. Triangles turned
more than the **wrap angle** (80 degrees by default, up to 89.9 degrees in Planar) away from the decal's facing are
left out, so a decal on a thin panel never wraps onto its back.

In ``CONFORM`` mode (added in Angelo 4.0.0; toggled in the Decals card, Object > Decal panel, ``C`` key while placing,
or ``decal_place(projection="CONFORM")``), ``decal_unfold`` (accelerated cross-platform by ``_bpy._angelo_decal_unfold``)
unfolds connected host triangles isometrically edge-by-edge from the seed point into a flat 2D chart, clipping in chart
UV space up to **180 degrees** of wrap and stopping across sharp edges steeper than **Crease Stop** (75 degrees by
default). Developable curved surfaces (pipes, cylinders, bottles, cones, corrugated sheets, and crate folds) flatten
with zero stretch, per-corner chart UVs keep 180°-360° cut-locus seams clean, and host ``angelo_w_*`` weathering
attributes are interpolated onto the decal so host-finish decals age seamlessly with their host. A corner a box plane
passes exactly through is kept once (Sutherland-Hodgman would repeat it), so every face is a valid mesh face.

The patch is **lifted** off the surface along its own vertex normals (angle-weighted face normals), lengthened at
creases so every face sits exactly the lift off its triangle and the decal stays watertight where it folds over an edge.
The lift is 0.02% of the host's diagonal, at least 10 micrometres, so the decal never shares a depth with its host
(no z-fighting) at any scale. Decals whose boxes overlap on one host take separate **layers**, each one lift further
out, so they never fight each other.

Only triangles whose bounds meet the box are transformed (the host's triangle bounds are cached), so the cost follows
the decal, not the host.

**Mirrored hosts and decals.** Blender draws an object with a mirroring transform (a negative scale) by its faces' own
winding, so their world-space winding points the other way. The host's triangles are read in the order that faces out
as drawn, so a decal lands on the side the scene shows, on a mirrored host as on any other; a decal mirrored by its own
scale has each face's corners reversed, so it faces the same way. A decal made before 2.3.0 on a mirrored host was
projected from the host's stored order: on its next projection it keeps that order only when the faces as drawn give
it nothing under its box and the stored order does (the side it was made on), and either choice is recorded on the
decal (``faces_as_drawn``) while its host is mirrored, so it never changes side again by itself, also after its host
loses its mirror for a while. Decals made from 2.3.0 always use the faces as
drawn.

**Modifier-made faces.** Where a decal lands and which way its box faces come from ray and nearest-point queries on
the host's evaluated mesh, in the host's own space (``decal_surface``). A host without modifiers is asked through
Blender's own cached BVH, whose face index is the evaluated face; of that face's triangles the one hit is the one facing
as Blender's hit normal and nearest the hit in 3D (a non-planar n-gon's triangles differ). Under any modifier
(Subdivision, Mirror, Array, Solidify, Geometry Nodes...) Blender names the original mesh's face instead, or none, so
the host's own evaluated triangles are asked through a BVH of them, whose answer is the triangle hit.
The placement check's lift is measured in the world among the host triangles the decal's own patch comes from: the
ones its box's projection keeps faces of (inside the box after clipping, within its wrap angle), in the order its mesh
was read by (the faces as
drawn, or the stored order a decal from before 2.3.0 was read by until it is projected again;
``decal.read_triangles``). Each vertex's lift is its distance to the nearest of them, at that triangle's closest
point, signed by that triangle's side. A surface the projection never reads, such as the back of a thin wall or a
sheet facing away, or a triangle just past the box's corner, never answers, and the decal's own winding never sets the sign.

Shading that matches the host
=============================

Each decal corner takes the host's data at its barycentric weights:

* the **shading normals**, as the decal's custom normals: lighting on the decal is the host's;
* every **UV map**, under its own name (the host's active and render maps stay active), plus the decal's own map,
  ``Angelo Decal`` (the box's X and Y); no UV is added to or changed on the host;
* every **colour attribute** (corner or point);
* the **material slot** of the face under it.

Its material is one of three:

* **On the host** (relief decals; sign decals with the Host's finish): a copy of each host material, unchanged except
  that every shader also takes the decal's relief (normalize(own + decal - geometric), so a flat part of the decal
  changes nothing) or colour, Texture Coordinate nodes with no object read the host's Object space (Generated through
  the host's texture space), Displacement is dropped and the surface is mixed with transparency by the decal's alpha.
  Paint, metal and procedural wear on the host continue under the decal.
* **Own finish** (sign decals): a sticker, the image's colour on a Principled BSDF of its own.
* **Material** (wear decals): a preset (rust, bare metal, dirt, paint) or any material in the file, masked by the
  decal's shape.

Materials are shared by every decal with the same item, host material, finish and source; each decal's opacity is read
from its own object, so sharing never ties two decals' looks. EEVEE draws decals dithered with back faces culled;
neither engine lets a decal cast a shadow. **Project Decals Again** (``angelo.decal_project_again``) rebuilds the
host-copy materials after the host's own material was edited: the old ones are set aside and removed only once no
decal uses them, so a decal whose rebuild is refused (its picture's file missing, its named material renamed) keeps the
materials it had, and the operator names it.

Moving and editing
==================

A depsgraph update only flags work: a decal whose box moved, or a host whose geometry or transform changed (only
objects that carry decals are watched). A timer then projects the flagged decals again, at most 30 times a second, so a
G drag re-conforms the decal live and an edit of the host (a modifier, Edit Mode) carries its decals with it. A decal
that shares its mesh with a duplicate (Alt+D) gets its own first (journalled: a refused rebuild puts it back on the
shared mesh, never deleting either object). A decal with **Follow** off keeps its mesh. Each decal is refit on its own:
one that can't be (its named material renamed, its picture gone) keeps its mesh and the rest are refit. The watch,
load and undo handlers are persistent, so live refitting survives File > Open. A host already at Blender's 8 UV maps refuses a
decal before anything changes (a decal carries the host's maps and one of its own).

Hosts and decals are watched by their ``session_uid``, never by name: a renamed host stays watched, and a new
object given a deleted host's name is read afresh, never taken for the old one. Undo and Redo drop every cached
surface. A surface read for a mesh that carries no decal yet (the hand tool's hover, a refused placement) is dropped by
the same depsgraph changes (a move, an edit, a shape key or modifier change), so the first decal on a mesh that was just
moved or edited fits it where it is now. As a second guard, a cached surface whose host's name, transform or vertex
count differs is read again; an edit that keeps the vertex count is caught by the depsgraph watch alone. A decal whose host was deleted keeps its mesh and says so in its panel. A decal linked from a library keeps
the mesh its file has (its panel is read-only); a local decal on a linked host works as on any other. On a huge host
the live re-fit spaces its passes so it takes at most half the time, so a drag stays responsive (``BUSY_SHARE``).

**Animated hosts.** On a host whose surface changes from frame to frame (shape keys, or a modifier that moves vertices
over time: an armature, a lattice, a cache, Geometry Nodes; ``decal.deforming``) a decal also gets a Surface Deform
modifier, ``Angelo Decal Deform``, bound to the host at the frame it was projected at. Blender then carries the decal
through every other frame and every render with the host, so a sticker on a character's arm bends with it. Stepping
or playing frames projects nothing again (it only drops the host's cached surface); moving the decal or editing the
host at any frame projects it onto the pose shown there and binds it again.

The library
===========

Every decal is drawn by Angelo from geometry (signed distance fields with a one-pixel anti-aliased edge, value noise for
wear), when first used in a file, at 1,024 pixels on its longer side, and packed into the file. No image ships; the art
is Angelo's own.

=========  ==========================================================================================================
Group      Items
=========  ==========================================================================================================
Relief     panel line, panel corner, panel outline, round hatch, hex bolt, slotted screw, cross screw, rivet, vent
           slots, grip ridges (tangent-space normal maps, OpenGL convention)
Signs      hazard stripes, warning sign, high voltage sign, arrow, chevrons, no entry, target rings, alignment mark
Wear       scuffs (bare metal), rust patch (rust), paint chips (bare metal), grime streaks (dirt), stain (dirt)
=========  ==========================================================================================================

``decal_spec.resolve`` finds an item by its id or by words ("warning sticker", "panel lines", "rusty patches"): the item
whose phrases match most of the words, a whole phrase counting more than single words.

Your own pictures
=================

Any PNG, JPEG or OpenEXR picture becomes a decal: the same decal object as a library item's, projected, layered,
shaded, baked, checked and undone the same way (``decal_images``, ``decal_sources``, ``decal_picture_ops``). Pictures
enter the file one or many at once, named as their files:

* drop them on a mesh in the 3D view and choose **Use as decals** on the photo drop card: every dropped picture is
  stuck on that mesh at the drop point, as one set, on the side the person sees in the view (the quadrant) it landed
  in (``place_dropped``), so a drop on the hidden back of a single-sided plane is a miss, as by hand;
* the Decals card's **Your Pictures** group: **Add Pictures…** (a file browser with several files allowed), the pictures as
  tiles, **Place on a Surface** for the chosen one, **Place All on <mesh>** for all of them as a set seen from the view,
  **Remove Picture** to take the chosen one off the list (its decals keep drawing it);
* ``angelo.decal_add_images`` (``directory`` and ``files``, or ``filepath``; ``use`` and ``mask`` kept as the pictures'
  own), and ``angelo.decal_place`` with ``images``.

A picture's decal is set by two choices, kept on the decal (``angelo_decal.image``, ``use``, ``mask``) and, as chosen
in the card, on the picture for its next decals:

======================  ===============================================================================================
Use                     The decal
======================  ===============================================================================================
``COLOR``               A sign: the picture's colours, on the host's finish or its own (as the library's signs)
``RELIEF``              The picture's brightness is height (light is raised): a tangent-space normal map is made from
                        it once (up to 2,048 pixels on its longer side), packed, and shared by every decal of it
``NORMAL_MAP``          The picture is a tangent-space normal map (OpenGL); one stored as colour is sampled through a
                        data copy, so the picture keeps its colour space wherever else it is used
``MASK``                A material (a preset, Paint by default, or one of the file's) shown through the picture's shape
======================  ===============================================================================================

The mask says where it shows: ``ALPHA`` (its transparency), ``LUMINANCE`` (its light parts), ``DARK`` (its dark parts,
as ink on paper), ``NONE`` (the whole picture) or ``AUTO``. AUTO is decided once per picture (again when its pixels
change) from a 64-pixel sample averaged in blocks from the buffer Blender holds (``decal_sources.detect``): transparency it really uses (over 0.5% of its pixels) is the mask;
else a plain border (one even tone round its edge, lighter than 0.6 or darker than 0.4) with something unlike it inside
(over 0.5% of pixels at least 0.15 of tone away) is a background and the other tone shows, through levels taken from
the picture so the background's own tone is fully clear and the darkest (or lightest) 2% fully shown; else (a
photograph, a flat swatch) the whole picture shows. A relief or normal map is masked by its
transparency or not at all. AUTO's use is ``NORMAL_MAP`` for a picture that reads as one (bluish throughout, red and
green round the middle: over its covered pixels, vectors of about unit length facing out, also when transparent
padding surrounds it, a scaled copy has shortened them or a float map stores them signed) and ``COLOR`` otherwise.
The mask is computed in the decal's material, so no pixel is copied for it, a picture of any size costs nothing more,
and the bake sees exactly what renders. Detection, the card's previews and the material compute tone one way
(``decal_sources.tone``): the scene-linear colour the Image Texture gives (a byte picture's stored sRGB decoded with
the sRGB curve, a float or data picture as stored), clamped to 0-1 per channel, the 1/2.2 power, Rec. 709 weights
(never the colour configuration's own), the levels, times alpha and the decal's opacity.

**Size.** A batch keeps one **pixel density**, so pictures placed together keep their relative sizes: by default a
1,024-pixel side is a tenth of the host's diagonal (the library's default size), the batch then scaled as one so its
longest sides fit between 2% and 50% of the diagonal; ``density`` (pixels a metre) sets it instead. A set laid out by
``decal_place`` reads like text: ``rows`` rows (exactly that many, as equal as the count allows, the first ones one more) from the top, each
centred, neighbours a tenth of the tallest picture apart (or ``spacing`` centre to centre); ``size`` fits each picture
of a set into that box. A default set (no size, density or spacing) is then scaled as one to span at most 70% of the
host's diagonal. Place All and Use as decals lay a set in rows as near square as its count allows. When a batch's
pictures differ so much that its longest sides cannot all fall between 2% and 50% of the diagonal at one density,
the 50% cap wins. A size that comes out under 10 micrometres or over 1,000 m is refused.

**Results.** Place All and Use as decals run ``angelo.decal_place``'s own route: a placement where no picture found a
surface is refused and leaves the file as it was (pictures a drop added included); when some did not, the card says
how many were placed (the drop card then keeps Use as decals done, never placing them twice). A copy that lands on a
surface facing away from it (the back of a single-sided plane) projects no face: it counts as a miss and leaves
nothing, by hand too. A drop leaves Edit Mode only once its pictures are read, places in the view it landed in, on
the mesh it landed on. Both switch a Solid or Wireframe view to Material Preview, as the hand tool does, so the
decals show. Every refusal of an import or a placement leaves the file as it was: new objects, meshes, materials
and images are removed and the pictures' marks put back (``decal_images.transaction``); the use, mask and named
material are checked before anything is read. Place All takes up to 64 pictures (Remove Picture or the hand tool for
more).

**Files.** Pictures stay files the .blend points to, as Blender's own image textures do (**File > External Data >
Pack Resources** packs them); what Angelo makes from them (a relief's normal map, a normal map's data copy) is packed.
A picture added on purpose (Add Pictures…, a drop, ``angelo.decal_add_images``) is kept in the file by a fake user, so
it is still in Your Pictures after a save and reopen before its first decal, with its use and mask; **Remove Picture**
takes the list entry and that fake user back (a fake user the person set stays). Adding a picture never changes the
image itself (its colour space, alpha mode or anything another material reads): it may be an image already in use,
and a normal map stored as colour is read through a copy. Each picture has an identity of its own (``id`` in its marks):
a renamed image still draws its decals, which hold it by pointer, and a later picture given its old name gets
materials, reliefs and previews of its own. A relief's normal map and a normal map's data copy are made again when
the picture's pixels change (its pixel and source revisions, its file's time and size, its packed bytes): the new one
takes over the materials of the earlier ones, which are removed only when the placement commits, so a refused
placement leaves every existing decal drawing what it drew. Packed bytes are read through the native image digest.
Derived maps saved with the older packed-picture signature are regenerated when next needed. A map made from unsaved
painting is reused only in that session. A copy that projects no face (the back of a single-sided plane) is a miss
before any material is made. A picture whose file went missing keeps its decals as
they are (their mesh and materials, Project Decals Again included) and says so in the decal's panel; it stays in Your
Pictures with a note (Remove Picture still works), and placing it, alone or in Place All, is refused naming it and how
to relink it. A duplicated image (which copies its custom properties) gets an identity of its own: the image that held
it first in the session keeps it, however either is renamed. Pictures are read from the buffer Blender holds (unsaved
painting included, never the file read again). A float picture's colour, which Blender holds premultiplied, is divided
by its alpha first where the material uses its Alpha (every mask but Whole Picture), as the Image Texture does; a byte
picture (Blender divides a premultiplied file out as it loads) and colour data are read as held. A normal map that
stores signed vectors (a float map with negative values) is sampled through a copy encoded 0-1, as the Normal Map node
reads.
Pictures over 67 million pixels (8,192 squared) are refused: reading one costs over a gigabyte. Undo removes added
pictures and their decals.

Baking decals down
==================

``angelo.decal_bake`` (the card's **Bake into Textures**) writes the host's decals into its own UVs: base colour, an ORM
image (roughness in G, metallic in B, as glTF reads them) and a tangent-space normal map. The host alone is baked first,
each channel through the Emit graphs the Bake Maps job uses (``bake_maps_emit``, so any node tree bakes); then each decal
layer, lowest first, from the decals onto the host (selected to active, rays from just above the surface). A decal
layer's channels are already weighted by its coverage, so each is composited as decal + result x (1 - coverage);
normals are mixed by coverage and normalised. The images are packed; the host's slots show one baked material and its
decals are hidden and marked baked. **Show Decals Again** (``angelo.decal_unbake``) restores both, as Undo does.

Everything a bake keeps is held by identity, never found by name (``decal_bake_records``):

* The host holds each slot's own material as an ID reference (``angelo_decal_unbaked``, a real user) until Show
  Decals Again, so a save and reopen keeps a material no slot shows, a rename is followed and an empty slot stays
  empty. Show Decals Again checks the whole layout first: it refuses, changing nothing, keeping the record and naming
  what is wrong, when an original is gone, a recorded slot was removed or no longer shows the baked material, or the
  mesh is not in the scene it is clicked from, or a slot was moved, added or relinked while baked (the record keeps
  each slot's link and which slot each face uses); a re-bake refuses on the same changes. A record from before 2.2.0
  (names) is read with the same checks, and a re-bake upgrades it before anything is written.
* Every bake publishes three new images and a new baked material (Blender's next free name when one is taken),
  marked with one token and their role and held on the host (``angelo_decal_baked_outputs``,
  ``angelo_decal_baked_by``, ``angelo_decal_baked_role``); an earlier bake's outputs are never written again. Once a
  bake is published, the earlier outputs go only when they are verifiably the host's own (the token is its alone,
  each output carries it and its role, nothing but the host and its own decals uses them, none was changed, marked as
  an asset or given a fake user) and nothing uses them any more; the new ones then take their names. Show Decals
  Again retires them the same way, after the slots and the decals are restored.
* A host whose mesh and material slots another object shares (Alt+D), or that is linked from another file, is
  refused when the bake starts, when it publishes and at Show Decals Again: its slots would change both, or could not
  all be set. Publication (records, slots, decals) is all or
  nothing.
* The host lists the very decals its bakes hid, and each records its host, the view layer it was hidden in (by a
  mark on the layer, so a rename keeps it) and what changed; Show Decals Again restores exactly that (a duplicate of a
  baked decal is left as it is), and a render visibility the person changed since stays theirs.
* A relief or normal-map image Angelo makes from a picture keeps a fingerprint of itself as made. One the person
  painted on is theirs: when the picture changes, it is never reused, replaced in the materials that use it, or
  removed, and new decals get a new one.
* Shared decal materials are bound to their host, the host's material and the picture by identity
  (``angelo_decal_bound``) and reused only as made (``angelo_decal_shape``): a copy carrying the marks that the person
  edited is never reused, and Project Decals Again removes only unused ones as made. A library decal's drawn image is
  found by its mark and its packed bytes as drawn, so an edited copy is never taken for it. The bake's temporary Emit
  graph and scratch image are removed by identity.

* A material decal is bound to the material its Material field names when it is placed or the field is edited
  (``angelo_decal_source``): a rename is followed, and another material taking the name never replaces it. Choosing
  another material in the field binds that one.

Known limits (2.2.0):

* A decal or a bake record from before 2.2.0 holds names only. Angelo uses a name only when exactly one material
  (local or linked) has it, and otherwise refuses, saying which; a material renamed and its old name taken by
  another before 2.2.0 opened the file cannot be told apart, and the one with the name is used.
* Each bake pass briefly adds its own image node to the host's materials and makes it active. Afterwards the node
  that was active and the active-texture mark (``show_texture``) are as they were; Blender's separate paint-canvas
  mark cannot be set from Python, so the canvas Texture Paint offers first can change to another Image Texture of
  that material. Choose it again; no pixels, nodes or settings change.
* An Image Editor open during a bake can show the bake's private image, which is removed after each pass; the editor
  then shows no image. Nothing is saved with it: the private image never remains in the file.
* A Python script or add-on handler that replaces nodes or deletes decals between a pass's checks and its commit can
  still change what the bake writes, as it can for any Blender operator.
* A byte-identical copy of a baked image swapped in with Remap Users is taken as the bake's own: it is the same
  picture, so no data is lost.
* Project Decals Again removes unused copies of decal materials Angelo made that are identical to the original; it
  never removes a material the person changed.
* A clean, byte-identical copy of a library decal image can be used as the library's own: it is the same picture.
* A view layer renamed while its decals are baked, and its old name given to another layer, can make Show Decals
  Again look in the other layer.
* A material decal from before 2.2.0 finds its material by name until its Material field is next edited, and only
  when exactly one material has that name; otherwise it refuses, saying so.
* With Undo Steps set to 0 the bake records no Undo step, as Blender does for every operation.
* If the card's window shows another scene when a bake ends, its "Bake Decals" Undo step is recorded while that
  scene is the window's; Undo restores the whole file, so the bake's own scene comes back exactly and nothing is
  written to the other scene.
* A mesh linked into two scenes (Link Objects to Scene) is one object, so both scenes share its material slots: a bake
  changes the slots in both. Show Decals Again works only from the scene the bake ran in.
* A view layer copied with Copy Settings while a mesh is baked carries the bake's mark, as Blender copies the layer's
  properties: Show Decals Again keeps to the layer with the recorded name, and refuses, saying why, when it cannot
  tell them apart. A copy left alone after its original is deleted counts as the bake's layer: only the decals' hidden
  state it copied is undone there.
* Opening a file during a bake ends it as the file starts to load, even if the file then fails to open.
* A Rendered viewport restarts on each pass, in any window (Blender stops every preview when a scene's engine
  changes), as the bake switches its scene to Cycles briefly.
* A host with a modifier that only renders (shown for render, hidden in the viewport) is refused: what it renders,
  such as a Geometry Nodes step removing the bake's UV map, cannot be checked before or between passes.
* Painting on an image the host's material samples while a bake runs is not noticed between passes (the scene's
  frame, the host's mesh, modifiers, materials and decals are); bake again after painting.
* A slot move combined with Sort Mesh Elements on the vertices (not the faces) can recreate the recorded layout, so
  Show Decals Again cannot tell; Undo both first.
* A baked mesh duplicated with its own mesh shares the baked material: once both are shown again, the second Show
  Decals Again can remove the bake's own images and material. It removes only those its bake made, unchanged, and
  only once nothing uses them; one the person assigned or reused elsewhere always stays.
* Placing or projecting a picture decal checks the derived relief's saved CRC. A bounded session cache reuses it
  while the image still owns the same immutable packed bytes. A repack, even at the same size, must read the new
  bytes. Drawing the decal does not read them.
* A Geometry Nodes step that drops the bake's UV map only when rendering (Is Viewport) is not seen before the bake;
  remove that step for the bake.
* An object that drives the host's shader (an Empty for Object coordinates), or an edit inside the host's Geometry
  Nodes group, changed while a bake runs is not noticed between passes: the bake's passes may then mix, and baking
  again fixes it. Nothing is lost.
* A copy of the baked material, edited, renamed to the original's name and swapped in with Remap Users can be taken
  for the original by Show Decals Again.
* Material slots that no face uses, moved while baked, get their originals back in the recorded order; nothing
  visible changes.
* The two-window test drives the card's actions through its scene gate rather than its drawn buttons, and does not
  record each native pass's window and settings (the background test checks the settings between passes).
* When the mesh's faces, or which slot its faces use, change while it is baked, the slots cannot be confirmed: Show
  Decals Again and a re-bake refuse, saying so, and never guess (Undo the edit, or give the slots their materials by
  hand). The record keeps an order-free digest of which faces (by their vertices) use which slot, so a slot moved and
  then hidden by Sort Mesh Elements is caught too; Remap Users on the baked material refuses as well, except for
  the renamed edited copy named below.
* With Global Undo turned off, the bake records no Undo step, as Blender does for every operation.
* Blender's bake sets a Multires modifier's UV Smooth on the original modifier; Angelo puts it back after every pass.

The bake runs in one scene, view layer and window: the card's own (the window its click came from, showing the card's
scene; the card holds its mesh by identity too), else the current ones; a closed window stops it. Its steps run in
Blender's timers, whose context is whichever window Blender picks, so every Cycles bake runs under that window and then
that scene and view layer (``temp_override``), and the decals are hidden in, and shown again in, that view layer. The
scene holds Cycles at the bake's samples only during each bake and gets its own values back right after, each only while
it still holds the bake's: nothing temporary is saved or left between steps, and an edit the person makes stays theirs.
Each bake is checked by the native bake against what it staged (``angelo_materials``, ``angelo_image``): a material
changed between steps refuses before anything is cleared; so does a decal moved, edited or deleted, or the host's slots
or UV map changed, between passes, and the earlier bake stays as it was. One bake runs at a time, from the card or the
operator. Bake into Textures and Show Decals Again are the card's scene actions: from a window showing another scene
they are refused, saying so, and run once the window shows the card's scene again. The host needs a UV map (UV Layout
makes one) and a material to bake into; each refusal says so, and every check runs before the first change. On the card,
a bake step that fails (the host or a material deleted mid-bake, an Undo) ends the bake with the reason, and a file
loaded mid-bake ends it with "The bake stopped: the file was loaded again".

The agent
=========

``angelo.decal_place`` run without drawing (``EXEC_DEFAULT``) is the agent's operation, declared once through the shared
typed-operation pattern (``decal_ops.WRAPPED_OPS``, kind ``decal_place``; listed in ``wrapped_op_modules.MODULES``).
Until the shared runner stages it, the agent calls it from a script, as the feature guide's example shows. It places
on the active mesh (or the host of an active decal): ``decal`` (an id or words) or ``images`` (pictures of the file
by name, with ``use``, ``mask`` and ``density``: one picture copied by ``columns`` and ``rows``, several a set),
``towards`` (the surface seen from that
direction; when the host's middle is open, as in a ring, the visible surface nearest its centre) or ``at`` with
``use_at`` (the nearest surface point), ``offset`` along the surface (level, then up), ``rotation``, ``size``, ``depth``,
``opacity``, ``finish``, ``material`` and ``columns``, ``rows``, ``spacing`` for rows of bolts or vents. Each copy finds
its own surface, so copies follow a curve. A placement that cannot be made is refused before anything is made, naming
the first thing wrong; so is one with more copies on this host than one turn places (``LIMIT_EXCEEDED``, see Speed).

Checks
======

Each decal is measured on the result (``decal_verify``) and checked (``decal_ops.decal_checks``); the facts and checks
are stored on it as JSON (``angelo_decal.facts``):

======================  =================================================================================================
Check                   Passes when
======================  =================================================================================================
``decal_made``          the decal has faces on its host
``sits_on_surface``     every vertex is 0.25 to 2.5 lifts off the nearest host surface its patch can come from (under is
                        hidden, over floats)
``shading_matches``     its shading normals are within 2 degrees of the host's at the same points
``fully_on_surface``    at least 90% of its footprint has surface under it (an edge or a hole leaves it short)
``no_decal_fighting``   no overlapping decal on the host shares its layer
``host_unchanged``      the host's mesh, UV maps, materials and modifiers are as they were (the placement)
``decals_added``        every copy (or picture of a set) asked for was placed (the placement)
======================  =================================================================================================

Speed
=====

Measured on the Linux build VM (c2d, Release build, background), one decal placed and then moved and projected again:

==================  ===========  ===================  ============
Host triangles      Place (ms)   Project again (ms)   Decal faces
==================  ===========  ===================  ============
320                 307          2.5                  13
5,120               311          6.2                  105
81,920              454          27                   1,352
327,680             832          85                   5,206
==================  ===========  ===================  ============

About 300 ms of a first placement is drawing the item's 1,024-pixel image, once per item per file; reading the host's
surface is once per host until it changes. A G drag on the largest host re-conforms at about 12 frames a second.

A call's time is a cost per copy plus one that grows with copies times the host's triangles (``copy_triangles``).
``decal_ops.BOUND`` limits both at the largest size measured on every platform whose p95 fits the shared 10 s turn
budget (``wrapped_op_budget``): 120 copies, and 120 x 32,768 copy triangles (p95 6.5 s on the Windows VM, 3.0 s on the
Linux VM; 240 copies on that host took 14.2 s on Windows). ``angelo.decal_place`` refuses a call over either before
placing anything (``LIMIT_EXCEEDED``), naming ``columns`` and ``rows`` as the levers. The timings of both platforms are
in ``decal_ops.BOUND_TIMINGS``; Mac 1's are owed and can only lower the bound.

Limits
======

* A decal that overhangs an edge on purpose (a stripe running off a panel) fails ``fully_on_surface``: the check
  reports the share of its footprint with surface under it, for the agent or a person to judge.
* Relief reaches shaders at the top of the host material's tree; a shader inside a node group keeps its own normal.
* A host material's Generated coordinates are read through the host's own texture space, not its evaluated one.
* Baking writes base colour, roughness, metallic and normal; emission and alpha stay as the host's own.
* AUTO's mask reads a picture's border: a logo on a busy or mid-grey background shows whole until its mask is set
  (Transparency, Light Parts or Dark Parts); a scan whose paper is uneven keeps a faint tint where it is darkest.
* A picture of one even lavender-blue reads as a normal map under AUTO; choose Colors for it.
* A normal map stored as colour is sampled through a copy read as data from its file (or packed bytes), at the file's
  precision; when it has unsaved painting, from the painting instead. A file rewritten on disk while Blender still
  holds its earlier pixels is what that copy reads when it is made (the card's tile still shows the held pixels):
  reload the picture (Image > Reload) after rewriting its file.
* A relief's normal map is made at most 2,048 pixels on its longer side.
* The 67-million-pixel cap reads the picture's size from Blender, which decodes a picture not yet loaded to answer it;
  the decal's Properties panel reads it too as it draws. Reading a large picture once (its marks, its first tile)
  holds a float copy of it for that moment (1 GiB at the cap).
* A multilayer OpenEXR is refused: save the pass to use as a picture first.
* A Mask changed while the decal is in Edit Mode, with the file saved before returning to Object Mode, keeps the old
  material until Project Decals Again; the settings are saved and nothing is lost.
* On a host that is animated and deforms, with Follow on: if you pause where the host's pose has carried the decal
  away from where it was placed and choose a different Host that does not reach it, Angelo keeps the old Host, but
  the decal can turn empty (its mesh and its Surface Deform binding are cleared; its settings and picture are kept).
  To get it back, return to the rest frame (where the host is not deformed), select the decal and click Project
  Decals Again.
* A picture file replaced on disk while Blender still holds its earlier pixels: Angelo reads what Blender holds
  (as its material does); a normal map's data copy, read from the file, is refused when its size changed (reload the
  picture). Derived images are keyed on a fingerprint of the exact pixels they were made from.
* A drop from Edit Mode puts the mode back on a refusal, but not a multi-object Edit Mode selection.
* In Quad View with a quadrant in Camera view, the photo drop's own poll follows the camera quadrant.
* Card thumbnails average straight colour and alpha separately: a mixed-alpha edge can show a faint fringe in the
  tile (never in the material).
* Picking the host by its name: a linked mesh and a local one of the same name can be confused by the decal's own
  surface queries (linked hosts are uncommon; the drop itself records the mesh it landed on).

The card
========

``angelo.decals`` (chat bar :menuselection:`+ --> Model --> Decals`, F3 > **Decals**) opens a card in Angelo's design
system: the library as a grid of drawn thumbnails in three groups (Relief, Signs, Wear) plus **Your Pictures**, a
**Planar** / **Conform Wrap** projection toggle (with Wrap Angle, Crease Stop and Facing Fade sliders in Conform mode,
remembered for the session and honoured by **Place on a Surface**, **Place All** and photo drops), the chosen item's
name, and, when the active mesh carries decals, **Bake into Textures** at 1K, 2K or 4K or **Show Decals Again**. The
card keeps the active mesh in view ("Cards that act on objects" in ``ui_kit.rst``, ``card_fold``): it opens in the
corner that hides least of the mesh and moves when the view does. Where open it would hide more than a quarter of the
mesh in every corner (a 1024 x 700 window with the mesh in the middle), it opens folded to its title bar, which says
what it holds ("Decals · Panel Line · Crate"); a click on that row or its chevron opens it, and open over the mesh it is
see-through while the pointer is elsewhere. The person's own fold or open stands for the rest of the session.

The hand tool
=============

``angelo.decal_place`` invoked in a 3D viewport: the chosen item follows the pointer over any mesh — drawn as a live
conforming preview mesh with an amber outline in **Conform Wrap** mode (using the host's smooth shading normal so the
placed decal never jumps on click) or as a teal tangent frame in **Planar** mode; click places it (one Undo step each)
and stays for the next; the wheel scales it, Ctrl and the wheel turn it, **C** or **W** toggles Planar/Conform,
``[``/``]`` steps the angle limit, Shift+``[``/``]`` steps Crease Stop, Alt+``[``/``]`` steps Facing Fade, and Esc or
right click ends. The view still orbits and pans. Decals under the pointer are stepped through to the surface beneath.
Only the view's own region is the tool's: over a header, toolbar or sidebar drawn on it, or another editor (the chat,
the Outliner, Properties), the outline goes and clicks reach that editor; Esc ends the tool wherever the pointer is. A
Solid or Wireframe view switches to Material Preview so the decals show as they render, says so, and restores the prior
shading mode when the tool ends. When Blender ends the tool itself (a file load, its area closing) it removes its
outline and status text and restores shading the same way.

Conform Wrap, Facing Fade & Look Controls
=========================================

* **Conform Wrap** (``projection='CONFORM'``, default angle 175°, crease stop 75°): unfolds connected host triangles
  isometrically (C++20 ``_bpy._angelo_decal_unfold`` + pure-NumPy fallback) with oriented half-edge adjacency (supporting
  both single-sided and double-sided curved shells past 90° up to 360°), O(footprint) local adjacency on dense (>50k tri)
  sculpts, sharp >120° crease vertex splitting for z-fight-free lift, smooth shading-normal seating, and vectorized 2D
  Procrustes chart relaxation on doubly-curved surfaces (spheres, domes, saddles) while remaining an exact fixed point
  on developables (planes, cylinders, cones, corrugated sheets, box folds).
* **Facing Fade** (``fade``, 0–180°, default 0°): softly fades decal opacity across the last N degrees before the active
  angle limit via a per-corner mesh attribute (``Angelo Decal Fade``, ``0 = visible``, ``1 = faded``). Because fade is
  stored on the decal mesh rather than computed from live world normals, animated characters under ``Surface Deform``
  keep steady faded edges across poses and Cycles bakes attenuate cleanly.
* **Per-Decal Look Controls** (``roughness`` 0–1 for ``OWN`` finish stickers; ``normal_strength`` 0–10 for ``NORMAL``
  relief decals): default decals preserve legacy material keys and sharing untouched; non-default or animated/driven
  decals automatically switch synchronously (detaching shared ``Alt+D`` meshes inside a transaction) to the shared
  ``|controls`` shader variant reading object attributes.
* **Properties, Stretch Diagnostics & Typed Edit/Inspect**: Properties > Object > Decal splits **Projection** (mode,
  Max Facing Angle / Wrap Angle, Crease Stop, Facing Fade with effective fade band, Lift, Follow, live stretch readout
  and one-click **Switch to Conform Wrap** when Planar stretch exceeds 1.20×) and **Look** (Finish, Roughness, Normal
  Strength, Opacity). Coding agents and scripts can place with ``bpy.ops.angelo.decal_place``, edit synchronously with
  ``bpy.ops.angelo.decal_edit``, inspect fresh measured facts/stretch/checks with ``bpy.ops.angelo.decal_inspect``, and
  bake with ``bpy.ops.angelo.decal_bake`` (which automatically flushes pending decal refits before baking).

Validation
==========

* ``tests/python/angelo_agent/test_native_decals.py`` (host): exact clipping on flat, tilted, folded and curved
  surfaces, barycentric weights that rebuild every corner, overhang, the lift over creases, faces turned away, box
  planes through host vertices, the bounds prefilter, the library's art at any size, ``resolve`` and ``validate``, the
  checks, and the declaration through ``wrapped_ops``.
* ``tests/python/angelo_agent/test_native_decal_pictures.py`` (host): AUTO masks on pictures of seven kinds and their
  levels, normal-map recognition, relief normals, one pixel density and its fit, the set layout, pictures in the
  placement description and its refusals, the declaration, the photo drop row and the card's Your Pictures group.
* ``tests/python/angelo_agent/test_blender_decal_pictures.py`` (Blender, background): six pictures drawn and saved by
  the suite (PNG, JPEG, OpenEXR; none used while the feature was built) added at once, placed singly, as copies and as a
  set on flat and held-out curved hosts with every check passing, the shader mask, relief and normal-map textures, a
  Cycles bake-down where paper and transparency stay clear, rename, save and reopen, a drop and the card's choices.
* ``tests/python/angelo_agent/test_blender_decals.py`` (Blender, background): flat, curved, turned and scaled hosts and
  two held-out hosts (Suzanne, a torus) never used while the feature was built; the host's UVs, colours and material
  slots carried; overhang and layers; following a move and a host edit; Cycles renders of a sign, a relief and a rust
  patch; ``angelo.decal_place`` from words with its checks and a refusal; bake-down and unbake; timings.
* ``tests/python/angelo_agent/test_blender_decal_bake_audit.py`` (Blender, background): originals through save and
  reopen (unused, renamed with a decoy taking the old name), a deleted original and a removed slot refused, legacy
  receipts read and upgraded; outputs against namesakes of every role, a re-bake, a same-named successor, a duplicate
  and a shared mesh; the card's host, scene and second view layer held with other scenes current at the click,
  between passes, at Cancel and at Show Decals Again.
* ``tests/python/angelo_agent/test_blender_decal_identity.py`` (Blender, background): decal materials after renames
  and taken names, Project Decals Again, library image namesakes and copies, the Emit graph removed by identity.
* ``tests/python/angelo_agent/test_blender_decal_bake_windows.py`` (Blender, GUI): two windows on two scenes, the
  card's bake with no switch; Show Decals Again refused while its window shows another scene, then done once it
  shows the card's scene again; a switch mid-bake; Undo and Redo of both.
