.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Scattering with biomes
======================

A scatter system places layers of assets on a surface by rules, as plain geometry nodes the person can open and edit
(``scatter_nodes``, written by code; no node-group file ships). The surface is never changed: the system is a new
object whose Geometry Nodes modifier reads it. Assets are objects in the file, from the person's scene or imported
from the Angelo Library (``angelo_library_search`` / ``angelo_library_import``: ToonLab's open catalog, Fab when
connected); Angelo ships no content pack.

Status (shipped in 2.1.0): layers, rules, the biome file format and six presets (``scatter_spec``), the node
group builder (``scatter_nodes``), the system with culling and proxies (``scatter_system``), the operator and its
+ menu row (``scatter_ui``), the Scatter card with Library models per biome layer (``scatter_card``) and the agent's
operation (``scatter_ops``, registered through the shared ``wrapped_ops``) are implemented and proven in the app
(``test_blender_scatter``, and in Director Mode ``test_blender_scatter_card``). Added in 2.2.0: wind
(``scatter_wind``, `Wind`_) and Make Editable (``scatter_realize``, `Make Editable`_), with their operators, the
card on an existing system (``scatter_card_system``) and the agent's ``scatter_wind`` and ``scatter_realize``
operations (``test_blender_scatter_wind``, and in Director Mode ``test_blender_scatter_wind_card``). 2.2.0 also
fixes a layer of several assets, which placed every one of them at each point (it now places one, drawn by weight),
measures an asset's footprint in its own space and with everything it draws (an instance leaves out the object's
scale, which spacing and culling used to include), spaces tilted assets by how far they lean, gives every allowed seed
its own stream (float maths merged seeds above 2^24), culls against the camera frame's own planes, and rebuilds a 2.1
system by its group's own objects (``test_blender_scatter_rebuild``).

Layers and rules
----------------

A layer has a name, 1 to 16 assets with weights, a density (points per square metre, Poisson-disk spaced), a
spacing (collision radius multiplier), a transform (scale range, align to the surface 0 to 1, random yaw, tilt), a
seed, and ``wind``: how much it sways when the system has wind, 0 to 1 (default 1; the presets keep stones, shells,
cacti and logs at 0 and trees stiffer than grass). Its density is multiplied by its rules, each a factor from 0 to 1
eased over ``soft`` with the Map Range node's Smooth Step (``scatter_spec.band``):

* ``slope`` {min, max, soft}: degrees from horizontal.
* ``height`` {min, max, soft, relative}: world Z in scene units, or 0 to 1 over the surface's height.
* ``mask`` {name, invert}: a float attribute or vertex group on the surface; painting it is Blender's own weight or
  attribute paint.
* ``distance`` {objects, keep_away | near, falloff}: keep out of a radius around other objects (paths, buildings),
  or stay within one.
* ``noise`` {scale, amount}: patchiness.

Layers are placed in order; each keeps its points apart by its collision radius and avoids the earlier layers'
points by the sum of both radii, so big trees placed first keep shrubs out of their trunks. The collision radius is
how far its assets reach across the ground from an instance's origin, at its largest scale, times its spacing
(``scatter_spec.origin_radius``, ``scatter_system.asset_radius``): the farthest corner of the box around what an
instance draws, in the asset's own space (``scatter_bounds``: its evaluated geometry with every nested instance and
their transforms, points and curves widened by their drawn radius, a curve by its hull (Bezier handles, and the
handles of the Bezier each Catmull-Rom segment equals, so a curve bowing out beyond its points counts as drawn, with
its radius bounded the same way and Blender's 0.01 where it has none), and
an object's own evaluated bounds for a volume
or Grease Pencil (its layers' transforms included), so an Empty instancing a collection has its collection's size; a
volume or Grease Pencil inside nested instances, whose size cannot be read where it sits, is refused rather than
measured too small; each asset is measured once per scatter, and its
instances moved in bounded batches; an object's own scale, which an instance leaves out, does not count), plus how
far its height can lean: an instance leans by its random tilt (each tilt angle reaches ``tilt``, so the up axis turns
up to ``arccos(cos^2 tilt)``) and by its alignment to the surface (``align`` times the steepest slope it can stand on,
``scatter_system.steepest_slope``, in the system's own space: over every face where its points can land, the steepest
of its corner normals, flat, sharp and custom ones as placement samples them (flipped by a mirroring transform, as
Blender's own are; custom normals under a mirroring transform do not follow the winding, so such a surface counts as
any slope); with a slope rule a face can hold points
when any of its corners passes the rule, since the distributor reads the density at face corners; a point's normal is
its face's corner normals interpolated, which is never steeper than the steepest of them while they all point up, so
a face with a corner pointing down counts as any slope, as does a surface made of instances), capped at 90 degrees only
after both are added, and a corner at height ``z`` then reaches ``|z| sin`` of that
farther (``scatter_spec.lean``). So on the rolling ground tested, tall leaning posts no longer meet: 2 m posts
aligned to ridges and valleys with no slope rule crossed in 802 of their pairs when spaced by their footprint alone
(as 2.1 did); spaced by their lean, none do (``test_blender_scatter_rebuild``). A system keeps the spacing it was
built with until it is scattered again or rebuilt. Each
asset's weight is at least a millionth of its layer's total, and the weights are normalised before they reach the
nodes, so their scale never matters and every weight has values of the draw that pick it.

Biome files
-----------

``*.angelo-biome.json``, schema ``angelo-biome/1``, at most 64 KiB: ``name``, ``description`` and ``layers``. An
asset in a file is a Library item (``library_id``, or a ``query`` with ``kind`` resolved through the Library when
the biome is applied; the chosen items are then kept so reapplying is deterministic) or an object by
``object_name``; a file never holds a scene handle. ``dump_biome`` checks before writing, so a saved file always
loads. Presets (``assets/biomes``): conifer slopes, mixed temperate forest, meadow, rocky scree, desert scrub and
dune grass, written from scratch. A preset whose search finds nothing says so and lets the person pick.

The system
----------

``angelo.scatter`` adds one object (named by ``system_name``, at the world origin) with one Geometry Nodes modifier
running a new ``Angelo Scatter`` node group built for its layers; it never edits an existing group, so Undo removes the
system in one step. The group reads the surface through an Object input in world space; each layer is a Poisson-disk
distribution whose density factor is its rules' product (``scatter_spec.band`` as the Map Range node's Smooth Step),
whose minimum distance is twice its collision radius, minus the points within the sum of both radii of an earlier
layer's, instanced from its assets by weight (``angelo_layer`` on each instance names its layer). A distance rule
measures to its objects' surfaces in 3D (a curve as its wire). The modifier's inputs change the system without a
rebuild:

* **Density Scale** (0 to 1) and **Seed**.
* **Cull Camera**, **Cull Viewport**, **Cull Render**, **Cull Distance**: keep only what the camera can see, and
  nothing farther than the distance (0: no limit). A point stays while a sphere of its layer's reach about it (how
  far its assets reach from an instance's origin in 3D; ``scatter_system.asset_extent``), grown by how far the
  system's transform can stretch a length (exact for axes at right angles, larger under shear), touches the camera's
  view: inside every plane of its frustum, each measured in scene units square to the plane. The frustum is the
  camera's own projection as it renders the scene, read at every evaluation (the Camera Info node's Projection
  Matrix: lens, sensor fit, the render's shape, shift, orthographic scale; near and far are the camera's own Clip Start
  and Clip End), so changing the
  lens, the
  camera or the render culls by the new frame at once. The point goes through the system's full transform into the
  camera's view as Blender places it (the camera's axes made unit length; its scale never changes what it sees), and
  each plane's distance through the same transform, so neither moving, scaling nor shearing the system or the camera
  culls what is in view. Assets with modifiers, particles or volumes always render all instances: renders cull a
  layer only when every asset's render is its viewport by construction (``scatter_bounds.render_differs``): no modifier active in either mode, not a volume or a vertex/face instancer,
  curve data without a render twin set differently, and for a collection instance every object it instances alike.
  Any other layer is not culled in renders, since its size in the viewport cannot bound its render (Scatter does
  not try to predict a modifier stack: a final Subdivision can overshoot its viewport level, a Simplify cap or a
  modifier's target can change what renders). That is decided when the group is built: a modifier or a render
  setting added or changed on an asset afterwards leaves render culling stale, so while renders may cull (a camera,
  and **Cull Render** on or reading an attribute) the system's card says which layers and asks to scatter again or
  turn **Cull Render** off (``scatter_system.render_stale``). A panoramic camera sees all around,
  which no projection matrix expresses, so for one only the distance culls; the group reads the camera's kind at
  every evaluation (Camera Info's **Is Panoramic**, an output Angelo adds: ``node_geo_camera_info.cc``), so switching
  a camera between perspective, orthographic and panoramic culls by its new kind at once. A Cycles Custom camera, which
  can see beyond any frustum, is culled by the frame it reports; turn **Cull Frame** off for one. **Cull Frame** (on by
  default) is the person's own switch: off, only the distance culls for any camera. Without a camera nothing is culled.
* **Viewport Display** (the share of instances drawn in the viewport) and **Proxy** (points at the instances'
  places in the viewport instead of the assets). Renders always place the assets.

Every random choice (points, asset, yaw, tilt, scale, viewport share) takes its seed as the system's Seed plus a
whole-number offset from the layer's seed and the choice, modulo 2^31 (``scatter_nodes.seeded``,
``scatter_spec.offset``): adding the offset is one-to-one in the Seed, and the offset is one-to-one in the layer's
seed, so two different Seeds, or two different seeds of a layer, never share a stream of seeds (the numbers the
distributor is given; its own hash can still coincide, below) (hashing them together, as a
2.2.0 draft did, merged some pairs: Blender's integer hash gives Seed 5840 and 75987 the same value). Two layers of one
system whose seeds line up so that two of their streams would coincide are refused, naming both
(``scatter_spec.stream_offsets``). Whole-number nodes keep every one of the 31 bits, and no step leaves 32-bit
integers. Distribute Points on Faces multiplies its seed as an unsigned number
(``node_geo_distribute_points_on_faces.cc``), the same bits as before and defined for every seed. One limit stays
with Blender's distributor: it hashes each point seed with the triangle's index, and two different point seeds can
hash alike on one triangle, so two layers with equal density and rules could then place the same points there (on a
one-triangle surface, or where only that triangle can hold points: the system Seed 0 with layer seeds 443564832 and
1395413075 does). The streams above are distinct as numbers, not as placements; giving the distributor a seed path that
keeps every seed apart changes stock Blender
behaviour and is a follow-up.

A group records the builder's version (``angelo_scatter_version``). Version 4 (2.3.0) reads the system's own mesh as its painted instances (`Paint`_); a group of version 3 (2.2.0's builder, never released) is neither current nor outdated. In 2.2.0 a layer of several assets places one asset
per point, drawn by weight; a group built by 2.1 placed every one of them at each point, merged seeds above 2^24 and
culled by the collision radius in world space. Such a system keeps its placement until it is rebuilt: with it
active, chat bar :menuselection:`+ --> Create --> Scatter` opens its card (`The card`_), which says what the earlier
builder
did and offers **Rebuild Scatter** (``angelo.scatter_rebuild`` on the active system, in F3 search only with
Developer Extras; ``scatter_rebuild``). It rebuilds the system with today's builder, keeping every input, in one Undo
step: each input's value, whether it reads an attribute and which, and every path
to it follow it by name into today's group: its keys and drivers, in its action, in every NLA strip (meta strips
included), and the driver variables on any object that read it (an input today's group no longer has, such as 2.1's
Cull Tan X, loses its keys and drivers with it, and a driver variable reading one is refused, since its path would
read whichever input takes that identifier next). Only a group exactly as 2.1 built it is admitted: no version on
it, 2.1's inputs each once with its kind (``scatter_rebuild.LEGACY_INPUTS``), and, compared with what 2.1's own
builder (``scatter_nodes_2_1``, kept for this) makes for its layers and objects, the same interface with every
socket's settings and, node by node in the order they were made, the same kind, settings, mute state and unlinked
input values, and the same links (multi-inputs in their order). Node names do not count (Blender names new nodes in
the interface language), and neither do the numbers 2.1 baked from each layer's size (found by building the
reference for two sizes; Rebuild measures those again, so an edit to one of them is replaced). So an edited group (a
subgroup, a rewired link, a changed value, a muted node, an added
input) is refused rather than its edits lost. The objects come from the old group itself, never
from names: each layer's assets are the Object Info nodes 2.1 joined, in the order it linked them, into the Geometry to
Instance its Instance on Points draws, so each weight stays with its asset whatever the objects are called now; its
distance rule's objects are the Object Info nodes its Density Factor reads, carried into the new group as the objects
themselves. The saved layers then take the objects' current names. It refuses, before anything is made: a group already
current or not 2.1's, an input changed, doubled or removed, a group edited, a layer not as 2.1 built it (an invalid or
muted link, a loop, a reader it does not know), a surface or dependency deleted from the file, animation shared with
other objects (its paths would move theirs; a fake user does not count) or linked from another file, more candidate
points than a new scatter allows, a group with animation of its own (2.1 never animated it), animation being edited in
the NLA's tweak mode, a system that cannot be inverted or whose surface area relative to it cannot be measured (a
system and its surface scaled down together still rebuild; a system whose transform cannot be inverted is refused.
An existing system scaled to nothing still evaluates: Distribute Points on Faces gives a triangle of non-finite area,
or of more points than an int holds, no points, and none at all when the total would overflow, where it used to
crash (a surface lying in the flattened plane can still be sampled, since Blender's safe inverse keeps it finite); ``node_geo_distribute_points_on_faces.cc``, and the KD-tree sizes its
nodes in 64 bits, ``kdtree.cc``, both upstream candidates), and saved layers a new scatter would refuse (an
undrawable weight,
coinciding streams). The builder removes its own group if it fails, and a failure after the swap puts the old group back
with every input as it was. Limit: drivers are moved with the inputs they read when they sit on the system, its
group or its own animation; a driver elsewhere (on the scene, say) that reaches the system through a path such as
``objects["Scatter"].modifiers[...]`` is not found, so after Rebuild it reads the input now at that place.
Refusals show in the interface language (``scatter_spec.refusal``, ``shown``) while the
agent reads the English; a saved layer the validator rejects keeps its English reason inside the translated
refusal. The group reads the surface realized, so a surface whose own nodes output instances is sampled
where those instances are. Same-layer and between-layer spacing are measured between points in 3D, while the
collision radius is a reach across the ground: on a surface with layers stacked along their normal (an overhang over
a ledge), or on a steep incline (two 2 m posts 30 cm apart along an 85 degree slope stand 2.6 cm apart across the
ground), tall upright instances can still meet. A spacing metric that holds on every surface is a follow-up. The
candidate cap applies to an estimate (density times area; Blender rounds each triangle's count separately, so the
distributor can draw slightly more) checked when a scatter is made or rebuilt, on the surface as it evaluates then: a system or surface
transform keyed or changed later to shrink the system relative to its surface (or a render-only modifier that adds
surface) asks the distributor for more candidates, which within an int's range it samples as stock Blender does any
large density, using memory in proportion; a cap checked at every evaluation is a follow-up.

The operator
------------

From the chat bar's :menuselection:`+ --> Create --> Scatter` (or F3), ``angelo.scatter`` opens the Scatter card (`The
card`_). From its properties alone (the agent's path and scripts), ``layers`` takes the layers as JSON and ``biome`` a
preset whose layers take their objects from ``biome_assets`` ({layer name: [object names]}). It refuses, saying the
fix: a Library item in a layer (import it first with ``angelo_library_import``), layers given with a biome, a call with
neither, an asset that is the surface or has no width, a missing object, culling without a camera, and more than
1,000,000 estimated candidate points: each layer's full density over the surface as it evaluates (its modifiers' instances
realized, an Empty instancing a collection counted as that collection, each counted at the most its transform can grow
an area: ``scatter_bounds.surface_area``), since the
distributor makes them before the density scale thins them (lower ``density``). Rebuild refuses the same, on the
surface as it is when rebuilt. ``from_selection`` makes one layer of
the selected objects with the operator's density, spacing, steepest slope, follow-surface, scale range and seed (its
redo panel shows them and the culling options).

Paint
-----

A scatter system's instances can be painted by hand beside its procedural layers. On the system's card (`The card`_),
**Paint** closes the card and starts the brush (``angelo.scatter_paint``, ``scatter_paint_ui``) in that 3D view: a
circle follows the pointer, a drag paints the chosen layer, Ctrl erases and Shift smooths, one Undo step per stroke.
``[`` and ``]`` size the brush, Shift with them sets its strength, Tab picks the next layer, 1, 2 and 3 the mode; Esc,
Return or right click end it, and the view still orbits, pans and zooms. The brush's settings (radius in pixels,
strength, hardness, Smooth's relax, whether Erase and Smooth reach every layer, and Paint's slope and height limits)
last for the session (``WindowManager.angelo_scatter_brush``).

* **Where the instances live.** Painted instances are the system's own mesh's points, in the system's space: the
  group's first input (``scatter_nodes.PAINTED_INPUT``, a Geometry input the modifier hands the object's mesh) reads
  them, each carrying its layer, its asset's index in the layer, its rotation and its scale
  (``scatter_nodes.PAINT_ATTRIBUTES``) and an ``id`` that keeps its viewport-share draw its own. They are saved,
  undone and copied with the object, and survive Rebuild (which keeps the object and its mesh). Every procedural
  layer keeps clear of every painted point by the sum of both radii, as of an earlier layer's points, so painting
  over procedural instances replaces them there; both are culled, thinned for the viewport and shown as proxies
  alike. The instances carry the point values they were made from (``angelo_asset``, ``angelo_rotation``,
  ``angelo_scale``).
* **Paint** casts rays through the brush (from the view; a program's stroke along a direction) onto any visible
  geometry in the scene (the surface, a rock, a wall) but scatter systems' and winds' instances, which are what is
  painted, never where (and testing them would cost every ray their count), keeps the hits within the slope and height
  limits (slope from the system's up axis, as the slope rule reads it) and places those the layer's spacing allows,
  each with strength times the falloff as its chance. A stroke offers as many samples as the layer's density puts on
  the area it covers (its first dab—and the immediate dab when a held stroke returns after leaving the viewport—the
  whole disc, each continuing one the strip it adds), so strength 1 paints about the layer's own density; spacing caps
  it. Each placed point's asset is drawn by weight, and its rotation and scale
  follow the layer's transform exactly as the procedural points do (Align Rotation to Vector's factor, then a yaw,
  then a tilt; ``geometry::scatter_paint::instance_values``).
* **Erase** removes the painted points within the brush (the layer's, or every layer's), each with strength times the
  falloff as its chance. **Smooth** thins clumps: of two points of a layer closer than relax times their spacing, it
  removes one, with the same chance.
* **Speed.** The stroke core is C++ (``GEO_scatter_paint.hh``, exposed as ``_bpy._angelo_scatter_paint``): a spacing
  grid of the points (cubic cells twice the largest radius, so a spacing test reads the 27 cells about a point) is
  built once per stroke and kept in step with every dab, so a sample's spacing test reads at most 27 cells and the
  points in them, however many are painted elsewhere (cells hold few points at a layer's own spacing; a mix of very
  different radii puts more of the smaller layer's points in a cell, and cells past about a billion cell widths from
  the origin are shared), and a brush wide against a small spacing walks only the occupied cells. A dab that adds or
  removes points still resizes the mesh's point attributes once (Erase also copies the positions), so that part grows
  with the painted total. ``test_blender_scatter_paint`` records a dab's and a stroke's start beside 100,000 painted
  points on its terrain; ``bench_scatter_paint_vs_stock.py`` measures strokes beside 100,000 elements against stock's
  nearest tool.
* **By hand** a stroke hits only what its 3D view shows (Local View and the view's local collections and
  object-type filters included) and nothing beyond the far clip plane; it ends on its button's release wherever that
  happens (over the sidebar, in another editor) or when the window loses focus, and a pointer that moved farther than
  the brush's spacing between two events gets dabs all along the way. The brush follows its system by identity (a
  rename never redirects it) and draws its circle only in its own view. Shape keys keep one position per point
  (a painted point rests where it was placed), and erasing clears Edit Mode's selection history, which names points
  by index.
* **Stated limits.** Erase and Smooth measure the brush in the system's space scaled by its mean scale (the cube root
  of its transform's determinant), so under a nonuniform scale the footprint is an ellipsoid, not the world-space
  ball; Paint's density estimate uses the same mean. Paint reads each hit's face normal, where the procedural
  distributor can interpolate smooth-shaded normals, so alignment and slope limits can differ on smooth terrain; the
  collision radius saved for a layer is the procedural one, so a tall asset painted onto a wall can reach past it.
  A scatter system or wind inside an ordinary collection instancer is not excluded from the rays (only directly
  placed ones are), and a system scaled to nothing along an axis paints in its unscaled space. Because Blender view
  layers have no session UID, the hand brush binds to its starting view layer by name so Undo keeps the tool active;
  replacing the active view layer by script with another of the same name that still contains the system is a known
  limit. A program stroke makes a dab every 0.3 radii, one at a time, so a long path at a small radius
  takes time in proportion to its dabs.
* **Refusals**, saying the fix: a system an earlier Angelo built (Rebuild Scatter first) or one not built by this
  Angelo's Scatter (scatter again), one made editable (Bring Back Scatter first), its mesh in Edit Mode or holding
  edges or faces, linked from another file, or shared with other objects. A painted attribute (``angelo_layer``,
  ``angelo_asset``, ``angelo_rotation``, ``angelo_scale``, ``id``) that already exists with another domain or type is
  refused before the mesh changes. Make Editable also reads a group of version 3 (a 2.3.0 candidate's, with no
  painted points: ``scatter_nodes.READABLE_VERSIONS``); Paint needs today's.

By program (``EXEC_DEFAULT``), a stroke is a ``path``
of world points (JSON) with a ``radius`` in scene units and the brush's settings; Paint's rays are cast along
``direction`` (down by default) from two radii behind each dab. Dabs fall every 0.3 radii along the path. The
receipt (placed, removed, each layer's painted points) is reported and stored on the system as JSON
(``angelo_scatter_paint``). The agent reaches the same operator through a reviewed script
(``bpy.ops.angelo.scatter_paint("EXEC_DEFAULT", ...)``). Its typed operation, ``scatter_paint``
(``scatter_ops.PAINT_PARAMETERS``), is declared and checked at registration but not yet among the kinds the agent
calls directly (``wrapped_op_modules.AGENT_KINDS``), which a lane adds only once its suite has run it through the
program runner.

Wind
----

``angelo.scatter_wind`` (``scatter_wind``) sways a system's instances in a seeded wind with no keyframes. It adds one
object, ``<system> Wind``, at the world origin, whose Geometry Nodes modifier runs a new ``Angelo Scatter Wind``
group reading the system through an Object input; the system keeps its placement and is hidden in the viewport and
in renders (still evaluated, because the wind object reads it) while the wind object shows its instances. Wind is
its own object for speed: a group that reads the scene time is evaluated again on every frame, and in the system's
own group that would redo the whole placement each frame (measured on a 56-core Linux VM: about 20 ms a frame for
70,000 instances on a bare terrain, more with rules), where the wind group only turns instances (about 0.5 ms).

Each instance leans about its ground point, about the horizontal axis across the wind, toward where the wind blows,
by ``strength * sway * (0.55 + 0.35 sin(w + a) + 0.10 sin(2.3 w + b))`` with ``w = 2 pi (f t - d.p / g)``: a gust
wave of frequency ``f`` (gusts a second) travelling along the direction ``d`` with fronts ``g`` scene units apart,
``t`` the Scene Time node's seconds, ``p`` the instance's position and ``a``, ``b`` its own random phases from the
seed (whole-number seed arithmetic, exact for every allowed seed). The lean stays between 10% and 100% of the
strength. Nothing is keyed, so the sway follows any frame range and rate, and every render engine renders the same
pose, since the pose is the frame's geometry.

The wind modifier's inputs change it without a rebuild: **Strength** (an angle, up to 45 degrees), **Direction**
(around Z from +X), **Frequency**, **Gust Size**, **Seed**, and **Sway <layer>** for each layer (0 to 1, starting at
the layer's ``wind``). The system and its wind link each other in custom properties that a rename keeps
(``angelo_scatter_wind`` on the system, ``angelo_scatter_wind_of`` on the wind), so a duplicated wind object never
takes over and a cleared System input is mended on the next change; each Sway input is bound to its layer by index
(``angelo_scatter_sway``), so renaming a layer keeps its sway, and a system whose layer count changed is refused
until its wind is turned off and on. The operator takes degrees: ``strength``, ``direction``, ``frequency``,
``gust_size``, ``seed`` and ``sway`` ({layer name: 0 to 1}, JSON). A call changes only the values it sets: the others
keep the current wind's, or the defaults (6 degrees, 0, 0.4 a second, 8, seed 0) for new wind, and nothing is
remembered from an earlier call. Strength 0 deletes the wind object and its group and gives the system back the
visibility it had before the wind (``angelo_scatter_shown``); with no wind it changes nothing. From F3 it starts from
the target's current wind, so its redo panel adjusts it. It refuses, before any change, a value out of range, a layer
the system does not have, changed layers, and a system made editable (Off included, so Bring Back still has the wind
to give back).

The wind keeps to what it made. It finds its modifier by ``Modifier.persistent_uid`` (``angelo_scatter_wind_modifier``,
so a renamed modifier is still found) and records the group and the mesh it made (``angelo_scatter_wind_group``,
``angelo_scatter_wind_mesh``): Off deletes only those, never a group or mesh the person put in their place. A changed
group, or an input of it that was deleted or given
another type, refuses every change but Off before anything is read or written, and the card then offers only Off
(Off given explicitly, from F3 too, reads nothing of the wind). A wind is the system's by the two links, whatever state
its modifier is in, so Off removes one whose group was cleared. A new wind object takes the system's own viewport and
render visibility and its eye in the view layer, so the wind of a scatter kept out of renders stays out of renders.
A sway given as JSON null, or a number too large for a float, is refused like any other value out of range.
Limits: a wind object duplicated from another scatter and retargeted by hand to this one is found by its link, not
its System input, so Off on this scatter does not see it; and a scatter in a collection linked from a library file
cannot take wind (its wind object cannot be linked there); follow-ups.

Make Editable
-------------

``angelo.scatter_realize`` (``scatter_realize``) turns a system's instances into objects placed by hand. It plans
everything first and refuses before any change; then it makes the objects, checks them, and only then hides the
system.

* **What it copies**: the instances the system places with its own viewport-only inputs set aside (Proxy off, every
  instance shown, viewport culling as render culling; the layers renders keep whole read from a second, unculled
  pass: ``scatter_realize_read``), without wind. That is the render's placement whenever nothing
  that places the instances can evaluate differently in a render, which it checks on the system itself (every
  modifier in its stack), the
  surface, every object the system's group reads besides its assets, and every object or collection their modifiers
  and Geometry Nodes read in turn, through the whole chain (``scatter_realize_checks``): it refuses a modifier
  on in only the viewport or only renders, a modifier setting whose render twin differs (every RNA pair named
  ``render_X``/``X`` or ``viewport_X``/``X``, so Subdivision's levels, Ocean's resolution), Geometry Nodes reading Is
  Viewport (the system's own group only where it was built), and the scene's Simplify subdivision when a
  subdivision is involved. A test render engine counts the same instances in a real render's depsgraph.
* **What each object is**: a linked duplicate of its asset, as Alt+D makes: it shares the asset's mesh and materials
  and keeps its modifiers, object-linked materials, drivers and keys, except what moves the object, which an
  instance ignores: its parent, constraints, delta transforms, transform drivers and transform keys (an action that
  keys transforms besides other channels is copied once per asset without them). It refuses an asset a copy cannot
  reproduce: one instancing its children on vertices or faces, one whose modifiers read another object, a collection
  or world coordinates, or whose Geometry Nodes read the object itself or another object relative to it, one with a
  driver using **Use Self** (its expression can read where the object is, which differs per copy), and one whose
  NLA moves it.
* **Where**: each instance's matrix is composed through every level of instancing from the system's evaluated
  geometry (``instance_transform`` at each level). When the system's own uneven scale would skew an object (which a
  Blender object cannot hold), the objects hang under one new empty (``<system> Holder``) that carries the system's matrix, so each keeps
  a plain transform; a transform skewed even within the system is refused.
* **Checks**: after Blender evaluated them, every object must sit where its instance was and one object per asset
  must have its asset's evaluated bounds (read from vertices: ``bound_box`` can hold a Subdivision cage's bounds);
  on any mismatch or error everything it made is removed and nothing else changed.
* **Bookkeeping**: the objects go into a new ``<system> Objects`` collection beside the system, with one child
  collection per layer, and each records where it came from in custom properties: ``angelo_scatter_system`` and
  ``angelo_scatter_asset`` (rename-stable links), ``angelo_scatter_layer``, ``angelo_scatter_seed`` (the system's
  seed) and ``angelo_scatter_index`` (the instance's index in the system). The system and its wind stay in the file,
  hidden with their modifiers off so nothing is evaluated twice. On the system, ``angelo_scatter_realized`` links
  the collection, the layer collections, the empty and the actions it made and records what was hidden and switched
  off, and ``angelo_scatter_made`` links each object it made (ID links: a rename keeps one, a deletion clears it).
* **Bring Back Scatter** (``restore``): deletes exactly the objects linked in ``angelo_scatter_made`` that still
  come from the system, renamed or moved ones included, and the actions Make Editable made once unused, then gives
  the system and its wind back what they were. Its collections and holder empty stay, with anything else the
  person put in them, and the result names them (see below). A
  duplicate the person made of one of the objects (Shift+D copies its custom properties, not the system's link to
  it) stays. A conversion that fails removes everything it made at once, collections included. Each
  modifier's switches go back
  to that modifier by
  ``Modifier.persistent_uid``, so a renamed modifier gets its own back and a different one given its old name is
  left alone. One Undo does the same. Limit: Blender gives a new modifier the identity of a deleted one of the
  same name, so a modifier deleted and added again while the scatter is editable gets the old one's switches.
* **Visibility**: the objects go where what draws the scatter now is (its wind when the wind's System input reads it,
else the system) and take its viewport and render switches, its drawing modifier's, the scatter modifier's that
makes the instances (off in the viewport, it gives the wind nothing to draw there), and the view layer's eye, so a
scatter, or its wind, kept out of renders makes
  objects kept out of renders.
* **A wind deleted meanwhile**: when no wind draws the system by Bring Back (the one recorded was deleted, or its
System input cleared), the system shows as it did before the wind (``scatter_wind.drawing`` reads the live
binding), so the scatter is drawn again rather than left hidden. Choosing wind again for a system shown that way
hides it once the wind draws it, keeping the visibility Off gives back. Wind draws the scatter only where the wind
object is, so Bring Back, Make Editable and a wind change each refuse first, with where it differs, while the wind
is not in the same scenes and view layers as the system (another scene, or a collection a view layer excludes:
``scatter_wind.misplaced``). Bring Back also refuses, before anything is deleted, an arrangement it cannot
restore exactly, naming what to undo or move back (``scatter_restore._arrangement``): a collection holding the system
or its wind linked in more than one place; the system and its wind not shown through the same collections in every
scene, view layer and mode (viewport, render), judged by Blender's own rules (``scatter_wind.presence``: an excluded
collection keeps only its own objects out, a collection disabled in a mode and a view layer's closed eye restrict
everything below them, an object counts where any occurrence does);
and another wind object swaying the system (a duplicate retargeted to it, or one left while its own wind was deleted).
Make Editable refuses the same arrangements first, while the scatter is still in place. Bring Back deletes the
objects Make Editable made and its unused actions, never its collections or holder empty: those stay, with only
what the person put in them, named in the result by kind ("the collections ...", "the empty ...", so
a shared name is never ambiguous): those that hold nothing as safe to delete if unused, those that still hold
something (the person's own work) as staying with it, never offered for deletion, since a file can reference a collection or object without a counted user (a
driver's path, a modifier's or physics setting's pointer such as a fluid domain's flow collection, a script) and no
check can show that deleting one breaks nothing. Limits: a Geometry Nodes
modifier added after the scatter's own that depends on how many instances arrive is not detected by Make Editable,
which reads layers renders keep whole and the others in two passes, so such a modifier sees two partial sets rather
than the render's one; and a group whose interface was edited to hold another socket under an input's name: Make
Editable refuses one of a different type, but a socket of the same type under that name passes its checks and is
the one it sets (so its copies can differ from the render), and the stale-culling notice can read it and so warn, or
stay silent, wrongly. The eye is taken in the view layer Make Editable runs in; a wind duplicated from another scatter
and left swaying that one is not this scatter's and is untouched; Off removes only the scatter's own wind.

It refuses a system already made editable, an object that is not a system, a system an earlier Angelo built (no
version on its group: rebuild it first; ``scatter_system.outdated``, the same decision the card and Rebuild use), a
system whose group is neither that nor today's (a draft's or a newer Angelo's: scatter again), a system whose group
was edited (any input it reads renamed, deleted or retyped, checked before any is read; an input reading an
attribute is read as a plain value and put back whole), a group without the per-layer render flags while render
culling can be on (a draft's: it cannot say which layers renders keep whole), a system that places nothing, an instance
that is not an object (or a level holding other geometry) and an instance whose layer is not marked.

There is no cap. Above 10,000 objects (``scatter_spec.ASK_ABOVE``) it asks first, with what they will cost, before any
change: the operator refuses with the count, the estimated seconds and memory to make them and the seconds each frame
change then takes (``scatter_spec.estimate``, measured on the build VM: see `Make Editable cost`_), and runs when
called again with ``confirm_large``; the card shows the same estimate and a **Make <count> Objects** button whose
confirmation covers only the count it showed (more objects by then, from another window's change, ask again).
Refusals a card shows are in the interface language (``scatter_spec.refusal`` keeps each one's template); the agent
reads the English.

Objects stay the result because a person edits them with Blender's own tools: select one instance and move, rotate,
scale or delete it with the usual keys and gizmo, seeing the asset while doing so, and Undo it. Points with an
instance per point were measured as the alternative and give none of that per instance without custom tools.

A system made before 2.2.0 keeps its own node group, so a layer of several assets there still places every one of
them at each point. Its card says so and offers **Rebuild Scatter** (`The system`_); wind follows what it places
until then, and Make Editable refuses it, so the defect is never frozen into objects.

Make Editable cost
------------------

Measured on the build VM (56 cores, background, two assets, ``scatter_spec`` keeps the larger run's rates for the
estimate the operator and card show above 10,000 objects):

.. list-table::
   :header-rows: 1

   * - objects
     - Make Editable
     - memory
     - next frame change
     - Bring Back
   * - 939
     - 0.09 s
     - +25 MB
     - 0.03 s
     - 0.13 s
   * - 9,851
     - 1.06 s
     - +287 MB
     - 0.47 s
     - 0.77 s
   * - 94,161
     - 15.0 s
     - +2.7 GB
     - 5.5 s
     - 94 s

Copies are made asset by asset in the order of their names before any is set up or linked: Blender keeps the file's
objects sorted by name and places a new one by walking back from the last, so copies made in another order cost a
walk past every later-named object (42.7 s for the 94,161 before). Bring Back removes everything in one
``bpy.data.batch_remove`` (one by one took 16 s for 10,000); at the largest size Blender's deletion of objects that
were in a scene still grows faster than their count (objects never linked delete 80,000 in 0.2 s), so Undo, which
restores the saved state, is the quick way back right after a large Make Editable.

Wind cost, measured the same way at 94,086 instances, alternating no wind and wind in four blocks of 48 frames:
0.008 ms a frame change without wind (p90 0.011) and 0.945 ms with it (p10 0.914, p90 1.14, max 1.40); the wind never
runs the placement again.

The card
--------

``scatter_card`` (``card_host``), centred over the 3D view, on the mesh that was active when it opened:

* **Selected objects**: everything else selected, as one layer at a chosen density (0.1, 0.5, 1 or 4 per square
  metre) and the defaults otherwise (``scatter_ui.selection_layers``).
* **Biome**: one of the presets, named and described in the interface language (``scatter_text``: a host test fails
  when a preset or a layer has no translatable label). Each layer shows the objects it will scatter and two buttons:
  **Use Selection** (the selected objects other than the surface) and **Find in Library** (up to four models for the
  layer's own words, the preset's queries; a notice when the Library has none, and the person picks their own
  instead; nothing is ever substituted). **Add** downloads a model and imports it through the Library's own import
  (one Undo step, provenance and credits kept), then hides its collection in the viewport (the view layer's eye, so
  Geometry Nodes still reads it) and in renders, so only its scattered copies show.
* **Scatter** is enabled once every layer has objects. It runs the operator's own path (``scatter_ui.apply_request``)
  and pushes one Undo step; the card then moves to the corner with the instances per layer and names any layer that
  placed nothing. A refusal stays on the card, in the operator's words.

With a scatter system (or its wind object) active, the same + menu row opens the card on that system
(``scatter_card_system``), with its instances and layers:

* **Wind**: Off, Gentle, Moderate or Strong (3, 7 and 14 degrees; Off removes the wind). With wind on: the direction as
  a compass of eight arrows seen from above in three rows (wide enough to tell apart at any card width), Slow, Medium
  or Fast gusts (0.2, 0.4 and 0.9 a second), and a switch per layer for whether it sways; a wind whose layers changed
  says so instead. Each change runs ``scatter_wind.apply`` at once and is one Undo step.
* **Paint**: closes the card and starts the brush on the system in that 3D view (`Paint`_); when the system can't be painted, the reason shows and the button is off.
* **Make Editable**: what it makes, and the button; the count is the render set's (``scatter_realize.count``, so a
  system drawn as Proxy points still counts its instances). Above 10,000 the button first shows the estimate (time,
  memory, frame change) and a **Make <count> Objects** button that makes them. It is one Undo step; the card then
  moves to the corner with the objects per layer. A system already made editable names its collection (its current
  name) and offers **Bring Back Scatter** (the system is hidden then: make it active in the Outliner, then choose
  :menuselection:`+ --> Create --> Scatter` in the chat bar).
* **Rebuild Scatter**: on a system an earlier Angelo built, a notice says what that builder got wrong and the button
  rebuilds it with today's builder, keeping its inputs (one Undo step), in place of Make Editable.

The card is bound to what it was opened on: the window it was invoked in (it shows there, through ``target_area``)
and the system's ``session_uid``, which a rename keeps and another object taking the name does not have. Each read
and edit resolves both again and runs in that window's scene and view layer, with its Undo step pushed there. A
refusal shows in the interface language.

The agent's operation (``scatter_ops``) is declared for the shared typed-operation pattern: target the surface
(``MESH``, Object mode), parameters as above, ``creates`` one object and ``new_ids`` one node group, nothing existing
mutated, levers ``density_scale``, ``cull_distance`` and ``proxy``. Its checks: the surface unchanged, one new system,
every layer placed something (or which layer to loosen), no two instances closer than the sum of their radii.

``scatter_wind`` targets a system or its wind: the wind parameters above, ``creates`` the wind object and
``new_ids`` its mesh and group, mutates object (a removed wind), modifiers, visibility and properties, lever
``strength``; its checks: a wind object (none after strength 0), no keyframes, the system's placement unchanged,
every instance shown. ``scatter_realize`` targets a system or its wind with ``restore`` (Bring Back Scatter),
``creates`` objects and ``new_ids`` collections and actions, mutates object, collections, visibility, modifiers and
properties; its checks: one object per rendered instance and the system hidden, or after ``restore`` none left and
the system shown. A check never passes on a snapshot without what it reads. Both are registered declarations the
shared runner dispatches once it lands, as the ``scatter`` operation is.

Validation
----------

``test_native_scatter_spec``: every rule's factor in closed form and their product, layer defaults and refusals,
collision radius (a tilted post's reach bounding every rotation within its tilt; alignment by the steepest slope),
every weight drawable, two layers' streams never coinciding, caps,
biome round trip, no scene handle in a file, schema and size limits, and the presets.

``test_native_scatter_ops``: the declaration is plain data, its schema valid with defaults that validate, every
parameter an operator property with the same default, revision 4's fields, the presets fit the schema, and the checks
and receipt on snapshots.

``test_blender_scatter`` (background): on a terrain whose slope and height are known in closed form, every instance
holds its rule (slope, height, relative height, mask and its inverse, keep away, near); spacing across layers; the
same seed gives the same instances and another seed others; Density Scale halves a layer; Viewport Display and Proxy;
camera culling keeps every instance a corner of which Blender's own projection puts in the frame and culls others,
the cull distance, render culling leaves the viewport and no camera
culls nothing; the surface and assets unchanged; one asset per point by weight; seeds differing only in their
highest bit or by one at the top of the range placing apart; culling unchanged by moving the system; footprints in
the asset's own space and about its origin, culling reach independent of spacing; a 2.1 group (no version) found
outdated and rebuilt by Rebuild Scatter with its inputs kept; ``angelo.scatter``'s one object and one group and its
refusals; and every preset with stand-in objects.

``test_blender_scatter_rebuild`` (background): Rebuild Scatter on groups Angelo 2.1's own builder made (kept as the
test fixture ``scatter_nodes_2_1``): every input kept (a camera, the largest Seed), assets and rule objects followed by
reference through a rename with another object taking the old name and a rename leaving it free, and refused with
nothing changed for a current and a newer group, a deleted rule object, a socket changed to another kind and two
renamed assets; Seeds 5840 and 75987, layer seeds 132101 and 154354 and the top two Seeds placing apart; culling a
box the review measured (corner in view kept, wholly outside culled) with the system scaled and the camera scaled;
every tilted post's corners within its collision radius; posts aligned to ridges and valleys crossing when spaced by
their footprint alone and never when spaced by their lean; an Empty's collection and nested Geometry Nodes instances
in the bounds; two assets that swapped names keeping their weights 9 to 1; a loop, a doubled, removed or retyped
socket, an unknown version and an undrawable saved weight refused; a failure while building and after the swap
leaving the group, every input and the node groups as they were; equal weights of 1e-50 drawing half each; and
culling to cameras of every kind (landscape, portrait with AUTO fit, lens shift, orthographic with a 1 mm clip start,
a scaled camera, a system sheared by a rotated child of a non-uniformly scaled parent) keeping every instance a corner
of which Blender's own ``world_to_camera_view`` puts in the frame.

``test_native_scatter_card``: every preset and layer has a label; the card's layouts for a selection and a biome
(controls per layer, Scatter waiting for every layer), Library results, a new biome starting empty, the result, the
request, and layouts that fit at several region sizes and scales. On a system: strengths, then a three-row compass
(arrows wide enough at narrow widths, each pointing where its degrees say, mirrored rows for right-to-left
languages), speed and a switch per layer, a large scatter asking with its estimate on the first click, a refusal from
the shared checks turning Make Editable off, Rebuild Scatter with its reason on an outdated system, Bring Back
Scatter once editable, a wind whose layers changed, each action's values, the editable result, refusals (nested
reasons too) from their templates and the card held to its window.

``test_blender_scatter_wind`` (background), on a rolling field and on a moved, turned, squashed hill whose assets are
parented, delta-moved, keyed and carry an object material and a modifier: a layer of several assets places one per
point by weight; the instances read from the geometry match the depsgraph's; wind shows every instance while the
system is hidden, with no keyframe, swaying layers move between frames and a still one does not, every ground point
is kept, each lean is within its bounds across and toward the wind, the seed decides the pose (the two largest seeds
differ), only the wind group reads the time, Cycles renders the motion and one frame twice alike (skipped, and said
so, on a build without Cycles), strength 0 removes it and gives back the visibility the system had, a duplicated wind
never takes over and a cleared System input is mended, a renamed layer keeps its sway and changed layers are refused
before any change, a call changes only what it sets, and its refusals; Make Editable plans the same count a real
render's depsgraph holds (a test render engine), makes one object per instance (render culling kept, Proxy and
Viewport Display restored) in its instance's place, sharing the mesh and keeping materials, modifiers, a geometry
driver and non-transform keys while dropping a constraint and transform keys, in a collection per layer with its
source recorded, hides and switches off the system and its wind, lets one object be moved or deleted alone, asks
above the size threshold and makes them when confirmed, refuses twice, a non-system and wind afterwards, a
render-only surface modifier, one reached through the chain (a Boolean cutter's), unmarked layers, an asset instancing
its children, an asset whose driver reads its own place and a renamed input, all making nothing and leaving the
system's visibility, puts the objects under every collection the system is in, holds a skewing system scale through a
parent, and Bring Back Scatter removes what it made (a renamed object included) while keeping a duplicate and a
collection the person made, and shows the scatter and its wind again.

``test_blender_scatter_wind_card`` (GUI, Director Mode): the + menu row on a system opens its card; Moderate wind,
a direction, Fast and a still layer by clicks; the view sways between frames; EEVEE and Cycles render the same
frame's silhouette (on a build with both); Make Editable makes the objects; one Undo brings the system back.
Screenshots at each step.

``test_blender_scatter_card`` (GUI, Director Mode, a Library mirror served by the suite): the + menu row opens the
card on the active mesh; Meadow's layers filled by Use Selection and two Library models found and added (hidden in
the viewport and renders); Scatter places every layer on the unchanged surface; the 3D view shows the instances; one
Undo removes the system and keeps the imports; the + menu row on a system whose group Angelo 2.1 built offers
Rebuild Scatter, its button rebuilds it, and one Ctrl+Z gives the 2.1 group back with its inputs. Screenshots at each
step.

``test_blender_scatter_rebuild_undo`` (background, Undo history started by an explicit push): Rebuild Scatter invoked
with Undo on the active object, as Blender's interface invokes an operator (a button, a key, F3 search with Developer
Extras; it has no menu entry), and from an approved agent script is one Undo step each: one Undo brings the 2.1 group
back with its inputs and a second takes the system away. A suite never stands in for the person with a bare
``bpy.ops.angelo.scatter_rebuild()`` call: Blender pushes no Undo step for an operator a script calls
(``WM_operator_call_py``), so the next Undo would go past it.

Foliage Studio
--------------

Foliage Studio (``foliage_spec``, ``foliage_points``, ``foliage_system``, ``foliage_stroke``, ``foliage_brush``,
``foliage_brush_draw``, ``foliage_props``, ``foliage_ops``, ``foliage_ui``, ``foliage_library``,
``foliage_gen_spec``, ``foliage_gen_build``, ``foliage_gen_ops``, ``foliage_program``) layers a multi-species palette,
a 6-mode viewport brush, and a Photo-to-Foliage asset pipeline directly onto Scatter's native point cloud and Geometry
Nodes group:

* **Palette & sync**: species metadata lives on the Scatter system object as JSON (``angelo_foliage_palette``) with
  atomic rebuilds that preserve painted instances and wind settings.
* **Headless & agent contract**: ``angelo.foliage_stroke`` runs Paint, Erase (with target density), Single, Fill, and
  Reapply programmatically and writes a JSON receipt to ``system["angelo_foliage_stroke"]``; typed v3.0.0 actions
  ``foliage_studio`` and ``foliage_generate`` expose every workflow without raw scripts.
* **Confined library & safe billing**: saved plant ``.blend`` assets and thumbnails live strictly under
  ``studio_state.library_directory() / "foliage_library"`` (honoring ``ANGELO_LIBRARY_DIR`` and ``owned_paths``).
  Programmatic calls default to free Local Cutout and never run paid AI providers while an agent script is running.
* **Verification**: ``test_native_foliage.py`` (host math, cutout, flood-fill, botanicals, schema) and
  ``test_blender_foliage.py`` (real Angelo background verification of all 6 modes, strokes, library, LODs, cutout
  materials, typed actions, and Undo/Redo).

TreeGen Native Botany (v4.0.0)
------------------------------

Foliage Studio's **Botany** tab (``studios/treegen/`` backed by the vendored MIT ``extern/treegen`` C++ core and
``intern/angelo_treegen`` fused shared library ``bf_intern_angelo_treegen``) grows 2,137 procedural species
(trees, shrubs, flowers, ferns, crops, grasses, fungi, water plants and rocks — matching ProcThreeTree v2.25.0),
9 ground turf & soil presets, and tiling Phillips/Tessendorf ocean water PBR directly inside Angelo with zero external assets:

* **Fused C++ Blender adapter**: compacts unused ``closeup`` vertices, swizzles ``+Y`` up to ``+Z`` up, preserves
  OpenGL ``+Y`` tangent normals and bottom-up UV/image rows, preserves HDR linear vertex tints in ``FLOAT_COLOR`` ``Col``,
  synthesizes ``wind_mask`` and 4-channel hierarchical ``wind_rgba`` attributes, maps 3-part broken/pollarded cut-wood
  rings to dedicated material slots, and finishes Level-0 PBR maps (delighted albedo, unit normals, glTF-ordered ORM +
  height, and leaf/soil/water ``scatter``) in one multi-threaded pass.
* **Fast geometry-only texture reuse**: non-destructive ``EDIT_PLANT`` operations hash material-affecting recipe keys
  and skip texture repainting (``resolution=0``) when only tree geometry changes.
* **Parametric LODs & textured impostors**: generates parametric ``LOD1``/``LOD2`` sharing ``LOD0`` materials plus
  texture- and alpha-cutout-aware octahedral impostor baking (``game_lod_hulls_ops``), 1-click Palette/Library handoff,
  ``.treegen`` recipe import, and native species in ``terrain_biome_scatter``.
* **Typed action & tests**: ``treegen_studio`` (``CATALOG``, ``GROW_PLANT``, ``EDIT_PLANT``, ``BAKE_LODS``,
  ``GROW_GROUND``, ``GENERATE_WATER``, ``IMPORT_TREEGEN``), verified by ``test_native_v400_treegen.py`` and
  ``test_blender_v400_treegen.py``.
