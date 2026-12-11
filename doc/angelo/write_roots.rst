Write roots for confined agent scripts
======================================

A confined agent script may write files **only inside its chat's work folders** (its allow-list of write roots).
Anywhere else on disk a write, move, link or metadata change is refused, and the person sees a single person-only
notice card in that chat offering **"Allow writing in <Folder> for this chat"**.

The guarantee is user-checkable:

  Outside your work folders, agent scripts write nothing. Inside them, scripts can't write hidden files, Git data,
  programs, scripts, environment files or links.

Reads are unchanged by write roots (private folders and startup restrictions still apply as documented in
:doc:`script_confinement`). The agent receives only the plain refusal reason and never learns the refused folder
path from the guard.

The seven write-root kinds
--------------------------

Each chat's write-root snapshot is computed by ``write_roots`` and published atomically to
``_angelo_guard.set_write_roots(chat_id, roots)`` (shared roots under ``chat_id=""``) and mirrored to the Python
stand-in hook (``script_confinement_hook`` / ``write_roots_standin``):

``workspace`` *(per-chat, recursive)*
  The chat's own workspace directory.

``document`` *(per-chat, recursive unless clamped)*
  The folder of the ``.blend`` file the **person** last opened or saved themselves. A document opened or saved by an
  agent script, an agent-started modal, or Angelo's internal checkpoint/restore I/O never moves this root.

``grant`` *(per-chat, identity-checked)*
  The chat's attached **working folder** (reference folders stay read-only) and any folder explicitly granted via the
  refusal card's **"Allow writing in <Folder> for this chat"** button. Every grant is stored in C's grant authority
  (``context_folder_grants``) with the folder's ``(device, inode)`` identity and ``recursive`` flag; if a folder is
  moved or replaced, the grant is invalidated immediately.

``temp`` *(shared, recursive)*
  The system temporary directory (``tempfile.gettempdir()``) and ``bpy.app.tempdir``, so ordinary scripts can use
  ``tempfile.TemporaryDirectory`` and temporary scratch files while remaining subject to the inner rules.

``named`` *(per-chat, non-recursive)*
  Absolute or ``~``-relative paths written in the **person's own chat messages** (never agent replies, tool outputs,
  worker briefs, plan copies or connected-app requests). Resolves to the folder itself when it exists as a directory,
  its parent when it names an existing file, or its nearest existing parent directory.

``derived`` *(per-chat / Preferences defaults, non-recursive)*
  Folders of **untagged (person-authored)** RNA file and directory paths: images, linked libraries, sounds, movie
  clips, render output, compositor File Output nodes, cache folders (point caches, Fluid/Mantaflow, Alembic/USD,
  VSE, Ocean, Geometry Nodes bakes) and collection exporters, plus Preferences File Paths defaults. Paths set by a
  script, on script-originated data-blocks, or confirmed through a file picker opened by a script are excluded;
  Sequencer strip provenance is tracked per affected strip (keyed by strip session UID) rather than per Scene so
  editing or adding one strip never taints or clears another. The recent-files list and ``script_directories`` are
  never used.

``library`` *(shared, recursive unless clamped)*
  Asset libraries configured in Preferences (``prefs.filepaths.asset_libraries``). Blender script directories are
  never admitted.

Validate-on-use and job-scoped background writers
-------------------------------------------------

* **Main thread: validate on use.** No cached derived or Preferences snapshot (and no generation counter or msgbus
  cache) is trusted for a main-thread write decision. Before accepting a ``derived`` or ``library`` root on the main
  thread, the native guard verifies directly against current live Blender data (``G_MAIN`` and ``U``) that at least
  one live, person-authored source still names that folder, short-circuiting on the first match. Deleting a node,
  Outliner data-block, strip or asset library, or redirecting a path via *Find Missing Files*, takes effect at the
  very next main-thread write decision.
* **Background writers: job-scoped verified roots.** When a background writer job starts on the main thread (whether
  started by a confined script or by the person over agent-authored data), the main thread live-verifies and
  publishes a job-scoped root set for that job. The background writer writes only inside those verified folders for
  its lifetime; unrelated edits on the main thread never invalidate or block it. Revocation mid-job applies at the
  next main-thread write decision or the next job start (documented below as an explicit limit).

Base exclusions
---------------

Base exclusions apply to ``document``, ``grant``, ``named``, ``derived`` and ``library`` roots (``workspace`` and
``temp`` are Angelo's and the operating system's own work/temp roots):

* **Never inside hidden or config/program bases.** Any non-own root with a hidden ancestor strictly below its volume
  or filesystem root (leading-dot names or Windows hidden/system folders, never volume roots such as ``C:\`` or
  ``\\server\share\``), or inside per-user/system config and program bases aligned with
  ``bpy_angelo_guard_confine_write_bases.cc`` (macOS ``~/Library`` — except canonical project folders strictly below
  ``~/Library/Mobile Documents`` and ``~/Library/CloudStorage``, with iCloud Drive's root and ``Documents``/``Desktop``/``Downloads``
  clamped non-recursive — plus ``~/Applications``, ``/Library``, ``/Applications``, ``/System``, ``/etc``; Windows
  ``%APPDATA%``, ``%LOCALAPPDATA%`` outside Temp, ``%PROGRAMDATA%``, ``SystemRoot``, ``Program Files``; Linux/Unix
  ``XDG_CONFIG_HOME``/``DATA``/``STATE``/``CACHE``, ``XDG_RUNTIME_DIR``, ``XDG_CONFIG_DIRS``, ``XDG_DATA_DIRS``,
  ``/etc`` — never ``/var`` wholesale so canonicalized ``/var/home/<user>`` homes remain writable) is refused at
  admission and is not grantable. Own roots (``workspace`` and ``temp``) are
  exempt from hidden-ancestor and config-base exclusions (while staying non-recursive if pointed at a broad base such
  as home or a filesystem root).
* **Never recursive at broad OS bases.** The home folder, folders above home, filesystem/drive roots and OS user
  folders (``Documents``, ``Desktop``, ``Downloads`` and OneDrive/XDG redirections) are clamped to non-recursive
  (``recursive=False``): direct files in the folder may be written, while existing subfolders (such as
  ``Documents/PowerShell`` or ``Documents/maya/scripts``) stay unwritable unless separately derived or granted.

Inner rules inside every root
-----------------------------

Inside every admitted root — including ``workspace``, ``temp``, ``document``, ``grant``, ``named``, ``derived`` and
``library`` — entry-level rules block writes that could plant code or configuration:

* **No creating or changing hidden entries at any depth**: any component below the matched root whose conservatively
  folded name starts with ``.`` (Unicode casefold, NFC, HFS+ ignorable stripping, trailing dots/spaces) or carries
  Windows hidden/system attributes (never on a volume root). Removing an existing hidden regular file (such as
  ``.DS_Store`` or ``Thumbs.db`` during ``os.remove`` / ``shutil.rmtree``) is permitted only when it is not
  executable, has a single hard link (``st_nlink == 1``), is not ``.git`` or a code suffix, is not reached through a
  symlink or reparse point, and its parent folders themselves pass all rules.
* **No ``.git`` or Git hook names at any depth**: ``.git`` (including 8.3 short aliases like ``GIT~1``) and all
  ``githooks(5)`` hook names (``pre-commit``, ``post-checkout``, ``fsmonitor-watchman``, etc.).
* **No executables, scripts or macro files**: POSIX execute bits (existing regular files, creation modes, ``chmod``)
  and executable/script/loader/environment/macro suffixes (``PATHEXT``, ``.py``, ``.sh``, ``.ps1``, ``.nu``, ``.xsh``,
  ``.elv``, ``.el``, ``.elc``, ``.vim``, ``.dll``, ``.so``, ``.dylib``, ``.pyd``, ``.lua``, ``.mel``, ``.cs``, ``.gd``,
  ``.desktop``, ``.env``, ``.app``, Office macro formats).
* **No writes through extra hard links**: regular files with ``st_nlink > 1`` unless owned by Angelo, and no hard-link
  creation by confined scripts.

Snapshot pinning and revocation
-------------------------------

Each confined run pins the union of its chat's snapshot and the shared snapshot at entry, and deferred callbacks
(timers, handlers, threads) inherit that pin. A later publish that **narrows** (revokes a grant or clamps recursion)
takes effect **immediately** for running invocations and deferred callbacks; a publish that **widens** (adds a new
grant or named folder) applies starting from the next entry. Deleting a chat clears its grants and publishes an empty
root set synchronously.

The refusal card
----------------

When a confined script's write is refused, the guard records the nearest existing directory, its ``(device, inode)``
identity, whether a grant can help (``grantable``) and whether that grant would be recursive (``recursive``).
``write_refusal_notice`` surfaces this to the person only (``person_only: True``, never sent to any model, handoff
or external app):

* **Grantable refusal**: displays an amber notice card naming the folder with the pill
  **"Allow writing in <Folder> for this chat"**. Clicking the pill runs inside the press's C grant scope, verifies
  that the folder's ``(device, inode)`` identity has not changed since the refusal, records the write grant for this
  chat only, and synchronously republishes the chat's write roots so retrying the script succeeds in that chat while
  other chats remain refused.
* **Non-grantable refusal**: when an inner rule refused the write or the folder is hidden or a config/program base,
  the card displays no button and explains: *"An agent script was refused writing in <Folder>. Angelo never lets
  scripts change hidden, startup or program files."*

Known limits
------------

* **Plain-named data files interpreted as code inside a chosen folder.** If an external tool is configured to execute
  code embedded in an ordinary data file (for example, a scene or config file with a non-code suffix) inside a folder
  the person chose or granted, the inner suffix rule does not block that data format.
* **Person-made bind mounts on the same device.** Where kernel mount-ID queries are unavailable, a bind mount sharing
  ``st_dev`` inside an allowed root is not distinguished from the host filesystem.
* **Bare Git repositories.** Repositories without a ``.git`` directory (non-hidden ``config`` files in a bare repo
  inside a chosen root) are outside the ``.git``/hook-name rule.
* **Mid-job revocation for background writers.** A background writer job receives a main-thread verified root set
  when it starts and writes only there for its lifetime, so unrelated main-thread edits never block a running render
  or bake. If the person revokes a root while a background job is already running, that revocation applies at the
  next main-thread write decision (and to any job started afterwards), not retroactively mid-job.
* **Python stand-in deferred-pin limits.** In non-native host tests using the Python stand-in
  (``write_roots_standin``), invoking a deferred callback inside a second confined run temporarily replaces the outer
  thread-local pin rather than intersecting both pins, and revoking followed by re-granting the exact same folder can
  restore authority to an older pin. The native C guard (``bpy_angelo_guard_confine_write_roots.cc``) intersects nested
  pins in ``WritePinScope`` and permanently narrows live pins across every publication.
