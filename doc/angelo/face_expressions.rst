..
   SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
   SPDX-License-Identifier: GPL-2.0-or-later

Face expressions and face capture
=================================

Angelo makes the 52 standard facial expression shape keys on any head mesh, fitted to that face from a few landmarks,
and keys a recorded face-tracking take onto them. The expression names are Apple ARKit's public blend-shape list
(``ARFaceAnchor.BlendShapeLocation``: ``eyeBlinkLeft`` ... ``tongueOut``), the names face-tracking apps record and game
engines read, written with ARKit's own spelling so nothing needs a mapping. "Left" and "Right" are the character's own
sides, as in ARKit. The motions are Angelo's own descriptions of each coefficient's public meaning, generated for
each face; nothing is copied from another product.

Steps
-----

Chat bar :menuselection:`+ --> Rig --> Face Expressions` opens a corner card (``face_rig_card``, never modal, so markers
can be moved in the 3D view while it is open) that walks these steps on the selected face;
:menuselection:`+ --> Rig --> Face Controls` and :menuselection:`+ --> Rig --> Face Capture` run their operators
directly; :menuselection:`+ --> Rig --> Live Face Capture` opens the card, whose Live part streams a phone
(below). Every step is also in F3 (and :menuselection:`View --> Angelo --> Rig --> Face Expressions`), so each is
reachable from the keyboard (the corner card itself takes no keys from the 3D view); the two guarded actions
(**Markers Look Right** and **Live Face Capture**) open the Face Expressions card so you confirm markers or start Live
with your own click on the card's button.

1. **Find Face Landmarks** (``angelo.face_markers``): on the active face mesh (Object Mode; its eyeball, teeth and
   tongue meshes selected too when they are objects of their own), markers are placed on the eyes, nose tip, mouth
   corners, lips, chin, brows and jaw hinge. Each marker is an empty parented to the face mesh (collection "Face
   Markers"), tagged ``angelo_face_marker`` with its landmark and ``angelo_face_status`` with how it was found:

   * ``FOUND`` from the mesh's own features, read from its surface (``face_rig_mesh.surface_samples``: 120,000
     points spread over the triangles by area, so a coarse mesh's few vertices never leave a slice unseen), in order
     of trust: its openings (a mirrored pair in the head's upper front are the eyes; one on the middle line below
     them is the mouth, whose ends are the corners and whose top and bottom are the lips); round loose parts mirrored
     in the upper front (the eyeballs, their centres the eye centres); the front-most surface along the head's
     middle line (its largest bump between the eyes and the mouth is the nose tip; below the nose, of the bumps
     within 0.9 eye spacings, the pair with the deepest groove between them are the lips; the chin is the point
     standing out most in front of the chord from the lower lip to the head's bottom); and on a closed face
     (``face_rig_closed``) the closed lids' mirrored bulges across the face near the bridge of the nose (the eyes)
     and where the lips' groove fades out to either side (the mouth's corners);
   * ``GUESSED`` from proportions when the mesh shows nothing (eyes at the bridge, their spacing 0.55 of the face's
     front width with the ears left out; mouth corners 0.42 eye spacings out; the chin 0.6 of the eyes-to-mouth
     distance below the mouth) and always for the brows and the jaw's hinge. Eyes are never read in the top quarter
     of the head (a crown's ornaments and hair), and drops by proportion shrink so the chin stays above the head's
     bottom (never under half an adult's: a short cartoon face). The card marks these "Placed by
     proportion: check it" and the operator's report names them.

   Left/right pairs are mirrored across the face's middle plane (a symmetric face gets symmetric expressions). A
   proposal whose landmarks contradict each other (``face_rig_spec.validate``) is repaired, the least trusted first
   (lips, brows, then the mouth, chin and nose by an adult's proportions from the eyes, last an adult's profile in
   depth too), each named in the notes: the person always gets markers to check, never a refusal. A point placed by
   proportion takes only its depth from the surface, so the placed points keep their order.

   **Finding the head** (``face_rig_section``): a head can be a mesh of its own, a bust, or the top of a whole
   character in one mesh with arms out, hair to the hips, a collar or headphones round the neck, where the mesh's
   total width hides the neck. Its own cross-sections do not: at each height the crossed triangles, joined through
   the edges they share, are separate loops (the neck, each lock of hair, each arm, a collar). The head is followed
   down as the core loop, the one closed around the body's middle (rays from the middle cross it an odd number of
   times in all four directions; an open curtain of hair does not), and of several such loops the one most like the
   core above. The neck is where that core's area falls to a valley under the head (at least 0.6 of the head's widest
   core tall above it, narrower than 0.85 of it) and grows again by half below; a head on its own keeps its whole
   height. Hair or arms beside the head are left out of reading the face. ``up`` is the world's +Z in the mesh's own
   space. The way the face looks (``forward``, Automatic by default; a chosen Face Looks Toward is a world axis) is
   found from the mesh's mirror symmetry (the side-to-side axis, of every horizontal direction in 5 degree steps; read
   on the whole mesh and on the head alone above its neck, each as a share of its own size, and taken from whichever
   mirrors itself better: a body standing in a pose, an arm raised or a step taken, is no mirror, while hair that makes
   the head alone lopsided averages out over a symmetric body; ``face_rig_facing``); a standing body (at least three
   heads tall) faces the way its feet point (the toes reach past the ankles further
   than the heels do); otherwise, of the two ways, the one where the middle line stands out of the surface beside it
   (a nose over its cheeks) and more features are found.

   **Imported meshes** (glTF, FBX, generated characters) split their vertices along every UV and normal seam, so
   read through their own indices every seam would be an opening and every UV island a loose part. When at least 2 %
   of a mesh's vertices share their place with another, topology (openings, loose parts, cross-sections) is read
   with them welded (``face_rig_mesh.weld``); keys are still written to every vertex. Fewer shared places are
   authored (lips split to part where they touch) and are kept.

   **Head's Up** (+Z by default, any world axis) reads a head lying on its back or imported Y-up with no object
   rotation; **Face Looks Toward** may be any world axis but the up one (refused, naming both).

   **The record** (the head's ``angelo_face_status`` JSON) holds the evidence for anyone reading it without looking:
   where each landmark was proposed and how (``status``), how the way the face looks was chosen (``facing``: the
   chosen side's evidence and the other's, their margin, whether a standing body's feet decided it and whether the
   head's own symmetry set the axis; None when the axis was given), how the eyes were read (``eyes``: openings,
   eyeballs, recessed sockets, lids with the bulge's height in eye spacings, or proportion), what the person confirmed (``confirmed``,
   below) and its ``doubts`` (``face_rig_trust``): a required landmark placed by proportion, feet and face that
   disagree, an unclear side (margin under 0.5, one feature's worth, with no feet), eyes read from lid bulges under
   0.05 eye spacings (about 3 mm), and what is only unchecked: a way the face looks that was given (Face Looks
   Toward) and landmarks set by a caller (given as ``landmarks``, or a marker moved, by anyone). The agent reads the
   doubts and, with any, shows the person the markers and stops.

   **Markers Look Right** (the card's button beside the doubts, or ``angelo.face_markers_confirm``; choosing **Markers
   Look Right** from F3 or the View menu opens the Face Expressions card so you confirm with your own click) is the
   person's own
   vouching for the markers where they stand: their places go in the record's ``confirmed``, and a landmark there is
   theirs, doubts and all. Trust is decided by who vouched, never by how far a landmark moved (v5 break-it review,
   M1: an agent that moved the chin itself got a trusted rig). Its entry ``face_rig_confirm.confirm_markers`` is a
   guarded grant entry (doc/angelo/grant_operators.rst), refused while agent code runs; a confirmed marker moved
   again is no longer confirmed, and Find Again starts a new record. Confirming also updates the landmark check of
   expressions made from those same places.

   **Refused before anything is written**, each naming the object: a Mirror modifier (shown in the viewport or only in
   renders), Edit Mode, a mesh, key or object from a linked file (make it local), absolute shape keys, a head
   mirrored by a negative scale or scaled unevenly (left and right are read in its own space: apply its scale), and
   chosen meshes past ``face_rig_spec.MAX_VERTICES`` (300,000 together; **Allow Large Meshes**, ``allow_large``, runs
   them anyway: F3 asks with Run Anyway instead of refusing, the card's refusal offers that switch, and the guide tells
   the agent it is the person's to choose). The bound
   is the largest measured size whose landmarks (9.3 s) and expressions (6.8 s) each fit the agent's 10 s turn
   budget on the Linux build VM; 500,000 took 15.0 s and 11.6 s.

   Known limits: a head turned on its shoulders (a classical bust) on a symmetric body is read with the body's
   symmetry and can come out turned (read on the head's own points, how much better its own axis fits overlaps
   between turned heads and heads whose hair is lopsided, so no reading tells them apart); a rigged character whose
   armature turns its base mesh (the rest pose is not the shape drawn) gets markers in the base mesh's space; choose
   the axis by hand (Face Looks Toward) or check the markers. Geometry Nodes that copy one side onto the other are not
   seen (only a Mirror modifier is). A fringe standing further forward than the nose, low on a face with no eye
   geometry, is read as the nose and the face is proposed on the hair (choosing the bump that stands out most of its
   cheeks instead fixed one development character and broke three, so it was not kept); the eyes' doubt or the
   markers show it.

2. Move any marker that is off with any transform tool, then **Make Face Expressions** (``angelo.face_expressions``):
   the 52 keys on the face mesh and on every other chosen mesh. ``landmarks`` (JSON ``{name: [x, y, z]}`` in the face
   mesh's space) replaces the markers for scripts and the agent; landmarks it sets away from the proposal are the
   caller's, unchecked (``landmarks_trusted`` is then unknown, not passed, until the person confirms them).

   **Ownership** (``face_rig_blender``): a key is Angelo's to replace only while it is in the Key's
   ``angelo_face_expressions`` list and it still matches the signature stored when it was written
   (``angelo_face_digests``; ``face_rig_keysig``). The signature sketches every vertex's offset VECTOR from the
   reference key: 16 sums, each vertex counted +1 or -1 by fixed pseudo-random signs, plus the same sketch of the
   reference shape and the key it is relative to (none for the reference key, so renaming the Basis changes
   nothing). Two signatures are the same key when one rotation and uniform scale maps the stored offsets' sketch onto
   the current one within 2e-5 of its size, and the reference shape's own rotation and scale map it within 1%. Only
   when the coordinates were rewritten (the reference shape's sketch changed: an applied transform, a Basis edit) is
   the float32 rounding allowed for too: 3 times what the stored record's moving vertices can carry, 2^-23 of their
   distance from the mesh's origin where the reference shape's fit puts them now (the record keeps their count,
   spread and centre and the mesh's centre). A head 1.65 m up, a centimetre FBX applied to metres (v9 break-it S1),
   or a head modelled at the origin, placed on a body and given Apply All Transforms (v12 delta check, SHOULD-1),
   would otherwise read its 2-4 mm keys as edited. Blender applies a transform in float32, each product rounded at
   the coordinate it reads, so the stored record's own allowance, in today's units, is the floor: a head separated
   from a full body (1.65 m up in its own space), turned and parked at the origin keeps its keys too (v13 delta
   check, SHOULD-1). Untouched, nothing is allowed for noise (v11 break-it S1), so a sculpt is
   seen however large the mesh or far its origin. The 1% lets a whole key's strength changed by under 1%, or its
   motion turned by under half a degree, read as the same, and the signs are fixed and public, so a crafted edit
   (two vertices sharing their 16 signs pushed opposite ways) is not seen: the signature guards against honest
   mistakes, as the landmark check does. So an edit to the Basis that Blender
   carries into the keys, an applied uniform scale or rotation, or a moved object leave a key Angelo's, while a sculpt
   across or along the key's motion, a key turned or flipped, or rebased on another key, makes it the person's. A
   non-uniform or negative Apply Scale is neither a rotation nor a uniform scale, so it reads as an edit too: the keys
   are kept and named, and Remake Edited replaces them.
   Measured (``test_native_face_keysig``): untouched, one vertex pushed 0.5 mm or 50 pushed 0.3 mm on 300,000
   vertices 1.65 m and 10 m from the origin; after an applied rotation, Apply All Transforms moving a head 1.65 m or
   10 m, or a head turned and parked at the origin, 5 vertices pushed 0.5 mm on 50,000 vertices (one, too, after
   parking). After a transform, what a sculpt must exceed grows with the square root of the moving vertices times
   their distance from the origin, so small sculpts on large, far meshes can go unseen once a transform is applied:
   on 300,000 vertices with 30% of them moving, 10 m from the origin, one vertex pushed 0.5 mm was missed 6 of 6
   times and five were missed 2 of 6 (v13 delta check). Those keys stay Angelo's, and Make Again replaces them.
   Earlier designs failed both ways (v5 break-it S5: a digest of the points marked all 52 edited after one Basis
   fix; v7 break-it M1: a summary of offset lengths missed small and sideways sculpts). Held out from its
   development, gaussian and constant brushes, single vertices and smoothing are all seen
   (``test_native_face_keysig``). A key the person made with an ARKit name, and one of Angelo's they sculpted since,
   are kept and named in the record (``kept``, ``edited``), the report and the card (by name, with the face's count
   saying how many were kept); **Remake Edited** (F3, or the card's button beside the count; never remembered between
   runs) replaces the sculpted ones. Remake Edited and Allow Large Meshes are the person's: agent code is refused
   both, and the record tells the agent to ask (v7 break-it S1). The record carries a ``run`` id shared by the head
   and its parts and each Key's ``own`` written and kept lists, so a rename changes nothing (S2).
   A mesh shared by several chosen objects (an eye duplicated with Alt+D, a glTF's two eye nodes) gets its keys once
   when every user needs the same keys, and is refused otherwise ("Make Single User"); users outside the choice are
   named in the notes. The checks are measured from the keys on the meshes, kept ones included, so a check is true of
   the file. The record also keeps the landmarks used, so the card knows when a marker moved since.

3. **Add Face Controls** (``angelo.face_controls``, optional): the control board (below). Added again, the board is the
   one the face's Key points at (``angelo_face_controls``, so renaming the head or the board never makes a second
   one; by its name only when no Key points at one and no other face's Key does) and that was made for this face
   (the board's ``angelo_face_for`` lists the shape-key datablocks it drives and ``angelo_face_head`` its head's,
   asked of the Key, never the object: an Alt+D instance sharing the mesh shares its board, a head copied alone gets a
   board of its own with its drivers moved to it, a copy outliving its deleted original keeps the board, and adding
   controls again with fewer parts chosen adds to the list, never drops one; v7 break-it S3, v9 S2; a joint Shift+D
   of head and board gives the copy the copied board, Blender remapping both pointers; before a save, a deleted
   face's Key is dropped from the lists so the file never keeps it, v11 break-it S5), kept where the person put it,
   its own control bones rebuilt in place and any bone the person added kept: its Action, hand animation on its
   controls and every driver pointing at it stay. A key driven by anything else, the person's own rig, a copy of the
   board, or a board driver the person extended with a variable of their own, keeps its driver (counted in the report
   and on the Key, ``angelo_face_kept_drivers``); only this board's own drivers are replaced.

4. **Import Face Capture** (``angelo.face_capture``): a take keyed onto the chosen faces' keys, or onto their board.
   Its curves go into the owner's current Action and slot (a new one only when there is none), in the F-curve group
   "Face capture". A later take replaces the earlier take whole (every curve in that group, shapes it lacks
   included, so two performances never mix; the report counts them); a shape the person keyed (any other curve on
   that path) keeps their keys and is left out of the take, named in the report, so hand animation keeps playing (v5
   break-it review, S1). A face still linked to a board made for another face (a head copied alone) is refused,
   naming that face: add controls to it first.

   Every step that writes (Make, the controls, a take, Live) refuses a face, key, board or animation from a linked
   file before it writes anything (``face_rig_blender.check_writable``).

Live Eye Motion, World-Target Gaze & Auto-Blink (v3.3.0)
--------------------------------------------------------

``face_eye_motion`` (card ``angelo.face_eye_card``, operator ``angelo.face_eye_motion``) drives lifelike per-eye
world-target gaze tracking with physiological binocular vergence, smooth elliptical travel clamping, behind-head target
guards, piecewise-fixation micro-saccades, and FPS-independent renewal-process blinking (including double-blinks and
saccade-coupled blinks). Existing face-capture blink curves compose non-destructively via ``1 - (1 - b_cap)(1 - b_life)``,
and rigs whose ARKit ``eyeLookUp/Down`` keys already include eyelid follow are automatically detected so lid motion is
never doubled. Choose portable ``KEYFRAMES`` (FBX/glTF-ready) or live ``CONSTRAINTS`` (named ``Angelo_EyeGaze``
Damped Track + Limit Rotation constraints on eyeball bones).

Landmarks and the face frame
----------------------------

Required: ``EYE_L``, ``EYE_R`` (eye centres; the eyeball's centre when there is one), ``NOSE_TIP``, ``MOUTH_L``,
``MOUTH_R``, ``CHIN``. Optional, derived when missing and named in the notes: ``LIP_UPPER``, ``LIP_LOWER``, ``BROW_L``,
``BROW_R``, ``JAW`` (the hinge, on the middle line), ``TONGUE`` (a point on the tongue: the loose part nearest it is
the tongue). Selected meshes outside the face mesh's bounds (grown by 10 %) are left out and never get keys.

Every expression is written in the face's own frame (``face_rig_frame``): origin midway between the eyes, x towards
the character's left, y up from the mouth (square to x), z forward out of the face, one unit = the eye spacing. So one
description fits a head however it is placed, turned or sized. ``face_rig_spec.validate`` refuses landmarks no face
has, read in that frame: a mouth corner on the wrong side, the mouth above the eyes or below the chin, the nose tip
outside them or behind the eyes, swapped lips, a brow below its eye.

Regions are sized by this face's own proportions (``face_rig_regions``): the mouth's half width, the eye-to-mouth
height and the eye's radius, each read against a human face's and kept within 0.5x-2x, so a wide cartoon mouth or
large anime eyes get regions of their size.

Parts
-----

``face_rig_parts.classify`` runs on the confirmed markers, so a part is an eyeball only when it is round about the eye
marker's own place, never because a round pair was found somewhere on the head (the lesson of the 2.1.0 rigging face
review, where decoy round pairs won silently): a loose part whose least-squares sphere is centred within 0.45 radii of
an eye marker, its points within 12 % of the radius, sized 0.08-0.50 eye spacings. A shallow cornea cap can follow
a matching globe at the marker. The loose part nearest the TONGUE marker is the tongue. Any other loose part inside the mouth is
rigid (teeth, gums): it moves whole with the jaw below the mouth line and never with lip shapes. Everything else is
skin. Loose lashes and brows follow the skin's weights. The largest part is always skin.

Each eye uses its own measured radius. On heads with no open edge around the eye, the finder looks for a paired
outline where the skin turns into the sockets. The blink measures the visible gap between upper and lower lids
in cross-sections through each eye. If that gap is ambiguous, the lids use the estimated opening. Check both
half and full blinks, especially on low-resolution heads or eyes with separate corneas.

The 52 shapes
-------------

``face_rig_shapes.generate`` returns each shape's offsets at full strength. The jaw turns about its hinge (``jawOpen``,
0.40 rad at 1) over the region below the mouth line, read from the side about the hinge so the line runs on to it,
fading under the chin and at the ears. On skin, this fade runs diagonally towards the hinge to keep
the collar still on short necks. ``jawLeft``/``Right``/``Forward`` slide that region. ``mouthClose`` undoes
``jawOpen``'s travel on the lower lip. Lids turn about the eye's centre (so they slide over the eyeball and never sink
into it): a blink meets a quarter of the way up the opening. Eyeballs turn whole about their centres for ``eyeLook*``
(0.42 rad up/down, 0.60 rad in/out) with the lids following a little. Lips, corners, cheeks, brows and nose move by
smooth weights. A side's shape is its twin's mirror by construction, measured on its own side's landmarks.

Keys are added relative to the mesh's reference key, value 0, range 0-1. The Key datablock lists the keys Angelo made
(``angelo_face_expressions``) with a signature of each (``angelo_face_digests``): a later run replaces those that are
unchanged (``replace_own``; ``replace_edited`` for sculpted ones too) and never a key the person made with an ARKit
name (Ownership, above). The face's Key holds the last run's checks and notes (``angelo_face_checks``, JSON).

An open boundary or two lip surfaces that connect at the corners allow the lips to part. On heads with a mouth
cavity, the finder follows each surface into the fold. The lower lip follows the jaw while the upper lip stays
on the face. The motion blends out at the corners. If the mouth is a single continuous patch, the jaw stretches
that skin over a wider band. Face Expressions never cuts the mesh. Jaw slides blend over the lips' height.
Lid travel fades beyond the measured edge. For an estimated opening, a full blink keeps at least 8 % of the
original angular span to reduce folding.

A Mirror modifier is refused (apply it first: a mirrored half-face would copy Left shapes onto the Right), as is a mesh
in Edit Mode.

Checks
------

``face_rig_facts`` measures the shapes themselves, in face units:

* ``all_shapes``: the 52 names;
* ``every_shape_moves``: every shape moves something (eye looks with no eyeball and ``tongueOut`` with no tongue may
  be empty; the notes say so);
* ``no_folds``: no shape turns more than 0.2 % of the triangles over at full strength (``mouthClose`` is read with
  ``jawOpen``, as ARKit defines it);
* ``face_only``: nothing beyond 2.6 eye spacings from the face's centre moves more than 0.001;
* ``landmarks_trusted`` (``face_rig_trust``): the proposal's doubts (above) for the landmarks used, by who vouched
  for each: one where the proposal put it carries the proposal's evidence, one the person confirmed is theirs, any
  other was set by a caller and is unchecked. A real doubt fails it (``False``); only unchecked landmarks or a given
  way the face looks leave it unknown (``None``), which the receipt counts as not passed;
* ``sides_mirror``: each Left shape's centre of motion is within 0.08 of its Right twin's mirror and their total motion
  within 15 %, each point weighted by its share of the surface (so a denser side or a seam's copies never count
  twice) and only where the mesh mirrors itself (a point with a point of the mesh within 0.03 of its mirror image):
  a lock of hair over one eye or a generated face's uneven sides are the mesh's, not the shapes'. The detail says how
  much of the face mirrors itself when that is under 95 %, and always how many twins were compared. When most twins
  have no surface that mirrors itself, the check is unknown (``None``), never passed.

Controls
--------

``face_rig_board`` lays out a board of controls, ``face_rig_controls`` builds it: an armature beside the face (2.6 eye
spacings to the character's right), turned with the face and scaled so its unit is the eye spacing. 2D pads: both eyes
(Look), each eye, each brow, each mouth corner, the mouth, roll, shrug and the jaw; 1D sliders: lids (down blinks, up
widens), squints, cheeks, sneers, upper and lower lips, presses, close, cheek puff, inner brows, jaw forward, tongue.
Each control moves 0.15 eye spacings to full strength, held there by a Limit Location constraint. Every ARKit key on
the face and its other meshes gets a driver: ``max(0, min(1, capture + the positive part of each term x range))``, a
Blender simple expression (no Python, so it runs in any file). The capture value is a property of the shape's name on
the armature; the face's Key points at the armature (``angelo_face_controls``), and a take then keys those properties,
so poses on the controls add to a recorded performance.

Face capture
------------

``face_rig_capture.read`` takes comma-separated text whose columns are named after the shapes in any spelling
(``EyeBlinkLeft``, ``eyeBlink_L``, ``eye_blink.L``), with time as a ``Timecode`` column (``HH:MM:SS:FF`` or
``HH:MM:SS:FF.fff``; the rate read from the frame numbers' range when the take lasts a second or more, else passed), a
seconds column (``time``, ``seconds``, ``timestamp``) or a frame column at a passed rate. Values are clamped to 0..1;
other columns (head and eye angles, counts) are listed as ignored. ``face_rig_capture.curves`` supports
``smoothing_mode`` in ``"GAUSSIAN"`` (preserved as the direct Python API default, zero-lag 0.02 s Gaussian),
``"ADAPTIVE"`` (blink-safe region-adaptive zero-phase smoothing run at native capture rate before peak-preserving
frame resampling, with ``smooth`` seconds mapped continuously to adaptive strength), or ``"NONE"`` (raw bypass),
scales by **Expression Scale** (``strength``), and thins keys a straight line between neighbours reproduces within
0.002. Both the ``angelo.face_capture`` import operator and **Live** recordings default to ``smoothing_mode="ADAPTIVE"``;
the operator preflights all target owners before modifying or deleting any earlier take curves, adds a linear curve per
key whose name reads as a shape to each chosen face's Key (or Face Control Board) current Action, and lengthens the
scene to the take. The **Face Expressions** card also exposes inline **Stabilize Face**, **Raw | Smooth**, and
**Revert Raw** controls for non-destructive post-capture cleanup on both Shape Keys and Control Boards. Up to 256 MB /
2,000,000 rows and an hour. Refused, naming what was found: a seconds column stepping outside 1-1,000 rows per second
(a column in milliseconds reads 1,000 times too long), a row's time out of order with the rows around it by more than
100 median steps (a broken row), a take past an hour, and a passed rate the rows disagree with by more than 10 times. A
long step forward is a pause (trackers that log only while they see a face write those): the values are held across
it (a step, never a blend; a step under 100 median steps still blends), a single row cut off by a pause at the
start or the end of the take is a broken row and refused, naming its file line, and a single row between two pauses
is a face seen for one frame and kept. Live's recordings hold their quiet stretches the same way. A timecode take
across midnight is unwrapped in the rows' own order.

Live
----

The card's Live part (on a face with expressions) streams a phone's face tracking onto the face as it happens. The
person picks the app (its default port: Live Link Face 11111, iFacialMocap 49983, VMC protocol 39539) and presses Go
Live; the card then says to set the app's target to this computer's address and port, and shows the frames arriving,
the app and the phone's address, a phone gone quiet (no frame for 1.5 s; the face keeps its last frame), and a
recording's length. **Copy** puts ``address:port`` on the clipboard. **Record** (offered once frames arrive) keeps the
frames from that moment; **Stop and Key** keys them as one take onto the
faces from the frame the recording started on, as an imported take is keyed (``face_rig_capture.curves`` with
``smoothing_mode="ADAPTIVE"``, smoothed at native arrival rate before resampling); a take that cannot be keyed (or any
unexpected error during commit) keeps recording with every frame, and says why;
the card's Stop Live keeps it and the port open, and closing the card always closes the port, saying the take was
lost (known limit: if the recording's scene itself is deleted while recording, **Stop and Key** refuses without
consuming the take so you can restore the scene with Undo first, whereas closing the card while that scene is gone
closes the port and discards the buffered take silently without reporting the loss). What Live keys onto is held by session id, so an undo while live changes nothing (v11 break-it S2). While the
port is open the card never folds (S3). A face whose board was deleted, its drivers still holding every shape at 0,
is refused a take or Live until its controls are added again (N4)
(v9 break-it N6; what it keys onto is decided once at Go Live). **Stop Live** closes the port (a recording in progress
is keyed first); so do closing the card, opening a
file and turning the add-on off. In F3 (and :menuselection:`View --> Angelo --> Rig --> Face Expressions`): **Live Face
Capture** opens the Face Expressions card so you press **Go Live** with your own click (opening a UDP port requires a
guarded click; ``angelo.face_live`` keeps Start/Stop and Port for scripts and direct menu calls), and **Record Live
Face** (``angelo.face_live_record``) switches to **Stop and Key** while recording so an active take is never replaced.

``face_rig_stream`` receives on a UDP port of this computer's local networks in a thread of its own and reads each
packet by what it holds: Live Link Face's (a version byte, the device's and the subject's names, the frame time, a
count and big-endian floats: ARKit's 52 shapes in the app's published order, then head and eye turns, left out); text
pairs ``name-value|...`` (also ``&``, ``:`` or ``=``; percent or fraction is the stream's: any value above 1 makes it
percent for good, a value with a fraction part while undecided makes it fractions, and an undecided packet of whole
numbers only, a relaxed face from a percent sender, is read as percent); a JSON object of names and
values; OSC messages and bundles (``/VMC/Ext/Blend/Val`` name value, or an address whose last part names a shape).
Names in any spelling, values clamped to 0..1; a packet that is none of these, or breaks the reader in any way
(brackets nested past Python's limit), is counted as unreadable, never guessed at, and the receiver keeps going. The
first device that sends after Go Live is the one followed; another device's packets are counted and left out, and
the card offers **Use This Device** to follow the device it shows (its percent or fraction decided again from its own
frames). Devices are told apart by their network address only, which any device on the network can forge over UDP:
this keeps a second phone or app from mixing in by accident, not an attacker out. A recording is kept as float32 rows
of the 52 shapes (an hour at 120 per second at most; the card says when it is full) and turned into a take with
whole-array steps, its keys set to linear in one call. A frame that cannot be put on the
faces stops Live with the reason on the card, and Go Live starts again; a receiver that ended is shown as stopped.
``face_rig_live`` puts the latest frame on the faces chosen at Start (held by session id, so a renamed face stays
driven) 60 times a second on Blender's main
thread: on their control board's capture values when they have one, else on their keys by ARKit name. Anyone on the
network can send to an open port, so it opens only at the person's click: ``face_rig_live.start`` is a guarded grant
entry (``grant_guard.entry``) and ``angelo.face_live``'s Start a grant operator (doc/angelo/grant_operators.rst);
stopping only narrows. A port another app holds is refused with what to do (close the other receiver, or set another
port in the app and here), never the system's words. Not checked against a physical phone in this release's tests:
packets are built from each format's published layout and sent on loopback; the release notes say so.

The agent
---------

The agent runs the same operators in a script (the feature guide's ``face_expressions`` entry): propose markers,
read the record's ``doubts`` and, with any, show the person the markers and stop; with none, make the keys and read
``angelo_face_checks`` (its ``landmarks_trusted`` check too) after. A forward or landmarks the agent sets itself are
doubts too: only the person's Markers Look Right vouches for them, and Remake Edited and Allow Large Meshes are
theirs to choose (agent code is refused both; the record and the guide say to ask them).

A known indirect route stays: a button an agent script plants in a menu, set to Remake Edited, runs as the person's
when they click it (the deceptive-agent class, not an honest mistake: listed in doc/angelo/script_confinement.rst,
"What is not covered", as "Options refused only while a script runs").

What the check guards against is an agent acting on its own landmarks, an honest mistake. The record is the
file's own data: a script that rewrites the head's ``angelo_face_status`` can fake a proposal or a confirmation, as it
could fake any data in the scene; the script confinement (doc/angelo/script_confinement.rst) guards Angelo's own
state, not the scene's. The typed operation's receipt carries
``landmarks_trusted`` on its own, and any check not passed (unknown included) in ``failed_checks``. A take is a file
the person picks,
and a live stream is the person's own (the agent never opens the port: it points them to the card's Live part).
``face_rig_ops`` is also declared for the shared typed-operation runner (``face_rig_wrapped_ops``) when it lands.

Measured
--------

Linux build VM (c2d-highcpu-56), 2026-11-27. Find Face Landmarks takes 0.2-1.7 s on the 26 development meshes
(266-80,000 vertices; 15.4 s in all, 52 % less than before the readings were shared and the mirror distances made one
matrix product); 300,000 vertices take 9.3 s (``MAX_VERTICES``), making the keys 6.8 s there. A live frame reaches the
keys within one 60 Hz tick of arriving.

Every check but ``landmarks_trusted`` (the shapes against the landmarks), then with it, measured on automatic
proposals only (no person moved or confirmed a marker). Development cases (the finder was tuned while looking at
them): the 11 bundled Human Base Meshes 9 / 4 of 11; nine generated and game characters (set 3) 2 / 0 of 9; six public
test characters (set 4, held out at first, developed on since) 1 / 0 of 6.

Held out, set 5 (Blender's expressive test robot and six game characters, frozen before any run), run once, on
91ea12516be: an earlier finder, with a nose rule since removed on development evidence, so the shipping finder has
not run on held-out data. 0 refused, 1 / 0 of 7. Only 2 of the 7 runs measured the face a person would choose: the
harness's choice (the largest mesh named for the face) took an eye-region mesh on five game characters and left their
face skin out, so those five say nothing about the feature (the one pass, Sethos, is one of them). On the two valid
runs, 0 / 0 of 2: the robot's head fails ``every_shape_moves`` and ``sides_mirror``, Baizhu's face ``no_folds``, both
``landmarks_trusted``. Set 5 has been seen since (results read, pictures looked at) and is no longer held out for later
code; whether and how to re-test is the maintainer's decision. No held-out run has measured expressions made from
markers a person checked, the way the feature is meant to be used.

What these support: automatic landmarks on real game characters are not reliable, so the markers are always shown to
the person and the agent stops on any doubt; ``landmarks_trusted`` fails on nearly every real character (a chin or
mouth placed by proportion is a doubt). Misses that remain: hair or a fringe over the face read as its features, very
low-poly or painted faces, heads turned on their shoulders.

Tests
-----

``test_native_face_rig.py`` (no Blender): synthetic heads (``face_rig_heads``: 1 cm to 100 m, turned and tilted, with
and without openings and eyeballs, teeth, a tongue, a cartoon's wide mouth and big eyes). ``test_blender_face_rig.py``
(background): a synthetic face with eyeball objects end to end, a take, refusals; held out, recorded with pictures:
every head and body of the bundled Human Base Meshes. ``test_native_face_body.py`` (no Blender): whole figures with
arms, a collar and hair down the back, turned and from 1 cm to 180 m (the neck found, the feet's facing, markers on
the face), seam-split meshes read as one surface, authored coincident vertices kept, the mirror check with a lock of
hair over one eye. ``test_native_face_stream.py`` (no Blender): each packet format built from its own layout, a real
socket on loopback, a busy port refused, a recording turned into a take. ``test_blender_face_live.py`` (background):
UDP packets drive the keys and the control board, a recording keys a take from its start frame, a script cannot open
the port, a busy port is refused by its number, Stop and a new file close it. ``test_blender_face_rig_gui.py``: the
card by synthetic clicks, Live included (waiting, receiving, recording, keyed, quiet, stopped, a busy port), in
Arabic and in a narrow view.
