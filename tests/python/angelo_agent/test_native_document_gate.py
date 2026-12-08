# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The open document is never replaced under code that resumes in it, and no caller resumes in what a handler freed.

Bake follow-ups reviews r35-r39: a preview request runs handlers and drivers (a scene evaluation, a job's init), and
code in them can replace the document (open a file, restore a checkpoint, Undo) or free a scene, a graph or an ID the
caller then uses. Three contracts, pinned over the whole tree (every .cc/.hh under source/blender, comments ignored, a
space before ``(`` allowed), so a new entry, caller or call site fails here until it is reviewed. Each list counts the
calls in each function: one more in an already reviewed function fails too. The behaviour is proven by
wm_angelo_document_gate_test.cc, angelo_free_watch_test.cc, angelo_document_replacement_test.cc and
test_blender_preview_requests_gui:

* every function that replaces Main (``BKE_blendfile_read_setup_readfile``, ``BKE_blender_globals_main_replace``,
  the Undo step decode) is one of the reviewed entries, and each entry asks the shared gate
  (``BKE_angelo_document_replacement.hh``) before the replacement; code that resumes in the document holds it
  (``DocumentResumeScope``, ``BKE_angelo_document_resume.hh``, one of the gate's holders);
* every caller of a preview request (``icon_render_id``, ``icon_render_id_ex``, ``generate_preview``,
  ``id_icon_get``) is a reviewed one, with why it never reads an ID or preview the request may have freed;
* every call that runs application handlers (``BKE_callback_exec*``, the render pipeline's wrappers) is a reviewed
  one, with how its caller re-validates what it resumes in (``FreeWatch``, ``BKE_angelo_free_watch.hh``; a resume
  scope; an existing validation) or why it resumes in nothing a handler could free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "source/blender"

# "path:function" -> (calls, why it is safe). A new caller, or another call in a listed one, fails until reviewed.
PREVIEW_CALLERS = {
    "editors/animation/anim_asset_ops.cc:create_pose_asset_local":
        (1, "one new action, watched across the request; its asset data checked after"),
    "editors/animation/anim_asset_ops.cc:create_pose_asset_user_library":
        (1, "one new action, watched across the request; its asset data checked after"),
    "editors/asset/intern/asset_mark_clear.cc:generate_preview": (1, "one ID; returns the request's drop"),
    "editors/asset/intern/asset_ops.cc:AssetMarkHelper::operator()": (1, "ED_ids_found_again_foreach"),
    "editors/interface/interface_icons.cc:icon_from_rnaptr": (1, "one ID's icon, drawn; nothing read after"),
    "editors/interface/interface_icons.cc:icon_render_id": (1, "forwards to icon_render_id_ex and returns its drop"),
    "editors/interface/interface_icons.cc:id_icon_get": (1, "one ID, drawn; returns no icon on a drop"),
    "editors/interface/interface_utils.cc:rna_collection_search_update_fn":
        (1, "icons asked after the RNA walk, each ID found again (ED_IDsFoundAgain); a freed one dropped"),
    "editors/interface/templates/interface_template_id.cc:id_search_add":
        (1, "called only by id_search_add_all, each ID found again first (ED_IDsFoundAgain); a freed one skipped"),
    "editors/interface/templates/interface_templates.cc:template_add_button_search_menu":
        (2, "one ID's icon for one button; nothing read after"),
    "editors/render/render_preview.cc:ED_preview_restart_work": (1, "gathers sizes, then finds each ID again"),
    "editors/sculpt_paint/brush_asset_ops.cc:brush_asset_save_as_exec": (1, "one brush; nothing read after"),
    "editors/space_file/file_draw.cc:file_draw_list": (1, "no ID: deferred loading from disk, no evaluation"),
    "editors/util/ed_util_ops.cc:lib_id_generate_preview_exec": (1, "lib_id_batch_edit_previews (found again)"),
    "editors/util/ed_util_ops.cc:lib_id_generate_preview_from_object_exec":
        (1, "lib_id_batch_edit_previews (found again), the object found again each turn"),
    "makesrna/intern/rna_ID.cc:rna_ID_asset_generate_preview": (1, "one ID; nothing read after"),
    "windowmanager/intern/wm_operators.cc:previews_id_ensure": (1, "found again (ED_IDsFoundAgain) per size"),
}
# "path:function" -> (calls, what its body must contain, why). The token is how the caller re-validates (None: it
# resumes in nothing a handler could free, the reason says why).
WATCH = "FreeWatch"
SCOPE = "DocumentResumeScope"
PREFS = "Preferences or extension repositories only: no scene, graph or ID read after"
HANDLER_SITES = {
    "blenkernel/intern/blendfile_link_append.cc:BKE_blendfile_link_append_context_init_done":
        (1, WATCH, "a removed target scene leaves nothing to instantiate into; the handler holds the document"),
    "blenkernel/intern/blendfile_link_append.cc:BKE_blendfile_link_append_context_finalize":
        (1, None, "its last statement"),
    "blenkernel/intern/scene.cc:BKE_scene_graph_update_for_newframe_ex": (2, WATCH, "stops if the scene or graph went"),
    "blenkernel/intern/scene.cc:scene_graph_update_tagged": (2, WATCH, "stops if the scene or graph went"),
    "editors/gpencil_legacy/annotate_paint.cc:annotation_paint_initstroke": (1, WATCH, "the stroke ends in error"),
    "editors/gpencil_legacy/annotate_paint.cc:annotation_paint_strokeend": (1, WATCH, "the session ends in error"),
    "editors/object/object_bake_api.cc:bake_invoke": (1, WATCH, "the bake is cancelled with a report"),
    "editors/object/object_bake_api.cc:bake_job_end":
        (1, None, "its last statement (called as bake_job_complete / bake_job_canceled's last statement); "
                  "the job's free reads the scene UID kept at start (angelo_scene_uid)"),
    "editors/render/render_internal.cc:image_renderinfo_cb": (1, None, "a stats string; only a job flag after"),
    "editors/screen/screen_ops.cc:screen_stop_playback": (1, WATCH, "no notifier names a removed scene"),
    "editors/screen/screen_ops.cc:start_playback": (1, WATCH, "playback does not start"),
    "editors/space_node/node_compositor_job.cc:compositor_job_start": (1, WATCH, "composites nothing"),
    "editors/space_node/node_compositor_job.cc:compositor_job_complete": (1, WATCH, "the log went with the scene"),
    "editors/space_node/node_compositor_job.cc:compositor_job_cancel":
        (1, "scene != nullptr", "skipped when the start's handler removed the scene"),
    "editors/space_userpref/userpref_ops.cc:preferences_extension_repo_add_exec": (3, None, PREFS),
    "editors/space_userpref/userpref_ops.cc:preferences_extension_repo_remove_exec": (3, None, PREFS),
    "editors/undo/ed_undo.cc:ed_undo_step_pre":
        (1, None, "its callers ask the gate first (ed_undo_load_admit), before anything is killed or a handler "
                  "runs: test_every_undo_step_asks_the_gate_before_its_teardown"),
    "editors/undo/ed_undo.cc:ed_undo_step_post": (1, "\n  bmain = CTX_data_main(C);", "Main is read again after"),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_repo_custom_directory_set": (2, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_repo_generic_flag_set_impl": (2, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_repo_module_set": (2, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_repo_new": (2, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_repo_remove": (2, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_repo_source_set": (2, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_extension_sync_update": (1, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_language_update": (1, None, PREFS),
    "makesrna/intern/rna_userdef.cc:rna_userdef_translation_update": (1, None, PREFS),
    "render/intern/pipeline.cc:RE_RenderAnim": (5, WATCH, "stops, runs no later callback, reads nothing of it"),
    "render/intern/pipeline.cc:RE_RenderFrame": (5, WATCH, "stops, runs no later callback, reads nothing of it"),
    "render/intern/pipeline.cc:do_write_image_or_movie": (1, None, "a stats string; nothing read after"),
    "render/intern/pipeline.cc:render_callback_exec_id": (1, None, "the wrapper: its callers are listed"),
    "render/intern/pipeline.cc:render_callback_exec_string": (1, None, "the wrapper: its callers are listed"),
    "render/intern/pipeline.cc:stats_update": (1, None, "a stats string; nothing read after"),
    "windowmanager/intern/wm_files.cc:WM_checkpoint_capture_post":
        (1, "WM_checkpoint_capture_validate", "the capture is validated after"),
    "windowmanager/intern/wm_files.cc:WM_checkpoint_capture_write":
        (1, "WM_checkpoint_capture_validate", "the capture is validated after"),
    "windowmanager/intern/wm_files.cc:WM_checkpoint_restore":
        (1, "CTX_data_main(C) != old_main", "a changed document refuses the restore"),
    "windowmanager/intern/wm_files.cc:wm_file_read_post":
        (4, "wm_checkpoint_read_post_live", "the read is checked live after each handler"),
    "windowmanager/intern/wm_files.cc:wm_file_write": (3, SCOPE, "the handlers never replace the document saved"),
    "windowmanager/intern/wm_files.cc:wm_homefile_read_exec": (2, None, PREFS),
    "windowmanager/intern/wm_files.cc:wm_homefile_write_exec": (3, SCOPE, "the handlers never replace the document"),
    "windowmanager/intern/wm_files.cc:wm_read_callback_post_wrapper": (1, None, "the wrapper: its callers are listed"),
    "windowmanager/intern/wm_files.cc:wm_read_callback_pre_wrapper": (1, None, "the wrapper: its callers are listed"),
    "windowmanager/intern/wm_files.cc:wm_userpref_read_exec": (3, None, PREFS + "; POST runs on a refused read too"),
    "windowmanager/intern/wm_init_exit.cc:WM_exit_ex": (1, None, "exit: the document is freed next anyway"),
    "windowmanager/xr/intern/wm_xr_session.cc:wm_xr_session_create_cb": (1, None, "XR session data only"),
}
HANDLER_DEFINITIONS = "blenkernel/intern/callbacks.cc"   # The BKE_callback_exec* definitions themselves.
# Function -> the gate it asks before replacing Main (each function body must contain it, before any replacement).
REPLACEMENT_ENTRIES = {
    "windowmanager/intern/wm_files.cc:WM_checkpoint_restore": "document_replacement_admit(reports)",
    "windowmanager/intern/wm_files.cc:WM_file_read": "wm_file_restore_admit(",
    "windowmanager/intern/wm_files.cc:wm_homefile_read_ex": "wm_file_restore_admit(",
    "blenkernel/intern/undo_system.cc:BKE_undosys_step_load_data_ex": "document_replacement_refusal()",
    "blenkernel/intern/undo_system.cc:BKE_undosys_capture_restore_before": "document_replacement_refusal()",
}
# Callers of the primitives that are not entries themselves, and why (reached only through an entry above, or at
# start-up/exit when no code resumes in a document).
REPLACEMENT_INTERNAL = {
    "blenkernel/intern/blender.cc:BKE_blender_globals_init",   # Start-up: no document yet.
    "blenkernel/intern/blendfile.cc:setup_app_data",   # Reached only through the read entries above.
    "blenkernel/intern/blendfile.cc:BKE_blendfile_read_setup_undo",   # Memfile Undo: under the step load's gate.
    "blenkernel/intern/undo_system.cc:undosys_step_decode",   # Called by the gated step load and capture restore.
    "blenkernel/intern/undo_system.cc:BKE_undosys_step_load_data",   # Call the gated step load.
    "blenkernel/intern/undo_system.cc:BKE_undosys_step_undo_with_data_ex",
    "blenkernel/intern/undo_system.cc:BKE_undosys_step_redo_with_data_ex",
    "editors/undo/ed_undo.cc:ed_undo_step_by_name",
    "editors/undo/memfile_undo.cc:memfile_undosys_step_decode",   # Its decode, called by the gated step load.
}
REPLACEMENT_PRIMITIVES = ("BKE_blendfile_read_setup_readfile", "BKE_blender_globals_main_replace",
                          "BKE_undosys_step_load_data_ex", "BKE_memfile_undo_decode", "undosys_step_decode",
                          "setup_app_data", "BLO_blendfiledata_free")

NAME = re.compile(r"([~\w:]+)\s*\(")


def strip_comments(text):
    """``text`` with every comment blanked (newlines kept, so offsets and line numbers hold); strings kept."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(c if c == "\n" else " " for c in text[i:j]))
            i = j
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text[i] == "'" and i + 2 < n and text.find("'", i + 1, i + 4) > 0:
            j = text.find("'", i + 1, i + 4)
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def enclosing_function(text, index):
    """The top-level function whose body holds ``index`` (Blender style: its ``{`` at column 0): the token before
    the first ``(`` of the nearest column-0 line above that brace that is not a comment."""
    body = text.rfind("\n{\n", 0, index)
    if body < 0:
        return None
    for line in reversed(text[:body].split("\n")[-40:]):
        if not line or line[0] in " \t#}/*" or "(" not in line:
            continue
        if "::operator" in line:
            return line.split("::operator")[0].split()[-1] + "::operator()"
        match = NAME.search(line)
        return match.group(1).split("::", 1)[-1] if match else None
    return None


_SOURCES = None


def sources():
    """Every C/C++ source and header under source/blender (tests excluded), comments stripped."""
    global _SOURCES
    if _SOURCES is None:
        _SOURCES = []
        for path in sorted(SOURCE.rglob("*")):
            if path.suffix not in (".c", ".cc", ".cpp", ".h", ".hh") or path.name.endswith("_test.cc"):
                continue
            if "/tests/" in path.as_posix() or not path.is_file():
                continue
            _SOURCES.append((path.relative_to(SOURCE).as_posix(),
                             strip_comments(path.read_text(encoding="utf-8", errors="replace"))))
    return _SOURCES


def calls(names):
    """{"path:function": number of calls} of any of ``names`` (qualified or not, a space before ``(`` allowed);
    a definition or declaration at column 0 is not a call."""
    regex = re.compile(r"(?<![\w])(?:\w+::)*(?:%s)\s*\(" % "|".join(map(re.escape, names)))
    found = {}
    for relative, text in sources():
        for match in regex.finditer(text):
            line_start = text.rfind("\n", 0, match.start()) + 1
            if text[line_start] not in " \t":
                continue
            key = "%s:%s" % (relative, enclosing_function(text, match.start()))
            found[key] = found.get(key, 0) + 1
    return found


def function_body(relative, name):
    """The body of ``name``'s definition (not a declaration) in ``relative``, comments stripped, or None."""
    text = dict(sources())[relative]
    for start in re.finditer(r"^[A-Za-z_].*\b%s\s*\(" % re.escape(name), text, re.M):
        brace, semicolon = text.find("\n{\n", start.start()), text.find(";", start.start())
        if brace >= 0 and (semicolon < 0 or brace < semicolon):
            return text[start.start():text.index("\n}\n", brace)]
    return None


class DocumentGateTests(unittest.TestCase):
    def test_every_preview_request_caller_is_reviewed(self):
        found = calls(["icon_render_id", "icon_render_id_ex", "generate_preview", "id_icon_get"])
        unknown = {key: n for key, n in found.items() if key not in PREVIEW_CALLERS}
        self.assertEqual(unknown, {}, "a preview request caller nobody reviewed: it must not read an ID or preview "
                                      "the request may free (find them again by session UID: "
                                      "ED_ids_found_again_foreach / ED_IDsFoundAgain), then list it here")
        self.assertEqual(sorted(set(PREVIEW_CALLERS) - set(found)), [], "a listed caller is gone: drop it")
        changed = {key: (found[key], PREVIEW_CALLERS[key][0]) for key in PREVIEW_CALLERS
                   if key in found and found[key] != PREVIEW_CALLERS[key][0]}
        self.assertEqual(changed, {}, "a reviewed caller makes more or fewer requests now (found, listed): review it")
        # The template search asks for icons only through id_search_add_all, which finds each ID again first.
        self.assertEqual(calls(["id_search_add"]),
                         {"editors/interface/templates/interface_template_id.cc:id_search_add_all": 1})
        walk = function_body("editors/interface/templates/interface_template_id.cc", "id_search_add_all")
        self.assertLess(walk.index("finder.find("), walk.index("id_search_add(C, template_ui, items, id)"))

    def test_every_handler_call_is_reviewed(self):
        found = calls(["BKE_callback_exec", "BKE_callback_exec_null", "BKE_callback_exec_string",
                       "BKE_callback_exec_id", "BKE_callback_exec_id_depsgraph", "BKE_callback_exec_boolean",
                       "render_callback_exec_id", "render_callback_exec_string"])
        found = {key: n for key, n in found.items() if not key.startswith(HANDLER_DEFINITIONS + ":")}
        unknown = {key: n for key, n in found.items() if key not in HANDLER_SITES}
        self.assertEqual(unknown, {}, "a new call that runs handlers: re-validate what its caller resumes in after "
                                      "it (BKE_angelo_free_watch.hh's FreeWatch), then list it here")
        self.assertEqual(sorted(set(HANDLER_SITES) - set(found)), [], "a listed handler call is gone: drop it")
        changed = {key: (found[key], HANDLER_SITES[key][0]) for key in HANDLER_SITES
                   if key in found and found[key] != HANDLER_SITES[key][0]}
        self.assertEqual(changed, {}, "a reviewed function runs handlers more or fewer times now: review it")
        for key, (_count, token, _why) in HANDLER_SITES.items():
            if token is None:
                continue
            path, name = key.split(":")
            body = function_body(path, name)
            self.assertIsNotNone(body, key)
            self.assertIn(token, body, key)

    def test_every_main_replacement_asks_the_gate_first(self):
        found = calls(["BKE_blendfile_read_setup_readfile", "BKE_blender_globals_main_replace",
                       "BKE_undosys_step_load_data_ex", "BKE_memfile_undo_decode", "undosys_step_decode"])
        unknown = sorted(set(found) - set(REPLACEMENT_ENTRIES) - REPLACEMENT_INTERNAL)
        self.assertEqual(unknown, [], "a new way to replace Main: ask the gate (bke::document_replacement_admit, "
                                      "BKE_angelo_document_replacement.hh) first and list it here")
        for key, gate in REPLACEMENT_ENTRIES.items():
            path, name = key.split(":")
            body = function_body(path, name)
            self.assertIsNotNone(body, key)
            self.assertIn(gate, body, key)   # Comments are stripped: a commented-out gate does not count.
            opening = body.index("\n{\n")   # After the signature, which may name a primitive itself.
            first = min((body.index(p + "(", opening) for p in REPLACEMENT_PRIMITIVES if p + "(" in body[opening:]),
                        default=None)
            if first is not None:
                self.assertLess(body.index(gate), first, "%s: the gate after a replacement" % key)
        admit = function_body("windowmanager/intern/wm_files.cc", "wm_file_restore_admit")
        self.assertIn("wm_file_undo_restore_admit(reports)", admit)
        admit = function_body("windowmanager/intern/wm_files.cc", "wm_file_undo_restore_admit")
        # The gate first, before any other check or state change.
        self.assertLess(admit.index("document_replacement_admit(reports)"), admit.index("BKE_undosys_restore"))
        resume = (SOURCE / "blenkernel/BKE_angelo_document_resume.hh").read_text(encoding="utf-8")
        self.assertIn("document_replacement_hold_register(&document_resume_hold)", resume)
        self.assertIn("document_resume_depth > 0 ? document_replacement_busy_message() : nullptr", resume)

    def test_every_undo_step_asks_the_gate_before_its_teardown(self):
        for name in ("ed_undo_step_direction", "ed_undo_step_by_name", "ed_undo_step_by_index"):
            body = function_body("editors/undo/ed_undo.cc", name)
            self.assertIsNotNone(body, name)
            admit = body.index("if (!ed_undo_load_admit(C, reports)) {\n    return OPERATOR_CANCELLED;\n  }")
            self.assertLess(admit, body.index("ed_undo_step_pre("), name)
        self.assertEqual(sum(text.count("ed_undo_step_pre(") for path, text in sources()
                             if path == "editors/undo/ed_undo.cc"), 4, "the definition and its three callers")
        admit = function_body("editors/undo/ed_undo.cc", "ed_undo_load_admit")
        self.assertIn("document_replacement_admit(", admit)

    def test_the_gate_is_held_where_code_resumes_in_the_document(self):
        scope = "DocumentResumeScope"
        scene = (SOURCE / "blenkernel/intern/scene.cc").read_text(encoding="utf-8")
        for name in ("static void scene_graph_update_tagged(", "bool BKE_scene_graph_evaluate_for_preview(",
                     "void BKE_scene_graph_update_for_newframe_ex("):
            body = scene[scene.index(name):]
            self.assertIn(scope, body[:body.index("\n}\n")], name)
        jobs = (SOURCE / "windowmanager/intern/wm_jobs.cc").read_text(encoding="utf-8")
        start = jobs[jobs.index("static bool wm_jobs_start_ex(wmWindowManager *wm, wmJob *wm_job)\n{"):]
        start = start[:start.index("\n}\n")]
        self.assertLess(start.index(scope), start.index("wm_job->initjob("))
        # Every evaluation (scene updates, motion paths, renders, previews, bakes) runs drivers inside the scope.
        refresh = function_body("depsgraph/intern/depsgraph_eval.cc", "deg_flush_updates_and_refresh")
        self.assertLess(refresh.index(scope), refresh.index("deg_evaluate_on_refresh(deg_graph)"))
        window = (SOURCE / "windowmanager/intern/wm_window.cc").read_text(encoding="utf-8")
        timers = window[window.index("\nbool wm_window_timers_process(const bContext *C, int *sleep_us_p)\n{"):]
        timers = timers[:timers.index("\n}\n")]
        self.assertLess(timers.index("resume_scope.emplace();"), timers.index("wm_jobs_timer(wm, &wt);"))


if __name__ == "__main__":
    unittest.main()
