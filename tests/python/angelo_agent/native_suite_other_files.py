# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The files beside the native suites that are not suites: entry points the runner never launches, and helpers.

``native_suite_manifest`` re-exports both; ``test_native_suite_runner.py``
checks that every file of this folder is a suite, excluded or a helper. Update
this file whenever such a file is added or renamed.
"""

# Native entry points the runner never launches, with the reason.
EXCLUDED = {
    "showcase_light_sky.py": "Sky and Sun and the light tools' showcase renders (Cycles, minutes); run by hand.",
    "fab_linux_live.py": "LIVE, no account: the Linux Fab owners against the installed Chrome, outside Blender; run by "
                         "hand on a Linux desktop (doc/angelo/fab.rst, Linux).",
    "fab_linux_gui_live.py": "LIVE, signed in: Fab in the running app on the Fab QA machine with its kept sign-in; run "
                             "by hand there, never through the runner (its isolated home has no sign-in).",
    "fab_linux_relay_bench.py": "LIVE, no account: Chrome through Angelo's X11 relay against Chrome given the display "
                                "directly, outside Blender; run by hand on a Linux desktop (doc/angelo/fab.rst, Linux).",
    "fab_status_log.py": "LIVE QA aid: records the Fab panel's closed state fields while a person uses Angelo (no "
                         "account or page data); started by hand with --python on the Fab QA machine.",
    "fab_linux_ui_capture.py": "In-app capture driver for the Fab panel's signed-out states on the Fab QA machine "
                               "(X11 and Wayland, several languages and window sizes); run by hand there.",
    "chat_clipboard_desktop.py": "Prepares the disposable Windows system clipboard proof and verifies the running app's "
                                 "loaded sources; run by hand.",
    "kill_recovery_driver.py": "Kills, quits or fills the disk under a running render and relaunches (VFX audit A1); run by hand.",
    "blender_kill_recovery.py": "The in-app half of kill_recovery_driver.py; that driver launches it.",
    "bench_external_mcp_latency.py": "Per-call latency of Angelo's MCP server against stock Blender + MCP; run alone.",
    "check_external_agent_live.py": "LIVE, billed: a scripted MCP client drives every agent endpoint against Angelo's "
                                    "agent on a test connection store; run by hand in a Mac 1 slot.",
    "capture_split_proof.py": "Heavy, stock Blender: serial vs split ray-cast capture of a saved scene, byte for byte; "
                              "run by hand on an idle machine.",
    "check_mcp_discovery.py": "LIVE, billed: how often Codex finds Angelo's or Blender MCP's tools from a plain request.",
    "bench_commit_orphans.py": "Per-commit cost and memory of freeing replaced data on the production commit path "
                               "(about 30,000 IDs), against a build without it; run alone on a quiet machine.",
    "bench_parallel_workers.py": "Worker Blender start time, tool-call round trip and memory per worker; run alone.",
    "bench_chat_workspace.py": "What a chat's own folder costs a script in the app: a run and an open for a chat and "
                               "for none, ABAB on one build; background Blender, run alone on a quiet machine.",
    "bench_rna_hot_paths.py": "Comparative RNA hot-path instruction and time measurements; run through Mac 1's "
                              "performance queue, separately from functional suites.",
    "bench_uv_checker.py": "The viewport UV checker's draw time: off against main (ABAB) and on against a stock "
                           "checker material; launches builds, run alone on a quiet machine.",
    "bench_uv_checker_draw.py": "The in-app half of bench_uv_checker.py; that driver launches it.",
    "bench_pixel_art.py": "Pixel Art's set-up time by triangles (20 trials a size, p95) for the pixel_art "
                          "declaration's input_bound; background Blender, run alone on a quiet machine.",
    "bench_uv_pack_heldout.py": "Pack Islands' Search against Blender's packer as shipped on the held-out UV meshes "
                                "(ABAB, rule fixed before its first run); background Blender, run alone.",
    "bench_engine_preflight.py": "Export time with and without the engine preflight on a production-size scene (ABAB), "
                                 "and the engine link's save; run alone on a quiet machine.",
    "bench_result_brief_bytes.py": "Bytes a game-ready result and a parallel worker's first message put in front of "
                                   "a model, by request and worker count; host Python, no Blender; run alone.",
    "bench_export_snapshot.py": "export_snapshot.take's copy time by file size against CopyFile2, copyfile and a hard "
                                "link; standard library, for Windows; run alone.",
    "bench_game_ready_check.py": "The game-ready check's cost by phase and meshoptimizer against Decimate (ABAB) on "
                                 "held-out asset files; launches nothing itself, run alone on a quiet machine.",
    "bench_engine_skeleton.py": "What the engine-skeleton check costs unused (startup import and register, + menu rows, "
                                "handlers) and per check on a Rigify rig and a 60k-vertex skinned mesh; run alone.",
    "skeleton_rig_survey.py": "The engine-skeleton check on rig files given by path (the held-out survey); run by hand "
                              "with the rigs' paths.",
    "update_lines_shipped_client.py": "Release gate: a feed with release lines read by published apps (their paths "
                                      "are its arguments; doc/angelo/updates_and_reports.rst); run by the release.",
    "update_lines_probe.py": "Runs inside a published app for update_lines_shipped_client.py; that gate launches it.",
    "bench_live_view.py": "A live view's reload cost per worker save against document size, with a control; run alone.",
    "update_carry_over_gate.py": "Release gate: an earlier release's state carried to the candidate (two apps; "
                                 "doc/angelo/releasing.rst); run by the release, in a quiet slot.",
    "update_carry_over_phases.py": "The in-app half of update_carry_over_gate.py; that gate launches it.",
    "update_carry_over_seed.py": "Runs inside the EARLIER app for update_carry_over_gate.py; that gate launches it.",
    "update_carry_over_contract.py": "The same-base contract update_carry_over_gate.py judges its phases by; that gate "
                                     "imports it.",
    "update_carry_over_prefs.py": "Runs inside both apps for update_carry_over_phases.py: the preference values it "
                                  "compares (strings as digests); that gate's phases import it.",
    "bench_view_shader_wait.py": "GUI views after new materials, the old path against view_warm's wait; run alone.",
    "bench_first_draw.py": "Background or GUI: what the first draw of one object's new materials and of a new world "
                           "costs the main thread, and what the view after them still builds (inventory C5).",
    "bench_shader_compile.py": "Background Blender: a new material's EEVEE compile per kind, cold and cached "
                               "(view_warm.GRACE_SECONDS); run alone, niced.",
    "bench_game_physics_export.py": "A glTF export without the game physics extension, with it and nothing marked, "
                                    "and with physics marked (doc/angelo/game_physics.rst); run alone.",
    "bench_game_physics_panel.py": "The Game Physics panel's draw on a large skinned mesh, before and after the shared "
                                   "fit (doc/angelo/game_physics.rst); run alone, the two arms alternately.",
    "bench_worker_mirror_pump.py": "A worker chat's mirror cost per lead pump against chat size; no Blender, run alone.",
    "parallel_live_trial.py": "BILLED live parallel-agent trials (a lead and two workers); needs --authorize-billed-runs.",
    "parallel_live_session.py": "In-app driver started only by parallel_live_trial.py; refuses to run otherwise.",
    "bench_parallel_vs_single.py": "BILLED: parallel agents vs one chat, interleaved arms; needs --authorize-billed-runs.",
    "bench_parallel_grade.py": "BILLED vision grade of a bench_parallel_vs_single run; needs --authorize-billed-runs.",
    "bench_parallel_report.py": "The pre-registered verdict of a bench_parallel_vs_single run; sends nothing.",
    "parallel_dry_run.py": "Unbilled GUI dry run of both parallel-benchmark arms behind a scripted model; Mac 1 or a VM.",
    "parallel_dry_run_session.py": "In-app driver started only by parallel_dry_run.py; refuses to run otherwise.",
    "check_external_mcp_clients.py": "LIVE, billed: Claude Code and Codex calling Angelo over MCP; run by hand.",
    "check_app_policy_live.py": "LIVE, billed: a Claude Code allowed, then refused by the AI app policy; run by hand.",
    "bench_app_policy.py": "The AI app and add-on policy's per-call cost (no Blender, no model); run alone.",
    "measure_cli_round_trip.py": "The local CLI transport's round-trip time on this machine (Unix socket or named "
                                 "pipe), no Angelo or model; run by hand or by gcp_windows_mcp_live.sh on an idle "
                                 "machine.",
    "check_mcp_hidden_window.py": "LIVE, billed: a hidden-window Angelo through its MCP launcher on macOS; run by hand.",
    "check_mcp_hidden_window_windows.py": "LIVE, billed by default (Claude Code and Angelo's agent): a hidden-window "
                                          "Angelo through its MCP launcher on Windows, in a signed-in desktop session "
                                          "(the Windows VM's proof); --unbilled runs only the model-free steps; run "
                                          "by hand.",
    "measure_hidden_startup.py": "Unbilled: a hidden-window session's start-up time through the app's own launcher "
                                 "(macOS and Windows); run by hand on an idle machine.",
    "measure_startup_breakdown.py": "Unbilled: where an Angelo start's time goes on this machine (the parts "
                                    "measure_hidden_startup.py is made of); run by hand on an idle machine.",
    'team_cache_key_probe.py': 'Unbilled wire-level probe of the team cache key (fake console and gateway); run by hand.',
    "prompt_route_probe.py": "Unbilled: records what routes no trial covers send (fake endpoints) for prompt_audit.py.",
    "probe_downgrade_checkpoint_formats.py": "Manual: whether a RELEASED app (its own add-on) still lists and Restores "
                                             "a checkpoint in a newer record format; run by hand in a copy of the app.",
    "probe_downgrade_two_builds.py": "Manual: a RELEASED build lists and Restores the checkpoints THIS build wrote (producer "
                                     "and consumer are two app copies); run by hand.",
    "probe_scene_map_save_pre.py": "Manual: a checkpoint's scene map names the scenes as its file does when a save_pre "
                                   "handler renames them; run by hand in a copy of the app.",
    "route_parity_corpus.py": "Host CLI: builds route_parity_corpus/ from recorded chats or the native suite's results; "
                              "no Blender, run by hand.",
    'qa_reference_workload.py': 'Machine-factor reference workload; started only by qa_machine.py (run_native_suites).',
    'scenario_plan_replay_session.py': 'In-app scripted model started only by scenario_plan_replay.py; refuses otherwise.',
    'scenario_plan_replay.py': 'Unbilled replay of scripted plans through the real host; started by hand with a binary.',
    "long_session_replay.py": "Unbilled long-session replay with a scripted runtime (GUI); started by hand with a binary.",
    'benchmark_blender_batch.py': 'Performance benchmark of batch staging, commit, Undo and Redo by copies; run alone.',
    "benchmark_blender_stage_storage.py": "Native stage storage benchmark; compare sequential isolated processes.",
    "benchmark_blender_native_graph_build.py": "Native graph build benchmark; run alone after builds/tests stop.",
    "benchmark_blender_native_depsgraph.py": "Native graph performance benchmark; run alone after builds/tests stop.",
    "benchmark_blender_agent_execution.py": "Performance benchmark; run alone after builds/tests stop.",
    "benchmark_blender_detail_bounds.py": "The Detail Kit's limits timed at their sizes (20 trials); run alone, by hand.",
    "benchmark_blender_fingerprint.py": "Performance benchmark; run alone after native measurements stop.",
    "benchmark_confinement.py": "Per-script confinement cost (ABAB against a base build); run alone, by hand.",
    "measure_atlas_grow.py": "Measures bake_maps_atlas.grow's peak memory (the source of GROW_TEXEL_BYTES); run by hand.",
    "measure_sky_keys_playback.py": "Playback cost of keyed and still Sky and Sun skies (frame_set, small renders); "
                                    "run by hand, numbers recorded in sky_atmosphere.rst.",
    "benchmark_blender_startup_gate.py": "R2-compatible timings for whole document operations and confined agent "
                                         "work; run alone on a quiet machine.",
    "startup_gate_compare.py": "Host CLI comparing startup-gate benchmark timings against Angelo R2; no Blender, "
                               "run by hand.",
    "measure_sky_table.py": "Re-measures world_light_table.SKY_TABLE (Cycles renders) for a new Blender; run by hand.",
    "measure_parts_check.py": "Measures the parts check on the research characters (the gate on parts_check.READY); "
                              "billed on a subscription, run by hand under its pre-registration in a background "
                              "Blender with a connection.",
    "measure_parts_ground.py": "Measures Fit to My Image on the research characters (the gate on parts_ground.MEASURED); "
                               "billed on a subscription, run by hand under its pre-registration.",
    "benchmark_blender_operator_run_work.py": "Growth of operator_run's phase-5 operators at n and 4n; run alone.",
    "benchmark_bake_pairs.py": "Two high-to-low pieces as two BAKE_MAPS jobs, one job of pairs and one job of pairs "
                               "into one texture set, interleaved over rounds: the measured return of pairs and atlas "
                               "(long_jobs.rst, \"Many pieces high to low\"). Run by hand with a GUI app.",
    "benchmark_bake_auto_smooth.py": "Objects sharing a mesh before and after Bake Auto Smooth (Blender #153195); "
                                     "background, run alone.",
    "benchmark_blender_read_tools.py": "Time and answer size of the live read tools on a given .blend; run alone.",
    "read_coverage_sweep.py": "Records what the live reader answers on a planted document, once per binary; run alone.",
    "read_coverage_compare.py": "Host CLI comparing two read_coverage_sweep.py records; no Blender.",
    "make_human_base_meshes.py": "Makes the bundled Human Base Meshes and their table from Blender's archive; stock Blender, by hand.",
    "face_report.py": "Host CLI: the face and hair one-shots' per-feature errors from a run's saved checks; no Blender.",
    "benchmark_blender_request_host_time.py": "Per-request host time on a production-size scene; run alone.",
    "benchmark_blender_wrapped_ops.py": "Wrapped operations per-kind timing grid across bone/frame/constraint axes; run alone on a quiet machine.",
    "benchmark_blender_wrapped_op_bounds.py": "Wrapped operations validation grid and machine-factor bounds benchmark; run alone on a quiet machine.",
    "benchmark_blender_sculpt.py": "Performance benchmark of sculpt batching.",
    "benchmark_blender_sculpt_audit.py": "Serial performance benchmark; run alone.",
    "benchmark_blender_snapshot_cost.py": "Performance benchmark of request snapshots; run alone.",
    "benchmark_blender_content_binding.py": "Checkpoint content binding's cost: Sculpt pairs, safety captures and "
                                            "XXH3 against BLAKE2b; run alone, once per build of a frozen pair.",
    "benchmark_blender_stage_compression.py": "Performance benchmark of stage-bundle compression; run alone.",
    "benchmark_blender_turn_context.py": "Performance benchmark of turn context and change feed; run alone.",
    "benchmark_blender_uv_unwrap_work.py": "Growth of the typed uv_unwrap action with mesh size; run alone.",
    "bench_native_reads.py": "Native reads against stock Blender's fastest routes on the heavy scene; run alone.",
    "benchmark_blender_native_reads.py": "Instruction ratchet of the native reads; run by test_blender_perf_ratchet.",
    "benchmark_blender_chat_waiting.py": "Instruction ratchet of the chat's marble wait; run by test_blender_perf_ratchet.",
    "heavy_variants.py": "Stock-Blender job grading right and wrong heavy-scene results; run by hand.",
    "scenario_start_job.py": "Background job making a scenario's start file; started by scenario_references.py.",
    "benchmark_blender_view_scene_check.py": "Cost of the scene check after every look and strip; run alone.",
    "benchmark_blender_long_session.py": "Per-edit cost over a 500-edit session and by material slots; run alone.",
    "benchmark_blender_session_journal.py": "Conversation saves over a 500-edit session and the snapshot worker's "
                                            "probe; run alone.",
    "benchmark_fixtures.py": "Shared fixtures of the execution, snapshot, compression, view-check and long-session benchmarks.",
    "bench_mcp_vs_angelo.py": "BILLED Blender MCP vs Angelo benchmark launcher; needs --authorize-billed-runs.",
    "bench_mcp_blender_startup.py": "Stock-Blender startup started only by bench_mcp_trial.py; refuses otherwise.",
    "bench_gpu.py": "The GPU test VMs' Cycles preference; run as a script only by its own probe, in a background Blender.",
    "bench_change_clock.py": "Windows latency of the change-clock settle (capture, Restore, file tools, mirror reads, "
                             "export copies); a VM runs it alone.",
    "probe_markup_latency.py": "Manual, timed: the picture viewer's open, full-size swap and 4K flatten inside the app "
                               "(ABAB rounds); a quiet Mac 1 slot runs it.",
    "probe_volume_stamps.py": "Windows, administrator: how NTFS, FAT32 and exFAT (VHDX disks it makes and removes) "
                              "stamp times against the system clock; a VM runs it alone.",
    "probe_live_page_waits.py": "How often a live session page reads a picture that never becomes whole, on a real "
                                "clock (real sleeps, 90 s), per volume kind's change-clock verdict; run by hand.",
    "eval_live_agent.py": "BILLED live-agent latency launcher; needs --authorize-billed-runs and a connection.",
    "live_media_smoke.py": "BILLED live fal video, TRELLIS and BytePlus video smokes through the real job code "
                           "(cents to a dollar a case); needs --authorize-billed-runs and the provider keys.",
    "live_flow_smoke.py": "BILLED one-shot live Generation Flow run (3 images + 1 model); needs ANGELO_QA_LIVE_GENAI=1 and --authorize-billed-generation.",
    "live_genai_smoke.py": "BILLED one-shot live Gemini image + Tripo model check; needs ANGELO_QA_LIVE_GENAI=1 and --authorize-billed-generation.",
    "eval_live_agent_session.py": "In-app driver started only by eval_live_agent.py; refuses to run otherwise.",
    "scenario_references.py": "Unbilled host CLI: renders and self-checks a scenario's references in stock Blender.",
    "scenario_job.py": "Stock-Blender background job (references, captures) started by scenario_references.py.",
    "scenario_capture_worker.py": "Stock-Blender worker of the split ray-cast capture; started by "
                                  "scenario_capture_split.capture_split inside a capture job.",
    "scenario_capture_boot.py": "Stock-Blender entry of the capture jobs: installs the split capture, then runs "
                                "scenario_job.py or oneshot_job.py; started by scenario_references.run_job.",
    "blender_profile_fixture.py": "Builds a stock Blender user folder in a sandbox; started only by "
                                  "test_blender_settings_import.py.",
    "scenario_demo_job.py": "Stock-Blender background job encoding a demo recording; started by scenario_demo.encode.",
    "scenario_dry_run.py": "Unbilled scenario dry run started by bench_mcp_vs_angelo.py --dry-run-scenario.",
    "scenario_dry_run_session.py": "In-app scripted runtime started only by scenario_dry_run.py; refuses otherwise.",
    "stress_blender_multires_undo.py": "Concurrent correctness stress with its own host runner.",
    "stress_blender_world_redo.py": "Concurrent correctness stress (World commit, Undo, Redo) with its own host runner.",
    "gui_smoke.py": "Legacy standalone GUI fixture; its documented run makes a live subscription turn.",
    "gui_web_preview.py": ("Windowed web export and live preview scenario on an app clone with this checkout's add-on, "
                           "the page in a headless browser (doc/angelo/web_export.rst, Validation); run by a slot."),
    "gui_web_look.py": ("Windowed check of the web look on five scenes against Angelo's viewport, on an app clone with "
                        "this checkout's add-on (doc/angelo/web_export.rst, Validation); run by a slot."),
    "web_look_compare.py": "Background-Blender helper laying gui_web_look.py's pictures side by side; explicit only.",
    "bench_web_look.py": "Timed web export benchmark (doc/angelo/performance.rst, web look); run by a slot.",
    "bench_autofocus_hook.py": ("Timed cost of the camera autofocus pass per frame and per edit, off (base or branch) "
                                "and on (doc/angelo/camera_look.rst, Autofocus); run by a slot."),
    "make_web_tone_known.py": "Writes web_tone_known.py in Blender's bundled Python; explicit only.",
    "gui_web_export_wait.py": ("Windowed check that an explicit web export waits for the World's picture without "
                               "holding the main thread, with a stalled worker (doc/angelo/web_export.rst, The "
                               "World); run by a slot on an app clone with this checkout's add-on."),
    "gltfpack_stand_in.py": "gltfpack's stand-in that test_blender_web_export_gltfpack.py puts on PATH; never alone.",
    "browser_web_preview_drag.py": ("Every drag on the live web preview page in Chromium, Firefox and WebKit "
                                    "(Playwright, no Blender; doc/angelo/web_export.rst, Validation); explicit only."),
    "browser_session_page.py": ("An app session's live page opens and follows the session in Chromium (Playwright, "
                                "no Blender; doc/angelo/external_mcp.rst, Live session page); explicit only."),
    "native_coverage_metrics.py": "Read-only coverage measurement for native_coverage.rst; not a pass/fail suite.",
    "test_codex_external_local.py": "Host-Python test that drives the installed Codex CLI; explicit only.",
    "codex_prompt_probe.py": "Unbilled probe of the installed Codex CLI's request bytes (fake local endpoint); explicit only.",
    "bench_api_key.py": "Run by the Windows bench session as its bench user (windows_bench_tools.ps1 Use-GateKey): a "
                        "gate's API key from Secret Manager into Credential Manager; never by the runner.",
    "gemini_prompt_probe.py": "Unbilled probe of the agent runtime's Gemini wire request bytes (fake local endpoint, dummy key); explicit only.",
    "codex_image_prefix_probe.py": "Unbilled probe: whether a dynamic tool's picture keeps a Codex chat's request prefix (fake local endpoint); explicit only.",
    "approval_hold_probe.py": "Unbilled probe: whether a codex launched with Angelo's flags holds a cell while a call "
                              "waits for the person (fake local endpoint); test_native_codex_approval_hold.py runs it.",
    "codex_cache_fork_check.py": "Prompt-cache A/B of prediction-mode forks against fresh Codex threads; unbilled "
                                 "dry run by default, BILLED only with --authorize-billed-run; explicit only.",
    "codex_fork_probe.py": "Unbilled probe of prediction-mode forks across Codex app-server processes (fake local "
                           "endpoint); explicit only.",
    "codex_opening_check.py": "Unbilled timing of a launch's first Codex chat with and without its opening readied "
                              "at connect (fake local endpoint); explicit only.",
    "codex_runtime_check.py": "New Codex chats through Controller.send on a shared app-server against the old path; "
                              "unbilled by default, BILLED only with --authorize-billed-run; explicit only.",
    "codex_stale_call_probe.py": "Unbilled probe of whether codex app-server waits for an unanswered tool call "
                                 "(fake local endpoint); explicit only.",
    "claude_direct_probe.py": "Unbilled probe of the opt-in direct-tools route with the installed Claude Code CLI: both "
                              "routes against a fake local endpoint, their openings and what the model received",
    "capture_endpoint_tool_layouts.py": "Release step when the agent runtime pin moves: launches Codex and Claude Code "
                                        "against a local recorder and writes fixtures/endpoint_tool_layouts.json "
                                        "(releasing.rst, \"Agent runtime\"); no key, no model.",
    "claude_prompt_probe.py": "Unbilled probe of the installed Claude Code CLI's request bytes and cache TTLs per route (fake local endpoint, "
                              "dummy key, never a sign-in); explicit only.",
    "runtime_launch_check.py": "Unbilled launch check and first-message timing of Claude Code and Codex releases, "
                               "launched at Send and prewarmed (local mock, dummy key); explicit only.",
    "windows_journal_replace_check.py": "Windows journal replace check (R6) run by hand on an install or checkout; "
                                        "exits 0 only when every check passes and prints JSON; explicit only.",
    "prefix_composition.py": "Host-Python byte report of a new chat's fixed opening by section, tool and kind; "
                             "a measurement, not a pass/fail suite.",
    "team_gateway_probe.py": "Unbilled probe of the gateway paths Codex and Claude Code call for team connections (local recorder); explicit only.",
    "team_network_probe.py": "Unbilled check that real Claude Code and Codex on a team connection open no connection but "
                             "their gateway (local gateway, recording proxy); explicit only.",
    "live_team_sign_in.py": "LIVE (unbilled) team sign-in against a real console; a person clicks Allow in the browser; explicit only.",
    "live_team_library_check.py": "LIVE (unbilled, read-only) team library and IP reads against a real console; "
                                  "a person clicks Allow in the browser; explicit only.",
    "windows_agent_checks.py": "Windows only: the file backend on real NTFS and CLI discovery/spawning, run by the "
                               "Windows validation machine (doc/angelo/app_identity.rst); explicit only.",
    "live_team_library_write_check.py": "LIVE (unbilled) team library save, search, import and delete inside Angelo "
                                        "with an existing team sign-in; explicit only.",
    "bench_mcp_replay.py": "LIVE (billed) replay of a recorded Angelo session's messages on stock Blender + MCP; "
                           "explicit only, needs --authorize-billed-runs.",
    "oneshot_job.py": "Stock-Blender background job of the one-shot tests (references, captures, the final still); "
                      "started by oneshot_references.py and oneshot_report.py.",
    "final_runs.py": "BILLED final-runs campaign driver (doc/angelo/final_runs.rst); its run action needs "
                     "--authorize-billed-runs, every other action is unbilled; explicit only.",
    "cache_floor.py": "Unbilled CLI: the cache-floor check and the floors' regenerate tool (doc/angelo/final_runs.rst); "
                      "final_runs imports it; explicit only.",
    "final_runs_mcp.py": "Unbilled: bundles the pilot's MCP runtime on the Mac and installs it on the Windows VM "
                         "(doc/angelo/final_runs.rst); explicit only.",
    "final_runs_sources.py": "Unbilled: checks the one-shot tests' source pictures against their SHA-256 pins on "
                             "the Mac and the Windows VM (doc/angelo/final_runs.rst); explicit only.",
    "tension_map_playback.py": "Tension map playback fps in a window (stock Blender and Angelo, same scene as "
                               "tension_map_bench.py); timed runs under Mac 1's lock only (doc/angelo/tension_map.rst).",
    "flesh_bench.py": "Flesh per-frame cost and playback fps on an animated 200k-vertex character (and its cage), "
                      "viewport and EEVEE renders; timed runs under Mac 1's lock only (doc/angelo/flesh.rst).",
    "anim_layers_bench.py": "Animation layers: frame-change cost of a 60-bone layered Action, for the A/B against a "
                            "build without layers (doc/angelo/animation_layers.rst, Cost); explicit only.",
    "tension_map_bench.py": "Tension map per-frame evaluation in stock Blender and Angelo on the same generated "
                            "scene (none, Geometry Nodes workaround, Tension modifier); timed runs under Mac 1's lock "
                            "only (doc/angelo/tension_map.rst).",
    "bench_floor_blender.py": "Never-slower floor rows in Angelo and stock Blender (listing, kit.cut, bulk creation); "
                              "started by bench_floor_launch.py --rows or by hand; run alone.",
    "floor_launch_probe.py": "In-app launch probe; started only by bench_floor_launch.py (it reads the driver's arguments).",
    "bench_merge_check.py": "Main-thread latency of the parallel merge's privacy check on a large part; by hand with an "
                            "output folder, the same on each build compared.",
    "bench_merge_check_person.py": "The merge privacy check's time and disk with gigabytes of the person's own data "
                                   "in the open file; by hand with an output folder and a size.",
    "redo_packed_linked_repro.py": "Plain Blender Redo on packed linked data (BREAKIT-C7A-13 M1), Angelo's add-on "
                                   "disabled; run by test_blender_redo_packed_linked_tracking, or by hand.",
    "bench_scatter_paint_vs_stock.py": "Foliage paint brush beside stock Curves Sculpt Density at 100,000 existing "
                                       "elements (windowed with --enable-event-simulate); run alone on a quiet "
                                       "benchmark machine.",
}

# Imported fixture/helper modules and host runners: not entry points.
HELPERS = frozenset({
    "addon_server_probe.py",   # Host tests: AllowAddOnServers armed in a fresh interpreter (test_native_addon_servers).
    "address_identity_flow.py", "address_identity_summary.py",   # One function's transfer and callable summary.
    "address_identity_reading.py", "address_identity_solver.py",   # Address reader source index and worklist.
    "fence_getter_addon.py",   # In-app: a test add-on whose getter reads an object outside the closure (struct_lifetime).
    "address_identity_audited.py",   # Host tests: the proof ledger, one claim per audited source site (same).
    "address_identity_calls.py", "address_identity_cfg.py",   # The reader's call resolution and control-flow graphs.
    "address_identity_contracts.py",   # The reader's producer contracts: each native field's domain (same).
    "address_identity_expressions.py", "address_identity_values.py", "address_identity_heap.py",   # Reader transfers.
    "address_identity_gate_dump.py",   # Manual timing and finding digest for the full address-identity gate.
    "address_baseline_r12.py",   # The gate's ratchet: R12's address sites, per function, to convert in 2.4.0.
    "run_address_identity_gate.py",   # Explicit release gate, with cross-process caching on CI.
    "flesh_fixture_rig.py",   # Flesh suites and bench: rigs any standing humanoid mesh (doc/angelo/flesh.rst).
    "flesh_reads_support.py",   # test_blender_flesh_reads / test_blender_flesh_inputs: report, scenes, programs.
    "flesh_scene.py",   # Flesh suites, live set and bench: a bundled body, its animation, a seat and a hand.
    "linux_elf_fixtures.py",   # Host tests: small valid ELF files for the Linux release checks (elf_info).
    "face_rig_heads.py", "eval_face_tasks.py",   # Synthetic heads for Face Expressions' host and Blender tests.
    "face_rig_gui_parts.py", "face_keys_parts.py",   # Face Expressions' GUI and keys suites' shared fixtures and steps.
    "codex_config_keys.py",   # Every key of the pinned Codex config schema, classified (codex_config_keys test).
    "angelo_guard_twin.py",   # Host tests: the grant authority's Python twin (suite_isolation installs it).
    "startup_heap.py",   # Host tests: a migration test's collections walk only its own objects (lease sweep cost).
    "grant_inventory.py",   # The grant inventory's lists and scanners: the host test and its in-app suite.
    "look_legacy_fixture.py", "look_legacy_rows.py",   # test_blender_look_legacy_camera: a 2.1.0 look, its rows.
    "gcp_windows_fake_cloud.py", "gcp_windows_fake_storage.py",  # Isolated Windows release-tool fixtures.
    "gcp_windows_fake_iam.py",   # The signing hold's Cloud IAM reads, for the same fixtures.
    "gcp_windows_fake_guest.py",   # The builder guest's published outcomes, for the same fixtures.
    "gcp_windows_dry_run_fixture.py",   # The shared launcher fixture of the dry-run and signing-hold host tests.
    "grant_call_sites.py",   # Every grant operator call in the add-on and the scope that reaches it (host test).
    "qa_canvas_grant.py",   # A canvas grant pressed as the person presses it; a scripted one refused.
    # The agent-script confinement's attacks (doc/angelo/script_confinement.rst): the child the host test runs, its
    # table of attacks, and how a test admits a run as Angelo's approval would.
    "confinement_attacks.py", "attacks_table.py", "confinement_attacks_admit.py", "escapes_table.py",
    "chat_workspace_scenario.py",   # Chats stay apart: the host test's child and the in-app suite's scenario.
    # test_blender_script_confinement's native-library cases: FFmpeg URLs, sound servers.
    "confinement_network_cases.py", "confinement_sound_server_cases.py", "confinement_mixed_name_cases.py",
    "confinement_loader_cases.py", "confinement_link_cases.py", "confinement_lookup_cases.py",
    "confinement_move_cases.py", "confinement_protected_move_cases.py", "confinement_audit_probe.py",
    "confinement_persistence_cases.py", "confinement_identity_cases.py",
    "confinement_startup_moves.py", "confinement_startup_refresh_probe.py", "confinement_startup_writers.py",
    "confinement_cache_matrix.py",    # Cache routes in the native escapes suite.
    "child_blender.py",   # A child Angelo running a suite's code from its own file (escapes_*).
    "cpython_audit_table.py", "confinement_descriptor_cases.py",   # Generated from CPython's source (scripts/angelo/generate_cpython_audit_table.py).
    "escapes_later.py",
    "escapes_after.py", "escapes_sinks.py", "escapes_trust.py", "escapes_review.py", "escapes_review2.py",
    "escapes_loading.py", "escapes_provenance.py", "escapes_review3.py",
    "escapes_review4.py", "escapes_angelo_io.py", "escapes_review5.py", "escapes_review5_angelo.py",
    "native_inventory.py", "pipeline_cases.py", "pipeline_inventory.py", "pipeline_inventory_other.py",
    "unpublished_hooks.py",   # A suite's extra cases from marked folders beside this one, when the tree has them.
    "colour_classified.py",   # Every colour-library callable judged, refused or audited (confinement_pipeline).
    "colour_enumeration.py",   # The colour libraries' callables for scripts/angelo/colour_audit.py (and their walk).
    "essentials_dirty_undo.py",
    "escapes_provenance_person.py",   # escapes_provenance's child for the person's Forget (its own harness flag).
    "escapes_review5_sinks.py",   # Piece 9 (ii): a planted target left by every cleanup (the escapes suite).
    "escapes_engine_children.py",   # Piece 10, engine link: a background child's targets asked of C first.
    "escapes_review6.py",   # Piece 10: the reviewer's sixth read (threading's trace hooks; the escapes suite).
    "escapes_review7.py",   # Piece 10's review: no folder vouched, nothing kept, hard links, writers (escapes).
    "escapes_review8.py",   # Its re-review: a script's file browser, typed paths per writer, Windows forms (escapes).
    "escapes_review9.py",   # Its re-read: output paths a script sets are recorded, writers in them, templates (escapes).
    "escapes_review10.py",   # Re-read 4: multires and Save Sequence gated, typed tags, browser functions (escapes).
    "layout_double.py",   # UILayout's own calls, for every suite that draws a page without a window.
    "external_mcp_looks.py",   # test_blender_external_mcp's looks phase: the card's states per language@size.
    "view_scroll.py",     # A View2D scroll by a chosen distance (view2d.scroll_* ignore one).
    "escapes_writers_data.py",   # test_blender_confinement_writers' round-3 checks: data a path is built from.
    "chat_workspace_writer_cases.py",   # test_blender_chat_folder_writers' current values and held-out writers.
    "chat_workspace_writer_regressions.py",  # File Output and RNA update regressions for the same suite.
    "chat_workspace_writer_r12.py",     # Mantaflow, Geometry Nodes batch, and linked-subfolder regressions for the same suite.
    "escapes_writers.py",   # test_blender_confinement_writers' delta checks: writers reading their path in a job.
    "native_access_engines.py",   # test_blender_native_access: render engine lifecycle and Cycles' merge.
    "escapes_review7_links.py",   # Piece 10 re-review, item 4: links a script makes (the escapes suite).
    "escapes_review7_callbacks.py",   # Piece 10 re-review, NITs: callbacks with other threads' data (escapes).
    "escapes_p10c4_export.py",   # Piece 10, export group: renders, views, jobs, Studio by C's facts (escapes suite).
    "write_sinks.py",   # test_native_write_sinks: every write from Python state and its C check, by ast.
    "write_sink_calls.py", "write_sinks_constants.py", "write_sinks_dispatch.py",   # write_sinks' parts.
    "c_write_sinks.py",   # Every C/C++ call that opens a file for writing, and what decides its path.
    "destructive_sinks.py",   # test_native_destructive_sinks: the sinks exit and cleanup paths reach, by ast.
    "fab_formats_samples.py",   # test_blender_fab_formats: Fab-format samples written by Blender's own exporters.
    "fab_fake_clock.py",   # The Fab browser host tests' clock (manual window, Windows proof, diagnostics).
    "fab_posix_facts.py",   # The POSIX Fab owner suites' fixture: macOS's stand-in process facts on Linux too.
    "fab_profile_allocation_fixtures.py",   # Fab retirement fixtures for allocated browser profiles.
    "hosted_worker_chat.py", "hosted_codex_stand_in.py", "hosted_rail_turns.py",
    "pump_blocking.py",   # The worker suites' pump checks: time a UI pump spends blocked, not its wall time.
    "host_waits.py",   # Host tests' waits on a completion signal, capped only against a hang.
    "source_pins.py",   # A pinned definition's digest from its normalized source, the same on every Python.
    "host_shards.py",  # CI's host-test shards balanced by measured time (host_test_seconds.json).
    "host_cxx.py",     # The C++ compiler host tests compile with: one that compiles its own standard library.
    "own_checkout.py",   # Git about the tree under test only, never a repository around it (suite_isolation).
    "own_binary.py",   # Which executable is Angelo, never a stale Blender beside it (the GUI and background suites).
    "package_isolation.py",   # Test-support helper imported by host tests (stubbed_modules: restores the angelo_agent package
                              # after a sys.modules patch); not an entry point.
    # run_host_tests' loader: a file's tests run while the product imports the module objects that file holds.
    "host_file_modules.py",
    "blender_stand_in.py",   # Host tests: operator modules imported against a stand-in for Blender's modules.
    "unbound_locals.py",   # test_native_unbound_locals: a function's read of a name it binds only later, by ast.
    # Builds learn_menu_paths from bl_ui for test_native_learn_menu_paths and test_native_learn_routes; its --write
    # regenerates the table with host Python (no Blender).
    "learn_menu_paths_source.py",
    "concurrent_edit_oracle.py", "concurrent_edit_payload.py", "concurrent_edit_runtime.py",
    "studio_workflows_evidence.py",   # test_blender_studio_workflows' evidence-run steps
    "bake_maps_fixtures.py",   # test_blender_bake_maps_*: block-image materials and the synchronous texture set
    "bake_copy_scope_fixtures.py",   # test_blender_bake_output_safety / bake_maps_agent_start: copy scope & restore checks
    "bake_guard_fixtures.py",   # test_blender_bake_maps_job: guarded bake input / lock-hold fixtures
    "bake_identity_fixtures.py",   # test_blender_bake_maps_job / agent_start: material & image identity fixtures
    "bake_launch_fixtures.py",   # test_blender_bake_maps_agent_start: Controller approval & stale-start fixtures
    "bake_legacy_copy_fixtures.py",   # test_blender_bake_output_safety: legacy copy refusal fixtures
    "bake_light_fixtures.py",   # test_blender_bake_light_node_maps, test_blender_bake_light_sessions: scenes, Case
    "bake_card_qa.py",   # test_blender_bake_card_states, test_blender_bake_maps_job: the card clear of what it bakes
    "bake_stop_qa.py",   # test_blender_bake_maps_job: a Stop cut its check's render short, by the render's own pace
    "card_corner_qa.py",   # bake_card_qa, face_rig_gui_parts: every corner layout of a card judged by the rule
    "library_pictures_qa.py",   # test_blender_library: the thumbnails each overlay frame really drew
    "update_corner_qa.py",   # test_blender_update_crash: where the update notice should stand, from what is drawn
    "qa_plus_menu_shapes.py",   # qa_plus_menu's compositor: the menu's shapes and glyphs judged in the finished frame
    "qa_text_draws.py",   # Chat and card GUI suites: the text each draw really submitted to blf, its box and scissor
    "heldout_meshes.py",   # The held-out UV meshes: bench_uv_pack_heldout and test_blender_uv_layout's margin picks
    "job_frame_fixtures.py", "hand_fixtures.py", "hand_fixture_scenes.py", "eval_rig_tasks.py", "eval_autorig_tasks.py",
    "hand_grab_placements.py",   # Hand Grab's placement grid: host clearance tests and the in-app rig and displayed suites
    "eval_detail_tasks.py",   # The live eval's detail set: its fixture and outcome checks
    "eval_motion_tasks.py", "eval_motion_words_tasks.py", "eval_pixel_art_tasks.py", "eval_flesh_tasks.py",
    "eval_anim_layer_tasks.py",   # The live eval's anim-layers set: its fixture scenes and graded check
    "engine_link_compare.py", "engine_link_compare_session.py", "eval_steer.py", "eval_bake_tasks.py",
    "rail_main_costs.py",   # test_blender_rail_main_view's cost cases
    'program_completion_fixtures.py',
    "runtime_identity.py",   # eval_live_agent plan.agent_runtime: which Codex file a live eval's app runs
    "agent_runtime_fixtures.py", "animation_fakes.py", "external_app_env.py", "local_endpoint.py", "store_subset.py", "bench_mcp_codex.py", "bench_mcp_grading.py", "bench_mcp_report.py", "bench_mcp_trial.py",
    "bench_mcp_scenario.py", "bench_cold_warm.py", "bench_integrity.py",
    "coverage_prefix.py", "crash_dialog.py", "crash_fixtures.py", "native_crash.py", "start_record_checks.py", "settings_import_phases.py", "settings_import_crash_phases.py",
    "settings_import_broken_phases.py", "prefs_quit_phases.py",
    "gpu_startup_phases.py",
    "first_launch_frames_phases.py", "first_launch_frames_probe.py", "cold_bytecode.py", "splash_frames.py",
    "popup_pixels.py",
    "pixel_art_fixtures.py",   # Pixel Art background suites: a two-quad mesh, the state a refused Make keeps
    "claude_code_errors.py", "claude_protocol_fixtures.py", "eval_agent_tasks.py", "eval_live_tasks.py",
    "eval_live_endpoints.py",   # The connections eval_live_agent uses without a profile copy (team, personal server).
    "eval_firsthour_tasks.py", "eval_reports.py",   # First-hour cases and the report a case starts from.
    "eval_light_sky_tasks.py",   # One-message lighting cases (light-sky-<case> task sets), graded by closed checks.
    "sky_light_scenes.py",   # Scenes and measurements of test_blender_sky_light and test_blender_sky_light_eevee.
    "qa_sky_light.py",   # test_blender_sky_light_card (GUI): its scenes, person-like input and captures.
    "sky_scene_kit.py",   # test_blender_sky_scene_data and _users: the person's World, a scene's snapshot, a copy.
    "light_rig_owner_kit.py",   # test_blender_light_rig_owner and _shadow: the rig scene, the operator, snapshots.
    "eval_leaks.py",   # The eval leak scan test_native_eval_leaks runs (benchmark integrity).
    "eval_leaks_calls.py",   # eval_leaks: the bpy.ops.angelo calls an entry states (split, 500 lines).
    "eval_leaks_values.py",   # eval_leaks: the numbers and vectors an entry states, however written.
    "eval_planning_tasks.py",   # --task-set planning: Plan first's routes, graded on the plan card (plan_mode.rst).
    "eval_engine_export_tasks.py",   # --task-set engine-export: scene fixtures and checks of the files it writes.
    "eval_attachment_tasks.py",   # Attachment cases: a file the person attaches that the scene needs.
    "eval_attachment_fixes.py",   # The attachment cases' reference fixes, for test_blender_attachment_cases.
    "eval_attachment_attach.py",   # The person's attach step for the live eval (eval_live_agent_session).
    "eval_closed_checks.py",   # The trial driver's closed-check grading (moved out of eval_live_agent_session).
    "eval_helper_tasks.py",   # Quick Helpers' held-out task set: fixtures and geometric checks (helpers.rst).
    "firsthour_run.py",   # BILLED: one arm of the first-hour cases (eval_live_agent per case) and the table.
    "eval_live_journeys.py", "eval_live_guards.py", "eval_animation_tasks.py", "eval_node_tasks.py", "eval_operator_tasks.py", "eval_request_log.py",
    "eval_quality_loop.py",  # Shared within-turn iteration directive for prospective one-shot evaluations.
    "eval_returning_user.py", "eval_approval.py", "eval_effort.py", "eval_diagnostics.py", "eval_ask_why.py", "mcp_request_parameters.py",
    "eval_warm_up.py", "bench_warm_up.py", "bench_addon_pin.py", "eval_addon_source.py", "eval_abnormal_end.py", "eval_trace_export.py",
    "eval_stream_counts.py", "eval_provider_limits.py", "eval_codex_logs.py", "codex_log_fixtures.py", "eval_receipts.py", "eval_survey_tasks.py", "survey_report.py",
    # The grading contract (doc/angelo/native_coverage.rst, "Grading contract"): answers, result checks, fixtures.
    "eval_answers.py", "eval_grading.py", "eval_grading_live.py", "survey_checks.py", "survey_checks_motion.py",
    "survey_fixtures.py", "survey_reference_builds.py", "survey_truth.py",
    "runtime_relay_fake_child.py",   # test_native_runtime_relay's stand-in model runtime
    "runtime_unsent_fakes.py",   # test_native_runtime_unsent_loss{,_paths}'s shared fakes and dead runtime
    "worker_process_fake_worker.py",   # test_native_worker_process_ended's stand-in worker Blender
    "fake_c_libraries.py", "fake_nt_files.py", "fake_provider_cli.py", "fake_team_console.py", "file_name_rules.py",
    "fake_native_binding.py",   # the stand-in native checkpoint content binding (capture_hasher, capture_bind)
    "fake_acp_agent.py",   # the stand-in Antigravity ACP process (test_native_antigravity_*, test_native_gemini_*)
    "cli_stubs.py",   # every CLI-discovery stub folder completed from cli_runtime.RUNTIMES (test_native_cli_stub_registry)
    "antigravity_fixtures.py",   # the Gemini subscription host tests' account store, context and direct request
    "content_binding_fixtures.py",   # test_blender_checkpoint_content_binding's rewrite, hooks and Sculpt owner
    "file_times.py",
    "fresh_shader.py",   # shader code new in every run, for timings that claim an uncompiled shader
    "app_layout.py",   # a built app's per-version resources folder and bundled Python, read from the app
    "fake_team_library.py", "fake_usage_reports.py", "endpoint_tool_layout.py", "team_host_fence.py", "gui_launch.py", "headless_page.py", "identity_fixtures.py", "long_jobs_fixtures.py",
    "long_session_cost_model.py", "long_session_timers.py", "loopback_server.py", "macos_window.py", "measured_results.py", "notices_fakes.py",
    "native_addon_guard.py", "native_suite_checks.py", "native_suite_inputs.py", "native_suite_manifest.py", "native_suite_manifest_motion.py",
    "native_suite_other_files.py",
    "native_suite_paths.py", "native_suite_process.py", "native_suite_quit_watch.py",
    "native_suite_harness.py",   # which suites stand in for the person through C's harness scope (the runner's flag)
    "qa_person.py",   # an in-app suite's action as the person: C's harness scope
    "native_suite_summary.py",
    "operator_run_qa.py",
    "render_region_scenes.py",   # test_blender_render_region_pixels' unrelated scenes
    "render_region_probe.py",    # where a region render pixel run crashes, per variant (diagnostic)
    "perf_counters.py", "perf_ratchet.py", "picture_fakes.py", "plan_budgets.py", "plan_output_accounting.py",
    "production_jobs_fixtures.py",
    "production_jobs_harness.py", "program_production_helpers.py", "program_qa_helpers.py", "rig_layouts_qa.py",
    "program_commit_waves_cases.py",   # The Waves typed operations' cases of test_blender_program_commit_effects.
    "program_commit_waves_fixtures.py",   # Their fixtures and measurements.
    "parallel_workers_qa.py", "composer_hint_qa.py", "composer_gui_review.py",
    "composer_gui_overlay.py",   # Simulated crossed releases and click ownership across chat and overlays.
    "parallel_live_cases.py",
    "eval_parallel.py", "parallel_kits.py", "parallel_variants.py", "parallel_instance_parts.py",
    "parallel_merge_privacy_links.py",
    "parallel_merge_privacy_media.py",
    "parallel_merge_privacy_saved.py",
    "parallel_merge_privacy_writers.py",
    "scenario_oneshot_chess.py",
    "scenario_oneshot_parlour.py", "scenario_oneshot_roadster.py", "scenario_oneshot_outfit.py",
    # The long one-shot candidates (BENCH-PREREG Amendment I; town centre gates 1.0.6): scenarios, their stand-in kits
    # and the probe-margin proofs, read by the bench harness and test_native_oneshot_*, never run as suites.
    "scenario_oneshot_apartment.py", "scenario_oneshot_high_street.py", "scenario_oneshot_town_centre.py",
    "scenario_oneshot_grand_apartment.py", "scenario_oneshot_tempest.py",
    "long_kits.py", "long_kit_apartment.py", "long_kit_street.py", "long_kit_town.py", "long_kit_flat.py",
    "long_kit_flat_north.py", "long_kit_flat_south.py", "long_kit_tempest.py", "long_kit_tempest_brief.py",
    "long_kit_tempest_ship.py", "long_kit_tempest_values.py",
    "long_probe_check.py", "long_probe_margins.py", "long_probe_scaled.py",
    "program_stress_plans.py", "program_stress_playback.py",   # test_blender_program_stress: plans, playbacks.
    "program_teardown_qa.py",
    # test_blender_rail_positions: its geometry rules (pure, host-tested), in-app fixtures, run state and stages.
    "rail_positions_checks.py", "rail_positions_fixture.py", "rail_positions_run.py", "rail_positions_stages.py",
    "prefs_read_back.py",   # A new Angelo's reading of the agent add-on's saved preferences, launched by a GUI suite.
    "grant_focus_tree.py", "grant_focus_flow.py", "grant_focus_judge.py",   # test_native_grant_focus_surfaces' reading.
    "qa_humanoid.py",   # Procedural humanoids and a walk for test_blender_retarget and test_blender_ik_controls.
    "qa_pose_cases.py",   # The Pose Body cases its reviews raised, for test_blender_body_pose_r1.
    "motion_clip_fixtures.py",   # Synthetic and one real motion clip (forward kinematics), generated-motion tests.
    "motion_walk_fixture.json",   # The real walk motion_clip_fixtures.real_walk rebuilds (Kimodo-made for these tests).
    "motion_stand_in_worker.py",   # The motion worker's protocol without a model, for test_blender_motion_job.
    "motion_job_harness.py",   # The MOTION job's rig stage and apply without the model (test_blender_motion_control_rig).
    "motion_control_qa.py",    # Independent world-space and time-dependent checks for the control-rig suite.
    "qa_control_rig.py",       # Hand-built custom IK control rig fixture for control-rig in-between suites.
    "motion_gui_jobs.py",      # The MOTION job with a stand-in worker, for the motion job and file-change GUI suites.
    "motion_held_clips.py",    # Held-out edits of the real walk for the control-rig suite (test_blender_motion_control_rig).
    "rig_auto_shapes.py",   # Standing characters from known joints for the auto-rig tests (host and background).
    "rig_motion_fixture.py",   # Shared skinned meshes, joint measurements and Workbench motion previews.
    "rig_motion_contact.py",   # Surface separation and rigid contact checks on the evaluated skin.
    "rig_motion_regions.py",   # Combined gestures and facial expressions on generated human rigs.
    "cloth_fabric_motion_checks.py", "cloth_fabric_swatch.py",   # Imported by the fabric suite.
    "qa_clip_files.py",   # A clip set read back (glTF animations, clip FBX via the importer) for the clip suites.
    "qa_boot.py", "qa_fixtures.py", "qa_flow_view.py", "qa_frames.py", "qa_input.py", "qa_machine.py", "qa_operator.py",
    "qa_waits.py", "qa_stale_frames.py", "installed_engine_fixture.py",
    "module_namespace.py",   # What an add-on module imports, for tests that run part of it in a namespace they build.
    "qa_hit.py",   # A surface's coordinates in window pixels: the inverse of each surface's input (GUI).
    "card_gallery.py",   # Host tests: a factory per card class card_host shows (the card draw, scale, RTL tests).
    "decal_audit_support.py",   # test_blender_decal_bake_audit / test_blender_decal_identity: hosts and the run.
    "decal_bake_audit_layouts.py",   # test_blender_decal_bake_audit: slot layouts, owners, edited outputs, UV maps.
    "decals_suite_support.py", "decals_suite_bake.py",   # test_blender_decals: its scenes and checks, its bake-down.
    "detail_evidence_support.py",   # test_blender_detail_evidence*, _frame_native: report, scenes, raw record reads.
    "detail_evidence_gui_support.py",   # test_blender_detail_evidence_gui: the frame handler's timing wrappers.
    "decals_card_support.py",   # test_blender_decals_card (GUI): its window, person-like input and the card hits.
    "decal_pictures_gui_support.py",   # test_blender_decal_pictures_gui (GUI): its pictures, the chat, the browser.
    "decal_pictures_suite_support.py",   # test_blender_decal_pictures (background): pictures, plates, placement.
    "decal_pictures_suite_cases.py",     # test_blender_decal_pictures (background): the reviews' and audit's cases.
    "decal_pictures_suite_later.py",     # test_blender_decal_pictures (background): reviews r4 and r5.
    "decal_pictures_suite_r9.py",        # test_blender_decal_pictures (background): review r9.
    "qa_look.py",   # The one way a GUI suite changes the interface language or scale (test_native_gui_look_pin), and
                    # the shared GUI appearance capture and restoration.
    "qa_capture_looks.py",   # Each capture of a language variant drawn in its language (run_native_suites).
    "shelf_gui_facts.py",   # What the pointer over the empty shelf's button met (test_blender_shelf_empty).
    "window_tooltip_gui_fixture.py", "window_tooltip_gui_stock.py",  # test_blender_window_tooltip_gui.
    "window_tooltip_gui_popups.py",  # test_blender_window_tooltip_gui: font reload under retained popups.
    "qa_auth.py",   # A GUI suite owns the sign-in status its connect rows read (test_native_suite_owned_status).
    "strict_click_probe.py",   # test_blender_strict_person_click's probes: the OS pointer, the covering menu.
    "splat_mesh_cases.py",   # test_blender_splat_mesh's cases beyond the shapes: grid placements, the gate, budgets.
    "qa_library_mirror.py",   # An Angelo Library mirror served from a GUI suite's own process (no network).
    "qa_plus_menu.py", "plus_menu_features.py",   # The + menu's fold and next move (GUI); its features read from source (host).
    "reach_paths.py",   # Structured + menu path walker and doc/guide checker (test_native_feature_reach_paths).
    "format_curve_fixtures.py", "rendered_view_sample_checks.py",
    "read_tools_fakes.py", "read_tools_fixtures.py", "read_tools_stand_ins.py", "rendered_view_case.py",
    "rendered_view_fakes.py", "rendered_view_fixtures.py", "replay_fast_tier_cases.py", "replay_refused_plans.py",
    "replay_turn_context.py",
    "plan_progress_fixtures.py", "chat_waiting_fixtures.py", "chat_waiting_measure.py",
    "cost_timing.py",   # test_blender_web_link_cost: sizes timed interleaved, judged by their best repeat.
    "reply_stream_fixtures.py",
    "script_stream_fixtures.py",
    "view_source_fakes.py",
    "tool_mention_kinds.py",   # test_native_tool_mentions: what every kind of chat is told and offered.
    # test_native_precondition_refusal_codes: its static walk from every precondition, and the add-on it reads.
    "precondition_reach.py", "precondition_package.py",
    # The admitted-settings audits' callback finder (test_native_python_property_audit, render_setup, game_physics).
    "python_property_audit.py",
    "undo_unrecorded_qa.py",   # The undo-unrecorded suites' recorded steps, keys and whole-scene read.
    "packed_undo_children.py",   # The packed linked data Undo suites: each case in a child under Undo's log.
    "render_kernel_reuse.py",   # test_blender_render_kernels: a child's kernel reuse, judged the same on every backend.
    # Every suite's and host test's first import, and what it applies: no real provider login without an opt-in.
    "suite_isolation.py", "provider_isolation.py", "relaunch_exit.py",
    "team_library_import_clicks.py",   # Attachment GUI fixture's live Team Library steps.
    "team_library_windows_fixture.py",  # Windows GUI handoff and OS-held private cleanup witness.
    "team_refresh_marks_v210.py",   # Shipped 2.1.0 team_refresh_marks fixture (test_native_team_signin_ids, _generations).
    "attachment_folder_delivery_fixture.py",  # Held folder delivery in the attachment GUI fixture.
    "attachment_recovery_fixture.py",  # Terminal request checkpoint cases in the attachment GUI fixture.
    "attachment_recovery_requests.py",  # Fresh isolated request admission in the attachment GUI fixture.
    "thread_failures.py",   # suite_isolation, host tests: a thread's uncaught exception fails the test.
    "crash_reports.py",   # run_native_suites: macOS crash reports of a suite's processes, kept beside it.
    "provider_accounts.py", "account_fixtures.py",   # The account a billed profile is signed in to; test sign-ins.
    "run_host_tests.py", "host_test_policy.py", "platform_env.py", "channel_endpoints.py", "machine_clock.py",
    "thread_work.py",   # Work a thread does, counted (test_native_worker_mirror_reader, engine_link_reads).
    "ntfs_sharing.py",   # Windows' file sharing on any host: a held reader refuses a replace (shared_replace tests).
    "save_identity_stand_in.py",   # A save naming the file it wrote, stood in (document, engine link, headless).
    "script_pixel_fixtures.py", "script_review_fixtures.py", "sculpt_undo_admission_cases.py",
    "addon_stand_in_import.py",   # host tests: add-on modules imported against a stand-in bpy, put back or settled
    "addon_registration.py",   # host tests: whether __init__.py registers and unregisters a module (at once or deferred)
    "sealed_tables.py",   # a sealed add-on table replaced for a test or benchmark (read_only.seal)
    "landing_classification.py",   # test_native_dialog_consent: every timer and drain, landing results or not
    "rna_none_pointer_cases.py", "rna_none_pointer_controls.py",   # test_blender_rna_none_pointer_params, in Blender
    "edit_tool_inventory.py",   # test_native_edit_tool_inventory: every main-thread callback of the add-on, by AST.
    "timer_returns.py",   # test_native_timer_returns: what every timer callback of Angelo's can return, by AST.
    "timer_scopes.py",   # timer_returns' name resolution: what each name in Angelo's Python is bound to, by AST.
    "rtl_catalogue_braces.py",   # test_native_rtl_catalogue_braces: where Blender's RTL catalogues' fields fill.
    "app_handler_scan.py",   # test_native_app_handlers: every write to a Blender app-handler list, by AST.
    "prune_installed_addon.py",   # the release stage's host step before its native suites (stale installed add-on files)
    "run_native_suites.py", "snapshot_fixtures.py", "strict_plan_vectors.py", "team_library_fixtures.py",
    "token_accounting.py", "turn_recovery_fixtures.py", "translation_cards.py", "update_crash_gui.py", "update_crash_scenes.py", "update_fixtures.py",
    "update_line_scene.py",
    "update_e2e_common.py", "update_e2e_driver.py", "update_e2e_linux.py", "update_e2e_macos.py",
    "update_e2e_windows.py",
    "ui_kit_gallery_card.py", "ui_kit_gallery_fields.py", "ui_kit_gallery_rows.py",
    "window_chrome.py", "windows_cli_checks.py", "windows_ntfs_checks.py",
    "ps_stderr_lint.py",   # The Windows VM scripts' native-stderr check (test_native_windows_bench_stage.py).
    # Scenario benchmarks (doc/angelo/scenario_benchmarks.rst): imported by the bench, its drivers and jobs.
    "scenario_bridge.py", "scenario_build_kit.py", "scenario_capture.py", "scenario_capture_split.py",
    "scenario_checks.py", "scenario_demo.py",
    "scenario_fake_models.py", "scenario_hygiene.py", "scenario_island.py", "scenario_report.py",
    "scenario_scorecard.py",
    "scenario_scoring.py", "scenario_session.py", "scenario_specs.py",
    "world_background.py",   # What a World shows a camera, for the world checks (scenario_checks.world_facts).
    "shader_graph.py", "surface_reading.py",   # Shader graphs evaluated as the renderer does, for the colour checks.
    "texture_kernels.py",   # Cycles' Noise, Voronoi, Brick and Checker kernels, ported for those graphs.
    "shader_fakes.py",   # Stand-in node trees and meshes for the host tests of those readings.
    # Gate answer forms and one-shot scenes: imported by the test drivers and reports.
    "answer_forms_report.py", "bench_mcp_answers.py", "bench_mcp_gate.py", "bench_mcp_method.py",
    "eval_answer_forms.py", "eval_gate.py",
    # Benchmark totals that keep unrecorded values unknown, and list prices per model request.
    "bench_totals.py", "list_prices.py", "bench_workdirs.py",
    "bench_memory.py", "bench_parallel_comms.py",   # Amendment B draft: memory sampled by the bench, rollouts read after.
    "bench_messages.py",   # Amendment F: every trial was sent its arm's registered message.
    "eval_send_record.py",   # The trial's own record at each send, every write of it whole (Note on F).
    "bench_parallel_notes.py",   # The parallel report's reported-only lines (never the verdict's).
    # The final-runs campaign (doc/angelo/final_runs.rst): its plan and quiet-machine guard.
    "final_runs_freeze.py", "final_runs_load.py", "final_runs_plan.py", "final_runs_report.py",
    "oneshot_checks.py", "oneshot_cottage_variants.py", "oneshot_fake_models.py",
    "oneshot_form_checks.py", "oneshot_group.py", "oneshot_images.py", "oneshot_kit.py", "oneshot_mcp.py",
    "oneshot_metrics.py", "oneshot_mini_checks.py", "oneshot_minis.py", "oneshot_opacity.py",
    "oneshot_produced.py", "oneshot_references.py",
    "final_render.py",   # Which file is a trial's final render: the one the agent names (every side).
    "oneshot_report.py", "oneshot_session.py", "oneshot_tables.py", "oneshot_variants.py",
    "scenario_oneshot_bridge.py", "scenario_oneshot_cottage.py", "scenario_oneshot_footbridge.py",
    "scenario_oneshot_footbridge_conflict.py", "scenario_oneshot_bridge_conflict.py",
    "scenario_oneshot_mini_camera.py", "scenario_oneshot_mini_cube.py", "scenario_oneshot_mini_footbridge.py",
    "scenario_oneshot_mini_footbridge_arched.py", "scenario_oneshot_mini_lighting.py", "scenario_oneshot_tree.py",
    # The bevel one-shots (doc/angelo/oneshot_tests.rst, "Bevel tests"): start scenes, graders and the three tests.
    "bevel_scenes.py", "oneshot_bevel_checks.py", "scenario_oneshot_bevel_widen.py", "scenario_oneshot_bevel_remove.py",
    "scenario_oneshot_detail_set.py",
    # The Edit Bevels card's GUI suites: shared helpers and the refused-bevel mesh (doc/angelo/bevel_edit.rst).
    "bevel_card_qa.py", "bevel_edit_refused_scene.py", "bevel_edit_mixed_scene.py",
    "bevel_proof_steps.py",  # The combined Edit Bevels / Insert Detail proof's fixtures and state reads.
    "detail_insert_curved_cases.py",  # Insert Detail on curved targets made and placed by script (unevaluated).
    "detail_insert_curved_shapes_cases.py",  # Follow Surface with applied, raised-origin and multi-piece details.
    # The Edit Bevels background suite's later cases (mixed bevels, shape keys, hidden geometry, hooks).
    "bevel_edit_bg_cases.py",
    "bevel_edit_round4_cases.py", "detail_insert_round4_cases.py",
    "detail_insert_round6_cases.py", "bevel_edit_round6_gui.py",
    "bevel_edit_round7_gui.py",
    "detail_insert_visibility_cases.py",  # Insert Detail with an eye-hidden, viewport-disabled or excluded detail.
    "bevel_edit_hook_cases.py",  # Hooks at rest and moved, for the card preview's admission.
    "detail_insert_preservation_cases.py",  # Insert Detail keeps unrelated target shells inside the detail's bounds.
    # The build-accuracy tests (oneshot_accuracy): their requests, held-out set, grader, report and test modules.
    "oneshot_accuracy.py", "oneshot_accuracy_held_out.py", "oneshot_fact_checks.py", "oneshot_accuracy_report.py",
    "scenario_oneshot_acc_bedroom.py", "scenario_oneshot_acc_bench.py", "scenario_oneshot_acc_classroom.py",
    "scenario_oneshot_acc_counter.py", "scenario_oneshot_acc_crates.py", "scenario_oneshot_acc_desk.py",
    "scenario_oneshot_acc_dining.py", "scenario_oneshot_acc_fence.py", "scenario_oneshot_acc_lamps.py",
    "scenario_oneshot_acc_lighthouse.py", "scenario_oneshot_acc_market.py", "scenario_oneshot_acc_parking.py",
    "scenario_oneshot_acc_planter.py", "scenario_oneshot_acc_room.py", "scenario_oneshot_acc_rug.py",
    "scenario_oneshot_acc_shelf.py", "scenario_oneshot_acc_stage.py", "scenario_oneshot_acc_stairs.py",
    "scenario_oneshot_acc_tv.py", "scenario_oneshot_acc_vase.py",
    "oneshot_decal_checks.py", "scenario_oneshot_decals.py", "scenario_oneshot_decals_tank.py",
    # The heavy cases: the castle one-shot and the dense castle scene's five edits, and the native-reads benchmark.
    "castle_checks.py", "castle_kit.py", "castle_variants.py", "scenario_oneshot_castle.py",
    "heavy_checks.py", "heavy_plan.py", "heavy_report.py", "heavy_scene.py", "heavy_scene_blend.py",
    "scenario_heavy.py",
    # The many-object scenarios: two crowded interiors, their start plans and closed checks.
    "many_object_checks.py", "many_object_scenes.py", "scenario_shop.py", "scenario_workshop.py",
    "view_outline_kit.py",   # The reference comparisons' GUI suites: decoding, read-only wrapping, attaching.
    "bench_native_reads_paths.py", "bench_native_reads_web.py",
    # The robust instruction ratchet and the never-slower floor (doc/angelo/performance.rst): imported by the benchmarks and the
    # ratchet suite, a startup script the floor driver copies into a trace profile, and the floor's host driver.
    "snapshot_paired.py", "perf_abab.py", "perf_rebaseline.py", "floor_addon_trace.py", "bench_floor_launch.py",
    "perf_side_by_side.py",   # The ratchet's side-by-side judgement of counts that drift with the machine.
    # The face and hair one-shots: heads as distance fields, hairstyles, their readings, checks and variants.
    "face_casters.py", "face_compare.py", "face_measure.py", "face_tests.py", "face_truth.py", "face_variants.py",
    "hair_kit.py", "head_checks.py", "head_designs.py", "head_kit.py", "head_sdf.py",
    "scenario_oneshot_hair_long.py", "scenario_oneshot_hair_short.py", "scenario_oneshot_head_anime.py",
    "scenario_oneshot_head_portrait.py", "scenario_oneshot_head_stylised.py",
    "wrapped_op_contract.py",   # Host checks for plain-data typed-operation declarations (WRAPPED_OPS).
    "wrapped_cost_fit.py",   # The wrapped kinds' time costs from the grid (test_native_wrapped_op_cost imports it).
    "wrapped_op_guard_mutations.py",   # Reverts each runner guard and requires its Blender case to fail.
    "wrapped_ops_qa.py",   # Shared QA fixture and runner helpers for test_blender_wrapped_ops* suites.
    "wrapped_op_registration_fixture.py",   # The child script of the ownership suite's registration rollback cases.
    "eval_discovery_tasks.py",   # Live discovery eval task definitions; imported by eval drivers.
    "v330_benchmark_tasks.py",   # Wave 2C 10-task benchmark definitions, milestone scoring & ablation arms.
    "v330_benchmark_checkers.py",   # Wave 2C independent raw-bpy .blend checkers for the 10 benchmark tasks.
    "pmx_fixtures.py",   # Synthetic PMX model & PNG fixtures for PMX Blender and GUI suites (no Blender).
    # v4.1.0 shared host/live E2E fixtures and helpers for Hair Guide Cage, Parametric Character & Tailor/Airflow/IPC.
    "hair_guide_cage_fixtures.py",
    "parametric_character_e2e_audit.py",
    "v410_host_airflow.py", "v410_host_fixture.py", "v410_host_pipeline.py", "v410_host_pointcache.py",
    "v410_host_refinement.py", "v410_host_rollback.py", "v410_host_tailor.py",
    "v410_live_airflow.py", "v410_live_fixture.py", "v410_live_graph_rollback.py", "v410_live_groom_rollback.py",
    "v410_live_pipeline.py", "v410_live_pointcache.py", "v410_live_publication.py", "v410_live_refine_animation.py",
    "v410_live_refine_rollback.py", "v410_live_refinement.py", "v410_live_retessellation.py", "v410_live_tailor.py",
})
