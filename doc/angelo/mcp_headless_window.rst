..
   SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
   SPDX-License-Identifier: GPL-2.0-or-later

###################################
Headless agent: a hidden-window app
###################################

Status: macOS since 2.0.1; Windows from 2.3.0 (`On Windows`_); **zero-UI ``mode="background"`` on macOS, Linux, and
Windows from 2.4.0** (``external_background``).

``angelo_open_file`` supports two modes:

* ``mode="hidden"`` (default): starts the real Angelo app with its window hidden (macOS/Windows, refused while another
  Angelo window is open) for full specialist-agent and export workflows; approvals are relayed read-only
  (``angelo_show`` brings up the window, ``angelo_answer_approval`` may only decline).
* ``mode="background"`` (2.4.0): starts an isolated ``Angelo --background`` worker (macOS/Linux/Windows, works even
  while Angelo's GUI window is already open, zero ``gui.lock`` contention) for fast direct typed tools (scene queries,
  views, checks, recipes, scene programs) with zero inner LLM. Edits save to a working copy beside the source file
  unless ``output`` or ``in_place=true`` is passed; ``angelo_close_file`` saves and exits the worker. Unreviewed
  ``angelo_execute_python`` is refused in background mode, and enterprise policies (``AllowLocalCLIAccess``,
  ``AllowExternalApps``, ``ExternalApps``, ``AllowExternalAppSteering``, ``RequireAskForEdits``, ``AllowAutoApproval``)
  are enforced.

An external AI app (Claude Code, Codex or any MCP client) works with Angelo's agent on a ``.blend`` without Angelo's
window, exactly as it does with the window (``external_mcp.rst``, "Working through Angelo's agent"). Maintainer: "Headless
to me just mean don't open the window, but it should still interact with Angelo." Agreed design (coordinator,
2026-11-18): **the real Angelo app on that file, its window kept off screen.** Connections, model, routing, policies,
instructions and checks are the window's own, because it *is* the app: no new credential path, no second agent stack.

.. contents::
   :local:


Shape
=====

::

   MCP client --stdio--> angelo_mcp.py (the launcher, one per client session)
     angelo_open_file {"file", "caps"}   (an agent tool: external_mcp_hidden)
       -> refused while any other Angelo of this user runs (the app uses that window)
       -> working copy beside the source (hidden_copy.claim): the session's output
       -> <Angelo binary> --disable-autoexec <working copy>   (a GUI process, not --background; its own session)
            environment: ANGELO_HIDDEN_AGENT=1, the session id, the launcher's pipe (fd, or Windows handle), the source path, the caps,
            the app's label (headless_window.hidden_environment); read once at register, then removed
            pipe: its first line names the session (else the app ends); then close / show / decline
            register (Python, before the window shows): take the state folder's GUI lock or end, hide the app
     angelo_send / angelo_read / angelo_stop / angelo_scene / angelo_viewport / angelo_image / angelo_settings
       -> the hidden app's CLI socket, the same path as the person's window (external_agent)
     angelo_answer_approval {"card", "answer"}  -> decline only; approve answers needs_person
     angelo_show {}        -> the window comes up for the person; from then on it is their window
     angelo_close_file {}  -> the hidden app stops its turn, saves beside the source and exits

Everything after the launch is the window's code path: ``ExternalHost``, ``AgentChannels``, ``console.submit``, the
Controller, its approvals and Undo. The app is hidden, not changed.

**Launch flags (review S6).** ``--disable-autoexec`` only: a ``.blend``'s own Python never runs, because the app chose
the file, not the person. Everything else is the person's own app: their add-ons load and their connections and
network settings apply (no offline mode: the agent needs its connection), as in their window.

**What the hidden flag is (review 2, S1).** ``ANGELO_HIDDEN_AGENT`` and the session id are environment variables, read
in Python; the only C reader is Windows' GHOST, which creates the process's windows hidden while it is set (`On Windows`_), so it grants no C path either. The flag grants nothing: no approval and no permission. It only narrows (the endpoint
answers one app, the app hides and ends with its launcher). A process that inherited it would hide and then end,
because the pipe it names must start with that session's id from the launcher that made it, and the app removes the
variables from its own environment at register and makes the pipe's descriptor non-inheritable.


Lifecycle
=========

* **Start** only from ``angelo_open_file``, after the app's connection and the computer's kill switch are checked; the
  person's own *Allow apps* switch is Angelo's to apply, in the hidden app: with it off the app ends at once and the
  start says so. Refused (``window_running``) while any other Angelo of this user runs, read from the process list (a list that
  can't be read counts as one running; on Windows this user's processes in this Windows session whose image is an
  Angelo install's, ``carry_over_processes``), and while a window an earlier ``angelo_show`` released still runs (only
  a session the launcher still owns is exempt). Refused (``read_only``) when the file's folder can't be written,
  (``no_desktop``) on Windows when the launcher runs where no person sees a window (an SSH or service session), and
  (``process_list_unreadable``) when the list of running programs can't be read, said as such, never as an Angelo
  that isn't there. (Version carry-over asks a different question, whether this user's state folder may move, and
  counts this user's Angelo in any Windows session; ``carry_over_processes``.)
* **A start that never becomes the session is ended** (break-it MUST-1). ``open`` waits ``START_SECONDS`` for the app to
  answer as the session; if it never did (``HiddenWindow.seen``) and none of its windows shows, its close ends it
  through the launcher's own process handle after ``UNCLAIMED_SECONDS`` and discards the working copy, so nothing hidden
  and unowned blocks every later start. Windows only: GHOST hides from creation there, while a macOS app shows until its
  Python hides it. GHOST and Python start a hidden session by one rule (``headless_window.hidden_start``: the flag and a
  32-hex session id). **Even without its launcher** (a client that kills it mid-start): GHOST starts a watchdog with
  every hidden start, and the app's Python claims the start first thing at register (``AngeloHiddenClaim-<session>``,
  a named event only the launcher and the app know); a start still hidden and unclaimed after
  ``HIDDEN_CLAIM_WAIT_MS`` (180 s, past the launcher's own wait) ends itself: nothing of anyone's is in it. A claim
  that fails is a failed registration (below), never a session the watchdog ends later mid-call; when GHOST can't
  create the claim event it logs that, the claim then fails, and the start becomes the person's window the same way.
  **After the claim**, a main thread that hangs (another add-on's register, a library on an unreachable share, a
  load_post handler) can't end the session when its launcher is gone, nor can an end that hangs (a save to a share
  that stopped answering): from the pipe's own thread, a session still hidden ``ORPHAN_SECONDS`` (65 s, what a living
  launcher gives it to stop, save and quit) after its pipe ended is ended (``headless_window_pipe``), on macOS and
  Windows. Only its edits up to its last save are beside the source (saves run as it works: none while a card waits
  or during the hang). Never a shown session: the launcher's ``show`` closes the pipe right after its line, which
  hands the session to the person, so no watch starts after it, however long the window takes to come up; the
  person's window is never ended from there. The pipe's reader starts **before** the claim, so a start whose
  registry or lock reads stall after GHOST's watchdog stood down is still watched. **Without the app's Python lock**:
  that watch runs on a thread of the app, which a native call holding the lock while it blocks (a library read from
  an unreachable share) starves. So the launcher also starts the session's **warden** (``headless_window_warden``), a
  process of its own running the launcher's bundled Python, out of the client's job as the app is. It waits while the
  launcher runs; once the launcher is gone it gives the session ``ORPHAN_SECONDS`` plus ``GRACE`` (10 s, so the app's
  own watch, which logs why, goes first), then ends it through the checked KILL if the lock record still names that
  session and process. It lets a shown session go and exits once the app ends. A session
  whose registration fails becomes the person's window in one coherent state (``headless_window_reveal.abandon``):
  the session forgotten, its events closed, the state folder held as a window's (or, when another Angelo holds it,
  this process quits), then its window shown.
* **One GUI Angelo per state folder (``headless_window_lock``).** Every GUI Angelo on macOS and Windows, the person's
  window included, takes an exclusive lock on ``gui.lock`` in the state folder at register and holds it for its life
  (on Linux no hidden session exists, so a launch consults no lock: ``headless_window.supported``): a ``flock`` on
  macOS, a ``LockFileEx`` byte at ``WINDOWS_LOCK_OFFSET`` on Windows (`On Windows`_); the kernel releases it however
  the process ends, so it is never stale. Its record holds the pid, the process's start time and
  the hidden session's id (none for a window). A hidden session that can't take it at once ends before it does
  anything: this covers two launches in the same instant, which the process check alone could not.
* **One app.** While hidden, the CLI endpoint answers only the app that started the session
  (``headless_window_app.foreign``); others are told it works for another app.
* **Every end** (``angelo_close_file``, the launcher's pipe ending, SIGTERM, ``IDLE_EXIT`` of 10 minutes without a
  call, a cap): stop the running turn as the person's Stop does, withdraw its cards (declined: nobody will answer
  them), wait up to ``STOP_WAIT`` (15 s) for the turn to settle, save beside the source, quit
  (``headless_window_app._finish``). Nothing is left running. **A save that fails at the end never quits**: the window
  comes up for the person with the unsaved work instead (Angelo's quit operator does not ask).
* **Saves.** The working copy beside the source is already named as the session's output (``<name>.angelo-<n>.blend``),
  and the hidden app saves it in place as it works: within ``SAVE_IDLE`` (2 s) once the agent is idle, and at least
  every ``SAVE_BUSY`` (20 s) while it works, so a crash or a kill keeps the edits up to then; and at every end. A
  change counts once the app has sent the agent work (or a turn ran): Blender's dirty flag, or a depsgraph update
  that changed data (a scene, object, mesh, shape key, particle setting, material and the like; never the file's own
  load, a selection or a playback frame), so an unedited copy is never saved. Nothing
  is saved while a card waits: what its call staged is not approved. No ``.blend1`` (the save-version preference is 0
  for that save, then restored with the preferences' own dirty flag, so the person's preferences are not rewritten).
  Never the source: a save is refused unless the open file is a different file in the source's folder. Saves run
  through ``edit_tool_hold.guarded``: never while an operation is half-made. The launcher removes the copy only while
  it is still the unedited one it made; an edited copy is the output.
* **One authority before any signal** (review 4, M-A). Whether a process is still a hidden session is read from the
  state folder's lock record alone: it must name that session id and that pid, and the pid must verify (this Angelo
  binary, the same start identity: its start time as ``ps -o lstart=`` prints it with ``LC_ALL=C`` and ``TZ=UTC``, so
  writer and reader agree whatever their locale and time zone, and a record an earlier build wrote still verifies).
  Both are read from the kernel (``process_identity``: ``sysctl`` and libproc on macOS, ``/proc`` on Linux,
  ``GetProcessTimes`` and ``QueryFullProcessImageNameW`` on Windows, in the same text), never by running a program: every launch reads its own at register, on the main thread, and the 2.0.1 final's ``ps`` there
  failed the offline GUI fixtures, which refuse any process at start-up. The launcher (``HiddenWindow.live`` before
  each END or KILL), the person's launch and End That Work all re-read it first
  (``headless_window_lock.live_session``). A record that names no session (the person's window), can't be read or
  doesn't verify is never a reason to signal: the launcher lets the process go. The identity is read before the lock
  is taken, so a record is written at once, and a released lock's record is cleared.
* **The person's own launch reveals the session** (``headless_window_lock.hand_over``). While a hidden session holds
  the state folder, the person's launch sends it REVEAL (``headless_window_signal``: SIGUSR2 on macOS, the session's
  named event on Windows): it comes up as the person's window, its turn, cards and chat
  as they are (nothing is declined or ended), and the second launch ends, so one Angelo holds the folder. Its chat
  shows the app's **External: <app>** conversation for this file, with its turn, its waiting card and Stop
  (``headless_window_relay.show_chat``), never the person's last chat; a waiting card taller than the chat opens
  at its top (chips and the whole title), with the pointer to its buttons (``approval_wait.request_reveal`` ``start``). Each hidden session is a relaunch, which
  restores the app's conversation waiting for the file it worked on before; the app's next call, and the reveal,
  move it to a fresh one on this file first (``external_agent._current``), so it never says to open another file. A hidden session never opens Angelo's
  first-launch surfaces (the setup card, the start panel, the welcome, an update's settings import), even once
  revealed: they belong to the person's own launch, which still shows them, since none is marked as seen. The same
  happens when the person launches Angelo from Finder or the Dock (LaunchServices reopens the running hidden app
  rather than starting a second one: its reopen AppleEvent reveals it, ``headless_window_appkit.on_reopen``), opens a
  file in it from Finder (a file the session didn't open loads: ``_loaded``), or it becomes visible any other way.
  While the reveal is awaited the launch keeps trying the lock, so a session that ended instead never shows a busy
  dialog. A session that hasn't
  come up within ``REVEAL_SECONDS`` (10 s; a long operation can hold its tick) is **never ended on a timer**: a
  dialog names the app and the person chooses *End That Work* (END, SIGTERM: it stops, saves beside the source and quits;
  after ``END_SECONDS``, 45 s, still that very session: KILL) or *Quit This Launch* (which withdraws the reveal it
  asked for: CANCEL, SIGUSR1). A record that doesn't verify (re-read
  for up to 2 s while its holder may be writing it) is never acted on: the person is told, and this launch quits;
  Angelo **never starts without the lock** while a hidden session holds it. The person's own other window holding
  the lock is left alone (two of their windows are theirs to run, as in Blender).
* **The person's choice is asked on Angelo's card** (``headless_busy_card`` on ``card_host``, driven by
  ``headless_window_busy``; 2.2.0). ``hand_over(defer=True)`` sends the reveal and answers a ``Choice`` at once, which
  the card follows on a timer (``Choice.reveal_step``: never a wait on the launch's main thread, which Windows shows as
  "Not Responding" after 5 s): the card says Angelo's work for the app is coming up; the session's window coming up
  ends this launch; the folder freeing starts Angelo again; after ``REVEAL_SECONDS`` it asks, or, when the reveal
  couldn't be delivered, says this launch can't reach it. The card names the app ("Claude Code", never its label,
  ``external_app_names``) and keeps one place, centred as it asks. The add-on
  then registers nothing else (no chats, no CLI listener, no layout: the folder is not this launch's), the start-up
  layout stops (``waiting``) and builds no tabs, so the card shows at once instead of waiting
  ``studio_workspaces.STARTUP_LIMIT`` for that build (``no_startup_build``), Blender's splash closes and the 3D view fills the window under an opaque backdrop with
  the card: it names the app, offers *End That Work* and *Quit This Launch* (each names what it acts on: a bare
  "Quit" took Blender's word, which read as ending the work in German and Swedish; ``test_native_card_choice_labels``
  holds every card's choices apart in every language; Quit This Launch is the primary answer: Escape and a bare
  Return quit; End That Work takes a click, or Tab then Return), then shows *Ending that work* with a spinner while END and, if
  needed, KILL are followed on a timer, and says so if the work couldn't be ended. Once the folder is free the
  launch starts Angelo again with its own program and arguments and exits, so Angelo's start-up keeps its usual
  order. A held folder that doesn't verify gets the same card with *Quit This Launch* only. The card is centred
  as it asks and keeps that size and top through *Ending that work* and could-not-end. The window closed without an
  answer counts as Quit. A launch with nothing to ask is unchanged. **Never stuck**: any error on the card's path, no
  3D view, or a window that draws ``DRAW_FRAMES`` frames without the card laid out falls back to the platform's dialog
  below, whose End That Work is followed on a timer too (``BACKSTOP`` only for a window that never draws).
* **After show**, in this order: the record names no session, a second REVEAL or CANCEL is ignored and END is the
  app's own (macOS: Blender's SIGTERM; Windows: the session's events are closed; if the record couldn't be rewritten,
  END keeps the session's saving handler), the session's handlers and App Nap activity (Windows: its power-throttling
  opt-out) go, and the window comes up: a regular app again, checked, and tried again on short
  ticks until the switch takes. The lock is released only by the process's exit, never before its quit.
* **One session per call on the launcher** (2.3.0, Codex reviews of b54b5e18e7b, 5c943aa4dd4 and 3cacfe467e4). An
  MCP client's calls run on threads of their own. An open **reserves** its start in one step under
  ``HiddenWindow.lifecycle`` (``phase`` starting, a new ``epoch`` and the attempt's own ``ready`` event); a second open
  of that file joins it, another file replaces it. Every change (a start installed or ready, a show, a close, a
  take-over) happens under the lock, held for the change only; a tool call takes a ``ticket`` (epoch and file) first
  and acts only on that session: show and decline on a ready one, status and close on a starting one too (a close then
  cancels the start; a status says ``starting``). The slow parts run outside the lock, bound to their attempt: the
  handshake and readiness (an app that exits before its first line ends that start and discards its untouched copy),
  a close's waits, show's status reads. One attempt's end wakes only its own waiters and never marks another ready.
  **Ownership is read back**: once the app answered, a readable lock record naming that very process with no session
  means the person has it (their launch, a file they opened, a failed final save); it is let go with its file and
  reported (``window_running``) while that window runs, also before an open of another file would detach it. An
  unreadable record is never a take-over. **Close says what happened**: ``closed`` only once the app quit, ``not_closed``
  when its record says the window is the person's, ``unknown`` when it runs on and its record can't tell. End That Work
  takes a window that came up, in any phase, as revealed. **A decline is confirmed on its own session**: a read after
  the session was revealed, closed or replaced is ``unknown``, never ``declined``.
* **One decision on a show** (``headless_window_handover``). The app's pipe thread decides on the launcher's show line
  at once, under one lock with the session's ending: an end already begun (its cap, a close, the person's End, idle)
  rejects it, otherwise it is accepted and no end begins after it; the main thread brings the window up on its next
  step. The decision is written to ``<state folder>/hidden-handover-<session>`` (before it holds: one that can't be
  written is no decision) and kept for the app's life, so every forced end reads it until the app ends; a launcher
  that misses it reads the record back (that very process, no session: accepted). The launcher's ``show`` waits for it
  (``HANDOVER_SECONDS``): accepted, the warden is stopped, the pipe closed and the window reported; rejected, the
  session ends with its edits saved and ``ending`` is answered; undecided (the app's Python held), ``show_pending`` and
  nothing changes until it decides (a later accepted show is then read back as the person's take-over). An accepted
  show is reported as the person's window while it runs, and the person's own launch in that instant waits for its
  reveal for as long as the decision stands, with Quit This Launch offered. A take-over while the file still loads
  ends that open as the person's window (``window_running``). A show whose app ended first, or quit on its own as the
  line went, answers ``ended``; a line a running app couldn't take ends it as a close does (``handoff_failed``). A
  forced end (a close, End That Work, the warden, the pipe's orphan watch, an unclaimed start's last resort) and a
  hand-over (the app's show or the person's own reveal) exclude each other: each publishes the session's one
  decision, the first wins, and no launcher ever removes it while the app lives. A decision still being written is
  read again for up to ``SETTLE_SECONDS``; one that never reads whole is no end. End That Work that meets an accepted
  show follows that window up as its own reveal, with Quit This Launch. An orderly launcher end (the client quit)
  admits no new open, its first included (read under the lock an open reserves under), and waits, bounded, for its
  opens, its closes in progress and its reapers to clean up. A detached start that runs on, neither its
  session's nor the person's by its record, is reaped later: its untouched copy goes when it ends. The warden
  and the pipe's orphan watch never end an accepted hand-over; a rejected show is no hand-over for either. **The
  person's answer speaks last for their launch's own reveal**: the Windows listener puts every request signalled at
  once into one message (REVEAL, CANCEL, END), so the main thread drains a reveal and its answer together, and
  ``headless_window_app.person_last`` lets Quit This Launch withdraw, and End That Work supersede, a reveal by the
  person, while an app's ``angelo_show`` stays the app's hand-over. Closing the busy launch's window is Quit This
  Launch. **One state folder**: a launcher given ``--state-dir`` (as Copy Setup writes it) passes it to the app as
  ``ANGELO_STATE_DIR``; without it the app finds its folder as the launcher did.
* **Caps, visible.** Per session: working time (default 60 minutes) and spend (dollars; tokens when set), counted
  across every conversation the session had (a new chat counts with the old one), by the one meter a goal round's
  budget reads too (``goal_probes.usage_now``): the usage ledger, then what the running request has reported that the
  ledger doesn't hold yet, so a long turn stops at its cap before its receipt is posted. The ledger is read first (a
  request is marked finished before its receipt is counted), so a request is never counted twice. A ledger that can't
  be read counts as past the spend cap. Every
  ``angelo_read`` state carries ``session: {hidden, caps, used, output, ending}``. The ceiling is ``DEFAULT_CAPS``;
  the app can only lower it (``caps_from``). The launcher also ends the session on its own timer at the time cap plus
  ``QUIT_SECONDS``, whatever the app does (``HiddenWindow.timer``).


Relayed approvals
=================

With the window, approvals stay in Angelo. Hidden, nobody can press a card, so each card is relayed to the app **in
full, read-only** (``headless_window_relay.relayed``): ``angelo_read``'s ``state.approval`` gives the tool, why it asks
(``approval_wait.reason_text``), the exact script (its full text) or the edit's exact arguments, the choices the card
offers, and ``card``: a name for this exact card (a hash of the call and its invocation digest) that can only
decline. ``state.needs`` says the person must approve.

* **Decline** (``angelo_answer_approval {"card", "answer": "decline"}``): narrowing, so safe from a model. It travels
  on the launcher's own pipe, declines that card only if it is the one waiting, and is recorded in the chat:
  *Declined <tool>, answered through <app>*.
* **Approve** answers ``needs_person``: the app tells its human and calls ``angelo_show {}``. The hidden app becomes a
  regular app again (Dock icon, menu bar), unhides and comes to the front with the card (``angelo_show`` answers
  ``shown`` and ``front`` as the app reports them for this session, ``headless_window_reveal``, waiting up to
  ``SHOWN_SECONDS``: a window the system kept behind is said to be on the taskbar, never claimed in front); its cards' shields start
  again (``approval_arming.restart``: a card drawn while nobody saw it has spent its shield), so the person's first
  press can't land on Approve. From then on it is the person's window: their approvals, their file, the app's calls go
  to it as to any window. It keeps the state folder's lock as a window (no session); the pipe, idle and caps no
  longer end it; the launcher lets it go and never ends it or removes its file.
* **Standing consents** made earlier in Angelo apply as in the window: *Always allow* (global, Auto chats, connected
  apps' chats included once the person gave it in 2.0.1 or later) and the conversation's *Allow for this session*
  cover Angelo's agent's scripts there while hidden too, because it is the same app and the same conversation rules.
  The relay never creates one.

Later: approving from the app
-----------------------------

The first design (``angelo_answer_approval`` approving with a single-use id bound to the call's digest, through a
narrow C relay scope) failed its break-it review (2026-11-18, ``mcp-headless-design-review-1``):

* **M1.** The answer was a model-callable tool with the id in the model's context: an MCP client that auto-approves
  tools, CI, or injected content would approve with no human; even an honest model paraphrases the script. A later
  design keeps the id in the launcher and asks the app's human through MCP ``elicitation/create`` with Angelo's own
  text; only an elicitation accept reaches the pipe; clients without elicitation use ``angelo_show``.
* **M2.** A new grant nobody granted: it needs an off-by-default per-app consent pressed in Angelo (and read by C),
  with ``RequireAskForEdits`` and ``AllowAutoApproval: false`` forcing the person.
* Also needed then: a C ``hidden_session`` latch from argv parsed only before ``--``, cleared on the first window show
  or real input; the digest bound to document and scene (S7); and the S3 caveat that a C relay scope is not the only
  Python path to ``approve_tool``.


On Windows
==========

Every macOS piece has a Windows counterpart behind the same interface (2.3.0):

.. list-table::
   :header-rows: 1

   * - Piece
     - macOS
     - Windows
   * - Hiding
     - AppKit from Python: activation policy Prohibited at register, windows ordered out on 50 ms ticks
       (``headless_window_appkit``)
     - Native: GHOST reads ``ANGELO_HIDDEN_AGENT`` once when its system starts, before any Python (Blender's first
       ``ShowWindow`` runs while the start-up file loads, so Python can't prevent it), and creates every window
       without showing, raising or activating it (``GHOST_SystemWin32::isHiddenStart``, ``hidden_show_cmd_``);
       Blender's state and order calls are kept for the reveal. The registered window message
       ``AngeloRevealHiddenWindow``, which only the app's own Python sends (``headless_window_win32.show_app``),
       shows each window in the state Blender asked for and brings it to the front; any window shown by any means
       ends the hidden start for the process. A hidden window has no taskbar button and never takes the focus. Upstream
       Blender (``main``, 2026-11-25) has no hidden start to align with: the nearest is ``--no-window-focus``
       (``GHOST_System::window_focus_``), which still shows the window, behind the others. GHOST hides only by
       Python's own rule: the flag and a 32-hex ``ANGELO_HIDDEN_SESSION``.
   * - Keeping it fast
     - App Nap activity
     - Power throttling off (execution speed and timer resolution, which Windows 11 applies to a process whose
       windows are all hidden), handed back to the system at show
   * - The GUI lock
     - ``flock``
     - ``msvcrt.locking`` (``LockFile``) on one byte at ``WINDOWS_LOCK_OFFSET``, far past the record: Windows locks
       are mandatory, so locking the record would make it unreadable to the person's launch
   * - Hand-over
     - SIGUSR2 / SIGUSR1 / SIGTERM / SIGKILL
     - Auto-reset events ``Local\AngeloHidden-<session>-reveal|cancel|end`` (the session's id is the secret its
       launcher and the user-only lock record hold; an event that already exists is never listened to); REVEAL first
       allows the app to take the foreground (``AllowSetForegroundWindow``). The events' access list is this user's
       only, labelled High when the session is elevated, as the pipe is (a non-elevated launch can't reach it and is
       told so). KILL opens the process, re-reads its start identity and its image (Angelo's executable in an Angelo
       install) on that handle and terminates that handle only. ``os.kill`` is never used (it is
       ``TerminateProcess`` for any number there).
   * - Process identity
     - ``sysctl``, libproc
     - ``GetProcessTimes`` (an exited process has none) and ``QueryFullProcessImageNameW``
   * - The launcher's pipe
     - an inherited descriptor (``pass_fds``), its own session
     - the read end's handle, inheritable only through ``PROC_THREAD_ATTRIBUTE_HANDLE_LIST``; ``CREATE_NO_WINDOW``
       (``Angelo.exe`` is a console program), ``CREATE_NEW_PROCESS_GROUP``, ``STARTF_FORCEOFFFEEDBACK`` (no busy
       cursor) and ``CREATE_BREAKAWAY_FROM_JOB`` (a window ``show`` gave the person outlives the client's job;
       inside the job when it forbids breaking away)
   * - The person's other launch
     - their launch, and a Finder or Dock launch (a reopen AppleEvent)
     - their launch of ``Angelo.exe`` or ``Angelo-launcher.exe`` (Start menu, Explorer): always a new process,
       which reveals the session through the lock
   * - Their choice when it doesn't come up
     - Angelo's card; ``osascript`` dialog only as its fallback
     - Angelo's card; a task dialog with the same buttons (*End That Work*, *Quit This Launch*) only as its fallback; "told only"
       names Task Manager

Known limits
============

* ``angelo_show`` under Claude Desktop on Windows is not proven on a test machine (none has Claude Desktop, and
  2.2.0 adds no new sign-ins); Claude Code's is (``check_mcp_hidden_window_windows.py --claude-show-only``). Whatever
  the client, the answer says whether the window came up and whether it is in front, never more than the app saw.
* The cap ceiling is ``DEFAULT_CAPS``, not yet a setting the person changes in Angelo (review 2, S3).
* An unedited working copy left by a launcher that was killed outright stays beside the source until removed by hand
  (review 2, S6); a hidden app that ends normally saves into it, and an unedited one is removed by its launcher.
* Hiding is AppKit from Python: the activation policy Prohibited at register (before Blender's window setup) and
  windows ordered out on 50 ms ticks for the first two seconds; the macOS proof measured no window on screen and no
  focus change in 1,762 samples (review 2, S7).
* Windows: only this user's processes in this Windows session (its WTS session) count, and only when their image is an Angelo install's,
  so another account's Angelo or another program called ``Angelo.exe`` never refuses a start; a list that can't be
  read still does. The events are in the Windows session's namespace (``Local\``): a launch in another Windows session
  can't reach them, and the person is told so on the card (never a silent exit). An app started inside a client's
  job that forbids breaking away may end when the client quits: ``angelo_open_file`` and ``angelo_show`` say so
  (``ends_with_app``).
* Claude Desktop gets the same tools as any connected app; its ``angelo_show`` on Windows is the unproven case above,
  never refused: a show that doesn't come up says so (``shown``/``front``), and the person's own launch still
  reveals the session (Codex b54b5e18e7b SHOULD 5).
* The hand-over is coordinated by this user's named claim event and the registered reveal message; another process
  of the same user that pre-creates or signals them can make a start fail into the person's window, or bring the
  window up early, never end it, and the window's visibility rests on Windows honouring the show. A start whose
  window can't be shown after its tries (one timer per try, ``SHOW_TRIES``) ends (``fail_visible``; SHOULD 1).
* Requests carry no launch identity: with two of the person's launches waiting on one hidden session, one launch's
  Quit withdraws every person's reveal drained with it; the other launch then asks again on its own card. The Windows
  listener batches the requests signalled by one wake, sampling the other events once, at no wait, when a request
  wakes it: an answer signalled after that probe (even before the reveal is queued) can arrive in a later drain than
  the reveal, after it was committed: the window comes up and the launch that answered ends. A second open of a
  file being started waits for that start up to ``START_SECONDS`` plus the time a replaced session gets to end; a
  start that needs longer answers the joining call ``unavailable`` while it goes on. An open waits up to the same end
  budget for a session a close took out (one Angelo per state folder), then answers ``busy``.
* Keyboard reach (Tab) counts a control drawn partly in view as reachable: a Decline cut by the transcript's edge
  takes focus without scrolling it whole into view; the pill's click brings the whole action row into view.
* A start's setup releases what it took on an ordinary failure (the copy, the pipe's ends, a refused launch). Failures
  that need the process to run out of descriptors or an internal error after the app was spawned (wrapping its pipe,
  starting the cap's timer) may leave that start's process or copy behind; nothing of the person's is in either.
* Under one thread schedule, a start's first line can be written after a close took its pipe and before a new start
  installed its own; the new start's app then refuses that line and the start fails (it can be opened again). A start
  cancelled after its last check and before its app was installed can still be starting while the next open launches;
  whichever takes the lock first runs and the other start fails the same way. A
  decline that meets its card's expiry in the same instant can be recorded either way (it does not run), and two
  overlapping declines of one card share one record.
* A hand-over decision that can't be written beside the lock record (a full or unwritable state folder) is no
  decision (a passing write error is tried again, ``PUBLISH_TRIES``): the show stays undecided (``show_pending``),
  and neither a forced end nor the person's own reveal goes over it, so the session works on hidden until its idle or
  time end saves it (End That Work answers that the work couldn't be ended). A decision still being written is read
  again on the thread that needs it, the app's main thread included, for up to ``SETTLE_SECONDS``.
* A forced end (KILL after ``END_SECONDS``, or the launcher's last resort) re-reads the record just before it; a
  failing final save that turns the session into the person's window in the instant between that read and the signal
  can still be ended. Its edits up to its last save are beside the source.
* A lock record that can't be rewritten when the session is shown (a transient I/O error) keeps the session's END
  handler on Windows (its listener runs on, but the tick that consumed requests has stopped, so a later END is not
  taken); the launcher and End That Work re-read the record before each signal, and only one that still names the
  session and verifies is acted on, so a forced end can still reach a window that came up then (SHOULD 2). A record
  the launcher can't read is never taken for the person's take-over.
* A standard approval card whose draw raises falls back to the plain card with its own text, its title first, then
  what changed since it was asked and until when it waits, or offers Decline alone when that text can't be built.
* A decline's confirmation is what the app's decline did (``declined``, ``expired`` or no longer waiting), recorded
  beside the lock record for that card; a card gone from the state without that record is never reported declined.
* The test-app overlay reads CMake's install rule by text shape: comments, list entries, variables and globs are
  handled or refused, but a clause split over lines (``EXCLUDE`` on the next line), a case-only rename on a
  case-insensitive disk, and a runtime script removed together with its runtime-list entry (left in the test app) are
  not modelled; the overlay is for test apps only, never an install (SHOULD 4).

Validation
==========

* Host tests: ``test_native_headless_window`` (launch command and environment, the pipe's session line, refusal while
  another Angelo or a released window runs, read-only folders, ``show`` letting the app go, decline only, the time
  cap's own timer, the launcher's wiring and tool contract), ``test_native_headless_window_app`` (every end with a
  busy turn: stopped, cards withdrawn, saved beside the source; saves as it works; decline; ``show`` with shields
  restarted; spend across chats and an unreadable ledger; the pipe's first line; failing closed without the lock),
  ``test_native_headless_window_lock`` (a real lock held by another process, ``flock`` or ``LockFileEx``: fails
  closed, no stale lock, the record readable while held, hand-over requests only a verified pid, in order, each
  carrying its session and start; the Windows dialog; the launch starts no process),
  ``test_native_headless_window_signal`` (the requests as POSIX signals, and on Windows as real events between
  processes: each reaches only its session, a squatted event is never listened to, KILL needs the very process's
  start),
  ``test_native_process_identity`` (start time, executable and this user's processes equal what ``ps`` prints, in any
  time zone or locale, without starting a process; on Windows a child's start in the same text, none once it ended), ``test_native_headless_window_relay`` (the card in full, nothing
  in it that approves), ``test_native_inflight_spend`` (a running request's reported usage reaches the caps; counted
  once when it finishes, also when it finishes between the meter's two reads; the goal round and the hidden session
  read one meter).
* macOS proof on Mac 1 (``check_mcp_hidden_window.py``; slot queue, the "Angelo Agent Test" profile and a fresh state
  folder, never a sign-in): no window, Dock icon or focus change while hidden; its views and captures draw; a turn
  runs through ``angelo_send``; a card is relayed, declined, and ``needs_person`` on approve; ``angelo_show`` hands the
  app to the person; the output is saved beside the source; the person's launch reveals the session; idle and cap exits.
* Windows proof on a held, signed-in bench machine (``check_mcp_hidden_window_windows.py``; never a sign-in): Claude
  Code opens a file without the window, has Angelo's agent work, looks and closes it; then the same steps as macOS,
  the person's launch through ``Angelo.exe`` and ``Angelo-launcher.exe``. A sampler enumerates top-level windows
  every 50 ms and counts the visible ones of every Angelo process and its children, and the foreground window's
  process. Angelo's agent starts Claude Code only from a folder no other account can change, so the proof runs a
  per-user copy of the bench's CLI, as an install is. It uses the machine's bench store, or the second one
  (``C:\angelo\bench\<account>-connections``) that its ``angelo-mcp-connections-dir`` metadata names.
  Measured 2026-11-26 on a GCP Windows Server bench machine (n1-standard-16, Tesla T4), the release-built MSI with the
  GHOST change: while hidden 670 samples over 38.5 s, no visible window of Angelo or its children, never the
  foreground, focus unchanged; the viewport drew; ``angelo_show`` brought the window up in front; both
  ``Angelo.exe`` and ``Angelo-launcher.exe`` revealed the session; close and the cap left nothing. A hidden
  session's start-up (``measure_hidden_startup.py``: ``angelo_open_file`` until it answers as the session, a warm
  start) was 3.93 s at p50, 3.95 s at p75, 3.99 s at most over 10 trials. The same measurement of the 2.1.0 macOS
  app on Mac 1 (Apple M4 Pro, 2026-11-26) was 1.56 s at p50, 1.59 s at p75, 1.62 s at most over 10 trials.
