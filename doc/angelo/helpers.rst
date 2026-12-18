.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#############
Quick Helpers
#############

The small, everyday helpers modellers reach for dozens of times a session, built into Angelo, with a wheel to reach
them in one gesture. Stock Blender has pieces of some of them (Set Origin, Align Objects, Merge by Distance, local
view, Save Incremental) but not resting an object on what is below it, distributing with equal gaps, mirroring across
another object in one step or a clean-up that reports what it fixed. Quick Helpers ships in Angelo 2.3.0.

The set was chosen from what public tutorials and the Blender manual's own questions show people doing by hand most
often: placing objects on a floor or a table, moving origins to the bottom for snapping and scaling, lining objects
up and spacing them, mirroring parts across a centre object, cleaning imported and generated meshes, and keeping
numbered saves. Angelo's operation telemetry, where people opt in, is the next source for adding to it. Names, the
wheel's layout and its key are Angelo's own.

The helpers
===========

Scene edits use Undo-enabled operators (``helpers_ui``). The agent can call the same operators from a reviewed script.
Save Version writes files that persist when you Undo scene changes.

``angelo.set_down`` (Set Down)
  Each selected assembly moves straight down to its first contact, or up out of a surface it intersects or a solid
  that contains it. The floor at Z 0 is used when the footprint has no surface below it.
  Set Down measures evaluated mesh geometry, including descendants, modifiers and viewport instances. It tests the
  overlapping projections of the triangles (``helpers_contact``), including vertices over faces in both directions
  and projected edge crossings. Side-only contact at a flush wall lets the assembly slide vertically. The solid
  containment test indexes the bounds of closed connected components, whose undirected edges each have two incident
  faces. At each query point it counts crossings only for shells whose bounds contain that point. Shells that touch
  or whose surfaces cross form separate nesting chains, whatever their vertex order. Each chain alternates between
  solid and cavity. The point is material if any innermost containing shell is solid along any of its enclosing
  chains, so a shell can contribute an island even when it encloses a cavity in another solid. A single nested chain
  takes a count and one boundary test per consecutive pair. Intersecting shells are compared on demand among the
  shells containing the point. The test works with mixed or inward winding and negative scale. Hidden supports are
  ignored. Geometry without a support surface is skipped and reported.
  The full batch is planned before the first edit. The lowest assembly settles first and can then support the next
  one. The search uses projected bounds and height ranges per tree cell and triangle to prune each vertical sweep.
  A common slope can tighten the drop bound for parallel surfaces. Contact spans stream in bounded batches.
  Clearance merges connected intervals and queries the remaining height band again if there are too many disjoint
  intervals to keep. The operator verifies translations and support geometry after the edit. An assembly needs
  evaluated geometry. ``support="FLOOR"`` uses Z 0 directly.
  ``origin_to_bottom`` places the root's origin at the center of the assembly's underside using Place Origin's
  eligibility rules.
``angelo.place_origin`` (Place Origin)
  The origin goes to ``BOTTOM`` (the middle of the world-space underside), ``CENTER`` (the world bounds' centre),
  ``SELECTION`` (the selected points' centre, from Edit Mode), ``CURSOR`` or ``WORLD``, without moving the geometry or
  the object's children in the world. It supports editable single-user meshes and non-instancing empties with
  ordinary object parenting. Every mesh in a Selected Points batch needs selected vertices. Shared meshes,
  origin-dependent modifier stacks, and dependencies such as constraints targeting a changed origin refuse the
  batch. The operator checks translated mesh and shape-key coordinates at Blender's float32 storage precision.
  It also checks float32 evaluation at partial poses and refuses the move if a sampled motion disappears or reverses.
  For relative keys it adds the weighted difference from the reference to Basis, including any vertex group mask.
  It samples the current value, the slider limits and interior weights. For absolute keys it samples interpolation
  between consecutive frames in eighths and at the current evaluation time. Both translated coordinates contribute
  to the ordinary rounding allowance for stored key differences. In Edit Mode
  it uses the same edit-set preflight and restoration as Tidy Mesh. It compares evaluated geometry in the original
  mode and verifies the children's transforms after the edit.
``angelo.line_up`` (Line Up)
  Moves each selected assembly (the active target stays) so its side (``anchor``: lowest, center, highest, or its origin)
  meets the target's side (``anchor_to``; lowest to highest on Z alone puts it on top) on the chosen axes. The target
  is the active object, the 3D cursor or the world origin. When the active object is the target, its ancestors stay
  fixed too. Bounds include geometric descendants and evaluated instances. Cameras, lights and other objects
  without geometry supply no corners. An assembly made only of such objects can use its root origin. A selected
  child of the target can line up as its own assembly, and a child already carried by a moving parent travels
  with that parent. ``rotation`` and ``scale`` first take the active object's world rotation or scale. With no axis,
  only those transforms change.
``angelo.distribute`` (Distribute)
  Spreads three or more assemblies along an axis between the outermost two, with equal empty space between neighbours
  (``GAPS``, for assemblies of different sizes) or evenly spaced sides or origins. When the assemblies overfill the
  span, it keeps the end centers and object order, spaces the centers evenly, and reports the fallback.
``angelo.mirror_across`` (Mirror Across)
  Mirrors across the active object's local coordinate plane, or across a world-axis plane through the cursor or
  world origin. ``AUTO`` uses the active object when others are selected, else the world origin. Both methods
  negate the chosen coordinate in the center's frame, including when the active frame is sheared. ``LIVE`` adds
  a Mirror modifier referencing the center and creates a Mirror Centre empty for the cursor or world origin.
  ``COPY`` creates an unparented mesh object with a positive world determinant. It transforms the mesh and its
  shape keys into that frame and reverses faces if the local transform reverses winding. Each source must be a
  mesh without children, modifier stacks or driven shape keys. Select meshes without children to mirror separately,
  or use Live Mirror on the parent.
``angelo.tidy_mesh`` (Tidy Mesh)
  Merge compatible points closer than ``distance`` in world metres (default 0.1 mm), dissolve degenerates and
  redundant straight-side points, remove duplicate faces, and turn faces consistently outward. For a nonuniform
  transform the weld search converts metres exactly, decides invertibility from the exact determinant, and indexes
  local points in cells sized from the inverse transform. It bounds error in the double-precision distance calculation
  and compares against the exact converted cutoff when rounding can change the decision. Welding checks shape keys,
  weights, attributes and incident faces. UV islands keep their own corners on surviving faces. Marked edges
  survive, and a straight-side point must also be redundant in every shape key and UV map. The thin-face dissolve
  uses the world metric on plain geometry. Meshes with authored data use a compatible short-edge collapse.
  Loose edges and points stay by default. ``loose=True`` removes them from meshes with faces.
  Tidy preflights the entire batch. Shared meshes, indexed bindings (such as hooks, vertex parents or bound Surface
  Deform) and unsupported attributes refuse the batch with a reason. By default (``clear_custom_normals=True``), Tidy
  clears custom split normals whenever cleanup modifies a mesh — marking edges where custom normals disagree as sharp
  so hard-surface creases survive — while leaving custom normals untouched on meshes with no changes (including
  unselected members in multi-object Edit Mode). Pass ``clear_custom_normals=False`` to refuse any mesh carrying custom
  normals instead. Targets must be in the current scene and view layer. Edit Mode
  further restricts cleanup to selected geometry in the current edit set.
  Tidy prepares detached BMeshes and restores the original mode and edit set after writing. Before leaving Edit
  Mode it checks whether the whole set can re-enter using view-layer visibility or the invoking viewport. The
  view-layer route preserves edit members hidden by the invoking view's Local View or Local Collections. If neither
  context can restore the set, the helper refuses before leaving Edit Mode. A failed write restores earlier meshes.
``angelo.add_modifier`` (Add Modifier)
  Adds the modifier to every selected mesh. Bevel uses 1% of the largest evaluated world extent, with a 30° angle
  limit and hardened normals. Solidify uses 2%. Each converts the world distance to local units by the greatest
  stretch in the object's transform. With non-uniform scale or shear, a local distance reaches the requested
  world size along that direction. Solidify refuses a transform that collapses world-space thickness. Smooth by
  Angle uses Blender's own operator and checks its poll before running.
``angelo.save_version`` (Save Version)
  Saves the working file and writes the numbered version through Angelo's native pre-``save_post`` copy hook
  (``_bpy._angelo_saved.write_version_copy``) with relative path remapping, matching compression and thumbnail, and no
  save callbacks (falling back to Blender's Save As Copy only on binaries without the hook). The UI
  invokes Blender's Save. An ordinary save keeps the working file's compression and the numbered copy inherits
  it. It never shows Blender's question about unsaved images (that prompt's "save the blend alone" leaves them
  unsaved, so it would come back on every Save Version). Unsaved images then follow Preferences > Save & Load > Save
  Modified Images as a scripted save does: with Always they are saved, otherwise they stay unsaved; File > Save still
  asks. A native confirmation that clears once the file is saved (a file from a newer Blender, a view or color space
  missing from the active configuration, a restored scene) is Blender's own popup. Blender numbers each save question
  and binds that number, the document generation, and the destination path to its own popup or operator
  (``WindowManager.angelo_save_question``, ``angelo_save_answer``): Save As to a different destination or loading
  another document invalidates open overwrite and restored-scene popups and their questions. Requests stay keyed by
  question number so opening Save Version in two windows preserves both until approval, cancellation, or document
  invalidation. When the approved save of Save Version's own question writes the working file, the numbered copy is
  written from that exact saved state before ``save_post`` handlers run (``_bpy._angelo_saved.write_version_copy``),
  with no second write of the working file (so the original's ``.blend1`` backup survives), and its result reaches the
  status bar (``helpers_save_continue``, ``angelo.save_version_publish``). Cancel, Save As from the popup, another
  window's prompt, a nested Save Copy in ``save_pre``, a later File > Save (its own question, or none), opening a file
  and a second Save Version never misattribute or lose a still-open popup's request. The one that comes back on every save, a
  project OpenColorIO configuration that failed to load
  (``is_failed_opencolorio_config``, kept by Blender after saves), is refused from the interface before anything is
  written, with what reloads it (restore it, restart Angelo) and that File > Save still saves the file.
  Asset-edit files require saving to a new file first.
  Scripts using ``EXEC_DEFAULT`` use Blender's direct Save execute path.

  The temporary copy and its final name share the same directory, so carried relative library, media, explicit cache
  and output paths resolve from the version's folder. Render paths, compositor output directories and explicit
  cache settings are written as absolute paths in the copy. Explicit Geometry Nodes bake paths, including per-node
  overrides, expand the working file's built-in ``{blend_name}``, ``{blend_dir}`` and their ``_lib`` forms before
  copying. Project variables have precedence over those built-ins, and their tokens stay in the version's template.
  A project filepath variable can supply the leading ``//``. The copy anchors that path to the working directory.
  A disk bake on a linked object can keep a path based on its own library. A linked bake using the built-in main
  file name or directory refuses the save because the helper cannot rewrite the linked setting.
  The helper refuses a versions folder that is a symbolic link or junction. A completed copy is published as
  "<name> versions/<name> v001.blend" using an exclusive hard link.
  An occupied number stays intact and the helper tries the next one. A failed save leaves no numbered version.
  The working file keeps its name. On an unsaved file the helper asks you to save it first.
``angelo.collect`` (New Collection) and ``angelo.solo_collection`` (Solo Collection)
  Collect moves current-scene memberships to a new collection under the active object's collection in that scene.
  It preflights all affected collections, including the parent. Linked collections, overrides, importer-owned
  collections, collections shared with another scene and collections used as data refuse the move. The reason names
  the affected collection and, for a data dependency, its user. Instances of an ancestor collection and modifier
  or physics collection targets also count. Solo uses the active object's collection in the current view layer
  and hides other branches plus direct objects in the target's ancestors throughout that layer. Run it again to
  restore the visibility changes it made, including entries renamed while Solo was active.

Copy Materials and Copy Modifiers are Blender's own Link/Transfer Data; Focus is Blender's local view without zooming
(``frame_selected`` off), so a person keeps their view.

Limits
======

Blender still derives implicit simulation-cache directories from the open file's name. Explicit disk bake paths
retain their working-file resolution as described above.

The native version-copy hook (and Blender's Save As Copy on fallback builds) writes by pathname. If another process
(or a script callback on the Save As Copy fallback path) replaces the versions directory mid-write, the helper refuses
to publish a numbered entry when it detects the replacement; a stray ``.angelo-version-<id>.blend`` may remain at the
redirected location.

Known limits (constructed corners, maintainer scope ruling 12-04; each is a deliberately built input, not normal use):

* On its uniform-scale path, Tidy Mesh uses Blender's own Merge by Distance: it decides at float32 precision and a
  scale uniform to one part in eight million counts as uniform, exactly as the editor's Merge by Distance does. A
  chain of points each within the distance of the next is not one cluster: four points 0.75 × the distance apart can
  keep more than one survivor.
  Native Merge by Distance searches around a seed and keeps a survivor near the cluster's centre, so a point can weld
  to a survivor farther away than the distance; and with an almost uniform scale the search radius divides by the
  largest stretch, so a pair just inside the world-space distance along a shorter axis can stay unwelded.
* Tidy Mesh's dissolve step stores each island's coordinates in float32 about the island's own centre: within one
  connected mesh hundreds of metres across, an edge under a millimetre far from that centre can weld or stay against
  the exact distance. Under transforms with stretches near 2^30 against 2^-20 an edge can weld or stay against the
  exact metric, and a scale whose determinant underflows float32 (such as 2^-80 on two axes) refuses the whole
  batch.
* Place Origin samples key motion at the key values and eighths between them, each key alone, and lets float32
  rounding take a thousandth of how far a vertex moves in its key. With the origin far away the coarser float32 steps
  there can still flatten motion between samples, reduce a sampled pose's amplitude while keeping its direction (for
  example, a 19.5 mm relative key rebased to 2^15 m can drop its half pose from 9.8 mm to 7.8 mm), or flatten a blend
  of several keys that each pass alone: about 8 mm and 12 mm for the reviews' 2^18 m (262 km) examples. The loss
  follows float32's steps there, which double at each power of two of the distance from the origin. On cubic absolute
  keys the old-frame rounding estimate uses already-rounded polynomial weights, where cancellation can underestimate
  rounding.
* Set Down decides vertex-to-face contact from float64 world and PCA-oriented bounds with vectorized float64 plane
  and triangle-OBB rejection before exact float64 edge distances,
  plane distance, and projected 2D edge orientations against float64 roundoff scaled by world coordinate magnitude
  (so represented clearances and genuine contact on axis-aligned, sloped, skinny, or degenerate CAD faces survive
  translation, though an unrelated extreme translation can still absorb an extremely small represented gap near
  float64 roundoff). Two surfaces that meet only along edge interiors, or overlap in a shared plane, with no vertex of
  either on the other, still rely on Blender's float32 BVH overlap list and can be missed: they read as nested, so a
  prop can drop into a touching solid as though it were a cavity. A support of thousands of nested shells that one
  crossing shell intersects costs time quadratic in their number, and two densely corrugated shells that cross make
  Blender list every intersecting triangle pair at once: Set Down can stall or run out of memory.
* Save Version's native overwrite-popup invalidation compares canonical paths with Blender's normalized path comparator
  (``BLI_path_cmp_normalized``), which treats ``\`` as a path separator: on POSIX, a filename containing a literal
  backslash (such as ``Parts\Assembly.blend``) and the corresponding subdirectory path (``Parts/Assembly.blend``) compare
  as equal, so Save As between those two spellings does not invalidate an open overwrite popup in another window.

The wheel
=========

``angelo.helper_wheel`` (``helper_wheel``; contents and geometry in ``helper_wheel_spec``), Angelo's own radial menu
drawn in the card palette (``ui_tokens``) over the 3D view. **Shift+Q** opens it at the pointer; chat bar
:menuselection:`+ --> Model --> Quick Helpers` and F3 open it in the middle of the largest 3D view. Up to eight choices
sit on a ring, the first straight up and the rest clockwise. Hold the keys, point at a pill and let go to run it.
Let go off the pills and it stays open for a click. Hover and clicks use the pill rectangles, and empty space between
them leaves the wheel open. Keys 1–8 choose by place. A choice with a chevron opens its own wheel
in the same place (Origin, Line Up, Mirror Across, Add Modifier, Organize). Backspace, right click, Esc or a click on
the radial hub goes back, then closes. Each invocation belongs to the 3D view region and window where it opened. Leaving
the region dismisses it and passes input to the editor under the pointer. When opened from the chat, you can move
the pointer to the view first. An outside click or release of the invoking key dismisses the wheel. Focus loss and
editor or document changes retire its draw handler and timer. The chosen operator runs in the owning view.

Each pill shows its number (its key) before its label. A hint under the wheel says what the pointed-at choice does
(its operator description, a shortcut description, or the inner wheel's choices in the language's list order),
why a dimmed choice cannot run, or how to choose. The Angelo choices use the same input preflight as the
operators, including selected vertices, independent movement roots and Blender's Smooth by Angle poll. Evaluation
and save failures are reported by the operators. The arrow keys and Tab (Shift+Tab back) show a focus ring and
move among choices. Return or Space runs the focused choice. The wheel fades and grows in over
``ui_tokens.MOTION_FAST``, follows the
light or dark theme (``ui_tokens.themed``), and draws text right to left where the language reads that way.

The ring grows to fit long labels and can shrink to half the interface scale to fit the viewport. The layout reserves
room for the hint and the viewport's bars. A view too short for the minimum ring gets compact numbered rows, picked
by clicking a pill or by keyboard. A view too small for all its choices shows a hint to enlarge it.

The key is registered in the add-on keyconfig's "3D View" keymap (``shortcuts.HELPER_WHEEL``), never in C, so a
keyconfig preset reload keeps it. Shift+Q is free in every Object, Edit Mesh and generic 3D view keymap of Blender's
default, left-click select, legacy and industry compatible keymaps; Grease Pencil's edit, sculpt, weight and vertex
paint modes keep it for multiframe editing, where the wheel does not open. The wheel is a holding tool
(``input_policy.HOLDING_TOOLS``): auto-save waits while it is open.

The agent
=========

The agent can call ``angelo.set_down``, ``angelo.place_origin``, ``angelo.line_up``, ``angelo.distribute``,
``angelo.mirror_across`` and ``angelo.tidy_mesh`` from a reviewed script. Pass ``objects`` as a JSON array of
names in the current scene and view layer. Names are applied once, in first-occurrence order. Omit the property
or pass ``[]`` to use the selection. ``null`` and other non-array values are refused. Line Up and Mirror Across
also accept ``active``, the name of the target or center in the same scene and view layer. An empty ``active``
uses the current active object.

Five scene-level declarations in ``helpers_ops`` describe these operations for the shared typed-operation pattern.
Their ``objects`` array has the same selection default and their optional ``active`` is a read handle. The
wrapped runner excludes scene-level declarations. COPY declares a new Object and Mesh. Its checks match the
requested sources, including the pre-edit selection when names are omitted, to created objects by reflected base
and key positions, connectivity and winding. The Tidy draft checks mesh identity, eligible defects and surface
coverage within the cleanup tolerance. Its defect snapshot records the distance it used. Place Origin also has the
separate typed ``origin_set`` operation.

The placement, alignment, mirror and modifier operators validate the batch before editing. Reports name the
object and reason for a refusal such as missing geometry, linked data, shared meshes, a locked transform channel or
a transform dependency. Translation checks location locks in the parent frame. Line Up's rotation or scale matching
requires unlocked channels because Blender decomposes the replacement matrix into the object's transform channels.

Validation
==========

* ``tests/python/angelo_agent/test_native_helpers_spec.py`` (host): origins, projected triangle contact and embedded
  clearance, grouping around a fixed target, order-preserving distribution, affine reflection, JSON arrays,
  straight-line points, repeated faces and version numbering.
* ``tests/python/angelo_agent/test_native_helper_wheel.py`` (host): every wheel well formed; picking by the animated
  pill rectangles; in all 21 languages at UI scales 1 and 2, no two pills touch, none covers the hub and each pill's
  middle picks it; the key and its registration.
* ``tests/python/angelo_agent/test_native_helpers_ops.py`` (host): the declarations register and map onto the
  operators' properties with the same defaults; each check passes a right result and names what is wrong otherwise.
* ``tests/python/angelo_agent/test_native_shortcuts.py``: Shift+Q takes nothing over the 3D view in any of Blender's
  keymaps.
* ``tests/python/angelo_agent/test_blender_helpers.py`` (Blender, background) checks geometric contact with a
  containment control, reflected point sets, signed volume and wheel and declaration properties. It also records
  the Set Down timing grid for the reviewed-script route and dense Tidy with authored UVs.
* ``tests/python/angelo_agent/test_blender_helpers_review.py`` (Blender, background): exact contact on a rotated
  concave ramp, negative-scale containment, nested instances, empty evaluated geometry, dependency and editability
  refusals, a fixed target in a parent chain, directional modifier refusals and keyed reflections, scene-local names
  and Undo, and evaluated world-space modifier widths and thicknesses.
* ``tests/python/angelo_agent/test_blender_helpers_data.py`` (Blender, background) covers deformations, UV islands and
  corners, edge marks, guide wires, custom normals, a reopened version with relative dependencies, failure
  injection and exclusive publication, collection identity, and the named-origin and translated-refusal routes.
* ``tests/python/angelo_agent/test_blender_helpers_r2_scene.py`` (Blender, background) checks side seams, mixed-winding
  shells, key deformation precision, Edit Mode Undo, assembly bounds, locks and COPY on runner snapshots. It records
  traced allocations for dense fans and elapsed time and narrow-phase batch sizes for 100,000 triangles per mesh
  on aligned grids and parallel or intersecting ramps.
* ``tests/python/angelo_agent/test_blender_helpers_r2_data.py`` (Blender, background) checks Tidy rollback in both
  modes, shared and bound mesh refusals, world distances across million-metre extents, Tidy on runner snapshots,
  reopened disk bakes with built-in and project variables, and functional collection users.
* ``tests/python/angelo_agent/test_blender_helpers_r5.py`` (Blender, background) checks exact metre cutoffs and tiny
  nonzero pivots, partial shape-key poses, and shells shared by two nesting chains. It records containment
  queries and shell predicate calls for 3,001 concentric boxes and 4,096 disjoint boxes in ``helpers-r5.json``.
* ``tests/python/angelo_agent/test_blender_helpers_r7.py`` (Blender, background) checks ordinary inputs the r7–r9
  reviews found misread: a CAD cavity 0.09 mm from its enclosure's end (axis-aligned and sheared sloped walls, at the
  origin and 1 km along Y) seats a prop on its floor, a 0.107 mm edge on a part 640 m away under X scale 1.75 survives
  the default Tidy while collapsed survivors and split vertices restore to their own island frame, and origin moves
  under Catmull-Rom, masked relative and linear absolute keys behave as specified.
* ``tests/python/angelo_agent/test_blender_helper_wheel.py`` (GUI) covers Shift+Q, Set Down with Undo, sub-wheels,
  hints, keyboard focus, the + menu row, a forced compact view, Edit Mode, the drawn Japanese inner-wheel hint
  and Arabic where translation is available, and Blender's light theme.
* ``tests/python/angelo_agent/test_blender_helper_wheel_context.py`` (GUI) checks pointer leave, clicks in empty
  space, outside click and release, dispatch against objects in separate windows, focus and editor loss, Solo from
  Local View, availability against actual refusals, and the edit set across view-layer and per-viewport visibility.
* ``tests/python/angelo_agent/test_blender_helpers_save_version_gui.py`` (GUI) clicks Cancel and Overwrite in Blender's
  Save dialog for newer-version working files (Overwrite saves the working file and then its numbered copy, with no
  second Save Version), the refusal before any write for a missing OpenColorIO configuration, and a compressed working
  file without a warning, checking the working and numbered files.
* ``tests/python/angelo_agent/test_blender_helper_tasks.py`` (background) exercises the live eval's ``helpers`` set in
  ``eval_helper_tasks.py`` with pre-edit surface and support area evidence, reference fixes and negative controls.
