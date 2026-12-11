.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Flesh
=====

Pose-driven flesh for any mesh an armature poses: compressed flesh at a bending joint (knee, elbow, hip) swells beside
the crease while stretched skin over the joint tightens, and objects the person picks (a chair, a hand, another body)
press into it, with a dip around the contact and the pushed-aside flesh bulging out. It runs every frame from the pose
alone: deterministic, no simulation, no bake, nothing kept between frames. Built natively and free in Angelo 2.3.0,
from public ideas (volume preservation, contact projection); paid add-ons offer this for Blender.

One click: chat bar :menuselection:`+ --> Rig --> Flesh` (F3: **Set Up Flesh**). It sets flesh up on the selected meshes
an armature deforms, makes every other selected object with a surface a collider of the active one, and opens a small
card in the 3D view's corner. In Pose Mode (when Lock Object Modes keeps only the posing rig selected), it resolves an
unambiguous editable mesh with a viewport-enabled Armature modifier pointing at the active rig, or pops up a chooser
when several qualify (preserving any selected colliders by object identity). Every setting is on the **Flesh** modifier
in the Properties editor (Add Modifier > Deform > Flesh).

The Flesh modifier
------------------

``FleshModifier`` (type ``FLESH``, number 121, kept clear of upstream's sequential numbers like Tension's 120), a
deform-only modifier in ``source/blender/modifiers/intern/MOD_flesh.cc``. Blender places a new one right after the last
deform-only modifier (Armature, Corrective Smooth, Lattice, ...; the rule Tension uses), so a Subdivision Surface after
it smooths the result and Flesh runs on the cage.

Every distance is a multiple of the body's **thickness** at the point: the distance through the body along the
inward normal at rest, read from the ``flesh_thickness`` point attribute. ``angelo.flesh_measure`` (the panel's
**Measure Body**, run by the setup) writes it once: one ray per vertex, a ray that never meets the far side takes the
body's median, every value kept within 0.05 to 4 times the median and smoothed. So a finger and a thigh, a 2 m
character and a 20 cm one, behave alike with the same settings, and no setting depends on a model's size or units.
Without the attribute (Flesh added from the Add Modifier menu, a script or a typed agent edit) the modifier measures
the rest shape itself the same way on every evaluation, and its panel offers **Measure Body** to store it once and
save that work: Flesh works however it was added. The panel keeps offering it once measured: after the rest shape
changes the stored thickness is stale until measured again.

What the modifier reads, and what it refuses to read:

* Every input and rest position finite before anything is sorted, smoothed or searched: a non-finite input leaves
  the mesh as it came, a non-finite rest shape stops Flesh with an error.
* The thickness only as Flesh stores it (a float per point), finite, positive and at most four times the median of
  the usable values and the size of the skin (the diagonal of the bounds of the vertices with an edge, in double:
  a far loose vertex widens nothing); another type under that name measures again, and a point whose value is
  unusable gets none and does not move, in contact too. No position Flesh writes is ever not finite: such a vertex
  keeps its input. A collider whose world transform has no inverse (scaled to zero, or axes nearly coplanar, judged in
  double on the matrix itself before it is composed into the body's space) or whose transforms, inverse or bounds
  are not finite presses nowhere. Each collider's transform into the body's space is composed in double with the
  body's own inverse basis, computed there from the body's transform (a body scaled by 2^-60 is a valid basis whose
  cached float inverse underflows to a nudged fallback), applied to the difference of the two origins taken first in
  world space, so contact is the same at any body scale and place; a query point or ray out of float range in a collider's space is never taken as
  clear, and a ray whose direction is not a unit vector after division (a subnormal length) is not cast. Measuring
  works in double where distances between far points could overflow a float, and casts no ray from a point out of
  range.
* ``rest_position`` only as Blender's Rest Position stores it (a float vector per point).
* The rest shape: Blender's ``rest_position`` when the input carries one, else the mesh before any modifier when its
  vertices are the input's (the same count joined by the same edges). A modifier before Flesh that adds, removes or
  reorders vertices (Geometry Nodes' Sort Elements keeps the count, not the order) stops it with an error naming the
  fix (move Flesh above it, or turn on Add Rest Position). Applying Flesh reads the cage before any modifier, never the
  object's data, which can already be the subdivided result.
* The vertex group as Blender's modifiers read one: none named, or a name the mesh lacks, is the whole body; a named
  group with no weights at all is none of it (all of it, inverted).

======================  =========  ===================================================================================
Setting                 Default    Meaning
======================  =========  ===================================================================================
``strength``            1.0        Scales everything Flesh adds of its own: joint swelling and tightening, the dip
                                   and bulge around contacts. 0 leaves only the colliders keeping the flesh out.
``joint_bulge``         1.0        Swelling of compressed flesh at joints, on top of ``strength``.
``joint_tighten``       0.3        Pull-in of stretched skin over joints.
``use_crease_contact``  on         A folding crease's two sides meet flat instead of crossing.
``smooth_iterations``   set up     Passes evening out the strain (the setup sizes it to the body, at most 6).
``collection``          (setup)    The colliders: objects that press into the flesh.
``collider_influence``  1.0        Scales the dip and the bulge ring around contacts, on top of ``strength``. 0
                                   only keeps the flesh out of the colliders.
``contact_bulge``       1.0        Share of the pushed-aside flesh that rises around a contact. At 1 the volume stays about the same.
``bulge_radius``        0.6        How far the bulge spreads, in multiples of the body's radius there.
``softness``            0.3        How far around a contact the surface dips with it (share of the bulge radius).
``vertex_group``        (none)     Where the flesh is soft (1) or firm (0); no group named is soft everywhere,
                                   a named group with no weights firm everywhere (soft, inverted).
======================  =========  ===================================================================================

Joints
------

Each vertex's strain against rest is measured as the Tension modifier measures it (``sum(lengths) / sum(rest
lengths) - 1`` over its edges; the rest is Blender's ``rest_position`` when the input carries it, else the original
mesh), then smoothed. With r half the thickness:

* a compressed vertex (compression c, at most 0.5) swells along its normal by ``strength * joint_bulge * 4 * r * c``;
* a stretched one (stretch s) tightens by ``strength * joint_tighten * r * (1 - 1 / sqrt(1 + s))``;
* the push is at most the radius, smoothed over three passes, then limited, outward (swelling) and inward
  (tightening) alike, by the size of the move, only where a fold actually happens:

  * **the other side**: the nearest face of those touching compressed flesh, or flesh pulled in visibly, that either
    the pose brought nearer than 0.4 times its distance at rest (a fold's other wall, whichever way it faces) or that
    lies ahead of the move and turns more than a right angle from the point (a fold's other wall near its bottom,
    which was a neighbour at rest too; for a point pulled in, a thin part's far side). A face of the point's own
    surface stays within a right angle of it. Faces, not points, must not cross: every point of the vertex's faces
    lies within its longest edge of it, so the gap between those faces and the other side is at least the vertex's
    distance less that edge, and the move stops at half of it. The search reaches twice the move plus that edge. So
    the two sides of a crease meet flat (the squash) while the flesh beside it keeps swelling. Most faces a search
    meets are the vertex's own surface; the rest distance is at most the nearest rest corner's, so that bound rejects
    them before the exact test (the same result, a third of the time at the visible defaults). Searching only ahead
    of the move (a sphere swept along it) was as fast as the first candidate but let the other side, closing in
    beside the path, cross: 4% to 30% more crossing pairs than skinning alone. Two more kinds of face are the
    other side too (2026-11-26, after root-causing the last crossings on held-out bodies): one nearly straight
    ahead of the move (within 45 degrees of it), whichever way it faces, a layer in the way (a garment over the skin,
    a pleat folded over itself); and one nearer than a quarter of the vertex's longest edge, which already touches
    it (a pleat pinched in the model itself: any difference in the two sides' moves crosses them, while a face of
    the vertex's own surface lies about an edge away). A body of several connected pieces (clothes, armour; the
    ``flesh_piece`` attribute the setup stores beside the thickness, or the edges' pieces when it was never measured)
    searches every face, not only those touching compressed flesh, as a garment over moving flesh is not compressed
    itself;
  * **curvature**: never further than half the surface's radius of curvature on the side it moves toward
    (``e^2 / (4 h)``: e the mean edge, h how far the neighbours' mean sits ahead of the vertex along the move), where
    offsetting along normals folds a surface over itself;
  * **no kinks**: a point limited beside unlimited ones would leave a step that crosses instead, so a limit holds
    within 0.05 of the thickness around the limited point and then rises at most one per unit of distance (a 45
    degree ramp), spreading through the moving points it holds down. Distances, never counts of edges, so the result
    is the same at any density;
  * moves under a thousandth of the thickness are not limited (too small to see).

Why these numbers ("make it visible", 2026-11-26). The first release candidate swelled by the cylinder's volume rule,
``r * (1 / sqrt(1 - c) - 1)``, faded the swelling out at the fold's own line, and spread each limit a quarter of the
thickness before it eased at one in four. The limits then held the swelling down everywhere near a joint, not only at
the fold: on fresh held-out bodies the largest joint move was 2% to 4% of the limb's thickness, invisible at any shot
distance, and raising the swelling alone changed nothing. With the limits local and no fade at the fold, measured at
a deep bend (frame 13 of the suites' animation; the knee and elbow regions; joints alone), largest move over the
local thickness and crossing face pairs against skinning alone:

=====================================  =============  =============  ==================
Body (vertices)                        Knee           Elbow          Crossing pairs
=====================================  =============  =============  ==================
Bundled stylized female (50,002)       0.16           0.13           489 / 489
Bundled stylized male (50,002)         0.21           0.20           514 / 518
MakeHuman base, CC0 (53,514)           0.18           0.10           137 / 137
OpenGameArt humanoid, CC0 (11,258)     0.17           0.16           126 / 126
Quaternius peasant, clothed (6,667)    (no knee)      0.11           771 / 771
=====================================  =============  =============  ==================

Held out (the constants frozen first): the OpenGameArt Girush body, never loaded before, 83 against 83 (knee 0.17,
elbow 0.11; 91 before the touch rule); the Quaternius RPG characters and Animated Human, used in an earlier round
only: Cleric 44/44, Monk 115/115, Rogue 76/78, Ranger 72/70, Warrior (plates over the body) 319/319, Wizard (robe)
460/458, Animated Human 1/1. Contact adds crossings on some of them (Girush +26, Warrior +37, Wizard +38) that are
already there with Strength 0: a deep press moves the pressed flesh onto the collider in one direction, which folds
where the press wraps past the limb's side or pinches two layers together.

The limits still hold where a fold is: MakeHuman's forearm reaches its upper arm, so its elbow stops there. The
clothed game character (separate garment pieces, few vertices, rigged once and reused so every arm shares one
skinning) crossed 87 pairs more than skinning before the layer, touch and pieces rules (2026-11-26), none since. Tried
and dropped: no plateau at all (crossings +3% on the stylized female), a ramp of two per unit (+7% on MakeHuman), a
gentler ramp or a plateau of a whole edge (fold-free on the low-poly bodies, but 20% to 60% of the elbow squash gone,
on the recommended cage most), and a search tree of every face on every body (16 ms a frame more at 200,000 points;
the pieces rule does it only where a body has pieces).

Contact
-------

The colliders are the objects (meshes, curves, text, surfaces, metaballs) of the modifier's collection, recursively,
with their evaluated geometry (an object in Edit Mode through its edit-mesh wrapper) and current transforms, read
from the collection's own lists (no lazy cache that two bodies evaluating at once could race on). The body itself is
skipped, and the dependency graph links each member, never the collection as a whole, so a collection that holds the
body is no cycle; it also links the hierarchy of each collection it lists (the modifier's and its children, as light
linking does), so a collider unlinked from one re-evaluates the body at the next update, although the rebuilt graph
no longer holds that collider's edge. Only objects in the scene being evaluated press: a collider deleted from the scene stays in the
collection (the collection is one of its users, so Delete only unlinks it from the scene) but stops pressing, and
Undo of the Delete brings it back; an object of another scene never presses. The setup gives each body a collection of
its own, ``<body> Colliders``, linked to no scene, so the objects stay where they are; the modifier holds it (an ID
user), so it survives saving.

1. A vertex inside a collider, judged by that collider's own nearest surface (never another collider's nearer one: a
   seat and a hand overlapping), is a contact vertex, with its depth (the deepest, when inside several) times its
   weight. A closed collider (every edge between two faces) is a volume: inside its bounds by the side of its
   nearest surface. An open one (a floor plane, a sheet) is a surface, however it is turned: a point is behind it
   only straight beneath its nearest point (not beside its edge) and no deeper than half the local thickness (the
   bounds test grows by that much, as a flat collider has no depth of its own). A point exactly that deep is behind
   it, for admitting the contact and for clearing it alike.
2. Contact vertices joined by edges are a patch. Each patch's displaced volume is the sum of depth times vertex area;
   around it, within ``bulge_radius`` times the radius there, the surface rises by
   ``contact_bulge * volume * (1 - x^2)^2 / N`` (x the distance to the patch over that radius, N the ring's integral,
   so the ring holds ``contact_bulge`` times the volume), less a dip of the patch's mean depth fading over
   ``softness`` of the radius, weighted by how much the vertex faces the patch; ``strength`` times
   ``collider_influence`` scales both. The ring then follows the joints' fold rule (the other side, half the gap,
   one easing pass), so a bulge beside a seat meets the other thigh flat instead of passing into it.
3. Every contact or raised vertex inside a collider then rests on its surface, just outside it, so flesh spreads
   along a chair instead of entering it, and none is left inside (but see 4). A contact vertex leaves along its
   patch's mean inward normal (patches are per collider), the same direction for the whole patch: a parallel
   projection keeps the pressed flesh in its own layout however deep the press, whereas the nearest surface of a
   deep press can be any side (measured on a held-out character with a hand-sized collider pressed into a thigh:
   nearest-surface projection moved contact vertices sideways by up to 10% of the body's height and added 253
   crossing face pairs; the patch direction, 17). A raised vertex that rose into a collider goes back down along its
   own normal. Where no way out lies within twice the thickness, or the way out still ends inside a collider (into a
   second one), the nearest surface. (Tried and dropped: a patch wrapped around a limb leaving point by point along
   its own normals; contact crossings rose from 721 to 15,707 on a held-out body.)
4. The way out obeys the joints' fold rule too (``use_crease_contact``): a pressed vertex stops before it would pass
   through another part of the body in its way, a garment layer of the same mesh over the skin (a robe's hem on a
   seat) or the far side of a limb pressed deeper than it is thick, and stays inside the collider there, as skinning
   had it. For the push, the vertex's own surface (its first two rings, which a press flattens against the collider)
   is not the other side unless it touches or the pose brought it together; a face turned against the vertex counts
   only in the push's path (within two edges of its line); a face the vertex moves away from, and that does not come
   nearer itself, is no limit (the gap only opens: the body's own hand resting above a pressed thigh held a pressed
   vertex inside the collider); a face that does not come nearer (held still, or carried away by its own push, which
   may itself be held back) may be closed on up to the whole gap less an edge, since only the vertex closes it, and
   one that comes nearer leaves it half. A touching face of the vertex's own two rings in its tangent plane is no
   pleat unless the push meets it, judged continuously over the step with every corner and the vertex moving
   (``BLI_math_moving_triangle.hh``: the coplanarity cubic's roots, isolated by subdivision (below), then on the face's
   plane and inside the face at that time, so a face collapsing to a line is no meeting; each crossing is refined to
   adjacent doubles, however near an end of the step; a point moving in the face's own plane (the cubic negligible
   and the point on the face's plane relative to the face's own size, so a small face with the point a fraction of
   its width above it is not coplanar) is decided between the roots of the edge and orientation quadratics of all
   three axis projections, so a turning plane edge-on in one projection at the meeting is still met; exact for any
   corner motion, in double and scale-free; the function's sign is read from the positions at each time, in the
   frame relative to the face's first corner (a displacement common to all four cancels exactly); roots are isolated
   by Bernstein subdivision, each interval's control coefficients from the function and its slope at the interval's
   own ends, so roots packed far closer than the step are resolved, an identically zero function ends at once, and
   about two evaluations suffice on ordinary input; in this root search only a refined root, an end of the step, an
   interval end where the function is exactly zero or an interval no wider than adjacent doubles is tested for a
   meeting, never a subdivision midpoint (the certified stage below also tests its own split times). Inputs outside float's range (never Flesh's) go to the exact decision at once. The answer
   comes in three stages. "Yes" from doubles, only when every relative input subtracted exactly: a meeting found at
   those times within 1e-9 of the face's own size (the ruled graze tolerance), never on a sliver face (area under
   2^-30 of its squared size). Then certified by interval arithmetic, whatever rounding did to the inputs: every operation widened
   outward by a unit in the last place (valid with or without fused multiply-add), the relative inputs widened where
   their subtraction lost bits, the step split (off-centre, so a crossing at a half or a quarter of the step never
   falls on a split) until each piece is decided. A piece holds no meeting where the cubic's enclosure excludes zero,
   an edge function's enclosure is below zero, the point's box is apart from the face corners' box on an axis, or the
   point is beyond every corner along the direction from the face's nearest point at the piece's middle (a face a
   flat press collapses to a segment, where the cubic and every edge function vanish); the enclosures are tried
   naively and then as polynomials in the shared t bounded by their Bernstein coefficients on the piece (near-parallel
   sweeps). A face that collapses exactly at an end of the step (a flat press bringing a strip to one height, decided
   exactly) has that end's factor divided out of its normal, and, where the point lands on the collapsed line, out of
   each edge function's cross product, so a neighbour landing on the collapsed face is no meeting without the exact
   decision. A piece holds a meeting ("yes") where the cubic changes sign strictly across it while every edge
   function stays above minus the same graze allowance (1e-9 of the face's squared area), or at a step end or a
   split, where the double stage's test holds in intervals (a press ending on the face, a point moving in the face's
   plane): a clear crossing whose relative inputs round (a near-axis residue, a 1e-9 offset beside unit coordinates)
   is met without the exact decision. When every piece holds no meeting, the answer is "no"; at most 512 pieces. Otherwise the exact decision, in rational
   arithmetic (GMP, ``math_moving_triangle.cc``: the cubic, the face's squared area and its edge functions as
   exact polynomials, the cubic's roots isolated by Bernstein subdivision of its square-free part, each sign
   decided at a root by narrowing its interval after a gcd check for a shared root; in one plane throughout, the
   distinct roots of the product of the area and edge functions, isolated once). Measured: 0 exact calls in 12,000
   random and 20,000 noisy near-planar cases (float and double inputs), 0 mismatches against a brute-force reference;
   0 undecided without GMP in 20,000 flat presses collapsing faces to segments, 40,000 crossings on unit grids with
   residues and 1e-9 offsets and 20,000 presses in a face's own plane (134, 40 and 4,093 undecided before these
   certificates); 20,000 vertical strips pressed to one height 3,262 to 775 (below); every difference from the exact
   decision is the ruled graze (0 with the tolerances set to zero);
   0.58 and 1.7 microseconds a call on near-planar and random input (0.21 and 0.31 for the uncertified round 13);
   collapsing faces and near-parallel sweeps about 0.6 microseconds, rounded clear crossings, presses ending on a face
   and faces collapsing onto a neighbour about 5 to 7 (225 to 350 through the exact decision); only faces about 2^-50 thin or smaller where the point crosses them reach the exact
   decision (1.5 to 4.6 milliseconds a call). Only past the exact decision's own
   budget, or in a build without GMP (the development lite preset), is a step undecided: then no point of that fold
   pass moves (every limit 0), since holding only that pair would change the motion other points' decisions rest
   on (``ANGELO_FLESH_EXACT_STATS`` prints the exact calls, budget exits and held passes at exit); a
   near-coplanar step with no contact found in the plane still runs the root search; the
   test runs, for a face the vertex does not approach, only where its corners' pushes depart from the push at its
   nearest point by at least the vertex's distance to it, as otherwise the gap cannot close; a touching face of the
   vertex's own rings in its tangent plane is tested whenever it is pushed and lies off that plane by under half its
   distance; one at zero distance is held to the ordinary touch limit), and a face the vertex does not approach at its nearest point is still
   kept when another part of it swings into the vertex's way. Contact crossing face pairs at the defaults, with contact
   against without it: a robed and an armoured game character (one connected mesh each) 498 and 356 before, 460 and
   319 now, against 460 and 319; a thin low-poly body pressed deep 109 before, 83 now, against 83; every other test
   body adds none either way. On the bundled bodies seated with a hand on a thigh no pressed vertex is left inside
   (background suite). (Tried and dropped:
   moving the layers behind a pushed point along with it, 172 ms a frame with contact on the 200,000-vertex body and
   more crossings on the robed character; the plain fold rule, which held back a fifth of the bundled bodies' pushed
   vertices for no crossing; limiting only the part of the push toward the nearest face, since a push sliding past a
   curved surface meets parts of it that were not nearest, +22 and +17 crossing pairs on the robed character and the
   low-poly body; layers judged along the push instead of the normal, 12 to 18 pressed vertices left inside on the
   bundled stylized male.)

A way out of a collider must clear every collider, strictly outside each: from each surface it crosses it goes on
along the same line, within the reach and up to ``2C + 2`` steps (twice as many as colliders, and two more), until a
point clears them all
(overlapping boxes); otherwise the nearest surface of a collider the
vertex is inside whose point clears the others; where none does (wedged between overlapping colliders) the nearest
one that takes it into no collider it was not already inside (actually inside, from the same query: being within
the gap of one is not being inside it; a collider whose nearest triangle has no normal, side unknown, counts as
holding the point for that rule's purpose only where the point already was), and where none does that either it
stays. A nearest triangle with no normal leaves the side unknown and is never taken as clear. Which colliders
press can change without the body changing (a collider deleted from the scene, linked back by Undo, added to or
removed from a collection): the graph handles membership itself. Each collider collection's hierarchy (above), and
the scene's master collection's hierarchy, added before the body's own membership is judged: a link or unlink anywhere
in the scene's tree tags that collection and every parent up to the master (``collection_object_cache_free``), so a
collider unlinked from the scene, linked back, or reached through a child collection that is unlinked, and the body
itself leaving the scene while a set scene or a collection instance still evaluates it, re-evaluate the body in the
same update or frame change (``scene.frame_set``, playback). Nothing runs on a frame that changes no membership. Any
link or unlink in the scene, and a relations rebuild, re-evaluate every Flesh body with a collider collection there:
an edit's cost, never a frame's. A partial graph that holds the body without the collection (the render pipeline's,
built from a camera's dependencies) gets no such relation: nothing there can change the lists. A collider converted
in place to a type with no surface (such as a point cloud) is the same: Convert rebuilds relations, which tags the
master collection's hierarchy. No Python runs for any of it, on an update or a frame change: a per-frame scan of the
updated objects measured 8.6 -> 17.5 ms a frame with 2,000 animated objects and no Flesh body (lane VM), and a
post-update check doubled the body's evaluation on each such edit, so membership is the graph's alone. An agent's
staged edit that switches a body's collider collection rebuilds relations the same way, so the stage's released
evaluation shows the new contact. The GUI suite proves it with
Blender's own Delete and Undo, Flesh on throughout. Collider queries run only for vertices inside a collider's bounds (grown by each vertex's
own reach), against the collider's own cached BVH, so their cost follows the contact, not the body; an exit ray skips
colliders its segment never nears, and with Strength times Collider Influence at 0 the ring and the dip are skipped
(the push-out stays). Colliders that a body presses into each other both ways (two bodies squishing each other) would
be a dependency cycle: one direction per pair, and the add-on refuses the second (below).

The card, the operators and Undo
--------------------------------

``flesh.py`` (operators, the + menu row, the card's source ``Live``), ``flesh_card.py`` (the card) and
``flesh_logic.py`` (names, choices, no Blender); ``flesh_body.py`` measures a body and keeps its modifier and
colliders. The card shows the bodies, **Show in the Viewport**, **Strength** (Off / Subtle / Natural / Strong: 0, 0.5,
1, 2), the colliders (a row each, with an x that removes it; the row itself takes no click), **Add Selected**, **How
much contacts press in** (Off / Gentle / Natural / Deep: 0, 0.5, 1, 2, the modifier's Collider Influence; both scales
read one way, more to the right, and "Gentle" rather than "Light", which Blender's catalogue translates as the lamp;
the step words of both scales are translated in their own context, ``flesh_logic.LEVELS`` = "Flesh", because they
agree with Flesh's labels while the same English words elsewhere, Scatter's wind "Strong" and "Gentle" or Detail's
"Deep", agree with other labels: ``test_native_flesh_text``),
on a heavy mesh the cage-layout note (Performance), **Remove** and **Done**. Below an 800-pixel 3D view the card is
compact: the title, Show, Strength and one "What presses into it" row of names that opens the colliders, Add Selected
and how much contacts press in. It stands in the corner that covers none of the asset shelf's pills, the navigation
gizmo, Angelo's corner button or the library bar and least of the posed bodies, their colliders and the other
selected objects (the kit's ``card_keep_clear.place_corner``, through ``card_fold.layout``; compared where they are on
screen in every language, since a card mirrors about itself), and keeps its corner through small view changes. Where
no corner leaves the posed body in view (open, it would hide more than a quarter of it: the seated body in a
1024 x 700 window) it opens folded to its title bar, "Flesh · Natural · Seat, Hand" (the Strength step and the
colliders), and a click on that title row opens it; opened over the body it is see-through while the pointer is
elsewhere and solid under it (``card_fold``, the rule for every card that acts on objects). Its title bar drags it
(four-arrow cursor; ``card_host_input.dragged``, for any card that names a ``drag_action``), never out of the view or
under its headers, and the chevron beside the x folds it to that bar and opens it again; where it was dragged and
whether the person folded it hold for the rest of the session (``flesh_card.SESSION``), so on a short screen the
person can move it off the contact they are adjusting. With nothing
set up it shows no Remove. ``angelo.flesh`` takes ``body`` and ``colliders`` (a JSON list
of names), and ``strength`` and ``collider_influence``, for scripts and the agent, ``angelo.flesh_colliders`` adds,
removes or clears colliders, ``angelo.flesh_measure`` measures again after the rest shape changed. Every change is one
Undo step: Blender pushes none for an operator a script runs (the + menu runs it from one), so the operators and the
card push their own and carry no ``UNDO`` flag; an edit that changes nothing pushes none and makes no collection.

What Flesh changes, and what it never does (``flesh_body``):

* Only a collider collection of its own: one Flesh made (marked), local, and used by nothing but the body's modifier.
  A scene collection the agent or a person pointed the modifier at, one a duplicated body shares, or a linked one is
  never changed: an edit gives the body its own collection with the same colliders (Clear leaves none).
* A collider that reads the body's shape back is refused with a reason, in the report and on the card: the add-on's
  one dependency walker (``object_dependencies.walk``, following the edges Blender's graph builds: muted constraints
  too) tells placement from shape, through modifiers, Geometry Nodes (an Object Info socket too), constraints, pose
  bones and parent chains (a vertex parent through an empty), and the scene camera that Object Solver and Follow Track
  read with no pointer of their own (the graph's implicit edge; the camera of each scene that holds the body, where the
  cycle can form, also when the constraint sits on a parent linked to no scene). A prop
  parented to the body by its transform, or a constraint reading only its origin, reads its placement and is allowed.
* Nothing is written while any object is in a mode other than Object or Pose Mode (Pose Mode uses global Undo; Edit
  Mode, Sculpt, Particle Edit, painting: Blender's Undo records that mode's kind of step, which would not hold the
  change), Measure Body's own body
  included: in the context's view layer and in the view layer of the window the Undo step goes to (a scene override's
  context shows another scene than its window), and for every body written, wherever it is shown; nor to a mesh being
  edited by any object sharing it, anywhere in the file (the refusal names that object);
  the card's Remove checks every body before taking flesh off any, and pushes a step whenever it started taking
  flesh off (a failure part way through still leaves one step to undo);
  Remove leaves a linked or overridden mesh's data alone; Clear always detaches the collection, and a collider
  reached through a child collection too is really removed.
* Every body of a click is checked before anything is written: a local mesh (a local object can use a linked or
  overridden mesh), not in Edit Mode, and no ``flesh_thickness`` / ``flesh_piece`` attribute Flesh did not make (Flesh
  marks the mesh whose attributes it wrote; Remove deletes only those). An unexpected failure still leaves one Undo
  step. Setup run again keeps the person's strain smoothing; Measure Body sizes it again.
* Names given by a script or the agent are a name or a list of names; anything else is refused. The click uses the
  selected objects themselves (an active object left after Deselect All is not chosen).
* The card holds its bodies by identity (a rename is followed, another object taking the old name is never it), only
  while they are in its scene, and its writes run only while its window shows that scene (``scene_actions``). The
  card belongs to the scene Setup wrote to: the request binds the asking window when it shows that scene, and the
  scene itself otherwise (a scene override, a timer), so a queued card whose scene is gone (a file load) leaves the
  queue; Add Selected takes only selected objects in the card's scene; a collider's x carries that collider's identity; it lists only colliders in the
  scene, every one with its row; Show gives every body one state; choosing the step already chosen makes no step to
  undo; its Undo step goes to the window it is in now.

The agent
---------

The agent reaches Flesh where it already looks for modifiers, through a bounded typed route that Auto approval runs
alone (a script asks the person first):

* ``modifier_add`` / ``modifier_configure`` take ``FLESH`` as a typed modifier (``action_schemas.MODIFIER_SETTINGS``):
  ``strength`` scales joint deformation, contact dip and bulge. At zero, collider push-out still applies.
  ``collider_influence`` scales contact dip and bulge. Other settings include ``joint_bulge``, ``joint_tighten``,
  ``use_crease_contact``, ``contact_bulge``, ``bulge_radius``, ``softness`` and ``smooth_iterations``.
  ``colliders`` names the scene collection whose objects press in. Explicit null clears the pointer. Omitting
  ``colliders`` keeps its current value.
  Every lookup of either kind returns the typed variants, and Flesh's carries what it is
  (``FLESH_NOTE``), since no model knows Angelo's own modifier from Blender.
* Auto binds scene-linked collections and card-made private collections by ID. Each private collection belongs to
  the Flesh modifier that holds its only user. The stage reads its recursive members in the bound scene. A program
  that starts by clearing a pointer or removing its modifier can detach that collection before evaluation. When
  collider geometry makes the ordinary revision unavailable, the observation can return ``flesh_detach`` with a
  ``handle``, ``revision`` and the modifiers whose assignments must be detached by those opening operations. Use
  that pair in ``write_set``. The observation records the scope of each scoped revision it offers; binding rehashes
  exactly that scope once when the opening operations cover it, so it binds even when the program detaches more, or
  when what blocked the observation is readable by then. The scoped revision still covers the body, the collection pointers and any retained
  dependencies. The live modifier receives the original collection when the program keeps or assigns it. Set up a
  named collection or change its membership with ``collection_link`` in a separate program. The Scene Collection
  is refused as a collider input.
* The stage evaluates private copies of still colliders, so a collider is admitted only when its copy is exact and
  its size is bounded before evaluation from what Blender builds (``action_flesh_dependencies``). Both stacks
  Blender evaluates are charged, the viewport's (the stage) and the render's (the live collider renders), each over
  its enabled modifiers in order, and the larger is kept; each modifier is charged from its own output counts: Subdivision Surface (held at its render levels, which the live collider renders); Mirror (each axis doubles; a bisect 4 times
  more, from its cut and corner counts); Solidify (Simple 4, Complex 16); Bevel (up to 8 segments: ``(s + 1)² + 4``,
  mitered ``3(s + 1)² + 4``, a ceiling derived from the arc and patch miters' corner rebuild; a custom profile's points
  are part of the revision, and free or aligned handles, whose positions are not, are refused); a fixed-count Array (up to 1024; no caps); Screw (3 times its step
  count); Triangulate (4); Edge Split (3); Decimate Collapse (4: it triangulates first); Wireframe (16); Skin (its
  128-cut limit per edge: 5420, so only small
  skeletons fit the budget); a Voxel Remesh as the first enabled modifier (its grid over the local extents of the
  state Blender evaluates from the shape keys: relative keys and Show Shape Key apply actual vertex group weights with
  Blender's missing-group full-weight fallback, so a translated collider whose weights preserve its size stays its
  size, while a partial-weight key spans its true blend and a muted locked key falls back to the basis; a parent that
  deforms the mesh first, an Armature, Lattice or legacy Curve parent, and absolute keys with curved interpolation are
  refused; absolute keys with linear interpolation conservatively take the hull of every key even when an unrelated
  evaluation time selects only a subset) and an octree Remesh anywhere after a bounded prefix (its fixed ``2^depth``
  grid), each the larger of its grid and its input, which a Remesh can pass through (an empty input passes through as
  nothing, see below); and the deform types (1), Curve and Shrinkwrap deforms included. A texture is read as Blender
  shows it (a moving image is refused): its settings and, for an image texture, the image's decode settings and what
  Blender samples, the pixels it holds or, holding none, the pixels a sample would decode from its source (a reload or
  repaint that changes the sampled pixels makes it stale, a cache fill or eviction does not; each selected buffer is
  metered natively before decoding or hashing without retaining cold buffers or auto-packing the live Image; known
  constructed limits: switching a packed still's source to a movie can leave baked export keyed on its stale packed
  bytes, and a matching-layout packed tiled EXR already typed ``MULTILAYER`` can meter its packed header before
  decoding from disk), are part
  of the body's revision and the commit fence (``collider_textures``), so editing the texture or reloading changed
  pixels after a preview refuses the commit; no other data-block. A
  Build or Wave collider reads the scene time: every stage copies the frame, frame rate and Time Stretching's maps,
  and the Flesh binding fences them. What a collider's evaluation reads besides itself (its parent chain, constraint
  and bone-constraint targets, an Armature constraint's targets included, a Mirror's pivot, an Array's offset
  object, a deform target, a control rig its deform rig follows; an armature's row holds every writable bone and
  pose-bone setting, B-Bone curves included, and its Rest Position) must
  be still and not written by the same program (one it only reads, such as a rig the body and a garment collider
  share, declared in ``read_set``, is one private copy both evaluate),
  and in the bound scene or in no scene (Blender builds such an object, a linked prop's pivot, through the link that
  reads it; one only another scene holds is refused); it is copied with the collider, the copy reads those copies,
  each is charged (a target mesh by its own stack, lattice points, bones), and their placement, pose and data are
  part of the body's revision and the commit fence, so moving a parent, pivot or control rig after a preview
  refuses the commit. When one of them can no longer be read exactly (a Boolean added to a Shrinkwrap target), each
  Flesh assignment that reaches it is offered for detaching, as an unreadable collider is, so clearing or removing
  that Flesh still works. A constraint that reads the scene's active clip or camera instead of a pointer of its own
  (a Follow Track or Object Solver without a camera, any tracking constraint using the active clip, a 2D Follow Track
  that crops or fits to the output frame) is refused: the private copy's scene has none of them. A collider parented to the Flesh body itself stays unread (its copy would read
  the body's earlier state). A linked or library-override collider in a local collection is read as Blender shows it
  (its copy is local; an override's link to what it overrides is provenance, never staged or required in the
  scene); an Empty that only instances a collection presses nothing and is skipped. A modifier-free
  Curve (round bevel, extrusion or plain, or a bevel object's outline, with or without a taper object, each a
  modifier-free Curve that is copied, charged and fenced with it) and
  a modifier-free NURBS Surface are copied and evaluated as the mesh they become, charged from their spline points
  and resolutions (each axis at the larger of its viewport and render resolutions). A filled 2D Curve adds its fill:
  linear in its outline samples with the Sweep Line solver, and with Delaunay quadratic in each fill group's (one
  material's outlines') samples, for the crossings it inserts. With Fill Caps, a bevel object's outline is filled at
  each end of an open path, each end charged as its own fill the same way. On a swept 2D curve, Blender emits only the
  swept surface (never plain-path outlines): a closed profile around a cyclic path (a gasket) emits no front or back
  outlines and pays no fill charge, while open profile parts along cyclic path splines emit front/back outlines charged
  per active fill side and grouped by material.
  In 2.4.0, two previously refused collider stacks are soundly bounded before evaluation:
  a Voxel Remesh after an extent-bounded modifier prefix (``MIRROR`` about origin or a static ``mirror_object``,
  ``SUBSURF``, pure-translation ``ARRAY``, ``TRIANGULATE``, ``EDGE_SPLIT``, ``WEIGHTED_NORMAL``, ``NORMAL_EDIT``,
  ``DECIMATE``, ``WELD``, ``MASK``, ``BUILD``, and ``SMOOTH`` with ``0 <= factor <= 1``; still refused after
  extent-unbounded modifiers such as ``DISPLACE``, ``WAVE``, ``SOLIDIFY``, ``BEVEL`` or virtual parent deformation),
  and an ``ARRAY`` fitted to a length (``FIT_LENGTH``) or curve (``FIT_CURVE``) without caps when the step length has a
  proven lower bound above ``1e-6`` (constant offset anywhere, relative offset on exact input extents, static object
  offset) and any fit curve is a modifier-free, shape-key-free Curve with a static transform and positive NURBS weights
  (capped at 1,024 copies and fenced like other collider dependencies).
  Remaining refused collider inputs, each with its reason:
  Geometry Nodes and Boolean (no topology bound before evaluation), Array caps, a Curve or Surface with modifiers, a
  Curve with a profile bevel or with a bevel or taper object that is not a modifier-free Curve, Text colliders
  (glyph outlines come from external/packed FreeType font binaries outside RNA, so neither pre-evaluation bounds nor
  exact fingerprints can be built without C++), Metaball colliders (a metaball's surface comes from its scene-wide
  naming family and motherball evaluation outside RNA), and Multires colliders (sculpt displacement ``CD_MDISPS`` lives
  outside RNA and cannot be fingerprinted from Python without C++). A new object that would
  join a bound collider collection (a duplicate, copy or conversion keeps its source's collections; destinations are
  resolved as commit does and compared by collection UID) is refused before preview publication and live commit.
  A collection member Flesh never presses with (an armature, a lattice, a Grease Pencil guide, hair curves, a volume,
  an Empty) is never a collider: every walk (the budget, the revision, the stage's closure) skips it, and it is read
  only when a collider's evaluation links to it (a deform rig, a lattice cage). A Flesh body's own stack before Flesh
  is refused for a custom-profile Bevel with free or aligned handles too: Blender keeps those handles' positions
  outside RNA, so no revision sees a handle-only edit.
  Every program that stages a Flesh body for a contact-dependent edit, a preview, or an evaluated-geometry check
  evaluates its contact exactly. In 2.4.0, strictly contact-free ``APPLY`` programs on a Flesh body whose collider
  collection contains a blocked or over-budget collider (``object_rename``, object-only ``visibility_set``,
  ``collection_link`` that neither touches the body's collider collections nor moves a collider out of them,
  ``material_principled``, ``material_assign``, ``shader_nodes``, ``material_pbr_preset``, material-tree ``node_edit``,
  and ``property_set`` over display/visibility/export/``active_material.*`` paths, with no evaluated-geometry checks
  such as ``dimensions``, ``mesh_clearance``, ``mesh_section`` or ``aim``, no non-contact-free writes on transitive
  dependencies, and no writes to Flesh scene evaluation settings) bind against either an exact revision or
  ``flesh_detach.revision``, stage an empty reference placeholder collection so no blocked collider is read or copied,
  omit un-contacted ``bounds`` from the commit delta, and leave the live Flesh modifier and collider collection
  untouched on commit. ``PREVIEW`` mode and any geometry, modifier, transform, collider-collection, or
  evaluated-geometry check edit on that body remain strictly refused, naming the
  collider, its reason and what unblocks the edit: remove that collider from the collection, or make the change
  with the Flesh card or a script. The body's observation names each collider input that stops its revision
  (``flesh_blockers``, beside ``flesh_detach``) with its stack's own reason, a refusal at binding names it too, and
  a refusal at the evaluation budget the body shares with its colliders names each collection's share and what
  lowers it (their or the stack's Subdivision levels, fewer colliders, or a script), and a refusal at the contact-work
  limit reports the contact charge, limit, contributing collections, and what lowers it (input density or Subdivision
  levels before Flesh, collider count, or a script) for both retained stacks and prospective Flesh assignments.
  It uses the bound scene's Simplify switch and viewport and render subdivision caps even when it detaches the last
  collider or the program binds no scene settings. ``program_flesh`` rechecks these settings and any retained
  membership before evaluation, and exact retained collider geometry again before commit. The topology budget
  counts the body's mesh and the faces and corners each collider can send to its BVH.
* For ``B``, the body's proven loop-scale bound at Flesh (``max(V, 2E, 4F, L)``, not its vertex count), and ``C``
  mesh colliders, the worst-case contact budget charges ``B × C × (5C + 8)`` checks. The first two passes and entry to
  the third count three scans of the colliders.
  Each of up to ``2C + 2`` exit steps counts a ray scan and a clearance scan. The fallback counts one surface
  query per collider (the clearance test hands its hit on) and up to one more clearance scan. A host test reads
  the third pass's charges and AABB culling guards from ``MOD_flesh.cc`` itself (``inside_bounds`` before
  ``BLI_bvhtree_find_nearest``, the ray-segment AABB guard before ``BLI_bvhtree_ray_cast``, ``if (!contact.is_empty())``
  guarding Passes 2 and 3, the exit steps, each step's and the fallback's scans, and the reach constants).
  In 2.4.0, ``flesh_bounds`` computes a per-collider culling-aware bound in body local space matching
  ``MOD_flesh.cc::collider_to_body`` (using live ``matrix_basis`` and static ``OBJECT`` parent chains so uncommitted
  staged transforms are reflected before ``view_layer.update()``, plus LBS ``ARMATURE`` FK bounds on the body prefix):
  when ``k1 = 0`` colliders overlap the post-joint body AABB grown by ``0.5 × T_max``, ``contact`` is empty and Passes
  2 and 3 never run, so the charge drops to linear ``B × C``; when ``k1 > 0`` and Pass 2's bulge displacement ``L_max``
  is statically provable (e.g. a measured body with exact post-joint surface area, or ``contact_bulge = 0``), each
  BVH-eligible collider pays full weight (``k1``, ``kb``, ``k3``) while AABB-rejected scans pay ``ceil(rejects / 16)``.
  Whenever body or collider AABBs, transforms, or Pass 2 bulge cannot be proven statically (constraints, animation,
  deformers such as ``DISPLACE``/``WAVE``, or an unmeasured overlapping body), the bound fails closed to the full
  conservative ``B × C × (5C + 8)`` formula. The stage refuses a body
  stack whose input to Flesh has no proven bound: deform types, Subdivision, Mirror, Multires, Bevel, Array, Solidify
  and Triangulate before Flesh are bounded; a Boolean, Geometry Nodes, Remesh or Screw before it is refused for
  contact. The ceiling remains 6.5 million checks (one full-budget overlapping collider): overlapping colliders remain
  capped at 24 at ``B`` = 2,000, 10 at 10,000, 4 at 50,000, 2 at 100,000 and 1 at 500,000, while spatially separated
  colliders scale linearly well past those counts.
* Every mesh's revision includes Add Rest Position, in the native fast capture of a mesh with no modifiers as in the
  exact one (so a program adding the first Flesh is fenced too), and a
  Flesh body's includes modifier settings such as Pin to Last, its collider
  collection's nested links, the member IDs present in the scene, their geometry and the subdivision settings.
  Observe the body again after changing these inputs. Ordinary Delete can change contact even when the object
  stays in the collider collection.
* The ``flesh`` entry of the ``FEATURES`` lookup (``feature_guide_scene.py``) teaches the same two programs, with an
  example of each. The capabilities tool (Codex) and Claude's instructions state what that family holds:
  "Angelo-only features (flesh, ..., scatter...)"; before, it read as "app features (game engine live links...)" and a
  model doing modelling never looked there. The Codex wording fits the declared tools budget (+1 byte).
* The automatic settings check covers the directly named RNA settings. The kernel and commit transfer read back
  the collection pointer.

The add-on's registries track the modifier as a deformer. ``action_budget`` keeps the body's topology factor at 1
and charges collider work separately.
``TOOLSET_VERSION`` 67. When Flesh was added, the cost per turn was Claude's instructions +85 bytes, its plan
schema +8, Codex's tools +9.
In the earlier Flesh live set with Opus 5.5, the script route passed 0/6. The agent looked up ``modifier_add`` four
times and its one script was declined under Auto. The first typed route passed 2/6, both joint tasks. The contact
tasks failed a check that read the collection pointer by name, and the first task of each chat never found Flesh.
With that check fixed and the FEATURES wording above, the typed route passed 6/6. Each chat's first task looked up
FEATURES ``flesh``, then ``collection_link`` and ``modifier_add``.

Where it differs from upstream
------------------------------

Upstream Blender (5.3 and main) has the Armature modifier's Preserve Volume (dual quaternions, against the candy
wrapper at twisting joints), Corrective Smooth (smooths skinning artefacts against the rest shape) and Surface Deform,
but nothing that swells compressed flesh or presses colliders into a skinned body. Flesh complements them: Armature
(Preserve Volume as the rig needs) > Corrective Smooth (optional) > Flesh > Subdivision Surface.

The Remesh modifier passes an empty input through as an empty mesh in every mode. Upstream (5.3 and main), an octree
mode reads the empty mesh's bounds, which do not exist (``init_dualcon_mesh``): a Build before its start frame, or
a Mask hiding everything, ahead of a Sharp, Smooth or Blocks Remesh, is undefined behaviour (review tk-flesh7).

Performance
-----------

**Recommended layout: Flesh on the cage, before Subdivision Surface** (Armature > Corrective Smooth if any > Flesh >
Subdivision Surface). Flesh then runs on the cage's points, a fraction of the subdivided mesh's, and the subdivision
smooths its result. A new Flesh modifier goes there by itself (after the deform-only modifiers); when an enabled
Subdivision Surface or Multiresolution sits above it, its panel says "Faster with Subdivision after Flesh". **On a
heavy mesh Flesh is expensive**: at 50,000 points or more (the mesh's vertices, times four per Subdivision Surface or
Multiresolution level above Flesh; ``flesh_logic.HEAVY_POINTS``) the panel says "Heavy mesh: tens of milliseconds a
frame" and "Faster on a lighter mesh with Subdivision after Flesh", and the card says the same. On the 200,000-vertex
character below, Flesh takes about 33 ms a frame on joints and 55 ms with contact; the same body as a 12,502-vertex cage
with Subdivision after Flesh, 6 ms.

``flesh_bench.py``, median per frame over three timed passes of 24 frames, three processes each (Flesh's own time in
brackets), at the visible defaults with the push-out fold rule (2026-11-27) and, for comparison, the first candidate
(82831595e4a) on the same VM:

==========================================  ===================  ===================  ====================
Arm                                         VM c2d-highcpu-56    First candidate, VM  Geometry Nodes, VM
==========================================  ===================  ===================  ====================
Armature only, 200,002 vertices             0.61 ms              0.62 ms              0.6 ms
Joints, 200,002 vertices                    33.4 ms (32.6)       15.8 ms (15.0)       17.8 ms
Joints + contact, 200,002 vertices          54.8 ms (53.9)       22.0 ms (21.2)       37.5 ms
Cage layout: Flesh on 12,502, Subdivision   5.9 ms (5.5)         3.7 ms (3.3)         10.5 ms
==========================================  ===================  ===================  ====================

The visible defaults move many more points, and further, so the fold limits search a wider sphere around each: with
the first candidate's search they cost 49 ms (joints) and 68 ms (joints + contact) a frame; the cheap rejection of the
point's own surface (Joints, "the other side") and small work chunks for the per-point searches bring them to the
table's figures, the same positions. Without the fold limits joints take 7 ms. On the recommended cage layout the cost
stays close to the first candidate's (5.9 against 3.7 ms a frame). The push-out fold rule (Contact, step 4) adds
about 11 ms a frame on the 200,002-vertex body with contact (43.1 -> 53.9 ms, Flesh's own; nine timed passes ranged
53.2 to 55.7 ms in all), 1.6 ms on the cage layout, and 3.4 ms at 50,002 vertices (9.9 -> 13.3): a search around every
pressed vertex, most of it in faces of the vertex's own surface that it rejects. Mac 1 figures follow its next slot. The first
candidate on Mac 1 (lite build): joints 15.0 ms (14.2), joints + contact 19.0 ms (18.2), cage 2.5 ms (2.2); EEVEE
renders (960x540, 16 samples, median frame): armature 76 ms, joints 110, joints + contact 121, cage layout 208 (it
subdivides at render time). Playback in a window on Mac 1 (first candidate): 24 fps (the timeline rate) in all four
arms. A Geometry Nodes prototype of the same algorithm, measured first, was dominated by per-node overhead (about 10
us per math node, 2 ms per ray pass): that is why it is native.

Validation
----------

* ``tests/python/angelo_agent/test_native_flesh.py`` (host): choices, the card, the add-on, agent and native wiring.
* ``tests/python/angelo_agent/test_blender_flesh.py`` (background): a tube bent by two bones (a straight tube
  untouched, its ends still, the bend moving at least a tenth of the thickness and never past the radius, volume
  above skinning alone and within 5% of it, more without tightening, Strength 0 moving nothing and 2 moving more, the
  same result at a tenth of the size and within 33% at twice the density, the same evaluation twice identical), a
  sphere pressed in (nothing left inside, a bulge ring, none with Bulge 0; Collider Influence 0 no ring and 2 a taller
  one, nothing inside either way), a thin plate (nothing inside, nothing jumped across), a firm vertex group, save and
  reload; both bundled bodies rigged, sitting on a seat with a hand-sized ellipsoid on a thigh (nothing left inside
  either, bounded, behind the knee and inside the elbow a move of at least a tenth of the limb's thickness, crossing
  faces at most a tenth above skinning alone); Angelo's IK controls bending a leg through a foot effector.
* ``tests/python/angelo_agent/test_blender_flesh_agent.py`` (background): an unmeasured body's modifier matches a
  measured one (within 5% of the largest move), and the typed lifecycle: ``modifier_add`` FLESH on a stage (settings
  and colliders written, nothing left inside a still collider of the person's scene), configure, explicit null,
  remove; refusals (the Scene Collection, an unknown name, a collection the same program creates, another scene's
  collection or operand); previews refused after a collection unlink, a nested membership change, a Simplify change
  and an Add Rest Position toggle (before the first Flesh and after); card-made private collections, a leading Clear
  or Remove detaching a parented prop; the contact budget against many small colliders.
* ``tests/python/angelo_agent/test_blender_flesh_rules.py`` (background): what Flesh reads and changes, on generic
  shapes: unusable, huge (against a clamped control, with a far loose vertex) and zero thickness, overlapping and flat
  colliders (side-on, a footprint, tilted with shallow points pressed and deep ones left, a point exactly half the
  thickness deep), loose vertices, reordered vertices (refused; Add Rest Position deforms), Apply (Flesh first with
  Subdivision after; refused when not first before any single-user copy, and on the bake's own error, for both Apply
  operators; a shared mesh with shape keys refused before the copy, for Flesh, Displace and a disabled Armature; an
  animated Displace admitted or refused by its evaluated strength, never the original's, with the split asserted;
  a hidden object's and a viewport-disabled modifier's temporary graph), scene membership, a collider
  unlinked from the collection or a child collection with Flesh on and ordinary updates only, or unlinked from the scene
  before a frame change alone (also for a body first evaluated by a frame change; the graph's own relation), a second Flesh modifier's own set,
  the same dent at body scales 1, 2^-30 and 2^-60 (also at X = 1 turned 45 degrees); the add-on's collections, dependency refusals (a vertex
  parent chain, an Object Info socket, a muted Shrinkwrap, an Object Solver on a vertex-parented camera), every mode
  refusal (Measure Body in Sculpt, a card Remove stopped by a mesh edited in another scene), one scene, the card's
  identity and scene.
* ``tests/python/angelo_agent/test_native_flesh_contact_budget.py`` (host): the contact charge per pass, read
  against ``MOD_flesh.cc``.
* ``source/blender/blenlib/tests/BLI_math_moving_triangle_test.cc`` (GTest): the continuous point-face test on still,
  translating and unequally moving faces, at several scales, coplanar motion, a nearly quadratic cubic and a face
  collapsing off the point's plane; a small face with the point off its plane, a turning plane met edge-on, a
  near-zero cubic met where the face is small, crossings near the start and end of a step and the other witnesses
  doubles cannot certify decided exactly (yes, and no for a point off the face; ExactFallback), faces thin or
  collapsing where the point crosses them and a crossing between two doubles (ThinAndCollapsingFaces,
  RoundingAtTheCrossing), a near-axis residue decided as usual, a positive cubic whose midpoints pass near the face
  answering "no", one between turning points, three packed crossings around a
  degenerate mid-step of which only one is inside the face, roots packed 2^-36 apart on one side of mid-step, a
  2^54 displacement common to all four, and, decided in every build (PressedFlat, CollapsedAtTheEnd), clear
  crossings whose relative inputs round, faces a flat press collapses to a segment beside the point or with the point
  landing on it, a press ending on a face, presses met only between the step's ends (at a certified split time) and a
  face never having area.
* The rules suite's ``type_change_case``: a collider converted to a point cloud stops pressing after the operator's
  own update (Convert rebuilds relations, which tags the master collection's hierarchy). Its ``evaluation_count_case``
  counts the body's evaluations per edit: an object linked in the body's scene or another at most one, a collider
  linked, unlinked or converted one or two (measured: one, one, one, one, two).
* Body panel (``panel.sh``-style counts), crossing face pairs, Flesh joints / skinning alone at the deep bend and the
  half bend; contact leaves nothing inside the seat or the hand on any of them. Bundled stylized 294/294 and 320/320;
  Quaternius Universal Base Characters (first held out, then development data after a miss of +7% to +19%) female
  21/21 and 0/0 as shipped, 225/225 and 0/0 subdivided twice, male 70/70 and 0/0 as shipped, 201/201 and 0/0
  subdivided (weights by the fixture's fallback); pistachio base meshes 2/2 and 35/35; Quaternius Animated Human 31/31;
  RPG characters Rogue 150/150, Ranger 171/171, Monk 267/267 and 110/110, Cleric 137/137, Wizard 666/666 and 112/114,
  Warrior 780/766 and 76/75 (armour plates over the body). A further fresh body is the held-out check.
* ``tests/python/angelo_agent/flesh_fixture_rig.py``: rigs any standing humanoid mesh for the tests (geodesic limb
  tips, joints at anatomical fractions, bone heat weights; where bone heat finds no solution, weights from a decimated
  copy by Data Transfer), so tests run on several bodies, never one.

Limits
------

* Self-contact elsewhere than a bending joint's crease (a hand of the same mesh on the thigh) needs that part as a
  separate collider object.
* Layers merged into the body mesh close over it (armour plates) cross a little more than skinning alone at deep
  bends (measured: 780 against 766 crossing face pairs on a CC0 armoured character).
* The fold limits favour never crossing over swelling: beside a deep fold most of the bulge is held back.
* Pressed flesh flattens against a collider (its volume rises in the ring); it does not slide along it.
* Where pushing a vertex out of a collider would carry it through another part of the body (a garment layer over the
  skin, a thin limb pressed through), it stays partly inside the collider, as skinning had it.
* A face a press leaves only nearly collapsed (to within float rounding, as a strip along a rotated direction is), or
  collapsed where a rounded subtraction hides the collapse (a near-axis residue in a corner), where a neighbour lands
  on it is decided exactly (about 0.3 to 0.5 milliseconds a test); in a build without GMP (the development lite preset,
  never a release) that step holds its fold pass.
* Linking or unlinking an object anywhere in the file (any scene, or a collection in none) can evaluate each Flesh
  body that has colliders once more, through the relation to its scene's master collection that tracks which colliders
  are in the scene: a cost per such edit, never per frame; renaming, adding a scene and adding other data-blocks cost
  none. Stock modifiers reading a collection cost none here. What is measured (``test_blender_flesh_rules``,
  ``evaluation_count_case``): graph updates that evaluated the body's geometry, counted per update, for exactly these
  edits: an object linked into another scene and into the body's scene (at most once each; measured once), a collider
  linked to and unlinked from the body's collection (at most twice; measured once each) and Convert of a collider
  (measured twice). Other edits are not counted, and the counts are notifications, not timings.
* The bench's figures (``flesh_bench``) are scoped as measured: ``pressed`` counts the skinned vertices (Flesh off)
  inside the seat's box at frame 13, the first fully bent pose, sampled even when the timed range ends earlier: the
  seat's occupancy in the background scene, not contact depth on the timed frames; the ``cage`` sample includes the
  Subdivision after Flesh, so it is not the cage Flesh itself receives.
* Collider count: a typed edit is bounded by its work, not by a count (the contact budget above gives the counts per
  body size). 2.3.0's earlier typed budget refused more than 64 colliders; now a small body can take more when the
  topology budget and the contact budget both allow it (a cube body with 65 cube colliders costs about 0.5 million of
  the 6.5 million checks).
* Staging many distinct still colliders with shape keys scans Blender's data for each copy's owners and rebuilds the
  accumulated shape-key anchors per copy before the stage's first yield (``stage_links``; carried from review
  ag1-0299): a cost that grows with the collider count, paid once per program. Similarly, a dense tapered curve sweep
  whose output fits the topology budget still pays Blender's linear taper scan per ring and profile part
  (``displist_calc_taper``), and repeated admission checks across bind, stage-wide and body-stack passes do not yet
  share keyed collider extents or no-scene pivot lookups across passes.
* Stock Blender opening an Angelo file drops the modifier (unknown type), as it does any modifier it does not know.
* Edit Mode shows the mesh without flesh.
* Contact under a collider's non-uniform scale or shear: the nearest surface is found in the collider's own space, so
  a strongly stretched collider can report a deeper contact than the nearest surface in the body's space.
* The push-out limit takes the nearest face across a fold, not the tightest of several near ones.
* The bulge ring's reach uses each receiving vertex's thickness and its height the pressed one's, and its volume is
  kept only approximately (nearest-patch choice, facing weights, smoothing and fold limits all change it).
* A vertex wedged between overlapping colliders with no point clear of all of them rests on the nearest surface that
  takes it into no collider it was not already inside, and stays where it is when there is none.
* A flat collider presses only within half the local thickness behind it.
* The rest shape is checked by vertex count and edges: a modifier before Flesh that reorders vertices and edges
  together, keeping the same indexed topology, needs Add Rest Position; one that reorders only edges is refused with
  that advice although its vertices still match. A loose vertex (no edge) is no skin and never moves, so one that
  reorders only loose vertices changes nothing Flesh does.
* The colliders in the scene are read from the scene's collection lists during evaluation: edits that free those
  lists while a background render runs with Lock Interface off are not guarded (as Blender's own modifiers that read
  live data).
* Colliders press only on a body that is in the scene itself, and only colliders in the scene (the dependency graph's
  relations follow the same rule, judged in the graph's input scene as the evaluation is, even while the builder
  recurses into a background scene, so a skipped member never ties its geometry in): a character brought in as a
  collection instance (a linked asset placed by its instance empty) or shown through a background (Scene.set) scene
  keeps its joint flesh, but no collider presses it, even one linked directly to the scene. To make them press, make the instance real (Object > Apply > Make Instances Real)
  or use a library override of the collection, which puts the body and its colliders in the scene. The modifier says
  so in its panel when it finds a body evaluated that way (none of its colliders, nor the body, in the scene).
* Two bodies converting the same Edit Mode collider's mesh at the same moment share Blender's own mesh-wrapper race,
  as any two modifiers reading one edit-mode mesh do.
* Apply follows Blender's rule for every deformer: a modifier that is not first in the stack is applied to the cage
  alone, without the modifiers before it (Apply as Shape Key too), so Flesh after an Armature would bake no joint
  squash and be gone. Angelo refuses that Apply before anything changes (a shared mesh is not copied first), and an
  Apply whose own bake reports an error (whatever an earlier evaluation cached; with Make Single User, the same bake
  runs first and refuses before the copy), in the Properties and the Outliner alike (cancelled, no Undo step). With
  Make Single User, every modifier's refusals that need no bake (disabled, shape keys, Edit Mode) are asked first,
  on the same evaluated state as the Apply itself (the scene's graph, or for a hidden object or a modifier off in the
  viewport a temporary graph evaluated at the scene's frame, so animated values are this scene's), so a refused Apply
  never leaves a copy behind. The way to
  bake the posed flesh: Object > Convert > Mesh, which bakes the whole evaluated stack; the modifier's panel says so
  whenever Flesh is not first.
* An artist who renames Flesh's attribute and makes a new one under the reserved name has it treated as Flesh's.
  Unreleased 2.2.0 development builds wrote the attributes without Flesh's mark: Setup and Measure Body refuse such a
  body until the attributes are removed or renamed (no release ever wrote them). The modifier itself reads any
  point-float ``flesh_thickness`` (the mark is the add-on's ownership, not the kernel's input rule).
* The way out of overlapping colliders takes at most ``2C + 2`` steps along its line (a bound on the work, which the
  agent's budget charges): colliders that interpenetrate each other so that three or more of their pieces alternate
  along it can leave no step clear. The vertex then takes the nearest surface that clears the rest, else one that
  takes it into no collider it was not already inside, else it stays; it never ends inside a collider it was not
  inside before (background suite, an interleaved pair held out from the review's case). To avoid it, keep colliders
  from interpenetrating: join overlapping pieces into one mesh or move them apart.
* A mesh shared by several objects (linked duplicates) shares its measured thickness: it is a property of the shape.
* The continuous point-face test counts contact within 1e-9 of a face's own size, at the times it tests (the step's
  ends, each crossing of the face's plane and, in the certified stage, each split time), as meeting the face: a near graze keeps the face as a fold limit, a
  tighter limit, never a crossing (orchestrator ruling, 12-04: a design choice). The tolerance is applied per edge
  function, so beside a sharp corner a point up to a few times that distance away still counts (known limit: only a
  tighter limit).
