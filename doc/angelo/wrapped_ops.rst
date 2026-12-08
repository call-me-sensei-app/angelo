.. SPDX-FileCopyrightText: 2026 Angelo Contributors
.. SPDX-License-Identifier: GPL-2.0-or-later

##################
Wrapped operations
##################

A typed wrapped operation (the agent-verbs design, Part E) runs one reviewed operator on a staged
copy inside the agent's turn, as a typed operation of ``angelo_scene_program``. Every wrapped operation shares one time budget for that turn, and
input that would take longer runs as a Background Job (2.1.0; coordinator ruling 2026-11-15, which
replaced the per-operation ``budget_s`` of Part E revision 3). ``wrapped_op_budget.py`` holds it.

Contract
========

* **One budget.** ``TURN_BUDGET_S`` is ``job_start_wait.MAX_HOLD`` (10 s), imported rather than
  copied. That is how long a turn already waits on a job before handing it back, so a wrapped
  operation never holds a turn longer than a job may. Changing one changes both. A declaration
  that carries its own ``budget_s`` is refused, and a host test scans every ``WRAPPED_OPS`` in the
  add-on for one.
* **A measured bound.** Each declaration names ``input_bound``, the measures its time grows with
  (``{"triangles": N}``, ``{"bones": N, "frames": N}``), as positive whole counts. For a kind with a calibrated
  ``cost`` (every enabled kind; "Time" below) it is the bench grid's largest cell, past which a call is refused, never
  extrapolated. Otherwise ``bound_from_timings`` sets it from timed runs:

  * Each size gets at least ``MIN_TRIALS`` (20) timed trials of stage plus run, after one untimed
    warm-up.
  * Every size is measured on Mac 1 and on the Windows VM.
  * The bound is the largest size whose nearest-rank p95 times ``wrapped_op_cost.MIN_MARGIN`` (1.5) is within the
    budget on both machines: a p95 of 9.99 s is not a bound.
  * Sizes above the first size that misses never count, and nothing is extrapolated.

  A constant-cost operation declares ``input_bound=None``, and its measured p95 must still fit.
  Report the returned ``p95`` table with the operation's hand-off.
  Set Down remains a scene-level draft outside the runner. Its work varies with the number of evaluated
  parts, their primitive counts and the overlap of their projected bounds. The background
  ``test_blender_helpers.py`` timing grid records support counts, mover and support triangles, their product
  as a conservative pair count, one warm-up and three reviewed-script trials per cell. The background
  ``test_blender_helpers_r2_scene.py`` fixture records dense radial fan timings and traced allocations, and timings
  and narrow-phase batches on 100,000-triangle grids and ramps. It also records narrow-phase work for fans
  with different slopes and the rescans needed for fragmented clearance. ``test_blender_helpers_r5.py`` records
  point and enclosure tests on concentric and disjoint shells. Set Down searches bounded batches of contact spans
  and uses an index to limit shell nesting checks to the shells containing each query point. A runner bound
  requires stage-plus-run timings on both fit machines covering instances and intersecting footprints. The
  scene-level Mirror Across draft declares Object and Mesh creation for COPY. Its checks read the runner's
  created-object rows and the declaration's own selection, shape-key and oriented face facts from the snapshot
  hook. The Tidy draft's snapshot hook measures eligible defects on detached meshes at a recorded distance, using
  the operator's exact cutoff comparison for nonuniform welds. It captures the original surface for comparison.
  For a weld on a mesh made entirely of loose points, it checks that survivors were original points and that
  every removed point had a survivor within the requested distance.
  Admission would need a measured cost and a way to pass the requested distance to the snapshot hook.
* **Past the bound, a job.** ``admit`` runs before staging. If any measure is over its bound, it
  refuses with the correctable ``LIMIT_EXCEEDED`` and nothing runs (``scene_changed: false``). The
  refusal's details are ``{"limit": "turn_budget", "budget_s", "bound", "measured", "job_kind",
  "levers"}``.

  * With a ``job_kind``, the words tell the agent to start that job (``angelo_job_start``), which
    does the same work in the background under the job contract (cancellable, progress, its own
    approval). ``job_kind`` must be a member of ``job_spec.KINDS``, checked when the operation is
    registered.
  * Without one, the words name the ``levers``, the parameters whose values shrink the input, so
    the agent can offer a smaller call. If the bound is smaller than common real inputs, that is a
    gap: the fix is to add a job kind, never to raise the bound past what was measured.
* **Calls that are always a job.** ``job_if = (parameter, {values})`` names values of one enum
  parameter whose time does not follow the input's size, so no ``input_bound`` can separate the
  calls that fit from those that do not: a slow method, not a large input. The test is that the
  measurements contain, at or below the smallest size that fits, an input that is over the budget.
  The case behind it is UV layout's Quality (Concave) packer on the Windows VM. Box kits of 4 and
  64 parts took 4–9 s, but 8 boxes took 34–74 s and 10 plates took 19–50 s. ``admit`` refuses
  those calls the same way before it reads the bound, with ``details.job_if`` set to
  ``{parameter: value}``. An omitted parameter counts as its default, so the parameter needs a
  default or must be required: otherwise the operator's own default would decide. ``job_if`` needs a
  ``job_kind``, and the values must come from that parameter's ``enum``. The timings that justify
  it go with the hand-off, like a bound's. A row whose fastest trial is over the budget has a p95
  over it too, so a few trials suffice to show a miss. Only a fit needs ``MIN_TRIALS``.

Registration
============

Each lane declares its operations as plain data, ``WRAPPED_OPS`` in its own module, and adds the
module's name to ``wrapped_op_modules.MODULES``. A host test fails when a module declares
``WRAPPED_OPS`` and is not listed, so no declaration ships unchecked. ``wrapped_ops.registry()``
imports the listed modules once and registers every declaration. ``register`` refuses one that
breaks the design's Part E, naming the kind and the rule:

* **Fields.** The required fields (``kind``, ``operator``, ``source``, ``target``, ``mode``,
  ``parameters``, ``map``, ``reads_only``, ``creates``, ``mutates``, ``input_bound``, ``checks``,
  ``guide``) are all present, and nothing outside them and the optional ``new_ids``,
  ``creates_if``, ``receipt``, ``job_kind``, ``job_if``, ``levers``, ``target_property``, ``facts``,
  ``keeps_geometry``, ``measure``, ``cost`` and ``price`` is accepted. A ``cost`` is the four calibrated numbers
  (``wrapped_op_cost.check_cost``) with a ``measure`` and an ``input_bound`` of ``bones`` (and ``frames``).
* **Identity.** The kind is a lowercase name that is not already a typed kind and is declared once.
  The operator is an idname (``module.name``). The source is ``angelo`` or
  ``bundled:<extension id>``. The target is one of Blender's object types or ``None``. The mode is
  a context mode (``OBJECT``, ``EDIT_MESH``, ``POSE``…). New ID types are Blender's, other than
  ``OBJECT``, which only ``creates`` may add. These names are pinned to Blender's RNA source.
* **Writes.** ``mutates`` names only families the program transaction journals
  (``action_schemas._mutations``). A read-only operation writes, creates and adds nothing. A
  mutating one names at least one of them. ``creates`` is one of the pattern's sets, and
  ``creates_if`` ties one of its members to values of an enum parameter.
* **Parameters.** The parameters are a closed JSON Schema object (``additionalProperties`` false,
  plain JSON), and ``map`` sends each parameter to its own operator property. ``checks`` and
  ``receipt`` are functions, and ``guide`` is a feature-guide id.
* **The budget.** ``wrapped_op_budget.check_declaration``, with the host's job kinds.

A registered declaration is a deep read-only copy (``read_only.frozen``: its parameters, their
enums and defaults, the map, ``job_if``'s values and every other mapping, list or set; functions
are kept as declared). The add-on builds the registry as it registers, before any agent script
runs, so a script that edits a declaring module's data in place changes nothing the registry or
``admit`` reads (the uv-pack lock-bypass review, S1).
What a model is sent about an operation comes from ``wrapped_ops.model_schema(kind)``: its registered
parameters as plain JSON (``read_only.thawed``), a fresh copy each call.

``wrapped_ops.admit(kind, measured, parameters)`` applies the budget to a call by its registered
kind, before anything is staged.

The runner
==========

Each kind in ``wrapped_op_modules.AGENT_KINDS`` is an ordinary operation of ``angelo_scene_program``:
``{"kind": "body_pose", "target": <handle>, "parameters": {...}}``. ``action_schemas`` adds it to the program's
kinds (``wrapped_op_kinds.extend``), so everything a typed edit has, it has, unchanged: the read and write sets
(``tool_specs`` refuses an edit of an object outside the write set), the program card, the preview, the commit
scope's sealing, one Undo step and the result the agent reads. In Ask a pose costs the program's card, never a
script's. In Auto too it asks: ``auto_reasons.bounded_reason`` returns ``WRAPPED_KIND`` for any program that names a
wrapped kind at any depth, with its card line, until the FrozenMap lane's ordering fix (below, "Sealed") is in this
line; ``test_native_wrapped_op_auto`` fails if a kind is offered without that gate or without the lane.

* **What a model is sent.** Only the kind's name, among the deferred kinds (no core list names one:
  ``plan_kinds``). Its lookup (``action_catalog.catalog``) returns ``wrapped_ops.model_schema``: the parameters as
  standard JSON Schema, each handle field in the program's handle form and described as one, without the
  ``target_property``, and a note naming the operator, what it changes and its feature guide.
* **Parameters** (``wrapped_op_params``). A declaration may use only the JSON Schema keywords the runner enforces
  (``KEYWORDS``: types, ``enum``, ``const``, bounds, lengths, ``pattern``, ``items``, ``uniqueItems``, closed objects
  with ``required`` and ``dependentRequired``, maps whose values share one schema, ``default``, ``description`` and
  ``handle``); ``register`` refuses any other keyword, an open object and a default that does not validate. A call
  is validated against it, defaults filled, before anything is staged.
* **The target and handles.** ``target`` is the object type the operation acts on; the operation's target is a
  document handle or ``$alias``. ``target_property`` (optional) names the string parameter the operator takes the
  target's name in: the runner fills it with the staged copy's name, so a model never names the object twice. A
  string field with ``"handle": {"object_type", "role"}`` takes another object; ``read`` handles go in the read set,
  ``write`` handles in the write set. An operation with no ``mutates`` only reads its target (a game rig built beside
  its control rig).
* **Sealed.** The enabled declarations are built once, as ``action_schemas`` loads (before any agent script), and
  held deeply frozen in a closure (``wrapped_op_kinds.agent_declarations``); validation, the program's tables and the
  runner read only that copy, never the registry or a declaring module again. ``seal`` (ending the deferred
  registration stage that registers those operators, in the same tick) records each operator's class, every function it
  and its base classes define, the RNA type ``bpy.ops`` resolves to and the registration itself (the ``bl_rna`` object
  Blender sets on the class each time it registers it), frozen in ``wrapped_op_seal``'s closure. It is written once,
  only complete and verified (each class must be the one its operator module defines in ``CLASSES``, never one that
  merely names itself Angelo's), never from agent code (the C guard's ``confined``, captured as the module loads) and
  never from inside its own registration. ``wrapped_op_seal.ensure_sealed`` never raises (a failure is logged once and
  only the wrapped operations are refused, ``NOT_SEALED``, so a worker still starts) and is the one
  registration-and-seal step for a window and a worker alike: it completes a window's deferred registration (including
  the seal stage) or, in a worker Blender with no deferred stage, registers the agent kinds' operators
  (``wrapped_op_modules.OPERATOR_MODULES``) and seals them.
  ``script_confinement.run_confined`` and the runner take it first, synchronously, so no agent code runs before the
  seal exists, while a window's start keeps its deferred registration (moving the rigging operators into it cost
  about 85 ms on the lane VM, measured 2026-12-04). A test seals its own operators only in a process started as an
  isolated test, never from agent code (``wrapped_op_seal.qa_records``). Angelo's own unregister releases the seal
  (``wrapped_op_seal.release``), so Reload Scripts, Angelo turned off and on, or a settings import from an earlier
  Angelo seals the newly registered classes again. A worker Blender seals as it starts (``headless_main``), never on
  the person's first turn; a seal that fails is logged once and refuses only the wrapped operations. A module
  ``register()`` that fails part-way, on either route, is undone exactly (``registration_attempt``): the classes it
  asked to register (one Blender published before failing included), the class it replaced under the same identifier
  put back, its own menu rows and handler changes, and nothing that was there before; a nested attempt's classes
  stay. Stated limits: a handler a nested attempt added inside a failed outer one is removed with the outer one, a
  row function added twice is matched by identity (its first occurrence), and Angelo's chat ``+`` registry
  (``chat_destinations``) is rolled back by the module's own ``unregister()`` only. A confined script cannot read an installed
  function's closure (``script_confinement.rst``), its rebindings are reverted when its region ends, and an in-place
  edit of any container the runner reads changes nothing. No module of the run path holds a dict, list or set at
  module level (the guards' family tables and the measured machine speed live in closures; validation, the program's
  open positions and the families a call writes read a wrapped kind through ``wrapped_op_schemas``, never through
  ``action_schemas``' plain tables), and ``test_native_wrapped_op_runner`` fails on one. What the seal does not
  cover: module functions the operator calls, whose rebinding the confinement journal reverts, and the class
  dictionaries of the classes they use. Through an ordering comparison (``<``, ``<=``, ``>``, ``>=``) a script can
  still reach a class's real ``__dict__`` and write into it unjournaled; for the sealed operator's classes that
  fails closed (``OPERATOR_REPLACED``, tested), for the others it is the FrozenMap lane's open fix, which is why every
  wrapped kind asks in Auto until it lands (``WRAPPED_KIND``, above).
* **Running** (``wrapped_op_runner``, a kernel of ``action_kernels.apply_operation``; its checks in
  ``wrapped_op_guards``). Every refusal names a ``reason`` in its details:

  1. The operator must be the one sealed (``OPERATOR_REPLACED``; ``OPERATOR_REREGISTERED`` for the same class
     registered again; ``NOT_SEALED`` for one never sealed). Then the runner opens its ownership span: the **mutation
     boundary** (``BKE_angelo_id_ownership.hh``). From here Blender records who made each ID when its session uid is
     given (in Main or not), once: later Main membership never changes it, so a pre-existing ID that leaves Main and
     comes back (a Main merge, a stage transfer) or gets a new uid (made local, a file read) is never the run's. It
     also records each Main ID that leaves Main; one counts as freed only if it existed before and is not back in Main.
     A new ID is the run's own only when the runner's code or the sealed operator's own methods made it; anything
     Blender calls back meanwhile is a callback: an application handler, a Python driver, a property's update, get,
     set, poll, search or items function, and any other registered class's method (an operator the sealed one calls).
     Message-bus notifications and draw callbacks are not scoped; no path from the three enabled operators reaches
     them inside a call (stated limit: an operator added later is checked for it). The span is bound to the document
     it was opened on: only that document's departures count, a departure follows the ID through a renewed uid, and
     a document cleared or replaced meanwhile refuses the call (``DOCUMENT_REPLACED``); while a call runs, the span is
     a holder of the one gate before the document is replaced (``BKE_angelo_document_replacement.hh``, shared with
     the job, timer and evaluation holders): no file is opened, reverted or recovered, no checkpoint is restored and
     no undo step is loaded (a handler that tries is refused), since the call's native evaluation holds the document.
     Editor Undo, Redo and an operator repeat ask before they free the operator history, stop jobs or run their pre
     handlers, and a Restore asks before it prepares or quiesces jobs; from its admission until it ends, a replacement
     is in progress, and no span opens then (a load or undo pre handler cannot start holding the document). Stated
     limit: a trusted callback that runs between Undo's admission and its scope (an operator's Python finalizer as the
     history is freed, Repeat's poll) could still start a span; the later gate then refuses the step.
     The span is owned by the object ``begin`` returns, whose destructor closes it, so a lost owner never holds the
     document for the rest of the session: an owner whose last reference dies on another thread is queued, and only
     the main thread closes its span, the next time the gate is asked or a span opens there; an owner whose span
     already ended never closes a newer one. The read walks Main natively first and makes the Python objects after,
     rechecking before each object and after the last and refusing when the journal's event count changes meanwhile
     (``JOURNAL_CHANGED``: every departure from the document Main — the same ID leaving twice included — every
     clearing of it, and every new ID allocated in a Main; stated limit: an already-numbered ID joining the document
     Main during wrapper creation is not counted, and an allocation in a temporary Main is counted too). The span
     is the run's: ``begin`` returns a token that reading and closing need, agent code reaches none of it (nor the
     sealed call), and a span no longer open refuses the call (``SPAN_LOST``), never reads as "nothing happened". The
     runner reads the journal (one pass over Main in C, when the run made IDs) instead of scanning the file in Python.
     However the call ends each new ID is claimed (``guards.claim``). The stage's are what the run itself allocated
     that nothing outside the stage uses (a fake user of its own does not change that): tracked, so a refusal, even
     one before the call (``PRICE_FAILED``), leaves none in the file. Everything else (a callback's, one linked or
     overridden, one the document came to use directly or through another of the document's, even after an earlier
     claim) is the document's: left in place, untracked, and the call refused (``CALLBACK_CREATED``, partial changes
     possible). A call refused for any other reason asks the same question once (one walk, off the fast path), so a
     refusal says partial changes are possible when the document adopted what the run made. Blender is asked about every candidate's users whatever its user count (a parent or a constraint
     target holds none). The stage's cleanup checks again with the same fixpoint (``guards.document_side``): a created
     ID something outside the stage uses when its IDs leave Main (each poll ends by suspending the stage, so the window
     is the rest of that poll) is spared, never removed with the stage, and so is every created ID a spared one uses (a
     spared material keeps its image; a spared object keeps the staged data it uses), and so is what Blender would
     delete with a kept one: a shape-key block the document uses (a driver's target) keeps the mesh, curve or lattice
     that owns it (``stage_recheck``). What was kept is named in the job's result (``document_kept``, partial changes
     possible), through suspension, retained previews and their Discard receipts too. A cleanup whose inventory or recheck cannot run keeps every stage ID, finishes,
     and fails as ``CLEANUP_FAILED`` with partial changes possible ("left in the file"); a later teardown whose recheck
     runs removes what the document does not use. Only a non-empty stage that ran a wrapped operation runs this recheck
     (an empty or ordinary stage skips the recheck's extra whole-Main inventory and ``user_map`` walk; ordinary resident
     removal still uses its existing Main inventory, and a wrapped stage's shape-key closure repeats ``user_map`` for
     each successive owner layer it discovers). Stated limit: an unproven teardown needs an internal failure of the
     recheck itself, and the stage's own scene then stays in the file too, so checkpoints are refused until the file
     is reopened (programs still run). Allocations on other threads are not recorded (stated limit). Deferred staged
     cancellation (``deferred_stage_cleanup``) settles already-cancelled work on the UI thread, including an
     unconditional queue snapshot under ``host.lock`` settled outside the lock at shutdown. Stated limits:
     (a) event backlog — if the chat's event queue is already at its ``event_queue`` hold threshold when close emits
     the final activity event, that event enters ``_held_events`` and the single flush before draining can leave the
     saved activity row running while the completed result record is compacted; (b) overlapping cancellers — if
     main-thread Stop detaches the job and enters inline ``job.cancel()`` while the call is still in ``pending`` and
     voice shutdown races concurrently, the worker can observe no job or startup reservation and publish a clean
     cancellation first, causing the journal to miss retained-data evidence if inline teardown subsequently reports
     kept IDs; (c) voice-session checkpoint attribution — deferred-cleanup checkpoint attribution is limited to the
     active voice session's request generation, so if a later utterance in the same voice session captures a new
     checkpoint before an earlier staged call's handoff runs, handoff can attach the voice session's latest checkpoint
     rather than the earlier utterance's; (d) chat switch while cancellation is queued — switching chats while a
     cancellation is queued saves the outgoing chat before its cancellation is recorded; the next dispatch tick
     records it (immediately via ``main_wake.wake()`` in native builds or within ``ui.pump``'s timer interval: 1 ms
     while wake-pending, 5 ms waiting, 20 ms busy, 100 ms idle, or once any active modal-edit/window hold lifts,
     retried every 50 ms).
  2. The target and every handle resolve to the program's staged copies, of the declared type (``TARGET_TYPE``); a
     written one needs private data. The operator gets their staged names.
  3. **The time, before the operator runs** ("Time" below). The declaration's ``measure(objects)`` counts the call's
     work from ``{"target", "handles", "staged", "stage", "parameters"}``; it raises ``ValueError`` for input it
     cannot bound (``UNMEASURABLE``). ``admit`` refuses input past the bench grid's largest cell
     (``LIMIT_EXCEEDED``). After the animation guard the boundary's ID scan, one stage evaluation and the first
     snapshot are timed; the call needs its declaration's ``margin`` times its predicted seconds left in the program's
     turn (``TURN_BUDGET``, or ``PROGRAM_BUDGET`` after other operations). While it runs, its stepping loops check
     the deadline at that time once per frame and the runner checks the whole call after it (``TURN_BUDGET``: the
     stage is discarded).
  4. The written objects' Actions pass the native animation guard (``ACTION_SHARED``, ``ACTION_ASSIGNED``); tweak
     mode is refused by staging, for every kind.
  5. The operator with ``EXEC_DEFAULT`` through ``wrapped_op_seal.dispatch``, in the stage override (the stage's
     scene and view layer, the target the only selected and active object, no editor or window) in the declared mode.
     ``dispatch`` runs Blender's pre-call view-layer update first (its callbacks run there), checks the operator, then
     calls through the native ``_angelo_call_sealed``, which finds the operator with no Python run since the check
     and refuses unless the class registered under the name is the sealed one: a class registered meanwhile never
     runs. The sealed class's own ``execute`` must also take the call's one-shot token (``DISPATCH_UNVERIFIED``). Back in Object mode,
     the frame restored and evaluated; every new ID claimed (step 1), so a refused or failed call
     (``OPERATOR_REFUSED``, ``NOT_FINISHED``) leaves none of the stage's in the file. Snapshot again. The new and
     freed IDs are accounted right after the call and again last, after the snapshot, the checks and the receipt.
  6. New IDs as declared (``FREED_DATA``, ``NEW_OBJECTS``, ``OUTSIDE_STAGE``, ``NEW_DATABLOCKS``). A written object
     changes only in its declared families, which are the ones commit carries (``UNDECLARED_CHANGE``; a pose bone's
     constraint stack, the constraint settings commit cannot write, its custom properties and custom shape, which
     commit never carries: ``POSE_DATA``), with finite transforms, pose
     channels and keys (``NON_FINITE``); ``keeps_geometry`` is proven (``GEOMETRY_CHANGED``); every other staged
     object is unchanged (``READ_HANDLE_CHANGED``).
  7. ``checks(parameters, before, after)`` with the parameters as the operator received them (staged names): a
     ``fail`` refuses (``CHECK_FAILED``); an ``unknown`` is an unverified effect (``unobservable_check``, with the
     operation's index) the program's result states, never a pass. A row that is neither shape refuses
     (``MALFORMED_CHECK``), as does a lane function that raises (``MEASURE_FAILED``, ``DECLARED_FAILED``).
  8. The read-back carries ``wrapped``: the checks, the receipt (at most 2 KB, names only), the measured input and
     what it created. A ``pose`` family copies every bone's channels at commit; write handles report their families
     (``writes``), as a batch does.

* **Snapshots.** ``target``, ``created`` and ``handles`` facts (name, type, digest, modifiers as
  ``[name, type]``, children; for a mesh base and evaluated counts, open edges, closed volume, world bounds, UV maps),
  ``objects``, ``actions``, ``collections`` and ``armatures`` (Part E revisions 2 and 7). An armature's digest adds
  its Action's keys and its pose bones' constraints, never the frame. A declaration's optional ``facts(objects)``
  adds its own keys (given the staged target, handles and created objects); it may not replace these.
* **Not carried yet.** A scene-level operation (``target`` None, or ``mutates`` naming ``scene``, ``world``,
  ``world_nodes`` or ``markers``) and a bundled add-on's operator (``source`` other than ``angelo``):
  ``agent_declarations`` refuses one in ``AGENT_KINDS``. They stay reachable through a reviewed script.
* **The kinds the agent has, and why the others wait** (2.2.0):

  * Enabled: ``body_pose``, ``root_motion_extract``, ``rig_retarget``.
  * ``ik_controls_add`` adds pose-bone constraints, a stack change commit does not carry (the runner refuses it,
    ``POSE_DATA``). ``ik_fk_set`` changes constraint settings, which ``pose_constraints`` now carries; it waits for
    its own Blender suite and bound.
  * ``game_rig_make`` rebinds the control rig's meshes, which are not on the program's stage unless declared:
    through the runner it would build a rig without them.
  * ``shape_cut``, ``uv_layout`` and ``scatter`` have no measured ``input_bound`` yet (their time grows with the
    mesh).
  * ``camera_look`` and the 2.2.0 native lanes' scene-level kinds write the scene.

* **Animated rigs are bounded by their keys first.** A typed program binds an object by its exact revision, which
  reads every animation key against the observation budget. A rig whose revision is past it binds no typed program
  at all, so its calls run from the Rig menu or a reviewed script, whatever their time.

Time
====

A count fitted to one bench rig admits inputs no bench measured, and the runner's own work around a call is outside
any count (break-it round 3, M1-R3 and S1-R3). So the runner predicts each call's seconds before it runs it
(``wrapped_op_cost``), from three kinds of terms:

* **Measured live, around the call.** Two snapshots of every staged object, the two claims after the call (a pass
  over Main in C when the run made IDs; for a kind that may add IDs, ``new_ids`` or ``creates``, the last claim's one
  walk of every ID pointer that asks who uses them: the claim right after the call tracks what the journal shows and
  leaves that question to the last claim and to a refusal's teardown, so the walk runs once per call), the
  timing evaluations below, one evaluation after the call (two when it stepped frames: the frame is set back), this
  poll's hydration and the stage's last suspension (``RESIDENCY_KEY``, written by ``program_jobs.poll``) and the
  machine probe. The runner takes the boundary claim, the timing and the first snapshot before it admits the call, on
  this machine, this stage and this file; each later claim is charged what the boundary measured, and the walk the
  rate the last walk in this process measured times this file's ID count (``guards.walk_estimate``). Every call's receipt carries what its two
  later claims took (``claims_s``) beside that charge (``claims_priced_s``). The claim's fixpoint asks Blender once
  and then makes at most as many passes as the run made IDs.
* **Measured live, per stepped frame.** One stage evaluation once per frame the operator steps, times its passes:
  the slowest of the first, middle and last frame of the range it steps (``stepped_frames``: every action and NLA
  strip the staged objects play), then the frame set back, so a constraint keyed or driven to 0 influence at the
  current frame (an IK/FK switch) is timed where it is on (break-it S1-R5). Every staged object is tagged before each timed evaluation, as the call's
  writes tag what it writes, so the rig a kind writes is in it even when nothing animates it: a retarget's target
  solves its whole constraint stack every stepped frame (break-it M1-R4). IK of any chain length (0 included),
  iTaSC, drivers, constraints of any kind on the staged rigs are timed, not counted.
* **Calibrated, the operator's own Python work.** The declaration's ``cost``: seconds once per call (``fixed``), per
  staged bone, per stepped frame and per bone-frame, fitted on the bench grid and scaled by this machine's Python
  speed against the fit machine's (``machine_factor``: a short workload timed at every admission through the clock
  and workload bound when the module loaded, so a script that rebinds the module's names cannot lower it and a
  machine that slows is measured slow; the median of three runs with the thread switch interval at 0.2 ms, so a
  thread a script left running takes its share of the probe as of the operator's Python work, break-it S2-R5; never
  taken as more than four times faster).
* **Declared, the operator's own work the runner cannot see.** A declaration's optional ``price`` (a function of the
  call's view, as ``measure`` gets it) returns seconds on this stage and this machine, so no factor: work beyond one
  evaluation per stepped frame, such as a rig that drives its own bones re-evaluated for each bone written, or the
  operator's own probing. It is added to the prediction as ``declared_s``, so admission refuses on it and the
  deadline allows for it. A price that raises, or is negative or not finite, refuses the call (``PRICE_FAILED``).
  An operator's own cost gate keyed on ``grant_guard.script_running()`` is skipped on this route: a typed operation
  is not agent code, and marking it so would make every grant guard treat it as a script. Its estimate belongs in
  ``price`` instead.

``measure`` counts the work as ``bones`` (every bone of every armature staged for the call, summed), ``frames`` (the
clip it steps, times its passes: retarget's source clip, root motion's played clip) and ``constraints`` (every
constraint of every staged rig). Each is bounded by the grid's largest cell (``input_bound``): past it the call is
refused, never extrapolated. A call is admitted when the declaration's ``margin`` times its prediction fits what the
turn has left after every earlier operation of the program, native ones included (``program_objects`` sums each
operation's main-thread seconds). Otherwise it is refused with ``LIMIT_EXCEEDED``: ``TURN_BUDGET`` when it is too long
on its own (whatever ran before), ``PROGRAM_BUDGET`` when only the earlier operations make it too long, with every
term in the details and in the read-back's ``wrapped.time``.

Nothing then trusts the prediction alone (break-it S1-R5): while the call runs, ``wrapped_op_cost.deadline`` holds
its deadline (``deadline_seconds``: its margin times its prediction, or its prediction plus ``SLACK_SHARE`` of the
turn when that is more, never past what the turn has left; the same rule for every kind, so a short call is never
refused for a busy moment, r6 S3), every stepping loop (retarget's frames, root motion's sampling and writing) calls
``frame_check`` once per frame, and the runner times the whole call after it and again after its verification (the
second snapshot, the checks and the last claim); a call whose preparation already used the rest of the turn is
refused before it is dispatched. Past it the call stops at its next frame (or is refused after it, for a call
without a loop) with ``LIMIT_EXCEEDED`` / ``TURN_BUDGET`` and the time it ran; the stage is discarded and nothing reaches the scene. An under-prediction, whatever its cause, costs at most
one frame past the deadline. Known limit (2.3.0, review-tk-w10): root motion's **Turn** preflight
(``root_motion._check_axis_angle``) reads the mode curves over the clip's whole frame range before its first
``frame_check``, so a sparse clip with a long manual range and a mode curve that stays Quaternion can run that scan
past the deadline before the call stops. From the operator's own menu there is no deadline. Admission still plans on the margin
alone. The prediction's honesty is held by measurement, not by refusing people: every read-back carries ``ran_s``
and ``ran_ratio`` (the whole call's seconds and the poll's residency, the interval the prediction prices, over the
unrounded prediction), and ``benchmark_blender_wrapped_ops`` fails when any call's ratio is past its margin (Pose
Body's grid; Retarget and Root Motion are held by their bounds grids).

The grid (``benchmark_blender_wrapped_op_bounds.py``) varies every axis on each fit machine
(``wrapped_cost_fit.PLATFORMS``: the Linux and Windows VMs): bones (the humanoid with IK controls plus 0, 54, 256
role-less bones, or as many as reach the armature cap, 1,024 per rig; retarget's two rigs both that size), the roles
retarget pairs (the 21 of the core humanoid, or all 55 the layout mapper can pair, ``skeleton_profiles.ROLES`` but
Root, which it never assigns: an upper chest, eyes, a jaw and each hand's thumb and four fingers, as production rigs
carry; break-it S3-R5), dense and
sparse clips, the constraint stack of the rig the kind writes (none, Angelo's IK controls, or heavy: every padding
bone copying, limiting and tracking its grandparent, and one IK of unlimited chain length to a goal bone), a heavy
stage (a 300-bone rig with three 100 x 100 grids skinned to it beside Pose Body, what the program's bind budget
allows) and a large file (20,000 extra datablocks). A row of growing clips stops after the first cell past the turn,
and a cell whose warm-up alone takes twice the turn is kept as that one run. Each trial records the machine probe,
the load average and, on Linux, the VM's steal time; the run records its commit (one the branch's history keeps: the
grids run on the code commit, the fit is committed on top) and time window, and every cell its warm-up.

``wrapped_cost_fit.py`` drops a busy machine's bursts and refuses a run it cannot trust (``screen`` and
``contended``, break-it S2-R5). A trial is slowed when its probe took past ``QUIET`` (1.25) times the median of the
run's per-trial probes; ``STREAK`` (3) or more slowed trials in a row are a burst, dropped with the trial on either side
(the one exclusion, rule (b), set on 2026-11-28 before the run it was first applied to finished, for every run of
every machine; refusing a whole run for one short burst at its end threw away the other 95% of it). The run is refused
when its bursts drop more than one trial in twenty (``KEEP``) or a quarter of one cell's (``CELL_KEEP``), or when what
it keeps has more than ``SHARE`` (one in twenty) slowed trials, more than ``SHARE`` of its operations past ``QUIET``
times their cell's median, a cell that creeps (its last quarter's median past ``QUIET`` times its first's, rising with
trial order), or steal time past ``SHARE`` of the operations' time. The factors and the reference keep the whole run's
probe median. ``python3 wrapped_cost_fit.py`` prints each run's kept and dropped trials. An isolated slow probe or operation is the system's own background work, which people's
machines have too: it stays in the data, so the fit covers it. The reference and every factor come from the median
of the per-trial probes, never from the run's two endpoint probes. It fits each kind's terms as the smallest
non-negative ones with every cell's p95 covered on every machine (an exact linear program), rounded up, its reference
rounded down, and sets the margin from what the fit never saw (break-it S2-R4, M1-R5, N1-N2): each cell left out on
every machine at once and predicted by the refit; each machine left out whole and every trial of it predicted by a fit
of the others, at its own probe's factor (the machine factor is the least-proven part of the model: Linux alone
predicts Windows within 1.45); and every warm-up under the full fit. The margin is the worst held-out trial, rounded
up to 0.05 and never under 1.5.

Machines the fit never sees are validated, not fitted (``wrapped_cost_fit.VALIDATION``: Mac 1, whose Python speed
against its RNA and mathutils work differs from the x86 VMs'): their grid is committed in
``wrapped_cost_runs/validation/`` and every trial must be within its kind's margin at its own probe's factor. A
miss there means Mac 1 joins ``PLATFORMS`` (a refit on three machines) or the margin is carried per platform family.
``test_native_wrapped_op_cost`` recomputes the declared costs from the committed runs and requires quiet, recorded
runs, every axis on the grid (every role paired included), every cell covered, every held-out trial and every trial
of every machine, Mac 1's included, within the margin.

How a lane enables its operation
================================

1. Declare it in your module's ``WRAPPED_OPS`` and list the module in ``wrapped_op_modules.MODULES`` (as before);
   ``test_native_wrapped_ops`` registers it.
2. Write ``parameters`` in ``wrapped_op_params.KEYWORDS`` only, every object closed, every number bounded. Give the
   target's name parameter as ``target_property`` (a required string with no default), and every other object
   parameter a ``handle`` (``read`` unless the operator changes it). ``mutates`` names exactly what it changes, from
   the families commit carries (``wrapped_op_kinds.CARRIED``; the runner refuses a change in any other;
   ``pose_constraints`` is an existing pose-bone constraint's settings, as retarget's IK switches), ``creates``
   and ``new_ids`` what it may add.
3. Give it a ``measure(objects)`` returning ``{"bones", "frames", "constraints"}`` (every bone it stages or visits,
   every frame it steps times its passes, every constraint of the rigs it stages, never a narrower count), run the
   time grid for it on the fit machines, and declare
   ``wrapped_cost_fit``'s ``cost`` and ``input_bound``: an enabled kind always has both, and
   ``test_native_wrapped_op_cost`` must pass on the committed runs. Raise ``ValueError`` with words for input it
   cannot bound (a frame-stepping kind refuses other objects in the program).
4. Write ``checks`` against the snapshot keys above, with the staged names the parameters carry; add ``facts`` for
   anything operation-specific. A fact you cannot read is ``unknown``, never a pass.
5. Add a Blender suite (copy ``test_blender_wrapped_ops.py``'s helpers): the program stages and commits what the
   operator does run directly on a twin, one Undo restores it, Redo repeats it, and a call over the bound, a failed
   check and a refused input leave no stage. Then list the kind in ``AGENT_KINDS``.
6. Measure the latency of your kind against the script route it replaces (``benchmark_blender_wrapped_ops.py``'s
   pattern) on Mac 1 and the Windows VM, every trial kept, and the always-sent bytes (``coverage_prefix.py``: one
   name, about 10-22 B, in Claude's plan schema, Codex's tools, the program reference and the team instructions);
   add the pins' lines to the release's budget ledger.
7. Name the kind in your feature guide's agent example as a program operation, not a script.
8. A new runner guard gets a case in ``test_blender_wrapped_op_guards.py`` (``test_native_wrapped_op_runner`` fails
   on a refusal reason no Blender case names) and a line in ``wrapped_op_guard_mutations.py``.

Measurements
============

Script route against runner route for Pose Body (``benchmark_blender_wrapped_ops.py``; one warm-up of each, then 20
timed pairs in alternating order, every trial kept), 2026-11-27, median (p95):

=============  ==================  ==================  ====================
Machine        Script route        Runner route        Runner's own work
=============  ==================  ==================  ====================
Mac 1          9.0 ms (9.6 ms)     89 ms (93 ms)       8.8 ms (9.5 ms)
Windows (c5)   30 ms (33 ms)       339 ms (369 ms)     32 ms (36 ms)
=============  ==================  ==================  ====================

The runner's own work (stage copy, call, snapshots, checks) costs what the script does; the rest of the runner route
is the typed program's shared pipeline (revisions, verification, commit), the same for every program kind. The
approval it saves is the larger part: in Ask the program card replaces a script card.

Time grid (``benchmark_blender_wrapped_op_bounds.py``; the fit and its tables are in ``wrapped_cost_runs/``): see
"Time". It replaces the round-3 bounds, which varied frames on 54-bone rigs only; those runs, both Windows sessions
included (the first stopped at the then-declared bound, retarget p95 1.95 s at 1,350 bone_frames), are kept with the
lane's results and no longer set anything.

Tests: ``tests/python/angelo_agent/test_native_wrapped_op_budget.py``,
``tests/python/angelo_agent/test_native_wrapped_op_cost.py``,
``tests/python/angelo_agent/test_native_wrapped_ops.py``, ``tests/python/angelo_agent/test_native_wrapped_op_kinds.py``,
``tests/python/angelo_agent/test_native_wrapped_op_runner.py``, the Blender suites
``tests/python/angelo_agent/test_blender_wrapped_ops.py`` and ``tests/python/angelo_agent/test_blender_wrapped_op_guards.py``,
and the revert check ``tests/python/angelo_agent/wrapped_op_guard_mutations.py``.
