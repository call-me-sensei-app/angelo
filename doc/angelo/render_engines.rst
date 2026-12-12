.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

############################
Render engines and AI render
############################

Angelo 1.0.8 makes the render engine a first-class choice beside the scene: EEVEE for fast looks, Cycles ready on
the GPU with two presets, and AI render, which restyles the camera's view with an image model. This document is the
contract for the switcher, the Cycles presets and the AI render card. The GPU setup they rely on is "Render device"
in ``long_jobs.rst``; the flow AI render runs is a Generation Flow (``generation_flows.rst``).

.. contents::
   :local:

Surfaces
========

One list of choices (``render_engines.choices``) feeds every surface, so they never disagree:

* **Director's top bar**: an engine button before the mode menu (``render_engines.draw_top_bar``, drawn from
  ``director.draw_topbar`` in Director only; Manual keeps Properties > Render). It names the choice ("EEVEE",
  "Cycles · Final") beside the choice's glyph, is as wide as its widest label in the interface language so a switch
  never moves the bar (``top_bar_fit.fitted_row``), and gives way with Studio and Flows when the bar lacks room (icon
  only: ``top_bar_fit.compact`` counts it). A click opens Angelo's dropdown (``flow_menu``'s ``ENGINES`` kind, the
  Flows popup's look and input): a header, **EEVEE**, **Cycles · Preview**, **Cycles · Final** (each row's why line
  says where Cycles renders: the GPU and its name, or the CPU and why, worded as the job card words it), then
  **AI Render…** under its own label. The button is pressed while its own dropdown is open, never for Flows', and
  opening one dropdown replaces the other.
* **The Render menu**, in both modes: **Render Engine ▸** (the same choices, the current one marked) and
  **AI Render…** at the top, before Render Image (``render_engines.render_menu``).
* **The chat bar**: chat bar :menuselection:`+ --> Create --> Render --> AI Render` (``chat_destinations`` id
  ``ai_render``, a member of ``render_tools``).
* **F3**: Render Engine (``angelo.render_engines``) and AI Render (``angelo.ai_render``).

A choice runs ``angelo.render_engine_set`` (``engine``, ``preset``) with an Undo step and reports where Cycles will
render (a warning when that is the CPU).

Engine names
------------

An engine's name is a product name, shown exactly as the engine registers it in every language and on every surface:
the switcher's rows and button, the Render menu, the sign-in and set-up cards, and Blender's own engine dropdown
(Properties > Render, whose enum is marked ``PROP_ENUM_NO_TRANSLATE`` in ``rna_scene.cc``). Only the words around it
are translated ("Cycles · Final" keeps "Cycles" and translates "Final"). Blender's catalogue is asked first for every
message, and it gives the bare word its other senses ("Cycles" as the F-curve modifier: "Döngüler", "循環";
"Workbench" as a bench), so Angelo never looks an engine's name up: ``render_engines.engine_name`` returns the
registered ``bl_label``, or ``NAMES`` (Blender's own C++ names for EEVEE and Workbench, which have no Python class).
In a translated sentence an engine's name is a product name (``i18n.languages.ENGINE_NAMES``): the catalogue check
refuses a translation that drops it. ``test_native_engine_names`` renders the switcher in every UI locale through the
real catalogues.

Cycles ready on first use
=========================

Choosing Cycles here never renders on the CPU by accident:

* Angelo's Cycles already defaults new scenes to the GPU, and Angelo lists the GPU devices in a child process at
  every windowed start (``long_jobs.rst``, "Render device"); ``apply`` calls that setup again (a no-op once decided).
* A scene whose Cycles device is the CPU (an older file, a stock Blender file) is put on the GPU when the switcher
  moves it to Cycles from another engine and Angelo has set a GPU up (``render_device.facts`` reports one
  available). A scene already on Cycles keeps its device when only the preset changes: a CPU chosen there (memory,
  OSL) is the person's. Without a GPU the engine still changes, the rows say
  why Cycles will use the CPU, and the report is a warning. Choosing EEVEE or a preset never changes Preferences.
* Denoising runs on the GPU too (``denoising_use_gpu``); Cycles falls back to the CPU by itself where it must.

The presets (``render_engines.PRESETS``) set what a person tuning Cycles by hand would set:

==========  ============  ===================  ===============  ==============================================
Preset      Samples       Adaptive threshold   Viewport         Common to both
==========  ============  ===================  ===============  ==============================================
Preview     128           0.05                 32, denoised     adaptive sampling, OpenImageDenoise (every GPU
Final       1024          0.01                 64, denoised     backend and the CPU), no time limit
==========  ============  ===================  ===============  ==============================================

The active preset is read back from the scene's own values (``preset_of``), so a saved file shows its preset, and
values tuned by hand show as Cycles with no preset ticked: choosing Cycles then starts on Preview, while a scene
already on a preset keeps it. Nothing is stored beside the scene's own Cycles settings.

Denoisers on every GPU
======================

People on AMD, Intel and Apple graphics asked for "AMD's denoiser" after Blender 5.3, not knowing that the
denoiser Cycles already uses is OpenImageDenoise, which runs on their GPU. Blender 5.3 (and its ``main`` on
2026-11-13) calls it "Intel OpenImageDenoise" and greys out its **Use GPU** without saying why. Cycles' two Denoise
panels (Render Properties > Sampling > Viewport and Render) change in three small places
(``intern/cycles/blender/addon``):

* **OpenImageDenoise** says what it is: "an AI denoiser that runs on the CPU and on the GPU with supported AMD,
  Apple, Intel and NVIDIA graphics" (both denoiser menus).
* **Use GPU greyed out says why**, under it, from Cycles' own device listing (``CyclesPreferences.oidn_gpu_state``,
  ``_cycles.available_devices`` for every GPU backend; never a list of GPU names): a GPU here supports it (and its
  driver is new enough) but is not chosen, so "Choose it in Preferences > System > Cycles Render Devices"; or no GPU
  here supports it, so it denoises on the CPU. Nothing is added while a supported GPU is in use. Angelo's own render
  presets already denoise with OpenImageDenoise on the GPU (above), so this is for scenes set up by hand or brought
  from Blender.
* **DLSS**, in a build made with it (``WITH_DLSS``; a release ships it only once NVIDIA has approved the use of its
  marks, and a build without it has no DLSS item at all), says what it needs and does: NVIDIA RTX graphics, the
  Rendered viewport only (it denoises and upscales; Solid and Material Preview are not rendered by Cycles), final
  renders use OpenImageDenoise or OptiX. Blender's own line under it
  still names the GPU and driver it requires when none here qualifies.

The text is Angelo's (``sources.EXTRA_MSGIDS``), translated in every language. Host test:
``test_native_cycles_denoiser_help``.

Cycles renders like Blender
===========================

With default settings Cycles decides when to stop sampling as Blender's Cycles does, and Blender's render tests pass:
their reference images (``tests/files/render``, ``ctest -R cycles_``) match within the tests' own tolerance, and so do
the compositor's. A speed-up that fails them (a different noise pattern counts) is kept behind an explicit setting that
is off by default, or not shipped. Reference images and tolerances are never changed to fit one. The tests are the
measure: a speed-up that passes them can still round some cases differently (see below).

Angelo 2.3.0 checked every Cycles and compositor speed-up of its performance work against this rule:

* Path termination, shadow rays and the ray offset off a surface are Blender's. Three variants are not shipped: a linear
  Russian roulette on some paths from the third bounce, a roulette on some light-tree shadow rays from the second
  bounce, and a shortcut that skipped the self-intersection test for hits well inside a triangle. The two roulettes
  changed the noise of the scenes behind all nine failing Cycles render tests and the two-source shadow bake, for
  0.3-1.4 % less CPU render time on six scenes; the shortcut is not equivalent once the hit point goes through the
  object's transform (an instance far from the origin), so a shadow ray could start on the wrong side of a neighbouring
  triangle.
* **Stop Sooner When Denoising** (Render Properties > Sampling > Render, under Min Samples; ``cycles.
  use_denoise_early_stop``, off) is the opt-in for the denoiser-coupled early stop (policy and its unit test:
  ``integrator/denoise_early_stop.h``, ``integrator_denoise_early_stop_test``). It can change a render only when all of
  these hold: a final render (never the viewport or a bake) with adaptive sampling and denoising (a final render
  denoises once sampling ends; the viewport's Start Sample does not apply); Min Samples automatic (0; an explicit value,
  64 included, turns it off); a Noise Threshold of 0 (automatic) or 0.01 and higher; no light group and no noisy pass
  other than Noisy Image and the Shadow Catcher's noisy pass, each beside its denoised pass (a Diffuse Direct or other
  light pass, an AOV or a noisy Volume Scatter turns it off). Then the computed Min Samples becomes at most 30 (with
  Angelo's Final preset, 64 becomes 30 and the first convergence check moves from sample 80 to sample 32) and the
  threshold in use is raised four times, to at most max(threshold, 1.0); where the computed Min Samples is already 30 or
  fewer and the threshold in use already 1.0 or more, it changes nothing. Where it stops sooner, a compositor reading
  **Noisy Image** can get a noisier input. Measured on and off within one development build on a Linux CPU (35942e6cdea,
  before the ray-offset rollback, which both sides shared), on two held-out scenes it rendered 6.4-6.7 times faster and
  lost 2.95 and 5.36 dB of PSNR against a 4096-sample reference (5.86 dB on Blender's hair_close_up test scene), which
  is why it is not the default. Off, Cycles turns the Noise Threshold and Min Samples into its sampling exactly as stock
  Cycles does. A change made from Python, an assignment or a reset with ``property_unset``, reaches the next render with
  Persistent Data too (``test_blender_cycles_reset_render``).
* The other Cycles speed-ups of 2.3.0 stay on: they pass the reference tests (light tree and area-light importance,
  Voronoi and Noise textures, random-walk subsurface, fused shadow and background writes, BVH build, shader compile, the
  first sample batch of a background render). They reorder some floating-point arithmetic, so the render tests match
  within their tolerance rather than bit for bit, and far from the origin (around 2^24 units) an area light's sampling
  weight can differ slightly from Blender's. Against 2.2.0's Cycles on the same CPU (28-core AMD EPYC, six scenes, 256
  fixed samples and Angelo's Final preset, measured on the shipped code) they took up to 13 % off the render time, most
  in scenes with many lights; a sky-lit exterior was 0.3-0.4 % slower.

The setting's text is Angelo's (``sources.EXTRA_MSGIDS``), translated in every language. Host test:
``test_native_cycles_render_parity``.

A denoise that reports failure while the render goes on (the denoiser runs out of memory, or its passes can't be copied
back from the graphics card it runs on) leaves no current denoised pass: where rendering continues and output succeeds,
the render and its saved tiles take the noisy pass, and so does the viewport's next update
(``integrator/path_trace.cpp``, ``integrator/denoiser_gpu.cpp``; ``test_native_cycles_render_parity`` checks those
``has_denoised_result`` flag assignments and the ``DenoiserGPU`` readback-guard expression at the source level, not the
guard's return value, tile pass selection in ``integrator/path_trace_tile.cpp``, or runtime pixel outputs for a first
failure, a failure after an earlier success, or a valid host-resident frame with an old CPU error). Known limits (as in
stock Blender, for a later release): a failed transfer between the render's device and a different denoising device (a
CUDA render denoised by OptiX — both the CUDA-side input readback and the result upload back to the render device in
``integrator/denoiser_gpu.cpp`` — a second graphics card's samples, or CPU OpenImageDenoise copying from and uploading
filtered passes back to a graphics card with unchecked synchronization in ``integrator/denoiser_oidn.cpp``), a failed
final-tile readback from a graphics card (``integrator/path_trace_tile.cpp``: ``PathTraceTile`` discards the readback
result and marks the tile copied, so selecting the noisy pass can still publish stale or unwritten host pixels), or a
viewport update whose display buffer can't be written can still leave the output or viewport update with stale or
unwritten pixels. At session startup, a creation error on either the render device or a separate denoising device
records the error and requests cancellation (``session/session.cpp``, ``blender/session.cpp``); however, in a final
render with Persistent Data on when scene and session parameters match, ``BlenderSession::reset_session()`` clears both
the error and the cancellation request (even for a newly created session, ``util/progress.h``), so a healthy sampling
device such as the CPU can still start sampling. Once rendering is running, a failure of the device the render samples
on ends the render with its error; the noisy-image fallback applies only to reported denoise failures where rendering
continues and output succeeds.

Cycles render work in 2.5.0
---------------------------

The renderer keeps the scene's sample count, bounce limits, adaptive sampling
and denoising settings. The following changes affect how it does that work.

* When tracing a ray toward a lamp, Cycles can skip groups of point and spot
  lights using the existing light tree. The final intersection test is unchanged.
  Geometry still wins ties and coincident lamps keep their original ordering.
  A subtree containing eligible area lights or lights missing from the sampling
  bounds bypasses the box test. Linked trees and the dedicated shadow-linking
  pass keep the ordered scan. See ``scene/light.cpp``, ``kernel/light/light.h``
  and the ``KernelLightIntersect`` tests.
* The Principled shader reuses the reflection albedo computed for sampling
  the coat and specular layers. The layer weight still includes the energy
  correction. The transmission calculation is separate.
* On Metal, the initial path allocation now takes camera resolution into account.
  The queue refills at a quarter of its capacity, so the ceiling allows about
  four passes over the frame, rounded up to a power of two. It ranges from
  1,048,576 to 16,777,216 states before the memory budget is applied.
  Bakes and the M1 family retain their previous policy. Existing allocations
  can be reused after a resize. See ``MetalDeviceQueue::concurrent_states_params``.
* The process retains the expanded Metal source and one generic and one
  specialized program text across renders. The source directory and compiler
  defines select the text. Devices still check scene constants separately.
  A failed compilation discards the cached source so the next render can retry.
  Restart the app or set ``CYCLES_METAL_NO_SOURCE_CACHE=1`` before launch to
  pick up kernel edits in the same directory.
* A caustic path that has reserved a shadow slot counts as one main path.
  Cycles reads the queue counters between dependent steps in scenes using
  manifold next event estimation (MNEE). On MetalRT, the generic kernels for
  caustic intersections and transparent shadow shading can produce incorrect
  pixels. Those dispatches wait for a shader compiled with the scene constants,
  even if optional kernel optimization is off. A new shader variant can delay
  the first frame. Other dispatches can still start with generic kernels.

To isolate path allocation, compare the same scene and GPU with and without
``CYCLES_CONCURRENT_STATES_MAX=16777216`` on a machine with enough memory.
Check the allocation in the Cycles debug log. Time the first shader compilation
separately, repeat each render and compare the median times. A new batch size
can change the order of floating-point additions. Compare repeated renders on
the same device as well as Blender's original reference images.

While the engine prepares the preview
=====================================

Until EEVEE has compiled its engine shaders, a Material Preview or EEVEE Rendered view is cleared and only overlays
draw: objects vanish and only their selection outlines remain, for seconds on a first switch in a session and longer
on a slow driver. Blender explains this with "Compiling EEVEE engine shaders" in the view's info text, which Director
hides (``director_layout.configure`` turns ``overlay.show_text`` off), as does any view with overlays or text info off.
The UI/UX audit found it on the decals hand tool's first Material Preview (DC-3, 2026-11-27). A Cycles Rendered
view is blank the same way until Cycles' first result, which on a first GPU run waits for its kernels.

``preview_preparing`` draws **Preparing the preview…** in such a view:

* **When**: the view does not show Blender's info text, and its last draw showed a stand-in while the engine prepares
  what it needs: ``Region.angelo_engine_preparing``, which the draw manager sets from the engine
  (``DrawEngine::angelo_preparing``). EEVEE sets it while its engine shaders are missing (the cleared view) and while
  material shaders are queued (objects draw with default materials meanwhile): the cases its info text reports as
  "Compiling …". (Its queued-textures count is read too, but 5.3 never raises it: image loading shows no stand-in
  here.) Material shaders count for every pass, so the note can stay a moment while only shadows or reflections still
  use a default material, as Blender's own "Compiling shaders" line does. Background work that leaves the picture as it
  is never counts: optimized variants of a material's shaders some seconds after it first shows (Metal only,
  ``GPU_pass_should_optimize``, and only for a material with texture samplers that passes
  ``GPUCodegen::should_optimize_heuristic``; info text "Optimizing shaders …") and Angelo's warm-up of those variants
  (``GPU_shader_warm_cache_async``, Metal only), and on Vulkan any pipeline compiled in the last frame. A first version
  read all of that as Blender's
  whole compiler queue (``bpy.app.is_job_running('SHADER_COMPILATION')``, which is
  ``GPU_shader_compiler_has_pending_work``) and still said "Preparing the preview…" over the finished material (PN-1,
  Windows T4, 2026-11-27). The note shows from the first such frame: where the driver compiles inside the draw
  (Vulkan compiles a pipeline in the frame that first needs it; OpenGL without parallel compilation compiles its
  shaders there), that frame stays on screen while the window waits, so any delay before
  showing leaves exactly the blank view (a first version waited 0.4 s and never drew there). A shown note stays 0.6 s
  (``MIN_SHOWN``; one module timer then redraws each view whose note is due, through ``live_windows`` and holding
  no window, so the add-on's timer, window and register inventories cover it), so a quick material compile never
  flickers it.
* **Where**: centred between the toolbar and sidebar drawn over the view, 10 px under the Library's search pill
  (``library_overlay_draw``), so it covers neither the pill nor the middle of the scene. It keeps clear of everything
  the Library drew over the view in that frame (the shapes its ``Painter`` recorded, clipped to the scrolled grid, the
  drag ghost left out: an open search or browse panel, a download's progress bar under the pill), taking the first
  clear spot below, right of or left of what it would cover, then the same along the bottom of the view. Where none
  is clear (a free span under about 600 pt with the browse panel open, or a view under about 600 pt tall and 1000 pt
  wide with search open) the note is not drawn: it never covers the Library, whose open panel shows the view is busy.
  The Library's draw handler is registered before the note's, so the note reads this frame's shapes.
  Its state is per region (each view of a quad view has its own); a file load clears it, and the timer forgets a
  freed view within a second.
* **What**: a card-kit ``PANEL`` pill with a ``LINE`` border and the sentence in ``TEXT``; drawing only, no input.
* **Cycles**: a Rendered view shows nothing of the scene until Cycles' first result: on a first GPU run it loads or
  compiles its kernels for seconds to minutes ("Loading render kernels" in the hidden info text; Metal compiles them
  the first time), then syncs the scene and builds the BVH. Its viewport display driver keeps
  ``RenderEngine::angelo_first_result_pending`` true from its creation until the first result is uploaded (copied on
  the main thread at each draw, under the GPU context lock uploads take, so the frame that first shows a result is the
  one that clears it), and the external draw engine (``draw::external``) reads it after ``view_draw``. Only the first
  result counts, so a reset while navigating never shows the note. A paused view (the header's pause button, or the
  automatic pause during a final render or bake, ``RE_ENGINE_VIEW_PAUSED``/``_AUTO``) is waiting on purpose, not
  preparing: no note while it stays paused. A session that failed clears the flag: Blender's info text shows the
  error, but in Director, which hides it, the view stays blank with no word, as it would in stock Blender with text
  info off. An add-on engine that never sets the field never shows the note. Such an engine prepares outside the
  draw, so its note waits ``SHOW_DELAY`` (0.25 s) before showing, and a first result that comes in a frame or two
  never flashes it; EEVEE's shows at once, since its first preparing frame can be the one left on screen.
* Upstream (5.3.1, 5.4 ``main``) still clears the view and writes the info-text line, and has no per-view way to ask
  whether a view is waiting; nothing there replaces this. 5.4 ``main`` adds a ``RegionView3D`` runtime member
  (8aa8277e29a), a possible later home for the flag. Cycles' display driver reads ``RegionView3D::rflag`` beside the
  Angelo lines, which 5.4 renames: a textual merge conflict there, no change of meaning.

Installed engines
=================

Angelo cannot bundle a proprietary engine (it is GPL-2.0-or-later), but a person can install one as an add-on, and
Angelo treats it as a first-class choice with the same safety rules as any other add-on code:

* **The switcher lists every registered engine**: after EEVEE and Cycles come Workbench, any other engine Blender
  ships (Hydra Storm when enabled), and every engine an add-on registered (``render_engines.others``: ``bpy.types.RenderEngine`` subclasses, an add-on's own base classes
  included), each under the name its add-on gives it, never translated, with the add-on's module in its why line.
  The list is read when the dropdown opens, so enabling or disabling an add-on shows at once. Choosing one sets only
  the engine: the Cycles presets and the GPU setup are Cycles' alone. An engine is an add-on's when its module is
  outside the shipped scripts (``render_extensions.addon_engines``), the same test a render job uses.
* **The agent's ``render.engine``** (``action_properties``) accepts any registered engine: the value is checked by
  RNA when it is written, so an engine that is not registered (4.x's ``BLENDER_EEVEE_NEXT``, an uninstalled
  add-on's) is still refused. ``angelo_scene_settings`` lists the installed add-on engines as ``installed_engines``
  with a short note, **only when there are any**, so a stock install's prompt and reads are unchanged; the guidance
  sentence naming Blender's three engines is unchanged for the same reason.
* **The same approval as rendering with one.** Setting an add-on engine starts its code (its viewport render in a
  Rendered view, its update callbacks), so Auto asks before a scene program sets ``render.engine`` to one
  (``render_extensions.engine_edits``, read by ``controller._auto_bounded``; Ask already asks for every edit). Only
  ``angelo_scene_program`` carries ``property_set`` on the scene (a batch takes cubes and transforms,
  ``property_keyframe`` keys object paths), so the check reads that program's operations list once and never a
  sculpt stroke's points. ``addon_engines`` is cached while the registered engine classes are the same, so the top
  bar's draw pays a short class walk, never the file checks.
  Rendering with it then needs the render approval that already names it as extension code, and a rendered look
  with it is refused with that route (``render_extensions``, "Uses").
* Proof: ``test_native_render_engines`` (``InstalledEngineTests``), ``test_native_property_set`` and, in the app,
  ``test_blender_installed_engines`` with a stand-in engine add-on in the test folder (``installed_engine_fixture``),
  which renders through F12 like a real one.

Setting up an installed engine
------------------------------

A vendor's installer knows Blender, not Angelo: it puts its engine add-on (often a small loader pointing at the
vendor's own install folder) in Blender's add-ons folder for this version, ``~/Library/Application
Support/Blender/5.2/scripts/addons`` on macOS (``blender_folders`` names it on every platform), whether or not
Blender is installed. Angelo sets such an engine up itself, so nobody needs Blender:

* **Found, never run** (``engine_setup.found``): the switcher lists, after the engines that are on, every add-on of
  category ``Render`` that is not on yet, from Angelo's own add-ons folders and from Blender's for this version,
  under the add-on's own name with "Installed, not on in Angelo yet: choose it to set it up". Its ``bl_info`` is read
  as text (``ast.literal_eval``); nothing third-party runs before the click. Angelo's shipped add-ons are never
  listed. Blender's folder is read again when it changes, so an install shows without a restart.
* **The click is the consent** (``angelo.render_engine_setup``, which takes only a module name and finds its folder
  again: never a path from the caller): an add-on from Blender's folder is linked into Angelo's add-ons folder (a
  symbolic link; a directory junction on Windows; else a copy of a small add-on), so the vendor's updates and
  uninstaller keep applying; it is enabled and kept on in the preferences; its engine becomes the scene's. An add-on
  that registers no engine is turned off again and its link removed; one that fails to enable leaves nothing behind.
* **The vendor's sign-in, from Angelo** (``engine_status``): an engine that needs its vendor's licence gets Angelo's
  corner card (card_kit, never modal, translated). Angelo asks the vendor's **sign-in service** first, without
  importing the add-on (V-Ray: Chaos' Unified Login Agent, whose port is in ``~/.chaos/UnifiedLogin/run/port``), so
  the vendor's own error dialogs never appear: while it does not answer, the card says so with **Retry** and, where
  Angelo can, **Restart it** (macOS: the agent's launch agent), and a set-up waits there, turning nothing on, until
  it answers. Then **Starting** for ``GRACE`` seconds, **Sign in to <vendor>** while there is no licence (and **Use
  the free edition**, through the add-on's own operator and its own confirmation, never toggled back to paid), and
  **Ready** with the edition. A licence Angelo cannot read closes the card rather than guess. The switcher's row
  says the same ("sign-in service isn't answering", "Needs a <vendor> sign-in"). The service is checked, and
  restarted, on a worker thread, at most every two seconds: a menu or card draw and a click read the last answer
  and never wait on its socket or ``launchctl``; until a first answer the engine reads as starting, and a set-up
  goes straight on only when the service answered within those two seconds (else it waits in the card).
  The buttons call the add-on's **own** operators, which open the vendor's own window; Angelo never asks for or sees
  the account's credentials. ``engine_status.VENDORS`` names, per add-on module, the service check, the licence
  read, the operators and the restart; it holds V-Ray's entry only, and an engine without one is ready once on.
  The card also opens when the switcher chooses an installed engine that is not ready.
* **A Render add-on that is no engine** (a render-farm client, a preset tool) is turned off again after its click and
  not offered again until its files change.
* Isolation Angelo applies (a worker's or test's temporary folder) does not hide the vendor's service: it is found
  from the person's home folder. Automated runs never set an engine up (only a click does), and a background Angelo
  never starts an add-on's engine (Background processes).
* Proof: ``test_native_engine_setup`` and, in the app, ``test_blender_engine_setup`` (a stand-in vendor add-on in a
  private "Blender add-ons" folder, set up from Director's dropdown, rendering, and its sign-in card going from
  Sign in to Ready through the add-on's own operator).

Background processes
--------------------

A background Angelo (a parallel-edit worker, the external MCP's headless session, an offscreen-draw child) has no
window. Angelo cannot tell whether an add-on's engine works without one, and some end the whole process: V-Ray for
Blender's Community Edition exits when it starts its render server with no window, which it does as its add-on
registers, and a commercial V-Ray that cannot get its licence exits after about 120 s. So:

* **No render starts on an add-on's engine in a background Angelo** (``render_extensions.refuse_headless``): a render
  job (still or animation) and a look are refused when admitted and again when they start, telling the agent to
  render from a chat in Angelo's window. Every scene the render renders with its own engine counts
  (``render_reach.rendered_scenes``: the scene, the scenes its compositor's Render Layers and Render-source
  Cryptomatte nodes render, and its Camera-input scene strips, followed in turn); the approval's engine line reads
  the same scenes, so a look in the window never runs another scene's add-on engine without approval either.
  Blender's own engines (EEVEE, Cycles, Workbench, Hydra Storm) render there as before. The reason is one fixed
  sentence: English to the agent, and translated where a job card shows it to the person.
* **Engine add-ons are lead-only** (``angelo_lead_only_addons``, installed by the startup module
  ``angelo_lead_only.py``): in the background processes Angelo starts (a parallel-edit worker, the external MCP's
  headless session: ``--background`` with ``ANGELO_HEADLESS=1``), Blender's ``addon_utils.enable`` is wrapped before
  the first add-on loads (Blender registers startup modules first) and holds back every render engine add-on without
  importing it: a legacy add-on whose ``bl_info`` category is Render, or an extension tagged Render, outside what
  ships with Angelo. None of its code runs there, so no route (an Angelo job, an approved script calling Blender's
  render or bake operator, a direct operator call) can start its engine, and nothing of it can end the process at
  registration or later (V-Ray's Community Edition exits as it registers without a window; a paid V-Ray without its
  licence exits about two minutes later). Workers also start with factory settings, so they load no person's add-on
  at all; the headless session loads the person's other add-ons as before. A person's own ``Angelo --background``
  run is not Angelo's child and is unchanged.
* **Known gap** (no crash): where an engine add-on is not loaded, Blender reads the scene's engine as its first
  engine, so a render there of a scene set to an add-on's engine uses EEVEE without saying so. Python cannot read the
  stored engine name; closing it needs that name from the application (a read-only RNA property).

Machines without a GPU
----------------------

Angelo is not built for a machine without a GPU, and a person never reaches a render there: a windowed Angelo refuses
to start, with Blender's own "Unsupported Graphics Card Configuration" dialog (OpenGL 4.3 or newer required), and one
whose windows got a context while the draw manager's was refused exits with the "Platform Unsupported" dialog rather
than draw without one. A background Angelo does start, and there GPU-less use is refused, never a crash:

* **One capability check.** ``WM_gpu_is_available()`` (``wm_init_exit.cc``) is true once the GPU module is
  initialized. In background mode the GPU starts on demand, and the check makes that attempt itself, from whichever
  thread asks first (the draw manager's own background start does so from a job's thread too), serialized, so its
  answer is always the system's. The OpenGL backend reports support without probing, so the answer rests on whether
  the system gave a GPU context: on Microsoft's GDI Generic 1.1 (no GPU, a remote desktop, an outdated driver) it gives
  none. A refused context or an unsupported backend is remembered, logged once (``gpu.init``) and never retried, and
  ``DRW_gpu_context_create`` creates nothing. **Known gap (macOS, upstream's too):** when that first start comes from a
  job's thread, it also starts the background GHOST system there, which builds the application menus AppKit expects on
  the main thread; starting that system on the main thread first is planned for the next release.
* **Every GPU-drawn entry point refuses on it** with one translated message, "This needs a graphics card (GPU), and
  none is usable on this computer" (``WM_gpu_unavailable_message``): a render with a GPU-drawn engine (EEVEE,
  Workbench: ``RE_USE_GPU_CONTEXT``), a preview render on a job's thread included, and grease pencil composited over
  another engine's render (``engine.cc``), the off-screen 3D view draw behind previews and captures
  (``ED_view3d_draw_offscreen_imbuf``), light probe baking and ``Image.gl_load`` / ``gl_touch``. ``gpu.init()`` raises
  ``SystemError`` with the same text in English, because scripts (an agent's among them) read it; every other ``gpu``
  call already requires ``gpu.init()``. A render job's and the compositor job's own context
  (``RE_display_ensure_gpu_context``, which ``render.render('INVOKE_DEFAULT')`` reaches) is not created, and below the
  window manager the GPU module's own state guards what is left: no secondary context is made
  (``GPU_create_secondary_context``: the image module, sequencer prefetch) and ``GPU_offscreen_create`` returns
  nothing while it is uninitialized. ``test_native_gpu_capability_gate`` holds every entry point and every call that
  creates a context to this list.
* **The compositor keeps working.** Its device defaults to the GPU; without a context it composites on the CPU, its
  own fallback, so a Cycles render with compositing finishes (``test_blender_look`` runs on the GPU-less builders and
  proves it). A file saved in background mode has no thumbnail either way (``wm_files.cc``). Before 2.1.0 the null
  context was activated and Angelo ended with an access violation in ``WM_system_gpu_context_activate``; upstream
  Blender has the same unguarded constructor.
* **Proven on every machine.** ``ANGELO_QA_REFUSE_GPU_CONTEXT`` (honoured in background mode only, where the GPU
  starts on demand, and read once as ``WM_init`` starts, before Python runs, so no script can set it) makes the context
  refuse as such a machine does; the runner sets it for ``test_blender_gpu_unavailable`` (its ``main_first`` and
  ``thread_first`` variants: the first start on the main thread, or on a thread with nothing GPU on the main thread
  before), which checks each refusal, that nothing crashes (preview jobs, a camera-thumbnail save,
  ``render.render('INVOKE_DEFAULT')``) and that Cycles with compositing still writes its image.

A GPU machine pays one boolean test per entry point. The windowless native suites that render or draw on the GPU stay
``needs_opengl`` and skipped on the GPU-less Windows builders (``test_native_suite_opengl``): there they would only
show the refusal. The check is a heuristic: it counts EEVEE, Workbench, Hydra Storm and engines declared with
``bl_use_gpu_context``, the render operators and the ``gpu`` modules, in a suite's code and in Python it runs from a
string (a confined script), and a suite declares what it cannot see. A suite-level skip also skips that suite's checks
that need no GPU; they run on the GPU machines (the T4 run on Windows). No suite reads a caught exception's text for a
GPU refusal's words but ``test_blender_gpu_unavailable`` (its subject) and ``test_blender_parallel_workers``' one forced
offscreen failure (``REFUSAL_READS``), so a wrong refusal on a GPU machine fails there.

A bake whose render device fails
--------------------------------

When Cycles cannot bake on its device (GPU kernels that fail to load or compile, an allocation that fails, an
OptiX pipeline that does not link), its session ends with an error. Blender's bake read nothing of it: the bake's
progress callback never checks the session's error (the render's does), and ``RE_bake_engine`` always succeeded,
so the bake operator wrote its cleared images as the result and reported nothing. A texture-set bake on such a
machine produced blank maps (seen on a Tesla T4: kernels that could not compile, and OptiX kernels the 596.86
driver could not link).

Cycles now reports the session's error after a bake (``BlenderSession::bake``) and sets ``RE_ENGINE_BAKE_ERROR`` on
the engine; ``RE_bake_engine`` clears the flag on entry, stops at the first image that sets it and fails. The bake
operator then reports Cycles' message and "Problem baking object" (``bpy.ops.object.bake`` raises ``RuntimeError``
with both) and writes nothing.

* Nothing is written. With Clear Image off (Bake, Output) images keep what they held before the bake; with it on
  (the default) the bake cleared them before baking, as it always has, also for a cancelled bake. A bake of several
  images (UDIM tiles, several targets) is all or nothing, like a render: an error on one image discards the images
  already baked in that call.
* Each bake reports its own error, also when an earlier render in the same session (Persistent Data) reported the
  same message, and never writes it onto the last render's Render Result, which the bake shares the ``Render``
  with.
* An object no texel takes its result from is skipped before the engine sees it (``RE_bake_engine``): a
  Selected to Active source the rays from the active object never hit, or one with no surface (a metaball that is
  not its family's basis, whose surface the basis carries; empty text). Blender bakes each selected source with its
  own call and stops at the first that fails, so these must not fail: they bake as before.
* An object that texels do take their result from but that Cycles does not render fails the same way, saying why:
  the object sync records where it left the bake target out (``BlenderSync::get_bake_target_miss``) and the bake
  reports one sentence for it, "Cycles does not render this object, so nothing was baked from it: ..." followed by
  "all of its Ray Visibility options under Visibility in Object Properties are off" (all seven, Raycast included),
  "it is not shown in renders (Show In under Visibility, or Show Instancer under Instancing, in Object Properties)"
  or "it has no surface Cycles can render", or the sentence alone when the sync never met it. Blender then adds
  "Problem baking object" (or "Error baking from object" for a Selected to Active source). Before, such a bake
  reported success and baked nothing. Each sentence is translated (``sources.EXTRA_MSGIDS``).
* Simplify's Camera Culling and Distance Culling (Render Properties, Simplify, Culling) never leave out the object
  baked from: the active object, or the Selected to Active source being baked. Both are measured from the scene
  camera, which a bake does not look through, so before an object outside its view or beyond the distance margin
  baked nothing (stock Blender: an empty image reported as a success). Every other object they cull stays out of
  the bake, as in a render, and the object's own Ray Visibility still applies (``BlenderSync::sync_object``).
* A bake bakes from the object itself, never from an instance of it that another object makes (a collection instance,
  a Geometry Nodes or particle instance): Cycles bakes from the first object marked as the bake target, and every
  instance used to be marked too, so with the instancer's collection ahead of the object's the bake baked from an
  instance elsewhere, putting that place's light and occlusion into the object's texels. The object's own evaluated
  geometry (curves, text, metaballs reach Cycles as instances the object makes of itself) still counts. An object not
  shown in renders whose instances are fails as not shown, instead of baking from an instance.
* Persistent Data (Render Properties, Performance) keeps the session of an earlier render, and a bake after an F12
  render in it baked nothing and reported success, twice over: setting the bake target did not mark the scene for
  sync, so no object became the target, and the render's own "Combined" pass (empty in a bake) stayed beside the
  bake's and was the one Blender read back. Setting the target now syncs the scene, and the bake's pass replaces
  the scene's passes as a render's do (``bake_setup_pass``): the bake writes the same image as without Persistent
  Data. Possibly Blender issue #96300 ("empty transparent image", not reproduced there). Only a change of target
  (or depsgraph) resyncs, so the further images of one bake (UDIM tiles) add no sync.
* The kernel's pass state comes only from the passes that exist (``Film::device_update``): Cryptomatte is written
  only with its passes, and the Cryptomatte and AOV offsets are unused without them (AOV writes check it). A render's
  Cryptomatte setting kept by Persistent Data would otherwise have the bake write Cryptomatte samples at the
  render's offsets, past the end of the bake's much smaller buffer.
* Cryptomatte post-processing (sorting each pixel's ID slots) is decided from the scene being rendered, before any
  work is scheduled: it used to be decided after the first work was scheduled, from the previous render. Besides the
  bake, this changes one render: a fresh 1-sample render with Cryptomatte now sorts it (it was left unsorted), which
  differs only where a pixel holds several IDs. Upstream has the same order: a contribution candidate.
* A bake ends the Persistent Data session: the bake always freed the render's engine, and now frees the depsgraph
  it kept too (it was overwritten and leaked, upstream as well). The next F12 render syncs from scratch.
* The flag is C++ only: Cycles sets it; a Python ``RenderEngine.bake()`` cannot, so add-on engines bake as before.
  For an upstream submission an engine-agnostic way (an error set through the engine's report or RNA) is the
  likely shape. Upstream main has neither the check nor the flag (checked 2026-11-27).

Open Shading Language on OptiX and the NVIDIA driver
----------------------------------------------------

NVIDIA's drivers from 590 up to, not including, 610 cannot link the OptiX pipeline of Cycles' Open Shading Language
kernels in Blender 5.3 (Blender issue #163420, a driver fault NVIDIA fixed in the 610 drivers; the 580 drivers never
had it, and Blender 5.2's kernels still linked). A render with Open Shading Language on an OptiX device compiled those
kernels for about six minutes on a Tesla T4 and then ended with ``OPTIX_ERROR_PIPELINE_LINK_ERROR``, which names no
cause. A camera whose lens is an OSL script fails the same way with node shading, within seconds.

Cycles' OptiX device now reads the installed driver's version before it loads anything
(``intern/cycles/device/optix/driver.cpp``, called first in ``OptiXDevice::load_kernels``) and ends the render at
once with one sentence: "Open Shading Language cannot render on OptiX with the installed NVIDIA driver because of a
driver bug. Update the NVIDIA driver to version 610 or newer, or use a 580 series driver".

* The version comes from NVML, the management library every NVIDIA driver installs (``nvml.dll`` from the Windows
  system directory only, ``libnvidia-ml.so.1`` on Linux). It is loaded only when a render asks for Open Shading
  Language on OptiX, read once per process, and logged (``NVIDIA driver version: 596.86``).
* When the version cannot be read (no library, a failed call, text that is not a version) the check refuses nothing:
  the render goes on exactly as it did before this check, a broken driver's link error included.
* The check covers Open Shading Language as the shading system and an OSL camera script, together or alone.
  Renders with neither, CUDA, the CPU and every other device never reach it.
* The sentence is a constant, so it is translated like any report: Cycles hands its error to the render's report,
  which Blender looks up, and the Image Editor's render line now looks the same text up. It is listed in
  ``sources.EXTRA_MSGIDS`` because the extractor does not read Cycles.

Ambient Occlusion and Bevel node samples
----------------------------------------

The Ambient Occlusion and Bevel shader nodes are the only part of Cycles that takes several samples within one path
sample (their Samples setting). Under the blue-noise sampling patterns (Automatic, the default for renders and bakes)
each pixel owns a section of one shared sample sequence and its neighbours own the next sections. Blender indexed a
node's samples as ``sample * samples_per_node + branch`` inside that section, so they ran into the neighbouring
pixels' sections: neighbouring pixels and texels traced the same rays. Their noise correlated (0.16 to 0.36 between
adjacent texels in ambient occlusion and thickness bakes), and OpenImageDenoise could not remove it (about 1.1x less
error, against 2x to 5x on independent noise). Under Sobol-Burley (developer patterns) the index mask, sized for the
path samples, folded the node's samples onto the first ones.

``intern/cycles/kernel/sample/branched_index.h`` gives a node's samples sections ``samples_per_node`` times longer and
gives Sobol-Burley a mask sized for all of them. Every pixel's samples stay its own, and neighbouring texels' noise is
blue (correlation -0.04 to -0.08), so the texture-set bake's denoise ("Denoised maps" in ``long_jobs.rst``) removes it.

* The sections are counted in 64 bits. Past 2^32 sequence indices (pixels x samples x node samples: a 4096 x 4096
  bake at 64 samples with 16 AO samples, or 8192 x 8192 at 8 x 16) a 32-bit index would wrap and texels one power
  of two apart would trace identical rays (repeated UV islands at such offsets would repeat their noise). The high
  word picks another sequence instead, through a bijection that maps only 0 to 0, so pixels inside one 2^32 block
  keep the blue-noise relation and no two blocks draw from the same sequence. Sobol-Burley's mask covers the whole
  index past 2^31 node samples (Open Shading Language passes any count).
* The node samples follow the scene's Seed. The pixel index is scrambled with the Seed, so its high word, and with
  it the node samples' sequence, changes with the Seed; before, every Seed drew the node samples from the same
  sequence. This matters for the Bevel node: its normal is a normalized average, so at a few samples per path
  sample one sequence leaves a smooth offset over the whole image (up to about 0.01 in a curvature bake at 4 Bevel
  samples). That offset used to be the same for every Seed; it now scatters by Seed around the same expected value
  and averages out across Seeds, like every other sample dimension's error. More Bevel samples shrink it (32 or
  more for curvature maps). The same Seed draws the same node samples on every device.
* What changes: the noise, never the expected value, of every render and bake whose material has a Bevel node (2
  samples at least, 4 by default) or an Ambient Occlusion node above 1 sample (16 by default), under Automatic, every
  Blue-Noise pattern and Sobol-Burley, on every device and in the viewport. A 2.1 frame and a 2.2 frame of such a
  scene with the same seed no longer match pixel for pixel, and pixel-exact references of them need regenerating.
* What does not change: scenes without these nodes or with an Ambient Occlusion node at 1 sample (the index is
  exactly the path sample index), Tabulated Sobol ("Classic"), which draws every pixel from its own hashed pattern,
  and vertex-colour bakes, which Cycles always samples with Tabulated Sobol.
* Upstream Blender has the same indexing (checked on main, 2026-11-27) and no report of it: an upstream
  contribution candidate under the usual policy. Upstream would likely keep the function in ``pattern.h`` beside
  ``blue_noise_indexing`` rather than a header of its own.

V-Ray for Blender
-----------------

Checked 2026-10-30 and 2026-10-31 against Chaos' public pages, its add-on source and an install on Mac 1 (V-Ray
7.40.02 for Blender 5.2, arm64):

* **Version**: V-Ray for Blender Update 4 says it officially supports Blender 5.2; Update 3 (2026-06-15) added 5.1.
  Its engine is ``VRAY_RENDER_RT`` ("V-Ray"). Platforms: Windows, Linux and macOS on Apple Silicon (Blender 5.0+);
  GPU rendering is CUDA/RTX and AMD HIP (Metal not confirmed).
* **Install, with no Blender**: the Chaos installer (``vray_74002_blender520_dr2_bigsur_arm64.dmg``) installs V-Ray
  under ``~/Library/Application Support/Chaos/V-Ray for Blender 5.2``, the Chaos License Server, the Unified Login
  Agent (a login agent on ``127.0.0.1``) and Chaos Cosmos, and writes a three-file loader (``__init__.py``,
  ``install_location.txt``, ``blender_version.txt``; ``bl_info`` category Render) to Blender's add-ons folder. Its own
  install script (``uninstall/blender_install.xml``) never looks for Blender: the loader's folder defaults to
  ``$HOME/Library/Application Support/Blender/5.2/scripts/addons/vray_blender`` whether Blender exists or not, and
  its Advanced page lets the person change it (Angelo's add-ons folder works too). So the person runs Chaos'
  installer as published (an administrator password for the licence components, and its own EULA), then in Angelo:
  engine button > **V-Ray For Blender** ("Installed, not on in Angelo yet") > the card's **Sign in to Chaos**. The
  installer's command line can also unpack the add-on alone (``<installer>.bin -gui=0 -unpackInstall=<folder>``),
  but that copy lacks the licence components. The add-on keeps its settings under
  ``bpy.utils.user_resource('CONFIG')/vrayblender``, Angelo's own configuration folder; nothing in it assumes the app
  is named Blender.
* **In Angelo**: it loads, registers ``VRAY_RENDER_RT``, appears in the switcher under its own name and starts its
  render server (V-Ray 7.40.05, AppSDK 5.6.4). Its licence: ``VRayBlenderLib.hasLicense()``; its edition: the
  add-on's own ``community_edition`` preference, which its licence window's "Switch to Community Edition" and its
  ``vray.switch_license_type`` operator set (the card's Use the free edition calls that operator, so nobody ticks a
  preference). Its sign-in window is ``vray.show_account_status`` (Chaos' account dialog, with Sign in). Without a
  signed-in account the server reports "Cloud-Licensing: There are no active user details (-91)" and F12 writes a
  black frame. Without the licence components at all (the unpacked add-on alone) it reports "The Chaos License
  Server is taking too long to respond" and after about 120 s **terminates the whole application**; Angelo's
  auto-save and recovery are what protect that session.
* **Free tier**: V-Ray Community Edition (from 2026-04-14): up to 2560 × 2560, 8-bit output, no batch or headless
  rendering (Angelo's render jobs run in its window, so they are unaffected; see Background processes), a 90-day
  licence renewed for free, a Chaos account required.
* **Materials**: V-Ray renders Cycles node materials, Principled BSDF included, for a supported subset of nodes, and
  can convert them to V-Ray materials (Convert to V-Ray Material, or the scene-wide Convert Materials). Materials
  Angelo's agent builds (Principled BSDF with image textures and the common utility nodes) are expected to render,
  but nodes outside Chaos' supported list render differently or not at all: compare an EEVEE or Cycles render
  before trusting a V-Ray one, and convert for production.
* Other engines follow the same path: BlendLuxCore (GPL-3.0; 2.11 supports Blender 5.2 on macOS arm64, Windows
  and Linux, installed as an extension zip that downloads its ``pyluxcore`` wheel from PyPI) and Octane's add-on
  (needs its own Octane Server). Corona has no Blender version.

AI render
=========

AI render is an action, not an engine: it restyles the scene camera's view and leaves the scene and its engine as
they are. It runs through an ordinary Generation Flow, so everything Generation Flows guarantee holds (one itemized,
priced generation; reuse; run cards; outputs in the Media Studio library), and the person can open the flow and
change it.

* **The flow**: the ``ai_render`` template (``flow_templates``): **Camera** (Scene Capture of the scene camera in
  Material preview at 1024 px), **Style** (Text) and **AI render** (Generate image with an English restyle prompt
  that keeps the camera, composition, poses and proportions and changes only the look). Its role prefers Nano Banana
  2.1, then Seedream 5.0 Pro, then Nano Banana Pro and Nano Banana 2; any ready image account still runs. One flow
  per document, found by its mark (``angelo_ai_render`` on the node tree), never by name; it is created on the first
  render.
* **The card** (``ai_render_card``, a ``card_host`` card over the 3D view, Angelo's card look): the camera it uses,
  the style (a text field holding the last style), the account and model (Nano Banana and Seedream first), what it
  is billed to and the price estimate (``flow_prices``; "price unknown" when the table has none), and **Render**.
  Without a camera or a ready image account it says so and Render stays off; Connect opens AI Providers.
* **The click is the approval** (``ai_render.start``): it writes the style, account, model and the camera's ratio
  (the nearest of Media Studio's 1:1, 16:9, 9:16, 4:3 and 3:4) into the flow, plans it (which captures the view:
  local and free), and starts only when the plan is exactly one generation of the AI render step at the price the
  card showed. Anything else (a step the person added, a changed price) is refused with a line saying to run the flow
  from its editor, whose dialog itemizes it. An unchanged style, account and scene would reuse the last image, so
  the click advances the step's take (Media Studio's Redo) and makes a new one.
* **Nothing else spends money.** Return in the style field only ends the typing; a Render already clicked, or a run
  of this flow still going (queued behind a full library included), refuses another (``RUNNING_ALREADY``). The
  click is a transaction: a refusal puts the flow's steps and the step's take back as they were. Before approving,
  ``wired_as_shown`` checks the flow still does what the card says (the camera capture as the only reference, the
  Style text as the only prompt input, the template's prompt); a flow changed in the Node Editor is run from there.
  A started run is an Undo step of its own.
* **While it runs** the card moves to the 3D view's corner and stops taking input, so the person keeps working;
  Close leaves it running and Stop ends monitoring as a flow's Stop does. When it ends the card offers **Open in
  Media Studio** (the Image tab) and **Render again**, or shows the provider's error; a run that ends after the card
  was closed brings it back once with the result.
* **Remembered** (``ai-render.json`` in the state folder): the last style, account and model, per person.

Colour configuration
====================

Blender 5.3 lets a Project switch the OCIO configuration at runtime (ACES 1.3 and 2.0 among the built-in ones, as
``ocio://`` URIs), and reopens a project on start-up. Those configurations name their colour spaces and views
differently ("sRGB - Texture", "Raw", "Un-tone-mapped"; no "Non-Color", "sRGB" or "Standard"), so Angelo never
writes or compares one by name (``color_spaces.py``; ``test_native_color_spaces.py`` refuses names elsewhere):

* **Stored values** (pictures drawn as they are, data maps) use the configuration's data role (``is_data``).
* **sRGB** is found as Blender finds it: the interop IDs ``srgb_rec709_scene`` and ``srgb_rec709_display``, then
  the common names of configurations without them, then the default byte role.
* **An un-tone-mapped view** (the video encode) is "Standard", else "Un-tone-mapped", else "Raw".
* **Rules** judge a kind (``srgb``, ``data``, ``other``) that the facts record beside the name
  (``engine_preflight.rst``, ``colour_space``).

Validation
==========

* Unit: ``device_optix_driver.*`` in ``cycles_test`` (version text that is and is not a version, the drivers on
  both sides of each bound, Open Shading Language on and off, an OSL camera alone, an unknown version). Host:
  ``test_native_cycles_optix_osl_driver`` (the check runs before anything is loaded, the library comes from the
  system only, the sentence is one constant every language translates, the report and the Image Editor look it up).
* Unit: ``KernelSampleBranchedIndex.*`` in ``cycles_test`` (one sample per node is the path sample index for every
  pattern; neighbouring pixels' node samples share no sequence index under blue noise, and neither do pixels 2^32
  indices apart, and every 2^32 block has a sequence of its own; under Sobol-Burley every node sample stays distinct
  after the mask, past 2^31 of them too; an unknown pattern asserts). Host: ``test_native_cycles_branched_sampling``
  (the nodes reach the branched indexing through ``path_state.h`` and ``pattern.h``; the header ships with the kernel
  sources). The node-sample measurements (correlation, denoise gain at 16 to 256 rays on held-out shapes over 10 seeds
  each, bit-identity of renders without these nodes) are by hand, on Linux CPU and on a T4 with CUDA and OptiX.
* Render tests: the Cycles render-test scenes with these nodes (``shader/bevel``, ``bevel_mblur``,
  ``ambient_occlusion``, ``ambient_occlusion_only_local``, ``bake_raytrace/bake_bevel``, ``camera/osl_camera_bevel``,
  ``reports/principled_bsdf_bevel_emission_137420``) pass unchanged, with their folders' other scenes, on CPU: they pin
  Tabulated Sobol or one AO sample, so their images are identical to before. Forced to Automatic (blue noise), the base
  and the fix keep the same mean (within 0.03 of 255 per channel); the AO scenes take one AO sample, so they stay
  identical, and only the Bevel scenes exercise the change. No reference was regenerated. On a T4 with CUDA (the 2.1.0
  app's kernel, base and fixed, each compiled at run time) the same scenes (``osl_camera_bevel`` was not run there)
  pass the references as stored, and forced to Automatic the base and the fix keep the same mean (one bevel pixel
  differs by 1/255 between the two separately compiled kernels).
* Host: ``test_native_render_engines`` (choices and order, installed engines, presets read back, GPU only when set up, refused
  engines, the button's width, the dropdown kind and pressed states, glyphs, the template, accounts, ratio, memory,
  and the click as the approval: one priced generation, a new take, refusals); ``test_native_flow_menu``,
  ``test_native_flow_templates``, ``test_native_chat_destinations``.
* Host: ``test_native_engine_setup`` (found, never run; set-up links, enables and cleans up; the sign-in card's
  states and the add-on's own operators); app: ``test_blender_engine_setup``.
* Host: ``test_native_render_extensions`` (``HeadlessTests``: an add-on's engine refused in a background Angelo at
  admission and at start, for jobs and looks; Blender's own engines and the window unaffected).
* Host: ``test_native_preview_preparing`` (when the note shows, where it sits, its wiring); app:
  ``test_blender_preview_preparing`` (a new material's first Material Preview in Director: the note while
  EEVEE compiles from its first pending frame, gone after its minimum time, none in Solid or where Blender's own
  line shows).
* App: ``test_blender_render_engines`` (Director's button and dropdown, a Cycles choice that lands on the GPU and
  renders there, the Render menu, the AI render card's phases with a stand-in run), with screenshots in Director.
* Host: ``test_native_cycles_bake_device_error`` (Cycles reports and flags a failed bake session after it ends, without
  the render's de-duplication or Render Result, and a bake with no target; ``RE_bake_engine`` clears the flag on
  entry, stops at a flagged image and fails; the operator then writes nothing; an object without texels is
  skipped; the no-target report; setting a new bake target syncs the scene and the bake's pass replaces the
  scene's; Cryptomatte and AOV state follow the passes; the kept depsgraph is freed). By hand: a forced kernel-load failure (gdb returning false from
  ``ccl::CPUDevice::load_kernels``) bakes a blank image and reports success without the fix, and fails with "Failed
  loading render kernel, see console for errors" and "Problem baking object" with it; without the forced failure
  both bake the same image. An F12 render then an AO bake with Persistent Data: blank (no texel written, success
  reported) before, the same image as without Persistent Data after.
