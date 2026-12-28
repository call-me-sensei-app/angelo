Agent scripts run confined
==========================

While any agent script runs, Angelo checks what it does at run time (not by reading the script's text) and refuses
the actions listed under "What a confined script is refused". This covers every tool that runs a script
(``angelo_execute_python``, a worker's script) and every review mode, Always allow scripts and Trust scripts for this
chat included. The checks leave some routes open; the first section names each of them.

The confinement is checks inside one process, not process isolation: an agent script runs in Blender's own process,
next to Angelo, and the provider keys and tokens Angelo has loaded live in that same process ("Secrets Angelo holds
in memory", below). Running scripts in a separate process is the remedy for that, planned for a later release.

The maintainer's rulings:

* 2026-11-14: "close it fully".
* 2026-11-15: "C guard in 2.0.0", and "Deny network to scripts".

The operator and authority side is :doc:`grant_operators`; this document is the runtime side.

What agent scripts can still reach
----------------------------------

Every place Angelo offers to run agent scripts without asking (the script card's Allow for this session and Always
allow, Trust scripts for this chat, the Always allow scripts switch in Preferences and in AI Providers) says that
scripts run with your access and links here. An agent script can reach:

* **Your scene, and files your later writes make or remove.** A script reads and changes the open scene.
  Changes the guard cannot tag can steer your later render, bake, save or delete. The routes are listed under
  "Known limits in 2.0.0".
* **Files other apps run or read.** After you connect an AI app, a script can rewrite that app's MCP settings file;
  an engine asset Angelo opened for its editor can be overwritten the same way.
* **Your documents, with no Angelo window open.** When an external app has Angelo run a script headless, the script
  can write over your original document and Angelo's working copy through Blender's own writers.
* **Secrets Angelo holds in memory.** A script can read a provider key or token Angelo has loaded and return it: it
  reaches the model provider as the tool result. Refusing the network does not stop this.
* **Angelo's own running state, until it restarts.** A script can change objects Angelo and installed add-ons hold in memory, so Angelo
  can misbehave or show wrong state until it restarts, and aim one of Angelo's own writes at another file in a folder
  Angelo made ("What is not covered" lists how).
* **Audio servers on Linux.** Opening sound can make the audio library start a JACK or PulseAudio server.
* **Some private folders, in another spelling.** Angelo compares a private folder's name by its spelling, with
  letter case folded for ASCII letters only (exactly on Linux), and by the folder's identity when it existed as
  Angelo named it. A folder Angelo names before it is made, such as a job's staging folder, can be reached under
  another spelling the file system takes as the same name.
* **Network shares, through a path.** With Strict script protection off (the default), a script's lookup of a share
  nobody connected (``os.stat``, ``os.path.exists``), or of a folder under ``/net``, connects to it, and so does an
  open through a link already in a readable folder whose target is such a share; a name Angelo loads later from data
  a script set does the same. Turn on Strict script protection to refuse the lookups and the links.

Every limit below names the route it falls under, or why it is not one. So allow scripts only as you would run them yourself. Everything below describes how the checks work and what they
refuse; "What is not covered" and "Known limits in 2.0.0" describe each limit in detail.

How it works
------------

The confinement lives in C, in ``_bpy._angelo_guard``, next to the authority lane's ledger
(``source/blender/python/intern/bpy_angelo_guard*.cc``). Python code that runs in the same interpreter can rewrite
any Python object: module names, closure cells, ``__globals__``, instance attributes. So nothing the confinement
decides with lives in Python.

* **The audit hook** (PEP 578) is a C callback (``bpy_angelo_guard_confine_hook.cc``), registered with
  ``PySys_AddAuditHook`` before Python starts (``BPY_python_start``). It can never be removed.
  * Until the first agent script runs in a process, it returns after one comparison per event.
  * After that, only the events it judges are looked up and checked: files, programs, native code, the network,
    introspection, thread starts and changes to installed classes.
* **Confined is the thread's state, held in C.** A thread is confined in any of these cases:
  * its ``thread_local`` depth is above zero: inside ``run_confined``, inside a trampoline, or in a job a confined
    thread started;
  * it ran a script outside ``run_confined`` (fail closed);
  * a C walk of its frames finds agent code. That is code compiled under ``<angelo-reviewed-script>`` or
    ``<bpy driver>``, or code a confined thread compiled or ran, tainted by object (``builtins.compile`` is
    wrapped, and the ``exec`` event taints what runs), never by a file name the script picks
    (``bpy_angelo_guard_confine_provenance``). The taint table is held in C, by weak reference.
* **Code can't be made to look installed.** While confined, ``compile`` under a ``<frozen …>`` name is refused,
  and under an installed file's name only the import system's own compile of that file's exact bytes passes.
  ``code.replace``/``CodeType`` keep an agent name, or change an installed name only from installed code
  (``types.coroutine``). ``marshal.loads`` and ``_imp._fix_co_filename`` run only inside importlib's own bytecode
  loader (its code object held in C), on an installed ``.pyc``'s exact bytes or beside a module that is not
  installed, and in ``_imp.get_frozen_object`` for a module Python ships frozen (its bytes compiled into the binary:
  ``runpy``, ``zipimport``, ``os``; bytes a caller passes stay judged). While confined, ``_fix_co_filename`` refuses a
  tree whose nested code carries a name other than its root's (the compiler never makes one; GUARD).
* **Regions and provenance.** A confined stretch of a thread (``run_confined``, a trampoline, a confined work item,
  a confining descriptor) is a region (``bpy_angelo_guard_confine_region``). While one runs, the object allocator
  records every block that thread allocates (``bpy_angelo_guard_confine_record``), and with it who made it: the
  script's own code (the innermost Python code running was agent code) or installed code, on the script's behalf or
  not. Both are facts C holds, read from the thread's frame chain without running Python; where a block was
  allocated more than once in a region, its latest allocation (the object living there) decides. When the outermost region
  ends, still confined, what it made and left alive is made safe ("Work that outlives the script"). A self-test at
  install proves the object layout this relies on; if it fails, no script runs. If the frame chain can't be read,
  everything a region made counts as the script's.
* **Running a script** (``run_confined(source, filename, globals, call_id, compiler)``):
  * The text is digested in C (SHA-256, ``bpy_angelo_guard_sha256``).
  * It runs only when the authority admits that exact text for that call (``BPY_angelo_guard_authority_admits``:
    an approval ticket or a standing consent held in C).
  * It is compiled by Angelo's own compiler (the parent-inverse rewrite), registered once at install and checked
    by identity in C (``set_compiler``), or in C; then run confined.
  * Still confined, the executor's read-back turns the result into plain data (``finish``), the namespace is
    cleared and its garbage collected. Angelo never touches a script's object after the script.
  * While it runs, C journals every change to a watched module namespace (dict watchers,
    ``bpy_angelo_guard_confine_journal``). After it, the journal is undone and the sweep puts back or confines
    what the script left elsewhere ("Work that outlives the script" below). Both sweeps are Angelo's functions,
    held only by C.
  * A run from inside agent code is refused.
* **The module exposes no state.** ``_bpy._angelo_guard`` holds only functions, two types (``ScriptConfined``,
  ``Deferred``) and constant strings.
  * Its type refuses ``setattr`` and ``delattr``, and its ``__dict__`` is a copy.
  * Every attribute is served from a C-held copy, so ``types.ModuleType.__setattr__`` or a ``__dict__`` write
    changes nothing Angelo calls.
  * Both types are immutable.
  * ``test_blender_confinement_attacks`` walks ``dir()`` and ``__dict__`` and tries every way to change them.
* **One signal.** These read ``confined()`` first:
  * ``grant_guard.script_running()`` (operators, widening settings);
  * ``grant_guard.inside_agent_code()`` (the entries);
  * the authority's ticket minting.
* **The Python stand-in.** ``script_confinement_hook`` uses resolved paths and the generic ``STARTUP`` reason for
  registered startup places. It runs where ``_bpy._angelo_guard`` is absent and its closures can be walked. Its
  work-folder rule and inner rules mirror C's (``write_roots_standin``, :doc:`write_roots`). C adds file
  identities, operation-aware moves and Blender's tagged writers. The native verdict and writer tests require the
  compiled guard.

What a confined script is refused
---------------------------------

Each refusal raises ``ScriptConfined`` (a ``PermissionError``) inside the script, reading "reason (what)", with
``reason`` and ``what`` on the exception. The agent reads the English. The person's interface shows the reason
translated (``activity_text.friendly_error``; every catalogue has it):

* "An agent script can't open Angelo's private settings, keys, approvals or connection records."
* "An agent script can't change what Angelo loads at startup."
* "An agent script can't change files your system, your shells or other programs run on their own."
* "An agent script can't start other programs. Ask the person to run it, or to approve it as its own step outside
  the script."
* "An agent script can't load native code."
* "An agent script can't use the network. Downloads go through Angelo's download tool." (Bundled ffmpeg makes
  no connection of its own: every FFmpeg open allows only the ``file`` protocol.)
* "An agent script can't change files Angelo's tools saved for it to read. Write a copy somewhere else."
* "An agent script can't make code run when a file opens."
* "An agent script can't change how Angelo checks scripts."
* "An agent script can't run this operator: it opens another program, installs code or saves preferences."
* "An agent script can't change Preferences. Ask the person to change them."
* "An agent script can't write a driver expression that runs Python. A simple expression (math on the driver's
  variables) works."
* "An agent script can't set a style module: its Python runs when the scene renders."
* "An agent script can't change how Angelo's process runs: its limits, priority, identity or what runs at fork."
* "An agent script can't open this file or folder: a deny-read rule (yours or your organization's) covers it."
* "Not while an agent script is running: only your own click in Angelo can do this." (a grant)

A private-file refusal whose path is a chat attachment's own copy (``<state>/references/<chat>/<id>.<ext>``) is said
as what it is (2.2.0, ``attachment_refusal``): "An agent script can't open the chat's own copy of an attached file
(reference <id>). Call angelo_attachment_file ...", without the private path, in the script's error, printed output
and returned value, and so is the chat's private copies folder (``<state>/attachment-copies``); the person reads "A
script tried to open an attached file where Angelo keeps it. The agent asks Angelo to bring attachments into the scene
instead." The file stays refused: the route is Angelo's own import of the file into the scene, a packed image or
imported objects (:doc:`agent_chat`, "Using an attachment in the scene"), never a wider confinement and never a file
handed to a script.

1. **Angelo's private folders, for reading and writing alike.** These are every folder in ``private_roots``' registry:
   the state folder, the account store, native CLI profiles and runtime homes, and the worker, headless and scratch
   families. They hold Always allow scripts, approvals and trust lists, external-app clients, keys and access,
   endpoint and local-model records, audit files and chats.

   These routes to a file are checked (what is not is listed under "What is not covered"):

   * Python's ``open``, ``os`` and ``shutil`` operations, ``sqlite3``'s own file and ``glob``;
   * a descriptor Angelo already holds open: ``os.read``, ``write``, ``pread``, ``sendfile``, ``splice``,
     ``ftruncate`` and their siblings are wrapped in C and judge the file the descriptor has open (a socket's is
     the network);
   * the native file entry points of modules loaded before any script: ``_cycles.osl_compile`` and ``maketx``
     (each path as Cycles reads and writes it, ``maketx``'s cache folders included) and ``blf.load`` judge their
     paths, ``ssl.SSLContext``'s certificate loaders too; ``faulthandler``'s writers are refused, and so are
     ``_cycles.denoise`` and ``merge`` whatever their paths, because each writes through a temporary file it makes
     beside the path it is given and renames onto it, so no path judged before the call decides where the write
     lands (Cycles' Denoise Animation and Merge Images operators, run from the interface, are unaffected);
   * Windows' raw handles: ``_winapi.CreateFile`` is judged as a write (``ReadFile`` reads its handle with no
     descriptor to judge), ``_overlapped.ConnectPipe`` (any local service's named pipe) and
     ``_winapi.CreateNamedPipe`` are refused, and ``winsound`` (``PlaySound`` reads any file) is refused on import;
     a pipe the process makes for itself (``multiprocessing.connection.Pipe``, every pool's change notifier) is
     judged by its arguments, whoever calls: a fresh name (``FILE_FLAG_FIRST_PIPE_INSTANCE``) in the local
     namespace (``\\.\pipe\``), one instance, and one ``CreateFile`` of exactly that name by the same thread;
     a remote or ``\\?\UNC\`` name, a listener for other processes and a pipe that already exists stay refused;
   * a named semaphore a confined thread makes (a thread pool's lock) is unlinked at once, as under the fork start
     method (``script_confinement_blender.unshared_semaphores``), so it never registers with ``multiprocessing``'s
     resource tracker, a helper process (where the default start method is spawn: macOS); no helper process starts
     for confined code, and a process pool stays refused;
   * SQLite: no database can be attached to a confined thread's connection (``ATTACH``, ``VACUUM INTO``), its
     ``setlimit`` is refused, a ``vfs=`` name and extension loading are refused;
   * the pipeline libraries (USD, OpenImageIO, OpenVDB, MaterialX, OpenColorIO, OpenEXR, OpenTimelineIO, OSL
     queries, Audaspace, Mantaflow) at every file entry point, and USD's own composition through a confined asset
     resolver (:doc:`script_confinement_pipeline`);
   * modules with no file entry point to judge (``NATIVE_FILE_MODULES``: dbm, readline, Tk, curses, the
     subinterpreter modules and ``_lsprof``) are refused on import, however they are imported; an extension under
     whatever name (by the last name it is initialized by, or its file: ``x._dbm`` is ``_dbm``), a pure-Python
     module by its full name (the bundled ``_pyrepl.readline`` is not ``readline``);
   * ``mmap`` of a descriptor, and ``os.open`` with a folder descriptor (wrapped in C, because the event does not
     carry it);
   * Blender's own file operations (``BLI_open``, ``BLI_fopen``, ``BLI_gzopen``, rename, delete, copy, touch and
     folder creation, through ``BLI_fileops_gate_set``) and image saves (``IMB_save_image``);
   * every RNA file or folder path a confined script sets or passes to an RNA function: a text's or image's file,
     the render output, a cache folder, ``bpy.data.libraries.write``. Blender's own writers are covered by the path
     they will use;
   * every path property of a confined operator call, a file browser's name list joined to its folder, and the
     file ``text.save``, ``image.save`` and a still or animation render write from context.

   The file gate requires a ``BLI_FileOperation`` and mode at each call. Direct image, movie and proxy output
   supply ``CreateFile`` and ``0666``. Sequencer input supplies ``Read`` and zero. Blender's stream and
   descriptor operations derive their intent from the flags and use the creation or copy mode where applicable.

   Paths are resolved as the system resolves them, then compared by key and by folder identity
   (``bpy_angelo_guard_confine_paths``, with its gtest):

   * through links, junctions and ``..``;
   * a relative path against the working folder or a descriptor's folder;
   * ``/dev/fd/N`` and ``/proc/self/fd/N`` as the file that descriptor has open;
   * 8.3 names through the Windows final path;
   * case on macOS and Windows.

   A path that can't be resolved is refused. A new link into or above a private folder is refused.

   **A script makes no link.** What Angelo's own code later writes through a link lands where it points (a junction
   or symbolic link in a folder Angelo writes, aimed at the person's Documents), so confined code makes none: a
   symbolic link or junction anywhere (``os.symlink``, ``_winapi.CreateJunction``, and what calls them, such as
   ``shutil.copytree(symlinks=True)`` or a tar member), and no hard link to, or move of, something that is itself a
   link (``os.link``, ``os.rename``/``os.replace``, ``shutil.move``). Links the person made are read as before. On
   Windows, C's write record resolves a path through ``bpy_angelo_guard_confine_winpath`` (with its gtest): its final
   spelling from the longest prefix that exists, opened without following its last component, and whether a name
   surrogate reparse point (a junction, mount point, symbolic or WSL link; not a OneDrive placeholder) lies on the
   way.

   **A script moves no protected folder.** A script can't move or rename a folder that holds, at any depth, one of
   Angelo's private folders or private family folders, a startup folder or a folder of files Angelo's tools saved,
   nor, inside a chat's own folder, a folder holding one with a private name (a native CLI profile's). The
   registered folders are recognized by their identity too, however the path is spelled and wherever Angelo's own
   code moved them; a private name counts where it is private, below a chat's own folder. This covers Python's moves
   (``os.rename``, ``os.replace``, ``shutil.move``, ``pathlib``), Blender's own and moving to the trash.
   A move onto a destination that would contain a registered startup or tool-output place is refused even if
   that destination is missing. ``shutil.move`` checks the source's basename inside an existing destination
   directory before its rename or copy fallback. Blender's ``BLI_rename``, ``BLI_rename_overwrite`` and
   ``BLI_path_move`` pass the paths they will use to the same preflight. A Git checkout or package project
   can move intact with its conventional startup names. The walk refuses a descendant that would acquire a
   startup name at the effective destination. The startup entries themselves stay held and the trash route
   still checks the names it carries. A move also checks independently registered folders and Git targets owned
   from outside the moved tree. A confined move carrying conventional startup entries uses a single
   filesystem rename. Both ``shutil.move`` and Blender's native mover return a rename failure before any
   destination copy. This applies to distinct devices and to separate mounts that report the same device.
   Moving a protected folder itself, or anything inside one, is refused as a write there. A protected folder's
   name keeps protecting its path for the rest of the session even if the folder is removed, so the folder above
   it stays where it is until Angelo restarts; a background job's staging folder is protected only while it is
   registered with the confinement.

   **Each chat's own folder is open to that chat's scripts alone.** A chat whose document is unsaved works in
   ``<state>/workspaces/<chat id>`` (``chat_workspace``), inside the private state folder. ``run_confined`` is asked
   about ``<chat id>/<call id>``, the key the authority admitted, and C parses the chat id from it (a canonical
   lower-case UUID; anything else runs for no chat), interns it as a small handle and runs the region for that chat
   (``RunChat``, ``bpy_angelo_guard_confine_chats.cc``). ``Folders::judge`` then treats
   ``<registered parent>/<run chat>`` as open for that thread only (``Folders::chat_parents``, registered by
   ``add_chat_workspaces``: add-only, refused while confined, at install and at each chat's load). Every other
   chat's folder, the folder every chat shared before 2.2.0 and the parent itself stay inside the private state
   folder, so another chat's script, an outside app's approved script (its conversation is a chat like any other) and
   a parallel worker's script can't read, list, write, copy, move into or link to them. No folder is open to every
   region any more: the process-wide open root (``add_open_roots``, ``script_confinement.open_folder``) is gone. Inside
   a chat's own folder, these stay private:

   * a private folder at or inside it;
   * a temporary-folder family;
   * a folder below it named like a native CLI profile (``claude-profile``, ``codex-profile``).

   Only the folder's own spelling opens it: another spelling of it is judged as the private folder, so it fails
   closed. Writes also have to pass item 2. A chat's folder is a root itself for the record (``Folders::compactable``):
   it is never recorded whole.

   **The chat comes from the code that runs, never from the thread alone** (the break-it of 20b6e6f205f, MUST-1).
   Every agent code object keeps the chat whose code made it (``code_chats``, beside ``counted_codes`` in
   ``bpy_angelo_guard_confine.cc``): a script's whole tree gets the chat its call key names, and code agent code makes
   later (``compile``, ``exec`` of text, ``code.replace``, a module it wrote and imports) gets the chat of the code
   making it. A chat's folder opens only while every agent frame on the thread's stack is that chat's
   (``frames_belong``, asked only when a path falls in the run chat's own folder). So code of chat A that runs inside
   chat B's region (a finalizer the garbage collector runs there, a ``__repr__``, ``__eq__`` or ``__hash__`` a
   dictionary probe calls, a node's ``update``, a render engine's ``render``, an operator A re-registered and B calls,
   a generator A left) never opens B's folder, and work B puts into A's live thread (an idle ``ThreadPoolExecutor``
   worker, an ``asyncio`` loop) never opens A's. Code with no record (a driver's, code whose count failed) is no chat's:
   it opens none. An operator a script calls runs with the GIL released; whether foreign agent code was on the stack is
   read when the call begins (``BPY_angelo_guard_hold``) and holds for the call.

   What a region leaves keeps its chat and never borrows another's (``run_chat_for``): a trampoline (``Deferred``: a
   timer, a handler, a thread's function), a ``WorkItem`` and a class attribute (``ConfinedAttr``: a class's methods,
   dunders, properties and destructor) capture the chat their maker's code ran for (``code_run_chat``) and run for it
   at the top of a thread (a method of a class a script made, called later outside any region, keeps its own chat's
   folder); called inside another region they run for that region's chat only when it is the same chat, else
   for none (chat A's handler fired inside chat B's region fails closed: it runs, without either folder). A
   window-manager job a confined thread starts carries it too (``BPY_angelo_guard_thread_depth``: ``1 + 2 x
   handle``), so a render or bake a script starts writes its chat's folder and no other; a writer's job keeps it
   (``angelo_writers::Job::chat``), and a path a script set into data leads into that chat's own folder only, from any
   of the job's threads ("Writers that read their path from data"). Agent code that runs outside any region (depth
   zero, found by the stack test) runs for no chat. ``run_chat()`` and ``chat_workspace()`` are refused to agent code.
   A path visible in shared Blender data can include a chat id. Even with that path, opening the folder requires
   a live region for that chat. The Python stand-in gives only the
   run's own thread the folder (``run_chat``); what a script leaves gets none.

   The folder goes with its chat: Delete first retires the chat in C (``retire_chat``: what its scripts left, a timer,
   a thread or a job, runs for no chat from then on, so nothing re-creates the folder; a restored chat runs under a
   new handle), then normally moves the folder into Recently Deleted with the chat (``conversations._parts``).
   Before the move, Blender's external path iterator (``bpy.utils.blend_paths``) checks the open document, including
   images, media, linked libraries and cache folders. Delete records a permanent keep for a linked workspace when
   the open document has a saved project path outside Angelo's private state. That keep is global to the workspace
   and permanent, even for a link that exists only in unsaved changes to the open project. This can retain files
   longer than the saved project needs them. An unsaved document holds the folder at its original path while it
   links it. Delete tells the person when that folder will move later. A successful Save, Save As or Save Copy
   also records the saved dependencies. A save from a script captures the paths in
   memory in the handler. Angelo's main-thread pump writes the keeps on its next unconfined tick, even if the open
   document changed in the meantime. Delete and settle drain the same queue before moving or purging folders.
   A snapshot leaves the queue after its keep operation returns. Each snapshot is flushed on its own: one that
   fails stays queued, is logged once and never stops the other snapshots, the pump's dispatch or shutdown. Delete
   and settle try every snapshot and then fail closed; Delete shows its usual failure banner, which points to the
   system console for the details.
   Shutdown retries each previously unwritten keep record on its own.
   The record keeps the folder at its original path after the saved project closes, the chat is deleted and its
   entry expires. Save Copy checks the live project paths and local relative paths that could resolve beside the
   copy. Startup files, private snapshots and recovery saves skip the record.

   A person's save skips path enumeration when there are no candidate workspace folders. Save matches dependencies
   as text against the workspace parent and the alias recorded when it was registered. This works with a state
   folder on a share. Delete and settle check all paths lexically, including the registered alias, before trying any
   local alias resolution for a workspace miss. The fallback skips names the guard classifies as remote, including
   paths under an automounter. It binds the native classifier once and caches the resolved names for the current
   document and dependency list. The first miss after a document change can resolve every local dependency.
   A host timing test exercises this cold check with 10,000 local paths and checks that the next query reuses it.
   A failed lookup holds the folder conservatively until that cache is invalidated. An otherwise local spelling
   can still follow a link to a remote mount. Unregistered spellings such as macOS firmlinks, Windows short (8.3)
   paths and ``subst`` drives, and a person's symlink can be missed at save. An open project can get a keep at
   Delete if the fallback finds the link. ``blend_paths`` omits Geometry Nodes file-path inputs and the rigid-body
   world's external cache. That iterator defines which dependencies are eligible for automatic retention.

   If Blender cannot enumerate the paths at save time, all candidate folders Angelo can list get a keep record.
   If listing the workspace parent fails and Blender can enumerate its dependencies, Angelo attempts keeps for the
   linked chat IDs it can identify lexically. If a keep write fails, Angelo protects the folder in memory and
   attempts a pending marker in the same directory. A marker that reaches disk is retried at the next start. If both
   writes fail, the hold lasts in this process and is retried at orderly shutdown. A crash before either write
   succeeds can lose that hold.

   A folder held by an unsaved document or by a file still in use is recorded as ``workspace_left`` and stays at its
   original path. Settle can move it later when the folder can be released. A
   restore brings a moved folder back (an empty folder a load made again meanwhile gives way; one holding files makes
   the restore refuse, as any part does), and purge removes it when the entry expires. Settle also removes the empty
   folders of chats that are neither listed, loaded nor in Recently Deleted (``chat_workspace.sweep``); a folder
   holding anything is never touched. A script may change what is in its chat's folder, and make or remove the
   folder itself, but nothing it moves or links takes the folder's name (a link there would lead Angelo's own later
   writes elsewhere).

   To find a kept folder, look for ``<id>.workspace_kept_for_document`` under ``<state>/workspaces``. A record still
   waiting to be written has the additional suffix ``.pending``. The files are in the sibling ``<id>`` folder. To
   release a deleted chat's folder, first repoint or pack its dependencies in each
   project that uses it and save those projects. Close Angelo, then move the folder and its keep record out of
   ``workspaces``.

   ``<state>/workspace`` stays as the provider
   programs' working directory (``Controller.runtime_folder``: Claude Code's ``--resume`` and the Codex prewarm binding
   key on it); they get only web tools there and no script or file tool opens it. At the windowed app's first launch
   ``chat_workspace.migrate`` moves what that shared folder held (except Angelo's own ``catalogs`` listing folders) to
   ``<state>/earlier-workspace`` (``-2``, ... for a later move) by rename, never copying or deleting; a move a crash
   stopped finishes in the same folder, and a name it already brought keeps both (``name (2)``). What a file browser
   leaves there (``.DS_Store``, ``Thumbs.db``, ``desktop.ini``) is never moved and never posts a card. An entry that
   can't move now (Windows: a file still open) stays and is tried again at the next launch, into the same folder and
   the same move record; what did move is recorded at once, so the card is posted. The next chat shown gets one card
   saying the files moved, with **Open Earlier Files** and a close button that hides it for good
   (``chat_workspace_notice``; the row names its moves, and the close is recorded on them in the move record, so a
   later move posts a card of its own and never brings a closed one back). The row is saved before its moves are
   recorded as told: a crash between repeats the card, never loses it. A file journal of a checkpoint taken before
   then, and a 2.1.0 render job recovered after the upgrade, use that folder (``chat_workspace.moved_root``).

   Only an unsaved document's chats each have a folder of their own: a chat on a saved document works in that
   document's folder, as before 2.2.0, which every chat on the same document shares. Going back to 2.1.0 on the same
   state folder: 2.1.0 opens ``<state>/workspace`` again, not the per-chat folders, and keeps ``workspaces/`` in a
   Recently Deleted entry as an unknown part (it never removes it); the files stay where 2.2.0 put them. Measured cost: see
   `Each chat's own folder: cost`_.

2. **Writes in the chat's work folders.** Confined writes, including Blender's writes on a script's behalf,
   use the same native check. The opened parent's identity chain must lead to one of the chat's published
   folders. In order, these are the chat workspace, the folder of a document the person opened or saved, the
   chat's write grants, temporary folders, folders named by the person, folders derived from the person's
   project paths, and Preferences asset libraries. A typed or picked writer path can authorize its exact
   destination. A typed vouch also keeps its property scope for tagged writers. Derived and non-recursive
   roots cover direct entries. A missing folder conveys no independent authority. A recursive root can
   already cover paths below a missing folder in its own tree.

   The filesystem root and folders at or above home, Documents, Desktop, Downloads or a platform config
   base are non-recursive. A folder inside a config or program base is also non-recursive. Examples include
   ``XDG_CONFIG_HOME``, ``~/Library`` and ``%APPDATA%``. Roots with a hidden entry in their path are dropped,
   including folders Windows marks hidden or system (a volume root's own attributes never count). A root whose
   identity no longer matches its publication conveys no authority. These exclusions apply to every root a person
   or a document names (document, grant, named, derived, library, vouched). Angelo's own roots, the chat
   workspace and temp, are exempt from the hidden and config exclusions, because Angelo chooses where they live,
   often below a hidden or config folder (``~/.config`` on Linux, ``~/Library`` on macOS, ``AppData`` on Windows).
   They are not exempt from the rest: a temp folder at or above home stays non-recursive. The inner rules below
   apply inside every root, and hidden components (dot names and Windows' attribute) are judged below the matched
   root only.

   Inside a root, scripts cannot change hidden entries, any part of ``.git``, Git hook names, program and
   loader suffixes, files with execute bits, or regular files with more than one hard link. A script may remove a
   hidden regular data file (Finder's ``.DS_Store``, Windows' ``Thumbs.db``), alone or with its folder, since
   removing data plants nothing that runs; never ``.git``, a link or an executable. The check folds
   protected names and uses the existing Windows path resolution for alternate spellings. Both endpoints
   of a move are writes. A tree carrying protected entries can move by a single filesystem rename when
   both endpoints pass. A failed rename stops before a copy. The platform trash chooses its own destination,
   so a confined script uses a checked delete or move instead.
   An ordinary project data file inside a work folder can still contain code that another application interprets.

   ``_bpy._angelo_guard.set_write_roots(chat_id, roots)`` atomically publishes a numbered immutable snapshot.
   Each admitted run pins the union of its chat and the shared roots, published for the empty chat ID.
   A call key takes the form ``<chat>/<call>``. Without a chat snapshot the run has only the shared roots.
   On the main thread, no cached ``derived`` or ``library`` snapshot is trusted: before admitting a write through a
   ``derived`` or ``library`` root, the guard verifies directly against current live Blender data (``G_MAIN`` and
   ``U``) that a live, person-authored source still names that folder. Deferred Python work and main-thread WM job
   callbacks carry the originating pin and validate live on use. When a background writer job starts on the main
   thread (a confined script's render/bake/cache job, or the person's own render/bake over agent-set data), the main
   thread publishes a job-scoped verified root set for that job; the background job writes only there for its
   lifetime so unrelated main-thread edits never invalidate or block it. Narrowing takes effect for live
   main-thread pins at the next guarded operation. Widening takes effect at the next entry. A callback invoked inside
   another run uses the authority common to both pins.

   For a write the allow-list refuses, ``judge_path(path, write=True)`` returns ``outside``. The agent reads
   ``script_confinement.OUTSIDE``. The native refusal feed keeps the last 16 entries for the person, latest
   last, with the call key, nearest existing directory, its identity, and whether a grant can help and can
   be recursive. Inner-rule refusals and hidden or config folders cannot be granted through the card.
   Publication and reading the feed are both refused while confined. See :doc:`write_roots` for collection
   and the grant card.

   **Startup folders, for changes.** The registered holds also apply. They cover Blender's user config
   (``userpref.blend``, ``startup.blend``), user scripts, add-ons, presets and extensions, script directories in Preferences,
   and the app's own
   folders. A script may read them. Python's bytecode cache (``PYTHONPYCACHEPREFIX``, set by a release) is one too: what
   Python loads for installed modules, so scripts can't change it. Only its mirrors of the installed folders
   (``pycache_mirrors``, named by importlib's own ``cache_from_source``) count as installed: an installed source's
   cached bytecode there is accepted, byte for byte, as beside its source. Bytecode the cache keeps for any other
   source (a document's folder, a script's) is that source's, never installed code.

   The running executable's own folder is written by no script either (``program_folder``): it is what the person's
   next launch runs (on Linux the package's top, with the ``angelo`` launcher, upstream's ``blender-launcher`` and the
   executable). Angelo starts another Angelo as that executable itself, never through the launcher's shell, whose
   programs C would not have checked (``app_launch``).

   So are the fixed places the operating system, a desktop session and the shells read to run code on their own
   (``script_confinement_startup.os_startup``, the 2.0 list: login items and LaunchAgents, shell startup files,
   Python's user site, the Windows Startup folder, the Linux session's autostart, systemd, D-Bus, desktop entries
   and X session scripts). ``install_app`` hands them to C as the sixth ``add_roots`` argument, so they refuse with
   their own reason (``OS_STARTUP``). Under the work-folder rule (item 2) they are a backstop inside a work folder:
   outside the work folders every write is refused anyway.

   In 2.3.0 the home-wide discovery of further startup places (shell sources, PATH command folders, program and
   loader inventories, scheduled tasks) and the per-repository Git policy (configuration, includes, ``hooksPath``,
   watchers) were retired. The allow-list and its inner rules (hidden entries, all of ``.git``, Git's hook names,
   code and loader suffixes, execute bits) replace them by construction. Known limits:

   * A repository's configuration can ``[include]`` a visible file inside a work folder. That file is not held.
   * A derived or named folder that does not exist yet (Blender's default output ``/tmp\``, ``C:\tmp`` on
     Windows) is no root until it exists. The refusal points the agent at its workspace.
   * Copying a folder that holds hidden files (Finder's ``.DS_Store``) into a work folder fails for those files.
     A script can copy with ``shutil.ignore_patterns(".*")``. Removing hidden data files is allowed.
   * ``judge_path(path, write=True)`` from a confined script records a refusal for the card, as a real write would.
   * The native code of the retired home-wide discovery and per-repository Git policy is still built. The write judge
     skips the retired Git policy (``trace.git = nullptr``), though opening a workspace or settling a document still
     calls ``register_git_roots()``, which seeds the Git cache and walks ancestry.
   * A writer's work on a thread with no job and no confinement (a depsgraph task during a script's ``frame_set``)
     is judged as the person's: against every chat's work folders rather than the run's own. It stays inside
     published work folders but can cross chats.
   * The removal of a hidden data file is judged on its folders when spelled through its real path. Spelled through
     a link (``/tmp`` on macOS), a hidden data folder inside a tree, and a move to the trash of a tree holding one
     stay refused (fail closed).
   * A volume root is told by its length (``C:\\``). A volume mounted in a folder, or one without a drive letter,
     can report its root Hidden|System at a longer path: document and grant roots on it are then dropped (fail
     closed).
   * ``.git`` is matched case-insensitively in ASCII only: an HFS+ spelling with ignorable characters can be removed
     as a data file (removal only, never creation).
   * The person's own render or bake refused outside every work folder is reported by its job, never as a card.
   * Mid-job revocation for background writers: a background writer receives its verified root set from the main
     thread when the job starts and writes only there for its lifetime (so unrelated main-thread edits do not block
     it). A revocation made while that job is already running takes effect at the next main-thread write decision
     and on the next job started, not mid-job.

   The startup places also include the audio stack's per-user
   configuration, read when a sound device opens: ALSA's ``~/.asoundrc``, ``~/.asoundrc.asoundconf`` and
   ``$XDG_CONFIG_HOME/alsa``, OpenAL Soft's ``~/.alsoftrc`` and ``alsoft.conf`` (``alsoft.ini`` on Windows),
   PulseAudio's ``$XDG_CONFIG_HOME/pulse`` and legacy ``~/.pulse``, PipeWire's ``$XDG_CONFIG_HOME/pipewire`` and
   JACK's ``~/.jackdrc``. These are the same on macOS as on Linux (``$XDG_CONFIG_HOME``, else ``~/.config``): a
   library reads the same places on both. The list names where these libraries read today; an environment variable
   pointing one elsewhere is the person's, set before Angelo starts. Changes to the Windows registry,
   whose Run keys start programs at login, are refused; reads stay. Angelo's updates folder (``<cache>/updates``,
   ``update_ready.directory``) is refused for changes and never trusted: what Restart to update runs is staged
   there (the helper script ``sh`` or ``cmd`` reads as it runs, the Windows installer, ``ready.json``).

   **Tool-output folders, for changes, never trusted.** Angelo's own tools save files there for scripts to read,
   outside the confinement: the downloads of an unsaved document (``download_folders.unsaved_base``,
   ``<Blender's temporary folder>/angelo-downloads``), and the settings import's backup
   (``settings-import-backup``, whose Undo puts files back into startup folders). A script reads, lists and imports them, and is refused any
   change with its own refusal ("write a copy somewhere else"). They are never trusted: code imported from there is
   the agent's, not installed code.

3. **Grants.** These are refused at the operator call in C:

   * every operator the grant guard lists (``add_denied_operators``);
   * operators that open another program or a URL;
   * operators that install code;
   * operators that save, read or reset preferences or the startup file;
   * operators that reload every add-on: ``read_factory_settings``, and ``read_homefile`` naming an app template
     (both run ``addon_utils.reset_all()``). The add-ons' re-run module bodies are no import's own definition, so
     the region's end would put the old classes and handlers back and leave every add-on broken until a restart;
     a plain ``read_homefile`` or ``open_mainfile`` reloads no add-on and ends as ``DOCUMENT_REPLACED``;
   * quitting Blender.

   Registering an operator or macro whose ``bl_options`` include ``LOCK_BYPASS`` (it would run while a render,
   bake or other job locks the interface) is refused in ``rna_wm.cc`` before an operator of the same name is
   replaced, so the refusal changes nothing. Timers a script leaves already run during a lock, confined; this keeps
   a script from making a second route. Blender's, add-ons' and Angelo's own operators may bypass the lock
   (UV Layout's runner does: :doc:`uv_layout`).

   Once an operator or macro type is registered, its registration properties (``bl_idname``, ``bl_label``,
   ``bl_translation_context``, ``bl_description``, ``bl_undo_group``, ``bl_options``, ``bl_cursor_pending``) never
   change, from any caller, confined or not: every setter refuses. Upstream they stayed writable through any instance
   (``self`` in a modal, an entry of ``WindowManager.operators``), so one assignment would give any operator,
   Blender's own included, ``LOCK_BYPASS`` for the rest of the session past the refusal above, clear a flag an Angelo
   policy reads, or write an empty ``bl_undo_group`` past its single byte. A write to the flags (``bl_options``,
   ``bl_cursor_pending``) raises (read-only); one to a string is upstream's silent no-op, so add-ons that set a dialog
   title in ``self.bl_label`` keep working. Only the type registration validates is editable, so a type the check
   cannot place counts as registered (``test_native_operator_registration_properties``).

   Known limit: ``Macro.define`` still adds a step to a macro already registered (upstream's API). A macro's steps
   run with the macro's own options, and no registered macro has ``LOCK_BYPASS`` (a script may not register one), so
   no step a script adds runs while a job locks the interface.

   An agent script cannot change Angelo's grant ledger in either direction: C refuses its ``set()`` and ``remove()``,
   so it can neither give nor withdraw an approval, an approval mode or a trust, its own chat's or another's (the
   Fusion audit, 2026-11-15, G2). The function behind each grant is sealed in C (``_angelo_guard.seal``): what an
   entry holds runs only from the entry's own code, which judges the call first (G3); a script can't read an
   installed function's closure either (below). Python that is not agent code, Angelo's own or an add-on's, keeps
   Blender's full privileges until the helper process (the release after 2.1.0; :doc:`grant_operators`,
   "Residuals").

4. **Other programs.** Every audited start is refused: ``subprocess``, ``os.system``, ``exec*``, ``spawn*``,
   ``posix_spawn``, ``fork``, ``forkpty``, ``startfile``, ``_winapi.CreateProcess`` and ``webbrowser``. Other
   processes can't be reached either: ``_winapi.OpenProcess``, ``TerminateProcess`` and WMI queries (``_wmi``,
   which read every process's command line) are refused.
   ``_posixsubprocess.fork_exec``, which Python 3.13 does not audit, is wrapped in C. So are ``os.mkfifo``,
   ``os.mknod`` and ``os.chroot``, which raise no event of their own: each raises one of Angelo's
   (``angelo.os.mkfifo``...) that the hook judges, a FIFO or device node as a write with the link walk, and
   ``chroot`` refused as the process's state (M7 read, MUST-1).

   **Compatibility:** a script that needs another program is refused. The person runs it, or approves it as its own
   step.

5. **Native code.** A confined script may describe ``ctypes`` types (define structures, unions, arrays and pointer
   types; ``sizeof``, ``alignment``, ``POINTER``) and nothing more. It makes no ctypes object, calls no foreign function
   (``memmove``, ``memset``, ``cast`` and ``string_at`` included) and reads or writes no memory through a ctypes object
   (a value, a field, a pointer's target or item, an array's item, a truth test, its buffer or pickled state), whoever
   made the object (the script, Angelo or a library before it, or a ``_ctypes`` module made during it) and however it
   is held (a method bound before the script started included). Every ctypes event (a load, a lookup) is refused too.
   A ``memoryview`` exported from a ctypes object outside a script is an ordinary buffer: it reaches the span the
   object exposed when it was exported, and nothing beyond it. A ctypes object can wrap storage it does not own, so
   Angelo's own code hands a script only buffers whose whole span is safe for it to read and write.
   The seal holds for Angelo's own code too while it runs inside a script's region, so that code needs no ctypes call
   there: on macOS the work clock reads the thread's CPU time through Angelo's C module
   (``_angelo_guard.thread_cpu_ns``, the calling thread's clock and nothing else).

   No Python entry takes Blender data or a native address as a number: ``_cycles``, Hydra and ``aud`` take the objects
   themselves (checked by RNA), and a render session or Hydra engine is an object only its entry makes, kept alive
   while it renders and destroyed once, when it is released or when Blender frees its render engine (whoever still
   holds its Python object); ``bmesh``, ``gpu`` and ``mathutils.bvhtree``
   accept only a real Blender object of the named type, never another object that answers ``as_pointer()``;
   ``aud._sound_from_pointer`` and ``_bpy_hydra.cache_or_get_image_file`` take a number only outside a script. On
   Windows, ``_winapi.UnmapViewOfFile`` and ``VirtualQuerySize`` and ``_overlapped.UnregisterWait`` and
   ``UnregisterWaitEx`` take only a view or wait handed to the same script run, not in use by another call (``multiprocessing.shared_memory`` maps its
   own). ``test_native_number_pointers`` lists each conversion of a number to a pointer in Blender's C and C++ that it
   recognizes (``PyLong_AsVoidPtr``, and parse formats or integer reads cast to a pointer in the same function). Importing
   an extension module from outside the app's own folders is refused.

   The render engines' internals (``_cycles`` and ``_bpy_hydra``: sessions, engines, rendering, baking, drawing,
   compiling, denoising) expect the order their own engines call them in. A confined thread reaches them only from
   inside Blender's own call into a class no script registered, through the very method that class had for that
   phase when it was registered (a function put in its place later is not), with no agent code between that call and
   the internal: a script's
   ``bpy.ops.render.render()`` or bake renders; a script calling them, or the stock engine's functions, itself is
   refused (``bpy_angelo_guard_confine_render``). Any class a script registers (its own engine, a stock engine's
   subclass, or one assembled from stock functions) never reaches them, inside the script or after it, nor does
   anything called from inside it: it renders nothing rather than calling them out of order. Such a class is the
   script's from before Blender publishes it, and a class registered outside scripts keeps only the callbacks it had
   for that registration, released when it is unregistered. A session or Hydra engine is used only from a callback
   of the render engine it belongs to. Agent scripts can't run Cycles' standalone denoise and merge writers (its
   Denoise Animation and Merge Images operators included): they write through a temporary file beside the path they
   are given, so they are refused outright. A script's own call of Cycles' texture-cache conversion
   (``_cycles.maketx``) is refused; texture-cache files a render writes are covered under "What is not covered" (a
   render's texture cache). Device and system queries, the debug flags and releasing a session stay open. When Blender
   frees a render engine, Angelo waits a bounded time for calls on other threads still using its Cycles session or
   Hydra engine, then lets Blender go on as stock Blender does ("What is not covered": a render engine freed by code its
   own render runs). A build that
   has a renderer and can't gate it runs no script.
   These checks don't isolate the process: native code a script reaches through any other route runs in Blender's
   process, with Angelo's memory.

   **Compatibility:** these work differently in a script, by design:

   * ctypes describes types and does nothing else: a script that needs a native library is refused (the person runs
     it, or approves it as its own step outside the script). Angelo's own ctypes work outside a script is unchanged;
   * ``cProfile`` and ``profile`` (``_lsprof``), ``readline``, ``dbm``, ``tkinter`` and ``curses``, and Python's
     subinterpreters (``_interpreters``) are refused on import: each opens files or runs code where no check can
     see it;
   * native plugins a script points a library at are refused: OpenImageIO's ``plugin_searchpath`` and USD's
     ``Plug.Registry().RegisterPlugins``. Plugins installed with the app, or registered by the person, load as
     usual;
   * ``PyOpenColorIO.SetCurrentConfig(config)`` makes a copy of the configuration current, one that reads its LUTs
     through the confinement's check: the same colors, but not the same object.

6. **The network.** Every socket event Python raises (connect, bind, resolve, send) is refused, along with ``urllib``,
   ``http.client`` and the mail and FTP clients. ``socket.socketpair`` (a connected pair inside the process, which
   ``asyncio``'s event loop wakes itself through) is allowed with the socket events it raises itself. Downloads go through an Angelo tool that runs outside the script,
   with its own approval. Bundled ffmpeg's own opens (a movie or sound read from a URL) raise no Python event, so
   every FFmpeg open allows only the ``file`` protocol ("Network through FFmpeg" under "Fixed in 2.1.0").

7. **Taking the guard off.** All of these are refused:

   * ``sys.addaudithook``, ``settrace``, ``setprofile``, the async-generator hooks and every ``sys.monitoring``
     tool or callback;
   * ``sys._current_frames``;
   * ``gc.get_objects``, ``get_referrers`` and ``get_referents``;
   * making functions from code (``FunctionType``), and making code that looks installed (above);
   * changing an installed function's ``__code__``, ``__defaults__`` or ``__kwdefaults__`` from the agent's own
     frame (a script's own functions stay free: ``namedtuple`` defaults);
   * re-initializing a loaded built-in module, which would hand back the originals the wrappers replaced, and making
     one again whose functions a wrapper replaced, whether or not it is still in ``sys.modules`` (``del
     sys.modules["posix"]; import posix``), or the same extension file under another package name (M7 read,
     MUST-2). Every install site notes the module it imported, and every replacement its original's module and a heap
     type's defining module (``_sqlite3``, whose ``Connection`` says ``sqlite3``; head 14) in
     ``bpy_angelo_guard_confine_wrap_owners``, so the list is never written by hand; the outermost ``_imp`` wrapper
     reads the script's spec once into a spec of Angelo's own that every check and the call itself are given, so what
     is checked is what is made. The originals live only in C, and every other reference to them (a
     ``from`` import, a ``__wrapped__``) is replaced;
   * reading an installed function's ``__closure__`` (its cells), by the script or any helper it calls
     (``inspect.getclosurevars``): installed code keeps what a script must not call directly there. A script's own
     functions' closures stay readable. An installed function's ``__defaults__``, ``__kwdefaults__`` and
     ``__globals__`` stay readable (``inspect.signature`` and ``typing`` need them), so an original kept there is
     reachable; calling it runs confined like any installed code the script calls, and the grant entries' originals
     are sealed in C whatever holds them (above).

8. **Preferences and the keymap.** Every write is refused in C (``bpy_rna.cc``): a property, an item or slice of
   one, ``foreach_set``, a collection's ``add``/``remove``/``move``, and every function of Preferences, an add-on's
   preferences or a key configuration (``autoexec_paths.new``, ``keymap_items.new``). A pointer is Preferences when
   its data lies in ``U`` or Preferences, add-on preferences or a key configuration is it or any of its ancestors.
   Every ``preferences.*`` operator and the keymap operators are refused too. Preferences are the person's
   configuration and Auto-Save Preferences writes them at quit, several decide what code runs ("Auto Run Python
   Scripts", script directories, extension repositories), and a keymap item can bind a key to running a file: so a
   script asks the person instead. Restoring them at the script's end was rejected: it would silently undo what a
   script meant, where a refusal tells it why.

9. **Python in the project.** Blender runs Python from file data in three places: a text set to run at load
   ("Register", ``use_module``), a scripted driver's expression and a Freestyle style module. Setting
   ``use_module``, a driver expression that needs Python (or making a driver scripted over one), a style module's
   script, or switching one on is refused (``bpy_angelo_guard_confine_carriers.cc``). A driver expression needs
   Python when Blender's simple-expression evaluator can't take it, whatever its variables are called: math on
   variables, numbers and the evaluator's functions works, in any order of adding the variables. A driver's Python
   always runs confined, wherever it came from (its code is ``<bpy driver>``, and its first evaluation arms the
   checks, so a file opened before any script ran is covered). Python that enters the project from confined code
   by any route (``bpy.data.libraries.load``, the Append and Link operators, an asset drop, a paste), in a region or
   from a generator the script left and resumed later, is made inert on entry by the same rule, in
   ``BKE_blendfile_link`` and ``BKE_blendfile_append`` (``blendfile_link_append_angelo.cc``): an appended text stops
   running at load, an appended driver keeps its expression but not its Python (in the data-block and in every ID
   embedded in it, such as a material's, world's or light's node tree or a scene's compositing tree, found by the ID
   walk rather than a list of where they live: ``BKE_angelo_foreach_animdata``; the end-of-script sweep walks the
   same way), an appended style module is switched off, and a linked text that runs at load or a linked scene with a
   style module on is removed and reads as not loaded (its code would come back from the library file at every
   open).

   **Python a file carries runs only as the person trusted it** (``bpy_angelo_autorun_trust.cc``). The rules above
   act on routes; this one acts where the code runs, so it holds for every route, named or not (open, recover,
   revert, link, append, relocate, reload, undo, an asset drop, a library's own texts at the next open, a generator
   the script left). A registered text runs when a file opens, and a style module runs at render, only if the
   person trusted that exact content: its SHA-256 digest is in the person's list
   (``<config>/angelo_trusted_scripts.txt``, in the user config folder a confined script can read but never
   write). Anything else is held back the way Blender holds back a file's scripts with auto-run off, and named in
   the auto-run warning. Only the person's own actions add to the list, never a confined thread's:

   * **Allow Execution** in that warning trusts the content it held back;
   * turning **Register** on (refused to a confined script) trusts the text's content then (Rigify's rig UI);
   * the person's own **save** trusts each registered text, and each style module switched on, that no file and
     no agent script brought or changed. Blender's text code keeps that as ``TXT_ANGELO_UNTRUSTED``, run-time only
     and never written. It is set when a text is read from any file (a .blend, undo, a library, a .py loaded or
     reloaded) unless its digest is trusted, and by any edit while confined (``txt_make_dirty``, which every
     editing path calls, and ``TextLine.body``); only the person's trust clears it.

   A style module the person makes in the session runs as before. "Allow Execution" trusts what the warning named
   when it was shown, so a script opening another file before the person answers can't change what they trust.

10. **The process's state** (``bpy_angelo_guard_confine_process.cc``, ``_signals.cc``). Resource limits, priority,
    CPU affinity and scheduling, the process's identity and session, ``chroot`` and namespaces are refused: they
    can't be undone, or every program Angelo starts inherits them; so are what delivers a signal after the script
    (``signal.alarm``, ``signal.setitimer``), ``signal.siginterrupt`` (it can't be read back), a disposition Python
    did not set (a native handler ``signal.signal`` could never restore), ``faulthandler``'s switches (Angelo's crash
    reports), ``gc.freeze``/``unfreeze`` (the regions' own) and every change to ``sys.monitoring`` (the
    confinement's own tool). The environment (``os.putenv``, ``os.unsetenv``, ``os.environ``: what every program
    Angelo starts inherits, ``LD_PRELOAD`` and ``TZ`` included, and what ``requests`` reads for a proxy), the working
    folder (``os.chdir``, ``os.fchdir``: every relative path Angelo opens) and the file-creation mask are refused to
    confined code inside a region or not (``process_change_refused``), whatever installed code the script steers
    into making the change (an installed module's top level run with ``runpy``'s ``init_globals``, a rebound
    builtin an import calls): no exemption while a confined frame is on the stack. The refusal says what to do
    instead (absolute paths; a setting passed to the code that needs it; ``os.chmod``). ``os.environ`` and
    ``os.environb`` are views of the C environment (``bpy_angelo_guard_confine_environ.cc``): no copy of their own
    (Python's ``_data``) that could differ from what programs inherit, no attribute or type to replace, and a
    rebinding of ``os.environ`` goes back with the journal. The locale and the interpreter's process-wide settings
    (``gc``, the recursion limit, the switch interval, the integer-digit limit, the dynamic-loading flags, the thread
    stack size) are put back when a region ends, and refused to confined code outside one. A callback given to
    ``os.register_at_fork`` runs confined, an import's own included.

11. **Code a script wrote never runs as Angelo's** (``bpy_angelo_guard_confine_hook.cc``). What a confined thread
    changes is recorded (``bpy_angelo_guard_confine_changes.cc``) in ``angelo_agent_changed.txt`` in the user config
    folder (a confined thread can read it but never write it), so a file a script wrote in an earlier session is
    still known as its own; tool output counts too. The record holds **files, never ancestry** (guard piece 7b: a
    project folder a script made had made the person's own add-on in it unloadable for good):

    * a file a script wrote, and a path something was moved or linked to. A folder counts as the script's, with
      everything in it, only when a script moved or linked it, or wrote more than 256 entries directly into it: the
      folder is then recorded whole (compaction), unless one of Angelo's folders lies in it (a home folder holds the
      state folder). A folder made, an entry removed, a mode, owner, time or flag changed: never recorded, as they
      carry no code (still judged as changes by the path rules);
    * each file a script wrote or moved, by identity (device and inode, or volume and file index) and content
      digest (SHA-256 of the whole file up to 128 KiB, else of its size and its first and last 64 KiB), taken when
      the region that wrote it ends, and again at a later region's end when its size or modification time changed
      (a handle the script kept open and wrote through in a later step: such a write has no event); a file
      unchanged for 32 region ends stops being watched (at most 256 are). An unconfined load is refused when its path, or its identity with the same
      size, or its content matches: Angelo's own rename or copy of a script's file elsewhere is still the script's,
      in that session and later ones. Identity and content are judged outside installed folders only: scripts
      can't write there, so what is there arrived by an install, and installed code is installed whatever its
      bytes. An empty file holds no code and is never recorded by content;
    * bounded: at most 16,384 path records (past it the deepest folder above the new path that can be recorded
      whole is; when none can, the change is refused) and the 8,192 newest content records.

    Processes sharing a config folder take an exclusive cross-process lock on ``angelo_agent_changed.txt.lock``
    (``flock`` with ``O_CLOEXEC`` on macOS and Linux; ``CreateFileW`` + ``LockFileEx`` on byte 0 on Windows) while
    reading, pruning and updating the record. The lock stays on this sibling because replacing the record changes its
    file identity. Each process closes the handle to release the lock; the empty lock file can remain between runs.
    A busy process waits up to two seconds, then fails closed and refuses the operation if it still needs the record.
    If the lock is busy after a script writes, the process keeps those paths until it can record their contents under
    the lock and refuses further changes until then. Cached reads of an unchanged record need no lock when no writes
    are pending.

    A load is judged on the real path (links followed, the file system's own case). The record fails closed: a
    change that can't be added to it is refused (saying so), and while it can't be read, or what a region wrote
    can't be added, Angelo loads code only from its installed folders. At a session's first read, path records whose
    path no longer exists are dropped, unless its volume is away (the first existing folder above it is on another
    device than the record says: a removable or network drive), and the file is rewritten whole (a new file put in
    place, never half-written); content records stay. A script making a path again records it again. Another
    session's additions are read again when the file changes (a load looks at most every 200 ms; a change recorded
    here looks first). **Forget Agent Changes in a Folder…** (since 2.1.0 chat bar
    :menuselection:`+ --> Apps and settings --> Forget Agent Changes in a Folder…`, and on the AI Providers page
    under Agent permissions, as well as in the add-on's preferences;
    ``agent_changes_forget``; a grant: refused to an agent script and to Angelo's automatic decisions, and its C door
    ``forget_changes`` refuses any caller outside the person's own grant scope) forgets the path records in that
    folder and above it, and the files now in it by identity (a link in it is not followed), so the person's
    reviewed code there loads as theirs; a copy of the same content elsewhere still counts as the script's, and a
    script writing one of those files again makes it the script's again. Python loads every module's source or bytecode, and
    every zip it imports from, through ``io.open_code``; the confinement's hook refuses an unconfined load of such a
    file, and an extension module or ``ctypes`` library from one. So data a script leaves in the import system
    (``sys.path``, ``sys.path_importer_cache``, ``sys.meta_path`` entries) can steer a later import of Angelo's to its
    file, and the import fails instead of running it. A confined thread imports its own files as before (its code is
    confined). A module Python ships frozen is the binary's own code and loads anywhere. The import system's steering
    state a script rebinds (``sys.path``, ``meta_path``, ``path_hooks``, ``path_importer_cache``, ``pycache_prefix``,
    ``dont_write_bytecode``) goes back exactly at the region's end, and the sweep puts back what a script changed
    inside them (entries, and a cached finder's ``path``).

Deny-read policies
------------------

Angelo enforces your organization's (and your own) file-access deny-read rules across its agent scripts, workspace
file tools, context folders and chat attachments, on macOS, Windows and Linux, whichever AI runtime a chat uses
(``policy_deny_read.py``, ``policy_sources.py``, ``policy_codex.py``, ``policy_claude.py``, ``policy_globs.py``,
``policy_gate.py``). Coding-agent runtimes enforce deny-read rules only for their own built-in tools, which Angelo
disables; Angelo reads all policy sources directly and enforces them natively in C confinement and file tools.

**Where the rules come from** (unioned across all sources):

* **Angelo managed policy** (``enterprise_policy.rst``): ``DeniedReadFolders`` from macOS MDM
  (``studio.hyperbond.angelo``), Windows Group Policy / Registry (``HKLM`` and ``HKCU\SOFTWARE\Policies\Hyperbond\Angelo``),
  Linux (``/etc/angelo/policy.json``), and the signed-in organization's desktop app policy (``deniedReadFolders``).
* **OpenAI Codex** (``policy_sources.py``, ``policy_codex.py``, ``policy_cloud.py``): ``[permissions.filesystem]
  deny_read`` and ``deny``/``none`` entries in permission profiles across ``/etc/codex/{requirements,config,managed_config}.toml``
  (Linux, macOS), Windows Group Policy ``HKLM\SOFTWARE\Policies\OpenAI\Codex\RequirementsPath`` (or
  ``%ProgramData%\OpenAI\Codex\{requirements,config}.toml``), macOS forced MDM preferences (``com.openai.codex``
  ``requirements_toml_base64`` and ``config_toml_base64``), Codex cloud policy caches (``cloud-config-bundle-cache.json``,
  ``managed-config-*.json``), user/profile ``config.toml`` files, workspace/context-folder ``.codex/config.toml``, and
  ``configRequirements/read`` ``denyRead`` when reported by the runtime. Codex is launched with
  ``project_doc_max_bytes = 0`` so workspace ``AGENTS.md`` files never trigger Windows sandbox startup failures.
* **Claude Code** (``policy_claude.py``): ``permissions.deny`` entries for ``Read``, ``Grep``, ``Glob``, ``LS`` and
  ``NotebookRead`` and ``sandbox.filesystem.denyRead`` paths across ``managed-settings.json`` / ``managed-settings.d/*.json``
  (macOS ``/Library/Application Support/ClaudeCode``, Linux ``/etc/claude-code``, Windows ``C:\Program Files\ClaudeCode``),
  Windows ``HKLM``/``HKCU\SOFTWARE\Policies\ClaudeCode`` (``Settings``), macOS MDM ``com.anthropic.claudecode``,
  WSL inherited Windows policy files and registry, server-managed ``remote-settings.json``, user ``settings.json``, and
  workspace/context-folder ``.claude/{settings,settings.local}.json``.

**How rules are enforced.** Literal folders/files and glob patterns (``*``, ``?``, ``[...]``, ``**``, ``{a,b}``) are
pushed add-only into the native C guard (``_bpy._angelo_guard.add_policy``: ``Folders::policy_roots`` and
``PolicyGlobs``, raising ``Refusal::Policy``) and the Python stand-in, checked before open chat-workspace exemptions
and move/link/delete guards. File tools (``files.FileWorkspace``) refuse denied paths during path resolution, descriptor
walks and directory listings; context folders (``context_folder_roots.vet_root``, ``context_folder_host``,
``context_folder.ReadOnlyFolder``) block attaching denied folders, re-check saved grants, and hide/skip denied
subfolders during ``LIST``, ``READ``, ``SEARCH``, ``VIEW`` and manifests (recording ``limits: ["deny_read"]``); direct
chat attachments (``references.ReferenceStore.import_images``) refuse files inside denied folders. Unconfined human
Blender operations are unaffected.

**Fail-closed gates** (``policy_gate.py``). Every Codex, Claude Code and Gemini CLI process start (``child_process``)
and every Codex ``thread/*``/``turn/*`` or Claude user message re-applies enforceable rules and refuses to start or
ends the runtime (``DenyReadRefused``; ``WRK-DENY-READ`` for workers) when an organization or unreadable source cannot
be read, parsed or mapped safely (including malformed types, unknown keys under ``permissions.filesystem``, bare
``Read``/``Grep``/``Glob``/``LS``/``NotebookRead``, ``:root``/``:minimal``/unknown tokens, ``> 256`` brace alternatives,
or an unconfirmed cloud policy cache for a ChatGPT Business/Enterprise/Education/SCI account). Only a file positively
verified as the person's own default user settings (``policy_owner.personal``) is skipped when unreadable, logged and
shown once in chat (``SKIPPED``).

Work that outlives the script
-----------------------------

* **Confined wherever and whenever it runs.** The guard, the entries and ticket minting refuse there too:

  * a function the script defined, and code it compiled (by object);
  * a thread it starts: the target gets the C trampoline ``Deferred``;
  * a ``bpy.app.timers``, ``bpy.msgbus``, draw-handler or ``bpy.props`` callback (update, get, set, poll, items);
  * what Blender reads of a callable it holds this way is read from the function the trampoline runs, as stock
    Blender reads it from the function itself, never by unwrapping the entry and without running the script's code: a
    ``bpy.app.handlers`` entry's ``persistent`` mark (a persistent handler survives File > Open, still confined) and
    its argument count, and a timer's identity (``is_registered`` and ``unregister`` with the script's function find
    it; a persistent timer survives a load as before, and a timer may unregister itself while it runs). The mark is
    read by walking the function's dictionary in its own storage, calling nothing: a string key (a ``str`` subclass
    too) counts when its characters are the mark's, and any other key never counts, so a key that equals the mark only
    by its own ``__eq__`` is not the mark and its ``__eq__`` never runs (stock Blender's lookup would run it). Two
    trampolines around one callable share its timer key, as two registrations of one callable do in stock Blender;
  * the same holds where Blender checks a callable that may be a trampoline once the script ended (its class's methods
    become ``ConfinedAttr`` and read as trampolines): class registration and the calls Blender makes of a registered
    class's methods (an operator's ``execute`` or ``poll``, a panel's ``draw``), property callbacks (``update``,
    ``get``, ``set``, enum ``items`` and the rest) and a message-bus ``notify`` are checked on the callable the
    trampoline runs and called through the trampoline, so an operator a script registered keeps running, confined,
    after the script, and a class it defined can be registered later. A method whose function takes no argument or
    more than the call can pass (it changed after registration) is refused at the call. While Blender is inside a
    read-only function (a panel's or menu's ``draw``, a ``poll``, a list's ``draw_item``: making the instance, the
    call, releasing it, converting the result, reporting an error) of an agent script's class, or from a rejected call
    of any class, writable ones (``execute``...) included (its method and instance are released, then it is
    reported), to the end of that call,
    ``register_class``, ``unregister_class`` and ``bpy.ops`` are refused for any
    caller, Angelo's own code included ("cannot run while Blender is calling a class's read-only function"); while
    Blender is inside any class's read-only function, they are refused for a confined caller, which means a thread
    running agent code now: inside a script or a trampoline, or with a frame of agent code anywhere on its stack. A
    confined script's timer, button or modal operator runs outside such calls and keeps ``bpy.ops``. So Python run
    there (an ``__init__``, a ``__del__``, an exception hook, a nested list draw, an ``update=`` a draw triggers, a
    gizmo's ``setup`` made by its group's) can't remove a class or load a file while Blender still uses it; upstream
    let a panel's ``__del__`` unregister the panel mid-draw (a crash), and kept a rejected call's method and
    instance (a leak on every redraw of a panel whose ``draw`` no longer fits). Ordinary add-ons outside agent code
    keep upstream's behaviour otherwise, and so do writable functions (``execute``...). A poll message callable
    (``poll_message_set``) is held confined. Angelo's put-back of load handlers after a failed Restore keeps what a
    load keeps, by the same rule (``_angelo_guard.handler_persistent``). Two bound methods of one function on one
    object are equal through their trampolines (``handlers.remove(self.method)`` finds the entry), by identity. Not
    covered: a class an agent script defined but did not register, registered later by Angelo's code, is kept as an
    ordinary class (its methods still run confined, so the refusals for a confined caller still apply, but Blender
    holds no class-lifetime lock for its calls); a refused ``bpy.ops`` call still brings the active view layer up to
    date first, as upstream does before its own refusal in a drawing state; ``bpy.app.handlers.persistent`` applied
    to a trampoline (mark the function before the script ends) and a trampoline as
    ``bpy.data.file_path_foreach``'s visitor, both refused as not a function;
  * an ``atexit``, thread-exit (``threading._register_atexit``), signal, codec-search or codec error callable, and a
    ``weakref.finalize``'s function (installed code too: the arguments are the script's), which also never runs at
    interpreter exit; each is confined as it is registered, because the registry wraps or records it where no later
    pass could reach (the thread-exit list holds a lambda of its own). ``finalize._registry`` is judged at the sink:
    every record a region put there, whatever made it, is settled at its end (``_exitfunc`` and ``__call__`` take any
    object with ``atexit``, ``func`` and ``args``): a genuine one (exactly ``_Info``, under exactly a ``finalize``)
    has its function trampolined and never runs at exit, and anything else (a namespace, a subclass whose ``atexit``
    is a property, a key of a subclass with its own ``__call__``) is removed; a record the region found and changed
    in place (its function, arguments, ``atexit``) gets every field back;
  * a job (``WM_jobs_start``): its thread inherits the depth.
  * Every trampoline entry checks the headroom left on its thread's native stack and raises ``RecursionError``
    before it runs out: a callable the script left can re-enter itself through C alone (a ``__hash__`` that is an
    ``lru_cache`` keyed on the object), and CPython 3.13 counts recursion, not stack bytes.

* **Work it left suspended runs as a region** (``bpy_angelo_guard_confine_resume.cc``). A generator, coroutine or
  async generator a region made and left alive is resumed, not called, so no trampoline can wrap it: whatever holds
  it (Angelo's code, an event loop, a thread) can run its next step after the region ended. Each one is noted when
  the region ends, and a step of it that starts outside a region runs inside one, entered when the step starts and
  left when it yields, returns or unwinds, on whatever thread runs it, with everything a region's end does: the
  journal (rebindings, registries such as ``copyreg.dispatch_table``), the leftovers pass below (a
  ``weakref.finalize``, a ``threading._register_atexit`` callable, a codec error handler), the process's state,
  Python it brought into the project, ``sys.modules``. The events come from ``sys.monitoring`` under the
  confinement's own tool id, set only on those generators' code (throw and unwind events are process-wide and return
  at once unless a step was entered on the thread). Its own leftovers are noted at its end in turn.

* **What a region made and left alive**, by provenance (findings in the result's ``confinement_restored``):

  * a class the script made (its code made it, or a class statement whose body is its code, through any
    metaclass: ``ABCMeta``, ``EnumType``): every callable or descriptor in it that is not installed code becomes
    ``ConfinedAttr``, so its dunders (``__del__``, ``__repr__``, ``__eq__``, ``__hash__``…), properties and methods
    run confined whoever reaches them. Installed code there keeps its identity: installed functions, C descriptors,
    classes, and an ``lru_cache`` judged by the function it holds in C (never its settable ``__wrapped__``). A
    partial or any object whose class reads what it holds (``partialmethod(exec, …)``) is the script's choice and
    is confined;
  * a class installed code made (an import, ``namedtuple``, ``enum``'s functional API, a pybind11 module) keeps
    what it holds (``lru_cache`` and ``cached_property`` methods, ``Protocol`` and ``enum`` attributes, native
    methods): only the script's code in it is confined, and what the script set on it afterwards goes back with the
    journal;
  * a weak reference it made with a callback (``weakref.finalize`` too): the callback becomes the trampoline, unless
    it is installed code (the standard library's own cleanups). A ``weakref.finalize`` it made never runs at
    interpreter exit, where nothing could confine it;
  * an object it made that holds a callable (a dict, list, set, cell, an instance's attributes or slots, a
    finalizer's record): the callable becomes the trampoline;
  * a callable it made, or a tuple of them, that older objects hold (an attribute of an object Angelo holds, a
    list): replaced there by its trampoline, through one pass over what refers to them.
  * Only callables whose effect the script chose are replaced: its code (agent functions, and methods,
    ``lru_cache``\ s, partials and wrappers around them), and what its own code made from installed parts (a method
    of an object it made, a partial or operator caller it made). What installed code made on the script's behalf from
    installed parts and keeps in its own state stays as it is: ``importlib.metadata``'s cached bound methods, the
    ``re``, ``fnmatch``, ``typing`` and ``functools`` caches, objects of installed classes (a ``typing`` alias, a
    weak reference in CPython's own subclass registry). ``test_blender_confinement_escapes`` runs a matrix of the
    standard library's caches and memos twice confined, then unconfined, and checks none is left confined.
  * A finalizer can run inside a garbage collection and start a region. C knows when a collection runs (a
    ``gc.callbacks`` entry it puts back if removed): a region started then neither freezes nor scans, and its scan
    waits for the next region that ends outside one. The scan itself runs with automatic collection paused.

* **Put back or wrapped when it ends** (the sweep; findings in the result's ``confinement_restored``):

  * handler and ``driver_namespace`` entries it added are wrapped (a wrapped handler keeps the persistence of the
    function it wraps across File > Open: see "Work that outlives the script");
  * a text it set to run at load stops running at load;
  * a widening Angelo setting goes back;
  * ``sys.path`` and the importers keep only installed entries;
  * the environment, the builtins, the interpreter's hooks and replaced ``sys.modules`` entries go back. Under
    ``os.environ``, C puts back the process's state when the last confined region ends: the C environment (every
    difference native code or an installed import made; a script's own ``os.putenv``/``os.unsetenv`` is refused),
    the working folder and the file-creation mask an installed import changed, the locale (noted by wrappers at the
    first confined change),
    and the interpreter's process-wide settings (garbage collection and its thresholds, the recursion limit, the
    switch interval, the integer-digit limit, the dynamic-loading flags, the thread stack size), signal dispositions
    and the wakeup descriptor (on the main thread: at once, or the next time it runs Python), the default socket
    timeout, the warning filters and the time zone ``time.tzset`` read; the signal mask of the thread the region ran
    on goes back when that thread's region ends (programs started from it inherit it);
  * ``sys.modules`` is as the region found it, name by name: what a name held goes back (replaced or removed), and a
    name it gained stays only if the import system loaded it from installed parts under its own name, from the file
    (or built-in or frozen module) that name resolves to as the installed finders resolve it, worked out on the file
    system alone, with no finder, hook or descriptor run (``sys.path`` as the region found it, then installed folders
    added since, or the package's ``__path__``; in each, the package directory's ``__init__`` before a module file,
    by extension, source and bytecode suffix; namespace packages by their places) (an import of installed code,
    whoever asked for it). What was loaded is judged by the loader that reads the body, never by the spec's origin
    (any text its maker gave): a wrapper's held loader (``importlib.util.LazyLoader``), a file loader's own path and
    the one name it loads, the interpreter's built-in and frozen importers themselves, or a finder the region found
    on ``sys.meta_path`` loading what it found (``six.moves``), while that finder's own name maps hold what they held
    when the region began (copied then, compared by identity: a name a script added in place is dropped); any other
    loader is dropped. A module object the
    script made, one it
    registered itself (``module_from_spec``, ``sys.modules[name] = m``, ``exec_module``: names it set before the body
    ran would run as Angelo's), one a loader of its own made (a finder it put on ``sys.meta_path``), another installed
    file loaded under the name (``_bootstrap._load`` of ``pickle``'s file as ``plistlib``, directly or through a
    finder of its own), a ``None`` that blocks an import, and an installed module under another's name are gone
    (Angelo's next import loads the module whole), so
    nothing Angelo imports later resolves to what the script put there. A change
    a generator the script left makes later, outside a region, is settled by the same rule the next time the main
    thread runs Python;
  * the import system's search state and the interpreter's exit list are as each outermost region found them,
    whatever kind of region it is (a run, or a step of a generator the script left, which has no sweep):
    ``sys.path``, ``sys.meta_path`` and ``sys.path_hooks`` hold what they held, in its order, then only installed
    entries added since; a replaced ``sys.path_importer_cache`` entry goes back and a new one stays only if it is an
    installed kind, and every cached ``FileFinder`` lists its folder again at its next import (the sweep clears its
    cached mtime at the script's start and end, calling no finder: a folder whose mtime did not move, seen on Windows,
    hid a module made while Angelo runs; ``test_native_sweep_new_modules``); ``threading._threading_atexits`` keeps
    only trampolines and installed code added since; each loaded
    package's ``__path__`` (or a namespace package's places) holds what it held (the packages, and any module whose
    namespace the journal doesn't watch, are found again only when ``sys.modules`` or a ``__path__`` changed, as the
    journal's dict watcher sees, so a region copies a few dozen lists rather than walking every loaded module);
    logging is as it was (below, "Angelo's own I/O"). Lists changed in place while the region settled are settled
    again at its very end;
  * nothing of the script's runs unjournaled while a region settles: what the settling itself does calls no Python
    (no finder, hook, descriptor or ``__getattr__``), and what the script's code changes there anyway (an object's
    ``__del__`` as the undo releases it, a key's ``__hash__``) is journaled and undone before the region ends;
  * Python it brought into the project is made inert (main thread): a driver expression that needs Python and
    wasn't there when the region started keeps its expression but not its Python ("Python restricted for
    security" until the person edits the expression), a style module it set is switched off, and linked data it
    brought in that carries a text that runs at load or a style module is removed. A .blend written while confined
    is written the same way, and a save is refused while such linked data is in the file;
  * every function, class, module or UPPER_CASE constant rebound in any loaded module goes back, and every name
    removed comes back. Module-level dicts (registries such as ``grant_guard.ENTRIES``) are journaled too: what
    replaces code goes back, a new non-installed callable goes, a removed entry that held code comes back;
  * a class's attributes: ``type.__setattr__`` is replaced before Python starts, so every change to a class the
    script didn't make is journaled and put back exactly. On Blender's RNA types what a script registers (a
    property) stays and what replaces code goes back;
  * a text set to run when a file opens: setting it is refused, and a .blend written while confined (code the
    script left and resumed later included: every gate asks the same ``confined_now()``) keeps a text's
    run-at-load only if it was so, with the same content, when the region started (appended texts too). The
    journal sees the namespace itself,
    so the route doesn't matter: attribute or item assignment, ``update``, ``exec`` into the namespace, a
    function's ``__globals__``, ``clear``, or a module swapped in ``sys.modules``;
  * a module's namespace is as the region found it, data included: whatever a confined region changed there (a
    module's opener, a default context, a flag, a cache) goes back, unless it is that module's own definition (below),
    what the import system itself adds as it loads (``__builtins__``, the interpreter's own; a package's attribute for
    a submodule it keeps, which goes when that submodule is dropped), or Angelo's own add-on code changing its own
    package with no frame of the script's running (its tool state, kept unless the value is one the script made); a
    script's write there, or Angelo's or installed code's it called with what it supplied, goes back;
  * a module the script imports first is watched from the moment it enters ``sys.modules``. A rebinding made in
    it later goes back. What an installed import does to its own package is that module's definition and is kept:
    any change to a module or class of its own top-level package made while the import system loads an installed
    module for the first time (its top level run by ``_load_unlocked``, and what that calls, reached from the running
    frame with no agent frame on the way: a package patching its own C++ classes from a sibling module,
    OpenTimelineIO's ``_core_utils``, USD's ``Tf.PrepareModule``; ``enum._convert_``; a class's
    ``__init_subclass__``), a Blender RNA type (registering on them is its API), and an extension module's native
    initialization, and a module changing its own namespace or classes with its own code. A change to another
    package's module or class goes back, whatever made it. Never a script's
    own frames, an import hook or loader it left (an import whose spec or loader is a kind the script made, or holds
    code of its own, is the script's), or a
    body a script ran itself (``runpy``, ``exec_module``, a fresh copy under a name it chose, a reload), where it
    could have seeded the namespace: a top level it steered into changing another module or class
    (``functools.partial(setattr, json, 'loads', eval)`` as a name the top level calls) is journaled and put back like
    the script's own change, a builtin included. And once a callable that is not plain installed code has been put
    into installed code in a region (a rebound builtin, a patched function, through ``unittest.mock`` or not; in a
    module-level registry such as ``encodings._cache``, by the script itself or as its code), no installed module's
    top level or native initialization runs for the rest of it: refused where it would run (an import statement,
    ``importlib``, a loader called directly), naming what the script placed ("import what it needs first, then
    change things"), since a top level could call what the script chose; the import system removes the module again.
    Ordinary work seeds nothing: an installed function placed by installed code (``logging.captureWarnings``), a
    module's builtin, a weak reference, a module changing its own namespace or classes with its own code
    (``typing.__getattr__`` caching ``typing.Match``), and the interpreter's own hooks in ``sys`` (``excepthook``,
    ``displayhook``, ``unraisablehook``, ``breakpointhook``: each has its original as ``sys.__excepthook__`` and so
    on; the interpreter calls them, an import doesn't). (Instance attributes of installed objects are not watched;
    what a top level reaches through one can change only that import's own package.) A multi-phase extension
    module's C code filling its namespace in ``_imp.exec_dynamic``/``exec_builtin`` counts too, and so does a module
    Python ships frozen (``<frozen __hello__>``: its code is the binary's own). Code such an import compiles as it loads
    (``@dataclass``'s generated ``__init__``, ``namedtuple``'s ``__new__``) is that module's too, never the script's.
    A definition whose value is evidently the script's code (an installed package that loads a file the script
    wrote) is not kept; a value the script planted elsewhere that the module copied (``os.path.join`` rebound, then a
    module imported that runs ``from os.path import join``) gets the original;
  * a script can't change the watch list (``watch_modules`` is refused while confined), and no watcher can be
    removed without native code.

Compatibility
-------------

* **Asked once:** a registered text in a file the person opens with auto-run on (Rigify's rig UI in a rig made
  before this version, a script in a downloaded file) is held back until they choose Allow Execution in the
  auto-run warning, once per content; it runs as before afterwards. A text they register, edit and save in Angelo,
  and a style module they make, need nothing. A background run (``-b -y``) runs only trusted content: a pipeline
  that relies on a file's registered texts trusts them once from the app.

* **Unchanged:**

  * files outside the private and startup folders;
  * temporary files, threads, dataclasses, logging and tracebacks;
  * installed extension modules other than the native file openers, and Blender's own operators;
  * ``sqlite3`` on a file the script may use, without attached databases;
  * ``asyncio``, ``unittest.mock``, ``namedtuple`` defaults, ``types.coroutine``;
  * registering operators and properties on Blender's types.

* **Refused:**

  * the network;
  * other programs.

* **Angelo's own code is confined while a script runs.** That includes the handlers a script's own load or save
  fires. Their private-file work is refused, and the refusal is printed. The save handler can read the saved
  document's links in memory for the unconfined main-thread pump to record later.

Angelo's own I/O
----------------

A script's changes to the process's shared Python state are put back when it ends (namespaces, data included;
classes; the import system's search state), but Angelo's own requests carry its credentials, so they also don't
trust that state when they run:

* **TLS.** Angelo's verifying context (``team_http.tls_context``: its bundled roots, the managed policy's extra
  roots, the distrust list) is built once, unconfined, before the first agent script (or outside one), never from
  inside a script, and fingerprinted (verification, hostname checks, flags, options, protocol range, key log file,
  socket classes, its roots). Every request checks the fingerprint, and that what it is built from (``ssl``'s context
  classes and factories, ``urllib.request``'s opener and handlers, ``http.client``'s connections, ``socket``'s
  connect: ``net_integrity``) is still what the add-on found at registration. Any difference refuses the request
  with a TLS error that says Angelo's network security settings were changed in this session and to restart Angelo:
  it fails closed, never rebuilding from what changed. Angelo never uses ``urllib``'s global opener.
* **Logging.** C puts back the root logger, Angelo's own loggers and those of the libraries its network I/O goes
  through (``urllib3``, ``websocket``, ``asyncio``, ``requests``, ``httpx``, ``httpcore`` and the like, whose records
  carry its traffic) exactly at the end of every region, a step of a
  generator the script left included (``bpy_angelo_guard_confine_logging.cc``): each logger's own attributes
  (handlers, level, filters, parent, propagation, disabled), each of its handlers' level, filters, formatter and
  stream, the manager's logger class, record factory and ``disable``, a replaced entry of Angelo's in the logger
  table, and ``logging._handlerList``; a logger of Angelo's made meanwhile keeps no handler, and the level caches are
  cleared. A handler a script added never receives Angelo's records. (Without the native guard a Python sweep does
  the same around each script.)
* **Credentials go only to a console Angelo named.** A team account's requests go to the console its own code named
  outside any script (``net_integrity.allow_origin``, an immutable set); a different address on the account object
  refuses the request. ``urllib.request``'s proxy lookups (``getproxies``, ``proxy_bypass``) are among what is
  captured at registration. These checks run where scripts run, in the app (the native guard); outside it a caller
  that swaps them (a test's fence, a tool's own proxy) is no script's doing. The TLS fingerprint holds the hostname
  checks (``hostname_checks_common_name``), the security level and each root by its bytes; a context may gain only
  roots from the system's certificate folder (which OpenSSL loads as a handshake needs them). After each handshake
  the verified chain must end at a root the context was built with (its CA roots and every certificate in the
  managed policy's extra-roots file, CA or not: an organization may trust a server's own certificate) or one from
  that folder, so a root a script added (``load_verify_locations``, a ``capath``) vouches for nothing. The WebFetch
  hook runs in its own interpreter and builds its own context.
* **Private folders and files** (``private_io``). Angelo's scratch root (``private_roots.scratch_root``) and the Fab
  store's folders are made only on a proved path: each existing level, walked from the root a held directory at a
  time, is a directory the person or the system owns that no other account can write (or a sticky one, whose next
  level is the person's own). A link is followed only where only the person or the system could have made it, and
  its target is walked by the same rule. Each missing level is made inside its held, proved parent and opened
  without following links. A ``..`` anywhere is refused. A refused path makes nothing (the scratch root then falls
  back to the system's temporary folder, as before). Angelo's metadata reads and lock files open without following a
  link and without blocking (``O_NOFOLLOW | O_NONBLOCK``), then refuse anything that is not a regular file: a FIFO
  planted where a file belongs once held the Fab worker in ``open``. On Windows, with no ``dir_fd``, a folder is
  made a level at a time and a level that is a junction or link is refused.

Angelo's own code
-----------------

Angelo's unconfined code later acts on what its objects hold: folders it removes at exit, the socket it unlinks,
the address its credentials go to. The journal sees rebindings, not changes inside a container. So the guarantee is
at the sinks: Angelo's destructive steps, its signals and its credentialed requests are checked against facts C
holds, whatever its Python state says. On top of that, the code around a script is closed to it:

* **Frames and imports** (``bpy_angelo_guard_confine_opaque.cc``). A frame a script may read is its own or one it
  called (walking out from the frame, the script's comes before any of Angelo's). Any other frame (Angelo's code,
  what Angelo's code called on the script's behalf, what called the script) is opaque to it: its ``f_globals`` is a
  stand-in holding only its module's name, its ``f_locals`` is empty, and no ``f_back`` leads to it
  (``sys._getframe``, a traceback's or a generator's frames). The namespace of Angelo's code that runs the script is
  not reachable that way; tracebacks and a library's own frame lookups (USD's) still work. Angelo's package
  (``angelo_agent``) can't be imported by name from a script (``import``, ``__import__``,
  ``importlib.import_module``). An agent caller is one whose nearest frame, walking out,
  is the script's before it is Angelo's (a frame whose globals are a namespace of Angelo's package): Angelo's code
  the script calls (``kit``) reads frames and imports as always; a helper the script calls (``traceback``) gets
  what the script would.
* **Cleanups by C's record** (``bpy_angelo_guard_confine_owned.cc``, ``owned_paths``). A file or folder Angelo makes
  (a private folder, the CLI socket and its endpoint record, the engine link's record) is recorded in C by its
  identity (device and inode; on Windows the volume serial and file index, never by its path, and never through a
  link or junction), with a descriptor held on it where the system allows, so the identity can't pass to another file. While
  a script runs, only a path inside Angelo's private folders made since the script began is recorded (its birth time;
  a private folder ``private_roots.allocate`` makes is made by C itself and recorded at once, ``make_owned_dir``, so a
  file system that keeps no birth time loses nothing; a ``TemporaryDirectory`` there is left in place). A cleanup (at
  exit, a temporary folder's removal, the stage bundles' folders) removes only a recorded path still naming that
  file, whatever its Python state names; a ``TemporaryDirectory`` removes the folder it made (its finalizer's name).
  Every destructive step an exit or cleanup path reaches goes that way (piece 9 (ii); ``test_native_destructive_sinks``
  reads the add-on's source from its ``atexit``, ``weakref.finalize`` and cleanup methods and fails on one that
  doesn't, or isn't listed with why its target can't come from a script). Folders Angelo made are removed with
  ``owned_paths.remove_tree``; a file Angelo keeps and saves over or removes (the goals and usage records, a chat's
  pending messages) goes through ``owned_replace``, which replaces or removes an existing file only while it is on
  C's record, records the file again after each save, and records a store's file as Angelo opens it only when C
  keeps it inside Angelo's private folders; the headless working copy is removed only while it is the copy the
  launcher made; a checkpoint store's entry is one name inside its anchored folder (``entry_name``); a chat lease
  closes only the lease file's own descriptor; and Windows' ``TerminateProcess`` of a sign-in child's console
  members reaches only this process's descendants (``process_ours``).
  On macOS a completed Fab profile purge can retire the native directory record by device and inode
  (``retire_owned_directory``). The same recording gate applies. macOS directory registration requires an open
  descriptor with the observed identity. The original name must be absent and the matching held descriptor
  must attest to removal. An uncertain close preserves the identity and drops the old descriptor number from
  that record, so a later operation on the record leaves any reused number alone.
* **Every write by C's facts** (``bpy_angelo_guard_confine_writable_access.cc``, ``owned_paths.may_write``/
  ``require_writable``; piece 10). Not only cleanups: every write, replace or removal Angelo's own code makes to a
  path that comes from Python state (a new file's creation included: one planted at a name from state could be
  code an autostart folder runs), whatever runs it (an operator the person runs, a timer, a job's completion, an
  engine link's handler, a thread, an exit path), and Blender's own writers it calls (``save_as_mainfile``, an
  exporter, an image's save, ``libraries.write``, and the writers of Blender's own Python modules handed a path:
  ``_bpy._angelo_saved.write_only``, ``imbuf.write``, audaspace's ``Sound.write``), asks C first. The parallel
  merge's two such writes need no check of their own, by construction: its privacy check's copy is the literal
  ``check.blend`` in a folder the check itself makes (``private_roots.TemporaryDirectory``), and a sound packed again
  as FLAC is written into a scratch folder ``require_writable`` checked, under ``sound-`` and the sound's own last
  name in word characters and ``-`` only (``worker_merge_media._flac_stem``): never a separator, ``..``, a drive, a
  stream or a Windows device name, whatever a script set the sound's path to. C allows a path inside Angelo's private folders
  (resolved first: a link there leads nowhere else), inside a file or folder Angelo made or adopted (owned.cc, by
  identity), or one the person named (``bpy_angelo_guard_confine_vouches.cc``; the review of piece 10). Nothing
  named is kept past the process, and nothing is wider than what was named:

  - **a file** Angelo's code vouched for where it entered from the person or a program they connected (a settings
    file Connect found, an engine asset the editor named, a worker's part, the CLI Angelo found, the headless
    child's source, working copy and continued output and each output it claims), never from a confined thread nor
    with a script's frame on the stack. A folder is never vouched for the session;
  - **one call's** file, or folder of Blender's own the call writes into whole (a settings import, its Undo), for
    that call only (``vouched_during``);
  - **the person's pick** in a file browser that saves (any operator whose browser saves: ``check_existing`` on by
    default; never an open, import or link) or that an Angelo operator opened, recorded by the window manager (never
    while a script runs, for a confirm a script drove, or in a browser a script's invoke opened: its handler is
    tagged and ``fileselect_add`` is refused to a script), for that operator's run only, and only for an unconfined
    caller: a handler or timer a script left, running inside that operator, an agent's modal, or a writer whose job
    began in a script region never writes over it. The window manager drops it when the operator's execute returns,
    when the browser is cancelled, and when its window refuses to close;
  - **a path the person typed** (or browsed to) in a file or folder property (a render's output, an export folder):
    that writer's outputs for the property and value they confirmed, until anything else sets the property
    (Python's set forgets it). Render, File Output, Geometry Nodes, external texture bake, and Dynamic Paint
    attach the derivation from their native path builders. Other typed file and folder properties use their
    existing file or direct-child scope;
  - **a folder named before any script region** (``register_writable``), each an entry of the one registry
    ``fixed_folders`` (registered at startup by ``register_fixed_folders``; the only caller of ``register_writable``):
    Media Studio's library (the one ``ANGELO_LIBRARY_DIR`` names, or the default beside the account store, which
    ``ANGELO_CONNECTIONS_DIR`` may move outside every private folder), Blender's cache updates folder, the external
    CLI's socket folder, Blender's online Essentials cache and an unsaved document's downloads base. C keeps these for
    the process: a script's ``unvouch_path`` and the oldest-first trim never drop them (as programs' records), since
    none could be named again after a region. Writability before the first script region proves nothing (C answers
    yes to every path until one began), so ``test_blender_fixed_folders`` runs a script first, then writes into every
    entry. A folder missing from the registry shows only where a writer uses it after a script ran: the suite runner's
    ``--late-order`` (``ANGELO_QA_LATE_ORDER``, right after the add-on registers; the app logs once when it is on) runs
    every suite so. It stays opt-in: about 38 suites hand their jobs a stand-in chat workspace (a plain folder the app
    never uses), which the late order refuses as it should; they need the app's own workspace first. A
    registration through a link an earlier session's script put on the way is refused (C's change record knows a link
    by its own name); while that record can't be read every registration is refused and the log says why. A Temporary
    Files folder changed after a script ran can't be named: downloads into an unsaved document then ask for a save or
    a restart.

  Angelo's own writer (``owned_paths.angelo_writes(root, ...)``: a copy's save, a job's render into its staging)
  names the folders and files it writes, and C carries them to the job's threads (``Job::own``, a handle to them). A
  path under one of them is Angelo's own even where a script set the data it is read from; anything else the job
  writes on data a script set (a File Output node or a fluid cache folder its render evaluates) is judged as steered,
  as any job's. A job with no staging names nothing.

  The open document's folder is never writable to Angelo's writers: a script chooses where the document is saved.
  It anchors only the file tools' own descriptors (``checkpoint_filesystem``, ``document_folder``), which write
  inside it as the person's file tools. Angelo's tools' own folders in it (``assets/downloads``, an engine
  project's ``.angelo``) are made by C part by part below that anchor (``make_dir_beside``), or adopted by identity
  when an earlier session made them (never through a link, never a folder a script made). A temporary or output beside a named file is made by C
  (``create_beside``: exclusively, recorded as Angelo's) and renamed onto it. A file an export writes beside its pick
  by a name it derives (FBX clips, Pixel Art's palette) is classified by ``sibling_files.claim``. A missing file is
  created exclusively. An existing file of the person's requires Replace in the browser for that destination and
  file identity. A link (including a Windows name-surrogate reparse point, or a reparse point whose tag cannot be
  read) or folder at the picked or derived name is refused; data reparse points such as cloud-provider placeholders
  stay regular files in both ``sibling_files`` and the native write-vouch / ownership guard. Known limit: live
  OneDrive Files On-Demand placeholder Replace with the native guard active is not exercised in automated CI (real
  NTFS junctions and file symlinks are exercised in Windows native gtests, while cloud-provider placeholders are not
  exercised on disk). Pixel Art writes a new file through its creating descriptor
  and checks entry identities again at publication. The PNG uses ``require_writable``: the normal browser gives it
  a pick for the run, and a trusted direct call may use any path the native writable check accepts. That check also
  allows paths before the first script region. An approved palette receives a call-scope vouch only during publication.
  Native call-scope vouches are process-wide while active. The caller filter above applies to native pick matching.
  A file with other names (hard links) is written only when it is the very file (by identity) Angelo made or the person
  named, unless it lies in
  Angelo's sealed private folders: a script could link a file of the person's into a folder Angelo writes. Every
  Blender writer operator (one whose file browser saves: ``check_existing`` on by default) that Angelo's own code
  calls is checked at the operator call, for every path property it is given; saving the open document over itself
  stays allowed.

  **Job staging.** Angelo registers the staging name before creation. Once the directory is held, C also
  records its identity and gives the trusted writer access while the descriptor is open. The grant ends
  before that descriptor closes. A directory kept after failed cleanup or for recovery stays protected from
  confined writes by name and identity, including when its parent moves. Recovery can add a verified spelling
  for a marked directory. Its earlier spellings stay sealed and recovery gets no writer grant. On Windows,
  cleanup removes through an identity-checked handle. On POSIX, cleanup moves the entry into a new working
  directory before checking its identity for removal. If a different entry moved, cleanup leaves it intact
  and tries to return it to its former name without replacing anything there. The guard releases the identity
  and all its registered spellings together after the held descriptor shows the directory has been unlinked.
  The registry is process-local. Recovery reestablishes protection for a marked directory it can verify
  after restart. An external removal that Angelo cannot verify can leave the denial in place until restart.

  **Output paths in data: the data decides, not the place.** Blender's writers build an output path from data
  when they write (a render's pattern, its views' suffixes, a bake's and a cache's names, a node's folder and file
  name, an image's or a text's file), long after any call was judged, and unconfined. A confined thread may still
  point a path anywhere it may read (relinking a texture is ordinary agent work; an operator's own arguments are
  judged by what the operator does). Instead, what it sets is tagged where it is set
  (``bpy_angelo_guard_confine_tagged.cc``): every property, from Python or from C on its thread
  (``RNA_property_*_set``), by its data-block's session ID, the RNA instance address, its type (and each base type)
  and the property. A confined thread also records the maker of each data-block it creates or copies. Data a
  confined open, append or link reads counts as script-made when its .blend was authored by a script, as recorded
  by C's change record or the locations Angelo's writers may use. A writer judges a write when a script set an input,
  supplied its location data or started its job inside a script region (``bpy_angelo_guard_confine_writers.cc``). A person's job on the
  person's own data writes as before, whatever the agent does meanwhile. A judged writer asks
  ``BPY_angelo_guard_output_allowed`` with the expanded path and the property it read it from: the write uses
  the work-folder check in item 2 (or an exact vouch for its own property), plus per-chat steering and
  confirmation checks for tagged writers. A string that is no path (a name, a view's suffix) may be joined into
  one, so a confined thread can't set one that leads out of where it is joined (a ``..`` part, a leading separator,
  a drive, a share); a ``/`` inside a name only goes down, and its write is judged anyway. ``Text.filepath`` is a
  file path property. Records last for the process. A templated output Angelo's code renders is judged by what it
  expands to now. Angelo's own folders in such places (a document's ``assets/downloads``, an engine project's
  ``.angelo``) are made by C too (``make_dir_beside``: fixed names below an accepted anchor, each part made
  following no link, or an existing real folder no script made adopted). A script can't change an open file
  browser's settings (``params``: its folder and file name) or the operator it answers for, call any of its
  functions (its active file, its selection: what a multi-file confirm answers for), nor run any operator with an
  open file browser as its context (a context override); it can still move the browser's folder through its
  bookmark, system and recent folder lists (see "Known limits in 2.0.0"). A browser a script-started operator's
  modal opens is the script's (refused, and tagged, by the one test popups use). A name with a parent folder (``..``) is refused, and a folder named whole may not be the file
  system's root, a top-level folder, the home folder or one above it. A path whose last part is a link is never
  writable, and before any script region began (startup's migrations and carry-over) or in a process with no
  confinement (a plain child) C allows any path: no script could
  have changed state then. A shared save (``shared_replace``, ``studio_state.atomic_json``) asks for its target
  itself; a cleanup asks ``may_write`` and skips what C refuses (it never raises). ``test_native_write_sinks`` reads
  every function of the add-on (``write_sinks``), classifies each target (fixed, a fresh unique name in a fixed or
  created folder, a parameter followed to its callers, or Python state: a unique name in a folder from state is
  state). Fixed is a literal or immutable value bound once and never rebound, or a path from a fixed source; a
  dynamic dispatch onto a sink is listed with why (``DYNAMIC``) or followed (a callable default, ``x or sink``, a
  choice in place, a thread target); folders made, modes, owners and times, archives, and ``os.open`` flags held in
  a name are sinks. It reads the same under any hash seed, and fails on a state target its function doesn't check
  or list with
  why (the startup carry-over, Undo of a settings import, a child's own private folder, saving the open document to
  its own path, and the others named there).
* **Tracers** (``bpy_angelo_guard_confine_trace_hooks.cc``). ``threading.settrace``/``setprofile`` (or a write to
  ``threading._trace_hook``/``_profile_hook``) only store a hook that every thread ``threading`` starts installs in
  itself, outside any region. C keeps the values Angelo's own code last gave the two names, puts them back at every
  thread start and at a region's end, and refuses a new thread's ``sys.settrace``/``setprofile`` from
  ``Thread._bootstrap_inner`` while the name holds another value (a hook stored between a start and the thread's
  first step). ``sys.settrace``/``setprofile`` themselves stay refused to a script, and ``frame.clear()`` on a frame
  it may not read (an Angelo generator's) is refused.
* **Callbacks with other threads' data** (``bpy_angelo_guard_confine_callbacks.cc``). ``sys.excepthook``,
  ``sys.unraisablehook``, ``threading.excepthook`` and an asyncio loop's task factory and exception handler are
  handed what another thread does (its exception and traceback, every coroutine a loop runs and its result). A
  script's value there, even one that runs no code of its own (``list.append`` on its list), never sees Angelo's:
  C keeps the value Angelo's own code last gave each slot (the dict watcher for the module names; for a loop, the C
  data descriptor each of ``BaseEventLoop``'s two names becomes once ``asyncio`` is loaded, installed at a region's
  start), and a caller that isn't confined calls only that value or Python's default. The interpreter's call of a
  ``sys`` hook is refused at its audit event after Angelo's own has run; each thread's ``_invoke_excepthook``
  becomes C's once a script sets ``threading.excepthook`` (every live thread then, every thread that starts while it
  holds the script's value); a loop's descriptor returns Angelo's value to code that isn't confined and the latest
  to confined code (an instance's namespace never shadows it), so asyncio's own methods run unchanged. A loop's
  slots are no module's names, so this also covers the time after the script: no journal puts
  a loop's attributes back. A script's own thread, error and loop reach what it set.
* **Signals.** A script signals nothing (``os.kill``, ``os.killpg``). Angelo's own code signals only itself and its
  descendants (the system's parent links, read in C), never every process or its own group, whatever PID its state
  holds; asking whether a process exists (signal 0) is free.
* **Programs Angelo starts unconfined, and what they read.** A model runtime's program is Angelo's agent runtime,
  the file the person chose in Preferences, or the CLI found by its fixed name, read at each launch
  (``cli_runtime.chosen``: a module binding the main thread refreshes from Preferences, which the journal puts back);
  never a path held on a provider or in its settings, which live as long as the chat. Its environment is built again
  for every start, never kept from an earlier one. Its profile folder (``CODEX_HOME``, ``CLAUDE_CONFIG_DIR``: the
  configuration there names programs the runtime runs, and its sign-in) must lie in Angelo's private folders, asked
  of C before anything is made in it (``storage.private_profile``). A custom endpoint's key program is read from the
  machine policy when it runs (``endpoint_keys.policy_command``), never from the endpoint Angelo holds, and one a
  script wrote is never run. Every launch also asks C (``owned_paths.require_runnable``).

Writers that read their path from data
--------------------------------------

Blender's writers build the path they write from data, at the moment they write: a render's output pattern with its
templates (``{scene_name}``, ``{camera_name}``), frame numbers, extension and view suffixes; a File Output node's folder,
file name and items; a cache's folder and name; a bake's folder and the names of the materials and objects it bakes;
the file an image or a text names when it is saved. An operator's path is judged once, when it is called, and much of
that data is no path property at all, so a script that set the data (before a job, or while one runs: a timer, handler
or generator step it left) would choose where Angelo's unconfined writer writes (the delta review of piece 10 and
its re-read of f9f24cc6ffd, round 3: "the data decides, not the place").

* **Each writer declares its inputs.** Every such writer names the data its path is built from: properties of data
  in data-blocks, each with the RNA type that defines it (``BLI_angelo_writers.hh``: ``angelo_writers::Input``; the
  render, File Output, multires and geometry-nodes bake lists are in ``BKE_angelo_writer_inputs.hh``). Each input
  has an explicit kind. Locations include the tag (the base path or folder) and name parts such as a File Output
  file name, a view suffix used for separate files, or an ID name used by a template. Refinements include formats,
  flags, numeric values, EXR layer names and the target or index a writer uses. An unknown RNA property is
  judged on every write (over-judging, logged), never let through. A mesh's external multires displacements (written
  by every save and autosave), Save Sequence's frames and a packed bake's unpacking (which also removes the bake's
  folders) are writers like the others. ``c_write_sinks`` lists every place C and C++ open a file for writing:
  each asks a gate before it writes, in its function or its named caller, or says why its path is never from data
  (``test_native_c_write_sinks``).
* **When a write is judged.** When a confined script set an input of a data-driven path, when a script made,
  copied, appended or linked the data-block holding a path or an escaping name part, or when the writer's job began inside a
  script region (on a thread running agent code, or while a region
  ran: a script's own render, bake or viewport render, and every thread its job hands work to). Otherwise nothing
  changes: a person's render or bake of their own data writes everything while the agent works, whatever regions run
  meanwhile, and data a script set elsewhere (a relinked texture) never touches their outputs. A WM job's run begins
  where its thread starts (``WM_jobs_start``); a writer run synchronously begins its own; the viewport render holds one
  for its run and puts it on every step's thread. A task a thread pushes to a task pool runs under the pusher's job,
  and a task pushed with no job runs with none, whichever thread runs it (``task_pool.cc``), so the depsgraph's evaluation during a bake and a render's write pool write for the job that
  made them, and a person's job is never judged because an agent's job runs beside it. A write whose job is unknown
  (agent code writing for itself, a thread no job made) is judged by its inputs alone; a path agent code passed
  itself was judged where it passed it, and the file gate judges that write.
* **What a judged write must be.** The expanded path passes the same work-folder and startup checks as a
  direct script write (item 2), plus per-chat steering and typed confirmation checks where applicable.
  ``BPY_angelo_guard_output_allowed`` receives the tag for an exact typed vouch. Writers on evaluated data
  supply the original property. A captured WM job or synchronous ``OwnJob`` supplies its originating frozen pin,
  including when its work reaches the writer's task pool or runs under a ``RefusalScope``. A tagged write with
  no attributed invocation uses shared roots. ``BPY_angelo_guard_folder_allowed`` requires recursive authority
  and checks existing children before a writer uses the folder as a unit. The writer reports refusals through
  its failed-write path.
* **A path a script set never leads where the script could not write** (the review of 9533c52a698, SHOULD-1).
  Each declared RNA instance keeps a 64-bit fingerprint of every value a confined script stored there, each with
  the chat that stored it, so a matching value follows its setter through Undo and Redo however many values came
  since (a turntable's views, a per-frame loop). When different chats stored the same value, it grants neither chat
  authority. A value no script stored answers as the person's, and a new value from another chat answers that
  chat. After the first committed value beyond 65,536 distinct values on one instance, further unrecorded values
  require judgment with no chat authority. Existing votes survive, and updates to them use in-place lookup
  (about 768 KiB at 10,000 values, 3 MiB at the cap). An overflowed unidentified history can also mask a vote
  on an identified instance of that owner and property. String values are compared by a 64-bit prefix of
  their SHA-256 digest.

  In 2.3.0, the native runner for ``angelo_execute_python`` opens a writer-provenance scope on the thread that runs
  the call. An identified input's entry value and vote are the ones it holds immediately before that chat first
  edits it in the call. Earlier operations in the call can set that value without casting a vote. Every accepted
  store votes during the call, including a temporary destination used for a preview. After execution, result read-back
  and confined cleanup, the runner restores the entry vote if the same live Main, owner allocation, data allocation,
  owner session UID and instance key hold the entry value and the path context still matches. The check includes
  the blend path, the input's library base when linked, the working directory for paths that can use it, the
  Multires mesh, and the template variables the writer uses. Save As to a different blend path after the input's
  first edit keeps the new vote even for an absolute destination. Replacing a File Output item keeps the new vote
  as well. If Undo replaces the watched Main during the call, that call's scope keeps its votes. The runner
  withdraws an entry vote the call added when none existed and otherwise puts back the prior vote, including a
  different chat's vote or a mixed vote.
  Other values keep their votes. Job threads, unidentified instances and stores without an effective chat keep
  their ordinary voting behavior. An intervening store to the same instance outside the scope, a changed rejection
  or an unreadable path context leaves its votes in force.

  The runner closes the scope when the call returns or raises, including a refusal or timeout that unwinds the run.
  A job started by the call is still judged. If the entry vote was restored, a job that reads the input after the
  call ends uses that vote. A same-value store followed by starting a job in that call can therefore leave the
  job with a prior chat's vote when the job reaches the writer.
  Putting a value back in a later call is a new choice: it votes for the chat that set it, so the person's later
  render over existing files at that path is judged. When a known path choice caused the refusal and the writer can
  use confirmation, typing or picking the setting again records the person's own choice. An owned job's root
  restriction gives the ordinary refusal. The person's write to a closed chat workspace asks for another destination.
  A changed refinement alone, unknown provenance, an unbegun job, or a write from an agent's job gives the ordinary
  refusal. Unconfined edits add no setter record. A path inherits
  its data-block's maker when no setter answers. A name part inherits the maker if the name can leave its
  folder through a leading separator, drive or ``..`` component. File Output
  compares the path the compositor built from Directory, file name and item name with the expanded Directory.
  It joins the inputs before substitution and compares normalized path components using the compositor's
  template variables. An inherited ``{node_name}.png`` can stay inside the chosen folder, as can a leading
  separator from ``{blend_dir}/`` after the join on POSIX. A parent component formed by expansion can take the
  name outside Directory and bring in its maker's vote. The original RNA identities supply the setter votes,
  and the file gate still checks the destination. An appended script-made image
  carries its maker's provenance until a later script chooses its path. A default item name such as ``Beauty``
  leaves that choice to the folder input.
  The locations that carry script provenance must agree with the writing chat to reach its folder. A changed
  refinement still triggers the destination check for a data-driven write. If only refinements were set, the
  check grants no chat authority. Changing the render format therefore allows another chat to choose its own
  output path, while changing the name of a File Output item still affects which chat can write its file.
  Mixed and unknown location provenance close every chat folder. Within the data-block's session UID, the record
  names a bake by its modifier's persistent UID and bake ID, a modifier by its persistent UID, a File Output item
  by its node and item identifiers, and a node by its identifier. Other records use the instance's RNA path or
  its identifier within the owning modifier. Undo and array reallocation can preserve the same instance record.
  The records use a stable identity for each chat UUID, so a restored chat can use its earlier data with a new
  execution handle. A retired handle opens no folder.
  A declared store marks the input pending on its owner before the write, including changes to the instance key.
  While pending, its provenance grants no chat authority. The gate commits the effective RNA value once, after
  uniquification, clamping and any matching update callback. An unmatched store settles at the next declared
  edit or confined scope exit using its captured value. An unchanged rejection or an update that puts back
  the pre-store value changes neither the votes nor the overflow state. A changed rejection records a zero for
  the observed value. That zero survives a later temporary store, restoration or Undo. A rejection whose value
  cannot be read temporarily requires judgment for every value. Native callers that use ``StoreWithUpdate`` must
  make its matching ``Update`` the next declared edit on the thread. If another store intervenes, the first
  store settles at its captured value and a later update cannot amend that record.
  A writer called inside a pending update can be refused before the callback finishes. Enabling disk cache on a
  saved document with simulation frames in memory can trigger this limit during their conversion to disk. A refused
  conversion reports the failed output, keeps the memory cache, and rolls back the disk-storage switch.
  The place must be one the script itself could have changed: never a private folder (Angelo's state,
  Media Studio's library, any folder kept for Angelo's own writes), a startup folder (the updates folder among them),
  a tool-output folder (every unsaved document's downloads, in this and other Angelo processes) or a share
  (``Folders::steered``: the confined judge's own answer, with nothing noted). This is the person's later render, bake
  or image or text save of what a script pointed there, and a job a script started. Angelo's own writers name their
  paths in code (a copy saved into Media Studio or a flow, a job's render into its staging, a bake's copies, a
  reference picture): each runs inside ``owned_paths.angelo_writes()``, and a job begun there carries its declared
  roots to its threads (``angelo_writers::Job::own``). Only those roots exempt a write from steering. An Angelo job
  needs a declared root to write any chat folder, even with untagged data. On a confined
  thread the scope marks nothing (``test_native_fixed_folders`` pins every copy save and the job runners' start).
  An explicit image path passed to ``save(filepath=...)``, ``save_render(filepath=...)`` or ``image.save_as``
  is checked at the call and by the file gate when a script writes it. Tile numbers and suffixes can refine that
  filename. The tag names the data the person edits. A writer
  that runs on an evaluated copy (a cache, a fluid domain, a Dynamic Paint surface, a proxy build's copy of a strip)
  gives the original's, where their typed value is kept. A folder a writer fills without asking per file is judged by
  ``BPY_angelo_guard_folder_allowed``; Mantaflow writes its own files below a fluid cache's folder, so that folder is
  what is judged.
* **What confirmation covers.** The judged writer supplies the setting and the file or directory from which
  it derived the output. The typed tag matches the original property and the confirmed spelling, including a
  directory-only render setting's trailing separator. Templated settings also match the document path at
  confirmation. The gate checks the writer's actual destination and its resolved containment. A link below
  the writer's directory cannot redirect the confirmation into a different folder, and reselect guidance is
  only shown when reselecting that setting can authorize the destination. A confirmed setting cannot
  give a confined writer authority or open a chat workspace to the person's job.
  An agent-chosen render output path, compositor File Output Directory or Geometry Nodes bake folder (the
  modifier's directory or a bake's custom Path) is never confirmed: typing or picking the same value, or the
  person's own Bake or Delete Bake, leaves the write refused, without reselect guidance, until the person sets
  another value (whose history holds no agent vote), as in R12.
  Known limit: on POSIX, if a confirmed templated destination (for writers that keep confirmation, such as
  external texture bakes or Dynamic Paint) expands through an ancestor symbolic link outside the approved
  destination, write-time containment resolves the expanded anchor after that link rather than re-checking the
  ancestor link against an approved root.

  * Render outputs, compositor File Output nodes, and Geometry Nodes disk bakes do not confirm an agent-chosen
    or unchanged inherited destination: typing or picking the same path, or invoking Bake or Delete Bake, keeps
    the write refused until the person changes the setting to a different value (whose history holds no agent
    vote; a genuine native change to a new path remains confirmable even on a script-originated owner or after
    a format-only agent edit).
    Deleting or rebaking a Geometry Nodes disk bake removes ``meta`` and ``blobs`` directly while keeping the
    bake root and modifier directory in place.
    Known limit: a Geometry Nodes custom Path's control is disabled while baked, so an agent-chosen or
    agent-duplicated custom bake folder stays refused for Delete Bake and rebaking while its bake exists.
  * An external texture bake derives its filename from the confirmed file and its object, material and tile
    names. A Dynamic Paint sequence uses its confirmed Output Path for that surface's own frames, including
    subfolders supplied by its output names.
  * A point cache with an external Path uses its own typed directory. An internal disk cache derives its
    folder from the saved document and has no Path control. On refusal, a synchronous bake cancels
    with the failed path in the operator's error reports. A background bake reports through its job.
    Known limit: an internal cache's name an agent changed in one call and put back in a later call stays the
    agent's choice, and the cache has no Path field to choose again. The person's Bake is refused until the
    cache gets a new name or an external Path. A put-back within the same call is restored with the call.
* **What a refused job reports.** A fluid bake refused before starting leaves the cache state and pause
  frames untouched. Its report carries the complete diagnostic. After starting, point-cache, Geometry Nodes,
  fluid, Dynamic Paint and Ocean bakes use the first failed output from the job's writer or an evaluation
  task before publishing completion; Mantaflow propagates save failures and their failed filename back to
  C++ so the cache stays unbaked, and point-cache bakes settle their baked flags after the final
  frame-restoration evaluation so cache flags and operator status agree. A Geometry Nodes rebake or deletion
  asks the writer gate for every requested bake before it deletes any bake or resets any cache, so one refused
  destination leaves every bake of the batch as it was; it then deletes each bake's metadata and blobs directly
  while keeping the bake and modifier directories in place. Known limit: a filesystem failure while deleting (a
  read-only or locked file) is reported, but bakes deleted before it stay deleted and the failing bake can be
  left partly removed. Known limit: on Windows, recursive deletion follows a directory junction manually placed
  inside an authorized ``meta`` or ``blobs`` directory, because the writer gate checks the named bake
  directories before removal rather than inspecting each descendant.
  A File Output error identifies the failed
  image in the render's reports, while other permitted outputs can still be written. The report retains the
  English diagnostic beside the localized text for the agent. Files successfully written before a later
  failure may still exist on disk.
* **Cost.** The registry in ``BLI_angelo_writers.hh`` is shared by
  every writer declaration and the setter. A confined set of any other property records only owner-level history
  for diagnostics, so setting vertex coordinates builds no per-vertex RNA keys or digests. Declared inputs record
  the owner session UID, type and property, a stable instance key and a bounded history of scalar values or string
  digests. A call shares one Main lifetime watch. Each snapshot watches its owner and watches data separately when
  the data is distinct. It records the blend path at the first edit and gathers any input-specific path context.
  A local ID name needs no working-directory lookup or path-context digest. At exit, only an instance whose entry
  value received an in-scope vote can reach read-back and path-context comparison. An unconfined RNA set makes
  the usual confinement check without accessing the records.
  RNA callback dispatch checks for the matching declared store before attempting to record an update. An ordinary
  untagged path needs no path resolution. An evaluated cache writer resolves its original data only when a recorded
  property or a judged write needs it.
  File Output reuses its finished path and template map, with a directory comparison per item and view and one
  extra substitution only for a templated Directory. The comparison supplies the prefix of the actual filename
  for any later confirmation check. The setter benchmark does not measure a multi-pass, multi-view render.
  ``test_blender_chat_writer_set_cost`` reports ns/set for a
  million ``MeshVertex.co`` writes and 50,000 sets each of ``render.filepath`` and ``render.resolution_x`` per
  sample, in and out of confinement. The latter two include their existing path check and update, respectively.
  It also reports the median and p95 for 10,000 distinct ID renames followed by allocating and freeing 4,096
  scratch meshes in the same call. Timings cover the renames, the scratch operation and the whole call, in both
  arms. The receipt includes paired differences and raw samples for comparison across binaries.
* **The writers that ask, and their inputs:**

  ===============================================  ================================================================
  Writer                                           Inputs (the tag first)
  ===============================================  ================================================================
  render frames and stills, placeholders,          scene ``filepath``, ``use_file_extension``, ``file_format``,
  movies (``pipeline.cc``, ``image_save.cc``,      ``media_type``, ``format``, views' ``file_suffix``,
  ``movie_write.cc``), the viewport render         ``use_multiview``, ``views_format``; with templates the scene's
  (``render_opengl.cc``)                           ``name``, ``camera``, resolution and frame rate, and the
                                                   ``name`` of its camera and of every camera a marker binds
  File Output node (``FileOutput::save``)          node ``directory``, ``file_name``, item names, format;
                                                   the scene's view suffixes and template values
  point caches: frames, clears, renames            external cache ``filepath``, cache ``name``, ``index``,
  (``pointcache.cc``)                              ``use_external``, ``use_disk_cache``, ``use_library_path``,
                                                   the owner's ``name`` for an unnamed internal cache
  geometry-nodes bakes: meta, blobs, removal       modifier ``bake_directory``, bake ``directory``,
  (``object_bake_simulation.cc``,                  ``use_custom_path``, ``bake_target``, names
  ``bake_items_serialize.cc``)
  fluid cache folders (``fluid.cc``,               domain ``cache_directory`` and file formats
  ``physics_fluid.cc``)
  ocean bake frames (``ocean.cc``)                 modifier ``filepath``
  Dynamic Paint sequences (``dynamicpaint.cc``)    surface ``image_output_path``, ``output_name_a``,
                                                   ``output_name_b``, ``image_fileformat``
  external bake images (``object_bake_api.cc``)    scene bake ``filepath``, ``use_split_materials``,
                                                   ``use_automatic_name``, the object's and material's ``name``
  sequencer proxies, image and movie               proxy ``directory`` and ``filepath``, the strip's folder and
  (``proxy.cc``, ``movie_proxy_indexer.cc``)       file names, the editing's proxy storage
  clip proxies (``movieclip.cc``,                  clip proxy ``directory``, ``filepath``, ``use_proxy_custom_directory``
  ``clip_ops.cc``)
  image save, Save All, the close dialog's         image ``filepath`` (also ``filepath_raw``); sequence, movie or
  "save modified images" (``BKE_image_save``)      tiled ``source``, tile number and separate-view suffixes when used
  text save (``text_ops.cc``)                      text ``filepath``
  unpack to original or local files                the data-block's ``filepath``, ``filepath_raw``, ``name``
  (``packedFile.cc``)
  ===============================================  ================================================================

  FFmpeg opens its files itself, past Blender's file operations: the movie writer and the proxy builder ask the
  confinement's file gate before ``avio_open`` as Blender's own file operations do. So does reading a sequencer strip:
  ``strip_add.cc`` asks the gate before a movie strip's ``openanim`` (each view of a multiview movie) and a sound
  strip's audaspace open, for the Python API, the add-strip operators and C alike. ``strips.new_movie``,
  ``new_sound`` and ``new_image`` take their ``filepath`` as a file path, as ``bpy.data.*.load`` do, so the call is
  judged first. A plain-string path parameter would escape that judge: ``test_native_rna_path_parameters.py``
  classifies every one.
* **Strings that name a place** (Ruling 11). Every RNA string a script can set that names a file, a folder or an
  address Angelo's own process later reads, scans or fetches is judged when it is set.

  * Files and folders are typed as such:

    * the project and Preferences asset libraries' ``new(directory=)``;
    * an extension repository's ``custom_directory``;
    * ``CacheFile.layers.new(filepath=)``;
    * ``RenderResult`` and ``RenderLayer`` ``load_from_file``;
    * ``StudioLights.load`` and ``new``.
  * Strings no path subtype fits are listed in ``PLACE_STRINGS`` (``bpy_angelo_guard_confine_ops.cc``):

    * an address (every ``remote_url``, as a property or a ``new()`` parameter): any value a confined script gives
      it is the network, refused;
    * the file browser's folder, a byte string: judged as a path (``bpy_rna.cc`` asks for byte strings as for
      text).
  * ``test_native_rna_path_parameters.py`` scans every RNA string property and function parameter named like a
    place. Each must be a path subtype, a listed place, or classified as no place with why (a data path, an archive's
    object path, a value Blender hands to an add-on's callback, a button the person clicks). A new one fails it.
* **Writers that need no gate.** Exporter jobs (Alembic, USD), sound mixdown and every operator whose path is its own
  property write that property's value, judged at the call. The sequencer's disk cache and autosave write to folders
  from Preferences, which scripts can't change. No bundled Python code writes a file from data in a handler, so none
  needs a Python-callable gate. How that was found: every module under ``scripts/`` (``addons_core``, ``startup``,
  ``modules``, ``freestyle``) that adds a ``bpy.app.handlers`` callback, by a list's ``append``/``insert`` or through
  ``getattr(bpy.app.handlers, ...)``, was read for file writes (``open`` for writing, ``write_bytes``/``write_text``,
  ``shutil`` copies and moves, ``os.replace``/``rename``, ``Image.save``/``save_render``, save and export operators).
  Of the sixteen outside Angelo's add-on, none writes a file in its callback (``addon_utils``' extension-repository
  callbacks write only into folders from Preferences). The Freestyle SVG exporter is an extension, not bundled, and
  Angelo's own add-on is read by ``test_native_write_sinks``. Bundled Python that writes outside a handler writes its
  operator's own path property (judged at the call) or saves through ``Image.save``/``save_render``, which run
  ``BKE_image_save``'s gate with the image's inputs; ``image.project_edit`` names its file after an image and an
  object but always picks a name no file has. A Python writer an add-on the person installs runs in a handler as
  their own code.

What is not covered (residual risk)
-----------------------------------

* **A background job's output folders, between two checks.** A job's writer (a render, bake, cache or export, the
  video encoder) writes into its staging folder by name, and the job checks that the folders on the way are the ones
  it holds before the writer starts, on every progress check and before publishing (:doc:`long_jobs`, "Files"); a
  mismatch stops the job and publishes nothing. The job registers its staging folder with the confinement as it
  takes it and retires it when it ends; while registered, the folder is protected like Angelo's other folders: an
  agent script can't move it or a folder holding it, and makes and moves no link. A script's move already under
  way as the job takes its folder, and changes by the person or other programs running as the same user, are found
  by those checks instead: the job stops at the next one. The confinement doesn't cover the person's other programs:
  they can already write anywhere such a change could lead. (Not a route: a move the guard checks while the folder
  is registered is refused, and a check that finds a mismatch stops the job before it publishes.)
* **Other spellings of a private folder named before it existed.** Folder names compare by spelling (letter case
  folded for ASCII letters on macOS and Windows, exact on Linux) and, for a folder that existed when Angelo named it,
  by identity. A spelling the file system takes as the same name (case beyond ASCII letters, a composed or decomposed
  accent on macOS, a case-folding volume on Linux) is matched only for such an existing folder. Comparing every
  spelling a volume accepts is planned for a later release. (Route: Some private folders, in another spelling.)
* **An add-on calling the render engines' internals out of order.** Outside scripts, an add-on the person installed
  can call ``_cycles`` or ``_bpy_hydra`` in an order their own engines never do and crash Blender, as in stock
  Blender. Scripts can't (Native code, above). (Not a route: an add-on the person installed, outside any script.)
* **Which step of a render reaches which internal.** Inside a callback of a render engine registered outside any
  script, the gate checks the engine, the method and the frames, not which internals that step calls: the stock
  engines' own code decides that, with no agent code between. (Not a route: the engines' code, not a script's.)
* **A view or wait ended outside a script while a script's maker ran (Windows).** If an add-on outside scripts
  unmaps a view or unregisters a wait at the very moment a script's ``MapViewOfFile`` or ``RegisterWaitWithQueue``
  returns the same number, the script can keep that number, and later end or query whatever reuses it. Ownership
  that follows each object's native lifetime is planned for a later release. (Route: Angelo's own running state,
  until it restarts.)
* **A render's texture cache.** With the scene's Texture Cache and Auto Generate options on (a script can turn both
  on), a Cycles render can write ``.tx`` files for its image textures while it renders, natively and without a
  per-path check. Where they go follows Cycles' own rules: the texture cache folder in Preferences (resolved against
  the open file or the image's folder when it is relative), or, with none set, a ``blender_tx`` folder beside the
  image, so an image a script points at another folder can bring such a folder and files there. Checking these
  writes is planned for a later release. (Route: Your scene, and files your later writes make or remove.)
* **A render engine freed by code its own render runs.** If code running inside a render engine's own native call
  (a render statistics handler, for example) frees that render engine, by unregistering it, Blender frees it while
  the call may still use it, as in stock Blender, and Blender can crash. For calls on other threads, each renderer
  waits a bounded time (about five seconds) before Blender goes on. Deferring the free until those calls end is
  planned for a later release. (Not a route: Blender's own render order, outside the confinement; an upstream fix.)
* **Secrets Angelo holds in memory leave through the script's output.** A script can read what Angelo's Python
  holds (a provider key loaded from its record, an access token, a local endpoint's key) and print or return it:
  the result goes to the model provider as the tool result. Refusing the network does not stop this. It is
  inherent while keys live in the Blender process; the helper-process design moves them out
  (helper-process-design-2026-11-15). (Route: Secrets Angelo holds in memory.)
* **Objects shared in place.** The journal sees namespaces, classes, registries and the lists named above; an
  installed object's own attributes and contents (a third-party add-on's settings object, an instance's list) are not
  watched, so a script can change them in place, in the same process. Angelo's modules, classes and instances stay
  reachable too (``sys.modules``, a registered operator class, a bound method in a handler list, a thread's target),
  and so does the state they hold: ``threading.enumerate()`` hands a script Angelo's running threads, their targets
  and the arguments they were started with (v200-piece7b's finding), and a value it rebinds in place during its
  region reaches what Angelo's threads read then, not only what they return. That state can't make Angelo write, replace or delete a file outside its own
  folders, what it made and what was vouched for, signal other programs, or send its credentials elsewhere, from any
  entry point: the sinks check C's facts ("Every write by C's facts"). Inside a folder Angelo made or adopted (an
  engine project's working folder, the downloads folder, the updates folder) a script that changed Angelo's state
  can aim one of Angelo's own writes at another file in that same folder, never at one with another name elsewhere.
  It can make Angelo misbehave or show wrong state until it restarts. Full isolation (agent scripts in a helper
  process, where nothing of
  Angelo's is in reach) is planned for the release after 2.1.0. (Route: Angelo's own running state, until it restarts.)
* **Options refused only while a script runs.** Some operators refuse an option to agent code only while it runs
  (``grant_guard.script_running``), not by the click ticket a guarded operator needs: Face Expressions' Remake Edited
  and Allow Large Meshes (:doc:`face_expressions`, "The agent"). A control a script leaves in the interface (in a panel,
  menu or header it draws), set to such an option, runs with it as the person's own when they click it later.
  Buttons a script draws never mint a click ticket, so guarded operators (:doc:`grant_operators`) are not reached
  this way. This is the deceptive-agent class, not an honest mistake. (Route: Angelo's own running state, until it
  restarts.)
* **Writers judged by their data (above).** Mantaflow writes its own files below the cache folder: the folder is
  judged, not each file. Python writers (an add-on's code in a render handler, such as the Freestyle SVG exporter) are
  not Blender's C writers and are not asked. Only RNA property sets are recorded (with the data-blocks a region
  made); the routes this leaves open are listed under "Known limits in 2.0.0" below. A writer thread no job made and
  no task pushed (a raw thread a library starts) writes with no job: its writes are judged by their inputs only.
  Python writers an add-on the person installed runs (a render handler of theirs) are not asked.
  (Route: Your scene, and files your later writes make or remove.)
* **Angelo's code acting on what a script gave it.** Angelo's code a script calls (``kit``) may look up its own state
  by a name the script supplied; it acts as Angelo's code does, with Angelo's checks.
  (Not a route: Angelo's code acts with Angelo's own checks.)
* **Import resolution the path finder doesn't do.** A module a script's region gained through a loader other than
  the path finder's, the interpreter's, or a finder the region found on ``sys.meta_path`` loading it itself (a zip
  import, setuptools' ``distutils`` shim, an editable install's finder) doesn't resolve on the file system without
  running that finder: it is dropped at the region's end and imported again, outside the script, when next needed.
  (Route: Angelo's own running state, until it restarts.)
* **Native code already loaded**: hostile code in an extension module loaded before the script. (The pipeline
  libraries are gated whenever they load, before a script or during one.)
  (Not a route: code loaded before the script, the person's own.)
* **Libraries' own I/O for paths no gate saw** (OpenVDB, Alembic, ffmpeg writers inside Blender). Their paths come
  from operator or RNA properties, which are checked; USD's go through the confined resolver.
  (Route: Your scene, and files your later writes make or remove.)
* **An existing callable placed in an object Angelo holds**: a builtin such as ``exec`` assigned to an attribute of
  an Angelo object (not a module, a registry or a class: those are journaled) stays, and runs with the arguments
  Angelo gives it. Script-made callables there are confined (above).
  (Route: Angelo's own running state, until it restarts.)
* **Installed code's own objects built from a script's values**: a callable installed code made on the script's
  behalf (a cache's bound method over an object it built from the script's arguments) stays unconfined. It runs
  installed code with those values, as any installed function the script calls does; script code it holds is
  confined. (Route: Angelo's own running state, until it restarts.)
* **Data a script changes in place** inside an Angelo object it reaches without a module (see "Objects shared in
  place" above): grant decisions read the C ledger (:doc:`grant_operators`), and what Angelo destroys, signals or
  sends its credentials to is checked against C's facts ("Angelo's own code"; every write, replace and removal by
  "Every write by C's facts"), but other behavior can follow the changed data until restart.
  (Route: Angelo's own running state, until it restarts.)
* **Defaults and attributes of Angelo's functions.** A script reading ``__kwdefaults__`` of a function that isn't
  its own gets a copy (changing a keyword default in place reaches nothing; setting it is judged as any attribute);
  a mutable value inside a ``__defaults__`` tuple, or another attribute an Angelo function holds, is shared in place
  ("Objects shared in place" above). (Not a route: a copy or a judged set reaches nothing.)
* **A GPU-less machine.** The escape checks render and composite on the CPU (Cycles, and the compositor, whose own
  default device is the GPU): on a Windows machine with no GPU, a background render that started a GPU context (a
  Workbench render on 9dcfb883ebb, a GPU composite on d106e84e26d) ended the process. GPU-less
  machines are out of scope by policy; 2.1.0's capability gate is where that crash is handled.
  (Not a route: a test machine's limit.)
* **Where C's write check stops.** On Windows a path is named as the file system spells it, every junction and
  link above resolved (``winpath.cc``), and a path with a junction or link in any component, or naming an NTFS
  stream (``name:stream``), is refused outside Angelo's sealed private folders; a confined script makes no link or
  junction at all. Every judge reads a Windows path in the one spelling Win32 opens (``windows_plain``): a
  ``\\?\`` path counts only when its plain spelling is the very same file (no trailing dot or space, no ``.`` or
  ``..``), and NT (``\??\``), device, root-relative and drive-relative spellings are refused; the confinement's own
  gate refuses ``\??\`` too. Keys compare case-insensitively (NTFS' default): in a folder made case-sensitive,
  two names differing only in case count as one. A store's held folder
  (the checkpoint store's and a job's staging descriptors) is checked when anchored: an object a script reached
  could hold another descriptor in its place. Code outside Angelo's package (another add-on) writes as it always
  did. The write audit reads the source: a target reached through dynamic dispatch it can't follow is not checked.
  (Not a route: a stricter refusal.)
* **A script-made callable held where it can't be replaced** (a tuple or another immutable holder Angelo keeps):
  counted in ``confinement_restored``. (Route: Angelo's own running state, until it restarts.)
* **Work a script left suspended** runs each later step as a region (above). If ``sys.monitoring`` has no free tool
  id (a debugger and a profiler both attached), it is closed at the region's end instead (it can't run again). An
  installed generator a script left (``os.walk``) is not watched: its steps run installed code (next item but two).
  (Not a route: the script's own work, still confined.)
* **While a script runs, Angelo's other threads see its in-region changes**: a rebinding in an installed module is
  journaled and goes back when the region ends, not before. Code the script put there runs confined whoever calls
  it, but what it returns is used by the caller (a rebound function that returns a proxy address, read by a request
  Angelo makes on another thread during the script). (Route: Angelo's own running state, until it restarts.)
* **Data a script leaves in installed modules**: by the journal's rule, data a script sets stays (a new value that
  is not code), and so do entries it adds in place to a list Angelo's Python holds (the warning filters inside a
  region; a ``gc.callbacks`` entry, whose callable runs confined when it is the script's). The import system's
  state is the exception (item 11): rebound, it goes back exactly; changed in place, the sweep puts it back at a
  script's end, but a step of suspended work skips the sweep, so in-place changes can remain until the next
  script's end. What such state can steer an import to is refused when it is a file a script wrote, in this
  session or an earlier one, or a rename or copy of one; a file a person later replaces at a path a script wrote
  stays refused to Angelo's own imports, until the person removes it or forgets the folder in Preferences.
  (Route: Angelo's own running state, until it restarts.)
* **The record of what scripts wrote is bounded**: a script's file whose content record was among the oldest past
  the newest 8,192 is known by its path only, and a copy of it elsewhere is not. A file the person writes with
  exactly the content of one a script wrote (outside installed folders) is the script's until the person forgets
  that folder. A file a script wrote that another thread of Angelo's renames while the script's region still
  runs is known by its old path only (identity and content are taken when the region ends).
  (Route: Your scene, and files your later writes make or remove.)
* **A library that sets an environment variable as it loads is refused in a script** (USD's ``usdGenSchema``, a
  schema generator: its variable would change USD's prim definitions for the whole process). The refusal names it a
  developer tool to run outside Angelo; such tools are not scene work. (``usdGenSchema`` also needs ``jinja2``,
  which Angelo doesn't ship.) (Not a route: a refusal.)
* **The environment view reads the process's environment with the interpreter lock held**; native code that sets a
  variable on another thread at the same moment races the read, as it races CPython's own use of it.
  (Not a route: a race of native code, not a script's.)
* **A ``tempfile.TemporaryDirectory`` a script makes** is removed when it is collected (confined), not at interpreter
  exit: its finalizer, like every finalizer a script registers, never runs at exit.
  (Not a route: when a script's own folder is removed.)
* **Installed callables with a script's arguments**: a callable installed code made on the script's behalf and keeps
  in its own state (a bound method of an object it built from the script's values) runs unconfined with those
  values, as any installed function the script calls does. What the script itself made from installed parts (a
  ``partial``, a ``weakref.finalize``, an ``atexit`` or thread-exit callable) is confined at the region's end.
  (Route: Angelo's own running state, until it restarts.)
* **Process state another thread of Angelo's changes while a script runs** is put back with the script's at its end.
  (Not a route: Angelo's state put back.)
* **Preferences**: a script can't change any, by design (a GPU device, a theme). It asks the person.
  (Not a route: a refusal by design.)
* **A driver's Python in a linked library** stays in that library file; it runs confined wherever it runs.
  (Not a route: it runs confined.)
* **Drivers' Python is not judged by the trust list.** It always runs confined, whoever wrote it and however it
  arrived (its code is ``<bpy driver>``, and its first evaluation arms the checks), so it can do nothing a script
  can't; and driver Python is common in rigs, where asking for every expression would break files that work today.
  A driver a script set or brought in keeps its expression but not its Python until the person edits it (above).
  (Not a route: it runs confined.)
* **The person's consent is theirs to give**: a script can open a file whose scripts are held back, so the auto-run
  warning appears; what the person allows there runs as theirs. (Not a route: the person's own consent.)
* **Trusted content runs as trusted**, whatever file it is in and whatever data it reads: a text the person
  trusted that executes another text's content (or a file's) runs that too. The list holds digests, not files.
  (Not a route: the person's own trust.)
* **Library overrides** (``BKE_blendfile_override``) make local copies of data already linked through the link
  function (entry rules above): a text can't be overridden, a style module's text stays linked (the trust list
  judges it at render), and an overridden driver's Python runs confined.
  (Not a route: judged as the link function judges.)
* **A local pipe a script makes for itself** (one instance, a fresh name) could be connected to by another local
  program in the moment before the process connects to it; the process's own connection then fails.
  (Not a route: a risk to the script's own pipe.)
* **Undo** restores texts through the same read (their mark is judged again by digest) and runs no Python itself;
  the background suite exercises the read and the execution gate, not the undo key in the UI. An **asset drop**
  goes through the same append and link functions as ``bpy.data.libraries.load``, which the suite drives.
  (Not a route: judged as an append is.)
* **OSL shader scripts** in a project are not Python; Cycles compiles them through a gated path entry.
  (Not a route: a gated path, not Python.)
* **The downloads of an unsaved document** are a tool-output folder: read, not changed, by scripts
  (``tool_output_folders``; registering it fails loudly rather than leaving it out).
  (Not a route: a refusal, read only.)
* **Threads that already exist**: Angelo's own pools and consumers run only ``guard_work`` items
  (``test_native_guard_work`` inventories them). An add-on's own pools are full trust.
  (Not a route: add-ons' own pools are full trust, not a script's.)
* **Deferred unregister and card list state** (``guard_work`` sites #1 and #3, 2.3.0). Unregister unwinds the
  deferred modules only through ``guard_work`` items, so a raw callable a script planted in that list is refused, and
  the card list helpers call only an exact, live ``weakref.ref``. Known limits (review-ag1-0341): an exception whose
  own formatting also raises, while unregister logs a failed module, stops the unwind before the remaining modules
  are cleaned up (``__init__.py``, ``unregister``); and the list-state checks cover the two weakref readers
  (``card_list_input.opening`` and ``acted``), while other readers of ``ui.list_keys`` still assume valid state:
  pointer motion through ``ui_kit_select.open_list``, and the keyboard through ``ui_kit_select.list_key``, which
  calls a malformed ``closed`` entry directly. (Route: Angelo's own running state, until it restarts.)
* **Hard links another program made** to a private file. (Route: Secrets Angelo holds in memory.)
* **A module a script reloads** gets back what it held at the region's end where the reload replaced code (a reload
  defines nothing: the script can seed the namespace it runs in), and so does a namespace a script had the import
  system's internals run an installed module's file into. (Route: Angelo's own running state, until it restarts.)
* **The Python stand-in** (host tests, a build without the C module) exercises a subset of the path, program,
  network and journal rules. Its closures can be walked. See "The Python stand-in" above for startup coverage.
  (Not a route: test-only.)

* **Audio servers on Linux.** Opening sound (a speaker, a sound strip, playback) has the audio library
  connect to JACK or PulseAudio, which can start that server for the person's session: a program a script did not
  start itself. (Route: Audio servers on Linux.)

Known limits in 2.0.0
---------------------

2.0.0 confines what an agent script does directly: its own writes, links, child processes and picks, and the paths it
sets through RNA properties, which Blender's writers judge when they write (above). A few *indirect* routes remain,
where a script prepares data and a write the person starts later (a render, a bake, a save, a copy) writes the file,
unconfined; stock Blender has no confinement at all. The maintainer chose to ship 2.0.0 with these documented (the
fourth and fifth re-reads of piece 10, 2026-11-17). The release after 2.1.0 runs agent scripts in a helper process,
out of Angelo's
process, changing Blender's data only through requests C records in full; its design must show how each one below is
closed (the 2.1.0 backlog lists them). Until then, review what an agent changed (output paths, image and cache paths,
names, File Output nodes) before you render, bake or save a document an agent edited.

Routes a script can use itself (closed by the helper process, in the release after 2.1.0):

* **With no Angelo window open, a script can overwrite your documents.** When an external app has Angelo run a
  script headless (no window), the script can write over your original document, the working copy Angelo edits and
  a resumed session's output through Blender's own writers whose path it sets (an image save, an unpack of packed
  data). These files are named for Angelo's own saves, and 2.0.0 does not yet tell those saves apart from a
  script's writers. (Route: Your documents, with no Angelo window open.)
* **A script can have Angelo bring in another chat's attachment.** ``angelo_attachment_file`` reads only the
  calling chat's snapshot folder, named by the chat's id (``attachment_file._chat_id``: its session file's name and
  its state's id, which must agree). Both live in Python state, which a script in Angelo's process can change in
  place, so a script that rewrites both, and adds a record of the other chat's attachment to this turn, can have the
  tool bring that file into this scene. The confinement still refuses the snapshot to the script itself. (Route:
  Angelo's own running state, until it restarts.)
* **After you connect an AI app, a script can rewrite that app's MCP settings file.** Once Connect has written an
  app's settings (``~/.codex/config.toml``, Claude's or Cursor's MCP settings), an agent script can rewrite that
  file the same way, for example to add a server the app then starts. Disconnect, or check the file, if an agent
  ran scripts you did not review. (Route: Files other apps run or read.)
* **Other files Angelo vouched for its own use, the same way.** An engine asset whose editor opened it in Angelo
  (``engine_link_assets``) can be overwritten by a script's writers in the session that vouched it. The coding CLI
  Angelo found and runs (Codex, Claude Code: ``cli_runtime.find_executable``) is not: it is recorded to start only
  (``owned_paths.vouch_program``, C's ``Scope::Run``: its real file through any link, never a write vouch, never
  dropped by narrowing or the oldest-first trim). By that record C starts it only while it is that very file,
  unchanged since it was recorded (identity, size and its times), so a write that reached it some other way, and a
  file a script made, is refused until Angelo restarts (the break-it reviews of 29b385a6645 and 4be92cfb84f). A
  program in an installed folder or a folder on PATH starts by those rules, with no such check; gltfpack, for the
  web export's KTX2 textures, is recorded the same way. (Route: Files other apps run or read.)

Routes that need your later write:

* **Changes that are not RNA property sets are not tagged.** Only a property set on a confined thread tags data.
  RNA *functions* and operators change data without it: ``ID.rename()``, ``image.replace`` (an image's file and
  source), ``file.find_missing_files``, collection functions (``new``, ``remove``, ``move``), ``foreach_set``, ID
  custom properties, ``marker.camera_bind``, and ``driver_add``/``keyframe_insert`` (values the animation system
  writes later). A writer whose path is built from such data does not judge the write, so your later render, bake or
  image save can write where the script steered it, over an existing file too. The same rule against escaping
  names applies at entry to ``ID.rename``, ``file_output_items.new`` and ``StripElements.append``. Those calls can
  still supply local names without a setter record. The registry gtest inventories compiled RNA string inputs
  whose names match declared name parts on the receiver or a returned type. It checks that each one asks the
  gate or has a source-based reason, such as an escaped modifier name or the maker attached to a new ID.
  Differently named parameters and operator arguments require tracing the value through to the writer.
  (Route: Your scene, and files your later writes make or remove.)
* **Tags are kept in the current process.** They belong to the data-block's session UID and the stable instance key.
  An RNA path can change when its enclosing data is renamed or reordered. After you save and reopen, revert or
  recover the file, or copy the data (Full Copy, duplicate, node copy and paste, append from your saved file), the
  new data-blocks get fresh session identities. Blender can reuse a modifier's persistent UID after a modifier is
  replaced, a File Output item identifier after an item is removed, or a node identifier after Undo rewinds the
  tree's seed. The earlier record can apply to a reused identifier only when the value also matches. A later edit
  or undo can restore exactly that same value. A bounded history covers older matching values while their
  instance key still identifies them. An unrecorded rename can change an RNA path key.
  (Route: Your scene, and files your later writes make or remove.)
* **A running writer can read original data on a job thread.** Render, compositor, proxy and bake gathers can read
  original lists, arrays and input values while the main thread edits them. This includes reading the values and
  instance keys for provenance. Pending stores and changes observed during a provenance lookup withhold chat
  authority. The writer's destination and its original RNA values are still read at different points in the job.
  The current gathers run where the job knows which inputs it will write. A job-start snapshot would miss inputs
  discovered later and edits the job reads during its run. (Route: Your scene, and files your later writes make or
  remove.)
* **A path you typed with a template accepts the template's values.** An output path you typed covers its own
  expansions: each ``{name}`` any one part, the last part extra digits and an extension. A script that renames the
  scene (``contract.pdf`` with file extensions off), sets a view's suffix or a project variable chooses which of
  your files it names. Project variables (``bpy.data.project`` variables, ``{blend_dir_lib}`` from a library's
  path) are not tagged at all. (Route: Your scene, and files your later writes make or remove.)
* **Which File Output node runs is controlled by the scene and the compositor graph.** A script can unmute or link
  one of your dormant File Output nodes or switch the scene's compositor node group. ``{node_name}`` records an
  RNA name set when that template uses the node. Initial item names from ``file_output_items.new`` go through
  Blender's name validation and still lack a separate set record.
  (Route: Your scene, and files your later writes make or remove.)
* **Some data is tagged under another type than the writer asks about.** A set through ``ImagePackedFile.filepath``
  (unpack to the original location writes there) is not seen by that writer. ``Image.filepath_raw``,
  ``SceneRenderView.camera_suffix`` and ``PointCacheItem`` use their writers' corresponding RNA aliases.
  The registry audit compares writable properties across RNA structs using the DNA field path and bit mask that
  makesrna emits. For manual getters it can compare a shared callback or an explicitly mapped DNA field. It
  cannot infer that distinct callbacks read the same field, that a composed getter such as ``MovieStrip.filepath``
  reaches a field also read separately, or that unrelated setters write a field as a side effect.
  A rigid-body world's cache is set through its scene while the cache
  names an object: a script-set external disk cache there is not judged (your bake can clear files named like it).
  (Route: Your scene, and files your later writes make or remove.)
* **Asset library files.** Save Brush or Pose Asset writes, and Delete Asset deletes, the file an editable asset
  library's ``Library.filepath`` names, ungated: a script that repoints it chooses which file your save overwrites
  or your delete removes. (Route: Your scene, and files your later writes make or remove.)
* **Writers not yet inventoried.** ``c_write_sinks`` scans the common file-writing calls only: ``.blend`` writes
  (``BLI_open_replacing``), renames and deletes, OpenEXR and OpenImageIO writes, the render texture cache
  (``blender_tx`` folders beside images), Cycles' compiled shaders beside their sources and the callers of the
  helpers it lists are not checked site by site. (Route: Your scene, and files your later writes make or remove.)
* **Angelo's own writes below a folder it may write** are checked by folder: a file name from Angelo's state
  joined below it (a Windows device name, a stream) is not checked as a name.
  (Route: Angelo's own running state, until it restarts.)
* **A file browser's folder lists.** A script can set a browser's bookmark, system and recent folder entries
  (``bookmarks_active`` and the others move the open browser's folder; ``FileBrowserFSMenuEntry.path`` edits a
  bookmark), so your next confirm may land in a folder it chose.
  (Route: Your scene, and files your later writes make or remove.)

* **A Save As path an agent filled in.** A file browser's path is the person's pick once they confirm it: an
  agent that set an operator's path before the browser opened (a property's default, the last-used path) chooses
  what the person confirms without reading it. (Route: Your scene, and files your later writes make or remove.)
* **A geometry-nodes bake's default folder.** The object's and modifier's names are inputs only while the modifier
  has no bake folder; a bake or unpack that falls back to its default node folder otherwise is not judged by them.
  (Route: Your scene, and files your later writes make or remove.)

Usability limits:

* **An image or text an agent loaded from your folder counts as the agent's.** Saving it to its own file is
  refused; Save As and pick the path (your pick in a file browser is yours). (Not a route: usability.)
* **After an agent opens your project, "render beside my file" works only after your own save** (or your own open):
  a document a script opened is no create-beside anchor until then. (Not a route: usability.)
* **A refused multires file on a mesh an agent made.** After Save External, each later save of the document whose
  external write is refused keeps the displacements inline in the .blend instead (nothing is lost), with only a
  line in the log saying so. (Not a route: usability.)
* **Animation evaluated while a script runs** on the main thread can mark your data as set by the script (an
  evaluated copy shares its original's id), so a later save or render of that data may be refused.
  (Not a route: usability.)

Fixed in 2.1.0 (found by review after 2.0.1 shipped; each was in 2.0.0 and 2.0.1):

* **Network through FFmpeg** (BREAKIT reread-r210-1c2c4edaf48 M-1). The bundled FFmpeg has network protocols, and
  every open took the path as given, so a script's ``aud.Sound("http://...")`` (or a movie, a strip, a movie
  clip, an encoder) connected out as native traffic no audit event sees, and a URL left in data did the same when
  Angelo loaded it later. Every FFmpeg open in Blender and audaspace now allows only the ``file`` protocol, and a
  confined script's path that names a URL or protocol is refused before anything native runs, so no URL's host is
  looked up. On Windows a file name is a network name too (``\\host\share``, ``//host/share``, ``\\?\UNC\``,
  WebDAV's ``@SSL``): the confinement used to resolve it, which is itself the lookup and the SMB connection that
  sends the person's NTLM hash. The judge now refuses such a name by its text (NETWORK; break-it-confine-fixes-
  b31e34840ca MUST-2). Every other lookup the confinement makes on a name (whose a file is, which installed file a
  compile or a code object names, whether a module a region gained resolves where it claims, at a region's end too)
  goes through one opener or the stat-family helpers beside it, which never touch a share nobody connected; the few
  direct file calls left are listed with their reasons in ``test_native_remote_lookups``
  (``bpy_angelo_guard_confine_remote``; review-confine-fixes-3cb71ae002d MUST-1, review-confine-fixes-eddf9bcda75
  MUST-1). Each name is decoded once, strictly: a name that isn't well-formed UTF-8 is refused, because a decoder
  that drops bad bytes reads ``\x80\\host\s\x`` as ``\\host\s\x`` (review-confine-fixes-7a1bcdb652d MUST-1).
  The opener, the helpers and the identity lookups give the system that very decoding; the few calls left at their
  own sites give Blender the UTF-8, which its decoder reads the same way only because the check already proved it
  well-formed. A share counts as connected when Angelo's own folders were on it before any script ran, or when the
  system named it for a handle already open (a mapped drive). A private, startup or tool-output folder named later
  on a share nobody connected is still held, by its text, so a mapped drive's spelling of it is refused when it
  names the server the same way (SHOULD-2 of that review). Another spelling of that server (its full domain name, an
  address) is not matched: learning it would mean looking the folder up, which is the connection itself. A project
  on a UNC path is refused to scripts by its text; one on a mapped drive letter works. A link already in a folder
  (a symbolic link, junction or mount point, its 8.3 name, a chain, a relative one, a stream of one) whose target is
  a share nobody connected is refused as the network before anything follows it, in the judge and in every lookup
  (``open_for_lookup``), with Strict script protection on ("Known limits in 2.1.0": off by default), because opening a
  path through such a link is the connection itself (the iso-win probe on a544c4b4b4d: SMB 0 -> 2). The walk
  (``bpy_angelo_guard_confine_links``, its Windows probe in ``reparse.cc``) keeps a real, resolved prefix and never
  probes through a link it has not resolved: each existing component is opened in ``\\?\`` form without following it and
  its reparse data read, every offset checked; a target is followed only
  when it is a drive (``\??\X:\``), a share (``\??\UNC\``, judged by ``lookup_may_open``) or a volume
  (``\??\Volume{G}\``), a relative one against the link's real folder; ``\\.\X:`` is the drive as ``\\?\X:`` is.
  A target with ``..`` after a name (``J2\..\evil``), or any ``..`` in a target with a root of its own, is refused:
  Windows reads that ``..`` by the target's text, the walk by the folder the name really is, so the two could differ
  (MUST-A); a relative target's leading ``..`` is the real folder's parent either way and is walked, unless it climbs
  past its root, where Windows goes on into the object namespace (``C:\..\UNC\host\s``): refused (MUST-A'). A drive
  root is walked as what it stands for (``QueryDosDeviceW``): a ``subst`` drive as the folder or share it names, a
  volume or a drive letter mapped to a share as itself, a letter Windows can't name refused.
  Cost: a path on a local drive is first opened once, whole, with ``OBJ_DONT_REPARSE`` over the volume's device
  path; when that open succeeds, or stops at a missing name after folders that held no reparse point, nothing on the
  way is a link and the component walk is skipped (it cost ~4.3x the baseline at 12 folders on build3); any reparse
  point, any other answer, a ``subst`` drive, a share or a volume path is walked component by component as above.
  Every other target or device form, any error but "not found", unreadable reparse data, a name surrogate of another
  kind, more than 64 probes or 32 links: refused (break-it-confine-reparse-b7d499c M1-M4, S4, S5). Folders found plain
  are kept per thread by their exact text until a region starts or anything judged is moved, linked, made or removed
  (M5). A person's folder linked to a share they use, met while Angelo resolves its own folders before the first
  region, notes that share as connected (S3). On macOS and Linux a name inside a folder of the automounter's maps of
  any host (``/net``, and every folder a master map, what it includes or the mount table gives to ``-hosts``, to a
  program map or to a file map whose wildcard entry takes its host from the key, by its real spelling too:
  ``/System/Volumes/Data/net``; ``bpy_angelo_guard_confine_automount``) is remote by its text when its key is not
  connected (refused as the network; S6), and with Strict script protection on resolving never steps into one through
  a link (off, the default, an open through such a link is followed as in 2.0.1: "Known limits in 2.1.0"). A key
  mounted before the first script region, or holding one of the person's roots (noted before the first region, as Windows notes shares),
  is connected and stays usable: a studio's ``/jobs/show``, the person's own ``/net/nas``. A key mounted later stays
  remote whoever mounted it (Angelo's own later load of an image path a script set would mount one). The maps are
  read again only when their files or the mount table change, outside the lock lookups take. Maps that name their servers (``auto_home``, ``-fstab``, a file map with a fixed host) are the
  administrator's choice of host and stay as they are. With Strict script protection on ("Known limits in 2.1.0": off
  by default, as is the per-component check of a judge's resolve), the stat family, which raises no audit event, asks
  the same network check (M7; ``bpy_angelo_guard_confine_wrap_lookup``):
  ``os.stat``, ``lstat``, ``access``, ``readlink``, ``statvfs``, ``pathconf``, Windows' ``nt._path_*`` (behind
  ``os.path.exists``, ``isdir``, ``isfile``, ``islink``), ``_getfinalpathname`` (``realpath``),
  ``_getvolumepathname``, ``_getdiskusage``, and ``os.DirEntry``'s ``is_dir``, ``is_file`` and ``stat`` (``os.walk``,
  ``glob``, ``pathlib``), each following its last component as it does, and Windows' ``nt.listmounts``. Windows'
  ``_winapi.GetLongPathName``, ``GetShortPathName`` and ``nt._findfirstfile`` (``ntpath.realpath``) also read a
  folder's names, so they are judged as reads of it too (a private folder's names stay private) and refuse ``*`` and
  ``?``; ``_winapi.WaitNamedPipe`` waits only for this machine's pipes (``\\.\pipe\`` with no ``..``): another
  host's opens its ``IPC$`` share and sends the person's NTLM hash. On POSIX every ``DirEntry``
  call asks (``stat`` always calls the system, ``is_dir`` and ``is_file`` when the listing gave no type, and a name
  may have become a link since); Windows answers a plain entry from the listing and walks only a link. Blender's C
  lookups ask it through the file gate: every exported ``BLI_`` function taking a path that looks a name up
  (``BLI_exists``, ``BLI_stat``, ``BLI_is_dir``, ``BLI_is_file``, ``BLI_file_stat_mode``, ``BLI_file_attributes``,
  ``BLI_file_alias_target``, whose Windows shortcut target is asked before ``Resolve`` looks it up,
  ``BLI_dir_free_space``, ``BLI_access`` and so ``BLI_file_is_writable``, ``BLI_file_identity_hold``,
  ``BLI_filelist_dir_contents``), found by a scan of the class. A refused lookup raises the network refusal, or
  answers false where the function never raises (``os.path.isdir``); no private folder is judged by these, as before.
  The inventory finds which path-taking (and descriptor- or handle-first) functions of ``posix``/``nt``, ``os``,
  ``_winapi``, ``_overlapped`` and ``msvcrt`` CPython audits by calling each in a plain interpreter, with a name in a
  folder that does not exist or a descriptor of its own file, and stopping it at its first event; every event it
  finds, and every event the standard library's shipped source raises (``sys.audit``), must be one the hook judges
  or one that names no file (with its reason): an event the hook does not know passes it, as ``_winapi.CopyFile2``
  did. Every event CPython's own source raises is in a table generated from the
  release tarball (``tests/python/angelo_agent/cpython_audit_table.py``, by
  ``scripts/angelo/generate_cpython_audit_table.py``; the tarball checked against python.org's SHA-256, never
  committed), so a C event no call reaches counts too: ``fcntl``'s descriptor calls are judged as the descriptor's
  file, ``sys._current_exceptions`` (every thread's traceback) and ``signal.pthread_kill`` (one of this process's
  threads) are refused, and so are ``winreg``'s reflection switches. CPython raises
  ``sys.set_asyncgen_hook_firstiter``/``_finalizer``, not the documentation's ``hooks`` names: asyncio sets them in
  every confined loop, and the callable a confined thread sets runs confined whoever calls it. A descriptor by
  number (break-it-confine-reparse head-12 read): ``os.close``, ``dup2``, ``lseek``, ``set_blocking``,
  ``set_inheritable``, ``lockf`` judge the file it names as a read, ``posix_fallocate`` as a write and macOS's
  ``_fcopyfile`` as a copy, so a script never closes, replaces, moves or locks one of Angelo's private files (a later
  open would reuse its number); ``os.closerange`` is refused, as are ``os.login_tty``, ``tcsetpgrp`` and ``setns``
  (the process's state); ``msvcrt.get_osfhandle`` judges the descriptor and ``msvcrt.open_osfhandle`` (a handle by
  number) is refused, ``msvcrt.setmode`` and ``locking`` judge the descriptor. Windows' raw handles by number:
  ``_winapi.ReadFile``, ``WriteFile``, ``CloseHandle``, ``DuplicateHandle`` (its source handle), ``PeekNamedPipe``,
  ``ConnectNamedPipe``, ``SetNamedPipeHandleState`` and ``_overlapped.CreateIoCompletionPort`` judge the file the
  handle has open (``GetFinalPathNameByHandleW``; a file whose name can't be told is refused; a pipe's, a process's or
  an event's handle passes). The methods of ``_overlapped.Overlapped`` that take a handle (``ReadFile``,
  ``WriteFile``, the ``WSA`` receives and sends, ``AcceptEx``, ``ConnectEx``, ``DisconnectEx``, ``TransmitFile``,
  ``ConnectNamedPipe``) judge each handle the same way. A handle or descriptor that names no file (a pipe, a socket,
  a terminal, an event) is used, and any number closed, replaced, moved or locked, only while it is the very number
  a maker handed confined code while regions run (``os.pipe``, ``os.open``, ``os.dup``, ``socket.socketpair``,
  ``_winapi.CreatePipe``...) and nothing has ended or passed it on since: ``os.close``, a ``dup2`` onto it,
  ``FileIO.close`` (every ``io`` close and finalizer), ``CloseHandle``, and a socket's own close end it; a socket's
  ``detach`` hands it on as a bare number. The object's identity (device and inode, a handle's type) is only a second
  check: macOS reuses a pipe's at once and Linux gives every eventfd one, so it proves nothing alone (head-16 read),
  and nothing is held open, so the script's pipes and sockets reach their end. A file descriptor the script doesn't
  own may still be moved or locked when it may write the file, never closed or replaced. The script's own pipes,
  sockets, ``multiprocessing`` and asyncio pipes work; Angelo's (its stdio to the agent runtime, its IPC pipes,
  anything open before the region or made by its own threads meanwhile) are refused; ``print``, ``sys.stdout`` and
  ``logging`` write in C and keep working. An original captured before the install in a function's defaults or a
  class (``multiprocessing.connection.Connection``'s ``os.write``, ``os.close``) is replaced like every other
  reference. ``fcntl.ioctl`` allows only ``FIONREAD`` and ``TIOCGWINSZ`` while confined (``TIOCSTI`` would type into a
  terminal).
  Cost: on POSIX the real path of each absolute folder resolved without the
  network is kept until the next region, the next judged move, removal or link a script makes, or the next change
  Blender's C makes to which folders exist or where they are (a folder made, anything removed, a move:
  ``BLI_FileGate::folders_changed``; a content write such as a render frame keeps it), a new generation, as on
  Windows; so a stat in a folder already resolved costs a lookup, not one ``lstat`` per component. What a kept entry
  can miss is a link that appears after it was resolved. A confined script makes none (``link_refused``: no
  ``os.symlink``, junction or CopyFile2 link, no move of a link or of a folder holding one) and Blender's C makes none
  for it (``BLI_copy`` copies a link's content, ``BLI_create_symlink`` is compiled out); a link the person, Angelo's
  own unconfined threads or another process makes while a region runs is seen at the next region, exactly as before
  (the old clear on every C write never saw those either: they make no C write through the gate); what another
  process changes between a pathname preflight and the call can affect the file that call opens. POSIX
  ``BLI_open`` writes use a verified directory descriptor and check the opened leaf as described above. A traceback
  Angelo formats after the script stats the code's file name, which a script can set (``compile(...,
  r"\\host\s\x.py")``): data a script left, the class below.
  Nothing a script does makes a link appear at a path another operation already judged (M6): a confined move or
  rename of a folder that holds a link at any depth is refused, as is moving a link itself, so no confined move
  can put a link where a judged, lazy or derived path (an image's pixels read later, a UDIM tile, a cache, a
  native library's open) will be read. The tree walk follows no links
  (``bpy_angelo_guard_confine_tree``): a symbolic link, a name-surrogate reparse point (junction, mount point, WSL link;
  a cloud placeholder or deduplicated file is not one) or another file system mounted inside refuses the move, and so
  does a tree of more than 100000 entries or nested more than 128 deep (about 30 ms for 100000 on macOS, warm) or
  one it can't read; each refusal says which. The folder's own path is asked of the network check first. A share a drive letter is mapped to (``NetUseEnum``) counts as connected at any time,
  and a deviceless connection only if it was listed, OK, when the first script region began and is OK now: a
  connection made later may be one a script caused indirectly (Angelo opening a path it left in data, Explorer reading
  a planted ``desktop.ini``), so it never counts, and nothing is noted for good from the list or from an open handle's
  name (head-7 MUST-4). So a person's own link to a share they use keeps working, below a project folder and in a
  project opened after a script ran too, when the share is mapped or was connected at start; A share the document the person opens lies on is
  theirs too: Blender's own file read notes it, only while no thread is confined and no Python is on its stack (an
  event, the file browser, drag and drop, Recent Files, the command line; never an agent tool's open), so a UNC project
  they open after a script ran keeps working (a script's open, or one it queued, notes nothing; Angelo's own roots on a
  share are noted before the first region, and their setters refuse while confined). The agent's refusal is the plain network one and
  never names the share (it could otherwise ask the person to connect a share a script chose). Every network refusal
  names nothing, from every route (a path, a URL, a share, a host, a pipe, an entry point): its text is the reason
  alone and its ``what`` is empty, in C's ``refuse()`` and in the Python stand-in, since the script reads both and
  the agent reads what the script reads; the script knows what it asked for. Other refusals still name their path.
  (The 2.1.0 Windows share-notice proof on 1e19738 read the share in the agent's text when ``what`` was echoed.) The
  share is told to the person, on the console and through ``_angelo_guard.network_shares_refused()`` (``[(serial, share), ...]``,
  latest last, a serial per refusal; refused while confined) for the UI. The walk re-checks each folder it cached (its own attributes)
  before trusting it. Moves by other processes between a look and the open stay outside a script's reach.
  **Still open**: a remote name a script left in data (an image or sound path) is opened when Angelo loads that data
  later, unconfined, because FFmpeg's and Blender's file opens follow UNC names and 2.1.0 keeps no record of which
  read paths a script set (the helper process's records close it).
  The bundled libraries were swept for network calls (Linux build, 2026-11-20): no shared library
  Angelo ships imports one; the executable's come from FFmpeg (now files only) and libspnav, which connects only to
  the 3D mouse daemon's local socket at startup; Tracy and LLVM's socket code have network symbols in the library
  folder but are not linked into what ships. The macOS and Windows builds are not yet swept.
  (Route: Network shares, through a path.)
* **A program started through a sound server** (found by the coordinator's review, 2026-11-20; Linux builds, which
  ship JACK and PulseAudio). A script's ``aud.Device("JACK")`` let libjack start a server by running the first line of
  ``~/.jackdrc``, and PulseAudio could autospawn the ``daemon-binary`` its ``client.conf`` names; a script could
  write both files. audaspace now never asks either to start (``JackNoStartServer``, ``PA_CONTEXT_NOAUTOSPAWN``),
  for any caller, a confined script can't open an output device at all (PROGRAMS), and a script can no longer write
  either file or the rest of the audio stack's configuration (startup folders above; break-it-confine-fixes-
  b31e34840ca MUST-3). A person who relied on Angelo starting JACK starts it themselves now.
  (Not a route: closed in 2.1.0.)
* **Code deeper than 64 levels, and nested code under another name, ran unconfined after its region**
  (break-it-confine-count-14a2d702b19 MUST-1, break-it-confine-depth-5dc512c07e1 MUST-A). The taint walk stopped at
  depth 64, and taint was decided by file name, which marshal lets a script change for one nested function. Code is
  now the agent's by birth (made while a script runs, except the standard library's own code an import loads), the
  walk is unbounded and enters tuple and frozenset constants, and a walk that can't finish refuses.
  (Not a route: closed in 2.1.0.)

Still open in 2.1.0, failing closed (no escape): a script that execs installed or standard-library code can make it
agent code for the session, so Angelo's own later calls through it are refused (break-it-confine-depth-5dc512c07e1
SHOULD-2); a function a script builds from installed code with crafted bytecode is called installed by the
region's end (SHOULD-3 of the same review); both close with the helper process.

Cost and races: each confined property set takes one lock and records the instance's setter for each base type.
The cost on set-heavy scripts is unmeasured. ``benchmark_confinement`` measures the common cases. A writer's
first check of a declared input looks its type up in RNA from the job's thread, which can race an add-on
registering on the main thread.

Known limits in 2.1.0
---------------------

What a confined script can still reach, or what Angelo refuses that a person may notice, as of the branch that closes
the network and link routes (``bugfix/v2.1.0-confine-reparse-unc``). Each item says what it is, why it is open and what
closes it. 2.1.0 has no floor under deletions, overwrites or program starts made outside confinement (Rulings 19
and 20 moved the command floor and the delete floor to the next release): the payload most open findings were shown with
(``functools.partial(shutil.rmtree, ...)`` run later by Angelo's own code) runs as Angelo wherever such a route is open.

Open, reachable by a script:

* **Programs started, and files deleted, by code that escaped confinement.** A callable a script left that Angelo's
  own code calls later runs as Angelo: a program it starts and a folder it deletes are not judged in 2.1.0. A confined
  script itself starts no program at all, as in 2.0.1. The sandboxed script helper planned for the next release
  closes this.
  (Route: Angelo's own running state, until it restarts.)
* **No delete floor.** 2.1.0 has no process-wide check under deletions: a recursive or mass delete, truncation or
  overwrite made outside confinement (by Angelo's own code, an add-on, or code that escaped a script's confinement,
  as above) is carried out as the system allows, and is permanent; nothing is moved to the system trash instead. Only
  a confined script's own deletes are judged (by the rules above). A floor that refuses mass damage outside Angelo's
  own and temporary folders, and sends recursive deletes inside a granted folder to the trash, is planned for the next
  release; it did not pass its review in time for 2.1.0.
  (Route: Angelo's own running state, until it restarts.)

* **A name a script left in data, opened later by Angelo.** A remote name in an image, sound or cache path is opened
  when Angelo loads that data outside any script, because FFmpeg's and Blender's own opens follow UNC names and 2.1.0
  keeps no record of which read paths a script set. Path-typed RNA strings are judged when a script sets them (the
  place-string table), which narrows this to paths set another way. The helper process closes it: it records
  every path a script hands over.
  (Route: Network shares, through a path.)
* **Changes another process makes between a check and the open.** A link, a ``subst`` drive or a mount another program
  creates after a path was checked is followed by the open that comes after. No script can make one (links are never
  made or moved for a script), and the cached results notice such a change by the next script at the latest: Windows
  re-reads each cached folder's own attributes and asks its drives again each script; POSIX resolves folders afresh
  each script and after any change of folders Blender makes. An automounter map an administrator adds while Angelo
  runs is seen when it mounts its folder (Linux: by the next script) or within a second (its files' edits, and
  macOS's mount table, are read again at most once a second: Ruling 17).
  (Not a route: another program's change, which no script can make.)
* **A Windows shortcut (``.lnk``) resolved by the file browser for a script** uses Windows' no-tracking, no-link-info
  flags; this is pinned by a host test but has no red-and-green proof, because the effect depends on the link-tracking
  service the test machines may not run.
  (Not a route: it asks no share or service when confined.)
* **On Windows, a link already in a folder the script may read, whose target is a share nobody connected**, unless
  "Strict script protection" is on (below). A script's open or lookup through such a symbolic link, junction or mount
  point follows it and connects, as in 2.0.1; a name that spells the share itself is refused either way.
  (Route: Network shares, through a path.)
* **A lookup that names the network, or reaches it through a link, unless Strict script protection is on.** A
  confined ``os.stat``, ``os.lstat``, ``os.access``, ``os.path.exists`` and the rest of the stat family,
  ``os.DirEntry``'s ``is_dir``, ``is_file`` and ``stat``, ``realpath``, and Blender's own lookups for a script, ask
  the system as in 2.0.1: under ``/net`` (or another automounter map of any host) or ``\\host\share`` the
  lookup itself connects. On POSIX, an open through a link whose target lies under the automounter is followed the
  same way. An open, load or write that names the network itself is refused either way.
  (Route: Network shares, through a path.)
* **A number Angelo holds, used by a script, unless Strict script protection is on.** A pipe, socket, terminal or
  Windows handle of Angelo's (its link to the agent runtime, an IPC pipe) can be read, written, closed or replaced by
  a script that names its number (``os.write(fd, ...)``, ``os.dup2(mine, fd)``, ``os.close(fd)``,
  ``_winapi.WriteFile(h, ...)``), as in 2.0.1; a file's
  descriptor is judged by its file either way.
  (Route: Angelo's own running state, until it restarts.)

Strict script protection (off by default):

Ruling 17 keeps every layer whose cost is measurable against Angelo's own speed (not stock Blender's) behind one
switch, ``angelo_strict_script_protection()`` (``bpy_angelo_guard_strict.cc``), off by default; a confined script can't
change it. With it off nothing below costs anything, and with no script running nothing costs either way: on the Linux
bench (iso-linux, f74b0d6 against the release base, 30 interleaved rounds) every default row was within noise (a stat
+0.4..1.5%, a deep judge +0.5..0.8%, an import +1.6%, ``os.walk`` +1.0%, ``copy2`` +1.6%, modeling -1.3%, a
script-left callback -0.8%; the base's own p95 is 1.2..1.6% above its median), and Windows' deep judge was 208 µs
and 231 µs through a link (build3, 8be1419) against 284 and 309 before this branch.

* **Windows link walk.** A confined script's open, load or lookup on Windows walks the symbolic links, junctions and
  mount points on the way without following any (``bpy_angelo_guard_confine_links.hh``), and refuses one that leads to
  a share nobody connected, a drive letter Windows can't name, a target with ``..`` after a name or past its drive's
  root, and a folder whose reparse tag is neither a link nor a known data tag (DFS, ProjFS). Off, a lookup keeps
  2.0.1's check by the name's text and its full name, and a judge keeps the name's text and its resolved path. On the
  Windows build machine (build3, 9ffa158, median of 25 runs of 800 opens 12 folders deep): 212.7 µs per open on a deep
  local path and 236.4 µs through a folder link with it off, 341.1 and 480.6 with it on, against 284 and 309 before
  any of this branch's checks. Angelo still walks its own roots once at startup, so a person's folder linked to a
  share they use keeps that share connected.
  (Not a route: what Strict script protection adds.)
* **The stat family's network check.** Each confined lookup above (and each of Blender's own for a script) resolves its
  folders, one ``lstat`` and one automounter check per component, and refuses one that names or reaches the network;
  ``os.DirEntry`` checks every call, since a name may have become a link since the listing. On the Linux bench without
  it (iso-linux, df8356d): a confined stat cost +20% warm and +354% cold, a stat of a new file 12 folders deep +1222%,
  ``os.walk`` of 10,000 files 16 times as long, ``shutil.copy2`` of 1,000 files +18% and an import +10%. Off, those
  wrappers are not installed at all: ``os.stat`` and the rest are CPython's own (a wrapper that only passed the call on
  still cost +0.08 µs a call, +2.7% on a stat, script or not). Turning the switch on installs them, and off removes them
  (every module attribute and reference holds CPython's function again), each in one walk over the loaded modules.
  Turned on while Angelo runs, the walk reaches the modules' own references, not a copy something captured earlier in a
  closure or a ``functools.partial``, which keeps CPython's function (a script can reach such a copy): set the switch
  before scripts run. A pipe waited for and a lookup that reads a folder's names keep their checks either way.
  (Not a route: what Strict script protection adds.)
* **Which numbers a script made.** The makers (``os.pipe``, ``os.open``, ``os.dup``, ``socket.socketpair``,
  ``_winapi.CreatePipe`` ...) note what they hand a confined script; ``os.close``, ``dup2``, ``lseek``,
  ``set_blocking``, ``set_inheritable``, the locks, eventfd and timerfd, ``FileIO.close``, ``socket.detach`` and the
  Windows handle functions then act on a number that is no file's only when the script made it, and a closed number is
  the script's no longer (``bpy_angelo_guard_confine_made``). Tracked per run: turned on while a script runs, it applies
  from the next run, so nothing the running script made is refused. Off, none of these wrappers is installed (a wrapper
  that only passes a call on costs a measurable share of a close or a dup); ``_overlapped``'s network refusals stay.
  (Not a route: what Strict script protection adds.)
* **Definitions of the settings that widen what scripts may do.** With it on, the run-end sweep also reports a
  setting (Always allow scripts, the local CLI and login settings, Strict itself) whose RNA definition changed during
  the run, such as one redefined to read back its old value. Off, it compares none (two lookups per setting per
  run cost a script ~19 us on macOS, v210-rc bench): C still refuses every definition change a confined script
  makes, as in 2.0.1, so only unconfined code (an add-on, code that escaped) could redefine one unreported.
  (Not a route: what Strict script protection adds.)
* **Another interpreter, seen by any event it raises.** Once a second Python interpreter exists, every confinement
  hot path asks at every call (the counts it reads first are the main interpreter's). Always: CPython's event for a
  new interpreter, and importing or making a module of the ``_interpreters`` family in any context, under any name
  (matched by its full name, its last name or its file: ``x._interpreters`` made by ``_imp`` is the same extension),
  set that once Angelo's confinement is installed (the add-on's register, at startup). With it on, the audit hook
  also compares each event's interpreter with the main one (one call per event, measurable on macOS: Ruling 17).
  Strict off: an interpreter created by already-loaded native code that detaches its thread state first, or a family
  module made outside ``_imp`` by already-loaded native code (ctypes, C), is not seen. Nor is a family module that
  code running before the add-on registers (a startup script, an add-on registered earlier) makes through ``_imp``
  on Windows, where ``_interpreters`` is built in, or an interpreter later created from it
  (``_interpreters.create()`` raises no event of its own). A confined script still can't create an interpreter
  from such a module: the creation fails, as it did before these counts, and nothing it asks for gets out, during the
  script or after it (v210-rc build3 probes, on 2.1.0 and on the build it was cut from).
  (Not a route: what Strict script protection adds.)
* **POSIX: each component against the automounter.** A judge of an open resolves the path one component at a time;
  with the switch on, each component is checked against the automounter's maps, so a link whose target lies under
  ``/net`` is refused before it is followed. Off, the judge checks the whole name's text and resolves it as before.
  (Not a route: what Strict script protection adds.)
* **Turning it off may not last past a crash.** When the person turns Strict script protection off, the state
  folder's copy says Off at once, but Blender writes preferences only at a clean exit with auto-save on. If Angelo
  crashes, or Preferences auto-save is off, the preferences still say On at the next start, and On from either copy
  wins, so it comes back on: the person turns it off again. It never comes back off by itself.
  (Not a route: it errs toward the stricter checks.)
* **A direct write can show it on while it is off.** Unconfined code (the console, an add-on) that writes the
  stored value directly (``prefs["strict_script_protection"] = True``) skips the setting's update. The switch then
  shows On while C still has it off, and the checks Strict adds don't run until the next preference read or the
  person's press on the switch puts C in step; drawing the switch never corrects it, because drawing never writes.
  (Not a route: a confined script's write is refused by every route, this one included, so only code that already
  runs unconfined can make it.)

Refused where 2.0.1 allowed it (fail closed; a person may notice):

None of these was hit by any of 210 distinct agent scripts in 2,271 recent bench, scenario and gate logs, and in the
real-model 2.0.0 Windows gate traffic 1 of 1,298 tool calls was a script at all (the rest were typed tools); each
refusal says what to do instead.

* A script can't move or rename a folder that holds a symbolic link, junction or mounted folder anywhere inside, or a
  folder of more than 100000 entries or deeper than 128 folders: moving the files inside it works.
* A script can't copy a folder through Blender's own copy (``BLI_copy``), and a copy that would make a link copies the
  file's content instead.
* On Windows, a share counts as connected for a script's names and lookups only when a drive letter is mapped to it,
  when it was connected before any document loaded, when one of Angelo's folders lies on it, or when the person opened
  a document from it themselves (an agent tool's open doesn't count). Otherwise a name on it (and, with Strict script
  protection, a link to it) is refused, and the person is told which share on the console and in the chat.
* On macOS and Linux, a folder the automounter mounts after Angelo started (and holding none of the person's folders)
  is refused to scripts, as ``/net`` was.
* With Strict script protection on, the Windows link walk's refusals above (a drive letter Windows can't name, a
  link target with ``..``, an unknown reparse tag).

Known limits in 2.3.0: each chat's own folder
---------------------------------------------

The per-chat file gate runs in a process that shares Blender's in-memory document across chats. The script
isolation design gives each helper process its chat's own read and write root.

* **Shared in-process data.** Paths in Blender data can reveal another chat's folder name. The file gate checks
  execution and setter provenance independently of who knows the path. A script can still change a shared object
  such as a list of names that another chat's own code later uses to construct an explicit request. The receiving
  code acts with its own chat's authority when it passes those paths to a writer.
  (Route: Angelo's own running state, until it restarts.)
* **Angelo's own job roots.** Angelo's own writers declare their paths in code (``owned_paths.angelo_writes``).
  A handler can affect the names written under those roots. Paths outside the roots follow the ordinary steered
  rule, and a chat folder always needs a declared root for an Angelo-owned job to write there. C keeps each
  distinct set of declared roots for the rest of the session (``intern_roots``, bpy_angelo_guard_confine_writers.cc):
  about 0.3-0.5 KB per distinct job staging folder or own save target, so roughly 0.5 MB per 1,000 such jobs or saves,
  freed at quit; a lookup reads only its own set. (Not a route: memory only.)
* **Chats on one saved document.** They share that document's folder, as before 2.2.0; only an unsaved document's
  chats each have one of their own. (Not a route: one document's folder, shared as it was before.)

Each chat's own folder: cost
----------------------------

What the per-chat folder adds to a script run is the chat id parsed from the call key and interned once (a lock and a
scan of the chats seen this session), one thread-local scope pushed and popped, and, per judged path, one more key
comparison per registered parent (one in the app). Measured on Linux (c2d-highcpu-56, release build, background
Blender, ``tests/python/angelo_agent/bench_chat_workspace.py``: the same build, a run for a chat and a run for no
chat alternated ABAB, 20 rounds after 3 discarded warm-ups, every round counted):

* a one-line script's admitted run: 1218.0 µs for a chat, 1216.5 µs for none (median difference +0.6 µs; the
  chat side's quartiles 1212.6 to 1223.1 µs);
* an ``open`` and ``read`` in an ordinary folder inside a script: 35.05 µs for a chat, 34.74 µs for none (median
  difference +0.3 µs);
* the same in the chat's own folder: 54.8 µs (quartiles 54.6 to 55.0). The shared folder before 2.2.0, measured the
  same way on a build from before this change: 48.7 µs (another branch's build: the judge's code for that folder
  is the same, the rest of the build is not). The likely cause, not isolated: the folder lies one level deeper
  (``workspaces/<chat id>``), and each judged path's folders above its open folder are verified by identity on every
  open, one more of them. An ordinary folder's opens are unchanged.

Results
-------

A script result still records ``execution_mode="trusted_unconfined"`` and ``confined=false`` (``trusted_scripts``):
these fields say the script is not sandboxed from the person's files and scene. ``confinement_restored`` lists what
its end put back. They are the host's receipt (chat, journal, activity row): a model's copy
of a script result never carries them, failed or not (``model_results.SCRIPT_AUTHORITY``), so a refused script reads
its refusal, never ``confined: false`` beside it.

Strict script protection
------------------------

The maintainer's Ruling 17: a check that cannot keep agent scripts about as fast as stock Blender's may
ship only as an opt-in for people who want stricter security, never on by default. **Strict script protection** is
that opt-in: one preference (``ANGELO_Preferences.strict_script_protection``, ``strict_protection.py``), drawn under
Agent permissions on the AI Providers page and beside Always allow scripts in the add-on's preferences. It is off by
default, saved with the person's preferences, and off for anyone updating whose preferences never held it. Its
description says what it adds (every path and link checked in full, pipes and handles a script makes tracked, more of
what a script changes put back when its run ends) and that agent scripts can run slower. It claims only what ships:
2.1.0 stops no script thread in either mode.

* **C reads a flag, never RNA.** ``angelo_strict_script_protection()`` (``bpy_angelo_guard_strict.hh``) is one relaxed
  atomic load, for any thread with or without the GIL. ``_angelo_guard.sync_strict_script_protection()`` sets it from
  the value saved in the add-on's preferences, which C reads itself, so no caller hands C a value. It turns protection
  off only for the person, on this setting's own control: their press on its switch on Angelo's page (the grant scope
  that press opened, which C records), the ticket C minted for their press on its checkbox (taken by C, and minted
  only for a press on an add-on preference: a property of the same name elsewhere mints none), or a preference read
  they started (Load Factory Preferences, Revert: marked in C around the add-on reset of a read that loads
  preferences, and honoured only when no Python is on the stack, so a read started from Python code, Angelo's own
  settings import included, is no cause: the re-read of 9b3f450, M3). Limit (unconfined code, R15): code outside a
  script's confinement can still start a read with no Python frame on the stack, such as a timer whose callback is a
  ``functools.partial`` of the operator call, and so turn it off without the person (the re-read of 19011dd, S14). Any
  other Off is refused: C keeps the flag, and the preference gets On back, so the switch shows what is in effect. An
  add-on entry without preferences reads as the default, off; only a missing entry keeps the flag.
  ``strict_protection.sync`` calls it when the add-on registers, after every preference read
  (``prefs_reload.READ_LISTENERS``) and on each change. ``set_strict_script_protection(on)`` turns it on for anything,
  off only as the sync allows it. Both act only on a change (``store_strict``), where a reader that installs something
  with the flag does it.
* **Never an agent script's.** C refuses a confined thread every write to a preference: attributes, and every struct
  method of ``bpy_rna.cc`` that changes data (``property_unset``, ``property_overridable_library_set``, item
  assignment and deletion, ``pop``, ``id_properties_ensure`` and ``id_properties_clear``: the review of 93ef5b1, M1,
  closed as a class; function calls such as ``bl_system_properties_get`` were already refused; ``bpy_rna_anim.cc``'s
  keyframe and driver calls too), every change of a preferences type's definition (a class attribute set or deleted,
  a ``bpy.props`` definition, ``RemoveProperty``, ``register_class`` and ``unregister_class``: the review of a121c9a,
  M2, since a redefined property loses its update), and its call of the setter or the sync. Whatever a run still
  changed is put back at its end: the sweep restores it with inverted polarity (``protective``: on is the protected
  side) and, when it was on at the run's start, reports a setting whose definition changed and re-syncs C from what
  the preference holds (off, by default, neither runs: see "Known limits in 2.1.0"). Turning it on
  narrows and is open to anything else. Turning it off widens: only the person's own press (its C ticket on Blender's
  checkbox, or the grant scope of their click on Angelo's page), never while a script runs. Every change takes the
  press's ticket, so an On press leaves none for an Off. A refused change says why in the status bar.
* **Definitions as imported.** A definition's ``keywords`` and a class's ``__annotations__`` are plain containers a
  confined script can change in place (no RNA change, nothing refused); Angelo writes every preference's definition
  anew from its import-time record before each registration (``preference_definitions``), so a change never reaches a
  later ``register_class`` (the re-read of 9b3f450, S13).
* **Kept across a crash.** Blender saves preferences only at a clean exit, so each change is also saved at once in
  Angelo's state folder (``strict-script-protection.json``, as Always allow scripts). At start On from either wins;
  Off from the file never turns saved preferences off, so an Off lost to a crash or to auto-save being off comes
  back On at the next start ("Known limits in 2.1.0").
* **Workers.** A worker Blender starts with ``--factory-startup`` and loads no preferences, so it takes the flag of the
  Angelo that started it: ``worker_process.worker_environment`` carries ``ANGELO_STRICT_SCRIPT_PROTECTION``
  (``strict_flag.carried``) and the worker sets it before any agent code (``headless_main``,
  ``strict_flag.from_environment``). A warm worker launched with another value is never taken or reused
  (``strict_flag.matches``, ``worker_pool``): a change reaches the next worker chat.
* **During a run.** Turning it on while a script runs takes effect at once for the lookups and links (it only narrows;
  the sweep never turns an on back off). Which pipes, sockets and handles a script made is tracked per run: turned on
  mid-run, it applies from the next run, so nothing the running script made before the switch is refused.
* **What reads it.** The core reparse (link) checks (``bpy_angelo_guard_confine_remote.cc``: ``strict_lookups()``),
  each listed with its measured cost under "Strict script protection (off by default)" in "Known limits in 2.1.0".
  On, a confined script's lookups and opens on Windows walk the links on the way and refuse one leading to a share
  nobody connected (or a drive Windows can't name, a ``..`` target, an unknown reparse tag); the stat family's,
  ``os.DirEntry``'s and Blender's own lookups for a script refuse a name that reaches the network; POSIX resolves a
  judged path one component at a time against the automounter; and the numbers a script makes are tracked, so it may
  use, close or replace only its own pipes, sockets and handles, never one of Angelo's. Turning it on installs those
  wrappers, and off removes them, each in one walk over the loaded modules; set it before scripts run (a copy captured
  earlier in a closure keeps CPython's function).

Pinned by ``test_native_strict_script_protection.py`` (the default, persistence, the flag following the preference,
the refusals, the C side's shape), ``test_blender_strict_script_protection.py`` (the real guard's refusals, in
the app), ``test_blender_strict_person_click.py`` (the person's real press on its AI Providers switch and on its
checkbox turns it off, and every reader agrees: preference, C's flag, the saved choice, ``os.stat``) and
``test_native_translation.py`` (its text in every catalogue).

Tests
-----

* ``test_native_script_confinement``: the Python stand-in's shared confinement checks in a fresh interpreter
  using Angelo's private-folder registry.
* ``test_native_script_confinement_wiring`` and ``test_native_protected_moves`` pin the native gate wiring.
  They follow the operator ownership check into ``writer_refusal`` and verify the typed move and copy operations.
  A POSIX copy checks the source mode it will apply before it opens or changes the destination.
* ``test_blender_confinement_attacks``: the same attacks against the C confinement in the app, and the module's
  surface.
* ``test_blender_script_confinement``: operators, timers, draw handlers, handlers, driver functions and load-time
  texts in the app, Angelo's access afterwards, and the cost. It runs twice, with the app's bytecode cache prefix and
  with none (``@pycache_prefix``, ``@no_pycache_prefix``), because which ``.pyc`` a loader names, and which cached
  bytecode is installed code, differ between them.
* ``test_native_confinement_pycache_trust``: only the cache prefix's mirrors of installed folders are trusted.
* ``test_blender_confinement_escapes``: every trigger that runs code later × every carrier (break-it 2026-11-15),
  each payload reporting ``confined()``; class attributes, forged definitions, SQLite, saved load-time texts, held
  descriptors, the OS startup locations, a systemd mask and ``/dev/null``, Git hooks and includes, linked checkouts,
  Git prewarming at document load and save, a document opened after registration with a login helper in
  its folder, protected CONFIG beside a chat workspace, and a tagged fluid bake beside a startup folder on a
  Mantaflow build. The fluid probe checks absolute and Blender-relative paths that sanitize to held directories
  and verifies both baking and baked flags after the refusal.
  The cross-mount probe runs through the native suite runner via ``confinement_startup_moves.py``. Set
  ``ANGELO_STARTUP_TEST_SECOND_VOLUME`` or ``ANGELO_STARTUP_TEST_SAME_DEVICE_MOUNT`` to a writable local
  destination root. Its control verifies the device IDs and an actual cross-mount rename failure. The
  confined ``shutil.move`` must return the same error with its source intact and the destination absent.
  An unavailable mount layout is recorded with its reason.
  The writer fixture publishes a document folder as a work folder, then saves a blend file, renders, exports GLB and
  STL, unpacks a PNG through ``BLI_open`` and copies an OBJ texture through Blender's native sidecar writer inside
  it. It checks ordinary outputs, and that an executable keeps its contents and mode through Python opens and copies
  and the native sidecar copy.
  Ordinary code still runs (``namedtuple`` defaults, ``asyncio``,
  ``unittest.mock``, a thread pool, sqlite, operator and property registration). Its inventory classifies every
  extension module the app bundles and every module built into it, and fails on one nobody classified.
* ``test_blender_context_folder_script_gui`` exercises the real attachment and script approval routes. It checks
  the first external write after attachment and after a Git config edit through an already prepared confined
  callback. It checks a nested checkout's include from the attached container and verifies the hook entry,
  its separate backing file and a successful README write. Explicit revocation and chat deletion reach both
  policies. The already prepared callback and the file-tool policy both observe revocation on successive
  ticks while a real agent-started modal remains registered. The suite checks the final empty inventory.
* Native gtests include ``bpy_angelo_guard_confine_paths_test`` (startup aliases, writer verdicts,
  POSIX descriptor writes after a directory-link or leaf replacement, partial publications, case and families),
  ``bpy_angelo_guard_confine_startup_boundary_test`` (installed runtime holds, selector precedence, conventional
  checkouts, future loader entries and a retargeted alias at cached publication),
  ``bpy_angelo_guard_confine_startup_test`` (PATH declarations, backing prefixes, systemd masks,
  work-tree links, registration counts, identity lifetime and ordered path lookups),
  ``bpy_angelo_guard_confine_git_test`` (Git path resolution, retention across eviction, backing aliases,
  global inputs, config invalidation and write timing), ``ConfinementGitPublication`` (watch loss, nested
  checkout inventory, managed inputs, command tokens, subscribed inputs retained at scan limits, owner
  retirement, equivalent parent spellings, atomic boundary publication and current hook origins), Windows
  ``ConfinementGitCloudFiles`` and ``ConfinementScheduledTasks`` (unresolved principal and target retention),
  and ``ConfinementStartupTiming`` (R2 comparison),
  ``bpy_angelo_guard_confine_moves_test`` (native move sources and destinations, same-device and distinct-device
  cross-mount rename failures, and existing-command byte and mode invariants at native stream, descriptor and copy
  entry points) and
  ``bpy_angelo_guard_sha256_test`` (FIPS 180-4 vectors).
* ``test_native_chat_workspace_delete`` and ``test_blender_chat_folder_attacks`` cover workspace retention through
  save, deletion, document changes and expiry. The host suite covers retry after a failed flush and the first
  delete-time alias scan. ``test_blender_chat_folder_writers`` exercises file writes after Undo, Redo, replacement,
  one- and two-call restoration through the native tool executor, Save As, same-value and exceptional exits, and
  preservation of another chat's vote. It also exercises inherited File Output templates and an unsaved disk-cache
  toggle followed by the person's Save and bake. ``ConfinementWriterRestoreTest`` checks the history, allocation
  lifetime, key-changing stores, path context and thread boundaries of a call. The in-app suite also checks a
  put-back followed by Undo inside a single call. ``ConfinementWritersTest`` gives the File Output template
  test a temporary Main and records its Directory change around the mutation. ``ConfinementWriterRegistryTest`` covers
  the pending store, both history boundaries, same-value and interleaved stores, compiled RNA name arguments and
  the SDNA aliases.
  ``AngeloWritersTest`` covers the refusal-message matrix and the job's first refused evaluation task.
  ``ConfinementVouchesTest`` checks that a derived output match uses the exact confirmed spelling, property,
  and document. ``test_blender_chat_writer_recovery_gui`` covers the two approved controller calls around Save As,
  stereo animation retries (refusal on retype/pick of an agent-chosen path, success on a different path), a
  refused fluid bake and retry after confirmation, templated File Output refusal on retype and success on a
  different Directory, Geometry Nodes modifier retype refusal and new-folder bake alongside custom-path Delete
  Bake refusal, and a refused point-cache clear in both operator modes plus disk-conversion recovery. The
  Dynamic Paint variant checks that a refused image stays on disk until the person's confirmation allows a new
  frame.
  For the timing comparison, run the same ``test_blender_chat_writer_set_cost`` fixture through
  ``run_native_suites.py`` once per binary on a quiet machine. Compare each phase and whole-call median and p95
  with the unconfined arm and the paired differences in ``chat-writer-set-cost.json``.

Cost
----

The ``startup_registration`` receipt from ``test_blender_confinement_escapes`` records wall time for real first
and repeat ``install_app`` and ``add_roots`` calls. It records Python listing counts, scheduler RPC time with
scan status and attempts, and Git setup and seeding time. The Windows scheduler acceptance fixture registers
a disabled same-user task with no triggers. Compare the registration receipt on domain-joined Windows online
and offline, with a populated task library. Service timing on those images requires a lane run.

The in-app comparison uses ``benchmark_blender_startup_gate.py``. Each Open and Save As timer surrounds the
real operator and includes file I/O, Python post handlers and the native document-settled hook. A matching
handler receipt and active document path verify each of the 20 samples per case. The cases cover a change of
document folder and a repeat in that folder, with empty projects and projects containing nested repositories.
The benchmark also measures the complete ordinary ``shutil.copytree`` path. Agent samples cover cold and
unchanged script entry, Git config and index churn, and direct, equivalent and missing-parent writes through
the Python audit gate and the native STL writer. A volume without the equivalent spelling records that skip.

The native ``walk_stats`` receipt reports the mode of each unique alias walk, internally derived loader roots,
reused walks, entries and cap hits. The entry allowance is 4,096 per submitted or derived root, including
admitted task roots, before C filters folders and reuses same-mode walks by identity. A separately submitted
child can overlap its parent's recursive walk. POSIX ``file_probes`` counts successful regular-file observations
from ``fstatat``. Windows counts identity handle attempts, including failed opens. Resolution and directory
enumeration are outside those counts.

``ConfinementStartupTiming`` records individual write-judge times in nanoseconds for create, write and rename,
inside and outside repositories. It covers a global include, a linked worktree, zero, one and several preseeded
owners, and junction spellings on Windows. Each timed verdict is followed by the real filesystem operation
outside the timer. The candidate pins the fixture's folder for these cases. The unconfined file-write case
times ``BLI_fopen``, a one-byte write and close with the gate installed. Each case records median and p95 from
256 samples after four warmups. The POSIX recursive-copy case times the complete unconfined ``BLI_copy`` with the production
gate installed. It copies a directory tree of small files and checks the resulting tree outside the timer.
Build with identical compiler settings and use the same filesystem. Copy the self-contained
``bpy_angelo_guard_confine_startup_cost_test.cc`` into the native gtest source list of an isolated R2 checkout at
``8a0afbf2fde``. Copy ``benchmark_blender_startup_gate.py``, ``confinement_startup_refresh_probe.py`` and
``startup_gate_compare.py`` beside the R2 native suite runner. Capture each build's receipt from its own
checkout and matching add-on through that runner.

.. code-block:: sh

   python3 tests/python/angelo_agent/startup_gate_compare.py capture \
       --binary /path/to/Angelo --output /path/to/output --jobs 1

For each of eight rounds, capture independent R2, candidate and R2 self-control runs. Alternate the first two
arms between rounds. Pass one triplet of ``startup-timing.json`` paths per round. The comparison refuses
missing, reused or incomplete document receipts.

.. code-block:: sh

   receipt_args=()
   for round in 1 2 3 4 5 6 7 8; do
       receipt_args+=(--handler-round "timings/$round/r2/startup-timing.json"
           "timings/$round/candidate/startup-timing.json" "timings/$round/self/startup-timing.json")
   done
   python3 tests/python/angelo_agent/startup_gate_compare.py --r2 /path/to/r2/blender_test \
       --candidate /path/to/candidate/blender_test --rounds 8 "${receipt_args[@]}"

Both median and p95 are compared as paired differences. The expected difference is zero nanoseconds above R2's
self-noise, and warming other owners should add no per-owner validation to an indexed miss. Report the absolute
nanoseconds from each lane. Boundary-only Windows registration should report ``cached`` and
``scheduler_ns == 0``. The absolute times require lane measurements. A separate registration timing reports filesystem-walk and Git initialization
costs. ``ConfinementGitStartupTiming`` and Windows ``ConfinementLinksOnDisk`` also report diagnostic gates for
cold and strict-mode cases.

Measured at b7501fe4ac0 in the app on Linux (angelo-linux-build, not a shipping build), three arms alternated (the
candidate without the guard, the previous guard 72a40bf97f6, this guard), 4 rounds of 30 timed scripts after 5
untimed ones (10 after 2 for the two heavy workloads), approval outside the timing (``benchmark_confinement.py``).
Other lanes' work kept the load at 5–10 throughout; the arms alternate, so it fell on all three. Median / p95:

* ``x = 1`` (n=120): 1.40 / 1.42 ms with the guard, 1.37 / 1.40 ms with 72a40bf97f6, 0.01 / 0.01 ms without. About
  1.4 ms per script, fixed: the region's freeze, journal and leftover scan, the process-state and project snapshots,
  the sweeps, the digest.
* Twenty bevelled cubes with a material (n=120): 39.2 / 41.1 ms; 39.7 / 41.2 ms with 72a40bf97f6; 37.1 / 39.2 ms
  without (+6% median).
* A million-item list and a 200,000-entry dict (n=40), the allocator recorder's worst case: 104.9 / 105.7 ms;
  109.2 / 110.4 ms with 72a40bf97f6; 95.5 / 98.3 ms without (+9.8% median, +7.6% p95). Recording who made each
  block costs nothing measurable over 72a40bf97f6 (a per-thread cache of the running code's verdict).
* A 200,000-vertex bmesh grid, every vertex moved (n=40): 154.7 / 163.0 ms; 155.0 / 159.1 ms with 72a40bf97f6;
  152.6 / 162.3 ms without (+1.4% median).
* An ``open()`` with no script running: about 16 µs, as without the guard; while confined about 62 µs.

**With no script running, Blender's hot paths pay three loads** (2.1.0; 2.0.0's declaration 4). Every hook that
runs per property set, per element or per data-block first asks ``BLI_fileops_confine_possible()`` (BLI_fileops.hh):
the RNA setters' notes, the Python set refusals, the new data-block record, ``confined_now`` itself. It reads three
parts, kept apart so an error in one holder can never cancel another (BREAKIT script-isolation-review-fable-2
A2-MUST-1, where one signed sum let renamed code drive a running script's own count to zero):

* ``BLI_fileops_confine_open``: the confinement's own thread states (``ConfineState``: ``depth``, ``pending``,
  ``held``), so every write to them keeps it, and nothing else touches it;
* ``BLI_fileops_confine_codes``: agent code objects alive. The stack test confines agent code at depth zero too (a
  function a script left where its region's end can't replace it, called later by Angelo's code), so agent code by
  identity is one set, and each member is counted while it is in it: a code watcher (``PyCode_AddWatcher``) adds
  code made under the agent's file names (compiling, unmarshalling, ``code.replace``) and removes a member only when
  that code object is freed; the wrapper of ``_imp._fix_co_filename``, the one way live code is renamed, adds code
  renamed to those names, with its whole tree, while confined only for a root that is already agent code (a tree with
  mixed names is refused); every code object a confined thread makes is added **at birth**, whatever its name
  (compiling, unmarshalling, ``code.replace``, each nested constant as it is made), except code made from bytes
  provenance proved are an installed file's own (its source compiled under its name, its ``.pyc`` byte for byte),
  from a module Python ships frozen, or by a fresh installed module's body as it loads; never by what the importing
  objects claim (a spec, a loader's path, the frames), which a script can build (break-it-confine-fixes-b31e34840ca
  MUST-1); and taint (code a script
  ran that someone else made) adds the whole tree of nested code, however deep, tuple and frozenset constants
  included. 2.0.0 kept taint in a separate table held by weak references
  and stopped its walk at depth 64, letting deeper code through as installed code (BREAKIT
  break-it-confine-count-14a2d702b19 MUST-1, SHOULD-2): a lambda nested 70 deep, left in a tuple, read a private
  file after its region;
* ``BLI_fileops_confine_always``: set for good when counting can't be exact (no code watcher, a tainted file name,
  a give-back with nothing to give back, or any audit event raised by an interpreter other than the main one, whose
  code our watcher can't see): every path then asks, at 2.0.0's cost, never an unconfined set. An allocation failure
  in a walk also **refuses** what was being walked (the exec, the compile, the script), and from then on every code
  object not from a trusted file counts as agent code.

A driver's Python is counted while its compiled expression exists. So the saving holds while no script runs and
nothing a script left is alive. A document with Python drivers (rigs) keeps the hot paths asking while those
drivers exist, at 2.0.0's cost; that case is not measured yet. ``_angelo_guard.confine_open()`` reads the sum and
``confine_counts()`` the three parts. ``test_blender_script_confinement`` requires the sum to be zero before scripts
and once their code is gone, set while one runs and while a function it left lives, that function still refused when
Angelo's code calls it after the region, the same for a function made from code renamed to the agent's name and for
code nested deeper than any fixed bound (lambdas and ``def`` chains, in a tuple or a handler list), and a script that
drops a renamed code object before each of 64 tries to read a private file refused every time with no accounting
error; ``test_native_confine_hot_paths`` requires every such hook to ask first, every source and renamer of agent code
to keep the count by identity, and the three parts never to offset each other. Exact instruction counts inside the
measured function (callgrind, a Linux build machine, not a shipping build; stock Blender v5.3.0, 2.0.0
e3d0c27531a, the single count b24a865f3c1 and this fix built alike, one run on 2026-11-20):

* ``foreach_set("co")`` on 750,000 vertices, three calls: stock 1,597,525,301; 2.0.0 1,685,276,138 (+5.5%); single
  count 1,572,775,985; the fix 1,588,525,944 (0.6% below stock).
* 20,000 sets of an int property from Python: stock 112,621,028; 2.0.0 113,313,551 (+0.6%); single count
  111,213,437; the fix 111,513,362.
* A data-block made (``BKE_libblock_alloc``, the difference of 2,200 and 200 meshes): stock 2,651.9 per block;
  2.0.0 2,733.9; single count 2,679.9; the fix 2,694.9. The rest over stock is the name check over the startup file's
  names and Angelo's ID runtime, not the confinement.

The Python allocator's recorder (above) still wraps every object allocation while no script runs; it is measured by
``benchmark_confinement`` and left as it is (removing it between regions would swap the allocator under live objects).

Suspended work as regions and code provenance (Devin break-it Phase C review, 2026-11-16, angelo-linux-build, not a
shipping build), measured against the previous guard ee5e77f8e11, four ABAB rounds (``benchmark_confinement.py``;
load 1–4): per-script medians unchanged within noise (``x = 1`` 1.45 vs 1.56 ms, the modeling script 39.4 vs
39.5 ms, the allocation script 105.0 vs 108.1 ms, bmesh 155.1 vs 156.5 ms; generator- and coroutine-heavy scripts
14.9 vs 15.1 ms and 7.96 vs 7.96 ms; ``import numpy`` 1.53 vs 1.63 ms). New costs: a step of a generator a script
left, resumed outside it, about 0.03 ms (a region per step; nothing before); and ``io.open_code`` for Angelo's own
imports once a script has run, about 38 µs instead of 9 µs (the path judged against what scripts wrote).

Definitions judged by the import's own parts, the persisted record of what scripts change and the coordinator's
re-read of pieces 2+3 (2026-11-16, angelo-linux-build, not a shipping build), against the previous guard
c0b6d0a0486, four ABAB rounds (``benchmark_confinement.py``; load 4–11 from another lane's runs, alternating, so on
both): medians unchanged within noise (``x = 1`` 1.455 vs 1.454 ms, the modeling script 39.64 vs 39.66 ms, the
allocation script 103.1 vs 105.3 ms, bmesh 153.5 vs 154.7 ms, generators 14.66 vs 14.78 ms, coroutines 7.88 vs
7.94 ms, ``import numpy`` 1.53 vs 1.53 ms, a leftover generator step 0.030 vs 0.031 ms, ``io.open_code`` 38.8 vs
38.4 µs).

The record of what scripts wrote by file, identity and content (guard piece 7b, 2026-11-16, a Linux build machine, not
a shipping build), against 8fefa49f222 built the same way, six ABAB rounds (``benchmark_confinement.py``; load 1–11,
alternating): medians unchanged within noise (``x = 1`` 1.464 vs 1.432 ms, the modeling script 39.11 vs 38.96 ms, the
allocation script 104.5 vs 106.2 ms, bmesh 153.9 vs 153.6 ms, generators 14.82 vs 14.40 ms, coroutines 7.80 vs
7.81 ms, ``import numpy`` 1.53 vs 1.50 ms, a leftover generator step 0.030 vs 0.030 ms, Angelo's own
``io.open_code`` 42.5 vs 42.9 µs); window start 3.25–3.28 s vs 3.26–3.27 s. What it adds by design: a script that
writes one small file 1.62 vs 1.62 ms, a hundred files 12.4 vs 12.5 ms, a 4 MB file 2.56 vs 3.05 ms (its digest
reads 128 KiB at the region's end); Angelo loading a person's file outside installed folders 33.8 vs 36.0 µs, and
70 µs when a file a script wrote has its exact size (the digest).

Gained modules by their loader, logging restored at every region end, Angelo's package and frames closed to scripts,
and its cleanups, signals and credentials checked against C's records (guard piece 9 with 7b, 2026-11-16,
angelo-linux-build, not a shipping build), at dcad1e85c85 against piece 8 (3a91cc89f76) built the same way, four ABAB
rounds (``benchmark_confinement.py``; load 6–14 from another lane's runs, alternating, so on both): medians unchanged
within noise (``x = 1`` 1.499 vs 1.483 ms, the modeling script 39.76 vs 39.65 ms, the allocation script 104.6 vs
105.4 ms, bmesh 151.9 vs 155.2 ms, generators 15.04 vs 14.74 ms, coroutines 7.95 vs 7.99 ms, ``import numpy`` 1.57
vs 1.55 ms, Angelo's own ``io.open_code`` 39.0 vs 38.5 µs); on the piece's first build (the region change below
doesn't touch them), window start 3.30–3.32 s vs 3.29–3.32 s and importing the add-on 148.5 vs 147.9 ms. A step of a generator a script left costs 0.054 vs 0.037 ms (three runs of 30,000 steps:
0.055–0.058 vs 0.038–0.039 ms): each region now also copies every loaded package's search list and Angelo's
logging state, and settles both twice. The first build of this piece copied the search lists by walking all 1,334
loaded modules every region (0.21 ms a step, ``x = 1`` 1.67 ms); the packages are now found again only when
``sys.modules`` or a ``__path__`` changes.

Window start: the install replaces every other reference to a wrapped entry point in one walk over the loaded
modules for all of them (it walked them once per entry point, about 0.9 s of window start on Linux). Measured on
angelo-linux-build (not a shipping build), the previous guard c0b6d0a0486, this one, and the same build with the
install compiled out (CMake ``ANGELO_GUARD_DIAG_NO_INSTALL``, a diagnostic option never set in a release:
``test_native_guard_diag_define``; such a build refuses every agent script, a release configure refuses the option,
and every packaging step refuses a binary with its marker), alternated: ``install_wrappers`` 882–892 ms → 8–14 ms (5 rounds each, the same
241 references replaced); the window's first frame under callgrind 8.78e10 → 7.80e10 instructions, 0.36% over the
build without the install (7.77e10), ``guard_install_wrappers`` itself 8.21e9 → 2.39e7; wall time to the first
frame under Xvfb 4.19 s (all three rounds) → 3.30–4.22 s, 3.22–3.82 s without the install.

The reviewer's third read (2026-11-16: names resolved to their installed origin, ``finalize`` records judged at the
sink, seeding counted only for placements an import could call, definitions in the import's own package), against
8fefa49f222, four ABAB rounds on angelo-linux-build (load 1–10, alternating): medians within noise (``x = 1``
1.464 vs 1.456 ms, the modeling script 39.56 vs 39.49 ms, the allocation script 104.9 vs 103.4 ms, bmesh 154.6 vs
153.5 ms, generators 14.78 vs 14.71 ms, coroutines 7.90 vs 7.84 ms, ``import numpy`` 1.53 vs 1.52 ms, a leftover
generator step 0.031 vs 0.030 ms, ``io.open_code`` 38.5 vs 38.8 µs); wall time to the first frame under Xvfb
3.26–3.28 s vs 3.25–3.31 s (the install unchanged).

The reviewer's fourth read (2026-11-16: nothing of the script's runs unjournaled as a region settles, origins
resolved on the file system, ``finalize`` records judged field by field, namespaces put back data included, the
import system's search state and the exit list per region, Angelo's own I/O checked at use), against ae171b3278a,
four ABAB rounds on angelo-linux-build (load 1–12, alternating): medians within noise (``x = 1`` 1.48 vs 1.46 ms,
the modeling script 39.55 vs 39.73 ms, the allocation script 104.3 vs 105.2 ms, bmesh 156.2 vs 154.8 ms, generators
14.61 vs 15.16 ms, coroutines 7.98 vs 7.91 ms, ``import numpy`` 1.55 vs 1.54 ms, ``io.open_code`` 38.6 vs 38.5 µs);
a step of a generator the script left 0.038 vs 0.031 ms (the per-region snapshot of the import system's search state);
a confined first import of seven large standard-library packages (42 modules gained, six launches each, alternated)
148 vs 133 ms, about 0.36 ms per module gained (each resolved on the file system and its namespace journaled, data
included); wall time to the first frame under Xvfb 3.28–3.31 s vs 3.27–3.30 s.
