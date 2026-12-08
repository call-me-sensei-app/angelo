.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Application identity and side-by-side installs
**********************************************

Angelo is based on Blender and installs and runs next to a stock Blender
install. Nothing that identifies the application to the operating system or to
the user is shared with Blender: user folders, caches, crash files, installer
codes, bundle and package ids, the Windows taskbar identity, executable names,
vendor strings and links all name Angelo. Blender stays named where it is the
truth: the license notices, the "based on Blender" attribution, the ``.blend``
file type, and documentation of the Blender features Angelo keeps.

The single source
=================

Every identity value lives in one file, ``scripts/modules/angelo_identity.json``.
Two loaders read it; nothing else repeats a value:

* ``build_files/cmake/angelo_identity.cmake`` (included from the top-level
  ``CMakeLists.txt``) sets ``ANGELO_*`` CMake variables for packaging, bundle
  metadata and templates, and global compile definitions for the few C/C++
  sources and resource scripts that need a product string. It stops the
  configure on a missing member, a malformed GUID or a value containing ``;``,
  a quote or a backslash (those would split or break a definition).
* ``scripts/modules/angelo_identity.py`` (standard library only) exposes the
  constants and ``url(key)`` to Python, including the Help menu, splash and About.

========================= ====================================================
Section                   Consumers
========================= ====================================================
``product``, ``vendor``   CPack (name, vendor, contact, description, file
                          names), version resources, About, readme, notices
``version``               installers, bundle and file version metadata,
                          splash, About, window title, status bar
``paths``                 user, system and cache folders (GHOST, ``appdir``),
                          crash file, session temp prefix, external CLI
``bundle``                ``Info.plist`` (app and thumbnailer), DMG volume,
                          Linux desktop id and metainfo
``windows``               executable and launcher names, MSI upgrade code,
                          install folder, registry key, app id (AUMID, also
                          the file-type ProgID), thumbnail handler CLSID, MSIX
                          identity, application id and protocol
``urls``                  Help menu, splash, About, readme, metainfo,
                          crash dialog, bug-report prefill, installer pages
========================= ====================================================

Two annotation members document the file. ``_decided`` gives the reason for
each fixed value (product version, vendor and publisher, the bundle
id, the minimum macOS version, distribution, the MSIX name
``HyperbondStudio.Angelo``, that the installer does not take ``.blend`` over as
the Windows default, that Angelo shows no donation link, and the feedback form); ``_pending`` lists
what a release must still confirm (that mail to the contact address is
received, and the ``angelo.studio`` pages the links point to). A value is a
one-line change in the file; the build picks it up on the next configure, and
``test_native_app_identity.py`` checks that no file hard-codes a Blender
identity.

Version
-------

Angelo has its own product version, ``version.label`` (``major.minor.patch``,
starting at ``1.0.0``), independent of the Blender release it is based on, so
Angelo keeps shipping while Blender stays at a 5.2 LTS release. The label drives every
package and file name (``Angelo-1.0.0-macos-arm64.dmg``,
``Angelo-1.0.0-windows-x64.msi``), the bundle's short and build versions, the
Windows version resource and MSI version, and the About, splash, window-title
and status-bar text, shown as "Angelo 1.0" (the patch is shown only when it is
not zero). The Blender base is read from the build (``BLENDER_VERSION``) and
noted wherever it fits: "Angelo 1.0 · Blender 5.2.3 LTS" on the splash,
"Based on Blender 5.2.3 LTS" in About, "(based on Blender 5.2.3)" in the bundle
info string, a ``Comments`` entry in the Windows version resource, and the
readme and notices.

Blender's own version plumbing is untouched: ``bpy.app.version``, ``.blend``
file versioning and compatibility, add-on and extension version checks, and the
``5.2`` config and scripts subfolders all keep following Blender. The C++
definition that carries the display version is scoped to the two directories that show
it (windowmanager, space_info) so a release does not recompile everything.

Distribution
------------

Angelo is distributed as direct downloads: a DMG and an MSI. There is no Mac
App Store build, because a Blender-based app cannot live in its sandbox; the
MSIX package stays buildable but is not a primary channel. Vendor and
publisher are Hyperbond Studio PTE. LTD.

Folders
=======

Angelo's per-version user folder is the product folder plus the version:

* macOS: ``~/Library/Application Support/Angelo/5.2`` (caches in
  ``~/Library/Caches/Angelo``), system folder
  ``/Library/Application Support/Angelo/5.2``.
* Windows: ``%APPDATA%\Angelo\5.2`` (caches in ``%LOCALAPPDATA%\Angelo\Cache``),
  system folder ``%ProgramData%\Angelo\5.2``.
* Linux: ``$XDG_CONFIG_HOME/angelo/5.2`` (default ``~/.config/angelo/5.2``). The
  system install location is unchanged; Angelo provides no Linux packages yet.

Beneath it Blender's layout is unchanged (``config``, ``scripts``,
``extensions``, ``datafiles``), and ``config`` holds ``userpref.blend``,
``startup.blend`` and the agent state folder ``angelo-agent``. The account and
Media Studio data folder (``Angelo`` under Application Support, ``%LOCALAPPDATA%``
or ``$XDG_STATE_HOME``; see ``native_editor_build.rst``) shares the product
folder; its entries and the version folders do not collide.

The explicit overrides keep Blender's names so upstream tooling and the test
harness work unchanged: ``BLENDER_USER_RESOURCES``, ``BLENDER_USER_CONFIG``,
``BLENDER_USER_SCRIPTS``, ``BLENDER_USER_DATAFILES`` and
``BLENDER_USER_EXTENSIONS`` (and the ``BLENDER_SYSTEM_*`` counterparts). A user
who exports one of them for a stock Blender therefore also points Angelo at it;
Angelo ignores the folders Blender would use by default, not the variables.

The crash file is ``angelo.crash.txt`` (or ``<file>.crash.txt``) in the
temporary folder, and the per-session temporary folder is ``angelo_XXXXXX``.
The freedesktop thumbnail cache (``~/.thumbnails``) is shared between
applications by its specification; Angelo's failed-thumbnail markers are in
``fail/angelo``, not ``fail/blender``, so neither app hides thumbnails from the
other.

Test isolation
--------------

The harness (``tests/python/angelo_agent/run_native_suites.py``) points
``HOME``, ``CFFIXED_USER_HOME`` (Cocoa reads the home folder from it, not from
``HOME``), the ``XDG_*`` variables, ``TMPDIR`` and every ``BLENDER_USER_*``
folder at a scratch directory, plus ``ANGELO_STATE_DIR``,
``ANGELO_CONNECTIONS_DIR`` and ``ANGELO_LIBRARY_DIR``. Nothing in a test needs
or may touch the real Angelo or Blender folders.

The live evaluation and benchmark harness (``eval_live_agent.py``, which
``bench_mcp_vs_angelo.py`` runs for Angelo's side) keeps ``HOME``, because the
Claude Code and Codex runtimes find their sign-ins through it, and gives every
trial its own ``BLENDER_USER_CONFIG``, ``BLENDER_USER_RESOURCES``,
``BLENDER_USER_SCRIPTS``, ``BLENDER_USER_DATAFILES`` and
``BLENDER_USER_EXTENSIONS``, so a trial never falls back to the person's own
Angelo user folder. The sign-ins a trial uses do not live in the user folder:
the account and connections folder (``Angelo`` under Application Support) is
separate; the native CLI profiles are named by absolute path in the
connection records (the Claude Code Keychain item is keyed to that path, Codex
keeps ``auth.json`` in its ``CODEX_HOME``); and the team sign-in's Keychain
items are named from the bundle identifier
(``studio.hyperbond.angelo.team-sign-in``, ``...team-grant-key``,
``...team-access-token``, ``managed_policy.DOMAIN``).

Migrating existing settings
===========================

Earlier builds kept Angelo's user folder inside Blender's
(``~/Library/Application Support/Blender/5.2``), so a stock Blender and Angelo
shared ``userpref.blend``, ``startup.blend``, keymaps, add-on state and the
``angelo-agent`` folder. Angelo never moves, writes or deletes anything in
Blender's folders:

* **Nothing is migrated automatically.** Preferences, keymaps, themes, add-ons
  and startup files are not moved or merged on their own: they are Blender's.
  Angelo starts with its own defaults, and Blender is no longer affected by
  Angelo's saved preferences. A person who wants their Blender settings chooses
  to copy them ("Bringing Blender settings over" below).
* **Agent state is moved once, on request.** Chats, snapshots and their file
  journals, attachments, task memory, telemetry and each chat's working folder live
  in ``<Blender folder>/5.2/config/angelo-agent``. Run, with Angelo closed,
  ``scripts/angelo/migrate_user_folder.py`` with Angelo's bundled Python
  (a dry run prints the plan; ``--apply`` performs it). It touches exactly that
  one entry in Blender's folder and leaves ``userpref.blend`` and everything
  else there alone. Entries move with same-volume renames (nothing is copied or
  overwritten); existing Angelo state in the new folder is a reported conflict
  and nothing moves; an interrupted move resumes when the command is run again
  (a marker in the new folder names the old one). Snapshot file journals and a chat's task
  memory scope follow the move, so restoring a snapshot and reusing a brief keep
  working. Native CLI sign-in profiles (``claude-profile``, ``codex-profile``)
  stay at their exact paths, as in the pre-rename folder move
  (``native_editor_build.rst``), with a note in the old folder.
* **The account and Media Studio data folder does not move.** It was already
  Angelo's own.
* **Windows and Linux** use the same command with their folder layout
  (``--platform``/``--home`` select it for tests). A user who had set
  ``BLENDER_USER_CONFIG`` or ``BLENDER_USER_RESOURCES`` has nothing to migrate.

Moving to a newer Blender base
------------------------------

Blender keeps one user folder per version, so an Angelo release on a newer Blender base (1.1 on Blender 5.3 after
1.0 on 5.2, and every later move) starts with an empty ``<product>/5.3``. Its first launch is an update, not a new
install, and carries the person's state over on its own:

* **The agent state is moved** when the add-on registers, before anything opens it (``version_carry_over.py``):
  the ``angelo-agent`` folder of the newest earlier version that holds any (any earlier version, not only the one
  before) moves into this version's ``config`` with same-volume renames (``folder_moves``), as one rename when this
  version has none yet, so gigabytes of snapshots move at once and nothing is copied. Records that named a place in
  the old folder follow (``carry_over_records.py``): snapshot records as after the pre-rename move, and every other
  top-level record (background jobs, worker chats, the start panel's scenes). Once every rename is verified the move
  is ``done`` (the earlier version gets its note and choices then); a record that cannot be read or rewritten now (a
  sharing violation, an antivirus scan, a full disk), the chat-list merge, or the earlier version's step is named in
  the carry-over record as pending, and later launches try it again quietly (never while another Angelo is open,
  which spends no try), at most five times, then say once which files Angelo could not update, in the startup
  notice and on AI Providers (``carry_over_finish.py``, translated). A damaged record (not UTF-8, not JSON, nested
  past Python's limit, or a damaged snapshot record) is left to its owner and never stops the others. A chat's brief
  is re-scoped on load
  (``state_paths.earlier_state_folders``) and its attachments are found by name. A chat that came over (the record
  lists them) and was saved before the move never resumes its native context: Claude Code keys its sessions to the
  working folder the chat started them in, which moved; the chat starts a fresh context with its whole history, as
  after a toolset change. A chat that was already in this version's folder keeps its context.
* **Blender's settings are copied** by Blender's own import (``preferences.copy_prev``, unchanged in Blender 5.3
  and 5.4 but for one hook in Angelo's copy of it): it copies the earlier version's folder except the agent state,
  its carry-over record and lock and the settings-import backup (``settings_import.previous_ignore``,
  ``PREVIOUS_LEFT_OUT``), wherever it is started from. It runs on its own once the layout has settled, only while
  this version has no saved preferences, so it never replaces any; the earlier folder keeps its own. A copy that
  stops part-way saves nothing over what it copied.
* **No setup card and never Blender's Quick Setup.** Instead one corner notice in Angelo's own UI
  (``version_carry_over_ui.py``) says the update is ready and what came over, or why the chats did not yet.
* **Sign-ins are unaffected.** Saved accounts and their isolated native CLI profiles live in the account folder,
  which is not per version (the Claude Code Keychain item is keyed to the profile's path, Codex keeps
  ``auth.json`` in its ``CODEX_HOME``). A ``claude-profile`` or ``codex-profile`` still inside an earlier state
  folder is never moved and keeps resolving there (``storage.native_profile_directory``), with a note beside it.
* **Crash-safe and resumable.** ``angelo-carry-over.json`` in this version's ``config`` names the old folder before
  the first rename and says ``done`` once every rename is verified (what records are left is named in it). Every step
  is one rename or the removal
  of a byte-identical copy, so a crash or a full disk loses nothing: the next launch plans again from what is left
  and finishes, and AI Providers shows what stopped meanwhile (after three stops, what to fix). A damaged record is
  kept aside and the carry-over plans again; a record that cannot be read, or a newer Angelo's, is left alone; a
  folder that cannot be read is never taken for an empty one; a link anywhere in the user folder's path is resolved
  once, so every record names one spelling. Across
  volumes (a version folder linked to another disk) an entry is copied beside its target, verified byte for byte,
  renamed into place and only then removed from the old folder (never while another Angelo is open). Copied files
  get new identities, so snapshots sealed on them stop verifying there: keep version folders on one disk.
* **Merged, never overwritten,** when this version already holds state (an interrupted or finished "Use my earlier
  Angelo settings" copy from a build without the carry-over, or such a build used there): folders merge entry by
  entry (``carry_over_moves.py``). A file with the same bytes is that copy, and the original takes its name. Any
  other clash keeps one side and moves the other, whole, into ``kept-from-<version>`` in the state folder, decided
  by content and age, never by which folder it is in: a file that is the start of the other (an interrupted copy, an
  older state of an append-only chat journal) gives way to the longer one, otherwise the one modified last stays.
  The snapshot system (store, records, timeline, seal) is one unit and never mixes two stores: a copy of the old one
  gives way to it, a unit that holds the other (its continuation) stays, otherwise the one with more history stays;
  the other is kept whole, and the choice is recorded before the first rename, so a resumed move finishes it instead
  of taking its own half for a rival. A file written after the move's first attempt (a default of a failed launch)
  never outranks the original. The chat list is combined.
* **Never while another Angelo is open** (it may be the earlier version, still writing into the old folder; this
  Angelo's own children, such as Cycles' GPU listing, do not count): that launch works on the earlier folder in place
  (``state_paths.session_redirect``, in this process only, so it never reaches a child or an updated app), the new
  folder gains no state of its own, and the notice says so; the next launch with no other Angelo moves everything. The
  process list is read from the kernel (``process_identity``, Windows' Toolhelp snapshot), never by running ``ps``:
  this runs at register. An unreadable process list counts as another Angelo. A move already under way is finished,
  with renames only. A lock beside the record serializes two first launches.
* **Links move as links** and are never followed: a linked state folder moves as its link (or, when this version
  already has state, its entries merge in through it); a link inside it moves as itself (a junction counts as a
  link). Before each rename the whole carry-over decides each relative link (``carry_over_links.py``): one whose target
  moves with it to where its text will reach stays relative (two entries that both move); one whose target stays
  behind (outside the state folder, as a state folder linked as ``../angelo-data``, or in a retained sign-in profile)
  is first given the absolute target naming the same place; one whose target lands elsewhere (an entry kept aside in
  ``kept-from-<version>``) is left as it is, a known limit. Without the privilege to make links (Windows), a folder
  target gets a junction and any other link stays as it is. A relink a crash stopped is finished by the next fresh
  discovery or chat return that finds no other Angelo running (``version_carry_over._relinked``; a recorded chat
  return waits while one runs): discovery only looks through a lone twin, never renames it, since an Angelo still
  running may reach the state through it, and a launch that defers works on the state through it (the folder
  itself, resolved: snapshot storage refuses a link for its root); a recorded move already under way finishes its
  renames, the relink's included, while another Angelo runs, as before. A twin beside something else at its link's
  name is kept (it may be the only way to the state): found by discovery, the carry-over fails naming both and
  installs no redirect; met by a recorded move other than a chat return, the move stops naming both, and that
  session works on the state through the twin (a chat return's session stays on this version's
  state). Known limits: a note the earlier version's retry writes (``leave_pending``) can make the folder
  at the link's name before a lone twin is relinked, which is then that collision; and a session redirected to a
  linked state folder's target looks for an earlier carry-over's receipt beside the target, not beside the link. A
  junction moves across volumes as a
  junction naming the same folder, verified before it takes the name, and so does one inside a folder copied
  across volumes (never copied as its folder's content); one whose folder is on a disk not attached is compared by
  its target's text. A disk mounted at a folder cannot be recreated on another volume: the copy refuses it before
  anything is copied, naming it, so the person unmounts it or moves it out. A native sign-in profile stays where it
  is whether it is a folder or a link or junction to one. A new state folder that does not lead to a folder after
  the renames, or that is empty where a linked one should have arrived, is never reported as moved. On Windows every path is used in its extended-length form, so a
  deep snapshot never meets ``MAX_PATH``.
* **The earlier version stays usable.** People may stay on 1.0 or go back to it (``updates_and_reports.rst``,
  "Release lines"). The old state folder keeps a note of where the state went and a copy of the person's update,
  crash-report, welcome and mode choices (without a yes to the newer version). Angelo 1.0 opened again starts with its
  own preferences (unchanged: they were copied), those
  choices and no chats; a 1.0.x built with this module also says once where they went (1.0.9 is not: the note in the
  old folder says it there). Chats made there come over at the next launch of
  the newer version (any later one, from any earlier folder) with no other Angelo open: nothing here is replaced, so
  any clash stays in ``kept-from-<version>``,
  including that stint's snapshots. A chat left empty brings nothing.
* **One folder through a link** (this version's state folder and the earlier one reach the same folder) is the
  person's own setup: nothing moves.
* **Run once per process.** A preference read re-registers the add-on with the state open, so the carry-over runs only
  at the first registration. A launch that failed before moving anything works on the earlier folder, as a deferred
  one does. Known limit: host tests verify Windows NTFS open-lease rename rejection with an in-process rename
  simulator (``gc.disable()``) and an in-process registration re-enable fixture; live NTFS + Blender add-on
  disable/re-enable verification remains a Windows release-gate check. Host tests also leave a lone twin on the
  ``DONE`` chat-return path unexercised, and the real-junction case runs on Windows only. Known limit: two launches
  run the pre-rename lease sweep (``session_lease.release_for_migration``) with no rename after it. A whole-folder
  rename that finished before ``DONE`` was written leaves a ``MOVING`` record with neither the source nor a twin; the
  next launch sweeps before it finds that only the records remain. Where both version paths reach the same folder, a
  leftover relink twin is removed after the sweep, and the one-folder check then moves nothing (a harmless sweep).
  Known limit: the early relink (``_relinked``: a stopped relink's twin given its link's name again, or a leftover
  one removed) changes a link entry outside ``session_lease.moving``. Fresh discovery and the ``DONE`` chat return
  first check that no other Angelo runs, and registration reaches it once, before any chat opens; only a
  same-process caller that forces a carry-over with a chat's store already open can reach it with a lease open in
  the target folder. The state move after it still runs inside ``moving`` on the resolved folders.
  Known limit: each sweep is one full garbage collection, so it costs in proportion to the process's heap: at a
  version upgrade's startup that is what registration has made so far, but an add-on re-enable that migrates late in a
  long session pays a collection over everything the session holds. Host tests run each migration test against its
  own objects only (``tests/python/angelo_agent/startup_heap.py``).

An explicit ``ANGELO_STATE_DIR``, ``BLENDER_USER_CONFIG`` or ``BLENDER_USER_RESOURCES`` has no per-version folders, so
nothing is carried.

Code that names the per-version folder outside Blender (the external ``angelo`` command, the headless session's
preferences) uses ``cli_client.BLENDER_SERIES``. A base move must change it with the release: on the 5.3 line it is
``blender_release.RELEASE``, which ``test_native_api_drift`` keeps equal to the source's ``BLENDER_VERSION``. The
release gate is ``tests/python/angelo_agent/update_carry_over_gate.py`` (``releasing.rst``).

A start that did not finish
---------------------------

A third-party add-on that crashes natively as it loads ends the process before any Python error handling sees it
(Blender 5.3 #166395 Hair Tool, #166397). Once preferences that enable it are saved (an update's settings import
copies them, or the person enabled it), every later launch would end the same way and the app would never open
again. So a launch that finds a start that never completed enables only the add-ons that ship with Angelo
(``scripts/modules/angelo_safe_start.py``, wired by the startup module ``scripts/startup/angelo_start_guard.py``,
which Blender registers before it enables add-ons):

* **The start record.** Each launch in a window keeps one file per process in ``<config>/angelo-start``, created
  exclusively and locked (``flock``; on Windows ``msvcrt.locking`` of one byte past the record, since a Windows lock
  refuses reads of what it covers) from before the first add-on loads until its start completes. The operating system drops the lock when the process ends, however it ends. A later launch that
  can lock a record with a complete entry has found a start that never completed. A record still locked names its
  process, host and boot: when that process is gone (the system can release a dead process's lock a moment late),
  the record is found all the same; while it runs, the launch waits for it to end, at most 2.5 seconds for all
  records together, since a crashed process may still be ending (on Windows the crash dialog's Restart starts the
  next launch while the crashed one ends). A lock that goes while its process still runs is a start that completed,
  never a crash; one still held after the wait belongs to an instance still starting, so two instances start side
  by side. A held record from another host or boot (a settings folder shared over a network, a sandbox with its own
  process ids) is never judged by its process id, only left alone. A completing start empties its record before
  its lock goes, so a removal held up by another reader leaves nothing that reads as a crash; a found record that
  cannot be removed yet is marked found, never found twice. A record cut short is no crash, and goes once a minute
  old.
  On Windows the crashed process lives on while its crash dialog is open, still holding its record, so its crash
  handler (``creator_signals.cc``, ``crash_mark_start_record``) first marks that record crashed: a ``.crashed``
  file beside it, for the record ``ANGELO_START_RECORD`` names (``<pid>|<path>``, set by ``angelo_safe_start`` for
  this process's newest held record; a child that inherits it is never marked). A launch made while the dialog is
  open, from its Restart or from the icon, finds the marked record at once and opens safely. (1.0.11 had no mark:
  such a launch opened normally unless the crashed process ended within the 2.5-second wait.)
* **Completed** means Angelo's start-up has run what it owes this launch (``intro.startup_done``: the layout, the
  card that follows the splash, an update's settings import and the start-up file it reloads) and the window has run
  two seconds more; or three minutes have passed. Each bound is an instant (the reading it counts from plus the
  duration) that later readings are compared with, never a difference of two readings compared with the duration:
  the two disagree where the sum rounds (a clock reading just under a power of two), which decided a test on
  Windows by the machine's uptime (``Completion``). A crash after that is not a crash at start. A quit before it
  ends the record too, except on a launch that left add-ons off and has not yet saved them off: that record stays,
  so the next launch leaves them off again.
* **Add-ons enabled later in the session.** Blender enables add-ons again on every preference read: the setup
  card's settings import and the one in File > Defaults (which copy the preferences first), Revert to Saved
  Preferences, factory preferences, an application template. ``prefs_reload`` runs that step inside
  ``angelo_safe_start.enabling``, which holds a record through it and two seconds after, so a crash there makes
  the next launch start the same safe way.
* **What is left off.** Every third-party add-on, before Blender enables any: a user add-on or a user extension.
  Angelo's add-ons, Blender's hidden core ones and system extensions load as always. The preferences are saved
  without them once the start completes, and one notice (``angelo_agent.safe_start_notice``, its own card kind,
  translated) names them by their own names and says how to turn one back on (Preferences > Add-ons). One
  that crashes again is left off again on the next launch.
* **Which one it was.** Around each add-on of the person's that Blender enables while a record is held, a
  ``.loading`` file beside the record lists the add-ons being enabled, outermost first (one's ``register`` may enable
  another), rewritten in place on one open file (``Held.note_loading``; a file of its own, so a crash while it is
  written never cuts the record short). The launch that finds the record leads its notice with the innermost one it
  left off: "Angelo stopped while <add-on> was loading" (something else, such as an earlier add-on's thread, may have
  ended it then), then the others left off. A crash outside any add-on's enabling names none. Shipped add-ons are
  never written: the cost is one small write per add-on of the person's.
* **Add-ons that raise as they load.** Blender catches an add-on that raises as it imports or registers (a newer
  Blender's API removed something it uses), prints the traceback to the console and goes on; the start completes,
  so no record says so, and the add-on stays enabled and fails again at every launch. While a start or an enabling
  runs, ``scripts/modules/angelo_addon_failures.py`` wraps ``addon_utils.enable``: each of the person's add-ons that
  fails is collected with a one-line cause (its first error's type and first line, folders shortened to the file's
  name, so no home folder shows). Once the start completes, the ones still enabled and not loaded since are named
  on one notice (its own card kind, translated): a row each with its cause and **Turn off**, which the person clicks
  (as the Add-ons list's checkbox, then the preferences saved whatever Auto-Save says: the person asked for it);
  past five, how many more, which the console names. Nothing is undone or turned off by itself, exactly as stock Blender: what a ``register`` that raised
  part-way set up stays until Angelo restarts without the add-on (classes and the properties that use them, menu
  and header functions, draw handlers, timers, keymap items, tools, message-bus subscriptions, translations).
  Undoing it is not safe: a registered ``PropertyGroup`` that a runtime pointer property still uses is freed under
  that property, a native crash stock Blender never has. So a start names a failing add-on again at every launch
  until it is turned off or loads; a transient failure (a studio server offline) costs nothing. An add-on that is
  not installed at all is no failure (Blender's own line says so), Angelo's own and Blender's are never named, and
  one that loads on a later try in the same window is not named. An extension Blender finds incompatible is named
  too and stays enabled, so it comes back on its own once an update makes it compatible. An import's or update's
  notice names the add-ons that did not load and are not installed (five, then how many more) and only counts
  those that failed, which their own notice names with causes, so none is named twice. Without Angelo's add-on
  enabled, only the console names them. An add-on
  importable only from outside the add-on folders (``site-packages``) counts as shipped and is never named.
* **What loaded is recorded.** Each completed start (or preference read's enabling) writes, in this version's
  ``<config>/angelo-start/addon-loads.json``, the person's add-ons that loaded with their versions
  (``angelo_addon_loads``; module names and versions only, written only when it changes), and keeps this session's
  failures (``failed_now``). An update's card reads both to say which add-ons are not yet known to work on the version
  it installs (``updates_and_reports.rst``, "Your add-ons and the update").
* **The left-off add-ons are saved off.** A launch that left add-ons off saves the preferences once its start
  completes (``wm.save_userpref``), whatever Auto-Save Preferences says, with any other change still in memory, so
  a later normal start does not load them again.
* ``isolate`` decides whether a launch leaves third-party add-ons off (today: a start that never completed), so
  another reason, such as the first launch after a move to a newer Blender base, is one more condition there.
* **Where it does nothing.** ``--background`` runs and ``--factory-startup`` keep no record. A normal start costs
  one small file created, locked, written and removed, a half-second timer for its first seconds, a cached
  shipped-or-not lookup per add-on Blender enables and two in-place writes of ``.loading`` around each add-on of the
  person's.

The update gate's ``--crashing-addon`` case proves it end to end (``releasing.rst``, "Update carry-over gate"):
the update's first launch dies in a seeded add-on's native crash, the next opens with it off and the notice, and
the one after opens normally with it still off. ``test_blender_settings_import``'s ``crashing`` group does the same
for an import from a stock Blender folder. ``test_native_safe_start.py`` holds the record's state machine.

**What a person sees on Windows.** A crash in a windowed Angelo writes the crash log, then shows Angelo's crash dialog
("Angelo has stopped working", naming the crash log; Restart, View Crash Log, Close) and waits: the crash watchdog
stands down once it is up, and the process ends (exit 11) only when it is closed. The next launch opens with the
third-party add-ons off and the notice. Restart starts Angelo again from the dialog, while the crashed process is
still ending; that start, like any launch made while the dialog is open, opens safely (the crash handler marked
the record crashed before the dialog). The gate's windowed launches wait through that dialog
(``crash_dialog``): it reads the dialog's texts and presses its Close button through UI Automation, and the crashing
launch must show it, end with exit 11 after Close and leave the crash log; nothing suppresses the dialog.

Going back to an earlier version
--------------------------------

Blender keeps one user folder per version, so Angelo 1.1 (Blender 5.3) moves the
agent state (chats, snapshots, workspace) out of 1.0's folder into its own at its
first launch (angelo-studio #137, its ``version_carry_over``). Someone who opens
1.0.x again then finds no chats. From 1.0.10, the earlier version says once, in
a corner notice translated like the rest of the interface, that the newer Angelo
moved them and that nothing was deleted, and how to get them back: open the
newer Angelo, or install it again ("Your chats are in your newer Angelo",
``moved_state_notice.py``, shown by ``app_notices`` after a crash dialog and
before What's New; it stays until closed).

* **What it reads.** Only what the newer version leaves, never its code: the
  note in this version's state folder (``README-Angelo.txt``), or a newer
  version's carry-over record (``<product>/<newer>/config/angelo-carry-over.json``)
  whose ``from`` names this version's state folder, through any link and whatever
  the record's ``version`` or ``status`` (a move that stopped part-way moved
  chats too). The record covers a move that could not leave the note. A damaged,
  unreadable or oversized record, or an unreadable folder, tells nothing.
* **What it writes.** Nothing of the newer version: its state, record and note
  stay byte for byte. When the notice shows, the marker the newer version reads
  goes beside the note (``.angelo-moved-notice-shown``, #137's ``NOTE_SEEN``); the
  newer Angelo ignores both files when it looks for state to bring over, and
  removes the marker after its next move, so a later move is told again.
* **No per-version folders, nothing to tell.** An explicit ``ANGELO_STATE_DIR``,
  ``BLENDER_USER_CONFIG`` or ``BLENDER_USER_RESOURCES`` is never moved.
* **Not covered.** 1.0.9 and earlier have no notice (the note in the old folder
  says where the state went). The record does not name the newer Angelo's
  release, so the text says "your newer Angelo", not "Angelo 1.1".

``tests/python/angelo_agent/test_native_moved_state_notice.py`` lays the folders
out as #137 leaves them.

Bringing Blender settings over
------------------------------

A person switching from Blender copies their settings when they choose to:
"Use my Blender settings" on the first-launch setup card, or later **File >
Defaults > Import Blender Settings…** (also in Preferences > Save & Load).
``settings_import.py`` finds the folder and copies (standard library only),
``settings_import_apply.py`` applies the copy in the running app and
``settings_import_ui.py`` / ``settings_import_card.py`` are the menus, the
confirmation card and the result notice. ``blender_folders.py`` is the one place
that names stock Blender's folders; ``migrate_user_folder.py`` reads it too.

* **Which folder.** An earlier Angelo version's folder wins (an Angelo update):
  it is copied on its own at the update's first launch, without the setup card
  ("Moving to a newer Blender base" above). Otherwise, and always from the
  menu, stock Blender's folder: the newest version that is not newer than Angelo's
  Blender version (5.2 first), down to the previous major release as Blender's own
  import searches, and that holds something to bring: macOS
  ``~/Library/Application Support/Blender/<version>``, Windows
  ``%APPDATA%\Blender Foundation\Blender\<version>``, Linux
  ``$XDG_CONFIG_HOME/blender/<version>`` (default ``~/.config/blender``). With
  ``BLENDER_USER_RESOURCES`` or ``BLENDER_USER_CONFIG`` set the two apps already
  share that folder, so nothing is offered and the card says so; a
  ``BLENDER_USER_SCRIPTS``, ``BLENDER_USER_DATAFILES`` or
  ``BLENDER_USER_EXTENSIONS`` variable shares that one part, which is skipped, as
  is a part that is a link to Angelo's own. The card and the confirmation name the
  app and version ("from Blender 5.2", "from Angelo 5.1").
* **What comes over.** Everything in that per-version folder, as Blender's own
  import copies an earlier version's: ``userpref.blend`` (preferences, keymaps and
  input, add-on enablement and add-on preferences, Quick Favorites, asset library
  paths, extension repositories); user add-ons and the folders they keep their own
  settings in; extensions with their wheels and ``.user`` folders (Blender's MCP
  add-on comes over like any other); presets (operator, render, keyconfig,
  theme); app templates; startup scripts and modules; studio lights, MatCaps and
  HDRIs; fonts and colour management; bookmarks and recent files, added after
  Angelo's own entries when Angelo already has some.
* **What does not, and why.**

  - Blender's ``startup.blend``. Angelo builds its own start-up layout (Director
    with the agent chat) over the start-up file. Tested: a stock start-up file
    keeps that layout but brings its own scene and workspaces, and one saved in a
    workspace without a 3D view (Compositing) opens with no chat and no Director.
    The default scene stays in Blender's folder; the person can open it and save
    it as Angelo's start-up file (File > Defaults > Save Startup File).
  - The ``angelo-agent`` (or pre-rename ``toonlab-agent``) state an early Angelo
    build kept in Blender's ``config``: ``migrate_user_folder.py`` moves it, on
    request, with its records rewritten.
  - Blender's interface language and theme: the import keeps the language and
    look chosen in Angelo (on the setup card, or already in use), so Angelo keeps
    its own look. A theme saved as a preset comes over with the presets and is
    listed in Preferences > Themes beside Angelo Dark and Angelo Light. None can
    take their place: Angelo's two are named for Angelo (stock Blender's bundled
    "Blender Dark" / "Blender Light" live in Blender's own app, not in the folder
    copied), and the setup card always applies Angelo's bundled file
    (``setup_card.look_preset_path``), never a same-named file among the person's.
  - Anything outside Blender's per-version user folder: the machine-wide system
    folder, add-ons in other script directories (their paths come over, so they
    keep loading from where they are), caches, and autosave and recovery files in
    the temporary folder.
  - Versions outside Blender's own window (3.x and older) and versions newer than
    Angelo's Blender.

* **Copy only.** Blender's folder is read and never written, moved or deleted
  from; the host and window tests compare its every byte, time and link before
  and after. A link comes over as a link, except that one pointing into the copied
  folder points at Angelo's copy, so nothing Angelo writes through it reaches
  Blender's folder.
* **Angelo keeps working.** Reading the copied preferences makes Blender disable
  every add-on and enable the ones they list. A stock Blender's preferences do not
  list ``angelo_agent`` (Angelo's start-up enables it), so it is kept loaded and
  listed throughout and the chat and any card stay as they are, as on every other
  preference read (``prefs_reload``, "Preference reads" in the native editor
  document). The language (and
  its translation switches), the exact theme, Angelo's own add-on preferences and,
  on the card, changed mouse and Spacebar choices are put back, then the
  preferences are saved. An add-on that fails to load stops nothing: Blender prints
  its error, the corner notice after the import names it in one line, and Blender
  keeps it listed in Preferences > Add-ons, where it can be fixed or turned off; the
  next start is unaffected. Startup scripts, fonts and colour management take effect
  when Angelo next opens, and the notice says so. While an agent turn runs, the menu
  entries wait.
* **Backup and undo.** Before anything is copied, every file the import would
  replace is copied to ``settings-import-backup`` in Angelo's per-version folder,
  with a manifest of what it adds and replaces, written first so an interrupted
  import can still be undone. **Undo Settings Import** (File > Defaults,
  Preferences > Save & Load, and the notice's Undo import) asks first, then puts
  those files back, removes what the import added (a folder only when it is empty)
  and reads the preferences again with the same protections; the language and look
  stay. The confirmation card says the backup is made and how to undo. One import
  is kept, and its backup only belongs to the version folder it was made in.

Window chrome
=============

Angelo's main window is told from a stock Blender's at a glance by colour: the
operating system's title bar and the top bar (the application menu, the
workspace tabs and the scene selectors) are ``#076573``. The status bar, the
editors and their headers, the menus and the workspace tabs themselves keep the
theme's own colours.

The colour
----------

It is the darkest facet of the wordmark's "A" (``#087787``, the last entry of
``FACETS`` in ``build_files/utils/angelo_wordmark.mjs``) at 85% of its
brightness: every channel scaled alike, so the hue is the facet's. The facet
colour itself does not carry the text drawn on it; WCAG 2 asks 4.5:1 of
normal-size text (level AA):

================================================== =========== ===========
Text on the bar                                    ``#087787`` ``#076573``
================================================== =========== ===========
Menu titles (the theme's pulldown text)            3.72        4.77
Hovered menu title (white on its highlight)        4.34        5.37
Labels (the top bar's header text)                 4.53        5.80
macOS title (white at 85%)                         4.26        5.35
Windows title (white)                              5.25        6.73
================================================== =========== ===========

The macOS row is the title of the active window, which AppKit draws in its
label colour: white at 90% on macOS 26.3 (read from the app), 85% being the
lower figure used here. A window in the background has its title dimmed by
the system, as every background window has (about 2.6:1 on the teal).

Where it is set
---------------

The colour is theme data and appears nowhere in C++:

* ``space_topbar.header`` of the compiled default theme
  (``release/datafiles/userdef/userdef_default_theme.c``). "Angelo Dark"
  (``scripts/presets/interface_theme/Angelo_Dark.xml``) is an empty preset that
  restores this default.
* The top bar's ``header`` in
  ``scripts/presets/interface_theme/Angelo_Light.xml``, the other bundled theme.
  The two bundled themes are named "Angelo Dark" and "Angelo Light" everywhere: on
  the setup card, in Preferences > Themes (its label when no preset was applied
  yet is "Angelo Dark"). Angelo Light themes Blender's editors only; Angelo's chat,
  cards and top bar stay dark, so while Light is chosen the setup card says so in
  one muted line under its Look row (``setup_card.LIGHT_NOTE``, 1.0.5). Blender's Quick Setup form, which also listed them,
  never shows in Angelo (``generative_studio.rst``).

Blender already colours the title bar from the theme
(``wm_window_decoration_style_set_from_theme``): a main window takes the top
bar's colour, and any other window (Preferences, a render, an editor opened in
its own window) takes its editor's header colour or the default background.
That is unchanged. So every main window has the teal title bar, and an editor
window keeps a title bar that continues its own content. Until its first draw
a new window is cleared to the colour between the editors
(``TH_EDITOR_BORDER``), not to the top bar's colour, so a start does not flash
the whole window teal.

Two rules keep text readable on a top bar of any colour, Angelo's or a theme
author's:

* **Title text** follows ``GHOST_Window::coloredTitleBarNeedsLightText``: light
  text when white has the higher WCAG contrast against the title-bar colour
  (relative luminance up to about 0.179), dark text otherwise. A test on the
  colour's HSV value would call a saturated dark colour light: ``#087787`` has
  a value of 0.53 and would get dark title text.
* **Text drawn straight onto the top bar** (menu titles, borderless buttons)
  uses widget colours shared with every editor.
  ``widget_text_ensure_readable_on_topbar`` (``interface_widgets.cc``) replaces
  such a colour with the top bar's own header text only where it is below 4.5:1
  on the bar and the header text is better. The default theme keeps its own
  menu-title colour (4.77). In Angelo Light the shared pulldown text is dark (2.58 on the
  teal), so the top bar's menu titles use its header text (5.80). A theme whose
  text already reads on its top bar is not touched, and no other editor,
  header, menu or popup is.

The workspace tabs keep the theme's tab colours, which every editor's tabs
share. They bring their own background, so the default theme's tabs read at
5.8:1. Angelo Light's unselected tabs are 80% opaque: on the teal their dark
labels measure 3.9:1 (4.7:1 on a grey bar). The selected tab is opaque and
unaffected. Raising that would mean changing the light theme's tab colour for
every editor.

Platforms
---------

* **macOS.** The window's background colour shows through a transparent title
  bar, and the window's own appearance (dark or light, by the rule above) sets
  the title and button colours, so the result does not depend on the system
  appearance. Both are properties every window sets for itself, and nothing in
  the full-screen code changes them (full screen, where the title bar slides in
  over the content, has not been exercised by a run).
* **Windows 11** (build 22000 and later). ``DWMWA_CAPTION_COLOR`` carries the
  colour, rounded to the byte so the caption matches the top bar beside it, and
  ``DWMWA_TEXT_COLOR`` carries white or black by the rule above, so the title
  never depends on the system's own choice for a custom caption (its light or
  dark app mode is unrelated to the theme). **Written from the API
  documentation and not yet run on Windows.** Windows 10 rejects both
  attributes and keeps the system title bar; the top bar is teal there too.
* **Linux.** X11 and Wayland do not offer window decoration styles; only the
  top bar is coloured.

Other themes and saved preferences
----------------------------------

The teal belongs to Angelo's two bundled themes. A theme a user makes or
imports keeps its own top bar colour, and the title bar follows it with the
text chosen by the same rule. Themes are saved in ``userpref.blend``:
preferences saved by an earlier development build keep the top bar they saved
until Angelo Dark or Angelo Light is chosen again in Preferences > Themes. Those
saved before the presets were renamed still name "Blender Dark" or "Blender Light"
in Preferences > Themes (the label is the saved file's name) until a look is chosen
again; the colours are unaffected.
Nothing migrates them, because no released build wrote another colour.

Installer artwork
=================

The disk image's Finder window and the pages of the Windows installer are lit
like the splash (``release/branding/angelo/README.md``, "Installer artwork").
``build_files/utils/angelo_installer_art.mjs`` exports the files. Their sizes
and formats are what CPack and WiX consume:

* ``release/darwin/background.tif``: 1080 x 700 pixels at 144 dpi, LZW TIFF;
  ``CPACK_DMG_BACKGROUND_IMAGE`` when ``ANGELO_DMG_STYLED`` is on.
  ``release/darwin/buildbot/background.tif`` is the same file; nothing in this
  repository reads it (upstream's build bot did).
* ``release/windows/installer_wix/WIX_UI_DIALOG.png``: 493 x 312, 8-bit RGB
  PNG; ``CPACK_WIX_UI_DIALOG``, the bitmap of the welcome and finish pages.
* ``release/windows/installer_wix/WIX_UI_BANNER.bmp``: 493 x 58, 24-bit BMP;
  ``CPACK_WIX_UI_BANNER``, the top of every other page.

Both hosts draw their own text over these pictures, in a colour the artwork
does not choose. The exporter measures the WCAG 2 contrast of that text on the
pixels it writes and stops below 4.5:1 for text, and below 3:1 for the arrow (a
graphic) and for the white names explained below. The lowest contrast anywhere
in each text's box:

======================================================== ========
Text over the artwork                                    Contrast
======================================================== ========
Disk image: an icon's name in black, as Finder draws it  5.10
Disk image: the same at 85% strength                     4.56
Disk image: a name in white                              4.10
Disk image: the same at 85% strength                     3.40
Disk image: the dimmest chevron of the drag arrow        3.28
WiX dialog: title and description, black on the paper    21.00
WiX dialog: the finish page's check box text             18.42
WiX banner: title and description                        21.00
======================================================== ========

The exporter records these figures, the files' sizes and their checksums under
``installer_art`` in ``release/branding/angelo/coverage.json``.

The disk image window
---------------------

* **Size.** Finder draws a window's background picture at its size in points,
  and AppKit takes that size from the file's resolution: 1080 x 700 pixels at
  144 dpi are 540 x 350 points, drawn sharp on a Retina display. Upstream
  Blender's picture has the same size and resolution. The exporter reads both
  back from the file it wrote.
* **Layout.** The window is laid out as upstream Blender's: Finder bounds 100,
  100, 640, 472 (540 points wide, 372 tall with the title bar), 128-point icons
  with 12-point names, the application at 135, 190 and the ``Applications``
  link at 400, 190. ``DMG`` in ``build_files/utils/angelo_installer_scenes.mjs``
  holds these numbers and the picture is drawn from them;
  ``release/darwin/dmg_window.applescript.in`` applies them, and
  ``test_native_branding.py`` fails when the two differ.
* **Who applies it.** CPack itself only copies the picture into the image, as
  ``.background/background.tif``. With ``ANGELO_DMG_STYLED=ON``,
  ``packaging.cmake`` also gives CPack the script
  (``CPACK_DMG_DS_STORE_SETUP_SCRIPT``): CPack mounts the image and runs the
  script with the volume's name, and Finder stores the window's settings in the
  volume's ``.DS_Store``. That needs a GUI session and the user's Automation
  approval for Finder, so the option is off by default.
* **Title bar.** The window's 372 points include the title bar, which has been
  22 to 32 points tall (32 on macOS 26.3, from AppKit's frame for a titled
  window). The window therefore shows the top 340 to 350 points of the picture
  and never a strip below it; nothing is drawn in the last 10.
* **Names.** Finder draws an icon's name in black in a window that has a
  background picture, in the light and the dark appearance alike, because it
  treats such a window as light. The developer of a disk image tool reports
  this for macOS 10.14 and 10.15, and upstream Blender's picture depends on it
  (a light plate under the application's name). Each name therefore sits on a
  plaque whose middle facet is the A's ``#0b8a99``, the one teal of the A that
  carries black at 4.5:1 and white above 4:1; the measured box is 92 points
  wide, from 74 to 91 points below the icon's centre, where upstream's plate
  puts a 12-point name. The white rows of the table are the margin for a
  Finder that drew the names in the dark appearance's colour.
* **Other files.** Anything else at the top of the volume (``copyright.txt``)
  is placed in a row below the picture, outside the window.
* **Not run.** No styled image has been built. The script compiles
  (``osacompile``: its syntax and Finder's terminology) and has never been
  executed, and the names' colour and place come from the sources above, not
  from a capture of Finder on macOS 26.

The Windows installer pages
---------------------------

The MSI is built with WiX 3 and the UI set ``WixUI_Angelo``
(``release/windows/installer_wix/WixUI_Angelo.wxs``). Its pages are WiX's own
dialogs, laid out in installer units (370 x 270, each 4/3 of a pixel at 96
dpi). The set's three text styles declare no colour, so Windows Installer draws
every text in its default black, and the text controls over a bitmap are
transparent.

* **Dialog bitmap** (370 x 234 units at the top of ``WelcomeDlg``,
  ``ExitDialog`` and the other pages without a banner). The title is at 135, 20
  and the description below it, both 220 units wide: they begin at pixel 180,
  right of the 164-pixel panel, on white. The finish page's check box (135,
  190, 220 x 40) paints the dialog colour behind itself, so the paper settles
  into that colour (``#f0f0f0``, ``COLOR_3DFACE`` of the default Windows theme)
  above it: the check box and the button row below the bitmap continue the
  page. The exporter requires the check box's area to be exactly that colour.
* **Banner** (370 x 44 units at the top of ``InstallDirDlg`` and the pages that
  follow it). The title is at 15, 6 and the description at 25, 23; the longest
  line, the description of ``InstallDirDlg``, is in a control 280 units wide
  that ends at pixel 407. The paper is white to there, and the cap with the
  raven begins at pixel 418 on the banner's bottom edge and further right above
  it.
* **Scaling.** Windows Installer stretches a bitmap to its control, so at a
  display scale above 100% the artwork grows with the dialog and stays aligned
  with its text; it is not drawn sharper.
* **Not seen.** These pages have not been looked at on Windows: the validated
  installs were silent. The control positions are read from the WiX 3 sources
  of the three dialogs named above.

macOS notes
===========

* The bundle is ``Angelo.app`` (executable ``Angelo``). Its identifier is
  ``bundle.macos_id``, ``studio.hyperbond.angelo``, and is final; the
  thumbnailer extension appends ``.thumbnailer``, and the Linux desktop id is
  the same. macOS keeps per-identifier state (permission grants, saved window
  state), so a different identifier makes it treat Angelo as a new app and ask
  again; earlier development builds carried other identifiers, and nothing of
  their per-identifier state is migrated.
* The ``.blend`` type belongs to Blender. Angelo imports its definition
  (``UTImportedTypeDeclarations``), never exports it, and is an "Open With"
  editor that does not claim default ownership.
* ``CFBundleGetInfoString`` and ``NSHumanReadableCopyright`` come from the
  identity. The DMG is named ``Angelo-<version>-macos-<arch>.dmg``
  with volume name ``bundle.macos_dmg_volume_name``; its styled window
  (``ANGELO_DMG_STYLED=ON``) is described under "Installer artwork".

Windows
=======

The CI host renders and checks the Windows templates but does not build or
install them:

* Executables are ``Angelo.exe`` and ``Angelo-launcher.exe`` (the launcher is
  the shortcut target); every code path that looked for ``blender.exe`` or
  ``blender-launcher.exe`` uses the identity's names.
* The MSI has a new, fixed upgrade code (``windows.msi_upgrade_code``, never
  derived from the install folder and never to change once released), installs
  into ``Angelo`` (``%LOCALAPPDATA%\Programs\Angelo`` for the installing user by
  default, ``Program Files\Angelo`` with ``ALLUSERS=1``;
  ``updates_and_reports.rst``, "Windows installs per user") and registers
  under the ``Angelo`` registry key. The WiX
  template is configured from ``WIX.template.in``; the welcome art
  ("Installer artwork") and the executable file id
  (``CM_FP_<component>.<file>``) follow the identity. The
  register and unregister steps run ``Angelo.exe`` itself: the launcher returns
  immediately, so on uninstall Windows Installer would remove the files under
  the still-starting program and leave the registrations behind.
* The app id (``BLENDER_WIN_APPID``) is ``windows.app_user_model_id``; it is the
  taskbar identity and the file-type ProgID. Registration adds Angelo as an
  "Open with" choice for ``.blend`` and makes it the default only when no
  application is (so an Angelo-only machine opens files by double-click); it never
  replaces another default unless ``windows.claim_blend_default`` is true.
* The thumbnail handler has its own CLSID (``windows.thumbnail_clsid``). The
  ``.blend`` shell-extension key itself is shared by nature (one handler per
  extension): the last app to register wins, and unregistering removes it only
  while it still names Angelo's handler, so uninstalling Angelo cannot remove a
  Blender handler registered afterwards.
* The MSI is ``Angelo-<version>-windows-<arch>.msi``. The MSIX manifest
  (``AppxManifest.xml.template.in``; buildable, not the primary channel) uses the identity's
  package name, publisher display name, application id and ``angelo://``
  protocol. The package name and publisher must match the Store reservation.

Windows validation
------------------

The Windows checks run in four stages on a throwaway Windows Server 2022
machine with an NVIDIA T4 GPU ("Running it on Google Cloud", below); what a
stage does not establish is marked. Server 2022 is not Windows 10
or 11, and the machine's build folder has no git history, so About shows Date,
Hash and Branch as "Unknown" there.

*Identity*, ``windows_validate.ps1``:

* A full ``make.bat lite`` build (Visual Studio Build Tools 2022 17.14); the
  executables are ``Angelo.exe`` and ``Angelo-launcher.exe``; the version
  resource reads Hyperbond Studio PTE. LTD., Angelo, 1.0.0; a background run
  resolves its config folder to ``...\Roaming\Angelo\5.2\config``; ``cpack -G
  WIX`` produces ``Angelo-1.0.0-windows-x64.msi``.
* Alone: the silent install registers ``Angelo.Desktop`` as the ``.blend`` default
  (nothing owned it), the installed program runs, and the silent uninstall removes
  the ProgID, the Open With entry and the default.
* Beside a stock Blender 5.2.2 MSI installed first: the stock folders are first
  shown not to change by themselves; Angelo's install and a run then leave every
  entry in them unchanged; Blender stays the ``.blend`` default; Angelo is an Open
  With choice; after Angelo's uninstall Blender still starts (``Blender 5.2.2
  LTS``) with its default.

*Team account client*, ``windows_team_checks.py`` (the fake console; the installed
app's own Python and add-on), both as SYSTEM and in the desktop session as a
signed-in user:

* **Credential Manager:** the sign-in and the grant key are two items, named
  ``studio.hyperbond.angelo.team-sign-in`` and ``...team-grant-key``, listed by
  ``cmdkey /list`` without the secret; a 2 KB secret round-trips; a secret over the
  2,560-byte limit is refused as ``too_long``; deleting removes the item.
* **Sign-in:** the PKCE loopback sign-in completes; the loopback server listens on
  ``127.0.0.1`` only and the sign-in adds no Windows Defender Firewall rule. In the
  desktop session the loopback address opens in the default browser (Microsoft
  Edge) and the branded "You're signed in" page renders.
* **Refresh lock:** four threads asking at once cause one refresh and one rotation;
  two more processes restoring the same stored sign-in at the same moment (the
  ``msvcrt.locking`` lock) both end signed in and nothing is revoked; the lock is
  released at once when its holder is killed.
* **Group Policy values** under ``HKLM\SOFTWARE\Policies\Hyperbond\Angelo``: every
  key and value type (``REG_SZ``, ``REG_DWORD``, ``REG_MULTI_SZ``, and
  ``REG_EXPAND_SZ``, which is expanded) becomes the policy the app
  enforces (``ConsoleURL``, ``GatewayURL``, ``RequireTeamSignIn``, personal
  connections blocked, ``Organization``, ``EmailDomains``, ``AdminContact``,
  ``ExtraCACertificates``); HKLM wins over HKCU, a key only in HKCU still applies;
  unusable values read restrictively and are reported; ``HKLM\SOFTWARE\Policies``
  is one shared key, so 32- and 64-bit programs read the same values.
* **Sign-out:** the grant is revoked, both Credential Manager items are gone and a
  later refresh is refused.

*Thumbnail handler*, ``windows_thumbnailer_build.ps1`` and the desktop checks:

* The Lite build leaves ``BlendThumb.dll`` out (``WITH_BLENDER_THUMBNAILER`` is
  off), so a normal Lite build never compiles the handler. The step switches the
  option on in the build folder, builds only that target and switches it off
  again: the DLL compiles and links (470 KB).
* ``BlendThumb.dll`` registers per user (its ``DllRegisterServer`` writes
  ``HKEY_CURRENT_USER``, as upstream's does), COM creates the class by the Angelo
  CLSID, and called directly on a ``.blend`` saved by Angelo's own window it
  returns a 256 by 256 thumbnail (the saved scene's own preview);
  unregistering removes it. It needs ``tbb12.dll`` beside it, which the Lite
  install does not ship (a build that ships the handler ships TBB).
* **Not verified:** Explorer's own thumbnail route. Asked for the same file, the
  shell answers ``0x80040154`` (class not registered) although it renders a PNG
  on the same machine. The cause is not established; the machine's
  configuration (an administrator with User Account Control off, Server 2022)
  may be why, since per-user COM registrations are treated differently for
  elevated processes. Check it by hand on a normal Windows 10 or 11 desktop.
* An install for all users (``ALLUSERS=1``) runs the registration step as
  SYSTEM (``Angelo.exe --register-allusers``), so ``DllRegisterServer`` writes
  SYSTEM's own ``HKCU``: a signed-in user gets no handler from the installer
  alone, until ``Angelo.exe --register`` runs as that user. This is how the
  upstream code is written; it is recorded here, not changed. The default
  per-user install runs ``Angelo.exe --register`` as the installing user, so
  that user gets the handler.

*Desktop session* (an automatically signed-in local user on the NVIDIA T4,
OpenGL), ``windows_gui_checks.ps1`` and the identity suite's Windows window
phase:

* Angelo's window starts and reports the graphics card (``Tesla T4``, OpenGL).
  The splash reads "Angelo 1.0 · Blender 5.2.2 LTS". About reads "Angelo — based on
  Blender", "Version: Angelo 1.0.0", "Based on Blender 5.2.2 LTS", and offers
  What's New, Credits, License, Angelo Website and Blender Website.
  The status bar reads "Angelo 1.0 (Blender 5.2.2)". The Help menu lists Manual,
  Support, User Communities, Release Notes, Report a Bug, Request a Feature,
  Blender Manual and Save System Info. The executable is ``Angelo.exe`` and the config folder is
  Angelo's.

The desktop checks start from the user's own logon, through the Run key with
User Account Control off (``windows_cloud_bootstrap.ps1``), because a program
started by a scheduled task, even with the user's elevated token, has no
Credential Manager vault ("not available in this sign-in session").

**Not covered** by any run: Windows 10 and 11 as such; an in-place upgrade by a
newer MSI; the optional MSIX package; the crash and GPU dialogs; the taskbar
group and pinned name by eye, the Open With menu as Explorer draws it and the
installer's exit-page checkbox; Explorer's thumbnails (above); a release build
with the full feature set and its installer shipping ``BlendThumb.dll``; the team
Claude and Codex runtimes on Windows (the machine has neither tool); an
``ExtraCACertificates`` value behind a TLS-inspecting proxy; the team account's
status bar on Windows (the GUI suite that draws it is macOS-only, because
Windows resolves its folders from known-folder APIs, which the suite's home
isolation cannot redirect); a sign-in against a real console; and code
signing.

By hand, on a Windows 10 or 11 x64 machine with Visual Studio 2022, the pinned
libraries (``lib/windows_x64``), Git LFS, CMake and WiX Toolset 3.x on ``PATH``,
for what is not covered:

#. Install the MSI (with and without a stock Blender): the Start and taskbar names
   read Angelo, the taskbar group is Angelo's, and File Properties > Details shows
   Hyperbond Studio PTE. LTD., Angelo and 1.0.0.0 with the "Based on Blender" comment.
#. Right-click a ``.blend``: Open with lists Angelo; with a stock Blender
   installed, Blender stays the default; thumbnails for ``.blend`` files appear
   after ``Angelo.exe --register`` (a build that ships ``BlendThumb.dll``); install
   a newer Angelo MSI over an older one and confirm it upgrades in place (same
   upgrade code).
#. The crash and GPU dialogs only appear on a real crash or an unsupported
   graphics card; if one appears, read the wording ("Angelo has stopped working",
   "Report a Problem", the ``angelo.crash.txt`` log in the temporary folder).
#. MSIX (optional, not primary): package from
   ``<build>\release\windows\msix\AppxManifest.xml.template`` once a Store identity
   is reserved.

The scripts: ``scripts/angelo/windows_validate.ps1`` runs the identity stage and
prints a PASS, FAIL or SKIP line per check (``-StockBlenderMsi <installer>`` adds
the side-by-side scenarios; ``-ResultsDir`` keeps ``results.json``, the MSI logs and
the folder diffs as evidence). The others are named under "Running it on Google
Cloud". All of them install and uninstall Angelo (the identity stage also the
stock Blender) on the machine they run on, so use a throwaway one. None touches
credentials or a real console; the tools and repository access are yours.

Running it on Google Cloud
--------------------------

``scripts/angelo/gcp_windows_validate.sh`` runs the whole check unattended on a
throwaway Compute Engine machine (Windows Server 2022, ``n1-standard-16``, a T4
virtual workstation GPU, 300 GB SSD). It needs a signed-in ``gcloud``,
``ANGELO_GCP_PROJECT`` (your Google Cloud project), ``ANGELO_GCP_ZONE`` (a zone
of it with T4 GPUs) and ``ANGELO_GCP_NAME`` (the machine's name; its network,
firewall rule, service account and default bucket are named after it); the
script stops with a message naming any of them that is missing::

   scripts/angelo/gcp_windows_validate.sh up       # create everything and start (commit first)
   scripts/angelo/gcp_windows_validate.sh status   # stage, result objects, newest log lines
   scripts/angelo/gcp_windows_validate.sh fetch    # results, MSI logs, folder diffs, screenshots, the MSI
   scripts/angelo/gcp_windows_validate.sh redo     # after more commits: send what changed and run again
   scripts/angelo/gcp_windows_validate.sh stop     # power off (the disk stays; redo starts it again)
   scripts/angelo/gcp_windows_validate.sh down     # delete the VM, network, bucket and service account

``ANGELO_GCP_STAGES`` picks what a run does, joined by ``+`` (default
``identity+teams``):

* ``identity``: ``make.bat lite 2022b``, then ``windows_validate.ps1``: the
  executable names, version resource, default folders, ``cpack -G WIX`` and the
  install, run and uninstall scenarios, alone and beside a stock Blender. The
  Lite build carries Blender's build info (``blender_lite.cmake`` forces it off;
  the script configures with ``nobuild``, turns ``WITH_BUILDINFO`` on and then
  builds), and no MSI is packaged from a build without it: every MSI an install
  check accepts names its commit by the hash the program reports. Nothing else
  about Lite changes.
* ``teams``: ``windows_teams_validate.ps1`` installs the MSI and runs
  ``windows_team_checks.py`` with the installed app's own Python against the
  fake console (no account, no network): Credential Manager, the loopback sign-in,
  the refresh lock, the Group Policy registry values and the sign-out wipe.
  Every install, uninstall and MSI check on the machine takes only the build of
  the commit under test (``windows_msi_commit.ps1``, ``msi_commit.py``): a build
  manifest in the MSI's folder (``angelo-identity-build.json`` from ``identity``,
  ``angelo-release-build.json`` from ``release``) must name the file, its SHA-256,
  that commit and the build hash the built program reports for it. The newest
  MSI on the disk is never taken: when a build was skipped it is an earlier run's
  build of another commit. Without that install the later checks fail as skipped.
  The commit under test is the commit sent, returned only once the tree is proven
  to be it (``Get-SentCommit``), never instance metadata or an environment
  variable set at boot: a queued ``sync`` changes the tree while those keep the
  old value. A tree the send did not make proves nothing, so no commit is
  returned for it; the bench reads its commit inside each mode's own error
  handling, so a refusal still ends the desktop session with its ``DONE`` and
  reason instead of leaving the stage waiting out its hours.
* ``thumbs``: ``windows_thumbnailer_build.ps1`` builds ``BlendThumb.dll`` in the
  existing build folder (the Lite build leaves it out) and switches the option
  off again.
* ``agent``: ``windows_agent_validate.ps1`` installs CI's Python 3.13 (NumPy,
  jsonschema) and Node.js LTS, builds Lite with the macOS development build's
  OpenSubdiv and WebP options, then runs the host suite, the storage suites, the
  real-NTFS checks (``windows_agent_checks.py ntfs``, also inside ``Angelo.exe``)
  and the BACKGROUND native suites. With ``gui`` as well, the desktop session runs
  ``windows_agent_gui.ps1``: the official Claude Code and Codex CLIs installed for
  that user, ``windows_agent_checks.py cli`` inside the app started by its
  launcher, and the native suites with ``--gui``. No provider sign-in, no token.
  Results: ``agent_execution.rst``, "Windows validation".
* ``gui``: the checks that need a signed-in desktop. The setup creates a
  throwaway local administrator (random password, never printed),
  turns automatic sign-in on, sets the browser policy that skips its first-run
  page, turns User Account Control off (the checks need an administrator's full
  token in the user's own logon), adds a Run-key entry and restarts once. At
  sign-in ``windows_gui_checks.ps1`` runs in that session: the team checks with
  the sign-in page opened in the default browser and captured, Angelo's real
  window (the identity suite's Windows window phase: splash, About, Help menu,
  graphics renderer) and the thumbnail handler. Afterwards the user, the
  automatic sign-in, the Run key and the UAC setting are put back. A failure in
  this stage never loses the other results: everything uploads at the end.

* ``release``: the full-feature build (``native_editor_build.rst``, "Full-feature
  Windows x64 build") and its MSI, the MSI's agent runtime checked and run from
  the unpacked MSI (``windows_agent_runtime_check.ps1``), then the BACKGROUND
  native suites on it; ``test_blender_release_features`` must report
  ``full_feature_build: true`` (``windows_release_validate.ps1``). The agent
  runtime comes from the bucket's ``agent-runtime/`` folder, uploaded with
  ``agent-runtime DIR`` (``releasing.rst``, "Agent runtime"); the machine checks
  it against its ``SHA256SUMS`` and builds with it as
  ``ANGELO_AGENT_RUNTIME_DIR``. Before it the machine installs the GPU
  toolkits found in the bucket's ``toolkits/`` folder and brings
  ``lib\windows_x64`` to the pinned commit. The CUDA Toolkit, the OptiX SDK and
  the AMD HIP SDK are licensed downloads: whoever runs the stage downloads them,
  accepting their terms, and uploads them with ``toolkits FILE...``; the machine
  never fetches them itself. ``windows_toolkits.ps1`` installs them, each only
  after its Authenticode signature is ``Valid`` and from the vendor itself
  (NVIDIA Corporation for CUDA and OptiX, Advanced Micro Devices for HIP);
  anything else is refused and logged in ``toolkits.log``, and so is an OptiX
  ``.zip``, which carries no signature. Intel's ``ocloc`` (the Graphics Offline
  Compiler for OpenCL, the oneAPI kernels' compiler) comes as Intel's oneAPI
  offline installer (``ocloc*.exe``, signed by Intel Corporation), run silently
  with ``--eula accept`` (supplying it accepts Intel's license for it), or as an
  ``ocloc*.zip``; either way every ``.exe`` and ``.dll`` beside its ``ocloc.exe``
  must carry Intel Corporation's signature before ``OCLOC_INSTALL_DIR`` names that
  folder. No display driver is installed: CUDA
  gets its compiler and runtime parts only, never ``Display.Driver`` (CUDA 13
  moved ``crt`` and ``nvvm``, the ``cicc`` front end nvcc runs for every kernel,
  out of ``nvcc`` into parts of their own, so both are requested). Each CUDA must
  then hold every program and header nvcc runs (``cicc``, ``ptxas``,
  ``fatbinary``, ``nvlink``, ``cudafe++``, the ``crt`` headers) or the stage fails
  naming the missing file; an earlier run's install that lacks one is installed
  again, and a changed ``windows_toolkits.ps1`` reruns the stage like a changed
  pin file. The
  HIP bundle (``AMD-Software-PRO-Edition-...-For-HIP.exe``, whose documented
  ``-install`` installs "both driver and applications") is not run: only the
  SDK's own MSIs inside it (SDK core, runtime compiler, ray tracing), each
  signature checked again, go through ``msiexec``, and the Radeon driver and
  software beside them are never extracted. ``angelo-hip-args`` set on the VM
  runs the bundle itself with those arguments instead. The installed set is
  pinned: ``scripts/angelo/windows_toolkit_pins.json`` names each installer the
  release takes (OptiX SDK, each CUDA toolkit, the HIP SDK) by the SHA-256 of the
  vendor's own file, at the versions Blender pins for its release builds. An
  installer in ``toolkits/`` whose SHA-256 is not pinned is skipped with a log
  line and never installed, a pinned installer missing from the folder fails the
  stage, and a pin whose ``sha256`` is still ``TBD`` fails it before anything
  runs. ``OPTIX_ROOT_DIR`` names the SDK whose ``optix.h`` reports the pinned
  version and ``HIP_PATH`` the pinned HIP version's folder, also beside an older
  install. ``<toolkits>\toolkits-installed.json`` records what was installed
  (each pin's version, SHA-256 and signer, the OptiX and HIP folders and the
  ``CUDA_PATH_V*`` folders) for the build's record, and ``gpu_sdk_pins.py``
  judges the versions against Blender's pins before configuring. A pin's
  SHA-256 is recorded only after the file matched its vendor's published
  checksum (or came from the vendor's own site where none is published) and its
  signature is ``Valid``. Intel's ``ocloc`` is pinned the same way, and
  ``OCLOC_INSTALL_DIR`` names the ``ocloc.exe`` whose file version ends in the
  pinned version (Intel numbers it like its graphics driver, ``32.0.101.8424``),
  never simply the newest oneAPI ``ocloc`` on the machine. A refused or failed
  installer leaves the stage to run again next time, and the build then stops
  in seconds for the missing toolkit. ``release-build`` sends ``HEAD``, runs only this
  stage and then ``wait-off``, which waits for the run's end and confirms the
  machine is powered off, stopping it itself if it is still running 15 minutes
  later (it refuses to start while the machine is running, which means another
  run is using it). The release stage uploads ``release-results.json`` as soon
  as it ends, and a ``FAIL`` in it ends the wait at once, hold or not:
  ``wait-off`` names the failed checks, stops the machine and exits 1. A run that reaches the machine's maximum run time first is
  stopped by it; ``release-build`` again continues the incremental build.

With ``ANGELO_GCP_HOLD_MINUTES`` above zero (``redo``), the machine waits before
the desktop stage, and again at the end of the desktop session, running
PowerShell scripts put in its bucket (``windows_command_queue.ps1``):
``send FILE.ps1`` runs one as the administrator (``send FILE.ps1 gui`` in the
desktop session), ``sync`` sends what changed since the confirmed commit to the
machine's tree without a restart, ``out`` prints the newest outputs and
``release`` (``release gui``) ends the wait; otherwise it ends after that many
idle minutes. Whoever can write the run's bucket already decides what the
machine builds and runs, so this adds no new trust. The archives are made with
``COPYFILE_DISABLE=1`` (macOS tar otherwise adds an AppleDouble ``._name`` entry
per file with extended attributes, which would reach the machine and its build)
and the delta lists with ``--no-renames`` (a renamed file's old path is deleted
there too) and ``core.quotePath=false`` (a non-ASCII path travels as its UTF-8
name, not git's octal escapes); the delta archive's paths are literal pathspecs
(``gcp_windows_source.sh``).
The launcher's wait for a run's end (its result, the stall guard, the power-off
check) is ``gcp_windows_wait.sh``. On the machine, the stages that run from the
sent tree (GPU toolkits, desktop session, bench) are in
``windows_bootstrap_stages.ps1``, which the startup script dot-sources only once
the tree is proven to be the sent commit; a stage that needs a restart says so,
and only the startup script restarts the machine.

The machine unpacks every archive (the first send, a full or delta refresh,
``sync``) with ``source_extract.py``, sent beside them: Python's ``tarfile``
keeps each name its exact UTF-8 path. Windows ``tar.exe`` decoded names through
the OEM code page and wrote a garbled twin of each non-ASCII path beside the real
file, which the release's ``source-clean`` check then refused. A delta's deleted
files go first; a path whose type the commit changed (a file that became a
folder, or the reverse, even a folder kept by ignored files) is made way for in
the tree, though never a folder holding a repository; and a name differing only
in letter case is renamed to the commit's spelling (NTFS and APFS keep an old
spelling otherwise). Only files whose content differs are written, and those are
stamped with the current time, so an unchanged file keeps its time and a changed
one is always newer than the last build, even when an older commit is sent again.
Nothing is written outside the tree: absolute, ``..``, ``:`` (an NTFS stream),
``.git`` and link members are refused, and a link already in the tree (a
symbolic link or a Windows junction) in the way of a member or a listed deletion
is itself removed, never written or deleted through. The launcher refuses to send
a commit the machine could never make exact: one that tracks a symbolic link, or
two paths (files or folders) that differ only in letter case
(``source_tree.py sendable``).
Every send also carries the commit itself (its object and the tree
objects the machine lacks), which the machine installs (``source_tree.py
commit``); it then restores any tracked file that differs from the commit's own
objects (never a Git LFS file, whose object is its pointer), removes every
untracked, non-ignored file (leftovers of an earlier extraction, files deleted
since; only once HEAD and the index are the sent commit, since a stale HEAD or
index would make newly sent files untracked too), and proves the tree is the
commit by ``release_checks.py source-clean``'s rule, submodules aside, with two
checks git status cannot make: every tracked path has the commit's exact
spelling on disk, and every Git LFS file of the commit (read from the commit's own
pointer blobs, cross-checked with the index; ``angelo-lfs-real.txt`` in every send
only adds to it) is a regular file and not a Git LFS pointer, which the LFS clean
filter passes unchanged: the build installs some, and the native suites read others
(Blender's ``tests/files``; 2.3.0 R3 sent ``tests/files/animation`` as pointers).
Known limits: the inventory trusts git's own answers once their headers, sizes and
index agree (a git that returns another body of the same length is not detected),
and a pointer is recognised by the current Git LFS header (also with CRLF line
ends), not the legacy ``hawser`` spelling.
Every send refuses a pointer in the launcher's checkout first. After each stage
the machine names any untracked file the stage wrote into the tree (it would make
the next send all of ``HEAD``); it removes none. The tools let git open the tree
although another account (a desktop or bench session) runs them, for that tree
alone; ``release_checks.py`` keeps git's ownership check. A send already received and
proven (the machine stopped before recording it) is done, not refused.

Which commit the machine has is known only from the machine
(``source_send.py``, ``windows_source_send.ps1``). Each send is its own folder,
``input/send-<nonce>/``, finished by ``send.json`` (commit, mode, base); the
machine is told the nonce only after every file is up. Only once the tree is
proven does the machine write ``input/confirmed-commit``, the one base the
launcher computes a delta from; the launcher writes ``input/pending-commit``
(what it is sending) and never the machine's state. A send cut off on either
side (the upload, or the machine stopping mid-receive) leaves that marker as it
was, so the next send is a delta from what the machine really has; a delta is
applied only onto its own base, and a tree that cannot be proven clears the
marker, so the next send is all of ``HEAD``. Every boot proves the confirmed
commit again and publishes it (a clone publishes its own tree's). Every stage,
and every script that builds or tests the source (``windows_validate.ps1``,
``windows_agent_validate.ps1``, ``windows_thumbnailer_build.ps1``,
``windows_final_runs.ps1 -Stage``, so also when a queued command runs one),
refuses a tree that is not exactly the commit sent, in ``source-clean``'s words.
The launcher's "uploaded commit" marker, written before the machine had the
commit, is gone: twice a cut-off send left it naming a commit the machine never
received, and the next send was an empty delta from it.

One send is one commit. The launcher reads ``HEAD`` once; the archives, the
commit pack, ``send.json`` and the machine's metadata all take that commit. The
Git LFS files and the sendable check read the working tree, so a send whose
``HEAD`` moved, or whose tracked files changed, before ``send.json`` went up is
refused with nothing naming it. A send that read ``HEAD`` at each step once
named one commit and packed a newer one made during it.

Nothing is pushed anywhere: the source travels as an archive of ``HEAD`` plus
every Git LFS file of the commit, real (~870 MB uncompressed at 2.3.0, most of it
Blender's ``tests/files`` that native suites read; the build itself installs ~40 MB of
them) through a private bucket that only the machine's service account can read.
The launcher refuses to send while any Git LFS file is a pointer in the checkout
(reading the files' bytes, and printing the count, which must be 0); a release
sender checkout is filled from the local Git LFS cache once (``git lfs checkout``),
and the release build refuses to install a pointer. The machine sits in its
own network whose only inbound rule is IAP's RDP range, so nothing is reachable
from the internet. The Windows libraries come from Blender's own server at the
commit the checkout pins. A startup script installs the GPU driver, the build
tools and the Cloud SDK, runs the stages, uploads the results and powers the
machine off. ``redo`` uploads only the files that changed since the commit the
machine confirmed (``redo --full``, or no confirmed commit, sends all of
``HEAD``), and the large files every time; the machine writes only the files that
differ, so the incremental build recompiles just what depends on them, a full
send included.

Run time and lifetime: on this machine a cold run (tools, libraries, full
build, all checks) takes about 80 minutes and a full rebuild plus the checks
about 50; a run that only changes a few files is mostly the checks (the desktop
stage adds about 10 minutes for its restart). A running machine is billed by
the hour, and its disk also while the machine is stopped. The machine stops
itself when a run ends and, at the latest, after its run's own limit, which
each start sets on the machine and Compute Engine enforces outside it
(``ANGELO_GCP_RUN_HOURS``; ``ANGELO_GCP_MAX_HOURS``, 8, by default; a bench
its ``ANGELO_GCP_BENCH_HOURS`` plus one), put back to the default once the
machine is off (or when its start is refused), so no later send inherits it. While a run is on, the machine
uploads a heartbeat every 5 minutes (``live/HEARTBEAT``: the time, the last
write under its output folders and its newest log's tail), and the Mac's wait
stops a run (on ``ANGELO_GCP_STALL_CONFIRM``, 2, readings in a row) whose
heartbeat is older than ``ANGELO_GCP_HEARTBEAT_MINUTES``
(20), or a bench whose output has not changed for ``ANGELO_GCP_STALL_MINUTES``
(45), saying where it stalled: a hung step ends there, not at the maximum run
time (a bench's preparation once hung silently for 8 hours). A bench's
preparation before its desktop session also has its own deadline on the
machine (``ANGELO_GCP_BENCH_PREP_MINUTES``, 90; a prep's sign-in wait added):
past it the stage is ended and the run fails with ``result/FAILED`` naming
the last lines. Builds can be quiet for longer, so they are held to the
heartbeat and the limit only. ``ANGELO_GCP_TEST_PREP_HANG_MINUTES`` (test
only) makes the preparation hang, and ``ANGELO_GCP_RUN_DURATION`` (e.g.
``25m``) sets the limit outright, so each guard can be shown to fire with an
unbilled ``bench dry``. Before anything else writes, a new send (its nonce
read and new) removes the A/B arm copies under ``bench\ab`` that are not its
own: other labels' ``src-``, ``overlay-``, ``arm-*-overlay.tar.gz`` and
``candidate-`` copies, and app copies of an older candidate under its own
labels. Each is logged with its size (``logs\disk-hygiene-*.log``); links are
never followed, and sign-ins, profiles, the frozen candidates and every
``out*`` result folder stay. A send that builds or benches then refuses to
start below ``ANGELO_GCP_MIN_FREE_GB`` (30, set on every send) free, naming
the largest folders; a held send never does, so a full machine can be cleaned
by hand. The heartbeat reports ``free_gb``; per-label copies once filled a
300 GB disk. The bench user, new on every send, takes its rights from one
local group granted on ``C:\angelo\bench`` once per machine (that one walk
lists each item, so it shows as progress). A desktop session left from an
earlier send exits, and an arm
whose copies were removed is prepared again. It is
stopped, never deleted, so the build tree survives. Run
``down`` when the machine is no longer needed. ``gcloud`` asks for a new
sign-in (``gcloud auth login``) after some hours; a run that is waiting keeps
going without it.

For checks by eye, connect with an RDP client through an IAP tunnel (``gcloud
compute start-iap-tunnel <vm-name> 3389 --local-host-port=localhost:3389
--zone <zone>``, where ``<vm-name>`` is ``ANGELO_GCP_NAME`` and ``<zone>``
``ANGELO_GCP_ZONE``; user and password from ``gcloud
compute reset-windows-password``), which keeps RDP off the public internet.

Links
=====

Help menu entries (Manual, Support, User Communities, Release Notes, Report a
Bug, Request a Feature, then Blender Manual under a "Blender" heading, the
splash and About links) come from the ``urls`` table. The Angelo
menu's About opens Angelo's About card (``about_card.py``, ``angelo.show_about``;
Blender's About popup is the fallback without the add-on): Angelo's links (What's
New, Credits, License, angelo.studio) first, then blender.org below a rule.

**No donation link.** Angelo shows no Donate, Support Blender or Development
Fund link anywhere: not in Help, About, the splash, the start panel or
Preferences, and the ``urls`` table has no donation destination (``FUND`` is not
a ``wm.url_open_preset`` type). The maintainer's decision (2026-11-01): the app
does not ask people for donations. Any support for the Blender project comes from
Hyperbond directly, not through a prompt in the app. Blender stays fully
credited: "Based on Blender", Credits, License and blender.org in About, the
Blender Manual in Help, the status bar, bundle and file properties and the
readme. ``test_native_app_identity.py`` (``NoDonationLink``) and the About card
and identity window suites check that no donation link is reachable. Every About (card, popup, the macOS app menu's panel) shows
the version in the title bar's convention (``APP_VERSION_DISPLAY``: "1.0" for
1.0.0) with "Based on Blender 5.2.x" and the build date and hash, never the
source branch.
OS windows and commands say Angelo or what they do, never Blender: a file
browser window is titled with its operation ("Save As", "Import FBX"), F12 opens
"Render", the quit command is "Quit Angelo", and the factory resets are "Load
Factory Settings" and "Load Factory Preferences". The Angelo destinations are pages on ``angelo.studio``; ``pending_urls``
lists those a release must still confirm. The Blender
entries (Blender Manual, Python API, license, credits, website, extensions,
and developer links) document or credit Blender itself.

**Feedback.** "Report a Bug" and "Request a Feature" in Help, and chat bar :menuselection:`+ --> Report a bug…` and
:menuselection:`+ --> Request a feature…` (the menu's footer; ``feedback_ui.py``), open the website's feedback form,
``urls.feedback``, through ``angelo_identity.feedback_url(kind, **details)``.
``url_prefill_runtime.feedback_details`` fills in only ``version`` (Angelo and
its Blender base), ``build`` (commit date and short hash, never the branch),
``os`` (system, version, architecture) and, for a bug, ``gpu``; the crash card
adds its report ID on the older ``urls.report_bug`` page. The details travel in
the link's fragment (``#kind=bug&version=…``), which a browser never sends to
the web server: the form shows every one, editable, and nothing leaves the
computer until the person sends it. Never a scene, prompt, file name, path, or
user or computer name. The website posts the form to the console
(``POST /api/v1/feedback``), which files it for the team; the form, its fields
and its privacy are the website's and console's contracts.
The startup reporter (``url_prefill_startup.py``) and the crash card keep
opening ``urls.report_bug`` with ``os``, ``gpu`` and ``version`` query values
(the forms ``version`` takes are under "Known limits"); that page shows the same
form with them filled in.
``urls.source`` is the GPL source page that ``release/text/source_offer.txt``
names in both installers (``releasing.rst``, "Source code"); it must list each
release's source archive before that release is offered for download.

The agent add-on appends its own entries below Blender's at runtime: Welcome
to Angelo (``intro.py``), then Check for Updates… and What's New
(``update_ui.py``, see ``updates_and_reports.rst``). Release Notes opens the
release notes page on the site; What's New shows this version's notes in the
app and links to the same page (``app_version.link("release_notes")``, which
reads this table).

The interface text the identity adds to Blender's own scripts (the Help menu,
the URL presets' tooltips, the splash and About) is Angelo's, not Blender's, so
it lives in Angelo's text domain: ``bl_operators/wm.py`` and
``bl_ui/space_topbar.py`` are in ``sources.SHARED_PYTHON_FILES``, the extractor
keeps what Blender's catalogues do not know, and
``test_native_translation.py`` fails when such a string is missing from the
template (``localization.rst``).

Attribution
===========

Nothing here removes or hides a license or attribution notice. ``COPYING``,
``release/license/`` and the SPDX headers are unchanged; About states
"Based on Blender"; ``copyright.txt`` (installed by default) keeps Blender's
original notice beside Angelo's; the readme and metainfo say Angelo is based on
Blender; the Blender manual, credits and license links remain.

Validation
==========

``tests/python/angelo_agent/test_native_app_identity.py`` (host suite) pins the
single source, renders every template through the real CMake loader, and fails
if a file that carries identity hard-codes a Blender value.
``test_native_user_folder_migration.py`` covers the migration. The compiled
checks (config folder, About, splash, Help menu, the unchanged stock Blender
settings) are in ``native_editor_build.rst``. ``test_blender_app_identity.py``
(GUI, ``run_native_suites.py --gui``) also checks the merged Help menu (the
identity's entries, then the agent add-on's Welcome to Angelo, Check for
Updates… and What's New), reads the real window's title from AppKit inside the
app on macOS (Blender exposes no title to Python, and a screen capture would
need a Screen Recording grant) and captures the window frame AppKit draws,
title bar included (``window-title.png``, "Untitled - Angelo 1.0"), and the
folders the window's own process resolved (``paths.png``).

The window chrome has its own pair. ``test_native_window_chrome.py`` (host
suite) derives the colour from the facet, finds it on the top bar of both
bundled themes and nowhere else, recomputes the contrasts in the table above
from the theme files, and pins the two rules. ``test_blender_window_chrome.py``
(GUI) measures the compiled app: the top bar's pixels, the status bar and an
editor header that must not change, the colour the menu titles are drawn in for
both themes, and on macOS (through ``macos_window.title_bar``) the colour and
text appearance AppKit holds for the title bar of the first window, of a second
main window, of an editor window, and after a theme sets a top bar colour of
its own. ``title-bar.png`` is the frame as AppKit draws it. Not covered by a
run: Windows and Linux, macOS full screen, and the seam between the title bar
and the top bar as a display shows it (the capture draws the frame, not the
GPU content beside it).

The installer artwork is pinned by ``test_native_branding.py`` (host suite):
the three files are the exporter's output at the sizes above (by content, or by
the Git LFS pointer where the file is not fetched), the recorded contrasts hold
the floors, the disk image script and the picture agree on the window, and the
artwork takes its light from the splash module rather than a copy of it.
``test_native_app_identity.py`` renders the script through the CMake loader.
Nothing here opens a disk image or an installer.

Checks by eye
-------------

* **Installer artwork.** Build one disk image with ``ANGELO_DMG_STYLED=ON`` in
  a GUI session and open it in the light and the dark appearance: the window is
  540 points wide and shows the picture to its bottom edge, both names are
  black and centred on their plaques, the two icons stand above them, and
  ``copyright.txt`` is out of sight. Run the MSI with its pages on Windows 10 or
  11: the title and description are on white, right of the panel; the banner's
  text ends before its cap; the finish page's check box shows no box of another
  grey.
* **Window chrome on Windows.** Run ``test_blender_window_chrome`` in the
  desktop stage and look at a main window on Windows 11 in both system modes:
  the caption is the top bar's teal, its title is white, and the minimise,
  maximise and close glyphs read on it (Windows draws them; nothing sets their
  colour). On Windows 10 the caption stays the system's.
* **Windows.** What no automated run covers is listed under "Windows
  validation"; check those by hand on Windows 10 or 11.

Known limits
============

* **The report page's ``version``.** Three senders fill it differently: Help >
  Report a Bug before 1.0.8 (``Angelo 1.0.0 (Blender 5.2.2 LTS), branch: …, hash: …``;
  from 1.0.8 the feedback form's ``version`` and ``build``), the in-app crash dialog (``1.0.0 (<build hash>)``, ``crash_flow.py``) and the
  Windows crash dialog (Blender's ``5.2.2 LTS, Commit date: …, hash: …``,
  built in ``creator_signals.cc`` from ``BKE_blender_version_string``). The
  page has to accept all three, unless the Windows dialog is changed to send
  the product version (a Windows-only C++ change).
* **Two "What's New".** The splash and About keep Blender's What's New entry,
  which opens the release notes page (``RELEASE_NOTES``); the Help menu's What's
  New, from the agent add-on, shows this version's notes in the app. The two
  share a label but open different things.
* **Signing.** Development builds are ad-hoc signed, so the macOS Keychain
  identifies them by the executable's hash. A team sign-in or a saved API key
  stored by one build cannot be read by the next build whose executable
  differs (any C++ change), and the team sign-in has no "approve" route: sign
  in again with the new build (``ai_providers.rst``, "Development builds").
  Items stored by a build signed with an Apple-issued identity (Apple
  Development or Developer ID) carry that team's partition, so later builds
  signed by the same team should read them without a new sign-in (Apple's
  partition rule; not yet exercised by a run). Developer ID signing, the
  hardened runtime and notarization are in ``releasing.rst``.
* **Migration.** ``migrate_user_folder.py`` is a command the person runs; the
  app does not offer it.
* **Linux.** Only macOS and Windows rename the executable; on Linux it is still
  ``blender``, so ``crash_log.ANGELO_IMAGE`` does not recognise a Linux crash as
  Angelo's.
