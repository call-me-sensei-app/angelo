# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Angelo's exit and cleanup paths destroy comes from C's record of what Angelo made, never from Python state
alone (guard piece 9, doc/angelo/script_confinement.rst, "Angelo's own I/O").

**Scope: every destructive call reachable from an exit or cleanup entry point of the add-on** (``atexit``,
``threading._register_atexit``, ``weakref.finalize``, and methods named ``cleanup``, ``close``, ``stop``, ``drain``,
``shutdown``, ``release``, ``__del__``, ``__exit__``), following the calls the source names (``destructive_sinks``
says exactly which): not every destructive call in the package. Each one either goes through the record
(``owned_paths``, ``owned_replace``, or an ``owned_paths.owned`` check in its function) or is listed in ``ALLOWED``
with why its target can't come from what a script changed. Runs outside Blender (ast only).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest

import destructive_sinks

# (module, function) -> why its destructive call needs no record.
ALLOWED = {
    ("antigravity_home", "_staged_write"): "replaces one file of a Gemini subscription home's checked private folders "
                                           "(settings.json) from a staged file it created beside it under a fresh "
                                           "uuid name, and unlinks only that staged file when the replace fails",
    ("antigravity_workspaces", "_unlink"): "a launch lock file, launches/<entry>.lock in the home's checked private "
                                           "launches folder, where <entry> is a launch id this call just made or one "
                                           "name listed in the home's checked private workspaces folder (a single "
                                           "path part), removed only when no process holds that lock",
    ("attachment_file", "_remove_copy"): "one attachment copy, source.* in a chat's private temporary folder that "
                                         "_copy_path checks is on C's record (owned_paths.owned) under the state "
                                         "folder's attachments, and only while its identity is the receipt's "
                                         "(_check_copy_identity); reached from Controller.stop since Wave 4",
    ("bake_maps_steps", "_restore_notes"): "unlinks a temporary Blender cage Object from a Blender Collection in "
                                           "memory (collection.objects.unlink), not a filesystem path",
    ("chat_workspace_retention", "_write_keep"): "clears only the sibling <chat_id>.workspace_kept_for_document.pending "
                                                 "retry marker (checked by owned_paths.require_writable) after the "
                                                 "keep marker lands; may reconcile a prior session's marker on launch",
    ("checkpoint_filesystem", "_unlink_file"): "one entry of an anchored store folder (held open by descriptor, its "
                                               "identity checked): entry_name refuses all but a single name",
    ("checkpoint_filesystem", "remove_entry"): "one entry of an anchored store folder: entry_name refuses all but a "
                                               "single name, so nothing outside the folder is reached",
    ("export_snapshot", "take"): "Windows-only cleanup of a partial copy left by a failed CopyFile2 to a fresh target "
                                 "inside a newly allocated preflight scratch folder (checked by require_writable)",
    ("fab_browser_profile_allocation", "_clear_profile_directory"): "only entries enumerated in the checked Fab profile or "
        "its descriptor-relative descendants; each directory is opened without following links and checked by identity",
    ("fab_browser_profile", "ProfileLease._remove_profile"): "the two lease files inside the checked profile and "
        "the empty profile entry named by the exact lease in the held scratch directory",
    ("fab_browser_profile_allocation", "_replace_at"): "the pinned, exclusive metadata temporary and the fixed "
        "cleanup binding name in the checked private directory descriptor under the store lock",
    ("fab_browser_profile_allocation", "unlink_cleanup_binding"): "the fixed BINDING entry in the checked metadata "
        "descriptor under the account-store lock, after matching the cleanup row and the lease's recorded identity",
    ("goal_store", "GoalStore._write"): "unlinks only this call's own temporary, created O_CREAT|O_EXCL under a fresh "
                                        "uuid name; the save itself goes through owned_replace",
    ("headless_window_handover", "_publish_once"): "publishes hidden-handover-<32-hex> exclusively: Windows os.rename "
                                                   "never replaces, POSIX O_CREAT|O_EXCL target is unlinked only if "
                                                   "its single write failed/short, and temporary is this call's .tmp",
    ("headless_window_handover", "forget"): "unlinks only <state_directory>/hidden-handover-<32-hex> (32-hex session "
                                            "validated by path(), fixed at atexit registration); may have been written "
                                            "by the launcher or warden process",
    ("usage_meter", "UsageLedger._write"): "unlinks only this call's own temporary, created O_CREAT|O_EXCL under a "
                                           "fresh uuid name; the save itself goes through owned_replace",
    ("hidden_copy", "_unlink"): "the copy claim() made a moment ago when placing it failed, or the .blend1 backup "
                                "beside a copy discard() found on C's record",
    ("job_output_links", "replace_in_held_folder"): "moves between held directories onto the exclusive placeholder "
        "created by _move or into the fresh empty retirement directory created by _remove_posix_staging",
    ("job_recovery_read", "removal_proven"): "unlinks only this call's own probe, created O_CREAT|O_EXCL|O_NOFOLLOW "
                                             "under a fresh uuid name in the held staging descriptor a moment before; "
                                             "nothing a script made can carry that name",
    ("job_recovery_read", "_remove_posix_staging"): "moves the staging entry checked by dispose_staging into a fresh "
        "held sibling and checks the moved identity before removal. Rollback uses an exclusive rename",
    ("session_kept", "_copy_new"): "its target is a fresh name it created O_CREAT|O_EXCL itself (never an existing "
                                   "file), rewritten or removed only on failure",
}


class DestructiveSinksTests(unittest.TestCase):
    def setUp(self):
        self.modules = destructive_sinks.load()

    def test_every_reachable_destructive_call_goes_through_the_record_or_says_why(self):
        found = destructive_sinks.sinks(self.modules)
        unexplained = sorted({"%s.%s:%d %s (from %s)" % (module, qualname, line, call, "/".join(".".join(e)
                                                                                               for e in entries[:2]))
                              for module, qualname, line, call, guarded, entries in found
                              if not guarded and (module, qualname) not in ALLOWED})
        self.assertEqual(unexplained, [], "route these through owned_paths/owned_replace or list them with a reason")

    def test_every_allowed_entry_is_still_a_sink(self):
        reached = {(module, qualname) for module, qualname, *_ in destructive_sinks.sinks(self.modules)}
        self.assertEqual(sorted(set(ALLOWED) - reached), [], "listed but no longer reached: remove them")

    def test_the_reader_finds_the_entry_points_it_names(self):
        entries = destructive_sinks.entries(self.modules)
        # One of each kind it claims to read, so a change to how the add-on registers them can't empty the scope.
        self.assertIn(("job_render_child", "_end_all"), entries)              # atexit.register(name)
        self.assertIn(("library_fetch", "_unhold"), entries)                  # weakref.finalize(obj, name, ...)
        self.assertTrue(any(qualname.endswith(".close") for _m, qualname in entries))
        self.assertGreater(len(destructive_sinks.reachable(self.modules)), len(entries))

    def test_a_planted_sink_is_found(self):
        # The reader itself: a cleanup method that removes a folder named by its own state is reported.
        import ast
        module = destructive_sinks.Module.__new__(destructive_sinks.Module)
        module.name, module.imports, module.functions = "planted", {}, {}
        module.tree = ast.parse("import shutil\nclass Thing:\n    def close(self):\n"
                                "        shutil.rmtree(self.folder)\n")
        for node in module.tree.body:
            module._collect(node, "")
        found = destructive_sinks.sinks({"planted": module})
        self.assertEqual([(m, q, call, guarded) for m, q, _l, call, guarded, _e in found],
                         [("planted", "Thing.close", "shutil.rmtree", False)])


if __name__ == "__main__":
    unittest.main()
