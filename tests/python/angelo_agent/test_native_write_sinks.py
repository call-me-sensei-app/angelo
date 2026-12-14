# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every write, replace or removal Angelo's own code makes to a path from Python state is checked against C's facts
(guard piece 10, reviewer's sixth read MUST-A; doc/angelo/script_confinement.rst, "Angelo's own I/O").

**Scope: every function of the add-on** (``write_sinks`` says exactly what a sink is and how a target is classified):
an operator the person runs, a timer, a job's completion, an engine link's handler, a thread, an exit path. A target
from Python state (``state``) is checked in its function (``owned_paths.may_write``/``require_writable``/``owned``
naming it, which ask C: Angelo's private folders, what Angelo made, or a path vouched for at the person's own action),
or listed in ``ALLOWED`` with why it can't name a file of the person's. Runs outside Blender (ast only).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest

import destructive_sinks
import write_sinks

# Calls whose result is a folder of Angelo's or Blender's own, never a value a script can change in place.
FIXED_SOURCES = {
    "storage.data_directory": "Angelo's per-user data folder, from the platform's fixed location",
    "ui.state_directory": "Angelo's state folder, fixed at startup before any script",
    "ui.connection_directory": "Angelo's account store folder, fixed at startup before any script",
    "private_roots.scratch_root": "<data folder>/scratch, Angelo's own process and scratch folders",
    "bpy.utils.user_resource": "Blender's own per-user folders (C reads them from the build's fixed layout)",
    "bpy.utils.resource_path": "Blender's own install folders",
    "tempfile.gettempdir": "the process's temporary folder, fixed when Python starts",
    "Path.home": "the person's home folder, from the operating system",
    "os.path.expanduser": "the person's home folder, from the operating system",
    "shutil.which": "a program found on PATH (the environment, which no script changes) by the name given",
    "os.devnull": "the platform's null device, a constant of the os module",
    "bpy.app.binary_path": "the running Angelo's own program (BKE_appdir_program_path: set once at startup, read-only)",
    "app_launch.launcher": "the running Angelo's own program, or on Linux the launcher beside it in its install "
                           "folder, which a script cannot write (script_confinement_blender: the executable's folder)",
    "os.environ": "C's view of the process environment (bpy_angelo_guard_confine_environ.cc): a script can't change it",
}

# (module, qualname) -> why a sink in it is confined by construction: neither reported nor followed to callers.
_ANCHORED = ("one entry of a folder the checkpoint store anchored (a descriptor or handle opened without following "
             "a link, its root checked by C when anchored: checkpoint_filesystem._private_directory's "
             "require_writable); entry_name refuses all but a single name, so nothing outside it is reached")
CONTAINED = {**{("checkpoint_filesystem", name): _ANCHORED
                for name in ("_open_file", "_replace_file", "_unlink_file", "_write_json", "remove_entry",
                             "publish_new_file", "make_directory", "chmod_file", "touch_parent_directory")},
             ("files", "_open_child"): _ANCHORED.replace("the checkpoint store anchored", "the file tools opened"),
             ("context_folder_working", "remove_empty"): "an EMPTY child folder (os.rmdir) of one entry name in a "
                                                         "folder the working folder's walk holds open as a "
                                                         "descriptor, opened without following a link from the "
                                                         "working folder, whose opened root was judged against the "
                                                         "chat's working-folder grant in C (ReadOnlyFolder._granted); "
                                                         "only a folder that write made a moment earlier",
             ("exclusive_rename", "_made_in_place"): "a new folder of one entry name (create_directory's entry_name) "
                                                     "in a folder the caller holds open as a descriptor, anchored by "
                                                     "checkpoint_filesystem._private_directory (whose root C checks)",
             ("user_copies", "remove_tree.retry"): "shutil.rmtree's retry inside the tree remove_tree was given (that "
                                                   "path is checked at remove_tree's callers: it is a helper whose "
                                                   "parameter reaches rmtree): makes a failed entry owner-writable "
                                                   "and tries it again; links are never followed",
             ("engine_setup", "set_up"): "links only a render add-on found at the click (found(), detected again "
                                         "from Blender's and Angelo's add-on folders, never a row from state), into "
                                         "Blender's add-ons folder; on a failed setup it removes only the link it "
                                         "made a moment earlier in the same call",
             ("moved_state_notice", "mark_told"): "an empty marker of a fixed name (NOTE_SEEN) in Blender's config "
                                                  "folder: no content to plant",
             ("studio_agent", "_publish_export"): "a hard link into the workspace folder the export holds open "
                                                  "(anchored by checkpoint_filesystem._private_directory, whose "
                                                  "root C checks), never over an existing name",
             **{("job_output_links", name): "a rename between two folders the job's staging holds open "
                                            "(descriptors or handles opened without following a link down from the "
                                            "workspace root, which C checked when anchoring it: "
                                            "checkpoint_filesystem._private_directory), never over an existing name"
                for name in ("_move", "publish_entry")},
             ("shared_replace", "_windows_replace"): "the rename shared_replace.replace hands to its retries, after it "
                                                     "asked C about the target (require_writable)",
             ("win32_replace", "CheckedReplace.replace"): "the Fab registry's same-directory rename through "
                                                         "shared_replace.replace_checked, which checks the "
                                                         "exact native owner and asks C about the target",
             ("shared_replace", "remove.unlink"): "the removal shared_replace.remove hands to its retries, after it "
                                                  "asked C about the path (require_writable)",
             ("shared_replace", "publish_new.rename_new"): "the exclusive rename shared_replace.publish_new hands to "
                                                           "its retries, after it asked C about the target "
                                                           "(require_writable)"}

# (module, qualname) -> why its state target can't name a file of the person's.
_CARRY_OVER = ("the carry-over from an earlier Blender base: runs once, in the add-on's registration "
               "(version_carry_over.carry_over_on_startup, run only there), before the confinement is installed and "
               "before any script region (C's may_write answers yes then), on Blender's own folders; what its Mover "
               "holds never outlives that call, and the record it resumes from (<CONFIG>/angelo-carry-over.json) "
               "lies in Blender's config folder, a startup root no script can change, written only by this "
               "carry-over")
_OWN_DOCUMENT = ("saves the open document to its own path (Blender's: only a save changes it, and a script's save is "
                 "judged by the confinement), at the person's own request")
ALLOWED = {
    ("private_io", "_follow"): "walks a link's target without creation: a missing level is refused, so it makes "
                               "nothing; the mkdir the reader reaches is make_private_dir's own walk",
    ("private_io", "make_private_dir"): "makes only a proved path's missing levels, each inside a held, proved parent",
    ("private_io", "fab_directory"): "the Fab walk also checks the ACL of each held parent before creating a level. "
                                     "Creation callers supply the fixed scratch path or check owned_paths first.",
    ("linux_apps_menu", "register_async"): "upstream's freedesktop registration (freedesktop.py, run by the bundled "
                                           "Python) for the running Angelo's own program: it writes only the person's "
                                           "menu entry, icons and .blend association for this install, at the person's "
                                           "click on the setup card or for an entry whose folder is gone",
    ("pixel_art_ui", "CardActions.export"): ("the Pixel Art card's Export… opens the export's save browser "
                                             "(INVOKE_DEFAULT, no path): the file is the person's pick, which the "
                                             "operator checks itself (pixel_art_export.export, require_writable)"),
    ("garment_studio_ui", "Live.apply"): ("Garment Studio card's Export Pattern and Export Wrinkles buttons open "
                                          "save browsers (INVOKE_DEFAULT, no path): the chosen path is checked by "
                                          "each export operator itself (require_writable)"),
    ("cloth_refit_ui", "_invoke_op"): ("bpy.ops.angelo.cloth_refit_export saves in-scene Shape Keys, body shape-key "
                                       "drivers, and toggle/Mask setup on Blender objects; it takes no filesystem "
                                       "path and writes no file"),
    ("headless_window_lock", "ask"): "macOS's dialog to the person (osascript -e with the fixed DIALOG script, the "
                                     "translated question and the button names as its arguments): it writes no file "
                                     "and takes no path from the app or the agent",
    ("headless_window_busy", "_restart"): "starts the person's Angelo again with the program and arguments they "
                                          "launched it with (their own file included); writes nothing itself",
    ("headless_window", "HiddenWindow._prepare"): "appends the hidden app's output to ANGELO_HIDDEN_APP_LOG, a log "
                                                   "file the launcher's own environment names (a proof or a support "
                                                   "case), never a path from the app or the agent",
    # A hidden session's decisions (headless_window_handover): files in Angelo's own state folder named only from the
    # launcher's 32-hex session id and a 16-hex card id (refused otherwise, _hex), with their own temporaries.
    **{("headless_window_handover", name): "writes, links, renames or removes hidden-handover-<session> or "
                                           "hidden-decline-<session>-<card> in Angelo's state folder, named only from "
                                           "hex ids, never a path from the app or the agent"
       for name in ("_publish_once", "_write", "claim_end", "decide", "forget", "read_decline", "record_decline")},
    ("headless_window_launch", "start_warden"): "starts Angelo's own warden (this Angelo binary, its own module) "
                                                "for the hidden session it started; writes nothing itself",
    ("studio_assets_convert", "main"): "the converter child's entry (a Blender started with --python, where no "
                                       "script region begins, so C answers yes there): each .blend it writes is "
                                       "asked of C in the parent before the batch exists "
                                       "(studio_assets_host.convert_batch, p10c-4-export)",
    ("update_flow", "forget_note"): "removes only the Linux fallback's recovery note Angelo itself recorded "
                                    "(recovery.json, written before the hand-over) beside the installed app, and "
                                    "only once that app holds its release again",
    ("update_flow", "remove_previous"): "removes only <work>/previous.app or .<app>.previous-<n> beside the installed "
                                        "app (named by the installer, checked by name and place, never the app itself "
                                        "nor a link)",
    ("helpers_files", "save_version"): _OWN_DOCUMENT + " (Quick Helpers' Save Version), before its numbered copy "
                                       "(_publish)",
    ("helpers_files", "_versions_folder"): "creates Save Version's '<name> versions' directory beside the open "
                                           "working file and checks it is a real directory, never a symlink or "
                                           "junction (_folder_identity)",
    ("helpers_files", "publish_version"): "Save Version's numbered copy of the working file Blender just saved "
                                          "(verified against bpy.data.filepath and written inside the checked "
                                          "'<name> versions' folder via _publish)",
    ("helpers_files", "_publish"): "Save Version's numbered copy of what it saved, in the '<name> versions' folder "
                                   "beside the working file. The helper reserves its temporary name and publishes the "
                                   "numbered entry with an exclusive hard link",
    ("update_restart", "_save_file"): _OWN_DOCUMENT + " (Restart to update)",
    ("update_restart_save_as", "ANGELO_OT_restart_save_as.execute"): (
        "the person's own Save As before Restart to update: the path they confirmed in the restart's own File "
        "Browser, unchanged (check() gives the name its extension before Blender's Overwrite warning, and execute "
        "refuses any other), written by Blender's Save As (wm.save_as_mainfile, judged by the native write guard)"),
    ("engine_link_agent", "save"): _OWN_DOCUMENT + " (the engine link's save before a hand-off)",
    ("download_folders", "root"): "the open document's own downloads folder (<document folder>/assets/downloads), "
                                  "or one under Blender's temporary folder for an unsaved document: named by "
                                  "Blender's document path (only a load or save changes it), never by Python state "
                                  "(the folder names are literals there); v200 owns these lines this round",
    ("fab_convert_child", "main"): "the Fab converter child's entry (a sandboxed Blender started with --python, no "
                                   "add-on and no script region, so C answers yes there): the result path is its "
                                   "parent's argument, in the work folder fab_convert made for it",
    ("providers", "CodexProvider._scoped_event"): "a turn's liveness clock (.touch() of the activity object), no file",
    ("providers", "ClaudeProvider._read"): "a turn's liveness clock (turn.activity.touch, chosen in "
                                           "_dispatch_turn_event), no file",
    ("engine_link_ui", "_open"): _OWN_DOCUMENT + " (the card's Save and open)",
    ("fab_browser_process", "BrowserProcess.__init__"): "starts the Fab browser only after fab_browser_launch."
                                                         "program_refusal admits that exact program: C's may_run, or "
                                                         "what no script can produce (Google's code signature on "
                                                         "macOS, Chromium's identity recorded before any script, a "
                                                         "root-only installation on Linux), then checks the running "
                                                         "leader (refuse_running); require_runnable alone refused "
                                                         "Chrome after any script (2.1.0's START_FAILED)",
    ("fab_browser_download_file", "CompletedFile.retire"): "unlinks one entry of the landing folder it opens itself and "
                                                           "checks by identity (owner token, device and inode), the "
                                                           "entry's own identity checked too",
    ("fab_browser_profile_allocation", "_clear_profile_directory"): "only entries enumerated through the checked profile "
        "descriptor; descendant directories are opened without following links and checked by identity",
    ("fab_browser_profile", "ProfileLease._remove_profile"): "the two lease entries in the checked profile and "
        "the empty profile entry in the held scratch directory, checked against the exact lease before rmdir",
    ("external_look", "AgentLooks._prune_views"): "deletes an app's own older viewport pictures: files the conversation's "
                                                  "reference store named when Angelo captured them for that app "
                                                  "(attached_image, its canonical folder), never a name from state",
    ("external_attach", "attach"): "a connected app's image attachments, decoded into a private folder this "
                                          "call makes itself (private_roots.TemporaryDirectory, never a name from state) on the main "
                                          "thread outside any script region, imported as the conversation's "
                                          "references and removed before it returns",
    ("worker_main", "main"): "the worker child's own private folder: made at its start from the parent's argument "
                             "(before any script region) and held only in main's locals, removed as it ends",
    ("settings_import", "undo"): "Undo of a settings import, at the person's click: only paths its manifest lists "
                                 "(written by the import into its backup folder, which scripts can read but never "
                                 "change) and only inside that manifest's destination roots, in one call",
    ("studio_assets_convert", "main.flush"): "the asset converter child, a plain script in a Blender with no "
                                             "confinement: the results path is its parent's argument",
    ("pycache_retention", "_run"): "bytecode-cache pruning's thread body: the folders startup computed from Blender's "
                                   "cache folder and Python's bytecode prefix (prune_stale_mirrors' reason)",
    ("data_migration", "migrate_legacy_data"): "the move of an earlier product's data folder: run once by "
                                               "migrate_on_startup in the add-on's registration, before any script "
                                               "region (C's may_write answers yes then), between fixed folders",
    ("state_migration", "migrate_state_folder"): "the move of an earlier state folder: run once by "
                                                 "migrate_on_startup in the add-on's registration, before any "
                                                 "script region, between Blender's own config folders",
    ("pycache_retention", "prune_stale_mirrors"): "bytecode-cache pruning: Blender's cache folder and Python's "
                                                  "bytecode prefix (fixed when the process started), computed at "
                                                  "startup and passed to its one thread; each tree it removes is "
                                                  "checked as a bytecode mirror first (is_bytecode_tree)",
    **{key: _CARRY_OVER for key in (
        ("carry_over_leave", "leave_behind"), ("carry_over_links", "finish_relink"), ("carry_over_links", "pin_links"),
        ("carry_over_moves", "Mover._split_unit"), ("carry_over_moves", "Mover.copy_across"),
        ("carry_over_moves", "Mover.keep"), ("carry_over_moves", "Mover.merge"),
        ("carry_over_moves", "Mover.merge_top"), ("carry_over_records", "write_json"),
        ("version_carry_over", "_carry_locked"), ("version_carry_over", "_drop_own_cache"),
        ("version_carry_over", "_renames"), ("version_carry_over", "write_record"))},
}

# (module, qualname, kind) -> exact call expression and the descriptor's authority.
REVIEWED_STATE_WRITES = {
    ("fab_browser_profile_allocation", "ProfileAllocation.create",
     "os.open via fab_browser_profile_allocation.ProfileAllocation.create_entry"):
        ("self.create_entry(fd, private_roots.OWNER)",
         "opens the fixed OWNER marker exclusively and without following links, in the adopted profile "
         "descriptor after checking the directory entry, leaf privacy and writable authority"),
    ("pixel_art_export_io", "_copy_previous", "os.utime"):
        ("os.utime(out.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))",
         "sets the times of the export's own recovery copy through the descriptor backup.prepare created exclusively "
         "for it (never a path), so a restored PNG keeps the prior times"),
    ("sibling_files", "_open_new", "os.open?flags"):
        ("os.open(name, flags, 384, dir_fd=parent)",   # 0o600 as ast.unparse writes it
         "creates the claimed absent entry relative to its parent folder, opened and checked against the identity the "
         "claim recorded (EntryChanged otherwise); the path is the person's pick that the export operator checked "
         "with owned_paths.require_writable (pixel_art_export.export)"),
    ("job_recovery_read", "dispose_staging",
     "os.replace via job_output_links.replace_in_held_folder via job_recovery_read._remove_posix_staging"):
        ("_remove_posix_staging(parent, name, held, metadata)",
         "moves a single staging entry checked against the held directory into a fresh empty sibling opened "
         "relative to the same held parent. Removal requires the moved entry to match the held staging identity"),
}

# (module, qualname, what) -> why dynamic dispatch there (write_sinks_dispatch: the reader can't follow it) reaches no
# write of a path from Python state.
_OPERATOR_ROW = ("an operator named by a row of Angelo's own menus or cards (its registry, never a script's text); a "
                 "Blender writer operator Angelo's package calls is checked by C at the operator call whatever its "
                 "name (v200's operator-call check, this round), and again at each file it writes when the path is "
                 "read from data while the job runs (render frames, movies, File Output nodes, caches and bakes: "
                 "BLI_angelo_writers.hh), and Angelo's own operators read their paths as state in their own bodies, "
                 "which this test reads")
DYNAMIC = {
    **{key: _OPERATOR_ROW for key in (
        ("chat_add_nav", "dispatch", "getattr(<computed>)()"), ("engine_status", "_call", "getattr(<computed>)()"),
        ("flow_menu", "_run", "getattr(<computed>)()"), ("flow_window", "act", "getattr(<computed>)()"),
        ("layout_after", "again.action", "getattr(<computed>)()"),
        # learn_ui's LearnCard.act dispatches its row's operator from a timer callback (``run``, in the card's
        # window): the same reason, but the reader does not follow timer callbacks, so it is not listed here.
        ("providers_page_external", "act", "getattr(<computed>)()"),
        ("providers_page_host", "_act", "getattr(<computed>)()"), ("studio", "click", "getattr(<computed>)()"),
        ("studio_input", "ANGELO_OT_studio_input.modal", "getattr(<computed>)()"),
        ("ui", "ANGELO_OT_approve.execute", "getattr(<computed>)()"))},
    ("helpers_files", "save_version", ".save_mainfile"): (
        "Quick Helpers' Save Version: bpy.ops.wm.save_mainfile on the working file; the callable is a parameter only "
        "so test_blender_helpers_data can inject a cancelled or partial save"),
    ("helpers_files", "_write_copy", ".save_as_mainfile"): (
        "Save Version's copy fallback: save_as_mainfile(copy=True) into a reserved temporary file in its own "
        "versions folder (checked not to be a link) when C's write_version_copy is absent or test_blender_helpers_data "
        "injects a cancelled or partial save_copy"),
    ("document_file_identity", "_native", "getattr(<computed>)()"):
        "a function of C's _angelo_saved module (saved_file and its siblings), which takes no path",
    ("fab_host", "human", "getattr(<computed>)()"): "a method of the Fab host by the name library_host gives "
                                                    "(its literal actions); the host's writes are read in its methods",
    ("fab_browser_profile", "ProfileStore._remember", "fab_browser_profile.ProfileStore._write_metadata"):
        "the registry writer callback checks the fixed metadata name and the held private store before opening a file",
    ("fab_browser_profile", "ProfileStore._prepare_registry_prune", "fab_browser_profile.ProfileStore._write_metadata"):
        "the retry uses that same registry writer under the account-store lock",
    ("script_confinement_hook", "build", "shutil.move"):
        "the stand-in's shutil.move wrapper calls CPython's own move with the caller's paths (made text for a confined "
        "caller); the move's own audit events judge both paths, the stand-in's only use outside the app",
    ("shared_replace", "replace_checked", ".replace"):
        "requires the exact CheckedReplace owner and checks the destination with require_writable before retrying",
    ("program_commit_scope", "CommitScope._delete", "getattr(<computed>)()"): "the C bridge's delete_* by a literal "
                                                                              "name: it removes Blender data, no file",
    ("team_token_store", "TokenVault._call.run", "getattr(<computed>)()"): "the token backend's read/write/delete/"
                                                                           "erase: the operating system's keychain, "
                                                                           "no file path",
    ("timer_resolution", "_call", "getattr(<computed>)()"): "winmm's timeBeginPeriod/timeEndPeriod: no file",
    ("worker_consent", "_arriving", "getattr(<computed>)()"): "a controller's check named by its callers' literals "
                                                              "(stop_arrived, consent_arriving): no file",
    ("worker_consent_lead", "_show", "getattr(<computed>)()"): "a controller's card update named by its callers' "
                                                               "literals (approval_sent, declined): no file",
    ("chat_workspace_notice", "offer", "getattr(save)"): "the chat Controller's own save (TranscriptRows.save, read in "
                                                         "its own body: the session's file in the state folder)",
    ("job_host", "_execute", "getattr(save)"): "the job store's own save (JobStore.save, read in its own body: its "
                                               "file in the job store's folder)",
    ("job_ui", "_keep_pending", ".save"): "the job store's own save handed to job_recovery.recover (JobStore.save, "
                                          "read in its own body)",
    ("job_ui", "_reconcile", ".save"): "the job store's own save handed to job_recovery.recover (JobStore.save, read "
                                       "in its own body)",
    ("pycache_retention", "schedule.start", "pycache_retention._run"): "bytecode-cache pruning's thread, given the "
                                                                       "folders startup computed (ALLOWED's "
                                                                       "prune_stale_mirrors reason)",
    ("script_confinement_hook", "build", "os.open"): "the confinement keeps the real os.open to call from its own "
                                                     "guard, which resolves a dir_fd's folder and refuses what C "
                                                     "refuses",
}


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(scope):
    """The nodes evaluated in ``scope`` itself: a nested function's or class's name, decorators, defaults and bases
    are its enclosing scope's; its parameters and body are its own (Python's scoping, comprehensions aside)."""
    if isinstance(scope, ast.Module):
        stack = list(scope.body)
    elif isinstance(scope, ast.ClassDef):
        stack = list(scope.body)
    else:
        arguments = scope.args
        stack = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs,
                 *[arg for arg in (arguments.vararg, arguments.kwarg) if arg]]
        stack += scope.body if isinstance(scope.body, list) else [scope.body]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, _SCOPES):
            stack += list(node.decorator_list) if hasattr(node, "decorator_list") else []
            if isinstance(node, ast.ClassDef):
                stack += [*node.bases, *node.keywords]
            else:
                stack += [*node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]]
            continue
        stack.extend(ast.iter_child_nodes(node))


def _binds(nodes):
    bound = set()
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            bound.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.Nonlocal):
            bound.update(node.names)
    return bound


def unbound_names(tree):
    """``(line, name)`` of every name ``tree`` loads that no scope it can see binds (an import, an assignment, a
    definition, a parameter, an exception or match name, a global) and that is no builtin: a guard written without
    its import passes the sink reader by name, then raises ``NameError`` at the write it was meant to check. Scoped
    as Python is: a name another function imports or assigns is not this one's (attachment_folder._complete used
    attachment_file, which only _run imported, 2026-11-26), and a class body's names are not its methods'."""
    import builtins
    names = set(dir(builtins)) | {"__file__", "__name__", "__path__", "__spec__", "__package__", "__loader__"}
    names |= {name for node in ast.walk(tree) if isinstance(node, ast.Global) for name in node.names}
    found = set()

    def visit(scope, visible):
        nodes = list(_own_nodes(scope))
        own = _binds(nodes)
        seen = visible | own
        found.update((node.lineno, node.id) for node in nodes
                     if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in seen)
        inner = visible if isinstance(scope, ast.ClassDef) else seen   # A class body is no enclosing scope.
        for node in nodes:
            if isinstance(node, _SCOPES):
                visit(node, inner)

    visit(tree, names)
    return sorted(found)


def _analysis():
    return write_sinks.Analysis().run(set(FIXED_SOURCES), set(CONTAINED))


class WriteSinksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sinks = _analysis()
        cls.reviewed_writes = set()
        for (module, qualname, kind), (expression, _) in REVIEWED_STATE_WRITES.items():
            source = destructive_sinks.Module(write_sinks.ADDON / (module + ".py"))
            calls = [node for node in ast.walk(source.functions[qualname])
                     if isinstance(node, ast.Call) and ast.unparse(node) == expression]
            if len(calls) == 1:
                cls.reviewed_writes.add((module, qualname, calls[0].lineno, kind))

    def test_every_state_target_is_checked_by_c_or_says_why(self):
        unexplained = sorted({"%s.%s:%d %s" % (module, qualname, line, kind)
                              for module, qualname, line, kind, cls, guarded in self.sinks
                              if cls == "state" and not guarded and (module, qualname) not in ALLOWED
                              and (module, qualname, line, kind) not in self.reviewed_writes
                              and not kind.startswith("dynamic:")})
        self.assertEqual(unexplained, [], "%d writes from Python state: check them with owned_paths.require_writable "
                                          "(vouch where the path enters) or list them with a reason" % len(unexplained))

    def test_every_allowed_entry_is_still_a_sink(self):
        reached = {(module, qualname) for module, qualname, *_ in self.sinks}
        self.assertEqual(sorted(set(ALLOWED) - reached), [], "listed but no longer a sink: remove them")
        state = {(module, qualname, line, kind) for module, qualname, line, kind, cls, guarded in self.sinks
                 if cls == "state" and not guarded}
        self.assertEqual(len(self.reviewed_writes), len(REVIEWED_STATE_WRITES), "reviewed calls must be unique")
        self.assertEqual(sorted(self.reviewed_writes - state), [], "remove obsolete reviewed writes")

    def test_no_dynamic_dispatch_onto_a_sink_unless_listed(self):
        found = {(module, qualname, kind[len("dynamic:"):]) for module, qualname, _line, kind, *_ in self.sinks
                 if kind.startswith("dynamic:")}
        self.assertEqual(sorted(found - set(DYNAMIC)), [], "a sink reached through a callable the reader can't follow: "
                                                           "call it directly, or list it in DYNAMIC with why")
        self.assertEqual(sorted(set(DYNAMIC) - found), [], "listed but no longer dynamic: remove them")

    def test_the_reviewers_case_is_checked_by_c(self):
        # engine_link_import (reviewer's sixth read): the working .blend named by the asset object it was given is a
        # sink the reader finds, and its function asks C first.
        found = [(q, k, guarded) for m, q, _l, k, cls, guarded in self.sinks
                 if m == "engine_link_import" and cls in ("param", "state")]
        self.assertTrue(found and all(guarded for _q, _k, guarded in found), found)

    def test_every_name_a_module_loads_is_bound(self):
        # p10f (Linux, 0ebc1e0239c): worker_queue._remove_folder's guard had no import; taking a queued part back and
        # a document replaced mid-run both raised NameError (test_blender_parallel_lead, _scene_switch).
        found = []
        for path in sorted(write_sinks.ADDON.rglob("*.py")):
            found += ["%s:%d %s" % (path.relative_to(write_sinks.ADDON), line, name)
                      for line, name in unbound_names(ast.parse(path.read_text(encoding="utf-8")))]
        self.assertEqual(found, [])
        self.assertEqual(unbound_names(ast.parse("def f(p):\n    owned_paths.require_writable(p)\n")),
                         [(2, "owned_paths")])
        # A name only another function binds is unbound here; enclosing functions' and the module's are bound; a
        # class body's are not its methods'; a nested function's defaults are its enclosing scope's.
        self.assertEqual(unbound_names(ast.parse(
            "def a():\n    from . import x\n    return x\n\ndef b():\n    return x.y\n")), [(6, "x")])
        self.assertEqual(unbound_names(ast.parse(
            "import m\ndef a(p):\n    q = 1\n    def b(r=q):\n        return m, p, q, r\n    return b\n")), [])
        self.assertEqual(unbound_names(ast.parse(
            "class C:\n    k = 1\n    def f(self):\n        return k\n")), [(4, "k")])
        self.assertEqual(unbound_names(ast.parse("def f():\n    global g\n    g = 1\n\ndef h():\n    return g\n")), [])

    def test_a_planted_sink_is_found_and_a_guard_clears_it(self):
        def analyse(source):
            module = destructive_sinks.Module.__new__(destructive_sinks.Module)
            module.name, module.imports, module.functions = "planted", {}, {}
            module.tree = ast.parse(source)
            for node in module.tree.body:
                module._collect(node, "")
            return [(q, k, cls, guarded) for _m, q, _l, k, cls, guarded in
                    write_sinks.Analysis(modules={"planted": module}).run()]
        self.assertEqual(analyse("class Thing:\n    def save(self):\n        open(self.path, 'w').write('x')\n"),
                         [("Thing.save", "open:w", "state", False)])
        self.assertEqual(analyse("import owned_paths\nclass Thing:\n    def save(self):\n"
                                 "        owned_paths.require_writable(self.path)\n"
                                 "        open(self.path, 'w').write('x')\n"),
                         [("Thing.save", "open:w", "state", True)])
        self.assertEqual(analyse("import os\ndef write(path):\n    os.replace(path + '.new', path)\n"
                                 "def caller(thing):\n    write(thing.target)\n"),
                         [("caller", "os.replace via planted.write", "state", False),
                          ("write", "os.replace", "param", False)])
        self.assertEqual(analyse("FOLDER = '/x'\nimport os\ndef clear():\n    os.unlink(os.path.join(FOLDER, 'a'))\n"),
                         [("clear", "os.unlink", "fixed", False)])
        self.assertEqual(analyse("import os, uuid\nFOLDER = '/x'\ndef save():\n"
                                 "    temporary = os.path.join(FOLDER, str(uuid.uuid4()))\n    os.unlink(temporary)\n"),
                         [("save", "os.unlink", "created", False)])
        # A program started through a helper whose argv is a local list: only argv[0] is the program; the other
        # arguments, from Python state, are not (and one report key never takes whichever entry a set put last).
        helper = ("import subprocess\ndef pack(binary, source):\n    command = [binary, '-i', source]\n"
                  "    subprocess.run(command)\n")
        self.assertEqual(analyse(helper + "class Thing:\n    def go(self):\n        pack('/bin/x', self.path)\n"),
                         [("Thing.go", "run:subprocess.run via planted.pack", "fixed", False),
                          ("pack", "run:subprocess.run", "param", False)])
        self.assertEqual(analyse(helper + "class Thing:\n    def go(self):\n        pack(self.tool, '/x')\n"),
                         [("Thing.go", "run:subprocess.run via planted.pack", "state", False),
                          ("pack", "run:subprocess.run", "param", False)])
        # A fresh name in a folder from Python state is still a new file there (p10c-4's design point b).
        self.assertEqual(analyse("import os, uuid\nclass Thing:\n    def save(self):\n"
                                 "        temporary = self.path + str(uuid.uuid4())\n        os.unlink(temporary)\n"),
                         [("Thing.save", "os.unlink", "state", False)])


if __name__ == "__main__":
    unittest.main()
