# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Agent scripts run confined: the source pins of its wiring (script_confinement, doc/angelo/script_confinement.rst).
Moved out of test_native_script_confinement.py, which runs the attacks themselves (the 500-line limit; the review of
84b94a1a65c, NIT-1).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))

ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"


class ConfinementWiringTests(unittest.TestCase):
    """Source pins: the one executor runs agent code through ``run_confined``, the add-on and the headless mains
    install it, and the grant guard reads the confinement's signal first."""

    def test_the_executor_runs_agent_code_confined(self):
        source = (ADDON / "blender_tools.py").read_text(encoding="utf-8")
        self.assertIn('arguments["code"], namespace, prepared.compiled,', source)
        # The read-back runs inside the confinement (``finish``), never on the script's objects afterwards.
        self.assertIn('lambda names: script_errors.read_back(names.get("result"))', source)
        self.assertNotIn('read_back(namespace.get("result"))', source)
        self.assertNotIn("exec(code, namespace)", source)

    def test_the_file_name_is_the_one_scripts_compile_under(self):
        from angelo_agent import script_confinement, script_source
        self.assertEqual(script_confinement.MARK, script_source.SCRIPT_FILE)

    def test_writer_restore_wraps_the_authorized_native_run_through_region_cleanup(self):
        root = HERE.parents[2] / "source/blender/python/intern"
        run = (root / "bpy_angelo_guard_confine_run.cc").read_text(encoding="utf-8")
        entry = run[run.index("PyObject *guard_run_confined("):run.index("PyObject *guard_set_compiler(")]
        ordered = (
            "BPY_angelo_guard_authority_admits(call, digest)",
            "WriterRestoreScope writer_restore(chat)",
            "PyEval_EvalCode(code, globals, globals)",
            "PyObject_CallOneArg(finish, globals)",
            "region_leave(region, journaled, globals)",
            "writer_restore.finish()",
            "if (raised != nullptr)",
        )
        positions = [entry.index(step) for step in ordered]
        self.assertEqual(positions, sorted(positions))

    def test_installed_before_any_agent_script(self):
        for name in ("__init__.py", "headless_main.py"):
            with self.subTest(module=name):
                self.assertIn("script_confinement_blender.install_app(bpy)",
                              (ADDON / name).read_text(encoding="utf-8"))

    def test_every_native_gate_is_wired(self):
        """The C confinement (``_bpy._angelo_guard``): installed before Python starts, and asked at every place Blender
        keeps a callable for later, runs an operator, sets a file path, opens a file, saves an image or starts a job.
        """
        source = HERE.parents[2] / "source/blender"
        pins = {
            "python/intern/bpy_interface.cc": ["BPY_angelo_guard_confine_install();"],
            "python/intern/bpy.cc": ['"_angelo_guard", BPY_angelo_guard_module()'],
            # A confined timer is keyed by the function it runs (``is_registered``/``unregister`` find it).
            "python/intern/bpy_app_timers.cc": ["BPY_angelo_guard_defer_if_confined(function)",
                                               "timer_key(function), py_timer_execute",
                                               "BLI_timer_unregister(timer_key(function))",
                                               "BLI_timer_is_registered(timer_key(function))"],
            # A handler's persistence mark and argument count are read through its trampoline (File > Open keeps
            # a confined persistent handler; the entry stays the trampoline).
            "python/intern/bpy_app_handlers.cc": [
                "handler_marked_persistent(handler_persistence_function(item))", "func = handler_runs(func);",
                "PyUnicode_Check(key) && PyUnicode_EqualToUTF8(key, PERMINENT_CB_ID)"],
            "python/intern/bpy_msgbus.cc": ["BPY_angelo_guard_defer_if_confined(callback_notify)"],
            "python/intern/bpy_rna_callback.cc": ["BPY_angelo_guard_defer_if_confined(cb_func)"],
            "python/intern/bpy_operator_function.cc": ["BPY_angelo_guard_operator_refusal(C, ot, &ptr)"],
            "python/intern/bpy_rna.cc": ["BPY_angelo_guard_path_property_refusal(prop, param)"],
            "windowmanager/intern/wm_jobs.cc": ["gate->enter(wm_job->angelo_confined)",
                                                "wm_job->angelo_confined = gate->depth()"],
            "imbuf/intern/writeimage.cc": ["gate->refused(filepath, true)"],
        }
        for name, needles in pins.items():
            text = (source / name).read_text(encoding="utf-8")
            for needle in needles:
                with self.subTest(file=name, needle=needle):
                    self.assertIn(needle, text)
        # The reset never looks the mark up (a colliding key's own ``__eq__`` would run outside the confinement).
        handlers = (source / "python/intern/bpy_app_handlers.cc").read_text(encoding="utf-8")
        mark = handlers[handlers.index("static bool handler_marked_persistent("):handlers.index("void BPY_app_handlers_reset(")]
        reset = handlers[handlers.index("void BPY_app_handlers_reset("):handlers.index("static PyObject *choose_arguments(")]
        self.assertIn("while (PyDict_Next(*dict_ptr, &position, &key, nullptr))", mark)
        for lookup in ("PyDict_GetItem", "PyDict_Contains", "PyObject_GetItem", "PySequence_Contains",
                       "PyObject_RichCompare"):
            with self.subTest(lookup=lookup):
                self.assertNotIn(lookup, mark)
                self.assertNotIn(lookup, reset)
        # A timer's callable is held through its own call (it may unregister itself, releasing the registry's ref).
        timers = (source / "python/intern/bpy_app_timers.cc").read_text(encoding="utf-8")
        execute = timers[timers.index("static double py_timer_execute("):]
        execute = execute[:execute.index("\n}\n")]
        self.assertIn("Py_NewRef(static_cast<PyObject *>(user_data))", execute)
        self.assertLess(execute.index("handle_returned_value(function, py_ret)"), execute.index("Py_DECREF(function);"))
        install = (source / "python/intern/bpy_interface.cc").read_text(encoding="utf-8")
        self.assertLess(install.index("BPY_angelo_guard_confine_install();"),
                        install.index("status = Py_InitializeFromConfig(&config);"), "before Python starts")
        fileops = (source / "blenlib/intern/fileops_c.cc").read_text(encoding="utf-8")
        import re
        for function in ("BLI_fopen", "BLI_gzopen", "BLI_open", "BLI_open_replacing", "BLI_rename",
                         "BLI_rename_overwrite", "BLI_path_move", "BLI_delete", "BLI_delete_soft", "BLI_copy",
                         "BLI_file_touch", "BLI_dir_create_recursive"):
            bodies = re.findall(r"\b%s\([^)]*\)\n\{\n(.*?)\n\}" % function, fileops, re.S)
            with self.subTest(function=function):
                self.assertTrue(bodies, "defined")
                for body in bodies:
                    first = body.split("\n", 3)[0] + body.split("\n", 3)[1]
                    # A move asks as a move: both names as writes, and no folder holding a link (head-7 M6).
                    if function in ("BLI_path_move", "BLI_copy"):
                        # The target is named first (a folder gets the source's name), then asked; both systems ask
                        # before anything moves or is copied. A confined thread never copies a folder (head-12 M2).
                        acted = next(body.index(call) for call in ("MoveFileW(", "CopyFileW(", "recursive_operation(")
                                     if call in body)
                        asked = "gate_refuses_move(" if function == "BLI_path_move" else \
                            "gate_refuses(path_dst_with_filename, true)"
                        self.assertLess(body.index(asked), acted)
                        if function == "BLI_copy" and "recursive_operation(" in body:
                            # Judged before anything looks at the source; the folder test follows nothing
                            # (head-14 read MUST-1).
                            self.assertLess(body.index(asked), body.index("S_ISDIR(st.st_mode)"))
                            self.assertLess(body.index("S_ISDIR(st.st_mode)"), acted)
                            self.assertNotIn(" stat(path_src", body)
                            self.assertIn("lstat(path_src, &st)", body)
                        continue
                    # A move asks as a move; a folder made or anything removed asks as a change of the folders
                    # (head-14 read SHOULD: only those forget the resolved folders); the rest as a plain gate.
                    expected = "gate_refuses_move(" if function in ("BLI_rename", "BLI_rename_overwrite") else \
                        "BLI_fileops_gate_refuses_trash(" if function == "BLI_delete_soft" else \
                        "gate_refuses_structure(" if function in ("BLI_delete", "BLI_dir_create_recursive") else \
                        "gate_refuses("
                    self.assertIn(expected, first)
        pre = re.search(r"static int copy_callback_pre\([^)]*\)\n\{\n(.*?)\n\}", fileops, re.S).group(1)
        self.assertLess(pre.index("file_gate->confined()"), pre.index("mkdir(to"))   # No folder copied for a script.
        move = re.search(r"static bool gate_refuses_move\([^)]*\)\n\{\n(.*?)\n\}", fileops, re.S).group(1)
        # What the move carries first (a refused move notes nothing), then both names as changes of the folders.
        self.assertIn("return gate_refuses_carrying(from) || gate_refuses_structure(from) || "
                      "gate_refuses_structure(to);", move)
        trash = re.search(r"bool BLI_fileops_gate_refuses_trash\([^)]*\)\n\{\n(.*?)\n\}", fileops, re.S).group(1)
        self.assertIn("gate_refuses_carrying(path) || gate_refuses_structure(path)", trash)   # The trash is a move.
        carrying = re.search(r"static bool gate_refuses_carrying\([^)]*\)\n\{\n(.*?)\n\}", fileops, re.S).group(1)
        structure = re.search(r"static bool gate_refuses_structure\([^)]*\)\n\{\n(.*?)\n\}", fileops, re.S).group(1)
        self.assertLess(structure.index("file_gate->folders_changed();"), structure.index("gate_refuses(path, true)"))
        self.assertIn("file_gate->move_refused(from)", carrying)

    def test_operators_that_reload_the_add_ons_are_refused(self):
        """read_factory_settings and read_homefile naming an app template run ``addon_utils.reset_all()`` inside the
        region, whose end puts the old classes back and breaks every add-on (the 2.0.0 Windows and Linux legs of
        script_document_replaced): refused by C and by the Python mirror alike."""
        from angelo_agent import script_confinement_blender as blender
        self.assertIn("wm.read_factory_settings", blender.DENIED_OPERATORS)
        self.assertIn('idname == "wm.read_homefile" and "app_template" in kwargs',
                      (ADDON / "script_confinement_blender.py").read_text(encoding="utf-8"))
        source = HERE.parents[2] / "source/blender/python/intern"
        self.assertIn('"WM_OT_read_factory_settings"',
                      (source / "bpy_angelo_guard_confine.cc").read_text(encoding="utf-8"))
        ops = (source / "bpy_angelo_guard_confine_ops.cc").read_text(encoding="utf-8")
        self.assertIn('STREQ(ot->idname, "WM_OT_read_homefile")', ops)
        self.assertIn('RNA_struct_find_property(ptr, "app_template")', ops)

    def test_what_the_person_names_is_scoped_as_the_review_ruled(self):
        """The review of piece 10: the open document's folder is never vouched (the file tools anchor on it through
        ``document_folder``), a file-browser pick ends when its operator's execute returns, a path the person types
        into a file or folder property counts until Python sets that property, and every Blender writer Angelo's
        code calls is checked at the operator call (``check_existing``), not per operator."""
        source = HERE.parents[2] / "source/blender"
        self.assertNotIn("owned_paths.vouch(Path(project_path).parent", (ADDON / "ui.py").read_text(encoding="utf-8"))
        self.assertIn("require_anchorable(path, within)",
                      (ADDON / "checkpoint_filesystem.py").read_text(encoding="utf-8"))
        self.assertIn("document_folder(within)", (ADDON / "owned_paths.py").read_text(encoding="utf-8"))
        wm = (source / "windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        execute = wm.index("handler->op->type->exec(C, handler->op)")
        self.assertLess(execute, wm.index("BPY_angelo_guard_picks_done();", execute))
        for name, needle in (("editors/interface/interface.cc", "angelo_note_typed(C, &but->rnapoin, but->rnaprop, previous.c_str());"),
                             ("editors/space_buttons/buttons_ops.cc", "angelo_note_typed(C, &fbo->ptr, fbo->prop, previous_value.c_str());"),
                             ("python/intern/bpy_rna.cc", "BPY_angelo_guard_forget_typed(ptr->owner_id, ptr->data,")):
            with self.subTest(file=name):
                self.assertIn(needle, (source / name).read_text(encoding="utf-8"))
        ops = (source / "python/intern/bpy_angelo_guard_confine_ops.cc").read_text(encoding="utf-8")
        self.assertIn('RNA_struct_find_property(ptr, "check_existing")', ops)
        # Angelo's own calls only (its package's code on the stack), every writer by check_existing.
        self.assertLess(ops.index("if (!angelo_on_stack()) {"), ops.index("const char *refusal = writer_refusal(ptr);"))
        # The re-review: a browser an agent opened names nothing; an NTFS stream on a named name refuses (Windows).
        # One predicate for the browser's tag, its refusal and popups (the re-read of 9dcfb883ebb, SHOULD-2).
        self.assertEqual(wm.count("handler->angelo_from_agent = BPY_angelo_guard_thread_confined() || "
                                  "WM_angelo_in_agent_modal();"), 2)
        # Unconfined, it refuses only inside an agent's modal (asked first: every RNA function call comes here, 2.1.0's
        # hot-path pass), then a browser or a fileselect_add.
        refusal = ops[ops.index("const char *BPY_angelo_guard_input_refusal"):]
        self.assertIn("if (!confined && !WM_angelo_in_agent_modal()) {\n    return nullptr;\n  }", refusal)
        self.assertIn('if (!confined) {', refusal)
        self.assertIn('return file_browser ||\n                   (RNA_struct_is_a(ptr->type, RNA_WindowManager) && '
                      'STREQ(function, "fileselect_add")) ?', refusal)
        # SHOULD-7: an open browser's settings and its operator's properties are refused to a confined write.
        self.assertIn("RNA_struct_is_a(ptr->type, RNA_FileSelectParams)", ops)
        self.assertIn("preferences_pointer(ptr) ? PREFERENCES : file_browser_pointer(ptr) ? POINTER : nullptr;", ops)
        self.assertIn("data == op->properties", wm)
        self.assertIn("!angelo_fileselect_from_agent(wm, ophandle)", wm)
        self.assertIn('"fileselect_add"', ops)
        self.assertIn("render_writer_refusal(C, ot, ptr)", ops)
        writable = source / "python/intern"
        access = (writable / "bpy_angelo_guard_confine_writable_access.cc").read_text(encoding="utf-8")
        vouches = (writable / "bpy_angelo_guard_confine_writable_vouches.cc").read_text(encoding="utf-8")
        self.assertIn("names_a_stream(path)", access, "may_write_for")
        self.assertGreaterEqual(vouches.count("names_a_stream(path)"), 2, "name and may_run")
        # A typed path is keyed by its data-block's session id, never only an address (the re-read, NIT).
        self.assertIn('SNPRINTF(tag, "id%u:%p/%s", owner->session_uid, data,', vouches)
        self.assertNotIn("fprintf(file", access, "nothing is written to a store file")
        self.assertIn("if (folder && persist) {", vouches)

    def test_reread_four_parts_every_design_needs(self):
        """The re-read of 0a0d4e95743 (review 4): a tag is the data's type and property (MUST-5); a file browser's
        functions are refused to a script (SHOULD-3); a job-less task runs with no job (SHOULD-8); a new file below
        an anchor is made only where the writer's resolved path is (SHOULD-9). The writers it found ungated are in
        test_native_c_write_sinks (MUST-3)."""
        root = HERE.parents[2] / "source/blender"
        access = (root / "makesrna/intern/rna_access.cc").read_text(encoding="utf-8")
        self.assertIn("gate->script_property_set(*ptr, RNA_property_identifier(prop));", access)
        self.assertIn("writer_gate_->property_edit_begin(ptr_, identifier, kind)", access)
        self.assertIn("writer_gate_->property_edit_end(token, ptr_, accepted, requested)", access)
        self.assertNotIn("script_string_set", access)
        writers = (root / "blenlib/BLI_angelo_writers.hh").read_text(encoding="utf-8")
        self.assertRegex(writers, r"constexpr Input\(InputKind kind,\s+const void \*owner,\s+"
                         r"const void \*data,\s+Property property\)")
        gate = (root / "python/intern/bpy_angelo_guard_confine_writers.cc").read_text(encoding="utf-8")
        self.assertIn("return angelo_writers::INVALID_INPUT;", gate)
        self.assertIn("fprintf(stderr, \"Angelo: a writer's input", gate)
        judge = (root / "blenlib/intern/angelo_writers.cc").read_text(encoding="utf-8")
        self.assertIn("if (setter == INVALID_INPUT) {\n      return 0;", judge)
        tagged = (root / "python/intern/bpy_angelo_guard_confine_tagged.cc").read_text(encoding="utf-8")
        capture = tagged[tagged.index("void *script_property_edit_begin("):
                         tagged.index("bool script_property_edit_end(")]
        self.assertLess(capture.index("note_property(ptr, identifier, updating)"),
                        capture.index("writer_property_value(current, rna_prop)"))
        self.assertRegex(capture, r"if \(property == Property::None\) \{\s+return nullptr;\s+\}")
        keys = (root / "python/intern/bpy_angelo_guard_confine_writer_keys.cc").read_text(encoding="utf-8")
        for identity in ("modifier.persistent_uid", "bake->id", "node.identifier", "item.identifier",
                         "RNA_path_from_ID_to_struct(&ptr)"):
            self.assertIn(identity, keys)
        ops = (root / "python/intern/bpy_angelo_guard_confine_ops.cc").read_text(encoding="utf-8")
        self.assertIn("RNA_struct_is_a(ptr->type, RNA_SpaceFileBrowser) ||", ops)
        self.assertIn("  if (file_browser) {\n    return POINTER;", ops)
        pool = (root / "blenlib/intern/task_pool.cc").read_text(encoding="utf-8")
        self.assertNotIn("if (angelo_job == nullptr) {", pool, "no early return keeps the stealing thread's job")
        self.assertIn("  const angelo_writers::JobScope job(angelo_job);\n  run(pool, taskdata);", pool)
        beside = (root / "python/intern/bpy_angelo_guard_confine_beside.cc").read_text(encoding="utf-8")
        self.assertIn("if (write_key(target, false) != key) {", beside)
        # The re-read of cf5befe2877, M2: the person's confirm in any operator's file browser (never an agent's) is
        # their pick for that run, so Blender's own writers there (Save External, image save) are never refused.
        wm = (root / "windowmanager/intern/wm_event_system.cc").read_text(encoding="utf-8")
        picked = wm[wm.index("static void angelo_note_picked(void *ophandle)"):]
        picked = picked[:picked.index("\n}\n")]
        self.assertIn("if (eventval == EVT_FILESELECT_EXEC && !angelo_fileselect_from_agent(wm, ophandle)) {", wm)
        # The re-read of 70600d6438b, MUST-1: only a browser that saves (or an Angelo operator's) names a pick; a
        # cancel or a window that won't close drops it; a pick counts only for an unconfined caller.
        self.assertIn('RNA_struct_find_property(op->ptr, "check_existing")', picked)
        self.assertIn("ELEM(eventval, EVT_FILESELECT_CANCEL, EVT_FILESELECT_EXTERNAL_CANCEL)", wm)
        self.assertEqual(wm.count("BPY_angelo_guard_picks_done();"), 3, "after the run, on a cancel, on a refused close")
        writable = (root / "python/intern/bpy_angelo_guard_confine_writable_access.cc").read_text(encoding="utf-8")
        self.assertIn("return vouches::matches(key, now, picks_count())", writable)
        self.assertIn("if (confined_now() || WM_angelo_in_agent_modal()) {", writable)

    def test_the_data_decides_not_the_place(self):
        """The re-read of f9f24cc6ffd (round 3): what a confined script sets is tagged where every string is set (C's
        funnel, not Python's alone), and every data-block made on its thread is its own; writers ask by these names."""
        root = HERE.parents[2] / "source/blender"
        header = (root / "python/intern/bpy_angelo_guard_confine.hh").read_text(encoding="utf-8")
        for declaration in ("bool BPY_angelo_guard_script_set(const ID *owner, const char *type, const char *prop);",
                            "bool BPY_angelo_guard_script_originated(const ID *id);",
                            "bool BPY_angelo_guard_output_allowed(\n    const char *path, const ID *owner, const void *data, "
                            "const char *prop, int steering);"):   # Steered: never where the script couldn't write.
            with self.subTest(declaration=declaration):
                self.assertIn(declaration, header)
        access = (root / "makesrna/intern/rna_access.cc").read_text(encoding="utf-8")
        for name in ("string_set", "string_set_bytes", "boolean_set", "int_set", "float_set", "enum_set"):
            write = access[access.index(f"void RNA_property_{name}("):]
            write = write[:write.index("\n}\n")]
            begin = "edit.begin(prop_rna_or_id.rnaprop, prop_rna_or_id.identifier.c_str());"
            self.assertLess(write.index(begin), write.index("if (idprop)"), name)
            self.assertRegex(write, r"\n  edit\.stored\([^;]+\);$")
        lib_id = (root / "blenkernel/intern/lib_id.cc").read_text(encoding="utf-8")
        self.assertIn("gate->script_id_made(id->session_uid, angelo_read_source);", lib_id)
        readfile = (root / "blenloader/intern/readfile.cc").read_text(encoding="utf-8")
        self.assertEqual(readfile.count("BKE_lib_libblock_session_uid_read_source(nullptr);"), 2,
                         "read data is judged by the file it came from, at both numbering sites")
        output = (root / "python/intern/bpy_angelo_guard_confine_output.cc").read_text(encoding="utf-8")
        self.assertIn("return nullptr; /* A path: tagged as the script's; writers judge what they write from it. */",
                      output)
        self.assertIn("RNA_struct_is_a(ptr->type, RNA_OperatorProperties)", output,
                      "an operator's arguments: its judge")
        beside = (root / "python/intern/bpy_angelo_guard_confine_beside.cc").read_text(encoding="utf-8")
        self.assertIn("vouches::matches_typed(key, typed_tag(owner, data, prop))", beside, "typed for THAT property")
        ops = (root / "python/intern/bpy_angelo_guard_confine_ops.cc").read_text(encoding="utf-8")
        self.assertIn("  if (CTX_wm_space_file(C) != nullptr) {\n    return POINTER;", ops,
                      "any operator in a file browser's context: refused to a script (SHOULD-6)")

        text = (root / "makesrna/intern/rna_text.cc").read_text(encoding="utf-8")
        self.assertIn('RNA_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);', text)
        rna = (root / "python/intern/bpy_rna.cc").read_text(encoding="utf-8")
        self.assertLess(rna.index("BPY_angelo_guard_output_path_refusal(ptr, prop, param)"),
                        rna.index("BPY_angelo_guard_forget_typed(ptr->owner_id, ptr->data,"),
                        "judged before what the person typed is forgotten")
        for name in ("download_folders.py", "engine_link_assets.py"):
            with self.subTest(file=name):
                self.assertIn("owned_paths.make_dir_beside(", (ADDON / name).read_text(encoding="utf-8"))

    def test_writer_alias_audit_searches_across_rna_structs(self):
        root = HERE.parents[2] / "source/blender/python/intern"
        source = (root / "bpy_angelo_guard_confine_writer_registry_test.cc").read_text(encoding="utf-8")
        audit = source.split("WritableAliasesOfDeclaredStorageAreRegistered", 1)[1]
        self.assertIn("RNA_blender_rna_get().structs", audit, "aliases can share a field without sharing an RNA struct")

    def test_the_grant_guard_reads_the_confinement_first(self):
        source = (ADDON / "grant_guard.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("script_confinement.confined()"), 2, "script_running and inside_agent_code")


if __name__ == "__main__":
    unittest.main()
