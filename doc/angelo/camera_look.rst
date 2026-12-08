.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Lens and film look
==================

A camera's look in two parts, both Blender's own: the camera's settings (bokeh shape, focus breathing, f-stop) and
one compositor node group whose stages run in physical order. Both work with every render engine (Cycles and EEVEE)
on every GPU, and the node group runs live in the viewport compositor, so the look shows in the 3D view's camera and
the camera preview while it is set. Cycles' Custom (OSL) camera is not used for it: that camera renders only on the
CPU or with OptiX (no Metal, HIP, oneAPI or EEVEE), and NVIDIA drivers 590 to 609 fail with OSL on OptiX.

Status (shipped in 2.1.0): the models, stages and presets (``look_spec``), the node group builder
(``look_nodes``), applying and clearing a look (``look_system``), the operator and its row in the + menu's Render group
(``look_ui``), the Camera Look card (``look_card``) and the agent's operation (``look_ops``, registered through the
shared ``wrapped_ops``) are implemented and proven in the app (``test_blender_look``, and in Director Mode
``test_blender_look_card``).

Stages
------

``look_spec.ORDER``; each stage's values and ranges are ``look_spec.STAGES``. A stage a look leaves out is not built.

lens
  Barrel or pincushion distortion and lateral chromatic aberration (the Lens Distortion node's distortion and
  dispersion).
vignette
  Natural vignetting: the light reaching each point relative to the centre is cos^4 of its angle from the optical
  axis, computed from the camera's focal length and sensor (``natural_vignette``), so a wide lens darkens its corners
  more than a long one; ``amount`` blends it, ``mechanical`` adds the lens barrel's cut-off.
glare
  Bloom, streaks (the horizontal flare of anamorphic lenses) and ghosts, above a threshold (the Glare node).
halation
  Highlights scattered back through the film base: blurred, warm, added back.
film
  Exposure, white balance (colour management's own temperature and tint), contrast, saturation and faded blacks.
  Contrast is a power about scene-linear middle grey, ``0.18 * (v / 0.18) ** (1 + contrast)``
  (``look_spec.film_curve``): middle grey stays put and no value turns negative, so a dark shot keeps its colour at
  any contrast. (2.1.0 used the Color Correction node's contrast, which pivots on 0.5; in a scene-linear render that
  pushed the shadows below zero, and Documentary turned a moonlit frame red.) White balance renders the named
  temperature neutral, so a setting above Blender's 6,500 K warms the picture and one below cools it
  (``look_spec.white_balance_warms``): Warm Portrait balances at 8,700 K, Vintage at 7,700 K and Anamorphic at
  7,100 K. (2.1.0 had them below 6,500 K, which cooled the warm looks.)
grain
  Luminance noise sized as a share of the frame's height (``grain_pixels``), so a 4K render has the same grain as an
  HD one. At the grain stage it is in proportion to each pixel's light (``image * max(0, 1 + n * amount / 0.18)``,
  ``n`` from -1 to 1): ``amount`` is the grain at middle grey, and the grain-to-signal ratio of the scene-linear RGB
  leaving that stage is the same at every brightness, so darker pixels get less grain and brighter ones more; the
  stage keeps black at black and leaves alpha as it is. Above an amount of 0.18 the darkest grains are floored at
  zero, so a pixel never changes sign. Colour management runs after the compositor, and View exposure multiplies
  that RGB before the view transform and Look, so raising View exposure brightens grain and picture together and
  keeps the ratio the look made. Two renders whose RGB reaching View exposure differs only by its inverse scale (the
  same grain pattern and display settings) therefore display the same picture; a stage before the grain that adds
  light (the film's fade lifts black) is not scaled that way by the scene's lighting. RGB curves in colour management
  act on the display path before exposure, so a curve that lifts the blacks changes both the brightness and the
  grain of a compensated shot. (2.1.0 added a fixed scene-linear amount, which those raised with the picture: a
  dark shot graded up became pure grain.) A look applied before 2.2 keeps the grain nodes it was built with, also
  after the file is saved in 2.2, until the look is applied again, which rebuilds them. Apply it with the settings it
  was made with: the card opens with its defaults (Match Exposure off), and stage or camera overrides given to
  ``angelo.camera_look`` must be given again.

Camera
------

* Bokeh: ``aperture_blades``, ``aperture_rotation`` and ``aperture_ratio`` (above 1: the oval bokeh of anamorphic
  lenses); Cycles and EEVEE both read them.
* Focus breathing: the focal length follows the focus distance, ``f * (1 + k * f / (d - f))`` (thin-lens
  magnification times the lens's coefficient ``k``; ``breathing_lens``). It is a driver whose expression Blender
  evaluates without Python (``breathing_expression``: only arithmetic and ``clamp``), so it works with automatic
  script execution off; the focus distance is read in scene units.
* Exposure in stops (``exposure``; off unless asked): the film stage's exposure moves by the stops between the
  settings the scene's light is right for (``reference``: f-stop, shutter in seconds, ISO) and the camera's
  (``setting``: shutter and ISO, with the camera's own f-stop unless it names one, so exposure agrees with the depth
  of field), on top of the look's own film exposure (``look_spec.exposure_stops``). One stop is twice the light: f/4
  against a reference of f/8 at the same shutter and ISO is +2. A shift that would take the film's exposure past its
  range is refused before anything changes. The receipt and the scene's look state carry ``exposure_stops``. Blender
  lights scenes in its own units, so the reference is the person's or agent's statement of what the light was set
  for, not a measured value; the scene's lights are never changed.

Autofocus
---------

The camera's focus can follow the scene instead of a fixed distance, with no keyframes. Status: live autofocus in
2.2.0 (gap CL2 of the add-on parity audit), native; Bake Autofocus and Rack Time in 2.3.0, with the native sampler.

Modes (``CameraDOFSettings``; ``angelo.camera_autofocus`` sets them as one Undo step):

* **Surface Under Point** (``use_autofocus``): the nearest rendered surface under ``autofocus_point``, an offset from
  the frame's centre in shares of its width and height (-0.5 to 0.5; ``(0, 0)``, the default, is the centre).
* **Focus Object**: Blender's own Focus on Object (and Focus on Bone), unchanged.
* **Off**: the operator turns both off and sets the distance in focus at that moment as the camera's Focus Distance
  (keys or a driver on Focus Distance can change it, at once or later).
  Off does not predict what Blender's evaluators will play (``look_autofocus_anim``): mute, solo, the NLA on or off,
  Tweak Mode and what returns when it ends, and the path spellings Blender's resolver accepts made every prediction
  wrong in some case. It reads text instead: a setting counts as animated when any curve or driver that can reach it
  names the property in its path, whatever its state. That covers drivers, the active action, the action NLA Tweak
  Mode set aside and every strip's action on every track (muted, soloed or not, meta strips included), each through
  its assigned slot and on every animation layer (not only the active one, which is what editing and keying use), on
  the camera data and on each object that uses it. A path reaches an RNA property only through
  its identifier as written, so a path without that text cannot write it; nothing is resolved, so no add-on getter
  runs, and a quoted lookup key (``["use_autofocus"]``, a custom property) is not the member. Where
  ``use_autofocus`` is named, every mode (Surface Under Point and Focus Object write the toggle too) is refused,
  since keys or a driver could switch it again. Where ``focus_distance`` is named, Off still sets the distance in
  focus now and warns that the keys or driver can set the focus instead; where they already play at that frame the
  distance can change immediately. The agent's ``focus_held`` check reports the distance at that frame (failing with both
  distances where it moved) and a separate ``focus_distance_unkeyed`` check fails with that reason. The cost is a refusal or warning for animation
  that would not play now (a muted curve, say). Limit: animation of another datablock whose path runs through
  pointers into the camera (a scene action on ``camera.data.dof.use_autofocus``) is not read.

Older files read the new fields as zeros: autofocus off, the centre, no rack, so they render exactly as before.
A 2.2.0 file keeps its live autofocus and its point; only Rack Time, which it lacks, reads zero: SDNA's reconstruction
gives a member a file does not hold a zero by name, whatever the bytes of the padding it now occupies held (the field
fits the former padding, so the following fields keep their offsets). The GTest pins the zero state in memory; opening a file the base build saved (manual and focus-object cameras) and
rendering it in both builds is the lane's Mac 1 proof, pending until it records both build hashes, the read-back
distances and the render comparison in the gap lane's notes.

**One frame, one focus.** The focus of a frame is a function of that frame's evaluation alone: scrubbing, playback,
a still render, an animation render (whether or not the engine keeps its graph between frames) and a render farm
focus every frame identically. A rack (easing the focus between subjects over time) would need the frames before,
which those paths evaluate differently, so the rack time (``autofocus_rack_time``, seconds, 0 to 60) applies where it
can be exact: in the keys **Bake Autofocus** writes. The panel and the dialog say so beside the setting: "Rack time is
applied when you Bake Autofocus". There is no playback-only rack preview: a preview that differed from the render
would mislead (coordinator ruling, 2026-12-01).

How it is evaluated (``source/blender/blenkernel/intern/camera_autofocus.cc``): after every dependency graph
evaluation that changed anything (``DEG_evaluate_on_refresh`` and on frame change; one pass per graph, so each view
layer's viewport and each render have their own), every camera object in that graph whose camera asks gets a focus
distance, natively and without Python. A graph decides as it is built whether any of its cameras can use autofocus
(it asks, or the camera data's or camera object's animation can switch it on, by Off's text rule: a driver, or a
curve of its action, of the action NLA Tweak Mode set aside or of any NLA strip's action, in any state, whose path
names ``use_autofocus``); turning autofocus on or off, or adding such a curve or driver, rebuilds relations. Animated
lens or focus distance alone leaves it closed. In a graph where none can, the hook is one flag test (measured
against the base build; see Cost).

* The ray goes through the frame point exactly as the render's does: the camera's sensor, fit, lens shift and the
  scene's resolution and pixel aspect (``BKE_camera_params_compute_viewplane``), starting at the clip start and
  ending at the clip end; its direction comes from camera space, so a tiny clip start far from the origin keeps it.
  Orthographic rays are parallel. Only perspective and orthographic cameras map a frame point: a panoramic or Custom
  (OSL) camera uses its view axis for every point, and the panel says so (EEVEE has no panoramic depth of field).
* It is tested against the evaluated scene's object instances as the render engines iterate them
  (``DEG_OBJECT_ITER_FOR_RENDER_ENGINE_FLAGS``: instances included, hidden ones not), except the camera itself,
  objects with camera visibility off, objects whose own surface does not render (an instancer or particle emitter
  with Show Instancer off) and, where the scene renders with Cycles, instances of an object with camera visibility
  off and objects in an Indirect Only collection (holdouts excepted): Cycles' camera rays pass those, EEVEE reads the
  instance's own flag and draws Indirect Only collections, so with EEVEE they take focus. Cycles' Material Preview
  draws through EEVEE and the Solid view through Workbench, while the pass follows the scene's engine (a stated
  limit approved for 2.2.0). In a viewport in Edit or Sculpt Mode, hidden faces
  take no focus, as the solid and EEVEE viewports do not draw them; a render draws them and they do. Limits: a
  Cycles viewport in Edit Mode draws hidden faces, which still take no focus there; faces hidden inside a Multires
  sculpt's grids are not known to the mesh the pass reads and take focus. An object's bounds (an exact slab test) reject most rays
  before any triangle is read. A mesh whose geometry the evaluation did not change (static) is cast through its
  triangle BVH, built once and cached on the mesh for later frames; a mesh evaluated in this pass (it may deform
  every frame) is tested triangle by triangle in parallel, so it never pays for a tree it would rebuild each frame.
  Both paths are watertight (``isect_ray_tri_watertight_v3``: a ray through an edge two triangles share, or a
  vertex, hits one of them, so focus never flickers through a seam), and they agree: a ray leaning off an axis by
  less than the tree's traversal resolves (under ``2 * FLT_EPSILON`` per unit) is tested triangle by triangle, since
  the traversal would take it as exactly parallel and cull a box it grazes into.
* The surface is mesh triangles: hair curves, point clouds and volumes take no focus, and a transparent card focuses
  like an opaque one. Local View and local collections are a 3D view's own filters, not the graph's, so a viewport
  in Local View still focuses on what the graph shows.
* The focus distance is the hit's depth along the camera's view axis, as Focus on Object measures it (the focal
  plane is perpendicular to that axis in Cycles and EEVEE). With no surface under the point within the clip range
  (sky, empty frame) the camera's Focus Distance is used (the field stays editable for it) and
  ``angelo_autofocus_missed`` is true. Stereo views share the centre camera's distance.

Readers: the result is on the evaluated camera object only, never written to the original (whatever the caller's
write-back mode). ``BKE_camera_object_dof_distance`` returns it (EEVEE, Workbench, Grease Pencil and the camera's
limits overlay), and Cycles' focal distance reads it while autofocus is on. Each reader resolves the camera through
its own graph: Cycles' camera view (a view not locked to the scene camera names the original object), Workbench and
Grease Pencil look up the evaluated camera, as EEVEE does. So Cycles and EEVEE focus at the same depth on the same
surface; which surface that is follows the scene's render engine, since the engines' camera rays meet different
surfaces (an instance of an object with camera visibility off, an Indirect Only collection: above). Motion blur:
Cycles focuses a blurred frame at its centre's distance, EEVEE at each step's, as both already do with Focus on
Object. Python reads the evaluated object: ``Object.angelo_focus_distance`` (the distance in focus) and
``angelo_autofocus_missed``; the Properties panel reads the view layer's evaluated camera. Each view layer's graph
focuses on what it shows, so one camera in two view layers can focus differently in each.

The result is for reads after evaluation. Inside the evaluation, before the pass, the camera's own focus is what
Geometry Nodes' Camera Info and focus breathing's driver read (a reader inside the graph whose geometry the pass measures
would make the ray depend on its own result); Camera Info's Focus Distance is the focus object's or the camera's.
``Object.angelo_focus_distance`` and ``angelo_autofocus_missed`` are reserved for reads after evaluation: a driver
that reads them inside the evaluation gets whatever the graph last held (a retained graph's previous result, a fresh
graph's camera distance), a stated limit approved for 2.2.0; drive from the camera's Focus Distance.
The compositor's Defocus node in a final render reads the camera from the compositing graph, which holds no render
geometry, so it uses the camera's Focus Distance too.

**Bake Autofocus** (``angelo.camera_autofocus_bake``, ``look_autofocus_bake``; the panel's button keys the camera
it shows) samples the scene's frame range (or Start to End with Scene Range off) in order in a temporary dependency
graph of the active view layer, built and evaluated as the viewport evaluates it (``Scene.angelo_autofocus_sample``,
native, ``bke::camera_autofocus::sample``). That graph is never the active one, so its animation is never written back
to original data: no value the person set, keyed or not, on any object is replaced by the sampling. As a render does
for each frame, the scene's own frame, sub-frame and marker camera are set to each sample's while that sample
evaluates, since time-dependent evaluation (a Build modifier, Scene Time, constraints and drivers that follow the
scene camera) reads them; the graph is given the full frame, so the evaluated scene holds the sample's sub-frame too.
They are put back before Bake continues, with the scene's recalculation tags (a marker cut tags only the temporary
graph, whose rebuilt relations are judged again). The Sequencer's pending temporary frame of every scene the graph
evaluates (a Scene strip's source included) is held aside while sampling, so no sample drops it or the cached image
it marks; nothing evaluates the active graph meanwhile, so the playhead (a negative or fractional one included) ends
where it was. Each sample evaluates at its own frame's animation time, whatever the playhead's sub-frame. It reads
each frame's focus and rack time (Rack Time may be animated), eases the focus between subjects with that frame's rack
time (``Camera.angelo_autofocus_rack``, the native ``rack_follow``: 95% of a change in the rack time, in dioptres, as a
focus ring moves; the first frame settled; timeline seconds per scene frame, ``fps_base / fps``), and keys Focus
Distance at exactly each frame's animation time (after Time Remapping), staged natively outside the file under a
handle (``Camera.angelo_autofocus_stage``, ``bke::camera_autofocus::stage``): a copy of the camera's Focus Distance
curve in its assigned slot, or a new curve when the slot has none (no other part of the action is copied, so no
data-block gains a user; camera data without an action is refused, below), keyed without any
recalculation tag, each key made from a zeroed key as an ordinary insertion makes one from the person's preferences,
in time order in one pass. Scripts get the handle only, never the staged data: the camera's own functions
(``angelo_autofocus_evaluate``, ``angelo_autofocus_publish``, ``angelo_autofocus_discard``) and the sampler's
``staged`` take it. Staging records what it was staged against (the file's own editable camera data and action, not
an evaluated copy, and used by no other object; the assigned slot, existing and used by nothing else, an assignment
NLA Tweak Mode parked and NLA
strips counted, embedded data-blocks included; the camera's own Focus Distance curve, or none, and a digest of
everything playback reads of it: keys, flags, extrapolation, smoothing and each modifier's settings and data). The
sampler, the staged evaluation and the publication check it again: each refuses another camera's handle and retires a
handle whose camera changed since (another action or slot, the slot deleted or shared, the curve replaced or made,
any key, flag or modifier edited): its storage is freed and it is refused from then on. Discard refuses another
camera's handle and frees the staging camera's own, changed or not. When the slot had no Focus Distance curve, the
publication makes it itself, in its one step, with any layer, keyframe strip and channelbag it needs. No
live graph, Undo step or file sees the staged keys before publication (only the check's temporary graph does), and
every refusal or failure frees them natively, so a refused bake leaves no action, user, tag or relations rebuild
behind; staged keys a script never publishes or discards are freed at exit. Keys already in the range are replaced,
keys outside it keep their times, values and every
field but their handles, which Blender normalizes over the whole curve as it does whenever a key is inserted:
automatic and vector handles recalculated (a run of automatic handles solved together, so handles beyond the key next
to the range can move too), an aligned handle realigned to a recalculated partner, and a free or aligned handle of a
lone key clamped once the curve has more keys. Blender merges keys
at or within 0.01 frames of each other whenever ``FCurve.update`` runs (``BKE_fcurve_deduplicate_keys``), so a range Time Remapping
packs that tightly, or a kept key that close to the range's first or last frame, is refused before anything changes
beyond the stated limits below (it is found after the first sampling).
Every key must play its distance there (the curve's own evaluation with its modifiers, clamped as animation writes
it). Then the camera is sampled again with the keys bound natively, under the action playback will use
(``Scene.angelo_autofocus_sample``'s ``staged``: the camera's own Focus Distance curve takes the staged keys, the
curve made for the check when its slot has none yet, with any layer, strip and channelbag, and removed after;
autofocus and the focus object off;
all on the original without any tag and put back at once, so nothing is published and no live graph is touched),
every frame: it must not follow and must
focus at its key, so anything else that sets the focus in that evaluation (whatever reaches the camera data, through
any path, whatever the marker cut) refuses the bake with nothing changed beyond the stated limits below. Only then is it published: the keys are
written into the camera's own action, which stays assigned (its identity, users and every reference to it, a driver's
included, kept), and autofocus and the focus object are turned off. The keys go last,
in one step that completes or changes nothing:
one native call (``Camera.angelo_autofocus_publish``) swaps the staged curve's whole key array into the camera's own
curve (making that curve, with any layer, keyframe strip and channelbag it needs, when its slot has none); a failure
before it puts back the focus settings, and the camera's keys and action were never touched. It works in Object Mode,
where
the bake is one Undo step (with Global Undo on); a script asks for that step as for any operator,
``bpy.ops.angelo.camera_autofocus_bake("EXEC_DEFAULT", True)``.

It refuses before any change beyond the stated limits below (the native admission builds a graph, even for a refusal
it then gives, such as a first bake's), reading original data, when the keys could not be written or would not be in
charge: camera data or an action this file cannot edit, camera data other objects share, an animation slot other data
use, an action with no slot assigned, an action whose layers would not play Bake's keys as keyed (more than one animation layer, a muted or
zero-influence layer, a layer with more than one strip, or a strip limited to some frames or offset in time: Bake's
keys have one place, the only layer's keyframe strip, so which curve plays and which Bake keys never differ, and keys
into a layer that does not play would never show; checked again whenever staged keys are used. Bake makes a missing
layer and strip itself; a second layer is refused even where playback would skip it, a muted upper layer say. Python
cannot read a strip's range or offset, so that case is refused natively at staging, its reason given in the report), a curve baked to samples, a locked or muted Focus Distance curve or group, and,
by Off's text rule (any curve or driver that names the property, in any state, any array index or spelling, on the
camera data or the camera object), keys or a driver on autofocus, a driver on Focus Distance, the camera object's own
Focus Distance keys, NLA tracks or a set-aside action on the camera data, and anything but one index-0 ``dof.focus_distance``
curve in its action; and camera data with no action yet (a first bake: coordinator ruling 2026-12-03). Bake keys into
an existing action only: a first bake would put a new action into the file, and whether any driver, add-on getter or
callback observes that action's arrival (its place in the file, name and users) cannot be told statically; eighteen
review rounds each found a new route, so the class is closed by construction rather than by analysis. The refusal costs
one click: from the interface it is a card carrying **Key Focus Distance and Bake**
(``angelo.camera_autofocus_key_and_bake``, ``look_autofocus_first_key``), which keys Focus Distance at the playhead and
then runs Bake as usual (the camera now has an action, so it is an ordinary bake), as one Undo step; a script gets
the refusal's message, which names the camera and that operator. The card appears only for a first bake whose request
is otherwise sound, and its button keys the camera the card names (by session id), whatever becomes the scene's
camera meanwhile. The key goes at the playhead's animation time (``Scene.frame_current_final``: its sub-frame and Time
Remapping included, where playback reads it), into an action and a camera slot made for that camera data alone and
assigned before keying (Blender's own keying would adopt a related data-block's action, such as the camera object's,
and the slot the data last used, which another camera may share). Inside the range the bake then writes, Bake's keys
replace it (Bake keeps only keys outside its range). That operator first tells every refusal Bake can tell before
sampling (``check_request``: the camera, the range, frame-change callbacks, the native admission), keying nothing; a
key Blender does not write (an error, a False result, or no key) is refused with everything the attempt made taken
back, the remembered slot included; the action and slot are named as Blender names a new data action and slot.
Camera data that already has an action is Bake's. When the bake it then runs refuses for another reason, the key
stays (the person asked for it) unless a handler took it during the refresh below, and the message says it stays,
with the playhead's frame (to six decimal places), only when it is still there: a Focus Distance key at the exact
stored time with the value keyed, in the action and slot it went to, on any of its layers (a handler may add a layer as
it appears, which Bake then refuses; the key stays on its own layer). That is what the person can check, so it is the
promise: a key a handler re-made identically is the key asked for; one moved or given another value is not, and the
message then gives only the refusal. One Undo takes back whatever the step holds either way. One click
is one action (coordinator ruling B, 2026-12-03, after review r32 found every deferred-Bake design carried its own
class of mismatch): the operator keys and bakes synchronously and finishes, so Blender records one step for both
("Key Focus Distance and Bake"), as for any Undo operator; no step is pushed from Python (review r31). One Undo takes
the key and the bake back, Redo brings both; after a bake refused past the key, the step holds what survived the
refresh (the key, unless a handler took it) and one Undo takes that back. The key is evaluated before the bake samples (the active view layer refreshed, as after the person's own
key), so a depsgraph handler reacting to it acts first; that refresh is part of keying, so what it writes back
(pending animation, a handler's edits) joins the step even when the bake then refuses. A handler that takes the key's
destination away (another action or slot assigned to the camera data, the camera or its data removed) or switches the
view layer leaves nothing baked: the scene, view layer and range are bound before keying and used for the refresh and
the sampling (the layer known by its lifetime marker under its scene's session id, never by an address a new layer
could reuse; a rename keeps it the same layer), and the destination is checked again after the refresh, before sampling, by identities that outlive any
reference (the data's and the action's session ids, the slot's handle; reviews r33 and r34); the message says so, and
says the key stays only when a Focus Distance key is still there at exactly the time Blender stored for it. From the card, the operator refuses before keying when Undo could not record its
step (Global Undo off, or Undo Steps zero: review r33 MUST 2). Scripts and the agent call the same operator inside
their own Undo step, and a refusal after the key raises through ``bpy.ops``. A standalone script's call then leaves
whatever survived the refresh (the key, unless a handler took it), as any operator's partial work; after an uncaught
error in an approved agent script, its runner attempts its recovery, and its receipt's ``main_data_restored`` and ``rollback`` fields say
whether Blender's data was restored (``script_errors``). The step is
kept or trimmed by Undo's preferences as any operator's step is. A plain refused Bake changes nothing
beyond the stated limits below. It refuses every frame-change callback playback runs that the
sampler cannot reproduce
(``render_extensions.frame_change_refusals``): one that does not ship, and one that ships without a declared
playback-equivalence contract on the callback itself (``frame_change_contract``); a declared one may still say that
playback would differ now (the Detail Kit's watcher while a panels frame waits to be placed by the first usable pose,
which would move the panels during playback). The native admission (``Scene.angelo_autofocus_admission``, also
enforced by the sampler itself and again after a marker cut rebuilds its graph, so a direct call is held to it) judges
the temporary graph's actual contents before anything evaluates, instanced collections, set scenes and Scene strips
included: an object with a point cache (cloth, soft body, dynamic paint, fluid, particles), baked or not, a particle
system other than static hair (and static hair whose Hair Dynamics any animation could turn on, that has particle edit
state, or whose physics is None or Keyed, which clear the shared cache), a scene with a rigid body world (muted or
not, set scenes included) that has a collection (Blender runs one only then), or simulation or bake nodes is refused
by name; so is an image the graph reads that holds unsaved pixels, or packed files that do not match what loading
it expects (``BKE_image_packed_layout_matches``: one per view file and tile, else a load frees them all), until the
person saves or repacks it (a read shares the original's buffers, which another frame's read can evict, and its
packed files), since evaluating it, reading
a bake included, writes caches and edit state the scene shares (frame inventories, ranges, temporary memory); live
autofocus still focuses them in every render. A scene that evaluates an agent's stage scene is refused (a stage
evaluates only through its own routing). While a render (whichever scene owns it) or any job (the actual jobs, of any
owner) other than file and asset listing, file thumbnails, shader compilation and Sequencer thumbnails runs, sampling
is refused (a preview render counts: an Action preview poses the original rig), since a job may change a scene's
frame or data on its own thread. Sampling first stops Sequencer prefetch (its own graph reads the same scenes on its
threads), as a Sequencer cache invalidation does, with Python's lock released while it waits, so a prefetch worker
inside a Python driver can finish; it starts again when the Sequencer draws. Sampling puts back after sampling the flags of every evaluated driver (a driver whose path fails to resolve marks the original
invalid) and what a file saves of every image a frame's read can change (its type, flags, views and last read frame;
images are read on the original, not copied for evaluation). A
refusal, or a failure at any later step (a key Blender refuses, a key that plays another distance, such as under a
Limits modifier, the camera playing something else with the keys bound, a failed publication), changes nothing
beyond the stated limits below (an image's first read; stored add-on data that no longer matches its declaration,
discarded by any graph Bake builds as by any relations rebuild): the staged keys are freed and a refused
publication changes nothing; a failure that is not a refusal is reported as one. Publishing the
keys re-evaluates the camera data's animation at the playhead, as keying any of its properties does in Blender, so
another animated property of the camera data changed by hand without a key (a focal length, say) shows its key there;
the camera object and the playhead are untouched, and a bake refused before publication tags nothing (the stated
limits below say what a publication re-evaluates). The panel's button
names its camera by session id, so a linked and a local camera of one name stay apart. Python runs no per-frame
evaluation: one native sampling call, one native staging call, one pass checking that each plays, one native sampling
with the keys bound, then one pass publishing them. Stated limits: the refusal guarantee covers
the operator's own work; called from a script through ``bpy.ops``, Blender's operator call refreshes the scene's graph
before any operator runs, so animation a script tagged for update without evaluating it is applied then, as for every
operator (coordinator ruling, 2026-12-01). Two more, as Blender's own renders and playback evaluate (coordinator ruling,
2026-12-02): a texture whose evaluation is not deterministic (the legacy Noise texture advances a process-wide random
generator) can displace a surface differently in the sampling than in a later playback of the same frame, as two
playbacks can differ. An image's first read initializes what Blender's first read of it always does (its colour
space, the generated settings of a source switched to Generated), as the viewport or playback reading it would
(coordinator's fallback, 2026-12-02); otherwise nothing a file saves changes: an image read for a sampled frame (an image sequence whose
frames differ in kind, a multilayer EXR among single-layer ones, turns multilayer when such a frame loads) gets back
its saved type, flags, views and last read frame after sampling, and one whose description changed drops the
buffers read meanwhile, which the next draw or render reads again, unless it holds unsaved pixels, which it keeps.
Automatically Pack Resources is off while sampling (a first read would pack an image into the file and drop its
autosave copy), and back on after; an image first read while it was off drops those buffers, so the next ordinary
read packs it as it would have (coordinator, 2026-12-02). And a writer that behaves differently in another graph (a trusted scripted driver that tests
which depsgraph it runs in) or a marker cut whose rebuilt relations differ from the editor's retained graph can make
playback differ from the check of the bound camera; the check covers whatever the admitted evaluator reproduces. At a
marker cut the sampler rebuilds its graph's relations from the original data, resolving drivers' paths through the
camera the marker binds. A depsgraph handler that removes the view layer, its scene or another owner during Key Focus Distance and Bake's
refresh after the key is outside the contract, as it is for every ``view_layer.update()`` caller in stock Blender,
whose own update then goes on with the graph the removal freed (coordinator ruling 2026-12-03, review r35); one that
switches the layer, swaps the camera data's action or slot or removes the camera is refused before sampling. Stored add-on data (coordinator rulings 2026-12-03, review r28 and r30): every graph Bake
builds (its admission, which also runs before the first-bake card and before Key Focus Distance and Bake keys, its
sampling, and the rebuild at a marker cut) resolves drivers' paths, destinations and variables, muted ones included,
on the original data. Where such a path reaches an add-on property group whose stored data no longer matches the
add-on's current declaration (an older version of the add-on stored it), Blender discards the incompatible stored
data, even for a bake that is then refused. That is identical to stock Blender: any relations rebuild of that scene
(adding an object, loading the file, a marker cut in playback) discards it the same way, so a bake only does sooner
what the next rebuild would do. With an image's first read, this is why "a refused bake leaves no trace" holds up to
these stated limits rather than without exception. Publishing
tags the camera's action
as any key edit does, so everything that action animates (another object on another of its slots included) and a
publication that fails part way re-evaluate their animation at the playhead, as keying in Blender does.

Where people find it: chat bar :menuselection:`+ --> Create --> Render --> Camera Autofocus` (a dialog: Focus On, Frame
Point, Rack Time applied when you Bake) and :menuselection:`+ --> Create --> Render --> Bake Autofocus`, or the
camera's Properties > **Depth of Field** > **Autofocus** panel (Blender's and Cycles' alike), which also shows
**In Focus**. The agent reaches the operator through
reviewed Python
(``bpy.ops.angelo.camera_autofocus``, the feature guide's example). Its typed operation ``camera_autofocus``
(``autofocus_ops``) is declared and registered through ``wrapped_ops``; the shared runner is built
(``wrapped_ops.rst``), but ``camera_autofocus`` is not among the kinds the agent may call through it
(``wrapped_op_modules.AGENT_KINDS``) until its Blender suite has run it there, so the agent uses reviewed Python;
its checks are that the mode is set, the focus distance is positive (a depth along the view axis), depth of field is
on, a surface was found (surface mode), Off held the distance at that frame, and (Off, where keys or a driver name
Focus Distance) ``focus_distance_unkeyed``, failing with the reason;
its receipt carries the distance read back from the evaluated scene. Through ``bpy.ops`` the operator returns
``{'FINISHED'}``; a refusal is an error report, which ``bpy.ops`` raises as ``RuntimeError`` with its text. Its reports
say the distance in focus and, on a miss, that no
surface was under the point and the Focus Distance it falls back to; a script reads both back from the evaluated
camera (``angelo_focus_distance``, ``angelo_autofocus_missed``). A camera the active view layer does not show (its collection excluded, or linked only to another scene) has no
evaluated result there: the operator refuses Surface Under Point and Focus Object for it before any change, and the
receipt's ``in_graph`` is false, so the ``surface_found`` check can never pass on the original object's fallback
(audit #308). The agent's property edits also take
``data.dof.use_autofocus``, and scene reads list the new fields.

The Focus Distance eyedropper sets the scene camera's distance, as upstream's does, so both panels offer it only on
the scene camera (on another camera it would edit the wrong shot). A Cycles camera view not locked to the scene camera
uses the camera its graph evaluated; one the graph does not hold (not in the view layer) is converted as named.
Workbench draws objects whatever their camera visibility, so with Workbench they take focus too.

Upstream: Blender's ``main`` (5.4 alpha) and the 5.3 release branch have no focus-follow work as of 2026-12-01;
the fields sit in ``CameraDOFSettings`` beside ``focus_object`` and ``focus_distance``, named as upstream names
them, so a later upstream design can be compared field by field.

Cost (``bench_autofocus_hook.py`` on Mac 1, in the lane's proof slot): frame changes and edits; base against branch
with no camera asking (alternated), on a light scene of 50 cameras with keyed lens and focus distance and an animated
cube, and on a ~1M-triangle deforming sphere with 2,000 instances; and the branch with one and three cameras asking, on the deforming and a
static sphere, cold and warm. The numbers are in the 2.2.0 gap lane's
notes with the build they ran on.

Applying a look
---------------

``angelo.camera_look`` (chat bar :menuselection:`+ --> Render --> Camera Look`, or F3, opens `The card`_) builds a new
``Angelo Look`` group for the preset and its overrides and puts its node before the scene's compositing output, after
whatever the person built there (a scene without a compositor gets Render Layers to the output first). Reapplying
replaces that one node and drops the earlier group if nothing else uses it. The group's Focal Length, Sensor Width and
Frame inputs are driven from the camera and the scene by simple expressions (no Python), so the vignette follows a lens
change and the grain moves every frame. The camera gets the preset's bokeh, starting from the person's each time; white
balance is set through colour management. What the look replaced is kept on the scene, and **Clean** with nothing else
takes the look off and puts back what it changed, on the camera the look was applied to (found by identity, "What the
look owns"). A look applied to another camera first puts the earlier camera back.

What the look owns
^^^^^^^^^^^^^^^^^^

Take Off and reapplying undo only what the look itself did, and never reach anything Take Off before this fix
(6434e7ca097) would not have touched: where the evidence is incomplete the piece stays. A stray look piece is
acceptable; a change to the person's work is not. Take Off with no look on changes nothing. Each look on a scene has
a token (``look_owned``), and its record names what it wrote to by identity: within one loaded file by
``session_uid`` (Undo keeps it, a copy never gets it); after a file is loaded again, by being the one datablock that
still carries the token.

* **The scene**: within the loaded file the record names its scene; a record Blender copied with a scene (Copy
  Settings, a full copy) is no look there (Take Off in that scene drops the copy and changes nothing else). After a
  reload, and for a 2.2.0 record, two scenes carrying the same look are ambiguous: neither is taken off.
* **Settings** (bokeh, white balance): each write is recorded with the value before and the exact value Blender
  reads back, and goes back only while the setting still reads exactly that; one the person changed since, even
  slightly, or one the look never wrote, stays. White balance (the switch, temperature and tint) is one correction:
  it goes back whole or not at all. Reapplying starts from the person's settings the same way.
* **The camera**: within the loaded file, the look's own camera (renamed, or with the card reopened on another
  camera); otherwise only the camera Take Off is given, and only when it is the look's (after a reload the one camera
  data carrying the token, still of the recorded name). A look saved before the look marked its pieces (2.1.0's, or an
  early 2.2.0 build's: no token, its camera only by name) is written to only through the camera given that carries the
  recorded name in the scene, as before this fix. Its own compositor node is recognised wherever its camera went
  (renamed, another camera given, deleted): judged by the camera data its own camera drivers read when they agree, so
  Take Off from any camera removes the untouched node, its white balance and its record, and writes no other camera (a
  renamed or deleted camera keeps the look's bokeh and breathing driver, as before this fix). A node 2.1.0 made that
  the person changed (muted, relabelled, copied, wired on another socket or into another output input, its group
  renamed, a portrait Sensor Width that no longer matches, a place, label, size, hidden socket or description of
  theirs in its group, or its camera driver emptied while the recorded camera is in the scene) stays theirs. Applying
  another camera over it is refused before any change, naming its camera: take it off with that camera first.
  A duplicate of its data or a replacement is not it. After a reload with the look's camera still there but
  another given, Take Off changes nothing and keeps the record (Take Off with that camera finishes). Take Off is a
  camera's, as before this fix: with no camera (every camera deleted) the card and ``angelo.camera_look`` refuse and
  change nothing. Camera data another scene's look holds is refused.
* **Drivers**: the breathing driver and the node's input drivers are the look's while their whole stored definition
  matches the fingerprint recorded when the look made them (driver, every variable and target with its fallback, keys
  with their type, interpolation and handles, modifiers, the curve's settings and lock); targets on the look's camera
  are compared by role (its data, the object it was applied through), any other (a focus object) by identity.
  Anything the person changed makes it theirs, and the look's marks on the camera data stay while any focal-length
  driver of theirs is there, or any driver variable anywhere in the file reads them (through any target and path,
  node trees inside materials and worlds too); while the mark no longer holds the value the look recorded, the
  driver and marks are the person's, and breathing refuses rather than replace a mark it cannot show is its own,
  unchanged. No mark of the look's (its lens marks, its ownership token, its node and group marks) is removed while
  anything may read or animate one: a driver variable or expression anywhere naming it, any driver reading through
  ``self`` or running a Python expression (either can reach any property), or a channel naming it in any Action in
  the file (however the Action is used: assigned, NLA, an Action Constraint). The look's own ownership entry (the
  Boolean it wrote, keyed by a token of its own for each camera it is applied to, so a later camera's evidence never
  names an earlier one), lens mark (the float it wrote) and lens record (the exact text, a copy of which the scene's
  record keeps) count only while they hold exactly that, value and type, with no metadata of the person's (a
  description, a range, a Default, a library-override flag); a value or edit of the person's at any of these keys is never
  taken, rewritten or removed, and breathing refuses over it, as it does over marks any driver in the file may read. A look node or group Take Off keeps keeps its marks. The ownership group property itself is never removed (an empty one may be left). Take Off puts back only the
  six settings the look writes (the bokeh's blades, rotation and ratio, and white balance: all three or none), only
  from the record of a look with its token, only those its preset and recorded overrides could have written, only
  while the camera still carries the exact copy of that record the look left there (``angelo_look_writes``; an
  edited record or copy puts nothing back), and only values Blender takes as they are (checked before any change). A 2.2.0 breathing driver reading a focus object's distance stays (its
  record cannot tell it from one retargeted since). A 2.2.0 breathing driver must equal one made now the 2.2.0 way.
  Breathing refuses, as before, while the camera data has an action, and also over the person's lens keys or driver
  anywhere.
* **Compositor**: Take Off reaches only the scene's active compositing group, and only when it is the one the look's
  node went into. The node is found by ``Node.angelo_identifier`` and the look's mark (a copy is not it), and only
  while it is still named ``Angelo Look``, as Take Off required before (a node the person renamed is theirs; its
  removal could also shift indexed paths to later nodes), and its path prefix fits the buffer Blender's node removal
  builds it in. Applying to another camera reuses the node with its token (the output is not moved again, its mark
  not rewritten); a reapply finding the
  look's marked node edited (another group, another name) refuses rather than adding a second one, and so does an
  apply in a scene whose record it cannot be shown to own (a copied or linked scene) over a look node in its
  compositor; applying to another camera whose earlier look Take Off could not put back yet refuses. Only drivers on
  the look's own sockets (Focal Length, Sensor Width, Frame; that socket's value exactly) are the look's, a 2.2.0
  one only while it equals one made now the 2.2.0 way. A new look node is not added while a node named ``Angelo
  Look`` that cannot be shown to be this look's is in the compositor (the person's, or a copied scene's look): the
  apply refuses. The look's node group, its interface, content and drivers, and every
  link on the node with its mute state, and its own input values are recorded: another group in the node, an edit
  inside it (a node's width or the group's description too), keys or a driver
  of the person's on the node, wiring they added or changed, missing sockets, or the group in NLA Tweak Mode make the
  node theirs, as do a compositing group used anywhere else (another effect in any scene, a duplicated effect, a
  Group node nesting it, a fake user), custom properties of theirs on the node
  or its group, any animation in the group or driver
  variable anywhere that names a node by its index (in any spelling Blender's path parser accepts: removing the
  look's node would shift it), any driver variable targeting the compositing group or the look's own group (by any
  path: by name, by index, ``nodes.active``...) or reaching the compositor through a scene, the node placed in a
  frame of the person's, and any driver reading the look's node by any path: Take Off keeps it (the receipt's ``kept``) and a reapply
  refuses. Take Off reconnects what fed the look's node to what it fed, live, as before this fix. A node group the look replaced or removed is deleted only when provably the recorded
  one, unchanged, unused and read by no driver; any other is left to Blender (with no user it is not saved). A compositor holding
  another scene's look, or whose output has no real input, is refused.
* **Order**: every refusal comes before any change, and the record is written before the compositor is touched and
  again as soon as the node is in, so a failure still leaves a look Take Off can find.

A tokenless look (2.1.0's, or an early 2.2.0 build's) is recognised only while its record is applied, by corroborated
form: its camera as
above; the node named ``NODE_NAME`` in the active compositing group with exactly what that look builds for its
record's stages (the current graph, or 2.1.0's, whose grain was additive and whose film grade used Color
Correction: ``look_nodes_2_1``, 2.1.0's builder frozen as it shipped, compared node for node and setting for setting,
with the group's own settings, a description included, as Blender makes them and no animation, driver or custom
property of the person's in the group; its look group used by no copy and no other effect of the scene holding
another), its Focal Length and Frame drivers as 2.2.0 made them reading that camera, one link in and one to the
output, unmuted; its preset's bokeh, and white balance only for a film that set one, each restored only while it
still holds the preset's value.

Whenever Take Off keeps something, the card and the operator's report say what and why, never "No look on" while
the look is still there: Take Off needs a camera; the look belongs to another camera, to take it off with; more than
one camera carries it (a copy, after a reload: nothing changes); or the look came off but its compositor node stays
for the person's edits (``look_card.kept_line``, from the receipt's ``kept`` and its ``why``).

Stated limits (each leaves a look piece, or the person's setting, as it is, except the two bokeh cases below, which
Take Off also wrote before this fix):

* Take Off leaves the compositing group and effect a look made on a scene that had none (Render Layers into the
  output: the picture passes through unchanged), and the output where the look moved it.
* Take Off reconnects the compositing output live, as before this fix, even where the person's link there had been
  muted before the look (a link has no identity Blender keeps, so its earlier state cannot be tied to the link there
  now).
* Take Off from another camera puts the look's own camera's settings back but leaves that camera's breathing driver
  and lens marks (a copy of the look's driver is indistinguishable from it; before this fix Take Off only ever
  touched the camera it was given).
* A later Apply takes back the look's own marks an earlier Take Off kept for a possible reader (a file with any Python
  or ``self`` driver), when they are provably the look's and untouched: naming a camera application whose entry the
  camera still holds as the look wrote it, of the type it wrote, with no metadata of the person's, and (the lens
  marks) with no focal-length driver left. It refuses, until the person removes the mark, only for one it cannot
  prove so, one a driver names, or one a ``self`` or Python driver on that camera itself may read.
* Take Off needs a camera, as in 2.1.0: with every camera deleted it refuses and changes nothing (the look's
  compositor node and white balance stay until a camera is there to take it off with). This holds for a look 2.1.0
  saved too: add any camera, and Take Off finishes it.
* A look 2.1.0 saved whose node the person deleted or changed: its camera is proven only by the given camera
  carrying the recorded name in the scene, so with that camera renamed its bokeh and breathing driver stay; with a
  new camera given the old name, Take Off from that new camera puts the record's bokeh on it where it holds exactly
  the preset's (as before this fix). 2.1.0's record does not keep bokeh overrides it was given, so the look's camera
  set by hand to exactly the preset's value since is taken as the look's (as before this fix).
* Two looks 2.1.0 saved in two scenes on the same camera data: each puts back only what still reads its own value
  (as before this fix), so the order they come off in decides which earlier bokeh is recovered.
* A 2.1.0 look node and the Group Output moved together by the person (their places relative to each other as the
  look left them): nothing records where the output was, so the look node reads as untouched and is removed.
* A 2.1.0 look whose camera drivers the person retargeted by hand to another camera (the one Focal Length driver of a
  portrait frame, or both camera drivers together) reads as untouched: Take Off removes its node and those drivers
  (it cannot be told from a renamed look camera with a new camera given its old name, which must come off). To keep a
  retargeted look node, rename it or its group first; Take Off then leaves it.
* A 2.1.0 look taken off from a camera other than the recorded one (renamed, another camera, deleted): its node,
  white balance and record go; that camera's bokeh and breathing driver stay (as before this fix).
* A 2.1.0 portrait look whose frame changed aspect since keeps its node as the person's (its fixed Sensor Width can
  no longer be told from one they set); delete the node by hand.
* Applying a new look over a legacy one on its camera (the camera with the recorded name) is that camera's Take Off
  first, exactly as Take Off was before this fix: each bokeh setting goes back to the record's value where it still
  holds the preset's. If the person consolidated other camera data into that camera since (Outliner Remap Users) and
  that data happens to hold the preset's value, it gets the record's value too. To avoid it, take the old look off
  before remapping the camera's data, or set the bokeh back by hand after applying.
* A 2.1.0 look whose breathing followed a focus object (a distance driver): Take Off leaves that driver, as before
  this fix (its record cannot tell it from one retargeted since).
* A 2.1.0 look that made no compositor node (Clean with focus breathing, through the operator): only its camera of
  the recorded name in the scene is taken off, from that camera; renamed, or taken off from another camera, its
  breathing driver stays. Take Off from another camera
  still puts the look's own camera back, within the loaded file.
* In a file with any driver that reads through ``self`` or runs a Python expression (common in rigs), Take Off
  leaves the look's marks (its custom properties ``angelo_look*`` on the camera data, node and group) in place, since
  such a driver could read them. Only those marks stay; everything else Take Off does is the same.
* Show in the camera view is not switched back by Take Off: a 3D view has no identity Blender keeps (Swap Areas frees
  and copies views, and their addresses are reused), so a restore could reach a view of the person's.
* A look whose node is in a compositing group other than the active one, a look node the person renamed (or one that
  had to take another name because a node of theirs was already called ``Angelo Look``), and pieces whose ownership a
  reload or a copy made ambiguous are left in place.
* Animation on another datablock whose path reaches the camera's focal length (a scene F-curve on
  ``camera.data.lens``) is not scanned.
* Two cases stay as before this fix (Take Off writes the camera it is given, as it did): a 2.2.0 look's camera
  object whose data the person swapped for data that happens to hold the preset's bokeh, and, after a reload, a
  copy of the look's camera data with the original deleted (whatever its name: after a reload a renamed look camera
  is still found, as the one camera data holding the look's token), receive the look's earlier bokeh. Neither record
  can tell those data from the ones the look wrote.
* A driver that reads the look's own marks through a name it builds at run time (``data.get(self["key"])``, say) is
  not seen as a reader: a later Apply may rewrite those marks. A driver that names a mark (a variable path, an
  expression or a channel spelling ``angelo_look...``) is seen: the Apply refuses, and an ownership group it reads is
  never written into.
* The scene's record key (``angelo_look``) holding anything but a record the look wrote (another type, an empty
  pointer, a description or other metadata the person added) is the person's: Apply refuses and Take Off leaves the
  scene as it is.
* A bokeh or white-balance setting that any animation able to reach it names (keys, muted or not, a driver, an NLA
  strip) keeps its value at Take Off, even when that value is still the look's.
* Apply (a first one included), a reapply and Take Off scan every driver variable, driver and animation channel in the
  file once per call, before the Apply or Take Off itself runs (the card or the operator has resolved the scene and
  the camera first). ``_bpy._angelo_driver_scan`` makes two C++ passes, the second comparing the scan's rows with
  those the first turned into Python values, with every wrapped datablock and the file itself still alive; about 4 ms
  in a file of 3,000 driven objects and 300 driven materials, where the same scan in Python took about 51 ms (measured
  on Linux, test_blender_look_driver_scan). Every layer of a layered Action counts, not only the active one. A scan
  that cannot finish (the file changed while it was read, or a datablock was removed while it was wrapped) refuses the
  Apply or Take Off before any change, as does an Apply or Take Off started while a scan is still being made; trying
  again reads the file afresh.
* Known limit (constructor error preservation): the scan keeps a constructor's own exception instead of turning it
  into ``ScanDropped``, except when the constructor both removes a watched datablock and raises: removing another
  watched datablock and then raising ``ReferenceError`` matches an expired watch, so the scan clears the original
  diagnostic and raises ``ScanDropped``; removing the datablock being wrapped and then raising any exception lets
  RNA's construction guard overwrite the pending error with ``ReferenceError`` before the scan sees it, which the
  scan likewise turns into ``ScanDropped``.
* Known limit: Python an add-on's own class runs while the look turns data into Python values (a registered class's
  constructor) is trusted not to edit the scene; the scan compares rows, which neither edit below changes.

  * A constructor that runs while Apply or Take Off wires the look's node (after the scan and the per-owner animation
    check) and assigns the compositor group an Action slot keyed on that node: Take Off can then remove the node and
    the keys in the newly assigned slot.
  * A constructor that runs during the scan and unlinks the camera from its scene (after the card checked it): Apply
    can still write the look to that camera and wire the scene's compositor to it.

  The Python scan of 2.2.0 made the same wrappers whenever a check needed it; the scan now runs on every Apply, a
  first Apply on an unmarked camera included (which could skip the file-wide scan before). Blender's own Python API
  gives every add-on the same trust.

Focus breathing is opt-in (``breathing``): while it is on, the focal length is a driver's, so Director's and the
person's own focal-length edits wait until the look is taken off. It is refused, before any change, on a camera whose
focal length has keys or a driver of the person's anywhere (``look_autofocus_anim.count_naming``: every action, NLA
strip and driver on the camera data and its objects), since its driver would replace them. With a focus object the
driver reads the distance to it.

The operator's redo panel offers the preset, breathing, showing the look in the viewport's camera view (the viewport
compositor; a view setting, off for the agent unless asked) and **Match Exposure** (the camera's shutter and ISO and
the **Lit For** f-stop, shutter and ISO; the camera's own f-stop). The agent gives the same as ``exposure`` JSON.

The card
--------

``look_card`` (``card_host``), centred over the 3D view, on the scene's camera (or the operator's ``camera``):

* **Look**: the presets but Clean, starting from the look already on the scene.
* **Focus breathing**, offered only where the look's lens breathes (its preset's coefficient).
* **Show in the camera view** (on by default for a person): the 3D views' camera view runs the compositor.
* **Match exposure**: the light is taken as right for the camera's f-stop when the card opened, at 1/50 s and ISO
  100; the shutter (1/25 to 1/500) and ISO (100 to 3200) chosen on the card move the film's exposure by the stops
  between, shown as they change.
* **Apply** and, with a look on, **Take Off** each run ``look_system.apply`` and push one Undo step; the card then
  moves to the corner with the look and its stages, or keeps the refusal, in the look's own words (an unexpected error,
  such as an add-on's constructor raising during the driver scan, is likewise reported on the card so it stays open,
  dismissible and retryable). They change only
  the scene the card was opened for and that camera, both held by identity (``card_scene``, ui_kit.rst "Which
  window a card shows in"): the card shows in a window showing that scene (the one it was opened in first) and
  follows a renamed camera (showing its new name); if its window no longer shows the scene, the scene is gone, or
  the camera was deleted, is no longer a camera or is no longer in the scene when the button is pressed, Apply and
  Take Off refuse and say why, and nothing changes (an add-on's constructor that unlinks it during the call is the
  known limit above). The agent's operation (``look_ops``) is scene-level with the camera
as a write handle; it mutates the camera, the scene, the compositing group and their drivers, and adds one node group.
Its checks: one look node (none when cleared), the compositing output reads the look, and every driver is a simple
expression.

Presets
-------

``look_spec.PRESETS``: ``CLEAN`` (nothing), ``VINTAGE``, ``ANAMORPHIC``, ``DOCUMENTARY``, ``WARM_PORTRAIT``,
``BLEACH_BYPASS``, ``NOIR``. Named by the look, never by a product, lens or film stock. ``resolve(preset, overrides)``
fills each stage's defaults and checks overrides against the ranges.

Validation
----------

``test_native_look_spec``: vignetting in closed form (full-frame 50 mm corner), breathing at infinity and close, the
driver expression limited to Blender's simple-expression functions and equal to the formula in scene units, stops,
exposure in stops from the camera's own or a named f-stop and its refusals, grain scaling, the film curve (middle grey
fixed, dark channels positive and in order, no contrast is pure exposure), white balance's direction and Warm
Portrait's warming, every preset within the stage ranges, overrides and refusals.

``test_native_look_ops``: the declaration is plain data, its schema valid with defaults that validate, its presets
and stages ``look_spec``'s, every preset fits it, every parameter an operator property with the same default,
revision 4's fields, the ``exposure`` JSON parameter (its schema takes what ``look_spec`` takes and refuses the rest),
and the checks and receipt (``exposure_stops`` when asked).

``test_blender_look`` (background, Cycles CPU): the rendered vignette's corner-to-centre ratio equals cos^4 for an
18 mm and a 50 mm lens; NOIR has no colour; contrast 0.45 keeps middle grey; a dim frame under Documentary and Bleach
Bypass renders each channel as ``film_curve`` predicts, none below zero; Warm Portrait raises red over blue; grain's spread grows with its amount and the grain moves between frames;
the look sits after the person's own compositor step and before the output; reapplying keeps one look and drops the
old group; every driver needs no Python; the preset's bokeh; breathing follows the formula, Clean restores the focal
length, and breathing is refused on an animated lens; Warm Portrait's white balance and Clean restoring bokeh and
white balance; a two-stop exposure renders four times brighter, adds to the look's own film exposure and is
refused past the film's range without a change; ``angelo.camera_look`` with exposure as JSON and as the dialog's
fields, and its refusals.

``test_blender_look_owned_only`` (background, no render): with a focal-length driver of the person's, a node of theirs
named as the look's and their own bokeh, Take Off with no look on (the card's and Clean) changes nothing; a look
applied, reapplied and taken off with breathing off and on removes only its node, group and breathing driver and puts
the focal length and bokeh back; breathing refuses over their driver without a change; an edited or retargeted
breathing driver, a setting changed since, a duplicate of the look's node and keys on it are kept; a look saved before
the marks is taken off; the look's camera is found when renamed, replaced or deleted; Take Off leaves every 3D view
as it is; another scene's camera and a compositor without an output are refused; the compositing group a look made
stays, passing the picture; the marks survive save and reopen. ``test_blender_look_owned_review`` covers the round-6 review cases (bare Clean in a reopened scene copy, a replaced
look group on reapply, a driver reading the lens mark, an indexed node path, the look's camera present but not given
after a reload). ``test_blender_look_legacy_camera``: the file Angelo 2.1.0 saved (assets/camera_look_vintage_v2_1_0.blend) taken
off through the card, Clean and ``angelo.camera_look``, renamed, from another camera, with its camera deleted, and a
look applied over it, eleven kinds of the person's edits; legacy looks taken off wherever their camera went (renamed, another camera the scene's, deleted,
deleted and reopened, in another scene); another camera applied over one is refused before any change; a name reused after
the node was deleted writes no camera; an edited legacy node stays the person's and its retargeted driver writes no
camera; this version's looks as before. On df60630bfac the 2.1.0 file's Take Off kept its node as "edits". ``test_blender_look_owned_copies``: Blender's copies
(camera data, a Copy Settings scene, a copied group in another active effect), edits inside the look's group, wiring
into its node, the output link's mute, an output without an input, Take Off with every camera deleted, reload
ambiguity, a copied 2.2.0 record, a non-bare Clean without a camera, a renamed or changed focus object and an overlong
node name. On 6434e7ca097 Take Off with no look
on deleted the person's driver and node.

``camera_autofocus_sample_test`` (GTest, ``blender_test``): Bake's sampler follows a keyed focus object frame by
frame and between keys while the original keeps its unkeyed edit and the scene keeps its frame; autofocus and the time
after Time Remapping are reported; the evaluated scene holds each sample's sub-frame; a camera outside the view layer,
a cloth reached only through a collection instance and a baked or external cache (its flags and frame inventory
untouched) are refused with nothing evaluated; static hair is admitted, while hair with dynamics on or keyed, and
emitters of every physics type, are refused; a set scene that is an agent's stage is refused; a Scene strip's source
keeps its pending Sequencer frame, as does the root scene; and two marker cameras switch what a frame evaluates (a
driver reads the scene camera, so the focus follows the cut, fractional samples included) while the scene camera,
frame and its non-zero recalculation tags end as they were. Bake's staged keys: camera data without an action refused
(nothing made); with one, a handle and nothing new in Main, the keys at the times asked, played back by the staged
evaluation, bound for the sample in a curve made for it and removed after; discarded once (a second discard refused,
and the handle then unbound); published into the slot's curve, made there when it had none; with keys of its own, only
its Focus Distance curve copied (an ID the action
references keeps its users), bound against the camera's own curve, then swapped in; another camera's handle refused;
a handle retired once the camera changed (another action assigned, a key edited, the slot shared with other data,
the slot deleted: refused, no crash, and still refused once the change is undone), discard from another camera
refused; an evaluated copy refused at staging; times Blender would merge reported; a curve baked to samples refused
before anything is staged; publication into a slot without the curve makes it, a modifier edited after staging
retires the handle, and an assignment of the slot that NLA Tweak Mode parked on another camera makes it shared. Every
field of a staged key (selection, every vector component, tilt, weight and radius included) equals the key an
ordinary insertion makes under the
same preferences (a Back easing interpolation among them), and so does the curve between them. On an
AddressSanitizer build (RelWithDebInfo) these tests and the whole bake suite (every refusal path) run with no
sanitizer error and quit with no unfreed guarded block (Blender's own count at exit, which counted a staged action
left undiscarded before staged keys were freed at exit; now such keys leave none).

``camera_autofocus_test`` (GTest, ``blender_test``): the rack's 95% in dioptres, agreement over any split of the
time and its bounds; centre, corner (landscape and portrait fit), lens-shift and orthographic rays; panoramic and
Custom cameras on the view axis; a tiny clip start far from the origin; a rotated camera's axis and depth; the slab
test on and parallel to a face, from inside and behind; mesh hits through triangles and a built or cached tree,
misses outside the bounds, past the distance and behind the ray; hidden faces left out only when asked, by both
paths; ``BKE_camera_object_dof_distance`` reading autofocus only while asked; zero fields (older files) inactive.

``test_native_autofocus_ops``: the declaration is plain data, its schema valid with defaults that validate and
refusing bad values, every parameter an operator property with the same default and range, the modes the
operator's, the registry takes it, the checks per mode (Off with Focus Distance keys holds now and fails ``focus_distance_unkeyed``) and the receipt.

``test_blender_autofocus`` (background): expectations from Blender's own ``Scene.ray_cast`` through
``Camera.view_frame``. Renders with autofocus equal hand focus at that depth in
Cycles on the CPU on held-out scenes; animation renders of a walking subject equal hand-keyed focus frame by frame,
with and without motion blur and Persistent Data; which surfaces take focus under Cycles, EEVEE and Workbench (read
from the evaluated camera, no render); objects in front taking the focus, camera-invisible and hidden objects, a
hidden instancer surface and faces hidden in Edit Mode not; the sky; scrubbing out of order with no keys; Off
refusing wherever keys or a driver name autofocus (Tweak Mode's set-aside action in both stacks and with the NLA
off, an isolated stashed-action edit and the track it resumes, muted curves, strips, groups and tracks, a soloed
track, Generator-only curves, other indices and spellings, the camera object's own action), each refusal proved by
the next frame where Blender plays it, and warning wherever they name Focus Distance; the operator's modes, refusals
and Undo; a rack time never changing live focus.

``test_blender_autofocus_bake`` (background, ``autofocus-bake.json``; its "nothing changed" means beyond the stated
limits above, the admission's graph build included): Bake keying the rack on the named one of two
cameras, its refusals and one Undo; a refused, a successful and a late-failing Bake (a real Limits modifier) leaving
another object's unkeyed edit, the playhead (a negative fractional one included) and, unless it succeeds, the
camera's own unkeyed values as they were; unkeyed edits never blocking a Bake; Build geometry, an animated rack time
and Time Remapping sampled as playback shows them, the restored playhead reading the keys at once (the same distance
as a frame change away and back gives); two positive rack times each baking the rack computed in the test; a
frame-change handler, an instanced cloth (also through the sampler directly), a rigid body world, a render in
progress, frames beyond the scene's limits, an autofocus driver at index 1, the camera object's Focus Distance keys
and a second spelling of the path each refused; review r11's cases each refused with nothing changed: a baked cloth
(its bake kept, also through the sampler directly), an emitter, dynamic hair and hair dynamics keyed on later (static
hair bakes), a stage set scene, a shipped-path frame-change callback without a contract and a declared one refusing
now, Detail Kit panels assigned to a flattened object (its frame waiting for a usable pose), and a Bake outside
Object Mode; a Scene's driver naming the camera's focus or autofocus through ``scene.camera``, either refused by
the check of the bound keys with nothing changed or baked and played back as its keys with following off; a
failure after the keys are written
(the camera following again with them bound, a publication refused, raising, or into a slot with no keys yet)
putting everything back, the action's structure included; publication into the camera's own action, a driver on
another object keeping its target across a reload; a failed check keeping an unkeyed focal length; staged keys
private (a number, no action added to the file, an ID the camera's action references keeping its users; another
camera's handle, use or discard, refused; a handle retired after another action was assigned, a key outside the range
was edited, the slot was shared with another camera or deleted, each refused without a crash; an evaluated copy, a
discarded handle and a curve baked to samples refused); a first bake (camera data without an action) refused with
nothing changed, the message naming the camera and Key Focus Distance and Bake; that operator keying the playhead and
baking every frame as one Undo step (its own name), one Undo taking both back, Redo bringing both, a script's one step
taking both back; a refused bake past the key keeping the key in the step, one Undo removing it; a handler that moves
the focused card when the key appears acting before the bake samples (the keys hold the moved depth); a handler that
swaps the camera's action or removes the camera as the key appears leaving nothing baked (the swapped-in action's key
untouched) and saying so; the card refusing without Undo (Global Undo off, Undo Steps zero) while a script's call
keys and bakes; at Undo Steps 1, one Undo returning to the step pushed before; a refusal it can tell
first (nothing to bake, a frame-change handler, a reversed range) keying nothing; a bake it runs refused afterwards (a
sub-frame playhead's key within 0.01 frames past the range) keeping the key and giving that playhead; under Time
Remapping the key at the playhead's animation time, replaced by Bake's own; a key Blender does not write taking back
what the attempt made; camera data with an action refused; Bake's interface
refusing an unsound first bake itself, not with the card; a depsgraph handler reacting to the key undone with it; the
native
publication refusing a handle no longer staged, everything put back (a bare slot's action keeping its structure and
users); a slot whose other assignment NLA Tweak Mode parked refused as shared; a curve's modifier edited, or a
Focus Distance curve with a Generator made, or the camera data given a linked duplicate, after the check: the real
publication refusing, everything put back and the person's edit kept; a kept key under
0.01 frames before or after the range refused; Time Remapping that packs
frames under 0.01 frames refused with nothing changed, and remapping that keeps them 0.02 apart keying every frame at
exactly its time, a key just outside the range kept; a scripted Bake with ``undo=True`` undone by one Undo; Key Focus
Distance and Bake through the approved runner (the reviewed executor under the apply operator, its restore point):
the key and the bake in the script's one step, one Undo taking both, and an uncaught late refusal raising its text
with the receipt's ``main_data_restored`` and ``rollback`` saying Main was restored and the camera as before; a bake
refused after its keys were staged and checked, into a Focus Distance curve and into a
bare slot, leaving no tag (the next refresh evaluates nothing; the control, a hand edit, is seen; red before the staged
keys moved outside Main, when the refusal re-evaluated the camera, its action's users and the scene); linked and
local cameras kept apart.

``test_blender_autofocus_eevee`` (background, ``needs_opengl``): the same held-out scenes and expectations rendered in
EEVEE, stills and the walking subject's animation. EEVEE needs a working GPU backend (OpenGL, Metal or Vulkan), so it
runs on a GPU machine; the runner skips it where it is told the machine has none (``ANGELO_QA_NO_OPENGL``) and never
counts it as passed. ``test_blender_autofocus`` renders nothing on the GPU, so it runs everywhere.

``test_blender_autofocus_ui`` (GUI, Director): the + menu row and dialog, Return applying the centre, the focus at
the subject's ray-cast depth, the EEVEE camera view refocusing, arrow keys stepping frames with the focus following
and no keyframe, one Undo; then the camera's Depth of Field panel opened by its header, 0.5 s typed into Rack Time,
Bake Autofocus pressed on the camera (no action yet), its card's Key Focus Distance and Bake pressed: a key at exactly
every frame of the range, each the ray-cast depth eased by the rack computed in the test, following off; one Ctrl+Z
taking the key and the bake back (the Undo history's active step "Before Bake"), Ctrl+Shift+Z bringing both; the
card's button refused through its real click, each reason read where Blender shows it (the report popup or banner):
with Global Undo off and with Undo Steps zero nothing keyed, and with the playhead 0.0004 past the range's last frame
the key kept at that time as the report says, one Ctrl+Z taking it back (active step "Before Refused Bake") and
Ctrl+Shift+Z bringing it; then Bake
invoked on the scene's
camera, the scene's camera changed while its card is open, its button pressed: the camera the card names keyed, the
other untouched. Older files (pending: the lane's
Mac 1 proof, recorded with both build hashes, read-back
distances and the render comparison): a file the base build saved (manual and focus-object cameras) opens with the
same distances and renders identically.

``test_native_look_card``: the card's layouts (presets, breathing only where the lens breathes, Match Exposure's
controls and stops, Take Off only with a look on), its request, the result, and layouts that fit at several region
sizes and scales.

``test_blender_look_card`` (GUI, Director Mode, EEVEE Material Preview in the camera view): the + menu row opens the
card on the scene's camera; Anamorphic two stops over applies one look node, the oval bokeh, film exposure +2 and
the camera view's compositor; the camera view changes; the card opened again offers Take Off, which puts everything
back; one Undo brings the look back. Screenshots at each step.
