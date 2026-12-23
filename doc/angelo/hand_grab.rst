.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Hand Grab
=========

Non-modal 3D-view corner card for finger-to-prop posing within a chosen clearance, checked on the mesh Blender
shows: a Wrap or Resolve that cannot keep it (to 0.05 finger radii) is refused with the reason and nothing is posed,
and a mesh whose modifiers it cannot verify is refused naming the modifier; Release opens a grasp. Open from chat bar
:menuselection:`+ --> Rig --> Hand Grab` or **F3** > **Hand Grab** (``angelo.hand_grab_card``).

Controls and execution
----------------------

* Automatically detects the selected Armature and prop Mesh objects (holding targets by ``session_uid`` via
  ``card_identity`` so renames are tracked cleanly and missing targets show an actionable prompt).
* **Hand Side**: ``Left``, ``Right``, ``Both``.
* **Mode**: ``Wrap``, ``Resolve``, ``Release``.
* **Clearance**: ``Flush``, ``1 mm``, ``2 mm``, ``4 mm``: millimetres in the scene, passed as the operator's
  ``clearance_mm`` and converted for each hand by its finger radius and the armature's scale (the receipt's
  ``clearance_used``). The operator's ``clearance`` stays in finger radii for the agent.
* When the hand's mesh cannot be found (no mesh, or several, deformed by the armature) the card says so and Apply is
  off, instead of a press that would be refused.
* **Toggles**: ``Thumb opposition`` (maps to ``grip_style="AUTO"`` vs ``"SURFACE"``) and ``Multi-frame animation``
  (bakes across the scene frame range).
* **Apply Hand Grab** runs ``bpy.ops.angelo.hand_grab_prop`` as a single Undoable step and reports wrapped digit count
  and maximum penetration in millimetres (``0.000 mm``).

What a grab claims
------------------

A grab is offered (the operator returns FINISHED, the staged action applies, the read-only RIG solve returns
operations) only when every active digit's deepest skin vertex, and the palm's against an external prop, is within the
clearance asked for (``hand_prop_settle.allowed_depth``: the clearance's own depth when negative, plus 0.05 finger
radii of bisection precision). Otherwise nothing is posed and the refusal says why (``hand_grab_verdict``):

* ``penetrating``: the parts (digits, palm) the prop stays inside however the fingers open, with the deepest
  millimetres. The agent's refusal (``CHECK_FAILED``) lists each part and depth; the person's message is translated.
* ``missed``: a wrap that brought no digit into contact (the prop is out of the hand's reach).

* ``outside``: a control the grab would write also moves deforming bones outside the grabbed digits (a shared curl
  control); refused with the bones named.

Any modifier stack on the skin is checked on the mesh Blender shows. Refused before solving, by name
(``hand_grab_displayed.blocker``), is only what has nothing to check: particles drawn on the skin as strands or
points, a skin drawn without itself (Show Emitter off), and object instancing on the skin (its vertices or faces
instancing children, a collection, particles shown as objects): a 2.3.0 limit, refused naming the object or particle
system. At the read, a modifier that drops the parts' attributes is refused by name; a stack that
shows a copy of the hand against the hand itself (a Mirror plane through it, an overlapping Array copy) is refused
as ``copy`` naming the stack's first modifier that builds geometry, since which is the hand cannot be told there;
for a grab of the body itself, anything the skin shows besides its mesh is refused as ``instancing``. A prop collides as its evaluated mesh plus the meshes it
instances (Geometry Nodes, particles as objects); a prop that shows other geometry (curves, points, volumes,
particles drawn as strands or points) or instances children from a vertex or face instancer anywhere among its
instances is refused naming that instancer. Surfaces are those Blender draws (``hand_grab_displayed.shows_self``): an
object with particles, instancing or Geometry Nodes instances draws its own mesh only with Show Emitter / Show
Instancer on, so a prop drawn without it collides as its instances only (none: refused as ``hidden``), and a skin drawn
without it is refused. A staged (agent) grab measures at the destination's frame rate (the stage takes ``fps``/``fps_base`` with the
playhead, before its first evaluation; recorded and checked again at commit) and needs every Simplify setting (``render.simplify_*``: subdivision levels,
child particles that instance colliders...) as the stage shows them, refuses a Simplify setting the scene animates,
and commit checks them again; it refuses a stateful modifier (``hand_grab_displayed.stateful``: Cloth, Soft Body,
Dynamic Paint, Fluid, Explode, Particle Instance, a Geometry Nodes simulation zone or Bake node) on the skin, a prop or
anything their geometry is built from (particle-instanced objects too), and a simulated particle system (emitters,
hair dynamics), on every sampled frame: the stage copies objects without their caches. A
bake checks the modifier rule on each sampled frame, not at the current one. Release converts no clearance.

Every written frame is judged again on the pose Blender shows (``hand_grab_verify.check_frame``): once all hands of
the frame are written, the rig and the props are read afresh and each hand's digits and palm are measured on the mesh
Blender displays (``hand_grab_displayed``), clearance and contact alike, with the props' own contact rules (open-sheet
thickness, back depth, reach; ``hand_grab_verify.measure``). With modifiers that keep the vertices each displayed
vertex is the mesh's own. On any other stack, which part each displayed vertex is comes from Blender itself: the
parts are written as temporary float point attributes (one per digit, the palm, the hand's region, the rest
exemption, each digit's phalanges, and ``known``), which the modifiers carry like any attribute (a copy keeps its source's,
Subdivision and Multires blend them), so a Displace after them never changes it (``measured_on`` says which). A stack
that builds geometry beyond Subdivision and Multires also gets where the solve puts each hand vertex: among the
copies of one displayed point (they carry the same prediction) the one nearest it is the hand's own, and so is any
copy displayed within one finger radius of that one (``OWN_RADII``, a shell); a copy farther away (the other side
of a Mirror, an Array's next copy) is the rest of the body, a collider for a grab of the body. A displayed vertex
counts for every part with any share of it (depth; once per digit, and for each of that digit's phalanges with a
share) and for contact
only when one digit has all of it; one with less than all of ``known`` came partly from no vertex of the mesh and,
like what the skin shows besides its mesh (instances, curves, points), near the hand inside a collider past the
clearance is refused as ``unverifiable``.
A grab of
the body itself is checked against Blender's evaluated body (its own triangles) outside the hand's region, with the
solve's own self-body exemptions vertex for vertex. Triangles are wound once in armature space (a mirrored mesh keeps
its inside inside). No deforming bone outside the written digits may have moved, and a released joint must land
where the release put it. This catches what the forward model does not reproduce (preserve volume, an Armature mask,
a control that lands off, a prop that moves with the rig, a second hand changing the body, a displaced surface). Any
failure refuses the whole grab and puts the pose back. A staged (agent) grab measures in the person's scene's Unit
Scale. The read-only ``angelo_rig_hand_grab`` cannot check its operations once applied, so it withholds them where that
check would be needed (its Armature modifier off in the viewport, deforming by envelopes, preserve volume, a mask or
multi-modifier; before the Armature modifier anything but UV and
normal modifiers, since a weight or data modifier there changes what it deforms while both meshes agree at rest;
after it any modifier that moves vertices or a second Armature; the one rule's blockers, two hands grabbing the body itself, a prop whose shape or placement depends on the rig's pose: found
by ``object_dependencies.walk`` through parents (an armature-object parent too), constraints, modifiers, Geometry
Nodes groups and their inputs, and drivers; a walk cut short counts as dependent) and names ``hand_grab_prop``; its
refusals carry ``refusals`` with code, parts and depths.

Known limits (2.3.0): after the last settle of a wrap, neighbouring fingers are not separated again, so two fingers
may touch each other where the settle closed them (the prop's clearance is still checked on the shown pose). A prop or skin with a particle
system drawn as strands or points is refused even on frames where it shows none yet (Show Unborn off before
emission), and the staged route refuses a simulated object a particle system is set to instance even on frames where
it instances none: both refuse, never certify. A staged grab needs the scene to map time one to one (Time
Stretching), keyed or not. Rigid bodies are refused on the staged route as simulations, baked to keyframes or not
while they keep their rigid body. A program that grabs and then changes the scene's Time Stretching itself is checked
against the live map at commit, before its own change is applied. A program that changes the scene's frame rate
itself is refused by a staged Wrap or Resolve: before the grab the stage's rate differs from the scene's, after it
commit finds the measured rate changed. For a grab that includes the body itself, the displayed body's triangle count
is checked before tessellating it (``hand_grab_displayed``), while the combined body-and-prop geometry budget is
enforced afterward (``hand_grab_read``). Control-rig bake pricing estimates per-frame work from the first hand's
control probe across all frames and hands (``hand_grab_ops``) and can charge Release for displayed-mesh reads that
verification skips. A shell or displacement after the Armature that makes the shown hand fatter
than the cage the solve closes (an outward Solidify, an outward Displace) can leave the grab refused as inside the
prop, never certified. A displacement after an Array that moves the hand past half the distance to its next copy makes
that copy the nearer one: the hand is then judged on it. What the skin shows besides its mesh is read as points:
curves at their control points and point clouds at their centres, so a curve segment or a point's drawn radius can
cross a prop between them; instances nested deeper than 16 levels, or a reference placed more than 200,000 times at
one level, refuse (Blender's viewport may stop drawing nested instances sooner; the reader still checks them). Hair
Curves referenced with Show Instancer off are still read at their control points.

Millimetres: the card's clearance presets and every depth a message reports are scene millimetres (Unit Scale and the
armature's scale; ``hand_grab_verify.mm_per_unit``). An armature scaled unevenly has no single millimetre, so a
millimetre clearance is refused there (``uneven_scale``); depths there are reported at its largest axis scale.

Two steps make a placement solvable where it can be:

* **Opening room**: joint limits run from the rig's rest pose, so a rig whose rest pose curls its fingers (a sculpted
  figure rigged where it stands) could never open them. A grab may open each finger joint as far as straight with the
  segment before it, the curl measured from the bones in the joint's own flex plane (``widen_for_rest_curl``); the
  open end moves only when straight lies beyond it; the curl limit, the thumb and any joint the caller limited are
  unchanged. The result's ``opened_rest_curl`` lists the joints widened.
* **Settling**: the sweeps stop on a contact distance that passes over one stray vertex on a dense mesh; before the
  result is read, a digit whose deepest vertex is still past the clearance moves the least it can toward a pose where
  none is and that stays out of the palm: opened (its spread tried), else the pose it started from, else curled to its
  limits (``settle_digit``); fingers are then separated again and settled once more.

Rigs whose finger bones follow controls
---------------------------------------

On a control rig (Rigify, which Rig from Markers builds, or any rig whose deforming finger bones follow constraints)
``hand_grab_prop`` solves on the deforming chain as Blender shows it and writes the controls that drive it
(``hand_grab_drive``): the bones under the hand get bases that reproduce their evaluated matrices; each written joint's
control is found the way Pose Body finds one (``rig_drive.controls``: by layout and by trying, never by name), judged at
the hand's own scale (twice the wrist-to-middle-fingertip length, so the thumb's own control wins over the palm's);
probing holds the skinned meshes' modifier stacks out of evaluation, since each probe only reads bone matrices (a
grab on a Rig from Markers statue went from 43 s to 4 s); the controls are placed parents first (``rig_drive.write``),
rotation channels only (each control keeps its location and scale). Keys, when asked for, land on the controls. A
joint no control moves is refused by name; a rig whose fingers follow their controls only with a switch set (an IK/FK
property) is refused naming the switch, never left switched. Agent work (typed or scripted) is priced first and
refused past one turn. The receipt's ``controls`` maps each deforming bone to its
control and ``controls_off_degrees`` says how far the evaluated bones are from the solve. The read-only
``angelo_rig_hand_grab`` still refuses such a hand (its ``bone_set`` operations would be overridden) and names
``hand_grab_prop`` instead. Keying refuses only a driver on a rotation channel it keys, not a rig's other drivers,
and writes absolute keys through the shared rule (``anim_channels.absolute_channelbag``: refused while other
animation layers play over the bottom one). It refuses keys that would not play as written (a blended or faded
Action, playing NLA tracks, a muted or faded bottom layer, a time-stretched scene), and every destination curve is
checked (locked, sampled, muted, modified) in the channelbag the flush will write, resolved by the writer's own rule
(``absolute_channelbag`` for the slot it will assign), before any key is written. A staged keyed grab records that it
keyed; commit checks the destination scene's Time Stretching again just before writing (``stage_time_map``), so a map
changed while the preview waited never installs keys that play at other frames.

Validation: ``test_native_hand_grab_clearance`` (host: rest curl, verdicts, held-out hands and props, the evaluated
bases), ``hand_grab_placements.py`` (the placement grid as a table), ``test_blender_hand_grab_rigs`` (in the app:
metaball hands flat and curled, both sides; Rigify's generated rig, keyed and refused cases).

Hand Motion Library (v3.3.0)
----------------------------

Angelo ships a distilled, MIT-licensed 64-take bilateral 60 fps Handcraft motion library (``hand_motion_catalog`` and
``hand_motion_apply``, card ``angelo.hand_motion_card``) spanning 8 categories (Presence, Signals, Dexterity, Touch,
Grips, Manipulation, Climbing, Exchange) including 4 synchronized two-hand partner pairs. Clips retarget onto any
deform or Rigify control rig via bone-roll-invariant anatomical ``(flex, spread, twist)`` frames with rest-curl
compensation, layer non-destructively on dedicated ``Angelo Hand L/R`` and ``Angelo Wrist L/R`` NLA tracks over
full-body motion, optionally settle contact windows against props via ``hand_grab_ops``, or flatten into a single
export-ready Blender 5.3 Slotted Action for FBX/glTF export.
