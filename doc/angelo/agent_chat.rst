.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Native Agent Chat
*****************

The chat is the Coding Agent editor of ``scripts/addons_core/angelo_agent``: a
native GPU/font canvas on a Console editor subtype whose messages are never
Python input. The controller runs the official runtimes (Codex app-server and
unmodified Claude Code) as separate processes; the chat has no browser UI,
embedded terminal, shell, MCP server or computer-use tool (external AI apps reach
Angelo through its own MCP launcher instead, outside the chat: ``external_mcp.rst``). See
``agent_integration.rst`` for the architecture and ``native_editor_build.rst``
for the editor identity, input buffers and build.

Launching a scratch session
===========================

Build the development app (``native_editor_build.rst``), then, from the
repository root::

   ANGELO_STATE_DIR=/tmp/angelo-chat-state \
     ../build-angelo-native/bin/Angelo.app/Contents/MacOS/Angelo \
     --factory-startup --python scripts/angelo/launch.py

``launch.py`` enables the add-on for this session only and opens the chat.
``ANGELO_STATE_DIR`` isolates chats, snapshots, attachments, task memory and the
default file workspace, not accounts; automated fixtures also set
``ANGELO_CONNECTIONS_DIR`` so they never change the person's connections.

Editor and conversations
========================

* The editor picker lists Coding Agent under its own AI heading. Python Console
  stays in Scripting, Shift+F4 always opens Python, and Python history and chat
  drafts are separate buffers.
* Angelo starts in Director Mode with the chat beside a decluttered 3D view
  (``generative_studio.rst``, "Director Mode and chat operation"). The chat's
  View menu also docks it left or right, pops it out into a normal OS window and
  returns it to the dock. The chat is its own editor area, never an overlay.
* The conversation menu switches chats and starts a New Chat; each keeps its own
  history, native runtime sessions and draft. Histories and settings live in the
  state folder, outside the .blend file; unsent drafts and attachments are kept
  in memory only.
* A chat is named by the person (Rename in the Conversations list) or, without a name of its own, by the first
  request it worked on (``conversation_name``): that request's first sentence, then its first clause, cut to 44
  columns with an ellipsis where the words had to be cut. The name is data, never translated and never sent to a
  model, and it is worked out again from that same request, so it never moves between saves. A chat a connected app
  drives is named by the app's first task, not by the "Message from …" frame Angelo puts around it, so two sessions
  of one app are told apart; one that has sent nothing yet keeps "External: <app>". Angelo's own requests never name
  a chat (a goal round, a worker-done event, a continuation, an accepted preview, a plan card's Go, whose text is
  the plan), and neither does a steer. The person's name is saved in the chat's own file as ``title``
  (``conversation_title``), so it survives a restart and a chat list rebuilt from the chat files; an empty name
  brings the automatic one back. A chat with nothing to name yet reads "New chat". ``test_native_conversation_name``
  holds these rules for each kind of first request (the person's, an app's task, a worker's brief, a fenced paste, a
  long paragraph, a plan card's Go).
* More than one Angelo window can share one state folder (``session_lease``: the window that has a chat open owns its
  file, every other window reads it as a view), and each ``ANGELO_STATE_DIR`` profile has its own chat list and names.
  A chat another window has open is named in that window and refused here, saying which one holds it; one open here
  is named at once, and its chat's file gets the name when the window or worker that holds it lets go
  (``conversations.owed``, written by ``conversations.write_pending`` from a timer for up to two minutes). Two windows
  write the whole list each holds (one temporary file, one replace: never a torn list), so the last write wins for the
  chats a window does not have open, and that window shows the name it last read until the chat is opened there; the
  chat's own file still holds the person's name, and the automatic one is the same request's, so nothing is lost.
* The conversation menu's search finds a chat by its title, the person's requests and (2.1.0) Angelo's replies
  (``conversation_search``: the newest replies within the same budget as requests). Without a search the list is
  grouped by when each chat was last used: Today, Yesterday, Previous 7 days, Previous 30 days, Earlier (local
  calendar days, ``conversations_layout.GROUPS``); headings are never keyboard stops. Chat-list activity and deletion
  labels always include a day (Today, Yesterday or the full date via ``ui_formats.format_when``). On Windows, displayed
  times and calendar day grouping use the operating system's time zone rather than a process ``TZ`` override; other
  hosts use the standard library's local clock. Without a search, a scope bar
  at the top of the list (``conversation_scope``) filters between **This file**
  and **All chats**: saved ``.blend`` files open on **This file** while unsaved
  scenes open on **All chats**, and searching always covers every chat. Each
  index record in ``conversations.json`` stores ``document`` (or ``""`` when
  unbound) and ``document_id`` (the 32-hex ``_angelo_document_id`` when known);
  matching prefers ``document_id`` (surviving renames, Save As, symlinks and
  case differences without false-matching a different file at the same path) and
  falls back to string-normalized paths without statting historical paths.
  Legacy profiles without ``document`` are backfilled lazily once when the
  Conversations popover opens via ``session_journal.read`` (zero startup I/O),
  and Delete → Undo preserves scope membership.
* **@-mentions** (2.1.0, ``composer_mentions``, ``composer_mention_ui``): typing ``@`` at the start of a word lists
  the chat scene's objects, collections and the file's own materials whose names match what follows (names starting
  with it first, at most eight). Up and Down move, Return, Tab or a click inserts ``@<name>`` through the composer's
  own insert (one Undo), Escape closes the list and editing goes on. A pick never changes the selection. It is
  remembered by the item's session id, so an item renamed before Send is still the one meant: the request's
  observation carries ``mentioned_items`` (kind, current name, the name as written when it differs, an object's
  handle, a collection's object count, ``missing`` for a deleted item), an event field sent with every message
  (``context_ledger.EVENT_OBSERVATION_KEYS``). Objects named literally are flagged in the objects list as before. A
  worker's chat resolves no picks (its document is a copy with other ids). Not on the Rules page.
* **What the chat paints over its own controls takes every interaction inside it** (2.2.0, ``chat_covers``,
  ``chat_cover_input``): the @ list (over the transcript and the Changes pill), the blocked-tool notice (over the
  pills), the approval pointer (over transcript rows), the Rules page (where it paints, however short the viewport), a
  tooltip (the disabled Send's over Changes, the Fast mode tip, or a + menu tip) are covers. A menu tip owns its
  rectangle even where it extends past the panel or appears under a stationary pointer. Its text may shorten
  to fit above or below the anchor, so the anchor stays clickable and keyboard-accessible. If neither side holds a
  whole tooltip line, the picker keeps the anchor and leaves out the bubble. Each cover takes its
  rectangle out of every hit drawn before it (``canvas_focus.occlude``: draw order is z-order), so neither the
  pointer, Tab nor C's consent regions find a control beneath it; its own controls go first, and an inert hit takes a
  press on the rest of it. What is painted later and is no cover (the composer) takes its rectangle from the covers
  and hits before it (``paint_over``), so input follows paint order. With the pointer on a cover only the cover
  answers: a press goes to its hits and a move to its hover; a stray release, a double-click, a file drop, the wheel,
  the trackpad and other buttons move nothing beneath it, while a gesture begun beside it keeps only its own motion
  and release. A painted popover tooltip also takes pointer events while the popover is open. A popover that closes
  keeps its panel and tip as covers until the next frame, and a popover key acts
  only on a row it still shows. The open @ list has first refusal on its keys (Tab picks its row). A transcript-bar
  drag pages only when its release lands in that chat. A timed cover's controls come back when it lapses (one
  cancellable redraw per chat, the area looked up through ``live_windows`` when it fires). A reveal's shield pads the
  pointer pill as painted. C gets the keyboard focus only for a control the frame still shows (a popover's too), a key
  held on a control that went is let go (its arm too, so it never fires when the control comes back before the
  key-up, and when the window loses the keyboard: ``chat_input_routing.window_left``), the chat acts on Return's own
  press only—and on Space's own press wherever Space activates a canvas or popover control (such as Fast or
  Approval)—never its auto-repeat (no send, newline, @ row or popover control: a key held through a click into the
  draft, another pane or a closing popover does nothing; ``composer_input.fresh``). Its own press is one made while
  the key was up, as the chat's window recorded it (``canvas_focus.note_key``, every event the window's chat handler
  sees; a platform's repeat flag alone is not trusted: X11 resets it when the pointer re-enters a window), and a
  control's activation belongs to the press that armed it: a release after another press of the key (its first
  key-up over another editor) fires nothing. A held Space still types in a popover's search or rename field; a held Tab
  commits no @ row (Shift+Tab, which the list declines, keeps navigating). A key silent for ``canvas_focus.STALE`` (1 s;
  auto-repeat is faster) was let go where the window could not see it, so a missed key-up costs no deliberate tap
  made more than a second after the key's last event (one made sooner counts as held: see the limits below).

  Stated limits (the chat's window sees only its own events), each against 2.2.0, which sent the draft on every
  Return repeat and fired an armed control on any later key-up of its key:

  - A modal over the 3D view (What's New) that takes a key-up and the next press: an armed Send can still fire on the
    second key-up over the chat. 2.2.0 does the same in this corner.
  - X11 with click-to-focus: a repeat the system no longer flags, in a window that never saw the key go down, counts
    as one press (one send at most). 2.2.0 sends on every repeat there.
  - Tab held over another editor and brought over the chat moves the chat's focus on its repeats, as in 2.2.0; with @
    suggestions open its repeats do nothing (2.2.0 picks the highlighted row; the X11 case below excepted), while held
    Shift+Tab still navigates.
  - A Space repeat only the window's record knows is held arms or activates no chat or popover control (closed:
    ``own_press`` / ``composer_input.fresh``); text fields keep repeated spaces, as in 2.2.0.
  - A key-up the chat's window never saw (a modal over the 3D view took it): a fresh press of that key within a
    second of its last event counts as held, so that press arms nothing new, and its key-up can fire the control the
    first press armed (2.2.0 sends once in this sequence too).
  - A press the chat's window never saw (the first key-up seen over another editor, then a modal over the 3D view
    takes the next press): that press's key-up over the chat can fire the control the first press armed, as 2.2.0
    does.
  - X11 with a repeat delay over one second and the pointer leaving and re-entering before the first repeat: that
    unflagged repeat counts as a press (one newline or send; a held Tab with @ suggestions open picks the highlighted
    row once); 2.2.0 acts on every repeat.
  - An interface lock (a queued render) hides the window switch from the chat: an armed control can fire on the
    key-up after it, as in 2.2.0.

  Any frame that fails to draw (its offscreen included) withdraws the chat's regions from C. A cover's own controls that overlap go by paint order, and a closed popover stays a full
  cover until the next frame. While any panel other than a tooltip is on the chat (the @ list, a notice, the approval
  pointer, the Rules page), no grant in the chat takes a press: C asks for a fresh move onto it once the panel goes,
  and a grant that was under the pointer when the panel came stays out until the pointer leaves it once. A timed
  shield (an approval's reveal, a renewed card) is no cover: as before, its inert hit takes the press first and the
  grants under it stay C's regions, whose own second of arming runs with the shield's; a grant on a pixel a cover
  paints, or overlapping a control a cover cut, is left out. Known limits as in 2.1 (unchanged by the covers): the
  grant hint ("Move onto the button") is no cover, so what it paints over keeps its input; a popover another window's
  popover displaced, and the sub-pixel edge of a closed popover at a fractional scale, are no cover until the next
  frame; Return on a Conversations row wheeled out of view opens it; a file dropped on an open popover attaches; a
  right release in a read-only chat reaches the Console; a transcript-bar drag carried into a neighbouring editor
  loses its last moves. On exact edges (review ag1-0301, constructed): a press exactly on an open picker's top or
  right boundary, where no tooltip covers it (a tooltip takes presses first), dismisses it, and a wheel exactly on
  its tooltip's top or right boundary can scroll the picker; the modal still takes either event before the
  transcript. A grant (an Approve, a script allowance, Plan's Go) a cover touches at all is dropped whole,
  never cut to a strip, and a grant's region is exactly what it was before covers, so no grant gains a pixel, aim or
  place under the cap (``consent_cap``: past ``grant_guard.MAX_REGIONS`` the surface's own order stands, and a grant a
  cover moved forward stays out). Other controls' regions are the whole pixels inside each strip and inside the
  earlier truncation (``consent_cap.inward``). Proof: ``test_blender_chat_overlays_gui`` (real window presses, left to
  right, at a 0.7 interface scale and right to left; F5final16's add-on fails it) and ``test_native_chat_covers``.

Transcript
==========

* Drag across the text in a sent message or reply to select a passage. Ctrl+C
  on Windows and Linux or Cmd+C on macOS copies the selection. With a message
  selected, Ctrl+A or Cmd+A selects its text. Click the composer to edit the
  draft again. Use a reply or code block’s Copy button to copy it in full.
  The range belongs to that message and area. Redrawing the same text with
  the same layout keeps the range, including after a wrap cache eviction.
  User and assistant rows capture wall-clock ``sent_at`` timestamps
  (``message_time``), validated fail-closed by ``session_validation.messages``
  and formatted through ``ui_formats.format_clock`` (24-hour clock today,
  localized date and time on earlier days; legacy rows without ``sent_at``
  render no timestamp). User timestamps share the single footer baseline beside
  ``Restore`` or a mid-turn steer caption; assistant timestamps sit in their own
  row above hover ``Copy``.
  If the message or its text layout changes, the range expires and clipboard
  shortcuts leave the draft alone until focus changes. Recreating the input
  handler preserves the focused composer's range in the same conversation
  and takes the same platform clipboard aliases as a running handler.
  When a notice, the picture viewer or Welcome takes a drag's release, chat
  keeps the range up to the last position it received and ends the gesture.
* Assistant replies render their markdown natively (``markdown_blocks`` parses,
  ``chat_replies`` lays out and draws): paragraphs, headings, bullet and
  numbered lists, block quotes, inline code as a mono chip, teal links (opened
  only when http(s)), fenced code blocks in a dark panel with the language
  and Copy, and tables. A reply's layout is cached by its text, width and size, so long
  chats do not re-wrap every frame; a fence still streaming draws as an open
  block without Copy. In Arabic the layout mirrors; code stays left to right.
* Tables follow GitHub's rules (``markdown_blocks``): a header row, then a
  delimiter row of ``---`` cells as many as the header's (``:---``, ``---:``
  and ``:---:`` align a column); outer pipes are optional, ``\|`` is a literal
  pipe, a short body row is padded and extra cells are dropped, and the table
  ends at a blank line or the first line without a pipe. A line with pipes and
  no delimiter row under it stays a paragraph; a delimiter row still streaming
  (the reply's unfinished last line) already draws the header. ``chat_tables``
  lays the table out: a grid with the header on a light fill, each column as
  wide as its widest cell; when that is wider than the chat, columns narrower
  than their fair share keep their width and the widest share the rest, wrapping
  their text between words. A column is never narrower than its longest word
  (a token wider than 180 px, such as a URL, may break). When the columns can't
  all hold their longest words, or the chat has less than 56 px of text per
  column, the table stacks instead, one record per row with each cell as
  "Header: value", so nothing is clipped and no word is cut in two. Inline code, links and emphasis work inside cells; a cell with
  right-to-left text is drawn whole, and Arabic mirrors the grid. The reply's
  Copy copies its markdown source, tables included (``markdown_blocks.plain_text``
  gives the cells tab-separated).
* ``notice_kinds`` classifies an error row (team sentences by template, a
  Codex error by the prefix ``provider_errors.codex_error_text`` gives it from
  its ``codexErrorInfo``, other provider text by pattern): sign-in expired (the
  team's sign-in or this chat's Connect row), not enough credits, usage limit,
  too many requests, model unavailable, conversation too long, provider busy
  and can't reach the provider each have their own title; "Something went
  wrong" is only for an unknown error. While a Codex turn a throttle or an
  overloaded provider ended waits for its one automatic resend, the live row
  counts down ("Provider busy — retrying in N s") with Stop available; while
  Codex retries a turn itself it says "Provider busy, retrying…"
  (``gpt_launch.rst``, "Failed turns, provider limits and the one resend").
  Display only: the stored row and what the agent sees never change. The
  reconnect row above the composer reserves its height, so a long transcript
  ends above it. A short saved chat keeps a compact scrollable Connect band when it has room for a whole action.
  The usage meter, history strip, Changes and standing-consent pills, and pending messages share the remaining height
  with the transcript. ``chat_layout.transcript_reserve`` preserves a scrollable text line and spends space on whole
  bands. When a whole band gives way—or when only part of the pending tray or composer chip tray fits (older waiting
  bubbles, narrow rows whose right-aligned actions clip, status pills omitted on a narrow Goal/Plan chip, or a retained
  tray crushed below ``composer_chips.MIN_CHIP_HEIGHT``)—**+ > This chat** carries each omitted action: per-chat Usage,
  direct Connect, uniquely identified queued-message controls (with queue position, picture filenames and distinguishing
  text context), and status/attachment controls, preserving each shielded Plan action's native consent shield. At or
  above ``MIN_CHIP_HEIGHT`` (16 layout units), retained status rows and attachment/tool chips compact into a scrollable
  tray so every control stays reachable by wheel, Tab and pointer. The transcript wheel also pages through earlier
  history. A review whose disclosure is taller than the available transcript needs a taller chat to show its full
  disclosure and enable approval.
* Error rows are notice cards (``chat_notices``, drawn by the kit's inline
  notice ``ui_kit_status.notice``), never reply text: an amber
  (usage limit) or coral (failure) mark, a plain title, one sentence, the
  existing actions (Switch connection, Connect/Use another subscription, only
  on the latest row) and the provider's own text under a collapsed Details.
  An error that is already one of Angelo's translated sentences is the title;
  a provider's short plain sentence is the card's sentence (no Details), and
  only technical text (exception names, stack lines, JSON, ids) is collapsed.
* A network share an agent script was refused is named to the person only
  (``share_refusal_notice``). The agent reads only the plain network refusal,
  so it can never ask the person to connect a share a script chose. The chat
  shows an amber card that names the share, quoted, and says that scripts
  can't use a network share the person hasn't connected, and that they can map
  it to a drive letter or open their project from it if it's theirs. Its kind
  comes from its template alone (``notice_kinds.kind``): no card is classified
  by words a person or a script chose. The refusals come from
  ``_angelo_guard.network_shares_refused()`` (Windows builds). Those made
  during a script's run belong to that script's chat
  (``script_confinement.run_confined`` and its call key); attribution is by
  time, so a handler another chat's script left that runs during this run is
  named here too. Those made outside a run, such as by work a script left for
  later, go to the next chat that checks. A chat checks after each call's
  activity changes and at its turn's end; a worker's mirror never does (its
  worker's process keeps its scripts' record). Each refusal is named once, and
  a share refused again later is named again. A check adds a card for each of
  the latest three shares; the console lists every one. A name is cut to 80
  characters, with control and line-separator characters replaced. The row is
  ``person_only``, and ``row_audience.model_hidden`` keeps every notice and
  person-only row out of a model's text: no handoff, lead's worker status,
  external app or reopened chat reads it (``test_native_row_audience.py``,
  ``test_native_share_refusal_notice.py``). A card the turn's end adds after
  a failed turn's error leaves that error's Resend, Put back and connection
  pills in place: what reads the latest failure skips those rows
  (``turn_tail``). The record is per process, so only
  refusals in the process that reads it are named: a worker Blender keeps its
  own.
* Generated media sits in a framed, rounded tile (``studio_chat``).
* The transcript has a thin auto-hiding scrollbar (``chat_scrollbar``): it
  shows while the pointer is over the transcript and briefly after a scroll,
  widens under the pointer, drags proportionally and jumps on a track click.
  Wheel and trackpad panning scroll, in the system's scroll direction (macOS
  natural scrolling, the Windows touchpad setting, libinput's natural
  scrolling on Linux): every Angelo-drawn scrolling surface (the transcript,
  the chat's pickers, card scroll boxes, the Media Studio editor's columns and
  lists) asks ``scroll_input.view_up``, which moves the view as Blender's own
  ``view2d`` does for the same event, by the same distance (on macOS one
  pixel per pixel). No surface reads a pointer delta itself
  (``test_native_scroll_and_caret.py``).
* The canvas lays out in unscaled pixels and draws through one scale factor,
  ``chat_view.ui_scale()`` (the interface scale with the display's pixel
  size): shapes scale with the GPU matrix, text is rasterised at the scaled
  size, scissors and pointer positions are converted at their single call
  sites. Text is measured as it is drawn, through ``chat_view.measure`` (or
  ``ui_kit.measure`` for a kit view): glyph advances are whole pixels at the
  rasterised size, so a width measured at the unscaled size drifts from the
  drawn glyphs by up to half a pixel per character. Wrapping, centring, the
  composer's caret, selection and click-to-caret all measure there. A fill
  or stroke thinner than one device pixel is drawn one pixel wide on the pixel
  grid (``canvas_pixels``, through ``chat_view.shape``/``stroke``): at a
  fractional scale below 1 the 1-unit caret otherwise covered no pixel centre
  and was not drawn (``test_native_canvas_pixels``). A GUI
  suite turns a chat rect (its hits, geometry, composer) into window pixels
  only through ``qa_input.chat_rect`` / ``chat_point`` (the scale, then the
  right-to-left mirror) or ``qa_input.window_click(..., scale=...)``; a rect
  added to ``region.x``/``region.y`` by hand missed whenever the scale is not
  1, as under Xvfb at 75 dpi (``test_native_chat_click_scale`` follows every
  value read from ``chat_view._views``). These are ``qa_hit.LAYOUT``, the
  chat's entry in the suites' one mapping (``native_coverage.rst``). Fonts: San Francisco and Menlo where macOS has them, otherwise
  Blender's bundled UI face (Inter) and DejaVu Sans Mono. The accent is the
  brand teal (``ui_tokens``).
* ``test_native_markdown_blocks.py`` pins the parser (including every prefix of
  a streaming reply and of a streaming table); ``test_native_chat_tables.py``
  lays tables of several shapes and scripts out at chat widths from 120 to
  1200 px with the real wrapping, and checks that every cell's text is drawn
  inside its column, no ordinary word is cut in two, and nothing is lost when
  the table stacks;
  ``test_native_activity_text.py`` (``TenseTests``) checks every titled tool in
  every state on both title paths (past when done, progressive when running,
  neither otherwise); ``test_native_chat_start_states.py``
  (``NewChatModelTests``) runs ``ui.create_session`` over a real Controller; ``test_blender_chat_replies.py`` captures a markdown
  reply, a streaming fence, a media tile, every notice kind, Details, a long chat with the
  scrollbar and its drag, Arabic, a narrow chat and a 1.5 interface scale.

The transcript owns a drag from its press through release. If a notice, the
picture viewer or Welcome takes the release, chat ends the transcript, draft
and scrollbar gestures in that window. The transcript and draft keep their
last visible selections, and draft autoscroll stops. Chat cancels any pending
pointer click in that window, including links and Copy controls. If a release
passes through from outside an overlay, its armed button is cleared so the
next click needs a fresh press. Copy can use a current range from another
area in the same window. Once the range
expires, clipboard shortcuts over other editors go to those editors and
their configured key bindings. Clipboard shortcuts over chat still protect
the draft while the transcript has read-only focus.

Windows system clipboard acceptance
-----------------------------------

Use the release candidate in a disposable Windows desktop session with
clipboard redirection, history and sync disabled. Start in a PowerShell
``-NoProfile -STA`` session at the checkout root. Use real mouse and keyboard
input throughout. The setup below checks the bundled add-on and startup
modules against the checkout using the compiled suite runner's source check.
It requires a match before launch and records the comparison. Preparation
runs with bytecode writes disabled. The launched app uses the standard
isolated QA environment, with its bytecode cache in scratch, and the startup
gate. Before publishing readiness, it checks that the loaded ``chat_view``
and ``angelo_default_layout`` files match their paths under the scripts
directory verified by preparation. Once the four sample rows have drawn, the
readiness record includes their expected text, the loaded paths and the app
build hash.

.. code-block:: powershell

   $angeloExe = (Resolve-Path 'C:\path\to\Angelo.exe').Path
   $qaRoot = Join-Path $env:TEMP ('chat-copy-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
   $setup = (Resolve-Path tests/python/angelo_agent/chat_clipboard_desktop.py).Path
   $ErrorActionPreference = 'Stop'
   $revision = git rev-parse HEAD
   if ($LASTEXITCODE -ne 0) { throw 'Source revision unavailable' }
   $isolated = py -3 -B $setup --binary $angeloExe --out $qaRoot | ConvertFrom-Json
   if ($LASTEXITCODE -ne 0 -or !$isolated) { throw 'Clipboard setup failed' }
   Start-Transcript -Path (Join-Path $qaRoot 'powershell.log')
   $revision | Set-Content -Encoding UTF8 (Join-Path $qaRoot 'checkout-head.txt')
   [pscustomobject]@{
       executable = $angeloExe
       executable_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $angeloExe).Hash
   } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $qaRoot 'build.json')
   $start = New-Object System.Diagnostics.ProcessStartInfo
   $start.FileName = $angeloExe
   $start.Arguments = '--factory-startup --disable-autoexec --python-exit-code 1 --python "' + $setup + '"'
   $start.UseShellExecute = $false
   $start.RedirectStandardOutput = $true
   $start.RedirectStandardError = $true
   $start.EnvironmentVariables.Clear()
   foreach ($entry in $isolated.PSObject.Properties) {
       $start.EnvironmentVariables[$entry.Name] = [string]$entry.Value
   }
   $angelo = [System.Diagnostics.Process]::Start($start)
   $stdout = $angelo.StandardOutput.ReadToEndAsync()
   $stderr = $angelo.StandardError.ReadToEndAsync()

Wait for ``qa\clipboard-ready.json`` under ``$qaRoot``. If the labels wrap or
are offscreen, enlarge the app window until the four lines are visible.
Open a blank Notepad window in the same desktop. Run the next block in
PowerShell and follow its prompts.

* Prompt partial drag. On the first prompt line, press in the gap just before
  the ``c`` of **café**. Drag right to the gap immediately after ``é``. Hold the
  button with only **café** highlighted until the timed capture has run.
  Release inside the gap, press Ctrl+C, then return to PowerShell.
* Reply partial drag. Repeat on the last reply line, from just before the
  ``G`` to just after ``e``, with only **Größe** highlighted. Release and copy
  as above. Each partial clipboard value is exactly the indicated word,
  with zero leading or trailing spaces and no newline.
* Full messages. Click within the named message in Angelo, then press Ctrl+A
  and Ctrl+C. In Notepad, paste with Ctrl+V and save as UTF-8 to the path from
  the prompt. The check decodes the saved bytes as strict UTF-8 and allows a
  UTF-8 BOM. Use a blank Notepad document for each paste. The reply has an empty
  line between its two text rows.
* Interrupted drag. When prompted, switch to Notepad and then to Angelo so
  Alt+Tab takes you back to Notepad. On the first reply line, drag from just
  before the ``n`` to just after the ``e`` of **naïve**. Hold the button with
  only **naïve** highlighted through the capture. With the button still
  held, press Alt+Tab to Notepad and release there. Return to Angelo with
  Alt+Tab, move over a different point in the transcript with the button up,
  and check that the highlight is gone. Press Ctrl+C over the transcript
  and return to PowerShell. The clipboard must still contain the sentinel.

The full prompt reads::

   Prompt café — 雪
   Prompt piñata — λ

The full reply reads::

   Reply naïve — 山

   Reply Größe — Ω

The Windows clipboard stores CRLF at each printed line break. Both messages
end at their last visible character.

For each timed capture, there are eight seconds after Enter to foreground
Angelo and make the selection. Hold for at least ten seconds after Enter.
The capture checks that Angelo has focus and the left mouse button is down,
and writes a PNG directly to disk. Inspect all three PNGs for the exact
highlighted words before accepting the proof.

.. code-block:: powershell

   Add-Type -AssemblyName System.Windows.Forms
   Add-Type -AssemblyName System.Drawing
   Add-Type -Namespace ChatCopyQA -Name Win32 -MemberDefinition @'
   [System.Runtime.InteropServices.DllImport("user32.dll")]
   public static extern int CountClipboardFormats();
   [System.Runtime.InteropServices.DllImport("user32.dll")]
   public static extern short GetAsyncKeyState(int key);
   [System.Runtime.InteropServices.DllImport("user32.dll")]
   public static extern System.IntPtr GetForegroundWindow();
   '@
   if ([ChatCopyQA.Win32]::CountClipboardFormats() -ne 0) {
       throw 'Use a fresh desktop with an empty clipboard'
   }
   $expected = Get-Content (Join-Path $qaRoot 'qa\clipboard-ready.json') -Raw -Encoding UTF8 | ConvertFrom-Json
   $sentinel = 'Angelo clipboard acceptance sentinel'
   $utf8 = [Text.UTF8Encoding]::new($false, $true)
   function Assert-ClipboardText([string]$label, [string]$expectedText) {
       $data = [Windows.Forms.Clipboard]::GetDataObject()
       if (!$data -or !$data.GetDataPresent('UnicodeText', $false)) { throw 'Missing CF_UNICODETEXT' }
       $actualText = [string]($data.GetData('UnicodeText', $false))
       [pscustomobject]@{ check = $label; format = 'CF_UNICODETEXT'; expected = $expectedText; actual = $actualText } |
           ConvertTo-Json -Compress | Add-Content -Encoding UTF8 (Join-Path $qaRoot 'clipboard-readbacks.jsonl')
       if (![string]::Equals($actualText, $expectedText, [StringComparison]::Ordinal)) {
           throw "Unexpected clipboard text in $label"
       }
   }
   function Save-HeldDrag([string]$name, [string]$word, [string]$instructions) {
       [void](Read-Host "Press Enter to arm an 8-second capture of '$word'. $instructions")
       Start-Sleep -Seconds 8
       $angelo.Refresh()
       $window = $angelo.MainWindowHandle
       if ($window -eq [IntPtr]::Zero -or [ChatCopyQA.Win32]::GetForegroundWindow() -ne $window -or
           [ChatCopyQA.Win32]::GetAsyncKeyState(1) -ge 0) {
           throw "$name capture requires foreground Angelo and a held left button"
       }
       $bounds = [Windows.Forms.Screen]::FromHandle($window).Bounds
       $image = [Drawing.Bitmap]::new($bounds.Width, $bounds.Height)
       try {
           $graphics = [Drawing.Graphics]::FromImage($image)
           try { $graphics.CopyFromScreen($bounds.Location, [Drawing.Point]::Empty, $bounds.Size) }
           finally { $graphics.Dispose() }
           $image.Save((Join-Path $qaRoot "$name.png"), [Drawing.Imaging.ImageFormat]::Png)
       } finally {
           $image.Dispose()
       }
   }
   try {
       foreach ($name in 'prompt', 'reply') {
           [Windows.Forms.Clipboard]::SetText($sentinel)
           Save-HeldDrag "$name-partial" $expected.partial.$name "Drag in the $name and hold ten seconds."
           [void](Read-Host "Release, copy the $name partial selection and press Enter here")
           Assert-ClipboardText "$name-partial" $expected.partial.$name
       }
       foreach ($name in 'prompt', 'reply') {
           [Windows.Forms.Clipboard]::SetText($sentinel)
           $file = Join-Path $qaRoot "$name-paste.txt"
           [void](Read-Host "Select and copy the Angelo $name. Paste in Notepad and save to $file. Press Enter here")
           $text = ([string]$expected.$name).Replace("`n", "`r`n")
           Assert-ClipboardText "$name-full" $text
           $bytes = [IO.File]::ReadAllBytes($file)
           $offset = 0
           if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
               $offset = 3
           }
           $pasted = $utf8.GetString($bytes, $offset, $bytes.Length - $offset).Replace("`r`n", "`n")
           if (![string]::Equals($pasted, [string]$expected.$name, [StringComparison]::Ordinal)) {
               throw "Notepad $name paste differs"
           }
       }
       [Windows.Forms.Clipboard]::SetText($sentinel)
       Save-HeldDrag 'interrupted-before-alt-tab' $expected.interrupted 'Focus Notepad, then Angelo. Drag and hold.'
       $result = Read-Host 'Alt+Tab while held, release in Notepad, return, move and copy. Type GONE if the highlight cleared'
       if ($result -cne 'GONE') { throw 'Focus-loss highlight removal was not observed' }
       'Highlight cleared after focus loss and a button-up move' | Set-Content (Join-Path $qaRoot 'focus-loss.txt')
       Assert-ClipboardText 'interrupted-after-alt-tab' $sentinel
   } finally {
       [Windows.Forms.Clipboard]::Clear()
   }
   if ([ChatCopyQA.Win32]::CountClipboardFormats() -ne 0) { throw 'Clipboard was not restored to empty' }
   'PASS: partial and multiline CF_UNICODETEXT, both Notepad pastes, focus-loss sentinel, empty clipboard'

Quit Angelo normally from its window and run the shutdown block, including
after a failed assertion. Check the logs for crashes, assertions, allocator
leaks and Python errors.

.. code-block:: powershell

   try {
       if (!$angelo.WaitForExit(30000)) { throw 'Angelo did not exit normally within 30 seconds' }
       $stdout.GetAwaiter().GetResult() | Set-Content -Encoding UTF8 (Join-Path $qaRoot 'angelo-stdout.log')
       $stderr.GetAwaiter().GetResult() | Set-Content -Encoding UTF8 (Join-Path $qaRoot 'angelo-stderr.log')
       "Angelo exit code $($angelo.ExitCode)" | Set-Content (Join-Path $qaRoot 'shutdown.txt')
       if ($angelo.ExitCode -ne 0) { throw "Angelo exited with $($angelo.ExitCode)" }
   } finally {
       Stop-Transcript
   }

Record the Windows build and display scale. Keep the checkout HEAD in
``checkout-head.txt`` and the successful source comparison in
``bundle-source.json``, including both the checkout and bundled source
digests. Keep the executable SHA-256 in ``build.json`` and the running
app's build hash and loaded source paths in ``qa\clipboard-ready.json``.
Keep the three PNGs, the ordinal clipboard readbacks, both Notepad UTF-8
files, the PowerShell transcript, the result of checking for highlight
removal after focus loss, and the exit code and shutdown logs.
The proof starts with an empty clipboard and restores it on assertion
failure. The disposable desktop's clipboard stays local to that session.

Run the separate compiled dispatch fixture with
``py -3 -B tests/python/angelo_agent/run_native_suites.py --binary <Angelo.exe> --gui --include test_blender_composer_gui --jobs 1``.
Keep its ``composer-gui.json`` with ``success: true`` and
``phase: "complete"`` and the runner logs. Simulated window-manager events
exercise native dispatch and keymap bootstrap with a process-local clipboard.
The Windows desktop procedure supplies the separate system clipboard
evidence. Run ``test_blender_chat_replies`` through the same runner for the
fractional-scale checks. Keep its completed ``chat-replies.json`` with
``success: true`` and ``phase: "complete"`` and compare the three
``replies-scaled-*.png`` highlights with the fixture's ``selection_readbacks``.

Composer
========

* Controls, in order: + (Angelo's navigation: attach a file, Media Studio, Generation Flows, a base mesh, and
  every registered feature; see "The + menu"), approval policy, model and effort (with the Fast
  lightning when the model has a Fast tier), the microphone (only when voice is
  enabled and can work) and Send/Stop. An empty chat with no connection shows
  its connect options instead. Enter sends, Shift+Enter inserts a line, and a
  message is at most 32,000 characters.
* Keyboard focus: the composer takes the keyboard when it appears and on a click in it, and keeps it while the
  pointer drifts over another editor, so a long message loses no keystroke (view-navigation keys still follow the
  pointer, ``input_policy.POINTER_KEYS``). Escape ends editing as in a Blender text field, but keeps the draft and
  clears the selection; after it every key goes to the editor under the pointer (Z over the 3D view opens the
  shading pie) until a click in the composer. A click outside the composer, orbiting, scrolling or a context menu
  elsewhere also ends editing. A send that leaves the message box empty (Enter, including a message held while a
  turn runs) ends editing at the first deliberate pointer move outside the chat: G, Tab or Z over the 3D view while
  Angelo works are then the view's, never typed into the empty draft. Keys typed without moving the pointer (the
  next message, a steer) stay the chat's, so no word's first letter becomes a hotkey; a draft typed since the send
  keeps the focus as before (``input_policy.sent_away``).
  With a toolbar control focused by Tab, Escape first returns to the field; with a
  picker open, Escape closes the picker (or clears its search first). Keys pressed with the pointer over the chat
  go to the chat, as to any editor under the pointer. Media Studio's fields and the kit's fields
  (``ui_kit_field``) end editing on Escape the same way; ``test_native_field_escape`` drives each one.
* **Dictate a draft on Mac.** Enable Dictation in System Settings → Keyboard. Put the caret in the
  message field or select words to replace, then press the microphone key or your Dictation shortcut.
  Stop dictating with the same shortcut. Review the draft, edit or undo it, then choose Send when ready.
  If you use Voice Control, use its dictation mode instead. macOS handles speech recognition and its
  permissions. You can leave **Experimental voice** off. That separate control starts a live Codex conversation.
* Input methods (Japanese, Korean, Chinese): the composer holds the window's input method while it has the
  keyboard, wherever the pointer is (``composer_ime``, ``Window.ime_attach``: Angelo's ``wmIMEOwnerType::Script``
  session in ``wm_window.cc``). The candidate window opens at the composer's caret and follows it. The text being
  composed shows inline, in the selection's place when there is one, underlined, with the converted part
  underlined more thickly and the caret inside it. The input method's own keys (Backspace, the arrows, Return,
  Escape) edit the composition and never the draft or send. The commit goes in through the composer's own insert:
  it replaces the selection, redraws at once, and joins the typing run, so one Undo takes it back with the
  selection. A menu or popup takes the input method while it is open, and the composer takes it back after.
  Escape, or another of the ways editing ends, releases it. A chat whose field waits (no account and an empty
  transcript, ``chat_view`` ``waiting``) refuses an input method's text as it refuses typed keys. The composer
  then holds no session, where Blender 5.3's Console put the commit into the hidden draft.
  Before 2.0.0 the Console under the chat
  (``console.insert``, Blender 5.3's ``console_main_region_cursor_ime``) took the commit past the composer, and
  placed the candidate window at its own hidden line. ``test_native_composer_ime`` (host) and
  ``test_blender_composer_ime_gui`` (``Window.ime_simulate``, through ``WM_event_IME_apply``, the path GHOST's
  input method events take) pin it. The composition events are ``Event.type`` only, never a key-map's: no key
  press makes one, so the key-map editor and ``keymap_items.new`` refuse them (``test_blender_keymap_event_types``). A system input method's candidate window is checked by hand on macOS and
  Windows.

  On Windows, an input method such as Microsoft Pinyin may keep its preedit in TSF without updating Blender's IMM
  composition flag. ``composer_ime_windows`` queries the existing GUI thread's TSF manager before composition-editing
  keys (Backspace, Delete, Return, arrows, Home/End, Escape and Space). Only a confirmed active composition owns these
  keys, and only while an accepting, focused composer owns the window's ``SCRIPT`` IME session. A missing manager or
  failed query leaves the existing handling unchanged. No TSF manager is created, focus changed, text read, keys
  injected, or COM interface retained between queries. Normal deletion resumes as soon as no composition is present.
  This protects the chat composer; it does not change the native Console. ``test_native_composer_ime.WindowsTsfKeys``
  exercises the real chat modal; ``test_native_composer_ime_windows`` checks COM call signatures, result consistency,
  failure fallback and reference cleanup without a GUI.

  macOS Dictation uses the same text path. The Cocoa view accepts focused text service callbacks
  outside a key press with any keyboard layout. Only callbacks inside one interpreted key share a
  result, so a Korean syllable can still be committed in parts. Each queued input event hands its
  own text to the window at dispatch. Ending the session clears both event queues for that field
  and removes its preview. Typing accepts a pending phrase before inserting the key. Escape cancels
  the preview and Return accepts it without sending. The composer reports its selection in UTF-16
  units and maps explicit corrections back to draft characters. Undo restores the previous words
  and selection together.

  For a live check, dictate two phrases over a selection using an English keyboard. Verify the words
  appear once in order without moving the mouse. Correct a word after an emoji, undo the correction
  and check that nothing was sent. Try typing during a preview, then open and close a menu during
  another preview. The canceled words should disappear.
* A narrow chat never drops a name. A card's title (approval, preview, background job) wraps onto a second row
  rather than losing words (``chat_card_draw.title_rows``); only a title longer than two rows is cut, at the end
  of its second row. Its chips never run under the card's picture or past its edge: a chip that would starts
  the next chip row (``chat_card_chips.rows``). A one-line row that quotes a name (a step's title such as "Brought in “front.png”", the
  "what came in" line under it) shortens the name in its middle first, keeping both ends
  (``canvas_rtl.elide_name``: "In the new collection “Attach…sing v2”"). A name down to its first and last
  three characters is never cut further: the words after it give way, then the end of the words before it
  ("In the new co… “Att…ket”"). Every quote pair the interface languages use counts (``canvas_rtl.QUOTE_PAIRS``:
  “…”, „…“, „…”, ”…”, «…», »…«, ‹…›, 「…」, 『…』, ‘…’, "…"). ``test_native_elide_name`` pins both and that the
  catalogues quote names with no other pair, and ``test_blender_attachment_file_gui`` checks the names reach the
  person in a 1024 x 700 window.
* Tab and Shift+Tab follow the usage bar and history strip, the transcript, pending messages, the welcome or
  reconnect band, the pills, the retained chips and the toolbar. Each scrolling chat band keeps its controls in
  content order (``chat_welcome_scroll.tab_order``). Tab to a registered control outside its band reveals it
  on the next draw. Return and Space activate on release only while the control has a drawn hit. A wheel turn
  invalidates the focused scrolling band's geometry until its next draw. Return or Space on a hidden stop asks
  its band to reveal it. Known limit: a control clipped at the transcript edge can still be focused and activated by
  keyboard on its visible part (reveal-before-activate is planned for the next release). C's consent uses the drawn
  hit. ``test_native_chat_composition_draw`` walks the composed
  editor in both directions. ``test_blender_chat_tab_reach_gui`` exercises transcript reveal and activation.
* In a narrow chat the toolbar gives way in one fixed order (``chat_composer.footer_fit``), and + and Send never
  shrink, move for it or overlap anything. First the model chip names the model whole (its effort goes first, then
  a trailing "(recommended)", then a shorter name for the same entry, ``chat_popovers.compact_name``, where
  that one shows whole: uiux-audit-220 CM-1), and the approval policy keeps its label only where it fits beside the chip; otherwise
  the policy is its icon alone. Then the model's label shortens with an ellipsis, down to the chip's glyph alone: a 28 px
  round control like + and Send holding the model's spark, with the chevron as its badge (``chat_icons`` "model"; uiux
  CW-8: a bare chevron read as expand); its tooltip names the model. Then the approval control folds into the + menu, then the
  voice slot, then the model chip. A folded control is a row at the top of the + menu, under **This chat**, its
  current choice on a second line under its whole title, elided where it is longer (``chat_destinations.folded_rows``,
  ``value_line``; uiux CW-7: "Approvals" alone did not say whether the chat asks first); a title shortened to fit, or
  a list too short for one whole such row, leaves the choice to the tile's tooltip and accessible name (CW-10). A
  runtime's own name for its default model ("Default (recommended)") shows as Angelo's translated Default
  (``chat_popovers.model_name``), and it opens the toolbar control's picker from +. Those
  rows lead the grid and never collapse into a section tile (``lead``, ``chat_add_layout._collapsed_first``): they
  were a click away on the toolbar. In a chat narrower
  than 104 px (a 1024 x 700 window at Resolution Scale 4), + and Send move toward the chat's edges, keeping 28 px
  each and 4 px between them (``chat_layout.toolbar_side``); below 64 px nothing fits beside them (the narrowest chat
  Angelo draws a toolbar for). 2.2.0, uiux CW-6: at 1024 x 700 and Resolution
  Scale 2, a 60 px floor on the chip drew it over + and the approval control. A third button between them (the mic,
  End voice, or a turn's send arrow for a typed message) needs a 140 px chat (``chat_layout.slot_fits``,
  ``kept_controls``): in less, End voice takes Send's place while voice is on (Send returns when it ends), and the mic
  or the send arrow folds into the + menu as a **Voice** or **Send** row (review C-M1, C-S1: End voice was drawn on
  top of +, and the arrow vanished). The Voice row's second line says what it does (it has no current choice); the
  Send row's is the typed message. It carries the value the toolbar arrow would have carried on that draw.
  On the Rules page that value is the shown text's digest, so an edited draft needs a fresh draw before it can be
  saved. The composer grows with its draft or hint to eight rows, fewer where the chat
  has less room under its header (``chat_composer.row_cap``); a longer draft scrolls inside it. The hint never
  breaks inside a word: a word wider than its row is shortened whole, after the whole words before it (review C-S2:
  "anythi / ng" at Resolution Scale 4). A word is what the wrapper keeps together (``text_layout.word_spans``): a run
  between spaces or Thai's ZWSPs, a hyphenated word whole, each Chinese or Japanese character its own (review C-S3:
  split at spaces alone, a Thai phrase was one word). Thai writes no spaces between words, so its breaks are the
  ZWSPs the catalogue's translations carry: a Thai text without them is one word to the wrapper and to the hint,
  shortened whole. A name or identifier follows the same measured break opportunities at any length. A Latin word
  after Chinese or Japanese breaks before the word and its opening bracket. Mixed unmarked labels keep legal CJK
  breaks alongside ordinary spaces, and labels with explicit zero-width markers keep their marked words together.
  ``line_break`` looks for a punctuation-safe cut within the fit, including across an invisible separator. An
  exact-fit wrap consumes the full run of soft separators at the source offset while the visible row ends at the fit.
  If punctuation leaves no legal cut in the measured prefix, the wrapper takes the last complete grapheme there.
  A viewport narrower than one grapheme takes the first grapheme whole and may clip its ink. The toolbar's fold list is
  ``kept_controls``' own, plus the
  voice slot where the model chip needs its room (review C-S4). ``test_blender_plus_menu_fold``'s
  scaled variants check this with a long model name chosen, in English, German and Arabic. Each control's hit, and so its hover and focus outline, is what it draws (the approval control is its icon and
  label). Keyboard focus hides the hover of a pointer that has not moved since, so one indicator shows at a
  time, and a tooltip for a composer control opens clear of the composer's text where the editor has room
  (``canvas_controls.tip_rect``). The pickers open above the composer when there is room. In a shorter chat they
  can cover it and scroll inside the chat (``chat_popovers.popup_layout``). Approvals and Select model keep room
  for a complete list row. Their footers scroll when there is too little room to pin them, and the model search
  can scroll with its list in the shortest chats. Tab and Shift+Tab reveal each focused choice and footer action.
  Model focus follows the account and model across catalog refreshes. If that choice disappears, focus is empty
  until the person navigates again. A model row with a shortened account subtitle shows the account name on
  hover or keyboard focus. Its full model and account name is recorded with the row.
  ``test_blender_canvas_states`` and
  ``test_blender_chat_start_states`` read these from what is drawn.
* A chat with nothing about its document (no message besides host notices, turn, tool call, native preview,
  native thread or remembered brief or result) follows a newly opened document quietly; a chat with any of
  them says "Document changed. Start New Chat before issuing scene commands." and keeps its turns bound to
  their document (``Controller.set_document``; ``test_blender_fresh_chat_document`` opens a file after startup).
* Opening the *same document* again keeps the chat (``document_identity``). A document's identity is a random
  id saved in the file (the ``_angelo_document_id`` custom property of every local scene, written at each Save,
  never at a home-file save or a request snapshot, never by opening a file) and the path the document was read from
  or last saved to (``bpy.data.filepath``, after a Restore too: ``checkpoint_policy.rst``, "The document after a
  Restore"). A Save As moves it; a Save Copy, Save Startup File and a save into Angelo's state folder never do (Auto
  Save and quit.blend run no save handler). The same document is the same id,
  at the same path as written, in the same file, read only from the open document's own file at its load and save
  (``document_identity.file_identity``; at a load the file Blender read, identified on the descriptor it read
  through as it opened it, ``_bpy._angelo_saved.read_file``, and where a process has none a stat before the read
  and after it that must agree, else unknown, so the chat is offered, never rebound; at a save the identity the save
  took of the file it wrote, on the writer's own descriptor as it closed it and through a handle held across its
  rename into place, taken by name while that descriptor still kept the file open (a file system that numbers a
  file per open, CIFS ``noserverino`` or some FUSE mounts, gives the name the descriptor's number only then),
  ``document_file_identity``, ``_bpy._angelo_saved``; a save that gave none leaves the file
  unknown, never a stat of the path after the rename; a save whose temporary file name holds another file than the
  held one (found at the close, or there since: a replace, or this one moved aside first; a lookup of the name while
  the hold keeps the file open, never the link count alone, which some FUSE mounts report as 0) fails before its
  version backups and leaves the file on disk as it was; one replaced in the moment between that check and the
  rename names no file and warns that the file on disk may be the other program's (a file system that renames by a
  copy leaves another file with the same size and time there: no warning); a temporary file whose name is empty at
  the close counts as moved aside unless the name shows that very file once it is closed (some network file
  systems show a name only then); a failed write removes its temporary
  file only while it holds its own file there: Blender 5.2 and upstream ``main`` run ``save_post`` after that rename with
  the path alone, an upstream candidate): its file number and creation time on macOS, where the device number
  changes when an external drive or disk image is mounted again; the volume serial and file index on Windows; the
  device and inode on Linux. A retargeted symlink, a same-named volume, a reused drive letter or a copy made by
  ``cp -p``, ``ditto``, ``rsync -t`` or Finder is another file. A known limit, by construction: a byte-identical
  block-level clone of the volume (``dd``, ``asr``, a duplicated disk image, a cloned SD card) mounted at the same
  path holds the same file number and creation time, and so does a copy on FAT whose creation time was set to the
  original's second on purpose; no metadata tells them apart, so such a clone reads as the chat's own file. Revert, Open Recent of the chat's file,
  "Continue where you left off" (``splash_setup.open_start`` opens the file the same way), and Recover Last Session
  or Recover Auto Save (they read the original path back) therefore rebind the chat to its own scene (by the name the
  file holds, else the file's only scene, else its scene reads as missing): what the earlier load staged or queued
  is revoked, a running turn stops, its memory is stale (``restart``) so the agent observes the scene again, and a
  lead's worker batch ends and its workers stop as for another file (``worker_ending.reloaded``; Restore and Undo
  restore end them too: nothing built before the content changed merges). Another file is another document and
  invalidates the chat as before: a file with another stamped id (or conflicting scene ids), the same id at another
  path (a Finder copy, the file a Save As left behind, the original moved or renamed) and every new unsaved file
  (File > New, whatever its home file carries; an Auto Save / ``quit.blend`` recovery receipt rebinds the chat it
  came from, see below). When the chat's own path comes back with the same id in a file that cannot confirm it (a
  file system that reports no file number, or a file rewritten by another tool such as a checkout or a sync), the chat
  is not told it changed: it waits for its file and asks "{file} changed outside Angelo since this chat last worked on
  it. Continue this chat with it?" with Continue. Whatever the outcome (rebound, asked, or changed), a successful
  load ends a lead's worker batch and stops its workers once, before the chat's fate is decided, so a Continue never
  resumes anything built before the load; a failed load ends nothing. When that stop itself fails, the chat says so,
  and no merge of a part from a worker left running is admitted (Auto included: ``worker_merge`` refuses it) until
  that worker is stopped or discarded. A load that fails
  read nothing: its chats, on a saved or an unsaved document, stay on their scene with
  nothing else changed (a running turn it stopped at ``load_pre`` stays stopped). When a lead's workers cannot all
  be stopped, its chat says so. One chat's failure never stops another's
  binding or the rest of the load; a save that fails while binding leaves the chat bound, its state in memory, and
  the chat says once "Angelo couldn't save this chat…", with why and what to do (``save_failure.cause``). The decision waits for the load's end only in a process that
  runs it (``ui.document_load_post`` and the failed-load handler registered: ``document_identity._completes``); one
  that registers ``ui.document_load_pre`` alone (``headless_main._register``) tells every chat at ``load_pre``, as
  before, so no chat is left undecided. ``test_native_document_identity`` and
  ``test_native_document_identity_breakit`` cover each.
* **Crash continuity and session inheritance** (``document_continuity``, ``session_inherit``, ``session_inherit_payload``,
  ``session_inherit_paths``, ``session_inherit_ui``):
  * Opening a ``.blend`` file that has not yet been saved in Angelo (no ``_angelo_document_id`` on disk) never
    modifies the scene on Open. If Angelo crashes before the person saves, or on ``File > Revert``, reopening the
    exact same unstamped file (same canonical path — NFC-normalized on macOS, ``\\?\`` / ``\\?\UNC\``-normalized on
    Windows — and matching OS ``file_identity`` and ``[size, mtime_ns]`` generation, with no conflicting stored ID
    and no Angelo save record stamping that earlier ID) rebinds automatically and keeps the chat visible under
    **This file** in the Conversations popover even after another chat stamps the file. If an earlier chat had a
    stamped ID (`stamped=True`), an unstamped replacement at that path never auto-rebinds even if the ledger rotated.
    If the unstamped file at that path was rewritten externally or sits on a filesystem without a file number, the
    chat offers ``CHANGED`` with **Continue** (and **Continue in new chat**) instead of stranding the person.
  * Every real Angelo save records its verified predecessor-chain entry in ``<state>/document-saves.json`` under a
    cross-process metadata lock via ``owned_replace`` (with ``fsync`` and strict 128-bit Windows file-ID support),
    so saving a ``.blend`` in one chat never causes other chats for that same file to show a false "changed outside
    Angelo" prompt after Blender's atomic rename rotates the inode; any external modification resets the verified
    predecessor chain so unrelated histories cannot bridge through a later Angelo save, and **Save As** isolates the
    destination ledger from the source file's chain.
  * The open document's 32-hex identity, stamped bit, and original file identity are synced to native C++
    (``_bpy._angelo_saved.set_document_id``) so Auto Save and ``quit.blend`` write link-safe, owner-only receipts
    into Angelo's private ``<state>/recovery-docs/`` directory (never shared ``/tmp``), stamped with the descriptor's
    verified identity across macOS, Windows, and Linux. **Recover Auto Save**, **Recover Last Session**, and Windows
    crash-dialog temp-file relaunch read that receipt during ``load_post`` (``_bpy._angelo_saved.recovered_document``,
    guarded by RAII scoping and main-thread confinement), rebinding unstamped ``.blend`` files and clearing temp
    paths for recovered untitled scenes so ``Ctrl+S`` never saves over ``/tmp``.
  * **Continue in new chat** (``angelo.inherit_chat``, ``session_inherit.inherit_into_new_chat``) is available from
    the Conversations popover (right under **New chat**), the live non-persisted recovery banner shown on waiting,
    unsaved, and switched chats (alongside **Recover Auto Save…**), notice cards, Chat Settings, the Chats menu, and
    chat bar :menuselection:`+ --> Share --> Apps and settings --> Continue in new chat`. It starts a fresh chat bound
    to the open file, preserves narrow ``READ_ONLY`` / ``ASK`` and effort settings without widening or carrying
    grants, carries a single bounded, audience-filtered, handle/path/secret-scrubbed ``model_notice`` with a collapsed
    **Details** summary on an ``info`` card, persists ``state["session_handoff"]`` (supporting chained ``A -> B -> C``
    handoffs and ``context_rebase``), and arms a durable ``RecoveryBarrier.arm_inherit`` that survives restarts and
    read-only or failed turns until a live scene read tool runs.
  ``test_native_session_continuity`` and ``test_native_row_audience`` cover these Python contracts; C++ receipt and
  recovery-flag wiring across ``wm_files.cc``, ``wm_init_exit.cc``, ``creator_args.cc``, and ``bpy_angelo_saved.cc``
  is syntax/compile-checked for both POSIX/macOS and ``#ifdef WIN32`` paths.
* Each chat saves the file it works on with its conversation (``document_file``: the id, the path and its scene's
  name as the file holds it; host-only, never sent to a model). After a relaunch, a chat that holds work about a
  file other than the open one waits for it instead of binding to the startup document: its composer says "This
  chat works on {file}. Open that file to continue, or continue in a new chat." (or, for a file never saved, "This
  chat's file was never saved. Recover Auto Save or continue in a new chat."), its requests, voice and Restore are
  refused, a live non-persisted recovery banner offers **Continue in new chat**, **Recover Auto Save…**, and **New
  chat**, and opening that file binds it as a reopen
  does. When the open file carries its file's id but is another file, the chat asks "This chat worked on {old}.
  Continue it with {new}?" with Continue (``document_offer``); only that click moves it to the open file. The two
  files are named so they can be told apart (their names, else as many trailing folders as it takes, cut from the
  left to fit), and a card is matched to the offer by both full paths, never by the names shown. The offer, its
  refusals and a withdrawn offer's row are the person's UI only, never a model's context (``routing.handoff``,
  connected apps' task progress); after Continue the person reads "This chat now works on {file}." and the model
  reads one fact (``ui_text.model_notice``): that the person continued the chat with that file, the same document
  moved or changed outside Angelo, and that it should read the scene again before relying on earlier results. Continue
  shows on every card naming the open file while the offer stands (never a stale one: a Save As or another load
  withdraws it, and a click on a withdrawn one says so), a request the chat refuses asks the same question, and
  each load of that file asks again. Another file leaves it waiting.
  An app's MCP conversation restored when the app reconnects follows the same rule. A chat saved before this record
  existed binds as before. A background Angelo (a worker, a headless host) keeps 1.0.6's rule: every load is
  another document.
* With an empty draft the composer shows a hint: "Do anything", an external client's limits, or, while the chat's
  scene is not shown, which scene it works on and how back (``document_scene.AWAY``, ``GONE``). The hint is wrapped
  as the chat wraps a message, in reading order (an Arabic hint's first row reads first; the draft alone wraps by
  source offsets), and the composer grows for it up to the draft's eight rows (``chat_composer.hint_rows``), so no
  hint is cut mid-sentence in any language; a chat too narrow for it shows the whole sentences that fit, then an
  ellipsis (a sentence ends where its script ends it: Chinese and Japanese full-width ends need no space,
  ``chat_composer.sentence_ends``), else as much as fits with the ellipsis measured on its row.
  ``test_blender_session_rail`` draws the away hint and the widest hint of every shipped catalogue at 1x
  and 2x and judges each against the width it was drawn at (``composer_hint_qa.as_the_chat_allows``): whole when
  the whole hint fits the eight rows there, else the sentences that fit, else every row. A chat's width in layout
  units is its pixels over the interface scale times the display's pixel size, so the same 2x window is half as wide
  on a 1x Windows display as on a Retina Mac; ``test_native_composer_hint_fit`` covers both across displays.
* The empty chat's welcome (heading, connect options or examples, links) is one column, at most 420 units wide,
  centred in the chat. Its usual 24-unit margins give way to measured text in a narrow chat
  (``chat_welcome.draw_empty``). Choice rows reduce their insets, and a narrow model notice puts its copy and
  actions across the column. The welcome fits between the
  composer's top and the header's bottom (its token row and title), whatever the window: when the whole welcome is
  taller than that room, the tip goes first, then examples from the end (three always stay), then the subtitle
  keeps its first sentence whole; a welcome still taller (a model card and the connect options in a very small
  window) scrolls inside its room with the wheel, the trackpad or Tab, a scrollbar showing where (it can't be
  dragged), clipped to the room. Nothing of it is clickable outside the room, but every control the room can show whole
  stays a Tab stop, and Tab to one scrolls it in (``scroll_reveal``, shared with the 3D view's welcome; 2.2.0 review
  W-M1); one taller than its room is no stop, so connected in a chat the composer fills (no room at all), Tab stays
  on the composer, whose model control is the model card's action (review W-S3). With nothing
  connected, a chat too short for the heading and one Connect option (1024 x 700 at Resolution Scale 4) shrinks the
  composer by giving up its dimmed field. When full Connect cards are too tall, their existing actions fit in
  compact rows, and browser sign-in status or retry feedback scrolls with them in the same band.
  The composer, retained attachments and chosen tools share the space below the history strip and transcript.
  In short chats the margins and optional usage meter give way. The retained band scrolls above the draft or
  waiting toolbar, and Tab brings its final focused control into view (``composer_chips``).
  ``test_native_chat_welcome_fit`` checks every start
  state (the connect welcome with one or several ways in, a team-only policy, the examples, a team's ready line, each
  model card) in English, German, Japanese and Arabic at the heights of a 2294 x 1408, 1024 x 700 and 1024 x 600
  window; ``test_blender_chat_welcome_fit_gui`` captures them in the app at those sizes.
  The 3D view's welcome also keeps its text at the chosen interface scale. The demo grid folds columns from the
  measured titles. The welcome reuses each measured slideshow layout for painting. The Try it tooltip uses the
  button's visible position after scrolling. The + menu's tooltip wraps only the rows its editor can show and
  marks an overflow on the final row.
* The caret is a character index into the draft, as
  ``ConsoleLine.current_character`` reads and writes it (only the
  ``console.history_append`` operator takes a UTF-8 byte offset:
  ``drafts.console_byte_offset``). ``chat_composer.column_x`` places a column
  where its glyphs are drawn and ``column_at`` is its inverse, so the drawn
  caret, the selection, a click and Up/Down (which keep the caret's x) agree
  with the text. ``test_blender_chat_scroll_caret.py`` checks both in the
  running app against Blender's own Outliner and the app's own glyph rendering.
* A draft longer than the composer's eight rows scrolls in the composer itself (``composer_scroll``): each chat
  keeps its own first shown row. A wheel turn (three rows a notch) or a trackpad swipe over the composer moves it
  through ``scroll_input.view_up``, the system's scroll direction, as the transcript moves; at either end the event
  stops there and never scrolls the transcript behind it (a draft that fits leaves the wheel to the transcript). A
  thin, auto-hiding scrollbar on the text's right (the kit's, ``ui_kit_rows.draw_scrollbar``) shows while the
  pointer is over the text, for a moment after a scroll and while dragged; its thumb drags and its track jumps.
  The draft (and the hint) wrap ``composer_scroll.BAR_CLEARANCE`` short of the text viewport's right edge (the
  kit's bar inset and hover growth, its hit margin and a unit), so the bar never covers a glyph and a click on a full row's last character is the text's. A
  chat's scroll is the chat's: another chat in the area shows its own rows, and coming back shows the rows it was
  left at (``composer_input.adopt``, from the chat's first frame there). The
  view follows the caret only when the caret or the draft changed since the last draw (typing, a key, a click, a
  paste, Undo), and then only as far as keeps the caret in view: a person reading earlier rows is never pulled back
  by a redraw, and a long paste opens at the caret. When the rows are wrapped anew (the chat resized, another font
  size or interface scale) the same text stays at the top, and a caret that was in view stays in view. Clicks, double and triple clicks, drag-select and Up/Down use the
  scrolled rows; a drag held past the text's top or bottom scrolls a row at once and on every 60 ms while the button
  stays down there. The caret is drawn only while its row is shown. The text field, its bar and the pointer's
  position on them are left to right in an Arabic interface too (``canvas_rtl.unmirrored``). 1.0.9 (maintainer
  report): the composer showed the eight rows ending at the caret, so earlier text was reached only by moving the
  caret, and the wheel scrolled the transcript.
* The composer edits as the platform's own multi-line text field: ``composer_keys.TABLE`` holds every shortcut
  per platform as data (macOS: an ``NSTextView``'s standard bindings and the Emacs keys Cocoa honours; Windows and
  Linux: a multi-line edit control's), ``composer_edit`` performs each action and ``composer_input`` connects them
  to the chat's input handler. macOS: Cmd+Left/Right the visual row's start and end, Cmd+Up/Down the draft's top
  and bottom, Option+Left/Right by word (to a word's end), Option+Up/Down by paragraph, Option+Backspace and
  Cmd+Backspace delete a word and to the row's start (Fn+Option+Delete and Fn+Cmd+Delete forward), Fn+Delete
  deletes forward, Ctrl+A/E/B/F/P/N/D/H/K/Y/T as in every Cocoa field (Ctrl+K kills to the paragraph's end,
  Ctrl+Y yanks it), Home/End and Page Up/Down scroll without moving the caret (Option+Page Up/Down moves it),
  Cmd+A/C/X/V, Cmd+Z and Shift+Cmd+Z (Ctrl+C/X/V/Z too, as Blender takes them on macOS). Windows and Linux:
  Home/End the visual row, Ctrl+Home/End the draft, Ctrl+Left/Right by word (to the next word's start),
  Ctrl+Backspace/Delete by word, Page Up/Down a page, Ctrl+A/C/X/V, Ctrl+Insert, Shift+Insert, Shift+Delete,
  Ctrl+Z, Ctrl+Y and Ctrl+Shift+Z. Shift with any move extends the selection; Left/Right without it collapse a
  selection to its edge; a double-click selects a word and a triple-click its paragraph (a drag after either
  extends by words or paragraphs), Shift+click extends; Up/Down move by visual row. A row wrapped at a space ends
  before it; one wrapped inside a long word or between Chinese or Japanese characters ends after its last
  character, where the caret is upstream (``composer_edit.Draft.upstream``): it is drawn at that row's end and
  Home, End, Up and Down go from that row, as in a native field. A printable character with no Cmd or Ctrl types,
  Option included on macOS (it types characters on most layouts: "@" is Option+L on a German Mac) and a macOS dead
  key (Option+E) stays in the field; on Windows and Linux Alt+letter is a shortcut and AltGr types (Windows reports
  it as Ctrl+Alt; Linux's AltGr is the third level, which Blender reports with no modifier). Over the chat, a key the composer leaves that the Console keymap under
  it would type (``input_policy.edits_field``: a character with any modifier but Cmd, Ctrl+digit included, and
  Ctrl+Tab) stays with the chat, so the Console never types past the selection.
  A field key with an unlisted modifier acts as the key without Shift, else alone. A double-click selects the word
  under the pointer's glyph (past a row's end, the row's last word); Up, Down and the page keys keep their column
  through shorter rows until another key moves the caret. The keys go where the chat's typing goes (the focus
  contract above: the composer while it edits, else the editor under the pointer, the chat included); the view keys
  (``input_policy.POINTER_KEYS``: Home, the backtick's view pie, the numpad) stay the editor's under the pointer
  even while the composer has the keyboard, and are the composer's with the pointer over the chat. Another module answers a key in the
  composer through ``composer_keys.EXTERNAL`` (key, exact modifiers, a named condition of the draft such as
  "empty", and "module.function"), checked before the table (an entry that fails leaves the key to the table). They are read by the
  chat's window modal handler, not keymap items, so a keyconfig preset reload never removes them. Linux takes the
  Windows table: GTK's text view differs only in stopping Ctrl+Right at a word's end.
* Undo and Redo in the composer are the draft's own (``composer_edit.History``), never the scene's: a typing or
  deleting run is one step, ended by any other edit, a caret move or a selection (typing over a selection starts
  a step, so Undo brings the selected text back, selected); a paste, a cut, a word delete and Shift+Enter are steps of their
  own. While the draft has Undo or Redo steps, Cmd/Ctrl+Z and its Redo are the draft's and
  stop at the history's ends; a draft with none (untouched, or changed outside the composer: a sent message, a voice
  transcript) leaves the key to Blender, so a sent message never comes back and the agent's work can be undone
  as before (the composer takes the keyboard whenever it appears, so a composer that always kept the key would end
  scene Undo by keyboard). The history is the draft's own: its Console line's in its chat
  (``composer_input._history``, the 64 most recent), so it moves with the line (maximize, full screen), another
  chat in the same area never undoes into this one's text, a chat's history comes back with it after a chat switch,
  and two areas showing one chat at once (a split: each has its own line) keep their own. A draft copied to a new
  line, or written over an old one (a pop-out, a dock, the chat toggle, Swap Areas), starts its own history, as any
  draft written outside the composer does: Cmd/Ctrl+Z is Blender's until it is edited there (handing a history on
  to an equal draft on another line gave some draft another's text in every form tried, break-it rounds 8-11). The
  history follows the chat space's session number and the chat shown in it. The stored Console line must still be
  valid and be the current draft for its history to apply. The add-on's timer prunes histories of removed drafts. The
  composer's scroll goes with the chat as last drawn in any area (``composer_input.keep``). An
  area made a chat again (``editor_types.select_console``) or one that stopped showing the chat any other way (the
  native editor picker, a workspace tab, a join: ``composer_input.sweep`` from the add-on's timer, at most every
  quarter second and never while a window is between screens) takes the newer rows when it shows the chat again and
  none of its old editing, and its picker closes; areas showing the chat at once keep their own. Over a live view
  the focused chat is handed every key it acts on off its own area (``composer_input.takes_off_chat``: Return,
  Escape, the field's keys, its table, Tab's focus move, a key that types); the other typing keys are held there,
  while the window commands and view keys a live view always lets through still pass; a chat switch drops the last
  chat's selection, drag and caret affinity, and an affinity is its draft's, never another draft's at the same index. Escape and a picker opening end a
  drag-select and its autoscroll.
  A selection that a write elsewhere left behind (the caret no longer at one of its ends) is dropped, never widened.
  Any button release ends every drag (a drag-select, either scrollbar), wherever it lands, and so does a tool taking
  the window; a pressed chat button still gets its release. ``test_native_composer_editing`` drives every table entry on both tables,
  ``test_native_composer_input`` the handler and the draw (1x, 1.5x, Arabic), ``test_native_composer_field_keys``
  the keys and clicks through the handler (each break-it round's findings), ``test_native_composer_areas`` several
  areas and a live view in front of the chat, and
  ``test_blender_composer_gui`` the running app with captures, a keyconfig preset reload included.
* The model chip shows the runtime catalog's name for the model, including a
  full ID the catalog lists under an alias (``model_profiles``); an unknown ID
  is shown as it is. It opens a reasoning card: effort title, model breadcrumb,
  Reset, the Fast lightning and a discrete slider with only the efforts the
  model advertises. A chat whose person chose no effort shows, and runs at,
  its model's default: high where the model offers it, else the highest level
  it offers (``chat_settings.default_effort``; ``performance.rst``, "Reasoning
  effort policy"). Reset returns the chat to that default, also after a later
  model change. The breadcrumb opens Select model: one Default row scoped
  to the chat's connection, then searchable, collapsible provider groups with
  account and billing labels. Escape or a click outside closes a popup without
  typing, sending or scrolling the transcript behind it. The slider animates at
  60 Hz only while the card is open, and not at all with Reduce Motion.
* A model, effort, Fast or connection choice made during a request applies to
  the next message; the running request keeps its captured configuration.
* Writing a message in a chat with no running agent runtime starts one in the
  background (``runtime_prewarm``), so Send does not wait for the launch. Nothing
  is sent before Send; emptying the draft, leaving it unchanged for two minutes
  or writing in another chat closes it again (``performance.rst``, "Runtime
  prewarm").

Messages sent while Angelo works
================================

Sending during a running turn is never refused (``steering``, ``chat_pending``, ``steering_delivery``). 1.0.9
showed "Something went wrong" ("The current request is still running; queue the connection for the next message"):
Enter prepared the chat's connection under the running request.

* **Enter** (or the send arrow, drawn beside Stop while a message is typed) holds the message and the message box's
  pictures as a *pending message*, drawn in a tray pinned between the transcript and the composer (outside the
  scroll), oldest first. Its chip says which happened: **Steering** (Angelo reads it at its next step) or **Queued**
  (sent when the turn ends). A message with pictures queues; so does every message while the turn can't take one.
* Each bubble has **Now · After this turn** (switches while it waits), **Edit** (its text and pictures back in this
  chat's message box, after anything typed) and **Remove**. Up arrow in an empty message box takes back the newest.
  A bubble a runtime is reading, or that is being sent, has no controls.
* **Safe steps.** A steer reaches the running request only where the host owns the moment between model steps,
  never while something the model asked for runs:

  - Claude typed plans: after the previous round's plan ran (or failed), as the last block of the next round's
    prompt, "Message from the person, sent while you were working:" then the words (model-facing, never translated).
  - Codex: as a native ``turn/steer`` user message (the person's raw words, ``clientUserMessageId``), written when
    no Angelo call is outstanding: when the last one is answered, or at once if none was. Codex reads pending input
    only when its next model request starts, after every tool output, and Angelo's runtime holds a code-mode cell
    while one of Angelo's calls is unanswered, so nothing runs while it is read. ``features.instant_interrupt`` is
    set off; the runtime holds without it (1.0.10's did not, and a turn ended under an approval card), which every
    cut proves on the bundled runtime (``test_native_codex_approval_hold.py``). The person's own Codex (not Angelo's
    runtime) has no hold: its messages queue.
  - A Codex plan's correction turn carries them as Claude's rounds do; Claude's opt-in direct tools, voice, a
    connected app's task, Angelo's own event turn and a worker-hosted chat's turn take none (they queue).

* **Read, not just sent.** A steer leaves the tray only once the model read it: a Claude round answered it; a Codex
  steer's user item (its ``clientId``) appeared and the model's output followed (an accepted ``turn/steer`` can
  still be dropped by an interrupt). Then it is a user row where the model read it, captioned "Sent while Angelo
  worked", with no Restore of its own: the request's snapshot covers it.
* **Reached means sent, on evidence only.** A message the agent has is never sent again, even if the turn never
  answered it: a Claude round that carried it was written, or Codex echoed it as a user message of the turn (Codex
  echoes what it drains or records, and drops undrained input on any interrupt). It stays the request's row. An
  accepted ``turn/steer`` Codex never echoed comes back (first after a normal end, paused after any other); one
  with no answer in time is not offered again in that turn (Codex does not dedupe by ``clientUserMessageId``).
  A refusal before the agent got it (at once, or later on a worker's lane) brings it back paused, never lost and
  never cut by the tray's limit (``Inbox.not_sent``). After Angelo closes, a Codex message seen but never answered
  comes back paused: the person decides whether to send it again.
* **Known limits** (late or mislabelled, never lost or sent twice): a Claude round written while Angelo is closing
  comes back after the relaunch saying it was not sent, though Claude has it; a steer Codex accepted before Angelo
  cut a runaway or overdue turn is sent after the request, not into its resend. Every chat kind's turn end
  (a worker-hosted chat's too) pauses what waits after Stop or a failure (``chat_pending.turn_ended``).
* **Only the person's requests.** A steer goes only into a request of the person's, never Angelo's own (a worker-done
  event, Continue, a goal step) or a connected app's task; those wait, and Angelo's worker-done event waits for the
  person's waiting messages. On a Codex plan turn, only the final messages after a steer the model read can
  supersede its final plan, so a steer costs no correction turn. The model gets steer text redacted as every
  message is (``Controller.redact``).
* **After the turn.** A normal end sends every waiting message as one request, oldest first (a steer the turn never
  read goes too), through the same path as Enter (``console.submit``: the connection prepared, the scene checked,
  the chosen tools, a fresh observation, a worker chat's lane). A refusal pauses them with its reason on the bubble,
  never an error card. **Stop, a failure, or a request that never started** sends nothing by itself: the bubbles say
  **Not sent** and offer **Send**. An Auto escalation re-runs the request with the steers it read, in order.
* **One way to send.** ``console.send_message`` is what Enter, the send arrow and a card's Resend call: during a
  turn it holds the message (``chat_pending.hold``; an empty or one-too-many message is refused in the same words
  as an idle send), otherwise it starts a request (``console.submit``).
* **Angelo's own follow-ups** (a stop card's Continue, goal mode's next step) go through
  ``chat_pending.send_or_queue``: sent at once when the chat is idle and nothing of the person's waits; otherwise
  they wait in the tray under their own label (the person can remove one) and go out as a request of their own
  after the person's messages. Never steered, never joined to the person's words, never edited or saved. Automatic
  next steps check ``chat_pending.person_waiting`` first: the person's words go first.
* **Approvals.** A steer is the person's words for the model and answers nothing: only Approve and Decline do. While
  an approval card holds the turn's call, a steer waits ("Angelo reads this once you answer the approval above").
* **A connection or model chosen during a turn** never touches the running request: it takes over from the next
  message and the chat says so once (``Controller.select``, ``choose_connection``, ``controller_choice``).
* **Saved with their chat**: ``pending/<chat id>.json`` beside the session (never a field of the chat file, which an
  older Angelo would refuse to save over); after a relaunch they come back paused, never sent by themselves, and
  nothing moves into another chat.
* Readers that mean "the current request" skip steer rows (``request_rows.starts_request``,
  ``person_request_start``); the handoff tells a fresh context a steer was "sent by the person while the previous
  request ran; read during it". Receipts count ``steers_delivered`` and ``pending_sent`` (receipt-only).
* Tests: ``test_native_steering_inbox``, ``test_native_steering_delivery`` (Claude rounds, Codex ``turn/steer`` and
  its events, the turn's end), ``test_native_steering_chat`` (the 1.0.9 defect, deferred choices, sends, rows,
  saving); the running app: ``test_blender_steering.py``.

Models and connections
======================

One chat lists the models of every ready coding connection. Switching keeps the
chat's history, draft, references and snapshots; each connection and model
resumes its own native session and receives only the public turns and results
it missed (``model_routing.rst``, "Per-model native contexts"). Changing
connection turns Fast off.

Connections are managed in ``Preferences > AI Providers`` and from the chat's
connect options (``ai_providers.rst``: sign-in and API-key methods, saved keys,
detected sign-ins, team connections and adapters). No connection is a billing
fallback for another. Media generation connections never enter the chat's model
list or collaborators; see ``generative_studio.rst`` and
``generation_flows.rst``.

Show and hide
=============

In both modes a toggle in the top bar's right-hand part, just left of the
Director / Manual menu, shows or hides the chat; Ctrl+Option+N (Ctrl+Alt+N) does the same
from anywhere in the window, also while typing in the chat (``chat_toggle``).
The toggle is labelled **Chat** followed by its shortcut as bound now, as
Blender's menus print it (``Chat  ⌃⌥N`` on macOS, ``Chat  Ctrl Alt N`` elsewhere;
``shortcuts.text``, ``KeyMapItem.to_string``; just *Chat* when the shortcut was
removed). It is pressed while the chat is shown, its icon is a speech bubble,
filled while shown and outlined while hidden, and its tooltip says what a click
does (*Show the Angelo chat* / *Hide the Angelo chat*). History: 1.0.2's bare
icon went unnoticed, 1.0.3 added the label and the hint, and 1.0.4 put the
shortcut on the button and drew it in Director too, after a user still could not
find how to show the chat in Manual mode (2026-10-21).

A one-time hint says where it is (``chat_hint``, since 1.0.3). It is a kit card
standing right under the toggle, with a small arrow pointing up at it, in
whichever editor lies under it (the chat, the Outliner, the 3D view). The toggle
is the first item of the top bar's right-hand region, which Blender sizes to its
content, at a measured width (``top_bar_fit``, as Studio, Flows and the mode
menu are, so no language clips a label), so its rectangle
follows from that region (``chat_toggle.anchor_rect``, recorded at each draw)
as the button is drawn: its row's width with a label, one UI unit when the bar
is so narrow it shows only the icon (``top_bar_fit.drawn_units``: Blender does
not stretch an icon-only button to its row). The GUI suite checks the
screenshot's pressed fill starts and ends at that rectangle's edges. The card is centred on
the button and kept inside the topmost editor under it that holds the card whole,
unscrolled (``chat_hint.target_area``: a short Outliner under a labelled Chat
button would scroll Hide chat out of view, so the editor below takes it); when no
editor under the button is wide and tall enough it falls back to the top right of
the largest 3D view, beside the navigation gizmo, without the arrow. Its text places the button by what is beside
it ("in the top bar, next to Manual", the mode menu's own label), never by a
corner. It is non-modal: it takes only presses on itself (its Hide chat / Show
chat runs after the click, because hiding may close the very area it stands in),
and it waits behind a crash report, What's New and an update notice:

* **Show or hide the chat**, the first time the person is in Manual mode,
  whether they switched to it or Angelo started in it (a 1.0.2 user sees it once
  after updating).
* **The chat is hidden**, the first time the chat disappears in Manual mode by
  any means: the toggle, the shortcut, Blender's Close Area, its pop-out window
  closing. A visible first hint becomes this one. It closes by itself when the
  chat is shown again; a waiting one that no longer applies is withdrawn.

The card draws the top bar's Chat button as it looks and names the shortcut as
it is bound now, read from the user keymap (macOS spells Option and Cmd); a
removed shortcut is not quoted. Its primary button does what the toggle would
(*Hide chat* / *Show chat*); *Got it* and the close button dismiss it. A
dismissed hint is remembered per user in ``chat-hints.json`` in the state
folder, and dismissing *The chat is hidden* covers both. A hint never seen
(Angelo quit, its 3D view went away) shows again. Director never shows one, and
switching to Director closes a visible one. Nothing shows in a background or
automation run unless ``ANGELO_ENABLE_CHAT_HINTS=1`` (its own GUI suite).

* Hide undoes Show, after keeping the draft (``chat_hide``): a chat Show made as
  a new column beside Properties gives its strip back to the editors it came
  from (the dock's own inverse, ``docking.collapse_chat``); any other chat, or
  one whose layout changed since, closes with Blender's own Close Area, so its
  neighbours take the room. Before 1.0.5 every Hide was Close Area, so each Show
  and Hide moved the chat's width from the 3D view to Properties (shipped 1.0.4,
  Layout tab: 3D view 1881, 1286, 686, 356 px over three cycles). A popped-out
  chat's window closes. The conversation never changes.
* Show docks the chat on its last side (``ui.request_chat_dock``) with that
  draft. Window > Angelo Chat still opens it too. The room for a new column
  beside Properties is counted in the editors that border that column, the ones
  the dock takes the strip from (``layout.neighbour_room``); when they can't give
  the chat its width but the column can give more (Blender's own Close Area on
  the chat can hand its room to the Properties/Outliner column), the chat takes
  its width from that column instead of failing (``layout.plan_dock``). Its layout
  checks (a column spanning the window, editors on one edge) allow for the
  space Blender leaves between editors as it is now: its padding grows with the
  interface scale and Preferences > Interface > Border Width
  (``layout.border_gap``, ``docking.gap``). Before 1.0.5 a fixed 4 px refused
  every dock at UI scale 2 ("The outer editor column must span the window
  height"). A Show that still can't dock says why on a corner card (*The chat
  couldn't open*), since the hidden chat can't show its own error. A dock is
  done when the chat has drawn as the chat, not when its area exists
  (``chat_paint``): the move holds until that area's own draw after the dock's
  last step (at most 2 s; in practice one frame), and only then does corner
  Angelo go and the caller hear of it. The chat itself was always drawn in the
  first frame after the dock. A GUI capture that forces two buffer swaps
  (``wm.redraw_timer`` DRAW_WIN_SWAP) and then reads Blender's front buffer can
  return the window from mid-dock on macOS (a second Properties editor where the
  chat is), so the suites judge the chat by its region's own pixels, read in its
  draw, and retake a picture until it is current
  (``test_blender_chat_launcher``).
* An Angelo corner card (the update notice, this hint) never makes docking or a
  mode change wait (``input_policy.layout_blocking``); a modal card, a real tool
  and Blender's window screenshot still do. Before 1.0.3 the hint's own Show
  chat, and Show or Director beside an update notice, refused or waited.
* In Director, Hide closes the chat's area and the 3D view takes the window;
  Show rebuilds Director's own split (``director.request_mode``), the chat on the
  right at Director's width with its draft. Entering Director always shows the
  chat. Window > Angelo Chat does the same as Show in Director. Before 1.0.4
  Director drew no toggle and the shortcut only said to switch to Manual mode.
* **Angelo in the corner** (``chat_launcher``, since 1.0.4, the maintainer's request): while the chat is
  hidden, in either mode, the raven of the chat's marble wait sits in a bottom corner of the window's largest
  3D view, at the marble's compact hero size (``marble_wait.HERO_COMPACT``, 56 px at UI scale 1) on the Angelo
  button's round card (``round_button``: 76 px, shadow, card fill, edge ring; teal ring on hover), drawn from the
  marble's own cached batches (``marble_draw.draw_still``). It stands on the
  chat's side (Director's chat is on the right), clear of the toolbar, the sidebar and a bottom asset shelf
  or header drawn over the view; the navigation gizmo is at the top and the status bar outside the view. The
  pointer over it lifts its eyes, rings the disc in teal and shows the toggle's label as a tooltip (*Chat ⌃ ⌥ N*).
  A click, or Return with the pointer on it, shows the chat after the event and Angelo goes at once; it comes
  back whenever the chat is hidden, however (the toggle, the shortcut, Close Area, a pop-out closing, a tab
  without the chat). Its input is a passive canvas handler (``input_policy.CANVAS_INPUTS``): it takes only left
  and right presses on its own disc, nothing while a real tool holds the window, and never makes a tool, a dock
  or a mode change wait. It blinks every few seconds only in a 3D view whose own draw is cheap (a blink is three
  redraws of the view; the view's cost is measured between its PRE_VIEW and POST_PIXEL callbacks), never with
  Reduce Motion (Blender's or the system's). Its own draw is a disc, a ring and the raven's batches. It moves the
  moment the chat's state changes where something says so: a toggle, a workspace switch, a mode switch or a
  dock ending or failing, a file load, and an area's editor type or a console's language changing (the Editor
  Type menu, Shift+F keys, a script; Blender's message bus). A click's wait for the chat ends when its request
  does (shown, refused or failed), not after a timeout. Only what notifies no one waits for the twice-a-second
  watch: Blender's own Close Area, a window closing or opening, Maximize Area, and a resize that makes another
  3D view the largest; its draw never stands beside a shown chat meanwhile. Not in
  background or automation runs unless ``ANGELO_ENABLE_CHAT_LAUNCHER=1``. Keyboard: the shortcut on its tooltip
  (the 3D view has no keyboard focus to tab to). ``test_native_chat_launcher`` and ``test_blender_chat_launcher``.
* **The Sessions panel minimized** (``rail_minimized``, 1.0.6, the maintainer's request): minimized, the parallel-edit
  Sessions panel is the same round card as corner Angelo (``round_button``, one drawing for both) at the top right
  of the 3D view, holding Angelo's robot (``rail_glyph``), the number of workers on a teal badge (Main excluded,
  queued parts included) and an amber dot while a worker waits for approval. It stands below the headers drawn over
  the view, left of the sidebar, right of the toolbar, above a bottom shelf, and never on Blender's navigation gizmo:
  ``gizmo_rect`` places the axes and the zoom, pan, camera and perspective column as Blender 5.2's
  ``view3d_gizmo_navigate.cc`` does (the visible rect after overlapping regions, ``UI_SCALE_FAC``, the Navigate
  preferences, the minimal axes, quad view's top-right quarter, a camera view's or a locked view's column). The
  circle goes left of the gizmo in the top row while it stays in the view's right half, else below it at the right
  edge, else (a view narrower and shorter than the gizmo and the circle together, such as 1280x720 at UI scale 2 with
  the chat docked and the sidebar open) where it covers the least of it. The pointer over it rings it in teal and its
  tooltip says *Show the Sessions panel*, the workers' count and a waiting approval; a click, or Return with the
  pointer on it, shows the panel again (kept in the person's preferences, as Workers at once). Its input is the
  session rail's handler's (``rail_minimized.handle``). ``test_native_rail_minimized``.
* **The chat follows workspace tabs in Manual mode** (``chat_toggle.follow``; **off in 1.0.4**,
  ``FOLLOW_TABS``: a followed chat was sometimes not painted until the pointer moved over it, so it waits for
  1.0.4.x; meanwhile a tab without the chat shows Angelo in its corner):
  switching tabs (Layout to Shading, a click, Ctrl+PageUp or a script; the
  message bus on ``Window.workspace`` runs it at once, ``_watch`` twice a second
  as a fallback) docks the chat in the new tab on its side, once that tab has drawn (a dock made
  inside the switch, before Blender laid the shown screen out, left the chat unpainted until the pointer crossed
  it; ``_dock_when_drawn``, at most ``SETTLE`` seconds later), when the person wants
  it and the tab has a 3D view. Wanting it is their last choice
  (``follow_step``, host-tested): a chat seen docked or popped out means yes; a
  chat that disappears while the tab and mode stay the same (the toggle, the
  shortcut, Close Area, a pop-out closing) means no. A tab without a 3D view
  (Compositing) is left alone and the choice carries to the next tab. A tab whose
  own layout still holds a chat shows it. Mode changes place the chat themselves
  (``director_layout``). Before 1.0.4 the chat lived in one tab's layout, so a tab
  switch made it vanish (and fired the hidden hint); the hint now judges only the
  result of a follow (``_watch`` skips it while the chat is moving).

Ctrl+Option+N is free in every non-modal keymap of Blender's keymaps, like
Director's Ctrl+Option+M; both are defined once in ``shortcuts.py`` and live in
the add-on keyconfig (``test_native_shortcuts``, see the Director shortcut in
:doc:`generative_studio`).
``test_native_chat_toggle`` and ``test_blender_chat_toggle`` cover the toggle,
``test_native_chat_hint`` and ``test_blender_chat_hint`` the label and the hint.

When the chat can't start
=========================

A chat that looks ready never has a dead click. Each reason it can't start yet
is shown where the person is looking, as the kit's inline notice with the one
action that fixes it (``chat_start_states``):

* **No connection**: the connect options replace the composer (above).
* **Connected, no model.** A chat is never bound behind the person's back: a
  connection added elsewhere (AI Providers, a confirmed suggestion) binds no
  chat, and an unbound chat adopts the store's active connection of its mode
  when it sends or opens the model list (``ai_providers.rst``). Once bound, its models
  load and the catalog's default shows; a connection offering exactly one model
  has that one chosen. With models of its own and none flagged default, the
  connection's default runs, so the model chip says *Default*, as the model
  list's checked Default row does. When the chat has no models of its own, the
  empty chat's welcome shows a card between its subtitle and the example
  prompts: *Loading your models…* (no action; it ends by itself), *Couldn't
  load your models* (Retry, with the provider's text under Details), *No models
  available* (Retry), or, when other ready connections offer models, *Choose a
  model to start* (Choose a model, which opens the model list). While the chat's
  own connection's models load, the card says loading and never asks for a
  choice. A New Chat (``ui.create_session``) inherits the current chat's
  connection, or the only ready one, together with the models Angelo already
  has for it (``chat_start_states.bind_models``; it loads them when it has none), so a new
  chat on a connection with models shows *Default*, never *Choose a model to
  start*. The model chip and the
  card share one guarded path (``chat_welcome.open_models``): a connection that
  can't be prepared becomes the chat's notice row instead of an ignored click.
* **Another tool holds the window's input.** The chat leaves its events to any
  running modal operator (a transform, a render, an add-on's modal tool) so it
  never takes a key or click that tool expects. Angelo's own passive overlays
  are not such tools: the welcome screen, notice cards and the AI Providers page
  take only the events over themselves (``input_policy.PASSIVE_OVERLAYS``), so
  the chat beside them stays usable. Layout changes and Blender's own window
  screenshot (whose pixels would hold the overlay) still wait for them
  (``interaction_active``); the agent's offscreen captures, renders, sculpt and
  program jobs do not (``tool_running``). Keys typed with the
  pointer over an open overlay are the overlay's. Every Angelo modal operator is
  classified as a canvas input, a passive overlay or a holding tool (an approval
  waiting for Return or Esc); a test fails for an unclassified one. A click on the chat while a real tool
  holds the input shows *The chat is waiting for another tool*, naming it and
  saying how to end it (Esc, or turning off an add-on that keeps running). It has no button, since the chat's clicks are what
  the tool holds, and goes with the chat's first event after the tool ends. The
  chat's input handler starts even beside a running tool, passing its events
  on, so this holds for a tool that was running first.
* **A modal operator says what it has done with a person's input.** An add-on's
  modal operator may be a tool the person is using or an observer (a status
  display, a worker on a timer); its type and options do not say which. The
  event system does, with two read-only runtime facts on every modal operator
  (``wm_angelo_consumed_input.cc``), read from ``Window.modal_operators``:

  * ``Operator.has_answered_input``: its ``modal()`` was given a keyboard,
    mouse, trackpad, tablet, NDOF or XR controller event and returned, whatever
    the result. Until then nothing is known about the operator: its
    ``invoke()`` may already have edited, and a tool waiting for its first click
    reads the same as an operator that only watches.
  * ``Operator.has_consumed_input``: it kept such an event from every later
    handler, with a result that has no ``PASS_THROUGH`` or with
    ``{'RUNNING_MODAL', 'PASS_THROUGH'}``. Blender calls the second "modal
    unhandled" and still gives the event to no later handler, so the person's
    input was taken from everything else. Blender's extension installer answers
    so to every pointer move and every key but Escape (which it keeps) while it
    downloads, and counts as consuming from the first of them.
    ``Operator.consumed_input_age`` is the seconds since the operator last kept
    an event (negative while it never has).

  Both are set inside the handler call that returns the operator's answer,
  before any other handler, timer or script runs, and neither is ever cleared.
  This branch only provides the facts. The edit-tool gate, which lands with
  them in the same merge, uses them with this rule: hold the agent's work for
  an operator that is not passive and that has consumed input **or has not
  answered any yet**. A fresh modal holds until its first input event, an
  observer stops holding at its first pass-through, and a tool holds from the
  first event it keeps. What this costs and does not cover, stated plainly:

  * A tool that passes pointer moves through and keeps only its click reads
    as answered and not consumed, exactly like an observer, between its first
    pointer move and its first kept event. The gate does not hold for it in
    that time, although its ``invoke()`` may already hold temporary data.
  * An observer started with no person at the machine (a timer at
    ``load_post``, a script's ``INVOKE_DEFAULT``) stays unanswered, so the gate
    holds for it until a person's input reaches it. The status bar names the
    operator that holds.
  * *Ever consumed* is a latch. An add-on panel's long-lived operator that took
    one click keeps holding while the panel is open; the status line names the
    operator that holds. ``consumed_input_age`` exists so a later rule can ask
    for recent use instead.
  * A pointer move Blender sends itself (``WM_event_add_mousemove``: after a
    layout change, an undo, a finished download) has the type of a person's
    move and counts as one. An operator that keeps pointer moves is marked by
    it without the person touching anything. Timers, the window losing focus
    and Blender's internal events (file selector, drop, action zone, gizmo)
    set nothing. Which event types are input is decided by exclusion below
    Blender's internal range (0x5000), so a device type a later Blender adds
    there counts as input until it is decided otherwise. A type added in the
    internal range does not count, and the test that walks every named type
    fails until it is listed.
  * A worker that edits the document on a timer and passes all input through
    is never consumed. For a macro the marks are on the macro, which is the
    window's modal operator for its steps.

  ``test_blender_operator_consumed_input`` runs real operators through the
  window's handler stack; ``wm_angelo_consumed_input_test.cc`` covers every
  event type Blender names.
* **Auto-save runs with the chat open.** Blender's auto-save waits while any
  modal operator runs, and the chat's input handler runs in every window that
  shows the chat, so up to 1.0.5 Angelo never auto-saved while the chat was
  open. The canvas inputs and passive overlays carry the native
  ``MODAL_PASSIVE`` operator option (``OPTYPE_MODAL_PASSIVE``), which auto-save
  ignores; each takes it from its classification
  (``input_policy.modal_options(bl_idname)``), never by hand. Any other modal
  operator, Angelo's holding tools included, still makes auto-save wait and
  retry every 10 ms until it ends, as in stock Blender
  (``test_blender_autosave_passive_modals``).
* An open picker that fails to draw is closed, so it can never take clicks
  while showing nothing. An event that raises in the chat's input handler is
  logged and passed on rather than ending the handler, and a handler that ended
  anyway is started again (``input_policy.handler_running``).
* The setup card's settings import waits for a running turn, since the chat
  now works beside the card.

Before 1.0.2 the chat counted the welcome screen and notice cards as a tool in
progress: on a first launch, with the welcome or a What's New card still open
over the 3D view, the drawn chat ignored every click and key until a restart
(which does not reopen them), and a chat connected outside it read "Choose
model". ``test_native_chat_start_states`` covers every state without Blender;
``test_blender_chat_start_states`` proves them in the running app on a real
first launch, with screenshots.

Fast
====

Fast is the provider's paid priority tier, separate from effort, and its
controls appear only for a model whose catalog advertises one. Enabling it asks
for confirmation bound to the current chat, connection and model; effort and
Reset never enable it. Each Codex turn requests the default or the selected
tier explicitly, so Fast is never sticky. Claude Fast uses Claude Code's
``fastMode`` on a supported Opus model and draws paid usage credits, not a
subscription's included usage. Fast turns off when the selected model has no
Fast tier (a catalog change also posts a chat notice) or the connection changes.

Usage meter
===========

A bar along the top of the chat (``chat_usage``) stays put while the transcript
scrolls under it. A new chat shows it as soon as a connection is selected, before
anything is sent, so the plan's window is in view while the person decides
whether to send: "0 tokens" with, on a plan, the busiest window the runtime has
reported for that connection (ring and text), or on an API key or team "≈ $0.00"
with the *Estimate* label (``chat_usage.fresh``: no message from the person or
the agent yet; host notices do not count). Any other chat shows it from the
moment its first counted request starts (a chat from before the meter shows it
from its next request; earlier requests were never counted, so it never claims a
total for them). ``test_blender_chat_usage`` reads the drawn bar in a fresh chat
on a stand-in plan, API-key and team connection. It shows the chat's total tokens
(cache reads included), how much of their input was cached ("93% cached":
cache-read tokens divided by all input tokens, that is cache reads, cache
writes and uncached input) and, beside them, the estimated spend on an API key or a
team connection (``≈ $0.42`` with an *Estimate* label), or on a Claude or
ChatGPT plan the plan's busiest window as a ring and text ("5-hour limit: 34%
used", amber from 80% or when the plan refused a request) and "Included in your
Claude plan", never a dollar figure. While a request runs the total grows with
the runtime's running totals and ends in "…". A narrow chat drops the plan's
name first, then the Estimate label, then the window text, then the cached
share; the tokens and a
dollar figure (with its "≈") always stay. Clicking the bar opens a card hanging
from it (popover ``"usage"``) with two scopes, **This chat** and **Since Angelo
started**: the token split (cache reads, cache writes, uncached input, output)
with the cached share and a one-line definition of it, one row per connection
and model, the chat's last request (its tokens, cached share and, when paid,
estimate), the plan's windows with their reset times, and what the numbers
rest on.

* **The running turn's tokens.** ``usage_meter.turn_tokens(controller)`` is the
  output (thinking included) of the request in progress: what the runtime has
  reported, plus four characters a token for what streamed since its last report
  (Claude's ``RoundStream`` reports every delta: text, plan JSON, visible
  thinking; Codex's text and reasoning deltas are counted where the controller
  receives them). Each report settles the estimate and the receipt is the final
  count; hidden thinking streams nothing, so the count holds still there. The
  live row shows it beside its phase and clock (``usage_view.turn_label``); the
  row itself belongs to "Transcript activity". Display only: never in a receipt,
  the ledger or anything a model reads.
* **Where the numbers come from** (``usage_meter``). A finished request's
  receipt (``telemetry``): the tokens every provider turn reported, the
  connection mode, the served model and the session's cache TTL, plus its
  read-only consultations. Codex warm-ups count since Angelo started, never in a
  chat. Per-chat totals are kept in ``usage.json`` in the state folder, written
  on a background thread and bounded to 1,000 chats and to the reader's own
  1 MiB (the oldest chats are left out of the file first), so a file it writes
  always reads back; a larger file an earlier build wrote is read once and
  trimmed. A file that can't be read now, or another version's, is never
  written over: the totals stay in memory and a later write adds what it holds.
  The chat file itself is unchanged, so an older build still opens it. The
  totals since Angelo started are memory only.
* **The estimate.** Tokens times ``model_profiles.rates`` for the model that
  served the request, with cache writes at the session's TTL rate and the
  per-request prompt size for stepped prices. A Claude turn served by several
  models is priced at Claude Code's own list-price figure. A model without a
  published price is counted in tokens and named as not priced, never as $0; a
  request a runtime did not fully report (a stopped turn) makes the totals a
  lower bound ("At least"). Every money figure says Estimate and that the bill
  comes from the provider (or, on a team connection, the organization's
  providers) and can differ. This is not the team console's metering, which the
  gateway does on its side.
* **Plan windows** (``usage_windows``). Kept per connection from what the
  runtime sends with its replies, never requested: Claude Code's
  ``rate_limit_event`` (2.1.292 and later: the limiting window's utilization and
  reset, and the 5-hour and weekly windows when the responses carry them, and
  whether extra usage is in use) and Codex's ``account/rateLimits/updated``
  (primary and secondary windows, sparse updates merged). A window whose reset
  time passed is dropped until the next reply reports it; the card says how old
  the report is. API-key sessions receive none.
* **Cost on the chat path.** None of this runs before a request is sent. A
  finished request adds its receipt in memory (``usage_meter.record``; the file
  write is on the background thread; a chat's close writes what is still owed
  itself, ``agent_execution.rst``). The bar's parts
  are recomputed only when their inputs change; the card only while it is open.
  Any failure leaves the bar out and the chat draws as before.
* **Worker chats write no usage** (``worker_usage``, design A′). In a worker
  Blender, the telemetry store, the usage ledger, the team task count and the
  plan windows forward each record to Angelo as one ``usage`` or
  ``telemetry`` event, and write no file. The worker still keeps the record in
  memory for its own reads. Angelo writes each record once, keyed by its id,
  through the same stores and in its own state folder, never one the worker
  names. So the per-connection windows and the Team reports have one writer
  and stay whole. A record that cannot be sent is dropped, never written in the
  worker. A chat whose stores do not forward is never hosted
  (``worker_usage.covered``). Pinned by ``test_native_worker_usage``.
  ``test_blender_chat_usage`` measures the chat's own draw time with the bar
  shown and hidden (``performance.rst``, "Usage meter").
* Tests: ``test_native_usage_meter`` (estimates, ledger, windows, wording),
  ``test_native_usage_meter_hooks`` (the controller's receipt and both runtimes'
  window events, the live count), ``test_native_chat_usage`` (cached bar, what a
  narrow bar keeps, card blocks and placement) and the GUI fixture
  ``test_blender_chat_usage`` (the bar and card in API-key, plan and Arabic
  layouts, real modal clicks, draw cost).

Approvals
=========

* **Auto bounded edits** ("Approve for me") is the default for a new chat and
  for a saved chat with no choice (``chat_settings.DEFAULT_APPROVAL``): it
  approves validated typed edits, programs, recipes, preview Accept/Discard,
  native sculpt passes and flow edits, and nothing else. **Ask for approval**
  ("Ask before changes") reviews each scene mutation. **Read only** rejects
  every mutation, including Python, and cancels queued changes. A chat keeps
  the mode saved with it; a new chat never inherits another chat's choice.
  Only a missing mode takes the default: any other value outside the three
  (a typo, a mode from a later build) reads as Ask, and ``angelo.set_approval``
  refuses it. External CLI conversations are created in Ask
  (``external_cli.rst``).
* **Plan mode** (``plan_mode.rst``) is Read only with ``options.planning``
  set: the chat researches and proposes approaches, and only the person's Go
  on the plan card (or Stop planning on its chip) leaves it, in the setting
  the card shows. The approval control reads *Planning* meanwhile; choosing
  another mode there also ends planning.
* **One-time move to Auto.** A chat saved before Auto became the default holds
  Ask only because that was the old default: loading it moves it to Auto once
  and saves ``approval_version: 2`` with it (``migrate_saved_approval``; a later
  version also counts as moved), so an Ask chosen afterwards survives reloads.
  Read only and External CLI conversations are never changed. A build older
  than the marker drops it when it saves the chat, which would make a
  deliberate Ask look like the old default again; every 1.0 build writes the
  marker.
* ``RequireAskForEdits`` on, as a managed or organization policy
  (``enterprise_policy.rst``), makes every chat Ask: Auto reads as Ask
  everywhere (``clean_options``), and choosing it says "Turned off by your
  organization." instead. The chat keeps the person's own mode
  (``stored_options``; the policy is applied when the mode is read, never
  saved), so it is back in that mode when the policy lifts. ``AllowAutoApproval``
  off is separate: edits stay in Auto, and no script runs without its own
  review.
* Python needs exact-code review unless the person turns on **Trust scripts for
  this chat** (``agent_execution.rst``, "Trusted scripts for an open chat") or,
  in Auto, **Always allow scripts** ("Always allow scripts" there). The script
  approval card in an Auto chat offers it beside Approve and Decline, with a
  note of what scripts can reach (``script_access.SENTENCE``: "Scripts run
  with your access: they can read and change your scene and your files,
  including files other apps run or read. Only allow scripts you would run
  yourself." No "can't" claim, since the confinement's documented routes leave
  none it guarantees today; a "What scripts can reach" link opens the first
  section of ``script_confinement.rst``, which names every route a script still
  has: the 2.1.0 reviews' A-8, M-1 and S-2) and that Preferences can turn it off;
  Preferences > AI Providers and the add-on preferences show the toggle (or the
  organization's lock) with the same sentence and link, as does the Trust
  scripts for this chat dialog (``script_access.SURFACES``). With it on, the composer's label in an Auto chat reads "Approve for me
  · scripts allowed" and the approval popover's footer "Scripts run without
  asking in Auto." Only the person changes it (``agent_execution.rst``, "Always
  allow scripts"), and a script that refers to preferences or to Angelo's own
  add-on, or that would replace the open file, always asks.
  ``angelo_execute_python`` is not a sandbox: approved code
  has Blender's file, network and process privileges, and Stop cannot
  interrupt a running script. A parallel worker's chat inherits the lead's
  Trust scripts for this chat in Auto, and in Ask every worker script asks
  (``agent_execution.rst``, "Worker chats"). A card's Approve, Review and
  Decline act on the chat whose card it is (``session_id``), never only on the
  chat shown now.
  File writes and deletions need individual approval in every mode. Applying a
  scene change requires Blender's Global Undo. Tool calls dispatch to a bounded
  main-thread queue; ``agent_execution.rst`` specifies the tools.
* **Waiting for the person is the card, never a status** (``approval_wait``).
  A step waits exactly while a pending call waits for the person's Approve or
  Decline (``worker_consent.awaiting_person``: never one approved, automatic,
  running or revoked, nor a mirrored worker call its worker runs itself); a
  connected app's waiting signals (the status bar, a call's ``state``, a
  task's ``state``) read it too; the chat draws its card in place of the live
  row, and no controller status says "approval" (in 1.0.9 an expired or
  answered card left "Waiting for your approval" on the live row until the
  runtime's next status, minutes on Codex). The session rail's tile for a chat
  with a card reads "Waiting for your approval: <the card's title>", and its
  click opens the chat at the card: whole, its buttons at the transcript's
  bottom, when it fits the painted transcript; else from its top (chips and
  title) just under the pill leading to its buttons, which never covers it
  (``approval_wait.POINTER_ROOM``; 2.2.0), and at the very top when the
  transcript is too short for the pill and a row of the card
  (``approval_wait.pointer_room``, judged on the painted height on every
  draw); a transcript that paints nothing keeps the reveal, and its opening
  shield, for the first draw that does (the same for an app's conversation
  opened from its notice or a hidden session's reveal). Limits of a short
  pane: from ``POINTER_TOP`` (43 points) to under ``POINTER_ROOM`` plus an
  action row (81 points) the pill is drawn over the top of a tall card opened
  at its top; under 43 points there is no pill, so such a card opens at its
  action row; under a row's height (30 points) no action row fits whole, and
  reaching a card's actions needs scrolling or a larger pane. An opening
  shield whose card expires while the pane paints no transcript still starts
  on the first draw that does (test_native_hidden_wait pins it: it guards the
  opened chat against a double-click either way); until then a press on the
  composer can clear the canvas's hits, and enlarging the pane restores them. The
  transcript's layout is one rule (``approval_wait.geometry``): no pill, R12's
  own; while the pill shows, rows that fit the painted space under its room
  lie there and never scroll, and rows that don't scroll until the oldest
  lies just under it. A card's title is its header whole, up to two lines, "…" only at
  the end of the second; its words never spill into the body. When the person has
  scrolled the transcript so the card's buttons are out of view, a pill at the
  transcript's top names the card and its click scrolls to it. Whether they
  are out of view is judged where the transcript's clamp puts the view without
  the pill: only a shown pill keeps ``pointer_room`` above the oldest row
  (``approval_wait.top_room``): a history that fits is laid out under it
  (``layout_height``), one that overflows may scroll that far past the
  transcript's top, on every draw while it shows,
  so a card opened at its top stays there. The pill sits
  at the top, and for a second from the draw that reveals the card (however
  long that draw took to come) its spot, a little wider than the pill and
  never past the transcript (top or bottom), takes no click and shows no
  hover (an inert hit; a second click within that second does nothing; after
  it the spot is no hit at all, for hover and press alike, and a press
  reaches the card), so a double-click's second press never lands on
  the revealed card's Approve or Always allow, however short the transcript. A
  switch the person did not click (back to the lead after a merge) never
  scrolls. In Auto, a card says why it asks, in a line its rule's reason code
  selects (``auto_reasons``): ``Controller._auto_bounded`` is
  ``bounded_reason(...) is None``, so the code that made the step ask is the
  one that picks the words, never a list of tools; the card reads ``(msgid,
  fields)``. The codes: a kind of step Auto never runs (bakes, deletes,
  background jobs, downloads and imports, exports until the new-output-file
  rule lands), a text file (it always asks: the maintainer, 2026-11-05), a
  scene program that sets an add-on's render engine, a worker start past
  Auto's limit for one message, and a merge that adds another copy of a part.
  A branch of the rule may return its own ``(msgid, fields)`` instead (the
  new-output-file rule's denied decision: renders and exports to new files in
  the project's folder run in Auto; overwrites, deletes and writes elsewhere
  still ask), or ``UNDECIDED`` before it has decided, which shows no line; a
  script that names preferences or Angelo's own add-on always asks, and so
  does one that names an operator replacing the open file, each with its own
  line (``consent_exclusion``). Every code the rule returns in Auto has its line or
  a stated reason for none (``NO_LINE``), pinned by the test. Cards that state
  their own reason (a recovery review, a collaborator's usage, a script a
  standing consent would run once allowed, a worker chat's own admission gate)
  get none, and so does a chat whose Auto decision is not the base rule
  (``explains_auto`` is False: a worker's lease, the lead's mirror of a worker
  chat). A status the host sets for one call's work ("Working in Angelo",
  "Waiting for a render", "Generating media") ends with that call
  (``call_status``), handing the row to another pending call's own status, if
  any, else to Thinking. None of this decides what asks, which is unchanged,
  and none of the card, rail or pill text reaches a model; a connected app's
  conversation ``state`` (``external_agent``) reads the card's predicate, so it
  never outlives the card, and the status no longer names work that ended. Pinned by
  ``test_native_approval_wait`` and, in the window with real clicks and the
  app's own tool pump, ``test_blender_approval_wait``.
* **Every card says until when it waits** (``approval_wait.until_text``): "Waits
  for your answer until 18:42", the local clock time of the call's deadline
  (``tool_deadlines``: from admission; a held scene moves it later, and so does
  a card being reviewed: ``approval_wait.review_hold``), with
  seconds when it falls within the current minute; recomputed at each draw, no
  timer. A step the host ended because it ran out of time before anything of
  it ran reads a neutral **Expired · nothing ran** chip, never a red Failed, and
  its opened row says why: nobody answered its card in time, or it ran out of
  time before it could start (``call_ended``: a closed ``ended`` value on the
  step's row, set by the host at the expiry only when the call never executed,
  mutated or committed and no preparation may have had effects; never in the
  result the model reads). Any other ``EXPIRED`` (a download that failed while
  it ran, a submitted job) keeps reading Failed, and rows saved before keep
  their status. Group titles count "1 step expired". Pinned by
  ``test_native_expiry_state``.
* **A card asked again** (``review_again``): when the person's Approve meets a
  binding that changed while the card was shown, the card stays, its header
  reads *Asked again* and its first line names what changed ("What this step
  uses changed while it waited (the scene: an edit, a selection or an
  evaluation), so it is asking again. Check it, then approve."); for a second
  after it is drawn its Approve takes no click (``agent_execution.rst``).
* **A click the person aimed** (``approval_arming``, 2.0.0): every control that
  grants (a card's Approve or Review & approve, for bounded edits, paid
  generations and scripts alike; Always allow scripts; Always allow this file;
  the preview review card's confirmation and Accept) takes a press only once
  it is armed: ``SHIELD_SECONDS`` have passed since it was first drawn, and the
  person aimed at it, by moving the pointer into it from outside (at any time
  since it was drawn; leaving it drops the aim), or by any real move inside it
  once its shield has passed, a hand's jitter included (a press refused there
  shows "Move onto the button, then click", and the next real move recovers it;
  a pointer that never moved never aims). The click that brings the
  window forward aims too and never grants itself, which lets a press grant only
  ``SHIELD_SECONDS`` (the longest double-click) later; no other press aims, so
  presses alone, however far apart, never grant a card that appeared under a
  resting pointer (one approved card replaced by another in its place). A control that
  appears or reappears starts again, and so does one that arrives under a
  pointer that was not on it, so a pointer resting where a card appears never
  approves it with one press. The same control laid out again while it stays
  drawn (rows streaming in around its card) keeps its shield, and its aim only
  while the pointer was on it before and is on it after. A granting press
  releases where its control is drawn now if the pointer stayed on it; dragged
  off, it cancels. When Angelo's window loses focus, and when it comes forward
  again, every shield in it starts again and every aim goes. Only the press that
  arrives with the window's activation (the click that brings it forward,
  wherever it lands) is that click: it never grants and it aims, so the next
  press there does once the shield has passed. Brought forward without a press
  (Cmd-Tab, the Dock, another app opening it), the window has no such click: the
  person's next press is an ordinary one, so a resting pointer never grants. C
  keeps this record from the window manager's own notes and every surface reads
  it, so two handlers of one press agree (the re-review of acd0d465ee9). 2.0.1 (the maintainer: "I have to double
  click approve", then 5 and 6-8 clicks while an app drove the chat): every
  streamed row re-laid the card out, restarting its shield and dropping its aim,
  and a move made during the shield never counted, so presses kept landing on
  nothing. The C authority (grant_operators.rst, "Click tickets") applies the
  same rule to an approval's own controls. The keyboard grants only a control the person focused with Tab,
  once its shield has passed; Return with nothing focused grants nothing (the
  review card's Return no longer accepts). Other controls take their click as
  before. GUI suites click a grant with ``qa_input.aim``. Pinned by
  ``test_native_approval_arming``. Reason: a card that appeared under the
  pointer, or the click that brought the window back, could approve a paid
  generation that spends credits.
* Approval cards describe the change in plain language, naming objects rather
  than handles, with the exact code or parameters under Show code or Show
  details. A card never claims more than the step does: a script's body reads
  "The agent will run this Blender Python code. Review it before approving."
  whatever the script does (the model's own description is the title), and a
  tool the card has no wording for asks "Approve this step". The card's single Approve button looks disabled only while
  what approving commits is not all on screen (the next item); for an
  unreviewed script it reads **Review & approve**, and its first click only
  reveals the code.
* **What approving commits, whole on screen** (``approval_disclosure``, ``disclosure_gate``, 2.2.0): a card whose step
  commits more than the step itself (a Fab asset: "Also adds it to your Fab library, accepting {license}.", the
  approval message's ``disclosure``) draws that sentence again in its footer, directly above Approve, so the two are
  on screen together however short the chat. Each draw measures that copy (each row as high as its glyphs reach,
  ``disclosure_gate.row_top``) against the transcript's viewport and against what is drawn over the transcript,
  including what is known before the transcript draws (``chat_overlays_ahead``: the Rules page, the @ list, the
  blocked notice, a tooltip). While any part is out of view or covered, Approve is drawn disabled with no hit and the
  card says "Scroll for more": no click, and no Return or Space on a focused Approve, approves; the withheld Approve
  also leaves the Tab order with its copy number (``card_kit_focus``). Decline and the card's other controls still
  work. Pinned by ``test_native_approval_disclosure`` and the GUI suite ``test_blender_chat_approval_gate`` (swept
  over interface scales and scroll positions against the glyphs really drawn, left to right and Arabic). Reason:
  Codex review of c20323b5aa7, MUST 3: Approve could be pressed while the licence it accepts was scrolled away.
* The decision cards (approval, native preview, work on a copy) are drawn by
  ``chat_card_draw`` in one anatomy: a status chip (amber "Needs your
  approval" with an amber rail; teal "Preview · not applied" or "Working on a
  copy"; the kit's status chips, plus a paid chip on approvals that spend API
  credits, ``approval_families.PAID_TOOLS``), and beside it a kind chip saying
  what the step does: "Scene changes" only for the tools the controller
  checkpoints as scene edits (``SCENE_CHANGES``, checked against
  ``mutation_checkpoints``), else the tool's own ("File export", "File write",
  "File delete", "Team upload", "Media Studio" and others, ``KINDS``, or by a
  validated argument such as a team library import's ``into``, ``ARG_KINDS``);
  ``test_native_approval_kinds`` keeps every tool that can ask in one of them,
  and a name in none shows no kind chip. Then the action as the title, plain rows, technical detail in a framed
  block, and one action row at the card's bottom (teal primary, quiet
  secondary, a text toggle). The hits keep their actions, so approval and
  preview semantics are unchanged. A program's steps are grouped by
  consecutive kind and counted ("2–33. Material principled · “Red”, “Blue”
  and 30 more", ``approval_steps``). Details stay the complete exact review;
  in a right-to-left language they draw with the shaping font, because the
  mono font has no Arabic forms. A
  preview's summary is counted change chips and plain sentences ("1 object
  added", "All 5 checks passed"); when its record is gone, Accept and Discard
  are disabled with the reason on hover. The job card shows a teal progress
  bar and "Step 2 of 12", and its height is measured so Stop never covers
  text; the changes pill measures its counts. The cards lay out in the
  canvas's unscaled pixels and draw under its one scale factor
  (``chat_view.ui_scale``); a program's review rows are prepared for that
  same scaled width (``approval_review.prepare_canvas_reviews``), or the card
  would never appear at a UI scale other than 1. Details keys known to
  ``detail_keys`` ("Kind", "Target", "Material identity") show in the
  interface language; values, names and numbers stay exactly as submitted.
* A Generation Flow's run approval (``flow_chat.approval_layout``) uses the
  same language: amber rail, "Needs your approval" and "Uses API credits"
  chips, "Run Generation Flow “Hero”" as the title, a teal Run button,
  Decline and Details.
* Accept on a native preview opens **Accept this preview?** as a centred
  Angelo card over the 3D view (``review_card`` on ``card_host``), not a stock
  dialog: what the preview does in plain words (``review_text``: Added,
  Changed and Removed objects by name with their kind, "Mesh · 8 vertices",
  "Objects in the scene: 3 → 4", every check with Passed or Failed, and a
  caveat only when changes are not listed or not read back), the exact
  submitted settings one click away in a mono box, the "I reviewed this exact
  result" checkbox, Cancel and Accept. The words are display only: the
  operator's review lines, the review fingerprint and what the agent receives
  are unchanged. ``ANGELO_OT_accept_native_preview``
  still prepares the review in ``invoke``, waits (modal) for the card's
  decision, and runs its unchanged ``execute``: Accept without the box ticked
  is refused, Return accepts and Escape cancels, as the dialog's keys did.
  When Blender ends the operator itself (its window closes, a file loads),
  its ``cancel`` (``review_card.end``) removes the timer and the card, so no
  card is ever shown later for an operator that is gone.

Transcript activity
===================

Two or more consecutive steps of a turn fold into one work group
(``chat_rows.group_blocks``): "Working · 6 steps" with a spinner while it runs
(never "on the scene": what its steps change is not known yet; its newest step
stays visible under it), a summary such as
"Made 2 changes · Checked 3 things" when done; a click opens the steps. Each
step row has an icon for its kind of work, a plain-language title and the
kit's status chip (Running, Done, Done with problems, Done with warnings,
Failed, Declined, Stopped, Needs you, Preview, Reverted). A finished step whose
result carries a report's verdict says what the report found
(``activity_text.VERDICT_STATUS``: ``errors``/``fail`` read "Done, with
problems" in coral, ``warnings``/``warn`` "Done, with warnings" in amber), and
the row of a call whose approval card is waiting reads Needs you, as the card
does (``approval_wait``). A finished step whose tool has a report card of its
own (``step_reports.CARDS``: the rig check, the engine export) shows **Show
Report**, a teal text link before its chip (on every row of a chat too narrow
for the words beside each report step's title, a page icon with them as its
tooltip: one form per chat, ``step_rows.form``), which opens that card again
from the step's result: once
the card is closed, or in a later session, the row is the way back to what the
report found, never only the call's raw details (2.2.0 UI/UX audit FX-10).
The rig check's card checks again the armature the step checked, found by its
handle in the scene the window shows and then held by identity (a rename is
followed; a namesake or a replacement is never it). When that handle is stale
(after Undo, a reload or a delete) the card shows the findings the step recorded,
as they were, saying the armature can't be checked again here (W-20 r2). A
step's title its room would cut wraps to a second line, and is elided only past
that (``step_rows.lay_out``).
A step whose card the person declined or that a Stop ended
(``DECLINED``, ``CANCELLED``) reads Declined or Stopped, never Failed, and the
summary says so ("Looked at 1 thing · 1 step declined"), in lead and worker
chats alike: it was the person's choice, and it did nothing to count. The
titles, kinds and chip states come from ``activity_text``: an unknown tool or
error code falls back to a generic phrase, never its name, and the Claude
runtime's plan call (``StructuredOutput``) reads "Planning the changes" while
it is written, then "Planned the changes". A title reads true for its state:
every tool's title has three forms (``chat_titles``, ``activity_text.EXTRA``
and the generic phrases by kind): the past for a step that happened ("Ran
Blender Python"), the progressive for one under way, a running step or a
generation still in flight ("Running Blender Python", "Generating media"),
and the action for one that did not happen, queued, waiting for approval,
declined, stopped or failed ("Run Blender Python" beside its chip); a noun
phrase ("Scene edit") is one entry for all three. ``chat_titles.happened``
(completed without an error) and ``in_progress`` (running) decide. A planned
step and a call under review read as actions. A read that did not happen says
"Inspect", "Check" or "Open", because "Read" is past and present alike in
English but not in translation. ``chat_titles.tool_title`` (the console, the
changes popup) adds the state as a suffix ("· declined", "· stopped"), except
"running" beside a progressive title, which already says it; a tool it has no
title for reads the generic phrase of its kind, never its id.
Host-verified results, script and plan failures and restore outcomes draw as
the kit's inline notice: a friendly headline (an error code or exception class
becomes a sentence) and one suggestion, with the stored text, ids and
exceptions under a collapsed Details; a plan that simply completed is one
muted line. All of it is display only: stored rows and everything the model
reads are unchanged.

Tool rows expand to show the tool, its arguments or code, the actual result and
errors (a plan call shows its operations, never its reply). Thinking rows show only reasoning text the runtime supplies
(or, without any, how long the model worked: "While a turn runs" below); while the
model reasons, the live row adds the latest title of that summary ("Thinking ·
Planning the stone footbridge", ``plan_progress.summary_title``), so a typed
plan, which shows no reply until it is written, says what it is working on
during the reasoning before it. The title is the runtime's own public summary, drawn as data and never
requested for display; when it arrives within the reasoning is the runtime's
choice and has not been measured. While a round
writes its plan the live row reads "Preparing the next steps" with the plan's
steps under it as they are written, muted, each with a "Planned" chip
("Deck", "Post ×4", "Rail ×2", "Grey Stone"); they are drawn only and leave
with the plan, and a step becomes a real row only when it runs
(``agent_execution.rst``, "How long a turn may run"). The changes pill and
Scene Changes popup show native read-backs (names, transforms, geometry,
materials and modifiers) for at most 1,000 objects and 1,000,000 vertices,
reporting truncation. They are not a complete RNA audit or a live diff after
manual edits or Undo, and external effects are not tracked.

Every tool's change report follows one schema (``chat_changes.report_problems``):
``added`` and ``removed`` hold ``{name, type}`` records and ``modified`` holds
``{name, fields}``, all three as lists in any report that names one of them;
``truncated`` is a bool, and ``file_changes`` lists its ``written`` and
``deleted`` paths. ``controller.finish_tool`` checks every result against it.
In the native suites (``ANGELO_STRICT_CHANGE_REPORTS``; not LIVE suites,
which run as shipped) a drifting report adds the error to the tool's result
and keeps everything else in it. In a person's chat the report is read
normalized: a group it lacks is empty, and an entry it can't read is still a
row. No single row, card or report stops the chat from drawing
(``chat_guard``). The transcript's rows and the cards after it (approvals,
the live row, preview and job cards) are built, counted and drawn one by
one. One that raises is drawn plainly: who wrote it and up to three lines of
what it says, over its own rectangle, with its clicks dropped and the drawing
state restored. An approval falls back to a plain card that says what the
real card says before its Details (``approval_review.preview_text``: the
title, the body with its usage label, and the warning). It keeps Decline, and
keeps Approve only when those words were built and approving needs nothing
else the real card holds. A script's code, a reviewed program and a flow
run's selection do need the real card, so a plain card offers Decline alone
for them; a card that fails while drawing keeps the same answer. Each kind of failure is logged once, and each draw's failures become
``chat_view.last_error``, so the GUI suites that check it still fail. The
Changes popup does the same per report.

While Claude Code streams tool input, a Claude plan's reply is drawn in its
chat row as the model writes it, and kept only when the plan arrives (a plan
that never ran leaves nothing), and a script being written is named in the
live row by its own description (``agent_execution.rst``, "How long a turn
may run"). In 1.0.4 the well below ships off (``script_overlay.SHOWN``): the
A/B that would ship it did not pass its pre-registered rule. With it on, the
code shows as it is written, in a well under the live
row's steps (``script_stream``, ``script_overlay``): a caption with the line
count so far ("Writing the script: 142 lines") and the newest five lines in
the code font, the line being written brightest with a teal caret. The well
is five lines tall from its first line, so the row never grows line by line;
it updates at most twice a second, like thinking (the lines still held show
when the call's block stops, ``live_throttle``), and leaves as soon as the
code is complete (the script is written; its "Planned" step stays while the
plan's later steps and reply are written) or with the plan's status (the plan
arrived, the runtime refused it, a later call started over, Stop, the turn
ended). Lone surrogates in the code are drawn as U+FFFD. The lines are redacted whole each time they are drawn,
holding back a tail that could begin the connection's key, and are never
stored, saved, handed off or sent to a model; the script that is reviewed and
runs is the complete call. The recorded Opus 5.5 footbridge builds of the
1.0.0 scene campaign wrote their script for 35-44 s after the plan started,
the longest still stretch of a one-shot after the model's thinking.

On the opt-in direct route (``claude_direct``) an Angelo edit tool's call shows
its provisional step as its input streams, as a plan's steps do, and an
``angelo_execute_python`` call its code in the same well; the call's end takes
them away and the host draws the call's own row when it runs it. A lookup
shows nothing until it runs, milliseconds later. Codex delivers each tool call
whole (``item/tool/call``), so a Codex script cannot show before it arrives;
its reasoning summaries and a typed plan's steps already stream.

Waiting for the first step: carved from marble
==============================================

Before a turn runs its first step, the model often plans for 20-60 s. The chat
shows that wait as the Angelo raven carved out of a block of marble, drawn by
the chat's own GPU canvas (``marble_mark``, ``marble_carving``, ``marble_wait``,
``marble_draw``, ``marble_host``):

* **Two sizes.** A hero mark (112 px at a UI scale of 1) in its own block under
  the turn's request, and a 22 px raven on the live row where its spinner was.
  The hero shrinks to 56 px once the first step runs and leaves with the turn; a
  voice turn, and the first frame of a turn before the timer has seen it, keep
  the spinner.
* **Carving.** The block is a jittered grid of triangular chips (8 x 8 cells on
  the hero, 4 x 4 on the icon), pale stone with a darker edge per chip and a
  few grey veins on the hero. Chips fall outside-in on a steady schedule that
  approaches 72% of the block as ``1 - exp(-t / 22 s)``, so they slow as the
  block thins and a long wait never runs out of stone.
* **Real events only.** A chisel tap (a burst of 5% of the chips, a little dust
  and a small shake, never past 80%, at most one per 0.5 s) marks the
  progress the chat already has: the plan call starting ("Preparing the next
  steps"), more provisional plan rows (``plan_steps``), and a new line of the
  runtime's thinking summary in the live row (``plan_progress``). The reveal is
  the turn's first step: the first tool row after its request, or the plan
  call's row once the runtime accepted it (a refused plan is no step). The rest
  of the stone falls, the raven looks up and blinks, and from then on the live
  row's raven is cocked 7° and blinks every 3.8 s while steps run, beside the
  turn's clock ("While a turn runs" below). Nothing is timed to look like
  progress.
* **Thinking summaries.** A GPT summary names the live row by its title
  (``summary_title``). A Claude thinking block without titles names it by its
  latest finished sentence (``summary_line``, at most 64 characters, cut at a
  space): the hook is in place for runtimes that stream summary text, and
  inert while Claude Code omits it, as it does for Opus 5.5 unless asked.
  Only debug mode asks for it: ``debug_thinking.SHOWN_TO_EVERYONE`` is off
  for 1.0.4, because the whole-task Opus A/B measured +11-14% cost and +8-10%
  wall (``performance.rst`` "Streamed progress"). Either way the
  line is the runtime's own text, drawn as data, and a new line is a tap.
* **Reduce Motion.** Blender's Reduce Motion preference, or the system's
  (macOS Reduce motion, Windows "Show animations" off, ``motion_preference``),
  asked once per turn: chips fade where they stand (no flight, dust or shake),
  the raven does not blink or tilt in motion, and the hero's size changes in
  one step.
* **Cost.** ``marble_host``'s timer exists only while the drawn chat runs a
  turn (started by the chat's existing 0.1 s poll) and asks for a frame only
  while something moves, at most 12 a second. Its 24 Hz scheduling granularity
  remains for the clock and transitions. A frame does not lay the chat out
  again: while a wait runs the chat's full draw is kept as a texture
  (``marble_frames``), and a frame the timer asked for draws that texture and
  the two marks over it. The timer adds the cost of all chats it requests in
  one tick. Costly draws slow the cadence further. The native
  GUI gate checks the 2% whole-frame CPU budget, including composition that
  the own-draw timer cannot measure. The animation pauses while the person orbits,
  scrolls a view, drags or runs any other modal tool, during playback, when the
  window is out of focus and when no mark is in view. It reads the controller
  and never writes it: the provider threads, the event pump and native dispatch
  are untouched. The measured cost and the ratchet operations are in
  ``performance.rst`` ("Chat waiting animation").

``test_native_marble_waiting`` covers the geometry, schedule, events, reveal and
frame scheduling without Blender; ``test_blender_chat_waiting`` runs a real turn
through the stand-in Claude CLI and checks state, frames and pixels at both
sizes, before and after the plan arrives, and with Reduce Motion.

While a turn runs: phase, clock and silence
============================================

A long think must never look like a stuck one (a user asked for exactly that). The live row's header
(``live_progress``, drawn by ``chat_rows``) always says three things while a turn runs:

* **Phase.** "Waiting for the model" until the API's first event for the turn (Claude ``message_start``, Codex input
  accepted); then the status's label ("Thinking", "Preparing the next steps", "Provider busy, retrying…" for
  Codex resends and Claude Code's ``api_retry``). While a step runs, the host's work: "Working in Angelo",
  "Searching the web", "Consulting another model" or "Generating media". Host statuses never read "Thinking"
  ("Staging native program" reads "Working in Angelo"). An approval replaces the live row with its card.
* **Status line.** After the raven, the line reads like a coding agent's status line: "• 1m 9s · 562 tokens ·
  Thinking", a breathing teal dot, the turn's elapsed time, its output tokens so far (``usage_meter`` owns the count
  and its words; no count, no token part) and the phase. The line is a marble mark (``marble_draw.paint``): drawn over
  the kept picture, so a tick costs one cheap frame, not a layout. The timer asks for a frame each new second, which
  still comes while the window is out of focus (someone watching from another app sees the time move), and for the
  dot at 8 frames a second while nothing pauses the wait (none with Reduce Motion). A modal tool, view navigation,
  playback or no mark in view pause it like the raven. A painter that fails loses only its own frame. A blocking script on the main thread cannot be
  drawn over: the row shows "Working in Angelo" before it and the time catches up after it. When the turn ends,
  a muted "Worked for 1m 58s" stays under it (``worked_ms`` on the request row, never sent to a model).
* **Silence, said honestly.** Providers report signs of life (``turn_activity.signs``: accepted, the last model
  event, the last event of any kind, keep-alives included, ``TurnActivity.heard``). Only a model round in progress is
  judged: between rounds, while a step runs or while the runtime relaunches, the host is the one working and no note
  shows. A thinking row with no summary text for 20 s adds a muted line: the model is working without sharing its
  thoughts. A stall needs evidence: a runtime that sends keep-alives (Claude Code) has sent nothing at all for 180 s,
  or one that sends none (Codex) is silent for 180 s with no reasoning item open, since an unsummarized reasoning
  item is a quiet model, never proof of a dead connection. Then the dot turns amber and the line says for how long,
  that it may still answer and that Stop ends the turn; anything arriving clears it. The clock belongs to the
  request that started it (``Controller._begin_metrics`` stores it with the request's generation), so an External
  app's read or work never shows an earlier turn's time. The host's own give-up after 10 minutes of silence is
  unchanged.

A thinking row opens to the runtime's summary. When the runtime sent none (Claude Code without summarized thinking
asks the API for brief updates only; Codex requests summaries, and the model leaves many reasoning items without
one), it says how long the model worked and what it led to, one whole translatable sentence per outcome ("The model worked
for 2m 10s without sharing its thoughts, then wrote a plan with 8 steps."). A home folder in any of this text reads
"~" (``live_progress.personal``: macOS, Linux and Windows forms, names with spaces, percent-encoded, under a mount,
``~user`` and ``/root``; web addresses are left whole). All of it is display only: nothing is
stored, sent to a model or changes what runs. ``test_native_live_progress`` covers the rules without Blender;
``test_blender_chat_waiting`` checks the clock in the running app.

When an approval waits in a hidden chat, the corner launcher names its card and
shows an amber mark. The status bar also names the first unseen in-app card,
including in workspaces without a 3D view. A card in another chat has a pointer
in the current chat. Opening any of these routes selects that conversation and
reveals its current card; it never approves it. Transcript presses are blocked
before the first reveal draw and the whole transcript is shielded for the
normal double-click interval afterward. Hidden canvas hits and focus are dropped.
A reveal is bound to the exact pending call, its epoch, generation and delivery
owner, and the controller's request (including a mirrored worker's request).
Reusing a call ID never transfers an earlier reveal to a new request. A stale
reveal target is dropped; the opening click shield still lasts through its first
viewport draw, even if the original card has finished or been replaced.
The waiting list is refreshed by the existing pump/watch, never by drawing. It
reads whether a chat is shown now (``chat_toggle.chat_shown``), so the chat just
hidden lists its own card at once, never after the next watch. That is a live
read whenever no window is between screens, even before the toggle's watch has
run once (a fast start hides the chat before it does); only while a window is
between screens does it use the watch's last answer.

Attachments and drops
=====================

Attach PNG, JPEG or WebP images; UTF-8 text and code (``.txt``, ``.md``,
``.rst``, ``.py``, ``.json``, ``.csv``, ``.yaml``, ``.obj``, ``.mtl``, ``.svg``,
``.gltf``); PDF; or ``.blend``, ``.glb``, ``.fbx`` and ``.stl`` assets: up to
four files per message, images up to 5 MiB and other files up to 20 MiB. Each
is copied privately into the state folder, never into the project. Images are
sent as image inputs. Text is untrusted context: 12,000 characters go with the
message and ``angelo_read_reference`` reads further excerpts of up to 32,000.
PDF text comes from Angelo's bundled pypdf, run in a child process of its own
Python (``pdf_text``: first 64 pages and 1,000,000 characters, 20 s of page
reading, a 30 s hard deadline, memory limits, no OCR), never on Blender's
main thread: the provider worker extracts the PDFs
of the last 80 messages before a turn connects, and ``angelo_read_reference``
(which runs on the main thread) answers ``"ready": false`` with a note to ask
again while a background thread extracts one it has not seen. Each attached
file is extracted once (``ReferenceStore.content``, keyed by the snapshot's
name, size and modification time): a failure or time-out is kept for the
session rather than retried every turn; attaching the file again retries it,
and a missing PDF reader (a damaged install) is never kept. 3D assets are references only, never
imported or executed automatically; the agent brings one in when asked
(below).

Using an attachment in the scene
--------------------------------

Agent scripts can't open the chat's own copy of an attachment: it is in the
state folder, which the script confinement keeps private (2.1.0,
:doc:`script_confinement`). So a picture reached the model's eyes but never the
scene, and a script that tried was refused as if it had touched settings or
keys (a 2.1.0 user report: a character modelled from an attached PNG). Since
2.2.0 the one route is ``angelo_attachment_file {reference}``
(``attachment_file``; deferred, never by voice), and Angelo brings the file in
itself: no script is handed a file, so nothing it makes is a folder a script
may open.

* **A picture** (PNG, JPEG or WebP) is loaded as a new image, packed into the
  document, and kept only when its packed bytes are the attachment's (SHA-256);
  it is named after the person's file and stores that name beside the
  document (``//<digest>-<name>.<ext>``, so different pictures with the same
  name get different Unpack destinations next to the .blend),
  never a private path: the image's own path and its packed entry's, which a
  saved .blend keeps and Unpack's "original file" uses
  (``team_library_import.beside_document``, also applied to every packed image
  a model import keeps). The result's ``image`` names it in ``bpy.data.images``, so a
  script uses it as it is (an image empty, a texture node, a camera
  background). An attachment image has a fake user so it survives save and
  reopen before anything references it. The result says ``created``,
  ``repaired`` or ``reused`` in ``image_status``. Reuse repairs legacy Unpack
  paths, including names with no digest, and adds missing save retention in
  one Undo step. Reuse with both already in place reports
  ``scene_changed: false`` and adds no Undo step.
* **A model** (GLB, binary FBX, OBJ, static standalone USD, STL or PLY) goes through the team
  library's import (``attachment_import`` over ``team_library_import``): its
  format from its content with the team library's bounds (a GLB names nothing
  outside itself, FBX uses the embedded-only texture mode from :doc:`fbx_io`,
  OBJ skips material sidecars, static standalone USD has no external dependencies or source-backed animation,
  and STL and PLY name no other file), imported into a new collection
  "Attached · <name>" in the chat's scene with the importers' self-contained
  options, then scrubbed (unpacked images, Text datablocks and scripted drivers
  removed), the scene's units, frame range and world kept, and a failed import
  rolled back and checked. The result's ``objects`` names the new objects and
  ``collection`` their collection. Nothing in the file runs. USDZ is refused
  because package-only native resolution and file opens are not established.
  The team library documents the native reader options. An importer's
  or Blender's error text never names a local path: the copy is said by the
  attachment's name, its folders as Angelo's private copies, and the home
  folder as ``~`` (``attachment_refusal.without_paths``); a failure always
  names the attachment.
* **Never a .blend** (it can carry scripts and drivers), a multi-file glTF, an
  ASCII FBX or anything else: the refusal names the formats that come in. A
  text attachment is read with ``angelo_read_reference``, which the refusal
  names.
* **One Undo step** for a new import or a repair ("Bring in “name”"). The
  checkpoint is taken first. Global Undo with at least one step and a ready
  Object Mode history are required at the write. Undo Memory Limit must be
  zero. The native asset transaction captures the live document before any
  import write, including edits since the last Undo snapshot. After read-back
  and encoding it publishes the import and verifies its live predecessor.
  Undo returns to that predecessor and Redo restores the import. A failed
  encode can restore the live state without publishing or clearing prior Redo.
  When rollback reinstates the recorded history, it retains the dirty-ID
  evidence needed for ordinary Undo and Redo from the restored live state.
  If restoration cannot be confirmed, the result carries the request
  checkpoint and the native publication and recovery facts. The row offers
  Asset Recovery when the native owner can restore, and otherwise gives
  checkpoint guidance.
  A call refused from its arguments and the chat's records alone (not
  attached, gone, a text file) takes none (``refused_up_front``). Both routes
  bind the execution window, document, scene, workspace and view layer at
  approval and recheck them before the native transaction and its writes.
  A pending import refuses if the workspace or view-layer lifetime differs at
  handoff, even in the same scene. A layer recreated by Undo or replaced under
  the same name is a new target. Window lifetime still uses the survey in
  ``live_target.window_ref``, which can miss address reuse between two surveys.
  An Ask click in a secondary editor uses
  the same bound executor as Auto. On the main thread, folder delivery checks
  the exact pending call, turn, parent, transport, deadline and approval mode
  under the same lock as Team Library. The folder grant and private copy must
  still belong to the read job at write-start. A pre-write error settles under
  that lock too, so a revocation that wins is reported and its copy is released
  (``attachment_folder.finish``). The existing
  edit hold keeps that event queued until the person's modal edit ends.
* **The private copy** is written into an exclusively created directory under
  ``<state>/attachment-copies/<chat id>/`` (``attachment_file.copies_folder``).
  The creator's directory lets it clean up when the file descriptor cannot
  supply an identity. Delivery and later cleanup require the path and the
  recorded descriptor identity to agree. Directory ownership is retained
  when removal fails. The UI timer keeps the original receipt and retries
  its cleanup after the result has been delivered or the chat has closed.
  The folder goes with the chat when it is
  deleted (``attachment_file.forget``). Nothing goes into the chat's file
  workspace, which every chat with an unsaved document shares (round-1
  break-it review).
* ``reference`` is the attachment's id, never a path: only a file the person
  attached to this chat (this message's or an earlier one's) is brought in,
  read from this chat's own snapshot folder, rebuilt for each call from the
  state folder and the chat's id (``attachment_file.own_references``), never
  from the chat's reference store, which a script can change in place. Another
  chat's file, a generated view or an unknown id is refused, so other chats'
  attachments, settings and keys stay private, within one limit: the chat's
  id is read from Python state, which a script in the same process can change
  in place, so a script that rewrites it can have this tool bring in another
  open chat's attachment (script_confinement.rst, "Known limits in 2.0.0";
  closed by the helper process).
* Auto runs it without a card; Ask shows one naming the file ("Bring “name”
  into the scene": the attachment's name, or the folder's label and the file's
  path in it) with the usual Scene changes chip. Admission checks the submitted
  folder file's anchored metadata before publishing its label or activity.
  After approval, the folder reader requires the same folder selection and
  checks the file again when opening it.
  The header fits the name to its available width. Details wrap the full
  submitted relative path, up to the 1,024-character format limit.
  A read-only chat refuses it. Worker chats, collaborators and connected apps
  have no access to the tool. The card
  says only this file's case (a picture packed into the file, or a model in a
  new collection, either one Undo step; ``attachment_approvals``), and a picture
  attached to the chat shows itself at the right of the card's title, as it does
  on its composer chip (a square at the chip's left; a model or document shows
  its kind's icon). Pictures are prepared off the draw by
  ``studio_tile_previews``, which redraws Media Studio and the chat when one is
  ready (2.2.0 UI/UX audit RA-1, RA-5).
* The finished step's row names the file ("Brought in “name”") and, under its
  title, where it went (``chat_rows_under``): "Packed in this file as image
  “front”" with the picture's thumbnail, or "In the new collection “...”" with
  a Show link that selects those objects (the ones still in the view layer) and
  frames them in a 3D Viewport of the chat's window, never an Undo step of its
  own. Nothing moves the person's view by itself while the agent works (audit
  RA-3, RA-4).
* ``attachment_file.write_copy`` is a grant entry: agent code that calls it is
  refused.
* A file in a folder the person attached as context (Folder as context…) comes
  in the same way: ``angelo_attachment_file {path, folder?}``, the path and
  folder name as ``angelo_context_folder`` gives them (the working folder when
  ``folder`` is left out). The folder is bound when the call is admitted
  (``attachment_folder.bind``: the folder's id and grant generation): the Ask
  card names that folder and the file is read only from it. Switching the
  working folder while the card waits refuses an implicit binding. An
  explicitly named folder keeps its binding while the same grant holds.
  Removing and reattaching a folder ends either binding, and a call admitted
  with no folder never reads one attached later. It is read through the folder's own
  ``ReadOnlyFolder`` (anchored at the folder, links, junctions and second names
  refused, no hidden, credential, repository or Angelo state name, no other
  drive, at most 20 MiB, judged by the folder's read grant in C) on its own
  thread (``attachment_folder.FolderCopyJob``, as a folder read runs), only
  pictures and models (``attachment_folder.SCENE_SUFFIXES``). A folder the
  person removes, a Stop or a document change meanwhile leaves nothing: the
  grant and the stop are asked before the copy is written, after it and at
  delivery. The read job owns a ready copy until delivery and removes it
  when the call is cancelled or the chat closes. It is brought in
  when the result is delivered, on the main thread, never while the person's
  own tool (a modal edit) runs: the delivery waits first in line with every
  event after it (``edit_tool_hold.defers``). The controller then checks the
  originating window's current document and scene, the call's turn and the
  folder grant before starting the scene mutation. The result names
  neither the copy nor the folder's place on the disk.

What the model reads names the route and never a private path: a turn that
carries attachments lists the pictures' reference ids and ends with one
sentence (``attachment_file.ROUTE``); the attached files' excerpts carry their
reference id, not the snapshot's path; and ``angelo_read_reference`` on a
picture or a binary asset says there is no text and names the route
(``reference_errors.NO_TEXT_NOTE``). The sentence also asks the agent to say so
before working from a file it can't see or bring in.

A script refused for opening a snapshot anyway is told what was refused
(``attachment_refusal``): the confinement's private-file refusal of a path in
``<state>/references`` (POSIX or Windows separators, any case on Windows)
becomes "An agent script can't open the chat's own copy of an attached file
(reference <id>). Call angelo_attachment_file ...", in the script's error, its
printed output and any value it returned, with the private path removed; the
person's activity row reads "A script tried to open an attached file where
Angelo keeps it. The agent asks Angelo to bring attachments into the scene
instead.", both in its headline and under the failed step's title: any step
the confinement refused says its reason there (``activity_text.refusal``), so
the person reads what the agent reads (audit RA-2). The chat's private copies
folder is said the same way. Every other private path keeps the confinement's own reason, and the file stays refused:
the confinement is unchanged.

**Known limit in 2.2.0.** An attached picture reaches Codex models as its
private snapshot's path in the turn text (``<image … path="…">``,
``runtime_filter``), so that model can read the profile folder and account name
in it. Text excerpts and tool results name no local path; hiding the remaining
local paths from the model (picture routes included, forwarded by an opaque
reference instead) is scheduled for the next release, with the rest of the
path-free work.

Validation: ``test_native_attachment_file`` (the tool, the import's checks, the
refusal text on both platforms' paths, what the model reads),
``test_native_attachment_folder`` (a folder file's read),
``test_blender_attachment_file_gui`` (the card, a picture and a model brought in
in the real window, one Undo, a folder file) and the live attachment
cases (``eval_attachment_tasks``: ``attach-<case>`` task sets, a dev and a
held-out split; ``test_blender_attachment_cases`` proves their checks; the
person's attach step, which stands in for them, is ``eval_attachment_attach``,
imported by the live driver alone), run before and after the change on Claude
and GPT models.

Files dropped on the chat attach through Blender's native multi-file
``FileHandler``; a dropped .blend is attached, not opened. A busy turn rejects
attachments without side effects, and typing or pasting a path never attaches.

A picture chip opens the picture full size to mark it up and comment on it (2.1.0); chat bar :menuselection:`+ -->
Mark up
a picture…` opens the newest picture, or captures the 3D view. The marked picture, the original and a structured
block of the comments and marks go as one message: :doc:`attachment_markup`.

The + menu
==========

The chat input bar is Angelo's main navigation, in Director and in Manual (1.0.5). Its **+** opens one menu built from a
registry (``chat_destinations``): a feature adds a ``Feature`` at its module's ``register`` instead of a button
somewhere else, and ``chat_add_menu`` draws whatever is registered, in ``order``, under its ``section`` heading. Shipped
(``TOP_LEVEL``): **Image or file…**; **Media Studio** (in Manual it switches to the Media Studio workspace; in Director,
or a Manual file whose Media Studio tab was deleted, it opens Studio's own window; ``studio_toggle``,
``studio_workspaces.show``); **Generation Flows**, a group with New Flow, the templates (``flow_templates``, the same
list every entry point shows) and the person's flows (``flow_open``; a picked flow opens on Manual's Generation Flows
tab, or in its own window in Director or when that tab was deleted); **Workflows** (Media Studio on its Workflows tab,
such as Character in parts: ``angelo.open_media_studio`` WORKFLOW, ``studio_toggle``); **Base meshes**; **Rig**, a group
whose **Work on hands** is one row that one click chooses (``hand_rigging.rst``, "Choosing the hand tools"; the group
below). A worker's chat lists neither tool (``Feature.lead_only``): Send performs chosen tools on Angelo's own scene
only (``console.execute``), and a worker's chat works on its worker's document, so a chip there would do nothing. A
feature is one row that runs an operator, or a group whose rows open as a **page** of the menu (a Back button above
them; Esc or Left goes back), never inline, and the menu remembers nothing between openings: **+** always opens at the
top level. Built-in groups (``chat_destinations.GROUPS``) keep the top level short: **Video** holds Video, Make Video
from This Shot and Video from This Camera Move; **Render** holds AI Render, Render region and Bake maps…; under one
**Tools** heading (2.1.0), **Model** holds the modelling tools (Shape Cut, UV Layout, later import) and **Inspect**
holds Select Through, Tension Map, UV Checker and Check a rig for a game engine; **Rig**, in the place the hands tile
had, holds Work on hands and the rigging tools (Retarget animation, Make game rig, Root motion, Export clips, IK
controls, Switch IK/FK; ``doc/angelo/rigging.rst``), each lane mapping its own tool into a group
(``chat_destinations.PARENTS``); each row's route is written as a role in ``features.rst`` (the Rig group's rows in
``rigging.rst``). A member keeps its own row, operator and module; a member whose group is not registered is drawn at
the top level, and a group with no member to offer is left out, so no feature is ever hidden.
``chat_destinations.shown()`` is that top level (``TOP_LEVEL`` less any empty built-in group); every check of the top
level in view reads it, never ``TOP_LEVEL`` (a host rule), so a group without members yet is never expected.

**Row budget (2.1.0).** At 2.1.0's start the grid had no room for one more tile at 1280 x 800 in any language,
while five lanes were adding tools; the coordinator's ruling made the four inspection tools one tile and gave
modelling tools one. ``chat_destinations.ROW_BUDGET`` (9) is the most rows of grid tiles the top level shows without
scrolling at 1280 x 800 in every language with the grid's longest title. Rows, not tiles: the grid has two columns,
so a tile joining a section with an odd count fills its half-row for free, and a tile count was exact for one parity
only. ``test_native_chat_add_layout`` counts the rows the grid lays out, keeps the budget exact (filled to it the menu
fits everywhere, one row more scrolls somewhere) and refuses a grid past it, naming the groups a new tool can join.

**Paths people are told (2.3.0).** The agent's feature guide (``feature_guide``) and these documents tell people the way
in by the menu's labels. Written by hand, such paths drifted when a tile was renamed or a tool moved into a group
("Render tools" after the tile became Render), and a check that read them out of prose kept missing new phrasings, so
they are data: a guide entry holds its paths as tuples of labels (``Guide.paths``, named "§1" in its text and rendered
there), and a document writes each as one role, :menuselection:`+ --> Create --> Render --> Camera Look`, whose first
step is "+" alone. Every Angelo row declares the first surface its click reaches (``Feature.opens``, ``leaf(opens=)``: a
card, dialog, file browser, tool, window, sidebar tab, web page or done, or a tuple of them where it depends on the
state; a group shows its page). ``test_native_feature_reach_paths`` walks every path against the labels the menu draws
(``reach_paths``), each alternative on its own: each step drawn exactly, headings only over their tiles, members only
through their group, nothing after a row, no path ending on a heading. The guide names the menu in none of its five
scanned fields (name, what, reach, agent, suggest; its examples are not scanned) except through its paths, lists no row
of a path's level or of the page it opens after the path in its sentence (a whole item after a comma, "or", "and" or a
slash, parenthetical notes dropped), and reaches each of its ``menu`` rows; a document (``doc/angelo/*.rst``, top level)
leads into the + menu only through the role, continues no role past it, names no row of its level or of the page the
role opens in bold in its sentence (to a full stop or a blank line) and names no row in bold (a bold run whose whole
text is a drawn label) in a sentence that mentions the + menu by one of the fixed tokens outside a role; each role
stands apart from the words around it and no simple table has text in a column margin (the two RST rules checked; the
rest of RST is not). Each declaration is checked call by call (a row built as a dict, such as the Render Engine rows, by
its own ``opens=`` value and both branches of its conditionals, checked for validity only, not against operator code),
and must name at least one surface its operator's own code visibly opens where it opens any of the recognised ones: an
overlap read from the code, not the click's context or the row's properties. Leads written in free prose are found only
by fixed tokens ("+ menu", "**+**", "chat bar's +", "(+" before an arrow), a stated limit: that is why paths are data.
The path walk omits dynamic row labels: Render Engine labels (read from the scene, though their ``opens=`` values and
both branches of their conditionals are still validated), the base-mesh "Match the size of {name}" fit toggle,
saved-flow names, and the asset-specific Stop editing label. Also not checked: the release notes and packaged Markdown
(plain translated text), Blender's own menus, and whether a row is shown in a given state.

**Every feature in view without scrolling (1.0.8).** The menu was a list of two-line rows whose groups opened inline
and stayed open across launches (``chat-add-menu.json``): at a 1440 x 900 screen it showed 10 of its 19 features, 6
once Generation Flows had been opened, and a new row pushed Workflows below the fold. It is now a launcher
(``chat_add_layout`` places, ``chat_add_draw`` draws, ``chat_add_nav`` holds the view and keys):

* A search field with **Image or file…** beside it (``Feature.placement`` ``bar``; icon-only when the field needs the
  room, the footer strip still naming it on hover); then a two-column grid of 38 px tiles (a 32 px glyph and the title)
  under the section headings (Create, Start from, Tools, Share); then the footer: one strip that describes the
  pointed-at or keyboard-focused tile (its title and why line, as tall as the longest description in the person's
  language), and the ``footer`` features as text buttons (Report a bug…, Request a feature…).
* Titles are never cut: one line, or two balanced whole-word lines (``text_layout.two_lines``: spaces, hyphens, the
  catalogue's U+200B word marks, and Chinese or Japanese without marks only where kinsoku allows); a title that cannot
  fit two lines in half a row takes the whole row.
* The menu is as wide as the chat allows up to 480, never past the chat's edges, and as tall as its content, up to
  the chat's height above the composer. A menu narrower than 300 has one column.
* Typing with the menu open searches every feature and every row inside a group (engines, flows, templates, base
  meshes), each result saying which group it lives in; a group result opens its page. Esc clears the search, then goes
  back, then closes (``popover["esc_back"]`` tells ``chat_view`` the menu owns the key). The arrow keys move over the
  grid by row and column, Tab walks every stop, Return activates, Backspace with no search goes back.
* Every top-level destination has a glyph of its own, at both sizes: a grid tile's 32 px glyph and the small mark beside
  a bar button or a footer link (``plus_glyphs``: drawn once on a 32-unit square). In 2.2.0 Media Studio, Photo to 3D
  model… and Workflows shared one glyph, the bar drew a plain + for Attach and Mark up, and the footer's four links
  one speech bubble; ``test_native_plus_menu_glyphs`` fails on a shared glyph on the top level, a bar or footer item
  with no mark of its own, or a placeholder dot. Rows shown together on a group's page differ too: a family shares a
  motif, never the whole glyph (the Rig rows a smaller figure with each row's mark, the Video rows a film frame or a
  camera; on Apps and settings only the Connect rows, one per app, share the plug). A group and its members keep
  distinct glyphs when one search returns them together.
* A chosen tool (a base mesh, the hands) shows a teal check on its tile; a worker's chat leaves its tools out and the
  grid reflows; in a right-to-left language the canvas mirrors the grid and the glyphs stay upright.

**Small windows and large interface scales (2.2.0).** At a 1024 x 700 window in Director the grid had no room, and
the Model tile sat below the fold. When the full grid does not fit, ``chat_add_layout.fit`` takes the first layout
that does. First, by width alone: when the bar's buttons, even as icons, would leave the search field less than its
least width, they become one **Attach** tile at the top of the grid, a page of them. Then, by height, in this order:

1. Denser rows (35 px tiles, 15 px headings): every tile is still one click. A 1280 x 800 laptop on a 100-dpi display
   needs it; the grid was 8 to 26 units short there in every language.
2. The footer's links fold into one **More…** link, whose page lists them, because they are the least used.
3. The section with the most tiles (Create) becomes one tile: its name, how many features it holds and its first
   tile's picture. Its tile opens the section as a page (``chat_destinations.section_rows``).
4. The next largest section does the same, and so on, only as far as it takes.
5. Beyond every promised size, the describing strip goes, then More becomes a tile of the grid, so the bar and a row
   of tiles stay inside the chat.

Collapsed tiles come first, in their sections' order, then the sections still shown under their headings. A
collapsed tile alone on its row takes the whole row and lists, after its title, the titles of the tiles it holds, whole,
as many as fit, then how many are left ("+2"; ``chat_add_draw.contents``; 2.2.0: the lone Create tile left half a row
empty).

A group opened on a section's page goes Back to that page (``chat_add_nav``'s page trail). At the common laptops
(1440 x 900, 1280 x 800, also on a 100-dpi display) nothing collapses, so every feature stays one click.

The promise (coordinator ruling, 2026-11-27): nothing scrolls, and every feature is reachable from a control wholly
in view, in all 21 languages, at:

* a 1024 x 700 window at interface scales 1 and 1.25;
* 1280 x 800 and 1440 x 900 at scales 1, 1.25 and 1.5.

Below that room (1024 x 700 at 1.5, or any of these at 2: a 512 x 350 screen) the promise does not hold, but every
feature stays reachable: the describing strip goes, the menu stays inside the chat with no title cut, and its list
either fits or scrolls with a **fold cue**. The cue sits in a band the list keeps under its rows
(``chat_add_layout.cue_room``): a badge pointing down while rows are below the fold, one pointing up while rows are
above it, side by side when both (``chat_add_layout.fold_cue``, drawn with the thumb by
``chat_add_menu.draw_scrollbar``). Every scrolling page and the search results keep the same band, so no row is ever
under a cue.

At the largest scales (Resolution Scale 4: a chat 85 to 136 units wide) the menu gives up room in this order, each
step only as far as it takes, so the list always shows a whole row of tiles (2.2.0: at 4 the menu opened at a floor of
one row, ran past the chat's top with an 11-unit list and no feature could be reached):

1. **Over the composer.** The menu opens above the composer while that room shows the bar, its first three rows of
   tiles with their headings (``LEAST_ROWS``; all of them where there are fewer, never less than its tallest row), the
   cue's band when the rest scrolls, and the footer. In less, it covers the composer, as much of the chat as its content
   takes, with a 4-unit margin (``SNUG``) to the chat's top (uiux CW-9: at 1024 x 700 x2 one row showed above the
   composer in English, while German covered it and showed five).
2. **Margins, then pictures.** In one column, where some title has a word wider than the room beside its picture, the
   menu takes the chat's width (``SNUG`` margins); where a word still does not fit, the tiles drop their pictures and
   chevrons, and the whole tile opens its page (``chat_add_layout.room``); a page's rows do the same
   (``chat_add_menu.wrap_subtitles``). Lines break between words only (``text_layout.word_lines``): a word wider
   than even a bare tile is shortened at a grapheme boundary on its own line. The fallback uses the same break
   opportunities as the two-line layout. Arabic titles and descriptions keep the source's protected spans and
   reopen isolates across rows. The whole label shows in a tooltip while the tile or row is pointed at or has
   keyboard focus. Every tile's and row's whole title is recorded as its name
   (``popover["names"]``), shortened or not. Page titles take one or two balanced lines, more if their words need
   them (``chat_add_layout.page_header``).
3. **Pinned chrome.** The cue keeps its band only where the band leaves a whole row; in less, the list's thumb alone
   says it scrolls. A page's header stays pinned while a row shows under it; in less, it scrolls with the rows
   (``chat_add_layout.stack``), clipped to the list.
4. **The search field** is never wider than the bar; with no room for a placeholder it shows the magnifier alone.

In a chat 120 units tall (1024 x 700 at 4) a three-line tile is taller than the list under the bar; it scrolls through
the list and every part of it can be clicked. ``test_native_chat_add_fit`` holds the promise and the room beyond it in
English, German and Arabic; ``test_native_plus_menu_small_rooms`` holds 2, 3 and 4 at 1024 x 700, 1280 x 800 and
1600 x 1000 in all 21 languages, and ``qa_plus_menu.step``, which GUI suites use to reach a feature, opening a
collapsed section's page on the way and wheeling towards a tile scrolled out of view. ``test_blender_plus_menu_fold``
lays the promise out with the app's fonts and draws it at 1x in 1440 x 875, 1280 x 775, 1024 x 700 and the default
window, and at 1.25, 2 and 4 in 1024 x 700, 2 and 4 in 1280 x 775 and the default window (``@w1024s125``, ``@w1024s2``,
``@w1024s4``, ``@w1280s2``, ``@w1280s4``, ``@s2``, ``@s4``; English, German and Arabic): beyond the promise, real
wheel steps reach the end of the list with its last tile whole, and Generation Flows is reached through its collapsed
section's page with a row of the page in view; no tile or page row breaks a word. The same suite lays the menu out
at 2 and 4 in all 21 languages: every feature has a control, the menu is inside the chat, and no line ends inside a
word (``qa_plus_menu.words_whole``). A search field too narrow for its
placeholder shows "Search", never a cut word (``chat_add_draw.placeholder``). The field keeps at least the short
placeholder's width (``chat_add_layout.search_least``); when the bar's buttons would leave it less, they fold into the
Attach tile. The short "Search" carries Angelo's message context, so Blender's own "Search" ("Suchbereich", a search
area, in German) never replaces it; 2.2.0's Arabic field at 1.25 showed an empty box.

``test_native_chat_add_layout`` lays out every feature the modules register (read from their own ``Feature`` calls) in
all 21 languages with the canvas fonts' advance widths (``fixtures/menu_font_advances.json``, rounded up per glyph as
the canvas rounds them): every feature in view and nothing scrolled at 1440 x 900 and 1280 x 800, no title or
description cut. A new feature that would push the menu past the fold fails it: place it in a group, or merge sections.
``test_blender_chat_start_states`` checks the same in the app (Director), with real fonts.

Rules
=====

Standing instructions the person writes once and Angelo follows in every request (2.1.0, ``project_rules``,
``project_rules_host``, ``rules_sheet``, ``rules_ui``). Two scopes, both only ever the person's words:

* **This project**: a Text data-block, "Angelo Rules", marked with the ``_angelo_rules`` custom property. It saves
  with the .blend and travels with it, shows in the Outliner's Blender File view, and is never written into a glTF.
  A Text a library links in is never read. Rules are words: the Text is never a registered module.
* **All projects**: ``rules.json`` in the state folder (owner-only, written whole and replaced), never in a document.
  Each text is at most 4,000 characters; control characters (but newline and tab), surrogates and text-direction
  overrides are refused, so the text reviewed is the text the model reads.

**Delivery.** The rules that apply are one block of the request's context (``context_ledger.TurnBlocks.standing``,
``project_rules.model_block``): sent whole to a new native context, again only when they change, and once as "none
now" when they are removed. Never in the runtimes' base instructions, so the cached prefix never moves; the same
block reaches Codex and Claude. They say what the person wants; they never grant anything: approvals, file roots
and budgets stay host checks. Angelo still reads no ``CLAUDE.md``, ``AGENTS.md`` or rules file by itself (see "Web
and file tools"); Rules is what replaces them.

**Review before use.** Every text has a decision, kept by the text's SHA-256 (never by the file it came from): Use,
Don't use, or none yet. What applies is held in C (``rule_decisions`` by digest, and ``global_rules`` as the All
projects text's digest), never in Python state a script could rewrite; ``rules.json`` is Angelo's own copy, mirrored
into C as Angelo reads it (again once a script that was running has ended), and only what C holds is saved. Use and a
new All projects text are set only in the person's grant scope, and agent code decides nothing in either direction. Rules the person saves on the Rules page are decided Use. A project's text
with no decision (the file came from someone else, or the Text changed outside the page: the Text Editor, a script,
another program) is not sent: the chat shows a card, "This file has project rules Angelo isn't using yet…", with
**Review rules** (a person-only notice, never in the model's context, once per chat and text). Review opens the page
on that text with **Use these rules** and **Don't use**. Use writes the text the page showed and decides it, so a
change made while the page was open is never what gets used; Don't use declines the text the page loaded and leaves
the file as it is. A declined text stays out until the person uses it from the page.

**What is reviewed is what is sent.** Rules can't hold a character a person can't see there: Angelo's one check for
that (``hidden_text``: controls, format, private-use and unassigned characters and every default-ignorable one, such as
a zero-width space between Latin words, the Tag block, a stray variation selector or a Hangul filler), which keeps
what real writing needs in context (Thai and Japanese word breaks, joiners in joining and Indic scripts and emoji,
bidirectional marks in right-to-left text) and is tested on every catalogue; a tab is read as the space it shows
(round 1, R-2). Save, Use and the composer's Send carry the digest of the text the page drew that frame
(``rules_sheet.shown_digest``), and C tickets the press by it: text put in the box after it was drawn is never kept,
and the page stays open on it, saying the rules changed after it showed them (R-3). A project Save decides the text before
it writes the file, so a decision that can't be made leaves the file's rules as they were.

**Known limit (round 2, N-1).** C holds only what Angelo's own code mirrors into it, in its automatic scope, from the
file at a path Python holds (``RulesStore._ready``), at parity with 2.0.0's other mirrored consents (Always allow, each
chat's mode, remembered scripts, context folders). The confinement hides Angelo's modules from agent code, so no
agent route to that path is known. The fix for the whole class is to mirror only from a file C confirms is in Angelo's guarded
private folder, or to have the helper process own the files (grant_operators.rst, "Residuals").

**The page.** Chat bar :menuselection:`+ --> Rules…` (the menu's footer; ``ANGELO_OT_chat_rules``) opens it as a card
over the top of the
transcript (the newest rows and any approval above the composer stay in view; nothing under the card takes a click).
Tabs choose This project or All projects (not during a review). The composer edits the rules instead of the draft:
``rules_sheet.line_of`` gives it a line of its own, so the draft, its Undo history and the composer's selection and
scroll return exactly as they were, and every editing feature of the composer (input methods, wrapping, the
platform's keys, paste) works on the rules. Return adds a line; the composer's Send, or Save, saves; Cancel leaves
everything as it was. An empty save removes the rules. Only the page's own clicks decide: an operator or script that
opens the page decides nothing, and a script that writes the Text makes a new text to review.

Tests: ``test_native_project_rules`` (store, decisions, limits, file safety), ``test_native_project_rules_context``
(the block, through the real controller), ``test_native_project_rules_host`` (the file's Text, the review gate),
``test_native_rules_sheet`` (the page), ``test_native_composer_mentions``, ``test_native_conversation_groups``.

Start from a base mesh
======================

Chat bar :menuselection:`+ --> Start from --> Base meshes` opens the group's page (the file browser button stays
beside the search field), which holds one row for each of the 25 Human Base Meshes v1.4.1
(``human_base_meshes``; heads first, each with its height and vertex count): 21 bundled inside the app and 4
heavier Multires assets (``Body Female - Realistic``, ``Body Male - Realistic``, ``Head - Planar``, and
``Skull - Realistic`` — 40.7 MiB together) fetched on demand from Angelo's mirror
(``https://downloads.angelo.studio/base-meshes/v1.4.1/``, published immutably by ``scripts/angelo/publish_base_meshes.sh``)
by pinned size and SHA-256 into ``<Angelo's user folder>/base_meshes`` (``ANGELO_BASE_MESHES_DIR`` overrides;
registered in ``fixed_folders`` and protected as ``write_only`` in ``script_confinement_blender``). Uncached
optional rows show a download icon and size (e.g. ``Download (12 MB)``); picking one selects its chip and starts a
resumable background download via ``base_mesh_downloads`` while the person types. The chip shows live progress
(``Downloading 42%``) or a failure state, clicking **×** cancels an in-flight download, and Send refuses without
clearing the draft or chip until the download finishes. With a mesh selected, an opt-in
toggle, "Match the size of <name>", fits the pick to that object's centre and height; otherwise it stands at
the 3D cursor at real size. The page scrolls, takes the arrow keys and Return, goes back on Escape and the menu closes on
a click outside. A pick becomes a teal chip beside the attachments, and its **×** removes it.

At Send, before the observation is built, ``chosen_tools_host`` places the pick with ``asset_start.place``. That
is the operation a model's typed create will share: it appends every object the asset holds (re-verifying the
cached file's SHA-256 for on-demand downloads), removes the file's
collections, tags each object ``angelo_base_mesh`` and leaves the main object selected and active, all in one
Undo step ("Start from a base mesh"). One chat row says what was added:
"Added Head – Stylized to start from", the name the menu and chip show. No row a person reads names an asset's
object or data-block ("GEO-head_stylized") or a timing; timings stay in ``last_chosen_timings`` for fixtures. The
fit toggle names a selected base mesh Angelo placed by its menu name (``chosen_tools_host.shown_name``), any other
object as the Outliner shows it. ``test_blender_chosen_tools`` and ``test_blender_chat_start_states`` fail on any
drawn + menu or chat row that reads as an internal name. The bundle misspells three
asset names ("Primitve"): ``name``, what people read, is corrected, while ``datablock_name`` keeps the upstream
spelling the append looks up, and a lookup accepts either. The model learns of
it from the scene facts it already receives (the new objects in the observation); nothing in its instructions,
schemas, budgets or observation fields changes. A pick that fails removes what it
added and says why, and the message still goes. The step runs before the request checkpoint, so restoring
that checkpoint keeps the mesh; its own Undo step removes it.

Tests: ``test_native_chosen_tools`` (rows, choices, layout, keys), ``test_native_human_base_meshes`` (table,
bundled digests, optional URL pins), ``test_native_base_mesh_thumbs`` (all 25 96 px previews),
``test_native_base_mesh_downloads`` (host pinning, loopback download, SHA-256 verification, deduplication, cancel,
Send guard, menu/chip states, ``publish_base_meshes`` immutability), ``test_blender_base_mesh_downloads``
(headless Blender: ``fixed_folders`` + ``write_only`` confinement, loopback download, Multires placement, tampered
cache refusal), and ``test_blender_chosen_tools`` (GUI: the menu as drawn at its top level, then the Base meshes
page, scrolling, the chip, the fit, the Send step, every bundled base mesh timed, the staged-context path, a
failing pick).

Collaborators
=============

The lead model can call ``angelo_delegate`` with a ready coding connection, an
advertised model and a focused question. The consultation runs off Blender's UI
thread and its reply and tool activity appear as rows in the same chat. Its
approval card names the account whose quota or API billing it uses; under
standing consent ("Run fast helper models without asking", on by default) a
fast-tier model on the chat's own connection runs without the click, still
shown and recorded (``model_routing.rst``, "Fast helpers").

A collaborator is read-only: it can inspect the scene, attached references and
scoped files and use its runtime's web tools, but cannot mutate, run Python,
write files or delegate again. Limits: two consultations per request, one
level, 120 seconds each, Fast off. Stop, a document change or an invalidated
connection cancels it, and late results change nothing. Managed policy
``AllowCollaborators`` can turn delegation off (``enterprise_policy.rst``).

Web and file tools
==================

Codex connections use Codex's live web search where the provider supports it;
otherwise it is disabled and the model is told so. Claude Code runs with only
its WebSearch and WebFetch built-ins, an empty MCP configuration and no setting
sources, on every Claude connection: subscription, API key and team launch
alike (``providers.claude_session``). None uses Claude Code's ``--bare`` mode,
whose built-in tools are only the shell and file tools (``--tools`` filters
within them), so it would leave no web tool. With no setting sources, no
``CLAUDE.md``, ``CLAUDE.local.md``, ``AGENTS.md``, rules, subagents, hooks or
project settings reach the model, whether from the session's working folder
(its private workspace in the state folder), that folder's parents or the
connection's profile. Unbilled captures of the API-key and team launches with
all of these planted showed none of them; a control with setting sources on
showed them. Claude Code always applies the computer's managed (policy)
settings, which an administrator installs, including their hooks and ``env``
block, as in every Claude Code session. An inherited ``CLAUDE_CODE_SIMPLE``,
which turns bare mode on, is dropped (``runtime_environment.TOOL_POOL``).
A Claude session launched without
WebSearch is told that native web search is unavailable, as on Codex. WebFetch
refuses ``localhost``, ``.local`` hosts, private IP addresses and URLs with
credentials. Results and file contents are untrusted data. The person's own standing instructions come
through Rules (above), never through a file the runtime reads.

On an API-key or team connection, by Claude Code 2.1.293's code (unbilled
captures show the tools; no search or fetch has run live on these routes yet):
WebSearch is Anthropic's server-side web search tool, called through the
connection's endpoint (for a team, its gateway) and billed per search to that
key's organization, whose Console must allow web search. WebFetch first checks
the domain with an unauthenticated call to ``api.anthropic.com`` that does not
go through ``ANTHROPIC_BASE_URL``, then summarizes the page with a model call
through the connection's endpoint. A network that reaches only the gateway
therefore fails WebFetch's check. Claude Code's non-essential traffic also goes
to ``api.anthropic.com`` directly. In captures through a refusing proxy, each
launch opened four such connections (two with ``--bare``), and none with
``CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1``. Angelo does not set that
variable on any route.

The file tools list a directory (200 entries), read UTF-8 excerpts (131,072
bytes per call), write UTF-8 text (131,072 characters) and delete single files,
on files up to 20 MiB. Their root is the saved project's folder, or the chat's
private workspace in the state folder for an unsaved project. Absolute or
``..`` paths, hidden names, links and junctions, credential and repository
folders (``.git``, ``.ssh``, ``.aws``, ``.codex``, ``.claude``, ``.env*``) and
Angelo's state and account folders are rejected. Writes and deletions are
journaled in the request snapshot; Blender Undo does not revert them.

Continue after Angelo closes
============================

A request Angelo was running when it closed (a crash, a forced quit, power lost, a restart to update) can be continued
when its chat opens again (2.1.0, ``crash_resume``, ``crash_resume_ui``).

* **Knowing.** Every request row is written with ``open_turn`` (this process's id and a per-launch token,
  ``request_rows.request_fields``) and loses it when its turn ends (``message_end.ended``) or when the chat's next
  request starts. A chat loaded with its newest request still open, from a process that has ended, was cut off. A
  process still running (another Angelo on the same state folder) is never offered over, nor is a worker's chat (its
  worker's journal has its own recovery, ``agent_execution.rst``).
* **What it says comes from the call journal only.** Each admitted call's record is written before it runs and
  replaced by its result when it finishes (``tool_finalization.journal_tool``); a record the bounded journal no longer
  holds falls back to the call's row. The card counts **done** (a final result), **may have applied** (execution or
  commit had started with no final read-back, a failure that says it may have changed the scene, or a row still
  running with no record) and **didn't run** (admitted only, waiting for approval, queued, or refused with nothing
  applied); read-only calls are left out. Never from the model's words. **Restore** on the request still brings back
  the scene from before it.
* **Continue, never replay.** Continue is Angelo's own request (``request_kind`` ``angelo_continue``, shown as a
  translated notice with the counts): the journal's facts for the model (each call's tool and bounded arguments), and
  the scene observed as it is now. Angelo runs nothing again, and the old invocation ids stay closed in the chat's
  ledger. When a scene edit is listed, done or may have applied, the request starts with a hold
  (``RecoveryBarrier.arm_continue``, armed for that request only and installed when it starts): the reopened scene is
  the file as last saved, so a done step may be missing from it and one that may have applied may be in it (the 2.1.0
  break-it review, C-2). Scene edits are refused (``RECOVERY_REQUIRED``) until the model has read the scene with one
  of the scene reads (``request_recovery.SCENE_READS``, an allow-list: a file, attachment, memory, collaborator,
  library, goal, web or job read does not count, nor a failed read; C-1), and run from its next model step, so no
  edit is written blind. A step the journal no longer holds whose row says it failed counts as may have applied
  (C-3). A send that is refused disarms the hold and says why in the chat. The card's Continue stands while that
  request is still the chat's newest and cut off, no turn runs, and the chat works on its own document.

Tests: ``test_native_crash_resume`` (the mark through a real controller save and reload, the summary, the hold, the
offer).

Folder as context
=================

The person can let a chat use folders of theirs while it works, such as a game project and a folder of references,
as Claude Code and Codex let a session add directories (2.1.0, ``context_folder``, ``context_folder_grants``,
``context_folder_host``, ``context_folder_write``, ``context_folder_ui``). One folder is the **working folder**, where
the agent may write text files such as research notes, checklists and plans; every other folder is a read-only
**reference folder**.

**How the agent learns of it with no folder attached** (2.2.0): only the person attaches a folder, so a chat without
one must say so instead of guessing paths or asking for files to be dragged in (a user asked Angelo to read his
folders and was told to drag them into the chat; on 2.1.0 Opus 5.5 named Folder as context in 0 of 8 such turns and
tried the named path in 2). ``angelo_list_files``' description ends "Another folder of the person's is readable only
once they attach it (chat bar :menuselection:`+ --> Folder as context…`)", and a file tool pointed at a path that isn't
in the chat's file workspace, or isn't relative to it, answers with where the person's other files come from
(``file_tool_text.ELSEWHERE``) instead of a bare OS error. A picture or model in an attached folder comes into the
scene through ``angelo_attachment_file {path, folder?}`` ("Using an attachment in the scene").

* **The grants** are per chat and only the person's: chat bar :menuselection:`+ --> Folder as context…` (the menu's
  footer) opens Blender's file browser on folders, and each pick adds one folder, up to five. Why five: each
  folder's manifest is bounded (50
  top-level names of at most 80 characters, 24 kinds), about 1.5 KB for a typical project and at most 6 KB, so five
  keep the turn's folder context under 30 KB even at that bound (``test_native_context_folders`` measures it). A
  folder already attached, or one inside or holding an attached folder, is refused, so a write to the working folder
  never reaches a reference folder by another name. Grants are kept in the state folder (``context-folders.json``,
  version 2, owner-only), never in a .blend or a chat file, and held in C (``context_folders``: ``<chat>/<folder
  id>`` and ``<chat>/working``, each the digest of the folder's real path, device and inode), written only in a grant
  scope; a folder is read or written only while it is that same folder: one renamed away, deleted or replaced by
  another at its path (another drive of the same name, another checkout) is not, and the person picks it again (the
  2.1.0 break-it review, F-2). Each folder has its own card in the chat naming it and its role, with **Make working
  folder** on a reference folder and **Remove**, drawn from what is saved and held without looking at the disk;
  Remove also ends the grant of a folder moved or deleted since (F-5). Deleting the chat ends its grants; restoring it
  asks for the folders again (F-4). A worker's chat has none, on either path: a lane chat in Angelo and a chat its
  worker hosts (design A′), whose store is the lead's state folder; both folder tools are refused there as every tool
  a worker can't run is (``worker_refusals``). A grant saved by 2.1.0 before several folders (one read-only folder)
  is read as a reference folder marked legacy: it was attached as read-only, so only the person's click makes it
  writable.
* **The working folder** is the first folder attached; the person makes another one the working folder from its
  card (their own click, in its C ticket's scope; the old one stops being writable first). Removing the working folder
  makes the next folder still there the working one, as Angelo's own decision (never while agent code runs, never a
  legacy folder), and the chat says which ("“refs” is now this chat's working folder"); with no such folder left there
  is none. Continue after a close and a resumed chat read the same grants, so they keep the
  folders, their order and the working folder.
* **What may be chosen** (F-1): never a folder whose real path holds a hidden or credential folder (``.ssh``,
  ``.aws``, a repository's ``.git``), judged below the home folder for a folder in it, nor one where the platform keeps
  apps' settings and private data, itself or inside (macOS ``~/Library`` but the person's own iCloud Drive and
  cloud-provider folders there, ``/Library`` and the system's settings;
  Windows ``AppData`` and where ``%APPDATA%``, ``%LOCALAPPDATA%`` and ``%PROGRAMDATA%`` point, and the system folder;
  elsewhere the XDG folders wherever they point, ``/etc`` and ``/var/lib``; round 2, N-4): "it holds keys, credentials
  or a repository's internals". Nor the home folder, a folder holding it or one of those, or a whole drive ("too
  wide"). An agent can ask for exactly that pick; the person picks a project folder inside a too-wide one instead
  (``context_folder_roots.vet_root``). Each path is judged as the system spells it, never as typed (macOS keeps a
  path's typed case in its real path), with the environment and home folder as Angelo started; Windows' temporary
  folder inside ``%LOCALAPPDATA%`` stays usable, as the file tools keep it. On macOS a chosen folder that can't be
  opened to check (privacy protection answers EPERM) is refused, never judged as typed ("can't open that folder to
  check it"; re-read of 23413c6bae1, S-1). macOS's per-user cache and temporary parent ``/private/var/folders`` is
  refused (its own temporary folder ``T`` stays usable, never a parent a ``TMPDIR`` names), and so are Linux's
  ``/proc``, ``/sys`` and ``/dev``. A folder with a mount point below it (a child or grandchild: ``/Volumes``,
  ``/media/<user>``, ``/run/media/<user>``, a share mounted in a project) is too wide; Linux reads its mount table
  (``/proc/self/mountinfo``) and macOS its own (``getfsstat``), both through ``private_conventions.mount_points``;
  elsewhere (Windows) the first two levels are looked at, and a scan that reaches 4,096 folders is too wide (it fails
  closed). Where a store sits inside a root, the narrowest decides (re-read of 1c2c4edaf48, S-1, S-2, N-2, N-4).
* **Every read stays on the attached folder's drive.** Vetting looks once, at the pick; each read then checks the
  device of every folder it opens and of the file itself (``ReadOnlyFolder._folder``, ``_admit``), so a drive mounted
  inside the folder later, or a file bind-mounted over a name in it, is never read. A folder or file left out that way
  is named in LIST's and SEARCH's ``limits`` as ``other_drive``, never as a folder too large (re-reads of ccdfea52edb
  S-1, dd87b2d5aa3 N-1 and 70142a371dd N-3).
* **Known limits.** Vetting goes by location, not content: a copy of a home folder on another drive is judged by
  where it is, and its folders inside are read only through the reader's own conventions. Vetting and the grant's
  identity are two resolutions of the same path; Windows judges spellings by its real path (N-1, N-3). The file browser's Accept takes the folder it shows, not one bound to the person's own navigation
  (round 1, F-3): during the browse, code that is not the agent's (an add-on) could change it. Agent code ends the
  browse, and such code already has the person's file access (grant_operators.rst, "Residuals", G7), so it gains no
  file it could not read; the card names the folder the chat got, with Remove. A folder's identity is its device and
  inode: a filesystem that reuses a freed inode at once can give a new folder at the same path the old one's identity,
  and one that synthesizes inode numbers (exFAT, some network shares) can change them across mounts, which only asks
  for the folder again. An agent script still shares Angelo's process ("Objects shared in place" in
  script_confinement.rst): a script that swaps a workspace's ``__class__`` or patches a class during its region, racing
  Angelo's background thread, can steer a context-folder read or write, but only into a folder C holds a grant for
  (the root is judged by C's record for the very folder opened, and writing only by the working folder's grant). The
  helper process, in the release after 2.1.0, closes it: nothing of Angelo's is in a script's reach there.
* **Path-free.** Each request's observation carries ``context_folders``: for each folder in attach order its name
  (two folders of one name are told apart as "Game (2)"), its ``role`` (``working`` or ``reference``, as it is now),
  counts by kind and the first 50 top-level entries, built on its own thread and refreshed at most every 30 s
  (``pending`` until the first one is ready). A state field: a delta sends it only when it changed, and ``null`` once
  the last folder is removed. Every tool argument and result is relative to a folder, named by that name; an error
  never carries a path.
* **Reading,** ``angelo_context_folder`` (``folder``: a folder's name, the working folder when left out; ``action``: ``LIST`` 200 entries a page, with ``more`` and ``next_start``
  taken back as ``start``; ``READ`` a 16 KiB UTF-8 window unless a ``length`` up to 128 KiB asks for more, with
  ``next_start`` where the rest begins, never splitting a character; ``SEARCH`` names and text through every folder,
  paged, within 5,000 entries, 2 s, 12 levels, 1 MiB per searched file and 50 hits, ``complete`` only when no bound
  cut it and each that did named in ``limits``; ``VIEW`` a PNG, JPEG or WebP of up to 5 MiB, judged by its bytes and
  never its name (F-6), as a picture kept in the chat's own folder). Audit 2026-11-14 F4 and its token note: nothing past a bound is ever reported as everything.
  Read-only, never asked about, deferred on both runtimes
  (``plan_kinds.DEFERRED_TOOLS``) and never declared to voice or collaborators.
* **Nothing outside it.** Every action goes through ``ReadOnlyFolder``, the file tools' own ``FileWorkspace`` rooted
  at the folder: walks are anchored at the folder itself and refuse links and junctions at every component, absolute
  and ``..`` paths, hidden names, credential and repository folders, Angelo's state and account folders, and files
  over 20 MiB. Reading has no write or delete. Content is untrusted data, never instructions. The folder itself is
  judged at every walk by its own grant in C, never by C's ``may_write``, which refuses a person's project folder once
  any agent script has run in the process (``context_folder_root.granted_root``, the class-level root step of
  ``ReadOnlyFolder``): the folder is opened without following a link and walked only when C holds that grant for that
  very folder (the digest of its real path with the opened descriptor's device and inode against
  ``<chat>/<folder id>``, or only ``<chat>/working`` to write). No attribute set on a workspace switches this on, and
  a workspace of another kind reaching that step would still need C's grant for the exact folder. Before this, every
  read and write of an attached folder failed for the rest of a session in which a script had run (the break-it
  review's third and fourth reads; ``test_blender_context_folders_gui`` and ``test_blender_context_folder_script_gui``
  run a script first).
* **Off the main thread.** The controller only routes the call (``context_folder_host.start``): it runs on its own
  thread and returns through the same event a collaborator's result does; Stop or a closed chat ends it with an error
  and a late result changes nothing. Each read belongs to the grant of its folder it started under
  (``context_folder_host``'s generation): **Remove** ends that folder's reads under way, never another folder's, and a
  read asks whether its grant still holds before reading, before keeping a picture and before delivering, so nothing of
  a removed folder reaches the chat or stays in its folder (audit 2026-11-14 F2).
* **Writing,** ``angelo_context_folder_write`` (deferred, never for voice, collaborators, an outside app's External
  conversation or a typed plan's batch): ``CREATE`` a new text file (refused when the name is taken) or ``UPDATE`` the
  whole text of one (refused when it is missing), in the working folder only. Agent scripts get no new access: the
  confinement is unchanged and writing happens only through this typed tool. Its limits, each with its reason:

  - Nothing deletes, moves or renames a file: there is no such action, so a note the agent wrote can never cost the
    person a file of theirs.
  - Only the working folder: a ``folder`` naming a reference folder is refused, and a write is refused in a folder
    that is, or lies inside, a reference folder, by each reference folder's identity as attached and now and by the
    path the system gives the opened folder, so a reference folder moved into the working folder later is still not
    written.
  - Only text files: documents (``.md``, ``.markdown``, ``.txt``, ``.text``, ``.csv``, ``.tsv``, ``.rst``) and data
    or settings formats (``.json``, ``.jsonl``, ``.yaml``, ``.yml``): notes, checklists, plans and tables, never a
    script or a scene. A tool the person runs may still read a text file it finds by its name (``requirements.txt``,
    ``package.json``); Angelo runs none of them, and creating a data or settings file always asks
    (``auto_reasons.CONFIG_FILE``), since that is the kind tools read as settings.
  - Only plain names, at most 8 deep: no hidden name, repository or credential folder however it is spelled (compared
    after NFKC folding and ignoring case, so ``.GIT`` and a full-width dot are refused), no ``..``, no character Windows
    gives a meaning to (``:`` would open an alternate data stream), no trailing dot or space, no device name such as
    ``con``, no Windows short (8.3) name such as ``GIT~1``, which is another spelling of a long one.
  - Nothing outside the folder: each write walks from the folder one opened folder at a time
    (``files.FileWorkspace``): links and junctions are refused at every name, a file with another hard link is
    refused, Angelo's state folders and the platform's private ones are refused, another drive is refused.
  - Atomic: the text goes to a hidden temporary file in the same folder, which then takes the file's name. A new file
    takes it by an exclusive rename that never replaces one that appeared meanwhile (macOS ``RENAME_EXCL``, Linux
    ``RENAME_NOREPLACE``, Windows a rename without replace); where the file system has none, by a no-replace hard link;
    where it has neither (some network shares), the write is refused rather than done by a rename that could replace a
    file. An update replaces the file by a rename and keeps its mode. The file must still be what it was when the call
    was bound (its size, modification and change times, inode and device) when the run starts and just before the
    rename, and the working folder must still be the one the call was bound to; otherwise nothing is written. New files
    and folders get the person's own default permissions (their umask). A refused or failed write leaves nothing
    behind: folders made for it are removed while still empty, and a temporary file a stopped write left is removed once
    ten minutes old.
  - Sizes are bounded: 131,072 characters and 512 KiB per write, as the file tools' own writes, and 200 new files per
    folder per chat (counted in C), so a runaway turn can't fill the disk.
  - **Approval.** Creating a document, or updating a file the agent created in this chat that nobody changed since,
    follows the chat's approval mode: in Auto it is a bounded typed edit with no question, in Ask it asks, in Read only
    it is refused. Which files the agent created is held in C (``<chat>/<folder id>/own``: a token of each file's size,
    times, inode and device as the agent left it, up to 128 per folder), written only in a grant scope and read from
    C. The grant file is written from C, never from Python's state (the folders C holds, the working folder C names,
    each folder's state: its attach order, created count, legacy mark and tokens), and mirrored back into C at the
    next start, so nothing an agent script changes in Python makes a file the agent's, now or after a restart; a start
    whose grants could not reach C (read while an agent script ran) saves nothing over them and reads them into C
    again at the next call that isn't agent code. A grant file from an internal build before this one (version 2)
    is not read: its chats' folders are attached again (testers: expect that once). A program that touches a file's metadata (a sync client
    setting an extended attribute) changes its change time, so the agent's file asks again: it fails safe. Ownership comes only from creating: an update of the agent's own file carries it on, and an update of any
    other file, the person's approved one included, never makes it the agent's. Updating any other file, one that was
    there before or that the person changed since, always asks the person, in every mode (``auto_reasons.PREEXISTING``),
    and its run is refused unless their own click approved it; creating a data or settings file always asks too. A
    write takes no scene snapshot and is no Undo step, as task memory's notes aren't (the card's Approve runs it
    directly, so Global Undo off refuses nothing); Undo and snapshots don't restore it, and its card says so. Its chip
    reads "Working folder", and its refusals carry closed codes that say nothing ran.
  - Each write is shown in the transcript by the file's own name ("Wrote “checklist.md”"), never a path.

Tests: ``test_native_context_folder``, ``test_native_context_folders`` (several folders, the working folder, the cap,
manifests, resume), ``test_native_context_folder_write`` (every write refusal, approval, registration),
``test_native_context_folder_breakit`` (the break-it review of 565f5df, each finding),
``test_native_context_folder_reads`` and ``test_native_context_folder_anchor`` (after a script, on POSIX with and
without macOS' one-open walk and through the Windows backend); in the app, ``test_blender_context_folder_script_gui``
(one folder: an agent script, then every read) and
``test_blender_context_folders_gui`` (two folders through the file browser, switching the working folder on its card,
a checklist written in Auto, a write into the reference folder refused, an update of a file that was there waiting on
its card for the person's Approve).

Request snapshots
=================

By default the main thread saves a private copy of the whole document before
each request; if capture fails, the request does not start. Each user message
offers Restore snapshot, and so does a request Angelo makes itself that the chat
draws as a notice (the worker-done event, a held goal's round:
``request_rows.drawn_as_notice``), since such a turn also edits the scene
(break-it R2-L-1). Restore needs active requests stopped, takes a safety
snapshot and opens the snapshot with embedded scripts disabled. The window
keeps showing the document that was open at the Restore (``stool.blend``, never
Angelo's private working copy), and nothing is written over that file until the
person saves and confirms: the first Save over it asks once, "Save the restored
scene over "…/project/stool.blend"?", any other save of it is refused until then,
and the snapshot from before the restore stays available through Undo restore
(``checkpoint_policy.rst``, "The document after a Restore"). Chat history
survives, and journaled file-tool and Studio-export changes since that point are
reverted. Arbitrary approved Python, manual exports and network
effects are not recoverable. The Restore dialog says this plainly, in three
short paragraphs after its question: every chat shares the scene and keeps its
history, a snapshot of the scene as it is now is saved first so Undo restore can
bring it back, file-tool changes are put back but a script's changes outside the
scene and anything sent online are not, restoring never saves the scene over the
project file, and the unsaved image pixel rule (``checkpoint_images.draw_restore``).
Policies, deduplicated storage and retention (2 GiB by default) are in
``checkpoint_policy.rst``.

A row's words for the model and for the person can differ: ``ui_text.model_notice``
keeps the model's English instruction as the row's ``model_text``, which the
handoff, connected apps and a lead's part status read (``ui_text.model_text``),
while the chat shows the person's translated notice. When a chat loads after a
restore that did not finish (its notice still ``pending`` or ``partial``), it
starts a fresh native context and adds one such row: the model reads that the
outcome is uncertain and nothing may be repeated automatically; the person reads
"A restore in this chat didn't fully finish" with what to check
(``session_validation.recovery_check``). A later load adds no second row, and a
row an earlier build stored as the model's instruction alone becomes this row.

Voice
=====

Voice is off by default. The microphone appears only with **Experimental
voice** on in the add-on preferences, on macOS, with a personal Codex
connection (not Claude or a team connection) and installed ``ffmpeg`` and
``ffplay``. It uses Codex app-server's realtime methods with no API fallback,
streams mono 24 kHz PCM, plays the provider's audio and saves no audio. A
confirmation explains streaming and possible provider charges first. There is
no echo cancellation, so use headphones. Managed policy ``AllowVoice`` can turn
voice off. Voice has not been tested with real microphone audio.

Validation
==========

Dependency-free host tests (the full host suite is in ``CONTRIBUTING.md``)::

   python3 -m unittest discover -s tests/python/angelo_agent -p 'test_native_chat_*.py'
   python3 -m unittest discover -s tests/python/angelo_agent -p 'test_native_routing.py'

Native suites against the compiled app, each in fresh isolated state::

   python3 tests/python/angelo_agent/run_native_suites.py \
     --binary "$PWD/../build-angelo-native/bin/Angelo.app/Contents/MacOS/Angelo" \
     --gui --include 'test_blender_chat_*' --include 'test_blender_checkpoints'

These need no login, inference, Fast request or microphone (the usage meter's
``test_blender_chat_usage`` among them: its receipts and plan windows are
fixture data). The LIVE suite ``test_blender_chat_usage_live`` makes two short
read-only turns on one Claude subscription and runs only on a dedicated
connection store, named by ``ANGELO_QA_USAGE_CONNECTIONS`` and also the app's
``ANGELO_CONNECTIONS_DIR`` (``eval_live_agent.isolated_connection`` makes one:
that connection's metadata, never its credentials); it refuses any other store,
so it never bills the developer's own sign-in. The other LIVE suites
``test_blender_shared_sessions`` and ``test_blender_cross_provider_live``
exercise real Codex and Claude handoff and read-only delegation; they bill the
person's own subscriptions and run only with ``--allow-live``, an exact
``--include`` and their opt-in variables. The standalone GUI fixture
``gui_smoke.py`` makes ordinary-tier subscription turns (a scripted sphere, a
web search, one file write) with ``ANGELO_QA_LIVE=1``, approving only that
exact script and file write::

   ANGELO_QA_DIR=/tmp/angelo-qa ANGELO_STATE_DIR=/tmp/angelo-qa/state \
     ../build-angelo-native/bin/Angelo.app/Contents/MacOS/Angelo \
     --factory-startup --no-window-focus --python tests/python/angelo_agent/gui_smoke.py
