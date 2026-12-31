# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where work from outside the person's present input lands in the add-on, for test_native_dialog_consent (the
reviews of c76f2f1 and a6edbf3: B, S2). Every ``bpy.app.timers.register`` site and every main-thread drain of a
worker queue (a ``get_nowait`` consumer) is here: one that applies results reaches the note at the apply-sites named,
``(module, function)`` whose own body calls it; any other says why it lands none. A new one fails the test until it
is classified here. test_native_landing proves the notes come once per result, never per progress tick."""

NOTES = ("grant_gestures.landed", "grant_gestures.agent_changed")

# Timer (file, callback as written, first 40 characters) -> the apply-sites that note it.
LANDS = {("flow_host.py", "pump"): (("flow_runner.py", "advance"), ("studio_generation.py", "pump")),
         ("studio.py", "pump"): (("studio.py", "pump"), ("studio_generation.py", "pump")),
         ("photo_drop_jobs.py", "_watch"): (("photo_drop_jobs.py", "_step"),),
         ("library_host.py", "_tick"): (("library_host.py", "pump"), ("fab_host.py", "pump")),
         ("job_ui.py", "_tick"): (("job_manager.py", "_end"),),
         ("engine_link.py", "_tick"): (("engine_link.py", "_handle"),),
         ("ui.py", "pump"): (("blender_tools.py", "execute"),)}   # Agent tool calls: the agent's change.

# Persistent timers that land nothing, and why.
LANDS_NONE = {
    # Persistent (a file load drops other timers before load_post): settles the Sky card's preview after an Undo, a
    # Redo, a load or an append, and gives cameras back a clip end no sky needs. No job result lands.
    ("sky_preview.py", "edit_tool_hold.guarded(_settle)"): "settles the Sky card's preview; no job result",
    ("app_notices.py", "tick"): "shows app notices", ("chat_composer.py", "callback"): "wakes composer caret blink",
    ("chat_toggle.py", "_watch"): "redraws bars, moves the corner",
    ("chat_view.py", "animate_popovers"): "animation", ("engine_link_ui.py", "_start_remembered"): "starts a link",
    ("engine_suggest_ui.py", "tick"): "scans for engines to suggest", ("font_watch.py", "check"): "reloads fonts",
    ("job_render_video.py", "reap"): "an encoder's end; its job ends in JobManager._end",
    ("job_ui.py", "_startup"): "restores job tags at startup, before any dialog",
    ("job_ui.py", "_keep_pending"): "publishes a stopped render's frames as files",
    ("detail_frame_life.py", "_retry_pending"): "keeps a held object's panels frame once the person's operation ends",
    ("detail_frame_life.py", "_sweep_once"): "checks every panels holder and record once after enable or a load",
    ("media_shelf_cover.py", "_tick"): "shelf cover drawing",
    ("parallel_sessions.py", "_tick"): "worker chats' progress; their edits land through the merge tool",
    ("pycache_retention.py", "start"): "a cleanup thread", ("refused_saves.py", "_tell"): "shows a card",
    ("script_confinement_startup.py", "_settle_active_roots"): "republishes confined-script write roots once an agent modal ends; no scene change",
    ("session_rail_input.py", "_watch"): "the rail's input handler and pictures",
    ("studio_assets_host.py", "_tick"): "the asset browser's lists", ("studio_library_ops.py", "_poll_free"):
    "reports freed space", ("thread_start.py", "function"): "retries starting a thread",
    ("update_ui.py", "tick"): "update checks", ("addon_compat_live.py", "_poll"): "redraws the update card while add-on listings answer",
    ("model_catalog_sync.py", "tick"): "refreshes the signed remote model catalog in the background and redraws Media Studio; no scene change",
    ("update_ui.py", "_ready_tick"): "update card pace",
    ("web_preview.py", "_tick"): "exports the scene for the preview (reads)",
    ("face_rig_live.py", "_apply"): "a phone's face values on the faces chosen at Go Live: the stream the person "
    "opened and watches (key values, board properties; nothing added or removed). Its recording keys through Stop "
    "and Key, the person's own press",
    ("web_readback.py", "_tick"): "delivers a web export's read-back to its chat (no scene change)",
    ("worker_pool.py", "_timer"): "worker processes ahead of need",
    ("worker_pool.py", "worker_sessions._tick"): "binds workers; their edits land through the merge tool",
    ("worker_queue.py", "worker_sessions._tick"): "binds workers; their edits land through the merge tool",
    # A texture-set bake's two cleanups (bake_maps_lifecycle), both persistent and neither a job result:
    ("bake_maps_lifecycle.py", "callback"): "waits until the bake's worker has stopped, then puts back the scene's "
    "settings, images and scratch data the bake held (defer_restore)",
    ("bake_maps_lifecycle.py", "edit_tool_hold.guarded(cleanup)"): "on the next tick after a save or copy put the "
    "visible state back (restore_before_copy): removes the scratch IDs and targets the bake made, or keeps them as "
    "recovery evidence; it can run before JobManager._end",
    ("third_party_mcp_ops.py", "finish_pending_disable"): "runs the person's own click-queued third-party MCP add-on "
    "disable or switch strictly after the click's grant scope exits; no background job result lands"}

# Timers that are not persistent, by why they land nothing.
TIMERS_NONE = {
    "the picture viewer's own work (its picture's load, a marked picture's encode and send, a paid edit's progress)": {
        ('markup_overlay.py', '_load'), ('markup_send.py', 'deliver'), ('markup_edit_host.py', 'follow'),
        ('markup_edit_host.py', 'finish')},
    "a hidden-window session's life (its saves, its end, its window brought up for the person)": {
        ('headless_window_app.py', 'tick'), ('headless_window_reveal.py', 'timer_once.once(bring_up, session, show,'),
        ('headless_window_reveal.py', 'check'),
        ('headless_window_busy.py', '_show'), ('headless_window_busy.py', '_follow'),
        ('headless_window_busy.py', '_await_reveal')},
    'AI Providers redraw': {('providers_page_personal.py', '_follow')},
    'AI Providers scrolled to a section (a View2D pan of the Preferences region)': {('providers_page_jump.py', 'pan')},
    'AI Providers sheet and animation': {('providers_page_host.py', '_animate'), ('providers_page_host.py', '_watch_sheet'), ('providers_page_host.py', 'live_windows.deferred(lambda: bpy.contex'), ('providers_page_host.py', 'lambda: function() if _sheet is card els')},
    'Preferences redraw': {('external_ui.py', '_redraw')},
    "shows a refused Strict script protection change in the status bar": {
        ('strict_protection.py', "lambda: studio_library_ops.report('WARNI")},
    "a bake's next step (its end lands in JobManager._end)": {('job_bake_maps.py', 'self.chain')},
    "a motion job's time slices, guarded (motion_steps.Slices; its new action lands in JobManager._end)": {
        ('motion_steps.py', 'self.guarded_tick')},
    "removes motion work scenes and objects no running job owns, after an undo, redo or load (guarded)": {
        ('motion_workspace.py', '_sweep_timer')},
    "removes a stopped bake check's own scene once its render job ended (its facts land in JobManager._end)": {
        ('bake_check_host.py', 'self._close_timer')},
    "a control's repeat while held": {('canvas_controls.py', 'fire')},
    "a look's progress (it ends in JobManager._end)": {('look_notify.py', '_timer')},
    'asks to free space': {('studio_assets_host.py', 'studio_library_ops.ask_free')},
    'builds Studio tabs': {('studio_tab_build.py', 'step')},
    'builds Studio workspaces': {('studio_workspaces.py', '_first_check'), ('studio_workspaces.py', 'live_windows.deferred(lambda: bpy.contex'), ('studio_workspaces.py', 'step')},
    "the Quick Helpers wheel's fade-in and owning-region watch": {('helper_wheel.py', 'session.timer')},
    "reports Save Version's already-published outcome to the status bar after the person's save confirmation": {
        ('helpers_save_continue.py', '_report_timer')},
    'cards: animation and wake-up': {('card_host.py', '_animate'), ('card_host.py', '_end_nudge'), ('card_host.py', 'run')},
    'cards: a shown card moved to a roomier area (card_host_area.recheck)': {
        ('card_host_area.py', 'live_windows.deferred(lambda: bpy.contex')},
    "cards: a closed card's cover cleared once no agent script runs": {('card_host_cover.py', 'clear_cover')},
    'chat docking and placement': {('chat_toggle.py', '_dock_when_drawn'), ('chat_toggle.py', 'chat_launcher.update')},
    'crash notices and owed crash state': {('crash_ui.py', '_settle'), ('crash_ui.py', 'check')},
    'frames the view after a merge': {('merge_framing.py', 'attempt'), ('merge_framing.py', 'lambda: _settled(lead_id, held())')},
    'frees data no one uses': {('studio_assets_landing.py', '_free_unused')},
    'hides editor chrome': {('chrome_guard.py', 'timer_once.once(_hide_space, space_key)'), ('chrome_guard.py', 'timer_once.once(guard_all)'), ('chrome_guard.py', 'settle')},
    'hint expiry': {('grant_hints.py', '_expire')},
    'live view redraw': {('live_view_draw.py', 'redraw')},
    "decals: re-fits the decals the person moves, or whose host they edit, as they do it (their own edit)": {
        ('decal_props.py', '_run')},
    "decals: the bake the person started on the card, one Cycles bake per tick (their own act)": {
        ('decal_ui.py', 'tick')},
    "decals: starts the hand tool the person chose on the card (their own click)": {
        ('decal_ui.py', 'live_windows.deferred(lambda: bpy.contex')},
    "scatter: starts the hand paint brush the person chose on the card (their own click)": {
        ('scatter_paint_ui.py', 'live_windows.deferred(lambda: bpy.contex')},
    "hair: opens the stylized hair toolkit card or starts its hand draw tool the person chose (their own click)": {
        ('anime_ui.py', 'live_windows.deferred(lambda: bpy.contex'),
        ('hair_profile_editor.py', 'live_windows.deferred(lambda: bpy.contex'),
        ('hair_sculpt_tool.py', 'live_windows.deferred(lambda: bpy.contex')},
    "hair: rebuilds live hair locks after the person edits a guide curve (guarded, their own edit)": {
        ('hair_sculpt_live.py', '_TIMER')},
    "decals: opens the file browser, then the card again on Your Pictures, the person asked for (their own clicks)": {
        ('decal_picture_ops.py', 'live_windows.deferred(lambda: bpy.contex')},
    'overlay redraw': {('library_actions.py', 'tick'),
                       ('library_overlay_ghost.py', 'edit_tool_hold.guarded(lambda: library_o'),
                       ('overlay.py', '_tick')},
    'redraws the chat when a timed cover lapses': {('chat_covers.py', 'timer')},
    'popover redraw': {('conversations_popover.py', '_tick')},
    "retries saving a deferred chat rename once another window or worker releases the chat file; no scene change": {
        ('conversations_ui.py', '_retry')},
    "the preview note's redraw": {('preview_preparing.py', '_redraw_due')},
    'quits a crashed copy': {('crash_gpu.py', 'quit_this_one')},
    'records binding digests': {('export_baked.py', '_record')},
    "runs held work after the person's tool": {('edit_tool_hold.py', 'function')},
    "runs the person's Learn step": {('learn_ui.py', 'step')},
    'scrollbar fade': {('chat_scrollbar.py', '_fade')},
    'shelf catalogue and redraw': {('media_shelf.py', 'choose'), ('media_shelf.py', 'run')},
    'shows a card': {('about_card.py', '_show_whats_new')},
    'shows a suggestion card': {('engine_suggest_ui.py', '_pump')},
    "shows a waiting request's card": {('engine_link_ui.py', '_pump')},
    "shows an AI render's result card": {('ai_render_card.py', '_watch_run')},
    'shows the region render card': {('render_region.py', 'lambda: _draw_when_shown(held)'), ('render_region.py', 'show')},
    "the Director bar's clock": {('director.py', '_timer')},
    "the chat's layout": {('chat_paint.py', 'ui._layout_timer')},
    "the chat's layout and closing": {('ui.py', '_layout_timer'), ('ui.py', 'closing')},
    "the chat's layout and the person's presses": {('chat_hide.py', '_apply_presses'), ('chat_hide.py', 'ui._layout_timer')},
    "the composer's drag scroll": {('composer_input.py', 'tick')},
    "the connect prompt's fade": {('connect_hero.py', '_tick')},
    "the installer's poll": {('update_restart_handoff.py', 'restart._poll_installer')},
    "the launcher's blink and placement": {('chat_launcher.py', '_idle'), ('chat_launcher.py', 'live_windows.deferred(lambda: bpy.contex')},
    "the marble's animation": {('marble_host.py', '_tick')},
    "deferred add-on startup registration (registers menus/cards; touches no user scene)": {
        ('__init__.py', '_step_deferred')},
    "finishes write-roots Preferences and document path scan once Blender leaves RestrictBlend": {
        ('write_roots_hooks.py', '_deferred_init')},
    "drains and restores a cancelled UV Layout modal run (the person's own run)": {
        ('uv_layout_ui.py', 'self.timer')},
    "the person's card action after their tool": {('render_region_card.py', 'edit_tool_hold.guarded(lambda: _run(acti')},
    "the person's drop steps": {('photo_drop.py', 'step')},
    "the Edit Bevels card's mesh put back after a mode change, after their tool": {
        ('bevel_edit_watch.py', '_timer')},
    "the person's library action after their tool": {('library_ui.py', 'edit_tool_hold.guarded(later, waiting=Tr')},
    "the person's settings import and its cards": {('settings_import_ui.py', '_ask_import'), ('settings_import_ui.py', '_ask_undo'), ('settings_import_ui.py', 'timer_once.once(_show_queued)'), ('settings_import_ui.py', 'timer_once.once(after_setup, source, key'), ('settings_import_ui.py', 'timer_once.once(function)')},
    "the rail's pictures": {('rail_pictures.py', '_tick')},
    "the rail's redraw": {('rail_redraw.py', '_recheck')},
    'the region pills (window UI)': {('render_region_pills.py', 'edit_tool_hold.guarded(run, waiting=True'), ('render_region_pills.py', 'live_windows.deferred(lambda: bpy.contex')},
    'the welcome slides': {('welcome_slides.py', 'live_windows.deferred(lambda: bpy.contex'), ('welcome_slides.py', 'step')},
    'the welcome slideshow': {('intro.py', '_tick'), ('intro.py', 'open_when_ready')},
    'tile previews': {('studio_tile_previews.py', '_tick')},
    'top bar redraw': {('top_bar_anchor.py', 'redraw')},
    "the restart phase's one timer (update_restart_phase): the Save As watch (_watch_save) or the wait for the "
    "document to settle before the hand-over (settled)": {('update_restart_phase.py', 'function')},
    "closes a restart Save As File Browser the add-on's unregister left without its operator (window UI)": {
        ('update_restart_save.py', 'close_left')},
    'warms view shaders': {('view_warm.py', 'run'), ('view_warm.py', 'spread')},
    'window UI, deferred': {('anim_layers_ui.py', 'live_windows.deferred(lambda: bpy.contex'), ('asset_browser_entry.py', 'live_windows.deferred(lambda: bpy.contex'), ('asset_shelf_add.py', 'live_windows.deferred(lambda: bpy.contex'), ('chat_drop.py', 'live_windows.deferred(lambda: bpy.contex'), ('chat_hint.py', 'live_windows.deferred(lambda: bpy.contex'), ('flow_open.py', 'live_windows.deferred(lambda: bpy.contex'), ('flow_window.py', 'live_windows.deferred(lambda: bpy.contex'), ('layout_after.py', 'live_windows.deferred(lambda: bpy.contex'), ('library_overlay.py', 'live_windows.deferred(lambda: bpy.contex'), ('splash_setup.py', 'live_windows.deferred(lambda: bpy.contex'), ('studio.py', 'live_windows.deferred(lambda: bpy.contex'), ('studio_toggle.py', 'live_windows.deferred(lambda: bpy.contex'), ('uv_inspect.py', 'live_windows.deferred(lambda: bpy.contex')},
}

# Main-thread drains of worker queues (file, function) -> the apply-sites that note them, or why they land none.
DRAINS_LAND = {("library_host.py", "pump"): (("library_host.py", "pump"),),
               ("studio.py", "pump"): (("studio.py", "pump"),),
               ("studio_commits.py", "pump"): (("studio_generation.py", "pump"),),
               ("controller.py", "_pump_tools"): (("blender_tools.py", "execute"),),
               ("studio_agent.py", "execute"): (("blender_tools.py", "execute"),)}
DRAINS_NONE = {
    ("guard_work.py", "_close"): "a pool's shutdown takes back its own queued jobs, only to cancel their futures; "
                                 "nothing it takes runs or lands anything",
    ("motion_engine.py", "poll"): "the motion worker's progress and answer for one request, kept on the request: the "
                                  "motion lands on the rig through the job's guarded slices and JobManager._end",
    ("external_requests.py", "take"): "status, session new and an app's messages to Angelo's agent: its turns land "
                                      "through the chat's own tool pump (controller._pump_tools), never here",
    ("headless_window_app.py", "step"): "the hidden session's launcher messages (close, show, a decline) and signals",
    ("api_connections.py", "pump"): "a connection's check result (Preferences)",
    ("authentication.py", "pump"): "a sign-in's result", ("catalogs.py", "pump"): "model catalogues",
    ("controller_recovery.py", "rebind_after_restore"): "drops stale tool results after a restore",
    ("deferred_stage_cleanup.py", "_flush_close_activities"): "stores queued chat activity rows before journal "
                                                              "compaction on close or reset; re-queues other events "
                                                              "and changes no Blender data",
    ("edit_tool_hold.py", "next_event"): "the person's own held input, replayed",
    ("engine_link_writeback.py", "finished"): "an engine-side save's completion (files in its project)",
    ("guard_work.py", "shutdown"): "drains at shutdown",
    ("memory_project_ui.py", "clear"): "task memory panel", ("memory_project_ui.py", "pump"): "task memory panel",
    ("saved_keys.py", "pump"): "saved keys' status", ("snapshot_service.py", "pump"): "checkpoint notices",
    ("studio_provider_ui.py", "drain_events"): "Scenario studio model list results for Media Studio's picker; no scene change",
    ("web_readback.py", "_tick"): "a web export's read-back for its chat",
    ("worker_mirror_pump.py", "pump"): "a worker chat's mirror; its edits land through the merge tool"}
