.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Shared UI components (ui_kit)
*****************************

Angelo draws its own surfaces (cards, the chat, Preferences pages) in one visual language: card_kit's
navy-charcoal and brand teal, amber for "needs you" and paid work, coral for errors and destructive actions.
Every colour, size and radius comes from ``ui_tokens.py``. The shared controls are drawn once, in the
``ui_kit*`` modules, so every surface gets the same states, scaling and right-to-left behaviour.

Components
==========

========================  ===================================================================================
Module                    Components
========================  ===================================================================================
``ui_kit.py``             State model (``State``, ``state_for``), focus ring, outline, check mark, text that
                          keeps blending on, the plan dispatcher and ``register_hits`` for the chat canvas.
``ui_kit_status.py``      Status chip (running, done, failed, needs you, preview, paid), inline notice (info,
                          warn, error, success; actions; a collapsed "Details" for technical text), code block.
``ui_kit_controls.py``    Toggle switch (and settings row), segmented control (optional colour swatches): one
                          selection mark, the chosen segment filled flush in the track whose border is the
                          only one; every swatch the same rounded square with the same shadow rim, so a
                          dark and a light sample differ only in colour (the setup card's Look and the
                          Providers sheet use it through ``b.segmented``).
``ui_kit_field.py``       Text field, plain and secret: placeholder, caret, error line, mask, reveal, paste.
``ui_kit_select.py``      Dropdown: the closed control and an anchored, keyboard-navigable popover list.
``ui_kit_rows.py``        List row, letter tile, provider tile, the auto-hiding draggable scrollbar.
``ui_kit_builder.py``     ``card_kit.Builder`` methods for all of the above (a mixin).
``card_draw.py``          Button styles, including ``destructive`` (coral); a hovered icon control's tooltip.
``canvas_controls.py``    The edge-clamped tooltip (``tip_rect``): flush with its control near an edge, inside
                          the region, below the control when there is no room above.
``card_kit_header.py``    A card's round x and collapse chevron, its title bar as a drag handle, a row's
                          trailing x; each names itself in a tooltip ("Close", "Collapse", "Remove Seat").
``card_kit_rows.py``      A card's checkbox (in a column of the card, as a grid of two) and disclosure row.
``card_kit_rhythm.py``    The cursor and the spacing floors between what a card emits; ``b.label``,
                          ``b.caption``, ``b.pills`` (see "Vertical rhythm").
``card_kit_fit.py``       ``fit``: a card at the interface scale (Resolution Scale), never smaller for height;
                          too tall, it scrolls below its heading (``auto_scroll``) or folds (``card_fold``).
                          A card's last ``buttons`` row (Apply, Done, Place) stays under the scroll window as a
                          footer, in view and on the Tab order; only a view too short for the heading, the
                          footer and a row scrolls the whole card, its actions at the end.
``card_kit_section.py``   A card's one scroll section (``scroll_begin``, ``limit``, its clip and scroll bar);
                          ``natural_height``: a card is placed by its height unlimited, never by its window.
``card_kit_focus.py``     Keyboard focus by place: ``tab_step``, ``settle`` across layouts, each copy of a control its
                          own stop and ring.
``card_keep_clear.py``    Where a card that acts on objects stands (see "Cards that act on objects").
``card_fold.py``          A card that acts on objects and cannot open clear of them opens folded; open over
                          them, it peeks (see "Cards that act on objects").
``window_tips.py``        The window's own tooltip for a canvas control (``Window.tooltip_request``): a
                          window-level region for a hovered control whose canvas cannot hold its bubble.
                          The asset shelf asks directly. The tooltip's own font and device-pixel width
                          determine the line breaks before visual rows go to Blender.
========================  ===================================================================================

Each module starts with its API reference. Every component is a stateless draw function taking a view (the
chat canvas module or ``card_host``'s view), a rectangle in region pixels, the UI scale and the pointer and
focus state. Hit testing stays with the host.

Using them
==========

* **In a card** (``card_host`` cards, Preferences pages built with ``card_kit.Builder``): call the Builder
  methods (``b.notice(...)``, ``b.toggle(...)``, ``b.text_field(...)``, ...). They lay the component out,
  register its hits and Tab stops, and the plan draws it with the frame's hover, pressed and focus state. An
  open dropdown is an overlay: drawn last and hit first, sized and placed inside the band of the view a person can
  click: of the free gaps the view leaves in the list's drawn column (mirrored about the card's centre right to left)
  once what Blender draws over it is taken out (the asset shelf and its header, headers at the top or docked at the
  bottom, Adjust Last Operation, the shelf's pills: ``card_kit_fit.list_band`` from the host's ``UiState.bottom_inset``,
  ``top_inset`` and ``covers``), the one by its opener that holds a row, with both of the panel's edges inside it;
  when no unobscured gap holds a row in a live overlay, the picker stays dismiss-only (``Plan.hidden_selects``) so
  Return cannot commit a covered row. Taller than the band, the list scrolls (the wheel over it turns the list; at
  either end, or when it fits, the panel still takes the wheel, never the card beneath), and its whole panel is a
  cover (``Plan.covers``): the card's hits beneath it lose that rectangle (``canvas_focus.occlude``) and the wheel
  over it scrolls only the list itself (``card_kit_fit.scroll_box_at``), so a press on its padding never reaches the
  control under it. Every split-rect consumer handles the strips ``occlude`` leaves of a partly covered control
  (stamped with one original hit ``origin`` so distinct controls sharing ``(action, value)`` are never merged): focus
  rings (``canvas_focus.focused_hit``, ``canvas_controls.draw``, ``Plan.focus_rect``) union only one control's
  fragments instead of drawing around the first alone, ``approval_arming.Arming`` stores and hit-tests every fragment
  per key, ``card_tips.due`` matches fragments against pre-occlusion icon bounds, and ``consent_cap.capped`` counts
  controls by ``origin`` rather than letting split fragments crowd later controls past ``MAX_REGIONS``. Every Angelo
  surface that paints over its own controls (a notice, a popover) registers its rectangle the same way. A popover
  reaching past its card is the card's for the pointer (``card_kit.over``); C's native cover stays the card's own rect
  (one cover per surface — C would need several covers per surface), so a press on the part past it is routed to the
  card in Python and a ticket C mints for a control beneath it there is never dispatched (stated limit). While a
  dropdown picker is live (``UiState.live_selects`` keyed by picker identity — painted ``Plan.open_selects``,
  scroll/bounds-hidden ``Plan.hidden_selects``, or opened before its first draw), ``card_list_input.popover_route``
  (routing ``ui_kit_select.popover_key`` / ``card_kit.popover_key`` in both ``card_host`` — over the view and its
  overlapping sidebar and headers — and ``providers_page_host``'s sheets) takes key presses first: a held press on a
  select trigger guards list keys until release, any key press ends a text field's editing (including fields declared
  via ``editor_fields``), Up/Down, PageUp/PageDown, Home/End move one live highlight (kept in step with real pointer
  motion via ``card_list_input.moved`` and ``UiState.list_highlights`` / ``UiState.list_keys``), Return/Space commit
  through grant arming once the row is drawn and unobscured, Escape/Tab and dismissal actions close the open picker
  first (swallowing repeats and key-up of the closing or revealing key and consuming typing, Backspace/Delete, paste
  and non-navigation keys including ``Right`` without scanning options, so a painted picker consumes ``Right`` and
  keeps underlying grids such as Decals' picture tiles put while ``Return`` acts on the selected picture's mask), and a
  non-modifier key continuing to the card ends any held pointer press while
  ``card_list_input.card_key`` marks drawn lists stale when the card takes the key itself.
  Selection is gated on the topmost live picker when painted; a hidden or pre-draw picker only dismisses via the same
  shared gesture handler. Every picker — standard ``b.select`` / ``b.choice`` or custom overlay (such as Setup's
  language grid) — routes through ``b.register_picker`` (and ``b.select_popover`` for scrollable lists), registering
  its live ``open`` predicate, optional cached ``available`` predicate (kept O(1) on the navigation hot path, refreshed
  on layout, source change or activation), and idempotent ``close_action`` under an order-independent key derived from
  trigger identity (``card_kit_fit.list_key(option_action, open_value, open_action)``): ``b.select`` disables empty
  option lists at the kit level (``enabled = bool(enabled) and bool(options)`` — no hit, no Tab stop, never opens a
  0-option hidden popover); opening a picker registers its close callback immediately (before its first draw); after
  any card action, any picker whose ``available`` predicate became False — or any previously open picker when a
  different picker opener activates — is closed immediately through its registered close callback, dismissal ownership
  is kept only for pickers that remain open and released at once otherwise (while
  painted ``Plan.covers`` stay blocking controls beneath independently until redraw), option hits are retired by picker
  identity (``hit.select_key``) rather than only the last list, pending mouse presses are bound to picker identity
  (``UiState.pressed_select``) so releasing after closing or removing one picker cannot activate a matching
  ``(action, value)`` row in another, and ``card_host`` marks ``plan_key`` dirty only when picker input or live picker
  state was actually invalidated. Draw/layout never invokes ``card.act()`` (``sync_plan_selects`` only syncs
  ``UiState.live_selects`` from the freshly laid-out ``Plan``), leaving seven known release limits:
  (1) external source removal while a picker is open (for example Modifier Properties or Light
  Properties edits outside card actions; turning off UV Checker from the viewport header or card clears its UV Map
  picker state on the action side) drops live dismissal ownership on redraw without clearing the card's own
  open-picker flag until the next card action; setting ``space.uv_checker.show = False`` through RNA directly (not
  the header, top bar, View menu or card) is such an external change: the disabled redraw drops the UV Map list but
  keeps ``select_open``, so enabling the checker again from the viewport header reopens UV Map, because the header
  runs its cleanup only when turning the checker off; (2) a requeued non-modal card preserves its open-picker flag when
  yielding to another card; (3) widening a ``Builder.choice`` card from a narrow dropdown back to wide segmented
  controls releases live dismissal ownership so clicking any segment works on the first click, while ``open_choice``
  remains set until a card action runs so clicking Done directly after widening takes one extra click; (4) a queued
  ``Return`` delivered before repaint on a plan marked stale by a press (such as on an open picker's padding) can still
  commit a row through ``popover_key``; (5) in a picker with a ``None``-valued first row while another option is
  selected, ``Home`` followed by ``Return`` treats the ``None`` highlight as absent in ``_find_index`` and commits the
  previously selected row; (6) a second ``Tab`` before repaint after dismissing a picker can step through the dismissed
  picker's old ``Plan.focus_order``; and (7) window deactivation can strand a pressed picker row if Blender delivers no
  matching release event. Rows must be in
  both the painted range and live scroll range (and unobscured by painted covers above
  them, ``above_covers``) on a fresh activation press before committing, and drawing and hit testing share the same
  scrollbar-trimmed row geometry. Hosts pass the winning hit from
  ``card_kit.hit_test(..., raw=True)`` straight into ``card_tips.hover_key(plan, ui, target, hit=hit)`` without
  re-searching ``Plan.hits`` (``card_host``, ``providers_page_host``); ``card_tips`` tracks hover changes by actual hit
  identity (``origin`` or rect) and ``card_tips.due`` uses the hovered hit's ``origin`` so moving directly between duplicate-key controls requests a redraw and moves the tooltip cleanly.
  A card that edits text keeps a ``FieldState`` and implements ``key_event(event, host)``; hosts hand it each key press
  after open-dropdown routing and before Tab, Return and Escape handling.
  Tooltip limit: hover timing is keyed by a split hit's ``origin``, so a redraw that rebuilds a partly covered
  control while the pointer stays on the same visible fragment can restart the tooltip delay at the next nudge.
* **Above the shelves**: ``card_host`` measures what covers the 3D view's bottom (Texture Paint's brush shelf,
  Director's shelf bar) into ``UiState.bottom_inset``. ``Builder.place`` lifts any card whose bottom would fall under
  it, never past the region's top, and ``card_kit.fit`` scales a card to the room above it, so no card kind keeps a
  control under a shelf. A card that adds ops after placing reads ``plan.card`` for where it ended up
  (``tests/python/angelo_agent/test_native_card_shelf.py``).
* **Clear of what is drawn over the view** (``card_room``): ``card_host_input.measure`` also reads every region
  Blender draws over the view (``view_overlap``, from each region's own ``Region.is_overlapping``: Angelo's RNA for
  Blender's ``ED_region_is_overlap``, the theme's header alpha and the Region Overlap preference included; the
  toolbar, the sidebar, the transparent header, the tool header, the footer, the asset shelf, Adjust Last Operation)
  and the shelf's Media Studio and Generation Flows pills
  (``asset_shelf_add.places``). A side strip (by region type: the toolbar, the sidebar, the tool settings,
  ``card_room.STRIPS``; never by size, so a tall asset shelf is a cover) narrows the free span (``UiState.room``):
  ``Builder`` is never wider
  than it (nor narrower than 240 px) and ``Builder.place`` moves a card inside it, centred when it is wider than the
  span with its margins: Blender draws the toolbar and sidebar over the view, so a card under one is cut off and its
  controls covered. A card is never drawn smaller than the interface scale (FR-12): ``card_room.width`` narrows it to
  the span, never below the narrowest card. Where the 3D view's span is narrower than the narrowest card at the
  interface scale (interface scale 2 in a 1024 x 700 window: the toolbar and the sidebar leave about 11 px),
  ``card_host`` shows the card over the area with the widest free span among the window's 3D views and the chat
  (``card_host_area.hosts``; never an editor whose own buttons would lie under it), above the chat's composer
  (``card_host_input.measure``), so no control of a card is ever under a strip; nothing hides the person's sidebar.
  One rule says what a card takes (``card_host_input.takes``, asked by card_host and by every surface beside it:
  ``takes_input``/``takes_keys``): a modal card everything over its area; a corner card over a 3D view the presses
  and wheel turns on itself; a corner card over any other host (the chat, the area a card places itself over)
  everything while the pointer rests on it, moves and keys too, and nothing anywhere else, so the chat's composer,
  scroll and keys stay the chat's and nothing under a card highlights or takes a key unseen. A shown card whose area
  loses its room later (the sidebar widened, the interface scale changed) moves there as the same card, never closed
  (``card_host_area.move``), and a card handed to the chat goes back over the 3D view once that view has room again;
  so does a card that chose its own area (the chat hint under the Chat button) when that
  area cannot hold it whole at the interface scale (``card_host_area.holds``: a 168 px Outliner under the button
  left the hint's Got it below its region), to the largest 3D view, never back to an area found too short. With no
  area in the window wide enough (a tiny window, interface scale 3), the widest span
  hosts it at the narrowest width, and the status bar says once that T and N hide the strips over it; the kit folds
  it (its title and open) or scrolls it, never smaller. A press is a
  region's only where Blender routes it there (``view_overlap.owns`` asks ``Area.region_at``, Angelo's RNA for
  ``ED_area_find_region_xy_visual``, as C's guard does): an overlapping region owns only what it draws, so a
  transparent header's empty middle is the view's and a modal card's scrim keeps it. The card's input passes a
  region's press, keys too (all but those a field the person is typing in uses, ``card_host_input.keeps_key``, and an
  open list's keys, ``card_list_input``), so the
  sidebar, the header's menus and N answer while a card is shown. Any other rectangle drawn over the
  view (``UiState.covers``) moves a card only when the card overlaps it: to the nearest height free of every cover
  in its column, between the shelf and the view's top, so stacked ones (the pills, Adjust Last Operation above
  them) are all cleared at once. Where no height holds it whole, its title stands below the covers reaching down
  from the view's top and its floor (``Plan.inset``) is the top of the highest cover under it: the kit scrolls it in
  that band, never over a cover, and a band too short for its title and a row (``card_room.band``, ``MIN_BAND``)
  hands it to another area. A card reads its width back from
  its Builder (``width = b.width``), a button row wraps
  both its groups, and a label too long for the narrowest card wraps inside its button, whole (text is wrapped,
  never cut), so a narrowed card keeps every control inside it.
* **Same place in every reading direction**: in a right-to-left language a card is mirrored about its own rectangle
  (``card_room.axis``), never across the view, because Blender's toolbar, Adjust Last Operation and the shelf's pills
  stay on the left in every language. Its rectangle is where it is laid out; ``card_host`` maps the pointer about
  the same axis (``canvas_rtl.layout_x``) and registers C's consent regions where the card is drawn
  (``card_host_input.drawn_hits``); ``takes_input`` takes on-screen pixels. A mark outside the card (the chat hint's
  arrow, the photo drop's marker) is an op ``("screen", op)``, drawn unmirrored; the scrim is unmirrored too. A
  clipped box of left-to-right text (an English crash report) is drawn unmirrored only when it is plain drawing with
  no hit in it (``card_draw.unmirrors``): a box with a control stays mirrored with its hits, or its controls would be
  drawn where nothing answers. While a card is drawn, its rectangle is a C cover over every other surface's controls
  beneath it (``GUARD.cover``, as the Flows popup), and when it closes its consent regions and cover go
  (``card_host_input.released``). GUI suites click a card with ``qa_hit.CARD``. Proof: ``test_native_card_rtl_corner``
  (every card class x view sizes x scale 1 and 2 x overlays x both directions, each drawn through ``card_draw`` so
  every hit's control is drawn where C registers it) and ``test_blender_card_rtl_corner_gui`` (an aimed click grants
  only inside C's ticket scope; in Arabic the card is drawn about its own axis, in the same place as in English, and a
  press where it stood before reaches nothing).
* **On the chat canvas**: draw with the component's function and ``ui_kit.state_for(state, action, value)``,
  and add its hits with ``ui_kit.register_hits(state, hits)``: ``canvas_controls`` still tracks hover, press
  and Tab focus for them but leaves their look to the component.
* Strings reach the kit already translated (``ui_text.iface_``); the kit translates its own few labels
  (chip names, Copy, Copied, Details, Paste) at display time.

Vertical rhythm (``card_kit_rhythm``)
=====================================

Grouping on a card is said by distance (4.1.0: the Animator Pack's Jiggle tab stacked labels 3 px under the row above
them). Every ``Builder`` emitter has a kind, and before it is laid out the space since the previous emitter's bottom is
topped **up** to ``floor(previous, next)``, from ``ui_tokens.GAP_*`` (pixels at scale 1, times the interface scale on
every OS). A larger authored ``b.gap`` keeps its size; nothing ever moves up; hits are laid out from the settled
cursor, so they stay on what is drawn.

================  ====  ===============================================================================
Token             px    Between
================  ====  ===============================================================================
``GAP_LABEL``     4     A label and the control it names; a caption under the control it explains.
``GAP_ROW``       8     Controls of one group; text and a control; a notice and its fix; two bars of one
                        choice.
``GAP_GROUP``     12    A control, row, notice or passage and the next group's label; anything and a tab
                        bar or chip strip; a card's header and its first content.
``GAP_STRIP``     12    A tab bar (segmented) or status-chip strip and what follows it.
``GAP_HEADER``    6     An open section header (disclosure) or sub-section title and its first content.
``GAP_SECTION``   16    Content and the next section header or sub-section title; anything and a row
                        holding the primary action (or a split ``left=`` footer).
``GAP_RULE``      10    Content and a divider (8 after it; 6 beside a folded header).
================  ====  ===============================================================================

Kinds: a small (12.5 px or less) muted paragraph of one line is a **label**, of several lines **text**; indented under
a control (``x`` past the padding by 8 px) a **caption**; one line of TEXT-colour type at 12-17 px at the margin a
**title**; a small muted line that ends in a full stop (any script's) is a sentence, so **text**, as is an indented
line right under text (a panel row's note); ``segmented`` a strip, ``chips`` a chip strip; toggles and sliders rows
(their own air), ``list_row`` a list (rows tile); a folded disclosure owns nothing below it (12, or 16 before the
primary action). Setting ``b.header_bottom`` marks the title block's end. A card that scrolls keeps up to ``GAP_ROW``
clear above its pinned footer.

Inside components: a ``slider``'s label line clears its steppers (``ui_kit_studio.SLIDER_H``, ``BAR_TOP``, ``BAR_H``,
which both its drawing and its hits read); a ``segmented`` bar's segments are equal until one would cut its label, then
each takes its label's width and an equal share of the rest (``ui_kit_controls.segment_rects``, for both as well).

Write cards with it, not around it:

* ``b.label(text)`` / ``b.caption(text)`` / ``b.pills(action, choices, selected)`` (a set for several), or
  ``b.paragraph(..., role="label" | "caption" | "text" | "title")`` when the guess is wrong. Never hand-roll
  ``paragraph(text, 11.5, MUTED, leading=1.15)`` + ``gap(2)``.
* Leave the small gaps out: ``b.gap`` is for space beyond the floor. ``b.gap(px, exact=True)`` (or a negative gap)
  turns the floor off for the next emitter, for an intended dense or overlapping row.
* Side by side columns: read ``top = b.y``, lay the first column, set ``b.y = top`` (it lands on the row's settled
  top) and lay the next; then ``b.y = max(...)``: the next group clears the taller column.

Proof: ``test_native_card_kit_rhythm``.

Actions that bill or commit (``disclosure_gate``)
=================================================

An action that spends the person's money or credits, accepts a licence or commits their account is offered (drawn
enabled, with a hit and a Tab stop) only in a pass that drew its whole disclosure where the person can see it: every
line wrapped whole, never clipped, elided or overlapped, and inside the visible part of its surface (not scrolled away
under a pinned button, not outside the chat's transcript band). Where that cannot be, the action is withheld and the
surface says what makes room. The surface names its action in a ``disclosure_gate.Gate`` and records each part it
drew; ``disclosure_gate.COMMITS`` lists every such action and the function that gates it, and
``test_native_disclosure_gate`` checks every listed site routes through the gate and scans for drawing functions
that show commitment wording beside a clickable action without it. 2.2.0 audit of F5final16: Fab's acceptance note,
and the sites below, clipped or hid their price, account or provider while the action stayed enabled.

==================================  ====================================================================================
Surface                             How it holds
==================================  ====================================================================================
Studio Generate, Generate video,    Blender dialogs (``dialog_disclosure.Dialog``): every sentence wrapped into
Enhance, Check and Fit parts,       label rows measured with the interface's own font, size and scale within the
Run Generation Flow, Fast mode      dialog's width, and the dialog's width and height checked against its window
(``angelo.toggle_fast``)            (its areas' pixel extent); one that can't hold it shows only a request to
                                    enlarge the window. The confirm button can't be withheld, so the operator
                                    refuses (``dialog_disclosure.WITHHELD``) a confirm whose own last draw wasn't
                                    offered, and Enhance, Check and Fit refuse when the account or model changed
                                    after the dialog showed it. A draw that offers every sentence marks its build
                                    disclosing (``UILayout.angelo_dialog_disclosure``): its confirm, button and
                                    Return, runs only once that build has been painted, so a Return queued before
                                    the first frame runs nothing and leaves the dialog open. Its size is Blender's:
                                    C measures the laid-out dialog before the window clips it and builds it again at
                                    once, before any paint, when the draw read another size, so the draw decides on
                                    its own size (the old estimate, kept only where C offers none, erred about 9%
                                    high). Blender places a dialog that fits wholly inside its window but
                                    doesn't rebuild it when the window shrinks, so the confirm (Return and Numpad
                                    Enter included) also refuses when the size the draw needed no longer fits
                                    (``dialog_disclosure.still_fits``).
Markup's Remove background / Erase  ``markup_layout.card_text`` wraps the card's title and lines whole; a card that
                                    can't fit its view shows "Make this view larger…" and Run takes no press.
Enable Fast                         The popover takes the height its measured warning needs
                                    (``chat_popovers.fast_confirm_height``); in a shorter chat the warning gives way to
                                    a hint and Enable Fast is drawn off.
Flow run card in the chat           Each step's account and cost and the totals wrap; Run only while the whole card is
                                    inside the transcript's band, else a disabled Run says to scroll or enlarge.
AI Render, Photo Drop's Make a 3D   AI Render's model, account and price sit in its pinned footer beside Render.
model                               ``disclosure_cards.plan`` places a card offering the action, and places it again
                                    withholding it (Render's label, the row's hint) when the disclosure through the
                                    action is not wholly in its scroll window or the card reaches under a side strip;
                                    an action no window here can show whole is listed in ``Plan.withheld``. Photo
                                    Drop's line wraps under the row when it can't sit beside the price.
Model server sheet's Test           Test connection sends billed requests to the organization's server: offered only
connection                          while its two notes (where requests go and who bills them, what the test sends) are
                                    wholly in view; otherwise its label says to enlarge the window.
==================================  ====================================================================================

What a disclosure says must be true for the job it starts: the Generate video confirmation and the Video tab's
privacy line name the provider the job goes to (``studio_video_ui.disclosure``: fal uploads references and can be
asked to cancel; BytePlus takes images inside the request and a started video can't be stopped). Tests:
``test_native_disclosure_surfaces.py`` (host) and ``test_blender_disclosure_surfaces.py`` (the app, six languages,
narrow, short and 2x; it fails on F5final16).

Windows and areas
=================

Every Angelo walk over Blender's windows and their areas goes through ``angelo_live_windows``
(``scripts/modules``; the agent imports it as ``angelo_agent.live_windows``): ``windows(manager)``,
``first``, ``find(manager, key)``, ``areas(window)``, ``largest_area(window)`` (Director's view),
``screen_areas(screen)`` and ``window_areas``. A window key says its kind: ``Session(session_uid)``, a number
never given to another window (``uid(window)``, or ``session(number)`` for a stored one), or, at an immediate C
boundary that reports a live window address (``GUARD.unarmed``), ``Address(as_pointer())``. A lookup compares an
address only with addresses and a session number only with session numbers (``named``;
``test_native_live_windows_address.py``), and every lookup, ``grant_focus``, ``grant_hints.dismiss`` and
``flow_menu_guard.closed`` refuse a bare number or wrong key kind with ``TypeError``, so a session number is never read
as an address: a caller holding one finds the live window before an address consumer
(``test_native_window_key_kinds.py``). Every 2.3.0 R12 baseline site in
``tests/python/angelo_agent/address_baseline_r12.py`` has been converted (0 entries remaining; the remaining
``OperatorProperties`` and live C-boundary sites carry exact occurrence proofs in ``address_identity_audited.py``). A
window has no screen for a moment while an operator creates or closes it; the helper never yields one, so a
draw callback, timer or modal handler cannot raise there and lose its frame. ``temporary=False`` also leaves
out Preferences, the render view and file browsers. Reads that never touch a screen (an interaction guard, a cursor
restore, the windows before a new one opens) use ``every_window``, so a tool running in a window between screens is
never read as idle. A timer step for one window is built with ``deferred(manager, key, step)``: it hands
``step`` the live window, waits while that window is between screens (with ``settle=True``, while any window is: a
step that may open a chat or a window), and hands it None once the window is gone. Every wait is bounded by
``WAIT_S`` (``Wait``, fed on every tick; one not fed for ``GAP_S`` is left over and starts anew), so a window that
never gets a screen counts as gone and no work is held back for good. Windows a module tracks by pointer (Studio,
flows) are pruned with ``prune``, which forgets a window only once it is gone or shows something else, and their
toggles leave a window between screens alone. Startup timers wait (bounded, a fresh ``Wait`` per run) for
``settled`` before choosing the main window. A direct ``window.screen.<attr>`` read sits behind a ``screen is None``
check or on a window from ``live_windows``. ``chat_toggle.chat_state`` reads ``every_window`` and answers ``"changing"``, never
``"hidden"``, while the chat is not in the asked window and a window is between screens, so nothing opens a second
chat. The toggle's watch and tool dispatch wait (bounded) for ``settled``, and tools never run while the main window
has no screen (they stay queued until it has one, never sent to another window). That hold alone has no time limit,
by design: a window has no screen only while an operator creates or closes it, and a closed main window stops
matching at once (``main_window`` then falls back to a main window that has one).
``ui.main_window`` stays the window it follows, never a substitute. A timer step for one window built from
``bpy.app.timers`` is a ``deferred`` step. Callers pass the window manager
(``bpy.context`` or the
operator's ``context``), so the helper never imports ``bpy`` and the Console bootstraps and
``angelo_render_device`` (which must not import the agent) use it too. A screenshot mask fails closed when the
window has no editors to mask. ``test_native_live_windows.py`` fails on any direct ``.windows`` or ``.areas``
read in Angelo's own Python (the add-on, ``scripts/modules/angelo_*`` and the Console bootstraps, the startup
layout and ``scripts/angelo``); on a timer step that looks its window up itself (directly, through a module helper,
``partial`` or a method) instead of through ``deferred``; on a deferred step that may open a chat or a window
without ``settle=True`` (or a plain timer that may do so without consulting ``settled`` or ``chat_state``); on a
``chat_state`` call given a live-only window list; on window pointers collected from the live-only list; and on a
``window.screen.<attr>`` read in a function that neither checks the screen nor takes its windows from the helper.

A multi-step job a timer resumes (a generator: the chat dock, Hide, Director's mode switch, the Media Studio and
Generation Flows tab builds) is made with ``timer_jobs.track(job, release)``; ``release`` frees what its driver holds
beyond the job (the layout lock, ``layout_hold``) and touches only Python state. ``timer_jobs`` closes each job still
running, as *aborted*, and calls its release:

- at ``load_post``, once a load has read a file. Not at ``load_pre``: a load that fails (``load_post_fail``: a
  missing or corrupt file) keeps the file and the jobs' timers, and its jobs go on as if nothing happened.
  ``load_post`` fires only for reads that replace the data (a preferences-only read fires no load handler and
  discards no timer). Every job works on the windows' layout: when the load replaced it (the workspaces there at
  ``load_pre`` are gone; unknown counts as replaced) the job closes with ``timer_jobs.leaving()`` True; when it kept
  it (Load UI off, as Angelo's Restore opens a checkpoint) the job closes as after any stop and puts the layout back.
  The workspaces are compared by address: Blender renews every ID's ``session_uid`` on a load, kept ones included;
  compared by it, no load read as keeping the layout;
- at ``exit_pre``, before quit.blend, the add-ons' unregister and ``BKE_blender_free``; ``leaving()`` stays True from
  then on, through Python's finalization;
- at the add-on's ``unregister``, the file staying: each cleanup puts the file back as after any stop.

A job whose own step ran the load or the unregister ends, and is released, as soon as that step returns.

A job's cleanup asks ``leaving()`` before it calls anything or reads ``bpy``, so nothing of a file going away is read
or put back; a step asks ``timer_jobs.aborted(job)`` before resuming it, so a closed generator's StopIteration never
reads as a finished job (a half-built layout written as the mode, a half-made tab switched to). At ``load_post`` a
layout lock whose timer the load discarded is released too, a hold that is not a job's included (``layout_hold``).
Left to Python, a suspended job's cleanup ran in the next file after a load, or in interpreter finalization after
Blender had freed its data (1.0.6 RC: SIGSEGV at quit in the tab build's ``finally``); closed at ``load_pre``, a failed
load left half-made tabs and stuck locks (break-it review). ``test_native_timer_jobs_scan.py`` fails on a timer step
that resumes an untracked job (by ``next``, ``send``, ``throw`` or a ``for`` loop, of a closure or module variable) or
does not ask ``aborted`` first; on a driver that holds a layout lock and gives its job no release; and, in a module
that uses ``bpy``, on a cleanup across a ``yield`` that calls anything or reads ``bpy`` before asking ``leaving()``,
or a ``with`` across one.

.. _ui-kit-card-scenes:

Which window a card shows in, and which scene it changes
========================================================

A card is asked for from a window, and a window's scene can be switched while the card is open (and two main
windows can show different scenes). ``card_host.request`` keeps, for every card, the window it was asked from and
that window's scene, by identity (``card_scene``; a scene's ``session_uid`` outlives a rename and an Undo):

* **Placement, every card**: the window it was asked from first, then any window showing its scene, then (a card
  that holds no scene state) the others, as before. The window is the context's only when a person's event asks
  (an operator or a click: the context has the area or region it came from); a click on a card asks from the card's
  own window (``card_scene.asking``), and work a card leaves to a timer runs in the card's window and area
  (``Host.origin``, ``card_host.context_of``: Learn's rows). Blender runs a timer with its first window as context
  and no area or region, whatever that window shows (and so a handler run outside an operator: a file load, a
  render's end), so a card asked for from a timer or a job never takes that window: it binds the scene its own request belongs to, passed explicitly
  (``card_host.request(card, scene=...)``: a region render's end, an AI render's result after its card closed), and
  with none it binds nothing (a background notice, an update, a crash report). Every launcher (an operator that
  picks its targets and opens a card on them) resolves them in ONE scene first, ``card_scene.resolve(context)``, and
  passes that ``Scope`` as ``card_host.request(card, scope=scope)``: the card is bound to the scope's scene whatever
  window asks (keeping the window only while it shows it), also under ``temp_override(scene=...)``, INVOKE_SCREEN or
  a timer. Its targets come from the scope's view layer (``Scope.selected``: selected and visible as Blender's
  ``selected_objects`` reads them; ``Scope.active``; ``card_scene.active_object`` is there for a scoped poll), never from the
  window's selection, and are held by identity (``Scope.take``, ``Scope.held``). A card holding scene state whose
  scene was deleted shows nowhere, not even in the window it was asked from.
* **A card that holds scene state** declares the actions that write scene state (``scene_actions``: Camera Look's
  Apply and Take Off, Sky's, Detail's Add and New Seed, Scatter's, Bake Maps' Bake and Unwrap, the face rig's
  steps, AI Motion's Generate, AI Render's Render, Decals' Place, the Lights card's Select, Place, Rig and HDRIs,
  the region render card's Revert, Render again, New region and Render the full frame, the Tension Map's rest shape,
  shape key, Capture and Remove, and the photo drop card's Make a 3D model, material, picture and decals).
  It shows only in a window showing its scene, waits while none does (and shows once one switches back), and leaves
  the queue once that scene is deleted. One of those actions runs only while its window shows its scene; otherwise
  the card says which scene it was opened for (or that it is gone) and to close the card and open it again, and
  nothing changes. Every other action (folding, menus, fields, sign-in, closing, stopping) always runs.
* **Work that is not a click** (a poll, a timer, closing) uses the card's own scene wherever it shows
  (``card_scene.scene_of``): an engine set up from its status card goes on the scene it was opened for; stopping a
  face recording keys it at that scene's frame rate; Bake Maps' Unwrap puts the selection back in the view layer
  it changed; a region render runs in a window showing the card's scene (nothing when none does); AI In-between's
  Around reads the card's scene's frame. The Lights card lists and adjusts its own scene's lights wherever it shows;
  while its window shows another scene it names its own scene in its subtitle and draws no highlight from it. A
  decal goes into a collection of its mesh's own scene (``decal_collection``; a mesh in no scene: the context's).
  The face rig's Record while recording stops, which always runs, as Stop Live does.
* **The launch's scene and view layer, to the end** (W-20 review r2): every step after a launcher's click runs in
  the scene and view layer it resolved (``launch_view.layer_of``, ``Scope``), never the window's own layer, which can
  differ in the same scene: UV Layout's runner holds both by identity for each pack, its Object Mode and a cancelled
  run's drain (``uv_layout_ui._Run``, ``_in_layer``), and Bake Maps' Unwrap starts it under them; Decals' Place All
  and Show Decals Again, Photo Drop's choices (the drop's own layer) and Scatter's card
  (``scatter_card_system.where``) likewise. A
  tool that writes while the person works checks before each write: the Decals hand tool ends once its window shows
  another scene or that scene is gone; Place Light writes its light only while the launch's scene still holds it
  (one unlinked there or deleted is let go, unwritten); UV Checker treats a deleted bound scene as a closed card.
  Blender's screen context reads the active, edit and selected objects from the window's own view layer, never an
  overridden one, so a run's steps get them from its own meshes (``uv_layout_context.native``: UV operators' polls
  and the mode switches), and a run whose view layer is removed while its scene stays is stopped and put back.
  A tool that works with what is under the pointer (Photo Drop's drop point, Place Light's surface, the Decals hand
  tool, the Lights card's Place) starts, and keeps going, only while its viewport draws the launch's view layer
  (``launch_view``); the Lights card's Select selects in the launch's layer.
* **New objects go where only their scene shows them** (``scene_homes``): a collection can be in several scenes (New
  Scene ▸ Linked Copy shares the source's; a person can link one under two scenes), so a new top-level object an
  action makes for scene A (a scatter system, face markers, the face control board, a decal, a bake cage) goes into
  the first of its target's collections that ONLY A holds and can take it, else A's own root collection. A part
  attached to an existing object (a system's wind, a light's gobo card, realized scatter copies) follows its owner's
  links on purpose; Detail's Add Cables makes a new owner, so its active-collection home follows the same rule. Face
  markers are read, moved, removed and vouched for per scene (``face_rig_blender.markers(head, scene)``): a face
  shared by two scenes never has the other scene's markers moved. Markers or a control board another scene ALSO
  holds (a Linked Copy made after Find) are refused before anything changes (``face_rig_blender.check_own``), and Add
  Controls refuses a board this scene does not hold: the board drives keys both scenes would show.
* **Launchers' explicit targets** (``launch_targets``): a script's ``active_object`` / ``selected_objects`` override
  is kept when the launch's view layer holds it and refused when not; what the window's other layer gives is
  replaced by the launch layer's own (Scatter, Pixel Art). Scatter carries each picked asset by identity, so a linked
  and a local object of one name stay two. A UV run, and Pixel Art's set-up, refuse while another mesh of the layer
  is in Edit Mode (Blender's UV operators edit every Edit Mode mesh of the layer).
* **Stated limits** (W-20 review r3, convergence rule): an override equal to the window's own value reads as no
  override (Python cannot tell them apart); deleting a UV run's view layer mid-pack leaves Edit Mode for the run's
  own meshes only, unless the stock fallback runs, which can also close an unrelated session in the layer it uses
  (Blender leaves Edit Mode for a whole layer at once): when it runs and which layer it picks are in :doc:`uv_layout`
  ("Known layer-deletion fallback limits").
* **A card's launch view layer** (``launch_view``): a card launched in a scope keeps that scope's view layer; once it
  is deleted, the card's actions refuse ("The view layer this was asked for is gone", ``launch_view.gone``). A card
  without a launch scope (one asked for by a timer or a job) has no launch layer to lose: with no window showing its
  scene, the decal bake picks its scene's layer holding the host, and other actions name the scene the window does
  not show (``launch_view.missing``). Stated limits (R11 review, constructed): a direct call of Detail's Add on a card
  without a launch scope, from a window showing another scene, is refused with the "not in this scene's view layer"
  sentence rather than naming the scene; and once a launch layer is deleted, Face Expressions' Select and the Lights
  card's Select stop without saying why, Scatter's Use Selection asks for a selection, and the Lights card's HDRIs
  closes the card after its refusal. Close the card and open it again in each case.
* **A card's window closing**, quitting, or the window manager letting go of its handlers without an event cancels
  the card's operator: the card closes as lost at once (shown again where it belongs if it asks), so it never holds
  the next card back. Its own ``closed("lost")`` runs then, as for any lost card: the decal card stops a bake it was
  running, and a review card counts it as Cancel.
* **A photo drop** holds its scene by session uid (its address changes with an Undo), and Make a 3D model checks
  that the drop's view still shows that scene before anything is billed or started.
* **Tests** (``test_native_card_scene``, ``test_blender_look_card_scenes``, ``test_blender_card_scene_timers``):
  placement, refusals, the queue, Camera Look, the Lights card, Sky and decals with two windows; with two main
  windows showing two scenes, cards asked for from a timer (a region render's end, an AI render's result, a
  background notice) and a card whose window closes; ``test_native_card_scope_actions`` and
  ``test_blender_card_scope_actions`` (a Linked Copy scene and a collection linked under two scenes) for the two
  bullets above. A 2.3.0 test item: GUI checks for Engine status's set-up on a
  poll and the face rig's stop and close (each covered by reviewing the source only, not run).

.. _ui-kit-identity:

Cards hold user data by identity
================================

A card names user data when the person asks (the objects Bake Maps bakes, AI Render's camera, a motion's character
and destination, the face rig's face and parts, Scatter's surface and objects, Detail Kit's mesh and cable objects,
the Lights card's picked light or World) and acts on it later: a click, a job's end. It holds each block by its
``ID.session_uid`` (``card_identity``: ``Ref`` for one, ``Held`` for many, resolved in one pass), never by its name,
because a name can be reused by another block, in this scene or another, between the request and the action:

* **A rename is followed**: the card shows the block's name now, read as it draws, and acts on that block.
* **A deleted block refuses** the action with its last name and how to go on ("Crate was deleted…"); nothing
  changes. Another block that took its name is never used. A name is passed on only to an operator that reads it
  in the same call (Scatter's layers, Detail Kit's cables), resolved from the held block at that moment. Known limit:
  on the Lights card, identity tracking begins once a row is picked; an unclicked list row carries its light or World
  name until clicked (``light_card.LightCard``), so deleting a light and giving another light its exact name before
  redraw and before clicking that stale row picks the new namesake instead of refusing.
* **What an approval shows is what runs**: a card that follows live state (AI Render's scene camera) carries the
  block its click was drawn for, and the action refuses any other (``ai_render.CAMERA_CHANGED``, before any capture
  or billing). Bake Maps' Use Baked Material assigns the materials its job made by their session ids (the job's
  runtime-only ``material_uids``), refusing when a target or material was deleted since.
* **Its own scene and view layer, named**: a card's selection reads and writes name the view layer they mean
  (``select_set(..., view_layer=)``, ``select_get(view_layer=)``); a timer's context is the first window's, maybe
  another scene, where an object outside the context's layer raises. An override that gives a window with a scene or
  view layer nests them (window and area outside, scene and view layer inside), as ``bevel_edit_view``: the window
  drops a scene given beside it and the context guard refuses (the face rig's Stop and Key after a switch). A late
  callback (Scatter's Library download) re-checks that the card is open and its window still shows its scene
  (``card_scene.refused``). Use Baked Material is a scene action, writes only this card's own finished job, checks
  every target is still in the card's scene (``card_identity.ELSEWHERE``), and gives a target whose mesh is shared
  the material on its own (object-linked) slots. Layout rects keep clear only of objects the drawing view shows.
* **Cost, read every draw**. ``Ref`` and ``Held`` check their cached block's session ID before use. Decals verifies
  its initial object belongs to the current Main through ``live_target.object_ref`` and passes that held object
  directly to layout. When Blender invalidates the cached wrapper, the last name gives
  a fast path if its session ID matches. The remaining lookups share a scan that stops once it finds each ID.
  Misses in a named ``bpy.data`` collection are cached until Undo, Redo, load or a private stage moves into or out of Main.
  Other collections are searched again because their membership can change within an epoch.
  ``test_native_card_identity_cost`` counts the walks in a file of 10,000 objects.
* **Library reload or override**: linked blocks get new session ids, so a card holding one then reads it as deleted
  and refuses; open the card again.
* **Jobs' restore records** (``bake_maps_held``). Live cleanup uses session IDs for datablocks and identifiers for
  nodes within a material. Recovery after loading a file requires the saved scene's job-owned reference and a
  matching ownership token on both the scene and the datablock. Blender retains ownership when an ID is renamed
  and clears it on a copy. The status bar reports incomplete bake recovery when the saved scene retains evidence.
* **Tests**: ``test_native_card_identity`` (rename, deletion and a same-name stand-in in another scene, per card),
  ``test_native_card_scene_bound`` (a window or timer on another scene: face rig, Unwrap, Scatter, Use Baked
  Material, Live's error stop, AI Motion's key poses, bake restore records) and ``test_native_render_engines`` (the
  camera switched before approval; a renamed camera still renders).

.. _ui-kit-object-cards:

Cards that act on objects
=========================

A card about objects in the 3D view (Pixel Art's result on the mesh it converted) leaves them in view: the person
judges the result on the model, not on the card. ``card_keep_clear`` places it (2.2.0 UI/UX audit CK-1):

- ``view_screen(names)``, read in the card's ``version`` while it draws, returns what the card keeps clear of (the
  asset shelf's pills, the navigation gizmo, Angelo in the corner, the library's bar or panel), the objects' screen
  rect, and the pixels the toolbar, the sidebar and the headers cover over the view; rounded, so a small orbit does
  not lay the card out again.
- ``place_corner``: a non-modal card in the corner that covers none of the overlays and least of the objects
  (bottom-right, bottom-left, top-right, top-left on ties), inside the toolbar, the sidebar and the headers, above the
  asset shelf (``UiState.bottom_inset``) and any pill under it. It keeps its corner (``previous``) until another one
  hides clearly less of the objects (a quarter of the card), so it never hops while the view orbits.
- ``place_beside``: a modal card centred above the shelf, or on the side away from the objects when that hides less.
- ``covered`` and ``COVER_LIMIT`` (15%): a card with a compact layout uses it when its full layout would hide more
  than that of the objects in every corner.
- Several objects: ``target`` may be several rects, the main objects' first, then others the card should also leave
  in view (``view_screen(names, others)``: Flesh's colliders and the rest of the selection); a card covers least of
  them all and ``covered`` measures the first.
- A card that names a ``drag_action`` is dragged by its title bar (``card_kit_header.title_handle``,
  ``card_host_input.dragged``): past ``DRAG_SLOP`` its top-left goes where the pointer took it, ``card.drag(x, top)``
  in on-screen region pixels (so a right-to-left card, mirrored about itself, follows the pointer too), from where it
  was drawn at the press (a quick drag whose moves Blender folded into one still lands under the pointer).
  ``Builder.place`` keeps every card inside the view, below the headers drawn over its top (``UiState.top_inset``)
  and above the shelf, so a dragged card keeps its title bar in reach; after a drag the card is anchored where it is
  drawn, and the release acts on nothing. A press and release on the title bar without a move is its ``click``
  (a folded card's title row opens it). A ``collapse_button`` folds it to its title bar (UI/UX audit FL-7).
- **When no corner is clear** (``card_fold``, decided for every object card): ``card_fold.layout(fold, build, ...)``
  opens the card folded to its title bar when open it would hide more than ``FOLD_SHARE`` (a quarter) of its objects
  in every corner (at 1024 x 700 Flesh hid 41% of the seated body, the decal library 42% of its crate, the Sky card
  68% of the camera frame). Folded, its title says what it holds (``card_fold.title``: "Flesh · Natural · Seat,
  Hand") and its whole title row opens it. The rule is read once, as the card opens; once the person folds or opens
  it, their choice stands. Opened while it still hides more than ``COVER_LIMIT``, it peeks (``Plan.peek``): drawn
  see-through (``card_draw.PEEK_ALPHA``) while the pointer is elsewhere, so the objects show through, and solid as
  soon as the pointer comes onto it. ``test_native_card_fold.py`` checks every place an object can stand at 1024 x 700.

Rects are region pixels, y up, compared where they are on screen in every language: a card mirrors about its own
rectangle (``card_room.axis``), so a right-to-left language places it as left to right does. The corners start inside
the free span ``card_room`` measured (``UiState.room``), and its covers (``UiState.covers``: Adjust Last Operation,
the shelf's pills) are kept clear like the other overlays, so ``Builder.place`` leaves the chosen corner where it is.
``test_native_card_keep_clear.py`` checks the corners, overlays, edges, the free span and covers, the same placement
in both directions, no hopping and, for every place an object can stand in the 3D view of a 1024 x 700 window, that a
corner card hides no more of it than the least any corner can.

Cards and the interface scale
=============================

A card is laid out at ``preferences.system.ui_scale`` (the Resolution Scale times the display's), so its text keeps
in step with Blender's menus and panels, and it lays out again when the scale changes while it is open (the scale is
part of ``card_host``'s layout key). A card never shrinks below the interface scale for height
(``card_kit_fit.FLOOR`` is 1.0, one floor for every card, and no card passes its own ``minimum``: UI/UX audit FR-12,
at 1024 x 700 a list shrunk to 60% read at 9 px); for width it narrows to the free span between the strips. A card
that acts on objects and cannot open clear of them folds (``card_fold``). A card taller than its view scrolls: its own
scroll section when it declares one (``scroll_begin``/``limit``) and the card then fits, otherwise everything below
its title (its first heading, or without one its first run of title lines), with the title and header buttons kept
in view, so every control stays reachable (2.2.0 UI/UX audit FR-2 / PE-11: at 4x, cards had shrunk to about 1x). A
card holding an item kind with no known top (``card_kit._TOP``) is left as it was. Everything a card draws is one of
its items, placed by ``Builder.place`` (the first-launch cards' customs too), so it scrolls and clips with it.

- A scroll box inside a scrolled card (the review card's "What this preview does", the crash report, the full
  release notes) is drawn only where both show it: ``card_draw`` keeps a stack of clips, each cut to the one it is
  in. The wheel over it turns it first, then the card once it is at its end (``card_kit_fit.scroll_box_at``).
- Every draw callback is a ``scissor_rect.host``: it takes Blender's scissor as it finds it (a region drawn into its
  own frame-buffer has the test on, ``wm_draw_region_bind``; ``gpu.state.scissor_test_get`` and ``color_mask_get``
  report it, and without them the region's kind decides), and puts back the rectangle, the test and the write masks
  exactly, however its draw ends. A test left on over less than the whole region is another draw's leak: the
  surface then draws unclipped (as 2.2.0's predecessor did), so its hits and consent regions are never on
  something hidden; every callback that clips or publishes consent regions is a host (scan-checked). Every clip inside it is scoped (``scissor_rect.clip``, or ``scissor_rect.scope``
  for a draw that picks its area as it goes; only the innermost scope narrows): it is cut to its caller's clip and
  restores the caller's rectangle and test on leaving. The add-on writes scissor state nowhere else
  (``test_native_scissor_rect.py`` scans for direct writers).
- An empty clip draws nothing: a box scrolled wholly out of its section, two disjoint nested clips, or any clip
  inside an empty one. No helper widens an empty result to a pixel (``canvas_rtl.pixels``). Blender's Metal backend
  turns the scissor test off for a zero-size rectangle (drawing everything) and Vulkan widens it to a pixel, so while a
  clip is empty ``scissor_rect`` masks colour and depth writes and keeps the native rectangle inside the viewport
  (the test models all three backends).
- Every host that shows a kit plan takes the wheel and a trackpad pan through one helper, ``card_kit.turn``: the
  3D view's ``card_host`` and the AI Providers page's sheets (``providers_page_host``: Add connection, the endpoint
  and model server sheets). A host that skips it leaves a card that scrolled to fit with its lower controls out of
  reach (2.2.0: the page's Add connection sheet with Advanced open on an API-key form took no wheel, Model ID below
  the window). ``test_native_sheet_scroll.py`` pins it; only the locked host (``card_host_locked``, Stop alone) is
  exempt.
- An open select list taller than its region shows the rows that fit (``ui_kit_select.rows_shown``) with a scroll
  bar; ``card_kit_fit.place_overlays`` keeps it as a scroll box (``card_kit_fit.list_key``, ``"over"``) that the
  wheel turns before the card under it (and keeps at the list's end), in pixels so a slow trackpad pan adds up,
  rounded to rows only for display. ``card_kit.popover_key`` drives keyboard navigation (Up/Down, PageUp/PageDown,
  Home/End, Return/Space, Escape/Tab) for every card's open select — modal and non-modal alike (including Lights'
  World picker) — opening at its choice and scrolling the highlighted row into view once per move. No option is
  placed outside the region.
- The welcome screen is not a kit plan: it shrinks to fit (to 0.6 at most) and, still taller than the view, scrolls
  (``welcome_screen._scrolled``): the wheel and a vertical trackpad pan move it (``intro``), Tab walks every control
  and brings the focused one into view, and only what is in view takes a click.
- Every Angelo surface taller than its window scrolls (2.2.0, the maintainer's ruling). The guard is
  ``test_native_every_surface_scrolls.py``: every card class (``card_gallery``'s registry; a class without a factory
  fails ``test_native_card_rtl_corner``) at 800 x 600 and 1x / 2x / 4x with every disclosure opened stays inside the
  view, has a scroll window when taller, reaches every Tab-order control by real wheel turns and by Tab, and lists
  every open select inside the view; also a 40-option list, the welcome screen, and a lint that a card centred on
  the view is placed with its region.
- The card's own scroll section is mirrored with the card in a right-to-left language (``("clip", rect,
  "section")``); only a scroll box of left-to-right text with no control in it keeps its reading layout
  (``card_draw.unmirrors``).
- Tab to a control scrolled out of the window scrolls it whole into view (``card_kit_fit.follow_focus``), so
  Return never acts on a control the person cannot see. A control taller than its window is brought in at its top
  (a consent checkbox's box and the start of its words).
- Focus by place (``card_kit_focus``): a card may list one action twice (the heading's x and a Cancel or Close
  button), and each copy is its own Tab stop. ``UiState.focus`` names the control, ``focus_k`` the copy and
  ``focus_at`` its place in the card's own ``Plan.focus_order``. Every kit host steps Tab and Shift+Tab with
  ``card_kit.tab_step`` (stepping by identity sent Tab from Cancel back to the top, so the primary after it was
  never reached; dropping a copy reordered cards). The ring is drawn on the focused copy only, Tab brings that copy
  into view, and ``Plan.focus_rect`` is where it is drawn. Laid out again, focus stays on the same control and copy;
  if a folded section took it away, it moves to the stop that followed it. Tab follows reading order (top to bottom,
  then along the row; header buttons first or last), pinned for every card by ``test_native_every_surface_scrolls``.
- A button label or a disclosure wider than a narrowed card wraps inside it.

``test_native_card_scale.py`` lays out every card class (``card_gallery``) at 1x, 2x and 4x in the 3D view of a
1600 x 1000, a 1024 x 700 and a 2560 x 1440 window, with and without headers over the view (inside the view and below
them, at least the floor unless the view is narrower than the card, every control reachable).
``test_native_card_draw.py`` draws every card the same ways in both reading directions, scrolled through to every
end, on a stand-in ``gpu`` that keeps the scissor: every control shows only inside the card and where its hit is,
the innermost scroll box takes the wheel, Tab shows the control it reaches, and the title stays in view.
``test_native_card_kit_fit.py`` checks the rule itself. ``test_blender_sheet_scroll.py`` proves it in the running app:
on the AI Providers page at a large interface scale, two sheets taller than the window scroll to every control by real
wheel turns, keep each Tab-focused control in view, and keep their action row reachable by a real click.

Tooltips
========

A control that is only an icon (a card's close x, a secret field's show/hide eye, the providers page's edit, ⋯ and
refresh buttons) says what it does in a tooltip (``card_tips``). The builder that makes it registers a message id
in the plan's ``tips``: ``Builder.close_button`` (Close, or its own ``tip``), ``KitBuilder.tip`` for any other
control, ``text_field`` for a secret field's eye (Show/Hide what you typed), and the providers page's
``Page.icon_button``, which refuses a button without one. The tooltip is the chat's bubble
(``canvas_controls.tip``: its colours in the theme's variant, placement inside the region and above the control,
right-to-left lines read from the right), translated where drawn. It shows once the pointer has rested on the
control ``canvas_controls.TIP_DELAY`` (0.5 s, as Blender's), or at once when the keyboard's focus is on it; a new
hover restarts the rest. Hosts call ``card_tips.draw`` after the plan (``card_host``, the providers page and its
sheets); it notices a new hover itself and asks for the one redraw that shows the tip. Word a tip as what the control
does ("Edit this connection"), as the Quick Helpers wheel's hint does. ``test_native_card_tips`` fails on an
icon-only item made outside the primitives that name it, or an ``icon_button`` call without a tip.

A card's round header buttons (``card_kit_header``: the x, the collapse chevron's "Collapse"/"Expand" in the Angelo
context, a row's x that says what it removes) register their tip with their place in the card (``Builder.tip``'s
``place``, ``Plan.tip_places``): a card's x and its worded Done often share an action, and the tip shows only over
the icon, while the pointer is on it (``UiState.pointer``). A tip may be ``(message id, context[, fields])``
(``("Remove {name}", None, {"name": ...})``). In a right-to-left draw the tip is placed where its control is drawn,
unmirrored, so it keeps inside the view on screen.

Window tooltips for canvas controls
-----------------------------------

``canvas_controls.tip`` fits a bubble using the canvas's layout width and height. ``window_tips.in_window``
uses the current region's draw matrix and origin to hand off the painted anchor in window device pixels.
This includes the chat's resolution scale, fractional pixels and mirrored layouts. Cards, the Providers page,
the + menu and grant hints draw keyboard-triggered tips on the canvas, even when the pointer rests on the focused
control. Canvas tips can also appear with the pointer away.

The waiting animation keys its cached picture on which tooltip is due. On a reused frame the canvas tip is part
of the texture. A native tip renews using the prepared rows and device-pixel anchor in the same draw context.
A change in the drawable context or tooltip font forces layout and measurement again, as does a refused renewal.
The timer paces itself using the total cost of the reused and full draws requested in each tick.

The request is withdrawn when the requesting region draws without it or becomes invisible. At open time Blender
checks that the requester still belongs to the active screen and is visible. A press suppresses a repeated
request for the same hover. Deactivation closes an open tip or cancels its timer, and a fresh pointer move rearms
hover. The queue records whether each motion arrived during inactivity. Inactive motion and synthetic activation
refreshes update the pointer baseline, and the first genuine move rearms hover and redraws the regions under it.
The event loop starts with clean tooltip state when it transfers the slot between Blender's native controls and
the canvas. A window-wide clear cancels the transfer and its prepared rows. Normal stock hover cleanup can
retire a stock bubble while the canvas transfer waits. A change in drawable size or DPI recomputes placement on renewal.

The tooltip font and the width left after native padding are read through ``Window.tooltip_measure`` in the
owning window's region draw. A context override alone cannot supply that window's font metrics.
``window_tips`` breaks logical text with the shared wrapping rules and shapes each row at its own boundaries.
The native renderer places the padded bubble beside the anchor, clamping to the window and checking for overlap
after clamping. When the window has no room for the bubble clear of the anchor, it stays closed. Known limit: a
tall custom tooltip that fits under ``window_tips``'s coarse row cap but exceeds the native tooltip font's vertical
row capacity is accepted when queued (skipping the canvas fallback) and rejected by the native timer at open time.

Media Studio's empty Asset Shelf supplies its own state through ``AssetShelf.angelo_own_empty_state``.
Its caption elides from the end of the reading order at a whole glyph cluster, and the shelf requests a native
tip for any cut words. An empty Current File shelf keeps Blender's hint.

``test_native_window_tips.py`` covers layout units, focus and prepared rows. The GUI suites
``test_blender_window_tooltip_gui`` and ``test_blender_shelf_empty`` check painted bounds, rendered rows,
requester teardown and stock tooltips. ``test_blender_card_tips`` checks visible label ink on keyboard focus.
``test_blender_waiting_tooltips_gui`` compares reused and full draw costs in the same waiting chat with the
pointer away and during canvas and native hovers. ``test_blender_chat_welcome_fit_gui`` records the welcome's
effective scale during its draw for the heading measurement.

Right to left
=============

Layout is written left to right and mirrored by ``canvas_rtl``. Code, typed text and secrets read left to
right in every language (their frame and buttons still mirror). Check marks are symbols and never mirror. A card
over the 3D view mirrors about its own rectangle, so it stays in its corner (``card_room``, above).

Testing
=======

Pure logic (masking, editing keys, layout maths, hits, the scrollbar and the tooltip placement) is host-tested
in ``test_native_ui_kit.py``. ``test_blender_ui_kit_gallery`` shows every component in every state in a real
``card_host`` card, drives it with real events and screenshots it in English, Arabic and a narrow card.
