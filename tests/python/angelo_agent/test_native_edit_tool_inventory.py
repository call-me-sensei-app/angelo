# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every main-thread callback of the add-on is guarded or reviewed: the person's operation is never touched.

Angelo's own work reaches Blender's data from timers and app handlers (and the UI pump's stages). Each one either
goes through the one choke point, ``edit_tool_hold.guarded`` (it waits while the person's operation is in progress
and claims the modal operators it starts as Angelo's), or is reviewed here as touching no data the person's operation
edits, with the reason. ``edit_tool_inventory.sites`` finds them all by AST; a new one fails
``test_every_callback_is_guarded_or_reviewed`` until it is guarded or reviewed, and a reviewed one that went away
fails as stale. Break-it re-review 2026-11-13 (F1, F2, S5): a pending import's poll and the texture-set bake chain
escaped a pin of named routes.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest

from edit_tool_inventory import modals, sites

UI = "draws or animates Angelo's own interface (cards, chat, rail, popovers, notices); reads no scene data"
INPUT = "starts Angelo's own canvas input handler (a passive modal) in a window once it is drawn"
LAYOUT = ("lays out Angelo's own areas or workspaces after the person's click or at start-up; a layout change waits "
          "for interactions itself (layout_hold, layout_blocking)")
CLICK = "follows the person's own click or drop on Angelo's interface: their act, in a window they are using"
PROCESS = "a process, thread, file or network step; touches no Blender data"
LIFECYCLE = ("runs at a file load, save, undo, redo or exit, none of which happens during an operation in progress "
             "(Blender's autosave waits by the same rule; the person's own Save or Undo ends theirs first)")
MARK = "a depsgraph handler that only marks: it reads the update list (ids and flags), never object or edit data"
EDIT_MARK = ("a live preview's edit notice (scene_changes.edited): runs as Angelo's own tool finishes and only notes "
             "the time; reads no object or edit data")
CHILD = "runs in a child Blender (a render, encode or headless worker), which has no person's window"
IDLE = "frames or draws only while its window runs no interaction (its own tool_running or interaction_active check)"
PUMP = "the UI pump: each stage that touches data holds itself (test_native_edit_tool_paths, PUMP_STAGES)"
SELF = "edit_tool_hold's own retry: it runs its function only once nothing is in progress"

DRAW = ("a draw callback: draws Angelo's own overlay from its own state; never reads object or edit data (no drawing "
        "module imports scene_queries, scene_geometry or bmesh)")
FRAMES = ("a draw callback that only counts the frames drawn in the area Angelo's own card is shown in; draws "
          "nothing and reads no scene data")
CARD = "a card's own poll or close: reads the card's own state or a job's progress record; no scene data"
BAKE_END = "marks a bake's end; the next step runs from the guarded chain or the guarded job tick"
RENDER_MARK = ("counts renders of other scenes (a render_init handler that only marks); the bake check reads the count "
               "at its next guarded job tick")
SPLIT = ("ticks once (edit_tool_hold.ticked) and keeps its interface moving; its data stages hold "
         "(test_native_edit_tool_paths, test_split_ticks_keep_their_interface_and_hold_their_data)")
STAGE = "keeps Angelo's private stage scenes from evaluating; touches only those scenes"

REVIEWED = {
    ('mograph_fields_gizmo.py', 'ensure_field_gizmo_handler', 'draw', '_draw_field_and_group_gizmos'):
        "draws the field and group outlines from object transforms and stored settings",
    ('mograph_fields_gizmo.py', 'ensure_live_field_frame_handler', 'handler:frame_change_post', '_on_live_field_frame_change'): IDLE,
    ('neural_deformer_export.py', 'install_neural_live_hook', 'handler:frame_change_post', '_on_neural_frame_change'): IDLE,
    ('playback_cache_live.py', 'ensure_playback_hooks', 'handler:frame_change_pre', '_on_frame_change_cached'): IDLE,
    ('playback_cache_live.py', 'ensure_playback_hooks', 'handler:depsgraph_update_post', '_on_depsgraph_invalidate'): MARK,
    ('playback_cache_live.py', 'ensure_playback_hooks', 'draw', '_draw_timeline_cache_bar'): DRAW,
    ('pro_scene_group_live.py', 'ensure_group_depsgraph_sync', 'handler:depsgraph_update_post', '_sync_collection_mods_on_depsgraph'): IDLE,
    ('shader_node_previews.py', 'set_shader_node_previews', 'draw', '_draw_shader_node_previews'):
        "draws thumbnails at shader nodes using their settings, without editing the node tree",
    ('__init__.py', 'register', 'timer', '_step_deferred'): "imports and registers deferred Angelo UI/operator modules post-first-frame; reads no scene data",
    # Motion from Words and In-between cards (motion_card_actions): a setup's or a removal's redraw, and the job's
    # progress read from its record; the motion itself goes on through motion_steps' guarded slices.
    ('motion_card_actions.py', '_download', 'helper:host.after', 'lambda: _redraw_while_setting_up(card, host)'): UI,
    ('motion_card_actions.py', '_remove_models', 'helper:host.after', 'lambda: _redraw_while_removing(card, host)'): UI,
    ('motion_card_actions.py', '_submit', 'helper:host.after', 'lambda: _poll_job(card, host)'): CARD,
    ('motion_workspace.py', 'register', 'handler:dynamic', '_deferred_sweep'): LIFECYCLE,   # Only queues the guarded sweep.
    ('about_card.py', 'AboutCard.act', 'timer', '_show_whats_new'): UI,
    ('addon_compat_live.py', '_ask', 'timer', '_poll'): UI,
    ('ai_render_card.py', 'AiRenderCard._render', 'timer', '_watch_run'): UI,
    ('sidebar_tab.py', 'show', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): UI,
    ('app_notices.py', 'register', 'timer', 'tick'): UI,
    ('asset_browser_entry.py', '_start_input', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): INPUT,
    ('asset_shelf_add.py', '_ensure_input', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): INPUT,
    ('asset_shelf_add.py', 'activate', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('asset_shelf_add.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('canvas_controls.py', '_redraw_later', 'timer', 'fire'): UI,
    ('grant_hints.py', 'show', 'draw', '_draw'): UI,
    ('grant_hints.py', 'show', 'timer', '_expire'): UI,
    ('grant_hints.py', '_schedule_cleanup', 'timer', '_expire'): UI,
    ('bevel_edit_watch.py', 'register', 'handler:undo_pre', '_undo_pre'): LIFECYCLE,   # The Edit Bevels card closes.
    ('bevel_edit_watch.py', 'register', 'handler:redo_pre', '_undo_pre'): LIFECYCLE,
    ('bevel_edit_watch.py', 'register', 'handler:depsgraph_update_post', '_depsgraph_post'): (
        "notes identity, mode and dependency-graph updates; a guarded timer checks the card's mesh revision and view"),
    ('card_host.py', '_wake', 'timer', '_end_nudge'): UI,
    ('card_host.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,
    # v2.5.0 / v3.0.0 Animator Pack, Pattern CAD, Diagnostics & Project Folder callbacks.
    ('animator_pivot_xform.py', 'register', 'handler:load_pre', 'clear_xform_clipboard'): LIFECYCLE,
    ('animator_sliders.py', 'ANGELO_OT_anim_slider_scrub.invoke', 'draw', 'self._draw_hud'): DRAW,
    ('animator_trails_ghost.py', 'ANGELO_OT_anim_motion_trail_edit.invoke', 'draw', '_draw_trail_edit_hud'): DRAW,
    ('animator_trails_ghost.py', 'enable_live_trail_refresh', 'handler:depsgraph_update_post', '_on_depsgraph_live_trail'): MARK,
    ('diagnostics_panel_ui.py', 'register', 'handler:load_pre', '_clear_state'): LIFECYCLE,
    ('garment_pattern_editor_modal.py', 'ANGELO_OT_garment_pattern_editor.invoke', 'draw', 'draw_pattern_editor_overlay'): DRAW,
    ('garment_pattern_editor_modal.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('garment_pattern_editor_modal.py', 'start', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('project_folder_ui.py', 'register_hooks', 'handler-loop', '(bpy.app.handlers.load_post, bpy.app.handlers.save_post)'): LIFECYCLE,
    ('pose_space_rbf.py', 'ensure_rbf_runtime_handler', 'handler:depsgraph_update_post', '_on_rbf_runtime_update'): (
        "evaluates non-scripted quaternion RBF shape-key weights for authored multi-axis/multi-pose corrective entries "
        "stored on mesh.data; never touches unrelated objects or pushes Undo steps"),
    ('pose_space_rbf.py', 'ensure_rbf_runtime_handler', 'handler:frame_change_post', '_on_rbf_runtime_update'): (
        "evaluates non-scripted quaternion RBF shape-key weights on frame playback for authored multi-axis/multi-pose "
        "corrective entries stored on mesh.data; never pushes Undo steps"),
    ('pose_space_rbf.py', 'ensure_rbf_runtime_handler', 'handler:load_pre', '_on_rbf_load_pre'): LIFECYCLE,
    ('char_precision_ui.py', 'register', 'handler:load_post', '_on_rbf_load_post'): LIFECYCLE,
    ('card_scene.py', 'register', 'handler:undo_pre', 'before_history'): LIFECYCLE,
    ('card_scene.py', 'register', 'handler:redo_pre', 'before_history'): LIFECYCLE,
    ('card_scene.py', 'register', 'handler:undo_post', 'after_history'): LIFECYCLE,
    ('card_scene.py', 'register', 'handler:redo_post', 'after_history'): LIFECYCLE,
    ('face_rig_live.py', 'register', 'handler:load_pre', '_on_load'): LIFECYCLE,   # Closes the live port.
    ('face_rig_live.py', 'register', 'handler:dynamic', '_forget_refs'): LIFECYCLE,   # Undo/redo: clears its own cache.
    ('face_rig_controls.py', 'register', 'handler:save_pre', '_prune_boards'): LIFECYCLE,   # Prunes Angelo's boards.
    ('fab_host.py', 'register', 'handler:exit_pre', 'handlers.persistent(_exit_pre)'): LIFECYCLE,  # Captures Fab's current activation before teardown.
    ('uv_layout_ui.py', 'register', 'handler:exit_pre', '_exit_pre'): LIFECYCLE,   # Marks the quit: nothing put back.
    ('pixel_art_history.py', 'register', 'handler-loop', '_HANDLERS'): LIFECYCLE,   # Undo/redo/load paint bindings.
    ('card_host.py', 'Host.after', 'timer', 'run'): UI,
    ('card_host.py', '_redraw', 'timer', '_animate'): UI,
    ('card_host_area.py', 'recheck', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): UI,   # Moves the shown card to an area with room, after the draw.
    ('card_host_cover.py', '_clear_after_script', 'timer', 'clear_cover'): UI,   # A closed card's cover cleared once no script runs.
    ('chat_dock_fallback.py', '_schedule_retry', 'timer', 'ui._layout_timer'): LAYOUT,
    ('chat_drop.py', 'defer_console_drop', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('chat_hide.py', 'request_hide', 'timer', 'ui._layout_timer'): LAYOUT,
    ('chat_hide.py', 'after_move', 'timer', '_apply_presses'): LAYOUT,
    ('chat_hint.py', 'ChatHint.act', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): CLICK,
    ('chat_launcher.py', '_open', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): UI,
    ('chat_launcher.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('chat_launcher.py', 'update', 'timer', '_idle'): UI,
    ('chat_composer.py', '_wake_caret_blink', 'timer', 'callback'): UI,
    ('chat_paint.py', 'finish_dock', 'timer', 'ui._layout_timer'): LAYOUT,
    ('chat_scrollbar.py', '_fade_later', 'timer', '_fade'): UI,
    ('chat_toggle.py', 'register', 'handler:load_post', 'loaded'): LIFECYCLE,
    ('chat_toggle.py', 'loaded', 'timer', 'chat_launcher.update'): LAYOUT,
    ('chat_toggle.py', 'register', 'timer', '_watch'): LAYOUT,
    ('chat_toggle.py', 'follow', 'timer', '_dock_when_drawn'): LAYOUT,
    ('chat_view.py', 'register', 'timer', 'animate_popovers'): UI,
    ('chrome_guard.py', 'guard', 'timer', 'settle'): LAYOUT,
    ('chrome_guard.py', 'register', 'handler:load_post', '_loaded'): LIFECYCLE,
    ('chrome_guard.py', '_changed', 'timer', 'timer_once.once(_hide_space, space_key)'): LAYOUT,
    ('chrome_guard.py', '_loaded', 'timer', 'timer_once.once(guard_all)'): LAYOUT,
    ('composer_input.py', '_start_autoscroll', 'timer', 'tick'): UI,
    ('connect_hero.py', 'watch', 'timer', '_tick'): UI,
    ('conversations_popover.py', '_keep_drawing', 'timer', '_tick'): UI,
    ('crash_gpu.py', 'relaunch', 'timer', 'quit_this_one'): CLICK,
    ('crash_ui.py', '_send_automatically', 'timer', 'check'): UI,
    ('crash_ui.py', '_settle_later', 'timer', '_settle'): UI,
    ('director.py', 'request_mode', 'timer', '_timer'): LAYOUT,
    ('director.py', 'register', 'handler:load_pre', 'load_pre'): LIFECYCLE,
    ('edit_tool_hold.py', '_later', 'timer', 'function'): SELF,
    ('engine_link.py', 'register', 'handler:exit_pre', '_exit_pre'): LIFECYCLE,
    ('unreal_render_engine.py', 'register', 'handler:dynamic', '_on_load_pre'): LIFECYCLE,   # Stops the out-of-process Unreal worker before file load.
    ('engine_link_ui.py', 'register', 'timer', '_start_remembered'): PROCESS,
    ('engine_link_ui.py', '_show_request', 'timer', '_pump'): UI,
    ('engine_suggest_ui.py', '_suggest', 'timer', '_pump'): UI,
    ('engine_suggest_ui.py', 'register', 'timer', 'tick'): UI,
    ('external_ui.py', '_in_background.run', 'timer', '_redraw'): UI,
    ('flow_capture.py', 'register', 'handler:depsgraph_update_post', '_scene_updated'): MARK,
    ('headless_window_app.py', 'register', 'handler:depsgraph_update_post', '_mark_changed'): MARK,
    ('headless_window_app.py', 'register', 'handler:load_post', '_loaded'): LIFECYCLE,
    ('headless_window_reveal.py', 'bring_up', 'timer', 'timer_once.once(bring_up, session, show, tries - 1, display, give_up)'): UI,
    ('headless_window_reveal.py', '_follow', 'timer', 'check'): UI,
    ('headless_window_busy.py', 'begin', 'timer', '_show'): UI,
    ('headless_window_busy.py', 'begin', 'timer', '_await_reveal'): UI,
    ('headless_window_busy.py', 'begin', 'draw', '_frame'): FRAMES,
    ('headless_window_busy.py', '_Actions.end', 'timer', '_follow'): UI,
    ('headless_window_busy.py', '_follow', 'timer', '_await_reveal'): UI,   # A live card follows the reveal it shows.
    ('headless_window_busy.py', '_ask_platform', 'timer', '_follow'): UI,
    ('flow_host.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,
    ('flow_menu.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,
    ('flow_open.py', 'frame_when_drawn', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('flow_open.py', 'show_on_tab', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('flow_window.py', '_start_input', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): INPUT,
    ('flow_window.py', 'register', 'handler:load_post', 'bpy.app.handlers.persistent(_load_post)'): LIFECYCLE,
    ('font_watch.py', 'register', 'timer', 'check'): UI,
    ('headless_main.py', '_register', 'handler:load_pre', 'ui.document_load_pre'): CHILD,
    ('headless_main.py', '_register', 'handler:load_post', 'after_load'): CHILD,
    ('headless_main.py', '_register', 'handler:depsgraph_update_post', 'track_scene_changes'): CHILD,
    ('helpers_save_continue.py', '_schedule_report', 'timer', '_report_timer'): (
        "invokes angelo.save_version_publish in its window so the status bar shows Save Version's already-published "
        "outcome; reads and writes no scene data"),
    ('helpers_save_continue.py', 'register', 'handler-loop', 'HANDLERS'): LIFECYCLE,   # save_post/save_post_fail/load_post for Save Version.
    ('intro.py', 'schedule_first_launch', 'timer', 'open_when_ready'): UI,
    ('intro.py', 'ANGELO_OT_intro.invoke', 'timer', '_tick'): UI,
    ('job_ui.py', 'register', 'handler:exit_pre', '_exit_pre'): LIFECYCLE,   # A job's staging, before quit.blend.
    ('job_ui.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,
    ('job_ui.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('job_ui.py', 'register', 'handler:undo_post', '_undo_post'): LIFECYCLE,
    ('job_ui.py', 'register', 'handler:redo_post', '_undo_post'): LIFECYCLE,
    ('foliage_ui.py', 'register', 'handler:load_pre', '_clear_foliage_selection'): LIFECYCLE,
    ('foliage_ui.py', 'register', 'handler:undo_post', '_clear_foliage_selection'): LIFECYCLE,
    ('foliage_ui.py', 'register', 'handler:redo_post', '_clear_foliage_selection'): LIFECYCLE,
    ('layout_after.py', 'run_after', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('learn_ui.py', 'LearnCard.act', 'timer', 'step'): CLICK,
    ('library_actions.py', '_watch_progress', 'timer', 'tick'): UI,
    ('library_overlay.py', '_ensure_input', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): INPUT,
    ('library_overlay.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('live_view.py', 'register', 'handler:exit_pre', '_exit_pre'): LIFECYCLE,
    ('live_view_draw.py', 'held', 'timer', 'redraw'): UI,
    ('look_notify.py', 'watch', 'timer', '_timer'): UI,
    ('look_owned.py', 'install', 'handler:load_post', 'new_run'): LIFECYCLE,   # Renews Camera Look's RUN token only.
    ('marble_host.py', 'poll', 'timer', '_tick'): UI,
    ('markup_edit_host.py', '_encode_then', 'timer', 'finish'): PROCESS,   # Encodes a picture; writes the chat's own.
    ('markup_edit_host.py', '_start', 'timer', 'follow'): PROCESS,   # Follows a Media Studio job's record.
    ('markup_send.py', 'send', 'timer', 'deliver'): CLICK,   # The person's Send, once its picture is encoded.
    ('markup_overlay.py', 'open_reference', 'timer', '_load'): UI,   # Reads the picture into the viewer's texture.
    ('markup_overlay.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,   # Closes the viewer.
    ('markup_overlay.py', 'ANGELO_OT_markup_viewer.invoke', 'draw', '_draw'): DRAW,
    ('lasso_target_select.py', 'ANGELO_OT_lasso_target_select.invoke', 'draw', '_draw'): DRAW,
    ('lasso_target_select.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('media_shelf.py', 'show_studio_tab', 'timer', 'choose'): UI,
    ('media_shelf.py', '_redraw_later', 'timer', 'run'): UI,
    ('media_shelf.py', '_defer', 'timer', 'run'): UI,
    ('media_shelf.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('media_shelf_cover.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('media_shelf_cover.py', 'start', 'timer', '_tick'): UI,
    ('merge_framing.py', 'after_merge', 'timer', 'attempt'): IDLE,
    ('merge_framing.py', 'after_merge.attempt', 'timer', 'lambda: _settled(lead_id, held())'): IDLE,
    ('photo_drop.py', 'Drop.attach', 'timer', 'step'): CLICK,
    ('decal_ui.py', 'register', 'handler:undo_pre', '_history_changed'): LIFECYCLE,   # A running decal bake stops.
    ('decal_ui.py', 'register', 'handler:redo_pre', '_history_changed'): LIFECYCLE,
    ('decal_ui.py', '_start_placing', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): CLICK,
    # The Decals card's Add Pictures (a click) and the card shown again after the file browser's Accept (a click); each
    # step is also edit_tool_hold.guarded inside, so it waits out the person's own operation.
    ('decal_picture_ops.py', 'Pictures.add', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(s'): CLICK,
    ('decal_picture_ops.py', 'open_card', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): CLICK,
    ('decal_props.py', '_schedule', 'timer', '_run'): ("re-fits only Angelo's decal meshes (never the person's objects, never a linked one) "
                                                     "to the decal or host the person is moving or editing, so a decal follows a G drag "
                                                     "live; writes geometry only and pushes no Undo step"),
    ('decal_props.py', 'register', 'handler:depsgraph_update_post', '_flag'): ("a depsgraph handler that only marks decals and "
                                                                              "hosts to re-fit: reads the update list and the "
                                                                              "decal settings, never edit data"),
    ('decal_props.py', 'register', 'handler:load_post', '_loaded'): LIFECYCLE,
    ('decal_props.py', 'register', 'handler:undo_post', '_undone'): LIFECYCLE,
    ('decal_props.py', 'register', 'handler:redo_post', '_undone'): LIFECYCLE,
    ('photo_drop_jobs.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,
    ('prefs_reload.py', 'install', 'handler:exit_pre', 'bpy.app.handlers.persistent(_exit_pre)'): LIFECYCLE,
    ('preview_preparing.py', '_arm', 'timer', '_redraw_due'): UI,
    ('preview_preparing.py', 'register', 'handler:load_pre', 'bpy.app.handlers.persistent(_load_pre)'): LIFECYCLE,
    ('providers_page_personal.py', 'ANGELO_OT_personal_endpoint_test.execute', 'timer', '_follow'): UI,
    ('providers_page_host.py', 'register', 'handler:load_pre', '_load_pre'): LIFECYCLE,
    ('providers_page_jump.py', 'follow', 'timer', 'pan'): UI,
    ('providers_page_host.py', '_SheetHost.after', 'timer', 'lambda: function() if _sheet is card else None'): UI,
    ('providers_page_host.py', 'open_sheet', 'timer', '_watch_sheet'): UI,
    ('providers_page_host.py', 'draw_panel', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): INPUT,
    ('providers_page_host.py', '_draw_themed', 'timer', '_animate'): UI,
    ('providers_page_host.py', '_draw_themed', 'timer', '_animate'): UI,
    ('pycache_retention.py', 'schedule', 'timer', 'start'): PROCESS,
    ('rail_redraw.py', 'tick', 'timer', '_recheck'): UI,
    ('refused_saves.py', 'register', 'timer', '_tell'): UI,
    ('render_child.py', 'main', 'handler:render_post', 'report_memory'): CHILD,
    ('render_child.py', 'main', 'handler:render_post', 'report_kernels'): CHILD,
    ('render_child.py', 'main', 'handler:render_stats', 'report_progress'): CHILD,
    ('render_child.py', 'main', 'handler:render_pre', 'lambda *_args: say(progress=0.0)'): CHILD,
    ('render_region.py', '_render_ended', 'timer', 'show'): UI,
    ('render_region.py', 'ANGELO_OT_render_region.execute', 'timer', 'lambda: _draw_when_shown(held)'): UI,
    ('render_region_pills.py', '_ensure_input', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): INPUT,
    ('render_region_pills.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('script_confinement_startup.py', 'register_app_folders', 'handler-loop', '(handlers.load_post, handlers.save_post)'): LIFECYCLE,
    ('script_confinement_startup.py', 'refresh_active_roots', 'timer', '_settle_active_roots'): (
        "republishes confined-script write roots once an agent modal ends: reads RNA file-path strings and "
        "Preferences only; never edits or reads mesh/edit data"),
    ('write_roots_hooks.py', 'register', 'timer', '_deferred_init'): (
        "finishes write-roots Preferences and document path scan once Blender leaves RestrictBlend: reads RNA "
        "file-path strings only; never edits or reads mesh/edit data"),
    ('session_rail_input.py', 'register', 'handler:load_post', '_document_loaded'): LIFECYCLE,
    ('session_rail_input.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('session_rail_input.py', 'register', 'handler:depsgraph_update_post', '_depsgraph_changed'): MARK,
    ('session_rail_input.py', 'register', 'timer', '_watch'): UI,
    ('settings_import_ui.py', '_later', 'timer', 'timer_once.once(function)'): CLICK,
    ('settings_import_ui.py', '_on_notice', 'timer', '_ask_undo'): CLICK,
    ('settings_import_ui.py', 'after_setup', 'timer', 'timer_once.once(after_setup, source, keymap_choices, welcome)'): CLICK,
    ('settings_import_ui.py', 'ANGELO_OT_import_blender_settings.execute', 'timer', '_ask_import'): CLICK,
    ('settings_import_ui.py', 'ANGELO_OT_undo_settings_import.execute', 'timer', '_ask_undo'): CLICK,
    ('settings_import_ui.py', '_ask_import.confirmed', 'timer', 'timer_once.once(_show_queued)'): CLICK,
    ('settings_import_ui.py', '_ask_undo.confirmed', 'timer', 'timer_once.once(_show_queued)'): CLICK,
    ('splash_setup.py', 'after_close', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): CLICK,
    ('splash_setup.py', '_redirect', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): CLICK,
    ('splash_setup.py', 'register', 'handler:save_post', '_remember_scene_chat'): LIFECYCLE,
    ('strict_protection.py', '_tell', 'timer', "lambda: studio_library_ops.report('WARNING', message)"): UI,
    ('studio.py', 'defer_drop', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('studio_assets_host.py', 'register', 'handler:load_factory_preferences_post', 'preferences_read'): LIFECYCLE,
    ('studio_tab_build.py', 'run', 'timer', 'step'): LAYOUT,
    ('studio_toggle.py', '_select_tab_when_shown', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('studio_views.py', '_watch', 'handler:load_pre', '_forget'): LIFECYCLE,
    ('studio_workspaces.py', 'ensure', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('studio_workspaces.py', 'add_tab', 'timer', 'step'): LAYOUT,
    ('studio_workspaces.py', 'register', 'handler:load_post', '_loaded'): LIFECYCLE,
    ('studio_workspaces.py', 'register', 'timer', '_first_check'): LAYOUT,
    ('studio_workspaces.py', 'ensure.wait_then_build.retry', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('thread_start.py', 'daemon_or_later', 'timer', 'function'): PROCESS,
    ('top_bar_anchor.py', '_settle_anchor_later', 'timer', 'redraw'): UI,
    ('ui.py', 'request_chat_dock', 'timer', '_layout_timer'): LAYOUT,
    ('ui.py', 'register', 'handler:load_pre', 'document_load_pre'): LIFECYCLE,
    ('ui.py', 'register', 'handler:load_post', 'document_load_post'): LIFECYCLE,
    ('ui.py', 'register', 'handler:save_post', 'document_save_post'): LIFECYCLE,
    ('ui.py', 'register', 'handler:undo_post', 'workspace_undo_post'): LIFECYCLE,
    ('ui.py', 'register', 'handler:redo_post', 'workspace_redo_post'): LIFECYCLE,
    ('ui.py', 'register', 'handler:depsgraph_update_post', 'track_scene_changes'): MARK,
    ('ui.py', 'register', 'timer', 'pump'): PUMP,
    ('ui.py', 'ANGELO_OT_return_dock.execute.close_source', 'timer', 'closing'): LAYOUT,
    ('update_restart_save.py', 'cancel_own_browsers', 'timer', 'close_left'): (
        "closes a File Browser of the restart's Save As left without its operator after the add-on's unregister: "
        "its window or area only; reads no scene data"),
    ('update_restart_phase.py', 'Phase.timer', 'timer', 'function'): (
        "registers the restart phase's one timer, the Save As watch's _watch_save or the settle's settled: " + PROCESS),
    ('update_restart_handoff.py', 'launch', 'timer', 'restart._poll_installer'): PROCESS,
    ('update_ui.py', 'register', 'timer', 'tick'): UI,
    ('update_ui.py', 'register', 'timer', '_ready_tick'): UI,
    ('model_catalog_sync.py', 'register', 'timer', 'tick'): UI,
    ('uv_checker_card.py', 'UVCheckerCard.opened', 'handler:depsgraph_update_post', '_mark_stale'): MARK,
    ('uv_inspect.py', 'ANGELO_OT_uv_inspect.execute', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): CLICK,   # Opens UV Editing after the person's click: a workspace, no data.
    ('video_encode_child.py', 'encode', 'handler:frame_change_pre', 'check_parent'): CHILD,
    ('view_warm.py', 'soon', 'timer', 'run'): IDLE,
    ('view_warm.py', '_spread', 'timer', 'spread'): IDLE,
    ('web_preview.py', 'register', 'handler:exit_pre', '_exit_pre'): LIFECYCLE,
    ('web_preview.py', '_open', 'helper:scene_changes.watch', '_on_depsgraph'): MARK,
    ('web_preview.py', '_open', 'helper:scene_changes.on_edit', '_on_edit'): EDIT_MARK,
    ('web_world_key.py', '_watch', 'handler:depsgraph_update_post', 'handler'): MARK,
    ('welcome_slides.py', 'open_feature', 'timer', 'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(p'): LAYOUT,
    ('welcome_slides.py', '_open_chat', 'timer', 'step'): LAYOUT,
    ('welcome_slides.py', '_open_assets', 'timer', 'step'): LAYOUT,
    ('ai_render_card.py', 'AiRenderCard._render', 'helper:host.after', 'lambda: _poll(self, host)'): CARD,
    ('asset_browser_entry.py', 'register', 'draw', '_draw'): DRAW,
    ('asset_shelf_add.py', 'register', 'draw', '_draw'): DRAW,
    ('bake_maps_card.py', 'BakeMapsCard._bake', 'helper:host.after', 'lambda: _poll(self, host)'): CARD,
    ('bake_maps_card_unwrap.py', 'unwrap', 'helper:host.after', 'lambda: _watch(card, host)'):
        "redraws the Bake Maps card while its UV Layout job runs, then puts the selection back; no mesh data",
    ('card_host.py', 'ANGELO_OT_card_host.invoke', 'draw', '_draw'): DRAW,
    ('card_host_area.py', 'move', 'draw', 'card_host._draw'): DRAW,   # The same card drawn over the area it moved to.
    ('chat_launcher.py', '_subscribe', 'msgbus', '_update_safely'): LAYOUT,
    ('chat_launcher.py', 'register', 'draw', '_pre_view'): DRAW,
    ('chat_launcher.py', 'register', 'draw', '_draw'): DRAW,
    ('chat_paint.py', 'finish_dock', 'draw', '_record'): DRAW,
    ('chat_toggle.py', 'subscribe', 'msgbus', '_follow_safely'): LAYOUT,
    ('chat_view.py', 'register', 'draw', 'draw'): DRAW,
    ('chrome_guard.py', 'guard_all', 'msgbus', '_shown'): LAYOUT,
    ('chrome_guard.py', 'register', 'msgbus', '_shown'): LAYOUT,
    ('chrome_guard.py', 'guard', 'msgbus', '_changed'): LAYOUT,
    ('connect_hero.py', '_show', 'draw', '_draw'): DRAW,
    ('crash_card.py', 'CrashCard._poll', 'helper:host.after', 'check'): CARD,
    ('edit_tool_hold.py', 'deferred', 'helper:_later', 'retry'): SELF,
    ('engine_link.py', '_listen', 'handler-loop', '_HANDLERS'): MARK,
    ('engine_link_follow.py', 'listen', 'helper:scene_changes.watch', '_on_depsgraph'): MARK,
    ('engine_link_follow.py', 'listen', 'helper:scene_changes.on_edit', '_on_edit'): EDIT_MARK,
    ('endpoint_sheet.py', 'EndpointSheet._follow', 'helper:host.after', 'lambda: self._follow(host)'): CARD,
    ('personal_endpoint_sheet.py', 'PersonalEndpointSheet._follow', 'helper:host.after',
     'lambda: self._follow(host)'): CARD,
    ('personal_endpoint_sheet.py', 'PersonalEndpointSheet._wait_for_models', 'helper:host.after',
     'lambda: self._wait_for_models(host)'): CARD,
    ('engine_export_card.py', 'EngineExportCard.act', 'helper:host.after', 'copied_ends'): CARD,
    ('engine_status.py', 'EngineStatusCard.opened', 'helper:host.after', 'lambda: _poll(self, host)'): CARD,
    ('engine_suggest_ui.py', 'SuggestionCard.opened', 'helper:host.after', "lambda: host.close('stale')"): CARD,
    ('flow_menu.py', 'ANGELO_OT_flow_menu.invoke', 'draw', '_draw'): DRAW,
    ('flow_window.py', 'prepare_area', 'draw', '_draw'): DRAW,
    ('flow_window.py', 'register', 'draw', '_draw'): DRAW,
    ('intro.py', 'ANGELO_OT_intro.invoke', 'draw', '_draw'): DRAW,
    ('bake_check_host.py', '_count_renders', 'handler:render_init', '_count_render'): RENDER_MARK,
    ('job_bake_maps.py', 'TextureSetRunner._start', 'handler-loop', 'self.handlers'): BAKE_END,
    ('layout_hold.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('library_overlay.py', 'register', 'draw', '_draw'): DRAW,
    ('media_shelf.py', '_sample', 'helper:_defer', 'lambda: _offer(pointer)'): UI,
    ('media_shelf.py', '_sample', 'helper:_defer', '_write'): UI,
    ('media_shelf.py', '_expand_on_tab', 'helper:_defer', "lambda: _apply(pointer, 'expanded')"): UI,
    ('media_shelf.py', '_sample', 'helper:_defer', 'lambda: _apply(pointer, wanted)'): UI,
    ('media_shelf.py', 'register', 'draw', '_sample'): DRAW,
    ('photo_drop_jobs.py', '_ensure_draw', 'draw', '_draw'): DRAW,
    ('preview_preparing.py', 'register', 'draw', '_draw'): DRAW,
    ('providers_page_host.py', 'ensure_handler', 'draw', '_draw'): DRAW,
    ('shape_cut_tool.py', 'ANGELO_OT_shape_cut.invoke', 'draw', 'self._draw'): DRAW,
    ('light_place_tool.py', 'ANGELO_OT_light_place.invoke', 'draw', 'self._draw'): DRAW,
    ('decal_tool.py', 'ANGELO_OT_decal_place.invoke', 'draw', 'self._draw'): ("the hand tool's preview: draws the decal "
                                                                            "under the pointer from the tool's own hit "
                                                                            "and texture; reads no object data"),
    ('scatter_paint_ui.py', 'ANGELO_OT_scatter_paint.invoke', 'draw', 'self._draw'): (
        "draws the foliage brush circle and HUD in its 3D view from the tool's settings and its system's layer "
        "names; edits nothing"),
    ('foliage_brush.py', 'ANGELO_OT_foliage_brush.invoke', 'draw', 'foliage_brush_draw.draw_view_3d'): (
        "draws the Foliage Studio 3D terrain ring, single-stamp preview and selected instance markers in its 3D view; "
        "edits nothing"),
    ('foliage_brush.py', 'ANGELO_OT_foliage_brush.invoke', 'draw', 'foliage_brush_draw.draw_pixel_2d'): (
        "draws the Foliage Studio lasso outline, fallback ring and cursor HUD in its 3D view; edits nothing"),
    ('scatter_paint_ui.py', 'start', 'timer',
     'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('anime_ui.py', '_open_hair_card', 'timer',
     'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('hair_sculpt_tool.py', 'ANGELO_OT_stylized_hair_draw.invoke', 'draw', 'draw_mod.draw_3d'): (
        "draws the stylized hair guide stroke and weld snap preview in its 3D view from the tool's own stroke state; "
        "edits nothing"),
    ('hair_sculpt_tool.py', 'ANGELO_OT_stylized_hair_draw.invoke', 'draw', 'draw_mod.draw_hud'): (
        "draws the stylized hair tool's HUD text in its 3D view from the tool's own settings; edits nothing"),
    ('hair_texture_tool.py', 'ANGELO_OT_hair_texture_draw.invoke', 'draw', '_overlay'): DRAW,
    ('garment_draw_panel.py', 'ANGELO_OT_garment_draw_panel.invoke', 'draw', '_draw_panel_3d'): (
        "draws the garment panel corner points and outline preview in its 3D view from the tool's own state; edits nothing"),
    ('garment_draw_panel.py', 'ANGELO_OT_garment_draw_panel.invoke', 'draw', 'draw_panel_hud'): (
        "draws the garment panel draw tool's HUD text in its 3D view from the tool's own state; edits nothing"),
    ('garment_fold_draw.py', 'ANGELO_OT_garment_sketch_folds.invoke', 'draw', '_draw_fold_strokes_3d'): (
        "draws Peak (cyan) and Valley (yellow) fold sketch strokes in its 3D view from the tool's own state; edits nothing"),
    ('garment_fold_draw.py', 'ANGELO_OT_garment_sketch_folds.invoke', 'draw', 'draw_fold_hud'): (
        "draws the stylized fold sketch tool's HUD text in its 3D view from the tool's own state; edits nothing"),
    ('garment_pattern_tools.py', 'install_diagnosis_overlay', 'draw', '_draw_diagnosis_3d'): (
        "draws 3D cloth penetration markers and seam correspondence lines from cached diagnosis results; edits no scene data"),
    ('garment_pattern_tools.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('garment_flat_retopo_maps.py', 'install_retopo_overlay', 'draw', '_draw_retopo_overlay_3d'): (
        "draws 2D flat retopo seam status, corner anchors, and 2D-to-3D selection link markers; edits no scene data"),
    ('garment_flat_retopo_maps.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('garment_live_drape.py', 'ANGELO_OT_garment_live_drape.invoke', 'draw', '_draw_drape_pins_3d'): (
        "draws gold dressmaker pin markers for the active live drape session in its 3D view; edits nothing"),
    ('garment_live_drape.py', 'ANGELO_OT_garment_live_drape.invoke', 'draw', '_draw_drape_hud'): (
        "draws the live cloth drape modal HUD text in its 3D view from the tool's own state; edits nothing"),
    ('tactile_hand_feel_modal.py', 'ANGELO_OT_tactile_hand_feel.invoke', 'draw', '_draw_hand_feel_3d'): (
        "draws the tactile palm sensor ring for the active hand-feel session in its 3D view; edits nothing"),
    ('tactile_hand_feel_modal.py', 'ANGELO_OT_tactile_hand_feel.invoke', 'draw', '_draw_hand_feel_hud'): (
        "draws the tactile hand-feel modal HUD text in its 3D view from the tool's own state; edits nothing"),
    ('tactile_hand_feel.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('puppet_pose_modal.py', 'ANGELO_OT_puppet_pose_modal.invoke', 'draw', '_draw_puppet_3d'): (
        "draws the puppet pose world root ring and colored role handles in its 3D view; edits nothing"),
    ('puppet_pose_modal.py', 'ANGELO_OT_puppet_pose_modal.invoke', 'draw', '_draw_puppet_hud'): (
        "draws the puppet pose modal HUD text in its 3D view from the tool's own state; edits nothing"),
    ('puppet_pose_modal.py', 'ANGELO_OT_pose_tween_slider.invoke', 'draw', '_draw_tween_hud'): (
        "draws the viewport pose tweener HUD text in its 3D view from the tool's own state; edits nothing"),
    ('retopo_surface_draw.py', 'ANGELO_OT_retopo_surface_draw.invoke', 'draw', '_draw_retopo_3d'): (
        "draws the manual retopology dots and quad preview in its 3D view from the tool's own BMesh; edits nothing"),
    ('retopo_surface_draw.py', 'ANGELO_OT_retopo_surface_draw.invoke', 'draw', 'draw_retopo_hud'): (
        "draws the manual retopology HUD text in its 3D view from the tool's own state; edits nothing"),
    ('ref_board_overlay.py', 'set_overlay_report', 'draw', '_draw_ref_audit_3d'): (
        "draws 3D IN/OUT silhouette gap markers from cached audit results; reads or writes no scene data"),
    ('ref_board_overlay.py', 'set_overlay_report', 'draw', 'draw_ref_audit_hud'): (
        "draws 5-View Reference Audit summary HUD from cached audit results; reads or writes no scene data"),
    ('char_conform_pin_modal.py', 'ANGELO_OT_char_conform_pin_modal.invoke', 'draw', '_draw_pin_3d'): (
        "draws 3D landmark correspondence pins and guide lines between base and target meshes; edits nothing"),
    ('char_conform_pin_modal.py', 'ANGELO_OT_char_conform_pin_modal.invoke', 'draw', '_draw_pin_hud'): (
        "draws the Character Conform landmark pinning HUD pill in its 3D view; edits nothing"),
    ('char_conform_overlay.py', 'set_conform_overlay', 'draw', '_draw_conform_hotspots_3d'): (
        "draws 3D error hotspot markers from cached Character Conform diagnostics; reads or writes no scene data"),
    ('char_conform_overlay.py', 'set_conform_overlay', 'draw', '_draw_conform_hud'): (
        "draws the Character Conform error heatmap legend HUD pill in its 3D view; reads or writes no scene data"),
    ('char_conform_overlay.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('rig_transfer_joints_modal.py', 'ANGELO_OT_rig_transfer_joints_modal.invoke', 'draw', '_draw_joints_3d'): (
        "draws 3D draggable joint pivot handles and bone skeleton links for Rig & Skinning Transfer; edits nothing"),
    ('rig_transfer_joints_modal.py', 'ANGELO_OT_rig_transfer_joints_modal.invoke', 'draw', '_draw_joints_hud'): (
        "draws the Rig & Skinning Transfer joint adjustment HUD pill and 2D labels in its 3D view; edits nothing"),
    ('conversations_ui.py', '_write_owed', 'timer', '_retry'): (
        "retries writing a pending chat display name to disk while another instance holds the file; edits no scene data"),
    ('garment_flat_retopo_maps.py', 'toggle_live_3d_mirror_sync', 'handler:depsgraph_update_post', '_on_depsgraph_update_post'): (
        "user-toggled live 2D-to-3D garment mirror sync; guarded by active/busy flags and runs only when explicitly enabled"),
    ('learn_viewport_guide.py', '_set_handlers', 'draw', '_draw_2d'): (
        "draws the 3D Viewport Trace Guide step HUD pill in its 3D view; edits nothing"),
    ('learn_viewport_guide.py', '_set_handlers', 'draw', '_draw_3d'): (
        "draws 3D trace guide reference lines in its 3D view; edits nothing"),
    ('pose_space_rbf.py', 'ensure_rbf_runtime_handler', 'handler:frame_change_pre', '_on_rbf_runtime_update'): (
        "evaluates non-scripted pose-space RBF corrective shape-key weights on frame changes; guarded against re-entry"),
    ('ref_board_overlay.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('animator_trails_ghost.py', 'install_ghost_overlay', 'draw', '_draw_overlay_3d'): (
        "draws 3D onion-skin mesh ghost lines/faces/points and motion-trail curves/knots/handles from cached snapshots; edits no scene data"),
    ('animator_trails_ghost.py', 'install_ghost_overlay', 'draw', '_draw_overlay_2d'): (
        "draws projected 2D frame and m/s velocity micro-badges from cached trail/ghost snapshots; edits no scene data"),
    ('animator_trails_ghost.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('hair_sculpt_tool.py', 'start', 'timer',
     'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    # A worker merge's own import (worker_merge_allocations.MergeAllocations.importing): its blend_import handlers
    # count nesting and read Main's ID inventory before and after the loader, inside that one call; they write no
    # data and run only while the merge's import runs.
    ('worker_merge_allocations.py', 'MergeAllocations.importing', 'handler:blend_import_pre', 'enter'): (
        "counts the merge's own import nesting; reads and writes no data"),
    ('worker_merge_allocations.py', 'MergeAllocations.importing', 'handler:blend_import_pre', 'snapshot'): (
        "reads Main's ID inventory before the merge's own import allocates; writes no data"),
    ('worker_merge_allocations.py', 'MergeAllocations.importing', 'handler:blend_import_post', 'capture'): (
        "reads which IDs the merge's own import allocated; writes no data"),
    # The wheel's own session (one per window): draws only in the region that opened it, and its timer watches that
    # region and closes the wheel when it goes; neither reads or writes scene data.
    ('helper_wheel.py', 'ANGELO_OT_helper_wheel.invoke', 'draw', 'session.draw'): DRAW,
    ('helper_wheel.py', 'ANGELO_OT_helper_wheel.invoke', 'timer', 'session.timer'): UI,
    # Closes every open wheel before a file loads (its regions go with the old file); changes no data.
    ('helper_wheel.py', 'register', 'handler:load_pre', '_close_all'): LIFECYCLE,
    ('providers_sheet.py', 'ConnectionSheet._check', 'helper:host.after', "lambda: host.close('done')"): CARD,
    ('providers_sheet.py', 'ConnectionSheet._check', 'helper:host.after', 'lambda: self._check(host)'): CARD,
    ('references.py', '_redraw_when_set', 'timer', 'poll'): UI,
    ('render_drivers.py', 'watch', 'msgbus', '_preference_changed'): PROCESS,
    ('render_region.py', 'register', 'handler-loop', '(bpy.app.handlers.render_complete, bpy.app.handlers.render_cancel)'): UI,
    ('render_region_draw.py', 'ANGELO_OT_render_region_draw.invoke', 'draw', '_draw'): DRAW,
    ('rig_auto_markers.py', 'ANGELO_OT_auto_rig_markers.invoke', 'draw', '_draw'): DRAW,
    ('rig_auto_markers.py', 'register', 'handler:load_pre', '_forget'): LIFECYCLE,
    ('render_region_pills.py', 'register', 'draw', '_draw'): DRAW,
    ('session_rail_input.py', 'register', 'draw', 'rail_redraw.pre_view'): DRAW,
    ('session_rail_input.py', 'register', 'draw', 'live_view_draw.draw'): DRAW,
    ('session_rail_input.py', 'register', 'draw', 'session_rail_draw.draw'): DRAW,
    ('settings_import_ui.py', '_ask_import', 'helper:_later', 'confirmed'): CLICK,
    ('settings_import_ui.py', '_ask_undo', 'helper:_later', 'confirmed'): CLICK,
    ('setup_card.py', 'SetupCard.act', 'helper:host.after', 'lambda: self._settle(host)'): CARD,
    ('shelf_empty.py', 'register', 'draw', '_draw'): DRAW,
    ('shelf_empty.py', 'register', 'handler:load_post', '_load_post'): LIFECYCLE,
    ('sky_preview.py', 'register', 'handler:load_post', 'reloaded'): LIFECYCLE,   # Only registers the guarded settle.
    ('sky_preview.py', 'register', 'handler:blend_import_post', 'reloaded'): LIFECYCLE,
    # Gives a camera back the clip end no scene's sky needs, before the file is written: a save is the person's act.
    ('sky_preview.py', 'register', 'handler:save_pre', 'saving'): LIFECYCLE,
    ('sky_preview.py', 'register', 'handler:redo_post', 'reloaded'): LIFECYCLE,
    ('sky_preview.py', 'register', 'handler:undo_post', 'reloaded'): LIFECYCLE,
    ('skeleton_report_card.py', 'SkeletonReportCard.act', 'helper:host.after', 'copied_ends'): CARD,
    ('stage_guard.py', '_watch', 'handler-loop', '((handlers.depsgraph_update_pre, _before), (handlers.frame_change_pre, _before),'): STAGE,
    ('studio.py', 'register', 'draw', 'draw'): DRAW,
    ('update_card.py', 'NoticeCard.opened', 'helper:host.after', "lambda: host.close('expired')"): CARD,
    ('update_restart_phase.py', 'add_handler', 'handler:dynamic', 'function'): (
        "registers the restart phase's handlers: the Save As watch's load handler (" + LIFECYCLE + ") and "
        "the settle's edit listeners, which only note the event's kind"),
    ('scene_changes.py', 'watch', 'handler-loop', '_lists()'): "registers its callers' functions, each reviewed "
                                                              "where it calls watch (helper:scene_changes.watch)",
    ('worker_consent_lead.py', '_spawn', 'helper:thread_start.daemon_or_later', "'angelo-worker-consent'"): PROCESS,
    ('worker_ending.py', '_stop_relaunch', 'helper:thread_start.daemon_or_later', "'AngeloWorkerLaunchStop'"): PROCESS,
    ('worker_queue.py', 'release', 'helper:thread_start.daemon_or_later', "'AngeloWorkerLaunchStop'"): PROCESS,
    ('worker_sessions.py', 'cancel_starts', 'helper:thread_start.daemon_or_later', "'AngeloWorkerLaunchStop'"): PROCESS,
    ('studio.py', 'register', 'timer', 'pump'): SPLIT,
    ('library_host.py', '_wake', 'timer', '_tick'): SPLIT,
    ('rail_pictures.py', 'ensure_timer', 'timer', '_tick'): SPLIT,
    ('detail_frame_life.py', 'register', 'helper:scene_changes.watch', 'on_update'):
        "checks the hold before frame reconciliation; while held it keeps only update IDs and flags for a guarded retry",
    ('detail_frame_life.py', 'register', 'handler:dynamic', 'handler'): LIFECYCLE,
    ('document_identity.py', 'register', 'handler:dynamic', 'callback'): LIFECYCLE,
    ('job_ui.py', '_keep_ticking', 'timer', '_tick'): SPLIT,
    ('job_ui.py', '_changed', 'timer', '_tick'): SPLIT,
    ('parallel_sessions.py', '_file_handlers', 'handler:dynamic', 'data_changed'): MARK,
    ('registration_attempt.py', '_finish', 'handler:dynamic', 'function'): (
        "synchronous rollback of a failed register(): puts back only handlers already in bpy.app.handlers before the "
        "attempt (each Angelo handler reviewed at its own registration site); registers no new handler"),
    ('restore_load_handlers.py', 'resume', 'handler:dynamic', 'callback'): LIFECYCLE,
    ('script_watch.py', 'HistoryWatch.start', 'handler:dynamic', 'self._seen'): MARK,
    ('studio_assets_landing.py', 'add_landing_handlers', 'handler:dynamic', 'handler'): LIFECYCLE,
    ('studio_tab_build.py', 'register', 'handler:dynamic', 'handler'): LIFECYCLE,
    ('timer_jobs.py', 'register', 'handler:dynamic', 'handler'): LIFECYCLE,
    ('native_programs.py', 'register', 'handler:dynamic', 'callback'): LIFECYCLE,
    # Pixel Art (2.2.0). Its hover outline, in the 3D view and the Image Editor: the points the hover operator stored
    # and the active tool's settings; never object or edit data.
    ('pixel_art_cursor.py', 'register', 'draw', '_draw'): ("draws the Pixel Pencil's hover outline from the points its "
                                                           "hover operator stored; reads only the active tool's "
                                                           "settings"),
    ('pixel_art_paint.py', 'register', 'handler:depsgraph_update_post', '_forget'): (
        "empties the Pixel Pencil's own cache of surfaces when an update says geometry or a transform changed; reads "
        "only the update list, edits nothing"),
    ('pixel_art_paint.py', 'register', 'handler:frame_change_post', '_forget'): (
        "empties the Pixel Pencil's own cache of surfaces for the view whose frame changed when its update says "
        "geometry or a transform changed; reads only the update list, edits nothing"),
    ('pixel_art_paint.py', 'register', 'handler:load_post', '_forget_all'): LIFECYCLE,
    ('pixel_art_paint.py', 'register', 'handler:undo_post', '_forget_all'): LIFECYCLE,
    ('conversations_ui.py', '_write_owed', 'timer', '_retry'): PROCESS,
    ('learn_viewport_guide.py', '_set_handlers', 'draw', '_draw_2d'): DRAW,
    ('learn_viewport_guide.py', '_set_handlers', 'draw', '_draw_3d'): (
        "draws Angelo's Coach 3D viewport guide overlay and an optional highlight object's bounding box; never edits "
        "scene or edit-mode data"),
    ('learn_viewport_guide.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    # Stylized Hair Live Curve↔Mesh sync (2.4.0): flag-only depsgraph marker queues an edit_tool_hold.guarded timer.
    ('hair_sculpt_live.py', 'register', 'handler:depsgraph_update_post', '_mark_live_dirty'): (
        "marks live hair walls dirty when their source guide curves change and schedules an edit_tool_hold.guarded "
        "rebuild timer; never edits scene data inside the depsgraph handler"),
    ('hair_sculpt_live.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('hair_profile_editor.py', 'ANGELO_OT_stylized_hair_profile_editor.invoke', 'draw', '_draw_editor_overlay'): (
        "draws the 2D hair profile canvas overlay from the operator's own 2D stage points; reads no scene data"),
    ('hair_profile_editor.py', 'start', 'timer',
     'live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(w'): CLICK,
    ('hair_sculpt_inspect.py', 'set_inspect_mode', 'draw', '_draw_inspect_3d'): (
        "draws cached hair topology, normal-comb, and layer lines computed on operator run; reads no scene data during draw"),
    ('hair_sculpt_inspect.py', 'set_inspect_mode', 'draw', '_draw_inspect_hud'): (
        "draws cached hair inspection HUD metrics from module state; reads no scene data during draw"),
    ('hair_sculpt_inspect.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('rig_transfer_joints_modal.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('motion_combo_ops.py', 'ANGELO_OT_motion_combo_drag_strip.invoke', 'draw', '_draw_drag_strip_hud'): (
        "draws the Pose Connector timeline drag HUD from the operator's own drag state; reads no scene data"),
    ('motion_combo_ops.py', 'result_action', 'helper:host.after', 'tick'): CLICK,
    ('motion_combo_preview.py', 'install_ghost_path_overlay', 'draw', '_draw_ghost_path_3d'): (
        "draws cached 3D ghost pose skeletons and character root path geometry from module state; reads no scene data during draw"),
    ('motion_combo_preview.py', 'register', 'handler:load_pre', '_on_load_pre'): LIFECYCLE,
    ('places_card.py', 'register', 'handler:load_post', '_on_load_post'): LIFECYCLE,
}


# Every Angelo operator's modal(): guarded (it asks the gate before any work) or reviewed (break-it review 3).
CANVAS = ("acts only on the person's own presses over its canvas, card or overlay; timers and window events pas"
          's on (input_policy.overlay_passes or its own type check), so nothing runs on a TIMER tick')
REVIEWED_MODALS = {
    ('pbr_brush_tool.py', 'ANGELO_OT_pbr_brush_paint'): "paints only on the person's press and drag, timers pass through",
    ('markup_overlay.py', 'ANGELO_OT_markup_viewer'): CANVAS,
    ('lasso_target_select.py', 'ANGELO_OT_lasso_target_select'): "the person's own 3D viewport lasso drag to select a target area for the agent; nothing on a timer and never edits scene data",
    ('agent_workspace_ui.py', 'workspace_operators.ANGELO_OT_accept_native_preview'): "the person's own Accept on a retained preview; accept_native_preview refuses under an operation",
    ('render_region_draw.py', 'ANGELO_OT_render_region_draw'): "the person's own drag of a render region; nothing on a timer",
    ('rig_auto_markers.py', 'ANGELO_OT_auto_rig_markers'): ("the person's own marker drags; never opened by agent code "
                                                          "and ended inside an agent-started modal; keys only with the "
                                                          "pointer over its view, Enter only after the person's own "
                                                          "pointer there; nothing on a timer, nothing changed until "
                                                          "Enter builds the rig in one Undo step"),
    ('helper_wheel.py', 'ANGELO_OT_helper_wheel'): "the person's own pick on the Quick Helpers wheel: it runs the chosen helper only on their release, click or Return; timers and window events pass on (overlay_passes)",
    ('helpers_ui.py', 'ANGELO_OT_save_version_publish'): (
        "one timer tick that pops an already-published Save Version outcome from helpers_save_continue and reports it "
        "to the status bar; every other event passes on and it touches no scene data"),
    ('shape_cut_tool.py', 'ANGELO_OT_shape_cut'): "the person's own Shape Cut drawing: it cuts only on their presses and moves; timers and window events pass on (overlay_passes)",
    ('light_place_tool.py', 'ANGELO_OT_light_place'): "the person's own Place Light: it moves a light only on their pointer moves, wheel and keys; timers and window events pass on (overlay_passes)",
    ('decal_tool.py', 'ANGELO_OT_decal_place'): "the person's own decal hand tool: places a decal only on their click, sizes and turns it on their wheel; timers and window events pass on (overlay_passes)",
    ('bake_maps_card.py', 'ANGELO_OT_bake_maps_note'): "shows a texture set's progress text in the top bar; reads no scene data",
    ('asset_browser_entry.py', 'ANGELO_OT_asset_browser_input'): CANVAS,
    ('asset_shelf_add.py', 'ANGELO_OT_asset_shelf_add_input'): CANVAS,
    ('card_host.py', 'ANGELO_OT_card_host'): CANVAS,
    ('chat_launcher.py', 'ANGELO_OT_chat_launcher_input'): CANVAS,
    ('chat_view.py', 'ANGELO_OT_chat_input'): CANVAS,
    ('connect_hero.py', 'ANGELO_OT_connect_hero'): CANVAS,
    ('flow_menu.py', 'ANGELO_OT_flow_menu'): CANVAS,
    ('flow_window.py', 'ANGELO_OT_flow_window_input'): CANVAS,
    ('intro.py', 'ANGELO_OT_intro'): CANVAS,
    ('library_overlay.py', 'ANGELO_OT_library_input'): CANVAS,
    ('providers_page_host.py', 'ANGELO_OT_providers_page_input'): CANVAS,
    ('render_region_pills.py', 'ANGELO_OT_render_region_input'): CANVAS,
    ('session_rail_input.py', 'ANGELO_OT_session_rail_input'): CANVAS,
    ('studio_input.py', 'ANGELO_OT_studio_input'): CANVAS,
    ('pixel_art_ui.py', 'ANGELO_OT_pixel_paint'): (
        "the person's own Pixel Pencil stroke: it paints only on their pointer moves and ends on their release, Escape "
        "or right-click; timers and window events pass on (overlay_passes), any other event does nothing"),
    ('scatter_paint_ui.py', 'ANGELO_OT_scatter_paint'): (
        "the person's own foliage paint brush: it paints, erases or thins only on their pointer presses and moves, "
        "ends with its view, scene or view layer, and passes timers and window events on (overlay_passes)"),
    ('foliage_brush.py', 'ANGELO_OT_foliage_brush'): (
        "the person's own 6-mode Foliage Studio brush: paints, erases, stamps, fills, selects or reapplies only on "
        "their pointer presses, drags and hotkeys, removes its draw handlers on cancel(), and passes timers, window "
        "events and sidebar clicks on (overlay_passes / over_region)"),
    ('hair_texture_tool.py', 'ANGELO_OT_hair_texture_draw'): (
        "commits only on the artist's release inside the original view on its original hair target, "
        "discards a drag on cancel and lets timers and window events through"),
    ('hair_sculpt_tool.py', 'ANGELO_OT_stylized_hair_draw'): (
        "the person's own stylized hair drawing tool: it draws guide curves, bridges walls and thickens only on their "
        "pointer presses, moves and hotkeys, ends with its view, scene or view layer, and passes timers and window "
        "events on (overlay_passes)"),
    ('hair_profile_editor.py', 'ANGELO_OT_stylized_hair_profile_editor'): (
        "the person's own 2D hair profile canvas editor: edits profile vertices only on their pointer drags, clicks, "
        "and keys; ends cleanly via cancel() and passes timers and window events on (overlay_passes)"),
    ('garment_draw_panel.py', 'ANGELO_OT_garment_draw_panel'): (
        "the person's own garment panel drawing tool: it places corners on clicks, toggles mirror on M, builds a panel "
        "on Enter and cancels on Escape or right-click; all timers and window events pass through"),
    ('garment_fold_draw.py', 'ANGELO_OT_garment_sketch_folds'): (
        "the person's own stylized fold sketch tool: places Peak/Valley fold points on clicks, switches role on P/V/Tab, "
        "toggles mirror on M, adjusts depth on [/], commits folds on Enter and cancels on Escape/right-click; timers pass"),
    ('garment_live_drape.py', 'ANGELO_OT_garment_live_drape'): (
        "the person's own interactive live cloth drape tool: drags cloth on LMB, smooths on Shift+LMB, pins on P, "
        "toggles gravity/strengthen on G/S, commits on Enter and restores initial geometry on Escape"),
    ('tactile_hand_feel_modal.py', 'ANGELO_OT_tactile_hand_feel'): (
        "the person's own interactive tactile hand-feel tool: drags hand on LMB to auto-sense surfaces and conform "
        "fingers live, switches mode on 1/2/3, commits on Enter and restores initial pose on Escape"),
    ('puppet_pose_modal.py', 'ANGELO_OT_puppet_pose_modal'): (
        "the person's own interactive full-body puppet posing tool: drags body roles on LMB, freezes/locks on F/Shift+F, "
        "toggles hand-feel on H, commits on Enter and restores initial pose on Escape"),
    ('puppet_pose_modal.py', 'ANGELO_OT_pose_tween_slider'): (
        "the person's own interactive viewport pose tweener: scrubs breakdown/push/relax/blend on mouse move, "
        "toggles overshoot on E, commits & keys on click/Enter and restores initial pose on Escape"),
    ('char_conform_pin_modal.py', 'ANGELO_OT_char_conform_pin_modal'): (
        "the person's own Character Conform 3D landmark pinning tool: clicks base and target points to add "
        "correspondence pairs, toggles L/R mirror on M, solo on H, X-Ray on X, clears on C, undoes on Backspace, "
        "saves pins on Enter and cancels cleanly on Escape/right-click; navigation and window events pass through"),
    ('rig_transfer_joints_modal.py', 'ANGELO_OT_rig_transfer_joints_modal'): (
        "the person's own Rig & Skinning Transfer interactive joint-pivot nudge tool: drags body/finger joint "
        "handles on LMB, toggles L/R mirror on M, fingers on G, hand framing on F, X-Ray on X, resets on R/Shift+R, "
        "commits and refits on Enter and cancels cleanly on Escape/right-click; navigation/window events pass through"),
    ('retopo_surface_draw.py', 'ANGELO_OT_retopo_surface_draw'): (
        "the person's own manual surface retopology tool: places surface dots on clicks, builds quads, relaxes on R, "
        "toggles mirror on M, commits on Enter and cancels on Escape or right-click; timers/window events pass through"),
    ('animator_trails_ghost.py', 'ANGELO_OT_anim_motion_trail_edit'): (
        "the person's own interactive 3D motion trail knot editor: picks and drags keyframe knots on LMB, commits on "
        "Enter/Space, restores original keyframes on Escape/right-click, and passes navigation/timers/quit through"),
    ('animator_sliders.py', 'ANGELO_OT_anim_slider_scrub'): (
        "the person's own interactive docked animation slider scrub: drags mouse horizontally to preview keyframe "
        "slider edits in place, commits on LMB/Enter, restores exact keyframe metadata on Escape/right-click/cancel, "
        "and passes timers and quit shortcuts through (overlay_passes)"),
    ('garment_pattern_editor_modal.py', 'ANGELO_OT_garment_pattern_editor'): (
        "the person's own split-pane 2D Pattern CAD Editor: edits panels, seams, fabrics and live 3D grab draping on "
        "pointer and key input, commits on Apply/Enter, restores original mesh datablocks on Cancel/Escape, and passes "
        "timers and window events through (overlay_passes)"),
    ('motion_combo_ops.py', 'ANGELO_OT_motion_combo_drag_strip'): (
        "the person's own interactive Pose Connector timeline clip drag: offsets clip start frame on pointer move, "
        "commits on LMB/Enter, restores original timeline and NLA on Escape/right-click/cancel, and passes timers and "
        "window events through (overlay_passes)"),
}


class Inventory(unittest.TestCase):
    def test_every_callback_is_guarded_or_reviewed(self):
        found = sites()
        loose = sorted(key for key, guarded in found if not guarded and key not in REVIEWED)
        self.assertEqual(loose, [], "guard it with edit_tool_hold.guarded, or review it in REVIEWED with its reason")
        self.assertGreater(sum(guarded for _key, guarded in found), 20)   # Never vacuous.

    def test_no_handler_is_guarded(self):   # A handler's return value is ignored: a held call would be lost (N1).
        self.assertEqual([key for key, guarded in sites() if guarded and key[2].startswith("handler")], [])

    def test_no_reviewed_entry_is_stale_or_guarded(self):
        found = dict(sites())
        self.assertEqual(sorted(key for key in REVIEWED if key not in found), [], "no longer registered: remove it")
        self.assertEqual(sorted(key for key in REVIEWED if found.get(key)), [], "now guarded: remove it")

    def test_the_writers_the_reviews_found_are_guarded(self):
        found = dict(sites())
        for key in (("job_bake_maps.py", "TextureSetRunner._handler.handler", "timer", "self.chain"),   # F2
                    ("flow_host.py", "register", "timer", "pump")):
            self.assertTrue(found.get(key), key)

    def test_every_angelo_modal_is_guarded_or_reviewed(self):
        found = dict(modals())
        self.assertEqual(sorted(key for key, guarded in found.items() if not guarded and key not in REVIEWED_MODALS), [])
        self.assertEqual(sorted(key for key in REVIEWED_MODALS if key not in found or found[key]), [], "stale or guarded")
        self.assertTrue(found[("web_export_ui.py", "ANGELO_OT_web_export")])   # Its TIMER step exports the scene.

    def test_a_modal_that_keeps_a_draw_handler_cancels_it(self):
        """Blender ends a modal itself (a load, its window or area closing, unregister) through ``cancel``, never
        ``modal``: one that keeps a draw handler on ``self`` and has no ``cancel`` leaks it, and the leaked draw
        reads a freed operator on every redraw (decals break-it S3, 2026-11-27; shape cut had the same). Scope: draw
        handlers kept on ``self`` only. Module-level handlers (card_host, flow_menu, intro, markup_overlay) draw
        module state and go on ``load_pre``; modal window timers are a separate class (reported 2026-11-27)."""
        import ast
        from edit_tool_inventory import ADDON
        keeping, missing = [], []
        for path in sorted(ADDON.rglob("*.py")):
            for cls in (n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.ClassDef)):
                methods = {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
                keeps = any(isinstance(node, ast.Assign)
                            and any(isinstance(call, ast.Call) and "draw_handler_add" in ast.unparse(call.func)
                                    for call in ast.walk(node.value))
                            and any(isinstance(t, ast.Attribute) and ast.unparse(t).startswith("self.")
                                    for t in node.targets)
                            for node in ast.walk(cls))
                if "modal" in methods and keeps:
                    keeping.append(cls.name)
                    if "cancel" not in methods:
                        missing.append("%s:%s" % (path.name, cls.name))
        self.assertEqual(missing, [], "define cancel() and remove the draw handler there")
        self.assertGreaterEqual(len(keeping), 3)   # Never vacuous: decals, shape cut, the render region.


if __name__ == "__main__":
    unittest.main()
