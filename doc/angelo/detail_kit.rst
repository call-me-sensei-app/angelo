.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Detail Kit: panels, greebles, fasteners, grilles, cloth, cables and pipes
=========================================================================

Procedural detail as plain Geometry Nodes, written by code from scratch (``detail_nodes``,
``detail_cable_nodes``, ``detail_pipe_nodes``, ``detail_pieces``, ``detail_kit``; no node-group file ships, and
nothing is ported from or modelled on any other add-on). Everything is seeded: the same inputs and seed give the
same result, another seed reshuffles it. The mesh's geometry is never edited; the detail is a modifier the person
keeps editing like any other.

Status (2.2.0 lanes ``native-detail-kit`` and ``gap-detailpieces``): panels, fasteners, grilles, cloth, cables,
pipes, the kit, the operators, the card, the agent's
declarations and their checks are implemented; ``test_blender_detail``, ``test_blender_detail_limits``,
``test_blender_detail_frame`` and ``test_blender_detail_typed_apply`` prove them in the app (background),
``test_blender_detail_card`` and ``test_blender_detail_card_states`` the card (GUI). Not
wired yet: the shared ``wrapped_ops`` runner (until it lands the agent drives the same operators through
``angelo_execute_python``, feature guide ``detail_kit``, and reads the receipt each new node group holds), and the
agent's typed operations that edit a paneled object's mesh, such as Apply Transform: an exact revision of a node tree
with string inputs is not available yet, so those edits go through an approved script, which keeps the world shape.

Panels
------

``angelo.detail_panels`` adds one Geometry Nodes modifier, **Angelo Panels**, running a new group to the active
mesh. On the faces its **Faces** menu chooses:

* **All**;
* **Facing**: faces whose geometric face normal (never a custom shading normal) is within **Angle** of
  **Direction**, both in world space (the node turns each normal by the inverse transpose of the object's matrix), so
  [0, 0, 1] is "the top faces" on a rotated or unevenly scaled object;
* **Attribute**: a face attribute named **Attribute**, above 0.5 chosen. The operator's SELECTED (Edit Mode's faces)
  is this choice: it writes the selection once as a boolean face attribute of that modifier's own,
  ``angelo_detail_faces_<id>`` with an id unique to it, so a later Selected call never changes an earlier result and
  joining two paneled meshes never merges their faces. That is
  the only write to the mesh, and the reason ``detail_panels`` declares the ``mesh`` family. The mesh records which
  modifier made each such attribute (``Modifier.persistent_uid``), which entries were created with a tagged group
  (``angelo_detail_owners_tagged``), and the modifier's group records the mask its Add wrote (``angelo_detail_mask``,
  empty for other faces): Blender seeds a new modifier's uid from its default type name before renaming, so a live uid
  counts as the maker only when its group carries that mask (an untagged modifier counts only for pre-tag records, to
  be safe). One is removed, at the next Selected call, only when its maker is gone from every object using the mesh
  and no Geometry Nodes modifier on an object using that mesh names it in an exposed String input, so renaming the
  modifier, switching its faces away and back, or reading the attribute through a modifier String input on a user of
  that mesh keeps it, and an attribute with no maker on record is never removed; as known limits, a custom graph
  reading a private mask via a hard-coded Named Attribute node (rather than an exposed modifier String input), or an
  indirect reader on another mesh (for example fetching the source mesh through Object Info and naming the mask in its
  own exposed String input), can lose its mask at a later Selected Add after its maker is removed. (A node group cannot
  read Edit Mode's selection itself.)

The node works in a frame frozen at Add: its **Axis X**, **Axis Y** and **Axis Z** inputs hold the object's world
axes when the modifier was added. The chosen faces are moved into that frame, detailed, and moved back, so every
size is world metres on any object scale (an import in centimetres included) and FACING a world direction, as the
object stood at Add. The group reads no live transform: moving, rotating, scaling, parenting or animating the object
never re-evaluates the panels or changes which faces get them (the detail belongs to the surface).

The frame is kept right where it could break. Blender does it for the operations of its own listed under "Native
frame" below, at the moment it makes the change; ``detail_frame`` (``on_update``, with ``detail_frame_life`` deciding when it runs)
does only what is left and never resets a frame from a record:

* a **pending** modifier (a tagged group assigned through the data API where Blender could not place it without
  evaluation) takes the object's world axes as the graph that reported the update evaluates them;
* a **script's own apply** (``Mesh.transform`` or vertex writes, with the object's matrix reset) is never followed:
  eight endpoint samples cannot tell it from an edit batched with a matching scale. When the samples show one (the
  same mesh and parent as last seen in this session, every sample where it was in the parent's space within each
  component's float error) a possible apply is reported once ("possibly a script's own apply; it was not followed")
  and the frame stays. The report is a diagnostic only: a deliberate edit with a matching scale reports too, and a
  change the eight samples do not see (an unsampled vertex, winding, shape keys) does not. Scripts apply with ``bpy.ops.object.transform_apply``;
* everything else keeps the live axes: an unreadable or older record, an entry whose axes no longer match it (set by
  hand or a script), a modifier the record lacks. The record is rewritten to what is live, entry for entry.

Each record (``angelo_detail_seen``, schema version 2, ``detail_frame_record``) stores the object's own matrix, its
mesh's full name, its vertex count, eight sampled positions and each usable panels modifier's axes by
``persistent_uid``; the kept matrix (``angelo_detail_basis``) follows moves. Blender reads and writes the same schema
as a whole or not at all (a byte-valued property, a record of another version or one without its modifier table is
no record), so a frame is kept whatever happened to its record. A panels modifier whose axis inputs are unusable (an
interface edit removed one, or an axis reads an attribute) is skipped by every writer and keeps its saved entry.

The check runs on the main thread only (never a preview job's graph), for a scene of the open file, and only when
the file has a tagged group (``_bpy._angelo_updates.any_group``, a native scan of the node groups run again only
when their number changes; the numbers of groups and objects are counted natively per update by
``_bpy._angelo_updates.counts``, a list walk rather than an RNA iteration) or a record left on an object. It asks Blender for the updated objects that hold panels or a record (``_bpy._angelo_updates.objects``,
below); unrelated objects never reach Python. A record that still describes the object (the same sampled positions,
exactly, each modifier's axes) only refreshes the kept matrix; when only an object's transform changed and its
record is whole with no entry pending or of its own state, Blender does that itself during the same native walk
(``objects(..., quiet=True)``, ``BKE_object_angelo_frame_quiet``, the same rule as ``detail_frame._quiet``) and
Python only notes the object, so moving thousands of holders at once costs no Python check each. The kept matrix
is updated in place when it is a twelve-number double or float array, as the add-on's own assignment does (its UI
data and any Python reference stay valid); a property of another shape is replaced. Never while an
operation is held. While a person's modal operation is in progress (a G
move, a knife), updates are held and checked together once it ends (``edit_tool_hold``); a check that fails is retried a few
times, then reported. Undo, Redo and a file load that replaced the document drop held work, since what they restore
is already consistent; a load that fails or is refused gives the open document its held work back. When the add-on is enabled or a file is loaded, every
holder and every object bearing a record is checked once (a record whose panels went while the add-on was off is
retired); disabling leaves no timer. When the last tagged group goes, the records it leaves are retired by one sweep.
The agent's typed Apply refuses a panels holder (its frame inputs and record are not part of what the typed program
transfers; a typed route admitted later would have to transfer both with the mesh); an approved script uses Ctrl+A.

Native frame
~~~~~~~~~~~~

Blender keeps the frame for a panels modifier (a Geometry Nodes modifier whose group carries ``angelo_detail_frame``
as a true int or boolean, with constant vector inputs Axis X/Y/Z, the first of each name) on a local mesh object
(``object_angelo_frame*.cc``), and changes the record with it (``object_angelo_frame_record.cc``). One rule admits a
frame everywhere (Blender, the add-on and Add): each axis finite with a length within [1e-8, 1e8] and the axes
independent as floats hold them (|det| above 1e-6 of the product of their lengths, in double), so the node's float
inverse exists and is finite.

* **Apply Transform** (``object.transform_apply``) plans every frame on the mesh a bake moves from the matrix that
  bake uses, before it moves the mesh: a single-user bake at its own turn (after a selected parent's Apply changed its
  channels), and the multi-user bake before any user takes the shared mesh. Each frame becomes itself times the
  inverse of that matrix (F' = F D^-1, in double), written with exactly the floats the sockets get. A bake one of
  whose frames would not be admissible (a lost axis, an extreme shear) is refused before the mesh moves, with
  Blender's own "non-invertible transformation matrix" report; a user that is not local holding panels refuses it as
  library or override data. The multi-user bake is refused as a whole ("Cannot apply to a multi user") unless every
  user of the shared mesh completes it with the active object's matrix: each selected, with an invertible matrix of
  its own, none a parent of another, and each keeping its shape and place once Blender compensates it (a user turned
  or scaled differently would move). Blender gives the user the channels it decomposes from its own matrix times the
  inverse of the active user's (the parents cancel) and bakes the active user's applied part into the mesh; whether
  the user ends where it was is decided in double precision from both users' channels (BKE_object_angelo_frame_
  shared_apply_keeps), each axis of its matrix (every direction of its space: a relief raised off a flat mesh and
  shape keys included, not only where the mesh has extent) and its location within 8 float ulps of their magnitudes,
  what the float channels can hold (a common rotation with proportional scales measures up to 1.3, the channels
  agreeing only to an ulp). Float rounding of Blender's own computation (up to a few hundred float ulps under rotated
  parents) never decides it: half a degree between users moves a 100 m wall by 11 mm, a twentieth
  of a degree can make a flat user's relief a third taller, a 1/16384 scale difference moved onto another axis is
  refused. The recomputation follows Blender's own steps where they differ from the ideal: a parent inverse left
  behind by a deleted Keep Transform parent (Apply still multiplies it), the new rotation written through the user's
  rotation mode from the decomposed matrix's normalized columns, as Blender hands them on, and read back (an axis
  angle or an Euler next to gimbal lock can lose a small angle; a sheared inverse can add one), the channels stored as
  floats (a scale overflowing its float, or a column too long or too short for Blender's float length, is refused:
  a decomposed column under 3.2e-18 is refused conservatively, slightly above where Blender's normalize_v3 would zero
  it, and whichever channels are applied, a Location-only Apply included); a zero or non-finite axis, a zero Delta Scale axis
  Blender would lose, or an inversion Blender's Apply would fail (an active user under a parent flattened to zero)
  is refused. Frames and records are written once every user's own matrix is set, only for
  users that completed; a record that described the mesh is observed afresh, one that did not moves with the bake so
  an earlier unseen change still shows. A location-only Apply moves only the record; the Apply Properties option
  does not switch this. Applying a reflection reverses the base mesh's orientation; Corrective Flip Normals (on by
  default) flips its faces back, so the panels keep their side. With it off, the faces stay reversed and the panels'
  facing choice and relief side follow them, as for any modifier.
* **Affect Only Origins** (and Clear Transforms, Snap, Mirror and the operations sharing Blender's data-transform
  container): on the first step the frames and records of every object using the mesh are captured, whichever came
  first and whether or not it holds panels. A step moves the data, frames and records only when the frames can follow
  it: every corrected frame admissible and every object transformed with that data needing the same compensation.
  Otherwise (a lost axis, users of one mesh moved apart) data, frames and records stay at the last step that could,
  while the objects' own transforms move as Blender moves them. A reflection moved into the mesh flips its faces'
  winding back, as Apply's corrective flip does, so the facing choice and the relief keep their side. A return to the
  start, and Cancel, restore the data, frames, records and winding from their snapshots. A mesh an object that is not local uses for its
  panels is left alone (the object moves with its geometry, as Blender leaves linked data).
* **Copy Modifiers** (Ctrl+L), **Copy to Selected** (one or all) and the Outliner's modifier drops give each panels
  copy its new object's world axes, as if added there, whichever object it came from (a donor the kit never saw, or
  one linked from another file, included). The axes are the destination's evaluated matrix in the operator's scene;
  for an Outliner target shown under another scene, or an object the context does not evaluate, only its own
  transform and plain parent chain when nothing that needs evaluation (animation, drivers, constraints, a rigid body,
  a bone, vertex or curve-path parent) decides it. Otherwise, or onto a library override, an inadmissible matrix, a
  panels modifier whose axis inputs are unusable, or a **Selected** faces choice whose private mask the destination's
  mesh does not have (a linked duplicate shares it), that destination is refused before anything is copied ("Copying
  modifier ... failed"); an operation that changed no stack finishes cancelled (no Undo step). A copy written into a
  record that no longer describes the mesh keeps its own observation, so an earlier unseen apply is never applied to it.
* **Duplicate Modifier** gives the copy its source's frame and entry.
* **Assigning** a group to a modifier (``modifier.node_group``, the template's menu, or the asset and local-group
  add operator): into a panels group from none or another kind enrolls it, at the object's world axes when no
  evaluation decides them, otherwise pending; between two panels groups (Make Single User's copy, a variant) the
  modifier keeps its frame, given back to the new group's Axis inputs by name even when their identifiers differ;
  out of panels its entry ends. Setting the same group again changes nothing. **Removing**
  a modifier ends its entry, so a later modifier Blender gives the same uid (it seeds uids from names) starts afresh.
* **Apply Modifier**, **Convert to Mesh** and **Visual Geometry to Objects** place a pending panels modifier from
  their own graph (or its static world matrix) before consuming its output, and refuse ("Modifier is disabled or
  returned error, skipping apply") when it cannot be placed; every consumed entry is resolved before any is written
  (and before Apply Modifier isolates data). Other consumers of evaluated geometry (``to_mesh``, exporters) see a
  pending modifier's default axes until a graph places it.

Add (the card, ``angelo.detail_panels`` and the approved helper alike) refuses a library override and an object whose
world axes, as its graph evaluates them, are not admissible (a lost or extreme scale) before anything changes, its
mode included, and checks the object's other panels first so its record keeps every entry. Keys only
development builds of this branch wrote (``angelo_applied_log``, ``angelo_copied_in``, ``angelo_transform_log*``,
``angelo_frame_revision``, ``angelo_frame_writes``) are deleted when a holder is next recorded.

Boundaries: Join keeps the active object's stack and discards the others' modifiers; Separate gives the new object
the source's stack and frame, but its faces are numbered anew, so seeded layouts can differ; reordering modifiers
changes what reaches the panels; keeping the Panels frame cannot keep the output of a scale-dependent modifier above
it. The **Angelo Panels** asset added from Node Groups (the kit) starts at unit axes and no tag: the frame keeping
applies once it carries a frame (use the card or ``angelo.detail_panels``). A library override holding panels gets no
frame keeping (Ctrl+A and copies refuse it; Affect Only Origins leaves its mesh alone; Add refuses it); make it local
first. A raw group assignment on an object placed only by evaluation, in a scene no graph evaluates, stays pending
(its unit default axes) until one does. A script's own apply keeps the frame (reported when the samples show it):
apply with ``bpy.ops.object.transform_apply``. A frame driven by a driver or keyframes on its hidden Axis inputs
is outside this contract. Copies onto an object of another type are refused (no frame is kept there); an object
converted from a holder to another type has its record retired.

Known limits (2.2.0, follow-ups recorded): the multi-user Apply judges each user from its own channels, so a
constraint that changes a user's evaluated transform (a Limit Scale minimum, for one) is not seen, and that user's
world shape follows the constraint as its mesh does in stock Blender (likewise a vertex parent, or a Follow Path
offset, that evaluation has but Apply's own parent lookup does not see, as after reopening a file); a real change within 8 float ulps of the user's magnitudes (a turn of a few
ulps between users) is admitted, as its float channels cannot tell it apart; an Axis Angle rotation within about
0.05 degrees of identity keeps Blender's own float precision when Apply rewrites it (the angle is stored through a
quaternion's w as 2 acos(w), so one float step of w is about 0.02 degrees there; stock Blender does the same), which
a check computed in double cannot reproduce; Apply Location on an object with a zero scale axis moves it as Blender
does (its linear frame is unaffected); a pending frame is placed from the first graph that reports it, never
from a render engine's own graph or a view layer removed meanwhile; Affect Only Origins compares only the objects it
transforms (proportional Object Mode, an unselected linked duplicate) and does not carry free custom normals; an edited
Panels group whose axis inputs read an attribute or a fallback is outside the contract; bulk stack replacement (Ctrl+L,
Convert) leaves stale entries until the next check; a panels tag set in place on an existing group is found once the
number of node groups next changes; Ctrl+L with
only its source selected finishes as Blender's does.

``_bpy._angelo_updates.objects(depsgraph, object_properties, group_properties)`` walks the update's IDs natively and
returns ``(object, geometry, transform)`` only for local, not overridden objects with one of the given ID
properties (``angelo_detail_seen``, ``angelo_detail_basis``; any type, so a holder converted to another type has its
record retired) or, for a mesh on a geometry update, a Geometry Nodes modifier whose group carries one
(``angelo_detail_frame``): adding or assigning such a modifier updates geometry, and a
recorded holder is found by its own properties, so a transform-only update never walks modifier stacks. A parent's
move reaches its holders through their own transform flag. ``any_group(name)`` and ``objects_with(names)`` are the
check's gate and sweep. On a binary without them the handler walks in Python. Newer Blender (5.3.1, 5.4 alpha) has
none of these, so they are Angelo's own. Its records (``angelo_detail_*`` custom properties) are Angelo's own: the
glTF, FBX, USD and Alembic exporters leave them out (``angelo_own_properties``) and the Custom Properties panel shows
them only with Developer Extras.

To size the detail for the object's new transform, remove the modifier and add it again. The frame inputs are hidden
in the modifier panel. A mirrored frame (a negative determinant, such as scale -1 on one axis) flips the faces in the
frame and back, so raises and greebles stay outward. Input that holds instances from a modifier above is refused at
Add (realize them first) and passes through the node unchanged. N-gons (five corners or more) are triangulated first,
so a concave face's panels stay inside it; a quad two or more times longer than wide is cut into round(long / short)
strips along its length (at most 64), so long faces make square panels, not slivers. A quad's length and width are
the means of its opposite edge pairs, and each strip takes its corners along the quad's own two long edges, so the
strips tile any convex quad (a trapezoid, a skewed or tapered side) exactly and never leave it. A quad that is not
strictly convex (a concave corner, a zero-length edge or a straight corner, ``detail_spec.CONVEX_MIN``) is
triangulated with the n-gons, split as Blender draws it (on 0-2 unless that diagonal folds it, then 1-3), and never
cut. A warped quad's strips follow its bilinear surface, as Subdivide Mesh's quads do, within its own warp of
Blender's triangles. Whether a quad is bent is read on its corners in the panels' frame (world axes), where its
strips and inset are built, by the node and the estimate alike; which diagonal it splits on is read in the object's
own space, as Blender draws it. On a non-planar quad of an object with unapplied non-uniform scale, Apply Scale
re-reads that split, as Blender's drawing does, so the quad's panel layout can change (a stated limit). The estimate
before Add measures the same strips, each with its own area, and a bent quad as its own loop triangles, the node's
split (``detail_spec.quad_shape``, ``strip_quads``, ``quadtree_panels``). The fix reaches panels added from 2.2.0 on
(the template is rebuilt); a panels modifier already in a file, or a Panels asset already stored in it, keeps the
graph it was made with. The faces are then split as a size-driven quadtree: a face whose area is over **Panel Size**
squared splits into one quad per corner (Blender's Subdivide Mesh), each quad into four after that, six levels in
all. Each face's threshold is scaled by 4^(Variation x (2r - 1)) with r random per face and level, so Variation 0 is
an even grid (a 4 m square at 1 m makes exactly 16 panels) and 1 mixes large and small. Every size test has a
relative slack of 1e-5 (``SIZE_SLACK``): round dimensions sit exactly on a threshold (a 2:1 face is a strip pair,
2.5:1 makes three strips, a face exactly the square does not split), and without it the float noise a turn or Apply
Transform leaves would flip the layout. Each panel's edges move in by **Gap** (``detail_inset``): a rectangular panel
along its two axes, exactly as before; any other panel by a uniform scale about its centre that moves its nearest
edge in by Gap and the others by more, so its gap ring and chamfer never leave it, turn it over or cross its edges
(the nearest edge moves in by Gap or at most 0.95 of the centre's distance to it, the others by more; an unclamped
chamfer is 45 degrees on the nearest edge and shallower on the others), then **Raise Chance** of them rise by 35-100
% of **Depth** and **Recess Chance** sink by 30-70 %, the last **Bevel** share of the rise chamfered (at 45 degrees
on a rectangular panel's edges and on another panel's nearest edge, unclamped). **Greeble Chance** of the panel tops
get a piece (box, cylinder, vent, dome or stepped block, ``detail_pieces``), **Greeble Min** to **Max** of the
panel's width across (of its narrower side; on a panel that is not a rectangle at most 0.95 x the square root of 2 x
its centre's distance to its nearest edge, so the piece stays on the panel), up to 0.9 Depth tall, lined up with the
panel's first edge. Faces outside the choice pass through unchanged.

``panel_size``, ``gap`` and ``depth`` at 0 are automatic from the chosen faces' own world area: about eight panels
across, a gap of 4 % and a depth of 12 % of the panel size, so any scale of model gets the same look
(``detail_spec.resolve_panels``). Refusals come before anything changes: too many panels (see Limits), a choice with
no faces (``VALIDATION``, saying which choice), and a linked object, or for Selected linked or overridden mesh data
(``not_editable``: make it local first).

Every output face carries ``angelo_detail`` (0 base, 1 floor, 2 wall, 3 top, 4 greeble), and every greeble's
points ``angelo_detail_piece`` (its number from 1), so materials and the checks can tell them apart.

Cables and pipes
----------------

``angelo.detail_cables`` adds one new object at the world origin whose modifier, **Angelo Cables**, runs a new
group with one **Anchor** input per anchor (2 to 16, in order; given as objects, or as world points the operator
makes into empties parented to the new object). A run goes between each consecutive pair, ``count`` runs per span.
The new object becomes active.

Cables hang as catenaries: the shape parameter k solves sinh(k/2)^2 / k = sag (four Newton steps from
asinh(4 sag)), and the drop below the chord at t is sag x span x sinh(t k) sinh((1 - t) k) / sinh(k/2)^2, a form
with no cancellation at small sag, where it becomes the parabola 4t(1 - t) (``detail_spec.catenary_drop``). The
sag is a share of the span, measured at mid-span from the straight line between the ends; it is exact for level
ends and an approximation for ends at different heights. **Sag Variation** and **Radius Variation** vary each run;
**Spread** puts each run's ends on a disc across the whole run at each anchor, the same at an anchor for both spans
that meet there, so a chain stays continuous. **Rest**: Free; **Drape** lifts any point beneath an upward-facing
part of **Surface** (inside a solid, under the ground) onto it plus the radius; **Hug** presses the straight run onto
the surface's nearest point plus the radius. Down is the object's -Z (the object is made at the origin, unrotated).

Pipes are rigid: per span ``count`` parallel pipes ``spread`` apart, **Direct** or **Bridge** (up to **Rise** above
the higher end, across, down; rise 0 is a quarter of the span), bends filleted at **Bend Radius** (0: three radii),
**Coupling Spacing** rings (1.35 radii wide) along the run, optionally hugging a surface. ``radius`` 0 is 0.6 % of
the mean span; ``spread`` 0 for a bundle is four radii times the square root of the count.

The new object goes into the active collection (the scene's own collection when that one is linked or excluded
from the view layer); point anchors' empties go with it. Every run's points carry ``angelo_cable`` (its number from
1, span-major). Refusals: fewer than two or more than 16 anchors, two consecutive anchors at one place, an anchor or
surface not in this scene's view layer, a pipe that drapes, a cable with a bridge route, Drape or Hug without a
surface, couplings closer than two pipe radii, and too many faces or couplings (see Limits). Removing a cables
object leaves the empties it made for points; delete them with it.

Fasteners, grilles and cloth
----------------------------

``angelo.detail_pieces`` adds one Geometry Nodes modifier running a new group to the active mesh, of one of three
kinds (``kind``), on the faces chosen as for panels (**Faces**: All, Facing a world direction within an angle, a face
Attribute, or the operator's SELECTED, written once as the modifier's own face attribute; an attribute whose name
starts with a dot is refused, even one Named Attribute can read: Pieces Add rejects face-mask names beginning with a
dot; rename or copy the mask to a name without a leading dot), in the same frame frozen at
Add (Axis X/Y/Z, kept by Blender and ``detail_frame`` exactly as a panels frame: the operator tags the group
``angelo_detail_frame`` before assigning it, so Blender enrolls the frame as the modifier is made, and a refused Add
takes the modifier, its enrollment and the object's frame record back), so every size is world Blender units on any object scale and a mirrored
object's detail faces outward. Every input but the geometry is a single value (no attribute or field can feed a size
or a count). Written from scratch (``detail_pieces_spec``, ``detail_pieces_nodes``, ``detail_pieces_grid``,
``detail_pieces_cloth``, ``detail_pieces_tiles``, ``detail_pieces_shapes``, ``detail_pieces_system``,
``detail_pieces_ui``, ``detail_pieces_ops``); nothing is taken from any other add-on.

The mesh that comes in is never split or rewritten: fasteners add heads beside it, and a grille or cloth replaces
only the faces it takes, keeping everything else exactly as it came (loose vertices and edges, every attribute a
person or Named Attribute can read under any name, dot-named ones included by Blender's own rule, the edges and
vertices of the kept faces). What a modifier makes carries ``angelo_detail_made`` on its
faces and each head's or cell's number from 1 in ``angelo_detail_cell`` on its faces (both reset at its input, where
the faces are also chosen), so its receipt counts its own heads or cells and faces, never a modifier's above it.
Faces are chosen and placed by their own corners (the geometric normal, each corner's term taken from the face's
first corner, so a face far from the origin is chosen as the preflight chose it), never by a custom normal. A frame
the Detail Kit would not admit (an axis under 1e-8 or over 1e8 long, or a determinant under a millionth of the axes'
lengths' product), or a size that is not a finite number or lies outside its control's own range (a parent group can
feed any value), passes the mesh through with the warning, as the limit does. The groups' working attributes
(``_angelo_*``) are removed at the input, and roles under ``angelo_detail`` are put on faces there (0 where the
mesh had none), so a mesh's own
attribute under one of those names never steers a weld or takes the made faces' roles.

* **Fasteners** (**Angelo Fasteners**): each chosen face's outline is moved in by **Margin** (an exact miter, the
  margin from both sides of every corner, a sharp corner capped at four margins) and a head goes at each moved-in
  corner, and with **In Rows** also along each side, **Spacing** apart as evenly as the side allows (round(length /
  spacing) heads a side, at most 1,024). A face whose moved-in outline turns over (too small for its margin) gets
  none. A head is made only where a ray along the face normal (each way, as far as its side is long) first meets
  its own face, and sits there: on a face that is not flat it follows the face, and a moved-in point outside a
  non-convex face (a narrow bridge between two plates), or one another face hides, makes no head. **Fastener**:
  **Rivet** (a dome on a short seat, one closed shell), **Screw** (a pan head with a slot or a cross recess, seeded),
  **Bolt** (a hex head and stud on a washer) or **Mixed** (seeded), **Size** across, facing out along the face
  normal, lined up with their side and seeded a turn about their own axis; a head is sunk a tenth of its size. Tops:
  rivet 0.30, screw 0.17, bolt 0.42 of the size.
* **Grille** (**Angelo Grilles**) and **Cloth** (**Angelo Cloth**) work on the chosen faces that are strictly convex
  quads (four corners, the outline turning the same way at every corner by at least 1e-4 of the sides' lengths, in
  world space): a bilinear patch over such a quad never folds. Every other face (a triangle, an n-gon, a concave or
  degenerate quad) stays exactly as it is: make such faces quads first (Grid Fill, Tris to Quads) to put detail on
  them. On a quad with corners P0..P3 every point is the bilinear blend P(U, V) of the mesh's own corners; sizes are
  measured in the frame. The grid fills the quad less a border, and the cells on the grid's edge fan the border out to
  the quad's own four corners, so each face edge keeps its two vertices and meets its neighbour edge to edge whatever
  that neighbour's own grid. Welds are by identity, never by distance: cells share their outline vertices (each named
  by its quad and grid column and row) and the border's corners (each named by the mesh vertex it sits on), so a
  closed mesh whose faces are all replaced stays closed and manifold (a tapered box whose sides and caps get different
  counts included), and surfaces that only lie close are never joined. Nothing inside a cell is welded. The border's
  corners are the mesh's own vertices and its outer edges the mesh's own edges: the replaced region and the kept faces
  are one mesh (Subdivision Surface, Bevel, Weighted Normal and smoothing see no seam), and since joining vertices in
  Blender blends their attributes, each of those vertices and edges then takes its own data back exactly (every point
  and edge attribute and vertex group weight it had; an attribute under one of the group's own names,
  ``angelo_detail_made``, ``angelo_detail_cell`` or ``angelo_detail``, gives way to the group's), at its own position
  bit for bit. A corner the replaced faces alone used keeps its data too. The longer side is the longer by world
  length; on a tie (within 1e-5) the side whose direction is nearer the world X axis, then Y, then Z, then by its
  signed components (two sides of one face always differ in one), so a face wound the other way (an Apply Scale on a
  mirrored object) gets the same grid.

  - **Grille**: a border of **Margin** (at least a fiftieth of a cell), cells about **Cell Size** square (**Vent
    Slots** cells four cells long along the quad's longer side), each with a **Round** hole whose diameter is
    **Opening** of the cell's narrower side, or a **Square** hole or slot whose bars are (1 - Opening) of it, the same
    width both ways; **Depth** deep along the face normal (at least a hundredth of the cell's narrower side, so the
    walls keep a height float32 can hold near the mesh's origin: a smaller Depth is raised there, and the operator
    warns and the receipt's ``notes`` and ``depth_floor`` say so, by Add's estimate), open at the bottom with **Through** (its rim is then an open edge, by
    design). A quad too small for one cell inside its
    border stays as it is. Rims and border are ``grille``, walls and bottoms ``opening``.
  - **Cloth**: a seam allowance of a fiftieth of a cell, cells about **Cell Size** across, **Squares**, **Channels**
    (along the quad's longer side) or **Diamonds**, raised along the face normal by **Puff** x h with p(x) =
    sin(pi x)^0.7: squares h = p(u) p(v) of the cell coordinates, channels p of the across coordinate eased over half
    a cell at the ends, diamonds p(u + v) p(u - v) eased at every side; flat at the border. Each cell's height is
    scaled down by up to **Variation**, seeded per cell (per channel, per diamond) by integer hashing, so every seed
    gives its own result. **Stitches** adds short ridges beside the seams (for channels, along them), seated by a
    ray on their own quad's cloth (a ray that first meets another surface makes no stitch there) and sized by the
    cell in world Blender units; they are separate open strips. Cloth is smooth shaded.

Sizes are world units (metres at the scene's default Unit Scale of 1; with another Unit Scale the fields show the
scaled length, and the API takes Blender units, as every operator does). Geometry is float32 in the object's space,
as Blender's own: the frame holds no translation, so an object far from the world origin keeps its detail, while a
mesh whose own coordinates lie far from its origin (millions of units) loses sub-unit detail as any mesh does.

Limits (stated, with follow-ups for the next release): the weld gives back exactly the point and edge attributes
the mesh had when the detail was added; one added to the mesh later, and every attribute when the bare node groups
are used from the Node Groups page, is blended along the replaced border (add the detail again with Pieces Add to include it). The
operator's tooltip, the Grilles and Cloth assets' descriptions and every grille or cloth receipt's ``notes`` say so. A
grille's depth floor under float32's spacing at the face's own coordinates can round away, and the notice comes
from Add's estimate, which can differ from the node at an exact float32 rounding tie of a cell count. A stitch on a
sliver quad many times longer than wide can reach a little past the receipt's reach, which its check then reports.
Round openings follow the quad's own parameters, so on a skewed quad they are ellipses. Add's preparation reads
every chosen face, so a mesh with one eligible quad beside a cap of 100,000 corners still pays for reading the cap
(the card reads the input once more); reusing that read and measuring large-input preparation on its own is next
release's work. After a topology change or an instance join inserted upstream, New Seed reports that its checks
failed: its ``input_unchanged`` check compares the topology reaching the modifier (vertex, edge and face counts, a
digest of which vertices make each edge and face) and whether it holds instances with what Add read; it does not
look at the face choice or a face mask's values. Failing, the card says to add the detail again; re-run Add. New Seed certifies only what it measures again (pieces, limit, reach, bounds, the topology reaching the
modifier): the face choice and the counts it gave are Add's, and the receipt moves them under ``at_add`` (Faces,
Attribute, the modifier's face settings, chosen and unchosen faces, input faces, the estimate), so a face setting
changed on the modifier since Add never makes a check claim today's pieces on Add's faces. A result card follows the modifier its Add made by identity (object session_uid, modifier persistent_uid, group),
not by name, so a rename keeps it and the receipt then carries the new names; a detail that was removed or replaced
refuses New Seed and says to add the detail again. A modifier that takes over both the removed one's identity
(Blender can hand the uid again) and its group is the one detail holding that group and its receipt, and New Seed
acts on it. The GUI suite opens
the card with the operator's invoke (not through F3) and compares the view with the result card shown; driving F3
and comparing with the card dismissed are next release's work. Fasteners screw heads are built procedurally without
Mesh Boolean from 2.3.0 on (the template is rebuilt); a pre-fix Fasteners modifier or kit asset already saved in a
file keeps the Manifold Mesh Boolean graph it was made with, so opening that file on a ``WITH_MANIFOLD=OFF``
development build (such as ``blender_lite.cmake``; all shipped 2.3.0 release builds enable ``WITH_MANIFOLD=ON``)
produces no screws until the modifier is re-added or the kit group replaced.

``size``, ``spacing``, ``margin``, ``cell_size``, ``depth`` and ``puff`` at 0 are automatic from the median chosen
face's world area (side s = its square root): heads 5 % of s, four heads apart, a head in from the edge; grille cells
s / 10, three quarters of a cell of border, half a cell deep; cloth cells s / 4, a fifth of a cell of puff
(``detail_pieces_spec.resolve_pieces``). Every count rounds with the panels' size slack (1e-5), so a dimension
exactly on a half (a 3.8 m side at 0.4 m) gives the same count in the estimate, in the node and after Apply
Transform. A parameter another kind reads, set to a value other than its default (within float32 rounding, as an
operator property holds it), is refused, never ignored; a grille has no seed.

Faces the modifier made carry ``angelo_detail``: 5 fastener, 6 grille, 7 opening (the openings' walls and bottoms),
8 cloth, 9 stitch; the faces that came in keep theirs (0 when they had none). Heads' and cells' faces carry
``angelo_detail_cell``, their number from 1 (stitches their cell's). Refusals come before anything is kept: no faces chosen, no area,
spacing under the head size (heads would overlap), another kind's parameter, an internal attribute name, a linked
or overridden object, input holding instances, too many heads or cells (``LIMIT_EXCEEDED``, ``too_many_pieces``),
for a grille or cloth more than 2^22 vertices, edges or faces reaching it (the weld's and restore's element
numbers stay exact through float32 and Blender's Round only that far; the groups themselves pass a denser mesh through
with the warning; ``too_many_elements``), text attributes of any name (Geometry Nodes' joins drop them;
``text_attributes``), for a grille or cloth a point or edge attribute of a type the restore cannot carry exactly
(FLOAT4, 2D integers; ``unkept_attributes``), a vertex with no finite position (``not_finite``), and no room for anything (``no_room``). What the node made is read before the modifier is kept: a node that capped,
or made nothing (every head unseated, an upstream modifier removing the Selected mask), takes back its modifier, group
and mask, and the call is refused; so does any failure from the first change through the receipt's storage (the
receipt is strict JSON: no NaN or infinity). The object's frame record and basis are put back exactly as they were.
The Selected mask is registered before its values are written and owned only once the call succeeds: a refused Add
leaves the mesh and object exactly as they were. Masks of removed Pieces modifiers stay on the mesh (a stated limit:
a node graph can build a mask's name, with Join Strings or a driver, so no scan can rule its use out; a leftover
mask changes nothing, and the Attributes panel removes it).
A refusal leaves Edit Mode as it was. **New Seed** reads back the modifier it reseeded, wherever it now sits in the
stack (the modifiers after it switched off for the read), and refreshes the receipt's values (as the modifier holds
them now), reach, input and output bounds, piece counts and checks together. It does not re-check which faces the
modifier chooses: that choice and the face counts it gave are Add's, kept under the receipt's ``at_add``. A live edit
that capped it shows as capped, with the checks failing; a depth notice whose values changed is dropped. A modifier switched off in the viewport is
refused (``modifier_off``): its facts would be another modifier's. After a topology change or an instance join
inserted upstream, New Seed reports that its checks failed: re-run Add (a stated limit). New Seed refuses non-finite bounds and keeps the
receipt strict JSON; a refused New Seed puts the seed back and says why on the result card.

Limits
------

Every bound reads what the call will really make, and the node holds the same bound for a live edit:

* **Panels**: ``detail_spec.MAX_PANELS`` per modifier. The estimate (``detail_system.estimate``, an estimate, not a
  strict bound: a different n-gon triangulation (Beauty in the node, ear clipping here), float32 rounding of positions
  far from the origin, or render-level Subdivision can make more; the node's own cap holds every case) reads what
  reaches the new modifier, the object's evaluated mesh with every modifier above it (a Subdivision Surface, a Mirror, an
  earlier Add Panels), in world space, and splits it as the node does: n-gons and bent quads as their triangles,
  long quads as their strips, a k-cornered face into k quads at its centre and edge midpoints, unequal children
  counted from their geometry, each threshold as low as 4^-Variation of the square. Over it the call
  is refused (``LIMIT_EXCEEDED``, ``too_many_panels``). In the node, a quadtree level whose split would pass the
  limit is not made, long quads are not cut into strips when the strips would pass it, and a chosen region already
  over it passes through unchanged; either way the modifier shows a
  warning and every output face carries ``angelo_detail_capped`` (the receipt's ``capped`` and the
  ``within_limit`` check), so lowering Panel Size on the modifier, or a modifier added above it later, stays
  bounded.
* **Cables and pipes**: ``detail_spec.MAX_CABLE_FACES`` per call, counted as runs x points x profile sides plus the
  couplings' rings (``detail_spec.cable_work``; a bridged pipe's length counted up, across and down), and
  ``detail_spec.MAX_COUPLINGS``. In the node, couplings are never closer than two radii and spaced wider when needed
  so the modifier makes at most ``MAX_COUPLINGS`` (each run gets its share less one, plus its first ring). The
  receipt's ``couplings`` is the estimate at Add. Cables' live edits are bounded by their sockets only (Count 64,
  Resolution 256, Sides 16 at most). The node's warning is shown as written (English): a Warning node's message is
  data, which Blender does not translate.
* **Fasteners, grilles and cloth**: ``detail_pieces_spec.MAX_FASTENERS`` heads (20,000, about 36 faces each),
  ``MAX_GRILLE_CELLS`` cells (30,000, about 33 faces each) and ``MAX_CLOTH_CELLS`` cells (10,000, about 80 faces each
  and 40 more with stitches) per modifier, each about a million faces at the limit, like panels. The estimate
  (``detail_pieces_spec.estimate_groups``, one array pass per corner count, so a mesh of any size is counted at once)
  is the node's own arithmetic on what reaches the new modifier, in world space:
  exact for grilles and cloth, and for heads an upper bound (a head that cannot be seated is not made; equal on
  planar convex faces). Over it the call is refused; what the node made is then checked before the modifier is kept
  (above). In the node, a total over the limit (or one that is not a number) makes nothing: the mesh passes through
  as it came, the warning shows (translated) and every face carries ``angelo_detail_capped``, so a live edit of
  Spacing or Cell Size stays bounded. Measured on the Linux pool VM (angelo-pool210-d, 56 vCPU AMD EPYC 7B13, shared
  and loaded, Release build of the detail-kit head with this branch's add-on), ``test_blender_detail_pieces``: a
  session's first call builds its group (fasteners 0.46 s, grille 2.3 s, cloth 3.6 s: the groups hold 199, 489 and
  647 nodes), later calls copy it (14-31 ms); the evaluation near each limit (5 trials): 19,600 heads 1.06-1.17 s
  (711,556 faces), 29,241 grille cells 1.24-1.25 s (967,689 faces), 9,801 stitched cloth cells 1.74-2.56 s
  (1,179,288 faces). The turn budget is 10 s; Mac 1 and the Windows VM were not measured. The viewport's cost of that
  much geometry (``test_blender_detail_pieces_card``, the whole window redrawn ten times, median of seven, the same
  VM under Xvfb with software Vulkan, so an upper bound well above a GPU's): 520-610 ms a redraw against 55 ms for
  the same framed view without the pieces. A real GPU was not measured.
* **Panels on faces that are not rectangles**: a rectangular panel's gap ring and chamfer move its edges in by
  exactly **Gap** (along its two axes); any other panel is scaled uniformly about its centre, so its nearest edge
  moves in by Gap and its farther edges by more (on an elongated strip, its ends by up to its length / width x Gap):
  never outside the panel, but a wider ring there (an even per-edge inset is 2.3.0 backlog). A panel counts as a
  rectangle when every corner's edge directions have a dot of at most 1e-5 (``detail_inset.RIGHT_ANGLE``): float
  noise on a real rectangle stays under it, so a rectangle keeps the exact inset unless rounding far from the origin
  pushes it past (then it gets the uniform one); a sliver skewed by less than that keeps the two-axis inset with at
  most 1e-5 x its length past its edge. Reviewed corners (Codex rounds 4 to 14; tested in
  ``test_blender_detail_shapes``): wide gaps on skewed strips, corners clipped to a centimetre and metre-long slivers
  stay inside their panels; what remains is stated here (the uniform ring after Apply Location far from the origin,
  and a non-planar quad's split under Apply Scale), with an even per-edge inset in the 2.3.0 backlog. A degenerate
  panel has a normal that cannot be trusted, so it is never raised, recessed or given a greeble and stays flat on its
  face (``detail_quads.degenerate``, at any scale from micrometres to kilometres; each stage reads the panel it is
  given): one under the minimum shape ratio (area at most 1e-6 x its perimeter squared, ``detail_spec.DEGENERATE``:
  three collinear corners, a collapsed edge, a rectangular strip of about 250,000:1), or one whose Blender normal
  disagrees with its corners' own (``detail_spec.NORMAL_AGREE``: a tiny face far from the origin whose normal rounds
  away to Blender's +Z fallback).

``benchmark_blender_detail_bounds`` times each kind at its sizes up to the limit (build plus first evaluation, the
worst case: every panel greebled, sixteen panels a face, cables at 64 runs of 255 points per span), 20 trials per
size after a warm-up, and ``wrapped_op_budget.bound_from_timings`` sets each limit to the largest size whose p95
fits the turn budget (10 s) on Mac 1 and the Windows VM, cold calls included; nothing is extrapolated (the bench lifts
the limits for its own process to time past them). Measured 2026-11-27, p95 of 20 trials:

================================  ======================  ======================================
Kind and size                     Mac 1 (M4 Pro, cold)     Windows (n1-standard-16, Xeon 2.3 GHz)
================================  ======================  ======================================
panels 100,000                    1.33 s                  3.24 s warm, 3.17 s raised, 5.22 s cold
panels 200,000                    2.17 s                  6.82 s warm, 8.21 s raised (cold not run)
panels 400,000                    4.49 s                  13.7 s warm, 14.4 s raised: over
cable faces 1.56 million          1.24 s                  3.80 s
couplings 20,000                  0.15 s                  0.35 s
the kit's six first groups        0.96 s                  2.53 s
================================  ======================  ======================================

Windows is the slower machine: ``MAX_PANELS`` is 100,000, the largest size every panels kind (warm, raised and
chamfered, a session's cold first call) was measured to fit; ``MAX_CABLE_FACES`` (1.6 million) and
``MAX_COUPLINGS`` (20,000) fit at their limits. Mac 1's figures are the first bench's (every trial cold, so no
lower than a warm call's); Windows ran the published 2.1.0 MSI with this branch's add-on overlaid (no C or C++
changes). Provenance: Windows ran 1f434f39446 (its node capped at 400,000, every size timed under it), on
a Windows test machine with the published 2.1.0 MSI (SHA-256 6698933b...4e80) extracted with ``msiexec /a``; Mac 1 ran
14e78b01547 with the first bench. The first viewport draw of the result (about a million faces at the limit) is not
timed. Adding the kit's groups to a file is one click, once per file.

The frame benchmark compares the same update with and without ``detail_frame`` at 16, 200 and 2,000 paneled
objects, each with its own panels group. It moves one unrelated mesh (``frame_unrelated``), moves 12,033 unrelated
meshes together, each with a Bevel and an untagged Geometry Nodes modifier (``frame_bulk_unrelated``, also at 0
paneled objects: the session's panels template group is still in the file, so the check stays on), or moves and turns
every paneled object (``frame_moving``). It alternates the two arms across 20 trials by default and reports the median
and spread of their paired differences. These timings include Blender's traversal of graph IDs to yield the update
entries and describe these workloads.

Median added time per update in milliseconds, with the 25th to 75th percentile of the 20 paired differences; the
update alone (no handler) is the native arm's median. ``native`` is the shipped path (``_bpy._angelo_updates``, with
the quiet case settled natively); ``Python walk`` is the same handler iterating ``Depsgraph.updates`` and checking
every holder in Python:

============================  ============  ======================  ======================
workload, paneled objects     update alone  native                  Python walk
============================  ============  ======================  ======================
one unrelated mesh, 16        0.05          0.013 (0.009 to 0.019)  0.029 (0.021 to 0.035)
one unrelated mesh, 200       0.19          0.033 (0.027 to 0.047)  0.061 (0.057 to 0.072)
one unrelated mesh, 2,000     2.67          0.29 (0.21 to 0.39)     0.35 (0.28 to 0.42)
12,033 unrelated, 0           94.3          3.24 (2.96 to 3.47)     92.9 (92.2 to 93.6)
12,033 unrelated, 16          89.4          2.24 (1.70 to 2.54)     91.2 (90.5 to 92.0)
12,033 unrelated, 200         88.5          1.96 (1.61 to 2.36)     91.7 (91.2 to 92.6)
12,033 unrelated, 2,000       93.7          2.50 (1.77 to 3.09)     91.4 (90.7 to 92.2)
all paneled moving, 16        0.17          0.08 (0.06 to 0.10)     0.73 (0.70 to 0.75)
all paneled moving, 200       1.90          0.71 (0.57 to 1.29)     5.77 (5.65 to 5.90)
all paneled moving, 2,000     21.5          8.73 (8.04 to 9.39)     60.3 (59.7 to 60.9)
============================  ============  ======================  ======================

The unrelated bulk move costs about 0.2 microseconds per updated object in the native walk (2-3 ms over 12,033
objects), flat across 0 to 2,000 holders; it is not bounded by the updated objects alone: the walk visits every ID
node of the graph whenever any ID was updated, and the handler's own work per update grows with the holders (one
unrelated mesh moved: 0.013 ms at 16, 0.29 ms at 2,000). Moving paneled objects that only moved costs about 4
microseconds each natively (8.7 ms at 2,000), against about 30 in the Python walk (60 ms at 2,000), since Blender
settles the quiet case during its own walk. In the Python-walk arm the bulk update without the handler was itself
slower (142 to 151 ms rather than 88 to 94), a carry-over from the walk that this benchmark did not isolate; its
paired difference therefore understates the Python walk. Provenance: 51a04649dc9 Release build (gcc 14.2, Linux),
angelo-pool210-d (56 vCPU AMD EPYC 7B13, shared with other lanes; the arms alternate per trial), ``benchmark_blender_detail_bounds.py --trials 20``,
the Python-walk arm with ``--python-walk``, 2026-12-01 (the earlier table, on c722df82492 before the native quiet
case, measured 37.4 ms added for 2,000 moving paneled objects; 1358084d13f measured 56.3).

The node-group kit
------------------

``angelo.detail_kit`` adds to the open file each kit group it does not hold yet (``detail_kit.KIT``), marked as an
asset with a description and the tags Angelo and Detail Kit, the geometry ones flagged as modifiers so they appear in
Add Modifier and the Geometry Nodes editor's Add menu: **Angelo Panels**, **Angelo Cables** and **Angelo Pipes**
(two anchors), **Angelo Falloff** (a field: 1 within a radius of an object, easing out over its softness),
**Angelo Grow Curves** (trim curves to a factor, staggered per curve, for growth and tracers), **Angelo Edge
Wires** (wires along edges sharper than an angle), and **Angelo Fasteners**, **Angelo Grilles** and **Angelo Cloth**
(at unit axes, as Panels: the frame keeping applies once a card or ``angelo.detail_pieces`` adds them). A group
already in the file is left as it is.

Cost
----

Writing a group node by node through Python costs about 1.7 ms a node (the panels group's nodes took about
340 ms, the cables group's 174 about 280 ms, on the Linux pool VM), while copying a built group takes about 2 ms.
``detail_templates.new_group`` builds each kind once per session into a hidden template (``.Angelo Detail <kind>``,
no users, so Blender never writes it into a saved file) and hands every call a fresh copy under the group's own
name: each call still makes one new group and edits none. A template carries the ``angelo_internal`` property
(``blend_file.INTERNAL``): Angelo's file inspector and the scenario orphan count do not list it as the file's unused
data, on every side of a comparison alike; Blender's Outliner Unused Data view still shows it, and purging it only
costs the next call a rebuild. A template gone after Undo or a file load, or built by
another builder version (``detail_templates``), is built again. ``test_blender_detail`` records cold and
warm calls and per-size timings (build plus first evaluation).

The card
--------

Chat bar :menuselection:`+ --> Model --> Detail Kit` (``angelo.detail_card``), or F3 > **Panel Detail** / **Cables and
Pipes** / **Fasteners, Grilles and Cloth** (their invoke): one card (``detail_card``), centred while choosing,
with four pages. **Panels**, on the
mesh active when it opened: All Faces, Selected or Top Faces; panel size Small, Medium or Large (half, once and twice
the automatic size); depth Shallow, Medium or Deep (6, 12 and 24 % of the panel size); greebles None, Some or Many.
**Cables**, between the selected objects in order along the line they spread most on: Cables or Pipes, how many, sag
Taut, Loose or Heavy (3, 8 and 20 % of the span) or a pipe route Direct or Up and Over. **Pieces**, on the mesh:
All Faces, Selected or Top Faces; Fasteners (Rivets, Screws, Bolts or Mixed; In Rows or At Corners), Grille (Holes:
round, 55 % of the cell across; Vent Slots, 60 %; Wire Mesh: square, 85 % and through) or Cloth (Squares, Channels or
Diamonds); size Small, Medium or Large (half, once and twice the automatic sizes); a grille has no seed, so its
result has no New Seed and says so; its refusals are its own sentences (no mesh, instances, no room). **Node Groups** adds the kit. Add runs the operators' own path and pushes one Undo step (from Edit Mode it leaves the mesh in Object Mode: an
Undo step pushed in Edit Mode holds only the mesh, so Ctrl+Z would leave the detail), then the
card moves to the corner with the result, whose **New Seed** reshuffles what was added (one more Undo step). Add is
off, with the reason, while the card can tell it would be refused (no mesh, fewer than two or more than 16 objects);
a refusal stays on the card as a sentence in the person's language for each reason (``detail_card.REFUSALS``, a
general one otherwise), never the operator's English, which is for the agent. A failure no refusal foresaw shows a
general sentence and logs the detail.

The agent
---------

``detail_ops`` declares ``detail_panels`` (target a mesh, Object mode; one modifier and one new node group) and
``detail_cables`` (no target; one new object and its anchor empties, one new node group; anchors and the surface
only read; the view layer's selection and active object change, declared as the ``scene`` family) for the shared
typed-operation pattern, parameters as above, ``anchors`` and ``points`` reaching the operator as JSON. Their checks
read the receipt: for panels, the mesh unchanged, one modifier added, panels made, every face that reached the
modifier outside the choice kept, the node's limit not reached, detail within 1.9 depths of the mesh (world space);
for cables, one object, every run made, ends at the anchors (within the end disc, or the row of pipes either side of
the centre, plus four radii), and for free cables every mid-span drop within the sag and its variation. Each new
node group holds its receipt as JSON in ``angelo_detail_receipt``, with those checks in it (name, passed, detail),
so the script route sees the same verification the runner will give. Sizes in the receipt are world metres. The
limits above enforce the turn budget today; the declarations' ``input_bound`` stays None until the runner's
``measure`` hook lands, which will read the same estimates.

``detail_pieces_ops`` declares ``detail_pieces`` the same way (target a mesh, Object mode; one modifier and one new
node group; SELECTED writes one face attribute; the frame's record is on the object: ``mutates`` modifiers, mesh and
object). Its checks read the receipt, counted on what this modifier made (``angelo_detail_made``): the mesh
unchanged, one modifier added, heads or cells made, the faces kept (every face that came in for fasteners, at least
those outside the choice for a grid), the node's limit not reached and the count within it, and the detail within
its reach beyond the input's bounds (any point of a head within 0.66 of its size of its seat, the puff plus the
stitches, a grille's depth or its floor, which passes an open surface's bounds). The receipt (in the new group's
``angelo_detail_receipt``) holds the kind, the count and its unit, the estimate and limit, the resolved sizes, the
seed, the faces made and kept, roles and bounds. The operator's refusals are English (the agent reads them); the
card shows its own sentences.

The agent finds the kit through the feature guide (``detail_kit``), and where its work is: an
``angelo_agent_capabilities`` ACTIONS lookup naming a kind the kit does as a whole (mesh inset: panel lines and
recessed panels) answers with a one-line ``see_also`` to it (``Guide.instead_of``); bevels, subdivisions and curves
are not claimed, as the kit does not replace them.

The live eval's ``detail`` set (``eval_detail_tasks``) grades outcomes whatever route made them, and records the
route in each check's details (``detail_kit`` or ``other``) beside the trial's tool counts. Its fixture is built
once per scene. ``ANGELO_DISABLE_DETAIL_KIT=1`` starts Angelo without the kit (no operators, + menu row, guide entry
or see_also): the baseline arm of a measured run, on the detail set and on everyday tasks whose lookups the see_also
reaches, with the same prompts, scene and grading on both arms.

Validation
----------

``test_native_detail_spec``: the catenary against its cosh closed form from 1e-4 to 10 spans of sag, the parabola
limit, parameters and refusals (each with a reason for the card), automatic sizes proportional to the input, the
quadtree estimate with corners and variation, strips, the cables' and pipes' work, couplings too close, FACING.

``test_native_detail_ops``: the declarations register, their schemas and defaults validate, every parameter is an
operator property with the same default, and the checks pass on a good receipt and name each fault.

``test_native_detail_card``: the pages, what waits for a mesh or anchors (more than 16 turns Add off with the
reason), the parameters each page hands the operators, New Seed on the result only, refusals as the card's own
sentences, and layouts that fit with no overlapping controls at sizes down to 480 points and scales 0.8 to 4.

``test_blender_detail`` (background): exact quadtree counts, FACING in world space on a rotated, unevenly scaled
cube, SELECTED and ATTRIBUTE, a UV sphere, seeds, refusals; a cable's centreline against the spec's catenary within
1 % of the span and its drop, bundles, a continuous three-anchor chain, draping over a crate, hugging a sphere,
points made into empties, bridge height and couplings; the kit's assets added once; every receipt through the
agent's checks; the template tagged internal; timings.

``test_blender_detail_shapes`` (background): panels on faces that are not rectangles. Trapezoids, an uneven taper,
skewed, concave, collapsed and straight-corner quads, a triangle and an n-gon from every starting corner (a trapezoid
and the uneven taper in both windings), a warped quad, a tapered cone and box: no point farther from the faces than
the depth reaches (the same check fires on the output moved 0.2 m along its face), flat panels facing as their face
does and covering exactly its area, the estimate covering the panels made (but on n-gons, a documented limit), and
exact counts at Variation 0 where unequal strips and children decide them; a mixed mesh whose 2,000 unchosen 64:1
quads are never laid out, and choosing them refused, also mirrored; concave and folded trim arrays and a folded trim
on a non-uniformly scaled object, split as Blender draws them; the release film's tapered box within its height.

``test_blender_detail_limits`` (background, held-out shapes): a 512-sided cap's estimate covering what the node
makes, a cylinder and Subdivision Surface level 3 refused, a second Add Panels reading the first's output; a live
Panel Size edit and a 409,600-face region bounded by the node; couplings refused and bounded live; two Selected calls
kept apart; FACING matching the estimate under non-uniform scale; world metres on a 0.01 scale; a 10:1 face as
square panels; a concave L's panels inside it; the gap exact on both axes; a linked object refused; an anchor in
another scene refused; cables in the active collection (the scene's when it is excluded); the eval fixture built
once and its baseline switch.

``test_blender_detail_frame`` (background, held-out shapes): a mirrored object raising outward, a moved object
keeping its detail, no live transform; Apply Transform keeping the world shape on a rotated, unevenly scaled cube, a
mirrored one, Apply All on a centimetre import, a 0.1 m plane 300 m out and a 2 m plane 2 km out, the child of an
animated empty after a frame change, a data-API apply then a move, and the same apply as raw positions with no update
tag, including a quad whose first vertex stays fixed; 2:1, 5:2 and square hulls at Variation 0 applied at twelve
turns; Copy to Selected onto a fresh object and onto one that lost its panels; Link Modifiers onto many objects
in one update, a repeated link with Undo and Redo, and a same-count transfer; Duplicate Modifier after a turn;
a reopened v10 linked record and repair of records with invalid values or a short sample array; a worker thread
and a scene outside the file writing nothing; a file without panels looking at no object, and its first panels
followed; twenty paneled objects where unrelated updates above the former cutoff
and moving every holder run no full check, Apply on one of them, after a group rename and after File Revert;
an unreadable frame not read again on every update.

``test_blender_detail_typed_apply`` (background, the production paths): the agent's typed ``transform_apply`` on a
paneled object refused before anything is staged (its exact revision is unavailable while string sockets name the
panels' attributes), and the approved script route applying it with the world shape kept, one Undo and Redo; a
deleted paneled object brought back by Undo held again, its Apply after a turn keeping the world shape.

``test_blender_detail_card_states`` (GUI): no mesh, one object, a refusal on a lid facing down, Add from Edit Mode
and from Sculpt Mode then one real Ctrl+Z, Arabic, 2x and 4x interface scale, each captured; the other states in the
run's own language and scale, restored at the end.

``benchmark_blender_detail_bounds``: the limits' timings (above).

``test_native_detail_pieces``: every ``_angelo_*`` working name reset at the input, the tie order of two sides
the same whichever is called first (walls, mirrored squares, 500 random pairs), parameters and refusals with their
reasons (another kind's value refused, a float32
default accepted, a grille's seed and an internal attribute refused), automatic sizes in proportion, the moved-in
outline (exact miter on a skewed quad, a concave corner, a sliver capped), heads per side and the same layout from a
1 cm plate to a 40 m wall, which quads take a grid (convex, warped, a dart, a straight corner, a triangle), grid
counts with a border and slots along (a tie decided by the sides' directions, whatever the winding), the estimate
leaving other faces alone, a grille's reach at least its depth floor, the declaration and operator properties,
the checks naming each fault, each kind's reach, the card's Pieces page, its parameters and its own refusal sentences
at sizes down to 480 points and scales 0.8 to 4.

``test_blender_detail_pieces_card`` (GUI, Director): the operator's invoke opening the card on its Pieces page
(F3 itself is not driven), bolts on a crate by clicks (as estimated, the geometry unchanged, the view compared with
the result card still shown, so the card is part of that difference) and one real Ctrl+Z, vent slots on a turned plate (no New Seed for a grille), diamond cloth on a seat's top and New Seed, and the
viewport's redraw cost near each limit.

``test_blender_detail_pieces`` (background, held-out shapes: a turned box scaled (2, 1, 0.5), a 20-sided cylinder, a
concave L prism, Suzanne, a centimetre import, a mirrored box, a 40 m wall, a square frustum and a tapered 12-sided
prism, a dart quad, two plates joined by a narrow bridge): heads seated on every face and as estimated on planar
convex ones, flush, each the asked kind, world size and outward, none floating off a non-convex face; grilles and
cloth as estimated, closed meshes staying closed and manifold with every pattern (the tapered ones too, met by their
kept caps at the same positions), a concave quad and n-gon caps left as they were, openings exactly their depth and
a millionth-deep hole keeping its walls (and a hundred-millionth-deep one at z = 1, raised to its floor with a
notice; a deep enough one without),
through openings, slots along the longer side, the puff within its height, even cells at Variation 0, seeds; FACING
in world space, SELECTED; refusals with nothing added, a call that makes nothing taken back, a receipt counting only
its own work over an upstream piece number and a stacked modifier, Edit Mode restored after a refusal, every input a
single value; the node's limit under live edits; the agent's reach check passing rivets at an open edge and a big
cloth cell's stitches and a tilted sheet's stitches staying off a sheet above it; a grid keeping loose vertices and
edges and a person's point and face attributes exactly (the replaced quad's own corners keeping theirs), a
person's attributes under the group's own names never restored over them, every pattern wound one way and
facing out, no value left on a socket Blender reads as an implicit field, two sheets 2e-7 m apart staying apart,
a sheet scaled 1e-6 across keeping every vertex; a custom normal changing nothing, Vent Slots the same through Apply Scale on a mirrored
square, an infinite or NaN size passing the mesh through; a failed Add taking everything back (a failed record, a failed receipt, a stripped mask on a fresh and a
recorded object, a NaN vertex; the object's frame record compared too), text attributes and too-dense meshes
refused, working names and point roles on a mesh changing nothing, a parent group's out-of-range value or
subnormal axis passing through (an in-range one making cells), a far sliver chosen as the preflight chose it,
mirrored squares in four orientations keeping their slots through Apply Scale, New Seed refusing a switched-off
modifier and reading changed values, old Selected masks kept (never pruned, nor put in Panels' owner record), New Seed reading its
own modifier below another and saying when it capped; Apply Transform keeping each kind's world shape; the kit's
assets; timings (above).

