.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#############
UV inspection
#############

The UV editor marks the faces whose UVs will cause trouble once a texture is baked or painted: faces that overlap
other faces, faces closer to another island than the padding the texture size and mip levels need, mirrored
(flipped) faces, and islands outside their UDIM tile. Each problem has a count and a button that selects its faces.
Stock Blender 5.3 has only Select > Select All by Trait > Overlap and Winding (operators, no overlay, no padding or
bounds check); paid add-ons sell this as an inspection overlay. Built from public behaviour only. First released in
Angelo 2.2.0.

What is marked
==============

The analysis (``GEO_uv_inspect.hh``, ``geometry/intern/uv_inspect*.cc``) reads every inspected mesh's UVs at once, so
the islands of different objects that share a texture are checked against each other.

* **Islands.** Faces are joined across an edge whose corners carry matching UVs on both sides (Blender's UV connect
  limit, 0.0001). Faces around an edge join exactly the pairs whose UVs match, whatever their order, as comparing
  every pair would. A manifold edge's one pair is compared as it is met; on an edge with more than 16 faces, faces
  with equal UVs on the edge are sorted into groups and only groups whose two ends lie in neighbouring cells are
  compared (found by binary search: no hashing for an input to degrade), so an edge thousands of faces share costs
  O(k log k) work plus a comparison per pair of distinct UVs in the same or adjacent cells (see Limits). The edge
  join (``island_join_steps`` counts its steps) and the island labelling check for a cancel every 1,024 steps, and
  validation before each range and every 256 faces. Faces touching at a vertex only are separate islands (Select Linked can join
  those). A face with a UV that is not a finite number, or beyond a million, joins nothing and is out of bounds.
* **Stacks.** An island lying exactly on another one is a stack: intentional, as Angelo's own UV Layout stacks
  congruent and mirrored parts. Islands in one stack are never overlaps or too close to each other; they are counted
  (``stacked_islands``). Exact copies come first: islands with the same face count, box and signature (a hash of
  their faces' canonical readings: each ring read from its least corner in its lesser direction, so independent of
  face order, start and direction, while different walks over the same corners differ; signed zeros are equal)
  whose faces are verified equal rings form a class, whatever order their faces come in. The islands of a class are
  triangulated in those canonical readings, so every copy splits its faces exactly as the others do. Whole classes then
  join stacks: statistics (face count, centroid, box, area) only nominate a candidate; it joins a stack only if every
  one of its faces coincides, corner for corner (from any start, in either direction), with its own face of the stack
  representative within half the overlap tolerance along each axis, or half the rounding of that corner pair's own
  coordinates on that axis if that is more (a moved copy carries its rounding, and a copy far out on V is not judged
  more loosely along U). Half, so that any two islands of a stack coincide within the whole tolerance of each other,
  not only with the representative: the overlaps a stack leaves unreported are below the tolerance for every pair
  (GTest ``any_two_islands_of_a_stack_lie_within_the_tolerance``). Faces are paired one to one by a matching
  that finds a pairing whenever one exists within its work budget (see Limits), whatever order the faces come in;
  candidates come from an index of face size and box. Equal corners in different faces are a different shape.
  Classes are compared with stack representatives only, so a chain of near copies never carries a stack along. An
  island and its mirror image in the same box are an overlap. Stack detection fails safe: whenever it cannot prove
  two islands coincide (beyond the tolerance, past a work budget, or a hash it cannot verify), they are not a stack
  and their overlap is reported. A real overlap is never hidden as a stack; the cost of uncertainty is a possible
  extra report (GTest ``stack_detection_fails_safe``).
* **Overlapping** (red): the face's UVs cover part of another face, of another island or its own (a fold). Touching
  along an edge or at a corner is not an overlap, and neither is coverage thinner than a millionth of the layout's
  size. Each face is triangulated in UV space (a concave quad along its inside diagonal, larger faces by Blender's
  polygon fill told the face's winding), and two triangles overlap when no edge direction separates them (computed
  in double precision from a local origin). A face whose own corners cross covers part of itself and is an overlap
  too: a bow-tie (its triangles wind both ways), or a ring that touches itself (a star, a ring walking its square
  twice, a corner on another of its edges). Such a face's own triangles are compared with each other by the same
  predicate and tolerance as any two faces, so a fold thinner than the tolerance is not an overlap. The tolerance is a millionth of the layout's extent (at least 1e-6), the same in every
  tile; along each edge direction the coordinates' own rounding (two float steps at them, per axis) also counts as
  touching, so moving a layout along V never changes what overlaps along U.
* **Too close** (cyan, never orange: the editor tints selected faces orange): a boundary edge of the face is closer than the gap to a boundary edge of another island in
  the same UDIM tile. The gap is Angelo's UV Layout padding rule (:doc:`uv_layout`, "Padding"): a texel at mip level
  *m* covers 2^m texels and filtering reads one more, so islands must stay ``2^(m+1)`` texels apart, that is
  ``2^(mips+1) / texture_size`` in UV units. Islands in different tiles are in different textures and never too close;
  islands in no UDIM tile (negative U or V, or beyond U 10) are in no texture and are only out of bounds. Every
  island's own edges are measured, a stack's copies included (an edge coinciding exactly with another of its stack is
  stored once per tile, so a slit or seam only one copy has still counts).
  A seam's two sides within one island are not checked (they are the same island).
* **Flipped** (violet, hatched): the face's UVs wind clockwise, so the texture is mirrored on it (the same test as
  Select by Winding's Negative and the UV checker's Mark Flipped). Mirrored parts sharing UVs are flipped by design;
  the count says how many, the choice is the person's.
* **Out of bounds** (yellow, hatched): no allowed tile holds the island's whole box (0.00001 of slack, so a box on a
  tile edge may lie in either tile). Allowed tiles are the image's UDIM tiles when the editor shows a tiled image,
  otherwise 1001 (the 0 to 1 square). An island straddling two tiles is out of bounds even when both are allowed.

A face can have several problems; the overlay fills it with the first of overlap, too close, flipped, out of bounds
that is switched on, and every count includes it. The switches only choose what is drawn: every problem is always
measured (Too Close at the editor's texture size and mip levels). The editor inspects the faces it shows, as stock
Select Overlap does: not hidden, and without UV Sync Selection only the faces selected in the mesh.
``bpy_extras.uv_inspect`` inspects every face, hidden ones included by default (they are still in the texture).

How it stays fast
=================

Comparing every triangle with its neighbours costs most of the work on a dense mesh, so islands that provably overlap
nothing skip it (``uv_inspect_overlap.cc``):

* An island is *clean* when every join inside it cancels: exact, between two faces only, walking the edge in
  opposite directions (a join within the connect limit, a third face on the edge or two faces walking it the same
  way need not cancel), no face's ring crosses itself, all its triangles share its orientation, its boundary edges neither cross nor touch except consecutive ones at their
  shared point, they chain into loops unambiguously and exactly one loop winds with the island (the outer one; holes
  wind against it). Every point is then covered as many times as the boundary winds around it, at most once,
  so a clean island cannot overlap itself.
* Two clean islands can overlap only where their boundaries meet, or where a boundary loop of one lies inside the
  other (two regions whose boundaries never meet are disjoint or nested), so a loop's first point inside the other's
  box marks the pair. An island that is not clean marks every island whose box meets its box.
* Only marked islands are triangulated into the search tree, and of a clean marked island only the triangles that
  meet a partner's box (an island with more than 32 partners asks a box tree per triangle, so the list stays
  bounded). Each triangle probes the tree and stops at its first real overlap. An exact copy shares its
  representative's boundary, box and triangles (same geometry, same triangulation): its faces are paired one to one
  with the representative's equal faces, are not searched for, and take their own counterpart's overlap verdict
  (whatever overlaps the representative's face overlaps the copy's); padding is searched once per distinct edge, and
  equal edges (a copy's boundary can still differ, such as a slit) share the verdict. A thousand exact
  copies cost about what one does; a copy that matches only within the tolerance keeps its own geometry and is
  searched for, since it can meet a third island its representative does not. Padding distances are computed in
  double precision in one fixed order, so an edge and its reversed copy always agree.
* Too-close pairs use the islands' boundary edges only, in a tree inflated by half the gap, and stop at the first
  violation per edge.

Measured with the GTest harness (``GEO_uv_inspect_test.cc``, ``dense_*`` tests; release build of the geometry module,
Mac 1 M4 Pro under its usual lane load, 2026-12-01; whole analysis, best of three where marked):

========================================================== ========= =========== ==========
Layout                                                     Faces     Islands     Time
========================================================== ========= =========== ==========
Two 512 x 512 grids and a 64 x 64 grid on top of one       528,384   3           25 ms
Two 512 x 512 grids and a 16 x 16 grid on a corner         524,544   3           23-37 ms
One 512 x 512 grid with a fold (every triangle checked)    262,144   1           114 ms
160,000 one-face islands, all closer than the gap          160,000   160,000     316 ms
100,000 random quads, nearly all overlapping               100,000   100,000     476 ms
========================================================== ========= =========== ==========

Before the clean-island proof, the first row took 315 ms (295 ms of it the overlap stage). Layouts of very many tiny
islands are the slow case: most of their time is per-island setup and building the search trees (large trees build
in parallel). On the Linux build VM at 9d985de2e4a the last three rows took 59 ms, 190 ms and 223 ms.

When it is computed
===================

The overlay is drawn by the overlay engine (``overlay_uv_inspect.hh``) from ``ed::uv_inspect::for_space``
(``editors/uvedit/uvedit_inspect_cache.cc``), one cache per UV editor:

* Each redraw compares a key: the editor's padding and tiles, UV Sync Selection and, without it, the count of mesh
  selection updates (``BKE_mesh_select_update_count``: face selection changes the faces the editor shows), and per
  edited object the original object, its edit mesh, its UV map and when its geometry was last evaluated
  (``ObjectRuntime::last_update_geometry``). UV selection, panning and zooming cost one comparison; switching a
  problem on or off is a push constant.
* A new key reads the meshes on the drawing thread and hashes what it read. The same hash (only 3D positions moved)
  keeps the result. Otherwise the analysis runs on a worker thread while the editor shows the previous result. A
  main-thread timer watches the worker (registered whenever a worker runs, and kept across a file load that keeps the
  editor); when it is done it publishes the result and sends the image editors a redraw notifier, so an idle editor
  shows it. A newer key cancels a worker still making an older result (the analysis stops at its next stage or
  chunk, and a result asked to stop is never shown, even if it finished), and the next redraw starts the new one;
  closing the editor cancels and joins its worker. Every stage checks for a cancel within its loops: the overlap
  stage before every tree query (each capped at 65,536 visits), padding before every probe (its queries share one
  capped budget), trees at every node while they are built, the statistics, stacks, triangles, counts and the
  triangle list every 4,096 items, and the editor's draw buffers every 4,096 triangles. On the 1M-face layouts
  measured, the analysis returns within 90 ms of a cancel (``DISABLED_cancel_latency_sweep``: the largest, over 40
  moments of a run, of the least of three tries; the editor's draw-buffer copy is timed apart and checks every
  4,096 triangles; see Limits). Drawing with no next redraw (offscreen) analyses in place.
* Results belong to the open document: an editor kept across a file load (Load UI off) drops the previous document's
  result and counts at once, a worker of that document is never published, and with no edit mesh (Object Mode, an
  empty file) the editor makes its empty result in the same frame: current zeros, nothing drawn.
* While a transform runs, a layout whose reading took longer than 4 ms is not read again until it ends, and an
  outdated result is not drawn while UVs are dragged (it would lag behind them).
* The pass uploads the flagged faces' triangles once per result; nothing else is drawn or requested while it is off.

Controls
========

* UV editor > **Overlays** > **UV Inspection** (``IMAGE_PT_overlay_uv_inspect``): the toggle in its header; a row per
  problem with its switch, its count and a select button (``uv.inspect_select`` with that type); Texture Size and Mip
  Levels with the gap they make in pixels; Opacity; the islands and stacks found, and "(updating)" while the counts
  are not yet those of the layout the editor last asked for (``inspect_is_current`` false).
* UV editor > **Select** > **Select All by Trait** > **Inspection**: ``uv.inspect_select`` (Select Inspected), one
  type per item. Its ``type`` takes any set of ``OVERLAP``, ``PADDING``, ``FLIPPED``, ``BOUNDS``; ``extend`` keeps the
  current selection; ``texture_size`` and ``mips`` default to the editor's settings. It selects only faces the editor
  shows and reports the counts.
* Chat bar :menuselection:`+ --> Inspect --> UV Inspection` (``angelo.uv_inspect``): turns the overlay on in the
  window's largest UV editor, or switches to the UV Editing workspace and turns it on there. From Director it first asks
  for Manual mode as Director's mode menu does (without changing the startup preference), and asks for UV Editing once
  the layout has settled (Director's restore and the chat dock it may open); if no UV editor shows within fifteen seconds, the chat says so.
* Settings: ``SpaceUVEditor.show_inspect``, ``inspect_overlap``, ``inspect_padding``, ``inspect_flipped``,
  ``inspect_bounds``, ``inspect_texture_size`` (1024), ``inspect_mips`` (4), ``inspect_opacity`` (0.6), stored per
  editor in ``SpaceImage.uv_inspect`` (``SpaceImageUVInspect``); older files get the defaults in versioning
  (``version_angelo_uv_inspect_defaults``, keyed on the member). Read-only counts:
  ``inspect_faces``, ``inspect_islands``, ``inspect_stacked_islands``, ``inspect_{overlap,padding,flipped,bounds}_faces``
  and ``_islands``, ``inspect_is_current``: as the overlay last finished them (0 before it has).
* All text is in Angelo's catalogues (20 languages).

Scripts and the agent
=====================

``bpy_extras.uv_inspect.inspect(objects, *, uv_map="", texture_size=1024, mips=4, tiles=None, include_hidden=True,
face_limit=0)`` runs the same analysis on the main thread over the given mesh objects as one texture set (other
object types in ``objects``, such as a scene's cameras, lights and empties, are skipped: never counted in
``objects_without_uv_map`` nor listed; ``mips=-1`` skips the padding check) and returns ``faces``, ``islands``, ``stacked_islands``, ``objects_without_uv_map``,
``gap_px``, ``milliseconds`` and ``overlap``, ``padding``, ``flipped``, ``out_of_bounds`` as ``{faces, islands}``;
``face_limit`` adds face indices per object and problem. It wraps the native ``_bpy._angelo_uv_inspect``. The agent's
feature guide (``feature_guide_scene``, entry ``uv_inspect``) teaches the call; the agent does not switch the
person's overlay.

Limits
======

* The overlay inspects the meshes in Edit Mode; the editor's Object Mode UV display is not inspected.
* Overlap is judged per pair of triangles with the tolerance: a sliver thinner than about twice the tolerance that
  lies across an edge between two triangles of a face can stay below the tolerance against each and is not reported.
* Copies that match only within the tolerance are paired within a budget per pair of islands: at most 16 stored
  candidates per face plus 4,096 in all, and at most 64 steps (candidates tried, corners compared, search steps) per
  corner of the two islands plus 65,536, counted inside every comparison. Where
  thousands of faces lie on one spot within the tolerance, the budget runs out and the copies are reported as
  overlapping (they do overlap; only their being intentional is not recognised). Exact copies pair unless a hash
  collision interleaves an unequal ring, in which case each exact comparison stops at 64 steps per corner of the two
  islands plus 65,536, and at most 16 distinct classes per signature are tried (classes whose island signatures
  collide, even where their faces' hashes differ): a copy left out of its class can
  still stack by near matching, else it is reported as overlapping.
* Joining near copies into stacks has one more budget, after exact classes are found: candidates visited, cell
  lookups and comparison steps together, 256 per face of all islands plus 2^22. A layout with tens of thousands of
  unrelated islands sharing one centroid (concentric squares) can spend it, and the islands not yet verified are then
  reported as overlapping rather than stacked. ``stack_work_steps`` (for tests and diagnostics) counts all of stack
  detection, exact classes included.
* A near copy joins a stack only within half the tolerance of the stack's representative (so that any two members
  are within the tolerance of each other): a copy between half and the whole tolerance from the representative is
  reported as overlapping it.
* Some single steps are not interrupted by a cancel: two whole-array sorts (the islands' stack keys and the
  boundary segments' starts), a tree's first pass over all its boxes, and one face's triangulation. On a seam-heavy
  atlas of a million one-face islands they are the longest wait, about 90 ms on the Linux build VM (other 1M-face
  layouts: under 25 ms); a single face of a hundred thousand corners collapsed onto one point takes longer.
* Joining faces around one mesh edge compares only distinct UVs whose two ends fall in neighbouring cells (twice the
  limit wide): many distinct UVs crowded within a few ten-thousandths of each other at both ends of one edge still
  cost a comparison per pair, but the work is polled for cancellation every 1,024 steps.
* The overlap stage's searches (boundaries meeting, containment, the islands an unclean island may touch, each
  island's partners, which triangles to probe, and the triangle probes) visit a tree of boxes, and every node and
  candidate visited counts. A search enters only the parts of the tree its own shape reaches (a triangle or edge
  tested against each box, not its bounding box), so a large diagonal face does not walk the islands packed beside
  it. Every search may make 1,024 visits of its own, so one that needs no more is never cut short by a crowded part
  elsewhere; past that it draws on its step's shared allowance (1,024 per search plus 2^24), up to 65,536 in all, so
  in a layout with a pathological crowd another search that needs more than its floor can be cut short once the crowd
  has spent the allowance. A representative's warning from a search cut short this way is also its exact copies'. Ordinary layouts stay far below (a search makes a few dozen visits). A search cut short
  takes the safe side: its
  island is treated as one that may overlap itself, every island is made active, or a triangle is probed. A triangle
  probe cut short reports its face as overlapping, so a layout where thousands of separate triangles' boxes meet at
  one spot (thousands of long thin diagonal strips, or thousands of near copies stacked on one spot, alone or with
  other islands touching them) can show overlaps that are not there. Padding searches look only at other stacks'
  edges in the same tile, so an island's own edges and other tiles' never spend them; one cut short reports its face
  as too close. ``overlap_work_visits`` counts the visits (GTests
  ``activation_with_many_rejected_candidates_stays_within_its_budget``,
  ``a_disjoint_stack_of_near_copies_is_not_probed_once_every_island_is_active``).
* Padding is decided exactly for ordinary texture sizes; at texture sizes above about one million pixels (a gap of a
  millionth of a tile or less) rounding can miss a pair just inside the gap, and a positive infinite gap flags every
  eligible pair while a NaN gap skips padding.
* A face whose UVs have no area (collapsed to a point or a line) covers nothing, so it is never an overlap; the UV
  checker's Stretch pattern shows it.
* Out of bounds judges islands by their box, so an island whose UVs leave the tile only at a corner of the box
  counts whole.

Validation
==========

* GTests: ``source/blender/geometry/tests/GEO_uv_inspect_test.cc``: every category, touching, stacked, mirrored and
  folded cases, concave faces, hidden faces, several meshes, and held-out random layouts (rotated quads and multi-face
  islands, seeds the code was not developed on) against brute-force references; timing prints for the table above.
  ``GEO_uv_inspect_edges_test.cc``: the edge join against every pair compared on random edges (equal, near and
  distinct UVs, signed zeros, both directions) and on random raw meshes (a face using an edge twice, an edge from a
  vertex to itself), O(k log k) work on an edge 40,000 faces share (equal UVs, spread, one end shared), and a cancel
  within 1,024 steps while sorting and while comparing.
  ``GEO_uv_inspect_cancel_test.cc``: cancelling the analysis of such an edge, before and while it runs, returns
  at once (public API only, so it measures any version); ``DISABLED_cancel_latency_sweep`` (run with
  ``--gtest_also_run_disabled_tests``) raises the cancel at 40 moments across whole runs of 1M-face layouts and the
  fans and prints the worst time to return, and the draw-buffer copy.
* Host: ``tests/python/angelo_agent/test_native_uv_inspect.py`` (DNA layout and versioning, RNA, the overlay's wiring
  and zero cost while off, the cache key, the operator and menus, the Python module, the + menu row, the guide entry,
  the catalogues).
* In the app: ``test_blender_uv_inspect.py`` (background: counts through ``bpy_extras.uv_inspect`` and Select
  Inspected on real meshes; a mesh with a camera, light, empty and curve gives the mesh's own results) and ``test_blender_uv_inspect_gui.py`` (the overlay in the UV editor: counts against
  the API, pixels against the overlay hidden, an idle editor drawing a new result by itself, Select Inspected, a
  160,000-face grid, closing an editor while its worker runs, and a start-up reload with Load UI off while one runs).
