.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Animation layers
================

Layered animation on an object's own Action: layers stacked bottom to top, each blended onto the ones below by its
mix mode and influence, mutable and soloable, with keys going into the active layer and a merge that bakes a layer
down without changing how the animation plays. Built on Blender's layered Actions (Project Baklava) with upstream's
data model unchanged; no new DNA.

Status (2.3.0 lane ``anim-layers-230``, branch ``feature/v2.3.0-anim-layers``): native evaluation, keying,
merge and RNA; the panel and operators; the agent's typed ``anim_layer`` program kind (toolset 67); the rules every
edit is checked against before it writes (``anim_layer_rules``).

Upstream and early adoption
---------------------------

Blender 5.3 already stores layers: ``bAction.layer_array`` and ``layer_active_index``; ``ActionLayer.influence``,
``layer_flags`` and ``layer_mix_mode`` (Replace, Offset, Add, Subtract, Multiply). Its evaluator loops over every
layer, but upstream limits an Action to one layer (``ActionLayers.new`` refuses a second; keying uses
``Action::get_layer_for_keyframing``, the first layer) and keeps ``influence`` and ``mix_mode`` out of RNA
(``#if 0`` in ``rna_action.cc``) because "there is no guarantee that the mixing that is currently implemented is
going to be mathematically identical to the eventual implementation". Upstream ``main`` (checked 2026-11-26,
``33d4aef3e17``) has no newer layered-animation work.

Angelo lifts the one-layer limit and enables upstream's RNA block, shaped like upstream's own direction so the work
merges cheaply or is dropped when upstream ships it (``scripts/angelo/early_adoption.json``,
``layered-animation-layers``):

* the blend math is upstream's NLA math (``anim_sys.cc``: ``nla_blend_value``, ``nla_combine_value``,
  ``nla_combine_quaternion`` and their inverses), restated in ``animrig/intern/action_layers.cc``: Replace, Add,
  Subtract and Multiply are the NLA blend modes of the same names and Offset is the NLA's Combine. Each layer above
  the bottom one blends as the same strip stacked in the NLA would; the Action's bottom layer is taken whole,
  upstream's rule for it, where the NLA would weigh the lowest strip by its influence (Evaluation);
* ``get_layer_for_keyframing`` returns the active layer (upstream's hook for it), and ``channelbag_for_action_slot``
  returns the active layer's channelbag, so the Dope Sheet, Graph Editor, keyframe tools and Python helpers work on
  the active layer with no change of their own;
* mute and solo are two Angelo-owned bits of ``layer_flags`` (``Layer::Flags::Mute`` = 2, ``Solo`` = 4). Upstream's
  ``Enabled`` bit ("cleared to mute") is never set by upstream, so every existing layer has it cleared; reading it as
  mute would mute every file. Reconcile with upstream's bit at the base move that implements it.

Upstream fixes on the way: ``Action::layer_remove`` now frees the layer's strip data (upstream frees the strips only,
leaving their channelbags in the Action), and every Action read from a file, linked ones too (an appended Action is
read linked, then made local; the pose library writes into an asset Action read from its file), is swept of strip
data no strip uses (``Action::strip_keyframe_data_remove_unused``, last to first, each kept strip on its own data);
the pose library resolves the data through its strip, and Modify Pose Asset refuses an Action that is not a single
layer with a keyframe strip and at least one slot, before saving or pushing Undo. Stated limit: the sweep scans the layers and strips for each data entry and reallocates the
pointer array for every orphan, so its worst case is quadratic in the entries. And ``move_slot`` moves a slot's channelbags on every layer, each into the
destination layer at the same index only when that layer plays the same way (mix mode, influence, mute, solo; two
bottom layers need only agree on playing), else into a new layer on top with the source layer's settings, in the
source's order; a source bottom layer landing above another is made Replace at full influence (it played whole; a
silent one, at influence 0, stays silent), and an
empty destination first gets a bottom layer like the source's, so a bag keeps whether it plays whole or blended. Solo
stays Action-wide there, as in any Action.

Native whole-Action readers and writers use ``fcurves_all_layers(action, slot)`` (every layer's curves of a slot,
bottom first), never the active layer's: renaming a bone or path (``BKE_action_fix_paths_rename``, ``rename_paths_action``),
removing curves (``action_fcurves_remove``, the sequencer's strip curves), "is this slot animated" and its frame
range (``is_slot_animated``, ``has_keyframes``, ``get_frame_range_of_slot``), Clean Empty Animation Data, NLA Apply
Scale. The NLA's evaluation domain reads only the layers that play (``fcurves_of_playing_layers``). An Action with
several layers, or one whose single layer is muted or at influence 0, evaluates through the stack wherever it plays
(``action_plays_one_layer``): as the active Action and as an NLA strip (``nlasnapshot_from_action``), quaternions
blended as one, a layer that does not play left out. Keying several
channels at once (the I key with no keying set) takes upstream's batch path only with one layer; with several, each
value is solved through the stack like a single key. A file saved for an older Blender writes the bottom layer's
curves for the first slot as its legacy curves (none when the bottom layer has none for it). Stated limits, active
layer only as upstream reads them: the Action-constraint duplicate on Add Armature, Mirror Action, the pose library's
Blend into Action and the sequencer's backup copy. NLA Apply Scale retimes keyframes only (upstream's iterator skips
curves baked to samples), and a strip's value F-Modifiers on a layered Action apply to every composed channel,
whatever a curve's own modifier-off flag; a curve whose group is muted only through RNA (the editors mute its curves
too) or that is flagged disabled still plays in a layered Action's NLA snapshot but is left out of the NLA's channel
domain.

A file with several layers opens in stock Blender 5.3: its evaluator blends every layer with its placeholder math
(Replace is ``value * influence``; Offset is a lerp), ignores mute and solo, and its editors show the first layer.
Merge or flatten before handing a file to stock Blender or to another application.

Evaluation
----------

``evaluate_action`` (``animrig/intern/evaluation.cc``): a single layer is evaluated exactly as before (no extra cost).
With several, the layers that play (not muted; while any layer is soloed, only soloed ones) are blended bottom to
top (``internal::evaluate_layer_stack``):

* a layer with influence 0 is skipped (it does not play);
* the Action's bottom layer (index 0), when it plays, is taken whole: its influence and mix mode do not apply
  (upstream's rule; the NLA would weigh it by its influence). Every other layer blends by its own mix mode and
  influence, over the layers below or over the channel's default when none below plays: muting or soloing away the
  bottom layer never makes the next layer's influence or mix mode moot. The panel says so on the
  bottom layer (``BOTTOM_NOTE``), and shows a bottom layer's influence only when it is 0, so it can be raised;
* a channel no lower layer animates blends onto the property's default value: zero, the unit quaternion, zero
  axis-angle, one for proportional properties (scale), RNA's default otherwise; the NLA's rule. Never the property's
  current value, which animation itself writes (flush to original) and would feed back every frame.

Mix modes, for lower value ``l``, layer value ``v``, influence ``w`` and default ``b``:

``REPLACE``  ``l (1 - w) + v w``.
``OFFSET``   ``l + (v - b) w``; proportional channels ``l (v / b)^w``; quaternions ``l @ v^w`` (the four elements
             together; rotations compose). The default for a new layer: a layer keys offsets from rest.
``ADD``      ``l + v w``.  ``SUBTRACT`` ``l - v w``.  ``MULTIPLY`` ``l (1 - w) + w l v``.

Keying into a layer
-------------------

``insert_keyframes`` (``animrig/intern/keyframing.cc``), with more than one layer, keys the active layer with what it
needs for the whole stack to show the current values (``layer_keying_values``): the wanted values are inverted
through every playing layer above it (top first, by its blend) and then through its own blend over the layers below.
The key is a transaction: every curve it may touch (the anchors' and the key layer's, for the elements it writes) is
saved, the anchors and the key are written by Blender's own writers (with the flags, masks, locks, Only Insert
Available and NLA remapping those apply), and the stack is evaluated at the frame (``layer_stack_values``). If an
element it keyed does not play what was wanted (a Replace layer at full influence above that supplies another value,
a zero lower value under Multiply, a rotation past an Offset layer's reach, a fraction a curve keeping whole numbers
rounds, a locked curve, a quaternion written in part), every touched curve is put back (a curve the key made is
removed, one it added to gets its keys back) and Blender reports "Due to the NLA stack setup, no key was inserted",
as it does for an NLA strip that cannot take a key: a refused key changes no frame (each changed curve keeps its own
modifier nodes, so RNA references and a Cycles modifier's curve stay valid, and loses one a writer added: Cycle-aware
keying's Cycles). A committed key that changed any curve it touched (an anchor, a cycle range Cycle-aware keying
completed, an added modifier) reports success, whatever its writer reported. A requested element the key layer cannot
give (Multiply over 0) is refused rather than passed by the replay's tolerance, and a non-finite value never replays.
A discrete element is solved as a value its curve plays exactly through the stack (a curve keeping whole numbers
tries its rounding and the whole numbers either side, one the viewport makes for an integer, boolean or enum property
included; a fraction its float neighbours). An anchor is written only where its layer can hold it: one the key
layer's own key hides (a full Replace re-key) or a curve keeping whole numbers cannot give (0.5 under a 50% Add) is
left out, and the key layer takes the pose over what plays below; a written anchor is replayed before the key layer
is solved over it, so the key never conceals it, and one that does not play what was solved (its writer gave the curve
flags that round it) is taken back out the same way; an anchor layer that blends a quaternion whole is anchored only
when all four elements are keyed; under Only Insert Needed an anchor that changed what plays makes the
key a success even when the key layer's own key stays. Under an NLA remapping that corrects values (the Action's own
blend or influence, or upper tracks), a discrete channel keeps the Action's existing raw value whenever blending that
raw value forward through the NLA context (``BKE_animsys_nla_eval_keyframe_values``) displays the posed value after
RNA truncation and integer range clamping (``layer_keying_targets``), so a neutral re-key moves no other frame even
under an upper strip that animates the channel (an additive or multiplicative strip included); a changed pose keeps
the NLA-remapped value. An Offset quaternion is compared as a rotation (allowing the equivalent opposite sign ``-q``)
when all four components pass through (the remapping is the identity, or the edited strip is a full-influence Replace
strip and no upper strip evaluating at the frame plays a curve for them on any playing layer,
``BKE_animsys_nla_remap_channel_passes_through``), and component by component otherwise. The transaction checks the
Action against the remapped values, and the final NLA result can differ. Stated limit, NLA Combine remapping with
layers: stock Blender's NLA Combine inverse (``nla_combine_quaternion_get_inverted_strip_values``) does not try the
equivalent opposite quaternion sign and does not verify forward NLA playback, so keying a reachable or out-of-reach
rotation can commit a different pose (for example, keying -150 degrees over a +150-degree lower strip in a 40% Combine
strip plays +138 degrees; +120 degrees at 25% exceeds the strip's 90-degree reach), matching stock Blender's own NLA
keying. An anchor hidden by a full-strength Replace curve at or above the key layer (nothing below ever shows) is not
written. Stated limit, a constructed corner: a full-strength Replace of one quaternion component can hide a lower
anchor that an intervening Offset needs, causing a reachable viewport key to be refused. A key layer at influence 0 under ordinary Action keying takes the posed value
(after NLA remapping) as it is, with no layer inverted for it, since it plays nothing of it. A mirrored scale solves through
the forward blend's linear branch, and so does a ratio the power branch cannot store (0.5 at 0.5% needs 0.5^200).
An Offset layer's quaternion is keyed whole: a key of one element (Insert Single Keyframe on W) writes all four, as
Blender's NLA Combine keying does, unless the NLA remapping refused the key; the Action's bottom layer plays its
elements as they are whatever its mix mode, so there each element is keyed alone. Layers above stay as they are.

Only the Action's bottom layer plays its values as they are: any other layer, even the only one playing over a muted
bottom, is keyed with what its blend over the defaults needs.

Anchor: a channel no playing layer below the active one animates is first keyed, with the value that makes the stack
show its current value at the frame (solved through the anchor layer's own blend and those above it:
``ActionLayer.anchor_value`` for Python), into the bottom playing layer. Both routes solve the anchor before any key
is written, with the key layer as it is (and with its settings as the same edit sets them, unmuted, say), then the
key over it: a first key adds to the pose (an Offset of +2 moves 4 to 6), a re-key changes no other frame, and a key
replacing the layer's own value takes the element to the value below it. A discrete value (integer, boolean, enum)
the stack shows as it plays is solved as the raw value the stack writes (``layer_keying_targets``: a 0.75 shown as 0,
or a -1 clamped to 0 on an unsigned integer, keeps its raw value), so keying what is shown moves no other frame; a changed value is keyed as given. An element of a
quaternion that an Offset layer blends anchors all four (the blend fills the elements it does not key with the
identity's, so an anchor of one element would snap the pose). A full-strength Replace layer that already supplies
the wanted value is reached by any value below it. An anchor its layer's mix mode cannot reach (Multiply over a zero
default, a quaternion beyond the layer's reach: the forward power turns at most a full turn times the
influence, so 0.18 degrees at 0.05% and 0.3 degrees is out of reach, checked by replaying the stored value through
the float blend playback uses and measuring its error in double precision) is refused (``ANCHOR_UNREACHABLE``) for that element only, before any
key is written (the agent's keys are given in the layer's own values, so the anchor alone keeps the pose), so the edit changes nothing (keys, their selection, settings, a just-added layer, a slot the edit
assigned or made and the remembered slot name; an ADD finds or makes its slot but assigns it only once the edit has
succeeded, since assigning an untyped legacy slot gives it the object's ID type and identifier for good, so a refused
ADD leaves such a slot untyped); viewport keying instead leaves such an anchor out and solves the key layer over
what plays below, refusing only when that key does not play the pose (``insert_keyframes``, above)
(``layer_anchor_for_keying``, ``layer_animated_below``, which looks the element itself up, so
every element of an array of any length, a long custom property's included, is anchored); the active layer's key is then the
identity offset at that frame. Without it the channel would blend onto its default and the object would jump to rest.
Only Insert Available and Only Replace keying skip the anchor. ``anim_layers.write_keys`` (the panel's and agent's
keys in a layer's own values) asks the same rule, ``ActionLayer.keying_anchor(slot, data_path, index)``
(``layer_keying_anchor``), so there is one anchor rule (the agent's keys anchor a quaternion whole or not at all: one
animated in part below is refused, ``ANCHOR_UNREACHABLE``, where any contributing Offset layer above the bottom
(playing, influence above 0, solo-aware) holds a playing rotation curve, receives keys on an unmuted one, or receives
anchors for the rotation, since anchoring the rest would join them into another rotation; a full-strength playing
Replace layer's own write needs no anchor): into the bottom layer that contributes (playing, influence
above 0), never a muted one; only a curve that plays (on such a layer, not muted, not empty) counts as supplying
the element below. A curve the person muted on the anchor layer is never overwritten: that element is left
unanchored (it blends onto its default, as before anchoring existed).

Merge down and flatten
----------------------

``Action.layers.merge_down(layer, frame_start, frame_end, step=1)`` (``layer_merge_down``; a collection function like
``remove``, so the merged layer's Python reference is invalidated and raises ``ReferenceError``): for every slot the upper layer
animates, the stack through the upper layer is sampled every ``step`` frames (and at ``frame_end`` unless the grid
lands within 1e-4 of it) and solved for
the lower layer alone over the layers below it; the lower layer's keys in the range on those channels are replaced by
the samples and its F-Curve modifiers on them removed; the upper layer is removed and the lower becomes active. The
modifiers' effect, like the upper layer's, is kept inside the range only, so a merge that should keep how the
animation plays samples every frame that plays: Angelo's merges (the panel, ``angelo.anim_layer``, the typed kind)
sample the scene's range and at least one frame past each end by default, a whole number of steps so the samples
stay on the scene's own frames (``MARGIN``: motion blur up to a one-frame shutter on the first and last frames; a
longer shutter reads further and needs a wider ``frame_range``) and refuse a range shorter than the scene's (``MERGE_RANGE_SHORT``; a 24-frame Cycles
walk merged over frames 1-24 of a 250-frame scene would stop at 25). Frames further out play the lower layer's own
keys: a simulation whose cache starts before the scene (cloth or rigid-body pre-roll) needs a ``frame_range`` that
covers its first frame. Channels only the lower layer animates keep their keys. Both
layers are treated as playing; solo is ignored and layers below keep their mute. Refused, changing nothing: the bottom
layer, a lower layer with influence 0, a slot with no user to resolve its channels on, more than 144,000 samples per
channel (the start and, unless the grid's last frame lies within 1e-4 of it, the end included;
``anim_layer_rules.sample_count`` counts as the native code does, so the agent's bounds
refuse first); from Python a refusal raises ``RuntimeError``. Returns the keys written (``key_count``). The merged animation
equals the stack at every sample; between samples it follows the lower layer's interpolation, so a ``step`` of 1 is
exact on whole frames. Each sample evaluates every layer once and reuses the results for the stack below and the
whole stack.

The typed kind runs on a private stage scene that carries the person's frame range and frame rate (as it carries the
current frame), so its merges sample the live scene's frames. A program is bound to that timeline: one whose range
or frame rate changed after it was staged, before a preview is accepted or the program commits, is refused
(``STALE_CONTEXT``, ``program_frames.timeline``) and observed again. A program that sets the range or frame rate
itself cannot also merge (``MERGE_RANGE_SHORT``): the merge would cover the range before the change; set the range
in a program of its own first.

Merge All (``anim_layers.flatten``; the agent's ``FLATTEN``; ``Action.layers.flatten(frame_start, frame_end,
step=1)``, ``layer_flatten``) merges every playing layer into one in a single pass: the stack is sampled as it plays
and the lowest playing layer keyed with the samples; it becomes the bottom layer (taken whole), the other playing
layers are removed and muted layers stay, above it, in their order. Sampling the stack as it plays keeps playback
when the bottom layer is muted (the lowest playing layer blended over the defaults before; its own curves are then
rewritten too), and no pair of layers has to solve another's value, so a stack pairwise merges could not express
(Multiply over zero) merges as well. Everything is checked first (``flatten_plan``, ``flatten_checks``, and the same
natively), so it is all or nothing: refused while a layer is soloed or any playing layer has influence 0 (its keys
would go with it), or for the per-curve cases below. As with Blender's own removal functions, Python references to
the removed layers must not be used afterwards.

Merge Down also replays each solved sample before it writes (``merge_sample_replays``): the lower layer's value as
its curve evaluates it (rounded only where that curve keeps whole numbers) blended over the layers below
must give the stack's value again, element by element as the Action outputs it: a quaternion's components with their
sign (q and -q are one rotation but not one output) and an integer, boolean or enum value raw and exactly, because a
layer above the pair, or an NLA blend of the Action (a strip playing it, the Action's own blend), consumes the raw
output before RNA receives it, and any gap, however small next to the value, can cross an integer there (4096.0039
rounded to 4096 under a full Subtract strip over 4098 shows 2 instead of 1). Whether a destination curve rounds is its
own: an F-Curve flagged to keep whole numbers (``FCURVE_INT_VALUES``, what Blender gives an integer, boolean or enum
property's curve, and a curve the merge makes for one) rounds what it evaluates, one without the flag (a script's)
holds a fraction as it is (``destination_rounds``). A quaternion beyond the layer's reach, or a rounded value that
blends to another, is refused with the frame named; where both quaternion signs replay, the one that keeps the
components is keyed. A quaternion an Offset layer blends (the upper layer, or a lower one that is not the bottom: the
bottom plays whole, whatever its mix mode) is solved, replayed and written whole; one whose stack output leaves a
component to the object (a Replace layer keying X alone, so W comes from the object) is refused, since writing it
whole would key that component from the identity and change the pose. A merged curve that is muted, or whose element lies past its property's (an array that shrank),
would lose its keys and is refused too, as is merging a layer at influence 0 (``LAYER_SILENT``: it plays nothing, so
merging would only delete its keys). Merge All keys the stack's raw output too: a quaternion as played, a discrete
sum as it is (a boolean summed to 2 stays 2), and a fraction into a curve that holds it. A fraction a curve keeping
whole numbers cannot hold (a boolean blended to 0.75, 4096.0039) would change what plays or what an NLA blend of the
Action reads: Merge All refuses it with the path, value and frame named, and nothing is merged. A curve that plays
nothing (no keys, samples or generating modifier) writes nothing and is neither resolved nor checked, muted or not.
A solved value that misses its exact replay by float rounding is retried element by element with its float
neighbours (or, into a curve keeping whole numbers, the whole numbers either side), so a script's curve that already
plays a sample exactly merges even when the inverse lands one float step away.
Stated limit, float precision, a constructed corner: a quaternion's replay accepts a difference within its tolerance
(1e-5 radians in the solve, 1e-4 per component in Merge Down's replay), so a merge can drop a rotation smaller than
that; if a later 50% Replace to -identity then cancels the merged identity into an all-zero quaternion, which
Blender plays as a half turn about X, that blend shows another half turn than the tiny rotation would have given.
Merge All checks and rewrites only the slots and curves it merges (a
slot only the staying bottom layer animates is left alone; a promoted target's muted curves stay), and a promoted
Offset target's quaternion is written whole, as its blend gives all four elements (a layer of another mode supplies
only the elements it keys, and only those count in the write set and the agent's key bound).

RNA and Python
--------------

* ``ActionLayers.new(name)`` adds a layer on top and makes it active; ``remove``; ``move(layer, to_index)`` (0 is the
  bottom; the active layer stays active); ``active`` and ``active_index``.
* Layer names are unique within the Action (``layer_name_ensure_unique``): ``new`` and a rename add a numeric suffix
  (``Layer.001``), as other data names do, so a name identifies one layer (and its RNA path); the panel names a new
  layer the same way.
* ``layers.new``, ``remove``, ``move`` and ``merge_down`` refuse a linked or overridden Action (upstream's rule for
  animation data: ``!ID_IS_EDITABLE || ID_IS_OVERRIDE_LIBRARY``), since bpy checks editability for properties only
  and the edit would be lost on reload. The panel greys out a locked Action's fields and list, and the typed kind
  checks the live Action its private copy stands for. Stated limit: like every Blender RNA function, upstream's
  ``strips.remove``, ``slots.remove``, ``fcurve_ensure_for_datablock`` and the channelbag and key functions do not
  check editability, so a script can still edit a linked Action (lost on reload); every Angelo route refuses it first.
  A program on an object in NLA tweak mode may be refused at staging with a general code rather than ``TWEAK_MODE``.
  ``keying_anchor`` takes any element index (one lookup per layer), and viewport keying anchors through the same
  function.
* ``ActionLayer.influence``, ``mix_mode`` (upstream's enum), ``mute``, ``solo``,
  ``keying_anchor(slot, data_path, index)``; ``ActionLayers.merge_down(layer, ...)``.
* ``bpy_extras.anim_utils.action_get_channelbag_for_slot`` returns the active layer's channelbag (with several
  layers, only the active layer's: the one rule ``anim_channels.channelbag`` and the ``keyframes`` check follow), and
  ``action_ensure_channelbag_for_slot`` ensures it on the active layer (doc/angelo/python_api_changes.rst).
* Writers that put absolute values into one layer refuse an Action with several: ``bake_action`` raises, Bake
  Action (``nla.bake``) with Overwrite Current Action reports it (merge first, or bake into a new Action), and the
  add-on's own absolute writers (retarget, root motion and game-rig bakes, held rest keys, hand grab keys, face
  capture takes) take their channels from
  ``anim_channels.absolute_channelbag``: the bottom layer's channels while the bottom layer is all that plays for
  the slot, else refused (``ACTION_LAYERED``); a linked or overridden Action is refused first (``ACTION_LINKED``).
  "Plays" is the native evaluation's: a layer muted, at influence 0, or left out by a playing layer's solo (a muted
  layer's solo is ignored) does not; an upper layer counts only with an F-Curve that evaluates (a path, not muted,
  keys or modifiers); a single muted layer plays nothing. A new, empty layer on top changes nothing. AI in-betweens
  read the same rule and bottom layer through ``motion_layers`` (``absolute_refusal``, ``bottom_channelbag``: one
  copy), and take their starting values only from curves that play (``motion_layers.playing_curves``), so a muted
  or influence-0 layer's keys never stand in for the pose. A destination with a curve baked to samples (Keys to Samples) is refused too (``CURVE_SAMPLED``): keys need
  a keyframe array, and natively no key is added beside samples (``insert_vert_fcurve``, ``keyframe_points.add``).
  Writers of several Actions check them all before the first write: Extract Root Motion resolves each clip's own
  (action, slot), one bake per pair, without assigning anything (``root_motion._destinations``; a clip with no slot
  plays nothing and is left alone), bakes into exactly that slot and restores the rig's slot (an unassigned one
  too), remembered slot name and fractional frame; face capture checks every owner again at Stop
  and Key. Bake Action (``bake_action`` and the operator) refuses a linked or overridden Action as well as a layered
  one. Curves "play" by Blender's own test (``FCurve.is_empty``), so a curve baked to samples counts.
* Readers that ask whether something is animated at all read every layer (``anim_channels.every_curve`` /
  ``owner_curves``: camera autofocus, physics export, Edit Bevels' revision, motion world facts), never the active
  layer alone (Apply Scale's keyed-scale test, the shape-key value check and motion facts too); the retarget fast
  path (``rig_pose_write.PlainPoses``) takes a layered source, a muted or silent single layer, or a muted curve
  through evaluated playback, since its pose is what plays, not the curves. Stated limits: the agent's generic note
  on channelbags names the active layer's (model-facing text, unchanged); AI In-between's hand-over of a linked
  source Action and Make Game Rig's slot on a linked source are their owners' (inbetween-rigs, W-10). The engine
  preflight's ``animation_layers`` section (``anim_layers.export_section``) names exported objects with several
  layers: sampled exports (FBX, glTF's default) play every layer, an exporter set to read curves writes the first
  strip only (the glTF exporter reads the first layer that has one). Stated limit: glTF's Actions export finds an
  armature object's own transform channels through that strip before sampling them, so one keyed only on an upper
  layer is left out; merge the layers first.
* A new layer has no strip; ``anim_layers.keystrip`` adds the infinite keyframe strip every layer holds, and keying
  adds it on the active layer as needed.

People
------

The **Animation Layers** panel (``anim_layers_ui``) in the 3D view's sidebar (Animation tab), the Dope Sheet's (Action
tab) and the Graph Editor's (F-Curve tab): the active object's layers top first, each with its name, influence (not on
the bottom layer, which is taken whole), solo and mute; add (Offset at full influence), remove, move up and down; the
active layer's mix mode and influence; **Merge Down** and **Merge All** over the scene's frame range. Selecting a
layer makes it active. Each button is one Undo step named as its label; Merge Down and Merge All are disabled, with
the reason as their tooltip, when the rules would refuse them (nothing below, a muted pair, solo, one playing layer,
a layer below at influence 0). The panel's merges are the person's own bake, as Blender's Bake Action is: the agent's
key bound (Rules) does not apply to them, also when a script calls their operators (``angelo.anim_layer_merge``,
``angelo.anim_layer_flatten``); a script can write unbounded keys anyway, and a huge rig at a small step can take as
much memory as Bake Action does. Chat bar :menuselection:`+ --> Rig --> Animation Layers` opens the 3D view's
sidebar on that tab; from a window with no 3D view (a popped-out chat) it says so.

Rules
-----

``anim_layer_rules`` checks every edit before it writes anything, for the panel, ``angelo.anim_layer`` and the
typed kind alike; a refusal's ``details["reason"]`` (the typed kind's code) is one of ``REASONS``:

* layers: ``LAYER_NOT_FOUND``, ``LAYER_AMBIGUOUS`` (two layers share a name, from a file made before names were
  unique), ``NAME_TAKEN``, ``NO_LAYERS``, ``NO_ANIMATION``, ``TOO_MANY_LAYERS`` (32), ``INDEX_RANGE``;
* the animation (``editable``, also every button's poll): ``LINKED`` (a linked object, or a linked or overridden
  Action: make it local first) and ``TWEAK_MODE`` (the NLA is in tweak mode, where the Action plays in strip time);
* keys (``admit_channel``, ``admit_keys``): a path must resolve on the object to a numeric, animatable, writable
  property of the object itself. Refused: ``data.`` paths (``OWNER_TYPE_MISMATCH``: the object data, shape keys
  included, has its own Action; key it with ``keyframe_insert``), paths into another datablock (``ID_POINTER``:
  ``parent``, ``active_material``, a constraint's ``target``), ``NOT_ANIMATABLE`` (names, matrices, pointers),
  ``NO_PROPERTY``, ``RNA_ARRAY_LENGTH``, ``DRIVEN`` (a driver overrides the keys; other drivers stay),
  ``ANCHOR_UNREACHABLE``, and the shared
  animation bounds ``TOO_MANY_CHANNELS`` / ``TOO_MANY_KEYS`` (``anim_channels``: 1,024 channels, 8,000 keys);
* merges (``merge_down_reason``, ``flatten_plan``, ``merge_pairs``, ``flatten_checks``): ``NOTHING_BELOW``,
  ``LAYER_MUTED``, ``LAYER_SILENT``, ``LAYER_ZERO_INFLUENCE``, ``SOLO_SET``, ``ONE_PLAYING``, ``SLOT_NO_USER``, ``MERGE_RANGE_SHORT``,
  ``MERGE_SAMPLED`` (any curve baked to samples, Keys to Samples, in the lower layer's channels of a slot the merge
  writes: it has no keys to replace; convert it back first; natively refused too, the whole channelbag, so no
  component footprint reaches one), ``CURVE_SAMPLED`` (keys asked for on a path that a layer holds baked to
  samples), ``MERGE_UNRESOLVED`` (an upper curve whose path does not resolve on its slot's user: its keys would go
  with the layer), ``MERGE_LOCKED`` (a lower curve the merge would replace keys in is muted, locked or in a locked
  group, or a merged curve that is muted), ``MERGE_TOO_MANY_SAMPLES``, and on the agent's routes ``TOO_MANY_KEYS``
  for samples x channels written (Merge All: every channel its single pass rewrites), so an object the agent edits stays bindable and checkable (``anim_channels``'
  observation budget). The native merge checks every slot before it writes anything and refuses the same cases, plus
  a sample the lower layer's mix mode cannot reach; it builds each merged curve's keys in one pass. The panel shows
  these refusals in its own translated words; the native reports translate their templates before filling them in.
  ``angelo.anim_layer``'s JSON parameters are checked for the schema's shape (types, required fields, the
  ``[frame, value]`` pair) before anything else, so a malformed ``keys`` is a ``VALIDATION`` refusal; bounds keep
  their own codes. The layer operators push their Undo step themselves (no ``UNDO`` flag, as a script run gets no
  step from Blender), none inside an agent script (the host's one step) or where Undo cannot run. A native refusal past these
  checks is one only the samples show (Merge Down: no value in the lower layer replays a sample; Merge All: a discrete
  output its curve cannot hold): ``MERGE_FAILED``, a ``VALIDATION`` refusal naming the path and frame, which changes
  nothing either. The sample cap is counted the
  same way natively and in Python (``sample_count``, doubles from the single-precision parameters), so the two never
  disagree at the boundary. The end frame is sampled unless the grid's last frame lies within 1e-4 frames of it, and
  a fractional step's grid follows the single-precision start and step.

Agent
-----

The ``anim_layer`` kind of ``angelo_scene_program`` (``anim_structure_spec``; kernel ``anim_layers.apply_typed``): the
same ``anim_layers.run`` on the staged object's private Action copy, which commit puts back (the ``animation``
family); an object with no Action gets one in the stage, its slot named after the live object. Operations ``ADD``
(``layer``, ``mix_mode``, ``influence``, ``keys`` ``[{property, index, frames [{frame, value}]}]`` in the layer's own
values, ``cyclic``), ``SET`` (also ``name``, ``mute``, ``solo``), ``ACTIVATE``, ``MOVE`` (``to_index``), ``REMOVE``,
``MERGE_DOWN`` and ``FLATTEN`` (``frame_range``, ``step``); ``layer`` null is the active layer. Typed edits are
journaled and approved like every program (no script). Its stated results are checked through the ``nla`` check's
layer fields (``layers`` with name, mix mode, influence, mute and solo; ``absent_layers``; ``active_layer``), whose
details name what was missed; ``MOVE`` of a named layer checks its ``index``. A refusal's code is its rule's reason
(Rules). The feature guide's ``anim_layers`` entry teaches it with a neutral example, an Offset "Correction" layer at
0.85 keying a bone's quaternion over two keys, which no live-eval task shares (a strength margin of 0.1, channels, the
layer's name and every two-word phrase of a task's prompt; pinned by ``test_native_anim_layers``). The typed keyframe operations and ``keyframe_insert``
work on the active layer. ``angelo.anim_layer`` (parameters ``anim_layers_spec.PARAMETERS``, one operator property
each, ``keys`` and ``frame_range`` as JSON; its INFO report is the receipt) is the same operation for scripts and F3.
The ``keys`` parameter travels on the property ``keys_json``: RNA reserves ``keys`` (a Python keyword or a mapping's
``keys``/``values``/``items``/``get`` cannot name a property), and the operator gives it back its parameter's name.

Why typed: in the first live run (Opus 5.5, 2026-11-27) the guide's script route was declined under the default
approval mode, and the agent, finding no typed way to reach layers, stacked NLA tracks instead.

Validation
----------

``test_native_anim_layers`` (host): the parameters' defaults and refusals, keys by element, the declaration registers
under the shared rules with every parameter an operator property of the same default, the validators' tables
read-only, the rules on stand-ins (paths, merge reasons, Merge All's plan, the scene range, sample counts), the
checks (MOVE's index) and receipt, the feature guide entry, its example matching no live-eval task, and the + menu
row. ``test_native_translation_register`` (host): German entries address the person formally (the ratchet).

``test_blender_anim_layer_rules`` (background, no GPU): Merge All all or nothing at influence 0 with its buttons
disabled, the native refusal a RuntimeError that changes nothing; a merge keeping a Cycles walk below on every scene
frame and a shorter range refused; the one anchor rule with a muted bottom layer; unique names; channel refusals that
make no Action; the agent's merge bound and the panel's unbounded Merge All; bake into a layered Action refused (the
function and the operator), the channelbag rule shared by ``bpy_extras``, the kernels and the ``keyframes`` check;
the engine preflight's section.

``test_blender_anim_layers_agent`` (background): the typed kind's operations committed with their checks, one Undo and
Redo each, and every refusal by its code. ``test_blender_anim_layer_tasks`` (background): the live eval's set without
a model, each task failing as its fixture leaves it, passing after the right edit and failing the close wrong one.
The set's held-out tasks are ``camera_shake_20`` and ``lamp_swing_40``. ``breathing_30`` is not held out (the
guide's example matched it until the -v5 head), and ``target_bob_70`` is held out only against the guide from -v6 on:
it was written in the same commit as -v5's "Squash" example (one axis, a cyclic shape, 0.65 against 0.7), so a run
on an older guide does not count it. The leak guard compares strength (a 0.1 margin), channels, the layer's name and
each task prompt's two-word phrases (each word two letters or more, one of them four or more;
``test_native_anim_layers``), and
``test_native_eval_leaks`` keeps each task's graded literals out of any one shipped file.

``test_blender_anim_layers`` (background, no GPU): one layer plays its curves; Offset adds location, composes
quaternions (against ``mathutils``) and multiplies scale; Replace, Add, Subtract, Multiply; mute, solo and zero
influence; keying with Replace and Offset active layers between a layer below and one above gives the posed location
and rotation; anchoring for the operation and for ``keyframe_insert``; merge down and flatten within 1e-4 at quarter
frames for an object and an armature's bones (a cyclic bone layer); ``bpy_extras`` follows the active layer; a
custom property on a layer; move keeps the active layer; merge refused for a slot with no user; save and reload;
``angelo.anim_layer`` and its refusals; frame-change cost for 1 and 4 layers on a 60-bone rig.

Cost
----

Recorded by ``test_blender_anim_layers`` (``frame_change_ms``) on each run; numbers in the lane's hand-over notes.
One layer runs the unchanged single-layer path.
