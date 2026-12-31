# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

bl_info = {
    "name": "Angelo Agent Chat", "author": "Hyperbond Studio Pte. Ltd.", "version": (0, 1, 0),
    "blender": (5, 2, 0), "location": "Window > Angelo Chat; Preferences > AI Providers",
    "description": "Native docked/pop-out agent chat with official local runtimes and approved Angelo tools",
    "category": "Interface",
}

_DEFERRED_INTERVAL_S = 0.005
_deferred_stages_done = 0
_deferred_timer = None
_deferred_stages = ()
_deferred_registered = []  # List of (name, guard_work.WorkItem) appended strictly AFTER register succeeds.
_deferred_load_handler = None
_deferred_running = False  # A stage is registering now: its count is published only once it has finished.
_bg_ui_skipped = False


def _stamp_time():
    """Record this file's time as ``addon_utils.enable`` does after its own import. Angelo's start-up layout imports
    the package before enabling it (``opted_out`` in the start-up script), as do the GUI suites and Blender's console,
    and ``enable`` reloads a module without ``__time__`` ("module changed on disk ... reloading"): this file ran twice
    at every start-up. A file changed on disk since this import still differs, and is reloaded as before.
    ``addon_utils`` stamps its ``bl_pkg`` the same way."""
    import os
    try:
        return os.path.getmtime(__file__)
    except OSError:
        return 0


__time__ = _stamp_time()


def __getattr__(name):
    # Blender's glTF exporter looks this up on every enabled add-on; it acts only on Angelo's web exports.
    if name == "glTF2ExportUserExtension":
        from .web_export import WebExportExtension
        return WebExportExtension
    raise AttributeError(name)


def _argv_requests_eager(argv):
    """Opening a .blend file or running a Python script via CLI needs all operators/handlers immediately."""
    for arg in argv[1:]:
        if not isinstance(arg, str):
            continue
        if arg in ("-P", "--python", "--python-expr") or arg.startswith(("--python=", "--python-expr=")):
            return True
        if arg.lower().endswith(".blend"):
            return True
    return False


def _should_defer(bpy, os, sys):
    """Defer heavy non-startup-critical feature imports until after the first frame in GUI sessions."""
    if bpy.app.background or os.environ.get("ANGELO_EAGER_REGISTER") == "1":
        return False
    if _argv_requests_eager(getattr(sys, "argv", ())):
        return False
    timers = getattr(bpy.app, "timers", None)
    return timers is not None and callable(getattr(timers, "register", None))


def _remove_deferred_load_handler(bpy):
    global _deferred_load_handler
    handler = _deferred_load_handler
    if handler is None:
        return
    _deferred_load_handler = None
    handlers = getattr(bpy.app, "handlers", None)
    load_post = getattr(handlers, "load_post", None)
    if load_post is not None:
        from .app_hooks import remove_handler
        try:
            remove_handler(load_post, handler)
        except Exception:
            pass


def _run_stage_items(items, *, catch_errors):
    """Register each (name, import_and_get_pair) item; record rollback ONLY after register() succeeds. A register()
    that fails part-way is undone at once (``undo_part_way``), so the classes it left registered do not outlive it
    unrecorded (the wrapped operations' seal never sees a half-registered module as Angelo's; registration_attempt).
    Each recorded unregister is wrapped as a ``guard_work.WorkItem`` so nothing a confined script plants in
    ``_deferred_registered`` can run unconfined at ``unregister()``."""
    from .guard_work import work as make_work
    from .registration_attempt import recording, undo_part_way
    for name, loader in items:
        raw_unreg, recorded = None, []
        try:
            reg_fn, raw_unreg = loader()
            with recording(recorded):
                reg_fn()
            if raw_unreg is not None:
                unreg_fn = make_work(raw_unreg)
                _deferred_registered.append((name, unreg_fn))
        except Exception as error:
            undo_part_way(name, raw_unreg, recorded)
            if not catch_errors:
                raise
            print(f"Angelo: deferred registration failed for {name}: {error}")


def _freeze_startup_gc():
    import gc
    gc.collect()
    gc.freeze()


def _run_next_stage(*, catch_errors):
    """Register the next deferred stage and only then count it done (Mac 2 audit AUD-W4-08): a caller asking whether
    registration finished never hears yes while a stage's operators, or the seal, are still on their way. Asked again
    from inside a running stage (a stage's own registration reaching a script or a load), it refuses rather than
    report ready or register a stage twice."""
    global _deferred_stages_done, _deferred_running
    if _deferred_running:
        raise RuntimeError("Angelo is still registering its features; try again in a moment")
    _deferred_running = True
    try:
        _run_stage_items(_deferred_stages[_deferred_stages_done], catch_errors=catch_errors)
    finally:
        _deferred_running = False
        _deferred_stages_done += 1   # Attempted: a failed item is reported, never registered twice.
    if _deferred_stages_done == len(_deferred_stages) and _deferred_stages:
        _freeze_startup_gc()


def ensure_deferred_registered(*, catch_errors=False, from_load_handler=False):
    """Synchronously complete any pending post-first-frame feature registration stages (idempotent).

    ``from_load_handler``: called from the deferred load_post handler itself, which must stay in the list while
    Blender dispatches it (removing it then made Blender skip the next handler on that open, review r1). The
    deferral's own timer is left registered too: at its next tick it finds every stage done and retires the handler,
    and an unregister in between removes both, as for any pending deferral (review r2)."""
    global _deferred_timer
    if _deferred_running:   # Before anything: the running stage's own timer and handler stay as they are.
        raise RuntimeError("Angelo is still registering its features; try again in a moment")
    import bpy
    if _deferred_timer is not None and not from_load_handler:
        try:
            timers = getattr(bpy.app, "timers", None)
            if timers is not None and timers.is_registered(_deferred_timer):
                timers.unregister(_deferred_timer)
        except Exception:
            pass
        _deferred_timer = None
    if not from_load_handler:
        _remove_deferred_load_handler(bpy)
    while _deferred_stages_done < len(_deferred_stages):
        _run_next_stage(catch_errors=catch_errors)
    return _deferred_stages_done


def register():
    global _deferred_stages_done, _deferred_timer, _deferred_stages, _deferred_load_handler, _bg_ui_skipped
    import os, bpy  # noqa: E401
    from .cli_windows import no_current_folder_search
    no_current_folder_search()   # First, Windows: no lookup here or in a child searches the current folder.
    if bpy.app.background and os.environ.get("ANGELO_HEADLESS") == "1":   # The headless child registers its own.
        return
    _bg_ui_skipped = bool(bpy.app.background and os.environ.get("ANGELO_EAGER_REGISTER") != "1")
    _deferred_stages_done = 0
    _deferred_timer = None
    _deferred_stages = ()
    _deferred_registered.clear()
    _remove_deferred_load_handler(bpy)
    import sys
    from . import qa_environment  # noqa: F401  First: the QA switches as Angelo started (worker_process).
    from . import tls_distrust
    tls_distrust.install()   # First: every TLS connection in the app refuses compromised CA keys (tls_distrust).
    from . import change_clock
    change_clock.prime()   # Windows: which volumes keep coarse times, listed on a thread; no settle waits for it.
    from . import data_migration, product_env, state_migration, version_carry_over
    # Before anything opens the account store, Media Studio library or agent state. An earlier Blender base's state
    # moves first, so the pre-rename check then sees this version's folder as it is.
    data_migration.migrate_on_startup()
    version_carry_over.carry_over_on_startup(bpy.utils.user_resource('CONFIG'))
    state_migration.migrate_on_startup(bpy.utils.user_resource('CONFIG'))
    deprecated = product_env.deprecated_in_use()
    if deprecated:
        print("Angelo: deprecated environment variables in use; rename them to ANGELO_*:", ", ".join(deprecated))
    from . import console, layout_hold, studio, timer_jobs, ui
    if not bpy.app.background:   # Before the chats or the CLI listener open: one Angelo holds the state folder.
        from . import headless_window, headless_window_app   # doc/angelo/mcp_headless_window.rst
        if headless_window_app.active() and headless_window.supported():
            try:
                headless_window_app.register()   # This process is an app's hidden-window session (macOS, Windows).
            except Exception as error:   # noqa: BLE001  Never a hidden app nobody runs: its window comes up,
                from . import headless_window_reveal   # as the person's, with no session left anywhere.
                headless_window_reveal.abandon(error)
        elif headless_window.supported():   # The person's launch, where hidden sessions exist: every GUI Angelo
            from . import headless_window_lock   # holds the state folder's lock; a hidden session there comes up as
            # this launch's window instead. Elsewhere no hidden session ever holds the folder, so there is no lock.
            try:
                outcome = headless_window_lock.hand_over(ui.state_directory(), bpy.app.binary_path, defer=True)
            except Exception as error:   # noqa: BLE001  A bad lock file or record never stops the add-on loading.
                outcome = None
                print("Angelo: could not take the state folder's lock:", error)
            if isinstance(outcome, headless_window_lock.Choice):   # The person chooses first, on Angelo's card:
                from . import headless_window_busy   # nothing else of Angelo starts in this launch meanwhile.
                headless_window_busy.begin(outcome)
                return
            if outcome in ("revealed", "kept"):   # One Angelo per state folder: the hidden session's window is the
                print("Angelo: the Angelo already running is this launch's window (%s)." % outcome)   # person's now.
                os._exit(0)
    if sys.platform.startswith("linux") and not bpy.app.background:
        from . import desktop_linux   # Its bus worker starts here, on the main thread at registration, never from a
        desktop_linux.service()       # later caller's thread, which could be a script's (desktop_linux.service).
        from . import linux_apps_menu  # A menu entry whose folder moved or went starts this install again (in the
        linux_apps_menu.register()     # background; another live install's entry is left alone).
    timer_jobs.register()   # A load or a quit closes every running timer job before Blender's data goes (timer_jobs).
    layout_hold.register()   # A lock whose timer a load discarded is released.
    sys.modules["_console_angelo"] = console
    sys.modules["_console_angelo_genai"] = studio
    ui.register()
    from . import (document_identity, fab_convert, fbx_textures, restored_document,  # noqa: F401
                   script_confinement_blender, tool_specs, wrapped_ops, write_roots)
    script_confinement_blender.install_app(bpy)
    script_confinement_blender.register_fixed_folders()   # Before any script region: C refuses it after.
    write_roots.register(bpy)
    ui.start_native_checks()   # After install_app: a check's private runtime profile is judged by C's folders.
    wrapped_ops.registry()   # Typed operations' declarations, frozen before any agent script can edit them.
    document_identity.register()   # The document's saved id (save_pre) and a failed load (load_post_fail).
    restored_document.set_state_root(ui.state_directory())
    fab_convert.register()   # The Fab converter child is this app: its binary, read on the main thread.
    tool_specs.refresh_worker_count()   # The start tool's count, now that Workers at once is readable (parallel_setting).
    # Registered here, not in ui.py (pinned at its size by test_native_module_size).
    from . import edit_tool_status, font_watch, prefs_reload, refused_saves, session_rail_input
    session_rail_input.register()   # Concurrent sessions: the session rail and live views (before later overlays).
    prefs_reload.install()   # Reading preferences again (factory, revert, a template) keeps Angelo enabled.
    font_watch.register()    # Rebinds the chat's fonts after Blender reloads its own (a theme preset, Text Rendering).
    edit_tool_status.register()   # The status bar names the person's operation Angelo's work waits for.
    refused_saves.register()   # A save another program keeps refusing (Windows) is told on a card.
    # Synchronous RNA property registrations, render_drivers.watch(), and load_post handlers.
    from . import export_baked, game_physics_ui, job_ui, learn_viewport_guide, render_region, vrm_props, web_shader_ui
    from .ui_shell import state_bus
    state_bus.register()       # Coalesced reactive invalidation bus for studios & v5.0.0 dual-UI seam.
    job_ui.register()          # Background jobs, render_drivers.watch(), and load_post driver tracking.
    render_region.register()   # Render region overlay & load_post cleanup handler.
    learn_viewport_guide.register()  # Non-destructive 3D viewport guide overlay & load_pre cleanup handler.
    export_baked.register()    # Object.angelo_baked RNA property (needed before any scene load/export).
    web_shader_ui.register()   # Material.angelo_web_shader RNA property and material panel.
    game_physics_ui.register() # Game physics RNA properties and Properties > Physics panel.
    vrm_props.register()       # Armature.angelo_vrm and Material.angelo_vrm_mtoon RNA properties.
    from . import render_engines, unreal_render_engine
    unreal_render_engine.register()   # Unreal Engine 5.9 out-of-process RenderEngine (doc/angelo/unreal_render.rst).
    render_engines.register()   # The render engine switcher: Director's top bar, Render > Render Engine (1.0.8).
    if not _bg_ui_skipped:
        from . import (asset_shelf_add, chat_launcher, chat_toggle, library_ui, media_shelf, media_shelf_cover,
                       preview_preparing, shelf_empty, studio_toggle)
        chat_toggle.register()   # Show or hide the chat from the top bar, or Ctrl+Option+N.
        studio_toggle.register()   # Media Studio from Director's top bar and the Angelo menu.
        chat_launcher.register()   # Angelo in the 3D view's corner while the chat is hidden; a click opens it.
        asset_shelf_add.register()   # Generate on every Asset Shelf: Media Studio on the shelf's tab.
        media_shelf.register()   # Object mode's Asset Shelf: models and materials, Media Studio's included.
        media_shelf_cover.register()   # The shelf's samples while the start-up cover hides the 3D views.
        shelf_empty.register()   # A shelf that lists nothing says so and offers Media Studio.
        library_ui.register()   # The Angelo Library: the 3D view's search pill and browser (doc/angelo/library.rst).
        preview_preparing.register()   # "Preparing the preview…" while EEVEE compiles in a view without info text.

    def _mod_pair(mod_name, reg_attr="register", unreg_attr="unregister"):
        def _load():
            import importlib
            mod = importlib.import_module("." + mod_name, __package__)
            return getattr(mod, reg_attr), (getattr(mod, unreg_attr) if unreg_attr else None)
        return (mod_name, _load)

    # Non-startup-critical feature imports & registrations deferred until post-first-frame in GUI mode.
    _deferred_stages = (
        (_mod_pair("app_notices"), _mod_pair("about_card"), _mod_pair("settings_import_ui"),
         _mod_pair("pycache_retention", "schedule", "cancel"), _mod_pair("gui_memory_guard"),
         _mod_pair("studio_assets_host"), _mod_pair("model_catalog_sync")),
        (_mod_pair("rigging_ops"), _mod_pair("hand_grab_ops"), _mod_pair("hand_grab_ui"), _mod_pair("ik_controls"),
         _mod_pair("face_rig_ui"), _mod_pair("shape_key_ops"), _mod_pair("shape_key_ui"), _mod_pair("cloth_refit_ops"),
         _mod_pair("weight_inpaint_ops"),
         _mod_pair("cloth_multilayer_ops"), _mod_pair("cloth_refit_ui"), _mod_pair("garment_draw_panel"),
         _mod_pair("garment_fold_draw"), _mod_pair("wrinkle_maps_ops"), _mod_pair("garment_studio_ops"),
         _mod_pair("garment_studio_ui"), _mod_pair("garment_tailor_seam_modal"), _mod_pair("studios.sim_pipeline.node_tree"), _mod_pair("poly_flow_extrude"), _mod_pair("retopo_surface_draw"),
         _mod_pair("ref_board_overlay"), _mod_pair("ref_camera_solve"), _mod_pair("char_precision_ui"),
         _mod_pair("char_conform_ops"), _mod_pair("char_conform_ui"), _mod_pair("rig_transfer_joints_modal"),
         _mod_pair("body_jiggle_region_modal"), _mod_pair("rig_transfer_ui"), _mod_pair("volume_array_ui"),
         _mod_pair("shelves_migrator_ui"), _mod_pair("uv_layout_ui"), _mod_pair("loops_menu"),
         _mod_pair("shape_cut_tool"), _mod_pair("bevel_edit_tool"), _mod_pair("detail_insert_tool"),
         _mod_pair("decal_ui"), _mod_pair("collision_fit"), _mod_pair("jolt_physics_ui_ops"), _mod_pair("splat_mesh"), _mod_pair("skeleton_check_ui"),
         _mod_pair("scatter_ui"), _mod_pair("scatter_paint_ui"), _mod_pair("detail_ui"), _mod_pair("helpers_ui"),
         _mod_pair("pixel_art_ui"), _mod_pair("flesh"), _mod_pair("anim_layers_ui"), _mod_pair("animator_pack_ui"),
         _mod_pair("studios.motion_ref_deck.overlay"),
         # Same tick as every operator a wrapped operation calls (AUD-W4-08; test_native_deferred_registration pins it).
         _mod_pair("wrapped_op_runner", "seal", None)),
        (_mod_pair("ai_render_card"), _mod_pair("bake_maps_card"), _mod_pair("motion_card"),
         _mod_pair("motion_between_card"), _mod_pair("motion_combo_card"), _mod_pair("uv_checker"),
         _mod_pair("uv_inspect"), _mod_pair("look_ui"), _mod_pair("anime_ui"), _mod_pair("hair_ui"),
         _mod_pair("learn_guide_presets"), _mod_pair("sky_ui"), _mod_pair("light_ui"), _mod_pair("takes_ui"),
         _mod_pair("blockout_video_ui"), _mod_pair("pbr_paint_ui"), _mod_pair("mograph_fields_ui"),
         _mod_pair("pro_scene_ui"), _mod_pair("skin_voxel_ui"), _mod_pair("v27_physics_ui"), _mod_pair("v27_char_ui"),
         _mod_pair("v30_fluids_ui"), _mod_pair("v30_pipeline_ui"), _mod_pair("agent_macro_ui"),
         _mod_pair("server_offload_ui"), _mod_pair("game_dev_ui"), _mod_pair("arch_cad_ui"), _mod_pair("openpbr_ui"),
         _mod_pair("image_to_pbr_ui"), _mod_pair("char_studio_ui"), _mod_pair("char_pose_ops"),
         _mod_pair("hand_motion_ui"), _mod_pair("face_eye_ui"), _mod_pair("groom_abc_export"),
         _mod_pair("hair_card_studio_ui"), _mod_pair("ref_sandbox_ui"), _mod_pair("fracture_damage_ui"),
         _mod_pair("surface_effects_ui"), _mod_pair("foliage_ui"), _mod_pair("jewelry_ui"),
         _mod_pair("diagnostics_panel_ui"), _mod_pair("scene_qa_ui"), _mod_pair("cloth_to_bones"),
         _mod_pair("phone_model_pipeline"), _mod_pair("studio_command_palette"), _mod_pair("places_card"),
         _mod_pair("external_pairing_ui"), _mod_pair("light_mixer_ui"), _mod_pair("photo_drop"),
         _mod_pair("tension_map"), _mod_pair("retopology_ui"), _mod_pair("markup_ui"),
         _mod_pair("lasso_target_select"), _mod_pair("web_export_ui"), _mod_pair("engine_export_ui"),
         _mod_pair("vrm_ui"), _mod_pair("extra_exports_ui"), _mod_pair("blend_compact_ui"),
         _mod_pair("model_import_ui"), _mod_pair("shot_capture_ui"), _mod_pair("magnific_ops")),
        (_mod_pair("engine_link_ui"), _mod_pair("engine_suggest_ui"), _mod_pair("director_select_through"),
         _mod_pair("feedback_ui"), _mod_pair("learn_ui"), _mod_pair("planning_ui"), _mod_pair("context_folder_ui"),
         _mod_pair("rules_ui"), _mod_pair("component_packs_ui"), _mod_pair("view3d_angelo_menu"),
         _mod_pair("node_editor_layout_ui"),
         _mod_pair("script_confinement_blender", "late_order_for_qa", None)),
    )
    if _bg_ui_skipped:
        from .headless_fast_path import BG_SKIP_DEFERRED
        _deferred_stages = tuple(s for s in (tuple(i for i in st if i[0] not in BG_SKIP_DEFERRED) for st in _deferred_stages) if s)
    if _should_defer(bpy, os, sys):
        handlers = getattr(bpy.app, "handlers", None)
        load_post = getattr(handlers, "load_post", None)
        if load_post is not None:
            persistent = getattr(handlers, "persistent", None)

            def _on_load_post(*_args):
                # Never removes itself during the dispatch: Blender then skips the next handler on that open
                # (bpy_app_handlers.cc), e.g. decal_props._loaded. _step_deferred's next tick retires it.
                ensure_deferred_registered(catch_errors=True, from_load_handler=True)

            handler = persistent(_on_load_post) if callable(persistent) else _on_load_post
            _deferred_load_handler = handler
            from .app_hooks import add_handler
            add_handler(load_post, handler)   # Once, a reloaded copy replaced (app_hooks).

        def _step_deferred():
            global _deferred_timer
            if _deferred_running:
                return _DEFERRED_INTERVAL_S   # A stage is registering: the next tick continues.
            if _deferred_stages_done < len(_deferred_stages):
                _run_next_stage(catch_errors=True)
            if _deferred_stages_done < len(_deferred_stages):
                return _DEFERRED_INTERVAL_S
            _deferred_timer = None
            _remove_deferred_load_handler(bpy)
            return None

        _deferred_timer = _step_deferred
        bpy.app.timers.register(_step_deferred, first_interval=0.0, persistent=True)
    else:
        ensure_deferred_registered(catch_errors=False)


def unregister():
    global _deferred_stages_done, _deferred_timer, _deferred_stages
    import gc, os, bpy  # noqa: E401
    if bpy.app.background and os.environ.get("ANGELO_HEADLESS") == "1":   # The headless child registers its own.
        return
    gc.unfreeze()
    import sys
    restart = sys.modules.get(__name__ + ".update_restart")   # First: a later step that raises (the add-on is
    if restart is not None:                                   # already disabled then) must not leave Restart to
        restart.unregister()                                  # Update's Save As watch or settle live.
    from . import wrapped_op_seal
    wrapped_op_seal.release()   # The next registration seals its own operators again (AUD-PB-01).
    if _deferred_timer is not None:   # Then the deferred stages: none starts after this.
        timers = getattr(bpy.app, "timers", None)
        if timers is not None and timers.is_registered(_deferred_timer):
            timers.unregister(_deferred_timer)
        _deferred_timer = None
    _remove_deferred_load_handler(bpy)
    _deferred_stages_done = 0
    _deferred_stages = ()
    from . import headless_window_busy   # A launch that waited for the person's choice registered only its card.
    if headless_window_busy.waiting():
        headless_window_busy.end()
        return
    from .guard_work import run as run_work
    # Unwind only the exact deferred modules whose register() succeeded, in reverse order, through guard_work so a
    # callable a confined script planted in _deferred_registered is refused (raw) or runs confined (WorkItem).
    while _deferred_registered:
        entry = _deferred_registered.pop()
        if type(entry) is not tuple or len(entry) != 2:
            continue
        name, unreg_fn = entry
        try:
            run_work(unreg_fn)
        except Exception as error:
            print(f"Angelo: deferred unregister failed for {name if type(name) is str else '?'}: {error}")
    from . import grant_hints
    grant_hints.unregister()   # No hint or draw handler outlives the add-on.
    from . import (codex_runtime, edit_tool_status, export_baked, font_watch, game_physics_ui, job_ui,
                   learn_viewport_guide, prefs_reload, refused_saves, render_engines, render_region,
                   session_rail_input, ui, unreal_render_engine, vrm_props, web_shader_ui)
    if not _bg_ui_skipped:
        from . import (asset_shelf_add, chat_launcher, chat_toggle, library_ui,
                       media_shelf, media_shelf_cover, preview_preparing, shelf_empty, studio_toggle)
        library_ui.unregister()
        preview_preparing.unregister()
        shelf_empty.unregister()
        media_shelf_cover.unregister()
        media_shelf.unregister()
        asset_shelf_add.unregister()
        studio_toggle.unregister()
        chat_launcher.unregister()
        chat_toggle.unregister()
    render_engines.unregister()
    unreal_render_engine.unregister()
    vrm_props.unregister()
    game_physics_ui.unregister()
    web_shader_ui.unregister()
    export_baked.unregister()
    render_region.unregister()
    learn_viewport_guide.unregister()
    job_ui.unregister()
    from .ui_shell import state_bus
    state_bus.unregister()     # Remove reactive scene bus handlers, timers, and tokens cleanly.
    prefs_reload.uninstall()   # Disabled (by the person, or at exit): Blender's own add-on resets again.
    edit_tool_status.unregister()
    refused_saves.unregister()
    font_watch.unregister()
    session_rail_input.unregister()
    ui.unregister()
    from . import document_identity, layout_hold, timer_jobs, write_roots, write_turn
    write_roots.unregister(bpy)
    document_identity.unregister()
    codex_runtime.close_all()  # Shared Codex app-servers outlive their chats until the add-on unloads.
    write_turn.close_all(2.0)   # Then the receipts their warm-ups left: nothing writes into the state folder after.
    layout_hold.unregister()
    timer_jobs.unregister()   # Last: each module above unregistered its own timers; the jobs left end, aborted.
    for mod_name, fn_name in (("playback_cache_live", "reset_playback_cache_state"),
                              ("neural_deformer_export", "reset_neural_hook_state"),
                              ("shader_node_previews", "set_shader_node_previews"),
                              ("studios.hard_surface.ops", "unregister_preview_handlers"),
                              ("studios.audio_spectrum.ops", "unregister_audio_handlers"),
                              ("studios.dcc_parity.ops", "unregister_soft_selection_handler"),
                              ("studios.airflow.flow_view", "disable_flow_view_overlay")):
        mod = sys.modules.get(__name__ + "." + mod_name)
        if mod is not None and callable(getattr(mod, fn_name, None)):
            getattr(mod, fn_name)(False) if fn_name == "set_shader_node_previews" else getattr(mod, fn_name)()
    sys.modules.pop("_console_angelo", None)
    sys.modules.pop("_console_angelo_genai", None)
    for mod_name in ("schema_compaction", "codex_reference", "tool_specs", "plan_schema", "action_catalog",
                     "rna_rules", "cache_affinity", "claude_direct_schema", "claude_plan_guidance", "codex_plan",
                     "view_policy", "identifiers", "scene_settings", "api_lookup"):
        mod = sys.modules.get(__name__ + "." + mod_name)
        if mod is None: continue
        clear = getattr(mod, "clear_caches", None)
        if callable(clear): clear()
        elif mod_name == "claude_direct_schema" and hasattr(mod, "_tools"):
            mod._tools.cache_clear()
        elif mod_name == "claude_plan_guidance" and hasattr(mod, "_lean_parts_cached"):
            mod._lean_parts_cached.cache_clear()
        elif mod_name == "codex_plan" and hasattr(mod, "_documents"):
            mod._documents.cache_clear()
