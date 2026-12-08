# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the chat says while a step waits for the person's approval, why the step asks, and the way to its card.

The card is the one source of truth. A step waits for the person exactly while a pending call has ``approval``
(``awaiting``, the call ``chat_blocks.cards`` draws a card for, in place of the live row). The controller's status
never says so: a status outlives the card it named. In 1.0.9 (Mac 2 dogfood, a GPT build turn in Auto) an
unanswered web-export card expired after 180 s and the live row read "Waiting for your approval" for the next four
minutes of build steps with no card anywhere, and again after every card the person approved. Display only:
nothing here decides or changes what is approved. A connected app reads that a card waits from ``awaiting``
(``external_agent``), as information only.

* ``label``: the words a surface that is not the card shows while it waits (the session rail's tile), naming the
  card's own title ("Waiting for your approval: Add from the Angelo Library").
* ``reason_rows``: one muted line on the card saying why it asks although the chat is in Auto, chosen by the reason
  code of the rule that made it ask (``auto_reasons``: a kind of step Auto never runs, a text file, an add-on render
  engine, a worker limit, or a render or export that failed a check of its own rule), or by a script's
  ``consent_excluded``.
* ``place``/``draw_pointer``/``reveal``: when the card's buttons are scrolled out of the transcript, a pill at the
  transcript's top names it and brings it into view; a rail tile's click (``session_rail_input.switch``) does the
  same. The pill sits at the top, never over the bottom where a revealed card's Approve lands: a second click on the
  pill's spot (a double-click) can never approve a step the person has not seen (break-it review P1). Each part runs
  under ``chat_guard``: a failure here never takes the chat, or the card, down with it.
* ``review_hold``: a card the person is reviewing does not expire under them. A script's card waits ten minutes
  (``tool_deadlines``), and a reviewer was still reading one when it ran out (a showcase run, 2026-11-14). While
  the chat is shown and its waiting card has its code or details open, or any part of it is in view with Angelo's
  window in front, the call's lifetime does not run: ``call.expires`` moves later by the time that passed, as the
  scene and editing-tool holds move it (``document_scene.hold``), so the card's "until" line and a provider's
  wait (``tool_deadlines.await_native``) follow. The draw records what is seen (``_place``), the chat's window
  handler what the person does (``note_event``). The same call, card and click: nothing here approves anything.
"""

import time
import weakref

from . import auto_reasons
from .ui_text import iface_, n_

WAITING = n_("Waiting for your approval: {action}")
UNTIL = n_("Waits for your answer until {time}")
CARD_ROLES = frozenset({"approval", "flow_approval", "approval_plain"})   # chat_blocks.cards, chat_guard.APPROVALS.
# Under the action row: the card's padding (chat_card_draw.BUTTON_Y, pinned equal by test_native_approval_wait). Scrolled
# past the transcript's bottom by up to this much, the row is still whole in view, so no pointer names it: the pill,
# a cover, holds every grant (2.2.0: a short chat at 1.5x in Arabic had the pill over a card whose Approve was on
# screen; Codex b54b5e18e7b MUST 7: at 22, a row 25 points up was whole yet held).
UNDER = 26
ROW_H = 30   # The action row's height: chat_card_draw.BUTTON_H, and the Generation Flow card's buttons.
SCRIPTS = frozenset({"angelo_execute_python"})
SHIELD_SECONDS = 1.0   # After a pill's click: Blender's longest double-click time (Preferences > Input, 1000 ms).
# The pill's lower edge is POINTER_TOP below the transcript's top edge and it is POINTER_HEIGHT high (8 to 43 px down);
# a card opened at its top starts POINTER_ROOM down, so the pill never covers its first row (2.2.0 audit MW-10).
POINTER_TOP, POINTER_HEIGHT = 43, 35
POINTER_ROOM = POINTER_TOP + 8
PAD = 12   # Around the pill's spot: past Blender's largest default drag threshold (Preferences > Input, mouse 3 px).
_shield_pending = {}  # Chat -> exact waiting card; blocked until its first guarded draw.
_reveal = {}   # Chat id -> the card the next draw of that chat scrolls into view (a pointer's or a rail tile's click).
_reveal_start = set()   # Chat ids whose pending reveal opens the chat at its card (request_reveal start).
_reviews = {}  # Chat id -> (its waiting call's id, any part of the card in view, its code or details open), as drawn.
_front = [False]   # Whether the person's last input went to an Angelo window (``note_event``).


def awaiting(controller):
    """The pending call whose card the chat shows (``chat_blocks.cards``), or None: the first that waits for the
    person's Approve or Decline (``worker_consent.awaiting_person``: never one approved, automatic, running or
    revoked, which keeps ``approval`` while it runs). The card, the rail, the pill and a worker's pending digests
    read this one predicate (break-it review: a running call read as waiting on the rail)."""
    from .worker_consent import awaiting_person
    pending = getattr(controller, "pending", None) or {}
    return next((call for call in tuple(pending.values()) if awaiting_person(call)), None)


def unseen(controllers, active_id, chat_shown):
    """Chats with unanswered cards the person cannot currently see; display only."""
    return [controller for controller in controllers
            if not (chat_shown and controller.state.get("id") == active_id)
            and awaiting(controller) is not None]


def pending_shield(session_id):
    """A hidden-chat reveal blocks presses before the reopened transcript's first draw."""
    return session_id in _shield_pending


def title(call):
    """The card's own title for ``call`` (``approval_review.preview_text``'s first line), its home folders hidden.
    A program's card is laid out on a timer from a prepared review (costly to build per draw): its step title then."""
    from .ui_text import language
    shown = language()
    cached = vars(call).get("approval_title")   # On the call itself: a worker's changed card is a new call.
    if cached is None or cached[0] != shown:
        cached = call.approval_title = (shown, _title(call))
    return cached[1]


def _title(call):
    from . import activity_text, approval_review
    from .live_progress import personal
    try:
        if call.name not in approval_review._PROGRAM_TOOLS:
            found = approval_review.preview_text(call).partition("\n")[0].strip()
            if found:
                return personal(found)
    except Exception:   # noqa: BLE001 - a status line never breaks a draw: the step's own title instead.
        pass
    try:
        return personal(activity_text.step_title({"tool": call.name, "arguments": call.arguments,
                                                  "status": "approval"}))
    except Exception:   # noqa: BLE001
        return iface_("Approve this step")


def label(controller):
    """"Waiting for your approval: <the card's title>" while a card waits in ``controller``'s chat, else ""."""
    call = awaiting(controller)
    return iface_(WAITING, action=title(call)) if call is not None else ""


def auto_reason(controller, call):
    """``(msgid, fields)``: why ``call`` asks although its chat is in Auto, from the rule that made it ask
    (``auto_reasons``), or None: not Auto, Auto runs it (a switch to Auto while it waited), the rule has not decided
    yet, or a card that says its own reason (a recovery review, a collaborator's usage, a script a standing consent
    would run once the person allows scripts, which its card offers) or whose ask is a worker chat's own verdict. The
    reason comes from the rule itself (``bounded_reason``, ``consent_excluded``), never from a list of tools here: a
    kind of step Auto never runs (a bake, a download, a deletion), a text file, an add-on engine, a worker limit, or a
    render or export that failed one of its rule's checks (the reason that rule returns with its fields)."""
    from .chat_settings import clean_options
    bounded, automatic = getattr(controller, "_auto_bounded", None), getattr(controller, "_automatic_script", None)
    # explains_auto: this chat's Auto decision is the base rule (TrustedScripts); a worker's lease or the lead's
    # mirror of a worker decides by its own verdict, which no line here can state (break-it review).
    if (not getattr(controller, "explains_auto", False) or not callable(bounded) or not callable(automatic)
            or getattr(call, "recovery_review", False)
            or clean_options(controller.state.get("options"))["approval"] != "AUTO_BOUNDED"
            or automatic(call) or call.name == "angelo_delegate"):
        return None
    if call.name in SCRIPTS:   # Scripts: script_consent_kind's rule. Only an excluded one asks whatever is allowed.
        from .trusted_scripts import consent_exclusion
        code = consent_exclusion(call) if call.name == "angelo_execute_python" else None   # Its own rule's code.
    else:
        # _auto_bounded's own rule, evaluated once (None: it runs; a worker chat's extra gate only ever adds a card).
        code = auto_reasons.bounded_reason(controller, call, "AUTO_BOUNDED")
    if isinstance(code, tuple):   # A branch's own reason with its fields (msgid, fields).
        return code
    return (auto_reasons.LINES[code], auto_reasons.line_fields(code)) if code in auto_reasons.LINES else None


def reason_text(controller, call):
    """The card's muted line saying why it asks in Auto (``auto_reason``'s ``(msgid, fields)``), translated, or ""."""
    try:
        reason = auto_reason(controller, call)
        return iface_(reason[0], **reason[1]) if reason else ""
    except Exception:   # noqa: BLE001 - an explanation never stops the card that holds Approve and Decline.
        return ""


def reason_rows(controller, call, wrap, width, size, font):
    """``reason_text`` wrapped for a decision card, or ()."""
    text = reason_text(controller, call)
    return tuple(wrap(text, width, size, font)) if text else ()


def until_rows(call, wrap, width, size, font):
    """``until_text`` wrapped for a decision card, or ()."""
    text = until_text(call)
    return tuple(wrap(text, width, size, font)) if text else ()


def until_text(call, wall=None, now=None):
    """The card's line saying until when it waits ("Waits for your answer until 18:42"), or "": the local clock time
    of its deadline (``call.expires``, which a held scene moves later: the next draw follows it), with seconds when
    it falls within the current minute, so a card about to expire never reads as a minute away. Recomputed on every
    draw; no timer. Never raises: a call without a deadline says nothing."""
    import time
    try:
        wall = time.time() if wall is None else wall
        at = wall + float(call.expires) - (time.monotonic() if now is None else now)
        if at <= wall:
            return ""
        shown = time.localtime(at)
        same_minute = time.localtime(wall)[:5] == shown[:5]
        return iface_(UNTIL, time=time.strftime("%H:%M:%S" if same_minute else "%H:%M", shown))
    except Exception:   # noqa: BLE001 - a deadline line never stops the card that holds Approve and Decline.
        return ""



# The way to the card --------------------------------------------------------------------------------------------

def place(state, controller, blocks, scroll, visible, clip=None):
    """The transcript's scroll for this draw: where the card's action row would be shown, when a pointer's or a
    rail tile's click asked for it (``reveal``). Records where the card is for ``draw_pointer``. ``scroll`` is
    measured up from the newest row (``chat_view``), ``blocks`` are the drawn ``(role, message, rows, height,
    identity, bubble)`` and ``visible`` the transcript's layout height (its scroll limit); ``clip`` is its painted
    height (chat_view's scissor: the layout height plus its scroll padding), which a row must lie within to be seen
    whole. Never raises: the scroll unchanged instead."""
    from .chat_guard import call
    state.pop("approval_pointer", None)
    return call("The approval pointer", _place, state, controller, blocks, scroll, visible,
                visible if clip is None else clip, default=scroll)


def _place(state, controller, blocks, scroll, visible, clip=None):
    clip = visible if clip is None else clip
    identity = controller.state["id"]
    if state.get("session") not in (None, identity):
        _reviews.pop(state["session"], None)   # Another chat was drawn here last: nobody sees its card now.
    _reviews.pop(identity, None)   # Recorded again below, as this draw shows it.
    state["session"] = identity  # Canvas input must bind its pending reveal to this exact chat.
    waiting = awaiting(controller)
    # An earlier card or request cannot redirect a later request, even if its call ID is reused.
    if waiting is None or (identity in _reveal and not _same_reveal(_reveal[identity], waiting, controller)):
        _reveal.pop(identity, None)
        _reveal_start.discard(identity)
    if identity in _shield_pending and (state.get("message_viewport") or (0, 0, 0, 0))[3] > 0:   # A drawn view
        state["approval_shield"] = (state["message_viewport"], None)
        _shield_pending.pop(identity, None)
    if waiting is None:
        from .launcher_waiting import first
        other = first()
        if other is not None and other[0] != identity:
            state["approval_pointer"] = (other[0], other[2], False, "approval_switch")
        return scroll
    below = 0
    for block in reversed(blocks):
        if block[0] in CARD_ROLES and block[4] == waiting.id:
            break
        below += block[3]
    else:   # Its card is not drawn yet (a program's rows still being prepared): a reveal waits for it.
        return scroll
    # Judged on the painted clip (what the person sees), never the layout height (reviews of 69b27d9a1cc and
    # 1848bf65da7). R12's placement first: the card's bottom at the transcript's bottom, or its action row's when the
    # row would be cut (MUST 6). Only a card taller than the clip, opened at its top, moves on, and keeps the pill's
    # room above it only as far as pointer_room allows.
    if clip > 0:   # A transcript that paints nothing keeps its reveal pending until it has room.
        start = identity in _reveal_start
        _reveal_start.discard(identity)
        if _reveal.pop(identity, None) is not None:
            under = action_under(block)
            scroll = below if under + ROW_H <= clip else below + under
            if start and block[3] > clip >= POINTER_TOP:   # Its top (chips and title) at the top, under the pill's
                scroll = below + block[3] - clip + pointer_room(clip)   # room when the pill and a row of it fit
                # (2.2.0 MW-6); a transcript too short to draw the pill opens at its action row instead.
    total = sum(block[3] for block in blocks)
    # Whether the pill shows is judged at chat_view's clamp without the pill's own room (top_room): judged with it,
    # the room the pill adds would decide that the pill shows. Once it shows, the view is clamped with its room.
    shown = max(0, min(scroll, total - visible))
    # The card's action row as it is painted (its own offset from the block's bottom, its height), against the view
    # exactly: the pill, a cover, holds every grant, so it shows only while that row is cut (Codex 5c943aa4dd4 MUST 7).
    row = below + action_under(block)
    pointed = not (shown <= row and row + ROW_H <= shown + clip)   # The painted clip, not the scroll's padding.
    if pointed:
        state["approval_pointer"] = (waiting.id, label(controller), below < shown)
        shown = max(0, min(scroll, max_scroll(state, total, visible, clip)))
    _reviews[identity] = (waiting.id, below < shown + visible and below + block[3] > shown,
                          ("approval", waiting.id) in state.get("expanded", ()))   # For review_hold.
    return scroll


def action_under(block):
    """How far above its block's bottom a card's action row starts: the standard and plain cards draw it at
    ``chat_card_draw.BUTTON_Y`` (``UNDER``); a Generation Flow card records its own, as laid out (``chat_blocks``)."""
    measured = block[1].get("action_under") if isinstance(block[1], dict) else None
    return measured if isinstance(measured, (int, float)) else UNDER


def pointer_room(clip):
    """The room kept above the transcript's rows for the pill: ``POINTER_ROOM`` when the painted clip holds the pill
    and an action row's height of the card under it, else none (the card at the top, under a pill drawn over it or,
    below ``POINTER_TOP``, no pill at all)."""
    return POINTER_ROOM if clip >= POINTER_ROOM + ROW_H else 0


def top_room(state, total, visible, clip=None):
    """The room the transcript keeps above its oldest row: ``pointer_room`` of this draw's painted ``clip`` (the layout
    height when not given) whenever the pill shows, so the pill never covers that row, a tall card with nothing above
    it included (break-it delta3 NIT-6), and a history that fits too (review of 88fd0b3ec49: it was kept only for one
    that overflowed); else none. Read from the clip each time, never kept: a resize changes it at once, another
    chat's pill included (review of 1848bf65da7). ``total`` and ``visible`` stay for its callers' symmetry."""
    if not state.get("approval_pointer"):
        return 0
    return pointer_room(visible if clip is None else clip)


def geometry(state, total, visible, clip=None):
    """The transcript's one layout rule: ``(layout, limit)``, how far above its floor the top of its rows lies at
    scroll 0, and how far it may scroll, for ``total`` of rows, a ``visible`` layout height and a painted ``clip``
    (``visible`` when not given). No pill: R12's own, ``(max(total, visible), max(0, total - visible))``. While the
    pill shows, every number comes from the painted space under its room (``top_room``): rows that fit that space
    lie in it, under the room, and never scroll; rows that don't start at the floor and scroll until the oldest
    lies just under the room (reviews of 88fd0b3ec49 and e804fc77642; swept in test_native_approval_wait)."""
    room = top_room(state, total, visible, clip)
    if not room:
        return max(total, visible), max(0, total - visible)
    space = (visible if clip is None else clip) - room
    if total <= space:
        return min(visible, space), 0
    return total, total - space


def layout_height(state, total, visible, clip=None):
    """chat_view's top of rows at scroll 0 (``geometry``)."""
    return geometry(state, total, visible, clip)[0]


def max_scroll(state, total, visible, clip=None):
    """chat_view's scroll limit (``geometry``). Clamped before ``place`` with the last draw's pill, so a tall card
    opened at its top stays under the pill on every later draw (approval_title@narrow), and after it with this
    draw's."""
    return geometry(state, total, visible, clip)[1]


def reveal(state, controller):
    """A pointer's click: the next draw brings the card's buttons into view, and for ``SHIELD_SECONDS`` from that draw
    the pill's spot takes no click (``draw_pointer``): in a short transcript the revealed card's Approve or Always
    allow can lie under it, and a double-click's second press must never answer a card the person has not seen
    (break-it P1). Timed from the draw, not the click: a stall before it never shortens the shield."""
    request_reveal(controller.state["id"], awaiting(controller), controller=controller)
    spot = state.get("approval_pointer_drawn") or next(   # The pill as painted, never a fragment a cover left of it.
        (rect for rect, action, _value in state.get("hits", ()) if action == "approval_reveal"), None)
    if spot is not None:   # Padded past Blender's drag threshold: a hand drifting between the two presses.
        x, y, width, height = spot
        state["approval_shield"] = ((x - PAD, y - PAD, width + 2 * PAD, height + 2 * PAD), None)


def _request_fence(controller):
    """Snapshot both ordinary-controller and mirrored-worker request ownership."""
    return tuple(getattr(controller, key, None) for key in ("_epoch", "_request_generation", "_worker_request"))


def _same_reveal(target, waiting, controller):
    call, epoch, generation, owner, fence = target
    return (call() is waiting and epoch == getattr(waiting, "epoch", None)
            and generation == getattr(waiting, "generation", None)
            and owner is getattr(waiting, "delivery_owner", None)
            and fence == _request_fence(controller))


def request_reveal(session_id, waiting, *, shield=False, controller=None, start=False):
    """A rail tile's click on a chat whose card ``waiting`` waits: shown, it opens at that card (never a later one).
    ``start``: the chat is being opened at the card, so one taller than the transcript shows from its top (what it
    asks) rather than its buttons, which a pointer's click (``reveal``) brings into view (2.2.0 audit MW-6)."""
    _reveal_start.discard(session_id)
    if waiting is not None:
        if start:
            _reveal_start.add(session_id)
        try:
            target = weakref.ref(waiting)
        except TypeError:  # Lightweight test/embedded call objects may not support weak references.
            target = lambda: waiting
        _reveal[session_id] = (target, getattr(waiting, "epoch", None), getattr(waiting, "generation", None),
                               getattr(waiting, "delivery_owner", None), _request_fence(controller))
        if shield:
            from .launcher_waiting import clear_hidden_hits
            clear_hidden_hits()  # Every opening/switch route drops old-session canvas authority first.
            _shield_pending[session_id] = waiting.id


def draw_pointer(state, width, top):
    """The pill naming the card whose buttons are out of view, centred under ``top``, the transcript's top edge
    (canvas pixels); its click reveals the card (``approval_reveal``). Its hit goes first: it lies over transcript
    rows, whose hits come earlier. Never raises (``chat_guard``)."""
    import time
    found, shield = state.get("approval_pointer"), state.get("approval_shield")
    state.pop("approval_pointer_drawn", None)
    if shield and shield[1] is None:   # The first draw showing the revealed card: the shield's second starts now.
        shield = state["approval_shield"] = (shield[0], time.monotonic() + SHIELD_SECONDS)
    viewport = state.get("message_viewport")
    if found and (viewport is None or viewport[3] >= POINTER_TOP):
        from .chat_guard import call
        call("The approval pointer", _draw_pointer, state, width, top - POINTER_TOP, found)
    if shield and time.monotonic() < shield[1]:   # Over everything, the pill too, inside the transcript only (never
        from .canvas_controls import INERT        # the usage bar or the pills under it): an inert hit, never drawn
        from .chat_hit_testing import clip_rect   # or focused, and no hit at all once lapsed (canvas_controls.live).
        x, y, _w, _h = shield[0]   # No cover (chat_covers): the revealed card's Approve stays C's region under it, so
        rect = clip_rect(shield[0], state.get("message_viewport") or (x, y, shield[0][2], top - y))   # C's own
        if rect is not None:   # second of arming runs with this one and Approve answers as soon as both pass.
            state["hits"].insert(0, (rect, INERT, shield[1]))
    elif shield:
        state.pop("approval_shield", None)


def _draw_pointer(state, width, y, found):
    from .card_kit import AMBER, LINE, PANEL, TEXT
    from .chat_card_draw import _measure, _view
    view = _view()
    call_id, text, down = found[:3]
    action = found[3] if len(found) > 3 else "approval_reveal"
    arrow = "↓" if down else "↑"
    room = max(60, width - 32 - 52)
    shown = view.elide(text, room, 14)
    pill_width = min(width - 32, 34 + _measure(shown, 14) + 16 + _measure(arrow, 14) + 14)
    x = (width - pill_width) / 2
    view.shape(x, y, pill_width, POINTER_HEIGHT, LINE, 14)
    view.shape(x + 1, y + 1, pill_width - 2, POINTER_HEIGHT - 2, PANEL, 13)
    view.shape(x + 14, y + 13, 9, 9, AMBER, 4)
    view.text(shown, x + 34, y + 12, 14, TEXT)
    view.text(arrow, x + pill_width - 14 - _measure(arrow, 14), y + 12, 14, AMBER)
    from .chat_covers import cover   # Over transcript rows: what lies under the pill is no hit, here or in C.
    cover(state, (x, y, pill_width, POINTER_HEIGHT), own=[((x, y, pill_width, POINTER_HEIGHT), action, call_id)])
    state["approval_pointer_drawn"] = (x, y, pill_width, POINTER_HEIGHT)   # Its shield pads the pill as painted.


# A card being reviewed does not expire -------------------------------------------------------------------------

def note_event(event_type, value=None, moved=True, now=None):
    """Every event the chat's window handler sees (``chat_view``), for ``review_hold``: whether the person's last
    input went to an Angelo window. Losing focus says it did not; a timer, and a pointer refresh without motion
    (``moved`` False: ``input_policy.refresh_move``), are not the person's and say nothing."""
    if event_type == "WINDOW_DEACTIVATE":
        _front[0] = False
    elif moved and event_type != "NONE" and not event_type.startswith("TIMER"):
        _front[0] = True


def _chat_shown():
    """Whether the person can see a chat now (``chat_toggle.chat_shown``); False where that cannot be asked."""
    try:
        from .chat_toggle import chat_shown
        return bool(chat_shown())
    except Exception:   # noqa: BLE001 - not knowing is not reviewing: the card keeps its ordinary lifetime.
        return False


def reviewing(controller, call):
    """Whether the person is reviewing ``call``'s card, the one ``controller``'s chat shows (module docstring)."""
    seen = _reviews.get(controller.state.get("id"))
    if seen is None or seen[0] != call.id or not _chat_shown():
        return False
    return bool(seen[2] or seen[1] and _front[0])


def review_hold(chat, held=False, now=None):
    """``Controller._pump_tools``, each pump: True while the person reviews ``chat``'s waiting card, whose lifetime
    then does not run. ``held``: the chat already waits for its scene or the person's tool, which moved every
    call's lifetime this pump; nothing is credited twice. A review's first pump credits nothing: there is no
    earlier one to count from. Only the card being reviewed is held, never another pending call."""
    now = time.monotonic() if now is None else now
    last, chat._review_at = getattr(chat, "_review_at", None), None
    call = None if held else awaiting(chat)
    if call is None or not reviewing(chat, call):
        return False
    chat._review_at = now
    if last is not None and getattr(call, "expires", None) is not None:
        call.expires += now - last
    return True


def after_holds(chat, tool_held):
    """The pump's last hold, after the scene's and the editing tool's (``Controller._pump_tools``); returns
    ``tool_held`` unchanged."""
    review_hold(chat, bool(getattr(chat, "_held", False) or tool_held))
    return tool_held


def forget_reviews():
    """Nothing is being reviewed (tests; an add-on reload)."""
    _reviews.clear()
    _front[0] = False
