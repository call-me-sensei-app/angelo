.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

###########
Edit Bevels
###########

Editing bevels after they were applied: find the chamfers and fillets in a mesh, remove them back to sharp edges, or
rebuild them with another width, segment count or profile. Stock Blender bevels an edge (the Bevel tool, the Bevel
modifier, bevel weights) but once a bevel is applied nothing edits it: a different radius means undoing back to the
sharp mesh or rebuilding by hand. This works on any mesh, whoever made its bevels (the Bevel tool, a CAD import, a
generated model with clean quads).

Planned for Angelo 2.2.0. Written from the geometry's own definition of a bevel; no add-on's code was read.

.. contents::
   :local:

Where to find it
================

* Chat bar :menuselection:`+ --> Model --> Edit Bevels`, or F3 > **Edit Bevels…** (``angelo.bevel_edit_tool``): the card
  (`The card`_) on the active mesh: every bevel from Object Mode, the bevels touching the selection from Edit Mode.
* **Edit Mode**: **Edge > Edit Bevels** and **Edge > Remove Bevels** (``mesh.bevel_edit``; just above Loops, which
  stays the Edge menu's last entry), **Select > Select Bevels** (``mesh.select_bevels``); F3 finds all three through
  their menus (the operators themselves are internal, so search finds the menu entries). A selection on any Edit
  Mode mesh limits the operation to selected bevels across those meshes. Face mode uses selected faces. Edge mode
  includes rails and bevel triangulation diagonals.
  With an empty selection
  across all meshes, every eligible bevel participates. An affected hidden face, vertex or incident edge, including
  a loose edge, excludes its group. Edit Bevels preflights the participating meshes before editing and names each
  changed object when several participate. Geometric refusals can leave some groups in place while others change.
  Select Bevels selects original faces from matches found on a copy. A miss preserves the selection and its history.
* **Object Mode** (scripts and the agent): ``bpy.ops.mesh.bevel_edit(...)`` on the active mesh edits every bevel,
  reading a selection in the scene's select mode (as Edit Mode does). Hooks and vertex parents follow surviving
  vertices. A group that would weld a vertex-parent point is refused before the weld.
  A linked or overridden mesh is not offered (its change would be lost on reload).
* **Shape keys**: a mesh with shape keys is measured but never changed, in either mode: a removed or rebuilt bevel's
  vertices are welded or new, and Blender gives new vertices the edited shape's position in every other shape, so the
  other shapes would not follow. Apply or remove the shape keys first.

The drag (Edit Bevels from the Edge menu): move the mouse away from or towards the bevels to scale every bevel's own
width (narrow and wide ones keep their proportion; a Width set in the redo panel is scaled instead); scroll, + or - for
segments, from the count most bevels have; P switches the mouse to the profile (up rounds towards a square, down
flattens towards a chamfer) and back. The drag starts measuring on copies and edits after the first adjustment.
Click or Enter keeps a changed preview with one Undo step. Right click or Esc restores the starting mesh. Confirming
before any adjustment closes the drag with its starting geometry and selection. The drag records the original
surface once and measures the final deviation on confirm.

The card
--------

A corner card (``bevel_edit_card``, ``card_host``; not modal, so the view can be orbited while it is open), kept clear
of its mesh (doc/angelo/ui_kit.rst, "Cards that act on objects"): it stands in the corner that hides least of the
mesh, opens folded to its title bar ("Edit Bevels · Crate") when every corner would hide more than a quarter of it,
and is dragged by its title bar and folded or opened by its chevron. Folded, the title bar keeps the amber warning
mark when some bevels can't be changed, so a fold never hides that warning. It
reads the bevels first (``mesh.bevel_edit`` with ``MEASURE``) and says what it found: how many
strips, and "As found: 12 cm wide, 3 segments" (a range, "2 mm–1 cm" or "2–4", when the bevels differ). Then:

* **Width**: steps that scale each bevel's own width (½×, ¾×, 1×, 1½×, 2×; ``width_scale``), so they mean the same
  on a ring and on a building and a mesh's narrow and wide bevels keep their proportion, and **Exact Width**, typed
  with or without a unit ("5 cm", "2mm", "0.002", "1 in"), which gives every bevel that width. A bare number is in
  the scene's length unit (a scene unit when Adaptive; feet in an imperial scene); imperial scenes show inches and
  feet. Width is measured before object scale. The field rejects values outside the native limit and values that
  round to zero. When the bevels differ the field is empty, with their range as its placeholder.
* **Segments** offers 1, 2, 3, 4, 6, 8, 12 and the measured count. **As Now** restores mixed counts.
* **Shape**: Chamfer (profile 0.25), Round (0.5), Square (0.75), and **As Now** (each bevel's own profile) when the
  measured profile differs from the named values or the bevels have different profiles.

If connected bevels need a shared segment count or profile, the card explains which controls can resolve the
refusal. The card runs the native operation on a mesh copy in a temporary Main (``bevel_edit_preview``).
Workbench and EEVEE draw that mesh in the opening viewport with the object's material slots and ordinary depth.
Picking, depth queries and the card's placement use the displayed geometry. A receding bevel can reveal another
object, which then receives the pick. Other views and scene renders draw the document mesh.

The card requires an editable, single-user mesh. It refuses active viewport modifiers (a Hook at rest, which moves
nothing on any geometry, is not one), geometry consumers such
as collection instances, unsupported object display modes and external rendered viewports. These cases show a
reason and a Done button. The native Object and Edit Mode bevel tools have their own admission rules. **Apply**
runs the native operation with the displayed settings. **Remove Bevels** operates on bevels present when the card
opened, and each successful commit takes one Undo step. **Cancel**, Escape and the close button discard the preview.

The request holds the launch window, viewport, scene, view layer, object and mesh by identity. A queued request
creates its session only when shown in that view. Preemption cancels that session. A valid reopened request starts
fresh. Object and mesh renames are allowed. Replacement, deletion or losing the opening view closes the card.
Opening the card and committing an edit both require the object to be visible in the opening 3D view. The Outliner's
eye, a hidden collection or Local View can hide it. While hidden the card explains why the preview and editing
controls are unavailable. Showing the object again rebuilds the preview with the same settings if the mesh and its
bindings still match. The card leaves visibility controls to the person.

Dependency-graph notifications schedule a recheck of the mesh revision. The card's own draw update can produce
the notification and leave the revision intact. Before a write, ``bevel_edit_revision`` checks ordered geometry,
authored data, slots, selection and vertex bindings. Stored Multires grids are checked at opening and before writes.

For the card's shaded preview, an opening Edit Mode session temporarily leaves Edit Mode. The card records the
active object and every participating object and mesh. If the launch view disappears or changes editor, the card
looks for a view of the same scene and layer, then tries restoring without an editor. Restoration requires the
opening participants and reports a failure once if their session cannot be returned. Tab is consumed only when
cancellation returned the card's session to Edit Mode. Changes made by the person in another viewport retain
Blender's current selection and UV state.

Apply (including Soften) and Remove complete only after the native write and any required return to Edit Mode
succeed. If a dependency-graph handler enters Edit Mode during the write, the card exits the intervening session
before restoring and checking the original mesh, vertex bindings and receipt. It then tries to return to the opening
session and reports the outcome. Undo, Redo and file load retire the native override. The private mesh owner also
requests a redraw when its borrowed mesh is freed.

A save with the card open writes the original geometry, authored values, bindings and receipt. The screenshot
thumbnail option can capture the visible, unaccepted preview from the window's front buffer.

States: no mesh ("Select a mesh to edit its bevels"); a mesh with shape keys (why it is not changed, and **Done**);
no bevels found (what a bevel is, and what is not found, with **Bevel the Sharp
Edges**: a round bevel on eligible edges sharper than 30°, which the card then edits, its line reading "New bevels"
instead of "As found"); nothing sharp to bevel; bevels found of which none can be changed (a warning explains that
the surrounding faces do not give a clear edge to restore); some bevels that cannot be
changed (a warning, the rest still change). Right to left in Arabic; it fits the 3D view at any interface scale
(``card_kit.fit``).

Soften excludes sharp edges that would replace a vertex bound to a vertex parent on any user of the mesh.
The preview and native commit use the same original vertex indices.

Options (``mesh.bevel_edit``)
-----------------------------

==================  ==================================================================================================
Option              Meaning
==================  ==================================================================================================
Action              ``REBUILD`` (default), ``REMOVE``, ``SOFTEN`` (bevel the sharp edges that have no bevel yet:
                    edges sharper than Angle, with Width, or one percent of the mesh's bounding-box diagonal when
                    Width is 0, Segments, or 3, and Profile, or round), or ``MEASURE`` (measure on a copy and
                    write the object receipt with no Undo step).
Angle               Soften: edges whose faces meet at more than this (30 degrees) get a bevel.
Width               New distance from the sharp edge to each side, the same for every bevel (Blender's "Offset"
                    width). 0 keeps each bevel's own, times Width Scale.
Width Scale         When Width is 0: each bevel's own width times this (1), so narrow and wide bevels keep their
                    proportion. A Rebuild requires a positive width or scale.
Segments            New number of faces across. 0 keeps each bevel's own.
Profile             Bevel shape: 0 inward square, 0.25 straight, 0.5 round, 1 outward square. -1 fits the
                    group's interior cross-sections (round when there is no profile reading).
Mark Sharp          Remove: mark the restored edges Sharp (on), for Smooth by Angle and Weighted Normal.
Clamp Overlap       Rebuild: keep the new bevels from overlapping (on).
Harden Normals      Rebuild: as the Bevel tool's.
Max Width           Find only bevels at most this wide across; 0 any.
Support Ratio       How many times wider than a bevel's widest face the faces on both sides must reach (2).
==================  ==================================================================================================

How bevels are found
====================

Owners: ``source/blender/bmesh/tools/bmesh_bevel_edit.hh`` (the interface); ``bmesh_bevel_edit_detect.cc`` (rings,
stretches, strips) and ``bmesh_bevel_edit_regions.cc`` (flat regions behind supports, corner patches, short groups),
sharing ``bmesh_bevel_edit_detect_intern.hh``; ``bmesh_bevel_edit_pairs.cc`` (triangulated meshes),
``bmesh_bevel_edit_groups.cc`` (selection and hidden geometry), ``bmesh_bevel_edit.cc`` (removing),
``bmesh_bevel_edit_support.cc`` (support planes), ``bmesh_bevel_edit_profile.cc`` (profiles and support UVs),
``bmesh_bevel_edit_attributes.cc`` (weld data),
``bmesh_bevel_edit_rebevel.cc`` (rebuilding, softening).
Operators: ``editors/mesh/editmesh_bevel_edit.cc`` (the operator and its options), ``editmesh_bevel_edit_run.cc``
(one edit and its facts), ``editmesh_bevel_edit_modal.cc`` (the drag),
``editmesh_bevel_edit_normals.cc`` (custom corner normals), ``editmesh_bevel_edit_select.cc``.

A bevel is a **strip**: quads some number of faces across (its segments) between two **support** faces. Its
**cross-sections** run across it from one support to the other; along it, the edges that join two cross-sections are
its **rails** (where it meets the supports) and the edges inside it. Where strips meet, the faces enclosed by their
ends are a **corner patch**.

1. Every edge gets its signed angle (convex positive). Edges whose faces turn less than 0.02 degrees are **flat** (well above float
   noise on planar faces, and below the 0.08 degree turn of a square-ish profile's outermost segment, which still
   belongs to its bevel).
2. Every manifold edge lies on one **ring**: the quads reached by crossing a quad from an edge to its opposite edge.
   A ring starts only at an edge that turns and crosses flat edges too (a straight chamfer cut into segments, Bevel's
   profile 0.25, lies in one plane); it ends at a polygon that is not a quad, a border, or where it closes. Quads
   joined by flat edges count as one **facet**.
3. In each ring, a **stretch** of quads is a cross-section of a bevel when both rails turn, every edge inside it turns
   the same way as they do (all convex or all concave) or is flat, it never ends on a flat edge, its total turn is at
   most 170 degrees (parallel supports have no edge to restore), and the supports on both sides reach at least
   **Support Ratio** times its widest facet across (the segment count is its number of quads).
   The detector follows each support's flat region from the rail and caches its reach. A stretch stops growing
   when the first support cannot reach its widest facet or the stretch exceeds **Max Width**. The longest valid
   stretches win and can claim each face once. The detector skips a whole ring if it exceeds 4,096 faces or a
   stretch search budget of 64 candidate steps per face. It marks the crossing edge and the remaining walk as
   visited.
4. A stretch held between faces of other stretches is where strips meet (its "supports" are the strips' flat ends):
   its faces are given to the corner patches. This is decided on the claims before any is undone, so the order rings
   are walked in does not matter.
5. A strip face's two edges the ring did not cross are its **rungs**. The faces of one stretch, and strip faces
   sharing a rung, are one strip; its segment count is the most common stretch length.
6. **Corner patches**: where strips meet, the Bevel tool fills the corner with a vertex mesh. A region of non-strip
   faces reached from strip rungs is a corner patch when it joins two or more stretches and either every edge from it
   to a face outside it is a strip's end rung (the fill between strip ends, however large: where a concave bevel
   meets convex ones with one or two segments, the fill is one face about twice their width), or each of its faces is
   no larger (bounding-box diagonal) than Support Ratio times the widest bordering stretch. That second rule covers an
   unbeveled edge running into the corner (a flat diagonal of an inset ring at a boss); a support face is never
   enclosed, since its rim has rails and plain edges. The end of a single bevel on a face of its own (one stretch) is
   not a corner. (The held-out ``oneshot-bevel-remove`` bracket found the enclosed case: its inner corners came back
   2 mm off before it.)
7. A bevel runs along an edge, so a **group** (strips joined through corner patches) must be at least as long as it
   is wide; a few small faces between larger ones on a subdivided curved surface (a pinched spot) are not a bevel.

**Triangulated meshes.** Exported and generated models often arrive with every quad split in two. Before finding
bevels, two triangles are paired across their shared edge when that edge turns less than half as much as the quad's
two opposite edges, which both turn the same way: a bevel quad's diagonal is flatter than the bevel itself, while a
triangulated curved surface turns about equally across every edge. Only pairs that joining loses nothing from are
joined: the same face data, material and shading on both halves, a plain diagonal (no seam, not sharp, no data of its
own) and corner data (UVs, colors) continuous across it. The operation owns a uniquely named loop layer that records
each pair's diagonal and selection. Remove, Rebuild, Select Bevels and Soften pair on a copy and map the matches
back using shared vertex indices. A selected diagonal scopes an edit like a selected rail. Unrelated or refused
triangles avoid the join-and-split path and retain their face order. Measure also pairs on a copy. A Soften with no eligible
sharp edges preserves the original vertex, edge and corner order. The detector
expects a split quad grid, so an irregular fan along a fillet falls outside this definition.

This is a definition, not a tuning: it reads only angles and widths, never names, materials or a history. What it
cannot tell apart, it leaves: a "bevel" as wide as the faces it joins (a cube chamfered past a third of its side,
whose remaining faces are narrower than the chamfers) is ambiguous by shape alone, and lowering Support Ratio is the
person's call. Surfaces of revolution (cylinders, spheres) have no supports on both sides and are never found.

Removing a bevel
================

Each cross-section, and each corner patch, becomes one **cluster** of vertices. A cluster's new position is where
the planes of the support faces around it meet, by least squares with a tiny pull (1e-6 per plane) towards the
cluster's centre: two planes give the point of their line nearest the cross-section, which is where the sharp edge
was; three or more give the corner. The clusters are then welded (``weld_verts``), which removes the strip's faces as
they collapse and joins the supports along the restored edge.

Groups (clusters joined through bevel faces) are solved as a whole. A group is left as it was, and counted under its
reason, when a cluster has fewer than two supports (``refused_few_supports``), its supports differ by less than a
degree (``refused_parallel``), the meeting point lands more than eight cluster diameters away
(``refused_too_far``: planes that barely meet), or the supports miss the point by more than a quarter of the cluster
(``refused_planes_disagree``: they do not meet at one edge). A group is also left in place if it would
move or delete a vertex used by a vertex parent (``refused_vertex_parent``).

On planar supports the restored edge is exact: a box beveled and removed gives the box back to float precision. On a
fillet against faceted supports (a cylinder's sides) each cluster meets three planes, so the cylinder's own vertices
come back. The supports' UVs carry on to the restored corner: a UV map is affine within a face, so each support's map
is fitted (least squares over its corners, in the face's plane) before anything moves and evaluated where its moving
corners go, instead of the texture stretching to them.

Each welded vertex takes the maximum weight for each vertex group across its cluster. When support edges converge,
the surviving edge takes their maximum crease and carries seam or sharp marks present on any of them. Generic
attributes on collapsed elements follow Blender's surviving element. The support faces keep independent UV
islands. Explicit tangent-space corner normals travel as object-space directions and are encoded in the resulting
fans. Blender splits a newly merged fan at sharp edges when distinct normals require it, including when
**Mark Sharp** is off. Automatic corners use the resulting geometry. Rebuild with **Harden Normals** uses Blender's
hardening. The native operator reports when another normal edit still owns its temporary normal layer. Cancel during a
native drag restores the synced UV selection along with the original BMesh.

Measured while removing: each strip's **width** (the mean distance from its rail vertices to their restored edge,
Blender's Offset width) and **profile** (each inner vertex, in the frame Blender's bevel uses, origin A + B - C with
axes A - origin and B - origin for rails A, B and corner C, gives the superellipse exponent r with a^r + b^r = 1 by
bisection; the profile is 2^(-2/r), the inverse of the Bevel tool's conversion, and the strip's is the median). The profile
corner C is the Bevel tool's own: the point of the restored edge nearest the line through the rails.

Cross-sections along a strip read the profile exactly (0.35, 0.50 and 0.75 read back as 0.350, 0.500 and 0.750 on the
held-out subdivided prism). At a corner, or a strip's end, the Bevel tool's corner fill moves the end profile, so
those count only when a strip has no other cross-sections; there the profile is approximate (0.343, 0.481 and 0.709
for the same three on a plain hexagonal prism, whose strips are corner to corner). Setting the profile explicitly is
exact everywhere.

Changing a bevel
================

Rebuild removes the bevels, then bevels the restored edges with Blender's own kernel (``BM_mesh_bevel``). Restored
edges that share a vertex are beveled together because the kernel builds their common corner in one call. It takes
one segment count and one profile. Before welding, Rebuild checks implicit segment counts and fits one profile to
interior cross-sections in their own rails-and-corner frames. A cross-section qualifies as interior when it touches
exactly two support planes. Planes are compared by orientation and offset near the cluster. Each coplanar group
contributes one averaged plane to the solve, and conditioning uses the full angular range of the source planes.
Every pair in a group must agree within the tolerances. A chain of close planes that bridges disagreeing planes
has no unambiguous grouping and refuses the bevel group before welding.
The profile search minimizes the largest per-strip
increase in RMS or peak geometric error beyond the strip's own best fit, as a fraction of its offset width.
Each increase must fit within the sine of the one-degree support angle, about 1.745% of width. A corner-only
strip constrains the search to diagonal intercepts within 0.025 width units of its reading. For groups with only corner
readings, the full spread must fit within the same bound before the median sets the profile. This allowance covers
the recorded end-reading differences of about 0.006, 0.014 and 0.024 widths at profiles 0.35, 0.50 and 0.75.
Groups with wider disagreement require an explicit Shape. The fit uses the same inward and outward square branches as the
kernel (the outward square starts at 0.950 on this Blender base). Explicit settings resolve differences in their
respective controls. The receipt's ``rebuilt_*`` facts reflect passes that produced bevel faces.

Rebuild's reproduction gate (``bmesh_bevel_edit_verify.cc``): a bevel group the kernel cannot rebuild as it is
must not be rebuilt differently. Before any Rebuild writes, every bevel is rebuilt with its own measured width,
segments and fitted profile; each group must give back the same number of bevel faces and vertices with every
original strip and corner vertex on the rebuilt bevel, within the corner scatter the profile fit admits on either
side of a group's profile (twice 0.025 diagonal intercept, about 7% of the width). Where a vertex is off at the
group's own reading, or its strips read no one shared profile, the group is rebuilt again at profiles 0.1 apart in
diagonal intercept from 0.5 to 1 (Round's first) as a fallback, so an outward or square true profile lies within
the tolerance of one of them; an inward profile is not sampled and is admitted only if a sample happens to fit it. A group that one
profile brings back whole (every vertex, on that group's own rebuilt faces) has its edges and widths right and only its corner reading off (without interior sections,
Blender's corner fill places a mitered or tapered corner's ends in another frame): As Now refuses it with the
"choose Segments or Shape" notice, and a set Shape rebuilds it. A group that no profile brings back, gives back other
counts, has a rebuilt face about as near another group's original surface as its own (two close bevels that could
be judged on each other's faces), or whose strips differ in segment count refuses every Rebuild, a set Shape included, with the notice "Some
bevels can't be rebuilt exactly as they are, so they were left unchanged. Remove them and bevel the edges again."
(``refused_not_reproduced``): an octagonal prism taller than wide (22 of its 24 strips found), tapered frustums whose
widths read a few percent off, interiors next to a corner patch that miss at every profile. Two strips with different
settings meeting at one corner (made by separate bevels) are such a group: Rebuild leaves them as they are with that
notice, and the way on is to remove those bevels and bevel the edges again. When every setting is each bevel's own,
the Rebuild itself is the test: it runs on a trial copy, is judged, and is kept only if every group comes back.
Otherwise the gate rebuilds on a copy once per mesh: the answer is cached under a hash of the mesh (positions,
topology, the flags and value layers detection and pairing read) and the detection settings, so the card's later
previews of the same mesh do not pay it again.
As Now also needs a reading that holds: a near-square bevel's outermost facets turn from their supports by about the
flat-angle threshold itself (0.02 degrees at profile 0.9 with 3 segments), so whether they read as bevel or support,
and the segment count As Now would keep, could change with float noise between runs. Where any edge turns within a
factor of two of that threshold, the bevels are read again with it halved and doubled; a bevel whose reading changes
refuses As Now ("choose Segments or Shape"), so the outcome no longer depends on the run.
Measured on held-out shapes never used to set it: of 2,675 corner-only prisms, frustums and sheared boxes rebuilt
As Now at 1.25 times their width, 757 are admitted with a worst diagonal-intercept error of 0.032 (99th percentile
0.031; 0.31 before the gate) and 1,918 refuse; of 180 prisms and frustums with and without interior loops rebuilt at their own width, As
Now admits 102 and an explicit Shape at their true profile admits 127 (130 before the gate), none beyond the
tolerance (worst vertex 7.0% of the width) and none with other face counts. The gate costs one more rebuild on the
first Rebuild of a mesh whose settings change (about twice the time; 64 bevelled boxes 0.57 to 1.15 s), up to six
more when a set Shape needs the profile retries (a hexagonal prism 2.8 to 15 ms), the same time when every setting is
each bevel's own, and nothing on the card's later previews of the same mesh.

Known limits (2.2.0): a Hook moved by less than about four float32 spacings of
the world coordinates along the same mesh axis (four times the float32 relative epsilon times that world axis's largest magnitude, about 4.8 cm at 100 km;
each mesh axis takes the world terms through the object's inverse, so the other axes keep their own bounds) counts as at rest; a Geometry Nodes simulation zone
on an object a hidden detail depends on is not detected; a detail snapped exactly flush to a step's edge may be
refused as off the surface; an update handler that enters Edit Mode and excludes the target's only collection
during a commit can leave the rollback unverified (reported); coincident, oppositely wound detail shells can
cancel in the self-union before validation; sub-unit details on objects about 2^27 units from the origin lose
float32 precision; a Hook is read as at rest for the object in the active view layer in its viewport evaluation, so
a linked duplicate whose owner sits in an excluded view layer, or a Hook handle whose constraints differ at render
time (a different subdivision of a shrinkwrap target, say), can count as at rest while it moves the shared mesh
elsewhere: apply or remove the Hook, or include the duplicate's view layer, before Edit Bevels or Insert Detail.

Known limit: near-square profiles (about 0.9 and up) and tight corners can be read unevenly. A 0.9 profile's outer
facets lie almost in its supports, so some strips read as one narrow segment; a width-only Rebuild of such a group
then refuses (the segment counts disagree, so the group cannot be rebuilt as it is: the reproduction gate refuses
every Rebuild of it) and leaves the mesh as it was; where it does rebuild, it came back within the gate's tolerance.

Disconnected groups can use different segment counts and profiles. Inside a group, Blender's edge weights give
each strip its own width times **Width Scale** when Width is 0. The kernel propagates seam and sharp marks from the
restored edges and copies crease data to the new rails. Unique scratch layers mark target widths, later passes and
new faces. Their ownership stays with the operation. Results retain only pointers to elements still in the mesh.

Inserting a detail
==================

**Insert Detail** (``angelo.insert_detail``; chat bar :menuselection:`+ --> Model --> Insert Detail`, Object > Insert
Detail, F3) puts a
detail mesh into a surface so it blends in. The active object is the surface; the detail is the other selected mesh (or
``detail`` by name). Owners: ``detail_insert.py`` (the work), ``detail_insert_tool.py`` (the operator and menus),
``detail_insert_mesh.py`` (loose geometry and bindings), ``detail_insert_surface.py`` (conformance and seam checks),
``detail_insert_footprint.py`` (projected connectivity), ``detail_insert_users.py`` (source dependencies),
``detail_insert_stage.py`` (private Exact operands), ``detail_insert_seal.py`` (base rims),
``detail_insert_validation.py`` (boundaries and shells),
``detail_insert_blend.py`` (seam shading) and ``detail_insert_ops.py`` (the agent's declaration).

1. **Conform.** The detail's local Z is up and its local XY plane is the base; a detail lying wholly off that plane
   (its origin moved away, as applying Location does) uses its lowest point as the base. **Follow Surface** projects the
   target's tessellation into the detail's frame and solves the up-facing triangle heights at the occupied points.
   The closest hit within four times the detail surface's size anchors a connected patch of clipped cells. The
   cells must cover the occupied projection and agree on a single height. This permits a ring with an open centre.
   Each disjoint piece of the detail (a vent's slats) anchors and floods its own patch by the same rules. Along each
   cast the surface nearest the detail's base must face it: a back face nearer than the surface it would join
   refuses, since the detail stands on the far side of that sheet with its local Z into the target (rotation applied
   on an underside, partly embedded through it, or under a thin panel) and would otherwise join on the far side.
   The original vertex height follows the hit normal with a one-percent inset. The seam must stay on the reached
   cells of its source triangles, including those covered as the conformed walls spread on a convex surface; a
   warped face's cells admit its height anywhere between its triangulations (Exact cuts it along its own diagonals).
   Loose detail guides are excluded from these casts and from the solid operand.
2. **Seal.** Simple closed rims at the lowest plane of each open component move a twentieth of the detail's size
   into the surface before capping. Each component is capped separately, with its nested rims together. Closed
   components keep their winding. Upper openings, branched rims and incomplete caps cause a refusal.
3. **Join.** Exact resolves self-intersections on the staged detail, then unions it with the surface in a private
   database. Negative-determinant baked transforms reverse faces together with their corner data. The final union
   checks that every target face the detail's surface does not cross and its volume does not enclose keeps its
   polygon (even inside the detail's bounds), boundary coverage, vertex fans and winding. Cavity tests use the mesh's actual
   tessellation and require strict enclosure. Face and point provenance carry attributes, target weights and
   material indices. A protected vertex keeps its original position, point ID and source face fan. Loose target
   edges and points retain their payloads. Existing slots are reused only when they resolve to the intended
   material for every target mesh user.
4. **Blend.** The surface's corners within **Blend** of the detail (a quarter of the detail's size when 0) take the
   old surface's shading normal at their place, interpolated from their own source face. The weight is full at the
   seam and fades with a smoothstep. The seam is sharp, and two target corners at a sharp edge each use their own
   fan. Explicit normals from either operand travel as corner directions. Automatic target corners beyond the
   blend keep automatic shading, including when the detail has free-vector normals.

Both objects must have a base in the active view layer. A detail hidden with the eye or disabled in viewports
(its own or a collection's monitor icon) is read where it really is, as it would evaluate if shown, and no
visibility changes. One native call (``Object.angelo_insert_detail_read``) reads both operands from the viewport's
graph when it has fully evaluated them; a viewport-disabled operand is not evaluated there, so both are then read
from a detached graph built from the two operands with the visibility optimization off, never active, and freed
before the call returns (no graph reaches Python). That graph would also build the scene's rigid-body world, whose
point cache the evaluated scene shares, so a disabled detail in a scene with a rigid-body world is refused. The read
returns the placements, the target's size, which components the detail evaluates to (legacy instancing is read from
the object), and its evaluated mesh in the insertion's private Main. Right before writing, the read runs again and
the detail's evaluated mesh, materials and both placements must match what was staged. A detail held only by
excluded collections is refused, naming the excluded collections to include along the membership that needs the
fewest. The surface is its base mesh.
Active viewport or render modifiers that can change its geometry cause a refusal; a Hook at rest does not, nor do
modifiers that only change shading: Weighted Normal, and node groups (Smooth by Angle) whose geometry passes only
through Set Shade Smooth, that output nothing but their geometry (no output to bind as an attribute), read nothing
but the surface's own mesh and constants (no Is Viewport, time, camera or other data), leave its evaluated geometry
identical and are neither animated nor driven. Normal Edit refuses: it can
reverse faces whose new normals point against their winding.
A deforming modifier at rest (an Armature in its rest pose) still refuses: the joined detail would carry none of its
weights. The evaluated detail can come
from a modifier, including Geometry Nodes. Realize instances and remove non-mesh components before insertion.
Insert Detail also refuses stored Multires displacement or mask grids, string attributes, conflicting attribute
types or domains with the same name, and results that cannot retain the target's attribute schema.

**Keep Detail** hides a shown retained source with the eye in the active view layer; a source already hidden
there keeps its visibility settings exactly. Its render visibility is unchanged. A retained
source must have a different mesh ID from the target. Removal is limited to ordinary collection membership in the
current scene. Asset and fake-user collections, linked sources, dependencies and other scenes require **Keep Detail**.
Immediately before committing, Insert Detail checks the object and mesh IDs, evaluated placements, target revision,
bindings and source disposition. A disposition failure restores the validated target mesh ID and its binding and
material slot state.

Refusals include an absent detail, a linked or overridden surface mesh, shape keys, an empty detail, and a union
that fails or leaves the detail detached. The operator discards its temporary IDs and preserves the scene when it
refuses. A successful insertion creates one Undo step and writes ``_angelo_insert_detail`` on the surface with
``faces_before``, ``faces_after``, ``volume_before``, ``volume_after``, ``non_manifold_before``,
``non_manifold_after``, ``shells_before``, ``shells_after``, ``solid_shells_before``, ``solid_shells_after``,
``boundaries_preserved``, ``detail_vertices``, ``conformed_vertices``, ``seam_on_surface``, ``sealed_loops``,
``blended_corners``, ``blend``, ``size`` and ``milliseconds``. The verifier checks boundaries, exterior shells,
mesh-local volume growth on closed surfaces, shading, and the validated seam when **Follow Surface** is on.
**Adjust Last Operation** (F9 or the viewport's redo panel) re-runs it from the Undo step with new settings, such as
Follow Surface off; the operator evaluates the scene first, so the objects' placements are current after that Undo.

What a result reports
=====================

The operator writes its facts on the object as the hidden custom property ``_angelo_bevel_edit``: ``action``,
``strips``, ``groups`` and ``groups_refused``, ``sharp_edges`` (restored), ``faces_before``, ``faces_after`` and
``faces_made``, ``non_manifold_before`` and ``non_manifold_after`` (edges without exactly two faces),
``max_plane_error`` (furthest a restored corner sits from its supports' planes), ``max_move``,
``measured_width`` (the mean), ``measured_segments`` and ``measured_profile`` (the medians), each with its
``_min`` and ``_max`` (a mesh's bevels may differ), ``groups_hidden`` (left out: they would change hidden geometry),
``refused_few_supports``, ``refused_parallel``, ``refused_too_far``, ``refused_planes_disagree``,
``refused_rebuild_settings`` and ``refused_vertex_parent``. ``deviation_max_of_size`` measures the furthest result
vertex on a face from the original surface, over its bounding-box diagonal (``size``). Face and non-manifold edge counts describe the mesh
before detection and after the action. Measure records the actual counts and reads strip measurements on a copy.
The ``measured_*`` facts always describe the bevels as they were found; a Rebuild that changed the mesh adds
``rebuilt_segments_min``/``_max`` and ``rebuilt_profile_min``/``_max``, what the new bevels were made with (each
strip's own values, or what was set). The receipt also contains ``milliseconds``.

The agent
=========

The agent edits bevels with the program operation ``bevel_edit``, declared once through Angelo's shared
typed-operation pattern (``wrapped_ops``; ``bevel_edit_ops.WRAPPED_OPS``, listed in ``wrapped_op_modules.MODULES``).
Until the shared runner that stages it is built, the agent calls ``bpy.ops.mesh.bevel_edit`` from a script on the
active mesh in Object Mode, as the feature guide's example shows, and reads ``obj['_angelo_bevel_edit']``. Its
parameters map one to one onto the operator's (``action``, ``width``, ``width_scale``, ``segments``, ``profile``,
``mark_sharp``, ``max_width``). "Make the bevels on this crate rounder with 4 segments" is one call.

Object Mode geometry edits can update hooks and vertex parents for every user of the mesh. Measure records object
facts without changing geometry or creating an Undo step. A successful bevel commit records its receipt in Undo.
The guide examples check the operator status before reading the receipt for that attempt. Insert Detail runs
through the consented script route. A future typed dispatcher needs a current handle
for the detail and must register both its object and mesh as dependencies in addition to the surface.

The checks the verifier states (``bevel_edit_checks``):

* ``bevels_found``: at least one strip was edited.
* ``none_left_unedited`` reports refused groups for Rebuild and Remove. For Soften it reports sharp edges preserved
  for vertex parents. The agent receipt carries ``refused_vertex_parent``.
* ``stays_manifold``: no more edges without two faces than before.
* ``supports_kept_flat``: restored corners within 1e-4 of the mesh's size of their supports' planes.
* ``faces_removed`` and ``edges_restored`` (Remove) or ``bevels_rebuilt`` (Rebuild).
* ``silhouette_within_bevel``: no surface vertex ends further from the old surface than the widest old or new bevel (1% slack
  for float32), the most a restored corner or a new width can move it. The widest, never the mean: a mesh's bevels
  may differ.

Measured cost
-------------

Earlier timing before the review fixes, Rebuild at two
segments on N boxes beveled at four, Linux GCP c2d-highcpu-56 (Release build, one thread): 300 faces 2.4 ms, 3,000
faces 14.6 ms, 30,000 faces 171 ms (core 1.7, 12.6 and 152 ms), about 5 microseconds a face. ``input_bound`` is not
set yet. It comes from timed runs (``wrapped_op_budget.bound_from_timings``) on Mac 1 and the Windows VM. The
viewport fixture records preview time, and the Insert Detail fixture records a dense tessellated plate and a
detail with many cavities. Platform timings are needed before assigning a supported size.

Validation
==========

* ``source/blender/bmesh/tests/bmesh_bevel_edit_test.cc`` (GTest): bevels made by Blender's bevel on a box (chamfer
  and fillets of three profiles), an L-shaped prism with a concave edge, a cylinder's rims (curved against flat) and
  one edge of a box are found with their segments, width and profile, removed back to the exact sharp solid, and
  rebuilt to match what Blender's bevel makes from the sharp solid; a sharp box, a cylinder, a sphere and the prism
  yield none; selection and Max Width filter. ``bmesh_bevel_edit_attrs_test.cc``: support UVs through Remove and
  Soften, a triangulated box with materials, shading, seams, sharp diagonals and a selection given back exactly,
  mixed bevels keeping their own width and segments (and Width Scale doubling each), hidden geometry left out, and a
  dense ruled surface read under a ceiling.
* ``source/blender/bmesh/tests/bmesh_bevel_edit_regression_test.cc`` (GTest): scratch-name collisions, a no-edge
  Soften on a triangulated box, long rings with wide supports, and a hidden loose edge attached to a bevel.
  Profile-fit cases cover clean incompatibility, a noisy third strip, equal votes after subdivision, biased end
  readings, both square branches and low profiles. Support-plane cases permute shallow facets and split coplanar
  or offset supports. A shallow arc rotated about four axes refuses the same ambiguous grouping in every
  orientation and yields two groups when separated by their offsets.
* ``tests/python/angelo_agent/test_blender_bevel_edit.py`` (Blender, background): held-out shapes the GTest never
  saw (a hexagonal prism, a box with a raised boss, an acute wedge, a tilted seven-sided frustum) removed back to the
  sharp shape vertex for vertex and rebuilt to equal Blender's bevel of it; the agent's Object Mode route with
  ``bevel_edit_checks`` passing on its facts; shape keys refused in both modes with every key unchanged; mixed
  bevels, hidden geometry, a hook and two meshes in Edit Mode (``bevel_edit_bg_cases.py``); Select Bevels, and a selection on
  one of two parts limiting Remove to that part; no bevels on an icosphere, a UV sphere, a torus or a subdivided
  monkey; milliseconds at about 1k, 10k and 100k faces recorded. Those shapes exposed three faults while this was
  built (corners where an unbeveled edge meets, one bevel call per corner group, the profile at corners), so a fresh
  set added afterwards and never developed on was run once: a staircase prism (several concave edges), a pentagonal
  frustum, a plus-sign prism (concave corners) and two beveled edges meeting a sharp third edge. All were removed back
  to the sharp shape and rebuilt equal to Blender's bevel on the first run.
  Review regression fixtures add a Select Bevels miss and live face identity checks, two- and three-strip corners
  with mixed segments or profiles, Edit Mode card visibility, multi-object selection and shape-key preflight,
  triangle receipts with a loose point, and asymmetric attribute transfer on a box and a rectangular prism.
  Width-only coverage requires a rebuild of known uniform round bevels on a box, frustum and hexagonal prism.
  Further cases protect vertex parents and refuse zero-width Rebuild on shared meshes in both modes.
  ``bevel_edit_round4_cases.py`` checks known uniform profiles on a prism and frusta and exercises Soften
  with shared-mesh vertex parents on a cube and a pentagonal frustum.
* ``tests/python/angelo_agent/test_blender_bevel_edit_card_gui.py`` (Blender, a window): the card in Director on a
  beveled crate, each choice compared with Blender's bevel of the sharp crate, a bad width, Cancel, Apply and Remove
  each with one Undo, no bevels found, nothing sharp, a sharp box beveled from the card, shape keys, twice the
  interface scale (``qa_look``), and an Edit Mode selection. The review cases compare geometry and bindings after
  one Undo, check shared Hooks through rename and mesh replacement, and open previews across a foreign Undo push,
  Undo and Redo. The proof suite uses a second viewport for Tab and samples authored values during round trips.
* ``tests/python/angelo_agent/test_blender_bevel_edit_preview_gui.py`` compares foreground occlusion and a
  receding silhouette to real viewport pixels from independently beveled meshes. It checks private-mesh release,
  displacement grids, changed Edit Mode participants, deferred face selection and a saved file reopened with
  the original geometry, authored values, bindings, receipt and Main IDs.
  ``bevel_edit_round6_gui.py`` adds Workbench and EEVEE Apply parity and picking, preview refusals, queued and
  preempted sessions, a second window, Local View, read-only mode, and stale previews.
  ``bevel_edit_round7_gui.py`` covers hiding and showing objects in the launch view, visibility at the write
  boundary, Edit Mode restoration after area closure or an editor change, and mesh and binding rollback after
  a handler enters Edit Mode during Rebuild, Remove and Soften.
* ``tests/python/angelo_agent/test_blender_bevel_edit_card_states_gui.py`` (Blender, a window; also a 1024 x 700
  variant): every state of the card in English, German and Arabic (no mesh, found, a preview, **As Now**, none found,
  nothing sharp, new bevels, shape keys, some and all refused, applied), each named with its language, the card's control labels
  translated, and each card over a mesh covering at most 15% of the mesh as View Selected frames it (card-kit rule
  CK-1). The refused mesh is ``bevel_edit_refused_scene.py``.
* ``tests/python/angelo_agent/test_blender_bevel_edit_gui.py`` (Blender, a window): Edit Mode's drag and immediate
  confirmation on corners with two and three strips of different settings.
* ``tests/python/angelo_agent/test_blender_detail_insert.py`` (Blender, background): a box, a button open at its
  base and a ring set into a smooth tank's side and a slab: every detail vertex on the surface, one closed solid grown
  by the detail, the surface's shading normals near the detail within 2 degrees of the true ones (the tank's facets
  differ by 15), shading far from the detail still automatic, refusals, timings. The review cases cover disjoint
  placement with Follow Surface off and on, an unchanged Boolean holder, an evaluation error, object material
  overrides, a large face reached after conformance, mixed custom and automatic normals, and rotated authored
  detail normals.
* ``tests/python/angelo_agent/test_blender_detail_insert_review.py`` (Blender, background): multiple operand
  slots, slotless and overridden materials, loose and attached guide edges, shared Hook and vertex-parent
  bindings, nearby and coincident binding candidates, swallowed wire anchors, slotless rollback, protected source
  dependencies, a recess lip and a step that split the conformance casts, a far-translated open perimeter, an
  open-target union, inner-wall cavities, a generated detail and sharp fans. ``detail_insert_round4_cases.py``
  adds Exact unions in both operand orders with coincident points, a constraint, modifier, driver and nested
  instance, outside ramps, annular footprints, rounded oblique perimeters and winding containment.
  ``detail_insert_round6_cases.py`` covers staged evaluation races, schema and source admission, retained assets,
  reflected transforms, independent seals and an inward cavity, spiral and warped-face seams, remote overlap,
  pinched and protected vertices, strict contact and distant guide coordinates.
  ``detail_insert_visibility_cases.py`` inserts details hidden with the eye, disabled in viewports, held by a
  collection disabled in viewports or hidden in the layer, or carried by a disabled parent, each moved after hiding,
  with and without Follow Surface and Keep Detail; and refuses details held only by excluded collections, plain and
  nested, naming the collections to include; a never-evaluated disabled detail, one in the graph through animated
  visibility, rigid-body scenes and a disabled vertex instancer. ``detail_insert_preservation_cases.py`` keeps a
  closed target shell inside the detail's bounds (under a ring's centre, beside a deep box). ``detail_insert_curved_shapes_cases.py``
  (held out from the release film's failures) inserts details with Location applied, a raised origin, and several
  disjoint pieces on an icosphere, a diagonal cylinder and a rounded cube; a detail with rotation applied joins where
  it stands or refuses, never on the target's far side; a crossing base plane stays the base; an overhanging piece
  refuses; shading-only modifiers join while Displace and Edge Split refuse.
* ``tests/python/angelo_agent/test_native_bevel_edit.py`` (host): the declaration against the native operator's RNA,
  the shared registry, the guide's example, the + menu row, the checks with each failure, and the receipt.
