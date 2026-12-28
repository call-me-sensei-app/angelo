<!-- SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd. -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Angelo Repository Instructions

This is the Angelo repository, built directly on Blender. This file is
the authoritative coding-agent entry point for **this Git checkout**. Paths below
are relative to its root.

Read [CONTRIBUTING.md](CONTRIBUTING.md#engineering-standards) before changing
anything. It contains the shared human-maintainability, performance,
agent-readiness, pre-change assessment, confidence, and validation rules.
[CLAUDE.md](CLAUDE.md) is only a compatibility entry point to these same rules.

## Working Contract

- Humans must be able to understand, debug, test, and maintain the code without
  AI. Prefer clear names, cohesive modules, explicit dependencies, and useful
  documentation over clever code or speculative abstractions.
- Before editing **any file**, inspect the relevant implementation and present
  the impact assessment, credible risks or a justified no-risk conclusion,
  evidence gaps, validation plan, and confidence from **0% to 100%** for each
  proposal. Do not invent risk, certainty, test results, or performance gains.
- Consider coding-agent discoverability and testability in every change. For
  application features, also assess the actual native tool/controller path.
  Preserve human usability, explicit approvals, and safety boundaries.
- **Feature Exposure & Discoverability Parity (mandatory for every new or
  modified feature).** Whenever you add a new user-facing feature, studio,
  render/export backend, or action, or materially modify an existing one, you
  MUST expose and update it across **every** discovery surface in the same
  change so neither humans nor external/built-in AI agents fall back to stock
  Blender workflows:
  1. **Typed contract & feature registry:** register/update its typed
     scene-program action/tool/RNA contract (when applicable), its
     `feature_guide` entry (`FEATURES` / `scope="FEATURE"`), its UI reach path
     in `doc/angelo/features.rst`, and its status in
     `doc/angelo/native_coverage.rst`.
  2. **All agent & MCP discovery surfaces:** wire it into the shared
     single-source guides (`agent_discovery_guides.py`, `agent_guidance.py`,
     `action_signature_card.py` `TASK_VERB_CHOOSER` / `_DOMAIN_RULES`,
     `agent_catalog_data*.py` routing hints & semantic aliases) so it surfaces
     consistently across built-in runtimes (Claude Direct/Plan, Codex,
     Antigravity/ACP), External MCP (`compact`, `deferred`, `full`, and
     `headless` via `headless_mcp_contract.py`), Headless Server MCP
     (`angelo_server_mcp.py` legacy + unified and `/v1/catalog`), MCP
     `angelo://guides/*` resources, and the offline `angelo guide` CLI.
  3. **Live readiness & prompt accuracy:** expose availability/capabilities in
     `system_readiness.py` / `scene_settings.py` / `angelo_query` for any new
     engine, backend, or optional dependency, and update stale prompt facts in
     `BLENDER_API_FACTS`, `codex_reference.py`, and `prompt_registry.json` so
     prompts never contradict shipped capabilities.
  4. **Verification within budgets:** add or update contract tests
     (`test_native_v400_agent_discovery.py`, `test_native_feature_reach_paths.py`,
     `test_native_v400_unified_headless_mcp.py`, and `prompt_audit.py sources`)
     proving end-to-end discoverability within prompt/MCP byte and line caps
     across macOS, Windows, and Linux.
- Fix the class, never the case. A fix must solve the general cause of a failure
  for any input, not the test, scene, prompt or benchmark that exposed it. Do
  not tune code, thresholds, defaults, word lists, special cases or model
  instructions to one case's names, wording, sizes or materials. Check a new
  instruction sentence or vocabulary across several unrelated cases first. Name
  the exposing case only in comments and documents, as evidence, and validate
  on held-out cases the fix was not developed on.
- Keep changes focused. Preserve unrelated edits, branch state, and upstream
  Blender behavior. Do not split or rewrite unrelated Blender files merely to
  satisfy an arbitrary size target.
- Cross-platform parity (macOS, Windows, Linux). Never ship a macOS-only
  feature, helper binary, packaging optimization, or size/performance claim.
  Every user-facing capability and build/bundle optimization must have working
  equivalents across macOS, Windows, and Linux behind a consistent interface;
  OS-specific code (Metal vs CUDA/HIP/oneAPI/Vulkan, Speech/Vision/COM/ALSA,
  signing/packaging) is an implementation detail, never a reason to leave
  Windows or Linux behind.
- Newer Blender first. Before designing a change to Blender's own code (C/C++,
  RNA and DNA, themes, the Python API Angelo calls, bundled libraries), run
  `python3 scripts/angelo/upstream_overlap.py overlap` on the branch, or with
  the paths you plan to touch, and read the release notes it lists. Prefer
  upstream's approach, names and data layout; when the newest release branch or
  `main` already does it, adopt or backport upstream's commit instead of
  writing our own. The pull request says what newer upstream does in that area
  and why Angelo differs where it does.
- Early adoption. A feature from a newer Blender than Angelo's base may be
  brought in now: backport upstream's commit when one exists
  (`upstream_overlap.py backport <commit>` shows whether it applies), otherwise
  build ours shaped like theirs (names, data layout, RNA). Mark it as early
  adoption in the commit or pull request and add it to
  `scripts/angelo/early_adoption.json`. At each base move
  `upstream_overlap.py early` lists every item against what upstream shipped,
  and the merge records keep ours, take theirs or merge, judged on quality,
  latency and cost.
- After implementation, report actual acceptance results, skipped checks,
  remaining risks, human/agent impact, and updated confidence per objective.
- Blender suites run only via run_native_suites.py; tests never see real
  provider logins (isolated HOME/CODEX_HOME/CLAUDE_CONFIG_DIR by default; only
  the billed eval harness opts in, with the account-2 profile). Every suite and
  host test imports `suite_isolation` first (`provider_isolation.py`), so a
  suite started by hand relaunches itself with that profile; the opt-in is
  `ANGELO_TEST_REAL_PROVIDERS=account2-profile:<path>`, never `~/.codex` or
  `~/.claude`. Before a billed start the account itself is read
  (`provider_accounts.py`): each profile must match the account its caller
  names, never one recorded in this repository: a Codex profile's id_token
  claims the ChatGPT account (`<path>|account=<id prefix>|<email>`, or
  `ANGELO_TEST_CODEX_ACCOUNT`), a Claude profile the Claude account
  (`<path>|account=<email or UUID>`, or `ANGELO_TEST_CLAUDE_ACCOUNT`); refused
  when none is named. Only an 8-character account prefix and an email domain
  are ever shown.

## Actual Code Layout

| Path | Responsibility |
| --- | --- |
| [source/blender/](source/blender/) | Native Blender integration; Console editor subtypes, RNA, window/editor lifecycle, and C++ sculpt kernels |
| [scripts/addons_core/angelo_agent/](scripts/addons_core/angelo_agent/) | Application-owned controller, provider adapters, tool schemas, dispatch, chat UI, staging, checkpoints, and task memory |
| [scripts/modules/_console_angelo.py](scripts/modules/_console_angelo.py) | Deferred native Coding Agent bootstrap |
| [scripts/modules/_console_angelo_genai.py](scripts/modules/_console_angelo_genai.py) | Native Generative AI editor bootstrap |
| [scripts/startup/angelo_default_layout.py](scripts/startup/angelo_default_layout.py) | Angelo startup layout |
| [scripts/angelo/](scripts/angelo/) | Native development build and scratch launch/recovery entry points |
| [tests/python/angelo_agent/](tests/python/angelo_agent/) | Dependency-free contract tests and actual Blender/GUI fixtures |
| [doc/angelo/](doc/angelo/) | Project-owned subsystem contracts and validation boundaries |
| [release/branding/angelo/](release/branding/angelo/) | Angelo branding assets |

Change native source directly in this checkout. The project does not use a
separate Python/C++ source-overlay tree. Angelo identifiers are real contracts:
the `angelo_agent` add-on module, `angelo_*` agent tool names and
`TOOLSET_VERSION`, `angelo.*` operator idnames and `ANGELO_*` class names,
`ANGELO_*` environment variables, the `angelo`/`angelo_genai` Console languages,
`Mesh.angelo_*`/`Object.angelo_*` RNA, `_angelo_*`/`angelo_*` saved custom
properties, the `angelo-agent` state folder and the external CLI protocol.
Saved preferences, keymaps, .blend files, chats and scripts depend on them; do
not rename one without a migration. Pre-rename names survive
only as compatibility fallbacks, each owned by one place: deprecated
environment spellings in `product_env.py`, folder moves in `data_migration.py`
and `state_migration.py`, saved custom properties and tool names in
`legacy_names.py`, and preference, keymap and Console-language renames in
`source/blender/blenkernel/intern/angelo_legacy_names.cc`. The complete list is
"Legacy names" in [the native build document](doc/angelo/native_editor_build.rst);
new code, tests and documentation never introduce them.

## Contracts to Read for the Affected Subsystem

- [Native editor and build](doc/angelo/native_editor_build.rst): Console-backed
  editor identities, independent input buffers, lazy bootstrap, save/load, the
  isolated macOS arm64 development build and the full-feature macOS arm64 build
  with its signing-readiness findings, and how .blend saves replace a link
  planted at their temporary name (a change from upstream Blender).
- [Python API changes](doc/angelo/python_api_changes.rst): what Angelo changes in
  Blender's Python API, by release (arguments that may not be None, parameters now
  required), for add-on and script authors.
- [Application identity](doc/angelo/app_identity.rst): the one JSON source of
  product, vendor, bundle/package ids, GUIDs, folder names and links, the
  side-by-side rules with a stock Blender, the window chrome colour (title bar
  and top bar) and its text-contrast rules, the installer artwork (disk image
  window, WiX bitmaps) and the text it must carry, and the migration of older
  settings.
  Never hard-code one of those values elsewhere.
- [Agent integration](doc/angelo/agent_integration.rst) and
  [native execution](doc/angelo/agent_execution.rst): established provider
  sessions, direct typed dispatch, request ownership, staging, previews,
  visual observation (viewport views, bounded rendered looks and finished
  pictures, their budgets and what each leaves unchanged), acceptance,
  cancellation, and Undo. [Pictures beyond the viewport](doc/angelo/view_sources.rst):
  Image pixels, UV layouts, weights, colour attributes, render passes, the
  person's editors and motion strips, never loading a file or showing code,
  credentials or paths.
- [Agent-script confinement](doc/angelo/script_confinement.rst) and
  [grant operators](doc/angelo/grant_operators.rst): what every agent script is
  refused at run time (Angelo's private state, grants, other programs, native
  code, unhooking), work it leaves running confined, and the residual risk.
- [Native agent chat](doc/angelo/agent_chat.rst): the chat editor's composer, usage meter,
  model, effort and Fast controls, approval modes and cards, attachments,
  collaborators, web and file tools, request snapshots and opt-in voice.
  [Goal mode](doc/angelo/goal_mode.rst): a goal held and measured across turns.
  [Plan mode](doc/angelo/plan_mode.rst): plan first, read only, then the person's
  Go on the plan card builds the chosen approach.
- [Checkpoint policy](doc/angelo/checkpoint_policy.rst) and
  [task memory](doc/angelo/task_memory.rst): explicit snapshot boundaries,
  deduplicated storage, automatic retention, document binding, and evidence
  invalidation.
- [Scene intelligence](doc/angelo/scene_intelligence.rst) and
  [local verification](doc/angelo/local_verification_and_recipes.rst): bounded
  observations, current handles/revisions, live data-path reads and .blend file
  summaries with what they never return, closed recipes, and result checks.
- [Native sculpting](doc/angelo/native_sculpting.rst): native kernel ownership
  and sculpt/Undo safety.
- [Voxel remesh guard](doc/angelo/voxel_remesh_guard.rst):
  the measured estimate every voxel remesh is checked against, and its dialogs.
- [Rigid body teardown](doc/angelo/rigid_body_teardown.rst): Bullet bodies,
  constraints and worlds freed in any order (Undo, file load, removed objects).
- [Retopology](doc/angelo/retopology.rst): field-aligned quad retopology (the
  self-contained core in `geometry/intern/retopology`, its intake of broken
  meshes, features, symmetry and facts), Object > Retopology and the agent's
  `RETOPOLOGY` job, and how it is measured against QuadriFlow and voxel remesh.
- [Hand rigging](doc/angelo/hand_rigging.rst): the read-only hand tools (detection
  by bone layout, joint frames from the forearm, skin contact, the fold-to-limit
  fist as ``bone_set`` operations), their guidance and the glTF weld of agent imports.
- [Bake Auto Smooth](doc/angelo/bake_auto_smooth.rst): Object > Bake Auto Smooth
  writes Smooth by Angle into a mesh shared by many objects once, exactly or not at all.
- [GPU subdivision status](doc/angelo/gpu_subdivision_status.rst): why the Subdivision
  modifier subdivides on the CPU, its runtime status field and its panel labels.
- [Select Through](doc/angelo/select_through.rst): the 3D viewport toggle that lets
  box, lasso and circle selection reach hidden elements in solid display, which
  native paths read it and which never do.
- [Tension map](doc/angelo/tension_map.rst): the native Tension modifier (signed
  stretch and compression attributes against a rest shape), the 3D view's tension
  overlay, the + menu's one click and card, and their measured cost.
- [Flesh](doc/angelo/flesh.rst): the native Flesh modifier (joints swell and tighten from the pose, colliders
  press in with a dip and a bulge, every distance a multiple of the measured thickness), the + menu's one click and
  card, and the agent's typed ``modifier_add`` of ``FLESH`` (colliders: a collection by name).
- [Animation layers](doc/angelo/animation_layers.rst): several layers per layered
  Action (upstream's data, Angelo's mute and solo bits), upstream's NLA blend math,
  keys into the active layer solved through the stack, anchoring, merge down and
  flatten, the panel, + menu row and the agent's ``angelo.anim_layer``.
- [Viewport UV checker](doc/angelo/uv_checker.rst): the 3D viewport's UV checker (grid,
  checker, texel density, stretch, flipped UVs) drawn by the overlay engine from each mesh's UVs,
  never touching materials; its card and controls, and the agent's ``UV_CHECKER`` look.
- [Detail Kit](doc/angelo/detail_kit.rst): panel greebles on chosen faces, fasteners, grilles and
  quilted cloth on them, catenary cables and pipes between anchors, and the node-group kit, all
  seeded Geometry Nodes written by code; the ``detail_panels``/``detail_pieces``/``detail_cables``
  declarations and their checks.
- [UV inspection](doc/angelo/uv_inspect.rst): the UV editor's overlay of overlapping, too-close,
  flipped and out-of-bounds UVs, its counts, Select Inspected and ``bpy_extras.uv_inspect``.
- [Face expressions](doc/angelo/face_expressions.rst): ARKit's 52 expression shape keys fitted to
  any head from landmarks the person confirms (proposed from openings, eyeballs and the face's
  surface), the control board's drivers, face capture by ARKit name, and the checks the agent reads.
- [Pixel Art](doc/angelo/pixel_art.rst): a mesh set up as pixel art (an even texel
  density on its own UV map, islands on the texel grid, its look baked into a palette,
  nearest sampling), the Pixel Pencil's whole-texel strokes through the native
  ``_bpy._angelo_texels`` writer (one Undo step each), the export and the agent's checks.
- [Native coverage checklist](doc/angelo/native_coverage.rst): what agents can
  do natively, partially, or only through reviewed Python, with coverage
  metrics; update it with every action kind you add or change.
- [External coding-agent CLI](doc/angelo/external_cli.rst): the
  off-by-default local `angelo` transport, read-only in phase 1, with its
  allowlist, envelope, exit codes, authentication, and validation fixtures.
- [Generation Flows](doc/angelo/generation_flows.rst): node-tree GenAI flows,
  input keys and reuse, one itemized approval per run, and the run cards.
- [Web export and live preview](doc/angelo/web_export.rst): one-step web-ready
  glTF for Three.js, its findings and size budget, and the loopback browser
  preview that re-exports after every change.
- [Engine-contract preflight](doc/angelo/engine_preflight.rst): what Godot's,
  Unity's, Unreal's and Three.js's importers do with a scene, each rule's engine
  source and versions, the typed fixes (one Undo step), and the re-import
  comparison that runs after a web export and an engine-link save.
- [Engine export and the native FBX import](doc/angelo/engine_export.rst): FBX and
  glTF for Unity, Unreal and Godot with each engine's preset and a read-back that
  proves the file; bone orientation on File > Import > FBX; the engine proof.
- [Angelo's features and where to find them](doc/angelo/features.rst): the people's guide to every
  major feature and its + menu path; the agent reads the same list (``feature_guide``, the ``FEATURES``
  lookup), and a host test keeps the menu, the list and this page together.
- [Engine live link](doc/angelo/engine_link.rst): one loopback listener and
  session for every game engine, the per-engine asset adapters, who hears live
  and save-time frames, the transport and record, and the working files.
  [Godot live link](doc/angelo/godot_link.rst): the Angelo Link Godot plugin,
  the live preview that never enters the Godot scene, and save-time write-back
  and re-import. [Web live link](doc/angelo/web_link.rst): a developer's own
  Three.js page through its dev server's plugin (`@call-me-sensei/angelo`), node
  identity in live scenes, and the canvas capture `angelo_view` WEB asks for.
- [Game physics](doc/angelo/game_physics.rst): `Object.angelo_physics` (body,
  collision shape, fitting), written as OMI_physics_body/OMI_physics_shape by
  every glTF export from the glTF add-on (`io_scene_gltf2/angelo_physics`, live
  in background sessions too), the tree Godot's importer needs, reading it back,
  Godot name suffixes, the findings and the agent's `property_set` paths.
- [Unity live link](doc/angelo/unity_link.rst): the Unity package
  (`unity_package/com.hyperbond.angelo-link`), its preview that never enters a
  Unity scene, and the Angelo-side changes a second engine needs.
- [Unreal link](doc/angelo/unreal_link.rst): the Unreal plugin's save-time
  sync (no live preview until the C++ layer, 1.0.8), sourced findings, phases
  (`unreal_plugin/AngeloLink`; the remote-execution draft is test tooling,
  `tests/python/angelo_agent/unreal_link_e2e/unreal_link_remote.py`).
- [Game-ready check](doc/angelo/game_ready_check.rst): the read-only
  ``angelo_game_ready_check`` (Hausdorff, silhouette IoU, pixel error, UV,
  normal, skin-weight and collider facts for a mesh and its LODs), the native
  ``_bpy._angelo_reduce`` module and its meshoptimizer version check, and what
  is unverified on Windows and Linux.
- [Background jobs](doc/angelo/long_jobs.rst): renders, bakes and exports as
  Blender's own jobs with progress, Cancel, restored settings and safe outputs;
  long or unbounded work uses this contract, never a typed program.
- [Render a region over the last render](doc/angelo/render_region.rst): a region
  of the last render rendered again into it, every pass kept bit for bit outside it
  (compositing runs again on the whole frame),
  the render window's pills, Revert Region, the agent's ``RENDER_REGION`` job and
  the native pipeline hooks behind them.
- [Render engines and AI render](doc/angelo/render_engines.rst): Director's engine
  switcher and the Render menu (EEVEE, Cycles Preview/Final on the GPU), and AI
  render: the camera's view restyled through a Generation Flow in one priced click.
- [Unreal 5.9 render engine](doc/angelo/unreal_render.rst): out-of-process Unreal
  Engine 5.9 ``-AgentEditor`` render engine (``ANGELO_UNREAL``) for Rendered
  viewport and F12/animation rendering across macOS, Windows, and Linux.
- [Angelo Library](doc/angelo/library.rst): the free public catalog powered by
  ToonLab: its static versioned index and how it is built, the verified download
  cache, the 3D view's search pill and browser, drag-and-drop import (models,
  materials, HDRI worlds), provenance and credits, and the agent's library tools.
- [Files from the web](doc/angelo/downloads.rst): ``angelo_download``, the one
  way an agent brings a file from a link (scripts have no network): its card,
  public pinned addresses only, redirects, caps, type checks and safe names.
- [Team library and IPs](doc/angelo/team_library.rst): the signed-in team's
  library and IP tools, their untrusted-file checks, approvals and prompt cost.
- [Photo drop](doc/angelo/photo_drop.rst): a photo dropped on the 3D view opens
  Angelo's drop card (make a 3D model placed at the drop point, a chat reference,
  a material, a picture), which file handler takes the drop, and placement rules.
- [Generative Studio](doc/angelo/generative_studio.rst) and
  [AI providers](doc/angelo/ai_providers.rst): generation, authentication,
  billing, and approval boundaries; the team account, team connections and
  the Angelo gateway.
- [Managed policy](doc/angelo/enterprise_policy.rst): what an organization's
  IT department can lock (macOS managed preferences, Windows policy keys),
  where it is enforced, and team sign-in for administrators.
- [Releasing Angelo](doc/angelo/releasing.rst): the release procedure, in
  order: macOS Developer ID signing, notarization and the styled disk image;
  Windows Authenticode with a Cloud KMS key; publishing the installers and
  verifying them; the update-feed key and feed; the GPL source archive and offer; the bundled agent runtime (building, checking,
  signing and its notices); what the app bundle ships from `scripts/angelo`;
  and which steps need the release's own signing credentials.
- [Updates, crash reports and release notes](doc/angelo/updates_and_reports.rst):
  the notify-only update check and its signed feed (key ceremony, publishing),
  the crash dialog, the report and its server contract, What's New and
  `CHANGELOG.md`, and what the website serves.
- [Shared UI components](doc/angelo/ui_kit.rst): the `ui_kit*` controls (chips,
  notices, code blocks, toggles, fields, dropdowns, rows, tiles, scrollbar, tooltip) every
  Angelo-drawn surface uses, in cards and on the chat canvas, and the one walk over
  windows and areas (`angelo_live_windows`).
- [Localization](doc/angelo/localization.rst): Angelo's interface in 21 languages,
  the second text domain and its catalogues (`locale/angelo`), how every string
  reaches `ui_text`/`IFACE_`, Arabic and right-to-left handling, the pseudo-locale and
  the rule that model-visible text is never translated.
- [Performance](doc/angelo/performance.rst): how agent work stays fast, the
  mechanisms and budgets of each hot path, the instruction ratchet and how to
  run it, and the measurements behind each design with their method and limits.
- [Fast-tier reliability](doc/angelo/fast_tier_reliability.rst): the patterns
  that cost cheaper models extra rounds or failures, the host's frame-change
  recovery, the harness's input isolation and the replay tools.
- [Agent stack](doc/angelo/agent_stack_integration.rst): toolsets 21 and 22
  (named objects in deltas, superseded plans, handle targets, reply-less
  edits), rate-limited (invalid) harness trials and how a gate run is graded.
- [GPT models through Codex](doc/angelo/gpt_launch.rst): the bundled agent
  runtime (a patched Codex) and its prompt-cache keys, Codex code mode,
  tool declarations and their budget, the prompt prefix, Codex typed plans
  and their strict schema, and the Codex side of the harness.
- [Scenario benchmarks](doc/angelo/scenario_benchmarks.rst): multi-turn
  builds (the bridge and the island) run on Angelo and Blender MCP against the
  same reference images, their closed checks and end-of-session scoring, the
  dry run that needs no provider, the trial-window recording, and how to run
  and add a scenario.
- [One-shot tests](doc/angelo/oneshot_tests.rst): one message with reference
  images per side and nothing after it; the contract, the fairness rules and
  what the MCP side's client is allowed, grading by closed checks and pixel
  checks, the path metrics, the time and cost caps, the dry run that needs no
  provider, and how to run a test.
- [Debug mode and asking why](doc/angelo/debug_mode.rst): the harness's
  opt-in diagnostic runs (`--debug-thinking` records Claude's thinking
  summaries, `--ask-why-on-miss` asks the agent about each failed check after
  grading), how they stay out of results and claims, and how to diagnose a
  miss.
- [Final measurement runs](doc/angelo/final_runs.rst): the driver for
  release-gate runs and for comparison runs against stock Blender with an MCP
  add-on on a frozen build: matched conditions, cold-start and returning-user
  columns, the quiet-machine guard, resume and the commands.
- [Prompt audit](doc/angelo/prompt_audit.rst): what each route's model
  actually received, read from recorded requests: the fact registry, foreign
  text per runtime version and per-route digests; a release check.
- [Model routing](doc/angelo/model_routing.rst): per-session prompt-cache
  TTL, per-model native contexts, Auto routing behind a measured gate,
  escalation, standing helper consent, capability profiles, how a measured
  model is admitted (implemented vs design is stated there).

Do not infer current behavior from an old test receipt or a planned feature.
Trace the current source and its tests before proposing a change. Keep subsystem
details in the existing project documents rather than duplicating them here.
