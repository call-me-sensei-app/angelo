.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Background Jobs
===============

Renders, texture bakes, physics and simulation bakes and USD/Alembic exports
can take minutes or hours, and how long is not known in advance. They never run
inside an agent turn, a staged program, a commit or a reviewed Python script.
The agent starts them with ``angelo_job_start``; they run as Blender's own
window-manager jobs (the same jobs as F12, Bake or File > Export), with
progress and a Cancel button in the chat and the status bar, and their result
reaches the agent in a later message. Long or unbounded work gets this job
contract, never a typed program with a time bound.

Module ownership
----------------

=============================  ===================================================================
Module                         Responsibility
=============================  ===================================================================
``job_spec.py``                The two tool schemas, kinds, per-kind fields and bounds. Pure.
``job_store.py``               Records, ``jobs.json``, startup reconciliation and the model-facing
                               entries of the jobs block. Pure.
``job_manager.py``             One job at a time: queue, progress, ETA, time budget, cancel,
                               file-close interruption. Assigns job IDs. Pure.
``job_deadline.py``            The time budget as a deadline the job's own break check reads;
                               a Cycles job's peak memory (see "Time budget").
``job_outputs.py``             Output admission, anchored hidden staging held from creation to
                               publication, all-or-nothing set publication. Pure.
``job_output_names.py``        The names an output is published under: its own, else the next
                               free one with the job's ID. Pure.
``exclusive_rename.py``        A rename between held folders that never replaces (macOS, Linux),
                               which moves a new output folder into place. Pure.
``job_output_links.py``        A staged folder's files published into a new output folder: links,
                               or moves where a volume has no links. Pure.
``job_recovery.py``            An animation render's finished frames kept after a quit, crash,
                               file load or failed publication, and rendering the rest. Pure.
``job_frame_check.py``         Whether a written PNG, JPEG or OpenEXR file is whole, from its
                               own bytes. Pure.
``job_resume.py``              Rendering the frames a kept render lacks into its folder, on the
                               person's click. Pure.
``job_render_keep.py``         How an animation render ends without removing a finished frame
                               (``RenderRunner``'s ``KeepFrames`` part).
``job_exports.py``             USD and Alembic export runners.
``job_settings.py``            Scene settings a job changes for itself, recorded on the scene and
                               restored (also after a save or a crash).
``job_runners.py``             The runner base and renders on Blender's jobs.
``job_render_outputs.py``      Every file a render writes, named before it starts (per view,
                               per File Output item), and the check of what was written. Pure.
``job_render_scene.py``        A scene's views and File Output nodes read into that plan, and
                               the settings that send each file into the job's staging.
``job_render_samples.py``      Effective per-layer sample counts (Cycles policies, EEVEE layer
                               counts) and the layer settings a job holds. Pure.
``job_animated_settings.py``   Scene animation of a job's own settings, muted for the job, and
                               the greatest value of an inherited animated setting. Pure.
``render_reach.py``            Compositor File Output nodes and the other scenes a Sequencer's
                               scene strips render. Pure.
``job_render_route.py``        Which agent renders run in a child Angelo, and the memory projection
                               (see `Renders in a separate process`_).
``job_render_child.py``        That child: the copy of the scene, its process, the watchdog thread
                               (stop, budget, memory) and ``RenderRunner``'s ``ChildPhase``.
``render_child.py``            Runs inside that child: the parent's Cycles devices, the render, its
                               device and memory reports. Never imported.
``job_render_video.py``        Format MP4: the encode phase after a complete render, the child
                               Angelo's command, the MP4 completeness check (see
                               `Video output`_).
``video_encode_child.py``      Runs inside that child: the frames into an H.264 MP4 through
                               Blender's Sequencer and bundled FFmpeg. Never imported.
``shot_capture.py``            A shot from the active camera as render jobs: first and last
                               frame in EEVEE, the move as a Workbench MP4 (see
                               `Shots from the camera`_).
``shot_capture_ui.py``         Make Video from This Shot: the Render menu, the camera menu and
                               the chat bar's + menu; the finished shot's library images and row.
``render_extensions.py``       Add-on or script Python a render or bake would run (engine,
                               handlers, drivers), and the approval bound to it.
``render_drivers.py``          Scripted drivers whose own Python a render would run: on what
                               the scene reaches, beyond arithmetic, not blocked by Blender's
                               restricted mode.
``job_bakes.py``               Texture, physics and simulation bake runners.
``job_bake_caches.py``         A simulation bake cached on disk: its folder in the job's
                               output, the settings that send it there, and the path from the
                               .blend the scene reads it by afterwards.
``job_fluid.py``               A Mantaflow (smoke, fire, liquid) bake: a ``BAKE_SIMULATION`` whose
                               target is a fluid domain, into the job's folder, its cache state
                               read and written directly (see `Fluid bakes`_).
``job_fluid_plan.py``          A fluid bake's grid, memory and disk estimates, expected files and
                               unsafe folder names, before it starts. Pure.
``job_retopology.py``          ``RETOPOLOGY``: Object > Retopology on its target into a new object,
                               the receipt read from the facts measured on it (``retopology.rst``).
``job_retopology_spec.py``     Its fields, bounds, operator call and receipt. Pure.
``job_uv_layout.py``           ``UV_LAYOUT``: the ``uv_layout`` operation's layout on its target, one
                               Pack Islands job per tile; a cancel puts every UV back
                               (``uv_layout.rst``).
``job_uv_layout_spec.py``      Its ``layout`` field (the operation's own parameters) and receipt. Pure.
``job_bake_maps.py``           ``BAKE_MAPS``: a texture set's bakes one after another on Blender's
                               bake job, read back, written on a worker thread, published at once
                               (see `Texture sets`_).
``bake_maps_spec.py``          Its channels, packing presets, file names, bit depths and request
                               fields. Pure.
``bake_maps_pairs.py``         Its high-to-low pieces (``pairs``): their check and declaration. Pure.
``bake_maps_extra.py``         Its lighting and node maps: requests, channels, files (see
                               `Lighting maps`_, `Node maps`_). Pure.
``bake_maps_nodes.py``         A node map's material, node and output, read from Blender.
``bake_maps_graph.py``         What each channel of a material is (closures, mixes, groups, folded
                               constants).
``bake_maps_emit.py``          The temporary Emit graph a bake adds (packed scalars, the AO node)
                               and its removal.
``bake_maps_plan.py``          A target's channels, bakes, constants and UDIM tiles, before it
                               starts.
``bake_maps_steps.py``         One bake: its scratch image, the materials' temporary nodes, the
                               pixels read tile by tile, and their removal (also after a save).
``bake_maps_pack.py``          Sums into channels (weights, alpha, emission and height ranges) and
                               packing. Pure (numpy).
``bake_maps_encode.py``        PNG (8/16-bit) and OpenEXR (half/float, ZIP) writers. Pure (numpy,
                               zlib).
``bake_maps_write.py``         One target's files: its preparation and each file, as units. Pure (numpy).
``bake_maps_queue.py``         The units on one pool under one memory budget. Pure.
``bake_maps_material.py``      The baked material, wired to the published files.
``export_baked.py``            A target's binding to its baked material; which objects Angelo's glTF
                               exports write with it (see `Baked materials at export`_).
``export_baked_reads.py``      The digest of everything a bake read, for its freshness check.
``bake_maps_card.py``          The Bake Maps card and ``angelo.bake_maps`` (the chat bar's + menu).
``bake_maps_card_corner.py``   Its corner phases: kept clear of what it bakes, folded where no corner is.
``bake_maps_card_light.py``    Its Lighting and Node Maps section.
``bake_maps_text.py``          The words its card, approval and chat card share.
``job_bake_targets.py``        A texture bake's images and objects: the materials' own bake
                               image or a named one, UDIM tiles, the checks Blender makes only
                               inside its job, and whether a bake that ended wrote the images.
``job_host.py``                The tools on ``BlenderExecutor`` (admission, execute) and the scene
                               guard while a job runs.
``job_ui.py``                  The shared manager in Blender: poll timer, file events, notices,
                               status-bar item, ``angelo.job_cancel`` / ``angelo.job_open``.
``job_chat.py``                The chat card: pure layout, states and translatable text.
``job_approvals.py``           Approval text from the host's admission facts.
``chat_cards.py``              Cards attached below an activity row (flow runs, jobs): height,
                               drawing, clicks, pressed state and keyboard focus.
``render_device.py``           Cycles on the GPU by default (see "Render device"): the agent's
                               name for ``angelo_render_device.device`` (the setup and its
                               saved listing), with ``render_device_facts`` (the device a
                               render uses and why, the estimate) and ``render_device_session``
                               (the gate Cycles calls). The package lives in
                               ``scripts/modules``: Cycles imports it, never the agent.
``bpy_angelo_jobs.cc``         ``_bpy._angelo_jobs``: progress, stop, the job notifier, the
                               document's auto-execution flag and the desktop notification calls.
``bpy_angelo_jobs_work.cc``    ``_bpy._angelo_jobs.running_work`` (every job type that is someone's
                               work, whoever owns it), ``running_scene_jobs`` (every job type whose
                               thread evaluates the document's scene or writes its data: the
                               parallel sessions' live view and bindings wait, ``scene_jobs.py``)
                               and the asset catalog checks Restart to Update makes
                               (updates_and_reports.rst, "Never during work").
``job_desktop.py``             Outside the window: the computer held awake while a job runs, and the
                               operating system's notification when a long job ends (see
                               `Away from the computer`_).
``job_desktop_prefs.py``       Its two preferences, a mix-in of the add-on's preferences; switched on
                               the AI Providers page (``providers_page_model``).
``desktop_os.py``              The power and attention calls through ctypes: macOS power
                               assertion, Windows power request, Windows taskbar flash.
``desktop_linux.py``           Linux: the desktop's notification service, the portal's
                               Suspend inhibition and its reduced-motion setting, all done by
                               one worker thread (``Service``); the main thread never waits.
``desktop_linux_bus.py``       That worker's own private session-bus connection through GIO by
                               ctypes (never GIO's shared one), and D-Bus value conversion.
``bpy_angelo_desktop*.mm/cc``  macOS Notification Center (UserNotifications); a stub elsewhere.
``view_render.py``             ``angelo_view``'s RENDERED look: a render through the same manager
                               that is not a job tool (see "Looks"). ``view_finished.py`` shows
                               a finished job's picture to the model, ``view_job_output.py``
                               one output of a job that published several. ``view_wait.py``
                               holds a view call while its render job finishes.
=============================  ===================================================================

The tools
---------

``angelo_job_start`` takes a ``kind`` and its fields (``job_spec.FIELDS``;
any other field is refused, never ignored). The schema is one flat object, so
its declaration states each kind's fields and which are required
(``job_spec.fields_by_kind``, made from ``FIELDS`` and ``REQUIRED``, the tables
the validator reads): the declaration never offers a field the host refuses for
that kind. Before it did, a GPT-6.1 Sol plan named a still render with an
animation's ``name`` and lost a correction round (2026-10-29).
``test_native_tool_kind_fields.py`` holds every declared tool to this: it calls
each tool's validator with each property under each value of its ``kind``,
``mode``, ``action`` or ``operation`` and fails on a refusal the declaration
doesn't state. A ``RENDER_STILL`` also reads a
whole, in-range ``frame`` alone as ``frame_start``, and a ``frame_end`` equal
to its ``frame_start`` as the same one frame (``job_spec.still_frame``): both
name exactly one frame, so refusing them would only cost the model a correction
round. Any other frame field or value is refused:

=====================  ===========================================  ======================
Kind                   Fields (required in bold)                    Blender job
=====================  ===========================================  ======================
``RENDER_STILL``       **output**, frame_start, resolution,         Render (one frame)
                       samples, format
``RENDER_ANIMATION``   **output**, frame_start, frame_end, name,    Render animation
                       resolution, samples, format
``RENDER_REGION``      **region**                                   Render (a region over
                                                                    the last render;
                                                                    ``render_region.rst``)
``BAKE_TEXTURE``       **target**, bake_type, samples, output,      Cycles object bake
                       sources, cage, extrusion, ray_distance,
                       image, resolution
``BAKE_MAPS``          **output**, target or targets, maps,         Cycles object bakes,
                       packing, for_engine, for_link, resolution,   one per channel
                       margin, format, depth, material, samples,
                       sources, cage, extrusion, ray_distance,
                       light_maps, node_maps
``BAKE_PHYSICS``       (none)                                       Bake All Dynamics
``BAKE_SIMULATION``    **target**, output (required for a fluid     Geometry-nodes bake;
                       domain)                                      Mantaflow bake
``EXPORT_USD``         **output**, frame_start, frame_end           USD export job
``EXPORT_ALEMBIC``     **output**, frame_start, frame_end           Alembic export job
``RETOPOLOGY``         **target**, faces, symmetry                  Object > Retopology
                                                                    (a new object;
                                                                    ``retopology.rst``)
``UV_LAYOUT``          **target**, layout                           Pack Islands, once per
                                                                    tile (``uv_layout.rst``)
=====================  ===========================================  ======================

Every kind also takes ``minutes`` (the time budget, default per kind, at most
720) and ``queue``. A render's ``format`` is PNG (the default), JPEG, OpenEXR,
or ``SCENE``: the scene's own image settings, untouched, as F12 writes them
(multilayer OpenEXR with every pass of every rendered layer, TIFF, DPX and the
rest, with the scene's codec, colour depth and mode; `Deliverables`_). An
animation also takes ``MP4``: PNG frames, then an H.264 video encoded from them
and published beside them (`Video output`_); a still refuses it. An
animation renders on the scene's own frame step, as F12 does. ``output`` is a new workspace-relative path: a file for a
still or an export, a folder for an animation, baked images, a simulation's disk
cache, or a still that writes several files (`Stereo, multi-view and File Output
renders`_). ``resolution``, ``samples``, ``format`` and the frame range apply to
the job only. Bounds are checked before anything starts (``job_spec``): at most
10,000 frames, 16,384 pixels a side, 100 million pixels a frame, 16,384 samples
and 2 x 10^13 pixel-samples-frames in all. A refusal names the bound and asks
the agent to ask the person, not to split the work on its own.

A texture bake names everything it reads and writes; nothing comes from the
person's selection or active object:

* ``target`` is the object baked onto. With ``sources`` (1 to 8 other observed
  objects) the bake is high to low: Blender's Selected to Active, with the
  sources and the target handed to its bake operator in a context override.
  ``cage`` is a mesh with the target's faces that encloses the sources;
  ``extrusion`` (how far out rays start) and ``ray_distance`` (how far they
  reach, 0 for no limit) default to the person's own bake settings; while those
  are still Blender's defaults (0 and 0, which never reach a source outside the
  target) and there is no cage, they are measured from the meshes (`Measured
  distances`_) and the approval and receipt say so (``measured_distances``). Every one of
  Blender's twelve Cycles bake types works either way. Displacement is not among
  them: Blender bakes it only from an object's own Multires levels, with another
  operator, which is not a job kind.
* ``image`` is the image to bake into, by its resource ID
  (``dat:<epoch>:IMAGE:<uid>``), whatever node is active in the materials.
  ``resolution`` instead makes a new image of that size, named
  ``<target> <Map>``: Non-Color for normal, position, UV, roughness, ambient
  occlusion and shadow maps, 32-bit float for position, 8-bit otherwise, kept by
  a fake user until a material uses it. With neither, each material's active,
  selected Image Texture node decides, as in Blender.

The call returns at once with the job ID (``j<n>``, unique across restarts) and
its status (``running`` or ``queued`` with its position). A job with an output
also says where it lands, without a local path (``job_host.output_location``):
``output`` is relative to the chat's file workspace, ``workspace`` says which
folder that is (the file tools' workspace, whose root the context names once:
the folder the saved .blend file is in, or, while the .blend is unsaved,
Angelo's own folder for the chat, reached through the card's Open button),
``output`` is where it writes (the next free name when the one asked for is
taken, `Taken names`_, with ``requested`` and a note saying so), and
``if_taken`` the name after it, should that be taken too as the job ends
(``job_output_names``, the same rule as publication; the jobs block names what
was published). With these the agent can tell the person where a render is
saved and whether its name is final, without guessing a local path. A
Codex plan stopped at a later item keeps them in its correction prompt
(``program_completion.continuation_receipt``). ``angelo_job_cancel``
stops a queued or running job of the same conversation; it needs no approval
(it only stops approved work and undoes the job's own temporary changes) and
answers ``stopping``; the outcome arrives in the jobs block.

Admission and approval
----------------------

``BlenderExecutor.precondition`` runs the same admission as ``execute``
(``job_host._admit``), so an approval never offers what would be refused: the
request is validated, the target resolved from an observed handle, the output
admitted, the runner built (which refuses what Blender would refuse or ask
about later) and the queue checked (``JobManager.admit``). The precondition
carries the runner's admission facts (``Runner.describe``), so the approval
shows the resolution, samples, frames, images or caches the job will really use,
read from the person's own settings even while another job has replaced them
(``job_settings.scene_value``).

Refused at admission: a render without a camera; a multi-view render with no
enabled view or with views sharing a file suffix; a File Output node in a linked
node group, with a video format, or with linked items that share a name or carry
``#``, braces or a separator in it (the job could not name their files);
``samples`` on an engine without them; a texture bake onto a mesh without UVs or
faces, outside Object Mode, excluded from the view layer or disabled in renders,
with no bake image (neither ``image`` nor ``resolution`` and a material without
an active, selected Image Texture node), with a linked material or image the job
could not use, from a source outside the view layer, with a cage that is not a
uniquely named mesh with the target's faces, into a UDIM image with a tile that
has no pixels or with none of the target's faces in any of its tiles; a physics
bake with nothing left to bake, or a disk cache in an unsaved file; a simulation
bake without a target, of a linked object, whose bakes are set to disk when the
request has no ``output``, or with an ``output`` in an unsaved file or in a
workspace that is not the file's folder; a staged change in progress. An
output whose name is taken is never refused: the job writes under the next
free name (`Taken names`_).

A Claude plan's job start whose arguments are invalid is refused before the
plan runs, as at admission: the plan runs up to it, nothing after it runs, and
the model gets the error and one correction (``agent_integration.rst``,
"Operations the host refused alone"). A self-check never holds a job start
back.

Every documented bound (frames, resolution, samples, the time budget, the
pixel-samples-frames work) applies to the values the job will really use, not
only to the request's own fields: a render's frame range, resolution and samples
inherited from the scene, a texture bake's image sizes and scene samples, the
span a physics bake steps through (earliest cache start to latest end) and each
simulation's own or the scene's range (``job_spec.check_frames``,
``check_resolution``, ``check_samples``). Each runner's ``admit`` runs at
admission and again when the job starts, since a queued job's scene can change
in between; a refusal names the source and the limit ("The frame range of the
scene, 1 to 20000, is 20,000 frames; a job does at most 10,000. Ask the person
for a shorter range ..."), so the model can relay it.

Render sample bounds include every rendered view layer. Cycles' Use, Bounded
and Ignore policies apply when samples are inherited. An explicit
``samples=N`` replaces the scene count for the job and caps each nonzero layer
override at N; zero/default layers inherit N. It can raise quality above the
scene's saved count while preserving lower explicit layer overrides. The work
bound sums the rendered layers' counts before multiplying by views and frames.
The receipt's ``samples`` is their maximum; multiple layers and an explicit
single-layer selection add ``layer_samples`` to the receipt and approval.
Scene and per-layer denoising retain the person's settings for production
renders. A preview additionally preserves a lower original inherited count,
since its sample cap only reduces rendering work.

A refused request started nothing, and its result says so
(``scene_changed: false``), whichever point refused it: the request's own
fields (``validate_job``, before anything runs: the host answers in one line
that names the limit and what it got, since a Claude plan's schema carries no
string lengths), admission at dispatch, admission again after the approval,
Blender refusing the job at its start (``status: failed``), or a cancel of a
job that ended. A turn therefore goes on (``agent_integration.rst``, "Failed
plan steps"): in a typed plan, Claude's or Codex's, the model gets the refusal
and submits a corrected plan, approved again, within the request's correction
budget (``claude_outcomes.correctable_failure`` names the job tools beside the
staged programs); as a tool call the refusal is an answer inside the turn. A
decline, an expired approval and a result that does not say the scene is
unchanged end the turn.

In a Claude plan, a job started after the plan's own script recorded a failing
kit check renders that build: nothing holds it, but its approval lists the
checks failing then ("These self-checks of the agent's scripts fail now: ..."),
as a fact (``self_checks.SelfChecks.sharer``; ``agent_execution.rst``, "The
script kit and self-checks"). A cancel in a plan whose job is still stopping
lets that job end, for up to 15 s (``plan_recovery.STOP_WAIT``; the measured
stop latency is 0.3-3 s, see `Lifecycle`_), before the plan's next step, so a fix after a cancel
does not meet a busy scene (``WRITER_BUSY``); the cancel's result then has the
job's final status. A Codex turn's next call comes after a model round.

A job start that waits for the person's approval is a call the host holds, so
neither turn limit runs meanwhile (``turn_activity``: the Codex wait asks
``tools_pending``; a Claude plan's operations run between rounds, outside the
wait). A started job is not held: the call returns at once with the job's ID
and the job runs outside the turn.

The job tools are declared only where they can run: a binary without the native
``_bpy._angelo_jobs`` (a stale development build) neither declares them nor
mentions them in its instructions (``job_spec.native_jobs_available``). Release
builds always have the module, so their requests are byte-identical either way.

Animated settings
~~~~~~~~~~~~~~~~~

Blender evaluates a scene's animation on every frame it renders, and an
animated or driven setting is set again each time: a keyed ``cycles.samples``
of 64 and 128 rendered those counts against an approved 8. So every setting a
job sets for itself is held: ``job_settings.Overrides`` mutes the F-Curves on
the scene that write that exact path (the scene's Action, its NLA strips'
Actions and its drivers; ``job_animated_settings``), records them in the
restore tag and unmutes them with the restore, also from a file saved while
the job ran. A channel already muted is left alone. With ``samples``, the job
writes the Cycles layer policy and every rendered layer's count too (unchanged
where they need no change), so all of them are held and what renders on every
frame is what the approval states. A setting the job inherits counts at its
greatest value on the job's frames (keyframes of the scene's own Action with
the Replace blend, evaluated per frame); a driver, an NLA strip, another blend
or an animated layer policy cannot be known before rendering, and admission
refuses with a request for an explicit value, which the job then holds. The
same applies to an inherited animated resolution.

EEVEE has no layer policy: a nonzero view-layer count replaces the scene's
(Blender's ``eevee_sampling.cc``), so admission measures it as Cycles' Use and
an explicit ``samples`` or a look caps each nonzero layer count by writing it.

Sequencer scene strips and extension code
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

With its Sequencer on, a render also renders the scenes of its unmuted scene
strips: Camera input renders that scene through its own pipeline (its
compositor, File Output nodes and render settings), Sequencer input renders
that scene's strips in turn (``render_reach``). A job plans only its own
scene's File Output nodes, so a File Output node of a scene it reaches refuses
the job; the other scenes are listed in the approval ("The Sequencer also
renders ... with their own render settings") and bound like its files: a
queued job whose Sequencer now renders other scenes is refused at start. Every
reachable strip, scene and node group is visited once; past 10,000 strips,
4,096 groups or 100,000 nodes admission refuses rather than approve an
unchecked tail.

A render or bake can run Python that does not ship with Angelo: an add-on's
render engine, ``bpy.app.handlers`` the job fires (render, compositor and
frame-change lists for renders, the bake lists for texture bakes, the
frame-change lists for physics and simulation bakes, and for every kind the
depsgraph-update lists, which the job's own temporary settings and frame
changes trigger) and scripted drivers
whose own Python the render would run (``render_extensions``,
``render_drivers``). A driver counts only when it needs Python (Scripted, not a
simple expression, or using ``self``), the render evaluates it (its data-block
is reached from the scene through ID references, ``bpy.data.user_map``:
objects, their data, materials, node groups, the world, the compositor,
background-set and Sequencer strip scenes; another scene's object is not), and
its expression goes beyond the arithmetic, builtins and ``math``/``bl_math``
functions Blender lets any file run. With the document's auto-execution off,
Blender's restricted mode blocks every other expression except one that calls
an entry of ``bpy.app.driver_namespace``, so only a namespace entry that does
not ship with Angelo (an add-on's function) counts then. Restricted mode is
trusted only while auto-execution has stayed off since the document loaded:
Blender keeps running an expression it compiled while auto-execution was on
(``render_drivers.restricted`` remembers, the preference is followed on the
message bus, a load starts again). Without the native flag, auto-execution
counts as on. The approval names it ("Runs Python from
add-ons or scripts, which Angelo can't check") and carries its fingerprint
(the engine, each handler's list, module and name, each such driver's owner,
path and expression), so the precondition check before dispatch refuses a
change since the approval, and ``Runner.start`` refuses a change while the job
was queued (``STALE_SETTING``; starting it again asks again). A handler's body
is the extension's internals: reloading the same handler does not ask again.
The code is never disabled: approving the job approves running it. Not
covered: exports (exporter hooks); ``bpy.msgbus`` subscribers to the settings a
job sets (Blender calls them after each write, and Python cannot list them; the
application can, ``_bpy._angelo_jobs.msgbus_subscribers``, and every view
uses it, but a job's approval does not list them, since every job already needs
the person's explicit approval); and Python an add-on runs beside a job rather
than in answer to it, from a timer, a modal operator or a draw callback, which
neither Python nor the application can list.

Lifecycle
---------

States: ``queued`` → ``starting`` → ``running`` (→ ``stopping``) → ``done``,
``cancelled``, ``failed`` or ``interrupted``. One job runs at a time across the
application; at most four wait (``queue=true``); a queued job is measured again
when it starts. ``job_ui`` polls every 0.25 s while a job is queued or running
and redraws the chat and the status bar only when what they show changed. A
RENDERED look is also watched every 20 ms and finished as soon as its render
ends (``look_notify``; ``ANGELO_LOOK_NOTIFY=0`` turns it off).

Progress is Blender's own job progress (``WM_jobs_progress_type``). For an
animation it is the finished frames (counted as whole files in staging) plus the
current frame's progress. The ETA appears once progress is at least 2% after
3 s. The time budget cancels a job with reason ``time_budget`` (see "Time
budget"). A runner ``start`` either starts Blender's job or leaves nothing
behind.

Time budget
-----------

The budget is enforced where the job runs, not only by the main thread:

* **A deadline the job reads itself.** When a render job or texture bake starts
  (not the agent's looks, ``RENDER_PREVIEW``, whose budget ends them once they
  have samples to show),
  the manager sets its budget as a deadline (``job_deadline.arm`` →
  ``_angelo_jobs.deadline``, ``BKE_angelo_job_deadline.hh``). The render
  job's ``render_breakjob`` and the bake's ``bake_break``, which every
  renderer polls from its own thread, return true once it passes, so the job
  stops itself however busy the main thread is. The deadline belongs to that
  one job, its kind (render or bake) and its scene: a render or bake the
  person starts meanwhile, of another scene or another kind, never reads it,
  and the job's own end callback (``render_endjob``, ``bake_freejob``) clears
  it, so it cannot outlive the job (a Reload Scripts or a dropped manager
  included). The manager's 0.25 s timer still checks the budget too. A job is
  recorded as cancelled with reason ``time_budget`` only when its break check
  returned true because of the deadline (``_angelo_jobs.deadline_fired``); a
  job that finished on its own keeps its output, however late the timer sees
  its end (the break-it review found finished stills thrown away when the
  end was seen just past the budget). A build without ``deadline_fired`` uses
  the timer alone. The native suite ``test_blender_render_deadline`` (GUI,
  every platform, a GPU required) holds the main thread past a GPU still's
  budget and checks that its own break check stopped it, that the person's
  render afterwards and a render under another scene's passed deadline run to
  their end, and that a texture bake is stopped by its deadline and its image
  put back. The production job suites' shared harness
  (``production_jobs_harness``) counts no time Cycles reports as loading its
  render kernels against a phase or the suite timeout, up to
  ``KERNEL_LOAD_CAP_S`` per load. The runner adds that cap to those suites' kill
  timeout, and each receipt records ``kernel_load_s``. The first run on a new
  Cycles version compiles its Metal kernels cold, which took longer than one
  phase on 5.3 (``test_native_kernel_load``).
* **Cycles' Metal BVH build reads its cancel.** Its throttler waits
  (``BVHMetalBuildThrottler::acquire`` and ``wait_for_all``,
  ``intern/cycles/device/metal/bvh.mm``) used to sleep until every earlier
  GPU build finished, never reading the session's cancel. On a memory-starved
  machine those builds can take hours, so neither Cancel nor the budget could
  end the render. They now return on cancel. A build still on the GPU writes
  its result only through its BVH's build owner (``BVHMetal::BuildOwner``),
  which the BVH's destructor detaches, so a cancelled session can free its
  BVHs without a late completion handler writing into freed memory. A BLAS
  build acquires before it creates its command buffer, so a cancelled acquire
  releases only the buffers it allocated: a command buffer dropped uncommitted
  still runs its completion handlers on deallocation, and they would release
  everything a second time (found by the break-it review, reproduced on macOS
  26). The throttler is process-wide: the next render still waits for builds
  already on the GPU, but that wait is cancellable too.
* **The estimate is a fact, never a refusal.** A render's time is a fixed
  part (kernel load, scene sync, BVH build, GPU synchronization, writing the
  image) plus a part that grows with megapixels x samples x frames.
  ``render_device`` keeps the last few finished Cycles renders per device.
  Two of the same scene (``detail["scene_uid"]``, local only) and the same
  frames x views, with work at least 2x apart, times at least 1 s apart
  (``FIT_MIN_SPREAD``) and the larger also the slower, give a fitted estimate:
  fixed part plus the per-work part scaled (``render_device.fitted``).
  Otherwise one render gives a scaled fact: its time before the first sample
  (the manager records ``first_progress_s``) plus the rest scaled, else its
  whole time. The estimate goes to the approval card (translated) and to the
  model's facts; the deadline, not the estimate, ends a render at its budget.
  Measured on Mac 1 (2026-10-23, 3 scenes x Cycles CPU/GPU/EEVEE, stills):
  one-render estimates were over 2x the real time in 60-71% of 513 cases; a
  fit of an unchanged scene was 0.88-1.15x with exact times, and at most
  1.48x with the manager's 0.25 s end stamps added once the two times are
  1 s apart (with only the larger at least 1 s: up to 3.2x). A fit across a
  scene that changed between its two renders (a small look, more building, a
  big render) was over 2x in 25-30% of cases whatever the check, and fits
  across frame counts read an animation's per-frame setup as work (break-it
  review), hence the same-scene and same-frames rule. Refusing a render on
  its estimate needs a check that the scene is unchanged since the fitted
  renders; that is in the 1.1 backlog, not here.
* **Peak memory.** While a Cycles job runs, once it has shown progress (before
  that the scene's Render still holds an earlier render's stats),
  ``job_deadline.observe_memory`` keeps the largest memory its render reported
  (``_angelo_jobs.render_stats``); a finished job's entry carries
  ``peak_memory_mb``.
* **Known edges.** A deadline that passes in the milliseconds between a
  still's last sample and the pipeline's final break check, or the timer
  stopping a job Blender has finished but not yet handled, still counts as a
  budget stop (as before the deadline). A bake the deadline stopped is
  reported to Blender's own ``object_bake_complete`` handlers as complete
  (the deadline sets neither ``G.is_break`` nor the job's stop flag); Angelo's
  runner records it as stopped and puts the image back. The estimate's work
  model (megapixels x samples) ignores adaptive sampling's noise threshold,
  so a high sample cap may be overstated; not yet measured. A one-render
  estimate of an animation repays the observed render's setup on every
  frame: overstated when that setup held the session's one-off kernel load,
  or when Cycles' persistent data keeps the scene between frames (review
  round 3 modelled 4.8-8.3x). Either way the estimate is a fact, not a
  limit.
* **Limits.** A render inside the application shares the interface's GPU and
  memory: on a starved GPU the main thread is held up (Blender's Metal
  presentation waits for the GPU), and a stop never frees GPU work already
  queued. Heavy agent renders therefore run in a separate process (`Renders
  in a separate process`_). Found by a 4K, 512-sample island render (1.0.3,
  2026-10-22) that waited hours in ``build_TLAS`` with the machine's memory
  exhausted.

Stop asks Blender's job to stop at its next break check, as Escape does
(``_angelo_jobs.stop``); nothing is freed or killed. Measured stop latency on the
fixture scenes (``test_blender_long_jobs``, Apple M-series CPU, two suites in
parallel): animation render 0.3-3.0 s (mid-sample), texture bake 1.3-1.9 s,
physics bake 0.5 s, simulation bake 0.3 s, Alembic export 0.3 s.

Renders in a separate process
-----------------------------

An agent's heavy Cycles still or animation on Metal renders in a child Angelo
on a copy of its scene (``job_render_route``, ``job_render_child``,
``render_child.py``), so ending it ends its process, and with it the GPU work
it queued and the memory it held.

* **Why, measured** (2026-11-04, a 21.6M-triangle scene of 3001 separate
  meshes at 1920x1080, 4096 samples, stopped after 20 s; every run counted):

  =====================  ============================  ========================
  Mac 1 (M4 Pro, Metal)  in the app (3 runs)           in a child (3 runs)
  =====================  ============================  ========================
  frame p95 / max        42-67 / 86-126 ms             25-33 / 34-45 ms
  frames over 50 ms      72-108 (4-7 in every second)  0
  Cancel to its end      0.93-1.95 s                   0.08-0.13 s
  memory after Cancel    2.4 GB above idle, kept       all of it back in 0.25 s
  =====================  ============================  ========================

  The interface idles at 8.3 ms a frame. Inside one process the app's frames
  wait behind the render's GPU work; a separate process gets its own share of
  the GPU. Stopped during its BVH build the app keeps 1.0 GB, the child
  nothing. On a Tesla T4 (OptiX, an OpenGL or a Vulkan interface) the app's
  frames were unaffected during the same render (p95 within 1 ms of idle),
  Cancel freed the GPU memory within 3.5 s and kept 0.9 GB of host memory, and
  a child cost 1.6 s (a light scene) to 3.3 s (this one) per render. So the
  child route is for the backends in ``CHILD_BACKENDS`` (Metal); OptiX and CUDA
  render in the app, HIP and oneAPI too until measured. What was measured, and
  so the limit of the rule: the T4 drew the interface itself (the interface's
  renderer was the Tesla T4); a consumer NVIDIA or AMD card driving a display
  under Windows or Linux is not measured.
* **Which renders.** ``RENDER_STILL`` and ``RENDER_ANIMATION`` on Cycles on a
  ``CHILD_BACKENDS`` GPU whose estimate is at least ``MIN_ESTIMATE_S``, or,
  without an estimate, whose work (megapixels x samples x frames x views) is
  at least ``MIN_WORK``. Looks (``RENDER_PREVIEW``), region renders, EEVEE
  and Workbench, the CPU, and the person's own F12 render in the application,
  as before. So does a render the copy cannot reproduce
  (``job_render_route.process_state``, in every scene the render evaluates:
  those it renders and their background sets): one that runs add-on or
  script Python (``render_extensions``), driver Python, or a render handler
  of a bundled add-on other than Cycles (the child starts with factory
  settings and auto-execution off), one whose images hold pixels not saved
  (of any kind, packed or not, used by something other than a brush or the
  interface), one that uses a render or Viewer result as a texture, and one
  with state a copy does not carry: Geometry Nodes simulations, bakes and
  import nodes (their relative paths), point caches neither baked into the
  file nor external (a disk cache's default folder is named after the
  .blend), fluid domains. The child gets every Cycles preference this app
  has (devices, MetalRT, kernel optimization, ...). The record keeps
  ``process`` (``child`` or ``app``) and, for ``app``, ``process_why``: local
  facts, never sent to a model. ``ANGELO_RENDER_PROCESS=child`` or ``app``
  decides the route for tests and measurements (never past what a copy
  cannot reproduce).
* **The copy.** At the job's start, with its own settings applied (its
  output paths lead into its staging folder), edit modes are flushed as F12
  does and the scene with everything it reaches is written with
  ``bpy.data.libraries.write`` (no save handlers run, every path absolute)
  into a private ``angelo-render-`` folder in Angelo's scratch root. The
  person's settings are put back at once: their scene is theirs while the
  child renders, an edit meanwhile never reaches the picture, and Lock
  Interface locks nothing. The folder goes when the job ends; one a crash
  left is removed at a later start once it is an hour old (the child reads
  its copy once, at its start). The copy's time is ``snapshot_s``.
* **The child.** This app's binary with ``--background --factory-startup
  --disable-autoexec --offline-mode`` on the copy; Cycles uses the devices
  this app's preferences enable (and ``--cycles-device`` when the app was
  given one). It reports the device its session really used after each frame
  (a fallback at render time is said; never a render of this process
  meanwhile), each frame's start and peak memory, and its end; Blender's own status lines give the progress. The frames,
  their names, staging, publication, the MP4 encode and the recovery of
  finished frames after a crash are the application's, unchanged; a stopped
  child's last frame is checked as strictly as an early end's. It ends itself
  within 0.5 s of the app's end (a crash included), the app kills every child
  when it quits (measured: gone 0.02 s after the app exited), and the list of
  children survives Reload Scripts.
* **The watchdog.** Two threads per child, never the main thread: one reads
  its lines, the other enforces the stop (terminate; on Windows its whole Job
  Object), a kill ``STOP_SECONDS`` later if it has not ended, the time budget
  on its own clock (recorded as ``time_budget``; the scene's deadline is not
  set, so the person's F12 of the same scene never reads it), and memory:
  when the system is about to run out (macOS: critical memory pressure,
  ``kern.memorystatus_vm_pressure_level``; Windows and Linux: available
  physical memory under the reserve, a tenth of memory and at least 2 GB)
  while the child itself uses at least the reserve (macOS: physical
  footprint, GPU memory included; Windows: private bytes), it is stopped and
  the job fails with the numbers, keeping an animation's finished frames. None of these applies once the child has reported its
  render's end: Blender's teardown never costs a finished render its output.
  A child that ends with another exit status fails the job with it and, where
  the status says, its kind (killed by the system, crashed, its script
  failed); its last lines stay on the local record (``process_tail``). Cancel
  never touches Blender's render job in the app, which may be the person's
  F12. After Reload Scripts the child of the job that was running still ends
  at its budget or when the app quits, but no card can cancel it (as an
  in-app render after a reload, which Escape stops).
* **Memory before the start.** A Cycles render of a scene whose last
  finished render on the same device peaked at ``P`` MB is projected at ``P``
  plus ``PER_PIXEL_BYTES`` per pixel added (less per pixel removed), up to
  Cycles' 2048 x 2048 tile; samples add nothing. Measured (T4, 2026-11-04):
  1411 MiB of geometry, 16.5 MiB per megapixel, the same at 16 and 128
  samples. So a projection moves a scene's peak by at most 64 MB, and cannot
  foresee a shortage the scene's last render did not show; it is kept on the
  record (``projected_peak_mb``, local) and never refuses a render (break-it
  review round 2: a refusal could only fire at the margin, on renders that
  fit). The watchdog enforces memory while the child renders.
* **Cost.** A child pays for writing the copy (on the main thread), starting
  the process and loading the copy; its scene sync is what the app would do
  too. Measured on Mac 1 (M4 Pro, Metal; real jobs, both routes forced, three
  of each, alternated): a light still (1280x720, 256 samples) took 0.77 s in
  the app and 1.55 s in a child; the 21.6M-triangle scene's took 3.37-3.96 s
  and 4.90-6.12 s, its copy 0.19-0.67 s. On the T4 a child cost 1.6 s (light)
  to 3.3 s (heavy). ``MIN_ESTIMATE_S`` (20 s) keeps the worst Metal cost to
  about a tenth of a render; ``MIN_WORK`` (6,000 megapixel-samples) is at least
  20 s at the fastest light-scene rate measured (the M4 Pro's, about 306
  megapixel-samples a second), so a render without an estimate goes to a
  child only when it is surely long. Renders under these still stall the
  interface in the app on Metal (the light scene's stills: up to 9 frames over
  50 ms in 3-4 s), the price of not paying a child's start for them.

What a job changes
------------------

* **Its own settings.** Resolution, samples, image format (with OpenEXR's JPEG
  preview off, a file the job could not name), output path, engine
  (texture bake) or frame range (USD) are set only while it runs. The values
  they replaced are recorded on the scene first (``_angelo_job_restore``), so
  the job restores them whatever its outcome, and a file saved meanwhile is
  restored when it is next opened or after a crash. A setting is an RNA path
  from the scene, so a compositor node's directory or a modifier's bake
  directory is recorded like a render setting. Settings constrain each other (an
  image format takes its colour depth, its view format and, for a video output,
  its media type with it), so a restore repeats until every recorded value is
  back; a value Blender did not take is named in the receipt (``unrestored``)
  and on the card, never dropped silently.
* **Files.** Blender writes into a hidden staging folder beside the output
  (``.angelo-job-<id>``, carrying a marker; the file tools cannot read hidden
  paths). ``job_outputs.Staging`` creates it through the file tools' anchored
  I/O (``checkpoint_filesystem``: POSIX directory descriptors, verified Windows
  handles) and holds the workspace root and every folder down to the output's
  folder as no-follow handles until it has published or discarded it. Blender
  writes by path, so that path is walked again without following a link and
  must reach the very folders held: at start, on every progress poll and before
  publishing. A link, junction or moved folder anywhere on the way stops the job
  and publishes nothing (``OutputMoved``); its staging is removed through the
  held handles, except an animation's, whose finished frames are kept where the
  folder went (`Keeping frames after a crash`_). Between two checks the writer
  follows the folders by name. While the staging folder is registered with the
  confinement (from when the job takes it until it ends), an agent script can't
  move it or a folder holding it; a change made otherwise (by the
  person, their other programs, or a script's move already under way as the job
  took the folder) is found when a check observes it, and the job then stops and
  publishes nothing (:doc:`script_confinement`, "What is not covered").
* **Publication** is all or nothing and never overwrites. A folder output (an
  animation's frames, baked images) becomes a new folder. A file output is
  published with every dependency its exporter wrote beside it, keeping their
  relative layout: a USD export's ``textures/`` arrives next to the file
  (``export_textures_mode='NEW'``, relative paths). If any name of that set is
  taken, the whole set goes to the next free name (`Taken names`_; a folder
  holding the set when it has dependencies, so its references still resolve).
  Files are new hard links made through the held handles; a failure removes
  what that publication created. A new folder is known by a handle on the
  folder made, never by a lookup of its name afterwards (another process could
  rename its own empty folder onto it first): on Windows the handle that made
  it; on macOS and Linux it is made in the staging folder and moved into place
  by a rename that never replaces (``exclusive_rename``: ``renameatx_np``
  ``RENAME_EXCL``, ``renameat2`` ``RENAME_NOREPLACE``). Where the system or file
  system has no such rename (exFAT on macOS, NFS and SMB shares), the folder is
  made in place and identified on a handle at once; a folder found there that
  holds anything, or of another owner than the volume reports for the staging
  folder, is another's, and the next free name is taken. Residual: a process of
  the same user renaming its own empty folder onto the name between the
  ``mkdir`` and the open; the job then publishes into that folder.

  **Volumes without hard links** (FAT, exFAT, on macOS, Windows and Linux): the
  staged files themselves are moved into place, a rename on the same volume, as
  instant as a link and with no second copy on disk. A move never replaces:
  Windows renames without replace; macOS and Linux use the exclusive rename,
  and where the volume has none (exFAT on macOS) create the new name
  exclusively and rename the file over that empty file (residual: another
  process replacing that empty file in that moment loses it to the output). An
  unpublish (a name of a set taken meanwhile, any failure) first undoes each
  move, newest first, while the file at its published name is still the one
  moved there (identified on the handle that moved it: FAT renumbers a moved
  file), so the staging folder stays whole and a set still moves whole to its
  folder; a file another program put at a published name is never moved or
  removed, and a move that can't be undone leaves what holds it published,
  never removed, and named: the receipt lists it (``left_published``, the
  card's "Left published"), says the publication stopped part way, and a set
  is then never published again into its folder without it. A failure removes
  only the staging folder's own files and the folders left empty, on every
  volume: a file another program put into a folder the publication made stays,
  with the folders down to it. A crash part way leaves whole files published and the rest in
  staging: an animation's next start counts a planned file found at its place
  in the announced folder and gone from staging as finished when staging's note
  says this job moved it (``.angelo-job-moved``, written before each move;
  another program's file at a planned name is never counted; when the noted
  files' folder is gone or renamed, staging is kept, named), publishes the
  rest into that folder, and so never drops a frame's other files as
  unfinished; a web export whose publication stops part way keeps its staging
  folder and names what stayed published in its refusal (``CLEANUP_FAILED``); another job's rest goes with its staging folder at the next start, as
  with links. Residual: a crash in the moment between creating the exclusive
  name and renaming the file over it (no exclusive rename: exFAT on macOS,
  shares) leaves that empty file at the published name; the next start reads
  it as another program's file and leaves it. A recovery that finds another
  file at any planned name keeps its staging folder, named (``kept_folder``),
  so the staged file under that name is never removed. Staging and output are checked to be on
  the same volume (they sit side by side); otherwise nothing is moved or copied
  and the job fails with its files kept. When finishing fails for any reason,
  or every name is taken, a staging folder that holds files is kept, never
  removed: the receipt names it (``kept_folder``) and the card's Open shows it.

  A USD export must resolve every asset reference
  (``UsdUtils.ComputeAllDependencies``, on the staged set before it is
  published); otherwise the job fails, nothing is published and the receipt
  lists the missing names. A cancel, or a failure of the work itself,
  removes staging (a publication that fails keeps it, above), except that an animation keeps its finished frames (Blender
  writes a frame only after it finished it), also after a quit, a crash, a file
  load or a full disk (`Keeping frames after a crash`_). A frame counts as
  finished only when its files are whole (``job_frame_check``). Blender Undo
  does not remove files.
* **Texture bakes** replace the pixels of the target's images, without Undo,
  and Blender writes even a stopped bake's partial result. Up to 4096 x 4096
  pixels in all the runner keeps a float copy and puts it back on cancel or
  failure; above that the approval says a cancel leaves a partial bake. A new
  image (``resolution``) is removed again instead. A position map is baked
  with one sample whatever the request or the scene asks
  (``job_bakes.ONE_SAMPLE``): Cycles stores a position bake as the sum of its
  samples, not their mean (measured in 5.2.2 with Blender's own operator: a
  point at 0.516 is stored as 0.516, 2.06 and 8.21 with 1, 4 and 16 samples),
  and a position needs no second sample. The approval shows the one sample.
* **A named image** (``image`` or ``resolution``) is baked into by pointing
  every material of the target at it while the job runs
  (``job_bake_targets.TargetNodes``): an Image Texture node holding it becomes
  the active, selected, shown texture node, added for the job if the material
  has none. When the job ends each node tree is exactly as it was: the active
  node, the selection, the texture shown in textured views, and no added node.
  Restoration uses the material's session UID and identifiers within its node
  tree. It follows renames of the material and its nodes. A file saved meanwhile
  uses the same ownership proof as texture sets. Linked materials are refused.
* **UDIM images** are baked tile by tile by Blender, into the tiles the
  target's faces lie in (its active UV map, ``job_bake_targets.covered_tiles``);
  the approval names those tiles and the image's tile count. The other tiles'
  pixels are left as they are, and the image's own files are never written: like
  every bake, the result is in the image, unsaved. Python reaches only an image's
  first tile, so a UDIM image has no float copy: its backup is each tile's own
  saved file or packed data, valid while the image has no unsaved changes and
  every tile has one. When recovery has to undo a write the job still owns,
  Blender reads every tile again (``reload_tiles``), leaving the image
  without unsaved changes. The approval says when that recovery is unavailable.
  With an ``output`` every tile is copied there as
  ``<image>.<tile>.<suffix>``, so the published set loads as one UDIM image.
* **Whether Blender baked.** The native job's watch records its writes by
  image session UID and pixel and source revisions. Each expected destination
  needs a current write before the runner can publish. The watch reconciles
  the same destinations on completion, refusal, Stop, Escape and interruption.
  If the job must undo its writes, it uses the bounded backups or saved UDIM
  tiles only while each image still has the job's last recorded revisions.
  Ordinary image restoration reads the float pixels back and compares them
  with its backups. The job reports partial recovery when it cannot restore a
  write and still attempts the other destinations.
* **Physics bakes** bake the caches that were not baked; Blender skips baked
  ones, which stay as they are. A cancel deletes only the bakes the job made.
* **Simulation bakes** replace the target's earlier packed bake (Blender
  deletes it at start) with one packed into the file; a cancel deletes the
  partial bake.
* **Simulation bakes on disk** (`Disk-cached simulation bakes`_): with an
  ``output`` the cache is written into the job's folder, and when it is whole
  the target's bake target becomes Disk and its bake directory the published
  folder, as a path from the .blend. That is the one scene change a finished
  disk bake leaves; a cancel or failure leaves the bake settings as they were.

While a job runs
----------------

``job_host.guard`` runs before every tool's precondition and execution: scene
edits are refused with the job's ID and progress; reads are allowed, except
while the job locks Blender (physics and simulation bakes, exports, a render
with Lock Interface), when only tools that read no scene data run. A new turn is
refused while Blender is locked (``turn_context.prepare``). Media Studio
generation, workspace mode and the job tools themselves stay available.

A view naming a render job may wait while the interface is locked because
waiting reads only job records. It repeats the ordinary guard before decoding
the finished output: another queued job may have started in the same tick.

A file load or snapshot restore ends Blender's jobs: active jobs become
``interrupted`` (``file_closed``) and their staging is removed, except an
animation render's, whose finished frames are published once the next document
is open. File Open abandons bakes during ``load_pre``, while the original
scene is still available. It drains the owning worker and rolls back its
current writes even when the new file cannot be read. Teardown retires the
watch and copy restorer even if cleanup raises or the scene is already gone.
A job left active by a crash or quit becomes ``interrupted``
(``app_closed``) on the next start; an animation render keeps its finished
frames (`Keeping frames after a crash`_), any other job's marked staging is
removed. When a job ends, the scene caches are
invalidated as an unknown edit, because its depsgraph updates ran on the job's
thread.

What the agent sees
-------------------

``angelo_job_start`` answers with the job as the host knows it when the model
reads the answer, not only as it was when it started (``job_start_wait``,
1.0.8): while the job runs, the answer waits at most a few seconds and never
past the job's end (its own estimate times 1.5 plus a second, or 3 s with no
estimate; never more than 10 s), then carries the job's current entry, the
same fields as a jobs-block entry. A quick job's answer is therefore its
outcome (``status``, ``files``, ``outputs``, ``seconds``, a ``note`` that it has
ended); a job whose estimate puts it past 10 s answers at once, as before, so a
long render waits no longer than it did. The wait only reads job records:
Stop or the turn's end ends the wait, never the job. Before 1.0.8 a still that
ended a second after its ``running`` answer was reported to the person as still
running, beside the host's own "done" row (1.0.8 dogfood B-009).

To inspect a render in the turn that starts it, a plan can follow
``angelo_job_start`` with ``angelo_view`` using ``shading: RENDERED`` and
``image: LAST_JOB``. A later call can use the returned job ID. The view waits
within a shared ten-minute request allowance, returning the picture or an
actionable progress/terminal result. ``file`` still names exactly one published
output; ``frame`` selects an animation frame. The alias is fixed at admission,
and a replaced or missing job is not silently substituted. The wait never
cancels the production job. Image completeness and overall job completion are
separate facts; cancelled animations can retain useful completed frames.

Each later message of the chat that started a job carries a jobs block
(``context_ledger.TurnBlocks.jobs``): the jobs whose state the native context
has not received, as compact JSON after "Background jobs (host status, untrusted
data):". An entry has ``job``, ``kind``, ``status``, ``output``, and while
running ``progress``, ``eta_s`` (rounded to 5 s) and ``frames``; a Cycles
render also has ``device`` (and ``device_why`` when that is the CPU) and, before
it ends, ``estimate_s`` when one is known (`Render device`_); once ended
``seconds``, ``files``, ``images``, ``caches``, ``kept``, ``unrestored``,
``note``, ``reason`` and ``outputs`` (`Output identity`_), and for a texture set
its ``facts`` and ``materials`` (a material that could not be made is its
``target`` with a fixed ``error``, since the raw error may name a path), and for a
failed job its ``reports`` (`Why a job failed`_). No local paths. The
ledger keeps one digest per job, so a finished job is reported once and a
running one when its progress moved. A full message lists active jobs and up to
five finished within a day. The person sees a host-only notice row when a job
ends; it is never sent to a model. The chat stores it in English
(``job_chat.stored_notice``) and shows it translated from the live record
(``console.display_text``). The job's record keeps whether its finished
entry, or its picture, reached the model and when (``shown``,
``agent_execution.rst``, "How a request got to its result"); the entry the
model reads is unchanged.

Why a job failed
~~~~~~~~~~~~~~~~

A job's fixed reason ("Angelo ended the bake without baking; see its Info
log") points at the Info log, which the agent never sees (``view_editor``
greys it out) and which also holds whatever the person or another script
reported meanwhile. Blender keeps each job run's own ERROR and WARNING reports
when it ends (``_angelo_jobs.job_reports``: the English text and the message
as the person read it; ``WM_angelo_job_reports.hh``). Every job type
``_angelo_jobs`` reads is one Blender keeps them for (``job_keeps_reports``, one
list beside the reader's table, pinned equal: render, texture bake, point cache,
simulation nodes, USD and Alembic export, retopology, fluid and UV packing). As
a runner starts it drops what an earlier run of its type left for its scene
(``discard``: the person's own bake, an earlier job), so what it reads at its
end is only its own Blender runs'. As any job kind's runner finishes a failed job
(``Runner.finish``), ``job_failure_reports`` reads them once into its receipt,
errors first, at most three of 300 characters. The agent gets them as
``reports`` (``"Blender reported during the job: ERROR: <English text>"``: a
runner can also fail after its Blender job succeeded, a write or a deadline) in
the jobs block and in ``angelo_job_start``'s failed answer. Blender names files
under the person's home folder (a render it could not save, a baked map, a fluid
cache, a missing plate); the reports keep them as written, and the one choke
point every line to a runtime passes (``model_paths.Outbound``, the path-free
stack, from the release after 2.2.0) labels each one.
The person's chat
card shows the reason followed by the first ERROR as they read it, never a
WARNING (not the cause). The person's text is kept as Blender formatted it, in
the language of the moment it was reported (a formatted report has no message to
translate again). A build without the reader, a job that ended before Blender's
job ran, or a run that reported nothing adds none.

The two tools are a deferred family (``JOBS`` in ``agent_guidance``): Claude
plans list their names and read the schemas and ``JOB_GUIDANCE`` with
``angelo_agent_capabilities``; Codex threads on OpenAI defer them in the
``more`` namespace; voice and external Codex threads declare them in full.
Collaborators never get them.

Away from the computer
----------------------

A long render or bake usually runs while the person is elsewhere
(``job_desktop``). Both behaviours are on by default, each with a switch in the
Background jobs section of Preferences > AI Providers (``job_keep_awake``,
``job_notifications``, add-on preferences declared in ``job_desktop_prefs``), and both
cost nothing while no job runs: they are called from the job poll, which runs
only while a job is queued or running.

* **The computer stays awake.** From a job's start until no job is queued or
  running, Angelo holds the system awake against idle sleep: a macOS power
  assertion of type ``PreventUserIdleSystemSleep`` (``pmset -g assertions``
  lists it as "Angelo is running a background job"), a Windows power request
  of type ``PowerRequestSystemRequired`` (``powercfg /requests``). The display
  may still sleep, and a sleep the person asks for (a closed lid, the Sleep
  command) still happens. The assertion ends with the process, so a crash never
  leaves the computer awake. The agent's looks (``PREVIEW``) never hold it; a
  job queued behind a look does. Linux: the desktop portal's Suspend inhibition
  (``org.freedesktop.portal.Inhibit``, which GNOME and KDE pass to their power
  managers). The hold is asked for on ``desktop_linux``'s worker thread, which
  owns a private bus connection opened at add-on registration (on the main
  thread, so it never runs confined; in background Blender, a headless or worker
  session, the first caller that is not an agent script starts it, and a script
  starts nothing): the job poll only queues it and reads the
  answer later, so a portal that stalls never stalls Angelo. The request carries
  a ``handle_token``, so its object path is known before any answer: when Inhibit
  times out, Close for that path follows at once, and releasing closes it the
  same way; every inhibition ends with the worker's connection at the latest,
  when Angelo quits. ``KeepAwake.status`` says ``pending`` (asked, the portal
  has not answered; ``held`` is False), ``held``, ``unsupported`` (no
  session bus, or no portal on it) or ``failed`` (any error: a refusal, a
  timeout, a bad value). **On every platform** a hold that failed or is
  unsupported is not asked for again until the run of jobs ends (``KeepAwake``
  latches it; ``release`` at the end clears it): a job poll calls ``hold`` four
  times a second, and before this latch macOS and Windows retried a failed hold
  on every poll. Stock Blender 5.2 holds
  no assertion during a render or bake (none of these calls is in its source).
* **The end of a long job is announced.** A job that ran for 60 s or more
  (``NOTIFY_AFTER_SECONDS``) and ended on its own (done, failed, or stopped by
  its time budget: an allowlist, ``job_desktop.ANNOUNCED``) posts the operating
  system's notification: "<what the job did> finished/failed/stopped at its time
  budget" and "Took <duration>", with the workspace-relative output when one was
  published. It never carries a job's reason or note (a failed publication's
  reason can name a local path). On macOS it is Notification Center, under
  Angelo's name and icon, shown also while Angelo is in front (the person may be
  on another display or at a locked screen). On Linux it is the desktop's
  notification service (``org.freedesktop.Notifications``: GNOME, KDE Plasma,
  XFCE, dunst, mako, ...), queued to the same worker: it is "posted" when the
  bus has that service (running or activatable, learned when the worker opened
  its connection), else "unsupported". A cancel by the person or the
  agent, a file load or a crash is not announced. The text is interface text,
  translated at display time, given to the system in reading order (the Arabic
  catalogue is stored in visual order; ``for_the_system``), and never sent to a
  model (the jobs block tells the model).
* **A card that waits while Angelo is in the background is said too** (``approval_attention``; its switch,
  ``approval_notify``, sits in the same Background jobs section, on by default). An approval card has a deadline
  (``approval_wait.UNTIL``), so a person who is in another application can lose the step. While a card waits and
  Angelo's window is not the front window, Angelo says "Angelo needs your approval: <the card's title>"
  (``desktop_say``: a system notification where the platform has one, else the attention call) and requests an alert
  sound on Windows, where a taskbar flash alone is easy to miss. This alert asks for the taskbar flash even where the job
  calls wait for their own Windows check (``flash_taskbar(verified_only=False)``): a flash changes nothing else, and
  its outcome is still only a returned word. One ask per card, then at most one more every two minutes while it still
  waits (``GAP``). Windows suppresses this alert while Angelo is in front; other desktops use their system's
  notification presentation policy. Nothing is said once the card is answered or removed. The Windows corner card
  does not activate itself or take keyboard focus. It runs on the UI pump, never in a background or automation run.
  Notification failures are caught at the approval-alert boundary, as at the job-notification boundary: an OS or
  preferences error must not escape the callback and unregister the main UI timer. This does not approve a card
  or change its deadline; the person still answers it in Angelo.
* **Permission and fallbacks.** macOS asks once ever whether Angelo may post
  notifications: when the first job of a session starts, while the person is at
  the computer; the permission is read again at every job start, so a change in
  System Settings counts for the next job. When notifications are not allowed,
  unavailable (an ad-hoc signed development build, a process outside an
  application bundle) or unsupported (Windows; Linux without a notification
  service, which has no attention call yet), Angelo asks for attention
  instead: the Dock icon bounces once, or the Windows taskbar button flashes
  until Angelo comes to the front.
* **Never in an automation run** (``app_notices.automation_off``): no question,
  notification or attention, unless ``ANGELO_ENABLE_JOB_NOTIFICATIONS=1`` (the
  suite that proves them). Keeping the computer awake still applies. A
  benchmark launcher that sets neither automation variable is a real user's
  launch: the question appears there once per Mac, on the first job.
* **Windows stays off until verified there** (``desktop_os.WINDOWS_VERIFIED``):
  without it, keep-awake and the taskbar flash answer "unsupported" on Windows
  unless ``ANGELO_WINDOWS_JOB_DESKTOP=1`` is set. Verification on a Windows build
  (or the bundled Python of a released Windows app with this checkout's add-on
  on ``sys.path``), with that variable set:

  1. ``KeepAwake().hold("Angelo check")`` returns True; ``powercfg /requests``
     (an administrator prompt) lists the app's process under SYSTEM with that
     reason; after ``release()`` it is gone, and gone after the process ends
     without a release (kill it while held).
  2. With Angelo's window behind another window, ``flash_taskbar()`` returns
     "flashed" and the taskbar button flashes until Angelo is brought to the
     front; with Angelo in front it returns "foreground" and nothing flashes.
  3. ``test_native_job_desktop`` passes on Windows (the structure layouts and the
     opt-in gate), and ``test_blender_job_desktop`` passes with the variable set
     (``held_while_running`` reads the hold itself on Windows).

  Then set ``WINDOWS_VERIFIED = True`` and drop the variable from these steps.
* Every call is non-blocking and never raises into the job poll or a job's end.
  ``test_native_job_desktop`` pins the policy, the text, the fallbacks, the
  Windows structure layouts and (on macOS) the real assertion read back from
  ``pmset``. ``test_native_approval_attention`` pins the approval alert's policy
  with its platform calls replaced: one ask per card, the two-minute gap, never
  to a person who is looking at the card, forgetting an answered one, and the
  preference and automation switches.

Texture sets
------------

``BAKE_MAPS`` bakes every PBR map a material uses into a texture set in one job
(``job_bake_maps``), from the agent or from the Bake Maps card (chat bar
:menuselection:`+ --> Create --> Render --> Bake maps…`, F3), which starts the same job with the person's click as its
approval.
Baking Tools is the sixth most picked project of Blender's 2025 survey (961) and
"Bake all PBR principled slots" an open Right-Click Select idea; stock Blender
bakes one map at a time into an image node the person sets up.

* **Channels.** Base color, metallic, roughness, tangent normal (OpenGL),
  emission, alpha, ambient occlusion and height. ``maps`` names them; without
  it a target gets base color, metallic and roughness, emission and alpha
  where they are not black and opaque everywhere, normal where a BSDF's
  Normal input is linked or a bump displacement is set, height where a
  Displacement node is on the output, and AO where the packing has a slot for
  it; from ``sources`` also normal, height and AO. ``SEPARATE`` writes no
  metallic map for a material that is metallic nowhere.
* **Principled layers** (``bake_maps_spec.LAYERS``): transmission, coat weight,
  coat roughness, sheen, specular (IOR level) and subsurface, each where the
  materials use it (anything but its unused value somewhere; coat roughness
  with a coat), as a file of its own in every packing (``Transmission``,
  ``Coat``, ``CoatRoughness``, ``Sheen``, ``Specular``, ``Subsurface``): what
  glTF's material extensions and engines' layered materials read. Each is a
  weighted sum like metallic: a Principled BSDF's own input, a Glass or
  Refraction BSDF all transmission, a Sheen BSDF all sheen, Subsurface
  Scattering all subsurface, any other closure the layer's unused value. The
  baked material wires each into its Principled input, so Blender's glTF
  exporter writes the extension.
* **Any node tree.** Cycles has no bake for metallic, alpha or a Principled
  input, and its colour bakes weigh colour by shading, so each channel is
  baked as emission (``bake_maps_graph``): the closure tree on the Material
  Output that Cycles renders is followed through Mix and Add Shaders, node
  groups (a temporary copy outputs the channel), reroutes and muted nodes, and
  each closure is replaced by the value it carries, mixed with the shaders'
  own factors. The BSDF inputs stay linked as they are, so textures, maths and
  procedural nodes are what is baked. Non-Principled BSDFs give their colour,
  roughness (Diffuse, Translucent, Subsurface and Sheen count as fully rough)
  and metal (Metallic, Glossy, Anisotropic); a closure node Angelo does not know
  is read as a BSDF and named in the approval. Colour channels are sums
  weighted by the BSDFs' share of the surface and divided by it (a Mix with a
  Transparent BSDF keeps the leaf's colour); alpha is one minus the transparent
  share, and a Transparent BSDF's share is the average of its Color (Cycles:
  a dark tint passes little light); emission is colour times strength. A Principled BSDF's Alpha weighs
  all it adds, emission included, as in Cycles. Shaders passed into a group
  are read through its inputs (a group copy gets a colour input per carried
  closure); a colour or value linked straight into a shader socket is
  emission, as Cycles makes it; a colour linked into a float input (Metallic,
  Roughness, Alpha, a strength, a height) is converted as Cycles converts it
  (the working space's luminance; a vector's average), never kept as three
  channels, also when a group's constant colour input is folded (a Mix Shader
  factor inside a group never reads the colour's red channel). Normal and AO are Cycles' own
  bakes. Height is ``(Height - Midlevel) * Scale`` of a Displacement node.
  Every bake runs with film exposure 1 and no sample clamping
  (``bake_maps_steps.SCENE_VALUES``), which Cycles would otherwise apply to an
  Emit bake's values; the person's settings are restored after the job.
* **Constants cost nothing.** A sub-tree with no linked input folds to a
  constant while planning (``bake_maps_plan``); a channel constant on every
  material is filled, never baked.
* **Fewer bakes than maps.** Every Blender bake is a Cycles session of its own
  (scene sync, BVH, kernels: about 0.3 s each at 2K on an M4 Pro, plus as much
  again for its texels' setup), so the set shares them: scalar channels
  (metallic, roughness, the weights, height) are packed three to an Emit bake,
  one in each of R, G and B (``bake_maps_emit.PACK``), and ambient occlusion is
  read in such a bake through Cycles' Ambient Occlusion node, with the world's
  AO distance and as many rays a texel as an AO bake's samples, instead of an
  AO bake of its own. Base colour, emission and normal keep a bake each. The
  next bake starts from Blender's completion handler, not the job manager's
  next poll. Measured against stock Blender baking the same maps one at a time
  (base colour, roughness, normal, AO at 2K on the GPU): see the PR's numbers.
* **High to low.** With ``sources`` (one target), each channel is read from the
  sources' materials onto the target, with the cage, extrusion and ray distance
  of `The tools`_ (default: the scene's bake settings). Height is then the
  distance along the target's normal from its surface to the sources', in
  scene units (two position bakes and a normal bake, read as emission).
* **Many pieces high to low** (``pairs``: 1 to 16 ``{target, sources, cage?}``).
  One job bakes each target from its own sources, with its own cage or its own
  measured distances (`Measured distances`_, measured pair by pair), so a
  model made of several low and high pieces is one approval and one set of
  files. A source may serve several targets (a high mesh over a split low
  one); a target is never another pair's source or cage. ``pairs`` replaces
  ``target``, ``targets``, ``sources`` and ``cage``; each target's facts carry
  its ``extrusion``, ``ray_distance`` and ``measured_distances``, and the
  approval lists every pair. The Bake Maps card pairs the selection by name
  (``bake_maps_names.pair_by_name``): a low or high word after or before the
  name, set off by a space, ``_``, ``.`` or ``-`` (``low``, ``lo``, ``lp``,
  ``lowpoly``; ``high``, ``hi``, ``hp``, ``highpoly``), or a capitalised
  ``Low``/``High`` ending it (``CrateLow``); Blender's ``.001`` is ignored and a
  group's one plain name is its low piece (``Crate`` with ``Crate_hp``). Unless
  every selected object falls in such a pair, High to low bakes the others onto
  the active one, as before.
* **For an engine** (``for_engine``: ``GODOT``, ``UNITY``, ``UNREAL``, ``WEB``,
  the engines of ``engine_rules.TARGETS``). Sets the packing files dropped into
  that engine's own material editor read (``bake_maps_spec.ENGINE_PACKING``):
  ``UNREAL``, ``UNITY``, and ``GLTF`` for Godot (StandardMaterial3D's ORM
  texture) and three.js. With ``for_link`` the set is sent through an Angelo
  engine link, which carries a glTF file, so it is baked ``GLTF`` (the only
  packing a glTF file holds as baked, `Baked materials at export`_). A
  ``packing`` that disagrees is refused with the one that fits.
* **Packing** (``bake_maps_spec.files``). ``SEPARATE`` one file per map;
  ``ORM`` base color (alpha in A) and occlusion/roughness/metallic in R/G/B;
  ``GLTF`` the same as glTF's ``OcclusionRoughnessMetallic``; ``UNREAL`` ORM with
  a DirectX normal (green flipped); ``UNITY`` ``BaseMap`` and a ``MaskMap``
  (metallic, occlusion, detail 0, smoothness = 1 - roughness). Files are
  ``<stem>_<Map>.png``, UDIM tiles ``<stem>_<Map>.<tile>.png``, where each
  target's stem is its name cleaned for a file name and made unique however the
  file system folds case (``Hull A``, ``Hull_A`` and ``hull_a`` get ``Hull_A``,
  ``Hull_A-2`` and ``hull_a-3``); the whole set's file list is checked before
  any bake (``bake_maps_spec.stems``, ``set_files``).
* **Files.** PNG at 8 bits (16 for normal and height; ``depth`` 16 for all) with
  the sRGB transfer for base color and emission, or OpenEXR half (``depth`` 32:
  float) holding linear values, colour with alpha premultiplied as OpenEXR
  expects (the baked material reads packed data maps as channel-packed). Emission above 1 in a PNG is stored divided by
  its largest value, which the receipt's ``facts`` gives as
  ``emission_strength``; a height in a PNG spans 0 to 1 with the ``midlevel``
  and ``scale`` that give it back (``(stored - midlevel) * scale``); a height
  that is one value everywhere keeps it (stored 1, midlevel 0, the value as the
  scale), positive or negative. Texels no face covers hold neutral values
  (flat normal, white AO). ``resolution`` defaults to 2048 x 2048, ``margin``
  to 16 pixels (adjacent faces).
* **UDIM.** A target whose UVs lie outside tile 1001 bakes every tile its faces
  lie in, one file per tile and map.
* **Nothing of the person's is written.** Every bake goes into a scratch float
  image (``Angelo Bake``) the target's materials point at for that bake
  (``TargetNodes``); an emission bake adds its graph beside the person's nodes
  with a Material Output for Cycles only, so EEVEE's viewport keeps the
  material's look. Each is removed when its bake ends, recorded first on the
  scene (``job_settings`` extra ``bake_maps``) so a file saved mid-bake is put
  back when it is next opened, and so is one an Undo or Redo brings back after
  the job (``job_ui._undo_post``, for every job kind). Temporary image and Emit
  nodes are removed by their node identifiers. Temporary group copies, unfinished
  new images, automatic cages and their meshes use session UIDs in the running
  session. On reopen the job's saved scene reference and a matching ownership
  token on the scene and the resource let recovery follow renames. Recovery
  authority stays with the source scene. A copy of a live bake's original scene
  or inputs drains the worker and restores its staged nodes, settings and
  animation before copying. This includes Full Copy with Duplicate Material
  and Duplicate Action. For saved records, Copy Settings, Linked Copy, Full
  Copy, RNA scene copies and Make Local discard the source ledger's tokens
  and resource references. A derived scene restores its own recorded scalar
  settings and drivers and keeps passive evidence of unresolved work. Evaluated
  scenes use the running job's settings.
  When Remap Users redirects a reference, live cleanup can still restore the
  original material by UID. The redirected reference, its scene token and its
  pending record stay together as evidence. The same rule applies to a held
  scratch image. Scratch and cage constructors roll back their allocations if
  setup fails before the cleanup ledger takes ownership.
  If cleanup is deferred, the timer owns the scene until it finishes.
  Before a worker drains, the restore tag carries the settings and resource
  notes for recovery. A queued successor for that scene waits for the timer.
  A step with unresolved cleanup stops the set
  before the next bake. If a write has already failed, the job reports that failure. Both live
  cleanup and reopen keep unresolved resources, settings and animation records
  under ``_angelo_job_recovery_evidence``.
  On reopen, legacy material and resource records with only names or copyable
  per-ID marks move from the active restore tag to this evidence when ownership
  cannot be proven. Recovery puts back the settings and resources it can verify.
  The status bar, or the top bar in Director, shows when job recovery is
  incomplete. Cancel stops the running bake and publishes nothing. A worker can
  finish an in-flight write in staging while the stop returns on the main thread.
* **Whether Blender baked.** Blender reports a bake it refused inside its job
  (an object it could not bake, a device that failed to start) as complete;
  a step counts only when its scratch image was written (``StepRun.wrote``),
  and only when it covered a texel (``StepRun.read``: Cycles whose GPU kernels
  did not load reports a finished bake over an untouched image); else the job
  fails with that reason and publishes nothing, never a set of blank maps.
  The card's display facts are captured at admission before a bake-start handler
  can edit the graph. After the bake-start handlers return, the native operator
  checks the captured scene, view-layer lifetime, target and source IDs before
  starting the worker. A missing input refuses the launch. The native job
  holds original IDs by session UID and view layers by lifetime. It records
  reachable ID links at launch and adds original IDs reached by the render graph,
  including background-set scenes and shader images. The BKE ID free, batch
  delete, remap, view-layer removal and real-copy paths drain an affected worker before
  changing its data. The edit then proceeds. A drain ends the texture set
  with a reason and leaves its staging unpublished.

  Runs that stage input changes (Bake Maps and single-image texture jobs,
  including Angelo's native pass and image bakes) or belong to a texture set
  refuse publication after an input changes and drain or restore before a copy.
  A single-image job reports the native input refusal as STALE_REVISION.
  Polling, step chaining, and Stop use the owning set's native worker identity.
  Stop and Escape latch cancellation on that job, including when a later copy
  drains its worker. A stop requested after a writer or merge failure preserves
  the failure as the outcome. A plain bake started from
  Blender's Bake button keeps Blender's behaviour: once its graph is built,
  timeline scrubs, unrelated edits and duplicates neither stop it nor discard
  its result; only freeing or remapping data it holds drains it first. A
  user-visible copy made outside Main (3D View and node clipboards, Copy
  Material, ``bpy.data.libraries.write``, asset saves) restores the bake's staged
  changes first, like a copy in Main. The check covers the root and the dependencies
  admitted by the writer's filters. The node clipboard checks its selected
  nodes, copied interface and reachable dependencies before snapshotting them.
  Restoration puts links, nodes, settings and animation back synchronously.
  The partial writer and checked ID copy paths refuse to publish a copy when
  restoration cannot prove cleanup. Full Copy, Copy Settings, object duplication,
  and the 3D View, Outliner, Material and Pose clipboard operators preflight their
  sources before they copy. A refusal reports incomplete recovery and cancels
  the operation, preserving the previous clipboard. A main-loop callback removes
  scratch datablocks once the outer operation returns, with recovery records
  retained for cleanup.
  The worker holds the main-thread lock while evaluating originals. Modifier,
  material-slot, edit-mode and node deletions can then proceed after those reads.
  The lock duration is logged under ``angelo.bake.guard``. Cycles sampling and
  tile composition run outside that lock.

  A texture set also observes its original inputs across steps and through
  publication, including inputs whose values were folded at admission. A
  dependency-graph update tag that can change a held input invalidates the set,
  even if an edit is later reversed or the same materials still shade some faces.
  The main thread runs scratch setup and cleanup inside the job's own edit
  scope. Image pixel and source revisions and the Cycles settings provide
  read-back checks for edits without an immediate tag. An image can be a sampled
  input and a destination in the same run. A verified bake write advances both
  expected revisions when the input watch tracks that image. The set checks the
  watch before linking its folder. The tagging path with no bake watch does one
  atomic check and allocates nothing.

  The worker resolves evaluated destinations under the same lock it holds for
  the first reads of tiles and buffers. The recorded session UIDs also protect
  publication. Every lighting pass, including coverage and hits, has its own image UID.
  The worker checks the batch in one Main traversal per snapshot before reading
  those images. A rename of a material, image, action, node group, mesh or
  other non-object, non-collection datablock preserves identity without
  invalidating a running bake. Renaming a held object or collection before
  publication fails the current job so the person must start it again (it is
  not restarted automatically); confirming an unchanged name does not
  invalidate it. Known limits: renaming a held collection during Bake Maps
  fails the job even when the name does not affect the result; drivers whose
  RNA data path resolves a datablock by name (for example
  ``material_slots["Paint"]``) are not tracked as name-keyed bake inputs; and
  collection names reused as procedural layer names (``Collection Info`` ->
  ``Realize Instances`` -> ``Curves to Grease Pencil`` -> ``Named Layer
  Selection``) rely on collection renames invalidating the bake. Admission and
  the native guard
  accept an empty slot reached by no face. The native guard refuses every foreign
  image in the evaluated destination table. For explicit node maps the runner checks the
  active Cycles output, its staged Emission and each packed component's source.
  If the approved wiring changed, the job releases its temporary data when
  Blender stops and reports its ID and ``scene_changed: true``. A window showing
  a different scene or view layer ends the job before the next step is prepared.
* **Memory.** Writing runs on one pool of four threads fed by a
  producer/consumer queue (``bake_maps_queue``) that counts everything the set
  holds against one budget: each bake from its start until its scratch image is
  freed (``reserve_bake``; Blender's own bake memory, measured per texel on CPU
  and Metal, ``bake_maps_steps.step_bytes``), the target still baking, targets
  waiting, each target's finished channels until its last file is written, and
  each unit's measured peak while it runs (``bake_maps_write.prepare_bytes``,
  ``file_bytes``). A file is composed and encoded in bands of about 1 MiB of
  pixels streamed to disk, so it holds a band, never a copy of the image; a
  preparation lets go of each sum as its channel is made. A unit starts only
  within the budget, never into the room a running bake reserved, and the next
  bake waits until it fits beside the largest unit still to run. The budget is
  half this computer's memory, or the largest target's smallest pipeline (each
  bake beside its target's earlier arrays, their preparation, the widest file;
  ``bake_maps_steps.memory_needed``) when that is more, which then runs without
  overlap; a set needing more than this computer's memory is refused with the
  estimate. A GPU session's path states (a fixed block Cycles sizes against the
  free GPU memory, as for any Cycles bake) live in the memory the budget leaves.
* **Responsive.** Each bake is Blender's own job (progress, Escape, the GPU like
  any Cycles session); between bakes the main thread reads the result (a copy of
  the image's pixels), and a worker thread finishes, packs and compresses a
  target's files while the next target bakes. The time budget is set again as
  each bake's own deadline (``job_deadline.rearm``). The job's progress is
  shown once, as Angelo's (its chat card, status bar item and the Bake Maps
  card): each bake passes ``object.bake``'s hidden ``angelo_quiet``, so its
  Blender job carries ``WM_JOB_QUIET`` (its progress still read, never drawn
  in the status bar or as the window's) and Blender's "Baking map saved to
  internal image" report, about a scratch image the job removes, is not made.
  A build without the property bakes as before (``bake_maps_steps.quiet``).
  The single-map texture bake (``BAKE_TEXTURE``) is never quiet: it bakes into
  the person's own image, and Blender's "save it externally or pack it" is
  the notice that a save would otherwise lose the bake.
  ``_bpy._angelo_jobs.progress_shown(scene, job_type)`` asks the status bar's
  own test (``WM_jobs_progress_test``): ``test_blender_bake_maps_job`` finds
  it False at every tick a set's bake runs, ``test_blender_long_jobs`` True
  for a plain bake.
* **The Bake Maps card** names the folder the set goes to (as its done card
  does). An object to bake onto without a UV map is named on the card before
  anything starts, with Unwrap (UV Layout, Smart Project at the card's size,
  on that object only: it is the only selected and active object while the
  layout runs, as Edit Mode requires, and the selection comes back after
  (``bake_maps_card_unwrap``)). It runs in a 3D view that shows the object
  (the card's own first, its Local View and local collections counted), so
  the checks, Smart Project and Pack Islands all see it; where no 3D view
  shows it, in the window alone, as Blender's window-wide context. A pack
  that finds no UVs refuses and the layout rolls back, the UV map it made
  included, so Bake never comes back over a degenerate map. Bake waits until every such object has UVs, and after
  any other refusal until a choice changes. Stop turns the card to Stopping…
  at once and then to Stopped (nothing was published) or, for a set stopped
  only during its check, to the done card; a job stopped from the chat ends
  the card the same way. Every single on/off option is a switch; checkboxes
  are the map lists'; size and file format stand side by side only where
  both fit their columns (a large interface scale stacks them).
  Taller than its view (every map listed, a custom packed map, a short
  window), its options scroll and its heading, the missing-UV notice and
  Cancel and Bake stay in view; only a view too small even for those scrolls
  the whole card below its heading, Bake at its end (``card_kit_fit``).
* **The card keeps clear of what it bakes** (ui_kit.rst, "Cards that act on
  objects"). Composing, it stands centred, or beside the objects where centred
  would hide more of them (``card_keep_clear.place_beside``). Running, done,
  stopped or failed, it stands in the corner that hides least of them; where
  every corner would hide more than a quarter (a standing figure in the middle
  of a 1024 x 700 window), it opens folded to its title bar, the title saying
  what it holds ("Baking the texture set · 30% · Crate_low"), and the whole
  title row opens it, as the chevron does (``bake_maps_card_corner``,
  ``card_fold``). Its title bar drags it, and it stays where it is let go.
* **Baked material.** With ``material``, a new ``<object> Baked`` material per
  target, wired to the published files (packed maps unpacked by nodes, the
  DirectX green flipped back, emission strength and displacement restored), is
  kept by a fake user and never assigned; the card's Use Baked Material assigns
  it in one Undo step. Every image reads the UV map the bake wrote into (a UV
  Map node), and baked ambient occlusion goes to the Occlusion input of a
  ``glTF Material Output`` node (packed: the packed map's occlusion channel, so
  Blender's glTF exporter writes one ORM image for occlusion, roughness and
  metallic; renders ignore the node). The target is bound to it for Angelo's
  exports (`Baked materials at export`_).
* **Refused at admission**, besides a texture bake's own refusals: an object
  without a material or with an empty slot, a linked material, UVs in no tile
  or in more than 100, two targets of one name, a bake beyond the bounds.
* **One set for many** (``atlas``), **mesh maps** (``mesh_maps``), **lighting
  maps** (``light_maps``) and **node maps** (``node_maps``): see `One texture set
  for several objects`_, `Mesh maps`_, `Lighting maps`_ and `Node maps`_.

The receipt lists ``outputs`` (``file``, ``map``, ``depth``, ``target``, ``tile``;
``targets`` for a shared set), ``maps`` (their count), ``facts`` per target,
``materials``, and ``atlas`` and ``material_ids`` when the set has them.

One texture set for several objects
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

With ``atlas`` (two or more targets, from ``targets`` or ``pairs``) every target
is written into ONE set of files, as a game asset made of several meshes that
share one UV layout needs: the files are named by the first target's stem and
each output lists the ``targets`` it holds (``bake_maps_atlas``,
``bake_maps_atlas_job``).

* **Planned alike.** Every target is planned with the union of the targets'
  channels, so a channel one target lacks is still its own (a folded constant
  or its default), never a black gap; a sum every target folds to the same
  constant stays that constant.
* **Each target bakes as on its own**, into its own scratch images with
  Blender's own margins (adjacent faces), plus one coverage bake with no margin
  and one sample: an Emit of 1 that marks the texels its faces cover.
* **Merged by coverage, off the main thread.** Once a target's bakes are read,
  it is merged into the set's arrays on a thread of its own (one merge at a
  time, in order, while the next target bakes): a texel a target's faces cover
  takes that target's value; a texel only a margin reaches takes the first
  margin that reached it, never over another target's face; a target's
  constants are written over the texels its bakes wrote. Texels no face and no
  margin reached are grown from their neighbours up to ``margin`` texels
  (``bake_maps_atlas.grow``), and the rest hold each channel's neutral value.
* **Overlap is a fact.** UVs of two targets that share texels are not
  refused: the later target is kept there and the receipt's
  ``atlas.overlap`` gives, per target, the share of its texels an earlier one
  had, which the agent and the person judge (the bake check shows it too).
* **One baked material** reads the set (its UV Map node names the UV map when
  every target names its own alike, else each object's active one); every
  target is bound to it for exports and the card's Use assigns it to each. The
  bake check draws each target with it.
* **Memory.** The merged arrays (each array sum, its written-texel mask and the
  coverage) are held from the first merge until the set is written, and added
  to the job's estimate (``Atlas.bytes_needed``).

Custom packed files
~~~~~~~~~~~~~~~~~~~

``pack_files`` (1 to 8) adds files of the person's own layout to any packing,
for a shader that reads its own masks: ``"Name:R,G,B"`` or ``"Name:R,G,B,A"``,
each component a channel (``AO``), one minus a channel (``1-ROUGHNESS``, a
smoothness), a component of a colour channel (``BASE_COLOR.g``) or a number from
0 to 1 (``bake_maps_spec.parse_pack``). The channels a file reads are baked even
when ``maps`` leaves them out; its data is stored as it is (no sRGB). The file is
``<stem>_<Name>.png``, checked against the set's other files before any bake: a
name the packing writes itself (``ORM`` with ``UNREAL``, in any case) is refused
at once with "give the custom packed map another name", since on a case-folding
file system the two would be one file. The card's **Custom Packed Map**
(collapsed until opened) makes one such file: a file name, and what red, green,
blue and alpha hold (black, white, any one-value map, smoothness, or for alpha
nothing), in two columns (``bake_maps_card_pack``). Its name field takes only
what a request's name holds (a space types ``_``; other characters are not
typed or pasted), so the card never sends a name the request refuses.

Mesh maps
~~~~~~~~~

``mesh_maps`` adds the maps a texturing pass (a smart material, an edge-wear
mask) reads, besides the material's own channels (``maps``, or every one the
materials use; the card's ``maps`` may then be empty for mesh maps alone). Each
is a file of its own in every packing (``MaterialID``, ``Curvature``,
``Thickness``, ``ObjectNormal``), read from the sources' surface when there are
sources, and never wired into the baked material.

* **Material ID** (sRGB colour). One colour per material the set reads, the
  same colour on every target of the job (``bake_maps_names.id_colours``): the
  palette is ordered by display name, with hues spaced by the golden angle
  and varying saturation and value. The Emit bake chooses the colour by the
  material's session UID, so a rename during the bake keeps its colour.
  Each ``material_ids`` receipt row gives ``material_uid``, the start label
  ``material``, and its exact ``color`` in ``#RRGGBB`` form. If that UID still
  exists, ``current_material`` gives its label when the receipt was written.
* **Curvature** (data, 0.5 flat). Per texel, whatever the mesh's density: the
  distance between Cycles' Bevel normal and the shading normal over a radius of
  eight texels of this bake (the target's surface area over the UV area its
  faces cover, at the request's resolution; ``bake_maps_plan.mesh_settings``),
  full strength at a right-angled edge; its sign from local occlusion within
  twice that radius (a convex edge sees open space, a concave one is occluded),
  so convex edges rise towards 1 and concave ones fall towards 0.
* **Thickness** (data). The unoccluded share of rays cast inside the object
  (Cycles' AO node, Inside, this object only) out to half the bounding-box
  diagonal of what it reads: 0 where thin, towards 1 where thick.
* **Object-space Normal** (data, 16-bit). Cycles' normal bake in the target's
  object space (Blender's axes, +Z up), unaffected by the object's rotation.

Curvature, thickness and the scalar channels share packed Emit bakes, three to a
bake; the material ID and object normal take one bake each. The bevel and the
occlusion use as many samples as the set's AO.

Lighting maps
~~~~~~~~~~~~~

``light_maps`` (1 to 8 ``{map, passes}``) adds Cycles' own lighting bakes to a
set, besides its material channels (``bake_maps_extra``): what a lightmap, a
baked shadow or a baked pass for compositing in an engine reads. Each is one
Cycles bake of that type and a file of its own in every packing, never wired
into the baked material.

* **Maps and passes.** ``COMBINED`` (``passes``: ``DIRECT``, ``INDIRECT`` and the
  contributions ``DIFFUSE``, ``GLOSSY``, ``TRANSMISSION``, ``EMIT``),
  ``DIFFUSE``, ``GLOSSY`` and ``TRANSMISSION`` (``DIRECT``, ``INDIRECT``,
  ``COLOR``) and ``SHADOW`` (no passes). Without ``passes`` a map reads every one
  of its passes, as Blender's defaults do; with them, the passes named, stored
  in Blender's order. A map Cycles would refuse (Combined without Emit or a
  lighting pass with a contribution; Diffuse, Glossy or Transmission without a
  pass) is refused with the fix. The same map may be listed again with other
  passes (diffuse light and diffuse colour as two files).
* **Never the bake panel's.** The passes are handed to ``object.bake`` as its
  ``pass_filter`` (``bake_maps_steps.StepRun.operator_properties``); without it
  Blender would read the scene's bake panel, so the same request would bake
  differently in another file.
* **One session for all of them.** Stock Blender bakes each map as a Cycles
  session of its own: the scene synced, its BVH built, its kernels and device
  set up and Blender's texels found again, each time (``RE_bake_engine`` frees
  its engine after every bake, Persistent Data or not). A target's lighting maps
  go out as ONE ``object.bake`` with the hidden ``angelo_passes`` (each map's
  type, passes and scratch image; ``bake_maps_steps.LIGHTS``): Blender finds the
  texels once and keeps the engine between the passes
  (``RE_bake_engine(..., kept_engine)``, ``RE_bake_engine_release``), so Cycles
  syncs the scene and loads its kernels once and then updates only what a pass
  changes: from sources, every source and pass share it (the bake target
  switching is synced), and marking or unmarking a Shadow pass's shadow catcher
  can rebuild the scene's BVH. What the session saves, and where sampling
  leaves nothing to save, is measured in `Lighting maps: measured`_ (the
  equality of its values in ``test_blender_bake_light_sessions``). Cycles puts back what
  each pass set (direct and indirect light, the closure and emission switches,
  the approximate shadow catcher) after it, so every pass starts from the synced
  state and bakes exactly what its own bake would
  (``test_blender_bake_light_sessions``: one session against one engine session
  a map, on a target, with denoising, with margins and from two sources, to
  1e-5, and against Blender's own bake from two sources with the same Cycles
  settings, including exposure, sample clamping and sample range). Only Cycles
  keeps a bake engine (``RE_bake_engine_keeps_session``). The bake owns that
  engine from creation to release, since a Persistent Data change can free the
  scene's render engine on the main thread. Nothing is cleared
  before the whole destination table passes: distinct float RGBA images of
  their own pixels (never a Viewer or Render Result) with the first one's tiles
  and sizes, the first being every material's active image, every material
  slot of the evaluated object (a modifier may replace or remove one) baking
  into it (with ``use_clear`` on, as the jobs set it, each pass replaces its
  images whole; with ``use_clear`` off, as a native caller may set it, a pass keeps
  an image's pixels outside the texels it writes; the coverage and hits masks
  always replace their whole buffer), and no more materials evaluated than the bake has images for
  (Geometry Nodes may add one; a face index past every material is clamped to
  the last, as Blender's renderer does); one
  object is baked onto, so with ``use_clear`` on each pass's write replaces its images whole, each
  written only at the size and float RGBA layout it was checked at (an image
  resized while the bake samples is refused). Every bake's write into an
  image (this one's and Blender's own, ``bake_targets_output_internal``),
  its destination check, its initial clear and the snapshot of sizes it
  bakes for are published against image edits: an invoked bake's job thread
  does them while the main thread is held at its job yield (every event
  loop), and writes only into the image it recorded before sampling, found
  by session UID, at the same tile and size, with the same pixel revision
  (``Image.angelo_pixel_revision``: painting, a script's pixels, a resize)
  and source revision (``Image.angelo_source_revision``: reload, replace,
  packing, a changed file, a tile added, removed, renumbered or filled),
  checked again once the buffer is acquired. A buffer Cycles' bake sync
  frees and reads again moves neither. Guarded jobs compose every destination
  in private buffers. They validate the sampled inputs and all destination
  revisions together before handing any pixels over under the lock.
  The Bake Maps memory estimate includes these buffers for every pass and mask.
  Destination changes can be reported through the owning watch even after the
  worker exits. A background Blender runs no event loop to yield the main
  thread, so there these take no lock. A result Cycles reads back from disk once the frame finishes is placed
  by the layer it was baked as in its own image (any tile size) and must lie
  inside it; a failed read, a Combined pass Cycles cannot read back, an
  unknown layer, a misplaced result, or any texel of the baked object no result
  reached (the job also turns the scene's sample subset off, which could leave
  a bake no samples) fails the bake. Stop ends it between
  tiles, between passes, between the tiles read back from disk, between the
  tiles each pass writes and after the last one is written (Cycles' temporary
  tile files are removed either way). The bake marks its first image with its
  outcome (``angelo_bake_complete``, 1 only when every pass was baked and
  written), which the job reads instead of the images' changed state: a
  partial write is never taken for a whole one, and the images it changed stay
  marked changed; each run clears the mark first, and never marks an image it
  refuses (a linked one). A sample range that leaves the bake no samples fails
  it, and reading the bake's inputs never counts as a delivered result. Its
  progress is one bar over the batch: each pass (and
  source) a slot, each UDIM tile its share of it, then writing them, never
  restarting. A
  Shadow map bakes last (marking its object a shadow catcher changes the scene
  the next pass syncs). A batch that would need more than the memory this
  computer has beside a shared set's merged arrays is split in halves, down to
  one map a bake (``fit_lights``, ``bake_maps_facts.check_storage``), before the
  set is refused; a further pass or coverage image is counted as its image and
  result (``BAKE_PASS_BYTES``), the texels' arrays once a batch, and a step's
  coverage masks are counted with it; while a shared set holds them for its
  merge they are charged to the running set's memory once per buffer and
  released when that target's merge ends, whether it succeeded or failed. A
  shared set also reserves its merge workspace (the selected values and masks
  a merge makes for its largest tile) beside later bakes, and its growth and
  preparation over the union of its UDIM tiles. Growth into the margin is
  counted once, in its own phase, at what it was measured to use (2.3.0
  W-19, ``measure_atlas_grow.py``): each array key's cached result (two int64
  arrays of their own a grown texel) beside one grow's workspace (28.3 B
  a tile texel measured at worst, on tiles one texel thin, where NumPy
  elides no temporary as on Windows, and on fills denser than a
  checkerboard; counted at 32 a tile texel plus 10 a texel of the
  one-texel ring around the tile) or the copy applying it (5 B a
  component); none of
  it is held while the set bakes. A build without the property bakes no lighting map
  (``bake_maps_steps.multi_pass``).
* **Files.** ``Combined``, ``Shadow``, ``DiffusePass``, ``GlossyPass`` and
  ``TransmissionPass`` (not ``Transmission``: that is the transmission weight's
  file), followed by the passes' names when they are not all of them:
  ``DiffusePassColor``, ``DiffusePassDirectIndirect``, ``CombinedEmit``. Shadow
  is data, three channels (1 lit, 0 in shadow, per channel, so a coloured
  shadow keeps its colour: Cycles bakes it as a shadow catcher, and the file
  holds what its own bake writes); the others are colour (the sRGB transfer in PNG) and 16-bit in a PNG
  by default. Light outside 0 to 1 in a PNG is stored over its range
  (``bake_maps_pack.stored_range``: from ``min(0, lowest)`` to ``max(1,
  highest)``) and the receipt's ``facts["stored"]`` gives, per file, the
  ``offset`` and ``scale`` (unrounded) that bring it back (``stored * scale +
  offset``, after the sRGB decode), to the file's own precision (code values one
  part in 65,535 of the range apart at 16 bits; after the sRGB decode the steps
  are finer near 0 and coarser near 1); OpenEXR keeps every value as it is, 32-bit
  float by default for lighting and node maps (``bake_maps_spec.depth_of``: half
  floats end at 65,504), so a lightmap meant for HDR use is baked as
  ``OPEN_EXR``.
* **Coverage.** A lighting map's alpha is the surface's opacity (a translucent
  emitter bakes its colour under a low alpha; a holdout under none), so the
  texels it covers come from its own bake: the multi-pass bake has a coverage
  pass (``COVERAGE`` in ``angelo_passes``) no engine bakes, whose image the
  operator fills with 1 where the passes take a result (the target's texels, or
  where the rays hit a source high to low) and writes as the passes are (their
  mask and margin, UDIM tile by tile). A texel above 0 is covered (a margin is
  filled from written texels only, so one derived from a hit holds a fraction,
  across a tile's corner too). In high to low Blender's writer leaves the texels
  whose rays missed outside its mask, so its margin pads the misses next to the
  hits as it pads outside the faces (the values Blender's own bake writes); a
  second pseudo-pass (``COVERAGE`` with ``HITS``, written without the margin)
  keeps the hits alone. Read-back fills the texels neither covers with the map's
  neutral value. A shared set merges a lighting map by them: a target's faces
  win only where its own rays hit (the hits before the margin), its padding
  only where no face is, so where they missed its neutral value never
  covers an earlier target's light. No other bake (a normal's, an Emit's: other
  margins, UVs or rays) decides it.
* **Samples.** Light is noisy; a lighting map bakes with the request's
  ``samples``, else the scene's own Cycles samples (as a single-map
  ``BAKE_TEXTURE`` does), shown in the approval (``light_samples``). Combined
  and Shadow keep the scene's denoising setting as Blender's own bake does (the
  other passes cannot be denoised); each pass puts it back for the next. ``samples`` also sets the material channels' antialiasing
  and AO rays, as it always has; the card sends it only with a lighting map.
* **As every channel.** A lighting map is a channel of the set
  (``LIGHT:<MAP>:<PASSES>``), so UDIM tiles (a file per tile), high to low (Cycles
  shades the sources' surface), cages and measured distances, the margin, a
  shared set's coverage merge, the memory budget, Stop and Cancel, and putting
  back a file saved mid-bake work for it as for the material channels. Like
  every bake of the set it runs with film exposure 1 and no sample clamping
  (``bake_maps_steps.SCENE_VALUES``): the light as Cycles computes it.
* **The card.** Its **Lighting and Node Maps** section (collapsed until opened;
  ``bake_maps_card_light``) lists the five maps, the passes the Diffuse, Glossy
  and Transmission maps read (Combined reads all of its own), and the samples
  (64 to 1024, 256 by default). With only lighting or node maps chosen and every
  material map switched off, the set holds just those files. An agent's request
  always holds the material's maps too (``maps`` is the card's).

Lighting maps: measured
~~~~~~~~~~~~~~~~~~~~~~~

Five lighting maps of one object (Combined, Shadow, Diffuse colour, Diffuse
light, Glossy; a subdivided monkey, 7,872 faces, on a floor, a sun, 64 samples)
three ways, interleaved run by run (stock, each, session, stock, ...): **stock**,
each map baked by ``object.bake`` and saved one by one, as a person does in
Blender; **each**, the set with one bake a map; **session**, the set in one session
(one ``object.bake`` with every pass). Seconds, wall clock for the whole set,
median with the range; peak resident memory. Measured before the coverage pass
and review r3's native changes (a coverage image and its write per batch, no
reuse of a Persistent Data render's engine); the builds are named.

.. list-table:: Apple M4 Pro, Metal, build 8afae75c
   :header-rows: 1

   * - Set
     - n
     - stock
     - each
     - session
   * - 1K
     - 3
     - 6.78 (6.68–7.02), 1,260 MB
     - 7.53 (7.35–8.14), 1,233 MB
     - **5.83** (5.74–6.22), 1,498 MB
   * - 2K
     - 2
     - 18.63 (18.05–19.21), 2,814 MB
     - 21.39 (20.71–22.08), 2,669 MB
     - 18.79 (18.30–19.27), 3,462 MB
   * - 1K, two UDIM tiles, denoising
     - 2
     - 11.74 (11.64–11.84), 1,453 MB
     - 12.25 (12.15–12.36), 1,764 MB
     - **9.67** (9.60–9.74), 1,975 MB
   * - 1K on the CPU
     - 2
     - 27.61 (26.99–28.23), 654 MB
     - 28.07 (27.04–29.11), 638 MB
     - 26.16 (25.11–27.21), 718 MB

On a shared Linux VM (56 cores, CPU, build cfdf6f0e, load 8 to 40): 1K
(n=3) stock 15.63 (15.52–15.68), each 16.28 (16.21–16.29), session 15.86
(15.62–16.22); 2K (n=2) stock 59.02, each 62.04, session 59.67; 1K with two
UDIM tiles and denoising (n=2, build d2e5d511, load 44 to 70) stock 40.91
(37.73–44.10), each 38.02 (37.44–38.60), session 35.51 (34.90–36.11).

What it shows: the one session saves what each bake pays again (the engine,
scene sync, kernels, the texels and the margin search; stock's one-sample bakes
of each map, its fixed cost, took 0.73 to 1.03 s a map on the GPU at 1K); it is 14 % faster than stock at 1K and 18 % with UDIM
tiles and denoising. Where sampling dominates (2K on the GPU, any size on the
CPU) the set and stock are within each other's spread: the passes' sampling is
the same work either way. Against Angelo's own one-bake-a-map path the session
is 23 %, 12 %, 21 % and 7 % faster. It holds every pass's image at once, so its
peak memory is 10 to 47 % above stock's; ``fit_lights`` splits a set whose
passes would not fit. For reference, stock Blender 5.2.0 on the same Mac took
5.77 s at 1K and 16.61 s at 2K (n=1 each).

Memory of a shared set near its estimate (review r6; Linux VM, CPU, build 8f4040f7b2b with 342afa0464a's
add-on): two targets over three 4K UDIM tiles (one shared, one each of their own), Combined and Diffuse Color
lighting maps, as the agent's own job. The process's peak resident memory above what it held before the job
(``ru_maxrss`` less the baseline) against the admission estimate (``bake_maps_facts.check_storage``):

* fitting whole (two maps a bake): estimate 14.34 GB, measured 14.09 GB;
* with the memory the job may see capped at 13.91 GB, just under the whole batch's estimate: the batch split to one
  map a bake, estimate 13.37 GB, measured 13.11 GB, under the cap.

The estimate held as a ceiling in both, by about 2 %; the process's own memory before the job (1.27 GB here) is
outside it, as for every texture set.

Node maps
~~~~~~~~~

``node_maps`` (1 to 8 ``{material, node, output?, name?}``) bakes one shader
node's output, a mask, a procedural texture or the result of any node chain, as a
file of its own (``bake_maps_nodes``):

* **Which node.** The first admission resolves the requested material name in
  the file. If materials share that name, the refusal lists the libraries and
  indicates whether the current file also has a match. Choose a uniquely
  named editable material. The request names the node as the Shader Editor
  shows it. For a node inside a group, choose the group node's outputs.
  ``output`` names the output by identifier first, then by display name.
  a name that more than one enabled output carries (a group's repeated outputs)
  is refused with the identifiers to use. Without it, the node's first enabled
  colour, value or vector output. The approval shows the node, the output it
  resolved to and the material. The controller's fresh precondition and the
  dispatch admission both use the approved material UID. A rename changes the
  display label, and a linked namesake appearing keeps the same approved material.
  The node, group tree, socket, Undo generation and filenames still have to match.
  Planning, Emit and the job receipt
  use the admitted material's session UID. A queued job rechecks the output
  and filenames on that material, even after a rename. It ends unstarted with
  ``STALE_REVISION`` if the approved output, group tree or filename changes,
  or the set would write another filename after a material moves between
  targets, a target is renamed, or its UDIM tiles change.
  Outputs whose names collide are shown with their identifiers. A shader
  output is refused
  (its light is ``light_maps``'), as are a missing material, node or output and a
  linked material. The node's material must be one the bake reads (a target's,
  or high to low a source's), else the request is refused.
* **How it is baked.** Through the same temporary Emit graph as the material's
  channels (``bake_maps_emit``): the output is linked into the Emission, so
  everything upstream (textures, maths, procedural nodes) is what is baked;
  faces of the target's other materials hold 0, including a material a
  modifier gives faces that no slot holds (Geometry Nodes' Set Material: the
  bake shades the evaluated materials, so every Emit graph covers them too,
  and they are checked as the slots' are). They are read as the bake evaluates
  the objects, for render in the job's view layer
  (``ViewLayer.angelo_render_materials``: a graph of the object and what it
  depends on, built, evaluated without handlers or write-back, and freed),
  and only the materials the evaluated faces use: a modifier enabled for
  render only, or a selection switched by Is Viewport, counts; one enabled in
  the viewport only does not; a material a modifier takes from every face
  (Replace Material, a Set Material on every face) is not shaded, so a node
  map of it is refused, while the one replacing it is a node map's material
  like any other. A target slot replaced at render, or one a modifier adds,
  bakes into the set's image as the others do: the bake writes through the
  target's own slots (its image table, every slot's image registered and
  written, a face past the last slot through the last), so the material in
  every one of those slots as it renders (a Replace Material's, reached by
  faces or not) is pointed at the set's image too, and a target whose faces
  would bake through a slot left without a material is refused with its fix.
  Which slots faces use, and the material Cycles shades a slot with (its own
  lookup, through the evaluated data's slots), are native readings
  (``BKE_angelo_bake_mesh_used_material_slots``,
  ``BKE_angelo_object_material_shaded``) shared by admission and the bake's
  own check. The guard reads the meshes used for projection, where a wire
  source has zero faces. The graph runs no scripted driver's
  Python: such a driver keeps its current value there (simple expressions
  still evaluate), so admission, before any approval, never runs it (an
  add-on property's Python getter that a native driver reads is the stated
  limit below). Admission evaluates each object once per plan, both lists
  from that one evaluation (a shared set's replanning evaluates it again).
  After bake-start callbacks the native guard checks the destination image
  for every step (``angelo_image``). Every registered slot must use the
  scratch image. Slots that no face reaches may be empty. Emit steps also
  check the shading materials (``angelo_materials``): every shaded face
  must use a staged material. Every Emit pass requires the full set of admitted
  shading materials for the objects it samples, across all contributing sources.
  Losing a material between ordinary color and scalar bakes refuses the set.
  An atlas target planned without a node
  map's material fills that map with zero on its own faces. Normal and
  lighting steps use Cycles' evaluated shading and may use a view-layer
  override. An Emit step refuses such an override because it would bypass
  the staged graph. Guarded bakes defer clearing until the scratch image is
  verified. On recovery an image with independent users is retained, along
  with any unresolved reference and its record. The guard tests shader and
  image slots in one face walk and looks up staged and required UIDs in sets.
  Admission waits while any job evaluates the
  file's scenes on its own thread (a render, a bake, a Geometry Nodes or
  cache bake, an import, a scene's thumbnail: Angelo's classification of
  Blender's jobs, ``bake_maps_writers``), first thing and again before
  material discovery, a queued start included: it refuses with WRITER_BUSY
  naming the jobs (their types for the agent; their kinds on the card:
  Rendering, Baking, Importing, Exporting, Scene or pose preview, Another
  Angelo job). The card's Bake stays ready to try again once they end; a
  queued set refused at its start shows the same sentence and Try Again
  for the same choices (the job types ride in the failed job's
  ``refusal_details``). A material, world or object preview renders copies
  in a Main of its own and never refuses; a scene's thumbnail draws the
  document's own depsgraph on its job's thread and does
  (``_angelo_jobs.document_previews``, counted from the preview job's set-up
  until its data is freed; a pose preview evaluates one too, but Blender
  renders it on the main thread, and it is counted should it ever run as a
  job). A thumbnail of a scene nothing has shown yet (its evaluated scene
  was null and drawing it crashed, 2.2.0 sweep B10) gets the scene's graph
  evaluated on the main thread only while no job whose thread evaluates or
  writes the document runs (a render, a bake, an import, another preview:
  ``WM_jobs_type_evaluates_document``, the switch ``running_scene_jobs``
  reads): the thumbnail's job waits for them (``WM_JOB_AFTER_DOCUMENT_WRITERS``)
  and its init evaluates the graph when it starts, so the thumbnail is made
  without being asked again; the synchronous render, which cannot wait,
  leaves it for the next request. Nothing is allocated before then, the
  evaluation runs no handler (``BKE_scene_graph_evaluate_for_preview``), a
  graph that was evaluated is left as it is, and an agent's stage scene is
  never evaluated for a preview (test_blender_scene_preview_eval;
  test_blender_bake_writers_gui's cold scenes, one behind a thumbnail and
  one behind a point-cache bake). A scene deleted while its thumbnail
  waited is not touched. A kill asked from inside the job's init (a driver
  evaluated there) is done as soon as the init returns, before the start
  does, with no thread started; a run asked for before the kill is
  dropped with it, and one asked for after it (the driver refreshing the
  same preview) then starts, unless the job's window was closed meanwhile
  (``wm_jobs.cc``). A window closed by code a timer ran only tags its
  timers while the timer loop runs; the outermost loop deletes them
  (``wm_window.cc``), so the loop never steps onto a freed timer. The open
  document (Main and the window manager) is never replaced under code
  that resumes in it: while a timer step, a job's init or a scene
  evaluation's handlers and drivers run, opening a file, restoring a
  checkpoint, Undo and Redo are refused with a report: such code runs in a
  ``DocumentResumeScope`` (``BKE_angelo_document_resume.hh``), a holder of
  the one shared document-replacement gate
  (``BKE_angelo_document_replacement.hh``) that every entry asks first,
  pinned by ``test_native_document_gate.py``;
  ``wm_angelo_document_gate_test.cc`` proves the scope's refusal and the
  init-time kill. Every icon preview request (job or
  synchronous, scene or not) holds the preview across each evaluation that
  can run handlers or drivers and across the job's start
  (``BKE_previewimg_angelo_hold``): a free meanwhile is deferred, the
  request is dropped and the caller leaves the preview alone; the rendered
  ID, which need not own the preview (Generate Preview from Object renders
  the active object into an asset's preview), is found again by session
  UID. ``ui::icon_render_id`` and its callers pass the drop on. Every caller
  that requests previews for several IDs (Generate Preview, Mark as
  Asset, Ensure Previews, restarting previews after Undo) gathers them by
  session UID first and finds each again in the current Main before its
  request (``ED_ids_found_again_foreach``, ``ED_IDsFoundAgain``: the
  gathered pointer is used while no ID left that Main,
  ``Main::angelo_id_free_generation``: freed, deleted (data removal,
  batch removal, Purge Orphans, Outliner Delete) or moved out; preview and
  evaluated copies never move it; otherwise one session-UID map, built
  again only after a further change); whether each ID's preview
  would render is decided at its turn by the rule ``ui::icon_render_id``
  itself uses (``ui::icon_render_id_would_render``). A preview job reads
  the document's evaluated graph only for an action's pose; for any other
  ID it evaluates nothing at the request, so a request from a draw or a
  search list runs no handler. The ID searches (picker, template) ask for
  icons only after their walk, each ID found again first, so an item an
  earlier request freed is dropped and the rest still listed. Every
  evaluation runs its drivers in the
  resume scope (``deg_flush_updates_and_refresh``), so every direct
  ``DEG_evaluate_on_framechange`` caller (motion paths, renders, bakes)
  is covered, as are saves and load_pre / blend_import_pre handlers.
  Code that runs application handlers and then resumes in a scene, its
  graph or an ID watches them across the call (``FreeWatch``,
  ``BKE_angelo_free_watch.hh``: every ID and depsgraph free marks the
  watches on it) and stops instead of resuming in freed memory: scene and
  frame updates, renders, bakes, the compositor, playback, annotation,
  link and append, the pose-asset operators. Undo asks the gate before it
  kills jobs or runs undo_pre handlers, so a refused Undo changes nothing;
  an asset import is admitted before it changes anything, and a refused
  rollback stays pending. The preview restart after Undo and frame
  updates run after the notifier walk over the windows, never inside it.
  Every preview caller, every call that runs handlers (with how its
  caller re-validates) and every Main replacement is listed with why it is
  safe in ``test_native_document_gate.py``, counted per function;
  ``angelo_free_watch_test.cc`` proves the watch with real handlers that
  free the scene under an update.
  Known limits (2.3.0 review r40, constructed: a handler that deletes the
  scene it is handed): the re-validation ends at the function that runs
  the handler, so the F12 render job's end (``render_endjob``) still reads
  its scene after a render handler removed it, and a caller handed back a
  depsgraph a ``depsgraph_update_post`` handler freed still uses it;
  Python run outside ``BKE_callback_exec*`` (message-bus subscribers, RNA
  ``update=`` callbacks) is not in the audited set; an animation render a
  handler stopped this way leaves the current frame's empty placeholder
  file (``R_TOUCH``). No GTest drives the two ID search callbacks
  themselves (static UI functions); ``ED_IDsFoundAgain``'s GTests and
  ``test_native_document_gate.py``'s pins of their order cover them.
  A status query that fails refuses WRITER_BUSY with a sentence of its
  own. A build that cannot tell fails closed: without Angelo's
  classification nothing else sees every such job (Blender's public
  ``bpy.app.is_job_running`` knows five types, Angelo's progress lookup
  nine), so admission refuses UNSUPPORTED; without ``document_previews``
  any running preview refuses, named as a preview of any kind (Preview).
  Stated limit (coordinator, 2.2.0 review r24): the
  hidden ``ViewLayer.angelo_render_materials`` has no busy guard of its
  own. Admission checks before every call it makes, but a script that calls
  it directly (a timer, say) while another scene's bake runs can race that
  bake's view-layer sync.
  Stated limits (coordinator, 2.2.0 review r10; none writes
  wrong data, though the first and third can run Python, with whatever it
  does, before the person approves it; a follow-up may close them):
  the hold stops scripted drivers only, so an add-on property whose Python
  getter a native driver (a Sum of it, say) reads runs during admission's
  evaluation; a scripted driver that picks a material by ``depsgraph.mode``
  keeps its viewport value there, so a node map of the material it would
  render is refused at admission rather than resolved after the person
  allows the scene's Python; and an automatic-cage bake whose drivers or
  handlers change while it waits in the queue can run the changed Python in
  its cage measurement before the start's fingerprint check refuses it
  (that refusal's "Nothing ran" then holds for the bake, not for that
  Python). A view layer's Material Override, which
  Cycles renders in place of every material, refuses at admission a set that
  reads the materials (an Emit step or a channel folded from them, a shared
  set's coverage included) with its fix; an object any of whose faces render
  with no material is refused likewise. Antialiased as the material's
  channels (``DATA_SAMPLES``). A value output is one component of the packed
  Emit bakes the scalar channels share (three to a bake), so value node maps
  cost no bake of their own; a colour or vector takes one.
* **Files.** ``name`` (letters, digits, ``_`` and ``-``), by default the node's
  name and the resolved output's name in letters and digits (``Noise Texture`` /
  ``Fac`` → ``NoiseTextureFac``), named at planning so the agent and the card
  get the same file. A default that equals, ignoring case, a name the set
  writes for another file (any packing's maps, ``BaseColor``, ``Roughness``,
  ``MaskMap`` ..., a lighting map's, another node map's) takes ``Node``, then
  ``Node-2`` ..., at its end; a given ``name`` that does is refused, naming the
  clash. So the baked material never wires a node map by mistake. A colour output is stored with the
  sRGB transfer; a value is one channel of data; a vector three. Outside 0 to 1
  in a PNG, it is stored over its range as a lighting map is (``facts["stored"]``).
* **Several targets.** Each target with that material gets the file; a target
  without it gets none, except in a shared set (``atlas``), where its texels hold
  0.
* **The card.** The section offers the active node of the active object's active
  material (as the Shader Editor shows it); high to low, of the sources' active
  material, the one the bake reads. A node with several outputs gets a list of
  them (one list is open at a time across the card); with no such node, it says
  how to choose one. The checked output is the node and socket the card shows:
  choosing another material or node, or the socket going away, clears it, and
  a Bake click from before the change does nothing. Folding the section keeps
  its choices in the request, and its title counts them; Bake is held, with a notice, while a Diffuse, Glossy or
  Transmission map has no pass checked.

Validation: ``test_native_bake_light_node_maps`` (the requests and their
canonical form, refusals, file names, widths, depths, stored ranges);
``test_blender_bake_light_node_maps`` (real Cycles bakes: each lighting map
against a closed form, a Diffuse, Glossy or Refraction BSDF's colour, an
emitter's colour through Combined with Emit alone, a sun's shadow behind a known
occluder, a pass with colour as the pass times the colour, with the bake panel's
passes set to something else; node maps against the closed form of a value, a
vector below zero and, held out, a colour ramp read from a source high to low;
UDIM tiles; a source covering part of a target over two UDIM tiles beside a
normal and a node map, each lighting texel neutral exactly where the rays
missed; the files read back with their stored ranges; the refusals; nothing
of the person's changed); ``test_blender_bake_light_sessions`` (one session
against one engine session a map; a refused multi-pass bake leaving every
image's texels; Persistent Data on, with renders and a plain bake around it);
``test_blender_bake_modifier_materials`` (node maps over materials modifiers
give: a Set Material on everywhere, for render only, switched by Is Viewport
(held out) and in the viewport only; a source material replaced everywhere at
render refused as a node map's material while its replacement bakes; a target
slot replaced at render baking into the set; a view layer's Material Override
refused in the job's view layer; a material left in an unused slot refused; an
empty replacement refused; a slot a modifier adds to the target; a one-slot
target replaced then Set on every face baking through its image table; a
target slot emptied at render refused; a scripted driver's Python never run by
admission; the native bake refusing an unstaged material, an override and
another image, writing and clearing nothing; the set's image renamed and
another taking its name, refused and never removed; an unreached slot
replaced at render keeping its own image; a slot whose shader Cycles resolves
through the evaluated data's slots; cleanup of a renamed or copied scratch
image and a malformed record; a file saved mid-bake reopened through the
load hook, with an Emit step staged (its material put back, its scratch
image removed) and with a copy and a remapped copy kept; references saved
wrong ignored; the query's slotless and faceless meshes; an
unused slot's other image, a used slot's cleared material and an empty staged
list refused natively; a Height set onto a receiver rendering no material
refused at admission);
``test_native_bake_render_materials``
and ``test_native_bake_multi_pass_source`` (the native chain a host can read).

Validation: ``test_native_bake_maps`` (request, presets, finishing, the writers
decoded independently); ``test_native_bake_maps_memory`` (every file and
preparation's tracemalloc peak within its estimate, a bake's reservation, and a
whole set written beside stand-in bakes within its budget); ``test_blender_bake_maps_correctness`` (every channel
against Cycles' Diffuse-colour, Roughness and Emit bakes of the untouched
material, a transparent-film render and closed forms, on development and
held-out materials, files read back by Angelo); ``test_blender_bake_maps_job``
(GUI: the + menu, the card, the job, Use, a stopped bake, the main thread's
longest gap and the device); ``test_blender_bake_maps_agent_start`` (GUI: the
agent's own start through ``angelo_job_start``, the published files, callback
refusals, ordinary normal and lighting steps, face reassignment, shader and
Cycles settings edits between steps, source-image changes before publication,
atlas zero fill, and callback-time deletion of context and lighting destinations).
It also checks that a running bake drains before removal of a sampled image,
a background-set view layer or the receiver, and before Full Copy with
Duplicate Material and Action. The copied scene is checked after save and
reopen. The suite forces a restore refusal through scene and object duplication
and the legacy clipboards, checks the prior clipboard files byte for byte,
then retries while another bake in the same scene is still running. A stock
Cycles bake is held before writeback so editing while the job runs is
deterministic. Its ``suite.log`` records progress, destination node and pixel
read-back, plus the
milliseconds spent rechecking context after callbacks and in the native slot
guard for each mesh of the dense projection (four sources, 65,536 source faces)
and atlas (six targets, 24,576 faces in all). Each source and atlas target has
16 material slots with linked procedural inputs. Both baked node maps are
sampled inside each material region. The JSON receipt records the main-thread
wiring check timings, longest timer gap and end-to-end duration for both workloads.
It also records the longest timer gap and duration of an eight-pass lighting
batch with 4,096 other images in Main and checks the published Color and Emit pixels.
``test_blender_bake_modifier_materials`` covers baked faces, a refused tangent
normal bake, saved recovery after renames, and remap evidence carried from live
cleanup through a save and reopen. ``test_blender_job_restore`` covers a save
during deferred bake cleanup, every scene copy mode, Make Local, temporary
allocation failures, and legacy ownership, settings and animation left as evidence.
``test_native_job_request_canonical`` (every job kind's canonical
request is one the agent's schema takes and validates to itself: the executor
and the job host each validate what the one before returned, so a
``BAKE_MAPS`` request keeps one target as ``target`` and leaves ``margin`` to the
runner); ``test_native_bake_engine`` (engine packings, ``for_engine``/``for_link``,
the step's request); ``test_native_bake_cage`` (measured distances in closed forms on
boxes: outside, inside, both, overlapping and rising parts, thick sources, gaps,
reach bounding only the inward search, rare needs, scale); ``test_native_bake_check`` (CIELAB against published values,
the comparison's facts, the views); ``test_blender_bake_check`` (the pictures: the same material at exactly 0, a
changed half and its worst tile, a larger source's silhouette, the person's Render Result kept, nothing left);
``test_blender_bake_maps_correctness`` also checks the layers (texture-driven transmission and coat, constant
specular and coat roughness; held out: Glass and Sheen BSDFs mixed by a mask);
``test_native_bake_sets`` (pairs, shared sets, mesh maps and pairing by name without Blender: requests, the merge
and its growth into margins, overlaps, colours that stay apart and the file holding the named colour);
``test_blender_bake_mesh_maps`` (curvature's sign on convex and concave folds and flat faces, at ten times the size
and on a dense mesh held out; thickness; object-space normals; exact material IDs); ``test_blender_bake_sets_job``
(GUI: two name-paired pieces into one set with every mesh map in one ``angelo_job_start`` job, each pair measured,
no overlap, one baked material, a bake check per piece, the IDs and curvature read back, no stall);
``test_native_bake_cage`` also checks the cage on a plane with a tall part over one vertex (only that part's ring
lifted); ``test_blender_bake_auto_cage`` (the tall part's colour baked over its vertex where one extrusion misses it,
a held-out spike on a sphere, nothing of the cage left behind);
``test_blender_bake_delta_job`` (GUI: a high-to-low job for Unreal through ``angelo_job_start`` from Blender's
default distances, Unreal's files, the measured distances used and the bake check in the receipt, nothing of the
person's changed, no stall); ``test_native_job_request_canonical`` (every job kind's canonical request is one the
agent's schema takes and validates to itself: the executor and the job host each validate what the one before
returned, so a ``BAKE_MAPS`` request keeps one target as ``target`` and leaves ``margin`` to the runner).

Measured distances
~~~~~~~~~~~~~~~~~~

Status (2.1.0): ``for_engine``/``for_link``, the measured distances and the
bake check are proven end to end in the running app by a high-to-low job the
agent starts (``test_blender_bake_delta_job``). The receipt's facts for a
high-to-low target carry the ``extrusion`` and ``ray_distance`` used and, when
they were measured, ``measured_distances``. Admission runs again at a job's
start; whether the request asked for distances is read from what it asked, not
from the measured values the first admission wrote into it.

Blender casts each texel's ray from the target's surface pushed out by the
extrusion, back along its normal, at most the ray distance, and bakes the first
source surface it meets (``bake_cage``, ``bake_cage_host``). At 4,096
area-weighted points of the target and its vertices (fixed seed), Angelo
measures along each face normal against one BVH of the sources' evaluated
meshes, counting every surface a ray passes: a point inside the sources needs
the distance at which it has left every source volume (overlapping or sunken
parts count as one; a separate part beyond open space, such as the far side of
a crevice, is never reached); a point outside them needs the distance inward to
the first surface. The cast outward counts every surface to the end of the
sources, since whether a point is inside depends on all of them, so a point
inside is covered however thick the source above it (a shell, a part rising
from the surface). Only the search inward from a point outside every source is
bounded: a source farther than a quarter of the target's bounding-box diagonal
is not its surface. Inside and outside are those of the sources' closed pieces
(each source by itself; triangles join a piece through a shared edge, every
edge joining two of the piece's triangles, vertices welded by position), by
parity: a point is inside a piece its ray outward crosses an odd number of times,
whichever way the piece's faces are wound (a mirrored object, or an inside-out
piece, holds what it encloses). A piece with two triangles on the same three
welded corners (a card doubled in place, either winding) encloses nothing and a
ray meets both copies as one crossing, so it is open. Known limit: two
coincident layers triangulated differently (a quad doubled with the other
diagonal) still read as one closed piece; telling them from a genuine thin
shell exactly needs robust geometric predicates. An open piece, such as a sheet or a leaf card, bounds no volume
and Blender's ray meets it from either side, so it is two-sided: it never makes
a point inside, and a point outside every closed piece whose first surface
ahead is an open piece takes it, unless a surface inward is nearer. The
extrusion is the 99.5th percentile of the
outward needs times 1.1, the ray distance adds the inward needs' percentile
times 1.1 (never 0, which Blender reads as no limit). Blender pushes a texel out by
the extrusion in the target's own space and casts in the scene's. Under a uniform
scale ``s`` (with any rotation or mirror, its parents' included) one unit of
extrusion moves the ray's start ``s`` along the world normal, so the extrusion is
the world distance divided by ``s`` (the target's units) and is exact for flat
faces; the ray distance stays in the scene's units. Under an unapplied non-uniform
scale or a shear (the target's or a parent's; scales equal within 0.01% count as
uniform) the push turns sideways by an amount no single extrusion can match, so
Angelo measures nothing and refuses the bake, saying why and what to do: apply the
object's scale, or set the bake's extrusion and ray distance, or a cage. The Bake
Maps card says so before the bake. Whatever chose the distances (measured, the
request's or the person's), Blender's bake inverts an object's world matrix to
project onto a target by extrusion, to cast into each source, and to turn
normals into object space; a custom cage is only moved forward. The rule judges
the very inverse the bake uses, Blender's own in single precision, never one
computed another way. It can't be used when a matrix element is not finite,
Blender's inverse fails or is not finite, or it is not an inverse of the matrix
(the linear blocks' products, in either order and in double precision, more
than 1e-3 from the identity, or any component of the matrix times it applied
to the origin over 1e-3 times the larger of 1 and the matrix's largest absolute
translation component): near a singular
matrix single precision can lose the determinant to rounding (or Eigen overflow
it and return a zero block), and the rays would then point the wrong way or
nowhere. Nor when the single-precision multiply that turns a ray can lose its
direction: rounding moves each component by about 6e-8 of its terms, so the
rule requires ``|inverse| |matrix|`` and ``|matrix| |inverse|`` (elementwise
absolute values; Skeel's condition) to stretch by at most 4096, which keeps a
ray's direction to about 1e-3. That is 1 for scales along the object's axes,
however large or small, and grows when a rotation or shear mixes very different
scales, whose large terms then cancel (a rotated object scaled 100 : 0.01 is
usable turned 0.1 radians in the plane of those two scales; 1e4 : 1e-4 turned
alike is refused). Nor when a unit ray through it would vanish or
overflow: the matrix's largest stretch
over about 3.1e17 (squared over 9.9e34, 1% under the 1e35 past which such a ray
is too short for Blender's normalization, the room the inverse's error and the
multiply's rounding need), or the inverse's largest stretch over about 3e18
(squared over 1e37, a conservative cutoff under single precision's overflow at
about 3.4e38); each from the largest eigenvalue of its Gram matrix in double
precision, which is well conditioned. Such a bake's rays have no direction or the
wrong one, and a tangent normal map's misses get the opaque neutral fill that
reads as baked. ``BKE_object_angelo_bake_matrix_usable`` is that rule. Bake Maps applies it at admission to the bakes each target's plan will
run (``job_bake_targets.check_transforms``: a set folded to constants runs none),
Bake Texture to its one bake; the bake operator's worker applies it again before
it clears any image, and the bake itself once more on the evaluated matrices,
naming the object (``object_bake_api.cc``, ``angelo_bake_transforms_check``).
Known limit (as before): Bake Maps' and Bake Texture's admission refuses every
transform the bake can't use before their job starts, so there the worker's own
refusal is reached only when a transform changes after admission (a
``bake_pre`` handler, a render-only driver). Blender's own Bake button (Cycles'
render properties) has no admission: its job starts and the worker refuses
before clearing any image; in a windowed job Blender then runs its complete handlers as for any
refusal inside a job, and the runner judges the result from the images, as it
always has.
Every bake moves its target forward, so a non-finite target is always refused;
a custom cage needs only finite elements, so a flattened target still bakes
through one, as does a flattened object baked by itself.
Known limits (Blender's own): a texel whose UVs give no tangent basis gets an
encoded zero normal in tangent space; and a tangent normal map's misses are
filled with the opaque neutral normal, which a bake's alpha can't tell from a
baked texel, so a high-to-low tangent normal map's coverage is not measured: the
receipt says so (``normal_coverage``: ``measured`` false) instead of implying
it covers every texel, and a normal map whose every ray missed comes out flat.
Known limit (ruled): a transform that changes only as the render evaluates it
(a driver that reads ``depsgraph.mode``) passes the check before **Clear Image**
and fails the bake's own check after it. The bake still refuses, so nothing
wrong is published, but the image is already cleared, and the bake operator
pushes no undo step, so Undo doesn't restore it; the refusal says so and says to
reload the image from its file or correct the scale and bake again. (Bake Maps
and Bake Texture jobs bake into scratch images or put their destinations back
from their snapshots.)
Further known limits (ruled, constructed and no worse than before): a
``bake_pre`` handler that edits a destination's pixels after the job's snapshot
and then collapses the target sees its edit replaced by the job's rollback; a
texture set that folds entirely to constants onto a target with a zero scale on
an axis is refused by the distance measurement before planning (a harmless
refusal; nothing is touched); and a scale or shear over about 3e17 is refused
when inverted even where the few directions a bake would send through it might
survive, since admission can't know a texel's direction.
Known limits: on a smooth face Blender pushes
along the interpolated vertex normals, and here each point is measured along its
face's normal; the meshes are read as the viewport evaluates them, so a modifier
that only renders, or normals split only for rendering, can differ from what the
bake reads; a separate surface just past the measured one, within the 10% margin,
is met first; coincident crossings of overlapping parts, and a piece folded back
over itself, are walked as one surface. These are measured as before 2.3.0 and
stated here. Each cast starts on the original ray (placed in double precision, never
from the single-precision hit before it, which would drift sideways on an oblique
ray), just past the last hit: by 4 millionths of that hit's largest coordinate, the
precision Blender's single-precision BVH has there, and never less than 4 billionths
of the scene's diagonal (a hit at the origin). Two surfaces closer than that count
as one; a source far off to the side raises only that least step, by 4 billionths of
the distance it adds to the diagonal. Each hit's distance is its own
distance along the ray (where its cast started plus the distance Blender measured),
never summed from the steps nor read from its rounded position. A surface within a
millionth of its own cast's coordinates (where it starts and where it hits, never
the scene's size) past a reach counts as at it (single precision is about an eighth
of that); a walk ends where its next start, as rounded, is past the reach by more,
and a walk to the end of the sources goes until nothing more is met. Of an open
piece just ahead and a surface inward, the nearer is the one met. Known limit (review-ag1-0339): the measurement is
the same as the scalar walk's on the inputs tested (the sphere fixture and the BVH checks), not bit for bit
everywhere. A restart that falls exactly on a rounding or reach boundary of an oblique ray can differ in its last bit
between NumPy's dot product, which may fuse its arithmetic, and the scalar sum (``bake_cage_host``), and so meet or
miss a surface at that boundary. Known limit: the meshes are
measured as Blender's single-precision BVH holds them, which is also how Cycles' bake
ray meets them, so what is measured is what the bake will meet, not the exact shapes.
Surfaces closer together than single precision can tell apart at their coordinates,
rays that graze a face almost edge-on or run almost exactly along an axis, and objects
near the ends of single precision's range (extremely small or large) can measure
differently from their exact geometry. One case is refused rather than measured: when
a positive world-space distance Angelo would set (the extrusion, the single
extrusion's ray distance and, with an automatic cage, the cage's ray distance and
its largest offset, unrounded; a zero extrusion is no push) is under
64 single-precision steps at the largest absolute world coordinate where the
measured distances come from: the bake's ray origins (the target's surface, pushed
out by as much as the largest distance checked; Blender starts a bake ray at the
extruded point or on the cage) and the corners of every source triangle a measuring
ray met (a source no ray meets, however far off, never counts) (4 units a million units from the origin, about 8 millionths
of a unit one unit from it), automatic distances are refused, saying to move the
objects nearer the origin or to set the distances or a cage. A ray walks up to 256 surfaces; one that crosses a 257th
within its reach leaves the walk unfinished, for the single extrusion or the
automatic cage alike: Angelo then measures nothing and refuses the bake the same way
(set the distances or a cage). The extrusion and ray distance Blender is given keep
every digit; the facts round them for display. Each bake from the sources checks
again, with its own settings applied and just before it bakes, that its target is
as it was measured: the same uniform scale (an animated scale or a driver can change
it between a job's steps, and the extrusion is in its units), checked before its
mesh is read, then the same measurement where it is now (a target moved or
reshaped reads differently and is measured again; the automatic cage and the ray
distance the bake is given are always one measurement's). Otherwise that bake
refuses (the target changed; bake again to measure it again) and nothing is
published, never baking with distances measured for another target. Known limit:
the check runs just before Blender starts its bake, so a change the person's own
bake-start handler (``bpy.app.handlers.object_bake_pre``) makes to the target in Blender's render evaluation
is not seen.
``measured_distances``
gives both, the percentiles (``outward``, ``inward``), ``covered_share`` (points
inside the sources, with an open piece first ahead, or with one within reach inward) and ``missed_share`` (covered
points the distances leave out, such as a rare spike past the percentile, where
a cage would help). When no point is covered the person's
settings are kept. Approval and start measure the same geometry once (a digest
of the arrays read).

Automatic cage
~~~~~~~~~~~~~~

When the measured distances leave covered points out (``missed_share`` above 0: a
part rising far from the surface, rarer than the extrusion's quantile, or a target
whose hard edges split the rays), Angelo also measures a per-vertex cage
(``bake_cage.vertex_cage``) and bakes with it when it leaves fewer out:

* **Each vertex its own distance.** Along the vertex's averaged normal (the
  direction Blender's cage rays take, so hard edges no longer split them), the
  vertex's outward need is measured as at the sample points; each vertex is moved
  out by the largest need of itself and its neighbours, times ``MARGIN``, plus the
  floor. A vertex no source covers takes its covered neighbours' offset. The ray
  distance is the quantile of the offsets plus the inward needs, times ``MARGIN``,
  and never less than the largest offset plus the floor: Blender takes one ray
  distance for the whole bake, and a ray from the farthest cage vertex must still
  reach its surface, so one tall part sets every texel's reach.
* **Checked before it is used.** At the same area-weighted points, each ray is cast
  as Blender casts from a cage, from the cage point towards the surface point as far
  as the ray distance, and counts as reached when it meets any source (as Blender
  bakes the first surface a ray meets). A point is covered as the single extrusion
  judges it (a flat polygon probed along its own normal), and the single
  extrusion's misses are counted over those very points: the cage is used whenever
  it misses fewer of them, by any amount. The receipt's ``measured_distances.cage`` gives its
  ``missed_share``, ``ray_distance``, ``largest_offset`` and ``covered_vertex_share``,
  and each target's facts say ``"cage": "automatic"``.
* **Temporary.** Each bake from the sources gets its own copy of the target's
  evaluated mesh (so its faces match the bake's), moved out, in one of the target's
  collections that is this file's own and included in the view layer (else the
  scene's own collection, so the bake always evaluates it; ``bake_cage_host._home``),
  in the job's own scene and view layer (its window's, never a timer's first
  window), drawn as wire, unselectable and hidden from renders; it is recorded with
  the bake's other temporary data and removed when the bake ends, and from a file
  saved mid-bake when it is opened again. A cage the person names, or their own
  extrusion or ray distance, is used as it is and nothing is measured.
* **Measured once a job.** Admission measures each pair (its approval, then its
  start; the second reuses the first by the digest of everything read). Each bake
  step makes its cage from that measurement, reading only the target again (a
  low-poly mesh, for its digest), never its sources: a step's lookup took
  0.017 s on an 81,920-face source and 0.067 s on a 327,680-face one, read and
  hashed again for every step of every pair, and takes 0.0002 s
  (``bake_cage_host._for_step``). The sources are as measured at the job's start:
  an edit to one during the job does not move the cage. Admission itself reads
  every source once, before the approval: 0.16 s a pair at 81,920 faces, 0.37 s
  at 327,680 (lane VM, 56 cores).

Bake check
~~~~~~~~~~

How close a baked material looks to the one it was baked from, as facts the
agent and the person judge (``bake_check``, no verdict). The target is drawn
with its own material and with the baked one from three unlike views framing
its bounding sphere (``bake_check.views``: front, three-quarter from above,
nearly straight down) under one light, and the pictures are compared:
``delta_e_mean`` and ``delta_e_p95`` (CIE76 in CIELAB, D65, over the pixels both
cover; about 2 is the smallest difference a person tells apart side by side),
``lightness_share`` (how much of it is lightness, which shading maps change,
rather than colour), ``only_one_share`` (pixels only one picture covers: alpha
or a lost part) and ``worst`` (the tile with the largest mean difference, by
view and as a box of picture fractions, as ``angelo_view`` regions are given).
A job that makes a baked material publishes its set, makes the materials and
then draws the pictures (``bake_check_host``): a scene of its own with linked
copies (the sources for a high-to-low bake, else the target with its own
materials; the target with the baked material on object-level slots), one sun
and a dim world, Cycles at 128 px with one seed and the denoiser, transparent
film for coverage. Each picture is Blender's render job, never a render in
place on the main thread (one held it 0.6 s on the reference Mac in 2.1.0's dry
cut): started as the person's F12 is, without opening a render view, and read
once that job has ended. Its renders go into Angelo's own Render Result slot and
the person's is put back, unless another render ran meanwhile (what that render
made stays in view); a Render Result it made is removed unless another render
ran; everything it adds is removed. The facts are each target's ``bake_check``
in the receipt.

* **Never ending the person's work.** Starting a render job does what F12 does
  first: it stops animation playback and ends every other running job, waiting
  for each on the main thread. So a picture starts only when that would end
  nothing: no playback, no one's running work, no running render, preview,
  bake, composite or shader compilation. It waits up to 30 s per picture for
  that; past it the check stops and says so
  (``{"skipped": "busy", "waited_s", "blocked_by"}``), and any wait is in the
  facts (``waited_s``). File listings and prefetches it can't see restart by
  themselves. The next release's native option starts Angelo's own renders (the
  check's and the agent's looks) without F12's setup, which removes the wait.
* **While a picture renders** the status bar shows Rendering, the render-region
  controls show busy, Esc goes to the render (Blender's own render job), and the
  check scene's Lock Interface holds edits while the job reads the shared meshes
  and materials (its sync, short at 128 px), as it does for the person's render
  with Lock Interface on.
* **Stop while the lock holds.** The card host's operator bypasses the lock
  (``LOCK_BYPASS``) so the Bake Maps card's Stop reaches it mid-picture; while
  the lock holds it takes only a press and release on the Stop of a card whose
  own job runs and passes every other event through, untouched
  (``card_host_locked``). Before, Blender skipped the card until the picture
  ended, so Stop did nothing mid-picture.
* **Stop and close.** Stop ends a running picture's job, and the check's scene
  is removed only once that job has ended (a guarded timer, never during the
  person's operation), since the job reads it. A picture another render ended
  (the person's F12, the status bar's cancel) is rendered again once; then the
  check says why (``{"error": "...interrupted..."}``). A stop or an error while
  it draws keeps the finished set (``{"skipped": "stopped"}`` or
  ``{"error": ...}``). If the job's window closed, the pictures start from the
  document's first live window. Scripts (``bake_check_host.check``) render in
  place.

Baking as a step
~~~~~~~~~~~~~~~~

A job that chains a bake (the planned Make game-ready job) starts it with
``bake_maps_spec.engine_step(target, engine, output, sources, link,
resolution)``: an ``angelo_job_start`` request for one target's texture set for
that engine, with its baked material, which goes through the same admission and
approval as any other. It reads the finished job's receipt
(``bake_maps_spec.STEP_RECEIPT``: ``outputs``, ``maps``, ``facts``,
``materials``); nothing else about the bake changes.

Baked materials at export
~~~~~~~~~~~~~~~~~~~~~~~~~

Game engines and three.js build a working material from a glTF metallic-roughness
material with an ORM texture, but not from Blender's procedural nodes. So a
target's baked set reaches the engine only if the export writes the baked
material. Angelo's glTF exports do that **in the file only**: the person's
material slots never change, and nothing is added to Undo.

* **Binding** (``export_baked``). When a ``BAKE_MAPS`` job makes its material,
  each target's ``Object.angelo_baked`` records that material, the source
  objects and cage the bake rendered from, whether it baked AO, and a digest of
  everything the bake read. The digest is taken before the first bake adds its
  nodes. A newer bake of the same target replaces the binding.
* **What the digest covers** (``export_baked_reads``), listed from what a bake
  reads, so any change that would bake differently makes the binding stale:

  - *Every object the bake renders from* (the target, or with sources the
    sources and the target, and the cage): its evaluated mesh as the viewport
    evaluates it (face corners and sizes, corner normals and every point,
    corner and face attribute: positions, face material indices, sharp faces,
    custom normals, UV maps, colour attributes; edge attributes such as seams
    and sharp edges reach shading only through the normals, and Blender's
    internal ``.`` attributes such as selection are not shading), its generated
    texture space and its modifiers' settings. A bake evaluates objects with
    their render settings (measured: a render-only modifier changes the bake, a
    viewport-only one doesn't), so render-only settings count too.
  - *The shading it reads* (the sources' materials, else the target's): each
    node's computing properties (only its own display, such as where it sits,
    its label, size and colour, is left out, and inside it only a curve point's
    selection), every value inside it (a ramp's stops, a curve's points, a
    mapping), its input and output socket values (an RGB or Value node's value
    is its output's) and links, which output is active, a script node's text or
    file, groups by their own trees, the displacement method, the view layer's
    material override, and
    each image's pixels as they are now, every UDIM tile of it
    (``export_baked_images``), from where the bake reads them. Cycles copies
    some images from the pixels Blender holds (``image_is_builtin``: packed,
    generated, a movie, unsaved edits such as image painting, a UDIM image with
    a generated tile, one Add Tile filled and nobody saved) and opens every other
    from its files on disk, whatever Blender holds (measured in the built app: a
    file saved over while Blender held the old pixels baked the file's; packed
    after that, the bake copied the held, older pixels). For an image Cycles
    copies, the digest holds every buffer the bake reads, read natively as
    Cycles' loader reads it (``_bpy._angelo_digest.pixels``: the node's image
    user at the frame a render computes, each tile, loaded when not held and
    freed again when the image held nothing, XXH3 over each buffer as stored;
    ``Image.pixels`` holds only the first tile). So held or not, reloaded or
    reopened from the same source, it reads the same, and pixels held from
    before their source changed read as what they are (1.0.10 audit, re-check
    2: a bake from such pixels read as current after a Reload or a reopen,
    since the digest held the image's packed bytes and files). A generated
    image without edits is its settings, which make its pixels. For any other
    image the digest holds each file Blender reads (size and time once its
    clock has passed it, else its bytes: ``change_keys``). The add-on's
    rule (``reads_memory``) is held to Cycles' source text by
    ``test_native_baked_digest_buffers``. One helper, ``blend_file_paths.read_files``, names those
    files as Blender's own source does: a tile's (``<UDIM>`` as ``1002``,
    ``<UVTILE>`` as ``u2_v1``, and Cycles' own name too where it differs, for
    a path holding both tokens); a sequence's file of the frame its node's
    image user reads at the scene frame (start, duration, offset and cyclic, as
    a render computes it; the name's last digit run before the extension is
    the frame, zero-padded to its width); a movie's one file at that frame;
    and, for an image whose views are separate files, each view's file (the
    stored name's view suffix swapped for each active view's). Blender keeps a
    multi-view image's views as it set them up, from the scene of that time,
    and Python cannot read that list, so the scene's views are used only when
    Blender's own name for the node's view (``Image.filepath_from_user``) is
    among them; otherwise the image reads as stale. A path saved on Windows, and
    the path of the library a linked image comes from, are spelled as Blender
    opens them on macOS and Linux (``located``, ``native_spelling``: ``\`` as
    ``/``, ``C:\`` as ``/c/``). An image no image user reads (a
    Geometry Nodes Image input, whose effect the evaluated mesh carries) is
    named by its stored file.
  - *Placement, where the result depends on it*: sources and cage relative to
    the target; an object a node names, relative to the target; the target's own
    placement, colour, pass index and name when a node reads world space, the
    camera or the object (Geometry, Object Info, a world-space transform, and
    so on).
  - *Hidden in the viewport or not* (``export_baked_hidden``): a bake renders
    every object a render shows, so each one, and each instance it makes, is
    read as the viewport evaluates a shown object. ``Depsgraph.object_instances``
    lists only what the viewport shows: an object hidden with the eye is still
    evaluated (measured in Blender 5.2) but not listed, and one disabled in
    viewports (by itself or a collection) is not evaluated at all.
    ``_bpy._angelo_digest.instances`` hands over what those show (geometry-nodes
    instances, a collection instance, particles), evaluating a disabled one in a
    temporary depsgraph of its own with the visibility optimization off, as
    Blender's Apply Modifier does for a hidden object; a source, cage or target
    disabled in viewports is read the same way. So hiding or showing an object
    in the viewport leaves the digest as it was, and an edit to what a hidden
    object shows (an instanced object, a modifier's target, an armature's pose)
    makes it stale. Visibility that changes a render does count: Disable in
    Renders, a collection excluded or disabled in renders, Show Instancer for
    renders (an instancer's own geometry), and a child its parent instances on
    vertices or faces (shown in the viewport, never rendered).
  - *Ambient occlusion*: Cycles' AO reaches every surface a render shows within
    the world's AO distance, not only the target's (10 m when there is no
    world), objects hidden only in the viewport included (measured). With an AO
    map (the packed presets always bake one) or a non-local AO node, the digest
    holds that distance and the shape, ray visibility, modifier settings and
    relative placement of every object instance whose bounds come within it
    (geometry-nodes instances included). So an edit within that reach makes the
    bake stale, rightly: its AO really saw those objects. The presets keep this
    AO (not Cycles' "Only Local", which would see the target alone and bake
    different maps), and the export names that reason (below).

  Selection, renaming, and moving a target that has nothing in AO reach and no
  placement-reading node don't change the digest. Relative placements are
  rounded to 0.1 mm, so moving a group together reads as unchanged within float
  rounding. Evaluated geometry is hashed exactly, which needs re-evaluating an
  unchanged object to give the same bits. Two upstream evaluators followed
  heap addresses, which differ between evaluations on Windows, and now follow
  insertion order: Bevel's UV merge (``bmesh_bevel.cc``, ``UVVertBucket``)
  summed each UV vertex's corners in a pointer-hashed set (UVs an ulp apart,
  stale after a rename), and the Fast Boolean (``bmesh_intersect.cc``,
  ``edge_order``) split edges in a pointer-hashed map's order (its new
  elements in another order). Between processes the input itself moved: a
  BMesh operator's mapping slot is a pointer-keyed hash, and extrude made its
  side faces in that hash's order, so ``extrude_face_region``,
  ``extrude_edge_only``, ``spin``, ``solidify`` and the UV sphere primitive
  made their elements in another order every run, and a Fast Boolean with a UV
  sphere cutter had 262 to 1,519 corners from run to run. Mapping slots iterate
  in insertion order (``bmesh_operators.cc``, "Mapping Slot Order"; Python's
  ``bmesh.ops`` map results too). The order elements are freed in counts as well,
  since it decides where the next elements are allocated: Bevel freed its rebuilt
  faces from a pointer-hashed set, so a triangulate after a large vertex bevel
  came out in another order every run. Every BMesh operator and edit-mode tool
  whose output order came from iterating a pointer-keyed container now walks an
  insertion-ordered one: Bevel's rebuilt faces, Grid Fill's split edges
  (``BM_edgeloop_expand``), the knife's edge splits, face cuts and line hits
  (sorted stably, equal hits in the order they were found, no longer by vertex
  address), and Weld Edges into Faces. A pointer-keyed set or map is otherwise only looked up, or iterated
  where each item is handled on its own (normals, flags, merged positions); Region
  Match hashes elements by index. ``test_blender_bmesh_operator_order`` compares
  four processes.
* **Plan** (``export_baked.plan``). For each exported mesh object with a binding:
  if its slots already hold the baked material (Use Baked Material), the export
  writes it as it is. If the digest still matches, every slot is written with
  the baked material. Otherwise the object is **stale** and keeps its own
  materials, and the export says so. Stale maps never ship silently. The binding
  also holds the digest without the AO reach, so when only that part changed
  the object is listed in ``nearby`` too and the export says something near it
  changed, which its baked AO saw. An object with no binding costs one property
  read. Each binding records the digest's scheme (``ANGELO_PG_baked.scheme``,
  ``export_baked.SCHEME``: 1 from 1.0.10, which reads the pixels a bake copies
  and each image's resolved path). A stale binding of an earlier scheme was made
  before that change, so the plan lists it in ``updated`` and the export says so
  once for all of them (``baked_stale_update``: "Baked before this update:
  ..."), instead of saying each changed (1.0.10 also reads the AO's reach anew,
  so this comes before ``nearby``). A binding of an earlier scheme that a plan
  finds current is recorded at ``SCHEME`` after the plan
  (``export_baked._record``, a timer writing the ID property when the digest is
  still the one verified, so no depsgraph update and no preview export), so a
  later change is said as an edit. The ``stale`` list the model reads is
  unchanged; the findings carry the one ``baked_stale_update`` line in place of
  those objects' own. A stored path's spelling is no input: an image the bake
  opens from disk, and a node's external file (an IES or script file: for a
  linked tree both beside the open file, where Cycles 5.2 opens it from its
  inlined, library-less copy, and beside the library,
  ``blend_file_paths.node_file_places``), are read by the absolute path they
  resolve to, so Make Paths Relative or Absolute and a save's relative remap
  keep a binding current, and a relative path that names another file once the
  .blend moves does not. An image a bake copies from memory (packed, generated,
  edited) has no path in the digest: its pixels are what is read, wherever the
  project is.
* **Where it applies.** The web export, the live web preview and
  ``angelo_web_export`` (``baked_materials``, on by default; the File > Export >
  Web dialog's Baked Materials) report ``baked`` (``used``, ``stale``) and the
  findings ``baked_used``, ``baked_stale``, ``baked_stale_nearby`` and
  ``baked_stale_update``. The engine link's live scene and its glTF write-back
  always use it; a save with a stale object sends a ``baked_stale``,
  ``baked_stale_nearby`` or ``baked_stale_update`` status that the engine's
  editor shows. In this session the
  glTF exporter's ``gather_mesh_materials_hook`` (a hook Angelo adds to
  ``io_scene_gltf2``'s ``nodes.py``) swaps the materials it writes for that
  object's mesh only; a mesh shared with an unbound object is written twice,
  once per set of materials. The write-back runs in a disposable background
  Angelo (``engine_link_writeback``), which assigns the baked material to the
  mesh slots of its own copy (a mesh shared with another object is copied
  first) before the glTF export: an object-linked slot would not reach the
  exporter, which reads a modified mesh's own materials.
* **Not covered.** FBX write-backs (Unity ``.fbx``) keep the original materials:
  Unity's FBX importer can't read an ORM or mask map from an FBX material, so
  that needs an engine-side binding (a follow-up). USD and Alembic exports, the
  person's own File > Export glTF and the team library's model upload keep
  their materials, and so do Angelo's FBX exports (no material substitution).
  A bound object made by a ``BAKE_MAPS`` run before this binding existed is not
  bound; bake again. Instances read as the viewport makes them: a member of an
  instanced collection that is disabled in viewports is left out of the
  viewport's instances (Blender's own collection-instance rule) though a render
  shows it, so an edit to such a member alone isn't seen. Without the native
  reader (a build that lacks ``_bpy._angelo_digest``) an image Cycles copies
  from memory reads as stale unless it is a still image of one buffer (read
  through ``Image.pixels``), and hidden objects read as the viewport's
  depsgraph holds them (their own geometry, no instances). A binding made
  before 1.0.10 whose bake read an image Cycles copies (packed, a movie, a UDIM
  image with a generated tile, unsaved edits) reads as stale once: its digest
  held that image's packed bytes or files, not the pixels; bake again.
  Pixels a read decodes are hashed as Blender holds them, so two things can
  read as stale once though a bake would barely differ (never the reverse): an
  image a Geometry Nodes or texture node also reads gains a float copy of its
  pixels in place (``IMB_float_from_byte``), which Cycles then copies instead of
  the bytes; and a binding opened on another platform or Blender version, whose
  colour management or movie decoder may round differently.
  The digest also records how an image's pixels are held: in a file, as a buffer
  held in memory, packed, or generated. So when the source a bake read changes
  how it is held or stored while its pixels stay the same, it reads as a change
  once (never the reverse): a painted image that is then saved, a file rewritten
  with the same pixels, or packing or unpacking the image.

**Cost.** Measured 2026-11-02 on Mac 1 (M4 Pro, macOS, background Angelo), rc108
binary b59129e3eb2 with the base add-on (ccfe921bb52, A) and with this one (B),
four A/B pairs of 15 timed exports after 3 untimed, a scene of 200 spheres
(105,600 triangles) with procedural materials and nothing bound: the web
export's median was 171.6 ms (A) and 170.2 ms (B), pair medians 170.1-173.6 and
169.5-176.7; the engine link's live export 129.6 ms and 128.5 ms (127.5-131.1
and 126.7-133.8). So an export with nothing baked costs nothing measurable.
Re-measured 2026-11-03 after the digest grew to cover everything a bake reads
(same binary and scene, each bound object bound as a packed preset binds it, so
its digest reads every neighbour within the 10 m AO reach: here up to all 199;
load average about 8, four cores busy with another session's processes):
nothing bound, the web export's median was 184.4 ms (A) and 182.1 ms (B), pair
medians 174.8-187.8 and 177.3-184.4, and the live export 138.9 ms and 136.5 ms
(134.5-142.8 and 133.7-138.9). With 20 bound (two runs), 214.1 and 213.2 ms
(web) and 182.5 and 185.8 ms (live); with all 200 bound, 408.5 and 408.8 ms
(web) and 316.7 and 314.6 ms (live). ``plan`` alone, the digests, took 17.8 ms
for 20 bound objects and 49.4 ms for 200; the rest is the exporter writing a
baked material per object (200 distinct materials instead of 12).
Unsaved pixels: 1.0.9 copied the first tile into Python as floats and hashed it,
195 ms for one 4K byte tile (Mac 1, stock Blender 5.2, background, median of
three); XXH3-128 over a tile as stored, the native reader's hash, takes 1.5 ms
for a 4K byte tile and 5.7 ms for a 4K float tile (Blender's bundled xxhash at
-O2, best of seven), so every tile of a four-tile 4K image costs less than one
tile did. Objects hidden in the viewport cost their own instance lists, and one
disabled in viewports an evaluation of its own per export (only with a bound
object that bakes AO, or one that reads it); ``test_blender_baked_export_hidden``
records both in the built app (``cost``).

Held pixels (1.0.10, untimed on Mac 2 under another session's load, load average
31-126; the 1.0.10 builds of this change, f1f45b62f49 and 7725888f1a6, with the
1.0.10 add-on before it and with this one; median of five ``export_baked.plan`` calls, which take the
same digest a bind does): 20 packed 4K PNGs read 1.3-1.6 s before (Python copied
and hashed every packed file's bytes) and now 52-72 ms while held, 41-59 ms while
held nowhere once remembered, and 1.2-1.8 s on the first export that decodes them
(after a reopen, or once a bake or render freed them; Cycles decodes them the
same way); one packed 8K PNG 281-337 ms before, now 9-12 ms, 6-9 ms and
258-335 ms. A UDIM set of ten 4K files reads 0.4-1.2 ms either way (file times,
as before); with one generated 4K tile (Cycles then copies every tile) 25-31 ms
held, 0.5-0.6 ms remembered and 685-853 ms decoded once. 20 4K files read 3-8 ms either way.
A read keeps nothing it loaded: it drops each buffer once hashed. An image held
only in part (some tiles) decodes the others on each read.

Validation: ``test_native_web_export`` (findings), ``test_native_engine_link_state``
(save plan, stale status, FBX untouched), ``test_native_engine_link_writeback``
(the child's assignment); ``test_blender_baked_export`` (real Blender: binding,
digest unchanged by a bake's own nodes, stale on a mesh, UV and material edit,
the .glb's materials, ORM shared by occlusion, a shared mesh, Undo and the
person's slots unchanged, held-out kits); ``test_blender_baked_export_stale``
(one edit at a time against a bound target, each expected answer from what the
edit does: every input above stale, selection, renaming and moves out of reach
current; placement-reading nodes, an instance scatter, high-to-low sources and
cage, and a real high-to-low bake; given scene files run the same battery);
``test_blender_baked_export_hidden`` (hiding or disabling an instancer, a
collection instance, a modified neighbour and a high-to-low source in the
viewport stays current, an edit to what each shows while hidden is stale,
render visibility and Show Instancer for renders count, unsaved paint on each
UDIM tile is stale; its stand-in twin is ``test_native_baked_digest_hidden``);
``test_blender_baked_export_buffers`` (real bakes: a binding is current exactly
when a bake now reads the bound bake's pixels, across a Reload and a save and
reopen, for an image packed after its file was saved over, a UDIM image with a
generated tile, unsaved edits, and plain, packed and generated images; its
stand-in twin, ``test_native_baked_digest_buffers``, adds a movie and a buffer
evicted under memory pressure, and holds the rule to Cycles' source);
``test_blender_image_read_files`` (a sequence frame's file or a view's file
saved again and reloaded is stale, another frame's is not, and the file and
frame names equal Blender's ``Image.filepath_from_user`` and image user; its
stand-in twins are ``test_native_baked_digest_frames`` and
``test_native_image_read_files``);
``test_blender_baked_export_shading`` (every shader node type's writable
properties, inner values and socket values, one edit at a time, each stale;
added ramp stops and curve points, a group's inner value, script text and
file, the active output; display-only edits current);
``test_blender_evaluation_repeatable`` (two meshes under 25 modifier and
geometry-node evaluators, re-evaluated with the heap churned between rounds,
hash the same every round); the engine proofs are in
`Baked materials in each engine`_.

Baked materials in each engine
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``tests/python/angelo_agent/baked_export_e2e/run.py`` proves that a baked set
arrives as a working material through each engine's own importer, from files
Angelo's own writers made: the DEV and HELD_OUT targets of
``test_blender_baked_export`` (a box with a noise material, a bevelled
cylinder with Voronoi and a subdivided sphere with a metallic, emissive wave),
baked with the glTF packing, plus an unbound twin sharing the box's mesh.
``link.glb`` comes from the engine link's background write-back and ``web.glb``
from the web export. Each target must carry base colour, metallic-roughness,
occlusion from the same ORM image and a normal map; the twin must keep its own
material. Run on 2026-11-02, macOS arm64 (M4 Pro), rc108 binary b59129e3eb2
with this branch's add-on:

=======================================  ===========================================================================
Engine and importer                      Result (every target, and the twin)
=======================================  ===========================================================================
Godot 4.7.2 and 4.4.1, glTF importer     ``StandardMaterial3D``: albedo, roughness (G), metallic (B) and AO (R) read
                                         one ORM texture; normal; emission on the sphere. Pass.
Unity 6000.5.6f1, glTFast 6.20.0         Built-in ``glTF/PbrMetallicRoughness`` and URP
                                         ``Shader Graphs/glTF-pbrMetallicRoughness``: base colour, metallic-roughness
                                         and occlusion (the same texture), normal. Pass.
Unreal 5.8.2, Interchange (.glb)         An instance of ``MI_Default_Opaque_DS``: ``BaseColorTexture``,
                                         ``NormalTexture`` (``flip_green_channel`` on), and one ORM texture bound to
                                         ``OcclusionTexture`` and ``MetallicRoughnessTexture``. Pass.
three.js r185 (the web preview's build)  ``MeshStandardMaterial``: ``map``, ``roughnessMap``, ``metalnessMap`` and
                                         ``aoMap`` from one image, ``normalMap``. Pass.
=======================================  ===========================================================================

The same run on held-out kit models, never used while building this: five
models of Kenney's Starter Kit 3D Platformer (CC0; a six-part rigged character,
a flag, a coin, a round grass platform and a brick), each mesh baked from its
own materials (base colour from the kit's colour map, no normal input, so no
normal map), plus a twin: all 11 objects pass in every engine above (Unreal
imports the character's parts as skeletal meshes, each slot holding its baked
material). The renders (Godot, Unity Built-in, three.js) are written beside the
reports; Unity's URP render doesn't come out in batch mode (the material check
passes). **Packing.** Blender's glTF exporter writes a baked set's files as they
are: measured, the Unreal preset's DirectX normal file is written byte for byte
as the glTF normal map, and the Unity preset's mask map is written as
metallic-roughness with smoothness where roughness belongs (correlation -1.0
with the true roughness). Every glTF reader takes the normal as OpenGL, and
Unreal's flips it once more, so only the GLTF, ORM and SEPARATE packings are
used at export. For an engine reading .glb, bake with the glTF packing.
**Not covered:** Unity ``.fbx`` assets (the write-back keeps their original
materials): Unity's FBX importer can't bind a mask or ORM map, so this needs
the Unity package to bind the set per render pipeline (a follow-up). The
glTFast package and its dependencies came from a local package cache (the run
never downloads one); Unity 6.5 ships Mathematics and Collections itself.

Fluid bakes
-----------

``BAKE_SIMULATION`` whose ``target`` is a Mantaflow domain (smoke, fire or
liquid) bakes it as Blender's own job (``job_fluid``). Mantaflow is compiled into
the release builds (``WITH_MOD_FLUID``) and out of the development build.

* **Why a job.** Blender's Bake button invokes ``fluid.bake_all`` and the bake runs
  as a window-manager job (``WM_JOB_TYPE_OBJECT_SIM_FLUID``, owned by the Scene)
  with the interface locked; a script's ``bpy.ops.fluid.bake_all()`` (the
  operator's ``exec``) bakes synchronously on the main thread: the app does not
  redraw and nothing stops it until the last frame.
* **Stopping.** The fluid job checks only ``G.is_break`` (Escape, Pause Bake),
  never its own stop flag, so the stock status bar's job Cancel does not stop it.
  ``_angelo_jobs.stop`` sets ``G.is_break`` for the ``FLUID`` type, as for the
  texture bake.
* **Always to disk, in the job's folder.** A domain caches to the directory it
  names, so ``output`` (a new workspace folder) is required and the file must be
  saved with the chat's workspace as its folder, as for a disk-cached simulation
  bake. While it runs the domain's directory is ``<staging>/<modifier>``. When a
  file exists for every frame of every cache the domain writes (data, and noise,
  mesh, secondary particles or guiding when enabled; any name Mantaflow itself
  accepts when it reads a frame, ``job_fluid_plan.missing``) the folder is
  published and the domain reads it by ``//<output>/<modifier>``. A domain in
  Replay (Blender's default, which simulates during playback and is not a bake)
  becomes All, so the baked cache is what plays; the approval says so. A domain a
  script left without a cache folder (Blender's Replay would write its frames
  beside the app's working directory) gets the published one, and the approval
  says that too.
* **The domain's state, never through RNA.** Setting a domain's cache type through
  RNA frees its cache, deleting the files in whatever directory it names then
  (``rna_Fluid_domain_data_reset``), and its baked flags and pause frames cannot be
  set from Python. The job reads and writes them directly
  (``_angelo_jobs.fluid_state`` / ``fluid_state_set``, which also frees the solver
  in memory, never a file, and re-evaluates the domain as a side effect: a user-edit
  tag would invalidate its point cache, and Blender frees an invalidated Replay
  cache at the start frame), keeps the person's state on the domain while it runs
  (``_angelo_fluid_restore``, with the .blend it was relative to; a file saved
  meanwhile is put back when it is next opened, a malformed tag is dropped) and
  puts it back exactly on every outcome but a finished bake, a failed publication
  included, with the scene frame a stopped bake leaves. Nothing of the person's
  own cache is written or deleted: after a cancel it is still on disk and read;
  after a finished bake it stays on disk, unreferenced, and the approval says so.
* **Before it starts** (and again when a queued job starts): a domain of this
  file, evaluated in the viewport, with no fluid bake already running in the
  scene, a size on every axis (its mesh times its scale, as Blender lays its grid)
  and at least one flow that adds fluid of its kind (inflow or geometry, enabled in
  the viewport, in the domain's flow collection when it names one; flows outside
  the domain's bounds are named); a folder name Mantaflow would not rewrite (it
  replaces ``< > : " | ? *`` and control characters, and on Windows reserved names,
  before writing: ``BLI_path_make_safe``; a ``\`` in a POSIX name is refused too)
  and a cache path of at most 700 bytes (Blender cuts it at 768); frames within
  the job bounds; no more files than a publication walks (20,000 less a margin;
  per frame a config file, one file per grid cache with OpenVDB or up to one a grid
  with Uni, and a liquid mesh's file plus its speed vectors); the memory its grid
  needs (an upper-bound estimate from its cells, noise and particles) within the
  computer's; at least 2 GiB free. The approval
  states the grid, the voxel size, frames, caches, the memory and disk estimates
  and the free space.
* **While it runs** the bytes per frame actually written are measured every 5 s;
  when the frames left would not fit with 2 GiB to spare, the job stops itself and
  fails with that reason (``disk_needed_gib``, ``disk_free_gib``), publishing
  nothing and putting the domain back; it stops the same way when the files
  written approach the publication bound.
* **Whole means whole.** A non-empty file for every frame of every cache, and no
  error reported by Blender's bake (``fluid_state``'s ``error``, then
  ``blender_error`` in the receipt). Escape or Pause Bake in Blender ends the job
  as cancelled ("stopped in Blender"), told apart from a failure by the pause
  frame. ``G.is_break`` is global: a stop also stops any other job of the person's
  that checks it, as Escape does in Blender.
* **What the agent reads.** The receipt has ``objects``, ``caches`` and one output
  ``{file: <modifier folder>, cache: <modifier>, name: <domain>, frames}``; a
  failed bake's ``missing`` names the frames per cache. A physics bake refused for
  having no point caches names the scene's fluid domains and this kind.

Validation: ``test_blender_release_features`` bakes a smoke and a liquid domain
headless and reads both back from their disk caches. ``test_blender_mantaflow``
(GUI) bakes smoke the way the Bake button does and checks the main thread, the
progress, the files, the frames, the viewport and Pause Bake. ``test_blender_fluid_jobs``
(GUI) covers the job: refusals, publication and the relative path (also after
reopening), Replay to All, a cancel through ``_angelo_jobs.stop`` within the stop
bound with the state and an earlier cache put back exactly, a file saved mid-bake,
and the disk guard. ``test_native_job_fluid_plan`` checks the grid against
Blender's formula, the estimates, the frame names, the file bound, the disk
outlook, the path rule and the approval text.

Taken names
-----------

A job never moves, renames or replaces a file. When its output's name is taken,
by anything (a person's file, an earlier job's output, a file another program
writes while the job runs), the job writes under the next free name instead,
and that is never a refusal (``job_output_names``): ``<name>-<job>`` for a
folder, ``<stem>-<job><suffix>`` for a lone file, and a new ``<stem>-<job>``
folder that a file with dependencies (a USD export's textures) moves into
whole, so its relative references resolve; then ``-2``, ``-3`` ... up to 64
names, past which nothing is published. A taken name is not an error because
the usual cause is ordinary work: re-rendering a still after a fix, under the
name the person asked for, would otherwise end the turn with "already exists"
or lead the agent to delete the earlier file. Nothing is replaced, not even a
chat's own earlier output (`Limits`_).

* **Said before it runs.** When the requested name is taken at approval, the
  card says so and where the output goes ("<path> already exists and is never
  overwritten; this job writes <name> instead"); when a name a USD export
  writes beside its file is taken (its ``textures`` or ``volumes`` folder), it
  names the folder the set goes to. The card reserves the job's ID, so two
  cards pending at once never name the same path, and the dispatch keeps its
  choice: a name the card called taken is never written, even if freed before
  the click. That is shown only, never compared at the click
  (``job_host.Precondition``), so a name taken or freed meanwhile never refuses
  the approval; a name taken after the card goes to the next free one. The
  start result's ``output`` is where it writes (``requested`` the one asked
  for, and the note says why), ``if_taken`` the next free name after it, and
  its card and jobs block name that path while it runs. A set (a USD export)
  falls back to a folder whatever it holds, and an Alembic export is one file.
  Every name taken (64, the job's ID in 63) is refused at admission, as is a
  name longer than the file system allows; candidates stay within 255 bytes,
  and a link at the name is a taken name, never followed (a hidden or private
  name never an output).
* **Said if Angelo closes while it publishes.** Before the first link of a
  publication that takes more than one, its record says where it goes, so the
  next start says "Angelo closed while this job was publishing its output,
  which may be unfinished", with that path, instead of "Nothing was published".
* **Never overwritten, whatever appears meanwhile.** Publication creates each
  name with a call that fails on an existing one (a new folder, a new hard link
  through the held handles) and tries the names in order, so a file that
  appears between approval and publication, or during it, is never
  overwritten: the output takes the next free name. A set whose name, or one
  of its files' names, appears while it is published takes back what it made
  (only entries still the ones it made, by device and file ID) and moves whole
  into the next free folder.
* **Named in the result.** The jobs block and the receipt's ``output`` name the
  path the output has, and the card's Open opens it.

``test_native_job_free_names.py`` pins each rule on real files, on POSIX and on
the Windows handle backend (``fake_nt_files``); ``windows_ntfs_checks.py`` has
the collisions, case-insensitive ones included, on a real NTFS volume.

Looks
-----

``angelo_view`` with RENDERED shading (``agent_execution.rst``, "Rendered
looks") renders the scene camera through this manager under the internal kind
``job_spec.PREVIEW``. It is not a kind of ``angelo_job_start`` and differs from
a job where a look must: it needs no approval (a scene whose render would run
add-on or script Python, or render other scenes through its Sequencer, gets
no look; see "Sequencer scene strips and extension code"), its tool call waits for it and
is answered with the image, its time budget ends it once it has samples to
show (a partial picture), its output is one PNG in the conversation's private
folder (no workspace staging), and when it ends its record is dropped, with no
chat notice, status-bar entry or jobs-block entry. A look of a ``region`` is
admitted and recorded for the pixels of that part, and sets Blender's render
region for the job. It is a job where safety needs
it: one runs at a time (a look is refused while a job runs, and a job started
while a look renders waits with ``queue=true``), the guard refuses scene edits
meanwhile, its settings are recorded on the scene and restored (also from a
file saved meanwhile), a file load interrupts it, and its card and the status
bar show progress and Cancel. A look left by a crash is dropped at the next
start, after its settings were restored.

Model-visible bytes
-------------------

The job tools were introduced as toolset 34 and extended in toolset 38
(``agent_integration.rst``, "Toolset 38"), which changes only what a model reads
on demand. Toolset 34's cost against toolset 33 (compact JSON): Claude plan
schema +39 B (their deferred names), Claude instructions +97 B (one sentence),
Codex plan instructions +114 B, Codex plan output schema +19 B, Codex dynamic
tools +2,020 B (deferred: request bytes, not prompt bytes, since Codex sends a
model no deferred declaration), voice dynamic tools +1,976 B and
instructions +97 B; one lookup of both tools costs 3,121 B.
The full table and the signed-out figures are in ``agent_integration.rst``,
"Toolset 34". ``strict_problems`` finds nothing in the Codex output schema of
either variant or in the strict forms of the two tool schemas.

Toolset 38 against toolset 37: Claude's instructions, a Codex thread's plan
instructions and its output schema are byte-identical.
``angelo_job_start``'s declaration grows by 628 B (five properties, one
sentence) and ``JOB_GUIDANCE`` by 761 B, so one lookup of both tools costs
4,520 B instead of 3,121 B; Codex's deferred dynamic tools grow by 564 B
(request bytes) and a voice thread's by 628 B. Showing one output adds
``angelo_view``'s ``file``: 25 B in Claude's plan schema and 212 B in the view
tool's declaration (``agent_integration.rst``, "Toolset 38"). Each finished
job with several outputs also adds its ``outputs`` to one jobs block, once:
about 60 to 110 B an output, at most 24 outputs.

Stereo, multi-view and File Output renders
------------------------------------------

Stereoscopy and compositor File Output nodes write files beyond the render's
own image, the nodes at paths stored in the scene. A job may write only inside
its output and must say what it will write, so it plans every file before it
starts (``job_render_scene.Plan``, ``job_render_outputs.plan``):

* the render's own image: one file per enabled view (Blender appends the view's
  file suffix, also for a single view), or one file for the frame when the
  format combines the views (anaglyph or side by side; a multi-view EXR, kept
  when the person's own format is one and the job writes EXR);
* one file per linked item of every unmuted File Output node, in the scene's
  compositor and in the node groups it uses, per view when the item's format
  keeps views apart; a multi-layer node writes one file holding its items.
  From Blender 5.3 the compositor is a stack of effects: every effect enabled
  for render counts, not only the active one that ``compositing_node_group``
  names (``compositor_stack.render_trees``).

Every output that keeps views apart checks the view suffixes for unsafe path
characters and duplicates, including individual File Output items and
multi-layer nodes when the main render combines its views. Unused suffixes
on combined outputs and unlinked items do not constrain those valid outputs.
The complete output plan also requires distinct names ignoring case and Unicode
composition, including
Unicode casefold aliases. This portable naming constraint prevents an item or
view from overwriting another on supported case-insensitive filesystems. A
refusal names the two conflicting file patterns and asks for distinct item
names or view suffixes; no output kind or image format is removed.

The job names all of them itself, so no stored path or name template is used:
``frame_<frame><view suffix>`` for the image (or the job's frame name, `Deliverables`_) and, for a node, a folder named
after it holding ``<item><frame><view suffix>`` (``layers<frame>`` for a
multi-layer node). While the job runs, the render path, the image format with
its view format, and each node's directory, file name and file extension point
into the staging folder; they are RNA paths from the scene, recorded with the
job's other settings and restored exactly on success, cancel and failure, and
from a file saved meanwhile. Blender expands ``{variables}`` in output paths
and writes nothing for a path it cannot expand, so the job writes its own paths
with their braces doubled: a workspace folder may have braces in its name.

The approval lists every planned file with its view, node and item. When the
render ends, what was written is sorted against the plan
(``job_render_outputs.sort_files``): a file the plan does not name fails the job
and publishes nothing; a frame counts as finished when its own image files
exist, which Blender writes last, and an unfinished frame's File Output files
are removed before publishing, so a cancelled animation keeps whole frames of
every output. Blender writes a File Output item only when its input is an image;
an item fed one colour is planned, listed and then reported in ``missing``
rather than invented. A still that writes several files publishes a folder
named like the still without its file suffix; the start result, the card and the
jobs block name that folder. A queued job is approved for the files planned
then: if the views or nodes changed before it starts, it is refused.

A scene set to write a video offers no still format until its media type
changes, so a job sets the media type too and restores it with the colour depth
and mode a format change alters. A subclass without an output folder of its own
keeps the two refusals: it has nowhere to send those files.

Keeping frames after a crash
----------------------------

Stock Blender writes each frame into the output folder as it finishes, so a
quit or crash keeps every finished frame. A job writes into its hidden staging
folder and publishes at the end, and used to remove that folder at the next
start: a crash at hour 9 of a 10-hour render lost every frame (VFX audit A1,
2026-10-21). Now nothing a render finished is removed by a quit, a crash, a file
load, a full disk or a failure while publishing (``job_recovery``):

* **What is saved.** When an animation render starts, its record keeps, locally
  and never for a model, ``detail["recovery"]``: the workspace root, the output,
  the plan of files (``job_render_outputs``), the frame range, and the .blend
  file and scene it renders.
* **At the next start** (``job_ui._reconcile``), or once the next document is
  open after a file load, each animation render a previous run left with a
  staging folder is reopened through held, no-follow handles: only the folder
  named for the job and carrying its marker, reached without a link. A frame is
  kept when every file of the render's own image is there, planned, a regular
  file with no other name, and whole; its File Output files go with it. Kept
  frames are published as the job's output, under its own name or the next free
  one, never over anything; the record becomes ``interrupted`` with ``kept``
  (``12/120 frames``), ``frames_kept``, ``files``, ``torn`` and a note. The
  staging folder is removed only after every kept file is published.
* **Whole, not just present.** Blender writes each frame straight to its final
  name (no temporary name), and a failed write only stops the animation, so a
  crash or a full disk mid-write leaves a torn file under the frame's real name.
  ``job_frame_check`` reads it: PNG must end with IEND, JPEG with EOI, OpenEXR
  must have every chunk offset filled in (OpenEXR writes them as zeros and fills
  them when it closes the file) and its last chunk inside the file; scanline and
  tiled, single and multipart (multilayer, multi-view) files are read. Another
  format, or an OpenEXR header larger than the 1 MiB read of it, cannot be
  checked; the frame being written when the render ended early (the last
  finished one) is then dropped, since only it can be torn. The same
  check runs when a render ends normally, so a frame a full disk tore is never
  published as whole (``failed``, "Blender stopped while writing a frame").
* **Safe to repeat.** The name a publication goes to is saved on the record
  before its folder is made (``recover_into``; a save that fails stops it before
  anything is made); a crash or a full disk during it leaves what was linked,
  keeps the staging folder, and the next start links the rest into the same
  folder (a folder made just before a crash is reused; a name already there is
  the same file or is left as it is). The staging folder is removed only after
  every kept file is published, its marker last, so a crash midway still leaves
  a folder the next start knows as the job's. Starting twice changes nothing.
* **A render's own end never removes a finished frame either.** It publishes
  only the plan's whole frames, whatever else the folder holds: a stray file
  (Finder's ``.DS_Store``, an AppleDouble ``._`` file) is left out and named in
  ``unexpected``, and no longer fails the render; there is no walk budget, so a
  long render with File Output items publishes whole. A file-system error, every
  name taken, a finish that raises, or a folder on the way moved or replaced by a
  link keeps the staging folder (``failed``, "kept for the next start"); a
  folder moved inside the workspace is followed (the held folder's current path)
  and its frames are published where it went, at once. Only a still keeps the
  old rule that an unplanned file publishes nothing.
* **Not reachable is not gone.** When the folders down to the staging folder
  cannot be walked at a start (a drive not connected, a folder moved, a link on
  the way, a marker or an earlier attempt's folder that can't be read), the
  record keeps it and says so; a later start publishes it.
* **Unreadable is not missing or torn** (release audit of 1.0.4/1.0.5: a
  transient EIO or EACCES on the staging folder's listing, a frame's metadata or
  its open made recovery find no frame and remove the folder). Every check raises
  ``OSError`` for anything but a name that is not there or a link
  (``job_recovery_read``); recovery and a render's own end then publish and
  remove nothing, keep the staging folder and say why (``UNREAD``: "some of its
  files couldn't be read now"); the next start tries again. A
  folder without the job's marker, or one that is gone while its folder is
  there, is never touched. A record on disk is data: its frame range and plan
  are bounded like a job's, and it never publishes into a staging folder.
* **Records from 1.0.3** have no saved plan: their plain ``frame_<n>`` frames are
  kept; a folder holding anything else (views, File Output items) is left
  exactly as it was, and the receipt says so.
* **Rendering the rest.** The card of a render whose output lacks frames shows
  "Angelo closed during the render · 12 of 120 frames rendered" and a "Render
  the 108 missing frames" button. The person's click is the approval (as F12
  is): it starts a render job of the first to the last missing frame with the
  original request's format, resolution, samples and time budget, queued behind
  a running job, and publishes into the same folder, linking only names that are
  free (``job_recovery.publish``). It is disabled, with the reason on hover,
  while the file or scene that rendered it is not the one open, for an unsaved
  file, and while the rest is rendering; it is refused, with the reason on the
  card, when the scene would now write other files (views or File Output nodes
  changed). The original card then shows the new job; its jobs-block entry has
  ``resumes`` and, when it ends, ``sequence`` (``120/120 frames``). The agent
  has no resume field yet (it would change the tool schema).

``test_native_job_recovery.py`` pins each rule on real files, on POSIX and on the
Windows handle backend; ``test_blender_long_jobs`` reconciles a crash in the
running app.

Video output
------------

``format: MP4`` (``RENDER_ANIMATION`` only) writes an H.264 MP4 of the
animation. The render itself writes PNG frames exactly as format PNG does:
each named before the job starts, checked whole, kept after a Cancel, a quit or
a crash, its missing frames renderable later. Only once Blender's render job
has ended with every frame whole does ``job_render_video.begin`` start a child
Angelo (``--background --factory-startup --disable-autoexec --offline-mode``,
``video_encode_child.py``) that loads the frames as one image strip in a new
scene of its own and renders that scene with Blender's own FFmpeg: MPEG-4
container, H.264, high quality, no audio, the frames' size rounded down to even
sides (4:2:0 needs them), at the scene's frame rate with the frame step folded
in (every second frame lasts two scene frames). The frames are display-referred
already, so the child shows them as they are (Standard view, sRGB in and out):
in a 24-frame check on the 1.0.7 release build the MP4's first frame differed
from its PNG by a mean of 1.5/255, codec loss only. The child's output goes to
a temporary file, never a pipe that could fill; it starts in under five
seconds.

Before the child starts, the job puts the person's render settings back
(``EncodePhase.restore_now``): the child reads only the staged frames, so an
F12, a viewport render or an agent edit during the encode meets the person's
own scene, never the job's engine, size or a path into staging. While the
child runs, ``RenderRunner.poll`` keeps the job running (progress just under
100%, no ETA, the card says it is making the MP4, the jobs block says
``phase``); Cancel, the time budget (which also counts the encode), a moved
output folder and a closing document end the child, and a render the time
budget stopped is never encoded. Ending the child never waits on it: the stop
asks it to end and returns, and a timer (``reap``) kills it five seconds later
if it has not ended, so Cancel or a closing document never holds the
interface. Its staging folder outlives it: a stopped job keeps polling (shown
as stopping) until the child has ended, a discarded job's folder is removed
only then, and the frames a closing document kept, or a finish that found the
child still running, are published once it has (``writing``,
``job_ui._keep_pending``). Quitting ends a running child (``atexit``, a
one-second grace for all of them, then a kill), and the child ends itself at
its next frame once its parent is gone (a crash), so no encoder outlives the app. The job's end publishes the MP4 into the animation's
folder, named after that folder (``<output>.mp4``; never a File Output node's
folder name), only when the child exited cleanly, printed the file it wrote and
the file is a complete MP4 (``mp4_whole``: ``ftyp`` first, top-level boxes that
fill the file exactly, a ``moov`` and an ``mdat``). Otherwise the frames are
published all the same, the job ends ``failed`` with "Every frame was rendered
and published, but Angelo could not make the MP4 from them", and
``video_error`` says why. The receipt names the video (``video``). A stopped
render publishes its frames with ``video_error`` saying why there is none. A
resumed render writes the missing frames as PNG frames in the start's engine
(``job_resume.resume_request``) and makes no video; frames a restart recovers
are published without one. A partial MP4 left in staging is removed with it
and never reported as a stray file, also by a restart's recovery (its name is
in the recovery facts).

Why afterwards, and not a render straight to a movie file: a movie written by
the render is one file that is unreadable until its last frame, so a stop at
frame 900 of 1,000 would keep nothing, and none of the per-frame guarantees
above would hold. Refused at admission: a build without FFmpeg (the development
build, ``blender_lite.cmake``; release builds use ``blender_release.cmake``,
and the Windows release script requires ``WITH_CODEC_FFMPEG``), and a render
with more than one picture per frame (Stereoscopy with individual views). The
approval adds "Also makes <name>.mp4, an H.264 video of the frames".

Shots from the camera
---------------------

Make Video from This Shot and Video from This Camera Move (the Render menu,
View > Cameras, and chat bar :menuselection:`+ --> Create --> Video --> Make Video from This Shot` and
:menuselection:`+ --> Create --> Video --> Video from This Camera Move`; one operator,
``angelo.shot_to_video``, with ``mode`` FRAMES or MOTION) render the active
camera's shot as the files a video model takes (``shot_capture``), all real
renders through the job manager, never a viewport drawn for a scene no window
shows:

* ``first`` and ``last`` (FRAMES): stills of the scene's first and last frame
  in EEVEE, at the video's aspect (16:9, 9:16, 1:1, 4:3, 3:4, 21:9) with 720
  pixels on the short side by default: image-to-video's first and last frame;
* ``motion`` (MOTION): the frame range in Workbench at 480 pixels, as a format
  MP4 animation: the camera's move, a reference video for reference-to-video.

The click needs no dialog (``shot_capture_ui.settings``: aspect and size). It
is the approval, as F12 is (a resumed render is the precedent): each part is a
queued job with progress and Cancel on the chat's card, the render settings it
changes (the engine among them) are put back, and its files are published in
the chat's file workspace under ``shots/<camera>-<time>/``. The engine is a
host-only request field: the validator refuses it from the agent, which
chooses an engine with ``property_set`` and renders with ``angelo_job_start``.
With its own engine a part's facts state that engine's sample count in the
scene; a view layer's own sample count (set for the scene's engine) still
applies to it, unmeasured. A still that writes several files (Stereoscopy,
File Output nodes) is handed on as its main picture.

Each part's card is headed in the person's words ("Capturing the first frame",
"Capturing the last frame", "Recording the camera move": ``shot_capture.JOB_TITLES``
through ``job_chat.label_job``, display only; the job record is unchanged).
When every part has ended (``shot_capture.job_ended``, after the part's own
chat row), a "Your shot is ready" card names the camera (never the workspace
folder) with an **Open Video tab** button (the notice's ``open_studio``, drawn by
``chat_rows``; a host-only notice, never sent to a model), one row per missing
part says why, and the shot opens in Media Studio's Video tab
(``studio_video_ui.show_shot``: the frames, or the move as its reference
video) with the shot's aspect chosen there (``choose_options``). Nothing is
sent to a model or billed until the person confirms Generate. A build without
the Video tab adds the frames to Media Studio's library instead. The click's
callback and every receiver in ``shot_capture.receivers`` hear the shot.

The Video tab's own "From the current camera" entry renders one frame through
``shot_capture_ui.camera_source(which, aspect, deliver)``, bound with the tab's
``set_camera_source``: it queues only that frame (``start(parts=(which,),
broadcast=False)``), returns at once, and calls ``deliver(path)`` or
``deliver(None, reason)`` (an ``n_`` sentence the tab shows) on the main thread
when the job ends. ``which`` is ``first`` or ``last``; a last frame's aspect is
"" (the first frame decides the shape), so it takes the aspect the last first
frame used. A one-frame scene has no move: asking only for ``motion`` is
refused, and its last frame is its first.

The Video tab shows what is attached as pictures (``studio_media_tiles``, the
same tiles as every tab's reference images): the first and last frame side by
side, the camera move as its first frame with a play mark and its length, each
labelled beneath with a remove mark in its corner. Under a camera move one line
says how it relates to a first frame (the move guides the motion; a first frame
replaces it, since frames and references don't mix), and the add button reads
"Use a first frame instead…". A camera move counts as an input: Generate is the
primary button with its price as soon as a connected model can take it.

A tile never does picture work while it draws (``studio_tile_previews``). A draw
asks for a ready texture and, the first time, queues the file; a main-thread
timer prepares queued files within a 10 ms budget per tick (one file always
completes, so one 1280x720 picture can take one tick of about 20-30 ms): it
loads a private image (removed at once), reads its stored pixels (Non-Color, drawn
with the ``IMAGE`` shader), shrinks them with an area filter to at most 384
pixels a side, a movie's first frame included, and uploads them. Kept textures
are bounded by 24 MiB of GPU memory, least recently drawn first; a file that
can't be shown is remembered and drawn as the empty tile. Measured in a
background offscreen on Mac 2 (contended, load 11-14; 9 tiles, one of them a
movie poster; three runs each): the worst frame went from 108-153 ms to 4.7-6.4
ms, and the steady frame stayed about the same (1.0-1.8 ms either way); the poster texture went
from 1280x720 to 320x180, and kept GPU memory from 6.3 to 4.1 MB.

Deliverables
------------

A compositor or a pipeline expects the files stock Blender writes for the scene:
its format with its codec and depth, shot names with the frame padding they ask
for, and only the frames on the scene's frame step (VFX audit A2). A job writes
exactly those, still only inside its staging folder and published as a new
folder:

* **The scene's own format** (``format: SCENE``). The job leaves
  ``render.image_settings`` as it is, so whatever the agent set there with
  ``property_set`` (``media_type`` MULTI_LAYER_IMAGE for a multilayer
  OpenEXR, whose only ``file_format`` is OPEN_EXR_MULTILAYER; ``media_type``
  IMAGE then ``file_format`` for the other stills; ``exr_codec``,
  ``color_depth``, TIFF's ``tiff_codec`` ...) is what is written; the approval
  lists those settings. A scene set to write a video is refused, since a job
  names each frame's file; the refusal points at format ``MP4``. A multilayer OpenEXR holds every pass of every rendered
  view layer (which passes, A3, is the view layers' business). Blender 5.2
  turns Stereo 3D views into Multi-View when the multilayer media type is
  chosen, and the job writes them so, as F12 does; a scene that still holds
  that pair (Blender would write no file at all) is refused. A still in the
  scene's format is named with that format's suffix.
* **Frame names** (``name``, animations): a stem and the frame number's ``#``
  run, at its end (``sh010_v003.####`` writes ``sh010_v003.0001.exr``; ``##``
  pads to two digits and Blender writes more when a frame needs them). With
  ``format: SCENE`` and no ``name``, the scene's own file name is used when it
  is a plain stem (no folders, braces or variables), with ``####`` added when it
  has none, as Blender does; otherwise ``frame_``. Blender's own answer for each
  name is compared with the plan before the render starts.
* **Frame step.** The scene's ``frame_step`` (Blender evaluates every frame and
  writes only those on the step); the frame bound counts the frames written.
  Progress, the check of what was written, keeping frames after a crash,
  rendering the rest and the outputs the agent reads all follow the step and the
  padding (``job_render_outputs.frame_numbers``, ``job_store.frame_run``).
* **Names that can't be files.** A name whose start (before its first dot) is a
  Windows device name for some frame number (``CON``, ``COM#``), or whose frame
  number completes an image extension Blender recognizes and replaces
  (``x.jp#`` is ``x.jp2`` at frame 2), is refused; the scene's own file name is
  then not used. A File Output node's folder never starts with the frame name's
  stem. A stereo or multi-view render names each view's file as the render
  writes it: the view's suffix before the extension of the whole name
  (``st010.v1.01_L.png``).
* **Approved means unchanged.** A queued job whose scene's frame step or own
  image settings (format, depth, colour mode, that format's codec) changed since
  its approval is refused when it starts; a resume compares the same settings.
* **Whole frames.** ``job_frame_check`` also reads TIFF: its first directory,
  which libtiff links from the header when it closes the file, and every strip
  or tile must end inside the file.
* **Schema cost.** One ``format`` item and one field: Claude's and Codex's
  instructions carry the job tool's argument summary on every turn (+21 B each).
  The formats themselves are scene settings ``property_set`` already writes, so
  they cost nothing per turn.

Disk-cached simulation bakes
----------------------------

Blender writes a disk bake at the directory stored on the modifier, which may
be anywhere, and asks before it replaces bake data it finds there. A job can
neither scope that directory nor answer the question, so a bake set to disk
runs as a job only into the job's own folder: ``BAKE_SIMULATION`` with an
``output`` (a new workspace folder) bakes to disk there (``job_bake_caches``). While it runs, each
geometry-nodes modifier of the target that has simulation zones gets a folder
of its own in the staging folder as its bake directory, with Disk as its bake
target, and its simulation bakes inherit both; these are recorded settings like
any other. The staging folder is new, so Blender finds no data to ask about; a
bake that did not start is detected (the job type has no progress) and never
reported as one that ran.

* **Whole or nothing.** When Blender's job ends, every simulation must have one
  ``meta`` file per frame of its range, and its ``blobs``. Then the folder is
  published (``<output>/<modifier>/<bake id>/``) and the scene pointed at it. A
  cancel, or a bake that could not write every frame, makes Blender forget the
  partial bake without deleting anything by path (the directory is cleared
  first, so its own Delete Bake finds no folder), restores the settings and
  removes the staged files through the held folders.
* **What the scene references afterwards.** The modifier's bake target is Disk
  and its directory ``//<output>/<modifier folder>``: a path from the .blend,
  never an absolute one. The cache is found again when the file is reopened and
  when the project folder is moved or copied as a whole. This needs a saved
  file whose folder is the chat's file workspace, which is what a saved file's
  chat has; otherwise the request is refused, and the refusal says that a bake
  without ``output`` is packed into the file.
* **Earlier bakes.** A cache the scene referenced before is neither written nor
  deleted: after a finished bake it is left on disk, unreferenced; after a
  cancel it is read again. An earlier packed bake is deleted by Blender when
  any bake starts, as for a packed job, and the approval says so. Jobs never
  overwrite, so a second disk bake names a new folder.
* **Identity.** The receipt lists each cache with ``cache`` (``<modifier>/<bake
  id>``), ``name`` (the object), ``frames`` and ``file`` (its folder in the
  output).

Output identity
---------------

A finished job's receipt lists what it produced as ``outputs``, one entry per
result, so the agent and any tool that shows a job's result can name one
without a path. An entry is plain data: ``file`` (relative to the job's
published ``output``, present when a file was written) and what the result is.
For a texture bake: ``image`` (the baked image's resource ID, usable at once in
``node_edit`` and ``world_configure``), ``name`` and ``map`` (the bake type).
A UDIM image has one entry per tile with ``tile`` (its number); a tile the bake
did not write is listed only when its copy was published, without ``map``.
For a render that writes several files: ``view`` (or ``views`` when one file
holds them), and for a File Output node ``node`` with ``slot`` (the item) or
``layers`` (a multi-layer file's items); an animation's ``file`` is a pattern
with ``#`` for the frame, as many as its padding. A plain still or animation reports no ``outputs``:
its ``output`` is the file or folder. For a simulation's disk cache:
``cache``, ``name``, ``frames`` and the cache's folder as ``file``.
``job_store.output_entries`` is the one reader: it keeps known keys with bounded
scalar values only (a record on disk is data, never authority), and a model's
entry carries at most 24 of them, with ``outputs_more`` counting the rest.

An output is addressed by its job ID and its ``file``, exactly as reported,
plus a frame number for an animation's pattern. ``job_ui.output_file(record,
name, frame)`` returns that published file's local path, or None for a name the
job did not report, a frame outside its range, any ancestor or file link, or a file
moved since; ``job_ui.output_frames(record, name)`` lists the frames of a
pattern that exist (a stopped job kept only some). A tool that shows a job's
result reaches it through these functions and never builds a path itself
(``job_store.published_file`` and ``published_frames`` are their Blender-free
bodies). Without a name ``output_file`` returns the output of a job that wrote
one file.

Discovery does not authorize reopening that path: an external process can
replace a directory or file between lookup and decoding. ``job_store.copy_output``
holds the existing no-follow directory/file handles through a bounded stable
copy into the observation store. It checks file and directory identity before
returning. ``view_finished.file_source`` admits and decodes only those private
bytes, including the native OpenEXR and stored-data paths, and removes the
copy on success or failure. The copy has the existing finished-picture limit
of 256 MiB; this adds one streaming read/write and no second full in-memory
buffer. Legacy still and animation receipts use the same consumption path.
Job receipts do not retain immutable file content: an ordinary file deliberately
edited or replaced before capture is still viewable. Results label the source
``CURRENT_OUTPUT_FILE`` and say so; engine, samples and output labels are the
original job's recorded metadata, not proof that the current file still holds
its original pixels. The confinement proof covers linked outside files and
races during capture, not historical authenticity of ordinary output bytes.

**Looking at one output.** ``angelo_view`` with RENDERED shading, ``image``
(the job's ID) and ``file`` (an output's ``file``; ``frame`` for a pattern)
shows that picture to the model: one stereo view, one File Output item, one
UDIM tile, one baked map (``view_job_output``; ``agent_execution.rst``,
"Rendered looks"). A map of data (``job_spec.DATA_MAPS``) is shown as its
stored values, with no view transform, and the result says so; a job that
published one file needs no name; a job with several and no ``file`` is
answered with their names. A bake is looked at through its published copy, so
it needs an ``output``; a file that holds several layers or views in one
OpenEXR is not shown. The call is bounded like every finished picture, and it
streams the bounded input copy described above. When such a picture reaches the
model, the job's record notes it: ``shown.image_at``, ``shown.images`` and, per
output, ``shown.files`` (``agent_execution.rst``, "How a request got to its
result").
An absent image mark means delivery is unestablished. Codex code-mode tool
results expose image URLs, and stock Codex does not report whether code
forwarded them with ``image()``; there those writes remain unconfirmed in the
request receipt and do not mark the job shown. Angelo's agent runtime, when its
pin lists ``turn/modelInputImages``, reports the bytes of every picture each
model request carried: a job's picture it reports is delivered and marks the
job shown, and one it never reports is recorded as not delivered
(``agent_execution.rst``, "How a request got to its result"). This does not
change the pictures sent.

The chat card and the status bar
--------------------------------

The card sits below the ``angelo_job_start`` activity row: a status dot and
label, the job's title and facts, a progress bar with frames and ETA while it
runs, the output path, and its buttons: Cancel (disabled "Stopping…" once
asked), Open (primary; only for published files, disabled if they were moved)
and Details (time budget, engine, receipt, the Undo note). The buttons are
ordinary canvas hits, so their hover, pressed, keyboard focus (Tab and Shift+Tab
in reading order, Return or Space, Escape) and disabled states, with the reason
on hover, are ``canvas_controls``' like every other chat control, and the card
mirrors with the chat in Arabic (``canvas_rtl``). The status bar shows the
running job with Cancel, then a finished job with Open for 30 s.

All text follows ``localization.rst``: ``job_chat``, ``job_ui``,
``job_approvals`` and ``chat_cards`` are UI modules for the bypass scanner;
``job_spec`` and ``job_store`` are model-facing; ``job_manager``,
``job_runners``, ``job_bakes`` and ``job_host`` keep model-facing English and
mark the reasons and notes the card shows with ``n_``, so the card translates
them; counted phrases use ``plural_``; operator reports use ``rpt_``; the
locked-turn error is a ``display_text.Text``.

Native support
--------------

* ``_bpy._angelo_jobs`` (``bpy_angelo_jobs.cc``): ``progress(scene, type)``,
  ``stop(scene, type)`` and ``notify()`` for a closed table of job types owned by
  a Scene, main thread only, and ``scripts_auto_execute()``, the document's
  ``G_FLAG_SCRIPT_AUTOEXEC`` (set by the preference, ``--enable/--disable-autoexec``
  and a trusted reload; Python cannot read it otherwise). ``stop`` also sets ``G.is_break`` for the Cycles
  texture bake, which checks only that. ``notify`` sends ``NC_WM | ND_JOB``, the
  notifier the status bar (a global area outside ``Screen.areas``) redraws on.
* ``WM_jobs_progress_type`` reads the progress of one job type.
* ``wm.usd_export`` has a hidden ``as_background_job`` option, as Alembic export
  has, so a script can start the export as a job.
* **Python on job threads.** Python render engines (Cycles) call into Python
  from the render or bake thread. Only the main thread counts nested
  ``bpy_context_set``/``bpy_context_clear`` calls and owns ``bpy.context``;
  another thread only takes the GIL. Its count, made before the GIL is held,
  would race the main thread's: one lost update would leave the level negative,
  and the main thread would never set its context again in that session
  ("Python context internal state bug" on every call). The suite runner fails
  any log with that message. Angelo's depsgraph handler ignores updates
  delivered on a job thread (no Blender data may be read there).

Validation
----------

* Host: ``test_native_long_jobs.py`` (bounds on effective values, records,
  queue, cancel, budget, start and finish failures),
  ``test_native_long_jobs_outputs.py`` (anchored staging, set publication with
  dependencies, fallback names, a link before start or before publishing, a
  moved folder, a link inside staging, crash cleanup; each on POSIX descriptors
  and on the Windows handle backend through ``fake_nt_files``) and
  ``test_native_long_jobs_ui.py`` (card states and translatability, approval
  facts, jobs block deltas, the guard, the deferred family, the strict plan
  schema in both variants, no job tools without the native module) and
  ``test_native_job_free_names.py`` (a taken name gets the next free one, said
  before it runs and in the result, and nothing existing is ever changed).
* ``test_blender_long_jobs`` (GUI): every kind on real Blender jobs through
  ``BlenderExecutor``: progress range and growth, ETA, stop latency, whole kept
  frames, restored settings (also from a file saved mid-job), queued facts, the
  guard, the time budget, image restore, own physics bakes only, a USD export's
  textures published beside it with every reference resolving, a dangling USD
  reference never reported done, export cancel, a queued job whose folder became
  a link or whose scene range grew past the bound refused at start (and at
  admission), simulation target and packing, file-load interruption and crash
  reconciliation. Log scan: no traceback or Python context error.
* ``test_blender_production_bakes`` (GUI): high-to-low and cage bakes on a
  plane and a high-poly mesh with a planted pyramid: the pyramid is in the baked
  normal map where it is and nowhere else, a ray without extrusion misses it and
  a cage finds it; approval facts and text; the person's selection, active
  object, mode, bake panel and the material's node tree unchanged after done,
  cancel and failure; a cancel puts the pixels back; a bake Blender refuses in
  its job is never done; the published copy and its image identity in the jobs
  block; a second bake through a material using the baked map; a new image from
  ``resolution`` and its removal on cancel; the job's overhead beside Blender's
  own bake.
* Video: ``test_native_job_render_video.py`` (MP4 only on animations, names,
  even sides, the child's command and request, the MP4 completeness check, the
  encode phase's start, poll, stop and halt, a real child that ignores the stop
  with the interface's ticks never held and the staging folder outliving it,
  publication beside whole frames,
  a failed encode publishing frames with its reason, the approval line) and
  ``test_native_shot_capture.py`` (sizes per aspect, the requests a shot
  queues, the engine refused from the agent, refusals before anything starts,
  a part refused after another started, delivery once, receivers). GUI:
  ``test_blender_shot_video`` on a release build: a format MP4 animation's
  frames and complete MP4 read back by Blender (frames, even size, rate), the
  approval and jobs block naming it, a shot's EEVEE frames and Workbench MP4
  with the person's settings put back, the operator, menu and + menu row; on
  the development build it checks the refusals instead.
* ``test_blender_production_renders`` (GUI): a stereo scene whose compositor
  has File Output nodes (PNG items, a multi-layer EXR, one in a group, one
  muted, one fed a single colour) pointing at a folder outside the workspace:
  the approval lists every file; the published still and animation hold exactly
  those files, each with the pixels Blender writes for that view and item when
  it renders the scene by itself; a multi-view EXR in one file; nothing in the
  person's folder; the path, the 32-bit EXR format and every node's settings
  unchanged after done, cancel, Blender's own refusal and a stale queued job;
  whole frames of every output on cancel; a second job rendering the first
  one's published view; a video-output scene; a workspace path with braces.
* ``test_native_job_recovery`` (host): frame completeness for PNG, JPEG and
  OpenEXR (single, multipart, unfilled offset tables, cut chunks), finished
  frames kept after a crash and the torn one dropped, a taken name, a full disk
  during recovery and the next start finishing into the same folder, a crash
  after publication, File Output frames, nothing finished, a link in staging, an
  unmarked folder, 1.0.3 records, rendering the rest into the same folder and
  its refusals, the card text and buttons, the jobs-block entry, and a failed
  finish keeping its frames.
* ``test_native_job_evidence`` (host): a real controller composes the next
  message from finished records of each new case; the real ``ClaudeProvider``
  and ``CodexProvider`` deliver it to their stand-ins (a fixture Claude Code
  process, a scripted Codex app-server), which receive every output with its
  identity, the real output folder and no local path.
* ``test_native_job_render_outputs`` (host): the plan per view, format and
  node, what cannot be named, the sort of written files, the approval's list.
* ``test_blender_job_output_views`` (GUI) and ``test_native_view_job_output``
  (host): one output of a job shown by ``angelo_view`` (``agent_execution.rst``,
  "Rendered looks"): planted defects in a baked normal map, one stereo view and
  one UDIM tile read from both runtimes' payloads, stored values without a view
  transform, a position bake's one sample, every refusal and the shown mark.
* ``test_native_job_turn_recovery`` (host): the shape of every refusal; a job
  refused at admission, at its start or as a cancel gets a corrected plan on
  Claude's loop and on Codex's, within the correction budgets, and is an answer
  inside the turn as a tool call; a decline and an unknown state end the turn;
  a job start held for approval outlasts both turn limits, and the same wait
  without a held call is given up.
* ``test_blender_udim_bakes`` (GUI): a mesh with faces in tiles 1001 and 1002
  bakes into a three-tile image saved in the person's own folder: those two
  tiles hold the bake inside the faces' UV squares, tile 1003 is byte-identical
  (each tile read from a saved copy), the person's tile files are never written,
  every tile is published with its number; a cancel puts file-backed and packed
  tiles back and leaves the image without unsaved changes; an image with
  unsaved changes says so before the job; a refused bake, an empty tile and UVs
  outside every tile; a second bake through the baked UDIM image.
* ``test_blender_disk_simulation`` (GUI): a saved project's simulation baked to
  disk: a file per frame in the published cache; the simulation reads it after
  the job, after saving and reopening, and after the project folder is copied
  elsewhere and the original removed; the modifier holds a path from the .blend
  and no absolute one; an unsaved file, a foreign workspace and a disk bake
  without output are refused with what works; a cancel and a bake that cannot
  write its frames remove what they staged, leave the bake settings as they
  were and the earlier cache untouched and in use; a second bake into a new
  folder; an Alembic export job of the baked motion.
* ``test_blender_job_restore`` (background): settings that constrain each other
  restored whatever the order, settings found by name, an unreachable setting
  reported, and a file saved while a bake's or a render's changes were applied
  opened as the person left it.
* ``test_blender_job_card`` (GUI, event simulation): the approval card, every
  card state with screenshots for visual inspection, pixel checks of hover and pressed,
  a disabled button's reason, real Cancel and Open clicks, keyboard focus,
  notices, the status bar, and the card in Arabic: mirrored, with the pointer at
  a button's drawn place reaching it.

::

  python3 tests/python/angelo_agent/run_host_tests.py --max-skips 0
  python3 tests/python/angelo_agent/run_native_suites.py --binary <Angelo> --gui \
    --include test_blender_long_jobs --include test_blender_job_card

Render device
-------------

Cycles renders on the GPU by default, on every machine with a GPU Cycles
supports. Stock Blender never lists the compute devices at startup (some drivers
crash while listing them), so until a person opens Preferences > System, or
Cycles' Render panel draws, the device list is empty and a scene set to GPU
renders on the CPU without a word (``blender_device_info``). A render started
from a script, as every agent render is, met that empty list.

* **Scene default.** Angelo's Cycles defaults ``cycles.device`` to ``GPU``
  (``intern/cycles/blender/addon/properties.py``). A file saved with CPU chosen
  keeps CPU; a scene that never chose renders on the GPU when one is set up, and
  on the CPU otherwise.
  Choosing Cycles in the engine switcher (Director's top bar, Render > Render
  Engine) puts such a file on the GPU too when one is set up
  (``render_engines.apply``; ``render_engines.rst``).
* **Listing never runs in the app.** Listing initializes GPU drivers while
  holding the interpreter lock, and can end the process (why Blender does not
  list at startup). A short child process of the same app
  (``--background --factory-startup``) lists them and prints the result; a
  driver that crashes or hangs ends only the child (stopped after 120 s). The
  main thread then adds Cycles' device entries as Cycles would (every GPU
  enabled, the CPU not) and selects the first backend with a device: OptiX,
  CUDA, HIP, Metal, oneAPI. Cycles initializes that backend itself when it
  first renders, on the render thread for a render job.
* **Saved, so later starts begin on the GPU.** The listing is saved for this
  build (the app's resolved path, version and build hash) in
  ``render-device.json``, for seven days (a listing that found no GPU: one
  day, so a GPU added or plugged back in reaches background runs; a windowed
  start sees it at once). Every later start applies it when Cycles
  registers, before any window draws or anything renders: a few preference
  writes, no child. A windowed start lists once per launch to refresh it (at
  once when nothing is saved, as on a first launch, otherwise a second after
  startup); its writes wait while a render or bake job runs (that job reads the
  preferences on its own thread). A background run lists only when it renders
  and nothing is saved; before a GPU render from the saved listing it checks in
  the process that a device it set up (saved, or kept in saved preferences)
  still exists (the driver initialization Cycles is about to do anyway) and
  lists again when none does. It never probes other backends in the process
  (that is the crash risk the child exists for). A refresh that
  finds Angelo's GPU gone keeps the backend (Cycles renders on the CPU and the
  facts say why; a GPU that comes back is used again): Angelo never sets
  None, so a None in the preferences is always someone's. A listing that
  fails keeps a setup already in place; with none, the failure is saved:
  background runs then skip listing for 24 hours (a driver that crashes or
  hangs would otherwise cost every render) and render on the CPU with the
  reason, while a windowed start still lists once in the background (renders
  never wait for it). A crash or a hang past 120 s counts at once; a
  background render's 30 s wait running out counts on the second time in a
  row; a cancelled render never counts. Each process writes the file through its own
  temporary name, so parallel background renders cannot corrupt it.
* **Every Cycles session waits for the decision**
  (``render_device_session``). Cycles reads the compute device when it creates
  or resets a session, so its add-on calls the gate at exactly those points:
  ``register`` (windowed starts, with or without the agent add-on),
  ``update`` (final renders and bakes, on every path: F12, render and bake
  jobs, ``bpy.ops.render.render``, ``blender -b -f``) and ``view_update`` when
  a Rendered viewport makes its session. Cycles imports only
  ``angelo_render_device`` (``scripts/modules``; standard library and ``bpy``),
  never the agent package: Cycles' start-up must not pay for or reorder the
  agent's imports (a native suite's checkout-first import met the bundled
  agent Cycles had loaded, 2026-10-22). It reads the agent's state-folder
  override through the agent's own ``product_env.py`` loaded from its file
  under a private name, and starts its listing child with the environment from
  ``angelo_app_launch`` (``scripts/modules``; the agent reads it as
  ``app_launch``), never through the agent package. A background start imports nothing of it at
  ``register``: its first render or bake decides (a run that never renders
  pays nothing). ``test_blender_cycles_device_default`` pins that a
  background Cycles render leaves ``angelo_agent`` unimported, and a host test
  that nothing ``angelo_render_device`` reaches in ``scripts/modules``, in any
  function, imports it (2026-11-28: a function-level import of
  ``angelo_agent.app_launch`` loaded the agent on the Windows release build). On the main thread the gate
  decides, and a final render that finds nothing decided (a build's first
  launch, a background run with nothing saved) waits up to 30 s for the
  listing; a background run then stops it and renders on the CPU. On a render
  or bake job's thread the gate never writes preferences: while nothing is
  decided it waits, as long, for the main thread's timer to apply the running
  listing; a refresh of a decided setup never holds a render. A cancelled
  render (the engine's ``test_break``: Esc, a file load, quitting) stops
  waiting at once. Material previews and the viewport never wait; a viewport
  made before the setup changed is made again on its next update. Once
  decided, the gate is a few preference reads (0.5 ms measured on a T4 VM).
  The listing child itself (``ANGELO_GPU_LISTING_CHILD`` in its environment)
  never sets devices up.
* **The person's choice wins.** A compute backend someone set
  (``is_property_set``: Preferences > System, or Import Blender Settings),
  None included, is left alone and never listed, and so is Cycles'
  ``--cycles-device`` option (parsed as Cycles parses it: after ``--``,
  abbreviations included). Blender's untouched default (None, or Metal on
  Apple Silicon) is not a choice. A backend Angelo set and saved preferences
  kept stays Angelo's; its listing refreshes which devices exist. Load Factory
  Preferences decides again (a persistent handler: reading a file keeps it).
* **Persisted the Angelo way.** Angelo never saves Blender's preferences for
  this (their dirty flag is restored). What it applied and what it listed are
  ``render-device.json`` in the state folder, compared at each start to tell
  Angelo's setup from the person's.
* **Falls back to the CPU with a reason.** No supported GPU, or a listing child
  that crashed, hung or could not start, leaves Cycles on the CPU and says
  why: in the console, to the agent in ``device_why``, and on the job's card.
* **The job card says the device.** A Cycles render or texture-bake job records
  the device its own scene's Cycles session used, read as the session began
  (``render_device.shown``), not the one measured at admission, and corrected
  to the CPU when the launch's listing, reporting later, no longer has that GPU
  (``render_device.corrected``): the card shows
  "On the GPU: Tesla T4 (OptiX)" or "On the CPU: <reason>", translated, the
  reason in the warning colour unless the person chose the CPU (the scene, a
  None they set in Preferences, the command line). The
  record's ``device`` and ``device_why`` (what the model reads) are updated to
  the same device; the card's ``device_shown`` never reaches a model.
* ``test_blender_cycles_device_default`` (background native suite) pins the
  scene default (a saved CPU stays CPU, a scene that never chose reads GPU),
  the child listing in the real binary, the saved listing applied with no
  child, and a background Cycles render passing the gate.
  ``test_native_render_device`` and ``test_native_render_device_session`` pin
  the decisions, every start mode, the card line and the break-it review's
  reproductions (2026-10-21).
* **What a configured GPU costs.** Once a GPU backend is set, Cycles
  initializes it in each process that renders, also for a scene set to the
  CPU (Cycles looks up GPU denoising devices): measured on a Tesla T4 VM, a
  CPU scene's render started 0.33 s later in a fresh background process than
  with no GPU set (stock Blender with a GPU chosen does the same). A GPU
  render pays it anyway.

What the agent reads (facts, never rules):

* The scene settings of each turn carry ``device`` for a Cycles scene: for
  example ``GPU (Metal: Apple M4 Pro (GPU - 20 cores))``, or ``CPU`` with
  ``device_why`` and, when the scene chose CPU while a GPU is set up,
  ``gpu_available``. It is read from the preferences only; it never lists
  devices.
* A Cycles render's facts (the approval, ``angelo_job_start``'s result, the
  jobs block, ``angelo_view``'s RENDERED result) carry the device measured
  when it started. ``angelo_job_start`` also returns ``cancel`` (the call that
  stops it) and, when this session already finished a render on the same
  device, ``estimate_s`` with ``estimate_from``: that render's seconds scaled
  by megapixels x samples x frames. Preparation does not scale that way, so it
  is an estimate, and it says what it was made from.
* ``--cycles-device`` on Blender's command line overrides everything, as in
  Blender, and the facts say so.

Limits
------

* One job at a time; the queue holds four and does not survive a restart.
* A job never replaces an existing file, including an earlier output of the same
  chat: a re-render lands under the next free name (`Taken names`_).
* A disk-cached simulation bake needs a saved file whose folder is the chat's
  workspace. It bakes every simulation zone of its target, not one zone; Bake
  nodes and physics point caches on disk are not redirected (a physics disk
  cache is written beside the .blend by Blender, as before).
* A committed bake into a UDIM image with unsaved changes, or with a tile that
  has no saved file, may keep the bake if the job later needs recovery.
* A render plans at most 64 files a frame. A File Output node's own file name
  and directory are not used: its files are named by the job, inside its output.
* ``angelo_view`` shows one published picture file: not a bake made without an
  ``output`` (its result is only in the image), and not a file that holds
  several layers or views in one OpenEXR. A PNG, JPEG or OpenEXR file only.
* A bake may give a generic failure reason when Blender supplies no error report.
  Displacement baking (Multires) is not a job kind.
* A texture bake above the 4096 x 4096 pixel backup budget may keep its
  committed pixels if stopped before the runner collects the result.
* Bake-start handlers must leave the planned shading in place. A tagged edit
  of a staged Material ID color invalidates the set. Each native step builds a
  fresh graph from the originals, so any edit that issues no update tag (for
  example ``foreach_set`` without ``update()``) between steps is not detected
  and can make the set's maps disagree; image pixels and source revisions are
  the exception, they are read back.
* A plain bake (Blender's Bake button) evaluates its graph without the job's lock, as stock Blender does: deleting a
  modifier, material slot or node, or an Edit Mode deletion, during that evaluation behaves as in stock Blender. A
  guarded bake (Bake Maps steps, single-image texture jobs, Angelo's pass and image bakes) holds the lock through
  evaluation; its hold time is logged as "Bake evaluation main-thread lock" (angelo.bake.guard).
* A guarded bake's inputs are judged when it publishes its pixels; an edit after that commit does not undo the bake.
* Constructed cases not guarded: a temporary group or cage allocated by a step and released by an add-on handler
  before the step records it; source admission decided from shading that exists only in the evaluated graph; a
  third-party handler freeing an original during the set's own staging, or a later document reusing a freed
  document's memory address while a set is open; a Full Copy of another scene that shares the baking collection, or
  a library-override resync, during a copy restore; Sequencer strip duplication and Add Scene Strip of a baking
  scene; and copy paths outside Blender's editors (a script calling a low-level copy) that ignore a refused restore.
* Collection Duplicate, Make Single User, Material New from an existing material, Make Local, and library-override
  creation can proceed after bake recovery refuses.
* Under a nested ``temp_override(scene=None)`` override, ``Context.view_layer`` and ``Context.tool_settings`` return
  ``None``, while scene-dependent collection access (such as ``Context.layer_collection``) still receives a null view
  layer and should not be read without a live scene.
* Undo while a render runs may restore or keep the job's temporary settings;
  the job restores the recorded originals when it ends.
* Memory, file and team-library writes are refused while a job runs, like
  scene edits; only tools listed in ``job_host.SAFE_BESIDE_JOB`` run.
* Frames are kept whole only for formats ``job_frame_check`` reads (PNG, JPEG,
  OpenEXR); a File Output item in another format is trusted when its frame is
  not the last finished one, and the last finished frame of a render that ended
  early is dropped when one of its files is in such a format, even if whole (a
  resume renders it again). A file whose bytes were zeroed but whose structure is
  intact (only a power loss can leave one) is not detected.
* An MP4 has no audio (the Sequencer's sound strips are not mixed in), is made
  only from a complete render (a resumed or recovered render publishes frames
  only; render again for the video) and only in a build with FFmpeg. Its encode
  is a second pass over the frames, so frames and video both take disk space.
* A staging folder moved outside the workspace, or out of reach for good, stays
  hidden where it is; the card says so.
* Between a file load's start and Blender stopping the render, the staging
  folder is no longer held, so a link swapped in then is not found.
* Blender writes by path. A folder swapped for a link while a job runs is found
  by the next progress poll (0.25 s), which stops the job and publishes nothing,
  but a frame Blender finished in between can land at the link's target.
* Not measured: GPU rendering, production-size scenes, and the GUI job suites
  on Windows (the host suites run the Windows handle backend through the
  ``fake_nt_files`` stand-in, and ``windows_ntfs_checks.py`` checks staging and
  publication on a real NTFS volume).

Extending background jobs
-------------------------

* **New kind**: add it to ``job_spec`` (``KINDS``, ``FIELDS``, ``REQUIRED``,
  ``DEFAULT_MINUTES``, ``LOCKING`` if Blender locks its interface), a runner in
  ``job_runners``/``job_bakes`` whose constructor refuses what Blender would
  refuse or ask about, the job type in ``bpy_angelo_jobs.cc`` (owned by the
  Scene), titles in ``job_chat.TITLES`` and approval text in ``job_approvals``;
  extend both suites. The declaration's fields-by-kind statement follows
  ``FIELDS`` by itself; re-measure ``plan_budgets.DECLARED_TOOLS_BUDGET_BYTES``.
  A new kind changes the tool schema, so it needs the next
  ``routing.TOOLSET_VERSION``.
* **Restore beyond the bound**: a native image snapshot (``IMB_dupImBuf`` per
  tile) would make every texture bake restorable, an unsaved UDIM image
  included, and let a job check any image it wrote.
* **Persistent queue**: queued requests are lost on restart (recorded as
  ``interrupted``); re-admitting them needs a fresh approval.
* **Progress for exports**: USD and Alembic report coarse progress; finer
  progress needs their job callbacks to report frames.
* **Why a bake failed**: ``_bpy._angelo_jobs`` could return the last error
  report of a job type, so a refused bake's receipt carries Blender's reason.
* **Toolset**: the job tools last changed in toolset 41 (fluid bakes). A change to their
  schemas or guidance needs the next ``routing.TOOLSET_VERSION``.
