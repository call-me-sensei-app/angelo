.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Angelo AI provider connections
******************************

Connection management is separate from the image and 3D generation UI. No
provider is selected globally or used as a billing fallback.

Groups and credential boundaries
================================

The page is drawn on Angelo's canvas (``providers_page_*.py``), not with stock Blender widgets: one centred
column (at most 720 px) of a hero with **Add connection**, an Attention list (organization locks as chips,
pre-rename folders, saved-key notices), the Angelo team bar or card, Get started (first run), Coding agents,
Media generation, Agent permissions (switches), Background jobs (switches: keep the computer awake, notify
when a long job ends; ``long_jobs.rst``), AI Enhance and External AI apps (MCP)
(``providers_page_external``; ``external_mcp.rst``). ``providers_page_model`` reads
the same owners as the stock fallback and maps each connection's status to a chip (``readiness``: Available in chat, Key
verified, Checking…, Sign-in expired, Key rejected, Needs credits, Not checked yet, Not connected);
``providers_page_layout`` lays it out (host-tested); ``providers_page_host`` draws it in the Preferences
region, leaves scrolling to Blender's View2D through an invisible spacer, and runs every control through the
same operators as the stock fallback. Its Connect rows are the chat's (see "Suggested, never set up" below) and connect
through ``angelo.quick_connect``; a connection whose provider sign-in is still open in the browser reads
Checking…, not Not connected. Without a window (background runs, fake layouts) ``ui.draw_ai_providers`` keeps
drawing the stock fallback, which lists only a sign-in already found, with the prefilled form.

Add, Edit, Replace key and the chat's "Use an API key" open the connection sheet (``providers_sheet``), a
canvas card over the page (or over the 3D view from the chat, never Preferences) with the kit's segmented
control, provider dropdown, masked key field (Paste, Show), Remember toggle and Advanced (model ID). For a
subscription, *Use existing sign-in on this computer* starts ticked only when that provider's sign-in was found
here (``native_suggestions.reuse_by_default``: status "Connected to …"); otherwise it starts unticked and the
sheet says Connect opens the provider's sign-in in the browser (the welcome card's words). A found sign-in's own
form, and a click on the box, decide instead, so the box never claims a sign-in that does not exist. It saves
through ``angelo.new_connection`` (``EXEC_DEFAULT``), then follows the connection's own status: checking,
works, or the reason with a fix. The key exists only in the sheet's field state and the operator call: it is
wiped once a save commits (including when credential setup fails after a new record is saved) and on cancel,
close, or file load, while staying in the field if validation, a policy refusal, a pre-save operator error, or
a grant refusal declines the save so the person can fix the input or retry with Tab then Return. A row's ⋯ opens an anchored menu (``providers_menu``) with the stock menu's
items; Remove confirms in place before ``angelo.connection_remove`` runs.
Known limit: with two Preferences windows open, a hint or scroll in one can apply to the other; use one Preferences window while adding a key.


Coding Agents contains ChatGPT/Codex and Claude subscriptions, their separate API
connections, Grok/MiniMax/Kimi/DeepSeek/Qwen API connections, and flat-rate coding-plan
connections (MiniMax M Plan and Kimi Code). OpenCode uses the local CLI profile. The model picker merges ready
coding accounts into searchable provider groups. It has ONE Default row scoped
to the current chat's account, not two recommended options. Selecting a model
keeps the shared conversation, its references and checkpoints. Each connection
retains its own native context. A pending choice applies only to the next turn.

Media generation contains five independent API-key services. OpenAI image billing
does not inherit a ChatGPT subscription or an OpenAI coding credential. GenAI
accounts are excluded from model discovery, chat selection and subagent
resolution, including when a catalog is accidentally seeded for that account.

Metadata schema v3 adds a non-secret native profile reference (v2 added group);
older four-mode connections migrate to Coding
Agents without replacing UUIDs or native sign-ins. No keys are serialized into
metadata, preferences, blends, logs, transcripts or receipts. BYOK keys are
remembered by default in the operating system's own store: the macOS login
Keychain, Windows Credential Manager or the Linux Secret Service keyring (see
`Saved API keys (OS key stores)`_). When that store can't be used, or the
person turns Remember off, they stay in memory and are labeled as needing
re-entry after a restart; there is no file fallback. The OpenAI coding API
mode uses its isolated native CLI OS keyring. Replacing a key
requires the account's turns/consultations to stop,
invalidates its catalogs/native contexts, and ignores late validation results.
Removing a connection erases its in-memory and saved key, not the provider's
account or native login.

Account metadata is app-wide and independent of preview/chat/checkpoint state.
On macOS it lives in ``~/Library/Application Support/Angelo/connections``; Windows
uses LocalAppData and Linux uses XDG_STATE_HOME. ``ANGELO_STATE_DIR`` never
changes that location. ``ANGELO_CONNECTIONS_DIR`` is an explicit test/account
override. New isolated native profiles also live under the persistent account
directory, not a random preview directory. Saved but disconnected accounts stay
listed; absence of a live status is not deletion.

A Claude API-key or team connection runs Claude Code as the subscription
connections do (no ``--bare``, so it keeps WebSearch and WebFetch;
``agent_chat.rst``, "Web and file tools") and is kept off the person's own
Claude sign-in three ways: its key is ``ANTHROPIC_API_KEY``, which Claude Code
always uses in ``-p`` mode; inherited ``ANTHROPIC_AUTH_TOKEN``,
``CLAUDE_CODE_OAUTH_TOKEN``, ``ANTHROPIC_PROFILE`` and the sign-in location and
host credentials an enclosing Claude Code session passes on
(``CLAUDE_SECURESTORAGE_CONFIG_DIR``, ``CLAUDE_CODE_HOST_CREDS_FILE`` and the
like) are dropped (``runtime_environment.CREDENTIALS``); and it runs in its own
``claude-profile/<connection UUID>`` folder as ``CLAUDE_CONFIG_DIR``, to which
Claude Code keys its Keychain entry and credentials file. A launch in any
other folder, or carrying any of those credential variables, is refused before
anything runs (``runtime_environment.require_angelo_profile``), so a chat with
no connection record, such as one on a key typed into the legacy per-mode key
operator, must add a connection first.

``scripts/angelo/recover_connections.py --from <old-state-directory>``
explicitly recovers old named-account metadata. It preserves UUIDs and the exact
native profile namespace; no credential file/keychain token is read or copied.
Saved API keys belong to their profile, so recovered API-key connections need
their keys entered again.
Legacy native profile folders remain in their original locations and must not
be deleted while referenced. New sign-ins use durable profile directories.
The JSON store uses a process lock, unique atomic temp files, stale-edit merging,
and reload-on-change so multiple preview instances cannot erase each other's
connections or resurrect a deliberately removed account. One malformed record
does not hide the records after it in the list.

Existing native sign-ins
========================

Existing sign-ins are discovered automatically but never set up
automatically: the person creates the connection. This covers Codex (ChatGPT)
and Claude Code, so a "ChatGPT" connection never appears in a profile nobody
set up.

* **Discovery stays.** At startup Angelo asks the official CLIs for the status
  of the computer's default sign-in (``codex login status``, ``claude auth
  status``), off the main thread and without inference. No credential is read
  or copied; only the whitelisted status text is kept.
* **Suggested, never set up.** AI Providers offers every subscription the
  chat's welcome card offers, with its words and in its order
  (``native_suggestions.connect_offers``): each one whose runtime is available
  (``first_run.runtime_available``), signed in or not, is a row (*Claude
  subscription*, *ChatGPT subscription*) under Get started, or at the top of
  Coding agents once one exists, with **Connect Claude** / **Connect ChatGPT**,
  the note *Uses the … sign-in already on this computer* or *Opens … sign-in in
  your browser*, and **Dismiss**, so a signed-out Claude Code beside a
  signed-in ChatGPT is offered too. Only the click connects (``angelo.quick_connect``,
  as in the chat): it reuses the found sign-in, or adds a connection with a
  private profile and runs the provider's own browser sign-in. Detection never
  creates a connection, binds a chat, selects a model or writes the account
  store. A found sign-in's row disappears once a connection reuses it; a
  signed-out one's once any connection of its mode exists (that row offers
  Sign in again).
* **Chats without a connection** never run on a detected sign-in. They show
  the Connect card below; sending refuses with guidance. Preferences never
  opens on its own, after a refused send or a sign-in failure. A legacy unbound
  chat adopts the store's active connection of its own mode.
* **Dismissal** is per mode and persists in ``connections.json`` under the
  existing ``ignored_native_modes`` key (same meaning, "don't offer this
  sign-in", so no store migration). Removing a connection never brings a
  dismissed suggestion back, and removing a connection that reused the sign-in
  dismisses it too. The sign-in can still be added with Add connection.
* **Isolated profiles.** A store listing every mode as ignored, as the live
  evaluation harness writes, offers and creates nothing. Native suites stub the
  status check, so the real CLIs and profiles are never consulted.
* **Connections created by earlier builds** cannot be told apart from ones a
  person added, so they and the chats bound to them are kept unchanged. Remove
  one in AI Providers if it is unwanted; that also stops it being suggested.
* **Codex API-key mode.** Angelo's older shared OpenAI API-key profile
  (``codex-profile/codex_api``) is still checked but is neither added nor
  suggested, because the form cannot reuse it; add an OpenAI API key connection.
* Suggestions do not affect billing, fallback, routing of chats bound to a
  connection, request fences or authentication ownership. Rules live in ``native_suggestions.py``
  (no ``bpy``) and ``ConnectionStore.suggests_native``/``dismiss_native``; the
  rows in ``providers_page_model.connect_rows`` (the stock fallback's in
  ``ui.draw_native_suggestions``) and ``angelo.dismiss_native_suggestion``.

Connect from the chat
=====================

An empty chat without a connection is the first-run setup (``first_run.py``,
``chat_welcome.py``, ``quick_connect.py``). It offers **Connect Claude** and
**Connect ChatGPT** for each official CLI found by the start-up status check,
**Use an API key** (the ordinary New connection form, opened as a dialog over
the chat) and a quiet link to Preferences. When no CLI is installed it says
which one to install. A click is the person's explicit choice, so discovery
still never sets anything up by itself.

The card draws one list, ``first_run.connect_options``, in which every row has
the same shape (label, note, action, value). Its ``team`` argument is the slot
for an organisation sign-in: ``team_chat.welcome_row`` passes a row such as
"No seat in <team> · Contact your admin" with its own action, handled
next to the others in ``chat_welcome.dispatch``. It is drawn first; for
enterprise users it is the default, and policy may hide the personal options.
A team row may add ``busy`` (a sign-in in progress: the card shows the row
running, with a spinner) and ``cancel`` (the action its Cancel button runs,
``welcome_team_cancel``).

Until a connection is ready the connect options are the only way to start a
conversation: the composer is drawn, because the chat bar is Angelo's main
navigation (1.0.5: its + menu reaches every registered feature before any
account, :menuselection:`+ --> Create --> Media Studio`, :menuselection:`+ --> Create --> Generation Flows` and
:menuselection:`+ --> Start from --> Base meshes` included), but its message
field waits, dimmed and without a caret, and nothing types into it: over the
chat a key that would edit the field is swallowed (``input_policy.edits_field``;
the chat is a Console space, whose own keymap would otherwise insert it), and
every other key passes through (Tab reaches the connect options and Return
chooses the focused one). When a connection
becomes ready the field takes keyboard focus, with the example prompts (``first_run.suggestions()``:
four that use the default scene, then two that teach Media Studio and Generation
Flows through the chat, ``GENERATION_EXAMPLES``; every one fills the message box
and Return sends it, never a click alone, since a generation spends the person's
own generation account). Under them sits one
tip, ``first_run.TIP``, drawn in the card's link style (``_draw_link``, shared
with *More options*) and opening ``first_run.TIP_URL``, the website's
*Spend less, get more* docs section, which explains it. The tip carries no
figure and no cache window, so it stays true on every provider; the docs
section says what each claim is measured against. Beside the chat, the 3D view
shows a showcase instead of Blender's empty default scene
(``connect_hero.py``): a render from its one media table (an image entry
bundled in the add-on; a video entry shows its poster still), its caption, a
line pointing to the chat and *Explore the empty scene*. A card or the welcome
drawn over it (the first-run setup card in a 1280 x 800 window) never cuts its
text: the caption, each prompt line and the link are drawn whole or not at all
(``connect_hero.clear``), and a link that isn't drawn takes no click.
Over the 3D view it stops the pointer and plain keys, so nothing changes
behind it; timers, window events, Blender's motionless hover refresh (a quit
waits for it), Ctrl/Cmd and F-key shortcuts pass through, and so do Tab,
Return, Space and Esc while the chat has keyboard focus. The chat treats it as
a canvas rather than a foreground tool (``input_policy.CANVAS_INPUTS``), so the
connect options stay usable beside it. It fades out when a connection is ready
and then releases its draw handler, input handler, timer and texture; while
shown it never animates or redraws on its own, and a drawing failure dismisses
it. The first-launch welcome screen covers the same 3D view and paints the
showcase beneath its scrim, so a first launch reads the setup card, the welcome
over the showcase, the showcase beside the connect card, then the scene once
connected. Under the setup card or the welcome, the caption is drawn whole or
not at all: only when its measured bounds lie inside the picture and clear of
the card's rectangle, in any window size, language or direction (the first-launch
and connect-hero window suites assert it). ``ANGELO_DISABLE_HERO=1`` turns
it off for automation (the native suite runner sets it;
``test_blender_connect_hero.py`` turns it back on).

Each release brings its own showcase art, as Blender's splash does. ``MEDIA``
holds one entry: the release it belongs to (major.minor), its credit (*Made
with Angelo*), its caption, and its file, of which the add-on ships only that
one (a few hundred KB at most, 16:9, at least 2560 pixels wide so the layout's
widest frame is sharp on a 2x display). The art is made in Angelo, ideally
showing the release's new features, and its credit and caption are translated.
``test_native_connect_hero`` fails when the entry's release is older than
Angelo's own version (``scripts/modules/angelo_identity.json``, read by
``app_version``; never ``bpy.app.version``). The source carries the last
release's version until the release commit, so the next release's entry can
land early; a release that kept the previous art fails
(``releasing.rst``, step 3). The 2.2 entry is the ramen stall from the *Sketch
to Set* showcase film, rendered in Angelo from that project with its own
lighting and grade as a 16:9 frame at 3200x1800 and encoded under the add-on's
budget by ``release/branding/angelo/hero_still.py``; the 2.2.0 pick stays open
for a feature showcase.

Connect does what the Preferences form does, through the same owners. It waits
for a still-running status check, reuses the mode's existing connection or adds
one (reusing the computer's sign-in only when it is already signed in, otherwise
a private profile), runs the provider's own browser sign-in (``claude auth login
--claudeai`` / ``codex login``) when needed, waits for the re-check, binds the
chat with ``ui.choose_model_connection`` and waits for its model catalog. The
chat lands ready with the runtime's default model chosen, and offers example
prompts that work on the default scene. Progress and failures stay on the
button, with Cancel and a retry. A failed or cancelled sign-in removes the
never-ready connection it created.

Usage limits and connection failures in a chat get a readable headline above
the provider's original text, with the reset time when the provider names one
(``resets 4:30pm``, ``try again at 4:12 PM`` or an epoch), plus **Switch
connection** (the in-chat model picker) and one-step Connect for any other
detected provider. The stored chat row and everything sent to a model are
unchanged. The composer hides the "Choose model" pill when nothing is
connected, and the microphone wherever voice cannot work: without a
connection, off macOS, on Claude connections, or without ffmpeg/ffplay.

Finding the official CLIs, and the versions Angelo is tested with
=================================================================

Codex connections run Angelo's agent runtime wherever the app has one: the
patched Codex build it bundles, or the one ``ANGELO_AGENT_RUNTIME`` names
(``gpt_launch.rst``, "Agent runtime and prompt caching"). Everything below
applies to Claude Code, and to Codex only in a build without the runtime or
with ``ANGELO_AGENT_RUNTIME=off``.

The runtime never loads the person's own ``~/.codex/config.toml``
(``--ignore-user-config``; doc/angelo/releasing.rst, "Agent runtime"): it
reuses their ChatGPT sign-in and what that sign-in reads there (where it is
kept, the keyring backend ``features.secret_auth_storage``, the organization's
sign-in rules), plus an analytics or feedback opt-out (``enabled = false``; an
opt-in is not carried). Its proxy settings (``features.respect_system_proxy``,
``features.system_proxy_fallback``) do not apply: Angelo's agents follow
``HTTPS_PROXY``/``NO_PROXY`` (``enterprise_policy.rst``). A gateway set there
(``openai_base_url``, ``chatgpt_base_url``) does not apply inside Angelo: route
through Angelo's custom-endpoint setting instead. With
``ANGELO_AGENT_RUNTIME=off`` a release build runs the person's own Codex with
its own settings, and the chat says so. Under the shared ChatGPT-plan sign-in,
Angelo's chats are stored as Codex sessions in ``~/.codex/sessions`` beside the
person's own (a known limit).

``cli_runtime.py`` (no ``bpy``). A Finder-launched macOS app inherits the
minimal ``/usr/bin:/bin:/usr/sbin:/sbin`` PATH, which misses Homebrew,
npm-global and Node-version-manager installs of ``claude`` and ``codex``. So
``providers.find_executable`` tries, in order, and stops at the first
executable file:

1. The connection's configured *Executable* (a mistyped path is named in the
   error, not silently skipped).
2. PATH, then the ChatGPT app's bundled ``codex``.
3. Well-known directories, a bounded list that spawns nothing: ``~/.local/bin``
   (Claude's native installer), ``~/.npm-global/bin``, ``~/.volta/bin``,
   ``~/.asdf/shims``, ``~/.local/share/mise/shims``, ``~/.nodenv/shims``,
   ``~/.bun/bin``, ``~/.yarn/bin``, pnpm and Cargo homes, the prefixes named by
   ``NPM_CONFIG_PREFIX``, ``HOMEBREW_PREFIX``, ``VOLTA_HOME``, ``ASDF_DATA_DIR``, ``PNPM_HOME``,
   ``BUN_INSTALL`` and ``N_PREFIX``, ``/opt/homebrew/bin``, ``/usr/local/bin``,
   ``/opt/local/bin``, and the ``bin`` of the newest six nvm and fnm Node
   versions. For Linux, whose desktop launchers start apps with as short a PATH:
   Claude Code's per-user ``~/.claude/local``, Homebrew on Linux
   (``~/.linuxbrew/bin``, and ``HOMEBREW_PREFIX`` as its shellenv sets it), Snap's
   ``/snap/bin`` and Nix's profiles (``~/.nix-profile/bin``,
   ``/nix/var/nix/profiles/default/bin``, ``/run/current-system/sw/bin``). The
   not-found and too-old messages name Linux's installers there (Claude Code's
   ``install.sh`` or npm; Linux has no Homebrew casks).
4. Only when all of those miss: the PATH a login shell exports. It is probed
   once per process (the answer, even an empty one, is remembered), with ``-l``
   (the login profile, where Homebrew, Volta and asdf add their directories; not
   an interactive rc file), a minimal environment, no terminal, a sentinel-framed
   answer and a hard bound of 2 s or 16 KB, after which the shell's whole process
   group is killed. The output is only split into absolute, existing
   directories; it is never run. Windows has no such probe.

An npm package's ``#!/usr/bin/env node`` fails under that minimal PATH even once
the CLI is found, so a runtime found off PATH is launched (and signed in) with
its own directory and the known directories appended after the person's PATH
(``with_runtime_path``). A runtime found on PATH leaves the environment as it
was. When nothing is found the error says how to install the CLI (``npm install
-g @anthropic-ai/claude-code`` or ``@openai/codex``, or the Homebrew cask), to run
``which claude`` / ``which codex`` in Terminal and choose that file as the
connection's *Executable*, and which directories were searched.

The runtime found, or chosen, is recorded for this process as it is found
(``owned_paths.vouch_program``): the real file its name resolves to (Claude's
installer makes ``~/.local/bin/claude`` a link to ``versions/X``; Homebrew and
npm links too), which is what C checks before it starts a program once an agent
script has run (``may_run``), recorded to start only: never a file a writer may
write. By this record it starts only while it is that very file, unchanged
since it was recorded (identity, size and its times); a program inside an
installed folder, or in a folder on PATH, starts by those rules instead, which
need no record and check no facts. Once a script has run, a recorded program
that changed stays refused for the rest of the process: found again, or after
anything narrowed the vouches (``unvouch_path``, which never drops a program's
record), and the oldest-first trim never drops one either. An update to a
versioned install (the installer retargets ``~/.local/bin/claude`` to
``versions/Y``) is a new file, recorded when first found, so it starts. An
update installed in place under the same name is refused until Angelo restarts,
since a changed file is exactly what a script's rewrite would look like, but
only when the program's own folder is not on Angelo's PATH (npm's ``cli.js``
behind ``/usr/local/bin/claude``): a program in a folder on PATH starts by that
rule, which checks no facts (a replaced ``claude.exe`` in ``~\.local\bin``,
normally on PATH, starts). A link or file a script
made is never recorded through, and a link retargeted later resolves to a file
the record does not cover. PATH is read from the process environment, never
from a copy a script rewrote in place. A refused start says why, never that the
CLI is too old: one an agent script wrote or only named (C's change record,
checked first; it is kept across sessions and keyed by path, so neither a
restart nor a reinstall in place clears it) says so, and to check the file and
then choose its folder in Preferences > Forget Agent Changes in a Folder…; a
recorded program that changed on disk since (an
update, for example) says to restart Angelo to use it; any other says to choose
the program in the connection's settings or reinstall it. A sign-in check and the custom
endpoint check report the same refusal, and a refused runtime leaves the
endpoint's model catalog as it was (``test_native_program_vouch``,
``test_blender_runtime_symlink``).

**Windows** (``cli_windows.py``, ``child_process.py``). Discovery tries the
configured file, PATH, the ChatGPT app's bundled ``codex``
(``%LOCALAPPDATA%\Programs\ChatGPT`` and ``Program Files\ChatGPT``, under
``resources\codex-cli``; not yet checked against an installed ChatGPT for
Windows), the well-known folders (npm's ``%APPDATA%\npm`` or
``NPM_CONFIG_PREFIX`` itself, ``%LOCALAPPDATA%\Microsoft\WindowsApps`` and
``WinGet\Links``, Volta, pnpm, Bun, Scoop and Chocolatey shims,
``Program Files\nodejs``, the newest six fnm and nvm-windows Node versions, and
``~\.local\bin`` for Claude's native installer), then the PATH Windows saved for
the user and the machine in the registry (it holds folders installed after
Angelo started). Nothing is spawned. The error names ``npm install -g`` and
``where.exe claude`` / ``where.exe codex`` in PowerShell.

* *Only folders nobody else can change.* A folder (and the program in it) that
  Angelo finds by itself, the ChatGPT app's ``codex`` included, is used only
  when its owner is the person, SYSTEM, Administrators or TrustedInstaller (or,
  for an AppData redirected to a domain share, the person's domain's Domain or
  Enterprise Admins; not validated on a domain-joined machine) and
  no other account may write, delete or re-permission it, inherited grants
  included (``windows_private.program_place_trusted``). A program's own folder
  must not let another account even add a file or folder to it: what is planted
  beside a program runs as it does (the ``node.exe`` an npm shim prefers, a DLL
  the program loads), and
  ProgramData's default list lets every user add to the folders below it (break-it
  delta review of 68aabaf8d8d, MUST-1). Every link or junction
  on the way must itself have such an owner (read without following it), the
  folders above must not let another account delete, re-permission or take
  over what they hold (adding is allowed there: a drive's root lets every user
  add folders), and Angelo runs the resolved path, never the link, so a
  link re-pointed afterwards changes nothing. No lookup searches Angelo's
  current folder: each folder is searched by itself, a relative PATH entry is
  skipped, and ``NoDefaultCurrentDirectoryInExePath`` is set at startup, so
  neither Python, ``CreateProcess`` nor a cmd.exe child looks there first. The
  provider CLIs inherit it, and so do their own children: a tool command that
  runs a batch file in its working folder by its bare name (``build``) must name
  it as ``.\\build``. The Executable chosen in Preferences is used only as a full
  path. Where Chocolatey is not installed any standard user
  can create ``%ProgramData%\chocolatey\bin`` and plant ``claude.exe`` or
  ``node.exe`` there (break-it review of 2.2.0's MCP on Windows, finding 2). The
  same folders added to a provider's PATH pass the same rule, and so do PATH and
  the PATH Windows saved in the registry (the person's chosen Executable is
  theirs and is not judged). This refuses CLIs in folders any account can
  change, such as nvm-windows' default ``C:\\nvm4w``, ``C:\\PythonXY\\Scripts``,
  ``C:\\tools`` or Scoop's global shims, which is correct; the person is told
  why, in their language (``cli_windows.SKIPPED``), on the connection's error and
  on the External AI apps card: *Claude Code was found in C:\\nvm4w\\nodejs,
  which any account on this computer can change, so Angelo won't run it. Install
  Claude Code for your user only, or ask an administrator to restrict that
  folder, then try again.* A Microsoft Store or MSIX execution alias is judged by
  itself and run as the alias.

* *npm shims never run.* npm, pnpm and Yarn install a CLI as a ``.cmd`` batch
  file, and CreateProcess runs a batch file through cmd.exe, which parses every
  argument again (quotes, ``%``, ``^``, ``&``: the "BatBadBut" class); Angelo's
  arguments carry JSON. ``launch_command`` reads the script the shim names and
  starts ``node.exe <script>`` (Node beside the shim, else on PATH, the known
  folders or the saved PATH) or the ``.exe`` it names, each judged where it lies
  by the rule above and run as judged: a refused ``node.exe`` beside the shim is
  never replaced by another (npm would run it), and the launch says why; pnpm's ``NODE_PATH`` is
  carried over with only the folders no other account could change (one that
  exists judged itself, one that doesn't by the nearest folder above it, so
  nobody can make it later); any other, such as a ``C:\\node_modules`` another
  account made, is left out, never refusing the launch, and Node never reads it
  (final-head review of d4bc8a7db11, SHOULD-1). An agent script's change to one
  still refuses. Yarn's nested shims are followed. Node itself would look for a package in every folder above the
  script up to the drive's root (``C:\\node_modules``, which any user may make),
  so Angelo starts it with its own preload (``assets/node_scope.cjs``,
  ``--require``, and in NODE_OPTIONS after the person's own options): a package
  then loads only from the package tree (the package's own folder when it keeps
  its dependencies nested, as ``npm install -g`` does, so other global tools in
  the same prefix are not the CLI's; the folder holding pnpm's ``.pnpm``
  store, which in pnpm's global folder sits beside its ``node_modules`` of
  links, so the store entries the dependencies link to are inside (final-head
  review of b62dfc4c7b7, SHOULD-1). That folder holds every package pnpm
  installed there, as pnpm itself lets each one load: its default hoisting
  (``.pnpm/node_modules``) serves a package's undeclared dependencies from the
  whole store, so a scope of only the entries its own links reach would refuse
  loads pnpm makes work (final-head review of ae43d0016b2, NIT-6); the folder above the outermost
  ``node_modules`` when its dependencies sit beside it, as in Yarn's global
  folder; else the folder of the nearest
  ``package.json``, as for a CLI cloned with git), judged as a folder with everything it passes on (vendor programs,
  nested ``node_modules``), and from the judged NODE_PATH folders, by
  ``require`` and by ``import``; anything else is "not found", as if it were not
  installed (break-it delta reviews of c3d6a15188e, SHOULD-R2-1, and
  87585dd9197). It holds in the CLI's worker threads, its forks and any Node it
  starts on a script inside the tree, whatever environment or ``execArgv`` the
  CLI gives them: while it acts, the preload adds its folders and itself to
  every child's environment (``child_process`` spawns, sync or not) and every
  worker's ``execArgv`` (final-head review of d4bc8a7db11, NIT-1), in the
  options slot Node's own signature reads, even when the CLI passes ``null``
  or ``undefined`` there (final-head review of b62dfc4c7b7, NIT-1). A Node
  program of the person's own (an MCP server the CLI starts) has its main
  script elsewhere, so its module resolution is left alone; its environment
  carries Angelo's preload, which does nothing there and also starts in an older
  Node: it names modules without the ``node:`` prefix and needs neither worker
  threads nor their environment data (NIT-2; final-head review of ae43d0016b2,
  NIT-5). ``null`` options are filled only where Node accepts them, so
  ``spawnSync`` still refuses them (NIT-7). Named on the command line without its
  folders, the preload refuses to run (exit 78). A Node older than 20.6 has no
  ``module.register``, so ``import`` could not be kept to the tree: Angelo
  refuses it and says to update Node.js; a Node that can't say its version
  (the check timed out or failed) is refused too, saying to try again, and
  asked again on the next start (NIT-3). A
  ``--require`` in the person's own NODE_OPTIONS runs before Angelo's preload
  and is theirs. Choosing npm's extensionless
  or ``.ps1`` script resolves through its ``.cmd``. Another batch file runs
  through Windows' own ``cmd.exe /d /v:off /s /c`` (never ComSpec) only when
  every argument is a plain token, and is otherwise refused with what to choose
  instead. C's start check (``owned_paths.runnable_argv``) runs on what the
  rewrite starts, on every launch route, Connect included: ``node.exe``, the
  shim's ``.exe``, or the shell and the batch file
  (``cli_windows.started_programs``), never only the name that was found. What
  such a batch file runs in turn is its own: Angelo does not read or judge it.
  A program an agent script wrote, in this session or an earlier one, never
  starts, even before this session's first script (C's change record).
* *No console window, whole-tree kill.* Every provider CLI, its version and
  sign-in probes, ``git`` (snapshot preferences), the PDF reader's child and the voice
  helpers start with ``CREATE_NO_WINDOW`` (their children share the hidden
  console). A provider CLI starts suspended, joins a Job Object, then resumes, so
  ``terminate()``/``kill()`` (a closed connection, a cancelled sign-in, a probe
  timeout) end every descendant, such as the ``codex.exe`` that npm's
  ``node codex.js`` starts. A normal exit kills nothing: a browser a CLI opened
  for sign-in stays open. If Windows refuses the job, ``taskkill /T`` ends the
  tree.
* *A cancelled sign-in never closes the browser.* A browser the CLI starts
  through ShellExecute (as ``claude auth login`` and ``codex login`` do, when no
  browser was running) joins the CLI's job, so ending the job would close it with
  the person's other tabs. Sign-in and status commands therefore start with
  ``keep_gui_programs``: cancelling or timing out ends the job's console programs
  only (the CLI, ``node``, ``codex.exe`` and its login server, ``cmd``,
  ``powershell``), read from each program's PE header, and leaves windowed ones
  running; a program whose header cannot be read counts as console. The
  alternatives were narrower but do not work: ``JOB_OBJECT_LIMIT_BREAKAWAY_OK``
  lets out only children started with ``CREATE_BREAKAWAY_FROM_JOB``, which
  ShellExecute never asks for; silent breakaway would also let out npm's
  ``codex.exe``; ending only the CLI would leave that ``codex.exe`` (and its local
  login server) running. The cost: a windowed helper a sign-in CLI might start
  itself would also be left running (none of the official CLIs starts one).
  Every other launch still ends its whole job. Without a job, a sign-in ends only
  the CLI itself.
* *UTF-8.* Text pipes to and from every child are UTF-8 (undecodable bytes
  replaced), never the ANSI code page.
* *Git Bash.* Claude Code on Windows runs its commands through Git Bash. Angelo
  finds it as Claude Code does (``CLAUDE_CODE_GIT_BASH_PATH``, the person's own
  choice, then beside the ``git`` on PATH) and in Git's standard folders, but
  finds ``git`` as it finds a CLI and judges each ``bash.exe`` by the rule above,
  as it does the ``git`` its snapshots run (``cli_windows.find_git``, started
  only as C allows); when only Angelo's search found it, the
  child environment names it in ``CLAUDE_CODE_GIT_BASH_PATH``. When it is
  missing, connecting Claude says to install Git for Windows
  (``winget install Git.Git``) or set ``CLAUDE_CODE_GIT_BASH_PATH``.

*Verified on Windows* (Windows Server 2022; see "Windows validation" in
``agent_execution.rst``). The official CLIs were
installed for a signed-in user the documented ways (Claude Code 2.1.296 by its
native installer and by npm, Codex 0.162.1 by npm, Node.js 24 and Git for
Windows from the machine's installs) after the desktop session started, so the
app's PATH held neither npm's folder nor ``~\.local\bin``. Inside the app,
started through ``Angelo-launcher.exe`` as a desktop launch is,
``windows_agent_checks.py cli`` found both CLIs through the well-known folders
(and Claude's native ``claude.exe`` alone when npm's folder was hidden); npm's
``claude.cmd`` names a native ``claude.exe``, which Angelo starts directly;
``codex.cmd`` became ``node.exe codex.js``. ``claude --version`` and ``claude
auth status`` answered (not signed in) for both installs; Codex's app-server
initialized, ``config/read`` returned Angelo's quoted ``-c`` values intact and
``account/read`` reported no account. Sixteen arguments with JSON, quotes,
``%``, ``!``, ``^``, ``&``, ``|``, ``<``, an empty one, trailing backslashes and
Unicode reached an npm shim's script unchanged, where the same call through
cmd.exe changed ten of them; a plain batch file ran with plain tokens and refused
JSON. A child had no console window (``GetConsoleWindow`` 0; Codex's
``conhost.exe`` showed none) while the app's own console is hidden;
``terminate()`` ended ``codex.exe`` and its ``conhost.exe`` and a sleeping
grandchild; a ``run()`` timeout ended the tree; a normal exit left a grandchild
and a default browser the child opened (Microsoft Edge, through ShellExecute)
running. A cancelled sign-in stand-in (a console helper of its own, then the
default browser) ended its helper and left the fresh browser running; ended
without ``keep_gui_programs``, the same child closed that browser too, which is
why sign-in launches keep windowed programs (a browser already running only
receives the page). Text both ways was UTF-8 (the machine's ANSI code page is 65001, so the
legacy code page this default protects against was not exercised there). The
Git Bash message appeared when Git was hidden from the search; ``claude
--version`` itself runs without Git Bash. Not covered: signing in (``claude auth
login``, ``codex login``) and any turn, Windows 10 and 11 as such, a legacy ANSI
code page, the ChatGPT app's bundled ``codex``, Volta, Scoop, WinGet, pnpm and
nvm-windows installs, and an MSIX-packaged app's environment.

Tested versions (``cli_runtime.RUNTIMES``):

.. list-table::
   :header-rows: 1

   * - Runtime
     - Floor (refused below)
     - Ceiling (gated on; newer runs as usual)
     - What Angelo relies on
   * - Claude Code
     - 2.1.354 (first release exposing Opus 5.6 and Sonnet 5.6; `Claude Code's range`_)
     - 2.1.358 (launch-checked; direct-tools & plan routes verified)
     - ``stream-json`` ``initialize.jsonSchema``, ``systemPrompt``, and Opus 5.6 / Sonnet 5.6 model catalog
   * - Codex
     - 0.160.0
     - 0.180.0 (bundled fork runtime and personal CLI)
     - ``app-server`` ``experimentalApi`` (dynamic tools, code mode) and the
       undocumented ``-c`` keys (feature switches, the developer-message
       switches)
   * - Antigravity CLI (``agy``)
     - 1.5.16
     - 1.6.4
     - ``agy acp`` with session config options and file token storage isolation
   * - OpenCode (``opencode``)
     - 1.19.6
     - 2.6.7 (``@opencode/cli``; ``acp --pure`` kept for legacy 1.x)
     - ``acp`` (``--pure`` on 1.x), HTTP MCP and session config options
   * - Kimi Code (``kimi``)
     - 1.0.0
     - 2.11.0
     - ``kimi acp``, ``KIMI_CODE_TOOLS_DISABLED``, HTTP MCP and session config options
   * - Qwen Code (``qwen``)
     - 0.31.0
     - 0.31.1
     - ``qwen --acp --exclude-tools``, HTTP MCP and session config options
   * - MiniMax Code (``mcode``)
     - 0.9.1
     - 0.9.2
     - ``mcode acp --no-ptc``, HTTP MCP and session config options
   * - DeepSeek Harness (``dsh``)
     - 0.3.0
     - 0.3.0 (verified on ``0.3.0-rc.5``)
     - ``dsh --profile acp --patch``, HTTP MCP and session config options

* **Below the floor** nothing is launched past the check: Claude's version probe
  (``claude --version``, every launch) refuses before the process starts;
  Codex's version is read from the ``userAgent`` of its ``initialize`` response
  (the running server, no extra process; its first ``/X.Y.Z`` is the version,
  whatever the client name holds, and a pre-release such as ``-alpha.2`` counts
  as its release) and refused before the first experimental request. A version that cannot be read is refused too, because an
  older runtime may silently ignore the schema or the safety switches Angelo
  sets. The message (``cli_runtime.too_old_message``, the same for both)
  names the version found and how to update: for Claude Code ``claude update``,
  ``npm install -g @anthropic-ai/claude-code`` or ``brew upgrade --cask
  claude-code``.
* **Above the ceiling** the runtime runs exactly as one inside the range.
  Angelo follows the latest releases, and Claude Code and Codex update
  themselves, so most people run a release newer than any ceiling: a newer one
  is never refused, warned about in the chat or asked to downgrade. It is only
  recorded, in one quiet log line on the console per process and version
  (``cli_runtime.note_newer``: ``Angelo: Claude Code 2.1.302 is newer than the
  version Angelo's gates ran on (2.1.301); running it as usual``).
* The ceiling records what the gates ran on, nothing more: bump it in
  ``cli_runtime.RUNTIMES`` after the protocol checks and the live evaluation
  gates have passed on a release, and record the version here. The ceilings
  are the newest versions the documented measurements and live runs used
  (``performance.rst``, ``gpt_launch.rst``).
* Tests: ``test_native_cli_runtime.py``. Test fixtures take their versions from
  ``RUNTIMES`` (``claude_protocol_fixtures.SUPPORTED``, ``TOO_OLD``, ``NEWER``),
  so moving the range changes no fixture.

Claude Code's range
-------------------

Angelo runs on the newest Claude Code, so its range is moved at every Angelo
release, never chosen once (the release step is in ``releasing.rst``):

* **Ceiling:** the newest release the release's live gates ran on.
* **Floor:** the newest release that passed the launch check and that every
  official install channel already delivers, which today is Claude Code's
  ``stable`` channel (the default Homebrew cask, ``claude-code``, follows it).
  A floor above it would refuse people whose Claude Code updates itself on that
  channel, and whom the refusal's ``brew upgrade`` could not help.
* **Launch check:** ``runtime_launch_check.py OUT --claude <path>`` (unbilled:
  a local mock, a dummy key, every other host behind a dead proxy). Launched as
  a chat launches it, the release must answer ``initialize``, send nothing
  before the message, send Angelo's plan schema and instructions in the first
  request and end the turn with the plan, and its first message must be no
  slower than on the floor it replaces.

Releases at or above the floor include Claude Code's fixes for first-turn waits
Angelo's launch can hit (Claude Code's changelog): 2.1.274
stopped ``--strict-mcp-config`` with an empty ``--mcp-config``, Angelo's exact
flags, from holding the first non-interactive turn for up to ``MCP_TIMEOUT`` on
incidental MCP servers, and a ``stream-json`` session's first turn from waiting
up to 2 s for deferred ones; 2.1.277 stopped the first turn of a ``-p`` session
waiting on the per-directory CLAUDE.md lookup. 2.1.300 also gzips large
requests to api.anthropic.com when telemetry is off; relying on that needs a
floor of 2.1.300, which waits for the stable channel.

On the local mock the releases are equally fast: it has none of those waits (no
MCP server, an empty folder), so the floor is chosen for those fixes on real
installs and to follow the releases, not for a gain measured on the mock. A new chat's first
message on an API-key connection, launched at Send (``runtime_launch_check.py
--below-floor --trials 7``, releases alternating, load average 2.8–3.0;
medians, milliseconds; every release sent one request per turn and none before
the message):

.. list-table::
   :header-rows: 1

   * - Claude Code
     - Send to first request
     - Send to turn end
     - Launch on the request's path
   * - 2.1.258 (below the floor)
     - 271
     - 287
     - 171
   * - 2.1.292 (the floor)
     - 271
     - 293
     - 168
   * - 2.1.301 (the ceiling)
     - 279
     - 302
     - 173
   * - 2.1.302 (npm ``latest``)
     - 277
     - 298
     - 172

Saved API keys (OS key stores)
==============================

BYOK keys persist in the operating system's secure store so they survive
restarts and rebuilds without being re-entered. macOS, Windows and Linux have
the same Remember behavior through their own stores, with the same item
identity, worker and deadlines; no platform has a plaintext or file fallback.
It applies to the Claude API key, the
Grok/MiniMax/Kimi coding connections and every media generation key. The OpenAI
coding API mode keeps its key in Codex's own OS keyring, and subscription
sign-ins stay inside the official CLIs; neither is read or copied.

========  =====================================================  ==============================
Platform  Store and backend                                      Form option
========  =====================================================  ==============================
macOS     login Keychain, ``keychain_macos.py``                  Remember in Keychain
Windows   Credential Manager, ``credential_manager_windows.py``  Remember in Credential Manager
Linux     Secret Service keyring, ``secret_service_linux.py``    Remember in your keyring
========  =====================================================  ==============================

* **Owners.** ``key_store.py`` documents the backend contract (read, write with
  read-back, delete, optional ``erase`` and ``probe``), the shared error kinds,
  the per-platform names used in every label, the policy and the selection
  (``open_store``). Each backend is the only caller of its OS API, through
  ctypes: Security (SecItemAdd/Update/CopyMatching/Delete, generic-password
  class), advapi32 (CredWriteW/CredReadW/CredDeleteW/CredFree) and libsecret
  (``libsecret-1.so.0``, loaded only when the store is opened); no Python
  package is needed. ``saved_keys.py`` serializes every call on one worker thread with
  deadlines, holding ``key_store.STORE_CALLS`` (shared with the team sign-in's
  refresh-token and grant-key items; see `Team account and team connections`_);
  ``saved_keys_ui.py`` applies results on the main thread.
  ``ui.py`` keeps owning in-memory keys, checks and controllers. No command
  line (``security``, ``cmdkey`` or ``secret-tool`` would expose the key as an
  argument), file or environment variable is used; the only environment
  injection remains the provider child process
  (``providers.child_environment``), which also drops inherited credential,
  endpoint, model, caching and session variables (``runtime_environment.py``;
  ``model_routing.rst``, "Native child environment").
* **Key destination binding** (``credential_binding.py``). A key is bound when
  it is entered to its normalized destination (scheme, host, port, path) and
  auth method: a built-in provider's fixed API route, a personal model server's
  root, or an organization endpoint's full route (origin, per-format URL and
  auth header, credential kind, routing headers). Changing the provider, method,
  group, address or preset in any form clears the typed key and any models
  found for the old address. Find models, Add, Test connection, Save and every
  restore re-check the binding and refuse a key
  whose recognizable prefix belongs to another issuer (``sk-ant-`` on OpenAI,
  ``AIza`` on a model server, ...) before any request. Saved values keep the
  route with the key (``{"route", "key"}``). A 2.2 form kept a typed key
  across any provider change, so a bare key saved before 2.3 is taken only with
  positive evidence: a recognized prefix of its mode's own provider, on a mode
  with one official destination and a record with no address of its own
  (``credential_binding.legacy_route`` / ``restore_saved``). It is kept again
  with its route, its linked connections get their copy as on any restore, and
  the upgrade sends nothing. Once that rewrite is saved, the key and its
  current links are checked in the same launch, as any restored key is, without
  applying the key again or retiring a runtime; one already checked with this
  key while the rewrite was pending keeps its result. A rewrite that fails or
  times out keeps the key for this session, unchecked until Check connection;
  the next launch upgrades it again if the bare value is still there (a write
  that finished late leaves the routed value instead). Any other value (an opaque key, a mode with no
  such prefix or with more than one host such as fal, a record with an address,
  an origin-only endpoint record, an unreadable value) is refused as ``re-enter
  the key`` and is never sent, not even to check it. An endpoint key saved by
  2.2 kept its full route in the older shape and still loads along exactly that
  route. Pinned by ``test_native_key_destination_binding.py``, whose table
  lists every form and restore path, and ``test_native_legacy_key_upgrade.py``.
* **Known limits of the binding** (security backlog). The OpenAI coding API key
  lives in Codex's own keyring and is not re-validated by Angelo, so a key a
  pre-2.3 form saved there for the wrong provider stays until it is entered
  again. A turn that captured an organization endpoint's key before an admin
  moved the endpoint launches with that key (the launch re-checks only the
  issuer). Managed Claude Code ``env`` settings and Codex system configuration
  can change a built-in runtime's base URL after the key is bound. The upgrade
  reads the record as the connection store parses it, so an address field
  written into the connections file by hand is not seen. Two windows migrating
  the same bare key while one of them replaces it may write the older key back.
  The MiniMax M Plan check assumes the entitlement rows describe the plan the
  key belongs to. A key program's token that passes issuer validation is
  applied to the endpoint's current route when it arrives, so a token issued
  just before an admin moved the endpoint can reach the new route until the
  next renewal. Another window
  forgetting the key while this one migrates it can have the item written
  again. A key a 2.3 trial build already re-saved with a route is not re-judged
  for issuer evidence.
* **Item identity.** Service ``Angelo API key`` (product-level);
  account ``<connection UUID>@<profile>``, where the profile is the first 16 hex
  digits of SHA-256 of the resolved connections directory. A profile chosen
  with ``ANGELO_CONNECTIONS_DIR`` never reads another profile's keys, even when
  recovered metadata kept the same UUID. Label ``Angelo API key · <service>``.
  On Windows the item is a generic credential with target
  ``Angelo API key:<account>``, user name ``<account>``, the label in its
  comment, local-machine persistence (this user on this computer; it never
  roams) and the key as UTF-8 bytes. On Linux it is an item of schema
  ``org.angelo.ApiKey`` with string attributes ``service`` and ``account``, in
  the collection behind the ``default`` alias (normally the login keyring).
  Moving or migrating the connections folder (as the pre-rename data-folder
  migration does) starts a new, empty namespace: re-enter the keys there, and
  delete the old items in the store's manager if wanted. That migration
  predates saved keys, so it orphans none. The agent state folder's
  migration (``native_editor_build.rst``) does not change the connections
  folder, so it leaves saved keys where they are.
* **Form.** Adding or replacing an API key shows the platform's Remember
  option, on by default. Off keeps the key in memory only and
  deletes any key previously saved for that connection, so an older key cannot
  return after a restart. Editing without a new key applies the choice to the
  current key. Replacing a key updates the item in place; every save is read
  back before it is reported as saved. Removing a connection deletes its item.
  The AI Providers list states where each key lives (saved, memory only,
  saving, or why saving failed; a failed save keeps the key for the session).
* **Startup.** Each API-key connection's item is read off the main thread and
  then applied exactly like a typed key: ``replace_connection_key``
  validation, catalog/native-context invalidation of chats bound to it, and the
  same non-billable connection check. Loading never selects a connection for a
  chat, changes billing or falls back to another account; a key typed while a
  load is pending wins.
* **Prompts and threading.** Startup loads, saves and deletions never show a
  prompt on any platform. The connection menu's **Load Saved Key from …** is
  the only call allowed to show one. Automatic calls have a 10-second deadline
  and the explicit load 120 seconds; on expiry the status fails closed
  (``<Store> didn't respond · re-enter the key``) and a late result is ignored.
  Blender's main thread only enqueues and pumps; ctypes releases the GIL, so an
  open prompt cannot freeze the UI. A deletion still runs after its deadline.

  - *macOS.* The file-based login keychain ignores ``kSecUseAuthenticationUI``
    (it applies only to the data protection keychain), so the process-wide
    ``SecKeychainSetUserInteractionAllowed`` is turned off for each automatic
    call and restored afterwards. A refused explicit load reads
    ``Keychain access denied · re-enter the key``.
  - *Windows.* Generic credentials never prompt, so the explicit load is only
    a retry and there is no approval state.
  - *Linux.* libsecret's convenience calls (``secret_password_store_sync`` and
    ``secret_password_lookup_sync``) unlock a locked keyring by showing its
    unlock prompt and cannot be told not to, so they are not used. Automatic
    reads search without ``SECRET_SEARCH_UNLOCK``; a locked keyring is reported
    as ``Keyring locked · choose Load Saved Key to unlock it, or re-enter the
    key``, and saves and deletions refuse a locked keyring instead of
    unlocking it. Load Saved Key searches with ``SECRET_SEARCH_UNLOCK``, which
    may show the desktop's unlock prompt; a dismissed prompt reads
    ``Keyring access denied · re-enter the key``. A provider that asks on its
    own (for example to confirm access) is bounded by the same deadlines.
* **Availability.** ``open_store`` runs on the main thread and only loads the
  OS library and checks local state; the store's own check (``probe``) runs
  first on the worker. When the store can't be used at all, keys stay in
  memory for the session and the form and list say why, exactly as on a
  platform without a store. Linux needs a session bus address
  (``DBUS_SESSION_BUS_ADDRESS`` or ``$XDG_RUNTIME_DIR/bus``; an X11
  ``dbus-launch`` is never started), ``libsecret-1.so.0`` with every function
  used, a running Secret Service and a ``default`` collection; SSH sessions,
  containers, headless machines and desktops without a Secret Service
  provider therefore stay memory-only. In a KDE Plasma session the reason
  names KDE Wallet's setting; inside a Flatpak without access to the keyring
  service it gives the ``flatpak override`` command (see `Linux keyrings,
  KDE, Flatpak and Snap`_). Windows needs a credential vault in the
  sign-in session (``ERROR_NO_SUCH_LOGON_SESSION`` otherwise, for example in an
  SSH session signed in with a key). A locked keyring is not unavailable: it
  is the approval state above. Other platforms are memory-only.
* **Another build's item** (macOS; measured on macOS 26.3 with prompts
  disallowed; this is what an ad-hoc development app sees after a rebuild, or
  any app whose code identity changed). Reading fails at once with
  errSecAuthFailed and deleting with errSecInvalidOwnerEdit; a locked keychain
  fails with errSecInteractionNotAllowed. All mean *approval needed*, shown as
  ``Keychain approval needed · choose Load Saved Key, or re-enter the key``.
  Overwriting the secret succeeds, but afterwards no build can read it without
  approval, so such a save is labeled ``Key saved in Keychain · this build
  needs approval to read it (Load Saved Key)`` and Load Saved Key is offered.
  When a removal cannot delete the item, the secret is overwritten with
  nothing (evidenced by its OSStatus; reading it back would need a prompt), an
  empty item reads as absent, and AI Providers names the empty item to delete
  in Keychain Access. Windows and Linux items have no per-build owner, so this
  does not arise there.
* **Development builds** (macOS). The development app is ad-hoc (linker)
  signed, so its designated requirement and Keychain partition are its
  per-build cdhash: after every rebuild, saved keys need approval until Load
  Saved Key is approved (macOS asks for the login password; **Always Allow**
  lasts until the next rebuild). To avoid this, set ``ANGELO_DEV_SIGN_ID`` to
  an **Apple Development** identity (free with an Apple Account: Xcode >
  Settings > Accounts > Manage Certificates); ``build_native.sh`` then
  re-signs the executable through ``dev_codesign.sh``, and one Always Allow
  should last across rebuilds. Apple's ``securityd``
  (``ClientIdentification::partitionIdForProcess``) gives Apple-issued
  development and Developer ID signatures a ``teamid:`` partition; any other
  signature, including a self-signed certificate, gets ``cdhash:``, so a
  self-signed identity does not stop the per-rebuild approval. Items are never
  created with an any-application access list. The approval prompt and the
  developer-signed path were not exercised by an automated run.
* **Unattended runs.** ``ANGELO_DISABLE_KEYCHAIN=1`` (or a deprecated
  spelling; the ``ANGELO_`` name wins, through ``product_env``) turns every
  backend off for a session (memory-only, stated in the form); the name
  predates the Windows and Linux stores and is kept because suites, the
  evaluation harness and shells already set it. Background mode (``-b``) is
  always memory-only. ``run_native_suites.py`` sets the switch for every suite
  (LIVE included) and the live evaluation harness for every trial, besides
  isolating the connections profile. Even without the switch, automatic calls
  cannot hang on a prompt.
* **Who can read a saved key.** macOS limits an item to the app build that
  created it (or one the person approved). Windows Credential Manager and an
  unlocked Secret Service collection have no per-application access list: any
  program running as the same user (Windows) or in the same desktop session
  (Linux) can read the item. Both encrypt it at rest for that user. The Linux
  details per provider and sandbox are in the matrix below.
* **Size.** Credential Manager stores at most 2,560 bytes per item; a longer
  key is labeled ``Not saved in Credential Manager (key too long) · key kept in
  memory for this session``. Keychain and Secret Service items have no
  practical limit for an API key.
* **Limits.** Another running instance's newly saved or replaced key is picked
  up at the next launch or with Load Saved Key. Removing a connection while
  the store is turned off cannot delete its item. Keys copied into Python
  strings cannot be zeroized; they stay in process memory like any other
  Python string.
  The ctypes buffers that pass a key to Credential Manager or libsecret, and
  the blob Credential Manager returns, are zeroed after use.

Linux keyrings, KDE, Flatpak and Snap
-------------------------------------

Based on the sources listed in `Saved-key sources`_. The GNOME Keyring row
runs in the Linux QA on every release: ``test_blender_secret_service_live``
(Ubuntu 24.04 and Fedora 43, 2026-11-26: 25 of 25 checks on each); the other
rows have not run on a real Linux system yet; see `How to continue (saved
keys)`_.

**The bundled Codex's own key store on Linux.** A ``codex_api`` connection
launches Codex with ``cli_auth_credentials_store="keyring"``. The pinned fork
builds its ``keyring-store`` crate on Linux with ``keyring`` 3.6's
``linux-native-async-persistent`` backend: the freedesktop Secret Service over
``zbus`` (pure Rust, no ``libdbus``), with the kernel keyring only as a cache in
front of it, so the key lives in the person's login keyring and survives a
logout or reboot like Angelo's own saved keys. Read from the fork's
``codex-rs/keyring-store/Cargo.toml`` at the pin; **not yet run** on a real
desktop. Owner: Linux QA (lane D), with the keyring rows above, on the final
candidate.

.. list-table:: Saved API keys on Linux
   :header-rows: 1
   :widths: 24 22 54

   * - Environment
     - Result
     - Who can read a saved key, and notes
   * - GNOME Keyring (GNOME and other desktops running
       ``gnome-keyring-daemon``)
     - Saved in the login keyring
     - Any program in the desktop session while the login keyring is
       unlocked; encrypted at rest with the login password. Automatic reads
       never prompt; a locked keyring is the approval state.
   * - KWallet, KDE Frameworks 5.97 or later (checked: Debian 12 5.103,
       Kubuntu 24.04 5.115, Leap 15.6 5.115, EPEL 9 5.116, Debian 13 6.13,
       Leap 16 6.16, Fedora 43/44 6.30)
     - Saved in the default wallet through KWallet's Secret Service, which is
       on by default
     - Any program in the session while the wallet is open. KWallet stores
       item attributes (here the service name and ``<uuid>@<profile>``
       account, never the key) unencrypted in ``_attributes.json``; the key is
       encrypted with the wallet. Searching a closed wallet does not open it,
       so automatic reads never prompt. Requires KWallet on, its Secret
       Service interface on, and kwalletd (ksecretd from 6.14) running:
       KWallet installs no D-Bus activation file for
       ``org.freedesktop.secrets``. Frameworks 6.14 to 6.29 can report a wallet
       unlocked at login as locked (fixed in 6.30), which reads as the
       approval state; Load Saved Key should then complete the read
       (unverified).
   * - KWallet, KDE Frameworks 5.96 or earlier (checked: Kubuntu 22.04 5.92,
       Debian 11 5.78, Leap 15.4 5.90, EPEL 8 5.96)
     - Memory-only with the KDE reason, unless another provider runs
     - KWallet has no Secret Service there. Installing GNOME Keyring, or
       enabling KeePassXC's integration, makes that provider's row apply.
   * - KDE with KWallet or its Secret Service interface off, kwalletd not
       running, or no wallet yet
     - Memory-only with a KDE reason
     - ``KDE Wallet isn't providing the keyring service: turn on KDE Wallet
       and “Use KWallet for the Secret Service interface” in System Settings,
       then restart Angelo``, or ``KDE Wallet has no default wallet yet;
       create one in KDE Wallet Manager, then restart Angelo``.
   * - KeePassXC with Secret Service integration (off by default)
     - Saved in the database group exposed to Secret Service
     - Any program in the session while the database is unlocked, subject to
       KeePassXC's own confirmation. Its defaults **Confirm when passwords are
       retrieved by clients** and **Prompt to unlock database before
       searching** make KeePassXC show dialogs even for startup loads; Angelo
       cannot suppress a provider's own dialog and abandons the call after 10
       seconds (``Keyring didn't respond``). Turn both off for prompt-free
       startup, or answer the dialogs.
   * - Flatpak with ``--talk-name=org.freedesktop.secrets`` (manifest or
       ``flatpak override``)
     - As the host provider's row
     - The same keyring and rules as an unsandboxed Angelo. The app can then
       read any item in the unlocked keyring, as any host program can.
   * - Flatpak without that permission
     - Memory-only; the reason gives the ``flatpak override`` command
     - Decided from ``/.flatpak-info`` before libsecret is loaded.
   * - Snap, classic confinement (``release/freedesktop/snap`` template)
     - As the host provider's row
     - Classic snaps are not D-Bus confined.
   * - Snap, strict confinement (not used)
     - Would need the ``password-manager-service`` plug
     - See the Snap entry below.
   * - Headless, SSH without a forwarded session bus, containers, ``-b``
     - Memory-only
     - No session bus address (an X11 ``dbus-launch`` is never started), or
       background mode.

Design choices:

* **KDE uses the existing Secret Service backend; there is no native KWallet
  backend.** KWallet has served ``org.freedesktop.secrets`` since KDE
  Frameworks 5.97 (August 2022), on by default (``apiEnabled`` defaults to
  true in kwalletd and, from 6.14, in ksecretd). The newer releases of every
  distribution we checked ship 5.97 or later; Kubuntu 22.04, Debian 11, Leap
  15.4 and EPEL 8 ship older Frameworks, where GNOME Keyring or KeePassXC can
  be the provider instead. A KWallet D-Bus backend could not keep this
  section's contract: KWallet's own API documents that opening a wallet
  prompts ("The user will be prompted to allow your application to open the
  wallet, and may be prompted for a password"), and it would be a second,
  untested Linux backend.
* **KDE gets an actionable reason instead of the generic one.** A KDE session
  is ``XDG_CURRENT_DESKTOP`` containing ``KDE`` or ``KDE_FULL_SESSION=true``
  (both set by ``startplasma``). When no Secret Service answers there, the
  reason names the System Settings switches (Plasma 6: Security & Privacy >
  KDE Wallet; Plasma 5: Personalization > KDE Wallet; KDE Gear 22.08 and 22.12
  label the switch "Enable Secret Service DBus API"; without the settings
  module, ``[org.freedesktop.secrets] apiEnabled=true`` and ``[Wallet]
  Enabled=true`` in ``~/.config/kwalletrc``). Angelo does not start kwalletd
  itself: activating it would claim ``org.freedesktop.secrets`` for KWallet
  even when the person uses another provider (for example KeePassXC) that is
  not running yet.
* **Flatpak uses the existing path, which needs
  ``--talk-name=org.freedesktop.secrets``; the Secret portal is not used.**
  libsecret keeps keys in a per-app file through the Secret portal only for
  its simple ``secret_password_*`` calls, which unlock a locked keyring with a
  prompt when they fall back to the Secret Service; that is why this backend
  uses the SecretService/Collection/Item calls. The portal itself cannot keep
  the no-prompt contract either: its first use in a process asks the desktop's
  portal backend for the app's master secret, and GNOME's ``oo7-portal`` (first
  in GNOME's portal preference) unlocks a locked collection with a prompt, while
  KWallet's portal (Frameworks 6.2 and later) opens the wallet first. Of the
  three backends checked, only GNOME Keyring's answers without UI. Keeping
  the contract would mean contacting the portal only from Load Saved Key, once
  per launch, with saves failing until then. The finish-arg instead gives the
  same behavior and prompts as outside the sandbox; its cost is that Angelo
  can read any item in the unlocked keyring, which an unsandboxed Angelo can
  already do.
* **Sandbox detection reads ``/.flatpak-info``.** It is the file libsecret
  uses to detect Flatpak and holds the sandbox's effective permissions,
  overrides included. ``FLATPAK_ID`` alone is not trusted, since a host process
  can inherit it. A hidden bus name answers like a missing service, so the
  file's ``[Session Bus Policy]`` (``talk`` or ``own`` on the name or a prefix
  such as ``org.freedesktop.*``) or a ``session-bus`` socket is the only way
  to tell a sandbox refusal from a desktop without a provider. An unreadable
  file falls back to the D-Bus probe.
* **Snap: documentation only.** Angelo's snap template uses classic
  confinement, which has no D-Bus confinement, so the host behavior applies.
  A strictly confined snap would need the ``password-manager-service`` plug.
  snapd does not auto-connect it (``deny-auto-connection: true``); the person
  runs ``snap connect <snap>:password-manager-service``. It grants the whole
  Secret Service and KWallet D-Bus APIs; snapd's own description says this
  "does not allow for application isolation". libsecret's ``SNAP_NAME`` rule
  only changes its simple calls, which Angelo does not use.

Flatpak packaging. Angelo ships no Flatpak manifest. A manifest needs, for
saved keys, only::

    finish-args:
      - --talk-name=org.freedesktop.secrets

The Freedesktop runtime already contains libsecret (0.21.8.2 with libgcrypt
on freedesktop-sdk master), and Flatpak provides a filtered session bus by
default. Without the finish-arg, keys stay in memory and the form shows
``This Flatpak has no access to your keyring service; to allow it, run:
flatpak override --user --talk-name=org.freedesktop.secrets <app ID>``.

Manual checks on macOS
----------------------

``test_blender_keychain_live.py`` covers the Security framework with prompts
disallowed. By hand, with a throwaway test key and an isolated profile
(``ANGELO_CONNECTIONS_DIR`` pointing at an empty folder, and
``ANGELO_DISABLE_KEYCHAIN`` unset):

1. Add a Grok API connection with the test key. The form shows **Remember in
   Keychain**, on; the list says ``Key saved in Keychain``. Keychain Access
   (login keychain) shows ``Angelo API key · Grok API``, with service
   ``Angelo API key`` and account ``<uuid>@<profile>``.
2. Restart Angelo: the key loads without a prompt.
3. Rebuild (ad-hoc signed) and restart: the connection reads ``Keychain
   approval needed · choose Load Saved Key, or re-enter the key`` with no
   prompt at startup. **Load Saved Key from Keychain** asks for the login
   password; **Always Allow** loads it until the next rebuild.
4. Remember off removes the item, and so does removing the connection. On a
   rebuilt app that was not approved, removal erases the secret and the list
   names the empty item to delete in Keychain Access.
5. ``ANGELO_DISABLE_KEYCHAIN=1`` starts memory-only and says so.

Manual checks on Windows
------------------------

Not yet run on Windows: the host tests drive the real binding through a fake
advapi32, which cannot prove Windows' own behavior. Use a throwaway test key
(never a real one) in an isolated profile (``ANGELO_CONNECTIONS_DIR`` pointing
at an empty folder), and leave ``ANGELO_DISABLE_KEYCHAIN`` unset.

1. Add a Grok API connection with the test key. The form shows **Remember in
   Credential Manager**, on. The list then says ``Key saved in Credential
   Manager``.
2. In Control Panel > Credential Manager > Windows Credentials, a generic
   credential ``Angelo API key:<uuid>@<profile>`` exists, with the label in
   its comment. ``cmdkey /list:"Angelo API key*"`` lists it without showing
   the secret.
3. Restart Angelo: the key loads without a prompt and the connection check
   runs. No key appears in ``connections.json`` or any log.
4. Edit the connection with Remember off: the credential disappears and the
   list says ``Key in memory only``. Turn it back on without retyping: it
   returns.
5. Replace the key with a different test key, restart: the new key loads.
6. Remove the connection: the credential disappears.
7. Start Angelo with ``ANGELO_DISABLE_KEYCHAIN=1``: the form states that
   Credential Manager is turned off, and nothing is written.
8. Over SSH signed in with a key (no credential vault), the form states that
   Credential Manager isn't available in this sign-in session.
9. A key longer than 2,560 bytes is kept in memory and labeled ``key too
   long``.

Manual checks on Linux
----------------------

Not yet run on Linux: the host tests drive the real binding through a fake
libsecret, which cannot prove a real desktop's behavior. Use a throwaway test
key and an isolated profile as above, on a desktop with a Secret Service
provider (GNOME Keyring, or KWallet with its Secret Service interface
enabled) and ``libsecret-1-0`` installed.

1. Add a Grok API connection with the test key. The form shows **Remember in
   your keyring**, on, and the list says ``Key saved in your keyring``.
2. ``secret-tool search service 'Angelo API key'`` (or the keyring manager)
   shows one item with ``account=<uuid>@<profile>`` and
   ``xdg:schema=org.angelo.ApiKey``, labeled ``Angelo API key · Grok API``.
   Note that ``secret-tool search`` prints the secret: use only the test key.
3. Restart Angelo with the keyring unlocked: the key loads without a prompt.
4. Lock the keyring (in the keyring manager), restart Angelo: no unlock prompt
   appears at startup; the connection reads ``Keyring locked · choose Load
   Saved Key to unlock it, or re-enter the key``. Choose **Load Saved Key from
   your keyring**: the unlock prompt appears; unlocking loads the key, and
   canceling reads ``Keyring access denied · re-enter the key``.
5. Leave that prompt unanswered for two minutes: the status becomes
   ``Keyring didn't respond · re-enter the key`` and Blender stays responsive.
6. Remember off, Remember on, replacement and removal behave as on Windows
   (steps 4 to 6), checked with ``secret-tool search``.
7. ``ANGELO_DISABLE_KEYCHAIN=1``, an SSH session without a session bus, a
   machine without ``libsecret-1.so.0`` and a session with no Secret Service
   (for example a window manager without GNOME Keyring) each start memory-only
   and state why; nothing is written anywhere.
8. KDE Plasma (Frameworks 5.97 or later): repeat steps 1 to 6 with KWallet.
   Close the wallet (KDE Wallet Manager > Close) for step 4: no wallet dialog
   appears at startup, and Load Saved Key shows KWallet's password dialog.
   ``busctl --user status org.freedesktop.secrets`` names the owner.
9. KDE with **Use KWallet for the Secret Service interface** off (or
   Frameworks 5.96 or older, for example Kubuntu 22.04): Angelo starts
   memory-only with the KDE reason. Turn it on, restart Angelo: keys save.
   Also note whether ``org.freedesktop.secrets`` is owned right after login,
   before any KWallet client has run.
10. KeePassXC with Secret Service integration on and GNOME Keyring absent:
    with the defaults, record which KeePassXC dialogs appear at startup and
    that Angelo stays responsive; with both confirmations off, none appear.
11. Flatpak: in a test Flatpak of Angelo without the finish-arg, the form
    shows the ``flatpak override`` reason; after ``flatpak override --user
    --talk-name=org.freedesktop.secrets <app ID>`` and a restart, steps 1 to
    6 pass and the item appears in the host's keyring manager.

How to continue (saved keys)
----------------------------

Untested on real systems: the Windows backend; the Linux backend on KWallet
(Frameworks 5 and 6) and KeePassXC, and GNOME Keyring in a full desktop
session (its login unlock and prompter); KDE's
locked-flag behavior on Frameworks 6.14 to 6.29; whether kwalletd or ksecretd
already owns ``org.freedesktop.secrets`` right after a Plasma login; the
``/.flatpak-info`` parsing on a real sandbox; the macOS approval prompt and
developer-signed path. Host tests use fakes at the ctypes boundary and the
real ``configparser``; they prove marshalling and policy, not the desktops.
The Linux code is ``secret_service_linux.py`` (binding, ``SecretServiceStore``,
``kde_session``, ``flatpak_bus_access`` and the reasons) and its tests are
``test_native_secret_service.py`` and ``test_native_key_store.py``; run them
with ``python3 tests/python/angelo_agent/run_host_tests.py``.

Real-environment tests, in order of value per cost (sizes are approximate;
check the mirror first):

1. **Headless libsecret and GNOME Keyring, automatable in CI.** Done as the
   LIVE suite ``test_blender_secret_service_live`` (Linux QA, with the app
   binary as a second process); the plan it followed: an
   ``ubuntu:24.04`` container (about 30 MB compressed) or the GitHub
   ``ubuntu-latest`` runner, plus the ``dbus``, ``gnome-keyring``,
   ``libsecret-1-0`` and ``libsecret-tools`` packages (on the order of 100 MB).
   Under ``dbus-run-session``, start ``gnome-keyring-daemon --unlock`` with a
   throwaway password and drive ``SecretServiceStore`` from host Python, with
   no Blender build: round trip, replace, delete, locking the collection over
   D-Bus and checking that automatic reads report ``approval``. Without a
   display no prompter can start, so an attempted prompt fails or hangs until
   the 10-second deadline; either is detected. This is the cheapest proof that
   the ctypes binding matches the real library.
2. **KDE virtual machines, manual checks 8 and 9.** Fedora KDE Plasma Desktop
   44 live image (Frameworks 6.30, about 3 GB) and Kubuntu 24.04 (Frameworks
   5.115, about 4 GB) for the KWallet rows; Kubuntu 22.04 (Frameworks 5.92,
   about 4 GB) for the KDE reason with no Secret Service. A release with
   Frameworks 6.14 to 6.29 (Leap 16.0 ships 6.16, Ubuntu 25.10 ships 6.17) for
   the locked-flag behavior.
3. **Flatpak, manual check 11, in one of those virtual machines.** A minimal
   test Flatpak on ``org.freedesktop.Platform`` (24.08 or later; several
   hundred MB) running the same Python driver as test 1, with and without the
   finish-arg, plus an override. This checks the ``/.flatpak-info`` reading
   and that the host keyring is reachable through the proxy.
4. **Windows**, the manual checks above, on any Windows 10 or 11 machine or
   evaluation virtual machine (about 20 GB).

Saved-key sources
-----------------

* libsecret: backend choice in
  `secret-backend.c <https://gitlab.gnome.org/GNOME/libsecret/-/blob/main/libsecret/secret-backend.c>`__
  (file backend only with ``/.flatpak-info`` or ``SNAP_NAME`` and Secret
  portal version 1);
  `secret-file-backend.c <https://gitlab.gnome.org/GNOME/libsecret/-/blob/main/libsecret/secret-file-backend.c>`__
  (portal check, ``keyrings/default.keyring`` under ``XDG_DATA_HOME``,
  ``RetrieveSecret`` errors);
  `secret-password.c <https://gitlab.gnome.org/GNOME/libsecret/-/blob/main/libsecret/secret-password.c>`__
  (simple calls through ``secret_backend_get``);
  `NEWS <https://gitlab.gnome.org/GNOME/libsecret/-/blob/main/NEWS>`__
  (file backend 0.20.0, snap detection 0.20.5); D. Ueno,
  `Secrets management for Flatpak applications <https://opensource.com/article/19/11/secrets-management-flatpak-applications>`__,
  2019-11-11 ("Local storage is only supported in the simple API").
* Secret portal:
  `interface <https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Secret.html>`__;
  `frontend <https://github.com/flatpak/xdg-desktop-portal/blob/main/desktop-portal/secret.c>`__
  (forwards the app ID, no dialog of its own); GNOME Keyring backend
  `gkd-secret-portal.c <https://gitlab.gnome.org/GNOME/gnome-keyring/-/blob/main/daemon/dbus/gkd-secret-portal.c>`__
  (no prompt; fails while locked); oo7
  `portal <https://github.com/bilelmoussaoui/oo7/blob/main/portal/src/main.rs>`__
  and `Service.unlock <https://github.com/bilelmoussaoui/oo7/blob/main/client/src/dbus/api/service.rs>`__
  (unlocks with a prompt);
  `gnome-portals.conf <https://gitlab.gnome.org/GNOME/gnome-session/-/blob/main/data/gnome-portals.conf>`__
  (``oo7-portal;gnome-keyring;``); KWallet
  `kwalletportalsecrets.cpp <https://invent.kde.org/frameworks/kwallet/-/blob/master/src/runtime/ksecretd/kwalletportalsecrets.cpp>`__
  (opens the network wallet).
* KWallet:
  `Frameworks 5.97 <https://kde.org/announcements/frameworks/5/5.97.0/>`__
  ("Introduce Secret Service API");
  `kwalletd.cpp at v5.97.0 <https://invent.kde.org/frameworks/kwallet/-/blob/v5.97.0/src/runtime/kwalletd/kwalletd.cpp>`__
  (``apiEnabled`` defaults to true);
  `MR 33 <https://invent.kde.org/frameworks/kwallet/-/merge_requests/33>`__
  (disabled API frees the name, 5.98);
  `MR 97 <https://invent.kde.org/frameworks/kwallet/-/merge_requests/97>`__
  and `Frameworks 6.14 <https://kde.org/announcements/frameworks/6/6.14.0/>`__
  (ksecretd); `Frameworks 6.2 <https://kde.org/announcements/frameworks/6/6.2.0/>`__
  (Secret portal); `Frameworks 6.30 <https://kde.org/announcements/frameworks/6/6.30.0/>`__
  (locked state after PAM unlock);
  `kwalletfreedesktopcollection.cpp <https://invent.kde.org/frameworks/kwallet/-/blob/master/src/runtime/ksecretd/kwalletfreedesktopcollection.cpp>`__
  (``default`` alias, lock state, search without opening);
  `kwallet.h <https://invent.kde.org/frameworks/kwallet/-/blob/master/src/api/KWallet/kwallet.h>`__
  (``openWallet`` prompts);
  `walletconfigwidget.ui <https://invent.kde.org/utilities/kwalletmanager/-/blob/v26.08.0/src/konfigurator/walletconfigwidget.ui>`__
  (setting label);
  `startplasma.cpp <https://invent.kde.org/plasma/plasma-workspace/-/blob/master/startkde/startplasma.cpp>`__
  (``XDG_CURRENT_DESKTOP=KDE``, ``KDE_FULL_SESSION=true``). Distribution
  versions from packages.ubuntu.com, packages.debian.org, packagehub.suse.com
  and packages.fedoraproject.org.
* KeePassXC:
  `Config.cpp <https://github.com/keepassxreboot/keepassxc/blob/develop/src/core/Config.cpp>`__
  (integration off; access confirmation and unlock-before-search on) and
  `SettingsWidgetFdoSecrets.ui <https://github.com/keepassxreboot/keepassxc/blob/develop/src/fdosecrets/widgets/SettingsWidgetFdoSecrets.ui>`__
  (labels).
* Flatpak: `flatpak-metadata(5) <https://docs.flatpak.org/en/latest/flatpak-command-reference.html#flatpak-metadata>`__
  (``/.flatpak-info`` is the effective configuration; ``[Session Bus
  Policy]`` values none, see, talk, own); ``flatpak run`` sets ``FLATPAK_ID``;
  `xdg-dbus-proxy <https://github.com/flatpak/xdg-dbus-proxy/blob/main/flatpak-proxy.c>`__
  (hidden names answer ``ServiceUnknown`` or ``NameHasNoOwner``);
  freedesktop-sdk
  `libsecret.bst <https://gitlab.com/freedesktop-sdk/freedesktop-sdk/-/blob/master/elements/components/libsecret.bst>`__
  and ``platform.bst``.
* Snap: snapd
  `password_manager_service.go <https://github.com/canonical/snapd/blob/master/interfaces/builtin/password_manager_service.go>`__.

Team account and team connections
=================================

A person can sign in to Angelo with their Angelo organization account (live
checks: `Live verification`_); while signed in, AI Providers lists the
organization's **team connections** under **Angelo team**, and the status bar
shows the account (`Account in the status bar`_). Personal connections keep
working for everyone, with or without a team, unless the
organization's managed policy turns them off (``doc/angelo/enterprise_policy.rst``).

* **What routes where.** A personal connection talks to its provider
  directly with the person's own key or native sign-in; it is never
  intermediated, and subscription credentials are never extracted or
  proxied. A team connection deliberately routes the organization's own
  provider keys through the organization's Angelo gateway: the app sends
  ``{gateway}/v1/<provider>/<the provider's own path>`` with the person's
  short-lived Angelo credential, and the gateway applies the key an admin
  added. The person never sees or holds a provider key.
* **Origins.** ``ANGELO_CONSOLE_URL`` (default
  ``https://console.angelo.studio``) and ``ANGELO_GATEWAY_URL`` (default
  ``https://gateway.angelo.studio``), read by ``team_endpoints.py``. A managed
  policy's ``ConsoleURL`` / ``GatewayURL`` wins over them. An origin is
  ``https://<host>`` on the default port, or plain ``http://`` only for an
  explicitly configured loopback host (development). Anything else disables
  the team account with a message naming the variable or policy key.
* **Trust.** Console and gateway requests verify TLS with Python's default
  roots, which inside Angelo are the bundled certifi file Blender names in
  ``SSL_CERT_FILE``, plus the policy's ``ExtraCACertificates`` (an
  organization's TLS-inspection root). Blender's own Python has no other
  roots on macOS (``ssl.get_default_verify_paths()`` is ``/dev/null``), so a
  script outside the app uses certifi directly (``team_http.tls_context``).
  Whatever root vouched for it, a chain holding a distrusted key
  (``tls_distrust``, ``releasing.rst``, "Bundled trust stores") fails as a
  certificate verification error.
  HTTP proxies are not used yet (see `Not yet`_).

Sign-in
-------

OAuth authorization code with PKCE S256 for a native app (RFC 8252), client
``angelo-desktop``, scope ``api generate offline_access``
(``team_signin.py``). **Sign In to Angelo Team** opens the system browser at
``{console}/oauth/authorize`` with a random ``state`` and the computer's short
host name as ``device_name``; the console signs the person in (its own sign-in,
email code, Google, GitHub or the organization's SSO: the browser handles all
of it, the app only waits) and shows its allow screen, where the person picks
the organization (one per sign-in). The answer arrives at
``http://127.0.0.1:<random port>/callback`` with ``code`` (or ``error``),
``state`` and ``iss`` (RFC 9207); a callback whose ``iss`` is not the console
the sign-in started at is refused (mix-up), as is a wrong ``state``.

That callback listener is Angelo's **only network listener**, a deliberate and
narrow exception: it binds 127.0.0.1 (never ``localhost`` or another
interface) on a port the OS chooses, exists only while a sign-in waits for the
browser, and closes once the browser has seen the outcome, on Cancel, or after
10 minutes. Requests are never logged (the query carries the code). The
authorization link can be copied when the browser doesn't open; it holds no
secret. With a managed ``Organization`` the link carries ``org_hint``, which
pre-selects it on the allow screen; after the console ended a sign-in (not
after the person's own Sign out, nor for an account the policy refused) it
carries ``login_hint``, that account's email, which fills in the console's
email step. A console without the hints, or one that finds a hint malformed,
ignores it.

**The browser's pages** (``team_pages.py``, in the console's design).
``/callback`` answers ``303 See Other`` to
``/result`` (or ``/mismatch``), so the code never stays in the address bar or
history. ``/result`` waits up to 25 seconds for the token exchange and says
what really happened: *You're signed in* (Angelo on <device> can now use
<team>, a link to Your devices), *signed in without a seat* (with the admin
contact), *This team isn't allowed here* (the managed policy's reason),
*Sign-in cancelled*, *This sign-in expired*, *Angelo couldn't finish signing
in* (unreachable or refused), or *Finishing your sign-in*. A wrong ``state``
or ``iss`` shows *This sign-in doesn't match* and the sign-in keeps waiting; a
repeated callback shows *already complete*; any other path is 404. Each page
is the console's FullPage design (the wordmark from the brand asset, inline;
one panel; the gallery wall in dark, the sketchbook paper in light;
responsive; reduced motion respected), self-contained under a strict
Content-Security-Policy (``default-src 'none'``, the inline style allowed by
its hash, no script), with fields escaped and its text translated on the main
thread before the listener starts (``lang`` and ``dir`` follow the interface
language). ``test_native_team_pages`` covers every state; the pages were
checked in light and dark at desktop and phone widths.

Tokens, single flight and grant keys
------------------------------------

``team_account.py`` (bpy-free) owns the credentials:

* the **access token** (10 minutes) is in memory, and the latest one is shared
  by every Angelo process on the computer through a third store item (service
  ``studio.hyperbond.angelo.team-access-token``, ``team_access_share.py``; see
  *Refresh cadence* below);
* the **refresh token** is kept in the OS credential store through the same
  backends as saved API keys (``team_token_store.py``): service
  ``studio.hyperbond.angelo.team-sign-in`` (named from the bundle identifier;
  Windows target ``<service>:<account>``), account ``<console id>@<profile>``
  (a development console never reads the production sign-in; profiles are
  isolated as for API keys), label ``Angelo team sign-in · <console host>``.
  Never a file, setting or log. When the store can't be used
  (``ANGELO_DISABLE_KEYCHAIN=1``, background mode, no keyring) the sign-in
  lasts until Angelo quits, and AI Providers says so;
* the coding agents' **grant key** (``team_grants.py``) is in memory and, so
  that every window and restart of one sign-in reuses one key, in that sign-in's
  own store item (service ``studio.hyperbond.angelo.team-grant-key``, account
  ``<account>#<sign-in id>``, value ``v1 <expiry> <org> <user> <key>``; another
  person's or organization's key is never adopted; older builds share the item
  without the sign-in id).

On macOS a Keychain item belongs to the app that created it: another build of
Angelo (for example a rebuilt development app) reads it as "needs approval",
which never prompts here and asks the person to sign in again.

**Single flight.** Refresh tokens rotate and a presented-twice token ends the
whole grant on the console (reuse detection), and every Angelo window and
instance on a computer shares one grant. So a refresh holds ``_refresh_lock``
in the process and ``team_lock`` across processes: an OS file lock on
``team-account.lock`` in the connections folder (``fcntl.flock`` on macOS and
Linux, ``msvcrt.locking`` on Windows, both taken without blocking and retried
for up to 60 seconds, because ``msvcrt.LK_LOCK`` gives up after about 10; the
OS releases it when a process dies). Under the lock the stored token and the
sign-in record are read again and the token to present is chosen by the rules
of *A rotated token the store refuses* below (in short: the stored token,
unless this process holds the only live one; never a token marked presented).
A lock timeout never presents the token (*Another Angelo window is renewing
your team sign-in*). At quit, ``TeamAccount.close`` (the add-on's unregister,
which also unregisters the ``atexit`` hook ``drain``; ``drain`` covers a
process that never unregisters; it can only wait, since the interpreter
starts no new threads at exit, so its store calls fail safely) waits while a
token is being presented (from
its mark until its answer is stored), up to 50 seconds (twice the transport's
20-second timeout, which is per socket operation, then one 10-second store
call), so the rotated token is stored, or kept for a last save, before the
process ends; it doesn't wait when nothing is being presented. An answer slower
than that is lost at quit; at an add-on reload it is still stored, or handed
to the next account. The worker threads are daemons: a quit
between presenting a token and storing the answer would lose the token, and
the next process would present the used one (1.0.9: ``close`` unregistered
``drain`` and waited for nothing, so reuse detection signed every process out;
host-tests run 41904229192). An answer slower than that is lost; its token
stays marked, so the others end the sign-in without presenting it.
``test_native_team_account`` races four real processes restoring one stored
sign-in with the shared record (all rotate in turn, nothing revoked) and a
control without the lock (reuse detection trips).

**Refresh cadence.** A new process holds no access token, so without sharing
every start would rotate the sign-in (a test profile whose trials each start a
fresh Angelo process would refresh every few seconds, although a token lasts
600). A process refreshes only when it holds no
access token with more than 60 seconds left or the server refused it; reads
(providers, usage, Your devices, the library) reuse it, and a restore's queued
refresh is skipped when a caller already refreshed. And the latest token
answer is kept in the OS store next to the refresh token: under the team lock
a starting or renewing process adopts it while it has more than 60 seconds
left, so N processes within one lifetime cause at most one refresh
(``test_native_team_refresh_cadence``, also with real processes).

*Security.* The access token item has exactly the refresh token item's
protection (same store, same per-app ownership on macOS), and whoever can read
one can read the other; the refresh token is the stronger credential (60 days,
and it mints access tokens), so the stored access token adds no new exposure:
at most 10 minutes of the access the refresh token already grants, erased with
the sign-in (Sign out, an ended sign-in, a policy refusal). A stored token is
used only with the refresh token it came with (a SHA-256 prefix of it, so
never one of an older rotation or another sign-in), never past 15 minutes
whatever its stored expiry, never when it is the token the server just refused
or the one the process already holds, and its account fields pass the same
validation and managed-policy admission as a console answer. Fewer rotations
also mean fewer chances of the dangerous case, an answer lost after the
console rotated (the sign-in ends), and of reuse detection under concurrency.
A value over 2,048 bytes (Windows Credential Manager holds 2,560) is not
shared, and the older one is deleted.

A token is presented at most once. If the request certainly never reached the
console (DNS, refused connection, TLS handshake) or the console refused it
unprocessed (429, 503), the token is kept and Angelo retries every minute
(*offline*). If the answer was lost after sending, the sign-in ends rather
than risk presenting a used token. ``invalid_grant`` ends it with the
console's reason, from ``error_reason``: ``member_removed`` (left,
removed, or removed by the directory) *You're no longer a member of this
Angelo team*; ``expired`` (a refresh token unused for 60 days) *Your Angelo
sign-in expired after a long time unused*; ``reuse_detected`` (a rotated
token came back) and ``code_reused`` (an authorization code was replayed),
each of which ended the sign-in, *signed out … for safety: its sign-in was
used twice*; ``signed_out`` (Your devices, an admin, an unknown token) and any
reason this build doesn't know, *This computer was signed out of your Angelo
team*. A console without ``error_reason`` is read from its descriptions: a
removed member by name, everything else as signed out. At the code exchange,
``member_removed`` says so on the result page; every other refusal shows
*This sign-in expired*.

**Why it is signed out** (``AccountView.ended``, ``team_view.ENDS``). Every
change to *signed out* states its kind, and every surface words the state from
it, never from whether ``message`` (the detail line) has text: *""* (nothing to
report: never signed in here, or the person canceled, here or in the browser),
``signed_out`` (the person, here or in another window), ``expired``,
``console`` (Your devices, an admin, reuse safety, a lost renewal; a console
without ``error_reason`` reports expiry this way too), ``removed``,
``unfinished`` (a sign-in the console refused, didn't accept or couldn't be
reached for) and ``refused`` (the managed policy). Any other status clears it
(``TeamAccount._update``). ``team_view.LOST_ENDS`` (expired, console, removed)
are the kinds a surface flags: the status bar's warning, and the reason drawn
amber in AI Providers. At startup a key store that can't be read (no Secret
Service or default keyring, no credential vault in the session, a locked or slow
store) can't tell a first launch from a saved sign-in, one after a sign-out or
one after an end, so Angelo claims none of them: AI Providers says *Angelo
couldn't check for a saved team sign-in (<problem>). If you signed in to your
Angelo team on this computer before, sign in again.* (``STORE_UNREAD``), the
same on every such launch, with nothing flagged (``ended`` stays empty); the
chat shows the plain invitation and the status bar no team item. A store that
can't be opened at all this session stays silent, as in 2.2.0 (AI Providers'
storage line says the sign-in lasts until Angelo quits). After a failed read a
window doesn't wait for another window's sign-in the store doesn't have yet
(nothing, a lock included, tells what was saved); it says the neutral line, and
signing in again, or a relaunch once that window saved it, restores it. A read
that fails later in the session is no sign-out either: while other windows can
still read the store the window waits (``READ_LATER``); once the store is
unusable for this session it signs this window out with the same neutral line
and erases no credential (the saved sign-in, the shared access token and the
grant keys stay for the windows that can read them; ``SignInRequired.erase``). The
exception is a renewal another window holds and hasn't saved yet: a renewal
that finds that holder first stays offline with *Another Angelo window renewed
your team sign-in but couldn't save it yet* (``HELD_ELSEWHERE``) and keeps the
sign-in and its organization's policy. Known limit, as in 2.2.0: a second
window opened while the keyring is locked (the store can't be read at
startup) is not told about such a holder, and one whose store is unusable for
the session, with no token of its own left and no holder, after another window
saved a renewal, signs out with the neutral line (a timeout or a read that
needs approval waits instead, ``READ_LATER``); such a window applies this
computer's policy, not the organization's, until it signs in again (the
strictest settings when this computer requires a team sign-in), and its sign-out
removes the kept copy of the organization's policy, as any sign-out does.
A window already offline because its key store needs approval or is locked
(``READ_LATER``) reads the shared ledger (``team-ended/`` and
``team-refresh.json``, without needing the locked key store): when another
window signs out of its sign-in (or the sign-in that replaced it), it signs out,
drops the organization's policy, and erases no store item whose ownership cannot
be proven. While its sign-in (or a live replacement) has not ended—or for a
window that never held a sign-in—it stays offline (``READ_LATER``) until the
store can be read. A window whose store is unusable never erases those items
when its own sign-in ends either: it can't tell whose they are. A window that
never held a sign-in (it waited for one that quit unsaved) finds an empty store
and signs out with nothing flagged; only a window that shared the stored sign-in
reads an emptied store as another window's sign-out. Remembering
which it was (2.2.0 review rounds) raced between windows and went stale, so
nothing is remembered. 2.1.0 told people who never had a team *Signed out of
your team*. One
kind per cause whatever the response's shape: the gateway's ``UNAUTHENTICATED``
is ``expired``, as a bare 401 is. A sign-in that ends as ``removed`` or
``refused`` drops the account's email as the next sign-in's hint, by whichever
path it ends (``TeamAccount._update``); every team sign-in control takes its
label from ``team_connections`` (``sign_in_label``, ``sign_in_short``).

**Messages on the page that fixes them** (``team_errors.at_fix``). The
account's messages end with where to act (*… Sign in again in Preferences >
AI Providers.*) because the chat and the status bar show them. Both AI
Providers drawers draw every text through ``at_fix``, which swaps each such
message for its wording without the pointer, so the page never sends the
person to itself; its own Sign in button sits beside the message. Every
``team_errors`` message that names the page has that wording
(``test_native_team_signed_out_reasons``).

**A rotated token the store refuses** (``team_refresh_marks.py``). Saving a
rotated token can fail after the console has already rotated it (a locked
Keychain, a Credential Manager error, a full disk), while other Angelo
processes still hold the used token in memory and the store may still hold
it too. Deleting the stored token (1.0.9) did not help: another process then
presented its own copy of the used token, reuse detection ended the grant,
and every window was signed out. The rules:

* *Only the OS store holds a refresh token.* A token that can't be saved
  stays in the memory of the process that received it, never in a file,
  setting or log.
* *The sign-in record.* ``team-refresh.json`` in the connections folder holds,
  per console, a **generation** (bumped by every sign-in and sign-out) and
  **spent marks**: the fingerprints of presented refresh tokens (the SHA-256
  prefix the shared access item already uses, never a token) with the time
  each was presented. It is read and written only under ``team_lock``,
  written durably (temporary file, ``fsync``, ``shared_replace.replace``, retried briefly
  on Windows sharing violations; the folder sync after the rename is best
  effort, so a written mark never reads as unwritten). A mark is added *before* a token is
  presented; if that write fails, nothing is presented. A record that can't be
  read or written fails closed (nothing is presented; *Angelo couldn't read or
  write its sign-in record*, retried every minute); one whose content this
  build can't use (damaged, or a format version it doesn't know) fails closed
  with *sign out, then sign in again*: a sign-in or sign-out replaces this
  console's entry (other consoles' entries are kept). The format version
  changes only when older builds must stop using the record; additions keep
  it, and readers ignore keys and other consoles' entries they don't read. A mark is removed only when the console certainly didn't
  use the token (every outcome that keeps it: ``NotSent``, 429, 503, a
  non-grant OAuth error); marks are pruned after 60 days.
* *Serialized, re-read first.* Refreshes stay under ``_refresh_lock`` and
  ``team_lock``. Under them a process re-reads the store and the record, and
  never presents a marked token. It presents its own token when no other
  process can hold it (its unsaved token, below; memory only; a store unusable
  for the session; a saved item this build can't read back), else the stored
  token, else its own when the store holds none or a used one. Its own token
  counts only while the generation is the one it belongs to: after a sign-in
  or sign-out elsewhere it is given up (and revoked). A new sign-in records its
  generation under the lock before its token is stored, and ``close`` waits
  for that commit as for a refresh's answer (whichever thread commits it; after
  ``close`` only close's own last try does). Nothing else of the older sign-in
  changes: windows on it keep its stored token, still valid (adopting it under
  the new generation), until the new one is stored, so a failure to store the
  new one, or a quit before it is stored, ends nothing of theirs. When the
  commit can't run (the record can't be written, or the lock timed out) the
  sign-in is its own and current, and neither it nor a renewal's answer is
  stored (another window would adopt it under the older generation and later
  revoke it) until the minute's retry records and saves it. Known limit: while
  the new sign-in is unsaved, an older-sign-in window whose own renewal save
  also failed (or timed out and lands late) can store its token over the new
  one once its store recovers; every window, the one that just signed in
  included, then continues on the older sign-in (possibly another organization
  or account), and the newer sign-in's grant stays listed under the console's
  Your devices until it lapses. Nothing is presented twice and no window is
  signed out by it. Likewise a renewal whose store write timed out and lands
  after a sign-out in another window brings that sign-in back for the windows
  still open, as on 1.0.9 (its window gives it up without revoking it, since it
  can't tell the late write from a live stored sign-in); sign out again. A sign-in the store is unusable
  for from the start (no key store this session) is this window's alone and
  works as before, without the holder; its sign-in and sign-out don't change
  the generation. A closing account presents nothing.
* *The holder.* A process that holds a token the others can't use (its save
  failed, or removing a mark failed) holds the OS file lock
  ``team-unsaved.lock`` until it is saved or given up, so the others can tell
  a live holder from a closed or crashed one.
* *Back off, and say so.* With a marked or unreadable stored token and a live
  holder, a process presents nothing: it keeps its access token while it
  lasts, says *Another Angelo window renewed your team sign-in but couldn't
  save it yet*, and retries every minute. If it can't read the store or the
  record it says that instead. With no live holder (that window quit, or a
  process crashed after presenting, or the answer was lost) the token is gone
  for good: the sign-in ends with *sign in again*, without presenting
  anything, so reuse detection never fires. A restore that finds no stored
  token waits the same way while a holder is live.
* *The failed write is kept and retried.* The holder keeps the new token,
  and its AI Providers section says it couldn't save the sign-in, why, and
  what to do (unlock the store or free disk space, and keep the window open).
  It retries on the worker under ``team_lock`` before each refresh and once a
  minute, until the token is saved, a sign-in or sign-out in another window
  wins, or Angelo quits; each attempt is bounded by the store's timeout, and
  ``close`` (which runs at quit, and unregisters ``drain``) waits for a refresh
  in flight, stores its answer even though the account is closing, and makes
  one last save attempt (at most three seconds for the lock, then one store
  write; a token kept after a failed unmark has its mark taken back once more,
  since the console never used it). A token still unsaved after that is
  handed, with the holder lock, to
  the next team account in the same process (an add-on reload), in memory
  only, and so is a refresh's answer that arrives after ``close`` stopped
  waiting and can't be stored; at quit it ends with the process, and the other
  windows then end the sign-in without presenting anything. With no next
  account (the add-on disabled rather than reloaded) the holder stays held, and
  the others wait, until the process quits. A retry writes only while the generation is the one its token
  belongs to: after a sign-in or sign-out elsewhere it revokes its token and
  gives it up, then adopts the new stored sign-in, or signs out at its next
  renewal (when its token is in the store after all, a timed-out write that
  landed, or the store can't be read to tell, it is given up without revoking,
  since the others may renew it). Rotating again while unsaved marks the token presented, as every
  presentation does. A store timeout may still write later: the marks, not
  the store, decide what may be presented; a retry that finds its own token
  stored counts it as saved, and one whose token was marked meanwhile (another
  process adopted the late write and presented it) gives it up unwritten.
* *No single failure signs everyone out.* A write failure ends nothing; the
  other windows wait and take the saved token from the store as soon as a
  retry succeeds. After a failed write (not a timed-out one, which may still
  land) the holder also deletes the stored token when it is exactly the token
  the console just *consumed* for this rotation (its answer is the evidence, kept
  in memory across retries), and erases the shared access item issued with that
  token or an older one of the same sign-in (never a live token, another
  sign-in's or one a window keeps marked because its record couldn't take the
  mark off; the mark before presenting only guards against presenting a token
  twice; 2.3.0, review r1 of the team credential work, MUST 5; a sign-in that
  ends while its own token is unsaved leaves the store alone for the same reason), so an older build (1.0.9 and earlier, which doesn't read
  the record) launched meanwhile finds no token instead of presenting the used
  one. An older build's own rotations and sign-outs don't touch the record,
  and a 1.0.9 process *already running* still presents the used token it holds
  in memory: that can't be prevented from a newer one.

``test_native_team_token_rotation`` runs this with three real processes
sharing the file vault (``FileVault``) and the record, with injected store
failures: the write fails (and a process restoring meanwhile waits); the write
and the delete fail; the holder quits unsaved; a sign-out elsewhere; a quit
while the console answers a refresh; a quit while the store is still writing
the rotated token. On 1.0.9 code all but the sign-out end the grant by reuse
detection. ``test_native_team_token_edges`` covers one process: a store
unusable from the start, a sign-in whose generation or save must wait (lock
timeout, unwritable record), an add-on reload while unsaved, a sign-in
elsewhere while unsaved, and damaged or newer records;
``test_native_team_token_late`` a new sign-in that ends unsaved, a store that
can't say what it holds, a kept token still stored, and refresh answers that
arrive after ``close`` stopped waiting (also for a sign-in not recorded yet).

**Grant keys** (``POST /api/oauth/grant-key``, 12 hours; the console keeps at
most 8 unexpired per grant and revokes the oldest beyond that). A key is
fetched when the account holds a seat and the organization offers a coding
provider: first from the sign-in's own item (when it is this person's and has
more than two hours left), else issued and shared there, under the team lock,
for the sign-in (epoch and sign-in id) and account the issue started for: a key
is kept in memory only while the window still shows that sign-in (checked with
the assignment), and another one meanwhile abandons the issue.
No refresh starts under the team lock: whoever needs both takes the refresh lock
first. Under the lock the issue uses the access token as it is
(``BearerStale`` otherwise), and renews it after releasing the lock, then checks
the shared key and issues again. A 401 gets its one renewal and the retry's 401
signs this window out, still under the lock; a token that expires between a
renewal and the lock (no request made) doesn't use that retry up; a second such
miss after a renewal stops the issue without an error and the next minute's
tick tries again. Before 2.3.0 an issue and a
refresh on another thread waited for each other until the lock timed out (60 s),
and a 401 under the lock waited on the process's own lock (review r1 of the
team credential work, MUST 9). It is
renewed when less than two hours remain and no chat is running a turn, or
when less than 20 minutes remain in any case, so a computer issues about one
key every 10 hours whatever the number of windows and restarts. A runtime's
key is fixed for its lifetime, so a chat picks up a renewed key at its next
request: ``Controller.select`` sees a different key, closes the warm runtime
and the next one resumes the same native session (a team key change is not a
new credential scope; only ``*_api`` modes drop contexts on a key change;
``RenewalTests``). A turn running when its key expires fails; the next request
uses the new key. When a team chat fails on sign-in with the current key (the
gateway refused it: the 8-key cap, a removed seat), the key is dropped once
and another is issued.

**Sign out** forgets the tokens and team connections at once, then revokes the
refresh token on the console (which ends the grant and its keys) and erases
the shared items in the background when they are this sign-in's (below). It is
refused while a chat is running a turn on a team connection. Closing Angelo
keeps the sign-in for the next launch.

**Whose credentials a window erases** (``team_signins``, ``team_account_owned``,
``team_store_fence``; 2.3.0, replacing the generation check of rel9's review).
Every window here shares one stored sign-in: the refresh token, the shared
access item (which names the refresh token it was issued with) and the grant
key. Each sign-in has an id, installed in a window together with its token, and
the shared record keeps, in additions older builds keep untouched, which refresh
tokens are whose (lineage), the sign-in of this build's last confirmed write to
the refresh and grant items, a newer sign-in's first write still pending,
tombstones of ended sign-ins and who wrote each generation.

- *One rule for "still usable".* A sign-in is *ended* (a tombstone, an ending
  not folded yet, or no longer in the record), *replaced* (a newer sign-in's
  write to the refresh item landed: it is tombstoned then, without a sign-out),
  or *current*. A newer sign-in whose first save is still pending keeps the older
  one current: its windows keep renewing it, kept and unsaved tokens included.
  A token is given up only when its sign-in is ended or replaced, never on a bare
  generation change.
- *Writing.* Before this build stores a refresh token, the record says whose it
  is (one record write, in the same hold of the team lock as the store write; a
  new sign-in's generation, id and first token are one write). If that fails,
  or another process's store call is in doubt, nothing is stored (the token stays
  unsaved and is retried); if its sign-in is no longer current, nothing is
  stored and the token is revoked. A refresh item that can't be read (macOS: an
  item another app identity made) is written over unless another live sign-in's
  first write is pending there with an uncertain or unfinished store call: each
  store write carries its mutation certainty into the ledger, distinguishing a
  skipped call or proven refusal (which never blocks) from a possible write
  (preserved across retries until a conclusive readable observation of the
  refresh slot resolves it once outstanding writes have settled) and from a
  confirmed write. A write whose store mutation succeeds but cannot be read
  back (whether read-back needs approval or fails verification) confirms its
  sign-in as a saved one does, for every save (the first, a rotation, a retry,
  quit, and add-on reload): the credential persists in the key store and an
  add-on reload carries the token in memory, while a fresh process still needs
  read approval to restore it (otherwise AI Providers says this build can't
  read it and you'll sign in again after restarting).
- *A sign-in not committed yet.* A browser sign-in has its id and records which
  Sign Outs it saw from the moment it is accepted, before its first save (an
  add-on reload carries both); every handout and its commit check them.
- *Whose an item is.* The sign-in whose lineage holds its fingerprint. An item no
  lineage holds (an older build wrote it) belongs to the sign-in of the last
  confirmed write to that item when every generation move since was this build's
  (that sign-in's own, its ending's, or a pending newer sign-in's), ended or not:
  an older build's rotation under a sign-in ends with it, even when it lands after
  the Sign Out. The fixed grant item there when a sign-in's write is confirmed
  stays its earlier owner's; only a later one is the new sign-in's. A refresh item
  holding a pending sign-in's token is that sign-in's confirmation (its write
  landed), and no write replaces an item of another live sign-in, but a pending
  new sign-in's of the one it follows.
- *Older builds.* A generation no sign-in here wrote was moved by an older build
  (its sign-in or its Sign Out). This build reads it exactly as that build does,
  inferring nothing from what the items hold: a window gives up a token only it
  holds (never revoked), adopts a stored one (an unknown one gets a legacy id, so
  an upgrade never asks to sign in again; nothing else ends), and signs out when
  none is stored, or waits while another window holds an unsaved token or a store
  call is in doubt. No tombstone, generation record or revoke comes from it.
- *Ending.* Only an authoritative ending ends a sign-in id: Sign Out (which ends
  every sign-in id it covers, current and pending, as an older build's Sign Out
  empties every item), the console refusing its refresh token, a managed-policy
  refusal, or an answer lost after the token was presented. A Sign Out covers the
  sign-ins made before it, ordered by evidence, never by when its fold runs or
  what the clock says: a sign-in records the Sign Outs it saw when it was
  accepted, and only one it didn't see covers it (an older build's sign-in, which
  records none, goes by its time; one adopted under a generation a Sign Out was
  made under came before it). So a person who signs out and signs in again is
  never signed out a second time by a late fold, and a Sign Out labels only the
  sign-ins it covers as signed out. A request's
  401 signs that window out only (the grant may still work), and its one retry
  goes out only for the same sign-in; a refusal for a sign-in the window no
  longer holds ends nothing. A Sign Out writes a create-only ending file
  (``team-ended/``) at once on its own thread, before the window's worker gets to
  it (quit waits up to 2 s for it), without the team lock, so a lock timeout, a
  quit or an add-on reload can't lose it; the next window that holds the lock
  folds it into the record: a tombstone that marks every token of the sign-in
  spent (a mark no later unmark removes), so no window of any build presents one
  (older builds never present a marked token). A Sign Out also moves the
  generation on, recorded as the ending's, so an older build's late rotation under
  it stays the ended sign-in's. A tombstone says why: a window whose sign-in a
  Sign Out ended says it was signed out; one the console ended, or whose answer
  was lost, says it was lost (as 2.1 and 2.2 did), read from the sign-in of the
  token the window holds, even during a restore that has no id yet. Every window
  checks each
  minute, and before handing out a bearer or issuing a key, whether its sign-in
  ended elsewhere, and signs out if so.
- *Erasing* is a sweep under the team lock: at every ending, whenever an ending
  waits to be folded (an ending whose file couldn't be written is carried in
  memory and folded all the same), and while an ended sign-in's item couldn't be
  erased yet (checked every minute without the lock, backing off to an hour). A
  Sign Out erases each shared item it covers (an item nobody can place only when
  the record's generation at its fold was the one it was made under and no sign-in
  after it is live), retried from its record receipt until every delete is
  confirmed, with or without its file; otherwise only items of ended sign-ins go (a refresh token of
  theirs is revoked after it is deleted; a revoke that isn't answered is retried
  every minute while Angelo runs), and each ended sign-in's own grant item. The
  fixed grant item, which only older builds write, goes only with a Sign Out:
  nothing else proves whose it is. After a lost answer (``DROPPED``) its key's
  grant may still be live on the console, so it stays usable by older builds for
  up to its 12 hours; this build never adopts it. While another process's store call is in doubt,
  endings are folded but nothing is erased until it resolves. A
  window whose record can't be read erases only what is provably its own (the
  stored token when it is the one this window holds, the access item issued with
  it). A Sign Out still replaces a record whose content can't be used, with or
  without a sign-in id: the new record holds one ended sign-in that owns the items
  there, which are then erased; while the store can't be read it waits.
- *Grant keys.* This build keeps each sign-in's key in its own store item
  (``<account>#<sign-in id>``), which no other sign-in writes; a key is installed
  and issued only while the window still shows the sign-in it was read or issued
  for, with that sign-in's bearer, and handed out only while that sign-in is
  live: the window re-reads the record whenever something ended, replaced or
  folded a sign-in (a counter the record keeps; renewals don't move it), so a key
  is withdrawn at once on an ending and never by a renewal elsewhere. A window
  then issues one key more than before at most. A request whose path names the
  organization or person is sent only with a bearer of that account.
- *Late store calls.* Before the team lock is released, a store write or delete
  this process started and gave up waiting for is waited for (30 s in all; not at
  all while closing, so quit and an add-on reload stall no longer than before).
  One still running then is recorded in doubt in the record (item, operation,
  sign-in, fingerprint) and held by this process's OS lock until it returns, and
  this process makes no more store calls that session. While any process's
  in-doubt lock is held, other windows store nothing and read an empty refresh
  item as "wait", never as a sign-out; the window holding the current sign-in's
  live token heals the item by renewing it.
- *A rotated token the store refused* deletes the stored token only when it is
  exactly the one the console consumed for that rotation (its answer is the
  evidence, kept in memory with the unsaved successor across retries, quit and an
  add-on reload), and the access item only when it was issued with that token or
  an older one of the same sign-in: never another sign-in's live item.

Limits: a store call in doubt delays a Sign Out's erase and a new sign-in's first
save by up to an hour (``INDOUBT_KEEP``; one whose process couldn't publish its
OS lock counts until then); admission and every handout still refuse what the
Sign Out covers. A Sign Out whose erase quit interrupted finishes at the next
launch of any window (its receipt keeps it; nothing is shown at quit). For an
older build's sign-in (no record of what it saw), moving the clock back after a
Sign Out can end one made within that span. Replacing a damaged record loses the
ledger: a later live sign-in then reads as ended. Retention timers are
wall-clock. A Sign Out published in another window while a window waits on its
key store can still be followed by that window's one grant-key request or a
coding run it starts before its next interface update (within a second); a quit
usage report rechecks the captured sign-in binding after taking its batch and
immediately before transport (leaving the batch queued if admission fails), so
it can race only with a Sign Out published after that final check; the console
refuses each once the Sign Out's revoke has reached it. A session run with the key store turned off
signs the computer out in the record, but can't erase what an older build saved
in the store: a later launch with the store on may restore that older sign-in. An older build still erases the three items unconditionally at its own
Sign Out, and its own ``_end`` and lock-timeout Sign Out erase without checks (a
current holder here heals the refresh item at its next renewal). Older builds
never read ending files or tombstones (they do refuse to present spent tokens; a
1.0.9 sign-in made after a Sign Out here, which moves no generation, is read as
the ended sign-in's and erased), so
a lock-timed-out Sign Out followed by a quit leaves the sign-in usable by an older
build until a 2.3.0 window folds the file; builds before the record (1.0.9)
ignore spent marks too. Repair and an older build's salvage of a damaged record
drop the sign-in ids, orphaning ended sign-ins' own grant items (they hold keys
the gateway refuses once their grant ends). A fixed grant key found at an upgrade
is nobody's until an older build replaces or erases it. Running a pre-release
2.3.0 review build that recorded a pending refresh slot's ``failed`` bit
instead of ``outcome`` on the same profile is unsupported: this build ignores
that pre-release bit until a readable window conclusively observes the slot
with writes settled (since that build could set it after a timeout), and such a
pre-release peer strips ``outcome`` on its record writes until the slot is
observed again. A macOS Keychain write that times out after dispatch and later
returns a refusal leaves the pending refresh slot marked uncertain until a
readable window observes the slot after outstanding writes settle. A cold launch
whose startup restore reads an empty refresh slot stops before reconciliation
and does not clear an older uncertain pending-write marker in the ledger until a
signed-in window next observes the slot under the team lock (or a new sign-in
displaces it). On Linux, a Secret Service D-Bus disconnect while creating an
item maps to unavailable and records no mutation rather than uncertain, even if
the daemon committed the item just before disconnecting. When a store write
succeeds but immediate read-back fails as unavailable, the confirmed sign-in is
kept for the session rather than marked unreadable, so an add-on reload does not
carry its token in memory and restores from the store (or signs in again if it
stays unavailable). A malformed or unrecognized pending-write ``outcome`` value
in the shared record is sanitized to in-flight (blocking) so unreadable writes
stay conservative until a readable window observes the slot with writes settled.
Before 2.3.0, Sign Out in
a window that never shared the sign-in, the end of an unsaved sign-in, a late 401
after another window signed in, and a failed save after a rotation each erased
another window's credentials (since 2.1.0).

Team connections
----------------

Team connections are **virtual** (``team_connections.py``): derived at run
time from the signed-in account and ``GET /api/orgs/{org}/providers/available``
(checked at sign-in and every 15 minutes), and **never written to
connections.json**. ``ConnectionStore`` refuses method ``TEAM`` and ignores a
hand-written one. Each has the stored records' fields; its id is a UUID
derived from the console, organization, person and mode, so a chat bound to it
finds it again after signing back in, while another person or organization
gets different connections and native contexts. ``connection_access.py``
(re-exported by ``ui``) merges them with the stored ones for chat,
collaborator, Media Studio and Flows lookups, and applies the managed policy
there: while it refuses personal connections they are not found at all, and
what already runs on them ends (``end_refused``, after every account change) once
the policy is known to forbid them; an account only offline ends nothing. A
chat on a mode's own legacy key is refused the same way (``mode_key_usable``).

The same providers answer may carry ``cacheAffinitySecret``: the team's 32
random bytes as 64 lowercase hexadecimal digits, which the console sends to the
app's token (``generate`` scope) of a member and never to a browser session.
``team_reads.cache_affinity_secret`` reads nothing else as a secret (an older
console sends none). The account keeps it in memory only, with the organization
and person it was read for, never in its view, a file or a log
(``TeamAccount.redact`` removes it). A console call whose token is refused
(401: a removed member's grant is revoked) drops it before the refresh, however
the refresh ends; a 403 or 404 answer, a sign-out or another person's sign-in
drops it too, and it is handed out only to a signed-in member with a seat of
that organization (the console also sends it only with a seat). It keys the team's Codex
prompt-cache routing (``gpt_launch.rst``, "Agent runtime and prompt caching",
Team chats); an administrator rotates it in the console, and members receive
the new one with their next providers read.

Registry modes (``provider_registry.py``, method ``TEAM``, derived from their
personal counterparts; ``service_mode`` gives the counterpart whose request
formats they use):

======================  ================  ==============================
Team mode               Gateway provider  Route under the gateway origin
======================  ================  ==============================
``claude_team``         anthropic         ``/v1/anthropic``
``codex_team``          openai            ``/v1/openai/v1``
``grok_team``           xai               ``/v1/xai/v1``
``minimax_team``        minimax           ``/v1/minimax/v1``
``kimi_team``           moonshot          ``/v1/moonshot/v1``
``openai_images_team``  openai            ``/v1/openai/v1``
``gemini_images_team``  google            ``/v1/google/v1beta``
``seedream_team``       byteplus          ``/v1/byteplus/api/v3``
``tripo_team``          tripo             ``/v1/tripo/v3``
``meshy_team``          meshy             ``/v1/meshy``
======================  ================  ==============================

A team connection appears when the organization offers its provider. It is
usable when the person holds a **seat**, the sign-in has the ``generate``
scope and, for coding agents, a current grant key exists. Without a seat AI
Providers shows one line and the administrator contact instead of the
connections; a provider the team doesn't offer says *Your team hasn't added a
key for <provider>. Contact your admin for access.* In a team or
policy-managed context every "no access" state ends in **Contact your admin
for access** (with the policy's ``AdminContact`` when set). The New connection
form never offers ``TEAM``.

* **Coding agents** (``team_runtime.py``). Claude Code gets
  ``ANTHROPIC_BASE_URL={gateway}/v1/anthropic`` and
  ``ANTHROPIC_API_KEY=<grant key>`` (sent as ``x-api-key``) in the
  connection's own profile, launched as a personal Claude connection is.
  ``child_environment`` strips an inherited ``ANTHROPIC_BASE_URL`` for every
  mode and sets it only for this managed case. Billed per token like a
  personal API key, a new team chat writes the prompt cache at 1 hour, as
  every interactive chat does (``model_routing.rst``, "Prompt-cache TTL per
  session"). Codex gets a process-local
  ``model_providers.codex_team`` entry whose ``base_url`` is the gateway route,
  ``env_key`` ``ANGELO_TEAM_GRANT_KEY`` (sent as ``Authorization: Bearer``),
  ``wire_api`` responses and ``supports_websockets`` false. A team Codex mode
  also sets ``capabilities.request_compression`` ``"zstd"`` when the gateway
  serving it says it decodes zstd request bodies before forwarding
  (``team_runtime.request_compression``): its ``GET /health`` names
  ``requestEncodings``, asked once per gateway origin and launch with no key
  (``gateway_capabilities``; a gateway without the field, an error or no
  answer within 2 s leaves compression off and is asked again after 10
  minutes). The agent runtime then compresses each Responses request as stock
  Codex does for ChatGPT sign-in (level 3, every request); a new chat's
  opening request shrinks about 3.7x (108,031 B to 29,500 B). So the app and the gateway can be
  released in either order. A provider's own API is never sent a compressed
  body. Claude Code compresses
  (gzip) only toward ``api.anthropic.com`` itself: its check is on the request
  host, before any setting, so the team route stays uncompressed. Keys are never on
  argv or in a file. ``codex_team`` takes the personal OpenAI mode's path
  (``team_runtime.openai_service``): deferred tools and typed plans. It has no
  account catalog. Its choices are GPT-6.2 Sol (default), GPT-6.3 Astra,
  GPT-6.2 Astra, GPT-6.1 Sol and GPT-6 Astra. All support low, medium
  and high effort. GPT-6.3 Astra also offers extra high and max.
  If the bundled catalog lacks GPT-6.3 Astra, Angelo copies 6.2 Astra's
  compatible tool and context metadata under the new ID locally
  (``gpt_launch.rst``, "Model IDs"). Catalog and balance probes are never
  sent to the gateway.
* **Media Studio, Flows and AI Enhance** use the in-memory access token
  (``Authorization: Bearer``) against the provider's gateway route
  (``generative.bind_team_generation``, transport ``studio_http.py``). The
  binding asks the account for a current token for every request, so a long 3D
  job outlives the 10-minute token; asset and CDN downloads stay direct and
  unauthenticated, as for personal connections. With the organization's
  re-hosting on, the gateway's status answer already points them at Angelo's
  R2 storage instead of the provider's CDN (``enterprise_policy.rst``,
  "Network").
* **Gateway errors** (``team_errors.py``): ``UNAUTHENTICATED`` renews the
  access token once and resends that request (the gateway refused it before it
  reached the provider, so nothing was submitted or billed; the only automatic
  resend of a generation POST), then asks to sign in again; ``FORBIDDEN``
  names the seat; ``NO_PROVIDER_KEY`` names the provider; ``RATE_LIMITED``
  respects ``Retry-After`` (a limited status poll waits and continues the
  submitted task); ``UNAVAILABLE`` is retryable, never a sign-out. A
  provider's own error passes through and is shown as one about the team's
  key.

**The organization's app policy** arrives with every token answer as
``policy``, always with all five fields (``allowPersonalConnections``,
``allowLocalCliAccess``, ``allowVoice``, ``allowCollaborators``, each
defaulting to true, and ``adminContact``, text or null; ``allowAutoApproval`` and
``requireAskForEdits`` count only when sent, which the console doesn't yet:
``enterprise_policy.rst``), so each 10-minute
renewal carries the current one; the app doesn't call
``GET /api/orgs/{orgId}/app-policy``. ``team_view.org_policy`` keeps a missing
switch at its default and reads a non-boolean one as off; it shows
``adminContact`` by the console's own rule (one line of at most 200
characters without control characters, line separators or bidirectional
overrides) and the machine policy's ``AdminContact`` is read the same way. ``managed_policy.current`` combines it with the
machine policy, the stricter value winning, the machine's admin contact first;
only the machine policy pins where to sign in. The last policy received is
kept beside the connections (``team_org_policy.py``) and applies while a
stored sign-in restores or Angelo is offline; signing out forgets it. A
console without ``policy`` leaves the machine policy alone.

**The chat** (``team_chat.py``): the setup line under *Set up AI provider*
says the team's state (finishing in the browser, restoring, no seat or no keys
with "Contact your admin for access", the reason a sign-in ended), and
``welcome_row`` is the first-run connect card's team row
(``first_run.connect_options(team=…)``). Its title is the feature's one name,
*Angelo team* (as AI Providers says it), or the team's own name: signed in
(``team_access``), and when a sign-in this person had was lost (``ended_org``,
kept by ``_end``), whose row is drawn with its note in the attention colour
(``attention``). Signed out, by ``ended`` (``ENDED_NOTES``): *Sign in with your
organization account* with nothing to report, *Signed out of your team · sign in
again*, *Sign-in expired · sign in again*, *No longer a member · ask your admin*,
*Sign-in didn't finish*, *This account isn't allowed on this computer*; *Finish signing in in your browser*, *Restoring…*.
A team's name is never looked up in a catalogue (``display_text.Verbatim``). The
sign-in is labelled *Sign In to Angelo Team* wherever it is offered (the operator,
the + menu, the status bar's menu; *Sign In* on AI Providers' button), except after
an end the same account can't come back from (``team_view.OTHER_ACCOUNT_ENDS``: no
longer a member, or an account the policy refused), where every one of them reads
*Sign In with Another Account* (``team_connections.sign_in_label``) and the next
allow screen gets no ``login_hint``. Control labels are Title Case, like
Blender's; ``welcome_action`` handles its click: signed out, it always signs in).

Signed in, the row and the AI Providers team section give the same reason
(``team_access.py``), from the state the
account already has: the seat and the role from the access token (its
``role`` claim, read without verification and only to choose what to suggest;
the console enforces permissions), the providers the team offers, and the
organization's ``adminContact``:

* *No seat in <team>*;
* *<team> has no AI provider keys yet*;
* *No coding provider (Claude or OpenAI) is set up for this team*.

An owner or admin is offered the console page that fixes it (*Assign yourself a
seat in People*, *Add keys in the console → Keys*; the row's click and an AI
Providers button open ``/orgs/<org>/people`` or ``/orgs/<org>/keys``); a member
is asked to contact their admin, with the contact when the policy sets one.
While the providers are being read or the device's gateway key is being
issued, the row runs with a spinner.

The providers are re-read without a restart: when focus comes back to a window
(the chat's input handler sees ``WINDOW_DEACTIVATE``, then the next event),
when a chat opens, at most every 30 seconds for those two
(``team_chat.RECHECK_AFTER``), and after every token refresh; each answer
redraws the chat and AI Providers at once.

Once a team coding connection is usable there is no row: a chat with no
connection, or one whose team connection stopped working or went away, starts
on the team's (``team_chat.bind_team_chats``; Claude first when the team
offers Claude and OpenAI), and the empty chat shows *Signed in to <team>. Your
team's Claude and OpenAI keys are ready.* in a teal line, the example prompts,
and *More options* (AI Providers) only where the policy allows personal
connections. The model pill names the team connection until a model is
chosen. A chat on a personal connection is left alone, and a new chat keeps
the conversation's choice, as always. ``test_blender_team_chat.py`` shows every
case.

All team and policy text is translatable: sentences are ``ui_text.n_``
templates with named fields, carried as ``display_text.Text`` (an English
``str`` that remembers its template) and translated where drawn.

Account in the status bar
-------------------------

``team_status_bar.py`` appends an item to
Blender's status bar right of the version number: *<team> · <name>* when
signed in (a warning icon without a seat), *Signing In…*, *Team Offline*,
*Team: No Access* (a warning icon) when the person is no longer a member or the
policy refused the account, *Team: Sign In Again* (a warning icon) when a sign-in
the person had was lost without their asking (expired, or ended by the console), or
*Sign In* (a warning icon when the policy
allows only team connections). With nothing to report (a first launch, or after
the person's own sign-out and a restart, or a key store that couldn't be read at
startup) there is no item at all unless the
managed policy names an organization or allows only team connections. Its
menu shows the account, team, seat and this period's usage
(``GET /api/orgs/{org}/usage/people/{user}``: tokens, agent tasks,
generations, active days and streak; costs are not shown), opens **Profile
and Usage**, **Your Devices** and **Team Library** in the console, **AI
Providers**, and **Sign Out** (or Sign in). Opening the menu refreshes the
numbers at most once a minute. The status bar is a global area: Python can't
tag it, so the account's changes redraw it through the message bus
(``Window.view_layer``, which it subscribes to). It is an emboss-less
``wm.call_menu`` button because header menus are sized without room for an
icon and text.

Agent usage reports
-------------------

The gateway meters tokens and cost for the console's Usage page, but only the
app knows what an agent task is, so it counts tasks locally and reports them
in batches with ``POST /api/orgs/{org}/usage/app-reports`` (the bearer access
token, scope ``api``; the console's ``appUsageReportBody``)::

    {"batchId": "<a UUID made once per batch>",
     "entries": [{"day": "2026-10-10", "provider": "anthropic", "model": "claude-opus-5-5",
                  "agentTasks": 3, "longestTaskMs": 95000}]}

One entry per UTC day, gateway provider and model, at most 200 per report;
the answer is ``{"applied", "skipped"}``. Gateway entries never carry tokens
or cost (the gateway meters those), and the console refuses unknown fields.

* **What counts** (``team_usage_reports.task_entry``). One completed agent
  request (``Controller._finish_metrics`` with status ``completed``) on a team
  coding connection: ``claude_team``, ``codex_team``, ``grok_team``,
  ``minimax_team`` or ``kimi_team``, under the gateway provider of the table
  above. Its length is the request's ``total_ms`` receipt phase, from send to
  idle, approvals included. The model is the one the runtime served, as the
  gateway records it: the requested model when it was served (or nothing was
  reported), else the strongest known served model (Claude Code may also call
  a fast model for chores), else ``unknown``. Personal connections are the
  person's own accounts, not the organization's usage, and are never counted;
  nor are failed, stopped or escalated requests (an Auto escalation's re-run is
  the task), local preview acceptances (no route) or collaborator
  consultations (part of their request). Only the receipt's allowlisted route
  and phases are read: no prompt, path, token count or cost.
* **Custom model endpoints** (``team_usage_reports.endpoint_entry``). A request
  on an organization's own model server (`Custom model endpoints`_) never passes
  the gateway, so its tokens are reported too, in batches of their own whose
  ``entries`` is empty (a console that doesn't know ``customEndpoints`` refuses
  only those; agreed with the console lane, 2026-11-12). Such a batch refused
  with HTTP 400 is parked, not dropped: gateway batches go ahead of it and it is
  sent again, with the same ``batchId``, at the scheduled reports for 6 hours
  (``team_usage_buffer.PARK``), so apps that report before the console is
  updated still count::

      {"batchId": "<a UUID>", "entries": [],
       "customEndpoints": [{"day": "2026-10-10", "endpointId": "<32 hex>", "format": "openai-responses",
                            "model": "team-gpt-sol", "profile": "gpt-6.1-sol", "agentTasks": 3,
                            "inputTokens": 3600, "cachedInputTokens": 3000, "outputTokens": 240,
                            "reasoningTokens": 90}]}

  One item per UTC day, endpoint, format, model (the server's own name) and
  profile (the Angelo model it maps to; ``null`` when untested, so a name an
  admin maps again during the day keeps one item per profile that ran), at most
  200 per report. Tasks count completed requests as above, never also in
  ``entries``; the tokens are every finished request's own (completed, failed
  or stopped), from the runtime's usage in the request's receipt, with Codex's
  TokenUsage meaning (cached input within input, reasoning within output;
  Claude Code's cache reads and writes are part of its input there). Each count
  is at most 10,000,000,000. Attributed to the signed-in member like gateway
  entries; no prompt, path, key, address or header is read.
* **Counting** does no I/O. The controller's one-line hook
  (``team_usage_reports.count_task``, attached by ``team_account_ui.start``)
  adds the task in memory for the signed-in person (console, organization,
  user) and queues a save on the account's worker. Signed out, or restoring a
  sign-in that hasn't answered yet, nothing is counted.
* **The buffer** (``team_usage_buffer.py``) is ``team-usage.json`` in the
  connections folder, shared by every Angelo process of the profile. Per
  person it keeps the ``counts`` per UTC day, provider and model, at most one
  ``batch`` (the report body, sent verbatim), ``hold_until`` and ``next_at``.
  Every change is a read-modify-write under ``team-usage.lock`` (``team_lock``:
  an OS file lock, released when a process dies; its own file, so a save never
  waits behind a token refresh's network call) ending in an atomic replace, so
  a crash leaves the previous complete file. A batch is formed under that lock
  from up to 200 entries and keeps its ``batchId`` until a 2xx; counts that
  arrive later go to the next batch. So two processes never report the same
  counts under different ids, and a resent batch is answered
  ``applied: false``. Days older than 30 or more than one ahead are pruned
  (the console would skip them), as is a batch with nothing left to count.
  Each person keeps at most 1,000 keys and the file at most four people. No
  token, prompt or path is written; a damaged file reads as empty.
* **Reporting** runs on the account's worker every 15 minutes while signed in,
  first right after sign-in or start, which sends what an offline or quit
  session left. A process skips its turn when another process of the profile
  delivered a report less than 14 minutes ago (``next_at``), so a person sends
  about four reports an hour whatever the number of windows (the console
  allows 60). Up to three batches go back to back when more than 200 entries
  wait. A batch being sent is leased for 30 seconds so that other processes
  leave it alone. A 2xx removes the batch. A 429 holds every process until
  ``Retry-After`` (15 minutes without one). A 400 drops the batch and logs one
  fixed line (``Angelo: the console refused a usage report as malformed``);
  403 and 404 drop it, since it can never land there. A 401 renews the access
  token once, as every console call does (``TeamAccount._authorized``). Other
  statuses and network failures keep the batch for the next report. Nothing
  is ever shown to the person.
* **At quit** (``TeamAccount.close``, which Blender's exit reaches through
  the add-on's unregister) the counts are saved and one batch is sent with the
  access token already held (no refresh at quit), on a daemon thread that the
  quit waits for at most one second (``EXIT_SECONDS``). A batch still in
  flight stays in the file with its id and goes again at the next start.
* **Policy.** Neither the machine policy (``managed_policy.KEYS``) nor the
  organization's app policy has a switch for telemetry or usage reports, so
  none applies. Reports go only to the console the person signed in to (the
  one a managed ``ConsoleURL`` pins), for that organization's own Usage page,
  and only while signed in.

``test_native_team_usage_reports`` covers the task rule, the buffer (batch
ids, the 200-entry cap, the day window, its bounds, a real process killed
mid-write) and the console's body rules. ``test_native_team_usage_flush``
runs the account against the fake console: one batch, the 15-minute schedule,
a lost answer resent with the same id and counted once, 400, 403 and 404,
429 and ``Retry-After`` (also the console's own limit), a refused token
renewed once, quit within its second, a slow console leaving the batch for the
next start, quit never renewing a token, signed out sending nothing, the
controller hook, and four real processes sharing one profile (every task
reported exactly once, no refresh token reused). ``test_blender_team_account``
reports a completed ``claude_team`` request through the compiled app's
controller.

How to continue (usage reports)
-------------------------------

* A new team coding mode is counted without a change (``TEAM_CODING`` comes
  from ``provider_registry``). Keep its ``team_provider`` equal to the
  gateway's provider id, so its tasks and tokens land in the same console row.
* Generations (Media Studio, Flows, AI Enhance) are counted by the gateway;
  they are not part of app reports.
* If a usage-report switch is added, add it to the console's app policy and
  the machine policy together (``team_view.ORG_SWITCHES``,
  ``managed_policy.ORG_FIELDS`` and ``KEYS``, next to
  ``DisableCrashReporting``), stop ``count_agent_task`` while it is off and
  drop that person's buffer.
* ``fake_usage_reports.py`` follows ``appUsageReportBody`` and the route's
  middleware order (token, organization, rate limit, body); when the contract
  changes, change both, then this section.
* Not run yet: a live check against a real console. Sign in a dedicated test
  profile to a test organization, finish one team task, quit, and look for it
  on the console's Usage page.

Team connections reach only the gateway
---------------------------------------

A coding agent on a team connection (Claude Code on ``claude_team``, Codex on
every team Codex mode) connects to its gateway and nothing else
(``team_network.py``). Organizations put the gateway in front of their
providers so that one host carries all AI traffic, and networks that allow
only that host must work.

* **The fence.** Claude Code and Codex honour the standard proxy variables.
  ``team_runtime.apply_environment`` replaces every spelling of
  ``HTTPS_PROXY``, ``HTTP_PROXY`` and ``ALL_PROXY`` with
  ``REFUSING_PROXY``, a closed loopback port, and sets ``NO_PROXY`` to the
  gateway's host alone. The gateway route is reached directly, as Angelo's own
  team requests are (``enterprise_policy.rst``, "Network"). Every other
  connection fails at once instead of leaving the network: telemetry, update
  checks, Claude Code's direct WebFetch, and any host a newer runtime adds.
  The gRPC names (``GRPC_PROXY``) get the same refusing proxy. Settings that
  open connections of their own or name another proxy are dropped:
  OpenTelemetry (``OTEL_*``, ``CLAUDE_CODE_ENABLE_TELEMETRY``), which
  ``CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`` leaves on; ``no_grpc_proxy``; and
  npm's proxy settings, which common Node proxy libraries read first. A
  personal connection keeps the person's own settings.
* **Optional traffic is off.** Claude Code also gets
  ``CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1``, so it doesn't try and fail.
  Measured on 2.1.301 through a recording, refusing proxy, a launch without it
  opened two connections to ``api.anthropic.com``; with it, none. Codex
  (0.165, the Angelo provider shape) opened none, and its model requests do
  follow the proxy variables when the gateway is not exempt.
* **WebFetch through the gateway.** Claude Code's WebFetch checks each domain
  with ``https://api.anthropic.com/api/web/domain_info``, a hard-coded call
  that ignores ``ANTHROPIC_BASE_URL``, then fetches the page from the
  computer. A team session skips that check (``skipWebFetchPreflight`` in its
  ``--settings``) and runs ``web_fetch_hook.py`` as a ``PreToolUse`` hook on
  WebFetch. The hook asks the gateway for a ticket
  (``POST /v1/web/tickets`` with the grant key). The gateway runs Anthropic's
  domain check itself and answers with a two-minute ticket path. The hook
  then hands WebFetch the ticket URL on the gateway origin
  (``updatedInput``, the prompt unchanged). The gateway fetches the page,
  following redirects and refusing private addresses. Claude Code converts and
  summarizes it as usual, and the summary is a model call through the gateway
  route. A blocked domain, an unreachable gateway or any other failure denies
  the call, with a reason the model reads. Nothing falls back to a direct
  fetch, and the fence refuses one anyway. The hook command names
  ``ANGELO_HOOK_PYTHON`` and ``ANGELO_WEB_FETCH_HOOK`` (Angelo's interpreter,
  run with ``-I -S -B``, and the script), so the arguments are the same on every
  machine. The hook loads only the standard library and the distrust list, so
  a call costs little. On 1.0.9's interpreter on a Windows T4 it took 148 ms
  (median of 25 calls to a loopback ticket endpoint) against 271 ms with
  Angelo's HTTP client; on an M4 Pro Mac, 32 ms against 48 ms. A worker chat
  cannot add or drop the hook: ``runtime_plan`` sets it from the chat's mode. The hook always answers. Any failure inside it denies
  the call, because Claude Code would run the original call after a hook that
  exits with an error. Server side: ``docs/console/gateway.md``, "Web fetch",
  in angelo-cloud.
* **An administrator's Claude Code policy.** Claude Code applies its managed
  settings (the ``managed-settings.json`` files, the macOS
  ``com.anthropic.claudecode`` managed preferences, the Windows
  ``Policies\ClaudeCode`` registry keys) whatever ``--setting-sources`` says.
  When that policy stops hooks (``disableAllHooks`` or
  ``allowManagedHooksOnly``, read by ``claude_managed.py`` at each launch), a
  team session keeps Claude Code's own preflight. The fence refuses it, so
  WebFetch fails closed instead of fetching unchecked. That policy's ``env``
  block also wins over the child's environment. If it names a proxy, the
  agent's traffic follows it: the administrator's choice, which Angelo cannot
  override. While a team account is signed in, the AI Providers page says so
  and names the variables (``claude_managed.env_overrides``), so IT can see
  why that traffic follows their proxy. The same holds for Codex's managed configuration.
* **Checked by** ``test_native_team_network.py`` (the fence, the settings, the
  hook's answers, the hook run as Claude Code runs it), and by
  ``team_network_probe.py``, which runs the real Claude Code and Codex against
  a local gateway and a recording proxy. A run passes only when the proxy saw
  no connection and WebFetch came through a ticket.

Web search turned off by the organization
-----------------------------------------

An Anthropic organization's Console can turn web search off for its API keys,
including the key a team's gateway uses. Claude Code still offers WebSearch:
its ``system/init`` lists it, and each search fails with ``API Error: 400 web
search is not enabled for this organization``. Angelo's instructions tell the
model to search, so it would keep trying, and every attempt is a side call.
When a WebSearch call fails with that answer (``web_search_access.ORG_OFF``,
read only from the error result of a WebSearch call, so a page or a search hit
that quotes it never counts), Angelo remembers it for the connection for six
hours, in this process. The session's
native tools then drop WebSearch, so the next turn relaunches the session
(resumed) without it, and its instructions say native web search is
unavailable (``claude_text.NO_WEB_SEARCH``). After six hours one search is
tried again, so a Console that turns web search back on is heeded. This
applies to every Claude connection, personal API keys included.

Gateway compatibility
---------------------

``team_gateway_probe.py`` (unbilled) launches the installed runtimes exactly as
the team modes do against a local recorder laid out like the gateway and
checks every request against the gateway's allow-list. Results with these
runtime versions:

* **Codex** 0.162.0-alpha.2 (``codex_team``): only
  ``POST /v1/openai/v1/responses`` with ``Authorization: Bearer``, for turns
  and for compaction (``thread/compact/start`` summarizes through
  ``/responses``; ``/responses/compact`` is used only for OpenAI's own
  provider). No ``/models``, no WebSocket (``supports_websockets`` false), no
  file or realtime path. Voice (realtime) stays unavailable on team
  connections.
* **Claude Code** 2.1.293 (``claude_team``, launched by ``claude_session``
  with WebFetch and WebSearch): only ``POST /v1/anthropic/v1/messages?beta=true``
  with ``x-api-key``. That covers the gateway only: Claude Code's non-essential
  traffic goes to ``api.anthropic.com`` directly. By Claude Code's code (not yet
  observed live), a web search is one more request on the gateway path and
  WebFetch's domain check also goes to ``api.anthropic.com`` directly
  (``agent_chat.rst``, "Web and file tools").

Every path is on the allow-list; nothing needs a gateway change.

Live verification
-----------------

``live_team_sign_in.py`` (no provider or gateway model calls; a person clicks
Allow) runs the app's team modules against a real console with the real OS
store and a fresh profile. Against the default console, with the macOS
Keychain, it showed: sign-in (an EdDSA access token whose ``kid`` is
published, ``iss`` the console, ``aud`` angelo-api and angelo-gateway, 600 s);
``providers/available``; a refresh shared by four concurrent callers (one
rotation); two other processes restoring the same Keychain sign-in at once
(both signed in, nothing revoked, the first process adopted their token); the
grant-key refusal without a seat (*You don't have a seat in this Angelo team.
Contact your admin for access.*); sign-out (revoked: a later refresh is
refused; both Keychain items gone). The token answer carried ``policy`` with
all five fields, equal to ``GET /api/orgs/{orgId}/app-policy``, and the app
applied it and kept it for offline use; signing the computer out from Your
devices ended the sign-in at the next renewal with ``error_reason``
``signed_out`` (*This computer was signed out of your Angelo team*), both
Keychain items and the kept policy gone; the next sign-in link carried
``login_hint`` (the ended account) and ``org_hint`` (its organization), and an
Allow on it signed in to that organization. The console's sign-in step filled
in a ``login_hint`` address and ignored malformed hints. Grant-key issue and
gateway calls have not been run live (the test organization had no seat for
the person and no provider keys). Outside the app the script uses certifi
directly, because Blender's Python has no CA roots of its own (see *Trust*
above).

Team gate route
---------------

``eval_live_agent.py --team-mode claude_team|codex_team`` (and
``bench_mcp_vs_angelo.py --angelo-team-mode``) run the live evaluation gate
through the gateway: ``--source-connections-dir`` is a profile dedicated to
the team (no stored connection), where someone signed in to the team **with
the same Angelo build that runs the gate** (a Keychain item belongs to its
app); each trial restores that sign-in in place, waits up to 90 seconds for
the team connection to be usable (grant key included) and binds it. Every
token is billed to the organization's own provider key, and each completed
trial request is also reported to that organization's console as an agent
task (`Agent usage reports`_). An unbilled dry run
against the fake console and a local gateway recorder sent all six tasks of
the default set through each runtime (one grant key and one refresh in all,
every request on the allow-list).

Fake console
------------

``fake_team_console.py`` follows the console's behaviour: the allow
screen's request checks and its redirect with ``iss`` (recording ``org_hint``
and ``login_hint``); single-use 60-second codes whose reuse revokes the grant;
rotating refresh tokens whose reuse revokes the grant, optionally expiring
(``refresh_lifetime``); membership re-checked on refresh; every
``invalid_grant`` a 400 with the console's description and, when
``error_reasons`` is on, its ``error_reason``, a revoked grant's reason mapped
as the console maps it; ``policy`` in token answers when set
(``app_policy`` fills it the way the console does); revoke; grant keys (``generate`` scope, the seat read now, at
most 8 per grant); providers/available, with ``cacheAffinitySecret`` for a
``generate`` token when ``cache_affinity_secret`` is set, and the person's usage (404 to
non-members and other organizations); the app's usage reports
(``fake_usage_reports.py``: the body checked as ``appUsageReportBody`` reads
it, batch ids applied once, the day window, 60 reports an hour with
``Retry-After``; see `Agent usage reports`_); UUID ids and JWT-shaped access
tokens with a published ``kid``. Deliberate differences: the access token's
signature is random bytes (the app never verifies it; the gateway does);
grant-key issue ignores the request body, as the console does, but tests
assert that the app sends JSON; the person's usage is a fixed fixture and
does not include reported tasks; there are no admins, roles beyond
``member``, other rate limits, MCP clients or audit log.

The app also works with a console that sends no ``policy`` or ``error_reason``
and ignores ``org_hint`` and ``login_hint``
(``test_native_team_console_contract.py`` runs each shape both ways).

Not yet
-------

* HTTP proxies for console and gateway requests (corporate networks that only
  allow a proxy can't sign in). See ``doc/angelo/enterprise_policy.rst``.
* A Windows run of the Credential Manager items, the team lock and the policy
  registry reader (``doc/angelo/enterprise_policy.rst``, "What needs a Windows run").

Custom model endpoints
======================

An organization that sends its model use through its own server (LiteLLM,
Portkey, OpenRouter, Azure OpenAI, vLLM, Ollama, LM Studio or an in-house proxy)
describes that server once, and each member uses it with their own key. The app
calls the server directly: no Angelo gateway is in the path, so the server's own
logging, limits and data rules see the traffic as it is, and a server reachable
only from the member's network works. Coding agents only; media generation stays
on the gateway. A server that speaks only OpenAI's Chat Completions is not
supported: no runtime Angelo bundles speaks it.

Configuration
-------------

The description (``custom_endpoints.py``, which parses it and trusts none of its
shape) comes from one of two places:

* the Angelo console: ``customEndpoints`` in the team's ``providers/available``
  answer (``team_reads.custom_endpoints``), read with the account;
* the machine policy: ``CustomEndpoints`` (``enterprise_policy.rst``). When the
  policy sets the key it wins, even when it is empty; the console's are then
  not used. It needs the policy's ``Organization``, and its servers run only for
  that organization's signed-in members; without a usable ``Organization`` they
  are off and the key is reported as a problem.

Each endpoint has an ``id`` (a UUID), a ``name``, a ``baseUrl`` (``https://``,
or plain ``http://`` for a loopback host only; never a user name, password,
query or fragment), its ``formats`` (``openai-responses``: OpenAI's Responses
API and ``gemini``: Google's ``streamGenerateContent``, both on Codex;
``anthropic-messages``: Anthropic's Messages API, on Claude Code), each with its
``path`` under the base URL and the header and scheme that carry the key
(``authorization`` with ``Bearer`` by default; any other header such as
``api-key``, ``x-api-key``, ``x-portkey-api-key`` or ``x-goog-api-key``; scheme
``none`` writes the key alone), its ``models`` (the server's own names in whatever shape the
server uses: any visible ASCII, 1 to 200 characters, so vLLM's served paths,
Ollama's ``name:tag``, ``vendor/model``, Portkey's ``@provider/model`` and Azure's
deployment names all fit, since each is only ever sent as data. Because the
Gemini wire writes the name into its URL path unencoded
(``models/{model}:streamGenerateContent``), a name with ``?``, ``#``, ``%``, ``\``,
a ``.`` or ``..`` path segment or an empty one (``//``, a trailing ``/``) is
refused in every format, and a ``gemini`` name may not start with ``/``; each in one format and optionally mapped to the
Angelo model it is: ``profile``, a model the format's runtime runs), optional
fixed ``extraHeaders`` that carry no secret (printable ASCII values; never a
header that carries a credential on a supported server,
``custom_endpoints.CREDENTIAL_HEADERS``, nor a name with a ``-`` part that holds
``token``, ``secret``, ``auth``, ``passw`` or ``credential`` or is ``key``/``keys``,
alone or after ``api``, ``access``, ``private``, ``secret``, ``auth``,
``subscription`` or ``functions`` (words, so Portkey's ``x-portkey-provider``
stays allowed), nor a value that starts with ``Bearer`` or ``Basic`` and a space;
the console refuses the same. Portkey's ``x-portkey-virtual-key`` is such a
credential header: route with a Portkey config id or ``@provider/model`` model
names instead), and its
``credential`` (`The key`_). An entry that is not usable is left out whole and reported:
AI Providers says how many, and a policy value names ``CustomEndpoints`` among
its problems. Unknown formats are ignored, so a newer console can describe more.

Who can use them: a signed-in team member with a seat and model use, for both
sources (maintainer, 2026-11-12: without the seat rule an organization could run
Angelo on its own server with no team subscription). The connections are listed
whenever someone is signed in; without a seat each says "needs a seat in your
Angelo team", no key is read, fetched or made, and a launch is refused
(``endpoint_connections.account_admits``, the one place that decides it, and
``team_runtime.apply_endpoint_environment``).

The rule applies to what runs, not only to what starts. The seat is the
account's own, re-read with every access token (the console's tokens last 10
minutes, and the account renews one at least with every ``providers/available``
read, every 15 minutes and when a window regains focus, at most every 30
seconds). When the account stops admitting endpoints (a seat removed, model use
withdrawn), what runs on every endpoint connection ends, in the window and in
every worker, whatever its credential (a server that checks no key holds none to
withdraw), and each key leaves the runtimes, as a team connection's grant key
does. A turn already running finishes on the process it started (its chat's copy
of the key is cleared at once, and that process ends with the turn); until then
the chat keeps a redaction-only copy, so what the turn still writes never holds
the key (``activity_rows.redaction_keys``; it is never sent and is forgotten once
the chat is idle with no runtime). A consultation any chat runs on the
connection is cancelled. Nothing more starts: a send, and a prewarmed runtime,
are refused (``endpoint_ui.send_refusal``). A sign-out forgets the keys. While the console
can't be reached (the account ``OFFLINE``), the seat stays valid for
``OFFLINE_GRACE`` (10 minutes, the console's own bound for a seat removal to
apply) after the console issued the last token that confirmed it
(``seat_confirmed_at``), however late the app noticed the console was
unreachable: a token adopted from another Angelo process on the computer
(``team_access_share``) confirms the seat as of its issue, not its adoption; then the connections stop
("Couldn't reach your Angelo team to confirm your seat") until it is reached
again; the person's keys stay in memory for that account meanwhile. They are the organization's connections, not personal ones: the policy's
``AllowPersonalConnections`` set to false leaves them working, and a Team
sign-out ends what runs on them.

Connections and ids
-------------------

Each endpoint becomes one coding connection per format, named
"<endpoint> · OpenAI", "<endpoint> · Gemini" or "<endpoint> · Anthropic", with its own mode
``endpoint_<format>_<endpoint id>`` (``endpoint_connections.mode_for``) and
method ``ENDPOINT``. Like team connections they are virtual: derived at run
time, never written to ``connections.json``, and their ids are UUIDs over the
console, organization, person and mode, so a chat finds its connection again
after a restart or a new sign-in, and another person or organization on the
same computer gets different ones.

``provider_registry.spec_for`` resolves such a mode from the current endpoints
(``endpoint_connections.spec``). Its ``personal`` is the format's own personal
mode (``codex_api``, ``gemini_api`` or ``claude_api``), so request rules and the
runtime follow that mode. The
registry's static mode sets (``CODING_MODES``, ``CUSTOM_PROVIDER_MODES``,
``TEAM_MODES``, ``HTTP_MODES``, ``MODE_BY_CONNECTION``) list only its own modes;
code that must include endpoint modes asks ``is_coding_mode``,
``custom_provider`` or ``organization_mode``. A worker chat (another Blender
process, which has no account) asks Angelo for its own chat's spec over the
relay (``runtime.probe`` ``endpoint_spec``); the spec never holds a key.

An endpoint the organization removed still resolves, to a spec with no models,
so a saved chat on it loads and says why it can't run ("Your organization no
longer offers this model endpoint"), never a crash; the chat chooses another
connection.

The key
-------

``credential`` says where an endpoint's key comes from; its formats share it.
**An organization's own secrets never reach the app** (maintainer, 2026-11-12):
there is no shared organization key, and an entry with any other value
(``org_key`` included) is left out and reported. A later need for one shared key
is for a server of Angelo's near the organization's own, not for the app.

* ``member_key`` (default): each member's own (below).
* ``none``: the server checks no key; nothing is sent.
* ``command``: a program, named only by the machine policy (a console entry with
  it is left out), that prints a short-lived key (an SSO-issued token). Angelo reads
  its argv from the policy again each time it runs it (never from the endpoint it
  holds, which a script could change in place) and runs
  it itself (argv, no shell) with the person's environment less Angelo's own
  variables and every provider credential, outside the runtime's network lock so it
  can reach its identity provider, and runs it again at 80 % of ``refreshSeconds``;
  the new key restarts the runtime between turns, as a renewed team grant key does
  (``endpoint_keys``). On Windows the program must be an absolute ``.exe``
  (``endpoint_keys.windows_program``): a batch file would run through cmd.exe,
  which parses its arguments again, and a bare name would be searched for. Codex's
  own command credential is not used: its program would run inside the network lock.

A member adds their own key in AI Providers ("Your organization's model
servers" ▸ Add key), once per endpoint. It is kept like a
personal API key: in the OS key store (Keychain, Credential Manager or the Linux
keyring; `Saved API keys (OS key stores)`_) through the same worker, under the
endpoint's own key slot (``endpoint_connections.key_identity``: console,
organization, person and endpoint), and read again without a prompt at the next
start. Remember off keeps it in memory for the session.

**Every kept key is bound to the route it was given for** (``endpoint_routes``):
the origin (scheme, host and port), each format's URL (its path), the header and
scheme that carry the key, and the fixed extra headers that route it (a Portkey
``x-portkey-custom-host``, say). A member's saved key is stored with that route,
and any key in memory is dropped when any of them changes, so a changed route, by
an admin or by someone with an admin's account, never receives a key meant for
the old one. A member's key then has to be entered again, the message naming what
changed, the most consequential first: the address ("Your admin changed this
model server's address to <host>"), where it receives requests (the path), how it
receives the key (the header), or its routing headers; a program's key is made
again. A name, model or profile edit keeps the key. Every kind of key reaches
a runtime only through the child's environment, never argv or a file, and is sent
only to the endpoint's host.

The runtime
-----------

The Codex formats run through a process-local
``model_providers`` entry (``endpoint_connections.provider_entry``): the
format's URL, ``wire_api`` ``responses`` or ``gemini`` (the Gemini wire needs the
pinned runtime that declares it, as the Gemini API connection does),
``requires_openai_auth = false``, ``supports_websockets = false``, no request
compression, the key by ``env_key`` for ``Authorization: Bearer`` and by
``env_http_headers`` for any other header or scheme, the fixed headers as
``http_headers``, and the wire's silent-stream rules (see "Silent model
streams"). Web search is off: Codex's is a hosted
OpenAI tool that a server may not pass through. Voice is refused.

``anthropic-messages`` runs on Claude Code with ``ANTHROPIC_BASE_URL`` set to the
format's URL (Claude Code adds ``/v1/messages``) and the key in Claude Code's own
variable for its header: ``ANTHROPIC_AUTH_TOKEN`` for ``Authorization: Bearer``,
``ANTHROPIC_API_KEY`` for ``x-api-key`` without a scheme, and any other header in
``ANTHROPIC_CUSTOM_HEADERS`` beside the fixed ones
(``endpoint_connections.claude_environment``). Claude Code needs one of its two
variables to start, so a key carried elsewhere, or no key, leaves a placeholder
that is never a secret in ``ANTHROPIC_API_KEY``. WebSearch and WebFetch are off
(the network lock would refuse them). An unmapped model still gets Claude Code's
``--effort``, which every Claude launch carries.

Claude Code knows a model's context window only by its Anthropic name, and
assumes 200K tokens for a name it doesn't know, compacting a 1M-token model's
conversation five times too early. So each mapped Claude model reaches Claude
Code as a ``modelOverrides`` setting from its Anthropic name to the server's
name (``endpoint_connections.claude_model_overrides``, Claude Code's documented
way to "correct the window for a gateway or custom model ID"); Claude Code then
treats the server's name as that model. A worker's launch carries the overrides
Angelo derives from the chat's own endpoint, never a list the worker sent.
Unmapped models, and the server's default when no model is chosen, keep the
200K assumption: Claude Code 2.1.323 and later assume 1M for a name they
don't know, so a smaller server model would fill and fail every turn, and
such a launch's ``--settings`` sets ``CLAUDE_CODE_DISABLE_1M_CONTEXT=1``
(``endpoint_connections.claude_window_unknown``; a worker's launch gets the
same rule from the chat's endpoint). A mapped or real Claude name keeps its
own window: Claude Code's aliases and any Anthropic model ID (``claude-``
followed by a Claude family, such as ``claude-opus-4-8``), whether or not
Angelo prices it, and any name with the ``[1m]`` suffix
(``endpoint_connections.claude_code_places``).

The child reaches the endpoint's host only (``team_network.apply`` with that
host; every other connection is refused). The host names one server for every
resolver (``custom_endpoints.hostname``, as the console's schema): an IP literal
in canonical form (a dotted quad of four decimal parts without leading zeros, or
IPv6 without a zone ID such as ``%eth0``), or a DNS name of LDH labels (letters,
digits and hyphens; an underscore is invalid) whose last label does not begin
with a digit, since some resolver reads such a name (``127.1``, ``0x7f.1``,
``010.0.0.1``, ``example.1e3``) as an address. An internationalized name is
written in its punycode ``xn--`` form (``xn--bcher-kva.example``, not
``bücher.example``). One property of the
runtimes' ``NO_PROXY`` to know: an entry also matches that host's subdomains
(``llm.corp`` lets ``a.llm.corp`` through too), and a single-label host
(``litellm``) is matched as written; an organization whose model server sits
beside other services under its name gives it a host of its own. The policy's ``ExtraCACertificates``
reach Codex as ``CODEX_CA_CERTIFICATE``, which Codex adds to the system's roots,
so an internal server signed by the organization's own authority is trusted.

Model profiles
--------------

A model mapped to an Angelo model inherits that model's efforts, image input and
context window from the registry, and Codex gets that model's own catalog entry
under the server's name (``endpoint_catalog``: copied from the runtime's catalog
for the profile's own wire, ``codex debug models --bundled`` for Responses and
the Gemini wire's own listing for a Gemini model, and passed as
``model_catalog_json``), so its requests take the same form, tool-output budget
and context as the model itself. An explicit catalog replaces Codex's built-in
one for the format's wire, so the written catalog also carries that wire's own
entries after Angelo's: a server model named as the runtime names one keeps
what it had without a catalog. A listing runs offline from an empty CODEX_HOME
and folder of its own (nobody's configuration reaches it); a failed listing is
logged once and tried again at a launch 30 seconds or more later, a successful
one is kept for the runtime's life, and concurrent launches share one listing
and never one temporary file. An unmapped model is offered, labelled "not rated by Angelo" in the model picker
(``endpoint_connections.MODEL_UNRATED``: Angelo has not measured its reliability; not "untested", which beside Test
connection reads as "the test didn't run"); it
has no effort control, and its turns send no reasoning level (the server's
default applies), and Codex uses its generic metadata. Image input on an
endpoint model follows its explicit ``images`` flag when declared, else its
mapped profile's ``images`` capability, and otherwise defaults to allowed so
unmapped multimodal models are never clipped. A format whose every model
maps to an OpenAI model gets the OpenAI request features (deferred tools, typed
plans); any other gets the function-calling form every Responses server accepts,
since a server may translate other models. Mapping a name to an OpenAI model
therefore says the server passes OpenAI's Responses API through unchanged.

Test connection
---------------

AI Providers' Test connection (and the key sheet's) says that it sends a few
short requests to the organization's server with the member's key, and runs only
when pressed (``endpoint_check``): per format, the server's model list when it
has one (which configured names it lacks; a list naming none of them, empty or a
pass-through route's own provider names, is said once in neutral words and left
to the tool check, never warned about model by model); one streamed request with one tool in
the shape the model gets it in a chat, for each shape the format's models use
(``endpoint_check_tools``), and the call with its result sent back as after every
tool a chat runs; the ``prompt_cache_key`` when the server echoes it; and a longer
streamed reply whose pieces' arrival times show whether the server buffers
streamed replies (a reply too short or fast to tell is reported as such, never
as a pass). A refused key is named as the key's problem whatever status carries
it (some servers answer a missing key with HTTP 500), with the server's own
message and the key removed. Requests go straight to the host, without a proxy
or redirects.

The tool shape follows the mapped model's entry in the agent runtime's bundled
catalog (``endpoint_catalog``). A code-mode model (``tool_mode`` ``code_mode*``,
as gpt-6.1-sol) reaches every Angelo tool only through one freeform ``custom``
tool (``exec``, with a grammar), and a Responses Lite model receives its tools
in an ``additional_tools`` input item (role ``developer``), so the check sends
exactly that: a server that
drops or rewrites custom tools, or their ``custom_tool_call`` and
``custom_tool_call_output`` items, leaves such a model no way to call Angelo,
and the check says so in words an admin can act on (``CUSTOM_DROPPED``,
``CUSTOM_REFUSED``). Unmapped models, Gemini and Messages get one function tool.
A server that refuses a tool's result is an error in every shape
(``RESULT_REFUSED``): no chat can continue after a tool runs. Each request keeps the
tool layout the runtime itself sends, held to the layouts recorded from the
pinned runtime (``test_native_endpoint_tool_layouts.py``; ``releasing.rst``,
"Agent runtime"). One limit: the check doesn't send Claude Code's beta headers
(Angelo ships the latest Claude Code, whose ``anthropic-beta`` values change with
its version), so a proxy that refuses unknown ``anthropic-beta`` values can pass
the check and still fail chats. The stand-in proxy
runs prove each shape end to end: Codex's own ``exec`` call through the proxy
and the result back, recording what reached the provider.

Validation
----------

``test_native_custom_endpoints.py``: the parser, the policy key and the console
answer, modes, specs and records, a removed endpoint, a worker's spec, the
launch (entry, key only in the environment, the network lock, the catalog, no
process-wide effort, other headers and schemes, the policy's roots), an
untested model's turn, the chat's team-access answer, and the check against a
local fake server. ``test_native_endpoint_usage_reports.py``: the usage entries
of endpoint requests, their batches and the console's accepted shape.
``test_blender_custom_endpoints.py`` (GUI) drives the real app: the server
listed from the console, the key sheet and Test connection against a local fake
server, the ready connection with its untested model, the seat removed and given
back, and sign-out forgetting the key. A stand-in LiteLLM (and a second server
type) through the built app is described in the coordinator's harness notes.

The saved key goes through the same key store as personal API keys (`Saved API
keys (OS key stores)`_); only its value differs (the key with its origin, as JSON). No suite
reaches a real key store with it: every in-app suite runs with
``ANGELO_DISABLE_KEYCHAIN=1``, which ``provider_isolation`` requires. The
real stores are reached only by opt-in LIVE host drivers
(``ANGELO_QA_LIVE_KEYCHAIN=1``, ``--allow-live``): ``test_blender_keychain_live.py``
on macOS, and on Windows ``test_blender_credential_manager_live.py``, which
round-trips an endpoint key's saved value under test-only targets, checks that
another person's, organization's and profile's slots read nothing, that a value
over 2560 bytes is refused without an item, and that the built app reads and
deletes the item, and leaves nothing behind. It needs a signed-in desktop
session. By hand on Windows, with a throwaway profile, a test team and a
fixture key (never a real one):

1. Save: AI Providers, the server's **Add key**, the fixture key with Remember
   on, **Save**. Control Panel > Credential Manager > Windows Credentials lists
   a generic ``Angelo API key:<connection id>@<profile>`` item whose comment
   names an organization endpoint key.
2. Read: quit and start Angelo, sign in to the team. The server reads
   "Available in chat" without asking for the key.
3. Forget: the key sheet's **Remove key** removes the item, and Credential
   Manager no longer lists it. (Signing out forgets the key in memory only: the
   item stays for that person's next sign-in, so remove it before signing out.)

Windows stores at most 2560 bytes per item: a key longer than about 2500 bytes
(with its origin) works for the session but is not remembered, as for a
personal key above that size.

Not yet: endpoints without a team seat (never, by the maintainer's ruling for
organizations; a person's own server is `Personal model servers`_), and OpenAI's
Chat Completions format.

Personal model servers
======================

Since 2.2.0 anyone can point Angelo's agent at a model server on their own
computer or network (Ollama, LM Studio, vLLM, llama.cpp's server, or any server
that speaks OpenAI's Responses API or Anthropic's Messages API), with no team,
no seat and, when the server checks none, no key. It is a custom endpoint the
person describes themself (phase 3 of the custom-endpoints design), so it runs
on the same machinery: the Codex or Claude Code runtime, the network lock to the
server's host alone, the "not rated by Angelo" model label and Test connection.

Adding a model server
---------------------

AI Providers ▸ **Your model servers** (``providers_page_personal``), below the
coding connections. **Add** opens the sheet (``personal_endpoint_sheet``):

* **Address**, with a chip for each usual server's default on this computer
  (Ollama ``http://localhost:11434``, LM Studio ``http://localhost:1234``, vLLM
  ``http://localhost:8000``, llama.cpp ``http://localhost:8080``); the chip whose
  address is typed is drawn selected (the card kit's ``selected`` style). The server's
  root or its ``/v1`` address are both taken (``personal_endpoints.root_url``).
* **Key (optional)**, only for a server that asks for one (vLLM's ``--api-key``,
  LM Studio with authentication on). It is kept like an API key: in the OS key
  store under the endpoint's own slot (``endpoint_connections.personal_key_identity``)
  with the route it was given for (``endpoint_routes``), never in a file.
* **Find models** reads the server's ``/v1/models`` off the main thread
  (``endpoint_discovery``) and lists every model it names, in its order; the first
  is ticked, and the person ticks any others. Angelo picks none by its name. When
  ``/v1/models`` advertises image-input modalities (``endpoint_capabilities``:
  ``architecture.input_modalities``, ``input_modalities``, ``modalities``,
  ``capabilities``), Angelo records each model's image capability on add; models
  whose server doesn't advertise modalities still allow image input by default so
  vision-capable local models are never blocked.
* **Agent runtime**: Codex over the Responses API (``/v1/responses``), or Claude
  Code over the Messages API (``/v1/messages``).
* **Name (optional)**: the usual server's name at its default address, else the
  address's host and port.

**Add server** stores it and runs Test connection at once. Each server's row
shows its address, runtime, models (each "not rated by Angelo": no Angelo model
profile is claimed for a server's own model), whether it is available in the
chat, and its last test in one line: a failed test names its first problem
briefly ("Context too short: 4,096 of 65,536 tokens", ``endpoint_sheet.summary``)
and points to Manage…, which holds the findings and what to change. The row's
status dot is amber while a test found a problem, never the ready teal. Text that
would wrap beside the row's chip and buttons goes under them at the row's full
width (``providers_page_layout``, every section's rows). **Test connection** runs
it again and **Manage…** opens the sheet for it: what it is, the test's findings,
a new key (a server added with one), Test connection, and **Remove** on the
footer's left in the destructive style, which asks once more. Removing ends what
runs on it and erases its saved key; the server itself is not touched.

While a policy keeps personal connections off (AllowPersonalConnections, or a
required team sign-in), the section stays in its place with its title and the
policy's own sentence under a lock (``providers_page_personal.locked``); the
page's managed notice names the policy too.

Only the person's own click adds a server, gives it a key or removes one
(``angelo.personal_endpoint`` is a grant operator; ``personal_endpoint_ui.add``,
``set_key`` and ``remove`` are entries that refuse agent code): an agent script
could otherwise send the chat's requests to a server of its choosing.

Rules for personal servers
--------------------------

* **Own network only.** The host is this computer or the person's own network
  (``custom_endpoints.own_network``): loopback, the private ranges (RFC 1918,
  IPv6 unique local), link-local, the shared range ``100.64.0.0/10`` that overlay
  networks such as Tailscale use, and the names ``localhost``, ``*.localhost``,
  ``*.local`` (mDNS) and ``*.home.arpa``. Plain ``http://`` is allowed there. A
  server on the internet, or a name an organization's DNS gives a server
  (``llm.corp``), is refused: an organization offers its servers as its own
  endpoints, where its seats apply (maintainer, 2026-11-12). This keeps that rule
  from being sidestepped by calling an organization's server personal; it does
  not prove where a private address leads.
* **Names are looked up on every connection** (``endpoint_pin``, maintainer
  2026-11-26). A name passes only while every address it resolves to is on the
  person's own network, so DNS can neither turn an allowed name into an internet
  server after it was added nor admit a public name. Find models and Test
  connection look the name up for each connection and dial the address they
  checked (HTTPS still checks the certificate against the name). A chat's
  runtime gets the server at launch: a plain ``http://`` network name becomes
  the first checked address that accepts a connection, so the runtime looks
  nothing up itself; ``localhost`` stays (this computer by definition, never
  asked of a DNS server, so the runtime keeps its own choice of IPv4 or IPv6);
  an ``https://`` name stays too, because its certificate is checked against
  the name and no public certificate authority issues certificates for these
  names. A name that is not found, or that points outside the person's network,
  is refused with what it points to. One launch looks the server up once
  (``endpoint_pin.one_launch``): the URL a runtime is sent to and the host its
  network fence (``NO_PROXY``) admits come from that one answer, because a name
  with several addresses can answer in another order on the next lookup. Codex's
  provider entry is refused if built outside a launch.
* **What this rule does not do.** It judges addresses, not who runs the server:
  an organization's internal server or proxy at a private address (``10.x``,
  say) passes as a personal server. A server the person rents on the internet,
  such as a cloud GPU reached over ``https://``, is refused, however it is
  named; it can be added by an organization as its endpoint.
* **The person's own key or none** (credential ``member_key`` or ``none``); never
  a command.
* **No team, no seat.** A personal endpoint's mode is
  ``endpoint_personal_<format>_<endpoint id>`` (``endpoint_connections.is_personal``
  reads it from the mode alone, in a worker too). It is a personal connection:
  ``provider_registry.organization_mode`` is false for it, so the policy's
  ``AllowPersonalConnections`` off hides the section and its connections, refuses
  every launch on them (``team_runtime.apply_policy``,
  ``apply_endpoint_environment``) and ends what runs on them
  (``endpoint_ui.withdraw_connection``), as for every personal connection; a Team
  sign-out does not touch them.
* **Never the organization's to count.** Requests on a personal endpoint are left
  out of the team usage reports (``team_usage_reports.endpoint_entry``).
* **Every agent request goes to that server.** The chat's runtime reaches only the
  server's host (``team_network``); web search and WebFetch are off, as on every
  custom endpoint.

Where personal servers are kept
-------------------------------

``personal_endpoints.json`` beside ``connections.json`` in the person's own
connection folder (``personal_endpoints``), as a list of endpoint descriptions in
the console's shape (``custom_endpoints.endpoint`` with source ``personal``). Not
in ``connections.json``: an older build that saves that file keeps only the modes
it knows and would drop these. Changes re-read the file under its own lock and
replace it whole, so two windows never undo each other's; an entry this build
can't use (a newer build's) is kept as it is; a file that can't be read is never
written over, and a damaged one is set aside first (``kept_state``). Each
connection's id is a UUID over its mode, so a chat finds its server again after a
restart. A chat on a removed server says so ("This model server was removed from
AI Providers").

The context check
-----------------

Test connection runs the same check as an organization's endpoint (`Test connection`_): the model
list, a tool call and its result in the shape the chat sends, and streaming. It
adds one more, the **context check** (``endpoint_check_context``), run only for a
person's own server, where its long request costs nothing.

Angelo's first request already carries the runtime's instructions and every
tool, and later requests are longer. A server serving a model with a shorter
context does not always refuse such a request: Ollama, for one, keeps the end of
the prompt within the model's ``num_ctx``, so the model never sees the
instructions or the tools, and the chat fails in ways that look like the model's.
Nothing says so except the server's own count of the tokens it read. So the check
sends three requests that differ only in length. Two short ones, which every
server keeps whole, give the server's own count for the instruction and for each
added line; the third, with its reply, fills a context of
``personal_endpoint_ui.CONTEXT_TOKENS`` by that count (lines counted at the upper
bound of the per-line estimate), so a server whose context is exactly that long
passes. A count short of the prediction (below ``KEPT_SHARE``) means the server cut
it: the finding says how much it kept and where each usual server sets a model's
context length. A refused request is reported with its size and the server's
message; no counts at all is said as such. All three name the size to set and
where (Ollama ``OLLAMA_CONTEXT_LENGTH`` or ``num_ctx``, LM Studio's Context
Length when it loads the model, vLLM ``--max-model-len``). Each reply is cut at a
few tokens.

The common local servers say the window themselves, so before the long request,
which a model on one computer reads for minutes, the check asks
(``endpoint_check_window``), once the first short request has loaded the model:
Ollama's ``/api/ps`` (each loaded model's ``context_length``) and ``/api/show``
(the model's own maximum), LM Studio's ``/api/v0/models``
(``loaded_context_length``, ``max_context_length``), llama.cpp's ``/props`` (one
request slot's ``n_ctx``) and vLLM's model list (``max_model_len``). A model whose
own maximum is shorter than the size is named as such, with "choose a model with a
longer context", since no server setting lengthens it; a served window that is too
short gets the size and where to set it; one long enough passes. The long request
is then never sent, which also answers servers that report no token counts (LM
Studio's Messages API). A server that answers none of these, or in another shape,
is measured as above; each question has a 5-second limit and fails quietly. Model
names compare as Ollama reads them: a name without a tag is ``name:latest``, in
the model list check too.

While the check runs, the sheet names its step and how long that step has run
(``endpoint_check.run``'s ``progress``; the long request's step says it can take
several minutes on one computer). The report (``endpoint_sheet.draw_findings``,
shared with an organization's endpoint sheet) groups findings under each format's
name as people know it ("OpenAI-compatible API", "Anthropic-compatible API",
"Gemini API": ``endpoint_check.FORMAT_LABELS``), each line without the
``{format}:`` prefix (``finding_line`` takes it off wherever a translation puts
it); problems first with a coral cross, then notes with an amber mark; what
passed folds behind "Passed checks (N)". Token counts are shown in the interface
language's digit groups (``ui_text.grouped``: 65,536, 65.536, 65 536).

A reply that is only a tool call written as text (a small model writing the call
it meant as JSON, often in a code fence or a chat template's tag, while its server
parses no call) runs nothing, and the chat would show the JSON as the answer. At
the turn's end the chat adds an amber card under it saying so and what to try
(``tool_text_notice``, ``turn_end.end_turn_calls``). It is the reply's shape that
counts, never its wording: the whole reply parses as one call or a list of calls,
each naming a tool with its arguments or parameters. The card is person-only (no
model, handoff or external app reads it), and is not added when the person
stopped the turn.

The chat's runtime is told the same size as the model's window
(``endpoint_connections.PERSONAL_CONTEXT``): Codex as ``model_context_window``,
Claude Code as ``CLAUDE_CODE_MAX_CONTEXT_TOKENS``. A local model's name says
nothing of the window its server gives it, and each runtime's guess for a name
it doesn't know (Codex 272K tokens, Claude Code 200K) is far past a local
server's default, so without it neither would compact a long conversation
before the server cut or refused it.

Measured on real servers
------------------------

The windows are 65,536 tokens for Codex (the OpenAI formats) and 131,072 for
Claude Code (Anthropic Messages), each the next standard window above what was
measured on 2026-11-26 (Ollama 0.40.16 and LM Studio 0.4.28 on an M4 Pro Mac,
qwen3:8b, the live evaluation's default six tasks):

* Servers count the same request differently. Codex's first request was 19,525
  tokens by Ollama's count and 32,965 by LM Studio's (each renders the tools
  through its own chat template); six tasks added about 3K. At a 32,768 window
  LM Studio refused every request (0 of 18 tasks).
* Claude Code's first request is about 35K tokens (``performance.rst``, "Fixed
  opening of a new chat"), and Claude Code keeps room for its reply before it
  compacts. At 32,768 it compacted the conversation after almost every turn and
  finished none of 12 tasks (its one pass made the staged preview's move live).
* Servers start below these windows: Ollama sizes a model's context from free
  GPU memory (32,768 on that Mac; ``OLLAMA_CONTEXT_LENGTH``, or ``PARAMETER
  num_ctx`` in a Modelfile, sets it), and LM Studio uses the context length a
  model is loaded with. At its default load LM Studio reported no token counts
  on either API, and its Anthropic Messages API reported none at any load, so
  there the check can only warn and say what to set; loaded with a context
  length, its OpenAI API reported them. A model's own maximum also caps the
  window: qwen3:8b's is 40,960, too short for either, so it cannot pass Test
  connection.
* Small models drive the tools unevenly. With Codex on Ollama (32,768 window, 3
  trials) qwen3:8b passed 6 of 18 tasks: the read-only question and the cube
  every time; the scale, bevel, material and staged preview never (it made the
  preview's move live, which the preview task fails: ``performance.rst``). In
  each miss it judged from the top-level tool names that the capability did not
  exist, never opened the native program's action catalog, and declined the
  script tool.
* The context check took 204-215 s for a 32,768-token check on qwen3:8b, almost
  all of it the server reading the long request; a larger window takes longer.
* A held-out model at these windows (Llama 3.2 3B, the same Mac, 2026-11-26/27;
  Codex at 65,536 with 3 trials per server, Claude Code at 131,072 with 1 trial
  per server, a count fixed before any result, so those two are capability
  checks, not rates). Test connection's tool, result and streaming checks passed
  on both servers. Measuring the context before the server's own answer
  (``endpoint_check_window``) took 304 s (Ollama) and 299 s (LM Studio) at
  65,536 and passed; at 131,072 Ollama's long request ran past 600 s and was
  reported too slow, and LM Studio's Messages API gave no counts (a warning).
  Read from the server, the same windows answer in seconds. Test connection also
reads each model's server-reported image-input capability from those same APIs
(``endpoint_capabilities``: ``/v1/models`` modalities, llama.cpp and Strata
``/props`` ``modalities.vision``, LM Studio ``/api/v1/models``
``capabilities.vision`` and ``/api/v0/models`` ``type``, and Ollama
``/api/show`` ``capabilities``), reports whether each model accepts images or is
text-only, and refreshes open chats if a server's live vision state changed. Each
listed model also exposes a manual **Vision (image input)** override toggle in the
endpoint's Manage sheet (``personal_endpoint_ui.set_model_images``, gated by
``grant_guard``) so models on servers that omit or misreport vision metadata can be
enabled or disabled per model without affecting automatic probing of other models. Tasks: Codex on
  Ollama 1 of 18 (the model wrote its tool calls as JSON text with tool names of
  its own, which the server did not parse as calls: ``tool_text_notice``), Codex
  on LM Studio 3 of 18 (LM Studio parsed the calls; most were invalid), Claude
  Code on Ollama 1 of 6 (no tool calls) and on LM Studio 0 of 6 (each turn failed
  Claude Code's structured plan five times).

Validating personal servers
---------------------------

``test_native_personal_endpoints.py``: the own-network rules and their edges, the
personal credentials, modes, admission without a seat, specs, records, the policy,
the Codex and Claude Code launches, usage reports, the file (round trip, a newer
build's entry kept, a damaged file set aside, an unreadable one never written
over, the limit), discovery and the context check against local fake servers, and
``personal_endpoint_ui`` with a stand-in key store. ``test_native_personal_endpoint_window.py``:
each server's own window answer, what the context check concludes from it without
the long request, the fallback to measuring, and Ollama's implied ``:latest`` tag.
``test_native_personal_endpoint_report.py``: digit groups per language, a finding's line without its format in
either text direction, the report's order and folded passes, a row's one-line problem, the locked section.
``test_native_tool_text_notice.py``: the written-call shapes and the answers that aren't, the card's place and
audience, its wiring; ``test_blender_tool_text_notice_gui.py`` (GUI) draws the card in English, Arabic and a narrow
chat. ``test_blender_personal_endpoints.py`` (GUI) drives the real app with no team: the
empty section, a script's Add refused, the person's Add, Find models where nothing
listens and then on a server, Add server, the running test naming its step, every
check passing on one fake server and, on another that reports a short window
Ollama's way, the short window named with no long request sent, every sheet control
in the keyboard order, the sheet in Arabic and at a large UI scale, the row's
one-line problem and amber dot, the "not rated by Angelo" label, the policy's lock
in the section's place and restoring them, and Remove; each page capture frames
the section.

Coding API adapters
===================

These adapters use the official Codex app-server and the Responses wire format.
There is no protocol conversion, local proxy, OAuth token extraction or custom
model/tool agent loop, with one exception, waived by the maintainer on
2026-11-12 for Gemini only: Angelo's bundled Codex runtime may contain one
native client for Google's documented Gemini API (v1beta ``generateContent`` /
``streamGenerateContent`` at ``generativelanguage.googleapis.com``), selected by
``wire_api = "gemini"``, which translates Codex's own turn model to that official
API inside the runtime process, as Codex already does for the Responses API.
Google serves Gemini over that API and an OpenAI Chat Completions layer only,
not the Responses API, so no unmodified runtime can run it (`Gemini 4 Carbon`_).
Everything else in the rule still holds:

* no local proxy and no extra process;
* API keys only, with no OAuth or Gemini CLI token use;
* Codex's agent loop, tools, approvals and receipts unchanged, with no custom loop;
* Gemini runs only on the bundled runtime: the person's own Codex is refused for
  it (``runtime_launch.codex_command``), and a release build already refuses an
  ``ANGELO_AGENT_RUNTIME`` override (development builds use one to test a new
  runtime);
* the patch is carried on every Codex rebase, checked by the release check (the
  ``gemini`` entry of ``agent_runtime.json`` ``wire_apis``: ``codex debug models``
  with a provider on that wire, offline), and offered upstream
  (openai/codex#34459). Config overrides are process-local; keys are in explicit
child environment variables, never CLI arguments or config files. Each account
uses its own CODEX_HOME. OpenAI account/login RPCs and OpenAI's model catalog are
not used for these providers. Team Codex connections (`Team account and team
connections`_) use the same adapter: their ``model_providers`` entry's base URL
is the provider's route on the organization's Angelo gateway and its key, a
grant key, is in ``ANGELO_TEAM_GRANT_KEY``.

===================== ============================= ======================================================
Connection            Admitted models               Official base URL
===================== ============================= ======================================================
Grok API              grok-4.7, grok-4.6            https://api.x.ai/v1
MiniMax API           MiniMax-M4                    https://api.minimax.io/v1
MiniMax M Plan        MiniMax-M4                    https://api.minimax.io/v1
Kimi API              kimi-k3.1-pro, kimi-k3        https://api.moonshot.ai/v1
Kimi Code             k3.1-pro, k3                  https://api.kimi.ai/coding/v1
DeepSeek API          deepseek-flash,               https://api.deepseek.com/v1
                      deepseek-v4-pro
Qwen API              qwen4-max, qwen4-35b-a3b      https://dashscope-intl.aliyuncs.com/compatible-mode/v1
===================== ============================= ======================================================

GET /models checks the supplied key without inference. Only compatible admitted
IDs returned by that key's catalog are selectable. The registry is deliberately
conservative; future models require explicit capability admission, not guessing
from their names. Grok 4.7 (``grok-4.7``) is Grok's default model while Grok
4.6 remains selectable; Kimi K3.1 (``kimi-k3.1-pro`` on Kimi API, ``k3.1-pro``
on Kimi Code) is Kimi's default model while Kimi K3 (``kimi-k3`` / ``k3``)
remains selectable (the ``-highspeed`` variants are not added). ``MiniMax-M4`` is the sole selectable MiniMax model on Angelo's own MiniMax
connections; saved ``MiniMax-M3`` connection defaults and chat pins on Angelo's
MiniMax connections (``minimax_api``, ``minimax_plan``, ``minimax_team``)
migrate transparently to ``MiniMax-M4``. Custom and organization endpoints
never have their wire IDs rewritten (a literal ``MiniMax-M3`` served by an
organization endpoint stays ``MiniMax-M3`` across selection and reload).

Reasoning: Grok 4.7 and 4.6 offer ``low``/``medium``/``high``/``xhigh``
(``none`` returns HTTP 400); Kimi K3.1 and K3 offer ``low``/``high``/``max``
(always-on thinking; disabling thinking returns HTTP 400 on K3.1); MiniMax M4
offers ``low``/``medium``/``high``/``xhigh``/``max`` (always-on adaptive
thinking; ``none`` returns HTTP 400; vendor default ``max``, Angelo default
``high``); DeepSeek Flash (default, native image input) and DeepSeek V4 Pro
(text-only, ``images=False``) offer ``none``/``low``/``high``/``max`` across
1,048,576 tokens (legacy ``deepseek-chat`` and ``deepseek-reasoner`` retired
2026-07-24 are not admitted); Qwen4 Max (default) and Qwen4 35B A3B (Alibaba
Cloud Model Studio international Singapore endpoint,
``https://dashscope-intl.aliyuncs.com/compatible-mode/v1`` — known limit:
mainland China ``aliyun.com`` keys are not accepted by this endpoint) offer
``low``/``high``/``xhigh``
(``none`` omitted) with native image input across 1,000,000 tokens. All of
these context windows are supplied through a process-local Codex model catalog
(``endpoint_catalog``, ``model_catalog_json``) with both ``context_window`` and
``max_context_window`` set and Codex's default ``bytes`` (10,000) tool-output
truncation policy preserved so Codex does not clamp them to its 272K fallback
maximum.

Flat-rate coding plans (``minimax_plan`` and ``kimi_code_plan``) use the
``plan_terms`` mechanism (``provider_registry.py``): each keeps its own key
field and child environment variable (``ANGELO_MINIMAX_PLAN_KEY``,
``ANGELO_KIMI_CODE_KEY``), separate from pay-per-token API keys, shows its
usage-terms note in AI Providers, displays usage as a plan rather than an API
dollar estimate (``usage_view``), and is refused by the automated measurement
harness.

* **MiniMax M Plan** (``minimax_plan``): uses the same Responses API endpoint
  (``https://api.minimax.io/v1``) and ``MiniMax-M4`` model as MiniMax API, with
  a dedicated M Plan subscription key (``sk-cp-…``) issued from Plan Details
  (``https://platform.minimax.io/console/plan``; not interchangeable with
  pay-as-you-go ``sk-api-…`` keys). Angelo verifies both the ``sk-cp-`` prefix
  and active plan entitlement via non-billable ``GET /v1/token_plan/remains``
  (requiring documented ``base_resp.status_code == 0`` and active positive plan
  quota, or model entry when quota counts are omitted) before marking the
  connection ready or labelling usage as included. In the other direction,
  ``minimax_api`` rejects ``sk-cp-`` plan keys (both newly entered and restored
  from the OS key store) and directs the person to Subscription. Known limit:
  built-in MiniMax routes enforce the documented overseas ``api.minimax.io/v1``
  key prefixes (``sk-cp-`` for M Plan vs non-``sk-cp-`` for API) and do not
  target mainland-China ``api.minimaxi.com`` accounts. Any change to the
  connection form's effective group, provider, or method clears the entered key
  (and clicking the already-selected group is a no-op) so a key entered for one
  route is never sent to another. Designed for individual, interactive
  developer use against the subscriber's M Plan quota.
* **Kimi Code** (``kimi_code_plan``): runs on the Codex runtime because Kimi
  Code natively supports the OpenAI Responses API at
  ``https://api.kimi.ai/coding/v1`` (**overseas Kimi Code accounts only**;
  known limit: mainland-China ``https://api.kimi.com/coding/v1`` accounts are
  not served by the built-in route) with Bearer ``env_key`` authentication and
  ``web_search = "live"``, avoiding protocol conversion or a second runtime
  adapter. Keys come from the Kimi Code Console
  (``https://www.kimi.ai/code/console``) and are separate from Moonshot
  pay-per-token API keys. Context windows follow Kimi Code's verified
  membership limits (``GET /coding/v1/usages``): ``262,144`` on Plus and
  Moderato (and by default whenever the tier is unknown), and ``1,048,576`` on
  Pro / Allegretto and above. Cold launches (both local chats and hosted
  workers) use the credential-scoped probe result; warm turns read the latest
  credential-scoped verified limits (from Check Connection or a bounded
  background refresh at most once per 60 s) without blocking ``turn/start`` on
  ``/models`` or ``/usages``. A failed or unknown refresh keeps the last
  verified limit and never closes a usable runtime (known limit: a tier change
  discovered via background refresh applies on the next turn after the refresh
  completes, or immediately on the next turn after Check Connection).

Grok, Kimi API and Kimi Code enable native web search. MiniMax search isn't enabled through this
adapter. Voice remains restricted to supported OpenAI/Codex modes. Fast is not
advertised for these providers, whose native tier mapping is not validated,
even where the API documents a paid priority tier. No unsupported microphone/Fast
control can silently bill another connection.

Native shell, files, image tools, hooks, apps/plugins, computer use, persisted
goals and native multi-agent v1/v2 tools are disabled. Only Angelo's host-approved
Blender/file tools and bounded, usage-approved collaborator tool can act on the
document. The actual runtime request was inspected to confirm the multi-agent
namespace and raw file/image tools are absent; configuration intent alone is
not evidence of this boundary. Native clarification requests are rejected
(there is no host handler for them); ordinary chat questions are supported.

Gemini 4 Carbon
===============

Google's ``gemini-4-carbon`` and ``gemini-4-neon`` (`Gemini 4 Neon`_) are the
Gemini coding models Angelo offers (``provider_registry.SPECS["gemini_api"]``;
maintainer 2026-11-23): connection type *Gemini API*, a Google AI Studio key.
Carbon is the connection's default, with efforts low, medium and high (Carbon's
thinking cannot be turned off), **medium** by default, its 1,048,576-token
window shared by input, thinking and output. No other Gemini model is listed
(Argon stays out), whatever the key's catalog holds; the connection check reads
that catalog (``GET /v1beta/models?pageSize=1000`` with the ``x-goog-api-key``
header, no inference) and admits only Carbon and Neon, the ones it lists.

Google serves Gemini over its own ``generateContent`` API and an OpenAI-style
Chat Completions layer, not the Responses API the other coding connections use
(checked 2026-11-12, AI Studio and Vertex AI). The connection therefore runs on
a wire that only Angelo's agent runtime provides (``wire_api = "gemini"`` in its
``model_providers`` entry). It is offered only while the pinned runtime declares
that wire (the ``gemini`` entry of ``agent_runtime.json`` ``wire_apis``;
``agent_runtime.supports_wire``, ``provider_registry.available``), so no build lists a connection its runtime
would fail on, and ``runtime_launch.codex_command`` refuses to start it on the
person's own Codex. Its provider entry carries the Gemini wire's rules for a
silent stream (see "Silent model streams"). Angelo's Codex
opening carries no date, time or per-chat path (``runtime_launch``), so Gemini's
implicit prefix cache can reuse it across chats. There is no team route yet:
the gateway's ``google`` routes admit the image paths only.

Prices in ``model_profiles`` are Google's standard rates (from 2026-12-01; the
introductory rates through 2026-11-30 are half).

Gemini 4 Neon
-------------

``gemini-4-neon`` runs on the same connection, key, wire and runtime as Carbon:
Google documents the same Gemini 4 API with no request schema changes (thought
signatures returned unchanged), paid tier only (checked 2026-11-23,
aistudio.google.com/docs/whats-new-gemini-4-neon and /docs/models). It is
listed after Carbon, which stays the connection's default, so existing
connections and chats keep Carbon; a chat runs Neon when its person picks it,
each turn naming the chosen model. Its window is the same shared 1,048,576
tokens (65,536 synchronous output), images in. The pinned runtime's Gemini wire
lists Carbon alone, so each launch of the connection lists that wire's catalog
offline and passes Codex a catalog (``endpoint_catalog``, ``model_catalog_json``)
in which Neon has Carbon's entry under its own name, efforts and default
(``provider_registry.RUNTIME_ENTRY_LIKE``): without it Codex would run Neon on
its generic fallback (10 KB of tool output, generic shell and patch tools). A
runtime that cannot list the catalog launches as before. Efforts are low, medium,
high and ``xhigh``, **high** by default (the common rule, no exception). The bundled
Codex 0.180.0 runtime's Gemini wire sends ``xhigh`` for ``gemini-4-neon`` (and
``gemini-4-hydrogen``) while clamping to ``high`` on ``gemini-4-carbon``. Neon
rejects ``minimal``, which no Gemini model here lists. Prices are $3 / $15 per million tokens, $0.15 for an implicit
cache read from 4,096 tokens; there is no explicit caching. The runtime's own
helper tasks stay on Carbon. A custom endpoint's ``gemini`` model may name
``gemini-4-neon`` as its profile.

Presses on connection controls that move
-----------------------------------------

Connect offers arrive from background checks (the Antigravity CLI search, the Claude Code and Codex sign-in checks)
after a surface has painted, and notes that wrap longer, sections that appear or offers that go away move the
rows too. A press acts only on the control it started on, or on nothing
(``connect_settle``; 2.2.0, after a press aimed at Connect ChatGPT landed on a late Connect Gemini):

* Each rendered region (every chat area, AI Providers, its ⋯ menu, the connection sheet in Preferences and over the
  chat) records where its connection controls were painted. A press on a connection control (on a connection's
  own menu or sheet: any control) in a place a control moved into or out of, for any reason, does nothing for 0.6 s;
  an ordinary control drawn there keeps its click. Nothing is held back: late rows show at once.
* A held press fires only if the same control is still under the pointer on release. A key's press, repeats and
  release act on the focused control's identity; when that control went away, by any route, that physical key does
  nothing until its key-up (never the composer's Enter). The chat's + menu keeps its keyboard cursor on its row by
  identity when rows arrive.

Known limits (post-cut follow-ups): a press's route can change between paint and dispatch (a sign-in check
finishing turns a one-click row or the connection sheet from the browser to reusing a sign-in found here;
quick_connect chooses the account after release); 2.3.0 captures the route in the flow itself. The chat's + menu
takes mouse presses without the settle gate, and the connection sheet's keyboard submit (Return on Connect or from a
field) is not checked against the route it showed: both 2.3.0. Keyboard gestures are tracked within one chat pane's
own controls; these are not yet (2.3.0, ruled for 2.2.0): a key held while focus moves to another chat pane in the
same window; a key-up the system never delivers (X11, focus away); Studio's and Markup's own fields taking a held
key after Tab; a held key's repeats reaching a popover opened in the same pane (the Chats list) before they are
consumed; a held Return on an approval that expired before its repaint. The Antigravity search finishing does not ask for a redraw by itself, so its
row can appear at the next redraw; a publish between the reconnect row's measure and its draw can overlap the
transcript for one frame; a dismissal made in another Angelo instance while a button is held is not rechecked at
dispatch, nor is the policy before the chat opens the API-key sheet (the store still refuses a personal connection
the policy forbids); a press dropped right after scrolling gives no feedback; AI Providers shown in two Preferences
areas at once with a ⋯ menu or a sheet open shares that overlay's plan and press history between them, so a still
control can stay blocked while both redraw; in a right-to-left language, resizing a sheet horizontally can mirror a
control to another place without its layout rectangle changing, which the tracker does not see; the personal model
server sheet's own Find models result (its model list appearing) is not tracked yet.

OpenCode in Angelo chat
=======================

Install the `OpenCode CLI <https://opencode.ai/docs/cli/acp/>`__ and use
``opencode auth login`` in a terminal for any accounts you want to connect.
In **Preferences → AI Providers → Coding agents**, choose **Connect OpenCode**.
Leave the executable blank to search the usual installation folders and PATH,
or specify the full path to an installed executable. The default agent is
``build``. Enter ``plan`` or a different agent ID offered by your CLI to change it.
Choose the provider and model in the chat picker. The CLI reports which
reasoning levels the current model offers; OpenCode and the ACP coding-agent harnesses
read the turn's explicit reasoning pin from ``RuntimeContext.submitted_options`` before
defaults are merged so selecting Adaptive (or switching to a model without reasoning
variants) never leaves a stale pinned effort active. Use **Configure…** to change the path
or agent and refresh the catalog after changing your OpenCode setup.

OpenCode runs locally, and the selected model may run on a remote service.
Your prompts, attachments, scene observations and tool results reach OpenCode
and the provider you select. The provider's pricing and data terms apply.
OpenCode reads its own profile and retains the session. Angelo stores connection
metadata, model choices and the session ID. Removing the connection leaves your
OpenCode login intact.

Angelo starts ``opencode acp`` (or ``opencode acp --pure`` on legacy 1.x installs;
OpenCode 2.x removed ``--pure``) from a private chat folder. It requires
ACP v1, session configuration options and an authenticated loopback HTTP MCP
connection. Discovery lists models without a prompt or tools. In chat, the
agent receives only the current request's Angelo tools. The CLI's permission
requests are declined. Each native call uses the same controller, script review,
approval, checkpoint and undo path as the other chat tools. Stop cancels the
current turn and retires that process. The next message can reopen the saved
session. This connection serves messages you send in Angelo chat. It is
unavailable to worker chats, unattended requests and external apps.

DeepSeek Harness, Qwen Code, MiniMax Code and Kimi Code in Angelo chat
======================================================================

Angelo 3.3.0 extends the same local ACP + authenticated loopback HTTP MCP bridge
(``acp_harness_specs.py``, ``acp_harness_session.py``, ``acp_harness_provider.py``,
``acp_harness_ui.py``) to four additional open-source local coding-agent harnesses:

* **DeepSeek Harness (``dsh``)**: launches ``dsh --profile acp --patch <private-patch.yml>``
  where the private Cordis patch disables all built-in ``dsh-base`` tool plugins
  (shell, filesystem, web, skills, subagents, HMR) while reading credentials from
  ``$DSH_HOME`` without modifying the user's profile; supports ``session/resume``
  and provider-grouped model ``configOptions``.
* **Qwen Code (``qwen``)**: launches ``qwen --acp --exclude-tools <core-tools>``
  excluding all built-in file, shell, web, memory and sub-session tools, pins
  ``mode="default"`` when offered, and supports ``session/load`` and vision.
* **MiniMax Code (``mcode``)**: launches ``mcode acp --no-ptc`` with
  ``MCODE_DISABLE_TELEMETRY=1`` (disabling in-process QuickJS ``run_code``), pins
  ``permissionMode="ask"`` when offered, and cancels all ACP ``session/request_permission``
  requests so built-in tools cannot run outside Angelo's controller.
* **Kimi Code (``kimi``)**: launches ``kimi acp`` with ``KIMI_CODE_TOOLS_DISABLED``
  listing all built-in tools (applied in memory without modifying ``config.toml``),
  pins ``mode="default"`` when offered, and supports ``session/load`` and vision.

Each connection runs only messages the person sends in Angelo chat
(``person_turns_only``), refuses worker chats and external apps, enforces
``policy_deny_read`` and ``grant_guard``, and never receives ambient provider API
keys from Angelo's process environment.

Gemini subscription
===================

``gemini_subscription`` (*AI Providers → Coding agents*, **Connect Gemini**) runs Gemini 4 Carbon on the person's
own Google plan through Google's official, unmodified Antigravity CLI and its `ACP server`_ (``agy acp``, JSON-RPC
over stdio). Google's updated `Antigravity terms`_ (read 2026-12-01) allow the unmodified harness through its
supported interfaces, a third-party user interface among them, and forbid using its OAuth tokens or entitlements in
outside software, turning it into a raw model proxy for another agent loop, and sharing, pooling or reselling an
individual's entitlements; Workspace and business access follows the administrator's terms. Angelo's shape fits them:
the official CLI over ACP with the person's own sign-in in a private home. It never reads, extracts or proxies the
CLI's credentials and never calls Google's API with them. Angelo offers it under two conditions (maintainer ruling,
2026-11-29, standing after the 2026-12-01 terms):

* **Open source only.** The connection is part of the GPL build and of the published source; no closed component
  carries it.
* **Individuals only.** Refused, and a running session ended, under an Angelo Team account (signed in, signing in,
  restoring, offline, a seat, an organization or its policy, a saved or unreadable team sign-in) or any
  organization-managed configuration (any managed policy key, an organization's app policy, a required team sign-in
  or a named organization). The page says why in one line: "Google allows this for individual accounts only".
  A machine policy source that is present at all refuses first, whatever it holds (an empty ``{}`` included): an
  entry at the macOS or Linux machine policy path, judged with ``lstat`` (a link counts, even one pointing nowhere;
  a folder above it that can't be searched counts too), or the Windows policy key existing or refusing to open, at
  either level (``gemini_subscription.machine_policy_present``; coordinator ruling, 2026-12-01); on macOS an account
  whose name can't be looked up counts too (its per-user plist can't be checked). It runs before the policy is read
  and again after, so a source present at either moment refuses, and the policy read itself refuses the same way
  when it meets a machine source (a machine file it reads, a Windows key that opens, even empty, or won't open or
  list); it never follows a link or reads the file, so no
  contents or link target can hide one (one installed after the final check applies at the next: Known limits). It
  says: "An organization policy is installed on this computer", and so do Connect, the sign-in (including one its
  own process ended for this) and the prompt that it stops. The person's own ``ANGELO_POLICY_FILE`` is not a machine source; it only narrows.
  Angelo's other features keep reading the policy's contents as before.
  The same gate runs in AI Providers, at every sign-in, status check and launch (``gemini_subscription.eligibility``),
  and a team account change ends running sessions (``antigravity_provider.end_ineligible``).

The signed update feed's ``gemini_subscription`` switch hides it and refuses new sessions without a release.

What a session is
-----------------

* **The CLI.** Found by the same fixed rules as Claude Code and Codex (``cli_runtime``: PATH, then
  ``~/.local/bin`` on macOS and Linux and ``%LOCALAPPDATA%\agy\bin`` on Windows among the known folders), resolved to
  its real file, which is what runs (``antigravity_cli.require_provenance``). On macOS and Linux that file must be a
  regular file owned by the person or root, and neither it nor any folder above it may be changeable by another
  account (a root-owned sticky folder excepted). On macOS its code signature must be valid and Google's (Developer ID,
  team ``EQHXZ8M8AV``, checked by ``codesign``); on Windows its Authenticode signature must be valid and Google LLC's,
  on top of ``cli_windows.which_trusted``'s folder checks. Its version must be at least 1.5.16
  (``cli_runtime.RUNTIMES``), read with the launch's own environment. It runs as ``agy acp --sandbox``; never
  ``--dangerously-skip-permissions``. Sessions run in a process group of their own (macOS, Linux) or a job (Windows),
  ended whole.
* **Its own home** (``antigravity_home``). Each connection has a folder in Angelo's account store
  (``antigravity-home/<connection id>``), and each personal sign-in a new generation folder inside it, made
  exclusively, so a home is always fresh and an old one is never reused; the mark ``sign-in.json`` names the one
  generation a launch may use. Every folder on these paths must be a plain folder (no link or junction) that no other
  account can change; the mark is opened without following a link, a reparse point or a FIFO and used only as a
  private regular file of the person's, and every file is written through a uniquely named staged file. A launch
  takes the generation and its home from one read of the mark; a process serves exactly that generation, checked
  again when the launch completes and at every prompt, so a newer sign-in (in this Angelo or another) ends the old
  process instead of sending to it. One fence per connection, an operating-system lock file beside its folder that
  every Angelo process on the computer takes, orders what decides the generation in use: the mark's publication and
  removal, the retry note's updates, the session's publication and each prompt's admission. The lock file stays with
  the account store (a lock other processes may hold is never deleted under them). The CLI runs with ``HOME``, the XDG folders and, on Windows, ``USERPROFILE``, ``APPDATA`` and
  ``LOCALAPPDATA`` pointed into that generation, with ``AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`` so ``agy`` 1.5.16+
  stores OAuth tokens inside that private home instead of the shared OS keyring (Windows Credential Manager, macOS
  Keychain or Linux Secret Service), and with no ``GEMINI_API_KEY``, Application Default Credentials,
  Cloud project, endpoint or dynamic-loader variable. Angelo's MCP server is named ``angelo`` in every session
  (``antigravity_cli.SERVER``): a random name per launch cost about 1,800 input tokens per session, because the CLI
  shows the model each tool's flat ``mcp_<server>_<tool>`` name about twice (coordinator ruling, 2026-12-02). A foreign
  server named so that its flat name spells one of Angelo's (``angelo_angelo`` offering ``create_cube`` flattens to
  Angelo's ``mcp_angelo_angelo_create_cube``) is kept out by isolation instead (a stated limit, Known limits): Angelo
  writes no MCP configuration into the home (only its settings; the CLI keeps its own sign-in state there), and every
  process Angelo starts there gets **its own workspace**, ``workspaces/<launch id>`` (a random id
  the model never sees, ``antigravity_cli.launch_id``), made new and checked empty before the CLI starts in it
  (``antigravity_workspaces``). The CLI reads one ``settings.json`` per home and launches of a home overlap (a status
  check while a session runs, two chats on one connection), so Angelo rewrites it whenever a launch starts or ends:
  default mode, ``request-review``, no AI-credit spending, the terminal sandbox on, **deny rules for every native
  action** (``read_file(*)``, ``write_file(*)``, ``read_url(*)``, ``execute_url(*)``, ``command(*)``,
  ``unsandboxed(*)``), each live launch's workspace trusted and ``mcp(angelo/*)`` allowed while one is live. A launch
  is live while Angelo holds an operating-system lock on ``launches/<launch id>.lock``; when its process ends its lock,
  workspace and rules go, and a launch whose Angelo ended without that is pruned when the home's next launch starts. Google applies deny rules in every mode and preset.
* **The sign-in** (``antigravity_signin``). Only the person's click on Connect Gemini (or Sign in again) starts it,
  and only ACP ``authenticate`` with ``oauth-personal``, which opens Google's personal-account page in the browser.
  Angelo never reads, copies or stores a Google credential. What it proves with throwaway sessions only: the new
  generation must answer "Authentication required" before the sign-in (else a sign-in Angelo didn't make reaches it,
  and nothing is signed in); and a further home nobody ever signed in must still answer "Authentication required"
  after every sign-in, at every status check and beside every session launch (before and after the session starts).
  Only ACP's own answer (code -32000) counts as that evidence; any other error, whatever its words, refuses.
  Where that check fails, the store is shared: Angelo removes its mark (the connection must sign in again) and
  refuses, and never logs a shared store out, which holds the person's other sign-ins. The mark is published only
  while the attempt is current (not cancelled, the connection not removed, the person still eligible by the
  machine's policy read again then); Cancel and removal end the attempt's processes at once, its isolation probes
  included. The browser request is queued under the same lock as Cancel, so a Cancel before it means the browser
  never opens. Until the sign-in page applies the result, a Cancel still removes the mark the attempt published. A
  status check that finds the home signed out, or that fails or can't run (the CLI missing or below the floor
  included), revokes exactly the generation it checked: that generation is refused before anything else, so it
  stays unusable even when its mark can't be removed; a mark is removed only when it is positively read as naming
  that generation (a newer sign-in's mark, or one that can't be read, is never touched), and only the sessions serving
  that generation end. A session's generation is fixed when its process starts, whatever closes it later. No home outlives its sign-in: an attempt that
  doesn't finish removes its generation, a new sign-in removes the earlier ones, an invalidated sign-in removes its
  own, and removing the connection removes its folder. What can't be removed yet (a file another program holds open
  on Windows) is written down by name in the connection store, never replacing what an earlier removal still owes,
  and retried at the next sign-out and at Angelo's start, never touching a generation made later or a connection
  signing in. A generation written down that way is never used again, whatever its mark says (this Angelo also
  refuses it itself at once), and a note that exists but can't be read refuses every generation. A retry removes only
  the generations its note lists, never one another Angelo made since, and the connection's folder only when no
  generation is left in it (a new generation is made under the same fence); a refusal is dropped once its generation
  is gone.
* **Handshake and configuration.** ``initialize`` offers no client file-system or terminal capability; the server
  must speak protocol 1 and offer ``oauth-personal``. HTTP MCP servers (Angelo's tools) are proven by behaviour, not by
  the advertisement: a server that says ``mcpCapabilities.http`` is false is refused, and every other one (one that
  says ``true``, or, like Antigravity CLI 1.5.21, nothing) is used only once its session has connected to that
  session's own tool server (a well-formed MCP ``initialize`` carrying the session's token, answered) within 20 s of
  its answer to ``session/new`` or ``session/load``; each session request names a fresh server and token once one was
  offered, so a failed reopen's connection never counts for the next session. Otherwise the process ends and the
  message is not sent ("didn't connect to Angelo's tools"); a launch closed while it waits (a policy, a removed sign-in)
  says that reason at once instead. Fields are read in ACP's camelCase or the snake_case copy the CLI may also send;
  two spellings that disagree, compared as JSON, refuse. The handshake and tools refusals never tell the person to
  update the CLI. The session's model option is set to Gemini 4
  Carbon itself (the one choice whose value is ``gemini-4-carbon``, else the one whose name is; none or several
  refuse), its mode to the default mode (a config option, or the older ``modes`` field, which must already read
  ``default``), and its thinking level to the request's effort; after the last write every value is checked together
  against what the server reports. A choice whose value names a Carbon variant (``gemini-4-carbon-preview``, say) is
  never taken for Carbon by its name. The effort is applied and checked again whenever it changes between turns,
  the old or new level accepted only while the change is in flight, then only the new one against the latest value
  the server reported. The session's watch starts with the answer that names the session, so an update the server
  sends while Angelo configures it counts too. A thinking level the session doesn't offer is refused with the
  message unsent (never replaced by another level), and the session stays; a session that offers no levels runs at
  the CLI's own level only when the person chose none, and refuses a chosen one. A plan without Carbon is refused; a
  later update that moves the model, mode or level away ends the turn, and so does a full option list that no longer
  has one of them. Configuration is settled against the latest full option list: a mode that first appears in an
  update must already be the default, and a model option Angelo didn't set refuses the session; every later full
  list is judged the same way (with the person's level choice of each request), and a failed check holds at once:
  the session's publication and every prompt's admission refuse it even before its violation is reported. The session is
  published, and the chat told its id, only after its second isolation check, under the fence. While ``session/load`` replays a saved session, its configuration and mode updates count and its
  old tool calls and text don't. A choice is Carbon by its value; its name counts only for an opaque value, never for
  a value that names another Gemini model (judged by its own id: ``models/gemini-4-neon`` is Neon). A level is kept between turns only when the session set and verified it:
  a level the person chooses on a session that never offered levels is refused, and the session stays. An error at
  ``initialize`` is shown as Angelo's own reason, never the CLI's words.
* **Tools and the approval boundary.** Angelo's tools reach the agent as an MCP server inside Angelo
  (``antigravity_mcp``): loopback HTTP at a random path, a per-session bearer token, a loopback ``Host`` and no
  browser ``Origin``. Each call is bound to the turn current when its request arrives, on the tool server of the
  process current then (a server of an ended process binds nothing), runs only while that turn and its process are
  current and once per call id for the session's life, through Claude's direct-tools route
  (``claude_direct.DirectRequest``) and so through ``Controller.request_tool``: Angelo's approval cards, Ask/Auto
  modes, Undo, journaling and script consent apply unchanged. Angelo grants nothing native through ACP's permission
  requests (maintainer ruling, 2026-12-01: "Angelo's tools only"). A request is allowed once only when it names the
  published session during a live turn of its process and its tool call is exactly one of the tools that session's
  server listed and the request allows: an MCP kind, a call id, the CLI's own structured name spelled with Angelo's
  server (``mcp_angelo_<tool>``, ``mcp__angelo__<tool>`` or ``angelo/<tool>``; Antigravity CLI 1.5.21 asks before
  running such a tool and sends ``"name": "mcp_angelo_angelo_create_cube"``), a title that names
  no other tool, a call
  the session never reported as anything else, and an option id no other option shares. Every other request is
  rejected, or cancelled when no rejection can be told apart; malformed input never ends the session. A tool call
  the agent reports as completed counts as Angelo's only when the CLI's structured name (never its title, which may
  only refuse) names one of Angelo's tools, is not a native kind, was first reported in the current turn, and matches a call Angelo's
  server admitted in that turn (one completion per admitted call, with exactly the same arguments whenever the report
  carries arguments, and the same ones for as long as it reports; a refused or repeated request, one that arrives
  after the turn's final answer, or one of a request that already ended, admits nothing); a report whose title and
  tool name name different tools is nobody's; a name, kind or title longer than 512 characters is never cut but
  unreadable. Angelo keeps a call's latest reported arguments only until it settles or its turn ends, each within
  16 MiB and all of a session's within 64 MiB; past them the call contradicts itself. Only thinking, with every name
  readable and no other kind, completes without being Angelo's. Everything a process's connection sends (updates,
  requests, the answer naming its session, a violation its boundary finds) reaches only that process's own state:
  a process that was replaced reaches nothing. A call keeps its state after it completes: a later report that names another
  tool or a native kind, with or without a status, is a violation. Any other completed tool (other than thinking) is
  a boundary violation: the turn stops, the process ends, and the chat says which tool ran. What a turn's calls queue
  in Blender belongs to that turn: it closes as the turn's final answer is read, or when its process ends, and work
  of it that hasn't started never runs.
* **Turns.** One ``session/prompt`` per message the person sent in the chat itself (its sender recorded as theirs);
  Angelo's own requests, goal rounds, connected apps' tasks, helper consultations, collaborators and AI Enhance never
  use the connection (``provider_registry.person_turns_only``), nor do worker chats, hosted in a worker or as a lane
  of the lead. Every launch is revocable: a team sign-in, a policy or feed change ends running sessions, sign-ins and
  checks (while any runs, Angelo reads the machine's policy again every two seconds; every launch, sign-in and status
  check reads it fresh before any process starts, and a sign-in reads it again at the mark's commit: a policy that
  can't be read refuses, and so does a policy source that exists but can't be read during the read (a file, or on
  Windows a policy key that won't open or whose values can't be listed to their end; decided by
  the read's own open), and so does a read whose policy, loaded three times, didn't come out the same each time (a
  source that changed, vanished or appeared while it read, the same file seen two ways included). Angelo's other
  features read a source that can't be read as no policy, and after a read whose loads disagreed they use its last
  load; the Gemini refusal lasts until a read in which every source was read cleanly and nothing moved.
  Each read of the policy is numbered as it starts and its snapshot and verdict are kept together, and only when no
  newer read finished first (``policy_cache``), so overlapping reads can't leave an older answer in place), and a
  launch in flight that finds the person no longer eligible ends itself before it
  is used. The first
  prompt of a new session carries Angelo's instructions; a chat's saved session is reopened with ``session/load`` or,
  when the CLI can't, the chat's handoff goes to a new one. The prompt and Stop share one lock: Stop either keeps a
  prompt from being sent or follows it; it sends ``session/cancel`` and ends the process ten seconds later if the
  turn has not ended. Writes to the CLI are bounded: a CLI that stops reading is ended, and so is one whose own
  process exited while something else still holds its output open. ``refusal``, the turn limits, a malformed answer
  and a disconnect each fail the request with a translated reason, never the agent's own words; a message counts as
  possibly delivered once its write begins (decided under the same lock as the connection's end), and only one whose
  write never began counts as nothing sent; an answer to a request whose write hasn't begun ends the connection as
  malformed.
* **Visibility.** AI Providers (its canvas and its native layout alike), the chat's Connect card and the model picker
  show the connection only while the feed allows it and the person is eligible: a saved connection reads as unavailable, with the reason, otherwise.
  Every personal coding-agent row follows one rule (``managed_policy.personal_refusal``): while a policy keeps
  personal connections off, or requires a team sign-in that hasn't happened (or is still restoring), AI Providers
  shows no personal coding row at all, the Gemini rows included, exactly like the Claude and ChatGPT rows. The canvas
  page (``providers_page_model.build``) then has no *Coding agents* section and no Add button (the Attention banner
  says the organization manages these settings); the native fallback layout (``ui.py``, through
  ``team_account_ui.draw`` and ``draw_new_connection``) shows no New connection and no personal groups. The
  standalone Gemini notice row (why Connect Gemini isn't offered, for a person with no saved Gemini connection) is
  the canvas page's; the native fallback shows a saved Gemini connection's refusal reason on its own row
  (``test_native_personal_rows_policy`` checks every registered personal coding mode).

Known limits
------------

* **Another MCP server named into Angelo's tools** (r39, accepted for 2.2.0). The model sees Angelo's server by the fixed
  name ``angelo``, and the CLI flattens a tool to ``mcp_<server>_<tool>``, so a foreign server named ``angelo_angelo``
  offering ``create_cube`` would be read as Angelo's ``angelo_create_cube``, and a foreign server named ``angelo``
  would run under Angelo's allow rule without a prompt. Angelo starts the CLI with no such server: it writes no MCP
  configuration into the connection's home, and each launch's workspace starts empty. One could enter only through a
  machine-wide configuration of the CLI, a write into the home during a session (an approved script), or, on Linux,
  the XDG search paths outside the home. A per-launch name nobody can guess, cheap for the model, is the first item
  after 2.2.0.
* **Reopening a chat on Windows and Linux.** On Windows and Linux, reopening a Gemini chat may start a new session,
  which gets the chat's handoff (each launch has its own workspace, and the CLI's reload of a session into a new one
  is checked on macOS only).
* **Trust boundary** (coordinator ruling (B), 2026-12-01). Angelo trusts the installed Antigravity CLI to describe
  its own tool calls honestly; a modified or malicious CLI could act outside Angelo's control (it runs with the
  person's own rights and could run its own tools without asking at all), so Angelo's answers to its permission
  requests are no defense against one. What Angelo guarantees is for an honest CLI driven by a hostile model: a
  permission is allowed once only for exactly one of Angelo's own tools, named by the CLI's own fields (its structured
  name, kind and call id; titles and argument values can only refuse), listed by this session's tool server and
  allowed by the request, during the published session's written, unstopped prompt; and Angelo's tool server itself
  runs nothing outside that prompt, after Stop, or for a tool the request no longer allows. Angelo's own tools are
  still checked by Angelo (its approval card, Undo, deny rules for native actions, and the end of the session when a
  native tool completes). Review r35's findings that need the CLI itself to forge or contradict its own protocol (a
  structured Angelo name under another action's title, one call reported as both a native tool and thinking, reused or
  ambiguous request ids, call ids or numbers that don't round-trip, oversized reports, reports sent before the prompt
  was written) are not defended against beyond failing closed where cheap; they are listed for defence in depth after
  2.2.0.
* There is no account identifier in ACP v1: Angelo binds a session to the sign-in made in Angelo by keeping that
  sign-in in the connection's own home and checking, at every sign-in, status check and launch, that a home nobody
  signed in still reads "Authentication required". Google doesn't document that the CLI keeps sign-ins per home; the
  check is the evidence, it is proven on the live path on each platform before release, and on a platform or
  machine where it fails the feature is refused (maintainer ruling, 2026-11-30: accepted, verified live).
* Native tools are kept out by Google's documented deny rules for every native action in the connection's own
  settings, by rejecting every ACP permission request except one for exactly a tool this session listed on Angelo's
  own server (allowed once; Antigravity CLI 1.5.21 asks before running such a tool; maintainer ruling, 2026-12-01:
  "Angelo's tools only", amending the earlier reject-all), and by ending the session when a native tool completes
  anyway.
  This is verified live on the CLI version tested at release; newer versions are not capped and get no per-version
  self-test (maintainer ruling, 2026-11-30).
* Google's build of the CLI can't be verified on Linux, because Google publishes no Linux signature for it (its
  installer checks a SHA-512 from an unsigned HTTPS manifest). There Angelo checks that the resolved file is a
  regular file owned by the person or root that no other account, and no folder above it, can change, runs that
  file, and requires version 1.5.16 or later; on macOS (Developer ID) and Windows (Authenticode) Google's signature
  is verified as well (maintainer ruling, 2026-11-30: ship with this stated limit).
* With ``HOME`` pointed at the connection's folder, a browser the CLI starts (rather than one already running) may
  open with a fresh profile on Linux.
* Revoking a sign-in is recorded on disk for every Angelo process; on Windows, where another program's open file can
  block a change, the record can fail only when the retry note can't be replaced and neither the mark nor a file of
  that sign-in's home can be removed. Then only the Angelo that revoked it refuses that sign-in at once, and says so
  (the person closes the other Angelo windows using it and signs in again; the Connect card shows that sentence in
  full); another Angelo that is running a
  session on it keeps that session until its next launch, whose isolation check runs again (coordinator ruling,
  2026-12-01: stated limit).
* Two Angelo processes signing in the same connection at the same moment may retire each other's sign-in in
  progress: the affected one fails and asks the person to click Connect Gemini again; one that had already finished
  may instead read "Not connected" at its next check, with the Connect button. No other account's sign-in is ever
  used (coordinator ruling, 2026-12-01: stated limit).
* A policy installed at the same moment a prompt is admitted applies from the next check: the next prompt, and within
  2 s while a session runs. The last check runs inside the prompt's own admission lock, immediately before the prompt
  is queued; an administrator's change in the instant after it can't be told from one made after the prompt was sent
  (coordinator ruling, 2026-12-01: stated limit). Any policy whose state is uncertain while it is read (a source that
  changes, vanishes or appears during the read, or can't be read) refuses the connection instead.

.. _ACP server: https://antigravity.google/docs/ide/extensions/acp/
.. _Antigravity terms: https://antigravity.google/terms

Silent model streams
====================

A provider can keep a request open and send nothing, or fail it partway. The
agent runtime re-sends such a request itself, and the host gives up on the turn
only later (``turn_activity.IDLE_SECONDS``, 600 s; ``agent_execution.rst``,
"How long a turn may run"). Every provider entry Angelo writes carries its
wire's rules (``provider_registry.STREAM_SETTINGS``, written by
``team_runtime.model_provider_entry`` and
``endpoint_connections.provider_entry``), so registry, team and custom-endpoint
connections on one wire share them, and none falls back to a runtime default
the host never checked:

* ``responses``: a silent stream is re-sent after 300 s, and a failed or silent
  request up to 5 times (the runtime's own Responses rules, written out).
* ``gemini``: a failed or silent Gemini request is re-sent once; a request
  counts as silent after 360 s with no data, both before its response starts
  (Gemini sends its headers only with its first output) and between the
  stream's chunks. Gemini thinks for long stretches
  without streaming anything. The longest quiet stretch of a healthy turn in the
  2.0.0 and 2.1.0 gate records was 168 s (697 completed turns, p99 102 s). That
  stretch is the time with nothing visible in the chat, and a runtime event the
  chat does not show ends a stream's silence without ending the stretch, so no
  healthy stream was silent for longer. 360 s is about twice that and 240 s
  under the host's limit. Only one re-send, because each repeats the whole
  prompt (mostly cached) and its thinking. Before 2.1.0 the wire waited 900 s
  with no re-send (Google advises long client timeouts), longer than the host:
  a request that went silent after a tool result was never re-sent, and the
  person read an error after 10 minutes although the edit had committed (9 of
  742 Gemini gate turns on 2.0.0 and 2.1.0; none of 1,470 Claude and ChatGPT
  turns). The runtime log of the 2.1.0 Neon miss shows that phase: after the
  tool result the follow-up request never got its response headers (time to
  headers over 688 healthy Gemini requests: p50 5.7 s, p99 83.5 s, max
  179.8 s), and in the pinned runtime nothing bounded that wait until the
  fork's 2.1.0 pin.

Since the fork's 2.1.0 pin, ``stream_idle_timeout_ms`` bounds both waits on
every HTTP streaming wire (``EndpointSession.stream_encoded_json_with``:
Responses over HTTP and the Gemini wire): the wait for a response to start (its
headers), per send attempt, so backoff and a server's Retry-After between
attempts never count and an attempt that fails sooner keeps its own error, and
the silence between its chunks. Both end in the same retryable error, so
``stream_max_retries``, the announced wait and the host's countdown apply to
both. Each window stays under the host's limit on its own; a response that
starts just before the limit and then goes silent can pass the host's limit in
all, and then the host gives up first, with its own message. A request the
runtime cuts may still finish, and bill, on the provider's side, and its
re-send repeats the whole prompt (mostly cached).

A custom endpoint (an organization's own server, often self-hosted or behind a
buffering proxy) may hold its headers through a prompt prefill whose length
Angelo cannot know, on any wire, so its entry outlasts every hosted wire's:
570 s, just under the host's 600 s (which alone bounded that wait before), and
one re-send, since a re-send repeats the whole prefill
(``provider_registry.ENDPOINT_STREAM_SETTINGS``). Both apply to the whole request
on an endpoint, not only to its start: 570 s is also its silence limit between
chunks (a stalled stream is noticed later than on a hosted wire), and the one
re-send also covers a transient 5xx or a dropped connection, where a
Responses-wire endpoint had the runtime's five before. Responses over WebSockets was already bounded: its handshake by
``websocket_connect_timeout_ms`` and each frame, the first after a request
included, by the idle limit.

``stream_max_retries`` governs the runtime's re-send of the whole model request
whatever ended it (codex ``session/turn.rs`` ``run_sampling_request`` and
``compact.rs``), not only silence: a stream that broke partway, a dropped
connection, a 5xx answer, and a 429 or 503 the provider gave a retry delay
for. A compaction request is re-sent the same way. On Gemini each of these is
therefore re-sent once, where before the turn ended at once. The runtime
announces each re-send (``error`` with ``willRetry``, "Reconnecting…") and,
since the fork's 2.1.0 pin, names its wait (``retryDelayMs``). That notice rules
out the host's own resend of the turn (``codex_retry``: retries never stack),
the chat counts the wait down, and the host's clocks rest until it has passed
(``agent_execution.rst``, "How long a turn may run").

A re-send repeats the turn's recorded history, a finished tool call and its
output included, so no tool runs twice and the host sends no turn of its own.

Time to an error, from the last thing the runtime sent:

* a request that hangs (before or after its response starts), then a re-send
  that hangs too: about 720 s (360 s twice), then the runtime's error;
* before 2.1.0, a hang before the response started: 600 s, the host's
  give-up, with no re-send; after it started: the same, since the 900 s idle
  limit outlasted the host.

The host's stretch limit (1,800 s) still caps each stretch of model work, and a
tool result handed back starts a new stretch, so it caps a stretch, not the
whole turn.

Gates: a re-send the runtime makes after a 429 counts in the receipt as
``provider_retries_rate``, which the harness reads as a provider limit
(``eval_provider_limits.THROTTLE_RESENDS``): the trial is invalid, as a
throttled Gemini turn already was before (the host's resend counted the same,
or the turn ended on a "Too many requests" row). A re-send after silence, a
broken stream or a 5xx is not a limit: the trial stays valid and its time
includes the wait.

``test_native_stream_silence.py`` checks every entry Angelo writes and every
wire the runtime may run against the host's limit, from the configuration rather
than a list of providers; ``stream_settings`` refuses a wire without rules.

Not covered: Claude Code connections have no runtime provider entry; Claude Code sends
keep-alives and retries on its own. The runtime's built-in OpenAI provider
(ChatGPT sign-in, OpenAI API key) has no Angelo entry and keeps the runtime's
Responses rules.

One key for several connections
===============================

One provider key can pay for several services Angelo connects separately: a
Google AI Studio key runs Gemini Images (Media Studio) and the Gemini coding
agent. Specs of such modes share a ``key_family`` (``google_ai_studio``). When a
connection of that family already holds its own key, the New/Edit connection
form shows **API key from**: *Enter a new key* (the default) or *Use the key of
<connection>*. Separate keys stay possible.

* A linked connection stores only ``key_from`` (the other connection's id) in
  ``connections.json``; it keeps no saved key of its own
  (``saved_keys_ui.uses_saved_key``), and AI Providers shows *Uses the API key
  of <name>*.
* Its key in memory mirrors its source's (``shared_keys.mirror``), set whenever
  the source's key is entered or loaded from the OS key store, with its chats'
  runtimes and checks refreshed (``shared_keys_ui.share``). Replacing the
  source's key changes both; it is refused while either has an active turn.
* Entering a key on the linked connection makes it its own again. Removing the
  source keeps the linked connection, without a key: its turns stop and it asks
  for one.
* Links are one level deep (a source holds its own key) and hold only within a
  family; a link that no longer holds reads as no link (``shared_keys.source_of``).

Pinned by ``test_native_gemini_connection.py``.

Generation service bindings
===========================

==================== ================================== ==========================================
Service              Model ID                           Connection check
==================== ================================== ==========================================
OpenAI Images        gpt-image-2.5-flare                GET https://api.openai.com/v1/models
                     gpt-image-2.5-sunburst             Same image account
Gemini Images        gemini-nano-banana-2.1             GET /v1beta/models?pageSize=1000
                     gemini-3.1-flash-image             x-goog-api-key header, never query-string key
                     gemini-3-pro-image                 Same image account
BytePlus ModelArk    dola-seedream-5-0-pro-260628       Deferred; no generation probe
                     dreamina-seedance-2-0-fast-260128  Same key (video, byteplus_models), and
                     and the three others               2.0 Mini, 2.0 and 2.5
Tripo 3D             P2-20260801                        GET https://openapi.tripo3d.ai/v3/account/balance
                     tripo-v3.1                         Same account
Meshy 3D             meshy-7                            GET https://api.meshy.ai/openapi/v1/balance
                     meshy-7.1                          Same account
fal Video            seedance-2.0-fast (default) and    GET https://api.fal.ai/v1/models?limit=1
                     the eleven others of fal_models    Authorization: Key <key>; proves the key only
                     trellis-2 (3D, fal_3d)             Same account
                     hunyuan-3d-3.6 (3D, fal_3d)        Same account
==================== ================================== ==========================================

Nano Banana 2.1 (the default when the key lists it), Nano Banana 2 and Nano
Banana Pro are the Gemini display names. BytePlus ModelArk (Seedream images and
Seedance video on one key) uses the official BytePlus Singapore endpoint; a different regional service/key is not
silently substituted. fal takes ``Authorization: Key <key>`` (``auth_scheme``); all other auth headers are
Authorization: Bearer. fal's check reads one entry of fal's model list on ``api.fal.ai`` (the queue host has no
such endpoint); which models a key may run is known only when a request is queued, so fal's models are
``not_checked``. A fal binding also admits ``rest.fal.ai`` (``service_hosts``) for input uploads; its registry entry
carries ``key_url``, which the connection sheet offers as "Get a fal key in your browser". Media Studio's video
workflow is "Video (fal)" in ``generative_studio.rst``.

Registry versions are pinned, not mutable latest aliases. Tripo's current model
page still lists P1 whereas its newer August changelog documents P2-20260801;
the P2 entry follows that changelog. Tripo 3.1 remains its documented high-detail
default. Meshy 7 remains available but is deprecated in favor of 7.1; both are
kept as explicit options, so a chosen 7 is never silently replaced with a newer
model.

A successful catalog or balance check verifies only that operation. It doesn't
guarantee generation-model entitlement, org verification, credit sufficiency or
output quality. Tripo/Meshy model access remains labeled not_checked. Seedream
is labeled configured/unverified, never Connected. GenerationBinding resolves
only the exact chosen service/model to documented operation endpoints and
credential headers; creating it makes no network/billable request. The Media
Studio workflow built on these bindings is in ``generative_studio.rst``. A team
binding resolves the same routes under the organization's gateway with a
Bearer access token (`Team account and team connections`_); team connections
send no connection check.

Validation
==========

* Saved keys: ``test_native_saved_keys.py`` and ``test_native_saved_keys_ui.py``
  (any host OS, fake framework/backend) pin query shapes, prompt policy,
  deadlines, profile isolation, typed-key parity, per-platform labels, the
  probe's switch to memory-only and operator contracts.
  ``test_native_key_store.py`` pins the policy, the disable switch on every
  platform and backend selection. ``test_native_credential_manager.py`` and
  ``test_native_secret_service.py`` run the real Windows and Linux bindings
  against fake advapi32 and libsecret/GLib libraries (``fake_c_libraries.py``),
  called both directly and through C function pointers with the bindings'
  declared signatures, so ctypes converts every argument as it would for the
  real library: item identity, UTF-8, empty and oversized keys, buffer
  zeroing, reference and GError release, locked keyrings that automatic calls
  never unlock, dismissed and unanswered prompts, missing libraries, services
  and vaults, and the shared worker on each backend. The Linux suites also pin
  the KDE reasons and session detection, and ``test_native_key_store.py``
  reads sample ``/.flatpak-info`` files (bus policy, wildcards, the
  ``session-bus`` socket, unreadable files) with the real ``configparser``.
  Neither backend has run on real Windows or Linux (see the manual checks and
  `How to continue (saved keys)`_).
  ``test_blender_saved_keys.py`` (BACKGROUND) drives the real operators,
  restart, Load Saved Key, removal and a blocked Keychain with a fake backend. ``test_blender_keychain_live.py`` (LIVE host driver, needs
  ``ANGELO_QA_LIVE_KEYCHAIN=1``) round-trips throwaway test-only items through
  the real Security framework with prompts disallowed, including an item
  created by host Python and then read, replaced and deleted by the ad-hoc
  signed app (the rebuild path), and deletes everything it created.
* Team account (any host, no real console or gateway):
  ``test_native_team_signin.py`` drives the real loopback listener (127.0.0.1
  only, alive only during a sign-in, wrong path/state refused, timeout and
  cancel close it, nothing logged) and PKCE; ``test_native_team_account.py``
  signs in through it against an in-process fake console
  (``fake_team_console.py``): code exchange, refresh token only in the store,
  single-flight rotation with eight concurrent callers, no token presented
  twice after a lost answer, unprocessed refusals and offline keep it,
  adoption of another instance's rotated token, revoke and erase on sign-out,
  late results revoked, grant-key renewal policy, ``api_get`` refresh-once,
  and the ``Angelo account`` item through a fake backend;
  ``test_native_team_connections.py`` pins the registry routes, virtual
  records never written to connections.json, the child environment for team
  and personal connections, Codex ``model_providers`` for team modes, gateway
  bindings and headers per service, error mapping, loopback-only http to a
  configured gateway, the UNAUTHENTICATED resend and RATE_LIMITED polling;
  ``test_native_team_account_ui.py`` pins the main-thread glue (grant key
  mirrored only for usable coding connections, idle-only renewal, sign-out
  withdrawal), the ``ui.py`` routing and the modules' size, license, bpy-free
  core and single listener. Not run: the browser allow screen, a real console
  or gateway, real Keychain/Credential Manager/keyring items of the
  ``Angelo account`` kind, and Claude Code or Codex through the gateway.
* Native sign-in suggestions: ``test_native_suggestions.py`` (any host) runs the
  store, rules and the actual ``ui.py`` form, dismiss, draw and unbound-chat
  routing functions: detection adds and binds nothing, the prefilled form adds
  one ``reuse_native`` connection only on confirmation, dismissal survives
  reload, removal and a stale instance, earlier records are kept and an
  isolated store offers nothing. ``test_blender_native_suggestions.py`` (GUI,
  event simulation) repeats it in the app with a stand-in status: the rows,
  the chat hint, the real form cancelled with Esc and confirmed with Return,
  Dismiss, removal and re-detection, with screenshots.
* Connect on every surface alike: ``test_native_connect_offers.py`` (any host)
  checks that AI Providers offers what the welcome card offers, in its order and
  words, creates nothing, honours a missing runtime, a dismissal and an existing
  connection, and fits at 1100, 520 and 380 px. ``test_blender_connect_surfaces.py``
  (GUI, stand-in CLIs: ChatGPT signed in, Claude Code signed out) captures the
  showcase and welcome card, the welcome screen, AI Providers, its form for
  OpenAI and Anthropic, and a Connect Claude click on the page that ends with
  one Claude connection (private profile) while ChatGPT is still offered.
* Pure Python tests: roles/migration, key isolation, catalog filtering, model
  groups/default alias/search, header auth, no redirects/inference, error
  redaction, fractional balances, and stale async check invalidation.
* Real Blender settings/form/picker test: 15 checks with fixture keys/catalogs;
  five coding providers in one picker, five distinct generation accounts, no
  serialized credentials, shared-chat routing, searchable groups, scene unchanged.
* Existing native picker regression: 21 checks including normal-click approval,
  model selection, native animation/reduced motion and paid Fast confirmation.
* Actual official Codex runtime -> localhost Responses fixture: all three
  providers authenticate with the synthetic selected key, create native threads,
  call the host's scene-inspection tool and submit its result on the next model
  request. No paid requests. Actual emitted tools and service tier inspected.
* Real Blender TLS/endpoint smoke: all seven catalog/balance endpoints reachable
  with native TLS verification. No credentials were sent; each returned the
  expected unauthenticated 401/403. This is not account authentication evidence.

Apart from the single live Gemini Images and Tripo 3D generations recorded in
``generative_studio.rst``, no live generation, remote provider entitlement or
production latency was tested. Saved-key prompts on a rebuilt or developer-signed app
were not exercised by an automated run, and the Windows and Linux stores have
not run on those systems. Credentials must be supplied through
the password field, not pasted in chat.

Primary sources
===============

* `OpenAI image generation <https://developers.openai.com/api/docs/guides/image-generation>`__
* `Gemini image generation <https://ai.google.dev/gemini-api/docs/image-generation>`__
* `Gemini Nano Banana 2.1 <https://ai.google.dev/gemini-api/docs/models/gemini-nano-banana-2.1>`__
* `Gemini model listing <https://ai.google.dev/api/models>`__
* `Seedream 5.0 Pro <https://docs.byteplus.com/en/docs/modelark/seedream-5-0-pro>`__
* `Tripo changelog (P2) <https://developers.tripo3d.ai/en/docs/changelog>`__
* `Tripo model versions <https://developers.tripo3d.ai/en/docs/models-and-versions>`__
* `Tripo account balance <https://developers.tripo3d.ai/en/docs/account>`__
* `Meshy changelog <https://docs.meshy.ai/en/api/changelog>`__
* `Meshy balance <https://docs.meshy.ai/en/api/balance>`__
* `fal queue API <https://fal.ai/docs/api-reference/inference-api/queue/submit-path>`__
* `fal authentication <https://fal.ai/docs/api-reference/platform-apis/authentication>`__
* `fal CDN uploads <https://fal.ai/docs/documentation/model-apis/fal-cdn>`__
* `Grok 4.7 <https://docs.grok.com/developers/grok-4-7>`__
* `Grok 4.6 <https://docs.x.ai/developers/models/grok-4.6>`__
* `Grok pricing <https://docs.grok.com/developers/pricing>`__
* `Grok reasoning <https://docs.grok.com/developers/model-capabilities/text/reasoning>`__
* `Grok Responses <https://docs.x.ai/developers/rest-api-reference/inference/responses>`__
* `MiniMax Responses <https://platform.minimax.io/docs/api-reference/responses-create>`__
* `MiniMax models <https://platform.minimax.io/docs/api-reference/models/openai/list-models>`__
* `MiniMax pay-as-you-go pricing <https://platform.minimax.io/docs/guides/pricing-paygo>`__
* `MiniMax M Plan in Codex <https://platform.minimax.io/docs/m-plan/codex>`__
* `MiniMax M Plan FAQ <https://platform.minimax.io/docs/m-plan/faq>`__
* `MiniMax M Plan usage rules <https://platform.minimax.io/docs/m-plan/usage-rules>`__
* `MiniMax Terms of Service <https://platform.minimax.io/protocol/terms-of-service>`__
* `Kimi K3.1 Pro quickstart <https://platform.kimi.ai/docs/guide/kimi-k3-1-pro-quickstart>`__
* `Kimi API pricing <https://platform.kimi.ai/docs/pricing/chat>`__
* `Kimi K3 in Codex <https://platform.kimi.ai/docs/guide/codex-kimi>`__
* `Kimi Responses <https://platform.kimi.ai/docs/api/responses>`__
* `Kimi Code in Codex <https://www.kimi.com/code/docs/en/third-party-tools/codex>`__
* `Kimi Code models <https://www.kimi.com/code/docs/en/kimi-code/models.html>`__
* `Kimi Code membership benefits <https://www.kimi.com/code/docs/en/kimi-code/membership.html>`__
* `DeepSeek Responses API <https://api-docs.deepseek.com/api/create-response>`__
* `DeepSeek pricing and models <https://api-docs.deepseek.com/quick_start/pricing>`__
* `Alibaba Cloud Model Studio (Qwen4 international / Singapore) <https://www.alibabacloud.com/help/en/model-studio/models>`__
* `Codex configuration <https://learn.chatgpt.com/docs/config-file/config-reference>`__

Expired sign-in in the chat
---------------------------

The latest ``Sign-in expired`` notice offers ``Sign in again`` for the chat's exact saved subscription
connection. It dispatches the same ``angelo.connection_signin`` operator as AI Providers: login is requested
even when an earlier cached status still says connected, and an isolated profile stays isolated. The welcome
card's ordinary ``Use`` action only selects an already connected account and is not a reconnect action.
The authentication owner keeps the browser flow, completion/status recheck and runtime invalidation; the notice
never reads credentials, creates another connection or resends the failed request. Managed team-only policy
still suppresses personal subscription choices. Host regression coverage is ``test_native_signin_reconnect.py``;
registered native UI/click and visual acceptance are separate GUI checks.
The reconnect operator's accepted login is watched through the existing quick-connect phases: the notice shows
progress and Cancel, then an actionable retry on failure. The watcher cannot choose or create a connection;
it fences the exact chat controller/session, selected record and captured native/private auth identity.
Changing chat or connection prevents completion from rebinding it. Cancel stops only the captured sign-in.
Reconnect watchers are separate from ordinary mode-keyed welcome flows. Each Cancel hit carries its own
opaque token; the callback checks the exact chat, record and captured profile. Two private profiles on the
same provider can progress independently, and a stale Cancel token cannot stop a later retry or another chat.
The native authentication owner issues a logical attempt token. A completion status recheck keeps that token;
a fresh login replaces it. Pending cancellation prevents launch, late results/finalizers cannot affect a later
attempt, and unresolved process drain retains ownership instead of reporting success. Ordinary welcome Cancel
hits also carry their flow token and cancel/remove unfinished setup only while its original attempt still owns it.
