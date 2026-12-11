# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every write to a Blender app-handler list in the add-on is classified: a handler that survives File > Open, or one
that says why it never has to.

Blender removes every ``bpy.app.handlers`` function not marked persistent when a file opens, before ``load_post`` runs
(``BPY_python_reset``; a ``load_pre`` handler fires once, for the first open, then is gone). Evidence (2026-12-01,
gap-decals-220): the decal watch was not persistent, so after File > Open moving a decal no longer refit it; the
audit then found Flow's load reset (``flow_host._load_pre``), Flow's scene-change count
(``flow_capture._scene_updated``) and the update restart's change handler
(``update_restart._installer_document_changed``, with its poll timer) with the same defect, and on the 2.2.0 freeze
head AI Motion's work-scene sweep (``motion_workspace._deferred_sweep``).

``app_handler_scan`` finds every site that can write a handler list (``direct``, ``paired``, ``stored``, ``helper`` or
``computed``: see its docstring). A write of a persistent function needs nothing; every other site's exact operation is
listed in ``OPERATIONS`` (``module:function:operation`` with how many times it is there) and its module and function in
``REASONS`` with why it is safe across File > Open. A new site fails until someone classifies it, inside an already
listed function too (its operation is new, or its count changes); a callback paired with a list is checked where the
pair is written, and a registration helper's callers are each a site of their own. test_blender_app_handlers opens a
file twice in Blender and checks Flow's reset and scene-change count, AI Motion's sweep of a leftover work scene and a
Save and Restart watch ended with the catalog setting put back; then, on a third open, a running Restart to Update
helper refused, its stdin closed and the process reaped.

Stated limits (audit r10, accepted by the 2.2.0 orchestrator): the scan reads source, not behaviour. A mark counts only
as a statement that always runs where the function is defined, before each return that hands it out, or before the
registration in the registering function; it cannot follow a mark inside an expression that is itself conditional
(``fn = persistent(fn) if c else fn``) or a wrapper whose callback is made outside the table it replaces. Handlers
the add-on registers when it is enabled are checked by behaviour instead (test_blender_addon_handlers_open);
registrations made only during an operation and not run across an open by a fixture of their own (the Web Preview
world watcher, the engine link's listeners) rely on this scan alone until their fixtures exist (2.3.0 follow-up).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import app_handler_scan as scan  # noqa: E402

CHILD = "a background child that renders or encodes one job's copy and exits: no file is opened after it registers"
REMOVAL = "removal only"
BAKE_JOB = ("a bake job's own complete/cancel handlers: removed when the job ends; File > Open ends it (job_ui "
            "interrupts the owning job at load_pre)")
REASONS = {   # "module:function" -> why its operations in OPERATIONS are safe across File > Open.
    "__init__:_remove_deferred_load_handler": REMOVAL,
    "__init__:register": "_on_load_post, marked handlers.persistent as it is added (app_hooks.add_handler: once, a "
                         "reloaded copy replaced), so a file opened before the deferred stages ran completes them; "
                         "removed when they finish",
    "bake_check_host:_count_renders": "_count_render, used by a running check, which adds it again before each "
                                      "picture's baseline; a successful File > Open drops it and ends the check's job",
    "bevel_edit_watch:unregister": REMOVAL,
    "decal_props:unregister": REMOVAL,
    "pixel_art_paint:unregister": REMOVAL,
    "pixel_art_history:register": "the _HANDLERS table: _before, _undo, _redo and _load, each @persistent",
    "job_ui:unregister": REMOVAL,
    "change_feed:collecting": "_on_update, scoped to one script run (added and removed around it); a file the script "
                              "opens replaces the scene it watches, so the load dropping it is right",
    "detail_frame_life:register": "the _lifecycle_handlers pairs, each @persistent",
    "document_identity:<module>": "the HANDLERS table: register marks each callback with bpy.app.handlers.persistent "
                                  "before appending it",
    "native_programs:_handlers": "the table register walks: it marks each callback with persistent before appending it",
    "chat_launcher:unregister": REMOVAL + " (handler_owner.drop: by identity)",
    "app_hooks:add_handler": "the idempotent registration helper: what it appends is each caller's callback, checked "
                             "as a helper site at every call",
    "registration_attempt:_handler_lists": "reads each list's entries before a module's register() runs",
    "registration_attempt:_finish": "undoes one failed register(): removes what the attempt added and puts back only "
                                    "callbacks that were in the list before it (each judged at its owner's own site)",
    "restore_load_handlers:resume": "puts back only suspended callbacks a load keeps (kept_by_a_load: Blender's rule; "
                                    "test_native_restore_load_handlers)",
    "update_restart_phase:add_handler": "a registration helper: what each caller passes is checked at its call "
                                        "(helper sites); the phase removes it when it ends",
    "update_restart_phase:end": REMOVAL,
    "document_checkpoint:capture": "at_save, added and removed around one synchronous save (try/finally)",
    "document_identity:register": "callbacks wrapped in bpy.app.handlers.persistent",
    "document_identity:unregister": REMOVAL,
    "engine_link:_listen": "the _HANDLERS pairs, each @bpy.app.handlers.persistent",
    "helpers_save_continue:register": "the HANDLERS pairs (_save_post, _save_post_fail, _load_post), each @persistent",
    "job_bake_maps:_start": BAKE_JOB,
    "motion_workspace:<module>": "_HANDLERS, walked by register (_deferred_sweep, @bpy.app.handlers.persistent) and "
                                 "unregister (removal)",
    "native_programs:register": "callbacks wrapped in persistent",
    "native_programs:unregister": REMOVAL,
    "parallel_sessions:_file_handlers": "data_changed (its _bpy_persistent mark)",
    "render_child:main": CHILD,
    "render_region:register": "_render_ended, @persistent",
    "render_region:unregister": REMOVAL,
    "restore_load_handlers:suspend": "suspends add-on load handlers around one safety reload (removal; resume puts "
                                     "back what a load keeps, kept_by_a_load); its pairs are (a list, the "
                                     "callbacks taken out of it), which resume walks",
    "job_render_route:_addon_handlers": "reads the render lists' entries (the handlers a render child would miss)",
    "render_extensions:_handlers": "reads the lists' entries (the add-on handlers a render's approval names)",
    "render_extensions:frame_change_refusals": "reads the frame-change lists' entries (the add-on handlers a render's approval names)",
    "scene_changes:_lists": "the lists watch/unwatch walk",
    "scene_changes:watch": "a registration helper: what each caller passes is checked at its call (helper sites)",
    "script_after:collecting": "depsgraph_update_post handed to change_feed.collecting (its _on_update: see "
                               "change_feed:collecting)",
    "script_confinement_startup:register_app_folders": "registers refresh_active_roots wrapped in handlers.persistent on load_post and save_post",
    "script_confinement_sweep:begin": "reads each list's entries (ids) before a script runs",
    "script_confinement_sweep:blender_sweep": "names the lists (reads whether each is a list)",
    "script_confinement_sweep:end": "reads the lists after a script, and replaces in place a handler the script added "
                                    "with its confined trampoline (script_confinement.defer), never one of Angelo's; "
                                    "Blender's reset keeps the trampoline exactly when the function it wraps is marked "
                                    "persistent (bpy_app_handlers.cc; test_blender_script_confinement)",
    "script_document:start": "self._seen on load_post, wrapped in persistent (handlers.persistent(seen))",
    "script_watch:start": "self._seen, wrapped in bpy.app.handlers.persistent",
    "session_rail_input:unregister": REMOVAL,
    "sky_preview:unregister": REMOVAL,
    "stage_guard:_watch": "_before/_observed, added again at every staged evaluation (stage_routes); File > Open "
                          "frees the stage scenes they guard",
    "studio_assets_landing:add_landing_handlers": "its landing handlers, each @persistent",
    "studio_assets_landing:remove_landing_handlers": REMOVAL,
    "studio_tab_build:register": "load_post and exit_pre, inserted first by name, each @bpy.app.handlers.persistent",
    "timer_jobs:register": "_load_pre, _load_post, _exit_pre (their _bpy_persistent marks), inserted first by name",
    "update_restart:_change_handlers": "the change lists for update_restart_handoff.launch, which adds "
                                       "_installer_document_changed (its _bpy_persistent mark); "
                                       "_detach_change_handlers removes it",
    "uv_checker_card:opened": "_mark_stale, scoped to an open UV checker card: File > Open closes the card "
                              "(card_host), and the next card adds it again",
    "video_encode_child:encode": CHILD,
    "view_capture_pool:_ensure_hooks": "_on_load_pre, _on_load_post (also on load_post_fail) and _on_exit_pre, marked "
                                        "handlers.persistent as "
                                        "each is appended, and appended again at the next pooled draw if a script "
                                        "removed it",
    "view_capture_pool:_hooks": "the (list, handler) pairs _ensure_hooks adds and cleanup removes",
    "view_capture_pool:cleanup": REMOVAL,
    "view_motion:scene_effects": "reads the lists' length only",
    "worker_host:save": "_capture_written, added and removed around one synchronous save (try/finally)",
    "worker_merge_allocations:importing": "enter/snapshot/capture on blend_import_pre/post, added and removed around "
                                          "one synchronous blend import (try/finally)",
    "write_roots_hooks:register": "callbacks marked _bpy_persistent and wrapped in persistent when available",
    "write_roots_hooks:unregister": REMOVAL,
}
OPERATIONS = {   # "module:function:operation" -> how many times it is there; every one not proven persistent.
    "__init__:_remove_deferred_load_handler:getattr(handlers, 'load_post', None)": 1,
    '__init__:register:add_handler(load_post, handler)': 1,
    "__init__:register:getattr(handlers, 'load_post', None)": 1,
    'app_hooks:add_handler:handlers.append(callback)': 1,
    'bake_check_host:_count_renders:bpy.app.handlers.render_init.append(_count_render)': 1,
    'bevel_edit_watch:unregister:handlers.depsgraph_update_post': 1,
    'bevel_edit_watch:unregister:handlers.redo_pre': 1,
    'bevel_edit_watch:unregister:handlers.undo_pre': 1,
    'change_feed:collecting:handlers.append(_on_update)': 1,
    'decal_props:unregister:bpy.app.handlers.depsgraph_update_post': 1,
    'decal_props:unregister:bpy.app.handlers.load_post': 1,
    'decal_props:unregister:bpy.app.handlers.redo_post': 1,
    'decal_props:unregister:bpy.app.handlers.undo_post': 1,
    'detail_frame_life:register:handlers.append(handler)': 1,
    'document_checkpoint:capture:after.insert(0, at_save)': 1,
    'document_checkpoint:capture:before.append(at_save)': 1,
    'document_checkpoint:capture:bpy.app.handlers.save_post': 1,
    'document_checkpoint:capture:bpy.app.handlers.save_pre': 1,
    "document_identity:<module>:('load_post_fail', _load_failed)": 1,
    "document_identity:<module>:('save_pre', _before_save)": 1,
    'document_identity:register:getattr(bpy.app.handlers, name)': 1,
    'document_identity:unregister:getattr(bpy.app.handlers, name)': 1,
    'engine_link:_listen:handlers.append(function)': 1,
    'helpers_save_continue:register:handlers.append(handler)': 1,
    "job_bake_maps:_start:(bpy.app.handlers.object_bake_cancel, self._handler('cancel'))": 1,
    "job_bake_maps:_start:(bpy.app.handlers.object_bake_complete, self._handler('complete'))": 1,
    'job_bake_maps:_start:collection.append(handler)': 1,
    'job_render_route:_addon_handlers:getattr(lists, name, ())': 1,
    'job_ui:unregister:bpy.app.handlers.exit_pre': 1,
    'job_ui:unregister:bpy.app.handlers.load_post': 1,
    'job_ui:unregister:bpy.app.handlers.load_pre': 1,
    'job_ui:unregister:bpy.app.handlers.redo_post': 1,
    'job_ui:unregister:bpy.app.handlers.undo_post': 1,
    'motion_workspace:<module>:bpy.app.handlers.load_post': 1,
    'motion_workspace:<module>:bpy.app.handlers.redo_post': 1,
    'motion_workspace:<module>:bpy.app.handlers.undo_post': 1,
    "native_programs:_handlers:('load_pre', cleanup_all)": 1,
    "native_programs:_handlers:('redo_post', history_changed)": 1,
    "native_programs:_handlers:('redo_pre', cleanup_all)": 1,
    "native_programs:_handlers:('save_pre', _before_save)": 1,
    "native_programs:_handlers:('undo_post', history_changed)": 1,
    "native_programs:_handlers:('undo_pre', cleanup_all)": 1,
    'native_programs:register:getattr(_bpy().app.handlers, name)': 1,
    'native_programs:unregister:getattr(_bpy().app.handlers, name)': 1,
    'parallel_sessions:_file_handlers:getattr(bpy.app.handlers, name)': 1,
    'pixel_art_history:register:handlers.append(fn)': 1,
    'pixel_art_paint:unregister:bpy.app.handlers.depsgraph_update_post': 1,
    'pixel_art_paint:unregister:bpy.app.handlers.frame_change_post': 1,
    'pixel_art_paint:unregister:bpy.app.handlers.load_post': 1,
    'pixel_art_paint:unregister:bpy.app.handlers.undo_post': 1,
    'render_child:main:bpy.app.handlers.render_post.append(report_kernels)': 1,
    'render_child:main:bpy.app.handlers.render_post.append(report_memory)': 1,
    'render_child:main:bpy.app.handlers.render_pre.append(lambda *_args: say(progress=0.0))': 1,
    'render_child:main:bpy.app.handlers.render_stats.append(report_progress)': 1,
    'render_extensions:_handlers:getattr(lists, name, ())': 1,
    'render_extensions:frame_change_refusals:getattr(lists, name, ())': 1,
    'render_region:register:bpy.app.handlers.render_cancel': 1,
    'render_region:register:bpy.app.handlers.render_complete': 1,
    'render_region:unregister:bpy.app.handlers.render_cancel': 1,
    'render_region:unregister:bpy.app.handlers.render_complete': 1,
    'chat_launcher:unregister:bpy.app.handlers.load_post': 1,
    'registration_attempt:_handler_lists:getattr(handlers, name)': 2,
    'registration_attempt:_finish:getattr(bpy.app.handlers, list_name)': 1,
    'registration_attempt:_finish:live.append(function)': 1,
    'restore_load_handlers:resume:callbacks.append(callback)': 1,
    'restore_load_handlers:suspend:getattr(ui.bpy.app.handlers, name)': 1,
    'scene_changes:_lists:bpy.app.handlers.depsgraph_update_post': 1,
    'scene_changes:_lists:bpy.app.handlers.frame_change_post': 1,
    'scene_changes:watch:handlers.append(function)': 1,
    "script_after:collecting:getattr(getattr(getattr(bpy, 'app', None), 'handlers', None), "
    "'depsgraph_update_post', None)": 1,
    'script_confinement_startup:register_app_folders:handlers.load_post': 1,
    'script_confinement_startup:register_app_folders:handlers.save_post': 1,
    'script_confinement_sweep:begin:_getattr(handlers, name)': 1,
    'script_confinement_sweep:blender_sweep:_getattr(handlers, name, None)': 1,
    'script_confinement_sweep:end:_getattr(handlers, name)': 1,
    'script_confinement_sweep:end:entries[index] = defer(item)': 1,
    "script_document:start:getattr(getattr(getattr(self.bpy, 'app', None), 'handlers', None), 'load_post', None)": 1,
    'script_document:start:self._handlers.append(self._seen)': 1,
    'script_watch:start:getattr(self.bpy.app.handlers, name, None)': 1,
    'script_watch:start:handlers.append(self._seen)': 1,
    'session_rail_input:unregister:getattr(bpy.app.handlers, name)': 1,
    'sky_preview:unregister:bpy.app.handlers.blend_import_post': 1,
    'sky_preview:unregister:bpy.app.handlers.load_post': 1,
    'sky_preview:unregister:bpy.app.handlers.redo_post': 1,
    'sky_preview:unregister:bpy.app.handlers.undo_post': 1,
    'stage_guard:_watch:(handlers.depsgraph_update_post, _observed)': 1,
    'stage_guard:_watch:(handlers.depsgraph_update_pre, _before)': 1,
    'stage_guard:_watch:(handlers.frame_change_post, _observed)': 1,
    'stage_guard:_watch:(handlers.frame_change_pre, _before)': 1,
    'stage_guard:_watch:chain.append(handler)': 1,
    'studio_assets_landing:add_landing_handlers:getattr(bpy.app.handlers, name)': 1,
    'studio_assets_landing:add_landing_handlers:handlers.append(handler)': 1,
    'studio_assets_landing:remove_landing_handlers:getattr(bpy.app.handlers, name)': 1,
    'studio_tab_build:register:getattr(bpy.app.handlers, name).insert(0, handler)': 1,
    'timer_jobs:register:getattr(bpy.app.handlers, name).insert(0, handler)': 1,
    'update_restart:_change_handlers:getattr(bpy.app.handlers, name)': 1,
    'update_restart_phase:add_handler:callbacks.append(function)': 1,
    'update_restart_phase:add_handler:getattr(phase.bpy.app.handlers, name)': 1,
    'update_restart_phase:end:getattr(self.bpy.app.handlers, name)': 1,
    'uv_checker_card:opened:bpy.app.handlers.depsgraph_update_post.append(_mark_stale)': 1,
    'video_encode_child:encode:bpy.app.handlers.frame_change_pre.append(check_parent)': 1,
    "view_capture_pool:_hooks:('exit_pre', _on_exit_pre)": 1,
    "view_capture_pool:_hooks:('load_post', _on_load_post)": 1,
    "view_capture_pool:_hooks:('load_post_fail', _on_load_post)": 1,
    "view_capture_pool:_hooks:('load_pre', _on_load_pre)": 1,
    'view_capture_pool:_ensure_hooks:found.append(persistent(hook) if callable(persistent) else hook)': 1,
    'view_capture_pool:_ensure_hooks:getattr(handlers, name, None)': 1,
    'view_capture_pool:cleanup:getattr(handlers, name, None)': 1,
    'view_motion:scene_effects:bpy.app.handlers.frame_change_post': 1,
    'view_motion:scene_effects:bpy.app.handlers.frame_change_pre': 1,
    "worker_host:save:getattr(getattr(getattr(bpy, 'app', None), 'handlers', None), 'save_post', None)": 1,
    'worker_host:save:save_post.append(_capture_written)': 1,
    'worker_merge_allocations:importing:handlers.blend_import_post': 1,
    'worker_merge_allocations:importing:handlers.blend_import_post.insert(0, capture)': 1,
    'worker_merge_allocations:importing:handlers.blend_import_pre': 2,
    'worker_merge_allocations:importing:handlers.blend_import_pre.append(snapshot)': 1,
    'worker_merge_allocations:importing:handlers.blend_import_pre.insert(0, enter)': 1,
    'write_roots_hooks:register:getattr(handlers, attr, None)': 1,
    'write_roots_hooks:register:lst.append(cb)': 1,
    'write_roots_hooks:unregister:getattr(handlers, attr, None)': 1,
}


class AppHandlerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = scan.Modules()
        cls.found = {}   # "module:function:operation" -> [site]: every site not proven persistent.
        cls.persistent, cls.kinds = [], {}
        for module, kind, node, line in cls.modules.sites():
            key = "%s:%s" % (module.name, module.function_of(node))
            cls.kinds.setdefault(kind, []).append(key)
            if kind != "computed" and scan.registered(cls.modules, module, node, kind) is True:
                cls.persistent.append(key)
                continue
            cls.found.setdefault("%s:%s" % (key, ast.unparse(node)), []).append(
                "%s.py:%d %s" % (module.name, line, kind))

    def test_every_site_is_persistent_or_classified_with_its_count(self):
        loose = {key: sites for key, sites in sorted(self.found.items())
                 if OPERATIONS.get(key) != len(sites) or ":".join(key.split(":")[:2]) not in REASONS}
        self.assertEqual(loose, {}, "mark these @bpy.app.handlers.persistent (Blender drops the others when a file "
                                    "opens), or list each operation in OPERATIONS with its count and its function in "
                                    "REASONS with why")

    def test_every_listed_entry_is_still_needed(self):
        self.assertEqual(sorted(set(OPERATIONS) - set(self.found)), [], "remove these: gone, or persistent now")
        owners = {":".join(key.split(":")[:2]) for key in OPERATIONS}
        self.assertEqual(sorted(set(REASONS) - owners), [], "remove these reasons: nothing of theirs is listed")

    def test_the_lists_are_blenders_own(self):
        self.assertGreater(len(scan.LISTS), 40)
        for name in ("load_pre", "load_post", "load_post_fail", "depsgraph_update_post", "_extension_repos_sync"):
            self.assertIn(name, scan.LISTS)

    def test_the_scan_sees_the_registrations_it_guards(self):
        for key in ("decal_props:register", "flow_host:register", "motion_workspace:register",
                    "update_restart_handoff:launch",   # restart._installer_document_changed, through sys.modules.
                    "update_restart_handoff:launch_when_settled",   # noting(kind) through update_restart_phase.
                    "update_restart:_watch_document",   # _document_replaced, through update_restart_phase.
                    "studio_tab_build:<module>", "timer_jobs:<module>"):   # The last two: tables keyed by list name.
            self.assertIn(key, self.persistent)
        for key in ("timer_jobs:register", "job_bake_maps:_start", "update_restart:_change_handlers",
                    "script_document:start", "change_feed:collecting", "script_confinement_sweep:end",
                    "restore_load_handlers:resume"):
            self.assertIn(key, {":".join(found.split(":")[:2]) for found in self.found})
        self.assertIn("update_restart:_watch_document", self.kinds["helper"], "update_restart_phase.add_handler")
        for key in ("detail_frame_life:_lifecycle_handlers", "engine_link:<module>"):
            self.assertIn(key, self.kinds["paired"], "each pair's callback is checked where it is written")
        self.assertIn("script_confinement_sweep:end", self.kinds["stored"], "entries[index] = defer(item)")
        for caller in ("web_preview:_open", "engine_link_follow:listen", "detail_frame_life:register"):
            self.assertIn(caller, self.kinds["helper"], "scene_changes.watch's callers, each checked at its call")


PROBE = '''
import bpy
from bpy.app.handlers import persistent
@persistent
def a(*_): pass
@bpy.app.handlers.persistent
def b(*_): pass
def c(*_): pass
c._bpy_persistent = True
def d(*_): pass
e = bpy.app.handlers.persistent(d)
def f(*_): pass
def g(*_): pass
bpy.app.handlers.persistent(g)
h = i = None
_ga, _ok = getattr, True
_HANDLERS = ((bpy.app.handlers.load_post, a), (bpy.app.handlers.undo_post, f))
def body(lists, other_handlers):
    bpy.app.handlers.load_post.append(f)
    bpy.app.handlers.load_pre.insert(0, a)
    for chain in (bpy.app.handlers.save_pre,):
        chain.append(f)
    getattr(bpy.app.handlers, 'undo_post').append(f)
    if f in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(f)
    held = getattr(getattr(getattr(bpy, 'app', None), 'handlers', None), 'load_post', None)
    held.append(f)
    entries = _ga(bpy.app.handlers, 'frame_change_pre')
    entries[0] = f
    other_handlers.append(f)
    bpy.app.handlers.load_post.extend((a, b))
    bpy.app.handlers.load_post.extend((a, f))
    bpy.app.handlers.load_post.extend(lists)
    for handlers, function in _HANDLERS:
        handlers.append(function)
    for handlers in kept():
        handlers.append(f)
    _draw_handlers.append((None, f))
'''


class ScanSelfCheck(unittest.TestCase):
    def setUp(self):
        self.module = scan.Module(scan.ADDON / "probe.py", source=PROBE, name="probe")

    def answer(self, source):
        return scan.resolves({}, self.module, ast.parse(source).body[0].value)

    def test_it_tells_persistent_from_not(self):
        # persistent(fn) marks fn itself and returns it, also as a bare call (bpy_app_handlers.cc).
        names = {name: self.answer(name) for name in "abcdefg"}
        self.assertEqual(names, {"a": True, "b": True, "c": True, "d": True, "e": True, "f": False, "g": True})
        self.assertTrue(self.answer("bpy.app.handlers.persistent(f)"))
        self.assertFalse(self.answer("lambda *_: None"))
        self.assertIsNone(self.answer("h"), "a variable: the scan can't tell")

    def test_it_finds_every_form(self):
        got = []
        for kind, node, line in self.module.sites():
            answer = scan.registered({}, self.module, node, kind) if kind != "computed" else "-"
            got.append((line, kind, answer))
        self.assertEqual(got, [
            (17, "paired", True), (17, "paired", False),   # _HANDLERS: each pair's callback, where it is written
            (19, "direct", False),                            # load_post.append(f)
            (20, "direct", True),                             # load_pre.insert(0, a)
            (21, "computed", "-"),                            # in a collection walked by a loop...
            (22, "direct", False),                            # ... whose target holds a list: chain.append(f)
            (23, "direct", False),                            # getattr(handlers, name).append
            (26, "computed", "-"),                            # nested getattr: kept...
            (27, "direct", False),                            # ... and written through
            (28, "computed", "-"),                            # an aliased getattr...
            (29, "stored", False),                            # ... then an indexed store into it
            (30, "direct", False),                            # a parameter named ...handlers
            (31, "direct", True),                             # extend of persistent functions
            (32, "direct", False),                            # extend with one that is not
            (33, "direct", None),                             # extend of an iterable built elsewhere
            (35, "direct", None),                             # the pairs unpacked: only the list position holds one
            (37, "direct", False),                            # a receiver named handlers, its source out of sight
        ])


class CrossModuleSelfCheck(unittest.TestCase):
    """The forms that span modules, on a package of their own (review r4): a list-returning function walked from a
    module that never says ``handlers``; a registration helper imported under another name; pairs unpacked in a loop
    (only the list position holds a list: a function returning the callback is not a list-returning one); a pair's
    callback that is not persistent."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        files = {
            "lists.py": ("import bpy\n"
                         "def _lists():\n"
                         "    return (bpy.app.handlers.depsgraph_update_post, bpy.app.handlers.frame_change_post)\n"
                         "def watch(function):\n"
                         "    for chain in _lists():\n"
                         "        chain.append(function)\n"),
            "walker.py": ("from . import lists\n"
                          "def plain(*_): pass\n"
                          "def go():\n"
                          "    for chain in lists._lists():\n"
                          "        chain.append(plain)\n"),
            "aliased.py": ("from .lists import watch as watch_scene\n"
                           "def plain(*_): pass\n"
                           "def go():\n"
                           "    watch_scene(plain)\n"),
            "pairs.py": ("import bpy\n"
                         "from bpy.app.handlers import persistent\n"
                         "@persistent\n"
                         "def kept(*_): pass\n"
                         "def dropped(*_): pass\n"
                         "class Job:\n"
                         "    def _handler(self):\n"
                         "        def handler(*_): pass\n"
                         "        return handler\n"
                         "    def start(self):\n"
                         "        pairs = ((bpy.app.handlers.load_post, kept), (bpy.app.handlers.load_pre, dropped))\n"
                         "        for collection, handler in pairs:\n"
                         "            collection.append(handler)\n"
                         "        callback = self._handler()\n"
                         "        callback.append(1)\n"),
            "tables.py": ("import bpy\n"
                          "def plain(*_): pass\n"
                          "TABLE = ((\"load_post\", plain), (\"save_pre\", plain))\n"
                          "def register():\n"
                          "    for name, callback in TABLE:\n"
                          "        bpy.app.handlers.persistent(callback)\n"
                          "        getattr(bpy.app.handlers, name).append(callback)\n"
                          "def register_unmarked():\n"
                          "    for name, callback in TABLE:\n"
                          "        getattr(bpy.app.handlers, name).append(callback)\n"),
            "zipped.py": ("import bpy\n"
                          "KINDS = ('undo_pre', 'load_pre')\n"
                          "def _lists():\n"
                          "    return tuple(getattr(bpy.app.handlers, name) for name in KINDS)\n"
                          "def plain(*_): pass\n"
                          "def edited(*_): pass\n"
                          "edited._bpy_persistent = True\n"
                          "def settle():\n"
                          "    def noting(kind):\n"
                          "        def listener(*_): pass\n"
                          "        listener._bpy_persistent = True\n"
                          "        return listener\n"
                          "    def unmarked(kind):\n"
                          "        def other(*_): pass\n"
                          "        return other\n"
                          "    noted = [(handlers, noting(kind)) for kind, handlers in zip(KINDS, _lists())]\n"
                          "    for chain, edited in noted:\n"
                          "        chain.append(edited)\n"
                          "    plain_pairs = [(lst, plain) for kind, lst in zip(KINDS, _lists())]\n"
                          "    bad = [(lst, unmarked(kind)) for kind, lst in zip(KINDS, _lists())]\n"
                          "    for name, fn in (('load_post', plain),):\n"
                          "        if fn in getattr(bpy.app.handlers, name):\n"
                          "            getattr(bpy.app.handlers, name).remove(fn)\n"),
            "shadow.py": ("import bpy\n"
                          "def register():\n"
                          "    def marked(kind):\n"
                          "        def edited(*_): pass\n"
                          "        edited._bpy_persistent = True\n"
                          "        return edited\n"
                          "    def moved(kind):\n"
                          "        def edited(*_): pass\n"
                          "        return edited\n"
                          "    def end():\n"
                          "        for edited in ():\n"
                          "            edited._bpy_persistent = True\n"
                          "    kept = [(bpy.app.handlers.load_pre, marked(k)) for k in 'a']\n"
                          "    lost = [(bpy.app.handlers.load_post, moved(k)) for k in 'a']\n"
                          "    table = (('undo_pre', marked('x')),)\n"
                          "    for name, fn in table:\n"
                          "        getattr(bpy.app.handlers, name).insert(0, fn)\n"),
            "marks.py": ("import bpy\n"
                         "def watched(*_): pass\n"
                         "def moved_mark(*_): pass\n"
                         "def elsewhere():\n"
                         "    moved_mark._bpy_persistent = True\n"
                         "def register(kinds):\n"
                         "    def noting(kind):\n"
                         "        def edited(*_): pass\n"
                         "        if kind == 'load_pre':\n"
                         "            edited._bpy_persistent = True\n"
                         "        return edited\n"
                         "    def early(kind):\n"
                         "        def heard(*_): pass\n"
                         "        if kind != 'load_pre':\n"
                         "            return heard\n"
                         "        heard._bpy_persistent = True\n"
                         "        return heard\n"
                         "    pairs = [(bpy.app.handlers.load_pre, noting(k)) for k in kinds]\n"
                         "    early_pairs = [(bpy.app.handlers.undo_pre, early(k)) for k in kinds]\n"
                         "    bpy.app.handlers.persistent(watched)\n"
                         "    bpy.app.handlers.load_post.append(watched)\n"
                         "    bpy.app.handlers.save_post.append(moved_mark)\n"
                         "def lazy(saved):\n"
                         "    handler = watched\n"
                         "    if saved:\n"
                         "        bpy.app.handlers.persistent(handler)\n"
                         "    bpy.app.handlers.depsgraph_update_post.append(handler)\n"
                         "def teardown():\n"
                         "    removed = []\n"
                         "    for name, fn in (('redo_pre', moved_mark),):\n"
                         "        removed.append(fn)\n"
                         "def aliased():\n"
                         "    for lst, fn in ((bpy.app.handlers.redo_post, moved_mark),):\n"
                         "        h, f = lst, fn\n"
                         "        h.append(f)\n"
                         "def outer(chain):\n"
                         "    chain = bpy.app.handlers.frame_change_pre\n"
                         "    return [chain.append(watched) for chain in ([],)]\n"),
            "restartmod.py": ("import sys\n"
                              "from . import handoffmod\n"
                              "def changed(*_): pass\n"
                              "def kept(*_): pass\n"
                              "kept._bpy_persistent = True\n"
                              "def launch():\n"
                              "    handoffmod.launch(sys.modules[__name__])\n"),
            "handoffmod.py": ("import bpy\n"
                              "def launch(restart):\n"
                              "    bpy.app.handlers.load_pre.append(restart.changed)\n"
                              "    bpy.app.handlers.load_post.append(restart.kept)\n"),
            "feed.py": ("def plain(*_): pass\n"
                        "def collect(target=None):\n"
                        "    target.append(plain)\n"),
            "caller.py": ("import bpy\n"
                          "def collect(scene):\n"
                          "    from .feed import collect\n"
                          "    return collect(target=bpy.app.handlers.depsgraph_update_post)\n"),
            "saving.py": ("import bpy\n"
                          "def suspend():\n"
                          "    saved = []\n"
                          "    for name in ('load_pre',):\n"
                          "        callbacks = getattr(bpy.app.handlers, name)\n"
                          "        removed = [c for c in callbacks]\n"
                          "        saved.append((callbacks, removed))\n"
                          "    return saved\n"
                          "def resume(saved):\n"
                          "    for callbacks, removed in saved:\n"
                          "        for callback in removed:\n"
                          "            callbacks.append(callback)\n"
                          "def reload():\n"
                          "    saved = suspend()\n"
                          "    resume(saved)\n"),
        }
        for name, text in files.items():
            (self.root / name).write_text(text, encoding="utf-8")
        modules = scan.Modules(self.root)
        self.sites = sorted(((module.name, kind, ast.unparse(node), scan.registered(modules, module, node, kind)
                              if kind != "computed" else "-") for module, kind, node, line in modules.sites()),
                            key=lambda site: tuple(map(str, site)))

    def test_every_cross_module_form_is_a_site(self):
        self.assertIn(("walker", "direct", "chain.append(plain)", False), self.sites,
                      "a module walking another's list-returning function, with no word of handlers")
        self.assertIn(("aliased", "helper", "watch_scene(plain)", False), self.sites, "a helper imported under a name")
        self.assertIn(("pairs", "paired", "(bpy.app.handlers.load_pre, dropped)", False), self.sites,
                      "a pair's unmarked callback")
        self.assertIn(("pairs", "paired", "(bpy.app.handlers.load_post, kept)", True), self.sites)

    def test_tables_comprehensions_locals_and_parameters(self):
        found = {(module, kind, text): answer for module, kind, text, answer in self.sites}
        self.assertIs(found[("tables", "paired", "('load_post', plain)")], False, "a table keyed by list name")
        append = ("tables", "direct", "getattr(bpy.app.handlers, name).append(callback)")
        loops = sorted(str(answer) for module, kind, text, answer in self.sites if (module, kind, text) == append)
        self.assertEqual(loops, ["None", "True"], "a loop variable is a variable (register_unmarked), persistent "
                                                  "where its function marks it with persistent() (register)")
        self.assertIs(found[("zipped", "paired", "(lst, plain)")], False, "pairs a zip comprehension builds")
        self.assertIs(found[("zipped", "paired", "(handlers, noting(kind))")], True, "a factory returning a marked one")
        self.assertIs(found[("zipped", "paired", "(lst, unmarked(kind))")], False,
                      "a factory returning an unmarked one")
        self.assertIs(found[("zipped", "direct", "chain.append(edited)")], None,
                      "pairs carried through a comprehension; a loop variable shadows the module's marked function")
        self.assertNotIn(("zipped", "paired", "('load_post', plain)"), found, "a teardown's table registers nothing")
        self.assertIs(found[("feed", "direct", "target.append(plain)")], False,
                      "a list passed by keyword, through an import inside a function named like it")
        self.assertIs(found[("saving", "direct", "callbacks.append(callback)")], None,
                      "a list reaches a function through its caller's argument (resume(saved))")
        self.assertNotIn(("saving", "paired", "(callbacks, removed)"), found, "a collection is never a callback")

    def test_a_mark_counts_for_the_function_it_reaches(self):
        found = {(module, kind, text): answer for module, kind, text, answer in self.sites}
        self.assertIs(found[("shadow", "paired", "(bpy.app.handlers.load_pre, marked(k))")], True)
        self.assertIs(found[("shadow", "paired", "(bpy.app.handlers.load_post, moved(k))")], False,
                      "a same-named closure marked elsewhere (or a mark moved to another function) is not this one")
        self.assertIs(found[("shadow", "paired", "('undo_pre', marked('x'))")], True,
                      "a table bound to a name and walked by a registering loop is a registration")

    def test_a_mark_counts_only_where_it_always_runs(self):
        found = {(module, kind, text): answer for module, kind, text, answer in self.sites}
        self.assertIs(found[("marks", "paired", "(bpy.app.handlers.load_pre, noting(k))")], False,
                      "a factory that marks its listener only under a condition")
        self.assertIs(found[("marks", "direct", "bpy.app.handlers.save_post.append(moved_mark)")], False,
                      "a mark made in another function")
        self.assertIs(found[("marks", "direct", "bpy.app.handlers.load_post.append(watched)")], True,
                      "a mark made before the registration in the registering function")
        self.assertIs(found[("marks", "paired", "(bpy.app.handlers.undo_pre, early(k))")], False,
                      "a factory that returns its closure before marking it on some path")
        self.assertIs(found[("marks", "direct", "bpy.app.handlers.depsgraph_update_post.append(handler)")], None,
                      "a local marked only under a condition")
        self.assertNotIn(("marks", "paired", "('redo_pre', moved_mark)"), found, "a teardown logging what it removed")
        self.assertIs(found[("marks", "paired", "(bpy.app.handlers.redo_post, moved_mark)")], False,
                      "a registration through tuple aliases of the loop's values")
        self.assertNotIn(("marks", "direct", "chain.append(watched)"), found,
                         "a comprehension's own chain is not the enclosing function's handler list")
        self.assertIs(found[("handoffmod", "direct", "bpy.app.handlers.load_pre.append(restart.changed)")], False,
                      "a module passed as sys.modules[__name__]: its unmarked function")
        self.assertIs(found[("handoffmod", "direct", "bpy.app.handlers.load_post.append(restart.kept)")], True)

    def test_unpacked_pairs_invent_no_list(self):
        self.assertNotIn("callback.append(1)", [text for _module, _kind, text, _answer in self.sites],
                         "the callback position of a pair holds no list, nor does what _handler() returns")

if __name__ == "__main__":
    unittest.main()
